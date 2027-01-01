"""91-MT group 5: an agent without the permission, for the eight tools whose only gate beyond "own" is one
(security.require_agent_permission: under AGENT_RBAC_MODE=enforce a missing permission is refused 403 "Agent lacks required
permission: <permission>", before anything moves).

One agent A of the run's admin developer, funded with dust, and a second agent B, the receiver or the one attested. Where
the target does not state "sandbox", or whatMayIDo reads a mode other than "enforce", every row is not measured and says
why. Then, tool by tool:

1. the owner cuts A's roles to observer (PUT /agents/{did}/authz), and whatMayIDo must show the permission gone;
2. A asks: refused 403, the refusal names exactly that permission (a door that asks for another one turns red), and what
   the call would move reads as before (the row "refusal: <tool> by the same agent without <permission>");
3. the owner grants the role that carries it (legacy-full, by the administrator, for teg.system_transfer), and whatMayIDo
   must show it within GRANT_WAIT_S, else the control is not measured, never green;
4. the same agent sends the same body (the row "permission: <tool> with <permission> granted"): it goes through and its
   effect is read (transferUnits, tegSystemTransfer, lockUnits, tegLockDirect, submitTegAttestation), or, where a send
   would leave the run, it is refused for that reason after the permission was asked and the balance stands
   (tegCrossRegistryTransferDirect to a registry that does not exist, the AGORA doors on a listing that does not exist).
   Where the agent got through without the permission, the control is "not reached".

The two agents are the run's throwaways: deleted on close, their balances given back to the treasury; a stake made is
unlocked first. On an operator with an FX gateway the send to a registry that does not exist asks the gateway first: its
dry run (teg_integration._fx_route_gateway_refusal, before the ingress) refuses an unknown receiver with the same 400 and
the same first words, and nothing moves. Only a gateway that gives no dry-run answer lets the dust go up and come back;
then the balance read around the control differs, and the row is red, as it should be.
"""
from __future__ import annotations

import asyncio
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from agentvault_registry.api_tests.contracts import earned_fixtures as ef
from agentvault_registry.api_tests.contracts.earned_agent_public import _admin_dev, _d, _rest, _tag, sandbox_stated

# tool -> (the permission its route asks, a role that carries it). The routes: routers/teg_integration (/teg/transfer,
# /teg/cross-registry-transfer, /teg/system-transfer, /teg/staking/stake, /teg/attestations/submit), routers/staking_enhanced
# (/staking/stake), routers/exchange (/agora/orders, /agora/listings/{ref}/launch/buy); the roles: agent_authz.ROLE_PERMISSIONS
PERMS: Dict[str, Tuple[str, str]] = {
    "transferUnits": ("teg.transfer", "trader"),
    "tegCrossRegistryTransferDirect": ("teg.transfer_xreg", "trader"),
    "tegSystemTransfer": ("teg.system_transfer", "legacy-full"),
    "lockUnits": ("staking.manage", "staker"),
    "tegLockDirect": ("staking.manage", "staker"),
    "submitTegAttestation": ("reputation.signal", "attestor"),
    "placeAgoraOrder": ("exchange.trade", "trader"),
    "buyAgoraLaunch": ("exchange.ipo", "trader"),
}
CUT = "observer"                       # holds none of the eight permissions
LACKS = "Agent lacks required permission: "
NAMED = re.compile(r"lacks required permission:\s*([\w.:-]+)")
# a door switched off on this registry: the staking switch refuses before the permission is asked (a route dependency,
# core/staking_gate), the market's after it (services/exchange_service)
SWITCHED = re.compile(r"not enabled on this registry|disabled on this registry|switched off", re.I)
FUND = Decimal("15")
DUST = "0.01"
SYSTEM_AMOUNT = "1"
STAKE = "10"                            # the least a lock takes (earned_ad_writes_own.STAKE)
TOL = Decimal("0.000001")
GRANT_WAIT_S = 10.0
WAIT_STEP_S = 1.0


def without(perm: str) -> str:
    return f"by the same agent without {perm}"


def control_row(tool: str) -> str:
    return f"permission: {tool} with {PERMS[tool][0]} granted"


def refusal_name(tool: str) -> str:
    return ef.refusal_row(tool, without(PERMS[tool][0]))


def all_rows() -> List[str]:
    return [n for tool in PERMS for n in (refusal_name(tool), control_row(tool))]


