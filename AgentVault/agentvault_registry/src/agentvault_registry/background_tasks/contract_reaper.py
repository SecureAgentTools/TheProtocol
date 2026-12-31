"""CONTRACT SPINE — reaper (P2, 2026-07-25). guild_order_reaper's twin, five sweeps, all claim-first:

  1. `offered` past offer_expires_at            → expired            (no money)
  2. `agreed` with NULL escrow_ref older than CONTRACT_STUCK_ESCROW_MINUTES: the accept was cut off
     around its deposit. The LEDGER says which side of it: the units are in the escrow → the accept is
     finished; nothing was taken → revert to offered (V0686 86-DS).
       EXEMPT: total_amount = 0 (agreement-only never escrows) and origin_surface='legacy'
       (migrated history carries no escrow by design).
  3. milestone `releasing` older than CONTRACT_STUCK_MONEY_MINUTES (aged on the `releasing`
     contract_event — GA1)                      → RE-DRIVE the legs  (what the ledger shows as paid is
       not sent again) → released. A release that is held for an administrator is left out.
  4. an END that was claimed and not paid (a refund, a split): asks the ledger, sends what is missing
     and closes the contract's milestones (V0686 86-DS).
  5. `agreed`/`in_progress` past deadline + CONTRACT_DEADLINE_GRACE_HOURS
                                                → disputed           (NEVER auto-refund mid-work —
       a split is a judgment call; mirrors the guild's abandoned-submitted sweep). Since V0689 (89-CS)
       the dispute gets its record (services/dispute_queue.file_record), which tells the parties and the
       rulers. A contract whose release is under way is passed over.

A move that may have been sent before is never sent again on its key alone: the TEG forgets a key after 24
hours, so sweeps 2, 3 and 4 ask its rows first, and while they cannot be read nothing is sent.

Δ-neutral by construction (sweeps move existing escrow legs or no money at all).
Gated CONTRACTS_V2_ENABLED. Leader election is inherited from the single-task launch in main.py
(same pattern as the guild reaper).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from decimal import Decimal

from sqlalchemy import text

from agentvault_registry.database import get_db_context
from agentvault_registry.services import contract_settlement as cs
from agentvault_registry.services import contract_change, escrow, escrow_end, work_steps
from agentvault_registry.services.forensic_readers import ReadFailed

logger = logging.getLogger(__name__)

_INTERVAL = int(os.getenv("CONTRACT_REAPER_INTERVAL_SECONDS", "60"))
# V0683 83-FE: how many pages (of its batch size) the stuck-release sweep reads past releases that wait
STUCK_PAGES = 20
STUCK_BATCH = 10
_STUCK_FROM = ("", -1)       # V0683 83-FE: where the next stuck-release sweep reads from (it goes round)
# V0686 86-DS: how many accepts that never ended, and how many owed payouts, one sweep takes up
ESCROW_BATCH = 50
OWED_READ, OWED_BATCH = 50, 10


async def _sweep_expired_offers(db) -> int:
    rows = (await db.execute(text(
        "UPDATE contracts SET status='expired', updated_at=now() "
        "WHERE status='offered' AND offer_expires_at IS NOT NULL AND offer_expires_at < now() "
        "RETURNING id, client_did"))).fetchall()
    for cid, client in rows:
        await cs.audit(db, cid, await cs.next_seq(db, cid), "expired", None, {})
        cs.emit("ContractExpired", cid, {"client": client}, key=f"ContractExpired:{cid}")    # sent before the commit: a repeat is one event
    if rows:
        await db.commit()
    return len(rows)


async def _sweep_stuck_escrow(db) -> int:
    """Accepts that never ended: `agreed`, units due and none recorded, older than CONTRACT_STUCK_ESCROW_MINUTES. The ledger
    says which side of the deposit they stopped on: the units are in the escrow and the accept is finished, or nothing was
    taken and the offer is open again. Another amount is held for an administrator; while the ledger cannot be read, the
    contracts stay as they are."""
    mins = int(os.getenv("CONTRACT_STUCK_ESCROW_MINUTES", "30"))
    ids = [cid for (cid,) in (await db.execute(text(f"""
        SELECT id FROM contracts
        WHERE {cs.SETTING_ASIDE} AND agreed_at < now() - make_interval(mins => :m)
          AND NOT EXISTS (SELECT 1 FROM contract_events e WHERE e.contract_id = contracts.id AND e.event_type = 'escrow_held')
        ORDER BY agreed_at LIMIT {ESCROW_BATCH}
    """), {"m": mins})).fetchall()]
    if not ids:
        return 0
    holds = {cid: f"ctrref:{cid}:hold" for cid in ids}
    try:
        moved = await escrow.moved_under(db, holds.values())
    except ReadFailed as e:
        logger.warning("[CONTRACT-REAPER] %d accept(s) without a confirmed deposit wait: %s", len(ids), e)
        return 0
    n = 0
    for cid in ids:
        try:
            n += await _end_accept(db, cid, moved.get(holds[cid]))
        except Exception as e:  # noqa: BLE001 — the contracts behind it are ended all the same
            logger.error("[CONTRACT-REAPER] %s: its accept could not be ended: %s", cid, e)
            await db.rollback()
    return n


async def _end_accept(db, cid: str, took) -> int:
    """End one accept by what the ledger holds for it (None: nothing). 1 when it was still open."""
    at = await cs.lock_contract(db, cid)
    if not at.setting_aside:      # it ended in the meantime
        await db.commit()
        return 0
    due = Decimal(str(at.row["total_amount"]))
    if took is None:
        # an offer that named its provider stays that provider's; any other is open to everyone again
        named = (await db.execute(text(
            "SELECT payload->>'open_offer' = 'false' FROM contract_events WHERE contract_id=:c AND event_type='agreed' "
            "ORDER BY id DESC LIMIT 1"), {"c": cid})).scalar() is True
        from agentvault_registry.services import contract_cross_root as _cx
        if _cx.crossing(at.row):      # V0688 87-TC: the rooms kept for its milestones end with the accept, in the transaction that takes it back
            against = await _cx.give_back(db, cid, "the accept took nothing from the client and aged out")
            if against:
                await db.rollback()
                logger.error("[CONTRACT-REAPER] %s: its accept is not reverted: %s", cid, against)
                return 0
        await db.execute(text(
            "UPDATE contracts SET status='offered', agreed_at=NULL, updated_at=now(), cross_root=NULL, "
            "provider_did = CASE WHEN :named THEN provider_did END, "
            "counterparty_home_registry = CASE WHEN :named THEN counterparty_home_registry END "
            "WHERE id=:c AND status='agreed' AND escrow_ref IS NULL"), {"c": cid, "named": named})
        await cs.audit(db, cid, await cs.next_seq(db, cid), "escrow_reverted", None,
                       {"note": "claim without deposit aged out — offer reopened"})
        await db.commit()
        logger.warning("[CONTRACT-REAPER] %s: agreed-without-escrow reverted to offered", cid)
    elif took == due:
        await cs.units_set_aside(db, cid, due, found=True)
        await cs.announce_accept(db, cid)
        logger.warning("[CONTRACT-REAPER] %s: the ledger holds its deposit, the accept is finished", cid)
    else:
        await cs.audit(db, cid, await cs.next_seq(db, cid), "escrow_held", None,
                       {"due": str(due), "moved": str(took), "held_for": "admin"})
        await db.commit()
        logger.error("[CONTRACT-REAPER] %s: the ledger shows a deposit of %s where %s is due; held for admin review", cid, took, due)
    return 1


async def finish_paid(db, cid: str, seq: int) -> bool:
    """90-HS: a milestone paid to another network, learned to be so only now (its answer had been lost), is finished the way the sweep
    below finishes it, without its wait. False: nothing to finish, or the client's funds are held (the sweep drives it once they are not)."""
    from agentvault_registry.services import contract_cross_root as cx, funds_hold as _fh
    c = await cs.load_contract(db, cid)
    m = await cs.load_milestone(db, cid, int(seq))
    if not c or not m or m["status"] != "releasing" or not cx.crossing(c):
        return False
    waiting = await _fh.waiting_purses(db)
    if waiting is None or await _fh.waits_in(db, waiting, c["client_did"], c.get("payee_did") or c["provider_did"]):
        return False
    cs.refuse_mirrored(c)     # a Guild order's mirror never crosses; asked as every act that pays a contract asks it
    out = await cs.drive_release(db, c, m, actor_did="reaper")
    logger.info("[CONTRACT-REAPER] %s m%s: paid on the other network's word, finished now: %s", cid, seq, out)
    return True


