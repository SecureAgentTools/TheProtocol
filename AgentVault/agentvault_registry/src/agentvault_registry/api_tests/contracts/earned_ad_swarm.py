"""The swarm scanner's exclusion and settings tools and a forensic finding's state, on subjects of the run's own.

earn_swarm_scanner     addSwarmExclusion and removeSwarmExclusion on an agent of the run's own, each read back through
                       getSwarmScannerSettings; setSwarmScannerSettings saves one day more of retention, read back the
                       same way, and the run's own version is then removed from the database, so the settings in force
                       are those from before.
earn_forensic_finding  a finding of the run's own (source 'mcp_tester', severity 'low': no scanner alerts for it) is
                       written into the database, acked through setForensicFindingState, read back through
                       getForensicFindings, and removed.

Both change a network-wide setting or write to the database, so they run only where the target itself states "sandbox"
(sandbox_stated); elsewhere every row is NOT MEASURED with the reason. What they write is marked 'mcp-tester:' (a finding
by its source), and each run first removes what an interrupted run left, so that retention does not grow by a day a run.
"""
from __future__ import annotations

import secrets
from typing import Any, Dict, List, Optional, Tuple

from agentvault_registry.api_tests.contracts.earned_agent_public import _d, _db_write, sandbox_stated
from agentvault_registry.api_tests.contracts.earned_fixtures import (
    Throwaways, effect, effect_name, effect_unmeasured, lc,
)

ADD = "theprotocol_addSwarmExclusion"
REMOVE = "theprotocol_removeSwarmExclusion"
SET = "theprotocol_setSwarmScannerSettings"
SETTINGS = "theprotocol_getSwarmScannerSettings"
STATE = "theprotocol_setForensicFindingState"
FINDINGS = "theprotocol_getForensicFindings"

MARK = "mcp-tester:"
CONFIG_LEFTOVERS_SQL = "DELETE FROM swarm_config WHERE note LIKE 'mcp-tester:%'"
FINDING_LEFTOVERS_SQL = "DELETE FROM forensic_findings WHERE source = 'mcp_tester'"
FINDING_SQL = ("INSERT INTO forensic_findings (finding_key, source, severity, title, detail, count) "
               "VALUES (:k, 'mcp_tester', 'low', :t, :d, 1)")
FINDING_REMOVE_SQL = "DELETE FROM forensic_findings WHERE finding_key = :k AND source = 'mcp_tester'"
MOST_DAYS = 60                                                   # the scanner takes a retention of 2 to 60 days


# ── what each answer must say (pure: tests/test_mcp_swarm_lifecycles.py feeds them wrong answers) ─────────────────────


def added_problem(answer: Any, did: str, reason: str) -> Optional[str]:
    """addSwarmExclusion: the row it wrote."""
    a = _d(answer)
    if not isinstance(a.get("id"), int):
        return "the answer names no exclusion id"
    if a.get("kind") != "agent" or a.get("value") != did or a.get("reason") != reason:
        return f"the row reads kind {a.get('kind')!r}, value {a.get('value')!r}, reason {a.get('reason')!r}: not the one added"
    return None


def listed_problem(exclusions: List[Any], exclusion_id: int, did: str) -> Optional[str]:
    """The settings read after the add: the row is listed once, for that agent."""
    mine = [x for x in exclusions if _d(x).get("id") == exclusion_id]
    if len(mine) != 1 or mine[0].get("value") != did:
        return f"read back, the exclusions hold id {exclusion_id} {len(mine)} time(s): not the agent's one row"
    return None


def removed_problem(answer: Any, exclusion_id: int, did: str) -> Optional[str]:
    """removeSwarmExclusion: the row it took away."""
    a = _d(_d(answer).get("removed"))
    if a.get("id") != exclusion_id or a.get("value") != did:
        return f"the answer says it removed id {a.get('id')!r} ({a.get('value')!r}), not {exclusion_id}"
    return None


def gone_problem(exclusions: List[Any], exclusion_id: int, did: str) -> Optional[str]:
    if any(_d(x).get("id") == exclusion_id or _d(x).get("value") == did for x in exclusions):
        return "read back, the agent is still left out"
    return None


def saved_problem(answer: Any, changes: Dict[str, Any], days: int) -> Optional[str]:
    """setSwarmScannerSettings: the new version, the changes it holds and the settings they give."""
    a = _d(answer)
    if not isinstance(a.get("version"), int):
        return "the answer names no version"
    if sorted(_d(a.get("changes"))) != sorted(changes) or _d(a.get("changes")).get("retention_days") != days:
        return f"the version holds {sorted(_d(a.get('changes')))} with retention {_d(a.get('changes')).get('retention_days')!r}"
    if _d(a.get("config")).get("retention_days") != days:
        return f"the settings it gives read retention {_d(a.get('config')).get('retention_days')!r}, not {days}"
    return None


