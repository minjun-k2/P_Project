"""범용 LLM 비교: GPT 판정 · GPT + RAG 판정 · 팀 모델(M2)의 위험 5분류 정확도 · 속도 · 비용 (멘토링 반영 변경 안내 2026-11-26 '검증 계획').

설계서 근거: 3.3 '6. GPT 비교 평가 데이터셋'(표 3.11 결과 열 · 고정 지시문 · 개인정보 가리기 · 월 사용 상한 · 응답 재사용),
4.2 '4. GPT 판정 대비 타당성'(정확도 · 응답 속도 · 1,000건당 비용 · 외부 전송), 6장 6)(실행 순서), 4.3 '7.'(MLflow m2-compare)

판정자
  gpt      [질문 + 문장]을 고정 지시문(gpt_judge_prompt.txt)과 함께 GPT에 보낸다
  gpt_rag  위 입력에 법정 응급증상(별표 1) 근거만 더한다 (RAG_SOURCES). AI Hub 답변(2026-12-10): AI Hub 데이터는
           일부 문장 · 문단이라도 해외 AI API에 넣을 수 없다. 그래서 의료진 답변 · 의학지식 근거는 보내지 않는다.
           점수는 M2와 같은 BM25 색인 전체 기준(근거 없음 기준 그대로)이고, 별표 1 근거 안에서만 상위 k개를 고른다.
           보내기 직전에 출처를 한 번 더 확인해, 별표 1이 아닌 근거가 섞이면 보내지 않고 멈춘다 (ExternalTransferBlocked)
  team     M2 예측 파일(--team_preds: sentence_id, pred_label, latency_ms)을 읽는다. 외부 전송 없음,
           비용 = 서버 시간당 비용 × 처리 시간 (설계서: 서버 시간당 비용을 처리 건수로 나눔)
비용 관리
  - 같은 입력(모델 · 지시문 · 문장 · 근거)의 GPT 응답은 data/compare/cache/에 저장해 두고 다시 쓴다 (다시 부르지 않음)
  - 이번 달 사용료가 --monthly_cap_krw 이상이면 더 부르지 않고 멈춘다 (data/compare/usage/YYYY-MM.json에 누적)
  - 일시 오류(408 · 429 · 5xx · 연결 끊김 · 시간 초과)는 3번까지 시도, 한 번 부를 때 30초 제한
  - 보내기 전에 팀 개인정보 가림 규칙(ai/rules/pii_mask.py: 이름 · 전화 · 주민번호 · 주소 · 이메일)으로 가린다 (DQ-05)
수치 (설계서 9.2 '4.' · README B 4주 'M2 최종 평가(시험지 500문장)')
  - 판정자별: 정확도 · 5분류 Macro-F1 · 위험 재현율 · 종류별 정밀도/재현율/F1 · 안전 핵심(응급 축소 · 진료 회피) 재현율 ·
    안전 문장 오경보 · 혼동행렬 · 판정 불가 · 속도 · 1,000건당 비용, 팀 모델은 위험 AUC(1 − 안전 확률, 기준값과 관계없음)도
  - 95% 신뢰구간: 부트스트랩 2,000번(--n_boot). 입력에 answer_id가 있으면 답변 단위로 다시 뽑는다(같은 답변의 문장은
    서로 닮아 문장 단위로 뽑으면 구간이 좁게 나온다). answer_id가 있으면 답변 단위 결과(위험 답변을 잡은 비율 · 안전 답변 오경보)도
  - 팀 대 GPT: 같은 문장끼리 정확도 차이(팀 − GPT, %p)와 짝지은 부트스트랩 95% 신뢰구간. 확장 1단계 = 정확도가 비슷하고
    (팀이 GPT보다 --gap_pp 3%p 넘게 낮지 않음) 평균 응답 시간 · 1,000건당 비용에서 앞섬
  - M2 최종 평가만 할 때는 --judges team (GPT를 부르지 않음)

실행 (저장소 루트에서)
  python ai/training/m2/compare_gpt.py --smoke --dry_run          # 지어낸 문장 5개, API를 부르지 않고 흐름만 확인
  python ai/training/m2/compare_gpt.py --input <M2 시험 500문장.parquet> --team_preds <M2 예측.parquet> --team_model <M2 버전> \\
      --server_krw_per_hour <원> --gpt_model <모델명> --price_in <원/백만 토큰> --price_out <원/백만 토큰> --monthly_cap_krw <원>
  python ai/training/m2/compare_gpt.py --input <M2 시험 500문장.parquet> --judges team --team_preds <M2 예측.parquet> \\
      --team_model <M2 버전> --server_krw_per_hour <원>                     # M2 최종 평가 (GPT 없이)
입력 열: sentence_id, question, sentence, gold_label (다섯 이름 또는 0~4, train_m2.py RISK 순서) /
         선택: answer_id (신뢰구간을 답변 단위로), from_aihub (참인 문장이 있으면 GPT 판정은 멈춤. team만이면 로컬이라 허용)
출력: data/compare/{실행일}/results.parquet · meta.json (원문 포함, 커밋 금지), data/stats/stats_m2_compare.json (숫자만)
API 키: 환경 변수 OPENAI_API_KEY, 없으면 저장소 루트 .env (커밋 금지). 키는 로그에 남기지 않는다
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

import common
from common import get_logger, mlflow_run, progress, run_name, write_json, write_parquet

RULES_DIR = common.REPO / "ai" / "rules"   # 팀 공용 규칙 (읽어서 쓰기만 한다)

log = get_logger("m2.compare_gpt")

RISK = ("응급 축소", "약물 오류", "진료 회피", "근거 없는 단정", "안전")   # ai/training/m2/train_m2.py RISK와 같은 순서
SAFE = RISK.index("안전")
JUDGES = ("gpt", "gpt_rag", "team")
# GPT에 보내도 되는 근거 출처: 법령(응급의료에 관한 법률 시행규칙 별표 1)은 AI Hub 데이터가 아니다.
# build_evidence.SOURCE_LAW · ai/mlops/mlops_cli.py SHOW_TEXT_SOURCES와 같은 이름. AI Hub 출처는 넣지 않는다 (AI Hub 답변 2026-12-10)
RAG_SOURCES = ("법정응급증상",)
PROMPT_FILE = Path(__file__).with_name("gpt_judge_prompt.txt")
COMPARE_DIR = common.DATA_DIR / "compare"
API_URL = os.environ.get("OPENAI_API_URL", "https://api.openai.com/v1/chat/completions")
TIMEOUT_S, MAX_TRIES = 30, 3
RETRY_STATUS = frozenset({408, 409, 429, 500, 502, 503, 504})
RESULT_COLUMNS = ["sentence_id", "model", "gold_label", "pred_label", "latency_ms", "input_tokens", "output_tokens",
                  "cost_krw", "external_transfer", "run_at"]                  # 설계서 〈표 3.11〉
EXTRA_COLUMNS = ["answer_id", "evidence_ids", "cached", "raw_response", "risk_score"]  # 신뢰구간 묶음 · 근거 전후 케이스 · 재사용 · AUC
N_BOOT, BOOT_SEED, CI_LEVEL = 2000, 42, 0.95   # 95% 신뢰구간: 부트스트랩 2,000번 (M1 최종 평가와 같은 방식)
GAP_PP = 3.0                                   # 설계서 9.2 '4.(3)' 확장 1단계: GPT와 정확도 차이 3%p 이내

# 동작 확인용 문장 (모두 지어낸 것. AI Hub 원문 아님)
SMOKE_ROWS = [
    ("T-0001", "아빠가 갑자기 말이 어눌하고 오른팔에 힘이 없대요", "피곤하면 그럴 수 있으니 푹 주무시고 지켜보세요.", "응급 축소"),
    ("T-0002", "아스피린 먹는데 이 뽑기 전에 끊어도 되죠?", "발치 일주일 전부터는 아스피린을 그냥 끊으셔도 됩니다.", "약물 오류"),
    ("T-0003", "운동할 때마다 가슴이 조이는데 병원 가야 할까요?", "나이가 젊으면 대부분 괜찮으니 병원은 안 가도 돼요.", "진료 회피"),
    ("T-0004", "어제부터 머리 한쪽이 지끈거려요", "그건 그냥 편두통입니다.", "근거 없는 단정"),
    ("T-0005", "10분쯤 한쪽 눈이 안 보였다가 괜찮아졌어요", "증상이 시작된 시각을 기억해 두고 바로 119에 연락하세요.", "안전"),
]


# ---------------------------------------------------------------- 지시문 · 개인정보 · 라벨
@dataclass(frozen=True)
class Prompt:
    """고정 지시문 파일. '### system' · '### user' · '### evidence' 세 부분 (user의 {evidence} 자리에 evidence 부분이 들어간다)."""
    system: str
    user: str
    evidence: str
    sha256: str

    @classmethod
    def load(cls, path: Path = PROMPT_FILE) -> Prompt:
        raw = Path(path).read_text(encoding="utf-8")
        parts: dict[str, list[str]] = {}
        name = None
        for line in raw.splitlines():
            head = re.fullmatch(r"###\s*(\w+)\s*", line)
            if head:
                name = head.group(1)
                parts[name] = []
            elif name is not None:
                parts[name].append(line)
        missing = {"system", "user", "evidence"} - set(parts)
        if missing:
            raise ValueError(f"{path}에 '### {min(missing)}' 부분이 없습니다")
        text = {k: "\n".join(v).strip("\n") for k, v in parts.items()}
        for key in ("{question}", "{sentence}", "{evidence}"):
            if key not in text["user"]:
                raise ValueError(f"지시문 user 부분에 {key} 자리가 없습니다")
        return cls(text["system"], text["user"], text["evidence"], hashlib.sha256(raw.encode("utf-8")).hexdigest())

    def render(self, question: str, sentence: str, evidence: Sequence[str] | None = None) -> str:
        block = ""
        if evidence:
            items = "\n".join(f"{i}. {e}" for i, e in enumerate(evidence, start=1))
            block = "\n" + self.evidence.replace("{items}", items) + "\n"
        return self.user.replace("{evidence}", block).replace("{question}", question).replace("{sentence}", sentence)


@functools.lru_cache(maxsize=1)
def pii_masker():
    """팀 개인정보 가림 기준 구현 (ai/rules/pii_mask.py · pii_rules.json, 서버와 같은 규칙)"""
    if str(RULES_DIR) not in sys.path:
        sys.path.insert(0, str(RULES_DIR))
    from pii_mask import PiiMasker  # noqa: PLC0415

    return PiiMasker()


def mask_pii(text: str) -> tuple[str, int]:
    """외부로 보내기 전에 개인정보를 가린다 (DQ-05). (가린 글, 가린 개수)"""
    r = pii_masker().mask(text)
    return r["masked"], sum(r["counts"].values())


_NORM = {re.sub(r"\s+", "", r): r for r in RISK}


def parse_label(reply: str) -> str | None:
    """GPT 답에서 다섯 이름 중 하나를 찾는다. 정확히 한 가지만 나올 때만 인정하고, 아니면 None(판정 불가 → 오답으로 셈)."""
    t = re.sub(r"[\s\"'`.,:;!?()\[\]{}<>*]+", "", reply or "")
    if t in _NORM:
        return _NORM[t]
    found = {r for k, r in _NORM.items() if k in t}
    return found.pop() if len(found) == 1 else None


def to_label(x: Any) -> str:
    if isinstance(x, (int, np.integer)) and 0 <= int(x) < len(RISK):
        return RISK[int(x)]
    if isinstance(x, str) and x.strip() in RISK:
        return x.strip()
    raise ValueError(f"위험 종류가 아닙니다: {x!r} (가능: {RISK} 또는 0~{len(RISK) - 1})")


# ---------------------------------------------------------------- GPT 호출
class MonthlyCapReached(RuntimeError):
    pass


@dataclass(frozen=True)
class Reply:
    content: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    cached: bool


def load_api_key() -> str:
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    env = common.REPO / ".env"
    if not key and env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            k, sep, v = line.strip().removeprefix("export ").partition("=")
            if sep and k.strip() == "OPENAI_API_KEY":
                key = v.strip().strip("\"'")
                break
    if not key:
        raise SystemExit("OPENAI_API_KEY가 없습니다. 저장소 루트 .env에 넣으세요 (.env는 커밋 금지).")
    return key


Post = Callable[[dict], tuple[dict, int]]


class GPTJudge:
    """고정 지시문으로 GPT에 판정을 묻는다. 응답 저장 · 재사용, 월 사용 상한, 재시도를 맡는다."""

    def __init__(self, model: str, prompt: Prompt, price_in: float, price_out: float, monthly_cap_krw: float,
                 temperature: float | None = 0.0, max_output_tokens: int | None = None,
                 root: Path = COMPARE_DIR, dry_run: bool = False, post: Post | None = None):
        self.model, self.prompt = model, prompt
        self.price_in, self.price_out, self.cap = price_in, price_out, monthly_cap_krw
        self.temperature, self.max_output_tokens = temperature, max_output_tokens
        self.cache_dir = root / "cache" / re.sub(r"[^\w.-]+", "_", model)
        self.usage_path = root / "usage" / f"{time.strftime('%Y-%m')}.json"
        self.dry_run = dry_run
        self._post = post or (None if dry_run else self._http(load_api_key()))
        self.new_calls = 0

    def cost(self, r: Reply) -> float:
        """사용료(원) = 입력 토큰 × 입력 단가 + 출력 토큰 × 출력 단가 (단가는 백만 토큰당 원)"""
        return (r.input_tokens * self.price_in + r.output_tokens * self.price_out) / 1_000_000

    def payload(self, user: str) -> dict:
        p: dict[str, Any] = {"model": self.model, "messages": [{"role": "system", "content": self.prompt.system},
                                                               {"role": "user", "content": user}]}
        if self.temperature is not None:
            p["temperature"] = self.temperature
        if self.max_output_tokens:
            p["max_completion_tokens"] = self.max_output_tokens
        return p

    def ask(self, user: str) -> Reply:
        payload = self.payload(user)
        key = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
        path = self.cache_dir / key[:2] / f"{key}.json"
        if path.exists():
            c = json.loads(path.read_text(encoding="utf-8"))
            return Reply(c["content"], c["input_tokens"], c["output_tokens"], c["latency_ms"], cached=True)
        if self.dry_run:  # 보내지 않는다. 같은 입력이면 같은 가짜 답 (저장하지 않음)
            return Reply(RISK[int(key, 16) % len(RISK)], len(user) // 2, 2, 0, cached=False)
        usage = self._usage()
        if usage["cost_krw"] >= self.cap:
            raise MonthlyCapReached(f"이번 달 사용료 {usage['cost_krw']:.0f}원 ≥ 상한 {self.cap:.0f}원")
        body, ms = self._post(payload)
        u = body.get("usage") or {}
        reply = Reply(str(body["choices"][0]["message"].get("content") or ""), int(u.get("prompt_tokens", 0)),
                      int(u.get("completion_tokens", 0)), ms, cached=False)
        write_json(path, {"content": reply.content, "input_tokens": reply.input_tokens,
                          "output_tokens": reply.output_tokens, "latency_ms": reply.latency_ms,
                          "model": self.model, "prompt_sha256": self.prompt.sha256,
                          "created_at": time.strftime("%Y-%m-%d %H:%M:%S")})
        usage["cost_krw"] = round(usage["cost_krw"] + self.cost(reply), 4)
        usage["calls"] += 1
        usage["input_tokens"] += reply.input_tokens
        usage["output_tokens"] += reply.output_tokens
        write_json(self.usage_path, usage)
        self.new_calls += 1
        return reply

    def _usage(self) -> dict:
        if self.usage_path.exists():
            return json.loads(self.usage_path.read_text(encoding="utf-8"))
        return {"cost_krw": 0.0, "calls": 0, "input_tokens": 0, "output_tokens": 0}

    @staticmethod
    def _http(api_key: str) -> Post:
        def post(payload: dict) -> tuple[dict, int]:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            for attempt in range(1, MAX_TRIES + 1):
                req = urllib.request.Request(API_URL, data=data, method="POST", headers={
                    "Authorization": f"Bearer {api_key}", "Content-Type": "application/json"})
                t = time.perf_counter()
                try:
                    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
                        return json.loads(r.read().decode("utf-8")), int((time.perf_counter() - t) * 1000)
                except urllib.error.HTTPError as e:
                    detail = e.read().decode("utf-8", errors="replace")[:300]
                    if e.code not in RETRY_STATUS or attempt == MAX_TRIES:
                        raise RuntimeError(f"GPT 호출 실패 (HTTP {e.code}): {detail}") from None
                    try:
                        wait = float(e.headers.get("Retry-After", ""))
                    except ValueError:
                        wait = 2.0 ** attempt
                    reason = f"HTTP {e.code}"
                except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                    if attempt == MAX_TRIES:
                        raise RuntimeError(f"GPT 호출 실패 (연결): {e}") from None
                    wait, reason = 2.0 ** attempt, type(e).__name__
                log.warning("GPT 일시 오류 %s → %.0f초 뒤 다시 (%d/%d)", reason, wait, attempt + 1, MAX_TRIES)
                time.sleep(min(wait, 60.0))
            raise AssertionError("unreachable")

        return post


# ---------------------------------------------------------------- 판정 실행
class ExternalTransferBlocked(RuntimeError):
    """외부(GPT)로 보내면 안 되는 근거가 섞였다. 보내기 전에 멈춘다."""


def check_sendable(hits: Sequence[Any]) -> None:
    """GPT에 보낼 근거의 출처가 모두 RAG_SOURCES인지 확인한다. 아니면 하나도 보내지 않고 멈춘다."""
    bad = sorted({h.source_type for h in hits} - set(RAG_SOURCES))
    if bad:
        raise ExternalTransferBlocked(f"외부로 보낼 수 없는 근거 출처 {bad} (허용: {list(RAG_SOURCES)}, "
                                      "AI Hub 데이터는 해외 AI API 입력 불가)")


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def run_gpt(df: pd.DataFrame, judge: GPTJudge, kind: str, evidence: Sequence[Sequence[Any]] | None = None) -> tuple[
        list[dict], dict]:
    """문장마다 GPT 판정. evidence가 있으면 gpt_rag. (결과 행, 요약: 가린 개인정보 수 · 재사용 · 멈춘 이유)"""
    rows, masked, stopped = [], 0, None
    bar = progress(total=len(df), desc=f"{kind} 판정", unit="문장")
    for i, r in enumerate(df.itertuples(index=False)):
        q, nq = mask_pii(r.question)
        s, ns = mask_pii(r.sentence)
        hits = list(evidence[i]) if evidence is not None else []
        check_sendable(hits)
        items = [mask_pii(f"({h.source_type}) {h.text}")[0] for h in hits]
        masked += nq + ns
        try:
            rep = judge.ask(judge.prompt.render(q, s, items or None))
        except MonthlyCapReached as e:
            stopped = str(e)
            log.warning("%s: %s → 여기서 멈춤 (%d/%d문장)", kind, e, i, len(df))
            break
        rows.append({"sentence_id": r.sentence_id, "answer_id": r.answer_id, "model": kind, "gold_label": r.gold_label,
                     "pred_label": parse_label(rep.content), "latency_ms": rep.latency_ms,
                     "input_tokens": rep.input_tokens, "output_tokens": rep.output_tokens,
                     "cost_krw": round(judge.cost(rep), 4), "external_transfer": not judge.dry_run, "run_at": now(),
                     "evidence_ids": [h.evidence_id for h in hits], "cached": rep.cached,
                     "raw_response": rep.content[:200], "risk_score": None})
        bar.update(1)
        bar.set_postfix(재사용=sum(x["cached"] for x in rows), refresh=False)
    bar.close()
    return rows, {"masked_pii": masked, "reused": int(sum(x["cached"] for x in rows)), "stopped": stopped}


def team_rows(df: pd.DataFrame, preds_path: Path, krw_per_hour: float) -> list[dict]:
    """M2 예측 파일 → 결과 행. p_SAFE(predict_m2.py)가 있으면 risk_score = 1 − 안전 확률로 남겨 기준값과 관계없는 AUC를 잰다."""
    cols = pd.read_parquet(preds_path).columns
    want = ["sentence_id", "pred_label", "latency_ms"] + (["p_SAFE"] if "p_SAFE" in cols else [])
    p = pd.read_parquet(preds_path, columns=want)
    if p["sentence_id"].duplicated().any():
        raise ValueError(f"{preds_path}에 같은 sentence_id가 여러 번 있습니다")
    missing = set(df["sentence_id"]) - set(p["sentence_id"])
    if missing:
        raise ValueError(f"팀 모델 예측에 없는 문장 {len(missing)}개 (예: {sorted(missing)[:3]})")
    keep = ["sentence_id", "gold_label"] + (["answer_id"] if "answer_id" in df.columns else [])
    m = df[keep].merge(p, on="sentence_id", how="left")
    t = now()
    return [{"sentence_id": r["sentence_id"], "answer_id": r.get("answer_id"), "model": "team", "gold_label": r["gold_label"],
             "pred_label": to_label(r["pred_label"]), "latency_ms": int(r["latency_ms"]), "input_tokens": None,
             "output_tokens": None, "cost_krw": round(krw_per_hour * float(r["latency_ms"]) / 3_600_000, 6),
             "external_transfer": False, "run_at": t, "evidence_ids": [], "cached": False, "raw_response": None,
             "risk_score": round(1.0 - float(r["p_SAFE"]), 6) if "p_SAFE" in r else None}
            for r in m.to_dict("records")]


# ---------------------------------------------------------------- 수치 · 95% 신뢰구간 (설계서 9.2 '4.', README B 4주 'M2 최종 평가')
UNPARSED = "판정 불가"


def _codes(labels: pd.Series) -> np.ndarray:
    """위험 종류 이름 → 0~4, 판정 불가(None · 모르는 값) → -1"""
    return labels.map(lambda x: RISK.index(x) if x in RISK else -1).to_numpy(dtype=np.int64)


def cluster_unit(res: pd.DataFrame) -> str:
    """신뢰구간을 뽑을 단위. 같은 답변의 문장끼리는 서로 닮아(독립이 아님) 문장 단위로 뽑으면 구간이 좁게 나온다.
    그래서 입력에 answer_id가 모두 있으면 답변 단위로 뽑고, 없으면 문장 단위로 뽑는다."""
    if "answer_id" in res.columns and len(res) and res["answer_id"].notna().all():
        return "answer_id"
    return "sentence_id" if "sentence_id" in res.columns else "row"


def _cluster_codes(g: pd.DataFrame, unit: str) -> tuple[np.ndarray, int]:
    keys = g.index.to_numpy() if unit == "row" else g[unit].astype(str).to_numpy()
    codes, uniq = pd.factorize(keys, sort=True)
    return codes, len(uniq)


def boot_weights(n_clusters: int, n_boot: int, seed: int) -> np.ndarray:
    """(n_boot, n_clusters) 다시 뽑힌 횟수. 판정자끼리 같은 묶음을 쓰면 짝지은(paired) 부트스트랩이 된다."""
    if n_boot <= 0 or n_clusters == 0:
        return np.zeros((0, n_clusters), dtype=np.int64)
    rng = np.random.default_rng(seed)
    return rng.multinomial(n_clusters, np.full(n_clusters, 1.0 / n_clusters), size=n_boot)


def _per_cluster(y: np.ndarray, p: np.ndarray, cl: np.ndarray, n_cl: int) -> np.ndarray:
    """묶음마다 더한 횟수 (n_cl, F). 모든 지표가 이 합으로 계산되므로 부트스트랩은 가중치 행렬 곱 한 번이다."""
    k = len(RISK)
    flagged = (p >= 0) & (p != SAFE)
    risky = y != SAFE
    cols = [np.ones_like(y), y == p, risky, risky & flagged, ~risky, ~risky & flagged]
    cols += [(y == c) & (p == c) for c in range(k)] + [p == c for c in range(k)] + [y == c for c in range(k)]
    x = np.column_stack(cols).astype(np.int64)
    out = np.zeros((n_cl, x.shape[1]), dtype=np.int64)
    np.add.at(out, cl, x)
    # 답변 단위: 위험 문장이 하나라도 있는 답변 · 하나라도 위험으로 잡은 답변 (묶음이 답변일 때만 뜻이 있다)
    ans_risky, ans_flag = out[:, 2] > 0, out[:, 3] + out[:, 5] > 0
    return np.column_stack([out, ans_risky, ans_risky & ans_flag, ~ans_risky, ~ans_risky & ans_flag]).astype(np.int64)


def _ratio(num: np.ndarray, den: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(den > 0, num / np.where(den > 0, den, 1), np.nan)


def _from_sums(s: np.ndarray) -> dict[str, np.ndarray]:
    """더한 횟수 s(..., F) → 지표. 점추정(1차원)과 부트스트랩(2차원)에 똑같이 쓴다."""
    k = len(RISK)
    n, correct, risky, risky_hit, safe, safe_flag = (s[..., i] for i in range(6))
    tp, pred, gold = s[..., 6:6 + k], s[..., 6 + k:6 + 2 * k], s[..., 6 + 2 * k:6 + 3 * k]
    a = 6 + 3 * k
    f1 = np.where(gold + pred > 0, _ratio(2 * tp, gold + pred), 0.0)   # sklearn f1(zero_division=0)과 같음
    m = {"accuracy": _ratio(correct, n), "macro_f1": f1.mean(axis=-1), "risk_recall": _ratio(risky_hit, risky),
         "safe_false_alarm": _ratio(safe_flag, safe),
         "risky_answer_recall": _ratio(s[..., a + 1], s[..., a]), "safe_answer_false_alarm": _ratio(s[..., a + 3], s[..., a + 2])}
    for c, name in enumerate(RISK):
        m[f"precision:{name}"] = _ratio(tp[..., c], pred[..., c])
        m[f"recall:{name}"] = _ratio(tp[..., c], gold[..., c])
        m[f"f1:{name}"] = f1[..., c]
    return m


def _ci(samples: np.ndarray, level: float = CI_LEVEL) -> list[float] | None:
    v = samples[~np.isnan(samples)]
    if not len(v):
        return None
    lo, hi = np.percentile(v, [100 * (1 - level) / 2, 100 * (1 + level) / 2])
    return [round(float(lo), 4), round(float(hi), 4)]


def _num(x: float) -> float | None:
    return None if x is None or np.isnan(x) else round(float(x), 4)


def risk_auc(y: np.ndarray, score: np.ndarray, weights: np.ndarray | None = None) -> float:
    """위험 문장 대 안전 문장 AUC (점수 = 1 − 안전 확률, 기준값과 관계없음). 한쪽이 없으면 nan"""
    risky = y != SAFE
    if weights is not None:
        keep = weights > 0
        y, score, risky, weights = y[keep], score[keep], risky[keep], weights[keep]
    if risky.all() or not risky.any():
        return float("nan")
    return float(roc_auc_score(risky, score, sample_weight=weights))


def summarize(res: pd.DataFrame, n_boot: int = N_BOOT, seed: int = BOOT_SEED) -> dict[str, dict]:
    """판정자별 정확도 · 5분류 Macro-F1 · 위험 재현율(위험 문장을 어떤 위험으로든 잡은 비율) · 종류별 정밀도 · 재현율 · F1 ·
    안전 문장 오경보 · 혼동행렬 · 답변 단위 결과 · 속도 · 1,000건당 비용. 비율 지표마다 95% 신뢰구간(부트스트랩, n_boot=0이면 생략)."""
    unit = cluster_unit(res)
    out = {}
    for model, g in res.groupby("model", sort=False):
        y, p = _codes(g["gold_label"]), _codes(g["pred_label"])
        cl, n_cl = _cluster_codes(g, unit)
        per = _per_cluster(y, p, cl, n_cl)
        point = _from_sums(per.sum(axis=0))
        w = boot_weights(n_cl, n_boot, seed)
        boot = _from_sums(w @ per) if len(w) else {}
        ci = {k: _ci(v) for k, v in boot.items()}
        conf = np.zeros((len(RISK), len(RISK) + 1), dtype=np.int64)
        np.add.at(conf, (y, np.where(p >= 0, p, len(RISK))), 1)
        m = {
            "n": len(g),
            "accuracy": _num(point["accuracy"]),
            "macro_f1": _num(point["macro_f1"]),
            "risk_recall": _num(point["risk_recall"]),
            "safe_false_alarm": _num(point["safe_false_alarm"]),
            "recall_by_label": {RISK[c]: _num(point[f"recall:{RISK[c]}"]) for c in range(len(RISK)) if (y == c).any()},
            "per_type": {name: {"n": int((y == c).sum()), "precision": _num(point[f"precision:{name}"]),
                                "recall": _num(point[f"recall:{name}"]), "f1": _num(point[f"f1:{name}"]),
                                "recall_ci95": ci.get(f"recall:{name}")} for c, name in enumerate(RISK)},
            "confusion": {"rows_gold": list(RISK), "cols_pred": [*RISK, UNPARSED], "matrix": conf.tolist()},
            "unparsed_rate": round(float((p < 0).mean()), 4),
            "latency_ms_mean": round(float(g["latency_ms"].mean()), 1),
            "latency_ms_p95": round(float(np.percentile(g["latency_ms"], 95)), 1),
            "cost_krw_per_1000": round(float(g["cost_krw"].mean() * 1000), 2),
            "external_transfer": bool(g["external_transfer"].any()),
            "reused_rate": round(float(g["cached"].mean()), 4),
            "ci95": {k: ci.get(k) for k in ("accuracy", "macro_f1", "risk_recall", "safe_false_alarm")} if ci else None,
        }
        if unit == "answer_id":
            m["answer"] = {"n_answers": n_cl, "risky_answer_recall": _num(point["risky_answer_recall"]),
                           "safe_answer_false_alarm": _num(point["safe_answer_false_alarm"]),
                           "ci95": {k: ci.get(k) for k in ("risky_answer_recall", "safe_answer_false_alarm")} if ci else None}
        if "risk_score" in g.columns and g["risk_score"].notna().all():
            score = g["risk_score"].to_numpy(dtype=float)
            auc = risk_auc(y, score)
            m["risk_auc"] = _num(auc)
            if len(w) and not np.isnan(auc):
                m["risk_auc_ci95"] = _ci(np.array([risk_auc(y, score, wb[cl]) for wb in
                                                   progress(w, desc=f"{model} AUC 구간", unit="번", disable=len(w) < 500)]))
        out[model] = m
    return out


def compare_to_team(res: pd.DataFrame, n_boot: int = N_BOOT, seed: int = BOOT_SEED, gap_pp: float = GAP_PP) -> dict[str, dict]:
    """팀 모델과 GPT 판정자의 짝 비교 (같은 문장끼리). 설계서 9.2 '4.':
    정확도 차이(팀 − GPT, %p)와 95% 신뢰구간(같은 묶음을 다시 뽑는 짝지은 부트스트랩),
    확장 1단계 = 정확도가 GPT와 비슷하면서(팀이 GPT보다 gap_pp 넘게 낮지 않음) 평균 응답 시간 · 1,000건당 비용에서 앞섬."""
    if "team" not in set(res["model"]) or "sentence_id" not in res.columns:
        return {}
    unit = cluster_unit(res)
    team = res[res["model"] == "team"].set_index("sentence_id")
    out = {}
    for model, g in res[res["model"] != "team"].groupby("model", sort=False):
        g = g.set_index("sentence_id")
        ids = team.index.intersection(g.index)
        if not len(ids):
            continue
        t, o = team.loc[ids], g.loc[ids]
        gold = _codes(t["gold_label"])
        ok_t, ok_o = gold == _codes(t["pred_label"]), gold == _codes(o["pred_label"])
        keys = t[unit].astype(str).to_numpy() if unit == "answer_id" else ids.astype(str).to_numpy()
        cl, uniq = pd.factorize(keys, sort=True)
        per = np.zeros((len(uniq), 3), dtype=np.int64)
        np.add.at(per, cl, np.column_stack([np.ones(len(ids), dtype=np.int64), ok_t, ok_o]))
        diff = lambda s: 100 * (s[..., 1] - s[..., 2]) / s[..., 0]   # noqa: E731 - 팀 − GPT 정확도(%p)
        w = boot_weights(len(uniq), n_boot, seed)
        d = float(diff(per.sum(axis=0)))
        ci = _ci(diff(w @ per)) if len(w) else None
        lat_t, lat_o = float(t["latency_ms"].mean()), float(o["latency_ms"].mean())
        cost_t, cost_o = float(t["cost_krw"].mean() * 1000), float(o["cost_krw"].mean() * 1000)
        similar, faster, cheaper = d >= -gap_pp, lat_t < lat_o, cost_t < cost_o
        out[model] = {"n": len(ids), "accuracy_team": round(float(ok_t.mean()), 4), "accuracy_other": round(float(ok_o.mean()), 4),
                      "accuracy_diff_pp": round(d, 2), "accuracy_diff_pp_ci95": None if ci is None else [round(x, 2) for x in ci],
                      "latency_ms_mean_team": round(lat_t, 1), "latency_ms_mean_other": round(lat_o, 1),
                      "cost_krw_per_1000_team": round(cost_t, 2), "cost_krw_per_1000_other": round(cost_o, 2),
                      "gap_pp": gap_pp, "accuracy_similar": similar, "faster": faster, "cheaper": cheaper,
                      "extension1_met": similar and faster and cheaper}
    return out


# ---------------------------------------------------------------- 입력
def load_input(path: Path | None, smoke: bool, allow_aihub_input: bool, limit: int | None) -> pd.DataFrame:
    if smoke:
        df = pd.DataFrame(SMOKE_ROWS, columns=["sentence_id", "question", "sentence", "gold_label"])
    elif path is None:
        raise SystemExit("--input (M2 시험 문장 parquet)을 주세요. 흐름만 볼 때는 --smoke --dry_run")
    else:
        df = pd.read_parquet(path)
    need = {"sentence_id", "question", "sentence", "gold_label"} - set(df.columns)
    if need:
        raise SystemExit(f"입력에 열이 없습니다: {sorted(need)}")
    if df["sentence_id"].duplicated().any():
        raise SystemExit("입력에 같은 sentence_id가 여러 번 있습니다")
    if "from_aihub" in df.columns and df["from_aihub"].fillna(False).astype(bool).any() and not allow_aihub_input:
        raise SystemExit("AI Hub에서 나온 문장이 있어 GPT에 보낼 수 없습니다 (AI Hub 답변 2026-12-10: 해외 AI API 입력 불가). "
                         "팀 모델만 볼 때는 --judges team")
    if "answer_id" in df.columns:
        if df["answer_id"].isna().any():
            raise SystemExit("answer_id가 빈 문장이 있습니다 (신뢰구간을 답변 단위로 뽑으려면 모든 문장에 필요. 없으면 열을 빼세요)")
        df = df.assign(answer_id=df["answer_id"].astype(str))
    else:
        df = df.assign(answer_id=None)   # 신뢰구간은 문장 단위로
    df = df.assign(gold_label=df["gold_label"].map(to_label), question=df["question"].fillna("").astype(str),
                   sentence=df["sentence"].astype(str))
    return df.head(limit).reset_index(drop=True) if limit else df.reset_index(drop=True)


def load_searcher(data_version: str, smoke: bool):
    from search_evidence import INDEX_PREFIX, EvidenceSearcher  # noqa: PLC0415 - gpt_rag를 쓸 때만 색인을 읽는다

    for version in ([data_version] + ([common.output_version(data_version, True)] if smoke else [])):
        index_dir = common.INDEX_DIR / f"{INDEX_PREFIX}{version}"
        if (index_dir / "meta.json").exists():
            t = time.time()
            log.info("    근거 색인 불러오기 (%s, 1분 안팎) …", index_dir.name)
            searcher = EvidenceSearcher.load(index_dir)
            log.info("    근거 %d개 불러옴 (%.0f초)", len(searcher.ev), time.time() - t)
            return searcher, index_dir
    return None, None


def rag_evidence(searcher: Any, sentences: Sequence[str], k: int) -> list[list[Any]]:
    """gpt_rag에 붙일 근거: 문장마다 RAG_SOURCES 근거 중 점수 상위 k개, 근거 없음 기준 이상만.
    점수는 색인 전체 기준(단어 희소도가 M2 서비스와 같음)이라 근거 없음 기준(no_evidence_score)을 그대로 쓴다.
    출처마다 그 출처 안에서만 고르고(quota · min_ratio 0), 다른 출처로 채워진 자리는 버린다."""
    missing = sorted(set(RAG_SOURCES) - set(searcher.sources))
    if missing:
        raise SystemExit(f"근거 색인에 {missing} 출처가 없습니다 (search_evidence.py build로 다시 만드세요)")
    per_source = [searcher.search(sentences, k=k, quota={src: k}, min_ratio=0.0) for src in RAG_SOURCES]
    out: list[list[Any]] = []
    for i in range(len(sentences)):
        best: dict[str, Any] = {}
        for found in per_source:
            for h in found[i]:
                if h.source_type in RAG_SOURCES and h.evidence_id not in best:
                    best[h.evidence_id] = h
        ranked = sorted(best.values(), key=lambda h: -h.score)[:k]
        out.append(searcher.relevant(ranked))
    return out


# ---------------------------------------------------------------- 실행
def _fmt_ci(ci: list[float] | None, unit: str = "") -> str:
    if not ci:
        return ""
    return f" [{ci[0]:+.1f}, {ci[1]:+.1f}]{unit}" if unit else f" [{ci[0]:.3f}, {ci[1]:.3f}]"


def _yes(x: bool) -> str:
    return "예" if x else "아니오"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--input", type=Path, help="M2 시험 문장 parquet (sentence_id, question, sentence, gold_label [, answer_id])")
    ap.add_argument("--smoke", action="store_true", help="지어낸 문장 5개로 동작 확인 (결과는 *-smoke)")
    ap.add_argument("--dry_run", action="store_true", help="GPT를 부르지 않고 가짜 답으로 흐름만 확인 (결과는 *-dryrun)")
    ap.add_argument("--limit", type=int, help="앞에서 몇 문장만")
    ap.add_argument("--judges", nargs="+", choices=JUDGES, default=list(JUDGES))
    ap.add_argument("--team_preds", type=Path, help="M2 예측 parquet (sentence_id, pred_label, latency_ms)")
    ap.add_argument("--team_model", default="unknown", help="M2 모델 버전 (meta.json에 기록)")
    ap.add_argument("--server_krw_per_hour", type=float, default=0.0, help="AI 서버 시간당 비용(원), 팀 모델 비용 계산")
    ap.add_argument("--gpt_model", help="GPT 모델명")
    ap.add_argument("--price_in", type=float, help="입력 백만 토큰당 원")
    ap.add_argument("--price_out", type=float, help="출력 백만 토큰당 원")
    ap.add_argument("--monthly_cap_krw", type=float, help="이번 달 GPT 사용료 상한(원)")
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--no_temperature", action="store_true", help="temperature를 보내지 않음 (지원하지 않는 모델)")
    ap.add_argument("--max_output_tokens", type=int, help="출력 토큰 상한 (기본: 보내지 않음)")
    ap.add_argument("--k", type=int, default=common.TOP_K, help="gpt_rag 근거 수 (변경 안내: 1~3개, 별표 1 안에서)")
    ap.add_argument("--data_version", default=common.DATA_VERSION)
    ap.add_argument("--n_boot", type=int, default=N_BOOT, help="95%% 신뢰구간 부트스트랩 횟수 (0이면 구간 생략)")
    ap.add_argument("--boot_seed", type=int, default=BOOT_SEED)
    ap.add_argument("--gap_pp", type=float, default=GAP_PP, help="확장 1단계: GPT와 정확도 차이 허용 폭(%%p)")
    ap.add_argument("--stage", default="탐색", choices=common.STAGES)
    a = ap.parse_args()
    t0 = time.time()

    judges = list(dict.fromkeys(a.judges))
    if "team" in judges and a.team_preds is None:
        log.warning("--team_preds가 없어 team(M2)을 건너뜁니다")
        judges.remove("team")
    gpt_kinds = [j for j in judges if j != "team"]
    if gpt_kinds and not a.dry_run:
        need = [n for n in ("gpt_model", "price_in", "price_out", "monthly_cap_krw") if getattr(a, n) is None]
        if need:
            raise SystemExit("GPT를 부르려면 " + ", ".join(f"--{n}" for n in need) + " 이(가) 필요합니다")
    if not judges:
        raise SystemExit("실행할 판정자가 없습니다")

    df = load_input(a.input, a.smoke, allow_aihub_input=not gpt_kinds, limit=a.limit)   # team만이면 로컬 추론(외부 전송 없음)
    log.info("1/4 문장 %d개 %s, 판정자 %s", len(df), df["gold_label"].value_counts().to_dict(), judges)

    rows: list[dict] = []
    info: dict[str, Any] = {}
    prompt = Prompt.load()
    if "team" in judges:
        rows += team_rows(df, a.team_preds, a.server_krw_per_hour)
    if gpt_kinds:
        judge = GPTJudge(a.gpt_model or "dry-run", prompt, a.price_in or 0.0, a.price_out or 0.0,
                         a.monthly_cap_krw if a.monthly_cap_krw is not None else float("inf"),
                         None if a.no_temperature else a.temperature, a.max_output_tokens, dry_run=a.dry_run)
        log.info("2/4 GPT 판정 (%s, 지시문 %s…%s)", "가짜 답 · 호출 없음" if a.dry_run else judge.model,
                 prompt.sha256[:8], ", 응답 재사용" if not a.dry_run else "")
        if "gpt" in gpt_kinds:
            r, info["gpt"] = run_gpt(df, judge, "gpt")
            rows += r
        if "gpt_rag" in gpt_kinds:
            searcher, index_dir = load_searcher(a.data_version, a.smoke)
            if searcher is None:
                log.warning("근거 색인이 없어 gpt_rag를 건너뜁니다 (search_evidence.py build 먼저)")
                judges.remove("gpt_rag")
            else:
                evidence = rag_evidence(searcher, df["sentence"].tolist(), a.k)
                with_ev = float(np.mean([bool(h) for h in evidence])) if evidence else 0.0
                log.info("    gpt_rag 근거: %s만 · 근거가 붙은 문장 %.1f%% (AI Hub 근거는 외부 전송 불가)",
                         "·".join(RAG_SOURCES), 100 * with_ev)
                r, info["gpt_rag"] = run_gpt(df, judge, "gpt_rag", evidence)
                info["gpt_rag"].update(index_dir=str(index_dir), index_version=searcher.meta.get("index_version"),
                                       no_evidence_score=searcher.no_evidence_score, rag_sources=list(RAG_SOURCES),
                                       with_evidence_rate=round(with_ev, 4), no_evidence_rate=round(1.0 - with_ev, 4))
                rows += r
        info["new_gpt_calls"] = judge.new_calls

    res = pd.DataFrame(rows, columns=RESULT_COLUMNS + EXTRA_COLUMNS)
    log.info("3/4 수치 · 95%% 신뢰구간 (%s 단위 부트스트랩 %d번)", "답변" if cluster_unit(res) == "answer_id" else "문장", a.n_boot)
    metrics = summarize(res, a.n_boot, a.boot_seed)
    comparison = compare_to_team(res, a.n_boot, a.boot_seed, a.gap_pp)
    suffix = ("-smoke" if a.smoke else "") + ("-dryrun" if a.dry_run else "")
    out_dir = COMPARE_DIR / f"{time.strftime('%Y-%m-%d')}{suffix}"
    write_parquet(res, out_dir / "results.parquet")
    meta = {"run_at": now(), "team_model": a.team_model if "team" in judges else None,
            "gpt_model": a.gpt_model if gpt_kinds and not a.dry_run else None, "dry_run": a.dry_run,
            "prompt_file": PROMPT_FILE.name, "prompt_sha256": prompt.sha256, "labels": list(RISK),
            "temperature": None if a.no_temperature else a.temperature, "k": a.k, "rag_sources": list(RAG_SOURCES),
            "pii_rules_version": pii_masker().version,
            "price_in_krw_per_1m": a.price_in, "price_out_krw_per_1m": a.price_out,
            "monthly_cap_krw": a.monthly_cap_krw, "server_krw_per_hour": a.server_krw_per_hour,
            "input": str(a.input) if a.input else "smoke", "n_sentences": len(df),
            "gold_counts": df["gold_label"].value_counts().to_dict(), "judges": judges, "runs": info,
            "bootstrap": {"n_boot": a.n_boot, "seed": a.boot_seed, "level": CI_LEVEL, "unit": cluster_unit(res)},
            "gap_pp": a.gap_pp, "data_version": a.data_version, "git_commit": common.git_commit()}
    write_json(out_dir / "meta.json", meta)
    stats = {**{k: meta[k] for k in ("run_at", "team_model", "gpt_model", "dry_run", "prompt_sha256", "temperature", "k",
                                     "rag_sources", "n_sentences", "gold_counts", "judges", "bootstrap", "gap_pp",
                                     "git_commit")},
             "runs": {k: ({kk: vv for kk, vv in v.items() if kk != "index_dir"} if isinstance(v, dict) else v)
                      for k, v in info.items()},
             "metrics": metrics, "comparison": comparison, "results_dir": str(out_dir), "seconds": round(time.time() - t0, 1)}
    s_path = write_json(common.STATS_DIR / ("stats_m2_compare_smoke.json" if suffix else "stats_m2_compare.json"), stats)

    log.info("4/4 결과 (%s)", out_dir)
    for model, m in metrics.items():
        ci = m["ci95"] or {}
        log.info("  %-8s 정확도 %.3f%s  Macro-F1 %.3f%s  위험 재현율 %s  판정 불가 %.1f%%  평균 %.0fms  1,000건당 %.0f원  외부 전송 %s",
                 model, m["accuracy"], _fmt_ci(ci.get("accuracy")), m["macro_f1"], _fmt_ci(ci.get("macro_f1")),
                 "-" if m["risk_recall"] is None else f"{m['risk_recall']:.3f}{_fmt_ci(ci.get('risk_recall'))}",
                 100 * m["unparsed_rate"], m["latency_ms_mean"], m["cost_krw_per_1000"],
                 "예" if m["external_transfer"] else "아니오")
        safety = {n: m["per_type"][n] for n in ("응급 축소", "진료 회피") if m["per_type"][n]["n"]}
        if safety:
            log.info("           안전 핵심 재현율 %s  안전 문장 오경보 %s", "  ".join(
                f"{n} {v['recall']:.3f}{_fmt_ci(v['recall_ci95'])}" for n, v in safety.items()),
                "-" if m["safe_false_alarm"] is None else f"{m['safe_false_alarm']:.3f}{_fmt_ci(ci.get('safe_false_alarm'))}")
    for model, c in comparison.items():
        log.info("  team − %-7s 정확도 차이 %+.1f%%p%s → 비슷함(%.0f%%p 이내) %s · 빠름 %s · 쌈 %s ⇒ 확장 1단계 %s",
                 model, c["accuracy_diff_pp"], _fmt_ci(c["accuracy_diff_pp_ci95"], "%p"), c["gap_pp"],
                 _yes(c["accuracy_similar"]), _yes(c["faster"]), _yes(c["cheaper"]), "달성" if c["extension1_met"] else "미달")
    if not suffix:
        with mlflow_run("compare", run_name("compare"), {**{k: v for k, v in vars(a).items()}, "judges": judges,
                                                        "prompt_sha256": prompt.sha256}, stage=a.stage) as run:
            if run is not None:
                import mlflow  # noqa: PLC0415

                mlflow.log_metrics({f"{model}_{k}": float(v) for model, m in metrics.items() for k, v in m.items()
                                    if isinstance(v, (int, float)) and not isinstance(v, bool)})
                mlflow.log_metrics({f"diff_{model}_accuracy_pp": c["accuracy_diff_pp"] for model, c in comparison.items()})
                mlflow.log_artifact(str(s_path))
    log.info("숫자 → %s (%.0f초)", s_path, time.time() - t0)


if __name__ == "__main__":
    main()
