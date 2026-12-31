"""V0677 77-OI (order gwo_24baeb7443c4454e438f7d7d): five invariants, observed in shadow at their real call sites, never binding.

The helper (opa_invariants.observe_invariant / observe_invariant_later) asks the sidecar beside Python's decision in a DETACHED task and returns
None at once: nothing on the request's path waits for OPA, nothing reads OPA's answer back, and with OPA_ENFORCE=true (production's setting)
a refusing OPA still changes nothing. Every disagreement is counted in opa_invariant_disagreements_total{invariant, python, opa}.

The call sites pinned here without a database: O2 at the federation identity (a non-read from a peer identity, with the matched route's
template; the caller's licence read from its verified peer row), O3 at the issue gate (observed before the mainframe gate refuses, and at the
cross-TEG fund's mint on demand) and O4 at the liability gate (the mandate's limits). O1 and O5 run on a real database in
test_opa_invariants_sites_v0677_db.py; the policies' own answers in test_opa_invariants_rego_v0677.py (an opa binary).
Red before: no module opa_invariants, no observation at any site.
"""
from __future__ import annotations

import asyncio
import base64
import json
import pathlib
from types import SimpleNamespace

import pytest

from agentvault_registry import opa_client
from agentvault_registry import opa_invariants as oi
from agentvault_registry.services import federation_licence as fl
from tests.test_liability_mandate_limits_v0658o import _GateDB, _gate, _row, mode  # noqa: F401  (mode is a fixture)

PATHS = {f"agentvault/invariants/{n}" for n in oi.INVARIANTS}


@pytest.fixture
def opa(monkeypatch):
    """OPA on and ENFORCING, as on production: an observation must still never bind. Each test sets the sidecar's answer."""
    monkeypatch.setenv("OPA_ENABLED", "true")
    monkeypatch.setenv("OPA_ENFORCE", "true")
    st = SimpleNamespace(asked=[], answer=False, gate=None)

    async def query(path, data):
        st.asked.append((path, dict(data)))
        if st.gate is not None:
            await st.gate.wait()
        return None if st.answer is None else {"result": st.answer, "_latency_ms": 1.0}
    monkeypatch.setattr(opa_client, "query_opa", query)
    return st


@pytest.fixture
def seen(monkeypatch):
    """Every observation a call site schedules, as (policy path, input or builder, python decision, label)."""
    calls = []
    monkeypatch.setenv("OPA_ENABLED", "true")
    monkeypatch.setattr(oi, "observe_invariant", lambda p, d, py, label: calls.append((p, d, py, label)))
    monkeypatch.setattr(oi, "observe_invariant_later", lambda p, b, py, label: calls.append((p, b, py, label)))
    return calls


def _count(counter, **labels) -> float:
    return counter.labels(**labels)._value.get()


async def _settle():
    for _ in range(5):
        await asyncio.sleep(0)


# --- the helper: detached, counted, never binding ------------------------------------------------------------------------

async def test_an_observation_returns_at_once_and_opa_is_asked_off_the_request(opa):
    opa.gate = asyncio.Event()
    before = _count(oi.CHECKS, invariant="issuance_ok", outcome="disagree")
    assert oi.observe_invariant("agentvault/invariants/issuance_ok", {"holds_operator_licence": True}, True, "t") is None
    await _settle()
    assert _count(oi.CHECKS, invariant="issuance_ok", outcome="disagree") == before, "nothing is decided while OPA has not answered"
    opa.gate.set()
    await _settle()
    assert opa.asked == [("agentvault/invariants/issuance_ok", {"holds_operator_licence": True})]
    assert _count(oi.CHECKS, invariant="issuance_ok", outcome="disagree") == before + 1


async def test_a_disagreement_is_counted_by_both_answers_and_an_agreement_and_no_answer_too(opa):
    d0 = _count(oi.DISAGREEMENTS, invariant="mandate_payment_ok", python="true", opa="false")
    a0 = _count(oi.CHECKS, invariant="mandate_payment_ok", outcome="agree")
    u0 = _count(oi.CHECKS, invariant="mandate_payment_ok", outcome="unanswered")
    for answer in (False, True, None):                     # a refusing OPA, an agreeing one, none at all (each read when the task runs)
        opa.answer = answer
        oi.observe_invariant("agentvault/invariants/mandate_payment_ok", {"amount": "9"}, True, "t")
        await _settle()
    assert _count(oi.DISAGREEMENTS, invariant="mandate_payment_ok", python="true", opa="false") == d0 + 1
    assert _count(oi.CHECKS, invariant="mandate_payment_ok", outcome="agree") == a0 + 1
    assert _count(oi.CHECKS, invariant="mandate_payment_ok", outcome="unanswered") == u0 + 1


