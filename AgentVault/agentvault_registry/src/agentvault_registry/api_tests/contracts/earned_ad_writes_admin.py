"""Administrator writes whose effect the run reads back (order 89-MT3).

These passed on the call's own answer. Each now runs on an agent or account of the run's own and is judged by what the
database holds afterwards: an agent suspended and reinstated in bulk, a card refresh recorded in the security audit
log, and a developer's bundle quota. Everything is made and removed by the run; nothing moves value.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from agentvault_registry.api_tests.contracts.earned_agent_public import _d
from agentvault_registry.api_tests.contracts.earned_fixtures import (
    Throwaways, effect, effect_name, effect_unmeasured, lc,
)

SUSPEND = "theprotocol_bulkSuspendAgents"
REINSTATE = "theprotocol_bulkReinstateAgents"
REFRESH = "theprotocol_bulkRefreshAgentCards"
QUOTA = "theprotocol_patchDeveloperQuota"
TOOLS = (SUSPEND, REINSTATE, REFRESH, QUOTA)
REASON = "mcp-tester: suspended and reinstated by the run that made this agent"
QUOTA_SET = 7

_STATUS_SQL = "SELECT status FROM agents WHERE did = :did"
_REFRESH_AUDIT_SQL = "SELECT count(*) FROM security_audit_logs WHERE action = 'admin.agent.cards_refreshed'"
_QUOTA_SQL = "SELECT max_bundle_count FROM developer_quotas WHERE developer_id = :id"


async def _read(bag: Any, outcomes: Dict[str, dict], tool: str, sql: str, **params: Any) -> Any:
    """The database's value after a write, or None with the row marked not measured."""
    value, why = await lc()._target_db(bag, sql, params)
    if why:
        effect_unmeasured(outcomes, tool, f"the target's database could not be read back ({why})")
        return False, None
    return True, value


def _entry(answer: Any, key: str, did: str) -> Optional[dict]:
    return next((r for r in _d(answer).get("results") or [] if isinstance(r, dict) and r.get(key) == did), None)


def _fault(outcomes: Dict[str, dict], tool: str, sentence: str) -> None:
    lc()._bugfind(outcomes, effect_name(tool), "admin", f"{tool.removeprefix('theprotocol_')}: {sentence}")


async def _bulk(bag: Any, parse: Any, outcomes: Dict[str, dict], did: str) -> None:
    for tool, args, wanted in ((SUSPEND, {"agent_dids": [did], "reason": REASON}, "suspended"),
                               (REINSTATE, {"agent_dids": [did]}, "active")):
        ok, answer = await effect(bag, parse, tool, args, outcomes)
        if not ok:
            continue
        entry = _entry(answer, "did", did)
        if entry is None or entry.get("status") != "succeeded" or _d(answer).get("succeeded") != 1:
            _fault(outcomes, tool, f"the one agent asked for reads {entry} in the answer")
            continue
        read, status = await _read(bag, outcomes, tool, _STATUS_SQL, did=did)
        if read and status != wanted:
            _fault(outcomes, tool, f"it answered succeeded and the agent's status in the database is {status!r}, "
                                   f"not {wanted!r}")


async def _refresh(bag: Any, parse: Any, outcomes: Dict[str, dict], did: str) -> None:
    read, before = await _read(bag, outcomes, REFRESH, _REFRESH_AUDIT_SQL)
    if not read:
        return
    ok, answer = await effect(bag, parse, REFRESH, {"agent_dids": [did]}, outcomes)
    if not ok:
        return
    if _d(answer).get("requested") != 1 or _entry(answer, "agent_did", did) is None:
        _fault(outcomes, REFRESH, "the answer does not name the one agent asked for")
        return
    read, after = await _read(bag, outcomes, REFRESH, _REFRESH_AUDIT_SQL)
    if read and int(after or 0) <= int(before or 0):
        _fault(outcomes, REFRESH, "it answered for the agent and the security audit log holds no new record of it")


async def _quota(bag: Any, parse: Any, outcomes: Dict[str, dict], developer_id: int) -> None:
    ok, answer = await effect(bag, parse, QUOTA, {
        "developer_id": developer_id,
        "quota_updates": {"max_bundle_count": QUOTA_SET, "custom_quota_reason": "mcp-tester: set by the run"}}, outcomes)
    if not ok:
        return
    if _d(answer).get("updated") is False:
        _fault(outcomes, QUOTA, f"it answered that nothing was updated ({_d(answer).get('reason')})")
        return
    read, held = await _read(bag, outcomes, QUOTA, _QUOTA_SQL, id=developer_id)
    if read and str(held) != str(QUOTA_SET):
        _fault(outcomes, QUOTA, f"it answered 2xx and the database holds max_bundle_count {held!r}, not {QUOTA_SET}")


async def lifecycle_writes_admin(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    if getattr(bag, "rpc_admin", None) is None:
        for tool in TOOLS:
            effect_unmeasured(outcomes, tool, "this flow carries no admin bridge (bag.rpc_admin)")
        return
    own = Throwaways(rpc, parse, bag, "writes")
    try:
        dev = await own.developer("writes")
        if dev.get("why"):
            for tool in TOOLS:
                effect_unmeasured(outcomes, tool, f"no throwaway account: {dev['why']}")
            return
        await _quota(bag, parse, outcomes, dev["developer_id"])
        agent = await own.agent(dev, "a")
        if agent.get("why"):
            for tool in (SUSPEND, REINSTATE, REFRESH):
                effect_unmeasured(outcomes, tool, f"no throwaway agent: {agent['why']}")
            return
        await _bulk(bag, parse, outcomes, agent["did"])
        await _refresh(bag, parse, outcomes, agent["did"])
    finally:
        await own.close()


LIFECYCLES = [{"name": "earn_writes_admin", "makes": True, "runner": lifecycle_writes_admin, "needs": ("target_db",)}]
