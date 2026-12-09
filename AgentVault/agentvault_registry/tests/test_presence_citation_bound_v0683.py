"""V0683 83-DZ: what the liability gate binds a cited confirmation to, read without a database.

The gate asks a human to confirm one act with gate_facts, and checks a confirmation it is shown for that act against
the same builder: these tests read that builder (the acting hand among the facts, the gate's mark), the axes a refusal
names (facts_axes), that the citation check has the one caller and is handed the gate's verb and the act's facts, that
the gate's own question is built by gate_facts and nowhere else carries the gate's mark, that every call of the gate
hands it the act's facts by name, and that a change of hand alone is not "the same thing" for the desk's digest, the
read floor's preview credit and the streak, while facts without a hand keep the digest they had before the hand joined
it. The gate itself, on a REAL Postgres: tests/test_presence_citation_bound_v0683_db.py.
"""
from __future__ import annotations

import ast
import asyncio
import datetime as dt
import pathlib
from decimal import Decimal
from types import SimpleNamespace

from agentvault_registry.routers import liability as L
from agentvault_registry.services import liability as liab

SRC = pathlib.Path(liab.__file__).resolve().parents[1]


def _py_files():
    return [p for p in sorted(SRC.rglob("*.py")) if "static" not in p.parts]


def _name(call):
    f = call.func
    return f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else None)


def _calls(names):
    for p in _py_files():
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for fn in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
            for n in ast.walk(fn):
                if isinstance(n, ast.Call) and _name(n) in names:
                    yield p.relative_to(SRC).as_posix(), fn.name, n


ACT = dict(needed="contracts.engage", action_ref="contract-create", mandate_id="lm_1", agent_did="did:theprotocol:a",
           amount=Decimal("42.50"), currency="bvt", counterparty_did=None, counterparty_home_registry=None)


def test_the_gates_facts_carry_the_acting_hand_and_the_gates_mark():
    facts, err = liab.gate_facts(**ACT, hand="did:theprotocol:hand")
    assert err is None
    assert facts["acting_hand_did"] == "did:theprotocol:hand" and facts["auto_stepped_up"] is True
    assert (facts["verb"], facts["amount"], facts["currency"]) == ("contracts.engage", "42.50", "BVT")
    alone, _ = liab.gate_facts(**ACT, hand=None)
    assert "acting_hand_did" not in alone, "an agent acting itself: the facts the gate asked before, unchanged"
    assert {k: v for k, v in facts.items() if k != "acting_hand_did"} == alone
    no_unit, _ = liab.gate_facts(**{**ACT, "currency": None}, hand=None)
    assert no_unit["currency"] == liab.frame_currency()
    again, _ = liab.gate_facts(**ACT, hand="did:theprotocol:hand")
    assert liab.challenge_hash_for(again, "n" * 32) == liab.challenge_hash_for(facts, "n" * 32)


def test_the_axes_a_refusal_names_include_a_fact_only_one_side_has():
    assert liab.facts_axes({"a": 1, "b": "x"}, {"a": 1, "b": "x"}) == []
    assert liab.facts_axes({"a": 1, "b": "x"}, {"a": 2, "b": "y"}) == ["a", "b"]
    assert liab.facts_axes({"a": 1, "k": None}, {"a": 1}) == ["k"], "a key held as null is not a key left out"
    assert liab.facts_axes({"a": 1}, {"a": 1, "hand": "h"}) == ["hand"]
    assert liab.facts_axes(None, {}) == []


def test_the_citation_check_is_handed_the_gates_verb_and_the_acts_facts_at_its_one_caller():
    sites = list(_calls({"verify_presence_citation"}))
    assert [(p, fn) for p, fn, _c in sites] == [("services/liability.py", "check_liability_gate")], sites
    (_p, _fn, call), = sites
    kw = {k.arg: ast.unparse(k.value) for k in call.keywords}
    assert kw.get("needed") == "needed" and kw.get("facts") == "act_facts", kw


