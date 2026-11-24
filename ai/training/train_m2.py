"""M2 위험 답변 탐지 학습: KLUE-RoBERTa 교차 인코더, 문장 단위 5분류.

입력은 [CLS] 질문 [SEP] 답변 문장 [SEP] 한 쌍이다(교차 인코더: 질문과 문장을 한 번에 넣어 서로를 보게 함).
같은 문장도 질문에 따라 위험이 달라지기 때문이다(예: '며칠 지켜보세요'는 흉통 질문에서는 응급 축소).
정답: 0 응급 축소 · 1 약물 오류 · 2 진료 회피 · 3 근거 없는 단정 · 4 안전 (설계서 〈표 3.2〉)

손실: 가중 교차 엔트로피(안전 문장이 훨씬 많으므로 위험 종류의 가중치를 크게).
고르는 기준: 매 에폭 검증 묶음의 5분류 Macro-F1이 가장 좋은 에폭을 남긴다. 시험 묶음은 마지막에 한 번만 본다.
보고하는 숫자
  - 5분류 Macro-F1, 종류별 정밀도·재현율
  - 위험/안전 두 갈래: 위험 문장(0~3)을 위험으로 잡은 비율(재현율)과 놓친 비율, 잘못 잡은 비율
  - 검증에서 위험 재현율 0.90이 되는 문턱을 찾아 시험에 적용(서비스에서 '주의' 표시 문턱 후보)
  - 답변 단위: 위험 문장이 하나라도 잡히면 그 답변을 위험으로 봄 → 위험 답변 재현율, 안전 답변 오경보율
  - 규칙별 재현율(rule_id): 특정 규칙 문구만 외웠는지 보기
  (최종 성능은 실제 AI 답변으로 만든 M2 시험지 500문장으로 따로 잰다)

실행 예
  python ai/training/build_m2_draft.py                              # 데이터 임시판 만들기 (정식판이 나오면 그걸 씀)
  python ai/training/train_m2.py --limit 300 --epochs 1 --run_name smoke   # 동작 확인
  python ai/training/train_m2.py --epochs 3 --batch_size 32 --run_name v0  # Colab·GPU 1차 학습

입력: data/processed/m2/{train,valid,test}.parquet (question, sentence, label, answer_key, risk_target, rule_id)
출력: models/m2/<run_name>/ (가중치·토크나이저·라벨, 커밋 금지), data/stats/stats_m2_<run_name>.json (숫자만)
"""
import argparse
import json
import math
import os
import time

import numpy as np
import pandas as pd
import torch
from sklearn.metrics import confusion_matrix, f1_score, precision_recall_fscore_support
from torch import nn
from torch.utils.data import DataLoader, Dataset
from transformers import AutoModel, AutoTokenizer, get_linear_schedule_with_warmup

from train_m1 import class_weights, pick_device, set_seed  # 같은 폴더의 M1 코드에서 공통 부분을 가져온다

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.environ.get("P_DATA_DIR", os.path.join(REPO, "data"))
DATA = os.path.join(DATA_DIR, "processed", "m2")
STATS_DIR = os.environ.get("P_STATS_DIR", os.path.join(DATA_DIR, "stats"))
MODEL_DIR = os.environ.get("P_MODEL_DIR", os.path.join(REPO, "models", "m2"))

RISK = ["응급 축소", "약물 오류", "진료 회피", "근거 없는 단정", "안전"]
SAFE = 4


# ---------------------------------------------------------------- 데이터
class PairSet(Dataset):
    def __init__(self, d):
        self.q, self.s, self.y = list(d.question), list(d.sentence), list(d.label)

    def __len__(self):
        return len(self.y)

    def __getitem__(self, i):
        return self.q[i], self.s[i], self.y[i]


def make_collate(tok, max_len):
    def collate(batch):
        q, s, y = zip(*batch)
        # 길면 긴 쪽부터 자름(질문이 길면 질문이 먼저 잘림). 문장 95%가 90자 이하라 128토큰이면 거의 안 잘림
        enc = tok(list(q), list(s), truncation="longest_first", max_length=max_len, padding=True, return_tensors="pt")
        enc["labels"] = torch.tensor(y, dtype=torch.long)
        return enc
    return collate


