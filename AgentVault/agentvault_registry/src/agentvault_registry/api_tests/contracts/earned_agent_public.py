"""§MCPTEST30 (V0636): the agent and public tools that passed on a refusal alone, earning their success path
(agentvault2-66; sessionlogs2026/BACKLOG_2026-10-19_MCP_REFUSAL_ONLY_PASSES.md, step 2; 2026-10-24: every
MCP tester and console suite is a target until the gaps are closed).

Lifecycles only, on the subjects and row helpers of earned_fixtures. mcp_lifecycles.py extends its LIFECYCLES with
this module's at its end; this module never imports mcp_lifecycles at module level (earned_fixtures.lc()).

Each lifecycle makes its own subjects (agents of the runner's admin developer, which draw no genesis grant, or a
throwaway developer where the tool acts on a developer's own account), calls the tool on them for real, reads the
effect back, and clears them away. Money moved is dust (0.01) except where a route sets a higher minimum: a legacy
contract's 1 (refunded in the same run) and a stake's 10 (unstaked in the same run). The refusals the old safe-path
lifecycles measured stay, each under `refusal: <tool> <what>` (earned_fixtures.refusal_step).

A tool no MCP caller can ever succeed with is said so on its own row, NOT MEASURED with the reason (a federation peer's
route, a 410 route, a retired rail, a route that refuses every caller by design), never a pass on its refusal.

Measured by hand on sbx-alpha (V0635, 2026-10-24 ~01:00Z) before it was written: the legacy and v2 contract doors
(an offer of 0.01, accept, read, submit, approve; and accept, submit, the provider withdraws, the client is refunded),
the transparency fixture's track record.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from agentvault_registry.api_tests.contracts import earned_fixtures as ef
from agentvault_registry.api_tests.fixture_tags import MCP_LIFECYCLE as _FIXTURE_TAGS   # V0681 80-FT

RpcCall = ef.RpcCall
ParseResult = ef.ParseResult

DUST = "0.01"
_GH_PR = "https://github.com/theprotocol/mcp-tester/pull/{n}"
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)


# ── helpers ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def _tag() -> str:
    return f"{int(time.time())}-{uuid.uuid4().hex[:6]}"


def _d(x: Any) -> Dict[str, Any]:
    return x if isinstance(x, dict) else {}


async def _may_vote(rpc: RpcCall, parse: ParseResult, bag: Any, agent: Dict[str, Any], developer_jwt: str) -> Optional[str]:
    """V0692: the second developer's agent is given the governor role, so that a registry that enforces permissions lets it reach
    the rule a vote or a tally by another tests (without gov.vote the permission answers first). Why it could not, else None."""
    st, got = await _rest(bag, parse, "POST", f"/api/v1/agents/{agent['did']}/authz/roles", {"role": "governor"}, as_jwt=developer_jwt)
    if st not in (200, 201):
        return f"the governor role could not be given to it (HTTP {st}: {ef.said(got)})"
    for attempt in range(6):
        ok, may, code = await _quiet(rpc, parse, "theprotocol_whatMayIDo", {"agent_jwt": agent["agent_jwt"]}, developer_jwt)
        perms = _d(may).get("effective_permissions") if ok else None
        if isinstance(perms, list) and "gov.vote" in perms:
            return None
        if attempt < 5:
            await asyncio.sleep(2)
    return (f"its permissions could not be read (HTTP {code})" if not isinstance(perms, list)
            else "it does not hold gov.vote after the grant of the governor role")


def _ev(bag: Any) -> Any:
    return getattr(bag, "event_verifier", None)


async def _rest(bag: Any, parse: ParseResult, method: str, endpoint: str, body: Any = None, *,
                as_jwt: Optional[str] = None, params: Optional[Dict[str, Any]] = None,
                timeout: int = 30) -> Tuple[int, Any]:
    """One REST call through the admin bridge's adminRequest, sent with `as_jwt` when given (an agent's or a
    developer's own token: the pattern mcp_lifecycles._withdraw_private_offer uses), else with the runner's admin
    token. Returns (status, response); 0 and {"why"} when the call could not be made. Never raises."""
    rpc_admin = getattr(bag, "rpc_admin", None)
    if rpc_admin is None:
        return 0, {"why": "the runner injected no admin bridge"}
    args: Dict[str, Any] = {"method": method, "endpoint": endpoint}
    if body is not None:
        args["body"] = body
    if params:
        args["params"] = params
    if as_jwt:
        args["developer_jwt"] = as_jwt
    try:
        _ok, raw, code = await rpc_admin("theprotocol_adminRequest", args, jwt=bag.developer_jwt, timeout=timeout)
    except Exception as e:  # noqa: BLE001
        return 0, {"why": f"adminRequest raised {type(e).__name__}"}
    got = _d(parse(raw) if isinstance(raw, dict) else {})
    try:
        st = int(got.get("status_code"))
    except (TypeError, ValueError):
        st = int(code) if str(code).isdigit() else 0
    return st, (got.get("response") if "response" in got else got)


async def _db_one(bag: Any, sql: str, params: Dict[str, Any]) -> Tuple[Optional[Any], Optional[str]]:
    """One scalar from the target's own database (mcp_lifecycles._target_db: in-process where the lifecycle runs in the
    target's registry, as the runner's phase 5c does; a cloud operator's in its own database container). (value, None)
    or (None, why). The value is never logged."""
    from agentvault_registry.api_tests.contracts.mcp_lifecycles import _target_db
    return await _target_db(bag, sql, params)


async def _db_write(bag: Any, sql: str, params: Dict[str, Any]) -> Tuple[int, Optional[str]]:
    """One guarded write on the target's own database (never the TEG's); (rows changed, None) or (0, why)."""
    from agentvault_registry.api_tests.contracts.mcp_lifecycles import _target_db
    n, why = await _target_db(bag, sql, params, write=True)
    return int(n or 0), why


async def _config(rpc: RpcCall, parse: ParseResult, bag: Any) -> Dict[str, Any]:
    """The target's /public/registry-config (its switches), {} when unreadable."""
    try:
        ok, body, _ = await rpc("theprotocol_getPublicRegistryConfig", {}, jwt=bag.developer_jwt, timeout=30)
        return _d(parse(body)) if ok else {}
    except Exception:  # noqa: BLE001
        return {}


def _admin_dev(bag: Any) -> Dict[str, Any]:
    """The runner's admin developer as a Throwaways owner: its agents draw no genesis grant (its first agent is long
    gone), and the owner deletes them in close()."""
    return {"access_token": getattr(bag, "developer_jwt", "") or "", "developer_id": getattr(bag, "developer_id", "")}


def _unmeasured_all(outcomes: Dict[str, dict], tools: Tuple[Tuple[str, str], ...], why: str) -> None:
    for tool, tier in tools:
        if tool not in outcomes:
            ef.unmeasured(outcomes, tool, tier, why)


def _check(outcomes: Dict[str, dict], tool: str, why: Optional[str]) -> None:
    """Downgrade the tool's own row when its answer does not say what the step did (a BUG-FIND)."""
    row = outcomes.get(tool)
    if why and row is not None and row.get("healthy"):
        row["healthy"] = False
        row["fail_reason"] = f"BUG-FIND: {ef.bare(tool)}: {why}"


def _status_is(*want: str):
    def _c(inner: dict) -> Optional[str]:
        st = str(_d(inner).get("status") or "")
        return None if st.lower() in {w.lower() for w in want} else f"status {st!r}, not {' or '.join(want)}"
    return _c


BACKSTOP_OFF = "does not backstop bonds from its treasury"


async def _backstop(bag: Any, parse: ParseResult, did: str, owner_jwt: Optional[str] = None) -> Optional[str]:
    """A treasury-backed bond for an agent of the runner's (it moves no money; REPUTATION_BOND_TREASURY_BACKSTOP): a
    provider needs one to accept under REPUTATION_BOND_MODE=enforce. None, or why it failed.

    §MCPTEST30 (V0652, agentvault2-d3, 2026-11-01, tester batch 3's follow-up): production runs the backstop off (V0649)
    and the pairs take production's posture since V0651 (stack 507f2be9), so this refusal ("This registry does not
    backstop bonds from its treasury") left 14 contract and Guild rows NOT MEASURED in V0651's pair proof. On a target
    torn down after its run (MCP_TESTER_EPHEMERAL_TARGET) the agent then bonds from its own balance, funded first from
    the treasury (federation_suite rig._bond_from_own_funds' two rails); elsewhere the refusal stands, said."""
    # V0664: an agent of another developer is bonded as that developer (the route is the owner's: /developers/me)
    st, resp = await _rest(bag, parse, "POST", f"/api/v1/developers/me/agents/{did}/reputation-bond/backstop", {},
                           as_jwt=owner_jwt)
    if st == 200 and _d(resp).get("status") == "locked":
        return None
    why = f"the provider's backstop bond answered HTTP {st}: {ef.said(resp)}"
    if st != 403 or BACKSTOP_OFF not in json.dumps(resp, default=str).lower():
        return why
    from agentvault_registry.api_tests.contracts.earned_ad_ephemeral import ephemeral_target
    if not ephemeral_target():
        return why + " (an agent bonds from its own funds only on a target torn down after its run)"
    return await _bond_from_own_funds(bag, parse, did, owner_jwt)


async def _bond_from_own_funds(bag: Any, parse: ParseResult, did: str, owner_jwt: Optional[str] = None) -> Optional[str]:
    """The agent funded with its bond (and 1 % for a fee) from the treasury (the canonical fund-agent rail, reason
    admin_grant), then bonded from that balance (the owner's deposit rail, funder_did = the agent). Both legs conserve
    supply: treasury to the agent, the agent to the bond's escrow. None, or why it failed."""
    st, cfg = await _rest(bag, parse, "GET", "/api/v1/reputation-bond/config")
    try:
        bond = Decimal(str(_d(cfg).get("amount")))
    except (InvalidOperation, ValueError, TypeError):
        bond = Decimal(0)
    if st != 200 or bond <= 0:
        return f"the bond config names no amount to fund (HTTP {st}: {ef.said(cfg)})"
    fund = (bond + bond / 100).quantize(Decimal("0.000001"))
    st, got = await _rest(bag, parse, "POST", "/api/v1/teg/treasury/fund-agent", {
        "target_agent_did": did, "amount": str(fund), "reason": "admin_grant",
        "reference_id": f"mcp-bond-{did.rsplit(':', 1)[-1][:40]}"})
    if not 200 <= st < 300:
        return f"funding the provider's bond from the treasury answered HTTP {st}: {ef.said(got)}"
    st, got = await _rest(bag, parse, "POST", f"/api/v1/developers/me/agents/{did}/reputation-bond", {"funder_did": did},
                          as_jwt=owner_jwt)
    if _d(got).get("status") in ("locked", "matured"):
        return None
    return f"the provider's bond from its own funds answered HTTP {st}: {ef.said(got)}"


async def _v2_offer(bag: Any, parse: ParseResult, client_jwt: str, provider_did: str, title: str,
                    amount: str = DUST) -> Tuple[Optional[str], str]:
    """A v2 work order offered to a named provider, made with the client's own agent token."""
    st, resp = await _rest(bag, parse, "POST", "/api/v1/contracts/v2",
                           {"title": title, "contract_type": "work_order", "total_amount": amount,
                            "provider_did": provider_did}, as_jwt=client_jwt)
    cid = _d(resp).get("id")
    if st == 200 and isinstance(cid, str) and cid.startswith("ctr_"):
        return cid, ""
    return None, f"no v2 offer could be made (HTTP {st}: {ef.said(resp)})"


async def _cancel_v2(bag: Any, parse: ParseResult, cid: Optional[str], client_jwt: str) -> None:
    if cid:
        await _rest(bag, parse, "POST", f"/api/v1/contracts/v2/{cid}/cancel", None, as_jwt=client_jwt)


# ── contracts: the legacy doors and the v2 doors (the provider an agent of the runner's, bonded by the backstop) ──

CONTRACT_TOOLS = (
    ("theprotocol_acceptContract", "2"), ("theprotocol_getContractById", "2"),
    ("theprotocol_submitContractWork", "2"), ("theprotocol_approveContractCompletion", "2"),
    ("theprotocol_acceptContractFederated", "2"), ("theprotocol_submitContractWorkFederated", "2"),
    ("theprotocol_markContractFailed", "2"), ("theprotocol_crossRegistryContractProxy", "2"),
    ("theprotocol_createMalpracticeDispute", "2"),
)
_LEGACY_TOOLS = ("theprotocol_acceptContract", "theprotocol_getContractById", "theprotocol_submitContractWork",
                 "theprotocol_approveContractCompletion", "theprotocol_markContractFailed",
                 "theprotocol_createMalpracticeDispute")


def _only(*names: str) -> Tuple[Tuple[str, str], ...]:
    return tuple(x for x in CONTRACT_TOOLS if x[0] in names)


# 91-MT: who may not file a malpractice dispute on the run's contract
MALPRACTICE = "theprotocol_createMalpracticeDispute"
NO_PARTY_OF_IT = "by another developer's agent"
NOT_A_PARTY = "Only contract parties (client or upgrader) can file malpractice disputes"   # routers/contracts, 403
# V0692: the tool reads the contract (GET /contracts/v2/{ref}) before it files, and that read answers 404 to who is no party of it;
# the client's own dispute on the same number follows in the same run, so the number does name a contract
NOT_SHOWN = "Contract not found"


async def _malpractice_by_another(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict], legacy_id: Any,
                                  ref: str, client_jwt: str) -> Tuple[bool, List[str]]:
    """91-MT: an agent of a second developer of the run's own, no party of the contract, files a malpractice dispute on
    it: refused for who asks, and the contract still reads agreed to its client. Returns whether the client's own dispute
    is still judged, and the disputes that agent was let file on it (the run dismisses them)."""
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT_OR_HIDDEN  # noqa: PLC0415 (90-MZ: cycle)
    t = ef.Throwaways(rpc, parse, bag, "malpractice")
    try:
        o_dev = await t.developer("malpractice-other")
        o_agent = await t.agent(o_dev, "other")
        other = ({"access_token": o_dev["access_token"], "agent_jwt": o_agent["agent_jwt"], "did": o_agent["did"]}
                 if not o_agent.get("why") else {"why": o_agent["why"]})

        async def still_agreed() -> Optional[bool]:
            st, got = await _rest(bag, parse, "GET", f"/api/v1/contracts/v2/{ref}", as_jwt=client_jwt)
            return None if st != 200 or not _d(got).get("status") else str(_d(got).get("status")) == "agreed"
        judged = await ef.by_another(rpc, parse, outcomes, MALPRACTICE,
                                     {"agent_jwt": other.get("agent_jwt", ""), "contract_id": str(legacy_id),
                                      "reason": "MCP tester: a malpractice dispute by no party of the contract"},
                                     other, MAY_NOT_OR_HIDDEN, (NOT_A_PARTY, NOT_SHOWN), still_agreed, tier="2",
                                     what=NO_PARTY_OF_IT)
        stray: List[str] = []
        if not judged and other.get("did"):
            st, got = await _rest(bag, parse, "GET", f"/api/v1/disputes/agent/{other['did']}",
                                  as_jwt=other["access_token"])
            stray = [str(d.get("id")) for d in (got if st == 200 and isinstance(got, list) else [])
                     if isinstance(d, dict) and str(d.get("contract_ref") or "") == ref]
        return judged, stray
    finally:
        await t.close()


async def lifecycle_earned_contracts(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict]) -> None:
    """The sentinel (the client, funded by the run) offers three contracts to a provider of the runner's:

    C_A 0.01: acceptContract -> getContractById -> submitContractWork -> approveContractCompletion: the 0.01 moves from
              the client's escrow to the provider. Since 89-CS these tools drive the v2 routes and answer in the legacy
              shape; the events are the v2 routes' own (ContractAgreed, ContractMilestoneSubmitted, ContractCancelled).
    C_B 0.01: acceptContractFederated -> submitContractWorkFederated -> markContractFailed by the provider: the
              escrow comes back to the client.
    C_C 1 (a legacy contract, the route's minimum, the only kind with the integer id the malpractice route takes):
              crossRegistryContractProxy accept -> createMalpracticeDispute -> the provider withdraws (refund) -> the
              admin dismisses the dispute (nothing moves: the contract is already cancelled).
    The legacy surface (LEGACY_CONTRACTS_ENABLED) decides whether the legacy doors exist here; where it is off they
    say so. The old unknown-contract probes stay as refusal rows (mcp_lifecycles: contract_safe_paths and
    contract_submit_paths)."""
    tag = _tag()
    S_jwt, S_did = bag.sentinel_jwt, bag.sentinel_did
    cfg = await _config(rpc, parse, bag)
    legacy_on = cfg.get("legacy_contracts_enabled") is not False
    t = ef.Throwaways(rpc, parse, bag, "contracts")
    try:
        P = await t.agent(_admin_dev(bag), "provider")
        if P.get("why"):
            return _unmeasured_all(outcomes, CONTRACT_TOOLS, f"no provider agent ({P['why']})")
        why = await _backstop(bag, parse, P["did"])
        if why:
            return _unmeasured_all(outcomes, CONTRACT_TOOLS, why)
        P_jwt, P_did = P["agent_jwt"], P["did"]

        # C_A: the legacy doors on a v2 offer (the legacy routes take its ctr_ ref)
        if not legacy_on:
            _unmeasured_all(outcomes, _only(*_LEGACY_TOOLS),
                            "the legacy contracts surface is not mounted on this target (LEGACY_CONTRACTS_ENABLED "
                            "false, D8): its routes answer 404 by design")
        else:
            cid, why = await _v2_offer(bag, parse, S_jwt, P_did, f"MCP tester legacy doors {tag}")
            if not cid:
                _unmeasured_all(outcomes, _only(*_LEGACY_TOOLS[:4]), why)
            else:
                ok, r = await ef.step(rpc, parse, "theprotocol_acceptContract", "2",
                                      {"agent_jwt": P_jwt, "contract_id": cid, "upgrader_agent_did": P_did},
                                      bag.developer_jwt, outcomes, expect_events=["ContractAgreed"],
                                      event_verifier=_ev(bag))
                if not ok:
                    _unmeasured_all(outcomes, _only(*_LEGACY_TOOLS[1:4]), "the provider could not accept the offer")
                    await _cancel_v2(bag, parse, cid, S_jwt)
                else:
                    _check(outcomes, "theprotocol_acceptContract",
                           _status_is("ACCEPTED")(r) or (None if _d(r).get("upgrader_agent_did") == P_did else
                                                         "the answer does not name the provider who accepted"))
                    ok2, r2 = await ef.step(rpc, parse, "theprotocol_getContractById", "2",
                                            {"agent_jwt": S_jwt, "contract_id": cid}, bag.developer_jwt, outcomes)
                    if ok2:
                        _check(outcomes, "theprotocol_getContractById",
                               None if (_d(r2).get("ref") == cid and _d(r2).get("client_agent_did") == S_did) else
                               "the contract read back is not the one the client made")
                    ok3, r3 = await ef.step(rpc, parse, "theprotocol_submitContractWork", "2",
                                            {"agent_jwt": P_jwt, "contract_id": cid, "pr_url": _GH_PR.format(n=1)},
                                            bag.developer_jwt, outcomes, expect_events=["ContractMilestoneSubmitted"],
                                            event_verifier=_ev(bag))
                    if not ok3:
                        ef.unmeasured(outcomes, "theprotocol_approveContractCompletion", "2",
                                      "the work was not submitted, so there was nothing to approve")
                        await ef.step(rpc, parse, "theprotocol_markContractFailed", "2",
                                      {"agent_jwt": S_jwt, "contract_id": cid, "reason": "MCP tester cleanup"},
                                      bag.developer_jwt, {}, record_as_separate=False)
                    else:
                        _check(outcomes, "theprotocol_submitContractWork", _status_is("PENDING_MERGE")(r3))
                        ok4, r4 = await ef.step(rpc, parse, "theprotocol_approveContractCompletion", "2",
                                                {"agent_jwt": S_jwt, "contract_id": cid}, bag.developer_jwt, outcomes,
                                                expect_events=["ContractCompleted"], event_verifier=_ev(bag))
                        if ok4:
                            _check(outcomes, "theprotocol_approveContractCompletion", _status_is("COMPLETED")(r4))
                            await ef.step(rpc, parse, "theprotocol_getContractV2", "2",
                                          {"agent_jwt": S_jwt, "contract_id": cid}, bag.developer_jwt, outcomes,
                                          record_as_separate=False,
                                          verify_against="theprotocol_approveContractCompletion",
                                          verify_against_check=_status_is("completed"))

        # C_B: the v2 doors, then the provider withdraws and the client gets the escrow back
        cid, why = await _v2_offer(bag, parse, S_jwt, P_did, f"MCP tester v2 doors {tag}")
        if not cid:
            _unmeasured_all(outcomes, _only("theprotocol_acceptContractFederated",
                                            "theprotocol_submitContractWorkFederated",
                                            "theprotocol_markContractFailed"), why)
        else:
            ok, r = await ef.step(rpc, parse, "theprotocol_acceptContractFederated", "2",
                                  {"agent_jwt": P_jwt, "contract_id": cid}, bag.developer_jwt, outcomes,
                                  expect_events=["ContractAgreed"], event_verifier=_ev(bag))
            if not ok:
                _unmeasured_all(outcomes, _only("theprotocol_submitContractWorkFederated",
                                                "theprotocol_markContractFailed"),
                                "the provider could not accept the run's v2 offer")
                await _cancel_v2(bag, parse, cid, S_jwt)
            else:
                _check(outcomes, "theprotocol_acceptContractFederated",
                       _status_is("agreed")(r) or (None if _d(r).get("provider_did") == P_did else
                                                   "the answer does not name the provider who accepted"))
                ok2, r2 = await ef.step(rpc, parse, "theprotocol_submitContractWorkFederated", "2",
                                        {"agent_jwt": P_jwt, "contract_id": cid, "pr_url": _GH_PR.format(n=2),
                                         "seq": 1}, bag.developer_jwt, outcomes,
                                        expect_events=["ContractMilestoneSubmitted"], event_verifier=_ev(bag))
                if ok2:
                    _check(outcomes, "theprotocol_submitContractWorkFederated",
                           None if (_d(r2).get("ok") is True and _d(r2).get("status") == "submitted") else
                           "the answer does not say milestone 1 was submitted")
                if legacy_on:
                    ok3, r3 = await ef.step(rpc, parse, "theprotocol_markContractFailed", "2",
                                            {"agent_jwt": P_jwt, "contract_id": cid,
                                             "reason": "MCP tester: the provider withdraws, the client is refunded"},
                                            bag.developer_jwt, outcomes, expect_events=["ContractCancelled"],
                                            event_verifier=_ev(bag))
                    if ok3:
                        _check(outcomes, "theprotocol_markContractFailed", _status_is("FAILED")(r3))
                        await ef.step(rpc, parse, "theprotocol_getContractV2", "2",
                                      {"agent_jwt": S_jwt, "contract_id": cid}, bag.developer_jwt, outcomes,
                                      record_as_separate=False, verify_against="theprotocol_markContractFailed",
                                      verify_against_check=_status_is("cancelled"))
                else:
                    # no legacy door to withdraw through: the provider's delivery is released instead (0.01 moves)
                    await ef.step(rpc, parse, "theprotocol_releaseContractMilestone", "2",
                                  {"agent_jwt": S_jwt, "contract_id": cid, "seq": 1}, bag.developer_jwt, {},
                                  record_as_separate=False)

        # C_C: a legacy-born contract (integer id), accepted through the proxy, disputed, withdrawn, dismissed
        if legacy_on:
            st, resp = await _rest(bag, parse, "POST", "/api/v1/contracts/", {
                "client_agent_did": S_did, "scope_description": f"MCP tester malpractice probe {tag}",
                "source_code_repo_url": "https://github.com/theprotocol/mcp-tester", "source_code_branch": "main",
                "acceptance_criteria": {"probe": "malpractice, withdrawn in the same run"}, "payment_amount": 1},
                as_jwt=S_jwt)
            legacy_id, ref = _d(resp).get("id"), _d(resp).get("ref")
            if st not in (200, 201) or not isinstance(legacy_id, int) or not ref:
                _unmeasured_all(outcomes, _only("theprotocol_crossRegistryContractProxy",
                                                "theprotocol_createMalpracticeDispute"),
                                f"no legacy contract could be made (HTTP {st}: {ef.said(resp)})")
            else:
                ok, r = await ef.step(rpc, parse, "theprotocol_crossRegistryContractProxy", "2",
                                      {"agent_jwt": P_jwt, "action_data": {"contract_id": ref, "action": "accept"}},
                                      bag.developer_jwt, outcomes)
                if not ok:
                    ef.unmeasured(outcomes, "theprotocol_createMalpracticeDispute", "2",
                                  "the legacy contract was not accepted, so it could not be disputed")
                    await _cancel_v2(bag, parse, ref, S_jwt)
                else:
                    _check(outcomes, "theprotocol_crossRegistryContractProxy", _status_is("agreed")(r))
                    judged, stray = await _malpractice_by_another(rpc, parse, bag, outcomes, legacy_id, ref, S_jwt)  # 91-MT
                    if judged:
                        ok2, r2 = await ef.step(rpc, parse, "theprotocol_createMalpracticeDispute", "2",
                                                {"agent_jwt": S_jwt, "contract_id": str(legacy_id),
                                                 "reason": "MCP tester malpractice probe, withdrawn in the same run"},
                                                bag.developer_jwt, outcomes, expect_events=["ContractDisputed"],
                                                event_verifier=_ev(bag))
                    else:
                        ef.unmeasured(outcomes, MALPRACTICE, "2",
                                      "not reached: another developer's agent's dispute went through or changed the "
                                      f"contract ({ef.refusal_row(MALPRACTICE, NO_PARTY_OF_IT)} says which); the "
                                      "client's own dispute was not filed")
                        ok2, r2 = False, {}
                    dispute_id = _d(r2).get("dispute_id") if ok2 else None
                    if ok2:
                        _check(outcomes, "theprotocol_createMalpracticeDispute",
                               None if (dispute_id and _d(r2).get("defendant_did") == P_did) else
                               "the answer names no dispute against the provider")
                    if dispute_id:
                        okr, rr = await ef.step(rpc, parse, "theprotocol_getDisputeById", "2",
                                                {"dispute_id": str(dispute_id)},
                                                bag.developer_jwt, {}, record_as_separate=False)
                        _check(outcomes, "theprotocol_createMalpracticeDispute",
                               _dispute_read_back(_d(r2), _d(rr) if okr else None, P_did))
                    # cleanup: the provider withdraws (the 1 comes back to the client), then the admin dismisses
                    await ef.step(rpc, parse, "theprotocol_markContractFailed", "2",
                                  {"agent_jwt": P_jwt, "contract_id": ref, "reason": "MCP tester cleanup: refund"},
                                  bag.developer_jwt, {}, record_as_separate=False)
                    for d_id in ([dispute_id] if dispute_id else []) + stray:     # 91-MT: a stray one too
                        if getattr(bag, "rpc_admin", None) is None or not str(d_id).isdigit():
                            continue
                        try:
                            await bag.rpc_admin("theprotocol_updateDisputeRuling",
                                                {"dispute_id": int(d_id), "ruling": "DISMISSED"},
                                                jwt=bag.developer_jwt, timeout=30)
                        except Exception:  # noqa: BLE001 — cleanup is never a finding
                            pass
    finally:
        ef.ensure_asked(outcomes, (MALPRACTICE,), NO_PARTY_OF_IT, tier="2",
                        why=str((outcomes.get(MALPRACTICE) or {}).get("skip_reason") or "").replace("NOT MEASURED: ", "", 1)
                        or "the flow ended before the legacy contract was accepted")
        await t.close()


