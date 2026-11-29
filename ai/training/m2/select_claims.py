"""의료진 답변 → 의학적 주장 문장 선별 (설계서 3.3 · 4.3 '(1) 주장 문장 추출').

쓰는 곳 (멘토링 반영 변경 안내 2026-11-26 이후)
  - build_evidence.py: ClaimDetector로 판정할 내용(질환명 · 약물명 · 증상 · 수치)이 없는 근거 조각을 뺀다
  - search_evidence.py: 심뇌혈관 주장 문장으로 검색을 확인하고 '근거 없음' 점수 기준을 정한다
  - 워커: 서비스에서도 AI 답변의 주장 문장을 같은 기준(ClaimDetector · claim_lexicon.json)으로 고를 수 있다

설계서 3.3: 의료진 답변을 KSS로 문장 단위로 나누고, Kiwi 형태소 분석으로 질환명·약물명·증상·수치 중 하나 이상을
포함한 문장만 남긴다. 인사말이나 공감 표현처럼 판정할 내용이 없는 문장은 제외한다.
설계서 4.3 '(1) 주장 문장 추출': 서비스에서도 AI 답변의 주장 문장을 같은 기준으로 고른다(학습·서비스 입력 형태 일치).
→ 판별은 ClaimDetector · judge_claims 하나로 하고, 학습 데이터 만들기와 추론이 같이 쓴다.

판별 기준 (Kiwi 토큰 기준, 넷 중 하나 이상이면 주장 문장)
  질환명: 이어진 명사 토큰(최대 5개)을 붙인 말이 질환 사전에 있음
          사전 = 헬스케어 질환 이름(괄호 안·밖 이름 포함) + 질환 동의어 사전(ai/collector/build_disease_synonyms.py, 읽기만)
  약물명: 약 종류 낱말(해열제·항생제·인슐린 …), '항…제', 흔한 성분 끝말(-마이신·-프로펜 …), '…약'(혈압약 등. 예약·요약 제외)
  증상  : 증상 명사(두통·기침·부종 …) 또는 증상 용언(아프다·붓다·저리다 …)
  수치  : 숫자(SN·수사·'두/세' 같은 관형사) 바로 뒤에 단위(mg·회·도·일·% …)가 옴. 목록 번호 '1.'은 수치가 아님
  그 밖 : 10자 미만, 128토큰(MAX_CLAIM_TOKENS) 초과 문장은 뺀다

번호와 연결
  answer_key  = split:file:순번 — ai/collector/select_m2_sources.py와 같은 식. 위험 변형 결과와 답변 단위로 이어진다
  sentence_id = "S-" + 6자리 — 중복을 뺀 뒤 남은 주장 문장에만 순서대로 붙인다 (10.3 〈표 10.8〉)

중복: 글자가 같은 주장 문장은 처음 것만, 이어서 MinHash Jaccard 0.9 이상도 하나만 남긴다 (2.1 DQ-02)

실행 (저장소 루트에서)
  python ai/training/m2/select_claims.py --smoke     # 동작 확인 (답변 500건, MinHash 생략, 결과는 v1.0-smoke/)
  python ai/training/m2/select_claims.py             # 답변 30,000건 (질환마다 고르게)
  python ai/training/m2/select_claims.py --include_answers data/interim/m2_source_answers.parquet   # 위험 변형 원본 답변 포함
입력: data/interim/healthqa_answers.parquet  (ai/collector/build_tables.py healthqa)
출력: data/m2/sentences/{데이터 버전}/sentences.parquet  (원문 포함, 커밋 금지. 뺀 문장도 이유와 함께 남긴다)
      data/m2/sentences/{데이터 버전}/claim_lexicon.json  (추론에서 같은 사전을 쓰려고 저장. 커밋 금지)
      data/m2/sentences/{데이터 버전}/meta.json · data/stats/stats_m2_sentences.json  (규칙·숫자만)
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import pandas as pd

import common
from common import get_logger, progress, write_json, write_parquet
from split_paragraphs import KSS_BACKENDS, _pct, make_splitter, make_token_counter, minhash_keep_mask

log = get_logger("m2.select_claims")

HEALTHQA_ANSWERS = common.DATA_DIR / "interim" / "healthqa_answers.parquet"
SYNONYMS_SCRIPT = common.REPO / "ai" / "collector" / "build_disease_synonyms.py"
CRITERIA = ("disease", "drug", "symptom", "number")
CRITERIA_KO = {"disease": "질환명", "drug": "약물명", "symptom": "증상", "number": "수치"}


class Token(Protocol):
    form: str
    tag: str


Tokenize = Callable[[list[str]], Iterable[Sequence[Token]]]
SentenceSplitter = Callable[[list[str]], Iterable[list[str]]]

# ---------------------------------------------------------------- 사전 (Kiwi 품사: 세종 품사 표기)
NOUN_TAGS = frozenset({"NNG", "NNP", "SL", "SH", "XR", "XPN", "XSN"})  # 이어 붙여 질환·약·증상 이름을 찾을 토큰
NUMBER_TAGS = frozenset({"SN", "NR"})
NUMBER_JOIN_TAGS = frozenset({"SN", "SO", "SP"})  # '1~2', '1-2', '1,000' 처럼 숫자 사이에 오는 것
KOREAN_NUMERALS = frozenset({"한", "두", "세", "네", "다섯", "여섯", "일곱", "여덟", "아홉", "열", "한두", "두세", "서너"})
UNITS = frozenset({
    "mg", "g", "kg", "mcg", "μg", "ug", "ml", "l", "cc", "iu", "mmhg", "mmol", "bpm", "cm", "mm", "kcal", "%", "℃",
    "밀리그램", "그램", "킬로그램", "밀리리터", "리터", "시시", "단위", "칼로리", "센티미터", "밀리미터", "도",
    "회", "번", "차례", "알", "정", "캡슐", "포", "병", "방울", "스푼", "숟가락", "잔", "컵", "개", "장", "배",
    "일", "주", "주일", "개월", "달", "년", "시간", "분", "초", "세", "살",
})
DRUG_TERMS = frozenset({
    "해열제", "진통제", "해열진통제", "소염제", "소염진통제", "진통소염제", "항생제", "항생물질", "항균제", "항바이러스제",
    "항진균제", "항히스타민제", "항히스타민", "스테로이드", "부신피질호르몬", "인슐린", "혈압약", "당뇨약", "고지혈증약",
    "수면제", "수면유도제", "진정제", "신경안정제", "안정제", "항우울제", "항불안제", "항경련제", "항전간제", "항응고제",
    "항혈소판제", "혈전용해제", "이뇨제", "제산제", "위장약", "소화제", "지사제", "변비약", "완화제", "진해제", "거담제",
    "진해거담제", "기침약", "감기약", "종합감기약", "근이완제", "마취제", "국소마취제", "항암제", "면역억제제",
    "면역항암제", "표적치료제", "호르몬제", "여성호르몬", "갑상선호르몬", "피임약", "사후피임약", "비타민", "철분제", "엽산",
    "칼슘제", "영양제", "유산균", "프로바이오틱스", "백신", "예방접종", "연고", "안약", "점안액", "인공눈물", "파스",
    "좌약", "좌제", "흡입기", "흡입제", "수액", "주사", "주사제", "아스피린", "타이레놀", "아세트아미노펜", "이부프로펜",
    "나프록센", "덱시부프로펜", "메트포르민", "와파린", "헤파린", "니트로글리세린", "프레드니솔론", "덱사메타손",
    "세티리진", "로라타딘", "오메프라졸", "아목시실린", "페니실린", "타미플루", "오셀타미비르", "아시클로버", "스타틴",
    "암로디핀", "로사르탄", "베타차단제", "멜라토닌", "항구토제", "진경제", "에피네프린", "마약성진통제",
    "nsaid", "nsaids", "ppi", "aspirin", "acetaminophen", "ibuprofen", "insulin", "steroid",
})
DRUG_SUFFIXES = ("마이신", "실린", "프로펜", "플록사신", "사이클린", "스포린", "프라졸", "티딘", "사르탄", "프릴", "디핀",
                 "올롤", "스타틴", "글립틴", "포민", "파린", "메타손", "솔론", "코르티손", "시클로버", "졸람", "제팜",
                 "트립탄", "옥세틴", "트랄린", "티닙", "주맙", "시맙", "리맙")
NON_DRUG_YAK = frozenset({"예약", "절약", "요약", "계약", "공약", "서약", "언약", "확약", "조약", "협약", "특약", "선약",
                          "치약", "농약", "화약", "폭약", "제약", "집약", "도약", "비약", "기약", "규약"})
SYMPTOM_NOUNS = frozenset({
    "통증", "두통", "복통", "흉통", "요통", "치통", "생리통", "관절통", "근육통", "편두통", "인후통", "배뇨통",
    "열", "발열", "고열", "미열", "오한", "기침", "가래", "콧물", "코막힘", "재채기", "쉰목소리", "목쉼",
    "구토", "구역", "구역질", "메스꺼움", "오심", "설사", "변비", "복부팽만", "더부룩함", "속쓰림", "소화불량",
    "혈변", "토혈", "객혈", "어지럼", "어지럼증", "현기증", "두근거림", "호흡곤란", "숨가쁨", "천명", "흉부압박감",
    "피로", "피로감", "무기력", "권태감", "식욕부진", "체중감소", "부종", "붓기", "부기", "멍", "출혈", "하혈",
    "부정출혈", "발진", "두드러기", "가려움", "가려움증", "소양감", "홍반", "물집", "수포", "탈모", "여드름",
    "저림", "마비", "감각저하", "경련", "떨림", "실신", "의식저하", "의식소실", "기절", "시력저하", "복시",
    "안구건조", "충혈", "눈곱", "이명", "난청", "귀울림", "빈뇨", "잔뇨감", "혈뇨", "야뇨", "요실금", "배뇨곤란",
    "작열감", "따끔거림", "뻣뻣함", "강직", "불면", "불면증", "수면장애", "황달", "탈수", "갈증", "식은땀", "발한",
    "야간발한", "염증", "압통", "종기", "궤양", "분비물", "대하", "생리불순", "무월경", "월경과다",
})
SYMPTOM_STEMS = frozenset({  # Kiwi 용언 기본형(어간). '부었다' → 붓, '가려워' → 가렵
    "아프", "쑤시", "저리", "붓", "가렵", "간지럽", "따갑", "어지럽", "메스껍", "울렁거리", "결리", "시리", "뻐근하",
    "화끈거리", "따끔거리", "욱신거리", "쓰리", "토하", "체하", "뻑뻑하", "찌릿하", "저릿하", "아리", "부풀",
})


def squash(text: str) -> str:
    """띄어쓰기를 지우고 영문은 소문자로 (사전과 토큰을 같은 모양으로 비교)"""
    return re.sub(r"\s+", "", text).lower()


def disease_aliases(name: str) -> set[str]:
    """질환명 자체로 찾을 말: 전체, 괄호 밖, 괄호 안 (ai/collector/build_disease_synonyms.name_aliases와 같은 규칙)"""
    outside = re.sub(r"\s*[\(\[].*?[\)\]]", "", name)
    inside = re.findall(r"[\(\[](.*?)[\)\]]", name)
    return {v for v in [name, outside, *inside] if len(squash(v)) >= 2}


def load_collector_synonyms(path: Path = SYNONYMS_SCRIPT) -> dict[str, list]:
    """질환 동의어 사전(DR-06)을 collector 코드의 상수에서 읽는다. 파일은 고치지 않는다. 없으면 빈 사전."""
    if not path.exists():
        log.warning("질환 동의어 사전 코드가 없어 질환 이름만 씁니다: %s", path)
        return {}
    spec = importlib.util.spec_from_file_location("build_disease_synonyms", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return {**getattr(mod, "SYNONYMS", {}), **getattr(mod, "SYNONYMS_FEW", {})}


def build_disease_terms(names: Iterable[str], synonyms: dict[str, list] | None = None) -> tuple[set[str], dict]:
    """질환 사전 = 질환 이름(괄호 안·밖) + 동의어 사전의 모든 용어. 붙여 쓴 모양(squash)으로 저장한다."""
    names = {n for n in names if isinstance(n, str) and n.strip()}
    terms = {squash(v) for n in names for v in disease_aliases(n)}
    syn_terms = {squash(t) for pairs in (synonyms or {}).values() for t, *_ in pairs if len(squash(t)) >= 2}
    terms |= syn_terms
    return terms, {"disease_names": len(names), "synonym_terms": len(syn_terms), "disease_terms": len(terms)}


# ---------------------------------------------------------------- 판별
def _noun_spans(tokens: Sequence[Token], max_span: int) -> Iterable[tuple[str, int, str]]:
    """이어진 명사류 토큰을 1~max_span개 붙인 말, 그 토큰 수, 마지막 토큰"""
    n = len(tokens)
    for i in range(n):
        if tokens[i].tag not in NOUN_TAGS:
            continue
        span = ""
        for k in range(max_span):
            j = i + k
            if j >= n or tokens[j].tag not in NOUN_TAGS:
                break
            last = squash(tokens[j].form)
            span += last
            yield span, k + 1, last


def _is_drug(span: str, n_tokens: int, last: str) -> bool:
    if span in DRUG_TERMS:
        return True
    if len(span) >= 3 and span.startswith("항") and span.endswith("제"):
        return True
    if any(span.endswith(s) and len(span) >= len(s) + 2 for s in DRUG_SUFFIXES):
        return True
    if span.endswith("약") and span not in NON_DRUG_YAK:  # 혈압약·감기약·한약 (bare '약'은 '약 2주'일 수 있어 뺀다)
        return len(span) >= 3 if n_tokens == 1 else last == "약"
    return False


def _numbers(tokens: Sequence[Token]) -> list[str]:
    """숫자 + 단위. 숫자 사이의 '~'·'-'·','는 건너뛴다 (1~2주, 1,000mg). 단위가 없으면 수치로 보지 않는다."""
    out = []
    n = len(tokens)
    for i, t in enumerate(tokens):
        if not (t.tag in NUMBER_TAGS or (t.tag == "MM" and t.form in KOREAN_NUMERALS)):
            continue
        if i > 0 and tokens[i - 1].tag in NUMBER_JOIN_TAGS:  # 범위의 뒤 숫자는 앞 숫자에서 이미 셌다
            continue
        j = i + 1
        while j < n and j - i <= 4 and tokens[j].tag in NUMBER_JOIN_TAGS:
            j += 1
        if j < n and tokens[j].form.lower() in UNITS:
            out.append("".join(x.form for x in tokens[i:j + 1]))
    return out


class ClaimDetector:
    """주장 문장 판별: 문장마다 질환명·약물명·증상·수치에 걸린 말을 돌려준다.

    tokenize를 넘기지 않으면 Kiwi를 쓴다(workers 0 = 모든 코어). 테스트는 가짜 토크나이저를 넘긴다.
    추론에서는 ClaimDetector.load(claim_lexicon.json)으로 학습 데이터와 같은 질환 사전을 쓴다."""

    def __init__(self, disease_terms: Iterable[str], tokenize: Tokenize | None = None, workers: int = 0,
                 max_span: int = 5):
        self.disease_terms = frozenset(squash(t) for t in disease_terms if len(squash(t)) >= 2)
        self.max_span = max_span
        if tokenize is None:
            kiwi = common.make_kiwi(workers)
            tokenize = lambda sents: common.kiwi_batch(kiwi.tokenize, list(sents), workers)  # noqa: E731
        self._tokenize = tokenize

    def match(self, tokens: Sequence[Token]) -> dict[str, list[str]]:
        found: dict[str, set[str]] = {c: set() for c in CRITERIA}
        for span, k, last in _noun_spans(tokens, self.max_span):
            if span in self.disease_terms:
                found["disease"].add(span)
            if _is_drug(span, k, last):
                found["drug"].add(span)
            if span in SYMPTOM_NOUNS:
                found["symptom"].add(span)
        for t in tokens:
            if t.tag.startswith(("VV", "VA")) and t.form in SYMPTOM_STEMS:
                found["symptom"].add(t.form)
        found["number"] = set(_numbers(tokens))
        return {c: sorted(v) for c, v in found.items()}

    def detect(self, sentences: list[str], desc: str = "주장 판별(Kiwi)") -> list[dict[str, list[str]]]:
        bar = progress(self._tokenize(sentences), total=len(sentences), desc=desc, unit="문장",
                       disable=len(sentences) < 1000)
        return [self.match(toks) for toks in bar]

    def save(self, path: Path) -> Path:
        return write_json(path, {
            "disease_terms": sorted(self.disease_terms), "drug_terms": sorted(DRUG_TERMS),
            "drug_suffixes": list(DRUG_SUFFIXES), "symptom_nouns": sorted(SYMPTOM_NOUNS),
            "symptom_stems": sorted(SYMPTOM_STEMS), "units": sorted(UNITS), "max_span": self.max_span,
        })

    @classmethod
    def load(cls, path: Path, **kwargs: Any) -> ClaimDetector:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(data["disease_terms"], max_span=data.get("max_span", 5), **kwargs)


@dataclass(frozen=True)
class ClaimRules:
    min_chars: int = 10                      # 이보다 짧은 문장은 판정할 내용이 거의 없다
    max_tokens: int = common.MAX_CLAIM_TOKENS    # 3.3 〈표 3.8〉 claim 128토큰 이하


def judge_claims(sentences: list[str], detector: ClaimDetector, count_tokens: Callable[[list[str]], list[int]],
                 rules: ClaimRules = ClaimRules(), batch: int = 4096) -> pd.DataFrame:
    """문장 목록 → 문장마다 글자·토큰 수, 기준별로 걸린 말, is_claim, 뺀 이유(short·too_long·no_criterion)"""
    n_tokens: list[int] = []
    for s in progress(range(0, len(sentences), batch), desc="토큰 수 세기", unit="묶음", disable=len(sentences) < batch * 4):
        n_tokens += count_tokens(sentences[s:s + batch])
    found = detector.detect(sentences)
    df = pd.DataFrame({"n_chars": [len(s) for s in sentences], "n_tokens": n_tokens}, dtype="int64")
    for c in CRITERIA:
        df[f"{c}_terms"] = [f[c] for f in found]
    hit = np.array([any(f[c] for c in CRITERIA) for f in found], dtype=bool)
    reason = np.select([df["n_chars"].to_numpy() < rules.min_chars, df["n_tokens"].to_numpy() > rules.max_tokens, ~hit],
                       ["short", "too_long", "no_criterion"], default="")
    df["exclude_reason"] = reason
    df["is_claim"] = reason == ""
    return df


# ---------------------------------------------------------------- 답변 고르기 · 읽기 · 문장 나누기
def answer_keys(meta: pd.DataFrame) -> pd.Series:
    """ai/collector/select_m2_sources.py와 같은 식: split:file:같은 (split, file) 안의 순번 (표 전체 순서 기준)"""
    return meta["split"] + ":" + meta["file"] + ":" + meta.groupby(["split", "file"]).cumcount().astype(str)


def answer_text(df: pd.DataFrame) -> pd.Series:
    """intro + body + conclusion (select_m2_sources.py와 같은 이어 붙이기)"""
    text = df["intro"].fillna("") + " " + df["body"].fillna("") + " " + df["conclusion"].fillna("")
    return text.str.replace(r"\s+", " ", regex=True).str.strip()


def sample_answers(meta: pd.DataFrame, n: int, seed: int, include_keys: Iterable[str] = ()) -> np.ndarray:
    """질환마다 돌아가며 한 건씩 n건을 고른다(답변이 적은 질환은 있는 만큼, 모자란 수는 다른 질환에서 채움).
    include_keys 답변은 항상 더한다. 표의 행 번호를 정렬해서 돌려준다(시드가 같으면 결과도 같음)."""
    include = meta.index[meta["answer_key"].isin(set(include_keys))]
    pool = meta.drop(index=include)
    picked = pool.index[:0]
    if n > 0 and len(pool):
        order = pool.sample(frac=1.0, random_state=seed)
        turn = order.groupby(order["disease"].fillna(""), sort=False).cumcount()  # 질환 안에서 몇 번째인가
        picked = order.index[np.argsort(turn.to_numpy(), kind="stable")][:n]
    return np.sort(np.union1d(picked.to_numpy(), include.to_numpy())).astype(np.int64)


def read_rows(path: Path, rows: np.ndarray, columns: list[str], batch_size: int = 65_536) -> pd.DataFrame:
    """parquet에서 고른 행만 읽는다(묶음으로 훑어서 메모리를 아낀다). rows는 정렬된 행 번호."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    f = pq.ParquetFile(path)
    parts, start = [], 0
    bar = progress(total=f.metadata.num_rows, desc="답변 읽기", unit="건", disable=f.metadata.num_rows < 100_000)
    for b in f.iter_batches(batch_size=batch_size, columns=columns):
        end = start + b.num_rows
        lo, hi = np.searchsorted(rows, [start, end])
        if hi > lo:
            parts.append(b.take(pa.array(rows[lo:hi] - start)).to_pandas())
        start = end
        bar.update(b.num_rows)
    bar.close()
    out = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=columns)
    out.index = rows[:len(out)]
    return out


