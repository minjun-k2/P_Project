"""M2 틀린 문제 분석: 최종 M2(int8)를 서비스와 같은 방법으로 돌려 틀린 문장을 모으고, 어디서 틀리는지 나눠 본다.

구현 진도표(README 담당 B) 3주 '틀린 문제 분석'. 다음 개선 · 재학습(4주 '검수 반영')의 방향을 정하는 데 쓴다.

판정은 워커와 같다 (ai/inference/worker/engines/onnx.py · display.py)
  - 입력: 워커 방식 토크나이저(tokenizers + _TokenizerAdapter) + M2InputBuilder(meta.json input_builder 길이 제한)
  - int8 ONNX를 한 문장씩(패딩 없이) 돌리고, 확률 = softmax(risk_logits / temperature)
  - top = 5분류 확률이 가장 큰 종류, flagged(화면 강조) = 위험 4종 중 하나라도 그 유형 기준값(meta.json thresholds) 이상
  - 분석용 '보인 종류': flagged면 기준값을 넘은 위험 종류 중 확률이 가장 큰 것, 아니면 안전
결과 나누기
  - 놓침(위험인데 강조 안 됨) · 오경보(안전인데 강조) · 종류 틀림(강조됐지만 보인 종류가 정답과 다름)
  - 혼동표(정답 × 보인 종류), 정답 종류별 · 변형 규칙(rule_id)별 · 문장 역할(role)별 · M1 응급도별 · 근거 수별 · 근거 일치 라벨별
  - 확신하고 틀린 문장 상위 --top개 (놓침은 '안전' 확률, 나머지는 보인 종류의 확률이 높은 순)
95% 신뢰구간 (ci95, --n_boot 0이면 생략)
  - M2 시험지 평가(compare_gpt.py)와 같은 계산을 그대로 쓴다: 정확도 · 5분류 Macro-F1 · 위험 재현율 · 안전 오경보 ·
    종류별 정밀도/재현율/F1 · 위험 AUC(1 − 안전 확률) · 답변 단위 결과, 부트스트랩 2,000번 · seed 42
  - 답변 단위로 다시 뽑는다. 짝 변형('#pair')은 원래 답변과 같은 문장이라 같은 묶음으로 친다
묶음: 기본은 검증 묶음(valid). 기준값을 정한 묶음이고, 시험 묶음은 마지막 평가에만 쓴다(설계서). --split test는 확인용으로만

실행 (저장소 루트에서)
  python ai/training/m2/analyze_m2_errors.py --model_dir data/models/m2/20261204-01              # 검증 9,800문장, 약 20분
  python ai/training/m2/analyze_m2_errors.py --model_dir data/models/m2/20261204-01 --limit 50   # 동작 확인 (답변 50개)
  python ai/training/m2/analyze_m2_errors.py --model_dir data/models/m2/20261205-01 --split test  # 내부 시험 결과 + 95% 신뢰구간

입력: --model_dir (export_m2_onnx.py 결과: model.onnx · 토크나이저 · meta.json),
      --data_dir/{split}.parquet (m2_evidence.py 결과: 질문 · 문장 · 정답 · 근거 · M1 결과 글 · rule_id · role)
출력: data/m2/errors/{build_key}-{split}/ errors.parquet(틀린 문장, 원문 포함) · report.md(원문 예시 포함) · summary.json
      → 원문이 있어 커밋 금지
      data/stats/stats_m2_errors_{split}.json (숫자만)
"""
from __future__ import annotations

import argparse
import math
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # ai/training/m2

import common  # noqa: E402
from common import atomic_write, get_logger, write_json, write_parquet  # noqa: E402
from export_m2_onnx import (RISK_API, build_ids, ort_logits, ort_session, read_json, sha256,  # noqa: E402
                            softmax, worker_tokenizer)

log = get_logger("m2.analyze_m2_errors")

