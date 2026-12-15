"""V0685 85-B2: a frame of a partner root reaches this frame on its two lanes only, and never an operator.

The entry pass after a peer bundle lands federates a partner's trust domain with the entries of the FX lane and the
federation lane (the registry's two identities, the TEG, the TEG terminator, the federation terminator) and with no
operator entry, no event store and no terminator of the store. An operator born later never inherits a partner's
trust domain: its three entries are created without it, whether the frame's federation comes from SPIRE_FEDERATE_WITH
or from the live federation list, and the registry carries the list to the frame runner's one-shot. A frame that holds
no partner federates and provisions exactly as before.
"""
from __future__ import annotations

import ast
import asyncio
import collections
import pathlib
import types

import pytest

SRC = pathlib.Path(__file__).resolve().parent.parent / "src" / "agentvault_registry"

OWN = "eu.example.org"
PEER = "asia.example.org"
PARTNER = "pframe.example.net"

ENTRY_SHOW = """Found 13 entries
Entry ID         : e-01
SPIFFE ID        : spiffe://eu.example.org/service/eu-registry
Parent ID        : spiffe://eu.example.org/spire/agent/x509pop/abc
Revision         : 1
X509-SVID TTL    : 14400
JWT-SVID TTL     : default
Selector         : docker:label:com.agentvault.service:svid-writer-eu
FederatesWith    : asia.example.org
DNS name         : eu-nginx-federation

Entry ID         : e-02
SPIFFE ID        : spiffe://eu.example.org/service/teg-layer
Parent ID        : spiffe://eu.example.org/spire/agent/x509pop/abc
Revision         : 1
X509-SVID TTL    : 14400
JWT-SVID TTL     : default
Selector         : docker:label:com.agentvault.service:teg-core-eu

Entry ID         : e-03
SPIFFE ID        : spiffe://eu.example.org/service/registry
Parent ID        : spiffe://eu.example.org/spire/agent/x509pop/abc
Revision         : 1
X509-SVID TTL    : default
JWT-SVID TTL     : default
Selector         : docker:label:com.agentvault.role:registry

Entry ID         : e-04
SPIFFE ID        : spiffe://eu.example.org/service/event-store
Parent ID        : spiffe://eu.example.org/spire/agent/x509pop/abc
Revision         : 1
X509-SVID TTL    : default
JWT-SVID TTL     : default
Selector         : docker:label:com.agentvault.service:svid-writer-es-eu

Entry ID         : e-05
SPIFFE ID        : spiffe://eu.example.org/service/eu-nginx-event-store
Parent ID        : spiffe://eu.example.org/spire/agent/x509pop/abc
Revision         : 1
X509-SVID TTL    : default
JWT-SVID TTL     : default
Selector         : docker:label:com.agentvault.service:svid-writer-nginx-event-store-eu
DNS name         : eu-nginx-event-store

Entry ID         : e-06
SPIFFE ID        : spiffe://eu.example.org/service/eu-nginx-teg
Parent ID        : spiffe://eu.example.org/spire/agent/x509pop/abc
Revision         : 1
X509-SVID TTL    : default
JWT-SVID TTL     : default
Selector         : docker:label:com.agentvault.service:svid-writer-nginx-teg-eu
DNS name         : eu-nginx-teg

Entry ID         : e-07
SPIFFE ID        : spiffe://eu.example.org/service/eu-nginx-federation
Parent ID        : spiffe://eu.example.org/spire/agent/x509pop/abc
Revision         : 1
X509-SVID TTL    : default
JWT-SVID TTL     : default
Selector         : docker:label:com.agentvault.service:svid-writer-nginx-federation-eu
DNS name         : eu-nginx-federation

Entry ID         : e-08
SPIFFE ID        : spiffe://eu.example.org/service/eu-redpanda
Parent ID        : spiffe://eu.example.org/spire/agent/x509pop/abc
Revision         : 1
X509-SVID TTL    : default
JWT-SVID TTL     : default
Selector         : docker:label:com.agentvault.service:svid-writer-redpanda-eu

Entry ID         : e-09
SPIFFE ID        : spiffe://eu.example.org/service/data
Parent ID        : spiffe://eu.example.org/spire/agent/x509pop/abc
Revision         : 1
X509-SVID TTL    : default
JWT-SVID TTL     : default
Selector         : docker:label:com.agentvault.service:svid-writer-data-eu

Entry ID         : e-10
SPIFFE ID        : spiffe://eu.example.org/operator/amsterdam/registry
Parent ID        : spiffe://eu.example.org/spire/agent/x509pop/def
Revision         : 1
X509-SVID TTL    : 14400
JWT-SVID TTL     : default
Selector         : docker:label:com.agentvault.service:registry

Entry ID         : e-11
SPIFFE ID        : spiffe://eu.example.org/operator/amsterdam/svid-writer
Parent ID        : spiffe://eu.example.org/spire/agent/x509pop/def
Revision         : 1
X509-SVID TTL    : 14400
JWT-SVID TTL     : default
Selector         : docker:label:com.agentvault.service:svid-writer-operator
DNS name         : nginx-federation

Entry ID         : e-12
SPIFFE ID        : spiffe://eu.example.org/operator/amsterdam/teg
Parent ID        : spiffe://eu.example.org/spire/agent/x509pop/def
Revision         : 1
X509-SVID TTL    : 14400
JWT-SVID TTL     : default
Selector         : docker:label:com.agentvault.service:teg-layer

Entry ID         : e-13
SPIFFE ID        : spiffe://eu.example.org/agent/did:theprotocol:eu.example.org:0001
Parent ID        : spiffe://eu.example.org/spire/agent/x509pop/abc
Revision         : 1
X509-SVID TTL    : default
JWT-SVID TTL     : default
Selector         : unix:uid:1000
"""

