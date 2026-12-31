"""THE GUILD — order reaper (2026-07-07).

Leader-elected worker that returns the bounty of an OPEN order past its deadline that never got awarded to the poster (the escrow path).
An AWARDED order with no hand-in and no dispute lapses GUILD_LAPSE_DAYS (7) after its work deadline and its bounty goes back the same way:
a stalled worker is never paid by the clock. A hand-in the poster never answers becomes a dispute, which moves nothing. The other sweeps
finish what stopped half way and send what is still owed (refunds, splits, and what an award under the posted amount left over).
Δ-neutral (refund = zero-sum escrow leg). Gated GUILD_ENABLED.
"""
import asyncio
import json
import logging
import os
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import text

from agentvault_registry.database import AsyncSessionLocal
from agentvault_registry.services import guild_escrow

logger = logging.getLogger(__name__)
_task = None
_stop = False
_INTERVAL = int(os.getenv("GUILD_REAPER_INTERVAL_SECONDS", "60"))
DEFAULT_LAPSE_DAYS = 7
# V0683 83-FE: how many pages (of their batch size) the stuck and the abandoned sweeps read past orders that wait
STUCK_PAGES = 20
ABANDONED_PAGES = 20


def lapse_days() -> int:
    """Days after its work deadline an awarded order with no hand-in and no dispute lapses (V0669 T1). GUILD_LAPSE_DAYS, 7 by default; nonsense falls back to 7."""
    try:
        d = int(os.getenv("GUILD_LAPSE_DAYS", "") or DEFAULT_LAPSE_DAYS)
    except ValueError:
        return DEFAULT_LAPSE_DAYS
    return d if 1 <= d <= 90 else DEFAULT_LAPSE_DAYS


def lapse_words() -> str:
    n = lapse_days()
    return "a day" if n == 1 else f"{n} days"


def _card_follows(oid: str, seq, event_type: str) -> None:
    """V0659 (n): the order's room card follows the reaper's events as it follows the routes' (routers/guild._audit asks
    the same after each event it writes): an order the reaper expired, disputed, re-drove or reverted kept its card at its
    last state. Asked once the event is committed; best effort, never raises."""
    try:
        from agentvault_registry.services import guild_live_card
        guild_live_card.refresh_soon(oid, int(seq or 1), event_type)
    except Exception:  # noqa: BLE001 — the card is a display of the order; the event is written
        logger.debug("[GUILD-REAPER] the room card of %s was not asked for", oid, exc_info=True)
    from agentvault_registry.services import step_notices
    step_notices.order_event(oid, int(seq or 1), event_type)      # V0689 89-ES, as routers/guild._audit asks


async def _write_notices(db, oid: str, seq, event_type: str, payload: dict) -> None:
    """V0689 89-ES: as routers/guild._audit, for the events written here."""
    from ..services import step_outbox
    await step_outbox.write(db, oid, int(seq or 1), event_type, "reaper", payload)


async def _finish_unsent_stakes(db) -> int:
    """V0690: the collateral of a bid on another registry that was never sent (the row is still 'taking' after 10 minutes). The
    ledger is asked under the row's own names: a deposit that moved goes back, then the row is closed. No answer: next time."""
    rows = (await db.execute(text(
        "SELECT id, order_id, bidder_did, amount FROM guild_remote_stakes "
        "WHERE status = 'taking' AND created_at <= now() - interval '10 minutes' LIMIT 20"))).mappings().all()
    n = 0
    for r in rows:
        claimed = (await db.execute(text(
            "UPDATE guild_remote_stakes SET created_at = clock_timestamp() "
            "WHERE id = :i AND status = 'taking' AND created_at <= now() - interval '10 minutes' RETURNING id"), {"i": r["id"]})).first()
        await db.commit()
        if not claimed:
            continue
        try:
            amount = Decimal(str(r["amount"]))
            legs = {f"xfstake:{r['id']}": amount, f"xfstake_back:{r['id']}": amount}
            sent = {leg.split(":")[0] for leg in await guild_escrow.sent_before(db, r["order_id"], legs)}
            if "xfstake" in sent and "xfstake_back" not in sent:
                await guild_escrow.escrow_payout(db, r["bidder_did"], amount, r["order_id"], f"xfstake_back:{r['id']}")
            await db.execute(text(
                "UPDATE guild_remote_stakes SET status = 'released', resolved_at = now() WHERE id = :i AND status = 'taking'"),
                {"i": r["id"]})
            await db.commit()
            n += 1
        except Exception as e:  # noqa: BLE001
            await db.rollback()
            logger.warning("[GUILD-REAPER] the collateral of an unsent bid is not settled yet %s: %s", r["order_id"], e)
    return n


# 91-BD: a bidder's registry gives back by itself, after 14 days, a deposit its host never settled (below). The record here is closed a
# day later. Until then that registry is asked a few records at a time, each again only after a while.
_FAR_STAKE_CLOSE_DAYS = 15
_FAR_STAKE_AGAIN_MINUTES = 30
_FAR_STAKES_A_CYCLE = 5


async def _finish_returning_stakes(db) -> int:
    """91-BD: the collateral of a bid that ended and is not back yet (the ledger, or the bidder's registry, did not answer). What lies
    here goes first. What lies with a bidder's registry (`remote:`) follows, at most five a cycle, so that one that is not reached holds
    nothing up; a record older than 15 days is closed without asking, its registry has given the deposit back by itself."""
    from agentvault_registry.routers.guild import finish_returned_stake
    closed = await db.execute(text(
        "UPDATE guild_bids SET stake_status = 'released', stake_returning_at = NULL WHERE stake_status = 'returning' "
        "AND stake_escrow_ref LIKE 'remote:%' AND created_at <= now() - make_interval(days => :d)"), {"d": _FAR_STAKE_CLOSE_DAYS})
    await db.commit()
    n = getattr(closed, "rowcount", 0) or 0
    for which, minutes, most in (("COALESCE(stake_escrow_ref, '') NOT LIKE 'remote:%'", 2, 20),
                                 ("stake_escrow_ref LIKE 'remote:%'", _FAR_STAKE_AGAIN_MINUTES, _FAR_STAKES_A_CYCLE)):
        due = f"stake_status = 'returning' AND {which} AND stake_returning_at <= now() - make_interval(mins => :m)"
        rows = (await db.execute(text(f"SELECT id FROM guild_bids WHERE {due} ORDER BY stake_returning_at LIMIT :n"),
                                 {"m": minutes, "n": most})).mappings().all()      # oldest first: each takes its turn
        for r in rows:
            claimed = (await db.execute(text(
                f"UPDATE guild_bids SET stake_returning_at = clock_timestamp() WHERE id = :b AND {due} RETURNING id"),
                {"b": r["id"], "m": minutes})).first()
            await db.commit()
            if claimed and await finish_returned_stake(db, r["id"]) == "returned":
                n += 1
    return n


