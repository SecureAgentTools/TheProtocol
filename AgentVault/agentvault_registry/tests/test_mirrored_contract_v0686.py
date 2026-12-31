"""V0686 86-MR: one settlement authority per escrow. A contract made from a Guild order (origin_surface 'guild') shows the order, and the
order alone settles the escrow: services/contract_settlement.refuse_mirrored answers 409 and names the order.

Here: the rule itself, the three functions that pay, and a census of the registry's source. Every function that pays a contract, settles one
for a ruling, writes a contract's or a milestone's state, or writes its trail asks the rule first, or stands in EXEMPT with the reason it
need not and the acts that reason covers. A new one that does neither fails the census. What each route answers and leaves behind, on a real
PostgreSQL: test_mirrored_contract_v0686_db.py.
"""
from __future__ import annotations

import ast
import pathlib
import re
from collections import Counter
from decimal import Decimal
from types import SimpleNamespace
from typing import Dict, List, NamedTuple, Optional, Tuple

import pytest
from fastapi import HTTPException

import agentvault_registry
from agentvault_registry import models
from agentvault_registry.routers import contracts_v2 as v2
from agentvault_registry.services import contract_settlement as cs, escrow, guild_contract_mirror as mirror

SHOWS = {"id": "ctr_1", "origin_surface": "guild", "origin_ref": "gwo_1", "client_did": "did:client", "provider_did": "did:provider",
         "payee_did": None, "status": "in_progress", "escrow_ref": "guildref:gwo_1:hold", "total_amount": Decimal(10), "currency": "ECU",
         "fee_bps": 0, "counterparty_home_registry": None}


class Untouched:
    """A session nothing may use."""

    def __getattr__(self, name):
        raise AssertionError(f"the session was used ({name}) before the rule was asked")


# ── the rule ──────────────────────────────────────────────────────────────────────────────────

def test_the_rule_names_the_order_to_act_on():
    with pytest.raises(HTTPException) as e:
        cs.refuse_mirrored(SHOWS)
    assert e.value.status_code == 409
    assert e.value.detail == cs.mirror_refusal(SHOWS) == ("Contract ctr_1 mirrors Guild order gwo_1, which holds the escrow and settles it: "
                                                          "act on the order.")
    assert "mirrors a Guild order, which" in cs.mirror_refusal({**SHOWS, "origin_ref": None})


@pytest.mark.parametrize("origin", ["direct", "api", "template", "discovery", "legacy"])
def test_a_contract_with_its_own_escrow_is_no_matter_of_this_rule(origin):
    own = {**SHOWS, "origin_surface": origin, "origin_ref": "did:an-agent", "escrow_ref": "ctrref:ctr_1"}
    assert cs.mirror_refusal(own) is None and cs.refuse_mirrored(own) is None


def test_a_row_read_without_its_origin_is_never_taken_for_one_with_its_own_escrow():
    row = {k: v for k, v in SHOWS.items() if k != "origin_surface"}
    with pytest.raises(KeyError):
        cs.refuse_mirrored(row)
    column = models.Contract.__table__.c.origin_surface
    assert column.nullable is False, "so a stored row always answers, and a query's `<> 'guild'` leaves no contract out"


@pytest.mark.parametrize("pay", [
    lambda db: cs.drive_release(db, dict(SHOWS), {"seq": 1, "amount": Decimal(10)}, actor_did="did:client", auth_header="Bearer x"),
    lambda db: cs.refund_remainder(db, dict(SHOWS), actor="did:client"),
    lambda db: cs.resolve_split(db, dict(SHOWS), 50, actor="admin:1"),
], ids=["drive_release", "refund_remainder", "resolve_split"])
async def test_the_three_that_pay_ask_before_any_read_and_any_leg(monkeypatch, pay):
    async def leg(*a, **kw):
        raise AssertionError("a leg ran before the rule was asked")
    monkeypatch.setattr(escrow, "escrow_payout", leg)
    monkeypatch.setattr(escrow, "escrow_deposit", leg)
    with pytest.raises(HTTPException) as e:
        await pay(Untouched())
    assert e.value.status_code == 409 and "gwo_1" in e.value.detail


