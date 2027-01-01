"""
A2A Payment Token Expiry + Settlement Recovery Worker — f045

Runs every 60 seconds:
  1. Expires AUTHORIZED tokens past their TTL
  2. Recovers stale SETTLING tokens (background task died mid-settlement), asking first whether the transfer completed
  3. Brings the payments to payees on another network together with their reservations (services/a2a_cross_root.reconcile)
  4. V0691 91-PC: delivered work whose promise ran out under a permission becomes claimed, and claimed payments that are due are
     paid (services/a2a_collect)
Uses Redis leader election (same pattern as other background tasks).
"""
import asyncio
import logging
import os
import types
from datetime import datetime, timedelta, timezone
from typing import NamedTuple, Optional, Tuple

import httpx
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..database import AsyncSessionLocal as async_session_factory
from ..models import A2APaymentAuthorization, A2APaymentStatus, Agent
from ..services import a2a_collect as collect
from ..services import payee_notice

logger = logging.getLogger(__name__)

_running = False

# Tokens still SETTLING this long after they were verified (or created) are recovered: settled when their transfer
# completed, failed when it did not
STALE_SETTLEMENT_TIMEOUT_SECONDS = 90


async def _settlement_callers(db, payer_did: str) -> Tuple[str, ...]:
    """D6-777: whose records the settlement's transfer kept. The transfer endpoint keeps a key as its caller's, and the
    settlement calls it as the payer, or, for an anchored hand, as the wallet the hand spends from
    (routers/a2a_payment._purse_settle_bearer): both are the payer's side. A chain that cannot be read gives the payer
    alone."""
    from ..services.idempotency.cache import agent_caller
    callers = [agent_caller(payer_did)]
    try:
        from ..services import spawn_anchor as _sa
        bt = await _sa._birth_token_of(db, payer_did)
        if bt and bt.get("anchored"):
            purse = await _sa._walk_to_wallet_holder(db, bt.get("issuer"))
            if purse and purse != payer_did:
                callers.append(agent_caller(purse))
    except Exception:  # noqa: BLE001 — the payer's own records still answer
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001
            pass
    return tuple(callers)


async def _durable_record(key: str, scope: str, callers: Tuple[str, ...],
                          bodies: Tuple[dict, ...]) -> Tuple[str, Optional[dict]]:
    """The durable copy's record of the settlement key on `scope` (§REPATLANE-8), read when Redis keeps nothing: the
    same states as payout_outcome.stored_answer. The callers' records first (D6-777), then a row the copy kept before
    records were the caller's: the settlement key carries a digest only the token's parties can derive, so such a row is
    this settlement's when it is a record of the settlement's own request (`bodies`): the payer can derive the key, and
    a record of another body under it is not the settlement (record_is_of)."""
    from ..services.idempotency import durable
    from ..services.idempotency.cache import _durable_key, record_is_of
    if not durable.enabled():
        return "none", None
    try:
        rec = None
        for caller in callers:
            got = await durable.get(scope, _durable_key(key, caller))
            if got and record_is_of(got, caller, bodies):
                rec = got
                break
        if not rec:
            got = await durable.get(scope, key)
            if got and record_is_of(got, None, bodies):
                rec = got
        if rec:
            kept = rec.get("state")
            if kept == "answer":
                return "stored", rec.get("payload") or {}
            if kept == "error":
                return "held", rec.get("payload") or {}
            return "claimed", None
    except Exception:  # noqa: BLE001 — a read that could not be made is not an answer
        return "unknown", None
    return "none", None


