"""M1 기준선(baseline) 점수 측정.

기준선은 '아주 간단한 방법으로 낸 점수'다. 우리가 만들 KLUE-RoBERTa 모델이 이것보다 얼마나 나은지 보여 줘야 하고,
제안서의 목표치(응급 재현율 0.90, 진료과 Macro-F1 0.80)가 현실적인지도 이 점수로 판단한다.

방법
  1. 단어 규칙(응급도만): 신고에 '의식이 없', '숨을 안 쉬' 같은 말이 있으면 '즉시 119'
  2. TF-IDF + 로지스틱 회귀: 글을 글자 조각(2~4글자) 빈도로 바꾸고, 그 빈도로 등급을 고르는 직선 모델
     - 한국어는 띄어쓰기·조사가 다양해서 단어 대신 글자 조각을 쓴다('의식이없' '식이없어' …)
     - 등급 수가 다른 문제(일반 51%, 즉시 119 21%)를 줄이려고 class_weight='balanced'를 쓴다
     - 규제 세기 C는 검증 묶음 점수로 고르고, 시험 묶음은 마지막에 한 번만 본다

실행: python ai/training/baseline_m1.py
입력: data/processed/m1/*.parquet  (ai/collector/build_m1_dataset.py가 만든 것)
출력: data/stats/stats_m1_baseline.json (숫자만)
"""
import json
import os
import re
import time

import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score, precision_score, recall_score

# 경로: 저장소 루트의 data/ 아래에 둔다(.gitignore로 커밋 제외). 다른 곳에 두려면 환경 변수 P_DATA_DIR로 바꾼다
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.environ.get("P_DATA_DIR", os.path.join(REPO, "data"))
STATS_DIR = os.path.join(DATA_DIR, "stats")   # 숫자만 담은 결과 json
DATA = os.path.join(DATA_DIR, "processed", "m1")
OUT = os.path.join(STATS_DIR, "stats_m1_baseline.json")

URG = ["즉시 119", "빠른 진료", "일반"]
EMG = "즉시 119"

# 응급 단어 규칙(임시판). 팀장이 만드는 응급 단어 사전이 나오면 그걸로 바꿔 다시 잰다
RULE = re.compile(r"심정지|숨을\s*안\s*쉬|숨\s*안\s*쉬|숨을\s*못\s*쉬|숨\s*못\s*쉬|호흡이\s*없|호흡\s*곤란|의식이\s*없|의식\s*없|"
                  r"의식을\s*잃|맥박이\s*없|심폐소생|CPR|경련|발작|피를\s*많이|피가\s*많이|마비|쓰러")


def load(task):
    return [pd.read_parquet(os.path.join(DATA, f"{task}_{s}.parquet")) for s in ["train", "valid", "test"]]


def vectorizer():
    return TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), min_df=3, max_features=300_000, sublinear_tf=True)


def fit_lr(Xtr, ytr, Xva, yva, Cs=(0.3, 1.0, 3.0)):
    """검증 묶음 Macro-F1이 가장 높은 C를 고른다"""
    best = None
    for C in Cs:
        m = LogisticRegression(C=C, max_iter=2000, class_weight="balanced")
        m.fit(Xtr, ytr)
        f = f1_score(yva, m.predict(Xva), average="macro")
        print(f"   C={C}: 검증 Macro-F1 {f:.4f}")
        if best is None or f > best[1]:
            best = (m, f, C)
    return best[0], best[2]


def urgency_scores(y, pred):
    return {
        "accuracy": round(accuracy_score(y, pred), 4),
        "macro_f1": round(f1_score(y, pred, average="macro"), 4),
        "emergency_recall": round(recall_score(y, pred, labels=[EMG], average="macro"), 4),
        "emergency_precision": round(precision_score(y, pred, labels=[EMG], average="macro", zero_division=0), 4),
        "confusion": confusion_matrix(y, pred, labels=URG).tolist(),   # 행 = 정답, 열 = 예측 (즉시 119, 빠른 진료, 일반)
    }


def threshold_for_recall(p_emg, is_emg, target=0.90):
    """'즉시 119' 확률이 얼마 이상이면 119로 볼 때 재현율이 target이 되는지 (검증 묶음에서 찾음)"""
    for t in np.arange(0.50, 0.0, -0.01):
        if (p_emg[is_emg] >= t).mean() >= target:
            return round(float(t), 2)
    return 0.0


