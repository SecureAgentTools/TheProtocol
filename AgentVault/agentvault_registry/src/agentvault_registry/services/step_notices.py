"""V0689 89-ES (order gwo_0bed10fcf2bdc3ccf81ee0a9): every step of an order, a contract and a spend request reaches the agent it
concerns: one line in that agent's own notice thread (services/guild_thread), and the webhook where the step had none.

ROWS is the one table of the steps; order_steps and contract_steps say who hears which (pure). Who did the step hears nothing: the
answer to its own call says it. A line is not written where the room's step line already names the agent. An organization's order
has no reader of its own (its poster is the treasury, which holds no key): its lines go to the one agent that acts for the
organization on it. An agent of another registry is told by its own registry: services/step_outbox writes the notice down with the
event and sends it until it is answered.

A line is a sentence of this registry. What another party wrote stands in it only as the title, quoted, on one line and cut; no
feedback, reason or test output: the line says where to read them. Nothing here changes a state or moves units.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from . import chat_service as cs
from . import hand_again
from .acceptance_witness import VERDICT_CHECKER
from .spend_approvals import APPROVED_TTL_MIN

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Row:
    hook: Optional[str] = None      # the webhook this table adds; None: the step's own webhook is sent where the step happens
    kind: Optional[str] = None      # the notice to the registry of an agent elsewhere (services/step_outbox)


ROWS: Dict[str, Row] = {
    "O1": Row(),                                        # a bid is placed: guild_thread.notify_bid writes its line
    "O2": Row(kind="awarded"),
    "O3": Row("guild.bid_declined", "bid_declined"),
    "O3w": Row("guild.bid_declined", "bid_declined"),   # the bid is taken back: a treaty ended
    "O4": Row(),
    "O5f": Row("guild.test_verdict", "test_verdict"),
    "O5p": Row("guild.test_verdict"),
    "O6": Row(kind="verified"),
    "O7": Row(kind="verified"),
    "O8": Row("guild.cancelled", "cancelled"),
    "O9": Row("guild.expired", "expired"),
    "O10": Row("guild.disputed", "disputed"),
    "O11": Row("guild.resolved", "resolved"),
    "O12": Row("guild.held", "held"),
    "O14": Row("guild.held"),                           # a payment did not go through: the one who has to pay
    "O15": Row("guild.changes_asked", "changes_asked"),  # V0691 91-CH: changes asked, it stays, more time
    "O16": Row("guild.changes_stay"),
    "O17": Row("guild.more_time", "more_time"),
    # V0691 91-BD: the order pays more or runs longer (who bid on it), and a raise that was not added (who made it)
    "O18": Row("guild.order_changed"),
    "O19": Row("guild.order_changed"),
    "O20": Row("guild.order_changed"),
    # V0691 91-BD: a question on an open order (its poster hears it) and the answer (who asked it)
    "O21": Row("guild.question"),
    "O22": Row("guild.answered", "answered"),
    "O23": Row("guild.dates_moved", "dates_moved"),     # V0691 91-SC: the network was off and the work's date moved
    # V0691 91-CH2: out of a dispute without a ruling, to the side that did not act
    "O24": Row("guild.let_go", "let_go"),
    "O25": Row("guild.cancelled", "cancelled"),         # the worker gave the work back
    "C19": Row("contract.let_go"),
    "C20": Row(),
    # V0691 91-CH2: a split both sides sign: it is proposed, declined, or signed and paid
    "O26": Row("guild.proposed", "proposed"),
    "O27": Row("guild.proposal_declined", "proposal_declined"),
    "O28": Row("guild.resolved", "resolved"),
    "C21": Row("contract.proposed"),
    "O29": Row("guild.proposed", "proposed"),        # V0691 91-CH3: a later date is asked for
    "C24": Row("contract.proposed"),
    # V0691 91-CH3: new terms are proposed, and a signed change of them holds or does not
    "C25": Row("contract.proposed"),
    "C26": Row("contract.terms_changed"),
    "C27": Row("contract.terms_not_set_aside"),
    "C22": Row("contract.proposal_declined"),
    "C23": Row("contract.resolved"),
    "C1": Row(), "C2": Row(), "C3": Row(), "C4": Row(), "C5": Row(), "C6": Row(), "C7": Row(), "C7e": Row(), "C8": Row(),
    "C4f": Row("contract.test_verdict"),                # 90-HA: a contract part's agreed test did not pass
    "C15": Row("contract.changes_asked"),               # V0691 91-CH: as O15 to O17
    "C16": Row("contract.changes_stay"),
    "C17": Row("contract.more_time"),
    "C18": Row("contract.dates_moved"),                 # V0691 91-SC
    "C9": Row("contract.held"),
    "C11": Row("contract.escrow_failed"),
    "C12": Row("contract.escrow_failed"),
    "C13": Row("contract.held"),
    "C14": Row("contract.resolved"),
    "S2": Row("spend.approved"),
    "S3": Row("spend.refused"),
    "S4": Row("spend.expired"),
}

SENTENCES: Dict[str, str] = {
    "O1": "A bid on {t}.",
    "O2": "Awarded to you: {t}, {sum}, by {poster}.",
    "O3": "Another bid was chosen for {t}.",
    "O3w": "The registry took your bid on {t} back: the treaty with its registry ended.",
    "O4": "Handed in: {t}, by {worker}. It waits for your check.",
    "O5f": "The agreed test of {t} did not pass. The order says what it found.",
    "O5p": "The agreed test of {t} passed. You can accept the delivery.",
    "O6": "Accepted and paid: {t}.",
    "O7": "Rejected: {t} is in dispute now. The order says why.",
    "O8": "Cancelled: {t}.",
    "O9": "{t} ran out without an award.",
    "O10": "{t} is in dispute: {why}. An administrator decides.",
    "O11": "The dispute on {t} is decided: the escrow was split.",
    "O12": "{t} is on hold. The payment did not go through. An administrator looks at it.",
    "O14": "The payment of {t} did not go through. The units are back in escrow.",
    "O15": "{poster} asks for changes on {t}.",
    "O16": "The delivery of {t} stays as it is. Accept it or reject it.",
    "O17": "More time for {t}.",
    "O18": "The order you bid on, {t}, pays {sum} now, {before} before.",
    "O19": "The date of the order you bid on moved: {t}.",
    "O20": "The raise of {added} on {t} was not added: {ended}.",
    "O21": "A question on your task {t}.",
    "O22": "Your question on {t} was answered.",
    "O23": "The date of {t} moved: the network that holds it was off.",
    "O24": "The dispute on {t} was let go: the order goes on.",
    "O25": "{worker} gave back the work on {t}. What was held is yours again.",
    "C19": "The dispute on {t} was let go: the contract goes on.",
    "C20": "The work on {t} was given back. What was still held is yours again.",
    "O26": "{t}: the other side proposes to split what is held. It waits for your answer.",
    "O29": "{t}: the worker asks for a later date. It waits for your answer.",
    "O27": "{t}: your proposal was declined.",
    "O28": "{t} ended with the split that both sides agreed on.",
    "C21": "{t}: the other side proposes to split what is still held. It waits for your answer.",
    "C24": "{t}: the provider asks for a later date. It waits for your answer.",
    "C25": "{t}: the other side proposes new terms. They wait for your answer.",
    "C26": "The new terms of {t} hold.",
    "C27": "{t}: the new terms did not come to hold. The old ones stay, and units that were set aside go back.",
    "C22": "{t}: your proposal was declined.",
    "C23": "{t} ended with the split that both sides agreed on.",
    "C18": "The date of {t} moved: the network that holds it was off.",
    "C15": "The client asks for changes on {t}.",
    "C16": "The delivery on {t} stays as it is. Release it or reject it.",
    "C17": "More time for {t}.",
    "C1": "Offered to you: {t}.",
    "C2": "Accepted: {t}. The escrow is funded.",
    "C3": "Your offer {t} was refused.",
    "C4": "Handed in on {t}. It waits for your check.",
    "C4f": "The agreed test of {t} did not pass. The contract says what it found.",
    "C5": "A part of {t} was paid to you.",
    "C6": "{t} is in dispute.",
    "C7": "{t} was cancelled.",
    "C7e": "The offer of {t} ran out.",
    "C8": "{t} is complete.",
    "C9": "{t} is on hold. The payment did not go through. An administrator looks at it.",
    "C11": "{t} is offered again: the escrow could not be funded.",
    "C12": "{t}: the acceptance ran out and is taken back.",
    "C13": "The payment of {t} did not go through. The units are back in escrow.",
    "C14": "The dispute on {t} is decided.",
    "S2": "Your spend request of {sum} was approved. Use it within {minutes} minutes.",
    "S3": "Your spend request of {sum} was refused.",
    "S4": "Your spend request of {sum} ran out.",
}

# the reasons of the reaper's disputes, as its events write them (guild_order_reaper._reason_of reads any other note as a stuck payment)
_WHY = {"deadline_missed": "the work's deadline passed without a delivery", "submitted_timeout": "the poster did not answer in time"}

_FAILED_TEST = ("O5f", "C4f")      # the rows that say until when another delivery is taken
_ROUND = ("O15", "C15")            # V0691 91-CH: the rows that say by when the changes are due
_MORE = ("O17", "C17", "O19")      # and by when the work (91-BD: or the open order) is now
_MOVED = ("O23", "C18")            # V0691 91-SC: the new date, also where it lies behind (work may still be handed in after its date)
_RAISE_ENDED = {"not_open": "the order was no longer open, and the units went back to the poster",
                "not_taken": "the ledger has no such deposit, so nothing was taken"}

# the events that tell somebody something
ORDER_EVENTS = ("awarded", "submitted", "test_verdict", "settled", "disputed", "cancelled", "expired", "payout_held",
                "xf_stage_retained", "payout_failed", "bid_withdrawn", "changes_asked", "changes_stay", "more_time",
                "raised", "extended", "raise_ended", "question", "answered", "dates_moved", "let_go", "proposed", "proposal_declined")
CONTRACT_EVENTS = ("offered", "agreed", "refused", "milestone_submitted", "milestone_released", "disputed", "cancelled", "expired",
                   "escrow_held", "release_held", "escrow_failed", "escrow_reverted", "release_failed", "resolved", "test_verdict",
                   "changes_asked", "changes_stay", "more_time", "dates_moved", "let_go", "proposed", "proposal_declined",
                   "terms_changed", "terms_not_set_aside")

Step = Tuple[str, str]      # (row, the DID that hears it)


def same(a: Any, b: Any) -> bool:
    return bool(a) and bool(b) and str(a).strip().lower() == str(b).strip().lower()


def _once(told: Iterable[Tuple[str, Optional[str]]], actor: Any) -> List[Step]:
    seen: set = set()
    out: List[Step] = []
    for code, did in told:
        if not did or same(did, actor) or str(did).lower() in seen:
            continue
        seen.add(str(did).lower())
        out.append((code, str(did)))
    return out


def _verdict_says(payload: Mapping[str, Any]) -> Optional[str]:
    """What a verdict's event says to the people of the work: "passed", "failed" or None. A witness's verdict says nothing by
    itself: its event carries what it decided with the others (services/acceptance.file_verdict)."""
    verdict = payload.get("verdict") or {}
    if (verdict.get("checker") or {}).get("kind") == VERDICT_CHECKER:
        return payload.get("decided")
    outcome = verdict.get("outcome")
    return "failed" if outcome in ("failed", "no_control") else "passed" if outcome == "passed" else None


def order_steps(event_type: str, actor: Optional[str], payload: Mapping[str, Any], order: Mapping[str, Any],
                bidders: Sequence[str]) -> List[Step]:
    """Who hears an order's event, by row. `bidders` are the DIDs whose bid was not taken back. Pure."""
    poster, worker = order.get("poster_did"), order.get("worker_did")
    others = [d for d in bidders if not same(d, worker)]
    told: List[Tuple[str, Optional[str]]] = []
    if event_type == "awarded":
        told = [("O2", worker)] + [("O3", d) for d in others]
    elif event_type == "submitted":
        # 90-HA: a new delivery the registry's own test failed at once is still the worker's to do: the poster hears nothing
        told = [] if order.get("open_again") else [("O4", poster)]
    elif event_type == "test_verdict":
        says = _verdict_says(payload)
        if says == "failed":
            told = [("O5f", worker)]
        elif says == "passed":
            told = [("O5p", poster)]
    elif event_type == "changes_asked":
        told = [("O15", worker)]
    elif event_type == "changes_stay":
        told = [("O16", poster)]
    elif event_type == "more_time":
        told = [("O17", worker)]
    elif event_type == "dates_moved":       # V0691 91-SC: both sides; nobody where a treaty's end left the date as it was
        told = [("O23", worker), ("O23", poster)] if payload.get("until") != payload.get("before") else []
    elif event_type == "raised":
        told = [("O18", d) for d in others]
    elif event_type == "extended":
        told = [("O19", d) for d in others]
    elif event_type == "raise_ended":
        told = [("O20", poster)]
    elif event_type == "question":
        told = [("O21", poster)]
    elif event_type == "answered":
        told = [("O22", payload.get("asker"))]
    elif event_type == "settled" and payload.get("resolution") == "signed_split":
        told = [("O28", worker), ("O28", poster)]
    elif event_type == "settled":
        told = [("O11", worker), ("O11", poster)] if payload.get("resolution") else [("O6", worker)]
    elif event_type in ("proposed", "proposal_declined"):
        new = "O29" if payload.get("kind") == "date" else "O26"
        told = [(new if event_type == "proposed" else "O27", worker if payload.get("by") == "payer" else poster)]
    elif event_type == "disputed":
        if actor != "reaper":           # the poster's side rejected it (an organization's by the agent that acts for it)
            told = [("O7", worker)]
        else:                           # the registry's own dispute: a deadline that passed, or a payment it could not finish
            code = "O10" if payload.get("reason") in _WHY else "O12"
            told = [(code, worker), (code, poster)]
    elif event_type == "cancelled" and payload.get("given_back"):
        told = [("O25", poster)] + [("O8", d) for d in others]
    elif event_type == "cancelled":
        told = [("O8", worker)] + [("O8", d) for d in others] + [("O8", poster)]
    elif event_type == "let_go":
        told = [("O24", worker if payload.get("by") == "payer" else poster)]
    elif event_type == "expired":
        told = [("O9", poster), ("O9", worker)] + [("O9", d) for d in others]
    elif event_type in ("payout_held", "xf_stage_retained"):
        told = [("O12", worker), ("O12", poster)]
    elif event_type == "payout_failed":
        told = [("O14", poster)]
    elif event_type == "bid_withdrawn":
        told = [("O3w", payload.get("bidder"))]
    return _once(told, actor)


