"""심뇌혈관 근거 BM25 검색 (멘토링 반영 변경 안내 2026-11-26 '바뀐 처리 흐름 4': 답변 문장마다 근거 1~3개, 학습 없음).

근거 문서(build_evidence.py)를 Kiwi 형태소로 나눠 BM25 색인을 만들고, 문장마다 점수가 높은 근거 k개를 돌려준다.
  - BM25 설정은 근거 문단 기준선에서 고른 k1 1.5 · b 0.75 (M2기준선_설명.md)
  - 출처 섞기(기본): 근거 3개 중 1자리를 의학지식에 먼저 준다(KNOWLEDGE_QUOTA). 답변 문장으로 전체에서 찾으면 말투가
    같은 의료진답변이 위를 다 차지해 의학지식이 2%의 문장에만 나오기 때문이다(M2근거_설명.md 4절). 그 의학지식 점수가
    1등 점수 × MIN_RATIO(0.5) 이상일 때만 주고, 아니면 전체 순위로 채운다. quota=None이면 전체 순위만 쓴다
  - 근거 없음: BM25는 흔한 단어 하나만 겹쳐도 점수를 주므로, 점수가 no_evidence_score(색인을 만들 때 심뇌혈관 주장
    문장의 1등 점수 하위 5%) 미만인 근거는 '근거로 보기 어려움'으로 본다 (relevant()). M2 보조 라벨 '근거 없음'의 기준
  - exclude: 문장마다 뺄 근거 묶음(group = 'split:file'). 위험 변형 학습 데이터에서 바뀌기 전 원래 답변과 같은 질문
    파일의 답변이 근거로 나오면 정답이 새므로 그 묶음을 뺀다
  - 색인 폴더 하나에 검색에 필요한 것을 모두 둔다(근거 원문 포함). meta.json의 파일 해시 · Kiwi 버전을 불러올 때
    확인하고, 다르면 멈춘다 (워커 모델 폴더와 같은 규칙: 702 파일 없음 · 703 해시 다름 · 704 버전 다름 · 읽기 실패)
  - 워커 · M2 학습 데이터(m2_evidence.py) · GPT 비교(compare_gpt.py)가 모두 이 클래스 하나(EvidenceSearcher)를 쓴다

실행 (저장소 루트에서)
  python ai/training/m2/search_evidence.py build             # 색인 만들기 + 원문 문장으로 확인 (숫자만 저장)
  python ai/training/m2/search_evidence.py build --smoke     # 동작 확인 (근거 v1.0-smoke)
  python ai/training/m2/search_evidence.py build --data_version v1.1 --check_version v1.0
      # 재색인(build_evidence.py --base): 확인 문장은 원문 문장이 있는 버전으로. 데이터셋 통계 파일은 바꾸지 않는다
  python ai/training/m2/search_evidence.py query "아스피린을 먹는데 이 뽑기 전에 끊어도 되나요?"   # 화면으로 확인
  python ai/training/m2/search_evidence.py query --plain "..."   # 출처 섞기 없이 전체 순위로
입력: data/m2/evidence/{버전}/evidence.parquet (build_evidence.py),
      확인용 data/m2/sentences/{--check_version, 기본 같은 버전}/sentences.parquet
출력: data/index/m2/evidence-{버전}/ tf.npz · vocab.json · id_map.json · evidence.parquet · meta.json
      (원문 포함, 커밋 금지 → Cloud Storage), data/stats/stats_m2_evidence_search.json (숫자만)

코드에서 쓰기
  searcher = EvidenceSearcher.load(common.INDEX_DIR / "evidence-v1.0")
  hits = searcher.search(["답변 문장 1", "답변 문장 2"])     # 문장마다 [Hit(evidence_id, score, source_type, text)]
  good = [searcher.relevant(h) for h in hits]                # 근거 없음 기준을 넘는 것만
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
from importlib.metadata import PackageNotFoundError, version as pkg_version
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import scipy.sparse as sp

import common
from baselines import SparseBM25, make_tokenizer
from build_evidence import SOURCE_KNOWLEDGE, target_diseases
from common import get_logger, progress, write_json, write_parquet

log = get_logger("m2.search_evidence")

K1, B = 1.5, 0.75
INDEX_PREFIX = "evidence-"
KNOWLEDGE_QUOTA = {SOURCE_KNOWLEDGE: 1}   # 기본 출처 섞기: 근거 3개 중 1자리는 의학지식
MIN_RATIO = 0.5                           # 자리를 줄 최소 점수 = 1등 점수 × 0.5 (v1.0: 84%의 문장이 넘음)
NO_EVIDENCE_PCT = 5                       # 근거 없음 기준 = 심뇌혈관 주장 문장 1등 점수의 하위 5%
FALLBACK_NO_EVIDENCE_SCORE = 16.0         # 확인 문장이 없을 때 (v1.0 하위 5% = 16.07)
EVIDENCE_COLUMNS = ["evidence_id", "doc_id", "source_type", "source", "text", "disease", "group"]
INDEX_FILES = ("tf.npz", "vocab.json", "id_map.json", "evidence.parquet")
Tokenize = Callable[[Sequence[str]], list[list[str]]]
_DEFAULT = object()   # search(quota=...)를 주지 않았을 때: 색인의 기본 출처 섞기


class IndexLoadError(RuntimeError):
    """색인 폴더를 쓸 수 없음. code: 702 파일 없음 · 703 해시 다름 · 704 버전 다름 · 읽기 실패 (설계서 8.4, 워커와 같음)"""

    def __init__(self, code: int, msg: str):
        super().__init__(f"[{code}] {msg}")
        self.code = code


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def kiwi_version() -> str:
    try:
        return pkg_version("kiwipiepy")
    except PackageNotFoundError:
        return "unknown"


@dataclass(frozen=True)
class Hit:
    evidence_id: str
    score: float
    source_type: str
    text: str


def _as_set(x: str | Iterable[str] | None) -> set[str]:
    if x is None:
        return set()
    return {x} if isinstance(x, str) else set(x)


def _top(scores: np.ndarray, n: int, rows: np.ndarray | None = None) -> np.ndarray:
    """점수가 높은 순으로 최대 n개의 행 번호 (점수 0 이하는 뺀다). rows를 주면 그 행들 안에서만 고른다."""
    sub = scores if rows is None else scores[rows]
    n = min(n, len(sub))
    if n <= 0:
        return np.empty(0, dtype=np.int64)
    idx = np.argpartition(-sub, n - 1)[:n]
    idx = idx[np.argsort(-sub[idx], kind="stable")]
    idx = idx[sub[idx] > 0]
    return idx if rows is None else rows[idx]


class EvidenceSearcher:
    """BM25 근거 검색. 근거 문서 표에는 evidence_id · source_type · text · group 열이 있어야 한다."""

    def __init__(self, bm25: SparseBM25, evidence: pd.DataFrame, tokenize: Tokenize, k1: float = K1, b: float = B,
                 no_evidence_score: float = FALLBACK_NO_EVIDENCE_SCORE):
        if bm25.n_docs != len(evidence):
            raise ValueError(f"색인 문서 수({bm25.n_docs})와 근거 수({len(evidence)})가 다릅니다")
        self.bm25 = bm25.set_params(k1, b)
        self.k1, self.b = k1, b
        self.ev = evidence.reset_index(drop=True)
        self.tokenize = tokenize
        self._ids = self.ev["evidence_id"].to_numpy()
        self._src = self.ev["source_type"].to_numpy()
        self._text = self.ev["text"].to_numpy()
        # 검색 제외 묶음(group)별 행 번호(오름차순). 표를 한 번만 훑는다: 묶음마다 전체 행을 비교하면
        # 근거 12.8만 · 묶음 4.8만에서 불러오기가 1분 넘게 걸렸다. 빈 값(None · NaN · "")은 묶음 없음
        self._rows_of = {g: np.asarray(rows, dtype=np.int64)
                         for g, rows in self.ev.groupby("group", sort=False).indices.items() if g}
        self._rows_by_src = {s: np.flatnonzero(self._src == s) for s in pd.unique(self._src)}
        self._none = np.empty(0, dtype=np.int64)
        self.no_evidence_score = float(no_evidence_score)
        self.default_quota = dict(KNOWLEDGE_QUOTA) if SOURCE_KNOWLEDGE in self._rows_by_src else None
        self.meta: dict = {}

    @property
    def sources(self) -> tuple[str, ...]:
        """근거 문서에 있는 출처 이름 (quota에 쓸 수 있는 값)"""
        return tuple(sorted(self._rows_by_src))

    # -------------------------------------------------------- 만들기 · 저장 · 불러오기
    @classmethod
    def build(cls, evidence: pd.DataFrame, tokenize: Tokenize, k1: float = K1, b: float = B,
              no_evidence_score: float = FALLBACK_NO_EVIDENCE_SCORE) -> EvidenceSearcher:
        return cls(SparseBM25(tokenize(evidence["text"].tolist())), evidence, tokenize, k1, b, no_evidence_score)

    def save(self, out_dir: Path, meta: dict | None = None) -> Path:
        """색인 폴더 하나에 행렬 · 단어 · 순서 · 근거 원문을 쓰고, meta.json에 파일 해시와 Kiwi 버전을 남긴다."""
        out_dir = Path(out_dir)

        def save_npz(tmp: Path) -> None:
            with open(tmp, "wb") as f:  # 파일 객체로 넘겨야 이름 뒤에 .npz가 붙지 않는다
                sp.save_npz(f, self.bm25.tf.tocsr(), compressed=True)

        common.atomic_write(out_dir / "tf.npz", save_npz)
        write_json(out_dir / "vocab.json", self.bm25.vocabulary)
        write_json(out_dir / "id_map.json", {"evidence_ids": self._ids.tolist()})
        write_parquet(self.ev[[c for c in EVIDENCE_COLUMNS if c in self.ev.columns]], out_dir / "evidence.parquet")
        self.meta = {"method": "BM25 (Okapi, Lucene idf)", "k1": self.k1, "b": self.b, "tokenizer": "kiwi 내용어",
                     "kiwipiepy_version": kiwi_version(), "evidence": len(self.ev), "vocab": self.bm25.vocab_size,
                     "by_source": pd.Series(self._src).value_counts().to_dict(),
                     "default_quota": self.default_quota, "min_ratio": MIN_RATIO,
                     "no_evidence_score": self.no_evidence_score, **(meta or {}),
                     "files": {name: sha256_file(out_dir / name) for name in INDEX_FILES}}
        write_json(out_dir / "meta.json", self.meta)
        return out_dir

    @classmethod
    def load(cls, index_dir: Path, tokenize: Tokenize | None = None, workers: int = 0,
             check_version: bool = True) -> EvidenceSearcher:
        """색인 폴더 하나로 불러온다. 파일이 없거나(702) 해시가 다르거나(703) Kiwi 버전이 다르면(704) 멈춘다.
        Kiwi 버전이 다르면 낱말이 다르게 나뉘어 색인과 맞지 않으므로 같은 버전을 쓴다 (requirements.txt)."""
        index_dir = Path(index_dir)
        meta_path = index_dir / "meta.json"
        if not meta_path.is_file():
            raise IndexLoadError(702, f"meta.json 없음: {index_dir}")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        for name, digest in meta.get("files", {}).items():
            path = index_dir / name
            if not path.is_file():
                raise IndexLoadError(702, f"파일 없음: {path}")
            if sha256_file(path) != digest:
                raise IndexLoadError(703, f"해시 다름: {path} (색인을 다시 만들거나 Cloud Storage에서 다시 받으세요)")
        if set(meta.get("files", {})) != set(INDEX_FILES):
            raise IndexLoadError(702, f"meta.json의 파일 목록이 다릅니다: {sorted(meta.get('files', {}))}")
        want, have = meta.get("kiwipiepy_version"), kiwi_version()
        if check_version and tokenize is None and want != have:
            raise IndexLoadError(704, f"kiwipiepy 버전 다름: 색인 {want}, 설치 {have}")
        try:
            with open(index_dir / "tf.npz", "rb") as f:
                tf = sp.load_npz(f)
            vocab = json.loads((index_dir / "vocab.json").read_text(encoding="utf-8"))
            ids = json.loads((index_dir / "id_map.json").read_text(encoding="utf-8"))["evidence_ids"]
            ev = pd.read_parquet(index_dir / "evidence.parquet")
        except Exception as e:  # noqa: BLE001 - 손상 · 메모리 부족 등은 모두 읽기 실패로
            raise IndexLoadError(704, f"읽기 실패: {type(e).__name__}: {e}") from e
        if ev["evidence_id"].tolist() != ids:
            raise IndexLoadError(703, "근거 원문과 색인의 evidence_id 순서가 다릅니다")
        obj = cls(SparseBM25.from_matrix(tf, vocab), ev, tokenize or make_tokenizer("kiwi", workers),
                  meta.get("k1", K1), meta.get("b", B), meta.get("no_evidence_score", FALLBACK_NO_EVIDENCE_SCORE))
        obj.default_quota = meta.get("default_quota", obj.default_quota)
        obj.meta = meta
        return obj

    def relevant(self, hits: Sequence[Hit]) -> list[Hit]:
        """근거 없음 기준(no_evidence_score) 이상인 근거만. 하나도 없으면 그 문장은 '근거 없음'."""
        return [h for h in hits if h.score >= self.no_evidence_score]

    # -------------------------------------------------------- 검색
    def search(self, sentences: Sequence[str], k: int = common.TOP_K, exclude: Sequence[str | Iterable[str] | None] | None = None,
               quota: Mapping[str, int] | None | object = _DEFAULT, min_ratio: float = MIN_RATIO,
               batch: int = 128) -> list[list[Hit]]:
        """문장마다 점수가 높은 근거 k개 (점수 0인 근거는 빼므로 k개보다 적을 수 있다). 결과는 점수 순.
        quota: {출처: 자리 수}. 주지 않으면 색인의 기본(의학지식 1자리), None이면 전체 순위만.
               그 출처 안의 상위 근거 중 1등 점수 × min_ratio 이상인 것에 먼저 자리를 주고,
               남은 자리는 전체 순위로 채운다 (같은 근거는 한 번만)."""
        if exclude is not None and len(exclude) != len(sentences):
            raise ValueError("exclude는 문장 수와 길이가 같아야 합니다")
        slots = self._slots(self.default_quota if quota is _DEFAULT else quota, k)
        q_tokens = self.tokenize(list(sentences))
        out: list[list[Hit]] = []
        for s in progress(range(0, len(q_tokens), batch), desc="근거 검색", unit="묶음",
                          disable=len(q_tokens) < batch * 4):
            sc = self.bm25.scores(q_tokens[s:s + batch])
            for i, row in enumerate(sc, start=s):
                for g in _as_set(exclude[i] if exclude is not None else None):
                    row[self._rows_of.get(g, self._none)] = -np.inf
                top = self._pick(row, k, slots, min_ratio)
                out.append([Hit(self._ids[j], round(float(row[j]), 4), self._src[j], self._text[j]) for j in top])
        return out

    def _slots(self, quota: Mapping[str, int] | None, k: int) -> list[tuple[np.ndarray, int]]:
        if not quota:
            return []
        unknown = set(quota) - set(self._rows_by_src)
        if unknown:
            raise ValueError(f"근거 문서에 없는 출처입니다: {sorted(unknown)} (있는 출처: {sorted(self._rows_by_src)})")
        if any(n < 0 for n in quota.values()) or sum(quota.values()) > k:
            raise ValueError(f"quota는 0 이상이고 합이 k({k}) 이하여야 합니다: {dict(quota)}")
        return [(self._rows_by_src[src], n) for src, n in quota.items() if n]

    @staticmethod
    def _pick(row: np.ndarray, k: int, slots: list[tuple[np.ndarray, int]], min_ratio: float) -> np.ndarray:
        best = _top(row, k)
        if not slots or best.size == 0:
            return best
        floor = row[best[0]] * min_ratio
        fixed = [int(j) for rows, n in slots for j in _top(row, n, rows) if row[j] >= floor]
        taken = set(fixed)
        rest = [int(j) for j in _top(row, k + len(fixed)) if j not in taken][:k - len(fixed)]
        chosen = np.asarray(fixed + rest, dtype=np.int64)
        return chosen[np.argsort(-row[chosen], kind="stable")]


# ---------------------------------------------------------------- 확인 (숫자만)
def check_on_claims(searcher: EvidenceSearcher, claims: pd.DataFrame, k: int,
                    quota: Mapping[str, int] | None = None, min_ratio: float = MIN_RATIO) -> dict:
    """원문 문장(심뇌혈관 주장 문장)으로 검색해 보고, 근거를 몇 개 찾는지 · 어느 출처에서 찾는지 · 시간을 센다.
    문장의 원래 답변과 같은 질문 파일은 빼고 찾는다(학습 데이터와 같은 조건)."""
    groups = claims["answer_key"].str.rsplit(":", n=1).str[0].tolist()
    t = time.perf_counter()
    hits = searcher.search(claims["sentence"].tolist(), k=k, exclude=groups, quota=quota, min_ratio=min_ratio)
    per_ms = (time.perf_counter() - t) * 1000 / max(1, len(claims))
    n = np.array([len(h) for h in hits])
    src = pd.Series([x.source_type for h in hits for x in h]).value_counts().to_dict()
    top = np.array([h[0].score for h in hits if h])
    one = [time.perf_counter()]
    for sent in claims["sentence"].head(100):  # 워커처럼 한 문장씩
        searcher.search([sent], k=k, quota=quota, min_ratio=min_ratio)
        one.append(time.perf_counter())
    single = np.diff(one) * 1000
    with_src = {s: round(float(np.mean([any(x.source_type == s for x in h) for h in hits])), 4)
                for s in searcher.sources} if hits else {}
    return {"claims": len(claims), "k": k, "quota": dict(quota or {}), "min_ratio": min_ratio if quota else None,
            "sentences_with_source": with_src, "found_by_count": {int(c): int((n == c).sum()) for c in range(k + 1)},
            "no_evidence_rate": round(float((n == 0).mean()), 4) if len(n) else 0.0,
            "hits_by_source": src, "top_score_pct": {f"p{p}": round(float(np.percentile(top, p)), 2)
                                                     for p in (NO_EVIDENCE_PCT, 50, 95)} if len(top) else {},
            "batch_ms_per_sentence": round(per_ms, 2),
            "single_ms": {"p50": round(float(np.median(single)), 2), "p95": round(float(np.percentile(single, 95)), 2)}}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="색인 만들기 + 원문 문장으로 확인")
    b.add_argument("--data_version", default=common.DATA_VERSION)
    b.add_argument("--k", type=int, default=common.TOP_K, help="변경 안내: 근거 1~3개")
    b.add_argument("--check_version", help="확인 · 근거 없음 기준에 쓸 원문 문장 버전 (기본: --data_version)")
    b.add_argument("--n_check", type=int, default=2000, help="확인에 쓸 심뇌혈관 주장 문장 수")
    b.add_argument("--min_ratio", type=float, default=MIN_RATIO, help="의학지식 자리를 줄 최소 점수 (1등 점수 대비)")
    b.add_argument("--workers", type=int, default=0)
    b.add_argument("--smoke", action="store_true", help="동작 확인: 근거 v1.0-smoke로 (결과도 *-smoke)")
    b.add_argument("--seed", type=int, default=42)
    q = sub.add_parser("query", help="문장 하나로 근거를 찾아 화면에 보여 줌 (파일 저장 없음)")
    q.add_argument("text", nargs="+")
    q.add_argument("--data_version", default=common.DATA_VERSION)
    q.add_argument("--k", type=int, default=common.TOP_K)
    q.add_argument("--plain", action="store_true", help="출처 섞기 없이 전체 순위로")
    q.add_argument("--smoke", action="store_true")
    a = ap.parse_args()
    version = common.output_version(a.data_version, a.smoke)
    index_dir = common.INDEX_DIR / f"{INDEX_PREFIX}{version}"

    if a.cmd == "query":
        searcher = EvidenceSearcher.load(index_dir)
        hits_all = searcher.search(a.text, k=a.k, **({"quota": None} if a.plain else {}))
        for sent, hits in zip(a.text, hits_all):
            print(f"\n[문장] {sent}")
            for h in hits:
                mark = "" if h.score >= searcher.no_evidence_score else "  ← 근거 없음 기준 미만"
                print(f"  {h.score:7.2f}  {h.evidence_id}  ({h.source_type})  {h.text}{mark}")
            if not searcher.relevant(hits):
                print(f"  (근거 없음: 점수 {searcher.no_evidence_score:.1f} 이상인 근거가 없음)")
        return

    check_version = a.check_version or a.data_version
    reindex = check_version != a.data_version
    ev_path = common.data_path("evidence", version) / "evidence.parquet"
    if not ev_path.exists():
        raise SystemExit(f"{ev_path} 가 없습니다. 먼저 python ai/training/m2/build_evidence.py 를 실행하세요.")
    t0 = time.time()
    ev = pd.read_parquet(ev_path)
    log.info("1/3 근거 %d개로 BM25 색인 만들기", len(ev))
    searcher = EvidenceSearcher.build(ev, make_tokenizer("kiwi", a.workers))
    log.info("    단어 %d개 (%.0f초)", searcher.bm25.vocab_size, time.time() - t0)

    stats: dict = {"index_dir": str(index_dir), "evidence": len(ev), "vocab": searcher.bm25.vocab_size,
                   "k1": K1, "b": B, "default_quota": searcher.default_quota, "check_version": check_version,
                   "check": None, "check_plain": None}
    s_path = common.input_file("sentences", "sentences.parquet", check_version, a.smoke)
    s = pd.DataFrame()
    if s_path.exists():
        s = pd.read_parquet(s_path, columns=["sentence", "answer_key", "disease", "is_claim"])
        s = s[s["is_claim"] & s["disease"].isin(target_diseases(s["disease"].dropna().unique()))]
        s = s.sample(min(a.n_check, len(s)), random_state=a.seed) if len(s) else s
    if len(s):
        log.info("2/3 심뇌혈관 주장 문장 %d개(%s)로 확인 · 근거 없음 기준 정하기", len(s), check_version)
        stats["check_plain"] = check_on_claims(searcher, s, a.k, None, a.min_ratio)
        if searcher.default_quota:
            stats["check"] = check_on_claims(searcher, s, a.k, searcher.default_quota, a.min_ratio)
        base = stats["check"] or stats["check_plain"]
        searcher.no_evidence_score = base["top_score_pct"][f"p{NO_EVIDENCE_PCT}"]
        for key in ("check", "check_plain"):
            c = stats[key]
            if c:
                log.info("    [%s] 출처 %s, 의학지식이 있는 문장 %.0f%%, 1등 점수 p5 %.1f · p50 %.1f, 문장 1개 %.1fms",
                         "기본: 의학지식 1자리" if key == "check" else "전체 순위", c["hits_by_source"],
                         100 * c["sentences_with_source"].get(SOURCE_KNOWLEDGE, 0.0),
                         c["top_score_pct"][f"p{NO_EVIDENCE_PCT}"], c["top_score_pct"]["p50"], c["single_ms"]["p50"])
        log.info("    근거 없음 기준 = 1등 점수 하위 %d%% = %.2f", NO_EVIDENCE_PCT, searcher.no_evidence_score)
    else:
        log.warning("2/3 확인할 문장(%s)이 없어 근거 없음 기준을 기본값 %.1f로 둡니다. 재색인이면 --check_version을 주세요",
                    s_path, searcher.no_evidence_score)
    stats["no_evidence_score"] = searcher.no_evidence_score

    log.info("3/3 색인 저장 (근거 원문 · 파일 해시 포함)")
    searcher.save(index_dir, {"index_version": f"{INDEX_PREFIX}{version}", "data_version": a.data_version,
                              "check_version": check_version,
                              "git_commit": common.git_commit(), "built_at": time.strftime("%Y-%m-%d %H:%M:%S")})
    stats["seconds"] = round(time.time() - t0, 1)
    if not reindex:   # 데이터셋 통계(숫자만)는 원문 문장과 같은 버전으로 만든 색인일 때만 바꾼다. 재색인 숫자는 meta.json에
        write_json(common.STATS_DIR / ("stats_m2_evidence_search_smoke.json" if a.smoke
                                   else "stats_m2_evidence_search.json"), stats)
    log.info("끝 → %s (%.0f초)", index_dir, stats["seconds"])


if __name__ == "__main__":
    main()

