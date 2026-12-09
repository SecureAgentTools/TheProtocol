"""V0683 83-PH: the physical MVP's registry half (M3), the parts that need no database.

- physical caveats (services/physical_caveats): five axes in one spelling, no MQTT wildcard in a topic, a child inside its
  parent's envelope on every axis (agent_delegation.caveats_subset_ok), a number or its text for a declared limit;
- the two refusal types (core/typed_refusal, errors.http_exception_handler): a suspended or revoked agent's refusal is
  typed agent_suspended or agent_revoked, at the token endpoint as at admission; every other 403 stays `forbidden`;
- the suspension sources (services/coordinated_suspension._replaces): an owner's freeze replaces only the cascade of the
  owner's account; an administrator's suspension and the enforcement policy's replace it;
- the status report's four optional fields (machine, park, clock, anchor), closed like the rest of it;
- the evidence anchor's one shape and its signature (services/evidence_anchors);
- the weights finding (services/physical_weights) and the switches' readings (PHYSICAL_PRESENCE_MODE, OWNER_SUSPEND_MODE,
  PHYSICAL_WEIGHTS_MODE).

RED on v0683/83-ph's base (a5ab1de62): none of these modules exists. Every new mode is off by default.
"""
from __future__ import annotations

import asyncio
import base64
import datetime as dt
import hashlib
from types import SimpleNamespace

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI, HTTPException

from agentvault_registry.services import physical_caveats as pc   # red on the base: the module does not exist

H1, H2 = "ab" * 32, "cd" * 32
REPORT = {"name": "dock-7", "sdk_version": "0.13.0", "uptime_s": 60,
          "mappings": {"orders": {"pending": 0, "done": 3, "dead": 0, "paused": False, "breaker": None}},
          "sources": {"telemetry": {"finished": False, "last_read_at": "2026-12-07T10:00:00Z"}}}


def _run(coro):
    return asyncio.run(coro)


# ── physical caveats ───────────────────────────────────────────────────────────────────────────────────────────────
def test_the_caveats_take_one_spelling():
    out = pc.normalized({"allowed_topics": ["fleet/v1/b", "fleet/v1/a", "fleet/v1/a"], "zone_ids": ["Z2", "Z1"],
                         "max_speed_mps": 1.50, "max_force_n": "120.0", "certified_weights_sha256": H1.upper()})
    assert out == {"allowed_topics": ["fleet/v1/a", "fleet/v1/b"], "zone_ids": ["Z1", "Z2"], "max_speed_mps": "1.5",
                   "max_force_n": "120", "certified_weights_sha256": H1}
    assert pc.normalized({"permissions": ["read.profile"]}) == {}            # no physical axis: nothing added


@pytest.mark.parametrize("bad", [
    {"allowed_topics": ["fleet/#"]}, {"allowed_topics": ["fleet/+/state"]}, {"allowed_topics": []},
    {"allowed_topics": "fleet/v1/a"}, {"allowed_topics": [f"t{i}" for i in range(65)]}, {"zone_ids": ["Z 1"]},
    {"max_speed_mps": "0"}, {"max_speed_mps": "-1"}, {"max_speed_mps": "NaN"}, {"max_speed_mps": "Infinity"},
    {"max_force_n": "1000001"}, {"max_force_n": "a lot"}, {"certified_weights_sha256": "ab" * 31},
    {"certified_weights_sha256": "zz" * 32},
])
def test_a_caveat_outside_the_contract_is_refused_with_a_sentence(bad):
    with pytest.raises(pc.CaveatError) as e:
        pc.normalized(bad)
    assert next(iter(bad)) in str(e.value)


def test_any_physical_axis_names_a_machine():
    for axis, value in (("allowed_topics", ["a"]), ("zone_ids", ["Z1"]), ("max_speed_mps", "1"), ("max_force_n", "1"),
                        ("certified_weights_sha256", H1)):
        assert pc.names_a_machine({"permissions": ["read.profile"], axis: value}), axis
    assert not pc.names_a_machine({"permissions": ["read.profile"], "max_per_tx": 5})
    assert not pc.names_a_machine({"allowed_topics": [], "zone_ids": None})