async def test_a_builder_that_has_no_input_asks_nothing(opa):
    n0 = _count(oi.CHECKS, invariant="audit_read_logged_ok", outcome="no_input")

    async def nothing():
        return None
    oi.observe_invariant_later("agentvault/invariants/audit_read_logged_ok", nothing, True, "t")
    await _settle()
    assert opa.asked == [] and _count(oi.CHECKS, invariant="audit_read_logged_ok", outcome="no_input") == n0 + 1


async def test_with_opa_off_nothing_is_scheduled(monkeypatch):
    monkeypatch.setenv("OPA_ENABLED", "false")
    asked = []

    async def query(path, data):
        asked.append(path)
    monkeypatch.setattr(opa_client, "query_opa", query)
    oi.observe_invariant("agentvault/invariants/issuance_ok", {"holds_operator_licence": True}, True, "t")
    await _settle()
    assert asked == [] and not oi._TASKS


def test_the_sidecar_check_asks_for_all_five_paths():
    from agentvault_registry import opa_policy_check
    assert PATHS <= set(opa_policy_check.client_policy_paths()), PATHS - set(opa_policy_check.client_policy_paths())


# --- O2: a regulator frame's calls, observed at the federation identity -------------------------------------------------------

def _request(method, template, path):
    return SimpleNamespace(method=method, scope={"route": SimpleNamespace(path=template)}, url=SimpleNamespace(path=path), headers={})


async def test_a_non_read_from_a_peer_identity_is_observed_with_its_route_template_and_a_read_is_not(seen, monkeypatch):
    from agentvault_registry.core import federation_auth as fa

    async def mtls(request):
        return "spiffe://sandbox-r.theprotocol.cloud/service/registry"
    monkeypatch.setattr(fa, "get_client_spiffe_id", mtls)
    tpl = "/api/v1/federation/code-passport/{act}"
    assert await fa.get_federation_identity(_request("POST", tpl, "/api/v1/federation/code-passport/merge"), None, None) \
        == "spiffe://sandbox-r.theprotocol.cloud/service/registry"
    assert [(p, py, label) for p, _b, py, label in seen] == [("agentvault/invariants/regulator_caller_write_ok", True, f"federation:POST {tpl}")]
    seen.clear()
    await fa.get_federation_identity(_request("GET", "/api/v1/federation/agent-cards", "/api/v1/federation/agent-cards"), None, None)
    assert seen == [], "a read is allowed by the policy and never asked"


def _licence(type_, roles=None):
    def b64(o):
        return base64.urlsafe_b64encode(json.dumps(o).encode()).rstrip(b"=").decode()
    payload = {"kind": fl.KIND, "type": type_, "sub": {"trust_domain": "sandbox-r.theprotocol.cloud"}}
    if roles is not None:
        payload["roles"] = roles
    return f"{b64({'alg': 'EdDSA', 'typ': 'tp-licence+jws'})}.{b64(payload)}.{b64({'s': 1})}"


class _PeerDB:
    def __init__(self, rows):
        self.rows = rows

    async def execute(self, stmt):
        rows = self.rows
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))


def _peer(cert, state="licensed", hash_=None):
    return SimpleNamespace(licence_state=state, licence_hash=hash_ if hash_ is not None else fl.licence_hash(cert),
                           cached_registry_card={"federation": {"licence": {"certificate": cert}}})


async def test_the_callers_role_is_read_from_its_verified_peer_row():
    reg = _licence("frame", {"regulator": {"jurisdictions": ["DE"], "domains": ["financial"], "authority": "DEMO"}})
    plain = _licence("frame")
    assert await oi.caller_is_regulator(_PeerDB([_peer(reg)]), "sandbox-r.theprotocol.cloud") is True
    assert await oi.caller_is_regulator(_PeerDB([_peer(plain)]), "sandbox-r.theprotocol.cloud") is False
    for state in ("genesis", "unverified", "expired", "revoked", "suspended", "invalid"):      # V0691 90-SM C13: the limit holds in each
        assert await oi.caller_is_regulator(_PeerDB([_peer(reg, state=state)]), "sandbox-r.theprotocol.cloud") is True, state
        assert await oi.caller_is_regulator(_PeerDB([_peer(plain, state=state)]), "sandbox-r.theprotocol.cloud") is False, state
    assert await oi.caller_is_regulator(_PeerDB([_peer(reg, hash_="0" * 64)]), "sandbox-r.theprotocol.cloud") is False, \
        "the card's certificate must be the one the verdict is about"
    assert await oi.caller_is_regulator(_PeerDB([_peer(_licence("operator", {"regulator": {}}))]), "sandbox-r.theprotocol.cloud") is False