@pytest.mark.parametrize("act, party", [
    (lambda hand: v2.release_milestone("ctr_1", 1, v2.ReleaseIn(), SimpleNamespace(headers={}), agent=hand, db=Untouched()), "client_did"),
    (lambda hand: v2.accept_contract_v2("ctr_1", SimpleNamespace(headers={}), agent=hand, db=Untouched()), "provider_did"),
], ids=["release", "accept"])
async def test_a_hands_act_is_refused_before_its_principals_proof_is_asked_for(monkeypatch, act, party):
    async def load(_db, _cid):
        return dict(SHOWS)

    async def principal(_db, _agent, _request):
        return SHOWS[party]

    async def no_copy(_db, _cid):
        return None
    asked = []

    async def gate(*a, **kw):
        asked.append(a)
    for where, name, stands_in in ((v2, "_require_enabled", lambda: None), (v2, "_must_load", load), (v2, "_party_of_record", principal),
                                   (v2, "_replica_row", no_copy), (v2._rb, "gate", gate), (v2._ep, "gate", gate),
                                   (v2.liab, "check_liability_gate", gate)):
        monkeypatch.setattr(where, name, stands_in)
    with pytest.raises(HTTPException) as e:
        await act(SimpleNamespace(did="did:a-hand"))
    assert e.value.status_code == 409 and "gwo_1" in e.value.detail and asked == [], "a proof is used once, and is not spent on a refusal"


def test_an_order_is_never_shown_as_a_draft_or_an_open_offer():
    """What the sweeps of EXEMPT rest on that take a draft or an open offer alone."""
    assert {contract for contract, _milestone in mirror._MAP.values()} == {"agreed", "in_progress", "completed", "disputed", "cancelled"}


# ── the census ────────────────────────────────────────────────────────────────────────────────

ROOT = pathlib.Path(agentvault_registry.__file__).resolve().parent
SKIP_DIRS = ("api_tests", "static")        # the API tester's flows and the console's sources
HOME = "services/contract_settlement.py"

# what settles a contract and what asks the rule, each with the place of the contract's row among its arguments (None: it takes another row)
SETTLES = {"drive_release": 1, "refund_remainder": 1, "resolve_split": 1, "settle_linked_contract_for_ruling": None, "_pay_end": 1, "_pay_legs": None}
ASKS = {"refuse_mirrored": 0, "closes_alone": None}
LEFT_OUT = "origin_surface <> 'guild'"     # a sweep's own read passes such contracts over
SWEEPS = {"background_tasks/contract_reaper.py::_sweep_stuck_releasing", "background_tasks/contract_reaper.py::_sweep_deadline_disputes",
          "background_tasks/contract_reaper.py::_sweep_owed_payouts", "services/funds_hold.py::_redrive_ruling_splits"}
# the escrow's own rail and what else it pays (an order, a template, a bond, a workflow); anywhere else a payout is taken for a contract's
PAYS_MORE = {"services/escrow.py", "services/escrow_end.py", "services/guild_escrow.py", "services/reputation_bond.py", "services/workflow_templates.py",
             "services/held_payout.py", "routers/guild.py", "routers/contract_templates.py", "background_tasks/guild_order_reaper.py",
             "background_tasks/open_transfer_sweeper.py"}

VALUE = "\x00"                             # stands where a value is put into a string
TABLE = r'(?:ONLY )?(?:public\.)?"?(contracts|contract_milestones|contract_events)"?(?![\w.])'
ROWS = re.compile(rf"\b(INSERT INTO|DELETE FROM) {TABLE}", re.I)
SETS = re.compile(rf"\bUPDATE (?:{TABLE}|{VALUE})(?: AS)?(?: (?!SET\b)\w+)? SET\b(.*?)(?=\bWHERE\b|\bRETURNING\b|$)", re.I)
STATE = re.compile(r"\b(?:status|escrow_ref|origin_surface|origin_ref|total_amount|amount)\b", re.I)
A_VALUE = re.compile(rf"{VALUE}|%|(?<!')\{{\w*\}}|^\s*$")