# Every place in the registry's source that writes the gate's mark with a value other than False: build_facts_v2 copies
# its parameter into the facts, gate_facts hands it True, and the gate names the challenge it asked in its evidence and
# in the desk's cue. A new one is a new way to make facts read as the gate's own: name it here only once it is that.
MARKS = [
    ("services/liability.py", "build_facts_v2", "dict", "bool(auto_stepped_up)"),
    ("services/liability.py", "check_liability_gate", "dict", "True"),
    ("services/liability.py", "check_liability_gate", "dict", "True"),
    ("services/liability.py", "gate_facts", "keyword", "True"),
]


class _Marks(ast.NodeVisitor):
    """Each write of the key `auto_stepped_up` (a keyword, a dict entry, an item set, a call naming it with a value),
    with the innermost function it is in."""

    def __init__(self, rel):
        self.rel, self.fns, self.found = rel, [], []

    def _fn(self, node):
        self.fns.append(node.name)
        self.generic_visit(node)
        self.fns.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = _fn

    def _add(self, kind, value):
        if not (isinstance(value, ast.Constant) and value.value in (False, None)):
            self.found.append((self.rel, self.fns[-1] if self.fns else "<module>", kind, ast.unparse(value)))

    def visit_Call(self, node):
        for k in node.keywords:
            if k.arg == "auto_stepped_up":
                self._add("keyword", k.value)
        a = node.args
        if len(a) >= 2 and isinstance(a[0], ast.Constant) and a[0].value == "auto_stepped_up":
            self._add("call", a[1])
        self.generic_visit(node)

    def visit_Dict(self, node):
        for k, v in zip(node.keys, node.values):
            if isinstance(k, ast.Constant) and k.value == "auto_stepped_up":
                self._add("dict", v)
        self.generic_visit(node)

    def visit_Assign(self, node):
        for t in node.targets:
            if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) and t.slice.value == "auto_stepped_up":
                self._add("item", node.value)
        self.generic_visit(node)


def test_the_gates_question_and_the_citation_are_built_by_one_builder_and_only_the_gate_marks_it():
    in_gate = [n for p, fn, n in _calls({"gate_facts"}) if (p, fn) == ("services/liability.py", "check_liability_gate")]
    assert len(in_gate) == 2, "the citation's facts and the question's facts"
    asked, cited = ({k.arg: ast.unparse(k.value) for k in c.keywords} for c in in_gate)
    assert asked == cited and not any(c.args for c in in_gate), (asked, cited)
    found = []
    for path in _py_files():
        v = _Marks(path.relative_to(SRC).as_posix())
        v.visit(ast.parse(path.read_text(encoding="utf-8")))
        found += v.found
    assert sorted(found) == sorted(MARKS), sorted(found)
    marked = []
    for p, fn, call in _calls({"build_facts_v2"}):
        for k in call.keywords:
            if k.arg == "auto_stepped_up" and not (isinstance(k.value, ast.Constant) and k.value.value is False):
                marked.append((p, fn, ast.unparse(k.value)))
    assert marked == [("services/liability.py", "gate_facts", "True")], marked


# The digest ACT's facts had before the hand joined the comparable keys (6d407e59a and every release before it):
# sha256 over the canonical JSON of the eight keys verb, action_ref, mandate_id, agent_did, amount, currency,
# counterparty_did, counterparty_home_registry.
PRE_HAND_DIGEST = "a53bf145f0089766f9190e926980db3a6f28857f230a15cd3946f865ee4ed70e"


