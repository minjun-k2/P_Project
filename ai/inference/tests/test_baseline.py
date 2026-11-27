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
