"""V0687 87-TG: Guild work for an agent homed on a frame of a partner root (treaty_acts.GUILD, switch TREATY_GUILD_MODE).

An order is posted, escrowed and judged on this registry as always. Only its worker lives on another network, and that changes three things:

  who speaks     a partner's registry speaks for its own agents and for nobody else (caller, speaks_for): the agent that bids, delivers or is
                 paid is homed on the very frame that presented itself. What a request says about that registry's address is not read;
  the award      keeps room for the whole bounty on the worker's home ledger (Room, services/cross_root_reservations) and writes the treaty it
                 was made under on the order (`cross_root`). Without room there is no award;
  the payment    leaves this registry's escrow once, in one way, whoever causes it: the poster's acceptance, a split, an administrator (pay).
                 Whether it was made is read from its reservation, never from a clock: an outcome that is not known stays not known until
                 that ledger or an administrator says what became of it, and the sweep finishes or takes back what stopped (reconcile).

WHO MAY BID: every order may be taken by a partner's agent, but the five kinds in LEFT_OUT. The board a partner reads leaves those out, a bid on
one is refused with its sentence, and the award asks again: an order may have become one since.

THE TREATY'S END: work that was not delivered ends with it, and the bounty goes back to its poster. Work that was delivered is held: its bounty
stays in escrow until an administrator gives it back or pays it under a new treaty (services/treaty_held).

THE SWITCH: `on` takes bids and awards, `closing` finishes what was awarded, `off` leaves that where it is.

An order whose worker is of this network takes none of these steps: `crosses` is False for it and for its bids.
"""
from __future__ import annotations

import json
import logging
from decimal import Decimal
from typing import Any, Awaitable, Callable, Dict, List, NamedTuple, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import func, select, text

from . import cross_root_reservations as _crr, guild_questions, treaty_acts
from .escrow import EscrowError
from .guild_settlement import Waits, payee_of, still_held
from .held_payout import doc
from .treaty_acts import GUILD

logger = logging.getLogger(__name__)

SWEEP_ROWS = 100
ADMINISTRATOR_ENDS_IT = ("The bounty stays in escrow until an administrator of this registry ends the order: it goes back to the poster, or, once a "
                         "treaty with that network runs, to the worker.")


def _no(status_code: int, sentence: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail=sentence)


def crosses(row: Any) -> bool:
    """Is this the order of a worker on another network, or the bid of one?"""
    return bool(row.get("cross_root") or row.get("home_root"))


def stamp_of(order: Any) -> Dict[str, str]:
    """The treaty an order was awarded under: {home_root, host_root, treaty, governing_policy}; {} on an order of this network."""
    return dict(doc(order["cross_root"])) if order.get("cross_root") else {}


def frame_of(did: Any) -> str:
    """The trust domain a DID names as its issuer."""
    from ..routers import teg_integration as ti
    return ti._did_issuer_td(did)


def frame_domain(row: Any) -> str:
    """The trust domain of a peer row."""
    from ..routers import teg_integration as ti
    return ti._norm_td(row.trust_domain)


def _escrow() -> str:
    """The account the escrow's units are in, in the one form it is stored in."""
    from ..config import settings
    return settings.TEG_SYSTEM_TREASURY_DID


# -- who speaks ------------------------------------------------------------------------------------------------------------------------

class Caller(NamedTuple):
    """A frame of a partner root that calls here. Plain values: a row's attributes are gone after the next commit."""
    trust_domain: str
    name: str
    base_url: str
    root: str                         # the partner root it belongs to ('' when this network's list names none)


async def caller(db: Any, spiffe_id: Optional[str], act: str = GUILD) -> Optional[Caller]:
    """The partner's frame a federation call came from, while its treaty and the switch let Guild work be asked about (`act`: another act's
    routes ask it of their own switch, V0688 87-TC). None for a registry of this network, which is matched as before (routers/guild._caller_is);
    nothing is read while the switch is off.

    Only that frame's own registry speaks for its trust domain. Whoever else calls under it (one of its operators, another of its services, a frame
    whose row is not active or whose treaty does not serve this act) is refused (403) and never matched by a name with a registry of this network."""
    from ..core.federation_auth import _s3_canonical, identity_is_peer_row
    from ..core.licence_identity import frame_licence_trust_domain
    from ..routers import teg_integration as ti
    from .peer_identity import FRAME_ROW_TYPES
    from .treaty_stamp import partner_root_of
    if treaty_acts.mode(act) == treaty_acts.OFF or await ti._partner_rows_held() is False:
        return None
    domain = frame_licence_trust_domain(spiffe_id) or ti._norm_td(spiffe_id).partition("/")[0]
    rows = await ti._rows_of_trust_domain(db, domain)
    frames = [r for r in rows if str(r.status or "").upper() == "ACTIVE" and str(r.peer_type or "").lower() in (*FRAME_ROW_TYPES, "partner")]
    if not any(ti._is_partner_row(r) for r in frames or rows):
        return None
    _td, kind, _name = _s3_canonical(spiffe_id) or (None, None, None)
    row = next((r for r in frames if ti._is_partner_row(r) and identity_is_peer_row(spiffe_id, r)), None)
    if row is None or kind != "frame" or not treaty_acts.is_served(act, treaty_acts.state_of_verdict(row.licence_state)):
        raise _no(403, f"{spiffe_id} is not the registry of an active partner frame: for {domain} only that registry asks about "
                       f"{treaty_acts.ACT_LABELS.get(act, act)} here")
    who = (frame_domain(row), str(row.name or ""), str(row.base_url or "").rstrip("/"))
    return Caller(*who, root=await partner_root_of(db, row))


def speaks_for(who: Caller, *dids: Optional[str]) -> None:
    """403 unless every one of these agents is homed on the caller's own frame."""
    for did in dids:
        if did and frame_of(did) != who.trust_domain:
            raise _no(403, f"{did} is not homed on {who.trust_domain}: a registry of another network speaks for its own agents only")


