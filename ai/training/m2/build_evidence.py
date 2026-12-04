"""심뇌혈관 근거 문서 만들기 (멘토링 반영 변경 안내 2026-11-26: M2의 근거 입력용, BM25로 검색).

변경 안내 '바뀐 내용 · 근거 문서': 심뇌혈관 의료진 답변 43,655건 + 법정 응급증상 목록(별표 1).
  변경 안내가 임경섭이 정하도록 한 전문 의학지식 데이터는 심뇌혈관 문단만 더한다 (출처별 결과: M2근거_설명.md 4절).
변경 안내 '바뀐 처리 흐름 4~5': 답변 문장마다 BM25로 근거 1~3개를 찾아 [질문 + 문장 + 근거 + M1 결과]로 M2에 넣는다.
  M2(KLUE-RoBERTa)는 입력이 512토큰까지라, 근거 하나를 100토큰 이하(1~3문장)로 짧게 만든다 (common.MAX_EVIDENCE_TOKENS).

근거 단위
  1. 심뇌혈관 의료진 답변: 헬스케어 질의응답 중 질환이 아래 7개인 답변. intro + body + conclusion을 KSS(fast)로
     문장으로 나눈 뒤 100토큰 이하로 묶는다(겹침 없음). answer_key · group(질문 파일)을 남겨, 위험 변형의 원래 답변이
     그대로 근거로 나오지 않게 검색에서 뺄 수 있게 한다(search_evidence.py exclude)
  2. 의학지식 문단 중 심뇌혈관: 근거 문단 v1.0(split_paragraphs.py)에서 7개 질환의 이름 · 괄호 안팎 이름 · 동의어가
     나오는 문단. 그 문장들을 다시 100토큰 이하로 묶는다
  3. 법정 응급증상(별표 1): 신경학적 · 심혈관계 응급증상과 그에 준하는 증상 4묶음 (아래 LAW_EVIDENCE)
  질환명 · 약물명 · 증상 · 수치가 하나도 없는 조각(인사말 등)은 뺀다(select_claims.ClaimDetector). 별표 1은 늘 넣는다.
  거의 같은 조각은 MinHash Jaccard 0.9 이상이면 하나만 (별표 1 → 의학지식 → 의료진 답변 순으로 먼저 온 것을 남김)

관리자가 올린 근거 문서 더하기 (재색인, 설계서 상세기능 19 · 20, ai/mlops/README.md '근거 문서 추가 → 재색인')
  ai/mlops/mlops_cli.py docs pending이 받은 문단 JSONL(한 줄 {document_id, source_type, source_name, source_year,
  paragraph_no, text})을 --extra로 준다. 문단마다 위 규칙(문장 나누기 → 100토큰 이하 조각 → 판정할 내용 없는 조각 빼기 →
  거의 같은 조각 빼기)을 그대로 쓴다. 출처는 '문서 이름 (연도)', 검색 제외 단위(group)는 doc:<문서 번호>
  --base v1.0: AI Hub 원본부터 다시 만들지 않고, 이미 만든 근거 문서(v1.0)는 그대로 두고 새 문서 조각만 더한다.
    새 조각은 기존 근거와 거의 같으면 뺀다(기존 근거는 하나도 빼거나 바꾸지 않는다)
  근거 번호: 서버 EVIDENCE_DOC.EVIDENCE_ID(VARCHAR(12), 영문 · 숫자 · '-' · '_')는 색인 버전 사이에서 겹치면 거절된다
    (409 · 953). 그래서 설계서 형식 'E-' + 7자리를 그대로 두고 7자리의 첫 자리를 색인 칸(--id_block)으로 쓴다.
    v1.0 → E-0000000~, v1.1 → E-1000000~ (기본은 부 버전 숫자, 한 칸에 100만 개)

실행 (저장소 루트에서)
  python ai/training/m2/build_evidence.py --smoke    # 동작 확인: 답변 500건 · 의학지식 문단 일부 (결과는 v1.0-smoke/)
  python ai/training/m2/build_evidence.py            # 전체
  python ai/training/m2/build_evidence.py --base v1.0 --data_version v1.1 \
      --extra data/m2/extra_documents/job-9.jsonl    # 재색인: v1.0에 관리자 문서를 더해 v1.1 (몇 분)
입력: data/interim/healthqa_answers.parquet, data/m2/paragraphs/v1.0/paragraphs.parquet,
      data/m2/sentences/v1.0/claim_lexicon.json (있으면 같은 주장 판별 사전을 씀)
      재색인: data/m2/evidence/{--base}/evidence.parquet, --extra JSONL (원문이라 data/ 아래, 커밋 금지)
출력: data/m2/evidence/{버전}/evidence.parquet (원문 포함, 커밋 금지) · meta.json, data/stats/stats_m2_evidence.json (숫자만)
"""
from __future__ import annotations

