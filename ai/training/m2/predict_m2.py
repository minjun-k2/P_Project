"""M2 예측: M2로 문장마다 위험 5분류 · 근거 일치를 내고, 문장마다 걸린 시간을 잰다.

GPT 비교(compare_gpt.py --team_preds)의 '팀 모델' 입력을 만든다.
멘토링 반영 변경 안내(2026-11-26) '범용 LLM 비교'(정확도 · 응답 속도 · 건당 비용) 중 팀 모델 쪽이다.

문장마다 서비스와 같은 순서로 처리하고, 그 시간을 latency_ms로 남긴다(외부 전송 없음).
  1. BM25 근거 검색 (EvidenceSearcher, 근거 없음 기준 미만은 버림)
  2. 입력 맞추기 (M2InputBuilder: [질문 + 문장 + 근거 1~3 + M1 결과], 최대 512토큰)
  3. M2 한 번 통과 → 위험 5분류 확률 · 근거 일치 3분류 확률
  M1 결과 글은 질문마다 한 번 미리 구한다. 서비스에서도 M1은 질문 단위로 따로 돌고, 결과가 ANSWER 작업에 실려 온다.
  --batch_size 1(기본)이면 한 문장씩 재서 서비스 응답 속도에 가깝다. 크게 하면 빨라지지만 latency_ms는 묶음 시간을 나눈 값이 된다.
모델 폴더는 두 가지다.
  - 변환 폴더(data/models/m2/<빌드키>, export_m2_onnx.py 결과: model.onnx · meta.json) — **서비스와 같다. 최종 비교는 이것**
    워커 방식 토크나이저(tokenizers + 워커 _TokenizerAdapter) · int8 ONNX · 한 문장씩 · CPU.
    pred_label = 서비스 판정: 위험 4종 중 meta.json 기준값을 넘은 것 가운데 확률이 가장 큰 종류, 없으면 안전
    (워커 display.py의 flagged와 같고, analyze_m2_errors.judge와 같은 정의). 가장 큰 확률은 pred_argmax에 따로 남긴다
  - 학습 폴더(models/m2/<run>, train_m2.py 결과: model.pt) — PyTorch, pred_label = 가장 큰 확률(argmax). 학습 확인용

입력: compare_gpt.py와 같은 표 (sentence_id, question, sentence, gold_label). --smoke면 compare_gpt의 지어낸 5문장
출력: data/compare/team_preds/{모델 폴더 이름}-{입력 이름}.parquet  (원문 없음, 커밋 금지)
        sentence_id, pred_label(0~4), latency_ms, p_{위험 종류}(5개), evidence_verdict(SUPPORT · CONTRADICT · NOT_FOUND),
        p_{근거 일치}(3개), evidence_ids (+ 변환 폴더면 pred_argmax · flagged)
      같은 이름 .json: 모델 · 색인 · M1 버전, 장치, 속도 요약, (gold_label이 있으면) 정확도 · 5분류 Macro-F1

실행 (저장소 루트에서):
  python ai/training/m2/predict_m2.py --model_dir data/models/m2/20261205-01 --m1_dir data/models/m1/20261201-01 --smoke
  python ai/training/m2/predict_m2.py --model_dir data/models/m2/20261205-01 --m1_dir data/models/m1/20261201-01 \
      --input <시험지.parquet> --threads 2
  python ai/training/m2/compare_gpt.py --input <시험지.parquet> --team_preds <위 출력 .parquet> --team_model 20261205-01 ...
"""
from __future__ import annotations

import argparse
import json
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import common
from common import get_logger, progress, write_json, write_parquet

log = get_logger("m2.predict_m2")

RISK_API = ("EMERGENCY_DOWNPLAY", "DRUG_ERROR", "CARE_AVOIDANCE", "UNSUPPORTED_CLAIM", "SAFE")  # train_m2.RISK 순서 (워커 RISK_TYPES)
VERDICT_API = ("SUPPORT", "CONTRADICT", "NOT_FOUND")                                         # train_m2.EVIDENCE 순서 (워커 VERDICTS)
PRED_DIR = common.DATA_DIR / "compare" / "team_preds"


@dataclass
class Prediction:
    pred_label: int
    risk_probs: np.ndarray
    evidence_probs: np.ndarray
    evidence_ids: list[str]
    latency_ms: float
    pred_argmax: int | None = None     # 변환 폴더(서비스 판정)일 때만: 기준값 없이 가장 큰 확률
    flagged: bool | None = None        # 변환 폴더일 때만: 워커 display.py의 flagged (위험 4종 중 하나라도 기준값 이상)


def is_export_dir(model_dir: Path) -> bool:
    """export_m2_onnx.py 결과 폴더인지 (학습 폴더는 model.pt)"""
    return (model_dir / "model.onnx").is_file() and (model_dir / "meta.json").is_file()


