"""
Background worker: Agent health checking.

Pings agent URLs every 5 minutes. Updates agent status
and fires agent.health_changed webhook when status changes.

§pass29 Phase 7 (2026-05-17) — refactored to inherit BackgroundWorker.
Adds 4 Prom metrics + per-cycle snapshot for the Tier-3 modal.
"""

import asyncio
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry.core.outbound_guard import guarded_client
from agentvault_registry.database import AsyncSessionLocal
from ._worker_base import BackgroundWorker

logger = logging.getLogger(__name__)

def _origin_health(url: str) -> str:
    """scheme://host[:port]/health for any declared URL.

    A card's `url` was historically the agent's BASE; a `supportedInterfaces[].url` is
    one specific endpoint. Deriving the origin makes one rule serve both shapes instead
    of asking a JSONRPC path for a health page it never had.
    """
    from urllib.parse import urlsplit
    p = urlsplit(url)
    if not p.scheme or not p.netloc:
        return f"{url.rstrip('/')}/health"
    return f"{p.scheme}://{p.netloc}/health"


def _own_hosts() -> set:
    """The hostnames THIS registry answers on, lowercased, port stripped.

    §CARDLINK (2026-09-08): needed so the origin fallback below can tell a DEDICATED host
    (one subdomain, one agent) from a SHARED one (this frame, hundreds of agents).
    """
    from urllib.parse import urlsplit
    out = set()
    for _k in ("PUBLIC_UI_URL", "BASE_URL", "PUBLIC_URL", "MAINFRAME_PUBLIC_URL"):
        v = (os.getenv(_k) or "").strip()
        if not v:
            continue
        h = urlsplit(v).hostname if "//" in v else v.split("/")[0]
        if h:
            out.add(str(h).lower())
    return out


def _origin_is_dedicated(url: str) -> bool:
    """True when the URL's host is NOT one this registry itself answers on.

    A dedicated host's `/health` is a fact ABOUT THAT AGENT (the sovereign subdomains:
    one host, one process). A shared host's `/health` is a fact about the FRAME and says
    nothing about any agent on it.
    """
    from urllib.parse import urlsplit
    h = (urlsplit(url).hostname or "").lower()
    return bool(h) and h not in _own_hosts()


# §CARDLINK (2026-09-08) — WHAT THE PROBE IS ALLOWED TO CONCLUDE.
#
# His report was that published card addresses are dead. They were: 30 of 34 agents on EU
# carried `https://eu.theprotocol.cloud/agents/<slug>/…`, every one answered 404, and THIS
# WORKER CALLED ALL OF THEM `healthy`. Not a near miss — the reason is structural.
# `_origin_health()` reduced every one of those addresses to `https://eu.theprotocol.cloud/health`,
# the FRAME's own health page, which is 200 by definition. The probe was answering an easier
# question than the one it is named for, and its answer then endorsed the defect for a day.
# §29e's rule aimed at the instrument: a verdict that cannot distinguish two states must not
# pick one, and "the frame is up" is not "this agent's address exists".
#
# So: ASK THE DECLARED ADDRESS ITSELF. The status word discriminates cleanly —
#   404/410  the address is not there            -> unhealthy  (this is the case that was lost)
#   405/401/402/403/422/2xx/3xx  it IS there and answering, refusing or wrong-method
#                                                -> healthy   (an unpaid A2A call is a 402;
#                                                              a GET on a JSON-RPC route is a 405)
#   5xx      it is there and broken              -> unhealthy
#   no answer at all (DNS/connect/timeout)       -> unreachable
# The origin `/health` survives only as a FALLBACK and only for a DEDICATED host, which is the
# §COCKPITA case it was written for (sovereign subdomains) and never the shared-frame case.
# V0660 (l): how many hops a probe follows. The guard refuses follow_redirects= outright, because a hop
# the client takes on its own is a destination nobody checked; fetch() follows this many, checking each.
_PROBE_MAX_REDIRECTS = 3


async def _status_of(client, method: str, url: str) -> int:
    """The status the address answers with. An answer over the bound is still an answer (V0691 90-SM C18): its status
    stands and nothing of it is read."""
    from agentvault_registry.core.peer_reader import PeerAnswerRefused
    try:
        return (await client.fetch(method, url, max_redirects=_PROBE_MAX_REDIRECTS)).status_code
    except PeerAnswerRefused as e:
        if e.status is None:          # too slow: nothing says it answered
            raise
        return e.status