async def _ask_the_ledger(db, token_id: str, kept: Optional[dict], noted: Optional[str], *, payer: str, receiver: str, amount,
                          message: str, token_ends: datetime) -> Tuple[str, Optional[str]]:
    """V0689 89-NE: a settlement whose kept answer is "not known" (or whose kept answer is gone, the move noted on the token): what our
    own ledger's record says of the move. ("paid", transfer_id), ("failed", None) when nothing moved, else ("wait", None). `kept` is
    the kept error; the two-phase send it names ("repeat") says when the ledger stops deciding, without it only "arrived" is an answer."""
    from ..routers import teg_integration as ti
    from ..routers.a2a_payment import SettlementNotKnown
    send = (kept or {}).get("repeat") if isinstance((kept or {}).get("repeat"), dict) else None
    transfer_id = (send or {}).get("transfer_id") or SettlementNotKnown(str((kept or {}).get("detail") or "")).transfer_id or noted
    if not transfer_id:
        return "wait", None
    if transfer_id != noted:      # noted on the token: it can be asked about after the kept answer has expired
        await db.execute(update(A2APaymentAuthorization).where(A2APaymentAuthorization.id == token_id)
                         .where(A2APaymentAuthorization.status == A2APaymentStatus.SETTLING.value)
                         .values(settlement_tx_id=transfer_id))
        await db.commit()
    if send or kept:
        ends = (send or {}).get("expires_at")     # a kept answer that names no send has no end time: only "arrived" is an answer
    else:     # the kept answer is gone: a settlement is sent while its token lives, so its send ended at most the ledger's wait later
        ends = ((token_ends if token_ends.tzinfo else token_ends.replace(tzinfo=timezone.utc))
                + timedelta(seconds=ti._XREG_LEDGER_WAIT_S)).isoformat()
    outcome = await ti.ledger_record_outcome(transfer_id, ends)
    if outcome == "nothing_moved":
        return "failed", None
    if outcome != "arrived":
        return "wait", None
    if send:      # the events and balances its own answer would have brought; a failure here leaves the payment made
        try:
            agent = (await db.execute(select(Agent).where(Agent.did == send["payer"]))).scalar_one()
            headers = ti.prepare_teg_headers(await ti.get_teg_token_for_agent(agent.id, send["payer"]))
            async with httpx.AsyncClient(verify=ti.get_httpx_verify()) as client:
                await ti.record_two_phase_success(client, headers, agent, send["payer"], receiver, str(amount), message, send,
                                                  transfer_id, db)
        except Exception as e:  # noqa: BLE001
            await db.rollback()
            logger.error("[A2APay] the settled payment %s arrived, but what follows a transfer could not be done for %s: %s: %s",
                         token_id, transfer_id, type(e).__name__, e)
    return "paid", transfer_id


async def _settlement_outcome(token_id: str, token_hash: str, scope: str,
                              callers: Tuple[str, ...], *, bodies: Tuple[dict, ...]) -> Tuple[str, Optional[str]]:
    """§DOCSFIX D6-437 / CB-442: what became of a stale settling token's transfer, asked of the registry's idempotency
    store under the settlement's own key (routers/a2a_payment._settlement_key), on the one endpoint the settlement used
    (`scope`, routers/a2a_payment._settlement_scope); read, never claimed. A record under the same key on the other
    endpoint is not this settlement's, nor one kept for a caller who is not the payer's side (`callers`,
    _settlement_callers; D6-777), nor one of another request than the settlement's own (`bodies`,
    routers/a2a_payment._settlement_record_bodies): the payer holds the plain token, so it can derive the key and keep
    a transfer of its own under it, and such a record is read as no record at all.

      ("paid", tx)      the transfer endpoint kept a success: the payment was made, tx names it
      ("failed", None)  it kept a failure, or holds nothing under the key: nothing ran, or the endpoint gave the key
                        back because nothing moved (a token settled without a key reads the same); a record of another
                        request under the key reads the same (the settlement's own transfer under the key, as the same
                        caller, is refused as a different request, so it moved nothing)
      ("wait", None)    a transfer under the key is still claimed (running, or it ended without an answer, so nobody
                        can say), or the store could not be read: the token stays settling
      ("ask", error)    V0689 89-NE: it kept a failure that does not prove that nothing moved (payout_outcome.not_known): the kept
                        error, for the ledger to be asked (_ask_the_ledger)
    """
    from ..routers.a2a_payment import _settlement_key
    from ..services.payout_outcome import PAID, classify_stored, not_known, stored_answer
    key = _settlement_key(token_id, token_hash)
    if not (os.environ.get("REDIS_URL") or "").strip():
        return "failed", None   # no store on this registry: the transfer endpoints keep nothing under any key
    # §DOCSFIX review: a Redis that cannot be reached right now (leader.get_redis answers None during an outage, too)
    # is a store that could not be read, never a store that holds nothing: the durable copy answers when it can, and
    # the token waits for the next sweep when it cannot
    # the settlement key carries a digest only the token's parties can derive: a record kept before records were the
    # caller's (D6-777) is read as it was written (unscoped_reads)
    # 90-HS: while the send is out (services/open_transfers) nobody may call the payment failed: the sweep of those ends it and
    # writes the answer under the key, which is read here afterwards
    from ..services import open_transfers
    from ..services.idempotency.cache import _durable_key
    try:
        if await open_transfers.any_under_keys(scope, [_durable_key(key, caller) for caller in callers]):
            return "wait", None
    except Exception as e:  # noqa: BLE001  a list that cannot be read is no answer: the next round
        logger.warning("[A2APay] whether the send of %s is still out could not be read: %s", token_id, type(e).__name__)
        return "wait", None
    state, rec = await stored_answer(key, scopes=(scope,), callers=callers, unscoped_reads=True, bodies=bodies)
    if state in ("none", "unknown"):
        durable_state, durable_rec = await _durable_record(key, scope, callers, bodies)
        if durable_state != "none" or state == "none":
            state, rec = durable_state, durable_rec
    if state == "stored":
        out = classify_stored(rec)
        return ("paid", out.tx or None) if out.kind == PAID else ("failed", None)
    if state == "held" and not_known(int((rec or {}).get("status_code") or 0), (rec or {}).get("detail") or ""):
        return "ask", rec
    if state in ("held", "none"):
        return "failed", None
    return "wait", None


