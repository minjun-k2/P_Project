"""build_medknow_table.py 점검 (실제 데이터 없이 경로 바꾸기만 확인).

    pytest ai/training/m2/test_build_medknow_table.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # ai/training/m2
from build_medknow_table import COLLECTOR, to_slash  # noqa: E402


def test_windows_paths_become_slash():
    win = [r"C:\P\data\aihub\09.필수\3.개방데이터\1.데이터\Training\02.라벨링데이터\TL_내과.zip"]
    out = to_slash(win, sep="\\")
    assert out == ["C:/P/data/aihub/09.필수/3.개방데이터/1.데이터/Training/02.라벨링데이터/TL_내과.zip"]
    # build_tables.py 가 쓰는 비교가 참이 된다
    assert "/Training/" in out[0] and "/02.라벨링데이터/" in out[0]


def test_posix_paths_unchanged():
    p = ["/home/a/data/aihub/x/Training/01.원천데이터/TS_국문_기타.zip"]
    assert to_slash(p, sep="/") == p


def test_collector_script_exists():
    assert (COLLECTOR / "build_tables.py").exists()