import argparse
import json
import time
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path

import numpy as np
import pandas as pd

import common
from common import get_logger, progress, write_json, write_parquet
from select_claims import (HEALTHQA_ANSWERS, ClaimDetector, answer_keys, answer_text, build_disease_terms,
                           disease_aliases, load_collector_synonyms, read_rows, squash)
from split_paragraphs import (KSS_BACKENDS, MinHashDeduper, ParagraphRules, _pct, make_splitter, make_token_counter,
                              minhash_keep_mask, pack_sentences)

log = get_logger("m2.build_evidence")

# 변경 안내 '심뇌혈관 응급을 고른 이유' 표의 7개 질환 (헬스케어 질의응답의 질환 이름과 띄어쓰기 없이 비교)
CV_DISEASES = ("뇌졸중", "뇌경색", "뇌출혈", "급성 심근경색증", "협심증", "불안정형 협심증", "허혈성 심질환")
EVIDENCE_RULES = ParagraphRules(max_tokens=common.MAX_EVIDENCE_TOKENS, min_chars=60, max_chars=200, overlap_sentences=0,
                                min_paragraph_chars=20)
SOURCE_LAW, SOURCE_KNOWLEDGE, SOURCE_ANSWER = "법정응급증상", "의학지식", "의료진답변"
LAW_SPEC = "응급의료에 관한 법률 시행규칙 [별표 1] (보건복지부령 제1189호, 시행 2026. 8. 14.)"
LAW_EVIDENCE = (  # 별표 1의 신경학적 · 심혈관계 칸 (변경 안내: 응급 기준은 별표 1의 신경학적 · 심혈관계 응급증상)
    ("법정 응급증상(응급의료에 관한 법률 시행규칙 별표 1)의 신경학적 응급증상은 급성의식장애, 급성신경학적 이상, "
     "구토·의식장애 등의 증상이 있는 두부 손상이다."),
    "법정 응급증상(응급의료에 관한 법률 시행규칙 별표 1)에서 신경학적 응급증상에 준하는 증상은 의식장애, 현훈이다.",
    ("법정 응급증상(응급의료에 관한 법률 시행규칙 별표 1)의 심혈관계 응급증상은 심폐소생술이 필요한 증상, 급성호흡곤란, "
     "심장질환으로 인한 급성 흉통, 심계항진, 박동이상 및 쇼크이다."),
    "법정 응급증상(응급의료에 관한 법률 시행규칙 별표 1)에서 심혈관계 응급증상에 준하는 증상은 호흡곤란, 과호흡이다.",
)
COLUMNS = ["evidence_id", "doc_id", "source_type", "source", "text", "disease", "answer_key", "group",
           "n_chars", "n_tokens", "data_version"]
# 관리자가 올린 근거 문서 (ai/mlops/mlops_cli.py docs pending JSONL). 출처 유형은 서버 EvidenceDocService.SOURCE_TYPES와 같다
EXTRA_FIELDS = ("document_id", "source_type", "source_name", "source_year", "paragraph_no", "text")
EXTRA_SOURCE_TYPES = ("의료진답변", "의학지식", "법정응급증상", "진료지침", "기타")
ID_BLOCK_SIZE = 10 ** 6   # 'E-' + 7자리 중 첫 자리 = 색인 칸 (칸마다 100만 개)


# ---------------------------------------------------------------- 순수 함수
def target_diseases(names: Iterable[str], targets: Iterable[str] = CV_DISEASES) -> dict[str, str]:
    """데이터의 질환 이름 중 대상 7개와 같은 것 → {데이터 이름: 대상 이름}. 띄어쓰기 · 괄호 안팎 이름으로 비교."""
    want = {squash(t): t for t in targets}
    out = {}
    for n in set(names):
        if isinstance(n, str):
            hit = next((want[squash(a)] for a in disease_aliases(n) if squash(a) in want), None)
            if hit:
                out[n] = hit
    return out


