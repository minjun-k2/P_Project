"""M3 근거 대조 공통: 경로 · 이름 규칙 · 로그 · 파일 저장 · MLflow · 검색 지표.

M3 스크립트(split_paragraphs.py, baselines.py …)가 같이 쓰는 것만 둔다.
이름 규칙은 설계서 10.3(M3 명칭표준안), 경로는 설계서 〈표 3.12〉·〈표 10.10〉을 따른다.

경로: Cloud Storage(gs://{버킷}/ 아래)와 같은 모양을 로컬 data/ 아래에 둔다. data/ · models/ 는 .gitignore로 커밋되지 않는다.
  data/m3/paragraphs/{데이터 버전}/   근거 문단 (서비스 DB 근거 문서 테이블 원본)
  data/m3/retrieval/{데이터 버전}/    근거 검색 학습 (train.parquet, val.parquet)
  data/m3/pairs/{데이터 버전}/        근거 대조 쌍 (train.parquet, val.parquet)
  data/m3/test/m3_test.parquet        M3 시험 300쌍 (버전 고정, 수정 금지)
  data/index/m3/{모델 버전}/           FAISS 색인 (faiss.index, id_map.json)
  models/m3/{모델 버전}/               모델 패키지
  data/stats/stats_m3_*.json          숫자만 담은 결과
다른 곳에 두려면 환경 변수 P_DATA_DIR · P_STATS_DIR · P_MODEL_DIR 로 바꾼다(ai/collector · M1과 같은 규칙).
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import tempfile
import time
from collections.abc import Callable, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import numpy as np

# ---------------------------------------------------------------- 경로
REPO = Path(__file__).resolve().parents[3]  # ai/training/m3/common.py → 저장소 루트
DATA_DIR = Path(os.environ.get("P_DATA_DIR", REPO / "data"))
STATS_DIR = Path(os.environ.get("P_STATS_DIR", DATA_DIR / "stats"))
MODEL_DIR = Path(os.environ.get("P_MODEL_DIR", REPO / "models" / "m3"))
MEDKNOW_DOCS = DATA_DIR / "interim" / "medknow_docs.parquet"  # ai/collector/build_tables.py medknow 결과
M3_DATA = DATA_DIR / "m3"
INDEX_DIR = DATA_DIR / "index" / "m3"
DATA_VERSION = "v1.0"


def data_path(kind: str, version: str = DATA_VERSION) -> Path:
    """data/m3/{종류}/{데이터 버전}/  (설계서 〈표 10.10〉, 버전은 'v주.부')"""
    if not (version.startswith("v") and version[1:].replace(".", "", 1).isdigit()):
        raise ValueError(f"데이터 버전은 'v주.부' 형식이어야 합니다: {version}")
    return M3_DATA / kind / version


# ---------------------------------------------------------------- 라벨 · 길이 · 목표 (설계서 3.3, 4.3, 10.3)
VERDICTS = ("맞음", "다름", "근거 없음")  # 학습 데이터·모델 출력은 0·1·2, API·DB·화면은 한글 이름(〈표 10.9〉)
LABEL_SUPPORTED, LABEL_CONTRADICTED, LABEL_NO_EVIDENCE = 0, 1, 2
MAX_CLAIM_TOKENS = 128
MAX_EVIDENCE_TOKENS = 384
TOP_K = 5
TARGETS = {"recall_at_5": 0.85, "verdict_accuracy": 0.80}  # 확장 1 (필수: BM25 · KLUE-NLI 그대로보다 높게)


# ---------------------------------------------------------------- 식별자 (설계서 10.3 〈표 10.8〉)
def _fmt(prefix: str, n: int, width: int) -> str:
    if not 0 <= n < 10 ** width:
        raise ValueError(f"{prefix}- 번호는 {width}자리 안이어야 합니다: {n}")
    return f"{prefix}-{n:0{width}d}"


def evidence_id(n: int) -> str:
    """근거 문단 번호 "E-" + 7자리"""
    return _fmt("E", n, 7)


def doc_id(n: int) -> str:
    """원문서 번호 "D-" + 5자리"""
    return _fmt("D", n, 5)


def query_id(n: int) -> str:
    """검색 묶음 번호 "Q-" + 6자리"""
    return _fmt("Q", n, 6)


def pair_id(n: int) -> str:
    """문장 쌍 번호 "P-" + 6자리"""
    return _fmt("P", n, 6)


def sentence_id(n: int) -> str:
    """원문 문장 번호 "S-" + 6자리"""
    return _fmt("S", n, 6)


# ---------------------------------------------------------------- 재현성
def set_seed(seed: int) -> None:
    """random · numpy · (설치돼 있으면) torch 난수 시드를 함께 고정한다 (설계서 4.3: 시드 42 고정)."""
    import random

    random.seed(seed)
    np.random.seed(seed)
    try:
        import torch
    except ImportError:
        return
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


# ---------------------------------------------------------------- 로그
def get_logger(name: str) -> logging.Logger:
    """시간이 찍히는 로거. 로그에는 AI Hub 원문을 넣지 않고 번호와 숫자만 남긴다."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        h = logging.StreamHandler()
        h.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S"))
        logger.addHandler(h)
        logger.setLevel(os.environ.get("P_LOG_LEVEL", "INFO"))
        logger.propagate = False
    return logger