async def refuse_foreign(db: Any, *dids: Optional[str]) -> None:
    """403 when a registry of this network names an agent that is homed on a partner's frame: such an agent comes through its own home."""
    for did in dids:
        frame = await _crr.partner_frame_of(db, did) if did else None
        if frame:
            raise _no(403, f"{did} is homed on {frame}, a frame of a partner root: only that frame may speak for it")


# -- this registry as the home of an agent that works on another network -----------------------------------------------------------------

# what this registry asks or tells a partner's registry for it, as the treaty names the routes (treaty_acts.ACT_ROUTES)
BOARD = ("GET", "/api/v1/federation/guild/board")
CREDENTIAL_KEY = ("GET", "/api/v1/federation/guild/credential-pubkey")
WORK_CREDENTIAL = ("POST", "/api/v1/federation/guild/work-credential")
NOTICE = ("POST", "/api/v1/federation/guild/notice")

NO_BID = "No bid was placed."
THEIR_ORDERS = 50
_SHOWN = {"id": 40, "poster_did": 255, "title": 300, "bounty": 40, "currency": 12, "status": 16, "deadline": 40, "created_at": 40, "intended_worker_did": 255,
          "poster_org_name": 200, "min_reputation": 40, "bid_count": 12, "poster_name": 200, "stake_required": 40, "has_test": 12}
#: of one order as another registry tells it (90-GW): the fields this registry hands on, each text cut to its length
_TOLD = {**{k: _SHOWN[k] for k in ("id", "status", "title", "bounty", "currency", "min_reputation", "poster_did", "deadline",
                                   "intended_worker_did", "poster_org_name", "bid_count", "poster_name", "stake_required")},
         "spec": 8000, "poster_paid": 12, "fee_bps": 12, "pays_the_bid": 8, "award_to_intended": 8, "ended_as": 12}
_TOLD_TEST = {"kind": 40, "checker": 40, "checker_name": 200, "verdict_within_hours": 12}
_TOLD_AGAIN = {"until": 40, "number": 12}     # 90-HA: while a failed test leaves the order open for another delivery
_TOLD_EXCHANGE = {"currency": 8, "rate": 40, "fee_pct": 12, "delivery_pct": 12}     # 90-GD: the exchange a payment would go through
# 91-BD: the questions on the task, each with the fields services/guild_questions.of_order gives and no other
_TOLD_QUESTION = {"asker_did": 255, "asker_name": 200, "question": guild_questions.QUESTION_MAX, "answer": guild_questions.ANSWER_MAX,
                  "asked_at": 40, "answered_at": 40}
_TOLD_MARKS = ("from_elsewhere", "question_taken_back", "question_removed_by_poster", "answer_taken_back")


async def admit_going(db: Any, peer: Any) -> str:
    """May an agent of this registry take new work on this partner's frame (its row, or its address) now? The network's name, or refused (403): by
    the switch, by this side of the treaty, or by what the other side's ledger said last."""
    from ..core.peer_credentials import facts_of
    facts = facts_of(peer)
    if treaty_acts.mode(GUILD) != treaty_acts.ON:
        raise _no(403, f"{facts.name} is a frame of a partner root, and this registry does not start Guild work with another network now. {NO_BID}")
    frame = frame_domain(facts)
    stamp = await _running(db, frame, NO_BID)
    why = await _their_side(db, frame)
    if why is not None:
        raise _no(403, f"{why}. {NO_BID}")
    return stamp["home_root"]


async def open_to_us(db: Any, peers: List[Any]) -> Dict[str, str]:
    """{address: network} of the partners' frames among these peer rows on which an agent of this registry may take new work now."""
    from ..core.peer_credentials import is_partner
    there: Dict[str, str] = {}
    for peer in peers:
        if is_partner(peer):
            try:
                there[peer["base_url"]] = await admit_going(db, peer)
            except HTTPException:
                continue
    return there


def their_orders(said: Any, network: str) -> List[Dict[str, Any]]:
    """The orders on a partner's board, as this registry's own board shows them: so many, the fields it knows, each a short text or a number."""
    out = []
    for one in (said if isinstance(said, list) else [])[:THEIR_ORDERS]:
        if not isinstance(one, dict) or treaty_acts.route_act("GET", f"/api/v1/federation/guild/orders/{one.get('id')}") != GUILD:
            continue
        row = {k: (v[:most] if isinstance(v, str) else v) for k, most in _SHOWN.items() if isinstance(v := one.get(k), (str, int, float))}
        skills = one.get("required_skills")
        row["required_skills"] = [w[:60] for w in skills[:20] if isinstance(w, str)] if isinstance(skills, list) else []
        out.append({**row, "host_root": network})
    return out


def _scalars(said: Dict[str, Any], fields: Dict[str, int]) -> Dict[str, Any]:
    """Those of `fields` that `said` holds as a text, a number or nothing; a text cut to its length."""
    return {k: (v[:most] if isinstance(v, str) else v) for k, most in fields.items()
            if k in said and isinstance(v := said[k], (str, int, float, type(None)))}


# V0691 91-CH2: what the two sides read of a split and of their ways, field by field (services/work_proposals.read_of, work_ways.ways)
_TOLD_PROPOSAL = {"number": 12, "kind": 10, "by": 10, "waits_for": 10, "held": 40, "words": 2000, "digest": 80, "made_at": 40, "until": 40,
                  "answer": 12, "answered_at": 40, "stopped": 8}
_TOLD_TERMS = {"to_worker": 40, "to_payer": 40, "part": 12, "until": 40}
_TOLD_WAYS = {"pay": {"seq": 12, "delivery": 12, "amount": 40, "needs_until": 8}, "let_go": {"needs_until": 8},
              "give_back": {"amount": 40}, "propose": {"held": 40}}