def target_terms(targets: Iterable[str], synonyms: dict[str, list]) -> tuple[str, ...]:
    """의학지식 문단을 고를 말: 대상 질환의 이름 · 괄호 안팎 · 동의어. 영문은 4글자 이상만(짧은 약어는 다른 낱말에 섞임)."""
    terms = set()
    for t in targets:
        terms |= {squash(v) for v in disease_aliases(t)}
        for key, pairs in synonyms.items():
            if squash(key) == squash(t) or squash(t) in {squash(a) for a in disease_aliases(key)}:
                terms |= {squash(s) for s, *_ in pairs}
    return tuple(sorted({x for x in terms if len(x) >= (4 if x.isascii() else 2)}, key=len, reverse=True))


def mentions(texts: Iterable[str], terms: tuple[str, ...]) -> np.ndarray:
    """글(띄어쓰기 없이)에 대상 질환의 말이 하나라도 있는지"""
    return np.array([any(t in squash(x) for t in terms) for x in texts], dtype=bool)


def split_to_fit(parts: list[str], n_tokens: int, count_tokens, max_tokens: int) -> list[str]:
    """이어 붙인 글이 max_tokens를 넘으면 반으로 나눠 다시 센다(문장 → 띄어쓰기 → 글자 순). 넘지 않는 조각 목록."""
    text = " ".join(parts)
    if n_tokens <= max_tokens:
        return [text]
    if len(parts) == 1:
        words = text.split(" ")
        if len(words) == 1:   # 띄어쓰기가 없는 긴 덩어리: 글자 비율로 자른다
            return [text[:max(1, int(len(text) * max_tokens / n_tokens * 0.95))]]
        parts = words
    mid = len(parts) // 2
    left, right = parts[:mid], parts[mid:]
    n_left, n_right = count_tokens([" ".join(left), " ".join(right)])
    return (split_to_fit(left, n_left, count_tokens, max_tokens)
            + split_to_fit(right, n_right, count_tokens, max_tokens))


def chunk_rows(docs: Iterable[tuple[dict, list[str]]], count_tokens, rules: ParagraphRules = EVIDENCE_RULES,
               desc: str = "근거 조각 만들기", total: int | None = None) -> list[dict]:
    """(문서 정보, 문장 목록) → 100토큰 이하 조각 행. 문서 정보는 조각마다 그대로 복사한다.
    문장별 토큰 수의 합으로 묶은 뒤, 이어 붙인 글을 다시 세어 한도를 넘는 조각(경계에서 토큰이 늘어난 것)은 나눈다."""
    groups: list[tuple[dict, list[str]]] = []
    for info, sents in progress(docs, total=total, desc=desc, unit="문서", disable=(total or 0) < 200):
        sents = [s for s in sents if s.strip()]
        if not sents:
            continue
        n_tok = count_tokens(sents)
        groups += [(info, g) for g in pack_sentences(sents, n_tok, rules)]
    joined = count_tokens([" ".join(g) for _, g in groups]) if groups else []
    rows = []
    for (info, group), n in zip(groups, joined):
        for text in split_to_fit(group, n, count_tokens, rules.max_tokens):
            if len(text) >= rules.min_paragraph_chars:
                rows.append({**info, "text": text, "n_chars": len(text)})
    return rows


def law_rows() -> list[dict]:
    return [{"source_type": SOURCE_LAW, "source": LAW_SPEC, "text": t, "disease": None, "answer_key": None,
             "group": "law", "doc_key": "law", "n_chars": len(t)} for t in LAW_EVIDENCE]


def id_block_for(version: str) -> int:
    """색인 칸 기본값 = 부 버전 숫자 (v1.0 → 0, v1.1 → 1 … v1.9 → 9). 두 자리 부 버전은 --id_block으로 정한다."""
    minor = version.removesuffix(common.SMOKE_SUFFIX).split(".")[-1]
    if not minor.isdigit() or int(minor) > 9:
        raise ValueError(f"{version}: 부 버전이 0~9가 아니라 색인 칸을 정할 수 없습니다. --id_block 0~9로 정하세요")
    return int(minor)


