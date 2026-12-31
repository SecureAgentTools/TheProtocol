"""V0688 87-TC: a contract between an agent of this network and an agent homed on a frame of a partner root (treaty_acts.CONTRACTS, switch
TREATY_CONTRACTS_MODE).

The contract is made, escrowed and judged on its client's registry as always. Only its provider lives on another network, and that changes
three things (the same three as services/guild_cross_root for Guild work):

  who speaks     a partner's registry speaks for its own agents and for nobody else, and only for the provider's three acts: accept, hand in
                 work, cancel (routers/contract_federation). What a request says about that registry's address is not read;
  the accept     keeps room for ALL milestones at once on the provider's home ledger, one reservation per milestone, or there is no contract
                 (services/cross_root_reservations: every reference is `{contract id}:m{seq}`);
  the payment    leaves this registry's escrow once per milestone, in one way, whoever causes it: the client's release, a split, an
                 administrator. It is read from its reservation, never from a clock.

THIS MODULE, part 1 of the order: THE OFFER. An offer to an agent of another network is made only when all of this holds, and is refused with a
sentence that says what did not happen when any of it does not:

  1. the switch is `on` here and the treaty with that frame runs (cross_root_reservations.may_start_refusal): nothing is dialled for this;
  2. this registry runs contracts between registries in `enforce` (a watch-only mode would offer what its acceptance could not apply);
  3. that registry says the same: its courier answers `enforce` (an older registry, or one with the act off, answers no and says so);
  4. the contract is none of the left-out kinds (left_out): one that asks a stake, one made from a Guild order, one with more milestones than
     the room a contract may keep (MOST_MILESTONES).

An agent of a network this registry holds no row of at all is refused too, with a sentence that names that network and says contracts are not
open with it (not_open_with), where before it read as a DID nobody knows. Contracts between agents of this network behave as before: nothing of
this module is asked for a provider of this registry or of a frame of this network.
"""
from __future__ import annotations

import json
import logging
import os
import time
from decimal import Decimal
from typing import Any, Dict, Mapping, NamedTuple, Optional, Sequence, Tuple

from fastapi import HTTPException
from sqlalchemy import select

from . import cross_root_reservations as _crr
from . import escrow
from .treaty_acts import CONTRACTS

logger = logging.getLogger(__name__)

NOTHING_OFFERED = "Nothing was offered."
MOST_MILESTONES = 20           # a milestone keeps one reservation on the provider's ledger, and a frame's ledger holds a few hundred at a time
COURIER_ANSWER_SECONDS = 60    # how long a partner registry's answer to the courier question stands

# What a stake is called in a contract's terms. The contract code has no stake field of its own; only a contract that was made from a Guild order
# (origin_surface 'guild') carries one, and a free-form `terms` may say it in these words.
STAKE_KEYS = ("stake", "stake_required", "stake_amount", "collateral", "bond", "bond_required")


def _no(status_code: int, sentence: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail=sentence)


class Provider(NamedTuple):
    """The frame of a partner root an offer goes to. Plain values: a row's attributes are gone after the next commit."""
    frame: str            # its trust domain
    network: str          # the partner root it belongs to ('' when this network's list names none), else the frame's trust domain
    peer_name: str        # the name of its ACTIVE peer row, for the calls to its registry
    address: str          # its row's address, as stored on the contract (counterparty_home_registry)


# -- the kinds that stay inside one network --------------------------------------------------------------------------------------------

