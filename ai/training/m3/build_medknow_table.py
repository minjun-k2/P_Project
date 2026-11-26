"""의학지식 표 만들기 (Windows 우회 실행): ai/collector/build_tables.py 의 build_medknow()를 그대로 실행한다.

왜 있나: build_tables.py 의 build_medknow()는 압축 파일 경로를 "/Training/", "/02.라벨링데이터/"처럼 '/'로 비교한다.
        Windows에서는 경로가 '\\'라서 비교가 항상 거짓이 되고, 라벨링 파일을 원천 문서로 읽다가 멈춘다.
        (2026-11-26 development에서도 ai/collector/build_tables.py는 그대로)
무엇을 하나: build_tables 모듈을 불러온 뒤, 그 모듈이 쓰는 glob 결과의 경로 구분자만 '/'로 바꿔 넘긴다.
        ai/collector 의 파일은 고치지 않는다. 결과·형식·경로는 원래 명령과 완전히 같다.
        Mac·Linux에서는 바꿀 것이 없어 원래 명령과 똑같이 동작한다.
지울 때: build_tables.py 가 고쳐지면 이 파일과 테스트를 지우고 원래 명령을 쓴다.
        python ai/collector/build_tables.py medknow

실행 (저장소 루트에서)
  python ai/training/m3/build_medknow_table.py
출력: data/interim/medknow_docs.parquet · medknow_qa.parquet (원문 포함, 커밋 금지. build_tables.py와 같음)
"""
from __future__ import annotations

import glob as _glob
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from common import REPO, get_logger

log = get_logger("m3.build_medknow_table")
COLLECTOR = REPO / "ai" / "collector"


def to_slash(paths: list[str], sep: str = os.sep) -> list[str]:
    """경로 구분자를 '/'로 바꾼다. Windows는 '/' 경로도 그대로 열 수 있다."""
    return [p.replace(sep, "/") for p in paths] if sep != "/" else list(paths)


def load_build_tables():
    """ai/collector/build_tables.py 를 모듈로 불러오고, 그 모듈이 쓰는 glob만 경로 구분자를 바꾼 것으로 갈아 끼운다."""
    sys.path.insert(0, str(COLLECTOR))
    import build_tables

    build_tables.glob = SimpleNamespace(glob=lambda pattern: to_slash(_glob.glob(pattern)))
    return build_tables


def main() -> None:
    bt = load_build_tables()
    log.info("AI Hub 폴더: %s → 결과: %s", bt.AIHUB, bt.OUT)
    os.makedirs(bt.OUT, exist_ok=True)
    t0 = time.time()
    bt.build_medknow()
    for name in ("medknow_docs.parquet", "medknow_qa.parquet"):
        p = Path(bt.OUT) / name
        log.info("%s %s", name, f"{p.stat().st_size / 1e6:.1f}MB" if p.exists() else "없음")
    log.info("끝 (%.0f초)", time.time() - t0)


if __name__ == "__main__":
    main()