def read_saved_problem(settings: Dict[str, Any], version: int, days: int, note: str) -> Optional[str]:
    """The settings read after the save: that version is in force, with that note."""
    newest = _d((settings.get("versions") or [{}])[0])
    if settings.get("version") != version or newest.get("version") != version:
        return f"read back, version {settings.get('version')!r} is in force, not {version}"
    if _d(settings.get("config")).get("retention_days") != days:
        return f"read back, retention reads {_d(settings.get('config')).get('retention_days')!r}, not {days}"
    if newest.get("note") != note:
        return f"read back, the version's note reads {newest.get('note')!r}"
    return None


def restored_problem(before: Dict[str, Any], after: Dict[str, Any]) -> Optional[str]:
    """The settings in force are those from before the run."""
    if after.get("version") != before.get("version") or after.get("config") != before.get("config"):
        return (f"version {after.get('version')!r} is in force (before: {before.get('version')!r}) with retention "
                f"{_d(after.get('config')).get('retention_days')!r} (before: "
                f"{_d(before.get('config')).get('retention_days')!r})")
    return None


def acked_problem(answer: Any, key: str, note: str) -> Optional[str]:
    """setForensicFindingState: the finding's new state."""
    a = _d(answer)
    if a.get("finding_key") != key or a.get("status") != "acked":
        return f"the answer reads finding {a.get('finding_key')!r}, status {a.get('status')!r}: not the ack just made"
    if a.get("note") != note or not a.get("acked_at"):
        return f"the answer reads note {a.get('note')!r}, acked_at {a.get('acked_at')!r}"
    return None


def read_finding_problem(listed: Any, key: str, note: str) -> Optional[str]:
    """The inbox filtered by the new state holds the finding, with the note."""
    rows = _d(listed).get("findings")
    mine = [x for x in rows if _d(x).get("finding_key") == key] if isinstance(rows, list) else []
    if len(mine) != 1:
        return f"the acked findings hold it {len(mine)} time(s)"
    if mine[0].get("status") != "acked" or mine[0].get("note") != note:
        return f"read back, it is {mine[0].get('status')!r} with note {mine[0].get('note')!r}"
    return None


# ── reads and the guard ───────────────────────────────────────────────────────────────────────────────────────────


def _bug(outcomes: Dict[str, dict], tool: str, why: str) -> None:
    lc()._bugfind(outcomes, effect_name(tool), "admin_effect", f"{tool.replace('theprotocol_', '')}: {why}")


def _nm(outcomes: Dict[str, dict], tools: Tuple[str, ...], why: str) -> None:
    for tool in tools:
        if effect_name(tool) not in outcomes:
            effect_unmeasured(outcomes, tool, why)


async def _not_stageable(rpc: Any, parse: Any, bag: Any) -> str:
    """Why this target takes no fixture of the kind these two lifecycles make, or ""."""
    if getattr(bag, "rpc_admin", None) is None:
        return "this flow carries no admin bridge (bag.rpc_admin)"
    ok, body, code = await rpc("theprotocol_getPublicRegistryConfig", {}, jwt=bag.developer_jwt, timeout=30)
    staged, why = sandbox_stated(bool(ok), code, _d(parse(body)) if ok else None)
    return "" if staged else ("the step changes a network-wide setting or writes to the database, so only where the "
                              f"target itself states 'sandbox': {why}")


async def _settings(bag: Any, parse: Any) -> Tuple[Optional[Dict[str, Any]], str]:
    """getSwarmScannerSettings as (the settings, the exclusions), or why it could not be read."""
    ok, body, code = await bag.rpc_admin(SETTINGS, {}, jwt=bag.developer_jwt, timeout=30)
    a = _d(parse(body)) if ok else {}
    settings, exclusions = _d(a.get("settings")), _d(a.get("exclusions")).get("exclusions")
    if not isinstance(settings.get("config"), dict) or not isinstance(exclusions, list):
        return None, f"getSwarmScannerSettings answered HTTP {code} without the settings and the exclusions"
    return {"settings": settings, "exclusions": exclusions}, ""


# ── the lifecycles ────────────────────────────────────────────────────────────────────────────────────────────────