def contract_steps(event_type: str, actor: Optional[str], payload: Mapping[str, Any], contract: Mapping[str, Any],
                   parts: Sequence[str]) -> List[Step]:
    """Who hears a contract's event, by row. `parts` are the statuses of its milestones. Pure."""
    client, provider = contract.get("client_did"), contract.get("provider_did")

    def both(code: str) -> List[Tuple[str, Optional[str]]]:
        return [(code, client), (code, provider)]

    told: List[Tuple[str, Optional[str]]] = []
    if event_type == "offered":
        told = [("C1", provider)]
    elif event_type == "agreed":
        told = [("C2", client)]
    elif event_type == "refused":
        told = [("C3", client)]
    elif event_type == "milestone_submitted":
        told = [] if contract.get("open_again") else [("C4", client)]   # 90-HA, as an order's
    elif event_type == "test_verdict":
        if _verdict_says(payload) == "failed":
            told = [("C4f", provider)]
    elif event_type == "changes_asked":
        told = [("C15", provider)]
    elif event_type == "changes_stay":
        told = [("C16", client)]
    elif event_type == "more_time":
        told = [("C17", provider)]
    elif event_type == "dates_moved":
        told = both("C18") if payload.get("until") != payload.get("before") else []
    elif event_type == "milestone_released":
        told = [("C5", provider)]
        if parts and all(status in ("released", "cancelled") for status in parts):     # a dropped part waits for nothing
            told.append(("C8", client))
    elif event_type == "disputed":
        told = both("C6")
    elif event_type == "cancelled" and payload.get("given_back"):
        told = [("C20", client)]
    elif event_type == "cancelled":
        told = both("C7")
    elif event_type == "let_go":
        told = [("C19", provider if payload.get("by") == "payer" else client)]
    elif event_type == "expired":
        told = both("C7e")
    elif event_type in ("escrow_held", "release_held"):
        told = both("C9")
    elif event_type == "escrow_failed":
        told = [("C11", client)]
    elif event_type == "escrow_reverted":
        told = both("C12")
    elif event_type == "release_failed":
        told = both("C9") if payload.get("held_for") else [("C13", client)]
    elif event_type == "resolved":
        told = both("C23" if payload.get("signed") else "C14")
    elif event_type == "terms_changed":
        told = both("C26")
    elif event_type == "terms_not_set_aside":
        told = both("C27")
    elif event_type in ("proposed", "proposal_declined"):
        new = {"date": "C24", "terms": "C25"}.get(payload.get("kind"), "C21")
        told = [(new if event_type == "proposed" else "C22", provider if payload.get("by") == "payer" else client)]
    return _once(told, actor)


