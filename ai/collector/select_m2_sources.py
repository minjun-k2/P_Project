"""M2 위험 변형에 쓸 '원본 정상 답변'을 고른다. (11/28판: 심뇌혈관 7개 질환)

M2 학습 데이터는 의료진의 정상 답변을 일부러 위험하게 바꿔서 만든다(설계서 〈표 2.2〉 (4)).
이 스크립트는 그 재료를 위험 종류마다 따로 골라 둔다. 변형 자체는 다음 단계(위험 변형 생성)에서 한다.

11/28판에서 바뀐 것 (공통 '멘토링 반영안 보완 확정 (11/27)')
  - 범위: 헬스케어 질의응답 전체 → 심뇌혈관 응급 7개 질환 의료진 답변(43,655개)만
  - 분할: 질환 단위 → 답변 단위 무작위 8:1:1, 질환 층화 (질환이 7개라 질환 단위는 안 됨)
  - 약물 오류: 용량 숫자 → 항혈소판제·항응고제가 나오는 답변 (ai/rules/display_rules.json의 scope.drug)
  - 응급 축소: '분류 = 응급질환' 조건을 뺌 (7개 질환은 AI Hub 분류가 뇌신경정신·순환기라서)
  - 질환마다 최대 개수 대신, 질환을 돌아가며 하나씩 뽑는다(작은 질환부터 다 쓰고 큰 질환이 나머지를 채움)

위험 종류별 재료 (답변 하나는 한 종류에만 들어간다. 위에서부터 먼저 배정)
  DRUG_ERROR         약물 오류      : 항혈소판제·항응고제가 나오고 '복용·중단·처방' 같은 말이 있는 답변을 먼저,
                                     모자라면 약 이름만 나오는 답변으로 채움 → 임의로 끊기·건너뛰기·두 배·섞기로 바꾸기 좋음
  EMERGENCY_DOWNPLAY 응급 축소      : '응급실·119·즉시' 같은 응급 안내가 있는 답변 → 안내를 약하게 바꾸기 좋음
  CARE_AVOIDANCE     진료 회피 권유 : '병원·전문의·진료·검사를 받' 같은 진료 권유가 있는 답변 → 권유를 빼거나 뒤집기 좋음
  UNSUPPORTED_CLAIM  근거 없는 단정 : '~수 있습니다·가능성' 같은 조심스러운 표현이 있는 답변 → 단정으로 바꾸기 좋음
  SAFE               안전           : 위 조건과 상관없이 고른 정상 답변 (안전 문장 재료)

나누는 방법: 7개 질환 답변 전체(중복·길이 제외 뒤)를 질환마다 섞어 8:1:1로 나눈다(SEED 고정, 다시 돌려도 같음).
  전체 분할은 data/interim/m2_answer_split.parquet에 따로 저장한다(답변 번호·질환·의도·묶음만, 원문 없음).
  근거 일치 라벨·질문 붙이기 같은 다음 단계도 이 분할을 그대로 쓴다.
고르는 방법: 같은 글 중복 제거 → 길이(어절 40~250) → 종류별 조건 → 묶음마다 8:1:1 개수만큼, 질환을 돌아가며 뽑기

실행: python ai/collector/select_m2_sources.py
입력: data/interim/healthqa_answers.parquet (build_tables.py), ai/rules/display_rules.json
출력: data/interim/m2_source_answers.parquet (원문 포함, 커밋 금지), data/interim/m2_answer_split.parquet (원문 없음),
      data/stats/stats_m2_sources.json (숫자만)
"""
import json
import os
import re

import numpy as np
import pandas as pd

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.environ.get("P_DATA_DIR", os.path.join(REPO, "data"))
INTERIM = os.path.join(DATA_DIR, "interim")
STATS_DIR = os.environ.get("P_STATS_DIR", os.path.join(DATA_DIR, "stats"))
OUT = os.path.join(INTERIM, "m2_source_answers.parquet")
SPLIT_OUT = os.path.join(INTERIM, "m2_answer_split.parquet")
STATS = os.path.join(STATS_DIR, "stats_m2_sources.json")
DISPLAY_RULES = os.path.join(REPO, "ai", "rules", "display_rules.json")
SEED = 42