def test_a_child_permit_stays_inside_its_parents_envelope():
    from agentvault_registry.agent_delegation import caveats_subset_ok
    parent = {"permissions": ["read.profile"], "allowed_topics": ["a", "b"], "zone_ids": ["Z1"], "max_speed_mps": "1.5",
              "max_force_n": "100", "certified_weights_sha256": H1}
    child = {"permissions": ["read.profile"], "allowed_topics": ["a"], "zone_ids": ["Z1"], "max_speed_mps": "1",
             "max_force_n": "50", "certified_weights_sha256": H1}
    assert caveats_subset_ok(child, parent) == (True, None)
    for change, why in (({"allowed_topics": ["a", "c"]}, "allowed_topics_exceed_parent"),
                        ({"allowed_topics": None}, "allowed_topics_exceed_parent"),
                        ({"zone_ids": ["Z2"]}, "zone_ids_exceed_parent"),
                        ({"max_speed_mps": "1.51"}, "max_speed_mps_exceeds_parent"),
                        ({"max_speed_mps": None}, "max_speed_mps_exceeds_parent"),
                        ({"max_force_n": "100.5"}, "max_force_n_exceeds_parent"),
                        ({"certified_weights_sha256": H2}, "certified_weights_sha256_differs_from_parent"),
                        ({"certified_weights_sha256": None}, "certified_weights_sha256_differs_from_parent")):
        assert caveats_subset_ok({**child, **change}, parent) == (False, why), change
    # a parent that bounds no physical axis leaves the child free to add its own
    assert caveats_subset_ok(child, {"permissions": ["read.profile"]}) == (True, None)


def test_the_permit_form_takes_a_number_or_its_text_for_a_declared_limit():
    from pydantic import ValidationError
    from agentvault_registry.routers.agent_delegation_api import CaveatsIn, _caveats_dict
    for v in (1.5, "1.5", "1.50"):
        assert _caveats_dict(CaveatsIn(permissions=["read.profile"], max_speed_mps=v))["max_speed_mps"] == "1.5"
    assert _caveats_dict(CaveatsIn(permissions=["read.profile"], max_force_n=12))["max_force_n"] == "12"
    with pytest.raises(ValidationError):
        CaveatsIn(permissions=["read.profile"], max_speed_mps=True)
    with pytest.raises(HTTPException) as e:
        _caveats_dict(CaveatsIn(permissions=["read.profile"], allowed_topics=["fleet/#"]))
    assert e.value.status_code == 422 and "allowed_topics" in e.value.detail
    assert "allowed_topics" not in _caveats_dict(CaveatsIn(permissions=["read.profile"]))


def test_the_declared_limits_say_whose_they_are_to_enforce():
    lines = pc.describe({"max_speed_mps": "1.5", "max_force_n": "120", "zone_ids": ["Z1"]})
    assert len(lines) == 3
    assert all("declared" in line for line in lines)
    assert "enforced by the machine's own safety functions" in lines[0]


# ── the two refusal types ──────────────────────────────────────────────────────────────────────────────────────────
def _problem_app():
    from agentvault_registry.core.typed_refusal import agent_state
    from agentvault_registry.errors import register_error_handlers
    app = FastAPI()
    register_error_handlers(app)

    @app.get("/suspended")
    async def _s():
        raise agent_state("suspended", "Agent account is suspended")

    @app.get("/revoked")
    async def _r():
        raise agent_state("revoked", "Agent account is revoked")

    @app.get("/policy")
    async def _p():
        raise HTTPException(403, "Refused by policy")
    return app


def _get(app, path, **kw):
    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://reg.test") as c:
            return await c.request(kw.pop("method", "GET"), path, **kw)
    return _run(go())


def test_a_suspended_or_revoked_agent_is_refused_with_its_own_type_and_any_other_403_stays_forbidden():
    app = _problem_app()
    for path, kind in (("/suspended", "agent_suspended"), ("/revoked", "agent_revoked"), ("/policy", "forbidden")):
        r = _get(app, path)
        assert r.status_code == 403, path
        body = r.json()
        assert body["type"] == f"https://docs.theprotocol.cloud/errors/{kind}", path
        assert body["error"]["type"] == kind, path