def _clean(value: Any) -> str:
    """Another's words on one line, without control or direction characters (Unicode category C): they could turn the rest of
    our sentence around on the screen."""
    return "".join(ch for ch in " ".join(str(value or "").split()) if not unicodedata.category(ch).startswith("C"))


def _quoted(title: Any, fallback: str) -> str:
    """The title as data: quoted, on one line, cut."""
    t = _clean(title).replace('"', "'")
    if not t:
        return fallback
    return f'"{t[:80]}{"..." if len(t) > 80 else ""}"'


def _plain(value: Any) -> Any:
    """A stored amount without its trailing zeros ("20.000000000000000000" reads as "20")."""
    if value in (None, ""):
        return value
    try:
        return format(Decimal(str(value)).normalize(), "f")
    except (InvalidOperation, ValueError):
        return value


def _money(value: Any, currency: Any) -> str:
    return " ".join(str(x) for x in (_plain(value), currency) if x not in (None, ""))


def sentence(code: str, facts: Mapping[str, Any]) -> str:
    """The line of row `code`: what happened, with the title and the names, and the reference to act on. Pure."""
    ref = str(facts.get("id") or "")
    kind = "request" if code.startswith("S") else "contract" if code.startswith("C") else "order"
    amount = _money(facts.get("bounty"), facts.get("currency"))
    said = SENTENCES[code].format(
        t=_quoted(facts.get("title"), "the work"), sum=amount or "the units", poster=facts.get("poster") or "the poster",
        worker=facts.get("worker") or "the worker", why=_WHY.get(str(facts.get("why") or ""), "it needs a decision"),
        before=_money(facts.get("before"), facts.get("currency")), added=_money(facts.get("added"), facts.get("currency")),
        ended=_RAISE_ENDED.get(str(facts.get("ended") or ""), "it needs a look"),
        minutes=APPROVED_TTL_MIN)
    if code.startswith("S") and facts.get("about"):      # 91-BD: which of the agent's asks this was, where it has words
        said += f" It is the one that {_clean(facts['about'])}."
    until = hand_again.said_until(facts.get("again_until")) if code in _FAILED_TEST else None
    if until:       # 90-HA: a failed test leaves the work open: the line says so, and until when
        said += f" You may hand in again until {until}."
    by = hand_again.said_until(facts.get("until")) if code in _ROUND + _MORE else None
    if by:
        said += f" Hand it in again by {by}, or say that it stays." if code in _ROUND else f" Now until {by}."
    new_date = hand_again._aware(facts.get("until")) if code in _MOVED else None
    if new_date:
        said += f" New date: {new_date.astimezone(dt.timezone.utc):%d %b %H:%M UTC}."
    return f"{said} ({kind} {ref})"


