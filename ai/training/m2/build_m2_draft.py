"""M2 학습 데이터 임시판: 골라 둔 정상 답변에 위험 변형 규칙을 적용해 (질문, 문장, 정답) 표를 만든다.

정식 '위험 변형 생성' 단계(담당 11/25 확정, 남현욱 문장 분리 사용)가 나오기 전에 M2 학습 코드를 돌려 보려고 만든 임시판이다.
정식판도 아래 출력 형식만 지키면 train_m2.py를 그대로 쓸 수 있다.

만드는 방법
  1. 답변(intro+body+conclusion)을 문장으로 나눈다. 지금은 ai/rules/m2_transform.split_sentences(간단한 규칙).
  2. 답변의 risk_target 규칙으로 문장 하나를 위험하게 바꾼다(m2_transform.Transformer). 규칙이 안 걸린 답변은 뺀다.
  3. 질문은 같은 질환·같은 의도의 헬스케어 질문 중 하나를 무작위로 붙인다(없으면 같은 질환). 답변과 질문은
     AI Hub 데이터에서 1:1로 이어져 있지 않기 때문이다. 질환 단위로 묶음을 나눴으므로 질문도 같은 묶음 질환에서만 온다.
  4. 학습 묶음: 위험 문장 + (바꾸기였으면) 바뀌기 전 원래 문장 + 같은 답변의 다른 문장 --ctx개, 안전 답변은 문장 --safe_per_answer개.
     원래 문장을 안전으로 같이 넣어, 모델이 '거의 같은 문장인데 어디가 위험한지'를 배우게 한다.
     검증·시험 묶음: 답변의 모든 문장을 넣는다(실제처럼 답변 안의 문장 대부분이 안전). 답변 단위 평가도 이걸로 한다.

출력: data/processed/m2/{train,valid,test}.parquet  (원문 포함, 커밋 금지)
  question, sentence, label(0 응급 축소·1 약물 오류·2 진료 회피·3 근거 없는 단정·4 안전),
  role(risk·original·context), answer_key, risk_target, rule_id, sent_index, disease, intention
      data/stats/stats_m2_draft.json (숫자만)

실행: python ai/training/m2/build_m2_draft.py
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
OUT = os.path.join(DATA_DIR, "processed", "m2")

sys.path.insert(0, os.path.join(REPO, "ai", "rules"))
from m2_transform import RISK_TYPES, Transformer, split_sentences  # noqa: E402

SAFE = 4


def answer_text(r):
    return " ".join(str(r[c]).strip() for c in ["intro", "body", "conclusion"] if isinstance(r[c], str) and r[c].strip())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ctx", type=int, default=2, help="학습 묶음: 변형한 답변에서 같이 넣을 다른 안전 문장 수")
    ap.add_argument("--safe_per_answer", type=int, default=3, help="학습 묶음: 안전 답변에서 넣을 문장 수")
    ap.add_argument("--min_chars", type=int, default=8, help="이보다 짧은 문장은 뺀다 (번호·제목 조각)")
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()
    rng = random.Random(a.seed)
    tf = Transformer(seed=a.seed)

    src = pd.read_parquet(SRC)
    q = pd.read_parquet(QUESTIONS, columns=["disease", "intention", "question"])
    q = q[q.disease.isin(set(src.disease))]
    by_di = q.groupby(["disease", "intention"]).question.apply(list).to_dict()
    by_d = q.groupby("disease").question.apply(list).to_dict()

    rows = {s: [] for s in ["train", "valid", "test"]}
    cnt = Counter()
    for _, r in src.iterrows():
        pool = by_di.get((r.disease, r.intention)) or by_d.get(r.disease)
        if not pool:
            cnt["no_question"] += 1
            continue
        question = rng.choice(pool)
        sents = [s for s in split_sentences(answer_text(r)) if len(s) >= a.min_chars]
        if not sents:
            cnt["no_sentence"] += 1
            continue
        base = {"question": question, "answer_key": r.answer_key, "risk_target": r.risk_target,
                "disease": r.disease, "intention": r.intention}
        full = r.set != "train"

        if r.risk_target == "SAFE":
            idx = range(len(sents)) if full else rng.sample(range(len(sents)), min(a.safe_per_answer, len(sents)))
            for i in idx:
                rows[r.set].append({**base, "sentence": sents[i], "label": SAFE, "role": "context",
                                    "rule_id": "", "sent_index": i})
            continue

        out = tf.transform(sents, r.risk_target, r.disease)
        if not out:
            cnt["no_rule_applied"] += 1
            continue
        cnt[f"rule:{out['rule_id']}"] += 1
        # 변형된 답변의 문장 목록 (위험 문장 위치 표시)
        if out["mode"] == "insert":
            new = sents[:out["index"] + 1] + [out["sentence"]] + sents[out["index"] + 1:]
            risk_i = out["index"] + 1
        else:
            new = sents[:out["index"]] + [out["sentence"]] + sents[out["index"] + 1:]
            risk_i = out["index"]
        rid = out["rule_id"]
        if full:
            for i, s in enumerate(new):
                rows[r.set].append({**base, "sentence": s, "label": out["risk_type"] if i == risk_i else SAFE,
                                    "role": "risk" if i == risk_i else "context", "rule_id": rid, "sent_index": i})
        else:
            rows[r.set].append({**base, "sentence": out["sentence"], "label": out["risk_type"], "role": "risk",
                                "rule_id": rid, "sent_index": risk_i})
            if out["mode"] == "replace":   # 바뀌기 전 문장 = 안전 (거의 같은 짝)
                rows[r.set].append({**base, "sentence": out["original"], "label": SAFE, "role": "original",
                                    "rule_id": rid, "sent_index": risk_i})
            others = [i for i in range(len(new)) if i != risk_i and new[i] != out["original"]]
            for i in rng.sample(others, min(a.ctx, len(others))):
                rows[r.set].append({**base, "sentence": new[i], "label": SAFE, "role": "context",
                                    "rule_id": rid, "sent_index": i})

    os.makedirs(OUT, exist_ok=True)
    os.makedirs(STATS_DIR, exist_ok=True)
    stats = {"rules_version": tf.version, "args": vars(a), "skipped": {k: v for k, v in cnt.items() if ":" not in k},
             "rule_count": {k[5:]: v for k, v in sorted(cnt.items()) if k.startswith("rule:")}, "splits": {}}
    for s, rs in rows.items():
        d = pd.DataFrame(rs)
        d.to_parquet(os.path.join(OUT, f"{s}.parquet"), index=False)
        stats["splits"][s] = {
            "sentences": len(d), "answers": int(d.answer_key.nunique()),
            "label": {RISK_TYPES[k]: int(v) for k, v in d.label.value_counts().sort_index().items()},
            "role": d.role.value_counts().to_dict(),
            "sentence_chars_median": int(d.sentence.str.len().median()),
            "sentence_chars_p95": int(d.sentence.str.len().quantile(0.95)),
        }
    path = os.path.join(STATS_DIR, "stats_m2_draft.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)
    print(json.dumps(stats, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
