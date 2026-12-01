"""select_claims.py 점검 (문장은 모두 지어낸 것. AI Hub 원문 아님).

가짜 토크나이저는 'form/TAG' 를 띄어쓰기로 이어 쓴 글을 Kiwi 토큰처럼 바꾼다. Kiwi가 깔려 있으면 실제 Kiwi로도 확인한다.

    pytest ai/training/m2/test_select_claims.py
"""
import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))  # ai/training/m2
from select_claims import (ClaimDetector, ClaimRules, answer_keys, answer_text, assign_sentence_ids,  # noqa: E402
                           build_disease_terms, drop_duplicate_claims, judge_claims, sample_answers, split_answers)


def fake_tokenize(sents):
    return [[SimpleNamespace(form=f, tag=t) for f, t in (w.rsplit("/", 1) for w in s.split())] for s in sents]


DISEASES = ["역류성 식도염", "급성 신우신염(신우신염)", "감기"]
TERMS, _ = build_disease_terms(DISEASES, {"이석증": [("BPPV", "같은 말"), ("양성 발작성 체위성 현훈", "같은 말")]})
DET = ClaimDetector(TERMS, tokenize=fake_tokenize)


def match(tagged: str) -> dict:
    return DET.match(fake_tokenize([tagged])[0])


def test_disease_terms_include_aliases_and_synonyms():
    assert {"역류성식도염", "급성신우신염", "신우신염", "감기", "bppv", "양성발작성체위성현훈"} <= TERMS


def test_disease_matches_joined_noun_tokens():
    assert match("역류/NNG 성/XSN 식도염/NNG 은/JX 흔하/VA ㅂ니다/EF")["disease"] == ["역류성식도염"]
    assert match("BPPV/SL 는/JX 자세/NNG 를/JKO 바꾸/VV 면/EC")["disease"] == ["bppv"]
    assert match("감/NNG 기분/NNG 이/JKS 좋/VA 다/EF")["disease"] == []  # '감'+'기분'은 '감기'가 아님


@pytest.mark.parametrize("tagged, drug", [
    ("해열제/NNG 를/JKO 드시/VV 세요/EF", "해열제"),
    ("혈압/NNG 약/NNG 은/JX 끊/VV 지/EC 마/VX 세요/EF", "혈압약"),
    ("항히스타민/NNG 제/XSN 가/JKS 도움/NNG", "항히스타민제"),
    ("아지스로마이신/NNG 을/JKO 처방/NNG", "아지스로마이신"),
])
def test_drug_names(tagged, drug):
    assert drug in match(tagged)["drug"]


@pytest.mark.parametrize("tagged", [
    "진료/NNG 예약/NNG 을/JKO 하/VV 세요/EF",           # 예약은 약이 아님
    "약/MM 2/SN 주/NNB 정도/NNG 걸리/VV ㅂ니다/EF",      # '약 2주'의 약
    "문제/NNG 가/JKS 해결/NNG 되/XSV ㅂ니다/EF",         # '…제'로 끝나도 약이 아님
])
def test_not_drug(tagged):
    assert match(tagged)["drug"] == []


def test_symptoms_from_nouns_and_verbs():
    assert match("기침/NNG 과/JC 가래/NNG 가/JKS 있/VA 으면/EC")["symptom"] == ["가래", "기침"]
    assert match("다리/NNG 가/JKS 붓/VV-R 었/EP 다/EF")["symptom"] == ["붓"]


@pytest.mark.parametrize("tagged, number", [
    ("하루/NNG 3/SN 회/NNB 드시/VV 세요/EF", ["3회"]),
    ("1/SN ~/SO 2/SN 주/NNB 쉬/VV 세요/EF", ["1~2주"]),
    ("두/MM 번/NNB 나누/VV 어/EC", ["두번"]),
    ("38.5/SN 도/NNB 이상/NNG", ["38.5도"]),
    ("500/SN mg/SL 을/JKO", ["500mg"]),
    ("1/SN ./SF 물/NNG 을/JKO 마시/VV 세요/EF", []),   # 목록 번호는 수치가 아님
])
def test_numbers_need_a_unit(tagged, number):
    assert match(tagged)["number"] == number


