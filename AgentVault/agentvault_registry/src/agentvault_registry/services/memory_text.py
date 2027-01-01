"""V0692 92-M2: what a memory entry may not hold, and when it repeats somebody else's words (design 3.6 and 3.7). Pure.

Refused at the door: logins and keys, known by their shape with the check rooms have today, mail addresses and phone numbers.
A run of eight words is what the mark for a stranger's words compares: none of our own notes shared one with a foreign text by
accident, every copied line did (design 3.6). A character of a script that is written without spaces counts as half a word.
"""
from __future__ import annotations

import hashlib
import re
from typing import Iterable, List, Optional, Sequence, Set, Tuple

RUN_WORDS = 8
POINTER = "[words of a stranger, see the entry]"
ERASED_WORDS = "[erased words]"

_MAIL = re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b")
_PHONE_ABROAD = re.compile(r"(?<![\w.])\+\d(?:[ ().\-/]{0,2}\d){7,}")
_PHONE_HOME = re.compile(r"(?<![\w.:/\-+])\(?0\d{1,4}\)?[ /\-]\d{2,}(?:[ \-]\d{2,})*(?![\w.])")

_UNSPACED = "\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
_TOKEN = re.compile(rf"[{_UNSPACED}]|[^\W_{_UNSPACED}]+(?:['\u2019][^\W_{_UNSPACED}]+)*")
_HALF = re.compile(rf"^[{_UNSPACED}]$")


def refusal(text: str) -> Optional[str]:
    """What the text holds that a memory refuses, in words for the writer, or None."""
    from .chat_media import _holds_a_credential      # the check rooms have today, one definition
    if _holds_a_credential(text):
        return "a login or a key"
    if _MAIL.search(text):
        return "a mail address"
    if _PHONE_ABROAD.search(text) or any(sum(ch.isdigit() for ch in m.group()) >= 9 for m in _PHONE_HOME.finditer(text)):
        return "a phone number"
    return None


def runs(text: str) -> List[Tuple[str, int, int]]:
    """Every run of eight words of the text: (hash, from, to) in characters."""
    tokens = [(m.group().casefold(), m.start(), m.end(), 0.5 if _HALF.match(m.group()) else 1.0) for m in _TOKEN.finditer(text or "")]
    out: List[Tuple[str, int, int]] = []
    for i in range(len(tokens)):
        weight, j = 0.0, i
        while j < len(tokens) and weight < RUN_WORDS:
            weight += tokens[j][3]
            j += 1
        if weight < RUN_WORDS:
            break
        key = " ".join(t[0] for t in tokens[i:j])
        out.append((hashlib.sha256(key.encode("utf-8")).hexdigest()[:32], tokens[i][1], tokens[j - 1][2]))
    return out


def hashes(text: str) -> Set[str]:
    return {h for h, _a, _b in runs(text)}


def merged(spans: Iterable[Tuple[int, int]]) -> List[Tuple[int, int]]:
    out: List[Tuple[int, int]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def spans_of(text: str, foreign: Set[str]) -> List[Tuple[int, int]]:
    """Where the text repeats one of the foreign runs."""
    return merged((a, b) for h, a, b in runs(text) if h in foreign)


def phrase_spans(text: str, phrase: str) -> List[Tuple[int, int]]:
    """Where the text holds all of a phrase's words in its order, however few they are."""
    have = [(m.group().casefold(), m.start(), m.end()) for m in _TOKEN.finditer(text or "")]
    want = [m.group().casefold() for m in _TOKEN.finditer(phrase or "")]
    if not want:
        return []
    return merged((have[i][1], have[i + len(want) - 1][2]) for i in range(len(have) - len(want) + 1)
                  if [t[0] for t in have[i:i + len(want)]] == want)


def cut(text: str, spans: Sequence[Tuple[int, int]]) -> str:
    """The text with these words taken out."""
    out, at = [], 0
    for a, b in merged(spans):
        out.append(text[at:a])
        out.append(ERASED_WORDS)
        at = b
    out.append(text[at:])
    return "".join(out)


def after_cut(a: int, b: int, spans: Sequence[Tuple[int, int]]) -> Optional[Tuple[int, int]]:
    """Where the span a..b of a text stands after `cut`, or None where all of it was taken out."""
    cuts = merged(spans)
    if any(c <= a and b <= d for c, d in cuts):
        return None

    def at(position: int, end: bool) -> int:
        shift = 0
        for c, d in cuts:
            if position <= c:
                break
            if position < d:
                return c + shift + (len(ERASED_WORDS) if end else 0)
            shift += len(ERASED_WORDS) - (d - c)
        return position + shift

    return at(a, False), at(b, True)


def without(text: str, spans: Sequence[Tuple[int, int]]) -> str:
    """The text with a pointer in the place of each span."""
    out, at = [], 0
    for a, b in merged(spans):
        out.append(text[at:a])
        out.append(POINTER)
        at = b
    out.append(text[at:])
    return "".join(out)
