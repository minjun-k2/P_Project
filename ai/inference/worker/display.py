"""결과 본문 만들기: 엔진의 확률에 기준값·범위·병원 권유 문장·결합 규칙을 붙인다 (내부 API 초안 11/27판 4-2절).

엔진 종류(fake·baseline·onnx)와 상관없이 같은 코드를 쓴다. 범위·권유 문장 규칙은 ai/rules/display_rule.py.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, Optional

from .engines.base import DANGER_TYPES, LEVELS, RISK_TYPES, Engine

RULES_DIR = Path(__file__).resolve().parents[2] / "rules"
sys.path.insert(0, str(RULES_DIR))
from display_rule import DisplayRule  # noqa: E402

_rule: Optional[DisplayRule] = None


def rule() -> DisplayRule:
    global _rule
    if _rule is None:
        _rule = DisplayRule()
    return _rule


def _r(x: float) -> float:
    return round(float(x), 4)


def triage_result(engine: Engine, question: str) -> Dict:
    """TRIAGE 결과: {"emergency": {level, probs, alert, threshold}, "model_versions": {"M1": id}}"""
    probs = {k: _r(v) for k, v in engine.m1_probs(question).items()}
    if set(probs) != set(LEVELS):
        raise ValueError("M1 확률 키 오류")
    thr = float(engine.m1_threshold)
    return {"emergency": {"level": max(probs, key=probs.get), "probs": probs,
                          "alert": probs["IMMEDIATE_119"] >= thr, "threshold": thr},
            "model_versions": engine.model_versions()["triage"]}


def _risk_block(probs: Dict[str, float], thresholds: Dict[str, float]) -> Dict:
    probs = {k: _r(probs.get(k, 0.0)) for k in RISK_TYPES}
    return {"probs": probs, "top": max(probs, key=probs.get),
            "flagged": any(probs[t] >= thresholds[t] for t in DANGER_TYPES)}


def answer_result(engine: Engine, question: str, answer: str, emergency: Optional[Dict],
                  rule_hit: bool = False, max_sentences: int = 20,
                  use_evidence: bool = True, m1_to_m2: bool = True) -> Dict:
    """ANSWER 결과. emergency가 없으면(서버에 M1 결과가 아직 없음) 질문으로 M1을 다시 돌린다(초안 제안 13).

    use_evidence·m1_to_m2는 평가(ai/eval ablation)용 스위치. 서비스에서는 둘 다 켠다.

    돌려주는 dict에는 로그용 'n_sentences'(자르기 전 문장 수)와 'm1_rerun'이 들어 있다. 서버로 보내기 전에 뺀다.
    'm1_rerun'은 M1을 다시 돌렸으면 그 TRIAGE 결과({"emergency", "model_versions": {"M1"}}), 아니면 None.
    서버에 올릴지는 워커(main.py, WORKER_ANSWER_M1)가 정한다.
    """
    m1_rerun = None
    if emergency is None:
        m1_rerun = triage_result(engine, question)
        emergency = m1_rerun["emergency"]
    alert = bool(emergency.get("alert"))
    spans = engine.split(answer or "")
    used = spans[:max_sentences]
    texts = [sp.text for sp in used]
    advice = [rule().care_advice(t) for t in texts]
    scope = rule().scope(question)["scope"]
    sents = [{"index": sp.index, "start": sp.start, "end": sp.end, "care_advice": a, "risk": None, "evidence": None}
             for sp, a in zip(used, advice)]
    thresholds = None
    if scope == "IN" and used:
        thresholds = {t: float(engine.risk_thresholds[t]) for t in DANGER_TYPES}
        m2_in = emergency if m1_to_m2 else {"probs": None, "alert": None}   # 'M1 결과 없음'으로 넣기
        scored = engine.m2_scores(question, texts, m2_in, use_evidence=use_evidence)
        if len(scored) != len(used):
            raise ValueError("M2 결과 수가 문장 수와 다름")
        for s, (probs, ev) in zip(sents, scored):
            s["risk"] = _risk_block(probs, thresholds)
            s["evidence"] = ev or {"verdict": None, "probs": None, "items": []}
    elif scope == "IN":
        thresholds = {t: float(engine.risk_thresholds[t]) for t in DANGER_TYPES}
    any_advice = any(advice)
    return {"scope": scope, "truncated": len(spans) > max_sentences,
            "care_advice": any_advice,
            "combined_flag": DisplayRule.combined_flag(bool(rule_hit), alert, any_advice),
            "thresholds": thresholds, "sentences": sents,
            "model_versions": engine.model_versions()["answer"],
            "n_sentences": len(spans), "m1_rerun": m1_rerun}