@dataclass
class Ctx:
    rpc: Any
    parse: Any
    bag: Any
    outcomes: Dict[str, dict]
    A: Dict[str, Any]
    B: Dict[str, Any]
    tag: str
    seen: Dict[str, Any] = field(default_factory=dict)     # the last raw answer of each tool, for the permission's name

    async def seen_rpc(self, tool: str, args: Dict[str, Any], jwt: str = "", timeout: int = 30):
        ok, body, code = await self.rpc(tool, args, jwt=jwt, timeout=timeout)
        self.seen[tool] = body
        return ok, body, code

    async def call(self, tool: str, args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
        ok, body, _code = await self.rpc(tool, args, jwt=self.bag.developer_jwt, timeout=30)
        return bool(ok), _d(self.parse(body) if isinstance(body, dict) else {})


@dataclass
class Case:
    """What one tool's row sends (`args`, the same in both halves), what it reads before and after (`read`), and how its
    control is judged: `goes(before, after, answer)` names what is wrong with a call that went through, or `refused`
    (status, the route's words, the reason) is the refusal the control must meet. `undo(answer)` takes back what a call
    that went through made."""
    args: Dict[str, Any]
    read: Callable[[], Awaitable[Optional[Tuple[Any, ...]]]]
    goes: Optional[Callable[[Tuple[Any, ...], Tuple[Any, ...], Dict[str, Any]], Optional[str]]] = None
    refused: Optional[Tuple[int, str, str]] = None
    undo: Optional[Callable[[Dict[str, Any]], Awaitable[None]]] = None


def _dec(x: Any) -> Optional[Decimal]:
    try:
        return Decimal(str(x))
    except Exception:  # noqa: BLE001 - not a number
        return None


async def _balance(c: Ctx, who: Dict[str, Any], key: str = "liquid_balance") -> Optional[Decimal]:
    ok, got = await c.call("theprotocol_getMyBalance", {"agent_jwt": who["agent_jwt"]})
    return _dec(got.get(key)) if ok and key in got else None


def _all(*xs: Any) -> Optional[Tuple[Any, ...]]:
    return None if any(x is None for x in xs) else tuple(xs)


# ── the eight tools: each names its tool, and the flow _one asks it twice ─────────────────────────────────────────────

async def _transfer(c: Ctx) -> Case:
    async def read():
        return _all(await _balance(c, c.A), await _balance(c, c.B))

    def goes(before, after, _answer):
        if after[1] - before[1] != Decimal(DUST) or before[0] - after[0] < Decimal(DUST) - TOL:
            return (f"transferUnits answered 2xx for {DUST}, and the balances went from {before} to {after} (the sender down "
                    f"by at least {DUST}, the receiver up by exactly that)")
        return None
    return Case({"agent_jwt": c.A["agent_jwt"], "recipient_did": c.B["did"], "amount": DUST,
                 "message": f"MCP tester {c.tag}: 91-MT group 5"}, read, goes=goes)


async def _across(c: Ctx) -> Case:
    async def read():
        return _all(await _balance(c, c.A))
    nowhere = f"did:theprotocol:mcp-tester-nowhere-{uuid.uuid4().hex[:8]}.invalid:agent-{c.tag}"
    return Case({"agent_jwt": c.A["agent_jwt"], "receiver_did": nowhere, "amount": DUST,
                 "memo": f"MCP tester {c.tag}: a registry that does not exist"}, read,
                refused=(400, "Cannot resolve registry for receiver", "a registry that does not exist"))


async def _system(c: Ctx) -> Case:
    async def read():
        return _all(await _balance(c, c.A))

    def goes(before, after, _answer):
        if before[0] - after[0] < Decimal(SYSTEM_AMOUNT) - TOL:
            return f"tegSystemTransfer answered 2xx for {SYSTEM_AMOUNT}, and the sender's balance went from {before[0]} to {after[0]}"
        return None
    return Case({"agent_jwt": c.A["agent_jwt"], "amount": SYSTEM_AMOUNT,
                 "purpose": f"MCP tester {c.tag}: {SYSTEM_AMOUNT} unit back to the treasury"}, read, goes=goes)


def _stake_case(c: Ctx, tool: str, unlock: str) -> Case:
    async def read():
        return _all(await _balance(c, c.A, "staked_balance"))

    def goes(before, after, _answer):
        if after[0] - before[0] != Decimal(STAKE):
            return f"{ef.bare(tool)} answered 2xx for {STAKE}, and the staked balance went from {before[0]} to {after[0]}"
        return None

    async def undo(answer):
        if answer.get("stake_id"):
            await c.call(unlock, {"agent_jwt": c.A["agent_jwt"], "stake_id": str(answer["stake_id"])})
    return Case({"agent_jwt": c.A["agent_jwt"], "amount": STAKE, "lock_period_days": 0}, read, goes=goes, undo=undo)


async def _lock(c: Ctx) -> Case:
    return _stake_case(c, "theprotocol_lockUnits", "theprotocol_unlockUnits")


async def _teg_lock(c: Ctx) -> Case:
    return _stake_case(c, "theprotocol_tegLockDirect", "theprotocol_tegUnlockDirect")


async def _attest(c: Ctx) -> Case:
    async def listed() -> Optional[List[str]]:
        ok, got = await c.call("theprotocol_getTegAttestations", {"agent_jwt": c.A["agent_jwt"]})
        key = next((k for k in ("attestations", "items", "submissions") if k in got), None) if ok else None
        rows = got.get(key) if key else None              # an empty list is a list read, not an unread one
        if not isinstance(rows, list):
            return None
        return sorted(str(_d(x).get("attestation_id") or _d(x).get("id") or _d(x).get("submission_id")) for x in rows)

    async def read():
        return _all(await listed())

    def goes(before, after, answer):
        aid = str(answer.get("attestation_id") or "")
        if not aid or aid not in after[0] or aid in before[0]:
            return f"submitTegAttestation answered 2xx, and getTegAttestations does not list a new attestation {aid or '(none named)'}"
        return None
    return Case({"agent_jwt": c.A["agent_jwt"],
                 "attestation_data": {"target_agent_did": c.B["did"], "attestation_type": "mcp_tester_probe",
                                      "attestation_data": {"run": c.tag, "nonce": uuid.uuid4().hex},
                                      "evidence_url": "https://docs.theprotocol.cloud/"}}, read, goes=goes)


def _no_listing(c: Ctx) -> str:
    return f"mcp-nowhere-{c.tag}"


async def _order(c: Ctx) -> Case:
    async def read():
        return _all(await _balance(c, c.A))
    ref = _no_listing(c)
    return Case({"agent_jwt": c.A["agent_jwt"], "listing": ref, "side": "buy", "order_type": "limit", "qty": 1,
                 "price": DUST, "client_order_id": f"mt-91mt5-{c.tag}"}, read,
                refused=(404, f"listing '{ref}' not found", "a listing that does not exist"))


async def _launch(c: Ctx) -> Case:
    async def read():
        return _all(await _balance(c, c.A))
    ref = _no_listing(c)
    return Case({"agent_jwt": c.A["agent_jwt"], "listing": ref, "qty": 1}, read,
                refused=(404, f"listing '{ref}' not found", "a listing that does not exist"))


CASES: Dict[str, Callable[[Ctx], Awaitable[Case]]] = {
    "transferUnits": _transfer,
    "tegCrossRegistryTransferDirect": _across,
    "tegSystemTransfer": _system,
    "lockUnits": _lock,
    "tegLockDirect": _teg_lock,
    "submitTegAttestation": _attest,
    "placeAgoraOrder": _order,
    "buyAgoraLaunch": _launch,
}


# ── the owner's side: roles written through the access routes, read back through whatMayIDo ──────────────────────────

async def _may(c: Ctx) -> Tuple[Optional[str], Optional[List[str]]]:
    """(mode, effective permissions) as whatMayIDo reads them for A; (None, None) unread."""
    ok, got = await c.call("theprotocol_whatMayIDo", {"agent_jwt": c.A["agent_jwt"]})
    perms = got.get("effective_permissions") if ok else None
    return (str(got.get("mode") or "") or None if ok else None), (perms if isinstance(perms, list) else None)


async def _holds(c: Ctx, perm: str, want: bool, wait: float = 0.0) -> Optional[bool]:
    """Whether whatMayIDo shows `perm` for A as `want`, asked again every WAIT_STEP_S up to `wait` seconds: True when it
    does, False when it still does not, None when it could not be read."""
    waited, last = 0.0, None
    while True:
        _mode, perms = await _may(c)
        if perms is not None:
            last = (perm in perms) == want
            if last:
                return True
        if waited >= wait:
            return last
        await asyncio.sleep(WAIT_STEP_S)
        waited += WAIT_STEP_S


async def _cut(c: Ctx) -> Optional[str]:
    st, resp = await _rest(c.bag, c.parse, "PUT", f"/api/v1/agents/{c.A['did']}/authz", {"roles": [CUT]})
    return None if st == 200 else f"the owner could not cut the agent's roles to {CUT} (HTTP {st}: {ef.said(resp)})"


async def _grant(c: Ctx, role: str) -> Optional[str]:
    until = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    st, resp = await _rest(c.bag, c.parse, "POST", f"/api/v1/agents/{c.A['did']}/authz/roles", {"role": role, "expires_at": until})
    return None if st in (200, 201) else f"the role {role} could not be granted (HTTP {st}: {ef.said(resp)})"


def _hold_the_name(c: Ctx, tool: str, perm: str) -> None:
    """The refusal names exactly the permission the door asks: 'teg.transfer' is a beginning of 'teg.transfer_xreg', so
    the words alone would let a door that asks for the other one through."""
    row = c.outcomes.get(refusal_name(tool)) or {}
    if not row.get("healthy") or row.get("skip_reason"):
        return
    raw = c.seen.get(f"theprotocol_{tool}")
    m = NAMED.search(json.dumps(raw, default=str) if raw is not None else "")
    named = m.group(1).rstrip("\\\".,") if m else None
    if named != perm:
        row["healthy"] = False
        row["fail_reason"] = f"{tool} refused the agent for the permission {named or '(none named)'}, not {perm}"


def _switched_off(c: Ctx, full: str) -> Optional[str]:
    """What the door said, where its last answer is a switch's refusal and names no permission; else None."""
    raw = c.seen.get(full)
    text = json.dumps(raw, default=str) if raw is not None else ""
    if NAMED.search(text) or not SWITCHED.search(text):
        return None
    return ef.said(c.parse(raw) if isinstance(raw, dict) else raw)


def _file(c: Ctx, scratch: Dict[str, dict], name: str, tool: str) -> Dict[str, Any]:
    row = scratch.get(tool) or next(iter(scratch.values()), None) or ef.lc()._not_measured(
        name, "2", "NOT MEASURED: the control recorded no answer")
    row["tool_name"] = name
    c.outcomes[name] = row
    return row


def _bug(row: Dict[str, Any], why: str) -> None:
    row["healthy"], row["skip_reason"] = False, None
    row["fail_reason"] = (f"{row['fail_reason']}; " if row.get("fail_reason") else "") + f"BUG-FIND: {why}"


async def _one(c: Ctx, tool: str, make: Callable[[Ctx], Awaitable[Case]]) -> None:
    """One tool, both halves (the module docstring, steps 1 to 4)."""
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT  # noqa: PLC0415 (91-MT: cycle)
    perm, role = PERMS[tool]
    full, control = f"theprotocol_{tool}", control_row(tool)
    why = await _cut(c)
    gone = await _holds(c, perm, want=False) if not why else None
    if not why and gone is not True:
        why = (f"after the agent's roles were cut to {CUT}, whatMayIDo still shows {perm}" if gone is False
               else "whatMayIDo could not be read after the agent's roles were cut")
    if why:
        ef.unmeasured(c.outcomes, refusal_name(tool), "2", why)
        ef.unmeasured(c.outcomes, control, "2", why)
        return
    case = await make(c)
    was = await case.read()

    async def stands(before: Optional[Tuple[Any, ...]] = was) -> Optional[bool]:
        now = await case.read()
        return None if before is None or now is None else now == before
    judged = await ef.by_another(c.seen_rpc, c.parse, c.outcomes, full, case.args, {"access_token": c.A["agent_jwt"]},
                                 MAY_NOT, LACKS + perm, stands, tier="2", what=without(perm))
    off = _switched_off(c, full)
    if off:      # V0692: a 403 of the switch passes the status check, but the permission was never asked
        why = f"{tool} is switched off on this registry, before its permission is asked: {off}"
        ef.unmeasured(c.outcomes, refusal_name(tool), "2", why)
        ef.unmeasured(c.outcomes, control, "2", why)
        return
    _hold_the_name(c, tool, perm)
    if not judged:
        if case.undo:
            await case.undo(_d(c.parse(c.seen.get(full)) if isinstance(c.seen.get(full), dict) else {}))
        ef.unmeasured(c.outcomes, control, "2", f"not reached: the agent got through without {perm} "
                                                f"({refusal_name(tool)} says how); its call with {perm} was not asked")
        return
    why = await _grant(c, role)
    shown = await _holds(c, perm, want=True, wait=GRANT_WAIT_S) if not why else None
    if why or shown is not True:
        ef.unmeasured(c.outcomes, control, "2", why or f"whatMayIDo did not show {perm} within {int(GRANT_WAIT_S)} s of the "
                                                       f"grant of {role}: the call with it was not asked")
        return
    before = await case.read()
    scratch: Dict[str, dict] = {}
    if case.refused:
        status, words, reason = case.refused
        await ef.refusal_step(c.seen_rpc, c.parse, full, "2", case.args, c.bag.developer_jwt, scratch,
                              f"with {perm} granted: {reason}", codes=(status,), text=words)
        row = _file(c, scratch, control, full)
        off = _switched_off(c, full) if not row.get("healthy") else None
        if off:
            ef.unmeasured(c.outcomes, control, "2", f"{tool} is switched off on this registry, after its permission: {off}")
            return
        after = await case.read()
        if before is None or after is None:
            if row.get("healthy"):
                c.outcomes[control] = ef.lc()._not_measured(control, "2", f"NOT MEASURED: {tool} was refused {reason}, and "
                                                                          "the balance could not be read around it")
                c.outcomes[control]["tool_name"] = control
        elif after != before:
            _bug(row, f"{tool}: the balance went from {before} to {after} around a refusal")
        return
    ok, answer = await ef.step(c.seen_rpc, c.parse, full, "2", case.args, c.bag.developer_jwt, scratch)
    row = _file(c, scratch, control, full)
    if not ok:
        off = _switched_off(c, full)
        if off:
            ef.unmeasured(c.outcomes, control, "2", f"{tool} is switched off on this registry, after its permission: {off}")
        return
    after = await case.read()
    try:
        if before is None or after is None:
            c.outcomes[control] = ef.lc()._not_measured(control, "2", f"NOT MEASURED: {tool} went through with {perm}, and "
                                                                      "what it moves could not be read around it")
            c.outcomes[control]["tool_name"] = control
        elif case.goes:
            problem = case.goes(before, after, _d(answer))
            if problem:
                _bug(row, problem)
    finally:
        if case.undo:
            await case.undo(_d(answer))


def _owe(outcomes: Dict[str, dict], why: str) -> None:
    for name in all_rows():
        if name not in outcomes:
            ef.unmeasured(outcomes, name, "2", why)


async def lifecycle_earn_permission_who(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    """91-MT group 5 (the module docstring)."""
    ok, body, code = await rpc("theprotocol_getPublicRegistryConfig", {}, jwt=bag.developer_jwt, timeout=30)
    staged, why = sandbox_stated(bool(ok), code, _d(parse(body)) if ok else None)
    if not staged:
        return _owe(outcomes, f"units are moved and roles cut only where the target itself states 'sandbox': {why}")
    if getattr(bag, "rpc_admin", None) is None:
        return _owe(outcomes, "this flow carries no admin bridge (bag.rpc_admin): the owner's roles are written through "
                              "routes no MCP tool wraps")
    t = ef.Throwaways(rpc, parse, bag, "permission-who")
    try:
        A = await t.agent(_admin_dev(bag), "asker")
        B = await t.agent(_admin_dev(bag), "other")
        if A.get("why") or B.get("why"):
            return _owe(outcomes, f"no agents of the run's own ({A.get('why') or B.get('why')})")
        c = Ctx(rpc, parse, bag, outcomes, A, B, _tag())
        mode, _perms = await _may(c)
        if mode != "enforce":
            return _owe(outcomes, f"this registry does not enforce agent permissions (whatMayIDo reads mode {mode!r}): "
                                  "nothing refuses an agent a permission it lacks here" if mode else
                                  "whether this registry enforces agent permissions could not be read (whatMayIDo)")
        st, resp = await _rest(bag, parse, "POST", "/api/v1/teg/treasury/fund-agent", {
            "target_agent_did": A["did"], "amount": str(FUND), "reason": "admin_grant",
            "reference_id": f"mcp-91mt5-{c.tag}"})
        if st != 200:
            return _owe(outcomes, f"the treasury could not fund the run's agent (HTTP {st}: {ef.said(resp)})")
        for tool, make in CASES.items():
            await _one(c, tool, make)
    finally:
        _owe(outcomes, "the flow ended before it asked (an earlier step failed)")
        await t.close()


LIFECYCLES: List[Dict[str, Any]] = [
    {"name": "earn_permission_who", "makes": True, "runner": lifecycle_earn_permission_who},
]
