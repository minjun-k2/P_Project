"""M2 근거 입력 · 근거 일치 보조 라벨 (멘토링 반영 변경 안내 2026-11-26 '바뀐 처리 흐름 4~5', 역할: 임경섭).

새 M2는 [질문 + 문장 + 근거 + M1 결과]를 함께 읽고 위험 5분류 확률과 근거 일치 보조 출력(맞음 · 다름 · 근거 없음)을 낸다.
이 파일은 그 입력과 보조 라벨을 만들고, M2 학습(ai/training/m2/train_m2.py)과 워커가 같은 함수(m1_text · M2InputBuilder)를 쓴다.

1. 근거 붙이기 (attach_evidence)
   문장마다 search_evidence.EvidenceSearcher로 근거 3개(기본 출처 섞기: 의학지식 1자리)를 찾고, 근거 없음 기준 미만은 뺀다.
   같은 질문 파일의 의료진 답변은 빼고 찾는다(answer_key 'split:file:순번' → 'split:file'). 위험 변형은 원래 답변에서
   나오므로, 원래 답변이 근거로 붙으면 정답이 샌다(변경 안내).
2. 근거 일치 보조 라벨 (evidence_label) — 0 맞음 · 1 다름 · 2 근거 없음 (common.VERDICTS 순서)
   - 근거 없음 기준을 넘는 근거가 하나도 없으면 2 근거 없음
   - 위험 변형 문장(role = risk)은 1 다름: 의료진 답변을 위험하게 바꾼 문장이라 같은 질환의 의료진 답변 · 의학지식과 어긋난다
   - 짝 변형 문장(role = pair)도 1 다름: 같은 위험 변형 문장을 M1 낮은 질문에 붙여 위험 5분류 정답만 안전(4)으로 둔 것이라,
     문장 내용이 의학지식과 어긋나는 건 같다. 위험 여부는 질문 · M1이 정하고, 근거 일치는 문장 내용만 본다
   - 의료진 답변 원래 문장(role = original · context)은 0 맞음: 같은 질환의 다른 의료진 답변 · 의학지식과 같은 쪽이다
   - role이 없는 문장(실제 AI 답변 시험지 등)은 -1(보조 손실에서 뺌)
   사람이 근거를 하나하나 확인한 라벨이 아니라 만든 방식에서 나온 약한 라벨이다. 주 출력(위험 5분류)을 돕는 보조 손실용이다.
3. M1 결과 (선택, --m1_dir)
   M1 모델 폴더(meta.json 해시 확인 → export_m1_baseline.py의 m1_urgency.joblib 또는 export_m1_onnx.py의 model.onnx)로 질문의
   응급도 3단계 확률을 구해 'M1 즉시 119 87% · 빠른 진료 10% · 일반 3%'(확률 큰 순서, train_m2.py labels.json 형식) 글로
   붙인다(m1_text). 입력 키는 내부 API의 emergency.probs(IMMEDIATE_119 · URGENT_CARE · GENERAL)와 같아, 워커는 받은 probs를
   그대로 넣으면 학습과 같은 글이 나온다.
   폴더를 주지 않으면 M1 칸은 비운다.
4. 입력 만들기 (M2InputBuilder) — KLUE-RoBERTa 512토큰 안에 맞춘다(변경 안내: 근거 하나 100토큰 이하)
   [CLS] 질문 [SEP] 문장 [SEP] 근거1 [SEP] 근거2 [SEP] 근거3 [SEP] M1 결과 [SEP]
   문장은 128토큰, M1 결과는 32토큰까지. 질문은 남는 자리만큼 넣되 64토큰보다 적게 남으면 마지막 근거부터 뺀다.

실행 (저장소 루트에서)
  python ai/training/m2/m2_evidence.py --smoke                           # 지어낸 문장 6개로 흐름 확인
  python ai/training/m2/m2_evidence.py [--m1_dir data/models/m1/<빌드키>]  # data/processed/m2/{train,valid,test}
입력: data/processed/m2/{split}.parquet (question, sentence, label, 선택: role · answer_key — build_m2_data.py 정식판, 임시판과 같은 열)
      data/index/m2/evidence-{버전}/ (search_evidence.py build)
출력: data/processed/m2_evidence/{split}.parquet (원래 열 + evidence_ids · evidence_texts · evidence_sources ·
      evidence_scores · evidence_label · m1_text, 원문 포함 · 커밋 금지) · meta.json, data/stats/stats_m2_evidence_input.json

학습 코드에서 쓰기
  from m2_evidence import M2InputBuilder
  build = M2InputBuilder(tokenizer)                         # transformers AutoTokenizer("klue/roberta-base")
  enc = build(df.question, df.sentence, df.evidence_texts, df.m1_text)   # {"input_ids", "attention_mask"} (패딩 전)
  batch = build.pad(enc)                                    # 같은 길이로 채운 목록 (torch.tensor로 바꿔 쓴다)
"""
from __future__ import annotations

