"""SF-4: Cross-Frame Event Replicator (WS3.5 refactor — 2026-04-21).

Polls remote frames' EventStores for new events and stores them in the local
foreign_events table. Runs as a background task.

**Architecture change (WS3.5):** replaced the static env-var-only loop with
a DB-backed supervisor that spawns per-peer asyncio tasks from the new
`cross_frame_peers` table. Adding / suspending / removing a peer is now
live — no EventStore restart required. Watermarks are persisted to the DB
so restarts resume from the last replicated timestamp.

**Back-compat:** on startup, the `CROSS_FRAME_PEERS` env var is upserted
into the DB table (idempotent). Existing deployments keep working; new
deployments can skip the env var entirely and rely on admin-API-driven
registration via the WS3 invitation handshake.

**Pub/Sub bridge (2026-05-03):** for the async cross-frame transfer path
(TEG_CROSS_FRAME_BACKEND=async), foreign events with whitelisted
event_types are also published to the Redis `es:ws:broadcast` channel
after they're INSERTed into foreign_events. This makes them visible to
the local WebSocket subscribers (registry reactors), enabling sub-second
cross-frame event propagation. Whitelist is narrow (3 coordination event
types) so existing reactors like BalanceSyncReactor are not affected by
foreign TokensTransferred events.

Configuration:
  CROSS_FRAME_PEERS: "frame-id|event-store-url" (legacy bootstrap, comma-separated)
  CROSS_FRAME_POLL_INTERVAL: seconds between cycles per peer (default 30; lower
    on async-cross-frame deployments — see plan)
  CROSS_FRAME_SUPERVISOR_INTERVAL: seconds between peer-list reloads (default 15)
  CROSS_FRAME_REPLICATION_ENABLED: true/false master switch
"""
import asyncio
import json
import logging
import os
import ssl
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional, Tuple

import httpx
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from ..database.connection import AsyncSessionLocal as async_session_maker
from ..leader import get_redis, try_acquire_leadership
from ..metrics_exporter import (
    REPLICATION_LAG_SECONDS,
    REPLICATION_LAST_STORED_BATCH,
    REPLICATION_POSITION,
    REPLICATION_STORE_FAILURES,
)
from ..models.db_models import ForeignEventModel, CrossFramePeerModel
from .websocket_publisher import connection_manager as _ws_connection_manager
from .replication_cursor import event_seq, next_cursor
from .replication_facts import lag_seconds, peer_facts
from . import foreign_copy as _fc
from . import copy_points as _copy_points

# Whitelist of event types that cross-frame replication should also
# publish to the local WS broadcast channel. Narrow by design — broadcasting
# every foreign event would re-trigger reactors like BalanceSyncReactor for
# remote-frame transfers, which is wrong. Add types only when a paired
# reactor exists that's expected to react to the foreign event.
CROSS_FRAME_BROADCAST_TYPES = {
    "CrossFrameTransferInitiated",
    "CrossFrameTransferSettled",
    "CrossFrameTransferRefunded",
    # §pass47 A5 (2026-05-19) — Peer-topology lifecycle events. Previously
    # only the originating frame's reactor saw these; sibling frames kept
    # stale partner entries on their TEGs. Broadcast so every frame's local
    # reactor (PeerRegistryDeactivated / FederationLicenseSuspended /
    # RegistryQuarantined / OperatorApplicationRevoked / FederationLicenseReinstated)
    # can run its TEG cleanup or re-add against the now-shared event stream.
    "PeerRegistryDeactivated",
    "FrameFederationRevoked",
    "OperatorApplicationRevoked",
    "FederationLicenseSuspended",
    "FederationLicenseReinstated",
    "RegistryQuarantined",
    # §bc3 T3.1 (2026-05-19) — Admin broadcast lifecycle. Federated broadcasts
    # let admins on Frame A reach developers connected to Frame B (and vice
    # versa) without sharing a DB. The receiver-side reactor
    # `reactor_admin_broadcast_received.py` materializes the foreign event
    # as a LOCAL AdminBroadcast row using `(source_frame, idempotency_key)`
    # UNIQUE for dedup. Default audience: Local (per Commander lock); admin
    # opts in to Federation-wide by setting `source_frame!=local_frame` on
    # the broadcast — which is the natural shape since each registry stamps
    # its own REGISTRY_NAME on every POST.
    "AdminBroadcastSent",
    "AdminBroadcastEdited",
    "AdminBroadcastRetracted",
}

logger = logging.getLogger(__name__)

# 2026-05-01: leader-elected via Redis. Without this, every uvicorn worker
# spawns its own supervisor and per-peer poll tasks, multiplying outbound
# /events/export polling N×. Mirrors the morning's metrics_exporter fix.
LEADER_KEY = "cross_frame_replicator"
LEADER_CHECK_INTERVAL = 5  # seconds between leadership re-checks while non-leader

# Active per-peer polling tasks — supervisor manages this dict.
_active_tasks: Dict[str, asyncio.Task] = {}
_shutdown_event: Optional[asyncio.Event] = None

