"""M1 확률 보정 비교 · 기준값별 표 · M1+응급 단어 규칙 AUC (저장해 둔 점수로, 모델을 다시 돌리지 않음).

eval_m1_onnx.py --save_logits가 만든 data/stats/m1_logits_<build_key>_{valid,test}.npz를 읽는다.
모든 값(보정 값·기준값·합치는 가중치)은 검증 묶음에서만 정하고, 시험 묶음으로는 재기만 한다.

1. 보정 방법 비교 (검증 묶음 음의 로그우도가 가장 작게)
   - T1: 보정 없음
   - 온도: softmax(z / T) — 지금 meta.json이 쓰는 방식
   - 온도+등급별 치우침: softmax(z / T + b), b는 등급마다 하나(3개). 학습 때 즉시 119에 준 가중치 때문에
     생긴 치우침을 b가 되돌린다. 순서만 거의 그대로라 AUC는 거의 안 바뀌고 확률 값이 맞아진다.
2. 기준값별 표: 검증 묶음에서 민감도 0.80·0.85·0.90·0.95가 되는 기준값을 정하고 시험 묶음 민감도·특이도·정밀도
3. M1+응급 단어 규칙
   - 규칙만 / M1만 / 둘 중 하나라도(규칙이 걸리면 즉시 119, 아니면 M1 기준값) — 서비스와 같은 합치기
   - 로지스틱 합치기: M1 점수 3개 + 규칙 여부로 즉시 119를 맞히는 가중치를 검증 묶음에서 정함 → 시험 AUC

실행: python ai/training/calibrate_m1.py --build_key 20261128-01
출력: data/stats/stats_m1_calib_<build_key>.json (숫자만)

새 보정을 넣은 모델 폴더 만들기 (model.onnx · tokenizer.json은 그대로 복사, meta.json만 바꿈):
     python ai/training/calibrate_m1.py --build_key 20261128-01 --write_model_dir data/models/m1/20261201-01
     → meta.json의 temperature · bias · thresholds.IMMEDIATE_119(검증 재현율 0.90, export_m1_onnx.py와 같은 0.01 간격)
"""
from __future__ import annotations

import argparse
import json
import os

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.environ.get("P_DATA_DIR", os.path.join(REPO, "data"))
STATS_DIR = os.environ.get("P_STATS_DIR", os.path.join(DATA_DIR, "stats"))
TARGETS = (0.80, 0.85, 0.90, 0.95)


