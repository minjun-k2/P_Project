"""BM25 근거 검색 연결 (내부 API 초안 11/27판 4-2절 evidence).

임경섭의 ai/training/m2/search_evidence.py(EvidenceSearcher)를 그대로 불러 쓴다. 워커·M2 학습 데이터·GPT 비교가 같은
검색 코드를 써야 학습 때와 서비스 때 근거가 같기 때문이다. 색인 폴더는 search_evidence.py build가 만든 것
(data/index/m2/evidence-<버전>/, 원문 포함이라 커밋 금지 → Cloud Storage).

- 문장마다 상위 k개(기본 3, 의학지식 1자리 먼저)를 찾고, 근거 없음 기준(색인 meta.json의 no_evidence_score) 이상만 남긴다
- 남은 근거가 없으면 verdict=NOT_FOUND. 있으면 verdict는 판정 모델(v0.8 M2 근거 일치 보조 헤드)이 정하고, 그 전엔 null
- 색인 문제는 워커 모델 폴더와 같은 코드: 702 파일 없음 · 703 해시 다름 · 704 버전 다름·읽기 실패
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

from .engines.base import ModelLoadError

M3_DIR = Path(__file__).resolve().parents[2] / "training" / "m2"


class EvidenceIndex:
    def __init__(self, index_dir: str, k: int = 3):
        if str(M3_DIR) not in sys.path:
            sys.path.insert(0, str(M3_DIR))
        try:
            from search_evidence import EvidenceSearcher, IndexLoadError
        except ImportError as e:
            raise ModelLoadError(704, f"근거 검색 코드를 못 불러옴({M3_DIR}): {e}")
        try:
            self.searcher = EvidenceSearcher.load(Path(index_dir))
        except IndexLoadError as e:
            raise ModelLoadError(e.code, f"근거 색인: {e}")
        self.k = k
        self.meta = self.searcher.meta
        self.version_id = int(self.meta.get("version_id", 0))   # DB 등록 전에는 0
        self.no_evidence_score = self.searcher.no_evidence_score

    def lookup(self, sentences: Sequence[str]) -> List[Dict]:
        """문장마다 {"verdict": None|"NOT_FOUND", "probs": None, "items": [{"evidence_id", "score"}]}"""
        return self.lookup_texts(sentences)[0]

    def lookup_texts(self, sentences: Sequence[str]) -> Tuple[List[Dict], List[List[str]]]:
        """lookup과 같고, M2 입력에 넣을 근거 원문(점수 순)도 함께 돌려준다. 원문은 서버로 올리지 않는다"""
        if not sentences:
            return [], []
        out, texts = [], []
        for hits in self.searcher.search(list(sentences), k=self.k):
            good = self.searcher.relevant(hits)
            out.append({"verdict": None if good else "NOT_FOUND", "probs": None,
                        "items": [{"evidence_id": str(h.evidence_id), "score": round(float(h.score), 3)} for h in good]})
            texts.append([str(h.text) for h in good])
        return out, texts
