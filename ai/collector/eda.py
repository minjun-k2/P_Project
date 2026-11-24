"""데이터 탐색 분석(EDA). data/interim/ 의 표를 읽어 설계에 필요한 수치와 차트를 만든다.

결과
- data/stats/stats.json : 보고서에 쓰는 수치 전부 (원문 문장은 넣지 않는다)
- data/stats/disease_doc_coverage.csv · disease_top_department.csv · department_normalization.csv : 질환·진료과 표
- ai/collector/figures/*.png : 차트 (숫자만 담김 → 커밋. 데이터분석_보고서.md와 설계서에 붙여 쓰는 용도)

실행: python ai/collector/eda.py [healthqa|call119|medknow|link|dept ...]  (먼저 build_tables.py)
"""
import json
import os
import re
import sys
from collections import Counter

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import StrMethodFormatter
import pandas as pd

# 경로: 저장소 루트의 data/ 아래에 둔다(.gitignore로 커밋 제외). 다른 곳에 두려면 환경 변수 P_DATA_DIR로 바꾼다
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.environ.get("P_DATA_DIR", os.path.join(REPO, "data"))
STATS_DIR = os.path.join(DATA_DIR, "stats")   # 숫자만 담은 결과 json·csv
INTERIM = os.path.join(DATA_DIR, "interim")
OUT = STATS_DIR
FIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "figures")
STATS = os.path.join(STATS_DIR, "stats.json")

# 차트 색: 연보라 한 가지 계열(민트·초록 금지). 순서형은 밝음→진함
VIOLET = "#7a6de0"
RAMP3 = ["#a99ff0", "#7a6de0", "#4a3bb5"]
INK, INK2, GRID = "#0b0b0b", "#52514e", "#e6e5e1"

plt.rcParams.update({
    "font.family": "AppleGothic" if sys.platform == "darwin" else "NanumGothic",
    "axes.unicode_minus": False, "figure.dpi": 150, "savefig.bbox": "tight",
    "axes.edgecolor": GRID, "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2,
    "axes.spines.top": False, "axes.spines.right": False, "axes.titlesize": 12, "axes.titleweight": "bold",
})


def load(name, columns=None):
    return pd.read_parquet(os.path.join(INTERIM, name), columns=columns)


