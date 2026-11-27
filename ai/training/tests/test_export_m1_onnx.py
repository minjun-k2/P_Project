"""M1 ONNX 변환 → 워커 onnx 엔진 시험. 실제 가중치 없이 아주 작은 RoBERTa를 그 자리에서 만들어 확인한다.

필요: torch · transformers · onnx · onnxruntime · tokenizers · scipy · scikit-learn (없으면 건너뜀)
실행: 저장소 루트에서  python -m unittest discover -s ai/training/tests -v
문장은 모두 팀이 지어낸 것이다.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TRAINING = os.path.dirname(HERE)
REPO = os.path.dirname(os.path.dirname(TRAINING))
sys.path.insert(0, TRAINING)
sys.path.insert(0, os.path.join(REPO, "ai", "inference"))

try:
    import numpy as np
    import onnx  # noqa: F401
    import onnxruntime  # noqa: F401
    import pandas as pd
    import torch
    from tokenizers import Tokenizer, models, pre_tokenizers, processors
    from transformers import AutoModel, PreTrainedTokenizerFast, RobertaConfig
    HAVE = True
except ImportError:
    HAVE = False

TEXTS = ["아빠가 갑자기 숨을 안 쉬어요", "엄마가 의식이 없어요", "할머니가 쓰러져서 대답을 안 해요",
         "배가 계속 아파요", "열이 사흘째 나요", "팔이 부었어요",
         "콧물이 조금 나요", "피부가 가려워요", "잠이 잘 안 와요"]
LABELS = ["즉시 119"] * 3 + ["빠른 진료"] * 3 + ["일반"] * 3


def make_src(d: str, max_len: int = 32):
    """train_m1.py 결과 폴더와 같은 모양: model.pt · 토크나이저 · labels.json (+ 기반 모델 config 폴더)"""
    words = sorted({w for t in TEXTS for w in t.split()})
    vocab = {"[CLS]": 0, "[PAD]": 1, "[SEP]": 2, "[UNK]": 3}          # KLUE와 같은 번호 순서
    vocab.update({w: i + 4 for i, w in enumerate(words)})
    tk = Tokenizer(models.WordLevel(vocab, unk_token="[UNK]"))
    tk.pre_tokenizer = pre_tokenizers.Whitespace()
    tk.post_processor = processors.TemplateProcessing(single="[CLS] $A [SEP]", special_tokens=[("[CLS]", 0), ("[SEP]", 2)])
    hf = PreTrainedTokenizerFast(tokenizer_object=tk, cls_token="[CLS]", sep_token="[SEP]", pad_token="[PAD]",
                                 unk_token="[UNK]")
    hf.save_pretrained(d)
    cfg_dir = os.path.join(d, "base_config")
    cfg = RobertaConfig(vocab_size=len(vocab), hidden_size=32, num_hidden_layers=2, num_attention_heads=2,
                        intermediate_size=64, max_position_embeddings=max_len + 4, pad_token_id=1, bos_token_id=0,
                        eos_token_id=2, type_vocab_size=1)
    cfg.save_pretrained(cfg_dir)
    torch.manual_seed(0)
    enc = AutoModel.from_config(cfg, add_pooling_layer=False)
    state = {f"encoder.{k}": v for k, v in enc.state_dict().items()}
    state.update({"head_urg.weight": torch.randn(3, 32) * 0.5, "head_urg.bias": torch.zeros(3),
                  "head_dept.weight": torch.randn(2, 32) * 0.5, "head_dept.bias": torch.zeros(2)})
    torch.save(state, os.path.join(d, "model.pt"))
    json.dump({"urgency": ["즉시 119", "빠른 진료", "일반"], "dept": ["내과", "신경과"], "base_model": cfg_dir,
               "max_len_urg": max_len, "max_len_dept": 16}, open(os.path.join(d, "labels.json"), "w"),
              ensure_ascii=False)
    valid = os.path.join(d, "valid.parquet")
    pd.DataFrame({"text": TEXTS * 4, "label": LABELS * 4}).to_parquet(valid)
    return valid


@unittest.skipUnless(HAVE, "torch·transformers·onnx·onnxruntime·tokenizers 필요")
class ExportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import export_m1_onnx as ex
        cls.ex = ex
        cls.tmp = tempfile.TemporaryDirectory()
        cls.src = os.path.join(cls.tmp.name, "src")
        cls.out = os.path.join(cls.tmp.name, "out")
        os.makedirs(cls.src)
        valid = make_src(cls.src)
        cls.code = ex.main(["--src", cls.src, "--build_key", "test-01", "--out", cls.out, "--valid", valid,
                            "--threads", "1"])
        cls.meta = json.load(open(os.path.join(cls.out, "meta.json"), encoding="utf-8"))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_outputs_and_meta(self):
        self.assertIn(self.code, (0, 3))     # 3 = int8 하락이 1%p를 넘음(작은 임의 모델이라 둘 다 가능)
        self.assertEqual(set(os.listdir(self.out)), {"model.onnx", "tokenizer.json", "meta.json"})
        m = self.meta
        self.assertEqual(m["engine"], "onnx")
        self.assertEqual(m["labels"]["urgency_order"], ["IMMEDIATE_119", "URGENT_CARE", "GENERAL"])
        self.assertGreater(m["temperature"], 0)
        self.assertIn("IMMEDIATE_119", m["thresholds"])
        self.assertLess(m["metrics"]["max_prob_diff_fp32_vs_torch"], 1e-3)   # fp32 ONNX = PyTorch
        self.assertEqual(set(m["files"]), {"model.onnx", "tokenizer.json"})

    def test_worker_tokenizer_matches_hf(self):
        from transformers import AutoTokenizer
        hf = AutoTokenizer.from_pretrained(self.src)
        wt = self.ex.worker_tokenizer(os.path.join(self.out, "tokenizer.json"), 32)
        for t in TEXTS + ["처음 보는 낱말이 섞인 문장"]:
            self.assertEqual(wt.encode(t).ids, hf(t)["input_ids"])

    def test_worker_engine_matches_export(self):
        from worker import display
        from worker.config import Config
        from worker.engines import load
        eng = load("onnx", Config(engine="onnx", m1_dir=self.out, ort_threads=1))
        self.assertEqual(eng.m1_threshold, self.meta["thresholds"]["IMMEDIATE_119"])
        # 변환 스크립트와 같은 방법(int8 + 온도)으로 계산한 확률과 같아야 한다
        sess = self.ex.ort_session(os.path.join(self.out, "model.onnx"))
        wt = self.ex.worker_tokenizer(os.path.join(self.out, "tokenizer.json"), 32)
        l8 = self.ex.ort_logits(sess, wt, TEXTS, pad_id=1, batch=1)   # 워커처럼 한 문장씩
        ref = self.ex.softmax(l8 / self.meta["temperature"])
        for t, r in zip(TEXTS, ref):
            p = eng.m1_probs(t)
            self.assertAlmostEqual(sum(p.values()), 1.0, places=5)
            np.testing.assert_allclose([p["IMMEDIATE_119"], p["URGENT_CARE"], p["GENERAL"]], r, atol=1e-4)
        out = display.triage_result(eng, TEXTS[0])
        self.assertEqual(out["emergency"]["alert"], out["emergency"]["probs"]["IMMEDIATE_119"] >= eng.m1_threshold)
        # 아주 긴 질문도 max_len에서 잘려 돈다
        self.assertEqual(len(eng.m1_probs(" ".join(TEXTS * 20))), 3)

    def test_tampered_703(self):
        from worker.config import Config
        from worker.engines import load
        from worker.engines.base import ModelLoadError
        bad = os.path.join(self.tmp.name, "bad")
        import shutil
        shutil.copytree(self.out, bad)
        with open(os.path.join(bad, "tokenizer.json"), "a", encoding="utf-8") as f:
            f.write(" ")
        with self.assertRaises(ModelLoadError) as c:
            load("onnx", Config(engine="onnx", m1_dir=bad))
        self.assertEqual(c.exception.code, 703)


if __name__ == "__main__":
    unittest.main()
