"""의학지식 근거 문단 만들기 (설계서 3.3 '2. 근거 문단 데이터셋').

쓰는 곳 (멘토링 반영 변경 안내 2026-11-26 이후)
  - build_evidence.py: 이 문단 중 심뇌혈관 7개 질환을 다루는 문단을 100토큰 이하 근거로 다시 묶어 '의학지식' 근거로 넣는다
  - baselines.py: BM25 k1 · b를 고르는 개발 평가셋

규칙 (기본값 = 설계서 값, 실행 옵션으로 바꿀 수 있음)
  1. 대상 문서 정리 (3.2 F-07): 국문만, 100자 미만·1만 자 초과(깨진 문서 추정) 문서 제외. 본문이 같은 문서는 하나만
  2. 원문의 문단 구분(줄바꿈)을 따른다. 단, AI Hub 의학지식 원천 문서에는 줄바꿈이 없어서 문서 전체가 한 문단이 된다
  3. 문단을 KSS로 문장 단위로 나눈 뒤 앞에서부터 이어 붙인다
     - KSS 백엔드는 기본 fast. mecab이 없는 PC에서 KSS 기본(auto)은 pecab을 쓰는데 문서당 약 27초가 걸려
       전체를 처리할 수 없다 (국문 30건 측정: pecab 820초 · fast 1.0초, 전체 문장 수는 둘 다 742개)
     - 384토큰(3.3)과 500자(2.2 DR-05)를 넘기 전까지 붙인다. 300자(DR-05)보다 짧으면 384토큰 안에서 더 붙인다
     - 앞 문단의 마지막 문장 1개를 다음 문단 앞에 겹쳐 넣는다 (3.3)
     - 한 문장이 한도를 넘으면 띄어쓰기 위치에서 자른다
  4. 20자 미만 문단은 제외하고, MinHash 유사도(Jaccard) 0.9 이상인 문단은 하나만 남긴다 (3.3)
  5. 번호: 원문서 "D-" + 5자리, 근거 문단 "E-" + 7자리 (10.3 〈표 10.8〉)
  6. 의약품 정보(source_spec = nedrug, 국문의 약 62%)는 is_drug로 표시한다 (3.2, 약물 오류 판정·분석용)

실행 (저장소 루트에서)
  python ai/training/m2/split_paragraphs.py --limit 500 --no_minhash   # 동작 확인 (결과는 v1.0-smoke/)
  python ai/training/m2/split_paragraphs.py                            # 전체
입력: data/interim/medknow_docs.parquet  (ai/collector/build_tables.py medknow)
출력: data/m2/paragraphs/{데이터 버전}/paragraphs.parquet  (원문 포함, 커밋 금지. 서비스 DB 근거 문서 테이블 원본)
      data/m2/paragraphs/{데이터 버전}/meta.json · data/stats/stats_m2_paragraphs.json  (규칙·숫자만)
"""
from __future__ import annotations

import argparse
import re
import time
import zlib
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

import common
from common import get_logger, progress, write_json, write_parquet

log = get_logger("m2.split_paragraphs")

DRUG_SPEC = "nedrug"
SentenceSplitter = Callable[[list[str]], Iterator[list[str]]]
TokenCounter = Callable[[list[str]], list[int]]


@dataclass(frozen=True)
class ParagraphRules:
    max_tokens: int = 384
    min_chars: int = 300
    max_chars: int = 500
    overlap_sentences: int = 1
    min_paragraph_chars: int = 20

    def __post_init__(self):
        if not 0 < self.min_chars <= self.max_chars:
            raise ValueError("0 < min_chars <= max_chars 이어야 합니다")
        if self.max_tokens <= 0 or self.overlap_sentences < 0 or self.min_paragraph_chars < 0:
            raise ValueError("max_tokens > 0, overlap_sentences >= 0, min_paragraph_chars >= 0 이어야 합니다")


# ---------------------------------------------------------------- 문장 분리 · 토큰 수
_SENT_END = re.compile(r"(?<=[.!?。])\s+")


def regex_split(text: str) -> list[str]:
    """마침표·물음표 뒤 공백에서 자르는 단순 분리기 (테스트·대체용)."""
    return [s for s in (p.strip() for p in _SENT_END.split(text)) if s]


KSS_BACKENDS = ("fast", "punct", "pecab", "mecab", "auto")


