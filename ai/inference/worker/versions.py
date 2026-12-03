"""운영 버전 확인·모델 재로드 (설계서 〈표 2.2〉 (14): 해시 확인, 실패하면 이전 모델 유지).

관리자가 관리자 웹에서 '운영으로 교체'·'되돌리기'를 누르면 서버의 운영 버전(MODEL_VERSION.STATUS=ACTIVE)이 바뀐다.
워커는 WORKER_VERSION_CHECK초(기본 15)마다 GET /internal/mlops/active-versions로 확인하고,
바뀐 모델이 있으면
  1. artifact_path를 WORKER_DATA_DIR(기본 저장소 data/) 아래에서 찾는다 (없으면 702)
  2. 폴더면 meta.json, 파일이면 그 파일의 SHA-256을 artifact_sha256과 비교한다 (다르면 703)
  3. 새 엔진을 옆에서 만들어 본다(meta.json 안 파일 해시·시험 추론 포함, 실패하면 704). 되면 바꿔 끼우고, 안 되면 예전 엔진을 계속 쓴다
  4. POST /internal/mlops/reloads로 결과를 알린다 → 서버가 교체 기록을 RELOADED / FAILED로 (실패면 운영 표시를 되돌림)
결과의 model_versions에는 서버가 준 version_id를 넣는다(모델 폴더 meta.json의 version_id는 DB 등록 전이라 0).

모델 파일을 워커 VM에 가져다 두는 일은 이 코드가 하지 않는다(gh release download · gsutil rsync로 data/ 아래에 둠).
폴더가 아직 없으면 702로 실패를 알리고, 서버가 운영 표시를 되돌린다. 파일을 둔 뒤 다시 교체하면 된다.
"""
from __future__ import annotations

import dataclasses
import hashlib
import os
import time
from typing import Dict, List, Optional

from . import engines, logs
from .client import AuthError, NotSupported, Unreachable, active_versions, post_reload
from .engines.base import ModelLoadError

MODELS = ("M1", "M2", "IDX")


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