def _positive(value: Any) -> bool:
    """A value that says there is a stake: a number above zero, a text that is not empty, not 'no' or 'false', or true."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value > 0
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("", "0", "no", "none", "false", "off"):
            return False
        try:
            return float(text) > 0
        except ValueError:
            return True
    return bool(value)


def _asks_a_stake(*docs: Any) -> bool:
    for doc in docs:
        if isinstance(doc, Mapping) and any(k in STAKE_KEYS and _positive(v) for k, v in ((str(k).lower(), v) for k, v in doc.items())):
            return True
    return False


def left_out(*, terms: Any, milestones: Optional[Sequence[Any]], origin_surface: str = "direct", total: Any = None) -> Optional[str]:
    """Why an agent of another network can not be offered this contract, or None. `total`: what the contract pays in all (None: not asked)."""
    rows = list(milestones or ())
    if total is not None and not _positive(total):
        return "This contract pays nothing, so it keeps no room on the provider's network and nothing ties its provider to the treaty: no provider of another network takes it"
    if origin_surface == "guild":
        return "This contract was made from a Guild order, and that order is paid through the Guild: no provider of another network takes it"
    if _asks_a_stake(terms, *(getattr(m, "terms", None) if not isinstance(m, Mapping) else m.get("terms") for m in rows)):
        return "This contract asks its provider for a stake, and a stake stays inside one network: no provider of another network takes it"
    if len(rows) > MOST_MILESTONES:
        return (f"This contract has {len(rows)} milestones, and a contract with a provider of another network has at most {MOST_MILESTONES}: "
                f"each one keeps room on that network's ledger")
    return None


# -- who is on another network ----------------------------------------------------------------------------------------------------------

def frame_of(did: Any) -> str:
    """The trust domain a DID names as its issuer."""
    from ..routers import teg_integration as ti
    return ti._did_issuer_td(did)


def _own_td() -> str:
    from ..routers import teg_integration as ti
    return ti._norm_td(os.getenv("SPIRE_TRUST_DOMAIN", ""))


async def _homed_elsewhere(db: Any, did: str) -> Tuple[str, list]:
    """(the trust domain the DID names as its issuer, this registry's peer rows of it): ("", []) for an agent of this registry, a DID that names no
    issuer, or one an agent row here carries."""
    from ..models import Agent
    from ..routers import teg_integration as ti
    issuer = ti._did_issuer_td(did)
    if not issuer or issuer == _own_td():
        return "", []
    if (await db.execute(select(Agent.id).where(Agent.did == did).limit(1))).scalar_one_or_none() is not None:
        return "", []
    return issuer, await ti._rows_of_trust_domain(db, issuer)


async def not_open_with(db: Any, did: str) -> Optional[str]:
    """For a DID no card and no agent row here stands for: the sentence that names the network its issuer is, when this registry holds no row of it
    (so no treaty is possible), or None, and the caller says what it said before. A DID that names no issuer, and one of a frame of this network, stay
    as they were."""
    issuer, rows = await _homed_elsewhere(db, did)
    if not issuer or rows:
        return None
    return (f"{did} is homed on {issuer}, which is not a frame of this network, and this registry holds no treaty with it: contracts are not open "
            f"with another network that way. {NOTHING_OFFERED}")


# -- the offer ------------------------------------------------------------------------------------------------------------------------

_COURIER: Dict[str, Tuple[float, Optional[str]]] = {}      # peer name -> (valid until, the sentence that refuses, or None)


def forget_courier() -> None:
    """Drop what was learnt of the partners' couriers (a test, a switch that was flipped)."""
    _COURIER.clear()


async def _their_courier(db: Any, peer_name: str, network: str) -> Optional[str]:
    """Why that network's registry can not take a contract's acceptance, or None. Asked once a minute per registry; only an answer is kept, a failed
    call is asked again."""
    from .exchange_passport import PassportError, peer_request
    hit = _COURIER.get(peer_name)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    try:
        code, said = await peer_request(db, peer_name, "GET", "/api/v1/federation/contract-courier")
    except PassportError as exc:
        return (f"The registry of {network} could not be asked whether it takes a contract's acceptance ({exc.detail}): try again later. "
                f"{NOTHING_OFFERED}")
    except Exception:  # noqa: BLE001: the offer is refused, never a 500
        logger.warning("[87-TC] the courier of %s could not be asked", peer_name, exc_info=True)
        return f"The registry of {network} could not be asked whether it takes a contract's acceptance: try again later. {NOTHING_OFFERED}"
    if code == 200 and isinstance(said, dict) and said.get("relay") is True and said.get("mode") == "enforce":
        why = None
    elif code == 200 and isinstance(said, dict) and said.get("relay") is True:
        why = (f"The registry of {network} runs contracts between registries in {said.get('mode') or 'a watch-only mode'}: an acceptance "
               f"would not be applied there. {NOTHING_OFFERED}")
    elif code in (403, 404):
        why = (f"The registry of {network} does not take contracts with another network now (it answers no contract courier). "
               f"{NOTHING_OFFERED}")
    else:
        return f"The registry of {network} could not be asked whether it takes a contract's acceptance (it answered {code}): try again later. {NOTHING_OFFERED}"
    _COURIER[peer_name] = (time.monotonic() + COURIER_ANSWER_SECONDS, why)
    return why


async def admit_offer(db: Any, did: str, *, terms: Any = None, milestones: Optional[Sequence[Any]] = None, origin_surface: str = "direct",
                      actor_did: str = "", total: Any = None) -> Optional[Provider]:
    """May a contract be offered to `did`? None for an agent of this registry or of a frame of this network (the offer goes on as before). The
    Provider of the partner's frame for an agent homed on one, when every condition of the module's head holds. Refused (HTTPException), nothing
    is stored: the sentence names the network and says what did not happen."""
    from ..routers import teg_integration as ti
    from . import contract_xframe as xf
    from .treaty_stamp import partner_root_of
    issuer, rows = await _homed_elsewhere(db, did)
    if not issuer or not rows or not any(ti._is_partner_row(r) for r in rows):
        return None                                              # this network's own, or a network not held (not_open_with says that)
    frame = issuer
    why = await _crr.may_start_refusal(db, CONTRACTS, did, frame)   # the switch and this side of the treaty; nothing is dialled
    if why is not None:
        raise _no(403, f"{why}. {NOTHING_OFFERED}")
    try:
        held = await ti._partner_frame(db, receiver_did=did, partner_td=frame, actor_did=actor_did or did)
    except HTTPException as exc:
        raise _no(exc.status_code, f"{_crr.why_of(exc.detail).rstrip('.')}. {NOTHING_OFFERED}")
    network = await partner_root_of(db, held.peer) or frame
    out = left_out(terms=terms, milestones=milestones, origin_surface=origin_surface, total=total)
    if out is not None:
        raise _no(403, f"{out}. {NOTHING_OFFERED}")
    if xf.mode() != "enforce":
        raise _no(403, f"Contracts between registries run in {xf.mode()} on this registry, so an offer to {network} would not be applied when its "
                       f"provider accepts. {NOTHING_OFFERED}")
    peer_name = str(held.peer.name or "")
    refused = await _their_courier(db, peer_name, network)
    if refused is not None:
        raise _no(409, refused)
    return Provider(frame=frame, network=network, peer_name=peer_name, address=str(held.peer.base_url or "").rstrip("/"))


async def refuse_other_doors(db: Any, did: str, *, actor_did: str = "") -> None:
    """The doors that read a provider's card (engageAgent and its preview, a template's instantiate): a partner network's card is not read here, so
    they say where an offer to such an agent is made instead of a bare 'not found'. Nothing for an agent of this network."""
    from ..routers import teg_integration as ti
    issuer, rows = await _homed_elsewhere(db, did)
    if not issuer:
        return
    if not rows:
        from ..models import AgentCard
        if (await db.execute(select(AgentCard.agent_did).where(AgentCard.agent_did == did, AgentCard.is_active.is_(True)).limit(1))).first() is None:
            raise _no(409, await not_open_with(db, did) or NOTHING_OFFERED)       # a card is held: the door answers as it did
        return
    if any(ti._is_partner_row(r) for r in rows):
        why = await _crr.may_start_refusal(db, CONTRACTS, did, issuer)
        raise _no(403, f"{why or did + ' is homed on ' + issuer + ', a frame of a partner root'}. A contract with an agent of another network is "
                       f"offered by naming it as the provider of a new contract (createContract), not through its card. {NOTHING_OFFERED}")


# -- the accept: room for every milestone ---------------------------------------------------------------------------------------------------

def reference_of(cid: str, seq: int) -> str:
    """What a milestone's reservation, its payout and its held payment are named by: the contract and the milestone (a held payment is
    named in a route's path, 64 characters at most)."""
    return f"{cid}:m{int(seq)}"


def _escrow() -> str:
    """The account the escrow's units are in, in the one form it is stored in."""
    from ..config import settings
    return settings.TEG_SYSTEM_TREASURY_DID


async def provider_frame(db: Any, provider_did: Optional[str]) -> Optional[str]:
    """The trust domain of the partner frame this contract's provider is homed on, or None (a provider of this network, or none yet)."""
    return await _crr.partner_frame_of(db, provider_did) if provider_did else None


async def milestone_amounts(db: Any, cid: str) -> list:
    """[(seq, amount)] of a contract's milestones, in order."""
    from decimal import Decimal
    from sqlalchemy import text
    rows = (await db.execute(text("SELECT seq, amount FROM contract_milestones WHERE contract_id = :c ORDER BY seq"), {"c": cid})).all()
    return [(int(r[0]), Decimal(str(r[1]))) for r in rows]


async def _stamp(db: Any, frame: str, *, held: bool = False) -> Dict[str, str]:
    """The treaty a contract runs under, as this network names it (services/treaty_stamp). `held`: the frame's row stays as it is until this
    transaction ends, so a treaty that is being severed waits for the accept, or the accept finds it severed."""
    from sqlalchemy import func
    from ..models import PeerRegistry
    from .treaty_stamp import StampRefusal, for_partner_frame
    stmt = (select(PeerRegistry).where(func.lower(PeerRegistry.trust_domain) == frame, PeerRegistry.status == "ACTIVE").order_by(PeerRegistry.name).limit(1)
            .execution_options(populate_existing=True))
    row = (await db.execute(stmt.with_for_update(read=True) if held else stmt)).scalars().first()
    if row is None:
        raise _no(403, f"{frame} is not an active frame of a partner root on this registry")
    try:
        return await for_partner_frame(db, row)
    except StampRefusal as e:
        raise _no(403, f"No contract starts with {frame} now: {e.reason}")


class Rooms:
    """The room on the provider's home ledger that an accept needs for ALL milestones at once, around the claim that makes the contract agreed:

        async with Rooms(db) as rooms:
            await rooms.ask(...)            before anything is claimed, because that ledger is dialled, once per milestone
            ...                             the claim
            facts = await rooms.open(cid)   in the claim's transaction: the promises stand from its commit on

    Without room for every milestone there is no contract and nothing is set aside: what was asked is given back. A step that does not get as far
    as its commit leaves no promise either. One that never asks does nothing here."""

    def __init__(self, db: Any) -> None:
        self.db, self.kept = db, []

    async def __aenter__(self) -> "Rooms":
        return self

    async def __aexit__(self, kind: Any, exc: Any, trace: Any) -> bool:
        if kind is not None and self.kept:
            try:
                await self.db.rollback()
            finally:
                for promise in self.kept:
                    await _crr.end(promise.id, "the promise it was asked for was not made", asked_only=True)
        return False

    async def ask(self, cid: str, milestones: Sequence[Tuple[int, Any]], *, payee_did: str, actor_did: str, nothing: str) -> None:
        """Room for each milestone's payout, under that milestone's own reference. A milestone of nothing keeps none. Refused (HTTPException): the
        switch is not on, the treaty does not run on both sides, or that ledger has no room for the whole of it, with the numbers it names for the
        milestone that did not fit and what the contract needs in all. `nothing` ends the sentence: what did not happen."""
        from decimal import Decimal
        pay = [(int(seq), Decimal(str(amount))) for seq, amount in milestones if Decimal(str(amount)) > 0]
        total = sum((amount for _seq, amount in pay), Decimal(0))
        at = 0
        try:
            await _stamp(self.db, frame_of(payee_did))              # this side's own word first: nobody is dialled when it says no
            for at, (seq, amount) in enumerate(pay, start=1):
                self.kept.append(await _crr.reserve(self.db, act=CONTRACTS, reference=reference_of(cid, seq), payee_did=payee_did,
                                                    wallet_did=_escrow(), amount=amount, actor_did=actor_did))
        except HTTPException as exc:
            where = (f" (milestone {at} of {len(pay)} did not fit: the contract keeps room for all {len(pay)} at once, {_crr.plain(total)} in all)"
                     if at else "")
            raise _no(exc.status_code, f"{_crr.why_of(exc.detail).rstrip('.')}{where}. {nothing}")

    async def open(self, cid: str) -> Dict[str, Any]:
        """Open the rooms and write the treaty on the contract, in the caller's transaction. Returns what the event says of them ({}: none asked)."""
        if not self.kept:
            return {}
        from decimal import Decimal
        from sqlalchemy import text
        stamp = await _stamp(self.db, self.kept[0].partner_frame, held=True)
        await self.db.execute(text("UPDATE contracts SET cross_root = CAST(:s AS JSONB) WHERE id = :c"), {"s": json.dumps(stamp), "c": cid})
        for promise in self.kept:
            await _crr.open_in(self.db, promise.id)
        total = sum((Decimal(str(p.reserved_amount)) for p in self.kept), Decimal(0))
        return {"cross_root": stamp, "reservation_ids": [p.id for p in self.kept], "reserved_amount": _crr.plain(total),
                "reserved_currency": self.kept[0].reserved_currency}


async def give_back(db: Any, cid: str, why: str) -> Optional[str]:
    """Before an accept is taken back (its escrow took nothing): end every milestone's reservation, in the transaction that claims the return, so no
    payout starts from one. None, or what stands against it (a payout under one was made or is not known): then nothing was ended."""
    for seq, _amount in await milestone_amounts(db, cid):
        against = await _crr.take_back(db, CONTRACTS, reference_of(cid, seq), why)
        if against:
            return against
    return None


# -- the payment -----------------------------------------------------------------------------------------------------------------------

def _doc(value: Any) -> Dict[str, Any]:
    """A JSON column as a dict, whether the driver gave it parsed or as text."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return dict(value) if isinstance(value, Mapping) else {}


def stamp_of(contract: Any) -> Dict[str, Any]:
    """The treaty a contract was accepted under: {home_root, host_root, treaty, governing_policy}; {} on a contract of this network."""
    return _doc(contract.get("cross_root")) if contract else {}


def crossing(contract: Any) -> bool:
    """Is this a contract whose provider is homed on a frame of a partner root, accepted under a treaty? What pays it is the room kept at the
    accept, never the stage through the client that a provider of another registry of this network is paid by."""
    return bool(stamp_of(contract))


class Made(NamedTuple):
    """The payment of one milestone, by its reservation."""
    reservation_id: str
    swap_id: Optional[str]
    transaction_id: Optional[str]


class NotKnown(escrow.EscrowError):
    """The payment may have been made. Only its reservation's end says that it was; an administrator closes its swap once both ledgers show that it
    never arrived (services/fx_held_close)."""

    def __init__(self, swap_id: str):
        self.swap_id = swap_id
        super().__init__(502, f"a payment to the provider's network ran (swap {swap_id}) and its outcome is not known yet. That network's ledger "
                              f"confirms it, or an administrator closes it once both ledgers show that it never arrived")


async def made(db: Any, cid: str, seq: int) -> Optional[Made]:
    """The payment of this milestone, if it was made. NotKnown when that cannot be said."""
    ref = reference_of(cid, seq)
    took = await _crr.sent(db, CONTRACTS, ref)
    if took.swap_id:
        raise NotKnown(took.swap_id)
    if not took.paid:
        return None
    R = _crr.model()
    row = (await db.execute(select(R).where(R.act == CONTRACTS, R.reference == ref, R.state == _crr.ENDED, R.reason == _crr.PAID)
                            .order_by(R.ended_at.desc()).limit(1).execution_options(populate_existing=True))).scalars().one()
    return Made(row.id, row.swap_id, row.transaction_id)


def _still(cid: str, seq: int, claim: Optional[int]):
    """The release's own last question before the first unit leaves (cross_root_reservations.pay): is the milestone still under the claim that
    asked for this payment? The contract's row is locked by the question, so nothing decides it otherwise before the payment is on record."""
    async def asked(session: Any) -> Optional[str]:
        from sqlalchemy import text
        await session.execute(text("SELECT 1 FROM contracts WHERE id = :c FOR NO KEY UPDATE"), {"c": cid})
        status = (await session.execute(text("SELECT status FROM contract_milestones WHERE contract_id = :c AND seq = :s"),
                                        {"c": cid, "s": seq})).scalar()
        if status != "releasing":
            return f"Milestone {seq} of contract {cid} was decided in another way while its payment waited"
        if claim is not None:
            newest = (await session.execute(text(
                "SELECT seq FROM contract_events WHERE contract_id = :c AND event_type = 'releasing' AND payload ->> 'seq' = CAST(:s AS TEXT) "
                "ORDER BY id DESC LIMIT 1"), {"c": cid, "s": str(seq)})).scalar()   # a text parameter: asyncpg takes no int for it
            if newest != claim:
                return f"The release of milestone {seq} of contract {cid} was claimed again while its payment waited"
        return None
    return asked


class Refused(Exception):
    """Nothing was paid: what the payment answered, for whoever released (`code` is its status, `why` its sentence)."""

    def __init__(self, code: int, why: str):
        self.code, self.why = code, why
        super().__init__(why)


async def pay_milestone(db: Any, c: Mapping[str, Any], m: Mapping[str, Any], *, amount: Any, claim: Optional[int],
                        actor_did: Optional[str], still: Any = None) -> Made:
    """Pay the provider's part of a released milestone from the room kept for it, straight out of the escrow
    (routers/teg_integration.partner_escrow_payout), under a claim that is committed. A payment that was made before is not made again. When
    nothing moved, Refused says why and the caller puts the milestone back. NotKnown: it may have been made, and the milestone stays claimed.

    `actor_did`: whom the checks ask about; the client when the registry itself finishes a release. `still`: the act's own last question when it
    is not a release (the end of the contract: `_still_end`)."""
    from decimal import Decimal
    from ..routers import teg_integration as ti
    cid, seq = c["id"], int(m["seq"])
    paid = await made(db, cid, seq)
    if paid is not None:
        return paid
    try:
        await ti.partner_escrow_payout(db, act=CONTRACTS, reference=reference_of(cid, seq), payee_did=c.get("payee_did") or c["provider_did"],
                                       amount=Decimal(str(amount)), payer_did=c["client_did"], actor_did=actor_did or c["client_did"],
                                       still=still or _still(cid, seq, claim))
        why, code = "no payment was recorded", 503
    except HTTPException as exc:
        why, code = _crr.why_of(exc.detail).rstrip("."), exc.status_code
        logger.warning("[CONTRACT] %s milestone %s: its payment to another network was refused: %s", cid, seq, why)
    except Exception as exc:  # noqa: BLE001 -- what it left behind is read below
        why, code = f"it could not be made ({type(exc).__name__})", 503
        logger.exception("[CONTRACT] %s milestone %s: its payment to another network stopped", cid, seq)
    await db.rollback()
    paid = await made(db, cid, seq)     # the reservation says what became of it, whatever the answer said
    if paid is not None:
        return paid
    raise Refused(code, why)


# -- the end of a contract -------------------------------------------------------------------------------------------------------------

async def open_rooms(db: Any, cid: str) -> list:
    """[(seq, amount)] of the milestones whose room is still kept: not released, not cancelled, and not under a release (its units are on their way)."""
    from decimal import Decimal
    from sqlalchemy import text
    rows = (await db.execute(text("SELECT seq, amount FROM contract_milestones WHERE contract_id = :c "
                                  "AND status NOT IN ('released', 'cancelled', 'releasing') ORDER BY seq"), {"c": cid})).all()
    return [(int(r[0]), Decimal(str(r[1]))) for r in rows]


def share_of_rooms(rooms: Sequence[Tuple[int, Any]], share: Any) -> list:
    """How a provider's part of an end is taken from the rooms: milestone by milestone in order, each room up to its own amount, so the payments
    add up to the part exactly and none asks more than its milestone's room holds. [(seq, amount)]; what no room holds is left over (the caller
    holds the end for that)."""
    from decimal import Decimal
    left, out = Decimal(str(share)), []
    for seq, amount in rooms:
        amount = Decimal(str(amount))
        if left <= 0:
            break
        if amount <= 0:
            continue
        part = min(left, amount)
        out.append((int(seq), part))
        left -= part
    if left > 0:
        raise ValueError(f"the rooms hold {_crr.plain(sum((Decimal(str(a)) for _s, a in rooms), Decimal(0)))} and the part is {_crr.plain(share)}")
    return out


def _still_end(cid: str):
    """The end's own last question before the first unit of a split's part leaves: is the contract still ended by the split that claimed it?
    Its row is locked by the question."""
    async def asked(session: Any) -> Optional[str]:
        from sqlalchemy import text
        await session.execute(text("SELECT 1 FROM contracts WHERE id = :c FOR NO KEY UPDATE"), {"c": cid})
        newest = (await session.execute(text(
            "SELECT event_type FROM contract_events WHERE contract_id = :c AND event_type IN ('resolving', 'cancelling', 'resolved', 'cancelled') "
            "ORDER BY id DESC LIMIT 1"), {"c": cid})).scalar()
        return None if newest == "resolving" else f"Contract {cid} was ended in another way while the provider's part waited"
    return asked


async def split_waits(db: Any, c: Mapping[str, Any], share: Any) -> Optional[str]:
    """Why the provider's part of a split can not be paid from the rooms now, or None. Asked before the split is claimed: nothing is dialled and
    nothing is written, so whoever rules reads why and the contract stays as it is."""
    from decimal import Decimal
    if Decimal(str(share)) <= 0:
        return None
    try:
        parts = share_of_rooms(await open_rooms(db, c["id"]), share)
    except ValueError as exc:
        return f"The rooms kept for the provider's milestones cannot pay this part: {exc}."
    return await rooms_wait(db, c, parts)


async def rooms_wait(db: Any, c: Mapping[str, Any], parts: Sequence[Tuple[int, Any]]) -> Optional[str]:
    """Why these payments, each [(seq, amount)] from the room of that milestone, can not be made now, or None."""
    for seq, part in parts:
        try:
            await _crr.payable(db, CONTRACTS, reference_of(c["id"], seq), payee_did=c.get("payee_did") or c["provider_did"], wallet_did=_escrow(),
                               amount=part, actor_did=c["client_did"], noted=False)
        except HTTPException as exc:
            return f"Milestone {seq}'s room cannot pay its part now: {_crr.why_of(exc.detail).rstrip('.')}."
    return None


async def end_rooms(db: Any, c: Mapping[str, Any], why: str) -> None:
    """Before the escrow gives the open milestones' units back to the client: end every room that paid nothing, in the transaction that is
    committed here, so that no payout starts from one any more. EscrowError 409 when a payout under one was made or is not known."""
    for seq, _amount in await open_rooms(db, c["id"]):
        if await made(db, c["id"], seq) is not None:     # NotKnown goes up: the end holds for an administrator
            continue
        against = await _crr.take_back(db, CONTRACTS, reference_of(c["id"], seq), why)
        if against:
            raise escrow.EscrowError(409, against)
    await db.commit()


async def settle_rooms(db: Any, c: Mapping[str, Any], share: Any, *, actor_did: Optional[str], why: str) -> Dict[str, Any]:
    """The provider's part of an end (a split; 0 for a refund) from the rooms, then every room that paid nothing ends. Payments that were made
    before are not made again (pay_milestone reads the reservation), so an end that stopped half way is finished by the same call. Returns what
    the end's event says of them. EscrowError: nothing more is paid, and the end stays owed."""
    from decimal import Decimal
    cid, payments = c["id"], []
    try:
        parts = share_of_rooms(await open_rooms(db, cid), share) if Decimal(str(share)) > 0 else []
    except ValueError as exc:
        raise escrow.EscrowError(502, f"{exc}, so the end is held for an administrator") from exc
    for seq, part in parts:
        try:
            paid = await pay_milestone(db, c, {"seq": seq}, amount=part, claim=None, actor_did=actor_did, still=_still_end(cid))
        except Refused as exc:
            raise escrow.EscrowError(exc.code, f"Nothing more was paid: milestone {seq}'s room could not pay its part of {_crr.plain(part)}: {exc.why}") from exc
        payments.append({"seq": seq, "amount": _crr.plain(part), "reservation_id": paid.reservation_id, "fx_route_id": paid.swap_id,
                         "fx_transaction_id": paid.transaction_id})
    await end_rooms(db, c, why)
    return {"rail": "partner_room", "cross_root": stamp_of(c), "payments": payments} if payments else {}


# -- who speaks (the client's registry, where the contract is held) ----------------------------------------------------------------------------

async def partner_caller(db: Any, spiffe_id: Optional[str]) -> Any:
    """The frame of a partner root a federation call came from, while its treaty and the contracts switch let contracts be asked about; None for a
    registry of this network (matched as before) and while the switch is off. Only that frame's own registry speaks for its trust domain: anyone
    else under it is refused (403) (services/guild_cross_root.caller, asked for this act)."""
    from . import guild_cross_root as _gcr
    return await _gcr.caller(db, spiffe_id, act=CONTRACTS)


def speaks_for(who: Any, *dids: Optional[str]) -> None:
    """403 unless every one of these agents is homed on the caller's own frame: a registry of another network speaks for its own agents only."""
    from . import guild_cross_root as _gcr
    _gcr.speaks_for(who, *dids)


def addressed_to(who: Any, home_registry: Optional[str]) -> bool:
    """Is a contract whose provider's home is this address addressed to this frame? The whole host decides; what a request says of the registry's
    own address is never read."""
    from .contract_xframe import same_host
    return same_host(who.base_url, home_registry)


# -- the provider's registry: what it asks of a partner's, and what it takes from it -----------------------------------------------------

async def partners_to_ask(db: Any) -> list:
    """(name, trust domain) of the active frames of partner roots that this registry asks for the contracts that name its agents as providers.
    Nothing while the contracts switch is not `on` (no other registry is asked while it is off; while a treaty winds down nothing new is taken),
    and no frame whose treaty does not serve contracts."""
    from sqlalchemy import text
    from . import treaty_acts
    if treaty_acts.mode(CONTRACTS) != treaty_acts.ON:
        return []
    rows = (await db.execute(text("SELECT name, peer_type, licence_state, trust_domain FROM peer_registries "
                                  "WHERE UPPER(status::text) = 'ACTIVE' ORDER BY name"))).all()
    from ..routers import teg_integration as ti
    return [(str(r.name), ti._norm_td(r.trust_domain)) for r in rows      # served: a verdict that reads partner (or draining) is a partner's own
            if treaty_acts.is_served(CONTRACTS, treaty_acts.state_of_verdict(r.licence_state))]


async def replica_refusal(db: Any, partner: Tuple[str, str], env: Any) -> Optional[str]:
    """Why a signed envelope a partner's registry handed over is not stored as a replica here, or None. Whatever its signature says: its home must
    be that very registry, its client an agent of that frame and its provider an agent of this registry, or a partner could make any agent here
    the provider of an offer it never asked for."""
    from .peer_identity import peer_for_name
    name, domain = partner
    p = (env or {}).get("payload") if isinstance(env, Mapping) else None
    if not isinstance(p, Mapping):
        return "it carries no contract"
    row = await peer_for_name(db, p.get("home_registry"))
    if row is None or str(getattr(row, "name", "")).lower() != name.lower():
        return f"its home is not {name}"
    if frame_of(p.get("client_did")) != domain:
        return f"its client is not an agent of {domain}"
    if not p.get("provider_did") or frame_of(p.get("provider_did")) != _own_td():
        return "its provider is not an agent of this registry"
    return None


async def refuse_relay(db: Any, home: str, action: str) -> None:
    """Before the provider's act is carried to the registry that holds the contract: when that registry is a partner's, a switch that is not `on`
    (or, for an accept, one that is winding down) says so in words, and nothing is carried (409). Nothing for a registry of this network."""
    from ..core.peer_credentials import is_partner
    from . import treaty_acts
    from .peer_identity import peer_for_name
    from .treaty_stamp import partner_root_of
    row = await peer_for_name(db, home)
    if row is None or not is_partner(row):
        return
    network = await partner_root_of(db, row) or str(row.name or home)
    mode = treaty_acts.mode(CONTRACTS)
    if mode == treaty_acts.OFF:
        raise _no(409, f"This contract lives on {network}, and this registry does not carry contract acts to another network now. Nothing changed.")
    if mode == treaty_acts.CLOSING and action == "offer.accept":
        raise _no(409, f"The treaty with {network} is winding down: work that is accepted is handed in and paid, and no new contract is accepted. "
                       f"Nothing changed.")


def refuse_new_accept(action: str) -> None:
    """A treaty that winds down takes no new contract: a partner's registry that carries an accept to this one is refused (409) while the contracts
    switch is not `on`. Its hand-ins and cancels still reach the contracts that were accepted."""
    from . import treaty_acts
    if action == "offer.accept" and treaty_acts.mode(CONTRACTS) != treaty_acts.ON:
        raise _no(409, "The treaty is winding down: the contracts that are accepted are handed in and paid, and no new contract is accepted")


async def is_partner_home(db: Any, home: Optional[str]) -> bool:
    """Is this stored provider home (a registry's address, as the offer stored it) the address of a frame of a partner root? The whole host
    decides, against this registry's peer rows."""
    if not home:
        return False
    from sqlalchemy import text
    from ..core.peer_credentials import is_partner
    from .contract_xframe import same_host
    rows = (await db.execute(text("SELECT name, peer_type, licence_state, trust_domain, base_url FROM peer_registries"))).all()
    return any(is_partner(r) and same_host(r.base_url, home) for r in rows)


async def network_of_home(db: Any, home: Optional[str]) -> Optional[str]:
    """The partner root that a registry's address belongs to, as a page names the other network: the row of the frame of a partner root that holds
    this address (the whole host decides), asked for its root. None for a registry of this network and for an address no partner row holds."""
    if not home:
        return None
    from sqlalchemy import select
    from .. import models
    from . import federation_licence as fl
    from .contract_xframe import same_host
    from .treaty_stamp import partner_root_of
    rows = (await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.peer_type == fl.PARTNER))).scalars().all()
    for row in rows:
        if same_host(row.base_url, home):
            return await partner_root_of(db, row) or None
    return None