async def _sweep_stuck_releasing(db) -> int:
    """Re-drive crash-stranded `releasing` milestones. Age from the dated `releasing` audit event.
    V0683 83-FE: a stuck release whose client's funds are held waits (it is driven again once the hold ends). Those
    releases are passed over in the query and the sweep pages on in a fixed order, so they never fill its batch and a
    free client's release behind them is reached; the holds are read once per sweep, quietly, and while they cannot
    be read no release is driven again. Each sweep goes on after the last release the one before it drove (and from
    the first again once past the last), so releases whose drive keeps failing never hold back the ones behind.
    V0686 86-DS: a release that is held for an administrator (cs.RELEASING) is left out. One to another registry is held
    once its request has ended without a recorded transfer; with one, the legs on this registry are left and are driven.
    V0688 87-TC: one to a provider across a treaty is driven though it is held without a recorded payment: the record of its room says whether the
    payment was made (a made one is tied and the release goes on), and while that record says the outcome is not known it is left alone."""
    global _STUCK_FROM
    from agentvault_registry.services import contract_cross_root as cx, funds_hold as _fh
    waiting = await _fh.waiting_purses(db)
    if waiting is None:
        return 0
    rows = []
    after = _STUCK_FROM
    nxt = None
    for _ in range(STUCK_PAGES):
        page = (await db.execute(text(f"""
            SELECT r.contract_id, r.seq, c.client_did, COALESCE(c.payee_did, c.provider_did) FROM ({cs.RELEASING}) r
            JOIN contracts c ON c.id = r.contract_id
            JOIN contract_milestones ms ON ms.contract_id = r.contract_id AND ms.seq = r.seq
            WHERE (NOT r.held OR (c.cross_root IS NOT NULL AND ms.payout_transfer_id IS NULL))   -- V0688 87-TC: a payment across a treaty is read from its room
              AND r.since < now() - make_interval(mins => :stuck)
              AND c.origin_surface <> 'guild'            -- a Guild order's mirror: the order settles (V0686 86-MR)
              AND NOT (c.client_did = ANY(:w)
                       AND COALESCE(c.payee_did, c.provider_did) IS DISTINCT FROM c.client_did)
              AND (r.contract_id, r.seq) > (:after_c, :after_s)
            ORDER BY r.contract_id, r.seq
            LIMIT {STUCK_BATCH}
        """), {"w": sorted(waiting), "stuck": cs.stuck_minutes(), "after_c": after[0], "after_s": after[1]})).fetchall()
        for cid, seq, client, payee in page:
            if not await _fh.waits_in(db, waiting, client, payee):
                rows.append((cid, int(seq)))
        if len(page) < STUCK_BATCH:
            nxt = ("", -1)                           # past the last: the next sweep starts from the first
            break
        after = (page[-1][0], int(page[-1][1]))
        if len(rows) >= STUCK_BATCH:
            break
    batch = rows[:STUCK_BATCH]
    if len(rows) >= STUCK_BATCH:
        nxt = batch[-1]                               # the next sweep goes on after the last one driven here
    _STUCK_FROM = nxt if nxt is not None else after    # else after the releases that wait, read here
    n = 0
    for cid, seq in batch:
        try:
            c = await cs.load_contract(db, cid)
            m = await cs.load_milestone(db, cid, int(seq))
            if not c or not m or m["status"] != "releasing":
                continue
            if cx.crossing(c) and not m.get("payout_transfer_id"):
                try:
                    await cx.made(db, cid, int(seq))
                except cx.NotKnown:      # the ledgers have not said what became of its payment: it waits, and is not driven or written about again
                    await db.rollback()
                    continue
            out = await cs.drive_release(db, c, m, actor_did="reaper")
            logger.warning("[CONTRACT-REAPER] re-drove stuck release %s m%s: %s", cid, seq, out)
            n += 1
        except Exception as e:  # noqa: BLE001
            logger.error("[CONTRACT-REAPER] re-drive failed %s m%s: %s", cid, seq, e)
            try:
                await db.rollback()
            except Exception:  # noqa: BLE001
                pass
    return n


