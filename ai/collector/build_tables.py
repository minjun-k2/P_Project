"""AI Hub 원본 압축 파일(data/aihub/)을 분석·학습용 표(parquet)로 바꾼다.

압축을 풀지 않고 zip 안의 JSON을 바로 읽어 data/interim/ 에 저장한다.
AI Hub 압축 파일은 각자 본인 계정으로 받아 data/aihub/ 에 둔다(다른 곳이면 환경 변수 AIHUB_DIR로 지정).
- healthqa_questions.parquet / healthqa_answers.parquet : 초거대 AI 헬스케어 질의응답 (라벨 TL·VL만 사용. 원천 TS·VS는 같은 파일)
- medknow_qa.parquet / medknow_docs.parquet           : 필수의료·전문 의학지식 (라벨 질의응답, 원천 문서)
- call119.parquet                                     : 119 지능형 신고접수 (라벨링 데이터만. 주소는 저장하지 않음)

실행: python ai/collector/build_tables.py [healthqa|medknow|call119 ...]
"""
import glob
import json
import os
import sys
import zipfile

import pyarrow as pa
import pyarrow.parquet as pq

# 경로: 저장소 루트의 data/ 아래에 둔다(.gitignore로 커밋 제외). 다른 곳에 두려면 환경 변수 P_DATA_DIR로 바꾼다
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.environ.get("P_DATA_DIR", os.path.join(REPO, "data"))
AIHUB = os.environ.get("AIHUB_DIR", os.path.join(DATA_DIR, "aihub"))
OUT = os.path.join(DATA_DIR, "interim")


class TableWriter:
    """행을 모아 일정 개수마다 parquet에 이어 쓴다(메모리 절약).
    임시 파일에 쓰고 끝났을 때만 이름을 바꿔, 중간에 멈춰도 깨진 파일이 남지 않게 한다."""

    def __init__(self, name, schema, batch=100_000):
        # schema: {열 이름: pyarrow 타입}. 첫 묶음이 전부 None이어도 타입이 흔들리지 않게 미리 정한다
        self.path = os.path.join(OUT, name)
        self.tmp = self.path + ".tmp"
        self.schema = pa.schema(list(schema.items()))
        self.batch, self.rows, self.writer, self.count = batch, [], None, 0

    def add(self, row):
        self.rows.append(row)
        if len(self.rows) >= self.batch:
            self.flush()

    def flush(self):
        if not self.rows:
            return
        t = pa.Table.from_pylist(self.rows, schema=self.schema)
        if self.writer is None:
            self.writer = pq.ParquetWriter(self.tmp, self.schema)
        self.writer.write_table(t)
        self.count += len(self.rows)
        self.rows = []

    def close(self):
        self.flush()
        if self.writer is not None:
            self.writer.close()
            os.replace(self.tmp, self.path)
        return self.count


def load_json(zf, name):
    # 일부 파일은 BOM(utf-8-sig)이 붙어 있다
    return json.loads(zf.read(name).decode("utf-8-sig"))


def json_members(zf):
    return [i.filename for i in zf.infolist() if not i.is_dir() and i.filename.endswith(".json")]


def build_healthqa():
    base = glob.glob(os.path.join(AIHUB, "120.*", "3.개방데이터", "1.데이터"))[0]
    qw = TableWriter("healthqa_questions.parquet", {
        **{k: pa.string() for k in ["split", "file", "category", "disease", "disease_eng", "intention", "question"]},
        "n_words": pa.int64(), "n_entities": pa.int64(),
        **{k: pa.string() for k in ["gender", "age", "occupation"]}, "history": pa.bool_(), "region": pa.string()})
    aw = TableWriter("healthqa_answers.parquet", {
        **{k: pa.string() for k in ["split", "file", "category", "disease", "intention", "departments",
                                     "intro", "body", "conclusion"]}, "n_words": pa.int64()})
    for split, rel in [("train", "Training/02.라벨링데이터/TL.zip"), ("valid", "Validation/02.라벨링데이터/VL.zip")]:
        with zipfile.ZipFile(os.path.join(base, rel)) as zf:
            for n, name in enumerate(json_members(zf)):
                d = load_json(zf, name)
                # 경로: 1.질문|2.답변 / 질환분류 / 질환명 / 의도 / 파일
                if name.startswith("1."):
                    p = d.get("participantsInfo") or {}
                    qw.add({
                        "split": split, "file": d["fileName"],
                        "category": d["disease_category"], "disease": d["disease_name"]["kor"],
                        "disease_eng": d["disease_name"].get("eng"), "intention": d["intention"],
                        "question": d["question"], "n_words": d.get("num_of_words"),
                        "n_entities": len(d.get("entities") or []),
                        "gender": p.get("gender"), "age": p.get("age"), "occupation": p.get("occupation"),
                        "history": p.get("history"), "region": p.get("rPlace"),
                    })
                else:
                    a = d.get("answer") or {}
                    aw.add({
                        "split": split, "file": d["fileName"],
                        "category": d["disease_category"], "disease": d["disease_name"]["kor"],
                        "intention": d["intention"], "departments": "|".join(d.get("department") or []),
                        "intro": a.get("intro", ""), "body": a.get("body", ""), "conclusion": a.get("conclusion", ""),
                        "n_words": d.get("num_of_words"),
                    })
                if n % 500000 == 0:
                    print(f"  healthqa {split}: {n:,}", flush=True)
    print(f"healthqa: 질문 {qw.close():,} / 답변 {aw.close():,}")