LANE_IDS = {"e-01", "e-02", "e-03", "e-06", "e-07"}
OPERATOR_IDS = {"e-10", "e-11", "e-12"}


class _FakeSpire:
    """exec_fn double: answers `entry show`, records every `entry update`."""

    def __init__(self):
        self.calls = []

    def __call__(self, argv):
        self.calls.append(list(argv))
        if argv[1:3] == ["entry", "show"]:
            return 0, ENTRY_SHOW
        if argv[1:3] == ["entry", "update"]:
            return 0, "Entry ID : " + argv[argv.index("-entryID") + 1]
        raise AssertionError(f"unexpected argv {argv}")

    def updated(self):
        return {c[c.index("-entryID") + 1] for c in self.calls if c[1:3] == ["entry", "update"]}


def _ftp():
    from agentvault_registry.services import frame_test_provisioner as ftp
    return ftp


# ── the entry pass after a bundle lands ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("path,lane", [
    ("service/registry", True), ("service/teg-layer", True), ("service/eu-registry", True),
    ("service/eu-nginx-teg", True), ("service/eu-nginx-federation", True),
    ("service/event-store", False), ("service/eu-nginx-event-store", False), ("service/eu-redpanda", False),
    ("service/data", False), ("operator/amsterdam/registry", False), ("operator/amsterdam/svid-writer", False),
    ("service/amsterdam/registry", False), ("service/amsterdam/eu-registry", False), ("service/eu/x-nginx-teg", False),
    ("service/-registry", False), ("service/-nginx-teg", False),
    ("agent/did:theprotocol:x", False), ("", False),
])
def test_the_partner_lanes_are_the_registry_the_teg_and_their_two_terminators(path, lane):
    assert _ftp().partner_lane_entry(path) is lane


def test_a_partner_is_federated_with_its_two_lanes_and_never_an_operator():
    fake = _FakeSpire()
    ok, detail = _ftp().federate_frame_workload_entries("eu-spire-server", PARTNER, exec_fn=fake, partner=True)
    assert ok is True and detail["partner_lanes_only"] is True
    assert fake.updated() == LANE_IDS
    assert not fake.updated() & OPERATOR_IDS
    assert detail["updated"] == 5 and detail["already"] == 0 and detail["skipped"] == 8
    # every update keeps what the entry federated with before and adds the partner
    first = next(c for c in fake.calls if c[1:3] == ["entry", "update"] and "e-01" in c)
    assert [first[i + 1] for i, a in enumerate(first) if a == "-federatesWith"] == [
        f"spiffe://{PEER}", f"spiffe://{PARTNER}"]


def test_a_partner_reaches_no_operator_even_when_the_caller_asks_for_operators():
    fake = _FakeSpire()
    ok, detail = _ftp().federate_frame_workload_entries("eu-spire-server", PARTNER, exec_fn=fake,
                                                         include_operators=True, partner=True)
    assert ok is True and fake.updated() == LANE_IDS