def _tell_expired(unused_rows, consumed_rows) -> None:
    """V0652 (af): a2a.payment_expired, after the commit, one notice per agent (a burst of expiries is one line).
    The payer of an authorization nobody used: its units were never held, nothing was charged. And for one the payee
    had verified (it did the work) but nobody settled: the payer, and the payee, whose work went unpaid."""
    from collections import Counter
    try:
        import asyncio as _aio
        from agentvault_registry.background_tasks.push_notify import notify_agent_owners
        for did, n in Counter(r[0] for r in unused_rows if r[0]).items():
            _aio.create_task(notify_agent_owners(
                "a2a.payment_expired", [did], title="A payment authorization expired unused",
                message=(f"{n} payment authorization{'s' if n != 1 else ''} your agent {did} gave expired unused; "
                         "nothing was charged."), tags="hourglass", click="/ui#/a2a-payments"))
        for did, n in Counter(r[0] for r in consumed_rows if r[0]).items():
            _aio.create_task(notify_agent_owners(
                "a2a.payment_expired", [did], title="A payment authorization expired before it was settled",
                message=(f"{n} authorization{'s' if n != 1 else ''} your agent {did} gave expired before settlement "
                         "after the work was taken up; nothing was charged."), tags="hourglass", click="/ui#/a2a-payments"))
        for did, n in Counter(r[1] for r in consumed_rows if r[1]).items():
            _aio.create_task(notify_agent_owners(
                "a2a.payment_expired", [did], title="Work went unpaid: its authorization expired",
                message=(f"{n} payment{'s' if n != 1 else ''} your agent {did} took up expired before {'they were' if n != 1 else 'it was'} "
                         "settled, so the work was not paid."), tags="hourglass", click="/ui#/a2a-payments"))
    except Exception:  # noqa: BLE001 — a notice never blocks the sweep
        logger.debug("[A2APay] expiry notices skipped", exc_info=True)


async def _send_payee_notices() -> None:
    """92-CN point 7: in a session of its own, so that a peer that answers badly never touches the sweep's."""
    try:
        async with async_session_factory() as db:
            await payee_notice.send_due(db)
    except Exception:  # noqa: BLE001: a notice; the next sweep tries again
        logger.warning("[A2APay] the notices for payees on other registries were not sent", exc_info=True)


HELD_WINDOW = timedelta(seconds=180)      # three sweeps: a kept token never lapses between two of them
KEEP_PAGE = 500
KEEP_PAGES = 20


class Kept(NamedTuple):
    """What the keeper did: `n` tokens kept or given their hour; `checked_to`, when its pages ran out before the tokens
    due did, the end of the last token it read (a token due at or after it was not asked about, and must not lapse
    this sweep); None when it read every token due."""
    n: int
    checked_to: Optional[datetime] = None