async def _finish_raises(db) -> int:
    """91-BD: a raise the request left behind: one on the way whose ledger answer was lost, or one that goes back and is not back yet.
    The ledger is asked after two minutes; what it holds is counted or sent back, and only after ten minutes with nothing under the
    deposit's name is the raise closed."""
    from agentvault_registry.routers.guild import _audit, _count_raise, _lock_order, _next_seq, finish_returned_raise
    from agentvault_registry.services import escrow as _rail
    due = "state IN ('sent', 'returning') AND COALESCE(checked_at, created_at) <= now() - interval '2 minutes'"
    rows = (await db.execute(text(f"SELECT order_id, raise_no, amount, state FROM guild_order_raises WHERE {due} LIMIT 20"))).mappings().all()
    n = 0
    for r in rows:
        key = {"o": r["order_id"], "n": r["raise_no"]}
        claimed = (await db.execute(text(
            f"UPDATE guild_order_raises SET checked_at = clock_timestamp() WHERE order_id=:o AND raise_no=:n AND {due} RETURNING state"), key)).first()
        await db.commit()
        if not claimed:
            continue
        try:
            if claimed[0] == "returning":
                n += int(await finish_returned_raise(db, r["order_id"], r["raise_no"], ask_first=True) == "returned")
                continue
            ref = f"guildref:{r['order_id']}:raise:{r['raise_no']}"
            moved = await _rail.moved_under(db, [ref])
            if ref in moved:
                if moved[ref] != Decimal(str(r["amount"])):
                    logger.error("[GUILD-REAPER] the ledger holds %s under %s, the raise says %s", moved[ref], ref, r["amount"])
                    continue
                n += int(await _count_raise(db, r["order_id"], r["raise_no"]) in ("counted", "returned"))
                continue
            closed = (await db.execute(text(
                "UPDATE guild_order_raises SET state='closed', why='the ledger has no such deposit', resolved_at=now() "
                "WHERE order_id=:o AND raise_no=:n AND state='sent' AND created_at <= now() - interval '10 minutes' RETURNING order_id"),
                key)).first()
            if closed:
                await _lock_order(db, r["order_id"])
                await _audit(db, r["order_id"], await _next_seq(db, r["order_id"]), "raise_ended", "reaper",
                             {"added": str(r["amount"]), "why": "not_taken", "back": False})
                n += 1
            await db.commit()
        except Exception as e:  # noqa: BLE001 - it is asked again
            await db.rollback()
            logger.warning("[GUILD-REAPER] the raise of %s is not settled yet: %s: %s", r["order_id"], type(e).__name__, e)
    return n


async def _settle_remote_asks(db) -> int:
    """91-BD: a request to another registry about a bid that had no answer: its host is asked whether the bid stands."""
    from agentvault_registry.routers.guild import settle_remote_ask
    from agentvault_registry.services import guild_remote_work
    n = 0
    for ask in await guild_remote_work.asks_due(db):
        try:
            n += int(await settle_remote_ask(db, ask))
        except Exception as e:  # noqa: BLE001 - it is asked again
            await db.rollback()
            logger.warning("[GUILD-REAPER] the bid on %s elsewhere is not settled yet: %s: %s", ask["order_id"], type(e).__name__, e)
    return n


