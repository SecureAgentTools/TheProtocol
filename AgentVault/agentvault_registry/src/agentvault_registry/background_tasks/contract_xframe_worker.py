"""CROSS-FRAME CONTRACT worker (2026-07-26) — outbox emitter + digest reconciler.

Two jobs, one leader-elected loop, because both are cheap sweeps over small sets:

**Outbox (home side).** `contract_events` is written in the same transaction as every state
change, so it already is a transactional outbox. This sweep mirrors any cross-frame contract
whose committed trail has moved past `contracts.mirrored_seq`. Reading committed rows is the
whole point: a mirror can never describe a transition that rolled back, and no transition site
had to be touched to get that guarantee.

**Reconciler (peer side).** Cross-frame event fanout is best-effort by design. A contract is a
legal object and cannot rest on best-effort delivery, so this compares each open replica's
digest against the home frame's authoritative digest and re-pulls on mismatch.

    The event is the optimisation. THIS is the guarantee.

Both are status/metadata only. No money, no escrow, no authority — Δ-irrelevant.
"""
import asyncio
import logging
import time

from sqlalchemy import text

from ..database import AsyncSessionLocal as async_session_factory
from ..services import contract_cross_root as _cx
from ..services import contract_xframe as xf

logger = logging.getLogger(__name__)

_running = False
CYCLE_SECONDS = 60
BATCH = 100

# V0692 92-CN point 5: a registry that refuses this one time after time is asked once an hour, until it answers again.
# Kept in this process: after a restart it is asked again.
REFUSALS_IN_A_ROW = 3
REFUSED_EVERY_SECONDS = 3600
_refusing: dict = {}      # name -> (refusals in a row, when it was last asked)


async def _sweep_outbox(db) -> int:
    """Emit mirrors for committed transitions the peer has not been told about."""
    sent = 0
    for row in await xf.pending_mirrors(db, BATCH):
        if await _cx.is_partner_home(db, row["home"]):     # V0688 87-TC: no event feed reaches a partner network; it asks for what names its agents
            await xf.mark_mirrored(db, row["cid"], row["max_seq"])
            continue
        env = await xf.emit_mirror(db, row["cid"], reason="outbox")
        if env is not None:
            await xf.mark_mirrored(db, row["cid"], row["max_seq"])
            sent += 1
    if sent:
        await db.commit()
    return sent


async def _store_one(db, env, what: str) -> bool:
    """Verify one envelope and store it, in a savepoint of its own: V0689 89-CS, one the table refuses (a title too long, a number that is none)
    must not end the pass for every other contract and registry. True when the copy changed."""
    try:
        async with db.begin_nested():
            if not await xf.verify_envelope(db, env):
                logger.warning("[XFRAME] %s: unverifiable envelope, skipped", what)
                return False
            return await xf.upsert_replica(db, env, verified=True)
    except Exception as e:  # noqa: BLE001
        said = env.get("payload") if isinstance(env, dict) else None
        logger.warning("[XFRAME] %s: the envelope of cid=%.80s is not stored: %.200s", what, (said or {}).get("cid") if isinstance(said, dict) else None, e)
        return False


async def _reconcile_replicas(db) -> tuple:
    """Compare each open replica against home's digest; re-pull the ones that disagree."""
    from ..services.exchange_passport import peer_request  # peer mTLS, name-resolved

    checked = healed = stale = 0
    marked = await xf.remark_blocks(db)      # V0689 89-CS: before the open ones are read, so a block that only lost its mark is not asked for
    for r in await xf.open_replicas(db, BATCH):
        checked += 1
        try:
            status_code, body = await peer_request(
                db, r["home_registry"], "GET",
                f"/api/v1/federation/contract-digest?cid={r['cid']}",
            )
        except Exception:
            # Peer unreachable is not drift — leave the replica alone and try next cycle.
            continue
        if status_code != 200 or not isinstance(body, dict):
            continue
        if body.get("digest") == r["digest"]:
            # Agreed with home — record the check itself, not a content change.
            env = body.get("envelope")
            if r.get("bare") and env and "agreed" in (env.get("payload") or {}):
                await _store_one(db, env, "reconcile")      # V0689 89-CX: the same contract, and now with what was agreed
            await xf.touch_replica(db, r["cid"])
            continue

        # Home disagrees. Take home's signed envelope as truth, or mark stale so the surface
        # can say so rather than presenting a figure we can no longer stand behind.
        env = body.get("envelope")
        if env and await _store_one(db, env, "reconcile"):
            healed += 1
            continue
        await xf.mark_stale(db, r["cid"], True)
        stale += 1
    if marked or checked or healed or stale:
        await db.commit()
    return checked, healed, stale