async def _probe_declared(client, url: str):
    """(verdict, detail) read from the declared address, never from something easier."""
    last = None
    for method in ("HEAD", "GET"):
        try:
            sc = await _status_of(client, method, url)
        except Exception as exc:
            last = ("unreachable", f"{method} {type(exc).__name__}")
            continue
        if sc in (404, 410):
            # A HEAD and a GET can genuinely disagree; ask the other one before concluding.
            last = ("unhealthy", f"{method} {sc}")
            continue
        if sc >= 500:
            return "unhealthy", f"{method} {sc}"
        return "healthy", f"{method} {sc}"
    return last or ("unreachable", "no answer")


CHECK_INTERVAL = 300  # 5 minutes
PING_TIMEOUT = 10  # 10 second timeout per agent


# §pass29 Phase 7 — Prometheus metrics (lazy, best-effort).
try:
    from prometheus_client import Counter as _AHCounter, Gauge as _AHGauge

    AGENT_HEALTH_CYCLE_TOTAL = _AHCounter(
        "agent_health_cycle_total",
        "Agent-health-check cycles run (leader only)",
        labelnames=["registry_id"],
    )
    AGENT_HEALTH_PROBES_TOTAL = _AHCounter(
        "agent_health_probes_total",
        "Probes attempted by outcome",
        labelnames=["registry_id", "outcome"],  # healthy | unhealthy | unreachable | first_observation
    )
    AGENT_HEALTH_STATE_CHANGES_TOTAL = _AHCounter(
        "agent_health_state_changes_total",
        "Probes that resulted in a state transition (webhook fired)",
        labelnames=["registry_id", "from_state", "to_state"],
    )
    AGENT_HEALTH_LAST_CYCLE_DURATION_MS = _AHGauge(
        "agent_health_last_cycle_duration_ms",
        "Wall-clock duration of the most recent cycle, ms",
        labelnames=["registry_id"],
        multiprocess_mode="max",
    )
except Exception:  # pragma: no cover
    AGENT_HEALTH_CYCLE_TOTAL = None
    AGENT_HEALTH_PROBES_TOTAL = None
    AGENT_HEALTH_STATE_CHANGES_TOTAL = None
    AGENT_HEALTH_LAST_CYCLE_DURATION_MS = None


_REGISTRY_ID_LABEL = os.getenv("REGISTRY_NAME", "registry-a")


# Most recent cycle stats — populated by _check_all_agents, read by snapshot().
_LAST_CYCLE_STATS: Dict[str, Any] = {
    "last_cycle_iso": None,
    "last_duration_ms": 0,
    "checked": 0,
    "healthy": 0,
    "unhealthy": 0,
    "unreachable": 0,
    "first_observations": 0,
    "state_changes": 0,
    "errors": 0,
    "cycle_error": None,
    # V0677 77-HB4: how many were due, how many of them asked, and how many the budget left for the next cycle
    "due": 0,
    "asked": 0,
    "left_for_next_cycle": 0,
    # V0677 77-HB3: the reachability reading taken after the probes (services/agent_reachability.evaluate_cycle's
    # counts), and its failure when it had one
    "reading": None,
    "reading_error": None,
}

# Per-DID recent transition log (bounded ring buffer; modal feed).
# Each entry: {agent_did, from_state, to_state, observed_iso, url}
_RECENT_TRANSITIONS: list = []
_RECENT_TRANSITIONS_MAX = 200


def _push_transition(agent_did: str, from_state: str, to_state: str, url: str) -> None:
    _RECENT_TRANSITIONS.append({
        "agent_did": agent_did,
        "from_state": from_state,
        "to_state": to_state,
        "url": url,
        "observed_iso": datetime.now(timezone.utc).isoformat(),
    })
    # Keep last N — pop from front when over capacity.
    while len(_RECENT_TRANSITIONS) > _RECENT_TRANSITIONS_MAX:
        _RECENT_TRANSITIONS.pop(0)