def test_a_malformed_type_is_never_named():
    from agentvault_registry.core.typed_refusal import TypedRefusal, type_of
    with pytest.raises(ValueError):
        TypedRefusal(403, "x", "Agent-Suspended")
    assert type_of(SimpleNamespace(error_type="Not A Type")) is None
    assert type_of(HTTPException(403, "x")) is None


def test_the_token_endpoint_types_a_suspended_and_a_revoked_agent(monkeypatch):
    from agentvault_registry import database
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.routers import auth_secure
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(auth_secure.router)

    async def no_db():
        yield None
    app.dependency_overrides[database.get_db] = no_db
    for why, kind in (("suspended", "agent_suspended"), ("revoked", "agent_revoked")):
        async def status(db, client_id, client_secret, _why=why):
            return None, _why
        monkeypatch.setattr(auth_secure.agent_crud, "agent_credentials_status", status)
        r = _get(app, "/auth/agent/token", method="POST", data={"username": "cid", "password": "secret"})
        assert r.status_code == 403 and r.json()["type"].endswith(f"/errors/{kind}"), r.text


# ── the suspension sources ─────────────────────────────────────────────────────────────────────────────────────────
def test_an_owners_freeze_replaces_only_the_cascade_and_an_administrator_replaces_the_freeze():
    from agentvault_registry.services.coordinated_suspension import (
        SOURCE_ADMIN as A, SOURCE_DEVELOPER as D, SOURCE_ENFORCEMENT as E, SOURCE_OWNER as O, _replaces)
    assert O == "owner"
    for new in (D, O, A, E):
        assert _replaces(new, None, False)                      # not suspended: the new reason is recorded
    for cur in (None, D, O, A, E):
        assert not _replaces(D, cur, True)                      # the cascade replaces nothing
    assert _replaces(O, D, True)
    for cur in (None, O, A, E):
        assert not _replaces(O, cur, True), cur                 # the owner never takes over the registry's suspension
    for new in (A, E):
        for cur in (None, D, O):
            assert _replaces(new, cur, True), (new, cur)        # then the owner can no longer lift it
        for cur in (A, E):
            assert not _replaces(new, cur, True), (new, cur)


# ── the status report's optional fields ────────────────────────────────────────────────────────────────────────────
def test_the_report_keeps_its_machine_park_and_clock_and_never_its_anchor():
    from agentvault_registry.services import proxy_status as ps
    assert ps.check(REPORT) == REPORT                           # the V0664 contract, unchanged
    full = {**REPORT, "machine": {"state": "parked", "read_at": "2026-12-07T10:00:00Z"},
            "park": {"outcome": "acknowledged", "at": "2026-12-07T09:59:00Z"}, "clock": {"offset_ms": -120},
            "anchor": {"seq": 1}}
    kept = ps.check(full)
    assert "anchor" not in kept
    assert {k: kept[k] for k in ("machine", "park", "clock")} == {k: full[k] for k in ("machine", "park", "clock")}


@pytest.mark.parametrize("extra,why", [
    ({"machine": {"state": "dancing", "read_at": "2026-12-07T10:00:00Z"}}, "machine.state"),
    ({"machine": {"state": "idle", "read_at": "yesterday"}}, "machine.read_at"),
    ({"machine": {"state": "idle", "read_at": "2026-12-07T10:00:00Z", "note": "x"}}, "machine"),
    ({"park": {"outcome": "maybe", "at": "2026-12-07T10:00:00Z"}}, "park.outcome"),
    ({"park": {"outcome": "parked", "at": "2026-02-30T10:00:00Z"}}, "park.at"),
    ({"clock": {"offset_ms": 86_400_001}}, "clock.offset_ms"),
    ({"clock": {"offset_ms": "5"}}, "clock.offset_ms"),
    ({"clock": {"offset_ms": True}}, "clock.offset_ms"),
    ({"clock": {"offset_ms": 1, "drift": 2}}, "clock"),
    ({"anchor": []}, "anchor"),
])
def test_an_optional_field_outside_the_contract_is_refused_naming_it(extra, why):
    from agentvault_registry.services import proxy_status as ps
    with pytest.raises(ps.Refusal) as e:
        ps.check({**REPORT, **extra})
    assert e.value.status == 422 and why in e.value.detail