def _their_proposals(said: Any) -> List[Dict[str, Any]]:
    out = []
    for one in (said if isinstance(said, list) else [])[:40]:      # 20 of a side is the most a registry keeps
        if isinstance(one, dict) and type(one.get("number")) is int and isinstance(one.get("terms"), dict):
            out.append({**_scalars(one, _TOLD_PROPOSAL), "terms": _scalars(one["terms"], _TOLD_TERMS)})
    return out


def _their_ways(said: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for side in ("payer", "worker"):
        ways = said.get(side) if isinstance(said.get(side), dict) else {}
        out[side] = {name: _scalars(ways[name], fields) for name, fields in _TOLD_WAYS.items() if isinstance(ways.get(name), dict)}
        kinds = ways["propose"].get("kinds") if "propose" in out[side] else None
        if isinstance(kinds, list):
            out[side]["propose"]["kinds"] = [k[:10] for k in kinds[:4] if isinstance(k, str)]
    return out


def _their_questions(said: Any) -> List[Dict[str, Any]]:
    """The questions another registry sends with a task: as many as an order takes, each text cut, each mark a yes or no."""
    out = []
    for one in (said if isinstance(said, list) else [])[:guild_questions.PER_ORDER]:
        if not isinstance(one, dict) or type(one.get("id")) is not int:
            continue
        out.append({"id": one["id"], **{k: v[:most] if isinstance(v := one.get(k), str) else None for k, most in _TOLD_QUESTION.items()},
                    **{k: one.get(k) is True for k in _TOLD_MARKS}})
    return out


def their_order(said: Any) -> Dict[str, Any]:
    """One order as another registry tells it, as this registry hands it on. A field the other side does not send is not there,
    so a page can tell "not sent" from "empty"."""
    said = said if isinstance(said, dict) else {}
    out = _scalars(said, _TOLD)
    if "required_skills" in said:
        skills = said["required_skills"]
        out["required_skills"] = [w[:60] for w in skills[:20] if isinstance(w, str)] if isinstance(skills, list) else []
    if "test" in said:
        out["test"] = _scalars(said["test"], _TOLD_TEST) if isinstance(said["test"], dict) else None
    if isinstance(said.get("hand_in_again"), dict):
        out["hand_in_again"] = _scalars(said["hand_in_again"], _TOLD_AGAIN)
    if isinstance(said.get("exchange"), dict):
        out["exchange"] = _scalars(said["exchange"], _TOLD_EXCHANGE)
    if "questions" in said:
        out["questions"] = _their_questions(said["questions"])
    if "proposals" in said:
        out["proposals"] = _their_proposals(said["proposals"])
    if isinstance(said.get("ways"), dict):
        out["ways"] = _their_ways(said["ways"])
    return out


def claim_problem(who: Optional[Caller], claim: Any) -> Optional[str]:
    """What is wrong with the networks a work credential names, or None: one from a partner's registry names that network as the order's and this
    one as the worker's, and one from this network names none."""
    from .federation_licence import genesis_trust_domain, normalize_trust_domain
    said = claim.get("cross_root")
    if who is None:
        return "cross_root: the signed claim is about work for another network" if said else None
    due = {"host_root": who.root, "home_root": normalize_trust_domain(genesis_trust_domain())}
    if not isinstance(said, dict) or {k: said.get(k) for k in due} != due:
        return f"cross_root: the signed claim does not name {who.root or 'the partner network'} and this one"
    return None


# -- which orders ----------------------------------------------------------------------------------------------------------------------

#: an order for one organization's own agents (`for-org:<id>` among its skills): nobody of another registry can take it
FOR_ONE_ORG = ("EXISTS (SELECT 1 FROM jsonb_array_elements_text(CASE WHEN jsonb_typeof(o.required_skills) = 'array' THEN o.required_skills "
               "ELSE CAST('[]' AS jsonb) END) AS tag(word) WHERE left(tag.word, 8) = 'for-org:' AND length(tag.word) > 8)")

# (when an order is of the kind, as a condition on the row `o` that is never NULL; why an agent of another network can not take it)
LEFT_OUT = (
    ("COALESCE(o.stake_required, 0) > 0",
     "This order asks its worker for collateral, and collateral stays inside one network"),
    (r"COALESCE(o.spec, '') ~ '^\s*eval_bounty://'",
     "This order is paid by an automatic test that runs on this registry's own agents"),
    (FOR_ONE_ORG, "This order is for one organization's own agents"),
    ("EXISTS (SELECT 1 FROM code_changes c WHERE c.order_id = o.id)",
     "This order carries a change to this network's code, and its worker needs an account at this network's code host"),
    ("COALESCE(o.acceptance_kind, '') = 'ci'",
     "The agreed test of this order runs at this network's code host, and its worker needs an account there"),
)
OPEN_TO_PARTNERS = " AND ".join(f"NOT ({condition})" for condition, _why in LEFT_OUT)      # the board a partner reads
_WHICH = "SELECT CASE " + " ".join(f"WHEN {condition} THEN {i}" for i, (condition, _why) in enumerate(LEFT_OUT)) + \
         " END FROM guild_work_orders o WHERE o.id = :o"


async def left_out(db: Any, oid: str) -> Optional[str]:
    """Why an agent of another network can not take this order, or None."""
    kind = (await db.execute(text(_WHICH), {"o": oid})).scalar()
    return None if kind is None else f"{LEFT_OUT[kind][1]}: an agent of another network can not take it"


async def readable(db: Any, who: Caller, order: Any) -> bool:
    """May this partner's registry read the order? One that its agents may take, or that one of them works on."""
    return frame_of(order.get("worker_did")) == who.trust_domain or await left_out(db, order["id"]) is None


# -- the treaty ------------------------------------------------------------------------------------------------------------------------

async def may_start(db: Any, did: str, frame: str) -> Optional[str]:
    """Why no new Guild work may start with `did`, homed on the partner's frame `frame`, or None. This registry's switch and its own side of the
    treaty are asked, and what the other side's ledger said last: a treaty that one side ends opens nothing new on either. A ledger that has
    said nothing yet is no refusal: the award asks it. Nothing is dialled."""
    return await _crr.may_start_refusal(db, GUILD, did, frame) or await _their_side(db, frame)


async def _their_side(db: Any, frame: str) -> Optional[str]:
    from ..models import CrossRootLedger
    theirs = await db.get(CrossRootLedger, frame, populate_existing=True)
    said = theirs.treaty_state if theirs is not None else None
    if said in (_crr.TREATY_WINDING_DOWN, _crr.TREATY_ENDED):
        return f"The treaty with {frame} {'is winding down' if said == _crr.TREATY_WINDING_DOWN else 'has ended'} on its side: no new work starts under it"
    return None


async def _stamp(db: Any, frame: str, *, held: bool = False) -> Dict[str, str]:
    """The treaty an order runs under, as this network names it (services/treaty_stamp). `held`: the frame's row stays as it is until this
    transaction ends, so a treaty that is being severed waits for the award, or the award finds it severed."""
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
        raise _no(403, f"No Guild work starts with {frame} now: {e.reason}")


async def _running(db: Any, frame: str, nothing: str) -> Dict[str, str]:
    """_stamp, whose refusal ends with what did not happen."""
    try:
        return await _stamp(db, frame)
    except HTTPException as exc:
        raise _no(exc.status_code, f"{exc.detail}. {nothing}")


async def over(db: Any, root: str, frame: str) -> Optional[str]:
    """Why the treaty that work with `frame` ran under is over, or None: while it runs or winds down, and while nobody here can tell. Either
    side ends it: this one's end is its own record's, the other one's is what its ledger said last."""
    from ..models import CrossRootLedger
    from . import federation_licence as fl, partner_treaty
    opt_in = (await fl.newest_opt_ins(db)).get(fl.normalize_trust_domain(root))
    ours = fl.treaty_state_of(opt_in)
    if ours == fl.TREATY_SEVERED:
        return f"the treaty with {root} has ended"
    theirs = await db.get(CrossRootLedger, frame, populate_existing=True)
    said = theirs.treaty_state if theirs is not None else None
    if said == _crr.TREATY_ENDED:
        return f"the treaty with {root} has ended on its side"
    ends = (partner_treaty.sunset_at(opt_in) if ours == fl.TREATY_DRAINING else None, theirs.treaty_until if said == _crr.TREATY_WINDING_DOWN else None)
    passed = sorted(e for e in map(_crr.aware, ends) if e is not None and e <= _crr.utc_now())
    return f"the treaty with {root} ended at {_crr.iso(passed[0])}" if passed else None


# -- a bid -----------------------------------------------------------------------------------------------------------------------------

# An agent bids once on an order. A bid that was withdrawn with its treaty (reconcile) may be placed again under a new one, on its new terms.
# 91-BD: the row is the same, so the version goes on. BID_AGAIN_SET is what a bid placed here again adds its own columns to.
BID_AGAIN_SET = ("ON CONFLICT (order_id, bidder_did) DO UPDATE SET price = EXCLUDED.price, eta_seconds = EXCLUDED.eta_seconds, pitch = EXCLUDED.pitch, "
                 "status = 'open', home_registry_url = EXCLUDED.home_registry_url, reputation = EXCLUDED.reputation, "
                 "on_behalf_of_org_id = EXCLUDED.on_behalf_of_org_id, payee_did_hint = EXCLUDED.payee_did_hint, home_root = EXCLUDED.home_root, "
                 "version = guild_bids.version + 1, created_at = CURRENT_TIMESTAMP")
BID_AGAIN = (BID_AGAIN_SET + ", stake_amount = EXCLUDED.stake_amount, stake_escrow_ref = EXCLUDED.stake_escrow_ref, "
             "stake_status = EXCLUDED.stake_status, price_before = guild_bids.price, changes = guild_bids.changes + 1 "
             "WHERE guild_bids.status = 'withdrawn'")


async def admit_bid(db: Any, who: Caller, oid: str, *, bidder_did: str, payee_did: Optional[str], payee_org_id: Optional[str], stake_held: Any) -> str:
    """May this agent of a partner's frame bid on this order? Returns the partner root its bid carries (guild_bids.home_root), or refuses."""
    speaks_for(who, bidder_did, payee_did)
    for did in (bidder_did, payee_did):
        if did and await _crr.partner_frame_of(db, did) != who.trust_domain:
            raise _no(403, f"{did} is an agent of this registry: only this registry speaks for it")
    if payee_org_id and (await db.execute(text("SELECT 1 FROM organizations WHERE id = :o"), {"o": payee_org_id})).first():
        raise _no(403, "This bid names an organization of this registry as its firm: only this registry speaks for it")
    why = await may_start(db, bidder_did, who.trust_domain)
    if why is not None:
        raise _no(403, f"{why}. {NO_BID}")
    why = await left_out(db, oid)
    if why is not None:
        raise _no(403, why)
    if stake_held:
        raise _no(403, "Collateral stays inside one network: a bid from another network carries none")
    return (await _running(db, who.trust_domain, NO_BID))["home_root"]


# -- the award, and any other promise of the bounty ------------------------------------------------------------------------------------

class Room:
    """The room on the worker's home ledger that a promise of the bounty needs, around the step that makes the promise:

        async with Room(db) as room:
            await room.ask(...)             before anything is claimed, because that ledger is dialled
            ...                             the claim
            facts = await room.open(oid)    in the claim's transaction: the promise stands from its commit on

    A step that does not get as far as its commit leaves no promise: the room is given back. One that never asks does nothing here."""

    def __init__(self, db: Any) -> None:
        self.db, self.kept = db, None

    async def __aenter__(self) -> "Room":
        return self

    async def __aexit__(self, kind: Any, exc: Any, trace: Any) -> bool:
        if kind is not None and self.kept is not None:
            try:
                await self.db.rollback()
            finally:
                await _crr.end(self.kept.id, "the promise it was asked for was not made", asked_only=True)
        return False

    async def ask(self, order: Any, *, payee_did: str, actor_did: str, nothing: str) -> None:
        """Room for the whole bounty, whatever part of it the worker gets in the end: what is not paid out of it is given back with the payment.
        Refused (HTTPException), nothing is promised: the switch is not on, the treaty does not run on both sides, or that ledger has no
        room, with the numbers it names. `nothing` ends the sentence: what did not happen, and how the order stands."""
        try:
            await _stamp(self.db, frame_of(payee_did))      # this side's own word first: nobody is dialled when it says no
            self.kept = await _crr.reserve(self.db, act=GUILD, reference=order["id"], payee_did=payee_did, wallet_did=_escrow(),
                                           amount=Decimal(str(order["bounty"])), actor_did=actor_did)
        except HTTPException as exc:
            raise _no(exc.status_code, f"{_crr.why_of(exc.detail).rstrip('.')}. {nothing}")

    async def ask_for_bid(self, order: Any, bid: Any, *, payee_did: str, actor_did: str) -> None:
        """The award of a bid; nothing for a bid of this network."""
        if not crosses(bid):
            return
        why = await left_out(self.db, order["id"])       # it may have become one since the bid
        if why is not None:
            raise _no(409, why)
        if frame_of(payee_did) != frame_of(bid["bidder_did"]):
            raise _no(409, f"{payee_did}, the account this bid is paid to, is not homed where its bidder is")
        await self.ask(order, payee_did=payee_did, actor_did=actor_did, nothing="Nothing was awarded.")

    async def ask_for_split(self, order: Any, worker: Decimal) -> None:
        """A split that gives the worker something: new room, when the one the award kept has ended."""
        if crosses(order) and worker > 0 and await wants_room(self.db, order):
            await self.ask(order, payee_did=payee_of(order), actor_did=order["poster_did"],
                           nothing="Nothing was paid, and the order is disputed as before.")

    async def open(self, oid: str) -> Dict[str, Any]:
        """Open the room and write its treaty on the order, in the caller's transaction. Returns what the event says of it ({}: none asked)."""
        if self.kept is None:
            return {}
        stamp = await _stamp(self.db, self.kept.partner_frame, held=True)
        await self.db.execute(text("UPDATE guild_work_orders SET cross_root = CAST(:s AS JSONB) WHERE id = :o"), {"s": json.dumps(stamp), "o": oid})
        await _crr.open_in(self.db, self.kept.id)
        return {"cross_root": stamp, "reservation_id": self.kept.id, "reserved_amount": _crr.plain(self.kept.reserved_amount),
                "reserved_currency": self.kept.reserved_currency}


# -- the payment -----------------------------------------------------------------------------------------------------------------------

BACK_TO = {"settling": "submitted", "resolving": "disputed"}      # the status an order takes for its payment, and the one it came from


class Claim(NamedTuple):
    """What a payment is made under: the status the order took for it, and the number of the event that says so."""
    status: str
    seq: int


class NotKnown(EscrowError):
    """The payment may have been made. Only its reservation's end says that it was, and only an administrator's close of its swap, read on both
    ledgers (services/fx_held_close), that it was not."""

    def __init__(self, swap_id: str):
        self.swap_id = swap_id
        super().__init__(502, f"a payment to the worker's network ran (swap {swap_id}) and its outcome is not known yet. That network's ledger confirms "
                              f"it, or an administrator closes it once both ledgers show that it never arrived")


async def not_known(db: Any, oid: str) -> Optional[str]:
    """What there is to say of this order's payment while its outcome is not known, or None: that it ran, and who ends the waiting."""
    swap_id = (await _crr.sent(db, GUILD, oid)).swap_id
    return NotKnown(swap_id).message if swap_id else None


class Made(NamedTuple):
    """The payment of an order, by its reservation."""
    reservation_id: str
    swap_id: Optional[str]
    transaction_id: Optional[str]

    def facts(self, order: Any) -> Dict[str, Any]:
        """What the settlement's event says of it: the order's treaty, and how the payment crossed."""
        return {"cross_root": stamp_of(order), "reservation_id": self.reservation_id, "fx_route_id": self.swap_id,
                "fx_transaction_id": self.transaction_id}


async def made(db: Any, oid: str) -> Optional[Made]:
    """The payment of this order, if it was made. NotKnown when that cannot be said."""
    took = await _crr.sent(db, GUILD, oid)
    if took.swap_id:
        raise NotKnown(took.swap_id)
    if not took.paid:
        return None
    R = _crr.model()
    row = (await db.execute(select(R).where(R.act == GUILD, R.reference == oid, R.state == _crr.ENDED, R.reason == _crr.PAID)
                            .order_by(R.ended_at.desc()).limit(1).execution_options(populate_existing=True))).scalars().one()
    return Made(row.id, row.swap_id, row.transaction_id)


async def lost(db: Any, order: Any) -> Optional[str]:
    """Why the room that was kept for this order can not pay it any more, or None while it can, or did."""
    row = await _crr.newest(db, GUILD, order["id"])
    if row is None:
        return "no room is kept for it on the worker's home ledger"
    if row.state == _crr.ENDED:
        return None if row.reason == _crr.PAID else f"the room kept for it has ended ({row.reason or 'no reason kept'})"
    return await over(db, row.partner_root, row.partner_frame)


class Ruled(NamedTuple):
    """A ruling that stands for an order although its split was not paid."""
    record: int
    share: Decimal                    # the worker's, as it was ruled


async def ruled(db: Any, order: Any) -> Optional[Ruled]:
    """The ruling that stands for this disputed order although its split was not paid, or None. A ruling is written also when the outcome of its
    payment is not known. When that payment showed to have never arrived the order is disputed again (put_back), but its dispute is decided and
    counts already. So only the payment is made again, as it was ruled (services/treaty_held); a correction of the ruling moves no units here
    either."""
    from .dispute_settlement import VIA as BY_A_RULING
    if order["status"] != "disputed" or not crosses(order):
        return None
    row = (await db.execute(text(
        "SELECT d.id, (SELECT e.payload ->> 'worker_share' FROM guild_order_events e WHERE e.order_id = d.guild_order_id "
        "AND e.event_type = 'resolving' AND e.payload ->> 'via' = :v ORDER BY e.seq DESC LIMIT 1) AS share "
        "FROM disputes d WHERE d.guild_order_id = :o AND d.status = 'CLOSED' ORDER BY d.id DESC LIMIT 1"), {"o": order["id"], "v": BY_A_RULING})).first()
    return None if row is None or row.share is None else Ruled(int(row.id), Decimal(row.share))


class Waiting(NamedTuple):
    """What a delivered order waits for an administrator with (services/treaty_held)."""
    lost: Optional[str]               # why the room kept for it can not pay it any more
    ruled: Optional[Ruled]            # the ruling that is paid again

    @property
    def why(self) -> Optional[str]:
        """None while its parties decide the order as always."""
        ruled = f"it was ruled on (dispute #{self.ruled.record}), and the payment to the worker never arrived" if self.ruled else None
        return "; ".join(filter(None, (ruled, self.lost))) or None


async def waiting(db: Any, order: Any) -> Waiting:
    return Waiting(lost=await lost(db, order), ruled=await ruled(db, order))


async def count_here(db: Any, root: str) -> int:
    """How many orders of this registry a worker on this network was awarded and that are not over yet, whatever became of the treaty since."""
    return (await db.execute(text("SELECT count(*) FROM guild_work_orders WHERE cross_root ->> 'home_root' = :r "
                                  "AND status NOT IN ('settled', 'cancelled', 'expired')"), {"r": root})).scalar_one()


async def delivered_and_waiting(db: Any) -> List[Dict[str, Any]]:
    """The delivered orders that an administrator ends, oldest first, each with what it `waits` for."""
    rows = (await db.execute(text(
        "SELECT id, title, status, cross_root, poster_did, worker_did, payee_did, currency, bounty AS amount, submitted_at AS since "
        "FROM guild_work_orders WHERE status IN ('submitted', 'disputed') AND cross_root IS NOT NULL ORDER BY submitted_at, id"))).mappings().all()
    return [{**o, "waits": waits} for o in rows if (waits := await waiting(db, o)).why is not None]


async def waits_for_its_payment(db: Any, order: Any, days: int) -> bool:
    """Does this delivered order wait for something else than its poster's word? The switch is off, its room can not pay it any more, or its poster
    accepted it within these days and the payment was refused. Such a poster is not silent, and the order is not disputed for it."""
    if treaty_acts.mode(GUILD) == treaty_acts.OFF or await lost(db, order):
        return True
    tried = text("SELECT 1 FROM guild_order_events WHERE order_id = :o AND event_type = 'payout_failed' AND created_at > now() - make_interval(days => :d) LIMIT 1")
    return (await db.execute(tried, {"o": order["id"], "d": days})).first() is not None


async def payable(db: Any, order: Any, *, amount: Decimal, actor_did: str, noted: bool = True) -> None:
    """Can the worker be paid from the room kept for this order now? Asked before the order is claimed for it: refused (HTTPException), whoever
    pays reads why, the order stays as it is, and the partners page and the order's own trail say what it waits for (`noted`)."""
    try:
        await _crr.payable(db, GUILD, order["id"], payee_did=payee_of(order), wallet_did=_escrow(), amount=amount, actor_did=actor_did, noted=noted)
    except HTTPException as exc:
        why = _crr.why_of(exc.detail).rstrip(".")
        said = f"{why}. {ADMINISTRATOR_ENDS_IT}" if await lost(db, order) else f"{why}."
        if noted:
            await _refused(db, order["id"], why, actor_did)
        raise _no(exc.status_code, said)


async def _refused(db: Any, oid: str, why: str, actor: str) -> None:
    """The trail of a delivered order says that its payment was asked for and refused: its poster is not silent (waits_for_its_payment). Best
    effort: it never replaces the refusal it records."""
    from ..routers import guild
    try:
        await guild._lock_order(db, oid)
        if (await db.execute(text("SELECT status FROM guild_work_orders WHERE id = :o"), {"o": oid})).scalar() == "submitted":
            await guild._audit(db, oid, await guild._next_seq(db, oid), "payout_failed", actor, {"error": why[:300], "moved": "nothing"})
        await db.commit()
    except Exception as exc:  # noqa: BLE001
        await db.rollback()
        logger.warning("[GUILD] the refused payment of %s is not on its trail: %s", oid, type(exc).__name__)


async def take_back(db: Any, oid: str, why: str) -> None:
    """End the room of an order whose bounty goes back to its poster, in the transaction that says so and before the bounty moves. 409 when the
    worker was paid, or may have been."""
    against = await _crr.take_back(db, GUILD, oid, why)
    if against is not None:
        raise _no(409, against)


async def claim_of(db: Any, oid: str, says: Optional[Dict[str, Any]] = None) -> Optional[Claim]:
    """What the order's payment is claimed under, by its newest event. None when it is not claimed, or when that event does not say `says`:
    another step has claimed it since."""
    row = (await db.execute(text(
        "SELECT o.status, e.seq, e.payload FROM guild_work_orders o JOIN LATERAL (SELECT c.seq, c.payload FROM guild_order_events c "
        "WHERE c.order_id = o.id AND c.event_type = o.status ORDER BY c.seq DESC LIMIT 1) e ON TRUE WHERE o.id = :o"), {"o": oid})).first()
    if row is None or row.status not in BACK_TO or (says is not None and doc(row.payload) != says):
        return None
    return Claim(row.status, row.seq)


def _still(oid: str, claim: Claim) -> Callable[[Any], Awaitable[Optional[str]]]:
    """The order's own last question before the first unit leaves (cross_root_reservations.pay): is it still claimed for this payment? Its row is
    locked by the question, so nothing decides it otherwise before the payment is on record."""
    async def asked(session: Any) -> Optional[str]:
        await session.execute(text("SELECT id FROM guild_work_orders WHERE id = :o FOR UPDATE"), {"o": oid})
        return None if await claim_of(session, oid) == claim else f"Guild order {oid} was decided in another way while its payment waited"
    return asked


async def pay(db: Any, order: Any, claim: Optional[Claim], *, amount: Decimal, actor_did: str, by: str) -> Made:
    """Pay the worker's account on its own network, straight from the escrow (routers/teg_integration.partner_escrow_payout), under a claim that
    is committed. A payment that was made before is not made again. When nothing moved the claim is taken back, and whoever pays hears why
    (HTTPException). NotKnown: it may have been made, and the order keeps its claim.

    `actor_did`: whom the checks ask about: the poster, or the agent that acts for its organization. `by`: the actor of the order's events."""
    from ..routers import teg_integration as ti
    oid = order["id"]
    if claim is None:
        raise _no(409, f"Guild order {oid} was decided in another way while its payment waited")
    paid = await made(db, oid)
    if paid is not None:
        return paid
    try:
        await ti.partner_escrow_payout(db, act=GUILD, reference=oid, payee_did=payee_of(order), amount=amount, payer_did=order["poster_did"],
                                       actor_did=actor_did, still=_still(oid, claim))
        why, code = "no payment was recorded", 503
    except HTTPException as exc:
        why, code = _crr.why_of(exc.detail).rstrip("."), exc.status_code
        logger.warning("[GUILD] %s: its payment to another network was refused: %s", oid, why)
    except Exception as exc:  # noqa: BLE001 -- what it left behind is read below
        why, code = f"it could not be made ({type(exc).__name__})", 503
        logger.exception("[GUILD] %s: its payment to another network stopped", oid)
    await db.rollback()
    paid = await made(db, oid)     # the reservation says what became of it, whatever the answer said
    if paid is not None:
        return paid
    back = await put_back(db, oid, claim, why=why, actor=by)
    if not back:
        raise _no(409, f"Guild order {oid} was decided in another way while its payment waited")
    raise _no(code, f"Nothing was paid, and the order is {back} as before: {why}."
                    + (f" {ADMINISTRATOR_ENDS_IT}" if await lost(db, order) else ""))


async def put_back(db: Any, oid: str, claim: Claim, *, why: str, actor: str) -> Optional[str]:
    """Take a claim back, because nothing left the escrow for it: the order is what it was before, and its event says why. Under the order's lock,
    which a payment takes before its first unit leaves (_still), so none starts after this. None, and nothing is changed, when one did leave,
    or when the order is not claimed so any more; else the status it has again."""
    from ..routers import guild
    await guild._lock_order(db, oid)
    took = await _crr.sent(db, GUILD, oid)
    if took.swap_id or took.paid or await claim_of(db, oid) != claim:
        await db.rollback()
        return None
    said = doc((await db.execute(text("SELECT payload FROM guild_order_events WHERE order_id = :o AND seq = :s"),
                                 {"o": oid, "s": claim.seq})).scalar()) or {}
    back = said.get("from") or BACK_TO[claim.status]      # V0691 91-CH2: a split both signed may start from a delivered order
    await db.execute(text("UPDATE guild_work_orders SET status = :t WHERE id = :o"), {"t": back, "o": oid})
    if said.get("signed"):      # its proposal was not paid: it says nothing any more, and the two may agree anew
        await db.execute(text("UPDATE work_steps SET answer = 'ended' WHERE rail = 'guild_work_order' AND work = :o AND part = 0 "
                              "AND kind = 'split' AND number = :n"), {"o": oid, "n": said["signed"]["number"]})
    await guild._audit(db, oid, await guild._next_seq(db, oid), "payout_failed", actor, {"error": why[:300], "moved": "nothing"})
    await db.commit()
    return back


# -- a split ---------------------------------------------------------------------------------------------------------------------------

async def split_waits(db: Any, order: Any, amount: Decimal) -> Optional[str]:
    """Why the worker's part of a split can not be paid now, or None. The ruler reads it before a ruling, so nothing is dialled and nothing is
    written. When the room kept at the award can not pay any more the split keeps its own (wants_room), which needs a treaty that runs."""
    if await lost(db, order) is None:
        try:
            await payable(db, order, amount=amount, actor_did=order["poster_did"], noted=False)
        except HTTPException as exc:
            return str(exc.detail)
        return None
    why = await may_start(db, payee_of(order), frame_of(payee_of(order)))
    return None if why is None else (f"{why}. The room that was kept for the worker has ended, so a split that gives the worker something needs a "
                                     f"treaty that runs.")


async def wants_room(db: Any, order: Any) -> bool:
    """Is there no room left that could pay this order? (One that was paid gets none: cross_root_reservations.reserve refuses it.)"""
    row = await _crr.newest(db, GUILD, order["id"])
    return row is None or row.state == _crr.ENDED


# -- the sweep -------------------------------------------------------------------------------------------------------------------------

# the orders `o` with a payment whose outcome is not known: they wait for it, and for nothing that a clock could decide
NOT_KNOWN = (f"EXISTS (SELECT 1 FROM cross_root_reservations r WHERE r.act = '{GUILD}' AND r.reference = o.id AND r.swap_id IS NOT NULL "
             f"AND NOT (r.state = '{_crr.ENDED}' AND COALESCE(r.reason, '') = '{_crr.PAID}'))")
_ANYTHING = (f"SELECT EXISTS (SELECT 1 FROM cross_root_reservations WHERE act = '{GUILD}') "
             "OR EXISTS (SELECT 1 FROM guild_bids WHERE home_root IS NOT NULL AND status = 'open')")
_CLAIMED = f"""
    SELECT o.id, c.seq, c.payload, c.actor_did, c.created_at < now() - make_interval(secs => :s) AS stopped
    FROM guild_work_orders o JOIN LATERAL (SELECT e.seq, e.payload, e.actor_did, e.created_at FROM guild_order_events e
        WHERE e.order_id = o.id AND e.event_type = 'settling' ORDER BY e.seq DESC LIMIT 1) c ON TRUE
    WHERE o.status = 'settling' AND o.cross_root IS NOT NULL AND NOT {NOT_KNOWN} ORDER BY c.created_at LIMIT {SWEEP_ROWS}"""
_LEFT_OPEN = f"""
    SELECT r.reference FROM cross_root_reservations r LEFT JOIN guild_work_orders o ON o.id = r.reference
    WHERE r.act = '{GUILD}' AND r.state = '{_crr.OPEN}'
      AND COALESCE(o.status, 'gone') IN ('gone', 'settled', 'cancelled', 'expired') LIMIT {SWEEP_ROWS}"""


async def reconcile(db: Any) -> Dict[str, int]:
    """Bring the orders whose worker is on another network to where their payment and their treaty are (the Guild's reaper, once a round). It pays
    nobody; the one thing it moves is the bounty of work that was not delivered before its treaty ended, back to its poster.

      the units of a payment came back             the order waits for its decision again (put_back);
      a payment was made, its order still settles  the order is settled as it was accepted (routers/guild._settle_paid);
      a payment was claimed and never began        the order waits for its decision again;
      the treaty is over, nothing was delivered    the award ends and the bounty goes back;
      the treaty is over, a bid is still open      the bid is withdrawn (it can be placed again under a new treaty);
      the order is over, its room is still kept    the room is given back.

    While the switch is off only the first three run: they write down what became of a payment. Nothing is given back then, and nobody is asked."""
    out = {"put_back": 0, "settled": 0, "returned": 0, "withdrawn": 0, "given_back": 0}
    if not (await db.execute(text(_ANYTHING))).scalar():
        return out

    async def _did(step: str, oid: str, work: Awaitable[Any]) -> None:
        """One order's step. What stops it is logged, and the next round tries again."""
        try:
            out[step] += int(bool(await work))
        except Exception as exc:  # noqa: BLE001
            await db.rollback()
            logger.warning("[GUILD] %s: the sweep of work with another network stopped at it (%s): %s: %s", oid, step, type(exc).__name__,
                           getattr(exc, "detail", None) or exc)

    async for oid, why in _crr.came_back(db, GUILD):
        claim = await claim_of(db, oid)
        if claim is not None:
            await _did("put_back", oid, put_back(db, oid, claim, why=why, actor="reaper"))
    for o in (await db.execute(text(_CLAIMED), {"s": _crr.SWAP_SECONDS})).all():
        try:
            paid = await made(db, o.id)
        except NotKnown:        # it has begun in this moment
            continue
        if paid is not None:
            await _did("settled", o.id, _finish(db, o, paid))
        elif o.stopped:
            await _did("put_back", o.id, put_back(db, o.id, Claim("settling", o.seq), why="its payment was claimed and never began", actor="reaper"))
    if treaty_acts.mode(GUILD) == treaty_acts.OFF:
        return out
    ends: Dict[Tuple[str, str], Optional[str]] = {}

    async def _over(root: str, did: str) -> Optional[str]:
        key = (root, frame_of(did))
        if key not in ends:
            ends[key] = await over(db, *key)
        return ends[key]

    for o in (await db.execute(text("SELECT id, worker_did, cross_root FROM guild_work_orders WHERE status = 'awarded' AND cross_root IS NOT NULL "
                                    "ORDER BY awarded_at"))).mappings().all():
        why = await _over(stamp_of(o)["home_root"], o["worker_did"])
        if why is not None:
            await _did("returned", o["id"], _return(db, o["id"], f"{why}, and the work was not handed in: the bounty returned"))
    for b in (await db.execute(text("SELECT b.id, b.order_id, b.bidder_did, b.home_root FROM guild_bids b JOIN guild_work_orders o ON o.id = b.order_id "
                                    "WHERE b.status = 'open' AND b.home_root IS NOT NULL AND o.status = 'open' ORDER BY b.id"))).all():
        why = await _over(b.home_root, b.bidder_did)
        if why is not None:
            await _did("withdrawn", b.order_id, _withdraw(db, b, why))
    for oid in (await db.execute(text(_LEFT_OPEN))).scalars().all():
        await _did("given_back", oid, _give_back(db, oid))
    await db.rollback()
    await _crr.ledger_pass(whole=False)
    return out


async def _finish(db: Any, claimed: Any, paid: Made) -> bool:
    from ..routers import guild
    return bool(await guild._settle_paid(db, await guild._load(db, claimed.id), doc(claimed.payload), actor=claimed.actor_did, crossed=paid))


async def _return(db: Any, oid: str, reason: str) -> bool:
    """A refund is claimed before its units move, so this registry's own ledger is asked first: while it does not answer, the award stays, and the next
    round asks again."""
    from ..routers import guild
    order = await guild._load(db, oid)
    if await still_held(db, order) != Decimal(str(order["bounty"])):
        raise Waits(f"The ledger shows that a part of the bounty of Guild order {oid} left the escrow already; an administrator looks at it")
    await guild.return_order_bounty(db, oid, actor="reaper", via="treaty_ended", only_from="awarded", reason=reason)
    return True


async def _withdraw(db: Any, bid: Any, why: str) -> bool:
    from ..routers import guild
    await guild._lock_order(db, bid.order_id)
    done = await db.execute(text("UPDATE guild_bids SET status = 'withdrawn' WHERE id = :b AND status = 'open'"), {"b": bid.id})
    if done.rowcount:
        await guild._audit(db, bid.order_id, await guild._next_seq(db, bid.order_id), "bid_withdrawn", "reaper",
                           {"bid_id": bid.id, "bidder": bid.bidder_did, "why": why})
    await db.commit()
    return bool(done.rowcount)


async def _give_back(db: Any, oid: str) -> bool:
    await _crr.give_up(db, GUILD, oid, "the order is over and nothing is left to pay from it")
    await db.commit()
    return True
