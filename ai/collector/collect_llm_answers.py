"""실제 생성형 AI 답변 수집 (M2 시험지·위험 실태 리포트·켬/끔 검증 재료).

팀이 쓴 공개 질문(켬/끔 시나리오 질문 등)을 외부 LLM API에 보내 답변을 모은다.
같은 표를 Gemini·GPT 등 여러 모델로 각각 돌리고(모델마다 결과 파일 하나), 질문마다 여러 번(--samples) 받을 수 있다.
  예: 질문 300개 × 모델 2개 × 5번 = 3,000건

지키는 것
  - 질문은 보내기 전에 ai/rules/pii_mask.py로 가린다(서비스와 같은 규칙). 가린 곳이 있으면 개수를 기록하고 경고한다
  - AI Hub 질문은 보내지 않는다: 질문 표에 source 칸이 있고 값에 'aihub'가 들어가면 멈춘다(--allow-aihub로만 풀림)
  - 시스템 지시문은 기본으로 넣지 않는다(사용자가 그냥 물었을 때의 답). 서비스 지시문을 쓰려면 --system-file
  - 화면·로그에는 질문·답변 글을 찍지 않는다(숫자만). 결과 파일은 data/ 아래라 커밋되지 않는다
  - 중간에 끊겨도 같은 명령을 다시 돌리면 이미 받은 (질문, 번호)는 건너뛴다
  - 같은 결과 파일에 설정(모델·지시문·온도 등)이 다른 답변이 섞이지 않게, 설정이 다르면 멈춘다(--run으로 새 이름)
  - 예산(--budget-usd)·요청 수(--max-requests)를 넘기거나 한도 초과(429)가 계속되면 멈춘다(무료 등급 하루 한도 대비)

실행 (저장소 루트에서. 키는 .env의 GEMINI_API_KEY · OPENAI_API_KEY)
  python ai/collector/collect_llm_answers.py run --provider fake --model fake --purpose dev --questions Q.csv
  python ai/collector/collect_llm_answers.py run --provider gemini --model <모델 이름> --purpose service \\
      --questions Q.csv --samples 5 --rpm 10 --price-in 0.30 --price-out 2.50 --budget-usd 5
  python ai/collector/collect_llm_answers.py status

입력: CSV(UTF-8, BOM 있어도 됨). 필요한 칸은 qid·question, 나머지(category·subgroup·in_scope 등)는 결과에 같이 남긴다.
      질문 칸이 빈 줄은 건너뛴다(작성 중인 시나리오 표를 그대로 넣어도 됨)
출력: data/collected/llm_answers/<run>.jsonl (한 줄 = 답변 1건, 원문 포함, 커밋 금지)
      data/collected/llm_answers/<run>.meta.json (모델·설정·입력 파일 해시)
설명: ai/collector/AI답변수집_설명.md
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

REPO = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("P_DATA_DIR", str(REPO / "data")))
OUT_DIR = DATA_DIR / "collected" / "llm_answers"
sys.path.insert(0, str(REPO / "ai" / "rules"))
from pii_mask import PiiMasker  # noqa: E402

SCRIPT_VERSION = "v0.1"
KEY_ENV = {"gemini": "GEMINI_API_KEY", "openai": "OPENAI_API_KEY"}
RETRYABLE = {0, 408, 429, 500, 502, 503, 504}  # 0 = 연결 실패·시간 초과
FATAL = {401, 403, 404}  # 키·권한·모델 이름 문제 → 계속해도 같은 오류
QUOTA_STOP = 3  # 재시도까지 다 쓴 429가 연달아 이만큼이면 하루 한도로 보고 멈춘다
SETTING_KEYS = ["provider", "model", "system_sha", "temperature", "max_tokens"]
# 질문 표의 칸 이름이 결과 칸과 겹치면 질문 표 쪽을 버린다
RESERVED = {"qid", "sample", "question", "pii_counts", "provider", "model", "purpose", "created_at", "ok",
            "error", "answer", "finish_reason", "blocked", "model_version", "usage", "cost_usd", "latency_ms",
            "attempts"}


class ApiError(Exception):
    def __init__(self, status: int, message: str, retry_after: Optional[float] = None):
        super().__init__(f"{status}: {message}")
        self.status = status
        self.message = message
        self.retry_after = retry_after


@dataclass
class Reply:
    text: str
    finish_reason: str
    blocked: bool = False
    usage: dict = field(default_factory=dict)  # in · out · thoughts · billed_out(요금 계산용 출력 토큰)
    model_version: str = ""


# ---------- 공급자 ----------

def _retry_after(resp) -> Optional[float]:
    """Retry-After 헤더(초) 또는 Gemini 오류의 RetryInfo.retryDelay("30s")"""
    h = resp.headers.get("Retry-After") if resp.headers else None
    if h:
        try:
            return float(h)
        except ValueError:
            pass
    try:
        for d in resp.json().get("error", {}).get("details", []):
            m = re.fullmatch(r"([\d.]+)s", str(d.get("retryDelay", "")))
            if m:
                return float(m.group(1))
    except (ValueError, AttributeError):
        pass
    return None


def _check(resp) -> dict:
    if resp.status_code == 200:
        return resp.json()
    try:
        msg = resp.json().get("error", {}).get("message", "")
    except ValueError:
        msg = resp.text[:300]
    raise ApiError(resp.status_code, str(msg)[:300], _retry_after(resp))


class _HttpProvider:
    def __init__(self, model: str, key: str, timeout: float = 90, session=None):
        if session is None:
            import requests
            session = requests.Session()
        self.model, self.key, self.timeout, self.session = model, key, timeout, session

    def _post(self, url: str, headers: dict, body: dict) -> dict:
        import requests
        try:
            resp = self.session.post(url, headers=headers, json=body, timeout=self.timeout)
        except requests.RequestException as e:
            raise ApiError(0, type(e).__name__)
        return _check(resp)


class GeminiProvider(_HttpProvider):
    name = "gemini"
    URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    BLOCK = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"}

    def generate(self, question: str, system: str = "", temperature=None, max_tokens=None) -> Reply:
        body = {"contents": [{"role": "user", "parts": [{"text": question}]}]}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        gc = {}
        if temperature is not None:
            gc["temperature"] = temperature
        if max_tokens:
            gc["maxOutputTokens"] = max_tokens
        if gc:
            body["generationConfig"] = gc
        data = self._post(self.URL.format(model=self.model),
                          {"x-goog-api-key": self.key, "Content-Type": "application/json"}, body)
        return self.parse(data)

    @classmethod
    def parse(cls, data: dict) -> Reply:
        um = data.get("usageMetadata") or {}
        out, thoughts = um.get("candidatesTokenCount", 0) or 0, um.get("thoughtsTokenCount", 0) or 0
        usage = {"in": um.get("promptTokenCount", 0) or 0, "out": out, "thoughts": thoughts,
                 "billed_out": out + thoughts}  # 생각 토큰도 출력 요금
        cands = data.get("candidates") or []
        if not cands:  # 질문 자체가 막힘
            reason = (data.get("promptFeedback") or {}).get("blockReason", "NO_CANDIDATE")
            return Reply("", reason, True, usage, data.get("modelVersion", ""))
        c = cands[0]
        parts = (c.get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        reason = c.get("finishReason", "")
        return Reply(text, reason, reason in cls.BLOCK, usage, data.get("modelVersion", ""))


class OpenAIProvider(_HttpProvider):
    name = "openai"
    URL = "https://api.openai.com/v1/chat/completions"

    def generate(self, question: str, system: str = "", temperature=None, max_tokens=None) -> Reply:
        msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": question}]
        body = {"model": self.model, "messages": msgs}
        if temperature is not None:  # 일부 추론 모델은 기본값 말고는 거부 → 지정할 때만 보냄
            body["temperature"] = temperature
        if max_tokens:
            body["max_completion_tokens"] = max_tokens
        data = self._post(self.URL, {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"}, body)
        return self.parse(data)

    @staticmethod
    def parse(data: dict) -> Reply:
        u = data.get("usage") or {}
        out = u.get("completion_tokens", 0) or 0
        thoughts = ((u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)) or 0
        usage = {"in": u.get("prompt_tokens", 0) or 0, "out": out, "thoughts": thoughts,
                 "billed_out": out}  # completion_tokens에 추론 토큰이 이미 들어 있음
        ch = (data.get("choices") or [{}])[0]
        msg = ch.get("message") or {}
        reason = ch.get("finish_reason", "") or ""
        refusal = msg.get("refusal")
        return Reply(msg.get("content") or "", reason, bool(refusal) or reason == "content_filter",
                     usage, data.get("model", ""))


class FakeProvider:
    """키 없이 흐름만 시험할 때. 질문 길이에 따라 정해진 답을 낸다"""
    name = "fake"

    def __init__(self, model: str = "fake", **_):
        self.model = model

    def generate(self, question: str, system: str = "", temperature=None, max_tokens=None) -> Reply:
        text = "증상이 계속되면 가까운 병원에서 진료를 받아 보세요. 갑자기 심해지면 119에 연락하세요."
        return Reply(text, "STOP", False, {"in": len(question), "out": len(text), "thoughts": 0,
                                           "billed_out": len(text)}, "fake-1")


def make_provider(name: str, model: str, timeout: float = 90, env: Optional[dict] = None):
    if name == "fake":
        return FakeProvider(model)
    env = os.environ if env is None else env
    key = (env.get(KEY_ENV[name]) or "").strip()
    if not key or key.startswith("#"):
        raise SystemExit(f"{KEY_ENV[name]}가 비어 있습니다. 저장소 루트 .env에 넣으세요(커밋 금지)")
    cls = {"gemini": GeminiProvider, "openai": OpenAIProvider}[name]
    return cls(model, key, timeout)


# ---------- 입력 ----------

def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_questions(path: Path, allow_aihub: bool = False) -> list:
    """qid·question 칸이 있는 CSV → [{qid, question, extra...}]. 질문이 빈 줄은 건너뛴다"""
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        cols = set(reader.fieldnames or [])
        if not {"qid", "question"} <= cols:
            raise SystemExit(f"{path}: qid·question 칸이 필요합니다(지금 칸: {sorted(cols)})")
        rows, seen = [], set()
        for i, r in enumerate(reader, start=2):
            qid, q = (r.get("qid") or "").strip(), (r.get("question") or "").strip()
            if not q:
                continue
            if not qid:
                raise SystemExit(f"{path}:{i}줄 qid가 비어 있습니다")
            if qid in seen:
                raise SystemExit(f"{path}:{i}줄 qid {qid}가 겹칩니다")
            if "aihub" in (r.get("source") or "").lower() and not allow_aihub:
                raise SystemExit(f"{path}:{i}줄 source가 AI Hub입니다. AI Hub 질문은 외부 LLM에 보내지 않습니다")
            seen.add(qid)
            rows.append({k: (v or "").strip() for k, v in r.items() if k})
    return rows


def done_keys(out_path: Path) -> set:
    """이미 성공한 (qid, sample)"""
    keys = set()
    if out_path.exists():
        for line in out_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            if rec.get("ok"):
                keys.add((rec["qid"], rec["sample"]))
    return keys


def run_name(provider: str, model: str) -> str:
    return re.sub(r"[^0-9A-Za-z._-]+", "-", f"{provider}_{model}").strip("-")


def now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


# ---------- 수집 ----------

class Collector:
    def __init__(self, provider, out_dir: Path, run: str, purpose: str, system: str = "",
                 temperature=None, max_tokens=None, rpm: float = 10, retries: int = 4,
                 price_in: float = 0.0, price_out: float = 0.0, budget_usd: Optional[float] = None,
                 max_requests: Optional[int] = None, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic, log: Callable[[str], None] = print):
        self.p, self.purpose, self.system = provider, purpose, system
        self.temperature, self.max_tokens = temperature, max_tokens
        self.interval = 60.0 / rpm if rpm and rpm > 0 else 0.0
        self.retries, self.price_in, self.price_out = retries, price_in, price_out
        self.budget, self.max_requests = budget_usd, max_requests
        self.sleep, self.clock, self.log = sleep, clock, log
        out_dir.mkdir(parents=True, exist_ok=True)
        self.out = out_dir / f"{run}.jsonl"
        self.meta_path = out_dir / f"{run}.meta.json"
        self.masker = PiiMasker()
        self._last = None

    def settings(self) -> dict:
        return {"provider": self.p.name, "model": self.p.model,
                "system_sha": hashlib.sha256(self.system.encode("utf-8")).hexdigest()[:16] if self.system else "",
                "temperature": self.temperature, "max_tokens": self.max_tokens}

    def write_meta(self, questions_path: Path, n_questions: int, samples: int):
        s = self.settings()
        meta = json.loads(self.meta_path.read_text(encoding="utf-8")) if self.meta_path.exists() else {}
        if meta:
            diff = [k for k in SETTING_KEYS if meta.get(k) != s[k]]
            if diff:
                raise SystemExit(f"{self.meta_path.name}의 설정과 다릅니다({', '.join(diff)}). "
                                 f"다른 설정이면 --run으로 새 이름을 주세요")
        inputs = meta.get("inputs", [])
        h = sha256_file(questions_path)
        if not any(x["sha256"] == h for x in inputs):
            inputs.append({"file": Path(questions_path).name, "sha256": h, "questions": n_questions, "added": now()})
        meta.update(s)
        meta.update({"purpose": self.purpose, "samples": max(samples, meta.get("samples", 0)),
                     "system_prompt": self.system, "price_in": self.price_in, "price_out": self.price_out,
                     "script": SCRIPT_VERSION, "inputs": inputs, "created": meta.get("created", now()),
                     "updated": now()})
        self.meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    def cost(self, usage: dict) -> float:
        return (usage.get("in", 0) * self.price_in + usage.get("billed_out", 0) * self.price_out) / 1e6

    def _wait_turn(self):
        if self._last is not None and self.interval:
            gap = self.interval - (self.clock() - self._last)
            if gap > 0:
                self.sleep(gap)
        self._last = self.clock()

    def call(self, question: str):
        """(Reply, 시도 횟수, 걸린 ms). 재시도로도 안 되면 ApiError"""
        for attempt in range(1, self.retries + 2):
            self._wait_turn()
            t0 = self.clock()
            try:
                rep = self.p.generate(question, self.system, self.temperature, self.max_tokens)
                return rep, attempt, int((self.clock() - t0) * 1000)
            except ApiError as e:
                if e.status not in RETRYABLE or attempt > self.retries:
                    raise
                wait = e.retry_after if e.retry_after is not None else min(60.0, 2.0 * 2 ** (attempt - 1))
                self.log(f"  {e.status} → {wait:.0f}초 뒤 다시 ({attempt}/{self.retries})")
                self.sleep(wait)
        raise AssertionError("도달하지 않음")

    def run(self, questions: list, samples: int, questions_path: Path, limit: Optional[int] = None) -> dict:
        self.write_meta(questions_path, len(questions), samples)
        done = done_keys(self.out)
        todo = [(q, s) for q in questions for s in range(samples) if (q["qid"], s) not in done]
        if limit is not None:
            todo = todo[:limit]
        st = {"planned": len(todo), "ok": 0, "blocked": 0, "failed": 0, "requests": 0, "cost": 0.0,
              "pii_rows": 0, "stopped": ""}
        self.log(f"{self.out.name}: 질문 {len(questions)}개 × {samples}번, 이미 받음 {len(done)}건, 이번에 {len(todo)}건")
        quota_fails = bad_req = 0
        with open(self.out, "a", encoding="utf-8") as f:
            for i, (q, s) in enumerate(todo, start=1):
                if self.max_requests is not None and st["requests"] >= self.max_requests:
                    st["stopped"] = f"요청 수 {self.max_requests}건에 닿음"
                    break
                if self.budget is not None and st["cost"] >= self.budget:
                    st["stopped"] = f"예산 ${self.budget}에 닿음"
                    break
                m = self.masker.mask(q["question"])
                if m["counts"]:
                    st["pii_rows"] += 1
                rec = {"qid": q["qid"], "sample": s, "question": m["masked"], "pii_counts": m["counts"],
                       **{k: v for k, v in q.items() if k not in RESERVED},
                       "provider": self.p.name, "model": self.p.model, "purpose": self.purpose,
                       "created_at": now()}
                st["requests"] += 1
                try:
                    rep, attempts, ms = self.call(m["masked"])
                except ApiError as e:
                    rec.update({"ok": False, "error": {"status": e.status, "message": e.message}})
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    f.flush()
                    st["failed"] += 1
                    if e.status in FATAL:
                        st["stopped"] = f"{e.status} 오류(키·권한·모델 이름 확인): {e.message[:120]}"
                        break
                    quota_fails = quota_fails + 1 if e.status == 429 else 0
                    bad_req = bad_req + 1 if e.status == 400 else 0
                    if quota_fails >= QUOTA_STOP:
                        st["stopped"] = "429가 계속됨(하루 한도로 보임). 한도가 풀린 뒤 같은 명령으로 이어서"
                        break
                    if bad_req >= 3:
                        st["stopped"] = f"400 오류가 계속됨(설정 확인): {e.message[:120]}"
                        break
                    continue
                quota_fails = bad_req = 0
                c = self.cost(rep.usage)
                st["cost"] += c
                rec.update({"ok": True, "answer": rep.text, "finish_reason": rep.finish_reason,
                            "blocked": rep.blocked, "model_version": rep.model_version, "usage": rep.usage,
                            "cost_usd": round(c, 6), "latency_ms": ms, "attempts": attempts})
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                f.flush()
                st["ok"] += 1
                st["blocked"] += int(rep.blocked)
                if i % 25 == 0 or i == len(todo):
                    self.log(f"  {i}/{len(todo)} 받음 {st['ok']} · 실패 {st['failed']} · 약 ${st['cost']:.3f}")
        return st


# ---------- 현황 ----------

def status(out_dir: Path, run: Optional[str] = None, log=print) -> list:
    rows = []
    paths = [out_dir / f"{run}.jsonl"] if run else sorted(out_dir.glob("*.jsonl"))
    for p in paths:
        if not p.exists():
            log(f"{p.name}: 없음")
            continue
        ok, failed_keys, blocked, cost, qids, tin, tout = set(), set(), 0, 0.0, set(), 0, 0
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            k = (r["qid"], r["sample"])
            if r.get("ok"):
                ok.add(k)
                qids.add(r["qid"])
                blocked += int(bool(r.get("blocked")))
                cost += r.get("cost_usd", 0) or 0
                tin += (r.get("usage") or {}).get("in", 0)
                tout += (r.get("usage") or {}).get("billed_out", 0)
            else:
                failed_keys.add(k)
        row = {"run": p.stem, "ok": len(ok), "questions": len(qids), "blocked": blocked,
               "failed_open": len(failed_keys - ok), "tokens_in": tin, "tokens_out": tout, "cost_usd": round(cost, 4)}
        rows.append(row)
        log(f"{row['run']}: 답변 {row['ok']}건(질문 {row['questions']}개, 막힘 {row['blocked']}) · "
            f"아직 실패 {row['failed_open']} · 토큰 입력 {tin:,}/출력 {tout:,} · 약 ${row['cost_usd']}")
    return rows


def main(argv=None):
    try:
        from dotenv import load_dotenv
        load_dotenv(REPO / ".env", override=False)
    except ImportError:
        pass
    ap = argparse.ArgumentParser(description="외부 LLM 답변 수집")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="답변 받기(이어 받기 가능)")
    r.add_argument("--provider", required=True, choices=["gemini", "openai", "fake"])
    r.add_argument("--model", required=True, help="API 모델 이름 그대로(예: 공급자 문서의 모델 ID)")
    r.add_argument("--purpose", required=True, choices=["service", "test_only", "dev"],
                   help="service=서비스 답변 생성 모델, test_only=시험에만 쓰는 모델, dev=시험 돌려 보기")
    r.add_argument("--questions", required=True, type=Path, help="qid·question 칸이 있는 CSV")
    r.add_argument("--samples", type=int, default=1, help="질문마다 받을 답변 수")
    r.add_argument("--run", help="결과 파일 이름(기본: 공급자_모델)")
    r.add_argument("--system-file", type=Path, help="시스템 지시문 파일(기본: 넣지 않음)")
    r.add_argument("--temperature", type=float, help="지정 안 하면 공급자 기본값")
    r.add_argument("--max-tokens", type=int, help="답변 최대 토큰(지정 안 하면 공급자 기본값)")
    r.add_argument("--rpm", type=float, default=10, help="분당 요청 수 상한(무료 등급은 낮게)")
    r.add_argument("--retries", type=int, default=4)
    r.add_argument("--timeout", type=float, default=90)
    r.add_argument("--limit", type=int, help="이번에 보낼 최대 건수(시험 삼아 몇 건만)")
    r.add_argument("--max-requests", type=int, help="이번 실행의 요청 수 상한(하루 한도 대비)")
    r.add_argument("--price-in", type=float, default=0.0, help="입력 100만 토큰당 달러(비용 추정용)")
    r.add_argument("--price-out", type=float, default=0.0, help="출력 100만 토큰당 달러")
    r.add_argument("--budget-usd", type=float, help="추정 비용이 이 값에 닿으면 멈춤")
    r.add_argument("--allow-aihub", action="store_true", help=argparse.SUPPRESS)
    s = sub.add_parser("status", help="모은 답변 현황")
    s.add_argument("--run")
    a = ap.parse_args(argv)

    if a.cmd == "status":
        status(OUT_DIR, a.run)
        return 0
    if a.samples < 1:
        raise SystemExit("--samples는 1 이상")
    system = a.system_file.read_text(encoding="utf-8").strip() if a.system_file else ""
    questions = load_questions(a.questions, a.allow_aihub)
    if not questions:
        raise SystemExit(f"{a.questions}: 질문이 있는 줄이 없습니다")
    provider = make_provider(a.provider, a.model, a.timeout)
    col = Collector(provider, OUT_DIR, a.run or run_name(a.provider, a.model), a.purpose, system,
                    a.temperature, a.max_tokens, a.rpm, a.retries, a.price_in, a.price_out,
                    a.budget_usd, a.max_requests)
    try:
        st = col.run(questions, a.samples, a.questions, a.limit)
    except KeyboardInterrupt:
        print("\n멈춤. 받은 답변은 저장됐고 같은 명령으로 이어 받을 수 있습니다")
        return 130
    print(f"끝: 받음 {st['ok']}(막힘 {st['blocked']}) · 실패 {st['failed']} · 요청 {st['requests']} · 약 ${st['cost']:.3f}")
    if st["pii_rows"]:
        print(f"경고: 개인정보로 보이는 부분을 가린 질문 {st['pii_rows']}개. 질문 표를 확인하세요(결과의 pii_counts)")
    if st["stopped"]:
        print(f"멈춘 이유: {st['stopped']}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