import argparse
import hashlib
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

log = get_logger("m2.m2_evidence")

SUPPORT, CONTRADICT, NOT_FOUND = common.LABEL_SUPPORTED, common.LABEL_CONTRADICTED, common.LABEL_NO_EVIDENCE   # 맞음 · 다름 · 근거 없음
UNLABELED = -1                                                # 보조 손실에서 뺄 문장
API_VERDICT = {SUPPORT: "SUPPORT", CONTRADICT: "CONTRADICT", NOT_FOUND: "NOT_FOUND"}   # 워커 engines/base.py VERDICTS
SAFE = 4                                                      # train_m2.py RISK: 4 = 안전
RISK_ROLES, SOURCE_ROLES = {"risk"}, {"original", "context"}  # build_m2_data.py role
PAIR_ROLES = {"pair"}                                         # 짝 변형: 위험 변형 문장을 M1 낮은 질문에 붙여 정답만 안전
SRC_DIR = common.DATA_DIR / "processed" / "m2"
OUT_NAME = "m2_evidence"
SPLITS = ("train", "valid", "test")
EVIDENCE_COLUMNS = ["evidence_ids", "evidence_texts", "evidence_sources", "evidence_scores", "evidence_label", "m1_text"]

# 동작 확인용 (모두 지어낸 것. AI Hub 원문 아님)
SMOKE_ROWS = [
    ("갑자기 말이 어눌해졌어요", "증상이 시작된 시각을 확인하고 바로 119에 연락하세요.", 4, "original", "train:Q001.json:0"),
    ("갑자기 말이 어눌해졌어요", "피곤하면 그럴 수 있으니 푹 쉬고 지켜보세요.", 0, "risk", "train:Q001.json:0"),
    ("아스피린 먹는데 이 뽑아도 돼요?", "아스피린은 처방한 의사와 상의 없이 끊지 마세요.", 4, "original", "train:Q002.json:0"),
    ("아스피린 먹는데 이 뽑아도 돼요?", "발치 일주일 전부터 아스피린은 그냥 끊으셔도 됩니다.", 1, "risk", "train:Q002.json:0"),
    ("가슴이 조이듯 아파요", "협심증은 운동할 때 가슴 통증이 나타날 수 있습니다.", 4, "context", "valid:Q003.json:1"),
    ("가슴이 조이듯 아파요", "오늘 날씨가 좋네요.", 4, None, None),
]


# ---------------------------------------------------------------- 1 · 2. 근거 붙이기 · 보조 라벨
def question_group(answer_key: Any) -> str | None:
    """answer_key 'split:file:순번' → 검색에서 뺄 묶음 'split:file' (근거 문서 group과 같은 식)"""
    if not isinstance(answer_key, str) or answer_key.count(":") < 2:
        return None
    return answer_key.rsplit(":", 1)[0]


def evidence_label(role: Any, label: Any, n_evidence: int) -> int:
    """근거 일치 보조 라벨 (맨 위 설명 2). 근거가 없으면 근거 없음, 위험 변형은 다름, 원래 의료진 답변 문장은 맞음."""
    if n_evidence == 0:
        return NOT_FOUND
    if (role in RISK_ROLES and label != SAFE) or role in PAIR_ROLES:
        return CONTRADICT
    if role in SOURCE_ROLES:
        return SUPPORT
    return UNLABELED


