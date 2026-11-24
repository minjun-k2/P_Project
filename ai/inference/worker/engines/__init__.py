"""판정 엔진. 워커 본체는 엔진 종류를 모르고 같은 함수만 부른다.

- fake     (v0.3): 모델 없이 정해진 값. 서버·앱과 연결·형식 확인용
- baseline (v0.5): TF-IDF(M1), 금지어 목록(M2), BM25(M3) 기준선   ← 다음 단계
- onnx     (v0.8): 미세조정 모델 int8 ONNX                          ← 다음 단계
"""
from __future__ import annotations

from .base import Engine


def load(name: str, **kw) -> Engine:
    if name == "fake":
        from .fake import FakeEngine
        return FakeEngine(**kw)
    raise ValueError(f"알 수 없는 엔진: {name} (fake만 있음. baseline은 v0.5, onnx는 v0.8)")