def build_medknow():
    qa_w = TableWriter("medknow_qa.parquet", {
        **{k: pa.string() for k in ["dataset", "split", "dept_file"]},
        **{k: pa.int64() for k in ["qa_id", "domain", "q_type"]}, "question": pa.string(), "answer": pa.string()})
    doc_w = TableWriter("medknow_docs.parquet", {
        **{k: pa.string() for k in ["dataset", "split", "lang", "source_type", "c_id"]},
        "domain": pa.int64(), "source": pa.int64(),
        **{k: pa.string() for k in ["source_spec", "year", "content"]}}, batch=50_000)
    for ds_dir, ds in [("09.*", "필수의료"), ("08.*", "전문")]:
        base = glob.glob(os.path.join(AIHUB, ds_dir, "3.개방데이터", "1.데이터"))[0]
        for path in sorted(glob.glob(os.path.join(base, "*", "*", "*.zip"))):
            split = "train" if "/Training/" in path else "valid"
            zname = os.path.splitext(os.path.basename(path))[0]  # 예: TL_내과, TS_국문_학회 가이드라인
            with zipfile.ZipFile(path) as zf:
                for name in json_members(zf):
                    d = load_json(zf, name)
                    if "/02.라벨링데이터/" in path:
                        qa_w.add({
                            "dataset": ds, "split": split, "dept_file": zname.split("_", 1)[1],
                            "qa_id": d.get("qa_id"), "domain": d.get("domain"), "q_type": d.get("q_type"),
                            "question": d.get("question", ""), "answer": d.get("answer", ""),
                        })
                    else:
                        _, lang, src_type = zname.split("_", 2)
                        doc_w.add({
                            "dataset": ds, "split": split, "lang": lang, "source_type": src_type,
                            "c_id": d.get("c_id"), "domain": d.get("domain"), "source": d.get("source"),
                            "source_spec": d.get("source_spec"), "year": d.get("creation_year"),
                            "content": d.get("content", ""),
                        })
    print(f"medknow: 질의응답 {qa_w.close():,} / 원천 문서 {doc_w.close():,}")


def build_call119():
    base = glob.glob(os.path.join(AIHUB, "088.*", "3.개방데이터", "1.데이터"))[0]
    w = TableWriter("call119.parquet", {
        **{k: pa.string() for k in ["split", "region", "file_large", "record_id", "disaster_large",
                                     "disaster_medium", "urgency", "sentiment", "triage", "symptoms", "gender", "media"]},
        "duration_s": pa.float64(), "n_utter": pa.int64(), "n_caller_utter": pa.int64(),
        "caller_text": pa.string(), "taker_text": pa.string()})
    for path in sorted(glob.glob(os.path.join(base, "*", "2.라벨링데이터", "*.zip"))):
        split = "train" if "/Training/" in path else "valid"
        _, region, large = os.path.splitext(os.path.basename(path))[0].split("_")
        with zipfile.ZipFile(path) as zf:
            for name in json_members(zf):
                d = load_json(zf, name)
                utts = sorted(d.get("utterances") or [], key=lambda u: u.get("startAt", 0))
                # speaker 1 = 신고자, 0 = 수보자. 주소(address)는 개인정보라 저장하지 않는다
                caller = [u["text"] for u in utts if u.get("speaker") == 1]
                taker = [u["text"] for u in utts if u.get("speaker") == 0]
                w.add({
                    "split": split, "region": region, "file_large": large, "record_id": d.get("recordId"),
                    "disaster_large": d.get("disasterLarge"), "disaster_medium": d.get("disasterMedium"),
                    "urgency": d.get("urgencyLevel"), "sentiment": d.get("sentiment"),
                    "triage": d.get("triage"), "symptoms": "|".join(d.get("symptom") or []),
                    "gender": d.get("gender"), "media": d.get("mediaType"),
                    "duration_s": round((d.get("endAt", 0) - d.get("startAt", 0)) / 1000, 1),
                    "n_utter": len(utts), "n_caller_utter": len(caller),
                    "caller_text": "\n".join(caller), "taker_text": "\n".join(taker),
                })
    print(f"call119: 신고 {w.close():,}")


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    targets = sys.argv[1:] or ["call119", "medknow", "healthqa"]
    for t in targets:
        {"healthqa": build_healthqa, "medknow": build_medknow, "call119": build_call119}[t]()
