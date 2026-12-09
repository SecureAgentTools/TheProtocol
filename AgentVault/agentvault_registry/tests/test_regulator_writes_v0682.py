"""V0682 82-O2: a regulator frame's writes, decided at the federation identity under REGULATOR_WRITE_MODE (core/regulator_writes).

Rule O2 says a caller whose verified licence carries the regulator role reads, and writes only its regulatory certificates, their
withdrawals and its audit reads (the routes its own clients call). Pinned here, without a database (the caller's role is read through
opa_invariants.regulator_of, its database a stand-in that records each read; OPA is off, so nothing here leans on the policy engine):

- off (the default, and any word the module does not know): as before, a regulator frame's write goes on and nothing is read;
- enforce: a claim, a payment's hop, a Guild bid or stake, a contract command, an exchange order, a chat delivery, a named route under
  another method: each refused (403) before its route runs, counted by the matched route's template; its own documents and every read
  go on; a frame that is not a regulator and this frame go on (this frame is never asked);
- shadow: counted the same way, never refused;
- a role that cannot be read: refused in enforce (503), counted in shadow, and nothing is kept for it;
- each lane decides: the client certificate, the internal secret, a frame's licence; and a refusal on the certificate lane is never
  retried on another lane;
- the named writes are the routes the regulator's own clients call, each mounted here (the policy's list equals them:
  test_opa_invariants_rego_v0677.py);
- the served app: every peer-facing write route resolves its caller at the federation identity (so this gate decides it), except
  the ones named below with why a regulator frame cannot write through them; a new one fails here until it is named.
"""
from __future__ import annotations

import inspect
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentvault_registry import opa_invariants as oi
from agentvault_registry.core import federation_auth as fa
from agentvault_registry.core import regulator_writes as rw
from agentvault_registry.core.licence_identity import FRAME_LICENCE_PREFIX
from agentvault_registry.services import audit_passport
from agentvault_registry.services import regulatory_certificates as rc

OWN_TD = "sandbox-a.theprotocol.cloud"          # this frame
REG_TD = "sandbox-r.theprotocol.cloud"          # a regulator frame
PLAIN_TD = "sandbox-b.theprotocol.cloud"        # a frame that is not one
OWN = f"spiffe://{OWN_TD}/service/registry"
REG = f"spiffe://{REG_TD}/service/registry"
PLAIN = f"spiffe://{PLAIN_TD}/service/registry"
CLAIM = "/api/v1/federation/disputes/slash-request"
NAMED = [rc.FEDERATION_PATH, rc.WITHDRAWALS_PATH, audit_passport.FEDERATION_PATH]


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setenv("OPA_ENABLED", "false")
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", OWN_TD)
    monkeypatch.delenv("REGULATOR_WRITE_MODE", raising=False)
    st = SimpleNamespace(reads=[], roles={REG_TD: True, PLAIN_TD: False}, fail=None, caller=None, licence_calls=[])

    class _Session:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *a):
            return False
    monkeypatch.setattr(oi, "_sessions", lambda: _Session)
    oi._REGULATOR_TD.clear()

    async def is_regulator(db, td):
        st.reads.append(td)
        if st.fail is not None:
            raise st.fail
        return st.roles.get(td, False)
    monkeypatch.setattr(oi, "caller_is_regulator", is_regulator)
    monkeypatch.setattr(fa, "is_own_frame_identity", lambda s: str(s).startswith(f"spiffe://{OWN_TD}/"))

    async def certificate(request):
        if st.caller is None:
            raise HTTPException(status_code=401, detail="no client certificate")
        return st.caller
    monkeypatch.setattr(fa, "get_client_spiffe_id", certificate)

    async def licence(key, request):
        st.licence_calls.append(key)
        return FRAME_LICENCE_PREFIX + REG_TD
    monkeypatch.setattr(fa, "_verify_license_key", licence)
    yield st
    oi._REGULATOR_TD.clear()


def _mode(monkeypatch, word):
    monkeypatch.setenv("REGULATOR_WRITE_MODE", word)