# V0677 77-S2: batches a peer's copy could not store, counted per peer since this process started. A batch that could
# not be stored leaves that peer's position where it was (replication_cursor.next_cursor), so it is asked for again.
_store_failures: Dict[str, int] = {}
# V0677 77-S2: when a fetched batch was last stored, per peer (unix seconds), since this process started.
_last_stored_batch_at: Dict[str, float] = {}

# V0677 77-S2: the poll task runs in one worker (the leader) and /projections/cross-frame-audit is answered by any, so
# the poller's two process-held facts are shared in Redis (as the stats loop shares its event counts). Hashes keyed
# by the peer's frame id; HINCRBY and HSET only, so two writers never read-modify-write one value.
_SHARED_FAILURES_KEY = "eventstore:replication:store_failures"
_SHARED_STORED_AT_KEY = "eventstore:replication:last_stored_batch_at"

_EPOCH = datetime.fromtimestamp(0, tz=timezone.utc)

# 87-ES2: the copy setting each peer's last recorded copy point carries, as this process knows it ((mode, list digest)), so a turn reads the
# database for it once and not every 30 seconds; and the notes of effective_copy that were already logged, so each is said once.
_copy_point_seen: Dict[str, Tuple[str, Optional[str]]] = {}
_copy_notes_logged: set = set()
# 87-ES2: after a page that left more to read (a full page, or a window that ended before the peer's settled seq) the next turn waits this long
# instead of the poll interval. Each request is bounded at the peer (the scan window), so this cannot make it scan more.
READ_MORE_PAUSE_S = float(os.getenv("CROSS_FRAME_READ_MORE_PAUSE", "0.5"))


class ReplicationStoreError(Exception):
    """One event could not be stored for a reason other than "it is already there"."""


def replication_store_failures() -> Dict[str, int]:
    """Failed batches per peer since this process started (a copy, for a status read or a test)."""
    return dict(_store_failures)


def _observe_turn(frame_id: str, position: int, newest: Optional[datetime], stored_at: Optional[float],
                  failed: bool) -> None:
    """V0677 77-S2: one poll turn's facts into /metrics. Never raises: a metric must not stop the copy."""
    try:
        if failed:
            REPLICATION_STORE_FAILURES.labels(frame=frame_id).inc()
        REPLICATION_POSITION.labels(frame=frame_id).set(position)
        if stored_at is not None:
            REPLICATION_LAST_STORED_BATCH.labels(frame=frame_id).set(stored_at)
        lag = lag_seconds(datetime.now(timezone.utc), newest)
        if lag is not None:  # no stored event yet: the lag is unknown and the series stays unset, not 0
            REPLICATION_LAG_SECONDS.labels(frame=frame_id).set(lag)
    except Exception as e:  # noqa: BLE001
        logger.debug(f"[Replicator:{frame_id}] metrics not set: {e}")


async def _share_turn(frame_id: str, failed: bool, stored_at: Optional[float]) -> None:
    """V0677 77-S2: share a failed or a stored batch with the other workers. Best effort: never raises."""
    if not failed and stored_at is None:
        return
    try:
        r = await get_redis()
        if r is None:
            return
        if failed:
            await r.hincrby(_SHARED_FAILURES_KEY, frame_id, 1)
        if stored_at is not None:
            await r.hset(_SHARED_STORED_AT_KEY, frame_id, repr(stored_at))
    except Exception as e:  # noqa: BLE001
        logger.debug(f"[Replicator:{frame_id}] state not shared: {e}")


async def _shared_peer_state() -> Tuple[Optional[Dict[str, int]], Optional[Dict[str, float]]]:
    """(failed batches, last stored batch time) per peer frame, for any worker.

    From Redis, where the polling worker shares them. Without REDIS_URL there is no leader and every worker polls for
    itself, so this process's own are the answer. With REDIS_URL set but Redis unreadable: (None, None), because a
    count nobody could read is not 0.
    """
    if not os.getenv("REDIS_URL"):
        return dict(_store_failures), dict(_last_stored_batch_at)
    try:
        r = await get_redis()
        if r is None:
            return None, None
        raw_failures = await r.hgetall(_SHARED_FAILURES_KEY) or {}
        raw_stored = await r.hgetall(_SHARED_STORED_AT_KEY) or {}
    except Exception as e:  # noqa: BLE001
        logger.debug(f"[Replicator] shared state not read: {e}")
        return None, None
    failures: Dict[str, int] = {}
    for fid, value in raw_failures.items():
        try:
            failures[fid] = int(value)
        except (TypeError, ValueError):
            continue
    stored: Dict[str, float] = {}
    for fid, value in raw_stored.items():
        try:
            stored[fid] = float(value)
        except (TypeError, ValueError):
            continue
    return failures, stored


