"""v0.5 기준선 엔진.

- TRIAGE: M1 기준선(TF-IDF + 로지스틱 회귀, ai/training/export_m1_baseline.py가 만든 폴더). 확률은 보정 전.
  즉시 119 기준값은 meta.json의 thresholds.IMMEDIATE_119(검증셋 재현율 0.90 값), 없으면 0.5로 두고 경고
- ANSWER: Kiwi 문장 나누기 + M2 금지어 목록(있으면, 맞으면 그 유형 0.9)
  + BM25 근거(WORKER_INDEX_DIR가 있으면, 임경섭 ai/training/m2 색인. 근거 없음이면 NOT_FOUND, 판정은 v0.8)
  (진료과 모델은 읽기만 하고 결과에 내보내지 않는다. 진료과 안내는 확장 1)

모델 폴더는 meta.json의 파일 해시와 scikit-learn 버전을 확인한 뒤 읽는다.
  해시가 다르면 703(무결성 오류), 버전이 다르거나 읽기·시험 추론이 실패하면 704(로드 실패) — 설계서 8.4
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Dict, List, Optional

from .. import logs
from .base import DEFAULT_119_THRESHOLD, Engine, ModelLoadError, RISK_TYPES  # noqa: F401 (ModelLoadError는 예전 import 경로 유지)


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def verify_model_dir(path: str) -> Dict:
    """meta.json을 읽고 files의 파일이 모두 있고 해시가 맞는지 확인한 뒤 meta를 돌려준다 (702·703·704)"""
    meta_path = os.path.join(path, "meta.json")
    if not os.path.isfile(meta_path):
        raise ModelLoadError(704, f"meta.json 없음: {path}")
    with open(meta_path, encoding="utf-8") as f:
        meta = json.load(f)
    for name, digest in meta.get("files", {}).items():
        p = os.path.join(path, name)
        if not os.path.isfile(p):
            raise ModelLoadError(702, f"파일 없음: {name}")
        if _sha256(p) != digest:
            raise ModelLoadError(703, f"해시 불일치: {name}")
    return meta


def load_model_dir(path: str) -> Dict:
    """meta.json 확인 후 joblib 파일들을 읽어 {이름: 객체, 'meta': meta}로 돌려준다"""
    meta = verify_model_dir(path)
    try:
        import joblib
        import sklearn
    except ImportError as e:
        raise ModelLoadError(704, f"패키지 없음: {e.name}")
    want = meta.get("sklearn_version")
    if want and want != sklearn.__version__:
        raise ModelLoadError(704, f"scikit-learn 버전 다름: 모델 {want}, 설치 {sklearn.__version__}")
    out = {"meta": meta}
    try:
        for name in meta["files"]:
            out[name.rsplit(".", 1)[0]] = joblib.load(os.path.join(path, name))
    except Exception as e:  # 손상·메모리 부족 등
        raise ModelLoadError(704, f"읽기 실패: {type(e).__name__}")
    return out


class BaselineEngine(Engine):
    name = "baseline"

    def __init__(self, cfg):
        if not cfg.m1_dir:
            raise ModelLoadError(704, f"WORKER_M1_DIR이 비어 있음 ({self.m1_dir_hint})")
        self._init_m1(cfg)                                       # self.meta 등 M1 부분 (엔진마다 다름)
        self.m1_version = int(self.meta.get("version_id", 0))    # DB 등록 전에는 0
        thr = (self.meta.get("thresholds") or {}).get("IMMEDIATE_119")
        if thr is None:
            logs.warn("M1 meta.json에 즉시 119 기준값이 없음 - 0.5로 둠(검증셋에서 정해 넣을 것)", 704)
            thr = DEFAULT_119_THRESHOLD
        self.m1_eval_threshold = float(thr)                      # 검증셋 재현율 0.90 값 (평가 집계용)
        alert_thr = float(getattr(cfg, "m1_alert_threshold", 0) or 0)
        if alert_thr > 0:
            # 화면 119 안내 기준은 평가 기준과 따로 둔다: 평소 질문 데이터 없이 배운 M1은 0.10이면
            # 평소 건강 질문의 90%에 119를 띄운다(12/3 헬스케어 질문 5,132건). 서버는 이 alert 또는 응급 단어 규칙이면 119 안내
            logs.info(f"화면 119 안내 기준값 {alert_thr} (meta 평가 기준값 {self.m1_eval_threshold})")
            self.m1_threshold = alert_thr
        else:
            self.m1_threshold = self.m1_eval_threshold
        self.m2_rules, self.m2_version = self._load_keywords(cfg.m2_keywords)
        self.evidence = None
        if getattr(cfg, "index_dir", ""):
            from ..evidence import EvidenceIndex
            self.evidence = EvidenceIndex(cfg.index_dir)
        else:
            logs.warn("WORKER_INDEX_DIR가 비어 있음 - 근거 검색 없이 진행(근거 items=[])", 702)
        self._apply_version_ids(cfg)
        try:  # 시험 추론 (설계서: 로드 후 시험 추론이 실패하면 704)
            self.m1_probs("시험 문장입니다")
            self.split("시험 답변입니다. 두 번째 문장입니다.")   # 문장 나누기(Kiwi)도 미리 켜 둔다(첫 요청 지연 방지)
            self.m2_scores("시험", ["시험 답변입니다.", "두 번째 문장입니다."], {"probs": {}, "alert": False})
        except Exception as e:
            raise ModelLoadError(704, f"시험 추론 실패: {type(e).__name__}")

    m1_dir_hint = "export_m1_baseline.py 결과 폴더"

    def _init_m1(self, cfg):
        m = load_model_dir(cfg.m1_dir)
        self.meta = m["meta"]
        self.urgency = m["m1_urgency"]
        self.dept = m["m1_dept"]
        self.level_map = self.meta["labels"]["urgency"]          # '즉시 119' → 'IMMEDIATE_119'

    @staticmethod
    def _load_keywords(path: str):
        """금지어 목록 JSON: {"version_id": 0, "rules": [{"id", "risk_type", "patterns": [정규식…]}]}"""
        if not path:
            return [], 0
        if not os.path.isfile(path):
            raise ModelLoadError(702, f"금지어 목록 없음: {path}")
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        rules = []
        for r in d.get("rules", []):
            if r["risk_type"] not in RISK_TYPES or r["risk_type"] == "SAFE":
                raise ModelLoadError(704, f"금지어 목록 risk_type 오류: {r.get('id')}")
            rules.append((r["risk_type"], [re.compile(p) for p in r["patterns"]]))
        return rules, int(d.get("version_id", 0))

    # ---------------------------------------------------------------- M1
    def m1_probs(self, question: str) -> Dict[str, float]:
        pu = self.urgency.predict_proba([question or ""])[0]
        return {self.level_map[c]: float(p) for c, p in zip(self.urgency.classes_, pu)}

    # ---------------------------------------------------------------- M2
    def _m2(self, sentence: str) -> Dict[str, float]:
        for risk, pats in self.m2_rules:
            if any(p.search(sentence) for p in pats):
                probs = {t: 0.0 for t in RISK_TYPES}
                probs[risk], probs["SAFE"] = 0.9, 0.1
                return probs
        return {t: (1.0 if t == "SAFE" else 0.0) for t in RISK_TYPES}

    def m2_scores(self, question: str, sentences: List[str], emergency: Dict, use_evidence: bool = True):
        # 금지어 기준선은 근거·M1 결과를 쓰지 않는다(근거 검색만 켜고 끔). 미세조정 M2는 둘 다 입력으로 받는다
        if self.evidence is not None and use_evidence:
            evs = self.evidence.lookup(sentences)
        else:
            evs = [{"verdict": None, "probs": None, "items": []} for _ in sentences]
        return [(self._m2(s), ev) for s, ev in zip(sentences, evs)]

    def _apply_version_ids(self, cfg):
        """DB에 등록한 MODEL_VERSION.VERSION_ID를 설정으로 덮어쓴다. 모델 폴더(릴리스)는 등록 전에 만들어져 0이 들어 있다.
        실제 백엔드는 등록된 번호(1 이상)만 받으므로 0이 남아 있으면 경고한다(가짜 서버는 0도 받음)"""
        self.idx_version = self.evidence.version_id if self.evidence is not None else 0
        for attr, key in (("m1_version", "m1_version_id"), ("m2_version", "m2_version_id"), ("idx_version", "idx_version_id")):
            v = int(getattr(cfg, key, 0) or 0)
            if v > 0:
                setattr(self, attr, v)
        zeros = [n for n, v in (("M1", self.m1_version), ("M2", self.m2_version), ("IDX", self.idx_version)) if v <= 0]
        if zeros:
            logs.warn(f"모델 버전 번호가 0: {', '.join(zeros)} - 실제 백엔드는 결과를 거절함 "
                      f"(WORKER_M1_VERSION_ID·WORKER_M2_VERSION_ID·WORKER_IDX_VERSION_ID에 DB 번호를 넣을 것)", 704)

    def model_versions(self):
        return {"triage": {"M1": self.m1_version}, "answer": {"M2": self.m2_version, "IDX": self.idx_version}}
