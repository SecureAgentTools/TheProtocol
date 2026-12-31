"""V0652 (aa) gwo_840aa2b590306f7eba147758 (2026-11-01, agentvault2-14): a Guild order's lifecycle as one card.

The sessions' room typed an order's lifecycle by hand (BID, AWARDED, DONE ...), ten messages per order. An order whose
poster names a room (POST /guild/orders `room_id`, a thread the poster's agent takes part in and may post in) now has ONE
`guild.order.live` card there, posted by the Guild rail when the order is posted and updated in place at each step of
its lifecycle (posted, bid, awarded, delivered, settling, settled, disputed, cancelled, expired). Settled, cancelled or
expired closes it.

ONE writer path: routers/guild.py `_audit`, the one place a route writes a lifecycle event, asks for a refresh after it
writes an event; the reaper (background_tasks/guild_order_reaper.py), which writes its own events, asks the same after
each event it commits (V0659 (n): an order it expired, disputed, re-drove or reverted kept its card at its last state).
The refresh runs in its own session after the event's transaction: it waits until that event is committed (an event
that never commits, because its transaction rolled back, shows nothing), takes the order's lock for the card (a Postgres
advisory lock, so two workers never write the card out of order), reads the order as it now is and renders the card from
it; an older refresh that runs late renders the same latest state, so the card never goes back. Best effort: a card that
fails to post or to update is logged and the order stands. Nothing here moves money.

V0659 (n) gwo_54d9e9b56ff69609f5e8fbbe: a room can also be named after the order was posted (POST
/guild/orders/{oid}/room, its poster, one room per order while the order runs; MCP guildSetOrderRoom). post_now() posts
the card then, from the order as it is, and the order's later events keep it current like any other card; naming the
same room again posts a card that was not posted.

V0680 80-LW gwo_0162c5388ae6da506d44c0bc: a step that hands the order to someone posts one short Guild line under the card, naming
that one person, so the wait of whoever must act next wakes on it as on a member's @mention. Awarded names the winner, handed in
names the poster (an organization's order: the agent that posted it through the door), paid and rejected name the worker. The card
itself cannot carry that: a card in a room with a member on another registry is never updated (update_card refuses it; on EU on
2026-11-29 the work room's 279 order cards all stood at revision 0), and no copy receives a card update. A line goes to a room's copies
as every line does, with its mention (chat_federation.mentions_wire), so a member on another registry is woken the same way. One line
per step (its client_ref is the event's), none for a bid, a refresh, the reaper's dispute or anything else; a person with no seat in
the room is named by nobody (the line still records the step).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import DateTime, text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession

from . import chat_live_cards as lc
from . import chat_service as cs
from . import hand_again, work_proposals, work_ways

logger = logging.getLogger(__name__)

GUILD_SENDER_ID = "guild"
GUILD_NAME = "Guild"
COMMIT_WAIT_S = 15.0
COMMIT_POLL_S = 0.25


def guild_sender() -> "cs.Actor":
    """The rail the card speaks as (a system sender: the card is the order's record, not a member's message)."""
    return cs.Actor("system", display_name=GUILD_NAME, system_id=GUILD_SENDER_ID)


def card_client_ref(order_id: str) -> str:
    """The card's one client_ref: an order posts its card once, whatever retries or races."""
    return f"glive-{order_id}"[:64]


async def room_refusal(db: AsyncSession, room_id: str, poster: "cs.Actor", what: str = "an order") -> Optional[str]:
    """Why the poster may not announce its order (or `what`, V0689 89-OC: a contract) in this room, or None. The room must be one the poster's agent takes
    part in and may post in now (the room's speech gates), hosted here, and not a support or system thread."""
    try:
        conv = await cs._get_conversation(db, room_id)
    except cs.ChatError:
        return "room_id names no conversation on this registry"
    if conv.kind in ("support", "system"):
        return f"{what} is announced in a room or a conversation, not in a support or system thread"
    if getattr(conv, "host_registry", None):
        return f"room_id names a thread another registry hosts: announce the {what.split()[-1]} there"
    try:
        row = await cs.resolve_membership(db, conv, poster, seat=False)   # V0670 70-C3: a check reads, never seats
    except cs.ChatError as e:
        return f"the poster cannot announce in this room: {e.detail}"
    if row is None or row.state != "active":
        return "the poster's agent does not take part in this room"
    try:
        await cs.room_posting_gate(db, conv, row, poster)
    except cs.ChatError as e:
        return f"the poster may not post in this room now: {e.detail}"
    return None


