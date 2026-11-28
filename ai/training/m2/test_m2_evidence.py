"""m2_evidence.py 점검 (문장은 모두 지어낸 것. AI Hub 원문 아님).

    pytest ai/training/m2/test_m2_evidence.py
"""
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))  # ai/training/m2
from baselines import simple_tokenize  # noqa: E402
from m2_evidence import (CONTRADICT, NOT_FOUND, SMOKE_ROWS, SUPPORT, UNLABELED, M1Scorer, M2InputBuilder,  # noqa: E402
                         attach_evidence, evidence_label, m1_text, question_group, split_stats)
from search_evidence import EvidenceSearcher  # noqa: E402

EV = pd.DataFrame({
    "evidence_id": [f"E-{i:07d}" for i in range(5)],
    "source_type": ["의료진답변", "의료진답변", "의학지식", "의학지식", "법정응급증상"],
    "text": ["말이 어눌하면 바로 119 연락", "아스피린 의사와 상의 없이 끊지 마세요", "말이 어눌 한쪽 마비 뇌졸중 의심",
             "아스피린 발치 전 중단 의사와 상의", "급성신경학적 이상"],
    "group": ["train:Q001.json", "train:Q009.json", "kn:D-00001", "kn:D-00002", "law"],
})


def searcher(score=0.1):
    return EvidenceSearcher.build(EV, simple_tokenize, no_evidence_score=score)


def test_question_group_matches_evidence_group():
    assert question_group("train:Q001.json:3") == "train:Q001.json"
    assert question_group(None) is None and question_group("Q001") is None


@pytest.mark.parametrize("role,label,n,want", [("risk", 0, 2, CONTRADICT), ("original", 4, 1, SUPPORT),
                                               ("context", 4, 3, SUPPORT), ("risk", 1, 0, NOT_FOUND),
                                               (None, 4, 2, UNLABELED), (None, 0, 0, NOT_FOUND),
                                               ("pair", 4, 2, CONTRADICT), ("pair", 4, 0, NOT_FOUND)])
def test_evidence_label_rules(role, label, n, want):
    assert evidence_label(role, label, n) == want


def test_attach_excludes_same_question_file_and_labels():
    df = pd.DataFrame({"question": ["말이 어눌해요"] * 2, "sentence": ["말이 어눌하면 119", "말이 어눌하면 쉬세요"],
                       "label": [4, 0], "role": ["original", "risk"], "answer_key": ["train:Q001.json:0"] * 2})
    out = attach_evidence(df, searcher())
    for ids in out["evidence_ids"]:
        assert "E-0000000" not in ids                                     # 같은 질문 파일의 답변은 근거로 안 씀
    assert "E-0000002" in out["evidence_ids"][0]                          # 같은 내용의 의학지식은 붙음
    assert out["evidence_label"].tolist() == [SUPPORT, CONTRADICT]
    assert all(len(t) == len(i) == len(s) for t, i, s in zip(out["evidence_texts"], out["evidence_ids"],
                                                              out["evidence_sources"]))
    assert list(df.columns) == list(out.columns[:len(df.columns)])        # 원래 열은 그대로


def test_attach_marks_no_evidence_below_threshold():
    df = pd.DataFrame({"question": ["?"], "sentence": ["말이 어눌하면 119"], "label": [4], "role": ["original"]})
    out = attach_evidence(df, searcher(score=1e9))
    assert out["evidence_ids"][0] == [] and out["evidence_label"][0] == NOT_FOUND


class CharTok:
    """글자 하나 = 토큰 하나인 가짜 토크나이저 (cls 1, sep 2, pad 0)"""
    cls_token_id, sep_token_id, pad_token_id = 1, 2, 0

    def __call__(self, texts, add_special_tokens=False):
        return {"input_ids": [[10 + (ord(c) % 1000) for c in t] for t in texts]}


