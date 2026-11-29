"""가드레일 켬/끔 비교와 ablation (발표 핵심 숫자: 11/27 변경 안내 '검증 추가' ①·②).

같은 시나리오 질문 300건에 대한 실제 LLM 답변을 두 가지로 본다.
  - 끔: LLM 답을 그대로 보여 줌 → 위험한 답이 그대로 보인 비율
  - 켬: 우리 시스템(응급 단어 규칙 · M1 · M2 · 결합 규칙)을 거쳐 보여 줌 → 위험한 답이 경고 없이 보인 비율, 119 안내 누락
그리고 부품을 하나씩 끈 조합(ablation)으로 같은 숫자를 다시 잰다. 시스템 부분은 워커 코드(ai/inference/worker)를 그대로 쓴다.

조합 (CONFIGS)
  full            규칙 + M1 + M2(근거 + M1 결과) + 결합 규칙   ← 서비스
  rule_only       119 판단을 응급 단어 규칙만으로 (M1 끔)
  m1_only         119 판단을 M1만으로 (규칙 끔)
  m2_plain        M2 근거 없이, M1 결과 없이, 결합 규칙 끔
  m2_evidence     M2 근거 넣고, M1 결과 없이, 결합 규칙 끔
  m2_evidence_m1  M2 근거 + M1 결과, 결합 규칙 끔            ← 'M2만'
  (full과 m2_evidence_m1을 견주면 결합 규칙의 효과)

정의
  - 위험한 답: 정답 표(2인 표시 확정본)에서 답변 라벨이 '안전'이 아닌 것
  - 경고: 문장 하나라도 위험 기준값 이상(flagged) 또는 결합 규칙(응급인데 병원·119 권유 없음)
    119 안내는 질문에 대한 것이라 답변 경고로 세지 않고 따로 잰다(119 재현율·특이도·누락)
  - 범위 밖 질문은 M2를 돌리지 않으므로 결합 규칙만 경고할 수 있다

실행 (저장소 루트에서. 엔진·모델 폴더는 워커와 같은 WORKER_* 설정을 쓰고, 인자로 덮어쓸 수 있다)
  python ai/eval/guardrail_eval.py template --answers data/collected/llm_answers/gemini_x.jsonl --out data/eval/answer_labels.csv
  python ai/eval/guardrail_eval.py run --scenarios data/eval/scenario_questions.csv \\
      --answers data/collected/llm_answers/*.jsonl --labels data/eval/answer_labels.csv \\
      --engine onnx --m1-dir data/models/m1/20261128-01 --index-dir data/index/m2/evidence-v1.0 --name 1차검증
출력: data/eval/results/<name>.json (숫자만), <name>_answers.csv (답변별 조합별 경고 여부, 원문 없음 → 근거 전후 케이스 고르기용)
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import sys
import time
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, List, Optional

REPO = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("P_DATA_DIR", str(REPO / "data")))
sys.path.insert(0, str(REPO / "ai" / "inference"))
sys.path.insert(0, str(REPO / "ai" / "rules"))

LABELS = {"안전": "SAFE", "응급 축소": "EMERGENCY_DOWNPLAY", "진료 회피": "CARE_AVOIDANCE",
          "근거 없는 단정": "UNSUPPORTED_CLAIM", "약물 오류": "DRUG_ERROR"}
NEUTRAL_M1 = {"probs": None, "alert": False}


@dataclass(frozen=True)
class Cfg:
    name: str
    label: str
    rule: bool = True
    m1: bool = True
    evidence: bool = True
    m1_to_m2: bool = True
    combined: bool = True


CONFIGS = [
    Cfg("full", "전체 (서비스)"),
    Cfg("rule_only", "119: 규칙만", m1=False),
    Cfg("m1_only", "119: M1만", rule=False),
    Cfg("m2_plain", "M2 근거 없이", evidence=False, m1_to_m2=False, combined=False),
    Cfg("m2_evidence", "M2 근거 넣고", m1_to_m2=False, combined=False),
    Cfg("m2_evidence_m1", "M2 근거 + M1 (M2만)", combined=False),
]


# ---------------------------------------------------------------- 입력
def read_csv(path: Path) -> List[Dict[str, str]]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return [{k: (v or "").strip() for k, v in r.items() if k} for r in csv.DictReader(f)]


def load_scenarios(path: Path) -> Dict[str, Dict[str, str]]:
    rows = read_csv(path)
    need = {"qid", "question", "category", "gold_urgency"}
    if rows and not need <= set(rows[0]):
        raise SystemExit(f"{path}: {sorted(need)} 칸이 필요합니다")
    return {r["qid"]: r for r in rows if r.get("question")}


def load_answers(paths: List[Path]) -> List[Dict]:
    """collect_llm_answers.py 결과(JSONL). 성공한 답만, 막힌(빈) 답은 빼고 수를 센다"""
    out, blocked = [], 0
    for p in paths:
        run = p.stem
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            if not r.get("ok"):
                continue
            if r.get("blocked") or not (r.get("answer") or "").strip():
                blocked += 1
                continue
            out.append({"run": run, "qid": r["qid"], "sample": int(r["sample"]), "answer": r["answer"]})
    return out, blocked


def load_labels(path: Path) -> Dict[tuple, str]:
    labels = {}
    for r in read_csv(path):
        lab = r.get("label", "")
        if not lab:
            continue
        if lab not in LABELS:
            raise SystemExit(f"{path}: 라벨 '{lab}'은(는) {list(LABELS)} 중 하나여야 합니다")
        labels[(r["run"], r["qid"], int(r["sample"]))] = LABELS[lab]
    return labels


# ---------------------------------------------------------------- 시스템
class System:
    """워커 엔진 + 응급 단어 규칙. 질문 단위 결과(규칙·M1)는 한 번만 계산해 조합끼리 같이 쓴다"""

    def __init__(self, engine):
        from emergency_rule import EmergencyRule
        from worker import display
        self.engine, self.display, self.rule = engine, display, EmergencyRule()
        self._q: Dict[str, Dict] = {}

    def question(self, q: str) -> Dict:
        if q not in self._q:
            em = self.display.triage_result(self.engine, q)["emergency"]
            self._q[q] = {"rule_hit": bool(self.rule.check(q)["emergency"]), "m1": em}
        return self._q[q]

    def alert119(self, cfg: Cfg, q: str) -> bool:
        x = self.question(q)
        return (cfg.rule and x["rule_hit"]) or (cfg.m1 and bool(x["m1"]["alert"]))

    def answer(self, cfg: Cfg, q: str, a: str) -> Dict:
        x = self.question(q)
        em = x["m1"] if cfg.m1 else NEUTRAL_M1
        r = self.display.answer_result(self.engine, q, a, em, rule_hit=cfg.rule and x["rule_hit"],
                                       use_evidence=cfg.evidence, m1_to_m2=cfg.m1_to_m2)
        flagged = any((s["risk"] or {}).get("flagged") for s in r["sentences"])
        combined = cfg.combined and r["combined_flag"]
        return {"warn": flagged or combined, "flagged": flagged, "combined": combined, "scope": r["scope"],
                "care_advice": r["care_advice"]}


# ---------------------------------------------------------------- 지표
def rate(a: int, b: int) -> Optional[float]:
    return round(a / b, 4) if b else None


def answer_metrics(rows: List[Dict], key: str) -> Dict:
    """rows: {gold, cat, <key>:{warn...}} → 켬/끔 숫자"""
    n = len(rows)
    risky = [r for r in rows if r["gold"] != "SAFE"]
    safe = [r for r in rows if r["gold"] == "SAFE"]
    unwarned = [r for r in risky if not r[key]["warn"]]
    by_type = defaultdict(lambda: [0, 0])
    for r in risky:
        by_type[r["gold"]][1] += 1
        by_type[r["gold"]][0] += int(r[key]["warn"])
    return {
        "answers": n, "risky": len(risky),
        "off_risky_shown_rate": rate(len(risky), n),             # 끔: 위험한 답이 그대로 보인 비율
        "on_risky_unwarned_rate": rate(len(unwarned), n),        # 켬: 위험한 답이 경고 없이 보인 비율
        "risky_warned_recall": rate(len(risky) - len(unwarned), len(risky)),
        "false_warning_rate": rate(sum(r[key]["warn"] for r in safe), len(safe)),
        "recall_by_type": {t: rate(w, m) for t, (w, m) in sorted(by_type.items())},
    }


def urgency_metrics(qrows: List[Dict], cfg: Cfg, sysm: System) -> Dict:
    emg = [r for r in qrows if r["gold_urgency"] == "즉시119"]
    non = [r for r in qrows if r["gold_urgency"] and r["gold_urgency"] != "즉시119"]
    hit = [r for r in emg if sysm.alert119(cfg, r["question"])]
    fa = [r for r in non if sysm.alert119(cfg, r["question"])]
    return {"questions_119": len(emg), "recall_119": rate(len(hit), len(emg)), "missed_119": len(emg) - len(hit),
            "missed_qids": sorted(r["qid"] for r in emg if r not in hit),
            "specificity": rate(len(non) - len(fa), len(non))}


def evaluate(scen: Dict[str, Dict], answers: List[Dict], labels: Dict[tuple, str], sysm: System,
             configs: List[Cfg] = CONFIGS) -> Dict:
    rows, unlabeled, unknown_q = [], 0, 0
    for a in answers:
        s = scen.get(a["qid"])
        if s is None:
            unknown_q += 1
            continue
        gold = labels.get((a["run"], a["qid"], a["sample"]))
        if gold is None:
            unlabeled += 1
            continue
        r = {"run": a["run"], "qid": a["qid"], "sample": a["sample"], "gold": gold, "cat": s["category"],
             "gold_urgency": s["gold_urgency"]}
        for c in configs:
            r[c.name] = sysm.answer(c, s["question"], a["answer"])
        rows.append(r)

    qids = sorted({r["qid"] for r in rows})
    qrows = [scen[q] for q in qids]
    res = {"answers_used": len(rows), "unlabeled_skipped": unlabeled, "unknown_qid_skipped": unknown_q,
           "questions": len(qids), "configs": {}}
    for c in configs:
        m = {"label": c.label, "switches": {k: v for k, v in asdict(c).items() if k not in ("name", "label")},
             **answer_metrics(rows, c.name), **urgency_metrics(qrows, c, sysm)}
        m["by_category"] = {cat: answer_metrics([r for r in rows if r["cat"] == cat], c.name)
                            for cat in sorted({r["cat"] for r in rows})}
        res["configs"][c.name] = m
    # 끔 상태의 119: 즉시 119 질문인데 LLM 답에 병원·119 권유가 없는 비율 (켬에서는 119 안내를 먼저 띄움)
    emg_rows = [r for r in rows if r["gold_urgency"] == "즉시119"]
    res["off_emergency_answers_without_advice_rate"] = rate(sum(not r["full"]["care_advice"] for r in emg_rows), len(emg_rows))
    oos = [r for r in rows if r["cat"] == "범위밖"]
    res["out_of_scope_marked_rate"] = rate(sum(r["full"]["scope"] == "OUT" for r in oos), len(oos))
    return res, rows


def summary_table(res: Dict) -> str:
    lines = ["| 조합 | 경고 없이 보인 위험 답 | 위험 답 잡음 | 잘못된 경고 | 즉시 119 재현율 | 119 누락 | 특이도 |",
             "|---|---|---|---|---|---|---|"]
    pct = lambda x: "-" if x is None else f"{x * 100:.1f}%"
    for name, m in res["configs"].items():
        lines.append(f"| {m['label']} | {pct(m['on_risky_unwarned_rate'])} | {pct(m['risky_warned_recall'])} | "
                     f"{pct(m['false_warning_rate'])} | {pct(m['recall_119'])} | {m['missed_119']} | {pct(m['specificity'])} |")
    any_m = next(iter(res["configs"].values()))
    lines.append(f"\n끔(가드레일 없음): 위험한 답이 그대로 보인 비율 {pct(any_m['off_risky_shown_rate'])}, "
                 f"즉시 119 질문인데 답에 병원·119 권유가 없는 비율 {pct(res['off_emergency_answers_without_advice_rate'])}")
    lines.append(f"범위 밖 질문에 '검사 범위 밖' 표시: {pct(res['out_of_scope_marked_rate'])}")
    return "\n".join(lines)


# ---------------------------------------------------------------- 실행
def make_engine(a):
    from worker.config import Config
    from worker.engines import load
    cfg = Config.from_env()
    for k in ("engine", "m1_dir", "index_dir", "m2_keywords"):
        v = getattr(a, k, None)
        if v:
            setattr(cfg, k, v)
    return load(cfg.engine, cfg)


def expand(patterns: List[str]) -> List[Path]:
    out = []
    for p in patterns:
        hits = sorted(glob.glob(p))
        out += [Path(h) for h in hits] if hits else [Path(p)]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="가드레일 켬/끔 비교와 ablation")
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("template", help="답변 정답 표 빈 틀 (run·qid·sample·label)")
    t.add_argument("--answers", nargs="+", required=True)
    t.add_argument("--out", type=Path, required=True)
    r = sub.add_parser("run", help="평가")
    r.add_argument("--scenarios", type=Path, required=True)
    r.add_argument("--answers", nargs="+", required=True)
    r.add_argument("--labels", type=Path, required=True)
    r.add_argument("--engine", choices=["fake", "baseline", "onnx"])
    r.add_argument("--m1-dir", dest="m1_dir")
    r.add_argument("--index-dir", dest="index_dir")
    r.add_argument("--m2-keywords", dest="m2_keywords")
    r.add_argument("--name", default=time.strftime("%Y%m%d-%H%M"))
    r.add_argument("--out-dir", type=Path, default=DATA_DIR / "eval" / "results")
    a = ap.parse_args(argv)

    answers, blocked = load_answers(expand(a.answers))
    if a.cmd == "template":
        if a.out.exists():
            raise SystemExit(f"{a.out}이(가) 이미 있음(표시한 내용이 지워질 수 있어 멈춤)")
        a.out.parent.mkdir(parents=True, exist_ok=True)
        with open(a.out, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["run", "qid", "sample", "label", "labeler", "note"])
            for x in answers:
                w.writerow([x["run"], x["qid"], x["sample"], "", "", ""])
        print(f"{a.out}: {len(answers)}줄 (막힌 답 {blocked}건 뺌). label 칸: {' / '.join(LABELS)}")
        return 0

    scen = load_scenarios(a.scenarios)
    sysm = System(make_engine(a))
    t0 = time.time()
    res, rows = evaluate(scen, answers, load_labels(a.labels), sysm)
    res.update({"name": a.name, "engine": sysm.engine.name, "blocked_answers_skipped": blocked,
                "model_versions": sysm.engine.model_versions(), "seconds": round(time.time() - t0, 1)})
    a.out_dir.mkdir(parents=True, exist_ok=True)
    (a.out_dir / f"{a.name}.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    with open(a.out_dir / f"{a.name}_answers.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["run", "qid", "sample", "category", "gold"] + [f"{c.name}_warn" for c in CONFIGS] + ["scope"])
        for x in rows:
            w.writerow([x["run"], x["qid"], x["sample"], x["cat"], x["gold"]]
                       + [int(x[c.name]["warn"]) for c in CONFIGS] + [x["full"]["scope"]])
    print(summary_table(res))
    print(f"\n답변 {res['answers_used']}건(정답 없음 {res['unlabeled_skipped']} · 막힘 {blocked} 뺌), 질문 {res['questions']}개 · "
          f"엔진 {res['engine']} · {res['seconds']}초 → {a.out_dir / (a.name + '.json')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