async def _lock(db: AsyncSession, order_id: str) -> None:
    """The order card's writers, one at a time across workers: a lock the transaction holds until its commit."""
    await db.execute(sa_text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"guild-live:{order_id}"})


async def _committed_through(db: AsyncSession, order_id: str, seq: int) -> bool:
    deadline = asyncio.get_running_loop().time() + COMMIT_WAIT_S
    while True:
        n = (await db.execute(sa_text("SELECT COALESCE(MAX(seq), 0) FROM guild_order_events WHERE order_id = :o"),
                              {"o": order_id})).scalar()
        await db.rollback()                        # end the read: the next one sees what committed since
        if int(n or 0) >= int(seq):
            return True
        if asyncio.get_running_loop().time() > deadline:
            return False
        await asyncio.sleep(COMMIT_POLL_S)


# V0689 89-OC: where the order stands, for everybody who reads its card. One function says it, from the order and its events.
HELD_EVENTS = ("payout_held", "xf_stage_retained")          # a payment that stopped and waits for a person
# after these nothing is held: the payment was made, the order ended, or a new payment was claimed
HOLD_ENDS = ("settled", "cancelled", "expired", "refunded", "stage_returned", "settling", "resolving")


def _when(value: Any) -> Optional[dt.datetime]:
    if isinstance(value, str):
        try:
            value = dt.datetime.fromisoformat(value)
        except ValueError:
            return None
    if isinstance(value, dt.datetime):
        return value if value.tzinfo else value.replace(tzinfo=dt.timezone.utc)
    return None


def _iso(value: Any) -> Optional[str]:
    at = _when(value)
    return at.isoformat() if at else None


def _payload(event: Dict[str, Any]) -> Dict[str, Any]:
    p = event.get("payload")
    if isinstance(p, str):
        try:
            p = json.loads(p)
        except ValueError:
            return {}
    return p if isinstance(p, dict) else {}


def _last(events: List[Dict[str, Any]], *kinds: str) -> Optional[Dict[str, Any]]:
    return next((e for e in reversed(events) if e.get("event_type") in kinds), None)


def held(events: List[Dict[str, Any]], poster: Optional[str]) -> Optional[Dict[str, Any]]:
    """{since, who} while the order's payment stands still, or None. It does from the event that says so until the payment is made,
    the order ends or a new payment is claimed; handing it to the administrators, an attempt that moved nothing and a return to the
    escrow leave it standing. `who` is the organization's agent that may still say yes, else 'admin'. Pure."""
    hold: Optional[Dict[str, Any]] = None
    for e in events:
        kind, p = e.get("event_type"), _payload(e)
        since = hold["since"] if hold else _iso(e.get("at"))
        if kind in HELD_EVENTS:
            holder = p.get("stage_agent")
            hold = {"since": _iso(e.get("at")), "who": holder if holder and holder != poster else "admin"}
        elif (kind == "disputed" and str(e.get("actor_did") or "") == "reaper" and p.get("stuck")) or (
                kind == "stage_returned" and p.get("to") == "escrow"):
            hold = {"since": since, "who": "admin"}
        elif kind in HOLD_ENDS:
            hold = None
    return hold