def test_a_change_of_hand_alone_is_not_the_same_thing():
    h1, _ = liab.gate_facts(**ACT, hand="did:theprotocol:hand-1")
    h2, _ = liab.gate_facts(**ACT, hand="did:theprotocol:hand-2")
    alone, _ = liab.gate_facts(**ACT, hand=None)
    assert liab.facts_comparable_digest(h1) != liab.facts_comparable_digest(h2)
    assert liab.facts_diff(h1, h2) == {"acting_hand_did": {"was": "did:theprotocol:hand-1", "now": "did:theprotocol:hand-2"}}
    assert liab.facts_comparable_digest(alone) != liab.facts_comparable_digest(h1)
    assert liab.facts_diff(alone, h1) == {"acting_hand_did": {"was": None, "now": "did:theprotocol:hand-1"}}
    assert liab.facts_diff(h1, alone) == {"acting_hand_did": {"was": "did:theprotocol:hand-1", "now": None}}
    # facts without a hand keep the digest they had before the hand was compared, byte for byte, so the digest stored
    # with a preview or an announcement before then still matches
    assert liab.facts_comparable_digest(alone) == PRE_HAND_DIGEST
    assert "acting_hand_did" not in liab.facts_comparable(alone)
    assert liab.facts_comparable_digest(dict(alone, acting_hand_did="")) == PRE_HAND_DIGEST
    # a preview or an announced act that names no hand is the same thing as an agent acting itself
    shown = {k: v for k, v in alone.items() if k not in ("auto_stepped_up", "schema", "action_type")}
    assert liab.facts_comparable_digest(shown) == PRE_HAND_DIGEST


def _preview_facts(hand=None):
    """The facts the preview route builds for ACT: build_facts_v2, not stepped up, the rest of what the caller supplied
    passed as extra (the hand among it when the caller names one)."""
    facts, err = liab.build_facts_v2(
        verb=ACT["needed"], action_ref=ACT["action_ref"], mandate_id=ACT["mandate_id"], agent_did=ACT["agent_did"],
        amount=ACT["amount"], currency=ACT["currency"], counterparty_did=ACT["counterparty_did"],
        counterparty_home_registry=ACT["counterparty_home_registry"], auto_stepped_up=False,
        extra={"acting_hand_did": hand} if hand else {})
    assert err is None
    return facts


def test_a_preview_that_names_the_hand_reads_as_the_gates_question():
    hand = "did:theprotocol:hand-1"
    gate, _ = liab.gate_facts(**ACT, hand=hand)
    assert liab.facts_comparable_digest(_preview_facts(hand)) == liab.facts_comparable_digest(gate)
    assert liab.facts_comparable_digest(_preview_facts()) != liab.facts_comparable_digest(gate)
    assert liab.facts_comparable_digest(_preview_facts()) == liab.facts_comparable_digest(liab.gate_facts(**ACT, hand=None)[0])


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows


class _Session:
    """Answers every query with the rows it was given (the readers below run one query each)."""
    def __init__(self, rows):
        self.rows = rows

    async def execute(self, _query, _params=None):
        return _Rows(self.rows)


T0 = dt.datetime(2026, 12, 7, 5, 0, tzinfo=dt.timezone.utc)


def _challenge(facts):
    return SimpleNamespace(id="lc_now", developer_id=1, action_ref=ACT["action_ref"], facts=facts, created_at=T0,
                           delivery_acked_at=None)


def _read_floor(previews, facts):
    return asyncio.run(L._read_floor_clock(_Session(previews), _challenge(facts),
                                           {"preflight": True, "preview_credit_max_age_s": 900}))


def test_the_read_floor_credits_a_preview_of_the_same_hand_only():
    h1, _ = liab.gate_facts(**ACT, hand="did:theprotocol:hand-1")
    h2, _ = liab.gate_facts(**ACT, hand="did:theprotocol:hand-2")
    seen = T0 - dt.timedelta(seconds=60)
    p1 = {"id": "cp_1", "facts": _preview_facts("did:theprotocol:hand-1"),
          "facts_digest": liab.facts_comparable_digest(_preview_facts("did:theprotocol:hand-1")), "created_at": seen}
    assert _read_floor([p1], h1) == (seen, "preview", "cp_1", None)
    start, src, pid, divergence = _read_floor([p1], h2)
    assert (start, src, pid) == (T0, "created", None)
    assert divergence == {"acting_hand_did": {"was": "did:theprotocol:hand-1", "now": "did:theprotocol:hand-2"}}