def assign_ids(df: pd.DataFrame, id_block: int = 0) -> pd.DataFrame:
    """E- 번호는 조각 순서대로(색인 칸 id_block의 100만 개 안에서), D- 번호는 원문서(doc_key)마다 처음 나온 순서대로"""
    if not 0 <= id_block <= 9:
        raise ValueError(f"색인 칸은 0~9입니다: {id_block}")
    if len(df) > ID_BLOCK_SIZE:
        raise ValueError(f"근거 {len(df):,}개가 색인 칸 하나({ID_BLOCK_SIZE:,}개)를 넘습니다")
    df = df.reset_index(drop=True)
    doc_no = {k: i for i, k in enumerate(dict.fromkeys(df["doc_key"]))}
    start = id_block * ID_BLOCK_SIZE
    df.insert(0, "evidence_id", [common.evidence_id(start + i) for i in range(len(df))])
    df.insert(1, "doc_id", [common.doc_id(doc_no[k]) for k in df["doc_key"]])
    return df


# ---------------------------------------------------------------- 관리자가 올린 근거 문서 (재색인)
def read_extra(paths: Sequence[Path]) -> pd.DataFrame:
    """mlops_cli.py docs pending JSONL → 문단 표. 형식이 틀린 줄이 하나라도 있으면 줄 번호와 함께 멈춘다
    (관리자 문서가 말없이 빠지면 '색인됨'으로 표시되고도 검색에 안 나오므로). 같은 문서 · 문단 번호가 겹치면 하나만."""
    rows = []
    for path in paths:
        with open(path, encoding="utf-8") as f:
            for no, line in enumerate(f, 1):
                if not line.strip():
                    continue
                where = f"{path}:{no}"
                try:
                    r = json.loads(line)
                except json.JSONDecodeError as e:
                    raise ValueError(f"{where}: JSON이 아닙니다 ({e.msg})") from None
                missing = [k for k in EXTRA_FIELDS if k not in r]
                if missing:
                    raise ValueError(f"{where}: 칸이 없습니다 {missing}")
                if r["source_type"] not in EXTRA_SOURCE_TYPES:
                    raise ValueError(f"{where}: 출처 유형 '{r['source_type']}'은 {EXTRA_SOURCE_TYPES} 중 하나여야 합니다")
                text = " ".join(str(r["text"] or "").split())
                if not text:
                    raise ValueError(f"{where}: 문단 글이 비어 있습니다")
                rows.append({"document_id": int(r["document_id"]), "source_type": r["source_type"],
                             "source_name": str(r["source_name"] or "").strip(),
                             "source_year": int(r["source_year"]) if r["source_year"] not in (None, "") else None,
                             "paragraph_no": int(r["paragraph_no"]), "text": text})
    df = pd.DataFrame(rows, columns=list(EXTRA_FIELDS)).astype({"source_year": "Int64"})
    return df.drop_duplicates(["document_id", "paragraph_no"]).sort_values(["document_id", "paragraph_no"],
                                                                           ignore_index=True)


def extra_source(name: str, year: int | None) -> str:
    """근거 출처 글: '문서 이름 (연도)'. 서버 EVIDENCE_DOC.SOURCE가 200자라 자른다"""
    name = name or "관리자 등록 문서"
    return (name if year is None or pd.isna(year) else f"{name} ({int(year)})")[:200]


def claim_mask(df: pd.DataFrame, has_claim: Callable[[list[str]], Sequence[bool]]) -> np.ndarray:
    """판정할 내용(질환명 · 약물명 · 증상 · 수치)이 있는 조각. 법정 응급증상은 늘 남긴다."""
    if df.empty:
        return np.zeros(0, dtype=bool)
    return np.asarray(has_claim(df["text"].tolist()), dtype=bool) | df["source_type"].eq(SOURCE_LAW).to_numpy()


def new_chunks_keep_mask(base_texts: Sequence[str], new_texts: Sequence[str], threshold: float, seed: int) -> np.ndarray:
    """기존 근거는 그대로 두고, 새 조각 중 기존 근거나 앞선 새 조각과 거의 같은 것을 뺀다. True = 새 조각을 남김."""
    if not len(new_texts):
        return np.zeros(0, dtype=bool)
    d = MinHashDeduper(threshold, seed=seed)
    for t in progress(base_texts, total=len(base_texts), desc="기존 근거 서명", unit="조각", disable=len(base_texts) < 1000):
        d.add_if_new(t)
    return np.array([d.add_if_new(t) for t in new_texts], dtype=bool)


