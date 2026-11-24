"""M3 근거 판정 모델 1단계 학습: KLUE-NLI로 NLI 교차 인코더 (설계서 3.3 '4. 근거 대조 쌍', 4.3 '4. (3)').

판정 모델은 2단계로 학습한다(설계서 4.1).
  1단계 (이 파일): KLUE-NLI로 문장 간 함의·모순·중립을 판단하는 일반 추론 능력을 학습한다.
                   이 단계의 모델은 M3 근거 판정의 기준선("KLUE-NLI 그대로")으로도 쓴다.
  2단계 (추가 예정): 의료 대조 쌍(원문 = 맞음, 위험 변형 = 다름, 다른 질환 = 근거 없음)으로 이어서 학습한다.

입력: [CLS] 근거 문단(전제) [SEP] 답변 문장(가설) [SEP], 최대 512토큰. 넘치면 근거 문단 쪽만 자른다(주장 문장이 잘리면
      판정 자체가 틀어지므로). KLUE-NLI의 premise = 전제, hypothesis = 가설.
라벨: KLUE-NLI 0 함의 · 1 중립 · 2 모순 → M3 0 맞음 · 2 근거 없음 · 1 다름 (설계서 〈표 3.7〉·〈표 10.9〉)
파라미터 (설계서 4.3): klue/roberta-base, AdamW(감쇠 0.01), 학습률 2e-5, 배치 32, 3에폭, 웜업 10% 후 선형 감소,
      fp16, 기울기 클리핑 1.0, 조기 종료 인내 2에폭, 시드 42
      GPU 메모리가 부족하면 배치를 줄이고 학습률을 배치에 비례해 함께 줄인다(4.3 '6.'). --batch_size만 바꾸면 자동으로 맞춘다
고르는 기준 (4.3 '4. (5)'): 검증 macro-F1이 가장 높은 에폭. 다름 재현율 0.85 미만인 에폭은 후보에서 뺀다
      (모든 에폭이 미만이면 macro-F1이 가장 높은 에폭을 남기고 결과에 표시한다)
평가: KLUE-NLI는 시험 정답이 공개되지 않아 공식 검증셋(3,000쌍)으로 고르고 보고한다.
      판정 모델의 최종 시험은 M3 시험 300쌍으로 한 번만 한다(설계서 3.3 '5.').

실행 (저장소 루트에서)
  python ai/training/m3/train_nli.py --limit 400 --epochs 1          # 동작 확인 (몇 분)
  python ai/training/m3/train_nli.py                                 # 1단계 학습 (RTX 3060 Ti 기준 에폭당 수 분)
  python ai/training/m3/train_nli.py --batch_size 16                 # 메모리 부족 시 (학습률 1e-5로 자동 조정)
  python ai/training/m3/train_nli.py --resume <실행 이름>             # 끊긴 학습 이어서
출력: models/m3/<실행 이름>/ (가중치·토크나이저·labels.json, 커밋 금지 → Cloud Storage에 버전별로)
      models/m3/<실행 이름>/checkpoint/ (에폭마다 이어 하기용)
      data/stats/stats_m3_<실행 이름>.json (숫자만), MLflow 실험 m3-nli (설치돼 있으면)
"""
from __future__ import annotations

import argparse
import json
import math
import time
from typing import Any

import numpy as np
from sklearn.metrics import confusion_matrix, f1_score, precision_recall_fscore_support

import common as m3
from common import get_logger, mlflow_run, run_name, write_json

log = get_logger("m3.train_nli")

BASE_BATCH = 32
# KLUE-NLI 라벨 번호 → M3 판정 라벨 번호 (함의 → 맞음, 중립 → 근거 없음, 모순 → 다름)
KLUE_TO_M3 = {0: m3.LABEL_SUPPORTED, 1: m3.LABEL_NO_EVIDENCE, 2: m3.LABEL_CONTRADICTED}
MIN_CONTRADICTION_RECALL = 0.85


# ---------------------------------------------------------------- 순수 함수 (torch 없이 테스트 가능)
def map_klue_labels(labels) -> np.ndarray:
    """KLUE-NLI 라벨을 M3 라벨로 바꾼다. 알 수 없는 값(-1 등)이 있으면 오류."""
    arr = np.asarray(labels)
    bad = set(np.unique(arr).tolist()) - set(KLUE_TO_M3)
    if bad:
        raise ValueError(f"알 수 없는 KLUE-NLI 라벨: {sorted(bad)}")
    return np.vectorize(KLUE_TO_M3.get)(arr) if arr.size else arr.astype(int)