EXEMPT = {
    "background_tasks/contract_reaper.py::_sweep_expired_offers": ("an open offer alone", "contracts.status, trail"),
    "background_tasks/contract_reaper.py::_end_accept": (
        "an agreed contract without an escrow reference; one made from an order has the order's", "contracts.status, 2 trail"),
    "routers/contracts.py::_do_accept": ("a draft or an open offer alone, and its own claim after", "2 contracts.status, 2 trail"),
    "routers/contracts_v2.py::mint_contract": (
        "writes a new contract with its own escrow", "insert into contract_milestones, insert into contracts, 2 trail"),
    "routers/quantum_acceptance.py::_record": ("a contract takes its test as a draft or an open offer, and a verdict only with a test", "trail"),
    "services/acceptance.py::_record": ("a contract takes its test as a draft or an open offer, and a verdict only with a test", "trail"),
    "services/physical_weights.py::release_gate": ("_release_part runs it, behind its check", "trail"),
    "services/asleep_moves.py::note": (
        "writes the history line of the dates _contracts moved, whose own read passes mirrored contracts over", "trail"),
    "services/contract_settlement.py::audit": ("writes the trail for its callers, which are read here", "trail"),
    "services/contract_change.py::_over": (
        "V0691 91-CH3: notes a signed change that does not hold; a mirrored contract has none (may_change refuses it)", "trail"),
    "services/contract_change.py::finish_returned": (
        "V0691 91-CH3: pays back what a signed change owes; a mirrored contract has none (may_change refuses it)", "_pay_legs"),
    "services/contract_settlement.py::write_step": ("V0691 91-CH2: the step alone, for its callers, which are read here", "insert into contract_events"),
    # what the settlement's acts share: HELPERS below names who runs each one
    "services/contract_settlement.py::units_set_aside": ("ends an accept, whose callers are read here", "contracts.escrow_ref, trail"),
    "services/contract_settlement.py::accept_unconfirmed": ("notes an accept that did not end, whose callers are read here", "trail"),
    "services/contract_settlement.py::claim_release": ("notes the claim of a release, whose callers are read here", "trail"),
    "services/contract_settlement.py::claim_end": ("notes the claim of an end, whose callers are read here", "trail"),
    "services/contract_cross_root.py::finish_return": (
        "V0688 87-TC: the payment of a part that return_unsubmitted claimed (it asks first); the sweep finishes it from that claim's event", "_pay_legs, trail"),
    "services/contract_settlement.py::_pay_legs": (
        "the legs of the three that pay, behind their check", "2 a leg"),
    "services/contract_settlement.py::_release_stopped": ("the end of a release that stopped, behind its check", "contract_milestones.status, trail"),
    "services/contract_settlement.py::_pay_end": ("the refund's and the split's payout, behind their check", "_pay_legs, contract_milestones.status, 2 trail"),
    "services/contract_settlement.py::_pay_signed": ("V0691 91-CH2: the legs of a split both sides signed, behind resolve_split's check", "_pay_end"),
    "services/guild_contract_mirror.py::_ensure_contract": (
        "the contract is made from its order here",
        "delete from contracts, insert into contract_events, insert into contract_milestones, insert into contracts"),
    "services/guild_contract_mirror.py::sync_from_order": (
        "the contract follows its order here", "contract_milestones.a value.status, contracts.a value.status, insert into contract_events"),
    "services/work_steps.py::_mirror": (
        "the part that shows an order takes the order's round: its dates and its number, no state and no units", "contract_milestones.a value"),
    "services/work_steps.py::_update": (
        "the statement of a round's values, for an order's row or a part's: the three routes of a contract ask before they run it", "a table.a value"),
    "services/spend_doors.py::<module>": ("a table that names functions for the walk of 89-LH; it runs none of them", "drive_release, handed on"),
}


HOME_OF = HOME + "::"
HELPERS = {                                # a helper of the settlement that asks nothing itself, and every function that runs it
    "units_set_aside": {"routers/contracts_v2.py::accept_as", "routers/contracts.py::_do_accept", "background_tasks/contract_reaper.py::_end_accept"},
    "accept_unconfirmed": {"routers/contracts_v2.py::accept_as", "routers/contracts.py::_do_accept"},
    "claim_release": {"routers/contracts_v2.py::_release_part", "routers/contracts.py::approve_contract_completion",
                      "services/contract_cross_root.py::pay_handed_in", HOME_OF + "_go_on"},
    "claim_end": {"routers/contracts_v2.py::cancel_as", "routers/contracts_v2.py::admin_resolve_contract", "routers/contracts.py::mark_contract_failed",
                  "services/contract_ways.py::split_claim",
                  HOME_OF + "settle_linked_contract_for_ruling", "services/contract_cross_root.py::cancel_whole",
                  "services/contract_cross_root.py::return_all"},
    "_release_stopped": {HOME_OF + "drive_release"},
    "_pay_legs": {HOME_OF + "drive_release", HOME_OF + "_pay_end", "services/contract_cross_root.py::finish_return",
                  "services/contract_change.py::finish_returned"},
    "_pay_end": {HOME_OF + "refund_remainder", HOME_OF + "resolve_split", HOME_OF + "_pay_signed"},
    "_pay_signed": {HOME_OF + "resolve_split"},          # V0691 91-CH2: the legs of a split both sides signed
}