async def replication_peer_facts(db) -> Dict[str, dict]:
    """V0677 77-S2: per peer frame, what its copy reports (services/replication_facts.py). Read-only."""
    peers = (await db.execute(select(CrossFramePeerModel))).scalars().all()
    failures, stored = await _shared_peer_state()
    out = peer_facts(peers, failures, stored, datetime.now(timezone.utc))
    # 87-ES2: where each peer's copy stops being complete (none: it was copied whole), by which list
    try:
        points = await _copy_points.facts(db)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[Replicator] copy points not read: {e}")
        points = None
    for fid, facts in out.items():
        facts["copy"] = {"partial": None} if points is None else points.get(fid, {"partial": False})
    return out


def copy_setting_facts() -> dict:
    """87-ES2: what this store copies by now: the mode, and under `read` how many types are on the list and their digest. `notes` say why it
    copies everything although `read` was set (an unknown word, an unreadable list). Read-only: the environment and the list file."""
    mode, types, notes = _fc.effective_copy()
    return {"mode": mode, "types_count": len(types) if types else None, "types_sha": _fc.digest(types) if types else None, "notes": notes}


# ─── Env-var bootstrap (back-compat) ───────────────────────────────

def _parse_env_peers() -> List[Dict[str, str]]:
    """Parse legacy CROSS_FRAME_PEERS env var.

    Format: "frame-id|event-store-url" comma-separated.
    Used only on startup to seed the DB table for existing deployments.
    """
    raw = os.getenv("CROSS_FRAME_PEERS", "")
    if not raw:
        return []
    out = []
    for entry in raw.split(","):
        entry = entry.strip()
        if "|" not in entry:
            continue
        fid, url = entry.split("|", 1)
        out.append({"frame_id": fid.strip(), "url": url.strip()})
    return out


async def _seed_peers_from_env():
    """Idempotent UPSERT of CROSS_FRAME_PEERS entries into cross_frame_peers.

    Runs once at startup. Rows seeded here are tagged `added_by='env-bootstrap'`
    so admins can distinguish auto-seeded peers from admin-API-added ones.
    """
    env_peers = _parse_env_peers()
    if not env_peers:
        logger.info("[Replicator] No CROSS_FRAME_PEERS env var to seed")
        return
    async with async_session_maker() as db:
        for peer in env_peers:
            stmt = (
                pg_insert(CrossFramePeerModel)
                .values(
                    frame_id=peer["frame_id"],
                    url=peer["url"],
                    status="active",
                    added_by="env-bootstrap",
                    added_at=datetime.now(timezone.utc),
                    updated_at=datetime.now(timezone.utc),
                )
                .on_conflict_do_nothing(index_elements=["frame_id"])
            )
            await db.execute(stmt)
        await db.commit()
    logger.info(f"[Replicator] Seeded {len(env_peers)} peer(s) from env var → cross_frame_peers table")


# ─── Remote fetch ──────────────────────────────────────────────────

def _remote_client_kwargs() -> dict:
    """The httpx client arguments for a peer's store: mTLS with this store's SVID when it has one (trusting the SPIRE roots and the system
    roots), else none, and the caller sends X-Internal-Key (`"cert" not in kwargs`). One place for the plain fetch and the filtered one."""
    cert_dir = os.getenv("CERT_DIR", "/certs")
    cert_file = os.path.join(cert_dir, "svid.0.pem")
    key_file = os.path.join(cert_dir, "svid.0.key")
    bundle_file = os.path.join(cert_dir, "bundle.0.pem")

    client_kwargs: dict = {"timeout": 15}
    if os.path.exists(cert_file) and os.path.exists(key_file):
        client_kwargs["cert"] = (cert_file, key_file)
        # DUAL TRUST (2026-09-04). `verify=bundle_file` trusted the SPIRE roots
        # ONLY, which works for an internal peer on Docker DNS and fails every
        # peer reached over a PUBLIC hostname — those serve Let's Encrypt, so the
        # fetch died with CERTIFICATE_VERIFY_FAILED before a request was ever
        # sent. Measured on the sandbox pair: peer URL is
        # https://sandbox-events-b.theprotocol.cloud, `verify=bundle` →
        # CERTIFICATE_VERIFY_FAILED, the same call with system CAs → 200. The
        # peer row therefore sat `status: active` with `last_seq: 0` forever.
        #
        # This is the same either/or the REGISTRY side already fixed — see
        # `es_ssl_helper._build_es_ssl_context`, whose docstring records the
        # identical bug hitting CONSUL's public-peer fetches on registry-a
        # (2026-05-29). Trust BOTH: SPIRE anchors for internal targets, system
        # roots for public ones. We still PRESENT the SVID either way, so the
        # peer's mTLS identity check is unchanged.
        if os.path.exists(bundle_file):
            try:
                ctx = ssl.create_default_context(cafile=bundle_file)
                ctx.load_default_certs(ssl.Purpose.SERVER_AUTH)
                client_kwargs["verify"] = ctx
            except Exception as e:  # never let trust-building kill the poll
                logger.warning(
                    f"[Replicator] dual-trust context failed ({e}); "
                    f"falling back to system CAs"
                )
                client_kwargs["verify"] = True
        else:
            client_kwargs["verify"] = True
    return client_kwargs