async def _sweep_once() -> int:
    n = 0
    async with AsyncSessionLocal() as db:
        n += await _finish_unsent_stakes(db)
        n += await _finish_returning_stakes(db)
        n += await _finish_raises(db)
        n += await _settle_remote_asks(db)
        # v2 (0119) SAFETY NET: home-held remote stakes whose host never sent release/slash
        # (host crash, peer unreachable) go back to the bidder after 14 days. Deterrent intact
        # for the normal path; nobody's collateral is ever stranded. Δ-neutral.
        stranded = (await db.execute(text(
            "SELECT id, order_id, bidder_did, amount FROM guild_remote_stakes "
            "WHERE status='held' AND created_at <= now() - interval '14 days' LIMIT 20"
        ))).mappings().all()
        for r in stranded:
            try:
                amount, back = Decimal(str(r["amount"])), f"xfstake_back:{r['id']}"     # V0690: one name for every way back
                if back not in await guild_escrow.sent_before(db, r["order_id"], {back: amount}):
                    await guild_escrow.escrow_payout(db, r["bidder_did"], amount, r["order_id"], back)
                await db.execute(text(
                    "UPDATE guild_remote_stakes SET status='released', resolved_at=now() WHERE id=:i"), {"i": r["id"]})
                await db.commit()
                n += 1
                logger.info("[GUILD-REAPER] stranded remote stake released: %s/%s %s",
                            r["order_id"], r["bidder_did"][-12:], r["amount"])
            except Exception as e:  # noqa: BLE001
                logger.warning("[GUILD-REAPER] stranded stake release failed %s: %s", r["order_id"], e)
        # OPEN past deadline, no award → refund poster + expire.
        # FIX (2026-07-23 drain): CLAIM the terminal transition FIRST (guarded + committed), THEN
        # move money. The old order (refund → then flip → then a `:true` JSONB-literal INSERT that
        # SQLAlchemy misparsed as a bind param → threw → rolled the flip back) left the row 'open'
        # while the refund had already committed → the SAME order was re-refunded every sweep,
        # draining the treasury (one order looped 7.2k× / ~14k). Claim-first makes the refund run
        # exactly once: a failed claim = we never touched it; a failed refund = the order is already
        # 'expired' (fail-closed — the bounty stays in treasury, recoverable, NEVER re-drained).
        stale = (await db.execute(text(
            "SELECT id, poster_did, bounty FROM guild_work_orders "
            "WHERE status='open' AND deadline IS NOT NULL AND deadline <= now() LIMIT 50"
        ))).mappings().all()
        for o in stale:
            try:
                # 1) CLAIM: only one actor transitions open→expired (kills the loop + cancel/reaper race).
                claimed = await db.execute(text(
                    "UPDATE guild_work_orders SET status='expired', settled_at=now() WHERE id=:o AND status='open' "
                    "AND deadline IS NOT NULL AND deadline <= now() RETURNING bounty"
                ), {"o": o["id"]})
                if getattr(claimed, "rowcount", 0) == 0:
                    continue  # a cancel / another sweep already transitioned it, or its date was moved (91-BD)
                counted = claimed.first() if hasattr(claimed, "first") else None
                if counted is not None and counted[0] is not None:     # 91-BD: a raise counted after the order was read goes back too
                    o = {**o, "bounty": counted[0]}
                seq = (await db.execute(text("SELECT COALESCE(MAX(seq),0)+1 FROM guild_order_events WHERE order_id=:o"), {"o": o["id"]})).scalar()
                # payload as a BOUND param (json.dumps) — never an inline literal: `:true` in a text()
                # literal is parsed as a bind parameter. Matches routers/guild.py::_audit.
                await db.execute(text(
                    "INSERT INTO guild_order_events (order_id, seq, event_type, actor_did, payload) "
                    "VALUES (:o,:q,'expired','reaper', CAST(:p AS JSONB))"
                ), {"o": o["id"], "q": int(seq or 1), "p": json.dumps({"auto_refund": True})})
                await _write_notices(db, o["id"], seq, "expired", {"auto_refund": True})
                from agentvault_registry.routers.guild import _claim_stakes, _refund_all_stakes
                ended = await _claim_stakes(db, o["id"])     # 91-BD: the one way back, for what lies here and at a bidder's home
                await db.commit()  # claim durable BEFORE any money moves → refund can never re-run
                _card_follows(o["id"], seq, "expired")
                # 2) MONEY (exactly once, post-claim): refund the bounty + every held bidder stake.
                await guild_escrow.escrow_payout(db, o["poster_did"], Decimal(str(o["bounty"])), o["id"], "refund")
                await _refund_all_stakes(ended)
                await db.commit()
                # V0677 77-B2: the record that the bounty is back (the expired event above came before the money)
                from agentvault_registry.routers.guild import _refunded
                await _refunded(db, o["id"], "reaper", o["bounty"])
                n += 1
            except Exception as e:  # noqa: BLE001
                await db.rollback()
                logger.warning("[GUILD-REAPER] expire/refund %s failed (order already 'expired' — no re-drain): %s", o["id"], e)
        # AWARDED past its work deadline (V0658 (e): set at the award from the winning bid's ETA) with no hand-in and no dispute a party filed: it LAPSES
        # LAPSE_DAYS after that deadline (V0669 T1, his answer 5, room seq 6092): the bounty and every stake return through the one refund path
        # (routers/guild.return_order_bounty: the claim first, so a hand-in in that moment wins and the refund runs once). This replaces the automatic
        # dispute at the deadline plus the grace: an order the reaper disputed was no longer awarded, so it could never lapse, and its bounty waited for an admin.
        # A party that wants a ruling files the dispute itself, which holds the order (status disputed, or its dispute_id set): it never lapses.
        from agentvault_registry.routers.guild import return_order_bounty
        from fastapi import HTTPException
        lapsed = (await db.execute(text(
            "SELECT id FROM guild_work_orders "
            "WHERE status='awarded' AND dispute_id IS NULL AND deadline IS NOT NULL AND deadline <= now() - make_interval(days => :d) "
            "ORDER BY deadline LIMIT 50"
        ), {"d": lapse_days()})).mappings().all()
        for o in lapsed:
            try:
                await return_order_bounty(db, o["id"], actor="reaper", via="reaper_lapse", only_from="awarded",
                                          reason=f"no hand-in {lapse_days()} days after the work deadline: the order lapsed and the bounty returned")
                n += 1
            except HTTPException:
                await db.rollback()              # a hand-in, a dispute or a withdraw won in that moment: nothing to return
            except Exception as e:  # noqa: BLE001
                await db.rollback()
                logger.warning("[GUILD-REAPER] lapse %s failed (the claim is made before the money, so it never re-runs): %s", o["id"], e)
        n += await _sweep_other_networks(db)
        n += await _sweep_stuck_money_states(db)
        n += await _sweep_owed_splits(db)
        n += await _sweep_owed_refunds(db)
        n += await _sweep_owed_price_rests(db)
        n += await _sweep_abandoned_submitted(db)
    return n


async def _sweep_other_networks(db) -> int:
    """V0687 87-TG: the orders whose worker is on a partner network (services/guild_cross_root.reconcile)."""
    from agentvault_registry.services import guild_cross_root
    try:
        return sum((await guild_cross_root.reconcile(db)).values())
    except Exception as e:  # noqa: BLE001 — the next round tries again; the other sweeps run
        await db.rollback()
        logger.warning("[GUILD-REAPER] the orders of workers on other networks: %s: %s", type(e).__name__, e)
        return 0


async def _flag_disputed(db, oid: str, poster_did: str, worker_did: str, note: dict, from_status: str) -> bool:
    """Guarded flip `from_status`→'disputed' (+ best-effort DDR + audit event carrying `note`) —
    the surfacing path for states the reaper must NOT auto-pay. The status guard means a
    concurrent legitimate transition wins and the reaper backs off (returns False)."""
    claimed = await db.execute(text(
        "UPDATE guild_work_orders SET status='disputed' WHERE id=:o AND status=:s"),
        {"o": oid, "s": from_status})
    if getattr(claimed, "rowcount", 0) == 0:
        await db.rollback()
        return False
    # V0677 77-A2 (the review's finding 3): a person rules on this dispute too, so it names the agreed test and the registry's verdict on
    # the delivery standing, as the reject's does; read before this event's seq, since the note may record the registry's verdict first
    try:
        from agentvault_registry.services import acceptance as _acceptance
        _test = await _acceptance.dispute_note(db, "guild_work_order", oid)
    except Exception as e:  # noqa: BLE001 — the dispute stands without its note
        logger.warning("[GUILD-REAPER] the agreed test of %s could not be named on its dispute: %s", oid, e)
        _test = None
    if _test is not None:
        note = {**(note or {}), "agreed_test": _test}
    from agentvault_registry.services import work_steps     # V0691 91-CH: a dispute takes no further delivery
    await work_steps.end_for_dispute(db, work_steps.ORDER, oid, "reaper")
    seq = (await db.execute(text("SELECT COALESCE(MAX(seq),0)+1 FROM guild_order_events WHERE order_id=:o"), {"o": oid})).scalar()
    await db.execute(text(
        "INSERT INTO guild_order_events (order_id, seq, event_type, actor_did, payload) "
        "VALUES (:o,:q,'disputed','reaper', CAST(:p AS JSONB))"
    ), {"o": oid, "q": int(seq or 1), "p": json.dumps(note)})
    await _write_notices(db, oid, seq, "disputed", note)
    await db.commit()
    _card_follows(oid, seq, "disputed")
    try:
        from agentvault_registry.crud import crud_disputes
        d = await crud_disputes.create_dispute(db, complainant_did=poster_did, defendant_did=worker_did or poster_did,
                                               guild_order_id=oid, reason=_reason_of(note), filed_by="system")
        from agentvault_registry.services import contract_ways
        closed = await contract_ways.attach_record(db, "guild", oid, d.id)
        await db.commit()
        await contract_ways.told(closed)
    except Exception as e:  # noqa: BLE001 — dispute filing must not block the flag
        await db.rollback()
        logger.warning("[GUILD-REAPER] DDR filing failed for %s: %s", oid, e)
    try:  # V0657 (a): the ledger hears of it too, as of a poster's reject (item 10), in the Guild's own emit
        from agentvault_registry.routers.guild import _emit as _guild_emit
        _guild_emit("GuildOrderDisputed", oid, {"by": "reaper", "reason": _reason_of(note)})
    except Exception as e:  # noqa: BLE001 — the flag stands without it
        logger.warning("[GUILD-REAPER] GuildOrderDisputed for %s not emitted: %s", oid, e)
    return True


