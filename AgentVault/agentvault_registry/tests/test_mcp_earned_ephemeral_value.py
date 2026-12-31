"""§MCPTEST30 (V0650, tester batch 1 item 1a, agentvault2-d3, Guild order gwo_2015b757c94ce69138500df6):
earn_ephemeral_value, units returned and paid out by hand to an agent of the run's own (funded first through fund-agent),
only where the target is torn down after its run (MCP_TESTER_EPHEMERAL_TARGET), each step read back on the registry AND on
the ledger's projection. tegTreasuryIssue is never run: minting is never automated (decision D9).

Also the defect the lifecycle found in the code before it ever ran: distributeFromFeeCollector's MCP tool never sent
`target_agent_did`, which its route has always required (400 "Missing target_agent_did"), so no call through MCP could
succeed; the route reads a raw body, so the request-shape gate could not see it. RED on V0649's code: the lifecycle does
not exist, and the tool's body carries no target_agent_did.
"""
from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

import pytest

from agentvault_registry.api_tests.contracts import earned_admin_dev
from agentvault_registry.api_tests.contracts import earned_ad_ephemeral as eph
from agentvault_registry.api_tests.contracts.earned_fixtures import effect_name

DID = "did:theprotocol:sandbox-a:mcp-fixture-value-agent"
DID2 = "did:theprotocol:sandbox-a:mcp-fixture-value-fee-receiver"   # V0651: the second agent the run pays a fee to
DID3 = "did:theprotocol:sandbox-a:mcp-fixture-value-payout-receiver"   # V0671 71-T2: the agent the payout goes to: it holds nothing else


