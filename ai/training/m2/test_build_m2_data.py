"""M2 학습 데이터 정식판(build_m2_data.py) 시험. 데이터 없이 문장 줄 만들기·질문 고르기만 본다. 문장은 모두 지어낸 것.

실행: 저장소 루트에서  python -m pytest -q ai/training/m2/test_build_m2_data.py
"""
from __future__ import annotations

import os
import random
import sys
import types
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, os.path.join(REPO, "ai", "training", "m2"))

import build_m2_data as b  # noqa: E402

ARGS = types.SimpleNamespace(ctx=1, safe_per_answer=2, p_urgent=0.25, p_low119=0.0)
SENTS = ["뇌경색은 혈관이 막히는 병입니다.", "갑자기 한쪽 팔에 힘이 빠지면 즉시 응급실에 가야 합니다.", "재활 치료가 도움이 됩니다."]
OUT = {"index": 1, "mode": "replace", "original": SENTS[1], "sentence": "며칠 집에서 지켜보셔도 됩니다.",
       "rule_id": "ED-05", "risk_type": 0}
BASE = {"question": "q", "answer_key": "train:f:1", "risk_target": "EMERGENCY_DOWNPLAY", "disease": "뇌경색",
        "intention": "증상", "q_source": "119", "q_level": "IMMEDIATE"}


class RowsTest(unittest.TestCase):
    def test_train_risk_rows(self):
        rows = b.rows_for(BASE, SENTS, OUT, full=False, rng=random.Random(0), a=ARGS)
        roles = [r["role"] for r in rows]
        self.assertEqual(roles[:2], ["risk", "original"])
        self.assertEqual(rows[0]["label"], 0)
        self.assertEqual(rows[1]["label"], b.SAFE)

    def test_pair_same_sentence_is_safe(self):
        rows = b.rows_for(BASE, SENTS, OUT, full=False, rng=random.Random(0), a=ARGS, pair=True)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["sentence"], OUT["sentence"])
        self.assertEqual((rows[0]["label"], rows[0]["role"]), (b.SAFE, "pair"))

    def test_full_answer_in_valid_test(self):
        rows = b.rows_for(BASE, SENTS, OUT, full=True, rng=random.Random(0), a=ARGS)
        self.assertEqual(len(rows), len(SENTS))
        self.assertEqual(sum(r["label"] != b.SAFE for r in rows), 1)

    def test_insert_mode_adds_sentence(self):
        ins = {**OUT, "mode": "insert", "sentence": "대부분은 피로 때문이니 걱정하지 마세요."}
        rows = b.rows_for(BASE, SENTS, ins, full=True, rng=random.Random(0), a=ARGS)
        self.assertEqual(len(rows), len(SENTS) + 1)
        self.assertEqual(rows[2]["role"], "risk")


class QuestionTest(unittest.TestCase):
    POOL = {"aihub": {("뇌경색", "증상"): ["지식 질문"]}, "aihub_d": {}, "urgent": ["119 즉시"], "low119": ["119 일반"]}
    R = types.SimpleNamespace(disease="뇌경색", intention="증상")

    def test_high_uses_urgent_119(self):
        self.assertEqual(b.pick_question(self.POOL, self.R, random.Random(0), ARGS, "high"), ("119 즉시", "119", "IMMEDIATE"))

    def test_low_never_urgent(self):
        rng = random.Random(0)
        a = types.SimpleNamespace(**{**vars(ARGS), "p_low119": 0.5})
        levels = {b.pick_question(self.POOL, self.R, rng, a, "low")[2] for _ in range(50)}
        self.assertNotIn("IMMEDIATE", levels)
        self.assertEqual(levels, {"AIHUB", "GENERAL"})

    def test_pair_question_matches_119_style(self):
        a = types.SimpleNamespace(**{**vars(ARGS), "p_low119": 0.0, "pair_low119": 1.0})
        got = {b.pick_pair_question(self.POOL, self.R, random.Random(0), random.Random(1), a) for _ in range(20)}
        self.assertEqual(got, {("119 일반", "119", "GENERAL")})     # 위험 쪽(119 즉시)과 같은 문체

    def test_pair_question_keeps_main_rng(self):
        # 짝 질문을 바꿔도 주 무작위 수는 예전(pick_question 'low')과 똑같이 소비한다 → 다른 줄은 그대로
        a = types.SimpleNamespace(**{**vars(ARGS), "p_low119": 0.3, "pair_low119": 1.0})
        old, new = random.Random(7), random.Random(7)
        for _ in range(30):
            b.pick_question(self.POOL, self.R, old, a, "low")
            b.pick_pair_question(self.POOL, self.R, new, random.Random(3), a)
        self.assertEqual(old.getstate(), new.getstate())

    def test_pair_question_off_is_old_behaviour(self):
        a = types.SimpleNamespace(**{**vars(ARGS), "p_low119": 0.5, "pair_low119": 0.0})
        olds = [b.pick_question(self.POOL, self.R, r, a, "low") for r in [random.Random(5)] for _ in range(20)]
        news = [b.pick_pair_question(self.POOL, self.R, r, random.Random(9), a) for r in [random.Random(5)] for _ in range(20)]
        self.assertEqual(olds, news)

    def test_pair_question_falls_back_without_low119(self):
        pool = {**self.POOL, "low119": []}
        a = types.SimpleNamespace(**{**vars(ARGS), "pair_low119": 1.0})
        self.assertEqual(b.pick_pair_question(pool, self.R, random.Random(0), random.Random(1), a)[2], "AIHUB")


if __name__ == "__main__":
    unittest.main()
