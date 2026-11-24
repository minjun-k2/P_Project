"""답변 문장 단위 중복(상투 문장)을 센다. build_answer_sentences.py 다음에 돌린다.

답변 단위로는 중복이 거의 없지만(221만 건 중 44건), "증상이 계속되면 병원을 방문하세요" 같은 문장은
여러 질환의 답변에 그대로 반복된다. 이런 문장은
  - 위험 변형 원문으로 고르면 같은 변형이 여러 번 생기고,
  - 질환 단위로 학습·시험을 나눠도 양쪽에 똑같이 들어가 점수를 부풀린다.
그래서 문장마다 몇 번, 몇 개 질환에 나오는지 표로 남긴다.

실행: python ai/collector/count_sentence_dups.py   (build_answer_sentences.py 다음, 약 2분)
입력: data/processed/answers/answers.parquet, answer_sentences.parquet
출력: data/processed/answers/sentence_freq.parquet (문장 해시·횟수·질환 수, 원문 없음)
      data/stats/stats_answer_sentences.json 에 "sentence_dups" 항목 추가 (숫자만)
"""
import json
import os

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.environ.get("P_DATA_DIR", os.path.join(REPO, "data"))
D = os.path.join(DATA_DIR, "processed", "answers")
STATS = os.path.join(DATA_DIR, "stats", "stats_answer_sentences.json")


def main():
    ans = pd.read_parquet(os.path.join(D, "answers.parquet"), columns=["answer_id", "disease"])
    dis = dict(zip(ans.answer_id, ans.disease))
    parts = []
    pf = pq.ParquetFile(os.path.join(D, "answer_sentences.parquet"))
    for i in range(pf.num_row_groups):
        t = pf.read_row_group(i, columns=["answer_id", "text", "keep"]).to_pandas()
        t = t[t.keep]
        parts.append(pd.DataFrame({"h": pd.util.hash_pandas_object(t.text, index=False).to_numpy(),
                                   "disease": t.answer_id.map(dis).to_numpy()}))
    s = pd.concat(parts, ignore_index=True)
    freq = s.groupby("h").agg(count=("disease", "size"), n_diseases=("disease", "nunique")).reset_index()
    freq = freq.rename(columns={"h": "text_hash"})
    freq.to_parquet(os.path.join(D, "sentence_freq.parquet"), index=False)

    n = len(s)
    c = s.h.map(dict(zip(freq.text_hash, freq["count"])))
    nd = s.h.map(dict(zip(freq.text_hash, freq.n_diseases)))
    top = freq.sort_values("count", ascending=False)
    out = {
        "sentences": int(n),
        "unique_sentences": int(len(freq)),
        "share_sentences_repeated": round(float((c > 1).mean()), 4),
        "share_in_2plus_diseases": round(float((nd > 1).mean()), 4),
        "share_in_10plus_diseases": round(float((nd >= 10).mean()), 4),
        "top100_share": round(float(top["count"].head(100).sum() / n), 4),
        "top1000_share": round(float(top["count"].head(1000).sum() / n), 4),
        "max_count": int(top["count"].iloc[0]),
    }
    with open(STATS, encoding="utf-8") as f:
        st = json.load(f)
    st["sentence_dups"] = out
    with open(STATS, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