class VersionWatcher:
    def __init__(self, cfg, client):
        self.cfg = cfg                      # 지금 엔진을 만든 설정 (폴더가 바뀌면 같이 바뀜)
        self.client = client
        self.ids: Dict[str, int] = {}       # 지금 쓰는 서버 version_id
        self.failed: set = set()            # (모델, version_id): 한 번 실패한 버전은 다시 읽지 않음
        self.enabled = cfg.version_check > 0 and cfg.engine != "fake"
        self.next_at = 0.0

    # ------------------------------------------------------------ 폴더 찾기·해시
    def resolve(self, v: Dict) -> str:
        rel = str(v.get("artifact_path") or "")
        if not rel or rel.startswith("/") or ".." in rel.split("/"):
            raise ModelLoadError(704, f"artifact_path 형식 오류: {rel}")
        path = os.path.join(self.cfg.data_dir, rel)
        target = os.path.join(path, "meta.json") if os.path.isdir(path) else path
        if not os.path.isfile(target):
            raise ModelLoadError(702, f"운영 버전 파일 없음: {rel} (WORKER_DATA_DIR 아래에 받아 둘 것)")
        if _sha256(target) != v.get("artifact_sha256"):
            raise ModelLoadError(703, f"운영 버전 해시 불일치: {rel}")
        return path

    @staticmethod
    def fields(model: str, path: str) -> Dict[str, str]:
        if model == "M1":
            return {"m1_dir": path}
        if model == "IDX":
            return {"index_dir": path}
        return {"m2_dir": path, "m2_keywords": ""} if os.path.isdir(path) else {"m2_dir": "", "m2_keywords": path}

    def _same(self, cfg, new: Dict[str, str]) -> bool:
        real = lambda p: os.path.realpath(p) if p else ""   # noqa: E731
        return all(real(getattr(cfg, k)) == real(v) for k, v in new.items())

    # ------------------------------------------------------------ 시작할 때
    def bootstrap(self) -> None:
        """엔진을 만들기 전에 한 번: 운영 버전이 있으면 그 폴더로 설정을 바꾼다. 서버가 안 되면 .env 폴더 그대로"""
        if not self.enabled:
            return
        act = self._fetch()
        if not act:
            return
        changes = {}
        for m in MODELS:
            v = act.get(m)
            if not v:
                continue
            try:
                path = self.resolve(v)
            except ModelLoadError as e:
                logs.error(f"운영 버전을 못 씀 - .env 폴더로 시작: {e}", e.code, model=m)
                continue
            changes.update(self.fields(m, path))
            self.ids[m] = int(v["version_id"])
        if changes:
            self.cfg = dataclasses.replace(self.cfg, **changes)
            logs.info("운영 버전으로 시작", **{m: self.ids[m] for m in self.ids})

    # ------------------------------------------------------------ 돌면서
    def due(self) -> bool:
        return self.enabled and time.monotonic() >= self.next_at

    def check(self, worker) -> bool:
        """바뀐 운영 버전을 읽어 worker.engine을 바꾼다. 바꾼 게 있으면 True"""
        self.next_at = time.monotonic() + self.cfg.version_check
        act = self._fetch()
        if act is None:
            return False
        changed, failed = False, []
        for m in MODELS:
            v = act.get(m)
            if not v:
                continue
            vid = int(v["version_id"])
            if self.ids.get(m) == vid or (m, vid) in self.failed:
                continue
            try:
                new = self.fields(m, self.resolve(v))
                if self._same(self.cfg, new):
                    logs.info("운영 버전 반영 (같은 폴더, 다시 읽지 않음)", model=m, version=v.get("version_no"))
                else:
                    t0 = time.perf_counter()
                    cfg = dataclasses.replace(self.cfg, **new)
                    engine = engines.load(cfg.engine, cfg)       # 실패하면 여기서 예외 → 예전 엔진 그대로
                    worker.engine, self.cfg = engine, cfg
                    logs.info("모델 재로드", model=m, version=v.get("version_no"),
                              ms=int((time.perf_counter() - t0) * 1000))
                self.ids[m] = vid
                changed = True
            except Exception as e:   # noqa: BLE001 - 어떤 실패든 예전 모델을 계속 쓴다
                code = getattr(e, "code", 704)
                self.failed.add((m, vid))
                failed.append({"model": m, "version_id": vid, "error_code": str(code)})
                logs.error(f"재로드 실패 - 이전 모델 유지: {e}", int(code), model=m, version=v.get("version_no"))
        if changed or failed:
            self.report(failed)
        return changed

    def report(self, failed: Optional[List[Dict]] = None) -> None:
        body = {"worker_id": self.cfg.worker_id, "loaded": dict(self.ids), "failed": failed or []}
        try:
            post_reload(self.client, body)
        except (Unreachable, AuthError) as e:
            logs.warn("재로드 결과 보고 실패", 708, reason=str(e))

    def versions(self, reported: Dict[str, int]) -> Dict[str, int]:
        """결과 본문의 model_versions를 서버 version_id로 (서버가 준 것이 없으면 엔진 값 그대로)"""
        return {k: self.ids.get(k, v) for k, v in reported.items()}

    def _fetch(self) -> Optional[Dict]:
        try:
            return active_versions(self.client)
        except NotSupported as e:
            logs.warn(f"서버에 운영 버전 API가 없음(HTTP {e}) - .env 폴더만 씀", 702)
            self.enabled = False
        except (Unreachable, AuthError) as e:
            logs.warn("운영 버전 확인 실패 - 다음에 다시", 708, reason=str(e))
        except Exception as e:   # noqa: BLE001 - 시험용 가짜 클라이언트 등
            logs.warn(f"운영 버전 확인 끔: {type(e).__name__}", 702)
            self.enabled = False
        return None