# ── evidence anchors: the shape and the signature ──────────────────────────────────────────────────────────────────
def _key():
    k = Ed25519PrivateKey.generate()
    raw = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return k, base64.b64encode(raw).decode()


def _anchor(k, pub, **over):
    from agentvault_registry.services import evidence_anchors as ea
    a = {"format": ea.FORMAT, "agent_did": "did:theprotocol:test:m1", "seq": 7, "hash": "0" * 64,
         "manifest_sha256": "1" * 64, "key_id": ea.key_id_of(pub), "written_at": "2026-12-07T10:00:00Z",
         "offset_ms": 12}
    a.update({k2: v for k2, v in over.items() if k2 not in ("sig", "public_key")})
    a["sig"] = base64.b64encode(k.sign(ea.canonical(ea.signed_body(a)).encode())).decode()
    a["public_key"] = pub
    for k2 in ("sig", "public_key"):
        if k2 in over:
            a[k2] = over[k2]
    return a


def test_the_anchor_is_signed_over_its_canonical_fields_by_the_key_its_id_names():
    from agentvault_registry.services import evidence_anchors as ea
    k, pub = _key()
    a = _anchor(k, pub, machine={"state": "parked", "read_at": "2026-12-07T09:59:00Z"})
    assert ea.check(a) is a and ea.signature_ok(a, pub)
    assert ea.key_id_of(pub) == hashlib.sha256(base64.b64decode(pub)).hexdigest()[:16]
    assert ea.canonical({"b": 1, "a": "é"}) == '{"a":"é","b":1}'                 # the SDK's canonical form
    assert set(ea.signed_body(a)) == set(ea.SIGNED) | {"machine"}                 # sig and public_key are not signed
    for change in ({"seq": 8}, {"hash": "2" * 64}, {"machine": {"state": "working", "read_at": "2026-12-07T09:59:00Z"}}):
        assert not ea.signature_ok({**a, **change}, pub), change
    other, other_pub = _key()
    assert not ea.signature_ok(a, other_pub)
    assert not ea.signature_ok(_anchor(other, pub), pub)                         # signed by another key


# An anchor the SDK made (theprotocol.proxy.evidence.make_anchor, a fixed test key): theprotocol-sdk's
# tests/test_proxy_anchors.py pins the same one, so a change to the signed fields or their canonical form on either side
# fails a test on that side.
SDK_ANCHOR = {
    "agent_did": "did:theprotocol:eu.theprotocol.cloud:0f5e2c1a-anchor-vector",
    "format": "theprotocol-evidence-anchor/1",
    "hash": "9" * 64,
    "key_id": "56475aa75463474c",
    "machine": {"read_at": "2026-12-07T16:59:58Z", "state": "working"},
    "manifest_sha256": "a" * 64,
    "offset_ms": -120,
    "park": {"at": "2026-12-07T16:59:30Z", "outcome": "requested"},
    "public_key": "A6EHv/POEL4dcN0Y50vAmWfk1jCbpQ1fHdyGZBJVMbg=",
    "seq": 42,
    "sig": "vbsxE+DXKZyBm9f1MxMPpkQGj4VfIhMqz4icoE5rAg9I961Lq++we6bVJrC55jpdRctDtlxrOI6ySEF+2MqfCw==",
    "written_at": "2026-12-07T17:00:00Z",
}


