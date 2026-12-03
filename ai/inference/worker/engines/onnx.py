"""v0.8 onnx 엔진: M1·M2를 미세조정 int8 ONNX로 (onnxruntime CPU).

- M1 폴더: ai/training/export_m1_onnx.py가 만든 것(model.onnx · tokenizer.json · meta.json). meta.json의 파일 해시를
  확인하고 읽는다(702 파일 없음 · 703 해시 다름 · 704 버전 다름·읽기 실패)
  확률: softmax(urgency_logits / temperature + bias). 온도·등급별 보정값(bias, urgency_order 순서)·즉시 119 기준값은
  meta.json(검증 묶음에서 정함, ai/training/calibrate_m1.py). bias가 없는 예전 모델 폴더는 0으로 본다
- M2 폴더(WORKER_M2_DIR): ai/training/m2/export_m2_onnx.py가 만든 것. 입력은 학습과 같은 M2InputBuilder
  ([CLS] 질문 [SEP] 문장 [SEP] 근거… [SEP] M1 결과 [SEP], ai/training/m2/m2_evidence.py)이고, 근거는 워커 BM25 색인에서
  찾은 원문, M1 결과는 그 질문의 emergency.probs를 m1_text()로 바꾼 글. 한 문장씩(패딩 없이) 돌린다(변환 때 잰 방식)
  위험 5분류 확률 = softmax(risk_logits / temperature), 유형별 기준값 = meta.json thresholds
  근거 일치 = softmax(evidence_logits). 찾은 근거가 없으면 NOT_FOUND(확률 없음)
  M2 폴더가 없으면 기준선과 같이 금지어 목록(WORKER_M2_KEYWORDS)을 쓴다
- 토크나이저는 tokenizers 라이브러리로 tokenizer.json을 읽는다(transformers 없이). 변환 스크립트가 같은 방법으로 검증함
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Dict, List

import numpy as np

from .. import logs
from .base import DANGER_TYPES, LEVELS, RISK_TYPES, VERDICTS, ModelLoadError
from .baseline import BaselineEngine, verify_model_dir

M2_TRAINING_DIR = Path(__file__).resolve().parents[3] / "training" / "m2"


def _ort():
    try:
        import onnxruntime as ort
        from tokenizers import Tokenizer
    except ImportError as e:
        raise ModelLoadError(704, f"패키지 없음: {e.name} (pip install onnxruntime tokenizers)")
    return ort, Tokenizer


def _session(ort, path: str, threads: int):
    so = ort.SessionOptions()
    if threads:
        so.intra_op_num_threads = int(threads)
    return ort.InferenceSession(path, so, providers=["CPUExecutionProvider"])


def _softmax(z: np.ndarray) -> np.ndarray:
    p = np.exp(z - z.max())
    return p / p.sum()


class _TokenizerAdapter:
    """M2InputBuilder가 부르는 transformers 토크나이저 모양(tok(texts, add_special_tokens=False)["input_ids"],
    cls_token_id · sep_token_id · pad_token_id)을 tokenizers.Tokenizer로 흉내 낸다. 같은 tokenizer.json이라 결과가 같다"""

    def __init__(self, tok, folder: str):
        self.tok = tok
        names = {"cls_token": "[CLS]", "sep_token": "[SEP]", "pad_token": "[PAD]"}
        smap = os.path.join(folder, "special_tokens_map.json")
        if os.path.isfile(smap):
            with open(smap, encoding="utf-8") as f:
                for k, v in json.load(f).items():
                    if k in names:
                        names[k] = v["content"] if isinstance(v, dict) else v
        ids = {k: tok.token_to_id(v) for k, v in names.items()}
        if any(v is None for v in ids.values()):
            raise ModelLoadError(704, f"M2 토크나이저에 특수 토큰이 없음: {names}")
        self.cls_token_id, self.sep_token_id, self.pad_token_id = ids["cls_token"], ids["sep_token"], ids["pad_token"]

    def __call__(self, texts, add_special_tokens: bool = False):
        encs = self.tok.encode_batch([t or "" for t in texts], add_special_tokens=add_special_tokens)
        return {"input_ids": [e.ids for e in encs]}


class OnnxEngine(BaselineEngine):
    name = "onnx"
    m1_dir_hint = "export_m1_onnx.py 결과 폴더"
    m2_sess = None

    # ---------------------------------------------------------------- M1
    def _init_m1(self, cfg):
        meta = verify_model_dir(cfg.m1_dir)
        for name in ("model.onnx", "tokenizer.json"):
            if name not in meta.get("files", {}):
                raise ModelLoadError(702, f"meta.json files에 {name} 없음 (export_m1_onnx.py 결과가 맞는지)")
        order = (meta.get("labels") or {}).get("urgency_order")
        if not order or set(order) != set(LEVELS):
            raise ModelLoadError(704, f"meta.json labels.urgency_order 오류: {order}")
        ort, Tokenizer = _ort()
        want = (meta.get("versions") or {}).get("onnxruntime")
        if want and want.split(".")[:2] != ort.__version__.split(".")[:2]:
            logs.warn(f"onnxruntime 버전 다름: 모델 {want}, 설치 {ort.__version__}", 704)
        try:
            self.sess = _session(ort, os.path.join(cfg.m1_dir, "model.onnx"), getattr(cfg, "ort_threads", 0))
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
        p = _softmax(z)
        return {lvl: float(v) for lvl, v in zip(self.order, p)}

    # ---------------------------------------------------------------- M2
    def _init_m2(self, cfg):
        folder = getattr(cfg, "m2_dir", "")
        if not folder:
            if not getattr(cfg, "m2_keywords", ""):
                logs.warn("WORKER_M2_DIR·WORKER_M2_KEYWORDS가 비어 있음 - M2는 모든 문장 안전", 702)
            return
        meta = verify_model_dir(folder)
        for name in ("model.onnx", "tokenizer.json"):
            if name not in meta.get("files", {}):
                raise ModelLoadError(702, f"M2 meta.json files에 {name} 없음 (export_m2_onnx.py 결과가 맞는지)")
        labels = meta.get("labels") or {}
        risk_order, ev_order = labels.get("risk_order"), labels.get("evidence_order")
        if not risk_order or set(risk_order) != set(RISK_TYPES) or not ev_order or set(ev_order) != set(VERDICTS):
            raise ModelLoadError(704, f"M2 meta.json labels 오류: {risk_order} · {ev_order}")
        thr = meta.get("thresholds") or {}
        if set(DANGER_TYPES) - set(thr):
            raise ModelLoadError(704, f"M2 meta.json thresholds에 위험 유형이 빠짐: {sorted(set(DANGER_TYPES) - set(thr))}")
        if str(M2_TRAINING_DIR) not in sys.path:
            sys.path.insert(0, str(M2_TRAINING_DIR))
        try:
            from m2_evidence import M2InputBuilder, m1_text
        except ImportError as e:
            raise ModelLoadError(704, f"M2 입력 코드를 못 불러옴({M2_TRAINING_DIR}): {e}")
        ort, Tokenizer = _ort()
        try:
            self.m2_sess = _session(ort, os.path.join(folder, "model.onnx"), getattr(cfg, "ort_threads", 0))
            tok = Tokenizer.from_file(os.path.join(folder, "tokenizer.json"))
        except Exception as e:
            raise ModelLoadError(704, f"M2 읽기 실패: {type(e).__name__}")
        tok.no_truncation()   # 자르기는 M2InputBuilder가 학습 때와 같은 규칙으로 한다
        tok.no_padding()
        ib = meta.get("input_builder") or {}
        kw = {k: int(ib[k]) for k in ("max_sentence", "max_evidence", "max_m1", "min_question") if ib.get(k) is not None}
        self.m2_builder = M2InputBuilder(_TokenizerAdapter(tok, folder), max_len=int(meta.get("max_len", 512)), **kw)
        self.m1_text = m1_text
        self.m2_meta = meta
        self.risk_order, self.ev_order = list(risk_order), list(ev_order)
        self.m2_temperature = float(meta.get("temperature", 1.0))
        self.risk_thresholds = {t: float(thr[t]) for t in DANGER_TYPES}
        self.m2_version = int(meta.get("version_id", 0))

    def m2_scores(self, question: str, sentences: List[str], emergency: Dict, use_evidence: bool = True):
        if self.m2_sess is None:
            return super().m2_scores(question, sentences, emergency, use_evidence)
        n = len(sentences)
        if self.evidence is not None and use_evidence:
            evs, texts = self.evidence.lookup_texts(sentences)
        else:
            evs, texts = [{"verdict": None, "probs": None, "items": []} for _ in sentences], [[] for _ in sentences]
        m1 = self.m1_text((emergency or {}).get("probs") or None)
        enc = self.m2_builder([question or ""] * n, list(sentences), texts, [m1] * n)
        out = []
        for ids, ev in zip(enc["input_ids"], evs):
            x = np.array([ids], dtype=np.int64)
            r, e = self.m2_sess.run(["risk_logits", "evidence_logits"], {"input_ids": x, "attention_mask": np.ones_like(x)})
            risk = {k: float(v) for k, v in zip(self.risk_order, _softmax(r[0] / self.m2_temperature))}
            if ev["items"]:
                pe = {k: float(v) for k, v in zip(self.ev_order, _softmax(e[0]))}
                ev = {**ev, "probs": pe, "verdict": max(pe, key=pe.get)}
            out.append((risk, ev))
        return out
