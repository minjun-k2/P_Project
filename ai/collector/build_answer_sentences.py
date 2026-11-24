"""헬스케어 의료진 답변을 정제하고(중복 제거) 문장으로 나눈다.

M2는 답변을 문장마다 검사하고, 위험 변형·근거 대조 쌍도 문장 단위로 만든다. 그 재료가 되는 정상 답변 문장 표를 만든다.

처리 순서 (설계서 3.2 〈표 3.2-5〉 F-01·F-03, 3.3절 데이터세트 생성 순서 1~2)
  1. 답변 = 머리말(intro) + 본문(body) + 맺음말(conclusion). 부분마다 NFC로 맞추고 공백을 하나로 줄인 뒤 공백 한 칸으로 잇는다.
     원문에 붙어 있는 목록 번호("…하세요.2.")는 띄우고, 문장 사이에 홀로 남은 글머리표(*, -, •)는 지운다.
  2. 답변 번호를 새로 붙인다. AI Hub fileName은 서로 다른 답변 28만 쌍이 같은 번호를 써서 키로 쓸 수 없다.
  3. 중복 제거(F-01): 완전히 같은 답변 → 5글자 묶음(shingle) MinHash로 자카드 유사도 0.9 이상인 답변을 한 무리로 묶고
     무리마다 처음 나온 1건만 남긴다. 후보는 LSH(64개 해시, 8묶음 × 8줄)로 찾고, 후보는 실제 자카드 값으로 다시 확인한다.
  4. 문장 나누기: 부분(머리말·본문·맺음말)마다 Kiwi로 나눈다. 그래서 한 문장이 두 부분에 걸치지 않는다.
     위치(start·end)는 이은 답변 안의 UTF-16 단위다(내부 API 협의 초안 제안 3과 같은 기준, end는 포함 안 함).
  5. 5자 미만 문장(번호·기호만)은 keep=False(F-03). 남은 문장이 20개를 넘는 답변은 over_20=True(학습에서 제외).

설계서에는 'Kiwi·KSS'로 적었지만 KSS는 파이썬 3.9 환경에서 설치가 무겁고, Kiwi 결과가 이 답변(문어체·평서문)에서 충분해
Kiwi만 쓴다. 문장 나누기 품질은 표본 점검 결과를 설명 문서에 남긴다.

실행: python ai/collector/build_answer_sentences.py   (먼저 build_tables.py healthqa, 약 20분)
입력: data/interim/healthqa_answers.parquet
출력: data/processed/answers/answers.parquet, answer_sentences.parquet (원문 포함, 커밋 금지)
      data/stats/stats_answer_sentences.json (숫자만)
"""
import json
import os
import re
import sys
import time
import unicodedata

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from kiwipiepy import Kiwi

# 경로: 저장소 루트의 data/ 아래에 둔다(.gitignore로 커밋 제외). 다른 곳에 두려면 환경 변수 P_DATA_DIR로 바꾼다
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.environ.get("P_DATA_DIR", os.path.join(REPO, "data"))
SRC = os.path.join(DATA_DIR, "interim", "healthqa_answers.parquet")
OUT = os.path.join(DATA_DIR, "processed", "answers")
STATS = os.path.join(DATA_DIR, "stats", "stats_answer_sentences.json")

SHINGLE = 5            # 글자 묶음 길이 (F-01)
THRESHOLD = 0.9        # 자카드 유사도 (F-01)
N_PERM = 64            # MinHash 해시 개수
BANDS, ROWS = 8, 8     # LSH: 유사도 0.9인 쌍이 후보로 잡힐 확률 약 99%
MIN_SENT_CHARS = 5     # F-03
MAX_SENTS = 20         # F-03
CHUNK = 50_000
SEED = 42
LIMIT = int(os.environ.get("LIMIT", 0))   # 시험용: 앞 N건만 처리하고 결과는 answers_test/에 쓴다
if LIMIT:
    OUT += "_test"
    STATS = os.path.join(OUT, "stats.json")