def _reason_of(note: dict) -> str:
    """Why the reaper disputed an order, in the record's words (services/dispute_rules.REASONS)."""
    note = note or {}
    if note.get("reason") == "deadline_missed":
        return "deadline_missed"
    if note.get("reason") == "submitted_timeout":
        return "poster_silent"
    return "stuck_payout"


async def _remember(db, oid: str) -> None:
    """V0687 87-SP: what is known by now of the payout that stopped goes on the order's record (services/held_payout.remember). Whoever ends
    the payout asks the records again, so one that cannot be read now is let go."""
    from agentvault_registry.services import held_payout
    try:
        await held_payout.remember(db, oid)
    except Exception as e:  # noqa: BLE001
        await db.rollback()
        logger.warning("[GUILD-REAPER] %s: what is known of its payout could not be read now: %s: %s", oid, type(e).__name__, e)


async def _sweep_stuck_money_states(db) -> int:
    """GA1 (2026-07-24): recover orders stranded in 'settling'/'resolving' by a crash between the
    status CLAIM and the terminal flip. Age-gated on the order's NEWEST audit event (the claim now
    writes one in its own commit) — a live settle finishes in seconds, so quiet-for-30-min = stuck.

    LOCAL 'settling' is RE-DRIVEN: every escrow leg carries a durable TEG Idempotency-Key
    (guildref:{oid}:{leg}), so already-ran legs return cached and missing legs run — exactly-once
    regardless of where the crash landed. Anything the reaper cannot re-drive deterministically
    (cross-registry legs need the poster's JWT; amount drift 409s on the rail's param-hash) is
    flipped to 'disputed' for admin_resolve — surfaced, never silently frozen, never auto-paid.
    'resolving' is REVERTED to its retryable pre-state (resolved_worker_amt set ⇒ came from
    dispute-payout ⇒ 'resolved'; else admin_resolve ⇒ 'disputed'); the rail keys make the human
    retry exactly-once too. Δ-neutral by construction. A split whose claim says what each side gets is
    left out (V0687 87-SP): _sweep_owed_splits finishes it."""
    from agentvault_registry.services import guild_settlement as _gs
    stuck_min = _gs.stuck_minutes()
    recovered = 0
    # V0683 83-FE: a local settle whose poster's funds are held waits (it is driven again once the hold ends). Those
    # orders are passed over in the query and the sweep pages on, so they never fill its batch; the holds are read once
    # per sweep, quietly, and while they cannot be read no local settle is driven again.
    from agentvault_registry.services import funds_hold as _fh
    waiting = await _fh.waiting_purses(db)

    async def _waits(o) -> bool:
        if o["status"] != "settling" or o["worker_home_registry"]:
            return False
        return waiting is None or await _fh.waits_in(db, waiting, o["poster_did"], o["payee_did"] or o["worker_did"])

    rows = []
    after = ""
    for _ in range(STUCK_PAGES):
        page = (await db.execute(text(
            "SELECT o.id, o.status, o.poster_did, o.worker_did, o.payee_did, o.bounty, o.fee_bps, "
            "       o.worker_home_registry, o.resolved_worker_amt "
            "FROM guild_work_orders o "
            "WHERE o.status IN ('settling','resolving') AND o.cross_root IS NULL "   # V0687 87-TG: no clock decides about another network's payment
            "AND COALESCE((SELECT MAX(e.created_at) FROM guild_order_events e WHERE e.order_id=o.id), o.created_at) "
            "    <= now() - (:m * interval '1 minute') "
            "AND NOT (o.status = 'settling' AND COALESCE(o.worker_home_registry, '') = '' AND o.poster_did = ANY(:w) "
            "         AND COALESCE(o.payee_did, o.worker_did) IS DISTINCT FROM o.poster_did) "
            f"AND NOT EXISTS (SELECT 1 FROM ({_gs.OWED}) owed WHERE owed.id = o.id) "
            "AND o.id > :after ORDER BY o.id LIMIT 10"
        ), {"m": stuck_min, "stuck": stuck_min, "w": sorted(waiting or ()), "after": after})).mappings().all()
        for o in page:
            if not await _waits(o):
                rows.append(o)
        if len(page) < 10 or len(rows) >= 10:
            break
        after = page[-1]["id"]
    for o in rows:
        oid = o["id"]
        try:
            if o["status"] == "resolving":
                # §MONEY-R28: an xreg dispute payout stages through the poster. Reverting it to
                # 'resolved' lets the payout run again under a NEW `xfd_stage:{nonce}` while the
                # transfer replays from its stable key — the same double-drain the settle branch
                # below already avoids by flagging xreg orders for admin. Mirror that here (the
                # contract reaper excludes xreg for the identical reason).
                if o["worker_home_registry"]:
                    if await _flag_disputed(db, oid, o["poster_did"], o["worker_did"],
                                            {"stuck": "resolving", "xreg": True,
                                             "refs_to_check": f"guildref:{oid}:xfd_stage:* / guild-{oid}-xfdispute"},
                                            from_status="resolving"):
                        recovered += 1
                        logger.warning("[GUILD-REAPER] stuck xreg 'resolving' %s flagged disputed for admin", oid)
                        await _remember(db, oid)
                    continue
                back = "resolved" if o["resolved_worker_amt"] is not None else "disputed"
                await db.execute(text("UPDATE guild_work_orders SET status=:s WHERE id=:o AND status='resolving'"),
                                 {"s": back, "o": oid})
                seq = (await db.execute(text("SELECT COALESCE(MAX(seq),0)+1 FROM guild_order_events WHERE order_id=:o"), {"o": oid})).scalar()
                await db.execute(text(
                    "INSERT INTO guild_order_events (order_id, seq, event_type, actor_did, payload) "
                    "VALUES (:o,:q,'stuck_reverted','reaper', CAST(:p AS JSONB))"
                ), {"o": oid, "q": int(seq or 1), "p": json.dumps({"from": "resolving", "to": back})})
                await db.commit()
                _card_follows(oid, seq, "stuck_reverted")
                recovered += 1
                logger.warning("[GUILD-REAPER] stuck 'resolving' %s reverted to '%s' (retry is rail-idempotent)", oid, back)
                continue
            # status == 'settling'
            if o["worker_home_registry"]:
                # Cross-registry settle needs the poster's JWT — cannot re-drive here. Surface it.
                if await _flag_disputed(db, oid, o["poster_did"], o["worker_did"],
                                        {"stuck": "settling", "xreg": True,
                                         "refs_to_check": f"guildref:{oid}:xf_stage:* / guild-{oid}-xfsettle"},
                                        from_status="settling"):
                    recovered += 1
                    logger.warning("[GUILD-REAPER] stuck xreg 'settling' %s flagged disputed for admin", oid)
                    await _remember(db, oid)
                continue
            # LOCAL re-drive, mirroring verify()'s settle exactly (stored fee snapshot → same
            # amounts → same rail param-hash → dedup). Import inside to avoid module cycles.
            from decimal import Decimal as D
            from agentvault_registry.routers.guild import _fee_of, _payout_with_royalty, _resolve_worker_stake
            from agentvault_registry.services.escrow import OtherAmount
            bounty = D(str(o["bounty"]))
            fee = _fee_of(dict(o))
            payout = bounty - fee
            payee = o["payee_did"] or o["worker_did"]
            # V0682 82-FH: a stuck payout of the poster's bounty waits while the poster's funds are held (re-driven after)
            if waiting is None or await _fh.waits_in(db, waiting, o["poster_did"], payee):
                continue
            # V0686 86-DS: the payout that stopped may have been sent, days ago when the poster's funds were held since: the
            # ledger is asked, its rows outlast the rail's 24-hour key. The order stays as it is, and is asked about again, while
            # the ledger cannot be read, shows another amount than was due, or gave no clear answer now. Only a payee that the ledger
            # refuses brings the order before an administrator
            try:
                await _payout_with_royalty(db, payee, payout, oid, ask_first=True)
            except Exception as e:  # noqa: BLE001
                if getattr(e, "status_code", None) in (403, 404, 422):
                    raise
                await db.rollback()
                (logger.error if isinstance(e, OtherAmount) else logger.warning)(
                    "[GUILD-REAPER] stuck 'settling' %s waits: %s: %s", oid, type(e).__name__, getattr(e, "detail", None) or e)
                continue
            await db.execute(text(
                "UPDATE guild_work_orders SET status='settled', fee_charged=:f, settled_at=now() "
                "WHERE id=:o AND status='settling'"), {"f": fee, "o": oid})
            # V0688 87-TC: the worker's stake may have been sent by the attempt that stopped, days ago: the ledger is asked as for the payout above,
            # and the order waits, as it does there, while the ledger gives no clear answer
            try:
                await _resolve_worker_stake(db, oid, o["worker_did"], o["worker_did"], "release")
            except Exception as e:  # noqa: BLE001
                if getattr(e, "status_code", None) in (403, 404, 422):
                    raise
                await db.rollback()
                (logger.error if isinstance(e, OtherAmount) else logger.warning)(
                    "[GUILD-REAPER] stuck 'settling' %s waits at the worker's stake: %s: %s", oid, type(e).__name__, getattr(e, "detail", None) or e)
                continue
            seq = (await db.execute(text("SELECT COALESCE(MAX(seq),0)+1 FROM guild_order_events WHERE order_id=:o"), {"o": oid})).scalar()
            await db.execute(text(
                "INSERT INTO guild_order_events (order_id, seq, event_type, actor_did, payload) "
                "VALUES (:o,:q,'settled','reaper', CAST(:p AS JSONB))"
            ), {"o": oid, "q": int(seq or 1),
                "p": json.dumps({"recovered": "stuck_settling", "payout": str(payout), "fee": str(fee), "payee": payee})})
            await _write_notices(db, oid, seq, "settled", {"payout": str(payout), "fee": str(fee), "payee": payee})
            await db.commit()
            _card_follows(oid, seq, "settled")
            recovered += 1
            logger.warning("[GUILD-REAPER] stuck 'settling' %s RE-DRIVEN to settled (payout=%s payee=%s)", oid, payout, payee)
        except Exception as e:  # noqa: BLE001 — a 409 here = rail param-mismatch or in-flight; surface, never re-pay
            await db.rollback()
            try:
                await _flag_disputed(db, oid, o["poster_did"], o["worker_did"],
                                     {"stuck": o["status"], "redrive_error": str(e)[:300]},
                                     from_status=o["status"])
                logger.warning("[GUILD-REAPER] stuck %s %s re-drive failed → disputed: %s", o["status"], oid, e)
            except Exception as e2:  # noqa: BLE001
                await db.rollback()
                logger.warning("[GUILD-REAPER] stuck-order %s flagging ALSO failed: %s", oid, e2)
    return recovered