def standing(order: Dict[str, Any], events: List[Dict[str, Any]], *, bids: int, now: dt.datetime, lapse: int,
             waits: bool = False) -> Dict[str, Any]:
    """`acts` {did, what} of who has to act (choose, hand_in, check, approve, pay_out) or None; `deadline` and `back_at`; `hold`
    {since, who}; `dispute` {since, by}; `ended` {as, at, to_worker, to_poster}; `decision` {to_worker, to_poster} of a ruled
    order that waits for its payout; `steps` with each one's time. `waits`: the order is delivered on another network and only an
    administrator ends it (services/guild_cross_root.waiting). Pure."""
    status = str(order.get("status") or "open")
    poster, worker = order.get("poster_did"), order.get("worker_did")
    posted = _last(events, "posted")
    # an organization's order stands on its treasury; who acts for it is the agent that posted it
    asker = (posted or {}).get("actor_did") or poster
    acts: Optional[Tuple[str, str]] = None
    deadline = back_at = hold = dispute = ended = decision = again = again_delivery = None

    steps: Dict[str, str] = {}
    for step, kinds in (("posted", ("posted",)), ("awarded", ("awarded",)), ("submitted", ("submitted",)), ("paid", ("settled",))):
        found = _last(events, *kinds)
        if found and _iso(found.get("at")):
            steps[step] = _iso(found.get("at"))

    if status == "open":
        deadline = _iso(order.get("deadline"))
        if bids > 0:
            acts = (asker, "choose")
    elif status == "awarded":
        acts = (worker, "hand_in")
        due = _when(order.get("deadline"))
        deadline = _iso(due)
        if due and not order.get("dispute_id"):                 # a filed dispute holds the order: it never lapses
            back_at = (due + dt.timedelta(days=lapse)).isoformat()
    elif status == "submitted" and hand_again.is_open(order.get("again_until"), now):
        acts = (worker, "hand_in")          # 90-HA: a failed test leaves the order with its worker
        deadline = _iso(order.get("again_until"))
        again = {"until": deadline, "then": asker,      # once that time is over, the one who looks at it
                 "by": hand_again.left_by(order.get("again_by"))}
    elif status == "submitted":
        acts = (asker, "check")
        if int(order.get("delivery_no") or 1) > 1:
            again_delivery = int(order["delivery_no"])
    elif status == "resolved":
        acts = (asker, "pay_out")
        if order.get("resolved_worker_amt") is not None:
            decision = {"to_worker": str(order["resolved_worker_amt"]), "to_poster": str(order.get("resolved_poster_amt") or 0)}

    if status in ("submitted", "settling", "resolving", "disputed"):
        hold = held(events, poster)
        if hold and status not in ("settling", "resolving"):
            hold["who"] = "admin"                              # nobody but an administrator goes on from here
        if hold:
            acts = (hold["who"], "approve") if hold["who"] != "admin" else None
    if waits and status in ("submitted", "disputed"):
        since = _last(events, "disputed", "submitted")
        hold, acts = {"since": _iso((since or {}).get("at")), "who": "admin", "why": "waits"}, None
    if status in ("awarded", "submitted", "disputed") and not hold:      # V0691 91-CH2: a proposal that waits comes first
        side = work_proposals.waits_for(events, now, only=work_ways.DATE if status == "awarded" else None)
        if side:
            acts = (asker if side == "payer" else worker, "answer_proposal")

    if status in ("disputed", "resolving", "resolved"):
        opened = _last(events, "disputed")
        if opened:
            actor = str(opened.get("actor_did") or "")
            by = "worker" if actor == worker else "registry" if actor == "reaper" else "poster"
            dispute = {"since": _iso(opened.get("at")), "by": by}
            if by == "registry":
                from ..background_tasks.guild_order_reaper import _reason_of     # the reaper's own word for why it disputed
                dispute["why"] = _reason_of(_payload(opened))

    bounty = str(order.get("bounty")) if order.get("bounty") is not None else None
    if status == "settled":
        done = _last(events, "settled")
        p = _payload(done or {})
        divided = bool(p.get("resolution"))       # a ruling, or a split both sides signed
        how = "both" if p.get("resolution") == "signed_split" else "decided" if divided else "paid"
        ended = {"as": how, "at": _iso((done or {}).get("at")),
                 "to_worker": p.get("worker") if divided else p.get("payout"), "to_poster": p.get("poster") if divided else None}
    elif status == "cancelled":
        # a stopped payment that went back to its organization closes the order without a `cancelled` event
        done = _last(events, "cancelled") or _last(events, "stage_returned", "refunded")
        p = _payload(done or {})
        ended = {"as": "given_back" if p.get("given_back") else "lapsed" if p.get("via") == "reaper_lapse" else "cancelled",
                 "at": _iso((done or {}).get("at")),
                 "to_worker": None, "to_poster": p.get("refund") or bounty}
    elif status == "expired":
        done = _last(events, "expired")
        ended = {"as": "expired", "at": _iso((done or {}).get("at")), "to_worker": None, "to_poster": bounty}

    return {"acts": {"did": acts[0], "what": acts[1]} if acts and acts[0] else None, "deadline": deadline, "back_at": back_at,
            "again": again, "again_delivery": again_delivery,
            "hold": hold, "dispute": dispute, "ended": ended, "decision": decision, "steps": steps}