def test_judge_claims_marks_reasons():
    sents = ["안녕/NNG 하/XSV 세요/EF 걱정/NNG 되/XSV 시/EP 죠/EF",            # 판정할 내용 없음
             "열/NNG",                                                     # 10자 미만
             "해열제/NNG 를/JKO 하루/NNG 3/SN 회/NNB 드시/VV 세요/EF",       # 주장 문장
             "기침/NNG " * 40]                                             # 토큰 수 초과
    count = lambda xs: [len(x.split()) * 2 for x in xs]  # noqa: E731
    df = judge_claims(sents, DET, count, ClaimRules(min_chars=10, max_tokens=60))
    assert df["exclude_reason"].tolist() == ["no_criterion", "short", "", "too_long"]
    assert df["is_claim"].tolist() == [False, False, True, False]
    assert df.loc[2, "drug_terms"] == ["해열제"] and df.loc[2, "number_terms"] == ["3회"]


def test_answer_key_matches_select_m2_sources():
    meta = pd.DataFrame({"split": ["train", "train", "valid", "train"],
                         "file": ["a.json", "a.json", "a.json", "b.json"]})
    assert answer_keys(meta).tolist() == ["train:a.json:0", "train:a.json:1", "valid:a.json:0", "train:b.json:0"]


def test_answer_text_joins_three_parts():
    df = pd.DataFrame({"intro": ["안녕하세요."], "body": [None], "conclusion": ["  병원에   가세요. "]})
    assert answer_text(df).tolist() == ["안녕하세요. 병원에 가세요."]


def test_sample_answers_even_by_disease_and_keeps_included():
    meta = pd.DataFrame({"disease": ["감기"] * 50 + ["비염"] * 50 + ["치질"] * 2})
    meta["answer_key"] = [f"k{i}" for i in range(len(meta))]
    rows = sample_answers(meta, 12, seed=42, include_keys=["k99"])
    picked = meta.iloc[rows]
    assert "k99" in set(picked["answer_key"]) and len(rows) == 13
    counts = picked.drop(index=99)["disease"].value_counts()
    assert counts["치질"] == 2 and counts["감기"] == counts["비염"] == 5  # 적은 질환은 다 쓰고 나머지를 고르게
    assert (rows == sample_answers(meta, 12, seed=42, include_keys=["k99"])).all()  # 시드 고정 → 같은 결과
    assert list(rows) == sorted(rows)


def test_pipeline_ids_only_on_unique_claims():
    texts = ["해열제/NNG 3/SN 회/NNB ./SF | 안녕/NNG 하/XSV 세요/EF ./SF | 해열제/NNG 3/SN 회/NNB ./SF",
             "감기/NNG 는/JX 1/SN ~/SO 2/SN 주/NNB 면/EC 낫/VV ./SF"]
    sent = split_answers(["A", "B"], texts, lambda xs: (x.split(" | ") for x in xs))  # ' | ' = 문장 경계
    assert sent["sent_index"].tolist() == [0, 1, 2, 0]
    df = pd.concat([sent, judge_claims(sent["sentence"].tolist(), DET, lambda xs: [5] * len(xs))], axis=1)
    st = drop_duplicate_claims(df, None, seed=42)
    assign_sentence_ids(df)
    assert st["claims_dropped_duplicate"] == 1
    assert df["exclude_reason"].tolist() == ["", "no_criterion", "duplicate", ""]
    assert df["sentence_id"].tolist() == ["S-000000", None, None, "S-000001"]


def test_lexicon_round_trip(tmp_path):
    path = DET.save(tmp_path / "claim_lexicon.json")
    again = ClaimDetector.load(path, tokenize=fake_tokenize)
    assert again.disease_terms == DET.disease_terms


def test_real_kiwi_on_made_up_sentences():
    pytest.importorskip("kiwipiepy")
    det = ClaimDetector(TERMS, workers=1)
    found = det.detect(["아세트아미노펜은 하루 4,000mg을 넘기지 마세요.", "많이 걱정되셨겠어요.",
                        "역류성 식도염은 식후에 바로 눕지 않는 것이 좋습니다.", "다리가 붓고 저리면 진료를 받으세요."])
    assert found[0]["drug"] and found[0]["number"]
    assert not any(found[1].values())
    assert "역류성식도염" in found[2]["disease"]
    assert found[3]["symptom"]
