"""build_evidence.py · search_evidence.py 점검 (문장은 모두 지어낸 것. AI Hub 원문 아님).

    pytest ai/training/m2/test_build_evidence.py
"""
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))  # ai/training/m2
from baselines import SparseBM25, simple_tokenize  # noqa: E402
from build_evidence import (CV_DISEASES, EVIDENCE_RULES, LAW_EVIDENCE, SOURCE_LAW, add_documents,  # noqa: E402
                            assign_ids, chunk_rows, extra_source, id_block_for, law_rows, mentions, read_extra,
                            split_to_fit, target_diseases, target_terms)
from search_evidence import (KNOWLEDGE_QUOTA, EvidenceSearcher, IndexLoadError, claim_samples,  # noqa: E402
                             probe_sentences, promo_metrics)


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


def test_group_rows_match_full_scan():
    # 묶음별 행 번호: 한 번 훑는 방식(groupby)이 예전 방식(묶음마다 전체 비교)과 같은지. 빈 묶음은 빠진다
    ev = pd.DataFrame({"evidence_id": [f"E-{i:07d}" for i in range(7)], "source_type": ["의학지식"] * 7,
                       "text": ["가 나", "다", "라", "마", "바", "사", "아"],
                       "group": ["kn:2", "a1", None, "kn:2", "", "a1", "kn:2"]})
    s = EvidenceSearcher.build(ev, simple_tokenize)
    groups = ev["group"].fillna("").to_numpy()
    want = {g: np.flatnonzero(groups == g) for g in pd.unique(groups) if g}
    assert s._rows_of.keys() == want.keys() == {"kn:2", "a1"}
    for g, rows in want.items():
        assert s._rows_of[g].tolist() == rows.tolist() and s._rows_of[g].dtype == np.int64   # 오름차순 그대로
    assert s.search(["가"], k=3, exclude=["kn:2"])[0] == []                                   # 제외도 그대로


def test_relevant_drops_weak_evidence():
    s = EvidenceSearcher.build(EV, simple_tokenize, no_evidence_score=1.0)
    hits = s.search(["아스피린 복용 중단"], k=3, quota=None)[0]
    assert all(h.score >= 1.0 for h in s.relevant(hits)) and len(s.relevant(hits)) <= len(hits)
    s.no_evidence_score = 1e9
    assert s.relevant(hits) == []                                          # 기준을 넘는 근거가 없으면 근거 없음


def test_promo_metrics_counts_no_evidence_and_skips_own_answer():
    s = EvidenceSearcher.build(EV, simple_tokenize, no_evidence_score=0.5)
    probe = pd.DataFrame({"sentence": ["아스피린 복용 중단 전 의사 상담", "전혀 상관없는 낱말", "흉통 계속되면 병원"],
                          "answer_key": ["train:q1.json:0", "train:q9.json:3", "train:q3.json:1"]})
    m = promo_metrics(s, probe, k=3)
    assert m["probe_sentences"] == 3 and m["latency_ms_p95"] >= m["latency_ms_p50"] >= 0
    assert m["no_evidence_rate"] == pytest.approx(1 / 3, abs=1e-4)             # 겹치는 단어가 없는 문장 하나
    s.no_evidence_score = 1e9
    assert promo_metrics(s, probe)["no_evidence_rate"] == 1.0                  # 기준을 넘는 근거가 없으면 모두 근거 없음
    own = EvidenceSearcher.build(EV[EV["group"] != "train:q2.json"], simple_tokenize, no_evidence_score=0.5)
    alone = pd.DataFrame({"sentence": ["아스피린 복용 중단 전 의사 상담"], "answer_key": ["train:q1.json:0"]})
    assert promo_metrics(own, alone)["no_evidence_rate"] == 1.0                # 자기 답변(q1)은 빼고 찾는다
    assert promo_metrics(own, alone.assign(answer_key="train:q1.json:0#pair"))["no_evidence_rate"] == 1.0   # 짝 표시도 같게
    assert promo_metrics(own, alone.assign(answer_key=None))["no_evidence_rate"] == 0.0       # 뺄 묶음이 없으면 자기 답변도 찾음
    assert promo_metrics(s, probe.iloc[:0]) == {}