def test_a_same_root_peer_is_federated_exactly_as_before():
    fake = _FakeSpire()
    ok, detail = _ftp().federate_frame_workload_entries("eu-spire-server", "frame-z.example.org", exec_fn=fake)
    assert ok is True and "partner_lanes_only" not in detail
    # every service entry but the two never federated, and every operator entry
    assert fake.updated() == {"e-01", "e-02", "e-03", "e-04", "e-05", "e-06", "e-07"} | OPERATOR_IDS
    assert detail["skipped"] == 3


def _inv():
    from agentvault_registry.routers import frame_invitations as inv
    return inv


def test_the_row_of_a_partner_frame_is_told_by_type_or_verdict():
    inv = _inv()
    row = types.SimpleNamespace
    assert inv._row_is_partner(row(peer_type="partner", licence_state=None)) is True
    assert inv._row_is_partner(row(peer_type="PARTNER", licence_state="licensed")) is True
    assert inv._row_is_partner(row(peer_type="frame", licence_state="partner")) is True
    assert inv._row_is_partner(row(peer_type="frame", licence_state="licensed")) is False
    assert inv._row_is_partner(row(peer_type="operator", licence_state=None)) is False
    assert inv._row_is_partner(None) is False


@pytest.mark.parametrize("partner,expect_kwargs", [(True, {"partner": True}), (False, {})])
def test_the_bundle_step_hands_the_partner_flag_to_the_entry_pass(monkeypatch, partner, expect_kwargs):
    inv = _inv()
    ftp = _ftp()
    seen = []

    def fake(container, td, **kw):
        seen.append((container, td, kw))
        return True, {"updated": 1}

    monkeypatch.setattr(ftp, "federate_frame_workload_entries", fake)
    monkeypatch.setattr(inv, "_federate_entries_on_approve_enabled", lambda: True)
    mgr = types.SimpleNamespace(spire_container="eu-spire-server")
    out = asyncio.run(inv._federate_entries_after_bundle(mgr, PARTNER, site="approve", partner=partner))
    assert out["ok"] is True
    # a same-root peer's call is the call it always was (no new argument)
    assert seen == [("eu-spire-server", PARTNER, expect_kwargs)]


def _fn(rel, name):
    tree = ast.parse((SRC / rel).read_text(encoding="utf-8"))
    return next(n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)


@pytest.mark.parametrize("route,signal", [("finalize_frame_invitation", "_approver_partner"),
                                          ("approve_frame_invitation", "_partner_root")])
def test_both_invitation_routes_say_when_the_peer_is_a_partner_frame(route, signal):
    fn = _fn("routers/frame_invitations.py", route)
    calls = [n for n in ast.walk(fn) if isinstance(n, ast.Call)
             and getattr(n.func, "id", "") == "_federate_entries_after_bundle"]
    assert len(calls) == 1
    star = [ast.unparse(k.value) for k in calls[0].keywords if k.arg is None]
    assert star == ["{'partner': True} if _peer_is_partner else {}"]
    told = [ast.unparse(n.value) for n in ast.walk(fn) if isinstance(n, ast.Assign)
            and [getattr(t, "id", "") for t in n.targets] == ["_peer_is_partner"]]
    assert len(told) == 1 and signal in told[0] and "_row_is_partner(existing_peer)" in told[0]
    assert next(n.lineno for n in ast.walk(fn) if isinstance(n, ast.Assign)
                and [getattr(t, "id", "") for t in n.targets] == ["_peer_is_partner"]) < calls[0].lineno


# ── an operator's birth ─────────────────────────────────────────────────────────────────────────────────────────────

_FED_LIST = f"""Found 2 federation relationships

Trust domain              : {PEER}
Bundle endpoint URL       : https://asia-spire-server:8443
Bundle endpoint profile   : https_spiffe
Endpoint SPIFFE ID        : spiffe://{PEER}/spire/server

Trust domain              : {PARTNER}
Bundle endpoint URL       : https://pframe-spire-server:8443
Bundle endpoint profile   : https_spiffe
Endpoint SPIFFE ID        : spiffe://{PARTNER}/spire/server
"""

_Res = collections.namedtuple("_Res", "exit_code output")


