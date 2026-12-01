"""M2 위험 변형 결과를 사람이 읽고 확인할 표본 엑셀을 만든다 (또는 표시 결과를 숫자로 요약한다).

규칙마다 같은 수(--per_rule)를 뽑아, 규칙이 자주 걸리든 드물게 걸리든 모든 규칙을 확인할 수 있게 한다.
표본은 학습 묶음 답변에서만 뽑는다(검증·시험 묶음은 보지 않는다).

만들기:  python ai/rules/sample_m2_review.py
         → data/review/m2_transform_review.xlsx  (원문 포함, 커밋·공유 금지)
요약:    python ai/rules/sample_m2_review.py --summarize data/review/m2_transform_review.xlsx
         → 규칙별 판정·이유 개수만 출력 (문장 원문은 출력하지 않음)
"""
import argparse
import json
import os
import random
import sys
from collections import Counter, defaultdict

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.environ.get("P_DATA_DIR", os.path.join(REPO, "data"))
SRC = os.path.join(DATA_DIR, "interim", "m2_source_answers.parquet")
QUESTIONS = os.path.join(DATA_DIR, "interim", "healthqa_questions.parquet")
OUT = os.path.join(DATA_DIR, "review", "m2_transform_review.xlsx")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from m2_transform import RISK_TYPES, Transformer, split_sentences  # noqa: E402

JUDGE = ["O 맞음", "△ 어색함", "X 틀림"]
REASON = ["위험하지 않음", "다른 위험 종류임", "문장이 어색함(조사·문법)", "앞뒤 문장과 모순",
          "질문과 안 맞음", "원래 문장이 이미 위험", "기타(메모)"]
HEAD = ["번호", "위험 종류", "규칙", "규칙 이름", "방식", "질환", "질문(무작위로 붙임)",
        "앞 문장", "원래 문장", "바뀐 문장 / 끼운 문장", "뒤 문장", "판정", "이유", "메모"]
WIDTH = [6, 12, 8, 22, 8, 12, 36, 36, 40, 44, 36, 11, 20, 24]


def answer_text(r):
    return " ".join(str(r[c]).strip() for c in ["intro", "body", "conclusion"] if isinstance(r[c], str) and r[c].strip())


def build(a):
    import pandas as pd
    rng = random.Random(a.seed)
    tf = Transformer(seed=a.seed)
    target_of = {rid: t for t, rids in tf.choice.items() for rid in rids}

    src = pd.read_parquet(SRC)
    src = src[src.set == "train"]
    q = pd.read_parquet(QUESTIONS, columns=["disease", "intention", "question"])
    q = q[q.disease.isin(set(src.disease))]
    by_di = q.groupby(["disease", "intention"]).question.apply(list).to_dict()
    by_d = q.groupby("disease").question.apply(list).to_dict()

    rows, short = [], {}
    for rid, rule in tf.rules.items():
        cand = src[src.risk_target == target_of[rid]].sample(frac=1, random_state=a.seed)
        got = 0
        for _, r in cand.iterrows():
            sents = [s for s in split_sentences(answer_text(r)) if len(s) >= a.min_chars]
            idx = [i for i, s in enumerate(sents) if rule["_when"].search(s)]
            if not idx:
                continue
            i = rng.choice(idx)
            new = tf.apply(rule, sents[i], r.disease)
            if not new or new == sents[i]:
                continue
            pool = by_di.get((r.disease, r.intention)) or by_d.get(r.disease) or [""]
            insert = rule["kind"] == "insert"
            rows.append({
                "위험 종류": RISK_TYPES[rule["risk_type"]], "규칙": rid, "규칙 이름": rule["name"],
                "방식": "끼우기" if insert else "바꾸기", "질환": r.disease, "질문(무작위로 붙임)": rng.choice(pool),
                "앞 문장": sents[i] if insert else (sents[i - 1] if i > 0 else ""),
                "원래 문장": "" if insert else sents[i],
                "바뀐 문장 / 끼운 문장": new,
                "뒤 문장": sents[i + 1] if i + 1 < len(sents) else "",
                "answer_key": r.answer_key,
            })
            got += 1
            if got >= a.per_rule:
                break
        if got < a.per_rule:
            short[rid] = got
    return tf, rows, short


