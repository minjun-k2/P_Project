"""판정 엔진. 워커 본체는 엔진 종류를 모르고 같은 함수만 부른다.

- fake     (v0.3): 모델 없이 정해진 값. 서버·앱과 연결·형식 확인용
- baseline (v0.5): M1 TF-IDF 기준선 + Kiwi 문장 나누기 + M2 금지어 목록(있으면). M3 BM25는 다음 단계
- onnx     (v0.8): 미세조정 모델 int8 ONNX                          ← 다음 단계
"""
from __future__ import annotations

from .base import Engine


def load(name: str, cfg=None) -> Engine:
    if name == "fake":
        from .fake import FakeEngine
        return FakeEngine()
    if name == "baseline":
        from .baseline import BaselineEngine
        return BaselineEngine(cfg)
    raise ValueError(f"알 수 없는 엔진: {name} (fake·baseline만 있음. onnx는 v0.8)")
