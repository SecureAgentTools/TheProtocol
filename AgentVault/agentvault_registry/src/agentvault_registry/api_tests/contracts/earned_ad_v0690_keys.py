"""A payment tool with a key pressed twice pays once (order 90-MV, point 3), inside the limits batch with its payer and receiver.

Each row presses its tool twice with one idempotency_key and judges what moved on both parties' books (the registry's balance,
the ledger's projection, what is held, and the money events) from a reading at rest: once, never twice.

    key twice: smartSend            0.3 to the receiver: both answers are the first one, the receiver up 0.3 once, the payer
                                    down by 0.3 and the fee once, one event of 0.3
    key twice: settlePayment        a payment of 0.3 authorized to the receiver, taken up by it (verifyPayment), and settled
                                    twice under one key: paid once (the token itself keeps it once too), one ledger entry
                                    for the token
    key twice: releasePaymentById   an authorization given back twice under one key: the second answer is the first one
                                    ("released", not a refusal), nothing moves, the authorization reads released
    key twice: lockUnits            the registry's least lock (10) pressed twice: one position, held up 10 once
    key twice: unlockUnits          that position released twice under one key: the units back once, the second answer
                                    the first one

KEYED names, for every tool whose input takes idempotency_key, the row that presses it twice, or why none does; a test holds
it to the server's own tool list both ways, so a tool that learns the key without a row turns that test red.
"""
from __future__ import annotations

import asyncio
import time
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from agentvault_registry.api_tests.contracts import unit_moves as um
from agentvault_registry.api_tests.contracts.earned_fixtures import DONE, REFUSED, said

# rows of the limits batch ("limit: " is their family): no prefix constant of their own, which the runner would read as a family
SMART, SETTLE, RELEASE_ID = "key twice: smartSend", "key twice: settlePayment", "key twice: releasePaymentById"
LOCK, UNLOCK = "key twice: lockUnits", "key twice: unlockUnits"
ROWS = (SMART, SETTLE, RELEASE_ID, LOCK, UNLOCK)
PAY, LOCKED = Decimal("0.3"), Decimal("10")       # LOCKED: the registry's least lock (STAKING_MIN_STAKE_AMOUNT, 10)
KEY_FUND = Decimal("12")
_TRIES, _PAUSE = 8, 3.0
_SAME = Decimal("0.000001")

# Every tool whose input schema takes idempotency_key: the row that presses the same key twice and reads that it paid once,
# or why no row of the MCP tester does (a test compares this with mcp/server's schemas both ways).
KEYED: Dict[str, str] = {
    "writeMemory": "none: a memory is written only where MEMORY_MODE is on, which no batch of the tester sets; the same key is "
                   "pressed twice in tests/test_memory_store_92m2_db.py",   # V0692 92-M2
    "transferUnits": "row: limit: the same key twice (and idempotency: transferUnits, its concurrent and other-body rows)",
    "authorizePayment": "row: admin_effect: authorizePayment (the same request under the same key makes no second reservation)",
    "guildPostOrder": "row: v0690: guildPostOrder key: the right call",
    "guildOrgPost": "row: theprotocol_guildOrgPost (the replay answers the same order, the treasury falls once)",
    "smartSend": "row: limit: " + SMART,
    "settlePayment": "row: limit: " + SETTLE,
    "releasePaymentById": "row: limit: " + RELEASE_ID,
    "lockUnits": "row: limit: " + LOCK,
    "unlockUnits": "row: limit: " + UNLOCK,
    "tegCrossRegistryTransferDirect": "none: a send to another registry is one way, and the MCP tester sends none that "
                                      "passes; its route's key is pressed twice by hand in federation_suite/treaty/lost_run",
    "rotateFederationLicenseSelf": "none: it rotates the target registry's own federation licence, which no run may change",
    "claimLockPayouts": "none: the payout claim is retired (its route answers 404, 403 where payouts are off)",
    # 92-UK: acts of an admin, the treasury's and the registry's enforcement among them; no row of this batch makes one
    # twice, so each route's key is pressed twice in tests/test_units_key_92uk.py
    **{tool: "none: an admin's act; its route's key is pressed twice in tests/test_units_key_92uk.py" for tool in (
        "tegTreasuryIssue", "tegTreasuryReceive", "tegSystemTransfer", "tegCrossTegFund", "tegLockDirect",
        "tegUnlockDirect", "recordAgentOffense", "slashAgent")},
}


async def _snap(lim: Any, parties: Sequence[Mapping[str, Any]]) -> um.Snapshot:
    from agentvault_registry.api_tests.contracts.earned_ad_compared_money import snapshot
    return await snapshot(lim.run, parties)


