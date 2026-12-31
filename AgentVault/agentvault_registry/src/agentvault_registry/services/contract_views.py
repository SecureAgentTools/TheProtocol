"""V0689 89-CS: what a page needs of a contract without a second call per row.

Its parts, what is paid and what is still held, whose turn it is, whether it is overdue, what it wants of the one who reads it, how it ended,
its two parties by name, and the figures per group. `PAID` and `HELD` are the one definition: the rows of a list, the sums above it and the
work list's contract rows come from the same expressions, so a page never shows a sum its rows do not carry.

The four groups do not overlap, so their figures add up to everything: `yours` (the contract wants an act of the reader), `running` (open or
under way and nothing is wanted of the reader), `disputed`, `ended`.

A replica (a contract held on another registry) carries its status, its parties and its total, and, since V0689 89-CX, what was agreed: the terms
and the parts with their state, what is paid and held, whose turn it is and how it ended, as its home says them (`agreed_of`, signed and fetched
by services/contract_xframe). A copy from a home that does not send it has none of this: it reads as null, never as 0.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import math
import re
from decimal import Decimal
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from fastapi import HTTPException, status
from sqlalchemy import text

from . import hand_again     # 90-HA: a part a failed test leaves open is the provider's turn

GROUPS = ("yours", "running", "disputed", "ended")
OPEN = ("draft", "offered", "agreed", "in_progress")       # not ended and not disputed
WORKING = ("agreed", "in_progress")
ENDED = ("completed", "cancelled", "expired", "settled", "failed")

# a part whose units are in the escrow and not on their way out: the rule contract_settlement.still_held reads
OPEN_PART = "status NOT IN ('released','cancelled','releasing')"

# what has left the escrow to the provider's side: the released parts, and the provider's share of a ruling's split (`c` is the contract)
PAID = ("(COALESCE((SELECT SUM(m.amount) FROM contract_milestones m WHERE m.contract_id = c.id AND m.status = 'released'), 0)"
        " + COALESCE((SELECT SUM(CAST(e.payload ->> 'provider_amt' AS NUMERIC)) FROM contract_events e"
        " WHERE e.contract_id = c.id AND e.event_type = 'resolved'), 0))")
HELD = ("(CASE WHEN c.escrow_ref IS NULL THEN 0 ELSE COALESCE((SELECT SUM(m.amount) FROM contract_milestones m"
        f" WHERE m.contract_id = c.id AND m.{OPEN_PART}), 0) END)")

# a draft its client deleted before it was ever sent (`c` is the contract): it appears in no list
DELETED_DRAFT = ("(c.status = 'cancelled' AND EXISTS (SELECT 1 FROM contract_events e WHERE e.contract_id = c.id "
                 "AND e.event_type = 'cancelled' AND e.payload ->> 'phase' = 'draft'))")

# a part whose payment did not go through and waits for an administrator (`m` is the part)
ON_HOLD = ("(m.status = 'releasing' AND EXISTS (SELECT 1 FROM contract_events e WHERE e.contract_id = m.contract_id "
           "AND e.event_type IN ('release_failed', 'release_held') AND e.payload ->> 'held_for' = 'admin' "
           "AND CAST(e.payload ->> 'seq' AS INTEGER) = m.seq))")

# the key of a replica's payload under which its home says what was agreed, and the most it carries
AGREED = "agreed"
AGREED_MAX_BYTES = 64 * 1024
# beside it: this registry checked the block. Only a block so marked is read (a release that did not know the block stored it unchecked)
CHECKED = "agreed_checked"


def checked_mark() -> str:
    """The mark's value: only this registry can write it, so a home cannot send it along."""
    from agentvault_registry.config import settings
    return hmac.new(str(settings.API_KEY_SECRET).encode(), b"contract-copy-block-1", hashlib.sha256).hexdigest()[:32]


def checked_block(alias: str) -> str:
    """SQL: the block of a copy (row `alias` of contract_replicas) that this registry has checked, else NULL."""
    return f"(CASE WHEN {alias}.payload ->> '{CHECKED}' = '{checked_mark()}' THEN {alias}.payload -> '{AGREED}' END)"

_REPLICA_COLUMNS = ("r.cid, r.home_registry, r.client_did, r.provider_did, r.title, r.currency, r.total_amount, r.status, r.stale,"
                    " r.created_at, r.updated_at, r.payload->'released_milestones' AS released_milestones")