async def _keep_held_tokens(db: AsyncSession, now: datetime) -> Kept:
    """V0683 83-FE: a live token (authorized, or verified and not yet settled) whose payer's account a hold placed in
    enforce binds is not expired: the TEG refuses its settle while the hold stands (423; the token goes back,
    routers/a2a_payment._put_back_held). While such a hold binds, each sweep that finds the token near its end moves the
    end on to an hour (the longest a token may live) from the sweep; once the hold has ended, here and at the TEG, a
    token from before that end lives until an hour after it, so its payer has that hour to settle it again. Holds of
    every source count, whatever this registry's switch says now (the TEG keeps a hold placed in enforce until its
    release lands). Asked quietly, soonest end first, in pages; returns the tokens kept or given their hour, and how far
    the pages reached when they ran out (Kept.checked_to: the sweep then lapses only tokens due before it). Raises when
    the holds cannot be read (the sweep then expires nothing). A payer whose purse cannot be read keeps its tokens to
    the next sweeps (HELD_WINDOW from this one, not an hour: it may be held, or free), and the others are asked on."""
    from ..services import funds_hold
    from ..routers.a2a_payment import MAX_TTL_SECONDS
    life = timedelta(seconds=MAX_TTL_SECONDS)
    binding, ended = await funds_hold.kept_payers(db, now - life)
    if not binding and not ended:
        return Kept(0)
    live = [A2APaymentStatus.AUTHORIZED.value, A2APaymentStatus.CONSUMED.value]
    T = A2APaymentAuthorization
    upto = now + (life if ended else HELD_WINDOW)
    purses: dict = {}
    keep: list = []
    spare: list = []        # tokens of payers whose purse could not be read: to the next sweeps only
    extend: dict = {}       # the new end -> the tokens given it
    after = None
    checked_to: Optional[datetime] = None
    unreadable = 0
    for page_no in range(KEEP_PAGES):
        q = select(T.id, T.caller_did, T.created_at, T.expires_at).where(T.status.in_(live)).where(T.expires_at < upto)
        if after is not None:
            q = q.where(or_(T.expires_at > after[0], and_(T.expires_at == after[0], T.id > after[1])))
        rows = (await db.execute(q.order_by(T.expires_at, T.id).limit(KEEP_PAGE))).all()
        for tid, caller, created, ends in rows:
            if caller not in purses:
                try:
                    async with db.begin_nested():       # a failed read leaves the sweep's transaction usable
                        purses[caller] = await funds_hold.purse_of(db, caller)
                except Exception:  # noqa: BLE001
                    purses[caller] = None
                    unreadable += 1
            purse = purses[caller]
            if purse is None:
                if ends < now + HELD_WINDOW:
                    spare.append(tid)
            elif purse in binding:
                if ends < now + HELD_WINDOW:
                    keep.append(tid)
            elif purse in ended:
                until = ended[purse] + life
                if (created is None or created < ended[purse]) and ends < until:
                    extend.setdefault(until, []).append(tid)
        if len(rows) < KEEP_PAGE:
            break
        after = (rows[-1][3], rows[-1][0])
        if page_no == KEEP_PAGES - 1:
            checked_to = after[0]
    if checked_to is not None:
        logger.warning("[A2APay] the keeper read %d tokens due before %s and stopped: those due from %s on are asked "
                       "about next sweep, and none of them lapses before", KEEP_PAGES * KEEP_PAGE, upto.isoformat(),
                       checked_to.isoformat())
    if unreadable:
        logger.error("[A2APay] the purses of %d payer(s) could not be read: their tokens are kept to the next sweeps "
                     "(%d s), no longer", unreadable, int(HELD_WINDOW.total_seconds()))
    n = 0
    if keep:
        n += (await db.execute(update(T).where(T.id.in_(keep)).where(T.status.in_(live))
                               .values(expires_at=now + life))).rowcount or 0
    if spare:                # counted in the error above, not as kept for a hold
        await db.execute(update(T).where(T.id.in_(spare)).where(T.status.in_(live))
                         .where(T.expires_at < now + HELD_WINDOW).values(expires_at=now + HELD_WINDOW))
    for until, ids in extend.items():
        n += (await db.execute(update(T).where(T.id.in_(ids)).where(T.status.in_(live)).where(T.expires_at < until)
                               .values(expires_at=until))).rowcount or 0
    if keep or spare or extend:
        await db.commit()
    if n:
        logger.info("[A2APay] %d token(s) kept past their lifetime: their payers' funds are held, or were until less "
                    "than an hour ago", n)
    return Kept(n, checked_to)


STOPPED_SLACK = timedelta(seconds=300)   # a stopped payer's token is moved on once it has less than its full life minus this