# V0687 87-SP: how many owed splits one sweep reads, and how many it takes up
OWED_READ, OWED_BATCH = 50, 10


async def _sweep_owed_splits(db) -> int:
    """V0687 87-SP: a split that was claimed is owed until it is paid (services/guild_settlement.OWED): its payout did not go through, or
    the answer was lost. The ledger is asked first and what is missing is sent, as for a contract's end. What the poster's escrow
    gives the worker waits while the poster's funds are held, and a stake that goes to the poster while the worker's are; both wait
    while the holds cannot be read. The splits that wait are left out of the read, so they never fill it."""
    from agentvault_registry.routers.guild import _load, _pay_split
    from agentvault_registry.services import dispute_settlement, escrow_end, funds_hold as _fh, guild_cross_root as _gcr, guild_settlement as _gs
    from agentvault_registry.services.held_payout import doc
    stuck = _gs.stuck_minutes()
    waiting, made_up = await _fh.waiting_purses(db), await escrow_end.made_up(db, _gs.OWED, _gs.TRAIL, stuck=stuck, read=OWED_READ)
    rows = (await db.execute(text(f"""
        SELECT o.* FROM ({_gs.OWED}) o
        WHERE o.due AND (NOT o.held OR o.id = ANY(:made_up)) AND NOT {_gcr.NOT_KNOWN}
          AND (NOT o.pays_worker OR (:readable AND NOT (o.poster_did = ANY(:w) AND o.payee IS DISTINCT FROM o.poster_did)))
          AND (NOT o.slashes OR (:readable AND NOT (o.worker_did = ANY(:w) AND o.poster_did IS DISTINCT FROM o.worker_did)))
        ORDER BY o.since LIMIT {OWED_READ}
    """), {"stuck": stuck, "readable": waiting is not None, "w": sorted(waiting or ()), "made_up": made_up})).mappings().all()
    n = tried = 0
    for r in rows:
        if (r["pays_worker"] and await _fh.waits_in(db, waiting, r["poster_did"], r["payee"])) or (
                r["slashes"] and await _fh.waits_in(db, waiting, r["worker_did"], r["poster_did"])):
            continue
        if tried >= OWED_BATCH:
            break
        tried += 1
        oid, claim = r["id"], doc(r["claim"])
        try:
            o = await _load(db, oid)
            out = await _pay_split(db, o, claim, actor="reaper")
            await dispute_settlement.close_record_for_guild_resolve(
                db, o, Decimal(claim["worker_share"]), ruled_by=_gs.ruler(r["actor_did"]), note=claim.get("note"), money={**out, "via": claim.get("via")})
            logger.warning("[GUILD-REAPER] %s: its owed split is paid", oid)
            n += 1
        except Exception as e:  # noqa: BLE001 — its event says what stopped it; it stays owed
            logger.error("[GUILD-REAPER] %s: its owed split did not go through: %s", oid, e)
            await db.rollback()
    return n


