"""M1 응급도·진료과 멀티태스크 학습 (KLUE-RoBERTa).

한 인코더(KLUE-RoBERTa)를 두 과제가 같이 쓰고, 출력 머리(head)만 따로 둔다.
  - 응급도 3단계 : 119 구급 신고 글 → 즉시 119 / 빠른 진료 / 일반      (urgency_*.parquet)
  - 진료과       : 헬스케어 질문 → 진료과 (학습 묶음에 있는 단위만)     (dept_*.parquet)
두 정답이 서로 다른 데이터에서 나오므로, 학습할 때 두 과제의 묶음(batch)을 섞어 번갈아 넣는다.
각 묶음은 자기 과제의 손실만 계산한다.

손실: 두 과제 모두 가중 교차 엔트로피(등급이 적을수록 가중치를 크게. 설계서 〈표 3.15〉 팀장 결정).
     응급도는 '일반'이 51%라, 가중치가 없으면 '즉시 119'를 놓치는 쪽으로 기운다.
고르는 기준: 매 에폭 검증 묶음에서 (응급도 Macro-F1 + 진료과 Macro-F1)이 가장 좋은 에폭을 남긴다.
           시험 묶음은 마지막에 한 번만 본다. (최종 성능 보고는 팀이 쓴 300건으로 따로 함)

실행 예
  # 학습 데이터 일부로 동작만 확인 (CPU/MPS에서 몇 분)
  python ai/training/train_m1.py --limit 400 --epochs 1 --run_name smoke
  # Colab·GPU에서 1차 학습
  python ai/training/train_m1.py --epochs 3 --batch_size 32 --run_name v0

입력: data/processed/m1/*.parquet  (ai/collector/build_m1_dataset.py가 만든 것)
출력: models/m1/<run_name>/  (가중치·토크나이저·라벨, 커밋 금지)
      data/stats/stats_m1_<run_name>.json (숫자만)
      mlruns/ (MLflow가 설치돼 있으면 파라미터·지표 기록)
"""
import argparse
import json
import math
import os
import random
import sys
import time

import numpy as np
import pandas as pd
import torch
from sklearn.metrics import confusion_matrix, f1_score, precision_score, recall_score
from torch import nn
from torch.utils.data import DataLoader, Dataset
from transformers import AutoModel, AutoTokenizer, get_linear_schedule_with_warmup

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.environ.get("P_DATA_DIR", os.path.join(REPO, "data"))
DATA = os.path.join(DATA_DIR, "processed", "m1")
STATS_DIR = os.environ.get("P_STATS_DIR", os.path.join(DATA_DIR, "stats"))
MODEL_DIR = os.environ.get("P_MODEL_DIR", os.path.join(REPO, "models", "m1"))
# Colab에서는 P_MODEL_DIR·P_STATS_DIR를 Google Drive 폴더로 두면, 런타임이 끊겨도 에폭마다 저장한 것이 남는다

URG = ["즉시 119", "빠른 진료", "일반"]
EMG = 0  # URG에서 '즉시 119'의 번호

sys.path.insert(0, os.path.join(REPO, "ai", "collector"))
sys.path.insert(0, os.path.join(REPO, "ai", "rules"))
from dept_map import UNITS  # noqa: E402  진료과 단위 순서


# ---------------------------------------------------------------- 데이터
class TextSet(Dataset):
    def __init__(self, texts, labels):
        self.texts, self.labels = list(texts), list(labels)

    def __len__(self):
        return len(self.texts)

    def __getitem__(self, i):
        return self.texts[i], self.labels[i]


def make_collate(tok, max_len):
    def collate(batch):
        texts, labels = zip(*batch)
        enc = tok(list(texts), truncation=True, max_length=max_len, padding=True, return_tensors="pt")
        enc["labels"] = torch.tensor(labels, dtype=torch.long)
        return enc
    return collate


