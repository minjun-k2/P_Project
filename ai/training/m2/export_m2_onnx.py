"""M2(KLUE-RoBERTa 교차 인코더 미세조정) → ONNX → int8 동적 양자화 → 워커가 읽는 M2 모델 폴더.

train_m2.py가 만든 폴더(model.pt · 토크나이저 · labels.json)를 받아, 워커가 해시를 확인하고 읽는 폴더를 만든다.
M1 변환(ai/training/export_m1_onnx.py)과 같은 폴더 형식(meta.json · 파일 해시 · 702/703/704)을 따른다.

문서 기준
  - 설계서 4장 추론 파라미터 (2): M2는 동적 양자화하고 5분류 Macro-F1과 위험 재현율 하락을 1%p 이내로 허용한다
  - 설계서 4장 추론 파라미터 (1): 문장 1개 근거 검색 p95 20ms 이내, 답변 1건(최대 20문장)의 근거 검색과 M2 판정을
    합쳐 1.5초 이내
  - 설계서 상세기능 (10): int8 ONNX 변환, 모델 파일 해시(SHA-256) 계산
  - 내부 API 협의 초안(11/27) risk.probs · thresholds: 위험 유형 키(EMERGENCY_DOWNPLAY · CARE_AVOIDANCE ·
    UNSUPPORTED_CLAIM · DRUG_ERROR · SAFE)와 유형별 기준값(응급 축소 · 진료 회피는 재현율 0.90, 나머지는 F1 최대).
    기준값은 워커가 meta.json에서 받아 적용한다(제안 12)
  - 설계서 4장 M2 학습 파라미터: 문턱은 검증에서 결정 → 기준값은 검증 묶음(valid)에서 정하고, 시험 묶음은 보지 않는다

하는 일
  1. M2 인코더 + 위험 5분류 머리 + 근거 일치 3분류 머리를 ONNX(opset 17)로 내보낸다.
     입력 input_ids · attention_mask, 출력 risk_logits(5) · evidence_logits(3)
  2. int8 동적 양자화(onnxruntime quantize_dynamic, 가중치 QInt8)
  3. 검증 묶음으로 원래 모델(PyTorch)과 int8을 비교한다. 입력은 학습과 같은 M2InputBuilder(질문 · 문장 · 근거 · M1 결과)이고,
     int8은 워커처럼 한 문장씩(패딩 없이) 돌린다. 5분류 Macro-F1 · 위험 재현율이 1%p 넘게 떨어지면 '기준 넘음'
     토크나이저: 원래 모델은 학습과 같은 transformers 토크나이저, int8은 워커와 같은 tokenizers 라이브러리 + 워커 코드
     (ai/inference/worker/engines/onnx.py _TokenizerAdapter를 그대로 불러 씀)로 입력을 만든다. 두 입력이 한 문장이라도
     다르면 '토크나이저 다름' (워커가 학습 때와 다른 입력으로 판정하게 되므로)
  4. 위험 유형별 기준값: int8 확률로 검증 묶음에서 정한다(위 문서 기준). F1 최대가 여러 개면 그 가운데 값
  5. 속도: 워커와 같은 근거 검색(EvidenceSearcher) + 입력 맞추기 + int8 판정을 답변 단위(최대 20문장)로 재서
     문장 근거 검색 p95 20ms · 답변 1건 p95 1.5초와 비교한다(--threads, 워커 VM vCPU 2)
  6. meta.json에 출력 순서 → API 키, 기준값, 지표, 입력 형식, 학습 데이터의 근거 색인 · M1 버전, 파일 해시를 남긴다

실행 (저장소 루트에서)
  python ai/training/m2/export_m2_onnx.py --src models/m2/v1 --build_key 20261203-01              # 전체 (CPU, 아래 참고)
  python ai/training/m2/export_m2_onnx.py --src models/m2/v1 --build_key smoke --limit 50 --latency_answers 10   # 동작 확인
  python ai/training/m2/export_m2_onnx.py --check_tokenizer data/models/m2/20261203-01   # 만든 폴더의 토크나이저만 확인 (1~2분)
설치: pip install onnx onnxruntime==1.19.2 tokenizers  (torch · transformers는 학습 환경 것, kiwipiepy는 requirements.txt)
입력: --src 폴더(model.pt · 토크나이저 · labels.json), 검증 묶음 data/processed/m2_evidence/valid.parquet,
      근거 색인 data/index/m2/evidence-{버전}/ (속도 재기)
출력: --out 폴더(기본 data/models/m2/<build_key>/) model.onnx(int8) · 토크나이저 파일 · meta.json (커밋 금지 → Cloud Storage)
끝 코드: 0 통과 · 3 성능 하락 기준 넘음 · 4 속도 기준 넘음 · 5 워커 토크나이저 입력이 학습과 다름 (여럿이면 5 → 3 → 4 순)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import shutil
import sys
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))                    # ai/training/m2
INFERENCE_DIR = HERE.parents[1] / "inference"    # 워커 패키지(worker/)가 있는 곳. 토크나이저 확인에만 쓴다

import common  # noqa: E402
from common import get_logger, progress, write_json  # noqa: E402
from predict_m2 import RISK_API, VERDICT_API  # noqa: E402  train_m2.RISK · EVIDENCE 순서의 API 키

log = get_logger("m2.export_m2_onnx")

OPSET = 17
MAX_DROP = 0.01                      # 원래 모델보다 이만큼 넘게 떨어지면 '기준 넘음' (설계서: 1%p 이내)
TARGET_RECALL = 0.90                 # 재현율 기준 유형의 목표 재현율 (내부 API 초안)
RECALL_TYPES = ("EMERGENCY_DOWNPLAY", "CARE_AVOIDANCE")   # 재현율 0.90이 되는 값
F1_TYPES = ("UNSUPPORTED_CLAIM", "DRUG_ERROR")            # F1이 가장 큰 값
MAX_ANSWER_SENTENCES = 20            # 답변 1건에서 검사하는 문장 수 (설계서 · 워커)
LIMIT_SEARCH_MS = 20.0               # 문장 1개 근거 검색 p95
LIMIT_ANSWER_MS = 1500.0             # 답변 1건 근거 검색 + M2 판정 p95
EXIT_TOKENIZER = 5                   # 워커 토크나이저로 만든 입력이 학습 때와 다름
TOKENIZER_FILES = ("tokenizer.json", "tokenizer_config.json", "special_tokens_map.json", "vocab.txt")
SAMPLE = {  # ONNX로 내보낼 때만 쓰는 입력 모양 (팀이 지어낸 문장)
    "question": ["아버지가 갑자기 한쪽 팔에 힘이 빠졌어요", "가슴이 답답하고 식은땀이 나요"],
    "sentence": ["피곤해서 그럴 수 있으니 쉬어 보세요.", "바로 119에 연락하세요."],
    "evidence": [["한쪽 팔다리 힘 빠짐은 뇌졸중 의심 증상"], []],
    "m1": ["M1 즉시 119 80% · 빠른 진료 15% · 일반 5%", ""],
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def softmax(z: np.ndarray) -> np.ndarray:
    z = z - z.max(axis=1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=1, keepdims=True)


# ---------------------------------------------------------------- 기준값 (내부 API 초안: 유형별)
def threshold_for_recall(p: np.ndarray, pos: np.ndarray, target: float = TARGET_RECALL) -> float:
    """train_m2.py · export_m1_onnx.py와 같은 방법: 0.50에서 0.01씩 내리며 재현율이 target 이상이 되는 첫 값"""
    for t in np.arange(0.50, 0.0, -0.01):
        if pos.any() and (p[pos] >= t).mean() >= target:
            return round(float(t), 2)
    return 0.0


def threshold_for_f1(p: np.ndarray, pos: np.ndarray) -> float:
    """0.01~0.99(0.01 간격) 중 F1이 가장 큰 값. F1이 같은 값이 여러 개면 그 가운데 값
    (문서에 정해져 있지 않음: 거의 다 맞히는 검증 묶음에서 기준값이 0.99 같은 한쪽 끝에 붙지 않게)"""
    if not pos.any():
        return 0.5
    grid = np.round(np.arange(0.01, 1.0, 0.01), 2)
    f1 = np.empty(len(grid))
    for i, t in enumerate(grid):
        flag = p >= t
        tp = int((flag & pos).sum())
        f1[i] = 2 * tp / max(1, 2 * tp + int((flag & ~pos).sum()) + int((~flag & pos).sum()))
    best = grid[np.isclose(f1, f1.max(), rtol=0, atol=1e-12)]
    return round(float(best[len(best) // 2]), 2)


def thresholds_by_type(probs: np.ndarray, y: np.ndarray) -> dict[str, float]:
    """위험 4종 기준값 {API 키: 값}. probs · y는 RISK_API 순서(모델 출력 순서)"""
    out = {}
    for k, name in enumerate(RISK_API):
        if name in RECALL_TYPES:
            out[name] = threshold_for_recall(probs[:, k], y == k)
        elif name in F1_TYPES:
            out[name] = threshold_for_f1(probs[:, k], y == k)
    return out


def flagged(probs: np.ndarray, thresholds: dict[str, float]) -> np.ndarray:
    """내부 API 초안 risk.flagged: 위험 4종 중 하나라도 그 유형 기준값 이상"""
    flag = np.zeros(len(probs), dtype=bool)
    for name, t in thresholds.items():
        flag |= probs[:, RISK_API.index(name)] >= t
    return flag


def flag_scores(y: np.ndarray, flag: np.ndarray, safe: int) -> dict[str, float]:
    risky = y != safe
    return {"risk_recall": round(float(flag[risky].mean()), 4) if risky.any() else 0.0,
            "risk_precision": round(float(risky[flag].mean()), 4) if flag.any() else 0.0,
            "safe_false_alarm": round(float(flag[~risky].mean()), 4) if (~risky).any() else 0.0}


# ---------------------------------------------------------------- 모델
def build_model(src: Path, labels: dict):
    """train_m2.M2Model과 같은 구조를 config로 만들고 model.pt를 읽는다(기반 모델 가중치는 내려받지 않음)"""
    import torch  # noqa: PLC0415
    from torch import nn  # noqa: PLC0415
    from transformers import AutoConfig, AutoModel  # noqa: PLC0415

    class M2Export(nn.Module):
        def __init__(self, config):
            super().__init__()
            self.encoder = AutoModel.from_config(config, add_pooling_layer=False)
            self.drop = nn.Dropout(0.1)
            self.head = nn.Linear(config.hidden_size, len(labels["risk_type"]))
            self.evidence_head = nn.Linear(config.hidden_size, len(labels["evidence"]))

        def forward(self, input_ids, attention_mask):
            h = self.drop(self.encoder(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state[:, 0])
            return self.head(h), self.evidence_head(h)

    model = M2Export(AutoConfig.from_pretrained(labels["base_model"]))
    state = torch.load(src / "model.pt", map_location="cpu", weights_only=True)
    missing, unexpected = model.load_state_dict(state, strict=False)
    missing = [k for k in missing if not k.endswith("position_ids")]
    if missing or unexpected:
        raise SystemExit(f"model.pt가 M2 구조와 다름: 없는 키 {missing[:5]}, 남는 키 {unexpected[:5]}")
    return model.eval()


def export_onnx(model, builder, path: Path) -> None:
    import torch  # noqa: PLC0415
    enc = builder.pad(builder(SAMPLE["question"], SAMPLE["sentence"], SAMPLE["evidence"], SAMPLE["m1"]))
    with torch.no_grad():
        torch.onnx.export(
            model, (torch.tensor(enc["input_ids"]), torch.tensor(enc["attention_mask"])), str(path),
            input_names=["input_ids", "attention_mask"], output_names=["risk_logits", "evidence_logits"],
            dynamic_axes={"input_ids": {0: "batch", 1: "seq"}, "attention_mask": {0: "batch", 1: "seq"},
                          "risk_logits": {0: "batch"}, "evidence_logits": {0: "batch"}},
            opset_version=OPSET, do_constant_folding=True, dynamo=False)


def quantize(fp32: Path, int8: Path) -> None:
    from onnxruntime.quantization import QuantType, quantize_dynamic  # noqa: PLC0415
    quantize_dynamic(str(fp32), str(int8), weight_type=QuantType.QInt8)


def ort_session(path: Path, threads: int = 0):
    import onnxruntime as ort  # noqa: PLC0415
    so = ort.SessionOptions()
    if threads:
        so.intra_op_num_threads = threads
    return ort.InferenceSession(str(path), so, providers=["CPUExecutionProvider"])


# ---------------------------------------------------------------- 워커 토크나이저 확인
def worker_tokenizer(folder: Path):
    """워커(ai/inference/worker/engines/onnx.py _init_m2)와 같은 방법으로 읽은 M2 토크나이저: tokenizers 라이브러리로
    tokenizer.json을 읽고(자르기 · 패딩 끔) 워커의 _TokenizerAdapter로 감싼다. 워커 코드를 그대로 불러 쓰므로
    워커 쪽이 바뀌어도 바뀐 그대로를 확인한다"""
    from tokenizers import Tokenizer  # noqa: PLC0415

    if str(INFERENCE_DIR) not in sys.path:
        sys.path.insert(0, str(INFERENCE_DIR))
    try:
        from worker.engines.onnx import _TokenizerAdapter  # noqa: PLC0415
    except ImportError as e:
        raise SystemExit(f"워커 토크나이저 코드를 못 불러옴({INFERENCE_DIR / 'worker'}): {e}") from e
    tok = Tokenizer.from_file(str(folder / "tokenizer.json"))
    tok.no_truncation()   # 워커와 같게: 자르기는 M2InputBuilder가 한다
    tok.no_padding()
    try:
        return _TokenizerAdapter(tok, str(folder))
    except Exception as e:  # noqa: BLE001 - 워커의 ModelLoadError(특수 토큰 없음) 등
        raise SystemExit(f"워커 방식으로 토크나이저를 읽지 못함({folder}): {e}") from e


def build_ids(builder, q: Sequence[str], s: Sequence[str], ev: Sequence[list[str]], m1: Sequence[str], desc: str,
              chunk: int = 2000) -> list[list[int]]:
    """M2InputBuilder 입력(패딩 전)을 chunk개씩 만들며 진행 막대를 올린다"""
    ids: list[list[int]] = []
    for i in progress(range(0, len(q), chunk), total=-(-len(q) // chunk), desc=desc, unit="묶음"):
        ids += builder(q[i:i + chunk], s[i:i + chunk], ev[i:i + chunk], m1[i:i + chunk])["input_ids"]
    return ids


def compare_inputs(train_ids: Sequence[list[int]], worker_ids: Sequence[list[int]]) -> dict[str, Any]:
    """학습 토크나이저 입력과 워커 토크나이저 입력을 문장마다 비교. 원문은 남기지 않고 위치(검증 묶음 행 번호)만"""
    if len(train_ids) != len(worker_ids):
        raise ValueError(f"입력 수가 다름: {len(train_ids)} · {len(worker_ids)}")
    diff = [i for i, (a, b) in enumerate(zip(train_ids, worker_ids)) if a != b]
    return {"inputs": len(train_ids), "mismatch": len(diff), "first_mismatch_rows": diff[:5], "same": not diff,
            "worker_code": "ai/inference/worker/engines/onnx.py _TokenizerAdapter (tokenizers 라이브러리)"}


def check_tokenizer_dir(folder: Path, data_dir: Path, limit: int, seed: int) -> int:
    """이미 만든 M2 폴더만 확인: 폴더의 토크나이저를 transformers와 워커 방식으로 각각 읽어 검증 묶음 입력이 같은지.
    모델 · 폴더 파일은 건드리지 않는다. 같으면 0, 다르면 5"""
    from transformers import AutoTokenizer  # noqa: PLC0415

    from m2_evidence import M2InputBuilder  # noqa: PLC0415
    from train_m2 import PairSet, load_split  # noqa: PLC0415

    meta = read_json(folder / "meta.json")
    if meta.get("model") != "M2" or not (folder / "tokenizer.json").is_file():
        raise SystemExit(f"{folder}: export_m2_onnx.py가 만든 M2 폴더가 아닙니다 (meta.json · tokenizer.json)")
    ib = meta.get("input_builder") or {}
    kw = {k: int(ib[k]) for k in ("max_sentence", "max_evidence", "max_m1", "min_question") if ib.get(k) is not None}
    max_len = int(meta.get("max_len", 512))
    log.info("1/2 토크나이저 읽기 (%s: transformers · 워커 방식)", folder)
    train_b = M2InputBuilder(AutoTokenizer.from_pretrained(folder), max_len=max_len, **kw)
    worker_b = M2InputBuilder(worker_tokenizer(folder), max_len=max_len, **kw)
    log.info("2/2 검증 묶음 입력 비교 (%s)", data_dir)
    ds = PairSet(load_split("valid", limit, seed, str(data_dir)))
    res = compare_inputs(build_ids(train_b, ds.q, ds.s, ds.ev, ds.m1, "학습 토크나이저 입력"),
                         build_ids(worker_b, ds.q, ds.s, ds.ev, ds.m1, "워커 토크나이저 입력"))
    log_tokenizer_check(res)
    return 0 if res["same"] else EXIT_TOKENIZER


def log_tokenizer_check(res: dict[str, Any]) -> None:
    if res["same"]:
        log.info("토크나이저 확인: 입력 %d개 모두 같음 (학습 transformers = 워커 tokenizers)", res["inputs"])
    else:
        log.error("토크나이저 다름: 입력 %d개 중 %d개가 다름 (검증 묶음 행 %s …). 워커가 학습과 다른 입력으로 판정합니다",
                  res["inputs"], res["mismatch"], res["first_mismatch_rows"])


# ---------------------------------------------------------------- 추론
def torch_logits(model, builder, ids: Sequence[list[int]], device, batch: int = 32) -> tuple[np.ndarray, np.ndarray]:
    import torch  # noqa: PLC0415
    model.to(device)
    risk, ev = [], []
    with torch.inference_mode():
        for s in progress(range(0, len(ids), batch), total=-(-len(ids) // batch), desc="원래 모델", unit="묶음"):
            enc = builder.pad({"input_ids": list(ids[s:s + batch]), "attention_mask": [[1] * len(x) for x in ids[s:s + batch]]})
            r, e = model(torch.tensor(enc["input_ids"], device=device), torch.tensor(enc["attention_mask"], device=device))
            risk.append(r.float().cpu().numpy())
            ev.append(e.float().cpu().numpy())
    model.to("cpu")
    return np.concatenate(risk), np.concatenate(ev)


def ort_one(sess, ids: list[int]) -> tuple[np.ndarray, np.ndarray]:
    """워커처럼 한 문장씩, 패딩 없이 (int8 동적 양자화는 묶으면 값이 조금 달라짐)"""
    x = np.asarray([ids], dtype=np.int64)
    r, e = sess.run(["risk_logits", "evidence_logits"], {"input_ids": x, "attention_mask": np.ones_like(x)})
    return r[0], e[0]


def ort_logits(sess, ids: Sequence[list[int]], desc: str) -> tuple[np.ndarray, np.ndarray]:
    out = [ort_one(sess, x) for x in progress(ids, total=len(ids), desc=desc, unit="문장")]
    return np.stack([r for r, _ in out]), np.stack([e for _, e in out])


def answer_latency(sess, builder, searcher, d, n_answers: int, k: int, seed: int = 42) -> dict[str, Any]:
    """답변 단위(최대 20문장): 문장마다 근거 검색 → 입력 맞추기 → int8 판정. 워커와 같은 순서 · 같은 검색 함수"""
    keys = list(dict.fromkeys(d["answer_key"]))
    random.Random(seed).shuffle(keys)
    keys = keys[:n_answers]
    rows = d.groupby("answer_key", sort=False).indices
    first = d.iloc[rows[keys[0]][:1]]
    ort_one(sess, builder([first.question.iat[0]], [first.sentence.iat[0]], [[]], [""])["input_ids"][0])  # 첫 호출 준비
    search_ms, answer_ms = [], []
    for key in progress(keys, total=len(keys), desc="속도 (답변 단위)", unit="답변"):
        part = d.iloc[rows[key][:MAX_ANSWER_SENTENCES]]
        total = 0.0
        for q, s, m in zip(part.question, part.sentence, part.m1_text.fillna("") if "m1_text" in part else [""] * len(part)):
            t0 = time.perf_counter()
            hits = searcher.relevant(searcher.search([s], k=k)[0])
            t1 = time.perf_counter()
            ort_one(sess, builder([q], [s], [[h.text for h in hits]], [m])["input_ids"][0])
            t2 = time.perf_counter()
            search_ms.append((t1 - t0) * 1000)
            total += (t2 - t0) * 1000
        answer_ms.append(total)

    def pct(xs, q):
        return round(float(np.percentile(xs, q)), 1)
    return {"answers": len(answer_ms), "sentences": len(search_ms),
            "search_ms_per_sentence": {"p50": pct(search_ms, 50), "p95": pct(search_ms, 95)},
            "answer_ms": {"p50": pct(answer_ms, 50), "p95": pct(answer_ms, 95), "max": round(float(max(answer_ms)), 1)},
            "limits": {"search_p95_ms": LIMIT_SEARCH_MS, "answer_p95_ms": LIMIT_ANSWER_MS},
            "within_limits": pct(search_ms, 95) <= LIMIT_SEARCH_MS and pct(answer_ms, 95) <= LIMIT_ANSWER_MS}


# ---------------------------------------------------------------- 실행
def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="M2 → ONNX int8 (워커 M2 모델 폴더)")
    ap.add_argument("--src", type=Path, help="train_m2.py 결과 폴더 (model.pt · 토크나이저 · labels.json)")
    ap.add_argument("--build_key", help="폴더 · 기록 이름 (예: 20261203-01)")
    ap.add_argument("--check_tokenizer", type=Path, metavar="M2폴더",
                    help="변환 없이 이미 만든 M2 폴더의 토크나이저만 확인 (학습 transformers = 워커 tokenizers)")
    ap.add_argument("--out", type=Path, help="결과 폴더 (기본 data/models/m2/<build_key>)")
    ap.add_argument("--data_dir", type=Path, default=common.DATA_DIR / "processed" / "m2_evidence",
                    help="검증 묶음 폴더 (train_m2.py와 같은 입력: valid.parquet · meta.json)")
    ap.add_argument("--index_dir", type=Path, help="근거 색인 폴더 (기본: 검증 묶음 meta.json의 index_version)")
    ap.add_argument("--limit", type=int, default=0, help="검증 묶음을 답변 이 개수로 줄임 (0 = 전부, 동작 확인용)")
    ap.add_argument("--latency_answers", type=int, default=50, help="속도를 잴 답변 수 (0 = 재지 않음)")
    ap.add_argument("--threads", type=int, default=2, help="속도 잴 때 CPU 스레드 (워커 VM vCPU 2)")
    ap.add_argument("--k", type=int, default=common.TOP_K, help="문장마다 근거 수 (학습 데이터와 같게)")
    ap.add_argument("--device", default="auto", help="원래 모델을 돌릴 장치 (auto · cuda · cpu)")
    ap.add_argument("--version_id", type=int, default=0, help="MODEL_VERSION.VERSION_ID (DB 등록 전 0)")
    ap.add_argument("--keep_fp32", action="store_true", help="fp32 ONNX도 결과 폴더에 남김 (워커는 안 씀)")
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args(argv)
    if a.check_tokenizer:
        return check_tokenizer_dir(a.check_tokenizer, a.data_dir, a.limit, a.seed)
    if not a.src or not a.build_key:
        ap.error("--src와 --build_key가 필요합니다 (토크나이저만 확인하려면 --check_tokenizer)")
    t_all = time.time()

    import onnxruntime  # noqa: PLC0415
    import tokenizers  # noqa: PLC0415
    import torch  # noqa: PLC0415
    import transformers  # noqa: PLC0415
    from transformers import AutoTokenizer  # noqa: PLC0415

    from m2_evidence import M2InputBuilder  # noqa: PLC0415  학습 · 워커와 같은 입력 맞추기
    from train_m2 import (EVIDENCE, NO_AUX, RISK, SAFE, PairSet, answer_scores, evidence_scores,  # noqa: PLC0415
                          load_split, pick_device, sentence_scores)

    labels = read_json(a.src / "labels.json")
    if list(labels.get("risk_type", [])) != list(RISK) or list(labels.get("evidence", [])) != list(EVIDENCE):
        raise SystemExit(f"{a.src}의 라벨 순서가 지금 train_m2.py와 다릅니다: {labels.get('risk_type')} · {labels.get('evidence')}")
    if not (a.src / "model.pt").is_file():
        raise SystemExit(f"{a.src / 'model.pt'} 가 없습니다. 먼저 python ai/training/m2/train_m2.py")
    max_len = int(labels.get("max_len", 512))
    tok = AutoTokenizer.from_pretrained(a.src)
    if not tok.is_fast:
        raise SystemExit("빠른 토크나이저(tokenizer.json)가 필요합니다")
    builder = M2InputBuilder(tok, max_len=max_len)
    data_meta = read_json(a.data_dir / "meta.json")
    out = a.out or common.DATA_DIR / "models" / "m2" / a.build_key
    out.mkdir(parents=True, exist_ok=True)

    log.info("1/6 모델 읽기 (%s)", a.src)
    model = build_model(a.src, labels)
    with tempfile.TemporaryDirectory() as tmp:
        fp32 = Path(tmp) / "model_fp32.onnx"
        log.info("2/6 ONNX 내보내기 · int8 양자화")
        export_onnx(model, builder, fp32)
        quantize(fp32, out / "model.onnx")
        tok.save_pretrained(tmp)
        for name in TOKENIZER_FILES:
            if (Path(tmp) / name).is_file():
                shutil.copy(Path(tmp) / name, out / name)
        if a.keep_fp32:
            shutil.copy(fp32, out / "model_fp32.onnx")
    files = [n for n in ("model.onnx", *TOKENIZER_FILES) if (out / n).is_file()]

    log.info("3/6 검증 묶음으로 원래 모델 · int8 비교 (%s)", a.data_dir)
    d = load_split("valid", a.limit, a.seed, str(a.data_dir))
    ds = PairSet(d)
    ids = build_ids(builder, ds.q, ds.s, ds.ev, ds.m1, "학습 토크나이저 입력")   # train_m2.py 평가(full)와 같은 입력, 패딩 전
    worker_builder = M2InputBuilder(worker_tokenizer(out), max_len=max_len)          # 워커와 같은 토크나이저 · 같은 결과 폴더 파일
    ids_w = build_ids(worker_builder, ds.q, ds.s, ds.ev, ds.m1, "워커 토크나이저 입력")
    tok_check = compare_inputs(ids, ids_w)
    log_tokenizer_check(tok_check)
    y = d["label"].to_numpy()
    aux = np.asarray(ds.aux)
    device = pick_device(a.device)
    lr_pt, le_pt = torch_logits(model, builder, ids, device)
    sess8 = ort_session(out / "model.onnx")
    lr_8, le_8 = ort_logits(sess8, ids_w, "int8 (워커처럼 한 문장씩)")
    pr_pt, pr_8 = softmax(lr_pt), softmax(lr_8)
    m_pt = {**sentence_scores(y, pr_pt), "evidence": evidence_scores(aux, softmax(le_pt))}
    m_8 = {**sentence_scores(y, pr_8), "evidence": evidence_scores(aux, softmax(le_8))}
    drop = {"macro_f1": round(m_pt["macro_f1"] - m_8["macro_f1"], 4),
            "risk_recall": round(m_pt["risk_recall"] - m_8["risk_recall"], 4)}
    ok_drop = all(v <= MAX_DROP for v in drop.values())

    log.info("4/6 위험 유형별 기준값 (int8 확률, 검증 묶음)")
    thr = thresholds_by_type(pr_8, y)
    flag = flagged(pr_8, thr)
    at_thr = {**flag_scores(y, flag, SAFE), "answer": answer_scores(d, flag),
              "per_type_recall": {n: round(float((pr_8[y == k, k] >= thr[n]).mean()), 4) if (y == k).any() else 0.0
                                  for k, n in enumerate(RISK_API) if n in thr}}

    latency: dict[str, Any] = {"skipped": "--latency_answers 0"}
    if a.latency_answers:
        index_dir = a.index_dir or common.INDEX_DIR / str(data_meta.get("index_version", f"evidence-{common.DATA_VERSION}"))
        log.info("5/6 속도 (근거 색인 %s, CPU %d스레드, 답변 %d개)", index_dir, a.threads, a.latency_answers)
        from search_evidence import EvidenceSearcher  # noqa: PLC0415  워커(worker/evidence.py)와 같은 검색
        searcher = EvidenceSearcher.load(index_dir)
        latency = {"index_version": searcher.meta.get("index_version", index_dir.name), "threads": a.threads,
                   **answer_latency(ort_session(out / "model.onnx", a.threads), worker_builder, searcher, d, a.latency_answers,
                                    a.k, a.seed)}
    else:
        log.info("5/6 속도 재기 건너뜀")
    ok_speed = latency.get("within_limits", True)

    log.info("6/6 meta.json")
    meta = {
        "model": "M2", "engine": "onnx", "build_key": a.build_key, "version_id": a.version_id,
        "base_model": labels.get("base_model"),
        "method": "KLUE-RoBERTa 교차 인코더 미세조정 → ONNX opset 17 → int8 동적 양자화",
        "source": {"dir": str(a.src.resolve()), "model_pt_sha256": sha256(a.src / "model.pt"),
                   "trained_with": labels.get("trained_with")},
        "labels": {"risk": dict(zip(RISK, RISK_API)), "risk_order": list(RISK_API),
                   "evidence": dict(zip(EVIDENCE, VERDICT_API)), "evidence_order": list(VERDICT_API)},
        "inputs": ["input_ids", "attention_mask"], "outputs": ["risk_logits", "evidence_logits"], "max_len": max_len,
        "input_builder": {"code": "ai/training/m2/m2_evidence.py M2InputBuilder (토크나이저: 이 폴더 tokenizer.json. "
                                  "학습 · 원래 모델은 transformers, 워커 · int8은 tokenizers 라이브러리, 같은지 tokenizer_check)",
                          "format": labels.get("input"), "m1_text": labels.get("m1_text"),
                          "max_sentence": builder.max_sentence, "max_evidence": builder.max_evidence,
                          "max_m1": builder.max_m1, "min_question": builder.min_question},
        "evidence_search": {"index_version": data_meta.get("index_version"), "k": data_meta.get("k", a.k),
                            "evidence_mix": data_meta.get("evidence_mix"),
                            "no_evidence_score": data_meta.get("no_evidence_score")},
        "m1_model": data_meta.get("m1_model"),
        "tokenizer_check": tok_check,
        "thresholds": thr,
        "threshold_rule": f"검증 묶음 int8 확률. {' · '.join(RECALL_TYPES)}: 유형 재현율 {TARGET_RECALL}, "
                          f"{' · '.join(F1_TYPES)}: F1 최대 (내부 API 초안). flagged = 위험 4종 중 하나라도 기준값 이상",
        "metrics": {"valid_n": len(y), "valid_answers": int(d["answer_key"].nunique()), "torch": m_pt, "onnx_int8": m_8,
                    "int8_drop_vs_torch": drop, "int8_within_1pp": ok_drop,
                    "agreement_int8_vs_torch": round(float((pr_8.argmax(1) == pr_pt.argmax(1)).mean()), 4),
                    "max_prob_diff_int8_vs_torch": round(float(np.abs(pr_8 - pr_pt).max()), 5),
                    "onnx_int8_at_thresholds": at_thr, "evidence_labeled": int((aux != NO_AUX).sum())},
        "latency": latency,
        "versions": {"torch": torch.__version__, "transformers": transformers.__version__,
                     "onnxruntime": onnxruntime.__version__, "tokenizers": tokenizers.__version__},
        "git_commit": common.git_commit(),
        "created": time.strftime("%Y-%m-%d %H:%M"),
        "seconds": round(time.time() - t_all, 1),
        "files": {n: sha256(out / n) for n in files},
    }
    write_json(out / "meta.json", meta)

    log.info("원래 모델 → int8: Macro-F1 %.4f → %.4f, 위험 재현율 %.4f → %.4f",
             m_pt["macro_f1"], m_8["macro_f1"], m_pt["risk_recall"], m_8["risk_recall"])
    log.info("기준값 %s → 검증 위험 재현율 %.4f, 안전 문장 오경보 %.4f",
             thr, at_thr["risk_recall"], at_thr["safe_false_alarm"])
    if "answer_ms" in latency:
        log.info("속도: 문장 근거 검색 p95 %.1fms (기준 %.0f), 답변 1건 p95 %.1fms (기준 %.0f)",
                 latency["search_ms_per_sentence"]["p95"], LIMIT_SEARCH_MS, latency["answer_ms"]["p95"], LIMIT_ANSWER_MS)
    log.info("%s: int8 하락 Macro-F1 %+.4f, 위험 재현율 %+.4f (기준 %.2f)",
             "통과" if ok_drop else "기준 넘음", drop["macro_f1"], drop["risk_recall"], MAX_DROP)
    log.info("결과 폴더: %s (%.0f초)", out, meta["seconds"])
    if not tok_check["same"]:
        return EXIT_TOKENIZER
    if not ok_drop:
        return 3
    return 0 if ok_speed else 4


if __name__ == "__main__":
    sys.exit(main())