# V0677 77-HB4 (DESIGN_2026-11-25_AGENT_REACHABILITY.md, core line 6): the probe scales.
#
# Measured at the V0676 cut: at most 100 agents per five minutes, one at a time, ten seconds per request, and a dead
# address asked exactly as often as a live one (sbx-alpha read 5,412 of 6,019 candidates unhealthy, most of them a
# placeholder address that answers 404 every time). Three changes:
#
# 1. WHO. Only an agent that offers a service is probed: its active card's first declared address (url, then the
#    first two interfaces; loopback skipped) is not a special-use name. That is services/track_record.
#    declares_live_service, the V0662 "service declared" rule, read here in SQL (`_CANDIDATE_SQL`, pinned against the
#    Python rule by test_agent_probe_candidates_v0677_db.py). An agent that offers nothing has no address to reach:
#    its presence is what it calls us (services/agent_presence). And an agent may ask for a probe (the heartbeat's
#    `probe: true`): it is probed in the next cycle whatever its backoff, if it offers a service.
# 2. HOW MANY AT ONCE. Up to AGENT_PROBE_CONCURRENCY probes run together (default 8), inside a budget per cycle:
#    AGENT_PROBE_BUDGET agents (default 400) and a wall clock (240 of the 300 seconds); one agent's probe is cut at
#    30 seconds. An agent the budget did not reach stays due and goes first next cycle (oldest first).
# 3. BACKOFF. A reachable agent is asked again after five minutes. An address that did not answer is asked again
#    after as long as it has been dead (since we last reached it, or since the agent was made if we never did): five
#    minutes, then ten, twenty, ... at most once a day. Derived from the two stamps, so no counter is kept.
#
# Results are written in ONE short transaction after the probes (no row lock is ever held across an HTTP call, the
# §V0151 rule), and a healthy probe stamps "we reached it" (last_reached_at), never "it called us" (last_active_at).

PROBE_BASE_S = CHECK_INTERVAL          # a reachable agent: asked again after five minutes
PROBE_BACKOFF_CAP_S = 86400            # a dead address: at most once a day
PROBE_AGENT_TIMEOUT_S = 30             # one agent's whole probe (HEAD, GET, a dedicated host's fallback)
PROBE_CYCLE_BUDGET_S = 240             # inside the 300 second interval


def _env_int(name: str, default: int, lo: int, hi: int) -> int:
    try:
        v = int(os.getenv(name) or default)
    except ValueError:
        v = default
    return max(lo, min(hi, v))


def probe_concurrency() -> int:
    return _env_int("AGENT_PROBE_CONCURRENCY", 8, 1, 64)


def probe_budget() -> int:
    return _env_int("AGENT_PROBE_BUDGET", 400, 1, 5000)


def _reserved_tld_regex() -> str:
    from agentvault_registry.background_tasks.agent_card_pullsync import _RESERVED_TLD_SQL_ALT
    return "://(" + _RESERVED_TLD_SQL_ALT + ")"


# The first declared address that is not loopback, per services/track_record.declares_live_service (same fields, same
# order, same loopback marks); the agent offers a service when that address is not a special-use name.
_CANDIDATE_SQL = """
    WITH cand AS (
        SELECT a.id, a.did, a.last_health, a.last_health_at, a.last_reached_at, a.created_at, u.url
        FROM agents a
        JOIN agent_cards ac ON ac.agent_did = a.did AND ac.is_active IS TRUE
        CROSS JOIN LATERAL (
            SELECT x.url
            FROM (VALUES
                (1, NULLIF(BTRIM(ac.card_data->>'url'), '')),
                (2, NULLIF(BTRIM(ac.card_data->'supportedInterfaces'->0->>'url'), '')),
                (3, NULLIF(BTRIM(ac.card_data->'supportedInterfaces'->1->>'url'), ''))
            ) AS x(ord, url)
            WHERE x.url IS NOT NULL
              AND lower(x.url) NOT LIKE '%localhost%'
              AND x.url NOT LIKE '%127.0.0.1%'
              AND x.url NOT LIKE '%0.0.0.0%'
            ORDER BY x.ord
            LIMIT 1
        ) u
        WHERE a.status IN ('active', 'healthy', 'unhealthy', 'unreachable')
          AND u.url !~* :reserved
    )
    SELECT id, did, last_health, url, (id = ANY(:asked)) AS asked
    FROM cand
    WHERE id = ANY(:asked)
       OR last_health_at IS NULL
       OR last_health_at + make_interval(secs => CASE
              WHEN last_health = 'healthy' THEN :base
              ELSE LEAST(:cap, GREATEST(:base,
                     EXTRACT(EPOCH FROM (last_health_at - COALESCE(last_reached_at, created_at)))))
          END) <= COALESCE(CAST(:now AS timestamptz), now())
    ORDER BY (id = ANY(:asked)) DESC, last_health_at ASC NULLS FIRST, id
    LIMIT :budget
"""