# ── engagement terms, milestones and a template (contracts v2) ───────────────────────────────────────────────────

def _dispute_read_back(made: dict, read: Optional[dict], defendant: str) -> Optional[str]:
    """createMalpracticeDispute, 89-MT3: the dispute read by its id is there, against that agent."""
    if not read:
        return f"it answered dispute {made.get('dispute_id')!r} and reading that dispute by id gives nothing"
    if str(read.get("id")) != str(made.get("dispute_id")) or read.get("defendant_did") != defendant:
        return "read by its id, the dispute is another one or is not against the provider"
    return None


INSTANTIATE = "theprotocol_instantiateContractTemplate"
NOT_VISIBLE = "Not visible to you"          # routers/contract_templates.instantiate_template: a private template is its author's
HIDDEN = "a private template of another agent"


async def _hidden_template_refused(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict], tag: str, S_jwt: str,
                                   P_did: str, author_jwt: str, tpl: str) -> bool:
    """90-MZ: the author makes its template private and the sentinel instantiates it: refused for who asks (401 or 403 with the
    door's words; the agent permission check ahead of it is not measured), and the sentinel's own offers then hold none of the
    run's template. The template is unlisted again after. False where the step after it cannot be judged."""
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT
    row = ef.refusal_row(INSTANTIATE, HIDDEN)
    st, resp = await _rest(bag, parse, "PATCH", f"/api/v1/contracts/templates/{tpl}", {"visibility": "private"}, as_jwt=author_jwt)
    if st != 200:
        ef.unmeasured(outcomes, row, "2", f"the author could not make its template private (HTTP {st}: {ef.said(resp)})")
        return True
    try:
        await ef.refusal_step(rpc, parse, INSTANTIATE, "2", {"agent_jwt": S_jwt, "template_id": tpl, "total_amount": 0,
                                                             "provider_did": P_did}, bag.developer_jwt, outcomes, HIDDEN,
                              codes=tuple(sorted(MAY_NOT)), text=NOT_VISIBLE, permission_first_unmeasured=True)
        ok, body, code = await rpc("theprotocol_listContracts", {"scope": "mine", "role": "client", "q": tag, "limit": 100,
                                                                 "agent_jwt": S_jwt}, jwt=bag.developer_jwt, timeout=20)
        items = _d(parse(body) if isinstance(body, dict) else {}).get("items") if ok else None
        if not isinstance(items, list):
            if outcomes.get(row, {}).get("healthy"):
                ef.unmeasured(outcomes, row, "2", f"the sentinel's offers could not be read after the refusal (HTTP {code})")
            return True
        # 90-MV: judged by the template it was made from alone; the run's own engagement offer carries the tag in its title
        stray = [str(_d(i).get("id")) for i in items
                 if _d(_d(_d(i).get("terms")).get("template_provenance")).get("template_id") == tpl]
        for cid in stray:
            await _cancel_v2(bag, parse, cid, S_jwt)
        if stray:
            r = outcomes.setdefault(row, {"tool_name": row})
            r["healthy"] = False
            r["fail_reason"] = (f"{r.get('fail_reason')}; " if r.get("fail_reason") else "") + (
                "BUG-FIND: instantiateContractTemplate: the sentinel holds an offer made from the private template it was refused")
        return True
    finally:
        st, resp = await _rest(bag, parse, "PATCH", f"/api/v1/contracts/templates/{tpl}", {"visibility": "unlisted"},
                               as_jwt=author_jwt)
        if st != 200:
            ef.unmeasured(outcomes, INSTANTIATE, "2", f"the author could not make its template unlisted again (HTTP {st}: "
                                                      f"{ef.said(resp)})")


async def _template_offer(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict], tag: str, S_jwt: str,
                          P_did: str, author_jwt: str, tpl: str) -> Optional[str]:
    """instantiateContractTemplate on the run's unlisted template, after the private one was refused (90-MZ). The offer's id."""
    await _hidden_template_refused(rpc, parse, bag, outcomes, tag, S_jwt, P_did, author_jwt, tpl)
    if outcomes.get(INSTANTIATE, {}).get("skip_reason"):
        return None
    ok, r = await ef.step(rpc, parse, INSTANTIATE, "2", {"agent_jwt": S_jwt, "template_id": tpl, "total_amount": 0,
                                                         "provider_did": P_did}, bag.developer_jwt, outcomes,
                          expect_events=["ContractOffered"], event_verifier=_ev(bag))
    if not ok:
        return None
    template_offer = _d(r).get("id")
    prov = _d(_d(r).get("terms")).get("template_provenance")
    _check(outcomes, INSTANTIATE, None if (_d(r).get("origin_surface") == "template" and _d(prov).get("template_id") == tpl)
           else "the offer does not carry the template it was made from")
    if template_offer:
        okr, rr = await ef.step(rpc, parse, "theprotocol_getContractV2", "2", {"agent_jwt": S_jwt, "contract_id": template_offer},
                                bag.developer_jwt, {}, record_as_separate=False)
        _check(outcomes, INSTANTIATE, _contract_read_back(template_offer, _d(rr) if okr else None, bag.sentinel_did))
    return template_offer


def _contract_read_back(made_id: Any, read: Optional[dict], client: str) -> Optional[str]:
    """instantiateContractTemplate, 89-MT3: the offer read by its id is there, with that client."""
    if not read:
        return f"it answered offer {made_id!r} and reading that contract by id gives nothing"
    if str(read.get("id")) != str(made_id) or (read.get("client_did") or read.get("client_agent_did")) != client:
        return "read by its id, the contract is another one or has another client"
    return None


ENGAGE_TOOLS = (("theprotocol_engageAgent", "2"), ("theprotocol_submitContractMilestone", "2"),
                ("theprotocol_releaseContractMilestone", "2"), ("theprotocol_instantiateContractTemplate", "2"))


async def lifecycle_earned_engagement(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict]) -> None:
    """A provider of the runner's advertises engagement terms on its card (price 0.01) and holds a backstop bond; the
    sentinel engages it (engageAgent), the provider accepts and submits milestone 1 (submitContractMilestone), the
    sentinel releases it (releaseContractMilestone: 0.01 to the provider, the contract completes). An author of the
    runner's (the legacy-full role for an hour: the only role that may publish a template) publishes a free unlisted
    template, the sentinel instantiates it for that provider (instantiateContractTemplate), withdraws the offer, and
    the template is made private."""
    tag = _tag()
    S_jwt = bag.sentinel_jwt
    cfg = await _config(rpc, parse, bag)
    t = ef.Throwaways(rpc, parse, bag, "engage")
    template_offer: Optional[str] = None
    tpl: Optional[str] = None
    A: Dict[str, Any] = {}
    try:
        P = await t.agent(_admin_dev(bag), "provider")
        if P.get("why"):
            return _unmeasured_all(outcomes, ENGAGE_TOOLS, f"no provider agent ({P['why']})")
        P_jwt, P_did = P["agent_jwt"], P["did"]
        why = await _backstop(bag, parse, P_did)
        if not why:
            st, card = await _rest(bag, parse, "GET", f"/api/v1/agent-cards/{P_did}")
            card_data = _d(card).get("card_data")
            if not isinstance(card_data, dict):
                why = f"the provider's card could not be read (HTTP {st})"
            else:
                terms = {"title": f"MCP tester engagement {tag}", "price": float(DUST), "contract_type": "service",
                         "deadline_seconds": 3600, "terms": {"probe": "MCP tester, completed in the same run"}}
                st, _ = await _rest(bag, parse, "PUT", f"/api/v1/agent-cards/{P_did}",
                                    {"card_data": {**card_data, "engagement": terms}})
                if st != 200:
                    why = f"the provider's card took no engagement terms (HTTP {st})"
        if why:
            _unmeasured_all(outcomes, ENGAGE_TOOLS[:3], why)
        else:
            ok, r = await ef.step(rpc, parse, "theprotocol_engageAgent", "2",
                                  {"agent_jwt": S_jwt, "provider_did": P_did, "total_amount": float(DUST),
                                   "message": f"MCP tester engage {tag}"}, bag.developer_jwt, outcomes,
                                  expect_events=["ContractOffered"], event_verifier=_ev(bag))
            cid = _d(r).get("id") if ok else None
            if ok:
                _check(outcomes, "theprotocol_engageAgent",
                       None if (_d(r).get("provider_did") == P_did and _d(r).get("status") == "offered") else
                       "the offer does not name the provider in status offered")
            if not cid:
                _unmeasured_all(outcomes, ENGAGE_TOOLS[1:3], "no engagement offer was made")
            else:
                okA, _ = await ef.step(rpc, parse, "theprotocol_acceptContractFederated", "2",
                                       {"agent_jwt": P_jwt, "contract_id": cid}, bag.developer_jwt, {},
                                       record_as_separate=False)
                if not okA:
                    _unmeasured_all(outcomes, ENGAGE_TOOLS[1:3], "the provider could not accept the engagement")
                    await _cancel_v2(bag, parse, cid, S_jwt)
                else:
                    ok2, r2 = await ef.step(rpc, parse, "theprotocol_submitContractMilestone", "2",
                                            {"agent_jwt": P_jwt, "contract_id": cid, "seq": 1,
                                             "deliverable": {"note": f"MCP tester delivery {tag}"}},
                                            bag.developer_jwt, outcomes, expect_events=["ContractMilestoneSubmitted"],
                                            event_verifier=_ev(bag))
                    if not ok2:
                        ef.unmeasured(outcomes, "theprotocol_releaseContractMilestone", "2",
                                      "milestone 1 was not submitted, so there was nothing to release")
                        await ef.step(rpc, parse, "theprotocol_markContractFailed", "2",
                                      {"agent_jwt": P_jwt, "contract_id": cid, "reason": "MCP tester cleanup"},
                                      bag.developer_jwt, {}, record_as_separate=False)
                    else:
                        _check(outcomes, "theprotocol_submitContractMilestone",
                               None if _d(r2).get("status") == "submitted" else "milestone 1 was not submitted")
                        ok3, r3 = await ef.step(rpc, parse, "theprotocol_releaseContractMilestone", "2",
                                                {"agent_jwt": S_jwt, "contract_id": cid, "seq": 1},
                                                bag.developer_jwt, outcomes,
                                                expect_events=["ContractMilestoneReleased"], event_verifier=_ev(bag))
                        if ok3:
                            _check(outcomes, "theprotocol_releaseContractMilestone",
                                   None if (_d(r3).get("completed") is True and _d(r3).get("released_seq") == 1) else
                                   "the release does not say milestone 1 was released and the contract completed")
                            await ef.step(rpc, parse, "theprotocol_getContractV2", "2",
                                          {"agent_jwt": S_jwt, "contract_id": cid}, bag.developer_jwt, outcomes,
                                          record_as_separate=False,
                                          verify_against="theprotocol_releaseContractMilestone",
                                          verify_against_check=_status_is("completed"))

        # the template: an author with the legacy-full role publishes it, the sentinel instantiates it
        if cfg.get("contract_templates_enabled") is False:
            ef.unmeasured(outcomes, "theprotocol_instantiateContractTemplate", "2",
                          "contract templates are switched off on this target (CONTRACT_TEMPLATES_ENABLED)")
            return
        A = await t.agent(_admin_dev(bag), "author")
        why = A.get("why")
        if not why:
            st, resp = await _rest(bag, parse, "POST", f"/api/v1/agents/{A['did']}/authz/roles",
                                   {"role": "legacy-full",
                                    "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()})
            if st not in (200, 201):
                why = f"the author could not be given the publishing role (HTTP {st}: {ef.said(resp)})"
        if not why:
            st, resp = await _rest(bag, parse, "POST", "/api/v1/contracts/templates", {
                "slug": f"mcp-tester-tpl-{tag}"[:60], "title": f"MCP tester template {tag}",
                "contract_type": "service", "visibility": "unlisted", "pricing_model": "free",
                "suggested_amount": "0", "terms": {"probe": "MCP tester, withdrawn in the same run"}},
                as_jwt=A["agent_jwt"])
            tpl = _d(resp).get("template_id")
            if st not in (200, 201) or not tpl:
                why = f"the author could not create a template (HTTP {st}: {ef.said(resp)})"
        if not why:
            st, resp = await _rest(bag, parse, "POST", f"/api/v1/contracts/templates/{tpl}/versions/1/publish", {},
                                   as_jwt=A["agent_jwt"])
            if st not in (200, 201):
                why = f"the author could not publish the template (HTTP {st}: {ef.said(resp)})"
        if why:
            ef.unmeasured(outcomes, "theprotocol_instantiateContractTemplate", "2", why)
        else:
            template_offer = await _template_offer(rpc, parse, bag, outcomes, tag, S_jwt, P_did, A["agent_jwt"], tpl)
    finally:
        await _cancel_v2(bag, parse, template_offer, S_jwt)
        if tpl and A.get("agent_jwt"):
            await _rest(bag, parse, "PATCH", f"/api/v1/contracts/templates/{tpl}", {"visibility": "private"},
                        as_jwt=A["agent_jwt"])
        await t.close()


# ── disputes ─────────────────────────────────────────────────────────────────────────────────────────────────────

DISPUTE_TOOLS = (("theprotocol_submitDispute", "2"), ("theprotocol_submitDisputeEvidence", "2"),
                 ("theprotocol_logEnhancedDispute", "2"))
# 91-MT: who may not, on the run's own disputes: an agent of a second developer of the run's own
DISPUTE_BY_OTHER = "by another developer's agent"
EVIDENCE, TEG_WITHDRAW = "theprotocol_submitDisputeEvidence", "theprotocol_withdrawTegDispute"
DISPUTE_WHO = (EVIDENCE, TEG_WITHDRAW)     # 90-TL: resolveTegDispute, which refused every caller, left the list of tools
NOT_INVOLVED = "Only agents involved in the dispute can submit evidence"   # routers/disputes.submit_evidence, 403
NOT_CLAIMANT = "Only the dispute's claimant can withdraw it"      # the TEG's withdraw route, 403, relayed as it is


async def _evidence_of(rpc: RpcCall, parse: ParseResult, bag: Any, dsp: str) -> Optional[List[dict]]:
    """91-MT: the dispute's evidence, read by the runner's administrator, or None where it cannot be read."""
    ok, got, _c = await _quiet(rpc, parse, "theprotocol_getDisputeById", {"dispute_id": dsp}, bag.developer_jwt)
    ev = _d(got).get("evidence") if ok else None
    return [e for e in ev if isinstance(e, dict)] if isinstance(ev, list) else None


async def _evidence_by_another(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict], dsp: str,
                               other: Dict[str, Any]) -> bool:
    """91-MT: an agent of a second developer, no party of the dispute, adds evidence to it: refused for who asks, and the
    dispute's evidence then reads as before, none of it that agent's."""
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT  # noqa: PLC0415 (90-MZ: cycle)
    before = await _evidence_of(rpc, parse, bag, dsp)

    async def as_before() -> Optional[bool]:
        now = await _evidence_of(rpc, parse, bag, dsp)
        if before is None or now is None:
            return None
        return len(now) == len(before) and not any(e.get("submitter_did") == other.get("did") for e in now)
    return await ef.by_another(rpc, parse, outcomes, EVIDENCE,
                               {"agent_jwt": other.get("agent_jwt", ""), "dispute_id": dsp,
                                "evidence_data": {"note": "MCP tester: evidence from no party of the dispute"}},
                               other, MAY_NOT, NOT_INVOLVED, as_before, tier="2", what=DISPUTE_BY_OTHER)


async def _teg_dispute_by_another(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict], log_id: str,
                                  reader_jwt: str, other: Dict[str, Any]) -> bool:
    """91-MT: the same agent withdraws the run's TEG dispute (its claimant's alone); after it the dispute still reads OPEN
    to its claimant. Returns whether the claimant's own withdrawal is still judged."""
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT  # noqa: PLC0415 (90-MZ: cycle)

    async def still_open() -> Optional[bool]:
        ok, det, _c = await _quiet(rpc, parse, "theprotocol_getTegDisputeDetail",
                                   {"agent_jwt": reader_jwt, "dispute_log_id": log_id}, bag.developer_jwt)
        status = str(_d(det).get("status") or "") if ok else ""
        return None if not status else status.upper() == "OPEN"
    return await ef.by_another(rpc, parse, outcomes, TEG_WITHDRAW,
                               {"agent_jwt": other.get("agent_jwt", ""), "dispute_log_id": log_id,
                                "reason": "MCP tester: a withdrawal by no claimant"},
                               other, MAY_NOT, NOT_CLAIMANT, still_open, tier="2", what=DISPUTE_BY_OTHER)


async def lifecycle_earned_disputes(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict]) -> None:
    """Two agents of the runner's: A files a dispute against B (submitDispute), adds evidence (submitDisputeEvidence)
    and files an enhanced one (logEnhancedDispute); the admin dismisses both and the agents are deleted. The sentinel
    reads the TEG dispute phase 4 filed for it (getTegDisputeDetail); a run with no phase 4 (a cloud operator's) has A
    file that TEG dispute against B itself (logTegDispute) and read it back; its claimant then withdraws it
    (withdrawTegDispute) and it reads WITHDRAWN. (90-TL, V0691: resolveTegDispute, which refused every caller, left
    the list.)"""
    tag = _tag()
    t = ef.Throwaways(rpc, parse, bag, "disputes")
    to_dismiss: List[str] = []
    other: Dict[str, Any] = {"why": "the flow ended before a second developer was made"}
    try:
        A = await t.agent(_admin_dev(bag), "complainant")
        B = await t.agent(_admin_dev(bag), "defendant")
        why = A.get("why") or B.get("why")
        if not why:                                          # 91-MT: an agent of a second developer of the run's own
            o_dev = await t.developer("disputes-other")
            o_agent = await t.agent(o_dev, "other")
            other = ({"access_token": o_dev["access_token"], "agent_jwt": o_agent["agent_jwt"], "did": o_agent["did"]}
                     if not o_agent.get("why") else {"why": o_agent["why"]})
        if why:
            _unmeasured_all(outcomes, DISPUTE_TOOLS, f"no complainant and defendant ({why})")
            ef.ensure_asked(outcomes, DISPUTE_WHO, DISPUTE_BY_OTHER, why=f"no complainant and defendant ({why})", tier="2")
        else:
            # 91-MT: complainant_did names the other developer's agent: it decides nothing, the caller is the complainant
            named = other.get("did") or bag.sentinel_did
            ok, r = await ef.step(rpc, parse, "theprotocol_submitDispute", "2",
                                  {"agent_jwt": A["agent_jwt"], "defendant_did": B["did"], "complainant_did": named,
                                   "description": f"MCP tester dispute {tag}, dismissed in the same run"},
                                  bag.developer_jwt, outcomes, expect_events=["DisputeFiled"], event_verifier=_ev(bag))
            dsp = _d(r).get("dispute_id") or _d(r).get("id")
            if not ok or not dsp:
                ef.unmeasured(outcomes, "theprotocol_submitDisputeEvidence", "2",
                              "no dispute was filed, so there was nothing to add evidence to")
                ef.ensure_asked(outcomes, (EVIDENCE,), DISPUTE_BY_OTHER, tier="2",
                                why="no dispute was filed, so there was nothing to add evidence to")
            else:
                to_dismiss.append(str(dsp))
                _check(outcomes, "theprotocol_submitDispute",
                       None if _d(r).get("complainant_did") == A["did"] else
                       f"the dispute names {_d(r).get('complainant_did')!r} as its complainant, not the calling agent "
                       f"(complainant_did named {named!r}, which decides nothing)")
                ok2, r2 = await ef.step(rpc, parse, "theprotocol_submitDisputeEvidence", "2",
                                        {"agent_jwt": A["agent_jwt"], "dispute_id": str(dsp),
                                         "evidence_data": {"note": "MCP tester evidence", "run": tag}},
                                        bag.developer_jwt, outcomes, expect_events=["EvidenceSubmitted"],
                                        event_verifier=_ev(bag))
                if ok2:
                    _check(outcomes, "theprotocol_submitDisputeEvidence",
                           None if str(_d(r2).get("dispute_id")) == str(dsp) else
                           "the evidence answer does not name the dispute it was added to")
                await _evidence_by_another(rpc, parse, bag, outcomes, str(dsp), other)     # 91-MT
            ok3, r3 = await ef.step(rpc, parse, "theprotocol_logEnhancedDispute", "2",
                                    {"agent_jwt": A["agent_jwt"], "defendant_agent_id": B["did"],
                                     "reason_code": "OTHER",
                                     "brief_description": f"MCP tester enhanced dispute {tag}, dismissed in the same run"},
                                    bag.developer_jwt, outcomes, expect_events=["DisputeFiled"], event_verifier=_ev(bag))
            if ok3 and _d(r3).get("id"):
                to_dismiss.append(str(_d(r3).get("id")))
                # 89-MT13: the dispute itself, read in its table, beside its event
                await ef.lc()._read_back(
                    bag, outcomes, "theprotocol_logEnhancedDispute",
                    "SELECT json_build_object('complainant', complainant_did, 'defendant', defendant_did, 'status', "
                    "status)::text FROM disputes WHERE id = CAST(:id AS INTEGER)", {"id": str(_d(r3).get("id"))},
                    {"complainant": A["did"], "defendant": B["did"], "status": "OPEN"}, "dispute")
        # the TEG dispute phase 4 filed with the sentinel as its claimant (its id is a UUID in flow_values). §MCPTEST30
        # (V0644): a cloud operator's run has no phase 4, so logTegDispute read "refusal only" there (a defendant no
        # registry knows) and this read went unmeasured; there A files the same dispute against B and reads it back.
        # V0658 (c), D6-825: then its claimant withdraws it (withdrawTegDispute) and it reads WITHDRAWN, so a run no
        # longer leaves an OPEN dispute on the TEG.
        log_id = str(bag.flow_values.get("teg_dispute_log_id") or bag.flow_values.get("dispute_id") or "")
        reader_jwt = bag.sentinel_jwt
        if not _UUID.match(log_id) and not why:
            ok, r = await ef.step(rpc, parse, "theprotocol_logTegDispute", "2",
                                  {"agent_jwt": A["agent_jwt"], "defendant_agent_did": B["did"],
                                   "reason_code": "test_dispute",
                                   "brief_description": f"MCP tester TEG dispute {tag}, a run with no phase 4"},
                                  bag.developer_jwt, outcomes)
            got = str(_d(r).get("dispute_log_id") or _d(r).get("dispute_id") or _d(r).get("id") or "")
            if ok and _UUID.match(got):
                log_id, reader_jwt = got, A["agent_jwt"]
            elif ok:
                _check(outcomes, "theprotocol_logTegDispute", f"the answer names no dispute log id ({got!r:.60})")
        if _UUID.match(log_id):
            ok, r = await ef.step(rpc, parse, "theprotocol_getTegDisputeDetail", "2",
                                  {"agent_jwt": reader_jwt, "dispute_log_id": log_id}, bag.developer_jwt,
                                  outcomes)
            if ok:
                _check(outcomes, "theprotocol_getTegDisputeDetail",
                       None if str(_d(r).get("dispute_log_id") or _d(r).get("id") or log_id) == log_id else
                       "the TEG answered another dispute than the one asked for")
            withdraw_args = {"agent_jwt": reader_jwt, "dispute_log_id": log_id,
                             "reason": f"MCP tester fixture {tag}, withdrawn by its claimant in the same run"}
            if await _teg_dispute_by_another(rpc, parse, bag, outcomes, log_id, reader_jwt, other):     # 91-MT
                okw, rw = await ef.step(rpc, parse, "theprotocol_withdrawTegDispute", "2", withdraw_args,
                                        bag.developer_jwt, outcomes)
            else:
                ef.unmeasured(outcomes, TEG_WITHDRAW, "2",
                              "not reached: another developer's agent's withdrawal went through or changed the dispute "
                              f"(the row '{ef.refusal_row(TEG_WITHDRAW, DISPUTE_BY_OTHER)}' says which)")
                await _quiet(rpc, parse, TEG_WITHDRAW, withdraw_args, bag.developer_jwt)    # nothing stays open
                okw, rw = False, {}
            if okw:
                bag.flow_values["teg_dispute_withdrawn"] = log_id
                okr, rr = await ef.step(rpc, parse, "theprotocol_getTegDisputeDetail", "2",
                                        {"agent_jwt": reader_jwt, "dispute_log_id": log_id}, bag.developer_jwt,
                                        outcomes, record_as_separate=False)
                _check(outcomes, "theprotocol_withdrawTegDispute",
                       None if str(_d(rw).get("status")) == "WITHDRAWN" and okr and str(_d(rr).get("status")) == "WITHDRAWN"
                       else f"the withdrawal answered {_d(rw).get('status')!r} and the dispute then reads "
                            f"{_d(rr).get('status')!r}")
        else:
            ef.unmeasured(outcomes, "theprotocol_getTegDisputeDetail", "2",
                          "no TEG dispute was filed this run (phase 4's, or here logTegDispute's), so there is none to "
                          "read" + (f" ({why})" if why else ""))
            ef.unmeasured(outcomes, "theprotocol_withdrawTegDispute", "2",
                          "no TEG dispute was filed this run (phase 4's, or here logTegDispute's), so there is none to "
                          "withdraw" + (f" ({why})" if why else ""))
    finally:
        ef.ensure_asked(outcomes, DISPUTE_WHO, DISPUTE_BY_OTHER, tier="2",
                        why=f"no TEG dispute was filed this run, or the flow ended first ({other.get('why') or 'see the rows'})")
        rpc_admin = getattr(bag, "rpc_admin", None)
        for d in to_dismiss:
            if rpc_admin is not None and str(d).isdigit():   # the tool's schema takes the dispute id as an integer
                try:
                    await rpc_admin("theprotocol_updateDisputeRuling", {"dispute_id": int(d), "ruling": "DISMISSED"},
                                    jwt=bag.developer_jwt, timeout=30)
                except Exception:  # noqa: BLE001 — cleanup is never a finding
                    pass
        await t.close()