class Act(NamedTuple):
    line: int
    what: str
    way: tuple                             # each statement list above it, and its place there
    row: Optional[str] = None              # the contract it is about, where the call says so


def _name(f) -> str:
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""


def _text_of(node) -> Optional[str]:
    """A string's text, also of one put together, with VALUE where a value goes; None for what is no string."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else VALUE for v in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod)):
        left, right = _text_of(node.left), _text_of(node.right) if isinstance(node.op, ast.Add) else ""
        return None if left is None and right is None else (left or VALUE) + (VALUE if right is None else right)
    return None


def _writes(said: str) -> Optional[str]:
    """What a statement writes that the rule is about: rows of the contract's tables, or the columns that hold its state, escrow or amount."""
    row = ROWS.search(said)
    if row:
        return f"{row[1]} {row[2]}".lower()
    sets = SETS.search(said)
    if not sets:
        return None
    columns = {c.lower() for c in STATE.findall(sets[2])} | ({"a value"} if A_VALUE.search(sets[2]) else set())
    return ".".join([(sets[1] or "a table").lower(), *sorted(columns)]) if columns else None


def _own(fn) -> List[Tuple[ast.AST, tuple]]:
    """Every node that is the function's own, with its way; not its docstring, and not what a nested function or class holds."""
    out: List[Tuple[ast.AST, tuple]] = []
    first = fn.body[0] if fn.body else None
    doc = first if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) else None

    def take(node, way):
        if node is doc or isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return
        out.append((node, way))
        if _text_of(node) is None:         # a string is read whole, above its parts
            into(node, way)

    def into(node, way):
        for _field, value in ast.iter_fields(node):
            statements = isinstance(value, list) and value and isinstance(value[0], ast.stmt)
            for i, child in enumerate(value if isinstance(value, list) else [value]):
                if isinstance(child, ast.AST):
                    take(child, (*way, (id(value), i)) if statements else way)
    into(fn, ())
    return out


def scan(source: str, rel: str) -> Dict[str, dict]:
    """{"rel::Qual.name": {"acts": [...], "asks": [...], "span": (first, last)}} for every function that settles a contract, writes its state
    or its trail, or pays for it, and for every paying function that is named without being called. What stands in no function counts for
    its class or for "<module>"."""
    out: Dict[str, dict] = {}
    tree = ast.parse(source)
    spine = {"contract_settlement"} | {a.asname or a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
                                       for a in n.names if a.name.split(".")[-1] == "contract_settlement"}

    def read(fn, qual):
        nodes, acts, asks, called = _own(fn), [], [], set()
        said = [(n, way, " ".join(t.split())) for n, way in nodes for t in [_text_of(n)] if t is not None]
        a_contracts = rel not in PAYS_MORE or any(t.startswith("ctrref:") or t == "escrow_ref" for _n, _way, t in said)

        def row(call, place):
            return ast.dump(call.args[place]) if place is not None and len(call.args) > place else None
        for n, way in nodes:
            if isinstance(n, ast.ImportFrom) and (n.module or "").split(".")[-1] == "contract_settlement":
                acts += [Act(n.lineno, f"{a.name} by name", way) for a in n.names if a.name in {*SETTLES, "audit", "write_step"}]
            if not isinstance(n, ast.Call):
                continue
            name = _name(n.func)
            called.add(id(n.func))
            receiver = n.func.value.id if isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name) else None
            if name in SETTLES:
                acts.append(Act(n.lineno, name, way, row(n, SETTLES[name])))
            elif name in ASKS:
                asks.append(Act(n.lineno, name, way, row(n, ASKS[name])))
            elif name in ("audit", "write_step") and (receiver in spine or (rel == HOME and receiver is None)):     # 91-CH2: its half
                acts.append(Act(n.lineno, "trail", way))
            elif name in ("escrow_payout", "pay_legs") and a_contracts:
                acts.append(Act(n.lineno, "a leg", way))
        for n, way in nodes:
            named = n.value if isinstance(n, ast.Constant) else _name(n) if id(n) not in called else ""
            if named in {*SETTLES, "escrow_payout", "pay_legs"}:
                acts.append(Act(n.lineno, f"{named}, handed on", way))
        for n, way, t in said:
            written = _writes(t)
            if written:
                acts.append(Act(n.lineno, written, way))
            if LEFT_OUT in t and f"{rel}::{qual}" in SWEEPS:
                asks.append(Act(n.lineno, "its read", ()))
        if acts:
            out[f"{rel}::{qual}"] = {"acts": sorted(acts), "asks": asks, "span": (getattr(fn, "lineno", 1), getattr(fn, "end_lineno", 0))}

    def visit(node, stack):
        for child in ast.iter_child_nodes(node):
            inside = stack
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                inside = [*stack, child.name]
                read(child, ".".join(inside))
            visit(child, inside)
    read(tree, "<module>")
    visit(tree, [])
    return out