class _World:
    """The registry's book and the ledger's projection of one agent, the treasury's mint, receive and payout routes."""

    def __init__(self, *, held: str = "0", fee: str = "3", ledger_skips: str = "", fund_refused: bool = False,
                 transfer_refused: bool = False, ledger_lag: int = 0, drains: int = 0, refuse_full: bool = False,
                 read_drains: int = 0, draw_after_calls: int = 0,
                 lock_drains: int = 0, lock_broken: bool = False, fee_unreadable: bool = False):
        # V0651 (the trial pair nt261031x9): another rail drains the fee account between the read and the payout
        # `drains` times; refuse_full answers the refusal while the account still holds enough
        # V0654 (V0653's first pair proof nt261102x1): another rail's fund-agent empties it just before the next
        # `read_drains` reads, so the read right after the run's own fee says 0
        self.drains, self.refuse_full, self.read_drains = drains, refuse_full, read_drains
        # the TEG's second look, under the row lock, refuses with words that name no reason: `lock_drains` payouts because another rail emptied the account
        # just before, `lock_broken` every payout for a fault that has nothing to do with the account. `fee_unreadable`: the account cannot be read
        self.lock_drains, self.lock_broken, self.fee_unreadable = lock_drains, lock_broken, fee_unreadable
        # V0671 71-T2 (V0670's pair proof on f66dd9d7fe3f): the suites run side by side and a fund-agent of the other suite empties the account a moment after
        # the run's own fee: on the `draw_after_calls`-th call the run makes after its fee transfer, the account is empty (0 = never). A step that reads the account
        # and the agent's balance before the payout is slower than the draw; one that pays out at once is not.
        self.draw_after_calls, self._since_fee, self._armed = draw_after_calls, 0, False
        self.reg = {DID: Decimal(held)}
        self.led = {DID: Decimal(held)}
        self.fee = Decimal(fee)
        self.ledger_skips, self.fund_refused, self.transfer_refused = ledger_skips, fund_refused, transfer_refused
        # V0650 (the trial pair nt261031x5): each move reaches the ledger's projection only after this many reads
        self.ledger_lag = ledger_lag
        self.pending: List[List[Any]] = []
        self.events: List[str] = []
        self.calls: List[Tuple[str, Dict[str, Any]]] = []

    def _book(self, tool: str, did: str, delta: Decimal) -> None:
        self.reg[did] = self.reg.get(did, Decimal(0)) + delta
        if tool == self.ledger_skips:
            return
        if self.ledger_lag:                            # every move reaches the ledger through the outbox, in order
            self.pending.append([self.ledger_lag, did, delta])
        else:
            self.led[did] = self.led.get(did, Decimal(0)) + delta

    def _tick(self) -> None:
        if self._armed:
            self._since_fee += 1
            if self._since_fee == self.draw_after_calls:
                self.fee, self._armed = Decimal(0), False

    async def public(self, tool: str, args: dict, jwt: str = "", timeout: int = 20):
        self.calls.append((tool, dict(args)))
        self._tick()
        if tool == "theprotocol_transferUnits":   # V0651: the run's own fee, 0.5 % of the amount to the fee account
            assert args["agent_jwt"] == "agent-jwt" and args["recipient_did"] == DID2 and jwt == "owner-jwt"
            if self.transfer_refused:
                return False, {"result": {"_text": "Error: HTTP 403: the scripted refusal"}}, "403"
            amount = Decimal(args["amount"])
            self._book(tool, DID, -amount)
            self._book(tool, DID2, amount - amount / 200)
            self.fee += amount / 200
            self._since_fee, self._armed = 0, self.draw_after_calls > 0
            return True, {"result": {"status": "completed"}}, "200"
        assert tool == eph.BALANCES, f"the value lifecycle called {tool} on the public bridge"
        return True, {"result": {"balances": {d: {"balance": str(self.reg.get(d, 0))} for d in args["agent_dids"]}}}, "200"

    async def admin(self, tool: str, args: dict, jwt: str = "", timeout: int = 20):
        self.calls.append((tool, dict(args)))
        self._tick()
        ok, result, code = self._admin(tool, dict(args))
        return ok, {"result": result}, code

    def _admin(self, tool: str, a: Dict[str, Any]) -> Tuple[bool, Any, str]:
        if tool == eph.ES_QUERY:
            for p in self.pending:                     # the outbox drains a little with each read
                p[0] -= 1
                if p[0] == 0:
                    self.led[p[1]] = self.led.get(p[1], Decimal(0)) + p[2]
            self.pending = [p for p in self.pending if p[0] > 0]
            did = a["path"].rsplit("/", 1)[-1]
            return True, {"path": a["path"], "status_code": 200, "ok": True,
                          "response": {"agent_did": did, "liquid_balance": float(self.led.get(did, 0))}}, "200"
        if tool == eph.FEE_INFO:
            if self.fee_unreadable:
                return False, {"_text": "Error: HTTP 503: the scripted outage"}, "503"
            if self.read_drains > 0:
                self.read_drains -= 1
                self.fee = Decimal(0)                  # a fund-agent drew on the account first (the TEG's waterfall)
            return True, {"balance": str(self.fee), "did": "teg:system:fee_collector"}, "200"
        if tool == eph.FUND:
            assert a["endpoint"] == "/api/v1/teg/treasury/fund-agent" and a["body"]["reason"] == "admin_grant"
            if self.fund_refused:
                return False, {"_text": "Error: HTTP 403: the scripted refusal"}, "403"
            self._book("fund", a["body"]["target_agent_did"], Decimal(a["body"]["amount"]))
            return True, {"status_code": 200, "ok": True, "response": {"status": "completed"}}, "200"
        assert tool != "theprotocol_tegTreasuryIssue", "the lifecycle minted: his decision D9 says never"
        if tool == eph.RECEIVE:
            self._book(tool, a["source_agent_did"], -Decimal(a["amount"]))
            self.events.append("TreasurySlashReceived")
            return True, {"status": "completed"}, "200"
        if tool == eph.DISTRIBUTE:
            assert a.get("target_agent_did"), "the payout names no agent"
            if self.lock_drains > 0 or self.lock_broken:
                if self.lock_drains > 0:
                    self.lock_drains -= 1
                    self.fee = Decimal(0)
                return False, {"_text": "Error: HTTP 400: fee_collector distribute failed"}, "400"
            if self.drains > 0 or self.refuse_full or self.fee < Decimal(a["amount"]):    # V0671 71-T2: the TEG refuses a payout the account cannot cover
                if self.drains > 0:
                    self.drains -= 1
                    self.fee = Decimal(0)              # another rail drew on the account a moment ago
                return False, {"_text": "Error: HTTP 400: Insufficient fee_collector balance"}, "400"
            self.fee -= Decimal(a["amount"])
            self._book(tool, a["target_agent_did"], Decimal(a["amount"]))
            return True, {"status": "completed"}, "200"
        return False, {"_text": f"Error: HTTP 404: no such tool {tool}"}, "404"