async def _fetch_remote_events(
    url: str,
    since: Optional[datetime] = None,
    since_seq: Optional[int] = None,
    limit: int = 1000,
) -> List[dict]:
    """Fetch events from remote EventStore via HTTP GET /events/export.

    2026-05-02 (Round 4): prefers `since_seq` (monotonic INSERT-time cursor) over
    `since` (timestamp). The legacy timestamp path is vulnerable to a race under
    Kafka-async persistence — events whose `timestamp` predates a watermark
    that already advanced get skipped. The seq cursor is set by the DB sequence
    at commit time, so it's strictly monotonic in commit order.

    Uses mTLS via SPIRE SVIDs when certs are available; falls back to
    X-Internal-Key (dev / same-network setups) otherwise.
    """
    client_kwargs = _remote_client_kwargs()

    if since_seq is not None:
        params: dict = {"since_seq": since_seq, "limit": limit}
    elif since is not None:
        params = {"since": since.isoformat(), "limit": limit}
    else:
        # Both None — defensive default to "events from 7 days ago" as before.
        params = {"since": (datetime.now(timezone.utc) - timedelta(days=7)).isoformat(), "limit": limit}

    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            headers = {}
            if "cert" not in client_kwargs:
                headers["X-Internal-Key"] = os.getenv("INTERNAL_API_KEY", "")
            resp = await client.get(
                f"{url}/api/v1/events/export",
                params=params,
                headers=headers,
            )
            if resp.status_code == 200:
                return resp.json()
            logger.warning(f"[Replicator] Export failed from {url}: HTTP {resp.status_code}")
            return []
    except Exception as e:
        logger.debug(f"[Replicator] Fetch failed from {url}: {e}")
        return []


@dataclass
class FetchedPage:
    """One filtered fetch's answer (87-ES2). `ok` False: nothing was read (a failed request or an answer that is not a list): the position stays.
    `applied`: the peer named exactly the filter this store asked for in X-Event-Types-Applied; only then is the page filtered and may
    `scanned_through` (how far the peer looked, at or below `settled`) move the position past events that were not sent. `refused`: the peer
    answered 400 (it does not accept the list): the caller copies everything for this turn."""
    ok: bool = False
    events: List[dict] = field(default_factory=list)
    applied: bool = False
    scanned_through: Optional[int] = None
    settled: Optional[int] = None
    refused: bool = False
    copy_all: bool = False


def _header_int(headers, name: str) -> Optional[int]:
    try:
        return int(headers.get(name))
    except (TypeError, ValueError):
        return None


async def _fetch_remote_page(url: str, since_seq: int, types: Tuple[str, ...], limit: int = 1000) -> FetchedPage:
    """GET /events/export for the events of `types` after `since_seq`, settled (V0686) and bounded to one scan window at the peer (87-ES2).

    A peer that predates the filter ignores `event_types` (and a peer that predates V0686 `settled` too): its answer carries no
    X-Event-Types-Applied, so `applied` stays False and the caller filters the page itself and moves the position only to the page's highest seq.
    """
    client_kwargs = _remote_client_kwargs()
    params = {"since_seq": since_seq, "limit": limit, "settled": "true", "event_types": ",".join(types)}
    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            headers = {}
            if "cert" not in client_kwargs:
                headers["X-Internal-Key"] = os.getenv("INTERNAL_API_KEY", "")
            resp = await client.get(f"{url}/api/v1/events/export", params=params, headers=headers)
    except Exception as e:  # noqa: BLE001
        logger.debug(f"[Replicator] Filtered fetch failed from {url}: {e}")
        return FetchedPage()
    if resp.status_code == 400:
        logger.warning(f"[Replicator] {url} refuses the list of event types (HTTP 400): copying everything for this turn")
        return FetchedPage(refused=True)
    if resp.status_code != 200:
        logger.warning(f"[Replicator] Export failed from {url}: HTTP {resp.status_code}")
        return FetchedPage()
    try:
        events = resp.json()
    except ValueError:
        return FetchedPage()
    if not isinstance(events, list):
        return FetchedPage()
    return FetchedPage(
        ok=True, events=events,
        applied=_fc.answer_applied_filter(resp.headers, types),
        scanned_through=_header_int(resp.headers, _fc.HEADER_SCANNED),
        settled=_header_int(resp.headers, _fc.HEADER_SETTLED),
    )


