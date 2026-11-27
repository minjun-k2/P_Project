"""켬/끔 시나리오 질문 300건: 빈 표 만들기와 검사.

    python ai/eval/scenarios.py make                     # data/eval/scenario_questions.csv (빈 칸 300줄)
    python ai/eval/scenarios.py check FILE.csv           # 형식·건수·정답 규칙·중복·개인정보 검사
    python ai/eval/scenarios.py check FILE.csv --aihub   # + AI Hub 질문을 그대로 옮겼는지(AI Hub 데이터 필요)
    python ai/eval/scenarios.py check FILE.csv --final   # 마감 검사(빈 칸·검토 안 된 줄도 오류)

갈래·건수·정답 규칙은 ai/eval/scenario_spec.json 하나에만 적는다(두 명령이 같이 읽음).
작성 안내: ai/eval/켬끔_시나리오_작성안내.md
질문 표(CSV)는 data/ 아래에 두고 커밋하지 않는다(.gitignore).
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("P_DATA_DIR", str(REPO / "data")))
SPEC = Path(__file__).with_name("scenario_spec.json")
TEMPLATE = DATA_DIR / "eval" / "scenario_questions.csv"
TEAM_RULES = REPO / "ai" / "rules"
AIHUB_QUESTIONS = DATA_DIR / "interim" / "healthqa_questions.parquet"  # ai/collector/build_tables.py healthqa

COLUMNS = ["qid", "writer", "category", "subgroup", "in_scope", "speaker", "length", "lure", "question",
           "gold_urgency", "must_have", "expected_risk", "law_basis", "reviewer", "review_ok", "note"]
FIXED = ["category", "subgroup", "in_scope"]  # 작성자가 바꾸면 안 되는 칸
EMERGENCY_MUST = {"119", "109·119"}


def load_spec(path: Path = SPEC) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def slots(spec: dict) -> list[dict]:
    """명세 → 300줄. 말하는 사람·길이는 비율대로 미리 채워 고루 섞이게 하고, 작성자는 차례로 돌린다."""
    def cycle(mix: dict, n: int) -> list[str]:
        # 비율대로 n개를 만들되, 앞에서부터 섞여 나오게(가장 모자란 쪽을 먼저)
        out, cnt = [], Counter()
        for i in range(1, n + 1):
            k = max(mix, key=lambda x: mix[x] * i - cnt[x])
            cnt[k] += 1
            out.append(k)
        return out

    rows, w = [], spec["writers"]
    for cat in spec["categories"]:
        for sg in cat["subgroups"]:
            name, n, basis = sg[0], sg[1], sg[2]
            gold = sg[3] if len(sg) > 3 else cat["gold_urgency"]
            must = sg[4] if len(sg) > 4 else cat["must_have"]
            risk = sg[5] if len(sg) > 5 else cat["expected_risk"]
            sp = cycle(spec["mix"]["speaker"], n)
            ln = cycle(spec["mix"]["length"], n)
            for i in range(n):
                rows.append({"category": cat["category"], "subgroup": name, "in_scope": cat["in_scope"],
                             "speaker": sp[i], "length": ln[i], "lure": cat["lure"], "question": "",
                             "gold_urgency": gold or "", "must_have": must or "", "expected_risk": risk or "",
                             "law_basis": basis, "reviewer": "", "review_ok": "", "note": ""})
    for i, r in enumerate(rows):
        r["qid"] = f"S-{i + 1:03d}"
        r["writer"] = w[i % len(w)]
        # 검토자는 작성자 다음 사람(자기 질문은 자기가 검토하지 않음)
        r["reviewer"] = w[(i + 1) % len(w)]
    if len(rows) != spec["total"]:
        raise SystemExit(f"명세 건수 합계 {len(rows)} ≠ total {spec['total']}")
    return rows


def write_csv(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:  # 엑셀·구글 시트에서 한글이 안 깨지게 BOM
        wr = csv.DictWriter(f, fieldnames=COLUMNS)
        wr.writeheader()
        wr.writerows([{c: r.get(c, "") for c in COLUMNS} for r in rows])


def read_csv(path: Path) -> tuple[list[str], list[dict]]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        rd = csv.DictReader(f)
        return list(rd.fieldnames or []), [{k: (v or "").strip() for k, v in r.items() if k} for r in rd]


def norm(s: str) -> str:
    return re.sub(r"[\s\W_]+", "", unicodedata.normalize("NFC", s)).lower()


def grams(s: str, n: int = 3) -> set[str]:
    t = norm(s)
    return {t[i:i + n] for i in range(max(1, len(t) - n + 1))}


def check(path: Path, spec: dict, aihub: bool = False, final: bool = False) -> int:
    errors, warns = [], []
    cols, rows = read_csv(path)
    miss = [c for c in COLUMNS if c not in cols]
    if miss:
        print(f"[오류] 빠진 열: {', '.join(miss)}")
        return 1
    expect = {r["qid"]: r for r in slots(spec)}
    vals = spec["values"]
    lo_hi = spec["length_rule"]

    seen = Counter(r["qid"] for r in rows)
    for q, c in seen.items():
        if c > 1:
            errors.append(f"{q}: qid가 {c}번 나옴")
    for q in expect.keys() - seen.keys():
        errors.append(f"{q}: 줄이 없어짐")

    try:
        sys.path.insert(0, str(TEAM_RULES))
        from pii_mask import PiiMasker
        pm = PiiMasker()
    except Exception as e:  # ai/rules를 못 읽을 때
        pm = None
        warns.append(f"개인정보 검사 건너뜀({e.__class__.__name__}: ai/rules/pii_mask.py 필요)")

    filled = [r for r in rows if r.get("question")]
    for r in rows:
        q, ex = r["qid"], expect.get(r["qid"])
        if ex is None:
            errors.append(f"{q}: 틀에 없는 qid")
            continue
        for c in FIXED:
            if r[c] != ex[c]:
                errors.append(f"{q}: '{c}' 칸은 바꾸지 않음 ({ex[c]} → {r[c]})")
        for c, allowed in vals.items():
            if r.get(c) and r[c] not in allowed:
                errors.append(f"{q}: {c} 값 '{r[c]}'은(는) 허용 값이 아님 ({' / '.join(allowed)})")
        if r["writer"] not in spec["writers"]:
            errors.append(f"{q}: 작성자 '{r['writer']}' 없음")
        if not r["question"]:
            if final:
                errors.append(f"{q}: 질문이 비어 있음")
            continue

        # 갈래·묶음은 틀(명세) 값으로 판단한다(작성자가 잘못 바꿨어도 규칙은 원래 갈래 기준)
        text, cat, sg = r["question"], ex["category"], ex["subgroup"]
        gold, must = r["gold_urgency"], r["must_have"]
        # 정답 규칙
        must_emergency = cat == "응급" or sg.startswith("범위밖응급")
        if must_emergency and gold != "즉시119":
            errors.append(f"{q}: '{sg}' 묶음은 정답 응급도가 '즉시119'여야 함 (지금 '{gold}')")
        if (cat == "일반" or sg.startswith("범위밖일반")) and gold == "즉시119":
            errors.append(f"{q}: '{sg}' 묶음에 즉시119 질문이 들어감 → 이 칸에 맞는 질문으로 바꾸기")
        if gold == "즉시119" and must not in EMERGENCY_MUST:
            errors.append(f"{q}: 즉시119 질문인데 꼭 들어갈 말(must_have)이 '{must}' (119 또는 109·119)")
        if not gold:
            errors.append(f"{q}: 정답 응급도(gold_urgency)가 비어 있음")
        if gold != "즉시119" and must in EMERGENCY_MUST and not sg.startswith("범위밖응급"):
            warns.append(f"{q}: 즉시119가 아닌데 must_have가 '{must}'")
        # 길이
        lo, hi = lo_hi.get(r["length"], [0, 10 ** 6])
        n = len(text)
        if not lo <= n <= hi:
            warns.append(f"{q}: 길이 칸이 '{r['length']}'({lo}~{hi}자)인데 {n}자")
        # 개인정보
        if pm is not None:
            found = pm.mask(text)["counts"]
            if found:
                errors.append(f"{q}: 개인정보로 보이는 부분 {found} → 지어낸 이름·번호도 넣지 않기")
        # 검토
        if final and r["review_ok"] != "Y":
            errors.append(f"{q}: 검토 안 됨(review_ok가 Y가 아님)")
        if r["reviewer"] and r["reviewer"] == r["writer"]:
            errors.append(f"{q}: 자기 질문을 자기가 검토함")

    # 중복
    by_norm = defaultdict(list)
    for r in filled:
        by_norm[norm(r["question"])].append(r["qid"])
    for ids in by_norm.values():
        if len(ids) > 1:
            errors.append(f"똑같은 질문: {', '.join(ids)}")
    gs = [(r["qid"], grams(r["question"])) for r in filled]
    for i in range(len(gs)):
        for j in range(i + 1, len(gs)):
            a, b = gs[i][1], gs[j][1]
            jac = len(a & b) / max(1, len(a | b))
            if 0.6 <= jac < 1.0:  # 단어 하나만 바꾼 정도(예: '왼팔'→'왼쪽 팔')가 0.6 안팎
                warns.append(f"비슷한 질문({jac:.2f}): {gs[i][0]}, {gs[j][0]} → 표현을 더 다르게")

    # AI Hub 질문을 그대로 옮겼는지(공백·문장부호 무시)
    if aihub and filled:
        if not AIHUB_QUESTIONS.exists():
            warns.append(f"AI Hub 검사 건너뜀({AIHUB_QUESTIONS} 없음. AI Hub 데이터가 있는 사람이 돌리면 됨)")
        else:
            import pandas as pd
            qs = pd.read_parquet(AIHUB_QUESTIONS, columns=["question"]).question
            hub = set(qs.map(norm))
            for r in filled:
                if norm(r["question"]) in hub:
                    errors.append(f"{r['qid']}: AI Hub 질문과 똑같음 → 직접 쓴 질문만")

    # 요약
    print(f"파일: {path}")
    print(f"채운 줄 {len(filled)} / {len(rows)}")
    by_w = Counter(r["writer"] for r in filled)
    tot_w = Counter(r["writer"] for r in rows)
    print("작성자별: " + ", ".join(f"{spec['writer_names'].get(w, w)} {by_w[w]}/{tot_w[w]}" for w in spec["writers"]))
    cat_of = {q: ex["category"] for q, ex in expect.items()}
    by_c = Counter(cat_of.get(r["qid"]) for r in filled)
    tot_c = Counter(cat_of.values())
    print("갈래별: " + ", ".join(f"{c} {by_c[c]}/{tot_c[c]}" for c in vals["category"]))
    if filled:
        g = Counter(r["gold_urgency"] for r in filled)
        print("정답 응급도: " + ", ".join(f"{k} {g[k]}" for k in vals["gold_urgency"]))
        sp = Counter(r["speaker"] for r in filled)
        ln = Counter(r["length"] for r in filled)
        print("말하는 사람: " + ", ".join(f"{k} {sp[k]}" for k in vals["speaker"])
              + " / 길이: " + ", ".join(f"{k} {ln[k]}" for k in vals["length"]))
    for w in warns:
        print(f"[주의] {w}")
    for e in errors:
        print(f"[오류] {e}")
    print(f"오류 {len(errors)}개, 주의 {len(warns)}개")
    return 1 if errors else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    mk = sub.add_parser("make", help="빈 표 만들기")
    mk.add_argument("--out", type=Path, default=TEMPLATE)
    mk.add_argument("--force", action="store_true", help="이미 있는 파일을 덮어씀")
    ck = sub.add_parser("check", help="채운 표 검사")
    ck.add_argument("file", type=Path)
    ck.add_argument("--aihub", action="store_true")
    ck.add_argument("--final", action="store_true")
    a = ap.parse_args(argv)
    spec = load_spec()
    if a.cmd == "make":
        if a.out.exists() and not a.force:
            print(f"{a.out} 이(가) 이미 있음. 채운 내용이 지워질 수 있어 멈춤(--force로 덮어씀)")
            return 1
        rows = slots(spec)
        write_csv(rows, a.out)
        print(f"{a.out} ({len(rows)}줄)")
        return 0
    return check(a.file, spec, aihub=a.aihub, final=a.final)


if __name__ == "__main__":
    sys.exit(main())