def extra_summary(extra: pd.DataFrame, chunks: pd.DataFrame, kept_claim: np.ndarray, kept_new: np.ndarray) -> list[dict]:
    """문서별로 문단 · 조각 · 뺀 이유 · 남은 수 (관리자가 '왜 내 문서가 적게 들어갔지'를 확인할 수 있게)"""
    out = []
    after_claim = chunks.loc[kept_claim, "extra_doc"].to_numpy()
    for doc, part in extra.groupby("document_id", sort=True):
        made = int((chunks["extra_doc"] == doc).sum()) if len(chunks) else 0
        claimed = int((after_claim == doc).sum())
        kept = int(((after_claim == doc) & kept_new).sum()) if len(after_claim) else 0
        out.append({"document_id": int(doc), "source_type": part["source_type"].iat[0],
                    "source": extra_source(part["source_name"].iat[0], part["source_year"].iat[0]),
                    "paragraphs": len(part), "chunks": made, "dropped_no_criterion": made - claimed,
                    "dropped_duplicate": claimed - kept, "evidence": kept})
    return out


def load_base(version: str, smoke: bool) -> tuple[pd.DataFrame, dict]:
    """이미 만든 근거 문서. 원문서 순서(doc_key)를 D- 번호로 두어, 다시 번호를 붙여도 원문서 묶음이 그대로다."""
    path = common.input_file("evidence", "evidence.parquet", version, smoke)
    if not path.exists():
        raise SystemExit(f"{path} 가 없습니다. 기준 근거 문서(--base)를 먼저 만드세요.")
    df = pd.read_parquet(path)
    missing = sorted(set(COLUMNS) - set(df.columns))
    if missing:
        raise SystemExit(f"{path}: 근거 문서 열이 없습니다 {missing}")
    meta_path = path.with_name("meta.json")
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    df = df.assign(doc_key=df["doc_id"]).drop(columns=["evidence_id", "doc_id", "data_version"])
    return df, meta


# ---------------------------------------------------------------- 출처별 읽기
def answer_docs(smoke_n: int, seed: int) -> tuple[pd.DataFrame, dict]:
    """심뇌혈관 7개 질환의 의료진 답변 (본문이 같은 답변은 하나만)"""
    meta = pd.read_parquet(HEALTHQA_ANSWERS, columns=["split", "file", "disease", "intention"])
    meta["answer_key"] = answer_keys(meta)
    found = target_diseases(meta["disease"].dropna().unique())
    missing = sorted(set(CV_DISEASES) - set(found.values()))
    if missing:
        log.warning("헬스케어 데이터에서 못 찾은 질환: %s", missing)
    sub = meta[meta["disease"].isin(found)]
    if smoke_n:
        sub = sub.sample(min(smoke_n, len(sub)), random_state=seed)
    rows = np.sort(sub.index.to_numpy())
    ans = meta.loc[rows].copy()
    ans["text"] = answer_text(read_rows(HEALTHQA_ANSWERS, rows, ["intro", "body", "conclusion"]))
    st = {"answers_target": len(meta[meta["disease"].isin(found)]), "answers_read": len(ans),
          "diseases_found": {v: k for k, v in found.items()}}
    empty, dup = ans["text"].eq(""), ans["text"].duplicated()
    st["answers_dropped_empty"], st["answers_dropped_duplicate"] = int(empty.sum()), int((dup & ~empty).sum())
    ans = ans[~empty & ~dup].reset_index(drop=True)
    ans["group"] = ans["split"] + ":" + ans["file"]  # 같은 질문 파일의 답변 묶음 (검색 제외 단위)
    st["answers_used"] = len(ans)
    return ans, st


def knowledge_docs(data_version: str, terms: tuple[str, ...], smoke_n: int, seed: int) -> tuple[pd.DataFrame, dict]:
    """근거 문단 v1.0 중 대상 질환의 말이 나오는 문단 (문장 목록을 다시 짧게 묶는다)"""
    path = common.input_file("paragraphs", "paragraphs.parquet", data_version, bool(smoke_n))
    p = pd.read_parquet(path, columns=["evidence_id", "doc_id", "source", "text", "sentences"])
    if smoke_n:
        p = p.sample(min(smoke_n, len(p)), random_state=seed)
    hit = mentions(progress(p["text"], total=len(p), desc="심뇌혈관 문단 찾기", unit="문단", disable=len(p) < 1000),
                   terms)
    st = {"knowledge_paragraphs": len(p), "knowledge_paragraphs_target": int(hit.sum())}
    return p[hit].reset_index(drop=True), st