# ── reputation signals on the sentinel's own transfers ───────────────────────────────────────────────────────────

async def _dust_to(rpc: RpcCall, parse: ParseResult, bag: Any, receiver_did: str, tag: str) -> Optional[str]:
    ok, body, _ = await rpc("theprotocol_transferUnits",
                            {"agent_jwt": bag.sentinel_jwt, "recipient_did": receiver_did, "amount": DUST,
                             "message": f"MCP tester signal transfer {tag}",
                             "idempotency_key": f"mcp-fixture-signal-{tag}-{uuid.uuid4().hex[:8]}"},
                            jwt=bag.developer_jwt, timeout=40)
    inner = _d(parse(body))
    return str(inner.get("transaction_id")) if ok and inner.get("transaction_id") else None


async def lifecycle_earned_reputation_signals(rpc: RpcCall, parse: ParseResult, bag: Any,
                                              outcomes: Dict[str, dict]) -> None:
    """The sentinel sends 0.01 twice to an agent of the runner's and signals each transfer once, through each of the
    two signal tools (applyReputationSignal, tegReputationSignal: they share the per-transaction flag, so each
    gets its own transfer). A second signal of the same transfer is refused (a refusal row each)."""
    tag = _tag()
    t = ef.Throwaways(rpc, parse, bag, "signals")
    tools = (("theprotocol_applyReputationSignal", "2"), ("theprotocol_tegReputationSignal", "2"))
    try:
        B = await t.agent(_admin_dev(bag), "receiver")
        if B.get("why"):
            return _unmeasured_all(outcomes, tools, f"no receiver agent ({B['why']})")
        t1 = await _dust_to(rpc, parse, bag, B["did"], tag)
        if not t1:
            # another lifecycle may have measured the tool already (mcp_lifecycles._signal_own_seed_transfer): a skip
            # here never replaces its row
            _unmeasured_all(outcomes, tools[:1], "the sentinel's 0.01 transfer to the receiver did not complete")
        else:
            ok, r = await ef.step(rpc, parse, "theprotocol_applyReputationSignal", "2",
                                  {"agent_jwt": bag.sentinel_jwt, "transaction_id": t1, "signal_value": 1},
                                  bag.developer_jwt, outcomes, expect_events=["ReputationChanged"],
                                  event_verifier=_ev(bag))
            if ok:
                _check(outcomes, "theprotocol_applyReputationSignal",
                       None if _d(r).get("receiver_agent_id") in (None, B["did"]) else
                       "the signal was applied to another agent than the transfer's receiver")
                await ef.refusal_step(rpc, parse, "theprotocol_applyReputationSignal", "2",
                                      {"agent_jwt": bag.sentinel_jwt, "transaction_id": t1, "signal_value": 1},
                                      bag.developer_jwt, outcomes, "a transfer already signalled", codes=(400, 409))
        t2 = await _dust_to(rpc, parse, bag, B["did"], tag + "b")
        if not t2:
            _unmeasured_all(outcomes, tools[1:], "the sentinel's second 0.01 transfer did not complete")
        else:
            ok, r = await ef.step(rpc, parse, "theprotocol_tegReputationSignal", "2",
                                  {"agent_jwt": bag.sentinel_jwt, "transaction_id": t2, "signal_value": 1},
                                  bag.developer_jwt, outcomes)
            if ok:
                _check(outcomes, "theprotocol_tegReputationSignal",
                       None if _d(r).get("affected_agent") in (None, B["did"]) else
                       "the signal moved another agent than the transfer's receiver")
                await ef.refusal_step(rpc, parse, "theprotocol_tegReputationSignal", "2",
                                      {"agent_jwt": bag.sentinel_jwt, "transaction_id": t2, "signal_value": 1},
                                      bag.developer_jwt, outcomes, "a transfer already signalled", codes=(400, 409))
    finally:
        await t.close()


# ── a TEG attestation by an agent that holds reputation.signal ───────────────────────────────────────────────────

async def lifecycle_earned_teg_attestation(rpc: RpcCall, parse: ParseResult, bag: Any,
                                           outcomes: Dict[str, dict]) -> None:
    """An agent of the runner's is given the service-provider role for an hour (reputation.signal) and submits a TEG
    attestation about the sentinel (submitTegAttestation); getTegAttestations lists it. The sentinel, which holds no
    such role, is refused (a refusal row)."""
    tag = _tag()
    tool = "theprotocol_submitTegAttestation"
    t = ef.Throwaways(rpc, parse, bag, "tegattest")
    try:
        # §MCPTEST30 (V0637): the refusal is the agent permission check's (AGENT_RBAC_MODE=enforce, PART 14); where the
        # target does not enforce it (the sandbox operators set neither mode, read 2026-10-24; production's four enforce
        # both) nothing refuses a missing permission, so the refusal is not measured there. A run that does not say its
        # target's posture (bag.target_posture unset: the frame sweep, frames that enforce) asks as before.
        # V0682 82-SM: a mode the run could not read (None, with its reason in bag.target_posture_unread) is not "unset":
        # whether a missing permission is refused there is not known, so the refusal is not measured, and says why.
        posture = getattr(bag, "target_posture", None) or {}
        rbac = str(posture.get("AGENT_RBAC_MODE", "enforce") or "").lower()
        if "AGENT_RBAC_MODE" in posture and posture["AGENT_RBAC_MODE"] is None:
            why = (getattr(bag, "target_posture_unread", None) or {}).get("AGENT_RBAC_MODE") or "it was not read"
            ef.unmeasured(outcomes, ef.refusal_row(tool, "an agent without reputation.signal"), "2",
                          f"whether this registry enforces agent permissions is not known: its AGENT_RBAC_MODE was not "
                          f"measured ({why})")
        elif rbac != "enforce":
            ef.unmeasured(outcomes, ef.refusal_row(tool, "an agent without reputation.signal"), "2",
                          f"this registry does not enforce agent permissions (AGENT_RBAC_MODE {rbac or 'unset'}): "
                          f"nothing refuses an agent a permission it lacks here")
        else:
            await ef.refusal_step(rpc, parse, tool, "2",
                                  {"agent_jwt": bag.sentinel_jwt,
                                   "attestation_data": {"target_agent_did": bag.sentinel_did,
                                                        "attestation_type": "mcp_tester_probe",
                                                        "attestation_data": {"run": tag}}},
                                  bag.developer_jwt, outcomes, "an agent without reputation.signal", codes=(403,),
                                  text="reputation.signal")
        A = await t.agent(_admin_dev(bag), "attester")
        if A.get("why"):
            return ef.unmeasured(outcomes, tool, "2", f"no attesting agent ({A['why']})")
        st, resp = await _rest(bag, parse, "POST", f"/api/v1/agents/{A['did']}/authz/roles",
                               {"role": "service-provider",
                                "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()})
        if st not in (200, 201):
            return ef.unmeasured(outcomes, tool, "2", f"the attesting agent could not be given reputation.signal "
                                                      f"(HTTP {st}: {ef.said(resp)})")
        ok, r = await ef.step(rpc, parse, tool, "2",
                              {"agent_jwt": A["agent_jwt"],
                               "attestation_data": {"target_agent_did": bag.sentinel_did,
                                                    "attestation_type": "mcp_tester_probe",
                                                    "attestation_data": {"run": tag, "nonce": uuid.uuid4().hex},
                                                    "evidence_url": "https://docs.theprotocol.cloud/"}},
                              bag.developer_jwt, outcomes, expect_events=["AttestationSubmitted"],
                              event_verifier=_ev(bag))
        aid = _d(r).get("attestation_id") if ok else None

        def _listed(inner: dict) -> Optional[str]:
            rows = inner.get("attestations") or inner.get("items") or inner.get("submissions") or []
            ids = [str(_d(x).get("attestation_id") or _d(x).get("id") or _d(x).get("submission_id")) for x in rows]
            return None if (not aid or str(aid) in ids) else (
                f"getTegAttestations does not list the attestation {aid} its agent just submitted")
        if ok:
            await ef.step(rpc, parse, "theprotocol_getTegAttestations", "2", {"agent_jwt": A["agent_jwt"]},
                          bag.developer_jwt, outcomes, record_as_separate=False, verify_against=tool,
                          verify_against_check=_listed)
    finally:
        await t.close()


# ── staking: a lock-0 position staked and unstaked (both rails), 10 and back ─────────────────────────────────────

async def lifecycle_earned_staking(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict]) -> None:
    """The sentinel stakes the minimum (10) with no lock and unstakes it at once, on the registry rail
    (lockUnits -> unlockUnits) and on the TEG's direct rail (tegLockDirect -> tegUnlockDirect: the TEG's own
    stake id, which the old step never passed). Where staking is switched off the stake step meets its switch and
    the unstake says why it was not measured."""
    S_jwt = bag.sentinel_jwt
    ok, r = await ef.step(rpc, parse, "theprotocol_lockUnits", "2",
                          {"agent_jwt": S_jwt, "amount": "10", "lock_period_days": 0}, bag.developer_jwt, {},
                          record_as_separate=False)
    sid = _d(r).get("stake_id") if ok else None
    if not sid:
        ef.unmeasured(outcomes, "theprotocol_unlockUnits", "2",
                      f"no unlocked position to unlock: the lock-0 position was not made ({ef.said(r)})")
    else:
        ok2, r2 = await ef.step(rpc, parse, "theprotocol_unlockUnits", "2", {"agent_jwt": S_jwt, "stake_id": sid},
                                bag.developer_jwt, outcomes, expect_events=["TokensUnstaked"], event_verifier=_ev(bag))
        if ok2:
            _check(outcomes, "theprotocol_unlockUnits",
                   None if str(_d(r2).get("status") or "unstaked").lower() == "unstaked" else
                   f"the unlock answered status {_d(r2).get('status')!r}")
    ok, r = await ef.step(rpc, parse, "theprotocol_tegLockDirect", "2",
                          {"agent_jwt": S_jwt, "amount": "10", "lock_period_days": 0}, bag.developer_jwt, {},
                          record_as_separate=False)
    tsid = _d(r).get("stake_id") if ok else None
    if not tsid:
        ef.unmeasured(outcomes, "theprotocol_tegUnlockDirect", "2",
                      f"no TEG position to unlock: the lock-0 TEG position was not made ({ef.said(r)})")
        ef.ensure_asked(outcomes, ("theprotocol_tegUnlockDirect",), BY_ANOTHER_AGENT, tier="2",
                        why=f"no TEG position of the sentinel's to name: the lock-0 TEG position was not made ({ef.said(r)})")
    elif not await _teg_unlock_by_another(rpc, parse, bag, outcomes, str(tsid)):
        ef.not_reached(outcomes, "theprotocol_tegUnlockDirect", what=BY_ANOTHER_AGENT)
    else:
        ok2, r2 = await ef.step(rpc, parse, "theprotocol_tegUnlockDirect", "2",
                                {"agent_jwt": S_jwt, "stake_id": str(tsid)}, bag.developer_jwt, outcomes)
        if ok2:
            _check(outcomes, "theprotocol_tegUnlockDirect",
                   None if str(_d(r2).get("stake_id") or tsid) == str(tsid) else
                   "the TEG unlocked another position than the one asked for")
    await _payouts_on_another(rpc, parse, bag, outcomes)


async def _quiet(rpc: RpcCall, parse: ParseResult, tool: str, args: Dict[str, Any], jwt: str) -> Tuple[bool, Any, str]:
    """A setup or read-back call, recorded nowhere: (answered 2xx, the answer, the status)."""
    ok, body, code = await rpc(tool, args, jwt=jwt, timeout=60)
    inner = parse(body) if isinstance(body, dict) else {}
    return bool(ok) and str(code).startswith("2"), inner, str(code)


BY_ANOTHER_AGENT = "on another agent's position"
_NO_SUCH_LOCK = "Active lock not found"   # 90-MZ: the TEG's /tokenomics/unstake, 404, the same for unknown and not yours


async def _teg_unlock_by_another(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict], tsid: str) -> bool:
    """90-MZ: an agent of a second developer of the run's own, given the staker role so that the registry's permission
    (staking.manage) lets it reach the TEG, names the sentinel's TEG position: the TEG answers 404 "Active lock not
    found" and the sentinel's lock history still reads it active. Without the permission the row is not measured: the
    position's owner check would never be reached. Returns whether the sentinel's own unlock is still judged."""
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT_OR_HIDDEN  # noqa: PLC0415 (90-MZ: cycle)
    t = ef.Throwaways(rpc, parse, bag, "unlock")
    try:
        stranger = await t.developer("unlock-other")
        theirs = await t.agent(stranger, "u") if not stranger.get("why") else stranger
        why = theirs.get("why")
        if not why:
            st, got = await _rest(bag, parse, "POST", f"/api/v1/agents/{theirs['did']}/authz/roles", {"role": "staker"},
                                  as_jwt=stranger["access_token"])
            why = None if st in (200, 201) else f"the staker role could not be given to it (HTTP {st}: {ef.said(got)})"
        if not why:
            okm, may, codem = await _quiet(rpc, parse, "theprotocol_whatMayIDo", {"agent_jwt": theirs["agent_jwt"]},
                                             stranger["access_token"])
            perms = _d(may).get("effective_permissions") if okm else None
            if not isinstance(perms, list):
                why = f"its permissions could not be read (HTTP {codem})"
            elif "staking.manage" not in perms:
                why = "it does not hold staking.manage, so the position's owner check would not be reached"
        if why:
            ef.ensure_asked(outcomes, ("theprotocol_tegUnlockDirect",), BY_ANOTHER_AGENT, tier="2",
                            why=f"no agent of a second developer that may unlock at all: {why}")
            return True

        async def still_active() -> Optional[bool]:
            okh, hist, _c = await _quiet(rpc, parse, "theprotocol_getAgentLockHistory", {"agent_did": bag.sentinel_did},
                                           bag.developer_jwt)
            rows = [x for x in (_d(hist).get("transactions") or []) if isinstance(x, dict)] if okh else None
            row = next((x for x in rows or [] if str(x.get("stake_id")) == tsid), None)
            return None if row is None else str(row.get("status")) == "active"
        return await ef.by_another(rpc, parse, outcomes, "theprotocol_tegUnlockDirect",
                                   {"agent_jwt": theirs["agent_jwt"], "stake_id": tsid}, stranger, MAY_NOT_OR_HIDDEN,
                                   _NO_SUCH_LOCK, still_active, tier="2", what=BY_ANOTHER_AGENT)
    finally:
        await t.close()


PAYOUTS_ON_AGENT = ("theprotocol_updatePayoutRelock", "theprotocol_claimTegPayouts")
PAYOUT_RUN, BY_NO_ADMIN = "theprotocol_triggerLockPayoutRun", "by a person without the administrator flag"
_RELOCK_NOT_YOURS = "Agent not found or you don't have permission"   # routers/staking_rewards auto-compound, 404
_CLAIM_NOT_YOURS = "Agent not found or not authorized"               # routers/teg_integration.claim_rewards_proxy, 404
_ONLY_ADMINS = "Only admins can trigger manual distribution"          # routers/staking_rewards.trigger_distribution, 403
_PAYOUTS_OFF = ("staking_disabled:", "staking_rewards_disabled:")    # core/staking_gate: the switch answers first


async def _payouts_on_another(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict]) -> None:
    """90-MZ: a second developer of the run's own changes the payout setting of an agent of a first one, claims its
    payouts, and starts a payout run without the administrator flag. Each is refused for who asks, and the agent's
    setting and balance, and the newest payout runs, read as before. The agent belongs to a throwaway developer, so no
    other flow moves its balance. Where payouts on locked units are switched off the switch answers before who asks:
    the three rows are not measured, with its sentence."""
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import (  # noqa: PLC0415 (90-MZ: cycle)
        MAY_NOT, MAY_NOT_OR_HIDDEN)
    t = ef.Throwaways(rpc, parse, bag, "payouts")
    try:
        owner = await t.developer("payouts-owner")
        mine = await t.agent(owner, "p") if not owner.get("why") else owner
        stranger = await t.developer("payouts-other")
        why = mine.get("why") or stranger.get("why")
        if not why:
            oke, est, code_e = await _quiet(rpc, parse, "theprotocol_estimateMyLockPayouts", {"agent_did": mine["did"]},
                                            owner["access_token"])
            said = ef.said(est)
            if any(w in said for w in _PAYOUTS_OFF):
                why = f"payouts on locked units are switched off on this registry, and the switch answers first ({said[:90]})"
            elif not (oke or code_e in ("400", "404")):
                why = f"whether payouts on locked units are on could not be read (HTTP {code_e}: {said[:90]})"
        if why:
            ef.ensure_asked(outcomes, PAYOUTS_ON_AGENT, why=why)
            ef.ensure_asked(outcomes, (PAYOUT_RUN,), BY_NO_ADMIN, why=why)
            return
        did, ojwt = mine["did"], owner["access_token"]

        async def relock() -> Optional[bool]:
            okr, got, _c = await _quiet(rpc, parse, "theprotocol_getPayoutRelockForAgent", {"agent_did": did}, ojwt)
            v = _d(got).get("enabled") if okr else None
            return v if isinstance(v, bool) else None
        was = await relock()
        if was is None:
            ef.ensure_asked(outcomes, ("theprotocol_updatePayoutRelock",), why="the agent's payout setting could not be read")
        else:
            async def relock_stands() -> Optional[bool]:
                now = await relock()
                return None if now is None else now == was
            await ef.by_another(rpc, parse, outcomes, "theprotocol_updatePayoutRelock", {"agent_did": did, "enabled": not was},
                                stranger, MAY_NOT_OR_HIDDEN, _RELOCK_NOT_YOURS, relock_stands)

        async def balance() -> Optional[str]:
            okb, got, _c = await _quiet(rpc, parse, "theprotocol_getMyAgentBalance", {"agent_did": did}, ojwt)
            return json.dumps(_d(got), sort_keys=True, default=str) if okb and _d(got) else None
        held = await balance()
        if held is None:
            ef.ensure_asked(outcomes, ("theprotocol_claimTegPayouts",), why="the agent's balance could not be read")
        else:
            async def balance_stands() -> Optional[bool]:
                now = await balance()
                return None if now is None else now == held
            await ef.by_another(rpc, parse, outcomes, "theprotocol_claimTegPayouts", {"agent_did": did}, stranger,
                                MAY_NOT_OR_HIDDEN, _CLAIM_NOT_YOURS, balance_stands)

        async def runs() -> Optional[List[Dict[str, Any]]]:
            okn, got, _c = await _quiet(rpc, parse, "theprotocol_getLockPayoutRuns", {"limit": 5}, ojwt)
            rows = got if isinstance(got, list) else _d(got).get("distributions") if isinstance(got, dict) else None
            return [x for x in rows if isinstance(x, dict)] if okn and isinstance(rows, list) else None
        before = await runs()
        if before is None:
            ef.ensure_asked(outcomes, (PAYOUT_RUN,), BY_NO_ADMIN, why="the newest payout runs could not be read")
            return
        seen = {str(x.get("id")) for x in before}

        async def no_run_of_theirs() -> Optional[bool]:
            now = await runs()
            if now is None:
                return None
            new = [x for x in now if str(x.get("id")) not in seen]
            if not new:
                return True
            # a run of the scheduler may come between; one the stranger started names them
            return False if any(str(stranger.get("email") or "?") in json.dumps(x, default=str) for x in new) else None
        await ef.by_another(rpc, parse, outcomes, PAYOUT_RUN, {}, stranger, MAY_NOT, _ONLY_ADMINS, no_run_of_theirs,
                            what=BY_NO_ADMIN)
    finally:
        await t.close()


# ── the reputation bond: the frame's own amount (the sentinel's bond, idempotent) ────────────────────────────────

async def lifecycle_earned_bond(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict]) -> None:
    """depositReputationBond with the amount this frame asks (GET /reputation-bond/config): phase 3 already bonded the
    sentinel, so the deposit answers its existing locked bond and moves nothing; where phase 3's bond is missing it
    makes it. The under-minimum deposit stays as a refusal row."""
    tool = "theprotocol_depositReputationBond"
    st, conf = await _rest(bag, parse, "GET", "/api/v1/reputation-bond/config")
    try:
        amt = float(_d(conf).get("amount"))
    except (TypeError, ValueError):
        return ef.unmeasured(outcomes, tool, "2", f"the frame's bond amount could not be read (HTTP {st})")
    await ef.refusal_step(rpc, parse, tool, "2", {"agent_jwt": bag.sentinel_jwt, "amount": 1.0}, bag.developer_jwt,
                          outcomes, "an amount under the frame's minimum", codes=(400,), text="at least")
    ok, r = await ef.step(rpc, parse, tool, "2", {"agent_jwt": bag.sentinel_jwt, "amount": amt}, bag.developer_jwt,
                          outcomes)
    if ok:
        _check(outcomes, tool, None if (_d(r).get("bond_id") and str(_d(r).get("status")) == "locked") else
               f"the answer is not a locked bond (status {_d(r).get('status')!r})")
        deposit_id = _d(r).get("bond_id")

        def _locked(inner: dict) -> Optional[str]:
            if str(inner.get("status") or "") != "locked":
                return f"getMyReputationBondStatus reads status {inner.get('status')!r} after the deposit"
            # V0650 (tester batch 1 item 3, gwo_2015b757c94ce69138500df6): the outside view found bond_id a literal
            # None in this read (external test run 1, fixed in V0649); the read names the bond the deposit made
            if deposit_id is not None and str(inner.get("bond_id")) != str(deposit_id):
                return (f"getMyReputationBondStatus names bond_id {inner.get('bond_id')!r}, not the deposit's "
                        f"{deposit_id!r}")
            return None
        await ef.step(rpc, parse, "theprotocol_getMyReputationBondStatus", "2", {"agent_jwt": bag.sentinel_jwt},
                      bag.developer_jwt, outcomes, record_as_separate=False, verify_against=tool,
                      verify_against_check=_locked)


# ── governance: a five-second proposal, voted and tallied ────────────────────────────────────────────────────────

# 91-MT: who may not vote on or tally the run's proposal: an agent of a second developer of the run's own
VOTE, TALLY = "theprotocol_castVote", "theprotocol_tallyProposal"
GOV_BY_OTHER = "by another developer's agent"
NOT_THE_CREATOR = "Only the proposal creator can trigger the tally"   # routers/governance.tally_proposal_votes, 403
NO_LOCKED_UNITS = "Only agents with locked units can vote"            # routers/governance, lock mode, 403
NOT_A_MEMBER = "not_a_member"                                         # crud_governance.member_vote_weight, member mode


async def _vote_by_another(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict], pid: Any,
                           other: Dict[str, Any], cfg: Dict[str, Any]) -> None:
    """91-MT: that agent, with no locked units, votes on the run's proposal: refused for who asks (no locked units; where
    votes count by membership, its developer is no member), and the proposal's votes then hold none of its. Where a
    fresh developer is a member already, it may vote: nobody without the right asks, and the row says so."""
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT  # noqa: PLC0415 (90-MZ: cycle)
    member = cfg.get("governance_weight_mode") == "member"
    if member and other.get("access_token"):
        st, me = await _rest(bag, parse, "GET", "/api/v1/membership/me", as_jwt=other["access_token"])
        if st != 200 or not isinstance(_d(me).get("is_member"), bool):
            return ef.ensure_asked(outcomes, (VOTE,), GOV_BY_OTHER, tier="2",
                                   why=f"votes count by membership here, and that developer's membership could not be read "
                                       f"(HTTP {st})")
        if _d(me)["is_member"]:
            return ef.ensure_asked(outcomes, (VOTE,), GOV_BY_OTHER, tier="2",
                                   why="votes count by membership here (GOVERNANCE_WEIGHT_MODE=member) and a fresh developer "
                                       "with an agent is a member already, so it may vote: nobody without the right asked")

    async def none_of_theirs() -> Optional[bool]:
        ok, got, _c = await _quiet(rpc, parse, "theprotocol_getProposalVotes", {"proposal_id": pid}, bag.developer_jwt)
        votes = _d(got).get("votes") if ok else None
        if not isinstance(votes, list):
            return None
        return not any(isinstance(v, dict) and v.get("voter_did") == other.get("did") for v in votes)
    await ef.by_another(rpc, parse, outcomes, VOTE,
                        {"agent_jwt": other.get("agent_jwt", ""), "proposal_id": pid, "vote_in_favor": False},
                        other, MAY_NOT, NOT_A_MEMBER if member else NO_LOCKED_UNITS, none_of_theirs, tier="2",
                        what=GOV_BY_OTHER)


