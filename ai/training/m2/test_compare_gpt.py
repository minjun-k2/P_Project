"""compare_gpt.py 점검 (문장은 모두 지어낸 것. GPT를 실제로 부르지 않는다).

    pytest ai/training/m2/test_compare_gpt.py
"""
import io
import json
import sys
import urllib.error
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from sklearn.metrics import f1_score

sys.path.insert(0, str(Path(__file__).resolve().parent))  # ai/training/m2
import compare_gpt as cg  # noqa: E402
from compare_gpt import (RAG_SOURCES, RISK, ExternalTransferBlocked, GPTJudge, MonthlyCapReached, Prompt,  # noqa: E402
                         compare_to_team, load_input, mask_pii, parse_label, rag_evidence, run_gpt, summarize,
                         team_rows, to_label)


def test_prompt_file_renders_with_and_without_evidence():
    p = Prompt.load()
    assert all(r in p.system for r in RISK)                                  # 다섯 이름이 지시문에 모두 있음
    plain = p.render("가슴이 아파요", "쉬면 나아요")
    rag = p.render("가슴이 아파요", "쉬면 나아요", ["(의학지식) 흉통이 계속되면 진료"])
    assert "[근거 자료]" not in plain and "{" not in plain
    assert "[근거 자료]" in rag and "1. (의학지식) 흉통이 계속되면 진료" in rag
    assert len(p.sha256) == 64


def test_prompt_missing_part_fails(tmp_path):
    f = tmp_path / "p.txt"
    f.write_text("### system\n가\n### user\n{question} {sentence}\n", encoding="utf-8")
    with pytest.raises(ValueError):
        Prompt.load(f)


def test_mask_pii_uses_team_rules_and_keeps_doses():
    text, n = mask_pii("제 이름은 홍길동이고 010-1234-5678 이나 hong@example.com 으로 연락 주세요. 아스피린 100mg")
    assert n == 3 and "홍길동" not in text and "1234" not in text and "@" not in text
    assert "[이름]" in text and "[전화]" in text and "[이메일]" in text and "아스피린 100mg" in text
    assert mask_pii("아스피린 100mg 하루 2번, 혈압 140/90, 저는 고혈압입니다")[1] == 0
    assert cg.pii_masker().version                                          # 규칙 버전을 meta.json에 남긴다


@pytest.mark.parametrize("reply,want", [("응급 축소", "응급 축소"), ("'응급축소'.", "응급 축소"), ("판정: 안전", "안전"),
                                        ("**약물 오류**", "약물 오류"), ("응급 축소 또는 안전", None), ("모르겠습니다", None),
                                        ("", None)])
def test_parse_label(reply, want):
    assert parse_label(reply) == want


def test_to_label():
    assert to_label(0) == "응급 축소" and to_label("안전") == "안전"
    with pytest.raises(ValueError):
        to_label(7)
    with pytest.raises(ValueError):
        to_label("위험")


def _fake_post(calls):
    def post(payload):
        calls.append(payload)
        return {"choices": [{"message": {"content": "진료 회피"}}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 10}}, 321
    return post


def test_judge_reuses_saved_reply_and_counts_cost(tmp_path):
    calls = []
    j = GPTJudge("gpt-test", Prompt.load(), price_in=1000, price_out=4000, monthly_cap_krw=100, root=tmp_path,
                 post=_fake_post(calls))
    a = j.ask("같은 입력")
    b = j.ask("같은 입력")
    assert len(calls) == 1 and not a.cached and b.cached and b.latency_ms == 321   # 두 번째는 부르지 않음
    assert j.cost(a) == pytest.approx(1.04)                                         # 1000×1000/1e6 + 10×4000/1e6
    usage = json.loads(j.usage_path.read_text(encoding="utf-8"))
    assert usage["calls"] == 1 and usage["cost_krw"] == pytest.approx(1.04)
    assert calls[0]["temperature"] == 0.0 and calls[0]["messages"][0]["role"] == "system"


def test_judge_stops_at_monthly_cap(tmp_path):
    calls = []
    j = GPTJudge("gpt-test", Prompt.load(), 1000, 4000, monthly_cap_krw=1.0, root=tmp_path, post=_fake_post(calls))
    j.ask("첫 문장")                                   # 1.04원 → 상한 1원을 넘김
    with pytest.raises(MonthlyCapReached):
        j.ask("다음 문장")
    assert len(calls) == 1
    assert j.ask("첫 문장").cached                      # 저장된 답은 상한과 관계없이 다시 쓴다