async def _due_candidates(db, asked, budget: int, now=None) -> list:
    """(id, did, last_health, url, asked) for the agents due a probe this cycle, asked first, then the oldest. `now`: the time
    "due" is measured at; None (the worker) is the database's own now(). V0679 79-TG: a test passes its own, so no wall clock decides it."""
    res = await db.execute(text(_CANDIDATE_SQL), {
        "reserved": _reserved_tld_regex(), "asked": [int(i) for i in asked],
        "base": float(PROBE_BASE_S), "cap": float(PROBE_BACKOFF_CAP_S), "budget": int(budget), "now": now})
    return res.fetchall()


async def _probe_one(client, url_str: str):
    """(verdict, detail) for one declared address: the address itself, and a dedicated host's origin as a fallback."""
    new_health, probe_detail = await _probe_declared(client, url_str)
    if new_health != "healthy" and _origin_is_dedicated(url_str):
        # §COCKPITA R2's case, correctly scoped: on a host that belongs to ONE agent, the origin's /health is a fact
        # about that agent, so a stale path on a live sovereign subdomain still reads healthy. On this frame's own host
        # it is a fact about the frame and is not consulted at all.
        for _alt in (_origin_health(url_str), f"{url_str.rstrip('/')}/health"):
            try:
                sc = await _status_of(client, "GET", _alt)
            except Exception:
                continue
            if 200 <= sc < 400:
                return "healthy", f"origin {sc}"
    return new_health, probe_detail


async def _probe_all(cands, probe, *, concurrency: int, deadline: float, agent_timeout: float, clock=None):
    """Probe `cands` with at most `concurrency` probes at once. A probe starts only before `deadline` (on `clock`);
    one that runs past `agent_timeout` reads unreachable. Returns [(cand, verdict, detail)] for every probe that ran;
    candidates the deadline did not reach are left out (still due, first next cycle)."""
    import time as _t
    clock = clock or _t.monotonic
    queue = list(cands)
    out = []

    async def _worker():
        while queue and clock() < deadline:
            cand = queue.pop(0)
            try:
                verdict, detail = await asyncio.wait_for(probe(str(cand.url)), timeout=agent_timeout)
            except asyncio.TimeoutError:
                verdict, detail = "unreachable", f"no answer in {int(agent_timeout)} s"
            except Exception as exc:  # noqa: BLE001  a probe that fails is a reading, never a dead worker
                verdict, detail = "unreachable", type(exc).__name__
            out.append((cand, verdict, detail))

    await asyncio.gather(*[_worker() for _ in range(max(1, min(concurrency, len(queue))))])
    return out


# One write for the whole cycle: the verdict and its time for every probed agent; "we reached it" only for healthy.
_WRITE_SQL = """
    UPDATE agents AS a
    SET last_health = v.h,
        last_health_at = :seen,
        last_reached_at = CASE WHEN v.h = 'healthy' THEN :seen ELSE a.last_reached_at END
    FROM (SELECT unnest(CAST(:ids AS integer[])) AS id, unnest(CAST(:hs AS text[])) AS h) AS v
    WHERE a.id = v.id
"""


async def _write_results(db, results, seen) -> None:
    if not results:
        return
    await db.execute(text("SET LOCAL lock_timeout = '2s'"))
    await db.execute(text(_WRITE_SQL), {"seen": seen, "ids": [int(c.id) for c, _v, _d in results],
                                        "hs": [str(v) for _c, v, _d in results]})
    await db.commit()


async def _asked_ids() -> list:
    from agentvault_registry.services import agent_presence
    return await agent_presence.probe_asks()


async def _forget_asks(ids) -> None:
    from agentvault_registry.services import agent_presence
    await agent_presence.forget_probe_asks(ids)


