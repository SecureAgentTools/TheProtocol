"""Writes by an account or an agent of the run's own, each judged by what another call shows afterwards (order 89-MT3).

These passed on their own answer. Nothing here touches anyone else: the account and its agents are made by the run,
the units come from the treasury and go back to it when the run clears its agents away, and every transfer is between
the run's own two agents.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Collection, Dict, Iterable, List, Optional, Tuple

from agentvault_registry.api_tests.contracts.earned_agent_public import _d, _rest
from agentvault_registry.api_tests.contracts.earned_ad_writes_admin import _fault, _read
from agentvault_registry.api_tests.contracts.earned_fixtures import (DONE, REFUSED, UNKNOWN, Throwaways, call_verdict,
                                                                    effect_name, effect_unmeasured, lc, said)


def _tool_named(name: str) -> str:
    return "theprotocol_" + name


PREFS, INVOKE = _tool_named("updateNotificationPrefs"), _tool_named("invokeTool")
ENABLE, DISABLE, REMOVE_MEMBER = _tool_named("enableToolset"), _tool_named("disableToolset"), _tool_named("removeTeamMember")
IMPORT, HEARTBEAT, RESTORE = _tool_named("importAgent"), _tool_named("agentHeartbeat"), _tool_named("restoreBundle")
DOWNLOAD, DELETE_BUNDLE = _tool_named("downloadBundle"), _tool_named("deleteBundle")
SCHEDULE, UNSCHEDULE = _tool_named("createAttestationSchedule"), _tool_named("disableMyAttestationSchedule")
SEND, SYSTEM = _tool_named("smartSend"), _tool_named("tegSystemTransfer")
SIGNAL, TEG_SIGNAL = _tool_named("applyReputationSignal"), _tool_named("tegReputationSignal")
TEG_LOCK, TEG_UNLOCK, UNLOCK = _tool_named("tegLockDirect"), _tool_named("tegUnlockDirect"), _tool_named("unlockUnits")
WITHDRAW, RELEASE, REVOKE = _tool_named("withdrawTegDispute"), _tool_named("releasePaymentById"), _tool_named("oauthRevoke")

ACCOUNT_TOOLS = (PREFS, INVOKE, ENABLE, DISABLE, REMOVE_MEMBER)
AGENT_TOOLS = (IMPORT, HEARTBEAT, SCHEDULE, UNSCHEDULE, RESTORE, DOWNLOAD, DELETE_BUNDLE)
MONEY_TOOLS = (SEND, SYSTEM, SIGNAL, TEG_SIGNAL, TEG_LOCK, TEG_UNLOCK, UNLOCK, WITHDRAW, RELEASE, REVOKE)

FUNDS = "40"                        # what the run's agent is given: two stakes of 10 and a few single units
STAKE = "10"
GROUP = "guild"                     # a toolset that is not on by default
TOL = 1e-6

_PREF_SQL = ("SELECT enabled FROM developer_notification_prefs WHERE developer_id = :d AND type_key = '*' "
             "AND channel = 'email'")
# a removed member keeps an inactive row
_MEMBER_SQL = "SELECT count(*) FROM team_members WHERE team_id = :t AND developer_id = :d AND is_active"
_ACTIVE_SQL = "SELECT count(*) FROM agents WHERE did = :did AND last_active_at > now() - interval '5 minutes'"
_RESERVATION_SQL = "SELECT status FROM a2a_payment_authorizations WHERE id = :id"


def _float(value: Any) -> Optional[float]:
    try:
        return float(str(value))
    except ValueError:
        return None


# 90-MZ: the statuses that say "you may not" to somebody without the right. A route that hides what is not the caller's
# answers 404, and a row that knows it says so with MAY_NOT_OR_HIDDEN.
MAY_NOT = frozenset({401, 403})
MAY_NOT_OR_HIDDEN = frozenset({401, 403, 404})
# fileAcceptanceVerdict alone: its caller only carries a verdict and the signature is the right, so a verdict signed by somebody
# other than the agreed checker is refused 409 for what it carries, never 403 for who carries it. Held only with the door's word.
NOT_THE_SIGNER = frozenset({409})
# acceptOrgInvitation alone: an invitation sent to another address is refused 400, as a malformed one is
# (services/organization_service.accept_invitation). Held only with the door's words.
NOT_THE_INVITEE = frozenset({400})
# castCommonsBallot alone: a member's ballot for its own developer's submission is refused 422 own_submission, as a ballot
# that breaks a rule of its shape is (services/commons). 91-MT: held only with the door's word.
OWN_SUBMISSION = frozenset({422})
# guildSetOrderRoom alone: the poster naming a room it does not take part in is refused 422 room_id, as a room_id that names no
# conversation is (routers/guild._name_order_room). 91-MT: held only with the door's words.
NOT_IN_THE_ROOM = frozenset({422})


def who_needs_words(who: Collection[int], words: str) -> None:
    """90-MZ: a set whose status alone says nothing of who asked (neither 401 nor 403: NOT_THE_SIGNER, NOT_THE_INVITEE) is
    held only with the door's own words. not_for_who and earned_fixtures.by_another keep it."""
    if not (set(who) & {401, 403}) and not words:
        raise ValueError("a status set without 401 or 403 is held only with the door's own words")


