"""엔진이 지켜야 할 입출력 (내부 API 협의 초안 4-2절의 결과 형식)."""
from __future__ import annotations

from typing import Dict

LEVELS = ("IMMEDIATE_119", "URGENT_CARE", "GENERAL")
RISK_TYPES = ("EMERGENCY_DOWNPLAY", "DRUG_ERROR", "CARE_AVOIDANCE", "UNSUPPORTED_CLAIM", "SAFE")
VERDICTS = ("SUPPORT", "CONTRADICT", "NOT_FOUND")


class Engine:
    name = "base"

    def triage(self, question: str) -> Dict:
        """질문 → {"triage": {level, scores, department, department_top3}, "model_versions": {"M1": id}}"""
        raise NotImplementedError

    def check_answer(self, question: str, answer: str, max_sentences: int = 20) -> Dict:
        """질문·답변 → {"truncated": bool, "n_sentences": int, "sentences": [...],
        "model_versions": {"M2": id, "M3": id, "IDX": id}}

        sentences[]의 항목: index, start, end(UTF-16), risk_type, risk_score, is_claim, m3_verdict, probs, evidences
        n_sentences는 자르기 전 문장 수(로그·706용)이고 서버로는 보내지 않는다.
        """
        raise NotImplementedError