async def test_the_builder_says_regulator_for_a_regulator_peer_and_asks_nothing_for_this_frame(monkeypatch):
    from agentvault_registry.core import federation_auth as fa

    class _S:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *a):
            return False
    monkeypatch.setattr(oi, "_sessions", lambda: _S)
    oi._REGULATOR_TD.clear()

    async def is_reg(db, td):
        return td == "sandbox-r.theprotocol.cloud"
    monkeypatch.setattr(oi, "caller_is_regulator", is_reg)
    monkeypatch.setattr(fa, "is_own_frame_identity", lambda s: "sandbox-a." in str(s))
    got = await oi.regulator_write_input(spiffe_id="spiffe://sandbox-r.theprotocol.cloud/service/registry", method="post",
                                         route="/api/v1/federation/chat/deliver")()
    assert got == {"caller_is_regulator": True, "method": "POST", "route": "/api/v1/federation/chat/deliver"}
    assert await oi.regulator_write_input(spiffe_id="spiffe://sandbox-a.theprotocol.cloud/service/registry", method="POST", route="/x")() is None


# --- O3: an operator's registry never issues --------------------------------------------------------------------------------

def _mint_route():
    from agentvault_registry.routers import teg_integration as ti
    return next(r for r in ti.router.routes if getattr(r, "endpoint", None) is ti.mint_tokens)


def test_the_issue_route_observes_before_the_mainframe_gate_can_refuse():
    from agentvault_registry.routers import teg_integration as ti
    deps = [d.call for d in _mint_route().dependant.dependencies]
    assert ti._observe_issuance_gate in deps and ti._mainframe_only_dep in deps
    assert deps.index(ti._observe_issuance_gate) < deps.index(ti._mainframe_only_dep), "a refused issue must be observed too"


@pytest.mark.parametrize("mainframe", [True, False])
async def test_the_issue_gate_hands_python_the_mainframe_decision(seen, monkeypatch, mainframe):
    from agentvault_registry.core import mainframe_gate
    from agentvault_registry.routers import teg_integration as ti
    monkeypatch.setattr(mainframe_gate, "is_mainframe", lambda: mainframe)
    assert await ti._observe_issuance_gate() is None
    assert [(p, b, py) for p, b, py, _l in seen] == [("agentvault/invariants/issuance_ok", oi.issuance_input, mainframe)]


async def test_the_issuance_input_reads_this_registrys_held_licence(monkeypatch):
    class _S:
        async def __aenter__(self):
            return "db"

        async def __aexit__(self, *a):
            return False
    monkeypatch.setattr(oi, "_sessions", lambda: _S)
    held = {}

    async def get_cert(db, role):
        return held.get(role)
    monkeypatch.setattr(fl, "get_cert", get_cert)
    held["held"] = object()
    assert await oi.issuance_input() == {"holds_operator_licence": False}
    held["held_operator"] = object()
    assert await oi.issuance_input() == {"holds_operator_licence": True}


def test_the_mint_on_demand_branch_observes_too():
    """The cross-TEG fund's mint on demand (TREASURY_MINT_ON_DEMAND_ENABLED, off by default) is the second place this registry asks its TEG
    to issue; read from the source, its branch observes issuance_ok before it posts /admin/token/issue."""
    src = (pathlib.Path(oi.__file__).parent / "routers" / "teg_integration.py").read_text()
    branch = src[src.index("TREASURY_MINT_ON_DEMAND_ENABLED=true"):]
    branch = branch[:branch.index("/api/v1/admin/token/issue")]
    assert 'observe_invariant_later("agentvault/invariants/issuance_ok"' in branch


# --- O4: a payment under a mandate never exceeds its maximum ------------------------------------------------------------------

def test_the_liability_gate_hands_the_mandates_limits_and_its_decision(seen, mode):
    mode("enforce")
    with pytest.raises(Exception):
        _gate(_GateDB(_row()), amount="50.000001", currency="ECU")
    _gate(_GateDB(_row()), amount="50", currency="ECU")
    got = [(p, d, py) for p, d, py, _l in seen if p.endswith("mandate_payment_ok")]
    assert got == [
        ("agentvault/invariants/mandate_payment_ok", {"amount": "50.000001", "max_per_tx": "50", "currency": "ECU", "mandate_currency": "ECU"}, False),
        ("agentvault/invariants/mandate_payment_ok", {"amount": "50", "max_per_tx": "50", "currency": "ECU", "mandate_currency": "ECU"}, True),
    ]


def test_mandate_input_keeps_the_stored_decimals_as_text():
    assert oi.mandate_input({"max_per_tx": 50, "currency": ""}, amount=None, currency="ECU") == \
        {"amount": None, "max_per_tx": "50", "currency": "ECU", "mandate_currency": None}