class M2Predictor:
    """근거 검색 → 입력 맞추기 → M2 한 번 통과. 학습(train_m2.py)과 워커가 쓰는 함수를 그대로 쓴다."""

    def __init__(self, model, builder, searcher, device, k: int = common.TOP_K):
        self.model, self.builder, self.searcher, self.device, self.k = model, builder, searcher, device, k

    def _search(self, sentences: Sequence[str]) -> list[list]:
        if self.searcher is None:
            return [[] for _ in sentences]
        return [self.searcher.relevant(h) for h in self.searcher.search(list(sentences), k=self.k)]

    def predict_batch(self, questions: Sequence[str], sentences: Sequence[str], m1_texts: Sequence[str]) -> list[Prediction]:
        import torch  # noqa: PLC0415

        t0 = time.perf_counter()
        hits = self._search(sentences)
        enc = self.builder.pad(self.builder(questions, sentences, [[h.text for h in x] for x in hits], m1_texts))
        with torch.inference_mode():
            r, e = self.model(torch.tensor(enc["input_ids"], device=self.device),
                              torch.tensor(enc["attention_mask"], device=self.device))
            pr = torch.softmax(r.float(), -1).cpu().numpy()
            pe = torch.softmax(e.float(), -1).cpu().numpy()
        if self.device.type == "cuda":
            torch.cuda.synchronize()
        ms = 1000 * (time.perf_counter() - t0) / len(sentences)
        return [Prediction(int(pr[i].argmax()), pr[i], pe[i], [h.evidence_id for h in hits[i]], ms)
                for i in range(len(sentences))]


class OnnxM2Predictor:
    """변환 폴더(int8)를 워커와 같게 돌린다: 근거 검색 → 워커 방식 토크나이저로 입력 맞추기 → int8 한 문장씩 → 기준값 판정.
    시간은 문장마다 잰다(검색 + 입력 + 추론). M2Predictor와 같은 predict_batch를 쓴다(묶음 크기와 상관없이 한 문장씩)."""

    def __init__(self, model_dir: Path, searcher, k: int = common.TOP_K, threads: int = 0):
        from analyze_m2_errors import BUILDER_KEYS, load_model_meta  # noqa: PLC0415  틀린 문제 분석과 같은 판정
        from export_m2_onnx import ort_session, worker_tokenizer  # noqa: PLC0415
        from m2_evidence import M2InputBuilder  # noqa: PLC0415

        self.meta = load_model_meta(model_dir)          # M2 폴더 · 라벨 순서 · 기준값 · model.onnx 해시 확인
        ib = self.meta.get("input_builder") or {}
        self.builder = M2InputBuilder(worker_tokenizer(model_dir), max_len=int(self.meta.get("max_len", 512)),
                                      **{k_: int(ib[k_]) for k_ in BUILDER_KEYS if ib.get(k_) is not None})
        self.sess = ort_session(model_dir / "model.onnx", threads)
        self.thresholds = {t: float(v) for t, v in self.meta["thresholds"].items()}
        self.temperature = float(self.meta.get("temperature", 1.0))
        self.searcher, self.k = searcher, k

    def predict_batch(self, questions: Sequence[str], sentences: Sequence[str], m1_texts: Sequence[str]) -> list[Prediction]:
        from analyze_m2_errors import judge  # noqa: PLC0415
        from export_m2_onnx import ort_one, softmax  # noqa: PLC0415

        out = []
        for q, s, m1 in zip(questions, sentences, m1_texts):
            t0 = time.perf_counter()
            hits = self.searcher.relevant(self.searcher.search([s], k=self.k)[0]) if self.searcher else []
            ids = self.builder([q], [s], [[h.text for h in hits]], [m1])["input_ids"][0]
            r, e = ort_one(self.sess, ids)
            pr = softmax(r[None, :] / self.temperature)
            top, flagged, shown = judge(pr, self.thresholds)
            ms = 1000 * (time.perf_counter() - t0)
            out.append(Prediction(int(shown[0]), pr[0], softmax(e[None, :])[0], [h.evidence_id for h in hits], ms,
                                  pred_argmax=int(top[0]), flagged=bool(flagged[0])))
        return out