PARTS = ("intro", "body", "conclusion")
WS = re.compile(r"\s+")
# 원문에 줄바꿈 없이 붙은 목록 번호("…하세요.2. 다음") → 번호 앞을 띄워 다음 문장에 붙게 한다
GLUED_NUM = re.compile(r"(?<=[가-힣)\]])([.!?:])(\d{1,2}[.)])(?=\s|[가-힣A-Za-z])")
TAIL_NUM = re.compile(r"(?<=[가-힣)\]][.!?])\s*\d{1,2}\.$")   # 부분 끝에 남은 다음 번호("…있습니다.5.")
# 문장 사이에 홀로 남은 글머리표(" * ", " - ", " • ")는 지운다
BULLET = re.compile(r"(?<=[.!?:])\s+[*\-•·]+(?=\s)")
MASK64 = np.uint64(0xFFFFFFFFFFFFFFFF)


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def norm(s):
    if not isinstance(s, str):
        return ""
    s = WS.sub(" ", unicodedata.normalize("NFC", s))
    s = GLUED_NUM.sub(r"\1 \2", s)
    s = BULLET.sub("", s)
    s = TAIL_NUM.sub("", s.strip())
    return WS.sub(" ", s).strip()


# ---------------------------------------------------------------- MinHash

def _mix(h):
    """splitmix64 마무리 단계: 곱셈 해시의 아래쪽 비트 쏠림을 없앤다 (uint64 넘침은 의도한 것)"""
    h = h ^ (h >> np.uint64(30))
    h = h * np.uint64(0xBF58476D1CE4E5B9)
    h = h ^ (h >> np.uint64(27))
    h = h * np.uint64(0x94D049BB133111EB)
    return h ^ (h >> np.uint64(31))


def minhash_chunk(texts, a, b):
    """texts의 5글자 묶음 MinHash 서명 (len(texts) × N_PERM, uint32). 계산은 numpy로 한 번에 한다"""
    cps = [np.frombuffer(t.encode("utf-32-le"), dtype=np.uint32).astype(np.uint64) for t in texts]
    lens = np.array([len(c) for c in cps])
    n_sh = np.maximum(lens - SHINGLE + 1, 1)          # 답변은 최소 94자라 0이 될 일은 없지만 안전하게
    allc = np.concatenate(cps)
    # 답변마다 [시작, 시작+n_sh) 위치에서 5글자 다항 해시. 답변 경계를 넘는 묶음은 쓰지 않는다
    starts = np.concatenate([[0], np.cumsum(lens)[:-1]])
    pos = np.concatenate([np.arange(s, s + n) for s, n in zip(starts, n_sh)])
    h = np.zeros(len(pos), dtype=np.uint64)
    with np.errstate(over="ignore"):
        for k in range(SHINGLE):
            idx = np.minimum(pos + k, len(allc) - 1)
            h = h * np.uint64(1_000_003) + allc[idx]
        h = _mix(h)
        seg = np.concatenate([[0], np.cumsum(n_sh)[:-1]])
        sig = np.empty((len(texts), N_PERM), dtype=np.uint32)   # 위쪽 32비트만 남겨 메모리를 반으로
        for p in range(N_PERM):
            sig[:, p] = (np.minimum.reduceat(_mix(h * a[p] + b[p]), seg) >> np.uint64(32)).astype(np.uint32)
    return sig


def shingles(t):
    return {t[i:i + SHINGLE] for i in range(max(len(t) - SHINGLE + 1, 1))}


def jaccard(x, y):
    return len(x & y) / len(x | y)


class DSU:
    def __init__(self, n):
        self.p = np.arange(n)

    def find(self, x):
        r = x
        while self.p[r] != r:
            r = self.p[r]
        while self.p[x] != r:
            self.p[x], x = r, self.p[x]
        return r

    def union(self, x, y):
        rx, ry = self.find(x), self.find(y)
        if rx != ry:   # 번호가 작은 쪽(먼저 나온 답변)이 대표
            self.p[max(rx, ry)] = min(rx, ry)