def softmax(z: np.ndarray) -> np.ndarray:
    z = z - z.max(1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(1, keepdims=True)


def nll(p: np.ndarray, y: np.ndarray) -> float:
    return float(-np.log(np.clip(p[np.arange(len(y)), y], 1e-12, None)).mean())


def ece(p: np.ndarray, y: np.ndarray, bins: int = 15) -> float:
    edges = np.linspace(0, 1, bins + 1)
    idx = np.clip(np.digitize(p, edges[1:-1]), 0, bins - 1)
    return float(sum((idx == b).mean() * abs(p[idx == b].mean() - y[idx == b].mean())
                     for b in range(bins) if (idx == b).any()))


def classwise_ece(p: np.ndarray, y: np.ndarray) -> float:
    """등급마다 ECE를 내서 평균 (화면에 세 등급 확률을 다 보여 줄 때의 어긋남)"""
    return float(np.mean([ece(p[:, k], (y == k).astype(float)) for k in range(p.shape[1])]))


def fit(logits: np.ndarray, y: np.ndarray, with_bias: bool) -> tuple[float, np.ndarray]:
    """검증 묶음 음의 로그우도를 가장 작게 하는 T(와 b). b는 합이 0이 되게 맞춘다(확률은 그대로)."""
    from scipy.optimize import minimize
    k = logits.shape[1]

    def unpack(x):
        t = float(np.exp(x[0]))
        b = np.zeros(k) if not with_bias else np.asarray(x[1:])
        return t, b

    def loss(x):
        t, b = unpack(x)
        return nll(softmax(logits / t + b), y)

    x0 = np.zeros(1 + (k if with_bias else 0))
    r = minimize(loss, x0, method="L-BFGS-B")
    t, b = unpack(r.x)
    return t, b - b.mean()


def thr_for_sensitivity(p: np.ndarray, pos: np.ndarray, target: float) -> float:
    """민감도가 target 이상이 되는 가장 큰 기준값 (검증 묶음에서)"""
    s = np.sort(p[pos])[::-1]
    return float(s[min(int(np.ceil(target * len(s))) - 1, len(s) - 1)])


def at(flag: np.ndarray, pos: np.ndarray) -> dict:
    tp, fp = int((flag & pos).sum()), int((flag & ~pos).sum())
    return {"sensitivity": round(tp / max(int(pos.sum()), 1), 4),
            "specificity": round(1 - fp / max(int((~pos).sum()), 1), 4),
            "precision": round(tp / max(tp + fp, 1), 4),
            "flagged_rate": round(float(flag.mean()), 4)}


def load(key: str, split: str) -> dict:
    d = np.load(os.path.join(STATS_DIR, f"m1_logits_{key}_{split}.npz"))
    out = {k: d[k] for k in d.files}
    out["logits"] = out["logits"].astype(np.float64)  # float32면 최적화 기울기가 0이 되어 T·b가 안 움직임
    return out


def main(argv=None) -> int:
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import f1_score, roc_auc_score

    ap = argparse.ArgumentParser(description="M1 보정 비교·기준값 표·M1+규칙 AUC")
    ap.add_argument("--build_key", required=True)
    ap.add_argument("--src_model_dir", help="원래 모델 폴더 (기본 data/models/m1/<build_key>)")
    ap.add_argument("--write_model_dir", help="새 보정(온도+bias)을 넣은 모델 폴더를 여기 만든다. 폴더 이름이 새 build_key")
    a = ap.parse_args(argv)

    va, te = load(a.build_key, "valid"), load(a.build_key, "test")
    emg = int(va["emg"])
    pos_va, pos_te = va["y"] == emg, te["y"] == emg
    res: dict = {"build_key": a.build_key, "note": "모든 값은 검증 묶음에서 정하고 시험 묶음은 재기만 함",
                 "n": {"valid": int(len(va["y"])), "test": int(len(te["y"]))}, "calibration": {}}

    # 1. 보정 방법 비교
    methods = {"T1": (1.0, np.zeros(va["logits"].shape[1]))}
    methods["temperature"] = fit(va["logits"], va["y"], with_bias=False)
    methods["temperature_bias"] = fit(va["logits"], va["y"], with_bias=True)
    probs = {}
    for name, (t, b) in methods.items():
        pv, pt = softmax(va["logits"] / t + b), softmax(te["logits"] / t + b)
        probs[name] = (pv, pt)
        res["calibration"][name] = {
            "temperature": round(t, 4), "bias": [round(float(x), 4) for x in b],
            "test": {"nll": round(nll(pt, te["y"]), 4),
                     "ece_immediate": round(ece(pt[:, emg], pos_te.astype(float)), 4),
                     "ece_classwise_mean": round(classwise_ece(pt, te["y"]), 4),
                     "mean_p_immediate": round(float(pt[:, emg].mean()), 4),
                     "actual_rate_immediate": round(float(pos_te.mean()), 4),
                     "auc_immediate_vs_rest": round(float(roc_auc_score(pos_te, pt[:, emg])), 4),
                     "macro_f1_argmax": round(float(f1_score(te["y"], pt.argmax(1), average="macro")), 4)},
        }

    # 2. 기준값별 표 (보정 방법별: 순서가 같으면 민감도·특이도는 같고 기준값 숫자만 달라짐)
    res["threshold_table"] = {}
    for name in ("temperature", "temperature_bias"):
        pv, pt = probs[name]
        rows = []
        for tg in TARGETS:
            thr = thr_for_sensitivity(pv[:, emg], pos_va, tg)
            rows.append({"target_sensitivity_valid": tg, "threshold": round(thr, 4),
                         "test": at(pt[:, emg] >= thr, pos_te)})
        res["threshold_table"][name] = rows

    # 3. M1 + 응급 단어 규칙
    pv, pt = probs["temperature_bias"]
    thr90 = thr_for_sensitivity(pv[:, emg], pos_va, 0.90)
    rule_va, rule_te = va["rule"].astype(bool), te["rule"].astype(bool)
    combo: dict = {
        "rule_fire_rate": {"valid": round(float(rule_va.mean()), 4), "test": round(float(rule_te.mean()), 4)},
        "rule_only_test": at(rule_te, pos_te),
        "m1_only_test@sens0.90": at(pt[:, emg] >= thr90, pos_te),
        "auc_m1_only_test": round(float(roc_auc_score(pos_te, pt[:, emg])), 4),
        "auc_rule_only_test": round(float(roc_auc_score(pos_te, rule_te.astype(float))), 4),
        # 서비스와 같은 합치기: 규칙이 걸리면 확률 1로 올림
        "auc_rule_or_m1_test": round(float(roc_auc_score(pos_te, np.where(rule_te, 1.0, pt[:, emg]))), 4),
    }
    # 둘 중 하나라도: 규칙이 이미 잡은 것 빼고 M1 기준값을 검증에서 다시 정함(전체 민감도 0.90)
    s_va = np.where(rule_va, 1.0, pv[:, emg])
    thr_or = thr_for_sensitivity(s_va, pos_va, 0.90)
    combo["rule_or_m1_threshold@sens0.90"] = round(thr_or, 4)
    combo["rule_or_m1_test@sens0.90"] = at(np.where(rule_te, 1.0, pt[:, emg]) >= thr_or, pos_te)
    # 로지스틱 합치기
    feat = lambda d, p, r: np.column_stack([np.log(np.clip(p, 1e-9, None)), r.astype(float)])  # noqa: E731
    lr = LogisticRegression(max_iter=1000).fit(feat(va, pv, rule_va), pos_va)
    sc_va, sc_te = lr.predict_proba(feat(va, pv, rule_va))[:, 1], lr.predict_proba(feat(te, pt, rule_te))[:, 1]
    thr_lr = thr_for_sensitivity(sc_va, pos_va, 0.90)
    combo["logistic_weights"] = {"log_p": [round(float(x), 4) for x in lr.coef_[0][:-1]],
                                 "rule": round(float(lr.coef_[0][-1]), 4), "intercept": round(float(lr.intercept_[0]), 4)}
    combo["auc_logistic_test"] = round(float(roc_auc_score(pos_te, sc_te)), 4)
    combo["logistic_test@sens0.90"] = at(sc_te >= thr_lr, pos_te)
    res["m1_plus_rule"] = combo

    os.makedirs(STATS_DIR, exist_ok=True)
    path = os.path.join(STATS_DIR, f"stats_m1_calib_{a.build_key}.json")
    json.dump(res, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    print("저장:", path)
    if a.write_model_dir:
        write_model_dir(a, methods["temperature_bias"], va, res)
    return 0


def write_model_dir(a, tb, va: dict, res: dict) -> None:
    """원래 폴더의 model.onnx · tokenizer.json을 복사하고 meta.json에 온도·bias·기준값을 새로 적는다(파일 해시는 같음)."""
    import shutil
    import sys
    import time
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from export_m1_onnx import scores, threshold_for_recall  # noqa: PLC0415

    src = a.src_model_dir or os.path.join(DATA_DIR, "models", "m1", a.build_key)
    meta = json.load(open(os.path.join(src, "meta.json"), encoding="utf-8"))
    if meta.get("build_key") != a.build_key:
        raise SystemExit(f"원래 폴더 build_key가 다릅니다: {meta.get('build_key')} != {a.build_key}")
    out = a.write_model_dir.rstrip("/")
    if os.path.exists(os.path.join(out, "meta.json")):
        raise SystemExit(f"이미 있는 폴더입니다(덮어쓰지 않음): {out}")
    t, b = tb
    temp, bias = round(t, 4), [round(float(x), 4) for x in b]
    emg = int(va["emg"])
    pv = softmax(va["logits"] / temp + np.asarray(bias))
    thr = threshold_for_recall(pv[:, emg], va["y"] == emg)
    os.makedirs(out, exist_ok=True)
    for name in meta["files"]:
        shutil.copy2(os.path.join(src, name), os.path.join(out, name))
    cal = res["calibration"]
    # 보정 확률로 잰 칸만 새 보정으로 다시 잰다(검증 묶음). 나머지 metrics는 보정 전 모델 성질이라 모델 파일이 같으면 그대로 맞다
    metrics = dict(meta.get("metrics", {}))
    metrics["onnx_int8_calibrated"] = scores(va["y"], pv, emg, thr)
    meta.update({
        "metrics": metrics,
        "build_key": os.path.basename(out), "temperature": temp, "bias": bias, "thresholds": {"IMMEDIATE_119": thr},
        "calibration_rule": "검증 묶음 음의 로그우도가 가장 작은 softmax(logits / temperature + bias), bias 합 0",
        "calibrated_from": {"build_key": a.build_key, "old_temperature": meta.get("temperature"),
                            "old_thresholds": meta.get("thresholds"),
                            "test_ece_immediate": {"before": cal["temperature"]["test"]["ece_immediate"],
                                                   "after": cal["temperature_bias"]["test"]["ece_immediate"]}},
        "created": time.strftime("%Y-%m-%d %H:%M"),
    })
    with open(os.path.join(out, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    print(f"새 모델 폴더: {out}  온도 {temp}, bias {bias}, 즉시 119 기준값 {thr}")


if __name__ == "__main__":
    raise SystemExit(main())