class _Throwaways:
    closed = 0
    fee_agents = 0      # V0654: the second agent is made once for all of the run's tries

    def __init__(self, rpc, parse, bag, tag):
        pass

    async def developer(self, role: str, verify: bool = True) -> Dict[str, Any]:
        return {"developer_id": 9, "access_token": "dev-jwt"}

    async def agent(self, dev: Dict[str, Any], label: str = "") -> Dict[str, Any]:
        if label == "fee":
            type(self).fee_agents += 1
            return {"did": DID2, "owner_jwt": "owner-jwt", "agent_jwt": "agent-jwt-2"}
        if label == "payout":      # V0671 71-T2
            return {"did": DID3, "owner_jwt": "owner-jwt", "agent_jwt": "agent-jwt-3"}
        return {"did": DID, "owner_jwt": "owner-jwt", "agent_jwt": "agent-jwt"}

    async def close(self) -> None:
        type(self).closed += 1


def _parse(body: Dict[str, Any]) -> Any:
    return body.get("result") if isinstance(body, dict) else {}


def _run(world: _World, monkeypatch) -> Dict[str, dict]:
    from agentvault_registry.api_tests.contracts.mcp_contracts import McpFixtureBag
    monkeypatch.setattr(eph, "Throwaways", _Throwaways)

    async def fast(_s):
        return None
    monkeypatch.setattr(eph.asyncio, "sleep", fast)
    bag = McpFixtureBag(sentinel_did="did:theprotocol:offline-sentinel", sentinel_jwt="sentinel-jwt",
                        developer_jwt="runner-dev-jwt", developer_id="1")
    bag.rpc_admin = world.admin            # type: ignore[attr-defined]
    bag.admin_lifecycle_rows = {}          # type: ignore[attr-defined]

    async def event_verifier(types: List[str], tool: str) -> Tuple[bool, Optional[str]]:
        missing = [t for t in types if t not in world.events]
        return (not missing), (f"no {missing} after {tool}" if missing else None)
    bag.event_verifier = event_verifier    # type: ignore[attr-defined]
    outcomes: Dict[str, dict] = {}
    asyncio.run(eph.lifecycle_earn_ephemeral_value(world.public, _parse, bag, outcomes))
    return outcomes


def _ok(row: dict) -> bool:
    return bool(row.get("healthy")) and not row.get("skip_reason") and not row.get("fail_reason")


def test_it_is_registered_with_the_earned_admin_lifecycles():
    assert "earn_ephemeral_value" in [lc["name"] for lc in earned_admin_dev.LIFECYCLES]


def test_a_standing_frame_moves_nothing_and_says_why(monkeypatch):
    monkeypatch.delenv(eph.EPHEMERAL_ENV, raising=False)
    w = _World()
    out = _run(w, monkeypatch)
    assert w.calls == []
    assert sorted(out) == sorted(effect_name(t) for t in eph.VALUE_TOOLS)
    assert all(eph.EPHEMERAL_ENV in str(r.get("skip_reason")) for r in out.values())


def test_an_ephemeral_frame_earns_both_and_mints_nothing(monkeypatch):
    monkeypatch.setenv(eph.EPHEMERAL_ENV, "true")
    _Throwaways.closed = 0
    w = _World()
    out = _run(w, monkeypatch)
    for tool in eph.VALUE_TOOLS:
        assert _ok(out[effect_name(tool)]), (tool, out[effect_name(tool)])
        assert "both moved" in out[effect_name(tool)].get("read_back", "")
    assert [t for t, _a in w.calls if t in eph.VALUE_TOOLS] == list(eph.VALUE_TOOLS)
    assert w.reg[DID] == Decimal("1") and w.reg[DID3] == Decimal("0.01") and w.fee == Decimal("3.01"), \
        "funded 1, returned 1; the run's own fee (5 in, 4 to its second agent, 0.02 to the account); paid 0.01 to the payout's own recipient (V0671 71-T2), not to the agent that paid the fee"
    assert "theprotocol_tegTreasuryIssue" not in [t for t, _a in w.calls]
    assert _Throwaways.closed == 1, "the agent and its developer are cleared away"