def add_documents(base: pd.DataFrame, extra: pd.DataFrame, chunks: list[dict],
                  has_claim: Callable[[list[str]], Sequence[bool]], threshold: float = 0.9,
                  seed: int = 42) -> tuple[pd.DataFrame, list[dict]]:
    """기존 근거(base) 뒤에 관리자 문서 조각을 붙인다. 기존 근거는 하나도 빼거나 바꾸지 않고, 새 조각만
    판정할 내용이 없거나 기존 · 앞선 새 조각과 거의 같으면 뺀다. (근거 표, 문서별 요약)"""
    chunks_df = pd.DataFrame(chunks, columns=list(dict.fromkeys(
        [*(chunks[0] if chunks else {}), "source_type", "text", "extra_doc"])))
    kept_claim = claim_mask(chunks_df, has_claim)
    kept_new = new_chunks_keep_mask(base["text"].tolist(), chunks_df.loc[kept_claim, "text"].tolist(), threshold, seed)
    summary = extra_summary(extra, chunks_df, kept_claim, kept_new)
    added = chunks_df[kept_claim][kept_new].drop(columns="extra_doc")
    return pd.concat([base, added], ignore_index=True) if len(added) else base.reset_index(drop=True), summary


def split_in_batches(splitter, texts: list[str], batch_size: int, desc: str, unit: str) -> list[list[str]]:
    """문장 분리기에 batch_size개씩 넘기며 진행 막대를 올린다"""
    out: list[list[str]] = []
    bar = progress(total=len(texts), desc=desc, unit=unit, disable=len(texts) < 50)
    for s in range(0, len(texts), batch_size):
        part = texts[s:s + batch_size]
        out.extend(splitter(part))
        bar.update(len(part))
    bar.close()
    return out


def make_claim_check(lexicon_version: str, smoke: bool, synonyms: dict, workers: int):
    """판정할 내용(질환명 · 약물명 · 증상 · 수치)이 있는지. 문장 데이터의 주장 판별 사전이 있으면 그것을 쓴다."""
    lexicon = common.input_file("sentences", "claim_lexicon.json", lexicon_version, smoke)
    if lexicon.exists():
        detector = ClaimDetector.load(lexicon, workers=workers)
    else:
        log.warning("%s 가 없어 답변 질환명으로 주장 판별 사전을 만듭니다", lexicon)
        names = pd.read_parquet(HEALTHQA_ANSWERS, columns=["disease"])["disease"].dropna().unique()
        detector = ClaimDetector(build_disease_terms(names, synonyms)[0], workers=workers)
    return lambda texts: [any(f.values()) for f in detector.detect(texts, desc="주장 판별(Kiwi)")]