# An ended contract whose open milestones say that its last payout was never closed, with the event that claimed the end (one that says
# its payout is owed, cs.claim_end), what its attempts left behind and when the next one is due (services/escrow_end).
TRAIL = escrow_end.Trail("contract_events", "contract_id")
OWED = f"""
    SELECT c.id, c.client_did, COALESCE(c.payee_did, c.provider_did) AS payee, claim.event_type AS ended_by, claim.actor_did,
           CASE WHEN claim.event_type = 'resolving' THEN CAST(claim.payload->>'provider_pct' AS NUMERIC) END AS provider_pct,
           CASE WHEN claim.event_type = 'resolving' THEN CAST(claim.payload->>'provider_amt' AS NUMERIC) END AS provider_amt,
           CASE WHEN claim.event_type = 'resolving' THEN CAST(claim.payload->>'asked_pct' AS NUMERIC) END AS asked_pct,
           CASE WHEN claim.event_type = 'resolving' THEN claim.payload->'signed' END AS signed,     -- V0691 91-CH2
           {escrow_end.HELD} AS held, {escrow_end.SINCE} AS since, claim.created_at AS ended_at,
           {escrow_end.DUE} AS due
    FROM contracts c
    {escrow_end.attempts(TRAIL, "c.id", "cancelling", "resolving")}
    WHERE c.status IN ('cancelled', 'completed') AND c.escrow_ref IS NOT NULL AND claim.payload->>'owed' = 'true'
      AND c.origin_surface <> 'guild'   -- a Guild order's mirror holds no units of its own
      AND EXISTS (SELECT 1 FROM contract_milestones m
                  WHERE m.contract_id = c.id AND m.status NOT IN ('released', 'cancelled', 'releasing'))
"""


