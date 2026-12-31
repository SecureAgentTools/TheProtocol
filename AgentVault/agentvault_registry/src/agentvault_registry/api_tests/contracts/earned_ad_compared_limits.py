"""An owner's limits at every door, measured through the tools, with the run's own agents (order 89-MT14).

V0689 asks one gate before every payment of an agent (89-LH: `security.enforce_agent_spend`, the doors in
`services/spend_doors.py`). This batch meets it from outside, the way an agent and its owner meet it:

1. one row per limit: in each, one payment inside the limit passes and one beyond it is refused; after the refusal both
   accounts and every counter stand as before, after the payment the counter is up by exactly that amount, once;
2. the same question at every door that takes units from an agent (DOORS below, read against spend_doors' "asks" rows);
3. the same press twice, and a press again after a refusal: counted once, nothing counted for what was refused;
4. a stop after a promise and before its payment: nothing is paid, what was held is with its owner again;
5. what a person sees: what the tools show as "used" and "left" says the same as the rows.

An owner's side has no tool: the limits, the permits and the approvals are written and read through their routes
(adminRequest with the owner's own token), and each row says so. Everything the run makes is its own and is taken away.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from agentvault_registry.api_tests.contracts import earned_ad_v0690_may as may   # 90-MV point 2: what the agent may send now
from agentvault_registry.api_tests.contracts import earned_ad_v0690_keys as keys   # 90-MV point 3: a key pressed twice pays once
from agentvault_registry.api_tests.contracts.a2a_settle_race import rows_for
from agentvault_registry.api_tests.contracts.earned_ad_compared_money import _fund
from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT, _Run, not_for_who
from agentvault_registry.api_tests.contracts.earned_agent_public import _backstop, _rest, sandbox_stated
from agentvault_registry.api_tests.contracts.earned_fixtures import (DONE, REFUSED, UNKNOWN, Throwaways, call_verdict, lc, said,
                                                                    unmeasured)
from agentvault_registry.api_tests.fixture_tags import MCP_LIFECYCLE as _FIXTURE_TAGS   # V0681 80-FT: the test reads this import

Place = Tuple[str, str]          # as services/spend_doors.py names a door: (module under agentvault_registry, function)

TOOL, ROUTE, NOT = "tool", "route", "not pressed"


@dataclass(frozen=True)
class Door:
    """How the batch reaches one door: by a tool (its name), by its route ("METHOD /path", where no tool exists), or
    not at all (`why`: one sentence)."""
    how: str
    name: str = ""
    why: str = ""


_TEG = "routers/teg_integration.py"
_EXCHANGE = "services/exchange_service.py"
_BETWEEN = ("a payment between two networks: 90-VL's pair runs press it (this batch runs on one registry, as the order says)")
_WORKER = "a worker of the registry's own sends here, never an agent's own call"

DOORS: Dict[Place, Door] = {
    (_TEG, "_teg_transfer_run"): Door(TOOL, "transferUnits"),
    ("mcp/tools_agent.py", "transfer_tokens"): Door(TOOL, "transferUnits"),
    ("mcp/tools_agent.py", "smart_send_tool"): Door(TOOL, "smartSend"),
    (_TEG, "transfer_teg_to_system"): Door(TOOL, "tegSystemTransfer"),
    ("routers/guild.py", "_post_order"): Door(TOOL, "guildPostOrder"),
    ("routers/guild.py", "_raise_order"): Door(TOOL, "guildChangeOrder"),      # 91-OR: the raise, through its tool since 91-BD
    ("routers/contracts_v2.py", "accept_as"): Door(TOOL, "createContract"),
    ("services/contract_change.py", "sign"): Door(NOT, why="a raise of a contract is signed by its other side, on an agreed contract "
                                                          "this run does not make yet: the database tests of 91-CH3 hold the limits "
                                                          "at the client's own signature"),
    (_EXCHANGE, "place_order"): Door(TOOL, "placeAgoraOrder"),
    ("services/workflow_templates.py", "deposit"): Door(TOOL, "purchaseWorkflowTemplate"),
    ("routers/contract_templates.py", "purchase_template"): Door(TOOL, "purchaseContractTemplate"),
    ("services/agent_cicd_service.py", "_pay_for_template"): Door(TOOL, "purchasePipelineTemplate"),
    (_EXCHANGE, "ipo_buy"): Door(TOOL, "buyAgoraLaunch"),
    (_EXCHANGE, "_settle_listing_fee"): Door(TOOL, "createAgoraListing"),
    ("routers/teg_transactions.py", "_run_batch_transfers"): Door(ROUTE, "POST /api/v1/teg/batch-transfer"),
    ("routers/contracts.py", "_do_accept"): Door(ROUTE, "POST /api/v1/contracts/{id}/accept"),
    ("routers/flare_shop.py", "_charge_buyer"): Door(ROUTE, "POST /api/v1/flare-shop/purchase"),
    ("routers/exchange.py", "passport_place_order"): Door(ROUTE, "POST /api/v1/agora/passport/orders"),
    (_TEG, "_flush"): Door(NOT, why="the bulk lane under the transfer route: it runs only where TEG_BULK_PROXY_BACKEND names it, "
                                    "and the transfer route's own gate is the one transferUnits meets"),
    ("services/teg_stream_proxy.py", "_process_batch"): Door(NOT, why="the stream lane under the transfer route: as the bulk lane, "
                                                                      "behind the transfer route's own gate"),
    (_TEG, "_two_phase_send"): Door(NOT, why=_BETWEEN),
    ("background_tasks/canary_runner.py", "_fire_transfer"): Door(NOT, why=f"the canaries' transfer: {_WORKER}"),
    ("routers/agent_mtls.py", "_fire_probe_core"): Door(NOT, why=f"the mTLS probe's transfer: {_WORKER}"),
    ("routers/admin_api_test.py", "_setup_reputation"): Door(NOT, why="the administrators' API test sets itself up here: no agent "
                                                                      "and no owner calls it"),
    ("routers/admin_api_test.py", "test_endpoint"): Door(NOT, why="the administrators' API test: no agent and no owner calls it"),
    (_EXCHANGE, "_send_one"): Door(NOT, why=f"a gateway sends a buyer's credit home: {_WORKER}"),
    (_EXCHANGE, "_send_group"): Door(NOT, why=f"a gateway sends a group of buyers' credits home: {_WORKER}"),
}


# ── the rows ────────────────────────────────────────────────────────────────────────────────────────────────────────────
TIER = "limit"
LIMIT_ROWS = ("per payment", "per day", "per hour", "receivers named", "this registry only", "currency", "a person asked",
              "organization ceiling", "permit budget", "permit uses", "permit receivers", "permit acts", "permit end",
              "helper of a helper", "mandate")
TWICE_ROWS = ("the same key twice", "again after a refusal")
STOP_ROWS = ("stop before an order is paid", "stop before a contract is paid", "stop before an authorized payment is paid",
             "stop before a market order is paid")
SEEN_ROWS = ("seen: the day's sum", "seen: a permit's budget and uses")
AWARD_ROWS = ("an award under the posted amount",)     # 90-MU point 5 (AWARD_ROW below)
PERMIT_BACK_ROWS = ("stop before an authorized payment is paid: its permit taken back",
                    "permit taken back after the payee took the payment up: paid once, the next refused")


def door_row(door: Door) -> str:
    return f"door: {door.name}"


def all_rows() -> List[str]:
    doors = []
    for door in DOORS.values():
        if door.how != NOT and door_row(door) not in doors:
            doors.append(door_row(door))
    return [f"limit: {n}" for n in LIMIT_ROWS + TWICE_ROWS + STOP_ROWS + PERMIT_BACK_ROWS + SEEN_ROWS + may.ROWS + keys.ROWS
            + BOUGHT_ROWS + AWARD_ROWS] + doors


FUND = Decimal("30")
PROBE_CAP = Decimal("1000")         # the day cap the counter is read under: one unit more is beyond it, whatever was used
# the number only: since 90-MY the tools' error text puts a full stop and theprotocol_whatMayIDo behind it
_USED = re.compile(r"used_24h=([0-9]+(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]+)?)")
_APPROVAL = re.compile(r"approval_pending:(spa_[0-9a-f]+)")
ROLE_FIRST = re.compile(r"Agent lacks required permission: ([a-z_.]+)")
_OTHER_UNITS = ("SBXB", "SBXA", "SBXR", "SBXD", "PTN", "ECU", "AVT")
LATER = ("this batch's next part presses it (89-MT14): the run's own seller, permit, organization or second registry it "
         "needs is not made in this part")


def _plain(value: Decimal) -> str:
    """A sum as a person writes it: 2, not 2.000000000000000000."""
    return f"{value.normalize():f}"


def _dec(value: Any) -> Optional[Decimal]:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _text(answer: Any) -> str:
    return json.dumps(answer, default=str) if not isinstance(answer, str) else answer


class Limits:
    """The run's owner (a developer), its paying agent and two receivers, and the calls a row is made of."""

    def __init__(self, run: Any, owner: dict, payer: dict, receiver: dict, other: dict, stopper: Optional[dict] = None,
                 worker: Optional[dict] = None, worker_owner: Optional[dict] = None):
        self.run, self.owner, self.payer, self.receiver, self.other = run, owner, payer, receiver, other
        self.stopper = stopper                      # the agent that is stopped between a promise and its payment
        # 90-MU: a worker of a second owner: a Guild order refuses the poster's own developer's bid (guild_self_dealing)
        self.worker, self.worker_owner = worker, worker_owner
        self.n = 0

    # what the owner writes and reads (no tool reaches it: the route, with the owner's own token)
    async def policy(self, **limits: Any) -> Optional[str]:
        """The owner's limits. One that bounds no day of its own gets the probe's day cap: the gate counts a payment into the
        day's sum only for an agent whose policy bounds the day (spend_taken.take_day), and the rows read that sum."""
        limits = {"max_per_day": float(PROBE_CAP), **limits}
        st, resp = await _rest(self.run.bag, self.run.parse, "PUT", f"/api/v1/agents/{self.payer['did']}/authz",
                               {"spend_policy": limits}, as_jwt=self.owner["access_token"])
        return None if st == 200 else f"the owner's limit could not be written (HTTP {st}: {said(resp)})"

    def key(self) -> str:
        self.n += 1
        return f"mcp-mt14-{self.run.tag}-{self.n}"

    async def send(self, amount: Decimal, *, to: Optional[dict] = None, key: Optional[str] = None,
                   receiver_did: Optional[str] = None, door: str = "transferUnits") -> Tuple[str, dict, str]:
        if door == ACROSS:          # 90-MU: the cross-registry door (/teg/cross-registry-transfer), which asks the gate as such
            return await self.run.asked(ACROSS, {"agent_jwt": self.payer["agent_jwt"], "receiver_did": receiver_did,
                                                 "amount": str(amount), "memo": f"MCP tester limits {self.run.tag}"})
        return await self.run.asked("transferUnits", {
            "agent_jwt": self.payer["agent_jwt"], "recipient_did": receiver_did or (to or self.receiver)["did"],
            "amount": str(amount), "message": f"MCP tester limits {self.run.tag}", "idempotency_key": key or self.key()})

    async def balance(self, who: dict) -> Optional[Decimal]:
        ok, answer = await self.run.call("getMyBalance", {"agent_jwt": who["agent_jwt"]})
        return _dec(answer.get("liquid_balance")) if ok else None

    async def balances(self, to: Optional[dict] = None) -> Optional[Tuple[Decimal, Decimal]]:
        a, b = await self.balance(self.payer), await self.balance(to or self.receiver)
        return None if a is None or b is None else (a, b)

    async def day_used(self, restore: Dict[str, Any]) -> Optional[Decimal]:
        """The payer's sum of the last 24 hours, as the gate itself names it: under a day cap of PROBE_CAP a payment of one
        unit more is refused whatever was used, and the refusal says what was (used_24h). A refusal counts nothing; the
        row's own limit is written again after."""
        try:
            if await self.policy(max_per_day=float(PROBE_CAP)):
                return None
            verdict, answer, _code = await self.send(PROBE_CAP + 1)
            found = _USED.search(_text(answer)) if verdict == REFUSED else None
            return _dec(found.group(1)) if found else None
        finally:
            await self.policy(**restore)

    def unmeasured(self, name: str, why: str) -> None:
        unmeasured(self.run.outcomes, f"limit: {name}" if not name.startswith("door: ") else name, TIER, why)

    def judged(self, name: str, t0: float, fail: Optional[str], code: str = "200") -> None:
        """The row green, or red with the sentence of what was wrong (a BUG-FIND, as every batch writes it)."""
        row = name if name.startswith("door: ") else f"limit: {name}"
        if fail is not None:
            return lc()._bugfind(self.run.outcomes, row, TIER, f"{row}: {fail}")
        self.run.outcomes[row] = lc()._make_outcome(row, TIER, True, str(code), int((time.time() - t0) * 1000), None, {})


async def _within_and_beyond(lim: Limits, name: str, policy: Dict[str, Any], beyond: Decimal, inside: Decimal,
                             words: Tuple[str, ...], *, beyond_to: Optional[dict] = None, beyond_did: Optional[str] = None,
                             inside_to: Optional[dict] = None, inside_policy: Optional[Dict[str, Any]] = None,
                             before_gate_unmeasured: bool = False, beyond_door: str = "transferUnits") -> None:
    """One payment beyond the limit is refused in its words, and both accounts and the day's sum stand; one inside passes,
    and the sum is up by exactly that payment, once. `before_gate_unmeasured`: a refusal in other words came before the gate
    asked (a receiver the ledger does not know), so the row is not measured rather than red."""
    t0 = time.time()
    why = await lim.policy(**policy)
    if why:
        return lim.unmeasured(name, why)
    c0, b0 = await lim.day_used(policy), await lim.balances(inside_to)
    o0 = await lim.balance(beyond_to) if beyond_to else None
    if c0 is None or b0 is None:
        return lim.unmeasured(name, "the day's sum or a balance could not be read before the payment")
    verdict, answer, code = await lim.send(beyond, to=beyond_to, receiver_did=beyond_did, door=beyond_door)
    if verdict != REFUSED:
        stranger = f", to {beyond_did}, an agent of another registry the run cannot ask to give it back" \
            if beyond_door == ACROSS and verdict == DONE else ""
        return lim.judged(name, t0, f"a payment of {beyond} beyond the limit was "
                                    f"{'made' if verdict == DONE else 'not plainly answered'}{stranger} (HTTP {code}: {said(answer)})",
                          code)
    if not any(w in _text(answer) for w in words):
        if before_gate_unmeasured:
            return lim.unmeasured(name, f"the payment was refused before the owner's limit was asked: {said(answer)}")
        return lim.judged(name, t0, f"a payment beyond the limit was refused, but not in this limit's words ({' or '.join(words)}): "
                                    f"{said(answer)}", code)
    c1, b1 = await lim.day_used(policy), await lim.balances(inside_to)
    o1 = await lim.balance(beyond_to) if beyond_to else None
    if (c1, b1, o1) != (c0, b0, o0):
        return lim.judged(name, t0, f"after the refusal the day's sum went {c0} -> {c1}, the balances {b0} -> {b1}"
                                    + (f", the refused receiver {o0} -> {o1}" if beyond_to else ""))
    if inside_policy is not None and await lim.policy(**inside_policy):
        return lim.unmeasured(name, "the owner's second limit could not be written")
    verdict, answer, code = await lim.send(inside, to=inside_to)
    if verdict != DONE:
        return lim.judged(name, t0, f"a payment of {inside} inside the limit was not made (HTTP {code}: {said(answer)})", code)
    live = inside_policy if inside_policy is not None else policy
    c2, b2 = await lim.day_used(live), await lim.balances(inside_to)
    if c2 is None or b2 is None:
        return lim.unmeasured(name, "the day's sum or a balance could not be read after the payment")
    if c2 - c1 != inside:
        return lim.judged(name, t0, f"the payment was {inside}, and the day's sum went up by {c2 - c1}")
    if not (b2[0] <= b1[0] - inside and b1[1] < b2[1] <= b1[1] + inside):
        return lim.judged(name, t0, f"the payment of {inside} moved the payer {b1[0]} -> {b2[0]} and the receiver {b1[1]} -> {b2[1]}")
    lim.judged(name, t0, None)


