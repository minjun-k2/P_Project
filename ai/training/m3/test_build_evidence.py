"""build_evidence.py · search_evidence.py 점검 (문장은 모두 지어낸 것. AI Hub 원문 아님).

    pytest ai/training/m3/test_build_evidence.py
"""
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))  # ai/training/m3
from baselines import SparseBM25, simple_tokenize  # noqa: E402
from build_evidence import (CV_DISEASES, EVIDENCE_RULES, LAW_EVIDENCE, assign_ids, chunk_rows, law_rows,  # noqa: E402
                            mentions, split_to_fit, target_diseases, target_terms)
from search_evidence import KNOWLEDGE_QUOTA, EvidenceSearcher, IndexLoadError  # noqa: E402


def test_target_diseases_match_spacing_and_parentheses():
    names = ["뇌졸중", "급성심근경색증", "불안정형 협심증(불안정 협심증)", "허혈성 심질환", "감기", "협심"]
    got = target_diseases(names)
    assert set(got) == {"뇌졸중", "급성심근경색증", "불안정형 협심증(불안정 협심증)", "허혈성 심질환"}
    assert got["급성심근경색증"] == "급성 심근경색증"


def test_target_terms_and_mentions():
    terms = target_terms(["뇌졸중"], {"뇌졸중": [("중풍", "같은 말"), ("CVA", "같은 말"), ("stroke", "같은 말")]})
    assert {"뇌졸중", "중풍", "stroke"} <= set(terms) and "cva" not in terms   # 짧은 영문 약어는 뺌
    assert mentions(["중풍 은 갑자기 온다", "감기는 쉬면 낫는다"], terms).tolist() == [True, False]


def test_chunks_stay_under_token_limit():
    sents = ["가상 문장입니다 " * 3] * 6                       # 문장 6개, 문장마다 토큰 40개로 셈
    rows = chunk_rows([({"doc_key": "A"}, sents)], lambda xs: [40] * len(xs), EVIDENCE_RULES)
    assert len(rows) == 3 and all(r["doc_key"] == "A" for r in rows)   # 100토큰 이하 → 2문장씩
    assert EVIDENCE_RULES.overlap_sentences == 0