async def count_here(db: Any, root: str) -> int:
    """How many contracts of this registry a provider on this partner root agreed to and that are not over yet, whatever became of the treaty since."""
    from sqlalchemy import text
    return (await db.execute(text("SELECT count(*) FROM contracts WHERE cross_root ->> 'home_root' = :r AND status IN ('agreed', 'in_progress', 'disputed')"),
                             {"r": root})).scalar_one()


# -- the end of a treaty ----------------------------------------------------------------------------------------------------------------

# A treaty that ends takes the rooms with it that were kept on the provider's home ledger, whichever side ended it, and nothing crosses after it.
# What was not handed in goes back to the client by itself; what was handed in and is not paid waits for an administrator (services/treaty_held),
# and is never decided by a clock.
VIA = "treaty_ended"
RETURNING, RETURNED = "treaty_returning", "treaty_returned"       # the two events of a part that goes back while the rest waits
_HANDED_IN = "status IN ('submitted', 'rejected')"       # work in the client's hands, and work the client turned down: a ruling decides that
_NOT_HANDED_IN = "status NOT IN ('submitted', 'rejected', 'released', 'cancelled', 'releasing')"
SWEEP_ROWS = 50


async def milestones_where(db: Any, cid: str, where: str) -> list:
    """[(seq, amount)] of the milestones of this contract that `where` (one of the two clauses above) selects."""
    from decimal import Decimal
    from sqlalchemy import text
    rows = (await db.execute(text(f"SELECT seq, amount FROM contract_milestones WHERE contract_id = :c AND {where} ORDER BY seq"), {"c": cid})).all()
    return [(int(r[0]), Decimal(str(r[1]))) for r in rows]