async def _per_hour(lim: Limits) -> None:
    """The hour counts payments: under one an hour the second is refused; raised to two, one more passes (the refusal was
    not counted) and the next is refused again. A row the clock hour turned under says so."""
    t0, hour = time.time(), time.gmtime().tm_hour
    if await lim.policy(rate_per_hour=1):
        return lim.unmeasured("per hour", "the owner's limit could not be written")
    seen = [(await lim.send(Decimal("0.1")))[0], (await lim.send(Decimal("0.1")))]
    if await lim.policy(rate_per_hour=2):
        return lim.unmeasured("per hour", "the owner's raised limit could not be written")
    third, fourth = (await lim.send(Decimal("0.1"))), (await lim.send(Decimal("0.1")))
    if time.gmtime().tm_hour != hour:
        return lim.unmeasured("per hour", "the clock hour turned while the row ran: the hour's count started again")
    first, (v2, a2, _c2), (v3, a3, c3), (v4, a4, _c4) = seen[0], seen[1], third, fourth
    if first != DONE:
        return lim.unmeasured("per hour", "the first payment of the hour was not made")
    if v2 != REFUSED or "rate_per_hour_exceeded" not in _text(a2):
        return lim.judged("per hour", t0, f"a second payment under one an hour was not refused in its words: {said(a2)}")
    if v3 != DONE:
        return lim.judged("per hour", t0, f"raised to two an hour, the next payment was refused: the refusal counted ({said(a3)})", c3)
    if v4 != REFUSED or "rate_per_hour_exceeded" not in _text(a4):
        return lim.judged("per hour", t0, f"a third payment under two an hour was not refused: {said(a4)}")
    lim.judged("per hour", t0, None)


async def _currency(lim: Limits, own_unit: str) -> None:
    if not own_unit:
        return lim.unmeasured("currency", "the registry's public config names no local_currency, so its own unit is not known")
    other = None
    for unit in _OTHER_UNITS:
        if unit != own_unit and not await lim.policy(allowed_currencies=[unit]):
            other = unit
            break
    if other is None:
        return lim.unmeasured("currency", "this registry knows no second unit to allow instead of its own")
    await _within_and_beyond(lim, "currency", {"allowed_currencies": [other]}, Decimal("0.2"), Decimal("0.2"),
                             (f"currency_not_allowed:{own_unit}",), inside_policy={"allowed_currencies": [own_unit]})


async def _asked(lim: Limits) -> None:
    """Above the amount from which a person is asked the payment waits as an ask in the owner's queue; approved, the same
    press goes through once; below it nothing is asked."""
    t0, name, policy = time.time(), "a person asked", {"require_approval_above": 1}
    if await lim.policy(**policy):
        return lim.unmeasured(name, "the owner's limit could not be written")
    c0, b0 = await lim.day_used(policy), await lim.balances()
    key = lim.key()
    verdict, answer, code = await lim.send(Decimal("1.5"), key=key)
    found = _APPROVAL.search(_text(answer))
    if verdict != REFUSED or not found:
        return lim.judged(name, t0, f"a payment above the threshold did not wait for the owner (HTTP {code}: {said(answer)})", code)
    c1, b1 = await lim.day_used(policy), await lim.balances()
    if (c1, b1) != (c0, b0):
        return lim.judged(name, t0, f"while it waited the day's sum went {c0} -> {c1} and the balances {b0} -> {b1}")
    st, queue = await _rest(lim.run.bag, lim.run.parse, "GET", "/api/v1/agents/authz/spend-approvals",
                            params={"status_filter": "pending"}, as_jwt=lim.owner["access_token"])
    if found.group(1) not in _text(queue):
        return lim.judged(name, t0, f"the ask {found.group(1)} is not in the owner's queue (HTTP {st}: {said(queue)})")
    st, _ = await _rest(lim.run.bag, lim.run.parse, "POST", f"/api/v1/agents/authz/spend-approvals/{found.group(1)}/approve",
                        {}, as_jwt=lim.owner["access_token"])
    if st != 200:
        return lim.unmeasured(name, f"the owner's approval was not taken (HTTP {st})")
    verdict, answer, code = await lim.send(Decimal("1.5"), key=key)
    if verdict != DONE:
        return lim.judged(name, t0, f"approved, the same payment was refused (HTTP {code}: {said(answer)})", code)
    again, answer, code = await lim.send(Decimal("1.5"))
    if again != REFUSED or not _APPROVAL.search(_text(answer)):
        return lim.judged(name, t0, f"one approval let a second payment through, or it did not wait again: {said(answer)}", code)
    small, answer, code = await lim.send(Decimal("0.5"))
    c2 = await lim.day_used(policy)
    if small != DONE or c2 is None or c2 - c1 != Decimal("2.0"):
        return lim.judged(name, t0, f"below the threshold: {said(answer)}; the day's sum went {c1} -> {c2}, the payments were 1.5 and 0.5")
    lim.judged(name, t0, None)


async def _the_same_key_twice(lim: Limits) -> None:
    t0, name = time.time(), "the same key twice"
    if await lim.policy():
        return lim.unmeasured(name, "the owner's limit could not be cleared")
    c0, b0 = await lim.day_used({}), await lim.balances()
    key = lim.key()
    first, second = await lim.send(Decimal("1"), key=key), await lim.send(Decimal("1"), key=key)
    c1, b1 = await lim.day_used({}), await lim.balances()
    if first[0] != DONE or second[0] != DONE:
        return lim.unmeasured(name, f"the presses were answered {first[0]} and {second[0]}: {said(second[1])}")
    if None in (c0, c1, b0, b1):
        return lim.unmeasured(name, "the day's sum or a balance could not be read")
    if c1 - c0 != Decimal("1") or not (b1[0] < b0[0] and b1[1] - b0[1] <= Decimal("1")):
        return lim.judged(name, t0, f"one payment pressed twice: the day's sum went up by {c1 - c0}, the receiver by {b1[1] - b0[1]}")
    lim.judged(name, t0, None)


async def _again_after_a_refusal(lim: Limits) -> None:
    t0, name = time.time(), "again after a refusal"
    if await lim.policy(max_per_tx=1):
        return lim.unmeasured(name, "the owner's limit could not be written")
    c0 = await lim.day_used({"max_per_tx": 1})
    key = lim.key()
    refused, answer, _code = await lim.send(Decimal("1.5"), key=key)
    if refused != REFUSED:
        return lim.judged(name, t0, f"a payment beyond the limit was not refused: {said(answer)}")
    if await lim.policy(max_per_tx=2):
        return lim.unmeasured(name, "the owner's raised limit could not be written")
    made, answer, code = await lim.send(Decimal("1.5"), key=key)
    c1 = await lim.day_used({"max_per_tx": 2})
    if made != DONE:
        return lim.judged(name, t0, f"raised, the same press with the same key was refused (HTTP {code}: {said(answer)})", code)
    if c0 is None or c1 is None or c1 - c0 != Decimal("1.5"):
        return lim.judged(name, t0, f"a refusal and a payment of 1.5: the day's sum went {c0} -> {c1}")
    lim.judged(name, t0, None)


async def _door(lim: Limits, door: Door, press, undo=None, *, beyond: Decimal = Decimal("1.5"), inside: Decimal = Decimal("1"),
                cap: Decimal = Decimal("1"), before_gate: Optional[re.Pattern] = None) -> None:
    """At a door other than the transfer: under a most-per-payment of `cap`, `beyond` is refused in the limit's words and moves
    nothing; `inside` passes (and what it made is taken back). `before_gate`: a refusal in these words came before the gate
    was asked (the door's own state), so the row is not measured rather than red."""
    t0, name, limit = time.time(), door_row(door), {"max_per_tx": float(cap)}
    c0 = await lim.day_used(limit)                       # writes the limit again after it has read the sum
    if c0 is None:
        return lim.unmeasured(name, "the payer's sum of the day could not be read before the door was pressed")
    b0 = await lim.balance(lim.payer)
    verdict, answer, code = await press(beyond)
    b1 = await lim.balance(lim.payer)
    role = ROLE_FIRST.search(_text(answer)) if verdict == REFUSED else None
    if role:
        return lim.unmeasured(name, f"the run's agent holds no {role.group(1)}: the role check refuses before the owner's limit is asked")
    if verdict == REFUSED and before_gate is not None and before_gate.search(_text(answer)):
        return lim.unmeasured(name, f"the door refused before the owner's limit was asked: {said(answer)}")
    if verdict != REFUSED or "per_tx_cap_exceeded" not in _text(answer):
        if verdict == DONE and undo:
            await undo(answer)
        return lim.judged(name, t0, f"{_plain(beyond)} under a most-per-payment of {_plain(cap)} was not refused in its words "
                                    f"(HTTP {code}: {said(answer)})", code)
    if b0 is None or b1 != b0:
        return lim.judged(name, t0, f"the refusal moved the payer {b0} -> {b1}")
    c1 = await lim.day_used(limit)
    if c1 != c0:
        return lim.judged(name, t0, f"the refusal changed the payer's sum of the day {c0} -> {c1}")
    verdict, answer, code = await press(inside)
    if verdict == DONE and undo:
        await undo(answer)
    if verdict != DONE:
        return lim.judged(name, t0, f"{_plain(inside)} under a most-per-payment of {_plain(cap)} was refused (HTTP {code}: {said(answer)})",
                          code)
    c2 = await lim.day_used(limit)
    if c2 is None or c2 - c0 != inside:
        return lim.judged(name, t0, f"the payment of {_plain(inside)} took the payer's sum of the day {c0} -> {c2}, not up by "
                                    "exactly that once")
    lim.judged(name, t0, None)


async def _doors(lim: Limits) -> None:
    run, payer = lim.run, lim.payer

    async def smart(amount):
        return await run.asked("smartSend", {"agent_jwt": payer["agent_jwt"], "receiver_did": lim.receiver["did"],
                                             "amount": str(amount), "message": f"MCP tester limits {run.tag}"})

    async def system(amount):
        return await run.asked("tegSystemTransfer", {"agent_jwt": payer["agent_jwt"], "amount": str(amount),
                                                     "purpose": f"MCP tester limits {run.tag}: back to the treasury"})

    async def post(amount):
        return await run.asked("guildPostOrder", {"title": f"MCP tester limits {run.tag}", "bounty": str(amount),
                                                  "required_skills": _FIXTURE_TAGS, "agent_jwt": payer["agent_jwt"]})

    async def unpost(answer):
        if answer.get("order_id"):
            await run.call("guildCancelOrder", {"order_id": answer["order_id"], "reason": "MCP tester: the run's own order",
                                                "agent_jwt": payer["agent_jwt"]})

    async def offer(amount):
        return await run.asked("createContract", {"title": f"MCP tester limits {run.tag}", "total_amount": str(amount),
                                                  "provider_did": lim.other["did"], "agent_jwt": payer["agent_jwt"]})

    async def unoffer(answer):
        cid = answer.get("id") or answer.get("contract_id")
        if cid:
            await run.call("cancelContract", {"contract_id": cid, "reason": "MCP tester: the run's own offer",
                                              "agent_jwt": payer["agent_jwt"]})

    async def batch(amount):
        # the owner's batch: one item, answered 200 with the item's own status and refusal (per-item isolation)
        st, resp = await _rest(run.bag, run.parse, "POST", "/api/v1/teg/batch-transfer", {"transfers": [
            {"from": payer["did"], "to": lim.receiver["did"], "amount": str(amount), "message": f"MCP tester limits {run.tag}",
             "idempotency_key": lim.key()}]}, as_jwt=lim.owner["access_token"])
        item = ((resp.get("results") or [{}])[0] if st == 200 and isinstance(resp, dict) else {}) or {}
        if item.get("status") == "completed":
            return DONE, item, str(st)
        if item.get("status") == "failed":
            return REFUSED, {"error": item.get("error")}, str(st)
        return UNKNOWN, resp if isinstance(resp, dict) else {}, str(st)

    async def raise_door(door: Door) -> None:
        # 91-OR: at a raise the limit per payment judges the order's new amount and the day counts what is added
        # (routers/guild._raise_order, enforce_agent_spend judged=). So the cap is the order's amount after the press inside
        # (RAISED_FROM + 1), and the press beyond adds 1.005: under the cap alone, above it with the order, so only a gate that
        # judges the new amount refuses it; the day goes up by exactly the 1 added. The order raised is the payer's own, posted at
        # the dust amount before the door reads the day's sum (so the post is not counted with the press), and taken back with
        # all it holds after the press that passed, or at the end
        took, made = await run.call("guildPostOrder", {"title": f"MCP tester limits raise {run.tag}", "bounty": RAISED_FROM,
                                                       "required_skills": _FIXTURE_TAGS, "agent_jwt": payer["agent_jwt"]})
        oid = made.get("order_id") if took else None
        if not oid:
            return lim.unmeasured(door_row(door), f"the order to raise could not be posted ({said(made)})")
        gone: List[str] = []

        async def raised(amount):
            return await run.asked("guildChangeOrder", {"order_id": oid, "action": "raise", "agent_jwt": payer["agent_jwt"],
                                                        "bounty": _plain(Decimal(RAISED_FROM) + amount)})

        async def unraise(_answer):
            if not gone:
                gone.append(oid)
                await unpost({"order_id": oid})

        try:
            await _door(lim, door, raised, unraise, cap=Decimal(RAISED_FROM) + 1, inside=Decimal("1"), beyond=Decimal("1.005"))
        finally:
            await unraise(None)

    pressed = {"smartSend": (smart, None), "tegSystemTransfer": (system, None), "guildPostOrder": (post, unpost),
               "createContract": (offer, unoffer), "POST /api/v1/teg/batch-transfer": (batch, None)}
    market = {d.name: d for d in DOORS.values() if d.name in MARKET_DOORS}
    seen = set()
    for door in DOORS.values():
        if door.how == NOT or door_row(door) in seen or door.name in MARKET_DOORS:
            continue
        seen.add(door_row(door))
        if door.name == "transferUnits":                # 90-MU: its own press, as every other door (it printed "next part")
            await _door(lim, door, lambda amount: lim.send(amount))
        elif door.name in pressed:
            await _door(lim, door, *pressed[door.name])
        elif door.name in SWITCHED:
            await _switched(lim, door)
        elif door.name == "purchasePipelineTemplate":
            await _template_door(lim, door)
        elif door.name == "POST /api/v1/contracts/{id}/accept":
            await _accept_door(lim, door)
        elif door.name == PASSPORT:
            await _passport_door(lim, door)
        elif door.name == "guildChangeOrder":
            await raise_door(door)
        elif door.name in NOT_PRESSED:
            lim.unmeasured(door_row(door), NOT_PRESSED[door.name])
        else:
            lim.unmeasured(door_row(door), LATER)
    await _market_doors(lim, market)


# ── 90-MU: the market's doors, on the run's own listing ─────────────────────────────────────────────────────────────────
MARKET_DOORS = ("createAgoraListing", "buyAgoraLaunch", "placeAgoraOrder")
AGORA_SHARES, AGORA_FLOAT, AGORA_IPO = 10, 5, Decimal("0.5")       # a launch buy of 3 is 1.5, one of 2 is 1
LISTING_DAY = Decimal("1000000")     # the lister's day cap: far above any listing fee (the probe's own, PROBE_CAP, may be the fee)
NOT_LISTED = re.compile(r"already listed|symbol taken|not approved|halted|launch allocation|not trading|tick|band", re.I)

# the doors behind a switch of the registry: read live, never turned on for a run
SWITCHED = {
    "purchaseWorkflowTemplate": ("WORKFLOW_TEMPLATES_ENABLED", {"template_id": "wft_mcp_tester_none"}),
    "POST /api/v1/flare-shop/purchase": ("FLARE_LOCAL_PURCHASE_ENABLED", {"tier": "mcp-tester-none"}),   # no tier: nothing sold
}
OFF_WORDS = re.compile(r"not enabled|disabled|switched off|is off\b|not available on this registry", re.I)

RAISED_FROM = "0.01"        # 91-OR: what the order the raise door presses on is posted at

NOT_PRESSED = {
    "purchaseContractTemplate": "buying a contract template needs a published one, and publishing (contract.template.publish) is "
                                "the platform's own right, which an owner cannot give an agent: no run can make a template to buy",
}


# the pipeline templates the row buys: no route takes one down, so they are made once per registry, with no author (the price
# goes back to the treasury), and every later run finds them again in their own category
TEMPLATE_KIND = "mcp-tester-limits"
TEMPLATE_PRICES = (2, 1)                                  # whole units (price_teg is an integer): 2 is beyond a limit of 1
# 90-MX: what the purchase at 1 changed, read through other doors than its answer (its own row; the door row is the limit's)
TEMPLATE_BOUGHT = "template bought: purchasePipelineTemplate"
LISTING_OPENED = "listing opened: adminAgoraApproveListing"   # 90-MX: the run's own listing, as anyone reads it once approved
BOUGHT_ROWS = (TEMPLATE_BOUGHT, LISTING_OPENED)
NOT_BOUGHT = "Template not purchased"                     # routers/agent_cicd.download_template's 402, before a purchase