def near_duplicates(texts, alive):
    """alive(완전 중복이 아닌 답변) 안에서 자카드 0.9 이상 무리를 찾아 대표 번호 배열과 확인한 후보 수를 돌려준다"""
    rng = np.random.default_rng(SEED)
    a = rng.integers(1, 2**63, N_PERM, dtype=np.uint64) | np.uint64(1)
    b = rng.integers(0, 2**63, N_PERM, dtype=np.uint64)
    ids = np.flatnonzero(alive)
    sig = np.empty((len(ids), N_PERM), dtype=np.uint32)
    for s in range(0, len(ids), CHUNK):
        sig[s:s + CHUNK] = minhash_chunk([texts[i] for i in ids[s:s + CHUNK]], a, b)
        if (s // CHUNK) % 10 == 0:
            log(f"  MinHash {s + CHUNK:,}/{len(ids):,}")
    dsu = DSU(len(texts))
    checked = merged = 0
    cache = {}

    def sh(i):
        if i not in cache:
            if len(cache) > 200_000:
                cache.clear()
            cache[i] = shingles(texts[i])
        return cache[i]

    for band in range(BANDS):
        key = np.ascontiguousarray(sig[:, band * ROWS:(band + 1) * ROWS]).view(np.dtype((np.void, ROWS * 4))).ravel()
        order = np.argsort(key, kind="stable")
        ks = key[order]
        brk = np.flatnonzero(ks[1:] != ks[:-1]) + 1
        for grp in np.split(order, brk):
            if len(grp) < 2:
                continue
            reps = []   # 같은 칸 안에서는 대표 몇 개와만 비교한다 (칸이 커도 비교 횟수가 늘지 않게)
            for j in grp:
                i = ids[j]
                hit = False
                for r in reps[:20]:
                    checked += 1
                    if dsu.find(i) == dsu.find(r):
                        hit = True
                        break
                    if jaccard(sh(i), sh(r)) >= THRESHOLD:
                        dsu.union(i, r)
                        merged += 1
                        hit = True
                        break
                if not hit:
                    reps.append(i)
        log(f"  LSH 묶음 {band + 1}/{BANDS}: 비교 {checked:,}, 합침 {merged:,}")
    root = np.array([dsu.find(i) for i in range(len(texts))])
    return root, checked


# ---------------------------------------------------------------- 문장 나누기

def utf16_offsets(text):
    """파이썬 글자 위치 → UTF-16 위치 변환표 (BMP 밖 글자가 없으면 None = 그대로)"""
    if not any(ord(ch) > 0xFFFF for ch in text):
        return None
    out, u = [0], 0
    for ch in text:
        u += 2 if ord(ch) > 0xFFFF else 1
        out.append(u)
    return out


def main():
    os.makedirs(OUT, exist_ok=True)
    os.makedirs(os.path.dirname(STATS), exist_ok=True)
    log("읽기")
    df = pd.read_parquet(SRC)
    if LIMIT:
        df = df.head(LIMIT).copy()
    n0 = len(df)
    for p in PARTS:
        df[p] = [norm(x) for x in df[p]]
    df["text"] = [" ".join(x for x in t if x) for t in zip(*(df[p] for p in PARTS))]
    df.insert(0, "answer_id", [f"HA{i:07d}" for i in range(n0)])
    # select_m2_sources.py(김민준)와 같은 키: 분할:파일 번호:같은 파일 번호 안의 순번 (원본 순서 기준)
    df.insert(1, "answer_key", df["split"] + ":" + df["file"] + ":" + df.groupby(["split", "file"]).cumcount().astype(str))

    log("완전 중복")
    exact_dup = df["text"].duplicated(keep="first").to_numpy()
    first_of = df.groupby("text", sort=False)["answer_id"].transform("first")

    log("비슷한 답변 (MinHash)")
    texts = df["text"].tolist()
    root, checked = near_duplicates(texts, ~exact_dup)
    near_dup = (root != np.arange(n0)) & ~exact_dup
    df["dup_of"] = None
    df.loc[exact_dup, "dup_of"] = first_of[exact_dup]
    df.loc[near_dup, "dup_of"] = df["answer_id"].to_numpy()[root[near_dup]]
    df["dup_type"] = np.where(exact_dup, "exact", np.where(near_dup, "near", None))
    keep = df["dup_of"].isna().to_numpy()
    log(f"  완전 중복 {exact_dup.sum():,}, 비슷한 답변 {near_dup.sum():,}, 남음 {keep.sum():,}")

    log("문장 나누기 (Kiwi)")
    kiwi = Kiwi(num_workers=-1)
    sent_path = os.path.join(OUT, "answer_sentences.parquet")
    schema = pa.schema([("answer_id", pa.string()), ("answer_key", pa.string()), ("sent_idx", pa.int16()), ("part", pa.string()),
                        ("text", pa.string()), ("start", pa.int32()), ("end", pa.int32()),
                        ("n_chars", pa.int16()), ("keep", pa.bool_())])
    writer = pq.ParquetWriter(sent_path, schema, compression="zstd")
    kept_ids = df.index[keep].to_numpy()
    n_sents = np.zeros(n0, dtype=np.int32)
    n_kept = np.zeros(n0, dtype=np.int32)
    astral = 0
    sent_len = []
    for s in range(0, len(kept_ids), CHUNK * 4):
        rows = kept_ids[s:s + CHUNK * 4]
        sub = df.loc[rows, ["answer_id", "answer_key", "text", *PARTS]]
        # 부분 글을 한 줄로 펴서 Kiwi에 한 번에 넣는다 (여러 코어 사용)
        flat = [(r, p, t) for r, *parts in zip(sub.index, *(sub[p] for p in PARTS))
                for p, t in zip(PARTS, parts) if t]
        res = kiwi.split_into_sents([t for _, _, t in flat])
        cols = {k: [] for k in schema.names}
        offset = {}          # 답변별로 다음 부분이 시작하는 위치
        idx = {}
        for (r, p, t), sents in zip(flat, res):
            base = offset.get(r, 0)
            full = df.at[r, "text"]
            if base == 0:
                conv = utf16_offsets(full)
                astral += conv is not None
            for snt in sents:
                st, en = base + snt.start, base + snt.end
                stext = full[st:en]
                ok = len(stext) >= MIN_SENT_CHARS
                i = idx.get(r, 0)
                cols["answer_id"].append(df.at[r, "answer_id"])
                cols["answer_key"].append(df.at[r, "answer_key"])
                cols["sent_idx"].append(i)
                cols["part"].append(p)
                cols["text"].append(stext)
                cols["start"].append(st if conv is None else conv[st])
                cols["end"].append(en if conv is None else conv[en])
                cols["n_chars"].append(min(len(stext), 32767))
                cols["keep"].append(ok)
                idx[r] = i + 1
                n_sents[r] += 1
                n_kept[r] += ok
                if ok:
                    sent_len.append(len(stext))
            offset[r] = base + len(t) + 1      # 부분 사이 공백 한 칸
        writer.write_table(pa.table(cols, schema=schema))
        log(f"  {min(s + CHUNK * 4, len(kept_ids)):,}/{len(kept_ids):,} 답변")
    writer.close()

    df["n_sents"] = n_sents
    df["n_sents_kept"] = n_kept
    df["over_20"] = keep & (n_kept > MAX_SENTS)
    df["n_chars"] = df["text"].str.len()
    out_cols = ["answer_id", "answer_key", "split", "file", "category", "disease", "intention", "departments",
                "text", "n_chars", "dup_of", "dup_type", "n_sents", "n_sents_kept", "over_20"]
    df[out_cols].to_parquet(os.path.join(OUT, "answers.parquet"), index=False, compression="zstd")

    k = df[keep]
    sl = np.array(sent_len)
    near_groups = pd.Series(root[near_dup]).value_counts()
    stats = {
        "answers_all": int(n0),
        "file_id_shared_rows": int(df["file"].duplicated(keep=False).sum()),
        "exact_duplicates": int(exact_dup.sum()),
        "near_duplicates": int(near_dup.sum()),
        "near_dup_groups": int(len(near_groups)),
        "near_dup_group_size_max": int(near_groups.max() + 1) if len(near_groups) else 0,
        "lsh_pairs_checked": int(checked),
        "answers_kept": int(keep.sum()),
        "kept_by_split": k["split"].value_counts().to_dict(),
        "diseases_kept": int(k["disease"].nunique()),
        "sentences_all": int(n_sents.sum()),
        "sentences_kept": int(n_kept.sum()),
        "sentences_dropped_short": int(n_sents.sum() - n_kept.sum()),
        "sents_per_answer": {q: float(np.percentile(k["n_sents_kept"], p))
                             for q, p in [("p5", 5), ("median", 50), ("p95", 95), ("max", 100)]},
        "answers_over_20": int(df["over_20"].sum()),
        "sentence_chars": {q: float(np.percentile(sl, p)) for q, p in [("p5", 5), ("median", 50), ("p95", 95), ("max", 100)]},
        "answers_with_non_bmp_chars": int(astral),
        "params": {"shingle": SHINGLE, "threshold": THRESHOLD, "n_perm": N_PERM, "bands": BANDS, "rows": ROWS,
                   "min_sent_chars": MIN_SENT_CHARS, "max_sents": MAX_SENTS, "kiwi": __import__("kiwipiepy").__version__},
    }
    with open(STATS, "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=1)
    log("끝", json.dumps(stats, ensure_ascii=False))


if __name__ == "__main__":
    sys.exit(main())