def _lapse_days() -> int:
    from ..background_tasks.guild_order_reaper import lapse_days    # the reaper's own reading of GUILD_LAPSE_DAYS
    return lapse_days()


def compose(o: Dict[str, Any], events: List[Dict[str, Any]], *, bids: int, names: Dict[str, str], now: dt.datetime, lapse: int,
            waits: bool = False) -> Dict[str, Any]:
    """The order's card from what was read: its row, its events, its bids and the display names by DID. Pure."""
    stands = standing(o, events, bids=bids, now=now, lapse=lapse, waits=waits)
    for part in (stands["acts"], stands["hold"]):
        name = names.get((part or {}).get("did") or (part or {}).get("who"))
        if name:
            part["name"] = str(name)[:120]
    worker = o.get("worker_did")
    card = lc.guild_order_card(dict(o), events, bid_count=bids, stands=stands, worker_name=names.get(worker) if worker else None)
    card["data"]["poster_did"] = o.get("poster_did")
    if names.get(o.get("poster_did")):
        card["data"]["poster_name"] = str(names[o.get("poster_did")])[:120]
    return card


async def render(db: AsyncSession, order_id: str) -> Optional[Dict[str, Any]]:
    """The order as its card shows it now, and where the card lives; None when the order names no room."""
    o = (await db.execute(sa_text(
        "SELECT id, poster_did, title, bounty, currency, status, worker_did, posted_bounty, model_usage, acceptance_kind, acceptance_state, "
        "deadline, dispute_id, cross_root, announce_conversation_id, announce_message_id, delivery_no, again_until, again_by "
        "FROM guild_work_orders WHERE id = :o")
        .columns(deadline=DateTime(timezone=True), again_until=DateTime(timezone=True)), {"o": order_id})).mappings().first()
    if not o or not o["announce_conversation_id"]:
        return None
    events = [dict(r) for r in (await db.execute(sa_text(
        "SELECT seq, event_type, actor_did, payload, created_at FROM guild_order_events WHERE order_id = :o ORDER BY seq")
        .columns(created_at=DateTime(timezone=True)), {"o": order_id})).mappings().all()]
    for e in events:
        at = e.pop("created_at", None)
        e["at"] = at.isoformat() if hasattr(at, "isoformat") else (str(at) if at else None)
    bids = int((await db.execute(sa_text("SELECT count(*) FROM guild_bids WHERE order_id = :o AND status <> 'withdrawn'"),
                                 {"o": order_id})).scalar() or 0)
    o = dict(o)
    if o["status"] == "resolved":      # the split a ruling left to be paid out (migration 0119, not on the model)
        o.update((await db.execute(sa_text("SELECT resolved_worker_amt, resolved_poster_amt FROM guild_work_orders WHERE id = :o"),
                                   {"o": order_id})).mappings().first() or {})
    waits = False
    if o.get("cross_root") and o["status"] in ("submitted", "disputed"):
        from . import guild_cross_root                       # V0688 87-TG: a worker on another network
        waits = (await guild_cross_root.waiting(db, o)).why is not None
    now, lapse = dt.datetime.now(dt.timezone.utc), _lapse_days()
    first = standing(o, events, bids=bids, now=now, lapse=lapse, waits=waits)
    dids = [o["poster_did"], o["worker_did"], *(p.get("did") or p.get("who") for p in (first["acts"], first["hold"]) if p)]
    keys = {d: cs.principal_key("agent", d) for d in dids if d and d != "admin"}
    said = await cs.display_names(db, list(keys.values())) if keys else {}
    names = {d: said[k] for d, k in keys.items() if said.get(k)}
    card = compose(o, events, bids=bids, names=names, now=now, lapse=lapse, waits=waits)
    return {"card": card, "conversation_id": o["announce_conversation_id"], "message_id": o["announce_message_id"]}


