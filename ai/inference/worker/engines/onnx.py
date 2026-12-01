"""v0.8 onnx 엔진: M1을 미세조정 int8 ONNX로 (onnxruntime CPU).

- 모델 폴더: ai/training/export_m1_onnx.py가 만든 것(model.onnx · tokenizer.json · meta.json). meta.json의 파일 해시를
  확인하고 읽는다(702 파일 없음 · 703 해시 다름 · 704 버전 다름·읽기 실패)
- 토크나이저: tokenizers 라이브러리로 tokenizer.json을 읽는다(transformers 없이). 변환 스크립트가 같은 방법으로 검증함
- 확률: softmax(urgency_logits / temperature + bias). 온도·등급별 보정값(bias, urgency_order 순서)·즉시 119 기준값은
  meta.json(검증 묶음에서 정함, ai/training/calibrate_m1.py). bias가 없는 예전 모델 폴더는 0으로 본다
- M2 쪽(금지어 목록·BM25 근거)은 아직 기준선 엔진과 같다. 미세조정 M2 ONNX가 나오면 m2_scores만 바꾼다
"""
from __future__ import annotations

import os
from typing import Dict

import numpy as np

from .. import logs
from .base import LEVELS, ModelLoadError
from .baseline import BaselineEngine, verify_model_dir


class OnnxEngine(BaselineEngine):
    name = "onnx"
    m1_dir_hint = "export_m1_onnx.py 결과 폴더"

    def _init_m1(self, cfg):
        meta = verify_model_dir(cfg.m1_dir)
        for name in ("model.onnx", "tokenizer.json"):
            if name not in meta.get("files", {}):
                raise ModelLoadError(702, f"meta.json files에 {name} 없음 (export_m1_onnx.py 결과가 맞는지)")
        order = (meta.get("labels") or {}).get("urgency_order")
        if not order or set(order) != set(LEVELS):
            raise ModelLoadError(704, f"meta.json labels.urgency_order 오류: {order}")
        try:
            import onnxruntime as ort
            from tokenizers import Tokenizer
        except ImportError as e:
            raise ModelLoadError(704, f"패키지 없음: {e.name} (pip install onnxruntime tokenizers)")
        want = (meta.get("versions") or {}).get("onnxruntime")
        if want and want.split(".")[:2] != ort.__version__.split(".")[:2]:
            logs.warn(f"onnxruntime 버전 다름: 모델 {want}, 설치 {ort.__version__}", 704)
        try:
            so = ort.SessionOptions()
            if getattr(cfg, "ort_threads", 0):
                so.intra_op_num_threads = int(cfg.ort_threads)
            self.sess = ort.InferenceSession(os.path.join(cfg.m1_dir, "model.onnx"), so,
                                             providers=["CPUExecutionProvider"])
            self.tok = Tokenizer.from_file(os.path.join(cfg.m1_dir, "tokenizer.json"))
        except Exception as e:  # 손상·형식 오류
            raise ModelLoadError(704, f"읽기 실패: {type(e).__name__}")
        self.tok.enable_truncation(max_length=int(meta.get("max_len", 256)))
        self.tok.no_padding()
        self.meta = meta
        self.order = list(order)
        self.temperature = float(meta.get("temperature", 1.0))
        bias = meta.get("bias") or [0.0] * len(self.order)
        if len(bias) != len(self.order):
            raise ModelLoadError(704, f"meta.json bias 개수가 urgency_order와 다름: {len(bias)}")
        self.bias = np.asarray(bias, dtype=np.float64)

    def m1_probs(self, question: str) -> Dict[str, float]:
        e = self.tok.encode(question or "")
        ids = np.array([e.ids], dtype=np.int64)
        mask = np.array([e.attention_mask], dtype=np.int64)
        z = self.sess.run(["urgency_logits"], {"input_ids": ids, "attention_mask": mask})[0][0] / self.temperature + self.bias
        p = np.exp(z - z.max())
        p = p / p.sum()
        return {lvl: float(v) for lvl, v in zip(self.order, p)}