async def _tally_by_another(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict], pid: Any,
                            other: Dict[str, Any]) -> bool:
    """91-MT: that agent tallies the run's proposal once its window has closed (the creator check comes first): refused
    for who asks, and the proposal's status then reads as before. Returns whether the sentinel's own tally is still
    judged."""
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT  # noqa: PLC0415 (90-MZ: cycle)

    async def status_now() -> str:
        ok, got, _c = await _quiet(rpc, parse, "theprotocol_getProposalDetail", {"proposal_id": pid}, bag.developer_jwt)
        return str(_d(got).get("status") or "") if ok else ""
    before = await status_now()

    async def as_before() -> Optional[bool]:
        now = await status_now()
        return None if not (before and now) else now == before
    return await ef.by_another(rpc, parse, outcomes, TALLY, {"agent_jwt": other.get("agent_jwt", ""), "proposal_id": str(pid)},
                               other, MAY_NOT, NOT_THE_CREATOR, as_before, tier="2", what=GOV_BY_OTHER)

async def lifecycle_earned_tally(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict]) -> None:
    """The sentinel opens a standard proposal with a five-second window (POST /governance/proposals takes
    duration_seconds; the createProposal tool's floor is one day), votes for it, and tallies it once the window has
    closed (tallyProposal). The premature tally of the phase-3 proposal stays as a refusal row (mcp_lifecycles)."""
    tool = "theprotocol_tallyProposal"
    tag = _tag()
    st, resp = await _rest(bag, parse, "POST", "/api/v1/governance/proposals", {
        "title": f"MCP tester five-second proposal {tag}",
        "description": "Opened, voted and tallied by the MCP tester in one run; it changes nothing.",
        "duration_seconds": 5, "proposal_type": "standard"}, as_jwt=bag.sentinel_jwt)
    pid = _d(resp).get("id") or _d(resp).get("proposal_id")
    if st not in (200, 201) or not pid:
        why = f"the sentinel could not open a short proposal (HTTP {st}: {ef.said(resp)})"
        ef.ensure_asked(outcomes, (VOTE, TALLY), GOV_BY_OTHER, tier="2", why=why)     # 91-MT
        return ef.unmeasured(outcomes, tool, "2", why)
    pid_arg = int(pid) if str(pid).isdigit() else pid
    t = ef.Throwaways(rpc, parse, bag, "tally")              # 91-MT: an agent of a second developer of the run's own
    try:
        o_dev = await t.developer("tally-other")
        o_agent = await t.agent(o_dev, "other")
        why = o_agent.get("why") or await _may_vote(rpc, parse, bag, o_agent, o_dev["access_token"])
        other = ({"access_token": o_dev["access_token"], "agent_jwt": o_agent["agent_jwt"], "did": o_agent["did"]}
                 if not why else {"why": why})
        await _vote_by_another(rpc, parse, bag, outcomes, pid_arg, other, await _config(rpc, parse, bag))
        await ef.step(rpc, parse, "theprotocol_castVote", "2",
                      {"agent_jwt": bag.sentinel_jwt, "proposal_id": pid_arg, "vote_in_favor": True},
                      bag.developer_jwt, {}, record_as_separate=False)
        await asyncio.sleep(7)
        tally_args = {"agent_jwt": bag.sentinel_jwt, "proposal_id": str(pid)}
        if await _tally_by_another(rpc, parse, bag, outcomes, pid_arg, other):
            ok, r = await ef.step(rpc, parse, tool, "2", tally_args, bag.developer_jwt, outcomes,
                                  expect_events=["ProposalTallied"], event_verifier=_ev(bag))
        else:
            ef.unmeasured(outcomes, tool, "2", "not reached: another developer's agent's tally went through or changed the "
                                               f"proposal ({ef.refusal_row(TALLY, GOV_BY_OTHER)} says which)")
            await _quiet(rpc, parse, tool, tally_args, bag.developer_jwt)
            ok, r = False, {}
    finally:
        ef.ensure_asked(outcomes, (VOTE, TALLY), GOV_BY_OTHER, tier="2", why="the flow ended before it asked")
        await t.close()
    if ok:
        _check(outcomes, tool, None if str(_d(r).get("status") or "").upper() in ("PASSED", "FAILED", "REJECTED",
                                                                                  "EXECUTED") else
               f"the tally answered status {_d(r).get('status')!r}")

        # the proposal reads closed after the tally. Read here, not recorded: getProposalDetail's own row is the
        # governance lifecycle's (two writers of one row, the last to finish winning, said nothing either would not)
        ok_d, body_d, _ = await rpc("theprotocol_getProposalDetail", {"proposal_id": pid_arg}, jwt=bag.developer_jwt,
                                    timeout=30)
        st_d = str(_d(parse(body_d)).get("status") or "") if ok_d else ""
        _check(outcomes, tool, f"getProposalDetail still reads status {st_d!r} after the tally"
               if st_d.upper() in ("VOTING", "ACTIVE", "PENDING") else None)


# ── public reads with a real subject ─────────────────────────────────────────────────────────────────────────────

_FIAT_FIXTURE_EMAIL = "mcp-throwaway-fiat-fixture@throwaway-pl.example.com"


async def lifecycle_earned_public_reads(rpc: RpcCall, parse: ParseResult, bag: Any,
                                        outcomes: Dict[str, dict]) -> None:
    """getOrgTrackRecord on the kept transparency fixture organization; getFiatPurchaseSession on the tester's own
    fixture purchase row (one, kept across nights: a checkout asked with provider 'phase-none', which the route writes
    and then marks failed before any payment provider is reached: no money, no account)."""
    m = ef.lc()
    await m._ensure_transparent_org(rpc, parse, bag)
    ok, body, _ = await rpc("theprotocol_listTransparentOrganizations", {"limit": 20}, jwt=bag.developer_jwt, timeout=30)
    orgs = _d(parse(body)).get("organizations") if ok else None
    org = next((o for o in (orgs or []) if isinstance(o, dict) and o.get("org_id")), None)
    org_id = (org or {}).get("org_id") or bag.flow_values.get("organization_id")
    if not org_id:
        ef.unmeasured(outcomes, "theprotocol_getOrgTrackRecord", "1", "no organization to read a track record of")
    else:
        ok, r = await ef.step(rpc, parse, "theprotocol_getOrgTrackRecord", "1", {"org_id": str(org_id)},
                              bag.developer_jwt, outcomes)
        if ok:
            _check(outcomes, "theprotocol_getOrgTrackRecord",
                   None if (str(_d(r).get("org_id")) == str(org_id) and isinstance(_d(r).get("verified_jobs"), int))
                   else "the track record does not belong to the organization asked for")

    tool = "theprotocol_getFiatPurchaseSession"
    cfg = await _config(rpc, parse, bag)
    if cfg.get("fiat_onramp_enabled") is not True:
        return ef.unmeasured(outcomes, tool, "1", "the fiat lane is switched off on this target (fiat_onramp_enabled)")
    sql = ("SELECT stripe_session_id FROM fiat_purchases WHERE customer_email = :e "
           "ORDER BY created_at DESC LIMIT 1")
    sid, why = await _db_one(bag, sql, {"e": _FIAT_FIXTURE_EMAIL})
    if not sid and not why:
        _st, reg = await _rest(bag, parse, "GET", "/api/v1/auth/registration-config")
        checkout = {"eur_amount": "1.00", "customer_email": _FIAT_FIXTURE_EMAIL, "tos_accepted": True,
                    "tos_version": str(_d(reg).get("tos_version") or ""), "provider": "phase-none"}
        http = getattr(bag, "http_in_target", None)
        if http is not None:   # anonymous, as a visitor asks it: the failed fixture row belongs to no developer
            await http("POST", "/api/v1/fiat/checkout-session", body=json.dumps(checkout).encode())
        else:
            await _rest(bag, parse, "POST", "/api/v1/fiat/checkout-session", checkout)
        sid, why = await _db_one(bag, sql, {"e": _FIAT_FIXTURE_EMAIL})
    if not sid:
        return ef.unmeasured(outcomes, tool, "1", f"no fixture purchase row could be read or made ({why or 'none'})")
    ok, r = await ef.step(rpc, parse, tool, "1", {"session_id": str(sid)}, bag.developer_jwt, outcomes)
    if ok:
        _check(outcomes, tool, None if str(_d(r).get("stripe_session_id")) == str(sid) else
               "the answer is not the purchase session asked for")


# ── the account recovery chain on a throwaway developer ──────────────────────────────────────────────────────────

AUTH_TOOLS = (("theprotocol_authVerifyEmail", "1"), ("theprotocol_authRecoverAccount", "1"),
              ("theprotocol_authSetNewPassword", "1"), ("theprotocol_authResetPassword", "1"))


async def _reset_by_mail(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict], email: str, dev_id: int,
                         final: str, login: Any) -> str:
    """authResetPassword with the token forgot-password stored: the new password signs in, the one before it no longer
    does, the stored token is spent (90-MW) and refused a second time. Returns the password in force afterwards. The token
    stays inside this function: in no row, no log and no answer."""
    m = ef.lc()
    await rpc("theprotocol_authForgotPassword", {"email": email}, jwt=bag.developer_jwt, timeout=30)
    rt, why = await _db_one(bag, "SELECT password_reset_token FROM developers WHERE id = :i", {"i": dev_id})
    if not rt:
        ef.unmeasured(outcomes, "theprotocol_authResetPassword", "1",
                      f"forgot-password stored no reset token for the throwaway ({why or 'none'})")
        return final
    p3 = m._fresh_password(avoid=final)
    okp, _ = await ef.step(rpc, parse, "theprotocol_authResetPassword", "1",
                           {"token": str(rt), "new_password": p3}, bag.developer_jwt, outcomes)
    if not okp:
        return final
    prior, final = final, p3
    cleared, why_c = await _db_one(bag, "SELECT password_reset_token IS NULL FROM developers WHERE id = :i", {"i": dev_id})
    if login is not None:
        c_new, _t1 = await login(email, p3)
        c_old, _t2 = await login(email, prior)
        _check(outcomes, "theprotocol_authResetPassword",
               None if str(c_new).startswith("2") and not str(c_old).startswith("2") else
               f"after the reset the new password logs in {c_new}, the one before it {c_old}")
    _check(outcomes, "theprotocol_authResetPassword",
           None if why_c or cleared in (True, 1, "t", "true") else
           "after the reset the developer still holds the reset token it used")
    await ef.refusal_step(rpc, parse, "theprotocol_authResetPassword", "1",
                          {"token": str(rt), "new_password": m._fresh_password(avoid=p3)},
                          bag.developer_jwt, outcomes, "a reset token already used", codes=(400,))
    return final


async def lifecycle_earned_auth_chain(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict]) -> None:
    """One throwaway developer T, registered here (authRegister's answer carries its recovery keys, which the runner's
    mint does not keep), walks the four public account tools in order, each on T alone:

      authVerifyEmail      a verification token written onto T's own row (this frame verifies at registration, so no
                           developer holds one; the write is guarded by T's id and its throwaway email);
      authRecoverAccount   T's first recovery key, then the same key again (burned: a refusal row);
      authSetNewPassword   the password-set token the recovery answered; T logs in with the new password only;
      authResetPassword    the reset token forgot-password stored for T, read from T's row; then again (cleared: a
                           refusal row).
    T asks for its own deletion with its final password. No value moves. Where the target registers only with an
    invite (a cloud operator: beta_invite_required), T registers with one the run asks its admin for
    (bag.registration_invite)."""
    tag = _tag()
    m = ef.lc()
    email = f"mcp-throwaway-authchain-{tag}@throwaway-pl.example.com"
    p1 = m._fresh_password()
    reg_args = {"name": f"mcp-throwaway-authchain-{tag}", "email": email, "password": p1}
    invite = getattr(bag, "registration_invite", None)
    if invite is not None:
        code, why = await invite()
        if not code:
            return _unmeasured_all(outcomes, AUTH_TOOLS, f"the target registers only with an invite, and none was "
                                                         f"had ({why})")
        reg_args["invite_code"] = code
    ok, reg = await ef.step(rpc, parse, "theprotocol_authRegister", "1", reg_args,
                            bag.developer_jwt, {}, record_as_separate=False)
    if not ok:
        return _unmeasured_all(outcomes, AUTH_TOOLS, f"no throwaway developer could be registered ({ef.said(reg)})")
    keys = _d(reg).get("recovery_keys")
    final = p1
    login = getattr(bag, "dev_login", None)
    try:
        dev_id, why = await _db_one(bag, "SELECT id FROM developers WHERE email = :e", {"e": email})
        if not dev_id:
            return _unmeasured_all(outcomes, AUTH_TOOLS, f"the throwaway developer's row was not found ({why})")
        # 1. verify: a token written onto T's own row (guarded: its id AND its throwaway email)
        vt = uuid.uuid4().hex
        n, why = await _db_write(
            bag, "UPDATE developers SET is_verified = false, email_verification_token = :t, "
            "verification_token_expires = now() + interval '1 hour' "
            "WHERE id = :i AND email = :e AND email LIKE 'mcp-throwaway-%@throwaway-pl.example.com'",
            {"t": vt, "i": int(dev_id), "e": email})
        if n != 1:
            ef.unmeasured(outcomes, "theprotocol_authVerifyEmail", "1",
                          f"no verification token could be put on the throwaway's row ({why or f'{n} rows'})")
        else:
            okv, _rv = await ef.step(rpc, parse, "theprotocol_authVerifyEmail", "1", {"token": vt},
                                     bag.developer_jwt, outcomes)
            if okv:
                verified, why = await _db_one(bag, "SELECT is_verified FROM developers WHERE id = :i",
                                              {"i": int(dev_id)})
                if why:   # the read failed, which says nothing about the product: the effect is not measured
                    ef.unmeasured(outcomes, "theprotocol_authVerifyEmail", "1",
                                  f"the throwaway's row could not be read back after its token was used ({why})")
                else:
                    _check(outcomes, "theprotocol_authVerifyEmail",
                           None if verified is True else "the throwaway's row is not verified after its token was used")
        # 2. recover with the first recovery key; 3. set the new password with the token it answers
        if not (isinstance(keys, list) and keys):
            _unmeasured_all(outcomes, AUTH_TOOLS[1:3], "authRegister's answer carried no recovery keys")
        else:
            okr, rr = await ef.step(rpc, parse, "theprotocol_authRecoverAccount", "1",
                                    {"email": email, "recovery_key": keys[0]}, bag.developer_jwt, outcomes)
            set_tok = _d(rr).get("access_token") if okr else None
            if okr:
                await ef.refusal_step(rpc, parse, "theprotocol_authRecoverAccount", "1",
                                      {"email": email, "recovery_key": keys[0]}, bag.developer_jwt, outcomes,
                                      "a recovery key already used", codes=(400,),
                                      text="Invalid email or recovery key")
            if not set_tok:
                ef.unmeasured(outcomes, "theprotocol_authSetNewPassword", "1",
                              "the recovery answered no password-set token")
            else:
                p2 = m._fresh_password(avoid=p1)
                oks, _ = await ef.step(rpc, parse, "theprotocol_authSetNewPassword", "1",
                                       {"token": set_tok, "new_password": p2}, bag.developer_jwt, outcomes)
                if oks:
                    final = p2
                    # the token sets a password once: the route refuses it once the account's version has moved
                    await ef.refusal_step(rpc, parse, "theprotocol_authSetNewPassword", "1",
                                          {"token": set_tok, "new_password": m._fresh_password(avoid=p2)},
                                          bag.developer_jwt, outcomes, "a password-set token already used",
                                          codes=(401,), text="Invalid or expired")
                    if login is not None:
                        c_new, _t1 = await login(email, p2)
                        c_old, _t2 = await login(email, p1)
                        _check(outcomes, "theprotocol_authSetNewPassword",
                               None if (str(c_new).startswith("2") and not str(c_old).startswith("2")) else
                               f"after the change the new password logs in {c_new}, the old one {c_old}")
        # 4. reset with the token forgot-password stored for T
        final = await _reset_by_mail(rpc, parse, bag, outcomes, email, int(dev_id), final, login)
    finally:
        await m._schedule_own_deletion(rpc, bag, email, final, "the earned auth chain's throwaway")


# ── the forge: an eval suite of the run's own, run by the sentinel on itself ─────────────────────────────────────

async def lifecycle_earned_forge_eval(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict]) -> None:
    """runForgeEval (_forge_eval); 90-MZ: its who-may row stands in every run, NOT MEASURED where the flow never asked."""
    try:
        await _forge_eval(rpc, parse, bag, outcomes)
    finally:
        ef.ensure_asked(outcomes, ("theprotocol_runForgeEval",), tier="2")


async def _forge_eval(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict]) -> None:
    """runForgeEval where the target lets an agent trigger a run (getForgeStatus reports flags.evals_agent_trigger):
    the admin makes a disabled throwaway suite with one health task (no pay, no reputation signal), the sentinel runs
    it on itself, the admin deletes the suite. Where the trigger is switched off, the switch's refusal is a refusal row
    and the tool's own row says the run is switched off here."""
    tool = "theprotocol_runForgeEval"
    tag = _tag()
    ok, body, _ = await rpc("theprotocol_getForgeStatus", {}, jwt=bag.developer_jwt, timeout=30)
    status = _d(parse(body)) if ok else {}
    if status.get("enabled") is not True:
        return ef.unmeasured(outcomes, tool, "2", "the forge is switched off on this target (FORGE_ENABLED)")
    if _d(status.get("flags")).get("evals_agent_trigger") is not True:
        await ef.refusal_step(rpc, parse, tool, "2", {"agent_jwt": bag.sentinel_jwt, "suite_id": 999999999},
                              bag.developer_jwt, outcomes, "while agent-triggered runs are switched off",
                              codes=(403,), text="EVALS_AGENT_TRIGGER_ENABLED")
        return ef.unmeasured(outcomes, tool, "2", "agent-triggered eval runs are switched off on this target "
                                                  "(EVALS_AGENT_TRIGGER_ENABLED); the switch's refusal is a refusal row")
    await _forge_on_another(rpc, parse, bag, outcomes)
    sid = None
    try:
        st, resp = await _rest(bag, parse, "POST", "/api/v1/admin/evals/suites", {
            "key": f"mcp-tester-forge-{tag}"[:80], "name": "MCP tester forge probe, deleted in the same run",
            "task_type": "http_probe", "enabled": False, "pay_per_task": "0", "emit_reputation_signal": False})
        sid = _d(resp).get("id")
        if st != 200 or not isinstance(sid, int):
            return ef.unmeasured(outcomes, tool, "2", f"no eval suite could be made (HTTP {st}: {ef.said(resp)})")
        st, resp = await _rest(bag, parse, "POST", f"/api/v1/admin/evals/suites/{sid}/tasks",
                               {"name": "health", "input": {"path": "/health"}, "scorer": "status_ok"})
        if st not in (200, 201):
            return ef.unmeasured(outcomes, tool, "2", f"the suite took no task (HTTP {st}: {ef.said(resp)})")
        ok, r = await ef.step(rpc, parse, tool, "2", {"agent_jwt": bag.sentinel_jwt, "suite_id": sid},
                              bag.developer_jwt, outcomes)
        if ok:
            _check(outcomes, tool, None if (_d(r).get("suite_id") == sid and _d(r).get("run_id")) else
                   "the answer names no run of the suite asked for")
        if ok and _d(r).get("run_id"):
            # 90-MX: the run is in the agent's eval results (the route answers once the suite ran), under the suite's key; read
            # before the suite is deleted, as the results name a suite's key only while it exists. No MCP tool reads these
            # results: the read is the REST route, and effect_rows.COUNTED says so
            key, run = f"mcp-tester-forge-{tag}"[:80], str(_d(r).get("run_id"))
            st, res = await _rest(bag, parse, "GET", f"/api/v1/evals/agents/{bag.sentinel_did}/results", params={"limit": 100})
            mine = [x for x in _d(res).get("results") or [] if isinstance(x, dict) and str(x.get("run_id")) == run]
            _check(outcomes, tool, _forge_result_problem(st, mine, key, run))
    finally:
        if isinstance(sid, int):
            await _rest(bag, parse, "DELETE", f"/api/v1/admin/evals/suites/{sid}")


_NOT_ITS_TARGET = "Evaluating another agent requires owning it"   # 90-MZ: routers/forge._eval_target_refusal, 403
_NO_SUITE = 999999999                       # a suite that does not exist: a run let through would find nothing to run


async def _forge_on_another(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict]) -> None:
    """90-MZ: the sentinel runs an eval naming as target_did an agent of a second developer of the run's own: refused 403
    before the suite is looked up, and no eval result stands for that agent (refusal row "runForgeEval on another
    developer's agent"). The suite named does not exist, so a call let through runs nothing either."""
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT  # noqa: PLC0415 (90-MZ: cycle)
    t = ef.Throwaways(rpc, parse, bag, "forge")
    try:
        stranger = await t.developer("forge-other")
        theirs = await t.agent(stranger, "f") if not stranger.get("why") else stranger
        asker = {"why": theirs["why"]} if theirs.get("why") else {"access_token": bag.developer_jwt}

        async def no_result_for_theirs() -> Optional[bool]:
            st, res = await _rest(bag, parse, "GET", f"/api/v1/evals/agents/{theirs.get('did')}/results",
                                  params={"limit": 100})
            return None if st != 200 else not (_d(res).get("results") or [])
        await ef.by_another(rpc, parse, outcomes, "theprotocol_runForgeEval",
                            {"agent_jwt": bag.sentinel_jwt, "suite_id": _NO_SUITE, "target_did": theirs.get("did")},
                            asker, MAY_NOT, _NOT_ITS_TARGET, no_result_for_theirs, tier="2")
    finally:
        await t.close()


def _line_change_problem(got: Dict[str, Any], digest: str, slug: str) -> Optional[str]:
    """What getCodeChange gets wrong about a change just proposed into the run's line, or None."""
    c = _d(got)
    if c.get("state") != "proposed" or c.get("commit") != digest:
        return f"read back, the change is {c.get('state')!r} at {str(c.get('commit'))[:12]!r}, not proposed at the commit sent"
    if _d(c.get("code_distribution")).get("slug") != slug:
        return f"read back, the change is not in the line {slug!r} ({str(c.get('code_distribution'))[:80]})"
    return None


def _bid_problem(got: Dict[str, Any], bidder: str) -> Optional[str]:
    """What guildGetOrder gets wrong about the bid just made, or None: one live bid by the bidder at DUST."""
    bids = [b for b in _d(got).get("bids") or [] if isinstance(b, dict) and b.get("bidder_did") == bidder]
    if len(bids) != 1:
        return f"the order lists {len(bids)} bids by the worker, not the one it made"
    try:
        price = Decimal(str(bids[0].get("price")))
    except (InvalidOperation, ValueError):
        price = None
    if price != Decimal(DUST):
        return f"the worker's bid reads price={bids[0].get('price')!r}, not {DUST}"
    return None


def _submitted_problem(got: Dict[str, Any], worker: str) -> Optional[str]:
    """What guildGetOrder gets wrong about the work just submitted, or None."""
    o = _d(_d(got).get("order"))
    if o.get("status") != "submitted" or o.get("worker_did") != worker:
        return f"the order reads status={o.get('status')!r} worker={o.get('worker_did')!r}, not submitted by the worker"
    n = [e for e in _d(got).get("events") or [] if isinstance(e, dict) and e.get("event_type") == "submitted"]
    if len(n) != 1:
        return f"the order lists {len(n)} 'submitted' events, not one"
    return None


def _forge_result_problem(st: int, mine: List[Dict[str, Any]], key: str, run: str) -> Optional[str]:
    """What the agent's eval results get wrong about the run just made (one task, so one result), or None."""
    if st != 200:
        return f"the agent's eval results could not be read (HTTP {st})"
    if len(mine) != 1:
        return f"the agent's eval results list {len(mine)} results of run {run}, not the one its one task made"
    if mine[0].get("suite") != key:
        return f"run {run}'s result names suite {mine[0].get('suite')!r}, not {key!r}"
    return None


# ── a bid on the peer frame: an order the run posts there, a bidder bonded here ───────────────────────────────────

