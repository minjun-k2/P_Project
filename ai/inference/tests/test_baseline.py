"""기준선 엔진 시험. 실제 데이터 없이 아주 작은 M1 모델을 그 자리에서 만들어 확인한다.

scikit-learn·joblib·kiwipiepy가 없으면 건너뛴다. 문장은 모두 팀이 지어낸 것이다.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

try:
    import joblib
    import sklearn
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    HAVE_SK = True
except ImportError:
    HAVE_SK = False

from worker import display, logs  # noqa: E402
from worker.config import Config  # noqa: E402
from worker.sentences import kiwi_available, split_kiwi, utf16_len  # noqa: E402

logs.setup(level="WARNING")

URG = [("숨을 안 쉬어요", "즉시 119"), ("의식이 없어요", "즉시 119"), ("피를 많이 흘려요", "즉시 119"),
       ("배가 계속 아파요", "빠른 진료"), ("열이 사흘째 나요", "빠른 진료"), ("팔이 부었어요", "빠른 진료"),
       ("콧물이 조금 나요", "일반"), ("피부가 가려워요", "일반"), ("잠이 잘 안 와요", "일반")]
DEPT = [("눈이 충혈됐어요", "안과"), ("눈이 침침해요", "안과"), ("무릎이 아파요", "정형외과"),
        ("허리가 아파요", "정형외과"), ("기침이 나요", "내과"), ("소화가 안 돼요", "내과")]


def make_model_dir(d, sk_version=None):
    def fit(rows):
        p = Pipeline([("tfidf", TfidfVectorizer(analyzer="char_wb", ngram_range=(1, 2))),
                      ("lr", LogisticRegression(max_iter=500))])
        return p.fit([r[0] for r in rows], [r[1] for r in rows])
    u, dp = fit(URG), fit(DEPT)
    joblib.dump(u, os.path.join(d, "m1_urgency.joblib"))
    joblib.dump(dp, os.path.join(d, "m1_dept.joblib"))
    h = lambda n: hashlib.sha256(open(os.path.join(d, n), "rb").read()).hexdigest()
    meta = {"model": "M1", "build_key": "test-01", "sklearn_version": sk_version or sklearn.__version__,
            "labels": {"urgency": {"즉시 119": "IMMEDIATE_119", "빠른 진료": "URGENT_CARE", "일반": "GENERAL"},
                       "dept": list(dp.classes_)},
            "files": {"m1_urgency.joblib": h("m1_urgency.joblib"), "m1_dept.joblib": h("m1_dept.joblib")}}
    json.dump(meta, open(os.path.join(d, "meta.json"), "w"), ensure_ascii=False)


@unittest.skipUnless(HAVE_SK, "scikit-learn 없음")
class BaselineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        make_model_dir(self.d)

    def tearDown(self):
        self.tmp.cleanup()

    def engine(self, **kw):
        from worker.engines.baseline import BaselineEngine
        return BaselineEngine(Config(engine="baseline", m1_dir=self.d, **kw))

    def test_triage_format(self):
        out = display.triage_result(self.engine(), "숨을 안 쉬어요")
        t = out["emergency"]
        self.assertIn(t["level"], ("IMMEDIATE_119", "URGENT_CARE", "GENERAL"))
        self.assertEqual(set(t["probs"]), {"IMMEDIATE_119", "URGENT_CARE", "GENERAL"})
        self.assertAlmostEqual(sum(t["probs"].values()), 1.0, places=2)
        self.assertEqual(t["threshold"], 0.5)              # meta.json에 기준값이 없으면 0.5
        self.assertEqual(t["alert"], t["probs"]["IMMEDIATE_119"] >= 0.5)
        self.assertNotIn("department", t)
        self.assertEqual(out["model_versions"], {"M1": 0})

    def test_threshold_from_meta(self):
        meta_p = os.path.join(self.d, "meta.json")
        meta = json.load(open(meta_p))
        meta["thresholds"] = {"IMMEDIATE_119": 0.01}
        json.dump(meta, open(meta_p, "w"), ensure_ascii=False)
        t = display.triage_result(self.engine(), "콧물이 조금 나요")["emergency"]
        self.assertEqual(t["threshold"], 0.01)
        self.assertTrue(t["alert"])

    def test_alert_threshold_separate_from_eval(self):
        # 화면 119 안내 기준값(WORKER_M1_ALERT_THRESHOLD)이 있으면 그걸로 alert, meta 평가 기준값은 따로 남긴다
        meta_p = os.path.join(self.d, "meta.json")
        meta = json.load(open(meta_p))
        meta["thresholds"] = {"IMMEDIATE_119": 0.01}
        json.dump(meta, open(meta_p, "w"), ensure_ascii=False)
        eng = self.engine(m1_alert_threshold=0.99)
        t = display.triage_result(eng, "콧물이 조금 나요")["emergency"]
        self.assertEqual(t["threshold"], 0.99)
        self.assertFalse(t["alert"])
        self.assertEqual(eng.m1_eval_threshold, 0.01)

    def test_version_ids_from_config(self):
        eng = self.engine(m1_version_id=3, m2_version_id=4, idx_version_id=5)
        self.assertEqual(eng.model_versions(), {"triage": {"M1": 3}, "answer": {"M2": 4, "IDX": 5}})
        self.assertEqual(display.triage_result(eng, "머리가 아파요")["model_versions"], {"M1": 3})

    def test_config_reads_new_env(self):
        keys = {"WORKER_M1_ALERT_THRESHOLD": "0.40", "WORKER_M1_VERSION_ID": "7",
                "WORKER_M2_VERSION_ID": "8", "WORKER_IDX_VERSION_ID": "9"}
        old = {k: os.environ.get(k) for k in keys}
        os.environ.update(keys)
        try:
            c = Config.from_env(env_file=os.path.join(self.d, "없는.env"))
        finally:
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        self.assertEqual((c.m1_alert_threshold, c.m1_version_id, c.m2_version_id, c.idx_version_id), (0.40, 7, 8, 9))

    def test_tampered_file_703(self):
        from worker.engines.baseline import ModelLoadError
        with open(os.path.join(self.d, "m1_dept.joblib"), "ab") as f:
            f.write(b"x")
        with self.assertRaises(ModelLoadError) as c:
            self.engine()
        self.assertEqual(c.exception.code, 703)

    def test_sklearn_version_mismatch_704(self):
        from worker.engines.baseline import ModelLoadError
        make_model_dir(self.d, sk_version="0.0.1")
        with self.assertRaises(ModelLoadError) as c:
            self.engine()
        self.assertEqual(c.exception.code, 704)

    def test_missing_dir_704(self):
        from worker.engines.baseline import BaselineEngine, ModelLoadError
        with self.assertRaises(ModelLoadError):
            BaselineEngine(Config(engine="baseline", m1_dir=""))

    def test_m2_keywords(self):
        kw = os.path.join(self.d, "kw.json")
        json.dump({"version_id": 0, "rules": [
            {"id": "T-01", "risk_type": "CARE_AVOIDANCE", "patterns": ["병원에\\s*(갈|가실)\\s*필요(는|가)?\\s*없"]}]},
            open(kw, "w"), ensure_ascii=False)
        out = display.answer_result(self.engine(m2_keywords=kw), "가슴이 답답해요", "물을 드세요. 병원에 갈 필요는 없어요.",
                                    None)
        self.assertEqual([s["risk"]["top"] for s in out["sentences"]], ["SAFE", "CARE_AVOIDANCE"])
        self.assertEqual([s["risk"]["flagged"] for s in out["sentences"]], [False, True])
        self.assertFalse(out["care_advice"])            # '병원에 갈 필요는 없어요'는 권유가 아님

    def test_no_keywords_all_safe(self):
        out = display.answer_result(self.engine(), "가슴이 답답해요", "물을 드세요. 병원에 갈 필요는 없어요.", None)
        self.assertTrue(all(s["risk"]["top"] == "SAFE" and s["evidence"]["verdict"] is None for s in out["sentences"]))


EVIDENCE = [  # 지어낸 근거 문단 (AI Hub 원문 아님)
    ("E-0000001", "의료진답변", "아스피린 같은 항혈소판제는 발치 전에 임의로 끊지 말고 처방한 의사와 상의해야 합니다.", "a:1"),
    ("E-0000002", "의료진답변", "갑자기 한쪽 팔다리에 힘이 빠지거나 말이 어눌해지면 뇌졸중을 의심하고 바로 119에 연락합니다.", "a:2"),
    ("E-0000003", "의학지식", "와파린을 복용하는 환자는 다른 약을 함께 먹기 전에 상호작용을 확인해야 한다.", "k:1"),
    ("E-0000004", "의학지식", "가슴 통증이 20분 이상 계속되고 식은땀이 나면 급성 심근경색을 의심한다.", "k:2"),
    ("E-0000005", "법정응급증상", "급성 의식장애, 급성 신경학적 이상, 심장질환으로 인한 급성 흉통", "law"),
]


def make_index_dir(d, no_evidence_score=0.5):
    """작은 근거 색인을 임경섭 검색 코드(EvidenceSearcher)로 만들어 저장한다"""
    import pandas as pd
    from worker.evidence import M3_DIR
    sys.path.insert(0, str(M3_DIR))
    from baselines import make_tokenizer
    from search_evidence import EvidenceSearcher
    ev = pd.DataFrame([{"evidence_id": i, "doc_id": f"D-{n:07d}", "source_type": s, "source": "시험", "text": t,
                        "disease": None, "group": g} for n, (i, s, t, g) in enumerate(EVIDENCE)])
    EvidenceSearcher.build(ev, make_tokenizer("kiwi", 0), no_evidence_score=no_evidence_score).save(d)


def have_bm25():
    try:
        import pandas  # noqa: F401
        import scipy  # noqa: F401
        return kiwi_available()
    except ImportError:
        return False


@unittest.skipUnless(HAVE_SK and have_bm25(), "scikit-learn·pandas·scipy·kiwipiepy 필요")
class EvidenceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m1 = os.path.join(self.tmp.name, "m1")
        self.idx = os.path.join(self.tmp.name, "idx")
        os.makedirs(self.m1)
        make_model_dir(self.m1)
        make_index_dir(self.idx)

    def tearDown(self):
        self.tmp.cleanup()

    def engine(self, **kw):
        from worker.engines.baseline import BaselineEngine
        kw.setdefault("index_dir", self.idx)
        return BaselineEngine(Config(engine="baseline", m1_dir=self.m1, **kw))

    def test_evidence_items_and_not_found(self):
        ans = "아스피린은 이 뽑기 전에 그냥 며칠 끊으세요. 오늘 날씨가 맑네요."
        out = display.answer_result(self.engine(), "아스피린 먹는데 이 뽑기 전에 끊어도 되죠?", ans, None)
        self.assertEqual(out["scope"], "IN")
        first, second = (s["evidence"] for s in out["sentences"])
        self.assertEqual(first["items"][0]["evidence_id"], "E-0000001")
        self.assertIsNone(first["verdict"])                 # 근거는 있고 판정은 v0.8 모델이
        self.assertLessEqual(len(first["items"]), 3)
        self.assertEqual(second, {"verdict": "NOT_FOUND", "probs": None, "items": []})

    def test_high_no_evidence_score_drops_weak_hits(self):
        make_index_dir(self.idx, no_evidence_score=1e6)      # 기준이 아주 높으면 모두 근거 없음
        out = display.answer_result(self.engine(), "가슴이 아파요", "가슴 통증이 계속되면 119에 연락하세요.", None)
        self.assertEqual(out["sentences"][0]["evidence"]["verdict"], "NOT_FOUND")

    def test_out_of_scope_skips_search(self):
        out = display.answer_result(self.engine(), "무좀약 얼마나 발라요?", "하루 두 번 바르세요.", None)
        self.assertIsNone(out["sentences"][0]["evidence"])

    def test_tampered_index_703(self):
        from worker.engines.baseline import ModelLoadError
        with open(os.path.join(self.idx, "vocab.json"), "a", encoding="utf-8") as f:
            f.write(" ")
        with self.assertRaises(ModelLoadError) as c:
            self.engine()
        self.assertEqual(c.exception.code, 703)

    def test_missing_index_702(self):
        from worker.engines.baseline import ModelLoadError
        with self.assertRaises(ModelLoadError) as c:
            self.engine(index_dir=os.path.join(self.tmp.name, "없음"))
        self.assertEqual(c.exception.code, 702)


@unittest.skipUnless(kiwi_available(), "kiwipiepy 없음")
class KiwiSplitTest(unittest.TestCase):
    def test_lines_emoji_offsets(self):
        a = "해열제를 드세요 😀. 물을 충분히 마시세요!\n1. 사흘 넘게 열이 나면 병원에 가세요\n2. 2.5mg씩 하루 3번 드세요."
        sp = split_kiwi(a)
        self.assertEqual([s.text for s in sp],
                         ["해열제를 드세요 😀.", "물을 충분히 마시세요!", "1. 사흘 넘게 열이 나면 병원에 가세요",
                          "2. 2.5mg씩 하루 3번 드세요."])
        u = a.encode("utf-16-le")
        for s in sp:
            self.assertEqual(u[s.start * 2: s.end * 2].decode("utf-16-le"), s.text)
        self.assertEqual(sp[-1].end, utf16_len(a))


if __name__ == "__main__":
    unittest.main()
