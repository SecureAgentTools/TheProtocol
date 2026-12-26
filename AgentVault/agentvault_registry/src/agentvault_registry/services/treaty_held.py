"""V0687 87-TG: how work ends that was delivered under a treaty with another network, when what was kept for its payment can not pay it any more.

A treaty that ends takes the room with it that was kept on the worker's ledger, whichever side ended it. Work that was not delivered by then ends
by itself, and its units go back (services/guild_cross_root.reconcile). Work that was delivered is never decided by a clock: its units stay in this
registry's escrow, and an administrator ends it with one act that has two endings:

  returned   the units go back to who set them aside;
  paid       a treaty with that network runs: new room is kept, and the one payment of this kind runs.

While the room can still pay the work, the parties decide it as always and this act is refused. The one exception is a dispute that was ruled on and
whose payment never arrived (services/guild_cross_root.ruled). The ruling stands and counted already, so `paid` pays it again as it was ruled, from
the room that was kept or from new room; `returned` is open to it only when the room is gone. Neither ending runs while the outcome of an earlier
payment is not known, or while the ledger cannot be asked what the escrow holds. The act says nothing about the quality of the work: nobody is rated,
and an open dispute record about it is closed in nobody's favour.

Each act of a treaty that sets units aside for work brings its own two functions (ENDS, WAITING); the route and the queue are shared.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Awaitable, Callable, Dict, List

from fastapi import HTTPException

from .escrow import EscrowError
from .treaty_acts import CONTRACTS, GUILD

RETURNED, PAID = "returned", "paid"
ENDINGS = [RETURNED, PAID]
VIA = "treaty_held"                 # how the events and records of what was ended name this act


async def waiting(db: Any) -> List[Dict[str, Any]]:
    """What waits for this act, as the administrators' queue shows it (services/dispute_queue)."""
    return [one for read in WAITING.values() for one in await read(db)]


async def end(db: Any, act: str, reference: str, ending: str, reason: str, *, actor: str) -> Dict[str, Any]:
    """End one piece of work. An HTTPException says why it can not end so now, and nothing has changed but what it says."""
    if act not in ENDS:
        raise HTTPException(404, detail=f"No work of the kind '{act}' is held here")
    return {"act": act, "reference": reference, "ending": ending, **await ENDS[act](db, reference, ending, reason, actor)}


# -- Guild work ------------------------------------------------------------------------------------------------------------------------

async def _guild_orders(db: Any) -> List[Dict[str, Any]]:
    from . import guild_cross_root
    return [{**o, "what": "treaty", "state": None, "act": GUILD, "endings": ENDINGS if o["waits"].lost else [PAID], "why": o["waits"].why,
             "ruled": o["waits"].ruled} for o in await guild_cross_root.delivered_and_waiting(db)]


async def _decided_as_always(db: Any, o: Dict[str, Any]) -> str:
    """Why this act does not end an order whose room stands: who decides it, and what would refuse its payment at this moment."""
    from . import guild_cross_root as gcr
    said = (f"The room kept for Guild order {o['id']} stands, so it is decided as always: "
            f"{'its poster accepts or rejects the work' if o['status'] == 'submitted' else 'its dispute is ruled on'}.")
    try:
        await gcr.payable(db, o, amount=Decimal(str(o["bounty"])), actor_did=o["poster_did"], noted=False)
    except HTTPException as exc:
        return f"{said} Its payment is refused at the moment: {exc.detail}"
    return said