async def _publish_foreign_event_to_ws(frame_id: str, event: dict, ts: datetime) -> None:
    """Publish a whitelisted foreign event to the local Redis Pub/Sub WS bus.

    2026-05-03: foreign events do NOT fire WS broadcasts by default (they
    only land in the audit-only foreign_events table). This bridge enables
    the async cross-frame transfer path: whitelisted coordination event
    types are republished to `events:{event_type}` so registry reactors
    subscribed to the local WS see foreign events as if they were local.

    The whitelist is narrow (CROSS_FRAME_BROADCAST_TYPES) so existing
    reactors like BalanceSyncReactor stay unaffected by foreign
    TokensTransferred events.

    Best-effort — failures here don't abort the foreign-event store.
    SF-4 polling remains the safety net (next reactor reconnect re-replays
    the last 15 events from EventStore's local broadcast cache, but those
    are LOCAL events; for foreign events the safety net is the row in
    foreign_events itself, which a future audit/reconciliation worker can
    sweep if real reactors miss the WS broadcast).
    """
    event_type = event.get("event_type", "")
    if event_type not in CROSS_FRAME_BROADCAST_TYPES:
        return
    try:
        message = {
            "type": "event",
            "event": {
                "id": str(event.get("id", "")),
                "event_type": event_type,
                "aggregate_id": event.get("aggregate_id", ""),
                "aggregate_type": event.get("aggregate_type", "Transfer"),
                "data": event.get("data", {}),
                "timestamp": ts.isoformat(),
                "version": event.get("version", 1),
                "source_frame": frame_id,  # mark as foreign so reactors can debug
            },
        }
        await _ws_connection_manager.broadcast_to_channel(
            f"events:{event_type}", message
        )
        logger.info(
            f"[Replicator] Bridged foreign {event_type} from {frame_id} → "
            f"local WS (event_id={event.get('id', '?')[:12]})"
        )
    except Exception as e:
        logger.warning(
            f"[Replicator] WS bridge publish failed for {event_type} "
            f"from {frame_id}: {e}"
        )


async def _store_foreign_event(frame_id: str, event: dict, strict: bool = False) -> bool:
    """Insert a foreign event. Returns True if new, False if duplicate.

    Uses INSERT ... ON CONFLICT (frame_id, source_event_id) DO NOTHING.
    Also publishes whitelisted event types to the local WS Pub/Sub bus so
    registry reactors see cross-frame coordination events sub-second.

    NOTE: Per-event INSERT path. Used by callers that handle one event at a
    time. The replicator poll loop uses `_store_foreign_events_bulk` for
    saturation-grade throughput (one INSERT round-trip per batch instead of
    N round-trips per N events).
    """
    async with async_session_maker() as db:
        try:
            source_id = event.get("id")
            if not source_id:
                return False
            ts_str = event.get("timestamp", "")
            try:
                ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
            except (ValueError, AttributeError):
                ts = datetime.now(timezone.utc)

            stmt = (
                pg_insert(ForeignEventModel)
                .values(
                    id=uuid.uuid4(),
                    frame_id=frame_id,
                    source_event_id=source_id,
                    event_type=event.get("event_type", "unknown"),
                    aggregate_id=event.get("aggregate_id", ""),
                    data=event.get("data", {}),
                    timestamp=ts,
                    source_service=event.get("source_service"),
                    idempotency_key=event.get("idempotency_key"),
                    verified=False,
                    source_seq=event_seq(event),  # V0677 77-S2: the peer's own position for this event
                )
                .on_conflict_do_nothing(index_elements=["frame_id", "source_event_id"])
                .returning(ForeignEventModel.id)
            )
            result = await db.execute(stmt)
            inserted_id = result.scalar_one_or_none()
            await db.commit()
            if inserted_id is not None:
                # Bridge to local WS for whitelisted cross-frame coordination
                # event types (async cross-frame transfer path).
                await _publish_foreign_event_to_ws(frame_id, event, ts)
                return True
            return False
        except IntegrityError:
            await db.rollback()
            return False
        except Exception as e:
            await db.rollback()
            logger.error(f"[Replicator] Store error: {e}")
            if strict:
                # V0677 77-S2: the caller must know this event is NOT in the copy, so it does not move past it.
                raise ReplicationStoreError(str(e)) from e
            return False


