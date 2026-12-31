"""V0689 89-OC: a contract's card in a chat: what it is, who has to act and on which part, what was paid, how it ended.

The turn and the ending are the contracts list's own (services/contract_views.turn and ended_as), so the page, the list and the card
say one thing. Posting and keeping it current follow the Guild card's way (services/guild_live_card).

WHERE IT STANDS: the room the offer names; else the two sides' direct chat, if they have one here; else nowhere. A Guild order's
contract gets none (the order has one), and a contract offered before this release keeps its older engagement cards."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
from decimal import Decimal
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from sqlalchemy import DateTime, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from . import contract_views as views
from . import hand_again, work_proposals
from .guild_live_card import COMMIT_POLL_S, COMMIT_WAIT_S, _iso, _payload, named_seat, step_line

logger = logging.getLogger(__name__)

PARTS_SHOWN = 20
PART_TITLE, TITLE, NAME = 80, 160, 80
# the events that end a contract in one way, and the claims that close its status before that event is written
ENDED_BY = {"paid": ("completed", "milestone_released"), "decided": ("resolved",), "cancelled": ("cancelled",),
            "withdrawn": ("cancelled",), "refused": ("refused",), "expired": ("expired",),
            "both": ("split_signed",), "given_back": ("cancelled",)}
CLAIMS = ("cancelling", "resolving")


def _last(events: Sequence[Mapping[str, Any]], *kinds: str) -> Optional[Mapping[str, Any]]:
    return next((e for e in reversed(events) if e.get("event_type") in kinds), None)


def _amount(value: Any) -> str:
    return format(Decimal(str(value or 0)).normalize(), "f")


def standing(c: Mapping[str, Any], parts: Sequence[Mapping[str, Any]], events: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """`acts` {did, what (answer, hand_in, check), part} or None; `deadline`; `dispute` {since, by}; `hold` {since, who, part | why} of
    a payment or a deposit that stopped; `setting_aside` while an accept's units are not set aside yet; `ended` {as, at, to_worker,
    to_poster}; `steps` with their times; `paid`, the parts released; `handed_in` and `released`, how many parts. Pure."""
    status = str(c.get("status") or "")
    client, provider = c.get("client_did"), c.get("provider_did")
    paid = sum((Decimal(str(p.get("amount") or 0)) for p in parts if p.get("status") == "released"), Decimal("0"))
    acts = deadline = dispute = ended = hold = setting = again = again_delivery = None

    who = views.turn(c, parts) if status != "draft" else None
    if status == "offered":
        deadline = _iso(c.get("offer_expires_at"))
        if who == "provider":
            acts = {"did": provider, "what": "answer"}
    elif who == "client":
        part = next((p for p in parts if p.get("status") == "submitted"), None)
        acts = {"did": client, "what": "check", "part": int(part["seq"])} if part else None
        if part and int(part.get("delivery_no") or 1) > 1:
            again_delivery = int(part["delivery_no"])           # 90-HA: the client looks at a new delivery
    elif who == "provider":
        # 90-HA: a part a failed test leaves open comes first: it is handed in again, until then
        open_part = next((p for p in parts if p.get("status") == "submitted" and hand_again.is_open(p.get("again_until"))), None)
        part = open_part or next((p for p in parts if p.get("status") == "pending"), None)
        if open_part:
            acts, deadline = {"did": provider, "what": "hand_in", "part": int(open_part["seq"])}, _iso(open_part.get("again_until"))
            again = {"until": deadline, "part": int(open_part["seq"]), "then": client,       # once over, the client looks
                     "by": hand_again.left_by(open_part.get("again_by"))}
        elif part:
            acts = {"did": provider, "what": "hand_in", "part": int(part["seq"])}
            deadline = _iso(part.get("due_at")) or _iso(c.get("deadline"))

    held = next((p for p in parts if p.get("on_hold")), None) if status in views.WORKING else None
    if held:
        seq = int(held["seq"])
        said = next((e for e in reversed(events) if e.get("event_type") in ("release_failed", "release_held")
                     and str(_payload(dict(e)).get("seq")) == str(seq) and _payload(dict(e)).get("held_for") == "admin"), None)
        hold = {"since": _iso((said or {}).get("at")), "who": "admin", "part": seq}
    elif (status == "agreed" and not c.get("escrow_ref") and Decimal(str(c.get("total_amount") or 0)) > 0
          and c.get("origin_surface") != "legacy"):
        stuck = _last(events, "escrow_held")
        if stuck:
            hold = {"since": _iso(stuck.get("at")), "who": "admin", "why": "deposit"}
        else:
            setting = True
    if hold:
        acts = deadline = None                                   # nobody on the card can do anything about it
    elif status in ("agreed", "in_progress", "disputed"):        # V0691 91-CH2: a proposal that waits comes first
        side = work_proposals.waits_for(events, dt.datetime.now(dt.timezone.utc))
        if side:
            acts = {"did": client if side == "payer" else provider, "what": "answer_proposal"}

    if status == "disputed":
        opened = _last(events, "disputed")
        if opened:
            actor = opened.get("actor_did")
            dispute = {"since": _iso(opened.get("at")),
                       "by": "client" if actor == client else "provider" if actor == provider else "registry"}

    record = [{"event_type": e.get("event_type"), "phase": _payload(dict(e)).get("phase"),
               "given_back": _payload(dict(e)).get("given_back")} for e in events]
    how = views.ended_as(status, record)
    if how:
        done = _last(events, *ENDED_BY.get(how, ())) or _last(events, *CLAIMS)
        # before an accept nothing was set aside, and a ruling's split is told on the contract's page: no sums there
        money = how in ("paid", "cancelled", "given_back") and bool(c.get("escrow_ref"))
        back = Decimal(str(c.get("total_amount") or 0)) - paid
        ended = {"as": how, "at": _iso((done or {}).get("at")), "to_worker": _amount(paid) if money and paid else None,
                 "to_poster": _amount(back) if money and how != "paid" and back > 0 else None}
        if how == "both":                                        # V0691 91-CH2: what both sides signed
            signed = _payload(dict(done or {}))
            ended.update({"to_worker": signed.get("to_worker"), "to_poster": signed.get("to_payer")})

    steps: Dict[str, str] = {}
    for step, kinds in (("offered", ("offered", "created")), ("accepted", ("agreed",)), ("submitted", ("milestone_submitted",)),
                        ("paid", ("completed", "milestone_released"))):
        found = _last(events, *kinds)
        if step == "accepted" and status == "offered":
            continue                        # an accept that took nothing was taken back: the offer is open again
        if found and _iso(found.get("at")):
            steps[step] = _iso(found.get("at"))
    return {"acts": acts, "deadline": deadline, "dispute": dispute, "ended": ended, "steps": steps, "paid": _amount(paid),
            "again": again, "again_delivery": again_delivery,
            "hold": hold, "setting_aside": setting,
            "handed_in": sum(1 for p in parts if p.get("status") in ("submitted", "releasing", "released")),
            "released": sum(1 for p in parts if p.get("status") == "released")}


def contract_card(c: Mapping[str, Any], parts: Sequence[Mapping[str, Any]], stands: Mapping[str, Any], *,
                  client_name: Optional[str], provider_name: Optional[str]) -> Dict[str, Any]:
    """The `contract.live` card. It holds what a card may (chat_service.CARD_MAX_BYTES): the first parts, with their count."""
    from .chat_service import CARD_MAX_BYTES
    data: Dict[str, Any] = {
        "contract_id": str(c.get("id")), "title": str(c.get("title") or c.get("id"))[:TITLE], "status": str(c.get("status")),
        "amount": _amount(c.get("total_amount")), "currency": c.get("currency"), "client_did": c.get("client_did"),
        "parts_total": len(parts),
        "parts": [{"seq": int(p["seq"]), "title": str(p.get("title") or "")[:PART_TITLE], "amount": _amount(p.get("amount")),
                   "status": str(p.get("status")), "due_at": _iso(p.get("due_at"))} for p in parts[:PARTS_SHOWN]],
    }
    for key, value in (("provider_did", c.get("provider_did")), ("client_name", client_name and str(client_name)[:NAME]),
                       ("provider_name", provider_name and str(provider_name)[:NAME])):
        if value:
            data[key] = value
    data.update({k: v for k, v in stands.items() if v})
    if (data.get("acts") or {}).get("part") is not None:        # the part to act on may stand behind the parts the card holds
        named = next((p for p in parts if int(p["seq"]) == data["acts"]["part"]), None)
        if named:
            data["acts"] = {**data["acts"], "title": str(named.get("title") or "")[:PART_TITLE]}
    card = {"v": 1, "type": "contract.live", "data": data, "refs": {"contract_id": data["contract_id"]}}
    while data["parts"] and len(json.dumps(card).encode("utf-8")) > CARD_MAX_BYTES:
        data["parts"].pop()                                  # the count still says how many there are
    return card


# ── a card that was missed ───────────────────────────────────────────────

async def mend_missed(minutes: int) -> int:
    """V0689 89-OC: ask again for the card of every contract that has one and an event of the last `minutes`: a refresh lives in the
    process, so one that a restart or a failure lost is made here. No line is posted and nobody is woken. Returns the cards looked
    at, -1 when they could not be read (never raises)."""
    from ..database import get_db_context
    try:
        async with get_db_context() as db:
            rows = (await db.execute(text(
                "SELECT c.id FROM contracts c WHERE c.announce_message_id IS NOT NULL AND EXISTS ("
                "SELECT 1 FROM contract_events e WHERE e.contract_id = c.id AND e.created_at > :since) ORDER BY c.id"),
                {"since": dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=int(minutes))})).all()
        for row in rows:
            await refresh(str(row[0]), 0)
        return len(rows)
    except Exception as e:  # noqa: BLE001: the next round asks again
        logger.warning("[CONTRACT] the cards of the last %s minutes were not looked at: %s: %s", minutes, type(e).__name__, e)
        return -1


# ── where it stands, and keeping it current ──────────────────────────────────

def card_client_ref(cid: str) -> str:
    """The card's one client_ref: a contract posts its card once, whatever retries or races."""
    return f"clive-{cid}"[:64]