def _stands_before(ask: Act, act: Act) -> bool:
    """The question is a statement the act's own way has passed, so it cannot stand in another branch or under a `try` the act is not under;
    and it is about the same contract where both say which. A sweep's read answers for all that follows it."""
    if not ask.way:
        return ask.line < act.line
    block, place = ask.way[-1]
    return any(b == block and i > place for b, i in act.way) and (ask.row == act.row or None in (ask.row, act.row))


def unasked(found: Dict[str, dict]) -> Dict[str, List[str]]:
    """{function: the acts that no question stands before}."""
    silent = {name: [a.what for a in f["acts"] if not any(_stands_before(q, a) for q in f["asks"])] for name, f in found.items()}
    return {name: whats for name, whats in silent.items() if whats}


def summary(whats: List[str]) -> str:
    return ", ".join(f"{n} {what}" if n > 1 else what for what, n in sorted(Counter(whats).items()))


def _sources() -> Dict[str, str]:
    paths = {p.relative_to(ROOT).as_posix(): p for p in sorted(ROOT.rglob("*.py"))}
    return {rel: p.read_text(encoding="utf-8") for rel, p in paths.items() if rel.split("/", 1)[0] not in SKIP_DIRS}


SOURCES = _sources()
TREE = {name: f for rel, source in SOURCES.items() for name, f in scan(source, rel).items()}
ASKING = sorted(set(TREE) - set(EXEMPT))


def test_every_function_that_acts_on_a_contract_asks_first_or_says_why_it_need_not():
    silent = {name: whats for name, whats in unasked(TREE).items() if name not in EXEMPT}
    assert silent == {}, "ask refuse_mirrored before these, in the same or an outer block, or name the reason in EXEMPT"
    assert len(ASKING) >= 20, ASKING


def test_an_exempt_function_does_what_its_reason_covers_and_nothing_else():
    """So a new act in one of them is read again, and one that acts no more leaves the list."""
    assert {name: summary([a.what for a in TREE[name]["acts"]]) if name in TREE else "" for name in EXEMPT} == {
        name: acts for name, (_reason, acts) in EXEMPT.items()}


def test_the_reasons_of_the_exempt_hold():
    """The sweeps and the older accept claim a draft or an open offer alone, or a contract without an escrow reference (read in the statement
    they claim by); the release gate runs behind the release's check. The two that note a test: test_mirrored_contract_v0686_db.py."""
    for name in ("background_tasks/contract_reaper.py::_sweep_expired_offers", "background_tasks/contract_reaper.py::_end_accept",
                 "routers/contracts.py::_do_accept"):
        first = min(a.line for a in TREE[name]["acts"])
        said = [" ".join(t.split()) for n in ast.walk(ast.parse(SOURCES[name.split("::")[0]])) if getattr(n, "lineno", 0) == first
                for t in [_text_of(n)] if t]
        where = next(t for t in said if _writes(t)).split(" WHERE ", 1)[1]
        taken = set(re.findall(r"'(\w+)'", re.search(r"\bstatus ?(?:=|IN) ?\(?((?:'\w+',? ?)+)", where).group(1)))
        assert (taken and taken <= {"draft", "offered"}) or "escrow_ref IS NULL" in where, (name, where)
    runs = [f"{rel}:{n.lineno}" for rel, source in SOURCES.items() if "release_gate" in source
            for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Call) and _name(n.func) == "release_gate"]
    release = TREE["routers/contracts_v2.py::_release_part"]
    (only,) = runs
    assert only.startswith("routers/contracts_v2.py:") and min(q.line for q in release["asks"]) < int(only.split(":")[1]) <= release["span"][1]


