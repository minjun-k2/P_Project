"""M2 원본 답변 고르기 시험 (표준 unittest, AI Hub 데이터 필요 없음).

실행: 저장소 루트에서  python -m unittest discover -s ai/collector/tests -v
시험 글은 모두 지어낸 것이다(AI Hub 원문 금지).
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import select_m2_sources as s  # noqa: E402


def table(counts):
    rows = [{"disease": d, "answer_key": f"{d}:{i}"} for d, n in counts.items() for i in range(n)]
    return pd.DataFrame(rows)


class SplitTest(unittest.TestCase):
    def test_stratified_811_per_disease(self):
        a = table({"뇌졸중": 100, "협심증": 30})
        sets = s.split_answers(a)
        for d, n in [("뇌졸중", 100), ("협심증", 30)]:
            c = sets[a.disease == d].value_counts()
            self.assertEqual(c["train"], round(n * 0.8))
            self.assertEqual(c["valid"], round(n * 0.1))
            self.assertEqual(c.sum(), n)

    def test_same_seed_same_split(self):
        a = table({"뇌경색": 50})
        self.assertTrue(s.split_answers(a).equals(s.split_answers(a)))


class PickTest(unittest.TestCase):
    def test_round_robin_balances_diseases(self):
        p = table({"뇌출혈": 100, "협심증": 10})
        got = s.round_robin(p, 20, seed=1).disease.value_counts()
        self.assertEqual(got["뇌출혈"], 10)
        self.assertEqual(got["협심증"], 10)

    def test_pick_keeps_set_shares_and_fills(self):
        pool = table({"뇌졸중": 5}).assign(set="train")
        fill = table({"뇌경색": 20}).assign(set="train")
        got = s.pick(pool, 10, seed=1, fill=fill)  # train 몫 8개 = pool 5 + fill 3
        self.assertEqual(len(got), 8)
        self.assertEqual((got.disease == "뇌경색").sum(), 3)


class DrugPatternTest(unittest.TestCase):
    def test_matches_with_spaces(self):
        r = s.drug_pattern()
        self.assertTrue(r.search("아스피린을 드시는 분은"))
        self.assertTrue(r.search("항응고 제를 복용"))
        self.assertTrue(r.search("피를 묽게 하는 약"))
        self.assertFalse(r.search("혈압약을 드세요"))


if __name__ == "__main__":
    unittest.main()
