"""워커 본체: 가져가기 → 판정 → 올리기를 반복한다.

실행: python -m worker            (ai/inference 폴더에서, venv 켠 뒤)
멈추기: Ctrl+C 또는 SIGTERM. 지금 처리 중인 작업은 끝내고 멈춘다.
"""
from __future__ import annotations

import signal
import time
from typing import Dict, Optional

from . import __version__, display, engines, logs
from .client import ApiClient, AuthError, StaleTask, Unreachable, UploadFailed
from .status import Heartbeat
from .versions import VersionWatcher
from .config import Config

# 엔진이 예외를 내면 서버에 실패로 알리는 코드 (8.4절)
FAIL_CODE = {"TRIAGE": "710",   # 모델 오류 → 서버는 응급 단어 규칙만으로 진행
             "ANSWER": "943"}   # 답변 검사 실패 (8.4절에 M2 전용 코드가 없어 M3 처리 실패 코드를 임시로 씀, 11/25 확인)


class Worker:
    def __init__(self, cfg: Config, client: Optional[ApiClient] = None, engine=None,
                 watcher: Optional[VersionWatcher] = None, heartbeat: Optional[Heartbeat] = None):
        self.cfg = cfg
        self.client = client or ApiClient(cfg)
        self.watcher = watcher
        self.heartbeat = heartbeat
        self.engine = engine or engines.load(cfg.engine, watcher.cfg if watcher else cfg)
        self._stop = False
        self.done = 0

    def stop(self, *_):
        if not self._stop:
            logs.info("멈춤 요청 - 처리 중인 작업을 끝내고 멈춥니다")
        self._stop = True

    # ---------------------------------------------------------------- 한 건 처리
    def handle(self, task: Dict) -> Dict:
        """작업 → 올릴 결과 본문. 원문은 로그에 남기지 않는다"""
        tid, ttype = task["task_id"], task["type"]
        t0 = time.perf_counter()
        body: Dict = {"worker_id": self.cfg.worker_id}
        try:
            if ttype == "TRIAGE":
                out = display.triage_result(self.engine, task.get("question") or "")
                body.update(out)
                kv = {"alert": out["emergency"]["alert"]}
            elif ttype == "ANSWER":
                out = display.answer_result(self.engine, task.get("question") or "", task.get("answer") or "",
                                            task.get("emergency"), bool(task.get("rule_hit")),
                                            self.cfg.max_sentences)
                n_all = out.pop("n_sentences")
                rerun = out.pop("m1_rerun")
                if rerun:
                    logs.info("ANSWER 작업에 M1 결과가 없어 다시 돌림", task=tid, alert=rerun["emergency"]["alert"])
                    if self.cfg.answer_m1:   # 다시 돌린 M1 결과도 올림 (TRIAGE가 실패·지연돼도 서버가 119 안내를 살림)
                        out["emergency"] = rerun["emergency"]
                        out["model_versions"] = {**rerun["model_versions"], **out["model_versions"]}
                body.update(out)
                kv = {"scope": out["scope"], "sent": len(out["sentences"]), "combined": out["combined_flag"]}
                if out["truncated"]:
                    logs.warn("문장 수 상한 초과 - 앞 문장만 검사", 706, task=tid, sent=n_all, used=len(out["sentences"]))
            else:
                raise ValueError(f"모르는 작업 종류 {ttype}")
        except Exception as e:   # 엔진 오류는 실패로 알리고 계속 돈다
            code = FAIL_CODE.get(ttype, "943")
            logs.error("판정 실패", int(code), task=tid, type=ttype, err=type(e).__name__)
            return {"worker_id": self.cfg.worker_id, "error_code": code, "message": type(e).__name__}
        if self.watcher is not None:   # 모델 폴더의 version_id(등록 전 0) 대신 서버 운영 버전 번호
            body["model_versions"] = self.watcher.versions(body["model_versions"])
        ms = int((time.perf_counter() - t0) * 1000)
        body["latency_ms"] = ms
        logs.info("판정 완료", task=tid, type=ttype, engine=self.engine.name, ms=ms, **kv)
        return body

    def versions(self) -> Dict[str, int]:
        """지금 쓰는 모델 버전 {M1, M2, IDX} (서버 운영 버전 번호가 있으면 그것)"""
        mv = self.engine.model_versions()
        flat = {**mv.get("triage", {}), **mv.get("answer", {})}
        return self.watcher.versions(flat) if self.watcher is not None else flat

    # ---------------------------------------------------------------- 반복
    def run(self, max_tasks: Optional[int] = None) -> int:
        logs.info("워커 시작", worker=self.cfg.worker_id, engine=self.engine.name, version=__version__,
                  server=self.cfg.backend_url, types=self.cfg.types)
        backoff = min(1.0, self.cfg.max_backoff)
        if self.watcher is not None and self.watcher.enabled and self.watcher.ids:
            self.watcher.report()        # 시작할 때 읽은 운영 버전을 알린다 (교체 기록 RELOADED)
        while not self._stop and (max_tasks is None or self.done < max_tasks):
            if self.watcher is not None and self.watcher.due():
                self.watcher.check(self)  # 작업 사이에만 바꾸므로 처리 중인 작업은 예전 모델로 끝난다
            if self.heartbeat is not None and self.heartbeat.due():
                self.heartbeat.send(self.versions())
            try:
                task = self.client.next_task()
            except Unreachable as e:
                logs.warn("작업 가져가기 연결 끊김 - 다시 시도", 708, wait=f"{backoff:g}s", reason=str(e))
                self._sleep(backoff)
                backoff = min(backoff * 2, self.cfg.max_backoff)
                continue
            except AuthError as e:
                logs.error("워커 인증 실패 - 내부 키 확인", 701, http=str(e))
                self._sleep(self.cfg.max_backoff)
                continue
            backoff = min(1.0, self.cfg.max_backoff)
            if task is None:
                continue
            tid = task.get("task_id")
            logs.info("작업 받음", task=tid, type=task.get("type"), check=task.get("check_id"))
            body = self.handle(task)
            try:
                self.client.post_result(tid, body)
                self.done += 1
                if self.heartbeat is not None:
                    self.heartbeat.task_done()
            except StaleTask:
                logs.warn("이미 끝난 작업 - 결과 버림", 711, task=tid)
            except UploadFailed as e:
                logs.error("결과 업로드 실패 - 임대 만료 후 서버가 다시 대기로 돌림", 709, task=tid, reason=str(e))
            except AuthError as e:
                logs.error("워커 인증 실패 - 내부 키 확인", 701, http=str(e))
        logs.info("워커 멈춤", done=self.done)
        return self.done

    def _sleep(self, sec: float):
        end = time.monotonic() + sec
        while not self._stop and time.monotonic() < end:
            time.sleep(min(0.2, end - time.monotonic()))


