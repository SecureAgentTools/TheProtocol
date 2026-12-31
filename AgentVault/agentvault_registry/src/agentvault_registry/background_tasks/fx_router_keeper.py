"""FX-router liquidity keeper + dead-letter auto-refund (AAA+ op→op FX, migration 0085).

The op→op FX route's `@fx_router` is an FX-settlement **suspense (nostro)** account; the
`@fx_reserve` AMM is its **funding pool**. Per controlled traces the router nets EXACTLY 0
per successful route and fees are collected correctly — there is no leak. But it is ONE
shared suspense account, so under concurrency the booth source-lock (`@fx_router →
@fx_reserve`) can transiently outrun the ingress on the shared balance → `Insufficient
balance` → the route fails (the op→op sim's 77%). Real FX settlement runs *automated
liquidity management* on funded suspense accounts (they are deliberately NOT zero-balance).

This leader-elected worker, on each reserve frame (registry-a AVT / frame-c BVT):
  1. **Liquidity:** keeps `@fx_router` liquid within `[min, target, max]` watermarks against
     the `@fx_reserve` pool (Δ-neutral — never treasury, unless `source='treasury'`). Below
     `min` → draw to `target`; above `max` (>0) → sweep excess back to the reserve.
  2. **Dead-letter auto-refund:** processes `fx_route_dead_letters` rows (funds parked by a
     failed-compensation route) → refunds the ORIGINAL SENDER 1:1, retry-until-settled;
     last-resort sweep to the reserve after `dead_letter_max_retries`.

Gating: master env `FX_ROUTER_KEEPER_ENABLED` (default false / opt-in, set on reserve frames
only) AND the DB `fx_router_keeper_config.enabled` toggle (FX Desk-editable). Both must be on.
Config is read every cycle so the FX Desk can enable/retune live without a redeploy.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import time
import uuid
from datetime import timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Optional

from sqlalchemy import select, text

from ..core.peer_credentials import EITHER, PeerAddress, is_partner, peer_headers
from ..database import get_db_context
from ..services import open_transfers, silence
from ._worker_base import BackgroundWorker

logger = logging.getLogger(__name__)

try:
    from prometheus_client import Counter as _Counter, Gauge as _Gauge
    FXK_MOVES = _Counter("fx_router_keeper_moves_total",
                         "FX router keeper liquidity moves", labelnames=["frame", "action"])
    FXK_REFUNDS = _Counter("fx_router_keeper_dead_letter_total",
                           "FX router keeper dead-letter resolutions", labelnames=["frame", "result"])
    FXK_LIQUID = _Gauge("fx_router_keeper_liquid", "FX router liquid balance", labelnames=["frame"])
except Exception:
    FXK_MOVES = FXK_REFUNDS = FXK_LIQUID = None


# 90-HS: what a held route's note says of its two-phase transfer (routers/teg_integration writes these sentences). A re-delivery
# that was a local transfer names a key instead of a transfer and is not read here.
_HELD_EGRESS_NOTE = re.compile(r"the 2PC egress's outcome is not known \(transfer_id=(?P<id>[^,)\s]+), target (?P<target>[^,)\s]+)"
                               r"(?:, (?P<converted>converted|not converted))?\)")
_HELD_REDELIVERY_NOTE = re.compile(r"the re-delivery's outcome is not known \((?P<id>(?!key )[^)\s]+)\)")
_HELD_EGRESS_PHASES = ("egress_2pc_unknown", "redelivery_unknown")


def _held_transfer(phase: str, note: str):
    """(transfer id, target ledger or None, converted or None when the note does not say) of a held route, or None."""
    if phase == "egress_2pc_unknown":
        m = _HELD_EGRESS_NOTE.search(note or "")
        if m is None:
            return None
        said = m.group("converted")
        return m.group("id"), m.group("target"), None if said is None else said == "converted"
    m = _HELD_REDELIVERY_NOTE.search(note or "")
    return (m.group("id"), None, True) if m else None      # only a parked, converted route is delivered again


def _truthy(v: str) -> bool:
    return (v or "").strip().lower() in ("1", "true", "yes", "on")


# ── §FXSELFHEAL (2026-08-10) — remote parked-route recovery, DESTINATION side ─────────
# The origin frame cannot refund a `post_conversion_remote` row: the converted funds are at
# THIS frame's @fx_router. Recovery is re-delivery here. Each cycle the keeper pulls its own
# workload from the origin peers' /federation/fx/parked-at, drives each row through the
# origin's claim→resolve CAS, and delivers with the stable `fxroute:{id}:recovery` memo.
#
# THREE guards, each earned on 2026-08-10:
#   1. claim CAS (origin side)  — the sweep rail has NO per-route idempotency; the row's
#      pending→sweeping transition is the mutual exclusion between the keeper, the manual
#      runbook, and any peer. A concurrent sweeper was observed live that day.
#   2. local delivery ledger    — `fx_route_deliveries`; two routes had ALREADY been paid
#      (egress COMPLETED 4-6 s after the origin's dead-letter write). An age gate cannot see
#      that class. Checked BEFORE claiming; a lookup failure FAILS CLOSED (skip, never sweep).
#   3. single-writer Redis lock — one keeper instance moves money at a time, fleet-wide.
# Mode gate: FX_REMOTE_RECOVERY_MODE ∈ off | endpoints | keeper | on   (default off = inert).
_RR_LOCK_KEY = "fx_remote_recovery:writer"


def _rr_mode() -> str:
    return (os.getenv("FX_REMOTE_RECOVERY_MODE", "off") or "off").strip().lower()


def _rr_keeper_enabled() -> bool:
    return _rr_mode() in ("keeper", "on")


def _rr_min_age_sec() -> int:
    try:
        return max(300, int(os.getenv("FX_REMOTE_RECOVERY_MIN_AGE_SEC", "900") or 900))
    except (TypeError, ValueError):
        return 900


def _rr_batch() -> int:
    try:
        return max(1, min(100, int(os.getenv("FX_REMOTE_RECOVERY_BATCH", "10") or 10)))
    except (TypeError, ValueError):
        return 10


def _D(v, default="0") -> Decimal:
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(default)


async def peer_client(peer):
    """Outbound peer-authenticated client + base URL, mirroring federation_sync's
    contract exactly (mTLS SVID for https, license/internal-secret headers for http)."""
    import httpx
    from ..identity import svid_client
    from ..routers.teg_integration import _to_internal_mtls_url
    base = _to_internal_mtls_url((peer.base_url or "").rstrip("/"))
    if not base:
        return None, "no base_url"
    cfg: Dict[str, Any] = {"timeout": 20.0}
    headers = {}
    if base.startswith("https://"):
        cert_config = svid_client.get_client_cert_config(target_url=base)
        if not cert_config:
            # Return a REASON, never a silent skip: an inert keeper that cannot
            # authenticate must not be indistinguishable from a healthy idle one.
            # (Observed 2026-08-10 in a cold one-shot process, where the SVID cache
            # the running app warms at startup is empty.)
            return None, "no mTLS client cert available"
        cfg.update(cert_config)
    else:
        headers = peer_headers(PeerAddress(base, peer), EITHER, blanks=True)
    if headers:
        cfg["headers"] = headers
    from ..core import peer_reader
    return peer_reader.client("fx_router_keeper_peer", cls="A1", mode="row", **cfg), base


async def end_not_sent(db, route_id: str, tx: str) -> None:
    """90-HS: the route's units have gone out: the record that stood open for them since its own transfer moved nothing ends,
    with the transfer that carried them. Best effort, as the delivery record written beside it."""
    from ..routers.teg_integration import EGRESS_NOT_SENT_PHASE
    try:
        await db.execute(text(
            "UPDATE fx_route_dead_letters SET status = 'delivered', resolution_tx = :tx, resolved_at = now(), last_error = NULL "
            "WHERE route_id = :rid AND status = 'pending' AND phase = :phase"),
            {"rid": route_id, "tx": tx or None, "phase": EGRESS_NOT_SENT_PHASE})
        await db.commit()
    except Exception as e:  # noqa: BLE001
        logger.error(f"[fxselfheal] route={route_id}: its open record could not be ended: {type(e).__name__}: {e}")
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001
            pass


async def resolve_at_origin(client, base: str, body: Dict[str, Any], errors: Optional[list] = None) -> bool:
    """Tell a paying frame what became of its parked route. True: it took it, or its row no longer waits for this (409). False: it has to
    be told again."""
    rid = str(body.get("route_id") or "")
    try:
        r = await client.post(f"{base}/api/v1/federation/fx/parked-resolve", json=body)
        if r.status_code != 200 and errors is not None:
            errors.append(f"{rid[:8]}: resolve HTTP {r.status_code}")
        return r.status_code in (200, 409)
    except Exception as e:  # noqa: BLE001
        if errors is not None:
            errors.append(f"{rid[:8]}: resolve {str(e)[:80]}")
        return False


def resolution(router_did: str, rid: str, outcome: str, tx: str = "", err: str = "", credited: str = "") -> Dict[str, Any]:
    """The body of /fx/parked-resolve."""
    body: Dict[str, Any] = {"route_id": rid, "router_did": router_did, "outcome": outcome}
    if outcome in ("swept", "delivered"):
        body["resolution_tx"] = tx
        if credited:
            body["credited"] = credited      # an older paying frame ignores it
    if err:
        body["error"] = err[:480]
    return body


async def tell_origin(db, peer_name: str, router_did: str, rid: str, outcome: str, *, tx: str = "", err: str = "",
                      credited: str = "") -> bool:
    """91-SR: what became of a second delivery whose request is gone, told to the paying frame it was for (by its ACTIVE peer row)."""
    from .. import models
    peer = (await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.name == peer_name,
                                                              models.PeerRegistry.status == "ACTIVE"))).scalars().first()
    if peer is None:
        return False
    client, base = await peer_client(peer)
    if client is None:
        return False
    async with client:
        return await resolve_at_origin(client, base, resolution(router_did, rid, outcome, tx=tx, err=err, credited=credited))


class FxRouterKeeper(BackgroundWorker):
    worker_id = "fx_router_keeper"
    leader_key = "fx_router_keeper:leader"
    interval_sec = 60
    cold_start_delay_sec = 20

    def __init__(self) -> None:
        super().__init__()
        self._frame = os.getenv("REGISTRY_NAME", "registry-a")
        self._last_action: Dict[str, Any] = {}
        # 91-QR: the returns that wait for a silent registry, by route: (next try, last try, its address); this worker's
        # memory only, so after a restart each is tried at once
        self._waits: Dict[str, tuple] = {}

    # ── gating ────────────────────────────────────────────────────────────────
    def _should_run(self) -> bool:
        if not (os.getenv("FX_ROUTER_DID", "") or "").strip():
            return False  # only reserve frames hold an @fx_router
        if not _truthy(os.getenv("FX_ENABLED", "false")):
            return False  # FX booth must be live (excludes Frame B)
        # §FXSELFHEAL: remote recovery is its OWN reason to run. A frame can hold parked
        # funds for remote origins without running the liquidity manager, so the worker
        # starts when EITHER half is enabled and each half re-checks its own gate.
        if _truthy(os.getenv("FX_ROUTER_KEEPER_ENABLED", "false")):
            return True
        if _rr_keeper_enabled():
            return True
        # §FXSTRAND-2 (2026-09-07, agentvault2-eb's measurement): the SAME carve-out, third half.
        # A FRAME THAT CAN PARK MUST BE ABLE TO UNPARK, whatever its float manager is doing. Route 511e702c sat `pending / retries 0`
        # for nine minutes with 1.99 at the router and the sender 48 of 50, because this worker
        # returned here before registering: `/admin/workers/status` listed no fx_router_keeper at all,
        # and ABSENT reads exactly like NO SUCH WORKER. The refund half re-checks its own switch
        # below; the drain is a no-op read (`{"pending": 0}`) on a frame with nothing parked.
        return _truthy(os.getenv("FX_ROUTE_ENABLED", "false"))

    async def _load_config(self, db):
        from .. import models
        return (await db.execute(
            select(models.FxRouterKeeperConfig).where(models.FxRouterKeeperConfig.id == "singleton")
        )).scalar_one_or_none()

    # ── cycle ─────────────────────────────────────────────────────────────────
    async def _cycle_once(self) -> None:
        async with get_db_context() as db:
            cfg = await self._load_config(db)
            # 90-HS: first, so that a route this frame held is ended, or given back to its way, before the passes below look
            eg_stats = await self._held_egress_step(db)
            if cfg is None or not cfg.enabled:
                # §FXSELFHEAL — remote recovery does NOT depend on the liquidity config row:
                # a frame can hold other frames' parked funds while its own float manager is
                # off (and frame-c's config row is exactly that case).
                rr_only = {}
                if _rr_keeper_enabled():
                    try:
                        rr_only = await self._process_remote_parked(db, cfg)
                    except Exception as e:  # noqa: BLE001
                        logger.error(f"[fxselfheal] cycle error: {e}")
                        rr_only = {"error": str(e)[:200]}
                # §FXSTRAND-2: the dead-letter drain does NOT depend on the liquidity config either.
                # `dead_letter_refund_enabled` is its OWN column and defaults TRUE, so a frame reads
                # as configured-for-refunds while `enabled=False` silenced it — which is how 1.99 sat
                # parked with `dead_letter_refund_enabled: true` beside it. The liquidity switch gates
                # MOVING TREASURY MONEY; returning someone's own parked funds is not that decision.
                dl_only = {}
                if cfg is None or cfg.dead_letter_refund_enabled:
                    try:
                        dl_only = await self._process_dead_letters(db, cfg)
                    except Exception as e:  # noqa: BLE001 — never let the drain break the cycle
                        logger.error(f"[fxdl] drain error (liquidity off): {e}")
                        dl_only = {"error": str(e)[:200]}
                hs_only = await self._held_swaps_step(db, cfg)
                self._stats = {"enabled": False,
                               "reason": "config disabled" if cfg else "no config row", "held_egress": eg_stats,
                               "dead_letters": dl_only, "remote_recovery": rr_only, "held_swaps": hs_only}
                return
            try:
                iv = int(cfg.check_interval_sec or 60)
                if iv >= 10:
                    self.interval_sec = iv
            except Exception:
                pass

            liq_stats = await self._manage_liquidity(db, cfg)
            dl_stats = {}
            if cfg.dead_letter_refund_enabled:
                dl_stats = await self._process_dead_letters(db, cfg)
            rr_stats = {}
            if _rr_keeper_enabled():
                try:
                    rr_stats = await self._process_remote_parked(db, cfg)
                except Exception as e:  # noqa: BLE001 — never let recovery break liquidity
                    logger.error(f"[fxselfheal] cycle error: {e}")
                    rr_stats = {"error": str(e)[:200]}
            hs_stats = await self._held_swaps_step(db, cfg)

            self._stats = {
                "enabled": True, "frame": self._frame,
                "currency": self._currency(),
                "target_float": str(cfg.target_float), "min_float": str(cfg.min_float),
                "max_float": str(cfg.max_float), "source": cfg.source,
                "liquidity": liq_stats, "dead_letters": dl_stats, "held_egress": eg_stats,
                "remote_recovery": rr_stats, "held_swaps": hs_stats,
                "last_action": self._last_action,
            }

    def _currency(self) -> str:
        try:
            from ..routers.teg_integration import _local_frame_currency
            return _local_frame_currency()
        except Exception:
            return "AVT"

    async def _router_liquid(self, db) -> tuple:
        from ..routers.teg_integration import _fx_router_liquid
        return await _fx_router_liquid(db)  # (router_did, Decimal|None, agent)

    # ── PART 1: liquidity management vs the @fx_reserve pool ─────────────────────
    async def _manage_liquidity(self, db, cfg) -> Dict[str, Any]:
        from ..routers.teg_integration import _fx_teg_move, _fund_agent_from_treasury_internal, TreasuryFundAgentRequest
        target = _D(cfg.target_float); lo = _D(cfg.min_float); hi = _D(cfg.max_float)
        cap = _D(cfg.max_move_per_cycle)
        router_did, liquid, _agent = await self._router_liquid(db)
        if liquid is None:
            return {"action": "skip", "reason": "router balance unavailable", "router_did": router_did}
        if FXK_LIQUID is not None:
            try: FXK_LIQUID.labels(frame=self._frame).set(float(liquid))
            except Exception: pass
        if target <= 0:
            return {"action": "skip", "reason": "target_float=0 (unconfigured)", "liquid": str(liquid)}

        teg_base = os.environ.get("TEG_API_BASE_URL", "http://teg-layer:8080")
        admin_key = os.environ.get("TEG_ADMIN_API_KEY", "")
        ccy = self._currency()

        # TOP-UP: liquid below the low watermark → draw to target
        if lo > 0 and liquid < lo:
            need = target - liquid
            if cap > 0:
                need = min(need, cap)
            if need <= 0:
                return {"action": "noop", "liquid": str(liquid)}
            try:
                if (cfg.source or "fx_reserve") == "treasury":
                    req = TreasuryFundAgentRequest(target_agent_did=router_did, amount=str(need),
                                                   reason="fx_router_keeper_topup")
                    await _fund_agent_from_treasury_internal(db, req, actor_label="fx_router_keeper")
                else:
                    r = await _fx_teg_move(teg_base, admin_key, from_did="@fx_reserve", to_did=router_did,
                                           amount=need, reason="fx_router_keeper_topup",
                                           idem_key=str(uuid.uuid4()))
                    if r.status_code != 200:
                        return {"action": "topup_failed", "need": str(need), "detail": r.text[:160]}
                self._last_action = {"action": "topup", "amount": str(need), "from": cfg.source, "to": router_did}
                if FXK_MOVES is not None:
                    try: FXK_MOVES.labels(frame=self._frame, action="topup").inc()
                    except Exception: pass
                logger.info(f"[fx_router_keeper] TOPUP {need} {ccy} {cfg.source}→@fx_router "
                            f"(liquid {liquid}→~{target})")
                return {"action": "topup", "amount": str(need), "from": cfg.source,
                        "liquid_before": str(liquid), "target": str(target)}
            except Exception as e:
                logger.error(f"[fx_router_keeper] topup error: {e}")
                return {"action": "topup_error", "error": str(e)[:160]}

        # SWEEP: liquid above the high watermark → return excess to the @fx_reserve pool.
        # ONLY in source='fx_reserve' mode: in 'treasury' mode the float is operational capital,
        # so pushing it into the AMM pool would inflate the pool / move the rate — never do that.
        # (treasury-mode excess is left as residue; the FX Desk manual sweep / dead-letter refund
        # reclaim it.)
        if hi > 0 and liquid > hi and (cfg.source or "treasury") == "fx_reserve":
            excess = liquid - target
            if cap > 0:
                excess = min(excess, cap)
            if excess <= 0:
                return {"action": "noop", "liquid": str(liquid)}
            try:
                r = await _fx_teg_move(teg_base, admin_key, from_did=router_did, to_did="@fx_reserve",
                                       amount=excess, reason="fx_router_keeper_sweep",
                                       idem_key=str(uuid.uuid4()))
                if r.status_code != 200:
                    return {"action": "sweep_failed", "excess": str(excess), "detail": r.text[:160]}
                self._last_action = {"action": "sweep", "amount": str(excess), "to": "@fx_reserve"}
                if FXK_MOVES is not None:
                    try: FXK_MOVES.labels(frame=self._frame, action="sweep").inc()
                    except Exception: pass
                logger.info(f"[fx_router_keeper] SWEEP {excess} {ccy} @fx_router→@fx_reserve "
                            f"(liquid {liquid}→~{target})")
                return {"action": "sweep", "amount": str(excess), "liquid_before": str(liquid),
                        "target": str(target)}
            except Exception as e:
                logger.error(f"[fx_router_keeper] sweep error: {e}")
                return {"action": "sweep_error", "error": str(e)[:160]}

        return {"action": "in_band", "liquid": str(liquid), "min": str(lo), "max": str(hi)}

    # ── PART 2: dead-letter auto-refund to the original sender ───────────────────
    async def _process_dead_letters(self, db, cfg) -> Dict[str, Any]:
        from .. import models
        from ..routers.teg_integration import (
            _fx_route_1to1_2pc, _fx_route_find_active_peer, _resolve_receiver_registry, _fx_teg_move,
            _resolve_peer_currency, _fx_dead_letter_refund_amounts, _fee_collector_distribute, _leg_moved_nothing,
            _LegError, _leg_not_this_trys, FX_FEES_NOT_BACK,
        )
        # cfg may be None (no config row) — the drain is reachable without one since §FXSTRAND-2,
        # and the model's own default for this column is 8.
        max_retries = int((getattr(cfg, "dead_letter_max_retries", None) if cfg else None) or 8)
        # §FXDL (2026-07-28) — PHASE GUARD. This loop refunds the origin sender FROM THE LOCAL
        # @fx_router. That is only correct when the parked funds are actually HERE, which is true
        # for `pre_conversion` (the route died before the currency boundary, money never left).
        #
        # A `post_conversion` dead-letter is the opposite case: the FX core swap SUCCEEDED and the
        # converted funds are parked at the DESTINATION frame's @fx_router. Refunding those from
        # this frame would pay the sender while the converted money still sits on the far side —
        # value created out of nothing, and the supply invariant would (correctly) scream.
        # The model has always allowed phase='post_conversion'; this loop never distinguished it,
        # so the guard is written explicitly rather than left to the fact that nobody writes those
        # rows yet. Recovery for that phase is RE-DELIVERY on the far frame, never a local refund.
        # §REPATLANE-2 (V0603): an ALLOWLIST. `pre_conversion` rows are refunded; `egress_unknown` rows (a local egress
        # whose outcome was not known) are finished forward under the egress's own idempotency key; every other phase
        # (post_conversion*, swap_unknown, egress_2pc_unknown, anything newer) is never refunded from here.
        # 91-SR: a pass knows the letters by their ids only and reads each one when its turn comes
        refs = (await db.execute(
            select(models.FxRouteDeadLetter.id)
            .where(models.FxRouteDeadLetter.status == "pending")
            .where(models.FxRouteDeadLetter.phase.in_(("pre_conversion", "egress_unknown")))
            .order_by(models.FxRouteDeadLetter.created_at).limit(200)
        )).scalars().all()
        if not refs:
            return {"pending": 0}

        router_did = (os.getenv("FX_ROUTER_DID", "") or "").strip()
        router_agent = (await db.execute(
            select(models.Agent).where(models.Agent.did == router_did)
        )).scalar_one_or_none()
        if router_agent is None:
            return {"pending": len(refs), "reason": "router agent missing"}

        teg_base = os.environ.get("TEG_API_BASE_URL", "http://teg-layer:8080")
        admin_key = os.environ.get("TEG_ADMIN_API_KEY", "")
        refunded = swept = failed = delivered = held = taken = 0
        silent_now: set = set()      # 91-QR: the registries that gave no answer in this pass: each is asked once
        for ref in refs:
            # 91-QR: a return that waits for a silent registry does not stand in the way of the others: 20 are taken
            if taken >= 20:
                break
            try:
                async with self._at_its_turn(ref) as (db, dl):      # the letter's own session
                    if dl is None or dl.status != "pending" or dl.phase not in ("pre_conversion", "egress_unknown"):
                        continue
                    if await self._still_waits(dl.route_id):
                        continue
                    taken += 1
                    if dl.phase == "egress_unknown":
                        # the letter stays locked while the ledger is asked and the send is made (both under one key): another
                        # keeper passes it by
                        dl = await self._letter(db, ref, lock=True)
                        if dl is None or dl.status != "pending" or dl.phase != "egress_unknown":
                            continue
                        outcome = await self._finish_unknown_egress(db, dl, router_agent, router_did, max_retries)
                        delivered += outcome == "delivered"
                        failed += outcome == "failed"
                        await db.commit()
                        continue
                    # 91-SR: a return that left and whose end nobody wrote down is still out (its row), and the job reads what became of
                    # it. While anything of the route is open the letter is left alone
                    if await open_transfers.open_for_route(db, dl.route_id, router_did):
                        continue
                    # resolve the original sender's home TEG (refund target)
                    rtid = dl.origin_teg_id; rrid = dl.origin_registry_id
                    if not rtid:
                        rtid, rrid = await _resolve_receiver_registry(db, dl.origin_did)
                    recv_peer = await _fx_route_find_active_peer(db, rrid) if rrid else None
                    from ..services.chat_federation import public_form
                    base = public_form(str(getattr(recv_peer, "base_url", "") or ""))      # the key the room lines use too
                    if rrid and rrid in silent_now:
                        self._wait(dl, base)      # this pass has asked its registry already
                        continue
                    ok = err = None
                    # §FXPOSTCONV (2026-09-26): the refund is 1:1 in THIS row's currency. An origin whose home holds
                    # another currency cannot take it (its TEG refuses: measured on the sandbox pair every night since
                    # 09-23, one row a night, 8 retries refused, then 'failed'). Such a row is money an older far frame
                    # parked AFTER a conversion; it needs re-delivery to its receiver, never this refund. So no leg is
                    # attempted and the row says why, once.
                    try:
                        o_ccy = await _resolve_peer_currency(db, target_peer=recv_peer) if recv_peer is not None else None
                    except Exception:  # noqa: BLE001 (unknown currency: the refund decides as before)
                        o_ccy = None
                    if o_ccy and dl.currency and str(o_ccy).upper() != str(dl.currency).upper():
                        if not await self._still_as_read(db, dl):
                            continue
                        dl.status = "failed"
                        dl.last_error = (f"not refundable here: the origin's home holds {o_ccy} and this row {dl.currency} "
                                         f"(money parked after a conversion: re-deliver to the receiver)")[:480]
                        failed += 1
                        logger.error(f"[fx_router_keeper] dead-letter route={dl.route_id}: {dl.last_error}")
                        await db.commit()
                        if FXK_REFUNDS is not None:
                            try: FXK_REFUNDS.labels(frame=self._frame, result="cross_currency").inc()
                            except Exception: pass
                        continue
                    # §REPATLANE-6 (V0606): the payer is made whole. What the router holds is what the ingress leg
                    # credited of the payer's payment, and the refund leg costs a fee too: this frame's fee collector pays
                    # the router the difference first (fee-free, under the route's own key, so a pass that sends again
                    # never pays it twice), and the refund sends enough for the payer's TEG to credit the whole payment.
                    # A top-up whose outcome is not known is asked again next pass before anything is sent; one the TEG
                    # refused leaves the refund as it was (the money, without its fees).
                    send_amount, top_up = _fx_dead_letter_refund_amounts(dl.amount)
                    fees_note = ""
                    if rtid and top_up > 0:
                        t_tx, t_refused, t_why = await _fee_collector_distribute(
                            f"fxroute:{dl.route_id}:dead-letter-fees", router_did, top_up,
                            f"dead-letter-fees:route-{dl.route_id}")
                        if not t_tx and not t_refused:
                            if not await self._still_as_read(db, dl):
                                continue
                            dl.last_error = (f"the fees' top-up ({top_up}) for this refund was not answered ({t_why}): "
                                             f"asked again next pass under fxroute:{dl.route_id}:dead-letter-fees")[:480]
                            logger.warning(f"[fx_router_keeper] dead-letter route={dl.route_id}: {dl.last_error}")
                            await db.commit()
                            continue
                        if not t_tx:
                            send_amount = Decimal(str(dl.amount))
                            fees_note = f" ({FX_FEES_NOT_BACK}: {t_why})"
                    row_id = None
                    if rtid:
                        # 91-SR: its row stands before it leaves, as before a second delivery
                        row_id = open_transfers.route_row_id(dl.route_id, "dead-letter-refund")
                        ok, err, _credited, tx = await _fx_route_1to1_2pc(
                            db, sender_agent=router_agent, sender_did=router_did, receiver_did=dl.origin_did,
                            amount=str(send_amount), target_teg_id=rtid, target_registry_id=rrid,
                            target_peer=recv_peer, memo=f"fxroute:{dl.route_id}:dead-letter-refund",
                            listed={"rail": open_transfers.RAIL_DELIVERY, "row_id": row_id, "letter": dl.id,
                                    "send": {"route_id": dl.route_id, "kind": "dead-letter-refund"}})
                    else:
                        ok, err = False, _LegError(f"cannot resolve origin {dl.origin_did}", nothing_moved=True)
                    if not ok and _leg_not_this_trys(err):
                        continue      # 91-SR: another try's return is out, or the letter has ended: nothing is touched or counted
                    if not ok and _leg_moved_nothing(err) and silence.LEDGER_NO_ANSWER in str(err):
                        # 91-QR: nobody answered. Silence is no try: it does not count, the return waits, longer the older it is
                        if row_id:
                            await open_transfers.close_nothing_moved(row_id, leg=tx)
                        silent_now.add(rrid)
                        if base:
                            await silence.heard_nothing(base)
                        if not await self._still_as_read(db, dl):
                            continue
                        age = (_now() - _aware(dl.created_at)).total_seconds()
                        if age >= silence.days() * 86400:
                            dl.status = "failed"
                            dl.last_error = (f"the other registry has not answered for {silence.days():g} days: {err}")[:480]
                            self._waits.pop(dl.route_id, None)
                            failed += 1
                            logger.error(f"[fx_router_keeper] dead-letter route={dl.route_id}: {dl.last_error}; funds remain at "
                                         f"{router_did}; escalate to FX Desk manual sweep")
                        else:
                            dl.last_error = (f"the other registry does not answer; the return waits and is tried again: {err}")[:480]
                            self._wait(dl, base)
                            logger.warning(f"[fx_router_keeper] dead-letter route={dl.route_id}: {dl.last_error}")
                        await db.commit()
                        if FXK_REFUNDS is not None:
                            try: FXK_REFUNDS.labels(frame=self._frame, result="failed" if dl.status == "failed" else "retry").inc()
                            except Exception: pass
                        continue
                    self._waits.pop(dl.route_id, None)
                    if ok or (_leg_moved_nothing(err) and base):
                        await self._answered(db, base)      # an answer, whatever it says
                    if ok:
                        await open_transfers.end_within(db, row_id)     # the row goes as the letter ends, in one transaction
                    elif row_id and _leg_moved_nothing(err):
                        await open_transfers.close_nothing_moved(row_id, leg=tx)     # nothing left: the letter waits for its next pass
                    if not await self._still_as_read(db, dl):
                        await db.rollback()      # somebody else ended the letter: this pass writes nothing
                        continue
                    if ok:
                        dl.status = "refunded"; dl.resolution_tx = tx; dl.resolved_at = _now()
                        dl.last_error = fees_note.strip(" ()")[:480] or None
                        refunded += 1
                        logger.info(f"[fx_router_keeper] dead-letter REFUNDED route={dl.route_id} "
                                    f"{send_amount} {dl.currency} → {dl.origin_did} (tx={tx}){fees_note}")
                    elif not _leg_moved_nothing(err):
                        # §REPATLANE-6 (V0606): a refund leg whose outcome is not known may have refunded the origin;
                        # sending it again next pass could refund twice. 91-SR: its row stays, and the job reads what became of it
                        dl.last_error = (f"the refund leg fxroute:{dl.route_id}:dead-letter-refund ({send_amount}) ended "
                                         f"(outcome not known): {err}; its row is read before it is sent again")[:480]
                        held += 1
                        logger.error(f"[fx_router_keeper] dead-letter route={dl.route_id}: {dl.last_error}")
                    else:
                        dl.retries = (dl.retries or 0) + 1
                        dl.last_error = (err or "refund failed")[:480]
                        if dl.retries >= max_retries:
                            # Exhausted auto-refund retries → escalate for MANUAL review (FX Desk). Do NOT
                            # auto-move the funds: pre-conversion residue is the ORIGINAL SENDER's money, not
                            # pool capital: an admin decides (re-refund / pool-return / treasury). The funds
                            # remain safely parked at @fx_router; the residue-sweep button can place them.
                            dl.status = "failed"
                            failed += 1
                            logger.error(f"[fx_router_keeper] dead-letter FAILED after {dl.retries} retries "
                                         f"route={dl.route_id} {dl.amount} {dl.currency}; funds remain at "
                                         f"{router_did}; escalate to FX Desk manual sweep")
                    await db.commit()
                    if FXK_REFUNDS is not None:
                        try:
                            FXK_REFUNDS.labels(frame=self._frame,
                                               result=dl.status if dl.status in ("refunded", "swept", "failed") else "retry").inc()
                        except Exception: pass
            except Exception as e:  # noqa: BLE001 (the letter's session is closed and rolled back)
                logger.error(f"[fx_router_keeper] dead-letter error letter={getattr(ref, 'route_id', ref)}: {e}")
        return {"pending": len(refs), "refunded": refunded, "swept": swept, "failed": failed,
                "delivered": delivered, "held": held}

    @contextlib.asynccontextmanager
    async def _at_its_turn(self, ref):
        """91-SR: one letter of a pass, read when its turn comes and in a session of its own: what another keeper or the job did
        to it since the pass began is seen, and an error at one letter never reaches the next."""
        async with get_db_context() as own:
            yield own, await self._letter(own, ref)

    async def _letter(self, db, ref, *, lock: bool = False):
        """The letter as it stands now, or None. With `lock` it stays locked to the next commit, and is None where another holds it."""
        from .. import models
        q = select(models.FxRouteDeadLetter).where(models.FxRouteDeadLetter.id == ref).execution_options(populate_existing=True)
        if lock:
            q = q.with_for_update(skip_locked=True)
        return (await db.execute(q)).scalar_one_or_none()

    async def _still_as_read(self, db, dl) -> bool:
        """91-SR: a letter is written only while it still has the status and phase it was read with: no such row means that somebody
        else ended it or gave it another way. Asked before the object is changed; the letter stays locked to the writer's commit."""
        from .. import models
        D = models.FxRouteDeadLetter
        now = (await db.execute(select(D.status, D.phase).where(D.id == dl.id).with_for_update())).first()
        return now is not None and now.status == dl.status and now.phase == dl.phase

    async def _still_waits(self, route_id: str) -> bool:
        """91-QR: is this return waiting for a silent registry? Its wait ends with its time, or when the registry answered
        or called since the last try (silence.woke_at)."""
        wait = self._waits.get(route_id)
        if wait is None:
            return False
        next_at, tried_at, base = wait
        if time.time() >= next_at:
            return False
        return not (base and await silence.woke_at(base) > tried_at)

    def _wait(self, dl, base: str) -> None:
        age = (_now() - _aware(dl.created_at)).total_seconds()
        now = time.time()
        self._waits[dl.route_id] = (now + silence.gap_s(age), now, base)

    async def _answered(self, db, base: str) -> None:
        """91-QR: a registry that answers after silence: what waits for it is due at once."""
        if base and await silence.heard(base):
            from ..services.chat_federation import due_now
            await due_now(db, base)

    async def _held_egress_step(self, db) -> Dict[str, Any]:
        """90-HS: the routes held because a two-phase egress's answer, or a re-delivery's, was lost. No money moves here, so no
        switch of the float manager governs it; its own step, and it never breaks the cycle."""
        try:
            return await self._end_held_egress(db)
        except Exception as e:  # noqa: BLE001
            logger.error(f"[fx_router_keeper] held egress step error: {type(e).__name__}: {e}")
            try:
                await db.rollback()      # the passes after this one use the same session
            except Exception:  # noqa: BLE001
                pass
            return {"error": str(e)[:200]}

    async def _end_held_egress(self, db) -> Dict[str, int]:
        """A letter of phase egress_2pc_unknown or redelivery_unknown names its transfer. This frame's own ledger's record of it
        ends the hold: arrived - the delivery is written here (with the events the lost answer never wrote), and the paying
        network's letter is then ended by the recovery pass as already delivered; nothing moved - a converted route goes back to
        its delivery from the paying network's letter, an unconverted one to the refund; anything else waits and is asked again.
        Never a second credit. Each letter is counted as asked before it is read, so the ones asked most often come last (also
        one whose reading fails); a pass stops at the first one the ledger's record could not be read for."""
        from .. import models
        from ..routers.teg_integration import ledger_record, record_outcome
        refs = (await db.execute(
            select(models.FxRouteDeadLetter.id)
            .where(models.FxRouteDeadLetter.status == "pending")
            .where(models.FxRouteDeadLetter.phase.in_(_HELD_EGRESS_PHASES))
            .order_by(models.FxRouteDeadLetter.retries, models.FxRouteDeadLetter.created_at).limit(20)
        )).scalars().all()
        if not refs:
            return {}
        out = {"arrived": 0, "not_sent": 0, "waiting": 0}
        for ref in refs:
            silent = False
            try:
                async with self._at_its_turn(ref) as (own, dl):     # 91-SR: read at its turn
                    if dl is None or dl.status != "pending" or dl.phase not in _HELD_EGRESS_PHASES:
                        continue
                    dl.retries = (dl.retries or 0) + 1      # never its note: the note names the transfer
                    await own.commit()
                    held = _held_transfer(dl.phase, dl.last_error or "")
                    if held is None:
                        out["waiting"] += 1      # it names no transfer (or a key): read by a person
                        continue
                    transfer_id, target, converted = held
                    record = await ledger_record(transfer_id)
                    # the leg was built to end five minutes after it was sent, and the letter is written after the send
                    born = dl.created_at if dl.created_at.tzinfo else dl.created_at.replace(tzinfo=_now().tzinfo)
                    outcome = record_outcome(record, (born + timedelta(minutes=5)).isoformat())
                    done = None
                    if outcome == "arrived":
                        done = await self._held_egress_arrived(own, dl, record, transfer_id, target)
                    elif outcome == "nothing_moved" and converted is not None:
                        done = await self._held_egress_not_sent(own, dl, transfer_id, converted)
                    if done:
                        out[done] += 1
                    else:
                        out["waiting"] += 1
                        silent = not record
            except Exception as e:  # noqa: BLE001 (the letter's session is closed and rolled back; the next one is read)
                logger.error(f"[fx_router_keeper] held egress error letter={getattr(ref, 'route_id', ref)}: {type(e).__name__}: {e}")
                out["error"] = str(e)[:200]
            if silent:
                break
        return out

    async def _held_egress_arrived(self, db, dl, record: dict, transfer_id: str, target: Optional[str]) -> Optional[str]:
        """The held transfer arrived: its events (each under its own key, so this adds nothing twice), then the record of the
        delivery and the end of the letter in ONE commit (the hold is never lifted without the record that stops a re-delivery)."""
        from ..routers.teg_integration import (
            _emit_cross_registry_events, _get_local_teg_id, _resolve_receiver_registry, route_leg_memo,
        )
        amount = Decimal(str(record.get("amount") or dl.amount))
        if amount != Decimal(str(dl.amount)) or str(record.get("receiver_did") or dl.receiver_did) != str(dl.receiver_did):
            logger.error(f"[fx_router_keeper] held route {dl.route_id}: the ledger's record of {transfer_id} names another amount or "
                         f"receiver than the route's own record: it stays for a person to read")
            return None
        units = format(amount.normalize(), "f")
        leg = "recovery" if dl.phase == "redelivery_unknown" else "egress"
        memo = str(record.get("memo") or route_leg_memo(dl.route_id, leg, dl.memo or ""))
        if not target:
            target = (await _resolve_receiver_registry(db, dl.receiver_did))[0] or ""
        await _emit_cross_registry_events(dl.parked_at_did, dl.receiver_did, units, memo, transfer_id, transfer_id,
                                          _get_local_teg_id(), target)
        fee = (amount * Decimal("0.5") / Decimal("100")).quantize(Decimal("0.000001"))     # 0.5 %, as booked
        if not await self._still_as_read(db, dl):
            return None
        await db.execute(text(
            "INSERT INTO fx_route_deliveries (route_id, receiver_did, amount, currency, kind, tx_id, delivered_at) "
            "VALUES (:rid, :rcv, :amt, :ccy, :kind, :tx, now()) ON CONFLICT (route_id) DO NOTHING"),
            {"rid": dl.route_id, "rcv": dl.receiver_did, "amt": str(amount - fee), "ccy": dl.currency,
             "kind": "recovery" if leg == "recovery" else "egress", "tx": transfer_id})
        dl.status, dl.resolution_tx, dl.resolved_at, dl.last_error = "delivered", transfer_id, _now(), None
        await db.commit()
        if FXK_REFUNDS is not None:
            try: FXK_REFUNDS.labels(frame=self._frame, result="held_delivered").inc()
            except Exception: pass
        logger.warning(f"[fx_router_keeper] held route {dl.route_id}: the transfer {transfer_id} arrived; {units} {dl.currency} "
                       f"to {dl.receiver_did} are written as delivered")
        return "arrived"

    async def _held_egress_not_sent(self, db, dl, transfer_id: str, converted: bool) -> str:
        """The held transfer moved nothing and never will: the units are still at this @fx_router."""
        from ..routers.teg_integration import EGRESS_NOT_SENT_PHASE
        said = f"the two-phase transfer {transfer_id} moved nothing"
        if not await self._still_as_read(db, dl):
            return None
        if converted:
            dl.phase, dl.retries = EGRESS_NOT_SENT_PHASE, 0
            dl.last_error = f"{said}: waits for its delivery from the paying network's record of the route"
        else:
            dl.phase, dl.retries = "pre_conversion", 0
            dl.last_error = f"{said}: returned to the refund path"
        await db.commit()
        logger.warning(f"[fx_router_keeper] held route {dl.route_id}: {said}; "
                       + ("it is delivered from the paying network's record" if converted else "it is refunded"))
        return "not_sent"

    async def _end_not_sent(self, db, route_id: str, tx: str) -> None:
        await end_not_sent(db, route_id, tx)

    async def _held_swaps_step(self, db, cfg) -> Dict[str, Any]:
        """V0679 78-HS: the refund of the held swaps an admin closed as refundable, under the dead-letter drain's own switch (it returns a
        sender's own parked money, as the drain does); its own step, never inside the drain, and never breaking the cycle."""
        if cfg is not None and not cfg.dead_letter_refund_enabled:
            return {}
        try:
            max_retries = int((getattr(cfg, "dead_letter_max_retries", None) if cfg else None) or 8)
            return await self._refund_held_swaps(db, max_retries)
        except Exception as e:  # noqa: BLE001
            logger.error(f"[fx_router_keeper] held swaps step error: {e}")
            return {"error": str(e)[:200]}

    async def _refund_held_swaps(self, db, max_retries: int) -> Dict[str, int]:
        """V0679 78-HS: a held swap an admin closed as refundable on the ledger's own evidence (services/fx_held_close.py, phase
        swap_refundable: only its lock moved). The swap's OWN refund leg (fx/move from @fx_reserve to the sender, under the swap's refund
        key: the leg the swap itself runs when its credit is refused) is asked until it moves. Never a new money path: one key, so the TEG
        keeps one execution whatever the passes. V0686 86-TX: so it is asked again after an outcome that is not known, too (the TEG answers
        with the execution it has, or runs the leg), and after any number of refusals: nothing else returns these units. Those asked most
        often come last, and a pass stops at the first one left without an answer."""
        from .. import models
        from ..routers.teg_integration import _fx_move_until_known, swap_leg_keys
        refs = (await db.execute(
            select(models.FxRouteDeadLetter.id)
            .where(models.FxRouteDeadLetter.status == "pending")
            .where(models.FxRouteDeadLetter.phase == "swap_refundable")
            .order_by(models.FxRouteDeadLetter.retries, models.FxRouteDeadLetter.created_at).limit(20)
        )).scalars().all()
        out = {"refunded": 0, "held": 0, "retry": 0}
        if not refs:
            return {}
        teg_base = os.environ.get("TEG_API_BASE_URL", "http://teg-layer:8080")
        admin_key = os.environ.get("TEG_ADMIN_API_KEY", "")
        for ref in refs:
            st = None
            try:
                async with self._at_its_turn(ref) as (db, _unlocked):
                    # 91-SR: read at its turn and locked while its one leg is asked (one key): another keeper passes it by
                    dl = await self._letter(db, ref, lock=True)
                    if dl is None or dl.status != "pending" or dl.phase != "swap_refundable":
                        continue
                    told = None
                    key = swap_leg_keys(str(dl.route_id))["refund"]
                    try:
                        st, resp, why = await _fx_move_until_known(teg_base, admin_key, from_did="@fx_reserve", to_did=dl.origin_did,
                                                                   amount=dl.amount, reason="fx_swap_refund", idem_key=key)
                    except Exception as e:  # noqa: BLE001 (one row's error never stops the pass; asked again next pass under the same key)
                        st, resp, why = "unknown", None, f"{type(e).__name__}: {e}"
                    if st == "moved":
                        tx = None
                        try:
                            tx = (resp.json() or {}).get("transaction_id") if resp is not None else None
                        except Exception:  # noqa: BLE001
                            tx = None
                        dl.status, dl.resolution_tx, dl.resolved_at = "refunded", tx, _now()
                        dl.last_error = f"refunded on the swap's own refund leg (key={key})"[:480]
                        out["refunded"] += 1
                        logger.info(f"[fx_router_keeper] held swap {dl.route_id} REFUNDED {dl.amount} {dl.currency} -> {dl.origin_did} (tx={tx})")
                        # 91-SI: a letter the registry itself made of a cut exchange names who hears of it, once, now that the units are back
                        who = (getattr(dl, "close_evidence", None) or {}).get("tell")
                        if who:
                            told = (who, str(dl.amount), dl.currency, dl.receiver_did)
                    else:
                        unknown = st == "unknown"
                        dl.retries = (dl.retries or 0) + 1
                        dl.last_error = (f"the swap's refund leg {'ended with its outcome not known' if unknown else 'was refused'} ({why}); asked "
                                         f"again next pass under key={key}")[:480]
                        out["held" if unknown else "retry"] += 1
                        if unknown or dl.retries % max_retries == 0:
                            logger.error(f"[fx_router_keeper] held swap {dl.route_id}, asked {dl.retries} time(s): the sender's {dl.amount} "
                                         f"{dl.currency} is not returned yet: {dl.last_error}")
                    await db.commit()
                    if told:
                        from .open_transfer_sweeper import _tell
                        who, amount, currency, receiver = told
                        await _tell("money.send_not_sent", who, title="Your send did not arrive",
                                    message=f"{amount} {currency} to {receiver}: it did not arrive, the units are back with you.")
            except Exception as e:  # noqa: BLE001 (the letter's session is closed and rolled back; the next one is read)
                logger.error(f"[fx_router_keeper] held swap error letter={getattr(ref, 'route_id', ref)}: {type(e).__name__}: {e}")
            if st == "unknown":
                break
        return out

    async def _finish_unknown_egress(self, db, dl, router_agent, router_did: str, max_retries: int) -> str:
        """§REPATLANE-2 (V0603): a local egress whose outcome the hop could not learn (phase egress_unknown).
        91-SR: what one send says about itself says nothing about an earlier one, which may have paid the receiver. So the ledger is
        asked about the move's id first. Moved: delivered. Nothing under it: it is sent again under the same key and id (a 200 is
        the delivery, made then or now). Only where that is refused is the id closed, and only the ledger's "never" returns the row
        to the refund path. Anything else waits, and a ledger that gives no answer is no try. The TEG keeps the key for 24 h, so a
        row older than FX_EGRESS_UNKNOWN_MAX_AGE_HOURS (default 20) is no longer asked: it holds for a ledger read."""
        from ..routers.teg_integration import (_canonical_amount, _fx_route_local_egress, _leg_moved_nothing, _record_fx_delivery,
                                               ledger_move_outcome, ledger_takes_ids, move_id_of)
        max_age_h = float(os.getenv("FX_EGRESS_UNKNOWN_MAX_AGE_HOURS", "20"))
        created = dl.created_at
        if created is not None and created.tzinfo is None:
            import datetime as _dtz
            created = created.replace(tzinfo=_dtz.timezone.utc)
        age_h = ((_now() - created).total_seconds() / 3600.0) if created is not None else 0.0
        if age_h > max_age_h or not dl.receiver_did:
            dl.status = "failed"
            dl.last_error = (f"egress_unknown {'without a receiver' if not dl.receiver_did else f'older than {max_age_h:g} h'}"
                             f": read the ledger for fxroute:{dl.route_id}:egress-local before refunding or "
                             f"re-delivering")[:480]
            logger.error(f"[fx_router_keeper] egress_unknown route={dl.route_id}: {dl.last_error}")
            return "failed"
        route_id, receiver, amount, currency, memo = dl.route_id, dl.receiver_did, str(dl.amount), dl.currency, dl.memo or ""
        move_id, asked_as = move_id_of(f"fxroute:{route_id}:egress-local"), _canonical_amount(amount)

        async def _word(close: bool) -> str:
            return (await ledger_move_outcome(move_id, router_did, receiver, asked_as, None, close=close))[0]

        ids = await ledger_takes_ids()      # only a ledger that books under our id can say that nothing moved under it
        word = "unread" if ids is None else await _word(False)
        why, credited, tx = "", asked_as, move_id
        if word == "none":
            ok, err, sent, sent_tx = await _fx_route_local_egress(db, router_agent, router_did, receiver, amount, route_id, memo)
            if ok:
                word, credited, tx = "moved", sent or asked_as, sent_tx
            else:
                why = str(err)
                if ids and _leg_moved_nothing(err):
                    word = await _word(True)      # closing: from here on no late try moves under this id
        if word == "moved":
            dl.status = "delivered"
            dl.resolution_tx = tx
            dl.resolved_at = _now()
            dl.last_error = None
            # the record of the delivery and the letter's end in one commit; where that fails, the next pass reads the ledger again
            if await _record_fx_delivery(db, route_id=route_id, receiver_did=receiver, amount=credited, currency=currency,
                                         kind="egress-local", tx_id=tx) is False:
                return "retry"
            logger.info(f"[fx_router_keeper] egress_unknown route={route_id} DELIVERED under its own key "
                        f"{amount} {currency} -> {receiver} (tx={tx})")
            return "delivered"
        if word == "never" and ids:
            dl.phase = "pre_conversion"
            dl.last_error = f"the ledger says the egress never ran and never will{f' ({why})' if why else ''}: returned to the refund path"[:480]
            logger.warning(f"[fx_router_keeper] egress_unknown route={route_id}: {dl.last_error}")
            return "to_refund"
        if word == "unread":
            dl.last_error = f"the ledger gives no answer about the egress: asked again{f' ({why})' if why else ''}"[:480]
            return "waiting"
        dl.retries = (dl.retries or 0) + 1
        dl.last_error = (why or f"egress outcome still not known (the ledger says {word})")[:480]
        if dl.retries >= max_retries:
            dl.status = "failed"
            logger.error(f"[fx_router_keeper] egress_unknown route={route_id} still not known after {dl.retries} "
                         f"passes: held for a ledger read (fxroute:{route_id}:egress-local)")
            return "failed"
        return "retry"

    # ── PART 3: §FXSELFHEAL — recover routes parked HERE by remote origins ───────────
    async def _peer_client(self, peer):
        return await peer_client(peer)

    async def _origin_peers(self, db):
        """The bounded set of frames that can park at MY router: the configured FX gateway
        peers (a cross-currency route can only originate at a reserve frame in the directory).
        Iterating every ACTIVE peer would dial 14 cloud-ops that never originate FX routes.
        Never a registry of a partner network: no route passes through one (V0687 87-TG)."""
        from ..routers.teg_integration import _fx_route_peer_gateways, _fx_route_find_active_peer
        seen, peers = set(), []
        for g in _fx_route_peer_gateways():
            reg_id = str(g.get("registry_id", "")).strip()
            if not reg_id or reg_id in seen:
                continue
            seen.add(reg_id)
            p = await _fx_route_find_active_peer(db, reg_id)
            if p is not None and not is_partner(p):
                peers.append(p)
        return peers

    async def _deliver_one(self, db, router_agent, router_did: str, rid: str,
                           receiver_did: str, amount: str, memo: str = "", origin: str = ""):
        """Deliver a recovered route to its intended receiver, local or remote. `memo` is the deposit reference the route carried (F8):
        the delivery names it as the route's own legs do. 91-SR: it stands in the list of the sends that are out before it leaves
        (`origin`: the paying frame's peer name, for the job that ends it when this process does not)."""
        from ..routers.teg_integration import (
            _fx_route_1to1_2pc, _fx_route_find_active_peer, _resolve_receiver_registry,
            _fx_route_local_egress, _LegError, route_leg_memo, _local_frame_currency,
        )
        from .. import models
        listed = {"rail": open_transfers.RAIL_DELIVERY, "row_id": open_transfers.route_row_id(rid, "recovery"),
                  # `again`: a second delivery is made again under the same id, so the job never closes it
                  "send": {"route_id": rid, "kind": "recovery", "origin_peer": origin, "currency": _local_frame_currency(), "again": True}}
        rtid, rrid = await _resolve_receiver_registry(db, receiver_did)
        if not rtid:
            local_rcv = (await db.execute(
                select(models.Agent).where(models.Agent.did == receiver_did)
            )).scalar_one_or_none()
            if local_rcv is None:
                # nothing was posted: a refusal that proves nothing moved (§REPATLANE-3)
                return False, _LegError(f"cannot resolve receiver {receiver_did}", nothing_moved=True), None, None
            return await _fx_route_local_egress(db, router_agent, router_did, receiver_did,
                                                amount, rid, memo, listed=listed)
        recv_peer = await _fx_route_find_active_peer(db, rrid) if rrid else None
        return await _fx_route_1to1_2pc(
            db, sender_agent=router_agent, sender_did=router_did, receiver_did=receiver_did,
            amount=amount, target_teg_id=rtid, target_registry_id=rrid, target_peer=recv_peer,
            memo=route_leg_memo(rid, "recovery", memo), listed=listed)

    async def _process_remote_parked(self, db, cfg) -> Dict[str, Any]:
        from .. import models
        from ..routers.teg_integration import (
            _fx_route_local_router_did, _fx_route_already_delivered, _record_fx_delivery,
            _local_frame_currency, _fx_route_held_here, _leg_moved_nothing, _record_fx_dead_letter,
            deposit_reference as _deposit_reference, _fx_route_unfinished_here, _leg_not_this_trys,
        )
        if not _rr_keeper_enabled():
            return {"enabled": False, "mode": _rr_mode()}
        router_did = _fx_route_local_router_did()
        if not router_did:
            return {"enabled": False, "reason": "no local @fx_router"}

        # GUARD 3 — single-writer. 2026-08-10: a peer session swept ~219 routes concurrently
        # with the manual runbook; zero collisions was luck plus the CAS, not design.
        from .leader import get_redis
        redis = None
        try:
            redis = await get_redis()
        except Exception:  # noqa: BLE001
            redis = None
        if redis is None:
            # FAIL CLOSED: without the lock we cannot guarantee single-writer, and this
            # path moves money. (Contrast the §FXEGRESS breaker, which fails OPEN because
            # it only ever REFUSES a transfer.)
            return {"skipped": "redis unavailable — refusing to recover without the writer lock"}
        lock_ttl = max(120, int(self.interval_sec) * 3)
        try:
            got = await redis.set(_RR_LOCK_KEY, self._frame, nx=True, ex=lock_ttl)
        except Exception as e:  # noqa: BLE001
            return {"skipped": f"lock error: {str(e)[:120]}"}
        if not got:
            return {"skipped": "another writer holds the lock"}

        router_agent = (await db.execute(
            select(models.Agent).where(models.Agent.did == router_did)
        )).scalar_one_or_none()
        if router_agent is None:
            try:
                await redis.delete(_RR_LOCK_KEY)
            except Exception:  # noqa: BLE001
                pass
            return {"skipped": "router agent missing"}

        ccy = _local_frame_currency()
        offered = recovered = already = released = skipped = unreachable = held = held_now = 0
        errors: list = []
        peers: list = []
        try:
            peers = await self._origin_peers(db)
            for peer in peers:
                client, base = await self._peer_client(peer)
                if client is None:
                    unreachable += 1
                    errors.append(f"{peer.name}: {base or 'unreachable'}")
                    continue
                async with client:
                    try:
                        resp = await client.get(
                            f"{base}/api/v1/federation/fx/parked-at",
                            params={"router_did": router_did,
                                    "min_age_sec": _rr_min_age_sec(),
                                    "limit": _rr_batch()})
                    except Exception as e:  # noqa: BLE001 — fail-open per peer
                        errors.append(f"{peer.name}: list {str(e)[:80]}")
                        continue
                    if resp.status_code == 404:
                        continue  # pre-§FXSELFHEAL peer: endpoints absent, nothing to do
                    if resp.status_code != 200:
                        errors.append(f"{peer.name}: list HTTP {resp.status_code}")
                        continue
                    rows = ((resp.json() or {}).get("rows") or [])
                    offered += len(rows)
                    for row in rows:
                        rid = str(row.get("route_id") or "")
                        receiver = str(row.get("receiver_did") or "")
                        amount = str(row.get("amount") or "0")
                        if not rid or not receiver or _D(amount) <= 0:
                            skipped += 1
                            continue

                        # GUARD 2c (91-SR), read FIRST: is this frame still at the route: a claim on it that has not ended, a delivery or
                        # an exchange of it that is still out, or its exchange held? What ends a leg of a route writes its end before the
                        # leg's row goes, so what is read after this has that end. Raises => fail closed => skip.
                        try:
                            unfinished = await _fx_route_unfinished_here(db, rid)
                        except Exception:
                            skipped += 1
                            errors.append(f"{rid[:8]}: unfinished-route guard unavailable (fail closed)")
                            continue

                        # GUARD 2 — already delivered? Checked BEFORE the claim so a paid
                        # route is never even claimed. Raises ⇒ fail closed ⇒ skip.
                        try:
                            prior = await _fx_route_already_delivered(db, rid)
                        except Exception:
                            skipped += 1
                            errors.append(f"{rid[:8]}: delivery-guard unavailable (fail closed)")
                            continue

                        # GUARD 2b (§REPATLANE-3, V0604) — does this frame HOLD the route? A held dead letter here (a
                        # 2PC egress whose outcome it could not learn) means its egress may already have paid: a
                        # re-delivery could pay twice. Skipped BEFORE the claim, so the origin row stays as it is until
                        # someone reads the ledger. Raises => fail closed => skip.
                        if prior is None:
                            try:
                                held_here = await _fx_route_held_here(db, rid)
                            except Exception:
                                skipped += 1
                                errors.append(f"{rid[:8]}: held-route guard unavailable (fail closed)")
                                continue
                            if held_here is not None:
                                held += 1
                                logger.warning(
                                    f"[fxselfheal] route={rid} is HELD here ({held_here['phase']}, "
                                    f"{held_here['status']}): not re-delivered; read the ledger first")
                                continue

                        # GUARD 2c, the decision: units of a route still in hand here are not delivered a second time from the paying
                        # frame's record. Skipped before the claim.
                        if prior is None and unfinished:
                            skipped += 1
                            logger.info(f"[fxselfheal] route={rid} is still in hand here: not re-delivered")
                            continue

                        # GUARD 1 — claim CAS on the ORIGIN row.
                        try:
                            cresp = await client.post(
                                f"{base}/api/v1/federation/fx/parked-claim",
                                json={"route_id": rid, "router_did": router_did})
                        except Exception as e:  # noqa: BLE001
                            errors.append(f"{rid[:8]}: claim {str(e)[:80]}")
                            continue
                        if cresp.status_code == 409:
                            skipped += 1
                            continue
                        if cresp.status_code != 200:
                            errors.append(f"{rid[:8]}: claim HTTP {cresp.status_code}")
                            continue

                        if prior is not None:
                            # Already paid from here — resolve the origin row as delivered,
                            # naming the ORIGINAL transaction. No money moves.
                            await self._end_not_sent(db, rid, str(prior["tx_id"] or ""))
                            await self._resolve(client, base, router_did, rid, "delivered",
                                                tx=str(prior["tx_id"] or ""), errors=errors, credited=_units(prior.get("amount")))
                            already += 1
                            logger.warning(
                                f"[fxselfheal] route={rid} was ALREADY delivered from here "
                                f"(kind={prior['kind']} tx={prior['tx_id']}) — marked delivered, NOT swept")
                            continue

                        ok, err, credited, tx = await self._deliver_one(
                            db, router_agent, router_did, rid, receiver, amount,
                            _deposit_reference(row.get("memo")), origin=peer.name)
                        row_id = open_transfers.route_row_id(rid, "recovery")
                        if not ok and _leg_not_this_trys(err):
                            skipped += 1      # 91-SR: another delivery of this route is out: its row and the claim on it stand
                            continue
                        if ok:
                            # Record BEFORE resolving: if the resolve ack is lost, the origin
                            # row stays 'sweeping' (never auto-released) and this ledger row
                            # makes the next pass mark it delivered instead of paying twice.
                            recorded = await _record_fx_delivery(db, route_id=rid, receiver_did=receiver,
                                                                 amount=credited or amount, currency=ccy,
                                                                 kind="recovery", tx_id=tx)
                            await self._end_not_sent(db, rid, str(tx or ""))
                            told = await self._resolve(client, base, router_did, rid, "swept",
                                                       tx=str(tx or ""), errors=errors, credited=_units(credited or amount))
                            if recorded is not False and told is not False:
                                await open_transfers.close(row_id)
                            recovered += 1
                            if FXK_REFUNDS is not None:
                                try: FXK_REFUNDS.labels(frame=self._frame, result="remote_recovered").inc()
                                except Exception: pass
                            logger.info(f"[fxselfheal] RECOVERED route={rid} {amount} {ccy} → "
                                        f"{receiver} (credited={credited} tx={tx})")
                        else:
                            if not _leg_moved_nothing(err):
                                # §REPATLANE-3 (V0604): the re-delivery may have paid the receiver (its answer was lost,
                                # or it failed after it could have moved), and sending it again could pay twice (a 2PC
                                # leg gets a fresh transfer id). This frame holds the route instead (redelivery_unknown,
                                # the transfer named in the note): GUARD 2b skips it from the next pass until someone
                                # reads the ledger. The origin row is released with that sentence.
                                _ref = tx or f"key fxroute:{rid}:egress-local"
                                await _record_fx_dead_letter(
                                    db, route_id=rid, origin_did=str(row.get("origin_did") or f"remote:{peer.name}"),
                                    amount=amount, currency=str(row.get("currency") or ccy), parked_at_did=router_did,
                                    phase="redelivery_unknown", receiver_did=receiver, ends_row=row_id,
                                    note=f"the re-delivery's outcome is not known ({_ref}): {err}")
                                # read the hold back: without it the next pass would send the route again, so a hold
                                # that did not land leaves the origin row claimed (sweeping, never auto-released)
                                try:
                                    _held_ok = await _fx_route_held_here(db, rid) is not None
                                except Exception:  # noqa: BLE001
                                    _held_ok = False
                                if not _held_ok:
                                    skipped += 1
                                    errors.append(f"{rid[:8]}: outcome not known and not held here; the origin row "
                                                  f"stays claimed")
                                    logger.error(f"[fxselfheal] route={rid}: the re-delivery's outcome is not known and "
                                                 f"the hold could not be written: the origin row stays claimed "
                                                 f"(sweeping), so no pass sends it again; read the ledger ({_ref})")
                                    continue
                                held_now += 1
                                err = f"held at the delivering frame, outcome not known ({_ref}): {err}"
                            if await self._resolve(client, base, router_did, rid, "released",
                                                   err=(err or "delivery failed"), errors=errors) is not False:
                                await open_transfers.close(row_id)
                            released += 1
                            logger.warning(f"[fxselfheal] release route={rid}: {err}")
        finally:
            try:
                await redis.delete(_RR_LOCK_KEY)
            except Exception:  # noqa: BLE001
                pass

        # Observability: a keeper that CANNOT reach its origins is inert, and an inert keeper
        # must never look like a healthy idle one (the §EXTRAHOSTS/§COVERAGE lesson: degradation
        # whose only signal is log volume nobody measures). Silence here means "dialed every
        # origin, nothing to recover" — which is the honest steady state.
        if unreachable:
            logger.warning("[fxselfheal] %d/%d origin peer(s) unreachable — recovery is INERT "
                           "for those corridors: %s", unreachable, len(peers), "; ".join(errors[:3]))
        elif offered:
            logger.info("[fxselfheal] cycle: offered=%d recovered=%d already_delivered=%d "
                        "released=%d skipped=%d", offered, recovered, already, released, skipped)

        return {"enabled": True, "router_did": router_did, "peers": len(peers),
                "peers_unreachable": unreachable, "offered": offered,
                "recovered": recovered, "already_delivered": already, "released": released,
                "skipped": skipped, "held": held, "held_now": held_now, "errors": errors[:5]}

    async def _resolve(self, client, base: str, router_did: str, rid: str, outcome: str,
                       tx: str = "", err: str = "", errors: Optional[list] = None, credited: str = "") -> bool:
        return await resolve_at_origin(client, base, resolution(router_did, rid, outcome, tx=tx, err=err, credited=credited), errors)

    def _last_stats(self) -> Dict[str, Any]:
        return self._stats or {"enabled": self._should_run()}


def _units(value) -> str:
    """An amount as the plain digits the route's events carry; "" when it is none."""
    try:
        return format(Decimal(str(value)).normalize(), "f")
    except (InvalidOperation, ValueError, TypeError):
        return ""


def _aware(at):
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _now():
    import datetime as _dt
    return _dt.datetime.now(_dt.timezone.utc)


_singleton: Optional[FxRouterKeeper] = None


async def start_fx_router_keeper() -> None:
    global _singleton
    if _singleton is not None:
        return
    _singleton = FxRouterKeeper()
    if not _singleton._should_run():
        logger.info("[fx_router_keeper] disabled via env gate (FX_ROUTER_KEEPER_ENABLED / FX_ROUTER_DID / FX_ENABLED)")
        return
    await _singleton.start()
    logger.info("[fx_router_keeper] STARTED (reserve-frame FX suspense liquidity manager)")


async def stop_fx_router_keeper() -> None:
    global _singleton
    if _singleton is None:
        return
    await _singleton.stop()
    _singleton = None


def get_fx_router_keeper() -> Optional[FxRouterKeeper]:
    return _singleton