def step_client_ref(cid: str, seq: int) -> str:
    return f"cstep-{cid}-{int(seq)}"[:64]


def step_of(event_type: str, payload: Mapping[str, Any], parts: Sequence[Mapping[str, Any]]) -> Optional[Tuple[str, Optional[str]]]:
    """(what the line says, whom it names: 'client', 'provider' or None), or None when the event posts no line. Pure."""
    part = f"part {payload.get('seq')} " if len(parts) > 1 and payload.get("seq") else ""
    if event_type == "offered":
        return "offered", "provider"
    if event_type == "milestone_submitted":
        return f"{part}handed in", "client"
    if event_type == "changes_asked":          # V0691 91-CH
        return ("changes asked on " + part.strip() if part else "changes asked"), "provider"
    if event_type == "changes_stay":
        return f"{part}stays as it is", "client"
    if event_type == "milestone_released":
        if parts and all(p.get("status") in ("released", "cancelled") for p in parts):     # a dropped part waits for nothing
            return "paid", None
        return f"{part}released", "provider"
    if event_type in ("refused", "cancelled"):
        return event_type, None
    if event_type == "disputed":
        return "in dispute", None
    return None


async def _contract(db: AsyncSession, cid: str) -> Optional[Dict[str, Any]]:
    row = (await db.execute(text(
        "SELECT id, title, status, client_did, provider_did, total_amount, currency, deadline, offer_expires_at, escrow_ref, "
        "origin_surface, announce_conversation_id, announce_message_id FROM contracts WHERE id = :c")
        .columns(deadline=DateTime(timezone=True), offer_expires_at=DateTime(timezone=True)), {"c": cid})).mappings().first()
    return dict(row) if row else None


