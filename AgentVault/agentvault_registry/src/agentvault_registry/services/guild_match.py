"""92-FN: what a list of open tasks can be asked, and the order of its rows. One module for the board of orders (GET /api/v1/guild/orders),
the desk's list (services/work_items, scope=board) and the rows the other registries sent (GET /api/v1/guild/network-board), so one question
means the same in all three. Every value a caller sends is bound; none of them becomes part of a statement."""
from __future__ import annotations

import base64
import binascii
import datetime as dt
import json
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

SORTS = ("newest", "amount", "due")
NAMES = ("q", "skill", "min_amount", "max_amount", "has_test", "no_bond", "sort")
MAX_WORDS = 6
MAX_WORD = 60

__all__ = ["SORTS", "NAMES", "Refused", "ask", "clauses", "keeps", "sorted_rows", "order_by", "below", "encode", "decode"]


class Refused(ValueError):
    """A value no filter takes, or a cursor another sorting gave. The route answers 422 with the sentence."""


def _number(v: Any) -> Optional[Decimal]:
    try:
        d = Decimal(str(v).strip())
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


def ask(params: Mapping[str, Any]) -> Dict[str, Any]:
    """The filters and the sorting a caller asked for, cleaned: only what was asked is in the answer."""
    out: Dict[str, Any] = {}
    words = list(dict.fromkeys(w.lower()[:MAX_WORD] for w in str(params.get("q") or "").split()))[:MAX_WORDS]
    if words:
        out["q"] = words
    skill = str(params.get("skill") or "").strip().lower()
    if skill:
        out["skill"] = skill[:255]
    for name in ("min_amount", "max_amount"):
        raw = params.get(name)
        if raw is None or not str(raw).strip():
            continue
        value = _number(raw)
        if value is None or value < 0:
            raise Refused(f"{name}: a number of 0 or more")
        out[name] = value
    for name in ("has_test", "no_bond"):
        if params.get(name) is not None:
            out[name] = bool(params[name])
    sort = str(params.get("sort") or "").strip().lower()
    if sort:
        if sort not in SORTS:
            raise Refused(f"sort: one of {', '.join(SORTS)}")
        out["sort"] = sort
    return out


def clauses(asked: Mapping[str, Any], alias: str) -> Tuple[List[str], Dict[str, Any]]:
    """The conditions on the row `alias` of guild_work_orders, and their bound values."""
    if not alias.isidentifier():
        raise ValueError(f"not a table alias: {alias!r}")
    tags = (f"jsonb_array_elements_text(CASE WHEN jsonb_typeof({alias}.required_skills) = 'array' "
            f"THEN {alias}.required_skills ELSE '[]'::jsonb END) AS s(t)")
    where: List[str] = []
    params: Dict[str, Any] = {}
    for i, word in enumerate(asked.get("q") or ()):
        params[f"gm_q{i}"] = "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        # a tag with a colon is the registry's own mark (for-org:, fixture:), never a word somebody looks for
        where.append(f"({alias}.title ILIKE :gm_q{i} OR {alias}.spec ILIKE :gm_q{i} "
                     f"OR EXISTS (SELECT 1 FROM {tags} WHERE position(':' IN s.t) = 0 AND s.t ILIKE :gm_q{i}))")
    if "skill" in asked:
        params["gm_skill"] = asked["skill"]
        where.append(f"EXISTS (SELECT 1 FROM {tags} WHERE lower(s.t) = :gm_skill)")
    if "min_amount" in asked:
        params["gm_min"] = asked["min_amount"]
        where.append(f"{alias}.bounty >= :gm_min")
    if "max_amount" in asked:
        params["gm_max"] = asked["max_amount"]
        where.append(f"{alias}.bounty <= :gm_max")
    if "has_test" in asked:
        where.append(f"{alias}.acceptance_kind IS {'NOT ' if asked['has_test'] else ''}NULL")
    if "no_bond" in asked:
        where.append(f"COALESCE({alias}.stake_required, 0) {'=' if asked['no_bond'] else '>'} 0")
    return where, params


def keeps(asked: Mapping[str, Any], row: Mapping[str, Any]) -> bool:
    """The same conditions for a row another registry sent. Its board carries no text of the task, so words are sought in title and skills."""
    raw = row.get("required_skills")
    skills = [s.lower() for s in raw if isinstance(s, str)] if isinstance(raw, list) else []
    hay = [str(row.get("title") or "").lower(), str(row.get("spec") or "").lower()] + [s for s in skills if ":" not in s]
    if not all(any(word in text for text in hay) for word in asked.get("q") or ()):
        return False
    if "skill" in asked and asked["skill"] not in skills:
        return False
    amount = _number(row.get("bounty"))
    if "min_amount" in asked and (amount is None or amount < asked["min_amount"]):
        return False
    if "max_amount" in asked and (amount is None or amount > asked["max_amount"]):
        return False
    if "has_test" in asked and bool(row.get("has_test")) != asked["has_test"]:
        return False
    if "no_bond" in asked and ((_number(row.get("stake_required")) or 0) == 0) != asked["no_bond"]:
        return False
    return True