class _SpireContainer:
    def __init__(self):
        self.calls = []

    def exec_run(self, cmd, demux=False):
        self.calls.append(list(cmd))
        if cmd[1:3] == ["federation", "list"]:
            return _Res(0, (_FED_LIST.encode(), b""))
        if cmd[1:3] == ["entry", "create"]:
            return _Res(0, (b"Entry ID : x", b""))
        raise AssertionError(f"unexpected {cmd}")

    def federates(self):
        out = []
        for c in self.calls:
            if c[1:3] == ["entry", "create"]:
                out.append([c[i + 1] for i, a in enumerate(c) if a == "-federatesWith"])
        return out


@pytest.fixture
def spire(monkeypatch):
    from agentvault_registry.services import operator_provisioner as op
    cont = _SpireContainer()
    monkeypatch.setattr(op, "_get_docker_client",
                        lambda: types.SimpleNamespace(containers=types.SimpleNamespace(get=lambda name: cont)))
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", OWN)
    monkeypatch.delenv("SPIRE_FEDERATE_WITH", raising=False)
    return op, cont


def test_an_operator_born_after_a_partner_federation_does_not_inherit_it(spire):
    op, cont = spire
    assert op.register_spire_entries("amsterdam", "fp", federate_exclude=[PARTNER.upper()]) == 3
    assert cont.federates() == [[f"spiffe://{PEER}"]] * 3


def test_an_operator_is_never_federated_with_a_partner_named_in_the_frames_env(spire, monkeypatch):
    op, cont = spire
    monkeypatch.setenv("SPIRE_FEDERATE_WITH", f"{PEER},spiffe://{PARTNER}")
    assert op.register_spire_entries("amsterdam", "fp", federate_exclude=[PARTNER]) == 3
    assert cont.federates() == [[f"spiffe://{PEER}"]] * 3


def test_an_operator_of_a_frame_without_a_partner_inherits_as_before(spire):
    op, cont = spire
    assert op.register_spire_entries("amsterdam", "fp") == 3
    assert cont.federates() == [[f"spiffe://{PEER}", f"spiffe://{PARTNER}"]] * 3


def test_the_exclusion_drops_only_the_named_trust_domains():
    from agentvault_registry.services import operator_provisioner as op
    kept, dropped = op._without_trust_domains(f"{PEER}, spiffe://{PARTNER}/ ,,other.example",
                                              [f"spiffe://{PARTNER.upper()}", ""])
    assert kept == f"{PEER},other.example" and dropped == [f"spiffe://{PARTNER}/"]
    assert op._without_trust_domains("", [PARTNER]) == ("", [])


def test_provision_operator_carries_the_exclusion_to_the_entries(monkeypatch, tmp_path):
    from agentvault_registry.services import operator_provisioner as op
    seen = []

    class _Stop(Exception):
        pass

    def fake_register(name, fp, domain="", *, federate_exclude=()):
        seen.append((name, fp, tuple(federate_exclude)))
        raise _Stop()

    monkeypatch.setattr(op, "generate_attestation_certs", lambda name, d: "fp")
    monkeypatch.setattr(op, "export_trust_bundle", lambda name, d: None)
    monkeypatch.setattr(op, "register_spire_entries", fake_register)
    with pytest.raises(_Stop):
        op.provision_operator("amsterdam", "did:theprotocol:operator:amsterdam", federate_exclude=[PARTNER])
    with pytest.raises(_Stop):
        op.provision_operator("amsterdam", "did:theprotocol:operator:amsterdam")
    assert seen == [("amsterdam", "fp", (PARTNER,)), ("amsterdam", "fp", ())]


def test_the_runner_spec_carries_the_partner_frames_and_only_when_there_are_some(monkeypatch):
    monkeypatch.setenv("SPIRE_CONTAINER", "eu-spire-server")
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", OWN)
    monkeypatch.setenv("SPIRE_SERVER_ADDRESS", "spire.eu.example.org")
    monkeypatch.setenv("SPIRE_SERVER_PORT", "8081")
    from agentvault_registry.services import operator_provision_client as opc
    base = dict(operator_name="Amsterdam", safe_name="amsterdam", operator_did="did:theprotocol:operator:amsterdam",
                frame="eu", docker_pull_token="tok", phase="bundle")
    spec = opc.build_operator_spec(**base, federate_exclude=[PARTNER.upper(), " ", PARTNER])
    assert spec["spire_federate_exclude"] == [PARTNER]
    assert "spire_federate_exclude" not in opc.build_operator_spec(**base)
    assert "spire_federate_exclude" not in opc.build_operator_spec(**base, federate_exclude=[])


