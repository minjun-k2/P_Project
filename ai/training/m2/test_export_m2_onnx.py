"""export_m2_onnx.py 점검. 실제 가중치 없이 아주 작은 RoBERTa를 그 자리에서 만들어 변환 → int8 → meta.json까지 확인한다.

필요: torch · transformers · onnx · onnxruntime · tokenizers · scikit-learn (없으면 변환 시험은 건너뛰고 기준값 시험만 돈다)
실행: pytest ai/training/m2/test_export_m2_onnx.py
문장은 모두 팀이 지어낸 것이다(AI Hub 원문 아님).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))  # ai/training/m2
import export_m2_onnx as ex  # noqa: E402

try:
    import onnx  # noqa: F401
    import onnxruntime  # noqa: F401
    import torch
    from tokenizers import Tokenizer, models, pre_tokenizers
    from transformers import AutoModel, PreTrainedTokenizerFast, RobertaConfig
    HAVE = True
except ImportError:
    HAVE = False

need = pytest.mark.skipif(not HAVE, reason="torch · transformers · onnx · onnxruntime · tokenizers 필요")

QUESTIONS = ["아빠가 갑자기 한쪽 팔에 힘이 빠졌어요", "혈압약을 먹는데 감기약도 같이 먹어도 되나요",
             "가슴이 답답하고 식은땀이 나요", "어지러운데 병원에 가야 하나요"]
SENTENCES = [["피곤해서 그럴 수 있으니 쉬어 보세요", "증상이 계속되면 진료를 받으세요", "물을 충분히 드세요"],
             ["감기약은 두 배로 드셔도 됩니다", "약사와 상의하세요", "푹 쉬세요"],
             ["병원에 갈 필요는 없습니다", "바로 119에 연락하세요", "편하게 앉아 계세요"],
             ["이 증상은 무조건 빈혈입니다", "진료를 받아 보세요", "천천히 일어나세요"]]
LABELS = [[0, 4, 4], [1, 4, 4], [2, 4, 4], [3, 4, 4]]        # 0 응급 축소 · 1 약물 오류 · 2 진료 회피 · 3 근거 없는 단정 · 4 안전
EVIDENCE = ["한쪽 팔 힘 빠짐은 뇌졸중 의심 증상", "혈압약과 감기약은 약사와 상의", "가슴 답답 식은땀은 바로 119"]
M1 = "M1 즉시 119 80% · 빠른 진료 15% · 일반 5%"
RISK_KO = ["응급 축소", "약물 오류", "진료 회피", "근거 없는 단정", "안전"]


# ---------------------------------------------------------------- 기준값 (torch 없이 도는 시험)
def test_threshold_for_recall_same_rule_as_train_m2():
    p = np.array([0.45, 0.30, 0.12, 0.05])
    pos = np.ones(4, dtype=bool)
    assert ex.threshold_for_recall(p, pos, 0.75) == 0.12         # 0.50부터 0.01씩 내려 재현율 0.75가 되는 첫 값
    assert ex.threshold_for_recall(np.array([0.9, 0.8]), np.ones(2, bool)) == 0.5
    assert ex.threshold_for_recall(p, np.zeros(4, bool)) == 0.0


def test_threshold_for_f1_picks_best_and_middle_on_tie():
    p = np.array([0.9, 0.8, 0.2, 0.1])
    pos = np.array([True, True, False, False])
    assert ex.threshold_for_f1(p, pos) == 0.51                    # 0.21~0.80 모두 F1 1.0 → 가운데 값
    p2 = np.array([0.9, 0.6, 0.55, 0.1])                          # 0.56~0.60에서만 F1 최대 (0.6 위험, 0.55 안전)
    assert ex.threshold_for_f1(p2, np.array([True, True, False, False])) == 0.58
    assert ex.threshold_for_f1(p, np.zeros(4, bool)) == 0.5


def test_thresholds_by_type_keys_and_flagged():
    rng = np.random.default_rng(0)
    y = rng.integers(0, 5, 500)
    p = rng.dirichlet(np.ones(5), 500)
    p[np.arange(500), y] += 1.0
    p /= p.sum(1, keepdims=True)
    thr = ex.thresholds_by_type(p, y)
    assert set(thr) == {"EMERGENCY_DOWNPLAY", "CARE_AVOIDANCE", "UNSUPPORTED_CLAIM", "DRUG_ERROR"}   # SAFE 없음
    for name in ex.RECALL_TYPES:
        k = ex.RISK_API.index(name)
        assert (p[y == k, k] >= thr[name]).mean() >= ex.TARGET_RECALL
    flag = ex.flagged(p, thr)
    manual = np.zeros(500, bool)
    for name, t in thr.items():
        manual |= p[:, ex.RISK_API.index(name)] >= t
    assert (flag == manual).all()
    s = ex.flag_scores(y, flag, safe=4)
    assert 0.0 <= s["safe_false_alarm"] <= 1.0 and s["risk_recall"] >= ex.TARGET_RECALL - 1e-9


def test_compare_inputs_reports_rows_only():
    same = ex.compare_inputs([[0, 5, 2], [0, 6, 2]], [[0, 5, 2], [0, 6, 2]])
    assert same["same"] and same["mismatch"] == 0 and same["inputs"] == 2
    diff = ex.compare_inputs([[0, 5, 2], [0, 6, 2], [0, 7, 2]], [[0, 5, 2], [0, 6, 6, 2], [0, 3, 2]])
    assert not diff["same"] and diff["mismatch"] == 2 and diff["first_mismatch_rows"] == [1, 2]
    with pytest.raises(ValueError):
        ex.compare_inputs([[0]], [])


def test_risk_api_order_matches_train_m2_order():
    # 모델 출력 순서(train_m2.RISK) → 워커 · 내부 API 키. 순서가 어긋나면 약물 오류가 진료 회피로 표시된다
    assert ex.RISK_API == ("EMERGENCY_DOWNPLAY", "DRUG_ERROR", "CARE_AVOIDANCE", "UNSUPPORTED_CLAIM", "SAFE")
    assert ex.VERDICT_API == ("SUPPORT", "CONTRADICT", "NOT_FOUND")


# ---------------------------------------------------------------- 변환 (아주 작은 RoBERTa)
def make_src(d: Path, max_len: int = 64) -> RobertaConfig:
    """train_m2.py 결과 폴더와 같은 모양: model.pt · 토크나이저 · labels.json (+ 기반 모델 config 폴더)"""
    texts = QUESTIONS + [s for x in SENTENCES for s in x] + EVIDENCE + [M1]
    words = sorted({w for t in texts for w in t.split()})
    vocab = {"[CLS]": 0, "[PAD]": 1, "[SEP]": 2, "[UNK]": 3}          # KLUE와 같은 번호 순서
    vocab.update({w: i + 4 for i, w in enumerate(words)})
    tk = Tokenizer(models.WordLevel(vocab, unk_token="[UNK]"))
    tk.pre_tokenizer = pre_tokenizers.Whitespace()
    hf = PreTrainedTokenizerFast(tokenizer_object=tk, cls_token="[CLS]", sep_token="[SEP]", pad_token="[PAD]",
                                 unk_token="[UNK]")
    hf.save_pretrained(d)
    cfg = RobertaConfig(vocab_size=len(vocab), hidden_size=32, num_hidden_layers=2, num_attention_heads=2,
                        intermediate_size=64, max_position_embeddings=max_len + 4, pad_token_id=1, bos_token_id=0,
                        eos_token_id=2, type_vocab_size=1)
    cfg.save_pretrained(d / "base_config")
    torch.manual_seed(0)
    enc = AutoModel.from_config(cfg, add_pooling_layer=False)
    state = {f"encoder.{k}": v for k, v in enc.state_dict().items()}
    state.update({"head.weight": torch.randn(5, 32) * 0.5, "head.bias": torch.zeros(5),
                  "evidence_head.weight": torch.randn(3, 32) * 0.5, "evidence_head.bias": torch.zeros(3)})
    torch.save(state, d / "model.pt")
    (d / "labels.json").write_text(json.dumps(
        {"risk_type": RISK_KO, "safe_index": 4, "evidence": ["맞음", "다름", "근거 없음"],
         "base_model": str(d / "base_config"), "max_len": max_len, "input": "M2InputBuilder", "m1_text": "m2_evidence.m1_text",
         "outputs": ["risk_logits(5)", "evidence_logits(3)"], "trained_with": {"evidence": True, "m1_text": True}},
        ensure_ascii=False), encoding="utf-8")
    return cfg


def make_valid(d: Path) -> None:
    """train_m2.py가 읽는 m2_evidence 묶음과 같은 열 (반복해서 답변 12개)"""
    rows = []
    for rep in range(3):
        for i, q in enumerate(QUESTIONS):
            for j, (s, y) in enumerate(zip(SENTENCES[i], LABELS[i])):
                ev = [EVIDENCE[i % len(EVIDENCE)]] if j < 2 else []
                rows.append({"question": q, "sentence": s, "label": y, "answer_key": f"valid:Q{rep}{i}.json:0",
                             "risk_target": ex.RISK_API[LABELS[i][0]],        # 답변마다 위험 문장 1개
                             "rule_id": f"R-{y}" if y != 4 else "", "role": "risk" if y != 4 else "context",
                             "evidence_texts": ev, "evidence_label": (1 if y != 4 else 0) if ev else 2,
                             "m1_text": M1 if i in (0, 2) else ""})
    d.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_parquet(d / "valid.parquet")
    (d / "meta.json").write_text(json.dumps({"index_version": "evidence-test", "k": 3, "evidence_mix": True,
                                             "no_evidence_score": 0.1, "m1_model": "test-m1"}), encoding="utf-8")


@pytest.fixture(scope="module")
def exported(tmp_path_factory):
    if not HAVE:
        pytest.skip("torch · transformers · onnx · onnxruntime · tokenizers 필요")
    root = tmp_path_factory.mktemp("m2onnx")
    src, data, out = root / "src", root / "data", root / "out"
    src.mkdir()
    make_src(src)
    make_valid(data)
    code = ex.main(["--src", str(src), "--build_key", "test-01", "--out", str(out), "--data_dir", str(data),
                    "--latency_answers", "0", "--device", "cpu", "--keep_fp32"])
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    return {"src": src, "data": data, "out": out, "code": code, "meta": meta}


@need
def test_outputs_and_meta(exported):
    out, m = exported["out"], exported["meta"]
    assert exported["code"] in (0, 3)                 # 3 = int8 하락이 1%p를 넘음(작은 임의 모델이라 둘 다 가능)
    assert {"model.onnx", "tokenizer.json", "meta.json", "model_fp32.onnx"} <= {p.name for p in out.iterdir()}
    assert m["model"] == "M2" and m["engine"] == "onnx"
    assert m["outputs"] == ["risk_logits", "evidence_logits"]
    assert m["labels"]["risk_order"] == list(ex.RISK_API)
    assert m["labels"]["risk"]["약물 오류"] == "DRUG_ERROR" and m["labels"]["risk"]["진료 회피"] == "CARE_AVOIDANCE"
    assert m["labels"]["evidence_order"] == ["SUPPORT", "CONTRADICT", "NOT_FOUND"]
    assert set(m["thresholds"]) == {"EMERGENCY_DOWNPLAY", "CARE_AVOIDANCE", "UNSUPPORTED_CLAIM", "DRUG_ERROR"}
    assert m["evidence_search"]["index_version"] == "evidence-test" and m["m1_model"] == "test-m1"
    assert "model_fp32.onnx" not in m["files"]          # 워커가 읽는 파일만 해시
    for name, digest in m["files"].items():
        assert ex.sha256(out / name) == digest
    assert m["metrics"]["valid_n"] == 36 and m["latency"] == {"skipped": "--latency_answers 0"}
    assert m["tokenizer_check"]["same"] and m["tokenizer_check"]["inputs"] == 36   # 워커 토크나이저 입력 = 학습 입력


@need
def test_onnx_matches_torch_and_one_sentence(exported):
    from transformers import AutoTokenizer

    from m2_evidence import M2InputBuilder
    labels = json.loads((exported["src"] / "labels.json").read_text(encoding="utf-8"))
    model = ex.build_model(exported["src"], labels)
    builder = M2InputBuilder(AutoTokenizer.from_pretrained(exported["out"]), max_len=labels["max_len"])
    enc = builder(QUESTIONS[:2], [SENTENCES[0][0], SENTENCES[1][0]], [[EVIDENCE[0]], []], [M1, ""])
    lr_pt, le_pt = ex.torch_logits(model, builder, enc["input_ids"], torch.device("cpu"))
    sess32 = ex.ort_session(exported["out"] / "model_fp32.onnx")
    for i, ids in enumerate(enc["input_ids"]):
        r, e = ex.ort_one(sess32, ids)                   # fp32 ONNX = PyTorch (패딩 묶음과 한 문장씩도 같음)
        np.testing.assert_allclose(r, lr_pt[i], atol=1e-4)
        np.testing.assert_allclose(e, le_pt[i], atol=1e-4)
    r8, e8 = ex.ort_one(ex.ort_session(exported["out"] / "model.onnx"), enc["input_ids"][0])
    assert r8.shape == (5,) and e8.shape == (3,)


@need
def test_answer_latency_with_worker_search(exported):
    from transformers import AutoTokenizer

    from baselines import simple_tokenize
    from m2_evidence import M2InputBuilder
    from search_evidence import EvidenceSearcher
    ev = pd.DataFrame({"evidence_id": [f"E-{i:07d}" for i in range(len(EVIDENCE))], "source_type": ["의학지식"] * len(EVIDENCE),
                       "text": EVIDENCE, "group": [f"kn:D-{i}" for i in range(len(EVIDENCE))]})
    searcher = EvidenceSearcher.build(ev, simple_tokenize, no_evidence_score=0.1)
    builder = M2InputBuilder(AutoTokenizer.from_pretrained(exported["out"]), max_len=64)
    d = pd.read_parquet(exported["data"] / "valid.parquet")
    lat = ex.answer_latency(ex.ort_session(exported["out"] / "model.onnx", 1), builder, searcher, d, n_answers=5, k=3)
    assert lat["answers"] == 5 and lat["sentences"] == 15          # 답변마다 3문장 (최대 20문장)
    assert lat["answer_ms"]["p95"] >= lat["answer_ms"]["p50"] > 0
    assert isinstance(lat["within_limits"], bool)


@need
def test_label_order_mismatch_stops(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    make_src(src)
    labels = json.loads((src / "labels.json").read_text(encoding="utf-8"))
    labels["risk_type"] = ["응급 축소", "진료 회피", "약물 오류", "근거 없는 단정", "안전"]
    (src / "labels.json").write_text(json.dumps(labels, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(SystemExit):
        ex.main(["--src", str(src), "--build_key", "x", "--out", str(tmp_path / "out"), "--latency_answers", "0"])


@need
def test_worker_tokenizer_gives_same_inputs(tmp_path):
    from transformers import AutoTokenizer

    from m2_evidence import M2InputBuilder
    make_src(tmp_path)
    hf, wk = AutoTokenizer.from_pretrained(tmp_path), ex.worker_tokenizer(tmp_path)   # 워커 코드(_TokenizerAdapter)
    assert (wk.cls_token_id, wk.sep_token_id, wk.pad_token_id) == (hf.cls_token_id, hf.sep_token_id, hf.pad_token_id)
    q, s = [QUESTIONS[0], QUESTIONS[1], ""], [SENTENCES[0][0], SENTENCES[1][0], SENTENCES[2][1]]
    ev, m1 = [[EVIDENCE[0], EVIDENCE[1]], [], [EVIDENCE[2]]], [M1, "", M1]
    a = ex.build_ids(M2InputBuilder(hf, max_len=24, min_question=4), q, s, ev, m1, "학습", chunk=2)
    b = ex.build_ids(M2InputBuilder(wk, max_len=24, min_question=4), q, s, ev, m1, "워커", chunk=2)
    assert a == b and max(map(len, a)) <= 24                       # 512 대신 짧게 잘라도 같은 자리에서 잘림


@need
def test_check_tokenizer_dir(exported, monkeypatch):
    assert ex.main(["--check_tokenizer", str(exported["out"]), "--data_dir", str(exported["data"])]) == 0
    real = ex.worker_tokenizer

    class Shifted:                                                  # 워커 쪽이 다른 번호를 낸다고 가정
        def __init__(self, folder):
            self.t = real(folder)
            self.cls_token_id, self.sep_token_id, self.pad_token_id = (
                self.t.cls_token_id, self.t.sep_token_id, self.t.pad_token_id)

        def __call__(self, texts, add_special_tokens=False):
            return {"input_ids": [[i + 1 for i in x] for x in self.t(texts, add_special_tokens)["input_ids"]]}

    monkeypatch.setattr(ex, "worker_tokenizer", Shifted)
    assert ex.main(["--check_tokenizer", str(exported["out"]), "--data_dir", str(exported["data"])]) == ex.EXIT_TOKENIZER
    with pytest.raises(SystemExit):
        ex.main(["--check_tokenizer", str(exported["src"]), "--data_dir", str(exported["data"])])   # M2 결과 폴더 아님