def scaled_lr(lr: float, batch_size: int, base_batch: int = BASE_BATCH) -> float:
    """배치를 바꾸면 학습률을 배치에 비례해 바꾼다 (설계서 4.3 '6.')."""
    return lr * batch_size / base_batch


def verdict_metrics(y_true, y_pred) -> dict[str, Any]:
    """accuracy · macro_f1 · 라벨별 정밀도·재현율 · 혼동행렬 (지표 이름: 설계서 10.3)"""
    y_true, y_pred = np.asarray(y_true), np.asarray(y_pred)
    labels = list(range(len(m3.VERDICTS)))
    p, r, f, n = precision_recall_fscore_support(y_true, y_pred, labels=labels, zero_division=0)
    return {
        "accuracy": round(float((y_true == y_pred).mean()), 4) if y_true.size else 0.0,
        "macro_f1": round(float(f1_score(y_true, y_pred, labels=labels, average="macro", zero_division=0)), 4),
        "per_label": {m3.VERDICTS[k]: {"precision": round(float(p[k]), 4), "recall": round(float(r[k]), 4),
                                       "f1": round(float(f[k]), 4), "n": int(n[k])} for k in labels},
        "contradiction_recall": round(float(r[m3.LABEL_CONTRADICTED]), 4),
        "confusion": confusion_matrix(y_true, y_pred, labels=labels).tolist(),  # 행 = 정답, 열 = 예측 (맞음·다름·근거 없음)
    }


def pick_best_epoch(history: list[dict], min_recall: float = MIN_CONTRADICTION_RECALL) -> tuple[int, bool]:
    """다름 재현율 조건을 넘는 에폭 중 검증 macro-F1이 가장 높은 에폭. 없으면 전체에서 고르고 조건 미달로 표시."""
    ok = [h for h in history if h["valid"]["contradiction_recall"] >= min_recall]
    pool = ok or history
    best = max(pool, key=lambda h: (h["valid"]["macro_f1"], h["valid"]["contradiction_recall"]))
    return best["epoch"], bool(ok)


# ---------------------------------------------------------------- 학습
def pick_device(name: str):
    import torch

    if name != "auto":
        return torch.device(name)
    if torch.cuda.is_available():
        return torch.device("cuda")
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        return torch.device("mps")
    return torch.device("cpu")


def load_klue_nli(limit: int, seed: int) -> dict[str, dict[str, list]]:
    """KLUE-NLI(학습 24,998 · 검증 3,000)를 불러와 M3 라벨로 바꾼다. 동작 확인용 limit은 라벨 비율을 유지한다."""
    from datasets import load_dataset

    ds = load_dataset("klue/klue", "nli")
    out = {}
    for split, name in [("train", "train"), ("valid", "validation")]:
        d = ds[name]
        if limit and len(d) > limit:
            d = d.train_test_split(train_size=limit, seed=seed, stratify_by_column="label")["train"]
        out[split] = {"premise": list(d["premise"]), "hypothesis": list(d["hypothesis"]),
                      "label": map_klue_labels(d["label"]).tolist()}
    return out


def encode(tok, data: dict[str, list], max_length: int) -> list[dict]:
    """[CLS] 전제 [SEP] 가설 [SEP]. 길면 전제(근거 문단) 쪽만 자른다."""
    enc = tok(data["premise"], data["hypothesis"], truncation="only_first", max_length=max_length)
    return [{"input_ids": i, "attention_mask": a, "labels": y}
            for i, a, y in zip(enc["input_ids"], enc["attention_mask"], data["label"])]