def test_the_runner_bundle_asks_with_the_exclusion(monkeypatch):
    from agentvault_registry.services import operator_provision_client as opc
    monkeypatch.setenv("SPIRE_CONTAINER", "eu-spire-server")
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", OWN)
    monkeypatch.setenv("SPIRE_SERVER_ADDRESS", "spire.eu.example.org")
    monkeypatch.setenv("SPIRE_SERVER_PORT", "8081")
    specs = []

    async def fake_through(*, frame, spec):
        specs.append(spec)
        return {"bundle_filename": "b.tar.gz", "fingerprint": "fp", "spire_entries_registered": 3}

    monkeypatch.setattr(opc, "provision_through_runner", fake_through)
    asyncio.run(opc.bundle_through_runner(frame="eu", operator_name="Amsterdam", safe_name="amsterdam",
                                          operator_did="did:x", docker_pull_token="tok", federate_exclude=[PARTNER]))
    asyncio.run(opc.bundle_through_runner(frame="eu", operator_name="Amsterdam", safe_name="amsterdam",
                                          operator_did="did:x", docker_pull_token="tok"))
    assert specs[0]["spire_federate_exclude"] == [PARTNER]
    assert "spire_federate_exclude" not in specs[1]


def test_the_application_route_hands_the_partner_frames_to_the_runner(monkeypatch):
    from agentvault_registry.core import frame_slug as fs
    from agentvault_registry.routers import operator_applications as oa
    from agentvault_registry.services import operator_provision_client as opc
    asked = []

    async def fake_bundle(**kw):
        asked.append(kw)
        return {"bundle_filename": "b.tar.gz"}

    monkeypatch.setattr(opc, "bundle_through_runner", fake_bundle)
    monkeypatch.setattr(fs, "frame_slug", lambda: "eu")
    base = dict(operator_name="Amsterdam", safe_name="amsterdam", operator_did="did:x", application_id="a1")
    asyncio.run(oa._bundle_through_runner(**base, federate_exclude=[PARTNER]))
    asyncio.run(oa._bundle_through_runner(**base))
    asyncio.run(oa._bundle_through_runner(**base, federate_exclude=[]))
    assert asked[0]["federate_exclude"] == [PARTNER] and asked[0]["frame"] == "eu", asked[0]
    # without partner frames the call is the call it always was
    assert [sorted(a) for a in asked[1:]] == [sorted(["frame", *base])] * 2, asked[1:]


def _host_spec(tmp_path, **extra):
    import json
    spec = {"phase": "bundle", "operator_name": "Amsterdam", "safe_name": "amsterdam", "operator_did": "did:x",
            "frame": "eu", "stack_root": str(tmp_path), "job_id": "j1", "docker_pull_token": "tok",
            "spire_container": "eu-spire-server", "spire_trust_domain": OWN,
            "spire_server_address": "spire.eu.example.org", "spire_server_port": "8081", **extra}
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec))
    return str(path)


def test_the_one_shot_refuses_an_exclusion_of_the_wrong_shape(tmp_path):
    from agentvault_registry import host_work as hw
    with pytest.raises(hw.HostWorkRefused, match="spire_federate_exclude"):
        hw.read_spec(_host_spec(tmp_path, spire_federate_exclude=PARTNER))
    with pytest.raises(hw.HostWorkRefused, match="spire_federate_exclude"):
        hw.read_spec(_host_spec(tmp_path, spire_federate_exclude=[PARTNER, 7]))
    assert hw.read_spec(_host_spec(tmp_path, spire_federate_exclude=[PARTNER]))["spire_federate_exclude"] == [PARTNER]
    assert "spire_federate_exclude" not in hw.read_spec(_host_spec(tmp_path))