def test_a_payout_the_ledger_never_recorded_is_red(monkeypatch):
    monkeypatch.setenv(eph.EPHEMERAL_ENV, "true")
    out = _run(_World(ledger_skips=eph.DISTRIBUTE), monkeypatch)
    row = out[effect_name(eph.DISTRIBUTE)]
    assert not row["healthy"] and "the event store did not record" in str(row.get("fail_reason")), row
    assert _ok(out[effect_name(eph.RECEIVE)])


def test_a_return_the_ledger_never_recorded_is_red(monkeypatch):
    monkeypatch.setenv(eph.EPHEMERAL_ENV, "true")
    out = _run(_World(ledger_skips=eph.RECEIVE), monkeypatch)
    assert not out[effect_name(eph.RECEIVE)]["healthy"]


def test_a_funding_the_ledger_has_not_seen_yet_is_not_counted_in_the_move(monkeypatch):
    # V0650 (the trial pair nt261031x5, 10:2xZ): the baseline was read before the funding reached the ledger, and the
    # return of 1 read "the ledger's projection moved 0.0" (the funding's +1 and the return's -1 landing together).
    # RED on the code before: the baseline was one read
    monkeypatch.setenv(eph.EPHEMERAL_ENV, "true")
    out = _run(_World(ledger_lag=3), monkeypatch)
    for tool in eph.VALUE_TOOLS:
        assert _ok(out[effect_name(tool)]), (tool, out[effect_name(tool)])


def test_a_refused_funding_and_an_empty_fee_account_are_said(monkeypatch):
    monkeypatch.setenv(eph.EPHEMERAL_ENV, "true")
    out = _run(_World(held="0.5", fee="0", fund_refused=True), monkeypatch)
    assert "under the 1 unit" in str(out[effect_name(eph.RECEIVE)].get("skip_reason"))
    assert "the run's own fee was not paid" in str(out[effect_name(eph.DISTRIBUTE)].get("skip_reason"))


def test_the_payout_tool_names_the_agent_its_route_requires(monkeypatch):
    from agentvault_registry.mcp import tools_admin as T
    sent: List[Tuple[str, Dict[str, Any]]] = []

    async def post(_auth, path, json_body=None, **_k):
        sent.append((path, dict(json_body or {})))
        return {"ok": True}
    monkeypatch.setattr(T, "_admin_post", post)
    asyncio.run(T.distribute_from_fee_collector(None, target_agent_did=DID, amount="0.01", reason="manual_payout",
                                                reference_id="r-1"))
    assert sent == [("/api/v1/admin/fee-collector/distribute",
                     {"target_agent_did": DID, "amount": "0.01", "reason": "manual_payout", "reference_id": "r-1"})]
    refused = asyncio.run(T.distribute_from_fee_collector(None, target_agent_did="", amount="1", reason="x"))
    assert "target_agent_did" in str(refused.get("error"))
    schema = next(t for t in T.ADMIN_TOOL_SCHEMAS if t["name"] == "theprotocol_distributeFromFeeCollector")["inputSchema"]
    assert "target_agent_did" in schema["required"]


@pytest.fixture(autouse=True)
def _leave_a_current_event_loop():
    yield
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())


# ── V0651 (tester batch 3 item 3): the fee the run distributes is a fee the run paid ──────────────────────────────────
def test_a_fresh_fee_account_is_fed_by_the_runs_own_fee_and_paid_out(monkeypatch):
    monkeypatch.setenv(eph.EPHEMERAL_ENV, "true")
    w = _World(fee="0")
    out = _run(w, monkeypatch)
    row = out[effect_name(eph.DISTRIBUTE)]
    assert _ok(row), row
    transfers = [a for t, a in w.calls if t == "theprotocol_transferUnits"]
    assert len(transfers) == 1 and transfers[0]["amount"] == str(eph.FEE_TRANSFER)
    assert w.fee == Decimal("0.01"), "0.02 paid in by the run's own transfer, 0.01 paid out"
    assert "theprotocol_tegTreasuryIssue" not in [t for t, _a in w.calls]