# ---------------------------------------------------------------- 파일 저장
def atomic_write(path: Path, write: Callable[[Path], None]) -> Path:
    """임시 파일에 쓰고 끝났을 때만 이름을 바꾼다. 중간에 멈춰도 깨진 파일이 남지 않는다(build_tables.py와 같은 원칙)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    os.close(fd)
    try:
        write(Path(tmp))
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return path


def write_json(path: Path, data: dict[str, Any]) -> Path:
    return atomic_write(path, lambda p: p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"))


def write_parquet(df, path: Path) -> Path:
    """원문이 들어간 표는 data/ 아래에만 저장한다."""
    return atomic_write(path, lambda p: df.to_parquet(p, index=False))


# ---------------------------------------------------------------- MLflow (설계서 4.3 '7.')
EXPERIMENTS = {"retriever": "m3-retriever", "nli": "m3-nli", "compare": "m3-compare"}
STAGES = ("탐색", "최종", "재학습")


def git_commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO, capture_output=True, text=True,
                              check=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def run_name(step: str, seq: int = 1) -> str:
    """실행 이름 "단계-월일-순번" (예: bm25-1124-01)"""
    return f"{step}-{time.strftime('%m%d')}-{seq:02d}"


MLRUNS_DIR = REPO / "mlruns"  # .gitignore로 커밋 제외


def tracking_uri() -> str:
    """기록 저장소. 환경 변수 MLFLOW_TRACKING_URI가 있으면 그 주소(팀 Cloud Storage·서버가 정해지면),
    없으면 저장소의 mlruns/mlflow.db (sqlite). MLflow 3.x는 폴더(file) 방식을 기본으로 막아서 sqlite를 쓴다."""
    env = os.environ.get("MLFLOW_TRACKING_URI")
    if env:
        return env
    MLRUNS_DIR.mkdir(parents=True, exist_ok=True)
    return "sqlite:///" + (MLRUNS_DIR / "mlflow.db").resolve().as_posix()


@contextmanager
def mlflow_run(target: str, name: str, params: dict[str, Any], stage: str = "탐색",
               owner: str = "LimKyungSup") -> Iterator[Any]:
    """MLflow 실행을 연다 (설계서 4.3 '7.'). 실험 m3-*, 태그 model=M3·stage·owner, 파라미터에 커밋 해시를 함께 남긴다.
    결과물(artifact)은 mlruns/artifacts/ 에 둔다. MLflow가 없거나 설정에 실패하면 경고만 남기고 None을 돌려준다
    (학습은 계속되고 결과는 data/stats/ json에 남는다). 학습 중 생긴 오류는 그대로 올려 보낸다."""
    if stage not in STAGES:
        raise ValueError(f"stage는 {STAGES} 중 하나여야 합니다")
    log = get_logger("m3.tracking")
    try:
        import mlflow

        mlflow.set_tracking_uri(tracking_uri())
        exp_name = EXPERIMENTS[target]
        if mlflow.get_experiment_by_name(exp_name) is None:
            mlflow.create_experiment(exp_name, artifact_location=(MLRUNS_DIR / "artifacts" / exp_name).resolve().as_uri())
        mlflow.set_experiment(exp_name)
        run = mlflow.start_run(run_name=name)
        mlflow.set_tags({"model": "M3", "stage": stage, "owner": owner})
        mlflow.log_params({**{k: str(v) for k, v in params.items()}, "git_commit": git_commit()})
    except ImportError:
        yield None
        return
    except Exception as e:  # noqa: BLE001 - 기록 실패가 학습을 막지 않게 한다
        log.warning("MLflow 기록을 건너뜁니다 (%s: %s). 결과는 data/stats/ json에 남습니다.", type(e).__name__, e)
        try:
            mlflow.end_run()
        except Exception:  # noqa: BLE001
            pass
        yield None
        return
    try:
        yield run
    except BaseException:
        mlflow.end_run(status="FAILED")
        raise
    else:
        mlflow.end_run()


# ---------------------------------------------------------------- 검색 지표 (지표 이름: 설계서 10.3)
def gold_ranks_from_scores(scores: np.ndarray, gold: Sequence[Sequence[int]]) -> np.ndarray:
    """질문 × 문단 점수와 질문별 정답 문단 위치(1개 이상)로 가장 앞선 정답의 순위(1부터)를 구한다.
    정답 점수가 0 이하이면(겹치는 근거가 전혀 없음) 못 찾은 것으로 보고 inf. 동점은 정답에 유리하게 센다."""
    ranks = np.empty(len(gold), dtype=float)
    for i, g in enumerate(gold):
        best = scores[i, list(g)].max()
        ranks[i] = (scores[i] > best).sum() + 1.0 if best > 0 else np.inf
    return ranks


def retrieval_metrics(ranks, ks: Sequence[int] = (1, 5, 20), mrr_at: int = 10) -> dict[str, float]:
    """recall_at_k · mrr_at_10 · n"""
    r = np.asarray(ranks, dtype=float)
    out = {f"recall_at_{k}": round(float((r <= k).mean()), 4) if r.size else 0.0 for k in ks}
    out[f"mrr_at_{mrr_at}"] = round(float(np.where(r <= mrr_at, 1.0 / r, 0.0).mean()), 4) if r.size else 0.0
    out["n"] = int(r.size)
    return out