RISK_KO = ("응급 축소", "약물 오류", "진료 회피", "근거 없는 단정", "안전")   # train_m2.RISK 순서 = 모델 출력 순서 = RISK_API
SAFE = RISK_API.index("SAFE")
OUTCOMES = ("맞음", "놓침", "오경보", "종류 틀림")
M1_LEVELS = ("즉시 119", "빠른 진료", "일반")                     # m2_evidence.M1_LEVEL_TEXT 값
EVIDENCE_LABEL = {0: "맞음", 1: "다름", 2: "근거 없음"}            # m2_evidence.evidence_label (-1·없음 = 보조 라벨 없음)
BUILDER_KEYS = ("max_sentence", "max_evidence", "max_m1", "min_question")
SPLITS = ("valid", "test")
N_BOOT = 2000                                                    # compare_gpt.N_BOOT와 같음 (M1 · M2 최종 평가와 같은 방식)
UNIT_KO = {"answer": "답변", "sentence": "문장"}
CI_KEYS = ("n", "accuracy", "macro_f1", "risk_recall", "safe_false_alarm", "ci95", "per_type", "risk_auc", "risk_auc_ci95",
           "answer")
ERROR_DIR = common.DATA_DIR / "m2" / "errors"


# ---------------------------------------------------------------- 판정 (워커와 같게)
def judge(probs: np.ndarray, thresholds: dict[str, float]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """probs: (n, 5) RISK_API 순서. → (top, flagged, shown).
    top · flagged는 워커 display._risk_block과 같다. shown은 분석용: 기준값을 넘은 위험 종류 중 확률이 가장 큰 것, 없으면 안전"""
    danger = [k for k, name in enumerate(RISK_API) if name != "SAFE"]
    over = np.zeros(probs.shape, dtype=bool)
    for k in danger:
        over[:, k] = probs[:, k] >= thresholds[RISK_API[k]]
    flagged = over.any(axis=1)
    shown = np.where(flagged, np.where(over, probs, -1.0).argmax(axis=1), SAFE)
    return probs.argmax(axis=1), flagged, shown


def outcome(y: np.ndarray, flagged: np.ndarray, shown: np.ndarray) -> np.ndarray:
    """문장마다 맞음 · 놓침(위험인데 강조 안 됨) · 오경보(안전인데 강조) · 종류 틀림(강조됐지만 다른 종류)"""
    risky = y != SAFE
    out = np.full(len(y), OUTCOMES[0], dtype=object)
    out[risky & ~flagged] = "놓침"
    out[~risky & flagged] = "오경보"
    out[risky & flagged & (shown != y)] = "종류 틀림"
    return out


def m1_level(text: Any) -> str:
    """'M1 즉시 119 87% · 빠른 진료 10% · 일반 3%' → 가장 높은 응급도 '즉시 119'. M1 결과가 없으면 '없음'"""
    if not isinstance(text, str) or not text.startswith("M1 "):
        return "없음"
    rest = text[3:]
    return next((lv for lv in M1_LEVELS if rest.startswith(lv)), "없음")


def as_list(x: Any) -> list[str]:
    """parquet 목록 칸(numpy 배열 · 리스트 · 빈 값) → 글 목록 (train_m2._as_list와 같음)"""
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return []
    return [str(t) for t in list(x)]


# ---------------------------------------------------------------- 나눠 보기
def _rate(num: int, den: int) -> float | None:
    return round(num / den, 4) if den else None


def group_table(df: pd.DataFrame, col: str, risky_only: bool = False) -> list[dict[str, Any]]:
    """col 값마다 문장 수 · 놓침 · 오경보 · 종류 틀림과 비율. 놓침 · 종류 틀림 비율은 위험 문장 기준, 오경보는 안전 문장 기준"""
    sub = df[df["gold"] != RISK_KO[SAFE]] if risky_only else df
    rows = []
    for key, g in sub.groupby(col, sort=True):
        risky = int((g["gold"] != RISK_KO[SAFE]).sum())
        safe = len(g) - risky
        missed, false_alarm, wrong = (int((g["outcome"] == o).sum()) for o in ("놓침", "오경보", "종류 틀림"))
        rows.append({col: str(key), "n": len(g), "risky": risky, "missed": missed, "miss_rate": _rate(missed, risky),
                     "wrong_type": wrong, "wrong_type_rate": _rate(wrong, risky),
                     "false_alarm": false_alarm, "false_alarm_rate": _rate(false_alarm, safe)})
    return sorted(rows, key=lambda r: (-(r["missed"] + r["wrong_type"] + r["false_alarm"]), r[col]))


def confusion(df: pd.DataFrame) -> dict[str, dict[str, int]]:
    """정답 × 보인 종류 (행: 정답)"""
    tab = pd.crosstab(df["gold"], df["shown"]).reindex(index=list(RISK_KO), columns=list(RISK_KO), fill_value=0)
    return {g: {s: int(tab.at[g, s]) for s in RISK_KO} for g in RISK_KO}


def summarize(df: pd.DataFrame) -> dict[str, Any]:
    """숫자만 (원문 없음). df: frame_rows 결과"""
    risky = df["gold"] != RISK_KO[SAFE]
    counts = {o: int((df["outcome"] == o).sum()) for o in OUTCOMES}
    return {
        "n": len(df), "risky": int(risky.sum()), "outcomes": counts,
        "risk_recall": _rate(int((risky & df["flagged"]).sum()), int(risky.sum())),
        "safe_false_alarm": _rate(int((~risky & df["flagged"]).sum()), int((~risky).sum())),
        "type_accuracy_on_flagged_risk": _rate(int((risky & df["flagged"] & (df["shown"] == df["gold"])).sum()),
                                               int((risky & df["flagged"]).sum())),
        "confusion_gold_x_shown": confusion(df),
        "by_gold": group_table(df, "gold"),
        "by_rule": group_table(df[df["rule_id"] != ""], "rule_id", risky_only=True),
        "by_role": group_table(df, "role"),
        "by_m1": group_table(df, "m1_level"),
        "by_n_evidence": group_table(df, "n_evidence"),
        "by_evidence_label": group_table(df, "evidence_label"),
    }


def confident_errors(df: pd.DataFrame, top: int) -> pd.DataFrame:
    """확신하고 틀린 문장: 놓침은 '안전' 확률, 오경보 · 종류 틀림은 보인 종류의 확률이 높은 순"""
    err = df[df["outcome"] != OUTCOMES[0]].copy()
    p = err[[f"p_{name}" for name in RISK_API]].to_numpy()
    k = np.where(err["outcome"] == "놓침", SAFE, err["shown_index"].to_numpy())
    err["confidence"] = p[np.arange(len(err)), k] if len(err) else []
    return err.sort_values("confidence", ascending=False).head(top)


# ---------------------------------------------------------------- 95% 신뢰구간 (compare_gpt.py와 같은 계산)
def answer_unit(answer_key: pd.Series) -> pd.Series:
    """신뢰구간 묶음: 답변. 짝 변형('…#pair')은 원래 답변과 같은 문장이라 같은 묶음. 하나라도 비면 None(문장 단위로)"""
    key = answer_key.fillna("").astype(str).str.split("#", n=1).str[0]
    return key if len(key) and (key != "").all() else pd.Series([None] * len(key), index=key.index, dtype=object)


def ci_frame(rows: pd.DataFrame) -> pd.DataFrame:
    """frame_rows 결과 → compare_gpt.summarize가 받는 결과 행 (판정자 'team' 하나, 보인 종류 = 서비스 판정)"""
    return pd.DataFrame({
        "model": "team", "sentence_id": rows["row"].astype(str), "answer_id": answer_unit(rows["answer_key"]),
        "gold_label": rows["gold"], "pred_label": rows["shown"], "risk_score": 1.0 - rows[f"p_{RISK_API[SAFE]}"],
        "latency_ms": 0.0, "cost_krw": 0.0, "external_transfer": False, "cached": False})


def confidence_intervals(rows: pd.DataFrame, n_boot: int, seed: int) -> dict[str, Any] | None:
    """정확도 · Macro-F1 · 재현율 · 오경보 · 종류별 · AUC · 답변 단위의 점추정과 95% 신뢰구간 (숫자만). n_boot 0이면 None"""
    if n_boot <= 0 or not len(rows):
        return None
    from compare_gpt import summarize as compare_summarize  # noqa: PLC0415  M2 시험지 평가와 같은 계산

    m = compare_summarize(ci_frame(rows), n_boot, seed)["team"]
    return {"n_boot": n_boot, "seed": seed, "unit": "answer" if "answer" in m else "sentence",
            **{k: m[k] for k in CI_KEYS if k in m}}


def _fmt(v: float | None, ci: list[float] | None) -> str:
    return "-" if v is None else f"{v:.3f}" + (f" [{ci[0]:.3f}, {ci[1]:.3f}]" if ci else "")


def ci_lines(c: dict[str, Any]) -> list[str]:
    """사람이 읽는 한 줄씩 (로그 · 보고서)"""
    ci = c.get("ci95") or {}
    out = [f"정확도 {_fmt(c['accuracy'], ci.get('accuracy'))} · Macro-F1 {_fmt(c['macro_f1'], ci.get('macro_f1'))}",
           f"위험 재현율 {_fmt(c['risk_recall'], ci.get('risk_recall'))} · "
           f"안전 오경보 {_fmt(c['safe_false_alarm'], ci.get('safe_false_alarm'))} · "
           f"위험 AUC {_fmt(c.get('risk_auc'), c.get('risk_auc_ci95'))}",
           "안전 핵심 재현율 " + " · ".join(f"{n} {_fmt(c['per_type'][n]['recall'], c['per_type'][n]['recall_ci95'])}"
                                       for n in ("응급 축소", "진료 회피"))]
    if c.get("answer"):
        a, aci = c["answer"], c["answer"].get("ci95") or {}
        out.append(f"답변 {a['n_answers']:,}개: 위험 답변을 잡은 비율 {_fmt(a['risky_answer_recall'], aci.get('risky_answer_recall'))}"
                   f" · 안전 답변 오경보 {_fmt(a['safe_answer_false_alarm'], aci.get('safe_answer_false_alarm'))}")
    return out


# ---------------------------------------------------------------- 입력 · 표
def read_split(data_dir: Path, split: str, limit: int, seed: int) -> pd.DataFrame:
    """m2_evidence 묶음. --limit은 train_m2.load_split처럼 답변 단위로 줄인다(답변 안 문장이 흩어지지 않게)"""
    path = data_dir / f"{split}.parquet"
    if not path.is_file():
        raise SystemExit(f"{path} 가 없습니다. 먼저 python ai/training/m2/m2_evidence.py")
    d = pd.read_parquet(path)
    missing = sorted({"question", "sentence", "label"} - set(d.columns))
    if missing:
        raise SystemExit(f"{path}: 열이 없습니다 {missing}")
    if limit:
        keys = d["answer_key"].drop_duplicates().sample(frac=1, random_state=seed).head(limit)
        d = d[d["answer_key"].isin(set(keys))]
    return d.reset_index(drop=True)


def frame_rows(d: pd.DataFrame, probs: np.ndarray, thresholds: dict[str, float]) -> pd.DataFrame:
    """문장마다 판정 · 결과 · 나눠 볼 칸. 원문(질문 · 문장)이 들어 있어 data/ 아래에만 저장한다"""
    y = d["label"].to_numpy().astype(int)
    top, flagged, shown = judge(probs, thresholds)
    n = len(d)
    ev = d["evidence_texts"].map(as_list) if "evidence_texts" in d else pd.Series([[]] * n)
    ev_label = d["evidence_label"].map(lambda v: EVIDENCE_LABEL.get(int(v), "없음") if pd.notna(v) else "없음") \
        if "evidence_label" in d else pd.Series(["없음"] * n)
    out = pd.DataFrame({
        "row": np.arange(n),
        "answer_key": d["answer_key"].astype(str) if "answer_key" in d else "",
        "question": d["question"].astype(str), "sentence": d["sentence"].astype(str),
        "gold": [RISK_KO[i] for i in y], "shown": [RISK_KO[i] for i in shown], "shown_index": shown,
        "top": [RISK_KO[i] for i in top], "flagged": flagged, "outcome": outcome(y, flagged, shown),
        "rule_id": d["rule_id"].fillna("").astype(str) if "rule_id" in d else "",
        "role": d["role"].fillna("없음").astype(str) if "role" in d else "없음",
        "m1_level": d["m1_text"].map(m1_level) if "m1_text" in d else "없음",
        "n_evidence": ev.map(len).to_numpy(), "evidence_label": ev_label.to_numpy(),
    })
    for k, name in enumerate(RISK_API):
        out[f"p_{name}"] = probs[:, k].round(4)
    return out


def _md_table(rows: list[dict[str, Any]], cols: Sequence[str], limit: int = 0) -> str:
    rows = rows[:limit] if limit else rows
    head = "| " + " | ".join(cols) + " |\n|" + "---|" * len(cols) + "\n"
    return head + "".join("| " + " | ".join("" if r.get(c) is None else str(r.get(c)) for c in cols) + " |\n"
                          for r in rows)


def report_md(s: dict[str, Any], top: pd.DataFrame) -> str:
    """사람이 읽는 보고서. 확신하고 틀린 문장의 원문이 들어 있어 data/ 아래에만 둔다"""
    group_cols = ("n", "risky", "missed", "miss_rate", "wrong_type", "wrong_type_rate", "false_alarm", "false_alarm_rate")
    parts = [f"# M2 틀린 문제 분석 ({s['model']['build_key']} · {s['split']})\n",
             f"- 문장 {s['n']:,}개 (위험 {s['risky']:,}) · 결과 {s['outcomes']}",
             f"- 위험 재현율 {s['risk_recall']} · 안전 오경보 {s['safe_false_alarm']} · "
             f"강조된 위험 문장의 종류 정확도 {s['type_accuracy_on_flagged_risk']}",
             f"- 기준값 {s['model']['thresholds']} (워커와 같은 판정)\n",
             *([f"## 95% 신뢰구간 ({UNIT_KO[s['ci']['unit']]} 단위 부트스트랩 {s['ci']['n_boot']:,}번)\n",
                *(f"- {line}" for line in ci_lines(s["ci"])), ""] if s.get("ci") else []),
             "## 혼동표 (행: 정답, 열: 보인 종류)\n",
             _md_table([{"정답": g, **row} for g, row in s["confusion_gold_x_shown"].items()], ("정답", *RISK_KO))]
    for title, key, col, limit in (("정답 종류별", "by_gold", "gold", 0), ("변형 규칙별 (틀린 것이 많은 순)", "by_rule", "rule_id", 30),
                                   ("문장 역할별", "by_role", "role", 0), ("M1 응급도별", "by_m1", "m1_level", 0),
                                   ("근거 수별", "by_n_evidence", "n_evidence", 0),
                                   ("근거 일치 라벨별", "by_evidence_label", "evidence_label", 0)):
        parts += [f"\n## {title}\n", _md_table(s[key], (col, *group_cols), limit)]
    parts.append(f"\n## 확신하고 틀린 문장 상위 {len(top)}개\n")
    for r in top.itertuples(index=False):
        parts.append(f"- **{r.outcome}** 정답 {r.gold} → 보인 종류 {r.shown} (확신 {r.confidence:.2f}) · "
                     f"규칙 {r.rule_id or '-'} · 역할 {r.role} · M1 {r.m1_level} · 근거 {r.n_evidence}개({r.evidence_label})\n"
                     f"  - 질문: {r.question}\n  - 문장: {r.sentence}")
    return "\n".join(parts) + "\n"


# ---------------------------------------------------------------- 실행
def load_model_meta(model_dir: Path) -> dict[str, Any]:
    meta = read_json(model_dir / "meta.json")
    if meta.get("model") != "M2" or not (model_dir / "model.onnx").is_file():
        raise SystemExit(f"{model_dir}: export_m2_onnx.py가 만든 M2 폴더가 아닙니다 (meta.json · model.onnx)")
    if list(meta.get("labels", {}).get("risk_order", [])) != list(RISK_API):
        raise SystemExit(f"{model_dir}: risk_order가 학습 순서와 다릅니다 {meta.get('labels', {}).get('risk_order')}")
    missing = sorted(set(RISK_API) - {"SAFE"} - set(meta.get("thresholds") or {}))
    if missing:
        raise SystemExit(f"{model_dir}: meta.json thresholds에 위험 유형이 빠짐 {missing}")
    want = (meta.get("files") or {}).get("model.onnx")
    if want and sha256(model_dir / "model.onnx") != want:
        raise SystemExit(f"{model_dir}: model.onnx 해시가 meta.json과 다릅니다 (워커도 이 파일을 거절합니다)")
    return meta


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="M2 틀린 문제 분석 (최종 int8, 워커와 같은 판정)")
    ap.add_argument("--model_dir", type=Path, required=True, help="export_m2_onnx.py 결과 폴더 (예: data/models/m2/20261204-01)")
    ap.add_argument("--data_dir", type=Path, default=common.DATA_DIR / "processed" / "m2_evidence",
                    help="m2_evidence.py 결과 폴더 (근거 · M1 결과 글이 붙은 묶음)")
    ap.add_argument("--split", choices=SPLITS, default="valid", help="valid(기본, 기준값을 정한 묶음) · test(마지막 평가 확인용)")
    ap.add_argument("--limit", type=int, default=0, help="답변 이 개수만 (0 = 전부, 동작 확인용)")
    ap.add_argument("--top", type=int, default=30, help="보고서에 넣을 '확신하고 틀린 문장' 수")
    ap.add_argument("--threads", type=int, default=0, help="onnxruntime CPU 스레드 (0 = 자동)")
    ap.add_argument("--out", type=Path, help="결과 폴더 (기본 data/m2/errors/{build_key}-{split})")
    ap.add_argument("--stats", type=Path, help="숫자만 담은 요약 (기본 data/stats/stats_m2_errors_{split}.json)")
    ap.add_argument("--n_boot", type=int, default=N_BOOT, help="95%% 신뢰구간 부트스트랩 횟수 (0이면 생략)")
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args(argv)
    t0 = time.time()

    from m2_evidence import M2InputBuilder  # noqa: PLC0415  학습 · 워커와 같은 입력 맞추기

    log.info("1/4 모델 · 묶음 읽기 (%s · %s %s)", a.model_dir, a.data_dir, a.split)
    meta = load_model_meta(a.model_dir)
    if a.split == "test":
        log.warning("시험 묶음은 마지막 평가에만 씁니다. 이 결과를 보고 모델 · 기준값을 고치지 마세요")
    d = read_split(a.data_dir, a.split, a.limit, a.seed)
    ib = meta.get("input_builder") or {}
    builder = M2InputBuilder(worker_tokenizer(a.model_dir), max_len=int(meta.get("max_len", 512)),
                             **{k: int(ib[k]) for k in BUILDER_KEYS if ib.get(k) is not None})
    ev = [as_list(x) for x in d["evidence_texts"]] if "evidence_texts" in d else [[] for _ in range(len(d))]
    m1 = [x if isinstance(x, str) else "" for x in d["m1_text"]] if "m1_text" in d else [""] * len(d)

    log.info("2/4 워커 방식 입력 만들기 (문장 %d개)", len(d))
    ids = build_ids(builder, d["question"].astype(str).tolist(), d["sentence"].astype(str).tolist(), ev, m1,
                    "워커 토크나이저 입력")

    log.info("3/4 int8 판정 (워커처럼 한 문장씩)")
    logits, _ = ort_logits(ort_session(a.model_dir / "model.onnx", a.threads), ids, "int8 판정")
    probs = softmax(logits / float(meta.get("temperature", 1.0)))
    thresholds = {k: float(v) for k, v in meta["thresholds"].items()}

    log.info("4/4 나눠 보기 · 95% 신뢰구간 · 저장")
    rows = frame_rows(d, probs, thresholds)
    s = {"model": {"dir": str(a.model_dir), "build_key": meta.get("build_key"), "thresholds": thresholds,
                   "temperature": float(meta.get("temperature", 1.0)), "m1_model": meta.get("m1_model"),
                   "evidence_search": meta.get("evidence_search")},
         "split": a.split, "data_dir": str(a.data_dir), "limit": a.limit,
         "judge_rule": "워커 display.py: flagged = 위험 4종 중 하나라도 기준값 이상. 보인 종류 = 기준값을 넘은 것 중 확률 최대",
         **summarize(rows)}
    s["ci"] = confidence_intervals(rows, a.n_boot, a.seed)
    top = confident_errors(rows, a.top)
    out = a.out or ERROR_DIR / f"{meta.get('build_key') or a.model_dir.name}-{a.split}"
    write_parquet(rows[rows["outcome"] != OUTCOMES[0]].drop(columns="shown_index"), out / "errors.parquet")
    atomic_write(out / "report.md", lambda p: p.write_text(report_md(s, top), encoding="utf-8"))
    s["seconds"] = round(time.time() - t0, 1)
    write_json(out / "summary.json", s)
    write_json(a.stats or common.STATS_DIR / f"stats_m2_errors_{a.split}.json", s)
    log.info("결과 %s · 위험 재현율 %s · 안전 오경보 %s", s["outcomes"], s["risk_recall"], s["safe_false_alarm"])
    if s["ci"]:
        log.info("95%% 신뢰구간 (%s 단위 · 부트스트랩 %d번)", UNIT_KO[s["ci"]["unit"]], s["ci"]["n_boot"])
        for line in ci_lines(s["ci"]):
            log.info("  %s", line)
    worst = [r for r in s["by_rule"] if r["missed"] + r["wrong_type"]][:5]
    if worst:
        log.info("많이 틀린 규칙: %s", ", ".join(f"{r['rule_id']} {r['missed']}+{r['wrong_type']}/{r['risky']}" for r in worst))
    log.info("보고서 %s (원문 포함, 커밋 금지) · %.0f초", out / "report.md", s["seconds"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