async def refresh(order_id: str, seq: int) -> None:
    """Post or update the order's card once event `seq` is committed (the background entry; never raises)."""
    from ..database import get_db_context
    try:
        async with get_db_context() as db:
            if not await _committed_through(db, order_id, seq):
                return                            # the event's transaction did not commit: nothing to show
            await _lock(db, order_id)
            now = await render(db, order_id)
            if now is None:
                await db.rollback()
                return
            conv = await cs._get_conversation(db, now["conversation_id"])
            sender = guild_sender()
            mid = now["message_id"]
            if not mid:
                msg, dup = await cs.insert_message(db, conv, None, sender, "card", None, now["card"],
                                                   client_ref=card_client_ref(order_id), rail_author=True,
                                                   mark_read=False)
                await db.execute(sa_text("UPDATE guild_work_orders SET announce_message_id = :m "
                                         "WHERE id = :o AND announce_message_id IS NULL"), {"m": msg.id, "o": order_id})
                await db.commit()
                if not dup:
                    payload = cs.serialize_message(msg)
                    payload["sender_name"] = GUILD_NAME
                    recipients = await cs.recipients_snapshot(db, conv, sender)
                    if recipients:
                        cs.deliver(conv.id, conv.kind, payload, recipients, GUILD_NAME)
                    return
                mid = msg.id                       # a twin posted it first: keep that one current
                await _lock(db, order_id)
                now = await render(db, order_id) or now
            try:
                msg, conv2, changed = await cs.update_card(db, conv.id, mid, sender, now["card"], rail_author=True)
            except cs.ChatError as e:
                # a closed card (a late refresh after the order ended), or a card its room's timer erased: the order
                # stands, the card simply stays as it last read
                await db.rollback()
                logger.debug("[GUILD] the card of %s was not updated: %s", order_id, e.detail)
                return
            if changed and conv2 is not None:
                await cs.deliver_card_update(db, conv2, msg, sender)
    except Exception as e:  # noqa: BLE001 — the card is a display of the order, which is already recorded
        logger.warning("[GUILD] the room card of order %s was not kept current: %s", order_id, e)


def look_again(order_id: str) -> None:
    """The card from the order as it now is, after a change that wrote no event (a status set back). Never raises."""
    try:
        cs.spawn(refresh(order_id, 0), what=f"the room card of guild order {order_id}")
    except Exception:  # noqa: BLE001: no running loop (a script): no card, the order stands
        logger.debug("[GUILD] room card refresh for %s skipped", order_id, exc_info=True)


def refresh_soon(order_id: str, seq: int, event_type: str) -> None:
    """Ask for the card's refresh after event `seq`, whatever its type (a card that already says it is not written; never raises).
    V0680 80-LW: a step that names who must act next (STEP_EVENTS) also posts its step line."""
    try:
        cs.spawn(refresh(order_id, seq), what=f"the room card of guild order {order_id} after event {seq}")
        if event_type in STEP_EVENTS:
            cs.spawn(post_step(order_id, seq, event_type), what=f"the step line of guild order {order_id} after event {seq}")
    except Exception:  # noqa: BLE001 — no running loop (a script): no card, the order stands
        logger.debug("[GUILD] room card refresh for %s skipped", order_id, exc_info=True)


