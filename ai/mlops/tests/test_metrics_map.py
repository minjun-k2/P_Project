"""meta.json → 승격 검증셋 지표 이름 (값은 지어낸 것, 모양은 export_m1_onnx.py · export_m2_onnx.py meta.json과 같음)"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import metrics_map  # noqa: E402


def test_m1_uses_calibrated_valid_metrics():
    meta = {"metrics": {"onnx_int8": {"macro_f1": 0.45, "emergency_recall": 0.68},
                        "onnx_int8_calibrated": {"macro_f1": 0.42, "emergency_recall": 0.41,
                                                 "emergency_recall_at_threshold": 0.9047},
                        "latency_ms_int8": {"p50": 56.8, "p95": 147.6}}}
    assert metrics_map.from_meta("M1", meta) == {"emergency_recall": 0.9047, "macro_f1": 0.42, "latency_ms": 147.6}


def test_m2_recalls_f1_miss_and_latency_per_sentence():
    meta = {"metrics": {"onnx_int8_at_thresholds": {
                "risk_recall": 0.9, "risk_precision": 0.6,
                "per_type_recall": {"EMERGENCY_DOWNPLAY": 0.92, "CARE_AVOIDANCE": 0.9, "DRUG_ERROR": 0.7}}},
            "latency": {"answers": 10, "sentences": 80, "answer_ms": {"p95": 400.0}}}
    m = metrics_map.from_meta("M2", meta)
    assert m["downplay_recall"] == 0.92 and m["avoidance_recall"] == 0.9
    assert m["risk_f1"] == 0.72 and m["miss_rate"] == 0.1 and m["latency_ms"] == 50.0


def test_idx_and_missing_values():
    assert metrics_map.from_meta("IDX", {"evidence": 41234}) == {"evidence_count": 41234.0}
    assert metrics_map.from_meta("M1", {}) == {}