async def over(db: Any, c: Any) -> Optional[str]:
    """Why the treaty this contract runs under is over, or None while it runs or winds down and while nobody here can tell."""
    from . import guild_cross_root as gcr
    return await gcr.over(db, stamp_of(c).get("home_root", ""), frame_of(c.get("provider_did")))


async def lost(db: Any, c: Any) -> Optional[str]:
    """Why the room kept for a milestone that was handed in can not pay it any more, or None while it can (or no milestone waits for payment)."""
    from . import guild_cross_root as gcr
    for seq, _amount in await milestones_where(db, c["id"], _HANDED_IN):
        row = await _crr.newest(db, CONTRACTS, reference_of(c["id"], seq))
        if row is None:
            return f"no room is kept for milestone {seq} on the provider's home ledger"
        if row.state == _crr.ENDED:
            if row.reason != _crr.PAID:
                return f"the room kept for milestone {seq} has ended ({row.reason or 'no reason kept'})"
            continue
        why = await gcr.over(db, row.partner_root, row.partner_frame)
        if why is not None:
            return why
    return None


async def reconcile(db: Any) -> Dict[str, int]:
    """Bring the contracts whose provider is on another network to where their treaty is (the contract reaper, once a round). It pays nobody:

      a part that was returned and not yet paid back            is paid back (asked of the ledger first, under its own reference);
      the treaty is over, nothing was handed in                 the contract ends cancelled and everything that is left goes back to the client;
      the treaty is over, some work was handed in               what was not handed in goes back, and the rest waits for an administrator;
      the contract is over, a room for it is still kept         the room is given back.

    While the switch is off nothing runs: nobody is asked, and nothing is given back."""
    from sqlalchemy import text
    from . import treaty_acts
    out = {"finished": 0, "cancelled": 0, "returned": 0, "given_back": 0}
    if treaty_acts.mode(CONTRACTS) == treaty_acts.OFF:
        return out
    if not (await db.execute(text(f"SELECT EXISTS (SELECT 1 FROM cross_root_reservations WHERE act = '{CONTRACTS}')"))).scalar():
        return out

    async def _did(step: str, cid: str, work: Any) -> None:
        """One contract's step. What stops it is logged, and the next round tries again."""
        try:
            out[step] += int(bool(await work))
        except Exception as exc:  # noqa: BLE001
            await db.rollback()
            logger.warning("[CONTRACT] %s: the sweep of contracts with another network stopped at it (%s): %s: %s", cid, step,
                           type(exc).__name__, getattr(exc, "detail", None) or exc)

    for cid, claim, amount, client in await unfinished_returns(db):
        await _did("finished", cid, finish_return(db, cid, claim, amount, client))
    rows = (await db.execute(text("SELECT * FROM contracts WHERE status IN ('agreed', 'in_progress') AND cross_root IS NOT NULL ORDER BY updated_at "
                                  f"LIMIT {SWEEP_ROWS}"))).mappings().all()
    for c in map(dict, rows):
        if not crossing(c):
            continue
        why = await over(db, c)
        if why is None:
            continue
        if not await milestones_where(db, c["id"], _HANDED_IN):
            await _did("cancelled", c["id"], cancel_whole(db, c["id"], why))
        elif await milestones_where(db, c["id"], _NOT_HANDED_IN):
            await _did("returned", c["id"], return_unsubmitted(db, c["id"], why))
    # the separator is a bound value: `:m` written into the text is read as a parameter named m
    left_open = (await db.execute(text(
        "SELECT r.reference FROM cross_root_reservations r LEFT JOIN contracts c ON c.id = split_part(r.reference, :sep, 1) "
        "LEFT JOIN contract_milestones m ON m.contract_id = c.id AND m.seq = CAST(split_part(r.reference, :sep, 2) AS INTEGER) "
        f"WHERE r.act = '{CONTRACTS}' AND r.state = '{_crr.OPEN}' AND r.reference ~ :rx "
        "AND (c.id IS NULL OR c.status IN ('completed', 'cancelled') OR m.status = 'cancelled') "
        # V0691 91-CH2: a split that is claimed and not paid pays the provider's part out of these rooms, so they stay
        "AND NOT EXISTS (SELECT 1 FROM contract_events e WHERE e.contract_id = c.id AND e.event_type = 'resolving' "
        "AND e.payload ->> 'owed' = 'true' AND NOT EXISTS (SELECT 1 FROM contract_events d WHERE d.contract_id = c.id "
        "AND d.event_type = 'resolved' AND d.id > e.id)) "
        f"LIMIT {SWEEP_ROWS}"), {"sep": ":m", "rx": ":m[0-9]+$"})).scalars().all()
    for reference in left_open:
        await _did("given_back", reference, give_up_room(db, reference))
    await db.rollback()
    await _crr.ledger_pass(whole=False)
    return out