async def _keep_stopped_tokens(db: AsyncSession, now: datetime) -> Optional[datetime]:
    """89-LH: a verified token waits while its payer (or the wallet it spends from) is stopped instead of expiring, and ends,
    with the reason named, when the payer is revoked for good. While the stop stands its end is moved on, so that once it is
    lifted the payer has nearly a token's whole life to settle it. A token nobody verified is still a promise and expires as
    any does. Returns how far the pages reached when they ran out (a token due at or after it was not asked about and must
    not lapse), else None."""
    from ..services import a2a_cross_root as _xr
    from ..services import funds_hold
    from ..services.promise_stop import payer_states
    from ..routers.a2a_payment import MAX_TTL_SECONDS
    T = A2APaymentAuthorization
    life = timedelta(seconds=MAX_TTL_SECONDS)
    consumed = A2APaymentStatus.CONSUMED.value
    states: dict = {}
    keep: list = []
    spare: list = []        # tokens of payers that could not be read: to the next sweeps only
    gone: list = []
    after = None
    checked_to: Optional[datetime] = None
    for page_no in range(KEEP_PAGES):
        q = select(T.id, T.caller_did, T.target_agent_did, T.expires_at).where(T.status == consumed).where(
            T.expires_at < now + life - STOPPED_SLACK)
        if after is not None:
            q = q.where(or_(T.expires_at > after[0], and_(T.expires_at == after[0], T.id > after[1])))
        rows = (await db.execute(q.order_by(T.expires_at, T.id).limit(KEEP_PAGE))).all()
        for tid, caller, target, ends in rows:
            if caller not in states:
                try:
                    async with db.begin_nested():
                        purse = await funds_hold.purse_of(db, caller)
                        found = set((await payer_states(db, [caller, purse])).values())
                    states[caller] = "gone" if "gone" in found else ("stopped" if "stopped" in found else "live")
                except Exception:  # noqa: BLE001
                    logger.error("[A2APay] the payer of a verified token could not be read: its tokens are kept to the "
                                 "next sweeps", exc_info=True)
                    states[caller] = "unreadable"
            if states[caller] == "gone":
                gone.append((tid, caller, target))
            elif states[caller] == "stopped":
                keep.append(tid)
            elif states[caller] == "unreadable":
                spare.append(tid)
        if len(rows) < KEEP_PAGE:
            break
        after = (rows[-1][3], rows[-1][0])
        if page_no == KEEP_PAGES - 1:
            checked_to = after[0]
    if keep:
        await db.execute(update(T).where(T.id.in_(keep)).where(T.status == consumed).values(expires_at=now + life))
    if spare:
        await db.execute(update(T).where(T.id.in_(spare)).where(T.status == consumed)
                         .where(T.expires_at < now + HELD_WINDOW).values(expires_at=now + HELD_WINDOW))
    ended = []
    for tid, caller, target in gone:
        res = await db.execute(update(T).where(T.id == tid).where(T.status == consumed)
                               .values(status=A2APaymentStatus.FAILED.value, end_reason="payer_revoked"))
        if res.rowcount:
            ended.append((tid, caller, target))
            auth = await db.get(T, tid)
            await payee_notice.write(db, [(tid, target, auth.amount, auth.currency)], payee_notice.PAYER_REVOKED)
            if _xr.crosses(auth):     # V0686 86-TX: the room the payee's ledger kept for it is given back
                await _xr.given_up(db, tid)
    if keep or spare or ended:
        await db.commit()
    if ended:
        _tell_payer_revoked(ended)
    return checked_to


def _tell_payer_revoked(rows) -> None:
    """One notice per agent: a payment that ended because its payer is revoked for good."""
    from collections import Counter
    try:
        import asyncio as _aio
        from agentvault_registry.background_tasks.push_notify import notify_agent_owners
        for did, n in Counter(r[2] for r in rows if r[2]).items():
            _aio.create_task(notify_agent_owners(
                "a2a.payment_expired", [did], title="Work went unpaid: the payer was revoked",
                message=(f"{n} payment{'s' if n != 1 else ''} your agent {did} took up ended because the payer is revoked; "
                         "nothing was charged."), tags="warning", click="/ui#/a2a-payments"))
    except Exception:  # noqa: BLE001 - a notice never blocks the sweep
        logger.debug("[A2APay] revoked-payer notices skipped", exc_info=True)