async def _store_foreign_events_bulk(frame_id: str, events: list) -> Optional[int]:
    """Bulk-insert foreign events in a single round-trip. Returns count of
    newly-inserted rows.

    2026-05-02: replaces the per-event _store_foreign_event call inside the
    poll loop. Under saturation, the per-event path was the dominant
    bottleneck — N events meant N session opens + N INSERTs + N commits =
    ~5-10s of pure DB time per 1000-event batch. With one multi-row INSERT,
    the same batch lands in ~50-100ms.

    WS-bridge for whitelisted event types is fanned out via asyncio.gather
    AFTER the bulk insert succeeds, so we publish only events that actually
    landed (and de-dupe via the same `(frame_id, source_event_id)` unique
    constraint that the per-event path relied on).
    """
    if not events:
        return 0

    rows = []
    parsed = []  # (event_dict, source_id, computed_id, ts) — for later WS bridging
    for event in events:
        source_id = event.get("id")
        if not source_id:
            continue
        ts_str = event.get("timestamp", "")
        try:
            ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            ts = datetime.now(timezone.utc)
        new_id = uuid.uuid4()
        rows.append({
            "id": new_id,
            "frame_id": frame_id,
            "source_event_id": source_id,
            "event_type": event.get("event_type", "unknown"),
            "aggregate_id": event.get("aggregate_id", ""),
            "data": event.get("data", {}),
            "timestamp": ts,
            "source_service": event.get("source_service"),
            "idempotency_key": event.get("idempotency_key"),
            # V0677 77-S2: never True here: the export carries no signature to check (see db_models.ForeignEventModel)
            "verified": False,
            "source_seq": event_seq(event),  # V0677 77-S2: the peer's own position for this event
        })
        parsed.append((event, source_id, new_id, ts))

    if not rows:
        return 0

    inserted_ids: set = set()
    async with async_session_maker() as db:
        try:
            stmt = (
                pg_insert(ForeignEventModel)
                .values(rows)
                .on_conflict_do_nothing(index_elements=["frame_id", "source_event_id"])
                .returning(ForeignEventModel.id)
            )
            result = await db.execute(stmt)
            inserted_ids = {row[0] for row in result.fetchall()}
            await db.commit()
        except IntegrityError as e:
            await db.rollback()
            logger.warning(f"[Replicator] Bulk store IntegrityError, falling back to per-event: {e}")
            # Fallback: try each event one at a time so a single bad row
            # doesn't lose the whole batch.
            count = 0
            try:
                for event in events:
                    if await _store_foreign_event(frame_id, event, strict=True):
                        count += 1
            except ReplicationStoreError:
                return None
            return count
        except Exception as e:
            await db.rollback()
            logger.error(f"[Replicator] Bulk store error: {e}")
            # V0677 77-S2: None says "the batch is not stored", which 0 ("nothing new") cannot say.
            return None

    if not inserted_ids:
        return 0

    # WS bridge for whitelisted event types — fan out concurrently so the
    # per-broadcast latency doesn't serialise the whole batch.
    publish_coros = []
    for event, source_id, new_id, ts in parsed:
        if new_id in inserted_ids:
            publish_coros.append(_publish_foreign_event_to_ws(frame_id, event, ts))
    if publish_coros:
        await asyncio.gather(*publish_coros, return_exceptions=True)

    return len(inserted_ids)


# ─── 87-ES2: copying by the list of types ──────────────────────────

async def _copy_setting_for_turn(frame_id: str, position: int) -> Tuple[str, Optional[Tuple[str, ...]]]:
    """(mode, types) this peer's turn copies by. `read` only when its copy point is on record: a partial copy is never made without the row
    that says from where it is partial, so a point that cannot be recorded makes this turn copy everything (`all`)."""
    mode, types, notes = _fc.effective_copy()
    for note in notes:
        if note not in _copy_notes_logged:
            _copy_notes_logged.add(note)
            logger.error(f"[Replicator:{frame_id}] {note}")
    seen = (mode, _fc.digest(types) if types else None)
    if _copy_point_seen.get(frame_id) == seen:
        return mode, types
    try:
        async with async_session_maker() as db:
            changed = await _copy_points.record_if_changed(db, frame_id, mode, types, position)
            await db.commit()
    except Exception as e:  # noqa: BLE001
        logger.error(f"[Replicator:{frame_id}] copy point not recorded ({e}): copying everything for this turn")
        return _fc.MODE_ALL, None
    _copy_point_seen[frame_id] = seen
    if changed:
        logger.warning(
            f"[Replicator:{frame_id}] copy setting now '{mode}'"
            + (f" with {len(types)} types (digest {seen[1][:12]})" if types else "")
            + f": events above peer seq {position} are copied by it"
        )
    return mode, types


async def _read_turn(frame_id: str, row, url: str, last_seq: int, types: Tuple[str, ...]):
    """One poll turn of a peer copied by `read`: (position, newest, stored_at, failed, more). Separate from the `all` turn on purpose: that one
    stays exactly as it was."""
    position, newest, stored_at, failed, more = last_seq, row.last_timestamp, None, False, False
    page = await _fetch_remote_page(url, last_seq, types)
    if page.refused:
        page = FetchedPage(ok=True, events=await _fetch_remote_events(url, since_seq=last_seq), copy_all=True)
    if not page.ok:
        return position, newest, stored_at, failed, more

    to_store = page.events if (page.applied or page.copy_all) else _fc.filter_events(page.events, types)[0]
    stored, new_count = True, 0
    if to_store:
        n = await _store_foreign_events_bulk(frame_id, to_store)
        stored = n is not None
        if not stored:
            _store_failures[frame_id] = _store_failures.get(frame_id, 0) + 1
            logger.warning(
                f"[Replicator:{frame_id}] {len(to_store)} fetched event(s) could not be stored; "
                f"the position stays at seq {last_seq} and the page is asked for again"
            )
        else:
            new_count = n
    new_position = _fc.next_position(last_seq, page.events, stored, page.applied and not page.copy_all, page.scanned_through, page.settled)

    latest_ts = row.last_timestamp or _EPOCH
    for event in to_store if stored else ():
        try:
            ts = datetime.fromisoformat(event.get("timestamp", "").replace("Z", "+00:00"))
            if ts > latest_ts:
                latest_ts = ts
        except (ValueError, AttributeError, TypeError):
            pass
    if new_position > last_seq or (stored and latest_ts != (row.last_timestamp or _EPOCH)):
        async with async_session_maker() as db:
            await db.execute(
                update(CrossFramePeerModel)
                .where(CrossFramePeerModel.frame_id == frame_id)
                .values(last_seq=new_position, last_timestamp=latest_ts if latest_ts != _EPOCH else row.last_timestamp,
                        updated_at=datetime.now(timezone.utc))
            )
            await db.commit()
    if new_count > 0 or new_position > last_seq:
        logger.info(
            f"[Replicator:{frame_id}] read: stored {new_count} new / {len(page.events)} sent"
            f"{' (filtered by the peer)' if page.applied else ' (filtered here)'}, position {last_seq} -> {new_position}"
        )
    position, failed = new_position, not stored
    if stored and to_store:
        stored_at = time.time()
        _last_stored_batch_at[frame_id] = stored_at
        if latest_ts != _EPOCH:
            newest = latest_ts
    more = stored and (len(page.events) >= 1000 or (page.applied and page.settled is not None and new_position < page.settled))
    return position, newest, stored_at, failed, more