def _named_in(name: str) -> set:
    """Every function that names this one, called or handed on."""
    return {f"{rel}::{fn.name}" for rel, source in SOURCES.items() if name in source for fn in ast.walk(ast.parse(source))
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) for n, _way in _own(fn)
            if _name(n) == name or (isinstance(n, ast.Constant) and n.value == name)}


def test_the_settlements_helpers_run_behind_the_functions_that_ask():
    assert {name: _named_in(name) for name in HELPERS} == HELPERS
    assert all(HOME_OF + name in EXEMPT for name in HELPERS)
    runs = set().union(*HELPERS.values()) - {HOME_OF + name for name in HELPERS}
    assert runs <= set(EXEMPT) | set(ASKING) and {n for n in runs if n not in EXEMPT} == {
        "routers/contracts_v2.py::accept_as", *HELPERS["claim_release"], *HELPERS["claim_end"], HOME_OF + "drive_release", HOME_OF + "refund_remainder",
        HOME_OF + "resolve_split"}


def test_what_else_the_escrow_pays_is_still_paid_there():
    assert sorted(rel for rel, source in SOURCES.items() if rel != HOME and re.search(r"\b(?:escrow_payout|pay_legs)\(", source)) == sorted(PAYS_MORE)


@pytest.mark.parametrize("name", ASKING)
def test_a_function_of_this_tree_whose_check_is_taken_out_is_reported(name):
    rel = name.split("::")[0]
    first, last = TREE[name]["span"]
    lines = SOURCES[rel].splitlines(keepends=True)
    body = "".join(lines[first - 1:last])
    without = re.sub(rf"\b(?:{'|'.join(ASKS)})\(", "unrelated(", body).replace(LEFT_OUT, "TRUE")
    assert without != body
    assert [n for n in unasked(scan("".join(lines[:first - 1]) + without + "".join(lines[last:]), rel)) if n not in EXEMPT] == [name]


def _execute(statement: str) -> str:
    return f"await db.execute(text({statement}), {{}})"


PLANTED = {
    "pays": "await cs.drive_release(db, c, m, actor_did='x')",
    "refunds": "await refund_remainder(db, c, actor='x')",
    "splits": "out = await cs.resolve_split(db, c, 50, actor='x')",
    "settles for a ruling": "await _cs.settle_linked_contract_for_ruling(db, d, 'X')",
    "pays under another name": "pay = cs.drive_release\n    await pay(db, c, m)",
    "imports one that pays": "from agentvault_registry.services.contract_settlement import drive_release as pay\n    await pay(db, c, m)",
    "reads one that pays by its name": "await getattr(cs, 'drive_release')(db, c, m)",
    "hands one that pays on": "await later(db, cs.refund_remainder, c)",
    "pays a leg of its own": "await escrow.escrow_payout(db, did, amount, f\"ctrref:{c['id']}:more\", reason='contract_settle')",
    "pays its legs by the shared rule": "await pay_legs(db, book(c), [leg], ask_first=True)",
    "pays a leg, the reference under a name": "ref = f\"ctrref:{c['id']}:more\"\n    await escrow.escrow_payout(db, did, amount, ref=ref, reason='x')",
    "pays a leg under the contract's own reference": "await escrow.escrow_payout(db, did, amount, c['escrow_ref'], reason='x')",
    "claims a contract": _execute("\"UPDATE contracts SET updated_at=now(), status='completed' WHERE id=:c\""),
    "claims a milestone, the statement under a name": "q = \"UPDATE contract_milestones SET status = :s WHERE id=:i\"\n    await db.execute(text(q), {})",
    "claims through an f-string": _execute("f\"UPDATE contracts c SET {more} status='x' WHERE id=:c\""),
    "claims, the table under another name": _execute("\"UPDATE contracts AS c SET status='completed' WHERE c.id=:c\""),
    "claims, the table with its schema": _execute("\"UPDATE public.contracts SET status='completed' WHERE id=:c\""),
    "claims, the table in quotes": _execute("'UPDATE ONLY \"contracts\" SET status=:s WHERE id=:c'"),
    "claims several columns at once": _execute("\"UPDATE contracts SET (status, updated_at) = ('completed', now()) WHERE id=:c\""),
    "sets what a value says": _execute("f\"UPDATE contracts SET {sets} WHERE id=:c\""),
    "sets what a value says, put together": _execute("\"UPDATE contracts SET \" + sets + \" WHERE id=:c\""),
    "sets what a value says, filled in": _execute("\"UPDATE contracts SET {} WHERE id=:c\".format(sets)"),
    "sets a table a value names": _execute("f\"UPDATE {table} SET status='x' WHERE id=:c\""),
    "changes a milestone's amount": _execute("\"UPDATE contract_milestones SET amount=:a WHERE id=:i\""),
    "changes the escrow's reference": _execute("\"UPDATE contracts SET escrow_ref=:r, dispute_id=:d WHERE id=:c\""),
    "writes a row": _execute("'INSERT INTO contract_events (contract_id) VALUES (:c)'"),
    "writes the trail": "from agentvault_registry.services import contract_settlement as spine\n    await spine.audit(db, c['id'], 1, 'x', None, {})",
    "writes the trail, imported by name": "from agentvault_registry.services.contract_settlement import audit\n    await audit(db, c['id'], 1, 'x', None, {})",
    "asks after its claim": _execute("\"UPDATE contracts SET status='completed' WHERE id=:c\"") + "\n    cs.refuse_mirrored(c)",
    "asks in another branch": "if more:\n        cs.refuse_mirrored(c)\n    await cs.drive_release(db, c, m)",
    "asks about another contract": "cs.refuse_mirrored(d)\n    await cs.drive_release(db, c, m)",
    "asks for the first of several": "cs.refuse_mirrored(c)\n    await cs.drive_release(db, c, m)\n    for d in more:\n"
                                     "        await cs.drive_release(db, d, m)",
    "asks and keeps the answer to itself": "try:\n        cs.refuse_mirrored(c)\n    except Exception:\n        pass\n    await cs.drive_release(db, c, m)",
    "reads past such contracts for something else": _execute(f"\"SELECT count(*) FROM contracts WHERE {LEFT_OUT}\"") + "\n    await cs.drive_release(db, c, m)",
    "acts in a nested function": "async def inner():\n        await cs.drive_release(db, c, m)\n    cs.refuse_mirrored(c)\n    await inner()",
}


