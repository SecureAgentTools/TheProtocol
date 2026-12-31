"""91-CA A9: what an approval's act will do, as its card shows it and its use repeats it (`act_facts`).

The asker's program states the facts. The registry records them with the request (inside the digest the decision signs), shows them to who
decides, and opens the act only when the use comes with the same ones. It cannot know that the facts are true, only that what was read is
what comes with the use. Plain words only: no key it does not know, no address, no character that reads differently from what it is, so
the field is no second place for free text. Pure (no database)."""
from __future__ import annotations

import datetime as _dt
import re
import unicodedata
from typing import Any, List, Optional

KEYS = ("does", "where", "version", "way_back", "starts")
DOES_MAX = 6
LINE_MAX = 160
WHERE_MAX = 12
NAME_MAX = 60
WAY_BACK_MAX = 200
BYTES_MAX = 2000        # as chat_approvals.canonical() writes it

# the routes' answer to a page that did not draw what it approves; the MCP tools say it their own way, so both read it here
UNSEEN = "This page is older than what this card says. Reload it, then try again. Nothing was decided."

_TITLES = {"where": "Where", "version": "Version", "way_back": "Way back", "starts": "Starts"}
# A link, a mail or chat address, a DID, a network address, or a host name under a common ending. File names (run.sh, main.py,
# compose.yml) are not addresses.
_ADDRESS = re.compile(
    r"[a-z][a-z0-9+.\-]*://|\bwww\.|\bmailto:|\bdid:[a-z0-9]+:"
    r"|[^\s@]+@[^\s@]+\.[^\s@]+"
    r"|\b(?:\d{1,3}\.){3}\d{1,3}\b"
    r"|\b[a-z0-9\-]+(?:\.[a-z0-9\-]+)*\.(?:com|net|org|cloud|io|app|dev|ai|eu|de|uk|fr|nl|ru|cn|info|biz|xyz|co|me|ly|gg)\b",
    re.IGNORECASE)


class ActFactsError(ValueError):
    """Facts that cannot stand; its text says which part and why."""


def _line(value: Any, what: str, limit: int) -> str:
    """One line of plain words: whitespace runs become one space, 1 to `limit` characters."""
    if not isinstance(value, str):
        raise ActFactsError(f"{what} is a line of words")
    text = " ".join(value.split())
    if not 1 <= len(text) <= limit:
        raise ActFactsError(f"{what} is 1 to {limit} characters")
    if any(unicodedata.category(ch).startswith("C") for ch in text):       # control, direction marks, unassigned
        raise ActFactsError(f"{what} holds a character that is not plain text")
    if _ADDRESS.search(text):
        raise ActFactsError(f"{what} names an address; facts are plain words, no links, mail addresses, DIDs or host names")
    return text


def _starts(value: Any) -> str:
    if isinstance(value, str):
        try:
            at = _dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            at = None
        if at is not None and at.tzinfo is not None:
            return at.astimezone(_dt.timezone.utc).isoformat()
    raise ActFactsError("act_facts.starts is an ISO 8601 time with its zone, such as 2027-01-04T05:05:00Z, or null")


def normalize(raw: Any) -> Optional[dict]:
    """The facts as recorded, every key present, or None for none. ActFactsError says what cannot stand. The size limit is the caller's
    (chat_approvals.normalize_act_facts), which knows canonical()."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ActFactsError("act_facts is an object: does, way_back and, where they apply, where, version and starts")
    unknown = sorted(str(k)[:40] for k in raw if k not in KEYS)
    if unknown:
        raise ActFactsError(f"act_facts knows {', '.join(KEYS)}; not {', '.join(unknown[:5])}")
    does = raw.get("does")
    if not isinstance(does, list) or not 1 <= len(does) <= DOES_MAX:
        raise ActFactsError(f"act_facts.does is a list of 1 to {DOES_MAX} lines: what the act will do")
    where = raw.get("where")
    where = [] if where is None else where
    if not isinstance(where, list) or len(where) > WHERE_MAX:
        raise ActFactsError(f"act_facts.where is a list of up to {WHERE_MAX} names")
    version = raw.get("version")
    if version is not None:
        if not isinstance(version, dict) or set(version) != {"from", "to"}:
            raise ActFactsError("act_facts.version is {\"from\": ..., \"to\": ...} or null")
        version = {k: _line(version[k], f"act_facts.version.{k}", NAME_MAX) for k in ("from", "to")}
    way_back = _line(raw.get("way_back"), "act_facts.way_back", WAY_BACK_MAX)
    if way_back != "None" and not (way_back.startswith("Yes: ") and len(way_back) > 5):
        raise ActFactsError("act_facts.way_back is \"None\" or begins with \"Yes: \" and says the way")
    starts = raw.get("starts")
    return {
        "does": [_line(x, f"act_facts.does line {i}", LINE_MAX) for i, x in enumerate(does, 1)],
        "where": [_line(x, f"act_facts.where name {i}", NAME_MAX) for i, x in enumerate(where, 1)],
        "version": version,
        "way_back": way_back,
        "starts": None if starts is None else _starts(starts),
    }


def _said(value: Any) -> str:
    if value is None or value == []:
        return "nothing"
    if isinstance(value, list):
        return "\"" + ", ".join(str(v) for v in value) + "\""
    if isinstance(value, dict):
        return f"\"{value.get('from')} to {value.get('to')}\""
    return f"\"{value}\""


def difference(shown: dict, sent: dict) -> Optional[str]:
    """Where the act's facts first differ from the card's, in the card's order; None when they say the same."""
    a: List[str] = list(shown.get("does") or [])
    b: List[str] = list(sent.get("does") or [])
    for i in range(max(len(a), len(b))):
        x, y = (a[i] if i < len(a) else None), (b[i] if i < len(b) else None)
        if x != y:
            return f"line {i + 1} of \"What it will do\": the card says {_said(x)}, the act says {_said(y)}"
    for key, title in _TITLES.items():
        if shown.get(key) != sent.get(key):
            return f"\"{title}\": the card says {_said(shown.get(key))}, the act says {_said(sent.get(key))}"
    return None if shown == sent else "a part this registry does not name"


def refusal(shown: Optional[dict], sent: Optional[dict]) -> Optional[str]:
    """Why a use bringing `sent` may not open the act of a card that showed `shown`, or None when it may."""
    if shown is None:
        return None if sent is None else "this card showed no facts, and the use brought act_facts: nothing opened"
    if sent is None:
        first = (shown.get("does") or [""])[0]
        return f"this card showed what the act will do (\"{first}\"): the use must bring the same act_facts. Nothing opened"
    where = difference(shown, sent)
    return None if where is None else f"the act is not what the card showed, at {where}. Nothing opened"
