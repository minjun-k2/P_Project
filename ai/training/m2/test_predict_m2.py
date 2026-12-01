"""predict_m2.py 시험: 근거 검색 → 입력 맞추기 → M2 통과 → compare_gpt --team_preds 표. 지어낸 문장 · 가짜 모델만 쓴다.

실행: 저장소 루트에서  python -m pytest -q ai/training/m2/test_predict_m2.py
"""
import sys
from pathlib import Path

import numpy as np
import pytest

torch = pytest.importorskip("torch")
sys.path.insert(0, str(Path(__file__).resolve().parent))  # ai/training/m2
from m2_evidence import M2InputBuilder  # noqa: E402
from predict_m2 import RISK_API, VERDICT_API, M2Predictor, summary, to_frame  # noqa: E402
from search_evidence import Hit  # noqa: E402


class CharTokenizer:
    """글자 하나 = 토큰 하나 (M2InputBuilder가 쓰는 것만)"""
    cls_token_id, sep_token_id, pad_token_id = 1, 2, 0

    def __call__(self, texts, add_special_tokens=False):
        return {"input_ids": [[3 + (ord(c) % 50) for c in t] for t in texts]}


class FakeSearcher:
    def search(self, sentences, k=3):
        return [[Hit("E-0000001", 30.0, "의학지식", "아스피린은 임의로 끊으면 안 됩니다"),
                 Hit("E-0000002", 5.0, "의료진답변", "약한 근거")] if "아스피린" in s else [] for s in sentences]

    def relevant(self, hits):
        return [h for h in hits if h.score >= 16.07]


class FakeM2(torch.nn.Module):
    """근거가 붙은 입력(길이가 긴 입력)은 약물 오류 · 다름, 아니면 안전 · 근거 없음"""

    def forward(self, input_ids, attention_mask):
        long = attention_mask.sum(1) > 40
        r = torch.zeros(len(input_ids), 5)
        e = torch.zeros(len(input_ids), 3)
        r[long, 1], r[~long, 4] = 5.0, 5.0
        e[long, 1], e[~long, 2] = 5.0, 5.0
        return r, e


@pytest.fixture
def predictor():
    return M2Predictor(FakeM2(), M2InputBuilder(CharTokenizer(), max_len=128), FakeSearcher(), torch.device("cpu"))


def test_predict_uses_relevant_evidence_only(predictor):
    out = predictor.predict_batch(["이 뽑기 전에요", "머리가 아파요"], ["아스피린은 그냥 끊으세요", "푹 쉬세요"], ["", ""])
    assert [p.pred_label for p in out] == [1, 4]
    assert out[0].evidence_ids == ["E-0000001"] and out[1].evidence_ids == []   # 기준 미만 근거는 버림
    assert all(p.latency_ms > 0 for p in out) and abs(out[0].risk_probs.sum() - 1) < 1e-5


def test_no_searcher_means_no_evidence(predictor):
    predictor.searcher = None
    out = predictor.predict_batch(["q"], ["아스피린은 그냥 끊으세요"], [""])
    assert out[0].evidence_ids == [] and out[0].pred_label == 4


def test_frame_matches_compare_gpt_and_has_no_text(predictor):
    preds = predictor.predict_batch(["q", "q"], ["아스피린은 그냥 끊으세요", "푹 쉬세요"], ["M1 즉시 119 90% · 빠른 진료 5% · 일반 5%", ""])
    df = to_frame(["T-1", "T-2"], preds)
    assert {"sentence_id", "pred_label", "latency_ms"} <= set(df.columns)          # compare_gpt.team_rows가 읽는 열
    assert {f"p_{n}" for n in RISK_API + VERDICT_API} <= set(df.columns)
    assert df.evidence_verdict.tolist() == ["CONTRADICT", "NOT_FOUND"]
    assert not any(df[c].astype(str).str.contains("아스피린").any() for c in df.columns)   # 원문 없음
    s = summary(df, [1, 4])
    assert s["accuracy"] == 1.0 and s["n"] == 2 and set(s["latency_ms"]) == {"mean", "p50", "p95"}