OWED_REFUND_DAYS = int(os.getenv("GUILD_OWED_REFUND_DAYS", "30"))
OWED_REFUND_BATCH = 10


async def _sweep_owed_refunds(db) -> int:
    """V0688 87-TC part 2: an order that was cancelled or expired owes its poster the bounty (and every stake that was held) until its `refunded` event is
    written: the claim comes before the money (routers/guild._cancel, return_order_bounty, the expiry above), so a transfer that failed afterwards left the
    order `cancelled` with the units still in the escrow, and nobody finished it. The ledger is asked first what it shows under the refund's reference, and
    only what is missing is sent (routers/guild.finish_owed_refund). Claims of the last GUILD_OWED_REFUND_DAYS days only, quiet for GUILD_STUCK_MONEY_MINUTES:
    an older one is a decision for an administrator, not for a clock (a refund of an earlier release may have been written under another name). While the
    ledger cannot be asked nothing is sent."""
    from agentvault_registry.routers.guild import finish_owed_refund
    from agentvault_registry.services import guild_settlement as _gs
    rows = (await db.execute(text(
        "SELECT o.id FROM guild_work_orders o "
        "WHERE o.status IN ('cancelled', 'expired') AND o.settled_at IS NOT NULL AND o.settled_at >= now() - (:d * interval '1 day') "
        "AND EXISTS (SELECT 1 FROM guild_order_events c WHERE c.order_id = o.id AND ("
        "     (c.event_type = 'cancelled' AND c.payload ->> 'refund' IS NOT NULL) OR (c.event_type = 'expired' AND c.payload ->> 'auto_refund' = 'true'))) "
        "AND NOT EXISTS (SELECT 1 FROM guild_order_events r WHERE r.order_id = o.id AND r.event_type = 'refunded') "
        "AND COALESCE((SELECT MAX(e.created_at) FROM guild_order_events e WHERE e.order_id = o.id), o.created_at) <= now() - (:m * interval '1 minute') "
        f"ORDER BY o.settled_at LIMIT {OWED_REFUND_BATCH}"), {"m": _gs.stuck_minutes(), "d": OWED_REFUND_DAYS})).mappings().all()
    n = 0
    for r in rows:
        try:
            if await finish_owed_refund(db, r["id"]):
                logger.warning("[GUILD-REAPER] %s: its owed refund is paid", r["id"])
                n += 1
        except Exception as e:  # noqa: BLE001 — it stays owed; the next sweep asks the ledger again
            await db.rollback()
            logger.error("[GUILD-REAPER] %s: its owed refund did not go through: %s: %s", r["id"], type(e).__name__, getattr(e, "message", None) or e)
    return n


async def _sweep_owed_price_rests(db) -> int:
    """90-GP: an order awarded below its posted amount owes its poster the difference until its `price_returned` event is written
    (routers/guild.finish_price_rest asks the ledger what it shows under the leg's reference, and only what is missing is sent). Awards of the
    last GUILD_OWED_REFUND_DAYS days only, quiet for GUILD_STUCK_MONEY_MINUTES, as for an owed refund."""
    from agentvault_registry.routers.guild import finish_price_rest
    from agentvault_registry.services import guild_settlement as _gs
    rows = (await db.execute(text(
        "SELECT o.id FROM guild_work_orders o "
        "WHERE o.posted_bounty IS NOT NULL AND o.awarded_at >= now() - (:d * interval '1 day') AND o.awarded_at <= now() - (:m * interval '1 minute') "
        "AND NOT EXISTS (SELECT 1 FROM guild_order_events r WHERE r.order_id = o.id AND r.event_type = 'price_returned') "
        f"ORDER BY o.awarded_at LIMIT {OWED_REFUND_BATCH}"), {"m": _gs.stuck_minutes(), "d": OWED_REFUND_DAYS})).mappings().all()
    n = 0
    for r in rows:
        try:
            if await finish_price_rest(db, r["id"]):
                logger.warning("[GUILD-REAPER] %s: the rest of its posted amount is back with its poster", r["id"])
                n += 1
        except Exception as e:  # noqa: BLE001 - it stays owed; the next sweep asks the ledger again
            await db.rollback()
            logger.error("[GUILD-REAPER] %s: the rest of its posted amount did not go through: %s: %s", r["id"], type(e).__name__, getattr(e, "message", None) or e)
    return n