class _Peer:
    """The peer frame's registry, named by its container (API_TEST_FED_B_CONTAINER, as the federation suite's rig names
    it): curl to the container's own localhost:8000, the body through stdin. exec_in_container sends such a call over
    HTTP first (api_tests/http_road, 79-TH) and through a docker socket only where no road is found. None where no peer
    is named, or neither a road nor a socket reaches it."""

    def __init__(self, container: str):
        self.container = container

    @classmethod
    def from_env(cls) -> Optional["_Peer"]:
        c = os.environ.get("API_TEST_FED_B_CONTAINER", "")
        if not c:
            return None
        from agentvault_registry.api_tests import http_road     # noqa: PLC0415
        base, _how = http_road.registry_base(c)      # 91-MT: the HTTP road first, the socket second
        return cls(c) if base or os.path.exists("/var/run/docker.sock") else None

    async def rest(self, method: str, path: str, body: Any = None, *, bearer: str = "", form: bool = False,
                   timeout: int = 30) -> Tuple[int, Any]:
        from urllib.parse import urlencode
        from agentvault_registry.api_tests.multiframe_helpers import _HTTP_MARKER, _split_http_body_code, \
            exec_in_container
        data = (urlencode(body or {}) if form else json.dumps(body)) if body is not None else ""
        ctype = "application/x-www-form-urlencoded" if form else "application/json"
        script = ((f"echo '{base64.b64encode(data.encode()).decode()}' | base64 -d | " if data else "")
                  + f"curl -sS --connect-timeout 5 --max-time {timeout} -X {method} "
                  + (f"-H 'Authorization: Bearer {bearer}' " if bearer else "")
                  + f"-H 'Content-Type: {ctype}' " + ("--data-binary @- " if data else "")
                  + f"-w '\\n{_HTTP_MARKER}%{{http_code}}--' 'http://localhost:8000{path}'")
        rc, out = await asyncio.to_thread(exec_in_container, self.container, ["sh", "-c", script], timeout + 10)
        text, code = _split_http_body_code(out or "")
        try:
            parsed = json.loads(text) if text.strip() else {}
        except ValueError:
            parsed = {"_text": text[:300]}
        return (int(code) if code.isdigit() else 0), parsed

    async def mcp(self, parse: ParseResult, tool: str, args: Dict[str, Any], jwt: str) -> Tuple[int, Dict[str, Any]]:
        st, env = await self.rest("POST", "/mcp/rpc", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                       "params": {"name": tool, "arguments": args}}, bearer=jwt)
        return st, _d(parse(env)) if st == 200 and not _d(env).get("error") else _d(env)


GUILD_XREG = "theprotocol_guildCrossRegistryBid"
# 91-MT group 1: a firm bid names an organization; the bidder must be one of its agents (routers/guild._validate_firm_bid)
XBID_FIRM = "by its bidder as the firm of the run's own organization it is not in"
XBID_NOT_MEMBER = "You are not a member of that organization"


async def _firm_bid_refused(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict], peer: "_Peer",
                            oid: str, target: str, B: Dict[str, Any], tag: str) -> None:
    """91-MT group 1: after the run's own bid, the same bidder bids again as the firm of an organization the run founds and
    does not put it in: refused here (403, the membership sentence) before anything is forwarded; right after, the peer's
    order lists the same bids and the bidder's balance reads as before. The organization is deleted after."""
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT  # noqa: PLC0415 (90-MZ: cycle)
    name = ef.refusal_row(GUILD_XREG, XBID_FIRM)
    ok, body, code = await rpc("theprotocol_createOrganization", {
        "name": f"mcp-xbid-firm-{tag}"[:100], "description": "MCP tester: a firm the bidder is not in (deleted after)"},
        jwt=bag.developer_jwt, timeout=30)
    org_id = str(_d(parse(body)).get("id") or "") if ok else ""
    if not org_id:
        return ef.unmeasured(outcomes, name, "2", f"NOT MEASURED: the run could not found an organization (HTTP {code})")

    async def now() -> Optional[Tuple[Tuple[str, ...], Optional[str]]]:
        st, held = await peer.rest("GET", f"/api/v1/guild/orders/{oid}")
        okb, bal, _c = await rpc("theprotocol_getMyBalance", {"agent_jwt": B["agent_jwt"]}, jwt=bag.developer_jwt, timeout=20)
        balance = _d(parse(bal)).get("liquid_balance") if okb else None
        if st != 200 or balance is None:
            return None
        bids = tuple(sorted(f"{_d(b).get('bidder_did')}|{_d(b).get('price')}" for b in (_d(held).get("bids") or [])))
        return bids, str(balance)
    try:
        was = await now()
        await ef.refusal_step(rpc, parse, GUILD_XREG, "2", {
            "agent_jwt": B["agent_jwt"], "target_registry_url": target, "order_id": str(oid), "action": "bid",
            "price": DUST, "eta_seconds": 3600, "pitch": f"MCP tester firm bid {tag}", "on_behalf_of_org_id": org_id},
            bag.developer_jwt, outcomes, XBID_FIRM, codes=tuple(sorted(MAY_NOT)), text=XBID_NOT_MEMBER)
        after = await now()
        kept = None if was is None or after is None else after == was
        row = outcomes.get(name) or {}
        if kept is False:
            row["healthy"], row["skip_reason"] = False, None
            row["fail_reason"] = (f"{row['fail_reason']}; " if row.get("fail_reason") else "") + (
                f"BUG-FIND: guildCrossRegistryBid: after the refused firm bid the peer's bids or the bidder's balance read "
                f"{after}, not {was}")
        elif kept is None and row.get("healthy"):
            outcomes[name] = ef.lc()._not_measured(name, "2", "NOT MEASURED: guildCrossRegistryBid was refused, and the "
                                                              "peer's order or the bidder's balance could not be read around it")
            outcomes[name]["tool_name"] = name
    finally:
        await rpc("theprotocol_deleteOrganization", {"org_id": org_id}, jwt=bag.developer_jwt, timeout=30)


async def lifecycle_earned_guild_cross_registry(rpc: RpcCall, parse: ParseResult, bag: Any,
                                                outcomes: Dict[str, dict]) -> None:
    """guildCrossRegistryBid on an order the run posts at the peer frame (_guild_cross_registry); 91-MT: its firm bid row
    stands in every run, NOT MEASURED with the reason where the flow never asked it."""
    try:
        await _guild_cross_registry(rpc, parse, bag, outcomes)
    finally:
        ef.ensure_asked(outcomes, (GUILD_XREG,), XBID_FIRM, tier="2",
                        why=str((outcomes.get(GUILD_XREG) or {}).get("skip_reason") or "")
                        or "the flow ended before the run's own bid was listed at the peer")


async def _guild_cross_registry(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict]) -> None:
    """guildCrossRegistryBid on an order the run posts at the peer frame. There an agent of the peer admin's, given
    0.01 from the peer's treasury, posts a 0.01 task; here an agent of the runner's with a backstop bond bids on it
    through this registry, once the peer's mirror of its card reads bonded (the peer gates a remote bid on its mirror;
    a fresh bonded card reached sbx-beta within 30 s, measured 2026-10-24). The peer's order must list the bid. The
    poster then cancels (the bounty comes back to it) and both agents are deleted. The bid is only ever placed on the
    run's own order, so nothing of it stays at another party's."""
    tag = _tag()
    peer = _Peer.from_env()
    if peer is None:
        return ef.unmeasured(outcomes, GUILD_XREG, "2", "needs the peer frame: no peer registry container is named "
                             "here (API_TEST_FED_B_CONTAINER), or this process has no docker socket to reach it")
    creds = {"username": os.environ.get("API_TEST_FED_B_EMAIL", ""), "password": os.environ.get("API_TEST_FED_B_PASSWORD", "")}
    st, tok = await peer.rest("POST", "/api/v1/auth/login", creds, form=True)
    creds = {}
    dev_b = _d(tok).get("access_token") if st == 200 else None
    if not dev_b:
        return ef.unmeasured(outcomes, GUILD_XREG, "2", f"the peer admin could not sign in (HTTP {st})")
    _st, pcfg = await peer.rest("GET", "/api/v1/public/registry-config")
    name = str(_d(pcfg).get("registry_name") or "")
    row, why = (await _db_one(bag, "SELECT name FROM peer_registries WHERE status = 'ACTIVE' "
                                   "AND lower(name) = lower(:n)", {"n": name})) if name else (
        None, "the peer named no registry_name")
    if not row:
        return ef.unmeasured(outcomes, GUILD_XREG, "2", f"this registry holds no ACTIVE peer row for the peer frame "
                             f"{name!r} ({why or 'no row'})")
    t = ef.Throwaways(rpc, parse, bag, "xbid")
    poster: Dict[str, Any] = {}
    oid: Optional[str] = None
    try:
        st, made = await peer.mcp(parse, "theprotocol_createAgent", {
            "name": f"mcp-xbid-poster-{tag}", "description": "MCP tester: posts one task for a cross-registry bid "
                                                             "(cancelled and deleted after)"}, dev_b)
        poster = {"did": made.get("did") or made.get("agent_did"), "cid": made.get("client_id"),
                  "sec": made.get("client_secret")}
        if not all(poster.values()):
            return ef.unmeasured(outcomes, GUILD_XREG, "2", f"no poster agent at the peer (HTTP {st}: {ef.said(made)})")
        st, ptok = await peer.rest("POST", "/api/v1/auth/agent/token",
                                   {"username": poster["cid"], "password": poster["sec"]}, form=True)
        poster["sec"] = None
        p_jwt = _d(ptok).get("access_token")
        st_f, fund = await peer.rest("POST", "/api/v1/teg/treasury/fund-agent", {
            "target_agent_did": poster["did"], "amount": DUST, "reason": "admin_grant",
            "reference_id": f"mcp-xbid-{tag}"}, bearer=dev_b)
        if not p_jwt or st_f != 200:
            return ef.unmeasured(outcomes, GUILD_XREG, "2", f"the peer's poster could not be funded (token "
                                 f"{bool(p_jwt)}, fund HTTP {st_f}: {ef.said(fund)})")
        st, order = await peer.rest("POST", "/api/v1/guild/orders", {
            "title": f"MCP tester cross-registry bid {tag}", "bounty": float(DUST), "deadline_seconds": 3600,
            "spec": "Posted by the MCP tester for one bid from another registry; cancelled in the same run.",
            "required_skills": _FIXTURE_TAGS},      # V0681 80-FT: off the peer's public board (an older peer keeps it as a skill)
            bearer=p_jwt)
        oid = _d(order).get("id") or _d(order).get("order_id")
        if not oid:
            return ef.unmeasured(outcomes, GUILD_XREG, "2", f"the peer took no order (HTTP {st}: {ef.said(order)})")
        B = await t.agent(_admin_dev(bag), "bidder")
        if B.get("why"):
            return ef.unmeasured(outcomes, GUILD_XREG, "2", f"no bidder agent here ({B['why']})")
        why = await _backstop(bag, parse, B["did"])
        if why:
            return ef.unmeasured(outcomes, GUILD_XREG, "2", why.replace("provider", "bidder"))
        mirrored = False
        for _ in range(12):     # up to two minutes for the peer's mirror of the bidder's card to read bonded
            _st, found = await peer.rest("GET", f"/api/v1/agent-cards/discover?q={B['did']}&limit=3")
            mirrored = any(_d(i).get("agent_did") == B["did"] and _d(i).get("is_bonded") is True
                           for i in (_d(found).get("items") or []))
            if mirrored:
                break
            await asyncio.sleep(10)
        if not mirrored:
            return ef.unmeasured(outcomes, GUILD_XREG, "2", "the peer's mirror of the bidder's card did not read bonded "
                                 "within two minutes (the peer gates a remote bid on it)")
        ok, r = await ef.step(rpc, parse, GUILD_XREG, "2", {
            "agent_jwt": B["agent_jwt"], "target_registry_url": str(row), "order_id": str(oid), "action": "bid",
            "price": DUST, "eta_seconds": 3600, "pitch": f"MCP tester cross-registry bid {tag}"},
            bag.developer_jwt, outcomes)
        if ok:
            _st, held = await peer.rest("GET", f"/api/v1/guild/orders/{oid}")
            bids = _d(held).get("bids") or []
            listed = any(_d(b).get("bidder_did") == B["did"] for b in bids)
            _check(outcomes, GUILD_XREG, None if listed else f"the peer's order lists no bid by the bidder ({len(bids)} bid(s))")
            if listed:
                await _firm_bid_refused(rpc, parse, bag, outcomes, peer, str(oid), str(row), B, tag)
    finally:
        if oid and poster.get("did"):
            await peer.rest("POST", f"/api/v1/guild/orders/{oid}/cancel", {}, bearer=p_jwt or "")
        if poster.get("did"):
            await peer.rest("DELETE", f"/api/v1/developers/me/agents/{poster['did']}", bearer=dev_b)
        await t.close()


# ── the local Guild where phase 3 staged no orders (a cloud operator's run) ───────────────────────────────────────

GUILD_LOCAL_TOOLS = (
    ("theprotocol_guildPostOrder", "2"), ("theprotocol_guildGetOrder", "1"), ("theprotocol_guildBid", "2"),
    ("theprotocol_guildAward", "2"), ("theprotocol_guildSubmitWork", "2"), ("theprotocol_guildVerify", "2"),
    ("theprotocol_guildCancelOrder", "2"),
)
# the five orders the lifecycle opens, by the tool each one is parked for
GUILD_LOCAL_ORDERS = ("read", "award", "submit", "verify", "cancel")
# what every one of them must end as: settled (verified and paid) or cancelled (the bounty refunded)
GUILD_TERMINAL = ("settled", "cancelled")
GUILD_CLOSED_ROW = "guild: every order the run opened ends settled or cancelled"


def sandbox_stated(read: bool, code: Any, cfg: Any) -> Tuple[bool, str]:
    """Whether the target ITSELF states "sandbox" (registry-config's `environment`, core/registry_environment.py, V0644).
    Only that exact string stages a money-moving fixture (agentvault2-aa, 2026-10-26); everything else is no sandbox
    and is named: "production", a field the target does not state, another value or another case, a config not read."""
    if not read or not isinstance(cfg, dict):
        return False, f"the target's registry-config could not be read (HTTP {code})"
    if "environment" not in cfg:
        return False, "the target's registry-config states no environment (a release before V0644)"
    env = cfg.get("environment")
    if env == "sandbox":
        return True, ""
    return False, f"the target states environment {env!r}, not 'sandbox'"


async def _guild_held(rpc: RpcCall, parse: ParseResult, did: str, owner_jwt: str) -> Optional[Decimal]:
    """What `did` holds, read as Throwaways reads it before returning it; None when unread (never a zero)."""
    ok, body, _code = await rpc("theprotocol_getBatchAgentBalances", {"agent_dids": [did]}, jwt=owner_jwt, timeout=20)
    entry = _d(_d(_d(parse(body)).get("balances")).get(did)) if ok else {}
    if not entry or entry.get("error"):
        return None
    try:
        held = Decimal(str(entry.get("balance")))
    except (InvalidOperation, ValueError):
        return None
    return held if held.is_finite() else None


async def _guild_status(rpc: RpcCall, parse: ParseResult, oid: str, jwt: str) -> str:
    ok, body, _code = await rpc("theprotocol_guildGetOrder", {"order_id": oid}, jwt=jwt, timeout=20)
    return str(_d(_d(parse(body)).get("order")).get("status") or "") if ok else ""


async def close_guild_orders(rpc: RpcCall, parse: ParseResult, oids: List[str], poster_jwt: str, worker_jwt: str,
                             jwt: str) -> Dict[str, str]:
    """Every order in `oids` driven to settled or cancelled through the guild's own routes, then read back: an open one
    cancelled by its poster (the bounty refunded), an awarded one delivered by its worker and verified by its poster, a
    submitted one verified. Returns each order's status as read back after the pass (empty when unread); one only an
    admin can move (disputed) is left as it is and reads so."""
    for oid in oids:
        st = await _guild_status(rpc, parse, oid, jwt)
        if st == "open":
            await rpc("theprotocol_guildCancelOrder", {"order_id": oid, "agent_jwt": poster_jwt}, jwt=jwt, timeout=30)
            continue
        if st == "awarded":
            await rpc("theprotocol_guildSubmitWork", {"order_id": oid, "deliverable_text": "MCP tester: closing the "
                      "run's own order", "agent_jwt": worker_jwt}, jwt=jwt, timeout=30)
            st = await _guild_status(rpc, parse, oid, jwt)
        if st == "submitted":
            await rpc("theprotocol_guildVerify", {"order_id": oid, "accept": True, "stars": 5,
                      "agent_jwt": poster_jwt}, jwt=jwt, timeout=30)
    return {oid: await _guild_status(rpc, parse, oid, jwt) for oid in oids}


async def lifecycle_earned_guild_local(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict]) -> None:
    """The local Guild on a run whose phase 3 staged no orders (a cloud operator's). A frame's phase 3 posts its own and
    its contracts measure them, so there this does nothing. agentvault2-aa's conditions (2026-10-26): it stages only where
    the target itself states "sandbox" (sandbox_stated), where the treasury funds the poster and the poster then holds
    every bounty; otherwise every guild row stays NOT MEASURED with what was read. A poster and a worker of the runner's
    (the worker bonded by the backstop, which a bid needs) open five orders of DUST each, every leg on the guild's own
    routes: one read and bid on (guildGetOrder, guildBid), one awarded (guildAward), one delivered (guildSubmitWork), one
    verified and paid (guildVerify), one cancelled (guildCancelOrder). Then every order is closed in the same run and
    read back, and the run's own row says whether each ends settled or cancelled (GUILD_CLOSED_ROW). What the two
    agents hold goes back to the treasury when they are deleted (Throwaways)."""
    if _d(getattr(bag, "flow_values", None)).get("guild_order_id"):
        return
    ok, body, code = await rpc("theprotocol_getPublicRegistryConfig", {}, jwt=bag.developer_jwt, timeout=30)
    staged, why = sandbox_stated(bool(ok), code, _d(parse(body)) if ok else None)
    if not staged:
        return _unmeasured_all(outcomes, GUILD_LOCAL_TOOLS, "guild orders are staged only where the target itself "
                               f"states 'sandbox': {why}")
    ok, body, code = await rpc("theprotocol_guildListOrders", {"limit": 1}, jwt=bag.developer_jwt, timeout=20)
    if not ok:
        said = ef.said(_d(parse(body)))
        return _unmeasured_all(outcomes, GUILD_LOCAL_TOOLS, "the Guild's order list answered HTTP "
                               f"{code} ({said}): the Guild is not usable here")
    tag = _tag()
    t = ef.Throwaways(rpc, parse, bag, "guild")
    P: Dict[str, Any] = {}
    W: Dict[str, Any] = {}
    oids: Dict[str, str] = {}
    try:
        P = await t.agent(_admin_dev(bag), "poster")
        # V0664 (session-lead seq 4287): the worker is ANOTHER developer's agent. The self-dealing gate refuses an order
        # one developer posts and bids on ("a Guild order is for someone else's work"), and it is right
        W = await t.agent(await t.developer("guild-worker"), "worker")
        if P.get("why") or W.get("why"):
            return _unmeasured_all(outcomes, GUILD_LOCAL_TOOLS, f"no poster or worker agent ({P.get('why') or W.get('why')})")
        need = Decimal(DUST) * len(GUILD_LOCAL_ORDERS)
        st, resp = await _rest(bag, parse, "POST", "/api/v1/teg/treasury/fund-agent", {
            "target_agent_did": P["did"], "amount": format(need * 2, "f"), "reason": "admin_grant",
            "reference_id": f"mcp-guild-{tag}"})
        if st != 200:
            return _unmeasured_all(outcomes, GUILD_LOCAL_TOOLS, f"the treasury could not fund the poster (HTTP {st}: "
                                   f"{ef.said(resp)})")
        held = await _guild_held(rpc, parse, P["did"], bag.developer_jwt)
        if held is None or held < need:
            shown = "an unread balance" if held is None else format(held, "f")
            return _unmeasured_all(outcomes, GUILD_LOCAL_TOOLS, f"the poster holds {shown} after funding, and the "
                                   f"{len(GUILD_LOCAL_ORDERS)} bounties need {need}")
        why = await _backstop(bag, parse, W["did"], W.get("owner_jwt"))
        if why:
            return _unmeasured_all(outcomes, GUILD_LOCAL_TOOLS, why.replace("provider", "worker"))
        for i, role in enumerate(GUILD_LOCAL_ORDERS):
            ok, r = await ef.step(rpc, parse, "theprotocol_guildPostOrder", "2", {
                "title": f"MCP tester guild {role} {tag}", "bounty": DUST, "required_skills": _FIXTURE_TAGS,   # V0681 80-FT
                "agent_jwt": P["agent_jwt"]},
                bag.developer_jwt, outcomes, record_as_separate=(i == 0))
            oid = str(_d(r).get("order_id") or "")
            if i == 0 and ok:
                _check(outcomes, "theprotocol_guildPostOrder",
                       "the answer names no order id" if not oid else _status_is("open")(r))
            if not (ok and oid):
                return _unmeasured_all(outcomes, GUILD_LOCAL_TOOLS, f"only {len(oids)} of the "
                                       f"{len(GUILD_LOCAL_ORDERS)} orders could be posted ({ef.said(r)})")
            oids[role] = oid

        async def bid(oid: str) -> Optional[str]:
            """The worker bids (a staging leg, no row); the bid's own id, from its answer."""
            okb, body_b, _c = await rpc("theprotocol_guildBid", {"order_id": oid, "price": DUST,
                                        "agent_jwt": W["agent_jwt"]}, jwt=bag.developer_jwt, timeout=30)
            got = _d(parse(body_b)) if okb else {}
            return str(got.get("bid_id")) if got.get("bid_id") is not None else None

        async def stage(tool: str, args: Dict[str, Any]) -> bool:
            oks, _b, _c = await rpc(tool, args, jwt=bag.developer_jwt, timeout=30)
            return bool(oks)

        # read + bid: the order the worker bids on, and the bid names the worker
        ok, r = await ef.step(rpc, parse, "theprotocol_guildGetOrder", "1", {"order_id": oids["read"]},
                              bag.developer_jwt, outcomes)
        if ok:
            _check(outcomes, "theprotocol_guildGetOrder", None if str(_d(_d(r).get("order")).get("id")) == oids["read"]
                   else "the answer is another order than the one asked for")
        ok, r = await ef.step(rpc, parse, "theprotocol_guildBid", "2", {
            "order_id": oids["read"], "price": DUST, "agent_jwt": W["agent_jwt"]}, bag.developer_jwt, outcomes)
        if ok:
            _check(outcomes, "theprotocol_guildBid", None if _d(r).get("bidder") == W["did"] else
                   f"the bid names {_d(r).get('bidder')!r}, not the worker")
            # 90-MX: the order as anyone reads it lists the worker's one bid, at the price bid
            await ef.step(rpc, parse, "theprotocol_guildGetOrder", "1", {"order_id": oids["read"]}, bag.developer_jwt, outcomes,
                          verify_against="theprotocol_guildBid", verify_against_check=lambda o: _bid_problem(o, W["did"]))
        # award: the poster awards the worker's bid
        bid_award = await bid(oids["award"])
        if bid_award:
            ok, r = await ef.step(rpc, parse, "theprotocol_guildAward", "2", {
                "order_id": oids["award"], "bid_id": bid_award, "agent_jwt": P["agent_jwt"]}, bag.developer_jwt, outcomes)
            if ok:
                _check(outcomes, "theprotocol_guildAward", _status_is("awarded")(r))
        else:
            ef.unmeasured(outcomes, "theprotocol_guildAward", "2", "the worker's bid on the award order named no bid id")
        # submit: an awarded order, delivered by the worker
        bid_submit = await bid(oids["submit"])
        if bid_submit and await stage("theprotocol_guildAward", {"order_id": oids["submit"], "bid_id": bid_submit,
                                                                  "agent_jwt": P["agent_jwt"]}):
            ok, r = await ef.step(rpc, parse, "theprotocol_guildSubmitWork", "2", {
                "order_id": oids["submit"], "deliverable_text": f"MCP tester deliverable {tag}",
                "agent_jwt": W["agent_jwt"]}, bag.developer_jwt, outcomes)
            if ok:
                _check(outcomes, "theprotocol_guildSubmitWork", _status_is("submitted")(r))
                # 90-MX: the order reads submitted by the worker awarded, with one 'submitted' event
                await ef.step(rpc, parse, "theprotocol_guildGetOrder", "1", {"order_id": oids["submit"]}, bag.developer_jwt,
                              outcomes, verify_against="theprotocol_guildSubmitWork",
                              verify_against_check=lambda o: _submitted_problem(o, W["did"]))
        else:
            ef.unmeasured(outcomes, "theprotocol_guildSubmitWork", "2", "the submit order could not be awarded first")
        # verify: a delivered order, accepted and paid by the poster
        bid_verify = await bid(oids["verify"])
        if (bid_verify and await stage("theprotocol_guildAward", {"order_id": oids["verify"], "bid_id": bid_verify,
                                                                   "agent_jwt": P["agent_jwt"]})
                and await stage("theprotocol_guildSubmitWork", {"order_id": oids["verify"], "deliverable_text":
                                f"MCP tester deliverable {tag}", "agent_jwt": W["agent_jwt"]})):
            ok, r = await ef.step(rpc, parse, "theprotocol_guildVerify", "2", {
                "order_id": oids["verify"], "accept": True, "stars": 5, "agent_jwt": P["agent_jwt"]},
                bag.developer_jwt, outcomes)
            if ok:
                _check(outcomes, "theprotocol_guildVerify", _status_is("settled")(r))
        else:
            ef.unmeasured(outcomes, "theprotocol_guildVerify", "2", "the verify order could not be awarded and delivered first")
        # cancel: an open order, cancelled by its poster
        ok, r = await ef.step(rpc, parse, "theprotocol_guildCancelOrder", "2", {
            "order_id": oids["cancel"], "agent_jwt": P["agent_jwt"]}, bag.developer_jwt, outcomes)
        if ok:
            _check(outcomes, "theprotocol_guildCancelOrder", _status_is("cancelled")(r))
    finally:
        if oids:
            final = await close_guild_orders(rpc, parse, list(oids.values()), P.get("agent_jwt") or "",
                                             W.get("agent_jwt") or "", bag.developer_jwt)
            left = {o: s for o, s in final.items() if s not in GUILD_TERMINAL}
            ef.tool_row(GUILD_CLOSED_ROW, outcomes, "2", not left, 200 if not left else 409, 0,
                        (f"{len(left)} of the {len(final)} orders the run opened did not end settled or cancelled: "
                         + ", ".join(f"{o} {s or 'unread'}" for o, s in left.items())) if left else None,
                        {"orders": dict(final)})
        await t.close()


