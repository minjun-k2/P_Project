"""M1(KLUE-RoBERTa 미세조정) → ONNX → int8 동적 양자화 → 워커 onnx 엔진 폴더.

train_m1.py가 만든 폴더(model.pt · 토크나이저 · labels.json)를 받아 워커(ai/inference, WORKER_ENGINE=onnx)가 읽는 폴더를 만든다.
가중치가 있는 곳(Colab·Google Drive)에서 돌린다. GPU는 필요 없다(CPU로 몇 분).

하는 일
  1. M1 인코더 + 응급도·진료과 머리를 ONNX(opset 17)로 내보낸다. 입력 input_ids·attention_mask, 출력 urgency_logits·dept_logits
  2. int8 동적 양자화(onnxruntime quantize_dynamic, 가중치 QInt8). 워커(GCP e2-standard-2, CPU)는 int8만 쓴다
  3. 검증 묶음(urgency_valid)으로 원래 모델(PyTorch) · ONNX fp32 · ONNX int8을 비교한다
     - 응급도 Macro-F1·즉시 119 재현율이 원래 모델보다 1%p 넘게 떨어지면 '기준 넘음'으로 알린다(성능 하락 확인 기준)
     - int8 쪽은 워커와 같은 토크나이저(tokenizers 라이브러리, tokenizer.json)로 한 문장씩 돌려, 서비스와 똑같은 조건으로 잰다
  4. 확률 보정: 검증 묶음에서 int8 출력의 음의 로그우도가 가장 작은 온도 T와 등급별 치우침 bias를 찾는다
     softmax(logits / T + bias). 온도만으로는 즉시 119 가중치로 생긴 쏠림이 안 고쳐져서 bias를 더함(12/1, calibrate_m1.py)
  5. 즉시 119 기준값: 보정한 확률로 검증 묶음 즉시 119 재현율이 0.90이 되는 값(train_m1.py threshold_for_recall과 같은 방법)
  6. meta.json에 라벨 순서·온도·bias·기준값·지표·파일 해시를 남긴다(워커가 해시를 확인하고 읽음: 702·703·704)

실행 (저장소 루트에서, Colab이면 !python …)
  python ai/training/export_m1_onnx.py --src models/m1/v0 --build_key 20261128-01
  python ai/training/export_m1_onnx.py --src /content/drive/MyDrive/P_Project_M1/models/v0 --build_key 20261128-01 \\
      --out /content/drive/MyDrive/P_Project_M1/onnx/20261128-01
설치: pip install onnx onnxruntime==1.19.2 tokenizers  (torch·transformers는 학습 환경 것 그대로)
입력: --src 폴더(model.pt, tokenizer.json, labels.json), 검증 묶음 data/processed/m1/urgency_valid.parquet
출력: --out 폴더(기본 data/models/m1/<build_key>/) model.onnx(int8) · tokenizer.json · meta.json (커밋 금지 → Cloud Storage)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time

import numpy as np
import pandas as pd

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.environ.get("P_DATA_DIR", os.path.join(REPO, "data"))
URG_CODE = {"즉시 119": "IMMEDIATE_119", "빠른 진료": "URGENT_CARE", "일반": "GENERAL"}
EMG = "즉시 119"
MAX_DROP = 0.01          # 원래 모델보다 이만큼 넘게 떨어지면 '기준 넘음'
TARGET_RECALL = 0.90     # 즉시 119 기준값을 정할 재현율
OPSET = 17


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def softmax(z: np.ndarray) -> np.ndarray:
    z = z - z.max(axis=1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=1, keepdims=True)


def threshold_for_recall(p_emg: np.ndarray, is_emg: np.ndarray, target: float = TARGET_RECALL) -> float:
    """train_m1.py와 같은 방법: 0.50에서 0.01씩 내리며 재현율이 target 이상이 되는 첫 값"""
    for t in np.arange(0.50, 0.0, -0.01):
        if is_emg.any() and (p_emg[is_emg] >= t).mean() >= target:
            return round(float(t), 2)
    return 0.0


def fit_temperature(logits: np.ndarray, y: np.ndarray) -> float:
    """음의 로그우도가 가장 작은 온도 T (0.05~10). logits/T에 softmax. (12/1부터 main은 calibrate_m1.fit의 온도+bias를 씀)"""
    from scipy.optimize import minimize_scalar

    def nll(t):
        p = softmax(logits / t)
        return -np.log(np.clip(p[np.arange(len(y)), y], 1e-12, None)).mean()
    r = minimize_scalar(nll, bounds=(0.05, 10.0), method="bounded")
    return round(float(r.x), 4)


def scores(y: np.ndarray, probs: np.ndarray, emg: int, threshold: float | None = None) -> dict:
    from sklearn.metrics import f1_score, recall_score
    pred = probs.argmax(1)
    out = {"macro_f1": round(float(f1_score(y, pred, average="macro", labels=[0, 1, 2])), 4),
           "emergency_recall": round(float(recall_score(y, pred, labels=[emg], average="macro", zero_division=0)), 4)}
    if threshold is not None:
        flag, is_emg = probs[:, emg] >= threshold, y == emg
        out["emergency_recall_at_threshold"] = round(float(flag[is_emg].mean()) if is_emg.any() else 0.0, 4)
        out["emergency_precision_at_threshold"] = round(float(is_emg[flag].mean()) if flag.any() else 0.0, 4)
    return out


# ---------------------------------------------------------------- 모델
def build_model(src: str, labels: dict):
    """train_m1.M1Model과 같은 구조를 config로 만들고 model.pt를 읽는다(기반 모델 가중치는 내려받지 않음)"""
    import torch
    from torch import nn
    from transformers import AutoConfig, AutoModel

    class M1Export(nn.Module):
        def __init__(self, config, n_dept):
            super().__init__()
            self.encoder = AutoModel.from_config(config, add_pooling_layer=False)
            h = config.hidden_size
            self.drop = nn.Dropout(0.1)
            self.head_urg = nn.Linear(h, len(labels["urgency"]))
            self.head_dept = nn.Linear(h, n_dept)

        def forward(self, input_ids, attention_mask):
            cls = self.encoder(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state[:, 0]
            return self.head_urg(cls), self.head_dept(cls)

    config = AutoConfig.from_pretrained(labels["base_model"])
    model = M1Export(config, len(labels["dept"]))
    state = torch.load(os.path.join(src, "model.pt"), map_location="cpu")
    missing, unexpected = model.load_state_dict(state, strict=False)
    missing = [k for k in missing if not k.endswith("position_ids")]
    if missing or unexpected:
        raise SystemExit(f"model.pt가 M1 구조와 다름: 없는 키 {missing[:5]}, 남는 키 {unexpected[:5]}")
    return model.eval()


def export_onnx(model, tok, path: str) -> None:
    import torch
    enc = tok(["아빠가 갑자기 말이 어눌해요", "가슴이 답답해요"], padding=True, return_tensors="pt")
    with torch.no_grad():
        torch.onnx.export(
            model, (enc["input_ids"], enc["attention_mask"]), path,
            input_names=["input_ids", "attention_mask"], output_names=["urgency_logits", "dept_logits"],
            dynamic_axes={"input_ids": {0: "batch", 1: "seq"}, "attention_mask": {0: "batch", 1: "seq"},
                          "urgency_logits": {0: "batch"}, "dept_logits": {0: "batch"}},
            opset_version=OPSET, do_constant_folding=True, dynamo=False)


def quantize(fp32: str, int8: str) -> None:
    from onnxruntime.quantization import QuantType, quantize_dynamic
    quantize_dynamic(fp32, int8, weight_type=QuantType.QInt8)


# ---------------------------------------------------------------- 추론
def torch_logits(model, tok, texts, max_len, batch=32) -> np.ndarray:
    import torch
    out = []
    with torch.no_grad():
        for i in range(0, len(texts), batch):
            enc = tok(texts[i:i + batch], truncation=True, max_length=max_len, padding=True, return_tensors="pt")
            out.append(model(enc["input_ids"], enc["attention_mask"])[0].float().numpy())
    return np.concatenate(out)


def ort_session(path: str, threads: int = 0):
    import onnxruntime as ort
    so = ort.SessionOptions()
    if threads:
        so.intra_op_num_threads = threads
    return ort.InferenceSession(path, so, providers=["CPUExecutionProvider"])


def worker_tokenizer(tokenizer_json: str, max_len: int):
    """워커와 똑같이 tokenizers 라이브러리로 tokenizer.json을 읽는다"""
    from tokenizers import Tokenizer
    t = Tokenizer.from_file(tokenizer_json)
    t.enable_truncation(max_length=max_len)
    t.no_padding()
    return t


def ort_logits(sess, tokenizer, texts, pad_id: int, batch=32) -> np.ndarray:
    out = []
    for i in range(0, len(texts), batch):
        encs = tokenizer.encode_batch(list(texts[i:i + batch]))
        n = max(len(e.ids) for e in encs)
        ids = np.full((len(encs), n), pad_id, dtype=np.int64)   # RoBERTa는 PAD 번호로 위치를 셈
        mask = np.zeros((len(encs), n), dtype=np.int64)
        for j, e in enumerate(encs):
            ids[j, :len(e.ids)], mask[j, :len(e.ids)] = e.ids, 1
        out.append(sess.run(["urgency_logits"], {"input_ids": ids, "attention_mask": mask})[0])
    return np.concatenate(out)


def latency_ms(sess, tokenizer, texts, n=200) -> dict:
    ts = []
    for t in list(texts)[:n]:
        e = tokenizer.encode(t)
        t0 = time.perf_counter()
        sess.run(["urgency_logits"], {"input_ids": np.array([e.ids], dtype=np.int64),
                                      "attention_mask": np.array([e.attention_mask], dtype=np.int64)})
        ts.append((time.perf_counter() - t0) * 1000)
    return {"p50": round(float(np.percentile(ts, 50)), 1), "p95": round(float(np.percentile(ts, 95)), 1), "n": len(ts)}


# ---------------------------------------------------------------- 실행
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="M1 → ONNX int8 (워커 onnx 엔진 폴더)")
    ap.add_argument("--src", required=True, help="train_m1.py 결과 폴더 (model.pt · tokenizer.json · labels.json)")
    ap.add_argument("--build_key", required=True, help="폴더·기록 이름 (예: 20261128-01)")
    ap.add_argument("--out", help="결과 폴더 (기본 data/models/m1/<build_key>)")
    ap.add_argument("--valid", default=os.path.join(DATA_DIR, "processed", "m1", "urgency_valid.parquet"),
                    help="검증 묶음 (text·label)")
    ap.add_argument("--limit", type=int, default=0, help="검증 묶음을 이 개수로 줄임(0 = 전부, 등급 비율 유지)")
    ap.add_argument("--version_id", type=int, default=0, help="MODEL_VERSION.VERSION_ID (DB 등록 전 0)")
    ap.add_argument("--threads", type=int, default=2, help="속도 잴 때 CPU 스레드 (워커 VM vCPU 2)")
    ap.add_argument("--keep_fp32", action="store_true", help="fp32 ONNX도 결과 폴더에 남김(워커는 안 씀)")
    a = ap.parse_args(argv)

    from transformers import AutoTokenizer
    import onnxruntime
    import tokenizers
    import torch
    import transformers

    labels = json.load(open(os.path.join(a.src, "labels.json"), encoding="utf-8"))
    if labels["urgency"] != list(URG_CODE):
        raise SystemExit(f"labels.json urgency 순서가 예상과 다름: {labels['urgency']}")
    max_len = int(labels.get("max_len_urg", 256))
    tok = AutoTokenizer.from_pretrained(a.src)
    if not tok.is_fast:
        raise SystemExit("빠른 토크나이저(tokenizer.json)가 필요합니다")
    out = a.out or os.path.join(DATA_DIR, "models", "m1", a.build_key)
    os.makedirs(out, exist_ok=True)

    print("1/5 모델 읽기")
    model = build_model(a.src, labels)
    with tempfile.TemporaryDirectory() as tmp:
        fp32 = os.path.join(tmp, "model_fp32.onnx")
        print("2/5 ONNX 내보내기·int8 양자화")
        export_onnx(model, tok, fp32)
        quantize(fp32, os.path.join(out, "model.onnx"))
        tok.save_pretrained(tmp)
        shutil.copy(os.path.join(tmp, "tokenizer.json"), os.path.join(out, "tokenizer.json"))
        if a.keep_fp32:
            shutil.copy(fp32, os.path.join(out, "model_fp32.onnx"))
        sess32 = ort_session(fp32)

        print("3/5 검증 묶음으로 비교")
        d = pd.read_parquet(a.valid, columns=["text", "label"])
        if a.limit and len(d) > a.limit:
            d = d.groupby("label", group_keys=False).apply(
                lambda g: g.sample(max(1, round(a.limit * len(g) / len(d))), random_state=42)).reset_index(drop=True)
        texts = d["text"].tolist()
        y = d["label"].map({u: i for i, u in enumerate(labels["urgency"])}).to_numpy()
        emg = labels["urgency"].index(EMG)
        wtok = worker_tokenizer(os.path.join(out, "tokenizer.json"), max_len)
        sess8 = ort_session(os.path.join(out, "model.onnx"))
        l_pt = torch_logits(model, tok, texts, max_len)
        l_32 = ort_logits(sess32, wtok, texts, tok.pad_token_id)
        # int8은 워커처럼 한 문장씩(패딩 없이) 돌린다. 동적 양자화는 입력마다 범위를 잡아서, 패딩을 섞으면 값이 조금 달라진다
        l_8 = ort_logits(sess8, wtok, texts, tok.pad_token_id, batch=1)
        p_pt, p_32, p_8 = softmax(l_pt), softmax(l_32), softmax(l_8)

    print("4/5 확률 보정·기준값")
    # 온도 + 등급별 치우침(bias): 학습 때 즉시 119 가중치로 생긴 쏠림을 되돌려 확률 값이 실제 비율과 맞게(calibrate_m1.py와 같은 방법)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from calibrate_m1 import fit as fit_calibration  # noqa: PLC0415
    temp, bias = fit_calibration(l_8.astype(np.float64), y, with_bias=True)
    temp, bias = round(temp, 4), [round(float(b), 4) for b in bias]
    p_cal = softmax(l_8 / temp + np.asarray(bias))
    thr = threshold_for_recall(p_cal[:, emg], y == emg)
    m_pt, m_32, m_8 = scores(y, p_pt, emg), scores(y, p_32, emg), scores(y, p_8, emg)
    m_cal = scores(y, p_cal, emg, thr)
    drop = {"macro_f1": round(m_pt["macro_f1"] - m_8["macro_f1"], 4),
            "emergency_recall": round(m_pt["emergency_recall"] - m_8["emergency_recall"], 4)}
    ok = all(v <= MAX_DROP for v in drop.values())
    metrics = {
        "valid_n": len(y), "torch": m_pt, "onnx_fp32": m_32, "onnx_int8": m_8, "onnx_int8_calibrated": m_cal,
        "int8_drop_vs_torch": drop, "int8_within_1pp": ok,
        "agreement_int8_vs_torch": round(float((p_8.argmax(1) == p_pt.argmax(1)).mean()), 4),
        "max_prob_diff_fp32_vs_torch": round(float(np.abs(p_32 - p_pt).max()), 5),
        "max_prob_diff_int8_vs_torch": round(float(np.abs(p_8 - p_pt).max()), 5),
        "latency_ms_int8": latency_ms(ort_session(os.path.join(out, "model.onnx"), a.threads), wtok, texts),
    }

    print("5/5 meta.json")
    src_pt = os.path.join(a.src, "model.pt")
    meta = {
        "model": "M1", "engine": "onnx", "build_key": a.build_key, "version_id": a.version_id,
        "base_model": labels.get("base_model"), "method": "KLUE-RoBERTa 미세조정 → ONNX opset 17 → int8 동적 양자화",
        "source": {"dir": os.path.abspath(a.src), "model_pt_sha256": sha256(src_pt)},
        "labels": {"urgency": URG_CODE, "urgency_order": [URG_CODE[u] for u in labels["urgency"]],
                   "dept": labels["dept"]},
        "inputs": ["input_ids", "attention_mask"], "outputs": ["urgency_logits", "dept_logits"],
        "max_len": max_len, "temperature": temp, "bias": bias, "thresholds": {"IMMEDIATE_119": thr},
        "calibration_rule": "검증 묶음 음의 로그우도가 가장 작은 softmax(logits / temperature + bias), bias 합 0",
        "threshold_rule": f"검증 묶음 보정 확률로 즉시 119 재현율 {TARGET_RECALL}",
        "metrics": metrics,
        "versions": {"torch": torch.__version__, "transformers": transformers.__version__,
                     "onnxruntime": onnxruntime.__version__, "tokenizers": tokenizers.__version__},
        "created": time.strftime("%Y-%m-%d %H:%M"),
        "files": {n: sha256(os.path.join(out, n)) for n in ("model.onnx", "tokenizer.json")},
    }
    with open(os.path.join(out, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    print(json.dumps({k: metrics[k] for k in ("torch", "onnx_int8", "int8_drop_vs_torch", "latency_ms_int8")},
                     ensure_ascii=False))
    print(f"온도 {temp}, 등급별 보정 {bias}, 즉시 119 기준값 {thr} (보정 후 검증 재현율 {m_cal['emergency_recall_at_threshold']}, "
          f"정밀도 {m_cal['emergency_precision_at_threshold']})")
    print(f"{'통과' if ok else '기준 넘음'}: int8이 원래 모델보다 Macro-F1 {drop['macro_f1']:+.4f}, "
          f"즉시 119 재현율 {drop['emergency_recall']:+.4f} 낮음 (기준 {MAX_DROP})")
    print(f"결과 폴더: {out}  (워커: WORKER_ENGINE=onnx WORKER_M1_DIR={out})")
    return 0 if ok else 3


if __name__ == "__main__":
    sys.exit(main())