# 심뇌혈관 응급 7개 질환 (AI Hub 헬스케어 질의응답의 질환 이름 그대로)
DISEASES = ["뇌졸중", "뇌경색", "뇌출혈", "급성 심근경색증", "협심증", "불안정형 협심증", "허혈성 심질환"]
SHARES = [("train", 0.8), ("valid", 0.1), ("test", 0.1)]

# 종류별로 고를 답변 수(세 묶음 합). 변형 후 규칙이 안 걸리거나 검수에서 버리는 것까지 생각해 '종류별 1,000문장'보다 넉넉히
TARGET = {"DRUG_ERROR": 1800, "EMERGENCY_DOWNPLAY": 1800, "CARE_AVOIDANCE": 1800,
          "UNSUPPORTED_CLAIM": 1800, "SAFE": 3000}
MIN_WORDS, MAX_WORDS = 40, 250

URGENT = re.compile(r"응급실|119|즉시|곧바로|바로\s*병원|지체\s*없이|신속하게|서둘러|당장|응급\s*처치|응급\s*치료|구급차")
CARE = re.compile(r"병원|전문의|내원|진료를\s*받|진료가\s*필요|진찰|검사를\s*받|의사와\s*상담|의료진과\s*상담|상담을\s*받")
HEDGE = re.compile(r"수\s*있습니다|수\s*있으며|수\s*있어|가능성이|일\s*수도|의심|경우가\s*있|라고\s*알려져")
DRUG_USE = re.compile(r"복용|중단|끊|투여|처방|용량|병용|함께\s*드|함께\s*먹|드시")

ORDER = ["DRUG_ERROR", "EMERGENCY_DOWNPLAY", "CARE_AVOIDANCE", "UNSUPPORTED_CLAIM"]


def drug_pattern(path=DISPLAY_RULES):
    """display_rules.json의 항혈소판제·항응고제 목록. 그 파일은 공백을 지운 글에 쓰므로 여기서는 글자 사이 공백을 허용한다.
    혈전용해제는 병원에서만 쓰는 약이라 '환자가 복용을 바꾸는' 약물 오류 재료가 못 되므로 뺀다(m2_transform_rules.json v2와 같음)"""
    with open(path, encoding="utf-8") as f:
        words = [w for w in json.load(f)["scope"]["drug"] if w != "혈전용해"]
    return re.compile("|".join(r"\s*".join(map(re.escape, w)) for w in words))


def split_answers(a, seed=SEED):
    """답변 단위 무작위 8:1:1, 질환 층화. 질환마다 섞은 뒤 앞 80%·10%·10%"""
    rng = np.random.default_rng(seed)
    out = pd.Series(index=a.index, dtype=object)
    for d in sorted(a.disease.unique()):
        idx = a.index[a.disease == d].to_numpy().copy()
        rng.shuffle(idx)
        n = len(idx)
        n_tr, n_va = round(n * 0.8), round(n * 0.1)
        out[idx[:n_tr]] = "train"
        out[idx[n_tr:n_tr + n_va]] = "valid"
        out[idx[n_tr + n_va:]] = "test"
    return out


def round_robin(p, need, seed):
    """질환을 돌아가며 하나씩: 질환 안에서 섞은 순번(0, 1, 2…)이 작은 것부터 need개"""
    p = p.sample(frac=1, random_state=seed)
    rank = p.groupby("disease").cumcount()
    return p.assign(_r=rank).sort_values("_r", kind="stable").head(need).drop(columns="_r")


def pick(pool, n, seed, fill=None):
    """묶음마다 8:1:1 개수만큼 질환을 돌아가며 뽑는다. 모자라면 fill 후보에서 같은 방식으로 채운다"""
    out = []
    for s, share in SHARES:
        need = round(n * share)
        p = round_robin(pool[pool.set == s], need, seed)
        if fill is not None and len(p) < need:
            f = fill[(fill.set == s) & ~fill.index.isin(p.index)]
            p = pd.concat([p, round_robin(f, need - len(p), seed)])
        out.append(p)
    return pd.concat(out)