async def _templates(lim: Limits) -> Tuple[Dict[int, str], str]:
    run = lim.run
    st, got = await _rest(run.bag, run.parse, "GET", "/api/v1/pipeline-templates", params={"category": TEMPLATE_KIND, "limit": 100})
    if st != 200 or not isinstance(got, dict):
        return {}, f"the registry's pipeline templates could not be read (HTTP {st}: {said(got)})"
    found = {int(t["price_teg"]): str(t["id"]) for t in reversed(got.get("templates") or [])
             if isinstance(t, dict) and t.get("category") == TEMPLATE_KIND and not t.get("author_did")
             and t.get("price_teg") in TEMPLATE_PRICES}
    for price in TEMPLATE_PRICES:
        if price in found:
            continue
        st, made = await _rest(run.bag, run.parse, "POST", "/api/v1/pipeline-templates", {
            "name": f"MCP tester: a template at {price}", "category": TEMPLATE_KIND, "price_teg": price,
            "description": "The MCP tester buys it under an owner's limit; its price goes back to the registry's treasury.",
            "template_config": {"stages": []}})
        if st != 200 or not isinstance(made, dict) or not made.get("template_id"):
            return {}, f"the template at {price} could not be made by the runner's administrator (HTTP {st}: {said(made)})"
        found[price] = str(made["template_id"])
    return found, ""


async def _template_door(lim: Limits, door: Door) -> None:
    """purchasePipelineTemplate: a template at 2 under a most-per-payment of 1 is refused in its words and moves nothing; one
    at 1 is bought, its price to the treasury (a template without an author is the registry's own)."""
    found, why = await _templates(lim)
    if why:
        lim.unmeasured(TEMPLATE_BOUGHT, why)
        return lim.unmeasured(door_row(door), why)
    price = Decimal(TEMPLATE_PRICES[1])
    seen: Dict[str, Any] = {}

    async def buy(amount):
        tid = found[int(amount)]
        if Decimal(amount) == price and "verdict" not in seen:     # the purchase that passes: what it is measured from
            seen["t0"], seen["gate"] = time.time(), await _download(lim, tid)
            seen["before"], seen["why"] = await keys._at_rest(lim, [lim.payer])
        answer = await lim.run.asked("purchasePipelineTemplate", {"template_id": tid, "buyer_did": lim.payer["did"]})
        if Decimal(amount) == price:
            seen.setdefault("verdict", answer[0])
        return answer
    await _door(lim, door, buy, beyond=Decimal(TEMPLATE_PRICES[0]), inside=price)
    await _template_bought(lim, found[TEMPLATE_PRICES[1]], price, seen)


async def _download(lim: Limits, tid: str) -> Tuple[bool, str]:
    """(the owner's download of the template took, what it answered): a paid template downloads only once one of the owner's
    agents bought it (routers/agent_cicd.download_template)."""
    took, answer, code = await _dev_call(lim, "downloadPipelineTemplate", {"template_id": tid})
    return took and bool(answer), f"HTTP {code}: {said(answer)}" if not took else ""


async def _template_bought(lim: Limits, tid: str, price: Decimal, seen: Dict[str, Any]) -> None:
    """90-MX: the purchase at `price` of a template without an author, read back: before it the owner's download was refused as
    not purchased; after it the payer is down the price once on the registry and the ledger, one TokensTransferred of the
    price goes from the payer to the treasury (the treasury branch takes no fee: services/agent_cicd_service._pay_for_template),
    the download takes; a second purchase answers 'already purchased' and moves nothing."""
    name, payer = TEMPLATE_BOUGHT, lim.payer
    if seen.get("verdict") != DONE:
        return lim.unmeasured(name, "the purchase at 1 was not taken under the limit (the door's own row says what it answered)")
    t0, before = seen["t0"], seen.get("before")
    if before is None:
        return lim.unmeasured(name, f"not judged: before the purchase {seen.get('why')}")
    took, said0 = seen["gate"]
    if took or NOT_BOUGHT not in said0:
        return lim.judged(name, t0, f"before the purchase the owner's download of the template was not refused as not purchased "
                                    f"({said0 or 'it took'})")
    why, read = await keys._moved(lim, [payer], before, moves={payer["did"]: -price}, legs=[keys.um.Leg(payer["did"], None, price)])
    if not read:
        return lim.unmeasured(name, f"bought; not judged, because this could not be read: {why}")
    if why is not None:
        return lim.judged(name, t0, f"bought at {_plain(price)}, and {why}")
    took, said1 = await _download(lim, tid)
    if not took:
        return lim.judged(name, t0, f"bought, and the owner's download of the template is still refused ({said1})")
    rest, why_rest = await keys._at_rest(lim, [payer])
    if rest is None:
        return lim.unmeasured(name, f"bought and read back; the second purchase not judged: {why_rest}")
    verdict, again, code = await lim.run.asked("purchasePipelineTemplate", {"template_id": tid, "buyer_did": payer["did"]})
    if verdict != DONE or "already purchased" not in _text(again).lower():
        return lim.judged(name, t0, f"a second purchase of the template bought did not answer 'already purchased' (HTTP {code}: "
                                    f"{said(again)})", code)
    why, read = await keys._moved(lim, [payer], rest, moves={}, wait=False)
    if not read:
        return lim.unmeasured(name, f"bought and read back; the second purchase not judged, because this could not be read: {why}")
    lim.judged(name, t0, None if why is None else f"a second purchase of the template bought moved: {why}")


async def _accept_door(lim: Limits, door: Door) -> None:
    """POST /api/v1/contracts/{id}/accept, the legacy accept: the amount was asked when the offer was made (createContract's
    row), and here only the receiver's part of the client's policy is asked (contracts._do_accept). The payer offers 1 to the
    run's other agent under a policy that names it; under one that names only the receiver of the other rows, the other
    agent's accept is refused in its words and takes nothing; under the first again it is accepted and takes the 1 into
    escrow. The contract is cancelled at the end, which gives the escrow back."""
    t0, name, run, payer, other = time.time(), door_row(door), lim.run, lim.payer, lim.other
    bond = await _bonded(lim, other, lim.owner)
    if bond:
        return lim.unmeasured(name, f"the run's other agent may not accept work: {bond}")
    names_other = {"counterparty_mode": "allowlist", "counterparty_allow": [other["did"]]}
    if await lim.policy(**names_other):
        return lim.unmeasured(name, "the owner's limit could not be written")
    verdict, made, code = await run.asked("createContract", {"title": f"MCP tester limits {run.tag}: the legacy accept",
                                                             "total_amount": "1", "provider_did": other["did"],
                                                             "agent_jwt": payer["agent_jwt"]})
    cid = str(made.get("id") or made.get("contract_id") or "")
    if verdict != DONE or not cid:
        return lim.unmeasured(name, f"the offer to the run's other agent could not be made (HTTP {code}: {said(made)})")

    async def accept() -> Tuple[int, Any]:
        return await _rest(run.bag, run.parse, "POST", f"/api/v1/contracts/{cid}/accept", {"upgrader_agent_did": other["did"]},
                           as_jwt=other["agent_jwt"])

    async def cancel() -> Tuple[bool, dict]:
        return await run.call("cancelContract", {"contract_id": cid, "reason": "MCP tester: the run's own contract",
                                                 "agent_jwt": payer["agent_jwt"]})
    cancelled = False
    try:
        if await lim.policy(counterparty_mode="allowlist", counterparty_allow=[lim.receiver["did"]]):
            return lim.unmeasured(name, "the owner's second limit could not be written")
        b0 = await lim.balance(payer)
        st, answer = await accept()
        b1 = await lim.balance(payer)
        role = ROLE_FIRST.search(_text(answer))
        if role:
            return lim.unmeasured(name, f"the run's other agent holds no {role.group(1)}: the role check refuses before the "
                                        "client's limit is asked")
        if st != 403 or "cannot commit units to this provider" not in _text(answer):
            return lim.judged(name, t0, f"the accept by an agent the client's limit does not name was not refused in its words "
                                        f"(HTTP {st}: {said(answer)})", str(st))
        if b0 is None or b1 != b0:
            return lim.judged(name, t0, f"the refusal moved the client {b0} -> {b1}")
        if await lim.policy(**names_other):
            return lim.unmeasured(name, "the owner's third limit could not be written")
        st, answer = await accept()
        b2 = await lim.balance(payer)
        if st != 200:
            return lim.judged(name, t0, f"the accept by the agent the client's limit names was refused (HTTP {st}: {said(answer)})",
                              str(st))
        if b2 is None or b0 - b2 != 1:
            return lim.judged(name, t0, f"the accept took {None if b2 is None else _plain(b0 - b2)} from the client, the offer is 1")
        cancelled, (_ok, gone) = True, await cancel()
        b3 = await lim.balance(payer)
        if b3 != b0:            # the product's promise: the client cancels while nothing is handed in, the escrow comes back
            return lim.judged(name, t0, f"the client's cancel gave back {None if b3 is None else _plain(b3 - b2)}, the escrow "
                                        f"was 1 ({said(gone)})")
        lim.judged(name, t0, None)
    finally:
        if not cancelled:
            await cancel()


# the passport: a buy on another registry's market, funded by a send from home that asks the gate (routers/exchange)
PASSPORT = "POST /api/v1/agora/passport/orders"
PASSPORT_SUM = Decimal("1.5")                 # at least this much is bought, so the funding send is above a limit of 1
BEFORE_SEND = re.compile(r"disabled|rejected the order relay|not carried|not a peer|unknown venue|venue", re.I)


def passport_pick(venues: List[Dict[str, Any]], own: set) -> Optional[Tuple[str, str, Decimal, int]]:
    """(venue, symbol, price, qty) of the cheapest buy of at least PASSPORT_SUM on a market of another registry that is no
    tour's or demo account's, at or under its best bid so it meets no seller; None when there is none. A venue whose
    symbols are all this registry's own is this registry (the tickers name it too)."""
    found = []
    for v in venues or []:
        ls = [x for x in (v.get("listings") or []) if isinstance(x, dict)] if isinstance(v, dict) else []
        if not ls or {str(x.get("symbol")) for x in ls} <= own:
            continue
        for x in ls:
            if x.get("status") not in (None, "trading") or MARKET_NEVER.search(f"{x.get('display_name') or ''} {x.get('symbol') or ''}"):
                continue
            ref = _dec(x.get("best_bid")) or _dec(x.get("last")) or _dec(x.get("ipo_price"))
            price = ref.quantize(Decimal("0.01"), rounding=ROUND_FLOOR) if ref is not None and ref > 0 else None
            ask = _dec(x.get("best_ask"))
            if price is None or price <= 0 or (ask is not None and price >= ask):
                continue
            qty = int((PASSPORT_SUM / price).to_integral_value(rounding=ROUND_CEILING))
            found.append((price * qty, str(v.get("venue")), str(x.get("symbol")), price, qty))
    if not found:
        return None
    _sum, venue, symbol, price, qty = min(found)
    return venue, symbol, price, qty


async def _passport_door(lim: Limits, door: Door) -> None:
    """The refusal only (90-MU): a passport buy has no cancel for its buyer, so a passed one could not be taken back. Under a
    most-per-payment of 1, a buy of at least 1.5 on another registry's market is refused by its funding send in the limit's
    words and moves nothing; the route cancels the venue's order, which waited unfunded. The row is judged on that refusal."""
    t0, name, run, payer = time.time(), door_row(door), lim.run, lim.payer
    st, tick = await _rest(run.bag, run.parse, "GET", "/api/v1/agora/federation-tickers")
    ok, own = await run.call("getAgoraListings", {})
    mine = {str(x.get("symbol")) for x in ((own.get("listings") if isinstance(own, dict) else None) or []) if isinstance(x, dict)}
    pick = passport_pick((tick or {}).get("venues") if st == 200 and isinstance(tick, dict) else [], mine) if ok else None
    venue, symbol, price, qty = pick or ("mcp-tester-none", "NONE", Decimal("1"), 2)
    if await lim.policy(max_per_tx=1):
        return lim.unmeasured(name, "the owner's limit could not be written")
    b0 = await lim.balance(payer)
    st, answer = await _rest(run.bag, run.parse, "POST", PASSPORT.split(" ", 1)[1], {"venue_registry": venue, "listing": symbol, "qty": qty,
                                                                    "price": _plain(price), "side": "buy"},
                             as_jwt=payer["agent_jwt"])
    b1 = await lim.balance(payer)
    words = _text(answer)
    if not st:
        return lim.unmeasured(name, f"the passport route could not be asked: {said(answer)}")
    if st == 503:
        return lim.unmeasured(name, f"switched off here (EXCHANGE_PASSPORT_ENABLED): {said(answer)}")
    role = ROLE_FIRST.search(words)
    if role:
        return lim.unmeasured(name, f"the run's agent holds no {role.group(1)}: the role check refuses before the owner's limit is asked")
    if pick is None:
        return lim.unmeasured(name, f"no market of another registry is listed here (federation tickers: HTTP {st}), so no buy "
                                    f"could be relayed; the route answered HTTP {st}: {said(answer)}")
    if st == 200:
        return lim.judged(name, t0, f"a buy of {_plain(price * qty)} on {venue}'s {symbol} under a most-per-payment of 1 was not "
                                    f"refused, and a passport buy cannot be taken back (HTTP 200: {said(answer)})", "200")
    if "per_tx_cap_exceeded" not in words:
        if st == 502 or BEFORE_SEND.search(words):
            return lim.unmeasured(name, f"the venue's side refused before the funding send asked the limit: {said(answer)}")
        return lim.judged(name, t0, f"a buy of {_plain(price * qty)} on {venue}'s {symbol} under a most-per-payment of 1 was not "
                                    f"refused in its words (HTTP {st}: {said(answer)})", str(st))
    if b0 is None or b1 != b0:
        return lim.judged(name, t0, f"the refusal moved the payer {b0} -> {b1}")
    lim.judged(name, t0, None)


async def _dev_call(lim: Limits, tool: str, args: Dict[str, Any]) -> Tuple[bool, dict, str]:
    """A developer's tool as the run's owner, for setup and clean-up: (took, the answer, the HTTP status)."""
    ok, body, code = await lim.run.rpc("theprotocol_" + tool, args, jwt=lim.owner["access_token"], timeout=60)
    answer = lim.run.parse(body) if isinstance(body, dict) else {}
    answer = answer if isinstance(answer, dict) else {}
    return bool(ok) and not answer.get("error"), answer, str(code)


async def _dev_asked(lim: Limits, tool: str, args: Dict[str, Any]) -> Tuple[str, dict, str]:
    """A developer's tool as the run's owner: (DONE, REFUSED or UNKNOWN, the answer, the HTTP status)."""
    ok, body, code = await lim.run.rpc("theprotocol_" + tool, args, jwt=lim.owner["access_token"], timeout=60)
    answer = lim.run.parse(body) if isinstance(body, dict) else {}
    answer = answer if isinstance(answer, dict) else {}
    return call_verdict(bool(ok), body, answer, code), answer, str(code)


async def _switched(lim: Limits, door: Door) -> None:
    """A door behind a registry's switch is pressed once with nothing to buy: switched off, the registry says so before it
    reads what is bought, and the row says "switched off here". Switched on, the run would need a seller of its own."""
    switch, args = SWITCHED[door.name]
    if door.how == ROUTE:
        st, answer = await _rest(lim.run.bag, lim.run.parse, "POST", door.name.split(" ", 1)[1],
                                 {**args, "buyer_agent_did": lim.payer["did"]}, as_jwt=lim.owner["access_token"])
        code = str(st)
    else:
        _verdict, answer, code = await lim.run.asked(door.name, {**args, "agent_jwt": lim.payer["agent_jwt"]})
    if code == "503" or OFF_WORDS.search(_text(answer)):
        return lim.unmeasured(door_row(door), f"switched off here ({switch}): {said(answer)}")
    lim.unmeasured(door_row(door), f"switched on here ({switch}), and the run has no seller of its own to buy from: {said(answer)}")


async def _limit_of(lim: Limits, who: dict, **limits: Any) -> Optional[str]:
    """The owner's limits on another agent of the run's (the lister): the day bounded far above the listing fee."""
    st, resp = await _rest(lim.run.bag, lim.run.parse, "PUT", f"/api/v1/agents/{who['did']}/authz",
                           {"spend_policy": {"max_per_day": float(LISTING_DAY), **limits}}, as_jwt=lim.owner["access_token"])
    return None if st == 200 else f"the owner's limit could not be written (HTTP {st}: {said(resp)})"