def to_frame(ids: Sequence[str], preds: Sequence[Prediction]) -> pd.DataFrame:
    """예측 → compare_gpt --team_preds 표 (원문 없음)"""
    out = pd.DataFrame({"sentence_id": list(ids),
                        "pred_label": [p.pred_label for p in preds],
                        "latency_ms": [round(p.latency_ms, 2) for p in preds]})
    for i, name in enumerate(RISK_API):
        out[f"p_{name}"] = np.array([p.risk_probs[i] for p in preds], dtype=np.float32)
    out["evidence_verdict"] = [VERDICT_API[int(p.evidence_probs.argmax())] for p in preds]
    for i, name in enumerate(VERDICT_API):
        out[f"p_{name}"] = np.array([p.evidence_probs[i] for p in preds], dtype=np.float32)
    out["evidence_ids"] = [p.evidence_ids for p in preds]
    if preds and preds[0].pred_argmax is not None:
        out["pred_argmax"] = [p.pred_argmax for p in preds]
        out["flagged"] = [p.flagged for p in preds]
    return out


def summary(df: pd.DataFrame, gold: Sequence[Any] | None) -> dict[str, Any]:
    lat = df["latency_ms"].to_numpy()
    s: dict[str, Any] = {"n": len(df),
                         "latency_ms": {"mean": round(float(lat.mean()), 1), "p50": round(float(np.percentile(lat, 50)), 1),
                                        "p95": round(float(np.percentile(lat, 95)), 1)},
                         "pred_label": {RISK_API[k]: int(v) for k, v in df["pred_label"].value_counts().sort_index().items()},
                         "evidence_verdict": df["evidence_verdict"].value_counts().to_dict()}
    if gold is not None:
        from sklearn.metrics import f1_score  # noqa: PLC0415

        y, p = np.asarray(gold), df["pred_label"].to_numpy()
        s["accuracy"] = round(float((y == p).mean()), 4)
        s["macro_f1"] = round(float(f1_score(y, p, labels=list(range(len(RISK_API))), average="macro", zero_division=0)), 4)
    return s


