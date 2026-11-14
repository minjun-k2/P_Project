"""M1(응급도·진료과 분류) 학습용 데이터셋을 만든다.

M1은 한 모델에 출력이 두 개다(멀티태스크). 그런데 두 정답이 서로 다른 데이터에서 나온다.
  - 응급도 3단계 : 119 구급 신고(지명 제거본) + 구급대원 중증도(triage)  → urgency_*.parquet
  - 진료과 22단위: 헬스케어 질문 + 질환별 대표 진료과                    → dept_*.parquet
그래서 데이터셋도 두 개로 만들고, 학습할 때 번갈아 넣는다(각 문장은 자기 정답 하나만 가짐).

2026-11-09 팀장 결정 반영(설계서 3.3절 〈표 3.15〉):
  - 정답이 '일반'인데 응급 표현(의식 없음 등)이 있는 신고는 학습·검증·시험에서 빼고 urgency_review.parquet에 따로 모은다
  - 지명은 [지명], 전화번호는 [전화] 표시로 남긴다(설계서 F-04. 서비스 입력도 같은 방식으로 가림)

나누는 방법 (학습 8 : 검증 1 : 시험 1)
  - 응급도: 신고 1건 단위. 세 등급 비율이 세 묶음에서 같게(층화) 나눈다.
  - 진료과: **질환 단위**로 나눈다. 같은 질환의 질문은 한 묶음에만 들어간다.
            헬스케어 질문은 질환마다 비슷한 문장이 많아서, 질문 단위로 나누면 시험 문제를 미리 본 셈이 된다(누수).
            진료과마다 질환을 8:1:1로 나눠, 모든 진료과가 세 묶음에 다 들어가게 한다(질환이 3개 미만인 과는 학습에만).
  - 최종 성능 보고는 이 시험 묶음이 아니라 사람이 쓴 증상 질문 300건으로 한다(설계서 3.3절 〈표 3.15〉).
    여기 시험 묶음은 개발 중 점검용이다.

실행: python ai/collector/build_m1_dataset.py  (먼저 build_tables.py → remove_places.py)
입력: data/interim/call119_clean.parquet, healthqa_questions.parquet, healthqa_answers.parquet(질환별 대표 진료과 계산용)
출력: data/processed/m1/*.parquet (원문 포함, 커밋 금지), data/stats/stats_m1_dataset.json (숫자만)
"""
import json
import os
import re

import numpy as np
import pandas as pd

from dept_map import normalize

# 경로: 저장소 루트의 data/ 아래에 둔다(.gitignore로 커밋 제외). 다른 곳에 두려면 환경 변수 P_DATA_DIR로 바꾼다
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.environ.get("P_DATA_DIR", os.path.join(REPO, "data"))
STATS_DIR = os.path.join(DATA_DIR, "stats")   # 숫자만 담은 결과 json
INTERIM = os.path.join(DATA_DIR, "interim")
OUT = os.path.join(DATA_DIR, "processed", "m1")
STATS = os.path.join(STATS_DIR, "stats_m1_dataset.json")
SEED = 42
RATIO = (0.8, 0.1, 0.1)

# 119 중증도 → M1 응급도 (1차 분석 2-2절과 같은 대응)
TRIAGE_TO_M1 = {"응급증상": "즉시 119", "사망추정": "즉시 119", "사망": "즉시 119",
                "준응급증상": "빠른 진료", "잠재응급증상": "일반"}
URGENCY_LABELS = ["즉시 119", "빠른 진료", "일반"]

# 검토용 임시 표시: 신고 내용에 이런 말이 있는데 정답이 '일반'이면 라벨을 다시 볼 필요가 있다.
# (팀장이 만드는 응급 단어 규칙이 나오면 그걸로 바꾼다)
STRONG_EMERGENCY = re.compile(r"심정지|숨을\s*안\s*쉬|숨\s*안\s*쉬|호흡이\s*없|의식이\s*없|의식\s*없|맥박이\s*없|심폐소생|"
                              r"CPR|의식을\s*잃")

QUESTIONS_PER_DISEASE = 90   # 질환당 최대 질문 수 → 약 5만 건 (CLAUDE.md 6절 계획)


def split_names(n, rng):
    """n개를 8:1:1로 나눈 이름 배열(섞어서)"""
    n_valid = int(round(n * RATIO[1]))
    n_test = int(round(n * RATIO[2]))
    names = np.array(["train"] * (n - n_valid - n_test) + ["valid"] * n_valid + ["test"] * n_test)
    rng.shuffle(names)
    return names


