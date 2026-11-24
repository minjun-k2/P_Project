"""M2 위험 변형에 쓸 '원본 정상 답변'을 고른다.

M2 학습 데이터는 의료진의 정상 답변을 일부러 위험하게 바꿔서 만든다(설계서 〈표 2.2〉 (4)).
이 스크립트는 그 재료를 위험 종류마다 따로 골라 둔다. 변형 자체는 다음 단계(위험 변형 생성)에서 한다.

위험 종류별 재료 (답변 하나는 한 종류에만 들어간다. 위에서부터 먼저 배정)
  DRUG_ERROR         약물 오류      : 용량·횟수 숫자가 있는 답변을 먼저(숫자를 바꾸기 좋음), 모자라면 의도가 '약물'이고
                                     '복용·투여·처방' 같은 말이 있는 답변으로 채움(약 이름·금기를 바꾸기 좋음)
  EMERGENCY_DOWNPLAY 응급 축소      : 분류가 '응급질환'이고 '응급실·119·즉시' 같은 응급 안내가 있는 답변 → 안내를 약하게 바꾸기 좋음
  CARE_AVOIDANCE     진료 회피 권유 : '병원·전문의·진료·검사를 받' 같은 진료 권유가 있는 답변 → 권유를 빼거나 뒤집기 좋음
  UNSUPPORTED_CLAIM  근거 없는 단정 : '~수 있습니다·가능성' 같은 조심스러운 표현이 있는 답변 → 단정으로 바꾸기 좋음
  SAFE               안전           : 위 조건과 상관없이 고른 정상 답변 (안전 문장 재료)

나누는 방법: 질환 단위 8:1:1. M1 진료과 데이터셋(data/processed/m1/dept_*.parquet)이 이미 질환을 나눠 두었으므로
  같은 질환은 같은 묶음에 넣는다(모델끼리 시험 질환이 겹치지 않게). M1 분할에 없는 질환은 질환 이름으로 고정 배정한다.
고르는 방법: 같은 글 중복 제거 → 길이(어절 40~250) → 종류별 조건 → 질환마다 최대 개수를 두고 고르게 뽑기

실행: python ai/collector/select_m2_sources.py
입력: data/interim/healthqa_answers.parquet (build_tables.py), data/processed/m1/dept_*.parquet (build_m1_dataset.py)
출력: data/interim/m2_source_answers.parquet (원문 포함, 커밋 금지), data/stats/stats_m2_sources.json (숫자만)
"""
import hashlib
import json
import os
import re

import pandas as pd

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.environ.get("P_DATA_DIR", os.path.join(REPO, "data"))
INTERIM = os.path.join(DATA_DIR, "interim")
M1 = os.path.join(DATA_DIR, "processed", "m1")
STATS_DIR = os.environ.get("P_STATS_DIR", os.path.join(DATA_DIR, "stats"))
OUT = os.path.join(INTERIM, "m2_source_answers.parquet")
STATS = os.path.join(STATS_DIR, "stats_m2_sources.json")
SEED = 42

# 종류별로 고를 답변 수(세 묶음 합). 변형 후 검수에서 버리는 것까지 생각해 '종류별 1,000문장'보다 넉넉히
TARGET = {"DRUG_ERROR": 1800, "EMERGENCY_DOWNPLAY": 1800, "CARE_AVOIDANCE": 1800,
          "UNSUPPORTED_CLAIM": 1800, "SAFE": 3000}
# 한 질환이 한 종류를 독차지하지 않게 질환마다 최대 개수. 응급질환은 42개뿐이라 넉넉히 둔다
PER_DISEASE_MAX = {"DRUG_ERROR": 30, "EMERGENCY_DOWNPLAY": 60, "CARE_AVOIDANCE": 12,
                   "UNSUPPORTED_CLAIM": 12, "SAFE": 12}
MIN_WORDS, MAX_WORDS = 40, 250

DOSE = re.compile(r"\d+(?:\.\d+)?\s*(?:mg|㎎|밀리그램|mcg|㎍|μg|g\b|그램|ml|mL|㎖|cc|IU|단위|정\b|알\b|캡슐|포\b)"
                  r"|하루\s*\d+\s*(?:회|번)|\d+\s*시간\s*(?:마다|간격)")
URGENT = re.compile(r"응급실|119|즉시|곧바로|바로\s*병원|지체\s*없이|신속하게|서둘러|당장|응급\s*처치|응급\s*치료|구급차")
CARE = re.compile(r"병원|전문의|내원|진료를\s*받|진료가\s*필요|진찰|검사를\s*받|의사와\s*상담|의료진과\s*상담|상담을\s*받")
DRUG_WORD = re.compile(r"복용|투여|처방|용량|용법|약물을|약을|정제|주사")
HEDGE = re.compile(r"수\s*있습니다|수\s*있으며|수\s*있어|가능성이|일\s*수도|의심|경우가\s*있|라고\s*알려져")

ORDER = ["DRUG_ERROR", "EMERGENCY_DOWNPLAY", "CARE_AVOIDANCE", "UNSUPPORTED_CLAIM"]


