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

실행 (저장소 루트에서)
  python ai/training/m2/build_evidence.py --smoke    # 동작 확인: 답변 500건 · 의학지식 문단 일부 (결과는 v1.0-smoke/)
  python ai/training/m2/build_evidence.py            # 전체
입력: data/interim/healthqa_answers.parquet, data/m2/paragraphs/v1.0/paragraphs.parquet,
      data/m2/sentences/v1.0/claim_lexicon.json (있으면 같은 주장 판별 사전을 씀)
출력: data/m2/evidence/{버전}/evidence.parquet (원문 포함, 커밋 금지) · meta.json, data/stats/stats_m2_evidence.json (숫자만)
"""
from __future__ import annotations

import argparse
import time
from collections.abc import Iterable

import numpy as np
import pandas as pd

import common
from common import get_logger, progress, write_json, write_parquet
from select_claims import (HEALTHQA_ANSWERS, ClaimDetector, answer_keys, answer_text, build_disease_terms,
                           disease_aliases, load_collector_synonyms, read_rows, squash)
from split_paragraphs import (KSS_BACKENDS, ParagraphRules, _pct, make_splitter, make_token_counter,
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


def assign_ids(df: pd.DataFrame) -> pd.DataFrame:
    """E- 번호는 조각 순서대로, D- 번호는 원문서(doc_key)마다 처음 나온 순서대로"""
    df = df.reset_index(drop=True)
    doc_no = {k: i for i, k in enumerate(dict.fromkeys(df["doc_key"]))}
    df.insert(0, "evidence_id", [common.evidence_id(i) for i in range(len(df))])
    df.insert(1, "doc_id", [common.doc_id(doc_no[k]) for k in df["doc_key"]])
    return df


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


# ---------------------------------------------------------------- 실행
def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data_version", default=common.DATA_VERSION, help="결과 버전 (입력 근거 문단 · 원문 문장도 같은 버전)")
    ap.add_argument("--max_tokens", type=int, default=EVIDENCE_RULES.max_tokens, help="근거 하나의 토큰 한도")
    ap.add_argument("--minhash_threshold", type=float, default=0.9)
    ap.add_argument("--no_knowledge", action="store_true", help="의학지식 문단을 넣지 않음")
    ap.add_argument("--kss_backend", choices=KSS_BACKENDS, default="fast")
    ap.add_argument("--tokenizer", default="klue/roberta-base")
    ap.add_argument("--workers", type=int, default=0)
    ap.add_argument("--batch_size", type=int, default=512, help="문장 분리기에 한 번에 넘길 답변 수")
    ap.add_argument("--smoke", action="store_true", help="동작 확인: 답변 500건 · 의학지식 문단 5천 개 중 해당분")
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()
    rules = ParagraphRules(a.max_tokens, EVIDENCE_RULES.min_chars, EVIDENCE_RULES.max_chars, 0,
                           EVIDENCE_RULES.min_paragraph_chars)
    t0 = time.time()
    count_tokens = make_token_counter(a.tokenizer)
    synonyms = load_collector_synonyms()
    st: dict = {"diseases": list(CV_DISEASES)}

    log.info("1/4 심뇌혈관 의료진 답변 읽기")
    ans, st_ans = answer_docs(500 if a.smoke else 0, a.seed)
    st |= st_ans
    log.info("답변 %d건 (대상 %d건) → 문장 나누기 (kss-%s)", len(ans), st["answers_target"], a.kss_backend)
    splitter = make_splitter("kss", a.workers, a.kss_backend)
    sents: list[list[str]] = []
    bar = progress(total=len(ans), desc="문장 나누기", unit="답변", disable=len(ans) < 50)
    for s in range(0, len(ans), a.batch_size):
        part = ans["text"].iloc[s:s + a.batch_size].tolist()
        sents.extend(splitter(part))
        bar.update(len(part))
    bar.close()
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
    lexicon = common.input_file("sentences", "claim_lexicon.json", a.data_version, a.smoke)
    if lexicon.exists():
        detector = ClaimDetector.load(lexicon, workers=a.workers)
    else:
        names = pd.read_parquet(HEALTHQA_ANSWERS, columns=["disease"])["disease"].dropna().unique()
        detector = ClaimDetector(build_disease_terms(names, synonyms)[0], workers=a.workers)
    found = detector.detect(df["text"].tolist(), desc="주장 판별(Kiwi)")
    has_claim = np.array([any(f.values()) for f in found], dtype=bool) | df["source_type"].eq(SOURCE_LAW).to_numpy()
    st["chunks_before"] = df["source_type"].value_counts().to_dict()
    st["chunks_dropped_no_criterion"] = df.loc[~has_claim, "source_type"].value_counts().to_dict()
    df = df[has_claim].reset_index(drop=True)
    keep = minhash_keep_mask(df["text"].tolist(), a.minhash_threshold, seed=a.seed, unit="조각")
    st["chunks_dropped_minhash"] = df.loc[~keep, "source_type"].value_counts().to_dict()
    df = df[keep]

    log.info("4/4 번호 붙이기 · 저장")
    df = assign_ids(df)
    df["n_tokens"] = count_tokens(df["text"].tolist())
    df["data_version"] = a.data_version
    df = df[COLUMNS]
    out = common.data_path("evidence", common.output_version(a.data_version, a.smoke))
    write_parquet(df, out / "evidence.parquet")
    st |= {
        "dataset": "심뇌혈관 근거 문서", "data_version": a.data_version, "args": vars(a),
        "rules": {"max_tokens": rules.max_tokens, "min_chars": rules.min_chars, "max_chars": rules.max_chars,
                  "overlap_sentences": 0, "min_paragraph_chars": rules.min_paragraph_chars},
        "law_source": LAW_SPEC, "evidence": len(df), "by_source": df["source_type"].value_counts().to_dict(),
        "by_disease": df["disease"].value_counts().to_dict(), "docs": int(df["doc_id"].nunique()),
        "tokens": _pct(df["n_tokens"]), "chars": _pct(df["n_chars"]),
        "over_max_tokens": int((df["n_tokens"] > rules.max_tokens).sum()), "seconds": round(time.time() - t0, 1),
    }
    write_json(out / "meta.json", st)
    write_json(common.STATS_DIR / ("stats_m2_evidence_smoke.json" if a.smoke else "stats_m2_evidence.json"), st)
    log.info("근거 %d개 %s → %s (%.0f초)", len(df), st["by_source"], out, st["seconds"])


if __name__ == "__main__":
    main()