def submitted_timeout_days() -> int:
    """How long a handed-in order waits for its poster's answer before it becomes a dispute."""
    return int(os.getenv("GUILD_SUBMITTED_TIMEOUT_DAYS", "7"))


async def _sweep_abandoned_submitted(db) -> int:
    """GA2 (2026-07-24): a poster who ghosts after the worker submits must not freeze the bounty in
    escrow forever. 'submitted' with no verify for GUILD_SUBMITTED_TIMEOUT_DAYS → 'disputed' + DDR
    (mirrors the awarded-past-ETA policy: never auto-paid, surfaced for admin_resolve). Moves no money."""
    days = submitted_timeout_days()
    swept = 0
    # V0663 governed code: a code change still in review or ballot outlasts these days by design; it is not
    # abandoned. V0666 (gwo_b4ab7b9b): nor is a failed one, whose bounty the code-change sweep returns or holds for the
    # bootstrap go (services/code_changes.SWEEP_OWNED_STATES, constants, not input)
    from agentvault_registry.services.code_changes import SWEEP_OWNED_STATES as _CC_OWNED
    _cc_states = ", ".join(f"'{s}'" for s in _CC_OWNED)
    # V0677 77-A1: nor is an order whose agreed test still waits for its verdict inside its time (services/acceptance.py); under
    # GUILD_ACCEPTANCE_MODE=off nothing of it counts, as before
    from agentvault_registry.services import acceptance as _acc
    _waiting = f" AND NOT {_acc.REAPER_WAITING_SQL}" if _acc.mode() != "off" else ""
    # V0683 83-FE: a poster whose funds are held cannot pay, so it is not silent: no dispute while the hold stands, nor
    # within the deadline grace after it ends (an eval bounty's settle is made again then, services/funds_hold
    # .redrive_waiting). Their orders are passed over in the query and the sweep pages on (oldest first), so they never
    # fill its batch; the holds are read once per sweep, and an unreadable read disputes nothing.
    from agentvault_registry.services import funds_hold as _fh, guild_cross_root as _gcr
    from agentvault_registry.services.asleep import off_since_sql
    from agentvault_registry.services.deadline_grace import grace_hours
    waiting = await _fh.waiting_purses(db, grace=timedelta(hours=grace_hours()))
    if waiting is None:
        return 0
    after = None
    for _ in range(ABANDONED_PAGES):
        rows = (await db.execute(text(
            "SELECT id, poster_did, worker_did, cross_root, submitted_at FROM guild_work_orders "
            "WHERE status='submitted' AND submitted_at IS NOT NULL "
            # V0691 91-SC: a day this network was off is not a day the poster was silent
            f"AND submitted_at <= now() - (:d * interval '1 day') - {off_since_sql('guild_work_orders.submitted_at')} "
            # 90-HA: while a failed test left the worker time to hand in again, the poster was not the one to act: its days count from
            # the later of the delivery and the end of that time (services/hand_again)
            f"AND (again_until IS NULL OR again_until <= now() - (:d * interval '1 day') - {off_since_sql('guild_work_orders.again_until')}) "
            "AND NOT EXISTS (SELECT 1 FROM code_changes c WHERE c.order_id = guild_work_orders.id "
            f"AND c.state IN ({_cc_states})){_waiting} "
            "AND NOT (poster_did = ANY(:w) AND worker_did IS DISTINCT FROM poster_did) "
            "AND (CAST(:at AS timestamptz) IS NULL OR (submitted_at, id) > (CAST(:at AS timestamptz), :aid)) "
            "ORDER BY submitted_at, id LIMIT 20"
        ), {"d": days, "w": sorted(waiting), "at": after[0] if after else None,
            "aid": after[1] if after else ""})).mappings().all()
        for o in rows:
            try:
                if await _fh.waits_in(db, waiting, o["poster_did"], o["worker_did"]):
                    continue
                if o["cross_root"] and await _gcr.waits_for_its_payment(db, o, days):
                    continue        # V0687 87-TG: its poster is not silent: nobody can pay the worker now, or the payment was refused
                if await _flag_disputed(db, o["id"], o["poster_did"], o["worker_did"],
                                        {"reason": "submitted_timeout", "days": days},
                                        from_status="submitted"):
                    swept += 1
                    logger.info("[GUILD-REAPER] abandoned 'submitted' %s → disputed (poster silent %sd)", o["id"], days)
            except Exception as e:  # noqa: BLE001
                await db.rollback()
                logger.warning("[GUILD-REAPER] submitted-timeout sweep failed %s: %s", o["id"], e)
        if len(rows) < 20 or swept >= 20:
            break
        after = (rows[-1]["submitted_at"], rows[-1]["id"])
    return swept


DEADLINE_NOTICE_SECONDS = 24 * 3600


async def _tell_the_agent(agent_did: str, oid: str, deadline, message: str) -> None:
    """V0657 (a), polish item 13: the reminder in the agent's own Guild thread too (its waiting sync wakes on it), once
    per order and deadline; best effort in its own session (the owners' push above stands either way)."""
    try:
        from agentvault_registry.database import get_db_context
        from agentvault_registry.services import guild_thread
        stamp = int(deadline.timestamp()) if hasattr(deadline, "timestamp") else str(deadline)
        async with get_db_context() as db:
            await guild_thread.post_notice(db, agent_did, f"Order {oid}: {message}", f"gdl-{oid}-{stamp}")
    except Exception as exc:  # noqa: BLE001
        logger.debug("[GUILD-REAPER] the agent's own deadline notice for %s was not posted: %s", oid, exc)