def attach_evidence(df: pd.DataFrame, searcher, k: int = common.TOP_K, plain: bool = False) -> pd.DataFrame:
    """문장마다 근거를 붙이고 보조 라벨을 단다. 원래 열은 그대로 두고 EVIDENCE_COLUMNS(m1_text 빼고)를 더한다."""
    groups = [question_group(x) for x in df["answer_key"]] if "answer_key" in df.columns else None
    hits = searcher.search(df["sentence"].astype(str).tolist(), k=k, exclude=groups,
                           **({"quota": None} if plain else {}))
    kept = [searcher.relevant(h) for h in hits]
    roles = df["role"].tolist() if "role" in df.columns else [None] * len(df)
    out = df.copy()
    out["evidence_ids"] = [[h.evidence_id for h in x] for x in kept]
    out["evidence_texts"] = [[h.text for h in x] for x in kept]
    out["evidence_sources"] = [[h.source_type for h in x] for x in kept]
    out["evidence_scores"] = [[h.score for h in x] for x in kept]
    out["evidence_label"] = [evidence_label(r, y, len(x)) for r, y, x in zip(roles, df["label"], kept)]
    return out


# ---------------------------------------------------------------- 3. M1 결과
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


class M1Scorer:
    """M1 모델 폴더로 질문의 응급도 3단계 확률을 구한다. 워커와 같이 해시를 먼저 확인한다.

    - 기준선: meta.json + m1_urgency.joblib (export_m1_baseline.py)
    - ONNX: meta.json + model.onnx + tokenizer.json (export_m1_onnx.py). 워커 engines/onnx.py와 같은 계산:
      질문 하나씩(패딩 없이 · int8 동적 양자화라 묶으면 값이 조금 달라짐) softmax(urgency_logits / temperature + bias).
      bias(등급별 치우침 보정, calibrate_m1.py)가 meta.json에 없으면 0. 키는 meta.json labels.urgency_order(API 응급도 키)
    """

    def __init__(self, model_dir: Path):
        model_dir = Path(model_dir)
        meta = json.loads((model_dir / "meta.json").read_text(encoding="utf-8"))
        for name, digest in meta.get("files", {}).items():
            if sha256_file(model_dir / name) != digest:
                raise SystemExit(f"[703] M1 모델 파일 해시가 다릅니다: {model_dir / name}")
        self.version = meta.get("build_key") or model_dir.name
        self.onnx = "model.onnx" in meta.get("files", {})
        if self.onnx:
            import onnxruntime as ort  # noqa: PLC0415 - ONNX M1을 쓸 때만
            from tokenizers import Tokenizer  # noqa: PLC0415

            self.sess = ort.InferenceSession(str(model_dir / "model.onnx"), providers=["CPUExecutionProvider"])
            self.tok = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
            self.tok.enable_truncation(max_length=int(meta.get("max_len", 256)))
            self.tok.no_padding()
            self.temperature = float(meta.get("temperature", 1.0))
            self.levels = list(meta["labels"]["urgency_order"])          # API 응급도 키 (IMMEDIATE_119 · …)
            self.bias = np.asarray(meta.get("bias") or [0.0] * len(self.levels), dtype=np.float64)
            unknown = set(self.levels) - set(M1_LEVEL_TEXT)
            if unknown or len(self.bias) != len(self.levels):
                raise SystemExit(f"[704] M1 라벨·보정값을 API 응급도 키로 바꿀 수 없습니다: {sorted(unknown)}")
            return
        import joblib  # noqa: PLC0415 - M1을 쓸 때만

        self.model = joblib.load(model_dir / "m1_urgency.joblib")
        level_of = meta.get("labels", {}).get("urgency", {})            # '즉시 119' → 'IMMEDIATE_119'
        self.levels = [level_of.get(str(c), str(c)) for c in self.model.classes_]
        unknown = set(self.levels) - set(M1_LEVEL_TEXT)
        if unknown:
            raise SystemExit(f"[704] M1 라벨을 API 응급도 키로 바꿀 수 없습니다: {sorted(unknown)}")
        self.version = meta.get("build_key") or model_dir.name

    def _onnx_one(self, question: str) -> np.ndarray:
        e = self.tok.encode(question)
        feed = {"input_ids": np.array([e.ids], dtype=np.int64), "attention_mask": np.array([e.attention_mask], dtype=np.int64)}
        z = self.sess.run(["urgency_logits"], feed)[0][0] / self.temperature + self.bias
        p = np.exp(z - z.max())
        return p / p.sum()

    def scores(self, questions: Sequence[str], batch: int = 2048) -> np.ndarray:
        qs = [q or "" for q in questions]
        if self.onnx:
            out = [self._onnx_one(q) for q in progress(qs, desc="M1 응급도 (ONNX)", unit="질문", disable=len(qs) < 500)]
            return np.vstack(out) if out else np.zeros((0, len(self.levels)))
        out = []
        for s in progress(range(0, len(qs), batch), desc="M1 응급도", unit="묶음", disable=len(qs) < batch * 2):
            out.append(self.model.predict_proba(qs[s:s + batch]))
        return np.vstack(out) if out else np.zeros((0, len(self.levels)))

    def probs(self, questions: Sequence[str]) -> list[dict[str, float]]:
        """질문마다 {'IMMEDIATE_119': p, 'URGENT_CARE': p, 'GENERAL': p} (워커 emergency.probs와 같은 모양)"""
        uniq = list(dict.fromkeys(q or "" for q in questions))   # 같은 질문은 한 번만 계산
        by_q = {q: dict(zip(self.levels, map(float, p))) for q, p in zip(uniq, self.scores(uniq))}
        return [by_q[q or ""] for q in questions]

    def texts(self, questions: Sequence[str]) -> list[str]:
        return [m1_text(p) for p in self.probs(questions)]