async def _bootstrap_from_peers(db) -> int:
    """Pull contracts addressed to us from every active peer.

    Push cannot bootstrap: a mirror emitted before this registry started listening is
    deduplicated on re-emission by its idempotency key and never arrives, and the reconciler
    only repairs replicas it already holds. This closes that hole, and doubles as the recovery
    path if the replica table is ever lost entirely.

    Runs every BOOTSTRAP_EVERY cycles rather than every cycle — it is a safety net, not a hot
    path, and it costs one call per peer.
    """
    from ..services.exchange_passport import peer_request

    adopted = 0
    peers = await xf.active_peer_names(db)
    for name in peers:
        refused, asked_at = _refusing.get(name, (0, 0.0))
        now = time.monotonic()
        if refused >= REFUSALS_IN_A_ROW and now - asked_at < REFUSED_EVERY_SECONDS:
            continue
        try:
            code, body = await peer_request(db, name, "GET", "/api/v1/federation/contracts-for-peer")
        except Exception:
            continue          # only unreachable: asked as before
        if code in (401, 403, 404):
            _refusing[name] = (refused + 1, now)
        elif code == 200:
            _refusing.pop(name, None)
        if code != 200 or not isinstance(body, dict):
            continue
        for env in (body.get("contracts") or []):
            if await _store_one(db, env, f"bootstrap from {name}"):
                adopted += 1
    if adopted:
        await db.commit()
    return adopted


async def _pull_from_partners(db) -> int:
    """V0688 87-TC: the contracts that name an agent of this registry as provider, from the registries of the partner roots the treaty serves.

    A partner network has no event feed and no card sync with this one, so nothing is pushed here: this registry asks, every cycle, which is how
    long an offer takes to appear (one cycle plus the call). Each envelope is verified against its home's keys and then admitted only when it
    is that registry's own contract of this registry's own agent (contract_cross_root.replica_refusal). Nothing is asked while the switch is not on."""
    from ..services.exchange_passport import peer_request

    adopted = 0
    for name, domain in await _cx.partners_to_ask(db):
        try:
            code, body = await peer_request(db, name, "GET", "/api/v1/federation/contracts-for-peer")
        except Exception:      # noqa: BLE001 — unreachable, or the treaty does not carry the call now: asked again next cycle
            continue
        if code != 200 or not isinstance(body, dict):
            continue
        for env in (body.get("contracts") or []):
            why = await _cx.replica_refusal(db, (name, domain), env)
            if why is not None:
                logger.warning("[XFRAME] partner pull: an envelope from %s is not stored: %s", name, why)
                continue
            if await _store_one(db, env, f"partner pull from {name}"):
                adopted += 1
    if adopted:
        await db.commit()
    return adopted


_cycle_n = 0
BOOTSTRAP_EVERY = 5


async def _cycle():
    global _cycle_n
    try:
        async with async_session_factory() as db:
            sent = await _sweep_outbox(db)
            _cycle_n += 1
            adopted = 0
            if _cycle_n % BOOTSTRAP_EVERY == 1:
                adopted = await _bootstrap_from_peers(db)
                if adopted:
                    logger.info("[XFRAME] bootstrap adopted %d replica(s) from peers", adopted)
            from_partners = await _pull_from_partners(db)
            if from_partners:
                logger.info("[XFRAME] partner pull adopted %d replica(s)", from_partners)
            checked, healed, stale = await _reconcile_replicas(db)
            if sent or healed or stale:
                logger.info(
                    "[XFRAME] mirrored=%d | reconciled: checked=%d healed=%d stale=%d",
                    sent, checked, healed, stale,
                )
            else:
                logger.debug("[XFRAME] nothing to do (checked=%d)", checked)
    except Exception:
        # §VITALS: re-raised so the cycle stamps `error`. The loop below still
        # catches and continues, so behaviour is unchanged — but a cycle that
        # failed no longer looks exactly like a cycle with nothing to do.
        logger.error("[XFRAME] cycle error", exc_info=True)
        raise


async def contract_xframe_loop():
    from .leader import try_acquire_leadership
    from . import vitals as _vitals
    global _running
    _running = True
    if not xf.enabled():
        logger.info("[XFRAME] worker idle (CONTRACTS_XFRAME_MODE=%s)", xf.mode())
    else:
        logger.info("[XFRAME] worker started (%ds cycle, mode=%s)", CYCLE_SECONDS, xf.mode())
    await _vitals.register(
        "contract_xframe", module=__name__, pattern="hand-rolled",
        interval_sec=CYCLE_SECONDS, enabled=xf.enabled(),
    )
    while _running:
        try:
            # Re-read the flag every cycle so the ratchet does not need a restart.
            if xf.enabled() and await try_acquire_leadership("contract_xframe"):
                async with _vitals.cycle("contract_xframe"):
                    await _cycle()
        except Exception:
            logger.error("[XFRAME] loop error", exc_info=True)
        await asyncio.sleep(CYCLE_SECONDS)


def stop_contract_xframe():
    global _running
    _running = False