def test_chunks_are_recounted_after_joining():
    # 문장 하나씩 셀 때보다 이어 붙인 글을 셀 때 토큰이 늘어나는 토크나이저
    count = lambda xs: [len(x) for x in xs]  # noqa: E731
    sents = ["가" * 40, "나" * 40, "다" * 30]
    rules = EVIDENCE_RULES.__class__(max_tokens=100, min_chars=1, max_chars=10_000, overlap_sentences=0,
                                     min_paragraph_chars=1)
    odd = lambda xs: [len(x) if " " in x else len(x) // 2 for x in xs]  # noqa: E731 - 이어 붙이면 더 많이 셈
    rows = chunk_rows([({"doc_key": "A"}, sents)], odd, rules)
    assert len(rows) == 2 and all(count([r["text"]])[0] <= 100 for r in rows)   # 셋을 한 조각(112)으로 묶었다가 나눔
    assert "".join(r["text"].replace(" ", "") for r in rows) == "".join(sents)   # 글자는 잃지 않음
    assert split_to_fit(["가나다 라마바 사아자"], 11, count, 5) == ["가나다", "라마바", "사아자"]


def test_law_rows_and_ids():
    rows = law_rows()
    assert len(rows) == len(LAW_EVIDENCE) == 4 and all("별표 1" in r["text"] for r in rows)
    df = assign_ids(pd.DataFrame(rows + [{"doc_key": "ans:1", "text": "가"}, {"doc_key": "ans:1", "text": "나"}]))
    assert df["evidence_id"].tolist()[:2] == ["E-0000000", "E-0000001"]
    assert df["doc_id"].tolist()[-3:] == ["D-00000", "D-00001", "D-00001"]   # 같은 원문서 = 같은 D- 번호
    assert len(CV_DISEASES) == 7


EV = pd.DataFrame({
    "evidence_id": [f"E-{i:07d}" for i in range(5)],
    "source_type": ["법정응급증상", "의료진답변", "의료진답변", "의학지식", "의료진답변"],
    "text": ["심장질환으로 인한 급성 흉통", "아스피린 복용 중단 전 의사 상담", "아스피린 복용 중단 전 의사 상담 필요",
             "뇌졸중 증상 갑자기 말이 어눌", "흉통 계속되면 병원"],
    "group": ["law", "train:q1.json", "train:q2.json", "kn:D-00001", "train:q3.json"],
})


def test_search_ranks_and_skips_zero_scores():
    s = EvidenceSearcher.build(EV, simple_tokenize)
    hits = s.search(["아스피린 복용 중단", "전혀 상관없는 낱말"], k=3)
    assert [h.evidence_id for h in hits[0]][:2] in (["E-0000001", "E-0000002"], ["E-0000002", "E-0000001"])
    assert hits[1] == []                                                   # 겹치는 단어가 없으면 근거 없음


def test_search_excludes_same_question_group():
    s = EvidenceSearcher.build(EV, simple_tokenize)
    hits = s.search(["아스피린 복용 중단"], k=3, exclude=["train:q1.json"])
    assert "E-0000001" not in [h.evidence_id for h in hits[0]] and hits[0][0].evidence_id == "E-0000002"
    with pytest.raises(ValueError):
        s.search(["가", "나"], exclude=["x"])


def test_save_and_load_give_same_results(tmp_path):
    pytest.importorskip("pyarrow")
    s = EvidenceSearcher.build(EV, simple_tokenize, no_evidence_score=0.5)
    s.save(tmp_path / "idx", {"data_version": "v1.0"})
    assert sorted(s.meta["files"]) == ["evidence.parquet", "id_map.json", "tf.npz", "vocab.json"]
    again = EvidenceSearcher.load(tmp_path / "idx", tokenize=simple_tokenize)   # 폴더 하나로 불러온다
    q = ["흉통 계속되면", "아스피린 복용 중단"]
    assert [[h.evidence_id for h in x] for x in again.search(q)] == [[h.evidence_id for h in x] for x in s.search(q)]
    assert again.no_evidence_score == 0.5 and again.default_quota == {"의학지식": 1}


def test_load_stops_on_missing_or_changed_files(tmp_path):
    pytest.importorskip("pyarrow")
    EvidenceSearcher.build(EV, simple_tokenize).save(tmp_path / "idx")
    with open(tmp_path / "idx" / "vocab.json", "a", encoding="utf-8") as f:
        f.write(" ")                                                       # 한 글자만 바뀌어도
    with pytest.raises(IndexLoadError) as e:
        EvidenceSearcher.load(tmp_path / "idx", tokenize=simple_tokenize)
    assert e.value.code == 703
    (tmp_path / "idx" / "tf.npz").unlink()
    with pytest.raises(IndexLoadError) as e:
        EvidenceSearcher.load(tmp_path / "idx", tokenize=simple_tokenize)
    assert e.value.code == 702
    with pytest.raises(IndexLoadError) as e:
        EvidenceSearcher.load(tmp_path / "없는폴더", tokenize=simple_tokenize)
    assert e.value.code == 702


def test_relevant_drops_weak_evidence():
    s = EvidenceSearcher.build(EV, simple_tokenize, no_evidence_score=1.0)
    hits = s.search(["아스피린 복용 중단"], k=3, quota=None)[0]
    assert all(h.score >= 1.0 for h in s.relevant(hits)) and len(s.relevant(hits)) <= len(hits)
    s.no_evidence_score = 1e9
    assert s.relevant(hits) == []                                          # 기준을 넘는 근거가 없으면 근거 없음


def test_bm25_from_matrix_matches_fit():
    docs = simple_tokenize(EV["text"])
    a = SparseBM25(docs).set_params(1.5, 0.75)
    b = SparseBM25.from_matrix(a.tf, a.vocabulary).set_params(1.5, 0.75)
    q = simple_tokenize(["아스피린 흉통"])
    assert (a.scores(q) == b.scores(q)).all()


# 답변 말투 근거가 위를 다 차지하는 경우 (지어낸 문장)
EV_MIX = pd.DataFrame({
    "evidence_id": [f"E-{i:07d}" for i in range(5)],
    "source_type": ["의료진답변", "의료진답변", "의료진답변", "의학지식", "법정응급증상"],
    "text": ["아스피린 복용 중단 전 상담 받으세요", "아스피린 복용 중단 상담 권합니다", "아스피린 중단 전 상담 필요",
             "아스피린 복용 중단 시 출혈 위험", "심장질환으로 인한 급성 흉통"],
    "group": ["train:q1.json", "train:q2.json", "train:q3.json", "kn:D-00001", "law"],
})


def test_quota_keeps_one_knowledge_slot_without_duplicates():
    s = EvidenceSearcher.build(EV_MIX, simple_tokenize)
    q = ["아스피린 복용 중단 상담"]
    plain = s.search(q, k=2, quota=None)[0]
    assert [h.source_type for h in plain] == ["의료진답변", "의료진답변"]          # 전체 순위면 의학지식이 밀린다
    mixed = s.search(q, k=2)[0]                                                   # 기본 = 의학지식 1자리
    assert mixed == s.search(q, k=2, quota=KNOWLEDGE_QUOTA)[0]
    ids = [h.evidence_id for h in mixed]
    assert len(ids) == len(set(ids)) == 2 and "E-0000003" in ids                 # 1자리는 의학지식
    assert ids[0] == plain[0].evidence_id                                         # 1등은 그대로
    assert [h.score for h in mixed] == sorted((h.score for h in mixed), reverse=True)
    assert len(s.search(q, k=3, quota=KNOWLEDGE_QUOTA)[0]) == 3                   # 남은 자리는 전체 순위로 채움


def test_quota_respects_min_ratio_and_checks_arguments():
    s = EvidenceSearcher.build(EV_MIX, simple_tokenize)
    q = ["아스피린 복용 중단 상담"]
    strict = s.search(q, k=2, quota=KNOWLEDGE_QUOTA, min_ratio=0.99)[0]          # 기준에 못 미치면 억지로 넣지 않는다
    assert [h.evidence_id for h in strict] == [h.evidence_id for h in s.search(q, k=2, quota=None)[0]]
    assert s.search(["전혀 상관없는 낱말"], k=3, quota=KNOWLEDGE_QUOTA) == [[]]
    with pytest.raises(ValueError):
        s.search(q, quota={"없는출처": 1})
    with pytest.raises(ValueError):
        s.search(q, k=1, quota={"의학지식": 1, "법정응급증상": 1})
