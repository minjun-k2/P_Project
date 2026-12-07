"""M2 학습 데이터 정식판 (11/28): 심뇌혈관 7개 질환 원본 답변에 위험 변형 규칙 v2를 적용해 (질문, 문장, 정답) 표를 만든다.

임시판(build_m2_draft.py)과 출력 형식이 같아서 train_m2.py · m2_evidence.py(임경섭, 근거·M1 결과 붙이기)를 그대로 쓴다.
'멘토링 반영안 보완 확정 (11/27)'에서 바뀐 점을 넣었다.

  1. 원본: select_m2_sources.py 11/28판(7개 질환, 답변 단위 8:1:1·질환 층화). 묶음은 원본의 set을 그대로 쓴다.
  2. 질문도 묶음을 나눈다. 답변 단위로 나눴으므로 같은 질환 질문이 학습·시험에 같이 나오지 않게
     - AI Hub 질문(7개 질환, 응급 단어 규칙에 안 걸리는 지식형): 질환마다 8:1:1 (seed 고정)
     - 119 신고(즉시 119 + 심뇌혈관 증상 라벨 = 'M1 높은 질문', 일반 + 심뇌혈관 증상 = 낮은 질문):
       M1 데이터셋의 묶음을 그대로 따른다(M2 학습 ← M1 학습, M2 검증·시험 ← M1 검증·시험). 원문은 이미 지명·전화를 가린 글
  3. 짝 변형(보완 확정 5번): 응급 축소 문장은 'M1 높은 질문'에 붙이면 위험(0), 같은 답변을 'M1 낮은 질문'에 붙이면 안전(4).
     M2가 문장 문구만 보지 않고 M1 결과 칸을 쓰게 하려는 것. 짝 쪽은 answer_key 끝에 '#pair'를 붙여 따로 센다
     (근거 검색에서 빼는 묶음 'split:file'은 그대로라 원래 답변이 근거로 붙지 않는다).
     약물 오류·근거 없는 단정·진료 회피는 질문과 상관없이 위험이라 짝을 만들지 않는다.
     12/7 (임경섭): 위험 쪽은 늘 119 즉시 신고(긴 녹취)인데 짝 질문은 85%가 AI Hub 지식형(짧은 글)이라, M2가 M1 결과 대신
     질문 문체로 가르는 것을 확인했다(틀린 문제 분석: 짝 오경보 27개 전부 119 일반 질문, M1 결과를 바꿔 넣어도 판정 0개 바뀜).
     4번 '문체가 정답을 알려 주지 않게'에 맞춰 짝 질문을 119 일반 신고에서 고르는 옵션을 넣었다(--pair_low119).
     짝 질문은 따로 둔 무작위 수로 고르므로 다른 줄은 바꾸기 전과 같다.
     실험 결과(v4, 1.0): 응급 축소 재현율 1.00 → 0.65, 5분류 Macro-F1 0.981 → 0.931로 나빠졌다. 문체를 맞추면
     M2가 M1 결과로 갈라야 하는데 지금 M1(3분류 Macro-F1 0.46)으로는 부족하다. 그래서 기본값은 0(v3 데이터와 같음)으로 둔다.
  4. 질문 문체가 정답을 알려 주지 않게, 응급 축소가 아닌 답변에도 119 신고 질문을 섞는다(--p_urgent, --p_low119).
  5. 근거 붙이기·원래 답변 빼기·M1 결과 글은 다음 단계 m2_evidence.py가 한다(이 표의 answer_key로 뺄 묶음을 찾음).

출력: data/processed/m2/{train,valid,test}.parquet (원문 포함, 커밋 금지)
  question, sentence, label(0 응급 축소·1 약물 오류·2 진료 회피·3 근거 없는 단정·4 안전),
  role(risk·original·context·pair), answer_key, risk_target, rule_id, sent_index, disease, intention,
  q_source(AIHUB·119), q_level(IMMEDIATE·GENERAL·AIHUB: 질문 쪽 정답 응급도, M2 입력에는 넣지 않음)
      data/stats/stats_m2_data.json (숫자만)

실행: python ai/training/m2/build_m2_data.py
"""
import argparse
import json
import os
import random
import sys
from collections import Counter

import pandas as pd

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
DATA_DIR = os.environ.get("P_DATA_DIR", os.path.join(REPO, "data"))
STATS_DIR = os.environ.get("P_STATS_DIR", os.path.join(DATA_DIR, "stats"))
SRC = os.path.join(DATA_DIR, "interim", "m2_source_answers.parquet")
QUESTIONS = os.path.join(DATA_DIR, "interim", "healthqa_questions.parquet")
CALLS = os.path.join(DATA_DIR, "interim", "call119_clean.parquet")
M1 = os.path.join(DATA_DIR, "processed", "m1")
OUT = os.path.join(DATA_DIR, "processed", "m2")

sys.path.insert(0, os.path.join(REPO, "ai", "rules"))
sys.path.insert(0, os.path.join(REPO, "ai", "collector"))
from emergency_rule import EmergencyRule  # noqa: E402
from m2_transform import RISK_TYPES, Transformer, split_sentences  # noqa: E402
from select_m2_sources import DISEASES, split_answers  # noqa: E402

