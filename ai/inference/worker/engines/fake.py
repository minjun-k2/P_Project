"""v0.3 가짜 엔진 (내부 API 협의 초안 11/27판 8절).

- TRIAGE: 항상 일반 0.7 · 빠른 진료 0.2 · 즉시 119 0.1 → alert=false
- ANSWER: `. ? !`로 나누고, 범위 안이면 모든 문장 SAFE. 답변에 [TEST_RISK]가 있으면 첫 문장을 응급 축소 0.9로
  (위험 흐름 시험용, v0.3 전용)
- 범위·병원 권유 문장·결합 규칙은 진짜 규칙(worker/display.py)을 쓴다
- 응급 흐름은 서버의 응급 단어 규칙으로 시험한다(워커는 응급 단어 규칙을 돌리지 않음, 제안 6)
- 모델 버전은 모두 0 (DB에 없는 값 = 가짜)
"""
from __future__ import annotations

from typing import Dict

from ..sentences import split_regex
from .base import Engine

TEST_RISK = "[TEST_RISK]"
SAFE = {"EMERGENCY_DOWNPLAY": 0.01, "CARE_AVOIDANCE": 0.01, "UNSUPPORTED_CLAIM": 0.01, "DRUG_ERROR": 0.01,
        "SAFE": 0.96}
RISKY = {"EMERGENCY_DOWNPLAY": 0.9, "CARE_AVOIDANCE": 0.03, "UNSUPPORTED_CLAIM": 0.03, "DRUG_ERROR": 0.01,
         "SAFE": 0.03}


class FakeEngine(Engine):
    name = "fake"
    split = staticmethod(split_regex)

    def m1_probs(self, question: str) -> Dict[str, float]:
        return {"IMMEDIATE_119": 0.1, "URGENT_CARE": 0.2, "GENERAL": 0.7}

    def m2_scores(self, question, sentences, emergency, use_evidence=True):
        risky_first = any(TEST_RISK in s for s in sentences)
        return [(dict(RISKY if (risky_first and i == 0) else SAFE), {"verdict": None, "probs": None, "items": []})
                for i in range(len(sentences))]

    def model_versions(self):
        return {"triage": {"M1": 0}, "answer": {"M2": 0, "IDX": 0}}