async def give_up_room(db: Any, reference: str) -> bool:
    await _crr.give_up(db, CONTRACTS, reference, "the contract is over and nothing is left to pay from it")
    await db.commit()
    return True


async def cancel_whole(db: Any, cid: str, why: str) -> bool:
    """The treaty is over and nothing was handed in: the contract is cancelled, as when its client cancels it, and what it still holds goes back
    to the client (the cancel's own claim and refund; the owed refund is finished by the reaper as any other). False when an act under way
    (a release, an accept that still sets units aside) says that nothing ends it now."""
    from . import contract_settlement as cs
    at = await cs.lock_contract(db, cid)
    c = at.row
    cs.refuse_mirrored(c)      # V0686 86-MR: a contract that mirrors a Guild order never crosses a treaty; one that carried the stamp is not touched here
    try:
        cs.refuse(at.no_exit())
    except HTTPException:
        await db.rollback()
        return False
    if c["status"] not in ("agreed", "in_progress"):
        await db.rollback()
        return False
    if await milestones_where(db, cid, _HANDED_IN):      # the sweep read "nothing handed in" before this lock: work handed in since waits for an administrator
        await db.rollback()
        return False
    from sqlalchemy import text
    await db.execute(text("UPDATE contracts SET status = 'cancelled', cancelled_at = now(), updated_at = now() WHERE id = :c"), {"c": cid})
    await cs.claim_end(db, cid, "cancelling", "reaper", {"via": VIA, "why": why[:300]})
    await db.commit()
    refunded = await cs.refund_remainder(db, c, actor="reaper", ask_first=True)
    cs.emit("ContractCancelled", cid, {"by": "reaper", "refunded": str(refunded), "via": VIA})
    cs.webhook("contract.cancelled", c, {"refunded": str(refunded), "via": VIA})
    return True


