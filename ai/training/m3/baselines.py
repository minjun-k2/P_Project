"""M3 기준선 점수 측정 (설계서 3.3 · 4.1 '(5) 평가' · 4.3, README B 일정 P3).

기준선 두 가지 (README B 일정 P3, 설계서 4.1)
  - 근거 검색: BM25 (키워드 검색) → 바이인코더가 넘어야 할 선 ← 이 파일에 있음
  - 근거 판정: KLUE-NLI로만 학습한 교차 인코더(1단계 모델) → 판정 학습 코드가 만든 뒤 여기서 잰다(추가 예정)

평가 데이터
  - 검증: data/m3/retrieval/{버전}/val.parquet  (근거 검색 학습 데이터 검증 10%. query, positive_id)
  - 시험: data/m3/test/m3_test.parquet          (2인 표시 300쌍. claim, gold_evidence_ids. 마지막에 한 번만, DQ-04)
  위 두 파일은 근거 대조 쌍(DR-04 위험 변형 필요)이 나온 뒤 생긴다. 그 전에는 --dev_eval 로
  '임시 개발 평가셋'을 만들어 쓴다: 문단에서 한 번만 나오는 문장 하나를 빼서 질문으로 쓰고, 원래 문단을 정답으로 둔다
  (정답 문단에서는 그 문장을 지움). 설계서의 평가셋이 아니므로 결과는 개발 중 비교용으로만 쓴다.

BM25
  - 토큰: Kiwi 형태소 중 내용어(명사·동사·형용사 어간·어근·외국어·숫자·한자)
  - 점수: Okapi BM25, Lucene idf. 문단 × 단어 희소 행렬에 가중치를 미리 계산해 질문 묶음과 행렬 곱셈으로 낸다
    (rank-bm25와 계산식이 같고, 질문 수천 개를 몇 분 안에 처리한다. 테스트에서 교과서 식과 비교)
  - k1 · b 는 검증셋 Recall@5(같으면 MRR@10)로 고르고, 시험은 한 번만 본다 (4.3 '3. (9)')

실행 (저장소 루트에서)
  python ai/training/m3/baselines.py --dev_eval --limit 3000 --n_queries 200   # 동작 확인
  python ai/training/m3/baselines.py --dev_eval                                # 임시 평가셋으로 전체
  python ai/training/m3/baselines.py                                           # 설계서 평가셋으로 (생긴 뒤)
출력: data/stats/stats_m3_bm25.json (숫자만), MLflow 실험 m3-retriever (설치돼 있으면)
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

import common as m3
from common import (get_logger, gold_ranks_from_scores, mlflow_run, retrieval_metrics, run_name, write_json,
                       write_parquet)

log = get_logger("m3.baseline")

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
    from kiwipiepy import Kiwi

    kiwi = Kiwi(num_workers=workers)
    return lambda texts: [[t.form.lower() for t in toks if t.tag.split("-")[0] in CONTENT_TAGS]
                          for toks in kiwi.tokenize(list(texts))]


# ---------------------------------------------------------------- BM25
class SparseBM25:
    """score(q, d) = Σ_{t∈q} qtf(t) · idf(t) · tf(t,d)·(k1+1) / (tf(t,d) + k1·(1 − b + b·|d|/avgdl))
    idf(t) = ln(1 + (N − df(t) + 0.5) / (df(t) + 0.5))  (Lucene)"""

    def __init__(self, doc_tokens: list[list[str]]):
        self.vec = CountVectorizer(analyzer=lambda toks: toks, lowercase=False)
        self.tf = self.vec.fit_transform(doc_tokens).tocsr().astype(np.float32)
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

    def gold_ranks(self, query_tokens: list[list[str]], gold: Sequence[Sequence[int]], batch: int = 128) -> np.ndarray:
        out = [gold_ranks_from_scores(self.scores(query_tokens[s:s + batch]), gold[s:s + batch])
               for s in range(0, len(query_tokens), batch)]
        return np.concatenate(out) if out else np.empty(0)


# ---------------------------------------------------------------- 평가셋
def build_dev_eval(p: pd.DataFrame, n_queries: int, seed: int, min_chars: int = 20,
                   max_chars: int = 200) -> pd.DataFrame:
    """임시 개발 평가셋: (질문 문장, 정답 문단). 전체에서 한 번만 나오는 문장만 쓰고, 문단당 1개.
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
    ev.insert(0, "query_id", [m3.query_id(i) for i in range(len(ev))])
    return ev


def corpus_texts(p: pd.DataFrame, ev: pd.DataFrame | None) -> list[str]:
    """색인할 문단 본문. 임시 평가셋이면 질문으로 뽑힌 문장을 그 정답 문단에서 지운다."""
    if ev is None or "removed_sentence_idx" not in ev:
        return p["text"].tolist()
    drop = {g[0]: i for g, i in zip(ev["gold_evidence_ids"], ev["removed_sentence_idx"])}
    return [" ".join(s for j, s in enumerate(sents) if drop.get(eid) != j)
            for eid, sents in zip(p["evidence_id"], p["sentences"])]


def load_design_eval(version: str) -> pd.DataFrame:
    """설계서 평가셋: 검증 = 근거 검색 학습 val, 시험 = M3 시험 300쌍."""
    val_path = m3.data_path("retrieval", version) / "val.parquet"
    test_path = m3.M3_DATA / "test" / "m3_test.parquet"
    missing = [str(x) for x in (val_path, test_path) if not x.exists()]
    if missing:
        raise SystemExit("설계서 평가셋이 아직 없습니다: " + ", ".join(missing) + "\n  → --dev_eval 로 임시 평가셋을 쓰세요.")
    val = pd.read_parquet(val_path).rename(columns={"positive_id": "gold"})
    val = val.assign(split="val", gold_evidence_ids=val["gold"].map(lambda x: [x]))
    test = pd.read_parquet(test_path).rename(columns={"claim": "query"}).assign(split="test")
    return pd.concat([val[["split", "query", "gold_evidence_ids"]], test[["split", "query", "gold_evidence_ids"]]],
                     ignore_index=True)