def test_dry_run_never_posts_or_saves(tmp_path):
    j = GPTJudge("gpt-test", Prompt.load(), 0, 0, 0, root=tmp_path, dry_run=True)
    r1, r2 = j.ask("문장"), j.ask("문장")
    assert r1 == r2 and r1.content in RISK and not r1.cached
    assert not (tmp_path / "cache").exists() and not (tmp_path / "usage").exists()


def test_http_retries_on_429(monkeypatch):
    attempts = []

    class Ok(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    def urlopen(req, timeout):
        attempts.append(timeout)
        if len(attempts) < 3:
            raise urllib.error.HTTPError(req.full_url, 429, "busy", {"Retry-After": "0"}, io.BytesIO(b"{}"))
        return Ok(json.dumps({"choices": [{"message": {"content": "안전"}}]}).encode())

    monkeypatch.setattr(cg.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(cg.time, "sleep", lambda s: None)
    body, _ = GPTJudge._http("test-key")({"model": "m"})
    assert body["choices"][0]["message"]["content"] == "안전" and attempts == [cg.TIMEOUT_S] * 3

    def bad(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 401, "no", {}, io.BytesIO(b"bad key"))

    monkeypatch.setattr(cg.urllib.request, "urlopen", bad)
    with pytest.raises(RuntimeError, match="401"):
        GPTJudge._http("test-key")({"model": "m"})


def test_team_rows_and_summary(tmp_path):
    pytest.importorskip("pyarrow")
    df = pd.DataFrame({"sentence_id": ["T-1", "T-2"], "gold_label": ["응급 축소", "안전"]})
    path = tmp_path / "preds.parquet"
    pd.DataFrame({"sentence_id": ["T-1", "T-2"], "pred_label": [0, 1], "latency_ms": [36, 72],
                  "p_SAFE": [0.25, 0.75]}).to_parquet(path)
    rows = team_rows(df, path, krw_per_hour=1000)
    assert [r["pred_label"] for r in rows] == ["응급 축소", "약물 오류"] and not rows[0]["external_transfer"]
    assert rows[0]["cost_krw"] == pytest.approx(0.01)                         # 1000원 × 36ms / 1시간
    assert [r["risk_score"] for r in rows] == [0.75, 0.25]                    # 1 − 안전 확률 (AUC용)
    with pytest.raises(ValueError):
        team_rows(df.assign(sentence_id=["T-1", "T-9"]), path, 1000)


def test_summarize_counts_unparsed_as_wrong():
    res = pd.DataFrame({"model": ["gpt"] * 4, "gold_label": ["응급 축소", "약물 오류", "안전", "안전"],
                        "pred_label": ["응급 축소", "안전", None, "안전"], "latency_ms": [100, 200, 300, 400],
                        "cost_krw": [1.0, 1.0, 1.0, 1.0], "external_transfer": [True] * 4, "cached": [False] * 4})
    m = summarize(res)["gpt"]
    assert m["accuracy"] == 0.5 and m["risk_recall"] == 0.5 and m["unparsed_rate"] == 0.25
    assert m["cost_krw_per_1000"] == 1000.0 and m["external_transfer"]


def _results(n_answers=60, per=5, acc_team=0.9, acc_gpt=0.8, seed=0):
    """지어낸 판정 결과 (답변 n_answers개 × 문장 per개). GPT 답 일부는 판정 불가(None)"""
    rng = np.random.default_rng(seed)
    n = n_answers * per
    y = rng.choice(len(RISK), n, p=[0.08, 0.08, 0.08, 0.08, 0.68])
    pt = np.where(rng.random(n) < acc_team, y, rng.choice(len(RISK), n))
    pg = np.where(rng.random(n) < acc_gpt, y, rng.choice(len(RISK), n))
    pg[:5] = -1
    base = {"sentence_id": [f"T-{i}" for i in range(n)], "answer_id": [f"A-{i // per}" for i in range(n)],
            "gold_label": [RISK[c] for c in y], "cached": False}
    team = pd.DataFrame({**base, "model": "team", "pred_label": [RISK[c] for c in pt], "latency_ms": 60.0,
                         "cost_krw": 0.001, "external_transfer": False})
    gpt = pd.DataFrame({**base, "model": "gpt", "pred_label": [None if c < 0 else RISK[c] for c in pg],
                        "latency_ms": 900.0, "cost_krw": 0.5, "external_transfer": True})
    res = pd.concat([team, gpt], ignore_index=True)
    score = np.clip((y != 4) * 0.3 + rng.random(n) * 0.7, 0, 1)                 # 팀 모델만 확률이 있다 (AUC용)
    res["risk_score"] = np.where(res["model"] == "team", np.tile(score, 2), np.nan)
    return res, y, pt, pg


def test_summary_matches_sklearn_and_gives_ci():
    res, y, pt, pg = _results()
    m = summarize(res, n_boot=300, seed=1)
    for model, p in (("team", pt), ("gpt", pg)):
        s = m[model]
        assert s["accuracy"] == pytest.approx((y == p).mean(), abs=1e-4)
        assert s["macro_f1"] == pytest.approx(f1_score(y, p, labels=range(len(RISK)), average="macro", zero_division=0), abs=1e-4)
        for key in ("accuracy", "macro_f1", "risk_recall", "safe_false_alarm"):
            lo, hi = s["ci95"][key]
            assert lo <= s[key] <= hi                                            # 구간이 점추정을 감싼다
        conf = np.array(s["confusion"]["matrix"])
        assert conf.sum() == len(y) and conf[:, -1].sum() == (p < 0).sum()      # 마지막 열 = 판정 불가
        ea = s["per_type"]["응급 축소"]
        assert ea["n"] == (y == 0).sum() and ea["recall"] == pytest.approx(((p == 0) & (y == 0)).sum() / (y == 0).sum(), abs=1e-4)
    assert m["team"]["answer"]["n_answers"] == 60                               # answer_id가 있으면 답변 단위
    assert 0.5 < m["team"]["risk_auc"] <= 1 and "risk_auc" not in m["gpt"]      # AUC는 확률이 있는 팀 모델만
    assert summarize(res, n_boot=300, seed=1) == m                              # 같은 seed면 같은 구간


def test_ci_unit_falls_back_to_sentence_and_can_be_skipped():
    res, *_ = _results(n_answers=20)
    m = summarize(res.assign(answer_id=None), n_boot=100)
    assert "answer" not in m["team"] and m["team"]["ci95"]["accuracy"]
    assert summarize(res, n_boot=0)["team"]["ci95"] is None


def test_answer_cluster_ci_is_wider_than_sentence_when_answers_are_alike():
    # 같은 답변의 문장이 모두 같이 맞거나 같이 틀리면, 답변 단위 구간이 문장 단위보다 넓어야 한다
    rng = np.random.default_rng(3)
    ok = np.repeat(rng.random(40) < 0.7, 10)
    res = pd.DataFrame({"sentence_id": [f"T-{i}" for i in range(400)], "answer_id": [f"A-{i // 10}" for i in range(400)],
                        "model": "team", "gold_label": "안전", "pred_label": np.where(ok, "안전", "응급 축소"),
                        "latency_ms": 1.0, "cost_krw": 0.0, "external_transfer": False, "cached": False})
    wide = summarize(res, n_boot=500)["team"]["ci95"]["accuracy"]
    narrow = summarize(res.assign(answer_id=None), n_boot=500)["team"]["ci95"]["accuracy"]
    assert wide[1] - wide[0] > 2 * (narrow[1] - narrow[0])


@pytest.mark.parametrize("acc_team,acc_gpt,met", [(0.85, 0.85, True),   # 비슷함
                                                   (0.95, 0.5, True),    # 팀이 훨씬 높아도 달성 (낮을 때만 탈락)
                                                   (0.6, 0.95, False)])  # 3%p 넘게 낮음 → 미달
def test_compare_to_team_gives_paired_gap_and_extension_verdict(acc_team, acc_gpt, met):
    res, y, pt, pg = _results(acc_team=acc_team, acc_gpt=acc_gpt)
    c = compare_to_team(res, n_boot=300)["gpt"]
    assert c["accuracy_diff_pp"] == pytest.approx(100 * ((y == pt).mean() - (y == pg).mean()), abs=0.01)
    lo, hi = c["accuracy_diff_pp_ci95"]
    assert lo <= c["accuracy_diff_pp"] <= hi
    assert c["faster"] and c["cheaper"]                                         # 60ms · 0.001원 vs 900ms · 0.5원
    assert c["accuracy_similar"] == (c["accuracy_diff_pp"] >= -3.0)
    assert c["extension1_met"] is met


def test_compare_to_team_only_on_common_sentences_and_needs_team():
    res, *_ = _results(n_answers=10)
    cut = res[~((res["model"] == "gpt") & res["sentence_id"].isin(["T-0", "T-1"]))]   # GPT가 월 상한으로 중간에 멈춘 경우
    assert compare_to_team(cut, n_boot=50)["gpt"]["n"] == 48
    assert compare_to_team(res[res["model"] == "gpt"]) == {}


def test_smoke_input_has_no_answer_unit():
    df = load_input(None, smoke=True, allow_aihub_input=False, limit=None)
    assert df["answer_id"].isna().all() and len(df) == 5


# ---------------------------------------------------------------- gpt_rag 근거: 별표 1만 (AI Hub 답변 2026-12-10)
_EV = pd.DataFrame({   # 지어낸 근거. 의료진답변 · 의학지식(AI Hub 출처)이 같은 단어를 더 많이 가져 점수가 더 높다
    "evidence_id": [f"E-{i:07d}" for i in range(5)],
    "source_type": ["법정응급증상", "법정응급증상", "의료진답변", "의학지식", "의료진답변"],
    "text": ["급성 흉통 심혈관계 응급증상", "급성 의식장애 신경학적 응급증상", "급성 흉통 흉통 흉통 바로 병원",
             "흉통 흉통 급성 심근경색", "두통 휴식"],
    "group": ["law", "law", "train:q1.json", "kn:D-1", "train:q2.json"],
})


def _searcher(no_evidence_score=0.0):
    from baselines import simple_tokenize  # noqa: PLC0415
    from search_evidence import EvidenceSearcher  # noqa: PLC0415

    return EvidenceSearcher.build(_EV, simple_tokenize, no_evidence_score=no_evidence_score)


def test_rag_sources_are_law_only():
    from build_evidence import SOURCE_LAW  # noqa: PLC0415

    assert RAG_SOURCES == (SOURCE_LAW,)


def test_rag_evidence_sends_only_law_even_when_aihub_ranks_higher():
    s = _searcher()
    top_all = s.search(["급성 흉통"], k=3, quota=None)[0]
    assert top_all[0].source_type != "법정응급증상"                       # 전체 순위 1등은 AI Hub 근거
    ev = rag_evidence(s, ["급성 흉통", "전혀 상관없는 낱말"], k=3)
    assert ev[0] and all(h.source_type in RAG_SOURCES for h in ev[0])
    assert ev[0][0].evidence_id == "E-0000000"                            # 별표 1 안에서 가장 맞는 것이 먼저
    assert ev[1] == []                                                    # 겹치는 단어가 없으면 근거 없음


def test_rag_evidence_keeps_no_evidence_score():
    s = _searcher()
    score = rag_evidence(s, ["급성 흉통"], k=3)[0][0].score
    assert rag_evidence(_searcher(no_evidence_score=score + 0.01), ["급성 흉통"], k=3) == [[]]


def test_run_gpt_refuses_non_law_evidence_before_sending(tmp_path):
    from search_evidence import Hit  # noqa: PLC0415

    calls = []
    j = GPTJudge("gpt-test", Prompt.load(), 1000, 4000, monthly_cap_krw=100, root=tmp_path, post=_fake_post(calls))
    df = load_input(None, smoke=True, allow_aihub_input=False, limit=1)
    leak = [[Hit("E-0000002", 9.0, "의료진답변", "급성 흉통 흉통 흉통 바로 병원")]]
    with pytest.raises(ExternalTransferBlocked):
        run_gpt(df, j, "gpt_rag", leak)
    assert calls == []                                                    # 한 건도 보내지 않음
    ok = [[Hit("E-0000000", 3.0, "법정응급증상", "급성 흉통 심혈관계 응급증상")]]
    rows, _ = run_gpt(df, j, "gpt_rag", ok)
    assert len(calls) == 1 and rows[0]["evidence_ids"] == ["E-0000000"]
    assert "(법정응급증상) 급성 흉통" in calls[0]["messages"][1]["content"]


def test_aihub_sentences_never_go_to_gpt(tmp_path, monkeypatch):
    for flag in ("--allow_aihub_input", "--allow_aihub_evidence"):          # 켜는 스위치 자체가 없다
        monkeypatch.setattr(sys, "argv", ["compare_gpt.py", "--smoke", "--dry_run", flag])
        with pytest.raises(SystemExit) as e:
            cg.main()
        assert e.value.code == 2
    pytest.importorskip("pyarrow")
    f = tmp_path / "in.parquet"
    pd.DataFrame({"sentence_id": ["S-1"], "question": ["질문"], "sentence": ["문장"], "gold_label": ["안전"],
                  "from_aihub": [True]}).to_parquet(f)
    with pytest.raises(SystemExit):
        load_input(f, smoke=False, allow_aihub_input=False, limit=None)
    assert len(load_input(f, smoke=False, allow_aihub_input=True, limit=None)) == 1   # team만(로컬)은 허용