async def _at_rest(lim: Any, parties: Sequence[Mapping[str, Any]]) -> Tuple[Optional[um.Snapshot], str]:
    """The reading a move is measured from: registry and ledger agree and two readings name the same events."""
    last = snap = None
    for attempt in range(_TRIES):
        snap = await _snap(lim, parties)
        if (not snap.unread() and last is not None and not last.unread() and snap.events.keys() == last.events.keys()
                and all(abs(snap.registry[d] - snap.ledger[d]) <= _SAME for d in snap.registry)):
            return snap, ""
        last = snap
        if attempt < _TRIES - 1:
            await asyncio.sleep(_PAUSE)
    return None, (f"{snap.unread()} could not be read" if snap.unread() else "registry and ledger did not come to rest")


async def _moved(lim: Any, parties: Sequence[Mapping[str, Any]], before: um.Snapshot, *, moves: Mapping[str, Decimal],
                 legs: Iterable[um.Leg] = (), holds: Optional[Mapping[str, Decimal]] = None,
                 wait: bool = True) -> Tuple[Optional[str], bool]:
    """(what differs, or None; whether it could be read). Reads until the move shows; a move that must be nothing waits once."""
    legs = list(legs)
    after = None
    for attempt in range(_TRIES if wait else 1):
        if not wait:
            await asyncio.sleep(_PAUSE)
        after = await _snap(lim, parties)
        if um.settled(after, before, moves=moves, legs=legs, holds=holds):
            return None, True
        if attempt < _TRIES - 1:
            await asyncio.sleep(_PAUSE)
    if after.unread():
        return after.unread(), False
    return um.judge(before, after, moves=moves, legs=legs, holds=holds), True


async def _fees(lim: Any, did: str) -> Optional[Dict[str, Decimal]]:
    from agentvault_registry.api_tests.contracts.earned_ad_compared_trade import fees_of
    return await fees_of(lim.run, did)


async def _paid_once(lim: Any, name: str, t0: float, parties: List[dict], before: um.Snapshot,
                     charged: Dict[str, Decimal], payer: dict, payee: dict, code: str) -> bool:
    """The payee up PAY once and the payer down by PAY and the fee the ledger names once, with one event of PAY."""
    fee, why, read = Decimal(0), None, False
    for attempt in range(_TRIES):
        now = await _fees(lim, payer["did"])
        fee = sum((v for k, v in (now or {}).items() if k not in charged), Decimal(0))
        why, read = await _moved(lim, parties, before, moves={payer["did"]: -(PAY + fee), payee["did"]: PAY},
                                 legs=[um.Leg(payer["did"], payee["did"], PAY)], wait=False)
        if now is not None and why is None:
            break
    if not read:
        lim.unmeasured(name, f"pressed twice; not judged, because this could not be read: {why}")
        return False
    if why is not None:
        lim.judged(name, t0, f"pressed twice under one key, the ledger names a fee of {fee}, and {why}", code)
        return False
    if not Decimal(0) <= fee <= PAY:
        lim.judged(name, t0, f"pressed twice under one key, the payer was charged a fee of {fee} for {PAY}", code)
        return False
    return True


def _key(lim: Any, what: str) -> str:
    return f"mcp-mv-key-{what}-{lim.run.tag}"


async def _smart(lim: Any, name: str = SMART) -> None:
    t0, payer, payee = time.time(), lim.payer, lim.receiver
    parties = [payer, payee]
    before, why = await _at_rest(lim, parties)
    if before is None:
        return lim.unmeasured(name, f"not judged: before the send {why}")
    charged = await _fees(lim, payer["did"])
    if charged is None:
        return lim.unmeasured(name, "not judged: the payer's earlier fees could not be read")
    args = {"agent_jwt": payer["agent_jwt"], "receiver_did": payee["did"], "amount": str(PAY),
            "message": f"MCP tester key twice {lim.run.tag}", "idempotency_key": _key(lim, "smart")}
    v1, first, c1 = await lim.run.asked("smartSend", args)
    if v1 != DONE:
        return (lim.unmeasured(name, f"the first send was refused, so nothing was pressed twice: {said(first)}") if v1 == REFUSED
                else lim.unmeasured(name, f"the first send gave no plain answer (HTTP {c1}): {said(first)}"))
    v2, again, c2 = await lim.run.asked("smartSend", args)
    if not await _paid_once(lim, name, t0, parties, before, charged, payer, payee, c2):
        return
    tx1, tx2 = (str(a.get("transaction_id") or a.get("tx_id") or "") for a in (first, again))
    if v2 != DONE:
        return lim.judged(name, t0, f"paid once, but the same send under its key was not answered again (HTTP {c2}: "
                                    f"{said(again)})", c2)
    if tx1 and tx2 != tx1:
        return lim.judged(name, t0, f"paid once, but the second answer names transaction {tx2 or 'none'}, not {tx1}", c2)
    lim.judged(name, t0, None, c2)


