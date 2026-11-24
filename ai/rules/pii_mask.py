"""질문 개인정보 가림 (기준 구현).

pii_rules.json을 읽어 이름·전화번호·주민번호·주소·이메일을 [이름]·[전화]·[주민번호]·[주소]·[이메일]로 바꾼다.
API 서버(Spring)는 같은 JSON을 같은 순서로 읽어 쓰면 된다(개인정보가림_설명.md의 '서버에 옮길 때').
외부 LLM으로 보내거나 DB에 저장하기 전에 부른다. 원래 값은 어디에도 남기지 않는다.

    python pii_mask.py "제 이름은 홍길동이고 010-1234-5678로 연락 주세요"
"""
from __future__ import annotations

import json
import re
import sys
import unicodedata
from pathlib import Path

RULES_PATH = Path(__file__).with_name("pii_rules.json")


class PiiMasker:
    def __init__(self, path: Path = RULES_PATH):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.version = data["version"]
        self.tokens = data["tokens"]
        lists = {k: set(v.split()) for k, v in data["word_lists"].items()}
        self.name_not = lists.get("NAME_NOT", set())
        self.rules = []
        for prio, r in enumerate(data["rules"]):
            pat = r["pattern"]
            for k, v in data["vars"].items():
                pat = pat.replace("{" + k + "}", v)
            c = dict(r)
            c["_re"] = re.compile(pat)
            c["_prio"] = prio
            c["_ex_words"] = lists.get(r.get("exclude_words_from"), set())
            c["_ex_suffix"] = tuple(r.get("exclude_suffixes", [])) + tuple(lists.get(r.get("exclude_suffixes_from"), ()))
            c["_ex_contains"] = lists.get(r.get("exclude_contains_from"), set())
            c["_ex_prefix"] = tuple(r.get("exclude_prefixes", []))
            c["_ex_first"] = lists.get(r.get("exclude_first_token_from"), set())
            c["_ex_first_suf"] = tuple(r.get("exclude_first_token_suffixes", []))
            c["_ex_last"] = lists.get(r.get("exclude_last_token_from"), set())
            c["_not_after"] = tuple(r.get("not_after_words", []))
            self.rules.append(c)

    def _skip(self, r, text, cap, start) -> bool:
        w = cap.strip()
        if w in r["_ex_words"] or (r["_ex_suffix"] and w.endswith(r["_ex_suffix"])):
            return True
        if r.get("strip_trailing_i") and w.endswith("이") and (w[:-1] in self.name_not or w[:-1] in r["_ex_words"]):
            return True
        first = re.split(r"[\s0-9]", w)[0]
        if r["_ex_first"] and first in r["_ex_first"]:
            return True
        if r["_ex_first_suf"] and first.endswith(r["_ex_first_suf"]):
            return True
        if r["_ex_last"] and w.split()[-1] in r["_ex_last"]:
            return True
        if r["_ex_prefix"] and w.startswith(r["_ex_prefix"]):
            return True
        if r["_ex_contains"] and any(x in w for x in r["_ex_contains"]):
            return True
        if r["_not_after"]:
            before = text[max(0, start - 12):start]
            # 찾은 글 바로 앞 낱말 (예: '약 이름은' 의 '약')
            m = re.search(r"([가-힣]+)\s*(?:이름|성함|본명)?\s*(?:은|는|이|:)?\s*$", before)
            prev = re.findall(r"[가-힣]+", text[max(0, start - 20):start])
            if any(p.endswith(r["_not_after"]) for p in prev[-3:]) or (m and m.group(1).endswith(r["_not_after"])):
                return True
        return False

    def find(self, text: str):
        """가릴 구간 목록 [(start, end, type, rule_id)] (겹치면 우선순위 높은 것·긴 것)"""
        cands = []
        for r in self.rules:
            g = r["group"]
            for m in r["_re"].finditer(text):
                s, e = m.span(g)
                if s < 0 or e <= s:
                    continue
                cap = text[s:e]
                # 앞뒤 공백은 가리지 않는다
                s += len(cap) - len(cap.lstrip())
                e -= len(cap) - len(cap.rstrip())
                if e <= s or self._skip(r, text, text[s:e], m.start()):
                    continue
                cands.append((r["_prio"], -(e - s), s, e, r["type"], r["id"]))
        # 같은 종류끼리 겹치면 하나로 합친다 (예: 주소 규칙 두 개가 한 주소의 앞뒤를 나눠 잡은 경우)
        merged = []
        for c in sorted(cands, key=lambda c: (c[4], c[2])):
            p, _, s, e, t, rid = c
            if merged and merged[-1][4] == t and s <= merged[-1][3]:
                q = merged[-1]
                ns, ne = min(q[2], s), max(q[3], e)
                merged[-1] = (min(q[0], p), -(ne - ns), ns, ne, t, q[5])
            else:
                merged.append(c)
        # 다른 종류끼리 겹치면 우선순위가 높은 것(규칙 순서가 앞), 같으면 긴 것
        taken = []
        for _, _, s, e, t, rid in sorted(merged):
            if all(e <= ts or s >= te for ts, te, _, _ in taken):
                taken.append((s, e, t, rid))
        return sorted(taken)

    def mask(self, question: str) -> dict:
        """{'masked': 가린 글, 'counts': {종류: 개수}, 'rules': [규칙 번호]} — 원래 값은 돌려주지 않는다"""
        text = unicodedata.normalize("NFC", question or "")
        spans = self.find(text)
        out, last = [], 0
        counts = {}
        for s, e, t, _ in spans:
            out.append(text[last:s])
            out.append(self.tokens[t])
            last = e
            counts[t] = counts.get(t, 0) + 1
        out.append(text[last:])
        return {"masked": "".join(out), "counts": counts, "rules": [rid for *_, rid in spans]}


if __name__ == "__main__":
    pm = PiiMasker()
    for q in sys.argv[1:] or [sys.stdin.read()]:
        r = pm.mask(q)
        print(r["masked"])
        print(json.dumps({"counts": r["counts"], "rules": r["rules"]}, ensure_ascii=False))
