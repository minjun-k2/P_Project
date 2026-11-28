"""BM25 근거 검색 기준선: 토크나이저 · BM25 계산 · k1 · b 고르기 (멘토링 반영 변경 안내 2026-11-26: 검색은 BM25, 학습 없음).

여기서 만든 SparseBM25 · make_tokenizer를 근거 검색(search_evidence.py)이 그대로 쓰고,
여기서 고른 k1 1.5 · b 0.75를 근거 색인의 설정으로 쓴다 (M2기준선_설명.md).

평가 데이터 (개발 평가셋)
  의학지식 근거 문단에서 한 번만 나오는 문장 하나를 빼서 질문으로 쓰고, 원래 문단을 정답으로 둔다(정답 문단에서는
  그 문장을 지움). 원문서(doc_id) 단위로 검증 · 시험을 나눠, 검증으로 k1 · b를 고르고 시험은 한 번만 본다.

BM25
  - 토큰: Kiwi 형태소 중 내용어(명사·동사·형용사 어간·어근·외국어·숫자·한자)
  - 점수: Okapi BM25, Lucene idf. 문단 × 단어 희소 행렬에 가중치를 미리 계산해 질문 묶음과 행렬 곱셈으로 낸다
    (rank-bm25와 계산식이 같고, 질문 수천 개를 몇 분 안에 처리한다. 테스트에서 교과서 식과 비교)
  - k1 · b 는 검증셋 Recall@5(같으면 MRR@10)로 고르고, 시험은 한 번만 본다 (설계서 4.3 '3. (9)')

실행 (저장소 루트에서)
  python ai/training/m2/baselines.py --limit 3000 --n_queries 200   # 동작 확인 (평가셋은 v1.0-smoke/)
  python ai/training/m2/baselines.py                                # 전체
출력: data/m2/dev_eval/{버전}/dev_eval.parquet (원문 포함, 커밋 금지), data/stats/stats_m2_bm25.json (숫자만),
      MLflow 실험 m2-retriever (설치돼 있으면)
"""
from __future__ import annotations

import argparse
import re
import time
from collections import Counter
from collections.abc import Callable, Sequence

import numpy as np
import pandas as pd
import scipy.sparse as sp
from sklearn.feature_extraction.text import CountVectorizer

import common
from common import (get_logger, gold_ranks_from_scores, kiwi_batch, make_kiwi, mlflow_run, progress,
                    retrieval_metrics, run_name, write_json, write_parquet)

log = get_logger("m2.baseline")

K1_GRID = (0.9, 1.2, 1.5)  # 4.3: 영향이 큰 항목만 3개 이하 후보
B_GRID = (0.4, 0.75)
KS = (1, 5, 20)
MRR_AT = 10

# ---------------------------------------------------------------- 토큰화
CONTENT_TAGS = {"NNG", "NNP", "NNB", "NR", "VV", "VA", "XR", "SL", "SN", "SH"}
_SIMPLE = re.compile(r"[가-힣]+|[A-Za-z]+|\d+")


def simple_tokenize(texts: Sequence[str]) -> list[list[str]]:
    """한글·영문·숫자 덩어리로 자르는 단순 토큰화 (테스트·대체용)."""
    return [[t.lower() for t in _SIMPLE.findall(x)] for x in texts]


def make_tokenizer(name: str, workers: int) -> Callable[[Sequence[str]], list[list[str]]]:
    if name == "simple":
        return simple_tokenize
    kiwi = make_kiwi(workers)

    def tokenize(texts: Sequence[str]) -> list[list[str]]:
        texts = list(texts)
        bar = progress(total=len(texts), desc="형태소 토큰화", unit="문장", disable=len(texts) < 1000)
        out = []
        for toks in kiwi_batch(kiwi.tokenize, texts, workers):  # 순서대로 돌려준다
            out.append([t.form.lower() for t in toks if t.tag.split("-")[0] in CONTENT_TAGS])
            bar.update(1)
        bar.close()
        return out

    return tokenize


# ---------------------------------------------------------------- BM25
def _identity(tokens: list[str]) -> list[str]:
    """이미 토큰으로 나눈 글을 그대로 쓴다 (CountVectorizer analyzer)"""
    return tokens


