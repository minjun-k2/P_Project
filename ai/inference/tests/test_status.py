"""상태 신호(worker/status.py) 시험: 보내는 내용, 1분 처리 건수, 서버에 API가 없으면 끄기"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from worker import status  # noqa: E402
from worker.client import NotSupported, Unreachable  # noqa: E402
from worker.config import Config  # noqa: E402


def test_heartbeat_body_and_rate(monkeypatch):
    sent = []
    monkeypatch.setattr(status, "post_heartbeat", lambda client, body: sent.append(body))
    hb = status.Heartbeat(Config(worker_id="worker-01", heartbeat=15), client=None)
    assert hb.due()
    hb.task_done(); hb.task_done()
    hb.done.appendleft(time.monotonic() - 120)          # 1분 넘은 건 세지 않음
    assert hb.send({"M1": 3, "M2": 0, "IDX": 4}) is True
    b = sent[0]
    assert b["worker_id"] == "worker-01" and b["versions"] == {"M1": 3, "M2": 0, "IDX": 4}
    assert b["tasks_per_min"] == 2 and b["mem_used_mb"] >= 0 and b["host"]
    assert set(b) == {"worker_id", "host", "versions", "mem_used_mb", "tasks_per_min"}   # 원문은 보내지 않음
    assert not hb.due()                                   # 다음은 15초 뒤


def test_heartbeat_off_when_server_has_no_api(monkeypatch):
    def nope(client, body):
        raise NotSupported("404")
    monkeypatch.setattr(status, "post_heartbeat", nope)
    hb = status.Heartbeat(Config(heartbeat=15), client=None)
    assert hb.send({}) is False and hb.enabled is False


def test_heartbeat_retries_after_network_error(monkeypatch):
    def down(client, body):
        raise Unreachable("ConnectionError")
    monkeypatch.setattr(status, "post_heartbeat", down)
    hb = status.Heartbeat(Config(heartbeat=15), client=None)
    assert hb.send({}) is False and hb.enabled is True    # 끄지 않고 다음에 다시


def test_heartbeat_disabled_by_config():
    assert status.Heartbeat(Config(heartbeat=0), client=None).due() is False