async def _lister_day(lim: Limits, who: dict, restore: Dict[str, Any]) -> Optional[Decimal]:
    """The lister's sum of the last 24 hours, as day_used reads the payer's: under its day cap, a send of one unit more is
    refused whatever was used, and the refusal names what was. Its limit is written again after."""
    try:
        if await _limit_of(lim, who):                     # the day cap alone: a most-per-payment would refuse first
            return None
        verdict, answer, _code = await lim.run.asked("transferUnits", {
            "agent_jwt": who["agent_jwt"], "recipient_did": lim.receiver["did"], "amount": str(LISTING_DAY + 1),
            "message": f"MCP tester limits {lim.run.tag}", "idempotency_key": lim.key()})
        found = _USED.search(_text(answer)) if verdict == REFUSED else None
        return _dec(found.group(1)) if found else None
    finally:
        await _limit_of(lim, who, **restore)


async def _fee_asked(lim: Limits, who: dict, press) -> Tuple[Optional[Decimal], str]:
    """What the door takes, as the gate itself names it: under a limit that asks a person above 0 the press waits as an ask
    in the owner's queue, and the ask names its sum; the ask is then denied. (the sum, '') or (None, why not)."""
    if await _limit_of(lim, who, require_approval_above=0):
        return None, "the owner's limit could not be written"
    b0 = await lim.balance(who)
    verdict, answer, code = await press()
    found = _APPROVAL.search(_text(answer))
    if verdict == DONE:
        b1 = await lim.balance(who)
        if b0 is not None and b1 == b0:
            return None, "MADE: this registry takes no listing fee, so the door asks no limit"
        return None, f"PASSED: under a limit that asks a person above 0 the door took its fee without asking (HTTP {code}: {said(answer)})"
    if not found:
        return None, f"the door did not wait for the owner, so its fee could not be read (HTTP {code}: {said(answer)})"
    st, queue = await _rest(lim.run.bag, lim.run.parse, "GET", "/api/v1/agents/authz/spend-approvals",
                            params={"status_filter": "pending"}, as_jwt=lim.owner["access_token"])
    ask = next((a for a in ((queue or {}).get("approvals") or []) if isinstance(a, dict) and str(a.get("id")) == found.group(1)), None)
    await _rest(lim.run.bag, lim.run.parse, "POST", f"/api/v1/agents/authz/spend-approvals/{found.group(1)}/deny", {},
                as_jwt=lim.owner["access_token"])
    fee = _dec((ask or {}).get("amount"))
    if fee is None or fee <= 0:
        return None, f"the ask {found.group(1)} names no sum (HTTP {st}: {said(ask or queue)})"
    return fee, ""


NOT_ITS_OWN = "funding_agent_did must be one of your own agents"     # services/exchange_service.create_listing


async def _listing_paid_by_another(lim: Limits, name: str, t0: float, args: Dict[str, Any]) -> Optional[str]:
    """90-MZ: the owner lists its organization naming the second owner's worker as the agent that pays the fee: refused for who
    asks (401 or 403 in the door's words), the worker's balance as it was, and no listing of that ticker. None where it held and
    the door goes on; "made" where the listing was made (the row is red, the ticker goes back for its delisting); "stop" else."""
    worker = lim.worker
    if not worker:
        lim.unmeasured(name, "no agent of a second owner was made, so whether the owner may have another's agent pay its listing "
                             "was not measured")
        return "stop"
    w0 = await lim.balance(worker)
    if w0 is None:
        lim.unmeasured(name, "the second owner's agent's balance could not be read before the listing named it to pay")
        return "stop"
    verdict, answer, code = await _dev_asked(lim, "createAgoraListing", {**args, "funding_agent_did": worker["did"]})
    if verdict == DONE:
        lim.judged(name, t0, f"the owner listed its organization with another owner's agent paying the fee (HTTP {code})", code)
        return "made"
    if verdict != REFUSED:
        lim.unmeasured(name, f"whether the owner may have another's agent pay was not measured: no refusal and no plain answer "
                             f"came back (HTTP {code})")
        return "stop"
    why = not_for_who(int(code) if str(code).isdigit() else None, _text(answer), MAY_NOT, NOT_ITS_OWN)
    if why:
        lim.judged(name, t0, why, code)
        return "stop"
    w1 = await lim.balance(worker)
    if w1 != w0:
        lim.judged(name, t0, f"the refused listing moved the other owner's agent {w0} -> {w1}", code)
        return "stop"
    ok, got = await lim.run.call("getAgoraListing", {"listing": args["symbol"]})
    if ok and isinstance(got, dict) and str(got.get("symbol") or "") == args["symbol"]:
        lim.judged(name, t0, f"the refused listing stands: getAgoraListing reads {args['symbol']} ({got.get('status')})", code)
        return "made"
    return None


async def _listing_door(lim: Limits, door: Door, org: str) -> Optional[str]:
    """createAgoraListing, paid by an agent of the run's owner made for it (the lister: the fee is far above the day cap the
    payer's later rows read under). The fee is read from the gate's own ask, never written into the batch; a limit of one
    cent less than the fee refuses the listing in the limit's words and moves nothing; a limit of the fee lets it through,
    and the lister pays exactly the fee. 90-MZ: first the owner names another owner's agent to pay it (_listing_paid_by_another).
    The listing's ticker, or None."""
    t0, name, run = time.time(), door_row(door), lim.run
    lister = await run.own.agent(lim.owner, "l")
    if lister.get("why"):
        lim.unmeasured(name, f"no agent of the run's own could be made to pay the listing fee: {lister['why']}")
        return None
    symbol = "M" + uuid.uuid4().hex[:5].upper()
    args = {"organization_id": org, "symbol": symbol, "total_shares": AGORA_SHARES, "ipo_float": AGORA_FLOAT,
            "ipo_price": _plain(AGORA_IPO), "funding_agent_did": lister["did"], "display_name": f"MCP tester {run.tag}"}
    press = lambda: _dev_asked(lim, "createAgoraListing", args)       # noqa: E731
    first = await _listing_paid_by_another(lim, name, t0, args)
    if first is not None:
        return symbol if first == "made" else None
    fee, why = await _fee_asked(lim, lister, press)
    if fee is None:
        if why.startswith("PASSED: "):
            lim.judged(name, t0, why[len("PASSED: "):])
            return symbol
        if why.startswith("MADE: "):
            lim.unmeasured(name, why[len("MADE: "):])
            return symbol
        lim.unmeasured(name, why)
        return None
    b = await lim.balance(lister)
    if b is None:
        lim.unmeasured(name, "the lister's balance could not be read before the listing")
        return None
    if b < fee and await _fund(run, lister["did"], fee - b):
        lim.unmeasured(name, f"the lister could not be funded with the listing fee of {_plain(fee)}")
        return None
    less = fee - Decimal("0.01")
    if await _limit_of(lim, lister, max_per_tx=float(less)):
        lim.unmeasured(name, "the owner's limit could not be written")
        return None
    under = {"max_per_tx": float(less)}
    c0 = await _lister_day(lim, lister, under)
    if c0 is None:
        lim.unmeasured(name, "the lister's sum of the day could not be read before the listing")
        return None
    b0 = await lim.balance(lister)
    verdict, answer, code = await press()
    b1 = await lim.balance(lister)
    if verdict != REFUSED or "per_tx_cap_exceeded" not in _text(answer):
        lim.judged(name, t0, f"the listing fee of {_plain(fee)} under a most-per-payment of {_plain(less)} was not refused in its "
                             f"words (HTTP {code}: {said(answer)})", code)
        return symbol if verdict == DONE else None
    if b0 is None or b1 != b0:
        lim.judged(name, t0, f"the refusal moved the lister {b0} -> {b1}")
        return None
    if await _lister_day(lim, lister, under) != c0:
        lim.judged(name, t0, "the refusal changed the lister's sum of the day")
        return None
    if await _limit_of(lim, lister, max_per_tx=float(fee)):
        lim.unmeasured(name, "the owner's second limit could not be written")
        return None
    verdict, answer, code = await press()
    b2 = await lim.balance(lister)
    if verdict != DONE:
        lim.judged(name, t0, f"the listing fee of {_plain(fee)} under a most-per-payment of {_plain(fee)} was refused (HTTP {code}: "
                             f"{said(answer)})", code)
        return None
    if b2 is None or b0 - b2 != fee:
        lim.judged(name, t0, f"the listing took {None if b2 is None else _plain(b0 - b2)} from the lister, its fee is {_plain(fee)}")
        return symbol
    c2 = await _lister_day(lim, lister, {"max_per_tx": float(fee)})
    if c2 is None or c2 - c0 != fee:
        lim.judged(name, t0, f"the listing fee of {_plain(fee)} took the lister's sum of the day {c0} -> {c2}, not up by exactly "
                             "that once")
        return symbol
    lim.judged(name, t0, None)
    return symbol


async def _market_doors(lim: Limits, doors: Dict[str, Door]) -> None:
    """90-MU: the run's own organization lists itself (createAgoraListing), an administrator opens the listing, the payer buys
    at its launch (buyAgoraLaunch: 3 at 0.5 is 1.5, 2 is 1) and puts a buy in its empty book (placeAgoraOrder, at the
    lowest price its band takes, cancelled at once): nobody else's units or points are met. Then the listing is delisted
    (an administrator's act; the fee is not given back) and the organization deleted."""
    run, name = lim.run, {n: door_row(d) for n, d in doors.items()}
    ok, made, code = await _dev_call(lim, "createOrganization", {"name": f"mcp-fixture-agora-{run.tag}",
                                                                 "description": "The MCP tester's organization: delisted and deleted after its run."})
    org = str(made.get("id") or "") if ok else ""
    if not org:
        for n in doors:
            lim.unmeasured(name[n], f"no organization of the run's own could be made (HTTP {code}: {said(made)})")
        lim.unmeasured(LISTING_OPENED, f"no organization of the run's own could be made (HTTP {code}: {said(made)})")
        return
    symbol = None
    try:
        symbol = await _listing_door(lim, doors["createAgoraListing"], org)
        later = [n for n in ("buyAgoraLaunch", "placeAgoraOrder") if n in doors]
        if not symbol:
            for n in later:
                lim.unmeasured(name[n], "the run's own listing could not be made, and these doors meet only the run's own listing")
            lim.unmeasured(LISTING_OPENED, "the run's own listing could not be made, and only the run's own listing is approved")
            return
        t0 = time.time()
        ok, opened, code = await _admin(lim, "adminAgoraApproveListing", {"listing_ref": symbol})
        if not ok:
            for n in later:
                lim.unmeasured(name[n], f"the run's own listing could not be opened (HTTP {code}: {said(opened)})")
            lim.unmeasured(LISTING_OPENED, f"the run's own listing could not be opened (HTTP {code}: {said(opened)})")
            return
        ok, got = await run.call("getAgoraListing", {"listing": symbol})
        lim.judged(LISTING_OPENED, t0, _opened_problem(got if ok and isinstance(got, dict) else None, symbol))
        if "buyAgoraLaunch" in doors:
            async def launch(amount):
                return await run.asked("buyAgoraLaunch", {"listing": symbol, "qty": int(amount / AGORA_IPO),
                                                          "agent_jwt": lim.payer["agent_jwt"]})
            await _door(lim, doors["buyAgoraLaunch"], launch, before_gate=NOT_LISTED)
        if "placeAgoraOrder" in doors:
            await _order_door(lim, doors["placeAgoraOrder"], symbol)
    finally:
        if symbol:
            ok, gone, code = await _admin(lim, "adminAgoraDelistListing", {"listing_ref": symbol})
            if not ok:
                _left_behind(lim, f"the run's own listing {symbol} was not delisted (HTTP {code}: {said(gone)})")
        ok, gone, code = await _dev_call(lim, "deleteOrganization", {"org_id": org})
        if not ok:
            _left_behind(lim, f"the run's own organization {org} was not deleted (HTTP {code}: {said(gone)})")


def _opened_problem(got: Optional[Dict[str, Any]], symbol: str) -> Optional[str]:
    """What getAgoraListing gets wrong about the run's own listing just approved, or None (services/exchange_service.approve_listing
    sets approved and the status trading)."""
    if got is None or str(got.get("symbol")) != symbol:
        return f"getAgoraListing does not read the run's own listing {symbol} after its approval ({said(got) if got else 'unread'})"
    if got.get("approved") is not True or got.get("status") != "trading":
        return f"the listing reads approved={got.get('approved')!r} status={got.get('status')!r} after its approval, not true and trading"
    return None


def _left_behind(lim: Limits, line: str) -> None:
    """What the run could not take away: a line in the run's closing summary (Throwaways._say: bag.throwaway_balances and
    a warning in the log), never a red row."""
    say = getattr(lim.run.own, "_say", None)
    if callable(say):
        say(line)


async def _order_door(lim: Limits, door: Door, symbol: str) -> None:
    """A limit buy in the run's own empty book, at the lowest price its band takes, in whole shares: one share more than a
    most-per-payment of 1 holds is refused, the shares it holds wait in the book and are cancelled at once."""
    run, name = lim.run, door_row(door)
    ok, got = await run.call("getAgoraListing", {"listing": symbol})
    mine = got if ok and isinstance(got, dict) and str(got.get("symbol")) == symbol else None
    price = _bottom(mine) if mine else None
    if price is None or price > 1:
        return lim.unmeasured(name, f"the run's own listing {symbol} gives no price at or under 1 that waits in its book "
                                    f"({said(mine) if mine else 'it is not listed'})")
    inside = int(Decimal(1) / price)
    placed: List[str] = []
    asked: Dict[str, int] = {}               # order id -> the shares the run asked for

    async def buy(amount):
        qty = int(amount / price)
        verdict, answer, code = await run.asked("placeAgoraOrder", {"listing": symbol, "side": "buy", "order_type": "limit",
                                                                    "qty": qty, "price": _plain(price),
                                                                    "client_order_id": f"mt-mu-{run.tag}-{len(placed)}",
                                                                    "agent_jwt": lim.payer["agent_jwt"]})
        placed.append(str(answer.get("order_id") or ""))
        asked[placed[-1]] = qty
        return verdict, answer, code

    async def unbuy(answer):
        if not answer.get("order_id"):
            return
        before = await lim.balance(lim.payer)
        await run.call("cancelAgoraOrder", {"order_id": answer["order_id"], "agent_jwt": lim.payer["agent_jwt"]})
        # a cancelled buy's deposit comes back from the settlement worker after the cancel answers (services/exchange_service
        # .cancel_order), so the next row would see it land: wait for it as the market's own row does
        held, now, waited = price * asked.get(str(answer["order_id"]), 0) or None, before, 0.0
        while held and before is not None and (now is None or now < before + held) and waited < MARKET_ROUND_S:
            await asyncio.sleep(MARKET_STEP_S)
            waited += MARKET_STEP_S
            now = await lim.balance(lim.payer)
        if held and before is not None and (now is None or now < before + held):
            _left_behind(lim, f"the deposit of the run's own cancelled buy {answer['order_id']} was not back after "
                              f"{int(MARKET_ROUND_S)} s ({_plain(held)} held)")

    await _door(lim, door, buy, unbuy, beyond=price * (inside + 1), inside=price * inside, before_gate=NOT_LISTED)


# ── a permit (point 1): the payer's owner issues it, the payer presents it with the payment (capability_token) ──────────
PERMIT_ACT = "teg.transfer"          # what transferUnits asks of a permit (require_agent_permission on /teg/transfer)
PERMIT_END_S = 60                    # the shortest life a permit takes; the end row waits it out


async def _permit(lim: Limits, *, caveats: Optional[Dict[str, Any]] = None, ttl: int = 600, **more: Any) -> Tuple[Optional[dict], str]:
    body = {"caveats": {"permissions": [PERMIT_ACT], **(caveats or {})}, "ttl_seconds": ttl, **more}
    st, resp = await _rest(lim.run.bag, lim.run.parse, "POST", f"/api/v1/agents/{lim.payer['did']}/capabilities/issue-as-owner",
                           body, as_jwt=lim.owner["access_token"])
    if st == 200 and isinstance(resp, dict) and str(resp.get("token") or "").startswith("att_") and resp.get("id") is not None:
        return resp, ""
    return None, f"the owner could not issue a permit (HTTP {st}: {said(resp)})"