def make_splitter(name: str, workers: int, kss_backend: str = "fast") -> SentenceSplitter:
    if name == "regex":
        return lambda texts: (regex_split(t) for t in texts)
    if name == "kiwi":
        kiwi = common.make_kiwi(workers)
        return lambda texts: ([s.text.strip() for s in sents if s.text.strip()]
                              for sents in common.kiwi_batch(kiwi.split_into_sents, list(texts), workers))
    if name == "kss":
        import kss

        def split(texts: list[str]) -> Iterator[list[str]]:
            out = kss.split_sentences(texts, backend=kss_backend, num_workers=workers or "auto")
            return ([s.strip() for s in sents if s.strip()] for sents in out)

        return split
    raise ValueError(f"알 수 없는 문장 분리기: {name}")


def make_token_counter(name: str) -> TokenCounter:
    """문장마다 토큰 수(특수 토큰 제외). KLUE-RoBERTa는 띄어쓰기에서 먼저 자르므로 문장을 공백으로 이으면
    전체 토큰 수 = 문장 토큰 수의 합이다. 그래서 문장마다 한 번만 세고 더해서 쓴다."""
    if name == "chars":  # 테스트용: 2글자 = 1토큰으로 어림
        return lambda sents: [max(1, len(s) // 2) for s in sents]
    from transformers import AutoTokenizer

    tok = AutoTokenizer.from_pretrained(name)
    tok.model_max_length = 10**9  # 길이만 세고 모델에 넣지 않으므로 '512 초과' 경고를 끈다
    return lambda sents: [len(x) for x in tok(sents, add_special_tokens=False)["input_ids"]] if sents else []


# ---------------------------------------------------------------- 문단 만들기
def _wrap(sent: str, n_tok: int, rules: ParagraphRules) -> list[str]:
    """한도(max_chars · max_tokens)를 넘는 한 문장을 띄어쓰기 위치에서 잘라 한도 안 조각으로 만든다."""
    if len(sent) <= rules.max_chars and n_tok <= rules.max_tokens:
        return [sent]
    # 글자당 토큰 비율로 글자 한도를 정한다(숫자·영문이 많으면 글자당 토큰이 많다)
    per_char = n_tok / max(len(sent), 1)
    limit = max(1, min(rules.max_chars, int(rules.max_tokens / max(per_char, 1e-9) * 0.95)))
    out, rest = [], sent
    while len(rest) > limit:
        cut = rest.rfind(" ", 0, limit + 1)
        if cut <= limit // 2:
            cut = limit
        out.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        out.append(rest)
    return [o for o in out if o]


def pack_sentences(sents: list[str], n_tokens: list[int], rules: ParagraphRules) -> list[list[str]]:
    """문장을 이어 붙여 문단(문장 목록)을 만든다. 겹침 문장은 앞 문단 끝 문장을 다음 문단 앞에 다시 넣는다."""
    return [[x for x, _ in g] for g in _pack_units(sents, n_tokens, rules)]


def _pack_units(sents: list[str], n_tokens: list[int], rules: ParagraphRules) -> list[list[tuple[str, int]]]:
    """pack_sentences와 같지만 문장마다 토큰 수를 함께 돌려준다."""
    units: list[tuple[str, int]] = []
    for s, t in zip(sents, n_tokens):
        pieces = _wrap(s, t, rules)
        if len(pieces) == 1:
            units.append((s, t))
        else:  # 잘린 조각은 글자 비율로 토큰 수를 나눠 어림한다(조각마다 한도의 95% 안)
            units.extend((p, max(1, round(t * len(p) / max(len(s), 1)))) for p in pieces)

    groups: list[list[tuple[str, int]]] = []
    cur: list[tuple[str, int]] = []
    for u in units:
        chars = sum(len(x) for x, _ in cur) + len(cur) + len(u[0])
        toks = sum(t for _, t in cur) + u[1]
        too_long = chars > rules.max_chars and chars - len(u[0]) - 1 >= rules.min_chars
        if cur and (toks > rules.max_tokens or too_long):
            groups.append(cur)
            keep = cur[-rules.overlap_sentences:] if rules.overlap_sentences else []
            # 겹침 문장을 넣으면 한도를 넘는 경우에는 겹치지 않는다
            if keep and sum(t for _, t in keep) + u[1] > rules.max_tokens:
                keep = []
            cur = list(keep)
        cur.append(u)
    if cur:
        new_part = cur[rules.overlap_sentences:] if groups and rules.overlap_sentences else cur
        if groups and new_part:
            groups.append(cur)
        elif not groups:
            groups.append(cur)
    return groups


# ---------------------------------------------------------------- 문서 정리 · 중복 문단
def clean_docs(docs: pd.DataFrame, langs: Iterable[str], min_chars: int, max_chars: int) -> tuple[pd.DataFrame, dict]:
    st = {"docs_in": len(docs)}
    docs = docs.assign(content=docs["content"].fillna("").str.strip())
    docs = docs[docs["lang"].isin(list(langs))]
    st["docs_lang_kept"] = len(docs)
    n = docs["content"].str.len()
    st["docs_dropped_short"] = int((n < min_chars).sum())
    st["docs_dropped_long"] = int((n > max_chars).sum())
    docs = docs[(n >= min_chars) & (n <= max_chars)]
    dup = docs["content"].duplicated()
    st["docs_dropped_same_text"] = int(dup.sum())
    docs = docs[~dup].reset_index(drop=True)
    st["docs_kept"] = len(docs)
    return docs, st


_MERSENNE = np.uint64((1 << 61) - 1)
_MAX_HASH = np.uint64((1 << 32) - 1)


def _shingle_hashes(text: str, k: int) -> np.ndarray:
    """공백을 하나로 맞춘 본문의 k글자 조각(shingle)마다 32비트 해시(crc32). 다시 돌려도 같은 값이다."""
    t = re.sub(r"\s+", " ", text)
    grams = {t[i:i + k] for i in range(max(1, len(t) - k + 1))}
    return np.fromiter((zlib.crc32(g.encode("utf-8")) for g in grams), dtype=np.uint64, count=len(grams))


class MinHashDeduper:
    """MinHash + LSH로 Jaccard 유사도가 threshold 이상인 문단을 찾는다 (설계서 3.3: Jaccard 0.9 이상은 하나만).

    - 서명: 해시 함수 num_perm개 h_i(x) = ((a_i·x + b_i) mod (2^61 − 1)) 의 하위 32비트, 그 최솟값 (난수 시드 고정)
      a_i, b_i는 [1, 2^61 − 1) 범위에서 뽑는다. 곱셈은 uint64에서 넘쳐 2^64로 나눈 나머지가 되는데, 이것이 값을 고르게
      섞어 준다(datasketch와 같은 방식). a_i를 작게 뽑으면 해시값이 작은 조각 하나가 모든 서명을 차지해 버린다
    - LSH: 서명을 bands개 묶음(rows개씩)으로 나눠, 한 묶음이라도 같으면 후보. 16×8이면 Jaccard 0.9인 쌍을
      후보로 놓칠 확률이 0.001% 미만이다. 후보는 서명 일치 비율(= Jaccard 추정)로 다시 확인한다
    """

    def __init__(self, threshold: float = 0.9, num_perm: int = 128, bands: int = 16, shingle_chars: int = 5,
                 seed: int = 42):
        if num_perm % bands:
            raise ValueError("num_perm은 bands로 나누어떨어져야 합니다")
        rng = np.random.default_rng(seed)
        self.a = rng.integers(1, (1 << 61) - 1, num_perm, dtype=np.uint64)
        self.b = rng.integers(0, (1 << 61) - 1, num_perm, dtype=np.uint64)
        self.threshold, self.bands, self.rows, self.k = threshold, bands, num_perm // bands, shingle_chars
        self.buckets: list[dict[bytes, list[int]]] = [{} for _ in range(bands)]
        self.sigs: list[np.ndarray] = []

    def signature(self, text: str) -> np.ndarray:
        x = _shingle_hashes(text, self.k)
        with np.errstate(over="ignore"):  # uint64 넘침(2^64 나머지)은 의도한 것
            h = ((x[:, None] * self.a + self.b) % _MERSENNE) & _MAX_HASH
        return h.min(axis=0)

    def add_if_new(self, text: str) -> bool:
        """이미 넣은 문단과 Jaccard 추정이 threshold 이상이면 False(중복), 아니면 넣고 True."""
        sig = self.signature(text)
        keys = [sig[i * self.rows:(i + 1) * self.rows].tobytes() for i in range(self.bands)]
        cand = {j for band, key in zip(self.buckets, keys) for j in band.get(key, ())}
        if any(float((self.sigs[j] == sig).mean()) >= self.threshold for j in cand):
            return False
        idx = len(self.sigs)
        self.sigs.append(sig)
        for band, key in zip(self.buckets, keys):
            band.setdefault(key, []).append(idx)
        return True


def minhash_keep_mask(texts: list[str], threshold: float = 0.9, num_perm: int = 128, shingle_chars: int = 5,
                      seed: int = 42, unit: str = "문단") -> np.ndarray:
    """앞에서부터 보며 이미 남긴 글과 거의 같은 글을 뺀다. True = 남김. unit은 진행 막대 단위 이름(문단·문장)."""
    d = MinHashDeduper(threshold, num_perm, shingle_chars=shingle_chars, seed=seed)
    keep = np.empty(len(texts), dtype=bool)
    bar = progress(total=len(texts), desc="MinHash 중복 검사", unit=unit, disable=len(texts) < 1000)
    for i, t in enumerate(texts):
        keep[i] = d.add_if_new(t)
        bar.update(1)
        if i % 5000 == 0:
            bar.set_postfix(중복=int((~keep[:i + 1]).sum()))
    bar.set_postfix(중복=int((~keep).sum()))  # 마지막 값으로 맞춘다(로그와 같은 숫자)
    bar.close()
    return keep


# ---------------------------------------------------------------- 실행
def split_paragraphs(docs: pd.DataFrame, splitter: SentenceSplitter, count_tokens: TokenCounter,
                     rules: ParagraphRules, data_version: str, batch_size: int = 256) -> pd.DataFrame:
    """정리된 문서 표 → 근거 문단 표 (evidence_id는 아직 붙이지 않음).
    문장 분리기에 원문 문단을 batch_size개씩 나눠 넘긴다. 한 번에 다 넘기면 끝날 때까지 진행 상황이 보이지 않는다."""
    rows = []
    meta = docs[["doc_id", "dataset", "source_type", "source_spec", "year", "c_id", "is_drug"]]
    blocks, owner = [], []
    for i, content in enumerate(docs["content"]):
        for block in (b.strip() for b in re.split(r"\n+", content)):  # 원문 문단 구분
            if block:
                blocks.append(block)
                owner.append(i)
    bar = progress(total=len(blocks), desc="문장 분리·문단 만들기", unit="문서", disable=len(blocks) < 50)
    for start in range(0, len(blocks), batch_size):
        batch = blocks[start:start + batch_size]
        for i, sents in zip(owner[start:start + batch_size], splitter(batch)):
            rows.extend(_paragraph_rows(meta.iloc[i], sents, count_tokens, rules, data_version))
        bar.update(len(batch))
        bar.set_postfix(문단=len(rows))
    bar.close()
    return pd.DataFrame(rows)


def _paragraph_rows(m, sents: list[str], count_tokens: TokenCounter, rules: ParagraphRules,
                    data_version: str) -> list[dict]:
    """원문 문단 하나(문장 목록) → 근거 문단 행들"""
    rows = []
    for units in _pack_units(sents, count_tokens(sents), rules):
        group = [x for x, _ in units]
        text = " ".join(group)
        if len(text) < rules.min_paragraph_chars:
            continue
        rows.append({
            "doc_id": m.doc_id, "text": text,
            "source": "/".join(x for x in (f"{m.dataset} 의학지식", m.source_type, m.source_spec) if x),
            "disease": None, "data_version": data_version,
            "source_type": m.source_type, "source_spec": m.source_spec, "year": m.year, "c_id": m.c_id,
            "is_drug": bool(m.is_drug), "n_chars": len(text), "n_tokens": sum(t for _, t in units),
            "sentences": group,
        })
    return rows


def _pct(x: pd.Series) -> dict:
    q = [5, 50, 95, 99]
    return {f"p{p}": int(v) for p, v in zip(q, np.percentile(x, q))} | {"max": int(x.max()), "min": int(x.min())}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data_version", default=common.DATA_VERSION)
    ap.add_argument("--langs", nargs="+", default=["국문"], help="3.2 F-07: 영문 1차 제외")
    ap.add_argument("--min_doc_chars", type=int, default=100, help="3.2 F-07: 이보다 짧은 문서 제외")
    ap.add_argument("--max_doc_chars", type=int, default=10_000, help="3.2 F-07: 이보다 긴 문서(깨진 문서) 제외")
    ap.add_argument("--max_tokens", type=int, default=common.MAX_PARAGRAPH_TOKENS, help="3.3: 문단 384토큰 이하")
    ap.add_argument("--min_chars", type=int, default=300, help="2.2 DR-05: 300~500자")
    ap.add_argument("--max_chars", type=int, default=500)
    ap.add_argument("--overlap_sentences", type=int, default=1, help="3.3: 앞 문단 마지막 문장 1개를 겹쳐 넣음")
    ap.add_argument("--min_paragraph_chars", type=int, default=20, help="3.3: 20자 미만 문단 제외")
    ap.add_argument("--minhash_threshold", type=float, default=0.9, help="3.3: Jaccard 0.9 이상은 하나만")
    ap.add_argument("--splitter", choices=["kss", "kiwi", "regex"], default="kss", help="3.3: KSS 문장 경계")
    ap.add_argument("--kss_backend", choices=KSS_BACKENDS, default="fast",
                    help="KSS 백엔드 (기본 fast. pecab은 문서당 약 27초로 전체 처리 불가)")
    ap.add_argument("--tokenizer", default="klue/roberta-base", help="토큰 수를 셀 토크나이저 ('chars' = 어림)")
    ap.add_argument("--workers", type=int, default=0, help="문장 분리 병렬 수 (0 = 자동)")
    ap.add_argument("--batch_size", type=int, default=512, help="문장 분리기에 한 번에 넘길 문서 수 (진행 표시 단위)")
    ap.add_argument("--no_minhash", action="store_true", help="동작 확인용: MinHash 중복 제거를 건너뜀")
    ap.add_argument("--limit", type=int, default=0,
                    help="동작 확인용: 문서를 이 개수로 줄임 (0 = 전부). 결과는 {버전}-smoke/ (실제 결과를 덮어쓰지 않음)")
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()

    rules = ParagraphRules(a.max_tokens, a.min_chars, a.max_chars, a.overlap_sentences, a.min_paragraph_chars)
    t0 = time.time()
    if not common.MEDKNOW_DOCS.exists():
        raise SystemExit(f"{common.MEDKNOW_DOCS} 가 없습니다. 먼저 python ai/collector/build_tables.py medknow 를 실행하세요.")
    docs = pd.read_parquet(common.MEDKNOW_DOCS)
    log.info("원천 문서 %d건", len(docs))
    docs, st_docs = clean_docs(docs, a.langs, a.min_doc_chars, a.max_doc_chars)
    if a.limit:
        docs = docs.sample(min(a.limit, len(docs)), random_state=a.seed).sort_index().reset_index(drop=True)
    docs["doc_id"] = [common.doc_id(i) for i in range(len(docs))]
    docs["is_drug"] = docs["source_spec"].fillna("").str.lower().eq(DRUG_SPEC)
    splitter_name = f"kss-{a.kss_backend}" if a.splitter == "kss" else a.splitter
    log.info("정리 후 문서 %d건 → 문단 만들기 (문장 분리 %s)", len(docs), splitter_name)

    splitter = make_splitter(a.splitter, a.workers, a.kss_backend)
    p = split_paragraphs(docs, splitter, make_token_counter(a.tokenizer), rules, a.data_version,
                         batch_size=a.batch_size)
    log.info("문단 %d개 (%.0f초)", len(p), time.time() - t0)
    st = {"paragraphs_before_dedup": len(p)}
    if not a.no_minhash and len(p):
        t1 = time.time()
        keep = minhash_keep_mask(p["text"].tolist(), a.minhash_threshold, seed=a.seed)
        st["paragraphs_dropped_minhash"] = int((~keep).sum())
        p = p[keep].reset_index(drop=True)
        log.info("MinHash 중복 %d개 제거 (%.0f초)", st["paragraphs_dropped_minhash"], time.time() - t1)
    p.insert(0, "evidence_id", [common.evidence_id(i) for i in range(len(p))])

    out_dir = common.data_path("paragraphs", common.output_version(a.data_version, bool(a.limit)))
    write_parquet(p, out_dir / "paragraphs.parquet")
    meta = {
        "dataset": "근거 문단", "data_version": a.data_version, "sentence_splitter": splitter_name,
        "args": vars(a), "rules": asdict(rules),
        "docs": st_docs, **st, "paragraphs": len(p),
        "paragraph_chars": _pct(p["n_chars"]) if len(p) else {},
        "paragraph_tokens": _pct(p["n_tokens"]) if len(p) else {},
        "over_max_tokens": int((p["n_tokens"] > rules.max_tokens).sum()) if len(p) else 0,
        "drug_paragraphs": int(p["is_drug"].sum()) if len(p) else 0,
        "by_source_type": p["source_type"].value_counts().to_dict() if len(p) else {},
        "seconds": round(time.time() - t0, 1),
    }
    write_json(out_dir / "meta.json", meta)
    write_json(common.STATS_DIR / ("stats_m2_paragraphs.json" if not a.limit else "stats_m2_paragraphs_smoke.json"), meta)
    log.info("근거 문단 %d개 → %s", len(p), out_dir)


if __name__ == "__main__":
    main()