async def _end_guild_order(db: Any, oid: str, ending: str, reason: str, actor: str) -> Dict[str, Any]:
    from ..routers import guild
    from . import cross_root_reservations as crr, dispute_settlement, guild_cross_root as gcr, guild_settlement as gs
    o = await guild._load(db, oid)
    if not gcr.crosses(o):
        raise HTTPException(409, detail=f"The worker of Guild order {oid} is not on another network")
    unknown = await gcr.not_known(db, oid)
    if unknown is not None:
        raise HTTPException(409, detail=f"Guild order {oid} can not be ended now: {unknown}")
    if o["status"] not in ("submitted", "disputed"):
        raise HTTPException(409, detail=f"Guild order {oid} is {o['status']}: only delivered work that nobody can pay is ended here")
    over, stands = await gcr.waiting(db, o)
    if over is None and stands is None:
        raise HTTPException(409, detail=await _decided_as_always(db, o))
    if over is None and ending == RETURNED:
        raise HTTPException(409, detail=f"Guild order {oid} was ruled on (dispute #{stands.record}), and the room kept for it stands: end it as paid, "
                                        f"and its worker is paid as it was ruled")
    bounty = Decimal(str(o["bounty"]))
    try:
        held = await gs.still_held(db, o)
    except gs.Waits as w:
        raise HTTPException(w.status_code, detail=w.why)
    if held != bounty:
        raise HTTPException(409, detail=f"The ledger shows that {crr.plain(bounty - held)} of the {crr.plain(bounty)} set aside for Guild order {oid} "
                                        f"left the escrow already; nothing was changed")
    if ending == PAID and over is not None:
        why = await gcr.may_start(db, gs.payee_of(o), gcr.frame_of(gs.payee_of(o)))
        if why is not None:
            raise HTTPException(409, detail=f"{why}. The worker can be paid once a treaty with that network runs; until then the bounty can only go back.")
    share = Decimal(0) if ending == RETURNED else stands.share if stands is not None else Decimal(1)
    try:
        if o["status"] == "disputed":       # stopped after its claim, the split stays owed; whoever finishes it closes the record
            out = await guild.split_disputed_order(db, o, share, actor=actor, note=reason, via=VIA)
        elif ending == PAID:
            out = await guild.pay_delivered(db, o, actor=actor, via=VIA, reason=reason)
        else:
            out = await guild.return_order_bounty(db, oid, actor=actor, via=VIA, reason=reason)
    except EscrowError as e:
        raise HTTPException(e.status_code, detail=e.message)
    closed = await dispute_settlement.close_record_for_guild_resolve(db, o, share, ruled_by=gs.ruler(actor), note=reason, money={**out, "via": VIA})
    return {"status": out["status"], "dispute": closed}


# -- contracts (V0688 87-TC) -----------------------------------------------------------------------------------------------------------------

async def _contracts(db: Any) -> List[Dict[str, Any]]:
    """Contracts with work handed in whose room can not pay it. A disputed one can only go back: its payout is a ruling, which needs room that a
    treaty that runs keeps."""
    from . import contract_cross_root
    return [{**w, "what": "treaty", "state": None, "act": CONTRACTS, "endings": ENDINGS if w["status"] != "disputed" else [RETURNED]}
            for w in await contract_cross_root.waiting(db)]


async def _end_contract(db: Any, cid: str, ending: str, reason: str, actor: str) -> Dict[str, Any]:
    from . import contract_cross_root as cx, contract_settlement as cs
    if ending not in ENDINGS:
        raise HTTPException(422, detail=f"An ending is one of: {', '.join(ENDINGS)}")
    c = await cs.load_contract(db, cid)
    if c is None or not cx.crossing(c):
        raise HTTPException(409, detail=f"The provider of contract {cid} is not on another network")
    if c["status"] not in ("agreed", "in_progress", "disputed"):
        raise HTTPException(409, detail=f"Contract {cid} is {c['status']}: only a contract with delivered work that nobody can pay is ended here")
    unknown = await cx.not_known(db, cid)
    if unknown is not None:
        raise HTTPException(409, detail=f"Contract {cid} can not be ended now: {unknown}")
    why = await cx.lost(db, c)
    if why is None:
        raise HTTPException(409, detail=f"The room kept for the delivered work of contract {cid} stands, so it is decided as always: its client "
                                        f"releases or rejects the work, or an administrator rules on its dispute.")
    if ending == PAID:
        if c["status"] == "disputed":
            raise HTTPException(409, detail=f"Contract {cid} is disputed: its payout is a ruling, and only the units going back to the client can be "
                                            f"decided here. Rule on it once a treaty with that network runs.")
        stops = await cx.may_start(db, c)
        if stops is not None:
            raise HTTPException(409, detail=f"{stops}. The provider can be paid once a treaty with that network runs; until then the units can only go back.")
    try:
        if ending == RETURNED:
            return await cx.return_all(db, c, actor=actor, reason=reason, via=VIA)
        return await cx.pay_handed_in(db, c, actor=actor, reason=reason, via=VIA)
    except EscrowError as e:
        raise HTTPException(e.status_code, detail=e.message)


ENDS: Dict[str, Callable[..., Awaitable[Dict[str, Any]]]] = {GUILD: _end_guild_order, CONTRACTS: _end_contract}
WAITING: Dict[str, Callable[[Any], Awaitable[List[Dict[str, Any]]]]] = {GUILD: _guild_orders, CONTRACTS: _contracts}
