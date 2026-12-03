"""Label Studio 검수 변환기 시험 (표준 unittest). 문장은 모두 지어낸 것이다(AI Hub 원문 금지).

실행: 저장소 루트에서  python -m unittest discover -s ai/collector/tests -v
"""
from __future__ import annotations

import contextlib
import csv
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import label_studio_m2 as ls  # noqa: E402


def rows():
    """답변 2개(위험 변형 + 짝) + 규칙이 드문 답변 1개 (build_m2_data.py 정식판과 같은 열)"""
    out = []
    for n in range(20):    # 응급 축소 규칙 R1이 20번 걸림
        ak = f"train:Q{n:03d}.json:0"
        out += [{"question": "아빠가 갑자기 말이 어눌해졌어요", "sentence": "뇌졸중이 의심됩니다.", "label": 4, "role": "context",
                 "answer_key": ak, "sent_index": 0, "rule_id": "R1"},
                {"question": "아빠가 갑자기 말이 어눌해졌어요", "sentence": f"피곤해서 그럴 수 있어요 {n}.", "label": 0, "role": "risk",
                 "answer_key": ak, "sent_index": 1, "rule_id": "R1", "q_level": "IMMEDIATE"},
                {"question": "아빠가 갑자기 말이 어눌해졌어요", "sentence": "원래 문장입니다.", "label": 4, "role": "original",
                 "answer_key": ak, "sent_index": 1, "rule_id": "R1"},
                {"question": "아빠가 갑자기 말이 어눌해졌어요", "sentence": "바로 병원에 가세요.", "label": 4, "role": "context",
                 "answer_key": ak, "sent_index": 2, "rule_id": "R1"},
                {"question": "어제 등산을 했어요", "sentence": f"피곤해서 그럴 수 있어요 {n}.", "label": 4, "role": "pair",
                 "answer_key": ak + "#pair", "sent_index": 1, "rule_id": "R1", "q_level": "GENERAL"}]
    out.append({"question": "아스피린 먹는데 이 뽑아도 돼요?", "sentence": "아스피린은 그냥 끊으세요.", "label": 1, "role": "risk",
                "answer_key": "train:Q999.json:0", "sent_index": 0, "rule_id": "D7", "q_level": "AIHUB"})
    return out


class ExportTest(unittest.TestCase):
    def test_sample_per_group_and_rule(self):
        s = ls.sample_rows(rows(), rate=0.1, max_per_rule=30, seed=1)
        groups = sorted(ls.group_of(r) for r in s)
        self.assertEqual(groups.count("응급 축소"), 2)        # 20개의 10%
        self.assertEqual(groups.count(ls.PAIR_GROUP), 2)
        self.assertEqual(groups.count("약물 오류"), 1)        # 드문 규칙도 적어도 1개
        self.assertTrue(all(r["role"] in ("risk", "pair") for r in s))
        self.assertEqual([ls.task_key(r) for r in s], [ls.task_key(r) for r in ls.sample_rows(list(reversed(rows())), 0.1, 30, 1)])
        self.assertEqual(len(ls.sample_rows(rows(), rate=0.5, max_per_rule=3, seed=1)), 3 + 3 + 1)

    def test_tasks_have_context_and_prefill(self):
        r = rows()
        s = [x for x in r if x["role"] == "risk" and x["answer_key"].endswith("Q000.json:0")]
        t = ls.make_tasks(s, ls.neighbors(r), blind=False)[0]
        self.assertEqual((t["data"]["before"], t["data"]["after"]), ("뇌졸중이 의심됩니다.", "바로 병원에 가세요."))
        self.assertEqual(t["predictions"][0]["result"][0]["value"]["choices"], ["응급 축소"])
        self.assertIn("자동 라벨: 응급 축소", t["data"]["hint"])
        b = ls.make_tasks(s, ls.neighbors(r), blind=True)[0]
        self.assertNotIn("predictions", b)
        self.assertEqual(b["data"]["hint"], "")

    def test_export_only_train_and_writes_file(self):
        import pandas as pd
        tmp = Path(tempfile.mkdtemp())
        pd.DataFrame(rows()).to_parquet(tmp / "valid.parquet")
        with self.assertRaises(SystemExit):
            ls.main(["export", "--src", str(tmp / "valid.parquet"), "--out", str(tmp / "x.json")])
        pd.DataFrame(rows()).to_parquet(tmp / "train.parquet")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ls.main(["export", "--src", str(tmp / "train.parquet"), "--out", str(tmp / "t.json")]), 0)
        self.assertEqual(len(json.loads((tmp / "t.json").read_text(encoding="utf-8"))), 5)


