"""v0.3 가짜 엔진 (내부 API 협의 초안 7절).

- TRIAGE: 항상 GENERAL, 내과
- ANSWER: 모든 문장 SAFE. 답변에 [TEST_RISK]가 있으면 첫 문장을 DRUG_ERROR로 (위험 흐름 시험용, v0.5에서 뺌)
- 응급 흐름은 서버의 응급 단어 규칙으로 시험한다(워커는 규칙을 돌리지 않음, 제안 6)
- 모델 버전은 모두 0 (DB에 없는 값 = 가짜)
"""
from __future__ import annotations

from typing import Dict

from ..sentences import split_regex
from .base import Engine

TEST_RISK = "[TEST_RISK]"


class FakeEngine(Engine):
    name = "fake"

    def triage(self, question: str) -> Dict:
        return {
            "triage": {
                "level": "GENERAL",
                "scores": {"IMMEDIATE_119": 0.0, "URGENT_CARE": 0.0, "GENERAL": 1.0},
                "department": "내과",
                "department_top3": [{"name": "내과", "score": 1.0}],
            },
            "model_versions": {"M1": 0},
        }

    def check_answer(self, question: str, answer: str, max_sentences: int = 20) -> Dict:
        spans = split_regex(answer)
        used = spans[:max_sentences]
        risky_first = TEST_RISK in answer
        sents = []
        for sp in used:
            risk = "DRUG_ERROR" if (risky_first and sp.index == 0) else "SAFE"
            sents.append({
                "index": sp.index, "start": sp.start, "end": sp.end,
                "risk_type": risk, "risk_score": 0.99 if risk != "SAFE" else 0.01,
                "is_claim": False, "m3_verdict": None, "probs": None, "evidences": [],
            })
        return {"truncated": len(spans) > max_sentences, "n_sentences": len(spans), "sentences": sents,
                "model_versions": {"M2": 0, "M3": 0, "IDX": 0}}