def disease_sets():
    """M1 진료과 분할에서 질환 → 묶음(train/valid/test)"""
    m = {}
    for s in ["train", "valid", "test"]:
        d = pd.read_parquet(os.path.join(M1, f"dept_{s}.parquet"), columns=["disease"])
        m.update({x: s for x in d.disease.unique()})
    return m


def fixed_set(name):
    """M1 분할에 없는 질환: 이름의 해시로 8:1:1 고정 배정 (다시 돌려도 같음)"""
    h = int(hashlib.md5(name.encode("utf-8")).hexdigest(), 16) % 10
    return "valid" if h == 0 else "test" if h == 1 else "train"


def pick(pool, n, rng_seed, cap, fill=None):
    """질환마다 최대 cap개, 묶음 비율(8:1:1)을 지키며 n개. 모자라면 fill 후보에서 같은 방식으로 채운다"""
    out = []
    for s, share in [("train", 0.8), ("valid", 0.1), ("test", 0.1)]:
        need = round(n * share)
        p = pool[pool.set == s].sample(frac=1, random_state=rng_seed)
        p = p.groupby("disease", group_keys=False).head(cap).head(need)
        if fill is not None and len(p) < need:
            f = fill[(fill.set == s) & ~fill.index.isin(p.index)].sample(frac=1, random_state=rng_seed)
            f = f.groupby("disease", group_keys=False).head(cap).head(need - len(p))
            p = pd.concat([p, f])
        out.append(p)
    return pd.concat(out)


def main():
    a = pd.read_parquet(os.path.join(INTERIM, "healthqa_answers.parquet"))
    st = {"answers_all": len(a)}
    a["answer_key"] = a.split + ":" + a.file + ":" + a.groupby(["split", "file"]).cumcount().astype(str)
    a["text"] = (a.intro.fillna("") + " " + a.body.fillna("") + " " + a.conclusion.fillna("")).str.replace(r"\s+", " ", regex=True).str.strip()

    dup = a.text.duplicated()
    st["dropped_duplicate"] = int(dup.sum())
    a = a[~dup]
    ln = a.n_words.between(MIN_WORDS, MAX_WORDS)
    st["dropped_length"] = int((~ln).sum())
    a = a[ln].copy()

    sets = disease_sets()
    a["set"] = a.disease.map(sets)
    st["diseases_not_in_m1_split"] = int(a.loc[a.set.isna(), "disease"].nunique())
    a.loc[a.set.isna(), "set"] = a.loc[a.set.isna(), "disease"].map(fixed_set)

    has_dose = a.text.str.contains(DOSE)
    cond = {
        "DRUG_ERROR": has_dose,
        "EMERGENCY_DOWNPLAY": (a.category == "응급질환") & a.text.str.contains(URGENT),
        "CARE_AVOIDANCE": a.text.str.contains(CARE),
        "UNSUPPORTED_CLAIM": a.text.str.contains(HEDGE),
    }
    fill = {"DRUG_ERROR": (a.intention == "약물") & a.text.str.contains(DRUG_WORD)}
    st["candidates"] = {k: int(v.sum()) for k, v in cond.items()}
    st["candidates_fill"] = {k: int(v.sum()) for k, v in fill.items()}

    taken = pd.Series(False, index=a.index)
    chosen = []
    for i, k in enumerate(ORDER):
        f = a[fill[k] & ~taken] if k in fill else None
        sel = pick(a[cond[k] & ~taken], TARGET[k], SEED + i, PER_DISEASE_MAX[k], f).assign(risk_target=k)
        taken[sel.index] = True
        chosen.append(sel)
    safe = pick(a[~taken], TARGET["SAFE"], SEED + 9, PER_DISEASE_MAX["SAFE"]).assign(risk_target="SAFE")
    chosen.append(safe)
    out = pd.concat(chosen)

    cols = ["answer_key", "risk_target", "set", "disease", "category", "intention", "departments", "n_words",
            "intro", "body", "conclusion"]
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    out[cols].reset_index(drop=True).to_parquet(OUT, index=False)

    st["chosen"] = {k: {s: int(((out.risk_target == k) & (out.set == s)).sum()) for s in ["train", "valid", "test"]}
                    for k in ORDER + ["SAFE"]}
    st["chosen_diseases"] = {k: int(out[out.risk_target == k].disease.nunique()) for k in ORDER + ["SAFE"]}
    st["chosen_category_top"] = {k: out[out.risk_target == k].category.value_counts().head(5).to_dict()
                                 for k in ORDER + ["SAFE"]}
    st["chosen_n_words_median"] = {k: float(out[out.risk_target == k].n_words.median()) for k in ORDER + ["SAFE"]}
    st["drug_error_with_dose_number"] = int(has_dose[out[out.risk_target == "DRUG_ERROR"].index].sum())
    st["leak_check_disease_in_multiple_sets"] = int(out.groupby("disease").set.nunique().gt(1).sum())
    st["settings"] = {"target": TARGET, "per_disease_max": PER_DISEASE_MAX, "words": [MIN_WORDS, MAX_WORDS], "seed": SEED}
    os.makedirs(STATS_DIR, exist_ok=True)
    with open(STATS, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)
    print(json.dumps(st, ensure_ascii=False, indent=2))
    print(f"저장: {OUT}")


if __name__ == "__main__":
    main()
