"""M2 위험 답변 탐지 학습: KLUE-RoBERTa 교차 인코더, 문장 단위 5분류 + 근거 일치 보조 출력 (11/28판).

입력(11/28~): [CLS] 질문 [SEP] 문장 [SEP] 근거1 [SEP] 근거2 [SEP] 근거3 [SEP] M1 결과 [SEP] (최대 512토큰)
  - 근거·M1 결과 글은 ai/training/m2/m2_evidence.py(임경섭)가 붙인 data/processed/m2_evidence/를 읽는다.
    그 폴더가 없으면 data/processed/m2/를 읽고 근거·M1 칸은 비운다(입력 자리만 빠짐, 코드는 그대로 돈다).
  - 입력 맞추기는 m2_evidence.M2InputBuilder를 그대로 쓴다. 워커도 같은 함수·같은 M1 글 형식(m2_evidence.m1_text)을 써야 한다.
  - 학습 때 M1 칸(--drop_m1)·근거 칸(--drop_evidence)을 일부 비운다. 서비스에서 M1 결과가 늦거나(ANSWER 작업 emergency=null)
    근거가 없을 때도 판정하고, ablation(근거 없이·M1 없이)을 같은 모델로 잴 수 있게 하려는 것.
보조 출력: 근거 일치 3분류(0 맞음·1 다름·2 근거 없음, evidence_label). -1은 손실에서 뺀다. 손실 = 주 손실 + --aux_weight × 보조 손실
평가(시험 묶음): 전체 입력 / M1 없이 / 근거 없이 / 둘 다 없이 4가지로 같은 모델을 잰다(현욱 ablation과 같은 조합).
  짝 변형(role=pair)이 있으면 '같은 응급 축소 문장이 M1 높은 질문에서는 위험, 낮은 질문에서는 안전'을 맞힌 비율도 낸다.

(11/25판 설명) 질문과 문장을 한 번에 넣어 서로를 보게 한다.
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
  python ai/training/m2/build_m2_data.py                               # 데이터 정식판
  python ai/training/m2/m2_evidence.py --m1_dir <M1 폴더>            # 근거·M1 결과 글 붙이기 → data/processed/m2_evidence/
  python ai/training/m2/train_m2.py --limit 300 --epochs 1 --run_name smoke   # 동작 확인
  python ai/training/m2/train_m2.py --epochs 3 --batch_size 16 --run_name v1  # Colab·GPU 1차 학습 (512토큰이라 묶음 16)

입력: data/processed/m2_evidence/{train,valid,test}.parquet (없으면 data/processed/m2/)
      question, sentence, label, answer_key, risk_target, rule_id (+ evidence_texts, evidence_label, m1_text, role)
출력: models/m2/<run_name>/ (가중치·토크나이저·라벨, 커밋 금지), data/stats/stats_m2_<run_name>.json (숫자만)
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
from sklearn.metrics import confusion_matrix, f1_score, precision_recall_fscore_support
from torch import nn
from torch.utils.data import DataLoader, Dataset
from transformers import AutoModel, AutoTokenizer, get_linear_schedule_with_warmup

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # ai/training (M1 코드)
from train_m1 import class_weights, pick_device, set_seed  # noqa: E402  M1 코드에서 공통 부분을 가져온다

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, os.path.join(REPO, "ai", "training", "m2"))
from m2_evidence import M2InputBuilder  # noqa: E402  (임경섭: 근거·M1 결과까지 512토큰에 맞추기)

DATA_DIR = os.environ.get("P_DATA_DIR", os.path.join(REPO, "data"))
DATA_EVIDENCE = os.path.join(DATA_DIR, "processed", "m2_evidence")
DATA_PLAIN = os.path.join(DATA_DIR, "processed", "m2")
STATS_DIR = os.environ.get("P_STATS_DIR", os.path.join(DATA_DIR, "stats"))
MODEL_DIR = os.environ.get("P_MODEL_DIR", os.path.join(REPO, "models", "m2"))

RISK = ["응급 축소", "약물 오류", "진료 회피", "근거 없는 단정", "안전"]
SAFE = 4
EVIDENCE = ["맞음", "다름", "근거 없음"]   # m2/common.VERDICTS, API는 SUPPORT·CONTRADICT·NOT_FOUND
NO_AUX = -1
MODES = {"full": (True, True), "no_m1": (False, True), "no_evidence": (True, False), "none": (False, False)}  # (M1, 근거)


# ---------------------------------------------------------------- 데이터
def _as_list(x):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return []
    return [str(t) for t in list(x)]


class PairSet(Dataset):
    def __init__(self, d):
        self.q, self.s, self.y = list(d.question), list(d.sentence), list(d.label)
        n = len(self.y)
        self.ev = [_as_list(x) for x in d.evidence_texts] if "evidence_texts" in d else [[] for _ in range(n)]
        self.m1 = [x if isinstance(x, str) else "" for x in d.m1_text] if "m1_text" in d else [""] * n
        self.aux = [int(x) for x in d.evidence_label] if "evidence_label" in d else [NO_AUX] * n

    def __len__(self):
        return len(self.y)

    def __getitem__(self, i):
        return self.q[i], self.s[i], self.ev[i], self.m1[i], self.y[i], self.aux[i]


def make_collate(build, use_m1=True, use_evidence=True, drop_m1=0.0, drop_evidence=0.0, seed=0):
    """M2InputBuilder로 [질문·문장·근거·M1] 입력을 만든다. 학습 때는 drop_* 비율만큼 그 칸을 비운다(그때 보조 라벨은 뺌)."""
    rng = random.Random(seed)

    def collate(batch):
        q, s, ev, m1, y, aux = map(list, zip(*batch))
        for i in range(len(y)):
            if not use_m1 or (drop_m1 and rng.random() < drop_m1):
                m1[i] = ""
            if not use_evidence or (drop_evidence and rng.random() < drop_evidence):
                ev[i], aux[i] = [], NO_AUX
        enc = build.pad(build(q, s, ev, m1))
        return {"input_ids": torch.tensor(enc["input_ids"]), "attention_mask": torch.tensor(enc["attention_mask"]),
                "labels": torch.tensor(y, dtype=torch.long), "aux": torch.tensor(aux, dtype=torch.long)}
    return collate


def data_dir():
    if os.path.exists(os.path.join(DATA_EVIDENCE, "train.parquet")):
        return DATA_EVIDENCE
    print(f"[알림] {DATA_EVIDENCE}가 없어 {DATA_PLAIN}를 읽습니다. 근거·M1 칸은 비고 보조 출력은 학습되지 않습니다 "
          "(먼저 ai/training/m2/m2_evidence.py)")
    return DATA_PLAIN


def load_split(split, limit, seed, src=None):
    d = pd.read_parquet(os.path.join(src or data_dir(), f"{split}.parquet"))
    if limit:
        # 동작 확인용: 답변 단위로 줄여서(답변 안 문장이 흩어지지 않게) 답변 limit개만 쓴다
        keys = d.answer_key.drop_duplicates().sample(frac=1, random_state=seed).head(limit)
        d = d[d.answer_key.isin(set(keys))]
    return d.reset_index(drop=True)


# ---------------------------------------------------------------- 모델
class M2Model(nn.Module):
    """KLUE-RoBERTa 인코더 + 위험 5분류 머리 + 근거 일치 3분류 보조 머리. 둘 다 [CLS] 벡터를 쓴다.
    forward는 (위험 로짓, 근거 로짓)을 돌려준다. ONNX로 내보낼 때도 출력 2개(risk_logits, evidence_logits)."""

    def __init__(self, name, dropout=0.1):
        super().__init__()
        self.encoder = AutoModel.from_pretrained(name, add_pooling_layer=False)
        self.drop = nn.Dropout(dropout)
        self.head = nn.Linear(self.encoder.config.hidden_size, len(RISK))
        self.evidence_head = nn.Linear(self.encoder.config.hidden_size, len(EVIDENCE))

    def forward(self, input_ids, attention_mask, token_type_ids=None, **_):
        h = self.drop(self.encoder(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state[:, 0])
        return self.head(h), self.evidence_head(h)


@torch.no_grad()
def predict(model, loader, device):
    """→ (위험 5분류 확률, 근거 3분류 확률)"""
    model.eval()
    probs, ev = [], []
    for b in loader:
        logits, ev_logits = model(b["input_ids"].to(device), b["attention_mask"].to(device))
        probs.append(torch.softmax(logits.float(), -1).cpu().numpy())
        ev.append(torch.softmax(ev_logits.float(), -1).cpu().numpy())
    return np.concatenate(probs), np.concatenate(ev)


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


def evidence_scores(aux, ev_probs):
    """근거 일치 보조 출력: 라벨이 있는 문장(-1 제외)의 정확도·Macro-F1"""
    k = aux != NO_AUX
    if not k.any():
        return {"n": 0}
    pred = ev_probs[k].argmax(1)
    return {"n": int(k.sum()), "accuracy": r4((pred == aux[k]).mean()),
            "macro_f1": r4(f1_score(aux[k], pred, average="macro", labels=[0, 1, 2], zero_division=0))}


def pair_scores(d, probs):
    """짝 변형: 같은 응급 축소 문장이 M1 높은 질문(role=risk)에서는 위험, 낮은 질문(role=pair)에서는 안전으로 나왔는지"""
    if "role" not in d or not (d.role == "pair").any():
        return {"n": 0}
    flag = probs.argmax(1) != SAFE
    risk = (d.role == "risk") & (d.risk_target == "EMERGENCY_DOWNPLAY")
    pair = d.role == "pair"
    pr, pp = flag[risk.values], flag[pair.values]
    return {"n_risk": int(risk.sum()), "n_pair": int(pair.sum()),
            "high_question_flagged": r4(pr.mean()) if len(pr) else 0.0,
            "low_question_not_flagged": r4(1 - pp.mean()) if len(pp) else 0.0}


# ---------------------------------------------------------------- 학습
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="klue/roberta-base")
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--batch_size", type=int, default=32)
    ap.add_argument("--lr", type=float, default=2e-5)
    ap.add_argument("--warmup", type=float, default=0.06)
    ap.add_argument("--max_len", type=int, default=512, help="질문+문장+근거+M1 최대 토큰 수 (M2InputBuilder)")
    ap.add_argument("--aux_weight", type=float, default=0.3, help="근거 일치 보조 손실 무게")
    ap.add_argument("--drop_m1", type=float, default=0.2, help="학습 때 M1 칸을 비울 비율")
    ap.add_argument("--drop_evidence", type=float, default=0.1, help="학습 때 근거 칸을 비울 비율")
    ap.add_argument("--data_dir", default=None, help="데이터 폴더 (기본: m2_evidence가 있으면 그것, 없으면 m2)")
    ap.add_argument("--limit", type=int, default=0, help="동작 확인용: 묶음마다 답변 이 개수만 (0 = 전부)")
    ap.add_argument("--device", default="auto")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--run_name", default=time.strftime("%Y%m%d-%H%M"))
    a = ap.parse_args()

    set_seed(a.seed)
    device = pick_device(a.device)
    use_amp = device.type == "cuda"
    print(f"장치: {device}, 혼합 정밀도: {use_amp}")

    src = a.data_dir or data_dir()
    D = {s: load_split(s, a.limit, a.seed, src) for s in ["train", "valid", "test"]}
    for s in D:
        print(s, len(D[s]), "문장", D[s].label.value_counts().sort_index().to_dict())
    has_ev = "evidence_texts" in D["train"]
    has_m1 = "m1_text" in D["train"] and D["train"].m1_text.fillna("").str.len().gt(0).any()
    print(f"데이터 {src}: 근거 {'있음' if has_ev else '없음'}, M1 결과 글 {'있음' if has_m1 else '없음'}")

    tok = AutoTokenizer.from_pretrained(a.model)
    build = M2InputBuilder(tok, max_len=a.max_len)
    g = torch.Generator().manual_seed(a.seed)
    tr = DataLoader(PairSet(D["train"]), a.batch_size, shuffle=True, generator=g,
                    collate_fn=make_collate(build, drop_m1=a.drop_m1, drop_evidence=a.drop_evidence, seed=a.seed))

    def loader(split, mode="full"):
        m1, evd = MODES[mode]
        return DataLoader(PairSet(D[split]), a.batch_size * 2, collate_fn=make_collate(build, use_m1=m1, use_evidence=evd))
    ev = {s: loader(s) for s in ["valid", "test"]}
    y = {s: D[s].label.values for s in D}
    aux = {s: (D[s].evidence_label.values.astype(int) if "evidence_label" in D[s] else np.full(len(D[s]), NO_AUX))
           for s in D}

    model = M2Model(a.model).to(device)
    loss_fn = nn.CrossEntropyLoss(weight=class_weights(y["train"], len(RISK)).to(device))
    aux_fn = nn.CrossEntropyLoss(ignore_index=NO_AUX)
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
        json.dump({"risk_type": RISK, "safe_index": SAFE, "evidence": EVIDENCE, "base_model": a.model, "max_len": a.max_len,
                   "input": "m2_evidence.M2InputBuilder: [CLS] 질문 [SEP] 문장 [SEP] 근거1..3 [SEP] M1 결과 [SEP]",
                   "m1_text": "m2_evidence.m1_text: 'M1 즉시 119 87% · 빠른 진료 10% · 일반 3%' (확률 큰 순서), M1 결과 없으면 빈칸",
                   "outputs": ["risk_logits(5)", "evidence_logits(3)"],
                   "trained_with": {"evidence": bool(has_ev), "m1_text": bool(has_m1),
                                    "drop_m1": a.drop_m1, "drop_evidence": a.drop_evidence}},
                  f, ensure_ascii=False, indent=2)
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
                logits, ev_logits = model(b["input_ids"].to(device), b["attention_mask"].to(device))
                loss = loss_fn(logits.float(), b["labels"].to(device))
                aux_y = b["aux"].to(device)
                if (aux_y != NO_AUX).any():
                    loss = loss + a.aux_weight * aux_fn(ev_logits.float(), aux_y)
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

        pv_ep, ev_ep = predict(model, ev["valid"], device)
        v = sentence_scores(y["valid"], pv_ep)
        v["evidence"] = evidence_scores(aux["valid"], ev_ep)
        history.append({"epoch": ep, "train_loss": r4(np.mean(losses)),
                        "valid": {k: v[k] for k in ["macro_f1", "risk_macro_f1", "risk_recall", "risk_precision",
                                                    "safe_false_alarm", "evidence"]}})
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
    pv, _ = predict(model, ev["valid"], device)
    pt, pt_ev = predict(model, ev["test"], device)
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
        "evidence": evidence_scores(aux["test"], pt_ev),
        "pairs": pair_scores(D["test"], pt),
    }
    # 같은 모델을 입력 칸만 바꿔 잰다 (ablation: M1 없이 · 근거 없이 · 둘 다 없이)
    test["by_input"] = {"full": {k: test["sentence"][k] for k in ["macro_f1", "risk_recall", "safe_false_alarm"]}}
    for mode in ["no_m1", "no_evidence", "none"]:
        pm, _ = predict(model, loader("test", mode), device)
        sc = sentence_scores(y["test"], pm)
        test["by_input"][mode] = {**{k: sc[k] for k in ["macro_f1", "risk_recall", "safe_false_alarm"]},
                                  "pairs": pair_scores(D["test"], pm)}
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
    print(f"근거 일치 보조: {test['evidence']}  짝 변형: {test['pairs']}")
    for mode, r in test["by_input"].items():
        print(f"  입력 {mode}: Macro-F1 {r['macro_f1']}, 위험 재현율 {r['risk_recall']}, 안전 오경보 {r['safe_false_alarm']}")
    print(f"모델: {out_dir}\n숫자: {stats_path}")


if __name__ == "__main__":
    main()
