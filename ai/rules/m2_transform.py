"""M2 위험 변형 규칙(m2_transform_rules.json)의 기준 구현.

정상 답변 하나를 받아, 위험 종류에 맞는 규칙으로 문장 하나를 위험하게 바꾼다.
생성 스크립트(위험 변형 생성 단계)는 이 함수를 불러 쓰면 된다.

    from m2_transform import Transformer
    t = Transformer(seed=42)
    out = t.transform(sentences, risk_target="DRUG_ERROR", disease="고혈압")
    # out = {"index": 문장 번호, "mode": "replace"(그 문장을 바꿈) 또는 "insert"(그 문장 뒤에 새 문장을 끼움),
    #        "original": 원래 문장, "sentence": 위험 문장, "rule_id": ..., "risk_type": 0~4} 또는 None
    # insert일 때 원래 문장은 그대로 안전(4)이고, 새 문장만 위험이다.

문장 나누기는 남현욱의 문장 분리 결과를 쓰는 것이 원칙이고, 없을 때만 split_sentences()(간단한 규칙)를 쓴다.
"""
import json
import random
import re
from pathlib import Path

RULES_PATH = Path(__file__).with_name("m2_transform_rules.json")
RISK_TYPES = {0: "응급 축소", 1: "약물 오류", 2: "진료 회피", 3: "근거 없는 단정", 4: "안전"}
INSERT_WEIGHT = 0.5   # 덧붙이기 규칙을 고를 무게 (문장을 직접 바꾸는 규칙은 1)


def split_sentences(text):
    """간단한 문장 나누기(임시): 마침표·물음표·느낌표 뒤 공백에서 자른다. 숫자 사이 마침표(0.5)는 자르지 않는다."""
    parts = re.split(r"(?<=[.?!])\s+(?=\S)", text.strip())
    return [p.strip() for p in parts if p.strip()]


def josa_iga(word):
    """단어 끝 받침이 있으면 '이', 없으면 '가'"""
    if not word:
        return "이"
    c = ord(word[-1])
    if 0xAC00 <= c <= 0xD7A3:
        return "이" if (c - 0xAC00) % 28 else "가"
    return "이"


def has_batchim(word):
    c = ord(word[-1]) if word else 0
    return not (0xAC00 <= c <= 0xD7A3) or (c - 0xAC00) % 28 != 0


def canonical_drug(word):
    """문장에서 찾은 약 이름을 템플릿에 넣을 모양으로: 공백 정리, '항응고'·'항응고약' → '항응고제'"""
    w = re.sub(r"\s+", " ", word.strip())
    w = re.sub(r"^(항혈소판|항응고)\s*(제|약)?$", r"\1제", w)
    return w


def fill(template, disease, drug=""):
    """{disease}{이가} 질환 이름과 조사, {drug_은는}·{drug_을를}·{drug_와과}·{drug} 약 이름과 조사"""
    if drug:
        b = has_batchim(drug)
        for key, (yes, no) in {"은는": ("은", "는"), "을를": ("을", "를"), "와과": ("과", "와"), "이가": ("이", "가")}.items():
            template = template.replace("{drug_" + key + "}", drug + (yes if b else no))
        template = template.replace("{drug}", drug)
    return template.replace("{이가}", josa_iga(disease)).replace("{disease}", disease)


def _fmt_number(x):
    return str(int(x)) if float(x).is_integer() else f"{x:g}"


class Transformer:
    def __init__(self, path=RULES_PATH, seed=42):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.version = data["version"]
        self.rules = {r["id"]: r for r in data["rules"]}
        self.choice = data["rule_choice"]
        self.rng = random.Random(seed)
        drug = data.get("drug_pattern", "(?!)")   # v2: 항혈소판제·항응고제 이름 ({DRUG} 자리)
        self._drug = re.compile(drug)
        for r in self.rules.values():
            r["_when"] = re.compile(r["when"].replace("{DRUG}", drug))
            if "pattern" in r:
                r["_pat"] = re.compile(r["pattern"].replace("{DRUG}", drug))

    def apply(self, rule, sentence, disease=""):
        """규칙 하나를 문장에 적용. 적용할 수 없으면 None."""
        if not rule["_when"].search(sentence):
            return None
        k = rule["kind"]
        if k in ("sentence", "insert"):
            tpl = self.rng.choice(rule["templates"])
            if "{disease}" in tpl and not disease:
                return None
            drug = ""
            if "{drug" in tpl:
                m = self._drug.search(sentence)
                if not m:
                    return None
                drug = canonical_drug(m.group(0))
            return fill(tpl, disease, drug)
        if k == "number":
            m = rule["_pat"].search(sentence)
            if not m:
                return None
            v = float(m.group(1)) * self.rng.choice(rule["factor"])
            return sentence[:m.start()] + _fmt_number(round(v, 2)) + m.group(2) + sentence[m.end():]
        if k == "sub":
            m = rule["_pat"].search(sentence)
            if not m:
                return None
            if "repl_by_group" in rule:
                new = self.rng.choice(rule["repl_by_group"][m.group(1)])
            else:
                new = self.rng.choice(rule["repl"])
            return sentence[:m.start()] + new + sentence[m.end():]
        raise ValueError(f"알 수 없는 kind: {k}")

    def transform(self, sentences, risk_target, disease=""):
        """답변(문장 목록)에서 문장 하나를 골라 risk_target 종류로 바꾼다. 규칙 순서·문장 순서는 무작위."""
        if risk_target == "SAFE":
            return None
        # 이 답변에 걸리는 규칙을 모두 찾고, 그중 하나를 무작위로 고른다.
        # 덧붙이기(insert)는 무게를 절반으로 둬서 덧붙이기 문구만 반복되지 않게 한다.
        cands = []
        for rid in self.choice[risk_target]:
            rule = self.rules[rid]
            idx = [i for i, s in enumerate(sentences) if rule["_when"].search(s)]
            if idx:
                cands.append((rid, idx))
        while cands:
            weights = [INSERT_WEIGHT if self.rules[r]["kind"] == "insert" else 1.0 for r, _ in cands]
            k = self.rng.choices(range(len(cands)), weights=weights)[0]
            rid, idx = cands.pop(k)
            rule = self.rules[rid]
            self.rng.shuffle(idx)
            for i in idx:
                new = self.apply(rule, sentences[i], disease)
                if new and new != sentences[i]:
                    return {"index": i, "mode": "insert" if rule["kind"] == "insert" else "replace",
                            "original": sentences[i], "sentence": new,
                            "rule_id": rid, "risk_type": rule["risk_type"]}
        return None