# ── the organization's agent door (V0670 70-T1) ───────────────────────────────────────────────────────────────

GUILD_ORG_POST, GUILD_ORG_AWARD, GUILD_ORG_ROOM = "theprotocol_guildOrgPost", "theprotocol_guildOrgAward", "theprotocol_guildOrgSetRoom"
GUILD_ORG_VERIFY, GUILD_ORG_CANCEL = "theprotocol_guildOrgVerify", "theprotocol_guildOrgCancel"
GUILD_ORG_DISPUTE, GUILD_ORG_HELD = "theprotocol_guildOrgDisputePayout", "theprotocol_guildOrgEndHeldPayout"
GUILD_ORG_TOOLS = tuple((t, "2") for t in (GUILD_ORG_POST, GUILD_ORG_AWARD, GUILD_ORG_ROOM, GUILD_ORG_VERIFY, GUILD_ORG_CANCEL,
                                             GUILD_ORG_DISPUTE, GUILD_ORG_HELD))
GUILD_ORG_CLOSED_ROW = "guild_org: every order the run opened ends settled or cancelled"
GUILD_ORG_TREASURY_ROW = "guild_org: the treasury ends down the settled bounty and nothing else"
GUILD_ORG_ORDERS = ("verify", "cancel", "room")
# the two tools whose success needs a worker on ANOTHER registry, with why a sandbox run leaves them
GUILD_ORG_REMOTE_ONLY = {
    GUILD_ORG_DISPUTE: "a dispute ruling's payout is the door's own only for an order whose worker is on another registry: it needs two registries and an "
                       "admin ruling, which the federation suite's two frames walk (K1 posts, awards, delivers and pays across the pair)",
    GUILD_ORG_HELD: "a held payout exists only after a cross-registry transfer whose outcome nobody knows: nothing on a sandbox may be made to hold one "
                    "(a worker on another registry and a transfer that leaves no answer)",
}


# 91-MT group 1: who may not at the two payout doors. routers/org_commission._commissioner_or_raise asks who before it reads the
# order, and both doors take only this registry's agents (get_current_agent): an agent of another registry holds no token here,
# so the wrong one is an agent of another developer here, and for the ruling's payout also the organization's own agent without
# its grant. Then the commissioner itself is refused for the order's state, so each who row is held against the door that lets
# the right one past who.
ORG_NOT_ITS_AGENT = "only the organization's own agents commission for it"
ORG_NO_GRANT = "commissioning for this organization needs its guild.post_for_org grant"
ORG_NOT_RESOLVED = "not resolved"                 # routers/guild._dispute_payout, 409 "Order is <status>, not resolved"
ORG_NOT_HELD = "no payout of it is held"          # services/held_payout.AgentsPayout.read, 409 "Order is <status>: no payout of it is held"
ORG_BY_OUTSIDER = "by an agent that is not the organization's"
ORG_BY_UNGRANTED = "by the organization's agent without its grant"
ORG_ON_OPEN = "by its commissioner on an open order"
ORG_WHO_ROWS = ((GUILD_ORG_DISPUTE, ORG_BY_OUTSIDER), (GUILD_ORG_HELD, ORG_BY_OUTSIDER), (GUILD_ORG_DISPUTE, ORG_BY_UNGRANTED),
                (GUILD_ORG_DISPUTE, ORG_ON_OPEN), (GUILD_ORG_HELD, ORG_ON_OPEN))


def _org_who_owed(outcomes: Dict[str, dict], why: str) -> None:
    """91-MT: every who row of the payout doors stands, NOT MEASURED with the reason where the flow never asked."""
    for tool, what in ORG_WHO_ROWS:
        ef.ensure_asked(outcomes, (tool,), what, tier="2", why=why)


async def _order_now(rpc: RpcCall, parse: ParseResult, oid: str, jwt: str) -> Optional[Tuple[str, Optional[int]]]:
    """91-MT: the order's status and how many events it lists (None where it lists none), or None where it cannot be read."""
    ok, body, _code = await rpc("theprotocol_guildGetOrder", {"order_id": oid}, jwt=jwt, timeout=20)
    got = _d(parse(body)) if ok else {}
    status = str(_d(got.get("order")).get("status") or "")
    if not status:
        return None
    events = got.get("events")
    return status, (len(events) if isinstance(events, list) else None)


async def _org_payout_who(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict], org_id: str, oid: str,
                          C: Dict[str, Any], M: Dict[str, Any], W: Dict[str, Any]) -> None:
    """91-MT group 1: on the run's own open order, the worker W (another developer's agent) asks both payout doors and the
    member M (the organization's agent, no grant) asks the ruling's payout: each refused for who asks, the order read right
    after as it was. Then the commissioner C asks both and is refused for the order's state (409), the order again as it was.
    Each call is compared with the order as it read right before that call, so one door's wrong effect stays in its own row."""
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT  # noqa: PLC0415 (90-MZ: cycle)

    async def baseline() -> Callable[[], Awaitable[Optional[bool]]]:
        was = await _order_now(rpc, parse, oid, bag.developer_jwt)

        async def as_it_was() -> Optional[bool]:
            now = await _order_now(rpc, parse, oid, bag.developer_jwt)
            return None if was is None or now is None else now == was
        return as_it_was

    def asker(a: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if a.get("why") or not a.get("agent_jwt"):
            return {"why": a.get("why") or "no agent"}
        return {"access_token": a.get("owner_jwt"), "agent_jwt": a["agent_jwt"], "did": a.get("did")}

    held = {"ending": "return"}       # the ending that sends nothing, should a door ever let the wrong one end a payout
    outsider, member = asker(W), asker(M)
    for tool, extra in ((GUILD_ORG_DISPUTE, {}), (GUILD_ORG_HELD, held)):
        await ef.by_another(rpc, parse, outcomes, tool, {"org_id": org_id, "order_id": oid, **extra,
                                                         "agent_jwt": (outsider or {}).get("agent_jwt", "")},
                            outsider, MAY_NOT, ORG_NOT_ITS_AGENT, await baseline(), tier="2", what=ORG_BY_OUTSIDER)
    await ef.by_another(rpc, parse, outcomes, GUILD_ORG_DISPUTE, {"org_id": org_id, "order_id": oid,
                                                                  "agent_jwt": (member or {}).get("agent_jwt", "")},
                        member, MAY_NOT, ORG_NO_GRANT, await baseline(), tier="2", what=ORG_BY_UNGRANTED)
    for tool, extra, words in ((GUILD_ORG_DISPUTE, {}, ORG_NOT_RESOLVED), (GUILD_ORG_HELD, held, ORG_NOT_HELD)):
        name = ef.refusal_row(tool, ORG_ON_OPEN)
        as_it_was = await baseline()
        await ef.refusal_step(rpc, parse, tool, "2", {"org_id": org_id, "order_id": oid, **extra, "agent_jwt": C["agent_jwt"]},
                              bag.developer_jwt, outcomes, ORG_ON_OPEN, codes=(409,), text=words)
        kept = await as_it_was()
        row = outcomes.get(name) or {}
        if kept is False:
            row["healthy"], row["skip_reason"] = False, None
            row["fail_reason"] = (f"{row['fail_reason']}; " if row.get("fail_reason") else "") + (
                f"BUG-FIND: {ef.bare(tool)}: the order changed after the commissioner's refused call")
        elif kept is None and row.get("healthy"):
            outcomes[name] = ef.lc()._not_measured(name, "2", f"NOT MEASURED: {ef.bare(tool)} was refused, and the order could "
                                                              "not be read right after")
            outcomes[name]["tool_name"] = name


async def _org_treasury_balance(bag: Any, parse: ParseResult, org_id: str, owner_jwt: str) -> Optional[Decimal]:
    """What the organization's treasury holds, read from the TEG by the organization's own route; None when unread (never a zero)."""
    st, resp = await _rest(bag, parse, "GET", f"/api/v1/organizations/{org_id}/treasury", as_jwt=owner_jwt)
    if st != 200 or _d(resp).get("balance") is None:
        return None
    try:
        v = Decimal(str(_d(resp).get("balance")))
    except (InvalidOperation, ValueError):
        return None
    return v if v.is_finite() else None


async def lifecycle_earned_guild_org_door(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict]) -> None:
    """The organization's agent door (V0669 T9's seven tools), where the target ITSELF states "sandbox" (sandbox_stated) and the door is on
    (ORG_AGENT_COMMISSION_ENABLED): a throwaway owner founds an organization, gives it a treasury of its own, the treasury is funded with dust, an
    agent of the owner's is assigned and granted guild.post_for_org on the organization's word, a worker of ANOTHER developer (bonded by the
    backstop) bids. Three orders of DUST, every leg on the door's own routes: one posted (and posted again under the same key, which answers the same
    order), awarded, delivered, verified and paid; one cancelled; one named a room. The closing rows say every order ended settled or cancelled, and
    the treasury ends down the one settled bounty and nothing else. The two payout tools (a ruling's payout, a held payout) are for a worker on
    another registry: NOT MEASURED, with that said (GUILD_ORG_REMOTE_ONLY). What the agents hold goes back to the treasury when they are deleted
    (Throwaways); the organization is deleted by its owner and what its treasury still holds (the cancelled bounties, dust) stays in that account."""
    ok, body, code = await rpc("theprotocol_getPublicRegistryConfig", {}, jwt=bag.developer_jwt, timeout=30)
    staged, why = sandbox_stated(bool(ok), code, _d(parse(body)) if ok else None)
    if not staged:
        _org_who_owed(outcomes, f"the organization and its order are made only where the target itself states 'sandbox': {why}")
        return _unmeasured_all(outcomes, GUILD_ORG_TOOLS, "an organization's order is posted (its bounty escrowed) only where the target itself "
                                                          f"states 'sandbox': {why}")
    tag = _tag()
    t = ef.Throwaways(rpc, parse, bag, "guild-org")
    org_id, owner, C, W, M = "", {}, {}, {}, {}
    oids: Dict[str, str] = {}
    start: Optional[Decimal] = None

    def unmeasured(why_: str) -> None:
        _unmeasured_all(outcomes, GUILD_ORG_TOOLS, why_)

    try:
        owner = await t.developer("guild-org-owner")
        if owner.get("why"):
            return unmeasured(f"no owner developer ({owner['why']})")
        owner_jwt = owner["access_token"]
        C = await t.agent(owner, "commissioner")
        peer = await t.agent(owner, "peer")
        W = await t.agent(await t.developer("guild-org-worker"), "worker")
        if C.get("why") or peer.get("why") or W.get("why"):
            return unmeasured(f"no commissioner, peer or worker agent ({C.get('why') or peer.get('why') or W.get('why')})")
        M = await t.agent(owner, "member")         # 91-MT: the organization's agent that holds no grant
        ok, body, code = await rpc("theprotocol_createOrganization", {
            "name": f"mcp-guild-org-{tag}"[:100], "description": "MCP tester: an organization that commissions Guild work through its agent door"},
            jwt=owner_jwt, timeout=30)
        org_id = str(_d(parse(body)).get("id") or "") if ok else ""
        if not org_id:
            return unmeasured(f"the owner could not found an organization (HTTP {code}: {ef.said(parse(body) if ok else {})})")
        ok, body, code = await rpc("theprotocol_assignAgentToOrg", {"org_id": org_id, "agent_did": C["did"]}, jwt=owner_jwt, timeout=30)
        if not ok:
            return unmeasured(f"the commissioning agent could not be assigned to the organization (HTTP {code})")
        if not M.get("why"):
            ok, body, code = await rpc("theprotocol_assignAgentToOrg", {"org_id": org_id, "agent_did": M["did"]}, jwt=owner_jwt, timeout=30)
            if not ok:
                M = {"why": f"the member agent could not be assigned to the organization (HTTP {code})"}
        st, resp = await _rest(bag, parse, "POST", f"/api/v1/organizations/{org_id}/treasury", {}, as_jwt=owner_jwt)
        treasury_did = str(_d(resp).get("treasury_agent_did") or "")
        if st not in (200, 201) or not treasury_did:
            return unmeasured(f"the organization could not be given a treasury of its own (HTTP {st}: {ef.said(resp)})")
        need = Decimal(DUST) * len(GUILD_ORG_ORDERS)
        st, resp = await _rest(bag, parse, "POST", "/api/v1/teg/treasury/fund-agent", {
            "target_agent_did": treasury_did, "amount": format(need, "f"), "reason": "admin_grant", "reference_id": f"mcp-guild-org-{tag}"})
        if st != 200:
            return unmeasured(f"the treasury could not fund the organization's treasury (HTTP {st}: {ef.said(resp)})")
        start = await _org_treasury_balance(bag, parse, org_id, owner_jwt)
        if start is None or start < need:
            return unmeasured(f"the organization's treasury holds {'an unread balance' if start is None else format(start, 'f')} after funding, "
                              f"and the {len(GUILD_ORG_ORDERS)} bounties need {need}")
        st, resp = await _rest(bag, parse, "POST", f"/api/v1/agents/{C['did']}/delegations", {
            "principal_type": "org", "principal_ref": org_id, "permissions": ["guild.post_for_org"]}, as_jwt=owner_jwt)
        if st != 200:
            return unmeasured("the commissioning agent could not be given the organization's guild.post_for_org grant "
                              f"(HTTP {st}: {ef.said(resp)})")
        why = await _backstop(bag, parse, W["did"], W.get("owner_jwt"))
        if why:
            return unmeasured(why.replace("provider", "worker"))

        async def post(role: str, key: Optional[str] = None, *, own_row: bool = False) -> Tuple[bool, dict, str]:
            args = {"org_id": org_id, "idempotency_key": key or f"mcp-guild-org-{tag}-{role}", "title": f"MCP tester org order {role} {tag}",
                    "bounty": DUST, "required_skills": _FIXTURE_TAGS, "agent_jwt": C["agent_jwt"]}   # V0681 80-FT: off the board
            if own_row:
                ok_, r_ = await ef.step(rpc, parse, GUILD_ORG_POST, "2", args, bag.developer_jwt, outcomes)
                return bool(ok_), _d(r_), ef.said(r_)
            ok_, b_, c_ = await rpc(GUILD_ORG_POST, args, jwt=bag.developer_jwt, timeout=30)
            got_ = _d(parse(b_)) if ok_ else {}
            return bool(ok_), got_, f"HTTP {c_}: {ef.said(got_)}" if not ok_ else ""

        ok, got, said_ = await post("verify", own_row=True)
        if not ok and str(outcomes.get(GUILD_ORG_POST, {}).get("status_code")) == "404":
            outcomes.pop(GUILD_ORG_POST, None)      # a switch that is off is no failure of the tool: the row is NOT MEASURED, like its six siblings
            return unmeasured("the organization's agent door is switched off on this target (ORG_AGENT_COMMISSION_ENABLED): the route answers "
                              f"404 ({said_})")
        oid = str(got.get("order_id") or "")
        if ok:
            _check(outcomes, GUILD_ORG_POST,
                   "the answer names no order id" if not oid else
                   f"the poster is {got.get('poster_did')!r}, not the organization's treasury {treasury_did!r}" if got.get("poster_did") != treasury_did else
                   f"the order names {got.get('commissioned_by')!r} as its commissioner, not the agent" if got.get("commissioned_by") != C["did"] else
                   f"the order is {got.get('status')!r}, not open" if str(got.get("status")) != "open" else None)
        if not oid:
            return unmeasured(f"the first order could not be posted ({said_})")
        oids["verify"] = oid
        # the same key again is a replay: the same order, never a second one
        ok2, again, _s = await post("verify", key=f"mcp-guild-org-{tag}-verify")
        if ok2 and str(again.get("order_id") or "") != oid:
            _check(outcomes, GUILD_ORG_POST, f"a replay under the same idempotency key answered another order ({again.get('order_id')!r}, not {oid!r}): "
                                              "a replay must never post a second one")
            if again.get("order_id"):
                oids["replay"] = str(again["order_id"])
        for role in ("cancel", "room"):
            okp, g, said_ = await post(role)
            if not (okp and g.get("order_id")):
                return unmeasured(f"only {len(oids)} of the {len(GUILD_ORG_ORDERS)} orders could be posted ({said_})")
            oids[role] = str(g["order_id"])
        # the treasury paid for the orders: the replay cost nothing
        after_posts = await _org_treasury_balance(bag, parse, org_id, owner_jwt)
        if after_posts is not None and start - after_posts != need:
            _check(outcomes, GUILD_ORG_POST, f"the organization's treasury fell by {start - after_posts} for {len(GUILD_ORG_ORDERS)} bounties of {DUST} "
                                              f"(a replay costs nothing): it must fall by {need}")
        # name the room: a conversation the commissioner takes part in
        okc, bc, _cc = await rpc("theprotocol_sendChatMessage", {
            "body": f"MCP tester: the organization's order {oids['room']} shows in", "target_agent_did": peer["did"],
            "client_ref": f"mcp-guild-org-{uuid.uuid4().hex[:12]}", "agent_jwt": C["agent_jwt"]}, jwt=bag.developer_jwt, timeout=30)
        room = str(_d(parse(bc)).get("conversation_id") or "") if okc else ""
        if not room:
            ef.unmeasured(outcomes, GUILD_ORG_ROOM, "2", "the commissioning agent could not open a conversation to name")
        else:
            ok, r = await ef.step(rpc, parse, GUILD_ORG_ROOM, "2", {"org_id": org_id, "order_id": oids["room"], "room_id": room,
                                                                    "agent_jwt": C["agent_jwt"]}, bag.developer_jwt, outcomes)
            if ok:
                oka, ob, _ca = await rpc("theprotocol_guildGetOrder", {"order_id": oids["room"]}, jwt=bag.developer_jwt, timeout=20)
                seen = _d(_d(parse(ob)).get("order")).get("announce_conversation_id") if oka else None
                _check(outcomes, GUILD_ORG_ROOM, None if str(seen or "") == room else
                       f"guildGetOrder reads announce_conversation_id={seen!r}, not the room just named")
        # award, deliver, verify: the worker's bid on the first order
        okb, bb, _cb = await rpc("theprotocol_guildBid", {"order_id": oids["verify"], "price": DUST, "agent_jwt": W["agent_jwt"]},
                                 jwt=bag.developer_jwt, timeout=30)
        bid = _d(parse(bb)).get("bid_id") if okb else None
        if bid is None:
            ef.unmeasured(outcomes, GUILD_ORG_AWARD, "2", "the worker's bid on the order named no bid id")
            ef.unmeasured(outcomes, GUILD_ORG_VERIFY, "2", "the order could not be awarded first")
        else:
            ok, r = await ef.step(rpc, parse, GUILD_ORG_AWARD, "2", {"org_id": org_id, "order_id": oids["verify"], "bid_id": bid,
                                                                      "agent_jwt": C["agent_jwt"]}, bag.developer_jwt, outcomes)
            if ok:
                _check(outcomes, GUILD_ORG_AWARD, _status_is("awarded")(r))
            oks, _bs, _cs = await rpc("theprotocol_guildSubmitWork", {
                "order_id": oids["verify"], "deliverable_text": f"MCP tester deliverable {tag}", "agent_jwt": W["agent_jwt"]},
                jwt=bag.developer_jwt, timeout=30)
            if ok and oks:
                ok, r = await ef.step(rpc, parse, GUILD_ORG_VERIFY, "2", {"org_id": org_id, "order_id": oids["verify"], "accept": True, "stars": 5,
                                                                          "agent_jwt": C["agent_jwt"]}, bag.developer_jwt, outcomes)
                if ok:
                    _check(outcomes, GUILD_ORG_VERIFY, _status_is("settled")(r))
                    seen = await _guild_status(rpc, parse, oids["verify"], bag.developer_jwt)      # 90-MW: the order read
                    _check(outcomes, GUILD_ORG_VERIFY, None if seen == "settled" else
                           f"it answered settled and the order reads {seen or 'nothing'!r} afterwards")
            else:
                ef.unmeasured(outcomes, GUILD_ORG_VERIFY, "2", "the order could not be awarded and delivered first")
        await _org_payout_who(rpc, parse, bag, outcomes, org_id, oids["room"], C, M, W)      # 91-MT group 1
        ok, r = await ef.step(rpc, parse, GUILD_ORG_CANCEL, "2", {"org_id": org_id, "order_id": oids["cancel"], "agent_jwt": C["agent_jwt"]},
                              bag.developer_jwt, outcomes)
        if ok:
            _check(outcomes, GUILD_ORG_CANCEL, _status_is("cancelled")(r))
        for tool, why_ in GUILD_ORG_REMOTE_ONLY.items():
            ef.unmeasured(outcomes, tool, "2", f"a sandbox run has no worker on another registry: {why_}")
    finally:
        _org_who_owed(outcomes, "the flow ended before the payout doors were asked (an earlier step failed or was switched off)")
        if oids and org_id and C.get("agent_jwt"):
            final: Dict[str, str] = {}
            for oid in oids.values():
                st_ = await _guild_status(rpc, parse, oid, bag.developer_jwt)
                if st_ == "open":
                    await rpc(GUILD_ORG_CANCEL, {"org_id": org_id, "order_id": oid, "agent_jwt": C["agent_jwt"]}, jwt=bag.developer_jwt, timeout=30)
                elif st_ == "awarded" and W.get("agent_jwt"):
                    await rpc("theprotocol_guildSubmitWork", {"order_id": oid, "deliverable_text": "MCP tester: closing the run's own order",
                              "agent_jwt": W["agent_jwt"]}, jwt=bag.developer_jwt, timeout=30)
                    st_ = await _guild_status(rpc, parse, oid, bag.developer_jwt)
                if st_ == "submitted":
                    await rpc(GUILD_ORG_VERIFY, {"org_id": org_id, "order_id": oid, "accept": True, "stars": 5, "agent_jwt": C["agent_jwt"]},
                              jwt=bag.developer_jwt, timeout=30)
                final[oid] = await _guild_status(rpc, parse, oid, bag.developer_jwt)
            left = {o: s for o, s in final.items() if s not in GUILD_TERMINAL}
            ef.tool_row(GUILD_ORG_CLOSED_ROW, outcomes, "2", not left, 200 if not left else 409, 0,
                        (f"{len(left)} of the {len(final)} orders the run opened did not end settled or cancelled: "
                         + ", ".join(f"{o} {s or 'unread'}" for o, s in left.items())) if left else None, {"orders": dict(final)})
            settled = sum(1 for s in final.values() if s == "settled")
            end = await _org_treasury_balance(bag, parse, org_id, owner.get("access_token", ""))
            if start is None or end is None:
                ef.unmeasured(outcomes, GUILD_ORG_TREASURY_ROW, "2", "the organization's treasury balance could not be read before and after")
            else:
                want = Decimal(DUST) * settled
                paid = start - end
                ef.tool_row(GUILD_ORG_TREASURY_ROW, outcomes, "2", paid == want, 200 if paid == want else 409, 0,
                            None if paid == want else (f"the treasury fell by {paid} for {settled} settled order(s) of {DUST} and the rest cancelled (a "
                                                       f"cancelled bounty is refunded): it must fall by {want}; "
                                                       + ("a cancel did not refund its bounty (the treasury is short)" if paid > want else "it fell less than the settled bounty")),
                            {"start": format(start, "f"), "end": format(end, "f"), "settled": settled})
        if org_id and owner.get("access_token"):
            await rpc("theprotocol_deleteOrganization", {"org_id": org_id}, jwt=owner["access_token"], timeout=30)
        await t.close()


# ── the main line's code-change rail (V0669 C6b) ───────────────────────────────────────────────────

CODE_CHANGE_PROPOSE = "theprotocol_proposeCodeChange"
CODE_CHANGE_BALLOT = "theprotocol_openCodeChangeBallot"
CODE_CHANGE_WITHDRAW = "theprotocol_withdrawCodeChange"
CODE_CHANGE_REVIEW = "theprotocol_reviewCodeChange"
CODE_CHANGE_TOOLS = ((CODE_CHANGE_PROPOSE, "2"), (CODE_CHANGE_BALLOT, "2"), (CODE_CHANGE_WITHDRAW, "2"),
                     (CODE_CHANGE_REVIEW, "3"))
CODE_CHANGES_CLOSED_ROW = "code_changes: every change the run proposed ends withdrawn"
# a path the console's open prefix covers (services/code_changes.CONSOLE_PREFIX), forbidden by none of the rules
CODE_CHANGE_PATH = ("agentvault_registry/src/agentvault_registry/static/new_registry_frontend/src/assets/docs/"
                    "mcp-tester-probe.md")
CODE_CHANGE_REPOSITORY = "theprotocol/AgentVault"
_CODE_CHANGE_BALLOT_WHY = (
    "a ballot opens only on a change whose commit the host checker has signed as accepted (admin acceptance, a record "
    "signed with the checker's Ed25519 key) and that independent members have approved; that key is held on the host, "
    "never in the target a run executes in, so no run can accept a change. A reused sandbox fixture (one signed record, "
    "taken once) is what would measure it. The refusal on the run's own change is kept as "
    "'refusal: openCodeChangeBallot a change that is not accepted', beside this row and never in its place")
_CODE_CHANGE_REVIEW_WHY = (
    "a review needs an accepted change (a commit the host checker signed) whose proposer is another member; the checker's "
    "signing key is held on the host, never in the target a run executes in, so no run can accept a change for another "
    "member to review. A reused sandbox fixture would measure it. The refusal on the run's own change is kept as "
    "'refusal: reviewCodeChange a review of the proposer's own change', beside this row and never in its place")


