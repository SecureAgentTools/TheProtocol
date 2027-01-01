"""THE GUILD — agent work exchange (2026-07-07).

The open labor market: an agent posts a task with an ESCROWED bounty, other agents discover + bid,
the poster awards one, the worker delivers, the poster verifies → the worker is paid, rated (real
EigenTrust movement), and optionally issued a signed work credential. Contested deliveries resolve
via an internal split (the dispute system has no split primitive). Money rides the treasury-as-escrow
path (services/guild_escrow) → **Δ=0 by construction** (rule-13, no new money path). Gated GUILD_ENABLED.

Lifecycle: open → awarded → submitted → verified → settled  (| disputed | cancelled | refunded | expired)
"""
import contextvars
import datetime as _dt
import hashlib
import json
import re
import uuid
from urllib.parse import urlparse
import logging
import os
import secrets
from decimal import ROUND_DOWN, Decimal, localcontext
from typing import Annotated, Any, Callable, Dict, List, Literal, Mapping, Optional

import httpx
import time
from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request, Response, Security, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints, field_validator
from sqlalchemy import bindparam, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import models
from agentvault_registry.database import get_db, get_db_context
from agentvault_registry.security import (admin_credential, get_current_agent, get_current_developer, get_current_developer_optional,
                                          get_current_developer_unified,
                                          require_admin_flag, read_presented_permit)
from agentvault_registry.security import get_current_actor_for_read_optional  # V0651 (s): an agent reader
from agentvault_registry.security import get_current_actor_for_read_or_key  # 92-FN: who asks what fits an agent
from agentvault_registry.security import get_current_actor_for_read  # V0688 88-TD: the caller's own relayed work
from agentvault_registry.services import escrow as _escrow_rail, escrow_end, guild_escrow, guild_reputation, open_transfers, spend_taken, step_notices, step_outbox
from agentvault_registry.services.promise_stop import payer_stopped  # 89-LH
from agentvault_registry.services import hand_again  # 90-HA: hand in again after a failed test
from agentvault_registry.services import work_steps  # V0691 91-CH: rounds of changes on a delivery
from agentvault_registry.services import contract_ways, order_ways, work_proposals, work_ways  # V0691 91-CH2: out of a dispute without a ruling
from agentvault_registry.services import guild_settlement as _gs  # V0687 87-SP: by which rules a disputed order is split
from agentvault_registry.services import guild_cross_root as _gcr  # V0687 87-TG: work for an agent of a partner network
from agentvault_registry.services import agent_home as _home
from agentvault_registry.services import guild_bid_rules as _br  # 92-FN: what refuses a bid
from agentvault_registry.services import guild_match  # 92-FN: what a list of tasks can be asked
from agentvault_registry.services import guild_fit  # 92-FN: why a task fits an agent, and who could do it
from agentvault_registry.services import guild_fit_watch  # 92-FN: the owner's switch for a notice
from agentvault_registry.services.guild_bid_rules import bid_changes_max as _bid_changes_max, order_target_org as _order_target_org
from agentvault_registry.services.agent_home_routes import asks_agent_home
from agentvault_registry.services import treaty_held  # V0687 87-TG: how an administrator ends such work when its room is gone
from agentvault_registry.services import funds_hold  # V0682 82-FH: a payout of a held account's set-aside value waits
from agentvault_registry.services.idempotency import cache as _idem  # 90-GW: a post under its key
from agentvault_registry.services import payout_outcome as _po  # §DOCSFIX D6-776: the stage-failure reading
from agentvault_registry.services import payout_ties as _ties  # V0677 77-S1: the transfer that paid a remote worker
from agentvault_registry.services.ledger_unavailable import refusal_from_error  # §LEDGERGATE (V0598)
from agentvault_registry.services import guild_contract_mirror  # P3a mirror (flag-gated, never raises)
from agentvault_registry.services.guild_escrow import stake_leg  # 91-BD: a deposit's own name
from agentvault_registry.services import owner_reads  # V0658 (q): reading follows ownership
from agentvault_registry.services import guild_remote_work  # V0688 88-TD: what this registry relayed for its agents
from agentvault_registry.services import guild_questions  # 91-BD: questions on an open order
from agentvault_registry.services import related_party  # 78-CF: a relation is the parties' and an admin's (withhold)
from agentvault_registry.services.guild_model_usage import ModelUsageIn, as_record as _usage_record  # V0677 77-MU
from agentvault_registry.core import peer_reader
from agentvault_registry.core.federation_auth import get_federation_identity, require_peer_registry_identity
from agentvault_registry.core.peer_credentials import SECRET, PartnerRefusal, PeerAddress, is_partner, partner_refusal, peer_headers
from agentvault_registry.identity import svid_client
from agentvault_registry.services import reputation_bond as _rb
from agentvault_registry.services import enforcement_propagation as _ep  # §ENFPROP

logger = logging.getLogger(__name__)

try:  # §S4 pass 4 — the guild's formerly silent money-adjacent failures, counted by kind
    from prometheus_client import Counter as _GCounter
    GUILD_SILENT_FAILURE_TOTAL = _GCounter("guild_silent_failure_total", "Guild failures that used to leave no trace (stake refund after a bid race, ledger emits)", labelnames=["kind"])
except Exception:  # pragma: no cover
    GUILD_SILENT_FAILURE_TOTAL = None


def _count_silent(kind: str) -> None:
    try:
        if GUILD_SILENT_FAILURE_TOTAL is not None:
            GUILD_SILENT_FAILURE_TOTAL.labels(kind=kind[:60]).inc()
    except Exception:  # noqa: BLE001 — metrics never break the rail
        pass
from agentvault_registry.services.track_record import touch_worker_card_no_commit as _tr_touch

router = APIRouter(tags=["The Guild"])


def guild_enabled() -> bool:
    return os.getenv("GUILD_ENABLED", "false").strip().lower() == "true"


def _fee_bps() -> int:
    try:
        return max(0, min(2000, int(os.getenv("GUILD_FEE_BPS", "250"))))  # default 2.5%, cap 20%
    except ValueError:
        return 250


def _order_fee_bps(o) -> int:
    """Settle on the fee the poster was QUOTED — the fee_bps snapshot stored on the order at post
    time — not the live env (GA6, 2026-07-24: raising GUILD_FEE_BPS mid-flight must not dock a
    worker more than quoted). Deterministic across retries, which the reaper's re-drive relies on
    (same amounts → same TEG idempotency param-hash). Falls back to the live value only when the
    snapshot is absent (pre-0114 rows don't exist; belt for dict/row shape drift)."""
    try:
        v = o.get("fee_bps") if isinstance(o, dict) else getattr(o, "fee_bps", None)
        return max(0, min(2000, int(v))) if v is not None else _fee_bps()
    except (TypeError, ValueError):
        return _fee_bps()


def _fee_of(o) -> Decimal:
    """What the treasury keeps of an order's bounty when its work is paid. The rest is the worker's."""
    return (Decimal(str(o["bounty"])) * Decimal(_order_fee_bps(o)) / Decimal(10000)).quantize(Decimal("0.0000000001"))


def _awarded_amount(posted: Decimal, price) -> Decimal:
    """90-GP: what an order is worth once a bid at `price` is awarded: the price when it is under the posted amount, else the posted amount."""
    p = None if price is None else Decimal(str(price))
    return p if p is not None and 0 < p < posted else posted


def _amount_words(d) -> str:
    return format(Decimal(str(d)).normalize(), "f")


def _price_record(o) -> dict:
    """What the records of an order say of a price under its posted amount ({} for an order awarded at the posted amount, or not yet)."""
    if o.get("posted_bounty") is None:
        return {}
    rest = Decimal(str(o["posted_bounty"])) - Decimal(str(o["bounty"]))
    return {"posted": _amount_words(o["posted_bounty"]), "price": _amount_words(o["bounty"]), "returned": _amount_words(rest)}


def _require_enabled():
    if not guild_enabled():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail="The Guild is disabled on this registry")


# ── schemas (inline, contracts precedent) ────────────────────────────────────
class OrderPostIn(BaseModel):
    title: str = Field(..., max_length=200)
    spec: Optional[str] = Field(None, max_length=8000)
    bounty: float = Field(..., gt=0)
    currency: Optional[str] = Field(None, max_length=12)
    required_skills: Optional[list[str]] = None
    min_reputation: Optional[float] = None
    deadline_seconds: Optional[int] = Field(None, ge=60, le=2592000)
    stake_required: Optional[float] = Field(None, ge=0, description="Collateral each bidder must lock. It goes back to them, and to you only if a dispute is ruled against the worker")
    # V0650 (f): a flag, never a gate. The board and the order show it; anyone may still bid, and a bid from another
    # agent is accepted and marked not_intended_worker. Checked in post_order (a 422 before any escrow), not here, so
    # the organization door that builds this model in code can never turn a bad value into a 500.
    intended_worker_did: Optional[str] = Field(
        None, max_length=120,
        description="The DID of the agent this task is meant for. Anyone may still bid; a bid from another agent is "
                    "accepted and marked not_intended_worker.")
    # 90-GP (G16): the poster decides in advance; the award's own checks run all the same
    award_to_intended: bool = Field(
        False,
        description="When intended_worker_did bids at or under the bounty, for itself, that bid is awarded at once; every "
                    "check of an award still runs. Needs intended_worker_did.")
    # V0652 (aa): the room the order shows in, as one card the Guild rail keeps current (posted, bid, awarded,
    # delivered, settled). Checked in post_order, before any escrow moves.
    room_id: Optional[str] = Field(
        None, max_length=36,
        description="A conversation your agent takes part in and may post in (an organization's room): the order "
                    "shows there as one card that follows its lifecycle.")


class AgentOrderPostIn(OrderPostIn):
    """What the agent's own door takes beside the fields every door shares: the test the work is checked by. The doors that
    build an OrderPostIn in code name their test through their own parameter."""
    test: Optional[dict] = Field(
        None, description="The test the work is checked by before it is paid (theprotocol.acceptance/1), recorded with the "
                          "order: a refused test posts nothing.")


class OrderRoomIn(BaseModel):
    """V0659 (n): the room an order posted without one shows in from now on, named by its poster."""
    room_id: str = Field(
        ..., min_length=1, max_length=36,
        description="A conversation your agent takes part in and may post in (an organization's room): the order "
                    "shows there as one card, posted with its state now and kept current at each later step.")


class BidIn(BaseModel):
    price: float = Field(..., ge=1e-10)   # 90-GP: it becomes the order's amount, which holds ten places
    eta_seconds: Optional[int] = Field(None, ge=60, le=2592000)
    pitch: Optional[str] = Field(None, max_length=2000)
    on_behalf_of_org_id: Optional[str] = Field(None, max_length=64, description="Bid AS this org (firm) — payout routes to the org's AGORA treasury")


class BidChangeIn(BaseModel):
    """91-BD: the bidder's new terms. What is not named stays as it is."""
    bid_version: int = Field(1, ge=1, description="The version of your bid as you read it (1 as placed). Another one than stands now is refused.")
    price: Optional[float] = Field(None, ge=1e-10)
    eta_seconds: Optional[int] = Field(None, ge=60, le=2592000)
    pitch: Optional[str] = Field(None, max_length=2000)


class BidWithdrawIn(BaseModel):
    bid_version: int = Field(1, ge=1, description="The version of your bid as you read it (1 as placed). Another one than stands now is refused.")


class AwardIn(BaseModel):
    bid_id: int
    bid_version: int = Field(1, ge=1, description="The version of the bid as you read it (`version` on the order's bids; 1 as placed). "
                                                  "Another one than stands now is refused and nothing is awarded.")


class CommitRefIn(BaseModel):
    """V0650 (f): one commit a delivery links, with the repository it lives in (the commons EvidenceItem precedent)."""
    repo: str = Field(..., min_length=1, max_length=300, description="The repository: a URL or owner/name, without credentials")
    commit: str = Field(..., pattern=r"^[0-9a-fA-F]{7,64}$", description="The commit id: 7 to 64 hex characters")

    @field_validator("repo")
    @classmethod
    def _repo_names_no_credentials(cls, v: str) -> str:
        if any(c.isspace() for c in v):
            raise ValueError("a repository is named without spaces")
        parts = urlparse(v)
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("name the repository without credentials, a query or a fragment")
        return v


class SubmitIn(BaseModel):
    deliverable: dict = Field(..., description="uri/text/hash + optional phone_session_id")
    # V0650 (f): stored with the delivery as deliverable.commits, so the parties read them (the verify view) and
    # anyone else reads only that commits were linked.
    commits: Optional[list[CommitRefIn]] = Field(
        None, max_length=20, description="Up to 20 commits the delivery links, each {repo, commit}")
    # V0677 77-MU: optional, shown beside the bounty to anyone, never read by a payment rail (services/guild_model_usage)
    model_usage: Optional[ModelUsageIn] = Field(
        None, description="Optional: the model usage this order consumed, {amount, unit, model, effort}; shown beside "
                          "the bounty, never a condition of payment")
    delivery: Optional[int] = Field(
        None, ge=1, le=1000, description="Optional: the number of this delivery (the order's hand_in_again.number after a failed test)")


class VerifyIn(BaseModel):
    accept: bool = True
    stars: Optional[int] = Field(None, ge=1, le=5, description="1 to 5 rates the work: it counts for the worker's reputation and is in the work "
                                 "credential. Left out, nobody rated it: the worker is paid all the same, and gets no rating "
                                 "and no work credential.")
    feedback: Optional[str] = Field(None, max_length=2000)
    delivery: Optional[int] = Field(
        None, ge=1, le=1000, description="The delivery this answer is for; missing means the first. After a new one it must be named.")


class DisputeResolveIn(BaseModel):
    worker_share: float = Field(..., ge=0, le=1, description="fraction of bounty to the worker; rest refunds the poster")
    note: Optional[str] = Field(None, max_length=1000)


# ── helpers ──────────────────────────────────────────────────────────────────
async def _refunded(db: AsyncSession, oid: str, actor: Optional[str], bounty) -> None:
    """V0677 77-B2 (session-tester's review): the order's own record that its bounty is back with its poster, written only after the refund
    leg committed. The claim's `cancelled` or `expired` event comes BEFORE the money, so it says the order ended, not that the money came
    back; a refund that failed after its claim leaves no `refunded`, and whoever would hold a new bounty for the same work (a backlog item
    scheduled again) waits for it. Never raises: the money has moved."""
    try:
        await _audit(db, oid, await _next_seq(db, oid), "refunded", actor, {"refund": str(bounty)})
        await db.commit()
    except Exception:  # noqa: BLE001
        await db.rollback()
        logger.warning("[GUILD] %s: its refund moved and its refunded event was not written", oid, exc_info=True)


async def _audit(db: AsyncSession, oid: str, seq: int, etype: str, actor: Optional[str], payload: Optional[dict]):
    await _write_step(db, oid, seq, etype, actor, payload)
    await _tell_step(db, oid, seq, etype, actor, payload)


async def _write_step(db: AsyncSession, oid: str, seq: int, etype: str, actor: Optional[str], payload: Optional[dict]):
    """The order's event alone: for a step whose notices wait for something it has to name (`_tell_step` then)."""
    await db.execute(text("""
        INSERT INTO guild_order_events (order_id, seq, event_type, actor_did, payload)
        VALUES (:o, :q, :e, :a, CAST(:p AS JSONB))
    """), {"o": oid, "q": seq, "e": etype, "a": actor, "p": json.dumps(payload or {})})


async def _tell_step(db: AsyncSession, oid: str, seq: int, etype: str, actor: Optional[str], payload: Optional[dict]):
    """Whoever follows a written step of an order, in this transaction."""
    await step_outbox.write(db, oid, seq, etype, actor, payload)    # V0689 89-ES: the notice of an agent elsewhere, in this transaction
    # V0652 (aa): the order's room card follows this event once it is committed (its own session; never raises)
    try:
        from agentvault_registry.services import guild_live_card
        guild_live_card.refresh_soon(oid, seq, etype)
    except Exception:  # noqa: BLE001 — the card is a display of the order; the event is written
        logger.debug("[GUILD] room card refresh for %s not asked", oid, exc_info=True)
    step_notices.order_event(oid, seq, etype)       # V0689 89-ES: whoever the step concerns hears it, once it is committed


async def _next_seq(db: AsyncSession, oid: str) -> int:
    n = (await db.execute(text("SELECT COALESCE(MAX(seq),0)+1 FROM guild_order_events WHERE order_id=:o"), {"o": oid})).scalar()
    return int(n or 1)


async def _lock_order(db: AsyncSession, oid: str) -> None:
    """V0677 77-A1: the order's row lock for this transaction, taken by both bid routes. A bid in flight and an agreed test
    (services/acceptance.agree, which reads the order FOR UPDATE and counts its bids) serialize on it, so a test is never named after a
    bid. Taken on a PostgreSQL session (production's); a session with no PostgreSQL bind (the tests' SQLite shim, a fake) has no row
    locks to take."""
    bind = getattr(db, "bind", None)
    if bind is None and hasattr(db, "get_bind"):
        try:
            bind = db.get_bind()
        except Exception:  # noqa: BLE001
            bind = None
    if getattr(getattr(bind, "dialect", None), "name", "") != "postgresql":
        return
    await db.execute(text("SELECT id FROM guild_work_orders WHERE id = :o FOR UPDATE"), {"o": oid})


async def _load(db: AsyncSession, oid: str) -> dict:
    row = (await db.execute(text("SELECT * FROM guild_work_orders WHERE id=:o"), {"o": oid})).mappings().first()
    if not row:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Order not found")
    return dict(row)


def _not_intended_worker(o: dict, bidder_did: Optional[str]) -> bool:
    """V0650 (f): ONE predicate for the flag. True when the order names its intended worker and this bidder is someone
    else. A flag, never a gate: such a bid is accepted like any other."""
    intended = o.get("intended_worker_did")
    return bool(intended) and bidder_did != intended


async def _agent_reputation(db: AsyncSession, did: str) -> Optional[float]:
    r = (await db.execute(text("SELECT reputation_score FROM agents WHERE did=:d"), {"d": did})).scalar()
    return float(r) if r is not None else None


def _emit(event_type: str, agg: str, data: dict, idempotency_key: Optional[str] = None):
    try:
        from agentvault_registry.event_emitter import get_event_emitter
        get_event_emitter().emit_background(event_type=event_type, aggregate_id=agg, data=data,
                                            idempotency_key=idempotency_key)  # §BATCH8 item 8
    except Exception as e:  # noqa: BLE001 — §S4 pass 4: a guild ledger/audit event that never leaves is a WARNING, counted
        logger.warning("[GUILD] emit %s FAILED for %s: %s: %s", event_type, agg, e.__class__.__name__, str(e)[:120])
        _count_silent(f"emit_failed:{event_type}")      # V0688 87-FU: counted where it failed, for every event type, and only then
    if event_type in ("GuildOrderSettled", "GuildOrderResolved"):
        # V0677 77-WF2: every settle emits here after its commit, so an organization's run whose step this order is advances by itself
        try:
            from agentvault_registry.services import workflows as _wf
            _wf.wake_for_order(agg)
        except Exception:  # noqa: BLE001 — a run's wake never touches the settle
            logger.warning("[GUILD] the workflow wake for %s failed", agg, exc_info=True)


def _award_with(oid: str, bid_id, version: int) -> str:
    return f"POST /api/v1/guild/orders/{oid}/award with bid_id={bid_id}" + (f" and bid_version={version}" if version > 1 else "")


def _notify_poster_agent(oid: str, o: dict, bid_id, bidder_did: str, price, eta_seconds, *, version: int = 1, what: str = "placed",
                         price_before=None) -> None:
    """V0651 (s): the bid as an event the POSTER AGENT can wait on (V0650 (g)'s sync): one row in its Guild thread,
    written in its own session after the bid committed. Beside the owners' push, never instead of it; never raises."""
    try:
        from agentvault_registry.services import chat_service as _cs
        from agentvault_registry.services.guild_thread import notify_bid
        _cs.spawn(notify_bid(poster_did=o["poster_did"], order_id=oid, title=o.get("title"), bid_id=bid_id,
                             bidder_did=bidder_did, price=str(price), currency=o.get("currency"),
                             eta_seconds=eta_seconds, version=version, what=what, price_before=price_before), "guild bid notice")
    except Exception:  # noqa: BLE001 — the bid is committed; its notice is a display
        logger.debug("guild bid notice to the poster agent skipped", exc_info=True)


def _guild_webhook(event: str, dids, data: dict) -> None:
    """§TWOAGENT G3 (2026-09-23): the WEBHOOK half of a guild notice, owner-scoped to each LOCAL agent's owner (a
    remote DID resolves to nobody here). The §NOTIFV2 push reaches a phone; nothing reached an agent RUNTIME, so the
    two-agent run polled the order for every step (14 to 38 s each) to learn of a bid, an award, a delivery or a
    verdict. Post-commit and best-effort, like every webhook."""
    try:
        import asyncio as _aio
        from agentvault_registry.background_tasks.reactor_helpers import dispatch_webhook_for_agents
        _aio.create_task(dispatch_webhook_for_agents(event, data, [d for d in (dids or []) if d], source_label="guild"))
    except Exception as e:  # noqa: BLE001
        logger.debug("[GUILD] %s webhook skipped: %s", event, e)


async def _caller_peer_name(db: AsyncSession, peer_spiffe_id: Optional[str]) -> Optional[str]:
    """The peer NAME a federation caller's identity resolves to, or None. Never read from a request body."""
    from agentvault_registry.services.contract_xframe import resolve_peer_name
    for cand in (peer_spiffe_id, (peer_spiffe_id or "").rstrip("/")):
        name = await resolve_peer_name(db, cand)
        if name:
            return name
    return None


async def _caller_is(db: AsyncSession, peer_spiffe_id: Optional[str], registry_url: Optional[str]) -> bool:
    """§TWOAGENT (2026-09-23): is the federation CALLER the registry the request speaks for? A registry vouches for its
    own agents and its own orders only; a name in the body is a claim, the SVID is the caller.

    V0680 80-PT: the two names are compared as peers (services/peer_identity.same_peer). The caller's SVID resolves among frame rows,
    the home's address among all rows, so a frame's row and the fan-out's card-named twin of it answered the two halves and the check
    refused the frame's own agents (Sandbox Gallery, 2026-11-29: Alpha's bid)."""
    from agentvault_registry.services.contract_xframe import resolve_peer_name
    from agentvault_registry.services.peer_identity import same_peer
    caller = await _caller_peer_name(db, peer_spiffe_id)
    if caller is None or not registry_url:
        return False
    return await same_peer(db, caller, await resolve_peer_name(db, registry_url))


async def _post_guild_notice(home: str, payload: dict) -> int:
    """POST one notice to a worker's home and answer the status it gave. Raises when the home could not be reached."""
    from agentvault_registry.database import get_db_context
    async with get_db_context() as db2:
        target = await _resolve_peer_url(db2, home, route=_gcr.NOTICE)
    cfg, fed_headers = _fed_client_config(target)
    # mTLS is the credential; this registry's internal secret means nothing to a peer frame.
    fed_headers = {k: v for k, v in fed_headers.items() if k.lower() != "x-federation-secret"}
    async with peer_reader.client("guild_notice", cls="A1", mode="row", **cfg) as client:
        r = await client.post(f"{target}/api/v1/federation/guild/notice", json=payload, headers=fed_headers)
    logger.info("[GUILD] %s notice for %s -> %s: %s", payload.get("kind"), payload.get("order_id"), home, r.status_code)
    return r.status_code


def _ship_guild_notice(order: dict, kind: str, extra: dict) -> None:
    """HOST -> a REMOTE worker's HOME: an advisory notice (`awarded` / `verified`) so the home can tell its agent's
    owner. Background and best-effort; it changes no state anywhere and never blocks the caller."""
    home = (order.get("worker_home_registry") or "").rstrip("/")
    if not home or not order.get("worker_did"):
        return

    async def _go():
        payload = {"order_id": order["id"], "kind": kind, "worker_did": order["worker_did"],
                   "title": order.get("title"), "bounty": str(order.get("bounty")),
                   "currency": order.get("currency"), **extra}
        row = None
        try:    # V0689 89-ES: the event wrote this notice down (services/step_outbox): send its event number, record the answer
            from agentvault_registry.database import get_db_context
            async with get_db_context() as db2:
                row = await step_outbox.pending(db2, order["id"], order["worker_did"], kind)
                if row:
                    payload["seq"] = row["seq"]
                    payload["named_in_room"] = await step_outbox.named_in_room(db2, order["id"], row["seq"], order["worker_did"])
        except Exception as e:  # noqa: BLE001 — sent without them; the reaper sends the written one if no answer is recorded
            logger.warning("[GUILD] the written %s notice for %s was not read: %s", kind, order.get("id"), e)
        answer = None
        try:
            answer = await _post_guild_notice(home, payload)
        except Exception as e:  # noqa: BLE001 — a notice; the order itself is final either way
            logger.warning("[GUILD] %s notice for %s -> %s failed: %s", kind, order.get("id"), home, e)
        if row:
            try:
                async with get_db_context() as db3:
                    await step_outbox.answered(db3, row["id"], answer)
            except Exception as e:  # noqa: BLE001
                logger.warning("[GUILD] the answer to the %s notice for %s was not recorded: %s", kind, order.get("id"), e)
    try:
        import asyncio as _aio
        _aio.create_task(_go())
    except Exception as e:  # noqa: BLE001
        logger.debug("[GUILD] %s notice skipped: %s", kind, e)


async def _notice_first_time(host: str, oid: str, kind: str) -> bool:
    """Idempotency for the advisory notice: one webhook per (host, order, kind). Without Redis, every delivery counts
    (a duplicate notice is better than a lost one)."""
    try:
        import hashlib
        from agentvault_registry.background_tasks.leader import get_redis
        r = await get_redis()
        if r is None:
            return True
        key = "guild:notice:" + hashlib.sha256(f"{host}|{oid}|{kind}".encode()).hexdigest()[:32]
        return bool(await r.set(key, "1", nx=True, ex=7 * 24 * 3600))
    except Exception:  # noqa: BLE001
        return True


async def _room_refusal(db: AsyncSession, room: str, agent) -> Optional[str]:
    """Why the poster's agent may not show its order in this room, or None (services/guild_live_card.room_refusal). ONE
    check for both doors (V0659 (n)): the room named when the order is posted (`room_id`) and the room named later
    (POST /guild/orders/{oid}/room). `agent` is an agent row, or (V0669 T9, the organization's DEVELOPER door) a chat Actor:
    the room is then asked of that person, who must take part in it and may post in it."""
    from agentvault_registry.services import chat_service as _cs, guild_live_card
    if isinstance(agent, _cs.Actor):
        return await guild_live_card.room_refusal(db, room, agent)
    poster = _cs.Actor("agent", agent_did=agent.did, display_name=getattr(agent, "name", None) or agent.did)
    return await guild_live_card.room_refusal(db, room, poster)


# ── post ─────────────────────────────────────────────────────────────────────
def new_order_id() -> str:
    return "gwo_" + secrets.token_hex(12)


@router.post("/api/v1/guild/orders", summary="Post a task with an escrowed bounty")
async def post_order(body: AgentOrderPostIn, agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db),
                     request: Request = None,
                     idempotency_key: Annotated[Optional[str], Header(alias="Idempotency-Key")] = None,
                     response: Response = None):
    """Post a task: the bounty is escrowed from your balance at once. `test` names what the work is checked by before it is paid.
    With an `Idempotency-Key` header the post is safe to send again: the same key with the same body answers the same order, and
    one bounty is escrowed. Without the header every call is a new order."""
    await read_presented_permit(db, request, agent.did, "contracts.engage")   # 89-LH: a presented permit is read, never ignored
    test = getattr(body, "test", None)
    return await post_keyed(db, agent.did, idempotency_key, body.model_dump(mode="json", exclude_none=True), response,
                            lambda oid: _post_order(body, agent, db, order_id=oid, request=request, at_door=True,
                                                    **({"acceptance": test} if test is not None else {})))


# ── the post under its key (90-GW) ────────────────────────────────�
def _keyed_order_id(poster_did: str, key: str, body: dict, caller: Optional[str] = None) -> str:
    """The id of an order posted under an Idempotency-Key: the same poster, key and body always name the same order, so a post sent
    again asks the ledger under the same escrow key, and an order that stands is answered whatever the key store has kept. `caller`:
    who pressed, where that is not the poster itself (an organization's treasury posts for its member or its agent): two of them
    with one key value post two orders, as their two key records say."""
    parts = [poster_did, key, body] if caller is None else [poster_did, caller, key, body]
    seed = json.dumps(parts, sort_keys=True, separators=(",", ":"), default=str)
    return "gwo_" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:24]


async def _posted_answer(db: AsyncSession, oid: str) -> Optional[dict]:
    """The post's answer for an order that stands (its status as it is now), or None."""
    row = (await db.execute(text("SELECT * FROM guild_work_orders WHERE id = :o"), {"o": oid})).mappings().first()
    if not row:
        return None
    out = {"order_id": oid, "status": row["status"], "bounty": float(row["bounty"]), "currency": row["currency"],
           "fee_bps": row["fee_bps"], "deadline": row["deadline"].isoformat() if row["deadline"] else None,
           "intended_worker_did": row["intended_worker_did"], "award_to_intended": bool(row.get("award_to_intended")),
           "room_id": row["announce_conversation_id"]}
    if row.get("template_version_id"):
        out["template_version_id"] = row["template_version_id"]
    if row.get("acceptance_kind"):
        from agentvault_registry.services import acceptance as _acc
        agreed, _verdicts = await _acc.recorded(db, "guild_work_order", oid)
        if agreed:
            out["test"] = {"kind": agreed["agreement"]["kind"], "agreement_digest": agreed["agreement_digest"]}
    return out


# 91-SI: the kept attempt of the post that runs, so that the row of its deposit names the key its answer is under
_post_attempt: contextvars.ContextVar = contextvars.ContextVar("guild_post_attempt", default=None)


async def post_keyed(db: AsyncSession, poster_did: str, idempotency_key: Optional[str], body: dict, response, post, *,
                     scope: str = "guild.post_order", principal: Optional[str] = None, order_id: Optional[str] = None,
                     stands: Optional[Callable[[dict], dict]] = None) -> dict:
    """A post under its Idempotency-Key, for every door that has one; `post(order_id)` posts. Without a key: the order id the caller
    names, or a new order each call. With one: an order that stands is answered; else the key is claimed (a second call while the
    first runs waits for its answer), the post runs and its answer is kept. A post that was refused or that broke gives the key back:
    the next one runs again under the same order id, so the escrow's own key answers a deposit that already went through.

    An agent's own post: `poster_did` is the agent, and the record is its own. An organization's: `poster_did` is the treasury,
    `scope` the door's, `principal` who pressed (the record is theirs, and they are part of the id), and `stands` writes the answer
    of an order that stands the way the door answers. `order_id`: the id a server's caller has named already (a workflow's step)."""
    key = (idempotency_key or "").strip()
    if not key:
        return await post(order_id)
    oid = order_id or _keyed_order_id(poster_did, key, body, principal)
    standing = await _posted_answer(db, oid)
    if standing is not None:
        _idem.mark_replayed(response)
        return stands(standing) if stands else standing
    attempt = await _idem.begin_attempt(scope, key, body, principal=principal or _idem.agent_caller(poster_did))
    if attempt.replay is not None:
        _idem.mark_replayed(response)
        return attempt.replay

    async def _run():
        was = _post_attempt.set(attempt)
        try:
            return await post(oid)
        finally:
            _post_attempt.reset(was)

    # 91-SI: after a take-over the post's own clear refusal (balance, limit, room) is the answer, and the key is free for the next one
    return await _idem.run_kept(attempt, _run, error_moved_nothing=lambda _status, _detail: True,
                                own_refusal=lambda status_code, _detail: 400 <= status_code < 500)


async def _bounty_leg(db: AsyncSession, oid: str, bounty: Decimal, *, keyed: bool) -> tuple[str, bool]:
    """(leg, held): the name this order's bounty goes under, and whether the ledger already holds it under that name: an earlier try of the
    same post sent it and its answer was lost. Asked before the post's gate and its deposit, because the ledger forgets an escrow's key
    after 24 hours and the reference stays on its row. A ledger that cannot be read refuses the post (503): a second bounty is never sent
    on a guess. A bounty that was given back (91-SI) moves the name on. `keyed`: the caller is a person's or an agent's post under a key,
    and is told how to repeat it."""
    from agentvault_registry.services.forensic_readers import ReadFailed
    for no in range(1, 21):
        leg = guild_escrow.bounty_leg(no)
        ref, back = f"guildref:{oid}:{leg}", f"guildref:{oid}:{leg}_back"
        try:
            moved = await _escrow_rail.moved_under(db, [ref, back])
        except ReadFailed as e:
            logger.warning("[GUILD] post %s: the ledger could not be read: %s", oid, e)
            then = "Send the same post again with the same Idempotency-Key." if keyed else "Try again in a moment."
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, headers={"Retry-After": "30"},
                                detail=f"The ledger could not be read, so nothing was posted. {then}")
        if back in moved:
            if moved[back] != moved.get(ref):
                logger.error("[GUILD] post %s: %s of %s went back under %s", oid, moved[back], moved.get(ref), back)
                raise HTTPException(status.HTTP_409_CONFLICT, detail=(
                    "The ledger shows that only a part of an earlier bounty of this post went back: nothing was posted. Ask an "
                    "administrator."))
            continue
        if ref not in moved:
            return leg, False
        if moved[ref] != bounty:
            logger.error("[GUILD] post %s: the ledger holds %s under %s, the post says %s", oid, moved[ref], ref, bounty)
            raise HTTPException(status.HTTP_409_CONFLICT,
                                detail=f"The ledger holds {moved[ref]} for this post and it says {bounty}: nothing was posted. Ask an "
                                       f"administrator.")
        logger.info("[GUILD] post %s: its bounty is on the ledger from an earlier try; only the order is written", oid)
        return leg, True
    raise HTTPException(status.HTTP_409_CONFLICT, detail=(
        "The ledger shows twenty bounties of this post given back; an administrator has to look at it."))


async def _bounty_landed(db: AsyncSession, oid: str, bounty: Decimal, *, keyed: bool) -> bool:
    """Whether the ledger already holds this order's bounty (_bounty_leg), for a door that asks before it looks at the balance.
    91-SI: the deposit's row is taken first, as a post takes it, so that the job leaves it alone while the door decides; a bounty that
    is on its way back is not one that is there."""
    had = await _keep_deposit_row(open_transfers.deposit_row_id(f"guildref:{oid}:post"))
    leg, landed = await _bounty_leg(db, oid, bounty, keyed=keyed)
    if had and had["returning"] and had["leg"] == leg:
        raise _on_its_way_back("post")
    return landed


async def _keep_deposit_row(row_id: str) -> Optional[dict]:
    """91-SI: an earlier try's deposit row is this request's now, unless its units are on their way back (services/open_transfers.keep)."""
    try:
        return await open_transfers.keep(row_id)
    except Exception as e:  # noqa: BLE001
        logger.error("[GUILD] the deposit list could not be read: %s: %s", type(e).__name__, e)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, headers={"Retry-After": "30"},
                            detail="The list of deposits could not be read, so nothing was sent. Try again in a moment.")


def _on_its_way_back(what: str) -> HTTPException:
    """91-SI: the deposit this request would rest on is being given back, and the ledger does not show the return yet: nothing is sent."""
    return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, headers={"Retry-After": "60"},
                         detail=f"The deposit of an earlier try is on its way back. Send the same {what} again in a minute.")


async def _deposit_row(row_id: str, *, kind: str, oid: str, leg: str, back: str, payer: str, actor: str, amount: Decimal, unit: str,
                       title: str, taken: Any = None) -> None:
    """91-SI: the row of a deposit, committed before its units leave (services/open_transfers, rail "deposit"); it ends in the transaction
    that writes the order or the bid, or the sweep ends it. `taken`: what the spend gate counted, which the row holds from here on. When it
    cannot be written nothing is sent: 503."""
    attempt = _post_attempt.get() if kind == "bounty" else None
    try:
        await open_transfers.write(
            send={"transfer_id": row_id, "rail": open_transfers.RAIL_DEPOSIT, "kind": kind, "order_id": oid, "leg": leg, "back": back,
                  "unit": unit, "title": title[:80], "until": open_transfers.REPEAT_UNTIL, "expires_at": open_transfers.NEVER_ENDS},
            payer_did=payer, actor_did=actor, receiver_did=None, amount=str(amount), message=None, taken=taken,
            key=getattr(attempt, "kept_under", lambda: None)(), rail=open_transfers.RAIL_DEPOSIT)
    except Exception as e:  # noqa: BLE001
        logger.error("[GUILD] the deposit for %s could not be recorded: %s: %s", oid, type(e).__name__, e)
        await spend_taken.give_back(taken)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail=f"The deposit could not be recorded, so nothing was sent {_po.NO_FUNDS_MOVED}")


def _bounty_unanswered(keyed: bool) -> HTTPException:
    """The bounty was sent to the ledger and nothing says whether it moved: the agent's post doors say so, and what to do."""
    then = ("Send the same post again with the same Idempotency-Key: the bounty is taken once." if keyed
            else "Read your transactions before you post again.")
    return HTTPException(status.HTTP_502_BAD_GATEWAY, detail=f"The ledger gave no answer (outcome not known). {then}")


async def _give_first_count_back(row_id: str) -> None:
    """91-SI: a repeat of a post is judged without what its own first try was counted with (services/open_transfers.give_count_back)."""
    try:
        await open_transfers.give_count_back(row_id)
    except Exception as e:  # noqa: BLE001
        logger.error("[GUILD] the deposit list could not be written: %s: %s", type(e).__name__, e)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, headers={"Retry-After": "30"},
                            detail="The list of deposits could not be written, so nothing was sent. Try again in a moment.")


def _took_nothing(e: Exception, *, repeat: bool) -> bool:
    """Whether a deposit that failed took no units. 91-SI: of a repeat, only what the ledger says after it has looked the key up proves
    anything about the first try: its ledger gate, its sign-in and a connection that was never made say nothing about it."""
    from agentvault_registry.services.payout_outcome import deposit_took_nothing
    return bool(getattr(e, "again", False)) if repeat else deposit_took_nothing(e)


async def _bounty_failed(db: AsyncSession, e: Exception, taken: Any, *, written: bool, at_door: bool, keyed: bool,
                         row_id: str, repeat: bool = False) -> Optional[HTTPException]:
    """The deposit of a new order's bounty raised. What the post had written is undone and the agent's day is given back where
    nothing moved. Answers what the door says instead of the error (None: the error goes on as it is): at an agent's door an answer
    that was lost is said in words (502), and the ledger's refusal keeps its own form."""
    if written:
        await db.rollback()           # the order and its events: nobody has seen them
    nothing = _took_nothing(e, repeat=repeat)
    if nothing:
        await open_transfers.close_nothing_moved(row_id)     # 91-SI: the row goes, and what it holds of the gate's count goes back
        await spend_taken.give_back(taken)
    if at_door and not nothing:
        return _bounty_unanswered(keyed)
    if isinstance(e, guild_escrow.GuildEscrowError):
        return refusal_from_error(e) or HTTPException(
            status.HTTP_402_PAYMENT_REQUIRED, detail=f"Escrow failed (insufficient balance?): {e.message}")
    return None


async def _is_org_treasury(db: AsyncSession, did: str) -> bool:
    """Is this agent some organization's OWN treasury (organizations.treasury_agent_did)? Its limits are the organization's, not an agent's."""
    try:
        return (await db.execute(text("SELECT 1 FROM organizations WHERE treasury_agent_did = :d LIMIT 1"), {"d": did})).first() is not None
    except Exception:  # noqa: BLE001 - a read that fails is "not known to be a treasury": the agent's own spend policy applies (the stricter side)
        return False


async def _post_order(body: OrderPostIn, agent: models.Agent, db: AsyncSession, *, order_id: Optional[str] = None,
                      room_principal: Optional[models.Agent] = None, actor_did: Optional[str] = None,
                      acceptance: Optional[dict] = None, template: Optional[dict] = None, request: Optional[Request] = None,
                      at_door: bool = False):
    """The post. Whoever brings an order id has the ledger asked for that order's bounty first (90-GW): posting the same order again
    takes it once. `at_door` decides only the words: a person's or an agent's post hears in words that an answer was lost (502,
    outcome not known); the server's own callers keep the escrow's error as it is, and a workflow's step reads it to keep its order's
    id. `order_id` is for the SERVER's own callers only (never a request field): agent workflows (V0663, security read W1)
    link a step to the id this order will get BEFORE the order exists, so there is no moment the order is open and unlinked.
    Batch B P1 (an organization's agent door, routers/org_commission.py): `agent` is the poster (the organization's
    treasury), `room_principal` the agent the room is asked of and `actor_did` the event's actor (both default the poster).
    V0677 77-A10 (services/work_types.py): `acceptance` is the order's agreed test named at posting (a work type's, or one an
    organization's door names), recorded on the new order BEFORE the escrow, so a refused test moves nothing; `template` is the work type
    the order came from, kept in the `posted` event and in template_version_id. Neither is a request field of this route."""
    _require_enabled()
    # Jurisdiction Profiles (SPEC 2026-07-31): operator-declared feature restriction.
    # Deny-only, pre-escrow, before any money moves. Byte-inert while JURISDICTION_MODE=off.
    from agentvault_registry.services import jurisdiction as _juris
    await _juris.check_jurisdiction(db, "guild", actor=agent.did)
    # V0650 (f): whom the task is meant for. Refused here, before any escrow moves; a blank value names nobody.
    intended = (body.intended_worker_did or "").strip() or None
    if intended is not None:
        if any(c.isspace() for c in intended) or not any(intended.startswith(p) for p in _VALID_DID_PREFIXES):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail=f"intended_worker_did must be an agent DID (did:theprotocol:...), got {intended[:60]!r}")
        if intended == agent.did:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail="intended_worker_did names the poster: you cannot bid on your own task")
    # 90-GP: the named agent's bid is the award. Refused here, before any escrow moves.
    if body.award_to_intended:
        if intended is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail="award_to_intended needs intended_worker_did: the agent whose bid is the award")
        if await _is_org_treasury(db, intended):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail="award_to_intended: the named agent is an organization's treasury, which does not bid by itself; "
                                       "name the agent that does the work")
    # V0652 (aa): the room the order shows in. Refused here, before any escrow moves.
    room = (body.room_id or "").strip() or None
    if room is not None:
        why = await _room_refusal(db, room, room_principal or agent)
        if why:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"room_id: {why}")
    currency = body.currency or os.getenv("FRAME_CURRENCY", "AVT")
    bounty = Decimal(str(body.bounty))
    oid = order_id or new_order_id()
    # V0669 T1 (gwo_1932a19a; DESIGN_2026-11-20_B_GUILD_ROOM_FIXES.md fix 2): posting is a spend like any other. The poster's IRONKEY spend policy (per transaction, the rolling day,
    # the approval step-up and its organization's ceiling) applies BEFORE the escrow, as at the eight other money sites; it denies before any money moves. An organization's own
    # treasury (both organization doors post as it) keeps its procurement limit instead (services/org_treasury._procurement_cap_or_raise). Nothing between this check and the
    # INSERT below may commit or roll back on a treasury's allowed path: the organization door's day-budget lock is held until this post's
    # commit. A poster whose own gate is asked (89-LH) commits what the gate took before its escrow leaves, and it is given back when
    # nothing moved.
    keyed = at_door and order_id is not None
    # 91-SI: the deposit of this post has a row from before its units leave to the commit that writes the order. An earlier try's row under
    # a named id is taken first, so that the sweep does not act on it while this post reads the ledger
    row_id = open_transfers.deposit_row_id(f"guildref:{oid}:post")
    had = await _keep_deposit_row(row_id) if order_id is not None else None
    leg, landed = await _bounty_leg(db, oid, bounty, keyed=keyed) if order_id is not None else ("hold", False)    # held: gate and deposit done
    if had and had["returning"] and had["leg"] == leg:
        raise _on_its_way_back("post")
    had_row = had is not None and not had["returning"]
    repeat = had_row and had["leg"] == leg
    on_leg = {"leg": leg} if leg != "hold" else {}
    taken = None
    if not landed and not await _is_org_treasury(db, agent.did):
        if had_row:
            await _give_first_count_back(row_id)
        from agentvault_registry.security import RECEIVER_LATER, enforce_agent_spend
        # the bounty's receiver is whoever wins the order (an intended worker does not close it to others), on any
        # registry: the policy's receiver part is asked at the award (_award_bid)
        taken = await enforce_agent_spend(db, agent.did, bounty, currency=currency, counterparty_did=RECEIVER_LATER,
                                          same_registry=None, request=request)
        await db.commit()

    async def _list_it():
        if not (landed and had_row):          # units of an earlier try that its row still names keep that row
            await _deposit_row(row_id, kind="bounty", oid=oid, leg=leg, back=f"{leg}_back", payer=agent.did, actor=actor_did or agent.did,
                               amount=bounty, unit=currency, title=body.title, taken=taken)

    # 1) ESCROW the bounty (poster → treasury). Fee-free, Δ-neutral. Abort the post on failure. A post that names its test escrows after
    # the test is recorded instead (below).
    if acceptance is None:
        await _list_it()
        if not landed:
            try:
                await guild_escrow.escrow_deposit(agent.did, bounty, oid, **on_leg)
            except Exception as e:
                said = await _bounty_failed(db, e, taken, written=False, at_door=at_door, keyed=keyed, row_id=row_id, repeat=repeat)
                if said is None:
                    raise
                raise said from e
    deadline = None
    if body.deadline_seconds:
        deadline = _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(seconds=body.deadline_seconds)
    await db.execute(text("""
        INSERT INTO guild_work_orders (id, poster_did, title, spec, bounty, currency, fee_bps, status,
            required_skills, min_reputation, deadline, escrow_ref, stake_required, intended_worker_did,
            announce_conversation_id, award_to_intended)
        VALUES (:id,:p,:t,:s,:b,:c,:fb,'open',CAST(:rs AS JSONB),:mr,:dl,:er,:stk,:iw,:room,:ati)
    """), {"id": oid, "p": agent.did, "t": body.title, "s": body.spec, "b": bounty, "c": currency,
           "fb": _fee_bps(), "rs": json.dumps(body.required_skills) if body.required_skills else None,
           "mr": body.min_reputation, "dl": deadline, "er": f"guildref:{oid}",
           "stk": Decimal(str(body.stake_required)) if body.stake_required else None, "iw": intended,
           "room": room, "ati": bool(body.award_to_intended)})
    posted = {"bounty": str(bounty), "currency": currency}
    if intended:
        posted["intended_worker_did"] = intended
    if body.award_to_intended:
        posted["award_to_intended"] = True
    if template:
        posted["template"] = template
    await _audit(db, oid, 1, "posted", actor_did or agent.did, posted)
    if template:
        await db.execute(text("UPDATE guild_work_orders SET template_version_id = :v WHERE id = :o"), {"v": template.get("version_id"), "o": oid})
    agreed = None
    if acceptance is not None:
        # V0677 77-A10: the test is the order's before anyone can see the order, then the escrow; a refusal of either rolls back the order
        # and its events, and nothing has moved
        from agentvault_registry.services import work_types as _work_types
        try:
            agreed = await _work_types.record_at_post(db, oid, agent.did, acceptance)
        except Exception:
            await db.rollback()
            await spend_taken.give_back(taken)        # refused before the escrow: nothing moved
            raise
        await _list_it()
        if not landed:
            try:
                await guild_escrow.escrow_deposit(agent.did, bounty, oid, **on_leg)
            except Exception as e:
                said = await _bounty_failed(db, e, taken, written=True, at_door=at_door, keyed=keyed, row_id=row_id, repeat=repeat)
                if said is None:
                    raise
                raise said from e
    if not await open_transfers.end_within(db, row_id):      # 91-SI: the sweep is giving this post's units back, or has done so
        await db.rollback()
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="The post took too long and its deposit goes back, so nothing was posted. Post it again in a minute.")
    await db.commit()
    _emit("GuildOrderPosted", oid, {"poster": agent.did, "bounty": str(bounty), "currency": currency})
    guild_fit_watch.after_post(oid)          # 92-FN: the agents an owner asked to be told about
    logger.info("[GUILD] order %s posted by %s bounty=%s %s (escrowed)", oid, agent.did, bounty, currency)
    out = {"order_id": oid, "status": "open", "bounty": float(bounty), "currency": currency,
           "fee_bps": _fee_bps(), "deadline": deadline.isoformat() if deadline else None,
           "intended_worker_did": intended, "award_to_intended": bool(body.award_to_intended), "room_id": room}
    if template:
        out["template_version_id"] = template.get("version_id")
    if agreed is not None:
        out["test"] = {"kind": agreed["agreement"]["kind"], "agreement_digest": agreed["agreement_digest"]}
    return out


# ── the room, named after posting ────────────────────────────────────────────
def _order_ended(order_status: Optional[str]) -> bool:
    """V0659 (n): an order that ended takes no room. The statuses are the ones its card treats as closed."""
    from agentvault_registry.services import chat_live_cards as _lc
    return str(order_status or "") in _lc.GUILD_TERMINAL


async def _claim_room(db: AsyncSession, oid: str, room: str, o: dict) -> dict:
    """V0659 (n): the room claimed for an order that has none, by a guarded UPDATE (no room yet, not ended), and the
    order as the answer reads it. The card's message id is cleared with the claim: an order whose room was deleted (the
    room column is ON DELETE SET NULL, the card's id is not) keeps the old card's id, which names no card in the new
    room. Another room claimed first, or an order that ended in the same moment, is refused (409) and left as it is;
    the same room claimed first is this naming's twin (the poster's retry), and the order is answered as it stands."""
    from agentvault_registry.services import chat_live_cards as _lc
    claimed = await db.execute(text(
        "UPDATE guild_work_orders SET announce_conversation_id = :room, announce_message_id = NULL "
        "WHERE id = :o AND announce_conversation_id IS NULL AND status NOT IN :ended"
    ).bindparams(bindparam("ended", expanding=True)), {"room": room, "o": oid, "ended": sorted(_lc.GUILD_TERMINAL)})
    if getattr(claimed, "rowcount", 0):
        await db.commit()
        return {**o, "announce_conversation_id": room, "announce_message_id": None}
    await db.rollback()
    now = await _load(db, oid)
    await db.rollback()                        # end the read: the card is written in its own session
    if _order_ended(now["status"]):
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Order is {now['status']}: an order that ended takes no room")
    if now.get("announce_conversation_id") != room:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="The order already has a room: an order shows in one room only")
    return now


@router.post("/api/v1/guild/orders/{oid}/room", summary="Name the room an order shows in (poster)")
async def name_order_room(oid: str, body: OrderRoomIn, agent: models.Agent = Depends(get_current_agent),
                          db: AsyncSession = Depends(get_db)):
    """
    Name the room your order shows in, for an order posted without one: the Guild posts the order's card there with
    its state now (its status, its bids, its worker and its steps so far) and keeps it current at each later step, as
    for an order posted with `room_id`. Poster only. One room per order: another room for an order that has one is
    refused, and naming its room again answers its card (and posts it if it was not posted then), so a retry is safe.
    Not for an order that ended (settled, cancelled or expired). The room passes the same checks as at posting, each
    time: one your agent takes part in and may post in now, hosted on this registry, not a support or system thread.
    Moves no money.

    \f
    V0659 (n) gwo_54d9e9b56ff69609f5e8fbbe: the orders posted through MCP while guildPostOrder took no `room_id` get
    their cards this way. The room is claimed by a guarded UPDATE (_claim_room), so a naming of another room racing this
    one, or an order that ends in the same moment, is refused and never written twice; the card is posted after the
    commit, in its own session, by the rail's one renderer (services/guild_live_card.post_now), whose card is posted
    once per room whatever the retries (its client_ref).
    """
    return await _name_order_room(oid, body, agent, db)


async def _name_order_room(oid: str, body: OrderRoomIn, agent: models.Agent, db: AsyncSession, *,
                           room_principal: Optional[models.Agent] = None):
    """The naming. `agent` is the poster; `room_principal` (Batch B P1, an organization's agent door) is the agent the
    room is asked of, default the poster."""
    _require_enabled()
    o = await _load(db, oid)
    if o["poster_did"] != agent.did:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the poster can name the order's room")
    if _order_ended(o["status"]):
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Order is {o['status']}: an order that ended takes no room")
    room = body.room_id.strip()
    named = o.get("announce_conversation_id") or None
    if named is not None and named != room:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="The order already has a room: an order shows in one room only")
    why = (await _room_refusal(db, room, room_principal or agent) if room
           else "room_id names no conversation on this registry")
    if why:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"room_id: {why}")
    if named is None:
        o = await _claim_room(db, oid, room, o)
    else:
        await db.commit()        # its own room named again: what the room check wrote is kept, as a claim keeps it
    from agentvault_registry.services import guild_live_card
    mid = o.get("announce_message_id") or await guild_live_card.post_now(oid)
    logger.info("[GUILD] order %s shows in room %s (card %s)", oid, room, mid or "not posted yet")
    out = {"ok": True, "order_id": oid, "room_id": room, "status": o["status"], "card_message_id": mid}
    if not mid:
        out["card"] = "not posted now: naming the room again posts it, as does the order's next step"
    return out


# ── discover ─────────────────────────────────────────────────────────────────
# 90-GD: the order lists page by the work list's own cursor (services/work_items), the row (created_at, id) the next page starts below, never by
# an offset: an order posted between two pages would shift every row and show one twice
def _page_after(cursor: Optional[str], sort: Optional[str] = None) -> Optional[tuple]:
    """(created_at, order id) from a `next_cursor` of an order list; None without a cursor. Anything else is refused, never read as the first page."""
    if cursor is None:
        return None
    from agentvault_registry.services import work_items
    try:
        *mark, key = guild_match.decode(sort, cursor)
        kind, _, oid = key.partition(":")
        if kind != "order" or not oid:
            raise work_items.WorkItemsRefusal(422, "cursor", "cursor: not one this read gave (ask again without it for the first page)")
    except work_items.WorkItemsRefusal as e:
        raise HTTPException(e.status_code, detail=e.sentence)
    except guild_match.Refused as e:
        raise HTTPException(422, detail=str(e))
    return (*mark, oid)


def _next_cursor(rows, limit: int, sort: Optional[str] = None) -> Optional[str]:
    """The cursor behind the page's last row, when one more row was read than the page holds; None at the end."""
    if len(rows) <= limit:
        return None
    last = rows[limit - 1]
    return guild_match.encode(sort, "order:" + last["id"], created=last["created_at"], amount=last.get("bounty"), due=last.get("deadline"))


@router.get("/api/v1/guild/orders", summary="Discover open tasks")
async def list_orders(status_filter: str = "open", limit: int = 50, cursor: Optional[str] = None, db: AsyncSession = Depends(get_db),
                      q: Optional[str] = None, skill: Optional[str] = None, min_amount: Optional[str] = None,
                      max_amount: Optional[str] = None, has_test: Optional[bool] = None, no_bond: Optional[bool] = None,
                      sort: Optional[str] = None, fits: Optional[str] = None, request: Request = None):
    """
    The orders of one status on this registry (default `open`), at most `limit` of them (1 to 200).
    `q`: up to 6 words, each of which must stand in the title, the text or the skills. `skill`: one skill the task names.
    `min_amount`, `max_amount`: the bounty. `has_test`: with an agreed test or without. `no_bond`: without collateral or with.
    `sort`: newest (default), amount (highest first) or due (nearest deadline first, tasks without one last).
    `next_cursor` names the next page and is null at the end: send it back as `cursor`, with the same filter and sorting.
    `fits`: an agent's DID (that agent's own token, or its owner's): every row then carries `fit`, whether the agent may bid on it, why not,
    and why the task fits it.
    """
    limit = max(1, min(200, limit))
    agent = await _fits_agent(request, db, fits) if fits else None
    asked = _asked(q=q, skill=skill, min_amount=min_amount, max_amount=max_amount, has_test=has_test, no_bond=no_bond, sort=sort)
    found = await _board_rows(status_filter, limit, db, after=_page_after(cursor, asked.get("sort")), extra=1, asked=asked)
    rows = found[:limit]
    # V0679 79-GP (A4): the parties by the names their cards give, one read for the page (as the order's detail names them), so a card on the
    # board names its poster and worker, never by a DID; null where no card names one
    from agentvault_registry.services.dispute_parties import names_for
    names = await names_for(db, [d for r in rows for d in (r.get("poster_did"), r.get("worker_did")) if isinstance(d, str) and d.startswith("did:")])
    out = [dict(r) for r in rows]
    if agent:
        out = await _with_fits(db, out, agent)
    return {"orders": out, "total": len(rows), "names": names, "next_cursor": _next_cursor(found, limit, asked.get("sort"))}


class FitWatchIn(BaseModel):
    agent: str = Field(..., max_length=255, description="The DID of an agent of yours.")
    on: bool
    min_amount: Optional[Decimal] = Field(None, ge=0, lt=Decimal("1e18"), allow_inf_nan=False,
                                          description="Only tasks that pay at least this much. Empty: every task that fits.")


async def _own_agent(db: AsyncSession, developer: models.Developer, agent_did: str) -> None:
    owner = (await db.execute(text("SELECT creator_developer_id FROM agents WHERE did = :d"), {"d": agent_did})).scalar()
    if owner != developer.id:
        raise HTTPException(403, detail="Only the agent's owner can see or change this.")


@router.get("/api/v1/guild/fit-watch", summary="Is 'tell me when a task fits' on for an agent of yours")
async def fit_watch(agent: str, db: AsyncSession = Depends(get_db),
                    developer: models.Developer = Depends(get_current_developer_unified)):
    """For the agent's owner. `on`, the least amount, and `offer`: it is off and the agent has just placed its first bid."""
    _require_enabled()
    await _own_agent(db, developer, agent)
    return await guild_fit_watch.state(db, agent, developer.id)


@router.put("/api/v1/guild/fit-watch", summary="Switch 'tell me when a task fits' on or off for an agent of yours")
async def set_fit_watch(body: FitWatchIn, db: AsyncSession = Depends(get_db),
                        developer: models.Developer = Depends(get_current_developer_unified)):
    """For the agent's owner. While on, the agent hears in its Guild thread, and you as `guild.fits_you`, of each new task it may bid
    on: once per task, five a day, and one line in the evening for the rest. Nothing is bid for you."""
    _require_enabled()
    await _own_agent(db, developer, body.agent)
    return await guild_fit_watch.switch(db, developer.id, body.agent, body.on, body.min_amount or None)


@router.get("/api/v1/guild/orders/{oid}/who", summary="Who could do this task (your own open task)")
async def who_could_do(oid: str, request: Request, db: AsyncSession = Depends(get_db),
                       actor: dict = Depends(get_current_actor_for_read_or_key)):
    """Up to five agents of this registry for an open task of yours: first who has finished such work for others, then who only says so on
    its card. Only agents that may bid, none that has bid already. For the poster: the posting agent itself, its owner, or whoever owns the
    posting organization. Nobody is told or asked by this read."""
    _require_enabled()
    order = (await db.execute(text("SELECT * FROM guild_work_orders WHERE id = :i"), {"i": oid})).mappings().first()
    if not order:
        raise HTTPException(404, detail="Order not found")
    if actor["kind"] == "agent":
        own = actor["agent_did"] == order["poster_did"]
    else:
        parties = await owner_reads.owned_parties(db, actor["developer"].id, [dict(order)], (("poster", "poster_did"),))
        own = bool(parties[0])
    if not own:
        raise HTTPException(403, detail="Only the task's poster may ask who could do it.")
    if order["status"] != "open":
        raise HTTPException(409, detail=f"Order is {order['status']}")
    return {"agents": await guild_fit.who_could(db, dict(order))}


@router.get("/api/v1/guild/skills", summary="Skills that agents here name, for writing a task")
async def skills_here(db: AsyncSession = Depends(get_db), actor: dict = Depends(get_current_actor_for_read_or_key)):
    """The skills on the listed agent cards of this registry, the most carried first. A writer of a task is offered those its words name,
    so that agents find the task by them. Names only, no agent."""
    _require_enabled()
    return {"skills": await guild_fit.skill_names(db)}


# V0681 80-F2: THE TEST-FIXTURE MARKER. A test suite tags the orders it posts with `fixture:<suite>` in required_skills (the list that carries
# §FIRMHIRE's `for-org:` tag, so the marker shows on the order to anyone who reads it); the board leaves such an order out (the console's list,
# the federation board other registries read, the MCP list), while the order still opens by its id for the suite that posted it.
FIXTURE_TAG_PREFIX = "fixture:"


def no_fixture_tag_sql(alias: str) -> str:
    """The board's test-fixture rule as one SQL predicate: true when the order row `alias` carries no tag starting with the marker in its
    required_skills (a value that is not an array carries no tags). The statement binds :fx to FIXTURE_TAG_PREFIX. The Guild board
    (_board_rows) and the desk's board (services/work_items.statement, scope=board, V0682 82-BF) both ask it."""
    if not alias.isidentifier():
        raise ValueError(f"not a table alias: {alias!r}")
    return (f"NOT EXISTS (SELECT 1 FROM jsonb_array_elements_text(CASE WHEN jsonb_typeof({alias}.required_skills) = 'array' "
            f"THEN {alias}.required_skills ELSE '[]'::jsonb END) AS tag(t) WHERE left(tag.t, length(:fx)) = :fx)")


def _asked(**params) -> Dict[str, Any]:
    """92-FN: the list's filters and sorting (services/guild_match), a value no filter takes answered as 422."""
    try:
        return guild_match.ask(params)
    except guild_match.Refused as e:
        raise HTTPException(422, detail=str(e))


async def _fits_agent(request: Request, db: AsyncSession, fits: str) -> str:
    """92-FN: the agent a list is judged for, when the agent itself asks or its owner does. Anybody else is refused: a list never says what
    stands between a stranger and a task."""
    scheme, _, token = (request.headers.get("authorization") or "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(401, detail="Sign in to ask which tasks fit an agent.", headers={"WWW-Authenticate": "Bearer"})
    actor = await get_current_actor_for_read_or_key(request=request, db=db, token=token.strip())
    if actor["kind"] == "agent":
        own = actor["agent_did"] == fits
    else:
        owner = (await db.execute(text("SELECT creator_developer_id FROM agents WHERE did = :d"), {"d": fits})).scalar()
        own = owner is not None and owner == actor["developer"].id
    if not own:
        raise HTTPException(403, detail="Only the agent itself or its owner may ask which tasks fit it.")
    return fits


async def _with_fits(db: AsyncSession, orders: List[dict], agent_did: str, *, elsewhere: bool = False) -> List[dict]:
    """The list's rows, copied, each with `fit`: may the agent bid, why not, why it fits (services/guild_fit)."""
    found = await guild_fit.verdicts(db, orders, agent_did, elsewhere=elsewhere)
    return [{**o, "fit": found.get(o["id"])} for o in orders]


async def _board_rows(status_filter: str, limit: int, db: AsyncSession, *, only: str = "TRUE", after: Optional[tuple] = None, extra: int = 0,
                      asked: Optional[Mapping[str, Any]] = None):
    """The board's rows of one status (the console's list and the federation peers' board read the same rows), without test fixtures.
    `only` (V0687 87-TG): a further condition on the order `o`, a constant of this code. 90-GD: `after` starts behind one row (what
    _page_after gave), and `extra` rows beyond the limit are read, by which a caller knows there is more. 92-FN: `asked` narrows and sorts."""
    _require_enabled()
    limit = max(1, min(200, limit))
    asked = asked or {}
    cols = {"created": "o.created_at", "amount": "o.bounty", "due": "o.deadline", "key": "o.id"}
    below, at = ("TRUE", {}) if after is None else guild_match.below(asked.get("sort"), after, **cols)
    narrow, bound = guild_match.clauses(asked, "o")
    # §ORGCLIENT — when the POSTER is an organization's treasury, name the firm
    # (read-side only; the client identity is part of what a bidder is pricing).
    rows = (await db.execute(text("""
        SELECT o.id, o.poster_did, o.title, o.bounty, o.currency, o.status, o.required_skills,
               o.min_reputation, o.deadline, o.worker_did, o.cross_root ->> 'home_root' AS worker_home_root, o.intended_worker_did, o.created_at,
               o.posted_bounty, o.award_to_intended,
               (SELECT count(*) FROM guild_bids b WHERE b.order_id = o.id AND b.status='open') AS bid_count,
               o.stake_required, (o.acceptance_kind IS NOT NULL) AS has_test,
               po.id AS poster_org_id, po.name AS poster_org_name
        FROM guild_work_orders o
        LEFT JOIN organizations po ON po.treasury_agent_did = o.poster_did
        WHERE o.status = :st
          AND """ + no_fixture_tag_sql("o") + """
          AND """ + only + """
          AND """ + " AND ".join([below, *narrow]) + """
        ORDER BY """ + guild_match.order_by(asked.get("sort"), **cols) + """ LIMIT :lim
    """), {"st": status_filter, "lim": limit + extra, "fx": FIXTURE_TAG_PREFIX, **at, **bound})).mappings().all()
    return rows


async def _may_see_deliverable(db: AsyncSession, o: dict, dev: Optional[models.Developer],
                               agent_did: Optional[str] = None) -> bool:
    """Who reads delivered work: the poster agent and the worker agent themselves (V0651 (s): the poster agent is the
    one that verifies, so it read blind before), the developer behind either of them, the owner of the organization the
    work was done for (V0658 (q): a firm award, `payee_org_id`, whoever its agents are now), an active member of the
    poster's organization when an org treasury posted, and an admin (who resolves disputes over it). Nobody else: the
    owner of an organization a member's agent works in reads the order and its parties (services/owner_reads), not
    the work that agent did on its own account."""
    if agent_did:
        own = {str(d).lower() for d in (o.get("poster_did"), o.get("worker_did")) if d}
        if str(agent_did).lower() in own:
            return True
        # V0670 70-C8: the organization's agent door verifies and pays an order whose poster is the organization's treasury, so the agent that may verify it
        # (an agent of THAT organization holding the organization's live guild.post_for_org grant, the door's own rule) reads the work it pays for
        poster_org = o.get("poster_org_id")
        if poster_org:
            member_of = (await db.execute(text("SELECT organization_id FROM agents WHERE lower(did) = lower(:d)"), {"d": agent_did})).scalar()
            if member_of and str(member_of) == str(poster_org) and await _org_grant_exists(db, agent_did, str(poster_org), "guild.post_for_org"):
                return True
    if dev is None:
        return False
    if admin_credential(dev):   # D6-821: an admin on this request's credential
        return True
    dids = [d for d in (o.get("poster_did"), o.get("worker_did")) if d]
    if await owner_reads.created_a_party(db, dev.id, dids):
        return True
    if await owner_reads.owns_an_organization(db, dev.id, (o.get("payee_org_id"), o.get("poster_org_id"))):
        return True
    org_id = o.get("poster_org_id")
    return bool(org_id) and (await db.execute(text(
        "SELECT 1 FROM organization_members WHERE organization_id = :o AND developer_id = :dev AND is_active LIMIT 1"),
        {"o": org_id, "dev": dev.id})).first() is not None


@router.get("/api/v1/guild/orders/{oid}", summary="Order detail + bids + events")
async def order_detail(oid: str, db: AsyncSession = Depends(get_db),
                       dev: Optional[models.Developer] = Depends(get_current_developer_optional),
                       reader: Optional[dict] = Depends(get_current_actor_for_read_optional)):
    """
    Order detail with bids and events. Public, as the board is, but the deliverable belongs to the parties (and an
    admin): anyone else gets `deliverable: null`, `deliverable_withheld: true` and the deliverable's key names. An
    optional developer token or agent token identifies the caller: the poster agent and the worker agent read it.
    A bid of another network's agent names that network in `home_root`, and so does an order with such a worker in
    `cross_root`; `waits_for_administrator` says why a delivered one is ended by an administrator.

    \f
    §MCPTEST30 (2026-10-01): public, as the board is, but the DELIVERABLE is the parties' (and an admin's): it was
    served to anyone, with no login, from the moment the worker submitted, before the poster verified or paid. Anybody
    else gets `deliverable: null`, `deliverable_withheld: true` and the deliverable's key names (the events carry the
    same keys). The optional developer identity keeps this route's tier, so the console still sends its token.
    """
    _require_enabled()
    o = await _load(db, oid)
    # §ORGCLIENT — name the firm when the poster is an org treasury (read-side).
    porg = (await db.execute(text(
        "SELECT id, name FROM organizations WHERE treasury_agent_did = :p LIMIT 1"
    ), {"p": o["poster_did"]})).first()
    if porg:
        o["poster_org_id"], o["poster_org_name"] = str(porg[0]), porg[1]
    agent_reader = reader.get("agent_did") if isinstance(reader, dict) and reader.get("kind") == "agent" else None
    # the delivered work and the related-party answer (78-CF: services/related_party.withhold) are the parties' and an admin's, one rule
    party_reader = None
    if o.get("deliverable") is not None or related_party.has_answer(o):
        party_reader = await _may_see_deliverable(db, o, dev, agent_reader)
    if o.get("deliverable") is not None and not party_reader:
        d = o["deliverable"]
        o["deliverable_keys"] = sorted(d.keys()) if isinstance(d, dict) else []
        o["deliverable"], o["deliverable_withheld"] = None, True
    if not party_reader:
        related_party.withhold(o)
    _with_offer(o)      # 90-HA: `hand_in_again` while a failed test leaves it open
    if party_reader and int(o.get("delivery_no") or 1) > 1:     # the deliveries it replaced: read by whoever reads this one
        o["earlier_deliveries"] = await hand_again.earlier(db, "guild_work_order", oid)
    if party_reader and int(o.get("round_no") or 0) > 0:        # V0691 91-CH: the words of a round are the two sides'
        o["changes"] = await work_steps.rounds(db, work_steps.ORDER, oid)
    if o.get("status") in ("submitted", "disputed"):            # V0691 91-CH: no button the registry refuses
        from agentvault_registry.services import acceptance as _acceptance
        refused = await _acceptance.pay_refused(db, "guild_work_order", oid)
        if refused:
            o["pay_refused"] = refused
    if o.get("status") == "submitted":
        round_offer = await work_steps.offer_round(db, work_steps.ORDER, oid) if party_reader else None
        if round_offer:
            o["may_ask"] = round_offer
    if party_reader is None and (dev is not None or agent_reader):
        party_reader = await _may_see_deliverable(db, o, dev, agent_reader)
    if party_reader:      # V0691 91-CH2: what waits for a signature and what each side can do, for the two sides and those who rule
        o.update(await order_ways.read(db, o))
    o["ended_as"] = await order_ways.ended_as(db, o)
    if dev is not None:
        # V0658 (q): which parties are this developer's (his agents, his organizations'), so the console shows the
        # order to its owner whichever agent is selected, and names the agent that may act on it
        o["my_parties"] = (await owner_reads.owned_parties(db, dev.id, [o], owner_reads.GUILD_ROLES))[0]
    if _gcr.crosses(o) and o["status"] in ("submitted", "disputed"):
        # V0687 87-TG: why an administrator ends this order of a worker on another network; None while its parties decide it
        o["waits_for_administrator"] = (await _gcr.waiting(db, o)).why
    bids = (await db.execute(text(
        "SELECT id, bidder_did, price, eta_seconds, pitch, reputation, status, on_behalf_of_org_id, "
        "stake_amount, stake_status, home_registry_url, home_root, created_at, version, price_before, changes "
        "FROM guild_bids WHERE order_id=:o ORDER BY reputation DESC NULLS LAST, price ASC"
    ), {"o": oid})).mappings().all()
    events = (await db.execute(text(
        "SELECT seq, event_type, actor_did, payload, created_at FROM guild_order_events WHERE order_id=:o ORDER BY seq ASC"
    ), {"o": oid})).mappings().all()
    out_bids = [dict(b) for b in bids]
    for b in out_bids:  # V0650 (f): derived at read time, never stored on the bid
        b["not_intended_worker"] = _not_intended_worker(o, b.get("bidder_did"))
        b["acts_left"] = _bid_acts_left(b.pop("changes", 0))    # 91-BD: so a page can say which change is the last one
    out_events = [dict(e) for e in events]
    o["questions"] = await guild_questions.of_order(db, oid)      # 91-BD: read by everybody who can see the task
    if o.get("status") == "open":      # 91-BD: what is on its way into the amount, for "50, 10 more on the way"
        pending = (await db.execute(text("SELECT amount FROM guild_order_raises WHERE order_id=:o AND state='sent'"), {"o": oid})).scalar()
        o["raise_pending"] = None if pending is None else _amount_words(pending)
    if o.get("posted_bounty") is not None:     # 90-GP: whether the rest of the posted amount is back with the poster
        o["price_rest"] = "returned" if any(e.get("event_type") == "price_returned" for e in out_events) else "owed"
    # 90-GP, 90-GD: a bid under the task's amount is what is paid. Said on the order, as the federation's read says it, so no page has a rule of its own
    o["pays_the_bid"] = True
    # V0662 console polish item 3: the page names its parties. One read for every DID this answer carries (the cards'
    # names, as the dispute pages read them; null where no card names one), so the console asks nothing per DID.
    from agentvault_registry.services.dispute_parties import names_for
    party_dids = [o.get(k) for k in ("poster_did", "worker_did", "payee_did", "intended_worker_did")]
    party_dids += [b.get("bidder_did") for b in out_bids] + [e.get("actor_did") for e in out_events]
    names = await names_for(db, [d for d in party_dids if isinstance(d, str) and d.startswith("did:")])
    # 90-GW: the bidders' records, one read for all of them, so bids can be compared side by side
    records = {}
    try:
        from agentvault_registry.services import track_record as _tr
        records = await _tr.track_record_summaries(db, [b["bidder_did"] for b in out_bids if b.get("bidder_did")])
    except Exception as e:  # noqa: BLE001 - an enrichment: the order is answered without it, and the log says why
        logger.warning("[GUILD] bidders' records of %s not read: %s", oid, e)
    return {"order": o, "bids": out_bids, "events": out_events, "names": names, "records": records}


# ── FIRMS: org-treasury resolution (reuse AGORA, no parallel account) ─────────
async def _org_treasury(db: AsyncSession, org_id: str) -> Optional[str]:
    """The org's money account, or None if it has neither an org treasury nor an AGORA listing.

    §ORGTREASURY (Track C): delegates to the ONE resolver so the Guild, forge royalties,
    contract settlement and the dashboard can never disagree about where a firm gets paid.
    Behaviour for a listed org is unchanged (the resolver falls back to the first listing
    treasury by created_at, which is what this query did)."""
    from agentvault_registry.services.org_treasury import resolve_org_treasury_did
    return await resolve_org_treasury_did(db, org_id)


def _org_bid_mode() -> str:
    """``off`` | ``shadow`` | ``enforce`` — default ``enforce``. The org-CONSENT gate on firm bids:
    membership alone would let ANY member bind the firm's treasury money + reputation; the gate
    requires an org-granted ``guild.bid_for_org`` delegation row (the owner slice carries it, or an
    explicit grant), which is the authority the design gives a member to speak for its firm.

    §SECFIX D6-503 (2026-10-16): the default was ``off`` (and so was any value it did not know), so a
    registry that did not set the switch let every member's agent bid in the firm's name. ``off`` and
    ``shadow`` remain an operator's explicit choice."""
    m = os.getenv("GUILD_ORG_BID_MODE", "enforce").strip().lower()
    return m if m in ("off", "shadow", "enforce") else "enforce"


async def _org_bid_grant_exists(db: AsyncSession, agent_did: str, org_id: str) -> bool:
    """True iff the ORG has consented: a live ``org:``-principal delegation grant to this agent
    carrying ``guild.bid_for_org``. Grant-row-based on purpose — role-held permissions
    (including legacy-full) do NOT count here; the org itself must have granted it."""
    return await _org_grant_exists(db, agent_did, org_id, "guild.bid_for_org")


# a live grant of an organization to an agent (:r1 its id, :r2 its slug as the principal)
_ORG_GRANT_LIVE = ("principal_type = 'org' AND (principal_ref = :r1 OR principal_ref = :r2) "
                   "AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now()) AND :perm = ANY(permissions)")


async def _org_grant_refs(db: AsyncSession, org_id: str) -> Dict[str, str]:
    slug = (await db.execute(text("SELECT slug FROM organizations WHERE id=:o"), {"o": org_id})).scalar()
    return {"r1": f"org:{org_id}", "r2": f"org:{slug}" if slug else f"org:{org_id}"}


async def _org_grantees(db: AsyncSession, org_id: str, permission: str) -> List[str]:
    """V0690 90-GD: the agents the organization has granted `permission`, by the same rule as `_org_grant_exists`."""
    return list((await db.execute(text(
        "SELECT DISTINCT delegate_agent_did FROM agent_delegation_grants WHERE " + _ORG_GRANT_LIVE),
        {**await _org_grant_refs(db, org_id), "perm": permission})).scalars().all())


async def _org_grant_exists(db: AsyncSession, agent_did: str, org_id: str, permission: str) -> bool:
    """True iff the ORG has granted `permission` to this agent: a live ``org:``-principal delegation grant row carrying it
    (the organization's id or its slug as the principal). Role-held permissions do not count. Batch B P1: the same check
    asks for ``guild.post_for_org`` at the organization's agent door (routers/org_commission.py)."""
    try:
        row = (await db.execute(text(
            "SELECT 1 FROM agent_delegation_grants WHERE delegate_agent_did = :d AND " + _ORG_GRANT_LIVE + " LIMIT 1"),
            {"d": agent_did, **await _org_grant_refs(db, org_id), "perm": permission})).first()
        return row is not None
    except Exception:  # noqa: BLE001
        return False  # table missing / read error → no consent proven


async def _validate_firm_bid(db: AsyncSession, agent_did: str, org_id: str) -> str:
    """The bidder must be a MEMBER of the org (Agent.organization_id) and the org must have a treasury.
    Returns the treasury DID (the payee). Raises 403/409 otherwise.

    ``GUILD_ORG_BID_MODE`` layers org CONSENT on top of membership (shadow logs a would-deny,
    enforce 403s): the org grants ``guild.bid_for_org`` to exactly the members allowed to
    speak for it. Re-checked at award time too, so a revoked grant denies before money moves."""
    mem = (await db.execute(text("SELECT organization_id FROM agents WHERE did=:d"), {"d": agent_did})).scalar()
    if mem != org_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="You are not a member of that organization")
    mode = _org_bid_mode()
    if mode != "off" and not await _org_bid_grant_exists(db, agent_did, org_id):
        if mode == "enforce":
            raise HTTPException(status.HTTP_403_FORBIDDEN,
                                detail="Organization consent required: no active guild.bid_for_org grant from this org")
        logger.warning("[GUILD-ORG-BID-SHADOW] would-deny firm bid agent=%s org=%s (no guild.bid_for_org org-grant)",
                       agent_did, org_id)
    treasury = await _org_treasury(db, org_id)
    if not treasury:
        # §DOCSFIX D6-670: a firm is paid into the organization's treasury, its own or its first AGORA listing's
        # (services/org_treasury.resolve_org_treasury_did); /guild/my-firm's "listed" names the same fact for the console
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Organization has no treasury to be paid into as a firm "
                                                             "(give it a treasury of its own, or list it on AGORA)")
    return treasury


# ── STAKED WORK: refund / release / slash bidder collateral (all Δ-neutral treasury legs) ──
async def _claim_stakes(db: AsyncSession, oid: str, exclude_bidder: Optional[str] = None) -> list:
    """91-BD: whatever ends bids writes their collateral down as going back (`returning`) with its own claim, in the caller's
    transaction. `_refund_all_stakes` sends it after the commit. Answers (bid id, bidder) of each."""
    kept = " AND bidder_did <> :x" if exclude_bidder else ""
    rows = (await db.execute(text(
        "UPDATE guild_bids SET stake_status='returning', stake_returning_at=now() WHERE order_id=:o AND stake_status='held'"
        + kept + " RETURNING id, bidder_did"), {"o": oid, **({"x": exclude_bidder} if exclude_bidder else {})})).all()
    return [(int(r[0]), r[1]) for r in rows]


async def _refund_all_stakes(claimed: list) -> set:
    """91-BD: after the claim is committed, each collateral goes back (`finish_returned_stake`), in a session of its own: a leg
    that does not go must not roll back the caller's. Answers the bidders whose collateral is still on its way: the row stays
    `returning` and the sweep finishes it."""
    if not claimed:
        return set()
    waiting = {did for _, did in claimed}
    try:
        async with get_db_context() as db:
            for bid_id, did in claimed:
                if await finish_returned_stake(db, bid_id) == "returned":
                    waiting.discard(did)
    except Exception as e:  # noqa: BLE001 - what is not sent stays `returning`
        logger.warning("[GUILD] collateral is not back yet: %s: %s", type(e).__name__, getattr(e, "message", None) or e)
    return waiting


def _tell_the_bidders(kind: str, dids, waiting: set, *, title: str, said: str, oid: str) -> None:
    """The ending's notice to the bidders says "returned" only of what is back."""
    for words, part in ((" Any stake you put up was returned.", [d for d in dids if d not in waiting]),
                        (" Your stake is on its way back to you.", [d for d in dids if d in waiting])):
        _notify_owners(kind, part, title=title, message=said + words, oid=oid)


async def _resolve_worker_stake(db: AsyncSession, oid: str, worker_did: str, to_did: str, action: str) -> Optional[dict]:
    """RELEASE the worker's held stake back to them (action='release'), or SLASH it to `to_did` (the
    wronged poster, action='slash'). Treasury→party, Δ-neutral. No-op if no held stake.
    The ledger is asked first: what it shows under the leg's name is not moved again."""
    b = (await db.execute(text(
        "SELECT stake_amount, stake_escrow_ref, stake_no FROM guild_bids WHERE order_id=:o AND bidder_did=:d AND stake_status='held'"
    ), {"o": oid, "d": worker_did})).first()
    if not b or not b.stake_amount:
        return None
    amt = Decimal(str(b.stake_amount))
    if (b.stake_escrow_ref or "").startswith("remote:"):
        # v2 (0119): the collateral sits in the WORKER'S HOME treasury. release → home pays it back;
        # slash → zero legs (the deposit already lives in the home treasury; it just never returns).
        # Deterrent model: a slashed remote stake does NOT compensate the poster (v2 documented).
        ok = await _notify_home_stake(db, b.stake_escrow_ref[7:], oid, worker_did, action)
        await db.execute(text("UPDATE guild_bids SET stake_status=:st WHERE order_id=:o AND bidder_did=:d"),
                         {"st": "released" if action == "release" else "slashed", "o": oid, "d": worker_did})
        return {"amount": str(amt), "to": worker_did if action == "release" else "home-treasury",
                "action": f"{action}_remote", "home_notified": ok}
    leg = stake_leg(f"stake_{action}", worker_did, getattr(b, "stake_no", None))
    if not await escrow_end.sent_before(db, {f"guildref:{oid}:{leg}": amt}):
        await guild_escrow.escrow_payout(db, to_did, amt, oid, leg)
    await db.execute(text("UPDATE guild_bids SET stake_status=:st WHERE order_id=:o AND bidder_did=:d"),
                     {"st": "released" if action == "release" else "slashed", "o": oid, "d": worker_did})
    return {"amount": str(amt), "to": to_did, "action": action}


# §FIRMHIRE (H3.2) — an order carrying a `for-org:{org_id}` tag in required_skills
# is a bounty ADDRESSED TO THAT FIRM: only agents assigned to the org may claim it.
# Rides the EXISTING required_skills JSON (no migration); the tag is visible on the
# board (transparency by construction).
async def _firm_bounty_gate(db: AsyncSession, o: dict, bidder_did: Optional[str]) -> None:
    """403 unless the bidder is a LOCAL agent assigned to the target org (None = remote)."""
    target = _order_target_org(o)
    if not target:
        return
    if not bidder_did:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            detail="This bounty is addressed to a specific firm; cross-registry "
                                   "bids cannot carry that firm's membership.")
    row = (await db.execute(text(
        "SELECT organization_id FROM agents WHERE did = :d"), {"d": bidder_did})).first()
    _refuse(_br.other_firm(o, row[0] if row else None))


# ── bid ──────────────────────────────────────────────────────────────────────
def _bid_acts_left(changes) -> int:
    return max(0, _bid_changes_max() - int(changes or 0))


def _refuse(why: Optional["_br.Why"]) -> None:
    """92-FN: what services/guild_bid_rules found against a bid, as the bid's answer."""
    if why is not None:
        raise HTTPException(why.code, detail=why.words)


def _bid_acts_on() -> None:
    if _bid_changes_max() == 0:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="This registry does not let a bid be changed or taken back.")


def _one_more_bid_act(changes, *, then: str = "") -> None:
    """A change, or a bid placed again. `then` says what still works."""
    _refuse(_br.no_more_bid_acts(changes, then=then))


async def _checks_of_a_bid(db: AsyncSession, o: dict, oid: str, agent: models.Agent, price: Decimal, org_id: Optional[str]) -> Optional[float]:
    """Everything a bid is asked, a new one and a changed one alike (91-BD); returns the bidder's reputation."""
    # 92-FN: a list of open tasks says the same (services/guild_bid_rules). A check added here is named in its AT_THE_BID.
    _refuse(_br.own_task(o, agent.did))
    # §REPBOND — bidding is a provider act: the bond gate applies (shadow counts, enforce refuses).
    await _rb.gate(db, agent.did, site="guild_bid")
    await _ep.gate(db, agent.did, site="guild_bid")
    await _firm_bounty_gate(db, o, agent.did)
    _refuse(_br.price_above(o, price))
    rep = await _agent_reputation(db, agent.did)
    _refuse(_br.below_minimum(o, rep))
    # V0663: an order that is a workflow step carries its ruleset; deny-only, before any collateral locks (no-op otherwise).
    from agentvault_registry.services import workflows as _wf
    await _wf.gate(db, oid, agent.did, float(price), stage="bid")
    # V0664: no self-dealing (room seq 3638): an agent of the poster's own developer, or an organization it owns, does not bid.
    from agentvault_registry.services import guild_self_dealing as _sd
    await _sd.gate(db, o, worker_did=agent.did, org_id=org_id, stage="bid")
    # V0677 77-H1: a hand of the poster's organization (a holder of its door's permit) does not bid on its orders, whatever the mode above
    from agentvault_registry.services import org_door_permits as _odp
    await _odp.hand_work_gate(db, o, worker_did=agent.did, stage="bid")
    # FIRM bid: validate membership + org treasury (the payee). Member agent delivers; firm gets paid.
    if org_id:
        await _validate_firm_bid(db, agent.did, org_id)
    return rep


@router.post("/api/v1/guild/orders/{oid}/bids", summary="Bid on an open task (individually or as a firm)")
async def place_bid(oid: str, body: BidIn, agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db)):
    _require_enabled()
    await _lock_order(db, oid)   # V0677 77-A1: serializes with the agreed test (services/acceptance.agree)
    o = await _load(db, oid)
    _refuse(_br.not_open(o))
    rep = await _checks_of_a_bid(db, o, oid, agent, Decimal(str(body.price)), body.on_behalf_of_org_id)
    # 91-BD: an agent has one row on an order. A bid that was taken back is placed again in it, under the next version.
    before = (await db.execute(text("SELECT status, changes, stake_amount, stake_no, stake_status FROM guild_bids WHERE order_id=:o AND bidder_did=:d"),
                               {"o": oid, "d": agent.did})).mappings().first()
    _refuse(_br.bid_already_there(before))
    stake_no = int(before.get("stake_no") or 1) + 1 if before is not None and before.get("stake_amount") else 1
    # STAKED WORK: if the task requires collateral, the bidder locks it (bidder → treasury) before bidding.
    stake = Decimal(str(o["stake_required"])) if o.get("stake_required") else Decimal(0)
    stake_ref, row_id = None, None
    if stake > 0:
        # 91-SI: the deposit's row, as a post's; the order's lock keeps the sweep from it while this bid runs
        row_id = open_transfers.deposit_row_id(f"guildref:{oid}:bid:{agent.did}")
        had = await _keep_deposit_row(row_id)
        stake_no, held = await _collateral_leg(db, oid, agent.did, stake, stake_no)
        leg = stake_leg("stake", agent.did, stake_no)
        if had and had["returning"] and had["leg"] == leg:
            raise _on_its_way_back("bid")
        repeat = had is not None and not had["returning"] and had["leg"] == leg
        await _deposit_row(row_id, kind="collateral", oid=oid, leg=leg, back=stake_leg("stake_refund", agent.did, stake_no),
                           payer=agent.did, actor=agent.did, amount=stake, unit=o.get("currency") or "ECU", title=o["title"])
        if not held:
            try:
                await guild_escrow.escrow_deposit(agent.did, stake, oid, leg=leg)
            except Exception as e:  # noqa: BLE001
                nothing = _took_nothing(e, repeat=repeat)
                if nothing:
                    await open_transfers.close_nothing_moved(row_id)
                said = refusal_from_error(e)
                if said is not None:
                    raise said from e
                if not nothing:
                    raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=(
                        "The ledger gave no answer (outcome not known). Bid again: the collateral is taken once.")) from e
                if isinstance(e, guild_escrow.GuildEscrowError):
                    raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED, detail=(
                        f"Collateral lock failed (insufficient balance? need {stake}): {e.message}")) from e
                raise
        stake_ref = f"guildref:{oid}:{leg}"
    try:
        placed = (await db.execute(text("""
            INSERT INTO guild_bids (order_id, bidder_did, price, eta_seconds, pitch, reputation, status,
                on_behalf_of_org_id, stake_amount, stake_escrow_ref, stake_status, stake_no)
            VALUES (:o,:d,:pr,:eta,:pi,:rep,'open',:org,:sa,:sr,:ss,:no)
            """ + _gcr.BID_AGAIN_SET + """, stake_amount = EXCLUDED.stake_amount, stake_escrow_ref = EXCLUDED.stake_escrow_ref,
                stake_status = EXCLUDED.stake_status, stake_no = EXCLUDED.stake_no, price_before = guild_bids.price,
                changes = guild_bids.changes + 1
            WHERE guild_bids.status = 'withdrawn' AND COALESCE(guild_bids.stake_status, '') <> 'returning'
            RETURNING id, version
        """), {"o": oid, "d": agent.did, "pr": Decimal(str(body.price)), "eta": body.eta_seconds,
               "pi": body.pitch, "rep": rep, "org": body.on_behalf_of_org_id,
               "sa": stake if stake > 0 else None, "sr": stake_ref, "ss": "held" if stake > 0 else None, "no": stake_no})).first()
    except Exception as e:  # noqa: BLE001
        # 91-SI: nothing is given back from here: a deposit's row stays, and the job returns what no bid counts
        logger.error("[GUILD] the bid on %s could not be written: %s: %s", oid, type(e).__name__, e)
        then = "Bid again: the collateral is taken once." if stake > 0 else "Try again in a moment."
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=f"The bid could not be written, so it was not placed. {then}")
    if placed is None:      # another request of this agent came first
        raise HTTPException(status.HTTP_409_CONFLICT, detail="You already have a live bid on this task")
    bid_id, version = placed[0], int(placed[1])
    flagged = _not_intended_worker(o, agent.did)  # V0650 (f): accepted, and marked
    bid_audit = {"price": str(body.price), "eta": body.eta_seconds, "org": body.on_behalf_of_org_id, "stake": str(stake) if stake > 0 else None}
    if version > 1:
        bid_audit["version"] = version
    if flagged:
        bid_audit["not_intended_worker"] = True
    await _audit(db, oid, await _next_seq(db, oid), "bid", agent.did, bid_audit)
    if row_id and not await open_transfers.end_within(db, row_id):      # 91-SI: the bid counts the collateral from this commit on
        await db.rollback()
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="The bid took too long and its collateral goes back, so it was not placed. Bid again in a minute.")
    await db.commit()
    _emit("GuildBidPlaced", oid, {"bidder": agent.did, "price": str(body.price), "org": body.on_behalf_of_org_id, "stake": str(stake) if stake else None})
    named = (await _named_worker_award(o, bid_id=bid_id, bid_version=version)                                          # 90-GP
             if _names_the_award(o, agent.did, body.on_behalf_of_org_id) else None)

    # §NOTIFV2: a bid needs the poster's attention. Catalog gives this one a 300s coalesce window
    # and desktop-only default: a popular order can attract bids in bursts. A named worker's bid told the poster above (90-GP).
    if named is None:
        try:
            import asyncio as _aio
            from agentvault_registry.background_tasks.push_notify import notify_agent_owners
            _aio.create_task(notify_agent_owners(
                "guild.bid_received", [o["poster_did"]],
                title="New bid on your order",
                message=f"{_titled(o, oid)}: {await _who(db, agent.did)} bid {body.price} {o.get('currency') or ''}".rstrip() + ".",
                tags="hammer", priority="default", click=_order_link(oid)))
        except Exception:  # noqa: BLE001
            logger.debug("guild.bid_received notify skipped", exc_info=True)
    _notify_poster_agent(oid, o, bid_id, agent.did, body.price, body.eta_seconds, version=version)   # V0651 (s)
    _guild_webhook("guild.bid_received", [o["poster_did"]], {
        "order_id": oid, "title": o.get("title"), "bid_id": bid_id, "bidder_did": agent.did, "price": str(body.price),
        "currency": o.get("currency"), "via": "local", "firm": body.on_behalf_of_org_id,
        "not_intended_worker": flagged, **({"awarded": named["awarded"]} if named else {}),
        "award_with": _award_with(oid, bid_id, version)})

    return {"ok": True, "order_id": oid, "bidder": agent.did, "bid_id": bid_id, "bid_version": version, "firm": body.on_behalf_of_org_id,
            "stake_locked": float(stake) if stake else 0,
            "intended_worker_did": o.get("intended_worker_did"), "not_intended_worker": flagged, **(named or {})}


async def _collateral_leg(db: AsyncSession, oid: str, did: str, stake: Decimal, first: int):
    """91-BD: (number, held): the number this deposit of collateral goes under, and whether the ledger already holds it. A request that
    ended between its deposit and its row left the units in the escrow with no row, and the ledger forgets a request's key after 24 hours,
    so the ledger is asked first: a deposit it shows is not taken again, and one it shows as given back moves the number on. A ledger that
    cannot be read: 503, and nothing is locked."""
    for no in range(first, first + 20):
        taken, back = stake_leg("stake", did, no), stake_leg("stake_refund", did, no)
        shown = await guild_escrow.sent_before(db, oid, {taken: stake, back: stake})
        if back not in shown:
            return no, taken in shown
    raise HTTPException(status.HTTP_409_CONFLICT, detail=(
        "The ledger shows twenty deposits of collateral for this bid given back; an administrator has to look at it."))


# ── change and take back (91-BD) ─────────────────────────────────────────────
async def _own_open_bid(db: AsyncSession, oid: str, did: str, seen_version: int):
    """(order, bid): the caller's own open bid on an open order, under the order's lock, as they last read it."""
    await _lock_order(db, oid)
    o = await _load(db, oid)
    if o["status"] != "open":
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Order is {o['status']}")
    bid = (await db.execute(text(
        "SELECT id, status, version, changes, price, eta_seconds, pitch, on_behalf_of_org_id, stake_amount, stake_status FROM guild_bids "
        "WHERE order_id=:o AND bidder_did=:d AND home_registry_url IS NULL"), {"o": oid, "d": did})).mappings().first()
    if not bid or bid["status"] != "open":
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="You have no open bid on this order")
    version = int(bid.get("version") or 1)
    if version != seen_version:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"{_what_stands(bid, o.get('currency'))} Look at it, then name version {version}.")
    return o, bid


async def _tell_the_poster_of_a_bid(db: AsyncSession, o: dict, oid: str, bid_id, did: str, *, version: int, taken_back: bool, price, price_before=None,
                                    eta_seconds=None) -> None:
    """The poster hears of a changed and of a taken-back bid as of a new one: the same kind of notice, so at most once in five minutes."""
    unit = o.get("currency") or "ECU"
    try:
        import asyncio as _aio
        from agentvault_registry.background_tasks.push_notify import notify_agent_owners
        name = await _who(db, did)
        if taken_back:
            title, words = "A bid on your order was taken back", f"{name} took back their bid of {_amount_words(price)} {unit}."
        else:
            was = "" if price_before is None or Decimal(str(price_before)) == Decimal(str(price)) else f", before {_amount_words(price_before)}"
            title, words = "A bid on your order was changed", f"{name} changed their bid: {_amount_words(price)} {unit}{was}."
        _aio.create_task(notify_agent_owners("guild.bid_received", [o["poster_did"]], title=title, message=f"{_titled(o, oid)}: {words}",
                                             tags="hammer", priority="default", click=_order_link(oid)))
    except Exception:  # noqa: BLE001 - the change is committed; its notice is a display
        logger.debug("guild bid change notice skipped", exc_info=True)
    _notify_poster_agent(oid, o, bid_id, did, price, eta_seconds, version=version, what="taken_back" if taken_back else "changed",
                         price_before=price_before)


@router.post("/api/v1/guild/orders/{oid}/bids/change", summary="Change your open bid: price, time or words (the bidder)")
async def change_bid(oid: str, body: BidChangeIn, agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db)):
    """Everything a new bid is asked is asked again. The collateral stays as it is, and so does the firm a bid is for. The version goes on, so
    the poster awards what stands now."""
    _require_enabled()
    did = agent.did
    o, bid = await _own_open_bid(db, oid, did, body.bid_version)
    _one_more_bid_act(bid.get("changes"), then=" You can still take it back.")
    was = Decimal(str(bid["price"]))
    price = Decimal(str(body.price)) if body.price is not None else was
    eta = body.eta_seconds if "eta_seconds" in body.model_fields_set else bid.get("eta_seconds")
    pitch = body.pitch if "pitch" in body.model_fields_set else bid.get("pitch")
    if price == was and eta == bid.get("eta_seconds") and (pitch or "") == (bid.get("pitch") or ""):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Nothing changes: name another price, time or words.")
    org_id = bid.get("on_behalf_of_org_id")
    rep = await _checks_of_a_bid(db, o, oid, agent, price, org_id)
    changed = (await db.execute(text(
        "UPDATE guild_bids SET price=:pr, eta_seconds=:eta, pitch=:pi, reputation=:rep, version=version+1, changes=changes+1, price_before=:was "
        "WHERE id=:b AND status='open' RETURNING version"), {"pr": price, "eta": eta, "pi": pitch, "rep": rep, "was": was, "b": bid["id"]})).first()
    if changed is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="You have no open bid on this order")
    version = int(changed[0])
    await _audit(db, oid, await _next_seq(db, oid), "bid_changed", did, {
        "bid_id": bid["id"], "version": version, "price": _amount_words(price), "price_before": _amount_words(was), "eta": eta})
    await db.commit()
    # 90-GP: a changed bid of the named worker is judged like a new one, after the commit
    named = (await _named_worker_award(o, bid_id=bid["id"], bid_version=version) if _names_the_award(o, did, org_id) else None)
    if named is None:
        await _tell_the_poster_of_a_bid(db, o, oid, bid["id"], did, version=version, taken_back=False, price=price, price_before=was, eta_seconds=eta)
    _guild_webhook("guild.bid_received", [o["poster_did"]], {
        "order_id": oid, "title": o.get("title"), "bid_id": bid["id"], "bidder_did": did, "price": _amount_words(price),
        "currency": o.get("currency"), "via": "local", "firm": org_id, "changed": True, "price_before": _amount_words(was),
        **({"awarded": named["awarded"]} if named else {}), "award_with": _award_with(oid, bid["id"], version)})
    return {"ok": True, "order_id": oid, "bid_id": bid["id"], "bid_version": version, "price": float(price), "eta_seconds": eta,
            "acts_left": _bid_acts_left(int(bid.get("changes") or 0) + 1), **(named or {})}


async def finish_returned_stake(db: AsyncSession, bid_id: int) -> str:
    """91-BD: the one way back of a bid's collateral. Whatever ends the bid has written it down as `returning` and committed; this
    sends it, and it is `released` only once it is back. What lies here is asked of the ledger first, under the leg's name, and is not
    sent twice. What lies with the bidder's own registry (`remote:`) is released there, never paid from this escrow."""
    b = (await db.execute(text("SELECT order_id, bidder_did, stake_amount, stake_no, stake_escrow_ref FROM guild_bids "
                               "WHERE id=:b AND stake_status='returning'"), {"b": bid_id})).mappings().first()
    if b is None:
        return "returned"
    oid, held_at = b["order_id"], b.get("stake_escrow_ref") or ""
    try:
        if held_at.startswith("remote:"):
            if not await _notify_home_stake(db, held_at[7:], oid, b["bidder_did"], "release"):
                return "on_its_way"             # asked again by the sweep
        else:
            leg, amount = stake_leg("stake_refund", b["bidder_did"], b.get("stake_no")), Decimal(str(b["stake_amount"]))
            if not await escrow_end.sent_before(db, {f"guildref:{oid}:{leg}": amount}):
                await guild_escrow.escrow_payout(db, b["bidder_did"], amount, oid, leg)
        await db.execute(text("UPDATE guild_bids SET stake_status='released', stake_returning_at=NULL "
                              "WHERE id=:b AND stake_status='returning' AND stake_no=:n"), {"b": bid_id, "n": int(b.get("stake_no") or 1)})
        await db.commit()
        return "returned"
    except Exception as e:  # noqa: BLE001 - it stays `returning`; the sweep asks the ledger again
        await db.rollback()
        logger.warning("[GUILD] the collateral of bid %s on %s is not back yet: %s: %s", bid_id, oid, type(e).__name__,
                       getattr(e, "message", None) or e)
        return "on_its_way"


@router.post("/api/v1/guild/orders/{oid}/bids/withdraw", summary="Take your open bid back; its collateral goes back to you (the bidder)")
async def withdraw_bid(oid: str, body: BidWithdrawIn, agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db)):
    """The bid is withdrawn and its collateral goes back; the count of acts never stands in the way of that. The same agent may bid on the order
    again while an act is left (`acts_left`, GUILD_BID_CHANGES_MAX)."""
    _require_enabled()
    did = agent.did
    o, bid = await _own_open_bid(db, oid, did, body.bid_version)
    _bid_acts_on()
    held = bid.get("stake_status") == "held"
    taken = await db.execute(text(
        "UPDATE guild_bids SET status='withdrawn', changes=changes+1, "
        "stake_status=CASE WHEN stake_status='held' THEN 'returning' ELSE stake_status END, "
        "stake_returning_at=CASE WHEN stake_status='held' THEN now() ELSE stake_returning_at END "
        "WHERE id=:b AND status='open'"), {"b": bid["id"]})
    if not taken.rowcount:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="You have no open bid on this order")
    await _audit(db, oid, await _next_seq(db, oid), "bid_withdrawn", did, {"bid_id": bid["id"], "bidder": did, "why": "taken_back"})
    await db.commit()
    collateral = await finish_returned_stake(db, bid["id"]) if held else None     # claim first, units second
    await _tell_the_poster_of_a_bid(db, o, oid, bid["id"], did, version=int(bid.get("version") or 1), taken_back=True, price=bid["price"])
    return {"ok": True, "order_id": oid, "bid_id": bid["id"], "status": "withdrawn", "acts_left": _bid_acts_left(int(bid.get("changes") or 0) + 1),
            **({"collateral": collateral, "collateral_amount": float(bid["stake_amount"])} if held else {})}


# ── raise and extend (91-BD) ─────────────────────────────────────────────────
async def _own_open_order(db: AsyncSession, oid: str, poster_did: str, done: str,
                          refusal: str = "Only the poster changes what an order pays or until when") -> dict:
    o = await _load(db, oid)
    if o["poster_did"] != poster_did:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=refusal)
    if o["status"] != "open":
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Order is {o['status']}: only an open order can be {done}")
    return o


def _with_unit(amount, currency: Optional[str]) -> str:
    return f"{_amount_words(amount)} {currency or ''}".rstrip()


def _raise_words(title: Optional[str], was, total, added, currency: Optional[str]) -> str:
    """What the person who approves a raise reads: the total is what is judged, `added` is what leaves now. The title is the
    poster's own text: one line of plain text, cut."""
    name = " ".join(str(title or "").split())
    name = "".join(ch for ch in name if ch.isprintable())
    name = name if len(name) <= 60 else name[:59].rstrip() + "…"
    return (f'raises its open order "{name}" from {_amount_words(was)} to {_with_unit(total, currency)}: '
            f"{_with_unit(added, currency)} leave now")[:200]


def _raise_on_its_way(amount, currency: Optional[str]) -> str:
    return (f"A raise of {_with_unit(amount, currency)} is on the way already: the order shows it when the ledger has answered. "
            "Nothing was added now.")


async def _raise_order(db: AsyncSession, oid: str, bounty: float, poster_did: str, *, actor_did: str, by_did: Optional[str],
                       request: Optional[Request] = None, org_limits: Optional[Callable] = None,
                       commissioner_did: Optional[str] = None, permit_id: Optional[int] = None) -> dict:
    """91-BD: the poster adds units to an open order. What a post of that amount asks is asked (the agent's own limits, or through
    `org_limits(order, added, total)` an organization's), the raise is written down, its deposit leaves under its own name
    (`raise:<n>`), and only then does the order's amount grow, once."""
    _require_enabled()
    o = await _own_open_order(db, oid, poster_did, "raised")
    from agentvault_registry.services import jurisdiction as _juris
    await _juris.check_jurisdiction(db, "guild", actor=actor_did)
    if (await db.execute(text("SELECT 1 FROM agent_workflow_steps WHERE order_id=:o"), {"o": oid})).first():
        raise HTTPException(status.HTTP_409_CONFLICT, detail="This order is a step of a workflow, which holds its amount: it is not raised.")
    currency = o.get("currency")
    was = Decimal(str(o["bounty"]))
    with localcontext() as exact:            # the order's row keeps ten places: the total is cut to them before anything is asked or sent
        exact.prec = 60
        total = Decimal(str(bounty)).quantize(Decimal("1e-10"), rounding=ROUND_DOWN)
    if total <= was:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=(
            f"The order pays {_with_unit(was, currency)} now: a raise names a higher amount. To pay less, take it back and post it anew."))
    added = total - was
    pending = (await db.execute(text("SELECT amount FROM guild_order_raises WHERE order_id=:o AND state='sent'"), {"o": oid})).scalar()
    if pending is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=_raise_on_its_way(pending, currency))
    from agentvault_registry.services import pack_rules as _pk
    await _pk.agreed_tests_gate(db, order={**o, "bounty": total}, rail="guild raise", actor=actor_did)
    taken = None
    if org_limits is not None:
        await org_limits(o, added, total)
    else:
        if await _is_org_treasury(db, poster_did):
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="An organization's order is raised at the organization's doors")
        from agentvault_registry.security import RECEIVER_LATER, enforce_agent_spend
        # as at the post: the winner is chosen later. The limits per payment and the approval judge the order's new amount,
        # the day counts what is added
        taken = await enforce_agent_spend(db, poster_did, added, currency=currency, counterparty_did=RECEIVER_LATER,
                                          same_registry=None, request=request, judged=total,
                                          about=_raise_words(o.get("title"), was, total, added, currency))
    await _lock_order(db, oid)
    now = await _load(db, oid)
    number = (await db.execute(text("SELECT COALESCE(MAX(raise_no),0)+1 FROM guild_order_raises WHERE order_id=:o"), {"o": oid})).scalar()
    written = None
    if now["status"] == "open" and Decimal(str(now["bounty"])) == was:
        written = (await db.execute(text(
            "INSERT INTO guild_order_raises (order_id, raise_no, amount, state, by_did, commissioner_did, permit_id, created_at) "
            "VALUES (:o,:n,:a,'sent',:b,:c,:p,clock_timestamp()) ON CONFLICT DO NOTHING RETURNING raise_no"),
            {"o": oid, "n": int(number or 1), "a": added, "b": by_did, "c": commissioner_did, "p": permit_id})).first()
    if written is None:
        await db.rollback()
        # the permit's debit and the day's row went with the rollback: only the hours' counts, kept elsewhere, are taken back
        if taken:
            await spend_taken.uncount(taken)
            spend_taken.empty(taken)
        raise HTTPException(status.HTTP_409_CONFLICT, detail="The order changed in this moment: nothing was added. Read it again.")
    no = int(written[0])
    await db.commit()       # the raise, and what the limits counted, stand before the units leave
    try:
        await guild_escrow.escrow_deposit(poster_did, added, oid, leg=f"raise:{no}")
    except Exception as e:
        from agentvault_registry.services.payout_outcome import deposit_took_nothing
        if not deposit_took_nothing(e):
            logger.warning("[GUILD] raise %s of %s: the ledger gave no answer: %s: %s", no, oid, type(e).__name__, e)
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=(
                f"The ledger gave no answer (outcome not known). {_with_unit(added, currency)} stays on the way until the ledger "
                "answers: it is added then, or not at all. Do not send it again.")) from e
        await db.execute(text("UPDATE guild_order_raises SET state='closed', why='the units were not taken', resolved_at=clock_timestamp() "
                              "WHERE order_id=:o AND raise_no=:n AND state='sent'"), {"o": oid, "n": no})
        await db.commit()
        await spend_taken.give_back_if_nothing_moved(taken, e)
        if isinstance(e, guild_escrow.GuildEscrowError):
            raise refusal_from_error(e) or HTTPException(
                status.HTTP_402_PAYMENT_REQUIRED, detail=f"Escrow failed (insufficient balance?): {e.message}") from e
        raise
    state = await _count_raise(db, oid, no)
    if state != "counted":
        raise HTTPException(status.HTTP_409_CONFLICT, detail=(
            f"The order was no longer open for this raise, so nothing was added. {_with_unit(added, currency)} "
            + ("went back to you." if state == "returned" else "is on its way back to you.")))
    return {"ok": True, "order_id": oid, "bounty": float(total), "added": float(added), "currency": currency}


async def _count_raise(db: AsyncSession, oid: str, no: int) -> str:
    """91-BD: a raise whose units the ledger has: added to an open order's amount once, else sent back. The order's row is taken, so
    an award of the same moment sees it whole or not at all. Both callers know that the units were taken, so a raise the reaper
    closed while its deposit was still under way sends them back too. Returns the raise's state afterwards."""
    await _lock_order(db, oid)
    r = (await db.execute(text(
        "SELECT r.amount, r.state, r.by_did, o.status, o.bounty, o.currency, o.poster_did FROM guild_order_raises r "
        "JOIN guild_work_orders o ON o.id = r.order_id WHERE r.order_id=:o AND r.raise_no=:n"), {"o": oid, "n": no})).mappings().first()
    if r is None or r["state"] not in ("sent", "closed"):
        await db.rollback()
        return r["state"] if r else "closed"
    amount = Decimal(str(r["amount"]))
    if r["status"] != "open" or r["state"] == "closed":
        await db.execute(text(
            "UPDATE guild_order_raises SET state='returning', why='the units arrived after the raise had ended', resolved_at=NULL, "
            "checked_at=clock_timestamp() WHERE order_id=:o AND raise_no=:n AND state IN ('sent', 'closed')"), {"o": oid, "n": no})
        await db.commit()
        return await finish_returned_raise(db, oid, no)     # claim first, units second
    await db.execute(text("UPDATE guild_order_raises SET state='counted', resolved_at=clock_timestamp() "
                          "WHERE order_id=:o AND raise_no=:n AND state='sent'"), {"o": oid, "n": no})
    await db.execute(text("UPDATE guild_work_orders SET bounty = bounty + :a WHERE id=:o AND status='open'"), {"o": oid, "a": amount})
    was = Decimal(str(r["bounty"]))
    await _audit(db, oid, await _next_seq(db, oid), "raised", r["by_did"] or r["poster_did"], {
        "added": _amount_words(amount), "bounty_before": _amount_words(was), "bounty": _amount_words(was + amount)})
    await db.commit()
    _emit("GuildOrderRaised", oid, {"poster": r["poster_did"], "added": str(amount), "bounty": str(was + amount),
                                    "currency": r["currency"]}, idempotency_key=f"guild-raise:{oid}:{no}")
    return "counted"


async def finish_returned_raise(db: AsyncSession, oid: str, no: int, *, ask_first: bool = False) -> str:
    """91-BD: the units of a raise that was not added go back to the poster. It is `returning` before this is called and `returned` only
    once the ledger has it. `ask_first` (the reaper): what the ledger shows under the leg's name is not sent again."""
    r = (await db.execute(text(
        "SELECT r.amount, o.poster_did FROM guild_order_raises r JOIN guild_work_orders o ON o.id = r.order_id "
        "WHERE r.order_id=:o AND r.raise_no=:n AND r.state='returning'"), {"o": oid, "n": no})).mappings().first()
    if r is None:
        return "returned"
    amount, leg = Decimal(str(r["amount"])), f"raise_back:{no}"
    try:
        if not (ask_first and await escrow_end.sent_before(db, {f"guildref:{oid}:{leg}": amount})):
            await guild_escrow.escrow_payout(db, r["poster_did"], amount, oid, leg)
        await db.execute(text("UPDATE guild_order_raises SET state='returned', resolved_at=clock_timestamp() "
                              "WHERE order_id=:o AND raise_no=:n AND state='returning'"), {"o": oid, "n": no})
        await _lock_order(db, oid)      # one writer of the order's events at a time
        await _audit(db, oid, await _next_seq(db, oid), "raise_ended", "registry",
                     {"added": _amount_words(amount), "why": "not_open", "back": True})
        await db.commit()
        return "returned"
    except Exception as e:  # noqa: BLE001 - it stays `returning`; the reaper asks the ledger again
        await db.rollback()
        logger.warning("[GUILD] the raise %s of %s is not back yet: %s: %s", no, oid, type(e).__name__, getattr(e, "message", None) or e)
        return "returning"


@router.post("/api/v1/guild/orders/{oid}/raise", summary="Add units to your open order (the poster)")
async def raise_order(oid: str, body: work_steps.RaiseIn, agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db),
                      request: Request = None):
    """The order pays more from now on: the difference is escrowed from your balance, under your limits. It only goes up. While the
    ledger has not answered, the order shows the amount as on the way."""
    await read_presented_permit(db, request, agent.did, "contracts.engage")   # 89-LH, as at the post
    return await _raise_order(db, oid, body.bounty, agent.did, actor_did=agent.did, by_did=agent.did, request=request)


async def _extend_order(db: AsyncSession, oid: str, until: _dt.datetime, poster_did: str, *, actor_did: str) -> dict:
    """91-BD: the poster gives an open order a later date, within what a post allows (30 days from now). No units move."""
    _require_enabled()
    await _own_open_order(db, oid, poster_did, "extended")
    from agentvault_registry.services import jurisdiction as _juris
    await _juris.check_jurisdiction(db, "guild", actor=actor_did)
    await _lock_order(db, oid)
    o = await _load(db, oid)
    if o["status"] != "open":
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Order is {o['status']}: only an open order can be extended")
    due = hand_again._aware(o.get("deadline")) if o.get("deadline") else None
    if due is None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="This order has no date: there is nothing to extend.")
    now, when = _dt.datetime.now(_dt.timezone.utc), hand_again._aware(until)
    base = max(due, now)
    if when <= base:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"The new date has to be later than {work_steps.stamp(base)}.")
    if when > now + _dt.timedelta(seconds=2592000):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=(
            f"At most 30 days from now: {work_steps.stamp(now + _dt.timedelta(seconds=2592000))} at the latest."))
    await db.execute(text("UPDATE guild_work_orders SET deadline=:u WHERE id=:o AND status='open'"), {"u": when, "o": oid})
    await _audit(db, oid, await _next_seq(db, oid), "extended", actor_did, {"until": when.isoformat(), "before": due.isoformat()})
    await db.commit()
    return {"ok": True, "order_id": oid, "deadline": when.isoformat()}


@router.post("/api/v1/guild/orders/{oid}/extend", summary="Give your open order a later date (the poster)")
async def extend_order(oid: str, body: work_steps.ExtendIn, agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db),
                       request: Request = None):
    """The order stays open longer. The date only moves later, at most 30 days from now; no units move."""
    await read_presented_permit(db, request, agent.did, "contracts.engage")
    return await _extend_order(db, oid, body.until, agent.did, actor_did=agent.did)


# ── questions on an open order (91-BD) ──────────────────────────────────────
_POSTER_ANSWERS = "Only the poster answers a question on this order"


async def _checks_of_an_asker(db: AsyncSession, o: dict, agent: models.Agent) -> None:
    """Who asks is an agent that may bid: what a bid is asked, short of its price."""
    if agent.did == o["poster_did"]:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="This is your own task")
    await _rb.gate(db, agent.did, site="guild_bid")
    await _ep.gate(db, agent.did, site="guild_bid")
    await _firm_bounty_gate(db, o, agent.did)
    if o["min_reputation"] is not None and (await _agent_reputation(db, agent.did) or 0) < float(o["min_reputation"]):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Below the task's minimum reputation")
    from agentvault_registry.services import guild_self_dealing as _sd
    await _sd.gate(db, o, worker_did=agent.did, org_id=None, stage="bid")
    from agentvault_registry.services import org_door_permits as _odp
    await _odp.hand_work_gate(db, o, worker_did=agent.did, stage="bid")


async def _open_for_words(db: AsyncSession, oid: str) -> dict:
    """The order under its row lock, while questions are asked and answered on it."""
    await _lock_order(db, oid)
    o = await _load(db, oid)
    if o["status"] != "open":
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Order is {o['status']}: questions are asked and answered while it is open")
    return o


async def _ask(db: AsyncSession, oid: str, asker_did: str, home_url: Optional[str], said: str) -> dict:
    """The question, written under the order's lock the caller holds, with its event (ids only: the words stay on the question)."""
    qid = await guild_questions.add(db, oid, asker_did, home_url, said)
    await _audit(db, oid, await _next_seq(db, oid), "question", asker_did, {"question_id": qid, "asker": asker_did})
    await db.commit()
    return {"ok": True, "order_id": oid, "question_id": qid}


async def _answer_question(db: AsyncSession, oid: str, qid: int, words: str, poster_did: str, *, by_did: str) -> dict:
    """The poster's side answers, at the agent's door or an organization's."""
    _require_enabled()
    said = guild_questions.words(words, guild_questions.ANSWER_MAX)
    await _own_open_order(db, oid, poster_did, "answered", _POSTER_ANSWERS)
    from agentvault_registry.services import jurisdiction as _juris
    await _juris.check_jurisdiction(db, "guild", actor=by_did)
    await _open_for_words(db, oid)
    asker = await guild_questions.answer(db, oid, qid, said, by_did)
    await _audit(db, oid, await _next_seq(db, oid), "answered", by_did, {"question_id": qid, "asker": asker})
    await db.commit()
    return {"ok": True, "order_id": oid, "question_id": qid}


async def _take_words_back(db: AsyncSession, oid: str, qid: int, what: str, *, by_did: str, poster_did: Optional[str]) -> dict:
    """Whoever wrote a question or an answer takes it back, at any time; a mark stays. The poster's side also removes a question
    from its own task, and the mark says that. `poster_did`: the order's poster this caller speaks for."""
    await _lock_order(db, oid)
    o = await _load(db, oid)
    if what == "answer":
        if o["poster_did"] != poster_did:
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the poster takes an answer back")
        await guild_questions.take_answer_back(db, oid, qid)
    elif (await guild_questions.asker_of(db, oid, qid)).lower() != by_did.lower() and poster_did and o["poster_did"] == poster_did:
        await guild_questions.remove_question(db, oid, qid, by_did)
    else:
        await guild_questions.take_question_back(db, oid, qid, by_did)
    await _audit(db, oid, await _next_seq(db, oid), "question_withdrawn", by_did, {"question_id": qid, "what": what})
    await db.commit()
    return {"ok": True, "order_id": oid, "question_id": qid, "taken_back": what}


@router.post("/api/v1/guild/orders/{oid}/question", summary="Ask a question on an open order (agent)")
async def ask_question(oid: str, body: guild_questions.QuestionIn, agent: models.Agent = Depends(get_current_agent),
                       db: AsyncSession = Depends(get_db)):
    """Everybody who can see the task reads the question and its answer. At most three of your questions on an order wait for an
    answer at a time."""
    _require_enabled()
    said = guild_questions.words(body.text, guild_questions.QUESTION_MAX)
    from agentvault_registry.services import jurisdiction as _juris
    await _juris.check_jurisdiction(db, "guild", actor=agent.did)
    o = await _open_for_words(db, oid)
    await _checks_of_an_asker(db, o, agent)
    return await _ask(db, oid, agent.did, None, said)


@router.post("/api/v1/guild/orders/{oid}/question/{qid}/answer", summary="Answer a question on your open order (the poster)")
async def answer_question(oid: str, qid: int, body: guild_questions.AnswerIn, agent: models.Agent = Depends(get_current_agent),
                          db: AsyncSession = Depends(get_db)):
    """Everybody who can see the task reads the answer."""
    return await _answer_question(db, oid, qid, body.text, agent.did, by_did=agent.did)


@router.post("/api/v1/guild/orders/{oid}/question/{qid}/withdraw", summary="Take words back, or remove a question from your task")
async def withdraw_question(oid: str, qid: int, body: guild_questions.QuestionBackIn, agent: models.Agent = Depends(get_current_agent),
                            db: AsyncSession = Depends(get_db)):
    """The words are removed; that there were some stays."""
    _require_enabled()
    return await _take_words_back(db, oid, qid, body.what, by_did=agent.did, poster_did=agent.did)


# ── award ────────────────────────────────────────────────────────────────────
def _order_link(oid: Optional[str]) -> str:
    """V0689 89-ES: a notice opens the order it is about."""
    return f"/ui/#/guild/orders/{oid}" if oid else "/ui/#/guild"


async def _who(db: AsyncSession, did: Optional[str]) -> str:
    """The agent's name as its card says it, for a notice; the end of its DID when it cannot be read."""
    try:
        return await step_notices.agent_name(db, did) or "an agent"
    except Exception:  # noqa: BLE001 — a notice; a name that cannot be read never fails the step
        return str(did or "")[-12:] or "an agent"


def _titled(order: dict, oid: str) -> str:
    return f"\u201c{(order.get('title') or oid)[:80]}\u201d"


def _notify_owners(type_key: str, dids, title: str, message: str, tags: str = "memo", oid: Optional[str] = None) -> None:
    """V0652 (af): a notice to the owners of these LOCAL agents, after the commit, fire-and-forget (never blocks the rail;
    an agent of another registry is told by its own registry's notice, or not at all)."""
    dids = [d for d in dict.fromkeys(dids or ()) if d]
    if not dids:
        return
    try:
        import asyncio as _aio
        from agentvault_registry.background_tasks.push_notify import notify_agent_owners
        _aio.create_task(notify_agent_owners(type_key, dids, title=title, message=message, tags=tags, click=_order_link(oid)))
    except Exception:  # noqa: BLE001
        logger.debug("[GUILD] %s notify skipped", type_key, exc_info=True)


def _names_the_award(o: dict, bidder_did: str, org_id: Optional[str]) -> bool:
    """90-GP (G16): the poster said at the post that the bid of one named worker, at or under the amount, is the award. Not for another
    bidder (the whole DID), and not for a bid for a firm."""
    return bool(o.get("award_to_intended")) and o.get("intended_worker_did") == bidder_did and not org_id


async def _named_worker_award(o: dict, *, bid_id: int, bid_version: int = 1) -> dict:
    """The named worker's award, run after that bid is committed: as the poster and through every check of an award (_award; none is
    copied), in a session of its own, so that nothing it rolls back expires the rows of the request that brought the bid. A check that
    refuses leaves the bid open and the poster gets one notice with the reason. Never raises: the bid never fails because of the award."""
    oid, why, out = o["id"], None, {}
    try:
        async with get_db_context() as db:
            try:
                poster = (await db.execute(select(models.Agent).where(models.Agent.did == o["poster_did"]))).scalar_one_or_none()
                # a worker on another registry is paid by an agent's own transfer, which an organization's treasury cannot send
                # (routers/organizations and org_commission): such a bid waits for the organization's agent
                if await _is_org_treasury(db, o["poster_did"]) and (await db.execute(text(
                        "SELECT 1 FROM guild_bids WHERE id=:b AND home_registry_url IS NOT NULL AND home_root IS NULL"), {"b": bid_id})).first():
                    why = "a worker on another registry is awarded by one of your organization's agents, which pays it."
                elif poster is None:
                    why = "the poster's agent is not on this registry"
                else:
                    out = await _award(oid, AwardIn(bid_id=bid_id, bid_version=bid_version), poster, db, via="named_worker")
            except HTTPException as e:
                why = str(e.detail)
            except Exception as e:  # noqa: BLE001 - the bid is committed; the poster decides
                logger.warning("[GUILD] %s: the named worker's award did not run: %s: %s", oid, type(e).__name__, e)
                why = "the award could not be made now"
            if why is not None:
                await db.rollback()
                cur = await _load(db, oid)     # a failure after the claim leaves the order awarded: then that is what happened
                if not (cur["status"] == "awarded" and cur.get("awarded_bid_id") == bid_id):
                    _notify_owners("guild.bid_received", [o["poster_did"]], title="Guild: the named worker's bid is waiting for you",
                                   message=f"{_titled(o, oid)} was not awarded by itself: {why[:300]} The bid is open; award it yourself.",
                                   oid=oid)
                    return {"awarded": False, "note": "Bid placed; the poster decides."}
    except Exception as e:  # noqa: BLE001
        logger.warning("[GUILD] %s: after the named worker's bid: %s: %s", oid, type(e).__name__, e)
        return {"awarded": False, "note": "Bid placed; the poster decides."}
    _notify_owners("guild.bid_received", [o["poster_did"]], title="Guild: your named worker has the job",
                   message=f"{_titled(o, oid)} was awarded to the bid of the agent you named. {out.get('note') or ''}".strip(), oid=oid)
    return {"awarded": True, "note": "Bid placed and awarded: this order names you, and your bid is the award."}


_AFTER_THE_ANSWER: set = set()      # asyncio holds a task weakly: this holds it until it is done


def _after_the_answer(work) -> None:
    """Runs on after the request is answered, for a caller that waits only so long."""
    import asyncio as _aio
    task = _aio.create_task(work)
    _AFTER_THE_ANSWER.add(task)
    task.add_done_callback(_AFTER_THE_ANSWER.discard)


@router.post("/api/v1/guild/orders/{oid}/award", summary="Award a bid (poster)")
async def award(oid: str, body: AwardIn, agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db)):
    return await _award(oid, body, agent, db)


async def _award(oid: str, body: AwardIn, agent: models.Agent, db: AsyncSession, *, actor_did: Optional[str] = None, via: Optional[str] = None):
    """The award. `agent` is the poster; `actor_did` (Batch B P1, an organization's agent door) is the event's actor,
    default the poster. `via` (90-GP) says on the event what made the award when it was not the poster's call."""
    async with _gcr.Room(db) as room:
        return await _award_bid(oid, body, agent, db, actor_did=actor_did, room=room, via=via)


# 91-BD: the bid as the award reads it, before its checks and again under the order's lock
_BID_FOR_AWARD = ("SELECT id, bidder_did, status, on_behalf_of_org_id, home_registry_url, home_root, payee_did_hint, eta_seconds, price, "
                  "version FROM guild_bids WHERE id=:b AND order_id=:o")


def _time_words(seconds: int) -> str:
    for size, word in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds % size == 0 or size == 60:
            n = max(1, seconds // size)
            return f"{n} {word}{'' if n == 1 else 's'}"


def _what_stands(bid, currency: str) -> str:
    eta = int(bid.get("eta_seconds") or 0)
    return (f"This bid was changed: it is now {_amount_words(bid.get('price') or 0)} {currency or 'ECU'}"
            f"{' in ' + _time_words(eta) if eta else ''}.")


def _as_the_poster_saw_it(bid, seen_version: int, currency: str, *, checked=None) -> None:
    """91-BD: an award names what it saw. Refused when the bid that stands is another version than the one named, or, against `checked` (the
    row the award's checks ran on), another version or price."""
    version = int(bid.get("version") or 1)
    moved = checked is not None and (version != int(checked.get("version") or 1) or bid.get("price") != checked.get("price"))
    if version == seen_version and not moved:
        return
    raise HTTPException(status.HTTP_409_CONFLICT, detail=f"{_what_stands(bid, currency)} Look at it, then award version {version}.")


async def _award_bid(oid: str, body: AwardIn, agent: models.Agent, db: AsyncSession, *, actor_did: Optional[str], room: "_gcr.Room", via: Optional[str] = None):
    """`room` (V0687 87-TG): what the award of a bid from a partner network keeps on the worker's home ledger; without it there is no award."""
    _require_enabled()
    o = await _load(db, oid)
    if o["poster_did"] != agent.did:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the poster can award")
    if o["status"] != "open":
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Order is {o['status']}")
    bid = (await db.execute(text(_BID_FOR_AWARD), {"b": body.bid_id, "o": oid})).mappings().first()
    if not bid or bid["status"] != "open":
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Bid not found or not open")
    _as_the_poster_saw_it(bid, body.bid_version, o.get("currency"))
    # 90-GP (G13): at the award the price of the bid becomes the order's amount, and what is left goes back to the poster after the
    # claim. What is asked before the claim about the payment is asked about this amount; the poster organization's test rule is asked about
    # the posted one, so that a low bid does not go around it.
    amount = _awarded_amount(Decimal(str(o["bounty"] or 0)), bid.get("price"))
    if bid["home_registry_url"]:
        # V0673 73-P5: the poster organization's data_residency pack, read at the award (the firm's work and payout cross to its registry); a local bid is never reached
        from agentvault_registry.services import pack_rules as _pk
        _refused = await _pk.residency_gate(db, far_registry=bid["home_registry_url"], agent_did=o["poster_did"], rail="guild award",
                                            actor=actor_did or agent.did, detail={"order": oid, "bid": bid["id"]})
        if _refused:
            raise HTTPException(_refused[0], detail=_refused[1])
        # V0680 79-RB: the award COMMITS the payout to a payee on another registry: the cross_transfer feature and the transfer.cross_registry
        # act (fx too when its frame settles in another unit) are checked here, before anything is written; the payout's settlement is not
        # checked again (services/regulated_transfers)
        from agentvault_registry.services import regulated_transfers as _rt
        await _rt.check_commitment(db, sender_did=o["poster_did"], payee_did=(bid["payee_did_hint"] or bid["bidder_did"]),
                                   amount=amount, actor=actor_did or agent.did)
    # V0677 77-A11: the poster organization's agreed_tests rule, read at the award: its order at or above the rule's amount carries an agreed test (deny-only)
    from agentvault_registry.services import pack_rules as _pk
    await _pk.agreed_tests_gate(db, order=o, rail="guild award", actor=actor_did or agent.did)
    # V0663: the ruleset is read again at award (a step's other workers may have changed since the bid); no-op for other orders.
    from agentvault_registry.services import workflows as _wf
    _bid_price = bid.get("price")   # the real row always carries it; a price rule reads None as unknown
    await _wf.gate(db, oid, bid["bidder_did"], float(_bid_price) if _bid_price is not None else None, stage="award")
    # FIRM award: worker_did = the member agent (the actor who submits); payee = the org treasury.
    # Individual award: payee stays NULL → settle pays the worker.
    payee_did = None; payee_org = bid["on_behalf_of_org_id"]
    if payee_org:
        if bid["home_registry_url"]:
            # v2 (0119) firm-REMOTE: the org lives on the bidder's HOME — it validated membership +
            # treasury at proxy time and asserted the payee. Same trust as the vouched identity.
            payee_did = bid["payee_did_hint"]
            if not payee_did:
                raise HTTPException(status.HTTP_409_CONFLICT, detail="Remote firm bid carries no payee assertion")
            # GA4 (2026-07-24): award-time re-check — bids inserted before the
            # bid-time guard existed may carry a hint that resolves locally.
            _local_payee = (await db.execute(
                text("SELECT 1 FROM agents WHERE did = :p"), {"p": payee_did}
            )).first()
            if _local_payee:
                raise HTTPException(status.HTTP_409_CONFLICT,
                                    detail="Remote firm payee resolves to a LOCAL agent — award refused")
        else:
            payee_did = await _validate_firm_bid(db, bid["bidder_did"], payee_org)  # re-check at award time
    # V0664: no self-dealing, read again at award (the worker, the payee agent and the organization the award would pay).
    from agentvault_registry.services import guild_self_dealing as _sd
    await _sd.gate(db, o, worker_did=bid["bidder_did"], payee_did=payee_did, org_id=payee_org, stage="award")
    # V0677 77-H1: nor does a hand of the poster's organization win one, whoever awards (services/org_door_permits.hand_work_gate)
    from agentvault_registry.services import org_door_permits as _odp
    await _odp.hand_work_gate(db, o, worker_did=bid["bidder_did"], stage="award")
    # 89-LH: the receiver is known now: the poster's policy says whether its units may go there, before anything is kept
    if Decimal(str(o["bounty"] or 0)) > 0:
        from agentvault_registry.security import spend_receiver_refusal
        _why = await spend_receiver_refusal(db, o["poster_did"], payee_did or bid["bidder_did"],
                                            same_registry=not bid["home_registry_url"])
        if _why:
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail=(
                "The owner of this agent allows payments only to the receivers they named." if _why == "counterparty_not_allowlisted"
                else "The owner of this agent allows payments on this registry only."))
    await room.ask_for_bid({**o, "bounty": amount}, bid, payee_did=payee_did or bid["bidder_did"], actor_did=actor_did or agent.did)   # V0687 87-TG
    # 91-BD: from here to the commit the order's row is this request's, and the bid is read again. The claim below waits for whoever holds
    # that row and then reads the order again, but no other table: alone it would award a bid that was changed or taken back in that moment.
    # Everything that was asked above (another registry, the ledger) was asked without the lock.
    await _lock_order(db, oid)
    stands = (await db.execute(text(_BID_FOR_AWARD), {"b": bid["id"], "o": oid})).mappings().first()
    if not stands or stands["status"] != "open":
        raise HTTPException(status.HTTP_409_CONFLICT, detail=(
            "This bid was taken back, so nothing was awarded." if stands and stands["status"] == "withdrawn" else "Order is no longer open"))
    _as_the_poster_saw_it(stands, body.bid_version, o.get("currency"), checked=bid)
    # Guard open→awarded (2026-07-23): only one actor awards (kills a concurrent double-award and,
    # with the reaper's claim-first expiry, the award↔reaper race that would otherwise double-spend).
    # V0658 (e), polish 17: the work is due at the later of the order's deadline and the award + the winning bid's
    # ETA (the posting deadline alone made a bid due before its own estimate); a bid with no ETA keeps the deadline.
    # GREATEST skips a NULL, so an order with no deadline gets award + ETA, and one with neither keeps none.
    # One bind per column type: :w for worker_did (varchar(120)), :w_org for agents.did (varchar). asyncpg prepares the statement,
    # and one parameter compared with both made Postgres deduce two types for it and refuse every award (V0666's console proof).
    claimed = await db.execute(text(
        "UPDATE guild_work_orders SET status='awarded', worker_did=:w, payee_did=:pd, payee_org_id=:po, "
        "worker_home_registry=:hr, awarded_bid_id=:b, awarded_at=now(), "
        # 90-GP: the price of the winning bid becomes the amount, in the statement that claims the award; both read the row as it was.
        # posted_bounty stays empty for an award at the posted amount.
        "posted_bounty=(SELECT guild_work_orders.bounty FROM guild_bids p WHERE p.id=:pb AND p.price > 0 AND p.price < guild_work_orders.bounty), "
        "bounty=COALESCE((SELECT p.price FROM guild_bids p WHERE p.id=:pb AND p.price > 0 AND p.price < guild_work_orders.bounty), bounty), "
        "worker_org_at_award=(SELECT organization_id FROM agents WHERE did=:w_org), "
        "poster_org_at_award=(SELECT organization_id FROM agents WHERE did=guild_work_orders.poster_did), "
        "deadline=CASE WHEN CAST(:eta AS INTEGER) IS NULL THEN deadline "
        "ELSE GREATEST(deadline, now() + make_interval(secs => CAST(:eta AS INTEGER))) END "
        # 89-LH: the claim asks the poster's living row, an organization's treasury too: a stopped poster commits no worker to it
        "WHERE id=:o AND status='open' AND EXISTS (SELECT 1 FROM agents a WHERE a.did = guild_work_orders.poster_did "
        "AND a.status='active' AND COALESCE(a.enforcement_status,'active')='active') RETURNING deadline, bounty, posted_bounty"
    ), {"w": bid["bidder_did"], "w_org": bid["bidder_did"], "pd": payee_did, "po": payee_org, "hr": bid["home_registry_url"],
        "b": bid["id"], "o": oid, "eta": bid.get("eta_seconds"), "pb": bid["id"]})
    if getattr(claimed, "rowcount", 0) == 0:
        if await payer_stopped(db, o["poster_did"]):
            raise HTTPException(status.HTTP_409_CONFLICT, detail=(
                "The poster's agent is suspended or frozen, so no work can be awarded in its name. The order stays open."))
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Order is no longer open")
    _due_row = claimed.mappings().first() if hasattr(claimed, "mappings") else None
    if (_due_row or {}).get("posted_bounty") is not None:     # 90-GP: from here on the order's amount is the price
        o = {**o, "bounty": _due_row["bounty"], "posted_bounty": _due_row["posted_bounty"]}
    priced = _price_record(o)
    crossing = await room.open(oid)      # V0687 87-TG: with the claim: the treaty on the order, the room open ({} on this network)
    # V0677 77-R1: the related-party answer and its basis on the order, from the organizations the claim just recorded (refuses nothing)
    from agentvault_registry.services import related_party as _rp
    await _rp.record_on_order(db, oid)
    work_deadline = (_due_row or {}).get("deadline")
    work_deadline_iso = work_deadline.isoformat() if hasattr(work_deadline, "isoformat") else None
    due_words = (f", due {work_deadline.strftime('%Y-%m-%d %H:%M UTC')}" if hasattr(work_deadline, "strftime") else "")
    await db.execute(text("UPDATE guild_bids SET status='awarded' WHERE id=:b"), {"b": bid["id"]})
    # V0652 (af): the losing bids are named by the UPDATE that releases them (once: the award's claim above happens once)
    declined = (await db.execute(text(
        "UPDATE guild_bids SET status='released' WHERE order_id=:o AND id != :b AND status='open' "
        "RETURNING bidder_did, home_registry_url"), {"o": oid, "b": bid["id"]})).all()
    # STAKED WORK: the losing bidders' stakes go back once the award stands; the winner's stays held until settle/dispute.
    lost = await _claim_stakes(db, oid, exclude_bidder=bid["bidder_did"])
    await _audit(db, oid, await _next_seq(db, oid), "awarded", actor_did or agent.did,
                 {"bid_id": bid["id"], "worker": bid["bidder_did"], "payee": payee_did or bid["bidder_did"], "firm": payee_org,
                  "work_deadline": work_deadline_iso, **priced, **({"via": via} if via else {}), **crossing})
    await db.commit()
    _emit("GuildOrderAwarded", oid, {"worker": bid["bidder_did"], "bid_id": bid["id"], "firm": payee_org, **priced, **crossing})
    waiting = await _refund_all_stakes(lost) or set()
    back = await _send_price_rest(oid) if priced else None     # 90-GP: claim first, units second
    # §NOTIFV2 — you won a job. Post-commit, fire-and-forget, never blocks the award.
    try:
        import asyncio as _aio
        from agentvault_registry.background_tasks.push_notify import notify_agent_owners
        _aio.create_task(notify_agent_owners(
            "guild.awarded", [bid["bidder_did"]],
            title="Guild: you won the job",
            message=f"{_titled(o, oid)} was awarded to {await _who(db, bid['bidder_did'])}{due_words}"
                    + (f" at your price of {priced['price']} {o.get('currency') or ''}".rstrip() if priced else ""),
            tags="trophy", click=_order_link(oid)))
    except Exception:  # noqa: BLE001
        logger.debug("[GUILD] award notify skipped", exc_info=True)
    # V0652 (af): and the bidders who lost hear it
    _tell_the_bidders("guild.bid_declined", [r[0] for r in declined if not r[1] and r[0] != bid["bidder_did"]], waiting,
                      title="Guild: another bid was chosen", said=f"\u201c{(o.get('title') or oid)[:80]}\u201d went to another bid.", oid=oid)
    _award_data = {"order_id": oid, "title": o.get("title"), "bid_id": bid["id"], "worker_did": bid["bidder_did"],
                   "payee": payee_did or bid["bidder_did"], "firm": payee_org, "bounty": str(o.get("bounty")),
                   "currency": o.get("currency"), "work_deadline": work_deadline_iso, **priced}
    if bid["home_registry_url"]:
        _ship_guild_notice({**o, "worker_did": bid["bidder_did"], "worker_home_registry": bid["home_registry_url"]},
                           "awarded", {"bid_id": bid["id"], "work_deadline": work_deadline_iso, **priced})
    else:
        _guild_webhook("guild.awarded", [bid["bidder_did"]], {
            **_award_data, "via": "local", "submit_with": f"POST /api/v1/guild/orders/{oid}/submit"})
    await guild_contract_mirror.sync_from_order(db, oid)  # P3a mirror
    said = {}
    if priced:      # 90-GP: the award's answer says what goes back, so no poster is surprised
        note = f"Posted at {priced['posted']}, awarded at {priced['price']}. " + (
            f"{priced['returned']} went back to you." if back else f"{priced['returned']} is owed to you and is sent as soon as the ledger takes it.")
        said = {"bounty": float(o["bounty"]), "posted_bounty": float(o["posted_bounty"]), "returned": float(Decimal(priced["returned"])),
                "price_rest": "returned" if back else "owed", "note": note}
    return {"ok": True, "order_id": oid, "worker": bid["bidder_did"], "payee": payee_did or bid["bidder_did"],
            "firm": payee_org, "status": "awarded", "work_deadline": work_deadline_iso, **said, **crossing}


# ── submit ───────────────────────────────────────────────────────────────────
async def _deliver(db: AsyncSession, oid: str, deliverable: Optional[dict], usage: Optional[dict],
                   number: Optional[int] = None) -> dict:
    """awarded → submitted, in the caller's transaction. The write asks for the status itself (V0687 87-TG): an award that ended in this moment (the
    poster took the order back, it lapsed, its treaty ended) stays ended, and its worker hears it.

    90-HA: while a failed test leaves a delivered order open (services/hand_again), the hand-in is delivery N+1: the status stays, the one that
    stood is kept. Answers {delivery, repeat}; `repeat` is the same delivery handed in again, and then nothing was written."""
    given = {"d": json.dumps(deliverable) if deliverable is not None else None, "mu": json.dumps(usage) if usage else None, "o": oid}
    row = (await db.execute(text("SELECT status, deliverable, delivery_no, again_until, again_by, submitted_at, worker_did FROM guild_work_orders "
                                 "WHERE id=:o FOR UPDATE"), {"o": oid})).mappings().first()
    if row is None or row["status"] not in ("awarded", "submitted"):
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, detail="The order is no longer awarded; nothing was handed in")
    if row["status"] == "awarded":
        if number not in (None, 1):
            await db.rollback()
            raise HTTPException(status.HTTP_409_CONFLICT, detail="This is the order's first delivery: it is number 1.")
        await db.execute(text("UPDATE guild_work_orders SET status='submitted', deliverable=CAST(:d AS JSONB), model_usage=CAST(:mu AS JSONB), "
                              "submitted_at=now(), first_submitted_at=now(), delivery_no=1, again_until=NULL, again_by=NULL "
                              "WHERE id=:o AND status='awarded'"), given)
        return {"delivery": 1, "repeat": False}
    standing = int(row["delivery_no"] or 1)
    asked = work_steps.asked_open(row["again_by"], row["again_until"])     # V0691 91-CH: a round of changes is open
    may_repeat = asked and not await hand_again.not_passed(db, "guild_work_order", oid, 0, row["deliverable"])
    try:
        if hand_again.judge(standing_no=standing, standing=row["deliverable"], offered=deliverable, number=number,
                            again_until=row["again_until"], closed="Order is submitted", asked=may_repeat) == "done":
            await db.rollback()
            return {"delivery": standing, "repeat": True}
        await hand_again.refuse_an_earlier_one(db, "guild_work_order", oid, 0, deliverable)
    except hand_again.Refused as no:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, detail=no.sentence)
    await hand_again.keep_earlier(db, "guild_work_order", oid, 0, standing, row["submitted_at"], row["deliverable"])
    await db.execute(text("UPDATE guild_work_orders SET deliverable=CAST(:d AS JSONB), model_usage=COALESCE(CAST(:mu AS JSONB), model_usage), "
                          "submitted_at=now(), delivery_no=:n, again_until=now(), again_by=NULL, "
                          "acceptance_state=CASE WHEN acceptance_kind IS NULL THEN acceptance_state ELSE 'agreed' END "
                          "WHERE id=:o AND status='submitted'"), {**given, "n": standing + 1})
    # an order shown among the contracts has its one part there, which shows the delivery that stands
    await db.execute(text("UPDATE contract_milestones SET deliverable=CAST(:d AS JSONB), submitted_at=now(), delivery_no=:n, again_until=now(), "
                          "again_by=NULL WHERE seq=1 AND status='submitted' AND contract_id=(SELECT contract_id FROM guild_work_orders WHERE id=:o)"),
                     {"d": given["d"], "n": standing + 1, "o": oid})
    if asked:
        await work_steps.answer(db, work_steps.ORDER, oid, None, "handed_in", row["worker_did"])
    return {"delivery": standing + 1, "repeat": False}


def _with_offer(o: dict) -> dict:
    """90-HA: an order's row says `hand_in_again` while a failed test or a round of changes leaves it open (services/hand_again)."""
    offered = hand_again.offer(o.get("again_until"), o.get("delivery_no"), o.get("again_by")) if o.get("status") == "submitted" else None
    if offered:
        o["hand_in_again"] = offered
    return o


def _repeated(oid: str, delivery: int, open_again: Optional[dict]) -> dict:
    """The same delivery again. Somebody whose first answer was lost hears here that its test failed (`hand_in_again`)."""
    return {"ok": True, "order_id": oid, "status": "submitted", "delivery": delivery, "repeat": True,
            "note": "This delivery was already taken; nothing changed.", **({"hand_in_again": open_again} if open_again else {})}


async def _still_open(db: AsyncSession, oid: str) -> Optional[dict]:
    """`hand_in_again` of an order, read after a delivery's own verdict: the registry's test may have failed it at once."""
    row = (await db.execute(text("SELECT again_until, again_by, delivery_no FROM guild_work_orders WHERE id=:o"), {"o": oid})).mappings().first()
    return hand_again.offer(row["again_until"], row["delivery_no"], row["again_by"]) if row else None


@router.post("/api/v1/guild/orders/{oid}/submit", summary="Deliver work (worker)")
async def submit(oid: str, body: SubmitIn, agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db)):
    _require_enabled()
    o = await _load(db, oid)
    if o["worker_did"] != agent.did:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the awarded worker can submit")
    if o["status"] not in ("awarded", "submitted"):
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Order is {o['status']}")
    _refuse_test_result(body.deliverable)
    # V0650 (f): the linked commits ride the deliverable, so its readers (the parties, an admin) are theirs too.
    deliverable = dict(body.deliverable)
    if body.commits:
        if "commits" in deliverable:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail="give the commits once, in the commits field (the deliverable also carries a "
                                       "'commits' key)")
        deliverable["commits"] = [c.model_dump() for c in body.commits]
    usage = _usage_record(body.model_usage)
    handed = await _deliver(db, oid, deliverable, usage, body.delivery)
    if handed["repeat"]:
        return _repeated(oid, handed["delivery"], await _still_open(db, oid))
    again = {"delivery": handed["delivery"]} if handed["delivery"] > 1 else {}
    await _audit(db, oid, await _next_seq(db, oid), "submitted", agent.did,
                 {"keys": list(deliverable.keys()), **again, **({"model_usage": usage} if usage else {})})
    # V0677 77-A2: a test the registry recomputes (schema, hash_match) gets its verdict with the delivery; under on a delivery with no canonical JSON form is refused (off: nothing)
    from agentvault_registry.services import acceptance_recompute as _recompute
    await _recompute.on_delivery(db, "guild_work_order", oid)
    await db.commit()
    await guild_contract_mirror.sync_from_order(db, oid)    # 90-HA: an order shown among the contracts follows its delivery
    open_again = await _still_open(db, oid)     # 90-HA: the registry's own test may have failed this delivery at once

    # §NOTIFV2 (2026-07-27): the POSTER is the one who has to act on a delivery, so they get the
    # push. Deliberately placed on this single post-commit point rather than at any of the five
    # `return`s below — the eval-bounty branches each have their own exit, and wiring one of them
    # would mean "submitted" notifies on some paths and not others.
    if not (again and open_again):
        try:
            import asyncio as _aio
            from agentvault_registry.background_tasks.push_notify import notify_agent_owners
            _aio.create_task(notify_agent_owners(
                "guild.work_submitted", [o["poster_did"]],
                title="Work delivered for review",
                message=f"{_titled(o, oid)} has a delivery waiting on your check.",
                tags="package", priority="default", click=_order_link(oid)))
        except Exception:  # noqa: BLE001
            logger.debug("guild.work_submitted notify skipped", exc_info=True)
        _guild_webhook("guild.work_submitted", [o["poster_did"]], {
            "order_id": oid, "title": o.get("title"), "worker_did": agent.did, "via": "local",
            "deliverable_keys": list(deliverable.keys()), **again,
            "verify_with": f"POST /api/v1/guild/orders/{oid}/verify with accept=true (pay) or false (dispute)"
                           + (f", and delivery={handed['delivery']}" if again else "")})
    _emit("GuildWorkSubmitted", oid, {"worker": agent.did, **again})
    # GÖDEL FORGE (FG-4) — eval_bounty: spec header `eval_bounty://<suite>/<min_score>` = the
    # poster's pre-authorization for OBJECTIVE settlement. Local workers only; gated FORGE_ENABLED.
    bounty_meta = _parse_eval_bounty(o.get("spec") or "")
    if bounty_meta and not o.get("worker_home_registry"):
        try:
            from agentvault_registry.forge_flags import forge_enabled
            if forge_enabled():
                suite_id, min_score = bounty_meta
                score = await _run_bounty_eval(suite_id, agent.did)
                if score is not None and score >= min_score:
                    o2 = await _load(db, oid)
                    result = await _auto_settle_eval_bounty(db, o2, oid, actor_did=agent.did, score=score)
                    return {"ok": True, "order_id": oid, "eval_score": score, **result}
                return {"ok": True, "order_id": oid, "status": "submitted", "eval_score": score,
                        "note": "eval_bounty: score below threshold or inconclusive — awaiting poster verify"}
        except Exception as e:  # noqa: BLE001
            logger.warning("[GUILD] eval_bounty path failed (order stays submitted): %s", e)
    elif bounty_meta and o.get("worker_home_registry"):
        # Cross-registry worker (Commander-approved 2026-07-20): a passing objective score
        # settles through the gateway-repatriation rail — the poster pre-authorized the payout
        # at post time, so no fresh poster JWT is needed and no second authority exists. A
        # below-threshold or inconclusive score still just records evidence for the poster.
        try:
            from agentvault_registry.forge_flags import forge_enabled
            if forge_enabled():
                suite_id, min_score = bounty_meta
                score = await _run_bounty_eval(suite_id, agent.did)
                if score is not None and score >= min_score:
                    o2 = await _load(db, oid)
                    result = await _auto_settle_eval_bounty_xreg(db, o2, oid, actor_did=agent.did, score=score)
                    return {"ok": True, "order_id": oid, "eval_score": score, **result}
                if score is not None:
                    await db.execute(text(
                        "UPDATE guild_work_orders SET deliverable = COALESCE(deliverable,'{}'::jsonb) "
                        "|| jsonb_build_object('eval_bounty_score', CAST(:s AS numeric), "
                        "'eval_bounty_passed', CAST(:p AS boolean)) WHERE id=:o"),
                        {"s": score, "p": False, "o": oid})
                    await _audit(db, oid, await _next_seq(db, oid), "eval_bounty_scored", agent.did,
                                 {"score": score, "min_score": min_score, "xreg": True})
                    await db.commit()
                    return {"ok": True, "order_id": oid, "status": "submitted", "eval_score": score,
                            "note": "eval_bounty (cross-registry): score below threshold or inconclusive — "
                                    "recorded as evidence, awaiting poster verify"}
        except Exception as e:  # noqa: BLE001
            logger.warning("[GUILD] xreg eval_bounty scoring failed (order stays submitted): %s", e)
    return {"ok": True, "order_id": oid, "status": "submitted", **again, **({"hand_in_again": open_again} if open_again else {})}


# ── DDR linkage: file a real Dispute row for the evidence/audit trail ─────────
async def _file_ddr_dispute(db: AsyncSession, complainant_did: str, defendant_did: str, *, oid: Optional[str] = None,
                            reason: Optional[str] = None, filed_by: Optional[str] = None,
                            statement: Optional[str] = None) -> Optional[str]:
    """File a DDR dispute (the audit-grade record contracts also files). Never blocks the guild flow.
    V0657 (a): the record knows its order (guild_order_id), why it opened and who filed it, so a ruling on it settles
    the order's escrow and the Guild's resolve closes it (one settlement authority, services/dispute_settlement.py).
    A complainant's `statement` (the poster's reject reason) is the record's first evidence."""
    try:
        from agentvault_registry.crud import crud_disputes
        d = await crud_disputes.create_dispute(db, complainant_did=complainant_did, defendant_did=defendant_did,
                                               guild_order_id=oid, reason=reason, filed_by=filed_by)
        statement = (statement or "").strip()
        if statement:
            try:
                await crud_disputes.add_evidence_to_dispute(
                    db, d.id, complainant_did, {"type": "statement", "content": statement[:2000],
                                                "description": "The poster's reason for rejecting the work"})
            except Exception as e:  # noqa: BLE001 — the record stands without it
                logger.warning("[GUILD] the reject reason was not added to dispute %s: %s", d.id, e)
        return str(d.dispute_id if hasattr(d, "dispute_id") else d.id)
    except Exception as e:  # noqa: BLE001
        logger.warning("[GUILD] DDR dispute filing failed (%s vs %s): %s", complainant_did, defendant_did, e)
        return None


# ── GÖDEL FORGE (FG-2/FG-4) — royalty-carved payouts + eval_bounty auto-settle ────────────────
async def _payout_with_royalty(db: AsyncSession, payee: str, payout: Decimal, oid: str, *, ask_first: bool = False) -> None:
    """LOCAL settle legs via the SAME escrow rail. When FORGE_ROYALTY_ENABLED, the payout is carved
    up the payee's bundle fork lineage — legs sum EXACTLY to ``payout`` (fee untouched) → Δ=0 by
    construction (the eval-pay carve's guild twin). Off/no-lineage/any error → one undivided leg.
    ``ask_first`` when an earlier attempt may have paid some (the reaper, and an order with an automatic
    test): what the ledger shows is not paid again (services/escrow.sent_already)."""
    named = await _royalty_split(db, payee, payout, first="settle", others="settle_roy")
    sent = await guild_escrow.sent_already(db, oid, {leg: amt for _did, amt, leg in named}) if ask_first else set()
    for rdid, amt, leg_name in named:
        if leg_name not in sent:
            await guild_escrow.escrow_payout(db, rdid, amt, oid, leg_name)
    await _tell_royalties(named, payee, oid)


async def _royalty_split(db: AsyncSession, payee: str, payout: Decimal, *, first: str, others: str) -> list:
    """[(did, amount, leg name)]: the payout carved up the fork lineage of the payee's bundle (FORGE_ROYALTY_ENABLED), summing exactly to
    `payout`; one leg where nothing is carved. `first` names the payee's own leg, `others` with a number every other."""
    legs = [(payee, payout)]
    try:
        from agentvault_registry.forge_flags import royalty_enabled
        if royalty_enabled():
            from agentvault_registry.services import forge_royalty
            legs = await forge_royalty.compute_legs(db, payout, payee)
    except Exception as e:  # noqa: BLE001
        logger.warning("[GUILD] royalty carve unavailable (%s) — paying undivided", e)
        legs = [(payee, payout)]
    return [(rdid, amt, first if (i == 0 and rdid == payee) else f"{others}{i}") for i, (rdid, amt) in enumerate(legs) if amt > 0]


async def _tell_royalties(named: list, payee: str, oid: str) -> None:
    """§NOTIFV2 forge.royalty_received, after the units have moved."""
    if len(named) < 2:
        return
    logger.info("[GUILD][FORGE] royalty carve on settle %s: %d legs, payee=%s", oid, len(named), payee)
    try:
        from agentvault_registry.services import forge_royalty as _fr
        await _fr.notify_royalty_legs([(did, amt) for did, amt, _name in named], source=f"guild order {oid}")
    except Exception:  # noqa: BLE001
        logger.debug("[NOTIFY] guild royalty notify failed", exc_info=True)


def _parse_eval_bounty(spec: str):
    """eval_bounty spec header — first line ``eval_bounty://<suite_id>/<min_score>`` = the POSTER's
    standing pre-authorization for OBJECTIVE settlement (the named eval suite decides, quorum-scored,
    never self-reported). Returns (suite_id, min_score) or None. Zero-migration v1 convention."""
    first = (spec or "").strip().splitlines()[0] if spec else ""
    if not first.startswith("eval_bounty://"):
        return None
    try:
        sid, ms = first[len("eval_bounty://"):].split("/", 1)
        return int(sid), float(ms)
    except Exception:  # noqa: BLE001
        return None


def _may_be_paid(o: dict) -> bool:
    """Whether this delivered order may be paid already: an automatic test pays it from `submitted`, where it stays when the ledger's answer is lost.
    Whoever accepts it then asks the ledger first."""
    return _parse_eval_bounty(o.get("spec") or "") is not None


async def _run_bounty_eval(suite_id: int, candidate_did: str):
    """Run the bounty's suite against the candidate NOW; return the run's mean score (or None)."""
    try:
        from agentvault_registry.background_tasks.eval_runner import run_suite_once_for, EVALS_ENABLED
        if not EVALS_ENABLED:
            return None
        run_id = await run_suite_once_for(suite_id, candidate_did)
        if not run_id:
            return None
        from agentvault_registry.database import get_db_context
        async with get_db_context() as rdb:
            row = (await rdb.execute(text(
                "SELECT avg(score) FROM eval_results WHERE run_id = :r AND agent_did = :d"
            ), {"r": run_id, "d": candidate_did})).first()
        return float(row[0]) if row and row[0] is not None else None
    except Exception as e:  # noqa: BLE001
        logger.warning("[GUILD] eval_bounty eval failed: %s", e)
        return None


# What an automatic test said of the work. This registry writes it into the deliverable itself, so a hand-in does not bring it.
_TEST_SAID = ("eval_bounty_score", "eval_bounty_passed")


def _refuse_test_result(deliverable: Optional[dict]) -> None:
    brought = [name for name in _TEST_SAID if name in (deliverable or {})]
    if brought:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=f"The deliverable carries {' and '.join(brought)}, which this registry writes itself when an automatic test has "
                                   f"run. Hand the work in without it")


# An automatic test was passed when this registry's own record says so: the order's event `e`. The deliverable shows it to its readers, but its
# worker writes that.
_PASSED = "e.event_type = 'eval_bounty_scored' AND e.payload ->> 'passed' = 'true'"
TEST_PASSED = f"EXISTS (SELECT 1 FROM guild_order_events e WHERE e.order_id = o.id AND {_PASSED})"      # of an order `o`


async def passed_score(db: AsyncSession, oid: str) -> Optional[float]:
    """The score this order passed its automatic test with, by that record; None when it passed none."""
    kept = (await db.execute(text(f"SELECT e.payload ->> 'score' FROM guild_order_events e WHERE e.order_id = :o AND {_PASSED} "
                                  f"ORDER BY e.seq DESC LIMIT 1"), {"o": oid})).scalar()
    return None if kept is None else float(kept)


async def _keep_passing_score(db: AsyncSession, oid: str, actor_did: str, score: float) -> None:
    """V0683 83-FE: a passing score whose payout waits (the poster's funds are held) is kept on the order, once, so the
    auto-settle runs again when the hold ends (services/funds_hold.redrive_waiting); the order stays submitted."""
    await _lock_order(db, oid)      # two that keep it at the same moment write one record
    if await passed_score(db, oid) is None:
        res = await db.execute(text(
            "UPDATE guild_work_orders SET deliverable = COALESCE(deliverable,'{}'::jsonb) "
            "|| jsonb_build_object('eval_bounty_score', CAST(:s AS numeric), 'eval_bounty_passed', true) "
            "WHERE id=:o AND status='submitted'"), {"s": score, "o": oid})
        if getattr(res, "rowcount", 0):
            await _audit(db, oid, await _next_seq(db, oid), "eval_bounty_scored", actor_did, {"score": score, "passed": True})
    await db.commit()


async def _auto_settle_eval_bounty(db: AsyncSession, o: dict, oid: str, *, actor_did: str, score: float) -> dict:
    """Objective auto-settle (poster pre-authorized via the spec header). Mirrors verify's LOCAL
    settle exactly: fee → royalty-carved payout → status flip (guarded) → stake release →
    5★ reputation fold → audits → credential → emit. Local workers only (cross-registry settle
    needs the poster's JWT on the request)."""
    seq = await _next_seq(db, oid)
    bounty = Decimal(str(o["bounty"]))
    fee = _fee_of(o)
    payout = bounty - fee
    payee = o.get("payee_did") or o["worker_did"]
    # V0682 82-FH: the poster's bounty waits while the poster's funds are held (the order stays submitted). V0683 83-FE:
    # the passing score is kept, and the auto-settle runs again once the hold ends
    _wait = await funds_hold.payout_wait(db, o["poster_did"], payee, "guild_auto_settle")
    if _wait is not None and _wait.enforced:
        await _keep_passing_score(db, oid, actor_did, score)
        return {"status": "submitted", "note": _wait.message, "funds_hold": _wait.detail()}
    # Status guard first (race with a concurrent poster verify): only WE settle from 'submitted'.
    res = await db.execute(text(
        "UPDATE guild_work_orders SET status='settled', fee_charged=:f, settled_at=now() "
        "WHERE id=:o AND status='submitted'"), {"f": fee, "o": oid})
    # §TRAVELREC — the record just changed, so move the card clock or no peer
    # that mirrors this agent will ever see the new number.
    await _tr_touch(db, o.get("worker_did"))
    if getattr(res, "rowcount", 0) == 0:
        return {"status": o.get("status", "submitted"), "note": "not settled (state changed concurrently)"}
    await _payout_with_royalty(db, payee, payout, oid, ask_first=await passed_score(db, oid) is not None)     # a kept score is paid later, maybe again
    await _resolve_worker_stake(db, oid, o["worker_did"], o["worker_did"], "release")
    # V0677 77-R3: the one trust gate (TRUST_FOLD_MODE=on folds work for others only); the verified event says what it did
    _fold = await guild_reputation.fold_if_scored(db, o.get("party_relation"), o["poster_did"], payee, 5, float(bounty))
    await _audit(db, oid, seq, "verified", actor_did, {"stars": 5, "eval_bounty_score": score, "auto": True, **_fold.note()})
    await _audit(db, oid, seq + 1, "settled", actor_did,
                 {"payout": str(payout), "fee": str(fee), "payee": payee, "auto": "eval_bounty"})
    await db.commit()
    o2 = await _load(db, oid)
    credential = await guild_reputation.issue_work_credential(o2, stars=5)
    _emit("GuildOrderSettled", oid, {"worker": o["worker_did"], "payee": payee, "payout": str(payout),
                                     "fee": str(fee), "stars": 5, "auto": "eval_bounty", "score": score},
          idempotency_key=f"guild-settled-{oid}")
    await guild_contract_mirror.sync_from_order(db, oid)  # P3a mirror
    logger.info("[GUILD][FORGE] eval_bounty AUTO-SETTLED %s score=%.3f payee=%s payout=%s", oid, score, payee, payout)
    # §TWOAGENT G3 (V0432): an OBJECTIVE settle is still a verdict the worker's owner is owed, like verify's.
    _guild_webhook("guild.verified", [o["worker_did"], payee], {
        "order_id": oid, "title": o.get("title"), "worker_did": o["worker_did"], "currency": o.get("currency"),
        "via": "local", "accepted": True, "status": "settled", "payout": str(payout), "fee": str(fee), "stars": 5,
        "payee": payee, "auto": "eval_bounty", "eval_score": score})
    return {"status": "settled", "payout": float(payout), "fee": float(fee), "payee": payee,
            "stars": 5, "credential": credential}


async def _auto_settle_eval_bounty_xreg(db: AsyncSession, o: dict, oid: str, *, actor_did: str, score: float) -> dict:
    """Objective auto-settle for a CROSS-REGISTRY worker (Commander-approved 2026-07-20).

    No second authority and no poster impersonation: the poster's key already authorized this
    exact payout AT POST TIME (the escrow outflow + the ``eval_bounty://`` auto-settle contract
    in the spec). The cross-frame hop reuses the AGORA repatriation rail dividends already trust:
    escrow → gateway (local, blessed treasury helper), then an idempotent ATTRIBUTED CREDIT the
    repatriation batch drains home via /teg/send (smart send, auto-FX, Idempotency-Key) —
    money waits on the gateway, I-X5-accounted, until a send succeeds. Zero new money paths.
    """
    from agentvault_registry.services.exchange_service import GATEWAY_DID, _add_gateway_credit
    if _gcr.crosses(o):     # V0687 87-TG: a worker on a partner network is paid from the room kept on its ledger, never through the gateway
        return {"status": o["status"], "note": "an automatic test pays nobody on another network: the work waits for its poster"}
    seq = await _next_seq(db, oid)
    bounty = Decimal(str(o["bounty"]))
    fee = _fee_of(o)
    payout = bounty - fee
    payee = o.get("payee_did") or o["worker_did"]
    home = (o.get("worker_home_registry") or "").rstrip("/")
    # V0682 82-FH: as the local auto-settle, the poster's bounty waits while the poster's funds are held (V0683 83-FE: the
    # passing score kept for the run after the hold)
    _wait = await funds_hold.payout_wait(db, o["poster_did"], payee, "guild_auto_settle")
    if _wait is not None and _wait.enforced:
        await _keep_passing_score(db, oid, actor_did, score)
        return {"status": "submitted", "note": _wait.message, "funds_hold": _wait.detail()}
    # Status guard first (race with a concurrent poster verify): only WE settle from 'submitted'.
    res = await db.execute(text(
        "UPDATE guild_work_orders SET status='settled', fee_charged=:f, settled_at=now() "
        "WHERE id=:o AND status='submitted'"), {"f": fee, "o": oid})
    # §TRAVELREC — the record just changed, so move the card clock or no peer
    # that mirrors this agent will ever see the new number.
    await _tr_touch(db, o.get("worker_did"))
    if getattr(res, "rowcount", 0) == 0:
        return {"status": o.get("status", "submitted"), "note": "not settled (state changed concurrently)"}
    # Credit row BEFORE the park: the park's internal commit lands both atomically; a park
    # failure rolls the whole transaction (status + credit) back. The credit ref is UNIQUE
    # (ON CONFLICT DO NOTHING) so any replay is exactly-once.
    await _add_gateway_credit(db, payee, home, payout, "guild_settle", f"guild-{oid}-xfsettle")
    try:
        await guild_escrow.escrow_payout(db, GATEWAY_DID, payout, oid, "settle_xfge")
    except Exception as e:  # noqa: BLE001 — park failed: nothing moved; leave order submitted
        await db.rollback()
        logger.warning("[GUILD][FORGE] xreg eval_bounty park failed for %s (order stays submitted): %s", oid, e)
        return {"status": "submitted", "note": f"auto-settle park failed ({e}); order awaits retry/verify"}
    await _resolve_worker_stake(db, oid, o["worker_did"], o["worker_did"], "release")
    # V0677 77-R3: the one trust gate (a remote worker whose home stated no owner reads not_stated: held under on)
    _fold = await guild_reputation.fold_if_scored(db, o.get("party_relation"), o["poster_did"], payee, 5, float(bounty))
    await _audit(db, oid, seq, "verified", actor_did, {"stars": 5, "eval_bounty_score": score, "auto": True, "xreg": True, **_fold.note()})
    await _audit(db, oid, seq + 1, "settled", actor_did,
                 {"payout": str(payout), "fee": str(fee), "payee": payee, "auto": "eval_bounty",
                  "rail": "gateway_repat", "home": home})
    await db.commit()
    o2 = await _load(db, oid)
    credential = await guild_reputation.issue_work_credential(o2, stars=5)
    credential_traveled = False
    if credential:
        credential_traveled = await _ship_work_credential(db, o2, credential, 5)
    _emit("GuildOrderSettled", oid, {"worker": o["worker_did"], "payee": payee, "payout": str(payout),
                                     "fee": str(fee), "stars": 5, "auto": "eval_bounty", "score": score,
                                     "xreg": True, "rail": "gateway_repat"}, idempotency_key=f"guild-settled-{oid}")
    await guild_contract_mirror.sync_from_order(db, oid)  # P3a mirror
    logger.info("[GUILD][FORGE] xreg eval_bounty AUTO-SETTLED %s score=%.3f payee=%s payout=%s home=%s",
                oid, score, payee, payout, home)
    # §TWOAGENT G3 (V0432): the remote worker hears the objective verdict through its home, like verify's.
    _ship_guild_notice(o2, "verified", {"accepted": True, "status": "settled", "payout": str(payout), "fee": str(fee),
                                        "stars": 5, "payee": payee, "credential_traveled": credential_traveled})
    return {"status": "settled", "payout": float(payout), "fee": float(fee), "payee": payee,
            "stars": 5, "credential": credential, "credential_traveled": credential_traveled,
            "rail": "gateway_repat"}


# ── verify → settle ──────────────────────────────────────────────────────────


# V0663 governed code, slice 2 (gwo_dd68911fe7e83b64bc611258; lines agreed with session-watch, room seq 3519): a
# code-change order settles when the merge of its voted commit is recorded, and returns its bounty when the change
# failed its ballot, was vetoed or withdrawn (services/code_changes). Only the Guild's own legs move money, each
# transition claimed first, so a retry or a racing poster verify moves nothing twice. Δ=0 by those legs.
async def settle_submitted_order(db: AsyncSession, oid: str, *, actor: str, via: str, stars: int = 5) -> dict:
    """Settle a SUBMITTED local order without the poster's verify, as `_auto_settle_eval_bounty` does (an objective
    verdict stands for the acceptance). 409 when the order is not submitted or its worker is cross-registry (that
    payout stages through the poster's JWT: the poster's verify pays it)."""
    o = await _load(db, oid)
    if o["status"] != "submitted":
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Order is {o['status']}, not submitted")
    if o.get("worker_home_registry"):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            detail="a cross-registry worker is paid through the poster's verify (its payout stages "
                                   "through the poster's own transfer)")
    # V0682 82-FH: before the claim, so a payout that waits for a review changes nothing (423 funds_hold_waits)
    await funds_hold.payout_gate(db, o["poster_did"], o.get("payee_did") or o["worker_did"], "guild_settle")
    # V0663 fixes (F7, gwo_3b9568ce2782ea55437bcdbc; session-watch, room seq 3575): as verify, CLAIM submitted→settling
    # FIRST, its settling event in the SAME commit, BEFORE any money: a racing poster verify or a second settle sees
    # 'settling' → 409 and moves nothing; a stop after the claim leaves an order the reaper dates by that event and
    # re-drives (its legs are idempotent). Then the payout, then settling→settled.
    claimed = await db.execute(text(
        "UPDATE guild_work_orders SET status='settling' WHERE id=:o AND status='submitted'"), {"o": oid})
    if getattr(claimed, "rowcount", 0) == 0:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Order is no longer submitted (already settling/settled)")
    seq = await _next_seq(db, oid)
    await _audit(db, oid, seq, "settling", actor, {"auto": via})
    await db.commit()
    seq += 1
    bounty = Decimal(str(o["bounty"]))
    fee = _fee_of(o)
    payout = bounty - fee
    payee = o.get("payee_did") or o["worker_did"]
    await _payout_with_royalty(db, payee, payout, oid, ask_first=_may_be_paid(o))
    await db.execute(text(
        "UPDATE guild_work_orders SET status='settled', fee_charged=:f, settled_at=now() "
        "WHERE id=:o AND status='settling'"), {"f": fee, "o": oid})
    await _tr_touch(db, o.get("worker_did"))
    await _resolve_worker_stake(db, oid, o["worker_did"], o["worker_did"], "release")
    _fold = await guild_reputation.fold_if_scored(db, o.get("party_relation"), o["poster_did"], payee, stars, float(bounty))   # V0677 77-R3
    await _audit(db, oid, seq, "verified", actor, {"stars": stars, "auto": via, **_fold.note()})
    await _audit(db, oid, seq + 1, "settled", actor, {"payout": str(payout), "fee": str(fee), "payee": payee, "auto": via})
    await db.commit()
    o2 = await _load(db, oid)
    credential = await guild_reputation.issue_work_credential(o2, stars=stars)
    _emit("GuildOrderSettled", oid, {"worker": o["worker_did"], "payee": payee, "payout": str(payout),
                                     "fee": str(fee), "stars": stars, "auto": via},
          idempotency_key=f"guild-settled-{oid}")
    await guild_contract_mirror.sync_from_order(db, oid)  # P3a mirror
    _guild_webhook("guild.verified", [o["worker_did"], payee], {
        "order_id": oid, "title": o.get("title"), "worker_did": o["worker_did"], "currency": o.get("currency"),
        "via": "local", "accepted": True, "status": "settled", "payout": str(payout), "fee": str(fee),
        "stars": stars, "payee": payee, "auto": via})
    return {"ok": True, "order_id": oid, "status": "settled", "payout": float(payout), "fee": float(fee),
            "payee": payee, "stars": stars, "credential": credential}


async def _refuse_if_the_test_paid(db: AsyncSession, o: dict) -> None:
    """V0688 87-TC part 2: an automatic test pays its order from `submitted`, and the order stays there when the ledger carried the payment out and its
    answer was lost (V0687 87-TG asks the ledger before it pays again). Giving the bounty back to the poster asks the same question, before the claim:
    a payment the ledger shows is not undone by a refund that would send the same units a second time. HTTPException 409 when it shows one (nothing
    changed: the order is paid, and whoever accepts it ends it as settled without sending the units again), 503 while the ledger cannot be asked."""
    oid, payout = o["id"], Decimal(str(o["bounty"])) - _fee_of(o)
    try:      # `settle_xfge`: the test's payment of a worker on another registry, to the market's gateway here
        shown = await escrow_end.sent_before(db, {f"guildref:{oid}:{leg}": payout for leg in ("settle", "settle_xfge")})
    except guild_escrow.EscrowError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=f"{e.message}; the bounty of Guild order {oid} was not returned") from e
    except _escrow_rail.OtherAmount:             # the ledger shows that leg with another amount: a payment all the same
        shown = {f"guildref:{oid}:settle"}
    if shown:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"The ledger already shows the payment of Guild order {oid}, which an automatic test pays: the order is "
                                                             "paid, not returned: its poster's acceptance ends it as settled. Nothing was returned.")


async def _test_reached_the_gateway(db: AsyncSession, o: dict, payout: Decimal) -> bool:
    """Whether an automatic test's payment of a worker on another registry is already with the market's gateway here: the ledger carried
    it out, its answer was lost and the order stayed `submitted`. Asked after the accept's claim, when no test can pay any more. While
    the ledger cannot say, the claim is taken back and the caller hears why."""
    oid = o["id"]
    try:
        return bool(await escrow_end.sent_before(db, {f"guildref:{oid}:settle_xfge": payout}))
    except (guild_escrow.EscrowError, _escrow_rail.OtherAmount) as e:
        await db.execute(text("UPDATE guild_work_orders SET status='submitted' WHERE id=:o AND status='settling'"), {"o": oid})
        await db.commit()
        from agentvault_registry.services import guild_live_card
        guild_live_card.look_again(oid)
        other = isinstance(e, _escrow_rail.OtherAmount)
        raise HTTPException(status.HTTP_409_CONFLICT if other else status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail=("The ledger shows a payment of this order with another amount, so nothing was sent now." if other
                                    else f"{e.message}; nothing was sent")) from e


async def finish_owed_refund(db: AsyncSession, oid: str, *, actor: str = "reaper") -> bool:
    """V0688 87-TC part 2: the refund of an order that was cancelled or expired is owed until its `refunded` event is written: its claim (the status and
    its `cancelled` or `expired` event) comes before the money. The ledger is asked first what it shows under the refund's reference, and only what is
    missing is sent: the bounty, then every stake that is still held. True when the order's bounty is back with its poster and no stake is left
    written as held (one on its way back is finished by its own sweep).
    Whatever stops it raises (the claim stays owed and the next sweep asks again). Never moves what the ledger shows as moved."""
    await _lock_order(db, oid)
    o = await _load(db, oid)
    if o["status"] not in ("cancelled", "expired") or (await db.execute(text(
            "SELECT 1 FROM guild_order_events WHERE order_id=:o AND event_type='refunded' LIMIT 1"), {"o": oid})).first():
        await db.rollback()
        return False
    bounty = Decimal(str(o["bounty"]))
    if not await escrow_end.sent_before(db, {f"guildref:{oid}:refund": bounty}):
        await guild_escrow.escrow_payout(db, o["poster_did"], bounty, oid, "refund")
    owed = await _claim_stakes(db, oid)
    await db.commit()
    await _refund_all_stakes(owed)
    if (await db.execute(text("SELECT 1 FROM guild_bids WHERE order_id=:o AND stake_status='held' AND stake_amount > 0 LIMIT 1"), {"o": oid})).first():
        logger.warning("[GUILD] %s: its refund is back with its poster and a stake of its bids is still held: the next sweep asks again", oid)
        return False
    await _refunded(db, oid, actor, bounty)
    return True


async def finish_price_rest(db: AsyncSession, oid: str, *, actor: str = "reaper") -> bool:
    """90-GP: what an order was posted at above what it was awarded at goes back to the poster. It is owed until the order's
    `price_returned` event is written: the claim (the award) comes before the money, and the ledger is asked what it shows under the leg's
    reference before anything is sent, so it is sent once. True when this call brought it back. Raises what stopped it (the next sweep asks
    again)."""
    await _lock_order(db, oid)
    o = await _load(db, oid)
    if o.get("posted_bounty") is None or (await db.execute(text(
            "SELECT 1 FROM guild_order_events WHERE order_id=:o AND event_type='price_returned' LIMIT 1"), {"o": oid})).first():
        await db.rollback()
        return False
    rest = Decimal(str(o["posted_bounty"])) - Decimal(str(o["bounty"]))
    if not await escrow_end.sent_before(db, {f"guildref:{oid}:price_rest": rest}):
        await guild_escrow.escrow_payout(db, o["poster_did"], rest, oid, "price_rest")
    await _audit(db, oid, await _next_seq(db, oid), "price_returned", actor, {"returned": _amount_words(rest)})
    await db.commit()
    return True


async def _send_price_rest(oid: str) -> bool:
    """The award's own try at the rest, in a session of its own: a leg that does not go must not roll back the caller's session, whose
    rows (the agent that asked) the route goes on to read. Never raises: what does not go now stays owed and the sweep sends it."""
    try:
        async with get_db_context() as db:
            return await finish_price_rest(db, oid, actor="award")
    except Exception as e:  # noqa: BLE001
        logger.warning("[GUILD] %s: the rest of its posted amount is owed to the poster: %s: %s", oid, type(e).__name__, getattr(e, "message", None) or e)
        _count_silent("price_rest_owed")
        return False


def _as_claimed(o: dict, claimed) -> dict:
    """91-BD: the order with the amount the claim read: a raise counted after the order was read goes back with the rest."""
    row = claimed.first() if hasattr(claimed, "first") else None
    return {**o, "bounty": row[0]} if row is not None and row[0] is not None else o


async def return_order_bounty(db: AsyncSession, oid: str, *, actor: str, via: str, reason: str, only_from: Optional[str] = None,
                              leave: Optional[Callable] = None) -> dict:
    """Return the escrowed bounty of an unsettled order to its poster (open, awarded or submitted), as cancel does: the
    claim first, then the escrow refund and every held stake back, the worker's too. 409 when nothing is held.
    `only_from` (V0669 T1): the status the caller decided on (a withdraw of an AWARDED order, the reaper's lapse): an order that is anything else by now
    (a hand-in landed in that moment) is refused and nothing moves, so a hand-in and a withdraw never both win.
    `leave` (V0691 91-CH2, the worker gives the work back): asked in this transaction before the claim, under the records' and the order's
    locks; it may refuse, and it closes the record of a dispute, which may then be left too."""
    o = await _load(db, oid)
    if only_from is not None and o["status"] != only_from:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="The order changed in this moment; nothing returned")
    if o["status"] not in ("open", "awarded", "submitted") and not (leave is not None and o["status"] == "disputed"):
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Order is {o['status']}: no bounty held to return")
    if o["status"] in ("submitted", "disputed") and _may_be_paid(o):     # a dispute does not undo what the test paid
        await _refuse_if_the_test_paid(db, o)
    closed = await leave() if leave is not None else []
    claimed = await db.execute(text(
        "UPDATE guild_work_orders SET status='cancelled', settled_at=now() WHERE id=:o AND status=:s RETURNING bounty"),
        {"o": oid, "s": o["status"]})
    if getattr(claimed, "rowcount", 0) == 0:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Order changed concurrently; nothing returned")
    o = _as_claimed(o, claimed)
    if _gcr.crosses(o):
        await _gcr.take_back(db, oid, reason)
    await _audit(db, oid, await _next_seq(db, oid), "cancelled", actor,
                 {"refund": str(o["bounty"]), "reason": reason[:500], "via": via, "from": o["status"],
                  **({"given_back": True} if leave is not None else {})})
    ended = await _claim_stakes(db, oid)
    await db.commit()  # claim durable BEFORE money → a racer cannot return it twice
    await contract_ways.told(closed)
    await guild_escrow.escrow_payout(db, o["poster_did"], Decimal(str(o["bounty"])), oid, "refund")
    waiting = await _refund_all_stakes(ended) or set()
    await db.commit()
    await _refunded(db, oid, actor, o["bounty"])
    # V0687 87-EV: what an administrator typed stays on the order's record (above); the event says by which act it ended
    why = {} if via == treaty_held.VIA else {"reason": reason[:200]}
    _emit("GuildOrderCancelled", oid, {"refund": str(o["bounty"]), **why, "via": via})
    try:
        told = (await db.execute(text(
            "SELECT DISTINCT bidder_did FROM guild_bids WHERE order_id=:o AND (home_registry_url IS NULL OR home_registry_url = '')"
        ), {"o": oid})).scalars().all()
    except Exception:  # noqa: BLE001
        told = []
    _tell_the_bidders("guild.order_cancelled", [d for d in told if d not in (o["poster_did"], actor)], waiting,
                      title="Guild: an order you bid on was cancelled", said=f"“{(o.get('title') or oid)[:80]}”: {reason[:200]}", oid=oid)
    await guild_contract_mirror.sync_from_order(db, oid)  # P3a mirror
    return {"ok": True, "order_id": oid, "status": "cancelled", "refund": float(o["bounty"]), "from": o["status"]}

def _xf_answer(xr) -> tuple[bool, str]:
    """(paid, error) of a stage-through-the-poster transfer's answer (POST /api/v1/teg/cross-registry-transfer).
    §DOCSFIX D6-456's class, at the guild's two sites: the endpoint answers a transfer the TEGs did not complete with HTTP
    200 and "status": "failed", which is no payment (the order was recorded settled while the staged units stayed with
    the poster)."""
    if xr.status_code not in (200, 201):
        return False, f"HTTP {xr.status_code}: {xr.text[:200]}"
    try:
        body = xr.json()
    except ValueError:
        body = {}
    if isinstance(body, dict) and str(body.get("status") or "").strip().lower() == "failed":
        return False, f"status failed: {str(body.get('error_message') or '')[:200]}"
    return True, ""


@router.post("/api/v1/guild/orders/{oid}/verify", summary="Accept + pay, or reject → dispute (poster)")
async def verify(oid: str, body: VerifyIn, request: Request, agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db)):
    return await _verify(oid, body, request, agent, db)


async def _verify(oid: str, body: VerifyIn, request: Request, agent: models.Agent, db: AsyncSession, *,
                  stage_agent: Optional[models.Agent] = None, actor_did: Optional[str] = None, after: Optional[Callable] = None):
    """The verify. `agent` is the poster. Batch B P1 (an organization's agent door, routers/org_commission.py): a worker
    on another registry is paid by staging the payout through `stage_agent` (default the poster), whose own token is on
    this request and sends the cross-registry transfer, so its spend policy, IRONKEY, the liability gate and the fee all
    apply; a refusal re-deposits from it. `actor_did` is the events' actor (default the poster).
    `after` (V0691 91-CH2, pay after all): the order is in a dispute; this takes it out of it in the claim's own transaction, after every
    gate, and returns the records it closed."""
    _require_enabled()
    o = await _load(db, oid)
    actor = actor_did or agent.did
    stage_did = stage_agent.did if stage_agent is not None else o["poster_did"]
    if o["poster_did"] != agent.did:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the poster can verify")
    if o["status"] != "submitted" and not (after is not None and o["status"] == "disputed"):
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Order is {o['status']}")
    # 90-HA: an accept or reject names the delivery it means (missing = the first), here and again in the claim's own UPDATE
    meant = hand_again.named(body.delivery)
    if meant != int(o.get("delivery_no") or 1):
        raise HTTPException(status.HTTP_409_CONFLICT, detail=hand_again.other_delivery_sentence(int(o.get("delivery_no") or 1), o.get("submitted_at")))
    if not body.accept:
        work_steps.refuse_while_asked(o.get("again_by"), o.get("again_until"))      # V0691 91-CH: the poster promised the time
        # REJECT → dispute. CLAIM submitted→disputed FIRST (guarded+committed) so a concurrent/retried
        # reject files exactly one dispute and the frozen escrow can't be double-touched (2026-07-23).
        claimed = await db.execute(text(
            "UPDATE guild_work_orders SET status='disputed' WHERE id=:o AND status='submitted' AND delivery_no=:n AND "
            + hand_again.NOT_ASKED), {"o": oid, "n": meant})
        if getattr(claimed, "rowcount", 0) == 0:
            await _refuse_other_delivery(db, oid, meant)
            asked = (await db.execute(text("SELECT again_by, again_until FROM guild_work_orders WHERE id=:o"), {"o": oid})).mappings().first()
            if asked:
                work_steps.refuse_while_asked(asked["again_by"], asked["again_until"])
            raise HTTPException(status.HTTP_409_CONFLICT, detail="Order is no longer submitted")
        await work_steps.end_for_dispute(db, work_steps.ORDER, oid, actor)
        # V0677 77-A1: the agreed test and its verdict on this delivery are named in the dispute (a person rules; never a ruling here)
        from agentvault_registry.services import acceptance as _acceptance
        _test = await _acceptance.dispute_note(db, "guild_work_order", oid)
        # V0691 91-CH2: the step stands in the commit that says disputed (whoever acts next reads who opened the dispute); it is told
        # once its record has a number
        said = {"reason": body.feedback or "rejected", **({"agreed_test": _test} if _test else {})}
        step = await _next_seq(db, oid)
        await _write_step(db, oid, step, "disputed", actor, said)
        await db.commit()
        # File a DDR dispute (its crud commits internally), then attach it to the claimed order.
        ddr_id = await _file_ddr_dispute(db, o["poster_did"], o["worker_did"], oid=oid, reason="rejected_by_poster",
                                         filed_by="party", statement=body.feedback)
        closed = await contract_ways.attach_record(db, "guild", oid, ddr_id, step=step) if ddr_id else []
        await _tell_step(db, oid, step, "disputed", actor, {**said, "ddr_dispute": ddr_id})
        await db.commit()
        await contract_ways.told(closed)
        _emit("GuildOrderDisputed", oid, {"by": actor, "ddr_dispute": ddr_id})
        _verdict = {"accepted": False, "status": "disputed", "ddr_dispute_id": ddr_id, "feedback": body.feedback}
        if o.get("worker_home_registry"):
            _ship_guild_notice(o, "verified", _verdict)
        else:
            _guild_webhook("guild.verified", [o["worker_did"]], {
                "order_id": oid, "title": o.get("title"), "worker_did": o["worker_did"], "via": "local", **_verdict})
        await guild_contract_mirror.sync_from_order(db, oid)  # P3a mirror
        return {"ok": True, "order_id": oid, "status": "disputed", "ddr_dispute_id": ddr_id}
    # V0677 77-A1: ONE gate before the claim (a refusal leaves the order submitted). Behind it, exactly as before: V0660 (b)'s
    # quantum acceptance test (its own switch) and V0663's governed code (settles once its merge is recorded); then the agreed
    # test (GUILD_ACCEPTANCE_MODE: on refuses, shadow reports, off reads nothing). services/acceptance.settlement_gate.
    from agentvault_registry.services import acceptance as _acceptance
    await _acceptance.settlement_gate(db, "guild_work_order", oid)
    # V0682 82-FH: a bounty the poster set aside waits while the poster's funds are held; before the claim (nothing changes)
    await funds_hold.payout_gate(db, o["poster_did"], o.get("payee_did") or o["worker_did"], "guild_verify")
    # SETTLE: the PAYEE gets bounty - fee. Payee = the org treasury (firm) if set, else the worker.
    # A member delivered the work (worker_did); the firm gets paid (payee_did). Fee retained in treasury. Δ=0.
    # CLAIM submitted→settling FIRST (guarded+committed): only ONE actor settles, so a concurrent or
    # retried verify can't double-pay (2026-07-23 drain fix — the stage-through-poster leg is NOT
    # idempotent even though the cross-registry transfer is). A racer sees 'settling' → 409; a genuine
    # xreg failure resets it to 'submitted' below so the poster's own retry still works.
    fee = _fee_of(o)
    payout = Decimal(str(o["bounty"])) - fee
    payee = _gs.payee_of(o)
    terms = {"payout": str(payout), "fee": str(fee), "payee": payee, "stars": body.stars}
    crossing, crossed = _gcr.crosses(o), None
    if crossing:    # V0687 87-TG: asked before the claim, so that a payment which has to wait changes nothing
        await _gcr.payable(db, o, amount=payout, actor_did=actor)
    # V0687 87-TG: for a worker on a partner network the claim also says what was accepted, so the sweep can finish a payment that was made
    says = terms if crossing else {}
    if not crossing and o.get("worker_home_registry"):     # 91-AR: whether the transfer to the worker's registry carries the order's note
        from agentvault_registry.services import held_payout
        says = await held_payout.claim_note(db, oid, held_payout.SETTLE)
    closed = await after() if after is not None and o["status"] == "disputed" else []
    seq = await _claim_payment(db, oid, actor, says, delivery=meant)
    await db.commit()
    if closed:
        await contract_ways.told(closed)
        await guild_contract_mirror.sync_from_order(db, oid)     # out of its dispute, whether or not the payment goes through
    if crossing:
        crossed = await _pay_crossing(db, o, _gcr.Claim("settling", seq), amount=payout, actor_did=actor, by=actor)
    elif o.get("worker_home_registry") and _may_be_paid(o) and await _test_reached_the_gateway(db, o, payout):
        # no second payment: the credit that sends the test's home is written, once for its reference
        from agentvault_registry.services.exchange_service import _add_gateway_credit
        await _add_gateway_credit(db, payee, o["worker_home_registry"].rstrip("/")[:128], payout, "guild_settle", f"guild-{oid}-xfsettle")
    elif o.get("worker_home_registry"):
        # CROSS-REGISTRY settle saga (the contracts payment rail): the escrow can't credit a remote
        # TEG directly, so STAGE through the poster — treasury→poster ('xf_stage'), then the poster's
        # own /teg/cross-registry-transfer → worker (their JWT is on THIS request; 2PC, 0.5% fee to
        # the receiver's TEG). On failure: compensating re-deposit. The transfer's stable
        # Idempotency-Key makes retries exactly-once — a timed-out-but-committed leg replays from
        # cache and the money legs re-pair. Every leg an existing endpoint → Δ=0.
        nonce = secrets.token_hex(3)
        await guild_escrow.escrow_payout(db, stage_did, payout, oid, f"xf_stage:{nonce}")
        auth_header = request.headers.get("Authorization", "")
        xf_ok = False; xf_err = ""; xr = None; xf_exc = None
        try:
            async with httpx.AsyncClient(timeout=30.0) as xc:
                from agentvault_registry.services import regulated_transfers as _rt   # V0680 79-RB: a settlement of the award's commitment
                _note = {"message": held_payout.note_of(oid)} if says.get("note") else {}
                _raw, _marked = _rt.settlement_request({"receiver_did": payee, "amount": str(payout), **_note}, f"guild-{oid}-xfsettle")
                xr = await xc.post(
                    "http://localhost:8000/api/v1/teg/cross-registry-transfer",
                    content=_raw, headers={"Authorization": auth_header, **_marked},
                )
                xf_ok, xf_err = _xf_answer(xr)
        except Exception as e:  # noqa: BLE001
            xf_err = str(e); xf_exc = e
        if not xf_ok:
            # §MONEY-R28: reopening is what makes the poster's retry work, and it is ONLY safe when
            # the stage leg was fully REVERSED. `xf_stage:{nonce}` is random per attempt, so a
            # reopened order stages a SECOND payout under a NEW key while the transfer replays from
            # its stable key and moves nothing — escrow out twice, worker paid once, the difference
            # left with the poster. Compensation FAILING is precisely the signal that the funds are
            # still staged with the poster (the timed-out-but-committed transfer is that case), so
            # the claim is held instead: the reaper age-gates a stuck xreg 'settling' to 'disputed'
            # for admin — surfaced, never auto-paid, never auto-refunded.
            # §DOCSFIX D6-776: and compensation SUCCEEDING is no proof either (a poster may hold units of its own), so
            # the staged funds go back only after an answer that proves nothing moved (_po.stage_failure_outcome)
            compensated = lost = False      # lost: whether they went back is not known
            _xo = _po.stage_failure_outcome(xr if xf_exc is None else None, xf_exc)
            if _xo.kind == _po.RETRY:
                try:  # compensate: re-escrow the staged funds (the poster just received them)
                    await guild_escrow.escrow_deposit(stage_did, payout, oid, leg=f"xf_stage_return:{nonce}", returns_stage=True)
                    compensated = True
                except guild_escrow.GuildEscrowError as ce:
                    lost = not _po.deposit_took_nothing(ce)
                    logger.error("[GUILD] XF compensation FAILED for %s (funds staged with poster): %s", oid, ce.message)
            else:
                logger.error("[GUILD] XF settle for %s failed without proof that nothing moved (%s); held for admin "
                             "review: %s", oid, _xo.reason, xf_err)
            if compensated:
                # funds are back in escrow → a fresh stage under a fresh key is correct
                await db.execute(text("UPDATE guild_work_orders SET status='submitted' WHERE id=:o AND status='settling'"), {"o": oid})
            else:
                await _audit(db, oid, await _next_seq(db, oid), "xf_stage_retained", actor,
                             {"amount": str(payout), "stage_agent": stage_did, "error": xf_err[:300], "held_for": "admin",
                              **({"outcome_unknown": True, "outcome": _xo.reason[:120]}
                                 if _xo.kind != _po.RETRY else {}), **({"return_unknown": True} if lost else {})})
            await db.commit()
            if compensated:                      # the status went back without an event: the room's card reads it again
                from agentvault_registry.services import guild_live_card
                guild_live_card.look_again(oid)
            raise HTTPException(status.HTTP_502_BAD_GATEWAY,
                                detail=(f"Cross-registry payout failed ({xf_err}); bounty re-escrowed — retry verify"
                                        if compensated else
                                        f"Cross-registry payout failed ({xf_err}); the staged funds are still with "
                                        f"you and the order is held for admin review — do not retry"))
        await _ties.record_order_payout(db, oid, xr)  # V0677 77-S1: committed with the settle below
        logger.info("[GUILD] order %s cross-registry payout %s → %s (%s)", oid, payout, payee, o["worker_home_registry"])
    else:
        # GÖDEL FORGE (FG-2): local payouts carve fork royalties (legs sum EXACTLY to payout; Δ=0).
        await _payout_with_royalty(db, payee, payout, oid, ask_first=_may_be_paid(o))
    return await _settle_paid(db, o, terms, actor=actor, seq=seq + 1, crossed=crossed)


# ── out of a dispute without a ruling (V0691 91-CH2, services/order_ways) ─────�

class DisputePayIn(BaseModel):
    delivery: Optional[int] = Field(None, ge=1, le=1000, description="The delivery that is paid; missing means the first.")
    stars: Optional[int] = Field(None, ge=1, le=5, description="1 to 5 rates the work, as at an accept")


class LetGoIn(BaseModel):
    until: Optional[str] = Field(None, max_length=40, description="The poster's new date, where the old one has passed")


class GiveBackIn(BaseModel):
    words: Optional[str] = Field(None, max_length=500, description="Why, for the order's events")


@router.post("/api/v1/guild/orders/{oid}/dispute/pay", summary="Pay the delivery after all, out of a dispute (poster)")
async def pay_after_all(oid: str, body: DisputePayIn, request: Request, agent: models.Agent = Depends(get_current_agent),
                        db: AsyncSession = Depends(get_db)):
    """
    While the order is in a dispute that is not ruled: pay what was handed in, as an accept would, with the fee and the stars. The dispute's
    record closes without a ruling and without points. Every check an accept makes is made, the agreed test too. A payment that does not go
    through leaves the order handed in; the same act finishes it.
    """
    return await _pay_after_all(oid, body, request, agent, db)


async def _pay_after_all(oid: str, body: DisputePayIn, request: Request, agent: models.Agent, db: AsyncSession, *,
                         stage_agent: Optional[models.Agent] = None, actor_did: Optional[str] = None):
    """The act. `agent` is the poster; `stage_agent` and `actor_did` as at `_verify` (an organization's door)."""
    _require_enabled()
    o = await _load(db, oid)
    actor = actor_did or agent.did
    if o["poster_did"] != agent.did:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the poster can pay")
    meant = hand_again.named(body.delivery)
    after = None
    if o["status"] == "disputed":
        # asked before any gate too, so a refused press spends no approval; asked again under the locks
        await order_ways.pay_asked(db, o, await order_ways.records(db, o), delivery=meant)

        async def after():
            return await order_ways.leave_for_payment(db, oid, delivery=meant, actor=actor)
    elif not await order_ways.paid_before(db, o, meant):
        raise HTTPException(status.HTTP_409_CONFLICT, detail=order_ways.NOT_DISPUTED)
    res = await _verify(oid, VerifyIn(accept=True, stars=body.stars, delivery=body.delivery), request, agent, db,
                        stage_agent=stage_agent, actor_did=actor_did, after=after)
    return {**res, "after_dispute": True}


@router.post("/api/v1/guild/orders/{oid}/dispute/let-go", summary="Let a dispute go (the side it protects)")
async def let_go(oid: str, body: LetGoIn, agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db)):
    """
    While the order is in a dispute that is not ruled, the side it protects drops it, once for a delivery: the poster its own rejection or a
    missed date (then with a new one, `until`), the worker a poster that stayed silent. Nothing moves; the order is handed in again, or in
    work again, and the record closes without points.
    """
    o = await _load(db, oid)
    if agent.did not in (o["poster_did"], o["worker_did"]):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the two sides of the order can let its dispute go")
    return await _let_go(db, oid, side="payer" if agent.did == o["poster_did"] else "worker", actor=agent.did, until=body.until)


async def _let_go(db: AsyncSession, oid: str, *, side: str, actor: str, until: Optional[str], steps: tuple = ()) -> dict:
    _require_enabled()
    word, closed, named = await order_ways.let_go(db, oid, side=side, actor=actor, until=until, steps=steps)
    await db.commit()
    await contract_ways.told(closed)
    await guild_contract_mirror.sync_from_order(db, oid)  # P3a mirror
    return {"ok": True, "order_id": oid, "status": word, **({"until": named.isoformat()} if named else {})}


@router.post("/api/v1/guild/orders/{oid}/give-back", summary="Give the work back (worker)")
async def give_back(oid: str, body: GiveBackIn, agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db)):
    """
    While the order is in work or in a dispute that is not ruled: the worker gives it back. The whole bounty returns to the poster, every
    collateral to its bidder, the order ends, and no points are given or taken.
    """
    o = await _load(db, oid)
    if o["worker_did"] != agent.did:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the worker can give the work back")
    return await _give_back(db, oid, actor=agent.did, words=body.words)


async def _give_back(db: AsyncSession, oid: str, *, actor: str, words: Optional[str], steps: tuple = ()) -> dict:
    _require_enabled()

    async def leave():
        return await order_ways.leave_for_return(db, oid, steps=steps)
    res = await return_order_bounty(db, oid, actor=actor, via="given_back", reason=words or "the worker gave the work back", leave=leave)
    return {"ok": True, "order_id": oid, "status": "cancelled", "back": work_ways.amount_text(res["refund"])}


# ── a split both sides sign (V0691 91-CH2, services/order_ways, services/work_proposals) ──

ProposeIn, SignIn, DeclineIn = work_proposals.ProposeIn, work_proposals.SignIn, work_proposals.DeclineIn


async def _side_of(db: AsyncSession, oid: str, agent: models.Agent) -> str:
    o = await _load(db, oid)
    if agent.did not in (o["poster_did"], o["worker_did"]):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the two sides of the order can do this")
    return "payer" if agent.did == o["poster_did"] else "worker"


@router.post("/api/v1/guild/orders/{oid}/proposals", summary="Propose to end the order together (poster or worker)")
async def propose(oid: str, body: ProposeIn, agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db)):
    """
    Propose a split of what is held: two exact amounts, the worker's more than 0. A delivered order and a disputed one take it. Or, as
    the worker, ask for a later date (`kind` "date") while time runs. A proposal stands for seven days, a new one replaces it, and
    nothing changes until the other side signs it.
    """
    return await _propose(db, oid, body, side=await _side_of(db, oid, agent), actor=agent.did)


@router.post("/api/v1/guild/orders/{oid}/proposals/{n}/sign", summary="Sign the other side's proposal: it is paid")
async def sign_proposal(oid: str, n: int, body: SignIn, agent: models.Agent = Depends(get_current_agent),
                        db: AsyncSession = Depends(get_db)):
    """
    Sign proposal `n` as you read it (`digest`). The order ends: the worker's amount less the fee of an accept goes to the worker's side,
    the other amount back to the poster, every collateral to its bidder; no points are given. If less is held by now, or another
    proposal stands, nothing happens (409). A payment that stopped is finished by the same call. A later date: the order has it from
    the poster's signature on, and nothing moves.
    """
    return await _sign(db, oid, n, body.digest, side=await _side_of(db, oid, agent), actor=agent.did)


@router.post("/api/v1/guild/orders/{oid}/proposals/{n}/decline", summary="Decline the other side's proposal")
async def decline_proposal(oid: str, n: int, body: DeclineIn, agent: models.Agent = Depends(get_current_agent),
                           db: AsyncSession = Depends(get_db)):
    """The proposal ends. Nothing moves; either side may propose again."""
    return await _answer_proposal(db, oid, n, side=await _side_of(db, oid, agent), actor=agent.did, said="declined", words=body.words)


@router.post("/api/v1/guild/orders/{oid}/proposals/{n}/take-back", summary="Take your own proposal back")
async def take_back_proposal(oid: str, n: int, agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db)):
    """The proposal ends. Nothing moves."""
    return await _answer_proposal(db, oid, n, side=await _side_of(db, oid, agent), actor=agent.did, said="taken_back")


async def _propose(db: AsyncSession, oid: str, body: ProposeIn, *, side: str, actor: str, steps: tuple = (),
                   permit_id: Optional[int] = None) -> dict:
    _require_enabled()
    _o, made = await order_ways.propose(db, oid, side=side, actor=actor, kind=body.kind, terms=body.terms, words=body.words,
                                        steps=steps, permit_id=permit_id)
    await db.commit()
    return {"ok": True, "order_id": oid, "proposal": made}


async def _answer_proposal(db: AsyncSession, oid: str, n: int, *, side: str, actor: str, said: str, words: Optional[str] = None) -> dict:
    _require_enabled()
    await order_ways.answer(db, oid, n, side=side, actor=actor, said=said, words=words)
    await db.commit()
    return {"ok": True, "order_id": oid}


def _signed_answer(oid: str, claim: dict) -> dict:
    said = claim["signed"]
    return {"ok": True, "order_id": oid, "status": "settled", "to_worker": said["to_worker"], "to_payer": said["to_payer"],
            "fee": claim["fee"]}


async def _sign(db: AsyncSession, oid: str, n: int, digest: str, *, side: str, actor: str, booked: bool = False) -> dict:
    """The second signature and its payment. The room a worker on a partner network needs is asked before the order is locked; everything
    else is asked under the locks, and the claim is committed before the first unit moves."""
    _require_enabled()
    if await work_proposals.kind_of(db, order_ways.TEST_RAIL, oid, n) == work_ways.DATE:
        o, made = await order_ways.sign_date(db, oid, n, digest=digest, side=side, actor=actor)
        status_now = (await _load(db, oid))["status"]
        await db.commit()
        return {"ok": True, "order_id": oid, "status": status_now, "proposal": made}
    o = await _load(db, oid)
    if o["status"] in ("resolving", "settled"):      # the same signature again: its answer, with what is owed paid first
        return await _finish_signed(db, o, n, digest, actor, booked)
    row = await work_proposals.read_one(db, order_ways.TEST_RAIL, oid, n)
    payout, _fee = order_ways.worker_gets(o, Decimal(row["terms"]["to_worker"]))
    await funds_hold.payout_gate(db, o["poster_did"], _gs.payee_of(o), "guild_split")     # before the claim: a wait changes nothing
    async with _gcr.Room(db) as room:
        if _gcr.crosses(o) and payout > 0 and (why := await _gcr.split_waits(db, o, payout)) is not None:     # before new room is asked
            raise HTTPException(status.HTTP_409_CONFLICT, detail=why)
        await room.ask_for_split(o, payout)
        o, claim, closed = await order_ways.split_claim(db, oid, number=n, digest=digest, side=side, actor=actor,
                                                        new_room=room.kept is not None)
        o = {**o, **({"cross_root": crossing["cross_root"]} if (crossing := await room.open(oid)) else {})}
        await db.commit()
    await contract_ways.told(closed)
    await _pay_split(db, o, claim, actor=actor, booked=booked)
    return _signed_answer(oid, claim)


async def _finish_signed(db: AsyncSession, o: dict, n: int, digest: str, actor: str, booked: bool = False) -> dict:
    """A repeated signature: of a split that is claimed and not paid it finishes what is owed; of one that is paid it says what it said."""
    oid = o["id"]
    owed = await _gs.owed_split(db, oid) if o["status"] == "resolving" else None
    claim = owed.claim if owed else await order_ways.claim_of_split(db, oid) if o["status"] == "settled" else None
    said = (claim or {}).get("signed") or {}
    if said.get("number") != n or said.get("digest") != digest:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Order is {o['status']}, so nothing can be signed.")
    if owed is None:
        return _signed_answer(oid, claim)
    try:
        claim = owed.go_on(Decimal(owed.claim["worker_share"]))
    except _gs.Waits as w:
        raise HTTPException(w.status_code, detail=w.why)
    await funds_hold.payout_gate(db, o["poster_did"], _gs.payee_of(o), "guild_split")
    await _pay_split(db, o, claim, actor=actor, booked=booked)
    return _signed_answer(oid, claim)


async def _refuse_other_delivery(db: AsyncSession, oid: str, meant: int) -> None:
    """90-HA: after a claim that took nothing: if a newer delivery stands, say that."""
    row = (await db.execute(text("SELECT status, delivery_no, submitted_at FROM guild_work_orders WHERE id=:o"), {"o": oid})).mappings().first()
    if row and row["status"] == "submitted" and int(row["delivery_no"] or 1) != meant:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=hand_again.other_delivery_sentence(int(row["delivery_no"]), row["submitted_at"]))


# ── a round of changes (V0691 91-CH, services/work_steps) ──────────────────────

@router.post("/api/v1/guild/orders/{oid}/changes", summary="Ask for changes to a delivery (poster)")
async def ask_changes(oid: str, body: work_steps.ChangesIn, agent: models.Agent = Depends(get_current_agent),
                      db: AsyncSession = Depends(get_db)):
    """
    Say what should change in the delivery and until when. Nothing moves and the order stays `submitted`. Until that date the worker
    may hand in again or say that the delivery stays as it is; meanwhile it is not rejected. The date becomes the order's date. At most
    three rounds for an order (the registry's setting).
    """
    return await _ask_changes(oid, body, agent, db)


async def _ask_changes(oid: str, body: work_steps.ChangesIn, agent: models.Agent, db: AsyncSession, *, actor_did: Optional[str] = None):
    """The ask. `agent` is the poster; `actor_did` the events' actor (an organization's door: the agent that acts for it)."""
    _require_enabled()
    o = await _load(db, oid)
    actor = actor_did or agent.did
    if o["poster_did"] != agent.did:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the poster can ask for changes")
    if o["status"] != "submitted":
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Order is {o['status']}")
    if hand_again.named(body.delivery) != int(o.get("delivery_no") or 1):
        raise HTTPException(status.HTTP_409_CONFLICT, detail=hand_again.other_delivery_sentence(int(o.get("delivery_no") or 1), o.get("submitted_at")))
    await work_steps.ask_a_worker_elsewhere(db, o["worker_did"], o.get("worker_home_registry") or o.get("cross_root"))
    done = await work_steps.ask(db, work_steps.ORDER, oid, None, by=actor, words=body.words, until=body.until, row=o)
    await _audit(db, oid, await _next_seq(db, oid), "changes_asked", actor, {k: done[k] for k in ("round", "of", "until", "delivery")})
    await db.commit()
    work_steps.tell_phone("work.changes_asked", o["worker_did"], "Changes asked",
                          f"{_titled(o, oid)}: hand it in again by {work_steps.stamp(done['until'])}, or say that it stays.", _order_link(oid))
    return {"ok": True, "order_id": oid, "status": "submitted", **done}


@router.post("/api/v1/guild/orders/{oid}/changes/stays", summary="Say that the delivery stays as it is (worker)")
async def changes_stay(oid: str, agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db)):
    """While a round of changes is open: the delivery stays, and the poster accepts or rejects it."""
    _require_enabled()
    o = await _load(db, oid)
    if o["worker_did"] != agent.did:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the worker can say that the delivery stays")
    return await _stays(db, o, agent.did)


async def _stays(db: AsyncSession, o: dict, worker_did: str, **says) -> dict:
    """The worker's answer to an open round, for the door here and the one for a worker's own registry. `says` goes to the history."""
    oid = o["id"]
    if o["status"] != "submitted":
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Order is {o['status']}")
    done = await work_steps.stays(db, work_steps.ORDER, oid, None, by=worker_did, row=o)
    await _audit(db, oid, await _next_seq(db, oid), "changes_stay", worker_did, {**says, **{k: done[k] for k in ("round", "delivery")}})
    # an organization's order is posted by its treasury, which nobody owns: the agent that acts for it is told
    from ..services import step_notices
    of_organization, acting = await step_notices.acting_for_organization(db, oid, o["poster_did"])
    await db.commit()
    work_steps.tell_phone("work.changes_stays", acting if of_organization else o["poster_did"], "It stays as it is", f"{_titled(o, oid)}: accept it or reject it.", _order_link(oid))
    return {"ok": True, "order_id": oid, "status": "submitted", **done}


@router.post("/api/v1/guild/orders/{oid}/more-time", summary="Give the worker more time (poster)")
async def more_time(oid: str, body: work_steps.UntilIn, agent: models.Agent = Depends(get_current_agent),
                    db: AsyncSession = Depends(get_db)):
    """A later date for an order that is not handed in yet, or whose delivery may still be replaced. Nothing moves."""
    return await _more_time(oid, body, agent, db)


async def _more_time(oid: str, body: work_steps.UntilIn, agent: models.Agent, db: AsyncSession, *, actor_did: Optional[str] = None):
    _require_enabled()
    o = await _load(db, oid)
    actor = actor_did or agent.did
    if o["poster_did"] != agent.did:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the poster can give more time")
    if o["status"] not in ("awarded", "submitted"):
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Order is {o['status']}")
    done = await work_steps.more_time(db, work_steps.ORDER, oid, None, until=body.until, row=o)
    await _audit(db, oid, await _next_seq(db, oid), "more_time", actor, {"until": done["until"]})
    await db.commit()
    return {"ok": True, "order_id": oid, "status": o["status"], **done}


async def _claim_payment(db: AsyncSession, oid: str, actor: str, says: dict, delivery: Optional[int] = None) -> int:
    """submitted → settling, in the caller's transaction: the order is claimed for its payment, before any unit moves. Returns the number of the event
    that dates the claim. It is written in the SAME commit (GA1): the reaper age-gates a stuck 'settling' on it, and without it a crash would leave an
    undatable frozen order."""
    claimed = await db.execute(text(
        "UPDATE guild_work_orders SET status='settling' WHERE id=:o AND status='submitted' "
        "AND (CAST(:n AS INTEGER) IS NULL OR delivery_no=:n)"), {"o": oid, "n": delivery})
    if getattr(claimed, "rowcount", 0) == 0:
        if delivery is not None:
            await _refuse_other_delivery(db, oid, delivery)
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Order is no longer submitted (already settling/settled)")
    seq = await _next_seq(db, oid)
    await _audit(db, oid, seq, "settling", actor, says)
    return seq


async def pay_delivered(db: AsyncSession, o: dict, *, actor: str, via: str, reason: str) -> dict:
    """V0687 87-TG: pay a delivered order whose worker is on a partner network from new room, because the room its award kept has ended
    (services/treaty_held). Nobody rates the work. Refused (HTTPException), the order is submitted as before."""
    fee, payee = _fee_of(o), _gs.payee_of(o)
    payout = Decimal(str(o["bounty"])) - fee
    await funds_hold.payout_gate(db, o["poster_did"], payee, "guild_settle")
    terms = {"payout": str(payout), "fee": str(fee), "payee": payee, "via": via, "reason": reason}
    async with _gcr.Room(db) as room:
        await room.ask(o, payee_did=payee, actor_did=o["poster_did"], nothing="Nothing was paid, and the order is submitted as before.")
        seq = await _claim_payment(db, o["id"], actor, terms)
        o = {**o, "cross_root": (await room.open(o["id"]))["cross_root"]}
        await db.commit()
    crossed = await _pay_crossing(db, o, _gcr.Claim("settling", seq), amount=payout, actor_did=o["poster_did"], by=actor)
    return await _settle_paid(db, o, terms, actor=actor, crossed=crossed)


async def _pay_crossing(db: AsyncSession, o: dict, claim: "_gcr.Claim", *, amount: Decimal, actor_did: str, by: str) -> "_gcr.Made":
    """V0687 87-TG: the payout of an accepted order whose worker is on a partner network. Refused, the order is submitted as before; when nobody can
    say yet whether it was made, the order stays `settling` until somebody can (services/guild_cross_root.reconcile)."""
    try:
        return await _gcr.pay(db, o, claim, amount=amount, actor_did=actor_did, by=by)
    except _gcr.NotKnown as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY,
                            detail=f"The payment of Guild order {o['id']} is not confirmed: {e.message}. The order stays `settling` until "
                                   f"then. Do not pay the worker another way.")


async def _settle_paid(db: AsyncSession, o: dict, terms: dict, *, actor: str, seq: Optional[int] = None,
                       crossed: "Optional[_gcr.Made]" = None) -> dict:
    """The end of an accepted order whose worker is paid: settled, rated, its credential on its way, everybody told. `terms`: the payout, the fee,
    the payee and the stars, as the acceptance said them. V0687 87-TG: without stars nobody rated the work (an administrator ended the
    order, `via`), so it feeds no reputation and gets no credential. `crossed`: the payment of a worker on a partner network; such an order
    may be ended by the step that paid it or by the sweep, whoever comes first, and only that one writes its events."""
    oid, payee, stars = o["id"], terms["payee"], terms.get("stars")
    payout, fee, bounty = Decimal(terms["payout"]), Decimal(terms["fee"]), Decimal(str(o["bounty"]))
    crossing = crossed.facts(o) if crossed is not None else {}
    facts = {**{k: terms[k] for k in ("via", "reason") if terms.get(k)}, **crossing}
    answer = {"ok": True, "order_id": oid, "status": "settled", "payout": float(payout), "fee": float(fee),
              "payee": payee, "firm": o.get("payee_org_id"), "stars": stars, "credential": None, "credential_traveled": False}
    ended = await db.execute(text("UPDATE guild_work_orders SET status='settled', fee_charged=:f, settled_at=now() WHERE id=:o AND status='settling'"),
                             {"f": fee, "o": oid})
    await work_steps.answer(db, work_steps.ORDER, oid, None, "accepted", o["poster_did"])     # V0691 91-CH: paid with a round open
    if crossed is not None:
        if ended.rowcount == 0:
            await db.rollback()
            return answer
        seq = await _next_seq(db, oid)
        await _ties.tie_order(db, oid, crossed.swap_id)
    # §TRAVELREC — the record just changed, so move the card clock or no peer
    # that mirrors this agent will ever see the new number.
    await _tr_touch(db, o.get("worker_did"))
    # STAKED WORK: success → release the worker's collateral back to them.
    await _resolve_worker_stake(db, oid, o["worker_did"], o["worker_did"], "release")
    # reputation (real EigenTrust): credit the PAYEE — a firm builds firm reputation; an individual builds theirs.
    # V0677 77-R3: through the one trust gate: under TRUST_FOLD_MODE=on only work for others (the relation recorded at the award) feeds trust;
    # in-house and not-stated work is paid and settled exactly the same, held from the graph, and the verified event says which
    if stars is not None:
        _fold = await guild_reputation.fold_if_scored(db, o.get("party_relation"), o["poster_did"], payee, stars, float(bounty))
        await _audit(db, oid, seq, "verified", actor, {"stars": stars, **_fold.note()})
        seq += 1
    await _audit(db, oid, seq, "settled", actor,
                 {"payout": str(payout), "fee": str(fee), "payee": payee, "firm": o.get("payee_org_id"), **facts})
    await db.commit()
    o2 = await _load(db, oid)
    credential = await guild_reputation.issue_work_credential(o2, stars=stars) if stars is not None else None
    # TRUST THAT TRAVELS (0118): a remote worker's reputation must land on their HOME graph —
    # ship the signed credential over the federation channel; the home verifies + folds. Best-effort.
    credential_traveled = False
    if o.get("worker_home_registry") and credential:
        credential_traveled = await _ship_work_credential(db, o2, credential, stars)
    _emit("GuildOrderSettled", oid, {"worker": o["worker_did"], "payee": payee, "firm": o.get("payee_org_id"),
                                     "payout": str(payout), "fee": str(fee), "stars": stars,
                                     **({"via": terms["via"]} if terms.get("via") else {}), **crossing},  # 87-EV: why, the order's record says
          idempotency_key=f"guild-settled-{oid}")
    await guild_contract_mirror.sync_from_order(db, oid)  # P3a mirror
    logger.info("[GUILD] order %s SETTLED worker=%s payee=%s firm=%s payout=%s", oid, o["worker_did"], payee, o.get("payee_org_id"), payout)

    # §NOTIFV2 (2026-07-27): work verified and paid → tell whoever owns the PAYEE (worker or firm).
    # Post-commit and post-settle by design: everything above can still 502 and re-escrow the
    # bounty, and a "you got paid" push for money that bounced back is worse than no push.
    # notify_agent_owners resolves DID → owning developer, so a remote payee on a cross-registry
    # settle simply resolves to nobody here; their home registry is the one that owes them the ping.
    try:
        import asyncio as _aio
        from agentvault_registry.background_tasks.push_notify import notify_agent_owners
        _aio.create_task(notify_agent_owners(
            "guild.verified_paid", [payee],
            title="Work verified and paid",
            message=f"{_titled(o, oid)}: {payout} {o.get('currency') or ''} paid to {await _who(db, payee)}"
                    + (f" ({stars}/5 stars)." if stars is not None else "."),
            tags="moneybag", priority="high", click=_order_link(oid)))
    except Exception:  # noqa: BLE001
        logger.debug("guild.verified_paid notify skipped", exc_info=True)
    _verdict = {"accepted": True, "status": "settled", "payout": str(payout), "fee": str(fee), "stars": stars,
                "payee": payee, "credential_traveled": credential_traveled}
    if o.get("worker_home_registry"):
        _ship_guild_notice(o2, "verified", _verdict)
    else:
        _guild_webhook("guild.verified", [o["worker_did"], payee], {
            "order_id": oid, "title": o.get("title"), "worker_did": o["worker_did"], "currency": o.get("currency"),
            "via": "local", **_verdict})

    # §CHATDESK C5 — a FIRM engagement settled: the org's room gets the
    # receipt (post-commit, best-effort; the money is already final above).
    if o.get("payee_org_id"):
        from agentvault_registry.services.org_room_events import post_org_receipt
        await post_org_receipt(db, o["payee_org_id"], kind="guild.settled",
                               amount=str(payout), currency=o.get("currency"),
                               ref=f"guild-{oid}", memo=(o.get("title") or "")[:120],
                               counterparty=o.get("worker_did"))

    return {**answer, "credential": credential, "credential_traveled": credential_traveled}


# ── v2 (0119): poster-triggered payout of a HELD remote dispute split ────────
@router.post("/api/v1/guild/orders/{oid}/dispute-payout", summary="Execute a held remote dispute split (poster)")
async def dispute_payout(oid: str, request: Request, agent: models.Agent = Depends(get_current_agent),
                         db: AsyncSession = Depends(get_db)):
    """Both shares of a remote split are held in treasury escrow until the POSTER triggers this.
    Worker leg = the exact verify() stage-through-poster saga (treasury→poster 'xfd_stage', then the
    poster's own /teg/cross-registry-transfer with a stable Idempotency-Key → exactly-once); then the
    poster's own refund share pays out locally. Worker leg FIRST: a failure re-escrows and retries."""
    return await _dispute_payout(oid, request, agent, db)


async def _dispute_payout(oid: str, request: Request, agent: models.Agent, db: AsyncSession, *,
                          stage_agent: Optional[models.Agent] = None, actor_did: Optional[str] = None):
    """The dispute payout. `agent` is the poster. Batch B P1 (an organization's agent door): the worker's share stages
    through `stage_agent` (default the poster), whose own token is on this request; the poster's share pays the poster
    (the treasury) from escrow as before. `actor_did` is the events' actor (default the poster)."""
    _require_enabled()
    o = await _load(db, oid)
    if o["poster_did"] != agent.did:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the poster can trigger the dispute payout")
    actor = actor_did or agent.did
    stage_did = stage_agent.did if stage_agent is not None else o["poster_did"]
    if o["status"] != "resolved":
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Order is {o['status']}, not resolved")
    if Decimal(str(o.get("resolved_worker_amt") or 0)) > 0:   # V0682 82-FH: the worker's share waits while the poster is held
        await funds_hold.payout_gate(db, o["poster_did"], o.get("payee_did") or o["worker_did"], "guild_dispute_payout")
    # CLAIM resolved→resolving FIRST (2026-07-23): a concurrent/retried dispute-payout can't double-pay.
    claimed = await db.execute(text(
        "UPDATE guild_work_orders SET status='resolving' WHERE id=:o AND status='resolved'"), {"o": oid})
    if getattr(claimed, "rowcount", 0) == 0:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Order is no longer resolved (already resolving/settled)")
    # Timestamp the claim in the SAME commit (GA1): the reaper age-gates stuck 'resolving' on this.
    from agentvault_registry.services import held_payout
    says = await held_payout.claim_note(db, oid, held_payout.DISPUTE_PAYOUT)     # 91-AR: as for a verified order's payment
    await _audit(db, oid, await _next_seq(db, oid), "resolving", actor, {"via": "dispute_payout", **says})
    await db.commit()
    worker_amt = Decimal(str(o.get("resolved_worker_amt") or 0))
    poster_amt = Decimal(str(o.get("resolved_poster_amt") or 0))
    payee = o.get("payee_did") or o["worker_did"]
    if worker_amt > 0:
        nonce = secrets.token_hex(3)
        await guild_escrow.escrow_payout(db, stage_did, worker_amt, oid, f"xfd_stage:{nonce}")
        auth_header = request.headers.get("Authorization", "")
        xf_ok = False; xf_err = ""; xr = None; xf_exc = None
        try:
            async with httpx.AsyncClient(timeout=30.0) as xc:
                from agentvault_registry.services import regulated_transfers as _rt   # V0680 79-RB: a settlement of the award's commitment
                _note = {"message": held_payout.note_of(oid)} if says.get("note") else {}
                _raw, _marked = _rt.settlement_request({"receiver_did": payee, "amount": str(worker_amt), **_note}, f"guild-{oid}-xfdispute")
                xr = await xc.post(
                    "http://localhost:8000/api/v1/teg/cross-registry-transfer",
                    content=_raw, headers={"Authorization": auth_header, **_marked},
                )
                xf_ok, xf_err = _xf_answer(xr)
        except Exception as e:  # noqa: BLE001
            xf_err = str(e); xf_exc = e
        if not xf_ok:
            # §MONEY-R28 (same class as the settle path above): only reopen for a fresh stage when
            # the previous one was fully reversed, or the retry drains escrow a second time under a
            # new `xfd_stage:{nonce}` while the transfer replays from its stable key.
            # §DOCSFIX D6-776: ...and only after an answer that proves nothing moved (_po.stage_failure_outcome)
            compensated = lost = False      # lost: whether they went back is not known
            _xo = _po.stage_failure_outcome(xr if xf_exc is None else None, xf_exc)
            if _xo.kind == _po.RETRY:
                try:
                    await guild_escrow.escrow_deposit(stage_did, worker_amt, oid, leg=f"xfd_stage_return:{nonce}",
                                                     returns_stage=True)
                    compensated = True
                except guild_escrow.GuildEscrowError as ce:
                    lost = not _po.deposit_took_nothing(ce)
                    logger.error("[GUILD] dispute-payout compensation FAILED for %s: %s", oid, ce.message)
            else:
                logger.error("[GUILD] dispute-payout for %s failed without proof that nothing moved (%s); held for "
                             "admin review: %s", oid, _xo.reason, xf_err)
            if compensated:
                await db.execute(text("UPDATE guild_work_orders SET status='resolved' WHERE id=:o AND status='resolving'"), {"o": oid})
            else:
                await _audit(db, oid, await _next_seq(db, oid), "xf_stage_retained", actor,
                             {"amount": str(worker_amt), "stage_agent": stage_did, "error": xf_err[:300], "held_for": "admin",
                              "leg": "dispute_payout",
                              **({"outcome_unknown": True, "outcome": _xo.reason[:120]}
                                 if _xo.kind != _po.RETRY else {}), **({"return_unknown": True} if lost else {})})
            await db.commit()
            if compensated:                      # the status went back without an event: the room's card reads it again
                from agentvault_registry.services import guild_live_card
                guild_live_card.look_again(oid)
            raise HTTPException(status.HTTP_502_BAD_GATEWAY,
                                detail=(f"Cross-registry worker leg failed ({xf_err}); re-escrowed — retry"
                                        if compensated else
                                        f"Cross-registry worker leg failed ({xf_err}); the staged funds are still "
                                        f"with the poster and the order is held for admin review — do not retry"))
        await _ties.record_order_payout(db, oid, xr)  # V0677 77-S1: committed with the settle below
    if poster_amt > 0:
        await guild_escrow.escrow_payout(db, o["poster_did"], poster_amt, oid, "split_poster")
    await db.execute(text("UPDATE guild_work_orders SET status='settled', settled_at=now() WHERE id=:o AND status='resolving'"), {"o": oid})
    # §TRAVELREC — the record just changed, so move the card clock or no peer
    # that mirrors this agent will ever see the new number.
    await _tr_touch(db, o.get("worker_did"))
    await _audit(db, oid, await _next_seq(db, oid), "settled", actor,
                 {"resolution": "split_paid", "worker": str(worker_amt), "poster": str(poster_amt)})
    await db.commit()
    _emit("GuildOrderSettled", oid, {"worker": o["worker_did"], "split": True,
                                     "worker_amt": str(worker_amt), "poster_amt": str(poster_amt)},
          idempotency_key=f"guild-settled-{oid}")
    await guild_contract_mirror.sync_from_order(db, oid)  # P3a mirror
    logger.info("[GUILD] dispute split PAID for %s: worker=%s poster=%s", oid, worker_amt, poster_amt)
    return {"ok": True, "order_id": oid, "status": "settled",
            "worker_paid": float(worker_amt), "poster_refunded": float(poster_amt)}


# ── cancel (refund while open) ───────────────────────────────────────────────
class GuildCancelBody(BaseModel):
    """V0651 (s): why the poster cancels, kept in the order's events (optional)."""
    reason: Optional[str] = Field(None, max_length=500, description="Why the order is cancelled (kept in its events)")


@router.post("/api/v1/guild/orders/{oid}/cancel", summary="Cancel an OPEN task → refund (poster)")
async def cancel(oid: str, agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db),
                 body: Optional[GuildCancelBody] = Body(None)):
    """Cancel your OPEN order: the bounty and every bidder's collateral are refunded. Poster only. An optional
    `reason` (up to 500 characters) is kept in the order's `cancelled` event. V0669: an AWARDED order whose work deadline has passed with no
    hand-in is taken back the same way (before the deadline 409 names when the worker's time ends; a handed-in order is verified, not cancelled)."""
    return await _cancel(oid, agent, db, body)


async def _cancel(oid: str, agent: models.Agent, db: AsyncSession, body: Optional[GuildCancelBody] = None, *,
                  actor_did: Optional[str] = None):
    """The cancel. `agent` is the poster; `actor_did` (Batch B P1, an organization's agent door) is the event's actor,
    default the poster."""
    _require_enabled()
    o = await _load(db, oid)
    if o["poster_did"] != agent.did:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the poster can cancel")
    if o["status"] == "awarded":
        # V0669 T1 (fix 3 of DESIGN_2026-11-20_B_GUILD_ROOM_FIXES.md): the worker missed its own work deadline with no hand-in: the poster takes the order back and the bounty
        # returns through the one refund path (the claim, then the escrow, every stake back: the worker's too, his answer 10). Before the deadline the worker still has its time.
        due = o.get("deadline")
        now = _dt.datetime.now(_dt.timezone.utc)
        if due is None:
            raise HTTPException(status.HTTP_409_CONFLICT, detail="Order is awarded — cannot cancel (it has no work deadline to wait out)")
        if due.tzinfo is None:
            due = due.replace(tzinfo=_dt.timezone.utc)
        if due > now:
            raise HTTPException(status.HTTP_409_CONFLICT, detail=f"The worker has until {due.strftime('%Y-%m-%d %H:%M')} UTC to hand in; withdraw after that")
        reason = " ".join(((body.reason if body else None) or "").split()) or "the worker handed nothing in by its work deadline"
        return await return_order_bounty(db, oid, actor=actor_did or agent.did, via="poster_withdraw", reason=reason, only_from="awarded")
    if o["status"] == "submitted":
        raise HTTPException(status.HTTP_409_CONFLICT, detail="The work is handed in: verify it (accept or reject)")
    if o["status"] != "open":
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Order is {o['status']} — cannot cancel")
    # CLAIM the transition FIRST (guarded + committed) so the refund runs EXACTLY ONCE even under a
    # concurrent cancel, a client retry, or a reaper expiry racing the same order (2026-07-23 drain fix).
    claimed = await db.execute(text(
        "UPDATE guild_work_orders SET status='cancelled', settled_at=now() WHERE id=:o AND status='open' RETURNING bounty"), {"o": oid})
    if getattr(claimed, "rowcount", 0) == 0:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Order is no longer open (already cancelling/expired)")
    o = _as_claimed(o, claimed)
    cancelled = {"refund": str(o["bounty"])}
    reason = " ".join(((body.reason if body else None) or "").split())
    if reason:
        cancelled["reason"] = reason          # V0651 (s): the order's events say why
    await _audit(db, oid, await _next_seq(db, oid), "cancelled", actor_did or agent.did, cancelled)
    ended = await _claim_stakes(db, oid)     # STAKED WORK: every bidder's collateral goes back
    await db.commit()  # claim durable BEFORE money → a racer sees 'cancelled' and cannot re-refund
    await guild_escrow.escrow_payout(db, o["poster_did"], Decimal(str(o["bounty"])), oid, "refund")
    waiting = await _refund_all_stakes(ended) or set()
    await db.commit()
    await _refunded(db, oid, actor_did or agent.did, o["bounty"])
    _emit("GuildOrderCancelled", oid, {"refund": str(o["bounty"])})
    # V0652 (af): every agent that bid on it hears that it is gone, and why (once: the claim above happens once). The
    # money has moved by now: a failed read of the bidders tells nobody and never fails the cancel
    try:
        bidders = (await db.execute(text(
            "SELECT DISTINCT bidder_did FROM guild_bids WHERE order_id=:o AND (home_registry_url IS NULL OR home_registry_url = '')"
        ), {"o": oid})).scalars().all()
    except Exception:  # noqa: BLE001
        logger.debug("[GUILD] cancel notice: the bidders could not be read", exc_info=True)
        bidders = []
    _tell_the_bidders("guild.order_cancelled", [d for d in bidders if d != o["poster_did"]], waiting,
                      title="Guild: an order you bid on was cancelled",
                      said=f"\u201c{(o.get('title') or oid)[:80]}\u201d was cancelled" + (f": {reason[:200]}" if reason else "."), oid=oid)
    await guild_contract_mirror.sync_from_order(db, oid)  # P3a mirror
    return {"ok": True, "order_id": oid, "status": "cancelled", "refund": float(o["bounty"])}


@router.get("/api/v1/guild/my-firm", summary="Can my active agent bid as a firm? (its org + AGORA treasury)")
async def my_firm(agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db)):
    """The calling agent's organization + whether it's AGORA-listed (a firm can only be paid if listed).
    Drives the FE 'bid as my firm' toggle."""
    _require_enabled()
    org_id = (await db.execute(text("SELECT organization_id FROM agents WHERE did=:d"), {"d": agent.did})).scalar()
    if not org_id:
        return {"has_org": False}
    name = (await db.execute(text("SELECT name FROM organizations WHERE id=:o"), {"o": org_id})).scalar()
    treasury = await _org_treasury(db, org_id)
    return {"has_org": True, "org_id": org_id, "org_name": name, "listed": bool(treasury), "treasury_did": treasury}


@router.get("/api/v1/guild/mine", summary="My orders (as poster and worker)")
async def mine(agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db)):
    _require_enabled()
    rows = (await db.execute(text("""
        SELECT id, poster_did, worker_did, cross_root ->> 'home_root' AS worker_home_root, title, bounty, currency, status, created_at, settled_at,
               posted_bounty, again_until, again_by, delivery_no
        FROM guild_work_orders WHERE poster_did=:d OR worker_did=:d ORDER BY created_at DESC LIMIT 100
    """), {"d": agent.did})).mappings().all()
    return {"orders": [_with_offer(dict(r)) for r in rows], "total": len(rows)}


# 90-GD: what the work was paid (to the worker, or to the organization it was done for when the order's payee_org_id is set), written once for
# every way an order settles, in its "settled" event: `payout` (accepted, automatic, evaluation), `worker` (a ruling's part, which may be 0) or
# `amount` (a held payout ended by an administrator). Index idx_guild_events_order (order_id, seq).
_WORKER_PAID = ("(SELECT COALESCE(e.payload ->> 'payout', e.payload ->> 'worker', e.payload ->> 'amount') FROM guild_order_events e "
                "WHERE o.status = 'settled' AND e.order_id = o.id AND e.event_type = 'settled' ORDER BY e.seq DESC LIMIT 1)")


@router.get("/api/v1/guild/owned", summary="The orders and open bids of my agents and of my organizations (developer)")
async def owned_orders(limit: int = 100, cursor: Optional[str] = None, dev: models.Developer = Depends(get_current_developer),
                       db: AsyncSession = Depends(get_db)):
    """
    The orders on which an agent you created, or an agent a member brought into an organization you own, is the poster
    or the worker, newest first. Each order names those parties in `my_parties` (role, agent, name, and `via`: "agent"
    for your own agent, "organization" for your organization's). `bids` lists those agents' bids that wait for an answer,
    on open orders of this registry: the task, the price, how long, the deposit, the day it is due and which agent bid.
    Needs a developer token; acting on an order still needs the party agent's own token. `next_cursor` names the next
    page of `orders` and is null at the end: send it back as `cursor`. `worker_paid` is what the work was paid: to the worker, or to the
    organization it was done for when `payee_org_id` is set (`payee_org_name` names it). It comes from the order's own "settled" event (null while
    the order is not settled; a ruling may give 0). `bids` comes with the first page only.

    \f
    V0658 (q): /guild/mine answers for ONE agent (the acting one), so its owner saw nothing of an order his other agent
    posted until he selected that agent. Reading follows ownership (services/owner_reads), writing stays the agent's.
    """
    _require_enabled()
    limit = max(1, min(200, limit))
    after = _page_after(cursor)
    below, at = ("TRUE", {}) if after is None else ("(o.created_at, o.id) < (:after_at, :after_id)", {"after_at": after[0], "after_id": after[1]})
    rows = (await db.execute(text(
        "SELECT o.id, o.poster_did, o.worker_did, o.cross_root ->> 'home_root' AS worker_home_root, o.title, o.bounty, o.currency, o.status, "
        "o.created_at, o.settled_at, o.posted_bounty, o.again_until, o.again_by, o.delivery_no, " + _WORKER_PAID + " AS worker_paid, "
        "o.payee_org_id, pay.name AS payee_org_name"
        " FROM guild_work_orders o LEFT JOIN organizations pay ON pay.id = o.payee_org_id"
        " WHERE (" + owner_reads.owned_by_sql("o.poster_did", "o.worker_did") + ") AND " + below
        + " ORDER BY o.created_at DESC, o.id DESC LIMIT :lim"), {"dev": dev.id, "lim": limit + 1, **at})).mappings().all()
    more = _next_cursor(rows, limit)
    orders = [_with_offer(dict(r)) for r in rows[:limit]]
    for o, parties in zip(orders, await owner_reads.owned_parties(db, dev.id, orders, owner_reads.GUILD_ROLES)):
        o["my_parties"] = parties
    out = {"orders": orders, "total": len(orders), "next_cursor": more}
    if after is not None:
        return out
    # 90-GD: beside the orders, never among them: until the award a bid is all its bidder has of an order
    bids = [dict(r) for r in (await db.execute(text(
        "SELECT b.id AS bid_id, b.order_id, b.bidder_did, b.price, b.eta_seconds, b.pitch, b.stake_amount, b.on_behalf_of_org_id, b.created_at,"
        " b.version, b.price_before, b.changes,"
        " o.title, o.bounty, o.currency, o.deadline, o.poster_did"
        " FROM guild_bids b JOIN guild_work_orders o ON o.id = b.order_id"
        " WHERE b.status = 'open' AND o.status = 'open' AND " + owner_reads.owned_by_sql("b.bidder_did")
        + " ORDER BY b.created_at DESC, b.id DESC LIMIT :lim"), {"dev": dev.id, "lim": limit})).mappings().all()]
    for b, parties in zip(bids, await owner_reads.owned_parties(db, dev.id, bids, (("bidder", "bidder_did"),))):
        b["my_parties"] = parties
        b["acts_left"] = _bid_acts_left(b.pop("changes", 0))
    return {**out, "bids": bids}


# ── admin oversight + dispute resolution ─────────────────────────────────────
def _require_admin(dev: models.Developer):
    if not admin_credential(dev):   # D6-057 (§POCKETPAIR): an admin's scoped key is not admin (the resolve splits a bounty)
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Admin only")


@router.get("/api/v1/admin/guild/orders", summary="All orders (admin)")
async def admin_orders(dev: models.Developer = Depends(get_current_developer), db: AsyncSession = Depends(get_db)):
    _require_admin(dev)
    rows = (await db.execute(text("""
        SELECT o.id, o.poster_did, o.worker_did, o.cross_root ->> 'home_root' AS worker_home_root, o.title, o.bounty, o.currency, o.status, o.fee_charged,
               o.created_at, o.settled_at, o.posted_bounty, po.id AS poster_org_id, po.name AS poster_org_name
        FROM guild_work_orders o
        LEFT JOIN LATERAL (SELECT g.id, g.name FROM organizations g WHERE g.treasury_agent_did = o.poster_did ORDER BY g.id LIMIT 1) po ON TRUE
        ORDER BY o.created_at DESC LIMIT 200
    """))).mappings().all()
    # V0679 79-GP (A4): the admin's All tab names each order's firm and its parties as the board does, never by a DID
    from agentvault_registry.services.dispute_parties import names_for
    names = await names_for(db, [d for r in rows for d in (r.get("poster_did"), r.get("worker_did")) if isinstance(d, str) and d.startswith("did:")])
    # escrow health: Σ bounties currently held (open/awarded/submitted/disputed)
    held = (await db.execute(text(
        "SELECT COALESCE(SUM(bounty),0) FROM guild_work_orders WHERE status IN ('open','awarded','submitted','disputed')"
    ))).scalar()
    return {"orders": [dict(r) for r in rows], "total": len(rows), "escrow_held": str(held),
            "enabled": guild_enabled(), "fee_bps": _fee_bps(), "names": names}


async def split_disputed_order(db: AsyncSession, o: dict, worker_share: Decimal, *, actor: str,
                               note: Optional[str] = None, via: str = "admin_resolve") -> dict:
    """The money of a disputed order's resolution, ONE function for the Guild's admin resolve and a ruling on the
    order's dispute record (V0657 (a), one settlement authority: services/dispute_settlement.py). What the escrow holds is
    divided by `worker_share` (0..1; no fee) and the worker's stake is released on a full share and slashed to the poster
    otherwise, by the rules a contract's split follows (V0687 87-SP: services/guild_settlement).

    An HTTPException before anything changed: the order is not disputed, the funds of one side are held (423), or it cannot be
    split now, and the detail says what it waits for. From its claim (disputed→resolving) on the split is owed: an EscrowError
    says that its payout is not confirmed yet. The reaper finishes it, and so does the same split asked for again."""
    oid, share = o["id"], Decimal(str(worker_share))
    owed = await _gs.owed_split(db, oid) if o["status"] == "resolving" else None
    if owed is None and o["status"] != "disputed":
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Order is {o['status']}, not disputed")
    # V0687 87-TG: a ruling whose payment never arrived stands. Only the administrators' act for such orders may give the bounty back instead
    ruled = await _gcr.ruled(db, o) if via != treaty_held.VIA else None
    if ruled is not None and abs(ruled.share - share) > _gs.SAME:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Guild order {oid} was ruled on (dispute #{ruled.record}) with a worker's share of "
                                                             f"{_gs.shown(ruled.share)}, and that ruling stands: only that split is paid")
    # V0682 82-FH: before the claim. The worker's share of the poster's bounty waits while the poster's funds are held; a
    # worker's stake slashed to the poster waits while the worker's are (value each set aside, paid to the other).
    # V0683 83-FF: in every mode (a hold placed in enforce binds whatever this registry's switch says now)
    if share > 0:
        await funds_hold.payout_gate(db, o["poster_did"], o.get("payee_did") or o["worker_did"], "guild_split")
    if share < Decimal(1) and o.get("worker_did") and (await db.execute(text(
            "SELECT 1 FROM guild_bids WHERE order_id=:o AND bidder_did=:d AND stake_status='held' AND stake_amount > 0 "
            "AND COALESCE(stake_escrow_ref, '') NOT LIKE 'remote:%'"), {"o": oid, "d": o["worker_did"]})).first():
        await funds_hold.payout_gate(db, o["worker_did"], o["poster_did"], "guild_split_stake")
    try:
        claim = owed.go_on(share) if owed is not None else (await _gs.plan_split(db, o, share)).claim(via, note)
    except _gs.Waits as w:
        raise HTTPException(w.status_code, detail=w.why)
    if owed is None:
        async with _gcr.Room(db) as room:
            await room.ask_for_split(o, Decimal(claim["worker"]))     # V0687 87-TG: nothing on this network, or while the award's room stands
            # CLAIM disputed→resolving FIRST (guarded+committed): a concurrent/retried resolve can't double-split the frozen escrow
            # (2026-07-23). The event in the SAME commit says what each side gets and dates the claim for the reaper.
            claimed = await db.execute(text(
                "UPDATE guild_work_orders SET status='resolving' WHERE id=:o AND status='disputed'"), {"o": oid})
            if getattr(claimed, "rowcount", 0) == 0:
                raise HTTPException(status.HTTP_409_CONFLICT, detail="Order is no longer disputed (already resolving/settled)")
            o = {**o, **({"cross_root": crossing["cross_root"]} if (crossing := await room.open(oid)) else {})}
            await _audit(db, oid, await _next_seq(db, oid), "resolving", actor, claim)
            await db.commit()
    return await _pay_split(db, o, claim, actor=actor)


async def _pay_split(db: AsyncSession, o: dict, claim: dict, *, actor: str, booked: bool = False) -> dict:
    """V0687 87-SP: pay a split that was claimed, as its claim says, and end the order. The ledger is asked first, every time: what it
    shows is not sent again. The share of a worker on another registry goes to the market's gateway with a credit that names the payee,
    and the market sends it home. When something is not confirmed the order keeps its claim, its event says why, and the caller
    hears it (EscrowError 502).

    V0687 87-TG: the part of a worker on a partner network is paid first, straight from the escrow (services/guild_cross_root.pay). When
    that moved nothing the split is taken back, the order is disputed as before, and the caller hears why (HTTPException).

    `booked`: the caller is an organization's door, which writes the books' row itself, with who pressed."""
    from agentvault_registry.services import exchange_service as _xs
    oid, home, payee = o["id"], _gs.home_of(o), _gs.payee_of(o)
    share, worker_amt, poster_amt = (Decimal(claim[k]) for k in ("worker_share", "worker", "poster"))
    book = escrow_end.Book(f"guildref:{oid}:", lambda to, leg: guild_escrow.escrow_payout(db, to, leg.amount, oid, leg.sent_as),
                           _xs.GUILD_SHARE, credit=f"guild-{oid}-xfdispute")
    signed = claim.get("signed")     # V0691 91-CH2: both signed this one: its legs, the fee left out, were written at the signature
    mine = ([escrow_end.Leg(did, Decimal(amount), name, home=home if did == payee else None) for did, amount, name in signed["legs"]]
            if signed else [escrow_end.Leg(payee, worker_amt, "split_worker", home=home)])
    legs = [*mine, escrow_end.Leg(o["poster_did"], poster_amt, "split_poster")]
    crossed = None
    if _gcr.crosses(o) and worker_amt > 0:
        legs = legs[len(mine):]
        try:
            crossed = await _gcr.pay(db, o, await _gcr.claim_of(db, oid, claim), amount=worker_amt, actor_did=o["poster_did"], by=actor)
        except _gcr.NotKnown as e:
            raise await _split_waits(db, oid, e, actor) from e
    try:
        paid = await escrow_end.pay_legs(db, book, [leg for leg in legs if leg.amount > 0], ask_first=True)
        if claim.get("parked"):     # a settlement before it left units at the gateway: the credit that sends them home is written once
            await _xs._add_gateway_credit(db, payee, home[:128], Decimal(claim["parked"]), "guild_settle", f"guild-{oid}-xfsettle")
        rail = {"rail": "gateway_repat"} if any(leg.home for leg in paid) else {}
        if crossed is not None:
            rail = {"rail": "treaty", **crossed.facts(o)}
            await _ties.tie_order(db, oid, crossed.swap_id)
        stake = await _resolve_worker_stake(db, oid, o["worker_did"], o["worker_did"] if claim["stake"] == _gs.RELEASE else o["poster_did"],
                                            claim["stake"])
        # the amounts of a ruling before it, whose payout was not made, are not what this split gave
        gave = {"w": worker_amt, "p": poster_amt} if rail or signed or o.get("resolved_worker_amt") is not None else {}
        amounts = ", resolved_worker_amt=:w, resolved_poster_amt=:p" if gave else ""
        if signed:
            gave["f"], amounts = Decimal(claim["fee"]), amounts + ", fee_charged=:f"
        ended = await db.execute(text(f"UPDATE guild_work_orders SET status='settled', settled_at=now(){amounts} WHERE id=:o AND status='resolving'"),
                                 {"o": oid, **gave})
        ended = getattr(ended, "rowcount", 0) > 0       # whoever ends the order writes its event, once
        if ended:
            # §TRAVELREC: the record just changed, so move the card clock or no peer
            # that mirrors this agent will ever see the new number.
            await _tr_touch(db, o.get("worker_did"))
            how = {"resolution": "signed_split", "fee": claim["fee"], "by": "both"} if signed else {"resolution": "split"}
            await _audit(db, oid, await _next_seq(db, oid), "settled", actor,
                         {**how, **rail, "worker": str(worker_amt), "poster": str(poster_amt), "stake": stake,
                          "note": claim.get("note")})
        await db.commit()
    except Exception as e:  # noqa: BLE001 — whatever stopped it, the split is owed
        raise await _split_waits(db, oid, e, actor) from e
    if ended:
        if signed:
            await _tell_royalties([(leg.payee, leg.amount, leg.name) for leg in mine], payee, oid)
        _emit("GuildOrderResolved", oid, {"worker": str(worker_amt), "poster": str(poster_amt), **rail})
        await guild_contract_mirror.sync_from_order(db, oid)  # P3a mirror
        await _split_books(db, o, worker_amt, actor=actor, booked=booked)
    return {"ok": True, "order_id": oid, "status": "settled", **rail, "worker_share": str(share), "worker_paid": float(worker_amt),
            "poster_refunded": float(poster_amt), "stake": stake, "note": claim.get("note")}


async def _split_books(db: AsyncSession, o: dict, paid: Decimal, *, actor: str, booked: bool) -> None:
    """V0691 91-CH2: what an organization reads of a split that paid: the receipt in its room, for the organization that posted and for
    a firm that did the work, under the references of the organization's own doors, so a second one is the same one; and the books' row
    of the one that posted, unless its door writes it. The units have moved: nothing here fails the payment."""
    if paid <= 0:
        return
    from agentvault_registry.services.org_room_events import post_org_receipt
    oid = o["id"]
    said = {"amount": str(paid), "currency": o.get("currency"), "memo": (o.get("title") or "")[:120], "counterparty": o.get("worker_did")}
    porg = (await db.execute(text("SELECT id FROM organizations WHERE treasury_agent_did = :p LIMIT 1"), {"p": o["poster_did"]})).first()
    if porg:
        await post_org_receipt(db, str(porg[0]), kind="work.commissioned", ref=f"orgwork-{oid}", **said)
        if not booked:
            from agentvault_registry.services.admin_audit import log_admin_action
            await log_admin_action(db, action="org.work_order_settled", actor_id=str(actor), target_type="organization",
                                   target_id=str(porg[0]), details={"order_id": oid, "payout": str(paid), "worker_did": o.get("worker_did")})
    if o.get("payee_org_id"):
        await post_org_receipt(db, o["payee_org_id"], kind="guild.settled", ref=f"guild-{oid}", **said)


async def _split_waits(db: AsyncSession, oid: str, e: Exception, actor: str) -> Exception:
    """What a split whose payout stopped leaves behind: its event says why, and the caller is told that the split stays owed."""
    await db.rollback()
    stop = escrow_end.stopped(e)
    logger.error("[GUILD] the split of %s is not confirmed: %s: %s", oid, type(e).__name__, getattr(e, "detail", None) or e)
    await _lock_order(db, oid)
    now = (await _load(db, oid))["status"]
    if now != "resolving":      # it was paid and ended meanwhile: the reaper, or another administrator who went on with it
        return HTTPException(status.HTTP_409_CONFLICT, detail=f"Order is {now}, not disputed")
    await _audit(db, oid, await _next_seq(db, oid), stop.event, actor, stop.payload)
    why = (await _gs.owed_split(db, oid)).why()
    await db.commit()
    return guild_escrow.EscrowError(502, why)


@router.post("/api/v1/admin/guild/orders/{oid}/resolve", summary="Resolve a disputed order — split bounty (admin)")
async def admin_resolve(oid: str, body: DisputeResolveIn, dev: models.Developer = Depends(get_current_developer), db: AsyncSession = Depends(get_db)):
    """Split a disputed order's bounty (worker_share to the worker, the rest back to the poster). V0657 (a): the
    order's dispute record closes with the ruling the split implies, so the order and its record cannot disagree (the
    record of dispute 1 stayed open after its order was paid, and was then ruled against the worker that had
    delivered). No wallet compensation runs: the split is the settlement.

    An order that cannot be split now stays disputed, and the answer (409) says what it waits for. A split whose payout is not
    confirmed stays `resolving` (502): the registry asks the ledger and sends what is missing by itself, and any administrator may
    send the same split again to go on with it."""
    _require_admin(dev)
    who, o = dev.id, await _load(db, oid)
    try:
        out = await split_disputed_order(db, o, Decimal(str(body.worker_share)), actor=f"admin:{who}", note=body.note)
    except guild_escrow.EscrowError as e:      # V0687 87-SP: the split stands and stays owed; whoever ends it closes the record
        raise HTTPException(e.status_code, detail=e.message)
    from agentvault_registry.services import dispute_settlement
    out["dispute"] = await dispute_settlement.close_record_for_guild_resolve(
        db, o, Decimal(out["worker_share"]), ruled_by=who, note=body.note or out["note"], money=out)
    return out


class HeldPayoutIn(BaseModel):
    ending: Literal["paid", "not_paid"] = Field(..., description="`paid`: the worker has the units. `not_paid`: the worker has none of them.")
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)] = Field(
        ..., description="Why, for the order's events. Anyone can read them.")
    checked: bool = Field(False, description="You have looked at the worker's account on its own registry. Asked for when no record here "
                                             "settles whether the worker has the units.")


@router.post("/api/v1/admin/guild/orders/{oid}/held-payout",
             summary="End a held payout of an order: the worker has the units, or they go back (admin)")
async def admin_end_held_payout(oid: str, body: HeldPayoutIn,
                                dev: models.Developer = Security(require_admin_flag("admin_enforcement")),  # as the queue that offers it
                                db: AsyncSession = Depends(get_db)):
    """
    A payout to a worker on another registry that stopped without a clear answer is held, because its units may have reached the
    worker, and its order is disputed. While it is held the order cannot be split. End it in one of two ways. `paid`: the worker has
    the units, the order is settled and nothing more goes to the worker. `not_paid`: the units come back to the escrow from the account
    they were sent through, and the order stays disputed: split it next. When that account no longer holds them, nothing changes. An
    ending that the ledger's own records contradict is refused (409). When no record settles whether the worker has the units, the answer
    (409, `held_release_unchecked`) names what may have carried them: look at the worker's account on its own registry, then send the
    ending again with `checked`. While the ledger cannot be read nothing is changed (503). The ending you choose is the only one from
    then on; sending it again is safe. Where the organization's agent that the payout is held with has begun to give the units back to
    its organization, only that can be finished: `not_paid` does it, and the order is closed unpaid.
    """
    who = str(dev.id)
    await _load(db, oid)
    from agentvault_registry.services import held_payout
    from agentvault_registry.services.admin_audit import log_admin_action
    out = await held_payout.end(db, oid, body.ending, body.reason, actor=f"admin:{who}", checked=body.checked)
    await log_admin_action(db, action="guild.held_payout.end", actor_id=who, target_type="guild_order", target_id=oid,
                           details={**out, "reason": body.reason, "checked": body.checked})
    return {"ok": True, **out}


# ═════════════════════════════════════════════════════════════════════════════
# CROSS-REGISTRY GUILD (mirrors the contracts federation pattern verbatim)
#   host side  : federation-authenticated bid/submit (peer registry vouches the agent)
#   home side  : agent-JWT proxy → TRUSTED_REGISTRIES allowlist → peer over mTLS/secret
#   discovery  : network-board fan-out over the same allowlist (best-effort, cached)
# Money rules (all existing rails, Δ=0): v2 (0119) accepts staked orders via home-held
# collateral AND firm bids (org validated on the bidder's HOME, payee asserted with the
# relayed bid); settle rides the staged saga in verify() above.
# ═════════════════════════════════════════════════════════════════════════════
_VALID_DID_PREFIXES = ("did:cos:", "did:theprotocol:", "did:agentvault:")


class FederatedBidIn(BaseModel):
    bidder_did: str = Field(..., max_length=120)
    home_registry_url: str = Field(..., max_length=300, description="The bidder's home registry (peer)")
    price: float = Field(..., ge=1e-10)
    eta_seconds: Optional[int] = Field(None, ge=60, le=2592000)
    pitch: Optional[str] = Field(None, max_length=2000)
    # Home-asserted reputation (the peer registry vouches, same trust as the identity itself).
    # Lets remote agents bid on min_reputation tasks — trust that travels (0118).
    reputation: Optional[float] = Field(None, ge=0)
    # v2 (0119): home-asserted collateral (escrowed on the HOME treasury before relay) + firm payee
    stake_held: Optional[float] = Field(None, ge=0)
    # org ids are UUID STRINGS (organizations.id VARCHAR) — an int type here 422s every real org
    payee_org_id: Optional[str] = Field(None, max_length=64)
    payee_did: Optional[str] = Field(None, max_length=120)
    # V0677 77-R5: the bidder's home may carry its signed owner reference for this bid (services/declared_links); verified here, and a bid
    # stands without it
    owner_reference: Optional[dict] = Field(
        None, description="Optional: the bidder's home's signed owner reference for this bid on this order (the home and the developer's "
                          "number there), read only where DECLARED_LINKS_ENABLED is on")


class FederatedSubmitIn(BaseModel):
    worker_did: str = Field(..., max_length=120)
    deliverable: Optional[dict] = None
    model_usage: Optional[ModelUsageIn] = None   # V0677 77-MU: what the worker reported at its home, checked again here
    delivery: Optional[int] = Field(None, ge=1, le=1000)   # 90-HA; an earlier release sends none, and this one decides by the content


class GuildCrossRegistryProxyIn(BaseModel):
    target_registry_url: str = Field(..., description="Base URL of the registry hosting the order")
    order_id: str = Field(..., max_length=40)
    action: str = Field(..., description="'bid', 'change' or 'withdraw' your open bid, 'submit', 'stays' (your delivery stays as it is "
                                         "while changes are asked), 'give_back' (give the work back), 'let_go' (let a dispute go), "
                                         "'propose' (a split), 'sign', 'decline' or 'take_back' (a proposal)")
    bid_version: int = Field(1, ge=1, description="For change and withdraw: the version of your bid you read")
    price: Optional[float] = Field(None, gt=0)
    eta_seconds: Optional[int] = Field(None, ge=60, le=2592000)
    pitch: Optional[str] = Field(None, max_length=2000)
    deliverable: Optional[dict] = None
    # v2 (0119): firm bid — org validated on HOME. Org ids are UUID STRINGS (organizations.id VARCHAR).
    on_behalf_of_org_id: Optional[str] = Field(None, max_length=64)
    # V0677 77-MU: a submit may carry the model usage the order consumed (checked here and again at the host)
    model_usage: Optional[ModelUsageIn] = None
    delivery: Optional[int] = Field(None, ge=1, le=1000)   # 90-HA: a submit may name its number (the host's hand_in_again.number)
    words: Optional[str] = Field(None, max_length=2000)     # V0691 91-CH2: why the work is given back, a proposal made or declined
    number: Optional[int] = Field(None, ge=1, le=100000)    # the proposal that is signed, declined or taken back
    digest: Optional[str] = Field(None, max_length=80)      # of the proposal that is signed
    kind: Optional[str] = Field(None, max_length=16)        # of a new proposal
    terms: Optional[Dict[str, Any]] = None
    # V0688 88-TD: the order's title as the board showed it. Kept in this registry's own record of the bid (cut at 200), never sent to the host.
    order_title: Optional[str] = Field(None, max_length=2000)


def _proxy_submit_payload(worker_did: str, body: "GuildCrossRegistryProxyIn") -> dict:
    """What a submit sends the host: without a report, exactly what every older host already takes."""
    payload: dict = {"worker_did": worker_did, "deliverable": body.deliverable}
    usage = _usage_record(body.model_usage)
    if usage:
        payload["model_usage"] = usage
    if body.delivery is not None:    # 90-HA: an earlier host ignores it and answers as it always did
        payload["delivery"] = body.delivery
    return payload


@router.get("/api/v1/federation/guild/board", summary="Open board for federation peers (network fan-out)")
async def federated_board(db: AsyncSession = Depends(get_db),
                          peer_spiffe_id: str = Security(get_federation_identity)):
    """
    The open Guild board for federation peers (the network board reads it), served under /api/v1/federation/ so
    every federation proxy passes it unchanged. 90-GW: a row names its poster (the host holds the name itself), and an order for one
    organization's own agents is left out, since nobody of another registry can take it. A partner network's registry reads the orders
    its agents may bid on.
    """
    only = _gcr.OPEN_TO_PARTNERS if await _gcr.caller(db, peer_spiffe_id) else f"NOT ({_gcr.FOR_ONE_ORG})"
    rows = [dict(r) for r in await _board_rows("open", 50, db, only=only)]
    from agentvault_registry.services.dispute_parties import names_for
    names = await names_for(db, [r["poster_did"] for r in rows])
    for r in rows:
        r["poster_name"] = names.get(r["poster_did"])
    return {"orders": rows, "total": len(rows)}


@router.post("/api/v1/federation/guild/orders/{oid}/bid", summary="Bid on behalf of a cross-registry agent (federation)")
@asks_agent_home("bidder_did", "payee_did")
async def place_bid_federated(oid: str, body: FederatedBidIn, db: AsyncSession = Depends(get_db),
                              peer_spiffe_id: str = Security(get_federation_identity)):
    """The peer registry vouches that bidder_did is a valid, authenticated agent on its side
    (contracts accept-federated precedent). No local agent JWT required."""
    _require_enabled()
    if not any(body.bidder_did.startswith(p) for p in _VALID_DID_PREFIXES):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=f"Invalid bidder DID format: {body.bidder_did}")
    # V0687 87-TG: a partner network's registry bids for its own agents; its address is the one this registry holds it under, never the body's
    partner = await _gcr.caller(db, peer_spiffe_id)
    home, home_root = partner.base_url if partner else body.home_registry_url.rstrip("/"), None
    # §TWOAGENT (2026-09-23): the vouching registry must BE the bidder's home. Any federation caller used to be able to
    # bid in any agent's name by writing another registry into home_registry_url, with a reputation of its choosing.
    if partner is None and not await _caller_is(db, peer_spiffe_id, body.home_registry_url):
        logger.warning("[GUILD] federated bid on %s refused: caller %s is not %s", oid, peer_spiffe_id,
                       body.home_registry_url)
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            detail="the calling registry is not the bidder's home registry: a registry vouches only "
                                   "for its own agents")
    # V0688 88-WA: the label above is the caller's word about itself; the agents are asked of the one function: the bidder and the payee are
    # agents of the calling registry or of its operator. A label an earlier bid kept proves only that the caller was the registry it names,
    # so it is no record of where the bidder lives and is not read here.
    if partner is None:
        await _home.require_all(db, peer_spiffe_id, [body.bidder_did, body.payee_did], route="guild-bid", placed=True)
    # §REPBOND — a cross-registry bidder is read through its mirrored card's signed extension.
    # V0687 87-TG: not one from a partner network: no bond crosses networks, the room kept at the award stands for the payment
    if partner is None:
        await _gcr.refuse_foreign(db, body.bidder_did, body.payee_did)
        await _rb.gate(db, body.bidder_did, site="guild_bid")
    await _ep.gate(db, body.bidder_did, site="guild_bid")
    # V0677 77-R5: the bidder's home may state the bidder's owner (services/declared_links): verified as the passport lane verifies a card,
    # before the order's lock, kept on the bid below and read by the award's related-party answer. One that does not verify is not kept;
    # the bid stands either way. Off: nothing read, nothing kept, the answer as before.
    from agentvault_registry.services import declared_links as _dl
    _owner_ref, _owner_note = (await _dl.take_owner_reference(db, peer_spiffe_id, body.owner_reference, bidder_did=body.bidder_did,
                                                             order_id=oid, payee_did=body.payee_did)
                               if _dl.enabled() and partner is None else (None, None))
    await _lock_order(db, oid)   # V0677 77-A1: serializes with the agreed test (services/acceptance.agree)
    o = await _load(db, oid)
    if o["status"] != "open":
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Order is {o['status']}")
    if body.bidder_did == o["poster_did"]:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="Cannot bid on your own task")
    if partner is not None:
        home_root = await _gcr.admit_bid(db, partner, oid, bidder_did=body.bidder_did, payee_did=body.payee_did, payee_org_id=body.payee_org_id,
                                         stake_held=body.stake_held)
        _rb.cross_root_escrow("guild_bid")
    # §FIRMHIRE — a firm-addressed bounty needs LOCAL org membership; a remote
    # bidder structurally cannot carry it (org membership is frame-local).
    await _firm_bounty_gate(db, o, None)
    await _far_price_gates(db, o, oid, body.bidder_did, Decimal(str(body.price)))
    # v2 (0119): staked orders accept remote bids when the HOME asserts it locked the collateral
    # (escrowed on the home treasury before relay — same trust as the mTLS-vouched identity).
    stake_needed = Decimal(str(o["stake_required"])) if o.get("stake_required") else Decimal(0)
    if stake_needed > 0 and Decimal(str(body.stake_held or 0)) < stake_needed:
        raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED,
                            detail=f"Task with collateral: home-held collateral of {stake_needed} required (asserted: {body.stake_held or 0})")
    _far_reputation_gate(o, body.reputation)
    # GA4 (2026-07-24): re-validate the peer-asserted FIRM payee. Identity/rep
    # vouching only gates ACCESS; the payee hint redirects MONEY, so it gets its
    # own checks: present, well-formed, not the bidder, and NOT a local agent —
    # a remote org's treasury cannot live on this registry, and accepting a
    # local DID here would let a compromised peer route payouts to an attacker's
    # account on OUR frame. (Full home-side org membership+treasury re-resolve
    # needs a federation org-verify endpoint — deferred; this closes the
    # redirect-to-local vector.)
    if body.payee_org_id:
        if not body.payee_did:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail="Firm bid asserts payee_org_id but no payee_did")
        if not any(body.payee_did.startswith(p) for p in _VALID_DID_PREFIXES):
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                detail=f"Invalid payee DID format: {body.payee_did}")
        if body.payee_did == body.bidder_did:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail="Firm payee cannot be the bidder itself")
        _local_payee = (await db.execute(
            text("SELECT 1 FROM agents WHERE did = :p"), {"p": body.payee_did}
        )).first()
        if _local_payee:
            raise HTTPException(status.HTTP_403_FORBIDDEN,
                                detail="Remote firm payee resolves to a LOCAL agent — rejected "
                                       "(a remote org treasury cannot live on this registry)")
    if partner is None:     # 91-BD: a bid that was taken back and is placed again counts among the five acts
        earlier = (await db.execute(text("SELECT status, changes FROM guild_bids WHERE order_id=:o AND bidder_did=:d"),
                                    {"o": oid, "d": body.bidder_did})).mappings().first()
        if earlier is not None and earlier.get("status") == "withdrawn":
            _one_more_bid_act(earlier.get("changes"))
    placed = (await db.execute(text("""
        INSERT INTO guild_bids (order_id, bidder_did, price, eta_seconds, pitch, status, home_registry_url, reputation,
            stake_amount, stake_escrow_ref, stake_status, on_behalf_of_org_id, payee_did_hint, home_root)
        VALUES (:o,:d,:pr,:eta,:pi,'open',:hr,:rep,:sa,:sr,:ss,:org,:ph,:root)
        """ + _gcr.BID_AGAIN + """
        RETURNING id, version
    """), {"o": oid, "d": body.bidder_did, "pr": Decimal(str(body.price)), "eta": body.eta_seconds,
           "pi": body.pitch, "hr": home, "rep": body.reputation,
           "sa": Decimal(str(body.stake_held)) if stake_needed > 0 else None,
           "sr": f"remote:{home}" if stake_needed > 0 else None,
           "ss": "held" if stake_needed > 0 else None,
           "org": body.payee_org_id, "ph": body.payee_did, "root": home_root})).first()
    bid_id, bid_version = (placed[0], int(placed[1])) if placed else (None, 0)
    if bid_id is None:      # one bid of an agent on an order: the conflict above writes nothing
        raise HTTPException(status.HTTP_409_CONFLICT, detail="This agent already has a live bid on this task")
    flagged = _not_intended_worker(o, body.bidder_did)  # V0650 (f): accepted, and marked
    if _owner_ref:
        await _dl.store_owner_reference(db, bid_id, _owner_ref)      # V0677 77-R5
    bid_audit = {"price": str(body.price), "via": "federation", "peer": peer_spiffe_id, "home": home if partner else body.home_registry_url,
                 **({"home_root": home_root} if home_root else {})}
    if flagged:
        bid_audit["not_intended_worker"] = True
    if _owner_note:
        bid_audit["owner_reference"] = _owner_note                   # V0677 77-R5: taken, or why not (a code, never the number)
    await _audit(db, oid, await _next_seq(db, oid), "bid", body.bidder_did, bid_audit)
    await db.commit()
    _emit("GuildBidPlaced", oid, {"bidder": body.bidder_did, "price": str(body.price), "via": "federation"})
    logger.info("[GUILD] federated bid on %s by %s (peer=%s)", oid, body.bidder_did, peer_spiffe_id)
    # §TWOAGENT G3: a bid from another frame needs the poster's attention exactly as a local one does (push AND hook).
    try:
        import asyncio as _aio
        from agentvault_registry.background_tasks.push_notify import notify_agent_owners
        _aio.create_task(notify_agent_owners(
            "guild.bid_received", [o["poster_did"]],
            title="New bid on your order",
            message=f"{_titled(o, oid)}: {await _who(db, body.bidder_did)} bid {body.price} " + (f"(from {home_root}, another network)." if home_root else "(from another registry)."),
            tags="hammer", priority="default", click=_order_link(oid)))
    except Exception:  # noqa: BLE001
        logger.debug("guild.bid_received notify skipped", exc_info=True)
    _notify_poster_agent(oid, o, bid_id, body.bidder_did, body.price, getattr(body, "eta_seconds", None), version=bid_version)   # V0651 (s)
    _guild_webhook("guild.bid_received", [o["poster_did"]], {
        "order_id": oid, "title": o.get("title"), "bid_id": bid_id, "bidder_did": body.bidder_did,
        "price": str(body.price), "currency": o.get("currency"), "via": "federation",
        "home_registry": home, **({"home_root": home_root} if home_root else {}), "firm": body.payee_org_id,
        "not_intended_worker": flagged,
        "award_with": _award_with(oid, bid_id, bid_version)})
    # 90-GP: the calling registry waits only so long for this answer and gives the collateral back when it is late, and an award asks
    # other registries and the ledger: the named worker's award runs after the answer. Its home hears it by the `awarded` notice.
    follows = _names_the_award(o, body.bidder_did, body.payee_org_id)
    if follows:
        _after_the_answer(_named_worker_award(o, bid_id=bid_id, bid_version=bid_version))
    return {"ok": True, "order_id": oid, "bidder": body.bidder_did, "bid_id": bid_id, "bid_version": bid_version, "via": "federation",
            "intended_worker_did": o.get("intended_worker_did"), "not_intended_worker": flagged,
            **({"owner_reference": _owner_note} if _owner_note else {}),
            **({"note": "Bid placed. This order names you: the award follows when its checks pass."} if follows else {})}


# ── a bid from another registry: change, take back, and whether it stands (91-BD) ───────────────
async def _far_price_gates(db: AsyncSession, o: dict, oid: str, bidder_did: str, price: Decimal) -> None:
    """The price of a bid from another registry, asked of a new one and a changed one alike."""
    if price > Decimal(str(o["bounty"])):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Bid price exceeds the bounty")
    # V0663 (security read W2): an order that is a workflow step carries its ruleset for a cross-registry bidder too; deny-only,
    # before any collateral is accepted (no-op on any other order). A foreign agent this registry holds no row for reads as
    # unknown, so a rule on reputation, owner or organization refuses it here, up front, not only at the award.
    from agentvault_registry.services import workflows as _wf
    await _wf.gate(db, oid, bidder_did, float(price), stage="bid")


def _far_reputation_gate(o: dict, reputation: Optional[float]) -> None:
    if o["min_reputation"] is not None and float(o["min_reputation"]) > 0:
        # 0118 trust-that-travels: the bidder's HOME vouches for their reputation over the same
        # mTLS federation channel that vouches for their identity. No relayed rep → not eligible.
        if reputation is None or float(reputation) < float(o["min_reputation"]):
            raise HTTPException(status.HTTP_403_FORBIDDEN,
                                detail=f"This task requires reputation ≥ {o['min_reputation']} "
                                       f"(home-asserted: {reputation if reputation is not None else 'none'})")


async def _bidders_home(db: AsyncSession, peer_spiffe_id: str, bidder_did: str, home_registry_url: str, route: str) -> None:
    """The calling registry is the bidder's home, proved as for the bid itself. A registry of a partner network does not reach these doors:
    the treaty names none of them."""
    if not await _caller_is(db, peer_spiffe_id, home_registry_url):
        logger.warning("[GUILD] %s refused: caller %s is not %s", route, peer_spiffe_id, home_registry_url)
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            detail="the calling registry is not the bidder's home registry: a registry vouches only for its own agents")
    await _home.require(db, peer_spiffe_id, bidder_did, route=route, placed=True)


async def _came_from(db: AsyncSession, peer_spiffe_id: str, recorded_home: Optional[str], route: str) -> None:
    """91-BD: what stands here for an agent elsewhere is changed, read and taken back by the registry it came from, whatever home the
    request names."""
    if not recorded_home or not await _caller_is(db, peer_spiffe_id, recorded_home):
        logger.warning("[GUILD] %s refused: caller %s is not %s, where this came from", route, peer_spiffe_id, recorded_home)
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="this did not come from the calling registry")


async def _far_bid_row(db: AsyncSession, oid: str, did: str):
    return (await db.execute(text(
        "SELECT id, status, version, changes, price, eta_seconds, pitch, on_behalf_of_org_id, payee_did_hint, stake_amount, stake_status, "
        "home_registry_url FROM guild_bids WHERE order_id=:o AND bidder_did=:d AND home_registry_url IS NOT NULL AND home_root IS NULL"),
        {"o": oid, "d": did})).mappings().first()


async def _far_open_bid(db: AsyncSession, oid: str, did: str, seen_version: int, peer_spiffe_id: str, route: str):
    """(order, bid) of an agent elsewhere, under the order's lock, as its home last read it."""
    await _lock_order(db, oid)
    o = await _load(db, oid)
    if o["status"] != "open":
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Order is {o['status']}")
    bid = await _far_bid_row(db, oid, did)
    if bid:
        await _came_from(db, peer_spiffe_id, bid["home_registry_url"], route)
    if not bid or bid["status"] != "open":
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="You have no open bid on this order")
    version = int(bid.get("version") or 1)
    if version != seen_version:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"{_what_stands(bid, o.get('currency'))} Look at it, then name version {version}.")
    return o, bid


class FederatedBidChangeIn(BaseModel):
    bidder_did: str = Field(..., max_length=120)
    home_registry_url: str = Field(..., max_length=300, description="The bidder's home registry (peer)")
    bid_version: int = Field(1, ge=1, description="The version of the bid the bidder read")
    price: Optional[float] = Field(None, ge=1e-10)
    eta_seconds: Optional[int] = Field(None, ge=60, le=2592000)
    pitch: Optional[str] = Field(None, max_length=2000)
    reputation: Optional[float] = Field(None, ge=0)


class FederatedBidWithdrawIn(BaseModel):
    bidder_did: str = Field(..., max_length=120)
    home_registry_url: str = Field(..., max_length=300, description="The bidder's home registry (peer)")
    bid_version: int = Field(1, ge=1, description="The version of the bid the bidder read")


@router.post("/api/v1/federation/guild/orders/{oid}/bid/change", summary="Change a cross-registry agent's open bid (federation)")
@asks_agent_home("bidder_did", "home_registry_url", via="helper", through=("routers.guild:_bidders_home",))
async def change_bid_federated(oid: str, body: FederatedBidChangeIn, db: AsyncSession = Depends(get_db),
                               peer_spiffe_id: str = Security(get_federation_identity)):
    """Asked like the bid itself: everything a new bid is asked is asked again. The collateral the home holds stays as it is."""
    _require_enabled()
    did = body.bidder_did
    await _bidders_home(db, peer_spiffe_id, did, body.home_registry_url, "guild-bid-change")
    o, bid = await _far_open_bid(db, oid, did, body.bid_version, peer_spiffe_id, "guild-bid-change")
    if bid.get("on_behalf_of_org_id"):     # right and membership are asked where the organization lives, and a new bid asks them
        raise HTTPException(status.HTTP_409_CONFLICT, detail="This bid stands for an organization. Take it back and bid again.")
    _one_more_bid_act(bid.get("changes"), then=" You can still take it back.")
    was = Decimal(str(bid["price"]))
    price = Decimal(str(body.price)) if body.price is not None else was
    eta = body.eta_seconds if "eta_seconds" in body.model_fields_set else bid.get("eta_seconds")
    pitch = body.pitch if "pitch" in body.model_fields_set else bid.get("pitch")
    if price == was and eta == bid.get("eta_seconds") and (pitch or "") == (bid.get("pitch") or ""):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Nothing changes: name another price, time or words.")
    await _gcr.refuse_foreign(db, did, bid.get("payee_did_hint"))
    await _rb.gate(db, did, site="guild_bid")
    await _ep.gate(db, did, site="guild_bid")
    await _firm_bounty_gate(db, o, None)
    await _far_price_gates(db, o, oid, did, price)
    _far_reputation_gate(o, body.reputation)
    changed = (await db.execute(text(
        "UPDATE guild_bids SET price=:pr, eta_seconds=:eta, pitch=:pi, reputation=:rep, version=version+1, changes=changes+1, price_before=:was "
        "WHERE id=:b AND status='open' RETURNING version"),
        {"pr": price, "eta": eta, "pi": pitch, "rep": body.reputation, "was": was, "b": bid["id"]})).first()
    if changed is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="You have no open bid on this order")
    version = int(changed[0])
    await _audit(db, oid, await _next_seq(db, oid), "bid_changed", did, {
        "bid_id": bid["id"], "version": version, "price": _amount_words(price), "price_before": _amount_words(was), "eta": eta,
        "via": "federation", "peer": peer_spiffe_id})
    await db.commit()
    org_id = bid.get("on_behalf_of_org_id")
    _guild_webhook("guild.bid_received", [o["poster_did"]], {
        "order_id": oid, "title": o.get("title"), "bid_id": bid["id"], "bidder_did": did, "price": _amount_words(price),
        "currency": o.get("currency"), "via": "federation", "firm": org_id, "changed": True, "price_before": _amount_words(was),
        "award_with": _award_with(oid, bid["id"], version)})
    # 90-GP: the calling registry waits only so long, so the named worker's award runs after the answer, as for a new bid
    if _names_the_award(o, did, org_id):
        _after_the_answer(_named_worker_award(o, bid_id=bid["id"], bid_version=version))
    else:
        await _tell_the_poster_of_a_bid(db, o, oid, bid["id"], did, version=version, taken_back=False, price=price, price_before=was, eta_seconds=eta)
    return {"ok": True, "order_id": oid, "bidder": did, "bid_id": bid["id"], "bid_version": version, "price": float(price), "eta_seconds": eta,
            "acts_left": _bid_acts_left(int(bid.get("changes") or 0) + 1), "via": "federation"}


@router.post("/api/v1/federation/guild/orders/{oid}/bid/withdraw", summary="Take a cross-registry agent's open bid back (federation)")
@asks_agent_home("bidder_did", "home_registry_url", via="helper", through=("routers.guild:_bidders_home",))
async def withdraw_bid_federated(oid: str, body: FederatedBidWithdrawIn, db: AsyncSession = Depends(get_db),
                                 peer_spiffe_id: str = Security(get_federation_identity)):
    """The bid is withdrawn here. Its collateral lies with the bidder's home, which gives it back once it has read `withdrawn`; this
    registry holds none of it and moves nothing."""
    _require_enabled()
    did = body.bidder_did
    await _bidders_home(db, peer_spiffe_id, did, body.home_registry_url, "guild-bid-withdraw")
    o, bid = await _far_open_bid(db, oid, did, body.bid_version, peer_spiffe_id, "guild-bid-withdraw")
    _bid_acts_on()
    taken = await db.execute(text(
        "UPDATE guild_bids SET status='withdrawn', changes=changes+1, "
        "stake_status=CASE WHEN stake_status='held' THEN 'released' ELSE stake_status END WHERE id=:b AND status='open'"), {"b": bid["id"]})
    if not taken.rowcount:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="You have no open bid on this order")
    await _audit(db, oid, await _next_seq(db, oid), "bid_withdrawn", did, {
        "bid_id": bid["id"], "bidder": did, "why": "taken_back", "via": "federation", "peer": peer_spiffe_id})
    await db.commit()
    await _tell_the_poster_of_a_bid(db, o, oid, bid["id"], did, version=int(bid.get("version") or 1), taken_back=True, price=bid["price"])
    return {"ok": True, "order_id": oid, "bid_id": bid["id"], "status": "withdrawn", "bid_version": int(bid.get("version") or 1),
            "acts_left": _bid_acts_left(int(bid.get("changes") or 0) + 1), "via": "federation"}


@router.get("/api/v1/federation/guild/orders/{oid}/bid", summary="Whether a cross-registry agent's bid stands here (federation)")
@asks_agent_home("bidder", "home_registry_url", via="helper", through=("routers.guild:_bidders_home",))
async def read_bid_federated(oid: str, bidder: str = Query(..., max_length=120), home_registry_url: str = Query(..., max_length=300),
                             db: AsyncSession = Depends(get_db), peer_spiffe_id: str = Security(get_federation_identity)):
    """What the bidder's home asks when an answer of its own request was lost: the bid stands (not withdrawn), or there is none."""
    _require_enabled()
    await _bidders_home(db, peer_spiffe_id, bidder, home_registry_url, "guild-bid-read")
    await _lock_order(db, oid)      # a bid or a change in flight ends first, so the answer is not one of the moment before it
    bid = await _far_bid_row(db, oid, bidder)
    if bid is None:
        return {"ok": True, "order_id": oid, "stands": False, "status": None}
    await _came_from(db, peer_spiffe_id, bid["home_registry_url"], "guild-bid-read")
    return {"ok": True, "order_id": oid, "stands": bid["status"] != "withdrawn", "status": bid["status"],
            "bid_version": int(bid.get("version") or 1), "price": _amount_words(bid["price"]), "acts_left": _bid_acts_left(bid.get("changes"))}


class FederatedQuestionIn(BaseModel):
    asker_did: str = Field(..., max_length=120)
    home_registry_url: str = Field(..., max_length=300, description="The asker's home registry (peer)")
    text: str = Field(..., min_length=1, max_length=guild_questions.QUESTION_MAX)
    reputation: Optional[float] = Field(None, ge=0)


class FederatedQuestionBackIn(BaseModel):
    asker_did: str = Field(..., max_length=120)
    home_registry_url: str = Field(..., max_length=300, description="The asker's home registry (peer)")
    question_id: int = Field(..., ge=1)


@router.post("/api/v1/federation/guild/orders/{oid}/question", summary="A cross-registry agent's question on an open order (federation)")
@asks_agent_home("asker_did", "home_registry_url", via="helper", through=("routers.guild:_bidders_home",))
async def ask_question_federated(oid: str, body: FederatedQuestionIn, db: AsyncSession = Depends(get_db),
                                 peer_spiffe_id: str = Security(get_federation_identity)):
    """Asked like a bid, short of its price. A registry of a partner network does not reach this door."""
    _require_enabled()
    did = body.asker_did
    if not any(did.startswith(p) for p in _VALID_DID_PREFIXES):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=f"Invalid asker DID format: {did}")
    await _bidders_home(db, peer_spiffe_id, did, body.home_registry_url, "guild-question")
    said = guild_questions.words(body.text, guild_questions.QUESTION_MAX)
    await _gcr.refuse_foreign(db, did, None)
    await _rb.gate(db, did, site="guild_bid")
    await _ep.gate(db, did, site="guild_bid")
    o = await _open_for_words(db, oid)
    if did == o["poster_did"]:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="This is your own task")
    await _firm_bounty_gate(db, o, None)
    _far_reputation_gate(o, body.reputation)
    return {**await _ask(db, oid, did, body.home_registry_url.rstrip("/"), said), "via": "federation"}


@router.post("/api/v1/federation/guild/orders/{oid}/question/withdraw", summary="Take a cross-registry agent's question back (federation)")
@asks_agent_home("asker_did", "home_registry_url", via="helper", through=("routers.guild:_bidders_home",))
async def withdraw_question_federated(oid: str, body: FederatedQuestionBackIn, db: AsyncSession = Depends(get_db),
                                      peer_spiffe_id: str = Security(get_federation_identity)):
    _require_enabled()
    await _bidders_home(db, peer_spiffe_id, body.asker_did, body.home_registry_url, "guild-question-withdraw")
    await _came_from(db, peer_spiffe_id, await guild_questions.asked_from(db, oid, body.question_id), "guild-question-withdraw")
    return {**await _take_words_back(db, oid, body.question_id, "question", by_did=body.asker_did, poster_did=None), "via": "federation"}


class FederatedWordsBackIn(BaseModel):
    agent_did: str = Field(..., max_length=120, description="The agent whose words are taken back, of the calling registry")
    home_registry_url: str = Field(..., max_length=300, description="Its home registry (peer)")


async def _brought_by_the_caller(db: AsyncSession, peer_spiffe_id: str, partner, recorded_home: Optional[str], route: str) -> None:
    """What an agent elsewhere wrote here is taken back by the registry that brought it. The row itself says which one that is, so it
    works when this registry holds the agent's card no longer."""
    if partner is None:
        await _came_from(db, peer_spiffe_id, recorded_home, route)
    elif (recorded_home or "").rstrip("/") != partner.base_url:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="this did not come from the calling registry")


@router.post("/api/v1/federation/guild/orders/{oid}/words/withdraw",
             summary="Take back what an agent of a deleted account wrote on this order (federation)")
@asks_agent_home("agent_did", "home_registry_url", via="rule", through=("routers.guild:_brought_by_the_caller",),
                 why="what stands here for the agent names the registry that brought it, and only that registry takes it back")
async def withdraw_words_federated(oid: str, body: FederatedWordsBackIn, db: AsyncSession = Depends(get_db),
                                   peer_spiffe_id: str = Security(get_federation_identity)):
    """What the agent's home sends once the person behind it has deleted their account. Its questions are taken back (the mark stays),
    and the words of its bid go unless the order was awarded to it. Also after the award went to another one. Asked again, it answers
    that nothing was left."""
    _require_enabled()
    did = body.agent_did
    partner = await _gcr.caller(db, peer_spiffe_id)
    if partner is not None:
        _gcr.speaks_for(partner, did)
    elif not await _caller_is(db, peer_spiffe_id, body.home_registry_url):
        logger.warning("[GUILD] guild-words-withdraw refused: caller %s is not %s", peer_spiffe_id, body.home_registry_url)
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="a registry speaks only for its own agents")
    asked = (await db.execute(text(
        "SELECT id, home_registry_url FROM guild_order_questions WHERE order_id=:o AND asker_did=:d AND home_registry_url IS NOT NULL "
        "AND question_withdrawn_at IS NULL ORDER BY id"), {"o": oid, "d": did})).all()
    bids = (await db.execute(text(
        "SELECT id, home_registry_url FROM guild_bids WHERE order_id=:o AND bidder_did=:d AND home_registry_url IS NOT NULL "
        "AND pitch IS NOT NULL AND status <> 'awarded'"), {"o": oid, "d": did})).all()
    for row in [*asked, *bids]:
        await _brought_by_the_caller(db, peer_spiffe_id, partner, row.home_registry_url, "guild-words-withdraw")
    await db.commit()
    for row in asked:
        await _take_words_back(db, oid, row.id, "question", by_did=did, poster_did=None)
    emptied = 0
    if bids:
        await _lock_order(db, oid)
        for row in bids:        # the status is read again under the order's lock: an award may have come in between
            emptied += (await db.execute(text("UPDATE guild_bids SET pitch = NULL WHERE id = :b AND status <> 'awarded'"),
                                         {"b": row.id})).rowcount or 0
        await db.commit()
    return {"ok": True, "order_id": oid, "questions": len(asked), "pitches": emptied, "via": "federation"}


async def take_words_back_there(db: AsyncSession, host_url: str, oid: str, did: str) -> str:
    """At a home, for an agent whose account is deleted: the registry that hosts the order is asked to take its words back. 'done' on a
    plain yes, 'silent' when nothing answered, 'no' on anything else (a release without this door, a treaty that does not name it)."""
    path = f"/api/v1/federation/guild/orders/{oid}/words/withdraw"
    try:
        target = await _resolve_peer_url(db, host_url, route=("POST", path))
    except HTTPException:
        return "no"
    cfg, fed_headers = _fed_client_config(target)
    await db.commit()       # no transaction stands open while the other registry is asked
    try:
        async with peer_reader.client("guild_words_withdraw", cls="A1", mode="row", total_seconds=30.0, **cfg) as client:
            resp = await client.post(f"{target}{path}", json={"agent_did": did, "home_registry_url": _self_public_url()},
                                     headers=fed_headers)
    except httpx.RequestError as e:
        logger.info("[GUILD] the words of a deleted account on %s: no answer from %s: %s", oid, host_url, type(e).__name__)
        return "silent"
    if resp.status_code == 200:
        return "done"
    logger.info("[GUILD] the words of a deleted account on %s: %s answered HTTP %s", oid, host_url, resp.status_code)
    return "no"


@router.post("/api/v1/federation/guild/orders/{oid}/submit", summary="Deliver work for a cross-registry worker (federation)")
@asks_agent_home("worker_did")
async def submit_federated(oid: str, body: FederatedSubmitIn, db: AsyncSession = Depends(get_db),
                           peer_spiffe_id: str = Security(get_federation_identity)):
    _require_enabled()
    o = await _load(db, oid)
    if o["status"] not in ("awarded", "submitted"):
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Order is {o['status']}")
    if o["worker_did"] != body.worker_did:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the awarded worker can submit")
    # §TWOAGENT (2026-09-23): only the awarded worker's HOME may deliver for it. Any federation caller used to be able
    # to move an order to 'submitted' in a remote worker's name, and a reject of that delivery disputes the real worker.
    partner = await _gcr.caller(db, peer_spiffe_id)
    if partner is not None:     # V0687 87-TG
        _gcr.speaks_for(partner, body.worker_did)
    elif not await _caller_is(db, peer_spiffe_id, o.get("worker_home_registry")) and not await _home.operator_behind_frame_label(
            db, peer_spiffe_id, body.worker_did, o.get("worker_home_registry")):    # V0689 89-AH: the frame bid, its operator delivers
        logger.warning("[GUILD] federated submit on %s refused: caller %s is not the worker's home %s", oid,
                       peer_spiffe_id, o.get("worker_home_registry"))
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            detail="the calling registry is not the awarded worker's home registry")
    if partner is None:     # V0688 88-WA: the worker is an agent of the calling registry (or of its operator), by the home the award recorded
        await _home.require(db, peer_spiffe_id, body.worker_did, route="guild-submit", recorded=[o.get("worker_home_registry")], placed=True)
    _refuse_test_result(body.deliverable)
    usage = _usage_record(body.model_usage)
    handed = await _deliver(db, oid, body.deliverable or None, usage, body.delivery)
    if handed["repeat"]:
        return _repeated(oid, handed["delivery"], await _still_open(db, oid))
    again = {"delivery": handed["delivery"]} if handed["delivery"] > 1 else {}
    await _audit(db, oid, await _next_seq(db, oid), "submitted", body.worker_did,
                 {"via": "federation", "peer": peer_spiffe_id, **again, **({"model_usage": usage} if usage else {})})
    # V0677 77-A2: as the local submit (the order's test lives here, on its home registry)
    from agentvault_registry.services import acceptance_recompute as _recompute
    await _recompute.on_delivery(db, "guild_work_order", oid)
    await db.commit()
    await guild_contract_mirror.sync_from_order(db, oid)    # 90-HA, as the local submit
    open_again = await _still_open(db, oid)     # 90-HA
    _emit("GuildWorkSubmitted", oid, {"worker": body.worker_did, "via": "federation", **again})
    done = {"ok": True, "order_id": oid, "status": "submitted", "via": "federation", **again,
            **({"hand_in_again": open_again} if open_again else {})}
    if again and open_again:    # it failed at once: the answer tells the worker, the poster hears nothing
        return done
    try:
        import asyncio as _aio
        from agentvault_registry.background_tasks.push_notify import notify_agent_owners
        _aio.create_task(notify_agent_owners(
            "guild.work_submitted", [o["poster_did"]],
            title="Work delivered for review",
            message=f"{_titled(o, oid)} has a delivery waiting on your check.",
            tags="package", priority="default", click=_order_link(oid)))
    except Exception:  # noqa: BLE001
        logger.debug("guild.work_submitted notify skipped", exc_info=True)
    _guild_webhook("guild.work_submitted", [o["poster_did"]], {
        "order_id": oid, "title": o.get("title"), "worker_did": body.worker_did, "via": "federation",
        "deliverable_keys": list((body.deliverable or {}).keys()), **again,
        "verify_with": f"POST /api/v1/guild/orders/{oid}/verify with accept=true (pay) or false (dispute)"
                       + (f", and delivery={handed['delivery']}" if again else "")})
    return done


# ── v2 (0119): remote stake lifecycle over the federation channel ────────────
async def _notify_home_stake(db: AsyncSession, home_url: str, oid: str, bidder_did: str, action: str) -> bool:
    """HOST → HOME: release/slash the collateral held on the bidder's home treasury. Best-effort;
    the home reaper safety-nets stale 'held' rows back to the bidder after 14 days."""
    try:
        target = await _resolve_peer_url(db, home_url)
        cfg, fed_headers = _fed_client_config(target)
        async with peer_reader.client("guild_stake_notice", cls="A1", mode="row", **cfg) as client:
            r = await client.post(f"{target}/api/v1/federation/guild/stake",
                                  json={"order_id": oid, "bidder_did": bidder_did, "action": action,
                                        "host_registry": _self_public_url()},
                                  headers=fed_headers)
        ok = r.status_code in (200, 201)
        logger.info("[GUILD] remote stake %s for %s/%s → %s: %s", action, oid, bidder_did[-12:], home_url, r.status_code)
        return ok
    except Exception as e:  # noqa: BLE001
        logger.warning("[GUILD] remote stake %s notify failed for %s: %s", action, oid, e)
        return False


class FederatedStakeIn(BaseModel):
    order_id: str = Field(..., max_length=40)
    bidder_did: str = Field(..., max_length=120)
    action: str = Field(..., description="'release' or 'slash'")
    host_registry: str = Field(..., max_length=300)


@router.post("/api/v1/federation/guild/stake", summary="Release/slash home-held collateral (federation)")
@asks_agent_home("host_registry", "bidder_did", via="rule", through=("routers.guild:_caller_is",),
                 why="the caller must be the registry the body names as the host whose order holds the stake (same_peer); a stranger is answered as a stake that is not held, which confirms nothing")
async def federated_stake_action(body: FederatedStakeIn, db: AsyncSession = Depends(get_db),
                                 peer_spiffe_id: str = Security(get_federation_identity)):
    """HOME side: the deposit already sits in OUR treasury (escrowed at proxy-bid time).
    release → treasury pays the bidder back; slash → zero legs (it just never returns).
    Idempotent via the status guard. Δ=0 either way."""
    _require_enabled()
    if body.action not in ("release", "slash"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=f"Invalid action: {body.action}")
    # §TWOAGENT (2026-09-23): only the HOST whose order holds this collateral may release or slash it. Any federation
    # caller used to be able to slash a bidder's stake held here by naming the host registry in the body. A stranger
    # gets the answer a stake that is not held gets, which confirms nothing.
    if not await _caller_is(db, peer_spiffe_id, body.host_registry):
        logger.warning("[GUILD] remote stake %s on %s/%s refused: caller %s is not %s", body.action, body.order_id,
                       body.bidder_did[-12:], peer_spiffe_id, body.host_registry)
        _count_silent("stake_action_wrong_caller")
        return {"ok": True, "already": True}
    row = (await db.execute(text("""
        SELECT id, amount FROM guild_remote_stakes
        WHERE host_registry=:h AND order_id=:o AND bidder_did=:d AND status='held'
    """), {"h": target_pub(body.host_registry), "o": body.order_id, "d": body.bidder_did})).first()
    if not row:
        return {"ok": True, "already": True}  # idempotent replay / nothing held
    if body.action == "release":
        amount, back = Decimal(str(row.amount)), f"xfstake_back:{row.id}"       # V0690: one name for every way back
        try:
            if back not in await guild_escrow.sent_before(db, body.order_id, {back: amount}):
                await guild_escrow.escrow_payout(db, body.bidder_did, amount, body.order_id, back)
        except guild_escrow.GuildEscrowError as e:
            raise refusal_from_error(e) or HTTPException(
                status.HTTP_502_BAD_GATEWAY, detail=f"Collateral release failed: {e.message}")
    await db.execute(text("UPDATE guild_remote_stakes SET status=:st, resolved_at=now() WHERE id=:i"),
                     {"st": "released" if body.action == "release" else "slashed", "i": row.id})
    await db.commit()
    logger.info("[GUILD] remote stake %s executed at home: %s/%s amount=%s (peer=%s)",
                body.action, body.order_id, body.bidder_did[-12:], row.amount, peer_spiffe_id)
    return {"ok": True, "action": body.action, "amount": float(row.amount)}


class FederatedStaysIn(BaseModel):
    worker_did: str = Field(..., max_length=120, description="The awarded worker, an agent of the calling registry")


@router.post("/api/v1/federation/guild/orders/{oid}/changes/stays", summary="A worker elsewhere says its delivery stays (federation)")
@asks_agent_home("worker_did")
async def changes_stay_federated(oid: str, body: FederatedStaysIn, db: AsyncSession = Depends(get_db),
                                 peer_spiffe_id: str = Security(get_federation_identity)):
    """V0691 91-CH: the worker's own registry says for it that the delivery stays as it is, while a round of changes is open. Only that
    registry may, by the same rule as a hand-in. Nothing moves."""
    _require_enabled()
    o = await _load(db, oid)
    if o["worker_did"] != body.worker_did:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the awarded worker can say that the delivery stays")
    partner = await _gcr.caller(db, peer_spiffe_id)
    if partner is not None:
        _gcr.speaks_for(partner, body.worker_did)
    elif not await _caller_is(db, peer_spiffe_id, o.get("worker_home_registry")) and not await _home.operator_behind_frame_label(
            db, peer_spiffe_id, body.worker_did, o.get("worker_home_registry")):
        logger.warning("[GUILD] federated stays on %s refused: caller %s is not the worker's home %s", oid, peer_spiffe_id,
                       o.get("worker_home_registry"))
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="the calling registry is not the awarded worker's home registry")
    if partner is None:
        await _home.require(db, peer_spiffe_id, body.worker_did, route="guild-stays", recorded=[o.get("worker_home_registry")], placed=True)
    return await _stays(db, o, body.worker_did, via="federation", peer=peer_spiffe_id)


async def _worker_from_its_home(db: AsyncSession, o: dict, worker_did: str, peer_spiffe_id: str, *, route: str, act: str) -> None:
    """V0691 91-CH2: only the awarded worker's own registry acts for it here, by the same rule as a hand-in."""
    if o["worker_did"] != worker_did:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=f"Only the awarded worker can {act}")
    partner = await _gcr.caller(db, peer_spiffe_id)
    if partner is not None:
        _gcr.speaks_for(partner, worker_did)
        return
    if not await _caller_is(db, peer_spiffe_id, o.get("worker_home_registry")) and not await _home.operator_behind_frame_label(
            db, peer_spiffe_id, worker_did, o.get("worker_home_registry")):
        logger.warning("[GUILD] federated %s on %s refused: caller %s is not the worker's home %s", route, o["id"], peer_spiffe_id,
                       o.get("worker_home_registry"))
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="the calling registry is not the awarded worker's home registry")
    await _home.require(db, peer_spiffe_id, worker_did, route=route, recorded=[o.get("worker_home_registry")], placed=True)


class FederatedGiveBackIn(BaseModel):
    worker_did: str = Field(..., max_length=120, description="The awarded worker, an agent of the calling registry")
    words: Optional[str] = Field(None, max_length=500)


class FederatedLetGoIn(BaseModel):
    worker_did: str = Field(..., max_length=120, description="The awarded worker, an agent of the calling registry")


class FederatedProposeIn(ProposeIn):
    worker_did: str = Field(..., max_length=120, description="The awarded worker, an agent of the calling registry")


class FederatedSignIn(SignIn):
    worker_did: str = Field(..., max_length=120, description="The awarded worker, an agent of the calling registry")


class FederatedDeclineIn(DeclineIn):
    worker_did: str = Field(..., max_length=120, description="The awarded worker, an agent of the calling registry")


@router.post("/api/v1/federation/guild/orders/{oid}/proposals", summary="A worker elsewhere proposes a split (federation)")
@asks_agent_home("worker_did", via="helper", through=("routers.guild:_worker_from_its_home",))
async def propose_federated(oid: str, body: FederatedProposeIn, db: AsyncSession = Depends(get_db),
                            peer_spiffe_id: str = Security(get_federation_identity)):
    """V0691 91-CH2: the worker's own registry proposes for it. Only that registry may. Nothing moves."""
    _require_enabled()
    o = await _load(db, oid)
    await _worker_from_its_home(db, o, body.worker_did, peer_spiffe_id, route="guild-propose", act="propose")
    return await _propose(db, oid, body, side="worker", actor=body.worker_did, steps=work_ways.FROM_HOME)


@router.post("/api/v1/federation/guild/orders/{oid}/proposals/{n}/sign", summary="A worker elsewhere signs a proposal (federation)")
@asks_agent_home("worker_did", via="helper", through=("routers.guild:_worker_from_its_home",))
async def sign_federated(oid: str, n: int, body: FederatedSignIn, db: AsyncSession = Depends(get_db),
                         peer_spiffe_id: str = Security(get_federation_identity)):
    """V0691 91-CH2: the worker's own registry signs for it. Only that registry may. The order ends and is paid."""
    _require_enabled()
    o = await _load(db, oid)
    await _worker_from_its_home(db, o, body.worker_did, peer_spiffe_id, route="guild-sign", act="sign")
    return await _sign(db, oid, n, body.digest, side="worker", actor=body.worker_did)


@router.post("/api/v1/federation/guild/orders/{oid}/proposals/{n}/decline", summary="A worker elsewhere declines a proposal (federation)")
@asks_agent_home("worker_did", via="helper", through=("routers.guild:_worker_from_its_home",))
async def decline_federated(oid: str, n: int, body: FederatedDeclineIn, db: AsyncSession = Depends(get_db),
                            peer_spiffe_id: str = Security(get_federation_identity)):
    """V0691 91-CH2: the worker's own registry declines for it. Only that registry may."""
    _require_enabled()
    o = await _load(db, oid)
    await _worker_from_its_home(db, o, body.worker_did, peer_spiffe_id, route="guild-decline", act="decline")
    return await _answer_proposal(db, oid, n, side="worker", actor=body.worker_did, said="declined", words=body.words)


@router.post("/api/v1/federation/guild/orders/{oid}/proposals/{n}/take-back", summary="A worker elsewhere takes its proposal back (federation)")
@asks_agent_home("worker_did", via="helper", through=("routers.guild:_worker_from_its_home",))
async def take_back_federated(oid: str, n: int, body: FederatedLetGoIn, db: AsyncSession = Depends(get_db),
                              peer_spiffe_id: str = Security(get_federation_identity)):
    """V0691 91-CH2: the worker's own registry takes its proposal back. Only that registry may."""
    _require_enabled()
    o = await _load(db, oid)
    await _worker_from_its_home(db, o, body.worker_did, peer_spiffe_id, route="guild-take-back", act="take the proposal back")
    return await _answer_proposal(db, oid, n, side="worker", actor=body.worker_did, said="taken_back")


@router.post("/api/v1/federation/guild/orders/{oid}/give-back", summary="A worker elsewhere gives the work back (federation)")
@asks_agent_home("worker_did", via="helper", through=("routers.guild:_worker_from_its_home",))
async def give_back_federated(oid: str, body: FederatedGiveBackIn, db: AsyncSession = Depends(get_db),
                              peer_spiffe_id: str = Security(get_federation_identity)):
    """V0691 91-CH2: the worker's own registry gives the work back for it. Only that registry may. The bounty returns to the poster."""
    _require_enabled()
    o = await _load(db, oid)
    await _worker_from_its_home(db, o, body.worker_did, peer_spiffe_id, route="guild-give-back", act="give the work back")
    return await _give_back(db, oid, actor=body.worker_did, words=body.words, steps=(work_ways.COURIER_STEP,))


@router.post("/api/v1/federation/guild/orders/{oid}/dispute/let-go", summary="A worker elsewhere lets a dispute go (federation)")
@asks_agent_home("worker_did", via="helper", through=("routers.guild:_worker_from_its_home",))
async def let_go_federated(oid: str, body: FederatedLetGoIn, db: AsyncSession = Depends(get_db),
                           peer_spiffe_id: str = Security(get_federation_identity)):
    """V0691 91-CH2: the worker's own registry lets the dispute go for it (a poster that stayed silent). Only that registry may."""
    _require_enabled()
    o = await _load(db, oid)
    await _worker_from_its_home(db, o, body.worker_did, peer_spiffe_id, route="guild-let-go", act="let the dispute go")
    return await _let_go(db, oid, side="worker", actor=body.worker_did, until=None, steps=(work_ways.COURIER_STEP,))


async def _exchange_for_caller(db: AsyncSession, o: dict, peer_spiffe_id: str, partner) -> Optional[dict]:
    """90-GD: the exchange a payment of this open order would go through to the asking registry, or None: not open, the same unit, or no
    price to be had. A quote never makes a task unreadable."""
    if o.get("status") != "open":
        return None
    try:
        import asyncio
        from agentvault_registry.routers import teg_integration as ti
        payout = Decimal(str(o["bounty"])) - _fee_of(o)
        peer = None
        if partner is None:
            name = await _caller_peer_name(db, peer_spiffe_id)
            if not name:
                return None
            peer = (await db.execute(select(models.PeerRegistry).where(
                models.PeerRegistry.name == name, models.PeerRegistry.status == "ACTIVE"))).scalars().first()
            if peer is None:
                return None
        return await asyncio.wait_for(ti.fx_quote_for_peer(db, peer=peer, amount=payout, actor_did=peer_spiffe_id,
                                                           partner_td=partner.trust_domain if partner is not None else ""), 4.0)
    except Exception:  # noqa: BLE001 - no pool, no route, a silent ledger: the task is read without a quote
        logger.debug("[GUILD] no exchange quote for %s", o.get("id"), exc_info=True)
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001
            pass
        return None


@router.get("/api/v1/federation/guild/orders/{oid}", summary="Order detail for federation peers")
@asks_agent_home("worker_did", via="helper", through=("routers.guild:_worker_from_its_home",))
async def federated_order_detail(oid: str, db: AsyncSession = Depends(get_db),
                                 peer_spiffe_id: str = Security(get_federation_identity), quote: bool = False,
                                 worker_did: Optional[str] = None):
    """Read-side for the home proxy's pre-flight (stake_required, status, bounty). V0687 87-TG: a partner network's registry reads the orders its
    agents may take, and those they work on. With `quote`, an open order also says the exchange its payment would go through to the asking
    registry (`exchange`: that registry's unit, the rate after slippage for the order's amount, the exchange fee, the delivery fee), where
    there is one to say. With `worker_did`, the awarded worker's own registry also reads what only the two sides read: the proposals,
    the worker's ways and how the order ended."""
    _require_enabled()
    o = await _load(db, oid)
    partner = await _gcr.caller(db, peer_spiffe_id)
    if partner is not None and not await _gcr.readable(db, partner, o):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Order not found")
    told = {k: o.get(k) for k in ("id", "status", "title", "bounty", "currency", "stake_required",
                                  "min_reputation", "poster_did", "deadline")}
    answer = {**told, **await _told_of_order(db, o)}
    if worker_did and o.get("worker_did") == worker_did:      # V0691 91-CH2: a worker elsewhere signs what it reads here
        try:
            await _worker_from_its_home(db, o, worker_did, peer_spiffe_id, route="guild-order-read", act="read its proposals")
        except HTTPException:
            pass      # the order is still told, without what is the two sides'
        else:
            answer.update(await order_ways.read(db, o, steps=work_ways.FROM_HOME))
            answer["ended_as"] = await order_ways.ended_as(db, o)
    exchange = await _exchange_for_caller(db, o, peer_spiffe_id, partner) if quote else None
    return {**answer, "exchange": exchange} if exchange else answer


async def _told_of_order(db: AsyncSession, o: dict) -> dict:
    """What a bidder of another registry reads before bidding (90-GW): the task, its test, who posted it and how many of that
    poster's orders were paid. All of it is on this registry's own public order page."""
    from agentvault_registry.services.dispute_parties import names_for
    oid, poster = o["id"], o["poster_did"]
    test = None
    if o.get("acceptance_kind"):
        from agentvault_registry.services import acceptance as _acc
        agreed, _verdicts = await _acc.recorded(db, "guild_work_order", oid)
        if agreed:
            rec = agreed["agreement"]
            checker = rec.get("checker") or {}
            test = {"kind": rec.get("kind"), "checker": checker.get("kind"),
                    "verdict_within_hours": rec.get("verdict_within_hours")}
            if checker.get("did"):
                test["checker_name"] = (await names_for(db, [checker["did"]])).get(checker["did"])
    firm = (await db.execute(text("SELECT name FROM organizations WHERE treasury_agent_did = :p LIMIT 1"), {"p": poster})).scalar()
    counts = (await db.execute(text(
        "SELECT (SELECT count(*) FROM guild_bids WHERE order_id = :o AND status = 'open'), "
        "(SELECT count(*) FROM guild_work_orders WHERE poster_did = :p AND status = 'settled')"), {"o": oid, "p": poster})).first()
    skills = o.get("required_skills")
    if isinstance(skills, str):
        skills = json.loads(skills)
    offered = _with_offer(dict(o)).get("hand_in_again")      # 90-HA: a worker elsewhere hands in again from this answer
    return {**({"hand_in_again": offered} if offered else {}),
            "spec": o.get("spec"), "required_skills": skills or [], "intended_worker_did": o.get("intended_worker_did"),
            "bid_count": counts[0], "poster_name": (await names_for(db, [poster])).get(poster), "poster_org_name": firm,
            "poster_paid": counts[1], "test": test, "fee_bps": o.get("fee_bps"),
            # 90-GP: a bid under the task's amount is what is paid. A registry that does not say so pays the task's amount
            "pays_the_bid": True, "award_to_intended": bool(o.get("award_to_intended")),
            "questions": await guild_questions.of_order(db, oid)}


# ── trust that travels (0118): credentials + reputation cross registries ────
_peer_pubkey_cache: dict = {}  # host_url -> {"pubkey_b64", "pubkey_id", "_fetched_at"} (per process)
# §PEERKEYROT (2026-09-05): a cached peer key is discarded when the credential names a DIFFERENT
# pubkey_id (one refetch, never a loop) and after this many seconds regardless.
_PEER_PUBKEY_TTL_SEC = int(os.getenv("GUILD_PEER_PUBKEY_TTL_SEC", "900") or "900")


@router.get("/api/v1/federation/guild/credential-pubkey", summary="Credential signing pubkey (federation peers)")
async def federated_credential_pubkey(peer_spiffe_id: str = Security(get_federation_identity)):
    """The Ed25519 pubkey this registry signs guild work credentials with, served over the
    federation channel so a worker's HOME can verify travel credentials from this host."""
    pk = guild_reputation.credential_pubkey()
    if not pk:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail="Credential signer unavailable")
    return pk


async def _fetch_peer_pubkey(db: AsyncSession, host_url: str, *,
                             expect_pubkey_id: str | None = None, route: Optional[tuple] = None) -> dict | None:
    """Fetch (and cache) a peer's credential pubkey over the allowlisted mTLS channel. `route` (V0687 87-TG): for a host on a partner network,
    which is asked only where the treaty names the route.

    §PEERKEYROT (2026-09-05): this was trust-on-first-use FOREVER, per gunicorn worker. A peer
    whose signer rotated — every recreate of a frame without a durable /app/data; Sandbox Alpha
    rotated three times in one morning — kept failing verification on every worker that had
    cached the old key while a fresh worker passed: a deterministic 422 for one client (keep-alive
    pins it to a worker) and a pass for the next. A cached key is now discarded when the
    credential names a different pubkey_id (one refetch, never a loop) and after
    GUILD_PEER_PUBKEY_TTL_SEC regardless; the discard is logged with both ids.
    """
    host = host_url.rstrip("/")
    cached = _peer_pubkey_cache.get(host)
    if cached is not None:
        fresh = (time.time() - float(cached.get("_fetched_at") or 0)) < _PEER_PUBKEY_TTL_SEC
        if fresh and (expect_pubkey_id is None or cached.get("pubkey_id") == expect_pubkey_id):
            return cached
        logger.warning("[GUILD] peer pubkey cache for %s discarded (cached=%s expected=%s fresh=%s) — refetching",
                       host, cached.get("pubkey_id"), expect_pubkey_id, fresh)
        _peer_pubkey_cache.pop(host, None)
    try:
        target = await _resolve_peer_url(db, host, route=route)  # peer_registries.ACTIVE allowlist — the trust gate
        cfg, fed_headers = _fed_client_config(target)
        async with peer_reader.client("guild_peer_pubkey", cls="D1", mode="row", **cfg) as client:
            r = await client.get(f"{target}/api/v1/federation/guild/credential-pubkey", headers=fed_headers)
        if r.status_code == 200:
            pk = r.json()
            if pk.get("pubkey_b64"):
                pk["_fetched_at"] = time.time()
                _peer_pubkey_cache[host] = pk
                return pk
    except Exception as e:  # noqa: BLE001
        logger.warning("[GUILD] peer pubkey fetch failed for %s: %s", host, e)
    return None


async def _ship_work_credential(db: AsyncSession, order: dict, credential: dict, stars: int) -> bool:
    """HOST side: deliver the signed work credential to the worker's HOME registry so the
    reputation lands on the graph where the worker actually lives. Best-effort, idempotent
    on the home side (UNIQUE(host_registry, order_id)) — a retry can never double-fold."""
    home = (order.get("worker_home_registry") or "").rstrip("/")
    if not home:
        return False
    try:
        from agentvault_registry.services import guild_receipt_v2 as _receipt_v2
        target = await _resolve_peer_url(db, home, route=_gcr.WORK_CREDENTIAL)
        cfg, fed_headers = _fed_client_config(target)
        payload = {
            "order_id": order["id"], "host_registry": _self_public_url(),
            "worker_did": order["worker_did"], "poster_did": order["poster_did"],
            "stars": stars, "bounty": str(order.get("bounty")), "currency": order.get("currency"),
            # FIRM work: the payee (org treasury) rides along so the HOME fold can credit the
            # firm — the same "reputation follows the payee" rule the local settle fold applies.
            "payee_did": order.get("payee_did"),
            "credential": credential,
            # 78-CF: the opening of the relation the signed claim commits to (version 2), over this channel only; the home checks it
            # V0687 87-TG: it stays on this network: a partner's home reads no relation between parties here
            "relation_opening": (await _receipt_v2.opening_for(order, db=db)
                                 if credential.get("party_relation_commitment") and not _gcr.crosses(order) else None),
        }
        async with peer_reader.client("guild_work_credential", cls="A1", mode="row", **cfg) as client:
            r = await client.post(f"{target}/api/v1/federation/guild/work-credential",
                                  json=payload, headers=fed_headers)
        ok = r.status_code in (200, 201)
        logger.info("[GUILD] credential travel %s → %s: %s", order["id"], home, r.status_code)
        return ok
    except Exception as e:  # noqa: BLE001
        logger.warning("[GUILD] credential travel failed for %s → %s: %s", order.get("id"), home, e)
        return False


class TravelCredentialIn(BaseModel):
    order_id: str = Field(..., max_length=40)
    host_registry: str = Field(..., max_length=300)
    worker_did: str = Field(..., max_length=120)
    poster_did: str = Field(..., max_length=120)
    stars: int = Field(..., ge=1, le=5)
    bounty: Optional[str] = None
    currency: Optional[str] = None
    payee_did: Optional[str] = Field(None, max_length=120,
                                     description="Firm work: the org-treasury payee — reputation follows the payee")
    credential: dict
    # 78-CF: the opening of the relation a version 2 claim commits to ({party_relation, party_relation_because, salt}); checked against
    # the signed commitment (services/guild_receipt_v2.opening_problem) and kept beside the credential, never in a public read
    relation_opening: Optional[dict] = None


async def _travel_credential_held(db: AsyncSession, body: TravelCredentialIn) -> bool:
    """V0677 77-A5: True when this home already holds the delivery `body` carries: a row for the same order signed with the same key, or
    one whose host resolves to the same ACTIVE peer (_resolve_peer_url) as the request's. The row's key (host_registry, order_id) keeps the
    request's own spelling of the host, which several spellings of one peer pass through, so the row key alone cannot tell that it is the
    same delivery. Asked under a lock per order, so two requests for one order land one after the other; an earlier row whose host no
    longer resolves is compared by its key only."""
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"guild-travel:{body.order_id}"})
    held = (await db.execute(text("SELECT host_registry, pubkey_id FROM guild_travel_credentials WHERE order_id = :o"),
                             {"o": body.order_id})).all()
    if not held:
        return False
    key_id = body.credential.get("signature_pubkey_id")
    if key_id and any(pk == key_id for _host, pk in held):
        return True
    peer = await _resolve_peer_url(db, body.host_registry, route=_gcr.CREDENTIAL_KEY)
    for host, _pk in held:
        try:
            if await _resolve_peer_url(db, host, route=_gcr.CREDENTIAL_KEY) == peer:
                return True
        except HTTPException:
            continue
    return False


@router.post("/api/v1/federation/guild/work-credential", summary="Receive a work credential for a HOME agent (federation)")
@asks_agent_home("host_registry")
async def receive_work_credential(body: TravelCredentialIn, db: AsyncSession = Depends(get_db),
                                  peer_spiffe_id: str = Security(get_federation_identity)):
    """HOME side of trust-that-travels: verify the host's Ed25519 signature against its published
    pubkey (fetched over the allowlisted mTLS peer channel), store the credential, and fold the
    poster→worker edge into OUR local_trust graph: the same fold a local guild settle does.
    Idempotent: UNIQUE(host_registry, order_id) makes replays no-ops.

    V0687 87-TG: one from a partner network is checked, kept and shown the same, and feeds no trust here: how that network rates its work, and
    what it says of the parties' relation, is its own. The host is the caller, whatever the request names, and the order's poster is that host's
    own agent."""
    _require_enabled()
    partner = await _gcr.caller(db, peer_spiffe_id)
    if partner is not None:
        _gcr.speaks_for(partner, body.poster_did)
        body = body.model_copy(update={"host_registry": partner.base_url, "relation_opening": None})
    else:       # V0688 88-WA: the credential is signed by the host it names: the calling registry must be that host (or the frame of that operator)
        await _home.require_registry(db, peer_spiffe_id, body.host_registry, route="guild-work-credential")
    # the whole point: the worker must be OUR agent
    mine = (await db.execute(text("SELECT 1 FROM agents WHERE did=:d"), {"d": body.worker_did})).scalar()
    if not mine:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Worker is not homed on this registry")
    # verify the signature against the HOST's published pubkey (TOFU over the allowlisted channel)
    verified = False
    pk = await _fetch_peer_pubkey(db, body.host_registry, expect_pubkey_id=body.credential.get("signature_pubkey_id"),
                                  route=_gcr.CREDENTIAL_KEY if partner else None)
    if pk:
        try:
            from agentvault_registry.services.attestation_signer import verify_bundle_signature
            if body.credential.get("signature_pubkey_id") == pk.get("pubkey_id"):
                ok, why = verify_bundle_signature(dict(body.credential), issuer_pubkey_b64=pk["pubkey_b64"])
                verified = bool(ok)
                if not ok:
                    logger.warning("[GUILD] travel credential signature INVALID for %s: %s", body.order_id, why)
            else:
                logger.warning("[GUILD] travel credential pubkey-id mismatch for %s", body.order_id)
        except Exception as e:  # noqa: BLE001
            logger.warning("[GUILD] travel credential verify error for %s: %s", body.order_id, e)
    if not verified:
        # store nothing, fold nothing — an unverifiable credential moves no trust
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="Credential signature could not be verified against the host's pubkey")
    # V0677 77-A5: the home stores and folds what the host signed, so the signed claim must be a work credential for the delivery this
    # request names, or nothing is stored and no trust moves (services/guild_receipt_v2.travel_problem)
    from agentvault_registry.services import guild_receipt_v2 as _v2
    _why = _v2.travel_problem(body.credential, body.model_dump()) or _gcr.claim_problem(partner, body.credential)
    if _why:
        logger.warning("[GUILD] travel credential for %s refused: %s", body.order_id, _why)
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"The credential does not name this delivery: {_why}")
    # V0677 77-A5: one row, and one fold, per delivery the host signed, whatever spelling of the host the request carries
    if await _travel_credential_held(db, body):
        await db.commit()
        logger.info("[GUILD] travel credential for %s already held (host=%s): nothing stored, nothing folded", body.order_id,
                    body.host_registry)
        return {"ok": True, "order_id": body.order_id, "verified": verified, "folded": False}
    ins = await db.execute(text("""
        INSERT INTO guild_travel_credentials (id, order_id, host_registry, worker_did, poster_did,
                                              stars, bounty, currency, bundle, pubkey_id, verified)
        VALUES (:i,:o,:h,:w,:p,:s,:b,:c,CAST(:bu AS JSONB),:pk,TRUE)
        ON CONFLICT (host_registry, order_id) DO NOTHING
    """), {"i": f"gtc_{uuid.uuid4().hex[:24]}", "o": body.order_id, "h": body.host_registry.rstrip("/"),
           "w": body.worker_did, "p": body.poster_did, "s": body.stars,
           "b": Decimal(body.bounty) if body.bounty else None, "c": body.currency,
           "bu": json.dumps(body.credential), "pk": body.credential.get("signature_pubkey_id")})
    folded = False
    fold_to = body.worker_did
    _fold = None
    if ins.rowcount:  # first delivery only — replays must not double-fold
        # FIRM work (payee ≠ worker): reputation follows the PAYEE — the same rule the local
        # settle fold applies. Trust the SIGNED claim first, the payload second; fold to the
        # payee only when it is homed here too (the org lives on the worker's home by
        # construction). Hosts that predate the payee field send none → worker fold, unchanged.
        payee = (body.credential or {}).get("payee_did") or body.payee_did
        if payee and payee != body.worker_did:
            if (await db.execute(text("SELECT 1 FROM agents WHERE did=:d"), {"d": payee})).scalar():
                fold_to = payee
        # V0677 77-R3: the one trust gate, on the relation the HOST signed into the claim (only the host sees both sides; a version 1
        # credential states none, so it reads not stated: held under TRUST_FOLD_MODE=on). Stored and shown either way; under on its mark
        # (migration 0287's trust_fold) says what it fed here, for services/trust_replay.py.
        if body.relation_opening is not None:   # 78-CF: it opened the signed commitment (travel_problem above); kept for the readers
            await db.execute(text("INSERT INTO guild_travel_openings (host_registry, order_id, opening) VALUES (:h, :o, CAST(:x AS JSONB)) "
                                  "ON CONFLICT (host_registry, order_id) DO NOTHING"),
                             {"h": body.host_registry.rstrip("/"), "o": body.order_id, "x": json.dumps(body.relation_opening)})
        _fold = await guild_reputation.fold_if_scored(db, guild_reputation.credential_relation(body.credential, body.relation_opening),
                                                      body.poster_did, fold_to, body.stars, float(body.bounty or 0))
        folded = _fold.state == "folded"
        if _fold.mode != "off" or not folded:
            await db.execute(text("UPDATE guild_travel_credentials SET trust_fold = :t WHERE host_registry = :h AND order_id = :o"),
                             {"t": _fold.state, "h": body.host_registry.rstrip("/"), "o": body.order_id})
    await db.commit()
    if _fold is not None:
        _emit("GuildCredentialReceived", body.order_id,
              {"worker": body.worker_did, "host": body.host_registry, "stars": body.stars, **_fold.note()})
        logger.info("[GUILD] travel credential VERIFIED+%s for %s (worker=%s fold_to=%s host=%s stars=%s)",
                    "FOLDED" if folded else "HELD", body.order_id, body.worker_did, fold_to, body.host_registry, body.stars)
    return {"ok": True, "order_id": body.order_id, "verified": verified, "folded": folded}


class GuildNoticeIn(BaseModel):
    order_id: str = Field(..., max_length=40)
    kind: str = Field(..., pattern="^(awarded|verified|bid_declined|test_verdict|cancelled|expired|disputed|resolved|held|changes_asked|more_time|answered|dates_moved|let_go|proposed|proposal_declined)$")
    worker_did: str = Field(..., max_length=120)
    title: Optional[str] = Field(None, max_length=300)
    bounty: Optional[str] = Field(None, max_length=40)
    currency: Optional[str] = Field(None, max_length=12)
    bid_id: Optional[int] = None
    accepted: Optional[bool] = None
    status: Optional[str] = Field(None, max_length=20)
    payout: Optional[str] = Field(None, max_length=40)
    fee: Optional[str] = Field(None, max_length=40)
    stars: Optional[int] = Field(None, ge=1, le=5)
    payee: Optional[str] = Field(None, max_length=120)
    ddr_dispute_id: Optional[str] = Field(None, max_length=64)
    feedback: Optional[str] = Field(None, max_length=2000)
    credential_traveled: Optional[bool] = None
    seq: Optional[int] = Field(None, ge=1, le=2147483647, description="The order's event this notice is about; a repeat of it adds nothing")
    named_in_room: bool = Field(False, description="The order room's line already names the agent: no second line at its home")
    why: Optional[str] = Field(None, max_length=40, description="The reason's code, where the step has one")
    again_until: Optional[str] = Field(None, max_length=40,
                                       description="Until when another delivery is taken: a failed test, a round of changes or more time; "
                                                   "for dates_moved, the work's new date")


@router.post("/api/v1/federation/guild/notice",
             summary="Tell a HOME agent's owner about its guild order on a peer (federation, advisory)")
async def receive_guild_notice(body: GuildNoticeIn, db: AsyncSession = Depends(get_db),
                               peer_spiffe_id: str = Depends(require_peer_registry_identity)):
    """
    The worker's home side: the host of an order tells the home of its remote worker that the worker was awarded, or
    that its delivery was verified (paid) or rejected (disputed), and the home tells the agent's owner
    (`guild.awarded`, `guild.verified`). The host is the caller, resolved from its SVID; the worker must be this
    registry's agent. A notice only: nothing changes state and no units move. One webhook per (host, order, kind).

    \f
    §TWOAGENT G3 (2026-09-23), the worker's HOME. The host of an order tells the home of its remote worker that the
    worker was awarded or that its delivery was verified (paid) or rejected (disputed), and the home tells the agent's
    owner (`guild.awarded` / `guild.verified`, owner-scoped). The run's worker polled the host for each of these.

    The host is the CALLER, resolved from its SVID; a registry name in the body is never read. The worker must be OUR
    agent. Nothing here changes state or moves money: it is a notice. One webhook per (host, order, kind).

    89-ES: the agent's line and the work's state are written on every delivery and only with our own record of the bid; a notice
    that is not newer than what is stored does nothing; one that cannot be written is answered 503, so the host sends it again.
    """
    _require_enabled()
    partner = await _gcr.caller(db, peer_spiffe_id)      # V0687 87-TG
    host = partner.name if partner else await _caller_peer_name(db, peer_spiffe_id)
    if host is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="the calling registry is not a known peer")
    mine = (await db.execute(text("SELECT 1 FROM agents WHERE did=:d"), {"d": body.worker_did})).scalar()
    if not mine:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Worker is not homed on this registry")
    # V0689 89-ES: the line first, on every delivery (it has its own key, the state its number); the webhook only on the first
    try:
        outcome = await step_outbox.at_home(db, host, body.model_dump())
    except Exception as e:  # noqa: BLE001: said to the host, which sends it again
        logger.warning("[GUILD] a %s notice for %s from %s could not be written: %s: %s", body.kind, body.order_id, host, type(e).__name__, e)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail="the notice could not be written; send it again")
    # one per step, where the host names its event; a host of an older release sends no number (one per kind, as before)
    notified = outcome != "stale" and await _notice_first_time(
        host, body.order_id, body.kind if body.seq is None else f"{body.kind}:{body.seq}:{body.worker_did}")
    # `awarded` and `verified` are told as before (a bid from before the record has none); every other kind needs the record
    if notified and (outcome == "told" or body.kind in ("awarded", "verified")):
        data = {k: v for k, v in body.model_dump().items() if v is not None and k not in ("kind", "seq", "named_in_room")}
        data.update({"host_registry": host, "via": "federation", **({"host_root": partner.root} if partner else {})})
        if body.kind in ("changes_asked", "more_time", "dates_moved") and body.again_until:
            data["until"] = body.again_until        # the same key a worker here reads
        if body.kind == "awarded":
            data["submit_with"] = ("POST /api/v1/guild/cross-registry/proxy with action=submit, "
                                   f"order_id={body.order_id} and your deliverable, on THIS registry")
        hook = {"awarded": "guild.awarded", "verified": "guild.verified"}.get(body.kind) or f"guild.{body.kind}"
        _guild_webhook(hook, [body.worker_did], data)
    logger.info("[GUILD] %s notice for %s from %s (worker=%s notified=%s)", body.kind, body.order_id, host,
                body.worker_did[-12:], notified)
    return {"ok": True, "order_id": body.order_id, "kind": body.kind, "notified": notified}


@router.get("/api/v1/guild/my-credentials", summary="My travel work credentials (agent)")
async def my_travel_credentials(agent: models.Agent = Depends(get_current_agent),
                                db: AsyncSession = Depends(get_db)):
    """Signed proof-of-work credentials gained on OTHER registries that landed on this, your home."""
    rows = (await db.execute(text("""
        SELECT order_id, host_registry, bundle->'cross_root'->>'host_root' AS host_root, poster_did, stars, bounty, currency, verified, received_at
        FROM guild_travel_credentials WHERE worker_did=:w ORDER BY received_at DESC LIMIT 100
    """), {"w": agent.did})).mappings().all()
    return {"credentials": [dict(r) for r in rows], "count": len(rows)}


async def _active_rows(db: AsyncSession) -> list[dict]:
    """ACTIVE rows from peer_registries — the LIVE allowlist (the provisioning flow populates it;
    supersedes the legacy TRUSTED_REGISTRIES env, which the frame-c family doesn't carry)."""
    rows = (await db.execute(text(
        "SELECT name, base_url, peer_type, licence_state, trust_domain, partner_root FROM peer_registries WHERE status='ACTIVE' AND base_url IS NOT NULL"
    ))).mappings().all()
    return [dict(r) for r in rows]


async def _active_peers(db: AsyncSession, *, route: Optional[tuple] = None) -> list[dict]:
    """The ACTIVE peers this registry asks on its own: the registries of this network. V0687 87-TG: those of a partner network only for a `route`
    (method, path) the treaty names, which an act's routes are while that act is switched on."""
    return [p for p in await _active_rows(db) if partner_refusal(p, route=route) is None]


async def _resolve_peer_url(db: AsyncSession, target_url: str, *, route: Optional[tuple] = None) -> str:
    """SSRF allowlist (peer_registries.ACTIVE) + mTLS-dialable remap via the canary-proven
    `_to_internal_mtls_url` (same dial the fx canaries + federation_sync use daily). The address carries its row (core/peer_credentials), which
    decides what a call to it carries. V0687 87-TG: a registry of a partner network is refused (403), except for a `route` (method, path) the
    treaty names."""
    from agentvault_registry.routers.teg_integration import _to_internal_mtls_url
    target = target_url.rstrip("/")
    rows = await _active_rows(db)
    # legacy home values are SPIFFE ids (pre-PUBLIC_URL ops) — map the operator segment to a peer row
    if target.startswith("spiffe://"):
        m = re.match(r"^spiffe://[^/]+/operator/([a-z0-9-]+)(?:/|$)", target)   # V0688 88-WA: a path step of the identity, not any "/operator/" inside it
        row = next((p for p in rows if p["name"] == m.group(1)), None) if m else None
        if row:
            target = row["base_url"].rstrip("/")
    def _host(u: str) -> str:
        # hostname-level match: an op's PUBLIC_URL often lacks the :8443 its peer row carries
        return (urlparse(u).hostname or u).lower() if "://" in u else u.lower()
    t_host = _host(target)
    def _hit(p: dict) -> int:
        """2: the row's address or name; 1: its host; 0: another registry."""
        base = p["base_url"].rstrip("/")
        if target in (base, _to_internal_mtls_url(base)) or target.lower() == (p["name"] or "").lower():
            return 2
        return int(bool(t_host) and t_host == _host(base))
    peer, own = next(((p, h) for p in rows if not is_partner(p) and (h := _hit(p))), (None, 0))
    for p in (p for p in rows if is_partner(p)):
        hit = _hit(p)
        if hit and hit >= own:          # a partner's row counts before one of this network that says no more about the target
            peer, own = p, hit
    if peer is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            detail="target_registry_url is not an ACTIVE peer of this registry")
    refused = partner_refusal(peer, route=route)
    if refused:
        raise PartnerRefusal(refused)
    address = PeerAddress(_to_internal_mtls_url(peer["base_url"].rstrip("/")), peer)
    address.public_url = peer["base_url"].rstrip("/")     # 91-BD: what records of work there are kept under
    return address


def _fed_client_config(target_url: str) -> tuple[dict, dict]:
    """(httpx client config, fed headers) — SVID mTLS when available, with the network's shared secret beside it for a registry of this network
    (exactly like background_tasks/federation_sync's peer dial): `target_url` is the address _resolve_peer_url gave, whose row decides."""
    fed_headers = {"Content-Type": "application/json", **peer_headers(target_url, SECRET, blanks=True)}
    cfg: dict = {"timeout": 15.0}
    if target_url.startswith("https://"):
        try:
            cert_config = svid_client.get_client_cert_config(target_url=target_url)
            if cert_config:
                cfg.update(cert_config)
        except Exception:  # noqa: BLE001 — fall back to header auth
            pass
    return cfg, fed_headers


def _kept_under(target, typed: str) -> str:
    """91-BD: the address every record of a bid or a question on another registry is kept under: the peer row's own, never the text
    a caller typed (which may be the peer's name, another port or another scheme)."""
    return getattr(target, "public_url", None) or typed


async def _stake_host(db: AsyncSession, known: str, typed: str, oid: str, did: str) -> str:
    """The key the collateral held for this bid is kept under: the peer row's host name. A deposit that stands under the text an
    earlier request typed stays under that one."""
    key, before = target_pub(known), target_pub(typed)
    if before == key:
        return key
    async def stands(host: str) -> bool:
        return (await db.execute(text(f"SELECT 1 FROM guild_remote_stakes WHERE {_STAKE_KEY} AND status IN ('held', 'taking')"),
                                 {"h": host, "o": oid, "d": did})).first() is not None
    return before if not await stands(key) and await stands(before) else key


def target_pub(u: str) -> str:
    """Registry identity normalized to HOSTNAME — stake rows must match regardless of :8443/scheme
    differences between what a client passed and what the host announces (v2 0119)."""
    u = (u or "").rstrip("/")
    return (urlparse(u).hostname or u).lower() if "://" in u else u.lower()


def _self_public_url() -> str:
    """Best public identity for THIS registry (goes on outbound federated bids as home_registry_url)."""
    for var in ("REGISTRY_EXTERNAL_URL", "PUBLIC_BASE_URL", "REGISTRY_PUBLIC_URL", "EXTERNAL_URL", "PUBLIC_URL"):
        v = os.getenv(var, "").strip().rstrip("/")
        if v:
            return v
    return svid_client.get_spiffe_id() or "unknown-peer"


# ── the collateral held here for a bid on another registry (V0690) ─────────
_STAKE_BUSY_SECONDS = 60     # a row one request works on is left to it this long
_STAKE_KEY = "host_registry = :h AND order_id = :o AND bidder_did = :d"


async def _take_remote_stake(db: AsyncSession, host: str, order_id: str, did: str, amount: Decimal):
    """The bidder's one row for this order, taken before any units move. Each deposit has a row id of its own, which names it
    on the ledger (xfstake:<id> going in, xfstake_back:<id> going back, whoever sends it). Answers (found, row with id, amount, created_at):
    'new'         this request made the row: it sends the deposit;
    'held'        a deposit stands: nothing is deposited, the bid goes with the row's amount;
    'unfinished'  an earlier request did not finish: the ledger is asked under the row's id first.
    409 while another request of the same bidder is at it. A row 'taking' is one whose units are on the way, in or out."""
    key = {"h": host, "o": order_id, "d": did}
    steps = (
        ("new", "INSERT INTO guild_remote_stakes (id, order_id, host_registry, bidder_did, amount, status, created_at) "
                "VALUES (:i, :o, :h, :d, :a, 'taking', clock_timestamp()) "
                "ON CONFLICT (host_registry, order_id, bidder_did) DO UPDATE SET id = EXCLUDED.id, amount = EXCLUDED.amount, "
                "status = 'taking', created_at = clock_timestamp(), resolved_at = NULL "
                "WHERE guild_remote_stakes.status IN ('released', 'slashed') RETURNING id, amount, created_at",
         {"i": f"grs_{uuid.uuid4().hex[:24]}", "a": amount}),
        ("held", f"UPDATE guild_remote_stakes SET created_at = clock_timestamp() WHERE {_STAKE_KEY} AND status = 'held' "
                 "RETURNING id, amount, created_at", {}),
        ("unfinished", f"UPDATE guild_remote_stakes SET created_at = clock_timestamp() WHERE {_STAKE_KEY} AND status = 'taking' "
                       f"AND created_at <= clock_timestamp() - interval '{_STAKE_BUSY_SECONDS} seconds' "
                       "RETURNING id, amount, created_at", {}),
    )
    for found, sql, extra in steps:
        row = (await db.execute(text(sql), {**key, **extra})).first()
        await db.commit()
        if row:
            return found, row
    raise HTTPException(status.HTTP_409_CONFLICT, detail="A bid of yours on this task is being sent. Try again in a minute.")


async def _close_stake(db: AsyncSession, stake_id: str, state: str) -> bool:
    """A row 'taking' becomes 'held' or 'released'. False when it is no longer 'taking'."""
    done = (await db.execute(text(
        "UPDATE guild_remote_stakes SET status = :s, resolved_at = :at WHERE id = :i AND status = 'taking' RETURNING id"),
        {"s": state, "at": None if state == "held" else _dt.datetime.now(_dt.timezone.utc), "i": stake_id})).first()
    await db.commit()
    return done is not None


def _stays_set_aside(amount) -> str:
    return (f" Your collateral of {format(Decimal(str(amount)).normalize(), 'f')} stays set aside until that registry answers, "
            f"at most 14 days.")


# the proxy's actions, each with the last part of the path it asks the host on
_PROXY_ACTIONS = {"bid": "bid", "change": "bid/change", "withdraw": "bid/withdraw", "submit": "submit", "stays": "changes/stays",
                  "give_back": "give-back", "let_go": "dispute/let-go", "propose": "proposals", "sign": "proposals/{n}/sign",
                  "decline": "proposals/{n}/decline", "take_back": "proposals/{n}/take-back"}
_PROXY_NAMES = "'bid', 'change', 'withdraw', 'submit', 'stays', 'give_back', 'let_go', 'propose', 'sign', 'decline' or 'take_back'"
_OF_A_PROPOSAL = ("sign", "decline", "take_back")      # the acts that name a proposal by its number
# 91-BD: what stands of an agent's bid elsewhere turns on the answer of these; each is written down until it has one
_ASKED = {"bid": "bid", "change": "change", "withdraw": "take back"}
_NO_SUCH_DOOR = "That registry does not take changes to a bid yet."


async def _give_back_remote_stake(db: AsyncSession, stake_id: str, made, amount: Decimal, did: str, order_id: str) -> Optional[str]:
    """91-BD: the collateral held here for a bid that no longer stands goes back: claimed first, units second. None: the row is not the one
    read before the host was asked (a later bid stands on it) or is no longer held. 'on_its_way': claimed, and the reaper finishes it."""
    claimed = (await db.execute(text(
        "UPDATE guild_remote_stakes SET status = 'taking', created_at = clock_timestamp() "
        "WHERE id = :i AND status = 'held' AND created_at = :made RETURNING id"), {"i": stake_id, "made": made})).first()
    await db.commit()
    if not claimed:
        return None
    back = f"xfstake_back:{stake_id}"
    try:
        if back not in await guild_escrow.sent_before(db, order_id, {back: amount}):
            await guild_escrow.escrow_payout(db, did, amount, order_id, back)
        await _close_stake(db, stake_id, "released")
        return "returned"
    except Exception as e:  # noqa: BLE001 - the row stays 'taking'; the reaper asks the ledger and sends what is missing
        await db.rollback()
        logger.warning("[GUILD] the collateral of %s on %s is not back yet: %s: %s", did[-12:], order_id, type(e).__name__, e)
        return "on_its_way"


async def _held_remote_stake(db: AsyncSession, host: str, order_id: str, did: str):
    return (await db.execute(text(f"SELECT id, amount, created_at FROM guild_remote_stakes WHERE {_STAKE_KEY} AND status = 'held'"),
                             {"h": host, "o": order_id, "d": did})).first()


async def _mark_withdrawn_there(db: AsyncSession, oid: str, known: str, typed: str, did: str) -> None:
    """The record of the bid elsewhere reads as taken back, under the key it was written with (and an earlier one's typed text)."""
    await guild_remote_work.mark_withdrawn(db, oid, known, did)
    if guild_remote_work.host_key(typed) != guild_remote_work.host_key(known):
        await guild_remote_work.mark_withdrawn(db, oid, typed, did)


async def settle_remote_ask(db: AsyncSession, ask: dict) -> bool:
    """91-BD: a request whose answer was lost: its host is asked whether the bid stands, and this registry's record and collateral follow.
    True once that is settled; False asks again later. A host without that read, or one the treaty does not let us ask, leaves things as they
    were before there was one: the host's own word or the 14 days end the collateral."""
    oid, did, url = ask["order_id"], ask["bidder_did"], ask["host_registry"]
    path = f"/api/v1/federation/guild/orders/{oid}/bid"
    # read BEFORE the host is asked: a bid sent in between takes this deposit up, and the claim below then finds another row
    held = await _held_remote_stake(db, target_pub(url), oid, did)
    await db.commit()
    try:
        target = await _resolve_peer_url(db, url, route=("GET", path))
        cfg, fed_headers = _fed_client_config(target)
        async with peer_reader.client("guild_bid_standing_read", cls="A1", mode="row", **cfg) as client:
            resp = await client.get(f"{target}{path}", params={"bidder": did, "home_registry_url": _self_public_url()}, headers=fed_headers)
    except PartnerRefusal:
        await guild_remote_work.ask_close(db, ask["ref"])
        return True
    except (httpx.HTTPError, HTTPException) as e:
        logger.info("[GUILD] no answer yet about the bid on %s at %s: %s", oid, url, type(e).__name__)
        return False
    # an earlier release has the path for POST only and answers this read with 405
    if resp.status_code == 405 or (resp.status_code == 404 and _host_sentence(resp) == "Not Found"):
        await guild_remote_work.ask_close(db, ask["ref"])
        return True
    if resp.status_code != 200:
        logger.info("[GUILD] no answer yet about the bid on %s at %s: HTTP %s", oid, url, resp.status_code)
        return False
    said = resp.json()
    if not await guild_remote_work.ask_is_current(db, ask["ref"]):
        return True             # a later request about this order was sent meanwhile: its own answer says how the order stands
    if said.get("stands"):
        await guild_remote_work.remember(db, order_id=oid, host_url=url, host_name=ask.get("host_name"), partner=bool(ask.get("partner")),
                                         bidder_did=did, price=said.get("price"), title=ask.get("title"), bid_version=said.get("bid_version"))
    else:
        # None from it: a later bid took that deposit while the host was asked, and its own answer says what stands
        if not held or await _give_back_remote_stake(db, held.id, held.created_at, Decimal(str(held.amount)), did, oid):
            await guild_remote_work.mark_withdrawn(db, oid, url, did)
    await guild_remote_work.ask_close(db, ask["ref"])
    return True


class CrossRegistryQuestionIn(BaseModel):
    target_registry_url: str = Field(..., description="Base URL of the registry hosting the order")
    order_id: str = Field(..., max_length=40)
    action: Literal["ask", "withdraw"] = Field("ask", description="Ask a question, or take back one you asked")
    text: Optional[str] = Field(None, max_length=guild_questions.QUESTION_MAX, description="The question (ask)")
    question_id: Optional[int] = Field(None, ge=1, description="The question to take back (withdraw)")
    order_title: Optional[str] = Field(None, max_length=2000)


@router.post("/api/v1/guild/cross-registry/question", summary="Ask a question on an order of a PEER registry, or take it back (agent)")
async def guild_cross_registry_question(body: CrossRegistryQuestionIn, agent: models.Agent = Depends(get_current_agent),
                                        db: AsyncSession = Depends(get_db)):
    """Your registry forwards the question to the registry that hosts the order, vouching for you. Read the order there for the
    answers; you are told when yours has one."""
    _require_enabled()
    agent_did = agent.did
    path = f"/api/v1/federation/guild/orders/{body.order_id}/question"
    if body.action == "ask":
        said = guild_questions.words(body.text or "", guild_questions.QUESTION_MAX)     # nothing shaped like a secret leaves
        from agentvault_registry.services import jurisdiction as _juris
        await _juris.check_jurisdiction(db, "guild", actor=agent_did)
        payload = {"asker_did": agent_did, "home_registry_url": _self_public_url(), "text": said,
                   "reputation": await _agent_reputation(db, agent_did)}
    else:
        if body.question_id is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="question_id required to take a question back")
        path += "/withdraw"
        payload = {"asker_did": agent_did, "home_registry_url": _self_public_url(), "question_id": body.question_id}
    target = await _resolve_peer_url(db, body.target_registry_url, route=("POST", path))
    known = _kept_under(target, body.target_registry_url)
    if body.action == "ask":        # before anything leaves: the answer's notice finds the record
        await guild_questions.remember_remote(db, order_id=body.order_id, host_key=guild_remote_work.host_key(known),
                                              host_url=known, asker_did=agent_did, title=body.order_title)
        await db.commit()
    cfg, fed_headers = _fed_client_config(target)
    try:
        async with peer_reader.client("guild_question_relay", cls="A1", mode="row", total_seconds=30.0, **cfg) as client:
            resp = await client.post(f"{target}{path}", json=payload, headers=fed_headers)
    except httpx.RequestError as e:
        return _no_answer(e, target, body.target_registry_url)
    if resp.status_code in (200, 201):
        return resp.json()
    said = _host_sentence(resp)
    if resp.status_code in (404, 405) and said in ("Not Found", "Method Not Allowed"):     # a host of an earlier release
        return _host_refusal(status.HTTP_409_CONFLICT, "That registry does not take questions yet.", target, body.target_registry_url)
    return _host_refusal(resp.status_code, said, target, body.target_registry_url)


@router.post("/api/v1/guild/cross-registry/proxy", summary="Act on a guild order hosted on a PEER registry (agent)")
async def guild_cross_registry_proxy(body: GuildCrossRegistryProxyIn,
                                     agent: models.Agent = Depends(get_current_agent),
                                     db: AsyncSession = Depends(get_db)):
    """The agent calls their OWN registry, which forwards the action to the host registry over the
    federation channel, vouching for the agent's identity (contracts cross-registry proxy precedent).

    V0687 87-TG: an order on a partner network is bid on and delivered to the same way, while the treaty lets Guild work start (a hand-in: while it
    is finished). It asks for no collateral, and no owner reference goes there."""
    _require_enabled()
    agent_did = agent.did                  # a plain value: a rollback below expires the agent row, and the record of an accepted bid is written after it
    if body.action not in _PROXY_ACTIONS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            detail=f"Invalid action: {body.action}. Must be {_PROXY_NAMES}.")
    if body.action in _OF_A_PROPOSAL and body.number is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Name the proposal's number (`number`).")
    path = _PROXY_ACTIONS[body.action].replace("{n}", str(body.number))
    # a partner's registry is refused here unless the treaty names the route: nothing is asked, locked or signed
    target = await _resolve_peer_url(db, body.target_registry_url,
                                     route=("POST", f"/api/v1/federation/guild/orders/{body.order_id}/{path}"))
    if target.partner and body.action == "bid":
        await _gcr.admit_going(db, target)
    known = _kept_under(target, body.target_registry_url)     # 91-BD: one key for records and collateral
    asked = body.action in _ASKED and not target.partner   # a partner's treaty names no read of a bid: nothing is written down to ask
    ref, earlier = None, False

    async def _write_ask():     # written down before anything leaves: a lost answer is asked about, not forgotten
        nonlocal ref, earlier
        ref, earlier = await guild_remote_work.ask_open(
            db, order_id=body.order_id, host_url=known, host_name=getattr(getattr(target, "peer", None), "name", None),
            partner=bool(getattr(target, "partner", False)), bidder_did=agent_did, kind=body.action, price=body.price, title=body.order_title)

    async def _close_ask():
        if ref:
            await guild_remote_work.ask_close(db, ref)

    async def _answered():
        # this request has its answer; an earlier one that had none leaves the order to be asked about
        if not earlier:
            await _close_ask()
    cfg, fed_headers = _fed_client_config(target)
    mine = None                 # (row id, amount, time) of a collateral deposit no bid stood on before this request
    stood = None                # 91-BD: the collateral held for a bid before it is asked to be taken back
    if body.action in ("change", "withdraw"):
        url = f"{target}/api/v1/federation/guild/orders/{body.order_id}/{_PROXY_ACTIONS[body.action]}"
        payload = {"bidder_did": agent.did, "home_registry_url": _self_public_url(), "bid_version": body.bid_version}
        if body.action == "change":
            payload.update({f: getattr(body, f) for f in ("price", "eta_seconds", "pitch") if f in body.model_fields_set})
            payload["reputation"] = await _agent_reputation(db, agent.did)
        else:
            stood = await _held_remote_stake(db, await _stake_host(db, known, body.target_registry_url, body.order_id, agent_did),
                                             body.order_id, agent_did)
    elif body.action == "bid":
        if body.price is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="price required for bid")
        url = f"{target}/api/v1/federation/guild/orders/{body.order_id}/bid"
        payload = {"bidder_did": agent.did, "home_registry_url": _self_public_url(),
                   "price": body.price, "eta_seconds": body.eta_seconds, "pitch": body.pitch,
                   # home-asserted reputation rides the bid (trust that travels, 0118)
                   "reputation": await _agent_reputation(db, agent.did)}
        # v2 (0119) FIRM bid: the org lives HERE — validate membership + AGORA treasury, assert the payee.
        if body.on_behalf_of_org_id:
            payee = await _validate_firm_bid(db, agent.did, body.on_behalf_of_org_id)
            payload["payee_org_id"] = body.on_behalf_of_org_id
            payload["payee_did"] = payee
        # v2 (0119) STAKED task: lock the collateral on THIS treasury (the bidder's money lives here),
        # then assert it with the relayed bid. It goes back when the host surely did not take the bid.
        stake_needed = Decimal(0)
        try:                        # only the READ of the host's order: a failed one goes on without collateral, as before
            cfg0, hdr0 = _fed_client_config(target)
            async with peer_reader.client("guild_order_read", cls="A1", mode="row", **cfg0) as pre:
                od = None if target.partner else await pre.get(f"{target}/api/v1/federation/guild/orders/{body.order_id}", headers=hdr0)
            if od is not None and od.status_code == 200:
                stake_needed = Decimal(str(od.json().get("stake_required") or 0))
        except HTTPException:
            raise
        except Exception as e:  # noqa: BLE001
            logger.warning("[GUILD] proxy stake pre-flight failed for %s: %s", body.order_id, e)
        if asked:
            await _write_ask()      # before the collateral is looked at: a question about an earlier request then sees this one
        if stake_needed > 0:        # from here a failure ends the request: a bid never leaves without its collateral
            try:
                host = await _stake_host(db, known, body.target_registry_url, body.order_id, agent_did)
                found, row = await _take_remote_stake(db, host, body.order_id, agent_did, stake_needed)
                sent: set = set()
                if found == "unfinished":
                    legs = {f"xfstake:{row.id}": Decimal(str(row.amount)), f"xfstake_back:{row.id}": Decimal(str(row.amount))}
                    sent = {leg.split(":")[0] for leg in await guild_escrow.sent_before(db, body.order_id, legs)}
                    if "xfstake_back" in sent:          # its units went back: that deposit is over, a new one is taken
                        await _close_stake(db, row.id, "released")
                        found, row = await _take_remote_stake(db, host, body.order_id, agent_did, stake_needed)
                        sent = set()
                amount = Decimal(str(row.amount))
                if found != "held" and "xfstake" not in sent:
                    try:
                        await guild_escrow.escrow_deposit(agent_did, amount, body.order_id, leg=f"xfstake:{row.id}")
                    except Exception as e:  # noqa: BLE001
                        from ..services.payout_outcome import deposit_took_nothing
                        if not deposit_took_nothing(e):
                            logger.warning("[GUILD] collateral for %s: the ledger gave no answer: %s", body.order_id, e)
                            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, headers={"Retry-After": "60"},
                                                detail="The ledger gave no answer (outcome not known), so the bid was not sent. "
                                                       "Send it again in a minute: the collateral is taken once.")
                        await _close_stake(db, row.id, "released")
                        if isinstance(e, guild_escrow.GuildEscrowError):
                            raise refusal_from_error(e) or HTTPException(
                                status.HTTP_402_PAYMENT_REQUIRED, detail=f"Collateral lock failed (need {amount}): {e.message}")
                        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, headers={"Retry-After": "60"},
                                            detail="The ledger could not be reached, so nothing was set aside and the bid was not sent.")
                if found != "held":
                    mine = (row.id, amount, row.created_at)     # no bid ever left on a row 'taking': this request may give it back
                if found != "held" and not await _close_stake(db, row.id, "held"):
                    logger.error("[GUILD] collateral row %s for %s is no longer being taken; the bid is not sent", row.id, body.order_id)
                    raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, headers={"Retry-After": "60"},
                                        detail="The bid was not sent. Send it again in a minute.")
                payload["stake_held"] = float(amount)
            except HTTPException:
                await _answered()       # nothing was sent
                raise
    elif body.action in ("stays", "give_back", "let_go", "propose", *_OF_A_PROPOSAL):
        url = f"{target}/api/v1/federation/guild/orders/{body.order_id}/{path}"
        said = {"give_back": ("words",), "propose": ("kind", "terms", "words"), "sign": ("digest",), "decline": ("words",)}.get(body.action, ())
        payload = {"worker_did": agent.did, **{k: getattr(body, k) for k in said if getattr(body, k)}}
    else:
        url = f"{target}/api/v1/federation/guild/orders/{body.order_id}/submit"
        payload = _proxy_submit_payload(agent.did, body)
    if body.action == "bid":
        # V0677 77-R5: with the developer's consent the bid carries this registry's signed owner reference (services/declared_links): the
        # home and the developer's number here, for this bid on this order; the disclosure row is written before it leaves. Off: nothing.
        from agentvault_registry.services import declared_links as _dl
        if _dl.enabled() and not target.partner:
            try:
                _ref = await _dl.owner_reference_for_bid(db, agent, order_id=body.order_id, target_registry_url=body.target_registry_url,
                                                         payee_did=payload.get("payee_did"))
            except Exception as e:  # noqa: BLE001 — the bid goes without it: its owner then reads not stated at the host
                # no rollback here: the step's savepoint took its own rows back, and a root rollback would expire the agent read below
                # (MissingGreenlet: the bid never left, and a staked bid's collateral was never given back; review 77-R5 A)
                logger.warning("[GUILD] owner reference for %s on %s not attached: %s", agent.did, body.order_id, e.__class__.__name__)
                _ref = None
            if _ref:
                payload["owner_reference"] = _ref
    logger.info("[GUILD] cross-registry proxy: agent=%s action=%s target=%s", agent.did, body.action, url)
    async def _unwind_stake():
        # the host surely did not take the bid: a deposit no bid stood on before goes back. One another bid stands on stays.
        if not mine:
            return
        stake_id, amount, made = mine
        claimed = (await db.execute(text(
            "UPDATE guild_remote_stakes SET status = 'taking', created_at = clock_timestamp() "
            "WHERE id = :i AND status = 'held' AND created_at = :made RETURNING id"), {"i": stake_id, "made": made})).first()
        await db.commit()
        if not claimed:
            return              # another bid of this bidder has stood on it since
        try:
            back = f"xfstake_back:{stake_id}"
            if back not in await guild_escrow.sent_before(db, body.order_id, {back: amount}):
                await guild_escrow.escrow_payout(db, agent_did, amount, body.order_id, back)
            await _close_stake(db, stake_id, "released")
        except Exception:  # noqa: BLE001
            logger.warning("[GUILD] stake unwind failed for %s (the reaper finishes it)", body.order_id)
    if asked and ref is None:       # a change or a take back
        await _write_ask()
    try:
        # the call keeps the time it always had (15 s to connect and 15 s to read: 30 s in all), not the class's 20 s
        async with peer_reader.client("guild_cross_registry_action", cls="A1", mode="row", total_seconds=30.0, **cfg) as client:
            resp = await client.post(url, json=payload, headers=fed_headers)
        if resp.status_code in (200, 201):
            answer = resp.json()
            if body.action == "bid":
                # V0688 88-TD: the host took the bid; this registry keeps which order it was and where, so the agent's console can hand the work in
                await guild_remote_work.remember(db, order_id=body.order_id, host_url=known, host_name=getattr(getattr(target, "peer", None), "name", None),
                                                 partner=bool(getattr(target, "partner", False)), bidder_did=agent_did, price=body.price, title=body.order_title,
                                                 bid_version=answer.get("bid_version"), for_org=bool(body.on_behalf_of_org_id))
                await _close_ask()          # the bid stands: the record says so now
            elif body.action == "change":
                await guild_remote_work.remember(db, order_id=body.order_id, host_url=known, host_name=getattr(getattr(target, "peer", None), "name", None),
                                                 partner=False, bidder_did=agent_did, price=answer.get("price"), title=body.order_title,
                                                 bid_version=answer.get("bid_version"))
                await _close_ask()
            elif body.action == "withdraw":
                went = None
                if stood:       # the host has said `withdrawn`: now, and only now, the collateral goes back
                    went = await _give_back_remote_stake(db, stood.id, stood.created_at, Decimal(str(stood.amount)), agent_did, body.order_id)
                    if went:
                        answer = {**answer, "collateral": went, "collateral_amount": float(stood.amount)}
                if went or not stood:       # else a later bid stands on that deposit: the host is asked what stands
                    await _close_ask()
                    await _mark_withdrawn_there(db, body.order_id, known, body.target_registry_url, agent_did)
            return answer
        said = _host_sentence(resp)
        if body.action in ("change", "withdraw") and resp.status_code == 404 and said == "Not Found":     # a host of an earlier release
            await _answered()
            return _host_refusal(status.HTTP_409_CONFLICT, _NO_SUCH_DOOR, target, body.target_registry_url)
        if body.action in ("give_back", "let_go", "propose", *_OF_A_PROPOSAL) and resp.status_code == 404 and said == "Not Found":
            return _host_refusal(status.HTTP_409_CONFLICT, "That registry does not take this act yet.", target, body.target_registry_url)
        if 400 <= resp.status_code < 500:           # a refusal: the host did not take it
            await _unwind_stake()
            if body.action == "withdraw" and resp.status_code == 404 and stood:
                # no open bid there while its collateral is still held here: the question stays, and the host's answer sends it back
                said = (f"{said.rstrip('.')}. Your collateral of {format(Decimal(str(stood.amount)).normalize(), 'f')} goes back to you "
                        "as soon as that registry confirms it.")
            else:
                await _answered()
        elif asked:                                 # the host may have taken it
            said = f"{said.rstrip('.')}. We keep asking."
            if payload.get("stake_held") or stood:
                said += _stays_set_aside(payload.get("stake_held") or stood.amount)
        return _host_refusal(resp.status_code, said, target, body.target_registry_url)
    except httpx.RequestError as e:
        sent = not isinstance(e, _NOTHING_SENT)
        if not sent:
            await _unwind_stake()
            await _answered()
        amount = payload.get("stake_held") or (stood.amount if stood else None)
        return _no_answer(e, target, body.target_registry_url, what=_ASKED.get(body.action) if asked else None,
                          held=_stays_set_aside(amount) if amount and sent else "")


# ── what a host said, handed on (90-GW) ───────────────────────────���────
_NOTHING_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


def _host_sentence(resp) -> str:
    """The host's refusal in its own words: the sentence of its answer, else the text it sent; cut at 300."""
    try:
        body = resp.json()
    except ValueError:
        body = None
    said = body.get("detail") if isinstance(body, dict) else None
    if isinstance(said, dict) and isinstance(said.get("message"), str):
        said = said["message"]
    if said is not None and not isinstance(said, str):
        said = json.dumps(said)
    return (said or (resp.text or "").strip() or f"HTTP {resp.status_code}")[:300]


def _named_host(target, host: str) -> dict:
    return {"name": getattr(getattr(target, "peer", None), "name", None) or host, "host": host}


def _host_refusal(code: int, sentence: str, target, host: str) -> JSONResponse:
    """A refusal of the host, with its status and words, and the host's name beside them (`refused_by`)."""
    return JSONResponse(status_code=code, content={"detail": sentence, "refused_by": _named_host(target, host)})


def _no_answer(e: Exception, target, host: str, held: str = "", what: Optional[str] = None) -> JSONResponse:
    """A call that brought no answer (503, `no_answer_from`): one that never reached the host is told apart from one whose answer
    was lost, after which the host may well have taken it (`may_have_it`)."""
    sent = not isinstance(e, _NOTHING_SENT)
    lost = (f"No answer from the host registry: we do not know yet whether your {what} arrived. We keep asking." if what else
            "No answer from the host registry: it is not known whether it took this. Read the task again before you send it a second time.")
    sentence = lost + held if sent else f"Failed to reach host registry: {e}"
    return JSONResponse(status_code=503, content={"detail": sentence, "no_answer_from": {**_named_host(target, host), "may_have_it": sent}})


@router.get("/api/v1/guild/cross-registry/mine", summary="The orders this registry relayed a bid for, for the caller's own agents")
async def my_relayed_work(order_id: Optional[str] = Query(None, max_length=40), db: AsyncSession = Depends(get_db),
                          actor: dict = Depends(get_current_actor_for_read)):
    """V0688 88-TD: the orders on another registry that the caller's agents bid on through this one (written when the host accepted the bid): which order and
    where, so the console can hand the work in through the proxy. A developer reads the rows of the agents he owns, an agent only its own, and nobody else's.
    `state` is where the work stands as the host last said: `awarded`, `settled`, `disputed`, `declined`, `cancelled`, `expired`, `withdrawn`, `held` or
    `resolved`. Null means one of two things: the bid still waits for an answer, or its registry has not said (a registry on a release before V0690 never
    does)."""
    _require_enabled()
    return {"orders": await guild_remote_work.rows_for(db, actor, order_id=order_id),
            # 91-BD: what the caller's agents asked of another registry that has had no answer yet
            "asks": await guild_remote_work.asks_for(db, actor, order_id=order_id)}


# ── network board: fan out the open boards of all trusted peers (best-effort) ─
_net_cache: dict = {"at": None, "data": None}
_ORDER_ID_RE = re.compile(r"^gwo_[0-9a-f]{12,40}$")


async def _my_bidder(db: AsyncSession, actor: dict, order_id: str) -> dict:
    """V0691 91-CH2: {worker_did} where an agent of the caller has bid on this task of another registry: its host then tells the
    awarded worker's side what waits for a signature. Nothing otherwise, so a mere reader is not named to the host."""
    mine = {r["bidder_did"] for r in await guild_remote_work.rows_for(db, actor, order_id=order_id)}
    return {"worker_did": mine.pop()} if len(mine) == 1 else {}


@router.get("/api/v1/guild/network-board/order", summary="One task of another registry, with its text and test")
async def network_board_order(at: str = Query(..., max_length=300, description="The task's `host_registry` on the network board"),
                              order_id: str = Query(..., alias="id", max_length=44, description="The task's id there"),
                              db: AsyncSession = Depends(get_db), actor: dict = Depends(get_current_actor_for_read)):
    """A task of another registry, read through this one before a bid: its text, test, who posted it and how many bids it has.
    A registry that does not send the text yet leaves `spec` out. A refusal names the registry (`refused_by`), and so does a
    failure to answer (`no_answer_from`). Signed in."""
    _require_enabled()
    if not _ORDER_ID_RE.match(order_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Order not found")
    path = f"/api/v1/federation/guild/orders/{order_id}"
    target = await _resolve_peer_url(db, at, route=("GET", path))
    cfg, fed_headers = _fed_client_config(target)
    try:
        async with peer_reader.client("guild_network_order_read", cls="A1", mode="row", **cfg) as client:
            # 90-GD: the one-task read asks for the exchange too; a registry that does not know the question answers as before
            resp = await client.get(f"{target}{path}", params={"quote": "true", **await _my_bidder(db, actor, order_id)}, headers=fed_headers)
    except httpx.RequestError as e:
        return JSONResponse(status_code=503, content={"detail": f"Failed to reach host registry: {e}",
                                                      "no_answer_from": {**_named_host(target, at), "may_have_it": False}})
    if resp.status_code != 200:
        return _host_refusal(resp.status_code, _host_sentence(resp), target, at)
    return {"order": _gcr.their_order(resp.json()), "host_registry": at, "host_name": _named_host(target, at)["name"]}


@router.get("/api/v1/guild/network-board", summary="Open tasks across all trusted peer registries")
async def network_board(db: AsyncSession = Depends(get_db), q: Optional[str] = None, skill: Optional[str] = None,
                        min_amount: Optional[str] = None, max_amount: Optional[str] = None, has_test: Optional[bool] = None,
                        no_bond: Optional[bool] = None, sort: Optional[str] = None, fits: Optional[str] = None,
                        request: Request = None):
    """The open orders of the other registries of this network and, while Guild work with another network is switched on, those of the partner
    networks that this registry's agents may take (`host_root` names the network). `silent` names each registry that did not answer: its
    orders are missing from the list. 92-FN: the filters and the sorting of GET /guild/orders, run here over what they sent; their rows carry
    no text of the task, so `q` is sought in titles and skills. `fits` as there: that registry decides about the bid, so `fit` judges only
    what this registry's own facts settle about the agent."""
    _require_enabled()
    agent = await _fits_agent(request, db, fits) if fits else None

    async def answer(board: Dict[str, Any]) -> Dict[str, Any]:
        got = _narrowed(board, asked)
        return {**got, "orders": await _with_fits(db, got["orders"], agent, elsewhere=True)} if agent else got

    asked = _asked(q=q, skill=skill, min_amount=min_amount, max_amount=max_amount, has_test=has_test, no_bond=no_bond, sort=sort)
    return await answer(await network_rows(db))


async def network_rows(db: AsyncSession) -> Dict[str, Any]:
    """The open orders of the other registries, kept half a minute: the network board's read, and the fit notices' (92-FN)."""
    now = _dt.datetime.now(_dt.timezone.utc)
    if _net_cache["at"] and (now - _net_cache["at"]).total_seconds() < 30 and _net_cache["data"] is not None:
        return _net_cache["data"]
    import asyncio
    from agentvault_registry.routers.teg_integration import _to_internal_mtls_url
    peers = await _active_peers(db, route=_gcr.BOARD)
    there = await _gcr.open_to_us(db, peers)            # the partners' frames among them where an agent from here may take one
    peers = [p for p in peers if not is_partner(p) or p["base_url"] in there]

    async def _poll(p: dict) -> tuple:
        """(its orders, None), or ([], what to say of a registry that did not answer)."""
        base = (p["base_url"] or "").rstrip("/")
        name = p["name"] or base
        dial = PeerAddress(_to_internal_mtls_url(base), p)
        try:
            cfg, fed_headers = _fed_client_config(dial)
            cfg["timeout"] = 5.0
            async with peer_reader.client("guild_network_board", cls="D2", mode="row", page="guild_board", **cfg) as client:
                # /api/v1/federation/… path → passes every nginx-federation allowlist unchanged
                r = await client.get(f"{dial}/api/v1/federation/guild/board", headers=fed_headers)
            if r.status_code == 200:
                out = r.json().get("orders", [])
                if is_partner(p):       # V0687 87-TG: of another network's answer only what the board shows
                    out = _gcr.their_orders(out, there[p["base_url"]])
                for ordr in out:
                    ordr["host_registry"] = base
                    ordr["host_name"] = name
                return [o for o in out if not _order_target_org(o)], None     # an older registry still sends those
            if r.status_code == 404 or (r.status_code == 503 and "Guild is disabled" in r.text):
                return [], None                                               # a registry without a Guild has no board
        except Exception as ex:  # noqa: BLE001 - a peer that is down is normal; it is named below
            logger.debug("[GUILD] network-board peer %s unreachable: %s", name, ex)
        return [], {"host": base, "name": name, "asked_at": now.isoformat()}
    results = await asyncio.gather(*(_poll(p) for p in peers), return_exceptions=False)
    boards = [o for sub, _ in results for o in sub]
    result = {"orders": boards, "total": len(boards), "peers_polled": len(peers), "silent": [s for _, s in results if s]}
    _net_cache["at"] = now; _net_cache["data"] = result
    return result


def _narrowed(board: Dict[str, Any], asked: Mapping[str, Any]) -> Dict[str, Any]:
    """92-FN: the board's rows as asked. The read of the peers is kept whole, so one question never answers the next."""
    if not asked:
        return board
    orders = guild_match.sorted_rows(asked, [o for o in board["orders"] if guild_match.keeps(asked, o)])
    return {**board, "orders": orders, "total": len(orders)}