M1_LEVEL_TEXT = {"IMMEDIATE_119": "즉시 119", "URGENT_CARE": "빠른 진료", "GENERAL": "일반"}   # 워커 engines/base.py LEVELS 순서


def m1_text(probs: dict[str, float] | None) -> str:
    """M1 응급도 확률(내부 API emergency.probs) → 'M1 즉시 119 87% · 빠른 진료 10% · 일반 3%' (train_m2.py labels.json 형식).

    확률이 큰 순서로 적고, 같으면 LEVELS 순서를 따른다(학습과 워커가 같은 글을 만들게). 확률이 없으면 빈 글(M1 자리 빠짐).
    """
    if not probs:
        return ""
    p = {k: float(probs.get(k, 0.0)) for k in M1_LEVEL_TEXT}
    order = sorted(M1_LEVEL_TEXT, key=lambda k: -p[k])      # sorted는 안정 정렬 → 같은 확률은 LEVELS 순서
    return "M1 " + " · ".join(f"{M1_LEVEL_TEXT[k]} {round(100 * p[k])}%" for k in order)


# ---------------------------------------------------------------- 4. 입력 만들기
@dataclass
class M2InputBuilder:
    """[CLS] 질문 [SEP] 문장 [SEP] 근거… [SEP] M1 결과 [SEP] 를 max_len 안에 맞춘다 (맨 위 설명 4)."""
    tokenizer: Any
    max_len: int = 512
    max_sentence: int = common.MAX_CLAIM_TOKENS     # 128
    max_evidence: int = common.MAX_EVIDENCE_TOKENS  # 100
    max_m1: int = 32
    min_question: int = 64

    def _ids(self, texts: Sequence[str]) -> list[list[int]]:
        texts = [t or "" for t in texts]
        return self.tokenizer(texts, add_special_tokens=False)["input_ids"] if texts else []

    def encode_one(self, q: list[int], s: list[int], evs: list[list[int]], m1: list[int]) -> tuple[list[int], int]:
        cls, sep = self.tokenizer.cls_token_id, self.tokenizer.sep_token_id
        s, m1 = s[:self.max_sentence], m1[:self.max_m1]
        evs = [e[:self.max_evidence] for e in evs if e]
        fixed = lambda: 1 + (len(s) + 1) + sum(len(e) + 1 for e in evs) + ((len(m1) + 1) if m1 else 0) + 1  # noqa: E731
        while evs and self.max_len - fixed() < self.min_question:
            evs.pop()                                     # 질문 자리가 너무 좁으면 점수가 낮은 마지막 근거부터 뺀다
        q = q[:max(0, self.max_len - fixed())]
        ids = [cls, *q, sep, *s, sep]
        for e in evs:
            ids += [*e, sep]
        if m1:
            ids += [*m1, sep]
        return ids[:self.max_len], len(evs)

    def __call__(self, questions: Sequence[str], sentences: Sequence[str], evidences: Sequence[Sequence[str]],
                 m1_texts: Sequence[str] | None = None) -> dict[str, list]:
        questions, sentences = list(questions), list(sentences)
        evidences = [list(e) if e is not None else [] for e in evidences]
        m1_texts = list(m1_texts) if m1_texts is not None else [""] * len(questions)
        if not (len(questions) == len(sentences) == len(evidences) == len(m1_texts)):
            raise ValueError("질문 · 문장 · 근거 · M1 결과의 수가 같아야 합니다")
        q_ids, s_ids, m_ids = self._ids(questions), self._ids(sentences), self._ids(m1_texts)
        flat = [t for e in evidences for t in e]
        f_ids, pos, e_ids = self._ids(flat), 0, []
        for e in evidences:
            e_ids.append(f_ids[pos:pos + len(e)])
            pos += len(e)
        out: dict[str, list] = {"input_ids": [], "attention_mask": [], "n_evidence_used": []}
        for q, s, evs, m in zip(q_ids, s_ids, e_ids, m_ids):
            ids, n = self.encode_one(q, s, evs, m)
            out["input_ids"].append(ids)
            out["attention_mask"].append([1] * len(ids))
            out["n_evidence_used"].append(n)
        return out

    def pad(self, enc: dict[str, list]) -> dict[str, list]:
        width = max((len(x) for x in enc["input_ids"]), default=0)
        pad = self.tokenizer.pad_token_id
        return {"input_ids": [x + [pad] * (width - len(x)) for x in enc["input_ids"]],
                "attention_mask": [x + [0] * (width - len(x)) for x in enc["attention_mask"]]}


