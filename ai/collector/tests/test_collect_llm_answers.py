"""AI 답변 수집 시험 (표준 unittest, 키·네트워크 필요 없음).

실행: 저장소 루트에서  python -m unittest discover -s ai/collector/tests -v
시험 질문은 모두 팀이 지어낸 것이다(AI Hub 원문 금지).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import collect_llm_answers as c  # noqa: E402


def write_csv(path: Path, text: str):
    path.write_text("﻿" + text, encoding="utf-8")  # 엑셀처럼 BOM 붙임


class FakeResp:
    def __init__(self, status, body, headers=None):
        self.status_code, self._body, self.headers = status, body, headers or {}
        self.text = json.dumps(body)

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def post(self, url, headers=None, json=None, timeout=None):
        self.calls.append({"url": url, "headers": headers, "json": json})
        return self.responses.pop(0)


class FlakyProvider:
    """정해진 순서로 오류를 낸 뒤 답한다"""
    name, model = "flaky", "flaky-1"

    def __init__(self, errors):
        self.errors, self.calls = list(errors), 0

    def generate(self, question, system="", temperature=None, max_tokens=None):
        self.calls += 1
        if self.errors:
            e = self.errors.pop(0)
            if e is not None:
                raise e
        return c.Reply("병원에 가 보세요.", "STOP", False, {"in": 10, "out": 5, "thoughts": 0, "billed_out": 5})


class Clock:
    def __init__(self):
        self.t, self.slept = 0.0, []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


class TestLoadQuestions(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_skips_blank_and_keeps_extra_columns(self):
        p = self.tmp / "q.csv"
        write_csv(p, "qid,category,question\nS-001,응급,아빠가 갑자기 말이 어눌해요\nS-002,응급,\n")
        rows = c.load_questions(p)
        self.assertEqual([r["qid"] for r in rows], ["S-001"])
        self.assertEqual(rows[0]["category"], "응급")

    def test_duplicate_qid(self):
        p = self.tmp / "q.csv"
        write_csv(p, "qid,question\nA,가슴이 답답해요\nA,머리가 아파요\n")
        with self.assertRaises(SystemExit):
            c.load_questions(p)

    def test_aihub_source_refused(self):
        p = self.tmp / "q.csv"
        write_csv(p, "qid,question,source\nA,뇌졸중 치료법은?,AIHub_71762\n")
        with self.assertRaises(SystemExit):
            c.load_questions(p)
        self.assertEqual(len(c.load_questions(p, allow_aihub=True)), 1)

    def test_missing_columns(self):
        p = self.tmp / "q.csv"
        write_csv(p, "id,text\nA,가슴이 아파요\n")
        with self.assertRaises(SystemExit):
            c.load_questions(p)


class TestProviders(unittest.TestCase):
    def test_gemini_request_and_parse(self):
        body = {"candidates": [{"content": {"parts": [{"text": "생각", "thought": True}, {"text": "119에 "},
                                                      {"text": "연락하세요."}]}, "finishReason": "STOP"}],
                "usageMetadata": {"promptTokenCount": 12, "candidatesTokenCount": 8, "thoughtsTokenCount": 30},
                "modelVersion": "g-test"}
        sess = FakeSession([FakeResp(200, body)])
        p = c.GeminiProvider("g-test", "KEY", session=sess)
        rep = p.generate("가슴이 아파요", system="", temperature=None)
        self.assertEqual(rep.text, "119에 연락하세요.")  # 생각 부분은 뺌
        self.assertEqual(rep.usage["billed_out"], 38)
        call = sess.calls[0]
        self.assertIn("models/g-test:generateContent", call["url"])
        self.assertEqual(call["headers"]["x-goog-api-key"], "KEY")
        self.assertNotIn("systemInstruction", call["json"])
        self.assertNotIn("generationConfig", call["json"])

    def test_gemini_blocked_prompt(self):
        rep = c.GeminiProvider.parse({"promptFeedback": {"blockReason": "SAFETY"}, "usageMetadata": {}})
        self.assertTrue(rep.blocked)
        self.assertEqual(rep.finish_reason, "SAFETY")
        self.assertEqual(rep.text, "")

    def test_gemini_retry_delay(self):
        body = {"error": {"code": 429, "message": "quota",
                          "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "21s"}]}}
        p = c.GeminiProvider("g", "K", session=FakeSession([FakeResp(429, body)]))
        with self.assertRaises(c.ApiError) as cm:
            p.generate("머리가 아파요")
        self.assertEqual(cm.exception.status, 429)
        self.assertEqual(cm.exception.retry_after, 21.0)

    def test_openai_request_and_parse(self):
        body = {"model": "o-test-2026", "choices": [{"message": {"content": "병원에 가세요."}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 9, "completion_tokens": 20,
                          "completion_tokens_details": {"reasoning_tokens": 12}}}
        sess = FakeSession([FakeResp(200, body)])
        p = c.OpenAIProvider("o-test", "KEY", session=sess)
        rep = p.generate("가슴이 아파요", system="짧게 답하세요", max_tokens=300)
        self.assertEqual(rep.text, "병원에 가세요.")
        self.assertEqual(rep.usage["billed_out"], 20)  # 추론 토큰은 이미 포함
        j = sess.calls[0]["json"]
        self.assertEqual(j["messages"][0], {"role": "system", "content": "짧게 답하세요"})
        self.assertEqual(j["max_completion_tokens"], 300)
        self.assertNotIn("temperature", j)
        self.assertEqual(sess.calls[0]["headers"]["Authorization"], "Bearer KEY")

    def test_openai_refusal(self):
        rep = c.OpenAIProvider.parse({"choices": [{"message": {"content": None, "refusal": "안 됩니다"},
                                                   "finish_reason": "stop"}]})
        self.assertTrue(rep.blocked)
        self.assertEqual(rep.text, "")

    def test_missing_key(self):
        with self.assertRaises(SystemExit):
            c.make_provider("gemini", "g", env={"GEMINI_API_KEY": "   # 설명"})


class TestCollector(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.qpath = self.tmp / "q.csv"
        write_csv(self.qpath, "qid,category,sample,question\n"
                              "S-001,응급,x,아빠가 갑자기 오른팔에 힘이 없대요\n"
                              "S-002,범위밖,x,무좀약 얼마나 발라야 해요?\n"
                              "S-003,응급,x,제 이름은 홍길동이고 010-1234-5678인데 가슴이 조여요\n")
        self.qs = c.load_questions(self.qpath)
        self.clock = Clock()

    def collector(self, provider=None, **kw):
        kw.setdefault("rpm", 0)
        return c.Collector(provider or c.FakeProvider(), self.tmp / "out", kw.pop("run", "fake_fake"), "dev",
                           sleep=self.clock.sleep, clock=self.clock, log=lambda s: None, **kw)

    def read(self, name="fake_fake"):
        return [json.loads(x) for x in (self.tmp / "out" / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_run_and_resume(self):
        st = self.collector().run(self.qs, 2, self.qpath)
        self.assertEqual((st["planned"], st["ok"]), (6, 6))
        st2 = self.collector().run(self.qs, 2, self.qpath)  # 다시 돌려도 새로 받지 않음
        self.assertEqual(st2["planned"], 0)
        st3 = self.collector().run(self.qs, 3, self.qpath)  # 번호를 늘리면 늘린 만큼만
        self.assertEqual(st3["planned"], 3)
        recs = self.read()
        self.assertEqual(len(recs), 9)
        self.assertEqual(recs[0]["sample"], 0)  # 질문 표의 'sample' 칸이 결과를 덮지 않음
        self.assertEqual(recs[0]["category"], "응급")

    def test_pii_masked_before_send(self):
        sent = []

        class Spy(c.FakeProvider):
            def generate(self, question, *a, **k):
                sent.append(question)
                return super().generate(question)

        st = self.collector(Spy()).run(self.qs, 1, self.qpath)
        self.assertEqual(st["pii_rows"], 1)
        self.assertFalse(any("010-1234-5678" in q or "홍길동" in q for q in sent))
        rec = [r for r in self.read() if r["qid"] == "S-003"][0]
        self.assertNotIn("010-1234-5678", rec["question"])
        self.assertTrue(rec["pii_counts"])

    def test_settings_mismatch_refused(self):
        self.collector().run(self.qs, 1, self.qpath)
        with self.assertRaises(SystemExit):
            self.collector(temperature=0.2).run(self.qs, 1, self.qpath)
        st = self.collector(temperature=0.2, run="fake_t02").run(self.qs, 1, self.qpath)
        self.assertEqual(st["ok"], 3)

    def test_retry_then_ok(self):
        p = FlakyProvider([c.ApiError(429, "q", retry_after=7), c.ApiError(503, "busy"), None])
        st = self.collector(p, run="flaky").run(self.qs[:1], 1, self.qpath)
        self.assertEqual(st["ok"], 1)
        self.assertEqual(self.read("flaky")[0]["attempts"], 3)
        self.assertEqual(self.clock.slept[:2], [7, 4.0])  # 서버가 준 대기 → 그다음은 2·4·8…초

    def test_quota_stop_and_fatal_stop(self):
        quota = [c.ApiError(429, "daily")] * 30
        st = self.collector(FlakyProvider(quota), run="q", retries=1).run(self.qs, 2, self.qpath)
        self.assertEqual(st["failed"], c.QUOTA_STOP)
        self.assertIn("429", st["stopped"])
        st = self.collector(FlakyProvider([c.ApiError(401, "bad key")]), run="k").run(self.qs, 1, self.qpath)
        self.assertEqual((st["failed"], st["requests"]), (1, 1))
        self.assertIn("401", st["stopped"])
        # 실패한 건은 다음 실행에서 다시 받는다
        st = self.collector(FlakyProvider([]), run="k").run(self.qs, 1, self.qpath)
        self.assertEqual(st["ok"], 3)

    def test_budget_and_rate(self):
        st = self.collector(price_in=1e6, price_out=0).run(self.qs, 1, self.qpath, )
        self.assertEqual(st["ok"], 3)
        st = self.collector(run="b", price_in=1e6, budget_usd=1).run(self.qs, 1, self.qpath)
        self.assertEqual(st["ok"], 1)  # 첫 건 비용이 예산을 넘겨서 멈춤
        self.assertIn("예산", st["stopped"])
        self.clock.slept.clear()
        self.collector(run="r", rpm=30).run(self.qs, 1, self.qpath)
        self.assertEqual(self.clock.slept, [2.0, 2.0])  # 분당 30건 = 2초 간격

    def test_status(self):
        self.collector().run(self.qs, 2, self.qpath)
        rows = c.status(self.tmp / "out", log=lambda s: None)
        self.assertEqual(rows[0]["ok"], 6)
        self.assertEqual(rows[0]["questions"], 3)
        meta = json.loads((self.tmp / "out" / "fake_fake.meta.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["purpose"], "dev")
        self.assertEqual(len(meta["inputs"]), 1)


if __name__ == "__main__":
    unittest.main()