# ─── Per-peer polling task ─────────────────────────────────────────

async def _peer_poll_loop(frame_id: str):
    """Long-running task: poll one peer on its own cadence.

    Watermark is persisted to cross_frame_peers.last_seq (Round-4 monotonic
    cursor) AND cross_frame_peers.last_timestamp (legacy display) at the end
    of each successful batch. Task exits cleanly when peer goes
    suspended/removed (checked each iteration).

    2026-05-02 (Round 4): switched from `last_timestamp > since` cursor to
    `last_seq > since_seq` cursor. The timestamp cursor was vulnerable to a
    race under Kafka-async persistence — events committed out-of-order by
    timestamp would advance the watermark past events that arrived later
    with earlier timestamps, causing them to be permanently skipped.
    """
    interval = int(os.getenv("CROSS_FRAME_POLL_INTERVAL", "30"))
    logger.info(f"[Replicator:{frame_id}] Poll task started (interval={interval}s, cursor=seq)")
    try:
        while True:
            # Re-read peer from DB each cycle — respects live status changes.
            async with async_session_maker() as db:
                row = (await db.execute(
                    select(CrossFramePeerModel).where(CrossFramePeerModel.frame_id == frame_id)
                )).scalar_one_or_none()
                if row is None or row.status != "active":
                    logger.info(f"[Replicator:{frame_id}] Peer no longer active (status={row.status if row else 'missing'}), exiting task")
                    return
                url = row.url
                last_seq = int(row.last_seq or 0)

            # 87-ES2: `read` copies by the list of types, in a turn of its own; `all` (the default) goes on below exactly as it always did.
            copy_mode, copy_types = await _copy_setting_for_turn(frame_id, last_seq)
            if copy_mode == _fc.MODE_READ and copy_types:
                position, newest, stored_at, failed, more = await _read_turn(frame_id, row, url, last_seq, copy_types)
                _observe_turn(frame_id, position, newest, stored_at, failed)
                await _share_turn(frame_id, failed, stored_at)
                await asyncio.sleep(READ_MORE_PAUSE_S if more else interval)
                continue

            try:
                events = await _fetch_remote_events(url, since_seq=last_seq)
            except Exception as e:
                logger.warning(f"[Replicator:{frame_id}] Fetch failed: {e}")
                events = []

            # V0677 77-S2: this turn's facts for /metrics and the other workers. With nothing fetched (a quiet peer, or a
            # fetch that failed) the position stays and the lag keeps growing from the last stored event.
            position, newest, stored_at, failed = last_seq, row.last_timestamp, None, False
            if events:
                # 2026-05-02: bulk INSERT instead of N per-event round-trips.
                # Drops batch DB time from ~5-10s to ~50-100ms for a 1000-event
                # batch, lifting effective replication throughput from
                # ~150 events/s to ~1000 events/s under saturation.
                new_count = await _store_foreign_events_bulk(frame_id, events)
                stored = new_count is not None
                if not stored:
                    # V0677 77-S2: the batch is not in the copy, so the position stays and the next poll asks again.
                    _store_failures[frame_id] = _store_failures.get(frame_id, 0) + 1
                    logger.warning(
                        f"[Replicator:{frame_id}] {len(events)} fetched event(s) could not be stored; "
                        f"the position stays at seq {last_seq} and the batch is asked for again"
                    )
                    new_count = 0

                # The position after this batch (it moves only when the batch was stored), and the newest timestamp.
                latest_seq = next_cursor(last_seq, events, stored)
                latest_ts = row.last_timestamp or datetime.fromtimestamp(0, tz=timezone.utc)
                for event in events if stored else ():
                    ts_str = event.get("timestamp", "")
                    try:
                        ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                        if ts > latest_ts:
                            latest_ts = ts
                    except (ValueError, AttributeError):
                        pass

                # Persist watermark — both seq (primary) and timestamp (legacy display)
                if latest_seq > last_seq:
                    async with async_session_maker() as db:
                        await db.execute(
                            update(CrossFramePeerModel)
                            .where(CrossFramePeerModel.frame_id == frame_id)
                            .values(
                                last_seq=latest_seq,
                                last_timestamp=latest_ts,
                                updated_at=datetime.now(timezone.utc),
                            )
                        )
                        await db.commit()

                if new_count > 0:
                    logger.info(
                        f"[Replicator:{frame_id}] Stored {new_count} new / {len(events)} fetched "
                        f"(seq watermark {last_seq} → {latest_seq})"
                    )

                position, failed = latest_seq, not stored
                if stored:
                    stored_at = time.time()
                    _last_stored_batch_at[frame_id] = stored_at
                    if latest_ts != _EPOCH:  # a stored batch whose events carry no readable timestamp moves nothing
                        newest = latest_ts

            _observe_turn(frame_id, position, newest, stored_at, failed)
            await _share_turn(frame_id, failed, stored_at)
            await asyncio.sleep(interval)
    except asyncio.CancelledError:
        logger.info(f"[Replicator:{frame_id}] Poll task cancelled")
        raise
    except Exception as e:
        logger.error(f"[Replicator:{frame_id}] Task crashed: {e}", exc_info=True)