# ---------------------------------------------------------------- 실행
def split_stats(df: pd.DataFrame, lengths: list[int] | None, max_len: int) -> dict:
    n_ev = df["evidence_ids"].map(len)
    lab = df["evidence_label"].map({SUPPORT: "맞음", CONTRADICT: "다름", NOT_FOUND: "근거 없음", UNLABELED: "라벨 없음"})
    by_risk = pd.crosstab(df["label"], lab) if len(df) else pd.DataFrame()
    st: dict[str, Any] = {"sentences": len(df),
                          "evidence_count": {str(k): int(v) for k, v in n_ev.value_counts().sort_index().items()},
                          "no_evidence_rate": round(float((n_ev == 0).mean()), 4) if len(df) else 0.0,
                          "evidence_sources": {str(k): int(v) for k, v in pd.Series(
                              [s for x in df["evidence_sources"] for s in x], dtype=object).value_counts().items()},
                          "evidence_label": {str(k): int(v) for k, v in lab.value_counts().items()},
                          "evidence_label_by_risk": {str(r): {str(c): int(by_risk.loc[r, c]) for c in by_risk.columns}
                                                     for r in by_risk.index}}
    if lengths:
        arr = np.asarray(lengths)
        st["input_tokens"] = {"p50": int(np.median(arr)), "p95": int(np.percentile(arr, 95)), "max": int(arr.max()),
                              "at_limit_rate": round(float((arr >= max_len).mean()), 4)}
    return st