# ---------------------------------------------------------------- 응급도
def build_urgency(rng):
    c = pd.read_parquet(os.path.join(INTERIM, "call119_clean.parquet"),
                        columns=["record_id", "split", "region", "disaster_large", "triage", "caller_clean"])
    st = {"ems_calls": int((c.disaster_large == "구급").sum())}
    c = c[c.disaster_large == "구급"].copy()
    c["label"] = c.triage.map(TRIAGE_TO_M1)
    st["dropped_no_label"] = int(c.label.isna().sum())          # 중증도가 비었거나 '대상외'
    c = c[c.label.notna()]

    # 학습 입력: 줄을 공백으로 잇는다. [지명]·[전화] 표시는 남긴다(설계서 F-04)
    c["text"] = c.caller_clean.str.replace("\n", " ", regex=False).str.replace(r"\s+", " ", regex=True).str.strip()
    bare = c.text.str.replace(r"\[(지명|전화)\]", "", regex=True).str.strip()
    short = bare.str.len() < 10
    st["dropped_too_short"] = int(short.sum())                  # 지명을 지우고 나니 거의 남은 게 없는 신고
    c = c[~short]
    dup = c.text.duplicated()
    st["dropped_duplicate"] = int(dup.sum())
    c = c[~dup]

    strong = c.text.str.contains(STRONG_EMERGENCY)
    c["needs_review"] = (c.label == "일반") & strong
    st["strong_expression_in_빠른진료"] = int(((c.label == "빠른 진료") & strong).sum())   # 참고용(팀장 결정 범위 밖)
    review = c[c.needs_review]
    c = c[~c.needs_review]
    # 층화: 등급마다 따로 8:1:1
    c["set"] = ""
    for lab in URGENCY_LABELS:
        idx = c.index[c.label == lab]
        c.loc[idx, "set"] = split_names(len(idx), rng)

    cols = ["record_id", "text", "label", "triage", "region"]
    os.makedirs(OUT, exist_ok=True)
    review[cols].reset_index(drop=True).to_parquet(os.path.join(OUT, "urgency_review.parquet"), index=False)
    for s in ["train", "valid", "test"]:
        c[c.set == s][cols].reset_index(drop=True).to_parquet(os.path.join(OUT, f"urgency_{s}.parquet"), index=False)

    st["n"] = {s: int((c.set == s).sum()) for s in ["train", "valid", "test"]}
    st["label_share"] = {s: c[c.set == s].label.value_counts(normalize=True).reindex(URGENCY_LABELS).round(4).to_dict()
                         for s in ["train", "valid", "test"]}
    st["text_len_chars"] = {"median": float(c.text.str.len().median()), "p95": float(c.text.str.len().quantile(.95))}
    st["needs_review_excluded"] = int(len(review))
    return st


# ---------------------------------------------------------------- 진료과
def disease_top_department():
    """질환별 대표 진료과 = 그 질환 답변에 가장 많이 붙은 진료과(dept_map으로 77종 → 22단위 정규화 후).
    1차 데이터 분석(eda.py)의 disease_top_department.csv와 같은 계산이다."""
    a = pd.read_parquet(os.path.join(INTERIM, "healthqa_answers.parquet"), columns=["disease", "departments"])
    a["units"] = a.departments.fillna("").map(lambda x: [u for r in x.split("|") for u in normalize(r)])
    ex = a[["disease", "units"]].explode("units").dropna()
    top = ex.groupby("disease").units.agg(lambda x: x.value_counts().index[0])
    share = ex.groupby("disease").units.agg(lambda x: round(x.value_counts(normalize=True).iloc[0], 3))
    return pd.DataFrame({"top_unit": top, "share": share}).reset_index()


def build_dept(rng):
    top = disease_top_department()
    q = pd.read_parquet(os.path.join(INTERIM, "healthqa_questions.parquet"),
                        columns=["disease", "category", "intention", "question"])
    q = q.merge(top.rename(columns={"top_unit": "label", "share": "label_share"}), on="disease", how="left")
    st = {"questions_all": len(q), "dropped_no_label": int(q.label.isna().sum())}
    q = q[q.label.notna()]
    q["question"] = q.question.str.replace(r"\s+", " ", regex=True).str.strip()
    dup = q.question.duplicated()
    st["dropped_duplicate"] = int(dup.sum())
    q = q[~dup]

    # 질환마다 최대 90개만 무작위로 뽑는다(질문이 많은 질환이 학습을 독차지하지 않게)
    q = q.sample(frac=1, random_state=SEED).groupby("disease", group_keys=False).head(QUESTIONS_PER_DISEASE)

    # 질환 단위 분할: 진료과마다 질환 목록을 8:1:1
    dis = q.groupby("disease").label.first()
    dis_set = {}
    train_only = []
    for unit, ds in dis.groupby(dis):
        names = list(ds.index)
        rng.shuffle(names)
        if len(names) < 3:
            train_only.append(unit)
            dis_set.update({d: "train" for d in names})
            continue
        n_valid = max(1, int(round(len(names) * RATIO[1])))
        n_test = max(1, int(round(len(names) * RATIO[2])))
        for i, d in enumerate(names):
            dis_set[d] = "valid" if i < n_valid else "test" if i < n_valid + n_test else "train"
    q["set"] = q.disease.map(dis_set)

    cols = ["question", "label", "disease", "category", "intention", "label_share"]
    for s in ["train", "valid", "test"]:
        q[q.set == s][cols].reset_index(drop=True).to_parquet(os.path.join(OUT, f"dept_{s}.parquet"), index=False)

    st["n"] = {s: int((q.set == s).sum()) for s in ["train", "valid", "test"]}
    st["n_diseases"] = {s: int(q[q.set == s].disease.nunique()) for s in ["train", "valid", "test"]}
    st["units_train_only"] = train_only
    st["label_counts"] = {s: q[q.set == s].label.value_counts().to_dict() for s in ["train", "valid", "test"]}
    st["label_share_low"] = int((q.label_share < 0.6).sum())   # 대표 진료과가 60% 미만인 질환의 질문(정답이 애매함)
    # 누수 검사: 같은 질환이 두 묶음에 있으면 안 된다
    st["leak_diseases"] = int(q.groupby("disease").set.nunique().gt(1).sum())
    return st


def main():
    # 두 데이터셋에 난수를 따로 준다. 한쪽 건수가 바뀌어도 다른 쪽 분할이 바뀌지 않게
    stats = {"seed": SEED, "urgency": build_urgency(np.random.default_rng(SEED)),
             "dept": build_dept(np.random.default_rng(SEED + 1))}
    os.makedirs(STATS_DIR, exist_ok=True)
    with open(STATS, "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