def whole_answer(answer: Any) -> str:
    """90-MV: the whole answer as text, where the door's words are looked for. said() cuts at 160 characters, and an
    administrator's envelope (status_code, endpoint with an id, method) puts the route's own words past that; said() is
    kept for the sentence a row writes, the whole answer is never written."""
    if answer in (None, {}, [], ""):
        return ""
    raw = answer.get("_text") if isinstance(answer, dict) else answer
    parts = (raw if isinstance(raw, str) else "", json.dumps(answer, default=str, ensure_ascii=False), said(answer))
    return " ".join(p for p in parts if p)


def not_for_who(status: Optional[int], text: str, who: Collection[int], words: str = "",
                whole: Optional[str] = None) -> Optional[str]:
    """90-MZ, the one rule every who-may row keeps (must_refuse here, compared_acts._refused, mcp_lifecycles._not_for_who):
    why a refusal of `status` that said `text` says nothing about who asked, or None when it does. A status outside `who`
    (409 for the state, 402 for the balance, 400) says nothing about who asked; nor does a refusal without `words`, the door's
    own sentence, where a gate ahead of it answers the same status for another reason. A set without 401 or 403 is never
    held without the door's words (who_needs_words). 90-MV: the words are looked for in `whole` (whole_answer) where it is
    given, as well as in `text`, which is the short sentence the row writes."""
    who_needs_words(who, words)
    heard = text if whole is None else f"{text} {whole}"
    if status not in who or (words and words not in heard):
        return f"refused, but not for who asked (HTTP {status}: {text[:120] or 'no words'})"
    return None


