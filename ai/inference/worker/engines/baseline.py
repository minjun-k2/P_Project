"""v0.5 기준선 엔진.

- TRIAGE: M1 기준선(TF-IDF + 로지스틱 회귀, ai/training/export_m1_baseline.py가 만든 폴더)
- ANSWER: Kiwi 문장 나누기 + M2 금지어 목록(있으면) / M3는 아직 없음(BM25 연결은 임경섭 결과가 나오면)

모델 폴더는 meta.json의 파일 해시와 scikit-learn 버전을 확인한 뒤 읽는다.
  해시가 다르면 703(무결성 오류), 버전이 다르거나 읽기·시험 추론이 실패하면 704(로드 실패) — 설계서 8.4
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Dict, List, Optional

from ..sentences import split
from .base import Engine, RISK_TYPES


class ModelLoadError(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code = code


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def load_model_dir(path: str) -> Dict:
    """meta.json 확인 후 joblib 파일들을 읽어 {이름: 객체, 'meta': meta}로 돌려준다"""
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
            raise ModelLoadError(704, "WORKER_M1_DIR이 비어 있음 (export_m1_baseline.py 결과 폴더)")
        m = load_model_dir(cfg.m1_dir)
        self.meta = m["meta"]
        self.urgency = m["m1_urgency"]
        self.dept = m["m1_dept"]
        self.level_map = self.meta["labels"]["urgency"]          # '즉시 119' → 'IMMEDIATE_119'
        self.m1_version = int(self.meta.get("version_id", 0))    # DB 등록 전에는 0
        self.m2_rules, self.m2_version = self._load_keywords(cfg.m2_keywords)
        try:  # 시험 추론 (설계서: 로드 후 시험 추론이 실패하면 704)
            self.triage("시험 문장입니다")
            self.check_answer("시험", "시험 답변입니다. 두 번째 문장입니다.")
        except Exception as e:
            raise ModelLoadError(704, f"시험 추론 실패: {type(e).__name__}")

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
    def triage(self, question: str) -> Dict:
        q = [question or ""]
        pu = self.urgency.predict_proba(q)[0]
        scores = {self.level_map[c]: round(float(p), 4) for c, p in zip(self.urgency.classes_, pu)}
        level = max(scores, key=scores.get)
        pd_ = self.dept.predict_proba(q)[0]
        order = pd_.argsort()[::-1][:3]
        top3 = [{"name": str(self.dept.classes_[i]), "score": round(float(pd_[i]), 4)} for i in order]
        return {"triage": {"level": level, "scores": scores, "department": top3[0]["name"], "department_top3": top3},
                "model_versions": {"M1": self.m1_version}}

    # ---------------------------------------------------------------- M2·M3
    def _m2(self, sentence: str):
        for risk, pats in self.m2_rules:
            if any(p.search(sentence) for p in pats):
                return risk, 1.0
        return "SAFE", 0.0

    def check_answer(self, question: str, answer: str, max_sentences: int = 20) -> Dict:
        spans = split(answer)
        used = spans[:max_sentences]
        sents: List[Dict] = []
        for sp in used:
            risk, score = self._m2(sp.text)
            sents.append({"index": sp.index, "start": sp.start, "end": sp.end,
                          "risk_type": risk, "risk_score": score,
                          # M3(BM25 근거 검색·판정)는 아직 없음 → 주장 문장 판정 없이 넘긴다
                          "is_claim": False, "m3_verdict": None, "probs": None, "evidences": []})
        return {"truncated": len(spans) > max_sentences, "n_sentences": len(spans), "sentences": sents,
                "model_versions": {"M2": self.m2_version, "M3": 0, "IDX": 0}}