_PART_KEYS = ("seq", "title", "amount", "status", "due_at", "submitted_at", "released_at", "on_hold", "pr_url", "delivery", "again_until",
              "again_by")
# what a step of the record says of itself to the other side: its words, its part and its sums. Ledger references and the like stay at home
_STEP_KEYS = ("reason", "seq", "phase", "refused", "provider_pct", "provider_amt", "client_amt", "refunded", "amount", "deadline", "delivery",
              "number", "by", "to_worker", "to_payer", "given_back",       # V0691 91-CH2: the ways out and a split
              "kind", "until", "proposal")                                  # 91-CH3: what was proposed, and a signed date
_STEPS = 30

# how long before its date a part asks its provider to hand it in
HAND_IN_AHEAD = "interval '24 hours'"


def _plain(v: Any) -> Optional[str]:
    if v is None:
        return None
    return format(v, "f") if isinstance(v, Decimal) else str(v)      # never an exponent: 0.00000001, not 1E-8


def turn(c: Mapping[str, Any], parts: Optional[Sequence[Mapping[str, Any]]]) -> Optional[str]:
    """Who has to act next: 'client', 'provider', 'ruler', or None (nobody, anybody, the registry itself, or not known here).
    `parts` is None for a replica, whose deliveries this registry does not hold."""
    st = c["status"]
    if st == "draft":
        return "client"
    if st == "offered":
        return "provider" if c.get("provider_did") else None      # an open offer waits for anybody
    if st == "disputed":
        return "ruler"
    if st not in WORKING or parts is None:
        return None
    if (st == "agreed" and not c.get("escrow_ref") and Decimal(str(c.get("total_amount") or 0)) > 0
            and c.get("origin_surface") != "legacy"):
        return None      # the accept is still setting the client's units aside (contract_settlement.SETTING_ASIDE)
    states = {p["status"] for p in parts}
    # 90-HA: a part whose failed test leaves it open is still the provider's to do; any other delivered part waits for the client
    if any(p["status"] == "submitted" and not hand_again.is_open(p.get("again_until")) for p in parts):
        return "client"
    if "releasing" in states:
        return None
    return "provider"


def overdue(c: Mapping[str, Any], now: Optional[dt.datetime] = None) -> bool:
    """Running work past its deadline. Work that ended, waits or stands disputed is not overdue."""
    due = c.get("deadline")
    return bool(due) and c["status"] in WORKING and due < (now or dt.datetime.now(dt.timezone.utc))


def ended_as(st: str, record: Sequence[Mapping[str, Any]]) -> Optional[str]:
    """How an ended contract ended: paid, decided (a ruling or an administrator's split), both (a split both signed), given_back,
    cancelled, withdrawn (by the client, before an accept), refused, expired; None while it has not ended, or when the record does not
    say. `record` holds its events."""
    if st == "expired":
        return "expired"
    if st not in ENDED:
        return None
    kinds = {e["event_type"] for e in record}
    if "split_signed" in kinds:       # V0691 91-CH2: both sides signed how it is divided
        return "both"
    if any(e["event_type"] == "cancelled" and (e.get("given_back") or (_obj(e.get("payload")) or {}).get("given_back")) for e in record):
        return "given_back"
    if kinds & {"resolving", "resolved"}:
        return "decided"
    if "refused" in kinds:
        return "refused"
    if st == "completed":
        return "paid"
    if st == "cancelled":
        # a row of the record names the phase, a step as a read shows it keeps it in its payload
        return "withdrawn" if any(e["event_type"] == "cancelled" and (e.get("phase") or (_obj(e.get("payload")) or {}).get("phase")) == "offer"
                                  for e in record) else "cancelled"
    return None


async def parts_of(db: Any, ids: Sequence[str]) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = {i: [] for i in ids}
    if not ids:
        return out
    rows = (await db.execute(text(
        f"SELECT m.contract_id, m.seq, m.title, m.amount, m.status, m.due_at, m.submitted_at, m.released_at, {ON_HOLD} AS on_hold, "
        "m.delivery_no AS delivery, m.again_until, m.again_by, "      # 90-HA, 91-CH
        "m.deliverable->>'pr_url' AS pr_url "
        "FROM contract_milestones m WHERE m.contract_id = ANY(:ids) ORDER BY m.contract_id, m.seq"), {"ids": list(ids)})).mappings().all()
    for r in rows:
        part = dict(r)
        out[part.pop("contract_id")].append({**part, "amount": _plain(part["amount"])})
    return out


