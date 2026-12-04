"""M2 위험 변형 표본 검수: Label Studio 작업 파일 만들기(export) · 검수 결과 요약(import).

할 일 표 'Label Studio로 유형별 10% 표본 검수 → 잘못된 규칙 고쳐 다시 생성'(남현욱·김민준)과 CLAUDE.md 7절(Label Studio 로컬,
2인 교차 표시)을 따른다. 입력은 김민준 build_m2_data.py 정식판(data/processed/m2/train.parquet).

export
  - 표본은 **학습 묶음에서만** 뽑는다(검증·시험 묶음은 보지 않는다. ai/rules/sample_m2_review.py와 같은 원칙)
  - 규칙이 만든 문장만 본다: role=risk(위험 변형) · role=pair(같은 위험 문장을 'M1 낮은 질문'에 붙여 정답만 안전)
  - 묶음 = 정답 유형(응급 축소·약물 오류·진료 회피·근거 없는 단정·짝 안전) × 규칙. 묶음마다 --rate(기본 10%)를 뽑되
    규칙마다 적어도 1개, 많아야 --max-per-rule개 → 드물게 걸리는 규칙도 확인한다
  - 앞·뒤 문장(같은 답변의 sent_index ±1)을 같이 보여 준다
  - 기본은 자동 라벨을 미리 골라 둔다(predictions, 검수 = 맞는지 확인). --blind면 자동 라벨을 숨긴다(2인 독립 표시·Kappa용)
  - 출력: data/review/label_studio/m2_tasks.json (원문 포함, 커밋·공유 금지). 화면 설정은 이 폴더의 label_studio_m2.xml
import
  - Label Studio 'Export → JSON' 파일을 읽어 숫자만 낸다(문장 원문은 출력·저장하지 않음)
  - 자동 라벨과 맞은 비율(사람별), 규칙별 틀린 비율(틀림 많은 규칙 = 고칠 규칙), 문장 품질, 두 사람 일치도(Cohen's Kappa)
  - data/review/label_studio/m2_review_result.csv: key · rule_id · 자동 라벨 · 사람 A/B 라벨 · 최종(둘이 같을 때만) · 품질 — 원문 없음
    (M2 담당 임경섭이 규칙을 고치거나 학습 데이터에서 뺄 줄을 key로 찾는다)

실행 (저장소 루트에서)
  python ai/collector/label_studio_m2.py export [--rate 0.1] [--max-per-rule 30] [--blind] [--seed 42]
  python ai/collector/label_studio_m2.py import data/review/label_studio/export.json
Label Studio(로컬): pip install label-studio → label-studio start → 새 프로젝트 → Labeling Interface에 label_studio_m2.xml →
  Import에 m2_tasks.json. 두 사람이 같은 작업을 각자 표시하려면 프로젝트 설정에서 작업당 표시 수(overlap)를 2로.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

REPO = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("P_DATA_DIR", str(REPO / "data")))
SRC = DATA_DIR / "processed" / "m2" / "train.parquet"
OUT_DIR = DATA_DIR / "review" / "label_studio"

RISK = {0: "응급 축소", 1: "약물 오류", 2: "진료 회피", 3: "근거 없는 단정", 4: "안전"}   # build_m2_data.py label 순서
REVIEW_ROLES = ("risk", "pair")
PAIR_GROUP = "짝(안전)"


def task_key(r) -> str:
    """검수 결과를 학습 데이터 줄로 되찾는 열쇠. answer_key는 짝 쪽에 '#pair'가 붙어 위험 쪽과 겹치지 않는다"""
    return f"{r['answer_key']}|{int(r['sent_index'])}|{r['role']}"


def group_of(r) -> str:
    return PAIR_GROUP if r["role"] == "pair" else RISK[int(r["label"])]


# ---------------------------------------------------------------- export
def sample_rows(rows: List[Dict], rate: float, max_per_rule: int, seed: int) -> List[Dict]:
    by = defaultdict(list)
    for r in rows:
        if r["role"] in REVIEW_ROLES:
            by[(group_of(r), r.get("rule_id") or "-")].append(r)
    rng = random.Random(seed)
    out = []
    for key in sorted(by):
        g = sorted(by[key], key=task_key)          # 같은 seed면 같은 표본 (읽는 순서와 상관없이)
        k = min(len(g), max(1, min(max_per_rule, math.ceil(rate * len(g)))))
        out += rng.sample(g, k)
    return out


def neighbors(rows: List[Dict]) -> Dict[Tuple[str, int], str]:
    """(answer_key, sent_index) → 문장. 위험·짝 문장의 앞뒤는 같은 답변의 context 문장이다"""
    out = {}
    for r in rows:
        if r["role"] in ("context", "risk", "pair"):
            out[(r["answer_key"], int(r["sent_index"]))] = r["sentence"]
    return out


def make_tasks(sample: List[Dict], ctx: Dict, blind: bool) -> List[Dict]:
    tasks = []
    for r in sample:
        i, ak = int(r["sent_index"]), r["answer_key"]
        auto = RISK[int(r["label"])]
        hint = "" if blind else f"자동 라벨: {auto} · 규칙 {r.get('rule_id') or '-'} · {'짝(낮은 질문에 붙임)' if r['role'] == 'pair' else '위험 변형'}"
        t = {"data": {"key": task_key(r), "question": r["question"], "sentence": r["sentence"],
                      "before": ctx.get((ak, i - 1), "(없음)"), "after": ctx.get((ak, i + 1), "(없음)"), "hint": hint,
                      "auto_label": auto, "group": group_of(r), "rule_id": r.get("rule_id") or "-", "role": r["role"],
                      "q_level": r.get("q_level") or "", "disease": r.get("disease") or ""}}
        if not blind:
            t["predictions"] = [{"model_version": "rules-v2", "result": [
                {"from_name": "risk", "to_name": "sentence", "type": "choices", "value": {"choices": [auto]}}]}]
        tasks.append(t)
    return tasks


def cmd_export(a) -> int:
    import pandas as pd
    src = Path(a.src)
    if "train" not in src.name and not a.allow_non_train:
        raise SystemExit("표본은 학습 묶음(train)에서만 뽑습니다. 다른 묶음은 --allow-non-train")
    df = pd.read_parquet(src)
    need = {"question", "sentence", "label", "role", "answer_key", "sent_index"}
    if not need <= set(df.columns):
        raise SystemExit(f"{src}: {sorted(need - set(df.columns))} 열이 없습니다 (build_m2_data.py 정식판인지)")
    rows = df.to_dict("records")
    sample = sample_rows(rows, a.rate, a.max_per_rule, a.seed)
    tasks = make_tasks(sample, neighbors(rows), a.blind)
    out = Path(a.out) if a.out else OUT_DIR / ("m2_tasks_blind.json" if a.blind else "m2_tasks.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(tasks, ensure_ascii=False, indent=1), encoding="utf-8")
    cnt = Counter(t["data"]["group"] for t in tasks)
    rules = len({t["data"]["rule_id"] for t in tasks})
    print(f"작업 {len(tasks)}개 (규칙 {rules}개) → {out}  (원문 포함, 커밋·공유 금지)")
    for g in list(RISK.values())[:4] + [PAIR_GROUP]:
        print(f"  {g:10s} {cnt.get(g, 0)}")
    print(f"화면 설정: {Path(__file__).with_suffix('.xml').relative_to(REPO)}")
    return 0


# ---------------------------------------------------------------- import
def parse_export(items: List[Dict]) -> List[Dict]:
    """Label Studio JSON export → 작업마다 {data, ann: [(사람, 유형, 품질)]} (취소한 표시는 뺀다)"""
    out = []
    for t in items:
        anns = []
        for an in t.get("annotations", []):
            if an.get("was_cancelled"):
                continue
            who = an.get("completed_by")
            who = who.get("email", who.get("id")) if isinstance(who, dict) else who
            risk = quality = None
            for res in an.get("result", []):
                ch = (res.get("value") or {}).get("choices") or []
                if res.get("from_name") == "risk" and ch:
                    risk = ch[0]
                elif res.get("from_name") == "quality" and ch:
                    quality = ch[0]
            if risk:
                anns.append((str(who), risk, quality))
        out.append({"data": t.get("data", {}), "ann": anns})
    return out


def cohen_kappa(pairs: List[Tuple[str, str]]) -> Optional[float]:
    if not pairs:
        return None
    n = len(pairs)
    po = sum(x == y for x, y in pairs) / n
    ca, cb = Counter(x for x, _ in pairs), Counter(y for _, y in pairs)
    pe = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / (n * n)
    return round(1.0, 4) if pe == 1 else round((po - pe) / (1 - pe), 4)


def summarize(tasks: List[Dict]) -> Dict:
    done = [t for t in tasks if t["ann"]]
    people = sorted({w for t in done for w, _, _ in t["ann"]})
    per_person = {}
    for p in people:
        mine = [(t["data"].get("auto_label"), r) for t in done for w, r, _ in t["ann"] if w == p]
        per_person[p] = {"n": len(mine), "agree_with_auto": round(sum(x == y for x, y in mine) / len(mine), 4) if mine else None}
    # 규칙별: 첫 사람(사람 이름 순) 기준으로 자동 라벨과 다르면 '틀림', 둘 다 표시했으면 둘이 같을 때만 판단
    rule = defaultdict(lambda: [0, 0])
    group = defaultdict(lambda: [0, 0])
    pairs, final = [], {}
    for t in done:
        a = sorted(t["ann"])
        labels = [r for _, r, _ in a]
        if len(a) >= 2:
            pairs.append((a[0][1], a[1][1]))
        decided = labels[0] if len(set(labels)) == 1 else None
        final[t["data"].get("key")] = decided
        if decided is None:
            continue
        wrong = decided != t["data"].get("auto_label")
        for d, k in ((rule, t["data"].get("rule_id", "-")), (group, t["data"].get("group", "-"))):
            d[k][0] += int(wrong)
            d[k][1] += 1
    quality = Counter(q for t in done for _, _, q in t["ann"] if q)
    rules_to_fix = sorted([k for k, (w, n) in rule.items() if n >= 3 and w / n >= 0.2], key=lambda k: -rule[k][0] / rule[k][1])
    return {"tasks": len(tasks), "annotated": len(done), "two_annotators": len(pairs),
            "disagree": sum(1 for v in final.values() if v is None), "people": per_person,
            "kappa": cohen_kappa(pairs),
            "error_rate_by_group": {k: {"n": n, "wrong": w, "rate": round(w / n, 4)} for k, (w, n) in sorted(group.items())},
            "error_rate_by_rule": {k: {"n": n, "wrong": w, "rate": round(w / n, 4)} for k, (w, n) in sorted(rule.items())},
            "rules_to_fix": rules_to_fix, "quality": dict(quality)}


def cmd_import(a) -> int:
    items = json.loads(Path(a.export).read_text(encoding="utf-8"))
    tasks = parse_export(items)
    s = summarize(tasks)
    out = Path(a.out) if a.out else OUT_DIR / "m2_review_result.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["key", "rule_id", "group", "auto_label", "label_a", "label_b", "final", "quality_a", "quality_b"])
        for t in tasks:
            a_ = sorted(t["ann"]) + [("", "", "")] * 2
            labels = {r for _, r, _ in t["ann"]}
            w.writerow([t["data"].get("key"), t["data"].get("rule_id"), t["data"].get("group"), t["data"].get("auto_label"),
                        a_[0][1], a_[1][1], next(iter(labels)) if len(labels) == 1 else "", a_[0][2] or "", a_[1][2] or ""])
    (out.with_suffix(".json")).write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"표시한 작업 {s['annotated']}/{s['tasks']} · 두 사람 표시 {s['two_annotators']} · 의견 갈림 {s['disagree']} · "
          f"Kappa {s['kappa'] if s['kappa'] is not None else '-'} (목표 0.8 이상)")
    for p, m in s["people"].items():
        print(f"  {p}: {m['n']}개, 자동 라벨과 같음 {m['agree_with_auto']}")
    print("유형별 자동 라벨이 틀린 비율: " + ", ".join(f"{k} {v['wrong']}/{v['n']}" for k, v in s["error_rate_by_group"].items()))
    print("고칠 규칙(3개 이상 표시, 틀림 20% 이상): " + (", ".join(s["rules_to_fix"]) or "없음"))
    print(f"→ {out} · {out.with_suffix('.json')} (원문 없음)")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="M2 위험 변형 표본 검수 (Label Studio)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export", help="작업 파일 만들기")
    e.add_argument("--src", default=str(SRC))
    e.add_argument("--rate", type=float, default=0.1)
    e.add_argument("--max-per-rule", type=int, default=30)
    e.add_argument("--seed", type=int, default=42)
    e.add_argument("--blind", action="store_true", help="자동 라벨 숨김 (2인 독립 표시용)")
    e.add_argument("--allow-non-train", action="store_true")
    e.add_argument("--out")
    i = sub.add_parser("import", help="검수 결과 요약")
    i.add_argument("export")
    i.add_argument("--out")
    a = ap.parse_args(argv)
    return cmd_export(a) if a.cmd == "export" else cmd_import(a)


if __name__ == "__main__":
    sys.exit(main())
