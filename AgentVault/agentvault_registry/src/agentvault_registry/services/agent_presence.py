"""V0677 77-HB2 (DESIGN_2026-11-25_AGENT_REACHABILITY.md): an agent's presence, as two stamps kept apart.

Being alive is a state with an expiry, not an event. Two facts, written by two different things and never one number:

- ``agents.last_active_at``: when the agent last CALLED US. Every authenticated agent call is a sign of life, the
  heartbeat included; the stamp is taken at most once a minute per agent, across every worker of this registry.
- ``agents.last_reached_at`` (migration 0275): when WE last REACHED IT. Only the probing worker writes it, on a probe
  that reads healthy. A probe never writes ``last_active_at``.

A heartbeat writes the first stamp and nothing else: no ledger event, no request row, no metric, no socket message.
Its answer names when to come back (``next_heartbeat_seconds``), one value for the whole registry, so the registry can slow
every client at once.

The once-a-minute claim is two-layered: this worker's own memory first (no network for a stamp it took a moment
ago), then one Redis key per agent with a 60 second expiry, so N workers write one stamp, not N. Without Redis each
worker keeps its own minute (the old behaviour). Every write is best-effort and can never fail the caller.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Dict, Iterable, List

logger = logging.getLogger(__name__)

STAMP_EVERY_S = 60                 # at most one "it called us" stamp per agent per minute
NEXT_HEARTBEAT_DEFAULT_S = 300         # decision 3: five minutes, the interval asked of an idle agent
NEXT_HEARTBEAT_MIN_S = 60              # never ask for a heartbeat more often than a stamp can be taken
NEXT_HEARTBEAT_MAX_S = 86400
NEXT_HEARTBEAT_ENV = "AGENT_NEXT_HEARTBEAT_SECONDS"
BATCH_MAX = 100                    # tokens one heartbeat may carry
_KEY = "agent_presence:called:{}"

_LOCAL: Dict[int, float] = {}      # agent id -> monotonic time this worker last claimed (or failed to claim) a stamp
_LOCAL_MAX = 20000


def next_heartbeat_seconds() -> int:
    """When an agent should send its next heartbeat, in seconds: one value for every client of this registry.

    ``AGENT_NEXT_HEARTBEAT_SECONDS`` (default 300), held between 60 seconds and a day. An agent that makes other
    calls needs no heartbeat at all: each authenticated call is a sign of life."""
    raw = (os.getenv(NEXT_HEARTBEAT_ENV) or "").strip()
    try:
        v = int(float(raw)) if raw else NEXT_HEARTBEAT_DEFAULT_S
    except ValueError:
        logger.warning("%s=%r is not a number; asking for %ss", NEXT_HEARTBEAT_ENV, raw, NEXT_HEARTBEAT_DEFAULT_S)
        v = NEXT_HEARTBEAT_DEFAULT_S
    return max(NEXT_HEARTBEAT_MIN_S, min(NEXT_HEARTBEAT_MAX_S, v))


def _local_pass(ids: Iterable[int], now: float) -> List[int]:
    """The ids this worker has not claimed in the last minute; each one is marked as claimed now, so a failed claim or
    write still waits a full minute instead of retrying into the same row on every request."""
    out = []
    for i in ids:
        prev = _LOCAL.get(i)
        if prev is not None and (now - prev) < STAMP_EVERY_S:
            continue
        _LOCAL[i] = now
        out.append(i)
    if len(_LOCAL) > _LOCAL_MAX:
        cutoff = now - STAMP_EVERY_S
        for k in [k for k, v in _LOCAL.items() if v < cutoff]:
            _LOCAL.pop(k, None)
    return out


async def _redis():
    from ..background_tasks.leader import get_redis
    return await get_redis()


async def _redis_pass(ids: List[int]) -> List[int]:
    """The ids no other worker stamped in the last minute (one SET NX EX per id, in one round trip). Without Redis, or
    when Redis fails, every id passes: each worker then keeps its own minute."""
    if not ids:
        return ids
    try:
        r = await _redis()
    except Exception:  # noqa: BLE001
        r = None
    if r is None:
        return ids
    try:
        pipe = r.pipeline(transaction=False)
        for i in ids:
            pipe.set(_KEY.format(i), "1", nx=True, ex=STAMP_EVERY_S)
        won = await pipe.execute()
        return [i for i, ok in zip(ids, won) if ok]
    except Exception as exc:  # noqa: BLE001
        logger.debug("presence claim fell back to this worker's minute: %s", exc)
        return ids


async def _write_called(ids: List[int]) -> None:
    """One UPDATE for every claimed id, on its own short session. Gives up in 250 ms rather than queue behind a lock:
    a late presence stamp is worth nothing, and waiting for one costs a request."""
    from sqlalchemy import text
    from ..database import AsyncSessionLocal
    async with AsyncSessionLocal() as s:
        await s.execute(text("SET LOCAL lock_timeout = '250ms'"))
        await s.execute(text("UPDATE agents SET last_active_at = now() WHERE id = ANY(:ids)"), {"ids": list(ids)})
        await s.commit()


async def stamp_called(agent_ids: Iterable[int]) -> int:
    """Record that these agents called us. At most one write per agent per minute on this registry; never raises.
    Returns how many agents this call stamped (0 when each was stamped within the minute)."""
    try:
        ids = sorted({int(i) for i in agent_ids if i is not None})
    except (TypeError, ValueError):
        return 0
    if not ids:
        return 0
    claimed = await _redis_pass(_local_pass(ids, time.monotonic()))
    if not claimed:
        return 0
    try:
        await _write_called(claimed)
    except Exception as exc:  # noqa: BLE001  deliberately total: presence must never fail a request
        logger.debug("presence stamp skipped for %d agent(s): %s", len(claimed), exc)
        return 0
    return len(claimed)



# V0677 77-HB4: an agent may ask for a probe (the heartbeat's `probe: true`). The probing worker takes the asks first in
# its next cycle, whatever their backoff, if the agent offers a service (background_tasks/agent_health_checker.py).
# Held in one Redis set for a day; without Redis an ask is not recorded and the answer says so.
_ASKS_KEY = "agent_presence:probe_asks"
_ASKS_TTL_S = 86400


async def ask_probe(agent_id: int) -> bool:
    """Record that this agent asked for a probe. True when recorded."""
    try:
        r = await _redis()
        if r is None:
            return False
        pipe = r.pipeline(transaction=False)
        pipe.sadd(_ASKS_KEY, str(int(agent_id)))
        pipe.expire(_ASKS_KEY, _ASKS_TTL_S)
        await pipe.execute()
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("probe ask not recorded: %s", exc)
        return False


async def probe_asks() -> List[int]:
    """The agent ids that asked for a probe and were not probed yet."""
    try:
        r = await _redis()
        if r is None:
            return []
        out = []
        for m in await r.smembers(_ASKS_KEY):
            try:
                out.append(int(m))
            except (TypeError, ValueError):
                continue
        return sorted(out)
    except Exception as exc:  # noqa: BLE001
        logger.debug("probe asks unreadable: %s", exc)
        return []


async def forget_probe_asks(agent_ids: Iterable[int]) -> None:
    ids = [str(int(i)) for i in agent_ids]
    if not ids:
        return
    try:
        r = await _redis()
        if r is not None:
            await r.srem(_ASKS_KEY, *ids)
    except Exception as exc:  # noqa: BLE001
        logger.debug("probe asks not forgotten: %s", exc)