async def _records_of(db: Any, ids: Sequence[str]) -> Dict[str, List[Mapping[str, Any]]]:
    out: Dict[str, List[Mapping[str, Any]]] = {i: [] for i in ids}
    if not ids:
        return out
    rows = (await db.execute(text(
        "SELECT contract_id, event_type, payload ->> 'phase' AS phase, payload ->> 'given_back' AS given_back FROM contract_events "
        "WHERE contract_id = ANY(:ids) AND event_type IN ('refused', 'cancelled', 'resolving', 'resolved', 'split_signed')"),
        {"ids": list(ids)})).mappings().all()
    for r in rows:
        out[r["contract_id"]].append(r)
    return out


async def money_of(db: Any, cid: str) -> Dict[str, Optional[str]]:
    """{paid, held} of one contract held here, by the statement the lists use."""
    row = (await db.execute(text(f"SELECT {PAID} AS paid, {HELD} AS held FROM contracts c WHERE c.id = :c"), {"c": cid})).mappings().first()
    return {"paid": _plain(row["paid"]), "held": _plain(row["held"])} if row else {"paid": None, "held": None}


def _iso(v: Any) -> Any:
    return v.isoformat() if hasattr(v, "isoformat") else v


def _obj(v: Any) -> Any:
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


def _object(v: Any) -> Optional[dict]:
    v = _obj(v)
    return v if isinstance(v, dict) else None