class _Run:
    """One lifecycle's calls as its own account: a setup call records nothing, a write records its effect row."""

    def __init__(self, rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]):
        self.rpc, self.parse, self.bag, self.outcomes = rpc, parse, bag, outcomes
        self.own = Throwaways(rpc, parse, bag, "writes")
        self.jwt = ""
        self.tag = uuid.uuid4().hex[:8]

    async def call(self, tool: str, args: Dict[str, Any]) -> Tuple[bool, dict]:
        ok, body, _code = await self.rpc(tool if tool.startswith("theprotocol_") else _tool_named(tool), args,
                                         jwt=self.jwt, timeout=40)
        answer = self.parse(body) if isinstance(body, dict) else {}
        return bool(ok), answer if isinstance(answer, dict) else {}

    async def asked(self, tool: str, args: Dict[str, Any]) -> Tuple[str, dict, str]:
        """(DONE, REFUSED or UNKNOWN, the answer, the HTTP status) of a call whose refusal is a claim."""
        ok, body, code = await self.rpc(tool if tool.startswith("theprotocol_") else _tool_named(tool), args,
                                        jwt=self.jwt, timeout=40)
        answer = self.parse(body) if isinstance(body, dict) else {}
        answer = answer if isinstance(answer, dict) else {}
        return call_verdict(bool(ok), body, answer, code), answer, str(code)

    async def write(self, tool: str, args: Dict[str, Any]) -> Tuple[bool, dict]:
        return await lc()._admin_effect(self.rpc, self.parse, tool, args, self.jwt, self.outcomes)

    async def db(self, tool: str, sql: str, **params: Any) -> Tuple[bool, Any]:
        return await _read(self.bag, self.outcomes, tool, sql, **params)

    def fault(self, tool: str, sentence: str) -> None:
        _fault(self.outcomes, tool, sentence)
        self.outcomes[effect_name(tool)]["skip_reason"] = None      # a fault was measured: it outranks a part that was not

    def skip(self, tools: Iterable[str], why: str) -> None:
        for tool in tools:
            if "BUG-FIND" not in str((self.outcomes.get(effect_name(tool)) or {}).get("fail_reason")):
                effect_unmeasured(self.outcomes, tool, why)

    def unsaid(self, tool: str, what: str, code: Any) -> None:
        self.skip((tool,), f"{what} was not measured: no refusal and no plain answer came back (HTTP {code or 'none'})")

    def must_refuse(self, tool: str, verdict: str, code: Any, done_is: str, what: str,
                    who: Optional[Collection[int]] = None, answer: Any = None, words: str = "") -> bool:
        """True when it was refused. Done is the fault; anything else leaves the row not measured. 90-MZ: `who` is given
        where somebody without the right asks: the statuses that say "you may not" (MAY_NOT, or MAY_NOT_OR_HIDDEN).
        A refusal with another status (409 for the state, 402 for the balance, 400) is red: it says nothing about who
        asked. `words` is the door's own sentence for that caller, where a gate ahead of it answers the same status for
        another reason (a permission, a bond): a refusal without them is red as well. A refusal that names no status is
        not measured. A second press keeps the rule without `who`. The rule itself: not_for_who."""
        if verdict == DONE:
            self.fault(tool, done_is)
        elif verdict == UNKNOWN:
            self.unsaid(tool, what, code)
        elif who is not None:
            status = int(code) if str(code or "").isdigit() else None
            if status is None:
                self.unsaid(tool, f"{what} (the refusal named no status)", code)
                return False
            why = not_for_who(status, said(answer) if answer else "", who, words, whole_answer(answer))
            if why:
                self.fault(tool, why)
                return False
        return verdict == REFUSED

    async def account(self, tools: Iterable[str]) -> Optional[dict]:
        dev = await self.own.developer("writes")
        if dev.get("why"):
            self.skip(tools, f"no throwaway account: {dev['why']}")
            return None
        self.jwt = dev["access_token"]
        return dev

    async def agents(self, dev: dict, labels: str, tools: Iterable[str]) -> Optional[List[dict]]:
        made = []
        for label in labels:
            agent = await self.own.agent(dev, label)
            if agent.get("why"):
                self.skip(tools, f"no throwaway agent: {agent['why']}")
                return None
            made.append(agent)
        return made


# ── the account ─────────────────────────────────────────────────────────────────────────────────────────────────────


async def _prefs(run: _Run, dev_id: int) -> None:
    """The preference is switched off by the tool itself and on again through invokeTool."""
    row = {"type_key": "*", "channel": "email"}
    for tool, args, wanted in (
            (PREFS, {"rows": [{**row, "enabled": False}]}, False),
            (INVOKE, {"name": PREFS, "arguments": {"rows": [{**row, "enabled": True}]}}, True)):
        ok, _answer = await run.write(tool, args)
        if not ok:
            continue
        read, held = await run.db(tool, _PREF_SQL, d=dev_id)
        if read and (held is None or (held in (True, 1, "t", "true")) is not wanted):
            run.fault(tool, f"it answered 2xx and the database holds enabled={held!r}, not {wanted}")


async def _toolsets(run: _Run) -> None:
    for tool, wanted in ((ENABLE, True), (DISABLE, False)):
        ok, _answer = await run.write(tool, {"toolsets": [GROUP]})
        if not ok:
            continue
        listed, answer = await run.call("listToolsets", {})
        entry = next((x for x in answer.get("toolsets") or [] if isinstance(x, dict) and x.get("name") == GROUP), None)
        if not listed or entry is None or "enabled" not in entry:
            run.skip((tool,), "listToolsets does not say for this session what is enabled")
        elif bool(entry["enabled"]) is not wanted:
            run.fault(tool, f"it answered 2xx and listToolsets reads {GROUP} enabled={entry['enabled']!r}")