def load_split(task, split, limit, seed):
    d = pd.read_parquet(os.path.join(DATA, f"{task}_{split}.parquet"))
    if limit and len(d) > limit:
        # 동작 확인용: 등급 비율을 유지하며 줄인다
        d = d.groupby("label", group_keys=False).apply(
            lambda g: g.sample(max(1, round(limit * len(g) / len(d))), random_state=seed))
    return d.reset_index(drop=True)


def class_weights(y, n):
    """sklearn의 class_weight='balanced'와 같은 계산: 전체 수 / (등급 수 × 그 등급 수)"""
    cnt = np.bincount(y, minlength=n).astype(float)
    w = np.where(cnt > 0, len(y) / (n * np.maximum(cnt, 1)), 0.0)
    return torch.tensor(w, dtype=torch.float)


# ---------------------------------------------------------------- 모델
class M1Model(nn.Module):
    """공유 인코더 + 응급도 머리 + 진료과 머리. 문장 표현은 첫 토큰([CLS]) 벡터를 쓴다."""

    def __init__(self, name, n_dept, dropout=0.1):
        super().__init__()
        self.encoder = AutoModel.from_pretrained(name, add_pooling_layer=False)  # [CLS]를 직접 쓰므로 pooler는 안 씀
        h = self.encoder.config.hidden_size
        self.drop = nn.Dropout(dropout)
        self.head_urg = nn.Linear(h, len(URG))
        self.head_dept = nn.Linear(h, n_dept)

    def forward(self, input_ids, attention_mask, task, **_):
        out = self.encoder(input_ids=input_ids, attention_mask=attention_mask)
        cls = self.drop(out.last_hidden_state[:, 0])
        return self.head_urg(cls) if task == "urg" else self.head_dept(cls)


# ---------------------------------------------------------------- 평가
@torch.no_grad()
def predict(model, loader, task, device):
    model.eval()
    probs, ys = [], []
    for b in loader:
        logits = model(b["input_ids"].to(device), b["attention_mask"].to(device), task)
        probs.append(torch.softmax(logits.float(), -1).cpu().numpy())
        ys.append(b["labels"].numpy())
    return np.concatenate(probs), np.concatenate(ys)


def urgency_scores(y, pred):
    return {
        "macro_f1": round(f1_score(y, pred, average="macro", labels=[0, 1, 2]), 4),
        "emergency_recall": round(recall_score(y, pred, labels=[EMG], average="macro", zero_division=0), 4),
        "emergency_precision": round(precision_score(y, pred, labels=[EMG], average="macro", zero_division=0), 4),
        "confusion": confusion_matrix(y, pred, labels=[0, 1, 2]).tolist(),  # 행 = 정답, 열 = 예측 (URG 순서)
    }


def dept_scores(y, probs, names):
    pred = probs.argmax(1)
    present = sorted(set(y.tolist()))
    top3 = np.argsort(probs, axis=1)[:, ::-1][:, :3]
    return {
        "accuracy": round(float((pred == y).mean()), 4),
        "macro_f1": round(f1_score(y, pred, average="macro", labels=present), 4),
        "top3_accuracy": round(float((top3 == y[:, None]).any(1).mean()), 4),
        "per_unit_f1": {names[k]: round(f, 3) for k, f in
                        zip(present, f1_score(y, pred, average=None, labels=present))},
    }


def threshold_for_recall(p_emg, is_emg, target=0.90):
    """'즉시 119' 확률이 얼마 이상이면 119로 볼 때 재현율이 target이 되는지 (검증 묶음에서 찾음, 기준선과 같은 방법)"""
    for t in np.arange(0.50, 0.0, -0.01):
        if is_emg.any() and (p_emg[is_emg] >= t).mean() >= target:
            return round(float(t), 2)
    return 0.0


# ---------------------------------------------------------------- 학습
def pick_device(name):
    if name != "auto":
        return torch.device(name)
    if torch.cuda.is_available():
        return torch.device("cuda")
    if torch.backends.mps.is_available():
        return torch.device("mps")
    return torch.device("cpu")


def set_seed(s):
    random.seed(s)
    np.random.seed(s)
    torch.manual_seed(s)


