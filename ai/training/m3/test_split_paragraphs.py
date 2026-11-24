"""split_paragraphs.py 점검 (문장은 모두 팀이 지어낸 것. AI Hub 원문 아님).

    pytest ai/training/m3/test_split_paragraphs.py ai/training/m3/test_baselines.py
"""
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))  # ai/training/m3
import common as m3  # noqa: E402
from split_paragraphs import (MinHashDeduper, ParagraphRules, clean_docs, make_splitter,  # noqa: E402
                                 make_token_counter, minhash_keep_mask, pack_sentences, regex_split,
                                 split_paragraphs)

SENT = "가상의 질환은 휴식과 수분 섭취로 대부분 좋아진다."  # 27자
COUNT = make_token_counter("chars")  # 2글자 = 1토큰


def test_ids_follow_design_format():
    assert m3.evidence_id(81233) == "E-0081233" and m3.doc_id(412) == "D-00412"
    assert m3.query_id(315) == "Q-000315" and m3.pair_id(1523) == "P-001523" and m3.sentence_id(871) == "S-000871"
    with pytest.raises(ValueError):
        m3.doc_id(100_000)  # 5자리를 넘으면 오류


def test_verdict_labels_follow_design():
    assert m3.VERDICTS == ("맞음", "다름", "근거 없음")
    assert (m3.LABEL_SUPPORTED, m3.LABEL_CONTRADICTED, m3.LABEL_NO_EVIDENCE) == (0, 1, 2)


def test_regex_split():
    assert regex_split("첫 문장이다. 둘째 문장인가? 셋째!") == ["첫 문장이다.", "둘째 문장인가?", "셋째!"]


@pytest.mark.parametrize("n_sents", [1, 5, 18, 40, 101])
def test_paragraph_limits_and_overlap(n_sents):
    rules = ParagraphRules(max_tokens=384, min_chars=300, max_chars=500, overlap_sentences=1)
    sents = [f"{i}번 " + SENT for i in range(n_sents)]
    groups = pack_sentences(sents, COUNT(sents), rules)
    for g in groups:
        text = " ".join(g)
        assert sum(COUNT(g)) <= rules.max_tokens
        assert len(text) <= rules.max_chars or len(" ".join(g[:-1])) < rules.min_chars
    for prev, nxt in zip(groups, groups[1:]):
        assert nxt[0] == prev[-1]  # 앞 문단 마지막 문장 1개를 겹쳐 넣는다
    covered = [s for g in groups for s in g]
    assert set(covered) == set(sents)  # 문장을 잃지 않는다


def test_token_limit_wins_over_chars():
    rules = ParagraphRules(max_tokens=40, min_chars=300, max_chars=500, overlap_sentences=0)
    groups = pack_sentences([SENT] * 20, COUNT([SENT] * 20), rules)
    assert all(sum(COUNT(g)) <= 40 for g in groups)


def test_long_sentence_is_wrapped_under_limits():
    long_sent = ("가상의 약물 설명 " * 150).strip()
    rules = ParagraphRules(max_tokens=384, min_chars=300, max_chars=500, overlap_sentences=0)
    groups = pack_sentences([long_sent], COUNT([long_sent]), rules)
    assert len(groups) > 1
    assert all(len(" ".join(g)) <= 500 for g in groups)
    assert "".join("".join(g) for g in groups).replace(" ", "") == long_sent.replace(" ", "")


def test_clean_docs_rules():
    docs = pd.DataFrame({"lang": ["국문", "국문", "영문", "국문", "국문"],
                         "content": ["가" * 50, "나" * 200, "A" * 200, "다" * 20_000, "나" * 200]})
    kept, st = clean_docs(docs, ["국문"], 100, 10_000)
    assert st == {"docs_in": 5, "docs_lang_kept": 4, "docs_dropped_short": 1, "docs_dropped_long": 1,
                  "docs_dropped_same_text": 1, "docs_kept": 1}
    assert kept["content"].tolist() == ["나" * 200]


def test_split_paragraphs_fields():
    docs = pd.DataFrame({"doc_id": ["D-00001"], "dataset": ["필수의료"], "source_type": ["학회 가이드라인"],
                         "source_spec": ["nedrug"], "year": ["2024"], "c_id": ["X1"], "is_drug": [True],
                         "content": [" ".join([SENT] * 40)]})
    rules = ParagraphRules(max_tokens=384, min_chars=300, max_chars=500, overlap_sentences=1, min_paragraph_chars=20)
    p = split_paragraphs(docs, make_splitter("regex", 1), COUNT, rules, "v1.0")
    for col in ["doc_id", "text", "source", "disease", "data_version"]:  # 설계서 〈표 3.5〉 필드 (evidence_id는 저장 직전)
        assert col in p.columns
    assert (p["source"] == "필수의료 의학지식/학회 가이드라인/nedrug").all()
    assert (p["sentences"].map(" ".join) == p["text"]).all()
    assert (p["n_chars"] >= 20).all() and p["is_drug"].all() and (p["data_version"] == "v1.0").all()


def test_minhash_drops_near_duplicates():
    base = " ".join(f"{i}번 가상 문장은 중복 검사를 위해 만든 문장이다." for i in range(15))
    near = base.replace("14번", "열네번")  # 거의 같음 (Jaccard 약 0.95)
    other = " ".join(f"{i}번 전혀 다른 내용의 가상 설명 문장이다." for i in range(15))
    assert minhash_keep_mask([base, near, other], 0.9).tolist() == [True, False, True]


def test_minhash_keeps_moderately_similar():
    base = " ".join(f"{i}번 가상 문장은 중복 검사를 위해 만든 문장이다." for i in range(15))
    half = " ".join(f"{i}번 가상 문장은 중복 검사를 위해 만든 문장이다." for i in range(8)) + " " + \
        " ".join(f"{i}번 새로 쓴 다른 설명 문장이 이어진다." for i in range(8))  # 절반쯤 같음
    assert minhash_keep_mask([base, half], 0.9).tolist() == [True, True]


def test_minhash_signature_is_deterministic():
    t = "가상약 아르민은 하루 두 번 식후에 먹는다."
    assert (MinHashDeduper(seed=42).signature(t) == MinHashDeduper(seed=42).signature(t)).all()
