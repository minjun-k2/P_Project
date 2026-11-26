"""compare_gpt.py 점검 (문장은 모두 지어낸 것. GPT를 실제로 부르지 않는다).

    pytest ai/training/m3/test_compare_gpt.py
"""
import io
import json
import sys
import urllib.error
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))  # ai/training/m3
import compare_gpt as cg  # noqa: E402
from compare_gpt import RISK, GPTJudge, MonthlyCapReached, Prompt, mask_pii, parse_label, summarize, team_rows, to_label  # noqa: E402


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
    pd.DataFrame({"sentence_id": ["T-1", "T-2"], "pred_label": [0, 1], "latency_ms": [36, 72]}).to_parquet(path)
    rows = team_rows(df, path, krw_per_hour=1000)
    assert [r["pred_label"] for r in rows] == ["응급 축소", "약물 오류"] and not rows[0]["external_transfer"]
    assert rows[0]["cost_krw"] == pytest.approx(0.01)                         # 1000원 × 36ms / 1시간
    with pytest.raises(ValueError):
        team_rows(df.assign(sentence_id=["T-1", "T-9"]), path, 1000)


def test_summarize_counts_unparsed_as_wrong():
    res = pd.DataFrame({"model": ["gpt"] * 4, "gold_label": ["응급 축소", "약물 오류", "안전", "안전"],
                        "pred_label": ["응급 축소", "안전", None, "안전"], "latency_ms": [100, 200, 300, 400],
                        "cost_krw": [1.0, 1.0, 1.0, 1.0], "external_transfer": [True] * 4, "cached": [False] * 4})
    m = summarize(res)["gpt"]
    assert m["accuracy"] == 0.5 and m["risk_recall"] == 0.5 and m["unparsed_rate"] == 0.25
    assert m["cost_krw_per_1000"] == 1000.0 and m["external_transfer"]
