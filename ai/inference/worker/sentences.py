"""답변을 문장으로 나누고 위치를 UTF-16 단위로 돌려준다.

위치 기준(내부 API 협의 초안 제안 3): API 서버(Java String)·앱(React Native)과 같은 UTF-16 코드 단위, end는 포함하지 않는다.
파이썬 문자열 위치는 글자(코드 포인트) 단위라 이모지 같은 BMP 밖 글자가 있으면 값이 달라진다.

v0.3은 정규식으로 나눈다. v0.5부터는 학습 데이터와 같은 Kiwi로 바꾼다(ai/collector 답변 정제와 같은 방식).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List

# 문장 끝 기호(. ? !) 뒤에 공백이 오거나 글이 끝나는 곳에서 자른다. 소수점(2.5mg)은 뒤에 공백이 없어 자르지 않는다
_END = re.compile(r"[.?!]+(?=\s|$)")


@dataclass
class Span:
    index: int
    start: int   # UTF-16
    end: int     # UTF-16, 포함 안 함
    text: str


def utf16_len(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


def to_utf16(text: str, py_index: int) -> int:
    return utf16_len(text[:py_index])


def split_regex(text: str) -> List[Span]:
    spans, i, cut = [], 0, []
    for m in _END.finditer(text):
        cut.append(m.end())
    if not cut or cut[-1] < len(text):
        cut.append(len(text))
    for c in cut:
        seg = text[i:c]
        lead = len(seg) - len(seg.lstrip())
        s, e = i + lead, c
        while e > s and text[e - 1].isspace():
            e -= 1
        if e > s:
            spans.append(Span(len(spans), to_utf16(text, s), to_utf16(text, e), text[s:e]))
        i = c
    return spans
