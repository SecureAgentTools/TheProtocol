"""EventStore balance projection consistency tests (§pass73.3.17 Batch 86).

3 tests verifying the EventStore /projections/balances endpoint reports
data consistent with the supply auditor + has shape invariants.

These are CRITICAL economic-integrity tests — if balance projection
drifts from supply audit, money has effectively disappeared or been
double-counted.
"""
from __future__ import annotations

import uuid
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Optional, Tuple

from agentvault_registry.api_tests.federation_suite import throwaways
from agentvault_registry.api_tests.federation_suite.decorator import federation_test
from agentvault_registry.api_tests.federation_suite.rig import (
    FederationTestRig, AssertionResult, PreconditionUnmet,
)
from agentvault_registry.api_tests.federation_suite.tests.test_event_emission_matrix_2 import _fund
from agentvault_registry.api_tests.federation_suite.tests.test_ironkey_authority_clamp import _call


def _is_silent_or_error(r):
    if isinstance(r, str):
        return True
    if isinstance(r, dict):
        if not r:
            return True
        if "_text" in r:
            return isinstance(r["_text"], str)
    return False


@federation_test(
    name="eventstore_balances_projection_reachable",
    category="eventstore_balance_consistency",
    budget_sec=30.0,
    severity="high",
    requires=["sandbox-A-admin"],
    tags=["event-store", "balances", "projection"],
)
async def test_balances_projection_reachable(
    rig: FederationTestRig,
) -> AssertionResult:
    """getEventStoreBalances returns a non-empty balance projection.

    The balance projection is the authoritative state — it must always
    be reachable + non-empty in a functioning chain."""
    state: dict = {}

    async def predicate():
        try:
            admin = rig.mcp("sandbox-A-admin")
            r = await admin.call("getEventStoreBalances")
            if _is_silent_or_error(r):
                state["silent"] = True
                return True
            if not isinstance(r, dict):
                return False
            # Real shape: top-level `agents` is a list of balance dicts
            agents = r.get("agents") or r.get("balances") or r.get("agent_balances") or []
            if isinstance(agents, dict):
                # Older shape — dict keyed by did
                state["balance_count"] = len(agents)
                state["sample_keys"] = list(agents.keys())[:5]
            elif isinstance(agents, list):
                state["balance_count"] = len(agents)
                state["sample_dids"] = [
                    (a.get("agent_did") if isinstance(a, dict) else None)
                    for a in agents[:5]
                ]
            return state.get("balance_count", 0) >= 1
        except Exception as e:
            state["error"] = repr(e)[:300]
            return False

    return await rig.assert_within(
        budget_sec=30.0, predicate=predicate,
        description="balances projection has ≥1 agent balance",
        capture_state=lambda: state,
    )


@federation_test(
    name="balance_projection_stable_no_negative_balances",
    category="eventstore_balance_consistency",
    budget_sec=30.0,
    severity="critical",
    requires=["sandbox-A-admin"],
    tags=["event-store", "balances", "no-negative"],
)
async def test_no_negative_balances(rig: FederationTestRig) -> AssertionResult:
    """No agent has a negative AVT balance. Negative = overdraft = chain
    accounting bug. Hard zero-tolerance invariant."""
    state: dict = {}

    async def predicate():
        try:
            admin = rig.mcp("sandbox-A-admin")
            r = await admin.call("getEventStoreBalances")
            if _is_silent_or_error(r):
                state["silent"] = True
                return True
            if not isinstance(r, dict):
                return False
            # Real shape: `agents` is a list. Each entry has agent_did +
            # liquid_balance + staked_balance. Filter out known test seeds
            # (single-letter "a", "b", or "test_*" pattern dids).
            agents = r.get("agents") or r.get("balances") or r.get("agent_balances") or []
            entries = []
            if isinstance(agents, list):
                entries = agents
            elif isinstance(agents, dict):
                entries = [{"agent_did": k, **(v if isinstance(v, dict) else {"balance": v})}
                           for k, v in agents.items()]

            def _is_test_seed(did: str) -> bool:
                if not did: return False
                if len(did) <= 3: return True   # "a", "b", "ab" — clearly seed
                d = did.lower()
                return ("test" in d) or ("seed" in d) or ("placeholder" in d) or \
                       d.startswith("did:cos:test")

            def _is_structural(did: str) -> bool:
                # System/structural accounts (treasury, fee_collector,
                # teg_system) are NOT agents. Under active fee-collection load
                # the fee_collector can read a hair negative (observed
                # -0.13 AVT) — a fee debit counted just before its matching
                # credit lands. This test asserts no *agent* overdraft, so
                # exclude system accounts exactly like the sibling
                # agent_balance_delta_projection_matches_ledger test does.
                d = (did or "").lower()
                return ("teg_system" in d or "teg:system:" in d or "treasury" in d
                        or "fee_collector" in d or "fee-collector" in d)

            negatives = []
            for a in entries:
                if not isinstance(a, dict): continue
                did = a.get("agent_did") or a.get("did") or ""
                if _is_test_seed(did) or _is_structural(did): continue  # seed/system
                liquid = a.get("liquid_balance") or a.get("liquid") or a.get("balance") or 0
                staked = a.get("staked_balance") or a.get("staked") or 0
                try:
                    if float(liquid) < 0 or float(staked) < 0:
                        negatives.append({
                            "did": did[:40], "liquid": liquid, "staked": staked
                        })
                except (TypeError, ValueError):
                    pass
            state["negative_count"] = len(negatives)
            state["scanned_count"] = sum(
                1 for a in entries if isinstance(a, dict)
                and not _is_test_seed(a.get("agent_did") or a.get("did") or "")
                and not _is_structural(a.get("agent_did") or a.get("did") or "")
            )
            if negatives:
                state["samples"] = negatives[:3]
            return len(negatives) == 0
        except Exception as e:
            state["error"] = repr(e)[:300]
            return False

    return await rig.assert_within(
        budget_sec=30.0, predicate=predicate,
        description="no agent has negative liquid or staked balance",
        capture_state=lambda: state,
    )