async def _exclusion(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    """An agent of the run's own left out and counted again."""
    t = Throwaways(rpc, parse, bag, "swarm")
    excl_id: Optional[int] = None
    try:
        dev = await t.developer("swarm-owner")
        agent = {"why": dev.get("why")} if dev.get("why") else await t.agent(dev, "left-out")
        if agent.get("why"):
            return _nm(outcomes, (ADD, REMOVE), f"no agent of the run's own to leave out ({agent['why']})")
        did = agent["did"]
        reason = f"{MARK} the run's own agent, counted again at its end {secrets.token_hex(4)}"
        ok, added = await effect(bag, parse, ADD, {"kind": "agent", "value": did, "reason": reason}, outcomes,
                                 check=lambda a: added_problem(a, did, reason))
        excl_id = added.get("id") if isinstance(added.get("id"), int) else None
        if ok:
            state, why = await _settings(bag, parse)
            problem = why or listed_problem(state["exclusions"], excl_id, did)
            if problem:
                _bug(outcomes, ADD, problem)
        if excl_id is None:
            return _nm(outcomes, (REMOVE,), "no exclusion of the run's own to remove (see addSwarmExclusion's row)")
        ok, _removed = await effect(bag, parse, REMOVE, {"exclusion_id": excl_id}, outcomes,
                                    check=lambda a: removed_problem(a, excl_id, did))
        if ok:
            state, why = await _settings(bag, parse)
            problem = why or gone_problem(state["exclusions"], excl_id, did)
            if problem:
                _bug(outcomes, REMOVE, problem)
            else:
                excl_id = None
    finally:
        if excl_id is not None:                                  # not read as gone: asked once more, then left to the next run
            await bag.rpc_admin(REMOVE, {"exclusion_id": excl_id}, jwt=bag.developer_jwt, timeout=30)
        await t.close()


async def _one_day_more(bag: Any, parse: Any, outcomes: Dict[str, dict], before: Dict[str, Any]) -> None:
    """A version with one day more of retention, read back, then removed."""
    days = _d(before.get("config")).get("retention_days")
    if not isinstance(days, int) or days >= MOST_DAYS:
        return _nm(outcomes, (SET,), f"retention reads {days!r}: one day more is no value the scanner takes, and one "
                                     f"day less would let it drop what it keeps")
    versions = before.get("versions") or []
    changes = {**_d(_d(versions[0]).get("config") if versions else {}), "retention_days": days + 1}
    note = f"{MARK} one day more, removed again {secrets.token_hex(4)}"
    try:
        ok, saved = await effect(bag, parse, SET, {"changes": changes, "note": note}, outcomes,
                                 check=lambda a: saved_problem(a, changes, days + 1))
        if ok:
            state, why = await _settings(bag, parse)
            problem = why or read_saved_problem(state["settings"], saved["version"], days + 1, note)
            if problem:
                _bug(outcomes, SET, problem)
    finally:
        _n, why_db = await _db_write(bag, CONFIG_LEFTOVERS_SQL, {})
        state, why = await _settings(bag, parse)
        problem = why_db or why or restored_problem(before, state["settings"])
        if problem:
            _bug(outcomes, SET, f"the settings from before the run are not back: {problem}")


async def lifecycle_earn_swarm_scanner(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    """The module docstring's earn_swarm_scanner."""
    tools = (ADD, REMOVE, SET)
    why = await _not_stageable(rpc, parse, bag)
    if why:
        return _nm(outcomes, tools, why)
    _n, why_db = await _db_write(bag, CONFIG_LEFTOVERS_SQL, {})
    if why_db:
        return _nm(outcomes, tools, f"the target's database could not be written ({why_db})")
    state, why = await _settings(bag, parse)
    if state is None:
        return _nm(outcomes, tools, why)
    for x in state["exclusions"]:                                # what an interrupted run left
        if str(_d(x).get("reason") or "").startswith(MARK):
            await bag.rpc_admin(REMOVE, {"exclusion_id": x.get("id")}, jwt=bag.developer_jwt, timeout=30)
    await _exclusion(rpc, parse, bag, outcomes)
    await _one_day_more(bag, parse, outcomes, state["settings"])


async def lifecycle_earn_forensic_finding(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    """The module docstring's earn_forensic_finding."""
    why = await _not_stageable(rpc, parse, bag)
    if why:
        return _nm(outcomes, (STATE,), why)
    _n, why_db = await _db_write(bag, FINDING_LEFTOVERS_SQL, {})
    if why_db:
        return _nm(outcomes, (STATE,), f"the target's database could not be written ({why_db})")
    key = f"mcp_tester:{secrets.token_hex(8)}"
    n, why_db = await _db_write(bag, FINDING_SQL, {"k": key, "t": "MCP tester: a finding of its own",
                                                   "d": "Written by the MCP tester and removed after its run."})
    if why_db or n != 1:
        return _nm(outcomes, (STATE,), f"no finding of the run's own could be written ({why_db or n})")
    try:
        note = f"{MARK} seen {secrets.token_hex(4)}"
        ok, _answer = await effect(bag, parse, STATE, {"finding_key": key, "state": "acked", "note": note}, outcomes,
                                   check=lambda a: acked_problem(a, key, note))
        if ok:
            ok_l, body, code = await bag.rpc_admin(FINDINGS, {"status": "acked"}, jwt=bag.developer_jwt, timeout=30)
            problem = (read_finding_problem(parse(body), key, note) if ok_l
                       else f"the findings could not be read back (HTTP {code})")
            if problem:
                _bug(outcomes, STATE, problem)
    finally:
        n, why_db = await _db_write(bag, FINDING_REMOVE_SQL, {"k": key})
        if why_db or n != 1:
            _bug(outcomes, STATE, f"the run's finding {key} could not be removed ({why_db or n})")


LIFECYCLES: List[Dict[str, Any]] = [
    {"name": "earn_swarm_scanner", "makes": True, "runner": lifecycle_earn_swarm_scanner, "needs": ("target_db",)},
    {"name": "earn_forensic_finding", "runner": lifecycle_earn_forensic_finding, "needs": ("target_db",)},
]