async def ask(method, template, path=None, headers=None):
    request = SimpleNamespace(method=method, scope={"route": SimpleNamespace(path=template)},
                              url=SimpleNamespace(path=path or template), headers=headers or {})
    return await fa.get_federation_identity(request, None, None)


def n(mode, decision, method, route) -> float:
    return rw.WRITES.labels(mode=mode, decision=decision, method=method, route=route)._value.get()


@pytest.mark.parametrize("word", [None, "", "off", "enforced", "true", "on", "shadows"])
async def test_off_by_default_and_for_a_word_the_module_does_not_know_a_regulator_write_goes_on_and_nothing_is_read(world, monkeypatch,
                                                                                                                  word):
    if word is not None:
        _mode(monkeypatch, word)
    world.caller = REG
    assert rw.mode() == "off"
    assert await ask("POST", CLAIM) == REG
    assert world.reads == [], "off reads nothing"


def test_the_mode_word_is_read_without_case_or_space():
    import os
    old = os.environ.get("REGULATOR_WRITE_MODE")
    try:
        os.environ["REGULATOR_WRITE_MODE"] = " Enforce "
        assert rw.mode() == "enforce"
        os.environ["REGULATOR_WRITE_MODE"] = "SHADOW"
        assert rw.mode() == "shadow"
    finally:
        if old is None:
            os.environ.pop("REGULATOR_WRITE_MODE", None)
        else:
            os.environ["REGULATOR_WRITE_MODE"] = old


async def test_enforce_refuses_a_regulator_frames_claim_before_its_route_runs(world, monkeypatch):
    _mode(monkeypatch, "enforce")
    world.caller = REG
    before = n("enforce", "outside", "POST", CLAIM)
    with pytest.raises(HTTPException) as e:
        await ask("POST", CLAIM)
    assert e.value.status_code == 403, e.value.detail
    assert str(e.value.detail).startswith("regulator_write_refused") and f"POST {CLAIM}" in str(e.value.detail)
    assert n("enforce", "outside", "POST", CLAIM) == before + 1
    assert world.reads == [REG_TD]


@pytest.mark.parametrize("method, template", [
    ("POST", "/api/v1/teg/fx/route-hop"),                       # a payment's hop: a regulator frame does not pay
    ("POST", "/api/v1/federation/guild/orders/{oid}/bid"),
    ("POST", "/api/v1/federation/guild/stake"),
    ("POST", "/api/v1/federation/contract-command"),
    ("POST", "/api/v1/federation/agora-order"),
    ("POST", "/api/v1/federation/chat/deliver"),
    ("POST", "/api/v1/federation/code-passport/{act}"),
    ("POST", "/api/v1/federation/disputes/slash-confirmation"),
    ("PUT", "/api/v1/federation/regulatory-certificates"),      # a named route is named with its method
    ("DELETE", "/api/v1/federation/peers/{peer_id}"),
])
async def test_enforce_refuses_every_other_write_of_a_regulator_frame(world, monkeypatch, method, template):
    _mode(monkeypatch, "enforce")
    world.caller = REG
    with pytest.raises(HTTPException) as e:
        await ask(method, template)
    assert e.value.status_code == 403, e.value.detail


@pytest.mark.parametrize("route", NAMED)
async def test_its_own_documents_go_on_in_enforce_and_are_counted_as_named(world, monkeypatch, route):
    _mode(monkeypatch, "enforce")
    world.caller = REG
    before = n("enforce", "named", "POST", route)
    assert await ask("POST", route) == REG
    assert n("enforce", "named", "POST", route) == before + 1


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS"])
async def test_a_read_is_never_asked(world, monkeypatch, method):
    _mode(monkeypatch, "enforce")
    world.caller = REG
    assert await ask(method, "/api/v1/federation/agent-cards") == REG
    assert world.reads == []


async def test_a_frame_that_is_not_a_regulator_and_this_frame_go_on(world, monkeypatch):
    _mode(monkeypatch, "enforce")
    world.caller = PLAIN
    assert await ask("POST", CLAIM) == PLAIN
    world.caller = OWN
    assert await ask("POST", CLAIM) == OWN
    assert world.reads == [PLAIN_TD], "this frame is never asked"