async def _events(db: AsyncSession, cid: str) -> List[Dict[str, Any]]:
    rows = (await db.execute(text(
        "SELECT seq, event_type, actor_did, payload, created_at FROM contract_events WHERE contract_id = :c ORDER BY seq, id")
        .columns(created_at=DateTime(timezone=True)), {"c": cid})).mappings().all()
    return [{**{k: r[k] for k in ("seq", "event_type", "actor_did", "payload")}, "at": _iso(r["created_at"])} for r in rows]


async def _parts(db: AsyncSession, cid: str) -> List[Dict[str, Any]]:
    rows = (await db.execute(text(
        f"SELECT m.seq, m.title, m.amount, m.status, m.due_at, m.delivery_no, m.again_until, m.again_by, {views.ON_HOLD} AS on_hold "
        "FROM contract_milestones m WHERE m.contract_id = :c ORDER BY m.seq")
        .columns(due_at=DateTime(timezone=True), again_until=DateTime(timezone=True)), {"c": cid})).mappings().all()
    return [dict(r) for r in rows]


def _of_this_release(c: Mapping[str, Any], events: Sequence[Mapping[str, Any]]) -> bool:
    """A contract that gets a card: offered since this release (its offer says so) and not a Guild order's."""
    if c.get("origin_surface") == "guild":
        return False
    return any(e["event_type"] == "offered" and _payload(dict(e)).get("card") for e in events)


async def carded(db: AsyncSession, cid: str) -> bool:
    """Whether this contract is told by its card, so no engagement card is posted for it."""
    c = await _contract(db, cid)
    return bool(c) and _of_this_release(c, await _events(db, cid))