class SparseBM25:
    """score(q, d) = Σ_{t∈q} qtf(t) · idf(t) · tf(t,d)·(k1+1) / (tf(t,d) + k1·(1 − b + b·|d|/avgdl))
    idf(t) = ln(1 + (N − df(t) + 0.5) / (df(t) + 0.5))  (Lucene)"""

    def __init__(self, doc_tokens: list[list[str]]):
        vec = CountVectorizer(analyzer=_identity, lowercase=False)
        self._setup(vec, vec.fit_transform(doc_tokens))

    @classmethod
    def from_matrix(cls, tf: sp.spmatrix, vocabulary: dict[str, int]) -> SparseBM25:
        """저장해 둔 단어 빈도 행렬과 단어 목록으로 다시 만든다 (search_evidence.py 색인 불러오기)."""
        obj = cls.__new__(cls)
        obj._setup(CountVectorizer(analyzer=_identity, lowercase=False, vocabulary=vocabulary), tf)
        return obj

    @property
    def vocabulary(self) -> dict[str, int]:
        return {k: int(v) for k, v in self.vec.vocabulary_.items()}

    def _setup(self, vec: CountVectorizer, tf: sp.spmatrix) -> None:
        self.vec = vec
        if not hasattr(vec, "vocabulary_"):  # 단어 목록을 넘겨 만든 경우: 학습 없이 바로 쓸 수 있게
            vec._validate_vocabulary()
        self.tf = tf.tocsr().astype(np.float32)
        self.n_docs = self.tf.shape[0]
        self.doc_len = np.asarray(self.tf.sum(axis=1)).ravel()
        self.avgdl = float(self.doc_len.mean()) if self.n_docs else 0.0
        df = np.bincount(self.tf.indices, minlength=self.tf.shape[1])
        self.idf = np.log1p((self.n_docs - df + 0.5) / (df + 0.5)).astype(np.float32)
        self._w: sp.csc_matrix | None = None

    @property
    def vocab_size(self) -> int:
        return self.tf.shape[1]

    def set_params(self, k1: float, b: float) -> SparseBM25:
        w = self.tf.copy()
        row_len = np.repeat(self.doc_len, np.diff(w.indptr))
        norm = k1 * (1 - b + b * row_len / max(self.avgdl, 1e-9))
        w.data = (w.data * (k1 + 1) / (w.data + norm) * self.idf[w.indices]).astype(np.float32)
        self._w = w.tocsc()
        return self

    def scores(self, query_tokens: list[list[str]]) -> np.ndarray:
        """질문 × 문단 점수(float32). 질문 묶음에 나온 단어 열만 잘라 희소 × 밀집으로 계산한다."""
        if self._w is None:
            raise RuntimeError("set_params(k1, b)를 먼저 부르세요")
        q = self.vec.transform(query_tokens).tocsr().astype(np.float32)
        cols = np.unique(q.indices)
        if cols.size == 0:
            return np.zeros((q.shape[0], self.n_docs), dtype=np.float32)
        return np.ascontiguousarray((self._w[:, cols] @ q[:, cols].toarray().T).T, dtype=np.float32)

    def gold_ranks(self, query_tokens: list[list[str]], gold: Sequence[Sequence[int]], batch: int = 128,
                   desc: str = "점수 계산") -> np.ndarray:
        out = []
        for s in progress(range(0, len(query_tokens), batch), desc=desc, unit="묶음", leave=False,
                          disable=len(query_tokens) < batch * 4):
            out.append(gold_ranks_from_scores(self.scores(query_tokens[s:s + batch]), gold[s:s + batch]))
        return np.concatenate(out) if out else np.empty(0)