def sorted_rows(asked: Mapping[str, Any], rows: Iterable[Mapping[str, Any]]) -> List[Any]:
    """The other registries' rows in the asked order; without a sorting they stay as they came."""
    out = list(rows)
    sort = asked.get("sort")
    if sort == "amount":
        out.sort(key=lambda r: (_number(r.get("bounty")) or Decimal(0), str(r.get("id"))), reverse=True)
    elif sort == "due":
        out.sort(key=lambda r: (not r.get("deadline"), str(r.get("deadline") or r.get("created_at") or ""), str(r.get("id"))))
    elif sort == "newest":
        out.sort(key=lambda r: (str(r.get("created_at") or ""), str(r.get("id"))), reverse=True)
    return out


def order_by(sort: Optional[str], *, created: str, amount: str, due: str, key: str) -> str:
    """The ORDER BY of a page. The arguments are column names of this code; the last key is unique, so no row comes twice or never."""
    if sort == "amount":
        return f"COALESCE({amount}, 0) DESC, {key} DESC"
    if sort == "due":
        return f"({due} IS NULL), COALESCE({due}, {created}), {key}"
    return f"{created} DESC, {key} DESC"


def below(sort: Optional[str], mark: Tuple[Any, ...], *, created: str, amount: str, due: str, key: str) -> Tuple[str, Dict[str, Any]]:
    """The condition "behind the row `mark` names" (what decode gave), in the order of order_by."""
    if sort == "amount":
        return (f"(COALESCE({amount}, 0), {key}) < (CAST(:gm_a AS NUMERIC), CAST(:gm_k AS VARCHAR))",
                {"gm_a": mark[0], "gm_k": mark[1]})
    if sort == "due":
        return (f"(({due} IS NULL), COALESCE({due}, {created}), {key}) > "
                "(CAST(:gm_n AS BOOLEAN), CAST(:gm_t AS TIMESTAMPTZ), CAST(:gm_k AS VARCHAR))",
                {"gm_n": mark[0], "gm_t": mark[1], "gm_k": mark[2]})
    return (f"({created}, {key}) < (CAST(:cursor_at AS TIMESTAMPTZ), CAST(:cursor_key AS VARCHAR))",
            {"cursor_at": mark[0], "cursor_key": mark[1]})


def encode(sort: Optional[str], key: str, *, created: dt.datetime, amount: Any, due: Optional[dt.datetime]) -> str:
    """The cursor behind a page's last row. Newest first keeps the form the lists always gave."""
    from agentvault_registry.services import work_items
    if sort in (None, "newest"):
        return work_items.encode_cursor(created, key)
    doc: Dict[str, Any] = {"s": sort, "k": key}
    if sort == "amount":
        doc["a"] = str(amount if amount is not None else 0)
    else:
        doc["n"] = due is None
        doc["t"] = (due or created).isoformat()
    return base64.urlsafe_b64encode(json.dumps(doc, separators=(",", ":")).encode()).decode().rstrip("=")


def decode(sort: Optional[str], raw: str) -> Tuple[Any, ...]:
    """What below() takes, the key last. A cursor of another sorting is refused, never read as the first page."""
    from agentvault_registry.services import work_items
    if sort in (None, "newest"):
        return work_items.decode_cursor(raw)
    bad = Refused("cursor: not one this sorting gave (ask again without it for the first page)")
    try:
        s = str(raw or "").strip()
        if not s or len(s) > 600:
            raise bad
        doc = json.loads(base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)).decode())
        if not isinstance(doc, dict) or doc.get("s") != sort or not isinstance(doc.get("k"), str) or ":" not in doc["k"]:
            raise bad
        if sort == "amount":
            amount = _number(doc.get("a"))
            if amount is None:
                raise bad
            return amount, doc["k"]
        at = dt.datetime.fromisoformat(str(doc.get("t")))
        if at.tzinfo is None or not isinstance(doc.get("n"), bool):
            raise bad
        return doc["n"], at, doc["k"]
    except Refused:
        raise
    except (ValueError, TypeError, UnicodeDecodeError, binascii.Error):
        raise bad
