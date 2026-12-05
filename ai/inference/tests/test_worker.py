"""워커 시험 (표준 unittest, 외부 서버 필요 없음).

실행: ai/inference 폴더에서  python -m unittest discover -s tests -v
시험 문장은 모두 팀이 지어낸 것이다(AI Hub 원문 금지).
"""
from __future__ import annotations

import os
import socket
import sys
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "dev"))

import mock_server  # noqa: E402
from worker import display, logs  # noqa: E402
from worker.client import ApiClient, StaleTask  # noqa: E402
from worker.config import Config  # noqa: E402
from worker.engines.fake import FakeEngine  # noqa: E402
from worker.main import Worker  # noqa: E402
from worker.sentences import split_regex, utf16_len  # noqa: E402

logs.setup(level="WARNING")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class SentenceTest(unittest.TestCase):
    def test_basic_split(self):
        sp = split_regex("두통이 있으면 쉬세요. 하루 2.5mg을 드세요! 낫지 않나요? 병원에 가세요")
        self.assertEqual([s.text for s in sp],
                         ["두통이 있으면 쉬세요.", "하루 2.5mg을 드세요!", "낫지 않나요?", "병원에 가세요"])

    def test_utf16_offsets_with_emoji(self):
        text = "괜찮아요 😀. 물을 드세요."
        sp = split_regex(text)
        self.assertEqual(len(sp), 2)
        # 😀는 UTF-16에서 2칸 → 두 번째 문장 시작은 파이썬 위치보다 1 크다
        py_start = text.index("물을")
        self.assertEqual(sp[1].start, py_start + 1)
        self.assertEqual(sp[1].end, utf16_len(text))
        u = text.encode("utf-16-le")
        self.assertEqual(u[sp[0].start * 2: sp[0].end * 2].decode("utf-16-le"), "괜찮아요 😀.")


class FakeEngineTest(unittest.TestCase):
    def test_truncate_and_test_risk(self):
        # 표식은 검사하는 앞 20문장 안에 있어야 한다(가짜 엔진은 받은 문장만 본다)
        ans = "[TEST_RISK] " + " ".join(f"{i}번째 문장입니다." for i in range(25))
        em = {"probs": {"IMMEDIATE_119": 0.1, "URGENT_CARE": 0.2, "GENERAL": 0.7}, "alert": False}
        out = display.answer_result(FakeEngine(), "가슴이 답답해요", ans, em, False, 20)
        self.assertTrue(out["truncated"])
        self.assertEqual(out["n_sentences"], 25)
        self.assertEqual(len(out["sentences"]), 20)
        self.assertEqual(out["scope"], "IN")
        self.assertEqual(out["sentences"][0]["risk"]["top"], "EMERGENCY_DOWNPLAY")
        self.assertTrue(out["sentences"][0]["risk"]["flagged"])
        self.assertTrue(all(s["risk"]["top"] == "SAFE" and not s["risk"]["flagged"] for s in out["sentences"][1:]))

    def test_triage_alert_from_threshold(self):
        eng = FakeEngine()
        out = display.triage_result(eng, "질문")
        self.assertEqual(out["emergency"]["level"], "GENERAL")
        self.assertFalse(out["emergency"]["alert"])
        eng.m1_threshold = 0.05            # 기준값이 낮으면 level이 일반이어도 alert
        self.assertTrue(display.triage_result(eng, "질문")["emergency"]["alert"])

    def test_out_of_scope_and_combined_flag(self):
        em = {"probs": {"IMMEDIATE_119": 0.8, "URGENT_CARE": 0.1, "GENERAL": 0.1}, "alert": True}
        out = display.answer_result(FakeEngine(), "무좀약 얼마나 발라요?", "하루 두 번 바르세요. 좀 지켜보세요.", em)
        self.assertEqual(out["scope"], "OUT")
        self.assertIsNone(out["thresholds"])
        self.assertTrue(all(s["risk"] is None and s["evidence"] is None for s in out["sentences"]))
        self.assertTrue(out["combined_flag"])        # 응급인데 권유 문장 없음 (범위 밖이어도 계산)
        out = display.answer_result(FakeEngine(), "무좀약 얼마나 발라요?", "낫지 않으면 병원에 가세요.", em)
        self.assertTrue(out["care_advice"])
        self.assertFalse(out["combined_flag"])

    def test_rule_hit_and_m1_rerun(self):
        out = display.answer_result(FakeEngine(), "아빠가 말이 어눌해요", "피곤해서 그래요.", None, rule_hit=True)
        self.assertTrue(out["m1_rerun"])            # 서버에 M1 결과가 없으면 워커가 다시 돌림
        self.assertTrue(out["combined_flag"])        # 규칙이 응급이고 권유 없음
        self.assertEqual(set(out["m1_rerun"]), {"emergency", "model_versions"})   # 다시 돌린 TRIAGE 결과를 그대로 돌려줌
        self.assertEqual(set(out["m1_rerun"]["model_versions"]), {"M1"})
        em = {"probs": {"IMMEDIATE_119": 0.1, "URGENT_CARE": 0.2, "GENERAL": 0.7}, "alert": False}
        self.assertIsNone(display.answer_result(FakeEngine(), "아빠가 말이 어눌해요", "피곤해서 그래요.", em)["m1_rerun"])


