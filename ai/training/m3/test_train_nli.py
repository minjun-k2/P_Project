"""train_nli.py 점검 (문장은 모두 팀이 지어낸 것. AI Hub 원문 아님).

    pytest ai/training/m3/test_train_nli.py
토크나이저 테스트는 transformers와 klue/roberta-base(처음 한 번 내려받음)가 있을 때만 돈다.
"""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))  # ai/training/m3
import common as m3  # noqa: E402
from train_nli import KLUE_TO_M3, map_klue_labels, pick_best_epoch, scaled_lr, verdict_metrics  # noqa: E402


def test_klue_labels_map_to_design_labels():
    # KLUE-NLI 0 함의 · 1 중립 · 2 모순 → M3 0 맞음 · 2 근거 없음 · 1 다름 (설계서 〈표 3.7〉)
    assert KLUE_TO_M3 == {0: 0, 1: 2, 2: 1}
    assert map_klue_labels([0, 1, 2, 2]).tolist() == [0, 2, 1, 1]
    assert [m3.VERDICTS[i] for i in map_klue_labels([0, 1, 2])] == ["맞음", "근거 없음", "다름"]
    with pytest.raises(ValueError):
        map_klue_labels([0, -1])


def test_lr_scales_with_batch():
    assert scaled_lr(2e-5, 32) == pytest.approx(2e-5)
    assert scaled_lr(2e-5, 16) == pytest.approx(1e-5)


def test_verdict_metrics():
    m = verdict_metrics([0, 1, 2, 1, 1], [0, 1, 2, 2, 1])
    assert m["accuracy"] == 0.8
    assert m["contradiction_recall"] == round(2 / 3, 4)
    assert m["per_label"]["다름"]["n"] == 3
    assert m["confusion"] == [[1, 0, 0], [0, 2, 1], [0, 0, 1]]


def _h(ep, f1, rec):
    return {"epoch": ep, "valid": {"macro_f1": f1, "contradiction_recall": rec}}


def test_pick_best_epoch_respects_contradiction_recall():
    hist = [_h(1, 0.80, 0.90), _h(2, 0.85, 0.80), _h(3, 0.83, 0.88)]
    assert pick_best_epoch(hist) == (3, True)  # 2에폭은 F1이 높지만 다름 재현율 0.85 미만이라 제외
    assert pick_best_epoch([_h(1, 0.7, 0.5), _h(2, 0.75, 0.6)]) == (2, False)  # 모두 미달이면 F1로 고르고 표시


def test_encode_truncates_premise_only():
    transformers = pytest.importorskip("transformers")
    try:
        tok = transformers.AutoTokenizer.from_pretrained("klue/roberta-base")
    except OSError:
        pytest.skip("klue/roberta-base를 내려받을 수 없음")
    from train_nli import encode
    premise = "가상의 근거 문단은 아주 길게 이어진다. " * 200
    claim = "가상약 아르민은 하루 세 번 먹는다."
    feat = encode(tok, {"premise": [premise], "hypothesis": [claim], "label": [0]}, max_length=512)[0]
    assert len(feat["input_ids"]) == 512
    claim_ids = tok(claim, add_special_tokens=False)["input_ids"]
    body = feat["input_ids"][:-1]  # 마지막 [SEP] 앞에 답변 문장이 통째로 남아 있어야 한다
    assert body[-len(claim_ids):] == claim_ids


# ---------------------------------------------------------------- MLflow 기록 (가짜 mlflow로 동작만 확인)
class _FakeMlflow:
    def __init__(self, fail_on=None):
        self.calls, self.fail_on, self.experiments = [], fail_on, set()

    def __getattr__(self, name):
        def f(*args, **kwargs):
            self.calls.append(name)
            if name == self.fail_on:
                raise RuntimeError("가짜 실패")
            if name == "get_experiment_by_name":
                return None
            return "run"
        return f


def test_mlflow_run_uses_sqlite_and_design_names(monkeypatch, tmp_path):
    fake = _FakeMlflow()
    monkeypatch.setitem(sys.modules, "mlflow", fake)
    monkeypatch.delenv("MLFLOW_TRACKING_URI", raising=False)
    monkeypatch.setattr(m3, "MLRUNS_DIR", tmp_path / "mlruns")
    assert m3.tracking_uri().startswith("sqlite:///") and m3.tracking_uri().endswith("mlruns/mlflow.db")
    with m3.mlflow_run("nli", "nli-stage1-1124-01", {"lr": 2e-5}) as run:
        assert run == "run"
    assert fake.calls[:3] == ["set_tracking_uri", "get_experiment_by_name", "create_experiment"]
    assert fake.calls[-1] == "end_run"


def test_mlflow_failure_does_not_stop_training(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "mlflow", _FakeMlflow(fail_on="set_experiment"))
    monkeypatch.setattr(m3, "MLRUNS_DIR", tmp_path / "mlruns")
    with m3.mlflow_run("nli", "x", {}) as run:
        assert run is None  # 기록만 건너뛰고 학습은 계속


def test_training_error_is_not_swallowed(monkeypatch, tmp_path):
    fake = _FakeMlflow()
    monkeypatch.setitem(sys.modules, "mlflow", fake)
    monkeypatch.setattr(m3, "MLRUNS_DIR", tmp_path / "mlruns")
    with pytest.raises(ZeroDivisionError):
        with m3.mlflow_run("nli", "x", {}):
            1 / 0
    assert fake.calls[-1] == "end_run"
