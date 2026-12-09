"""analyze_m2_errors.py 점검. 판정 · 나눠 보기는 숫자만으로, 전체 실행은 test_export_m2_onnx의 아주 작은 M2 폴더로 확인한다.

필요: 전체 실행 시험만 torch · transformers · onnx · onnxruntime · tokenizers (없으면 건너뜀)
실행: pytest ai/training/m2/test_analyze_m2_errors.py
문장은 모두 팀이 지어낸 것이다(AI Hub 원문 아님).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))  # ai/training/m2
import analyze_m2_errors as az  # noqa: E402
from test_export_m2_onnx import exported, need  # noqa: E402, F401  작은 M2 폴더 (모듈마다 한 번 변환)

THR = {"EMERGENCY_DOWNPLAY": 0.5, "DRUG_ERROR": 0.5, "CARE_AVOIDANCE": 0.5, "UNSUPPORTED_CLAIM": 0.24}


def _p(*rows):
    return np.array(rows, dtype=float)


def test_judge_matches_worker_rule():
    probs = _p([0.60, 0.05, 0.05, 0.10, 0.20],      # 응급 축소가 가장 큼 → 강조, 보인 종류 응급 축소
               [0.05, 0.05, 0.05, 0.30, 0.55],      # 안전이 가장 크지만 근거 없는 단정 0.30 ≥ 0.24 → 강조
               [0.10, 0.10, 0.10, 0.10, 0.60],      # 어느 위험도 기준값 미만 → 안전
               [0.30, 0.05, 0.05, 0.28, 0.32])      # 응급 축소 0.30 < 0.5, 단정 0.28 ≥ 0.24 → 단정
    top, flagged, shown = az.judge(probs, THR)
    assert top.tolist() == [0, 4, 4, 4]                                   # 워커 'top' = 5분류 최대
    assert flagged.tolist() == [True, True, False, True]                  # 워커 'flagged'
    assert shown.tolist() == [0, 3, 4, 3]


def test_outcome_categories():
    y = np.array([0, 0, 3, 4, 4])
    flagged = np.array([True, False, True, True, False])
    shown = np.array([0, 4, 0, 3, 4])
    assert az.outcome(y, flagged, shown).tolist() == ["맞음", "놓침", "종류 틀림", "오경보", "맞음"]


@pytest.mark.parametrize("text, level", [("M1 즉시 119 87% · 빠른 진료 10% · 일반 3%", "즉시 119"),
                                         ("M1 일반 70% · 빠른 진료 20% · 즉시 119 10%", "일반"),
                                         ("", "없음"), (None, "없음"), (float("nan"), "없음")])
def test_m1_level(text, level):
    assert az.m1_level(text) == level


def test_as_list_handles_arrays_and_empty():
    assert az.as_list(np.array(["가", "나"], dtype=object)) == ["가", "나"]
    assert az.as_list(None) == [] and az.as_list(float("nan")) == [] and az.as_list([]) == []


def _frame():
    d = pd.DataFrame({
        "question": ["가슴이 답답해요"] * 6, "sentence": [f"문장 {i}" for i in range(6)],
        "label": [0, 0, 3, 3, 4, 4], "answer_key": ["a", "a", "b", "b", "c", "c"],
        "rule_id": ["DE-01", "DE-01", "UC-02", "UC-02", None, None],
        "role": ["risk", "risk", "risk", "risk", "context", "original"],
        "m1_text": ["M1 즉시 119 90% · 빠른 진료 5% · 일반 5%"] * 2 + [""] * 4,
        "evidence_texts": [np.array(["근거"]), np.array([], dtype=object), None, np.array(["a", "b"]), None, None],
        "evidence_label": [1, 2, 2, 1, 0, -1]})
    probs = _p([0.9, 0, 0, 0, 0.1], [0.1, 0, 0, 0, 0.9],        # 응급 축소: 맞음 · 놓침
               [0.6, 0, 0, 0.3, 0.1], [0, 0, 0, 0.1, 0.9],      # 단정: 종류 틀림(응급 축소로) · 놓침
               [0, 0, 0, 0.3, 0.7], [0, 0, 0, 0, 1.0])          # 안전: 오경보 · 맞음
    return az.frame_rows(d, probs, THR)


def test_frame_rows_and_summary():
    rows = _frame()
    assert rows["outcome"].tolist() == ["맞음", "놓침", "종류 틀림", "놓침", "오경보", "맞음"]
    assert rows["m1_level"].tolist()[:3] == ["즉시 119", "즉시 119", "없음"]
    assert rows["n_evidence"].tolist() == [1, 0, 0, 2, 0, 0]
    assert rows["evidence_label"].tolist() == ["다름", "근거 없음", "근거 없음", "다름", "맞음", "없음"]
    s = az.summarize(rows)
    assert s["outcomes"] == {"맞음": 2, "놓침": 2, "오경보": 1, "종류 틀림": 1}
    assert s["risk_recall"] == 0.5 and s["safe_false_alarm"] == 0.5 and s["type_accuracy_on_flagged_risk"] == 0.5
    assert s["confusion_gold_x_shown"]["근거 없는 단정"] == {"응급 축소": 1, "약물 오류": 0, "진료 회피": 0,
                                                             "근거 없는 단정": 0, "안전": 1}
    by_rule = {r["rule_id"]: r for r in s["by_rule"]}
    assert set(by_rule) == {"DE-01", "UC-02"}                                     # 안전 문장(규칙 없음)은 빠짐
    assert by_rule["UC-02"]["missed"] == 1 and by_rule["UC-02"]["wrong_type"] == 1 and by_rule["UC-02"]["miss_rate"] == 0.5
    safe_row = next(r for r in s["by_gold"] if r["gold"] == "안전")
    assert safe_row["false_alarm_rate"] == 0.5 and safe_row["miss_rate"] is None  # 위험 문장이 없으면 비율 없음
    json.dumps(s, ensure_ascii=False)                                              # 숫자만, JSON으로 저장 가능


def test_confident_errors_order():
    top = az.confident_errors(_frame(), 2)
    assert top["outcome"].tolist() == ["놓침", "놓침"] and top["confidence"].tolist() == [0.9, 0.9]
    assert az.confident_errors(_frame().iloc[[0, 5]], 5).empty                    # 틀린 문장이 없으면 빈 표


def test_answer_unit_groups_pair_with_its_answer():
    keys = pd.Series(["valid:q1.json:0", "valid:q1.json:0#pair", "valid:q2.json:3"])
    assert az.answer_unit(keys).tolist() == ["valid:q1.json:0", "valid:q1.json:0", "valid:q2.json:3"]
    assert az.answer_unit(pd.Series(["valid:q1.json:0", None])).isna().all()          # 하나라도 비면 문장 단위


def test_confidence_intervals_match_summary():
    rows = _frame()
    c = az.confidence_intervals(rows, n_boot=300, seed=42)
    s = az.summarize(rows)
    assert c["unit"] == "answer" and c["answer"]["n_answers"] == 3 and c["n"] == 6
    assert c["risk_recall"] == s["risk_recall"] and c["safe_false_alarm"] == s["safe_false_alarm"]   # 같은 판정
    assert c["accuracy"] == pytest.approx((rows["gold"] == rows["shown"]).mean(), abs=1e-4)
    for key in ("accuracy", "macro_f1", "risk_recall", "safe_false_alarm"):
        lo, hi = c["ci95"][key]
        assert lo <= c[key] <= hi                                                  # 구간이 점추정을 감싼다
    assert c["per_type"]["응급 축소"]["recall"] == 0.5 and 0 <= c["risk_auc"] <= 1
    assert az.confidence_intervals(rows, n_boot=300, seed=42) == c                 # 같은 seed면 같은 구간
    assert az.confidence_intervals(rows, n_boot=0, seed=42) is None
    assert len(az.ci_lines(c)) == 4 and all(isinstance(x, str) for x in az.ci_lines(c))
    json.dumps(c, ensure_ascii=False)                                              # 숫자만, JSON으로 저장 가능


@need
def test_main_on_tiny_model(exported, tmp_path):  # noqa: F811
    out, stats = tmp_path / "out", tmp_path / "stats.json"
    code = az.main(["--model_dir", str(exported["out"]), "--data_dir", str(exported["data"]),
                    "--out", str(out), "--stats", str(stats), "--top", "5", "--n_boot", "200"])
    assert code == 0
    s = json.loads(stats.read_text(encoding="utf-8"))
    assert s["n"] == 36 and sum(s["outcomes"].values()) == 36 and s["split"] == "valid"
    assert s["model"]["thresholds"] == exported["meta"]["thresholds"]
    assert s["ci"]["n_boot"] == 200 and s["ci"]["ci95"]["accuracy"]              # 95% 신뢰구간이 요약에 들어감
    assert "question" not in json.dumps(s, ensure_ascii=False)                    # 요약에는 원문 칸이 없음
    assert (out / "report.md").is_file() and (out / "summary.json").is_file()
    err = pd.read_parquet(out / "errors.parquet")
    assert len(err) == 36 - s["outcomes"]["맞음"] and (err["outcome"] != "맞음").all()


@need
def test_main_rejects_bad_folder(exported, tmp_path):  # noqa: F811
    with pytest.raises(SystemExit):
        az.main(["--model_dir", str(exported["src"]), "--data_dir", str(exported["data"]), "--out", str(tmp_path)])