def test_an_anchor_the_sdk_made_is_taken_in_its_one_shape_and_verifies_under_its_key():
    from agentvault_registry.services import evidence_anchors as ea
    a = dict(SDK_ANCHOR)
    assert ea.check(a) is a and ea.signature_ok(a, a["public_key"])
    assert ea.key_id_of(a["public_key"]) == a["key_id"]
    assert not ea.signature_ok({**a, "offset_ms": 0}, a["public_key"])
    assert not ea.signature_ok({x: v for x, v in a.items() if x != "park"}, a["public_key"])


@pytest.mark.parametrize("over", [
    {"format": "theprotocol-evidence-anchor/2"}, {"seq": 0}, {"seq": True}, {"seq": 2 ** 53 + 1}, {"hash": "A" * 64},
    {"manifest_sha256": "1" * 63}, {"key_id": "0" * 15}, {"written_at": "2026-12-07 10:00:00"},
    {"written_at": "2026-13-07T10:00:00Z"}, {"offset_ms": 86_400_001}, {"offset_ms": 1.5}, {"agent_did": ""},
    {"sig": base64.b64encode(b"x" * 63).decode()}, {"sig": "not base64!"}, {"public_key": base64.b64encode(b"k" * 31).decode()},
    {"machine": {"state": "dancing", "read_at": "2026-12-07T10:00:00Z"}}, {"park": {"outcome": "parked"}},
])
def test_an_anchor_outside_its_one_shape_is_malformed(over):
    from agentvault_registry.services import evidence_anchors as ea
    k, pub = _key()
    with pytest.raises(ea.AnchorRefused) as e:
        ea.check(_anchor(k, pub, **over))
    assert e.value.why == "malformed"


def test_an_anchor_with_a_field_the_contract_does_not_name_or_without_one_it_needs_is_malformed():
    from agentvault_registry.services import evidence_anchors as ea
    k, pub = _key()
    a = _anchor(k, pub)
    for bad in ({**a, "note": "x"}, {x: v for x, v in a.items() if x != "sig"},
                {x: v for x, v in a.items() if x != "offset_ms"}, [a], None):
        with pytest.raises(ea.AnchorRefused):
            ea.check(bad)
    assert ea.check({x: v for x, v in a.items() if x != "public_key"})      # the key is needed only to pin


# ── the weights finding ────────────────────────────────────────────────────────────────────────────────────────────
class _PermitDb:
    """agent_capability_tokens.caveats by id, as the finding reads it."""

    def __init__(self, permits):
        self.permits = permits

    async def execute(self, stmt, params):
        return SimpleNamespace(scalar=lambda: self.permits.get(params["i"]))


def test_the_weights_finding_compares_the_reported_hash_with_the_certified_one():
    from agentvault_registry.services import physical_weights as pw
    db = _PermitDb({1: {"permissions": ["read.profile"], "certified_weights_sha256": H1}, 2: {"permissions": ["x"]}})

    def f(deliverable):
        return _run(pw.finding(db, deliverable))
    assert f(None) is None and f({"report": "done"}) is None and f({"physical": {"weights_sha256": H1}}) is None
    assert f({"physical": {"permit_id": 2, "weights_sha256": H2}}) is None          # the permit certifies no model
    assert f({"physical": {"permit_id": 1, "weights_sha256": H1.upper()}})["finding"] == "ok"
    assert f({"physical": {"permit_id": 1, "weights_sha256": H2}}) == {
        "finding": "mismatch", "permit_id": 1, "certified": H1, "reported": H2}
    assert f({"physical": {"permit_id": 1}})["finding"] == "unreported"
    assert f({"physical": {"permit_id": 1, "weights_sha256": "short"}})["finding"] == "unreported"
    assert f({"physical": {"permit_id": 9, "weights_sha256": H1}})["finding"] == "permit_unknown"
    assert f({"physical": {"permit_id": "nine"}})["finding"] == "permit_unknown"
    assert f('{"physical": {"permit_id": 1, "weights_sha256": "%s"}}' % H2)["finding"] == "mismatch"


