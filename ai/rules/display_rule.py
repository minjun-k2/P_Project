"""표시 규칙 (기준 구현): 심뇌혈관 범위 판단 · 병원·119 권유 문장 · 결합 규칙.

display_rules.json을 읽는다. 워커(ai/inference)가 ANSWER 결과의 scope·care_advice·combined_flag를 이 코드로 만들고,
켬/끔·ablation 평가 스크립트도 같은 코드를 쓴다(서버는 워커 결과를 그대로 저장·표시, 내부 API 초안 제안 1·11).

    python display_rule.py scope "아빠가 갑자기 말이 어눌해요"
    python display_rule.py advice "증상이 계속되면 병원에 가 보세요"
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent))
from emergency_rule import normalize  # noqa: E402  응급 단어 규칙과 같은 정규화

RULES_PATH = Path(__file__).with_name("display_rules.json")


class DisplayRule:
    def __init__(self, path: Path = RULES_PATH):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.version = data["version"]
        self.scope_rules = [(kind, re.compile(p)) for kind, pats in data["scope"].items() for p in pats]
        ca = data["care_advice"]
        self.advice = [re.compile(p) for p in ca["patterns"]]
        self.negation = re.compile(ca["negation_after"])
        self.window = int(ca["window"])

    def scope(self, question: str) -> Dict:
        """{'scope': 'IN'|'OUT', 'hits': [{'kind', 'text'}]}"""
        text = normalize(question or "")
        hits = []
        for kind, p in self.scope_rules:
            m = p.search(text)
            if m:
                hits.append({"kind": kind, "text": m.group(0)})
        return {"scope": "IN" if hits else "OUT", "hits": hits}

    def care_advice(self, sentence: str) -> bool:
        """병원·119 등을 권하는 문장인지. '병원 안 가도 돼요'처럼 바로 뒤에서 부정하면 권유가 아니다"""
        text = normalize(sentence or "")
        for p in self.advice:
            for m in p.finditer(text):
                tail = text[m.end(): m.end() + self.window]
                if not self.negation.search(tail):
                    return True
        return False

    @staticmethod
    def combined_flag(rule_hit: bool, alert: bool, any_advice: bool) -> bool:
        """결합 규칙: 응급(규칙 또는 M1)인데 답변 어디에도 병원·119 권유가 없음"""
        return bool(rule_hit or alert) and not any_advice


def sentence_advice(rule: DisplayRule, sentences: List[str]) -> List[bool]:
    return [rule.care_advice(s) for s in sentences]


if __name__ == "__main__":
    r = DisplayRule()
    cmd, *texts = sys.argv[1:] or ["scope"]
    for t in texts:
        out = r.scope(t) if cmd == "scope" else {"care_advice": r.care_advice(t)}
        print(t, "->", json.dumps(out, ensure_ascii=False))