# ---------------------------------------------------------------- 실행
def run_baselines(p: pd.DataFrame, ev: pd.DataFrame, tokenize, k1_grid=K1_GRID, b_grid=B_GRID) -> dict:
    """BM25 기준선: 검증으로 k1·b를 고르고 시험은 한 번만 본다."""
    t1 = time.time()
    bm25 = SparseBM25(tokenize(corpus_texts(p, ev)))
    log.info("색인: 문단 %d개, 단어 %d개 (%.0f초)", bm25.n_docs, bm25.vocab_size, time.time() - t1)
    pos = {e: i for i, e in enumerate(p["evidence_id"])}
    q = {s: tokenize(ev.loc[ev["split"] == s, "query"].tolist()) for s in ("val", "test")}
    gold = {s: [[pos[x] for x in g if x in pos] for g in ev.loc[ev["split"] == s, "gold_evidence_ids"]]
            for s in ("val", "test")}
    for s in gold:  # 문단 표에 없는 정답(다른 데이터 버전 등)은 평가에서 빼고 수를 남긴다
        keep = [bool(g) for g in gold[s]]
        q[s] = [x for x, k in zip(q[s], keep) if k]
        gold[s] = [g for g in gold[s] if g]
    ks, mrr_at = KS, MRR_AT

    grid = []
    for k1 in k1_grid:
        for b in b_grid:
            mt = retrieval_metrics(bm25.set_params(k1, b).gold_ranks(q["val"], gold["val"]), ks, mrr_at)
            grid.append({"k1": k1, "b": b, **mt})
            log.info("  k1=%.2f b=%.2f  검증 Recall@5 %.4f  MRR@10 %.4f", k1, b, mt["recall_at_5"], mt[f"mrr_at_{mrr_at}"])
    best = max(grid, key=lambda g: (g["recall_at_5"], g[f"mrr_at_{mrr_at}"]))
    ranks = bm25.set_params(best["k1"], best["b"]).gold_ranks(q["test"], gold["test"])
    test = retrieval_metrics(ranks, ks, mrr_at)

    # 시험 질문을 정답 문단 종류별로 (약 설명서 문단은 비슷한 글이 많아 더 어려울 수 있다)
    first = [p["is_drug"].iloc[g[0]] for g in gold["test"]]
    by_drug = {str(v): retrieval_metrics(ranks[np.array(first) == v], ks, mrr_at) for v in sorted(set(first))}
    return {"index": {"paragraphs": bm25.n_docs, "vocab": bm25.vocab_size, "avg_tokens": round(bm25.avgdl, 1)},
            "val_grid": grid, "best": {"k1": best["k1"], "b": best["b"]}, "test": test,
            "test_by_is_drug": by_drug}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data_version", default=m3.DATA_VERSION)
    ap.add_argument("--dev_eval", action="store_true", help="설계서 평가셋이 생기기 전 임시 개발 평가셋을 만들어 쓴다")
    ap.add_argument("--n_queries", type=int, default=2000, help="임시 평가셋의 검증·시험 질문 수(각각)")
    ap.add_argument("--tokenizer", choices=["kiwi", "simple"], default="kiwi")
    ap.add_argument("--workers", type=int, default=0, help="Kiwi 스레드 수 (0 = CPU 코어 수)")
    ap.add_argument("--limit", type=int, default=0, help="동작 확인용: 문단을 이 개수로 줄임 (0 = 전부)")
    ap.add_argument("--stage", default="탐색", choices=["탐색", "최종", "재학습"])
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()

    t0 = time.time()
    para_path = m3.data_path("paragraphs", a.data_version) / "paragraphs.parquet"
    if not para_path.exists():
        raise SystemExit(f"{para_path} 가 없습니다. 먼저 python ai/training/m3/split_paragraphs.py 를 실행하세요.")
    p = pd.read_parquet(para_path, columns=["evidence_id", "doc_id", "text", "is_drug", "sentences"])
    p["sentences"] = p["sentences"].map(list)
    if a.limit:
        p = p.sample(min(a.limit, len(p)), random_state=a.seed).sort_values("evidence_id")
    p = p.reset_index(drop=True)
    log.info("근거 문단 %d개 (%s)", len(p), a.data_version)

    if a.dev_eval:
        ev = build_dev_eval(p, a.n_queries, a.seed)
        write_parquet(ev, m3.data_path("dev_eval", a.data_version) / "dev_eval.parquet")
        eval_kind = "임시 개발 평가셋: 문단에서 뺀 문장 → 원래 문단 (설계서 평가셋이 나오기 전 비교용)"
    else:
        ev = load_design_eval(a.data_version)
        eval_kind = "설계서 평가셋: 검증 = 근거 검색 학습 val, 시험 = M3 시험 300쌍"
    log.info("평가셋: %s", ev["split"].value_counts().to_dict())

    res = run_baselines(p, ev, make_tokenizer(a.tokenizer, a.workers))
    stats = {"method": "BM25 (Okapi, Lucene idf)", "data_version": a.data_version, "args": vars(a),
             "eval_set": {"kind": eval_kind, "n": ev["split"].value_counts().to_dict()},
             **res, "targets": m3.TARGETS, "seconds": round(time.time() - t0, 1)}
    path = write_json(m3.STATS_DIR / ("stats_m3_bm25.json" if not a.limit else "stats_m3_bm25_smoke.json"), stats)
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
