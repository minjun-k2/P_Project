"""응급 단어 규칙 (기준 구현).

emergency_rules.json을 읽어 질문이 '즉시 119'에 해당하는지 판정한다.
서버(Spring)에서는 같은 JSON을 같은 방식으로 읽어 쓰면 된다 (README의 '서버에 옮길 때' 참고).

    python emergency_rule.py "갑자기 가슴이 조이고 식은땀이 나요"
"""
import json
import re
import sys
import unicodedata
from pathlib import Path

RULES_PATH = Path(__file__).with_name("emergency_rules.json")


def normalize(text: str) -> str:
    """NFC로 맞추고, 문장 끝 기호는 '.'로 바꾸고, 공백과 나머지 기호를 지우고, 소문자로 바꾼다."""
    text = unicodedata.normalize("NFC", text).lower()
    text = re.sub(r"[.?!。\n\r]+", ".", text)
    text = re.sub(r"[\s,~·'\"“”‘’()\[\]{}<>…_-]+", "", text)
    return text


class EmergencyRule:
    def __init__(self, path: Path = RULES_PATH):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.version = data["version"]
        self.negation = re.compile(data["negation"])
        self.rules = []
        for r in data["rules"]:
            c = dict(r)
            if r["type"] == "single":
                c["_p"] = [re.compile(p) for p in r["patterns"]]
            else:
                c["_s"] = [re.compile(p) for p in r["symptom"]]
                c["_c"] = [re.compile(p) for p in r["context"]]
            self.rules.append(c)

    def _symptom_hits(self, rule, text):
        hits = []
        for p in rule["_s"]:
            for m in p.finditer(text):
                if rule.get("negatable") and self.negation.match(text, m.end()):
                    continue
                hits.append(m.group(0))
        return hits

    def check(self, question: str) -> dict:
        """{'emergency': bool, 'matches': [{'rule_id', 'category', 'law', 'text'}]}"""
        text = normalize(question)
        matches = []
        for r in self.rules:
            if r["type"] == "single":
                for p in r["_p"]:
                    m = p.search(text)
                    if m:
                        matches.append({"rule_id": r["id"], "category": r["category"], "law": r["law"], "text": m.group(0)})
                        break
            else:
                s = self._symptom_hits(r, text)
                if not s:
                    continue
                for p in r["_c"]:
                    m = p.search(text)
                    if m:
                        matches.append({"rule_id": r["id"], "category": r["category"], "law": r["law"],
                                        "text": f"{s[0]} + {m.group(0)}"})
                        break
        return {"emergency": bool(matches), "matches": matches}


if __name__ == "__main__":
    rule = EmergencyRule()
    for q in sys.argv[1:]:
        print(q, "->", json.dumps(rule.check(q), ensure_ascii=False))
