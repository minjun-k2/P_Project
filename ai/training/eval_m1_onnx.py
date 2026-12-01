"""M1 int8 ONNX(워커가 쓰는 모델)를 보정 확률로 검증·시험 묶음에서 잰다: AUC·민감도·특이도·보정 정도.

export_m1_onnx.py가 만든 폴더(model.onnx · tokenizer.json · meta.json)를 그대로 읽는다.
온도(temperature)·등급별 보정(bias, 있으면)·즉시 119 기준값은 meta.json 것(검증 묶음에서 정한 값)을 쓰고, 시험 묶음으로는 아무것도 고르지 않는다.

재는 것 (멘토링 지적: AUC·민감도·특이도 / 보완 확정 11/27: AUC는 '즉시 119 대 나머지')
  - AUC(ROC), PR-AUC: 즉시 119 확률로 '즉시 119 대 나머지'
  - 기준값에서 민감도(즉시 119 재현율)·특이도(나머지를 즉시 119로 안 잡은 비율)·정밀도·즉시 119로 표시한 비율
  - 3단계 Macro-F1(가장 높은 확률)
  - 보정 정도: 음의 로그우도(NLL)·ECE(즉시 119 확률, 15칸), 보정 전 T=1과 보정 후 T 비교
  - 지역별 기준값 민감도(지명이 응급 신호로 새는지 보던 것과 같은 지역 칸)

실행: python ai/training/eval_m1_onnx.py --model_dir data/models/m1/20261128-01
입력: data/processed/m1/urgency_{valid,test}.parquet (text·label·region)
출력: data/stats/stats_m1_eval_<build_key>.json (숫자만)
     --save_logits: data/stats/m1_logits_<build_key>_<split>.npz (점수·정답·지역·응급 단어 규칙 결과, 글 원문 없음)
                    → calibrate_m1.py가 이걸 읽어 다시 돌리지 않고 보정·기준값 표·M1+규칙 AUC를 낸다
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from export_m1_onnx import EMG, URG_CODE, ort_logits, ort_session, softmax, worker_tokenizer  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.environ.get("P_DATA_DIR", os.path.join(REPO, "data"))
STATS_DIR = os.environ.get("P_STATS_DIR", os.path.join(DATA_DIR, "stats"))


def ece(p: np.ndarray, y: np.ndarray, bins: int = 15) -> float:
    """기대 보정 오차: 확률 칸마다 |평균 확률 - 실제 비율|을 개수로 가중 평균"""
    edges = np.linspace(0, 1, bins + 1)
    idx = np.clip(np.digitize(p, edges[1:-1]), 0, bins - 1)
    out = 0.0
    for b in range(bins):
        m = idx == b
        if m.any():
            out += m.mean() * abs(p[m].mean() - y[m].mean())
    return round(float(out), 4)


def nll(probs: np.ndarray, y: np.ndarray) -> float:
    return round(float(-np.log(np.clip(probs[np.arange(len(y)), y], 1e-12, None)).mean()), 4)


def evaluate(logits, y, region, emg, temp, thr, bias=None) -> dict:
    from sklearn.metrics import average_precision_score, f1_score, roc_auc_score
    bias = np.zeros(logits.shape[1]) if bias is None else np.asarray(bias, dtype=np.float64)
    raw, cal = softmax(logits), softmax(logits / temp + bias)
    is_emg = y == emg
    p = cal[:, emg]
    flag = p >= thr
    tp, fp = int((flag & is_emg).sum()), int((flag & ~is_emg).sum())
    out = {
        "n": int(len(y)), "n_immediate": int(is_emg.sum()),
        "auc_immediate_vs_rest": round(float(roc_auc_score(is_emg, p)), 4),
        "pr_auc_immediate": round(float(average_precision_score(is_emg, p)), 4),
        "macro_f1_3class": round(float(f1_score(y, cal.argmax(1), average="macro", labels=[0, 1, 2])), 4),
        "at_threshold": {
            "threshold": thr,
            "sensitivity": round(tp / max(int(is_emg.sum()), 1), 4),
            "specificity": round(1 - fp / max(int((~is_emg).sum()), 1), 4),
            "precision": round(tp / max(tp + fp, 1), 4),
            "flagged_rate": round(float(flag.mean()), 4),
        },
        "calibration": {
            "nll_T1": nll(raw, y), "nll_T": nll(cal, y),
            "ece_immediate_T1": ece(raw[:, emg], is_emg.astype(float)),
            "ece_immediate_T": ece(p, is_emg.astype(float)),
        },
    }
    by_region = {}
    for r in sorted(set(region)):
        m = (region == r) & is_emg
        if m.sum() >= 30:
            by_region[r] = {"n_immediate": int(m.sum()), "sensitivity": round(float(flag[m].mean()), 4)}
    out["sensitivity_by_region"] = by_region
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="M1 int8 ONNX 보정 확률 평가 (AUC·민감도·특이도)")
    ap.add_argument("--model_dir", required=True, help="export_m1_onnx.py 결과 폴더")
    ap.add_argument("--splits", default="valid,test")
    ap.add_argument("--limit", type=int, default=0, help="묶음마다 이 개수로 줄임(동작 확인용, 0 = 전부)")
    ap.add_argument("--save_logits", action="store_true", help="묶음별 점수·정답·지역·규칙 결과를 npz로 저장")
    a = ap.parse_args(argv)

    meta = json.load(open(os.path.join(a.model_dir, "meta.json"), encoding="utf-8"))
    order = meta["labels"]["urgency_order"]
    code_to_i = {c: i for i, c in enumerate(order)}
    emg = code_to_i[URG_CODE[EMG]]
    temp, thr = float(meta["temperature"]), float(meta["thresholds"]["IMMEDIATE_119"])
    bias = meta.get("bias")  # 등급별 보정(calibrate_m1.py). 없으면 온도만
    tok = worker_tokenizer(os.path.join(a.model_dir, "tokenizer.json"), int(meta.get("max_len", 256)))
    pad_id = tok.token_to_id("[PAD]")
    sess = ort_session(os.path.join(a.model_dir, "model.onnx"))

    res = {"build_key": meta["build_key"], "temperature": temp, "bias": bias, "threshold_IMMEDIATE_119": thr,
           "note": "온도·기준값은 검증 묶음에서 정한 값(meta.json). 시험 묶음은 재기만 함", "splits": {}}
    for s in a.splits.split(","):
        d = pd.read_parquet(os.path.join(DATA_DIR, "processed", "m1", f"urgency_{s}.parquet"),
                            columns=["text", "label", "region"])
        if a.limit:
            d = d.sample(n=min(a.limit, len(d)), random_state=0)
        y = d["label"].map(lambda u: code_to_i[URG_CODE[u]]).to_numpy()
        t0 = time.time()
        logits = ort_logits(sess, tok, d["text"].tolist(), pad_id)
        res["splits"][s] = evaluate(logits, y, d["region"].fillna("?").to_numpy(), emg, temp, thr, bias)
        res["splits"][s]["seconds"] = round(time.time() - t0, 1)
        if a.save_logits and not a.limit:
            sys.path.insert(0, os.path.join(REPO, "ai", "rules"))
            from emergency_rule import EmergencyRule  # noqa: PLC0415
            rule = EmergencyRule()
            os.makedirs(STATS_DIR, exist_ok=True)
            np.savez(os.path.join(STATS_DIR, f"m1_logits_{meta['build_key']}_{s}.npz"),
                     logits=logits.astype(np.float32), y=y, emg=emg, region=d["region"].fillna("?").to_numpy().astype(str),
                     rule=np.array([rule.check(t)["emergency"] for t in d["text"]], dtype=bool))
        print(s, json.dumps({k: v for k, v in res["splits"][s].items() if k != "sensitivity_by_region"},
                            ensure_ascii=False), flush=True)

    if not a.limit:
        os.makedirs(STATS_DIR, exist_ok=True)
        path = os.path.join(STATS_DIR, f"stats_m1_eval_{meta['build_key']}.json")
        json.dump(res, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("저장:", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
