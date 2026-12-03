"""워커 상태 신호 (설계서 〈표 2.2〉 워커 상태 보고: 정상 45초 이내 · 지연 · 끊김 120초 초과).

WORKER_HEARTBEAT초(기본 15)마다 POST /internal/mlops/heartbeat로 보낸다. 서버는 마지막 신호로부터 지난 시간으로
관리자 웹 '워커 상태' 화면에 정상(45초 이내) · 지연 · 끊김(120초 초과)을 보여 준다.
작업을 기다리는 롱 폴링(최대 25초) 사이에 보내므로 실제 간격은 15~30초다(정상 기준 45초 안).
보내는 것: 워커 이름, 호스트 이름, 쓰고 있는 모델 버전, 메모리 최대 사용량(MB), 최근 1분 처리 건수. 질문·답변 원문은 보내지 않는다.
"""
from __future__ import annotations

import collections
import socket
import sys
import time
from typing import Deque, Dict

from . import logs
from .client import AuthError, NotSupported, Unreachable, post_heartbeat


def _mem_mb() -> int:
    try:
        import resource
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss   # 리눅스는 KB, macOS는 바이트
        return int(rss / (1024 * 1024) if sys.platform == "darwin" else rss / 1024)
    except Exception:   # noqa: BLE001 - 윈도 등
        return 0


class Heartbeat:
    def __init__(self, cfg, client):
        self.cfg = cfg
        self.client = client
        self.enabled = cfg.heartbeat > 0
        self.next_at = 0.0
        self.done: Deque[float] = collections.deque()
        self.host = socket.gethostname()[:60] or "unknown"

    def task_done(self) -> None:
        self.done.append(time.monotonic())

    def due(self) -> bool:
        return self.enabled and time.monotonic() >= self.next_at

    def rate(self) -> int:
        cut = time.monotonic() - 60
        while self.done and self.done[0] < cut:
            self.done.popleft()
        return len(self.done)

    def send(self, versions: Dict[str, int]) -> bool:
        self.next_at = time.monotonic() + self.cfg.heartbeat
        body = {"worker_id": self.cfg.worker_id, "host": self.host,
                "versions": {k: int(v) for k, v in versions.items()}, "mem_used_mb": _mem_mb(), "tasks_per_min": self.rate()}
        try:
            post_heartbeat(self.client, body)
            return True
        except NotSupported as e:
            logs.warn(f"서버에 상태 신호 API가 없음(HTTP {e}) - 상태 신호 끔", 702)
            self.enabled = False
        except (Unreachable, AuthError) as e:
            logs.warn("상태 신호 실패 - 다음에 다시", 708, reason=str(e))
        except Exception as e:   # noqa: BLE001 - 시험용 가짜 클라이언트 등
            logs.warn(f"상태 신호 끔: {type(e).__name__}", 702)
            self.enabled = False
        return False
