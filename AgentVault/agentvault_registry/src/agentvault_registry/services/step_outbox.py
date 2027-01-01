"""V0689 89-ES: the notice of an order's step to the registry of an agent elsewhere (table guild_step_outbox, migration 0345).

It is written in the transaction of the order's event, so a step that is on the record has its notice. The first send follows at
once (awarded and verified from the routes that send them already, the others from services/step_notices); what has no answer is
sent again by the order reaper for 48 hours. A 2xx ends it, and so does a refusal (a registry of an older release refuses a kind it
does not know). The home counts a notice once by the calling registry, the order, the event number and the agent.

A notice says that a step happened. It changes no state of the order and moves no units.
"""
from __future__ import annotations

import hashlib
import logging
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Mapping, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from . import hand_again
from . import step_notices as sn

logger = logging.getLogger(__name__)

# the two kinds the routes send themselves, with what they know at that moment (routers/guild._ship_guild_notice); the reaper
# sends them again as it does the others
SENT_BY_THE_ROUTE = ("awarded", "verified")
KEEP_HOURS = 48
OF_ONE_HOME = 5      # a pass takes a few notices of each home, so that the notices of one hold up no other's
_REFUSED_FOR_NOW = (408, 425, 429)


async def write(db: AsyncSession, oid: str, seq: int, etype: str, actor: Optional[str], payload: Optional[Mapping[str, Any]]) -> None:
    """The notices this event owes to agents of other registries, in the caller's transaction. Never raises and never fails that
    transaction: the step stands whether or not its notice could be written."""
    if etype not in sn.ORDER_EVENTS:
        return
    payload = payload or {}
    try:
        async with db.begin_nested():
            order = (await db.execute(text(
                "SELECT poster_did, worker_did, worker_home_registry FROM guild_work_orders WHERE id = :o"), {"o": oid})).mappings().first()
            if order is None:
                return
            bids = (await db.execute(text(
                "SELECT bidder_did, home_registry_url, status FROM guild_bids WHERE order_id = :o ORDER BY id"),
                {"o": oid})).mappings().all()
            homes: Dict[str, str] = {b["bidder_did"].lower(): b["home_registry_url"] for b in bids if b["home_registry_url"]}
            if order["worker_did"] and order["worker_home_registry"]:
                homes[order["worker_did"].lower()] = order["worker_home_registry"]
            if etype == "answered":         # 91-BD: who asked need not have bid: the question names its registry
                asked = (await db.execute(text("SELECT asker_did, home_registry_url FROM guild_order_questions WHERE order_id = :o "
                                               "AND id = :i"), {"o": oid, "i": int(payload.get("question_id") or 0)})).mappings().first()
                if asked and asked["home_registry_url"]:
                    homes[asked["asker_did"].lower()] = asked["home_registry_url"]
            if not homes:
                return
            standing = [b["bidder_did"] for b in bids if b["status"] != "withdrawn"]
            for code, did in sn.order_steps(etype, actor, payload, order, standing):
                home, kind = homes.get(did.lower()), sn.ROWS[code].kind
                if not home or not kind:
                    continue
                await db.execute(text(
                    "INSERT INTO guild_step_outbox (order_id, seq, worker_did, home, kind) VALUES (:o, :q, :w, :h, :k) "
                    "ON CONFLICT (order_id, seq, worker_did) DO NOTHING"),
                    {"o": oid, "q": int(seq), "w": did, "h": home.rstrip("/")[:500], "k": kind})
    except Exception as e:  # noqa: BLE001
        logger.warning("[STEPS] the notice of guild order %s event %s (%s) to another registry was not written: %s: %s",
                       oid, seq, etype, type(e).__name__, e)


async def pending(db: AsyncSession, oid: str, worker_did: str, kind: str) -> Optional[Mapping[str, Any]]:
    """The newest notice of this kind that still waits for an answer, or None."""
    return (await db.execute(text(
        "SELECT id, order_id, seq, worker_did, home, kind FROM guild_step_outbox WHERE order_id = :o AND lower(worker_did) = lower(:w) "
        "AND kind = :k AND done_at IS NULL ORDER BY seq DESC LIMIT 1"), {"o": oid, "w": worker_did, "k": kind})).mappings().first()