async def test_shadow_counts_the_write_by_its_routes_template_and_lets_it_through(world, monkeypatch):
    _mode(monkeypatch, "shadow")
    world.caller = REG
    tpl = "/api/v1/federation/guild/orders/{oid}/bid"
    before = n("shadow", "outside", "POST", tpl)
    assert await ask("POST", tpl, "/api/v1/federation/guild/orders/gwo_1/bid") == REG
    assert n("shadow", "outside", "POST", tpl) == before + 1
    assert n("shadow", "outside", "POST", "/api/v1/federation/guild/orders/gwo_1/bid") == 0, "the template, never the path"


async def test_a_role_that_cannot_be_read_is_refused_in_enforce_counted_in_shadow_and_never_kept(world, monkeypatch):
    world.caller = REG
    world.fail = RuntimeError("the database is away")
    _mode(monkeypatch, "enforce")
    before = n("enforce", "unreadable", "POST", CLAIM)
    with pytest.raises(HTTPException) as e:
        await ask("POST", CLAIM)
    assert e.value.status_code == 503 and str(e.value.detail).startswith("regulator_role_unreadable")
    assert n("enforce", "unreadable", "POST", CLAIM) == before + 1
    _mode(monkeypatch, "shadow")
    before = n("shadow", "unreadable", "POST", CLAIM)
    assert await ask("POST", CLAIM) == REG
    assert n("shadow", "unreadable", "POST", CLAIM) == before + 1
    world.fail = None
    _mode(monkeypatch, "enforce")
    with pytest.raises(HTTPException) as e:
        await ask("POST", CLAIM)
    assert e.value.status_code == 403
    assert world.reads == [REG_TD] * 3, "a failed read is not kept: the next call reads again"


async def test_the_internal_lane_and_a_frames_licence_are_decided_too(world, monkeypatch):
    from agentvault_registry.core import mtls_auth
    _mode(monkeypatch, "enforce")
    monkeypatch.setattr(fa, "is_internal_request", lambda request: True)
    monkeypatch.setattr(fa, "FEDERATION_INTERNAL_SECRET", "s3cret")

    async def fresh(*a, **k):
        return None
    monkeypatch.setattr(mtls_auth, "refresh_peer_trust_domains", fresh)
    monkeypatch.setattr(mtls_auth, "is_trusted_spiffe_id", lambda s: True)
    with pytest.raises(HTTPException) as e:
        await ask("POST", CLAIM, headers={"X-Federation-Secret": "s3cret", "X-Federation-SPIFFE-ID": REG})
    assert e.value.status_code == 403, "the internal lane"
    with pytest.raises(HTTPException) as e:
        await ask("POST", CLAIM, headers={"X-Federation-License": "tp_fed_regulator"})
    assert e.value.status_code == 403, "a frame's licence: the frame it names is the caller"
    assert await ask("POST", rc.FEDERATION_PATH, headers={"X-Federation-License": "tp_fed_regulator"}) == FRAME_LICENCE_PREFIX + REG_TD
    assert world.licence_calls == ["tp_fed_regulator", "tp_fed_regulator"]


async def test_a_refusal_on_the_certificate_lane_is_not_taken_for_a_missing_certificate(world, monkeypatch):
    _mode(monkeypatch, "enforce")
    world.caller = REG
    with pytest.raises(HTTPException) as e:
        await ask("POST", CLAIM)
    assert e.value.status_code == 403, "refused, not 'no federation authentication'"
    with pytest.raises(HTTPException) as e:
        await ask("POST", CLAIM, headers={"X-Federation-License": "tp_fed_regulator"})
    assert e.value.status_code == 403
    assert world.licence_calls == [], "the licence lane is never tried after the certificate lane refused"


