"""baselines.py · common.py 지표 점검 (문장은 모두 팀이 지어낸 것. AI Hub 원문 아님).

    pytest ai/training/m3/test_split_paragraphs.py ai/training/m3/test_baselines.py
"""
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))  # ai/training/m3
from baselines import SparseBM25, build_dev_eval, corpus_texts, make_tokenizer, simple_tokenize  # noqa: E402
from common import gold_ranks_from_scores, retrieval_metrics  # noqa: E402

DOCS = ["가상약 아르민은 하루 두 번 식후에 먹는다", "가상병 코르텐은 열과 기침이 나는 병이다",
        "코르텐 환자는 물을 자주 마시고 쉬어야 한다", "아르민 과량 복용 시 어지럼이 생길 수 있다"]


def brute_bm25(docs, query, k1, b):
    n, avgdl = len(docs), sum(len(d) for d in docs) / len(docs)
    out = []
    for d in docs:
        s = 0.0
        for t in query:
            df = sum(t in x for x in docs)
            if df:
                tf = d.count(t)
                s += math.log(1 + (n - df + 0.5) / (df + 0.5)) * tf * (k1 + 1) / (tf + k1 * (1 - b + b * len(d) / avgdl))
        out.append(s)
    return np.array(out)


def test_sparse_bm25_matches_formula():
    toks, q = simple_tokenize(DOCS), simple_tokenize(["아르민 복용 어지럼"])
    for k1, b in [(1.2, 0.75), (0.9, 0.4)]:
        np.testing.assert_allclose(SparseBM25(toks).set_params(k1, b).scores(q)[0], brute_bm25(toks, q[0], k1, b),
                                   rtol=1e-5)


def test_gold_ranks_with_multiple_golds():
    bm = SparseBM25(simple_tokenize(DOCS)).set_params(1.2, 0.75)
    r = bm.gold_ranks(simple_tokenize(["아르민 과량 복용", "코르텐 물", "없는 단어"]), [[3], [1, 2], [0]])
    assert r[0] == 1 and r[1] == 1 and math.isinf(r[2])


def test_metrics():
    m = retrieval_metrics([1, 3, 10, np.inf], ks=(1, 5, 20), mrr_at=10)
    assert (m["recall_at_1"], m["recall_at_5"], m["recall_at_20"], m["n"]) == (0.25, 0.5, 0.75, 4)
    assert m["mrr_at_10"] == round((1 + 1 / 3 + 1 / 10) / 4, 4)
    sc = np.array([[0.1, 0.9, 0.5], [0.0, 0.0, 0.0]])
    assert gold_ranks_from_scores(sc, [[2], [0]]).tolist() == [2.0, math.inf]


def _paragraphs(n=40):
    rows = []
    for i in range(n):
        sents = [f"{i}번 가상 문단의 첫 문장으로 설명을 시작한다.", f"{i}번 문단에만 있는 둘째 문장은 가상 증상 {i}호를 다룬다.",
                 "모든 문단에 똑같이 들어가는 보관 안내 문장이다."]
        rows.append({"evidence_id": f"E-{i:07d}", "doc_id": f"D-{i // 2:05d}", "sentences": sents,
                     "text": " ".join(sents), "is_drug": i % 2 == 0})
    return pd.DataFrame(rows)


def test_dev_eval_unique_sentences_and_doc_split():
    p = _paragraphs()
    ev = build_dev_eval(p, n_queries=5, seed=0)
    assert set(ev["split"]) <= {"val", "test"} and ev["query_id"].str.match(r"^Q-\d{6}$").all()
    assert not ev["query"].str.contains("보관 안내").any()
    doc_of = dict(zip(p["evidence_id"], p["doc_id"]))
    docs = ev.assign(doc=ev["gold_evidence_ids"].map(lambda g: doc_of[g[0]])).groupby("doc")["split"].nunique()
    assert (docs == 1).all()  # 같은 원문서가 검증·시험에 함께 들어가지 않는다


def test_query_sentence_removed_only_from_gold():
    p = _paragraphs()
    ev = build_dev_eval(p, n_queries=3, seed=0)
    texts = dict(zip(p["evidence_id"], corpus_texts(p, ev)))
    for g, q in zip(ev["gold_evidence_ids"], ev["query"]):
        assert q not in texts[g[0]]
    untouched = set(p["evidence_id"]) - {g[0] for g in ev["gold_evidence_ids"]}
    assert all(texts[e] == p.set_index("evidence_id").loc[e, "text"] for e in untouched)


class _FakeKiwi:
    """kiwipiepy 0.21+처럼 동작하는 가짜: 단일 스레드에서 목록을 넘기면 오류."""
    made: list = []

    def __init__(self, num_workers):
        self.num_workers = num_workers
        _FakeKiwi.made.append(self)

    def tokenize(self, text):
        if isinstance(text, list):
            if self.num_workers == 1:
                raise Exception("`asyncAnalyze` doesn't work at single thread mode.")
            return (self.tokenize(t) for t in text)
        return [type("Tok", (), {"form": w, "tag": "NNG"})() for w in text.split()]


def test_kiwi_workers_auto_and_single_thread(monkeypatch):
    """--workers 0 은 모든 코어(-1)로, 1 은 한 문장씩 처리해 오류 없이 같은 결과를 낸다."""
    fake = type(sys)("kiwipiepy")
    fake.Kiwi = _FakeKiwi
    monkeypatch.setitem(sys.modules, "kiwipiepy", fake)
    texts = ["가상약 아르민", "코르텐 환자"] * 600  # 1,000개 이상이면 진행 막대도 켜진다
    auto = make_tokenizer("kiwi", 0)(texts)
    assert _FakeKiwi.made[-1].num_workers == -1
    single = make_tokenizer("kiwi", 1)(texts)
    assert _FakeKiwi.made[-1].num_workers == 1
    assert auto == single and auto[0] == ["가상약", "아르민"]