def test_the_run_pays_its_own_fee_even_where_the_account_holds_enough(monkeypatch):
    # V0651 (the trial pair nt261031x9): an account that read enough was empty a moment later at the payout
    monkeypatch.setenv(eph.EPHEMERAL_ENV, "true")
    w = _World(fee="3")
    out = _run(w, monkeypatch)
    assert [t for t, _a in w.calls].count("theprotocol_transferUnits") == 1
    assert _ok(out[effect_name(eph.DISTRIBUTE)])


def _payouts(w: "_World") -> int:
    return [t for t, _a in w.calls].count(eph.DISTRIBUTE)


def test_a_payout_drained_once_is_paid_for_again_and_measured(monkeypatch):
    monkeypatch.setenv(eph.EPHEMERAL_ENV, "true")
    w = _World(fee="3", drains=1)
    out = _run(w, monkeypatch)
    assert _ok(out[effect_name(eph.DISTRIBUTE)]), out[effect_name(eph.DISTRIBUTE)]
    assert _payouts(w) == 2 and [t for t, _a in w.calls].count("theprotocol_transferUnits") == 2


def _transfers(w: "_World") -> int:
    return [t for t, _a in w.calls].count("theprotocol_transferUnits")


def test_a_payout_drained_twice_is_paid_for_again_and_measured_on_the_third_try(monkeypatch):
    # V0654 (at), item 19: up to eph.PAYOUT_TRIES tries (V0651 retried once)
    monkeypatch.setenv(eph.EPHEMERAL_ENV, "true")
    w = _World(fee="3", drains=2)
    row = _run(w, monkeypatch)[effect_name(eph.DISTRIBUTE)]
    assert _ok(row), row
    assert _payouts(w) == 3 and _transfers(w) == 3


def test_a_payout_drained_on_every_try_is_not_measured_and_says_why(monkeypatch):
    monkeypatch.setenv(eph.EPHEMERAL_ENV, "true")
    w = _World(fee="3", drains=eph.PAYOUT_TRIES)
    row = _run(w, monkeypatch)[effect_name(eph.DISTRIBUTE)]
    why = str(row.get("skip_reason"))
    assert not _ok(row) and f"on each of the run's {eph.PAYOUT_TRIES} tries" in why, row
    assert f"{eph.PAYOUT_TRIES} of the payouts were refused as drained" in why, why
    assert _payouts(w) == eph.PAYOUT_TRIES == _transfers(w), "never more than PAYOUT_TRIES tries"


def test_an_account_that_reads_empty_is_no_gate_the_run_pays_its_fee_and_pays_out_at_once(monkeypatch):
    """V0654 (at), item 19 made an empty READ a reason to pay again (V0653's first pair proof: the account read 0E-18 right after the run's own fee). V0671 71-T2
    removes the read before the payout altogether (it was the window): the run pays its fee and pays out, and the payout alone says whether the account held it.
    The scripted account is emptied before every read (read_drains) and the payout is measured on its first try, with one fee."""
    monkeypatch.setenv(eph.EPHEMERAL_ENV, "true")
    _Throwaways.fee_agents = 0
    w = _World(fee="0", read_drains=eph.PAYOUT_TRIES)
    row = _run(w, monkeypatch)[effect_name(eph.DISTRIBUTE)]
    assert _ok(row), row
    assert _transfers(w) == 1 and _payouts(w) == 1
    assert _Throwaways.fee_agents == 1, "one second agent for all of the run's tries"


def test_a_refusal_while_the_account_reads_enough_stays_red(monkeypatch):
    monkeypatch.setenv(eph.EPHEMERAL_ENV, "true")
    w = _World(fee="3", refuse_full=True)
    row = _run(w, monkeypatch)[effect_name(eph.DISTRIBUTE)]
    assert row.get("healthy") is False and "the read and the payout disagree" in str(row.get("fail_reason"))
    assert not row.get("skip_reason") and _payouts(w) == eph.PAYOUT_TRIES, (
        "refused on every try while the account read enough after each: the read and the payout disagree, a finding. (V0671 71-T2: one such refusal alone is another rail's "
        "draw refilled by a third's fee before the read, so it is paid for again; only the same disagreement on every try is red)")


