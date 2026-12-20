"""V0677 77-A1 (order gwo_4896314c8c1859832137d95b; DESIGN_2026-11-25_AGREED_TESTS.md, part A1): agreed tests, the core, without a database.

  - the agreement: a closed list of kinds, each with ONE kind of checker (a poster never names a key of its own), on_pass gate only (pay is
    part A8), a verdict time from 1 to 720 hours;
  - the verdict: Ed25519 over the prefixed canonical JSON; a changed byte, another key or another algorithm is refused;
  - the switch off: the routes answer 403 before the body is read, and the gate reads nothing of its own (quantum's and governed code's
    gates still run, exactly as before);
  - the one gate at the three steps that pay (the verify, both releases), and the reject's dispute names the test.
The rules on a real database: test_acceptance_v0677_db.py. Red before: no module acceptance.
"""
from __future__ import annotations

import inspect

import pytest

from agentvault_registry.services import acceptance as acc
from agentvault_registry.services import quantum_receipts as qr


def test_an_agreement_names_a_kind_and_its_one_kind_of_checker():
    assert acc.check_agreement({"kind": "attested", "checker": {"kind": "agent", "did": "did:a:attestor"}, "verdict_within_hours": 24}) == []
    # a kind opens when its checker ships (session-lead's ruling, work room seq 2008): schema and hash_match opened with A2
    # (test_acceptance_recompute_v0677.py holds them refused before and accepted after), ci with A3 (tests/test_acceptance_ci_v0677.py)
    assert {"schema", "hash_match", "attested", "ci"} <= set(acc.KINDS_OPEN)
    bad = {
        "a raw key": {"kind": "attested", "checker": {"kind": "agent", "did": "did:a:x", "key": {"kty": "OKP"}}},
        "the poster's own key": {"kind": "schema", "checker": {"kind": "key", "key": {"kty": "OKP"}}},
        "an attestor with no did": {"kind": "attested", "checker": {"kind": "agent"}},
        "the wrong checker": {"kind": "ci", "checker": {"kind": "agent", "did": "did:a:x"}},
        "pay on a pass": {"kind": "schema", "on_pass": "pay"},
        "a kind off the list": {"kind": "signed_claim"},
        "no time": {"kind": "schema", "verdict_within_hours": 0},
        "a stray member": {"kind": "schema", "secret": 1},
    }
    for name, doc in bad.items():
        assert acc.check_agreement(doc), name


def _key():
    ed25519, _s, _i = qr._crypto()
    return ed25519.Ed25519PrivateKey.generate()


def _verdict(**over):
    v = {"type": acc.VERDICT_TYPE, "agreement_digest": "sha256:" + "a" * 64, "delivery_digest": "sha256:" + "b" * 64, "outcome": "passed",
         "evidence_digest": "sha256:" + "c" * 64, "checker": {"kind": "agent", "did": "did:a:attestor"}, "signed_at": "2026-11-25T18:00:00+00:00"}
    v.update(over)
    return v


def test_a_verdict_verifies_by_its_checkers_key_and_nothing_else():
    k, other = _key(), _key()
    signed = acc.sign_verdict(_verdict(), k)
    assert acc.signature_problem(signed, [qr.public_jwk(k)]) is None
    assert acc.signature_problem(signed, [qr.public_jwk(other)]) == "the verdict is not signed with a key of the agreed checker"
    changed = {**signed, "outcome": "failed"}
    assert acc.signature_problem(changed, [qr.public_jwk(k)]) == "the signature does not verify"
    renamed = {**signed, "signature": {**signed["signature"], "algorithm": "ES256"}}
    assert acc.signature_problem(renamed, [qr.public_jwk(k)])


def test_the_switch_is_off_unless_set_and_off_for_a_word_it_does_not_know(monkeypatch):
    monkeypatch.delenv("GUILD_ACCEPTANCE_MODE", raising=False)
    assert acc.mode() == "off"
    for word, want in (("on", "on"), ("SHADOW", "shadow"), ("enforce", "off"), ("", "off")):
        monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", word)
        assert acc.mode() == want, word


def test_off_the_routes_answer_403_before_the_body(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from agentvault_registry.routers import acceptance as routes
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "off")
    app = FastAPI()
    app.include_router(routes.router)
    c = TestClient(app)
    for method, path, body in (("POST", "/api/v1/acceptance", {"nonsense": 1}), ("POST", "/api/v1/acceptance/verdicts", None),
                               ("GET", "/api/v1/acceptance/guild_work_order/gwo_x", None)):
        r = c.request(method, path, json=body)
        assert r.status_code == 403 and "GUILD_ACCEPTANCE_MODE" in r.text, (path, r.status_code, r.text)


class _NoReads:
    async def execute(self, *a, **k):
        raise AssertionError("the agreed test read the database while the switch is off")


