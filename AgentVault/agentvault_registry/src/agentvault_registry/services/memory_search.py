"""V0692 92-M3: the search in a memory (design 3.4): the words of each entry, and the ranking over them.

Our own ranking, because no language may be assumed and the database's own found the right note far less often: rare words
count more, words that stand in half of all entries or more not at all (where there are more than 30), the title counts, and a
long entry has no advantage (BM25). Endings stay. A name such as price_list.py is kept whole and in its parts, and only a
script written without spaces is cut, into pairs of characters.

Who asks may say the same thing in several ways (92-M3c): each is searched by itself and the lists become one by reciprocal
rank: an entry gains by every list it stands in, the more the higher it stands there.

The table memory_words is written in the transaction that writes the entry and emptied with it when the entry is erased. All
that is counted, is counted over the lanes searched: a lane that somebody may not read never shows, not even in a count.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from operator import itemgetter
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from sqlalchemy import bindparam, text

from .memory_text import _UNSPACED

WORD_MOST = 80              # a longer run of letters is cut: in the entry and in the question alike
ASKED_MOST = 60             # the rarest words of a question, or of an entry that asks for its like
TITLE_WEIGHT = 2
K1, B = 1.4, 0.75
HALF_FROM = 30              # in a memory of at most so many entries no word is so common that it is left out
ALIKE = 0.35                # how much of an entry's rare words another one must hold to be named as alike
SHOWN_MOST = 20
WAYS_MOST = 6               # the wordings of one question that are searched at once
FUSED = 2                   # several lists as one: place p adds 1/(FUSED + p). Small, so that one high place counts

_CHUNK = re.compile(rf"[{_UNSPACED}]+|[^\W_{_UNSPACED}]+(?:[._/\-][^\W_{_UNSPACED}]+)*")
_NO_SPACES = re.compile(rf"[{_UNSPACED}]")
_PART = re.compile(r"[^\W_]+")
_HUMP = re.compile(r"[a-z][A-Z]")
_CAMEL = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")


def by_of(author: str, me: Optional[str]) -> str:
    """Who wrote an entry, as its reader is told."""
    return "owner" if author == "owner" else "self" if author == me else "household"


def words(value: str) -> List[str]:
    """The words of a text as the table keeps them."""
    out: List[str] = []
    for found in _CHUNK.finditer(value or ""):
        chunk = found.group()
        if _NO_SPACES.match(chunk):
            out.extend(chunk[i:i + 2] for i in range(max(1, len(chunk) - 1)))
            continue
        out.append(chunk.casefold())
        parts = _PART.findall(chunk)
        if len(parts) > 1:
            out.extend(p.casefold() for p in parts)
        for part in parts:
            if _HUMP.search(part):
                out.extend(c.casefold() for c in _CAMEL.findall(part))
    return [w[:WORD_MOST] for w in out]


def counted(title: Optional[str], body: Optional[str]) -> "Counter[str]":
    """How often each word stands in an entry; a word of the title counts twice."""
    out = Counter(words(body or ""))
    for word in words(title or ""):
        out[word] += TITLE_WEIGHT
    return out


def rare(df: Mapping[str, int], entries: int, most: int = ASKED_MOST, telling: bool = False) -> List[str]:
    """The words of a question that say something, the rarest first. `telling`: a word in half of the entries says nothing in a
    small memory either, where a question still finds it but nobody is told that an entry fits because of it."""
    found = [(n, w) for w, n in df.items() if n > 0 and not ((telling or entries > HALF_FROM) and n * 2 >= entries)]
    return [w for _n, w in sorted(found)[:most]]


def weight(n: int, entries: int) -> float:
    return math.log(1 + (entries - n + 0.5) / (n + 0.5))


def adds_of(df: Mapping[str, int], rows: Iterable[Tuple[int, str, int, int]], entries: int,
            length: float) -> Dict[str, List[Tuple[int, float]]]:
    """By word, what each row adds to its entry's score: counted once, however many wordings ask for the word. `rows` are
    (entry, word, times, the entry's words), `length` the mean number of words of an entry."""
    out: Dict[str, List[Tuple[int, float]]] = {}
    worth: Dict[str, float] = {}
    norms: Dict[int, float] = {}
    mean = max(length, 1.0)
    for entry, word, times, its_length in rows:
        norm = norms.get(its_length)
        if norm is None:
            norm = norms[its_length] = K1 * (1 - B + B * its_length / mean)
        value = worth.get(word)
        if value is None:
            value = worth[word] = weight(df[word], entries) * (K1 + 1)
            out[word] = []
        out[word].append((entry, value * times / (times + norm)))
    return out


def best_first(adds: Mapping[str, Sequence[Tuple[int, float]]], asked: Iterable[str]) -> List[Tuple[int, float]]:
    """[(entry, score)] for the words asked, best first."""
    scores: Dict[int, float] = {}
    for word in asked:
        for entry, value in adds.get(word, ()):
            scores[entry] = scores.get(entry, 0.0) + value
    return sorted(scores.items(), key=itemgetter(1, 0), reverse=True)


def rank(df: Mapping[str, int], rows: Iterable[Tuple[int, str, int, int]], entries: int, length: float) -> List[Tuple[int, float]]:
    """[(entry, score)] for all the words of `rows`, best first."""
    adds = adds_of(df, rows, entries, length)
    return best_first(adds, adds)


def joined(lists: Sequence[Sequence[Tuple[int, float]]]) -> List[int]:
    """Several ranked lists as one: an entry adds 1/(FUSED + place) for each list it stands in. A tie goes to the one more lists
    found, then to the better score. One list stays as it is."""
    if len(lists) == 1:
        return [entry for entry, _score in lists[0]]
    got: Dict[int, List[float]] = {}                 # entry: [the sum, the lists it stands in, its best score]
    for ranked in lists:
        for place, (entry, score) in enumerate(ranked, FUSED + 1):
            one = got.get(entry)
            if one is None:
                got[entry] = [1.0 / place, 1, score]
            else:
                one[0] += 1.0 / place
                one[1] += 1
                if score > one[2]:
                    one[2] = score
    return sorted(got, key=lambda e: (*got[e], e), reverse=True)


# ── the table ────────────────────────────────────────────────────────────────

async def index(db: Any, entry_id: int, lane_id: str, title: Optional[str], body: Optional[str]) -> None:
    """The entry's words as they stand now, in the writer's transaction. None of either empties them."""
    found = counted(title, body)
    await forget(db, [entry_id])
    if found:
        await db.execute(text("INSERT INTO memory_words (entry_id, lane_id, word, n) VALUES (:e, :l, :w, :n)"),
                         [{"e": entry_id, "l": lane_id, "w": w, "n": n} for w, n in found.items()])
    await db.execute(text("UPDATE memory_entries SET word_count = :n WHERE id = :e"), {"n": sum(found.values()), "e": entry_id})


async def forget(db: Any, entry_ids: Sequence[int]) -> None:
    await db.execute(text("DELETE FROM memory_words WHERE entry_id IN :i").bindparams(bindparam("i", expanding=True)),
                     {"i": list(entry_ids)})


# ── asking ───────────────────────────────────────────────────────────────────

_IN_FORCE = "e.account_id = :a AND e.lane_id IN :l AND e.status = 'force'"


def _statement(sql: str, *lists: str) -> Any:
    return text(sql).bindparams(*(bindparam(name, expanding=True) for name in lists))


async def _count(db: Any, values: Mapping[str, Any], skip: Sequence[int]) -> Tuple[int, float]:
    """How many entries are searched, and their mean number of words."""
    total = (await db.execute(_statement(f"SELECT COUNT(*), COALESCE(SUM(e.word_count), 0) FROM memory_entries e WHERE {_IN_FORCE}"
                                         + (" AND e.id NOT IN :s" if skip else ""), "l", *(["s"] if skip else [])), dict(values))).one()
    return int(total[0]), (float(total[1]) / total[0] if total[0] else 0.0)


async def _scored(db: Any, account: int, lane_ids: Sequence[str], asked: Sequence[Sequence[str]], skip: Sequence[int],
                  telling: bool = False) -> Tuple[List[List[Tuple[int, float]]], Dict[str, int], int, List[List[str]], List[Tuple[int, str, int, int]]]:
    """For each question's words in `asked`: (best first, each word's entries, entries searched, the words that counted, their
    rows). The table is read once for all of them."""
    none = [[] for _ in asked]
    every = sorted({w for one in asked for w in one})
    if not lane_ids or not every:
        return none, {}, 0, none, []
    values: Dict[str, Any] = {"a": account, "l": list(lane_ids), "w": every}
    if skip:
        values["s"] = list(skip)
    extra = " AND e.id NOT IN :s" if skip else ""
    lists = ["l", "w"] + (["s"] if skip else [])
    entries, length = await _count(db, {k: v for k, v in values.items() if k != "w"}, skip)
    if not entries:
        return none, {}, 0, none, []
    df = {r[0]: int(r[1]) for r in (await db.execute(_statement(
        "SELECT w.word, COUNT(*) FROM memory_words w JOIN memory_entries e ON e.id = w.entry_id "
        f"WHERE w.lane_id IN :l AND w.word IN :w AND {_IN_FORCE}{extra} GROUP BY w.word", *lists), values)).all()}
    said = [rare({w: df[w] for w in set(one) if w in df}, entries, telling=telling) for one in asked]
    wanted = sorted({w for one in said for w in one})
    if not wanted:
        return none, df, entries, said, []
    rows = (await db.execute(_statement(
        "SELECT w.entry_id, w.word, w.n, e.word_count FROM memory_words w JOIN memory_entries e ON e.id = w.entry_id "
        f"WHERE w.lane_id IN :l AND w.word IN :w AND {_IN_FORCE}{extra}", *lists), {**values, "w": wanted})).all()
    adds = adds_of(df, rows, entries, length)
    return [best_first(adds, one) for one in said], df, entries, said, rows


async def find(db: Any, account: int, lane_ids: Sequence[str], *questions: str, most: int, skip: Sequence[int] = (),
               telling: bool = False) -> List[int]:
    """The ids of the entries in force that fit a question, best first, in these lanes alone. Several wordings of it may be
    given."""
    ways = list(dict.fromkeys(questions))
    best = (await _scored(db, account, lane_ids, [words(q) for q in ways], skip, telling))[0]
    return joined(best)[:most]


async def alike(db: Any, account: int, lane_ids: Sequence[str], title: Optional[str], body: Optional[str], *, skip: Sequence[int],
                most: int = 3) -> List[int]:
    """Entries that sound like these words: they hold at least `ALIKE` of the weight of its rare words, the best first."""
    asked = list(counted(title, body))
    ranked, df, entries, chosen, rows = await _scored(db, account, lane_ids, [asked], skip)
    best, said = ranked[0], chosen[0]
    if not best:
        return []
    mine: Dict[str, float] = {w: weight(df.get(w, 0), entries) for w in said}
    full = sum(mine.values()) + sum(weight(0, entries) for w in set(asked) - set(df))
    holds: Dict[int, float] = {}
    for entry, word, _n, _length in rows:
        holds[entry] = holds.get(entry, 0.0) + mine[word]
    return [entry for entry, _score in best if holds[entry] >= ALIKE * full][:most]


async def rows_of(db: Any, account: int, ids: Sequence[int]) -> List[Dict[str, Any]]:
    """The entries with their lanes' names, in the order of `ids`."""
    if not ids:
        return []
    found = {r["id"]: dict(r) for r in (await db.execute(_statement(
        "SELECT e.id, e.lane_id, l.name AS lane_name, e.kind, e.title, e.author, e.marks FROM memory_entries e "
        "JOIN memory_lanes l ON l.id = e.lane_id WHERE e.account_id = :a AND e.id IN :i", "i"),
        {"a": account, "i": list(ids)})).mappings().all()}
    return [found[i] for i in ids if i in found]