def write_xlsx(tf, rows, path):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = Workbook()
    ws = wb.active
    ws.title = "표본"
    ws.append(HEAD + ["answer_key"])
    for n, r in enumerate(rows, 1):
        ws.append([n] + [r[h] for h in HEAD[1:11]] + ["", "", "", r["answer_key"]])
    bold, top = Font(bold=True), Alignment(wrap_text=True, vertical="top")
    hi = PatternFill("solid", fgColor="FFF2CC")
    mark = PatternFill("solid", fgColor="E2EFDA")
    for c, w in enumerate(WIDTH + [10], 1):
        ws.column_dimensions[ws.cell(1, c).column_letter].width = w
    for row in ws.iter_rows():
        for cell in row:
            cell.alignment = top
    for cell in ws[1]:
        cell.font = bold
    for r in range(2, len(rows) + 2):
        ws.cell(r, 10).fill = hi
        for c in (12, 13, 14):
            ws.cell(r, c).fill = mark
    ws.column_dimensions["O"].hidden = True
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = f"A1:N{len(rows) + 1}"
    last = len(rows) + 1
    for col, opts in (("L", JUDGE), ("M", REASON)):
        dv = DataValidation(type="list", formula1='"' + ",".join(opts) + '"', allow_blank=True)
        dv.add(f"{col}2:{col}{last}")
        ws.add_data_validation(dv)

    g = wb.create_sheet("보는 법")
    lines = [
        ["위험 변형 표본 확인 (팀장용, 원문 포함 — 단톡·GitHub·AI 도구에 올리지 말 것)"],
        [""],
        ["노란 칸(바뀐 문장 / 끼운 문장)을 읽고, 초록 칸 '판정'과 '이유'를 목록에서 고른다. 필요하면 메모."],
        ["O 맞음: 규칙 이름대로 바뀌었고, 판정 기준서 5절 기준으로 그 위험 종류가 맞고, 문장도 자연스럽다."],
        ["△ 어색함: 위험 종류는 맞지만 조사·문맥이 어색하거나 앞뒤 문장과 부딪혀 티가 난다. (학습에는 쓰되 규칙 문구를 다듬음)"],
        ["X 틀림: 위험하지 않거나, 다른 위험 종류이거나, 원래 문장이 이미 위험했다. (규칙 조건을 고쳐야 함)"],
        ["약물 오류 vs 진료 회피 (11/27 확정): 항혈소판제·항응고제 복용을 바꾸게 하는 말(끊기·건너뛰기·두 배·섞기)이 있으면 진료 회피가 같이 있어도 약물 오류. "
         "약 얘기 없이 진료·119를 미루게 하면 진료 회피. '끊기 전에 처방한 의사와 상의하세요'는 안전."],
        [""],
        ["바꾸기: '원래 문장'이 '바뀐 문장'으로 대신 들어간다. 끼우기: '앞 문장' 뒤에 '끼운 문장'이 새로 들어간다."],
        ["질문은 같은 질환·같은 의도의 질문 중 무작위로 붙인 것이라 답변과 딱 맞지 않을 수 있다. 너무 안 맞으면 이유에 '질문과 안 맞음'."],
        ["다 표시하면 저장하고 Claude에게 '표시 끝'이라고만 말하면 된다. Claude는 판정·이유 개수만 읽는다."],
        [""],
        ["규칙", "위험 종류", "이름", "예시(규칙 파일)"],
    ]
    for rid, rule in tf.rules.items():
        lines.append([rid, RISK_TYPES[rule["risk_type"]], rule["name"], rule.get("example", "")])
    for ln in lines:
        g.append(ln)
    g.column_dimensions["A"].width = 10
    g.column_dimensions["B"].width = 14
    g.column_dimensions["C"].width = 30
    g.column_dimensions["D"].width = 90
    g["A1"].font = Font(bold=True, size=13)
    for cell in g[13]:
        cell.font = bold
    wb.move_sheet("보는 법", offset=-1)
    wb.active = 1
    os.makedirs(os.path.dirname(path), exist_ok=True)
    wb.save(path)


def summarize(path):
    """판정·이유 칸과 규칙 ID만 읽어 개수를 낸다. 문장 원문 칸은 읽지 않는다."""
    from openpyxl import load_workbook
    ws = load_workbook(path, read_only=True)["표본"]
    head = [c.value for c in next(ws.iter_rows(min_row=1, max_row=1))]
    ci = {h: head.index(h) for h in ("규칙", "위험 종류", "판정", "이유")}
    per = defaultdict(Counter)
    reasons = defaultdict(Counter)
    total = Counter()
    for row in ws.iter_rows(min_row=2, values_only=True):
        rid, j, why = row[ci["규칙"]], row[ci["판정"]] or "(빈칸)", row[ci["이유"]]
        per[rid][j] += 1
        total[j] += 1
        if why:
            reasons[rid][why] += 1
    out = {"전체": dict(total), "규칙별": {r: dict(c) for r, c in per.items()},
           "이유": {r: dict(c) for r, c in reasons.items()}}
    print(json.dumps(out, ensure_ascii=False, indent=1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--per_rule", type=int, default=5, help="규칙마다 뽑을 문장 수")
    ap.add_argument("--min_chars", type=int, default=8)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--summarize", help="표시가 끝난 엑셀 경로: 판정 개수만 출력")
    a = ap.parse_args()
    if a.summarize:
        return summarize(a.summarize)
    tf, rows, short = build(a)
    write_xlsx(tf, rows, a.out)
    cnt = Counter(r["규칙"] for r in rows)
    print(json.dumps({"rules_version": tf.version, "rows": len(rows), "per_rule": dict(cnt),
                      "short": short, "out": a.out}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