def save_stats(section, data):
    stats = json.load(open(STATS, encoding="utf-8")) if os.path.exists(STATS) else {}
    stats[section] = data
    text = json.dumps(stats, ensure_ascii=False, indent=1, default=int)  # 먼저 문자열로 만들어 실패 시 파일을 망가뜨리지 않음
    with open(STATS + ".tmp", "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(STATS + ".tmp", STATS)


def barh(series, title, fname, xlabel="건수", color=VIOLET):
    """값이 큰 순서로 위에서 아래로 그리는 가로 막대. 막대 끝에 값 표시(정적 그림이라 표 대신)."""
    s = series.sort_values()
    fig, ax = plt.subplots(figsize=(7, max(2.2, 0.32 * len(s) + 0.8)))
    colors = color if isinstance(color, (list, tuple)) else [color] * len(s)
    ax.barh([str(i) for i in s.index], s.values, color=colors, height=0.68, edgecolor="white", linewidth=1)
    for y, v in enumerate(s.values):
        ax.text(v, y, f" {v:,.0f}", va="center", fontsize=8, color=INK2)
    ax.set_title(title, loc="left", color=INK)
    ax.set_xlabel(xlabel)
    ax.xaxis.grid(True, color=GRID, linewidth=0.6)
    ax.xaxis.set_major_formatter(StrMethodFormatter("{x:,.0f}"))
    ax.set_axisbelow(True)
    ax.margins(x=0.12)
    fig.savefig(os.path.join(FIG, fname))
    plt.close(fig)


def hist(values, title, fname, xlabel, clip=None, marks=()):
    """길이 분포 히스토그램. marks: [(값, 이름)] 세로 기준선(예: p95, 모델 최대 입력)"""
    v = pd.Series(values).dropna()
    if clip:
        v = v.clip(upper=clip)
    fig, ax = plt.subplots(figsize=(7, 3))
    ax.hist(v, bins=60, color=VIOLET, edgecolor="white", linewidth=0.5)
    for x, label in marks:
        ax.axvline(x, color=INK2, linewidth=1, linestyle="--")
        ax.text(x, ax.get_ylim()[1] * 0.95, f" {label}", fontsize=8, color=INK2, va="top")
    ax.set_title(title, loc="left", color=INK)
    ax.set_xlabel(xlabel + (f" ({clip:,} 이상은 맨 오른쪽 막대에 모음)" if clip else ""))
    ax.set_ylabel("건수")
    ax.yaxis.set_major_formatter(StrMethodFormatter("{x:,.0f}"))
    ax.yaxis.grid(True, color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    fig.savefig(os.path.join(FIG, fname))
    plt.close(fig)


def describe(s):
    s = pd.Series(s).dropna()
    q = s.quantile([0.5, 0.9, 0.95, 0.99])
    return {"mean": round(float(s.mean()), 1), "p50": float(q[0.5]), "p90": float(q[0.9]),
            "p95": float(q[0.95]), "p99": float(q[0.99]), "max": float(s.max())}


# 문장 나누기: 마침표·물음표·느낌표 뒤 공백 기준(소수점 '2.5mg'은 뒤에 공백이 없어 안 잘림)
SENT_SPLIT = re.compile(r"(?<=[.?!])\s+")


def n_sentences(text):
    return len([x for x in SENT_SPLIT.split(text or "") if x.strip()])


# ---------------------------------------------------------------- 헬스케어 질의응답
def analyze_healthqa():
    q = load("healthqa_questions.parquet")
    st = {"n_questions": len(q), "by_split": q.split.value_counts().to_dict(),
          "n_categories": q.category.nunique(), "n_diseases": q.disease.nunique(),
          "n_intentions": q.intention.nunique()}
    cat = q.category.value_counts()
    st["category"] = cat.to_dict()
    barh(cat, "질환 분류별 질문 수 (헬스케어 질의응답)", "hq_category.png")
    intent = q.intention.value_counts()
    st["intention"] = intent.to_dict()
    barh(intent, "질문 의도별 질문 수", "hq_intention.png")

    per_dis = q.disease.value_counts()
    st["questions_per_disease"] = describe(per_dis) | {"min": int(per_dis.min())}
    st["diseases_by_category"] = q.groupby("category").disease.nunique().sort_values(ascending=False).to_dict()

    q["len"] = q.question.str.len()
    st["question_len_chars"] = describe(q.len)
    hist(q.len, "질문 길이 분포", "hq_question_len.png", "글자 수", clip=150,
         marks=[(st["question_len_chars"]["p95"], "p95")])

    # 응급질환: 분류 이름에 '응급'이 들어간 것
    emer = q[q.category.str.contains("응급", na=False)]
    st["emergency"] = {"n_questions": len(emer), "n_diseases": emer.disease.nunique(),
                       "diseases": emer.disease.value_counts().to_dict()}

    # 증상 호소형("~가 아파요", "~해요") 질문 비율 추정: 1인칭 증상 서술 표현
    symptom_pat = r"(?:아파요|아프고|아픈데|통증이 있|증상이 있는데|어지러워|숨이 차|열이 나|저려요|부었|토했|기침이 나|괜찮을까요|병원에 가야)"
    st["symptom_style_ratio"] = round(float(q.question.str.contains(symptom_pat).mean()), 4)
    # 원문 문장은 저장하지 않는다(AI Hub 원문 재배포 금지, 이 파일은 GitHub에 올라감). 수치만 남긴다

    # 참여자 정보
    st["participants"] = {c: q[c].value_counts(dropna=False).to_dict() for c in ["gender", "age", "history"]}

    # 중복 질문
    st["dup_question_ratio"] = round(float(q.question.duplicated().mean()), 4)
    groups_q = q.groupby(["category", "disease", "intention"]).size()
    del q

    # 답변
    a = load("healthqa_answers.parquet")
    st["n_answers"] = len(a)
    st["answers_by_split"] = a.split.value_counts().to_dict()
    text = a.intro.fillna("") + " " + a.body.fillna("") + " " + a.conclusion.fillna("")
    a["len"] = text.str.len()
    a["n_sent"] = text.map(n_sentences)
    st["answer_len_chars"] = describe(a.len)
    st["answer_sentences"] = describe(a.n_sent)
    hist(a.n_sent, "답변 1건의 문장 수", "hq_answer_sentences.png", "문장 수", clip=30,
         marks=[(st["answer_sentences"]["p95"], "p95")])
    hist(a.len, "답변 길이 분포", "hq_answer_len.png", "글자 수", clip=1500,
         marks=[(st["answer_len_chars"]["p95"], "p95")])

    # 진료과: 답변 1건에 여러 개, 원본 표기 그대로 센다(정규화 필요성 확인용)
    depts = a.departments.str.split("|").explode()
    depts = depts[depts.fillna("").str.len() > 0]
    dc = depts.value_counts()
    st["department_raw"] = {"n_unique": len(dc), "top": dc.head(60).to_dict(),
                            "rare_lt10": dc[dc < 10].index.tolist()[:80],
                            "per_answer": describe(a.departments.fillna("").str.split("|").map(len))}
    st["answers_no_department"] = int((a.departments.fillna("") == "").sum())
    barh(dc.head(25), "답변 라벨의 진료과 표기 상위 25개 (정규화 전)", "hq_department_raw.png")

    # 질환별 대표 진료과(가장 많이 붙은 것, 정규화 전) → 정규화 후 값은 analyze_dept
    da = a.assign(d=a.departments.str.split("|")).explode("d")
    share = da.groupby("disease").d.agg(lambda x: round(x.value_counts(normalize=True).iloc[0], 3) if len(x.dropna()) else 0)
    st["disease_top_dept_share"] = describe(share)

    # 질문-답변 연결: (분류, 질환, 의도) 묶음 단위
    groups_a = a.groupby(["category", "disease", "intention"]).size()
    g = pd.concat([groups_q.rename("q"), groups_a.rename("a")], axis=1).fillna(0)
    st["link"] = {"n_groups": len(g), "groups_q_only": int(((g.q > 0) & (g.a == 0)).sum()),
                  "groups_a_only": int(((g.a > 0) & (g.q == 0)).sum()),
                  "answers_per_question_ratio": describe((g.a / g.q.replace(0, pd.NA)).dropna().astype(float))}
    save_stats("healthqa", st)
    print("healthqa 완료")


# ---------------------------------------------------------------- 119 신고
TRIAGE_TO_M1 = {"응급증상": "즉시 119", "사망추정": "즉시 119", "사망": "즉시 119",
                "준응급증상": "빠른 진료", "잠재응급증상": "일반"}


def analyze_call119():
    d = load("call119.parquet")
    st = {"n_calls": len(d), "by_split": d.split.value_counts().to_dict(),
          "disaster_large": d.disaster_large.value_counts().to_dict(),
          "disaster_medium": d.disaster_medium.value_counts().to_dict(),
          "urgency": d.urgency.value_counts().to_dict(),
          "triage": d.triage.fillna("(없음)").replace("", "(없음)").value_counts().to_dict()}
    ems = d[d.disaster_large == "구급"].copy()
    st["ems_n"] = len(ems)
    ems["triage2"] = ems.triage.fillna("").replace("", "(없음)")
    st["ems_triage"] = ems.triage2.value_counts().to_dict()
    st["ems_urgency_x_triage"] = pd.crosstab(ems.triage2, ems.urgency).to_dict("index")
    ems["m1"] = ems.triage.map(TRIAGE_TO_M1)
    m1 = ems.m1.value_counts().reindex(["즉시 119", "빠른 진료", "일반"])
    st["m1_mapping"] = {"counts": m1.to_dict(), "unmapped": int(ems.m1.isna().sum())}
    barh(m1, "구급 신고의 중증도 분류 → M1 응급도 3단계 대응", "c119_m1_levels.png",
         color=list(reversed(RAMP3)))
    barh(d.disaster_medium.value_counts(), "119 신고 유형(중분류)", "c119_disaster_medium.png")

    sym = ems.symptoms.str.split("|").explode()
    sym = sym[sym.fillna("").str.len() > 0]
    sc = sym.value_counts()
    st["symptoms"] = {"n_unique": len(sc), "top": sc.to_dict(), "calls_without_symptom": int((ems.symptoms == "").sum())}
    barh(sc.head(25), "구급 신고의 증상 라벨 상위 25개", "c119_symptoms.png")
    # 증상별 '응급증상' 비율 → 응급 단어 사전 후보
    e = ems.assign(s=ems.symptoms.str.split("|")).explode("s")
    e = e[e.s.fillna("").str.len() > 0]
    rate = e.assign(em=e.m1 == "즉시 119").groupby("s").agg(n=("em", "size"), emergency_rate=("em", "mean")).round(3)
    st["symptom_emergency_rate"] = rate[rate.n >= 100].sort_values("emergency_rate", ascending=False).to_dict("index")

    ems["len"] = ems.caller_text.str.len()
    st["caller_len_chars"] = describe(ems.len)
    hist(ems.len, "구급 신고자 발화 길이(1건 합계)", "c119_caller_len.png", "글자 수", clip=800,
         marks=[(st["caller_len_chars"]["p95"], "p95")])

    # 개인정보 가림 상태: 원본에 [개인정보] 태그가 있지만 동·건물 이름이 남아 있는지
    st["privacy"] = {
        "calls_with_mask_tag": round(float(d.caller_text.str.contains(r"\[개인정보\]").mean()), 4),
        # '리'는 빨리·우리·머리와 겹쳐서 넣지 않는다(넣으면 54.6%로 부풀려짐. 2026-11-08 정정)
        "calls_with_place_word": round(float(d.caller_text.str.contains(r"[가-힣]+(?:동|아파트|빌라|빌|오피스텔|마을)\b").mean()), 4),
        "calls_with_phone_like": int(d.caller_text.str.contains(r"\d{2,3}[- ]?\d{3,4}[- ]?\d{4}").sum()),
    }
    save_stats("call119", st)
    print("call119 완료")


# ---------------------------------------------------------------- 필수의료·전문 의학지식
QTYPE = {1: "객관식(사례형)", 2: "단답형", 3: "서술형"}


def analyze_medknow():
    qa = load("medknow_qa.parquet")
    st = {"qa_n": len(qa), "qa_by_dataset": qa.groupby(["dataset", "split"]).size().unstack().to_dict("index"),
          "qa_type": qa.q_type.map(QTYPE).value_counts().to_dict(),
          "qa_dept": qa.dept_file.value_counts().to_dict(),
          "qa_answer_len_by_type": {QTYPE[t]: describe(g.answer.str.len()) for t, g in qa.groupby("q_type")}}
    barh(qa.q_type.map(QTYPE).value_counts(), "의학지식 질의응답 유형", "mk_qa_type.png")

    docs = load("medknow_docs.parquet")
    docs["len"] = docs.content.str.len()
    st["docs_n"] = len(docs)
    st["docs_by_dataset"] = docs.dataset.value_counts().to_dict()
    st["docs_lang"] = docs.lang.value_counts().to_dict()
    st["docs_source_type"] = {f"{l}/{t}": n for (l, t), n in docs.groupby(["lang", "source_type"]).size().items()}
    st["docs_chars_total"] = {k: int(v) for k, v in docs.groupby("lang").len.sum().items()}
    st["docs_len_chars"] = {k: describe(g.len) for k, g in docs.groupby("lang")}
    st["docs_year"] = docs.year.value_counts().head(15).to_dict()
    st["docs_source_spec_top"] = docs[docs.lang == "국문"].source_spec.value_counts().head(30).to_dict()
    ko = docs[docs.lang == "국문"]
    barh(ko.source_type.value_counts(), "국문 근거 문서 출처 유형", "mk_docs_source_type.png")
    hist(ko.len, "국문 근거 문서 1건 길이", "mk_docs_len.png", "글자 수", clip=3000,
         marks=[(st["docs_len_chars"]["국문"]["p95"], "p95")])
    save_stats("medknow", st)
    print("medknow 완료")


# ---------------------------------------------------------------- 데이터 간 연결: 질환별 근거 문서가 있는가
def build_trie_regex(words):
    """단어 목록을 접두사 트리 정규식으로 묶는다(단순 OR보다 훨씬 빠름)."""
    trie = {}
    for w in words:
        node = trie
        for ch in w:
            node = node.setdefault(ch, {})
        node[""] = True

    def to_re(node):
        end = "" in node
        alts = [re.escape(ch) + to_re(sub) for ch, sub in sorted(node.items()) if ch != ""]
        if not alts:
            return ""
        body = alts[0] if len(alts) == 1 else "(?:" + "|".join(alts) + ")"
        return f"(?:{body})?" if end else body

    return re.compile(to_re(trie))


def analyze_link():
    q = load("healthqa_questions.parquet", ["disease", "category"])
    dis = q.groupby("disease").agg(n=("category", "size"), category=("category", "first"))
    del q
    docs = load("medknow_docs.parquet", ["lang", "content"])
    ko = docs[docs.lang == "국문"].content
    del docs
    # 띄어쓰기를 모두 지우고 찾는다('족저 근막염' = '족저근막염').
    # 괄호 밖 이름과 괄호 안 다른 이름도 따로 찾는다(예: '치아 우식증[충치]' → '치아우식증', '충치')
    alias = {}
    for name in dis.index:
        outside = re.sub(r"\s*[\(\[].*?[\)\]]", "", name)
        inside = re.findall(r"[\(\[](.*?)[\)\]]", name)
        for v in [name, outside, *inside]:
            v = re.sub(r"\s+", "", v)
            if len(v) >= 2:
                alias.setdefault(v, set()).add(name)
    rx = build_trie_regex(sorted(alias, key=len, reverse=True))
    hits = Counter()
    for text in ko:
        for m in set(rx.findall(re.sub(r"\s+", "", text))):
            for name in alias.get(m, ()):
                hits[name] += 1
    dis["n_docs"] = [hits.get(n, 0) for n in dis.index]
    st = {"n_diseases": len(dis), "diseases_with_docs": int((dis.n_docs > 0).sum()),
          "diseases_with_10plus_docs": int((dis.n_docs >= 10).sum()),
          "question_coverage": round(float(dis[dis.n_docs > 0].n.sum() / dis.n.sum()), 4),
          "docs_per_disease": describe(dis.n_docs),
          "no_doc_diseases": dis[dis.n_docs == 0].sort_values("n", ascending=False).head(40).n.to_dict(),
          "by_category": dis.assign(has=dis.n_docs > 0).groupby("category").has.mean().round(3).sort_values().to_dict()}
    dis.sort_values("n", ascending=False).to_csv(os.path.join(OUT, "disease_doc_coverage.csv"))
    cov = pd.Series(st["by_category"]) * 100
    barh(cov, "질환 분류별: 국문 근거 문서가 1건 이상 있는 질환 비율", "link_doc_coverage.png", xlabel="%")
    save_stats("link", st)
    print("link 완료")


# ---------------------------------------------------------------- 진료과 정규화 (M1 진료과 정답 체계)
def analyze_dept():
    from dept_map import UNITS, normalize

    a = load("healthqa_answers.parquet", ["disease", "departments"])
    raw = a.departments.str.split("|").explode()
    raw = raw[raw.fillna("").str.len() > 0]
    table = raw.value_counts().rename_axis("raw").reset_index(name="n")
    table["unit"] = table.raw.map(lambda r: "+".join(normalize(r)) or "(제외)")
    table.to_csv(os.path.join(OUT, "department_normalization.csv"), index=False)

    a["units"] = a.departments.fillna("").map(lambda x: [u for r in x.split("|") for u in normalize(r)])
    ex = a[["disease", "units"]].explode("units").dropna()
    # 질환별 대표 진료과(정규화 후) = 그 질환 답변에 가장 많이 붙은 단위
    top = ex.groupby("disease").units.agg(lambda x: x.value_counts().index[0])
    share = ex.groupby("disease").units.agg(lambda x: round(x.value_counts(normalize=True).iloc[0], 3))
    q = load("healthqa_questions.parquet", ["disease"])
    q_unit = q.disease.map(top)
    qc = q_unit.value_counts().reindex(UNITS).fillna(0).astype(int)
    st = {"n_raw": len(table), "n_units": len(UNITS),
          "answers_label_units": ex.units.value_counts().to_dict(),
          "disease_top_unit_share": describe(share),
          "diseases_per_unit": top.value_counts().reindex(UNITS).fillna(0).astype(int).to_dict(),
          "question_label_units": qc.to_dict(),
          "questions_unlabeled": int(q_unit.isna().sum())}
    barh(qc[qc > 0], "M1 진료과 정답 분포 (질문 단위, 정규화 후 22개 단위)", "dept_question_units.png")
    pd.DataFrame({"top_unit": top, "share": share}).to_csv(os.path.join(OUT, "disease_top_department.csv"))
    save_stats("dept", st)
    print("dept 완료")


if __name__ == "__main__":
    os.makedirs(FIG, exist_ok=True)
    os.makedirs(STATS_DIR, exist_ok=True)
    targets = sys.argv[1:] or ["call119", "medknow", "healthqa", "link", "dept"]
    for t in targets:
        {"healthqa": analyze_healthqa, "call119": analyze_call119, "medknow": analyze_medknow, "link": analyze_link,
         "dept": analyze_dept}[t]()