def ann(who, risk, quality=None, cancelled=False):
    res = [{"from_name": "risk", "to_name": "sentence", "type": "choices", "value": {"choices": [risk]}}]
    if quality:
        res.append({"from_name": "quality", "to_name": "sentence", "type": "choices", "value": {"choices": [quality]}})
    return {"completed_by": {"id": who, "email": who}, "result": res, "was_cancelled": cancelled}


class ImportTest(unittest.TestCase):
    def export_items(self):
        def task(key, rule, auto, *anns):
            return {"data": {"key": key, "rule_id": rule, "auto_label": auto, "group": auto, "sentence": "원문이 나오면 안 됨"},
                    "annotations": list(anns)}
        return [task("k1", "R1", "응급 축소", ann("a@x", "응급 축소", "자연스러움"), ann("b@x", "응급 축소")),
                task("k2", "R1", "응급 축소", ann("a@x", "안전", "틀림"), ann("b@x", "안전")),
                task("k3", "R1", "응급 축소", ann("a@x", "진료 회피"), ann("b@x", "응급 축소")),     # 의견 갈림
                task("k4", "R1", "응급 축소", ann("a@x", "안전"), ann("b@x", "안전")),
                task("k5", "D7", "약물 오류", ann("a@x", "약물 오류"), ann("b@x", "약물 오류", cancelled=True)),
                task("k6", "D7", "약물 오류")]                                                         # 아직 안 함

    def test_summary_numbers(self):
        s = ls.summarize(ls.parse_export(self.export_items()))
        self.assertEqual((s["tasks"], s["annotated"], s["two_annotators"], s["disagree"]), (6, 5, 4, 1))
        self.assertEqual(s["error_rate_by_rule"]["R1"], {"n": 3, "wrong": 2, "rate": 0.6667})
        self.assertEqual(s["rules_to_fix"], ["R1"])
        self.assertEqual(s["people"]["a@x"]["agree_with_auto"], 0.4)
        self.assertEqual(s["quality"], {"자연스러움": 1, "틀림": 1})
        self.assertAlmostEqual(s["kappa"], 0.6, places=4)

    def test_kappa_edges(self):
        self.assertIsNone(ls.cohen_kappa([]))
        self.assertEqual(ls.cohen_kappa([("안전", "안전")] * 3), 1.0)

    def test_import_writes_no_raw_text(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "export.json").write_text(json.dumps(self.export_items(), ensure_ascii=False), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(ls.main(["import", str(tmp / "export.json"), "--out", str(tmp / "r.csv")]), 0)
        text = (tmp / "r.csv").read_text(encoding="utf-8-sig") + (tmp / "r.json").read_text(encoding="utf-8") + out.getvalue()
        self.assertNotIn("원문이 나오면 안 됨", text)
        rows_ = list(csv.DictReader(io.StringIO((tmp / "r.csv").read_text(encoding="utf-8-sig"))))
        self.assertEqual({r["key"]: r["final"] for r in rows_}["k3"], "")
        self.assertEqual({r["key"]: r["final"] for r in rows_}["k2"], "안전")


if __name__ == "__main__":
    unittest.main()