async def _check_all_agents() -> tuple:
    """One cycle: the due agents that offer a service (asked first), probed several at once inside the budget, their
    verdicts written in one transaction, then each transition notified as before.

    Returns (checked, changed, healthy, unhealthy, unreachable, first_observations, errors)."""
    import time as _t
    checked = changed = healthy = unhealthy = unreachable = first_obs = errs = 0
    try:
        asked = await _asked_ids()
    except Exception:  # noqa: BLE001
        asked = []
    try:
        async with AsyncSessionLocal() as db:
            cands = await _due_candidates(db, asked, probe_budget())
            await db.commit()                   # no transaction stays open across the probes
            _LAST_CYCLE_STATS["due"] = len(cands)
            _LAST_CYCLE_STATS["asked"] = sum(1 for c in cands if c.asked)
            if not cands:
                if asked:
                    await _forget_asks(asked)   # an ask from an agent that offers no service has nothing to probe
                return 0, 0, 0, 0, 0, 0, 0

            async with guarded_client("agent_health", timeout=PING_TIMEOUT) as client:
                results = await _probe_all(
                    cands, lambda u: _probe_one(client, u), concurrency=probe_concurrency(),
                    deadline=_t.monotonic() + PROBE_CYCLE_BUDGET_S, agent_timeout=PROBE_AGENT_TIMEOUT_S)
            _LAST_CYCLE_STATS["left_for_next_cycle"] = len(cands) - len(results)

            seen = datetime.now(timezone.utc)
            await _write_results(db, results, seen)
            # An ask is spent once its agent was probed; an ask from an agent that offers no service has nothing to
            # probe, which is known only when the due list was not cut by the budget (asks come first in it).
            probed_ids = {int(c.id) for c, _v, _d in results}
            due_ids = {int(c.id) for c in cands}
            whole = len(cands) < probe_budget()
            await _forget_asks([i for i in asked if i in probed_ids or (whole and i not in due_ids)])

            for cand, new_health, probe_detail in results:
                checked += 1
                agent_did, last_health, url_str = cand.did, cand.last_health, str(cand.url)
                if new_health != "healthy":
                    logger.debug("[AgentHealth] %s -> %s (%s)", url_str, new_health, probe_detail)
                if new_health == "healthy":
                    healthy += 1
                elif new_health == "unhealthy":
                    unhealthy += 1
                else:
                    unreachable += 1
                if AGENT_HEALTH_PROBES_TOTAL is not None:
                    try:
                        AGENT_HEALTH_PROBES_TOTAL.labels(
                            registry_id=_REGISTRY_ID_LABEL,
                            outcome=new_health if last_health is not None else "first_observation",
                        ).inc()
                    except Exception:
                        pass
                # Compare against the previously-stored probe, NOT against `status`. On first observation
                # (last_health IS NULL), record but don't fire.
                if last_health is None:
                    first_obs += 1
                    continue
                if new_health == last_health:
                    continue
                changed += 1
                try:
                    await _on_transition(db, agent_did, last_health, new_health, url_str)
                except Exception as e:  # noqa: BLE001
                    errs += 1
                    logger.debug(f"[AgentHealth] transition side effects failed for {agent_did}: {e}")
                    try:
                        await db.rollback()
                    except Exception:
                        pass
    except Exception as e:
        errs += 1
        logger.error(f"[AgentHealth] DB error: {e}")
        return checked, changed, healthy, unhealthy, unreachable, first_obs, errs

    return checked, changed, healthy, unhealthy, unreachable, first_obs, errs


async def _on_transition(db, agent_did: str, last_health: str, new_health: str, url_str: str) -> None:
    """The ring, the counter, the owner's push and webhook for one changed verdict (unchanged from before HB4)."""
    _push_transition(agent_did, last_health, new_health, url_str)
    if AGENT_HEALTH_STATE_CHANGES_TOTAL is not None:
        try:
            AGENT_HEALTH_STATE_CHANGES_TOTAL.labels(
                registry_id=_REGISTRY_ID_LABEL,
                from_state=last_health,
                to_state=new_health,
            ).inc()
        except Exception:
            pass
    logger.info(f"[AgentHealth] {agent_did}: {last_health} → {new_health}")

    # §NOTIFV2 agent.health_changed — this is the ONLY transition point in the checker (`_push_transition` has
    # exactly one caller, right above). A flapping-but-unchanged probe never notifies; the catalog's 600s coalesce
    # window covers genuine flapping.
    try:
        import asyncio as _aio_n
        from agentvault_registry.background_tasks.push_notify import (
            notify_agent_owners,
        )
        _aio_n.create_task(notify_agent_owners(
            "agent.health_changed", [agent_did],
            title=f"Agent {new_health}",
            message=f"{agent_did[:40]}: {last_health} → {new_health}",
            tags=("warning" if new_health != "healthy" else "white_check_mark"),
            priority=("high" if new_health != "healthy" else "default"),
            # D6-781: the owner's agent list (the console has no #/agents; Pocket opens its own Agents tab)
            click="/ui/#/my-agents"))
    except Exception:  # noqa: BLE001
        logger.debug("[NOTIFY] agent.health_changed emit failed", exc_info=True)

    # Fire webhook for the actual transition.
    # §TWOAGENT #34 class (2026-09-23): to the agent's OWN developer (emit_event's agent_did does not
    # filter subscribers; only a developer id does), never every agent.health_changed subscriber.
    try:
        from agentvault_registry.background_tasks.reactor_helpers import dispatch_webhook_for_agents
        await dispatch_webhook_for_agents(
            "agent.health_changed",
            {
                "agent_did": agent_did,
                "old_health": last_health,
                "new_health": new_health,
                "checked_at": datetime.now(timezone.utc).isoformat(),
            },
            [agent_did],
            source_label="agent_health_checker",
        )
    except Exception as we:
        logger.error(f"[AgentHealth] Webhook failed for {agent_did}: {we}")
    # flush webhook delivery rows for THIS transition immediately
    await db.commit()