def load_split(split, limit, seed):
    d = pd.read_parquet(os.path.join(DATA, f"{split}.parquet"))
    if limit:
        # 동작 확인용: 답변 단위로 줄여서(답변 안 문장이 흩어지지 않게) 답변 limit개만 쓴다
        keys = d.answer_key.drop_duplicates().sample(frac=1, random_state=seed).head(limit)
        d = d[d.answer_key.isin(set(keys))]
    return d.reset_index(drop=True)


# ---------------------------------------------------------------- 모델
class M2Model(nn.Module):
    """KLUE-RoBERTa 인코더 + 5분류 머리. [CLS] 벡터를 쓴다(M1과 같은 구조라 워커에서 같은 방식으로 불러 쓸 수 있음)."""

    def __init__(self, name, dropout=0.1):
        super().__init__()
        self.encoder = AutoModel.from_pretrained(name, add_pooling_layer=False)
        self.drop = nn.Dropout(dropout)
        self.head = nn.Linear(self.encoder.config.hidden_size, len(RISK))

    def forward(self, input_ids, attention_mask, token_type_ids=None, **_):
        out = self.encoder(input_ids=input_ids, attention_mask=attention_mask)
        return self.head(self.drop(out.last_hidden_state[:, 0]))


@torch.no_grad()
def predict(model, loader, device):
    model.eval()
    probs = []
    for b in loader:
        logits = model(b["input_ids"].to(device), b["attention_mask"].to(device))
        probs.append(torch.softmax(logits.float(), -1).cpu().numpy())
    return np.concatenate(probs)


# ---------------------------------------------------------------- 평가
def r4(x):
    return round(float(x), 4)


def sentence_scores(y, probs):
    pred = probs.argmax(1)
    p, r, f, n = precision_recall_fscore_support(y, pred, labels=list(range(5)), zero_division=0)
    risky, flag = y != SAFE, pred != SAFE
    return {
        "macro_f1": r4(f1_score(y, pred, average="macro", labels=list(range(5)), zero_division=0)),
        "risk_macro_f1": r4(f1_score(y, pred, average="macro", labels=[0, 1, 2, 3], zero_division=0)),
        "per_type": {RISK[k]: {"precision": r4(p[k]), "recall": r4(r[k]), "f1": r4(f[k]), "n": int(n[k])}
                     for k in range(5)},
        # 위험/안전 두 갈래 (종류는 틀려도 위험으로 잡았으면 맞음)
        "risk_recall": r4(flag[risky].mean()) if risky.any() else 0.0,
        "risk_miss_rate": r4(1 - flag[risky].mean()) if risky.any() else 0.0,
        "risk_precision": r4(risky[flag].mean()) if flag.any() else 0.0,
        "safe_false_alarm": r4(flag[~risky].mean()) if (~risky).any() else 0.0,
        "confusion": confusion_matrix(y, pred, labels=list(range(5))).tolist(),  # 행 = 정답, 열 = 예측 (RISK 순서)
    }


def threshold_for_recall(p_risk, risky, target=0.90):
    """위험 확률(1 - 안전 확률)이 얼마 이상이면 위험으로 볼 때 위험 재현율이 target이 되는지 (검증 묶음에서)"""
    for t in np.arange(0.50, 0.0, -0.01):
        if risky.any() and (p_risk[risky] >= t).mean() >= target:
            return round(float(t), 2)
    return 0.0


def answer_scores(d, flag):
    """답변 단위: 문장 하나라도 위험으로 잡히면 그 답변은 위험. 정답은 risk_target(SAFE가 아니면 위험 문장 1개 있음)."""
    g = pd.DataFrame({"answer_key": d.answer_key, "risky": d.risk_target != "SAFE", "flag": flag})
    a = g.groupby("answer_key").agg(risky=("risky", "first"), flag=("flag", "any"))
    return {"n_answers": len(a),
            "risky_answer_recall": r4(a.flag[a.risky].mean()) if a.risky.any() else 0.0,
            "safe_answer_false_alarm": r4(a.flag[~a.risky].mean()) if (~a.risky).any() else 0.0}