async def _permits_seen(lim: Limits) -> Dict[Any, dict]:
    st, resp = await _rest(lim.run.bag, lim.run.parse, "GET", f"/api/v1/agents/{lim.payer['did']}/capabilities", None,
                           as_jwt=lim.owner["access_token"])
    return {r.get("id"): r for r in (resp.get("tokens") or [])} if st == 200 and isinstance(resp, dict) else {}


async def _with(lim: Limits, permit: dict, amount: Decimal, to: Optional[dict] = None, tool: str = "transferUnits"):
    args: Dict[str, Any] = {"agent_jwt": lim.payer["agent_jwt"], "amount": str(amount), "capability_token": permit["token"]}
    if tool == "transferUnits":
        args.update({"recipient_did": (to or lim.receiver)["did"], "message": f"MCP tester permit {lim.run.tag}",
                     "idempotency_key": lim.key()})
    else:
        args["purpose"] = f"MCP tester permit {lim.run.tag}: back to the treasury"
    return await lim.run.asked(tool, args)


async def _permit_row(lim: Limits, name: str, permit: Optional[dict], why: str, first: Optional[Tuple[Decimal, Optional[dict], str]],
                      second: Tuple[Decimal, Optional[dict], str], words: Tuple[str, ...]) -> bool:
    """Under the permit `first` passes (when given) and `second` is refused in one of `words`, moving nothing. True when green."""
    t0 = time.time()
    if permit is None:
        lim.unmeasured(name, why)
        return False
    if first is not None:
        verdict, answer, code = await _with(lim, permit, first[0], first[1], first[2])
        if verdict != DONE:
            lim.unmeasured(name, f"the payment the permit allows was not made (HTTP {code}: {said(answer)})")
            return False
    amount, to, tool = second
    b0 = await lim.balances(to)
    verdict, answer, code = await _with(lim, permit, amount, to, tool)
    b1 = await lim.balances(to)
    if verdict != REFUSED:
        lim.judged(name, t0, f"a payment beyond the permit was {'made' if verdict == DONE else 'not plainly answered'} "
                             f"(HTTP {code}: {said(answer)})", code)
        return False
    if not any(w in _text(answer) for w in words):
        lim.judged(name, t0, f"a payment beyond the permit was refused, but not in its words ({' or '.join(words)}): {said(answer)}", code)
        return False
    if b0 is None or b1 != b0:
        lim.judged(name, t0, f"the refusal moved the balances {b0} -> {b1}", code)
        return False
    lim.judged(name, t0, None, code)
    return True


async def _permits(lim: Limits) -> None:
    run = lim.run
    st, resp = await _rest(run.bag, run.parse, "PUT", f"/api/v1/agents/{lim.payer['did']}/authz", {"delegate_enabled": True},
                           as_jwt=lim.owner["access_token"])
    if st != 200:
        for row in ("permit budget", "permit uses", "permit receivers", "permit acts", "permit end", "seen: a permit's budget and uses"):
            lim.unmeasured(row, f"the owner could not let the agent issue permits (HTTP {st}: {said(resp)})")
        return
    issued: List[dict] = []
    budget, why = await _permit(lim, budget_total=1)
    budget and issued.append(budget)
    budget_ok = await _permit_row(lim, "permit budget", budget, why, (Decimal("0.6"), None, "transferUnits"),
                                  (Decimal("0.6"), None, "transferUnits"), ("budget or uses exhausted", "budget_exhausted"))
    uses, why = await _permit(lim, max_uses=1)
    uses and issued.append(uses)
    uses_ok = await _permit_row(lim, "permit uses", uses, why, (Decimal("0.1"), None, "transferUnits"),
                                (Decimal("0.1"), None, "transferUnits"),
                                # the last use marks the permit 'exhausted' (agent_delegation.debit_permit), read before its uses
                                ("status_exhausted", "uses_exhausted", "budget or uses exhausted"))
    named, why = await _permit(lim, caveats={"counterparty_allow": [lim.receiver["did"]]})
    named and issued.append(named)
    await _permit_row(lim, "permit receivers", named, why, (Decimal("0.1"), None, "transferUnits"),
                      (Decimal("0.1"), lim.other, "transferUnits"), ("counterparty_allow",))
    acts, why = await _permit(lim)
    acts and issued.append(acts)
    await _permit_row(lim, "permit acts", acts, why, (Decimal("0.1"), None, "transferUnits"),
                      (Decimal("0.1"), None, "tegSystemTransfer"), ("does not carry", "Capability token rejected", "lacks"))
    short, why = await _permit(lim, ttl=PERMIT_END_S)
    short and issued.append(short)
    if short is not None:
        verdict, answer, code = await _with(lim, short, Decimal("0.1"))
        if verdict == DONE:
            await asyncio.sleep(PERMIT_END_S + 5)
            await _permit_row(lim, "permit end", short, "", None, (Decimal("0.1"), None, "transferUnits"), ("expired",))
        else:
            lim.unmeasured("permit end", f"the payment the permit allows was not made (HTTP {code}: {said(answer)})")
    else:
        lim.unmeasured("permit end", why)
    # what the owner sees of the two permits that were used, beside what the run paid under them
    t0 = time.time()
    if not (budget_ok and uses_ok):
        lim.unmeasured("seen: a permit's budget and uses", "the budget or the uses row did not come out right, so there is "
                                                           "no known figure to hold the owner's list against")
    else:
        seen = await _permits_seen(lim)
        b, u = seen.get(budget["id"]) or {}, seen.get(uses["id"]) or {}
        wrong = []
        if _dec(b.get("budget_remaining")) != Decimal("0.4"):
            wrong.append(f"the budget permit shows {b.get('budget_remaining')!r} left, the run paid 0.6 of 1")
        if u.get("uses_left") != 0:
            wrong.append(f"the uses permit shows {u.get('uses_left')!r} uses left, the run used its one")
        lim.judged("seen: a permit's budget and uses", t0, "; ".join(wrong) or None)
    for pm in issued:
        await _rest(run.bag, run.parse, "DELETE", f"/api/v1/agents/{lim.payer['did']}/capabilities/{pm['id']}", None,
                    as_jwt=lim.owner["access_token"])


async def _helper_of_a_helper(lim: Limits) -> None:
    """The payer's owner issues a permit with a budget of 1 to a helper, and the helper derives one with a budget of 1 for a
    second helper (each pays from its own account). The helper then pays 0.6 under the parent; the second helper pays 0.3
    under the child, and 0.3 again is refused: the child alone has 0.7 left, its parent 0.1, and the parent binds."""
    name, run, t0 = "helper of a helper", lim.run, time.time()
    h, h2 = await run.own.agent(lim.owner, "h"), await run.own.agent(lim.owner, "h2")
    bad = h.get("why") or h2.get("why") or await _fund(run, h["did"], Decimal("2")) or await _fund(run, h2["did"], Decimal("2"))
    if bad:
        return lim.unmeasured(name, f"no helpers of the run's own: {bad}")
    root, why = await _permit(lim, budget_total=1, holder_agent_did=h["did"])
    if root is None:
        return lim.unmeasured(name, why)
    try:
        st, child = await _rest(run.bag, run.parse, "POST", f"/api/v1/agents/capabilities/{root['id']}/attenuate",
                                {"holder_agent_did": h2["did"], "caveats": {"permissions": [PERMIT_ACT]}, "budget_total": 1,
                                 "ttl_seconds": 600}, as_jwt=h["agent_jwt"])
        if st != 200 or not str((child or {}).get("token") or "").startswith("att_"):
            return lim.unmeasured(name, f"the helper could not derive a permit (HTTP {st}: {said(child)})")

        async def pay(who, token, amount):
            return await run.asked("transferUnits", {"agent_jwt": who["agent_jwt"], "recipient_did": lim.receiver["did"],
                                                     "amount": str(amount), "capability_token": token,
                                                     "message": f"MCP tester permit {run.tag}", "idempotency_key": lim.key()})
        for who, token, amount, whose in ((h, root["token"], Decimal("0.6"), "the helper's under the parent"),
                                          (h2, child["token"], Decimal("0.3"), "the second helper's under the child")):
            verdict, answer, code = await pay(who, token, amount)
            if verdict != DONE:
                return lim.unmeasured(name, f"{whose} payment inside the budget was not made (HTTP {code}: {said(answer)})")
        b0 = (await lim.balance(h2), await lim.balance(lim.receiver))
        verdict, answer, code = await pay(h2, child["token"], Decimal("0.3"))
        b1 = (await lim.balance(h2), await lim.balance(lim.receiver))
        if verdict != REFUSED:
            return lim.judged(name, t0, f"a payment beyond the parent's budget, by the helper's helper, was "
                                        f"{'made' if verdict == DONE else 'not plainly answered'} (HTTP {code}: {said(answer)})", code)
        if not any(w in _text(answer) for w in ("budget or uses exhausted", "budget_exhausted")):
            return lim.judged(name, t0, f"the helper's helper was refused, but not for the budget: {said(answer)}", code)
        if None in b0 or b1 != b0:
            return lim.judged(name, t0, f"the refusal moved the balances {b0} -> {b1}", code)
        lim.judged(name, t0, None, code)
    finally:
        await _rest(run.bag, run.parse, "DELETE", f"/api/v1/agents/{lim.payer['did']}/capabilities/{root['id']}", None,
                    as_jwt=lim.owner["access_token"])


# ── an organization's ceiling (point 1) ──────────────────────────────────────────────────────────────────────────────────
async def _org_ceiling(lim: Limits) -> None:
    """The payer joins an organization of the run's owner whose ceiling is 1: a payment of 1.5 is refused in the ceiling's
    words and counts nothing, one of 1 passes and counts once. The organization is deleted after (its assignments go with it)."""
    name, run, tok = "organization ceiling", lim.run, lim.owner["access_token"]

    async def dev(tool: str, args: Dict[str, Any]) -> Tuple[bool, dict, str]:
        ok, body, code = await run.rpc("theprotocol_" + tool, args, jwt=tok, timeout=60)
        answer = run.parse(body) if isinstance(body, dict) else {}
        answer = answer if isinstance(answer, dict) else {}
        return bool(ok) and not answer.get("error"), answer, str(code)

    ok, made, code = await dev("createOrganization", {"name": f"mcp-fixture-limits-{run.tag}",
                                                      "description": "The MCP tester's organization: deleted after its run."})
    org = str(made.get("id") or "") if ok else ""
    if not org:
        return lim.unmeasured(name, f"no organization of the run's own could be made (HTTP {code}: {said(made)})")
    try:
        ok, answer, code = await dev("assignAgentToOrg", {"org_id": org, "agent_did": lim.payer["did"]})
        if not ok:
            return lim.unmeasured(name, f"the paying agent could not join the organization (HTTP {code}: {said(answer)})")
        st, resp = await _rest(run.bag, run.parse, "PUT", f"/api/v1/organizations/{org}/settings", {"org_spend_ceiling_avt": 1},
                               as_jwt=tok)
        if st != 200:
            return lim.unmeasured(name, f"the organization's ceiling could not be written (HTTP {st}: {said(resp)})")
        await _within_and_beyond(lim, name, {}, Decimal("1.5"), Decimal("1"), ("Org spend ceiling exceeded",))
    finally:
        await dev("deleteOrganization", {"org_id": org})


# the rows this batch leaves unmeasured on purpose, each with its own reason
def _home(did: str) -> str:
    """Everything of a DID before its last part: did:theprotocol:<registry host>."""
    return did.rsplit(":", 1)[0]


async def _elsewhere(lim: Limits) -> Optional[str]:
    """90-MU: a live agent of another registry that this one knows (the cards it mirrors from its peers, as discoverAgents lists
    them), never a guided tour's or a demo account's. A refusal moves nothing, so it is only ever named as a receiver."""
    mine = _home(lim.payer["did"])
    for offset in range(0, 500, 50):
        ok, got = await lim.run.call("discoverAgents", {"limit": 50, "offset": offset})
        agents = got.get("agents") if ok and isinstance(got, dict) else None
        if not isinstance(agents, list) or not agents:
            return None
        for a in agents:
            did = str((a or {}).get("did") or (a or {}).get("agent_did") or "") if isinstance(a, dict) else ""
            if did.startswith("did:") and _home(did) != mine and not MARKET_NEVER.search(json.dumps(a, default=str)):
                return did
    return None


ACROSS = "tegCrossRegistryTransferDirect"
ACROSS_LEAST = Decimal("0.01")    # the smallest amount the ledger moves: if the gate ever let it through, it went to a stranger


async def _registry_only(lim: Limits) -> None:
    """90-MU: "this registry only" asked where a receiver of another registry is paid (the cross-registry door, which tells the
    gate so), with a live agent of another registry as the receiver; 89-MT14 named an invented DID at the local door, which
    the ledger refused before the owner's limit was asked. The refused payment is the ledger's least, 0.01: were the limit
    not kept, that much would go to an agent the run cannot ask to give it back, and the row says so. The payment inside the
    limit goes to the run's own receiver, on this registry."""
    there = await _elsewhere(lim)
    if not there:
        return lim.unmeasured("this registry only", "no agent of another registry is known here (discoverAgents lists none)")
    await _within_and_beyond(lim, "this registry only", {"counterparty_mode": "same_registry"}, ACROSS_LEAST, Decimal("0.3"),
                             ("counterparty_off_registry",), beyond_did=there, before_gate_unmeasured=True, beyond_door=ACROSS)


NOT_YET: Dict[str, str] = {}       # 90-MV point 2: whatMayIDo shows the day's sum (earned_ad_v0690_may), so no row waits here


# ── a mandate's limit ──────────────────────────────────────────────────────────────────────────────────────────────
MANDATE_ACT = "contracts.engage"           # the act a walletless hand binds its principal to (routers/contracts_v2.create)
MANDATE_CAP = Decimal("1")
OVER_MANDATE = "over_mandate_max_per_tx"
OFF_SWITCH = re.compile(r"\(([A-Z][A-Z0-9_]{3,})\)")     # a refusal that names its switch, as spawn's does


async def _mandate(lim: Limits) -> None:
    """A mandate's limits bind only where LIABILITY_MODE is enforce (services/liability.check_liability_gate); in shadow the
    gate writes a log line and refuses nothing, and off it is not there. The registry says its mode to the owner
    (GET /liability/delegatable, 404 when off), so the reason a row is not measured is the registry's own word."""
    name = "mandate"
    st, resp = await _rest(lim.run.bag, lim.run.parse, "GET", "/api/v1/liability/delegatable", as_jwt=lim.owner["access_token"])
    if st == 404:
        return lim.unmeasured(name, "this registry issues no mandates (LIABILITY_MODE off: /liability/delegatable answers 404)")
    mode = str(resp.get("mode") or "") if st == 200 and isinstance(resp, dict) else ""
    if not mode:
        return lim.unmeasured(name, f"the registry's liability mode could not be read (HTTP {st}: {said(resp)})")
    if mode != "enforce":
        return lim.unmeasured(name, f"a mandate's limits bind only where LIABILITY_MODE is enforce; this registry runs {mode}: "
                                    "the gate writes a log line and refuses nothing")
    await _mandate_by_hand(lim, name)