async def _team(run: _Run, dev_id: int) -> None:
    _ok, org = await run.call("createOrganization", {"name": f"mcp-fixture-writes-{run.tag}",
                                                     "description": "The MCP tester's throwaway organization."})
    org_id = str(org.get("id") or "")                 # the tools take ids as text
    if not org_id:
        run.skip((REMOVE_MEMBER,), f"no throwaway organization could be made ({said(org)})")
        return
    team_id = None
    try:
        _ok, team = await run.call("createOrganizationTeam", {"org_id": org_id, "name": "mcp-fixture"})
        team_id = str(team.get("id") or "")
        if not team_id:
            run.skip((REMOVE_MEMBER,), f"no team could be made ({said(team)})")
            return
        _ok, added = await run.call("addTeamMember", {"org_id": org_id, "team_id": team_id, "developer_id": dev_id,
                                                      "role": "member"})
        read, before = await run.db(REMOVE_MEMBER, _MEMBER_SQL, t=team_id, d=dev_id)
        if not read:
            return
        if int(before or 0) != 1:
            run.skip((REMOVE_MEMBER,), f"the member could not be added to the team ({said(added)})")
            return
        ok, _answer = await run.write(REMOVE_MEMBER, {"org_id": org_id, "team_id": team_id, "developer_id": dev_id})
        if not ok:
            return
        read, after = await run.db(REMOVE_MEMBER, _MEMBER_SQL, t=team_id, d=dev_id)
        if read and int(after or 0) != 0:
            run.fault(REMOVE_MEMBER, "it answered 2xx and the member is still in the team")
    finally:
        if team_id:
            await run.call("deleteOrganizationTeam", {"org_id": org_id, "team_id": team_id})
        await run.call("deleteOrganization", {"org_id": org_id})