def test_the_unnamed_refusal_of_an_emptied_account_is_paid_for_again(monkeypatch):
    monkeypatch.setenv(eph.EPHEMERAL_ENV, "true")
    w = _World(fee="3", lock_drains=1)
    row = _run(w, monkeypatch)[effect_name(eph.DISTRIBUTE)]
    assert _ok(row), row
    assert _payouts(w) == 2 and _transfers(w) == 2


def test_the_unnamed_refusal_while_the_account_holds_the_unit_stays_red(monkeypatch):
    monkeypatch.setenv(eph.EPHEMERAL_ENV, "true")
    w = _World(fee="3", lock_broken=True)
    row = _run(w, monkeypatch)[effect_name(eph.DISTRIBUTE)]
    assert row.get("healthy") is False and "fee_collector distribute failed" in str(row.get("fail_reason")), row
    assert not row.get("skip_reason") and _payouts(w) == 1, "nothing shows a draw: the first such refusal is the finding"


def test_the_unnamed_refusal_of_an_account_that_cannot_be_read_stays_red(monkeypatch):
    monkeypatch.setenv(eph.EPHEMERAL_ENV, "true")
    w = _World(fee="3", lock_drains=1, fee_unreadable=True)
    row = _run(w, monkeypatch)[effect_name(eph.DISTRIBUTE)]
    assert row.get("healthy") is False and not row.get("skip_reason") and _payouts(w) == 1, row


def test_a_fee_the_run_could_not_pay_is_said(monkeypatch):
    monkeypatch.setenv(eph.EPHEMERAL_ENV, "true")
    out = _run(_World(fee="0", transfer_refused=True), monkeypatch)
    why = str(out[effect_name(eph.DISTRIBUTE)].get("skip_reason"))
    assert "the run's own fee was not paid" in why and "the transfer that pays the fee answered HTTP 403" in why, why


# ── V0671 71-T2: the payout is proved by its own recipient, not by the shared fee account ──────────────────────────────────────────

def _payout_calls(w):
    return [i for i, (t, a) in enumerate(w.calls) if t == eph.DISTRIBUTE]


def test_a_draw_a_moment_after_the_runs_own_fee_does_not_make_the_payout_unmeasurable(monkeypatch):
    monkeypatch.setenv(eph.EPHEMERAL_ENV, "true")
    """V0670's pair proof: the federation and lifecycle suites run side by side and another rail empties the account between the step's read and its payout. A step that
    pays out right after its own fee, and proves it on the recipient's own registry and ledger, is not beaten by that."""
    w = _World(fee="0", draw_after_calls=2)
    out = _run(w, monkeypatch)
    row = out[effect_name(eph.DISTRIBUTE)]
    assert _ok(row), row
    assert "both moved" in (row.get("read_back") or ""), row
    assert len([c for c in w.calls if c[0] == "theprotocol_transferUnits"]) == 1, "one fee, one payout: no retry was needed"


def test_the_shared_account_is_not_read_before_the_payout(monkeypatch):
    monkeypatch.setenv(eph.EPHEMERAL_ENV, "true")
    w = _World(fee="3")
    _run(w, monkeypatch)
    names = [t for t, _a in w.calls]
    first_payout = names.index(eph.DISTRIBUTE)
    assert eph.FEE_INFO not in names[:first_payout], "a read of the shared account before the payout is a window the other suite can draw in"


def test_the_payout_goes_to_an_agent_that_holds_nothing_else_and_is_measured_on_it(monkeypatch):
    monkeypatch.setenv(eph.EPHEMERAL_ENV, "true")
    w = _World(fee="3")
    out = _run(w, monkeypatch)
    assert _ok(out[effect_name(eph.DISTRIBUTE)])
    paid = [a for t, a in w.calls if t == eph.DISTRIBUTE]
    assert paid and all(a["target_agent_did"] == DID3 for a in paid), "the payout's recipient is its own agent, never the one that paid the fee"
    assert w.reg[DID3] == eph.FEE_UNIT and w.led[DID3] == eph.FEE_UNIT, "the recipient holds the payout and nothing else, on the registry and on the ledger"