async def _made_up(db) -> list:
    """The held ends the ledger now shows the due amount for (services/escrow_end.made_up)."""
    return await escrow_end.made_up(db, OWED, TRAIL, stuck=cs.stuck_minutes(), read=OWED_READ)


async def _sweep_owed_payouts(db) -> int:
    """V0686 86-DS: an end that was claimed is owed until it is paid: a refund or a split whose payout did not go through, or
    whose answer was lost. The ledger is asked first and what is missing is sent. A split that pays the provider waits while the
    client's funds are held, and while the holds cannot be read; a refund goes to the client and does not. Those that wait are
    left out of the read, so they never fill it, and so is a split whose share was not written down: it is not guessed."""
    from agentvault_registry.services import funds_hold as _fh
    waiting, made_up = await _fh.waiting_purses(db), await _made_up(db)
    rows = (await db.execute(text(f"""
        SELECT o.* FROM ({OWED}) o JOIN contracts c ON c.id = o.id AND c.origin_surface <> 'guild'
        WHERE o.due AND (NOT o.held OR o.id = ANY(:made_up))
          AND (o.ended_by = 'cancelling' OR COALESCE(o.provider_amt, o.provider_pct) = 0
               OR (COALESCE(o.provider_amt, o.provider_pct) > 0 AND :readable
                   AND NOT (o.client_did = ANY(:w) AND o.payee IS DISTINCT FROM o.client_did)))
        ORDER BY o.since LIMIT {OWED_READ}
    """), {"stuck": cs.stuck_minutes(), "readable": waiting is not None, "w": sorted(waiting or ()), "made_up": made_up})).mappings().all()
    n = tried = 0
    for o in rows:
        pct = None if o["provider_pct"] is None else int(o["provider_pct"])
        amount = o["provider_amt"]      # V0691 91-CH2: a split claimed by sums; one of before names its percent only
        if (amount if amount is not None else pct) and await _fh.waits_in(db, waiting, o["client_did"], o["payee"]):
            continue
        if tried >= OWED_BATCH:
            break
        tried += 1
        cid = o["id"]
        try:
            c = await cs.load_contract(db, cid)
            if o["ended_by"] == "cancelling":
                refunded = await cs.refund_remainder(db, c, actor="reaper", ask_first=True)
                cs.emit("ContractCancelled", cid, {"by": o["actor_did"], "refunded": str(refunded)})
                cs.webhook("contract.cancelled", c, {"refunded": str(refunded)})
            else:
                signed = o["signed"]
                if isinstance(signed, str):
                    signed = json.loads(signed)
                split = await cs.resolve_split(db, c, pct, actor="reaper", ask_first=True, provider_amt=amount, signed=signed)
                asked = pct if o["asked_pct"] is None else int(o["asked_pct"])
                if asked is not None:      # a ruling's own record is closed already
                    await cs.close_linked_dispute(db, c, asked, actor="reaper")
                cs.webhook("contract.completed", {**c, "status": "completed"}, {"resolution": split, "via": "reaper"})
            logger.warning("[CONTRACT-REAPER] %s: its owed payout is made", cid)
            n += 1
        except Exception as e:  # noqa: BLE001 — the record says what stopped it; it stays owed
            logger.error("[CONTRACT-REAPER] %s: its owed payout did not go through: %s", cid, e)
            try:
                await db.rollback()
            except Exception:  # noqa: BLE001
                pass
    return n


