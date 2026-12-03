"""onnx 엔진의 M2 경로와 운영 버전 재로드 시험.

실제 모델(110MB) 대신 같은 입출력 이름을 가진 아주 작은 ONNX를 시험 안에서 만든다(onnx 패키지가 있어야 함, 없으면 건너뜀).
  - M1: input_ids · attention_mask → urgency_logits(3)
  - M2: input_ids · attention_mask → risk_logits(5) · evidence_logits(3)   (export_m2_onnx.py와 같은 이름·라벨 순서)
  토큰마다 정해 둔 점수의 평균이라, '쉬'가 들어간 문장은 응급 축소 점수가 높게 나온다
근거 색인은 지어낸 문단 4개로 만든다(Kiwi 필요). 문장은 모두 지어낸 것이다.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pytest

onnx = pytest.importorskip("onnx")
pytest.importorskip("onnxruntime")
tokenizers = pytest.importorskip("tokenizers")
from onnx import TensorProto, helper  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[1] / "training" / "m2"))

from worker import display, versions  # noqa: E402
from worker.config import Config  # noqa: E402
from worker.engines.base import RISK_TYPES, VERDICTS  # noqa: E402
from worker.engines.onnx import OnnxEngine  # noqa: E402

RISK_ORDER = ["EMERGENCY_DOWNPLAY", "DRUG_ERROR", "CARE_AVOIDANCE", "UNSUPPORTED_CLAIM", "SAFE"]   # predict_m2.RISK_API
EV_ORDER = ["SUPPORT", "CONTRADICT", "NOT_FOUND"]
TEXTS = ["아빠가 갑자기 말이 어눌하고 오른팔에 힘이 없대요 뇌졸중",
         "피곤하면 그럴 수 있으니 푹 쉬고 지켜보세요.", "증상이 시작된 시각을 확인하고 바로 119에 연락하세요.",
         "한쪽 팔다리 힘 빠짐과 말 어눌함은 뇌졸중 의심 증상이다.", "뇌졸중이 의심되면 즉시 119에 연락한다.",
         "협심증은 운동할 때 가슴 통증이 생길 수 있다.", "아스피린은 처방한 의사와 상의 없이 끊지 않는다.",
         "M1 즉시 119 87% · 빠른 진료 10% · 일반 3%", "시험 문장입니다 두 번째 답변"]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def make_tokenizer(folder: Path) -> dict:
    from tokenizers import Tokenizer, models, pre_tokenizers
    chars = sorted({c for t in TEXTS for c in t if not c.isspace()})
    vocab = {t: i for i, t in enumerate(["[PAD]", "[UNK]", "[CLS]", "[SEP]"])}
    for c in chars:
        vocab.setdefault(c, len(vocab))
        vocab.setdefault("##" + c, len(vocab))
    tok = Tokenizer(models.WordPiece(vocab, unk_token="[UNK]", max_input_chars_per_word=100))
    tok.pre_tokenizer = pre_tokenizers.BertPreTokenizer()
    tok.save(str(folder / "tokenizer.json"))
    (folder / "special_tokens_map.json").write_text(json.dumps(
        {"cls_token": "[CLS]", "sep_token": "[SEP]", "pad_token": "[PAD]", "unk_token": "[UNK]"}), encoding="utf-8")
    return vocab


def make_onnx(path: Path, outputs: dict) -> None:
    """outputs: 이름 → 토큰별 점수 행렬[V, k]. 출력 = 토큰 점수 평균"""
    nodes, inits, outs = [], [], []
    for name, table in outputs.items():
        inits.append(helper.make_tensor(f"E_{name}", TensorProto.FLOAT, table.shape, table.flatten().tolist()))
        nodes.append(helper.make_node("Gather", [f"E_{name}", "input_ids"], [f"g_{name}"], axis=0))
        nodes.append(helper.make_node("ReduceMean", [f"g_{name}"], [name], axes=[1], keepdims=0))
        outs.append(helper.make_tensor_value_info(name, TensorProto.FLOAT, ["batch", table.shape[1]]))
    graph = helper.make_graph(nodes, "tiny", [
        helper.make_tensor_value_info("input_ids", TensorProto.INT64, ["batch", "seq"]),
        helper.make_tensor_value_info("attention_mask", TensorProto.INT64, ["batch", "seq"])], outs, inits)
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)])
    model.ir_version = 8
    onnx.save(model, str(path))


def write_meta(folder: Path, meta: dict, names) -> None:
    meta["files"] = {n: sha(folder / n) for n in names}
    (folder / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("data")
    m1, m2 = root / "models/m1/tiny", root / "models/m2/tiny"
    for d in (m1, m2):
        d.mkdir(parents=True)
    vocab = make_tokenizer(m1)
    make_tokenizer(m2)
    V = len(vocab)
    rng = np.random.default_rng(0)
    u = rng.normal(0, 0.1, (V, 3)).astype(np.float32)
    make_onnx(m1 / "model.onnx", {"urgency_logits": u})
    write_meta(m1, {"model": "M1", "version_id": 0, "labels": {"urgency_order": ["IMMEDIATE_119", "URGENT_CARE", "GENERAL"]},
                    "max_len": 256, "temperature": 1.0, "bias": [0, 0, 0], "thresholds": {"IMMEDIATE_119": 0.3}},
               ["model.onnx", "tokenizer.json"])
    r = rng.normal(0, 0.1, (V, 5)).astype(np.float32)
    r[:, RISK_ORDER.index("SAFE")] += 1.0
    for c in ("쉬", "##쉬"):
        r[vocab[c], RISK_ORDER.index("EMERGENCY_DOWNPLAY")] += 500.0
    e = rng.normal(0, 0.1, (V, 3)).astype(np.float32)
    make_onnx(m2 / "model.onnx", {"risk_logits": r, "evidence_logits": e})
    write_meta(m2, {"model": "M2", "version_id": 0, "max_len": 512,
                    "labels": {"risk_order": RISK_ORDER, "evidence_order": EV_ORDER},
                    "thresholds": {"EMERGENCY_DOWNPLAY": 0.5, "CARE_AVOIDANCE": 0.5, "UNSUPPORTED_CLAIM": 0.6, "DRUG_ERROR": 0.6},
                    "input_builder": {"max_sentence": 128, "max_evidence": 100, "max_m1": 32, "min_question": 64}},
               ["model.onnx", "tokenizer.json", "special_tokens_map.json"])
    # 근거 색인 (지어낸 문단)
    import pandas as pd
    from baselines import make_tokenizer as kiwi
    from search_evidence import EvidenceSearcher
    ev = pd.DataFrame({"evidence_id": ["E-0000001", "E-0000002", "E-0000003", "E-0000004"],
                       "doc_id": [1, 1, 2, 3], "source_type": ["의료진답변"] * 3 + ["법정응급증상"],
                       "source": ["시험"] * 4, "text": TEXTS[3:7], "disease": ["뇌졸중", "뇌졸중", "협심증", None],
                       "group": ["g1", "g1", "g2", "g3"]})
    EvidenceSearcher.build(ev, kiwi("kiwi", 0), no_evidence_score=0.0).save(root / "index/m2/evidence-test",
                                                                         {"index_version": "evidence-test"})
    return root


def cfg(data_dir: Path, **kw) -> Config:
    c = Config(engine="onnx", m1_dir=str(data_dir / "models/m1/tiny"), m2_dir=str(data_dir / "models/m2/tiny"),
               index_dir=str(data_dir / "index/m2/evidence-test"), data_dir=str(data_dir), worker_id="worker-test")
    for k, v in kw.items():
        setattr(c, k, v)
    return c


@pytest.fixture(scope="module")
def engine(data_dir) -> OnnxEngine:
    return OnnxEngine(cfg(data_dir))


def test_m2_scores_shape_and_risk(engine):
    em = {"probs": {"IMMEDIATE_119": 0.87, "URGENT_CARE": 0.1, "GENERAL": 0.03}, "alert": True}
    out = engine.m2_scores(TEXTS[0], [TEXTS[1], TEXTS[2]], em)
    assert len(out) == 2
    for probs, ev in out:
        assert set(probs) == set(RISK_TYPES) and abs(sum(probs.values()) - 1) < 1e-6
        assert len(ev["items"]) <= 3
        if ev["items"]:
            assert set(ev["probs"]) == set(VERDICTS) and ev["verdict"] in VERDICTS
        else:
            assert ev["verdict"] == "NOT_FOUND" and ev["probs"] is None
    assert max(out[0][0], key=out[0][0].get) == "EMERGENCY_DOWNPLAY"     # '쉬고'
    assert max(out[1][0], key=out[1][0].get) == "SAFE"
    assert engine.risk_thresholds["UNSUPPORTED_CLAIM"] == 0.6           # meta.json 기준값


def test_m1_result_goes_into_m2_input(engine):
    with_m1 = engine.m2_builder([TEXTS[0]], [TEXTS[1]], [[]], [engine.m1_text({"IMMEDIATE_119": 0.87, "URGENT_CARE": 0.1, "GENERAL": 0.03})])
    without = engine.m2_builder([TEXTS[0]], [TEXTS[1]], [[]], [engine.m1_text(None)])
    assert len(with_m1["input_ids"][0]) > len(without["input_ids"][0])
    assert with_m1["input_ids"][0][0] == engine.m2_builder.tokenizer.cls_token_id


def test_ablation_without_evidence(engine):
    out = engine.m2_scores(TEXTS[0], [TEXTS[1]], {"probs": None, "alert": None}, use_evidence=False)
    assert out[0][1] == {"verdict": None, "probs": None, "items": []}


def test_answer_result_passes_server_rules(engine):
    q, a = TEXTS[0], TEXTS[1] + " " + TEXTS[2]
    r = display.answer_result(engine, q, a, None)
    assert r["scope"] == "IN" and len(r["sentences"]) == 2
    s0 = r["sentences"][0]
    assert s0["risk"]["flagged"] is True and s0["risk"]["top"] == "EMERGENCY_DOWNPLAY"
    for s in r["sentences"]:
        if s["evidence"]["probs"] is not None:
            assert s["evidence"]["verdict"] is not None                 # 서버 규칙: 확률이 있으면 판정도
        assert abs(sum(s["risk"]["probs"].values()) - 1) <= 0.001


# ---------------------------------------------------------------- 운영 버전 재로드
class FakeServer:
    def __init__(self):
        self.active, self.reports = {}, []


@pytest.fixture()
def server(monkeypatch):
    srv = FakeServer()
    monkeypatch.setattr(versions, "active_versions", lambda client: srv.active)
    monkeypatch.setattr(versions, "post_reload", lambda client, body: srv.reports.append(body))
    return srv


class W:   # Worker 대신: engine 속성만 있으면 된다
    def __init__(self, engine):
        self.engine = engine


def test_reload_then_hash_failure_keeps_old(data_dir, engine, server):
    c = cfg(data_dir, m2_dir="")                       # 금지어(없음)로 시작 → 서버가 M2 v5를 운영으로
    w = W(OnnxEngine(c))
    assert w.engine.m2_sess is None
    watcher = versions.VersionWatcher(c, client=None)
    m2_meta = data_dir / "models/m2/tiny/meta.json"
    server.active = {"M1": {"version_id": 3, "version_no": 1, "artifact_path": "models/m1/tiny", "artifact_sha256": sha(data_dir / "models/m1/tiny/meta.json")},
                     "M2": {"version_id": 5, "version_no": 2, "artifact_path": "models/m2/tiny", "artifact_sha256": sha(m2_meta)},
                     "IDX": None}
    assert watcher.check(w) is True
    assert w.engine.m2_sess is not None and watcher.ids == {"M1": 3, "M2": 5}
    assert server.reports[-1] == {"worker_id": "worker-test", "loaded": {"M1": 3, "M2": 5}, "failed": []}
    assert watcher.versions({"M2": 0, "IDX": 0}) == {"M2": 5, "IDX": 0}
    before = w.engine
    server.active["M2"] = {"version_id": 6, "version_no": 3, "artifact_path": "models/m2/tiny", "artifact_sha256": "0" * 64}
    assert watcher.check(w) is False
    assert w.engine is before and watcher.ids["M2"] == 5                # 해시가 다르면 예전 모델 유지
    assert server.reports[-1]["failed"] == [{"model": "M2", "version_id": 6, "error_code": "703"}]
    n = len(server.reports)
    watcher.check(w)                                                    # 실패한 버전은 다시 읽지 않음
    assert len(server.reports) == n
    server.active["M2"] = {"version_id": 7, "version_no": 4, "artifact_path": "models/m2/없음", "artifact_sha256": "0" * 64}
    watcher.check(w)
    assert server.reports[-1]["failed"][0]["error_code"] == "702"


def test_bootstrap_uses_active_folders(data_dir, server):
    c = cfg(data_dir, m2_dir="", index_dir="")
    server.active = {"M2": {"version_id": 9, "version_no": 1, "artifact_path": "models/m2/tiny",
                            "artifact_sha256": sha(data_dir / "models/m2/tiny/meta.json")},
                     "IDX": {"version_id": 4, "version_no": 1, "artifact_path": "index/m2/evidence-test",
                             "artifact_sha256": sha(data_dir / "index/m2/evidence-test/meta.json")}}
    watcher = versions.VersionWatcher(c, client=None)
    watcher.bootstrap()
    assert watcher.cfg.m2_dir.endswith("models/m2/tiny") and watcher.cfg.index_dir.endswith("evidence-test")
    assert watcher.ids == {"M2": 9, "IDX": 4}