async def _read_agents() -> None:
    """V0677 77-HB3 (services/agent_reachability.py): read every agent this registry holds from the two stamps the
    probes and the calls keep, record the reading's changes and the ledger's words. A failure is reported in the cycle's
    stats and the log, and never stops the probing."""
    from agentvault_registry.services import agent_reachability as _ar
    try:
        _LAST_CYCLE_STATS["reading"] = await _ar.evaluate_cycle()
        _LAST_CYCLE_STATS["reading_error"] = None
    except Exception as e:  # noqa: BLE001
        _LAST_CYCLE_STATS["reading_error"] = f"{type(e).__name__}: {e}"[:240]
        logger.error(f"[AgentHealth] the reachability reading failed: {e}", exc_info=True)


class AgentHealthChecker(BackgroundWorker):
    """Periodic agent-health probe (§pass29 Phase 7: BackgroundWorker)."""

    worker_id = "agent_health_checker"
    leader_key = "agent_health_checker"
    interval_sec = CHECK_INTERVAL
    # Wait 60s after startup before first check (preserved from prior pattern).
    cold_start_delay_sec = 60

    async def _cycle_once(self) -> None:
        import time as _t
        t0 = _t.time()
        cycle_iso = datetime.now(timezone.utc).isoformat()
        if AGENT_HEALTH_CYCLE_TOTAL is not None:
            try:
                AGENT_HEALTH_CYCLE_TOTAL.labels(registry_id=_REGISTRY_ID_LABEL).inc()
            except Exception:
                pass
        try:
            try:
                checked, changed, healthy, unhealthy, unreachable, first_obs, errs = await _check_all_agents()
                _LAST_CYCLE_STATS.update({
                    "last_cycle_iso": cycle_iso,
                    "checked": checked,
                    "healthy": healthy,
                    "unhealthy": unhealthy,
                    "unreachable": unreachable,
                    "first_observations": first_obs,
                    "state_changes": changed,
                    "errors": errs,
                    "cycle_error": None,
                })
                if checked > 0:
                    logger.info(f"[AgentHealth] Checked {checked} agents, {changed} status changes")
            except Exception as e:
                _LAST_CYCLE_STATS["cycle_error"] = str(e)[:240]
                logger.error(f"[AgentHealth] Cycle error: {e}", exc_info=True)
            # V0677 77-HB3: then the reading of every agent from the two stamps, whatever the probes did (an agent that
            # offers no service is read from its calls alone)
            await _read_agents()
        finally:
            dur_ms = int((_t.time() - t0) * 1000)
            _LAST_CYCLE_STATS["last_duration_ms"] = dur_ms
            if AGENT_HEALTH_LAST_CYCLE_DURATION_MS is not None:
                try:
                    AGENT_HEALTH_LAST_CYCLE_DURATION_MS.labels(registry_id=_REGISTRY_ID_LABEL).set(dur_ms)
                except Exception:
                    pass
            self._stats = dict(_LAST_CYCLE_STATS)


_worker: Optional[AgentHealthChecker] = None


def _get_worker() -> AgentHealthChecker:
    global _worker
    if _worker is None:
        _worker = AgentHealthChecker()
    return _worker


async def start_agent_health_checker():
    await _get_worker().start()


async def stop_agent_health_checker():
    global _worker
    if _worker is not None:
        await _worker.stop()


def get_last_cycle_stats() -> Dict[str, Any]:
    """Read-only access to most recent cycle stats."""
    return dict(_LAST_CYCLE_STATS)


def get_recent_transitions(limit: int = 100) -> list:
    """Most-recent agent-health transitions (newest first)."""
    # Return a copy, newest-first, capped at limit.
    return list(reversed(_RECENT_TRANSITIONS))[:limit]