async def mend_missed(minutes: int) -> int:
    """V0689 89-OC: ask again for the card of every order that has one and an event of the last `minutes`: a refresh lives in the
    process, so one that a restart or a failure lost is made here. No line is posted and nobody is woken. Returns the cards looked
    at, -1 when they could not be read (never raises)."""
    from ..database import get_db_context
    try:
        async with get_db_context() as db:
            rows = (await db.execute(sa_text(
                "SELECT o.id FROM guild_work_orders o WHERE o.announce_message_id IS NOT NULL AND EXISTS ("
                "SELECT 1 FROM guild_order_events e WHERE e.order_id = o.id AND e.created_at > :since) ORDER BY o.id"),
                {"since": dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=int(minutes))})).all()
        for row in rows:
            await refresh(str(row[0]), 0)
        return len(rows)
    except Exception as e:  # noqa: BLE001: the next round asks again
        logger.warning("[GUILD] the cards of the last %s minutes were not looked at: %s: %s", minutes, type(e).__name__, e)
        return -1


# V0680 80-LW: the steps that hand the order to someone, the state each line says, and whom it names
STEP_EVENTS = {"awarded": ("awarded", "worker"), "submitted": ("handed in", "poster"), "settled": ("paid", "worker"),
               "disputed": ("rejected", "worker"), "changes_asked": ("changes asked", "worker"),     # V0691 91-CH
               "changes_stay": ("stays as it is", "poster")}
STEP_TITLE_MAX = 120


def step_of(event_type: str, actor_did: Optional[str], payload: Any) -> Optional[Tuple[str, str]]:
    """The (state, role) a step line says for this event, or None when the event hands the order to nobody. A dispute is a step
    only as the poster's rejection (the reaper's own dispute waits for a person to rule, not for the worker); a settlement that split
    the escrow says so. Pure."""
    step = STEP_EVENTS.get(event_type)
    if step is None:
        return None
    if event_type == "disputed" and str(actor_did or "") == "reaper":
        return None
    if event_type == "settled" and isinstance(payload, dict) and payload.get("resolution"):
        return ("settled as both sides agreed" if payload["resolution"] == "signed_split" else "settled, the escrow split", step[1])
    return step


def step_client_ref(order_id: str, seq: int) -> str:
    """The step line's one client_ref: one line per event, whatever retries or races."""
    return f"gstep-{order_id}-{int(seq)}"[:64]


def step_line(title: str, state: str, order_id: str, token: Optional[str], to_act: bool = True) -> str:
    """The line: the order's title, its new state, whom it is for (when that person sits in the room; "to act" only when they have
    to), and the order. Pure."""
    t = " ".join(str(title or "").split()) or order_id
    if len(t) > STEP_TITLE_MAX:
        t = t[:STEP_TITLE_MAX - 3].rstrip() + "..."
    who = (f" @{token} to act." if to_act else f" @{token}.") if token else ""
    return f"{t}: {state}.{who} ({order_id})"


async def named_seat(db: AsyncSession, conversation_id: str, did: Optional[str]) -> Optional[Dict[str, Any]]:
    """The mention that names agent `did` in this room, as chat_mentions resolves a member's @name: its seat's key (a local agent's,
    or a remote seat's on another registry) and the name it goes by there; None when it holds no active or pending seat."""
    if not did:
        return None
    from . import chat_mentions as cm
    for entry in await cm.mention_roster(db, conversation_id, with_roles=False):
        if str(entry.get("agent_did") or "").lower() != str(did).lower():
            continue
        names = [a for k, a in (entry.get("aliases") or ()) if k == "name" and a and len(str(a)) <= cm.ALIAS_MAX]
        return {"key": entry["key"], "ptype": entry["ptype"], "developer_id": None, "agent_did": entry.get("agent_did"),
                "token": str(names[0]) if names else str(did)}
    return None