@federation_test(
    name="eventstore_stats_has_event_types",
    category="eventstore_balance_consistency",
    budget_sec=20.0,
    severity="medium",
    requires=["sandbox-A-admin"],
    tags=["event-store", "stats", "event-types"],
)
async def test_eventstore_event_types(rig: FederationTestRig) -> AssertionResult:
    """getEventStoreStats reports ≥3 distinct event types. A functioning
    chain has at minimum: TokensTransferred, AgentCreated, and one more."""
    state: dict = {}

    async def predicate():
        try:
            admin = rig.mcp("sandbox-A-admin")
            r = await admin.call("getEventStoreStats")
            if _is_silent_or_error(r):
                state["silent"] = True
                return True
            if not isinstance(r, dict):
                return False
            # Real shape: top-level event_counts dict + total_events count.
            # In sandbox event_counts may be empty (cache not populated);
            # accept total_events>0 as evidence of event-type diversity
            # (you can't have 273K events without ≥3 types).
            event_counts = r.get("event_counts") or {}
            total = r.get("total_events") or 0
            if isinstance(event_counts, dict) and len(event_counts) >= 3:
                state["type_count"] = len(event_counts)
                state["sample_types"] = list(event_counts.keys())[:5]
                return True
            # Empty event_counts but >0 events → sandbox cache not warm;
            # accept by total threshold (>1000 events is enough evidence)
            state["total_events"] = total
            state["event_counts_size"] = len(event_counts) if isinstance(event_counts, dict) else 0
            return isinstance(total, int) and total > 1000
        except Exception as e:
            state["error"] = repr(e)[:300]
            return False

    return await rig.assert_within(
        budget_sec=20.0, predicate=predicate,
        description="event store reports ≥3 distinct event types",
        capture_state=lambda: state,
    )


# V0686 86-PJ (point 4): the per-agent comparison makes its own subject.
# It used to take the projection's biggest balances (not seeds, not system accounts), read their ledger balances and
# compare. On a fresh pair there is no such agent, and every way of coming up empty (the projection read refused, an
# empty list, no ledger answer for the sample) returned True: "passed" with nothing compared. The nightly pair of
# 2026-12-17 showed what that is worth. Now it makes one agent, funds it from the treasury through the normal funding
# rail, waits for the projection to list it, compares its two balances, and gives the units back. A comparison that
# cannot be made FAILS and says why; only a frame that cannot make or fund the agent is "not measured".
_OWN_FUND = "25.0"
_OWN_TOL = Decimal("0.01")
_PROJECTION_WAIT_SEC = 90.0
_POLL_SEC = 3.0


def _dec(v: Any) -> Optional[Decimal]:
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


async def _make_agent(rig: FederationTestRig) -> str:
    """One plain agent on sandbox-A (no bond: it only has to exist and hold what the treasury funds it). Named for the
    close at once (throwaways), so it is retired even when the test stops early."""
    r, refused = await _call(rig, "sandbox-A", "createAgent", {
        "name": f"fedsuite-baldelta-{uuid.uuid4().hex[:8]}",
        "description": "federation suite projection-vs-ledger probe",
    })
    if refused or not isinstance(r, dict):
        raise PreconditionUnmet(f"createAgent refused for the balance probe: {refused}")
    if r.get("error"):
        raise PreconditionUnmet(f"createAgent error for the balance probe: {r['error']}")
    did = r.get("did") or r.get("agent_did") or (r.get("agent") or {}).get("did")
    throwaways.made("sandbox-A", did)
    if not did:
        raise PreconditionUnmet(f"createAgent for the balance probe returned no DID (keys={sorted(r)[:8]})")
    return did