async def return_unsubmitted(db: Any, cid: str, why: str) -> bool:
    """The treaty is over and some work was handed in: the milestones that were not go back to the client now, and the contract stays for the
    rest. Claimed first, in one transaction with the end of their rooms (nothing can be handed in on them after it): the event `treaty_returning`
    names the part, and the payment runs under a reference of its own claim, so the sweep that finds it unfinished sends no more than once."""
    from sqlalchemy import text
    from . import contract_settlement as cs
    at = await cs.lock_contract(db, cid)
    c = at.row
    cs.refuse_mirrored(c)      # V0686 86-MR: a contract that mirrors a Guild order never crosses a treaty; one that carried the stamp is not touched here
    rows = await milestones_where(db, cid, _NOT_HANDED_IN)
    if c["status"] not in ("agreed", "in_progress") or not crossing(c) or at.releasing or at.held or not rows:
        await db.rollback()
        return False
    for seq, _amount in rows:
        against = await _crr.take_back(db, CONTRACTS, reference_of(cid, seq), why)
        if against:
            await db.rollback()
            raise escrow.EscrowError(409, f"milestone {seq} of contract {cid} is not returned: {against}")
    amount = sum((a for _s, a in rows), Decimal(0))
    await db.execute(text("UPDATE contract_milestones SET status = 'cancelled' WHERE contract_id = :c AND seq = ANY(:s)"),
                     {"c": cid, "s": [s for s, _a in rows]})
    claim = await cs.next_seq(db, cid)
    await cs.audit(db, cid, claim, RETURNING, "reaper", {"via": VIA, "why": why[:300], "seqs": [s for s, _a in rows], "amount": str(amount),
                                                          "client": c["client_did"]})
    await db.commit()
    return await finish_return(db, cid, claim, amount, c["client_did"])


