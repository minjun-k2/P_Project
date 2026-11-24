"""설계서 8.3절 로그 형식: '날짜.시각 [레벨] 코드 : 메시지 key=value …'

- 코드 자리는 정상이면 200, 오류면 8.4절 오류 코드(701~711)
- 질문·답변 원문은 절대 남기지 않는다. 작업 번호·문장 수·처리 시간만 남긴다
- 파일: guardrail-worker.log (info 이상, 날짜별 교체 30일), guardrail-worker-error.log (warn 이상, 90일)
"""
from __future__ import annotations

import logging
import os
import sys
import time
from logging.handlers import TimedRotatingFileHandler

LOGGER_NAME = "guardrail.worker"
_LEVEL = {"DEBUG": "Debug", "INFO": "Info", "WARNING": "Warn", "ERROR": "Error", "CRITICAL": "Error"}


class _Fmt(logging.Formatter):
    def format(self, r: logging.LogRecord) -> str:
        t = time.strftime("%Y.%m.%d.%H:%M:%S", time.localtime(r.created)) + f".{int(r.msecs / 10):02d}"
        code = getattr(r, "code", 200)
        kv = getattr(r, "kv", None) or {}
        tail = " ".join(f"{k}={v}" for k, v in kv.items())
        return f"{t} [{_LEVEL.get(r.levelname, r.levelname)}] {code} : {r.getMessage()}" + (f" {tail}" if tail else "")


def setup(log_dir: str = "", level: str = "INFO") -> logging.Logger:
    log = logging.getLogger(LOGGER_NAME)
    log.handlers.clear()
    log.setLevel(level.upper())
    log.propagate = False
    fmt = _Fmt()
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(fmt)
    log.addHandler(h)
    if log_dir:
        os.makedirs(log_dir, exist_ok=True)
        f = TimedRotatingFileHandler(os.path.join(log_dir, "guardrail-worker.log"), when="midnight",
                                     backupCount=30, encoding="utf-8")
        f.setFormatter(fmt)
        f.setLevel(logging.INFO)
        log.addHandler(f)
        e = TimedRotatingFileHandler(os.path.join(log_dir, "guardrail-worker-error.log"), when="midnight",
                                     backupCount=90, encoding="utf-8")
        e.setFormatter(fmt)
        e.setLevel(logging.WARNING)
        log.addHandler(e)
    return log


def get() -> logging.Logger:
    return logging.getLogger(LOGGER_NAME)


def info(msg: str, code: int = 200, **kv) -> None:
    get().info(msg, extra={"code": code, "kv": kv})


def warn(msg: str, code: int, **kv) -> None:
    get().warning(msg, extra={"code": code, "kv": kv})


def error(msg: str, code: int, **kv) -> None:
    get().error(msg, extra={"code": code, "kv": kv})