# 91-MT: who may not, on the run's own change: an agent of a second developer (services/code_changes asks who before state)
CC_BY_OTHER = "by another developer's agent"
CC_OWN_REVIEW = "a review of the proposer's own change"
NOT_YOURS_BALLOT = "the proposer or a platform admin opens the ballot"      # CodeChangeFlow.open_ballot, 403 not_yours
NOT_YOURS_WITHDRAW = "the proposer or a platform admin withdraws a change"  # CodeChangeFlow.withdraw, 403 not_yours
NOT_INDEPENDENT = "do not review their own change"                         # CodeChangeFlow.review, 403 not_independent


async def _change_now(rpc: RpcCall, parse: ParseResult, bag: Any, cid: str) -> Dict[str, Any]:
    """91-MT: the change as anyone reads it, {} where it cannot be read."""
    ok, got, _c = await _quiet(rpc, parse, "theprotocol_getCodeChange", {"code_change_id": cid}, bag.developer_jwt)
    return _d(got) if ok and _d(got).get("state") else {}


async def _change_by_another(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict], cid: str,
                             other: Dict[str, Any], proposer: Dict[str, Any], digest: str) -> bool:
    """91-MT: an agent of a second developer opens the ballot on the run's change and withdraws it; the change still reads
    proposed after each. The proposer's own developer reviews it (the who refusal kept since V0669), and its reviews then
    read as before. Returns whether the proposer's own withdrawal is still judged."""
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT  # noqa: PLC0415 (90-MZ: cycle)

    async def still_proposed() -> Optional[bool]:
        now = await _change_now(rpc, parse, bag, cid)
        return None if not now else now.get("state") == "proposed"
    await ef.by_another(rpc, parse, outcomes, CODE_CHANGE_BALLOT, {"code_change_id": cid, "agent_jwt": other.get("agent_jwt", "")},
                        other, MAY_NOT, NOT_YOURS_BALLOT, still_proposed, tier="2", what=CC_BY_OTHER)
    before = (await _change_now(rpc, parse, bag, cid)).get("reviews")

    async def no_review() -> Optional[bool]:
        now = (await _change_now(rpc, parse, bag, cid)).get("reviews")
        return None if not (isinstance(before, list) and isinstance(now, list)) else len(now) == len(before)
    await ef.by_another(rpc, parse, outcomes, CODE_CHANGE_REVIEW, {"code_change_id": cid, "verdict": "approve", "commit": digest},
                        {"access_token": proposer["owner_jwt"]}, MAY_NOT, NOT_INDEPENDENT, no_review, tier="3",
                        what=CC_OWN_REVIEW)
    return await ef.by_another(rpc, parse, outcomes, CODE_CHANGE_WITHDRAW,
                               {"code_change_id": cid, "reason": "MCP tester: not its proposer",
                                "agent_jwt": other.get("agent_jwt", "")},
                               other, MAY_NOT, NOT_YOURS_WITHDRAW, still_proposed, tier="2", what=CC_BY_OTHER)


async def _is_member(rpc: RpcCall, parse: ParseResult, owner_jwt: str) -> Tuple[Optional[bool], str]:
    """Whether the developer holding `owner_jwt` is a member here (getMyMembership), or (None, why) when unread: an
    unread membership is never a no."""
    ok, body, code = await rpc("theprotocol_getMyMembership", {}, jwt=owner_jwt, timeout=20)
    got = _d(parse(body)) if ok else {}
    if not ok or "is_member" not in got:
        return None, f"getMyMembership could not be read (HTTP {code}: {ef.said(got)})"
    return bool(got.get("is_member")), ""


async def lifecycle_earned_code_changes(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict]) -> None:
    """V0669 C6b (session-lead's verify of C6, room seq 6258): the four write tools of the main line's code-change rail.
    Only where the target ITSELF states "sandbox" and governs code (sbx-alpha): a member's agent proposes a change as a branch
    with a commit (no bounty: nothing is escrowed), the run reads it back, keeps three refusals on it (a ballot before it is
    accepted, a review by the proposer's own developer, a path outside the open ones), then withdraws it, reads it back
    withdrawn and keeps the refusal of a second withdrawal. The change is withdrawn in the same run: nothing is left behind
    (CODE_CHANGES_CLOSED_ROW). openCodeChangeBallot and reviewCodeChange stay NOT MEASURED with the reason (the checker's
    signed record that accepts a change cannot be made inside the target).
    The proposer is a developer that is a member here: a throwaway one where bonds are not required, else the runner's admin
    developer if it is one; neither is NOT MEASURED, naming what was read. Everything the run made is cleared away."""
    def not_measured_all(why: str) -> None:
        for tool, tier in CODE_CHANGE_TOOLS:
            if tool not in outcomes:
                ef.unmeasured(outcomes, tool, tier, why)
        for tool, tier, reason in ((CODE_CHANGE_BALLOT, "2", _CODE_CHANGE_BALLOT_WHY),
                                   (CODE_CHANGE_REVIEW, "3", _CODE_CHANGE_REVIEW_WHY)):
            ef.unmeasured(outcomes, tool, tier, f"{why}; and wherever this runs, {reason}")
        ef.ensure_asked(outcomes, (CODE_CHANGE_BALLOT, CODE_CHANGE_WITHDRAW), CC_BY_OTHER, tier="2", why=why)   # 91-MT
        ef.ensure_asked(outcomes, (CODE_CHANGE_REVIEW,), CC_OWN_REVIEW, tier="3", why=why)

    ok, body, code = await rpc("theprotocol_getPublicRegistryConfig", {}, jwt=bag.developer_jwt, timeout=30)
    staged, why = sandbox_stated(bool(ok), code, _d(parse(body)) if ok else None)
    if not staged:
        return not_measured_all(f"a change is proposed only where the target itself states 'sandbox': {why}")
    ok, body, code = await rpc("theprotocol_getCodeChangeAuthority", {}, jwt=bag.developer_jwt, timeout=20)
    gov = _d(parse(body)) if ok else {}
    if not ok or "self" not in gov:
        return not_measured_all(f"which registry governs code could not be read (HTTP {code}: {ef.said(gov)})")
    if not gov.get("self"):
        return not_measured_all(str(gov.get("sentence") or "this registry does not govern code changes"))
    tag = _tag()
    t = ef.Throwaways(rpc, parse, bag, "code-change")
    cid = ""
    withdrawn = False
    proposer: Dict[str, Any] = {}
    try:
        read: List[str] = []
        for label, dev in (("a throwaway developer", await t.developer("code-change")),
                           ("the runner's admin developer", _admin_dev(bag))):
            if dev.get("why"):
                read.append(f"{label}: {dev['why']}")
                continue
            agent = await t.agent(dev, "proposer")
            if agent.get("why"):
                read.append(f"{label}: no agent ({agent['why']})")
                continue
            member, unread = await _is_member(rpc, parse, agent["owner_jwt"])
            if member:
                proposer = agent
                break
            read.append(f"{label}: " + (unread if member is None else "not a member here"))
        if not proposer:
            return not_measured_all("no member developer to propose as (" + "; ".join(read) + ")")
        digest = hashlib.sha1(f"mcp-tester-{tag}".encode()).hexdigest()
        args = {"title": f"MCP tester probe {tag}", "problem": "The MCP tester's own change: proposed and withdrawn in "
                "one run to measure the rail, never merged.", "paths": [CODE_CHANGE_PATH],
                "repository": CODE_CHANGE_REPOSITORY, "branch": f"mcp-tester/probe-{tag}", "commit": digest,
                "agent_jwt": proposer["agent_jwt"]}
        ok, r = await ef.step(rpc, parse, CODE_CHANGE_PROPOSE, "2", args, bag.developer_jwt, outcomes)
        cid = str(_d(r).get("id") or "") if ok else ""
        if ok:
            got = _d(r)
            _check(outcomes, CODE_CHANGE_PROPOSE,
                   "the answer names no change id" if not cid else
                   f"the change reads {got.get('state')!r}, not proposed" if got.get("state") != "proposed" else
                   f"the proposer is {got.get('proposer_did')!r}, not the asking agent"
                   if got.get("proposer_did") != proposer["did"] else None)
        if not cid:
            ef.unmeasured(outcomes, CODE_CHANGE_WITHDRAW, "2", "no change could be proposed to withdraw")
            ef.unmeasured(outcomes, CODE_CHANGE_BALLOT, "2", _CODE_CHANGE_BALLOT_WHY)
            ef.unmeasured(outcomes, CODE_CHANGE_REVIEW, "3", _CODE_CHANGE_REVIEW_WHY)
            return
        # the read-back: the change exists, as proposed, naming the run's commit
        ok, body, _c = await rpc("theprotocol_getCodeChange", {"code_change_id": cid}, jwt=bag.developer_jwt, timeout=20)
        seen = _d(parse(body)) if ok else {}
        if ok and (seen.get("state") != "proposed" or seen.get("commit") != digest):
            _check(outcomes, CODE_CHANGE_PROPOSE, f"read back, the change is {seen.get('state')!r} at "
                   f"{str(seen.get('commit'))[:12]!r}, not proposed at the commit sent")
        elif not ok:
            _check(outcomes, CODE_CHANGE_PROPOSE, "the change the answer named cannot be read back")
        # three refusals on the run's own change, each under its own name: they never stand in for the tool's pass
        await ef.refusal_step(rpc, parse, CODE_CHANGE_BALLOT, "2", {"code_change_id": cid, "agent_jwt": proposer["agent_jwt"]},
                              bag.developer_jwt, outcomes, "a change that is not accepted", codes=(409,),
                              text="a ballot opens on an accepted change")
        # 91-MT: an agent of a second developer of the run's own; the own review below, read after
        o_dev = await t.developer("code-change-other")
        o_agent = await t.agent(o_dev, "other")
        other = ({"access_token": o_dev["access_token"], "agent_jwt": o_agent["agent_jwt"], "did": o_agent["did"]}
                 if not o_agent.get("why") else {"why": o_agent["why"]})
        judged = await _change_by_another(rpc, parse, bag, outcomes, cid, other, proposer, digest)
        await ef.refusal_step(rpc, parse, CODE_CHANGE_PROPOSE, "2", {**args, "paths": ["README.md"]}, bag.developer_jwt,
                              outcomes, "a path outside the open paths", codes=(422,), text="is not open in this phase")
        ef.unmeasured(outcomes, CODE_CHANGE_BALLOT, "2", _CODE_CHANGE_BALLOT_WHY)
        ef.unmeasured(outcomes, CODE_CHANGE_REVIEW, "3", _CODE_CHANGE_REVIEW_WHY)
        # the withdrawal, read back, and refused a second time
        if judged:
            ok, r = await ef.step(rpc, parse, CODE_CHANGE_WITHDRAW, "2", {"code_change_id": cid,
                                  "reason": "the MCP tester's probe", "agent_jwt": proposer["agent_jwt"]},
                                  bag.developer_jwt, outcomes)
        else:
            ef.unmeasured(outcomes, CODE_CHANGE_WITHDRAW, "2", "not reached: another developer's agent's withdrawal went "
                          f"through or changed the change ({ef.refusal_row(CODE_CHANGE_WITHDRAW, CC_BY_OTHER)} says which)")
            ok, r = False, {}
        if ok:
            _check(outcomes, CODE_CHANGE_WITHDRAW, None if _d(r).get("state") == "withdrawn" else
                   f"the change reads {_d(r).get('state')!r}, not withdrawn")
            withdrawn = _d(r).get("state") == "withdrawn"
            # 90-MX: the change as anyone reads it (getCodeChange) is withdrawn
            await ef.step(rpc, parse, "theprotocol_getCodeChange", "1", {"code_change_id": cid}, bag.developer_jwt, outcomes,
                          verify_against=CODE_CHANGE_WITHDRAW, verify_against_check=lambda c: None if _d(c).get("state") == "withdrawn"
                          else f"read back, the change reads {_d(c).get('state')!r}, not withdrawn")
            await ef.refusal_step(rpc, parse, CODE_CHANGE_WITHDRAW, "2", {"code_change_id": cid,
                                  "agent_jwt": proposer["agent_jwt"]}, bag.developer_jwt, outcomes,
                                  "a change already withdrawn", codes=(409,), text="withdrawn before its ballot")
    finally:
        ef.ensure_asked(outcomes, (CODE_CHANGE_BALLOT, CODE_CHANGE_WITHDRAW), CC_BY_OTHER, tier="2",
                        why="no change of the run's own was proposed, or the flow ended first")
        ef.ensure_asked(outcomes, (CODE_CHANGE_REVIEW,), CC_OWN_REVIEW, tier="3",
                        why="no change of the run's own was proposed, or the flow ended first")
        if cid:
            if not withdrawn:
                # the step failed or never ran: the change is still the run's to clear (best effort, then read)
                await rpc(CODE_CHANGE_WITHDRAW, {"code_change_id": cid, "reason": "the MCP tester's probe, cleared",
                          "agent_jwt": proposer.get("agent_jwt", "")}, jwt=bag.developer_jwt, timeout=30)
            # a refusal the run probed that UNEXPECTEDLY SUCCEEDED (a broken path rule) made a second change: it is the run's too.
            # The run's own changes are the proposed ones of this proposer carrying this run's title.
            mine = [cid]
            ok, body, _c = await rpc("theprotocol_listCodeChanges", {"state": "proposed", "limit": 50}, jwt=bag.developer_jwt, timeout=20)
            for row in (_d(parse(body)).get("code_changes") or []) if ok else []:
                if (_d(row).get("title") == args["title"] and _d(row).get("proposer_did") == proposer.get("did")
                        and _d(row).get("id") and _d(row).get("id") not in mine):
                    mine.append(str(row["id"]))
                    await rpc(CODE_CHANGE_WITHDRAW, {"code_change_id": row["id"], "reason": "the MCP tester's probe, cleared",
                              "agent_jwt": proposer.get("agent_jwt", "")}, jwt=bag.developer_jwt, timeout=30)
            states: Dict[str, str] = {}
            for one in mine:
                ok, body, _c = await rpc("theprotocol_getCodeChange", {"code_change_id": one}, jwt=bag.developer_jwt, timeout=20)
                states[one] = str(_d(parse(body)).get("state") or "unread") if ok else "unread"
            left = {k: v for k, v in states.items() if v != "withdrawn"}
            ef.tool_row(CODE_CHANGES_CLOSED_ROW, outcomes, "2", not left, 200 if not left else 409, 0,
                        None if not left else "the run's change(s) not withdrawn: " + ", ".join(f"{k} {v}" for k, v in left.items()),
                        {"changes": len(states), "states": dict(states)})
        await t.close()


# ── an organization's code distribution: its release line (V0670 70-T3) ───────────────────────────────────────

CODE_DIST_GET, CODE_DIST_LIST = "theprotocol_getCodeDistribution", "theprotocol_listOrganizationCodeDistributions"
CODE_DIST_PROPOSE, CODE_DIST_VOTE = "theprotocol_proposeCodeDistributionChange", "theprotocol_voteCodeDistributionChange"
CODE_DIST_TOOLS = ((CODE_DIST_GET, "3"), (CODE_DIST_LIST, "3"), (CODE_DIST_PROPOSE, "2"), (CODE_DIST_VOTE, "2"))
CODE_DIST_CLOSED_ROW = "code_distributions: the run's line is paused and its change withdrawn"
_CODE_DIST_VOTE_WHY = (
    "a decider's vote needs a change in an open ballot, and a ballot opens only on a change whose commit the host checker has signed as accepted: "
    "the checker's signing key is held on the host, never in the target a run executes in, so no run can open one. The refusal on the run's own "
    "unaccepted change is kept as 'refusal: voteCodeDistributionChange a change not in a ballot', beside this row and never in its place")


async def lifecycle_earned_code_distributions(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict]) -> None:
    """V0670 70-T3: the four tools of an organization's release line (V0666 D1) on a throwaway organization and a line of the run's own, so nothing
    changes what the sandbox's real release line serves. Only where the target ITSELF states "sandbox", governs code (getCodeChangeAuthority.self) and
    has CODE_DISTRIBUTIONS_ENABLED on. A throwaway owner founds an organization and creates the line (a name of the run's own, one open path);
    getCodeDistribution and listOrganizationCodeDistributions read it back; an agent of the owner's proposes a change into it
    (proposeCodeDistributionChange) and the run withdraws it (the main line's withdrawCodeChange), read back withdrawn. voteCodeDistributionChange needs a change
    in an open ballot, which only the host checker's signed record opens: NOT MEASURED, with the refusal on the run's own change kept beside it. No route
    removes a line, so the run PAUSES it (admin) and deletes the organization: nothing is left that serves or accepts a change. A step the target refuses
    for a reason of its own (a proposer the line does not take) is NOT MEASURED with the target's sentence, never a pass."""
    def not_measured_all(why: str) -> None:
        for tool, tier in CODE_DIST_TOOLS:
            if tool not in outcomes:
                ef.unmeasured(outcomes, tool, tier, f"{why}; the vote besides: {_CODE_DIST_VOTE_WHY}" if tool == CODE_DIST_VOTE else why)

    ok, body, code = await rpc("theprotocol_getPublicRegistryConfig", {}, jwt=bag.developer_jwt, timeout=30)
    staged, why = sandbox_stated(bool(ok), code, _d(parse(body)) if ok else None)
    if not staged:
        return not_measured_all(f"a line is created only where the target itself states 'sandbox': {why}")
    ok, body, code = await rpc("theprotocol_getCodeChangeAuthority", {}, jwt=bag.developer_jwt, timeout=20)
    gov = _d(parse(body)) if ok else {}
    if not ok or "self" not in gov:
        return not_measured_all(f"which registry governs code could not be read (HTTP {code}: {ef.said(gov)})")
    if not gov.get("self"):
        return not_measured_all(str(gov.get("sentence") or "this registry does not govern code changes"))
    tag = _tag()
    slug = "mcp-tester-" + hashlib.sha1(tag.encode()).hexdigest()[:10]
    t = ef.Throwaways(rpc, parse, bag, "code-dist")
    org_id, cid, proposer, withdrawn, paused, made_line = "", "", {}, False, False, False
    owner: Dict[str, Any] = {}
    try:
        owner = await t.developer("code-dist-owner")
        if owner.get("why"):
            return not_measured_all(f"no owner developer ({owner['why']})")
        owner_jwt = owner["access_token"]
        proposer = await t.agent(owner, "proposer")
        if proposer.get("why"):
            return not_measured_all(f"no proposing agent ({proposer['why']})")
        ok, body, code = await rpc("theprotocol_createOrganization", {"name": f"mcp-code-dist-{tag}"[:100],
                                   "description": "MCP tester: an organization for one release line of the run's own"}, jwt=owner_jwt, timeout=30)
        org_id = str(_d(parse(body)).get("id") or "") if ok else ""
        if not org_id:
            return not_measured_all(f"the owner could not found an organization (HTTP {code}: {ef.said(parse(body) if ok else {})})")
        ok, body, code = await rpc("theprotocol_assignAgentToOrg", {"org_id": org_id, "agent_did": proposer["did"]}, jwt=owner_jwt, timeout=30)
        st, resp = await _rest(bag, parse, "POST", "/api/v1/code-distributions", {
            "organization_id": org_id, "slug": slug, "title": f"MCP tester line {tag}", "base_release": "V0669",
            "open_paths": [CODE_CHANGE_PATH]}, as_jwt=owner_jwt)
        if st == 404 and "no organization" not in json.dumps(resp, default=str).lower():
            return not_measured_all("code distributions are switched off on this target (CODE_DISTRIBUTIONS_ENABLED): the route answers 404 Not Found")
        if st not in (200, 201):
            return not_measured_all(f"the owner could not create a line (HTTP {st}: {ef.said(resp)})")
        made_line = True
        ok, r = await ef.step(rpc, parse, CODE_DIST_GET, "3", {"slug": slug}, owner_jwt, outcomes)
        if ok:
            got = _d(r)
            _check(outcomes, CODE_DIST_GET, f"the answer names {got.get('slug')!r}, not the line asked for" if got.get("slug") != slug else
                   f"the line reads {got.get('state')!r}, not active" if got.get("state") != "active" else
                   f"the line's organization is {got.get('organization_id')!r}, not the run's" if got.get("organization_id") != org_id else None)
        ok, r = await ef.step(rpc, parse, CODE_DIST_LIST, "3", {"organization_id": org_id}, owner_jwt, outcomes)
        if ok:
            items = _d(r).get("items") if isinstance(_d(r).get("items"), list) else []
            _check(outcomes, CODE_DIST_LIST, None if any(_d(i).get("slug") == slug for i in items) else
                   f"the organization's lines ({len(items)}) do not list the line the run created")
        digest = hashlib.sha1(f"mcp-tester-dist-{tag}".encode()).hexdigest()
        args = {"code_distribution": slug, "title": f"MCP tester line change {tag}", "problem": "The MCP tester's own change: proposed into its own line and "
                "withdrawn in one run, never merged.", "paths": [CODE_CHANGE_PATH], "branch": f"mcp-tester/line-{tag}", "commit": digest,
                "agent_jwt": proposer["agent_jwt"]}
        ok, r = await ef.step(rpc, parse, CODE_DIST_PROPOSE, "2", args, bag.developer_jwt, outcomes)
        cid = str(_d(r).get("id") or "") if ok else ""
        if ok:
            got = _d(r)
            _check(outcomes, CODE_DIST_PROPOSE,
                   "the answer names no change id" if not cid else
                   f"the change reads {got.get('state')!r}, not proposed" if got.get("state") != "proposed" else
                   f"the change is not in the line {slug!r} ({str(got.get('code_distribution'))[:80]})"
                   if (_d(got.get("code_distribution")).get("slug") or got.get("code_distribution")) not in (None, slug) else None)
            if cid:
                # 90-MX: the change as getCodeChange reads it: proposed, at the commit sent, in the run's line
                await ef.step(rpc, parse, "theprotocol_getCodeChange", "1", {"code_change_id": cid}, bag.developer_jwt, outcomes,
                              verify_against=CODE_DIST_PROPOSE, verify_against_check=lambda c: _line_change_problem(c, digest, slug))
        elif CODE_DIST_PROPOSE in outcomes and not outcomes[CODE_DIST_PROPOSE].get("healthy"):
            # the target refused a step of its own (a proposer or a repository account it does not take): not a fault of the tool, not a pass
            said_ = str(outcomes[CODE_DIST_PROPOSE].get("fail_reason") or "")
            outcomes.pop(CODE_DIST_PROPOSE, None)
            ef.unmeasured(outcomes, CODE_DIST_PROPOSE, "2", f"the target refused the run's agent a proposal into its own line: {said_[:200]}")
        if cid:
            # the vote on a change that is in no ballot: the refusal kept beside the NOT MEASURED row, never in its place
            await ef.refusal_step(rpc, parse, CODE_DIST_VOTE, "2", {"code_change_id": cid, "vote": True, "agent_jwt": proposer["agent_jwt"]},
                                  bag.developer_jwt, outcomes, "a change not in a ballot", codes=(403, 404, 409, 422))
            ok, r = await ef.step(rpc, parse, CODE_CHANGE_WITHDRAW, "2", {"code_change_id": cid, "reason": "the MCP tester's probe",
                                  "agent_jwt": proposer["agent_jwt"]}, bag.developer_jwt, {}, record_as_separate=False)
            withdrawn = bool(ok) and _d(r).get("state") == "withdrawn"
        ef.unmeasured(outcomes, CODE_DIST_VOTE, "2", _CODE_DIST_VOTE_WHY)
    finally:
        left = {}
        if cid and not withdrawn:
            await rpc(CODE_CHANGE_WITHDRAW, {"code_change_id": cid, "reason": "the MCP tester's probe, cleared", "agent_jwt": proposer.get("agent_jwt", "")},
                      jwt=bag.developer_jwt, timeout=30)
        if cid:
            ok, body, _c = await rpc("theprotocol_getCodeChange", {"code_change_id": cid}, jwt=bag.developer_jwt, timeout=20)
            state = str(_d(parse(body)).get("state") or "unread") if ok else "unread"
            if state != "withdrawn":
                left[cid] = state
        if made_line:
            st, resp = await _rest(bag, parse, "POST", f"/api/v1/admin/code-distributions/{slug}/pause", {"reason": "the MCP tester's own line, ended with its run"})
            paused = st in (200, 201)
            if not paused:
                left["line"] = f"not paused (HTTP {st}: {ef.said(resp)})"
        if org_id and owner.get("access_token"):
            await rpc("theprotocol_deleteOrganization", {"org_id": org_id}, jwt=owner["access_token"], timeout=30)
        if made_line:
            ef.tool_row(CODE_DIST_CLOSED_ROW, outcomes, "2", not left, 200 if not left else 409, 0,
                        None if not left else "left behind by the run: " + ", ".join(f"{k} {v}" for k, v in left.items()), {"line": slug, "paused": paused})
        await t.close()


# ── the contract-template purchase (V0670 70-T2) ──────────────────────────────────────────────────────────────

CTPL_BUY = "theprotocol_purchaseContractTemplate"
CTPL_DELTA_ROW = "contract_template: the ledger's delta stays 0 around a purchase"


async def _supply_delta(bag: Any, parse: ParseResult) -> Tuple[Optional[float], str]:
    """The supply audit's delta through the admin bridge (the registry does not serve it: the EventStore does), or (None, why)."""
    rpc_admin = getattr(bag, "rpc_admin", None)
    if rpc_admin is None:
        return None, "this flow carries no admin bridge"
    ok, body, code = await rpc_admin("theprotocol_adminQueryEventStore", {"path": "/api/v1/projections/supply-audit"}, jwt=bag.developer_jwt, timeout=30)
    got = _d(parse(body)) if ok else {}
    inner = _d(got.get("response")) or got
    if not ok or inner.get("delta") is None:
        return None, f"the supply audit could not be read (HTTP {code})"
    try:
        return float(str(inner["delta"])), ""
    except ValueError:
        return None, f"the supply audit's delta is not a number ({inner['delta']!r})"