# ── the switches ───────────────────────────────────────────────────────────────────────────────────────────────────
def test_every_new_switch_is_off_by_default_and_an_unknown_value_is_never_off(monkeypatch):
    """An unknown value is never off where off would drop a check (presence, weights); a switch that opens a door
    (the freeze, the machine proxy) opens only on the exact word."""
    from agentvault_registry.core import machine_proxy_mode as mp
    from agentvault_registry.services import owner_freeze, physical_presence, physical_weights
    for name in ("PHYSICAL_PRESENCE_MODE", "OWNER_SUSPEND_MODE", "PHYSICAL_WEIGHTS_MODE", "MACHINE_PROXY_MODE"):
        monkeypatch.delenv(name, raising=False)
    assert (physical_presence.mode(), owner_freeze.mode(), physical_weights.mode(), mp.machine_proxy_mode()) == (
        "off", "off", "off", "off")
    for v, want in (("optional", "optional"), (" ENFORCE ", "enforce"), ("sometimes", "enforce")):
        monkeypatch.setenv("PHYSICAL_PRESENCE_MODE", v)
        assert physical_presence.mode() == want, v
    for v, want in (("shadow", "shadow"), ("enforce", "shadow"), ("maybe", "shadow")):    # enforce: not offered yet
        monkeypatch.setenv("PHYSICAL_WEIGHTS_MODE", v)
        assert physical_weights.mode() == want, v
    for v, want in (("on", "on"), (" ON", "on"), ("true", "off"), ("yes", "off")):
        monkeypatch.setenv("OWNER_SUSPEND_MODE", v)          # a freeze is offered only on the exact word
        assert owner_freeze.mode() == want, v
        monkeypatch.setenv("MACHINE_PROXY_MODE", v)          # and anchors and safe-park likewise
        assert mp.machine_proxy_mode() == want, v


def test_a_machines_permit_without_a_person_is_refused_only_under_enforce(monkeypatch):
    from agentvault_registry import security
    from agentvault_registry.services import physical_presence as pp
    monkeypatch.setattr(security, "presented_api_key_id", lambda: None)
    monkeypatch.setattr(security, "presented_api_key_scopes", lambda: None)

    def permit(dev, **kw):
        return _run(pp.for_permit(None, dev, agent_did="did:theprotocol:test:m1", facts={"act": "x"}, **kw))
    monkeypatch.setenv("PHYSICAL_PRESENCE_MODE", "off")
    assert permit(None) == {"mode": "off", "method": "none", "credential": "agent"}
    monkeypatch.setenv("PHYSICAL_PRESENCE_MODE", "optional")
    assert permit(None) == {"mode": "optional", "method": "none", "credential": "agent"}
    assert permit(SimpleNamespace(id=1)) == {"mode": "optional", "method": "none", "credential": "session"}
    monkeypatch.setattr(security, "presented_api_key_id", lambda: 7)
    assert permit(SimpleNamespace(id=1), totp_code="123456") == {"mode": "optional", "method": "none",
                                                                  "credential": "api_key"}
    monkeypatch.setenv("PHYSICAL_PRESENCE_MODE", "enforce")
    with pytest.raises(pp.PresenceError) as e:
        permit(None)
    assert (e.value.status, e.value.code) == (403, "physical_presence_needs_a_person")


def test_a_method_counts_for_the_lift_only_when_it_is_known_to_be_older():
    from agentvault_registry.services.physical_presence import _older, totp_before
    t = dt.datetime(2026, 12, 7, 10, 0, tzinfo=dt.timezone.utc)
    assert _older(None, None) and _older(t, None)
    assert not _older(None, t)                                        # an unknown enrolment time cannot show it is older
    assert _older(t - dt.timedelta(seconds=1), t) and not _older(t, t) and not _older(t + dt.timedelta(seconds=1), t)
    assert _older(dt.datetime(2026, 12, 7, 9, 0), t)                  # a naive time is UTC
    dev = SimpleNamespace(two_fa_enabled=True, totp_secret="enc", two_fa_verified_at=t)
    assert totp_before(dev, None) and totp_before(dev, t + dt.timedelta(minutes=1)) and not totp_before(dev, t)
    assert not totp_before(SimpleNamespace(two_fa_enabled=True, totp_secret=None, two_fa_verified_at=None), None)
