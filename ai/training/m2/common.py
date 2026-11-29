"""M2 근거 폴더(임경섭) 공통: 경로 · 이름 규칙 · 로그 · 파일 저장 · MLflow · 검색 지표.

멘토링 반영 변경 안내(2026-11-26)로 M3(근거 대조)를 M2 안으로 합쳤고(폴더도 ai/training/m3 → m2), 이 파일은 M2 폴더 중 근거 쪽 스크립트의 공통 부분이다:
심뇌혈관 근거 문서 · BM25 근거 검색 · M2 근거 입력과 근거 일치 보조 라벨 · GPT / GPT + RAG 비교.
이름 규칙은 설계서 10.3, 경로는 설계서 〈표 3.12〉·〈표 10.10〉 모양을 따른다.

경로: Cloud Storage(gs://{버킷}/ 아래)와 같은 모양을 로컬 data/ 아래에 둔다. data/ 는 .gitignore로 커밋되지 않는다.
  data/m2/paragraphs/{데이터 버전}/   의학지식 근거 문단 (split_paragraphs.py)
  data/m2/sentences/{데이터 버전}/    의료진 답변 주장 문장 (select_claims.py, S- 번호)
  data/m2/evidence/{데이터 버전}/     심뇌혈관 근거 문서 (build_evidence.py, E- 번호)
  data/m2/dev_eval/{데이터 버전}/     BM25 설정 고르기용 개발 평가셋 (baselines.py)
  data/index/m2/evidence-{버전}/      BM25 근거 색인 (search_evidence.py, 근거 원문 · 파일 해시 포함)
  data/processed/m2_evidence/         M2 근거 입력 · 보조 라벨 (m2_evidence.py)
  data/compare/{실행일}/               GPT 비교 결과 (compare_gpt.py)
  data/stats/stats_m2_*.json          숫자만 담은 결과
다른 곳에 두려면 환경 변수 P_DATA_DIR · P_STATS_DIR 로 바꾼다(ai/collector · M1과 같은 규칙).
동작 확인(--smoke · --limit) 결과는 '{버전}-smoke' 폴더(예: data/m2/sentences/v1.0-smoke/)에 따로 둔다. 실제 결과를 덮어쓰지 않게.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import numpy as np

# ---------------------------------------------------------------- 경로
REPO = Path(__file__).resolve().parents[3]  # ai/training/m2/common.py → 저장소 루트
DATA_DIR = Path(os.environ.get("P_DATA_DIR", REPO / "data"))
STATS_DIR = Path(os.environ.get("P_STATS_DIR", DATA_DIR / "stats"))
MEDKNOW_DOCS = DATA_DIR / "interim" / "medknow_docs.parquet"  # ai/collector/build_tables.py medknow 결과
M2_DATA = DATA_DIR / "m2"
INDEX_DIR = DATA_DIR / "index" / "m2"
DATA_VERSION = "v1.0"
SMOKE_SUFFIX = "-smoke"


def data_path(kind: str, version: str = DATA_VERSION) -> Path:
    """data/m2/{종류}/{데이터 버전}/  (설계서 〈표 10.10〉, 버전은 'v주.부'. 동작 확인은 'v주.부-smoke')"""
    base = version.removesuffix(SMOKE_SUFFIX)
    if not (base.startswith("v") and base[1:].replace(".", "", 1).isdigit()):
        raise ValueError(f"데이터 버전은 'v주.부' 형식이어야 합니다: {version}")
    return M2_DATA / kind / version


def output_version(version: str, smoke: bool) -> str:
    """결과를 저장할 버전 폴더 이름. 동작 확인이면 '-smoke'를 붙여 실제 결과와 따로 둔다."""
    return version + SMOKE_SUFFIX if smoke else version


def input_file(kind: str, filename: str, version: str = DATA_VERSION, smoke: bool = False) -> Path:
    """입력 파일 위치. 실제 결과를 먼저 쓰고, 동작 확인인데 실제 결과가 없으면 동작 확인 결과를 쓴다(읽기만 함)."""
    real = data_path(kind, version) / filename
    if real.exists() or not smoke:
        return real
    return data_path(kind, output_version(version, True)) / filename


# ---------------------------------------------------------------- 라벨 · 길이 (변경 안내, 설계서 3.3 · 10.3)
VERDICTS = ("맞음", "다름", "근거 없음")  # M2 근거 일치 보조 출력. 학습 데이터는 0·1·2, API는 SUPPORT·CONTRADICT·NOT_FOUND
LABEL_SUPPORTED, LABEL_CONTRADICTED, LABEL_NO_EVIDENCE = 0, 1, 2
MAX_CLAIM_TOKENS = 128       # 답변 문장 (M2 입력에서 문장 자리)
MAX_PARAGRAPH_TOKENS = 384   # 의학지식 근거 문단 v1.0 (split_paragraphs.py)
MAX_EVIDENCE_TOKENS = 100    # 근거 하나 (변경 안내: KLUE-RoBERTa 512토큰 안에 근거 3개)
TOP_K = 3                    # 문장마다 근거 1~3개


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


def sentence_id(n: int) -> str:
    """원문 문장 번호 "S-" + 6자리"""
    return _fmt("S", n, 6)


# ---------------------------------------------------------------- 진행 표시
def progress(iterable=None, total: int | None = None, desc: str = "", unit: str = "개", **kwargs):
    """진행 막대(%, 처리 개수, 속도, 남은 시간). 이 폴더의 모든 스크립트가 같은 모양으로 쓴다.
    tqdm이 없으면 그대로 돌려준다(진행 표시만 빠지고 동작은 같다)."""
    try:
        from tqdm.auto import tqdm
    except ImportError:
        return iterable if iterable is not None else _NoBar()
    return tqdm(iterable, total=total, desc=desc, unit=unit, mininterval=1.0, dynamic_ncols=True,
                file=sys.stderr, **kwargs)


class _NoBar:
    """tqdm이 없을 때 쓰는 빈 막대 (update · set_postfix · close 호출을 무시)."""

    def update(self, *_, **__):
        pass

    def set_postfix(self, *_, **__):
        pass

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


# ---------------------------------------------------------------- 형태소 분석기 (Kiwi)
def make_kiwi(workers: int = 0):
    """Kiwi 형태소 분석기. workers: 0 = 모든 코어, 1 = 단일 스레드, n = n개 스레드.
    kiwipiepy 0.21부터 num_workers=0의 뜻이 '단일 스레드'로 바뀌어서, 0은 -1(모든 코어)로 바꿔 넘긴다."""
    from kiwipiepy import Kiwi

    return Kiwi(num_workers=-1 if workers <= 0 else workers)


def kiwi_batch(method: Callable, texts: list[str], workers: int) -> Iterator:
    """Kiwi 메서드(tokenize · split_into_sents)를 여러 문장에 순서대로 적용한다.
    여러 스레드면 목록을 한 번에 넘기고(빠름), 단일 스레드면 일괄 처리가 안 되므로 한 문장씩 넘긴다."""
    return method(texts) if workers != 1 else (method(t) for t in texts)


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
EXPERIMENTS = {"retriever": "m2-retriever", "compare": "m2-compare"}   # BM25 근거 검색 기준선 · GPT 비교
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
    """MLflow 실행을 연다 (설계서 4.3 '7.'). 실험 m2-*, 태그 model=M2·stage·owner, 파라미터에 커밋 해시를 함께 남긴다.
    결과물(artifact)은 mlruns/artifacts/ 에 둔다. MLflow가 없거나 설정에 실패하면 경고만 남기고 None을 돌려준다
    (학습은 계속되고 결과는 data/stats/ json에 남는다). 학습 중 생긴 오류는 그대로 올려 보낸다."""
    if stage not in STAGES:
        raise ValueError(f"stage는 {STAGES} 중 하나여야 합니다")
    log = get_logger("m2.tracking")
    try:
        import mlflow

        mlflow.set_tracking_uri(tracking_uri())
        exp_name = EXPERIMENTS[target]
        if mlflow.get_experiment_by_name(exp_name) is None:
            mlflow.create_experiment(exp_name, artifact_location=(MLRUNS_DIR / "artifacts" / exp_name).resolve().as_uri())
        mlflow.set_experiment(exp_name)
        run = mlflow.start_run(run_name=name)
        mlflow.set_tags({"model": "M2", "stage": stage, "owner": owner})
        mlflow.log_params({**{k: str(v) for k, v in params.items()}, "git_commit": git_commit()})
    except ImportError:
        yield None
        return
    except Exception as e:  # noqa: BLE001 - 기록 실패가 학습을 막지 않게 한다
        log.warning("MLflow 기록을 건너뜁니다 (%s: %s). 결과는 data/stats/ json에 남습니다.", type(e).__name__, e)
        try:
            mlflow.end_run()
        except Exception:  # noqa: BLE001, S110 - 기록 정리 실패는 무시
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