def test_claim_samples_keep_old_calibration(tmp_path):
    pytest.importorskip("pyarrow")
    n = 300
    sent = pd.DataFrame({"sentence": [f"문장 {i}" for i in range(n)], "answer_key": [f"train:q{i}.json:0" for i in range(n)],
                         "disease": ["뇌졸중"] * (n - 20) + ["감기"] * 20, "is_claim": [True] * (n - 10) + [False] * 10})
    path = tmp_path / "sentences.parquet"
    sent.to_parquet(path)
    kept = sent[sent["is_claim"] & (sent["disease"] == "뇌졸중")]
    assert claim_samples(path, 100, 42).index.equals(kept.sample(100, random_state=42).index)   # 예전 build와 같은 뽑기
    assert len(claim_samples(path, 2000, 42)) == len(kept)                                      # 모자라면 모두
    assert claim_samples(tmp_path / "없음.parquet", 100, 42).empty


def test_probe_sentences_from_m2_split(tmp_path):
    pytest.importorskip("pyarrow")
    df = pd.DataFrame({"question": ["질문"] * 4, "sentence": ["가", "나", "나", "다"], "label": [4, 0, 0, 4],
                       "answer_key": ["valid:a.json:0", "valid:a.json:1#pair", "valid:a.json:1", None]})
    df.to_parquet(tmp_path / "valid.parquet")
    p = probe_sentences(tmp_path / "valid.parquet", n=10, seed=42)
    assert sorted(p["sentence"]) == ["가", "나", "다"] and list(p.columns) == ["sentence", "answer_key"]   # 같은 문장은 한 번
    assert len(probe_sentences(tmp_path / "valid.parquet", n=2, seed=42)) == 2
    df.drop(columns="answer_key").to_parquet(tmp_path / "draft.parquet")
    assert probe_sentences(tmp_path / "draft.parquet", 10, 42)["answer_key"].isna().all()        # answer_key 없는 임시판
    assert probe_sentences(tmp_path / "없음.parquet", 10, 42).empty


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


