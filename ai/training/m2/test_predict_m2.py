"""predict_m2.py 시험: 근거 검색 → 입력 맞추기 → M2 통과 → compare_gpt --team_preds 표. 지어낸 문장 · 가짜 모델만 쓴다.
변환 폴더(int8 ONNX · 서비스 판정) 시험은 test_export_m2_onnx의 아주 작은 M2 폴더를 쓴다(onnx · onnxruntime · tokenizers 필요).

실행: 저장소 루트에서  python -m pytest -q ai/training/m2/test_predict_m2.py
"""
import sys
from pathlib import Path

import numpy as np
import pytest

torch = pytest.importorskip("torch")
sys.path.insert(0, str(Path(__file__).resolve().parent))  # ai/training/m2
from m2_evidence import M2InputBuilder  # noqa: E402
import predict_m2  # noqa: E402
from predict_m2 import RISK_API, VERDICT_API, M2Predictor, OnnxM2Predictor, is_export_dir, summary, to_frame  # noqa: E402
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


# ---------------------------------------------------------------- 변환 폴더 (서비스와 같은 판정)
from test_export_m2_onnx import QUESTIONS, SENTENCES, exported, need  # noqa: E402, F401


@need
def test_export_dir_is_detected(exported, tmp_path):  # noqa: F811
    assert is_export_dir(exported["out"]) and not is_export_dir(exported["src"]) and not is_export_dir(tmp_path)


@need
def test_onnx_predictor_uses_service_judgement(exported):  # noqa: F811
    import analyze_m2_errors as az

    p = OnnxM2Predictor(exported["out"], FakeSearcher())
    qs, ss = [QUESTIONS[0], QUESTIONS[1]], [SENTENCES[0][0], "아스피린은 그냥 끊으세요"]
    out = p.predict_batch(qs, ss, ["M1 즉시 119 90% · 빠른 진료 5% · 일반 5%", ""])
    probs = np.stack([o.risk_probs for o in out])
    top, flagged, shown = az.judge(probs, p.thresholds)                       # 틀린 문제 분석 · 워커와 같은 판정
    assert [o.pred_label for o in out] == shown.tolist() and [o.flagged for o in out] == flagged.tolist()
    assert [o.pred_argmax for o in out] == top.tolist()
    assert out[0].evidence_ids == [] and out[1].evidence_ids == ["E-0000001"]  # 기준 미만 근거는 버림
    assert all(o.latency_ms > 0 and abs(o.risk_probs.sum() - 1) < 1e-5 for o in out)
    df = to_frame(["T-1", "T-2"], out)
    assert {"pred_argmax", "flagged"} <= set(df.columns)
    assert not any(df[c].astype(str).str.contains("아스피린").any() for c in df.columns)   # 원문 없음


@need
def test_main_with_export_dir(exported, tmp_path, monkeypatch):  # noqa: F811
    import json

    out = tmp_path / "preds.parquet"
    monkeypatch.setattr(sys, "argv", ["predict_m2.py", "--model_dir", str(exported["out"]), "--smoke", "--no_evidence",
                                      "--threads", "1", "--out", str(out)])
    predict_m2.main()
    meta = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
    assert meta["kind"].startswith("export") and meta["thresholds"] == exported["meta"]["thresholds"]
    assert meta["model_sha256"] == exported["meta"]["files"]["model.onnx"] and meta["n"] == 5