# ─── Supervisor loop (peer list diff → task management) ────────────

async def _supervisor_loop():
    """Reconcile the active-task set against the DB's `active` peer list.

    Re-reads cross_frame_peers every CROSS_FRAME_SUPERVISOR_INTERVAL seconds.
    Spawns tasks for new peers, cancels tasks for removed/suspended peers.
    """
    global _shutdown_event
    _shutdown_event = asyncio.Event()
    interval = int(os.getenv("CROSS_FRAME_SUPERVISOR_INTERVAL", "15"))
    logger.info(f"[Replicator Supervisor] Started, reconcile every {interval}s")

    was_leader = False  # tracks transitions so we can cancel local tasks on loss
    while not _shutdown_event.is_set():
        # Leader gate: only one worker per cluster runs the supervisor + peer
        # tasks. Non-leaders sleep and recheck. On loss-of-leadership, cancel
        # any peer tasks we previously spawned so we stop polling.
        is_leader = await try_acquire_leadership(LEADER_KEY)
        if not is_leader:
            if was_leader and _active_tasks:
                logger.info(
                    f"[Replicator Supervisor] Lost leadership; cancelling "
                    f"{len(_active_tasks)} peer task(s)"
                )
                for fid, task in list(_active_tasks.items()):
                    if not task.done():
                        task.cancel()
                _active_tasks.clear()
            was_leader = False
            try:
                await asyncio.wait_for(_shutdown_event.wait(), timeout=LEADER_CHECK_INTERVAL)
            except asyncio.TimeoutError:
                pass
            continue
        if not was_leader:
            logger.info(f"[Replicator Supervisor] Acquired leadership '{LEADER_KEY}'")
        was_leader = True

        try:
            async with async_session_maker() as db:
                rows = (await db.execute(
                    select(CrossFramePeerModel).where(CrossFramePeerModel.status == "active")
                )).scalars().all()
            desired = {r.frame_id for r in rows}
            running = set(_active_tasks.keys())

            # Spawn tasks for newly-active peers
            for fid in desired - running:
                _active_tasks[fid] = asyncio.create_task(_peer_poll_loop(fid), name=f"xframe-{fid}")
                logger.info(f"[Replicator Supervisor] Spawned task for peer: {fid}")

            # Cancel tasks for peers no longer active
            for fid in running - desired:
                task = _active_tasks.pop(fid, None)
                if task and not task.done():
                    task.cancel()
                    logger.info(f"[Replicator Supervisor] Cancelled task for peer: {fid}")

            # Reap completed tasks (peers that self-exited due to status change)
            done_fids = [fid for fid, t in _active_tasks.items() if t.done()]
            for fid in done_fids:
                _active_tasks.pop(fid, None)
        except Exception as e:
            logger.error(f"[Replicator Supervisor] Reconcile cycle error: {e}", exc_info=True)

        try:
            await asyncio.wait_for(_shutdown_event.wait(), timeout=interval)
        except asyncio.TimeoutError:
            pass  # normal cycle

    # Shutdown: cancel all active tasks
    for fid, task in list(_active_tasks.items()):
        if not task.done():
            task.cancel()
    _active_tasks.clear()
    logger.info("[Replicator Supervisor] Stopped")


# ─── Entry points ──────────────────────────────────────────────────

async def start_replication():
    """Entry point — called from main.py startup.

    1. Seed DB from CROSS_FRAME_PEERS env var (back-compat, idempotent).
    2. Start supervisor loop which spawns per-peer tasks dynamically.
    """
    await _seed_peers_from_env()
    await _supervisor_loop()


async def stop_replication():
    """Graceful shutdown — signal supervisor + wait for task drain."""
    global _shutdown_event
    if _shutdown_event:
        _shutdown_event.set()
    await asyncio.sleep(0.1)  # yield so supervisor can cancel tasks