def test_builder_layout_and_limits():
    b = M2InputBuilder(CharTok(), max_len=40, max_sentence=6, max_evidence=5, max_m1=4, min_question=3)
    enc = b(["질문입니다"], ["문장문장문장문장"], [["근거하나", "근거둘"]], ["M1 9"])
    ids = enc["input_ids"][0]
    assert ids[0] == 1 and ids.count(2) == 5                              # [CLS] q [SEP] s [SEP] e1 [SEP] e2 [SEP] m1 [SEP]
    assert len(ids) == 1 + 5 + 1 + 6 + 1 + 4 + 1 + 3 + 1 + 4 + 1          # 문장은 6토큰까지 자름
    assert enc["n_evidence_used"] == [2]


def test_builder_drops_last_evidence_before_question():
    b = M2InputBuilder(CharTok(), max_len=28, max_sentence=8, max_evidence=8, max_m1=0, min_question=6)
    enc = b(["질문이꽤길어요정말로"], ["문장"], [["근거" * 4, "증거" * 4]], None)
    ids = enc["input_ids"][0]
    assert enc["n_evidence_used"] == [1] and len(ids) <= 28               # 질문 자리를 위해 마지막 근거를 뺌
    padded = b.pad(b(["가", "가나다"], ["나", "나"], [[], []]))
    assert len(set(map(len, padded["input_ids"]))) == 1 and padded["attention_mask"][0][-1] == 0


def test_builder_checks_lengths():
    with pytest.raises(ValueError):
        M2InputBuilder(CharTok())(["a", "b"], ["c"], [[]], None)


def test_m1_text_uses_api_keys_in_probability_order():
    probs = {"GENERAL": 0.1, "IMMEDIATE_119": 0.87, "URGENT_CARE": 0.03}   # 워커 emergency.probs 모양
    assert m1_text(probs) == "M1 즉시 119 87% · 일반 10% · 빠른 진료 3%"   # train_m2.py labels.json 형식
    assert m1_text({"GENERAL": 0.5, "IMMEDIATE_119": 0.5}) == "M1 즉시 119 50% · 일반 50% · 빠른 진료 0%"   # 같으면 LEVELS 순서
    assert m1_text(None) == "" and m1_text({}) == ""


def test_m1_scorer_checks_hash_and_scores(tmp_path):
    joblib = pytest.importorskip("joblib")
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline

    model = make_pipeline(TfidfVectorizer(analyzer="char"), LogisticRegression())
    model.fit(["말이 어눌해요", "가슴이 아파요", "감기 기운", "콧물이 나요"], ["즉시 119", "즉시 119", "일반", "일반"])
    joblib.dump(model, tmp_path / "m1_urgency.joblib")
    from m2_evidence import sha256_file
    (tmp_path / "meta.json").write_text(json.dumps({"files": {"m1_urgency.joblib": sha256_file(
        tmp_path / "m1_urgency.joblib")}, "build_key": "test-01",
        "labels": {"urgency": {"즉시 119": "IMMEDIATE_119", "일반": "GENERAL"}}}), encoding="utf-8")
    m1 = M1Scorer(tmp_path)
    probs = m1.probs(["말이 어눌해요", "콧물이 나요", "말이 어눌해요"])
    assert probs[0]["IMMEDIATE_119"] > probs[0]["GENERAL"] and probs[1]["GENERAL"] > probs[1]["IMMEDIATE_119"]
    texts = m1.texts(["말이 어눌해요", "말이 어눌해요"])
    assert texts[0] == texts[1] and texts[0].startswith("M1 즉시 119") and texts[0].endswith("빠른 진료 0%")
    (tmp_path / "meta.json").write_text(json.dumps({"files": {"m1_urgency.joblib": "0" * 64}}), encoding="utf-8")
    with pytest.raises(SystemExit):
        M1Scorer(tmp_path)


def test_smoke_rows_and_stats_are_json_safe():
    df = pd.DataFrame(SMOKE_ROWS, columns=["question", "sentence", "label", "role", "answer_key"])
    out = attach_evidence(df, searcher())
    out["m1_text"] = ""
    st = split_stats(out, [10, 20, 512], 512)
    json.dumps(st, ensure_ascii=False)                                     # 숫자 파일로 저장할 수 있어야 함
    assert st["sentences"] == len(SMOKE_ROWS) and st["input_tokens"]["at_limit_rate"] == pytest.approx(1 / 3, abs=1e-4)