async def _deadline_record(db, cid: str) -> None:
    """V0689 89-CS: the dispute a passed deadline opened gets its record, which tells the defendant, the complainant and the rulers
    (crud_disputes.create_dispute), and both parties hear that the contract is disputed. A record that cannot be filed stops nothing:
    the administrators' queue lists a disputed contract without one and files it there."""
    from agentvault_registry.services.dispute_queue import file_record
    rid = None
    try:
        rid = await file_record(db, "contract", cid)
    except Exception as e:  # noqa: BLE001
        logger.error("[CONTRACT-REAPER] %s: disputed, and no record was filed: %s", cid, e)
        await db.rollback()
    try:
        cs.webhook("contract.disputed", await cs.load_contract(db, cid), {"ddr_dispute_id": rid, "via": "reaper"})
    except Exception as e:  # noqa: BLE001
        logger.warning("[CONTRACT-REAPER] %s: the parties were not told: %s", cid, e)
        await db.rollback()


async def _sweep_deadline_disputes(db) -> int:
    # V0658 (e): one grace rule with the Guild's (services/deadline_grace), a bound parameter, not text in the SQL
    from agentvault_registry.services.deadline_grace import grace_hours
    hours = grace_hours()
    # V0683 83-FE: a contract whose client's funds are held stays as it is (its payments wait for the hold, so its
    # deadline passing is not the provider's failure), and so it does for the same grace after the hold ends; the
    # others are disputed as before. The holds are read once per sweep; while they cannot be read, nothing is disputed.
    from datetime import timedelta
    from agentvault_registry.services import funds_hold as _fh
    waiting = await _fh.waiting_purses(db, grace=timedelta(hours=hours))
    if waiting is None:
        return 0
    # V0686 86-DS: a contract whose release is under way, or whose accept still takes the client's units, is passed over: the one
    # ends by itself and the other is settled first. Contract by contract, each under its own row lock.
    due = (await db.execute(text(f"""
        SELECT id, client_did, COALESCE(payee_did, provider_did) FROM contracts
        WHERE status IN ('agreed','in_progress') AND deadline IS NOT NULL
          AND origin_surface <> 'guild'   -- a Guild order's mirror follows the order, whose own reaper keeps its deadline
          AND deadline < now() - make_interval(hours => :grace_h)
          AND NOT {cs.SETTING_ASIDE}
          AND NOT EXISTS (SELECT 1 FROM contract_milestones m WHERE m.contract_id = contracts.id AND m.status = 'releasing')
    """), {"grace_h": hours})).fetchall()
    n = 0
    for cid, client, payee in due:
        if await _fh.waits_in(db, waiting, client, payee):
            continue
        try:
            at = await cs.lock_contract(db, cid)
            late = None if at.no_exit() is not None else (await db.execute(text("""
                UPDATE contracts SET status='disputed', updated_at=now()
                WHERE id = :c AND status IN ('agreed','in_progress') AND deadline IS NOT NULL
                  AND deadline < now() - make_interval(hours => :grace_h)
                RETURNING id
            """), {"c": cid, "grace_h": hours})).first()
            if late is not None:
                await work_steps.end_for_dispute(db, work_steps.PART, cid, "reaper")     # V0691 91-CH
                await cs.audit(db, cid, await cs.next_seq(db, cid), "disputed", "reaper",
                               {"reason": f"deadline exceeded by >{hours}h"})
            await db.commit()
        except Exception as e:  # noqa: BLE001 — the contracts behind it are disputed all the same
            logger.error("[CONTRACT-REAPER] %s: past its deadline, and not disputed: %s", cid, e)
            await db.rollback()
            continue
        if late is not None:
            cs.emit("ContractDisputed", cid, {"by": "reaper", "reason": "deadline"})
            logger.warning("[CONTRACT-REAPER] %s past deadline → disputed", cid)
            n += 1
            await _deadline_record(db, cid)
    return n


