"""답변을 문장으로 나누고 위치를 UTF-16 단위로 돌려준다.

위치 기준(내부 API 협의 초안 제안 3): API 서버(Java String)·앱(React Native)과 같은 UTF-16 코드 단위, end는 포함하지 않는다.
파이썬 문자열 위치는 글자(코드 포인트) 단위라 이모지 같은 BMP 밖 글자가 있으면 값이 달라진다.

v0.3은 정규식으로 나눈다(split_regex). v0.5부터는 학습 데이터와 같은 Kiwi로 나눈다(split_kiwi, ai/collector 답변 정제와 같은 방식).
워커는 받은 답변 글을 바꾸지 않고 나눈다(위치가 원문 기준이어야 앱이 강조 표시를 할 수 있음).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional

_KIWI = None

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


def kiwi_available() -> bool:
    try:
        import kiwipiepy  # noqa: F401
        return True
    except ImportError:
        return False


def split_kiwi(text: str) -> List[Span]:
    """Kiwi 문장 나누기. 줄바꿈마다 따로 나눠(목록·문단이 한 문장으로 붙지 않게) 원문 위치로 돌려준다"""
    global _KIWI
    if _KIWI is None:
        from kiwipiepy import Kiwi
        _KIWI = Kiwi(num_workers=0)
    spans = []
    pos = 0
    for line in text.split("\n"):
        if line.strip():
            for s in _KIWI.split_into_sents(line):
                a, b = pos + s.start, pos + s.end
                while b > a and text[b - 1].isspace():
                    b -= 1
                if b <= a:
                    continue
                if spans and not _WORD.search(text[a:b]):
                    # 글자·숫자 없는 조각(이모지·기호만)은 앞 문장에 붙인다
                    p = spans[-1]
                    spans[-1] = Span(p.index, p.start, to_utf16(text, b), text[_py(text, p.start):b])
                    continue
                spans.append(Span(len(spans), to_utf16(text, a), to_utf16(text, b), text[a:b]))
        pos += len(line) + 1
    return spans


_WORD = re.compile(r"[0-9A-Za-z가-힣]")


def _py(text: str, u16: int) -> int:
    """UTF-16 위치 → 파이썬 위치"""
    n = 0
    for i, ch in enumerate(text):
        if n >= u16:
            return i
        n += 2 if ord(ch) > 0xFFFF else 1
    return len(text)


def split(text: str, method: Optional[str] = None) -> List[Span]:
    """method: 'kiwi' | 'regex' | None(설치돼 있으면 kiwi)"""
    if method == "regex" or (method is None and not kiwi_available()):
        return split_regex(text)
    return split_kiwi(text)