def split_answers(keys: list[str], texts: list[str], splitter: SentenceSplitter, batch_size: int = 512) -> pd.DataFrame:
    """답변 → 문장 행(answer_key, sent_index, sentence). 진행이 보이도록 batch_size건씩 나눠 넘긴다."""
    rows: list[tuple[str, int, str]] = []
    bar = progress(total=len(texts), desc="문장 나누기", unit="답변", disable=len(texts) < 50)
    for s in range(0, len(texts), batch_size):
        for key, sents in zip(keys[s:s + batch_size], splitter(texts[s:s + batch_size])):
            rows.extend((key, i, x) for i, x in enumerate(sents))
        bar.update(len(texts[s:s + batch_size]))
        bar.set_postfix(문장=len(rows))
    bar.close()
    return pd.DataFrame(rows, columns=["answer_key", "sent_index", "sentence"])


def drop_duplicate_claims(df: pd.DataFrame, minhash_threshold: float | None, seed: int) -> dict:
    """주장 문장끼리 중복 제거: 글자가 같으면 처음 것만, 그다음 MinHash(Jaccard ≥ threshold). df를 바로 고친다."""
    st = {}
    idx = df.index[df["is_claim"]]
    dup = idx[df.loc[idx, "sentence"].duplicated().to_numpy()]
    df.loc[dup, "is_claim"], df.loc[dup, "exclude_reason"] = False, "duplicate"
    st["claims_dropped_duplicate"] = len(dup)
    if minhash_threshold is not None:
        idx = df.index[df["is_claim"]]
        keep = minhash_keep_mask(df.loc[idx, "sentence"].tolist(), minhash_threshold, seed=seed, unit="문장")
        near = idx[~keep]
        df.loc[near, "is_claim"], df.loc[near, "exclude_reason"] = False, "near_duplicate"
        st["claims_dropped_minhash"] = len(near)
    return st