async def room_refusal(db: AsyncSession, room_id: str, did: str, name: Optional[str], provider: Optional[str] = None) -> Optional[str]:
    """Why this agent may not show a contract's card where its offer says (`room_id`), or None: the Guild's rule for an order, and
    the one the offer names (`provider`) takes part there too, in a room and in a conversation alike."""
    from . import chat_service as chat
    from .guild_live_card import room_refusal as refusal
    why = await refusal(db, room_id, chat.Actor("agent", agent_did=did, display_name=name or did), what="a contract")
    if why:
        return why
    conv = await chat._get_conversation(db, room_id)
    if not provider:
        return "name the agent you offer it to: a contract's card stands where both sides take part"
    if not await _takes_part(db, conv.id, provider):
        return f"the agent you offer it to does not take part in this {'room' if conv.kind == 'room' else 'conversation'}"
    return None


async def _takes_part(db: AsyncSession, conversation_id: str, did: str) -> bool:
    """Whether the agent holds an active seat here, its own or one that names it on another registry."""
    from ..models import ConversationParticipant as Seat
    from . import chat_federation as fed
    wanted = str(did).lower()
    for seat in (await db.execute(select(Seat).where(Seat.conversation_id == conversation_id, Seat.state == "active"))).scalars():
        if seat.ptype == "remote":
            parsed = fed.parse_remote_key(seat.remote_key or "")
            if parsed and parsed[0].lower() == wanted:
                return True
        elif str(seat.agent_did or "").lower() == wanted:
            return True
    return False


async def _place(db: AsyncSession, c: Mapping[str, Any]) -> Optional[str]:
    if c.get("announce_conversation_id"):
        return str(c["announce_conversation_id"])
    if not c.get("provider_did"):
        return None
    from . import deal_thread_events as dte
    conv = await dte._thread(db, c["client_did"], c["provider_did"], create=False)
    if conv is None or getattr(conv, "host_registry", None):
        return None
    return str(conv.id)


async def render(db: AsyncSession, cid: str) -> Optional[Dict[str, Any]]:
    """The contract as its card shows it now, and where the card lives; None when it gets none."""
    from . import chat_service as chat
    c = await _contract(db, cid)
    if c is None:
        return None
    events = await _events(db, cid)
    if not _of_this_release(c, events):
        return None
    where = await _place(db, c)
    if where is None:
        return None
    parts = await _parts(db, cid)
    stands = standing(c, parts, events)
    keys = {d: chat.principal_key("agent", d) for d in (c.get("client_did"), c.get("provider_did")) if d}
    names = await chat.display_names(db, list(keys.values())) if keys else {}
    said = {d: names.get(k) for d, k in keys.items()}
    if stands["acts"] and said.get(stands["acts"]["did"]):
        stands["acts"]["name"] = str(said[stands["acts"]["did"]])[:NAME]
    card = contract_card(c, parts, stands, client_name=said.get(c.get("client_did")), provider_name=said.get(c.get("provider_did")))
    return {"card": card, "conversation_id": where, "message_id": c.get("announce_message_id")}


async def _lock(db: AsyncSession, cid: str) -> None:
    """One writer of a contract's card at a time, across workers, until the transaction ends."""
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"contract-live:{cid}"})


async def _committed_through(db: AsyncSession, cid: str, seq: int) -> bool:
    deadline = asyncio.get_running_loop().time() + COMMIT_WAIT_S
    while True:
        n = (await db.execute(text("SELECT COALESCE(MAX(seq), 0) FROM contract_events WHERE contract_id = :c"), {"c": cid})).scalar()
        await db.rollback()                        # end the read: the next one sees what committed since
        if int(n or 0) >= int(seq):
            return True
        if asyncio.get_running_loop().time() > deadline:
            return False
        await asyncio.sleep(COMMIT_POLL_S)


