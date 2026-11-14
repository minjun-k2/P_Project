"""지역 단서 검사: 119 신고 글만 보고 신고 지역(서울·인천·광주)을 맞히는 모델을 만들어 본다.

왜 하나: 응급도 정답 비율이 지역마다 크게 다르다(즉시 119: 광주 43%, 서울 14%). 글에 지역 단서가 남아 있으면
M1이 증상 대신 지역을 보고 응급도를 고른다. 이 모델이 지역을 잘 맞힐수록 단서가 많이 남아 있다는 뜻이다.
  - 아무 단서가 없으면: 모두 '서울'로 찍는 수준(정확도 약 0.68, Macro-F1 약 0.27)
  - 모델이 가장 크게 본 글자 조각을 보면 무엇이 단서인지 알 수 있다(지명? 사투리? 말투?)

실행: python ai/training/check_region_leak.py
입력: data/processed/m1/urgency_*.parquet → 출력: data/stats/stats_region_leak.json
"""
import json
import os

import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score
from sklearn.model_selection import train_test_split

# 경로: 저장소 루트의 data/ 아래에 둔다(.gitignore로 커밋 제외). 다른 곳에 두려면 환경 변수 P_DATA_DIR로 바꾼다
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.environ.get("P_DATA_DIR", os.path.join(REPO, "data"))
STATS_DIR = os.path.join(DATA_DIR, "stats")   # 숫자만 담은 결과 json
DATA = os.path.join(DATA_DIR, "processed", "m1")
OUT = os.path.join(STATS_DIR, "stats_region_leak.json")


def main():
    u = pd.concat([pd.read_parquet(os.path.join(DATA, f"urgency_{s}.parquet")) for s in ["train", "valid", "test"]])
    a, b = train_test_split(u, test_size=0.2, random_state=0, stratify=u.region)
    vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), min_df=5, max_features=200_000, sublinear_tf=True)
    m = LogisticRegression(C=1.0, max_iter=2000, class_weight="balanced").fit(vec.fit_transform(a.text), a.region)
    pred = m.predict(vec.transform(b.text))
    majority = b.region.value_counts().index[0]
    names = np.array(vec.get_feature_names_out())
    st = {
        "region_share": b.region.value_counts(normalize=True).round(3).to_dict(),
        "majority_baseline": {"accuracy": round(float((b.region == majority).mean()), 4),
                              "macro_f1": round(f1_score(b.region, [majority] * len(b), average="macro"), 4)},
        "model": {"accuracy": round(accuracy_score(b.region, pred), 4),
                  "macro_f1": round(f1_score(b.region, pred, average="macro"), 4)},
        "top_ngrams": {c: list(dict.fromkeys(n.strip() for n in names[np.argsort(m.coef_[i])[::-1][:80]]))[:40]
                       for i, c in enumerate(m.classes_)},
    }
    os.makedirs(STATS_DIR, exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)
    print(json.dumps(st, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
