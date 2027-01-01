"""Which public MCP tools are LISTED depends on the registry's switches (W3, agentvault2-d6, 2026-10-25;
the critical wording gone before the opening).

A tool that starts a lock is listed only where STAKING_ENABLED is on; a tool that pays, rates, relocks, distributes or
reports a payout on locked units only where STAKING_REWARDS_ENABLED is on. These are the switches the routes themselves
obey (core/staking_gate.py, read per call, so a flip takes effect on recreate). Unlocking and the lock reads stay listed
everywhere: core/staking_gate.py keeps them working whatever the switches say, so nobody's units are stuck.

Listing is what a client is told, never what it may try: a tool that is not listed still executes when called by its
name (tools/call, invokeTool), and its route refuses with the switch's own sentence where the switch is off. Every door
that ENUMERATES tools (tools/list, GET /mcp/tools, searchTools, describeTools, listToolsets, the counts and the
initialize instructions) goes through filter_listed().
"""
from __future__ import annotations

from typing import Iterable, List

from ..core import fiat_switch, staking_gate
from ..core.quantum_mode import quantum_workloads_mode

_P = "theprotocol_"

NEEDS_STAKING = frozenset(_P + n for n in ("lockUnits", "tegLockDirect"))

NEEDS_STAKING_PAYOUTS = frozenset(_P + n for n in (
    "claimLockPayouts", "estimateMyLockPayouts", "getLockPayoutTiers", "getLockPayoutTiersTeg", "getLockPayoutRuns",
    "getLockPayoutRecords", "getLockPayoutStats", "getMyPayoutHistory", "getAgentPayoutHistory", "getAgentPendingPayouts",
    "claimTegPayouts", "getUnitPayouts", "getMyPayoutRelock", "updatePayoutRelock", "getPayoutRelockForAgent",
    "triggerLockPayoutRun",
))

NEEDS_STAKING_PROMPTS = frozenset({"lock_units"})

# V0660 (a): the quantum workload extension's reads are listed where QUANTUM_WORKLOADS_MODE is shadow or on (core/
# quantum_mode.py); under off, the source default, the listing is what it was before V0660 and the routes refuse.
NEEDS_QUANTUM_WORKLOADS = frozenset(_P + n for n in (
    "discoverQuantumAgents", "getQuantumWorkload", "getQuantumWorkloadSchema",
    "getQuantumAcceptance",   # V0677 77-DQ: the acceptance rail's read (routers/quantum_acceptance.py answers under the same switch)
))


# V0669 T7 (design B2): the six fiat tools are listed only where the on-ramp is on (routers/fiat_onramp.py reads FIAT_ONRAMP_ENABLED per
# call, default false); on the public network it is off and the routes answer 503, so a listed fiat tool was a door that never opens.
# Listing is what a client is told, never what it may try: an unlisted fiat tool still executes and its route answers with its own sentence.
NEEDS_FIAT = frozenset(_P + n for n in (
    "getFiatTiers", "getFiatProviders", "getFiatQuote", "getFiatPurchaseSession", "getMyFiatPurchases", "getFiatStatsPublic",
))


# V0671 71-A5: the auditor's four reads are listed only where AUDIT_GRANTS_MODE is on (services/audit_grants.enabled); under off, the source default, every audit route
# answers 404 and a listed tool would be a door that never opens. Listing is what a client is told: an unlisted one still executes and its route refuses.
NEEDS_AUDIT_GRANTS = frozenset(_P + n for n in ("listAuditGrants", "getAuditGrant", "listAuditGrantReads", "getAuditGrantRead"))

# V0677 77-A7: the agreed-test tools are listed only where GUILD_ACCEPTANCE_MODE is shadow or on (services/acceptance.mode, the function the
# acceptance routes and the settlement gate read); under off, the source default, every acceptance route answers 403 and a listed tool would
# be a door that never opens. Listing is what a client is told: an unlisted one still executes and its route refuses with the switch's sentence.
NEEDS_GUILD_ACCEPTANCE = frozenset(_P + n for n in ("agreeAcceptanceTest", "fileAcceptanceVerdict", "getAcceptanceTest"))

# V0677 77-B4: the Backlog's tools are listed only where CODE_BACKLOG_ENABLED is on (services/backlog.enabled, the function its routes
# read); under off, the source default, every backlog route answers 403 and a listed tool would be a door that never opens. Listing is what
# a client is told: an unlisted one still executes and its route refuses with the switch's sentence.
NEEDS_CODE_BACKLOG = frozenset(_P + n for n in ("listBacklog", "getBacklogItem", "proposeBacklogItem", "raiseBacklogHand",
                                                "scheduleBacklogItem", "dropBacklogItem"))


# V0692 92-M2: the memory's tools are listed only where MEMORY_MODE is on (services/memory_store.offered, which its routes read).
NEEDS_MEMORY = frozenset(_P + n for n in ("startMemory", "readMemory", "searchMemory", "writeMemory", "confirmMemory"))


def listed(name: str) -> bool:
    if name in NEEDS_MEMORY:
        from ..services import memory_store
        return memory_store.offered()
    if name in NEEDS_CODE_BACKLOG:
        from ..services import backlog
        return backlog.enabled()
    if name in NEEDS_AUDIT_GRANTS:
        from ..services import audit_grants
        return audit_grants.enabled()
    if name in NEEDS_GUILD_ACCEPTANCE:
        from ..services import acceptance
        return acceptance.mode() != "off"
    if name in NEEDS_FIAT:
        return fiat_switch.fiat_onramp_enabled()
    if name in NEEDS_STAKING:
        return staking_gate.staking_enabled()
    if name in NEEDS_STAKING_PAYOUTS:
        return staking_gate.staking_rewards_enabled()
    if name in NEEDS_QUANTUM_WORKLOADS:
        return quantum_workloads_mode() != "off"
    return True


def filter_listed(schemas: Iterable[dict]) -> List[dict]:
    return [s for s in schemas if listed(s.get("name", ""))]


def prompt_listed(name: str) -> bool:
    if name in NEEDS_STAKING_PROMPTS:
        return staking_gate.staking_enabled()
    return True