def test_the_named_writes_are_the_routes_the_regulators_own_clients_call_and_this_registry_mounts_each():
    from agentvault_registry.routers import audit_grants, regulatory_certificates
    assert rw.named_writes() == {("POST", rc.FEDERATION_PATH), ("POST", rc.WITHDRAWALS_PATH), ("POST", audit_passport.FEDERATION_PATH)}
    mounted = {(m, r.path) for router in (regulatory_certificates.router, audit_grants.router) for r in router.routes
               for m in getattr(r, "methods", ())}
    assert rw.named_writes() <= mounted, rw.named_writes() - mounted


# --- the served app: where each peer-facing write route settles its caller -------------------------------------------------------

READS = {"GET", "HEAD", "OPTIONS"}
PEER_DEPENDENCIES = {"get_federation_identity", "require_peer_registry_identity", "get_client_spiffe_id",
                     "require_sync_trigger_identity", "_caller_spiffe", "mtls_peer_identity"}
PEER_CREDENTIALS = ("X-Federation-License", "X-Federation-Secret", "_verify_license_key(", "get_client_spiffe_id(")

# The peer-facing write routes that settle their caller somewhere else, and why a regulator frame writes nothing through them.
OUTSIDE = {
    ("POST", "/api/v1/admin/api-test/test-endpoint"): "the platform admin's API tester; the secret it names is for its own outbound call",
    ("POST", "/api/v1/admin/cloud-operators/self-restart"): "an operator's own licence key restarts its own stack; a frame's key is refused",
    ("POST", "/api/v1/federation/operator-self/restart"): "the same handler as the operator's self-restart",
    ("POST", "/api/v1/operator-portal/self-restart"): "an operator's admin, on its own registry, asking its parent",
    ("POST", "/api/v1/admin/cloud-operators/{application_id}/provision"): "provisioning, by an admin with the federation flag",
    ("POST", "/api/v1/fiat/proxy/checkout-session"): "an operator's routed fiat checkout; a frame's key is refused",
    ("POST", "/api/v1/federation/cli-audit"): "an audit row from the licence holder's own host, under its own licence key",
    ("POST", "/api/v1/federation/license/rotate-self"): "the licence holder rotates its own licence key",
    ("POST", "/api/v1/federation/release-channel/distributions/{name}/pull-grant"): "a grant to pull a release: the caller reads",
    ("POST", "/api/v1/federation/sync/trigger"): "asks this registry to sync with the caller: this registry reads",
}


def _calls(dependant, out):
    for sub in getattr(dependant, "dependencies", None) or []:
        out.add(getattr(sub.call, "__name__", ""))
        _calls(sub, out)
    return out


def _peer_writes():
    from agentvault_registry.main import app
    from agentvault_registry.services.admin_route_rule import served_routes
    decided, outside = set(), set()
    for r in served_routes(app):
        dependant = getattr(r, "dependant", None)
        methods = set(getattr(r, "methods", None) or ()) - READS
        if dependant is None or not methods:
            continue
        calls = _calls(dependant, set())
        try:
            source = inspect.getsource(r.endpoint)
        except (OSError, TypeError):
            source = ""
        pairs = {(m, r.path) for m in methods}
        if "get_federation_identity" in calls:
            decided |= pairs
        elif calls & PEER_DEPENDENCIES or any(c in source for c in PEER_CREDENTIALS):
            outside |= pairs
    return decided, outside


def test_every_peer_facing_write_is_decided_at_the_federation_identity_or_named_here_with_why_not():
    decided, outside = _peer_writes()
    assert len(decided) >= 50, f"the walk must reach the included routers' routes ({len(decided)})"
    doors = {("POST", CLAIM), ("POST", "/api/v1/teg/fx/route-hop"), ("POST", "/api/v1/federation/guild/orders/{oid}/bid"),
             ("POST", "/api/v1/federation/guild/stake"), ("POST", "/api/v1/federation/contract-command")}
    assert doors <= decided, doors - decided
    assert rw.named_writes() <= decided, "a regulator's own documents arrive at the federation identity too"
    assert outside == set(OUTSIDE), (f"settled outside the federation identity and not named: {sorted(outside - set(OUTSIDE))}; "
                                     f"named and no longer there: {sorted(set(OUTSIDE) - outside)}")