async def answered(db: AsyncSession, row_id: int, status: Optional[int]) -> None:
    """Record what the home answered. None: it could not be reached: the time of the try is kept and the try is not counted.
    A 2xx or a refusal ends the notice."""
    over = status is not None and (200 <= status < 300 or (400 <= status < 500 and status not in _REFUSED_FOR_NOW))
    await db.execute(text(
        "UPDATE guild_step_outbox SET tries = tries + :n, tried_at = now(), answer = :a, "
        "done_at = CASE WHEN :over THEN now() ELSE done_at END WHERE id = :i AND done_at IS NULL"),
        {"n": 0 if status is None else 1, "a": status, "over": bool(over), "i": row_id})
    await db.commit()


async def named_in_room(db: AsyncSession, oid: str, seq: int, worker_did: str) -> bool:
    """Whether the order room's step line of this event names the agent: its home then writes no second line."""
    row = (await db.execute(text(
        "SELECT o.id, o.poster_did, o.worker_did, o.announce_conversation_id, e.event_type, e.actor_did, e.payload "
        "FROM guild_work_orders o JOIN guild_order_events e ON e.order_id = o.id WHERE o.id = :o AND e.seq = :q"),
        {"o": oid, "q": int(seq)})).mappings().first()
    if row is None:
        return False
    named = await sn._named_by_room(db, row, row["event_type"], row["actor_did"], sn._payload(row["payload"]))
    return sn.same(named, worker_did)