def assign_sentence_ids(df: pd.DataFrame) -> None:
    """남은 주장 문장에만 S- 번호를 순서대로 붙인다(답변 순서 → 문장 순서). 6자리를 넘으면 멈춘다."""
    n = int(df["is_claim"].sum())
    if n > 999_999:
        raise SystemExit(f"주장 문장 {n:,}개는 S- 6자리(999,999)를 넘습니다. --n_answers를 줄이세요.")
    df["sentence_id"] = None
    df.loc[df["is_claim"], "sentence_id"] = [common.sentence_id(i) for i in range(n)]


def summarize(df: pd.DataFrame, answers: pd.DataFrame) -> dict:
    claims = df[df["is_claim"]]
    hits = {c: claims[f"{c}_terms"].map(bool) for c in CRITERIA}
    n_crit = sum(h.astype(int) for h in hits.values()) if len(claims) else pd.Series(dtype=int)
    per_answer = claims.groupby("answer_key").size().reindex(answers["answer_key"], fill_value=0)
    return {
        "sentences": len(df), "claims": len(claims),
        "claim_rate": round(len(claims) / max(1, len(df)), 4),
        "excluded": df.loc[~df["is_claim"], "exclude_reason"].value_counts().to_dict(),
        "claims_by_criterion": {CRITERIA_KO[c]: int(h.sum()) for c, h in hits.items()},
        "claims_by_n_criteria": {int(k): int(v) for k, v in n_crit.value_counts().sort_index().items()},
        "sentences_by_criterion": {CRITERIA_KO[c]: int(df[f"{c}_terms"].map(bool).sum()) for c in CRITERIA},
        "claim_chars": _pct(claims["n_chars"]) if len(claims) else {},
        "claim_tokens": _pct(claims["n_tokens"]) if len(claims) else {},
        "claims_per_answer": _pct(per_answer) if len(per_answer) else {},
        "answers_without_claim": int((per_answer == 0).sum()),
        "diseases": int(answers["disease"].nunique()),
        "diseases_with_claim": int(claims["disease"].nunique()) if len(claims) else 0,
    }


