"""환경 변수 설정. 값은 저장소 루트의 .env에 둔다(.env.example 참고, 키는 커밋하지 않음)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # python-dotenv가 없어도 환경 변수로는 돈다
    load_dotenv = None

REPO_ROOT = Path(__file__).resolve().parents[3]


@dataclass
class Config:
    backend_url: str = "http://localhost:8080"
    token: str = ""                                   # X-Internal-Key 헤더에 넣는 워커용 내부 키
    worker_id: str = "worker-local"                   # 운영 VM은 .env에서 worker-01 등으로
    types: str = "TRIAGE,ANSWER"
    engine: str = "fake"                              # v0.3 fake → v0.5 baseline → v0.8 onnx
    connect_timeout: float = 5.0
    read_timeout: float = 30.0                        # 서버 롱 폴링 25초 + 여유 5초
    max_backoff: float = 30.0                         # 연결 실패 시 다시 시도 간격 상한 (708)
    upload_retries: int = 3                           # 결과 업로드 재시도 (709)
    max_sentences: int = 20                           # 답변 검사 문장 수 상한 (706)
    log_dir: str = ""                                 # 비우면 파일 로그 없이 화면에만
    log_level: str = "INFO"
    m1_dir: str = ""                                  # baseline: M1 기준선 폴더 (meta.json·*.joblib)
    m2_keywords: str = ""                             # baseline: M2 금지어 목록 JSON (비우면 모든 문장 안전)
    index_dir: str = ""                               # baseline·onnx: BM25 근거 색인 폴더 (비우면 근거 없이)
    ort_threads: int = 0                              # onnx: onnxruntime CPU 스레드 (0 = 알아서, VM은 2)
    m1_alert_threshold: float = 0.0                   # 화면 119 안내 기준값 (0 = meta.json의 평가 기준값, 서비스는 0.40)
    m1_version_id: int = 0                            # MODEL_VERSION.VERSION_ID 덮어쓰기 (0 = 모델 폴더 값)
    m2_version_id: int = 0
    idx_version_id: int = 0

    @classmethod
    def from_env(cls, env_file: str | None = None) -> "Config":
        if load_dotenv is not None:
            load_dotenv(env_file or REPO_ROOT / ".env", override=False)
        c = cls()

        def e(key, default):
            # .env에서 'KEY=   # 설명'처럼 쓰면 python-dotenv가 주석을 값으로 읽는다 → 빈 값으로 본다
            v = os.environ.get(key)
            if v is None or v.strip().startswith("#"):
                return default
            return v.strip()
        c.backend_url = e("BACKEND_URL", c.backend_url).rstrip("/")
        c.token = e("WORKER_TOKEN", c.token)
        c.worker_id = e("WORKER_ID", c.worker_id)
        c.types = e("WORKER_TYPES", c.types)
        c.engine = e("WORKER_ENGINE", c.engine)
        c.read_timeout = float(e("WORKER_READ_TIMEOUT", c.read_timeout))
        c.max_backoff = float(e("WORKER_MAX_BACKOFF", c.max_backoff))
        c.log_dir = e("WORKER_LOG_DIR", c.log_dir)
        c.log_level = e("WORKER_LOG_LEVEL", c.log_level)
        c.m1_dir = e("WORKER_M1_DIR", c.m1_dir)
        c.m2_keywords = e("WORKER_M2_KEYWORDS", c.m2_keywords)
        c.index_dir = e("WORKER_INDEX_DIR", c.index_dir)
        c.ort_threads = int(e("WORKER_ORT_THREADS", c.ort_threads))
        c.m1_alert_threshold = float(e("WORKER_M1_ALERT_THRESHOLD", c.m1_alert_threshold))
        c.m1_version_id = int(e("WORKER_M1_VERSION_ID", c.m1_version_id))
        c.m2_version_id = int(e("WORKER_M2_VERSION_ID", c.m2_version_id))
        c.idx_version_id = int(e("WORKER_IDX_VERSION_ID", c.idx_version_id))
        return c