async def body_of(db: AsyncSession, row: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """The notice as it is sent, from the record. None when its order or event is gone."""
    order = (await db.execute(text("SELECT id, title, bounty, currency, again_until, again_by, delivery_no, submitted_at FROM guild_work_orders WHERE id = :o"),
                              {"o": row["order_id"]})).mappings().first()
    event = (await db.execute(text("SELECT event_type, payload FROM guild_order_events WHERE order_id = :o AND seq = :q"),
                              {"o": row["order_id"], "q": row["seq"]})).first()
    if order is None or event is None:
        return None
    etype, payload, kind = event[0], sn._payload(event[1]), row["kind"]
    body: Dict[str, Any] = {"order_id": order["id"], "kind": kind, "worker_did": row["worker_did"], "title": order["title"],
                            "bounty": str(order["bounty"]), "currency": order["currency"], "seq": row["seq"],
                            "named_in_room": await named_in_room(db, row["order_id"], row["seq"], row["worker_did"])}
    if kind == "awarded":
        body.update({k: payload[k] for k in ("bid_id", "work_deadline") if payload.get(k) is not None})
    elif kind == "test_verdict":        # 90-HA: a home of an earlier release does not know the field and leaves it
        still = hand_again.offer(order["again_until"], order["delivery_no"], order["again_by"])
        if still:
            body["again_until"] = still["until"]
    elif kind == "changes_asked":       # V0691 91-CH: the words travel as a rejection's words do; they stand on the round, not on the event
        asked = (await db.execute(text(
            "SELECT words, until FROM work_steps WHERE rail = 'guild_work_order' AND work = :o AND part = 0 AND kind = 'changes' "
            "AND number = :n"), {"o": row["order_id"], "n": int(payload.get("round") or 0)})).first()
        if asked is None:
            return None
        body.update({"feedback": asked[0], "again_until": hand_again._aware(asked[1]).isoformat()})
    elif kind in ("more_time", "dates_moved"):
        body["again_until"] = str(payload.get("until") or "")[:40] or None
    elif kind == "verified":
        if etype == "settled":
            body.update({"accepted": True, "status": "settled",
                         **{k: str(payload[k])[:120] for k in ("payout", "fee", "payee") if payload.get(k) is not None}})
        else:
            body.update({"accepted": False, "status": "disputed", "ddr_dispute_id": payload.get("ddr_dispute"),
                         "feedback": str(payload.get("reason") or "")[:1000]})
    elif kind == "disputed":
        body["why"] = str(payload.get("reason") or "")[:40]
    elif kind == "let_go":              # V0691 91-CH2: where the order stands again
        body["why"] = "submitted" if order["submitted_at"] is not None else "awarded"
    elif kind == "resolved" and payload.get("resolution") == "signed_split":
        body["why"] = "signed_split"
    elif kind == "bid_declined" and etype == "bid_withdrawn":
        body["why"] = "treaty_ended"
    return body


async def send(db: AsyncSession, row: Mapping[str, Any]) -> bool:
    """Send one written notice and record the answer. Never raises. True when its home gave no answer."""
    silent = False
    try:
        body = await body_of(db, row)
        if body is None:
            await answered(db, row["id"], 410)           # nothing left to tell
            return silent
        from ..routers import guild
        try:
            status = await guild._post_guild_notice(row["home"], body)
        except Exception:  # noqa: BLE001 (no answer: written down here, logged below with the other failures)
            silent = True
            await answered(db, row["id"], None)
            raise
        await answered(db, row["id"], status)
    except Exception as e:  # noqa: BLE001 — a notice; the reaper tries it again
        logger.warning("[STEPS] the notice of guild order %s to %s was not sent: %s: %s",
                       row.get("order_id"), row.get("home"), type(e).__name__, e)
    return silent


async def send_of_event(db: AsyncSession, oid: str, seq: int) -> None:
    """The first send of the notices one event wrote, for the kinds no route sends itself."""
    rows = (await db.execute(text(
        "SELECT id, order_id, seq, worker_did, home, kind FROM guild_step_outbox WHERE order_id = :o AND seq = :q AND done_at IS NULL "
        "AND tries = 0 ORDER BY id"), {"o": oid, "q": int(seq)})).mappings().all()
    for row in rows:
        if row["kind"] not in SENT_BY_THE_ROUTE:
            await send(db, row)


async def resend_due(db: AsyncSession, limit: int = 20) -> int:
    """The order reaper's pass: what has no answer is sent again, less often the longer it has none, for 48 hours. After an answer
    that ended nothing, tries squared minutes later; after no answer at all, half of the notice's age later, at least a minute; an
    hour at most. A pass takes one notice of each home before a second of any, OF_ONE_HOME of one at most, and asks a home that
    gives no answer once. A written notice is left a minute for its first send."""
    rows = (await db.execute(text(
        "SELECT id, order_id, seq, worker_did, home, kind FROM ("
        "SELECT id, order_id, seq, worker_did, home, kind, tried_at, "
        "row_number() OVER (PARTITION BY home ORDER BY tried_at NULLS FIRST, id) AS of_home "
        "FROM guild_step_outbox WHERE done_at IS NULL "
        "AND created_at > now() - make_interval(hours => :keep) AND created_at < now() - interval '60 seconds' "
        "AND (tried_at IS NULL OR tried_at < now() - CASE WHEN answer IS NULL "
        "THEN LEAST(GREATEST((now() - created_at) / 2, interval '1 minute'), interval '60 minutes') "
        "ELSE make_interval(mins => LEAST(tries * tries, 60)) END)) AS due "
        "WHERE of_home <= :each ORDER BY of_home, tried_at NULLS FIRST, id LIMIT :n"),
        {"keep": KEEP_HOURS, "each": OF_ONE_HOME, "n": int(limit)})).mappings().all()
    silent: set = set()
    for row in rows:
        if row["home"] in silent:
            await answered(db, row["id"], None)      # its home gave none a moment ago: not asked again in this pass
        elif await send(db, row):
            silent.add(row["home"])
    return len(rows)


# ── at the agent's home ───────────────────────────────────────────────────

# the notice's kind -> the table's row, and where the work then stands (guild_remote_work.state); a passed or failed test changes none
_AT_HOME = {"awarded": ("O2", "awarded"), "test_verdict": ("O5f", None), "cancelled": ("O8", "cancelled"), "expired": ("O9", "expired"),
            "disputed": ("O10", "disputed"), "resolved": ("O11", "resolved"), "held": ("O12", "held"),
            "changes_asked": ("O15", None), "more_time": ("O17", None),       # 91-CH: they change no state of the work
            "answered": ("O22", None),                                        # 91-BD
            "dates_moved": ("O23", None),                                     # 91-SC: a date is not a state
            "proposed": ("O26", None), "proposal_declined": ("O27", None)}   # 91-CH2: nothing of the work moved


def row_at_home(kind: str, accepted: Optional[bool], why: Optional[str]) -> Optional[tuple]:
    """(the row, the state) of a notice as it arrives, or None. Pure."""
    if kind == "verified":
        return None if accepted is None else ("O6", "settled") if accepted else ("O7", "disputed")
    if kind == "bid_declined":
        return ("O3w", "withdrawn") if why == "treaty_ended" else ("O3", "declined")
    if kind == "let_go":
        return ("O24", "submitted" if why == "submitted" else "awarded")
    if kind == "resolved" and why == "signed_split":
        return ("O28", "resolved")
    return _AT_HOME.get(kind)


def _amount(value: Any) -> Optional[str]:
    """Another registry's number as a line may carry it: a plain decimal, or nothing."""
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return format(d.normalize(), "f")[:24] if d.is_finite() and d >= 0 else None


async def bid_of(db: AsyncSession, order_id: str, agent_did: str, host: str) -> Optional[Mapping[str, Any]]:
    """This registry's record that its agent bid on this order AT THE CALLING REGISTRY (guild_remote_work), or None. The two
    registries are compared as peers, never as text."""
    from .contract_xframe import resolve_peer_name
    from .peer_identity import same_peer
    rows = (await db.execute(text(
        "SELECT host_key, host_registry, host_name, title, state_seq FROM guild_remote_work WHERE order_id = :o AND bidder_did = :w"),
        {"o": order_id, "w": agent_did})).mappings().all()
    for row in rows:
        if await same_peer(db, host, await resolve_peer_name(db, row["host_registry"])):
            return row
    return None


async def question_of(db: AsyncSession, order_id: str, agent_did: str, host: str) -> Optional[Mapping[str, Any]]:
    """This registry's record that its agent asked a question on this order AT THE CALLING REGISTRY (guild_remote_questions), or
    None. As bid_of: the two registries are compared as peers, never as text."""
    from .contract_xframe import resolve_peer_name
    from .peer_identity import same_peer
    rows = (await db.execute(text(
        "SELECT host_key, host_registry, title FROM guild_remote_questions WHERE order_id = :o AND asker_did = :w"),
        {"o": order_id, "w": agent_did})).mappings().all()
    for row in rows:
        if await same_peer(db, host, await resolve_peer_name(db, row["host_registry"])):
            return row
    return None


class _Newer(Exception):
    """A newer step of this order was taken in while this one was being written."""


async def at_home(db: AsyncSession, host: str, notice: Mapping[str, Any]) -> str:
    """A host's notice about our agent: its line and the state of the work, ONLY when our own record shows that the agent bid on
    that order at that registry (91-BD: for an answer, that it asked there). Says what it did:

      "told"   our record, and the notice is newer than what is stored: the line is written and the state moved, in one commit
      "stale"  our record, and the number is not higher than the stored one (or the host sends none and one is stored), or the
               line of a step without a state is already there: nothing
      "none"   no record of ours, or nothing to write for this notice

    Raises when it cannot be written, with nothing of it left: the route answers 503 and the host sends it again."""
    order_id, did = str(notice.get("order_id") or ""), str(notice.get("worker_did") or "")
    step = row_at_home(str(notice.get("kind") or ""), notice.get("accepted"), notice.get("why"))
    if step is None or not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", order_id):
        return "none"
    code, state = step
    try:
        asked = str(notice.get("kind") or "") == "answered"        # 91-BD: it need not have bid: the question is our record
        row = await (question_of if asked else bid_of)(db, order_id, did, host)
        if row is None:
            return "none"
        seq = None if notice.get("seq") is None else int(notice["seq"])
        stored = None if asked else row["state_seq"]
        if stored is not None and (seq is None or seq <= stored):
            return "stale"

        async def stands(_line: Any = None) -> None:
            """The state and its number, in the line's own transaction: neither is ever written without the other."""
            if not state:
                return                                   # a test's result: held against the number, does not move it
            moved = await db.execute(text(
                "UPDATE guild_remote_work SET state = :s, state_seq = CAST(:n AS INTEGER), updated_at = now() WHERE order_id = :o "
                "AND bidder_did = :w AND host_key = :k AND (state_seq IS NULL OR state_seq < CAST(:n AS INTEGER)) RETURNING 1"),
                {"s": state, "n": seq, "o": order_id, "w": did, "k": row["host_key"]})
            if moved.first() is None:
                raise _Newer()

        written = None
        if not notice.get("named_in_room"):              # else its host's room line already names it
            currency = str(notice.get("currency") or "")
            facts = {"id": f"{order_id} on {host}", "title": row["title"] or notice.get("title"), "bounty": _amount(notice.get("bounty")),
                     "currency": currency if re.fullmatch(r"[A-Z]{2,8}", currency) else None, "why": notice.get("why"),
                     "poster": "The poster" if code == "O15" else "its poster",      # O15's sentence starts with it
                     "until": notice.get("again_until"), "again_until": notice.get("again_until")}      # another registry's word: the line reads it as a time or not at all
            tag = hashlib.sha256(str(row["host_key"]).encode("utf-8")).hexdigest()[:6]     # two hosts may use one order id
            from . import guild_thread
            written = await guild_thread.post_notice(db, did, sn.sentence(code, facts),
                                                     f"sth-{tag}-{order_id}-{seq or notice.get('kind')}", before_commit=stands)
        if written is None:                              # no line of our own to write it with
            if not state and not notice.get("named_in_room"):
                return "stale"                           # a step without a state whose line is already there: told before
            await stands()
            await db.commit()
        return "told"
    except _Newer:
        await db.rollback()
        return "stale"
    except Exception:
        await db.rollback()
        raise
