"""split_paragraphs.py 점검 (문장은 모두 팀이 지어낸 것. AI Hub 원문 아님).

    pytest ai/training/m2/test_split_paragraphs.py ai/training/m2/test_baselines.py
"""
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))  # ai/training/m2
import common  # noqa: E402
from split_paragraphs import (MinHashDeduper, ParagraphRules, clean_docs, make_splitter,  # noqa: E402
                                 make_token_counter, minhash_keep_mask, pack_sentences, regex_split,
                                 split_paragraphs)

SENT = "가상의 질환은 휴식과 수분 섭취로 대부분 좋아진다."  # 27자
COUNT = make_token_counter("chars")  # 2글자 = 1토큰


def test_ids_follow_design_format():
    assert common.evidence_id(81233) == "E-0081233" and common.doc_id(412) == "D-00412"
    assert common.query_id(315) == "Q-000315" and common.sentence_id(871) == "S-000871"
    with pytest.raises(ValueError):
        common.doc_id(100_000)  # 5자리를 넘으면 오류


def test_smoke_results_go_to_separate_folder(tmp_path, monkeypatch):
    """동작 확인 결과는 v1.0-smoke/ 에 저장해 실제 결과(v1.0/)를 덮어쓰지 않는다."""
    assert common.output_version("v1.0", smoke=True) == "v1.0-smoke" and common.output_version("v1.0", False) == "v1.0"
    assert common.data_path("evidence", "v1.0-smoke").name == "v1.0-smoke"
    with pytest.raises(ValueError):
        common.data_path("evidence", "1.0-smoke")
    monkeypatch.setattr(common, "M2_DATA", tmp_path)
    assert common.input_file("sentences", "s.parquet", "v1.0", smoke=True).parent.name == "v1.0-smoke"  # 실제 결과 없음
    (tmp_path / "sentences" / "v1.0").mkdir(parents=True)
    (tmp_path / "sentences" / "v1.0" / "s.parquet").write_bytes(b"")
    assert common.input_file("sentences", "s.parquet", "v1.0", smoke=True).parent.name == "v1.0"           # 실제 결과 우선


def test_verdict_labels_and_token_limits():
    assert common.VERDICTS == ("맞음", "다름", "근거 없음")                       # M2 근거 일치 보조 출력
    assert (common.MAX_EVIDENCE_TOKENS, common.MAX_PARAGRAPH_TOKENS, common.TOP_K) == (100, 384, 3)   # 변경 안내
    assert (common.LABEL_SUPPORTED, common.LABEL_CONTRADICTED, common.LABEL_NO_EVIDENCE) == (0, 1, 2)


def test_regex_split():
    assert regex_split("첫 문장이다. 둘째 문장인가? 셋째!") == ["첫 문장이다.", "둘째 문장인가?", "셋째!"]


def test_kss_backend_is_passed(monkeypatch):
    """KSS 백엔드 옵션이 kss.split_sentences에 그대로 전달되는지 (가짜 kss 모듈로 확인)."""
    calls = {}

    def fake_split(texts, backend, num_workers):
        calls.update(backend=backend, num_workers=num_workers)
        return [[" 가. ", "", "나."] for _ in texts]

    monkeypatch.setitem(sys.modules, "kss", type(sys)("kss"))
    monkeypatch.setattr(sys.modules["kss"], "split_sentences", fake_split, raising=False)
    assert list(make_splitter("kss", 0)(["x"])) == [["가.", "나."]]
    assert calls == {"backend": "fast", "num_workers": "auto"}
    list(make_splitter("kss", 2, "pecab")(["x"]))
    assert calls == {"backend": "pecab", "num_workers": 2}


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