def mixed_batches(urg_loader, dept_loader, rng):
    """두 과제의 묶음 순서를 섞은 목록. 묶음 수 비율은 데이터 크기 비율과 같다."""
    order = ["urg"] * len(urg_loader) + ["dept"] * len(dept_loader)
    rng.shuffle(order)
    it = {"urg": iter(urg_loader), "dept": iter(dept_loader)}
    for task in order:
        yield task, next(it[task])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="klue/roberta-base")
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--batch_size", type=int, default=32)
    ap.add_argument("--lr", type=float, default=2e-5)
    ap.add_argument("--warmup", type=float, default=0.06, help="전체 단계 중 학습률을 천천히 올리는 비율")
    ap.add_argument("--max_len_urg", type=int, default=256, help="119 신고 글 최대 토큰 수 (글자 수 중앙값 약 170)")
    ap.add_argument("--max_len_dept", type=int, default=64, help="건강 질문 최대 토큰 수 (글자 수 중앙값 약 36)")
    ap.add_argument("--dept_loss_weight", type=float, default=1.0, help="진료과 손실에 곱하는 값")
    ap.add_argument("--limit", type=int, default=0, help="동작 확인용: 각 묶음을 이 개수로 줄임 (0 = 전부)")
    ap.add_argument("--device", default="auto")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--run_name", default=time.strftime("%Y%m%d-%H%M"))
    a = ap.parse_args()

    set_seed(a.seed)
    device = pick_device(a.device)
    use_amp = device.type == "cuda"
    print(f"장치: {device}, 혼합 정밀도: {use_amp}")

    # 데이터
    U = {s: load_split("urgency", s, a.limit, a.seed) for s in ["train", "valid", "test"]}
    D = {s: load_split("dept", s, a.limit, a.seed) for s in ["train", "valid", "test"]}
    dept_names = [u for u in UNITS if u in set(D["train"].label)]   # 학습 묶음에 있는 진료과만
    d_id = {u: i for i, u in enumerate(dept_names)}
    for s in D:  # 학습에 없는 진료과는 검증·시험에서도 뺀다 (예측할 수 없음)
        D[s] = D[s][D[s].label.isin(d_id)].reset_index(drop=True)
    u_id = {u: i for i, u in enumerate(URG)}
    yU = {s: U[s].label.map(u_id).values for s in U}
    yD = {s: D[s].label.map(d_id).values for s in D}
    print("응급도", {s: len(U[s]) for s in U}, "진료과", {s: len(D[s]) for s in D}, f"진료과 {len(dept_names)}개")

    tok = AutoTokenizer.from_pretrained(a.model)
    cu, cd = make_collate(tok, a.max_len_urg), make_collate(tok, a.max_len_dept)
    g = torch.Generator().manual_seed(a.seed)
    tr_u = DataLoader(TextSet(U["train"].text, yU["train"]), a.batch_size, shuffle=True, collate_fn=cu, generator=g)
    tr_d = DataLoader(TextSet(D["train"].question, yD["train"]), a.batch_size, shuffle=True, collate_fn=cd, generator=g)
    ev = {("urg", s): DataLoader(TextSet(U[s].text, yU[s]), a.batch_size * 2, collate_fn=cu) for s in ["valid", "test"]}
    ev.update({("dept", s): DataLoader(TextSet(D[s].question, yD[s]), a.batch_size * 2, collate_fn=cd)
               for s in ["valid", "test"]})

    # 모델·손실·최적화
    model = M1Model(a.model, len(dept_names)).to(device)
    loss_u = nn.CrossEntropyLoss(weight=class_weights(yU["train"], len(URG)).to(device))
    loss_d = nn.CrossEntropyLoss(weight=class_weights(yD["train"], len(dept_names)).to(device))
    opt = torch.optim.AdamW(model.parameters(), lr=a.lr, weight_decay=0.01)
    steps = a.epochs * (len(tr_u) + len(tr_d))
    sched = get_linear_schedule_with_warmup(opt, math.ceil(steps * a.warmup), steps)
    scaler = torch.amp.GradScaler("cuda", enabled=use_amp)

    out_dir = os.path.join(MODEL_DIR, a.run_name)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(STATS_DIR, exist_ok=True)
    stats_path = os.path.join(STATS_DIR, f"stats_m1_{a.run_name}.json")
    # 토크나이저·라벨 순서는 처음에 저장 (중간에 끊겨도 저장된 가중치를 쓸 수 있게)
    tok.save_pretrained(out_dir)
    with open(os.path.join(out_dir, "labels.json"), "w", encoding="utf-8") as f:
        json.dump({"urgency": URG, "dept": dept_names, "base_model": a.model,
                   "max_len_urg": a.max_len_urg, "max_len_dept": a.max_len_dept}, f, ensure_ascii=False, indent=2)
    try:
        import mlflow
        mlflow.set_tracking_uri("file:" + os.path.join(REPO, "mlruns"))
        mlflow.set_experiment("M1")
        mlflow.start_run(run_name=a.run_name)
        mlflow.log_params({**vars(a), "n_dept": len(dept_names)})
    except ImportError:
        mlflow = None
        print("MLflow가 없어 기록은 stats json에만 남깁니다")

    rng = random.Random(a.seed)
    history, best = [], None
    t0 = time.time()
    for ep in range(1, a.epochs + 1):
        model.train()
        run = {"urg": [], "dept": []}
        for step, (task, b) in enumerate(mixed_batches(tr_u, tr_d, rng), 1):
            with torch.autocast(device_type="cuda", dtype=torch.float16, enabled=use_amp):
                logits = model(b["input_ids"].to(device), b["attention_mask"].to(device), task)
                y = b["labels"].to(device)
                loss = loss_u(logits.float(), y) if task == "urg" else a.dept_loss_weight * loss_d(logits.float(), y)
            opt.zero_grad(set_to_none=True)
            scaler.scale(loss).backward()
            scaler.unscale_(opt)
            nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            scaler.step(opt)
            scaler.update()
            sched.step()
            run[task].append(loss.item())
            if step % 200 == 0:
                print(f"  에폭 {ep} 단계 {step}/{len(tr_u) + len(tr_d)}  손실 응급도 {np.mean(run['urg'][-200:]):.4f}"
                      f"  진료과 {np.mean(run['dept'][-200:] or [0]):.4f}  ({time.time() - t0:.0f}초)")

        # 검증
        pu, yu = predict(model, ev[("urg", "valid")], "urg", device)
        pd_, yd = predict(model, ev[("dept", "valid")], "dept", device)
        vu, vd = urgency_scores(yu, pu.argmax(1)), dept_scores(yd, pd_, dept_names)
        score = vu["macro_f1"] + vd["macro_f1"]
        rec = {"epoch": ep, "train_loss_urg": round(float(np.mean(run["urg"])), 4),
               "train_loss_dept": round(float(np.mean(run["dept"])), 4),
               "valid_urgency": vu, "valid_dept": {k: v for k, v in vd.items() if k != "per_unit_f1"}}
        history.append(rec)
        print(f"에폭 {ep} 검증: 응급도 Macro-F1 {vu['macro_f1']}, 즉시 119 재현율 {vu['emergency_recall']}, "
              f"진료과 Macro-F1 {vd['macro_f1']}, 상위3 {vd['top3_accuracy']}")
        if mlflow:
            mlflow.log_metrics({"valid_urg_macro_f1": vu["macro_f1"], "valid_emg_recall": vu["emergency_recall"],
                                "valid_dept_macro_f1": vd["macro_f1"], "valid_dept_top3": vd["top3_accuracy"]}, step=ep)
        if best is None or score > best[0]:
            best = (score, ep)
            torch.save(model.state_dict(), os.path.join(out_dir, "model.pt"))
            print(f"  → 지금까지 가장 좋아서 저장 (에폭 {ep})")
        with open(stats_path, "w", encoding="utf-8") as f:  # 중간 기록 (끊겨도 에폭별 숫자는 남음)
            json.dump({"run_name": a.run_name, "args": vars(a), "best_epoch": best[1], "history": history,
                       "status": f"에폭 {ep}/{a.epochs} 끝"}, f, ensure_ascii=False, indent=2)

    # 가장 좋은 에폭으로 시험 묶음 평가 (한 번만)
    model.load_state_dict(torch.load(os.path.join(out_dir, "model.pt"), map_location=device))
    pu_va, yu_va = predict(model, ev[("urg", "valid")], "urg", device)
    pu_te, yu_te = predict(model, ev[("urg", "test")], "urg", device)
    pd_te, yd_te = predict(model, ev[("dept", "test")], "dept", device)
    pred_te = pu_te.argmax(1)
    t = threshold_for_recall(pu_va[:, EMG], yu_va == EMG)
    flag = pu_te[:, EMG] >= t
    is_emg = yu_te == EMG
    test = {
        "urgency": urgency_scores(yu_te, pred_te),
        "urgency_recall90_threshold": {
            "threshold": t, "test_emergency_recall": round(float(flag[is_emg].mean()), 4),
            "test_emergency_precision": round(float(is_emg[flag].mean()) if flag.any() else 0.0, 4),
            "test_flagged_share": round(float(flag.mean()), 4)},
        "dept": dept_scores(yd_te, pd_te, dept_names),
    }
    # 지역별 (지역마다 정답 비율이 달라, 모델이 말투로 지역을 짐작하는지 본다)
    test["urgency_by_region"] = {}
    for r in sorted(U["test"].region.unique()):
        k = (U["test"].region == r).values
        test["urgency_by_region"][r] = {**urgency_scores(yu_te[k], pred_te[k]), "n": int(k.sum())}
    # 응급 단어 규칙(ai/rules) OR 모델: 서비스 설계대로 둘 중 하나라도 즉시 119이면 119
    try:
        from emergency_rule import EmergencyRule
        rule = EmergencyRule()
        r_hit = np.array([rule.check(x)["emergency"] for x in U["test"].text])
        either = r_hit | (pred_te == EMG)
        test["rule_only"] = {"emergency_recall": round(float(r_hit[is_emg].mean()), 4),
                             "flagged_share": round(float(r_hit.mean()), 4), "rule_version": rule.version}
        test["rule_or_model"] = {"emergency_recall": round(float(either[is_emg].mean()), 4),
                                 "emergency_precision": round(float(is_emg[either].mean()) if either.any() else 0.0, 4),
                                 "flagged_share": round(float(either.mean()), 4)}
    except Exception as e:  # 규칙 파일이 없어도 학습 결과는 남긴다
        test["rule_or_model"] = f"건너뜀: {e}"

    stats = {"run_name": a.run_name, "args": vars(a), "device": str(device), "best_epoch": best[1], "status": "끝",
             "train_minutes": round((time.time() - t0) / 60, 1),
             "n": {"urgency": {s: len(U[s]) for s in U}, "dept": {s: len(D[s]) for s in D}},
             "history": history, "test": test,
             "baseline_for_comparison": {"emergency_recall": 0.56, "urgency_macro_f1": 0.47, "dept_macro_f1": 0.27}}
    path = stats_path
    with open(path, "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)
    if mlflow:
        mlflow.log_metrics({"test_urg_macro_f1": test["urgency"]["macro_f1"],
                            "test_emg_recall": test["urgency"]["emergency_recall"],
                            "test_dept_macro_f1": test["dept"]["macro_f1"]})
        mlflow.log_artifact(path)
        mlflow.end_run()
    print(f"\n시험 묶음: 응급도 Macro-F1 {test['urgency']['macro_f1']}, 즉시 119 재현율 "
          f"{test['urgency']['emergency_recall']}, 진료과 Macro-F1 {test['dept']['macro_f1']}")
    print(f"기준선: 응급도 Macro-F1 0.47, 즉시 119 재현율 0.56, 진료과 Macro-F1 0.27")
    print(f"모델: {out_dir}\n숫자: {path}")


if __name__ == "__main__":
    main()