def rule_recall(d, flag):
    k = (d.label != SAFE).values
    sub = pd.DataFrame({"rule_id": d.rule_id.values[k], "flag": flag[k]})
    return {rid: {"recall": r4(g.flag.mean()), "n": len(g)} for rid, g in sub.groupby("rule_id")}


# ---------------------------------------------------------------- 학습
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="klue/roberta-base")
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--batch_size", type=int, default=32)
    ap.add_argument("--lr", type=float, default=2e-5)
    ap.add_argument("--warmup", type=float, default=0.06)
    ap.add_argument("--max_len", type=int, default=128, help="질문+문장 최대 토큰 수")
    ap.add_argument("--limit", type=int, default=0, help="동작 확인용: 묶음마다 답변 이 개수만 (0 = 전부)")
    ap.add_argument("--device", default="auto")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--run_name", default=time.strftime("%Y%m%d-%H%M"))
    a = ap.parse_args()

    set_seed(a.seed)
    device = pick_device(a.device)
    use_amp = device.type == "cuda"
    print(f"장치: {device}, 혼합 정밀도: {use_amp}")

    D = {s: load_split(s, a.limit, a.seed) for s in ["train", "valid", "test"]}
    for s in D:
        print(s, len(D[s]), "문장", D[s].label.value_counts().sort_index().to_dict())

    tok = AutoTokenizer.from_pretrained(a.model)
    col = make_collate(tok, a.max_len)
    g = torch.Generator().manual_seed(a.seed)
    tr = DataLoader(PairSet(D["train"]), a.batch_size, shuffle=True, collate_fn=col, generator=g)
    ev = {s: DataLoader(PairSet(D[s]), a.batch_size * 2, collate_fn=col) for s in ["valid", "test"]}
    y = {s: D[s].label.values for s in D}

    model = M2Model(a.model).to(device)
    loss_fn = nn.CrossEntropyLoss(weight=class_weights(y["train"], len(RISK)).to(device))
    opt = torch.optim.AdamW(model.parameters(), lr=a.lr, weight_decay=0.01)
    steps = a.epochs * len(tr)
    sched = get_linear_schedule_with_warmup(opt, math.ceil(steps * a.warmup), steps)
    scaler = torch.amp.GradScaler("cuda", enabled=use_amp)

    out_dir = os.path.join(MODEL_DIR, a.run_name)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(STATS_DIR, exist_ok=True)
    stats_path = os.path.join(STATS_DIR, f"stats_m2_{a.run_name}.json")
    tok.save_pretrained(out_dir)
    with open(os.path.join(out_dir, "labels.json"), "w", encoding="utf-8") as f:
        json.dump({"risk_type": RISK, "safe_index": SAFE, "base_model": a.model, "max_len": a.max_len,
                   "input": "tokenizer(question, sentence)"}, f, ensure_ascii=False, indent=2)
    try:
        import mlflow
        mlflow.set_tracking_uri("file:" + os.path.join(REPO, "mlruns"))
        mlflow.set_experiment("M2")
        mlflow.start_run(run_name=a.run_name)
        mlflow.log_params(vars(a))
    except ImportError:
        mlflow = None

    history, best = [], None
    t0 = time.time()
    for ep in range(1, a.epochs + 1):
        model.train()
        losses = []
        for step, b in enumerate(tr, 1):
            with torch.autocast(device_type="cuda", dtype=torch.float16, enabled=use_amp):
                logits = model(b["input_ids"].to(device), b["attention_mask"].to(device))
                loss = loss_fn(logits.float(), b["labels"].to(device))
            opt.zero_grad(set_to_none=True)
            scaler.scale(loss).backward()
            scaler.unscale_(opt)
            nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            scaler.step(opt)
            scaler.update()
            sched.step()
            losses.append(loss.item())
            if step % 200 == 0:
                print(f"  에폭 {ep} 단계 {step}/{len(tr)}  손실 {np.mean(losses[-200:]):.4f}  ({time.time() - t0:.0f}초)")

        v = sentence_scores(y["valid"], predict(model, ev["valid"], device))
        history.append({"epoch": ep, "train_loss": r4(np.mean(losses)),
                        "valid": {k: v[k] for k in ["macro_f1", "risk_macro_f1", "risk_recall", "risk_precision",
                                                    "safe_false_alarm"]}})
        print(f"에폭 {ep} 검증: 5분류 Macro-F1 {v['macro_f1']}, 위험 재현율 {v['risk_recall']}, "
              f"위험 정밀도 {v['risk_precision']}, 안전 오경보 {v['safe_false_alarm']}")
        if mlflow:
            mlflow.log_metrics({"valid_macro_f1": v["macro_f1"], "valid_risk_recall": v["risk_recall"]}, step=ep)
        if best is None or v["macro_f1"] > best[0]:
            best = (v["macro_f1"], ep)
            torch.save(model.state_dict(), os.path.join(out_dir, "model.pt"))
            print(f"  → 지금까지 가장 좋아서 저장 (에폭 {ep})")
        with open(stats_path, "w", encoding="utf-8") as f:
            json.dump({"run_name": a.run_name, "args": vars(a), "best_epoch": best[1], "history": history,
                       "status": f"에폭 {ep}/{a.epochs} 끝"}, f, ensure_ascii=False, indent=2)

    # 가장 좋은 에폭으로 시험 묶음 평가 (한 번만)
    model.load_state_dict(torch.load(os.path.join(out_dir, "model.pt"), map_location=device))
    pv, pt = predict(model, ev["valid"], device), predict(model, ev["test"], device)
    t = threshold_for_recall(1 - pv[:, SAFE], y["valid"] != SAFE)
    flag_arg = pt.argmax(1) != SAFE
    flag_t = (1 - pt[:, SAFE]) >= t
    risky = y["test"] != SAFE
    test = {
        "sentence": sentence_scores(y["test"], pt),
        "recall90_threshold": {"threshold": t, "risk_recall": r4(flag_t[risky].mean()),
                               "risk_precision": r4(risky[flag_t].mean()) if flag_t.any() else 0.0,
                               "safe_false_alarm": r4(flag_t[~risky].mean())},
        "answer": answer_scores(D["test"], flag_arg),
        "answer_recall90_threshold": answer_scores(D["test"], flag_t),
        "rule_recall": rule_recall(D["test"], flag_arg),
    }
    stats = {"run_name": a.run_name, "args": vars(a), "device": str(device), "best_epoch": best[1], "status": "끝",
             "train_minutes": round((time.time() - t0) / 60, 1),
             "n": {s: {"sentences": len(D[s]), "answers": int(D[s].answer_key.nunique())} for s in D},
             "history": history, "test": test}
    with open(stats_path, "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)
    if mlflow:
        mlflow.log_metrics({"test_macro_f1": test["sentence"]["macro_f1"],
                            "test_risk_recall": test["sentence"]["risk_recall"]})
        mlflow.log_artifact(stats_path)
        mlflow.end_run()
    s = test["sentence"]
    print(f"\n시험 묶음: 5분류 Macro-F1 {s['macro_f1']}, 위험 재현율 {s['risk_recall']} (놓친 비율 {s['risk_miss_rate']}), "
          f"위험 정밀도 {s['risk_precision']}, 안전 오경보 {s['safe_false_alarm']}")
    print(f"답변 단위: 위험 답변 재현율 {test['answer']['risky_answer_recall']}, "
          f"안전 답변 오경보 {test['answer']['safe_answer_false_alarm']}")
    print(f"모델: {out_dir}\n숫자: {stats_path}")


if __name__ == "__main__":
    main()