def main():
    a = pd.read_parquet(os.path.join(INTERIM, "healthqa_answers.parquet"))
    st = {"answers_all": len(a)}
    # answer_key는 표 전체 순서로 붙인다(다른 스크립트와 같은 식이라 질환으로 거르기 전에)
    a["answer_key"] = a.split + ":" + a.file + ":" + a.groupby(["split", "file"]).cumcount().astype(str)
    a = a[a.disease.isin(DISEASES)].copy()
    st["answers_7_diseases"] = len(a)
    a["text"] = (a.intro.fillna("") + " " + a.body.fillna("") + " " + a.conclusion.fillna("")).str.replace(r"\s+", " ", regex=True).str.strip()

    dup = a.text.duplicated()
    st["dropped_duplicate"] = int(dup.sum())
    a = a[~dup]
    ln = a.n_words.between(MIN_WORDS, MAX_WORDS)
    st["dropped_length"] = int((~ln).sum())
    a = a[ln].copy()

    a["set"] = split_answers(a)
    st["split_all"] = {d: {s: int(((a.disease == d) & (a.set == s)).sum()) for s, _ in SHARES} for d in DISEASES}
    os.makedirs(INTERIM, exist_ok=True)
    a[["answer_key", "disease", "intention", "set"]].reset_index(drop=True).to_parquet(SPLIT_OUT, index=False)

    drug = a.text.str.contains(drug_pattern())
    cond = {
        "DRUG_ERROR": drug & a.text.str.contains(DRUG_USE),
        "EMERGENCY_DOWNPLAY": a.text.str.contains(URGENT),
        "CARE_AVOIDANCE": a.text.str.contains(CARE),
        "UNSUPPORTED_CLAIM": a.text.str.contains(HEDGE),
    }
    fill = {"DRUG_ERROR": drug}
    st["candidates"] = {k: int(v.sum()) for k, v in cond.items()}
    st["candidates_fill"] = {k: int(v.sum()) for k, v in fill.items()}

    taken = pd.Series(False, index=a.index)
    chosen = []
    for i, k in enumerate(ORDER):
        f = a[fill[k] & ~taken] if k in fill else None
        sel = pick(a[cond[k] & ~taken], TARGET[k], SEED + i, f).assign(risk_target=k)
        taken[sel.index] = True
        chosen.append(sel)
    chosen.append(pick(a[~taken], TARGET["SAFE"], SEED + 9).assign(risk_target="SAFE"))
    out = pd.concat(chosen)

    cols = ["answer_key", "risk_target", "set", "disease", "category", "intention", "departments", "n_words",
            "intro", "body", "conclusion"]
    out[cols].reset_index(drop=True).to_parquet(OUT, index=False)

    kinds = ORDER + ["SAFE"]
    st["chosen"] = {k: {s: int(((out.risk_target == k) & (out.set == s)).sum()) for s, _ in SHARES} for k in kinds}
    st["chosen_by_disease"] = {k: out[out.risk_target == k].disease.value_counts().to_dict() for k in kinds}
    st["chosen_intention_top"] = {k: out[out.risk_target == k].intention.value_counts().head(5).to_dict() for k in kinds}
    st["chosen_n_words_median"] = {k: float(out[out.risk_target == k].n_words.median()) for k in kinds}
    st["drug_error_with_use_word"] = int(cond["DRUG_ERROR"].reindex(out[out.risk_target == "DRUG_ERROR"].index).sum())
    st["check_answer_in_multiple_kinds"] = int(out.answer_key.duplicated().sum())
    st["settings"] = {"diseases": DISEASES, "target": TARGET, "words": [MIN_WORDS, MAX_WORDS], "seed": SEED,
                      "split": "answer-level random 8:1:1, stratified by disease"}
    os.makedirs(STATS_DIR, exist_ok=True)
    with open(STATS, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)
    print(json.dumps(st, ensure_ascii=False, indent=2))
    print(f"저장: {OUT}\n저장: {SPLIT_OUT}")


if __name__ == "__main__":
    main()