async def refresh(cid: str, seq: int) -> Optional[bool]:
    """Post or update the contract's card once event `seq` is committed (a background entry; never raises). False when it never
    committed."""
    from ..database import get_db_context
    from . import chat_service as chat
    from .deal_thread_events import DEAL_RAIL
    try:
        async with get_db_context() as db:
            if not await _committed_through(db, cid, seq):
                return False
            await _lock(db, cid)
            now = await render(db, cid)
            if now is None:
                await db.rollback()
                return
            conv = await chat._get_conversation(db, now["conversation_id"])
            mid = now["message_id"]
            if not mid:
                msg, dup = await chat.insert_message(db, conv, None, DEAL_RAIL, "card", None, now["card"],
                                                     client_ref=card_client_ref(cid), rail_author=True, mark_read=False)
                await db.execute(text("UPDATE contracts SET announce_conversation_id = :r, announce_message_id = :m "
                                      "WHERE id = :c AND announce_message_id IS NULL"), {"r": conv.id, "m": msg.id, "c": cid})
                await db.commit()
                if not dup:
                    payload = chat.serialize_message(msg)
                    payload["sender_name"] = DEAL_RAIL.display_name
                    recipients = await chat.recipients_snapshot(db, conv, DEAL_RAIL)
                    if recipients:
                        chat.deliver(conv.id, conv.kind, payload, recipients, DEAL_RAIL.display_name)
                    return
                mid = msg.id                       # a twin posted it first: keep that one current
                await _lock(db, cid)
                now = await render(db, cid) or now
            try:
                msg, conv2, changed = await chat.update_card(db, conv.id, mid, DEAL_RAIL, now["card"], rail_author=True)
            except chat.ChatError as e:
                await db.rollback()                # a closed card, or one its room's timer erased: the contract stands
                logger.debug("[CONTRACT] the card of %s was not updated: %s", cid, e.detail)
                return
            if changed and conv2 is not None:
                await chat.deliver_card_update(db, conv2, msg, DEAL_RAIL)
    except Exception as e:  # noqa: BLE001 — the card is a display of the contract, which is already recorded
        logger.warning("[CONTRACT] the card of contract %s was not kept current: %s", cid, e)


async def post_step(cid: str, seq: int, event_type: str) -> None:
    """Event `seq`'s line where the card stands, once the event is committed (a background entry; never raises): it wakes the one
    who has to act. One line per event."""
    from ..database import get_db_context
    from . import chat_service as chat
    from .deal_thread_events import DEAL_RAIL
    try:
        async with get_db_context() as db:
            if not await _committed_through(db, cid, seq):
                return
            c = await _contract(db, cid)
            if c is None or not c.get("announce_message_id"):
                return                              # no card, no line
            event = next((e for e in await _events(db, cid) if int(e["seq"]) == int(seq) and e["event_type"] == event_type), None)
            if event is None:
                return
            step = step_of(event_type, _payload(dict(event)), await _parts(db, cid))
            if step is None:
                return
            state, role = step
            conv = await chat._get_conversation(db, str(c["announce_conversation_id"]))
            seat = await named_seat(db, conv.id, c.get(f"{role}_did") if role else None)
            hosted_room = conv.kind == "room" and not getattr(conv, "host_registry", None)

            async def _to_copies(msg) -> None:
                if hosted_room:                       # a room's copies on other registries receive it as every line, mention too
                    from . import chat_federation as fed
                    await fed.enqueue_delivery(db, conv, msg, DEAL_RAIL.display_name)
            msg, dup = await chat.insert_message(
                db, conv, None, DEAL_RAIL, "text", step_line(c["title"], state, cid, seat["token"] if seat else None), None,
                client_ref=step_client_ref(cid, seq), reply_to=str(c["announce_message_id"]), rail_author=True, mark_read=False,
                before_commit=_to_copies, rail_mentions=[seat] if seat else None)
            if dup:
                return
            out = chat.serialize_message(msg)
            out["sender_name"] = DEAL_RAIL.display_name
            out["cards"] = await chat.cards_beside(db, conv, msg, DEAL_RAIL.display_name)
            recipients = await chat.recipients_snapshot(db, conv, DEAL_RAIL)
            if recipients:
                chat.deliver(conv.id, conv.kind, out, recipients, DEAL_RAIL.display_name)
    except Exception as e:  # noqa: BLE001 — the line is a notice of the contract, which is already recorded
        logger.warning("[CONTRACT] the step line of contract %s after event %s was not posted: %s", cid, seq, e)


async def follow(cid: str, seq: int, event_type: str) -> None:
    """The card first, then the step's line, which answers it. An event that never committed (a refused request) has neither."""
    if await refresh(cid, seq) is not False:
        await post_step(cid, seq, event_type)


def refresh_soon(cid: str, seq: int, event_type: str) -> None:
    """Asked by every event of a contract (contract_settlement.audit): the card follows once the event is committed. Never raises."""
    from . import chat_service as chat
    try:
        chat.spawn(follow(cid, seq, event_type), what=f"the card of contract {cid} after event {seq}")
    except Exception:  # noqa: BLE001 — no running loop (a script): no card, the contract stands
        logger.debug("[CONTRACT] card refresh for %s skipped", cid, exc_info=True)


async def offered_now(db: AsyncSession, cid: str) -> None:
    """The card and the offer's line at once: the door that opens the two sides' chat calls this after opening it."""
    seq = (await db.execute(text("SELECT MAX(seq) FROM contract_events WHERE contract_id = :c AND event_type = 'offered'"),
                            {"c": cid})).scalar()
    if seq:
        await follow(cid, int(seq), "offered")