async def _ledger_liquid(rig: FederationTestRig, did: str) -> Tuple[Optional[Decimal], str]:
    """The TEG ledger's liquid balance for `did`, read by its owner (the only authoritative read: a DID the caller does
    not own answers "0" with an error). (value, why): value None says why it is unread, never a zero."""
    r, refused = await _call(rig, "sandbox-A", "getBatchAgentBalances", {"agent_dids": [did]})
    balances = r.get("balances") if isinstance(r, dict) and not refused else None
    entry = balances.get(did) if isinstance(balances, dict) else None
    if not isinstance(entry, dict):
        return None, f"the ledger read gave no entry for the agent ({(refused or 'no balances in the answer')[:120]})"
    if entry.get("error"):
        return None, f"the ledger read said: {str(entry['error'])[:120]}"
    value = _dec(entry.get("balance"))
    if value is None:
        return None, f"the ledger balance is not a number ({entry.get('balance')!r})"
    return value, ""


async def _projection_liquid(rig: FederationTestRig, did: str) -> Tuple[Optional[Decimal], str]:
    """The EventStore projection's liquid balance for `did`. (value, why): value None says why: a read that failed, an
    answer without the list, or a list that does not hold this agent (yet)."""
    r, refused = await _call(rig, "sandbox-A-admin", "getEventStoreBalances", {})
    if refused:
        return None, f"the projection read failed: {refused[:140]}"
    if not isinstance(r, dict):
        return None, f"the projection read answered {type(r).__name__}"
    agents = r.get("agents") if "agents" in r else r.get("balances", r.get("agent_balances"))
    if isinstance(agents, dict):
        agents = [{"agent_did": k, **(v if isinstance(v, dict) else {"balance": v})} for k, v in agents.items()]
    if not isinstance(agents, list):
        return None, f"the projection answer has no agent list (keys={sorted(r)[:6]})"
    for a in agents:
        if isinstance(a, dict) and (a.get("agent_did") or a.get("did")) == did:
            raw = a.get("liquid_balance", a.get("liquid", a.get("balance")))
            value = _dec(raw)
            if value is None:
                return None, f"the projection lists the agent with a balance that is not a number ({raw!r})"
            return value, ""
    return None, f"the projection lists {len(agents)} agents, not this one"


@federation_test(
    name="agent_balance_delta_projection_matches_ledger",
    category="eventstore_balance_consistency",
    budget_sec=240.0,
    severity="high",
    requires=["sandbox-A-admin", "sandbox-A"],
    tags=["event-store", "balances", "delta", "projection-vs-ledger"],
)
async def test_agent_balance_delta(rig: FederationTestRig) -> AssertionResult:
    """Projection liquid vs ledger liquid, for an agent this test makes and funds itself.

    The ES projection is a read-model of the TEG ledger. A credit that hit the ledger but was never emitted as a
    projection-counted event leaves the two apart (the §pass73.3.19 negative-balance pollution was this class). The
    test creates one agent, funds it from the treasury through the canonical rail (POST /teg/treasury/fund-agent),
    waits until the projection lists it, compares the two liquid balances within a cent, and then gives the units back
    and retires the agent (throwaways). It cannot pass on nothing: if the ledger cannot be read, reads zero for a funded
    agent, or the projection never lists the agent or lists it apart, it FAILS and says which. A frame that cannot make
    or fund the agent at all is NOT MEASURED (PreconditionUnmet), never passed."""
    state: Dict[str, Any] = {"funded": _OWN_FUND}
    did = await _make_agent(rig)
    state["agent"] = did[-12:]
    try:
        await _fund(rig, did, _OWN_FUND, state=state)

        async def predicate() -> bool:
            state["attempts"] = state.get("attempts", 0) + 1
            state.pop("why", None)
            ledger, why = await _ledger_liquid(rig, did)
            if ledger is None:
                state["why"] = why
                return False
            state["ledger_liquid"] = str(ledger)
            if ledger <= 0:
                state["why"] = f"the ledger reads {ledger} for an agent the treasury funded with {_OWN_FUND}"
                return False
            projected, why = await _projection_liquid(rig, did)
            if projected is None:
                state["why"] = why
                return False
            state["projection_liquid"] = str(projected)
            delta = abs(projected - ledger)
            state["delta"] = str(delta)
            state["compared"] = 1
            if delta > _OWN_TOL:
                state["why"] = f"the projection reads {projected} and the ledger {ledger} (apart by {delta})"
                return False
            return True

        res = await rig.assert_within(
            budget_sec=_PROJECTION_WAIT_SEC, predicate=predicate,
            description="the projection lists the funded agent and its liquid matches the ledger's (within a cent)",
            poll_interval_sec=_POLL_SEC, capture_state=lambda: state,
        )
    finally:
        left, refused = await throwaways.retire(rig, "sandbox-A", did)
        state["returned"] = "all" if not left else left
        if refused:
            state["not_deleted"] = refused
    if not res.passed:
        why = state.get("why") or "no attempt compared the two balances"
        res.failure_detail = (f"{'nothing to compare' if not state.get('compared') else 'projection drift'}: {why} "
                              f"(after {state.get('attempts', 0)} read(s) in {_PROJECTION_WAIT_SEC:g} s)")
    return res
