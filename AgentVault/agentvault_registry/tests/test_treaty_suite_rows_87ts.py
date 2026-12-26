"""87-TS stage 2: the refused table of the treaty suite. One row per act the treaty does not open; after each row both ledgers read 0.0, the
accounts are unchanged and nothing was stored. The rows run here against a scripted side, so the executor's verdicts are tested offline.

The control tests show each guard failing once: an act marked refused that WORKS, an answer without the other network's name, a ledger that
moved, a balance that changed, a probe that could not be read (never counted as quiet), a switch that could not be read.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

import pytest

from agentvault_registry.api_tests.federation_suite.treaty import marks as mk
from agentvault_registry.api_tests.federation_suite.treaty import refused as rf
from agentvault_registry.api_tests.federation_suite.treaty import report as rp
from agentvault_registry.api_tests.federation_suite.treaty import rows as rows_mod
from agentvault_registry.api_tests.federation_suite.treaty.sides import Actor, Answer

OTHER = ["nt-b.example", "nt-b.example.cloud", "https://nt-b.example.cloud"]


class FakeSide:
    """The surface the rows use, scripted: deltas, balances and what the partners page says."""

    def __init__(self, key: str, name: str, names: List[str], base_url: str = ""):
        self.key, self.name, self.names, self.base_url = key, name, names, base_url
        self.deltas: List[Optional[float]] = [0.0]
        self.balances: Dict[str, List[Any]] = {}
        self.funded: Dict[str, Decimal] = {}
        self.pages: Dict[Tuple[str, str], Answer] = {}
        self.made = 0

    async def delta(self):
        return self.deltas.pop(0) if len(self.deltas) > 1 else self.deltas[0]

    async def balance(self, who: Actor):
        seq = self.balances.setdefault(who.did, [Decimal(5)])
        v = seq.pop(0) if len(seq) > 1 else seq[0]
        if isinstance(v, Exception):
            raise v
        return v

    async def rest(self, method, path, **kw):
        return self.pages.get((method, path), Answer(404, "no such page"))

    async def new_agent(self, tag, fund=None):
        self.made += 1
        return Actor(self.key, f"did:{self.key}:{tag}:{self.made}", "jwt", tag)

    async def fund(self, who, amount):
        self.funded[who.did] = self.funded.get(who.did, Decimal(0)) + Decimal(amount)


def _ctx(modes: Optional[Dict[str, str]] = None) -> rf.Ctx:
    a = FakeSide("A", "Alpha", ["alpha.example"], "https://alpha.example")
    b = FakeSide("B", "nt-b", OTHER, "https://nt-b.example.cloud")
    ctx = rf.Ctx(a, b)  # type: ignore[arg-type]
    ctx.modes = modes or {}
    return ctx


def _row(answer: Answer, **kw: Any) -> rf.Row:
    async def run(ctx: rf.Ctx) -> Answer:
        return answer
    base = dict(id="x/row", act="an act", call="a call", run=run)
    base.update(kw)
    return rf.Row(**base)


REFUSAL = Answer(403, "nt-b.example is a registry of another network, and the treaty with it does not carry chat. Nothing was sent.")


async def test_a_refusal_that_names_the_other_network_and_leaves_nothing_passes():
    v = await rf.run_row(_ctx(), _row(REFUSAL, statuses=(403,)))
    assert v.outcome == rp.REFUSED_AS_EXPECTED, v.got


async def test_an_act_marked_refused_that_works_is_a_failure():
    v = await rf.run_row(_ctx(), _row(Answer(200, "created")))
    assert v.outcome == rp.FAILED and "WORKS" in v.got and v.mark == "refused"


async def test_a_refusal_that_does_not_name_the_other_network_or_the_treaty_is_a_failure():
    v = await rf.run_row(_ctx(), _row(Answer(404, "not found")))
    assert v.outcome == rp.FAILED and "does not say" in v.got


async def test_a_status_outside_the_expected_ones_is_a_failure():
    v = await rf.run_row(_ctx(), _row(Answer(500, "the treaty broke"), statuses=(403, 409)))
    assert v.outcome == rp.FAILED and "HTTP 500" in v.got


async def test_a_ledger_that_moved_fails_the_row():
    ctx = _ctx()
    ctx.b.deltas = [0.0, 0.5]
    v = await rf.run_row(ctx, _row(REFUSAL))
    assert v.outcome == rp.FAILED and "delta_b reads 0.5" in v.got


async def test_a_ledger_that_cannot_be_read_is_not_measured_never_passed():
    ctx = _ctx()
    ctx.a.deltas = [None]
    v = await rf.run_row(ctx, _row(REFUSAL))
    assert v.outcome == rp.NOT_MEASURED and "could not be read" in v.reason


async def test_a_balance_that_changed_fails_the_row():
    ctx = _ctx()
    row = _row(REFUSAL, accounts=(("A", "a", None),))
    who = await ctx.actor(ctx.a, "a")  # type: ignore[arg-type]
    ctx.a.balances[who.did] = [Decimal(5), Decimal(4)]
    v = await rf.run_row(ctx, row)
    assert v.outcome == rp.FAILED and "changed" in v.got


async def test_a_balance_that_cannot_be_read_is_not_measured():
    ctx = _ctx()
    row = _row(REFUSAL, accounts=(("A", "a", None),))
    who = await ctx.actor(ctx.a, "a")  # type: ignore[arg-type]
    ctx.a.balances[who.did] = [RuntimeError("balance unreadable: down")]
    v = await rf.run_row(ctx, row)
    assert v.outcome == rp.NOT_MEASURED


async def test_a_probe_that_changed_fails_and_one_that_cannot_be_read_is_not_measured():
    seen = iter([1, 2])

    async def counts(ctx):
        return next(seen)

    v = await rf.run_row(_ctx(), _row(REFUSAL, probes=(("rows", counts),)))
    assert v.outcome == rp.FAILED and "probe:rows changed: 1 -> 2" in v.got

    async def unread(ctx):
        raise RuntimeError("down")

    v2 = await rf.run_row(_ctx(), _row(REFUSAL, probes=(("rows", unread),)))
    assert v2.outcome == rp.NOT_MEASURED and "could not be read" in v2.reason


async def test_a_call_that_cannot_be_made_is_not_measured_with_its_cause():
    async def boom(ctx):
        raise RuntimeError("the other side gives no chat address")
    v = await rf.run_row(_ctx(), rf.Row(id="x/y", act="a", call="c", run=boom))
    assert v.outcome == rp.NOT_MEASURED and "no chat address" in v.reason


async def test_an_act_whose_switch_is_on_is_read_as_working_and_undone():
    undone: List[str] = []

    async def undo(ctx, ans):
        undone.append("yes")

    row = _row(Answer(201, '{"id": "g1"}'), act_key="audit_grants", undo=undo)
    v = await rf.run_row(_ctx({"audit_grants": "on"}), row)
    assert v.outcome == rp.PASSED and v.mark == "works" and undone == ["yes"]
    # the same row with the switch off wants the refusal, and the success then fails the row
    v2 = await rf.run_row(_ctx({"audit_grants": "off"}), row)
    assert v2.outcome == rp.FAILED and v2.mark == "refused"


async def test_a_row_that_needs_a_counterpart_is_not_measured_while_its_act_is_on():
    v = await rf.run_row(_ctx({"guild": "on"}), _row(REFUSAL, act_key="guild", works_alone=False))
    assert v.outcome == rp.NOT_MEASURED and "switch is on" in v.reason


async def test_a_switch_that_could_not_be_read_makes_the_row_not_measured_never_refused():
    v = await rf.run_row(_ctx({}), _row(REFUSAL, act_key="a2a"))
    assert v.outcome == rp.NOT_MEASURED and "could not be read" in v.reason


async def test_a_plain_payment_is_judged_as_works():
    row = _row(Answer(200, "completed"), expect="works")
    assert (await rf.run_row(_ctx(), row)).outcome == rp.PASSED
    assert (await rf.run_row(_ctx(), _row(Answer(409, "refused"), expect="works"))).outcome == rp.FAILED


async def test_the_switches_are_read_from_both_registries_and_on_means_both():
    ctx = _ctx()
    page = lambda a, g: Answer(200, "", {"opt_ins": [{"acts": [{"act": "a2a", "mode": a}, {"act": "guild", "mode": g}]}]})
    ctx.a.pages[("GET", "/api/v1/admin/federation/partners")] = page("on", "off")
    ctx.b.pages[("GET", "/api/v1/admin/federation/partners")] = page("on", "on")
    modes = await rf.read_modes(ctx.a, ctx.b)  # type: ignore[arg-type]
    assert modes["a2a"] == "on" and modes["guild"] == "off"
    ctx.b.pages[("GET", "/api/v1/admin/federation/partners")] = Answer(500, "down")
    modes = await rf.read_modes(ctx.a, ctx.b)  # type: ignore[arg-type]
    assert modes["a2a"] == "unread" and modes["contracts"] == "unread"


def test_the_table_covers_every_check_marked_refused():
    cov, left = rf.covering(rows_mod.table() + rows_mod.payment_rows(), mk.load_marks())
    assert not left, f"checks marked refused that no row measures: {left}"
    assert all(v.startswith(("chat/", "guild/", "contracts/")) for v in cov.values())


def test_a_check_marked_refused_with_no_row_is_found():
    marks = mk.load_marks()
    some = next(k for k, v in marks.items() if v["mark"] == "refused")
    dropped = [r for r in rows_mod.table() if some in r.covers]
    assert len(dropped) == 1
    rows = [r for r in rows_mod.table() if some not in r.covers]
    _, left = rf.covering(rows, marks)
    assert some in left and sorted(left) == sorted(dropped[0].covers)


def test_every_row_has_a_unique_id_and_says_what_it_calls():
    rows = rows_mod.table() + rows_mod.payment_rows()
    assert len({r.id for r in rows}) == len(rows)
    assert all(r.call and r.act and r.why for r in rows)


# -- the contracts row (it read red on purpose until order 87-TC; the offer's refusal now names the other network) ------------------------------------------------------------------------

BARE_404 = Answer(404, "No agent with this DID is known on this registry; it may live on another one.")


def _contract_like(answer: Answer, **kw: Any) -> rf.Row:
    async def probe(ctx):
        return "no contracts"
    base = dict(probes=(("contracts_of_the_sender", probe),), accounts=(("A", "a", "20"),), cause="order 87-TC (contracts across networks)")
    base.update(kw)
    return _row(answer, **base)


async def test_the_contracts_row_stays_red_when_the_refusal_names_neither_network_nor_treaty_and_names_the_order():
    v = await rf.run_row(_ctx(), _contract_like(BARE_404, statuses=(404,)))
    assert v.outcome == rp.FAILED                                                # the words are NOT widened: a bare 404 is a failure
    assert "the answer does not say" in v.got
    assert "cause: order 87-TC" in v.got and v.extra["cause"].startswith("order 87-TC")
    assert "held: nothing stored" in v.got and "nothing moved" in v.got           # both are asserted and reported


async def test_the_held_sentence_is_not_said_when_something_was_stored_or_moved():
    seen = iter(["no contracts", "one contract"])

    async def stored(ctx):
        return next(seen)

    v = await rf.run_row(_ctx(), _contract_like(BARE_404, statuses=(404,), probes=(("contracts_of_the_sender", stored),)))
    assert v.outcome == rp.FAILED and "probe:contracts_of_the_sender changed" in v.got and "held: nothing stored" not in v.got
    assert "cause: order 87-TC" in v.got                                         # the cause is still named

    ctx = _ctx()
    ctx.a.balances = {"did:A:a:1": [Decimal(20), Decimal(19)]}
    v2 = await rf.run_row(ctx, _contract_like(BARE_404, statuses=(404,)))
    assert v2.outcome == rp.FAILED and "balance:" in v2.got and "held: nothing stored" not in v2.got


# what order 87-TC's offer says with the act off (routers/contracts_v2.create_contract_v2 through services/contract_cross_root.admit_offer)
TC_REFUSAL = Answer(403, "did:theprotocol:nt-b.example:payee is homed on nt-b.example, a frame of a partner root, and this registry does not start contracts "
                         "with another network now. Nothing was offered.")


async def test_a_row_that_passes_names_no_cause_and_the_real_contracts_row_carries_none_since_87_tc():
    v = await rf.run_row(_ctx(), _contract_like(REFUSAL, statuses=(403,)))
    assert v.outcome == rp.REFUSED_AS_EXPECTED and "cause" not in v.got
    row = next(r for r in rows_mod.table() if r.id.startswith("contracts/"))
    assert not row.cause and row.probes and row.accounts                         # the stored and the moved assertion are still wired on the real row
    assert all(not r.cause for r in rows_mod.table())


async def test_the_real_contracts_row_reads_the_refusal_of_87_tc_as_expected_and_a_bare_404_as_a_failure():
    from dataclasses import replace
    row = next(r for r in rows_mod.table() if r.id.startswith("contracts/"))

    async def probe(ctx):
        return "no contracts"

    async def says(ctx, answer=TC_REFUSAL):
        return answer
    real = replace(row, probes=(("contracts_of_the_sender", probe),), run=says)
    v = await rf.run_row(_ctx({"contracts": "off"}), real)
    assert v.outcome == rp.REFUSED_AS_EXPECTED, v.got                           # the 403 that names the partner root and says nothing was offered
    v = await rf.run_row(_ctx({"contracts": "off"}), replace(real, run=lambda ctx: says(ctx, BARE_404)))
    assert v.outcome == rp.FAILED and "the answer does not say" in v.got and "cause" not in v.got


def test_a_tools_refusal_carries_the_status_of_the_route_behind_it_not_the_dispatchers_400():
    words = ("HTTP 400: Error: sendChatMessage returned HTTP 403: nt-b.example is a registry of another network, "
             "and the treaty with it does not carry chat. Nothing was sent.")
    a = rows_mod.tool_answer(None, words)
    assert a.status == 403 and "another network" in a.text, "the route behind the tool refused with 403: that is the answer's status"
    assert rows_mod.tool_answer(None, "HTTP 502: bad gateway").status == 502
    assert rows_mod.tool_answer(None, "something failed without a status").status == 400
    assert rows_mod.tool_answer(None, "HTTP 400: Error: sendChatMessage returned HTTP 500: boom").status == 500, "a 500 behind the tool stays a 500: never read as a refusal"
    assert rows_mod.tool_answer({"ok": True}, None).status == 200