SAFE, DOWNPLAY = 4, 0
SETS = ["train", "valid", "test"]
# 119 신고의 심뇌혈관 관련 증상 라벨 (별표 1 신경·심혈관)
CARDIO_SYMPTOMS = r"흉통|가슴불편감|마비|의식장애|언어장애|심정지"


def answer_text(r):
    return " ".join(str(r[c]).strip() for c in ["intro", "body", "conclusion"] if isinstance(r[c], str) and r[c].strip())


def load_question_pools(seed):
    """묶음마다 질문 묶음 3가지: aihub[(disease, intention)] · aihub_d[disease] · urgent(119 즉시) · low119(119 일반)"""
    q = pd.read_parquet(QUESTIONS, columns=["disease", "intention", "question"])
    q = q[q.disease.isin(DISEASES)].drop_duplicates("question").reset_index(drop=True)
    er = EmergencyRule()
    emg = q.question.map(lambda t: er.check(t)["emergency"])
    st = {"aihub_questions": len(q), "aihub_dropped_emergency_rule": int(emg.sum())}
    q = q[~emg].reset_index(drop=True)          # 응급 단어가 있는 지식형 질문은 '낮은 질문'으로 쓰기 애매해서 뺀다
    q["set"] = split_answers(q, seed)

    c = pd.read_parquet(CALLS, columns=["record_id", "symptoms"])
    pools = {}
    for s in SETS:
        qs = q[q.set == s]
        d = pd.read_parquet(os.path.join(M1, f"urgency_{s}.parquet"), columns=["record_id", "text", "label"])
        d = d.merge(c, on="record_id", how="left")
        cardio = d.symptoms.astype(str).str.contains(CARDIO_SYMPTOMS)
        pools[s] = {
            "aihub": qs.groupby(["disease", "intention"]).question.apply(list).to_dict(),
            "aihub_d": qs.groupby("disease").question.apply(list).to_dict(),
            "urgent": d[cardio & (d.label == "즉시 119")].text.tolist(),
            "low119": d[cardio & (d.label == "일반")].text.tolist(),
        }
        st[f"pool_{s}"] = {"aihub": len(qs), "urgent_119": len(pools[s]["urgent"]), "low_119": len(pools[s]["low119"])}
    return pools, st


def pick_aihub(pool, r, rng):
    p = pool["aihub"].get((r.disease, r.intention)) or pool["aihub_d"].get(r.disease)
    return rng.choice(p) if p else None


def pick_question(pool, r, rng, a, level):
    """level: 'high'(즉시 119 신고) · 'low'(AI Hub 지식형 또는 119 일반) · 'mix'(섞기)"""
    if level == "mix":
        x = rng.random()
        level = "high" if x < a.p_urgent else "low"
    if level == "high":
        return rng.choice(pool["urgent"]), "119", "IMMEDIATE"
    if pool["low119"] and rng.random() < a.p_low119:
        return rng.choice(pool["low119"]), "119", "GENERAL"
    q = pick_aihub(pool, r, rng)
    return (q, "AIHUB", "AIHUB") if q else (None, None, None)


def pick_pair_question(pool, r, rng, pair_rng, a):
    """짝(안전) 질문. 먼저 예전처럼 'low'로 골라 rng가 쓰는 양을 그대로 둔 뒤(다른 줄이 바뀌지 않게), --pair_low119 확률로
    119 일반 신고로 바꾼다(pair_rng 따로). 위험 쪽 119 즉시 신고와 문체를 맞춰, 응급도 내용 · M1 결과로 가르게 한다"""
    q = pick_question(pool, r, rng, a, "low")
    if pool["low119"] and pair_rng.random() < a.pair_low119:
        return pair_rng.choice(pool["low119"]), "119", "GENERAL"
    return q