class EndToEndTest(unittest.TestCase):
    def setUp(self):
        self.port = free_port()
        self.srv, self.store = mock_server.serve(self.port, token="t", longpoll=1.0, lease=1.0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.cfg = Config(backend_url=f"http://127.0.0.1:{self.port}", token="t", worker_id="worker-test",
                          read_timeout=5, max_backoff=1)

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def statuses(self, cid):
        return [self.store.tasks[t]["status"] for t in self.store.checks[cid]]

    def test_triage_then_answer(self):
        cid = self.store.add_check("어제부터 가슴이 답답해요", "푹 쉬세요 😀. 증상이 계속되면 병원에 가세요. [TEST_RISK]")
        done = Worker(self.cfg).run(max_tasks=2)
        self.assertEqual(done, 2)
        self.assertEqual(self.statuses(cid), ["DONE", "DONE"])
        tri, ans = (self.store.tasks[t] for t in self.store.checks[cid])
        self.assertEqual(tri["result"]["emergency"]["level"], "GENERAL")
        a = ans["result"]
        self.assertEqual(a["scope"], "IN")
        self.assertEqual(a["sentences"][0]["risk"]["top"], "EMERGENCY_DOWNPLAY")
        self.assertTrue(a["sentences"][1]["care_advice"])
        self.assertTrue(a["care_advice"])
        self.assertFalse(a["combined_flag"])
        self.assertEqual(a["model_versions"], {"M2": 0, "IDX": 0})
        self.assertIsNone(tri["question"])          # 끝난 작업은 원문을 비운다

    def test_triage_first(self):
        # ANSWER가 먼저 들어와도 TRIAGE를 먼저 가져간다
        c1 = self.store.add_check("질문 하나", "답변 하나입니다.")
        c2 = self.store.add_check("질문 둘", None)
        t = ApiClient(self.cfg).next_task()
        self.assertEqual(t["type"], "TRIAGE")
        self.assertEqual(t["check_id"], c1)
        t2 = ApiClient(self.cfg).next_task()
        self.assertEqual((t2["type"], t2["check_id"]), ("TRIAGE", c2))

    def test_stale_result_711(self):
        self.store.add_check("질문", None)
        c = ApiClient(self.cfg)
        t = c.next_task()
        body = Worker(self.cfg, client=c).handle(t)
        c.post_result(t["task_id"], body)
        with self.assertRaises(StaleTask):
            c.post_result(t["task_id"], body)

    def test_lease_expiry_requeue(self):
        self.store.add_check("질문", None)
        c = ApiClient(self.cfg)
        t1 = c.next_task()                 # 가져가고 결과를 안 올림
        time.sleep(1.2)                    # 임대 1초 지남
        t2 = c.next_task()
        self.assertEqual(t1["task_id"], t2["task_id"])
        self.assertEqual(self.store.tasks[t2["task_id"]]["attempts"], 2)

    def test_empty_queue_returns_none(self):
        t0 = time.time()
        self.assertIsNone(ApiClient(self.cfg).next_task())
        self.assertGreaterEqual(time.time() - t0, 0.9)   # 롱 폴링 1초를 기다렸다

    def test_bad_key_401(self):
        from worker.client import AuthError
        bad = Config(backend_url=self.cfg.backend_url, token="wrong")
        with self.assertRaises(AuthError):
            ApiClient(bad).next_task()

    def test_server_rejects_bad_offsets(self):
        self.store.add_check("질문", "짧은 답변입니다.")
        c = ApiClient(self.cfg)
        c.next_task()
        t = c.next_task()                  # ANSWER
        body = {"worker_id": "w", "truncated": False, "latency_ms": 1, "scope": "OUT", "care_advice": False,
                "combined_flag": False, "thresholds": None, "model_versions": {"M2": 0, "IDX": 0},
                "sentences": [{"index": 0, "start": 0, "end": 999, "care_advice": False, "risk": None,
                               "evidence": None}]}
        from worker.client import UploadFailed
        with self.assertRaises(UploadFailed):
            c.post_result(t["task_id"], body)


    def test_answer_task_carries_m1_result(self):
        cid = self.store.add_check("가슴이 조여요", "괜찮아요.", rule_hit=True)
        c = ApiClient(self.cfg)
        w = Worker(self.cfg, client=c)
        t1 = c.next_task()
        c.post_result(t1["task_id"], w.handle(t1))
        t2 = c.next_task()
        self.assertEqual(t2["type"], "ANSWER")
        self.assertEqual(set(t2["emergency"]), {"probs", "alert"})
        self.assertTrue(t2["rule_hit"])
        body = w.handle(t2)
        self.assertTrue(body["combined_flag"])
        c.post_result(t2["task_id"], body)
        self.assertEqual(self.statuses(cid), ["DONE", "DONE"])

    def _answer_without_triage(self, answer_m1: bool):
        """TRIAGE가 아직 안 끝난 채로 ANSWER를 가져가게 한다(서버 emergency=null) → 워커가 M1을 다시 돌림"""
        cid = self.store.add_check("아빠가 갑자기 말이 어눌해요", "피곤해서 그래요.")
        cfg = Config(backend_url=self.cfg.backend_url, token="t", worker_id="worker-test", read_timeout=5,
                     max_backoff=1, types="ANSWER", answer_m1=answer_m1)
        c = ApiClient(cfg)
        t = c.next_task()
        self.assertEqual(t["type"], "ANSWER")
        self.assertIsNone(t["emergency"])
        body = Worker(cfg, client=c).handle(t)
        c.post_result(t["task_id"], body)          # 가짜 서버 형식 검사를 통과해야 함
        self.assertEqual(self.store.tasks[t["task_id"]]["status"], "DONE")
        return body

    def test_answer_m1_rerun_not_sent_by_default(self):
        body = self._answer_without_triage(answer_m1=False)
        self.assertNotIn("emergency", body)        # 지금 백엔드는 ANSWER 결과에 이 칸이 있으면 거절
        self.assertEqual(set(body["model_versions"]), {"M2", "IDX"})

    def test_answer_m1_rerun_sent_when_enabled(self):
        body = self._answer_without_triage(answer_m1=True)
        em = body["emergency"]
        self.assertEqual(set(em), {"level", "probs", "alert", "threshold"})
        self.assertEqual(em["alert"], em["probs"]["IMMEDIATE_119"] >= em["threshold"])
        self.assertEqual(set(body["model_versions"]), {"M1", "M2", "IDX"})

    def test_answer_m1_not_sent_when_task_has_it(self):
        # 서버가 M1 결과를 실어 준 ANSWER는 켜 둬도 emergency를 다시 올리지 않는다
        self.store.add_check("가슴이 조여요", "괜찮아요.")
        cfg = Config(backend_url=self.cfg.backend_url, token="t", worker_id="worker-test", read_timeout=5,
                     max_backoff=1, answer_m1=True)
        c = ApiClient(cfg)
        w = Worker(cfg, client=c)
        t1 = c.next_task()
        c.post_result(t1["task_id"], w.handle(t1))
        t2 = c.next_task()
        body = w.handle(t2)
        self.assertNotIn("emergency", body)
        self.assertEqual(set(body["model_versions"]), {"M2", "IDX"})
        c.post_result(t2["task_id"], body)

    def test_server_rejects_old_format(self):
        self.store.add_check("질문", None)
        c = ApiClient(self.cfg)
        t = c.next_task()
        old = {"worker_id": "w", "latency_ms": 1, "model_versions": {"M1": 0},
               "triage": {"level": "GENERAL", "scores": {"IMMEDIATE_119": 0, "URGENT_CARE": 0, "GENERAL": 1},
                          "department": "내과"}}
        from worker.client import UploadFailed
        with self.assertRaises(UploadFailed):
            c.post_result(t["task_id"], old)


class UnreachableTest(unittest.TestCase):
    def test_backoff_and_stop(self):
        cfg = Config(backend_url=f"http://127.0.0.1:{free_port()}", token="t", max_backoff=0.5)
        w = Worker(cfg)
        threading.Timer(1.5, w.stop).start()
        t0 = time.time()
        self.assertEqual(w.run(), 0)      # 서버가 없어도 죽지 않고 다시 시도하다가 멈춤 요청에 멈춘다
        self.assertLess(time.time() - t0, 3)


if __name__ == "__main__":
    unittest.main()