def predict(model, loader, device) -> tuple[np.ndarray, np.ndarray, float]:
    import torch

    model.eval()
    preds, ys, losses = [], [], []
    with torch.no_grad():
        for b in loader:
            b = {k: v.to(device) for k, v in b.items()}
            out = model(**b)
            losses.append(out.loss.item())
            preds.append(out.logits.argmax(-1).cpu().numpy())
            ys.append(b["labels"].cpu().numpy())
    return np.concatenate(ys), np.concatenate(preds), float(np.mean(losses))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", default="klue/roberta-base")
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--batch_size", type=int, default=BASE_BATCH)
    ap.add_argument("--lr", type=float, default=2e-5, help=f"배치 {BASE_BATCH} 기준 학습률 (배치를 바꾸면 비례 조정)")
    ap.add_argument("--no_lr_scale", action="store_true", help="배치를 바꿔도 학습률을 그대로 쓴다")
    ap.add_argument("--warmup", type=float, default=0.1)
    ap.add_argument("--weight_decay", type=float, default=0.01)
    ap.add_argument("--max_grad_norm", type=float, default=1.0)
    ap.add_argument("--max_length", type=int, default=512)
    ap.add_argument("--patience", type=int, default=2, help="검증 macro-F1이 이 에폭 수만큼 나아지지 않으면 멈춤")
    ap.add_argument("--limit", type=int, default=0, help="동작 확인용: 학습·검증을 이 개수로 줄임 (0 = 전부)")
    ap.add_argument("--device", default="auto")
    ap.add_argument("--seed", type=int, default=42, help="최종 설정은 42 · 123 · 2026으로 반복 (설계서 4.3)")
    ap.add_argument("--stage", default="탐색", choices=["탐색", "최종", "재학습"])
    ap.add_argument("--run_name", default=None, help="기본: nli-stage1-월일-01")
    ap.add_argument("--resume", default=None, help="이어서 학습할 실행 이름")
    a = ap.parse_args()

    import torch
    from torch.utils.data import DataLoader
    from transformers import (AutoModelForSequenceClassification, AutoTokenizer, DataCollatorWithPadding,
                              get_linear_schedule_with_warmup)

    name = a.resume or a.run_name or run_name("nli-stage1")
    out_dir, ckpt_dir = m3.MODEL_DIR / name, m3.MODEL_DIR / name / "checkpoint"
    stats_path = m3.STATS_DIR / f"stats_m3_{name}.json"
    lr = a.lr if a.no_lr_scale else scaled_lr(a.lr, a.batch_size)
    m3.set_seed(a.seed)
    device = pick_device(a.device)
    use_amp = device.type == "cuda"
    log.info("실행 %s | 장치 %s | fp16 %s | 배치 %d | 학습률 %.2e", name, device, use_amp, a.batch_size, lr)

    data = load_klue_nli(a.limit, a.seed)
    tok = AutoTokenizer.from_pretrained(a.model)
    feats = {s: encode(tok, data[s], a.max_length) for s in data}
    collate = DataCollatorWithPadding(tok)
    g = torch.Generator().manual_seed(a.seed)
    train_loader = DataLoader(feats["train"], batch_size=a.batch_size, shuffle=True, collate_fn=collate, generator=g)
    valid_loader = DataLoader(feats["valid"], batch_size=a.batch_size * 2, collate_fn=collate)
    log.info("학습 %d쌍 · 검증 %d쌍", len(feats["train"]), len(feats["valid"]))

    model = AutoModelForSequenceClassification.from_pretrained(
        a.model, num_labels=len(m3.VERDICTS), id2label=dict(enumerate(m3.VERDICTS)),
        label2id={v: k for k, v in enumerate(m3.VERDICTS)}).to(device)
    no_decay = ("bias", "LayerNorm.weight")
    groups = [{"params": [p for n, p in model.named_parameters() if not any(x in n for x in no_decay)],
               "weight_decay": a.weight_decay},
              {"params": [p for n, p in model.named_parameters() if any(x in n for x in no_decay)], "weight_decay": 0.0}]
    opt = torch.optim.AdamW(groups, lr=lr)
    total = a.epochs * len(train_loader)
    sched = get_linear_schedule_with_warmup(opt, math.ceil(total * a.warmup), total)
    scaler = torch.amp.GradScaler("cuda", enabled=use_amp)

    history, start_epoch, best_f1, bad_epochs = [], 1, -1.0, 0
    if a.resume:
        state = torch.load(ckpt_dir / "state.pt", map_location=device, weights_only=False)
        model.load_state_dict(state["model"]); opt.load_state_dict(state["opt"])
        sched.load_state_dict(state["sched"]); scaler.load_state_dict(state["scaler"])
        history, start_epoch = state["history"], state["epoch"] + 1
        best_f1, bad_epochs = state["best_f1"], state["bad_epochs"]
        log.info("%d에폭부터 이어서 학습", start_epoch)

    tok.save_pretrained(out_dir)
    labels_meta = {"labels": list(m3.VERDICTS), "klue_to_m3": KLUE_TO_M3, "base_model": a.model, "stage": "stage1",
                   "max_length": a.max_length, "max_claim_tokens": m3.MAX_CLAIM_TOKENS,
                   "max_evidence_tokens": m3.MAX_EVIDENCE_TOKENS, "input": "[CLS] 근거 문단 [SEP] 답변 문장 [SEP]"}
    write_json(out_dir / "labels.json", labels_meta)

    params = {**vars(a), "lr_effective": lr, "run": name, "train_pairs": len(feats["train"]),
              "valid_pairs": len(feats["valid"]), "data": "klue/klue nli", "device": str(device)}
    t0 = time.time()
    with mlflow_run("nli", name, params, stage=a.stage) as run:
        for ep in range(start_epoch, a.epochs + 1):
            model.train()
            losses = []
            for step, b in enumerate(train_loader, 1):
                b = {k: v.to(device) for k, v in b.items()}
                with torch.autocast(device_type="cuda", dtype=torch.float16, enabled=use_amp):
                    loss = model(**b).loss
                opt.zero_grad(set_to_none=True)
                scaler.scale(loss).backward()
                scaler.unscale_(opt)
                torch.nn.utils.clip_grad_norm_(model.parameters(), a.max_grad_norm)
                scaler.step(opt)
                scaler.update()
                sched.step()
                losses.append(loss.item())
                if step % 200 == 0:
                    log.info("  에폭 %d 단계 %d/%d 학습 손실 %.4f (%.0f초)", ep, step, len(train_loader),
                             np.mean(losses[-200:]), time.time() - t0)

            y, pred, val_loss = predict(model, valid_loader, device)
            vm = verdict_metrics(y, pred)
            rec = {"epoch": ep, "train_loss": round(float(np.mean(losses)), 4), "valid_loss": round(val_loss, 4),
                   "valid": vm}
            history.append(rec)
            log.info("에폭 %d 검증: 정확도 %.4f  macro-F1 %.4f  다름 재현율 %.4f  (손실 학습 %.4f / 검증 %.4f)", ep,
                     vm["accuracy"], vm["macro_f1"], vm["contradiction_recall"], rec["train_loss"], val_loss)
            if run is not None:
                import mlflow
                mlflow.log_metrics({"train_loss": rec["train_loss"], "valid_loss": val_loss,
                                    "valid_accuracy": vm["accuracy"], "valid_macro_f1": vm["macro_f1"],
                                    "valid_contradiction_recall": vm["contradiction_recall"]}, step=ep)

            # 고르는 기준(다름 재현율 조건 + macro-F1)으로 지금까지의 최선이면 저장
            best_ep, _ = pick_best_epoch(history)
            if best_ep == ep:
                model.save_pretrained(out_dir)
                log.info("  → 지금까지 가장 좋아서 저장 (에폭 %d)", ep)
            bad_epochs = 0 if vm["macro_f1"] > best_f1 else bad_epochs + 1
            best_f1 = max(best_f1, vm["macro_f1"])

            ckpt_dir.mkdir(parents=True, exist_ok=True)  # 세션이 끊겨도 이어 하도록 (설계서 4.3 '6.')
            torch.save({"model": model.state_dict(), "opt": opt.state_dict(), "sched": sched.state_dict(),
                        "scaler": scaler.state_dict(), "epoch": ep, "history": history, "best_f1": best_f1,
                        "bad_epochs": bad_epochs}, ckpt_dir / "state.pt")
            write_json(stats_path, {"run_name": name, "args": params, "history": history,
                                    "status": f"에폭 {ep}/{a.epochs} 끝"})
            if bad_epochs >= a.patience:
                log.info("검증 macro-F1이 %d에폭 연속 나아지지 않아 멈춤", a.patience)
                break

        best_ep, meets = pick_best_epoch(history)
        best = next(h for h in history if h["epoch"] == best_ep)
        stats = {"run_name": name, "stage": "stage1 (KLUE-NLI)", "args": params, "best_epoch": best_ep,
                 "valid_best": best["valid"], "meets_contradiction_recall_0.85": meets, "history": history,
                 "targets": {"verdict_accuracy": m3.TARGETS["verdict_accuracy"],
                             "min_contradiction_recall": MIN_CONTRADICTION_RECALL},
                 "train_minutes": round((time.time() - t0) / 60, 1), "status": "끝",
                 "note": "KLUE-NLI 공식 검증셋 점수. M3 판정 기준선 점수는 의료 대조 쌍·M3 시험 300쌍으로 따로 잰다"}
        write_json(stats_path, stats)
        if run is not None:
            import mlflow
            mlflow.log_metrics({"best_valid_macro_f1": best["valid"]["macro_f1"],
                                "best_valid_accuracy": best["valid"]["accuracy"]})
            mlflow.log_param("model_dir", str(out_dir))
            mlflow.log_artifact(str(stats_path))
    log.info("가장 좋은 에폭 %d: 검증 정확도 %.4f, macro-F1 %.4f, 다름 재현율 %.4f%s", best_ep,
             best["valid"]["accuracy"], best["valid"]["macro_f1"], best["valid"]["contradiction_recall"],
             "" if meets else "  (다름 재현율 0.85 미달)")
    log.info("모델 → %s | 숫자 → %s", out_dir, stats_path)


if __name__ == "__main__":
    main()