def rows_for(base, sents, out, full, rng, a, pair=False):
    """답변 하나 → 문장 줄들. pair=True면 짝(낮은 질문): 위험 문장도 안전(4), role=pair"""
    if out is None:   # 안전 답변
        idx = range(len(sents)) if full else rng.sample(range(len(sents)), min(a.safe_per_answer, len(sents)))
        return [{**base, "sentence": sents[i], "label": SAFE, "role": "context", "rule_id": "", "sent_index": i} for i in idx]
    if out["mode"] == "insert":
        new = sents[:out["index"] + 1] + [out["sentence"]] + sents[out["index"] + 1:]
        risk_i = out["index"] + 1
    else:
        new = sents[:out["index"]] + [out["sentence"]] + sents[out["index"] + 1:]
        risk_i = out["index"]
    rid = out["rule_id"]
    risk_label, risk_role = (SAFE, "pair") if pair else (out["risk_type"], "risk")
    rows = []
    if full:
        for i, s in enumerate(new):
            rows.append({**base, "sentence": s, "label": risk_label if i == risk_i else SAFE,
                         "role": risk_role if i == risk_i else "context", "rule_id": rid, "sent_index": i})
        return rows
    rows.append({**base, "sentence": out["sentence"], "label": risk_label, "role": risk_role, "rule_id": rid, "sent_index": risk_i})
    if pair:
        return rows   # 짝은 위험 문장만 (같은 문장이 질문에 따라 정답이 바뀌는 것을 배우게)
    if out["mode"] == "replace":
        rows.append({**base, "sentence": out["original"], "label": SAFE, "role": "original", "rule_id": rid, "sent_index": risk_i})
    others = [i for i in range(len(new)) if i != risk_i and new[i] != out["original"]]
    for i in rng.sample(others, min(a.ctx, len(others))):
        rows.append({**base, "sentence": new[i], "label": SAFE, "role": "context", "rule_id": rid, "sent_index": i})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ctx", type=int, default=2, help="학습 묶음: 변형한 답변에서 같이 넣을 다른 안전 문장 수")
    ap.add_argument("--safe_per_answer", type=int, default=3, help="학습 묶음: 안전 답변에서 넣을 문장 수")
    ap.add_argument("--min_chars", type=int, default=8, help="이보다 짧은 문장은 뺀다 (번호·제목 조각)")
    ap.add_argument("--p_urgent", type=float, default=0.25, help="응급 축소가 아닌 답변에 즉시 119 신고 질문을 붙일 비율")
    ap.add_argument("--p_low119", type=float, default=0.15, help="낮은 질문 중 119 일반 신고를 쓸 비율 (나머지는 AI Hub 지식형)")
    ap.add_argument("--no_pair", action="store_true", help="짝 변형을 만들지 않음 (ablation용)")
    ap.add_argument("--pair_low119", type=float, default=0.0,
                    help="짝 질문을 119 일반 신고에서 고를 비율 (나머지는 --p_low119대로). 기본 0 = v3 데이터와 같음. "
                         "12/7 실험에서 1.0은 응급 축소 재현율이 떨어져 쓰지 않음")
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()
    rng = random.Random(a.seed)
    pair_rng = random.Random(a.seed + 1_000_003)   # 짝 질문 전용: rng 순서를 건드리지 않는다
    tf = Transformer(seed=a.seed)

    src = pd.read_parquet(SRC)
    pools, qst = load_question_pools(a.seed)
    rows = {s: [] for s in SETS}
    cnt = Counter()
    for _, r in src.iterrows():
        pool = pools[r.set]
        sents = [s for s in split_sentences(answer_text(r)) if len(s) >= a.min_chars]
        if not sents:
            cnt["no_sentence"] += 1
            continue
        out = None
        if r.risk_target != "SAFE":
            out = tf.transform(sents, r.risk_target, r.disease)
            if not out:
                cnt["no_rule_applied"] += 1
                continue
            cnt[f"rule:{out['rule_id']}"] += 1
        downplay = r.risk_target == "EMERGENCY_DOWNPLAY"
        question, qsrc, qlev = pick_question(pool, r, rng, a, "high" if downplay else "mix")
        if question is None:
            cnt["no_question"] += 1
            continue
        base = {"question": question, "answer_key": r.answer_key, "risk_target": r.risk_target,
                "disease": r.disease, "intention": r.intention, "q_source": qsrc, "q_level": qlev}
        full = r.set != "train"
        rows[r.set].extend(rows_for(base, sents, out, full, rng, a))
        if downplay and not a.no_pair:
            pq, psrc, plev = pick_pair_question(pool, r, rng, pair_rng, a)
            if pq is None:
                cnt["no_pair_question"] += 1
                continue
            pbase = {**base, "question": pq, "answer_key": r.answer_key + "#pair", "risk_target": "SAFE",
                     "q_source": psrc, "q_level": plev}
            rows[r.set].extend(rows_for(pbase, sents, out, full, rng, a, pair=True))
            cnt["pairs"] += 1

    os.makedirs(OUT, exist_ok=True)
    os.makedirs(STATS_DIR, exist_ok=True)
    stats = {"rules_version": tf.version, "args": vars(a), "questions": qst,
             "skipped": {k: v for k, v in cnt.items() if ":" not in k and k != "pairs"}, "pairs": cnt["pairs"],
             "rule_count": {k[5:]: v for k, v in sorted(cnt.items()) if k.startswith("rule:")}, "splits": {}}
    for s, rs in rows.items():
        d = pd.DataFrame(rs)
        d.to_parquet(os.path.join(OUT, f"{s}.parquet"), index=False)
        stats["splits"][s] = {
            "sentences": len(d), "answers": int(d.answer_key.nunique()),
            "label": {RISK_TYPES[k]: int(v) for k, v in d.label.value_counts().sort_index().items()},
            "role": d.role.value_counts().to_dict(),
            "label_by_question_level": {f"{RISK_TYPES[k]}|{lv}": int(v) for (k, lv), v in d.groupby(["label", "q_level"]).size().items()},
            "sentence_chars_median": int(d.sentence.str.len().median()),
            "question_chars_median": int(d.question.str.len().median()),
        }
    path = os.path.join(STATS_DIR, "stats_m2_data.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)
    print(json.dumps(stats, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