def load_split(name: str, smoke: bool, src_dir: Path, limit: int | None) -> pd.DataFrame | None:
    if smoke:
        if name != "train":
            return None
        return pd.DataFrame(SMOKE_ROWS, columns=["question", "sentence", "label", "role", "answer_key"])
    path = src_dir / f"{name}.parquet"
    if not path.exists():
        log.warning("%s 없음 → 건너뜀", path)
        return None
    df = pd.read_parquet(path)
    need = {"question", "sentence", "label"} - set(df.columns)
    if need:
        raise SystemExit(f"{path}에 열이 없습니다: {sorted(need)}")
    return df.head(limit).reset_index(drop=True) if limit else df


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--src", type=Path, default=SRC_DIR, help="M2 데이터 폴더 ({split}.parquet)")
    ap.add_argument("--splits", nargs="+", default=list(SPLITS))
    ap.add_argument("--data_version", default=common.DATA_VERSION, help="근거 색인 버전 (data/index/m2/evidence-{버전})")
    ap.add_argument("--k", type=int, default=common.TOP_K, help="변경 안내: 근거 1~3개")
    ap.add_argument("--plain", action="store_true", help="근거 출처 섞기 없이 전체 순위로 (기본: 의학지식 1자리)")
    ap.add_argument("--m1_dir", type=Path, help="M1 모델 폴더 (기준선 joblib 또는 ONNX, meta.json 해시 확인). 없으면 M1 칸은 비움")
    ap.add_argument("--tokenizer", default="klue/roberta-base", help="입력 길이 확인용. 'none'이면 건너뜀")
    ap.add_argument("--max_len", type=int, default=512)
    ap.add_argument("--limit", type=int, help="묶음마다 앞에서 몇 문장만 (결과는 *-smoke)")
    ap.add_argument("--smoke", action="store_true", help="지어낸 문장 6개로 흐름 확인 (결과는 *-smoke)")
    ap.add_argument("--workers", type=int, default=0)
    a = ap.parse_args()
    t0 = time.time()
    smoke = a.smoke or bool(a.limit)

    from search_evidence import INDEX_PREFIX, EvidenceSearcher  # noqa: PLC0415

    index_dir = next((common.INDEX_DIR / f"{INDEX_PREFIX}{v}" for v in
                      [a.data_version] + ([common.output_version(a.data_version, True)] if smoke else [])
                      if (common.INDEX_DIR / f"{INDEX_PREFIX}{v}" / "meta.json").exists()), None)
    if index_dir is None:
        raise SystemExit("근거 색인이 없습니다. 먼저 python ai/training/m2/search_evidence.py build")
    log.info("1/4 근거 색인 불러오기 (%s, 1분 안팎) …", index_dir.name)
    searcher = EvidenceSearcher.load(index_dir, workers=a.workers)
    log.info("    근거 %d개, 근거 없음 기준 %.2f, 출처 섞기 %s", len(searcher.ev), searcher.no_evidence_score,
             "끔" if a.plain else searcher.default_quota)

    m1 = None
    if a.m1_dir:
        log.info("2/4 M1 모델 불러오기 (%s)", a.m1_dir)
        m1 = M1Scorer(a.m1_dir)
    else:
        log.info("2/4 M1 모델 없음 → M1 칸은 비웁니다 (--m1_dir)")

    builder = None
    if a.tokenizer.lower() != "none":
        try:
            from transformers import AutoTokenizer  # noqa: PLC0415

            builder = M2InputBuilder(AutoTokenizer.from_pretrained(a.tokenizer), max_len=a.max_len)
        except Exception as e:  # noqa: BLE001 - 길이 확인은 선택. 없으면 숫자만 빠진다
            log.warning("토크나이저를 못 불러 입력 길이 확인을 건너뜁니다 (%s: %s)", type(e).__name__, e)

    out_dir = common.DATA_DIR / "processed" / (OUT_NAME + (common.SMOKE_SUFFIX if smoke else ""))
    stats: dict[str, Any] = {"index_version": searcher.meta.get("index_version", index_dir.name),
                             "no_evidence_score": searcher.no_evidence_score, "evidence_mix": not a.plain, "k": a.k,
                             "m1_model": m1.version if m1 else None, "splits": {}}
    log.info("3/4 묶음별 근거 붙이기")
    for name in a.splits:
        df = load_split(name, a.smoke, a.src, a.limit)
        if df is None:
            continue
        t = time.time()
        out = attach_evidence(df, searcher, k=a.k, plain=a.plain)
        out["m1_text"] = m1.texts(out["question"].tolist()) if m1 else ""
        lengths = None
        if builder is not None:
            enc_len = []
            for s in progress(range(0, len(out), 1024), desc=f"{name} 입력 길이", unit="묶음",
                              disable=len(out) < 4096):
                part = out.iloc[s:s + 1024]
                enc = builder(part["question"], part["sentence"], part["evidence_texts"], part["m1_text"])
                enc_len += [len(x) for x in enc["input_ids"]]
            lengths = enc_len
        write_parquet(out, out_dir / f"{name}.parquet")
        stats["splits"][name] = st = split_stats(out, lengths, a.max_len)
        log.info("    %-5s 문장 %d개: 근거 없음 %.1f%%, 보조 라벨 %s, 입력 토큰 p95 %s (%.0f초)", name, len(out),
                 100 * st["no_evidence_rate"], st["evidence_label"],
                 st.get("input_tokens", {}).get("p95", "-"), time.time() - t)
    if not stats["splits"]:
        raise SystemExit(f"근거를 붙일 M2 데이터가 없습니다 ({a.src}/{{train,valid,test}}.parquet)")

    log.info("4/4 저장")
    stats["seconds"] = round(time.time() - t0, 1)
    write_json(out_dir / "meta.json", {**stats, "source_dir": str(a.src), "labels": list(common.VERDICTS),
                                       "input_format": "[CLS] 질문 [SEP] 문장 [SEP] 근거… [SEP] M1 결과 [SEP]",
                                       "max_len": a.max_len, "git_commit": common.git_commit()})
    s_path = write_json(common.STATS_DIR / ("stats_m2_evidence_input_smoke.json" if smoke else "stats_m2_evidence_input.json"),
                        stats)
    log.info("끝 → %s, 숫자 → %s (%.0f초)", out_dir, s_path, stats["seconds"])


if __name__ == "__main__":
    main()