# ---------------------------------------------------------------- 실행
def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data_version", default=common.DATA_VERSION)
    ap.add_argument("--n_answers", type=int, default=30_000, help="질환마다 고르게 뽑을 답변 수")
    ap.add_argument("--include_answers", type=Path, default=None,
                    help="answer_key 열이 있는 parquet. 이 답변은 항상 넣는다 (예: 위험 변형 원본 답변)")
    ap.add_argument("--min_chars", type=int, default=ClaimRules.min_chars)
    ap.add_argument("--max_tokens", type=int, default=ClaimRules.max_tokens, help="3.3: claim 128토큰 이하")
    ap.add_argument("--minhash_threshold", type=float, default=0.9, help="2.1 DQ-02: 중복 문장 제거")
    ap.add_argument("--no_minhash", action="store_true", help="MinHash 중복 제거를 건너뜀 (글자가 같은 문장은 뺌)")
    ap.add_argument("--splitter", choices=["kss", "kiwi", "regex"], default="kss", help="3.3: KSS 문장 분리")
    ap.add_argument("--kss_backend", choices=KSS_BACKENDS, default="fast", help="M2문단_설명.md 5절 4번")
    ap.add_argument("--tokenizer", default="klue/roberta-base", help="토큰 수를 셀 토크나이저 ('chars' = 어림)")
    ap.add_argument("--workers", type=int, default=0, help="문장 분리·Kiwi 병렬 수 (0 = 자동)")
    ap.add_argument("--batch_size", type=int, default=512, help="문장 분리기에 한 번에 넘길 답변 수 (진행 표시 단위)")
    ap.add_argument("--smoke", action="store_true",
                    help="동작 확인: 답변 500건, MinHash 생략. 결과는 {버전}-smoke/ · *_smoke.json (실제 결과를 덮어쓰지 않음)")
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()
    if a.smoke:
        a.n_answers, a.no_minhash = 500, True

    t0 = time.time()
    if not HEALTHQA_ANSWERS.exists():
        raise SystemExit(f"{HEALTHQA_ANSWERS} 가 없습니다. 먼저 python ai/collector/build_tables.py healthqa 를 실행하세요.")
    meta = pd.read_parquet(HEALTHQA_ANSWERS, columns=["split", "file", "category", "disease", "intention"])
    meta["answer_key"] = answer_keys(meta)
    include = pd.read_parquet(a.include_answers, columns=["answer_key"])["answer_key"] if a.include_answers else []
    rows = sample_answers(meta, a.n_answers, a.seed, include)
    log.info("의료진 답변 %d건 중 %d건 사용 (질환마다 고르게 %d건 + 포함 지정 %d건)",
             len(meta), len(rows), a.n_answers, len(include))

    ans = meta.iloc[rows].copy()
    ans["text"] = answer_text(read_rows(HEALTHQA_ANSWERS, rows, ["intro", "body", "conclusion"]))
    st_ans = {"answers_all": len(meta), "answers_picked": len(ans), "answers_included": int(len(include))}
    empty, dup = ans["text"].eq(""), ans["text"].duplicated()
    st_ans["answers_dropped_empty"], st_ans["answers_dropped_duplicate"] = int(empty.sum()), int((dup & ~empty).sum())
    ans = ans[~empty & ~dup].reset_index(drop=True)
    st_ans["answers_used"] = len(ans)

    splitter_name = f"kss-{a.kss_backend}" if a.splitter == "kss" else a.splitter
    log.info("1/3 문장 나누기 (%s): 답변 %d건", splitter_name, len(ans))
    sent = split_answers(ans["answer_key"].tolist(), ans["text"].tolist(),
                         make_splitter(a.splitter, a.workers, a.kss_backend), a.batch_size)

    log.info("2/3 주장 문장 판별: 문장 %d개", len(sent))
    terms, st_lex = build_disease_terms(meta["disease"].unique(), load_collector_synonyms())
    detector = ClaimDetector(terms, workers=a.workers)
    rules = ClaimRules(a.min_chars, a.max_tokens)
    judged = judge_claims(sent["sentence"].tolist(), detector, make_token_counter(a.tokenizer), rules)
    info = ans.set_index("answer_key")[["disease", "category", "intention", "split"]]
    df = pd.concat([sent, judged], axis=1).join(info, on="answer_key")
    df["data_version"] = a.data_version

    log.info("3/3 중복 제거 · 번호 붙이기")
    st_dup = drop_duplicate_claims(df, None if a.no_minhash else a.minhash_threshold, a.seed)
    assign_sentence_ids(df)
    cols = ["sentence_id", "answer_key", "sent_index", "sentence", "is_claim", "exclude_reason",
            *[f"{c}_terms" for c in CRITERIA], "n_chars", "n_tokens", "disease", "category", "intention", "split",
            "data_version"]
    df = df[cols]

    out_dir = common.data_path("sentences", common.output_version(a.data_version, a.smoke))
    write_parquet(df, out_dir / "sentences.parquet")
    detector.save(out_dir / "claim_lexicon.json")
    meta_out = {
        "dataset": "원문 문장", "data_version": a.data_version, "sentence_splitter": splitter_name,
        "args": {k: str(v) if isinstance(v, Path) else v for k, v in vars(a).items()}, "rules": asdict(rules),
        "lexicon": st_lex | {"drug_terms": len(DRUG_TERMS), "drug_suffixes": len(DRUG_SUFFIXES),
                             "symptom_nouns": len(SYMPTOM_NOUNS), "symptom_stems": len(SYMPTOM_STEMS),
                             "units": len(UNITS)},
        "answers": st_ans, **st_dup, **summarize(df, ans), "seconds": round(time.time() - t0, 1),
    }
    write_json(out_dir / "meta.json", meta_out)
    write_json(common.STATS_DIR / ("stats_m2_sentences_smoke.json" if a.smoke else "stats_m2_sentences.json"), meta_out)
    log.info("문장 %d개 중 주장 문장 %d개 (%.1f%%) → %s  (%.0f초)", len(df), meta_out["claims"],
             100 * meta_out["claim_rate"], out_dir, meta_out["seconds"])
    log.info("기준별 주장 문장 수: %s", meta_out["claims_by_criterion"])


if __name__ == "__main__":
    main()