async def lifecycle_writes_account(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    run = _Run(rpc, parse, bag, outcomes)
    try:
        dev = await run.account(ACCOUNT_TOOLS)
        if dev is None:
            return
        await _prefs(run, dev["developer_id"])
        await _toolsets(run)
        await _team(run, dev["developer_id"])
    finally:
        await run.own.close()


# ── the agent ───────────────────────────────────────────────────────────────────────────────────────────────────────


async def _heartbeat(run: _Run, agent: dict) -> None:
    ok, _answer = await run.write(HEARTBEAT, {"agent_jwt": agent["agent_jwt"]})
    if ok:
        read, active = await run.db(HEARTBEAT, _ACTIVE_SQL, did=agent["did"])
        if read and int(active or 0) != 1:
            run.fault(HEARTBEAT, "it was acknowledged and the database shows no activity of the agent just now")


async def _stands(run: _Run, tool: str, did: str, dev_id: int) -> None:
    """The agent a write says it made is read back, and is this account's; it is adopted to be cleared away."""
    ok, agent = await run.call("getAgentByDID", {"did": did})
    if not ok or agent.get("did") != did:
        run.fault(tool, f"it names an agent it made and reading that agent gives {said(agent)}")
        return
    run.own.adopt(did, run.jwt)
    if str(agent.get("creator_developer_id")) != str(dev_id):
        run.fault(tool, "the agent it made belongs to another account than the one that asked")


async def _import(run: _Run, agent: dict, dev_id: int) -> None:
    ok, export = await run.call("exportAgentDev", {"agent_did": agent["did"]})
    if not ok or "agent" not in export:
        run.skip((IMPORT,), f"the run's agent could not be exported ({said(export)})")
        return
    ok, answer = await run.write(IMPORT, {"agent_config": export, "options": {"conflict_resolution": "rename"}})
    if not ok:
        return
    did = answer.get("agent_did")
    if answer.get("success") is not True or not did or did == agent["did"]:
        run.fault(IMPORT, f"an import under a new name answers success={answer.get('success')!r} and no new agent")
        return
    await _stands(run, IMPORT, did, dev_id)


async def _schedules(run: _Run, agent: dict) -> None:
    jwt = {"agent_jwt": agent["agent_jwt"]}
    _ok, circuits = await run.call("getCircuits", {})
    circuit = next((c.get("circuit_id") for c in circuits.get("circuits") or []
                    if isinstance(c, dict) and c.get("status") == "active"), None)
    if not circuit:
        run.skip((SCHEDULE, UNSCHEDULE), "the registry lists no active circuit to schedule")
        return

    async def listed(sid: Any) -> Tuple[bool, Optional[dict]]:
        ok, answer = await run.call("listMyAttestationSchedules", jwt)
        return ok, next((i for i in answer.get("items") or [] if isinstance(i, dict) and i.get("id") == sid), None)

    ok, made = await run.write(SCHEDULE, {**jwt, "circuit_id": circuit, "interval_hours": 24})
    sid = made.get("id")
    if not ok or sid is None:
        run.skip((UNSCHEDULE,), "no schedule was made to disable")
        return
    read, item = await listed(sid)
    if not read or item is None or item.get("enabled") is not True or item.get("interval_hours") != 24:
        run.fault(SCHEDULE, f"it answered schedule {sid} and the agent's list shows {item}")
    ok, _answer = await run.write(UNSCHEDULE, {**jwt, "schedule_id": sid})
    if ok:
        read, item = await listed(sid)
        if not read or (item is not None and item.get("enabled") is not False):
            run.fault(UNSCHEDULE, "it answered disabled and the agent's list still shows the schedule enabled")


async def _bundle_row(run: _Run, rid: str) -> Tuple[bool, Optional[dict]]:
    """(the owner's list was read, the bundle's row in it or None)."""
    ok, answer = await run.call("getMyAgentBundles", {"limit": 100})
    rows = answer.get("bundles")
    if not ok or not isinstance(rows, list):
        return False, None
    return True, next((r for r in rows if isinstance(r, dict) and str(r.get("id")) == rid), None)


async def _download(run: _Run, rid: str, name: str) -> None:
    """A download by the public name counts once in the owner's list (services/bundles download_bytes)."""
    read, row = await _bundle_row(run, rid)
    before = row.get("download_count") if read and row else None
    ok, _answer = await run.write(DOWNLOAD, {"bundle_id": name})
    if not ok:
        return
    read, row = await _bundle_row(run, rid)
    after = row.get("download_count") if read and row else None
    if not isinstance(before, int) or not isinstance(after, int):
        run.skip((DOWNLOAD,), f"the owner's list did not show the bundle's download count before and after ({before!r}, {after!r})")
    elif after != before + 1:
        run.fault(DOWNLOAD, f"a download by the public name {name} answered and the owner's list counts {after} downloads, "
                            f"not {before + 1}")


async def _restored(run: _Run, agent: dict, dev_id: int, name: str) -> None:
    ok, answer = await run.write(RESTORE, {"bundle_id": name, "conflict_resolution": "rename"})
    if not ok:
        return
    made = [a if isinstance(a, str) else _d(a).get("agent_did") or _d(a).get("did")
            for a in answer.get("produced_agents") or []]
    if answer.get("success") is not True or not made or not all(made) or agent["did"] in made:
        run.fault(RESTORE, f"a restore under new names answers success={answer.get('success')!r} and no new agent")
        return
    for did in made:
        await _stands(run, RESTORE, did, dev_id)


async def _deleted(run: _Run, rid: str, name: str) -> bool:
    """True when a delete by the public name took the bundle out of the owner's list."""
    ok, _answer = await run.write(DELETE_BUNDLE, {"bundle_id": name})
    if not ok:
        return False
    read, row = await _bundle_row(run, rid)
    if not read:
        run.skip((DELETE_BUNDLE,), "the owner's list could not be read after the delete")
        return False
    if row is not None:
        run.fault(DELETE_BUNDLE, f"a delete by the public name {name} answered and the owner's list still shows the bundle")
        return False
    return True


async def _restore(run: _Run, agent: dict, dev_id: int) -> None:
    """90-SM C4: a create answers two names, `id` (the row) and `bundle_id` ("bdl_...", what the manifest carries); the
    download, the restore and the delete are asked by the second, each read back in the owner's list or as agents."""
    _ok, bundle = await run.call("createBundle", {"bundle_data": {
        "agent_dids": [agent["did"]], "kind": "snapshot", "name": f"mcp-fixture-writes-{run.tag}",
        "visibility": "private", "sign": True}})
    rid, name = str(bundle.get("id") or ""), str(bundle.get("bundle_id") or "")
    if not rid or not name.startswith("bdl_"):
        run.skip((RESTORE, DOWNLOAD, DELETE_BUNDLE), f"no bundle with both its names could be made ({said(bundle)})")
        if rid:
            await run.call("deleteBundle", {"bundle_id": rid})
        return
    gone = False
    try:
        await _download(run, rid, name)
        await _restored(run, agent, dev_id, name)
        gone = await _deleted(run, rid, name)
    finally:
        if not gone:          # by its row: nothing of the run's is left behind
            await run.call("deleteBundle", {"bundle_id": rid})


async def lifecycle_writes_agent(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    run = _Run(rpc, parse, bag, outcomes)
    try:
        dev = await run.account(AGENT_TOOLS)
        made = dev and await run.agents(dev, "a", AGENT_TOOLS)
        if not made:
            return
        await _heartbeat(run, made[0])
        await _schedules(run, made[0])
        await _import(run, made[0], dev["developer_id"])
        await _restore(run, made[0], dev["developer_id"])
    finally:
        await run.own.close()


# ── units between the run's own two agents ──────────────────────────────────────────────────────────────────────────


async def _balance(run: _Run, agent: dict, field: str = "liquid_balance") -> Optional[float]:
    ok, answer = await run.call("getMyBalance", {"agent_jwt": agent["agent_jwt"]})
    return _float(answer.get(field)) if ok else None


async def _send(run: _Run, a: dict, b: dict) -> None:
    before = await _balance(run, b)
    if before is None:
        run.skip((SEND,), "the receiver's balance could not be read")
        return
    ok, _answer = await run.write(SEND, {"agent_jwt": a["agent_jwt"], "receiver_did": b["did"], "amount": "1",
                                         "message": f"MCP tester {run.tag}",
                                         "idempotency_key": f"mcp-writes-send-{run.tag}"})
    if ok:
        after = await _balance(run, b)
        if after is None or not TOL < after - before <= 1 + TOL:
            run.fault(SEND, f"it answered 2xx for 1 unit and the receiver's balance went from {before} to {after}")


async def _transfer(run: _Run, a: dict, b: dict, label: str) -> Optional[str]:
    """A setup transfer of 1 unit from the run's first agent to its second: the transaction id."""
    ok, answer = await run.call("transferUnits", {
        "agent_jwt": a["agent_jwt"], "recipient_did": b["did"], "amount": "1", "message": f"MCP tester {run.tag}",
        "idempotency_key": f"mcp-writes-{label}-{run.tag}"})
    return str(answer["transaction_id"]) if ok and answer.get("transaction_id") else None


async def _score(run: _Run, asking: dict, about: dict) -> Optional[float]:
    ok, answer = await run.call("getAgentReputation", {"agent_jwt": asking["agent_jwt"], "agent_id": about["did"]})
    return _float(answer.get("reputation_score")) if ok else None


# The transfer's sender only. 90-MV: each tool's door says it in its own words.
ONLY_THE_SENDER = {
    SIGNAL: "Only the sender can apply reputation signal",              # the TEG's endpoints_token
    TEG_SIGNAL: "Only the transaction sender can submit signals",       # routers/reputation_signal and the TEG's own
}


async def _receiver_signals(run: _Run, tool: str, txn: str, a: dict, b: dict) -> bool:
    """90-MZ: the receiver signals the transfer it received, which would raise its own reputation: refused for who asks, and
    its reputation reads as before. False where it was not held: the sender's signal then goes on without a row."""
    before = await _score(run, a, b)
    verdict, answer, code = await run.asked(tool, {"agent_jwt": b["agent_jwt"], "transaction_id": txn, "signal_value": 1})
    if not run.must_refuse(tool, verdict, code, "the receiver signalled the transfer it received",
                           "whether only the transfer's sender may signal it", MAY_NOT, answer, ONLY_THE_SENDER[tool]):
        return False
    after = await _score(run, a, b)
    if before is None or after is None:
        run.skip((tool,), "the receiver's reputation could not be read around its own refused signal")
        return False
    if abs(after - before) > TOL:
        run.fault(tool, f"the receiver's refused signal moved its own reputation from {before} to {after}")
        return False
    return True


async def _signals(run: _Run, a: dict, b: dict) -> None:
    for tool, label in ((SIGNAL, "s1"), (TEG_SIGNAL, "s2")):
        txn = await _transfer(run, a, b, label)
        if not txn:
            run.skip((tool,), "the transfer to be signalled did not complete")
            continue
        if not await _receiver_signals(run, tool, txn, a, b):
            await run.call(tool, {"agent_jwt": a["agent_jwt"], "transaction_id": txn, "signal_value": 1})
            continue
        before = await _score(run, a, b)
        ok, answer = await run.write(tool, {"agent_jwt": a["agent_jwt"], "transaction_id": txn, "signal_value": 1})
        if not ok:
            continue
        after = await _score(run, a, b)
        if after is None:
            run.skip((tool,), "the receiver's reputation could not be read back")
        elif tool == SIGNAL:
            new = _float(answer.get("new_receiver_reputation"))
            if new is None or abs(after - new) > TOL:
                run.fault(tool, f"it answers a new reputation of {new} and the receiver's reads {after}")
        elif before is None:
            run.skip((tool,), "the receiver's reputation could not be read before the signal")
        elif not after > before:
            run.fault(tool, f"a positive signal answered 2xx and the receiver's reputation went {before} to {after}")


async def _stakes(run: _Run, a: dict) -> None:
    jwt = {"agent_jwt": a["agent_jwt"]}

    async def staked() -> Optional[float]:
        return await _balance(run, a, "staked_balance")

    def moved(tool: str, before: Optional[float], after: Optional[float], by: float) -> None:
        if before is None or after is None:
            run.skip((tool,), "the staked balance could not be read")
        elif abs(after - before - by) > TOL:
            run.fault(tool, f"it answered 2xx and the staked balance went from {before} to {after}, not by {by}")

    before = await staked()
    ok, made = await run.write(TEG_LOCK, {**jwt, "amount": STAKE, "lock_period_days": 0})
    if not ok or not made.get("stake_id"):
        run.skip((TEG_UNLOCK,), "no stake was made to unlock")
    else:
        locked = await staked()
        moved(TEG_LOCK, before, locked, float(STAKE))
        ok, _answer = await run.write(TEG_UNLOCK, {**jwt, "stake_id": str(made["stake_id"])})
        if ok:
            moved(TEG_UNLOCK, locked, await staked(), -float(STAKE))
    ok, made = await run.call("lockUnits", {**jwt, "amount": STAKE, "lock_period_days": 0})
    if not ok or not made.get("stake_id"):
        run.skip((UNLOCK,), f"no stake was made to unlock ({said(made)})")
        return
    locked = await staked()
    ok, _answer = await run.write(UNLOCK, {**jwt, "stake_id": made["stake_id"]})
    if ok:
        moved(UNLOCK, locked, await staked(), -float(STAKE))


async def _system(run: _Run, a: dict) -> None:
    st, resp = await _rest(run.bag, run.parse, "POST", f"/api/v1/agents/{a['did']}/authz/roles", {
        "role": "legacy-full", "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()})
    if st not in (200, 201):
        run.skip((SYSTEM,), f"the agent could not be given the role that carries teg.system_transfer (HTTP {st}: "
                            f"{said(resp)})")
        return
    before = await _balance(run, a)
    ok, _answer = await run.write(SYSTEM, {"agent_jwt": a["agent_jwt"], "amount": "1",
                                           "purpose": f"MCP tester {run.tag}: 1 unit back to the treasury"})
    if ok:
        after = await _balance(run, a)
        if before is None or after is None:
            run.skip((SYSTEM,), "the sender's balance could not be read")
        elif before - after < 1 - TOL:
            run.fault(SYSTEM, f"it answered 2xx for 1 unit and the sender's balance went from {before} to {after}")


async def _dispute(run: _Run, a: dict, b: dict) -> None:
    jwt = {"agent_jwt": a["agent_jwt"]}
    ok, made = await run.call("logTegDispute", {**jwt, "defendant_agent_did": b["did"], "reason_code": "test_dispute",
                                                "brief_description": f"MCP tester TEG dispute {run.tag}"})
    log_id = made.get("dispute_log_id")
    if not ok or not log_id:
        run.skip((WITHDRAW,), f"no dispute was filed to withdraw ({said(made)})")
        return
    ok, _answer = await run.write(WITHDRAW, {**jwt, "dispute_log_id": str(log_id),
                                             "reason": "MCP tester: withdrawn by its claimant in the same run"})
    if ok:
        _ok, detail = await run.call("getTegDisputeDetail", {**jwt, "dispute_log_id": str(log_id)})
        if detail.get("status") != "WITHDRAWN":
            run.fault(WITHDRAW, f"it answered 2xx and the dispute reads {detail.get('status')!r}")


async def _release(run: _Run, a: dict, b: dict) -> None:
    jwt = {"agent_jwt": a["agent_jwt"]}
    ok, made = await run.call("authorizePayment", {**jwt, "target_agent_did": b["did"], "amount": "0.01",
                                                   "ttl_seconds": 300})
    token_id = made.get("token_id")
    if not ok or not token_id:
        run.skip((RELEASE,), f"no payment was reserved to release ({said(made)})")
        return
    # 90-MZ: the payee releases the payer's reservation first: refused, and the reservation still reads authorized
    verdict, answer, code = await run.asked("releasePaymentById", {"agent_jwt": b["agent_jwt"], "token_id": token_id})
    held = run.must_refuse(RELEASE, verdict, code, "the payee released the payer's reservation",
                           "whether only the payer may release its reservation", MAY_NOT, answer,
                           "Only the caller can release a token")       # routers/a2a_payment.release_payment_by_id
    if held:
        read, status = await run.db(RELEASE, _RESERVATION_SQL, id=token_id)
        if not read:
            held = False
        elif status != "authorized":
            held = False
            run.fault(RELEASE, f"the payee's refused release left the reservation {status!r}, not authorized")
    if not held:                       # released all the same, so nothing stays reserved; the row keeps what it found
        await run.call("releasePaymentById", {**jwt, "token_id": token_id})
        return
    ok, _answer = await run.write(RELEASE, {**jwt, "token_id": token_id})
    if ok:
        read, status = await run.db(RELEASE, _RESERVATION_SQL, id=token_id)
        if read and status != "released":
            run.fault(RELEASE, f"it answered 2xx and the reservation reads {status!r}")


async def _revoke(run: _Run, a: dict) -> None:
    client = {"client_id": a["client_id"], "client_secret": a["client_secret"]}
    _ok, made = await run.call("getAgentToken", client)         # a token of its own, so the agent's stays usable
    token = made.get("access_token")

    async def active() -> Any:
        ok, answer = await run.call("oauthIntrospect", {**client, "token": token})
        return answer.get("active") if ok else None

    if not token or await active() is not True:
        run.skip((REVOKE,), "no second token of the run's agent read as active before the revocation")
        return
    ok, _answer = await run.write(REVOKE, {**client, "token": token})
    if ok:
        now = await active()
        if now is not False:
            run.fault(REVOKE, f"it answered 2xx and introspection of the token reads active={now!r}")


async def lifecycle_writes_money(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    run = _Run(rpc, parse, bag, outcomes)
    try:
        dev = await run.account(MONEY_TOOLS)
        made = dev and await run.agents(dev, "ab", MONEY_TOOLS)
        if not made:
            return
        a, b = made
        await _revoke(run, a)
        st, resp = await _rest(bag, parse, "POST", "/api/v1/teg/treasury/fund-agent", {
            "target_agent_did": a["did"], "amount": FUNDS, "reason": "admin_grant",
            "reference_id": f"mcp-writes-{run.tag}"})
        if st != 200:
            run.skip(tuple(t for t in MONEY_TOOLS if t != REVOKE),
                     f"the run's agent could not be given {FUNDS} from the treasury (HTTP {st}: {said(resp)})")
            return
        await _send(run, a, b)
        await _signals(run, a, b)
        await _release(run, a, b)
        await _dispute(run, a, b)
        await _stakes(run, a)
        await _system(run, a)
    finally:
        await run.own.close()


LIFECYCLES = [{"name": "earn_writes_account", "makes": True, "runner": lifecycle_writes_account, "needs": ("target_db",)},
              {"name": "earn_writes_agent", "makes": True, "runner": lifecycle_writes_agent, "needs": ("target_db",)},
              {"name": "earn_writes_money", "makes": True, "runner": lifecycle_writes_money, "needs": ("target_db",)}]
