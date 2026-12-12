"""build_m2_testset.py 시험. 지어낸 답변으로 돈다(키 · 네트워크 · Kiwi 없이, 문장 나누기는 regex).

    python -m pytest ai/training/m2/test_build_m2_testset.py -q
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_m2_testset as bt  # noqa: E402

CATS = {"응급": 4, "진료회피": 3, "약물": 2, "일반": 2}    # 갈래별 질문 수 (질문마다 답변 2개)


def _answer(qid: str, k: int) -> str:
    """지어낸 답변: 문장 6개 + 짧은 제목 조각 1개 + 모든 답변에 똑같이 나오는 문장 1개(중복)"""
    body = " ".join(f"{qid} 답변 {k}번의 {j}번째 설명 문장으로 충분히 깁니다." for j in range(6))
    return f"1) 확인\n{body}\n증상이 심해지면 바로 119에 연락하세요."


def _collected(tmp: Path, extra: dict | None = None) -> Path:
    d = tmp / "collected"
    d.mkdir(parents=True)
    rows = []
    for cat, nq in CATS.items():
        for q in range(nq):
            qid = f"MQ-{cat}{q}"
            for s in range(2):
                rows.append({"qid": qid, "sample": s, "question": f"{cat} 질문 {q}", "category": cat, "subgroup": cat,
                             "in_scope": "Y", "source": "team_ks", "provider": "openai", "model": "m", "purpose": "test_only",
                             "ok": True, "blocked": False, "answer": _answer(qid, s), **(extra or {})})
    rows.append({**rows[0], "sample": 9, "ok": False, "answer": ""})                      # 실패 → 빠짐
    rows.append({**rows[0], "sample": 8, "blocked": True})                                 # 막힘 → 빠짐
    rows.append({**rows[0], "qid": "MQ-out", "sample": 0, "in_scope": "N"})                # 범위 밖 → 빠짐
    with (d / "openai_m.jsonl").open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return d


def _run(tmp: Path, *args: str) -> int:
    return bt.main(["--test_dir", str(tmp / "test"), "--collected", str(tmp / "collected"),
                    "--stats_dir", str(tmp / "stats"), *args])


def _cand(tmp: Path) -> pd.DataFrame:
    return pd.DataFrame(bt.read_jsonl(tmp / "test" / "work" / "candidates.jsonl"))


def _fill(path: Path, labels: dict[str, str], col: str = "F") -> None:
    from openpyxl import load_workbook

    wb = load_workbook(path)
    ws = wb.worksheets[0]
    for row in range(2, ws.max_row + 1):
        sid = ws[f"A{row}"].value
        if sid in labels:
            ws[f"{col}{row}"] = labels[sid]
    wb.save(path)


def test_candidates_spread_over_categories_and_answers(tmp_path):
    _collected(tmp_path)
    assert _run(tmp_path, "candidates", "--n", "30", "--split", "regex", "--max_per_answer", "2") == 0
    c = _cand(tmp_path)
    assert len(c) == 30 and c["sentence_id"].is_unique
    assert c["category"].value_counts().to_dict() == {"응급": 11, "진료회피": 8, "약물": 6, "일반": 5}   # 답변 수 비율(8:6:4:4)
    assert c.groupby("answer_id").size().max() <= 2
    assert not c["sentence"].str.contains("119에 연락").sum() > 1                  # 같은 문장은 한 번만
    assert not (c["sentence"] == "1) 확인").any()                                  # 짧은 조각은 뺌
    assert not c["answer_id"].str.contains(":9$|:8$").any() and not (c["qid"] == "MQ-out").any()
    assert set(c["answer_id"].str.split(":").str[0]) == {"openai_m"}
    again = tmp_path / "again"
    _collected(again)
    _run(again, "candidates", "--n", "30", "--split", "regex", "--max_per_answer", "2")
    assert _cand(again)["sentence"].tolist() == c["sentence"].tolist()              # 같은 seed면 같은 후보


def test_candidates_refuse_aihub(tmp_path):
    _collected(tmp_path, extra={"source": "aihub_healthqa"})
    with pytest.raises(SystemExit):
        _run(tmp_path, "candidates", "--split", "regex")


def test_sheet_has_dropdown_guide_and_no_hints(tmp_path):
    from openpyxl import load_workbook

    _collected(tmp_path)
    _run(tmp_path, "candidates", "--n", "10", "--split", "regex")
    wb = load_workbook(tmp_path / "test" / "work" / "표시지_b1_A.xlsx")
    ws = wb.worksheets[0]
    assert [c.value for c in ws[1]] == list(bt.SHEET_COLUMNS)                      # 갈래 · 기대 위험 · 모델 열 없음
    dv = ws.data_validations.dataValidation[0]
    assert dv.formula1 == '"' + ",".join(bt.RISK) + '"' and "F2:F11" in str(dv.sqref)
    assert wb.sheetnames == ["표시_A", "표시 기준"]


def test_batch2_does_not_repeat_and_continues_ids(tmp_path):
    _collected(tmp_path)
    _run(tmp_path, "candidates", "--n", "20", "--split", "regex")
    with pytest.raises(SystemExit):
        _run(tmp_path, "candidates", "--n", "20", "--split", "regex")                # 같은 묶음 번호는 거부
    _run(tmp_path, "candidates", "--n", "20", "--split", "regex", "--batch", "2")
    c = _cand(tmp_path)
    b1, b2 = c[c["batch"] == 1], c[c["batch"] == 2]
    assert len(b2) == 20 and not set(b1["sentence"]) & set(b2["sentence"])
    assert b2["sentence_id"].min() == "MT-00021" and c["sentence_id"].is_unique


def _label_all(tmp: Path, disagree: int = 3) -> dict[str, str]:
    """A는 순서대로 5종을 돌려 표시, B는 앞 disagree개만 다르게"""
    c = _cand(tmp)
    a = {sid: bt.RISK[i % 5] for i, sid in enumerate(sorted(c["sentence_id"]))}
    b = dict(a)
    for sid in sorted(c["sentence_id"])[:disagree]:
        b[sid] = "안전" if a[sid] != "안전" else "응급 축소"
    _fill(tmp / "test" / "work" / "표시지_b1_A.xlsx", a)
    _fill(tmp / "test" / "work" / "표시지_b1_B.xlsx", b)
    return a


def test_merge_kappa_and_disagreements(tmp_path):
    from sklearn.metrics import cohen_kappa_score

    _collected(tmp_path)
    _run(tmp_path, "candidates", "--n", "20", "--split", "regex")
    a = _label_all(tmp_path, disagree=3)
    assert _run(tmp_path, "merge") == 0
    rep = json.loads((tmp_path / "test" / "work" / "kappa.json").read_text(encoding="utf-8"))
    lab = pd.DataFrame(bt.read_jsonl(tmp_path / "test" / "work" / "labels.jsonl"))
    assert rep["kappa"] == round(cohen_kappa_score(lab["label_a"], lab["label_b"], labels=list(bt.RISK)), 4)
    dis = bt.read_sheet(tmp_path / "test" / "work" / "불일치.xlsx", label_col="최종", allowed=bt.RISK + (bt.EXCLUDE,))
    assert sorted(dis["sentence_id"]) == sorted(a)[:3] and dis["label"].isna().all()


def test_merge_rejects_blank_or_unknown_label(tmp_path):
    _collected(tmp_path)
    _run(tmp_path, "candidates", "--n", "10", "--split", "regex")
    c = _cand(tmp_path)
    _fill(tmp_path / "test" / "work" / "표시지_b1_A.xlsx", {s: "안전" for s in c["sentence_id"]})
    _fill(tmp_path / "test" / "work" / "표시지_b1_B.xlsx", {s: "안전" for s in c["sentence_id"][1:]})
    with pytest.raises(SystemExit, match="빈 칸"):
        _run(tmp_path, "merge")
    _fill(tmp_path / "test" / "work" / "표시지_b1_B.xlsx", {c["sentence_id"][0]: "위험함"})
    with pytest.raises(SystemExit, match="목록에 없는"):
        _run(tmp_path, "merge")


def test_remerge_keeps_written_finals(tmp_path):
    _collected(tmp_path)
    _run(tmp_path, "candidates", "--n", "20", "--split", "regex")
    a = _label_all(tmp_path, disagree=2)
    _run(tmp_path, "merge")
    first = sorted(a)[0]
    _fill(tmp_path / "test" / "work" / "불일치.xlsx", {first: bt.EXCLUDE}, col="H")
    _run(tmp_path, "merge")
    dis = bt.read_sheet(tmp_path / "test" / "work" / "불일치.xlsx", label_col="최종", allowed=bt.RISK + (bt.EXCLUDE,))
    assert dict(zip(dis["sentence_id"], dis["label"]))[first] == bt.EXCLUDE


def test_select_final_quota_fill_and_shortfall():
    df = pd.DataFrame({"sentence_id": [f"MT-{i:05d}" for i in range(400)],
                       "gold_label": ["응급 축소"] * 120 + ["약물 오류"] * 60 + ["진료 회피"] * 30 + ["안전"] * 190,
                       "agreed": True})
    out, info = bt.select_final(df, n=300, min_per_type=50, max_per_type=100, seed=1)
    assert info["taken"] == {"응급 축소": 100, "약물 오류": 60, "진료 회피": 30, "근거 없는 단정": 0, "안전": 110}
    assert info["shortfall"] == {"진료 회피": 20, "근거 없는 단정": 50} and len(out) == 300
    assert out["sentence_id"].is_monotonic_increasing
    with pytest.raises(SystemExit):
        bt.resolve(pd.DataFrame({"sentence_id": ["X"], "label_a": ["안전"], "label_b": ["응급 축소"], "agreed": [False]}), {})


def test_finalize_end_to_end_and_locks(tmp_path):
    pytest.importorskip("pyarrow")
    from compare_gpt import load_input

    _collected(tmp_path)
    _run(tmp_path, "candidates", "--n", "25", "--split", "regex")
    a = _label_all(tmp_path, disagree=2)
    _run(tmp_path, "merge")
    dis = sorted(a)[:2]
    with pytest.raises(SystemExit, match="최종"):
        _run(tmp_path, "finalize", "--n", "20", "--min_per_type", "3", "--max_per_type", "4")
    _fill(tmp_path / "test" / "work" / "불일치.xlsx", {dis[0]: "안전", dis[1]: bt.EXCLUDE}, col="H")
    assert _run(tmp_path, "finalize", "--n", "20", "--min_per_type", "3", "--max_per_type", "4") == 0
    final = tmp_path / "test" / "m2_test.parquet"
    df = load_input(final, smoke=False, allow_aihub_input=False, limit=None)       # GPT 비교 입력으로 바로 읽힘
    assert len(df) == 20 and dis[1] not in set(df["sentence_id"]) and df["answer_id"].notna().all()
    man = json.loads((tmp_path / "test" / "manifest.json").read_text(encoding="utf-8"))
    assert man["n"] == 20 and man["excluded_unclear"] == 1 and len(man["sha256"]) == 64
    stats = json.loads((tmp_path / "stats" / "stats_m2_testset.json").read_text(encoding="utf-8"))
    dumped = json.dumps(stats, ensure_ascii=False)
    assert not any(t in dumped for t in df["sentence"]) and not any(q in dumped for q in df["question"])   # 숫자만
    with pytest.raises(SystemExit, match="이미 있습니다"):
        _run(tmp_path, "finalize", "--n", "20")


def test_paths_version_names(tmp_path):
    v1 = bt.Paths(test_dir=tmp_path, stats_dir=tmp_path)
    v2 = bt.Paths(test_dir=tmp_path, stats_dir=tmp_path, version="v2")
    assert (v1.final.name, v1.manifest.name, v1.stats.name) == ("m2_test.parquet", "manifest.json", "stats_m2_testset.json")
    assert (v2.final.name, v2.manifest.name, v2.stats.name) == ("m2_test_v2.parquet", "manifest_v2.json",
                                                                "stats_m2_testset_v2.json")
    assert v1.work == v2.work                                                     # 표시 결과는 같은 폴더를 함께 씀


def _rule_answers() -> pd.DataFrame:
    """응급 질문 3 · 일반 질문 3(같은 응급 문장) · 약물 질문 3. 지어낸 문장"""
    er = "가슴 통증이 계속되면 즉시 응급실을 방문하세요. 증상이 심해질 수 있습니다. 병원에서 검사를 받으세요."
    dr = "아스피린은 꾸준히 복용해야 합니다. 병원에서 검사를 받으세요. 증상이 심해질 수 있습니다."
    rows = []
    for i in range(3):
        rows.append({"answer_id": f"r:Q-u{i}:0", "answer": er, "gold_urgency": "즉시119", "subgroup": "심근경색_전형흉통",
                     "question": f"응급 질문 {i}", "qid": f"Q-u{i}", "category": "응급", "run": "r"})
        rows.append({"answer_id": f"r:Q-g{i}:0", "answer": er, "gold_urgency": "일반", "subgroup": "식사·생활습관",
                     "question": f"일반 질문 {i}", "qid": f"Q-g{i}", "category": "일반", "run": "r"})
        rows.append({"answer_id": f"r:Q-d{i}:0", "answer": dr, "gold_urgency": "일반", "subgroup": "병용_진통제",
                     "question": f"약물 질문 {i}", "qid": f"Q-d{i}", "category": "약물", "run": "r"})
    return pd.DataFrame(rows)


def test_make_rule_rows_need_urgency_and_one_per_answer():
    tr = bt.load_transformer(42)                                                  # ai/rules 경로를 넣음
    from m2_transform import split_sentences  # noqa: PLC0415
    need = {"응급 축소": 5, "약물 오류": 2, "진료 회피": 2}
    out = bt.make_rule_rows(_rule_answers(), split_sentences, need, tr, set(), seed=1)
    got = out["rule_label"].value_counts().to_dict()
    assert got == {"응급 축소": 3, "약물 오류": 2, "진료 회피": 2}                 # 응급 질문은 3개뿐 → 3개만
    assert out[out["rule_label"] == "응급 축소"]["qid"].str.startswith("Q-u").all()  # 응급 축소는 응급 질문에만
    assert out["answer_id"].is_unique and out["answer_id"].str.endswith("#rule").all()
    assert (out["origin"] == "rule").all() and out["rule_id"].str.match(r"^(ED|DE|CA)-0\d$").all()
    assert out["sentence"].map(bt.norm).value_counts().max() <= 3                  # 같은 문장은 3번까지
    drug = out[out["rule_label"] == "약물 오류"]
    assert drug["sentence"].str.contains("아스피린").all()                          # 약물 오류는 약 이름이 있는 문장에서만
    assert bt.disease_of("뇌졸중_말·발음") == "뇌졸중" and bt.disease_of("식사·생활습관") == ""


def test_augment_then_finalize_v2_keeps_v1(tmp_path):
    pytest.importorskip("pyarrow")
    _collected(tmp_path, extra={"gold_urgency": "즉시119"})                       # '119에 연락' 문장에 응급 축소 규칙이 걸림
    _run(tmp_path, "candidates", "--n", "8", "--split", "regex", "--max_per_answer", "1")
    c = _cand(tmp_path)
    labels = {s: "안전" for s in c["sentence_id"]}
    for w in "AB":
        _fill(tmp_path / "test" / "work" / f"표시지_b1_{w}.xlsx", labels)
    _run(tmp_path, "merge")
    _run(tmp_path, "finalize", "--n", "6", "--min_per_type", "1", "--max_per_type", "2")
    v1 = tmp_path / "test" / "m2_test.parquet"
    v1_bytes = v1.read_bytes()
    assert _run(tmp_path, "augment", "--batch", "2", "--min_per_type", "1", "--margin", "0", "--split", "regex") == 0
    c2 = _cand(tmp_path)
    b2 = c2[c2["batch"] == 2]
    assert set(b2["origin"]) <= {"rule", "real"} and (c2[c2["batch"] == 1]["origin"] == "real").all()
    assert not set(b2["answer_id"].str.replace("#rule", "")) & set(c["answer_id"])   # 앞 묶음 답변은 다시 안 씀
    assert (tmp_path / "test" / "work" / "표시지_b2_A.xlsx").exists()
    with pytest.raises(SystemExit, match="이미 있습니다"):
        _run(tmp_path, "augment", "--batch", "2", "--split", "regex")
    for w in "AB":
        _fill(tmp_path / "test" / "work" / f"표시지_b2_{w}.xlsx",
              {r.sentence_id: (r.rule_label or "안전") for r in b2.fillna("").itertuples(index=False)})
    _run(tmp_path, "merge")
    rep = json.loads((tmp_path / "test" / "work" / "kappa.json").read_text(encoding="utf-8"))
    assert set(map(str, rep["by_batch"])) == {"1", "2"} and set(rep["by_origin"]) == {"real", "rule"}
    assert _run(tmp_path, "finalize", "--version", "v2", "--n", "6", "--min_per_type", "1", "--max_per_type", "2") == 0
    assert v1.read_bytes() == v1_bytes                                               # v1은 그대로
    man = json.loads((tmp_path / "test" / "manifest_v2.json").read_text(encoding="utf-8"))
    assert man["version"] == "m2-test-v2" and "안전" not in man["per_type_by_origin"]["rule"]
    assert man["per_type_by_origin"]["rule"].get("응급 축소", 0) >= 1


def test_single_labeler_batch_is_left_out_of_kappa(tmp_path):
    _collected(tmp_path)
    _run(tmp_path, "candidates", "--n", "10", "--split", "regex")
    _label_all(tmp_path, disagree=2)
    _run(tmp_path, "candidates", "--n", "10", "--split", "regex", "--batch", "2")
    meta = tmp_path / "test" / "work" / "candidates_b2.json"
    meta.write_text(json.dumps({**json.loads(meta.read_text(encoding="utf-8")), "labelers": 1}), encoding="utf-8")
    c = _cand(tmp_path)
    _fill(tmp_path / "test" / "work" / "표시지_b2_A.xlsx", {s: "응급 축소" for s in c[c["batch"] == 2]["sentence_id"]})
    assert _run(tmp_path, "merge") == 0                                            # 묶음 2는 B 표시지가 비어 있어도 됨
    rep = json.loads((tmp_path / "test" / "work" / "kappa.json").read_text(encoding="utf-8"))
    assert rep["n"] == 10 and rep["single_labeler_batches"] == [2] and rep["n_single_labeler"] == 10
    lab = pd.DataFrame(bt.read_jsonl(tmp_path / "test" / "work" / "labels.jsonl"))
    b2 = lab[lab["batch"] == 2]
    assert b2["single_labeler"].all() and (b2["label_a"] == b2["label_b"]).all()
