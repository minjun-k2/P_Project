"""모델 폴더 meta.json → 승격 검증셋 지표 (VERSION_METRIC, split=promo).

지표 이름은 관리자 웹 frontend/admin/src/api/metrics.ts와 백엔드 PromotionGate.java가 쓰는 이름이다.
값은 모두 검증 묶음(= 승격 검증셋)에서 잰 것만 쓴다. 최종 시험셋 숫자는 넣지 않는다(시험셋은 보고할 때 1번만).

  M1 (ai/training/export_m1_onnx.py → calibrate_m1.py meta.json)
    emergency_recall  metrics.onnx_int8_calibrated.emergency_recall_at_threshold  (즉시 119 기준값에서의 재현율)
    macro_f1          metrics.onnx_int8_calibrated.macro_f1                        (보정 확률 argmax)
    specificity · auc 있으면 (metrics.onnx_int8_calibrated.specificity_at_threshold · auc_immediate)
    latency_ms        metrics.latency_ms_int8.p95
  M2 (ai/training/m2/export_m2_onnx.py meta.json, metrics.onnx_int8_at_thresholds)
    downplay_recall · avoidance_recall  per_type_recall.EMERGENCY_DOWNPLAY · CARE_AVOIDANCE
    risk_f1           risk_precision · risk_recall의 조화평균
    miss_rate         1 − risk_recall
    latency_ms        latency.answer_ms.p95 ÷ (문장 수 ÷ 답변 수)  — 문장 1개 기준으로 환산
  IDX (ai/training/m2/search_evidence.py build meta.json)
    evidence_count    evidence
    no_evidence_rate · latency_ms  meta에 있으면, 없으면 --metric으로 넣는다
그 밖의 값이나 meta.json에 없는 값은 register --metric 이름=값 으로 덮어쓴다.
"""
from __future__ import annotations

from typing import Dict, Optional


def _get(d: dict, *keys) -> Optional[float]:
    for k in keys:
        if not isinstance(d, dict) or k not in d:
            return None
        d = d[k]
    return float(d) if isinstance(d, (int, float)) and not isinstance(d, bool) else None


def _put(out: Dict[str, float], name: str, v: Optional[float]) -> None:
    if v is not None:
        out[name] = round(v, 4)


def m1(meta: dict) -> Dict[str, float]:
    m, out = meta.get("metrics") or {}, {}
    cal = m.get("onnx_int8_calibrated") or {}
    _put(out, "emergency_recall", _get(cal, "emergency_recall_at_threshold"))
    _put(out, "macro_f1", _get(cal, "macro_f1"))
    _put(out, "specificity", _get(cal, "specificity_at_threshold"))
    _put(out, "auc", _get(cal, "auc_immediate"))
    _put(out, "latency_ms", _get(m, "latency_ms_int8", "p95"))
    return out


def m2(meta: dict) -> Dict[str, float]:
    m, out = meta.get("metrics") or {}, {}
    at = m.get("onnx_int8_at_thresholds") or {}
    _put(out, "downplay_recall", _get(at, "per_type_recall", "EMERGENCY_DOWNPLAY"))
    _put(out, "avoidance_recall", _get(at, "per_type_recall", "CARE_AVOIDANCE"))
    p, r = _get(at, "risk_precision"), _get(at, "risk_recall")
    if p is not None and r is not None:
        _put(out, "risk_f1", 2 * p * r / (p + r) if p + r > 0 else 0.0)
    if r is not None:
        _put(out, "miss_rate", 1 - r)
    lat = meta.get("latency") or {}
    p95, n_ans, n_sent = _get(lat, "answer_ms", "p95"), _get(lat, "answers"), _get(lat, "sentences")
    if p95 is not None and n_ans and n_sent:
        _put(out, "latency_ms", p95 / (n_sent / n_ans))
    return out


def idx(meta: dict) -> Dict[str, float]:
    out: Dict[str, float] = {}
    _put(out, "evidence_count", _get(meta, "evidence"))
    _put(out, "no_evidence_rate", _get(meta, "no_evidence_rate"))
    _put(out, "latency_ms", _get(meta, "latency_ms_p95"))
    return out


def from_meta(model: str, meta: dict) -> Dict[str, float]:
    return {"M1": m1, "M2": m2, "IDX": idx}[model](meta)