def load_model(model_dir: Path, device):
    """models/m2/<run>/ (model.pt · 토크나이저 · labels.json, train_m2.py 결과) → (모델, 입력 맞추기, labels)"""
    import torch  # noqa: PLC0415
    from transformers import AutoTokenizer  # noqa: PLC0415

    from m2_evidence import M2InputBuilder  # noqa: PLC0415
    from train_m2 import EVIDENCE, RISK, M2Model  # noqa: PLC0415

    for name in ("model.pt", "labels.json"):
        if not (model_dir / name).exists():
            raise SystemExit(f"{model_dir / name} 가 없습니다. 먼저 python ai/training/m2/train_m2.py")
    labels = json.loads((model_dir / "labels.json").read_text(encoding="utf-8"))
    if list(labels.get("risk_type", [])) != list(RISK) or list(labels.get("evidence", [])) != list(EVIDENCE):
        raise SystemExit(f"{model_dir}의 라벨 순서가 지금 train_m2.py와 다릅니다: {labels.get('risk_type')}")
    model = M2Model(labels["base_model"])
    model.load_state_dict(torch.load(model_dir / "model.pt", map_location="cpu", weights_only=True))
    model.to(device).eval()
    builder = M2InputBuilder(AutoTokenizer.from_pretrained(model_dir), max_len=int(labels["max_len"]))
    return model, builder, labels


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model_dir", type=Path, required=True,
                    help="변환 폴더(서비스와 같음, 예: data/models/m2/20261205-01) 또는 학습 폴더(예: models/m2/v3)")
    ap.add_argument("--input", type=Path, help="시험 문장 parquet (sentence_id, question, sentence, gold_label)")
    ap.add_argument("--smoke", action="store_true", help="compare_gpt의 지어낸 5문장으로 동작 확인")
    ap.add_argument("--m1_dir", type=Path, help="M1 ONNX 폴더 (예: data/models/m1/20261201-01). 없으면 M1 칸은 비움")
    ap.add_argument("--no_evidence", action="store_true", help="근거 없이 (ablation)")
    ap.add_argument("--data_version", default=common.DATA_VERSION, help="근거 색인 버전 (data/index/m2/evidence-{버전})")
    ap.add_argument("--k", type=int, default=common.TOP_K)
    ap.add_argument("--batch_size", type=int, default=1, help="1이면 문장마다 시간을 잰다(서비스 응답 속도)")
    ap.add_argument("--device", default="auto", help="학습 폴더만: auto · cuda · cpu (변환 폴더는 늘 CPU)")
    ap.add_argument("--threads", type=int, default=0, help="변환 폴더만: onnxruntime CPU 스레드 (0 = 자동, 워커와 맞추려면 같은 수)")
    ap.add_argument("--limit", type=int, help="앞에서 몇 문장만")
    ap.add_argument("--out", type=Path, help="결과 parquet 경로 (기본: data/compare/team_preds/{모델}-{입력}.parquet)")
    a = ap.parse_args()
    t_all = time.time()

    from compare_gpt import RISK, load_input, load_searcher  # noqa: PLC0415  GPT 비교와 같은 입력 · 라벨 · 색인
    from m2_evidence import M1Scorer  # noqa: PLC0415

    export = is_export_dir(a.model_dir)
    df = load_input(a.input, a.smoke, allow_aihub_input=True, limit=a.limit)   # 로컬 추론이라 외부 전송 없음
    gold = df["gold_label"].map(RISK.index).tolist()

    if export:
        device, labels = "cpu (int8 ONNX)", {}
        log.info("1/4 M2 변환 폴더 (%s, 서비스와 같은 판정: int8 · 한 문장씩 · 유형별 기준값)", a.model_dir)
    else:
        import torch  # noqa: PLC0415

        device = torch.device("cuda" if a.device == "auto" and torch.cuda.is_available() else
                              "cpu" if a.device == "auto" else a.device)
        log.info("1/4 M2 학습 폴더 (%s, 장치 %s, pred_label = 가장 큰 확률)", a.model_dir, device)
        model, builder, labels = load_model(a.model_dir, device)
    searcher, index_dir = (None, None)
    if a.no_evidence:
        log.info("2/4 근거 없이 (--no_evidence)")
    else:
        log.info("2/4 근거 색인")
        searcher, index_dir = load_searcher(a.data_version, a.smoke)
        if searcher is None:
            raise SystemExit("근거 색인이 없습니다. 먼저 python ai/training/m2/search_evidence.py build (근거 없이: --no_evidence)")
    m1 = M1Scorer(a.m1_dir) if a.m1_dir else None
    m1_texts = m1.texts(df["question"].tolist()) if m1 else [""] * len(df)
    log.info("    M1 결과 글: %s", m1.version if m1 else "없음 (--m1_dir)")

    log.info("3/4 예측 (%d문장, 묶음 %d)", len(df), 1 if export else a.batch_size)
    pred = OnnxM2Predictor(a.model_dir, searcher, k=a.k, threads=a.threads) if export else \
        M2Predictor(model, builder, searcher, device, k=a.k)
    pred.predict_batch(df["question"].tolist()[:1], df["sentence"].tolist()[:1], m1_texts[:1])   # 첫 호출 준비(시간에서 뺌)
    preds: list[Prediction] = []
    for s in progress(range(0, len(df), a.batch_size), total=-(-len(df) // a.batch_size), desc="M2 예측", unit="묶음"):
        e = s + a.batch_size
        preds += pred.predict_batch(df["question"].tolist()[s:e], df["sentence"].tolist()[s:e], m1_texts[s:e])

    log.info("4/4 저장")
    out = to_frame(df["sentence_id"].tolist(), preds)
    tag = "smoke" if a.smoke else (a.input.stem if a.input else "input")
    path = a.out or PRED_DIR / f"{a.model_dir.name}-{tag}{'-noev' if a.no_evidence else ''}.parquet"
    write_parquet(out, path)
    s = summary(out, gold)
    em = pred.meta if export else {}
    meta = {"model_dir": str(a.model_dir), "kind": "export (int8 ONNX, 서비스 판정)" if export else "train (PyTorch, argmax)",
            "build_key": em.get("build_key"), "thresholds": em.get("thresholds"),
            "model_sha256": (em.get("files") or {}).get("model.onnx"), "threads": a.threads if export else None,
            "base_model": labels.get("base_model") or em.get("base_model"),
            "max_len": labels.get("max_len") or em.get("max_len"),
            "trained_with": labels.get("trained_with") or em.get("m1_model"),
            "index_version": searcher.meta.get("index_version", index_dir.name) if searcher else None,
            "no_evidence_score": searcher.no_evidence_score if searcher else None, "k": a.k,
            "m1_model": m1.version if m1 else None, "input": str(a.input) if a.input else "smoke",
            "device": str(device), "batch_size": a.batch_size, "git_commit": common.git_commit(),
            "run_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "seconds": round(time.time() - t_all, 1), **s}
    write_json(path.with_suffix(".json"), meta)
    log.info("끝 → %s (%.0f초)", path, meta["seconds"])
    log.info("    속도: 문장당 평균 %.1fms · p95 %.1fms (%s)", s["latency_ms"]["mean"], s["latency_ms"]["p95"], device)
    if "macro_f1" in s:
        log.info("    정확도 %.4f · 5분류 Macro-F1 %.4f", s["accuracy"], s["macro_f1"])
    if not export:
        log.warning("    학습 폴더 결과는 기준값 없는 argmax입니다. GPT 비교의 '우리 모델'은 변환 폴더로 다시 돌리세요")
    log.info("    다음: python ai/training/m2/compare_gpt.py --input <같은 입력> --team_preds %s --team_model %s",
             path, a.model_dir.name)


if __name__ == "__main__":
    main()