@pytest.mark.parametrize("exclude,expect", [([PARTNER], {"federate_exclude": [PARTNER]}), (None, {})])
def test_the_one_shot_builds_the_bundle_with_the_exclusion(monkeypatch, tmp_path, exclude, expect):
    from agentvault_registry import host_work as hw
    calls = []

    def fake_provision(name, did, **kw):
        calls.append((name, did, kw))
        return types.SimpleNamespace(bundle_path=str(tmp_path / "b.tar.gz"), entries_registered=3,
                                     docker_pull_token_hash="h", docker_pull_token_prefix="p", fingerprint="fp",
                                     cert_expiry=None)

    fake_mod = types.SimpleNamespace(provision_operator=fake_provision)
    monkeypatch.setattr(hw, "_load_provisioner", lambda *a, **k: fake_mod)
    monkeypatch.setattr(hw, "_bundles_dir", lambda spec, notes: str(tmp_path))
    monkeypatch.setattr(hw, "_side_effect", lambda what: None)
    # the step writes these into the environment: set first, so the fixture puts back what was there
    for k in ("OPERATOR_BUNDLES_DIR", "SPIRE_CONTAINER", "SPIRE_TRUST_DOMAIN", "SPIRE_SERVER_ADDRESS",
              "SPIRE_SERVER_PORT"):
        monkeypatch.setenv(k, "unset-by-the-test")
    spec = {"operator_name": "amsterdam", "operator_did": "did:x", "docker_pull_token": "tok",
            "spire_container": "eu-spire-server", "spire_trust_domain": OWN,
            "spire_server_address": "spire.eu.example.org", "spire_server_port": "8081"}
    if exclude is not None:
        spec["spire_federate_exclude"] = exclude
    hw._bundle_step(spec, [])
    # without partner frames the call is the call it always was
    assert calls == [("amsterdam", "did:x", {"docker_pull_token": "tok", **expect})]


# ── the read the births use ─────────────────────────────────────────────────────────────────────────────────────────

def test_the_births_read_every_partner_frame_in_any_status():
    from agentvault_registry.core import mtls_auth as ma
    rows = [("frame", "ACTIVE", PEER, "licensed"), ("partner", "INACTIVE", PARTNER.upper(), "partner"),
            ("frame", "SUSPENDED", "other.example.net", "partner"), ("operator", "ACTIVE", "op.example.org", None),
            ("frame", "ACTIVE", "old.example.org")]

    async def fetch():
        return rows

    assert asyncio.run(ma.partner_domains_for_operator_births(fetch=fetch)) == ["other.example.net", PARTNER]


def test_a_birth_whose_peer_rows_cannot_be_read_hears_so():
    from agentvault_registry.core import mtls_auth as ma

    async def fetch():
        raise RuntimeError("database gone")

    with pytest.raises(RuntimeError, match="database gone"):
        asyncio.run(ma.partner_domains_for_operator_births(fetch=fetch))


@pytest.mark.parametrize("rel,fn,builders", [
    ("routers/operator_applications.py", "activate_operator", ("provision_operator", "_bundle_through_runner")),
    ("routers/operator_self_service.py", None, ("provision_operator",)),
    ("services/cloud_provisioner.py", "provision_cloud_operator", ("provision_operator", "bundle_through_runner")),
])
def test_every_birth_reads_the_partner_frames_before_it_builds(rel, fn, builders):
    tree = ast.parse((SRC / rel).read_text(encoding="utf-8"))
    scope = tree if fn is None else next(
        n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == fn)
    reads = [n.lineno for n in ast.walk(scope) if isinstance(n, ast.Await) and isinstance(n.value, ast.Call)
             and getattr(n.value.func, "id", "") in ("partner_domains_for_operator_births", "_pdob")]
    assert reads, f"{rel} builds an operator bundle without reading the partner frames"
    # the names the read is bound to, and every value each name is ever given in this scope
    read_names = {t.id for n in ast.walk(scope) if isinstance(n, ast.Assign) and isinstance(n.value, ast.Await)
                  and isinstance(n.value.value, ast.Call)
                  and getattr(n.value.value.func, "id", "") in ("partner_domains_for_operator_births", "_pdob")
                  for t in n.targets if isinstance(t, ast.Name)}
    assert read_names, f"{rel} reads the partner frames without keeping what it read"
    given = {}
    for n in ast.walk(scope):
        if isinstance(n, ast.Assign):
            for t in n.targets:
                if isinstance(t, ast.Name):
                    given.setdefault(t.id, []).append(n.value)

    def carries(expr, depth=0):
        names = {x.id for x in ast.walk(expr) if isinstance(x, ast.Name)}
        if names & read_names:
            return True
        return depth < 2 and any(given.get(nm) and all(carries(v, depth + 1) for v in given[nm]) for nm in names)

    for name in builders:
        uses = [n for n in ast.walk(scope) if isinstance(n, ast.Call) and (
            getattr(n.func, "id", "") == name or getattr(n.func, "attr", "") == name
            or any(getattr(a, "attr", "") == name or getattr(a, "id", "") == name for a in n.args[:1]))]
        assert uses, f"{name} not called in {rel}"
        for call in uses:
            assert min(reads) < call.lineno, f"{name} at line {call.lineno} runs before the partner frames are read"
            assert any((k.arg is None or k.arg == "federate_exclude") and carries(k.value) for k in call.keywords), (
                f"{name} at line {call.lineno} does not carry the partner frames it read")