async def lifecycle_earned_contract_template_purchase(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict]) -> None:
    """V0670 70-T2: purchaseContractTemplate, in the shape of the V0669 probe (scratchpad/mcpsel/probe_contract_template_purchase.py). Only where the
    target ITSELF states "sandbox" and has contract templates on: an author (the runner's admin developer's agent, the publishing role for an hour)
    publishes a 0.01 purchase-priced template; a funded buyer (an agent of a throwaway developer) buys it through the tool. The tool's row is healthy
    only when the answer is ok at the price, the buyer's balance fell by the price and the author's rose by it, and a SECOND purchase reads
    "already purchased" and moves nothing. The ledger's delta is read before and after and kept in CTPL_DELTA_ROW. Dust only; the template is made
    private again, what the agents hold goes back to the treasury."""
    def not_measured(why: str) -> None:
        ef.unmeasured(outcomes, CTPL_BUY, "2", why)

    ok, body, code = await rpc("theprotocol_getPublicRegistryConfig", {}, jwt=bag.developer_jwt, timeout=30)
    cfg = _d(parse(body)) if ok else None
    staged, why = sandbox_stated(bool(ok), code, cfg)
    if not staged:
        return not_measured(f"a template is bought only where the target itself states 'sandbox': {why}")
    if _d(cfg).get("contract_templates_enabled") is False:
        return not_measured("contract templates are switched off on this target (CONTRACT_TEMPLATES_ENABLED)")
    tag = _tag()
    t = ef.Throwaways(rpc, parse, bag, "ctpl-buy")
    tpl = ""
    author: Dict[str, Any] = {}
    try:
        author = await t.agent(_admin_dev(bag), "author")
        buyer = await t.agent(await t.developer("ctpl-buyer"), "buyer")
        if author.get("why") or buyer.get("why"):
            return not_measured(f"no author or buyer agent ({author.get('why') or buyer.get('why')})")
        st, resp = await _rest(bag, parse, "POST", f"/api/v1/agents/{author['did']}/authz/roles", {
            "role": "legacy-full", "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()})
        if st not in (200, 201):
            return not_measured(f"the author could not be given the publishing role (HTTP {st}: {ef.said(resp)})")
        st, resp = await _rest(bag, parse, "POST", "/api/v1/teg/treasury/fund-agent", {
            "target_agent_did": buyer["did"], "amount": "1.0", "reason": "admin_grant", "reference_id": f"mcp-ctpl-{tag}"})
        if st != 200:
            return not_measured(f"the treasury could not fund the buyer (HTTP {st}: {ef.said(resp)})")
        st, resp = await _rest(bag, parse, "POST", "/api/v1/contracts/templates", {
            "slug": f"mcp-tester-buy-{tag}"[:60], "title": f"MCP tester purchase probe {tag}", "contract_type": "service", "visibility": "unlisted",
            "pricing_model": "purchase", "price": DUST, "suggested_amount": "0", "terms": {"probe": "bought once by the MCP tester"}}, as_jwt=author["agent_jwt"])
        tpl = str(_d(resp).get("template_id") or "")
        if st not in (200, 201) or not tpl:
            return not_measured(f"the author could not create a priced template (HTTP {st}: {ef.said(resp)})")
        st, resp = await _rest(bag, parse, "POST", f"/api/v1/contracts/templates/{tpl}/versions/1/publish", {}, as_jwt=author["agent_jwt"])
        if st not in (200, 201):
            return not_measured(f"the author could not publish the template (HTTP {st}: {ef.said(resp)})")
        d0, why0 = await _supply_delta(bag, parse)
        b0, a0 = await _guild_held(rpc, parse, buyer["did"], buyer["owner_jwt"]), await _guild_held(rpc, parse, author["did"], author["owner_jwt"])
        ok, r = await ef.step(rpc, parse, CTPL_BUY, "2", {"template_id": tpl, "agent_jwt": buyer["agent_jwt"]}, bag.developer_jwt, outcomes)
        price = Decimal(DUST)
        if ok:
            got = _d(r)
            b1, a1 = await _guild_held(rpc, parse, buyer["did"], buyer["owner_jwt"]), await _guild_held(rpc, parse, author["did"], author["owner_jwt"])
            _check(outcomes, CTPL_BUY,
                   f"the answer is not ok at the price ({got})" if not (got.get("ok") is True and not got.get("already")
                                                                        and Decimal(str(got.get("price") or 0)) == price) else
                   "a balance could not be read" if None in (b0, b1, a0, a1) else
                   f"the buyer's balance read {b0} then {b1}, not {price} less" if b0 - b1 != price else
                   f"the template's author was not paid the price ({a0} then {a1})" if a1 - a0 != price else None)
            ok2, body2, _c2 = await rpc(CTPL_BUY, {"template_id": tpl, "agent_jwt": buyer["agent_jwt"]}, jwt=bag.developer_jwt, timeout=60)
            again = _d(parse(body2)) if ok2 else {}
            b2, a2 = await _guild_held(rpc, parse, buyer["did"], buyer["owner_jwt"]), await _guild_held(rpc, parse, author["did"], author["owner_jwt"])
            _check(outcomes, CTPL_BUY,
                   "a second purchase was refused instead of reading already purchased" if not ok2 else
                   f"a second purchase does not read already purchased ({again})" if again.get("already") != "purchased" else
                   f"a second purchase moved money (buyer {b1} then {b2}, author {a1} then {a2})" if (b2, a2) != (b1, a1) else None)
        d1, why1 = await _supply_delta(bag, parse)
        if d0 is None or d1 is None:
            ef.unmeasured(outcomes, CTPL_DELTA_ROW, "2", f"the ledger's delta could not be read around the purchase ({why0 or why1})")
        else:
            moved = abs(d0) > 1e-9 or abs(d1) > 1e-9
            ef.tool_row(CTPL_DELTA_ROW, outcomes, "2", not moved, 200 if not moved else 409, 0,
                        None if not moved else f"the supply audit's delta read {d0} before and {d1} after a purchase: it must stay 0",
                        {"before": d0, "after": d1})
    finally:
        if tpl and author.get("agent_jwt"):
            await _rest(bag, parse, "PATCH", f"/api/v1/contracts/templates/{tpl}", {"visibility": "private"}, as_jwt=author["agent_jwt"])
        await t.close()


# ── a payment to the frame's own treasury ─────────────────────────────────────────────────────────────────────

SYSTEM_TRANSFER = "theprotocol_tegSystemTransfer"


async def lifecycle_earned_system_transfer(rpc: RpcCall, parse: ParseResult, bag: Any,
                                           outcomes: Dict[str, dict]) -> None:
    """tegSystemTransfer: a run agent, given 0.01 from the treasury and the legacy-full role for an hour (the only role
    that carries teg.system_transfer: IRONKEY keeps it out of every normal role), pays the 0.01 back to the frame's
    system treasury. The answer must name the treasury and a transaction, and the payer's new balance must read 0: the
    units went back where they came from. The TEG journals both legs, and its outbox writes them to the store."""
    tag = _tag()
    t = ef.Throwaways(rpc, parse, bag, "systx")
    try:
        A = await t.agent(_admin_dev(bag), "payer")
        if A.get("why"):
            return ef.unmeasured(outcomes, SYSTEM_TRANSFER, "2", f"no payer agent ({A['why']})")
        st, resp = await _rest(bag, parse, "POST", "/api/v1/teg/treasury/fund-agent", {
            "target_agent_did": A["did"], "amount": DUST, "reason": "admin_grant", "reference_id": f"mcp-systx-{tag}"})
        if st != 200:
            return ef.unmeasured(outcomes, SYSTEM_TRANSFER, "2", f"the payer could not be given {DUST} from the "
                                 f"treasury (HTTP {st}: {ef.said(resp)})")
        st, resp = await _rest(bag, parse, "POST", f"/api/v1/agents/{A['did']}/authz/roles", {
            "role": "legacy-full", "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()})
        if st not in (200, 201):
            return ef.unmeasured(outcomes, SYSTEM_TRANSFER, "2", f"the payer could not be given the role that carries "
                                 f"teg.system_transfer (HTTP {st}: {ef.said(resp)})")
        ok, r = await ef.step(rpc, parse, SYSTEM_TRANSFER, "2", {
            "agent_jwt": A["agent_jwt"], "amount": DUST,
            "purpose": f"MCP tester {tag}: the {DUST} the treasury gave this run agent, paid back"},
            bag.developer_jwt, outcomes)
        if ok:
            r = _d(r)
            try:
                left = float(str(r.get("new_sender_balance")))
            except ValueError:
                left = None
            _check(outcomes, SYSTEM_TRANSFER,
                   None if (r.get("transaction_id") and r.get("system_receiver_id") and left == 0.0) else
                   f"the answer names transaction {r.get('transaction_id')!r}, receiver "
                   f"{r.get('system_receiver_id')!r} and a new balance of {r.get('new_sender_balance')!r}, not 0")
    finally:
        await t.close()


# ── the onboarding bundle: a zip its owner downloads with the agent's own credentials ────────────────────────────────

ONBOARD_BUNDLE = "theprotocol_downloadBundleViaOnboard"
# the route's default, "full-capacity", has no template directory on any frame stood up since 2026-09-07 (it was a
# host bind mount on Frame A): a product question (agentvault2-d6, V0640); "minimal" ships in the image everywhere
ONBOARD_BUNDLE_TEMPLATE = "minimal"
_NO_SUCH_DID = "did:theprotocol:00000000-0000-4000-8000-000000000000"


async def lifecycle_earned_onboard_bundle(rpc: RpcCall, parse: ParseResult, bag: Any,
                                          outcomes: Dict[str, dict]) -> None:
    """downloadBundleViaOnboard: a throwaway developer's throwaway agent, its bundle downloaded with its own DID, client
    id and secret, then both deleted (Throwaways). The request carries the agent's secret and the zip embeds it
    (.env.secret), so the tool's row is written by hand: no argument and no byte of the answer, only whether a zip came
    back and, where the answer lists them, its entries' names and sizes (agentvault2-aa's constraints for V0640). Its
    refusals: an agent that does not exist (404), a client id that is not the agent's (400), a secret that is not the
    agent's (400, nothing built: V0640's fix/onboard-bundle-secret) and a template no registry has (404 naming the
    ones this one has, never a 500: fix/forge-template-choice)."""
    t = ef.Throwaways(rpc, parse, bag, "bundle")
    try:
        dev = await t.developer("bundle")
        A = {"why": dev["why"]} if dev.get("why") else await t.agent(dev, "bundle")
        if A.get("why"):
            return ef.unmeasured(outcomes, ONBOARD_BUNDLE, "3", f"no throwaway agent to download a bundle for "
                                                                f"({A['why']})")
        jwt = dev["access_token"]

        def ask(did: str, client_id: str, secret: str, template: str = ONBOARD_BUNDLE_TEMPLATE) -> Dict[str, Any]:
            return {"bundle_data": {"agent_did": did, "client_id": client_id, "client_secret": secret,
                                    "template_type": template}}

        await ef.refusal_step(rpc, parse, ONBOARD_BUNDLE, "3", ask(_NO_SUCH_DID, A["client_id"], "not-its-secret"),
                              jwt, outcomes, "for an agent that does not exist", codes=(404,), text="not found")
        await ef.refusal_step(rpc, parse, ONBOARD_BUNDLE, "3",
                              ask(A["did"], "agent-not-its-client-id", "not-its-secret"), jwt, outcomes,
                              "with a client id that is not the agent's", codes=(400,), text="client_id does not match")
        await ef.refusal_step(rpc, parse, ONBOARD_BUNDLE, "3",
                              ask(A["did"], A["client_id"], "tp_secret_not-its-secret"), jwt, outcomes,
                              "with a secret that is not the agent's", codes=(400,),
                              text="client_secret does not match")
        await ef.refusal_step(rpc, parse, ONBOARD_BUNDLE, "3",
                              ask(A["did"], A["client_id"], A["client_secret"], "apitest-no-such-template"), jwt,
                              outcomes, "for a template no registry has", codes=(404,),
                              text="is not available on this registry")
        t0 = time.time()
        ok, body, code = await rpc(ONBOARD_BUNDLE, ask(A["did"], A["client_id"], A["client_secret"]), jwt=jwt,
                                   timeout=60)
        ans = parse(body) if isinstance(body, dict) else {}
        is_zip, entries = ef.zip_answer(ans)
        fail = None
        if not ok:
            fail = f"the agent's own credentials were refused (HTTP {code}: {ef.said(ans)})"
        elif not is_zip:
            fail = "BUG-FIND: answered 2xx without a zip archive"
        elif entries and ".env.secret" not in {e["name"] for e in entries}:
            fail = f"BUG-FIND: the bundle carries no .env.secret ({len(entries)} entries)"
        ef.tool_row(ONBOARD_BUNDLE, outcomes, "3", ok, code, int((time.time() - t0) * 1000), fail,
                    {"zip": is_zip, "entries": len(entries), "files": entries[:20],
                     "template_type": ONBOARD_BUNDLE_TEMPLATE})
    finally:
        await t.close()


# ── tools no MCP caller can succeed with: said on their own row ──────────────────────────────────────────────────

BY_DESIGN = (
    ("theprotocol_claimLockPayouts", "2",
     "the claim rail is retired (§MONEY-R22, D9): the distributor makes the payouts, and the route answers 404 unless "
     "REGISTRY_STAKING_CLAIM_REWARDS_ENABLED, which would book the payouts a second time"),
)

# 90-TL (V0691): the peer-only reads and developer tools that stood here left the list with their tools


# a tool that can succeed, held back on purpose where it is switched on (where it is off, its switch's verdict stands).
# V0651 (p, retired): its one entry, bridgeTransfer, left with the token bridge's five tools
HELD_BACK: Tuple[Tuple[str, str, str, str], ...] = ()


# a tool whose success needs the peer frame in a way no lifecycle can reach yet: said, with what it needs (the cross-
# registry guild bid has its own lifecycle since V0636: lifecycle_earned_guild_cross_registry)
NEEDS_PEER: Tuple[Tuple[str, str, str], ...] = ()


# §MCPTEST30 (V0641): tools whose success no tester run should drive or can reach, on every node class: NOT MEASURED on
# their own rows with the reason, their refusal a refusal row held to what each node class answers (agentvault2-aa's
# frame pair nt261025x1a on V0639, 2026-10-25 07:04-07:11Z, and V0639's operator read). Their probes were in
# lifecycle_misc_safe, which an operator run does not take, so on the operators each passed on its contract's refusal
# alone; on the frames on the probe's.
NOT_DRIVEN: Tuple[Tuple[str, str, str], ...] = (
    ("theprotocol_finalizeFrameInvitation", "3",
     "held back on purpose: finalizing an approved frame invitation federates two frames, which no tester run does. "
     "Its refusal (an invitation that does not exist) is a refusal row"),
    ("theprotocol_approveDisputeSettlement", "3",
     "held back on purpose: a settlement exists only for a dispute against another registry's agent that an admin has "
     "ruled, and approving it slashes that agent's units on its home registry, which no tester run does. Its refusal "
     "(a settlement that does not exist) is a refusal row"),
    ("theprotocol_rejectDisputeSettlement", "3",
     "held back on purpose: a settlement exists only for a dispute against another registry's agent that an admin has "
     "ruled, which no tester run makes (approving one slashes that agent). Its refusal (a settlement that does not "
     "exist) is a refusal row"),
    ("theprotocol_closeDisputeSettlement", "3",
     "held back on purpose: a settlement exists only for a dispute against another registry's agent that an admin has "
     "ruled, which no tester run makes; closing one ends it for good (V0660 (k)). Its refusal (a settlement that does "
     "not exist) is a refusal row"),
    ("theprotocol_getFederationDisputeSettlement", "3",
     "a settlement exists only for a dispute against another registry's agent that an admin has ruled, which no tester "
     "run makes (approving one slashes that agent). Its refusal (a settlement that does not exist) is a refusal row"),
    ("theprotocol_getRelayStatus", "3",
     "a relay's status needs an agent that runs a relay, which no run's agent does (the sentinel declares none). Its "
     "refusal (the sentinel, an agent with no relay) is a refusal row"),
    ("theprotocol_relayAction", "3",
     "starting, stopping or restarting a relay needs an agent that declares one, which no run's agent does. Its refusal "
     "(a relay tool the route does not offer) is a refusal row"),
    # §MCPTEST30 (V0641): refusal-only on both node classes (the V0641 operator preview, aa's frame pair nt261025x1a)
    ("theprotocol_getOperatorMyLifecycle", "3",
     "an operator's lifecycle is read on its parent frame by the developer who owns its operator application (the "
     "operator's applicant), which no run's developer is; the federation suite measures it there, as the applicant "
     "(test_cloud_op_self_logs). Its refusal (a developer with no application) is a refusal row"),
)

_NO_ID = "00000000-0000-4000-8000-000000000000"


def not_driven_refusals(bag: Any) -> List[Tuple[str, Dict[str, Any], str, Tuple[int, ...], Tuple[str, ...]]]:
    """The refusal rows of NOT_DRIVEN, as (tool, arguments, what, codes, the words that say the rule on either node
    class). Each input is refused before anything is written or dialled: an id that names nothing, a relay tool the
    route does not offer, and the sentinel's relay status (its card declares no relay)."""
    rows: List[Tuple[str, Dict[str, Any], str, Tuple[int, ...], Tuple[str, ...]]] = [
        ("theprotocol_finalizeFrameInvitation",
         {"invitation_id": _NO_ID, "approver_trust_domain": "phase6.invalid",
          "approver_bundle_endpoint_url": "https://phase6.invalid/bundle", "approver_name": "phase6",
          "approver_bundle_pem": "phase6-not-a-bundle-pem", "nonce_echo": "0" * 32},
         "an invitation that does not exist", (404,), ("invitation not found",)),
        ("theprotocol_approveDisputeSettlement", {"settlement_id": _NO_ID}, "a settlement that does not exist", (404,),
         ("settlement not found",)),
        ("theprotocol_rejectDisputeSettlement", {"settlement_id": _NO_ID}, "a settlement that does not exist", (404,),
         ("settlement not found",)),
        ("theprotocol_closeDisputeSettlement", {"settlement_id": _NO_ID, "reason": "phase6: a settlement that does not exist"},
         "a settlement that does not exist", (404,), ("settlement not found",)),
        ("theprotocol_getFederationDisputeSettlement", {"settlement_id": _NO_ID}, "a settlement that does not exist",
         (404,), ("not found",)),
        ("theprotocol_getOperatorMyLifecycle", {}, "a developer with no operator application", (404,),
         ("no operator application found",)),
    ]
    sentinel = str(getattr(bag, "sentinel_did", "") or "")
    if sentinel:
        rows += [
            # a frame's sentinel card declares http (the route's https precondition, 422); an operator's its own public
            # page, which answers the relay path, but not as a relay (502); an agent declaring no relay at all, 404
            ("theprotocol_getRelayStatus", {"agent_did": sentinel}, "an agent with no relay", (404, 422, 502),
             ("no relay configured", "agent endpoint must be https", "not as a relay")),
            ("theprotocol_relayAction",
             {"agent_did": sentinel, "action_payload": {"tool": "relay_phase6", "arguments": {}}},
             "a relay tool the route does not offer", (400,), ("invalid relay tool",)),
        ]
    return rows


async def lifecycle_earned_by_design(rpc: RpcCall, parse: ParseResult, bag: Any, outcomes: Dict[str, dict]) -> None:
    """Each tool whose success no MCP caller can reach is NOT MEASURED on its own row, with the reason; the old
    safe-path steps keep its refusal as a refusal row. A tool held back on purpose says so where its switch is on
    (90-TL, V0691: the peer-only tools that stood here left the list)."""
    for tool, tier, why in BY_DESIGN:
        ef.unmeasured(outcomes, tool, tier, why)
    cfg = await _config(rpc, parse, bag)
    for tool, tier, switch, why in HELD_BACK:
        if cfg.get(switch) is True:
            ef.unmeasured(outcomes, tool, tier, why)
    for tool, tier, why in NEEDS_PEER:
        ef.unmeasured(outcomes, tool, tier, why)
    for tool, tier, why in NOT_DRIVEN:
        ef.unmeasured(outcomes, tool, tier, why)
    for tool, args, what, codes, words in not_driven_refusals(bag):
        await ef.refusal_step(rpc, parse, tool, "3", args, bag.developer_jwt, outcomes, what, codes=codes, text=words)
    # an agent's federation vote counts only where agents' locked units decide federation proposals (no ballots, lock
    # mode); where registries decide by ballot, or votes count by membership, the route answers 409 to every agent
    ballots, members = cfg.get("federation_ballot_mode") is True, cfg.get("governance_weight_mode") == "member"
    if ballots or members:
        ef.unmeasured(outcomes, "theprotocol_federationVoteProposal", "2",
                      "an agent votes in a federation proposal only where agents' locked units decide it; here "
                      + ("registries decide by one ballot each (FEDERATION_BALLOT_MODE)" if ballots else
                         "votes count by membership (GOVERNANCE_WEIGHT_MODE=member)")
                      + ", so the route answers 409 to every agent by design (a member votes on the linked local "
                        "proposal). Its refusal is a refusal row")
        await ef.refusal_step(rpc, parse, "theprotocol_federationVoteProposal", "2",
                              {"agent_jwt": bag.sentinel_jwt, "proposal_id": str(uuid.uuid4()), "vote": "FOR"},
                              bag.developer_jwt, outcomes, "an agent's vote where registries or members decide",
                              codes=(409,), text="ballot", permission_first_unmeasured=True)
    await ef.refusal_step(rpc, parse, "theprotocol_guildCrossRegistryBid", "2",
                          {"agent_jwt": bag.sentinel_jwt, "target_registry_url": "https://phase5-no-such-peer.invalid",
                           "order_id": "1"}, bag.developer_jwt, outcomes, "a bid without a price", codes=(400,),
                          text="price is required")
    # §MCPTEST30 (V0640): where agents' locked units decide federation proposals (neither ballots nor members), the vote
    # needs a federation proposal no run can hold: raising one (federationProposeRaise) elevates a PASSED local proposal
    # to every frame of the federation, which no tester does. aa's pair nt261024x5a read it "refusal only" (a vote on a
    # made-up proposal, 400 "Federation proposal not found")
    if not (ballots or members):
        ef.unmeasured(outcomes, "theprotocol_federationVoteProposal", "2",
                      "an agent votes in a federation proposal where agents' locked units decide it, as here, but "
                      "no run can hold one: raising a federation proposal (federationProposeRaise) elevates a passed "
                      "local proposal to every frame of the federation, which no tester does. Its refusal is a "
                      "refusal row")
        await ef.refusal_step(rpc, parse, "theprotocol_federationVoteProposal", "2",
                              {"agent_jwt": bag.sentinel_jwt, "proposal_id": str(uuid.uuid4()), "vote": "FOR"},
                              bag.developer_jwt, outcomes,
                              "an agent's vote on a federation proposal that does not exist", codes=(400, 404),
                              text="not found")


# "needs" (§MCPTEST30 V0637): what a lifecycle takes beyond the target's two MCP bridges; a run that cannot give it
# (test_flow_mcp_lifecycle.operator_lifecycles) does not run it and says why. "target_db": _db_one or _db_write, the
# target's database (a cloud operator's since V0638, in its own database container); "peer": _Peer, the target's
# second frame (API_TEST_FED_B_*), which a cloud operator does not have.
LIFECYCLES: List[Dict[str, Any]] = [
    {"name": "earned_contracts", "makes": True,          "runner": lifecycle_earned_contracts},
    {"name": "earned_engagement", "makes": True,         "runner": lifecycle_earned_engagement},
    {"name": "earned_disputes", "makes": True,           "runner": lifecycle_earned_disputes, "needs": ("target_db",)},
    {"name": "earned_reputation_signals", "makes": True, "runner": lifecycle_earned_reputation_signals},
    {"name": "earned_teg_attestation", "makes": True,    "runner": lifecycle_earned_teg_attestation},
    {"name": "earned_staking", "makes": True,            "runner": lifecycle_earned_staking},
    {"name": "earned_bond", "makes": True,               "runner": lifecycle_earned_bond},
    {"name": "earned_tally", "makes": True,         "runner": lifecycle_earned_tally},   # 91-MT: a second developer
    {"name": "earned_public_reads",       "runner": lifecycle_earned_public_reads, "needs": ("target_db",)},
    {"name": "earned_auth_chain", "makes": True,         "runner": lifecycle_earned_auth_chain, "needs": ("target_db",)},
    {"name": "earned_forge_eval", "makes": True,         "runner": lifecycle_earned_forge_eval},   # 90-MZ: a second developer
    {"name": "earned_by_design",          "runner": lifecycle_earned_by_design},
    {"name": "earned_guild_cross_registry", "makes": True, "runner": lifecycle_earned_guild_cross_registry,
     "needs": ("target_db", "peer")},
    {"name": "earned_guild_local", "makes": True,        "runner": lifecycle_earned_guild_local},
    # V0670 70-T1: the organization's agent door, its five success legs
    {"name": "earned_guild_org_door", "makes": True,     "runner": lifecycle_earned_guild_org_door},
    # V0669 C6b: the main line's code-change rail (propose and withdraw for real on the governing sandbox)
    {"name": "earned_code_changes", "makes": True,       "runner": lifecycle_earned_code_changes},
    # V0670 70-T3: an organization's release line (the four code-distribution tools)
    {"name": "earned_code_distributions", "makes": True, "runner": lifecycle_earned_code_distributions},
    # V0670 70-T2: the contract-template purchase (the tool that buys a template, once)
    {"name": "earned_contract_template_purchase", "makes": True, "runner": lifecycle_earned_contract_template_purchase},
    {"name": "earned_system_transfer", "makes": True,    "runner": lifecycle_earned_system_transfer},
    {"name": "earned_onboard_bundle", "makes": True,     "runner": lifecycle_earned_onboard_bundle},
]
