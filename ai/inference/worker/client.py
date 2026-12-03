"""API 서버 내부 API 호출 (설계서 7.3.7 31)·32), 내부 API 협의 초안 4절)."""
from __future__ import annotations

import time
from typing import Dict, Optional

import requests

from . import logs


class AuthError(Exception):
    """401·403: 내부 키 오류 (701)"""


class Unreachable(Exception):
    """연결 실패·서버 오류 (708). 잠시 뒤 다시 시도"""


class StaleTask(Exception):
    """409 + 711: 이미 끝난 작업. 결과를 버린다"""


class UploadFailed(Exception):
    """재시도해도 올리지 못함 (709). 임대 만료 규칙이 작업을 다시 대기로 돌린다"""


class ApiClient:
    def __init__(self, cfg):
        self.cfg = cfg
        self.s = requests.Session()
        self.s.headers.update({"X-Internal-Key": cfg.token, "Accept": "application/json"})

    def _url(self, path: str) -> str:
        return self.cfg.backend_url + path

    def next_task(self) -> Optional[Dict]:
        """작업 1건. 서버가 최대 25초 붙잡고, 없으면 204 → None"""
        try:
            r = self.s.get(self._url("/internal/check-tasks/next"),
                           params={"worker_id": self.cfg.worker_id, "types": self.cfg.types},
                           timeout=(self.cfg.connect_timeout, self.cfg.read_timeout))
        except requests.RequestException as e:
            raise Unreachable(type(e).__name__) from e
        if r.status_code == 204:
            return None
        if r.status_code in (401, 403):
            raise AuthError(str(r.status_code))
        if r.status_code != 200:
            raise Unreachable(f"HTTP {r.status_code}")
        return r.json()

    def post_result(self, task_id, body: Dict) -> None:
        url = self._url(f"/internal/check-tasks/{task_id}/results")
        last = ""
        for attempt in range(1, self.cfg.upload_retries + 1):
            try:
                r = self.s.post(url, json=body, timeout=(self.cfg.connect_timeout, 10))
            except requests.RequestException as e:
                last = type(e).__name__
            else:
                if r.status_code == 200:
                    return
                if r.status_code == 409:
                    code = _result_code(r)
                    if code == 711:
                        raise StaleTask(str(task_id))
                    raise UploadFailed(f"HTTP 409 result_code={code}")   # 형식 오류 등: 재시도해도 같음
                if r.status_code in (401, 403):
                    raise AuthError(str(r.status_code))
                if 400 <= r.status_code < 500:
                    raise UploadFailed(f"HTTP {r.status_code}")
                last = f"HTTP {r.status_code}"
            if attempt < self.cfg.upload_retries:
                logs.warn("결과 업로드 재시도", 709, task=task_id, retry=attempt, reason=last)
                time.sleep(min(2 ** (attempt - 1), 4))
        raise UploadFailed(last)


class NotSupported(Exception):
    """서버에 MLOps 내부 API가 없음(404·403). 운영 버전 확인을 끄고 .env 폴더만 쓴다"""


def active_versions(client: "ApiClient") -> Dict:
    """운영 버전 {M1|M2|IDX: {version_id, version_no, artifact_path, artifact_sha256, deployment_id} | None}"""
    try:
        r = client.s.get(client._url("/internal/mlops/active-versions"), timeout=(client.cfg.connect_timeout, 10))
    except requests.RequestException as e:
        raise Unreachable(type(e).__name__) from e
    if r.status_code == 401:
        raise AuthError("401")
    if r.status_code in (403, 404):
        raise NotSupported(str(r.status_code))
    if r.status_code != 200:
        raise Unreachable(f"HTTP {r.status_code}")
    return r.json().get("versions") or {}


def post_heartbeat(client: "ApiClient", body: Dict) -> None:
    """상태 신호 {worker_id, host, versions, mem_used_mb, tasks_per_min}. 서버에 API가 없으면 NotSupported"""
    try:
        r = client.s.post(client._url("/internal/mlops/heartbeat"), json=body, timeout=(client.cfg.connect_timeout, 10))
    except requests.RequestException as e:
        raise Unreachable(type(e).__name__) from e
    if r.status_code == 401:
        raise AuthError("401")
    if r.status_code in (403, 404):
        raise NotSupported(str(r.status_code))
    if r.status_code != 200:
        raise Unreachable(f"HTTP {r.status_code}")


def post_reload(client: "ApiClient", body: Dict) -> None:
    """재로드 결과 {worker_id, loaded: {M1: id…}, failed: [{model, version_id, error_code}]}"""
    try:
        r = client.s.post(client._url("/internal/mlops/reloads"), json=body, timeout=(client.cfg.connect_timeout, 10))
    except requests.RequestException as e:
        raise Unreachable(type(e).__name__) from e
    if r.status_code == 401:
        raise AuthError("401")
    if r.status_code != 200:
        raise Unreachable(f"HTTP {r.status_code}")


def _result_code(r) -> Optional[int]:
    try:
        return int(r.json().get("result_code"))
    except Exception:
        return None
