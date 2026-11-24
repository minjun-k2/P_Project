"""M1 기준선(TF-IDF + 로지스틱 회귀)을 학습해 추론 워커가 읽을 파일로 내보낸다.

v0.5(11/29) 워커는 미세조정 모델 대신 이 기준선으로 응급도·진료과를 판정한다(B안: M1 1차 학습 전 임시).
점수 측정은 baseline_m1.py가 하고, 이 스크립트는 같은 방법(글자 2~4그램, class_weight=balanced, 검증 묶음으로 C 고르기)으로
학습만 해서 저장한다. 시험 묶음은 보지 않는다.

저장 위치는 저장 경로 규칙 초안(빌드키 방식)을 따른다: data/models/m1/<빌드키>/
  m1_urgency.joblib  응급도 3단계 (119 구급 신고로 학습)
  m1_dept.joblib     진료과 (헬스케어 질문으로 학습)
  meta.json          파일 해시·scikit-learn 버전·검증 점수 (워커가 읽기 전에 확인)

실행: python ai/training/export_m1_baseline.py [--build-key 20261125-01]
입력: data/processed/m1/*.parquet (ai/collector/build_m1_dataset.py)
출력: data/models/m1/<빌드키>/ (커밋 금지, .gitignore의 models/·data/)
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import time

import joblib
import sklearn
from sklearn.metrics import f1_score, recall_score
from sklearn.pipeline import Pipeline

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from baseline_m1 import DATA_DIR, EMG, fit_lr, load, vectorizer  # noqa: E402

# 서비스 응급도 이름 (내부 API 협의 초안 4-2)
LEVEL = {"즉시 119": "IMMEDIATE_119", "빠른 진료": "URGENT_CARE", "일반": "GENERAL"}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def git_commit():
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True,
                                       cwd=os.path.dirname(os.path.abspath(__file__))).strip()
    except Exception:
        return None


def train(task, text_col):
    tr, va, _ = load(task)          # 시험 묶음은 쓰지 않는다
    vec = vectorizer()
    Xtr, Xva = vec.fit_transform(tr[text_col]), vec.transform(va[text_col])
    print(f"[{task}] 학습 {len(tr):,} · 검증 {len(va):,} · 특징 {Xtr.shape[1]:,}")
    m, C = fit_lr(Xtr, tr.label, Xva, va.label)
    pred = m.predict(Xva)
    metrics = {"valid_macro_f1": round(f1_score(va.label, pred, average="macro"), 4), "C": C}
    if task == "urgency":
        metrics["valid_recall_ed"] = round(recall_score(va.label, pred, labels=[EMG], average="macro"), 4)
    return Pipeline([("tfidf", vec), ("lr", m)]), metrics


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--build-key", default=time.strftime("%Y%m%d") + "-01")
    a = ap.parse_args()
    out = os.path.join(DATA_DIR, "models", "m1", a.build_key)
    os.makedirs(out, exist_ok=True)

    t0 = time.time()
    urg, mu = train("urgency", "text")
    dept, md = train("dept", "question")
    files = {"m1_urgency.joblib": urg, "m1_dept.joblib": dept}
    for name, obj in files.items():
        joblib.dump(obj, os.path.join(out, name), compress=3)

    meta = {
        "model": "M1", "engine": "baseline", "build_key": a.build_key,
        "method": "TF-IDF(char_wb 2~4그램) + LogisticRegression(class_weight=balanced)",
        "dataset": {"name": "ds-m1", "note": "data/processed/m1 (build_m1_dataset.py)"},
        "labels": {"urgency": {k: LEVEL[k] for k in urg.classes_}, "dept": list(map(str, dept.classes_))},
        "metrics": {"urgency": mu, "dept": md},
        "sklearn_version": sklearn.__version__,
        "python": sys.version.split()[0],
        "code_commit": git_commit(),
        "files": {name: sha256(os.path.join(out, name)) for name in files},
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S+09:00"),
        "train_seconds": round(time.time() - t0, 1),
    }
    with open(os.path.join(out, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    print(json.dumps(meta["metrics"], ensure_ascii=False))
    print(f"저장: {out}")


if __name__ == "__main__":
    main()