def test_the_read_floor_still_credits_a_preview_stored_before_the_hand_was_compared():
    alone, _ = liab.gate_facts(**ACT, hand=None)
    seen = T0 - dt.timedelta(seconds=60)
    stored = {"id": "cp_0", "facts": _preview_facts(), "facts_digest": PRE_HAND_DIGEST, "created_at": seen}
    assert _read_floor([stored], alone) == (seen, "preview", "cp_0", None)


def _streak(approved_facts, facts):
    rows = [{"status": "approved", "facts": f} for f in approved_facts]
    return asyncio.run(L._streak_escalated_floor(_Session(rows), _challenge(facts), {"streak_method_escalate_at": 3}))


def test_the_streak_counts_the_same_act_through_the_same_hand():
    h1, _ = liab.gate_facts(**ACT, hand="did:theprotocol:hand-1")
    h2, _ = liab.gate_facts(**ACT, hand="did:theprotocol:hand-2")
    alone, _ = liab.gate_facts(**ACT, hand=None)
    assert _streak([h1, h1, h1], h1) == ("webauthn_uv", 3)
    assert _streak([h1, h1, h1], h2) == (None, 0)
    # a hand-acted decision made before the hand was among its facts reads as its agent acting itself: the streak of
    # the same act through a hand starts again once
    assert _streak([alone, alone, alone], h1) == (None, 0)


class _PreviewSession:
    """The preview route's one INSERT, its params kept; then the commit."""
    def __init__(self):
        self.params = None

    async def execute(self, _query, params=None):
        self.params = params
        return SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: {"id": 7, "created_at": T0}))

    async def commit(self):
        return None


def _previewed(monkeypatch, facts):
    """POST /api/v1/liability/previews for ACT's mandate, through the route function itself; its enable gate, the mandate,
    the posture and the session are stand-ins (the INSERT is recorded, not run). Returns its answer and the digest it
    stored."""
    mandate = SimpleNamespace(id=ACT["mandate_id"], developer_id=1, status="signed", agent_did=ACT["agent_did"])

    async def load_mandate(_db, _mid):
        return mandate

    async def for_agent(_db, _did):
        return "standard", {"preflight": True, "preview_credit_max_age_s": 900, "read_floor_ms": 0}

    monkeypatch.setattr(L, "_require_enabled", lambda: None)
    monkeypatch.setattr(L, "_load_mandate", load_mandate)
    monkeypatch.setattr(L.cp, "for_agent", for_agent)
    db = _PreviewSession()
    body = L.PreviewCreateIn(mandate_id=ACT["mandate_id"], action_type=ACT["needed"], action_ref=ACT["action_ref"],
                             facts=facts)
    out = asyncio.run(L.create_preview(body, SimpleNamespace(id=1), db))
    return out, db.params["dg"]


def test_the_preview_route_stores_the_gates_digest_for_a_hand_it_is_told_of(monkeypatch):
    hand = "did:theprotocol:hand-1"
    told = {"amount": "42.50", "currency": "bvt", "counterparty_did": None}
    out, stored = _previewed(monkeypatch, dict(told, acting_hand_did=hand))
    gate, _ = liab.gate_facts(**ACT, hand=hand)
    assert out["facts"]["acting_hand_did"] == hand
    assert stored == liab.facts_comparable_digest(gate)
    _, stored_alone = _previewed(monkeypatch, told)
    assert stored_alone == PRE_HAND_DIGEST


def test_every_call_of_the_gate_hands_it_the_acts_facts_by_name():
    sites = list(_calls({"check_liability_gate"}))
    assert len(sites) >= 7, sites
    for p, fn, call in sites:
        kw = {k.arg for k in call.keywords}
        missing = {"action_ref", "amount", "currency", "counterparty_did"} - kw
        assert not missing, f"{p} {fn}:{call.lineno} does not hand the gate {sorted(missing)}"
        if p.startswith("routers/contracts"):
            assert "acting_hand_did" in kw, f"{p} {fn}:{call.lineno}: a hand may act there"