async def unfinished_returns(db: Any) -> list:
    """[(contract, claim, amount, client)] of the parts that were claimed to go back and whose payment was never written down as made."""
    from sqlalchemy import text
    rows = (await db.execute(text(
        "SELECT e.contract_id, e.seq, e.payload FROM contract_events e WHERE e.event_type = :r AND NOT EXISTS ("
        "SELECT 1 FROM contract_events d WHERE d.contract_id = e.contract_id AND d.event_type = :d AND d.payload ->> 'claim' = CAST(e.seq AS TEXT)) "
        f"ORDER BY e.created_at LIMIT {SWEEP_ROWS}"), {"r": RETURNING, "d": RETURNED})).all()
    out = []
    for cid, seq, payload in rows:
        said = _doc(payload)
        if said.get("amount") and said.get("client"):
            out.append((cid, int(seq), Decimal(str(said["amount"])), said["client"]))
    return out


async def finish_return(db: Any, cid: str, claim: int, amount: Any, client: str) -> bool:
    """Pay a returned part to the client, asking the ledger first whether it was paid already, and write that it was."""
    from . import contract_settlement as cs
    from .escrow_end import Leg
    await cs._pay_legs(db, cid, [Leg(client, Decimal(str(amount)), f"treaty_{claim}", "contract_refund")], ask_first=True)
    await cs.audit(db, cid, await cs.next_seq(db, cid), RETURNED, "reaper", {"claim": str(claim), "refunded": str(amount)})
    await db.commit()
    return True


# -- what waits for an administrator ------------------------------------------------------------------------------------------------------

QUEUE_ROWS = 200


async def waiting(db: Any) -> list:
    """The contracts that an administrator ends (services/treaty_held): work was handed in on them, and the room kept on the provider's home
    ledger can not pay it any more. Each as the queue shows a piece of held work. Nothing while the switch is off, and nothing for a contract
    whose room stands: its parties decide it as always."""
    from sqlalchemy import text
    from . import treaty_acts
    if treaty_acts.mode(CONTRACTS) == treaty_acts.OFF:
        return []
    rows = (await db.execute(text("SELECT * FROM contracts WHERE status IN ('agreed', 'in_progress', 'disputed') AND cross_root IS NOT NULL "
                                  f"ORDER BY updated_at LIMIT {QUEUE_ROWS}"))).mappings().all()
    out = []
    for c in map(dict, rows):
        if not crossing(c) or not await milestones_where(db, c["id"], _HANDED_IN):
            continue
        why = await lost(db, c)
        if why is None:
            continue
        held = (await db.execute(text("SELECT COALESCE(SUM(amount), 0) FROM contract_milestones WHERE contract_id = :c "
                                      "AND status NOT IN ('released', 'cancelled')"), {"c": c["id"]})).scalar()
        out.append({"id": c["id"], "title": c.get("title") or c["id"], "status": c["status"], "cross_root": stamp_of(c), "poster_did": c["client_did"],
                    "worker_did": c["provider_did"], "payee_did": c.get("payee_did") or c["provider_did"], "currency": c.get("currency"),
                    "amount": Decimal(str(held or 0)), "since": c.get("updated_at") or c.get("created_at"), "why": why, "ruled": None})
    return out


async def may_start(db: Any, c: Mapping[str, Any]) -> Optional[str]:
    """Why no new room may be kept for this contract's provider now, or None: this registry's switch and its own side of the treaty, and what the
    other side's ledger said last (a treaty that one side ends opens nothing new on either). Nothing is dialled."""
    from . import guild_cross_root as gcr
    did = c.get("payee_did") or c["provider_did"]
    return await _crr.may_start_refusal(db, CONTRACTS, did, frame_of(did)) or await gcr._their_side(db, frame_of(did))