async def _authorized(lim: Any, what: str) -> Tuple[Optional[dict], str]:
    verdict, made, code = await lim.run.asked("authorizePayment", {
        "agent_jwt": lim.payer["agent_jwt"], "target_agent_did": lim.receiver["did"], "amount": str(PAY), "ttl_seconds": 600,
        "idempotency_key": _key(lim, f"auth-{what}")})
    if verdict == DONE and made.get("token") and made.get("token_id"):
        return made, ""
    return None, f"no payment could be authorized to the receiver (HTTP {code}: {said(made)})"


async def _status(lim: Any, token_id: str) -> Optional[str]:
    from agentvault_registry.api_tests.contracts.earned_ad_compared_limits import _token_status
    return await _token_status(lim, token_id)


async def _settle(lim: Any, name: str = SETTLE) -> None:
    from agentvault_registry.api_tests.contracts.earned_ad_compared_limits import _settled_rows
    t0, payer, payee = time.time(), lim.payer, lim.receiver
    parties = [payer, payee]
    made, why = await _authorized(lim, "settle")
    if made is None:
        return lim.unmeasured(name, why)
    try:
        verdict, took, code = await lim.run.asked("verifyPayment", {"token": made["token"], "expected_target_did": payee["did"],
                                                                    "agent_jwt": payee["agent_jwt"]})
        if verdict != DONE or took.get("valid") is False:
            return lim.unmeasured(name, f"the receiver could not take the payment up (HTTP {code}: {said(took)})")
        before, why = await _at_rest(lim, parties)
        if before is None:
            return lim.unmeasured(name, f"not judged: before the settlement {why}")
        charged = await _fees(lim, payer["did"])
        if charged is None:
            return lim.unmeasured(name, "not judged: the payer's earlier fees could not be read")
        args = {"token": made["token"], "agent_jwt": payer["agent_jwt"], "success": True,
                "idempotency_key": _key(lim, "settle")}
        v1, first, c1 = await lim.run.asked("settlePayment", args)
        if v1 != DONE:
            return lim.unmeasured(name, f"the first settlement did not go through, so nothing was pressed twice (HTTP {c1}: "
                                        f"{said(first)})")
        v2, again, c2 = await lim.run.asked("settlePayment", args)
        if not await _paid_once(lim, name, t0, parties, before, charged, payer, payee, c2):
            return
        if v2 == DONE and again.get("status") not in ("settled", "settling"):
            return lim.judged(name, t0, f"paid once, and the second settlement under its key answers {said(again)}", c2)
        rows = await _settled_rows(lim, made["token_id"])
        if rows is not None and rows != 1:
            return lim.judged(name, t0, f"the payer's ledger holds {rows} entries for the token after two settlements, not one", c2)
        made = None                                   # settled: nothing is left to give back
        lim.judged(name, t0, None, c2)
    finally:
        if made:
            await lim.run.call("releasePayment", {"token": made["token"], "agent_jwt": payer["agent_jwt"]})


async def _release_by_id(lim: Any, name: str = RELEASE_ID) -> None:
    t0, payer, payee = time.time(), lim.payer, lim.receiver
    parties = [payer, payee]
    made, why = await _authorized(lim, "release")
    if made is None:
        return lim.unmeasured(name, why)
    released = False
    try:
        before, why = await _at_rest(lim, parties)
        if before is None:
            return lim.unmeasured(name, f"not judged: before the release {why}")
        args = {"token_id": made["token_id"], "agent_jwt": payer["agent_jwt"], "idempotency_key": _key(lim, "release")}
        v1, first, c1 = await lim.run.asked("releasePaymentById", args)
        if v1 != DONE:
            return lim.unmeasured(name, f"the first release did not go through, so nothing was pressed twice (HTTP {c1}: "
                                        f"{said(first)})")
        released = True
        v2, again, c2 = await lim.run.asked("releasePaymentById", args)
        why, read = await _moved(lim, parties, before, moves={}, wait=False)
        if not read:
            return lim.unmeasured(name, f"released twice; not judged, because this could not be read: {why}")
        if why is not None:
            return lim.judged(name, t0, f"a release, which holds no units, pressed twice under one key: {why}", c2)
        if v2 != DONE:
            return lim.judged(name, t0, f"the same release under its key was not answered again but refused (HTTP {c2}: "
                                        f"{said(again)})", c2)
        status = await _status(lim, made["token_id"])
        if status is not None and status != "released":
            return lim.judged(name, t0, f"released twice under one key and the authorization reads {status!r}", c2)
        lim.judged(name, t0, None, c2)
    finally:
        if not released:
            await lim.run.call("releasePaymentById", {"token_id": made["token_id"], "agent_jwt": payer["agent_jwt"]})