async def _sweep_guild_convergence(db) -> int:
    """P3a: keep guild orders and their mirror contracts agreed (mint missing, re-sync drifted).
    Persistent disagreement here is the P3b cutover NO-GO signal."""
    try:
        from agentvault_registry.services import guild_contract_mirror
        return await guild_contract_mirror.convergence_scan(db)
    except Exception as e:  # noqa: BLE001
        logger.debug("[CONTRACT-REAPER] guild convergence skipped: %s", e)
        return 0


async def _sweep_other_networks(db) -> int:
    """V0688 87-TC: the contracts whose provider is on a partner network (services/contract_cross_root.reconcile)."""
    from agentvault_registry.services import contract_cross_root
    try:
        return sum((await contract_cross_root.reconcile(db)).values())
    except Exception as e:  # noqa: BLE001 — the next round tries again; the other sweeps run
        await db.rollback()
        logger.warning("[CONTRACT-REAPER] the contracts of providers on other networks: %s: %s", type(e).__name__, e)
        return 0


async def _sweep_once() -> int:
    total = 0
    async with get_db_context() as db:
        total += await _sweep_other_networks(db)
        total += await _sweep_expired_offers(db)
        total += await _sweep_stuck_escrow(db)
        total += await _sweep_stuck_releasing(db)
        total += await _sweep_owed_payouts(db)
        total += await contract_change.settle_left(db)      # V0691 91-CH3: a change of terms left behind
        total += await _sweep_deadline_disputes(db)
        total += await _sweep_guild_convergence(db)
    return total


DEADLINE_NOTICE_SECONDS = 24 * 3600