def run_urgency():
    tr, va, te = load("urgency")
    st = {}
    # 1) 단어 규칙
    for name, d in [("valid", va), ("test", te)]:
        pred = np.where(d.text.str.contains(RULE), EMG, "일반")
        y = d.label.values
        st.setdefault("rule", {})[name] = {
            "emergency_recall": round(recall_score(y, pred, labels=[EMG], average="macro"), 4),
            "emergency_precision": round(precision_score(y, pred, labels=[EMG], average="macro"), 4),
            "flagged_share": round(float((pred == EMG).mean()), 4)}

    # 2) TF-IDF + 로지스틱 회귀
    t0 = time.time()
    vec = vectorizer()
    Xtr, Xva, Xte = vec.fit_transform(tr.text), vec.transform(va.text), vec.transform(te.text)
    m, C = fit_lr(Xtr, tr.label, Xva, va.label)
    st["tfidf_lr"] = {"C": C, "n_features": Xtr.shape[1], "train_seconds": round(time.time() - t0)}
    k = list(m.classes_).index(EMG)
    for name, X, d in [("valid", Xva, va), ("test", Xte, te)]:
        st["tfidf_lr"][name] = urgency_scores(d.label.values, m.predict(X))

    # 3) 응급 재현율 0.90을 맞추려면: 검증 묶음에서 문턱을 정하고 시험 묶음에 적용
    p_va, p_te = m.predict_proba(Xva)[:, k], m.predict_proba(Xte)[:, k]
    t = threshold_for_recall(p_va, va.label.values == EMG)
    flag = p_te >= t
    y_emg = te.label.values == EMG
    st["tfidf_lr"]["recall90_threshold"] = {
        "threshold": t,
        "test_emergency_recall": round(float(flag[y_emg].mean()), 4),
        "test_emergency_precision": round(float(y_emg[flag].mean()), 4),
        "test_flagged_share": round(float(flag.mean()), 4)}

    # 4) 규칙 OR 모델 (서비스 설계: 둘 중 하나라도 응급이면 119)
    rule_te = te.text.str.contains(RULE).values
    either = rule_te | (m.predict(Xte) == EMG)
    st["rule_or_model_test"] = {
        "emergency_recall": round(float(either[y_emg].mean()), 4),
        "emergency_precision": round(float(y_emg[either].mean()), 4),
        "flagged_share": round(float(either.mean()), 4)}

    # 6) 지역별: 지역마다 정답 비율이 크게 다르다(광주 '즉시 119' 43%, 서울 14%).
    #    모델이 증상 대신 '광주 지명'을 응급 신호로 배우는지 보려고 지역별 점수와 지역별 정답 비율을 같이 본다
    pred_te = m.predict(Xte)
    st["by_region_test"] = {}
    for r in sorted(te.region.unique()):
        k_r = (te.region == r).values
        st["by_region_test"][r] = {**urgency_scores(te.label.values[k_r], pred_te[k_r]),
                                   "label_share": te[k_r].label.value_counts(normalize=True).reindex(URG).round(3).to_dict(),
                                   "pred_share": pd.Series(pred_te[k_r]).value_counts(normalize=True).reindex(URG).round(3).to_dict()}
    all_ = pd.concat([tr, va, te])
    st["label_share_by_region"] = pd.crosstab(all_.region, all_.label, normalize="index").round(3).to_dict("index")

    # 모델이 '즉시 119' 쪽으로 가장 크게 본 글자 조각(해석용)
    names = np.array(vec.get_feature_names_out())
    st["top_emergency_ngrams"] = [n.strip() for n in names[np.argsort(m.coef_[k])[::-1][:30]]]
    return st


def run_dept():
    tr, va, te = load("dept")
    t0 = time.time()
    vec = vectorizer()
    Xtr, Xva, Xte = vec.fit_transform(tr.question), vec.transform(va.question), vec.transform(te.question)
    m, C = fit_lr(Xtr, tr.label, Xva, va.label)
    st = {"C": C, "n_features": Xtr.shape[1], "train_seconds": round(time.time() - t0)}
    for name, X, d in [("valid", Xva, va), ("test", Xte, te)]:
        pred = m.predict(X)
        proba = m.predict_proba(X)
        top3 = np.array(m.classes_)[np.argsort(proba, axis=1)[:, ::-1][:, :3]]
        labels = sorted(d.label.unique())
        st[name] = {
            "accuracy": round(accuracy_score(d.label, pred), 4),
            "macro_f1": round(f1_score(d.label, pred, average="macro", labels=labels), 4),
            "top3_accuracy": round(float((top3 == d.label.values[:, None]).any(axis=1).mean()), 4),
            "per_unit_f1": {u: round(f, 3) for u, f in zip(labels, f1_score(d.label, pred, average=None, labels=labels))},
        }
        # 질환별 정답률: 시험 질환은 처음 보는 질환이라, 질환마다 거의 다 맞히거나 거의 다 틀린다
        acc = d.assign(ok=(pred == d.label.values)).groupby("disease").ok.mean()
        st[name]["disease_acc"] = {"n": int(len(acc)), "mostly_right(>=0.8)": int((acc >= 0.8).sum()),
                                   "mostly_wrong(<0.2)": int((acc < 0.2).sum())}
    # 질문 단위로 섞어 나눴다면 점수가 얼마나 부풀까(누수 효과 확인용): 학습 질환의 질문을 따로 떼어 시험
    from sklearn.model_selection import train_test_split
    a, b = train_test_split(tr, test_size=0.1, random_state=42, stratify=tr.label)
    v2 = vectorizer()
    m2 = LogisticRegression(C=C, max_iter=2000, class_weight="balanced").fit(v2.fit_transform(a.question), a.label)
    pb = m2.predict(v2.transform(b.question))
    st["leaky_split_for_comparison"] = {"accuracy": round(accuracy_score(b.label, pb), 4),
                                        "macro_f1": round(f1_score(b.label, pb, average="macro"), 4)}
    return st


def main():
    print("응급도 기준선")
    urg = run_urgency()
    print("진료과 기준선")
    dept = run_dept()
    stats = {"urgency": urg, "dept": dept,
             "targets": {"emergency_recall": 0.90, "dept_macro_f1": 0.80}}
    os.makedirs(STATS_DIR, exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
