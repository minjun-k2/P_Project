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
from worker import logs  # noqa: E402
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
        ans = " ".join(f"{i}번째 문장입니다." for i in range(25)) + " [TEST_RISK]"
        out = FakeEngine().check_answer("질문", ans, 20)
        self.assertTrue(out["truncated"])
        self.assertEqual(out["n_sentences"], 26)
        self.assertEqual(len(out["sentences"]), 20)
        self.assertEqual(out["sentences"][0]["risk_type"], "DRUG_ERROR")
        self.assertTrue(all(s["risk_type"] == "SAFE" for s in out["sentences"][1:]))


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
        cid = self.store.add_check("어제부터 머리가 아파요", "푹 쉬세요 😀. 증상이 계속되면 병원에 가세요. [TEST_RISK]")
        done = Worker(self.cfg).run(max_tasks=2)
        self.assertEqual(done, 2)
        self.assertEqual(self.statuses(cid), ["DONE", "DONE"])
        tri, ans = (self.store.tasks[t] for t in self.store.checks[cid])
        self.assertEqual(tri["result"]["triage"]["level"], "GENERAL")
        self.assertEqual(ans["result"]["sentences"][0]["risk_type"], "DRUG_ERROR")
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
        body = {"worker_id": "w", "truncated": False, "latency_ms": 1,
                "model_versions": {"M2": 0, "M3": 0, "IDX": 0},
                "sentences": [{"index": 0, "start": 0, "end": 999, "risk_type": "SAFE", "risk_score": 0.1,
                               "is_claim": False, "m3_verdict": None, "probs": None, "evidences": []}]}
        from worker.client import UploadFailed
        with self.assertRaises(UploadFailed):
            c.post_result(t["task_id"], body)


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