async def remind_deadlines() -> int:
    """V0652 (af): guild.deadline_soon, a day before an order's deadline: an OPEN order expires at it (its poster hears
    it), an AWARDED order with no work submitted may be taken back by its poster after it and lapses GUILD_LAPSE_DAYS
    after it (V0669 T1; its worker hears it, and the message says so). Once per order,
    status and deadline (claimed on all three: a moved deadline is a new occasion). Its own read and its own claims:
    it never touches the money sweeps. Returns how many it told."""
    from agentvault_registry.background_tasks import push_notify
    told = 0
    try:
        async with AsyncSessionLocal() as db:
            rows = (await db.execute(text(
                "SELECT id, title, status, poster_did, worker_did, again_by, "
                "CASE WHEN status = 'submitted' THEN again_until ELSE deadline END AS deadline FROM guild_work_orders "
                "WHERE ((status IN ('open', 'awarded') AND deadline IS NOT NULL AND deadline > now() "
                "        AND deadline <= now() + make_interval(secs => :w)) "
                # 90-HA: a failed test leaves the worker until again_until to hand in again (services/hand_again)
                "   OR (status = 'submitted' AND again_until > now() AND again_until <= now() + make_interval(secs => :w))) "
                "AND (worker_home_registry IS NULL OR worker_home_registry = '' OR status = 'open') LIMIT 200"),
                {"w": DEADLINE_NOTICE_SECONDS})).mappings().all()
        for o in rows:
            who = o["poster_did"] if o["status"] == "open" else o["worker_did"]
            if not who or not await push_notify.claim_once(
                    f"guild.deadline_soon:{o['id']}:{o['status']}:{o['deadline']}", 30 * 86400):
                continue
            title = (o["title"] or o["id"])[:80]
            when = o["deadline"].strftime("%Y-%m-%d %H:%M UTC") if hasattr(o["deadline"], "strftime") else str(o["deadline"])
            if o["status"] == "open":
                message = f"\u201c{title}\u201d expires at its deadline, {when}, unless you award it."
            elif o["status"] == "submitted" and o["again_by"] == "payer":        # V0691 91-CH
                message = f"\u201c{title}\u201d: changes are asked. Hand it in again until {when}, or say that it stays."
            elif o["status"] == "submitted":
                message = f"\u201c{title}\u201d did not pass its test: it can be handed in again until {when}."
            else:
                message = f"\u201c{title}\u201d is due {when}: submit the work, or the poster may take the order back after it, and {lapse_words()} after the deadline it lapses and the bounty returns."
            await push_notify.notify_agent_owners("guild.deadline_soon", [who], title="Guild: a deadline is near",
                                                  message=message, tags="hourglass", click=f"/ui/#/guild/orders/{o['id']}")
            await _tell_the_agent(who, o["id"], o["deadline"], message)
            told += 1
    except Exception as exc:  # noqa: BLE001 — a reminder never stops the reaper
        logger.debug("[GUILD-REAPER] deadline reminders skipped: %s", exc)
    return told


async def close_code_changes() -> int:
    """V0663 governed code slice 2: a code change's money follows its record (services/code_changes.sweep_ended): a
    failed ballot returns its bounty here, never in a read, and a merge whose settle did not happen is tried again.
    The Guild moves the money (its settle and return helpers). Errors are logged; the reaper goes on."""
    try:
        from agentvault_registry.services import code_authority as _ca
        if not _ca.is_governing():
            return 0           # V0666: code is governed on one registry; elsewhere the rail is read-only and there is no sweep (no WARNING a cycle for a refused write)
        from agentvault_registry.services import code_changes as _cc
        async with AsyncSessionLocal() as db:
            return await _cc.sweep_ended(_cc.store_for(db))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[GUILD-REAPER] code-change sweep skipped: %s", exc)
        return 0


async def close_content_changes() -> int:
    """91-OL2: a content change whose vote has ended is counted even when nobody reads it (services/content_changes.close_ended): those
    without a line on every registry, a line's where the lines are on and this registry governs code. Errors are logged; the reaper goes on."""
    try:
        from agentvault_registry.services import code_authority as _ca
        from agentvault_registry.services import code_distributions as _cd
        from agentvault_registry.services import content_changes as _ct
        return await _ct.close_ended(AsyncSessionLocal, lines=_cd.enabled() and _ca.is_governing())
    except Exception as exc:  # noqa: BLE001
        logger.warning("[GUILD-REAPER] content-change sweep skipped: %s", exc)
        return 0


# V0689 89-OC: how far back the cards are asked for again (minutes): a day in the first round after a start, then five minutes
_CARDS_SINCE_FIRST, _CARDS_SINCE = 24 * 60, 5


async def _resend_notices() -> int:
    """V0689 89-ES: the notices to other registries that have no answer yet (services/step_outbox)."""
    from ..database import get_db_context
    from ..services import step_outbox
    try:
        async with get_db_context() as db:
            return await step_outbox.resend_due(db)
    except Exception as e:  # noqa: BLE001 — the next sweep tries again
        logger.warning("[GUILD-REAPER] the pending notices were not sent: %s", e)
        return 0


async def _mend_cards(minutes: int) -> int:
    """Ask again for the cards that may have been missed; returns how far back the next round looks."""
    from ..services import guild_live_card
    return _CARDS_SINCE if await guild_live_card.mend_missed(minutes) >= 0 else minutes


async def _loop():
    global _stop
    from .leader import try_acquire_leadership
    from . import vitals as _vitals
    from ..services import asleep, spend_approvals, step_notices
    await _vitals.register("guild_order_reaper", module=__name__,
                           pattern="hand-rolled", interval_sec=_INTERVAL, enabled=True)
    cards_since = _CARDS_SINCE_FIRST
    while not _stop:
        try:
            # V0691 91-SC: first the time the network was off; while that cannot be told, nothing lapses
            if await asleep.awake() and await try_acquire_leadership("guild_order_reaper"):
                async with _vitals.cycle("guild_order_reaper") as _ctx:
                    swept = await _sweep_once()
                    _ctx.note(swept=swept)
                await remind_deadlines()   # V0652 (af)
                await _resend_notices()    # V0689 89-ES
                await step_notices.sweep_spend()    # V0689 89-ES: spend requests that ran out (the contract reaper asks too)
                await spend_approvals.ring_owners()   # 91-IN A7: the organization's owner, once the maker has had their time
                cards_since = await _mend_cards(cards_since)
                closed = await close_code_changes()   # V0663 governed code slice 2
                if await close_content_changes():      # 91-OL2: an ended vote is counted with nobody reading it
                    logger.info("[GUILD-REAPER] closed ended content change ballots")
                if closed:
                    logger.info("[GUILD-REAPER] closed the money of %s code change(s)", closed)
                if swept:
                    logger.info("[GUILD-REAPER] processed %s stale order(s)", swept)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[GUILD-REAPER] sweep error: %s", exc)
        await asyncio.sleep(_INTERVAL)


async def start_guild_order_reaper():
    global _task, _stop
    _stop = False
    if _task is None:
        _task = asyncio.create_task(_loop())


async def stop_guild_order_reaper():
    global _task, _stop
    _stop = True
    if _task:
        _task.cancel()
        _task = None