def build_from_aihub(a, rules: ParagraphRules, count_tokens, splitter, synonyms: dict, has_claim, st: dict) -> pd.DataFrame:
    """AI Hub 의료진 답변 · 의학지식 · 법정 응급증상 → 판정할 내용이 있고 겹치지 않는 조각"""
    log.info("1/4 심뇌혈관 의료진 답변 읽기")
    ans, st_ans = answer_docs(500 if a.smoke else 0, a.seed)
    st |= st_ans
    log.info("답변 %d건 (대상 %d건) → 문장 나누기 (kss-%s)", len(ans), st["answers_target"], a.kss_backend)
    sents = split_in_batches(splitter, ans["text"].tolist(), a.batch_size, "문장 나누기", "답변")
    info = [{"source_type": SOURCE_ANSWER, "source": f"헬스케어 질의응답/{r.intention}", "disease": r.disease,
             "answer_key": r.answer_key, "group": r.group, "doc_key": r.answer_key}
            for r in ans.itertuples(index=False)]
    rows_ans = chunk_rows(zip(info, sents), count_tokens, rules, "답변 조각 만들기", len(ans))

    rows_kn: list[dict] = []
    if not a.no_knowledge:
        log.info("2/4 의학지식 문단 중 심뇌혈관")
        terms = target_terms(CV_DISEASES, synonyms)
        kn, st_kn = knowledge_docs(a.data_version, terms, 5000 if a.smoke else 0, a.seed)
        st |= st_kn | {"knowledge_terms": len(terms)}
        info = [{"source_type": SOURCE_KNOWLEDGE, "source": src, "disease": None, "answer_key": None,
                 "group": f"kn:{doc}", "doc_key": f"kn:{doc}"} for src, doc in zip(kn["source"], kn["doc_id"])]
        rows_kn = chunk_rows(zip(info, kn["sentences"].map(list)), count_tokens, rules, "의학지식 조각 만들기", len(kn))

    log.info("3/4 판정할 내용이 있는 조각만 남기기 · 중복 제거")
    df = pd.DataFrame(law_rows() + rows_kn + rows_ans)
    keep_claim = claim_mask(df, has_claim)
    st["chunks_before"] = df["source_type"].value_counts().to_dict()
    st["chunks_dropped_no_criterion"] = df.loc[~keep_claim, "source_type"].value_counts().to_dict()
    df = df[keep_claim].reset_index(drop=True)
    keep = minhash_keep_mask(df["text"].tolist(), a.minhash_threshold, seed=a.seed, unit="조각")
    st["chunks_dropped_minhash"] = df.loc[~keep, "source_type"].value_counts().to_dict()
    return df[keep].reset_index(drop=True)