async def test_off_the_gate_runs_the_two_gates_before_it_as_before_and_reads_nothing_of_its_own(monkeypatch):
    from agentvault_registry.services import code_changes as cc
    from agentvault_registry.services import quantum_acceptance as qa
    called = []

    async def q(db, rail, ref, seq=None):
        called.append(("quantum", rail, ref, seq))

    async def c(db, ref):
        called.append(("code", ref))
    monkeypatch.setattr(qa, "settlement_gate", q)
    monkeypatch.setattr(cc, "settlement_gate", c)
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "off")
    await acc.settlement_gate(_NoReads(), "guild_work_order", "gwo_x")
    await acc.settlement_gate(_NoReads(), "contract_milestone", "ctr_x", 2)
    assert called == [("quantum", "guild_work_order", "gwo_x", None), ("code", "gwo_x"), ("quantum", "contract_milestone", "ctr_x", 2)]
    assert await acc.dispute_note(_NoReads(), "guild_work_order", "gwo_x") is None


def test_the_three_steps_that_pay_ask_the_one_gate():
    from agentvault_registry.routers import contracts, contracts_v2, guild
    v = inspect.getsource(guild._verify)
    assert v.count("settlement_gate(") == 1 and '_acceptance.settlement_gate(db, "guild_work_order", oid)' in v
    assert v.index("_acceptance.settlement_gate(") < v.index("_claim_payment("), "before the claim"
    assert "SET status='settling'" in inspect.getsource(guild._claim_payment)
    assert "dispute_note(" in v[:v.index("_acceptance.settlement_gate(")], "the reject's dispute names the test"
    for src in (inspect.getsource(contracts_v2), inspect.getsource(contracts)):
        assert "_acceptance.settlement_gate(db, \"contract_milestone\"" in src and "_qacc.settlement_gate(" not in src


def test_both_bid_routes_take_the_orders_lock_the_agreement_takes():
    """A bid in flight and an agreed test serialize on the order's row: the agreement (services/acceptance.agree) reads it FOR UPDATE and
    counts the bids, and both bid routes read it with the lock too (the race itself runs on a real Postgres in the _db file)."""
    from agentvault_registry.routers import guild
    for fn in (guild.place_bid, guild.place_bid_federated):
        src = inspect.getsource(fn)
        assert src.index("await _lock_order(db, oid)") < src.index("await _load(db, oid)"), fn.__name__
    lock = inspect.getsource(guild._lock_order)
    assert "FOR UPDATE" in lock and '"postgresql"' in lock


def test_nothing_here_moves_a_unit_or_rules_on_a_dispute():
    """Read from the code, not the prose (the docstring names what it must never do): no money module is imported, and no SQL it runs
    sets an order's or a contract's status."""
    import ast
    tree = ast.parse(inspect.getsource(acc))
    imported = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
               {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    # contract_settlement is imported for the contract's event log alone (cs.audit, cs.next_seq), as quantum's rail writes it
    assert not [m for m in imported - {"contract_settlement"} if any(w in m.lower() for w in ("teg", "escrow", "transfer", "dispute", "settle"))], imported
    used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "cs"}
    assert used == {"audit", "next_seq"}, used
    sql = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and "UPDATE" in n.value]
    assert sql and not [q for q in sql if "status" in q.replace("acceptance_state", "")], sql


def test_off_leaves_the_routes_out_of_the_schema(monkeypatch):
    from agentvault_registry.main import app
    app.openapi_schema = None
    try:
        spec = app.openapi()
    finally:
        app.openapi_schema = None
    assert not [p for p in spec["paths"] if p.startswith("/api/v1/acceptance")]


def test_served_documents_the_acceptance_routes():
    """A fresh process under GUILD_ACCEPTANCE_MODE=on (the schema follows the switch the process was started with)."""
    import json
    import os
    import subprocess
    import sys
    import textwrap
    code = textwrap.dedent("""
        import json, os
        os.makedirs("/tmp/prom_multiproc_reg", exist_ok=True)
        from agentvault_registry.main import app
        spec = app.openapi()
        print("RESULT " + json.dumps(sorted(p for p in spec["paths"] if p.startswith("/api/v1/acceptance"))))
    """)
    run = subprocess.run([sys.executable, "-c", code], env=dict(os.environ, GUILD_ACCEPTANCE_MODE="on"), capture_output=True, text=True,
                         timeout=300)
    line = next((x for x in run.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, run.stderr[-2000:]
    assert json.loads(line[len("RESULT "):]) == ["/api/v1/acceptance", "/api/v1/acceptance/openings", "/api/v1/acceptance/verdicts",
                                                 "/api/v1/acceptance/{rail}/{ref}"]      # V0683 83-PH: openings