def _totp(secret: str, at: Optional[float] = None) -> str:
    """The owner's authenticator: RFC 6238 as pyotp.TOTP makes it (SHA-1, 6 digits, 30 s), from the base32 secret."""
    import base64
    import hashlib
    import hmac
    import struct
    key = base64.b32decode(secret.upper() + "=" * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack(">Q", int((time.time() if at is None else at) // 30)), hashlib.sha1).digest()
    off = digest[-1] & 0x0F
    return f"{(struct.unpack('>I', digest[off:off + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


async def _mandate_by_hand(lim: Limits, name: str) -> None:
    """90-MU point 4, where LIABILITY_MODE is enforce: a mandate binds the PRINCIPAL, and a walletless hand that offers a
    contract binds its principal, so the contract door asks the principal's mandate with the hand as the acting one
    (routers/contracts_v2: check_liability_gate(principal, contracts.engage, acting_hand_did=hand)). A second owner of the
    run (its own, so a re-keyed authenticator touches no other row) makes a principal with no spend policy of its own, lets
    it delegate, and the principal spawns a hand. The owner's authenticator (setup2FA) signs a mandate of at most 1 for the
    principal. The hand offers 1.5 (refused in the mandate's own words) and 1 (passes under the same mandate, booked to the
    principal). Its offers are cancelled, the mandate revoked, the hand removed."""
    t0, run = time.time(), lim.run
    owner = await run.own.developer("limits-mandate")
    principal = await run.own.agent(owner, "m") if owner.get("access_token") and not owner.get("why") else {}
    if not principal.get("agent_jwt"):
        return lim.unmeasured(name, f"no principal of the run's own could be made ({owner.get('why') or principal.get('why')})")
    tok = owner["access_token"]

    async def rest(method: str, path: str, body: Any = None, as_jwt: Optional[str] = None) -> Tuple[int, Any]:
        return await _rest(run.bag, run.parse, method, path, body, as_jwt=as_jwt or tok)

    st, said_ = await rest("PUT", f"/api/v1/agents/{principal['did']}/authz", {"delegate_enabled": True})
    if st != 200:
        return lim.unmeasured(name, f"the owner could not let its principal delegate (HTTP {st}: {said(said_)})")
    st, born = await rest("POST", "/api/v1/agents/spawn", {"name": f"mcp-tester-hand-{run.tag}", "permissions": [MANDATE_ACT],
                                                            "ttl_seconds": 3600}, as_jwt=principal["agent_jwt"])
    if st != 200 or not isinstance(born, dict) or not born.get("birth_token") or not born.get("child_did"):
        switch = OFF_SWITCH.search(_text(born))       # never said whole on a 200: the answer carries the hand's secret
        return lim.unmeasured(name, (f"switched off here ({switch.group(1)}): " if switch and st in (403, 503) else
                                     "the principal could not spawn a walletless hand: ") + (said(born) if st != 200 else
                                                                                           "its answer named no hand"))
    hand, birth = str(born["child_did"]), str(born["birth_token"])
    ok, minted = await run.call("getAgentToken", {"client_id": born.get("client_id"), "client_secret": born.get("client_secret")})
    hand_jwt = str(minted.get("access_token") or "") if ok else ""
    born = {}                                          # the secret is not kept past this point
    mid, offers = "", []
    try:
        if not hand_jwt:
            return lim.unmeasured(name, "the hand's token could not be had (getAgentToken)")
        st, setup = await rest("POST", "/api/v1/auth/2fa/setup", {"password": owner.get("password") or ""})
        secret = str(setup.get("secret_raw") or "") if st == 200 and isinstance(setup, dict) else ""
        setup = {}
        if not secret:
            return lim.unmeasured(name, f"the owner's authenticator could not be set up (HTTP {st})")
        st, made = await rest("POST", "/api/v1/liability/mandates", {
            "agent_did": principal["did"], "scope": [MANDATE_ACT], "limits": {"max_per_tx": float(MANDATE_CAP)},
            "expires_in_days": 1, "totp_code": _totp(secret)})
        mid = str(made.get("id") or "") if st in (200, 201) and isinstance(made, dict) else ""
        if not mid:
            return lim.unmeasured(name, f"the owner could not sign a mandate for its principal (HTTP {st}: {said(made)})")

        async def offer(amount: Decimal) -> Tuple[str, dict, str]:
            verdict, answer, code = await run.asked("createContract", {
                "title": f"MCP tester limits {run.tag}: a hand's offer", "total_amount": _plain(amount),
                "agent_jwt": hand_jwt, "capability_token": birth})
            if verdict == DONE and (answer.get("id") or answer.get("contract_id")):
                offers.append(str(answer.get("id") or answer.get("contract_id")))
            return verdict, answer, code

        def booked_to(answer: dict) -> str:
            parties = answer.get("parties") if isinstance(answer.get("parties"), dict) else {}
            payer = parties.get("payer") if isinstance(parties.get("payer"), dict) else {}
            return str(answer.get("client_did") or payer.get("did") or "")

        verdict, answer, code = await offer(MANDATE_CAP + Decimal("0.5"))
        if verdict == DONE and booked_to(answer) == hand:
            return lim.unmeasured(name, "the hand acted as itself, so its principal's mandate was not asked (a walletless hand "
                                        "needs SPAWN_WALLET_ANCHOR_MODE on and AGENT_RBAC_MODE with AGENT_DELEGATION_MODE at "
                                        "shadow or enforce)")
        if verdict == DONE:
            return lim.judged(name, t0, f"the hand's offer of 1.5 under its principal's mandate of at most 1 was not refused "
                                        f"(HTTP {code}: {said(answer)})", code)
        if f"{OVER_MANDATE}:" not in _text(answer):
            switch = OFF_SWITCH.search(_text(answer))
            if code == "503" and switch:
                return lim.unmeasured(name, f"switched off here ({switch.group(1)}): {said(answer)}")
            return lim.judged(name, t0, f"the hand's offer of 1.5 was refused, but not in the mandate's words ({OVER_MANDATE}) "
                                        f"(HTTP {code}: {said(answer)})", code)
        verdict, answer, code = await offer(MANDATE_CAP)
        if verdict != DONE:
            if "presence" in _text(answer).lower():
                return lim.unmeasured(name, f"the offer of 1 asks the owner's presence on this registry "
                                            f"(LIABILITY_PRESENCE_THRESHOLD_AVT), which no tool sends: {said(answer)}")
            return lim.judged(name, t0, f"the hand's offer of 1 under the same mandate of at most 1 was refused (HTTP {code}: "
                                        f"{said(answer)})", code)
        if booked_to(answer) != principal["did"]:
            return lim.judged(name, t0, f"the hand's offer of 1 was booked to {booked_to(answer) or 'nobody named'}, not to its "
                                        "principal")
        lim.judged(name, t0, None)
    finally:
        for cid in offers:
            ok, gone = await run.call("cancelContract", {"contract_id": cid, "reason": "MCP tester: the run's own offer",
                                                         "agent_jwt": principal["agent_jwt"]})
            if not ok:
                _left_behind(lim, f"the hand's offer {cid} was not cancelled ({said(gone)})")
        if mid:
            st, gone = await rest("POST", f"/api/v1/liability/mandates/{mid}/revoke", {"reason": "MCP tester: the run's own"})
            if st != 200:
                _left_behind(lim, f"the mandate {mid} was not revoked (HTTP {st}: {said(gone)})")
        st, gone = await rest("DELETE", f"/api/v1/developers/me/agents/{hand}")
        if st not in (200, 204):
            _left_behind(lim, f"the hand {hand} was not removed (HTTP {st}: {said(gone)})")


# ── a stop between a promise and its payment (point 4) ──────────────────────────────────────────────────────────────────
STOP_REASON = "MCP tester (89-MT14): a stop between a promise and its payment, lifted again at once"
STOP_FUND = Decimal("3")


async def _admin(lim: Limits, tool: str, args: Dict[str, Any]) -> Tuple[bool, dict, str]:
    ok, body, code = await lim.run.bag.rpc_admin("theprotocol_" + tool, args, jwt=lim.run.bag.developer_jwt, timeout=30)
    answer = lim.run.parse(body) if isinstance(body, dict) else {}
    answer = answer if isinstance(answer, dict) else {}
    return bool(ok) and not answer.get("error"), answer, str(code)


async def _stopped(lim: Limits, name: str, promise, press, held, undo) -> None:
    """The stopper makes a promise (`promise()`: what was made, or why not), is suspended by an admin, the step that would pay
    it is pressed (`press(made)`: refused, or the verdict), the stop is lifted. Judged: the step refused, no unit moved for
    the stopper or the worker, the promise still as it was (`held(made)`: None, or what is wrong). `undo(made)` gives the
    promise up afterwards and says whether what it held came back."""
    t0 = time.time()
    s, worker = lim.stopper, lim.receiver
    a0 = await lim.balance(s)
    made = await promise()
    if isinstance(made, str):
        return lim.unmeasured(name, made)
    given_up: List[bool] = []
    try:
        lifted = None
        b0 = (await lim.balance(s), await lim.balance(worker))
        if None in b0:
            return lim.unmeasured(name, "a balance could not be read before the stop")
        ok, answer, code = await _admin(lim, "suspendAgent", {"agent_did": s["did"], "reason": STOP_REASON})
        if not ok:
            return lim.unmeasured(name, f"the agent could not be stopped (suspendAgent HTTP {code}: {said(answer)})")
        try:
            refused, answer, code = await press(made)
        finally:
            ok, lift, lcode = await _admin(lim, "reinstateAgentEnforcement", {"agent_did": s["did"], "reason": STOP_REASON})
            lifted = None if ok else f"the stop could not be lifted (HTTP {lcode}: {said(lift)})"
        b1 = (await lim.balance(s), await lim.balance(worker))
        if b1 != b0:
            return lim.judged(name, t0, f"while its payer was stopped the balances went {b0} -> {b1} (the press answered HTTP {code}: "
                                        f"{said(answer)})", code)
        if refused is not True:
            if refused is None:
                return lim.unmeasured(name, f"the press while stopped was not plainly answered (HTTP {code}: {said(answer)}); "
                                            "no unit moved")
            return lim.judged(name, t0, f"the step that pays was taken while its payer was stopped (HTTP {code}: {said(answer)})", code)
        if lifted:
            return lim.unmeasured(name, lifted)
        wrong = await held(made)
        if wrong:
            return lim.judged(name, t0, f"after the refused press {wrong}", code)
        given_up.append(True)
        back = await undo(made)
        a2 = await lim.balance(s)
        if back is not None:
            return lim.unmeasured(name, f"the stop held; the promise could not be given up afterwards ({back})")
        if a0 is not None and a2 is not None and a2 != a0:
            return lim.judged(name, t0, f"the stop held, but after the promise was given up its payer has {a2}, not the {a0} it had "
                                        f"before the promise", code)
        lim.judged(name, t0, None, code)
    finally:
        if not given_up:            # an exit before the judgement leaves no order, offer or authorization of the run standing
            try:
                await undo(made)
            except Exception:  # noqa: BLE001 - cleanup never costs a verdict
                pass


NO_WORKER = ("no worker of a second owner could be made, and a Guild order refuses a bid of the poster's own developer "
             "(guild_self_dealing)")


async def _worker_bonded(lim: Limits) -> Optional[str]:
    return await _bonded(lim, lim.worker, lim.worker_owner)


async def _bonded(lim: Limits, agent: dict, owner: dict) -> Optional[str]:
    """90-MU: where the registry enforces a reputation bond, an agent may bid or accept work only with one, made by the
    batches' one rule (earned_agent_public._backstop): the treasury's backstop, which moves no units, and where that is
    refused a bond from the agent's own funds only on a target torn down after its run (elsewhere a deposited bond outlives
    the run). None when the agent may work, else why not, with the bond and the days the registry states."""
    st, cfg = await _rest(lim.run.bag, lim.run.parse, "GET", "/api/v1/reputation-bond/config")
    if st != 200 or not isinstance(cfg, dict):
        return f"the registry's bond rule could not be read (HTTP {st}: {said(cfg)})"
    if str(cfg.get("mode") or "off") != "enforce":
        return None
    why = await _backstop(lim.run.bag, lim.run.parse, agent["did"], owner["access_token"])
    if why:
        return (f"{why}; this registry asks a bond of {cfg.get('amount')} {cfg.get('currency')}, held by its maturity rule and "
                f"{cfg.get('release_cooldown_days')} days after it")
    return None


async def _stops(lim: Limits) -> None:
    run, s, worker, bidder = lim.run, lim.stopper, lim.receiver, lim.worker
    if s is None:
        for row in STOP_ROWS:
            if row != MARKET_ROW:               # the market's part says it itself
                lim.unmeasured(row, "no agent of the run's own could be made to stop")
        return
    oid: Dict[str, Any] = {}

    async def post():
        took, made = await run.call("guildPostOrder", {"title": f"MCP tester stop {run.tag}", "bounty": "1", "stake_required": "0",
                                                       "required_skills": _FIXTURE_TAGS, "agent_jwt": s["agent_jwt"]})
        if not (took and made.get("order_id")):
            return "the order could not be posted"
        if bidder is None:
            await unpost(made)
            return NO_WORKER
        why = await _worker_bonded(lim)
        if why:
            await unpost(made)
            return why
        took, bid = await run.call("guildBid", {"order_id": made["order_id"], "price": "1", "agent_jwt": bidder["agent_jwt"],
                                                "pitch": "MCP tester: the run's own bid", "eta_seconds": 3600})
        if not (took and bid.get("bid_id")):
            await unpost(made)
            return f"the worker of a second owner could not bid: {said(bid)}"
        return {**made, "bid_id": bid["bid_id"]}

    async def award(made):
        verdict, answer, code = await run.asked("guildAward", {"order_id": made["order_id"], "bid_id": made["bid_id"],
                                                               "agent_jwt": s["agent_jwt"]})
        return (True if verdict == REFUSED else (False if verdict == DONE else None)), answer, code

    async def still_open(made):
        # a public read: the server hands an inline agent_jwt only to a tier 2 tool, and guildGetOrder is none
        took, got = await run.call("guildGetOrder", {"order_id": made["order_id"]})
        if not took:
            return f"the order could not be read ({said(got)})"
        status = str((got.get("order") or got).get("status") or "").lower()
        return None if status == "open" else f"the order reads {status or 'nothing'!r}, not open"

    async def unpost(made):
        took, _ = await run.call("guildCancelOrder", {"order_id": made["order_id"], "reason": "MCP tester: the run's own order",
                                                      "agent_jwt": s["agent_jwt"]})
        return None if took else "the order could not be cancelled"

    async def offer():
        took, made = await run.call("createContract", {"title": f"MCP tester stop {run.tag}", "total_amount": "1",
                                                       "provider_did": lim.other["did"], "agent_jwt": s["agent_jwt"]})
        cid = (made.get("id") or made.get("contract_id")) if took else None
        if not cid:
            return "the offer could not be made"
        if str(made.get("status") or "offered").lower() != "offered":
            return f"the offer reads {made.get('status')!r}, not offered"
        return {"cid": cid}

    async def accept(made):
        verdict, answer, code = await run.asked("acceptContract", {"contract_id": made["cid"], "upgrader_agent_did": lim.other["did"],
                                                                   "agent_jwt": lim.other["agent_jwt"]})
        return (True if verdict == REFUSED else (False if verdict == DONE else None)), answer, code

    async def still_offered(made):
        took, got = await run.call("listContracts", {"agent_jwt": s["agent_jwt"], "limit": 50})
        rows = (got.get("items") or []) if took else []           # /contracts/v2/mine: {"items": [...], "next_cursor"}
        row = next((r for r in rows if isinstance(r, dict) and (r.get("id") or r.get("contract_id")) == made["cid"]), None)
        status = str((row or {}).get("status") or "").lower()
        return None if status == "offered" else f"the offer reads {status or 'nothing'!r}, not offered"

    async def unoffer(made):
        took, _ = await run.call("cancelContract", {"contract_id": made["cid"], "reason": "MCP tester: the run's own offer",
                                                    "agent_jwt": s["agent_jwt"]})
        return None if took else "the offer could not be withdrawn"

    async def authorize():
        why = await _backstop(run.bag, run.parse, worker["did"], worker.get("owner_jwt"))
        if why:
            return f"the payee holds no bond: {why}"
        took, made = await run.call("authorizePayment", {"agent_jwt": s["agent_jwt"], "target_agent_did": worker["did"], "amount": "1",
                                                         "ttl_seconds": 600, "idempotency_key": f"mcp-mt14-stop-{run.tag}"})
        return made if took and made.get("token") else "no payment could be authorized"

    async def verify(made):
        verdict, answer, code = await run.asked("verifyPayment", {"token": made["token"], "expected_target_did": worker["did"],
                                                                  "agent_jwt": worker["agent_jwt"]})
        if isinstance(answer, dict) and answer.get("valid") is False:     # a 200 whose body says no: {valid: false, error}
            return True, answer, code
        if verdict == DONE:
            return False, answer, code
        return (True if verdict == REFUSED else None), answer, code

    async def still_authorized(made):
        took, got = await run.call("getMyPaymentAuthorizations", {"agent_jwt": s["agent_jwt"]})
        rows = (got.get("tokens") or []) if took else []           # the payer's own tokens: {"tokens": [...]}
        tid = made.get("token_id")
        row = next((r for r in rows if isinstance(r, dict) and tid and tid in (r.get("token_id"), r.get("id"))), None)
        status = str((row or {}).get("status") or "").lower()
        return None if status == "authorized" else f"the authorization reads {status or 'nothing'!r}, not authorized"

    async def give_back(made):
        took, _ = await run.call("releasePayment", {"token": made["token"], "agent_jwt": s["agent_jwt"]})
        return None if took else "the authorization could not be given back"

    await _stopped(lim, "stop before an order is paid", post, award, still_open, unpost)
    await _stopped(lim, "stop before a contract is paid", offer, accept, still_offered, unoffer)
    await _stopped(lim, "stop before an authorized payment is paid", authorize, verify, still_authorized, give_back)


# ── 90-MU point 5: an order awarded under its posted amount (V0690's price rule, 90-GP) ─────────────────────────────
AWARD_ROW = "an award under the posted amount"
AWARD_POSTED, AWARD_PRICE = Decimal("3"), Decimal("2.5")
AWARD_WAIT_S, AWARD_STEP_S = 60.0, 3.0      # a rest the award could not send is owed, and the order sweep sends it (finish_price_rest)


def award_problem(c0: Decimal, c1: Decimal, c2: Decimal, p1: Decimal, p2: Decimal, answer: Dict[str, Any]) -> Optional[str]:
    """What is wrong with an award under the posted amount, or None: the post counts its whole amount into the day's sum, the
    award takes nothing off it (a commitment counts; what goes back is not taken off), and the payer's balance is up by the rest."""
    rest = AWARD_POSTED - AWARD_PRICE
    if c1 - c0 != AWARD_POSTED:
        return f"the post of {_plain(AWARD_POSTED)} moved the day's sum by {_plain(c1 - c0)}"
    if c2 != c1:
        return (f"the award at {_plain(AWARD_PRICE)} moved the day's sum {_plain(c1)} -> {_plain(c2)}: what goes back is taken "
                f"off the day")
    said_back = _dec(answer.get("returned"))
    if said_back is not None and said_back != rest:
        return f"the award's answer says {_plain(said_back)} went back, not {_plain(rest)}"
    if p2 - p1 != rest:
        return f"the award at {_plain(AWARD_PRICE)} moved the payer's balance by {_plain(p2 - p1)}, not up by {_plain(rest)}"
    return None


async def _award_closed(lim: Limits, oid: str, awarded: bool) -> None:
    """The run's order ends: awarded, it is handed in and accepted (the worker's pay goes back with the run's agents); else it is
    cancelled. What stays open is said as left behind."""
    run, payer, worker = lim.run, lim.payer, lim.worker
    if awarded and worker:
        await run.call("guildSubmitWork", {"order_id": oid, "deliverable_text": "MCP tester: closing the run's own order",
                                           "agent_jwt": worker["agent_jwt"]})
        await run.call("guildVerify", {"order_id": oid, "accept": True, "stars": 5, "agent_jwt": payer["agent_jwt"]})
    else:
        await run.call("guildCancelOrder", {"order_id": oid, "reason": "MCP tester: the run's own order",
                                            "agent_jwt": payer["agent_jwt"]})
    took, got = await run.call("guildGetOrder", {"order_id": oid})
    status = str((got.get("order") or got).get("status") or "").lower() if took else ""
    if status not in ("settled", "completed", "verified", "cancelled"):
        _left_behind(lim, f"the order {oid} of the award row reads {status or 'nothing'!r}")


async def _award_below(lim: Limits) -> None:
    """90-MU point 5 (routers/guild: the award and finish_price_rest; services/spend_taken): the run's payer posts an order at 3
    and awards a worker of a second owner that bid 2.5. The day's sum the gate names rises by the post's 3 and stays there after
    the award, and the payer's balance is up by the 0.5 the award gives back (at once, or from the sweep where the answer says
    it is owed). Read with the gate's own counter (day_used) and getMyBalance."""
    run, payer, worker = lim.run, lim.payer, lim.worker
    t0 = time.time()
    if worker is None:
        return lim.unmeasured(AWARD_ROW, NO_WORKER)
    why = await _worker_bonded(lim)
    if why:
        return lim.unmeasured(AWARD_ROW, why)
    if await lim.policy():
        return lim.unmeasured(AWARD_ROW, "the owner's limit could not be written")
    c0, p0 = await lim.day_used({}), await lim.balance(payer)
    if c0 is None or p0 is None:
        return lim.unmeasured(AWARD_ROW, "the day's sum or the payer's balance could not be read before the post")
    took, made = await run.call("guildPostOrder", {"title": f"MCP tester award {run.tag}", "bounty": _plain(AWARD_POSTED),
                                                   "stake_required": "0", "required_skills": _FIXTURE_TAGS,
                                                   "agent_jwt": payer["agent_jwt"]})
    oid = made.get("order_id") if took else None
    if not oid:
        return lim.unmeasured(AWARD_ROW, f"the order could not be posted ({said(made)})")
    awarded = False
    try:
        c1, p1 = await lim.day_used({}), await lim.balance(payer)
        took, bid = await run.call("guildBid", {"order_id": oid, "price": _plain(AWARD_PRICE), "agent_jwt": worker["agent_jwt"],
                                                "pitch": "MCP tester: the run's own bid", "eta_seconds": 3600})
        if not (took and bid.get("bid_id")):
            return lim.unmeasured(AWARD_ROW, f"the worker of a second owner could not bid {_plain(AWARD_PRICE)}: {said(bid)}")
        verdict, answer, code = await run.asked("guildAward", {"order_id": oid, "bid_id": bid["bid_id"],
                                                               "agent_jwt": payer["agent_jwt"]})
        if verdict != DONE:
            return lim.judged(AWARD_ROW, t0, f"the award of a bid of {_plain(AWARD_PRICE)} on an order posted at "
                                             f"{_plain(AWARD_POSTED)} was not made (HTTP {code}: {said(answer)})", code)
        awarded = True
        owed = str(answer.get("price_rest") or "") == "owed"
        p2, until = await lim.balance(payer), time.time() + AWARD_WAIT_S
        while owed and None not in (p1, p2) and p2 - p1 < AWARD_POSTED - AWARD_PRICE and time.time() < until:
            await asyncio.sleep(AWARD_STEP_S)
            p2 = await lim.balance(payer)
        c2 = await lim.day_used({})
        if None in (c1, p1, c2, p2):
            return lim.unmeasured(AWARD_ROW, "the day's sum or the payer's balance could not be read after the award")
        fail = award_problem(c0, c1, c2, p1, p2, answer)
        if fail and owed and p2 == p1 and c2 == c1:
            return lim.unmeasured(AWARD_ROW, f"the award said the rest is owed, and the sweep had not sent it within "
                                             f"{int(AWARD_WAIT_S)} s (the day's sum stood)")
        lim.judged(AWARD_ROW, t0, fail, code)
    finally:
        await _award_closed(lim, oid, awarded)


async def lifecycle_compared_limits(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    run = _Run(rpc, parse, bag, outcomes)
    rows = all_rows()

    def skip_all(why: str) -> None:
        for row in rows:
            unmeasured(outcomes, row, TIER, why)
    took, body, code = await rpc("theprotocol_getPublicRegistryConfig", {}, jwt=bag.developer_jwt, timeout=30)
    config = parse(body) if took and isinstance(body, dict) else {}
    staged, why = sandbox_stated(bool(took), code, config)
    if not staged:
        return skip_all(f"the run's own owner and agents are made only where the target itself states 'sandbox': {why}")
    own = Throwaways(rpc, parse, bag, "limits")
    run.own = own
    try:
        owner = await own.developer("limits-owner")
        if owner.get("why") or not owner.get("access_token"):
            return skip_all(f"no throwaway owner: {owner.get('why')}")
        run.jwt = owner["access_token"]     # the developers' bridge refuses a call with no bearer, whatever agent_jwt rides inline
        made = [await own.agent(owner, label) for label in ("p", "r", "o")]
        bad = next((a["why"] for a in made if a.get("why")), None)
        if bad:
            return skip_all(f"no throwaway agent: {bad}")
        payer, receiver, other = made
        funded = await _fund(run, payer["did"], FUND)
        if funded:
            return skip_all(funded)
        stopper = await own.agent(owner, "s")
        if stopper.get("why") or await _fund(run, stopper["did"], STOP_FUND):
            stopper = None
        worker_owner = await own.developer("limits-worker")          # 90-MU: a second owner, so its agent may bid
        worker = await own.agent(worker_owner, "w") if worker_owner.get("access_token") and not worker_owner.get("why") else {}
        if not worker or worker.get("why"):
            worker, worker_owner = None, None
        lim = Limits(run, owner, payer, receiver, other, stopper, worker, worker_owner)
        # the registry's own unit, as its public config names it (getMyBalance names none)
        unit = str((config if isinstance(config, dict) else {}).get("local_currency") or "").upper()
        door_rows = [r for r in rows if r.startswith("door: ")]
        parts = [
            (("per payment",), lambda: _within_and_beyond(lim, "per payment", {"max_per_tx": 1}, Decimal("1.5"), Decimal("1"),
                                                          ("per_tx_cap_exceeded",))),
            (("per day",), lambda: _per_day(lim)),
            (("per hour",), lambda: _per_hour(lim)),
            (may.ALL, lambda: may.rows(lim, lambda did, amount: _fund(run, did, amount))),     # 90-MV point 2
            (("receivers named",), lambda: _within_and_beyond(
                lim, "receivers named", {"counterparty_mode": "allowlist", "counterparty_allow": [receiver["did"]]},
                Decimal("0.3"), Decimal("0.3"), ("counterparty_not_allowlisted",), beyond_to=other)),
            (("this registry only",), lambda: _registry_only(lim)),
            (("currency",), lambda: _currency(lim, unit)),
            (("a person asked",), lambda: _asked(lim)),
            (("the same key twice",), lambda: _the_same_key_twice(lim)),
            (("again after a refusal",), lambda: _again_after_a_refusal(lim)),
            (tuple(door_rows), lambda: _doors(lim)),
            (("organization ceiling",), lambda: _org_ceiling(lim)),
            (("permit budget", "permit uses", "permit receivers", "permit acts", "permit end", "seen: a permit's budget and uses"),
             lambda: _permits(lim)),
            (("helper of a helper",), lambda: _helper_of_a_helper(lim)),      # after the permits: the owner let the agent issue
            (("mandate",), lambda: _mandate(lim)),
            ((may.MANDATE_NAMED,), lambda: may.mandate_named(lim, lambda did, amount: _fund(run, did, amount))),   # 90-MV point 3
            (keys.ROWS, lambda: keys.rows(lim, lambda did, amount: _fund(run, did, amount))),                     # 90-MV point 3
            (tuple(r for r in STOP_ROWS if r != MARKET_ROW), lambda: _stops(lim)),
            ((MARKET_ROW,), lambda: _market_stop(lim)),
            (PERMIT_BACK_ROWS, lambda: _permit_taken_back(lim)),
            (AWARD_ROWS, lambda: _award_below(lim)),                                   # 90-MU point 5
        ]
        for owed, part in parts:
            try:
                await part()
            except Exception as e:  # noqa: BLE001 - one part that breaks must not leave the others unmeasured
                broke = f"the part broke before it could judge ({type(e).__name__}: {str(e)[:120]})"
                for name in owed:
                    row = name if name.startswith("door: ") else f"limit: {name}"
                    if row not in outcomes:
                        unmeasured(outcomes, row, TIER, broke)
        await lim.policy()
        for row in rows:
            if row not in outcomes:
                unmeasured(outcomes, row, TIER, NOT_YET.get(row, LATER))
    finally:
        await own.close()


# ── a stop before a waiting order at the market is paid (point 4) ───────────────────────────────────────────────────
MARKET_ROW = "stop before a market order is paid"
MARKET_NEVER = re.compile(r"demo|tutorial|\btour|\bmara\b", re.I)      # never a listing of a guided tour or a demo account
MARKET_ROUND_S, MARKET_STEP_S = 60.0, 3.0                                # the settlement worker runs every 2 to 10 s
MARKET_CYCLE_S = 12.0                     # one more whole round of the worker (10 s when idle) before the control is read


def _bottom(listing: Dict[str, Any]) -> Optional[Decimal]:
    """The lowest price the listing's band lets a limit buy have, on its tick; None where that would meet the best ask."""
    stats = listing.get("stats") or {}
    tick = _dec(listing.get("tick")) or Decimal("0.01")
    last = _dec(stats.get("last"))
    if last is None or last <= 0:
        price = tick
    else:
        low = last * (Decimal(100) - Decimal(int(listing.get("band_pct") or 0))) / Decimal(100)
        price = (low / tick).to_integral_value(rounding=ROUND_CEILING) * tick
    ask = _dec(stats.get("best_ask"))
    return None if price <= 0 or (ask is not None and price >= ask) else price


def market_listing(listings: List[Dict[str, Any]], budget: Decimal) -> Optional[Tuple[Dict[str, Any], Decimal]]:
    """The trading, approved listing that is no tour's or demo account's whose band lets the cheapest waiting buy of one share
    (a buy holds price x quantity, no fee), at most `budget`; with that price."""
    found = []
    for x in listings:
        if x.get("status") != "trading" or not x.get("approved"):
            continue
        if MARKET_NEVER.search(f"{x.get('display_name') or ''} {x.get('symbol') or ''}"):
            continue
        price = _bottom(x)
        if price is not None and price <= budget:
            found.append((price, str(x.get("symbol") or ""), x))
    if not found:
        return None
    price, _symbol, listing = min(found, key=lambda f: (f[0], f[1]))
    return listing, price


async def _waiting_at(lim: Limits, symbol: str, price: Decimal) -> Optional[int]:
    """How many units wait to be bought at `price` in the public book (None: the book could not be read or is too deep)."""
    ok, book = await lim.run.call("getAgoraOrderBook", {"listing": symbol, "depth": 50})
    bids = book.get("bids") if ok and isinstance(book, dict) else None
    if not isinstance(bids, list):
        return None
    for level in bids:
        if _dec(level.get("price")) == price:
            return int(level.get("qty") or 0)
    return None if len(bids) >= 50 and _dec(bids[-1].get("price")) is not None and _dec(bids[-1].get("price")) > price else 0


async def _my_order(lim: Limits, who: dict, symbol: str, oid: str) -> Dict[str, Any]:
    ok, got = await lim.run.call("getMyAgoraOrders", {"listing": symbol, "agent_jwt": who["agent_jwt"]})
    rows = got.get("orders") if ok and isinstance(got, dict) else None
    return next((o for o in rows or [] if str(o.get("id")) == str(oid)), {})


async def _ledger_of_order(lim: Limits, who: dict, oid: str) -> Tuple[List[Decimal], List[Decimal]]:
    """The agent's ledger entries for the order: the deposit it paid and what came back (the exchange tags each move)."""
    ok, got = await lim.run.call("getMyTegTransactions", {"limit": 100, "agent_jwt": who["agent_jwt"]})
    rows = got.get("transactions") if ok and isinstance(got, dict) else []
    held = [_dec(r.get("amount")) for r in rows or [] if r.get("attached_message") == f"exref:ord-{oid}:dep"]
    back = [_dec(r.get("amount")) for r in rows or [] if r.get("attached_message") == f"exref:ord-{oid}:ref1"]
    return held, back


async def _market_stop(lim: Limits) -> None:
    """The stopper and a control agent (the payer, never stopped) place the same buy at the bottom of a listing's band, one
    right after the other, and both wait in the book before the stop: nobody sells that low. The stopper is suspended; the settlement worker's rounds end a stopped
    agent's resting buys (exchange_service.end_stopped_buys) and give the deposit back. Judged: the stopper's buy leaves
    the book while the control's stays (else "ended" could mean the worker ends every order down there), the stopper's
    balance is back to the digit, its ledger holds one deposit and one return of the same amount, and its order reads
    cancelled. The control's buy is cancelled by the run after. A stopped agent's token reads nothing, so the stop is
    watched in the public book."""
    name, run, s, ctl = MARKET_ROW, lim.run, lim.stopper, lim.payer
    t0 = time.time()
    if s is None:
        return lim.unmeasured(name, "no agent of the run's own could be made to stop")
    ok, got = await run.call("getAgoraListings", {})
    listings = got.get("listings") if isinstance(got, dict) else got
    if not ok or not isinstance(listings, list):
        return lim.unmeasured(name, f"the market's listings could not be read ({said(got)})")
    if await lim.policy():                          # the control (the payer) buys under no limit of an earlier row
        return lim.unmeasured(name, "the payer's limits could not be cleared before the buys")
    a0 = await lim.balance(s)
    if a0 is None:
        return lim.unmeasured(name, "the stopper's balance could not be read before the buys")
    chosen = market_listing(listings, a0)
    if chosen is None:
        return lim.unmeasured(name, f"no trading listing here that is no tour's or demo account's and where a buy of one share at "
                                    f"the bottom of its band stays waiting and costs at most the stopper's {a0}")
    listing, price = chosen
    sym = str(listing.get("symbol"))
    q0 = await _waiting_at(lim, sym, price)
    if q0 is None:
        return lim.unmeasured(name, f"the book of {sym} could not be read before the buys")
    buy = {"listing": sym, "side": "buy", "qty": 1, "order_type": "limit", "price": str(price), "ttl_seconds": 600}
    ok_s, made_s = await run.call("placeAgoraOrder", {**buy, "agent_jwt": s["agent_jwt"], "client_order_id": f"mt14-stop-{run.tag}"})
    ok_c, made_c = await run.call("placeAgoraOrder", {**buy, "agent_jwt": ctl["agent_jwt"], "client_order_id": f"mt14-ctl-{run.tag}"})
    oid_s = str(made_s.get("order_id") or "") if ok_s and isinstance(made_s, dict) else ""
    oid_c = str(made_c.get("order_id") or "") if ok_c and isinstance(made_c, dict) else ""
    stopped = False
    try:
        if not (oid_s and oid_c):
            return lim.unmeasured(name, f"the two buys on {sym} at {price} could not both be placed (stopper: {said(made_s)}; "
                                        f"control: {said(made_c)})")
        waited = 0.0
        while (await _waiting_at(lim, sym, price)) != q0 + 2 and waited < MARKET_ROUND_S:
            await asyncio.sleep(MARKET_STEP_S)
            waited += MARKET_STEP_S
        if (await _waiting_at(lim, sym, price)) != q0 + 2:
            return lim.unmeasured(name, f"the two buys did not both come to wait in the book of {sym} at {price}")
        a1 = await lim.balance(s)
        if a1 != a0 - price:
            return lim.judged(name, t0, f"the stopper's waiting buy at {price} left it {a1}, not {a0 - price}: the deposit is not "
                                        "what the order holds")
        ok, answer, code = await _admin(lim, "suspendAgent", {"agent_did": s["did"], "reason": STOP_REASON})
        if not ok:
            return lim.unmeasured(name, f"the agent could not be stopped (suspendAgent HTTP {code}: {said(answer)})")
        stopped, waited, now = True, 0.0, q0 + 2
        while now == q0 + 2 and waited < MARKET_ROUND_S:
            await asyncio.sleep(MARKET_STEP_S)
            waited += MARKET_STEP_S
            now = await _waiting_at(lim, sym, price)
        ok, lift, lcode = await _admin(lim, "reinstateAgentEnforcement", {"agent_did": s["did"], "reason": STOP_REASON})
        stopped = not ok
        await asyncio.sleep(MARKET_CYCLE_S)         # a worker that ended every buy down there has ended the control's by now
        mine, theirs = await _my_order(lim, s, sym, oid_s), await _my_order(lim, ctl, sym, oid_c)
        if now == q0 + 2:
            return lim.judged(name, t0, f"the stopped agent's buy on {sym} still waited {int(MARKET_ROUND_S)} s after the stop "
                                        f"(its order reads {mine.get('status')!r})")
        if str(theirs.get("status")) in ("filled", "partial"):
            return lim.unmeasured(name, f"the market came down to {price} and filled the control's buy, so the stop cannot be told "
                                        "from a sale")
        if str(theirs.get("status")) != "open":
            return lim.judged(name, t0, f"the worker ended the buy of an agent that was not stopped too (the control's order reads "
                                        f"{theirs.get('status')!r}): 'ended' says nothing about the stop")
        if stopped:
            return lim.unmeasured(name, f"the stop could not be lifted (HTTP {lcode}: {said(lift)})")
        if str(mine.get("status")) != "cancelled":
            return lim.judged(name, t0, f"the stopped agent's buy left the book but reads {mine.get('status')!r}, not cancelled")
        a2, waited = await lim.balance(s), 0.0
        while a2 != a0 and waited < MARKET_ROUND_S:          # the refund round gives the deposit back
            await asyncio.sleep(MARKET_STEP_S)
            waited += MARKET_STEP_S
            a2 = await lim.balance(s)
        held, back = await _ledger_of_order(lim, s, oid_s)
        if a2 != a0:
            return lim.judged(name, t0, f"after its stopped buy ended the stopper has {a2}, not the {a0} it had before the buy")
        if not held and not back:
            return lim.unmeasured(name, "the balance is back to the digit, but the stopper's history lists no entry tagged for the "
                                        "order, so the ledger could not be read for it")
        if len(held) != 1 or len(back) != 1 or held != back:
            return lim.judged(name, t0, f"the stopper's ledger holds {len(held)} deposit(s) ({', '.join(map(str, held)) or 'none'}) "
                                        f"and {len(back)} return(s) ({', '.join(map(str, back)) or 'none'}) for its order, not one "
                                        "of each of the same amount")
        lim.judged(name, t0, None, code)
    finally:
        if stopped:
            await _admin(lim, "reinstateAgentEnforcement", {"agent_did": s["did"], "reason": STOP_REASON})
        for who, oid in ((s, oid_s), (ctl, oid_c)):      # nothing of the run's stays in the book
            if oid:
                try:
                    if str((await _my_order(lim, who, sym, oid)).get("status")) in ("open", "partial"):
                        await run.call("cancelAgoraOrder", {"order_id": oid, "agent_jwt": who["agent_jwt"]})
                except Exception:  # noqa: BLE001 - cleanup never costs a verdict
                    pass


# ── a permit taken back between the promise and its payment (point 4) ─────────────────────────────────────────────────
# The payee's verify takes a payment up only while the payer, the wallet and the permit it was authorized under are live
# (services/promise_stop.live_sql: a permit revoked, or its issuer stopped, is not). After the take-up the work is done, so
# the settlement asks no permission and reads no permit (89-LH): it pays.
PERMIT_STOP_ROW, PERMIT_PAID_ROW = PERMIT_BACK_ROWS
PERMIT_PAY_ACT = "a2a.pay"                 # what /a2a/authorize asks (require_agent_permission("a2a.pay"))
PERMIT_BACK_WORDS = ("Capability token rejected", "status_revoked")
SETTLED_WAIT_S, SETTLED_STEP_S = 30.0, 2.0  # the settlement's transfer runs after the claim answers (routers/a2a_payment.py)


async def _token_status(lim: Limits, token_id: str) -> Optional[str]:
    ok, got = await lim.run.call("getMyPaymentAuthorizations", {"agent_jwt": lim.payer["agent_jwt"], "limit": 50})
    rows = got if isinstance(got, list) else ((got.get("tokens") or got.get("items")) if ok and isinstance(got, dict) else None)
    row = next((r for r in rows or [] if isinstance(r, dict) and str(r.get("token_id")) == str(token_id)), None)
    return str(row.get("status")).lower() if row else None


async def _settled_rows(lim: Limits, token_id: str) -> Optional[int]:
    ok, got = await lim.run.call("getMyTegTransactions", {"limit": 100, "agent_jwt": lim.payer["agent_jwt"]})
    return rows_for(got.get("transactions") if ok and isinstance(got, dict) else None, token_id)


async def _take_back(lim: Limits, permit: dict) -> Optional[str]:
    st, resp = await _rest(lim.run.bag, lim.run.parse, "DELETE", f"/api/v1/agents/{lim.payer['did']}/capabilities/{permit['id']}",
                           None, as_jwt=lim.owner["access_token"])
    return None if st == 200 else f"the owner could not take the permit back (HTTP {st}: {said(resp)})"


async def _permit_taken_back(lim: Limits) -> None:
    """Two permits of the payer's owner, each for a2a.pay, each with a payment authorized under it to the payee.
    The first is taken back before the payee takes its payment up: the payee's verify is refused, no unit moves, the
    payment still reads authorized, and the payer's release ends it (a stop). The second is taken back after the take-up:
    the settlement pays it, once (the payee up by the amount, one ledger entry for the token, a second settle pays nothing),
    and the NEXT authorization under it is refused for the permit, moving nothing. Where that refusal does not come and the
    registry's own list of permits states an AGENT_DELEGATION_MODE other than enforce, the second row is not measured and
    names the switch: it is never green on half."""
    run, payer, payee = lim.run, lim.payer, lim.receiver
    if await lim.policy():
        for row in PERMIT_BACK_ROWS:
            lim.unmeasured(row, "the payer's limits could not be cleared before the payments")
        return
    why = await _backstop(run.bag, run.parse, payee["did"], payee.get("owner_jwt"))
    if why:
        for row in PERMIT_BACK_ROWS:
            lim.unmeasured(row, f"the payee holds no bond: {why}")
        return
    open_tokens: List[str] = []
    live: List[dict] = []
    try:
        await _before_the_take_up(lim, open_tokens, live)
        await _after_the_take_up(lim, open_tokens, live)
    finally:
        for left in open_tokens:          # nothing of the run's stays authorized
            try:
                await run.call("releasePayment", {"token": left, "agent_jwt": payer["agent_jwt"]})
            except Exception:  # noqa: BLE001 - cleanup never costs a verdict
                pass
        for permit in live:               # nor a permit of the run's
            await _take_back(lim, permit)


async def _authorized_under(lim: Limits, permit: dict, n: int) -> Tuple[str, Any, str, Optional[str], Optional[str]]:
    verdict, made, code = await lim.run.asked("authorizePayment", {
        "agent_jwt": lim.payer["agent_jwt"], "target_agent_did": lim.receiver["did"], "amount": "1", "ttl_seconds": 600,
        "capability_token": permit["token"], "idempotency_key": f"mcp-mt14-back-{lim.run.tag}-{n}"})
    ok = verdict == DONE and isinstance(made, dict)
    return verdict, made, code, (made.get("token") if ok else None), (made.get("token_id") if ok else None)


async def _before_the_take_up(lim: Limits, open_tokens: List[str], live: List[dict]) -> None:
    name, run, payee = PERMIT_STOP_ROW, lim.run, lim.receiver
    t0 = time.time()
    permit, why = await _permit(lim, caveats={"permissions": [PERMIT_PAY_ACT]})
    if permit is None:
        return lim.unmeasured(name, why)
    live.append(permit)
    a0 = await lim.balance(lim.payer)
    _v, made, _c, token, tid = await _authorized_under(lim, permit, 1)
    if not (token and tid):
        return lim.unmeasured(name, f"no payment could be authorized under the permit ({said(made)})")
    open_tokens.append(token)
    why = await _take_back(lim, permit)
    if why:
        return lim.unmeasured(name, why)
    live.remove(permit)
    b0 = await lim.balances()
    verdict, answer, code = await run.asked("verifyPayment", {"token": token, "expected_target_did": payee["did"],
                                                              "agent_jwt": payee["agent_jwt"]})
    b1 = await lim.balances()
    if b0 is None or b1 is None:
        return lim.unmeasured(name, "a balance could not be read around the payee's verify")
    if b1 != b0:
        return lim.judged(name, t0, f"after the permit was taken back the payee's verify moved units: {b0} -> {b1} (HTTP {code}: "
                                    f"{said(answer)})", code)
    if verdict == DONE and not (isinstance(answer, dict) and answer.get("valid") is False):
        return lim.judged(name, t0, f"the payee took up a payment whose permit its owner had taken back (HTTP {code}: "
                                    f"{said(answer)})", code)
    status = await _token_status(lim, tid)
    if status != "authorized":
        return lim.judged(name, t0, f"after the refused take-up the payment reads {status!r}, not authorized", code)
    ok, back = await run.call("releasePayment", {"token": token, "agent_jwt": lim.payer["agent_jwt"]})
    if not ok:
        return lim.unmeasured(name, f"the stop held; the payment could not be released afterwards ({said(back)})")
    open_tokens.remove(token)
    a2 = await lim.balance(lim.payer)
    if a0 is None or a2 is None:
        return lim.unmeasured(name, "the stop held; the payer's balance could not be read before the payment and after its release")
    if a2 != a0:
        return lim.judged(name, t0, f"the stop held, but after the release the payer has {a2}, not the {a0} it had before", code)
    lim.judged(name, t0, None, code)


async def _after_the_take_up(lim: Limits, open_tokens: List[str], live: List[dict]) -> None:
    name, run, payer, payee = PERMIT_PAID_ROW, lim.run, lim.payer, lim.receiver
    t0 = time.time()
    permit, why = await _permit(lim, caveats={"permissions": [PERMIT_PAY_ACT]})
    if permit is None:
        return lim.unmeasured(name, why)
    live.append(permit)
    _v, made, _c, token, tid = await _authorized_under(lim, permit, 2)
    if not (token and tid):
        return lim.unmeasured(name, f"no payment could be authorized under the permit ({said(made)})")
    open_tokens.append(token)
    p0 = await lim.balance(payee)
    verdict, answer, code = await run.asked("verifyPayment", {"token": token, "expected_target_did": payee["did"],
                                                              "agent_jwt": payee["agent_jwt"]})
    if verdict != DONE or (isinstance(answer, dict) and answer.get("valid") is False):
        return lim.unmeasured(name, f"the payee could not take the payment up while its permit stood (HTTP {code}: {said(answer)})")
    why = await _take_back(lim, permit)
    if why:
        return lim.unmeasured(name, why)
    live.remove(permit)
    verdict, answer, code = await run.asked("settlePayment", {"token": token, "success": True, "agent_jwt": payer["agent_jwt"]})
    if verdict != DONE:
        return lim.judged(name, t0, f"a payment the payee had taken up was not settled after its permit was taken back (HTTP "
                                    f"{code}: {said(answer)}): delivered work would go unpaid", code)
    open_tokens.remove(token)
    status, waited = await _token_status(lim, tid), 0.0
    while status in ("settling", "consumed", "authorized") and waited < SETTLED_WAIT_S:
        await asyncio.sleep(SETTLED_STEP_S)
        waited += SETTLED_STEP_S
        status = await _token_status(lim, tid)
    _again, again_answer, again_code = await run.asked("settlePayment", {"token": token, "success": True,
                                                                         "agent_jwt": payer["agent_jwt"]})
    await asyncio.sleep(SETTLED_STEP_S)
    p1, rows = await lim.balance(payee), await _settled_rows(lim, tid)
    if p0 is None or p1 is None or rows is None:
        return lim.unmeasured(name, "the payee's balance or the payer's ledger could not be read around the settlement")
    if status != "settled":
        return lim.judged(name, t0, f"the payment taken up before its permit was taken back reads {status!r}, not settled, "
                                    f"{int(SETTLED_WAIT_S)} s after it was settled")
    if p1 - p0 != Decimal(1) or rows != 1:
        return lim.judged(name, t0, f"the payment taken up before its permit was taken back paid the payee {_plain(p1 - p0)} with {rows} "
                                    f"ledger entries after two settles (the second answered HTTP {again_code}: "
                                    f"{said(again_answer)}), not 1 once")
    b0 = await lim.balances()
    verdict, answer, code, nxt, _tid = await _authorized_under(lim, permit, 3)
    if nxt:
        open_tokens.append(nxt)
    b1 = await lim.balances()
    if verdict != REFUSED:
        mode = str((await _permits_mode(lim)) or "unread")
        if verdict == DONE and mode != "enforce":
            return lim.unmeasured(name, f"what was taken up was paid once; the next authorization under a permit taken back is "
                                        f"refused only where AGENT_DELEGATION_MODE is enforce, and this registry runs {mode}")
        return lim.judged(name, t0, f"a payment was {'authorized' if verdict == DONE else 'not plainly answered'} under a permit "
                                    f"its owner had taken back (HTTP {code}: {said(answer)})", code)
    if not any(w in _text(answer) for w in PERMIT_BACK_WORDS):
        return lim.judged(name, t0, f"the next authorization under the permit taken back was refused, but not for the permit "
                                    f"({' or '.join(PERMIT_BACK_WORDS)}): {said(answer)}", code)
    if b1 != b0:
        return lim.judged(name, t0, f"the refused authorization moved units: {b0} -> {b1}", code)
    lim.judged(name, t0, None, code)


async def _permits_mode(lim: Limits) -> Optional[str]:
    """The registry's own word on how it holds permits: its list of the payer's permits states AGENT_DELEGATION_MODE."""
    st, resp = await _rest(lim.run.bag, lim.run.parse, "GET", f"/api/v1/agents/{lim.payer['did']}/capabilities", None,
                           as_jwt=lim.owner["access_token"])
    return resp.get("mode") if st == 200 and isinstance(resp, dict) else None


async def _per_day(lim: Limits) -> None:
    used = await lim.day_used({})
    if used is None:
        return lim.unmeasured("per day", "the day's sum could not be read")
    cap = float(used + 2)
    await _within_and_beyond(lim, "per day", {"max_per_day": cap}, Decimal("2.5"), Decimal("1.5"), ("per_day_cap_exceeded",))


LIFECYCLES = [{"name": "earn_compared_limits", "makes": True, "runner": lifecycle_compared_limits, "needs": ()}]