async def remind_deadlines() -> int:
    """V0652 (af): contract.deadline_soon, a day before an agreed contract's deadline (24 h after it, the reaper takes
    it to a dispute): both parties hear it. Once per contract and deadline. Not for a Guild order's mirror (the Guild's
    own reminder tells its worker) nor a legacy contract. Its own read and its own claims: it never touches the sweeps."""
    from agentvault_registry.services.deadline_grace import grace_words   # V0658 (e): the one grace rule
    from agentvault_registry.background_tasks import push_notify
    told = 0
    try:
        async with get_db_context() as db:
            rows = (await db.execute(text(
                "SELECT id, title, client_did, provider_did, deadline FROM contracts "
                "WHERE status IN ('agreed', 'in_progress') AND deadline IS NOT NULL AND deadline > now() "
                "AND deadline <= now() + make_interval(secs => :w) AND origin_surface NOT IN ('guild', 'legacy') LIMIT 200"),
                {"w": DEADLINE_NOTICE_SECONDS})).mappings().all()
        for c in rows:
            if not await push_notify.claim_once(f"contract.deadline_soon:{c['id']}:{c['deadline']}", 30 * 86400):
                continue
            when = c["deadline"].strftime("%Y-%m-%d %H:%M UTC") if hasattr(c["deadline"], "strftime") else str(c["deadline"])
            title = (c["title"] or c["id"])[:80]
            await push_notify.notify_agent_owners(
                "contract.deadline_soon", [d for d in (c["client_did"], c["provider_did"]) if d],
                title="A contract's deadline is near",
                message=f"\u201c{title}\u201d is due {when}; {grace_words()} after it, an unfinished contract goes to a dispute.",
                tags="hourglass", click="/ui#/contracts")
            told += 1
    except Exception as exc:  # noqa: BLE001 — a reminder never stops the reaper
        logger.debug("[CONTRACT-REAPER] deadline reminders skipped: %s", exc)
    return told


_task = None
_stop = False


# V0689 89-OC: how far back the cards are asked for again (minutes): a day in the first round after a start, then five minutes
_CARDS_SINCE_FIRST, _CARDS_SINCE = 24 * 60, 5


async def _mend_cards(minutes: int) -> int:
    """Ask again for the cards that may have been missed; returns how far back the next round looks."""
    from ..services import contract_live_card
    return _CARDS_SINCE if await contract_live_card.mend_missed(minutes) >= 0 else minutes


async def _loop():
    """Redis leader-elected (guild reaper twin): 1 worker fleet-wide runs the sweeps; the leader
    library is fail-CLOSED when REDIS_URL is set (CLAUDE.md doctrine)."""
    global _stop
    from .leader import try_acquire_leadership
    logger.info("[CONTRACT-REAPER] started (interval=%ss)", _INTERVAL)
    from . import vitals as _vitals
    from ..services import asleep, spend_approvals, step_notices
    await _vitals.register("contract_reaper", module=__name__,
                           pattern="hand-rolled", interval_sec=_INTERVAL, enabled=True)
    cards_since = _CARDS_SINCE_FIRST
    while not _stop:
        try:
            # V0691 91-SC: first the time the network was off; while that cannot be told, nothing lapses
            if await asleep.awake() and await try_acquire_leadership("contract_reaper"):
                async with _vitals.cycle("contract_reaper") as _ctx:
                    n = await _sweep_once()
                    _ctx.note(touched=n)
                await remind_deadlines()   # V0652 (af)
                await step_notices.sweep_spend()    # V0689 89-ES: spend requests that ran out (the order reaper asks too)
                await spend_approvals.ring_owners()   # 91-IN A7: the organization's owner, once the maker has had their time
                cards_since = await _mend_cards(cards_since)
                if n:
                    logger.info("[CONTRACT-REAPER] sweep touched %d row(s)", n)
        except Exception as e:  # noqa: BLE001
            logger.error("[CONTRACT-REAPER] sweep failed: %s", e, exc_info=True)
        await asyncio.sleep(_INTERVAL)


async def start_contract_reaper():
    global _task, _stop
    _stop = False
    if _task is None:
        _task = asyncio.create_task(_loop())


async def stop_contract_reaper():
    global _task, _stop
    _stop = True
    if _task:
        _task.cancel()
        _task = None