def _switched_off(answer: Any) -> bool:
    text = said(answer).lower()
    return "staking_disabled" in text or "switched off" in text


async def _locks(lim: Any) -> None:
    t0, payer = time.time(), lim.payer
    parties = [payer]
    did = payer["did"]
    before, why = await _at_rest(lim, parties)
    if before is None:
        for name in (LOCK, UNLOCK):
            lim.unmeasured(name, f"not judged: before the lock {why}")
        return
    args = {"amount": str(LOCKED), "lock_period_days": 0, "agent_jwt": payer["agent_jwt"], "idempotency_key": _key(lim, "lock")}
    v1, first, c1 = await lim.run.asked("lockUnits", args)
    if v1 != DONE:
        off = _switched_off(first)
        for name in (LOCK, UNLOCK):
            lim.unmeasured(name, f"locks are switched off here (STAKING_ENABLED): {said(first)}" if off else
                                 f"the first lock did not go through (HTTP {c1}: {said(first)})")
        return
    stakes = {str(first.get("stake_id") or "")}
    unlocked = False
    try:
        v2, again, c2 = await lim.run.asked("lockUnits", args)
        if v2 == DONE and again.get("stake_id"):
            stakes.add(str(again["stake_id"]))
        why, read = await _moved(lim, parties, before, moves={did: -LOCKED}, holds={did: LOCKED},
                                 legs=[um.Leg(did, did, LOCKED, "TokensStaked")])
        if not read:
            lim.unmeasured(LOCK, f"locked twice; not judged, because this could not be read: {why}")
        elif why is not None:
            lim.judged(LOCK, t0, f"{LOCKED} locked twice under one key: {why}", c2)
        elif v2 != DONE:
            lim.judged(LOCK, t0, f"locked once, but the same lock under its key was not answered again (HTTP {c2}: {said(again)})", c2)
        elif len(stakes - {""}) != 1:
            lim.judged(LOCK, t0, f"the two answers name {len(stakes - {''})} positions, not the same one", c2)
        else:
            lim.judged(LOCK, t0, None, c2)
        stake = str(first.get("stake_id") or "")
        if not stake:
            return lim.unmeasured(UNLOCK, "the lock named no position to release")
        t1 = time.time()
        mid, why = await _at_rest(lim, parties)
        if mid is None:
            return lim.unmeasured(UNLOCK, f"not judged: before the release {why}")
        back = {"stake_id": stake, "agent_jwt": payer["agent_jwt"], "idempotency_key": _key(lim, "unlock")}
        v3, freed, c3 = await lim.run.asked("unlockUnits", back)
        if v3 != DONE:
            return lim.unmeasured(UNLOCK, f"the first release did not go through (HTTP {c3}: {said(freed)})")
        unlocked = True
        v4, again, c4 = await lim.run.asked("unlockUnits", back)
        why, read = await _moved(lim, parties, mid, moves={did: LOCKED}, holds={did: -LOCKED},
                                 legs=[um.Leg(did, did, LOCKED, "TokensUnstaked")])
        if not read:
            return lim.unmeasured(UNLOCK, f"released twice; not judged, because this could not be read: {why}")
        if why is not None:
            return lim.judged(UNLOCK, t1, f"a lock of {LOCKED} released twice under one key: {why}", c4)
        if v4 != DONE:
            return lim.judged(UNLOCK, t1, f"released once, but the same release under its key was not answered again "
                                          f"(HTTP {c4}: {said(again)})", c4)
        lim.judged(UNLOCK, t1, None, c4)
    finally:
        first_stake = str(first.get("stake_id") or "")
        for stake in stakes - {""}:                    # what this part locked goes back; a second position too
            if not (unlocked and stake == first_stake):
                await lim.run.call("unlockUnits", {"stake_id": stake, "agent_jwt": payer["agent_jwt"]})


async def rows(lim: Any, fund) -> None:
    """The five rows, after the owner's limits are cleared and the payer is given what they spend."""
    from agentvault_registry.api_tests.contracts.earned_agent_public import _backstop
    why = await lim.policy() or await fund(lim.payer["did"], KEY_FUND)
    if why:
        for name in ROWS:
            lim.unmeasured(name, f"the payer could not be given what these rows spend: {why}")
        return
    await _smart(lim)
    bond = await _backstop(lim.run.bag, lim.run.parse, lim.receiver["did"], lim.receiver.get("owner_jwt"))
    if bond:
        for name in (SETTLE, RELEASE_ID):
            lim.unmeasured(name, f"the receiver holds no bond, so no payment to it can be authorized: {bond}")
    else:
        await _settle(lim)
        await _release_by_id(lim)
    await _locks(lim)