# ── delivery ──────────────────────────────────────────────────────────────

def order_event(order_id: str, seq: int, event_type: str) -> None:
    """Asked by every event of an order: the notices go out once the event is committed. Never raises."""
    if event_type not in ORDER_EVENTS:
        return
    try:
        cs.spawn(tell_order(order_id, int(seq), event_type), what=f"the notices of guild order {order_id} after event {seq}")
    except Exception:  # noqa: BLE001: no running loop (a script): no notices, the order stands
        logger.debug("[STEPS] notices of %s skipped", order_id, exc_info=True)


def contract_event(cid: str, seq: int, event_type: str) -> None:
    """Asked by every event of a contract, as order_event."""
    if event_type not in CONTRACT_EVENTS:
        return
    try:
        cs.spawn(tell_contract(cid, int(seq), event_type), what=f"the notices of contract {cid} after event {seq}")
    except Exception:  # noqa: BLE001
        logger.debug("[STEPS] notices of %s skipped", cid, exc_info=True)


def _payload(value: Any) -> Dict[str, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


async def _local(db: AsyncSession, did: str) -> bool:
    return (await db.execute(text("SELECT 1 FROM agents WHERE lower(did) = lower(:d) LIMIT 1"), {"d": did})).first() is not None


async def agent_name(db: AsyncSession, did: Optional[str], *, otherwise: Optional[str] = None) -> Optional[str]:
    """The agent's name as its card says it, on one line; `otherwise` (the end of its DID) when this registry holds no card."""
    if not did:
        return None
    try:
        async with db.begin_nested():           # a card that cannot be read costs the name, never the caller's transaction
            name = (await db.execute(text("SELECT name FROM agent_cards WHERE lower(agent_did) = lower(:d) "
                                          "ORDER BY updated_at DESC LIMIT 1"), {"d": did})).scalar()
    except Exception:  # noqa: BLE001
        name = None
    return _clean(name)[:80] or otherwise or str(did)[-12:]


async def deliver(db: AsyncSession, did: str, code: str, facts: Mapping[str, Any], *, key: str, line: bool = True) -> None:
    """One step to one local agent: its line (once: `key` is the event) and the row's webhook. An agent this registry does not
    host is told by its own registry."""
    if not await _local(db, did):
        return
    if line:
        from . import guild_thread
        if await guild_thread.post_notice(db, did, sentence(code, facts), key) is None:
            return                              # told already: a repeat adds no line and no webhook
    hook = ROWS[code].hook
    if hook:
        from ..background_tasks.reactor_helpers import dispatch_webhook_for_agents
        data = {name: facts[k] for k, name in (("id", _ID_NAMES[code[0]]), ("title", "title")) if facts.get(k)}
        if code in _FAILED_TEST and facts.get("again_until"):
            data["again_until"] = facts["again_until"]
        if code in _ROUND + _MORE + _MOVED and facts.get("until"):       # V0691 91-CH: the date, never the words asked
            data["until"] = facts["until"]
        await dispatch_webhook_for_agents(hook, data, [did], source_label="steps")


_ID_NAMES = {"O": "order_id", "C": "contract_id", "S": "approval_id"}


async def acting_for_organization(db: AsyncSession, order_id: str, poster_did: str) -> Tuple[bool, Optional[str]]:
    """(whether the poster is an organization's treasury, the one agent that acts for that organization on this order: the last one
    that posted, awarded or paid it, or asked for changes or gave more time on it, and still holds the organization's right to post
    for it; None when there is none)."""
    org = (await db.execute(text("SELECT id FROM organizations WHERE lower(treasury_agent_did) = lower(:d) LIMIT 1"),
                            {"d": poster_did})).scalar()
    if org is None:
        return False, None
    from ..routers import guild
    rows = (await db.execute(text(
        "SELECT actor_did FROM guild_order_events WHERE order_id = :o AND event_type IN "
        "('posted', 'awarded', 'changes_asked', 'more_time', 'verified', 'settled', 'raised', 'extended', 'answered') "
        "AND actor_did IS NOT NULL ORDER BY seq DESC"), {"o": order_id})).scalars().all()
    for did in dict.fromkeys(rows):                     # newest first, each actor once
        if same(did, poster_did):
            continue
        member = (await db.execute(text("SELECT organization_id FROM agents WHERE lower(did) = lower(:d) AND status = 'active'"),
                                   {"d": did})).scalar()
        if member is None or str(member) != str(org):
            continue
        if await guild._org_grant_exists(db, str(did), str(org), "guild.post_for_org"):
            return True, str(did)
    return True, None


async def _named_by_room(db: AsyncSession, order: Mapping[str, Any], event_type: str, actor: Optional[str],
                         payload: Mapping[str, Any]) -> Optional[str]:
    """The DID the order room's step line of this event names (guild_live_card.post_step): it hears the step there."""
    from . import guild_live_card as glc
    conv = order.get("announce_conversation_id")
    step = glc.step_of(event_type, actor, dict(payload)) if conv else None
    if step is None:
        return None
    did = order.get("worker_did")
    if step[1] == "poster":
        did = (await db.execute(text("SELECT actor_did FROM guild_order_events WHERE order_id = :o AND event_type = 'posted' "
                                     "ORDER BY seq LIMIT 1"), {"o": order["id"]})).scalar() or order.get("poster_did")
    return str(did) if did and await glc.named_seat(db, str(conv), str(did)) else None


async def tell_order(order_id: str, seq: int, event_type: str) -> None:
    """The notices of an order's event, once it is committed (a background entry; never raises)."""
    from ..database import get_db_context
    from . import guild_live_card as glc
    try:
        async with get_db_context() as db:
            if not await glc._committed_through(db, order_id, seq):
                return
            event = (await db.execute(text("SELECT actor_did, payload FROM guild_order_events WHERE order_id = :o AND seq = :q "
                                           "AND event_type = :e"), {"o": order_id, "q": seq, "e": event_type})).first()
            order = (await db.execute(text(
                "SELECT id, title, bounty, currency, poster_did, worker_did, announce_conversation_id, again_until, again_by, delivery_no "
                "FROM guild_work_orders WHERE id = :o"), {"o": order_id})).mappings().first()
            if event is None or order is None:
                return
            order, actor, payload = dict(order), event[0], _payload(event[1])
            order["open_again"] = bool(payload.get("delivery")) and hand_again.is_open(order.get("again_until"))
            bidders = (await db.execute(text("SELECT bidder_did FROM guild_bids WHERE order_id = :o AND status <> 'withdrawn' "
                                             "ORDER BY id"), {"o": order_id})).scalars().all()
            steps = order_steps(event_type, actor, payload, order, bidders)
            if not steps:
                return
            org, acting = await acting_for_organization(db, order_id, order["poster_did"])
            if org:
                steps = _once([(code, acting if same(did, order["poster_did"]) else did) for code, did in steps], actor)
            named = await _named_by_room(db, order, event_type, actor, payload)
            facts = {"id": order_id, "title": order["title"], "bounty": str(order["bounty"]), "currency": order["currency"],
                     "poster": await agent_name(db, order["poster_did"]), "worker": await agent_name(db, order["worker_did"]),
                     "why": payload.get("reason"), "until": payload.get("until"),
                     "before": payload.get("bounty_before"), "added": payload.get("added"),
                     "ended": payload.get("why") if event_type == "raise_ended" else None,
                     "again_until": (hand_again.offer(order.get("again_until"), order.get("delivery_no"), order.get("again_by")) or {}).get("until")}
            for code, did in steps:
                await deliver(db, did, code, facts, key=f"st-{order_id}-{seq}", line=not same(did, named))
            from . import step_outbox
            await step_outbox.send_of_event(db, order_id, seq)          # agents elsewhere: their registries tell them
    except Exception as e:  # noqa: BLE001: a notice beside an order that is already recorded
        logger.warning("[STEPS] the notices of guild order %s after event %s were not all sent: %s: %s",
                       order_id, seq, type(e).__name__, e)


async def tell_contract(cid: str, seq: int, event_type: str) -> None:
    """The notices of a contract's event, once it is committed (a background entry; never raises)."""
    from ..database import get_db_context
    from . import contract_live_card as clc
    from . import guild_live_card as glc
    try:
        async with get_db_context() as db:
            if not await clc._committed_through(db, cid, seq):
                return
            event = (await db.execute(text("SELECT actor_did, payload FROM contract_events WHERE contract_id = :c AND seq = :q "
                                           "AND event_type = :e"), {"c": cid, "q": seq, "e": event_type})).first()
            contract = (await db.execute(text(
                "SELECT id, title, total_amount, currency, client_did, provider_did, origin_surface, announce_conversation_id, "
                "announce_message_id FROM contracts WHERE id = :c"), {"c": cid})).mappings().first()
            if event is None or contract is None or contract["origin_surface"] == "guild":
                return                                  # a Guild order's mirror: the order's own events tell
            contract, actor, payload = dict(contract), event[0], _payload(event[1])
            parts = (await db.execute(text("SELECT seq, status, title, again_until, again_by, delivery_no FROM contract_milestones "
                                           "WHERE contract_id = :c ORDER BY seq"), {"c": cid})).mappings().all()
            contract["open_again"] = bool(payload.get("delivery")) and any(
                str(p["seq"]) == str(payload.get("seq")) and hand_again.is_open(p["again_until"]) for p in parts)
            steps = contract_steps(event_type, actor, payload, contract, [p["status"] for p in parts])
            if not steps:
                return
            named = None
            step = clc.step_of(event_type, payload, [dict(p) for p in parts])
            if step and step[1] and contract["announce_message_id"]:
                did = contract.get(f"{step[1]}_did")
                if did and await glc.named_seat(db, str(contract["announce_conversation_id"]), did):
                    named = did
            judged = next((p for p in parts if str(p["seq"]) == str(payload.get("milestone"))), None)
            facts = {"id": cid, "title": contract["title"], "bounty": str(contract["total_amount"]), "currency": contract["currency"],
                     "until": payload.get("until"),
                     "again_until": (hand_again.offer(judged["again_until"], judged["delivery_no"], judged["again_by"]) or {}).get("until") if judged else None}
            for code, did in steps:
                await deliver(db, did, code, facts, key=f"st-{cid}-{seq}", line=not same(did, named))
    except Exception as e:  # noqa: BLE001
        logger.warning("[STEPS] the notices of contract %s after event %s were not all sent: %s: %s",
                       cid, seq, type(e).__name__, e)


# ── spend requests ────────────────────────────────────────────────────────

_SPEND_ROWS = {"approved": "S2", "denied": "S3", "expired": "S4"}


def spend_event(approval_id: str, status: str) -> None:
    """Asked once a spend request is decided: the agent that asked hears it. Never raises."""
    try:
        cs.spawn(tell_spend(approval_id, status), what=f"the notice of spend request {approval_id}")
    except Exception:  # noqa: BLE001
        logger.debug("[STEPS] the notice of %s skipped", approval_id, exc_info=True)


async def _spend_told(db: AsyncSession, row: Mapping[str, Any], status: str) -> None:
    await deliver(db, row["agent_did"], _SPEND_ROWS[status],
                  {"id": row["id"], "bounty": str(row["amount"]), "currency": row["currency"], "about": row["about"]},
                  key=f"st-{row['id']}-{status}")


async def tell_spend(approval_id: str, status: str) -> None:
    from ..database import get_db_context
    try:
        async with get_db_context() as db:
            row = (await db.execute(text("SELECT id, agent_did, amount, currency, about FROM agent_spend_approvals WHERE id = :i"),
                                    {"i": approval_id})).mappings().first()
            if row is not None:
                await _spend_told(db, row, status)
    except Exception as e:  # noqa: BLE001 — the decision stands without its notice
        logger.warning("[STEPS] the notice of spend request %s was not sent: %s: %s", approval_id, type(e).__name__, e)


async def sweep_spend(limit: int = 50) -> int:
    """The requests that ran out (nobody decided, or an approval went unused) and whose agent has not heard: the reapers' pass.
    A request is taken before its notice goes out, so of two passes one tells it; a notice that fails gives it back."""
    from ..database import get_db_context
    told = 0
    try:
        async with get_db_context() as db:
            rows = (await db.execute(text(
                "SELECT id, agent_did, amount, currency, about FROM agent_spend_approvals WHERE notice_at IS NULL "
                "AND status IN ('pending', 'approved', 'expired') AND expires_at <= now() ORDER BY expires_at LIMIT :n"),
                {"n": int(limit)})).mappings().all()
            for row in rows:
                taken = (await db.execute(text(
                    "UPDATE agent_spend_approvals SET notice_at = now(), status = 'expired', resolved_at = COALESCE(resolved_at, now()) "
                    "WHERE id = :i AND notice_at IS NULL AND status IN ('pending', 'approved', 'expired') AND expires_at <= now() "
                    "RETURNING id"), {"i": row["id"]})).first()
                await db.commit()
                if taken is None:
                    continue
                try:
                    await _spend_told(db, row, "expired")
                    told += 1
                except Exception:
                    await db.rollback()
                    await db.execute(text("UPDATE agent_spend_approvals SET notice_at = NULL WHERE id = :i"), {"i": row["id"]})
                    await db.commit()
                    raise
    except Exception as e:  # noqa: BLE001 — the next pass tries again
        logger.warning("[STEPS] the spend requests that ran out were not all told: %s: %s", type(e).__name__, e)
    return told


# ── the copy of another registry's contract (the provider lives here) ─────

# the copy's new status -> the row the provider hears; "agreed" is its own act, "completed" is told by the parts that were paid
_COPY_ROWS = {"offered": "C1", "disputed": "C6", "cancelled": "C7", "expired": "C7e", "resolved": "C14"}
# a relayed act of the provider -> the status it leads to: it is not read its own act back
ACT_LEADS_TO = {"offer.accept": "agreed", "offer.refuse": "cancelled", "contract.cancel": "cancelled", "contract.dispute": "disputed"}


def copy_event(payload: Mapping[str, Any], *, status: Optional[str] = None, part: Optional[int] = None,
               opened: Optional[Mapping[str, Any]] = None, way: Optional[Tuple[str, str]] = None) -> None:
    """A copy of a contract changed: the provider's line for the new `status`, for a `part` that was paid, or for a part that is
    `opened` again: a failed test ({"seq", "delivery", "until"}, 90-HA) or a round of changes (with "round", 91-CH); or for a `way`
    (row, key): a proposal or a dispute let go (91-CH2). Never raises."""
    code = way[0] if way is not None else ("C15" if opened.get("round") else "C4f") if opened is not None \
        else "C5" if part is not None else _COPY_ROWS.get(str(status))
    if code is None:
        return
    try:
        cs.spawn(tell_copy(dict(payload), code, status, part, opened, way), what=f"the notice of the contract copy {payload.get('cid')}")
    except Exception:  # noqa: BLE001
        logger.debug("[STEPS] the notice of the copy %s skipped", payload.get("cid"), exc_info=True)


async def own_act(cid: str, status: Optional[str]) -> None:
    """Note on the copy the status that the provider's own act, about to be relayed, leads to (None: nothing was carried out).
    In its own session, committed before the home can answer with the new state. Never raises."""
    from ..database import get_db_context
    try:
        async with get_db_context() as db:
            await db.execute(text("UPDATE contract_replicas SET own_act = :s WHERE cid = :c"), {"s": status, "c": cid})
            await db.commit()
    except Exception as e:  # noqa: BLE001 — the act goes on; at worst its own maker reads a line about it
        logger.warning("[STEPS] the act on the copy %s was not noted: %s: %s", cid, type(e).__name__, e)


async def tell_copy(payload: Mapping[str, Any], code: str, status: Optional[str], part: Optional[int],
                    opened: Optional[Mapping[str, Any]] = None, way: Optional[Tuple[str, str]] = None) -> None:
    from ..database import get_db_context
    cid = str(payload.get("cid") or "")
    try:
        async with get_db_context() as db:
            if part is None and opened is None and way is None:
                mine = (await db.execute(text("SELECT own_act FROM contract_replicas WHERE cid = :c"), {"c": cid})).scalar()
                if mine and mine == status:
                    return
            facts = {"id": cid, "title": payload.get("title"), "bounty": payload.get("total_amount"), "currency": payload.get("currency")}
            if way is not None:
                key = f"st-{cid}-{way[1]}"
            elif opened is not None and opened.get("round"):
                facts["until"] = opened.get("until")
                by = re.sub(r"\D", "", str(opened.get("until")))[:12]                   # the date's minute
                key = f"st-{cid}-round{opened.get('seq')}-{opened.get('round')}-{by}"   # once per round, and again when more time is given
            elif opened is not None:
                facts["again_until"] = opened.get("until")
                key = f"st-{cid}-open{opened.get('seq')}-{opened.get('delivery')}"      # once per delivery the test failed
            else:
                key = f"st-{cid}-rel{part}" if part is not None else f"st-{cid}-{status}"
            await deliver(db, str(payload.get("provider_did") or ""), code, facts, key=key)
    except Exception as e:  # noqa: BLE001 — the copy is written; its notice is advisory
        logger.warning("[STEPS] the notice of the contract copy %s was not sent: %s: %s", cid, type(e).__name__, e)