# ---------------------------------------------------------------- 관리자 문서 (재색인)
def _jsonl(path: Path, rows: list) -> Path:
    path.write_text("\n".join(r if isinstance(r, str) else json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                    encoding="utf-8")
    return path


def _para(doc: int, no: int, text: str, source_type: str = "진료지침", year=2025) -> dict:
    return {"document_id": doc, "source_type": source_type, "source_name": "가상 진료지침", "source_year": year,
            "paragraph_no": no, "text": text}


def test_read_extra_sorts_dedupes_and_tidies(tmp_path):
    path = _jsonl(tmp_path / "job-1.jsonl", [_para(7, 2, "둘째  문단\n입니다"), "", _para(7, 1, "첫 문단"),
                                             _para(7, 1, "첫 문단"), _para(3, 1, "다른 문서", "기타", None)])
    df = read_extra([path])
    assert df[["document_id", "paragraph_no"]].values.tolist() == [[3, 1], [7, 1], [7, 2]]
    assert df["text"].iat[2] == "둘째 문단 입니다"                     # 줄바꿈 · 겹친 띄어쓰기 정리
    assert df["source_year"].tolist()[0] is pd.NA and extra_source(*df.iloc[1][["source_name", "source_year"]]) == "가상 진료지침 (2025)"
    assert extra_source("가상 진료지침", 2025) == "가상 진료지침 (2025)"
    assert extra_source("이름만", None) == "이름만" and extra_source("", pd.NA) == "관리자 등록 문서" and len(extra_source("가" * 300, 2025)) == 200


@pytest.mark.parametrize("line, msg", [
    ("{not json", "JSON이 아닙니다"),
    (json.dumps({"document_id": 1, "text": "글"}), "칸이 없습니다"),
    (json.dumps(_para(1, 1, "글", "블로그"), ensure_ascii=False), "출처 유형"),
    (json.dumps(_para(1, 1, "   "), ensure_ascii=False), "비어 있습니다"),
])
def test_read_extra_stops_with_file_and_line(tmp_path, line, msg):
    path = _jsonl(tmp_path / "job-2.jsonl", [_para(1, 1, "정상 문단"), line])
    with pytest.raises(ValueError, match=rf"job-2\.jsonl:2: .*{msg}"):
        read_extra([path])


def test_id_block_follows_minor_version():
    assert [id_block_for(v) for v in ("v1.0", "v1.1", "v1.3-smoke", "v2.9")] == [0, 1, 3, 9]
    with pytest.raises(ValueError, match="--id_block"):
        id_block_for("v1.10")


def test_ids_in_block_fit_server_column():
    df = pd.DataFrame({"doc_key": ["a", "a", "b"], "text": ["가", "나", "다"]})
    ids = assign_ids(df, id_block=1)["evidence_id"].tolist()
    assert ids == ["E-1000000", "E-1000001", "E-1000002"]
    assert assign_ids(df)["evidence_id"].iat[0] == "E-0000000"         # 기본은 v1.0과 같은 칸
    assert all(len(i) <= 12 and re.fullmatch(r"[A-Za-z0-9_-]{1,12}", i) for i in ids)   # EVIDENCE_DOC.EVIDENCE_ID
    with pytest.raises(ValueError):
        assign_ids(df, id_block=10)


def test_add_documents_keeps_base_and_drops_weak_or_duplicate_chunks():
    old = "아스피린 100mg은 뇌졸중 재발을 줄이므로 의사와 상의 없이 끊지 않는다고 안내한다."
    base = pd.DataFrame({"source_type": ["의료진답변", "의학지식"], "source": ["가", "나"],
                         "text": [old, "뇌졸중이 의심되면 바로 119에 전화한다는 안내 문장이다."],
                         "doc_key": ["D-00000", "D-00001"], "n_tokens": [30, 20]})
    extra = pd.DataFrame([_para(5, 1, "-"), _para(9, 1, "-", "법정응급증상")])
    info = {"source_type": "진료지침", "source": "가상 진료지침 (2025)", "disease": None, "answer_key": None,
            "group": "doc:5", "doc_key": "doc:5", "extra_doc": 5}
    law = {**info, "source_type": SOURCE_LAW, "group": "doc:9", "doc_key": "doc:9", "extra_doc": 9}
    texts = [old,                                                     # 기존 근거와 같은 글 → 중복
             "가벼운 산책은 기분 전환에 좋다는 일반적인 이야기를 적은 문장이다.",   # 판정할 내용 없음
             "와파린을 먹는 사람은 5mg 이상 바꿀 때 혈액 검사를 먼저 해야 한다."]
    chunks = [{**info, "text": t, "n_chars": len(t)} for t in texts]
    chunks.append({**law, "text": "숨쉬기가 갑자기 어려워지는 증상", "n_chars": 15})   # 법정 응급증상은 늘 남김
    has_claim = lambda xs: [bool(re.search(r"mg|뇌졸중", x)) for x in xs]  # noqa: E731

    df, docs = add_documents(base, extra, chunks, has_claim, threshold=0.9, seed=0)
    assert df.iloc[:2]["text"].tolist() == base["text"].tolist()     # 기존 근거는 앞에 그대로
    assert df.iloc[2:]["text"].tolist() == [texts[2], "숨쉬기가 갑자기 어려워지는 증상"]
    assert df["n_tokens"].iloc[2:].isna().all() and "extra_doc" not in df   # 새 조각 토큰 수는 저장할 때 센다
    by_doc = {d["document_id"]: d for d in docs}
    assert by_doc[5] == {"document_id": 5, "source_type": "진료지침", "source": "가상 진료지침 (2025)",
                       "paragraphs": 1, "chunks": 3, "dropped_no_criterion": 1, "dropped_duplicate": 1,
                       "evidence": 1}
    assert by_doc[9]["evidence"] == 1 and by_doc[9]["dropped_no_criterion"] == 0


def test_add_documents_with_nothing_new():
    base = pd.DataFrame({"source_type": ["의학지식"], "text": ["뇌졸중 안내"], "doc_key": ["D-00000"]})
    df, docs = add_documents(base, pd.DataFrame([_para(1, 1, "-")]), [], lambda xs: [True] * len(xs))
    assert df.equals(base) and docs[0]["chunks"] == 0 and docs[0]["evidence"] == 0