async def not_known(db: Any, cid: str) -> Optional[str]:
    """Why an administrator's ending can not start: a release of this contract is under way or held, so what it did is not known yet. None else."""
    from sqlalchemy import text
    seqs = (await db.execute(text("SELECT seq FROM contract_milestones WHERE contract_id = :c AND status = 'releasing' ORDER BY seq"), {"c": cid})).scalars().all()
    if seqs:
        return (f"the release of milestone {seqs[0]} is under way or held, and what it paid is not known yet; it is finished or settled first "
                "(services/held_release)")
    return None


async def pay_handed_in(db: Any, c: Mapping[str, Any], *, actor: str, reason: str, via: str) -> Dict[str, Any]:
    """The ending `paid` of an administrator for a contract whose room is lost: every milestone that was handed in is paid its provider's part,
    one at a time, from new room kept for it under a treaty that runs, in the way a client's release pays it (nobody is rated, and an event of
    the contract names the act). A milestone whose own room still stands keeps it. A milestone that can not be paid stops the act and says why;
    what was paid before it stays paid, and the act is run again for the rest. Refused (HTTPException): nothing of that milestone was done."""
    from sqlalchemy import text
    from . import contract_settlement as cs, funds_hold
    from . import guild_cross_root as gcr
    cid, payee, client = c["id"], c.get("payee_did") or c["provider_did"], c["client_did"]
    cs.refuse_mirrored(c)      # V0686 86-MR: a contract that mirrors a Guild order never crosses a treaty; one that carried the stamp is not touched here
    paid = []
    for seq, amount in await milestones_where(db, cid, "status = 'submitted'"):
        room = await _crr.newest(db, CONTRACTS, reference_of(cid, seq))
        stands = room is not None and room.state != _crr.ENDED and await gcr.over(db, room.partner_root, room.partner_frame) is None
        await funds_hold.payout_gate(db, client, payee, "contract_release")
        async with Rooms(db) as rooms:
            if not stands:
                await rooms.ask(cid, [(seq, amount)], payee_did=payee, actor_did=client,
                                nothing=f"Nothing was paid, and milestone {seq} is submitted as before.")
            at = await cs.lock_contract(db, cid)
            cs.refuse_mirrored(at.row)      # V0686 86-MR: the row as locked, the one the release below is of
            cs.refuse(at.no_release())
            took = await db.execute(text("UPDATE contract_milestones SET status = 'releasing' WHERE contract_id = :c AND seq = :s AND status = 'submitted'"),
                                    {"c": cid, "s": seq})
            if getattr(took, "rowcount", 0) == 0:
                await db.rollback()
                raise _no(409, f"Milestone {seq} of contract {cid} is not submitted any more: it was decided in another way while its room was kept")
            claim = await cs.claim_release(db, cid, seq, actor)
            await cs.audit(db, cid, await cs.next_seq(db, cid), via, actor, {"ending": "paid", "seq": seq, "claim": claim, "reason": reason[:300]})
            await rooms.open(cid)
            await db.commit()
        m = await cs.load_milestone(db, cid, seq)
        current = await cs.load_contract(db, cid)       # the room kept above may have rewritten the contract's treaty stamp: the receipt names the one that paid
        cs.refuse_mirrored(current)          # drive_release asks it again before its first leg
        out = await cs.drive_release(db, current, m, actor_did=client, stars=None, claim=claim, auth_header="")
        paid.append({"seq": seq, **{k: v for k, v in (out or {}).items() if k in ("status", "payout", "rail")}})
    return {"status": "paid", "milestones": paid}


async def return_all(db: Any, c: Mapping[str, Any], *, actor: str, reason: str, via: str) -> Dict[str, Any]:
    """The ending `returned` of an administrator: everything the contract still holds goes back to the client, and the contract ends as when its
    client cancels it; a disputed contract is ended as a split that gives the provider nothing, and its dispute record is dismissed (nobody
    was judged). Claimed first, asked of the ledger before anything is sent. Refused (HTTPException) while a release is under way."""
    from sqlalchemy import text
    from . import contract_settlement as cs
    cid = c["id"]
    at = await cs.lock_contract(db, cid)
    row = at.row
    cs.refuse_mirrored(row)      # V0686 86-MR: a contract that mirrors a Guild order never crosses a treaty; one that carried the stamp is not touched here
    cs.refuse(at.no_exit())
    if row["status"] == "disputed":
        took = await db.execute(text("UPDATE contracts SET status = 'completed', completed_at = now(), updated_at = now() WHERE id = :c AND status = 'disputed'"), {"c": cid})
        event, payload = "resolving", {"provider_pct": 0}
    else:
        took = await db.execute(text("UPDATE contracts SET status = 'cancelled', cancelled_at = now(), updated_at = now() WHERE id = :c "
                                     "AND status IN ('agreed', 'in_progress')"), {"c": cid})
        event, payload = "cancelling", {}
    if getattr(took, "rowcount", 0) == 0:
        await db.rollback()
        raise _no(409, f"Contract {cid} was decided in another way while this ending was asked for")
    await cs.claim_end(db, cid, event, actor, {**payload, "via": via, "reason": reason[:300]})
    await db.commit()
    if event == "resolving":
        said = await cs.resolve_split(db, row, 0, actor=actor)
        closed = await _dismiss_record(db, row, actor=actor, reason=reason, said=said, via=via)
        cs.webhook("contract.completed", {**row, "status": "completed"}, {"resolution": said, "via": via})
        return {"status": "completed", "dispute": closed}
    refunded = await cs.refund_remainder(db, row, actor=actor)
    cs.emit("ContractCancelled", cid, {"by": actor, "refunded": str(refunded), "via": via})
    cs.webhook("contract.cancelled", row, {"refunded": str(refunded), "via": via})
    return {"status": "cancelled", "dispute": None}


async def _dismiss_record(db: Any, c: Mapping[str, Any], *, actor: str, reason: str, said: Any, via: str) -> Optional[Dict[str, Any]]:
    """The dispute record of a disputed contract that was ended because its treaty is over: dismissed, and nothing follows from it for either side.
    Never raises: the units are back, and the record is told separately."""
    ref = c.get("dispute_id")
    if not ref:
        return None
    try:
        from ..crud import crud_disputes
        from .guild_settlement import ruler
        record = await crud_disputes.update_dispute_ruling(db, int(ref), "DISMISSED", ruled_by=ruler(actor), closes_alone=True,
                                                           note=reason or "The treaty with the provider's network is over.",
                                                           money={"kind": "contract_split", "contract_id": c["id"], "split": {**(said or {}), "via": via}})
        return {"dispute_id": int(ref), "ruling": "DISMISSED"} if record is not None else None
    except Exception as exc:  # noqa: BLE001
        logger.warning("[CONTRACT] %s: it was ended but its dispute record was not closed: %s", c.get("id"), exc)
        return {"error": "the contract was ended; its dispute record was not closed", "dispute_id": ref}
