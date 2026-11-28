"""엔진이 지켜야 할 입출력 (내부 API 협의 초안 11/27판 4-2절의 결과 형식).

엔진은 확률만 만든다(M1 3단계, M2 문장별 위험 5분류, 근거 일치 3분류).
기준값 적용(alert·flagged)·범위·병원 권유 문장·결합 규칙은 공통 코드(worker/display.py)가 붙인다.
"""
from __future__ import annotations

from typing import Callable, Dict, List, Optional, Sequence, Tuple

from ..sentences import split

LEVELS = ("IMMEDIATE_119", "URGENT_CARE", "GENERAL")
RISK_TYPES = ("EMERGENCY_DOWNPLAY", "CARE_AVOIDANCE", "UNSUPPORTED_CLAIM", "DRUG_ERROR", "SAFE")
DANGER_TYPES = RISK_TYPES[:-1]
VERDICTS = ("SUPPORT", "CONTRADICT", "NOT_FOUND")

# 기준값을 모델 meta.json에서 못 받았을 때만 쓰는 값(가짜·시험용). 실제 값은 검증셋에서 정한다(초안 제안 12)
DEFAULT_119_THRESHOLD = 0.5
DEFAULT_RISK_THRESHOLDS = {t: 0.5 for t in DANGER_TYPES}


class ModelLoadError(Exception):
    """모델·색인을 쓸 수 없음. code: 702 파일 없음 · 703 해시 다름 · 704 버전 다름·읽기 실패 (설계서 8.4)"""

    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code = code


class Engine:
    name = "base"
    m1_threshold: float = DEFAULT_119_THRESHOLD
    risk_thresholds: Dict[str, float] = DEFAULT_RISK_THRESHOLDS
    split: Callable = staticmethod(split)  # 문장 나누기(기본 Kiwi, 없으면 정규식)

    def m1_probs(self, question: str) -> Dict[str, float]:
        """질문 → {IMMEDIATE_119, URGENT_CARE, GENERAL} 확률(합 1)"""
        raise NotImplementedError

    def m2_scores(self, question: str, sentences: Sequence[str], emergency: Dict, use_evidence: bool = True
                  ) -> List[Tuple[Dict[str, float], Optional[Dict]]]:
        """범위 안 답변의 문장들 → 문장마다 (위험 5분류 확률, 근거 결과)

        근거 결과: {"verdict": SUPPORT|CONTRADICT|NOT_FOUND|None, "probs": {...}|None,
                    "items": [{"evidence_id", "score"}]}
        emergency는 그 질문의 M1 결과({"probs", "alert"}). M2가 입력으로 쓴다. probs가 None이면 'M1 결과 없음'으로 넣는다
        use_evidence=False면 근거를 찾지 않고 근거 없이 판정한다(ablation '근거 없이')
        """
        raise NotImplementedError

    def model_versions(self) -> Dict[str, Dict[str, int]]:
        """{"triage": {"M1": id}, "answer": {"M2": id, "IDX": id}}. DB 등록 전에는 0"""
        raise NotImplementedError