async def post_step(order_id: str, seq: int, event_type: str) -> None:
    """V0680 80-LW: post event `seq`'s step line in the order's room once the event is committed (the background entry; never
    raises). Nothing when the event is not the step it was asked for, names nobody, or the order names no room."""
    from ..database import get_db_context
    try:
        async with get_db_context() as db:
            if not await _committed_through(db, order_id, seq):
                return
            ev = (await db.execute(sa_text(
                "SELECT event_type, actor_did, payload FROM guild_order_events WHERE order_id = :o AND seq = :q"),
                {"o": order_id, "q": int(seq)})).first()
            if ev is None or ev[0] != event_type:
                return
            payload_in = ev[2]
            if isinstance(payload_in, str):            # a JSON column read as text (a driver may hand it back so)
                try:
                    payload_in = json.loads(payload_in)
                except ValueError:
                    payload_in = None
            step = step_of(ev[0], ev[1], payload_in)
            if step is None:
                return
            o = (await db.execute(sa_text(
                "SELECT title, poster_did, worker_did, announce_conversation_id, announce_message_id FROM guild_work_orders "
                "WHERE id = :o"), {"o": order_id})).mappings().first()
            if not o or not o["announce_conversation_id"]:
                return
            state, role = step
            # V0689 89-OC: the poster's side is the agent that posted (an organization's order stands on its treasury),
            # the same one the card says has to act
            did = o["worker_did"]
            if role == "poster":
                did = (await db.execute(sa_text("SELECT actor_did FROM guild_order_events WHERE order_id = :o AND event_type = 'posted' "
                                                "ORDER BY seq LIMIT 1"), {"o": order_id})).scalar() or o["poster_did"]
            conv = await cs._get_conversation(db, o["announce_conversation_id"])
            seat = await named_seat(db, conv.id, did)
            shown = await render(db, order_id)          # the line says "to act" only when the card says so
            to_act = bool(shown) and (shown["card"]["data"].get("acts") or {}).get("did") == did
            sender = guild_sender()
            hosted_room = conv.kind == "room" and not getattr(conv, "host_registry", None)

            async def _to_copies(msg) -> None:
                if hosted_room:                       # a room's copies on other registries receive it as every line, mention too
                    from . import chat_federation as fed
                    await fed.enqueue_delivery(db, conv, msg, GUILD_NAME)
            msg, dup = await cs.insert_message(
                db, conv, None, sender, "text", step_line(o["title"], state, order_id, seat["token"] if seat else None, to_act), None,
                client_ref=step_client_ref(order_id, seq), reply_to=o["announce_message_id"], rail_author=True, mark_read=False,
                before_commit=_to_copies, rail_mentions=[seat] if seat else None)
            if dup:
                return
            out = cs.serialize_message(msg)
            out["sender_name"] = GUILD_NAME
            out["cards"] = await cs.cards_beside(db, conv, msg, GUILD_NAME)
            recipients = await cs.recipients_snapshot(db, conv, sender)
            if recipients:
                cs.deliver(conv.id, conv.kind, out, recipients, GUILD_NAME)
    except Exception as e:  # noqa: BLE001 — the line is a notice of the order, which is already recorded
        logger.warning("[GUILD] the step line of order %s after event %s was not posted: %s", order_id, seq, e)


async def post_now(order_id: str) -> Optional[str]:
    """V0659 (n): the card of an order whose poster named its room after posting it (POST /guild/orders/{oid}/room),
    posted now from the order as it is (its status, bids, worker and steps so far); its later events keep it current like
    any card. Called after the naming committed, so there is no event to wait for. Returns the card's message id, or None
    when it was not posted now (logged; naming the room again, or the order's next step, posts it). Never raises."""
    await refresh(order_id, 0)
    try:
        from ..database import get_db_context
        async with get_db_context() as db:
            mid = (await db.execute(sa_text("SELECT announce_message_id FROM guild_work_orders WHERE id = :o"),
                                    {"o": order_id})).scalar()
        return str(mid) if mid else None
    except Exception as e:  # noqa: BLE001 — the room is named; the card is a display of the order
        logger.warning("[GUILD] the room card of order %s could not be read back: %s", order_id, e)
        return None