def _fitted(view: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Within AGREED_MAX_BYTES: first what answered proposals listed goes, then the older steps of the record, then the deliveries stay at
    home (their link goes), then the terms; None when even that is too much."""
    def size() -> int:
        return len(json.dumps(view))
    if size() <= AGREED_MAX_BYTES:
        return view
    for one in view.get("proposals") or []:     # V0691 91-CH3: what an answered proposal listed is history; the open one is what gets signed
        terms = one.get("terms")
        if one.get("answer") is not None and isinstance(terms, dict) and "parts" in terms:
            one["terms"] = {**{k: v for k, v in terms.items() if k not in ("parts", "from")}, "parts_at_home": True}
    if size() <= AGREED_MAX_BYTES:
        return view
    view["events"] = view["events"][-5:]
    if size() <= AGREED_MAX_BYTES:
        return view
    from . import contract_test_read as tests
    tests.without_verdicts(view["parts"])      # V0691 91-CH: before the deliveries, which a provider reads more often
    if size() <= AGREED_MAX_BYTES:
        return view
    for p in view["parts"]:
        if p["deliverable"] is not None:
            p["deliverable"], p["deliverable_at_home"] = None, True
    if size() > AGREED_MAX_BYTES:
        view["terms"], view["terms_at_home"] = None, True
        for p in view["parts"]:
            p["terms"] = None
    if size() > AGREED_MAX_BYTES:       # V0691 91-CH: the words of the rounds last: the provider elsewhere reads them here only
        for p in view["parts"]:
            p.pop("changes", None)
    return view if size() <= AGREED_MAX_BYTES else None


async def agreed_of(db: Any, cid: str) -> Optional[Dict[str, Any]]:
    """What was agreed on a contract held here, for the registry of its other side: JSON values only, as it is signed and stored."""
    c = (await db.execute(text("SELECT * FROM contracts WHERE id = :c"), {"c": cid})).mappings().first()
    if c is None:
        return None
    c = dict(c)
    parts = [dict(p) for p in (await db.execute(text(
        f"SELECT m.seq, m.title, m.terms, m.amount, m.status, m.deliverable, m.due_at, m.submitted_at, m.released_at, {ON_HOLD} AS on_hold, "
        "m.delivery_no, m.again_until, m.again_by, m.round_no "
        "FROM contract_milestones m WHERE m.contract_id = :c ORDER BY m.seq"), {"c": cid})).mappings().all()]
    from . import work_steps     # V0691 91-CH: the rounds of changes travel with the part, words included
    rounds = await work_steps.rounds(db, work_steps.PART, cid)
    money = await money_of(db, cid)
    record = (await _records_of(db, [cid]))[cid]
    # V0691 91-CH: each part carries its agreed test, which its provider elsewhere reads here; nothing of it travels for a draft
    from . import contract_test_read as tests
    never_sent = c["status"] == "draft" or (c["status"] == "cancelled" and (await db.execute(
        text("SELECT 1 FROM contracts c WHERE c.id = :c AND " + DELETED_DRAFT), {"c": cid})).first() is not None)
    with_tests = not never_sent and await tests.on_any_part(db, cid)
    steps = []
    for e in (await db.execute(text("SELECT seq, event_type, actor_did, payload, created_at FROM contract_events WHERE contract_id = :c "
                                    "ORDER BY seq DESC LIMIT :n"), {"c": cid, "n": _STEPS})).mappings().all():
        said = _obj(e["payload"]) if e["payload"] is not None else {}
        actor = e["actor_did"]
        if str(actor or "").startswith("admin:"):
            actor = "administrator"      # the other registry reads who, not which one
        steps.append({"seq": int(e["seq"]), "event_type": e["event_type"], "actor_did": actor, "created_at": _iso(e["created_at"]),
                      "payload": {k: said[k] for k in _STEP_KEYS if k in said} if isinstance(said, dict) else {}})
    st = c["status"]
    out_parts = []
    for p in parts:
        delivery = _obj(p["deliverable"])
        test = await tests.for_the_copy(db, cid, int(p["seq"])) if with_tests else {}
        out_parts.append({**test, "seq": int(p["seq"]), "title": p["title"], "terms": _object(p["terms"]), "amount": _plain(p["amount"]), "status": p["status"],
                          "deliverable": delivery, "due_at": _iso(p["due_at"]), "submitted_at": _iso(p["submitted_at"]),
                          "released_at": _iso(p["released_at"]), "on_hold": bool(p["on_hold"]),
                          # 90-HA: the number of the delivery that stands and until when another is taken; a copy without them is of an
                          # earlier release's home, which takes none
                          **({"delivery": int(p["delivery_no"] or 1), "again_until": _iso(p["again_until"])
                              if hand_again.is_open(p["again_until"]) else None} if p["submitted_at"] is not None else {}),
                          **({"again_by": p["again_by"]} if p["again_by"] and hand_again.is_open(p["again_until"]) else {}),
                          **({"round_no": int(p["round_no"]), "changes": [r for r in rounds if r["part"] == int(p["seq"])]}
                             if p["round_no"] else {}),
                          "pr_url": delivery.get("pr_url") if isinstance(delivery, dict) else None})
    from . import contract_ways, work_ways     # V0691 91-CH2: what waits for a signature and what each side can do
    ways = await contract_ways.read(db, c, steps=work_ways.FROM_HOME)
    return _fitted({**ways, "contract_type": c.get("contract_type"), "terms": _object(c.get("terms")), "deadline": _iso(c.get("deadline")),
                    "offer_expires_at": _iso(c.get("offer_expires_at")), "paid": money["paid"], "held": money["held"],
                    "turn": turn(c, parts), "ended_as": ended_as(st, record),
                    "ended_at": _iso(c.get("completed_at") or c.get("cancelled_at") or c.get("updated_at")) if st in ENDED else None,
                    "parts": out_parts, "events": steps[::-1],
                    # V0691 91-CH: says that a part without a test has none, so the other registry can tell it from a copy that carries no test
                    **({"carries_tests": True} if not never_sent else {})})


# The one form a block from another registry may have. The lists cast its sums, dates and numbers in SQL, so one value of another form would
# take a whole page down with it.
_SUM = re.compile(r"[0-9]{1,30}(\.[0-9]{1,30})?\Z")
_WHEN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?(Z|[+-](0[0-9]|1[0-4]):[0-5][0-9])\Z")
_MAX_NUMBER = 2 ** 31 - 1
_MAX_DEPTH = 24


def clean(v: Any) -> bool:
    """Whether a JSON value can be stored and read back: no NUL, no half character, no NaN or endless number, not nested without end."""
    todo = [(v, 0)]
    while todo:
        x, depth = todo.pop()
        if depth > _MAX_DEPTH:
            return False
        if isinstance(x, str):
            if "\x00" in x:
                return False
            try:
                x.encode("utf-8")
            except UnicodeError:
                return False
        elif isinstance(x, float):
            if not math.isfinite(x):
                return False
        elif isinstance(x, dict):
            for k, inner in x.items():
                todo.append((k, depth + 1))
                todo.append((inner, depth + 1))
        elif isinstance(x, list):
            todo.extend((inner, depth + 1) for inner in x)
    return True


def _money(v: Any) -> bool:
    return v is None or (isinstance(v, str) and _SUM.match(v) is not None)


def _date(v: Any) -> bool:
    if v is None:
        return True
    if not isinstance(v, str) or not _WHEN.match(v):
        return False
    try:
        dt.datetime.fromisoformat(v)
    except ValueError:
        return False
    return True


def _number(v: Any) -> bool:
    return type(v) is int and 0 <= v <= _MAX_NUMBER


def _words(v: Any) -> bool:
    return v is None or isinstance(v, str)


def _map(v: Any) -> bool:
    return v is None or isinstance(v, dict)


def _part(p: Any) -> bool:
    return (isinstance(p, dict) and _number(p.get("seq")) and isinstance(p.get("status"), str) and p.get("amount") is not None
            and _money(p.get("amount")) and all(_date(p.get(k)) for k in ("due_at", "submitted_at", "released_at", "again_until"))
            and (p.get("delivery") is None or _number(p.get("delivery")))
            and _words(p.get("title")) and _words(p.get("pr_url")) and _map(p.get("terms"))
            and _map(p.get("test")) and _map(p.get("quantum_test")))


def _step(e: Any) -> bool:
    return (isinstance(e, dict) and _number(e.get("seq")) and isinstance(e.get("event_type"), str) and _words(e.get("actor_did"))
            and _date(e.get("created_at")) and _map(e.get("payload")))


def well_formed(view: Any) -> bool:
    """Whether a block another registry sent can be stored and read."""
    if not isinstance(view, dict) or not clean(view) or len(json.dumps(view)) > AGREED_MAX_BYTES:
        return False
    parts, steps = view.get("parts"), view.get("events", [])
    if not isinstance(parts, list) or not isinstance(steps, list):
        return False
    return (_map(view.get("terms")) and all(_money(view.get(k)) for k in ("paid", "held"))
            and all(_date(view.get(k)) for k in ("deadline", "offer_expires_at", "ended_at"))
            and all(_words(view.get(k)) for k in ("contract_type", "turn", "ended_as"))
            and _map(view.get("ways")) and isinstance(view.get("proposals", []), list)
            and all(isinstance(p, dict) for p in view.get("proposals", []))
            and all(_part(p) for p in parts) and all(_step(e) for e in steps))


def detail_of_replica(view: Any) -> Dict[str, Any]:
    """The parts as the single contract gives them (`milestones`, with their terms and deliveries) and the steps of the record; nothing
    when the home sent neither."""
    view = _obj(view)
    if not isinstance(view, dict) or not isinstance(view.get("parts"), list):
        return {}
    return {"milestones": view["parts"], "events": view.get("events") or [],
            **{k: view[k] for k in ("proposals", "ways") if k in view}}      # V0691 91-CH2


def of_replica(d: Mapping[str, Any], view: Any, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """The keys a row of a contract held elsewhere (`d`: status, client_did, provider_did) gets from what its home said (`view`), or nulls."""
    view = _obj(view)
    if not isinstance(view, dict) or not isinstance(view.get("parts"), list):
        return {"parts": None, "terms": None, "contract_type": None, "deadline": None, "offer_expires_at": None, "paid": None, "held": None,
                "turn": turn(d, None), "overdue": None, "ended_as": "expired" if d["status"] == "expired" else None, "ended_at": None}
    due = view.get("deadline")
    if isinstance(due, str):
        try:
            due = dt.datetime.fromisoformat(due)
        except ValueError:
            due = None
    return {"parts": [{k: p.get(k) for k in _PART_KEYS} for p in view["parts"]], "terms": view.get("terms"),
            "contract_type": view.get("contract_type"), "deadline": view.get("deadline"), "offer_expires_at": view.get("offer_expires_at"),
            "paid": view.get("paid"), "held": view.get("held"), "turn": view.get("turn"),
            "overdue": overdue({"deadline": due, "status": d["status"]}, now), "ended_as": view.get("ended_as"),
            "ended_at": view.get("ended_at")}


async def parties_of(db: Any, contracts: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """{payer, provider} of each contract or replica, in the work list's shape (services/work_items.name_parties), one set of reads."""
    from . import work_items as wi       # here, not above: the work list imports PAID and HELD from this module
    own = [c for c in contracts if not c.get("replica")]
    clients = sorted({c["client_did"] for c in own if c.get("client_did")})
    firms: Dict[str, Any] = {}
    if clients:
        for r in (await db.execute(text("SELECT id, name, treasury_agent_did FROM organizations WHERE treasury_agent_did = ANY(:d) "
                                        "ORDER BY id"), {"d": clients})).all():
            firms.setdefault(r[2], (r[0], r[1]))
    payees = sorted({str(c["payee_org_id"]) for c in own if c.get("payee_org_id")})
    payee_names: Dict[str, str] = {}
    if payees:
        for r in (await db.execute(text("SELECT id, name FROM organizations WHERE CAST(id AS TEXT) = ANY(:i)"), {"i": payees})).all():
            payee_names[str(r[0])] = r[1]
    rows = []
    for c in contracts:
        far = bool(c.get("replica"))
        org = None if far else firms.get(c.get("client_did"))
        payee = None if far else c.get("payee_org_id")
        rows.append({
            "payer_did": c.get("client_did"), "provider_did": c.get("provider_did"),
            "payer_org_id": org[0] if org else None, "payer_org_name": org[1] if org else None,
            "payee_org_id": payee, "payee_org_name": payee_names.get(str(payee)) if payee else None,
            "payer_far": c.get("home_registry") if far else None,
            "provider_far": c.get("home_registry") if far else c.get("counterparty_home_registry"),
            "provider_network": None if far else c.get("provider_home_root"),
        })
    return await wi.name_parties(db, rows)


def _like(words: str) -> str:
    return "%" + words.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _wants(client: str, provider: str) -> str:
    """What a contract held here (`c`) wants of the reader, whose party conditions these are: 'answer' (an offer to them), 'check' (a part
    is handed in and they are the client), 'hand_in' (they are the provider, nothing waits, and the next part is due within a day or late),
    'send' (their own draft), else NULL."""
    from .contract_settlement import SETTING_ASIDE      # here: that module reads OPEN_PART from this one
    # 90-HA: a delivered part waits for the client unless a failed test leaves it open: then it is the provider's to hand in again
    handed = ("EXISTS (SELECT 1 FROM contract_milestones m WHERE m.contract_id = c.id AND m.status = 'submitted' "
              "AND (m.again_until IS NULL OR m.again_until <= now()))")
    open_again = ("EXISTS (SELECT 1 FROM contract_milestones m WHERE m.contract_id = c.id AND m.status = 'submitted' "
                  "AND m.again_until > now())")
    working = "c.status IN ('agreed','in_progress')"
    return (
        "CAST(CASE "
        f"WHEN c.status = 'offered' AND ({provider}) THEN 'answer' "
        f"WHEN {working} AND ({client}) AND {handed} THEN 'check' "
        f"WHEN {working} AND ({provider}) AND {open_again} AND NOT {handed} THEN 'hand_in' "
        f"WHEN {working} AND ({provider}) AND NOT {SETTING_ASIDE} "
        "AND NOT EXISTS (SELECT 1 FROM contract_milestones m WHERE m.contract_id = c.id AND m.status IN ('submitted','releasing')) "
        "AND (SELECT COALESCE(n.due_at, c.deadline) FROM contract_milestones n WHERE n.contract_id = c.id "
        f"AND n.status NOT IN ('released','cancelled') ORDER BY n.seq LIMIT 1) < now() + {HAND_IN_AHEAD} THEN 'hand_in' "
        f"WHEN c.status = 'draft' AND ({client}) THEN 'send' END AS VARCHAR)")


def _base(mine: Callable[[str], str], role: Optional[str], words: bool, reads: Optional[Callable[[str], str]] = None) -> str:
    """The reader's contracts, held here and held elsewhere, each with what is paid and held of it and what it wants of them. `mine(column)`
    is the condition that the party in this column is the reader's; `role` ('client' or 'provider') narrows the list to one side.
    `reads(column)` is the narrower condition under which the reader is shown the terms, where the two differ: words are looked for in a
    description only there."""
    sides = {"client": ("client_did",), "provider": ("provider_did",)}.get(role or "", ("client_did", "provider_did"))

    def party(t: str, of: Callable[[str], str] = mine, columns: Sequence[str] = sides) -> str:
        # a draft is its client's alone until it is sent
        return " OR ".join(f"({of(f'{t}.{col}')})" if col == "client_did" else f"(({of(f'{t}.{col}')}) AND {t}.status <> 'draft')"
                           for col in columns)

    own, far = party("c"), party("r")
    here = (f"SELECT c.id AS id, c.created_at, c.status, c.currency, c.total_amount, FALSE AS replica, {PAID} AS paid, {HELD} AS held, "
            f"{_wants(mine('c.client_did'), mine('c.provider_did'))} AS wants FROM contracts c WHERE ({own}) AND NOT {DELETED_DRAFT}")
    block = checked_block("r")
    there = (f"SELECT r.cid, r.created_at, r.status, r.currency, r.total_amount, TRUE, CAST({block}->>'paid' AS NUMERIC), "
             f"CAST({block}->>'held' AS NUMERIC), "
             f"CAST(CASE WHEN r.status = 'offered' AND ({mine('r.provider_did')}) THEN 'answer' "
             f"WHEN r.status IN ('agreed','in_progress') AND ({mine('r.provider_did')}) AND {block}->>'turn' = 'provider' "
             f"AND CAST(COALESCE((SELECT p->>'due_at' FROM jsonb_array_elements({block}->'parts') p "
             "WHERE p->>'status' NOT IN ('released','cancelled') ORDER BY CAST(p->>'seq' AS INTEGER) LIMIT 1), "
             f"{block}->>'deadline') AS TIMESTAMPTZ) < now() + {HAND_IN_AHEAD} THEN 'hand_in' END AS VARCHAR) "
             f"FROM contract_replicas r WHERE ({far}) AND NOT EXISTS (SELECT 1 FROM contracts h WHERE h.id = r.cid)")
    if words:
        both, shown = ("client_did", "provider_did"), reads or mine
        here += (" AND (c.title ILIKE :q ESCAPE '\\' OR c.id ILIKE :q ESCAPE '\\' "
                 f"OR (({party('c', shown, both)}) AND c.terms ->> 'scope_description' ILIKE :q ESCAPE '\\'))")
        there += (" AND (r.title ILIKE :q ESCAPE '\\' OR r.cid ILIKE :q ESCAPE '\\' "
                  f"OR (({party('r', shown, both)}) AND {block}->'terms'->>'scope_description' ILIKE :q ESCAPE '\\'))")
    return f"WITH w AS ({here} UNION ALL {there}) "


def _group(st: str, wants: Optional[str]) -> Optional[str]:
    if wants:
        return "yours"
    if st in OPEN:
        return "running"
    if st == "disputed":
        return "disputed"
    return "ended" if st in ENDED else None


async def figures(db: Any, base: str, params: Mapping[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Per group: how many, and per currency the sums of amount, paid and held, over everything the party and word filters leave (whatever
    group is being listed). `paid` and `held` are null when the group holds a contract whose units are held elsewhere. `yours` also says
    what is wanted, and how often."""
    rows = (await db.execute(text(
        base + "SELECT status, wants, currency, COUNT(*) AS n, COALESCE(SUM(total_amount), 0) AS amount, COALESCE(SUM(paid), 0) AS paid, "
               "COALESCE(SUM(held), 0) AS held, BOOL_OR(held IS NULL) AS unknown FROM w GROUP BY status, wants, currency"),
        dict(params))).mappings().all()
    sums: Dict[str, Dict[str, Dict[str, Any]]] = {name: {} for name in GROUPS}
    wanted: Dict[str, int] = {}
    for r in rows:
        name = _group(r["status"], r["wants"])
        if name is None:
            continue
        if r["wants"]:
            wanted[r["wants"]] = wanted.get(r["wants"], 0) + int(r["n"])
        g = sums[name].setdefault(r["currency"], {"count": 0, "amount": Decimal(0), "paid": Decimal(0), "held": Decimal(0), "unknown": False})
        g["count"] += int(r["n"])
        for key in ("amount", "paid", "held"):
            g[key] += Decimal(str(r[key]))
        g["unknown"] = g["unknown"] or bool(r["unknown"])
    out: Dict[str, Dict[str, Any]] = {}
    for name in GROUPS:
        by = [{"currency": cur, "count": g["count"], "amount": str(g["amount"]),
               "paid": None if g["unknown"] else str(g["paid"]), "held": None if g["unknown"] else str(g["held"])}
              for cur, g in sorted(sums[name].items(), key=lambda kv: str(kv[0]))]
        out[name] = {"count": sum(x["count"] for x in by), "sums": by}
    out["yours"]["wants"] = wanted
    return out


async def read(db: Any, *, mine: Callable[[str], str], role: Optional[str], params: Mapping[str, Any], state: Optional[str],
               status_f: Optional[str], words: Optional[str], cursor: Optional[str], limit: int, out_row,
               reads: Optional[Callable[[str], str]] = None) -> Dict[str, Any]:
    """One page: {items, next_cursor, figures}, newest first by (created_at, id) over both kinds. `out_row` shapes a contract's own row as
    the other routes give it (routers/contracts_v2._contract_out)."""
    from . import work_items as wi       # here, not above: the work list imports PAID and HELD from this module
    if state is not None and state not in GROUPS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"state: one of {', '.join(GROUPS)}")
    at = None
    if cursor:
        try:      # the work list's cursor; its key names what it points at, which here is always "contract:<id>"
            made_at, key = wi.decode_cursor(cursor)
        except wi.WorkItemsRefusal as e:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=e.sentence)
        _, colon, ident = key.partition(":")
        if not colon or not ident:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="cursor: not one this read gave (ask again without it for the first page)")
        at = (made_at, ident)
    words = (words or "").strip() or None
    base = _base(mine, role, words is not None, reads)
    args: Dict[str, Any] = dict(params)
    if words is not None:
        args["q"] = _like(words)

    where, page_args = [], dict(args)
    if state == "yours":
        where.append("wants IS NOT NULL")
    elif state is not None:
        where.append("wants IS NULL AND status = ANY(:states)")
        page_args["states"] = list({"running": OPEN, "disputed": ("disputed",), "ended": ENDED}[state])
    if status_f:
        where.append("status = :st")
        page_args["st"] = status_f
    if at is not None:
        where.append("(created_at, id) < (CAST(:cursor_at AS TIMESTAMPTZ), CAST(:cursor_id AS VARCHAR))")
        page_args["cursor_at"], page_args["cursor_id"] = at
    page_args["lim"] = limit + 1
    picked = (await db.execute(text(
        base + "SELECT id, replica, paid, held, wants, created_at FROM w " + (f"WHERE {' AND '.join(where)} " if where else "")
        + "ORDER BY created_at DESC, id DESC LIMIT :lim"), page_args)).mappings().all()
    more = len(picked) > limit
    picked = picked[:limit]

    here = [r["id"] for r in picked if not r["replica"]]
    far = [r["id"] for r in picked if r["replica"]]
    rows = {r["id"]: dict(r) for r in (await db.execute(text("SELECT * FROM contracts WHERE id = ANY(:ids)"),
                                                        {"ids": here})).mappings().all()} if here else {}
    reps = {r["cid"]: dict(r) for r in (await db.execute(text(
        f"SELECT {_REPLICA_COLUMNS}, {checked_block('r')} AS agreed FROM contract_replicas r WHERE r.cid = ANY(:ids)"),
        {"ids": far})).mappings().all()} if far else {}
    parts = await parts_of(db, here)
    records = await _records_of(db, here)
    now = dt.datetime.now(dt.timezone.utc)
    items: List[Dict[str, Any]] = []
    for r in picked:
        if r["replica"]:
            d = reps[r["id"]]
            d["id"] = d.pop("cid")
            d["total_amount"] = _plain(d["total_amount"])
            view = d.pop("agreed", None)
            d.update({**of_replica(d, view, now), "replica": True, "wants": r["wants"]})
        else:
            c = rows[r["id"]]
            d = out_row(c)
            done = c["status"] in ENDED
            d.update({"parts": parts[r["id"]], "paid": _plain(r["paid"]), "held": _plain(r["held"]),
                      "turn": turn(c, parts[r["id"]]), "overdue": overdue(c, now), "wants": r["wants"],
                      "ended_as": ended_as(c["status"], records[r["id"]]),
                      "ended_at": (c.get("completed_at") or c.get("cancelled_at") or c.get("updated_at")) if done else None})
        items.append(d)
    for it, parties in zip(items, await parties_of(db, items)):
        it["parties"] = parties
    return {"items": items,
            "next_cursor": wi.encode_cursor(picked[-1]["created_at"], f"contract:{picked[-1]['id']}") if more else None,
            "figures": await figures(db, base, args)}