def main() -> None:
    cfg = Config.from_env()
    logs.setup(cfg.log_dir, cfg.log_level)
    if not cfg.token:
        logs.warn("WORKER_TOKEN이 비어 있음 - 서버가 401을 돌려줄 수 있음", 701)
    client = ApiClient(cfg)
    watcher = VersionWatcher(cfg, client)
    watcher.bootstrap()                  # 서버에 운영 버전이 있으면 그 폴더로 시작
    try:
        w = Worker(cfg, client=client, watcher=watcher, heartbeat=Heartbeat(cfg, client))
    except Exception as e:
        # 모델을 못 읽으면 작업을 가져가지 않고 멈춘다. 서버는 2초 뒤 응급 단어 규칙만으로 진행(710)하고
        # 답변은 '검사 대기'로 둔다 — 잘못된 엔진으로 '안전'을 내는 것보다 낫다
        code = getattr(e, "code", 704)
        logs.error(f"엔진 시작 실패 - {e}", code, engine=cfg.engine)
        raise SystemExit(1)
    logs.info("엔진 준비", engine=w.engine.name,
              **({"m1": getattr(w.engine, "meta", {}).get("build_key")} if hasattr(w.engine, "meta") else {}))
    signal.signal(signal.SIGINT, w.stop)
    signal.signal(signal.SIGTERM, w.stop)
    w.run()