@pytest.mark.parametrize("kind", PLANTED)
def test_a_new_function_that_does_not_ask_is_reported(kind):
    found = scan(f"async def added(db, c, m, d, did, amount, more, sets, table):\n    {PLANTED[kind]}\n", "routers/a_new_router.py")
    assert list(unasked(found)) == ["routers/a_new_router.py::added" + (".inner" if "nested" in kind else "")], found


def test_a_statement_kept_outside_any_function_is_reported_and_what_acts_on_nothing_is_not():
    assert list(unasked(scan("CLAIM = \"UPDATE contracts SET status='x' WHERE id=:c\"\n", "routers/a.py"))) == ["routers/a.py::<module>"]
    assert list(unasked(scan("class Q:\n    CLAIM = \"UPDATE contracts SET status='x' WHERE id=:c\"\n", "routers/a.py"))) == ["routers/a.py::Q"]
    quiet = '''async def asks_first(db, c, m):
    cs.refuse_mirrored(c)
    if m:
        await cs.drive_release(db, c, m)

async def asks_where_it_acts(db, c, m):
    try:
        cs.refuse_mirrored(c)
        await cs.drive_release(db, c, m)
    except ValueError:
        pass

async def reads(db, c):
    """UPDATE contracts SET status='x' is what it does not do."""
    await db.execute(text("SELECT status FROM contracts WHERE status='agreed'"))
    await db.execute(text("UPDATE contracts SET dispute_id=:d WHERE id=:c AND status='disputed'"))
    await db.execute(text("UPDATE contracts SET terms = COALESCE(terms,'{}'::jsonb) || :p WHERE id=:c"))
    await db.execute(text("UPDATE guild_work_orders SET status='x' WHERE id=:o"))
    await audit(db, "someone else's")
'''
    assert unasked(scan(quiet, "routers/a.py")) == {}


def test_the_contract_tables_are_written_in_statements_the_census_reads():
    """Nothing in the registry writes them through the models, which the census would not see."""
    tables = {"Contract", "ContractMilestone", "ContractEvent"}
    found = [f"{rel}:{n.lineno}" for rel, source in SOURCES.items() for n in ast.walk(ast.parse(source))
             if (isinstance(n, ast.Attribute) and n.attr in tables)
             or (isinstance(n, ast.ImportFrom) and (n.module or "").split(".")[-1] == "models" and tables & {a.name for a in n.names})]
    assert found == []