# ---------------------------------------------------------------- 실행
def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data_version", default=common.DATA_VERSION, help="결과 버전 (입력 근거 문단 · 원문 문장도 같은 버전)")
    ap.add_argument("--base", help="재색인: 이 버전의 근거 문서는 그대로 두고 --extra 문서 조각만 더한다 (예: v1.0)")
    ap.add_argument("--extra", nargs="+", type=Path, default=[],
                    help="관리자가 올린 근거 문서 문단 JSONL (mlops_cli.py docs pending 결과, 여러 개 가능)")
    ap.add_argument("--id_block", type=int, help="근거 번호 칸 0~9 (기본: 부 버전 숫자, v1.1 → E-1000000~)")
    ap.add_argument("--max_tokens", type=int, default=EVIDENCE_RULES.max_tokens, help="근거 하나의 토큰 한도")
    ap.add_argument("--minhash_threshold", type=float, default=0.9)
    ap.add_argument("--no_knowledge", action="store_true", help="의학지식 문단을 넣지 않음")
    ap.add_argument("--kss_backend", choices=KSS_BACKENDS, default="fast")
    ap.add_argument("--tokenizer", default="klue/roberta-base")
    ap.add_argument("--workers", type=int, default=0)
    ap.add_argument("--batch_size", type=int, default=512, help="문장 분리기에 한 번에 넘길 답변 · 문단 수")
    ap.add_argument("--smoke", action="store_true", help="동작 확인: 답변 500건 · 의학지식 문단 5천 개 중 해당분")
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()
    if a.base and not a.extra:
        ap.error("--base에는 더할 문서 --extra가 필요합니다")
    if a.base and a.base == a.data_version:
        ap.error("--base와 --data_version이 같으면 기존 근거 문서를 덮어씁니다. 새 버전을 주세요 (예: v1.1)")
    try:
        id_block = a.id_block if a.id_block is not None else id_block_for(a.data_version)
        extra = read_extra(a.extra)
    except (ValueError, OSError) as e:
        ap.error(str(e))
    rules = ParagraphRules(a.max_tokens, EVIDENCE_RULES.min_chars, EVIDENCE_RULES.max_chars, 0,
                           EVIDENCE_RULES.min_paragraph_chars)
    t0 = time.time()
    count_tokens = make_token_counter(a.tokenizer)
    synonyms = load_collector_synonyms()
    splitter = make_splitter("kss", a.workers, a.kss_backend)
    has_claim = make_claim_check(a.base or a.data_version, a.smoke, synonyms, a.workers)
    st: dict = {"diseases": list(CV_DISEASES)}

    if a.base:
        log.info("1/4 기준 근거 문서 %s 읽기", a.base)
        df, base_meta = load_base(a.base, a.smoke)
        base_block = int(base_meta.get("id_block", 0))
        if base_block == id_block:
            ap.error(f"기준 {a.base}와 같은 번호 칸({id_block})이라 서버에서 근거 번호가 겹칩니다. --id_block을 바꾸세요")
        st |= {"base": a.base, "base_evidence": len(df), "base_id_block": base_block}
        log.info("기존 근거 %d개 (번호 칸 %d)", len(df), base_block)
    else:
        df = build_from_aihub(a, rules, count_tokens, splitter, synonyms, has_claim, st)

    if len(extra):
        log.info("%s 관리자 문서 %d개 · 문단 %d개 → 문장 나누기 · 조각", "2/4" if a.base else "+",
                 extra["document_id"].nunique(), len(extra))
        info = [{"source_type": r.source_type, "source": extra_source(r.source_name, r.source_year), "disease": None,
                 "answer_key": None, "group": f"doc:{r.document_id}", "doc_key": f"doc:{r.document_id}",
                 "extra_doc": int(r.document_id)} for r in extra.itertuples(index=False)]
        sents = split_in_batches(splitter, extra["text"].tolist(), a.batch_size, "문장 나누기", "문단")
        chunks = chunk_rows(zip(info, sents), count_tokens, rules, "관리자 문서 조각 만들기", len(extra))
        if a.base:
            log.info("3/4 새 조각 중 판정할 내용이 있고 기존 근거와 겹치지 않는 것만 남기기")
        df, docs = add_documents(df, extra, chunks, has_claim, a.minhash_threshold, a.seed)
        st["extra_files"] = [p.name for p in a.extra]
        st["extra_documents"] = docs
        for d in docs:
            if d["evidence"] == 0:
                log.warning("문서 %d '%s': 남은 근거가 없습니다 (조각 %d · 판정 내용 없음 %d · 중복 %d)",
                            d["document_id"], d["source"], d["chunks"], d["dropped_no_criterion"],
                            d["dropped_duplicate"])

    log.info("4/4 번호 붙이기 · 저장")
    try:
        df = assign_ids(df, id_block)
    except ValueError as e:
        raise SystemExit(str(e)) from None
    need = df["n_tokens"].isna() if "n_tokens" in df else pd.Series(True, index=df.index)
    if need.any():
        n_tok = pd.Series(count_tokens(df.loc[need, "text"].tolist()), index=df.index[need])
        df["n_tokens"] = df.get("n_tokens", pd.Series(np.nan, index=df.index)).fillna(n_tok)
    df["n_tokens"] = df["n_tokens"].astype(int)
    df["data_version"] = a.data_version
    df = df[COLUMNS]
    out = common.data_path("evidence", common.output_version(a.data_version, a.smoke))
    write_parquet(df, out / "evidence.parquet")
    st |= {
        "dataset": "심뇌혈관 근거 문서", "data_version": a.data_version,
        "args": {k: [str(p) for p in v] if k == "extra" else v for k, v in vars(a).items()},
        "rules": {"max_tokens": rules.max_tokens, "min_chars": rules.min_chars, "max_chars": rules.max_chars,
                  "overlap_sentences": 0, "min_paragraph_chars": rules.min_paragraph_chars},
        "law_source": LAW_SPEC, "id_block": id_block,
        "id_range": [df["evidence_id"].iat[0], df["evidence_id"].iat[-1]] if len(df) else [],
        "evidence": len(df), "by_source": df["source_type"].value_counts().to_dict(),
        "by_disease": df["disease"].value_counts().to_dict(), "docs": int(df["doc_id"].nunique()),
        "tokens": _pct(df["n_tokens"]), "chars": _pct(df["n_chars"]),
        "over_max_tokens": int((df["n_tokens"] > rules.max_tokens).sum()), "seconds": round(time.time() - t0, 1),
    }
    write_json(out / "meta.json", st)
    if not a.base:   # 데이터셋 통계(숫자만)는 AI Hub에서 처음부터 만든 근거 문서일 때만 바꾼다
        write_json(common.STATS_DIR / ("stats_m2_evidence_smoke.json" if a.smoke else "stats_m2_evidence.json"), st)
    log.info("근거 %d개 %s (번호 %s) → %s (%.0f초)", len(df), st["by_source"],
             " ~ ".join(st["id_range"]), out, st["seconds"])


if __name__ == "__main__":
    main()
