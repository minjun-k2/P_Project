"""판정 엔진. 워커 본체는 엔진 종류를 모르고 같은 함수만 부른다.

- fake     (v0.3): 모델 없이 정해진 값. 서버·앱과 연결·형식 확인용
- baseline (v0.5): M1 TF-IDF 기준선 + Kiwi 문장 나누기 + M2 금지어 목록(있으면). M3 BM25는 다음 단계
- onnx     (v0.8): M1 미세조정 int8 ONNX(ai/training/export_m1_onnx.py) + M2 미세조정 int8 ONNX(WORKER_M2_DIR,
                   ai/training/m2/export_m2_onnx.py, 근거·M1 결과 입력). M2 폴더가 없으면 금지어 목록 + BM25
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
    if name == "onnx":
        from .onnx import OnnxEngine
        return OnnxEngine(cfg)
    raise ValueError(f"알 수 없는 엔진: {name} (fake·baseline·onnx)")