@pytest.fixture
def cascade(monkeypatch):
    from agentvault_registry.core import mtls_auth as ma
    from agentvault_registry.services import operator_renamer as rn
    seen = types.SimpleNamespace(stopped=[], reissued=[], rolled_back=[], unquiesced=[], read=None)

    async def validate(application, new_slug, db):
        return {"ok": True, "old_slug": "amsterdam", "new_slug": "rotterdam", "errors": []}

    async def snapshot(application, old, db):
        return {"snapshot_dir": "/snap"}

    def reissue(old, new, application, federate_exclude=()):
        seen.reissued.append(list(federate_exclude))
        raise RuntimeError("the cascade stops after the re-issue")

    async def rollback(old, new, application, snap, *, federate_exclude=()):
        seen.rolled_back.append(list(federate_exclude))
        raise RuntimeError("the rollback stops too")

    async def read():
        if isinstance(seen.read, Exception):
            raise seen.read
        return seen.read

    monkeypatch.setattr(rn, "RENAME_STATUS", {})
    monkeypatch.setattr(rn, "_status_redis", lambda: None)
    monkeypatch.setattr(rn, "validate_rename", validate)
    monkeypatch.setattr(rn, "_phase0_quiesce", lambda old: None)
    monkeypatch.setattr(rn, "_phase1_snapshot", snapshot)
    monkeypatch.setattr(rn, "_phase2_stop", lambda old: seen.stopped.append(old))
    monkeypatch.setattr(rn, "_phase3_spire_reissue", reissue)
    monkeypatch.setattr(rn, "_rollback", rollback)
    monkeypatch.setattr(rn, "_phase8_unquiesce", lambda old: seen.unquiesced.append(old))
    monkeypatch.setattr(rn, "_ALLOW_MUTATING", True)
    monkeypatch.setattr(ma, "partner_domains_for_operator_births", read)
    seen.run = lambda: asyncio.run(rn.rename_operator(types.SimpleNamespace(), "rotterdam", None))
    return seen


def test_a_rename_whose_peer_rows_cannot_be_read_renames_nothing(cascade):
    cascade.read = RuntimeError("database gone")
    out = cascade.run()
    assert out["state"] == "failed" and "could not be read" in out["error"], out
    assert cascade.stopped == [] and cascade.reissued == [] and cascade.unquiesced == ["amsterdam"], vars(cascade)


def test_a_rename_carries_the_partner_frames_to_the_reissue_and_its_rollback(cascade):
    cascade.read = [PARTNER]
    out = cascade.run()
    assert cascade.stopped == ["amsterdam"] and cascade.reissued == [[PARTNER]], vars(cascade)
    assert cascade.rolled_back == [[PARTNER]] and out["state"] == "failed" and out.get("rollback_error"), out
    assert cascade.unquiesced == ["amsterdam"]


def test_a_rename_reissues_the_entries_without_the_partner_frames(monkeypatch):
    from agentvault_registry.services import operator_provisioner as op
    from agentvault_registry.services import operator_renamer as rn
    seen = []
    monkeypatch.setattr(op, "register_spire_entries",
                        lambda name, fp, domain="", *, federate_exclude=(): seen.append((name, tuple(federate_exclude))))
    monkeypatch.setattr(rn._prov, "_delete_op_spire_entries", lambda slug: 0)
    app = types.SimpleNamespace(spire_fingerprint="fp")
    rn._phase3_spire_reissue("amsterdam", "rotterdam", app, [PARTNER])
    rn._phase3_spire_reissue("amsterdam", "rotterdam", app)
    assert seen == [("rotterdam", (PARTNER,)), ("rotterdam", ())]