async def _expire_stale_tokens():
    """Find and expire tokens past their TTL + recover stale settlements."""
    try:
        async with async_session_factory() as db:
            now = datetime.now(timezone.utc)
            # V0683 83-FE: a token a hold keeps must not lapse because the holds could not be read: then no token
            # expires this sweep (the next sweep asks again); the recovery of stale settlements below still runs
            lapse_before = now
            from ..services import a2a_cross_root as _xr
            try:
                await _xr.keep_while_off(db, now)   # V0686 86-TX: a verified payment waits while its switch is off
                kept = await _keep_held_tokens(db, now)
                if kept.checked_to is not None and kept.checked_to < lapse_before:
                    lapse_before = kept.checked_to      # V0683 83-FE: a token the keeper did not reach does not lapse
                reached = await _keep_stopped_tokens(db, now)   # 89-LH: a verified token waits while its payer is stopped
                if reached is not None and reached < lapse_before:
                    lapse_before = reached
            except Exception:  # noqa: BLE001
                await db.rollback()
                lapse_before = datetime(1970, 1, 1, tzinfo=timezone.utc)
                logger.error("[A2APay] the held tokens could not be read: no token expires this sweep", exc_info=True)

            # V0691 91-PC: claimed payments of stopped, held or revoked payers first; then delivered work whose promise ran out under
            # a permission is claimed, before the rest lapses
            claimed = 0
            try:
                await collect.keep_claimed(db, now)
                claimed = await collect.claim_delivered(db, now, lapse_before)
            except Exception:  # noqa: BLE001
                await db.rollback()
                lapse_before = datetime(1970, 1, 1, tzinfo=timezone.utc)     # what may be claimed does not lapse this sweep
                logger.error("[A2APay] the payments to be collected could not be worked on: no token expires this sweep", exc_info=True)

            # 1. Expire AUTHORIZED tokens past TTL
            result = await db.execute(
                update(A2APaymentAuthorization)
                .where(A2APaymentAuthorization.status == A2APaymentStatus.AUTHORIZED.value)
                .where(A2APaymentAuthorization.expires_at < lapse_before)
                .values(status=A2APaymentStatus.EXPIRED.value)
                # V0652 (af): who to tell (each row changes status once, so each is told once)
                .returning(A2APaymentAuthorization.caller_did, A2APaymentAuthorization.target_agent_did)
            )
            unused_rows = result.all()
            expired = len(unused_rows)

            # 1b. Expire CONSUMED-but-never-settled tokens past TTL. A CONSUMED token
            # (service verified + did the work) whose TTL lapsed without settlement is an
            # expired authorization — the payment window closed. NO funds were ever
            # reserved (authorize only CHECKS balance; settlement is a fresh transfer that
            # never ran), so this is Δ-NEUTRAL status hygiene. Without it these linger
            # forever (forensic finding a2a_consumed_unsettled). Mirrors AUTHORIZED→EXPIRED;
            # consumed_at stays set so "consumed-then-expired" remains auditable.
            lapses = [A2APaymentAuthorization.status == A2APaymentStatus.CONSUMED.value,
                      A2APaymentAuthorization.expires_at < lapse_before]
            if collect.collect_on():    # 91-PC: work said delivered under a permission is claimed, never lapsed (said as it was claiming)
                lapses.append(or_(A2APaymentAuthorization.delivered_at.is_(None), A2APaymentAuthorization.collect_permit_id.is_(None),
                                  A2APaymentAuthorization.payee_home_root.is_not(None)))
            result_consumed = await db.execute(
                update(A2APaymentAuthorization)
                .where(*lapses)
                .values(status=A2APaymentStatus.EXPIRED.value)
                .returning(A2APaymentAuthorization.caller_did, A2APaymentAuthorization.target_agent_did,
                           A2APaymentAuthorization.id, A2APaymentAuthorization.amount, A2APaymentAuthorization.currency)
            )
            consumed_rows = result_consumed.all()
            expired_consumed = len(consumed_rows)
            # 92-CN point 7: a payee on another registry is told there; written with the lapse, so it is not lost
            await payee_notice.write(db, [(r[2], r[1], r[3], r[4]) for r in consumed_rows], payee_notice.EXPIRED)
            await db.commit()   # the store reads below hold no transaction open
            _tell_expired(unused_rows, consumed_rows)
            await _send_payee_notices()

            # 2. Recover stale SETTLING tokens (background task died)
            # D1 fix (2026-06-12): `consumed_at < cutoff` is NULL-blind — rows that
            # reached SETTLING without a consumed_at stamp never matched and sat stuck
            # forever (63 such rows found on registry-a, Apr–May 2026). Fall back to
            # created_at for the NULL case. Status-only write; no balances touched.
            # §DOCSFIX D6-437 / CB-442: this clock starts at verification, not at settlement, so a stale token's
            # transfer may have completed (or still be running): each one's outcome is asked of the idempotency store
            # under its settlement key before the token is called failed (_settlement_outcome). A completed transfer
            # settles the token; a running or unanswerable one leaves it settling.
            # §DOCSFIX D6-778: a token this sweep settles owes what the background settle's success owes (the count,
            # the payer's payment.settled notice, the contract's payment_transaction_id): a2a_payment._after_settled.
            stale_cutoff = now - timedelta(seconds=STALE_SETTLEMENT_TIMEOUT_SECONDS)
            stale = (await db.execute(
                select(A2APaymentAuthorization.id, A2APaymentAuthorization.token_hash,
                       A2APaymentAuthorization.target_agent_did, A2APaymentAuthorization.caller_did,
                       A2APaymentAuthorization.amount, A2APaymentAuthorization.task_id,
                       A2APaymentAuthorization.contract_id, A2APaymentAuthorization.payee_home_root,
                       A2APaymentAuthorization.settlement_tx_id, A2APaymentAuthorization.expires_at,
                       A2APaymentAuthorization.settling_at)
                .where(A2APaymentAuthorization.status == A2APaymentStatus.SETTLING.value)
                # V0691 91-PC: a payment collected a day later is not stale in its first second: the clock starts at the send
                .where(func.coalesce(A2APaymentAuthorization.settling_at, A2APaymentAuthorization.consumed_at,
                                     A2APaymentAuthorization.created_at) < stale_cutoff)
            )).all()
            await db.commit()
            from ..routers import a2a_payment as _a2a
            stale_recovered = stale_settled = stale_waiting = stale_back = 0
            for row in stale:
                (token_id, token_hash, target_did, caller_did, amount, task_id, contract_id, home_root, noted, ends_at,
                 sent_at) = row
                # the endpoint the settlement used: the payee's locality, decided as the settlement decides it
                local = await _a2a._is_local_agent(db, target_did)
                scope = _a2a._settlement_scope(local)
                callers = await _settlement_callers(db, caller_did)
                await db.commit()
                # the request the settlement sent under its key, rebuilt from the token's row: only its record counts
                bodies = tuple(_a2a._settlement_record_bodies(target_did, amount,
                                                              _a2a._settlement_message(token_id, task_id), local,
                                                              *([_xr.commitment(token_id)] if home_root else [])))
                outcome, tx_id = await _settlement_outcome(token_id, token_hash, scope, callers, bodies=bodies)
                if outcome == "ask" and home_root:      # V0686 86-TX: the reservation decides it, below
                    outcome, tx_id = "failed", None
                elif not home_root and (outcome == "ask" or (noted and outcome == "failed" and tx_id is None)):
                    outcome, tx_id = await _ask_the_ledger(db, token_id, tx_id if outcome == "ask" else None, noted, payer=caller_did,
                                                           receiver=target_did, amount=amount,
                                                           message=_a2a._settlement_message(token_id, task_id),
                                                           token_ends=sent_at or ends_at)   # 91-PC: from the send where it is kept
                if outcome == "wait" and home_root and await _xr.never_ran(   # V0686 86-TX: stopped before its swap began
                        db, token_id, scope=scope, key=_a2a._settlement_key(token_id, token_hash), callers=callers, bodies=bodies):
                    outcome = "failed"
                if outcome == "wait":
                    stale_waiting += 1
                    continue
                if home_root:   # V0686 86-TX: its reservation says what became of it
                    became = await _xr.after_attempt(db, token_id, paid=outcome == "paid", tx_id=tx_id, since=stale_cutoff)
                    stale_settled += became == _xr.SETTLED_
                    stale_waiting += became == _xr.WAITS
                    stale_back += became == _xr.BACK
                    continue
                if outcome != "paid":      # V0691 91-PC: nothing moved: a payment that is collected goes back, however old the send
                    back = await collect.put_back(db, token_id, now, sent_at)
                    if back is not None:
                        await db.commit()
                        _state, refused_meanwhile, was = back
                        if refused_meanwhile:
                            await collect.tell_refused(was)
                        stale_recovered += 1
                        continue
                values = ({"status": A2APaymentStatus.SETTLED.value, "settlement_tx_id": tx_id, "settled_at": now, "end_reason": None}
                          if outcome == "paid" else {"status": A2APaymentStatus.FAILED.value, "settlement_tx_id": None})
                result2 = await db.execute(
                    update(A2APaymentAuthorization)
                    .where(A2APaymentAuthorization.id == token_id)
                    .where(A2APaymentAuthorization.status == A2APaymentStatus.SETTLING.value)
                    # the send that was looked at, not one started since
                    .where(A2APaymentAuthorization.settling_at == sent_at if sent_at is not None
                           else A2APaymentAuthorization.settling_at.is_(None))
                    .values(**values)
                    .execution_options(synchronize_session=False)
                )
                await db.commit()
                if result2.rowcount and outcome == "paid":
                    stale_settled += 1
                    # the row now reads SETTLED, written here: only the writer of that row runs the follow-ups (a
                    # background settle that finishes later finds the token settled and skips them)
                    settled = types.SimpleNamespace(id=token_id, caller_did=caller_did, target_agent_did=target_did,
                                                    amount=amount, status=A2APaymentStatus.SETTLED.value,
                                                    task_id=task_id)
                    await _a2a._after_settled(db, settled, tx_id, contract_id)
                elif result2.rowcount:
                    stale_recovered += 1
            try:
                await _xr.reconcile(db)
            except Exception as e:  # noqa: BLE001  the next sweep brings them together
                await db.rollback()
                logger.error("[A2APay] the payments to another network could not be brought together with their "
                             "reservations: %s: %s", type(e).__name__, e, exc_info=True)

            paid = 0
            try:
                paid = await collect.pay_due(db, now)
            except Exception:  # noqa: BLE001  the next sweep pays what is due
                await db.rollback()
                logger.error("[A2APay] the claimed payments that are due could not be paid", exc_info=True)
            try:
                await collect.tell_refusals(db, now)    # 91-PD: in bundles, after the sweep's own work
            except Exception:  # noqa: BLE001  the next sweep tells them
                await db.rollback()
                logger.warning("[A2APay] the refusals could not be told", exc_info=True)

            if claimed or paid:
                logger.info(f"[A2APay] Collect: {claimed} newly claimed, {paid} claimed payment(s) sent")
            if expired or expired_consumed or stale_recovered or stale_settled or stale_waiting or stale_back:
                logger.info(f"[A2APay] Sweep: {expired} authorized-expired, {expired_consumed} consumed-expired, "
                            f"{stale_recovered} stale settlements failed, {stale_settled} settled by their kept "
                            f"transfer, {stale_waiting} still waiting on their transfer, {stale_back} back to their payer")
            else:
                logger.debug("[A2APay] Expiry sweep completed (no changes)")
    except Exception as e:
        # §VITALS: re-raised so the cycle stamps `error`. The loop still catches and
        # continues, so behaviour is unchanged — a failed sweep just stops looking
        # identical to a sweep with nothing to do.
        logger.error(f"[A2APay] Expiry worker error: {e}")
        raise


async def a2a_payment_expiry_loop():
    """Background loop — runs every 60 seconds with leader election."""
    from .leader import try_acquire_leadership
    global _running
    _running = True
    logger.info("[A2APay] Payment expiry worker started (60s cycle)")
    from . import vitals as _vitals
    from ..services import asleep
    await _vitals.register("a2a_payment_expiry", module=__name__,
                           pattern="hand-rolled", interval_sec=60, enabled=True)
    while _running:
        try:
            # V0691 91-SC: first the time the network was off; while that cannot be told, nothing expires
            if await asleep.awake() and await try_acquire_leadership("a2a_payment_expiry"):
                async with _vitals.cycle("a2a_payment_expiry"):
                    await _expire_stale_tokens()
        except Exception as e:
            logger.error(f"[A2APay] Expiry cycle error: {e}")
        await asyncio.sleep(60)


def stop_a2a_payment_expiry():
    global _running
    _running = False