# ---------------------------------------------------------------- 평가셋
def build_dev_eval(p: pd.DataFrame, n_queries: int, seed: int, min_chars: int = 20,
                   max_chars: int = 200) -> pd.DataFrame:
    """개발 평가셋: (질문 문장, 정답 문단). 전체에서 한 번만 나오는 문장만 쓰고, 문단당 1개.
    원문서 단위로 검증/시험을 반씩 나눈다(같은 원문서가 양쪽에 들어가지 않게)."""
    freq = Counter(s for sents in p["sentences"] for s in sents)
    cand = p[p["sentences"].map(len) >= 2].sample(frac=1.0, random_state=seed)
    docs = sorted(cand["doc_id"].unique())
    rng = np.random.default_rng(seed)
    half = {d: ("val" if x < 0.5 else "test") for d, x in zip(docs, rng.random(len(docs)))}
    rows, picked = [], Counter()
    for eid, did, sents in zip(cand["evidence_id"], cand["doc_id"], cand["sentences"]):
        split = half[did]
        if picked[split] >= n_queries:
            continue
        ok = [i for i, s in enumerate(sents) if min_chars <= len(s) <= max_chars and freq[s] == 1]
        if not ok:
            continue
        i = ok[len(ok) // 2]  # 후보 중 가운데 문장 (난수 없이 항상 같은 문장)
        rows.append({"split": split, "query": sents[i], "gold_evidence_ids": [eid], "removed_sentence_idx": i})
        picked[split] += 1
        if min(picked["val"], picked["test"]) >= n_queries:
            break
    ev = pd.DataFrame(rows, columns=["split", "query", "gold_evidence_ids", "removed_sentence_idx"])
    ev.insert(0, "query_id", [common.query_id(i) for i in range(len(ev))])
    return ev


def corpus_texts(p: pd.DataFrame, ev: pd.DataFrame | None) -> list[str]:
    """색인할 문단 본문. 개발 평가셋이면 질문으로 뽑힌 문장을 그 정답 문단에서 지운다."""
    if ev is None or "removed_sentence_idx" not in ev:
        return p["text"].tolist()
    drop = {g[0]: i for g, i in zip(ev["gold_evidence_ids"], ev["removed_sentence_idx"])}
    return [" ".join(s for j, s in enumerate(sents) if drop.get(eid) != j)
            for eid, sents in zip(p["evidence_id"], p["sentences"])]


# ---------------------------------------------------------------- 실행
def run_baselines(p: pd.DataFrame, ev: pd.DataFrame, tokenize, k1_grid=K1_GRID, b_grid=B_GRID) -> dict:
    """BM25 기준선: 검증으로 k1·b를 고르고 시험은 한 번만 본다."""
    t1 = time.time()
    log.info("1/3 근거 문단 토큰화")
    bm25 = SparseBM25(tokenize(corpus_texts(p, ev)))
    log.info("색인: 문단 %d개, 단어 %d개 (%.0f초)", bm25.n_docs, bm25.vocab_size, time.time() - t1)
    pos = {e: i for i, e in enumerate(p["evidence_id"])}
    log.info("2/3 질문 토큰화")
    q = {s: tokenize(ev.loc[ev["split"] == s, "query"].tolist()) for s in ("val", "test")}
    gold = {s: [[pos[x] for x in g if x in pos] for g in ev.loc[ev["split"] == s, "gold_evidence_ids"]]
            for s in ("val", "test")}
    for s, gs in gold.items():  # 문단 표에 없는 정답(다른 데이터 버전 등)은 평가에서 빼고 수를 남긴다
        q[s] = [x for x, g in zip(q[s], gs) if g]
        gold[s] = [g for g in gs if g]
    ks, mrr_at = KS, MRR_AT

    log.info("3/3 검증으로 k1·b 고르기 (%d가지) → 시험", len(k1_grid) * len(b_grid))
    grid = []
    for k1 in k1_grid:
        for b in b_grid:
            mt = retrieval_metrics(bm25.set_params(k1, b).gold_ranks(q["val"], gold["val"], desc=f"검증 k1={k1} b={b}"),
                                   ks, mrr_at)
            grid.append({"k1": k1, "b": b, **mt})
            log.info("  k1=%.2f b=%.2f  검증 Recall@5 %.4f  MRR@10 %.4f", k1, b, mt["recall_at_5"], mt[f"mrr_at_{mrr_at}"])
    best = max(grid, key=lambda g: (g["recall_at_5"], g[f"mrr_at_{mrr_at}"]))
    ranks = bm25.set_params(best["k1"], best["b"]).gold_ranks(q["test"], gold["test"], desc="시험")
    test = retrieval_metrics(ranks, ks, mrr_at)

    # 시험 질문을 정답 문단 종류별로 (약 설명서 문단은 비슷한 글이 많아 더 어려울 수 있다)
    first = [p["is_drug"].iloc[g[0]] for g in gold["test"]]
    by_drug = {str(v): retrieval_metrics(ranks[np.array(first) == v], ks, mrr_at) for v in sorted(set(first))}
    return {"index": {"paragraphs": bm25.n_docs, "vocab": bm25.vocab_size, "avg_tokens": round(bm25.avgdl, 1)},
            "val_grid": grid, "best": {"k1": best["k1"], "b": best["b"]}, "test": test,
            "test_by_is_drug": by_drug}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data_version", default=common.DATA_VERSION)
    ap.add_argument("--n_queries", type=int, default=2000, help="개발 평가셋의 검증·시험 질문 수(각각)")
    ap.add_argument("--dev_eval", action="store_true", help=argparse.SUPPRESS)   # 예전 명령 호환 (지금은 늘 개발 평가셋)
    ap.add_argument("--tokenizer", choices=["kiwi", "simple"], default="kiwi")
    ap.add_argument("--workers", type=int, default=0, help="Kiwi 스레드 수 (0 = CPU 코어 수)")
    ap.add_argument("--limit", type=int, default=0, help="동작 확인용: 문단을 이 개수로 줄임 (0 = 전부)")
    ap.add_argument("--stage", default="탐색", choices=["탐색", "최종", "재학습"])
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()

    t0 = time.time()
    para_path = common.data_path("paragraphs", a.data_version) / "paragraphs.parquet"
    if not para_path.exists():
        raise SystemExit(f"{para_path} 가 없습니다. 먼저 python ai/training/m2/split_paragraphs.py 를 실행하세요.")
    p = pd.read_parquet(para_path, columns=["evidence_id", "doc_id", "text", "is_drug", "sentences"])
    p["sentences"] = p["sentences"].map(list)
    if a.limit:
        p = p.sample(min(a.limit, len(p)), random_state=a.seed).sort_values("evidence_id")
    p = p.reset_index(drop=True)
    log.info("근거 문단 %d개 (%s)", len(p), a.data_version)

    ev = build_dev_eval(p, a.n_queries, a.seed)
    ev_dir = common.data_path("dev_eval", common.output_version(a.data_version, bool(a.limit)))
    write_parquet(ev, ev_dir / "dev_eval.parquet")
    eval_kind = "개발 평가셋: 문단에서 뺀 문장 → 원래 문단 (원문서 단위로 검증 · 시험 분리)"
    log.info("평가셋: %s", ev["split"].value_counts().to_dict())

    res = run_baselines(p, ev, make_tokenizer(a.tokenizer, a.workers))
    stats = {"method": "BM25 (Okapi, Lucene idf)", "data_version": a.data_version, "args": vars(a),
             "eval_set": {"kind": eval_kind, "n": ev["split"].value_counts().to_dict()},
             **res, "seconds": round(time.time() - t0, 1)}
    path = write_json(common.STATS_DIR / ("stats_m2_bm25.json" if not a.limit else "stats_m2_bm25_smoke.json"), stats)
    if not a.limit:
        with mlflow_run("retriever", run_name("bm25"), {**vars(a), **res["best"]}, stage=a.stage) as run:
            if run is not None:
                import mlflow  # noqa: PLC0415
                mlflow.log_metrics({f"test_{k}": v for k, v in res["test"].items() if k != "n"})
                mlflow.log_artifact(str(path))
    t = res["test"]
    log.info("시험: Recall@1 %.4f  Recall@5 %.4f  Recall@20 %.4f  MRR@10 %.4f  (k1=%s, b=%s)",
             t["recall_at_1"], t["recall_at_5"], t["recall_at_20"], t["mrr_at_10"], res["best"]["k1"], res["best"]["b"])
    log.info("숫자 → %s", path)


if __name__ == "__main__":
    main()
