"""V0677 77-R5 (order gwo_3629d0590adc13edc799a18e; DESIGN_2026-11-25_INHOUSE_WORK.md, part R5): declared links and the owner reference on a
bid from another registry, without a database.

  - the switch (DECLARED_LINKS_ENABLED): off unless set, and published in the public registry-config from the function the routes and the rule
    read. Off, the routes answer 403 before the body and are out of the OpenAPI schema, the related-party rule reads nothing of this part, a
    federated bid's owner reference is neither read nor kept, the bidder's home attaches none, and no card carries the block;
  - the statement (a link) and the owner reference (a bid) are the developer card's envelope (devcard/0.1, signed with the home's registry-card
    key) under purposes of their own; the owner reference names the home and the developer's number and never a name or an e-mail address;
    a developer's number is one developers.id can hold, a firm bid's payee number travels only beside its payee, and a statement is taken
    only by the registry it names (the review's fix pass, 77-R5 C, D, E);
  - a link is live only while both homes confirmed it and nobody took it back;
  - with the bid's owner reference and the confirmed declarations, the rule answers unrelated, same_developer through a declared link, or
    not_stated without a reference; a federated bid stands whatever its reference (nothing here refuses in-house work);
  - the card's block is a home extension: derived where a card is served, stripped from what an owner writes.
The two homes on real databases: test_declared_links_v0677_db.py. Red before: no module declared_links.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import inspect
import types

import pytest

from agentvault_registry.core.peer_credentials import PeerAddress
from agentvault_registry.services import declared_links as dl
from agentvault_registry.services import related_party as rp

NOW = dt.datetime(2026, 11, 25, 20, 0, tzinfo=dt.timezone.utc)
SIG = {"alg": "EdDSA", "kid": "spiffe://asia/registry#1", "value": "c2ln"}


# --- the switch -------------------------------------------------------------------------------------------------------------------------

def test_the_switch_is_off_unless_set(monkeypatch):
    monkeypatch.delenv("DECLARED_LINKS_ENABLED", raising=False)
    assert dl.enabled() is False
    for word, want in (("true", True), ("ON", True), ("1", True), ("false", False), ("", False), ("shadow", False)):
        monkeypatch.setenv("DECLARED_LINKS_ENABLED", word)
        assert dl.enabled() is want, word


@pytest.fixture
def registry_config(monkeypatch):
    from agentvault_registry import main as M
    from agentvault_registry.core import federation_view as fv

    async def no_manifest():
        return None
    monkeypatch.setattr(fv, "manifest_now", no_manifest)
    route = next(r for r in M.app.routes if getattr(r, "path", "") == "/api/v1/public/registry-config")
    return lambda: asyncio.run(route.endpoint())


@pytest.mark.parametrize("value,want", [("true", True), ("on", True), ("", False), ("off", False), ("shadow", False)])
def test_the_public_registry_config_states_the_switch(registry_config, monkeypatch, value, want):
    monkeypatch.setenv("DECLARED_LINKS_ENABLED", value)
    assert registry_config()["declared_links_enabled"] is want
    assert dl.enabled() is want                                          # the function the routes and the rule read


ROUTES = (("GET", "/api/v1/developers/me/declared-links", None), ("POST", "/api/v1/developers/me/declared-links", {"nonsense": 1}),
          ("DELETE", "/api/v1/developers/me/declared-links/dlk_x", None), ("PUT", "/api/v1/developers/me/owner-reference", None),
          ("GET", "/api/v1/organizations/org-x/declared-firms", None), ("POST", "/api/v1/organizations/org-x/declared-firms", {}),
          ("DELETE", "/api/v1/organizations/org-x/declared-firms/dlk_x", None), ("POST", "/api/v1/federation/declared-links", {"x": 1}))


def test_off_the_routes_answer_403_before_the_body(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from agentvault_registry.routers import declared_links as routes
    monkeypatch.delenv("DECLARED_LINKS_ENABLED", raising=False)
    app = FastAPI()
    app.include_router(routes.router)
    c = TestClient(app)
    for method, path, body in ROUTES:
        r = c.request(method, path, json=body)
        assert r.status_code == 403 and "DECLARED_LINKS_ENABLED" in r.text, (method, path, r.status_code, r.text)
    # a body FastAPI cannot read: it reads a route's body before any dependency runs, so here only the switch-first route class answers 403
    # (the router's Depends alone answers 422). Review 77-R5 F: the readable bodies above could not tell the two apart.
    for method, path, _body in ROUTES:
        if method in ("POST", "PUT"):
            r = c.request(method, path, content=b"{not json", headers={"content-type": "application/json"})
            assert r.status_code == 403 and "DECLARED_LINKS_ENABLED" in r.text, ("unreadable", method, path, r.status_code, r.text[:200])


def test_off_leaves_the_routes_out_of_the_schema():
    from agentvault_registry.main import app
    app.openapi_schema = None
    try:
        spec = app.openapi()
    finally:
        app.openapi_schema = None
    assert not [p for p in spec["paths"] if "declared-" in p or p.endswith("/owner-reference")]


def test_on_documents_the_routes():
    """A fresh process under DECLARED_LINKS_ENABLED=true (the schema follows the switch the process was started with)."""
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
        print("RESULT " + json.dumps(sorted(p for p in spec["paths"] if "declared-" in p or p.endswith("/owner-reference"))))
    """)
    run = subprocess.run([sys.executable, "-c", code], env=dict(os.environ, DECLARED_LINKS_ENABLED="true"), capture_output=True, text=True,
                         timeout=300)
    line = next((x for x in run.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, run.stderr[-2000:]
    assert json.loads(line[len("RESULT "):]) == [
        "/api/v1/developers/me/declared-links", "/api/v1/developers/me/declared-links/{link_id}", "/api/v1/developers/me/owner-reference",
        "/api/v1/federation/declared-links", "/api/v1/organizations/{org_id}/declared-firms",
        "/api/v1/organizations/{org_id}/declared-firms/{link_id}"]


# --- the two documents -------------------------------------------------------------------------------------------------------------------

def _dev(i=41, **kw):
    base = dict(id=i, display_name="Wen Li", name="wen", email="wen@asia.example", is_verified=True, is_suspended=False,
                deletion_status=None, deletion_requested_at=None, deleted_at=None)
    return types.SimpleNamespace(**{**base, **kw})


def _agent(did="did:theprotocol:asia:worker", dev=41):
    return types.SimpleNamespace(did=did, status="active", creator_developer_id=dev)


def test_the_owner_reference_names_the_home_and_the_number_and_never_a_name_or_an_address(monkeypatch):
    monkeypatch.setenv("REGISTRY_FEDERATION_NAME", "ASIA")
    p = dl.owner_reference_payload(_dev(), _agent(), "gwo_x", NOW)
    assert (p["schema"], p["purpose"]) == ("devcard/0.1", "guild_owner_reference")
    assert (p["home_registry"], p["developer_ref"], p["agent_did"], p["order_id"]) == ("ASIA", "41", "did:theprotocol:asia:worker", "gwo_x")
    assert set(p) == {"schema", "purpose", "developer_ref", "home_registry", "standing", "agent_did", "order_id", "issued_at"}, p
    flat = repr(p)
    assert "Wen" not in flat and "wen" not in flat and "@" not in flat, flat
    firm = dl.owner_reference_payload(_dev(), _agent(), "gwo_x", NOW, payee=_agent("did:theprotocol:asia:treasury", 43), payee_dev=_dev(43))
    assert (firm["payee_did"], firm["payee_developer_ref"]) == ("did:theprotocol:asia:treasury", "43") and "@" not in repr(firm)
    env = {"payload": p, "signature": SIG}
    assert dl.owner_reference_refusal(env, NOW) is None and dl.owner_reference_refusal({"payload": firm, "signature": SIG}, NOW) is None
    for bad, code in (({"purpose": "code_governance"}, "wrong_purpose"), ({"developer_ref": "wen@asia.example"}, "card_malformed"),
                      ({"order_id": None}, "card_malformed"), ({"payee_did": "did:x", "payee_developer_ref": "Wen"}, "card_malformed"),
                      ({"schema": "devcard/9"}, "card_malformed")):
        got = dl.owner_reference_refusal({"payload": {**p, **bad}, "signature": SIG}, NOW)
        assert got and got[1] == code, (bad, got)
    assert dl.owner_reference_refusal(env, NOW + dt.timedelta(seconds=dl.CARD_MAX_AGE_SECONDS + 5))[1] == "card_expired"


def test_a_statement_says_which_account_here_links_to_which_account_there_and_nothing_else(monkeypatch):
    monkeypatch.setenv("REGISTRY_FEDERATION_NAME", "EU")
    p = dl.statement_payload("developer", 11, "ASIA", "41", "confirm", NOW)
    assert p == {"schema": "devcard/0.1", "purpose": "declared_link", "home_registry": "EU", "kind": "developer", "ref": "11",
                 "link_to": {"home": "ASIA", "ref": "41"}, "act": "confirm", "issued_at": NOW.isoformat()}
    env = {"payload": p, "signature": SIG}
    assert dl.statement_refusal(env, NOW) is None
    firm = dl.statement_payload("organization", "org-eu", "ASIA", "8b5e-org", "withdraw", NOW)
    assert dl.statement_refusal({"payload": firm, "signature": SIG}, NOW) is None
    for bad in ({"act": "vote"}, {"kind": "agent"}, {"ref": ""}, {"ref": "a@b.example"}, {"link_to": {"home": "ASIA"}},
                {"link_to": {"home": "ASIA", "ref": "Wen Li"}}, {"purpose": "code_governance"}, {"schema": "x"}, {"home_registry": ""}):
        assert dl.statement_refusal({"payload": {**p, **bad}, "signature": SIG}, NOW), bad
    assert dl.statement_refusal({"payload": p}, NOW)[1] == "card_malformed"
    assert dl.statement_refusal(env, NOW + dt.timedelta(seconds=dl.CARD_MAX_AGE_SECONDS + 5))[1] == "card_expired"
    assert dl.statement_refusal(env, NOW - dt.timedelta(seconds=dl.CARD_SKEW_SECONDS + 5))[1] == "card_not_yet_valid"


def test_a_developer_number_is_one_a_registry_can_hold():
    """developers.id is an integer column on every registry of the federation, and a home writes a number without a leading zero: zero, a
    leading zero, a number past 2147483647, a trailing newline, other digits, a name or an int name no account anywhere and are refused.
    Review 77-R5 C: digits only (1 to 20 of them) let 99999999999 reach the integer column, a 500 at the federation route."""
    for ref in ("1", "41", "2147483647"):
        assert dl.ref_ok("developer", ref), ref
    for ref in ("0", "041", "2147483648", "99999999999", "9" * 20, "41\n", "4 1", "٤١", "", None, 41, "Wen"):
        assert not dl.ref_ok("developer", ref), repr(ref)
    assert dl.ref_ok("organization", "8b5e-org") and not dl.ref_ok("organization", "org-asia\n")
    p = dl.statement_payload("developer", 11, "ASIA", "99999999999", "confirm", NOW)
    assert dl.statement_refusal({"payload": p, "signature": SIG}, NOW)[1] == "card_malformed"
    ref = {**dl.owner_reference_payload(_dev(), _agent(), "gwo_x", NOW), "developer_ref": "99999999999"}
    assert dl.owner_reference_refusal({"payload": ref, "signature": SIG}, NOW)[1] == "card_malformed"


def test_a_payee_number_travels_only_beside_its_payee():
    """A home sets a firm bid's payee agent and its developer's number together (owner_reference_payload): a card carrying one without the
    other is malformed, so a name or an address in the payee number's place is refused with or without a payee agent, and the host keeps a
    payee number only beside the payee it checked. Review 77-R5 D: the number was checked only when the payee agent was there, and kept
    whenever present (a name stored on the bid; past 20 characters, the bid itself a 500)."""
    p = dl.owner_reference_payload(_dev(), _agent(), "gwo_x", NOW)
    firm = {**p, "payee_did": "did:theprotocol:asia:treasury", "payee_developer_ref": "43"}
    assert dl.owner_reference_refusal({"payload": firm, "signature": SIG}, NOW) is None
    for bad in ({"payee_developer_ref": "wen@asia.example"}, {"payee_developer_ref": "Wen Li"}, {"payee_developer_ref": "43"},
                {"payee_did": "did:theprotocol:asia:treasury"}, {"payee_did": "", "payee_developer_ref": "43"},
                {"payee_did": "did:theprotocol:asia:treasury", "payee_developer_ref": "9" * 21}):
        got = dl.owner_reference_refusal({"payload": {**p, **bad}, "signature": SIG}, NOW)
        assert got and got[1] == "card_malformed", (bad, got)


def test_both_documents_are_the_developer_cards_envelope_signed_by_the_one_signer():
    """No new signature scheme: the passport's schema, its age and skew, its signer (routers/dev_card.sign_devcard_payload), its presenter
    binding (code_passport.bind_home) and its verification against the home's published keys (exchange_passport.verify_devcard_envelope)."""
    from agentvault_registry.services import code_passport as cp
    assert (dl.SCHEMA, dl.CARD_MAX_AGE_SECONDS, dl.CARD_SKEW_SECONDS) == (cp.SCHEMA, cp.CARD_MAX_AGE_SECONDS, cp.CARD_SKEW_SECONDS)
    src = inspect.getsource(dl)
    for needle in ("sign_devcard_payload(", "bind_home(", "verify_devcard_envelope(", "card_refusal("):
        assert needle in src, needle
    assert "Ed25519PrivateKey" not in src and "hashlib" not in src


# --- live only while both homes confirmed it ----------------------------------------------------------------------------------------

def _row(here=None, there=None, gone=None):
    return types.SimpleNamespace(here_confirmed_at=here, there_confirmed_at=there, withdrawn_at=gone)


def test_a_link_is_live_only_while_both_homes_confirmed_it_and_nobody_took_it_back():
    rows = (_row(), _row(NOW), _row(None, NOW), _row(NOW, NOW), _row(NOW, NOW, NOW), _row(NOW, None, NOW))
    assert [dl.is_live(r) for r in rows] == [False, False, False, True, False, False]
    assert [dl.state_of(r) for r in rows] == ["pending_both", "pending_there", "pending_here", "live", "withdrawn", "withdrawn"]
    for clause in ("here_confirmed_at IS NOT NULL", "there_confirmed_at IS NOT NULL", "withdrawn_at IS NULL"):
        assert clause in dl.LIVE_SQL, clause


# --- the rule's inputs -------------------------------------------------------------------------------------------------------------------

class _NoReads:
    async def execute(self, *a, **k):
        raise AssertionError("this part read the database where it must not (the switch off, or a refusal that comes before any read)")

    async def get(self, *a, **k):
        raise AssertionError("this part read the database where it must not (the switch off, or a refusal that comes before any read)")


async def test_off_nothing_of_this_part_is_read(monkeypatch):
    monkeypatch.delenv("DECLARED_LINKS_ENABLED", raising=False)
    poster = rp.Side(did="did:a:poster", known=True, developer_id=1)
    worker = rp.Side(did="did:b:worker", known=False)
    order = {"awarded_bid_id": 5, "worker_home_registry": "https://b.example", "payee_org_id": None}
    assert await dl.relation_inputs(_NoReads(), order, poster, worker, None) == (worker, None, {})
    assert await dl.card_states(_NoReads(), ["did:a:poster"]) == {}
    assert await dl.card_state(_NoReads(), "did:a:poster") is None
    assert await dl.owner_reference_for_bid(_NoReads(), _agent(), order_id="gwo_x", target_registry_url="https://b.example") is None
    assert await dl.take_owner_reference(_NoReads(), "spiffe://b.example/service/registry", {"payload": {}}, bidder_did="did:b:worker",
                                         order_id="gwo_x") == (None, None)


async def test_a_number_no_registry_can_hold_is_refused_before_anything_is_read(monkeypatch):
    """The press and the other home's statement both refuse it before a read (review 77-R5 C)."""
    monkeypatch.setenv("DECLARED_LINKS_ENABLED", "true")
    monkeypatch.setenv("REGISTRY_FEDERATION_NAME", "EU")
    now = dt.datetime.now(dt.timezone.utc)
    assert (await dl.declare(_NoReads(), kind="developer", local=11, home="ASIA", ref="99999999999"))[0] == 422
    incoming = {**dl.statement_payload("developer", 41, "EU", "99999999999", "confirm", now), "home_registry": "ASIA"}
    status, out = await dl.receive(_NoReads(), "spiffe://asia/service/registry", {"statement": {"payload": incoming, "signature": SIG}})
    assert (status, out["code"]) == (403, "card_malformed"), out


async def test_a_statement_is_taken_only_by_the_registry_it_names(monkeypatch):
    """receive takes a statement only where the account it links to lives: this registry's federation name, case folded (a press names the
    other registry by its peer row, whose name is that registry's federation name). A confirmation a home signed for another registry's
    account is refused before any key is read. Review 77-R5 E: it confirmed this registry's account of the same number."""
    monkeypatch.setenv("DECLARED_LINKS_ENABLED", "true")
    monkeypatch.setenv("REGISTRY_FEDERATION_NAME", "EU")
    now = dt.datetime.now(dt.timezone.utc)
    reached = []

    async def bound(db, peer, env, agent_did):                          # the key check: recorded, and stopped there (no database here)
        reached.append(env["payload"]["link_to"]["home"])
        return None, (403, "card_signature", "not verified in this test")
    monkeypatch.setattr(dl, "_bound_and_verified", bound)
    base = {**dl.statement_payload("developer", 41, "EU", "11", "confirm", now), "home_registry": "ASIA"}
    for home, code in (("NOWHERE", "another_registry"), ("ASIA", "another_registry"), ("EU", "card_signature"), ("eu", "card_signature")):
        env = {"payload": {**base, "link_to": {"home": home, "ref": "11"}}, "signature": SIG}
        status, out = await dl.receive(_NoReads(), "spiffe://asia/service/registry", {"statement": env})
        assert (status, out["code"]) == (403, code), (home, out)
    assert reached == ["EU", "eu"]


class _Res:
    def __init__(self, rows):
        self.rows = list(rows)

    def first(self):
        return self.rows[0] if self.rows else None

    def all(self):
        return list(self.rows)

    def scalar(self):
        return self.rows[0][0] if self.rows else None


class _Db:
    """Answers by SQL substring, in order; records every statement."""

    def __init__(self, handlers=()):
        self.handlers, self.sql = list(handlers), []

    async def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        self.sql.append((sql, params))
        for needle, rows in self.handlers:
            if needle in sql:
                return _Res(rows)
        return _Res([])

    async def commit(self):        # 91-BD: the proxy commits its note of what it asks before it sends
        return None

    async def rollback(self):
        return None


POSTER = rp.Side(did="did:theprotocol:eu:poster", known=True, developer_id=11)
REMOTE = rp.Side(did="did:theprotocol:asia:worker", known=False)
ORDER = {"awarded_bid_id": 5, "worker_home_registry": "https://asia.example", "payee_org_id": None}


async def test_on_the_rule_reads_the_bids_owner_reference_and_the_confirmed_declarations(monkeypatch):
    monkeypatch.setenv("DECLARED_LINKS_ENABLED", "true")
    stated = _Db([("FROM guild_bids", [("ASIA", "41", None)])])
    w, y, kw = await dl.relation_inputs(stated, ORDER, POSTER, REMOTE, None)
    assert (w.home, w.owner_ref, y) == ("ASIA", ("asia", "41"), None) and kw["declared_links"] == set()
    rel = rp.relate(POSTER, w, payee=y, **kw)
    assert (rel.answer, rel.because) == ("unrelated", "unrelated:owners_differ")
    assert rel.basis()["worker_owner_stated"] is True and rel.basis()["worker_home"] == "ASIA" and "41" not in repr(rel.basis())

    linked = _Db([("FROM guild_bids", [("ASIA", "41", None)]), ("FROM declared_links", [("asia", "41")])])
    w, y, kw = await dl.relation_inputs(linked, ORDER, POSTER, REMOTE, None)
    assert kw["declared_links"] == {("asia", "41")}
    assert rp.relate(POSTER, w, payee=y, **kw).because == "same_developer:declared_link"
    live = [p for s, p in linked.sql if "FROM declared_links" in s]
    assert live and all(dl.LIVE_SQL in s for s, _p in linked.sql if "FROM declared_links" in s)

    async def peer_name(db, value):
        return "ASIA" if "asia" in str(value) else None
    monkeypatch.setattr("agentvault_registry.services.contract_xframe.resolve_peer_name", peer_name)
    silent = _Db([("FROM guild_bids", [(None, None, None)])])
    w, y, kw = await dl.relation_inputs(silent, ORDER, POSTER, REMOTE, None)
    assert (w.home, w.owner_ref) == ("ASIA", None)
    assert rp.relate(POSTER, w, payee=y, **kw).because == "not_stated:worker_homed_elsewhere", "never guessed"


async def test_a_treasury_paying_a_declared_firm_elsewhere_reads_same_organization(monkeypatch):
    monkeypatch.setenv("DECLARED_LINKS_ENABLED", "true")
    treasury = rp.Side(did="did:theprotocol:eu:treasury", known=True, developer_id=11, treasury_of="org-eu")
    payee = rp.Side(did="did:theprotocol:asia:treasury", known=False)
    db = _Db([("FROM guild_bids", [("ASIA", "41", "43")]), ("organization_id", [("asia", "org-asia")])])
    order = {**ORDER, "payee_org_id": "org-asia"}
    w, y, kw = await dl.relation_inputs(db, order, treasury, REMOTE, payee)
    assert y.owner_ref == ("asia", "43") and kw["payee_home"] == "asia" and kw["declared_firms"] == {("asia", "org-asia")}
    rel = rp.relate(treasury, w, payee=y, payee_org_id="org-asia", **kw)
    assert rel.because == "same_organization:treasury_pays_its_declared_firm", rel


def test_the_award_feeds_the_rule_from_the_order_and_its_bid():
    """related_party.of_order asks this part for the bid's owner reference and the declarations (nothing while off), and the award's
    recorder reads the two columns that lead to them."""
    src = inspect.getsource(rp.of_order)
    assert "relation_inputs(" in src and "**declared" in src
    rec = inspect.getsource(rp.record_on_order)
    assert "awarded_bid_id" in rec and "worker_home_registry" in rec


# --- the bid -----------------------------------------------------------------------------------------------------------------------------

from tests.test_twoagent_g3_guild_events import EU_SVID, OID, _Db as _G3Db, _Result, _order, g  # noqa: E402,F401  (the G3 harness)


def _fed_bid(**kw):
    from agentvault_registry.routers import guild
    return guild.FederatedBidIn(**{"bidder_did": "did:theprotocol:eu.test:worker", "home_registry_url": "https://eu.theprotocol.cloud",
                                   "price": 3.0, **kw})


async def test_a_federated_bid_stands_whatever_its_owner_reference_and_keeps_only_a_verified_one(g, monkeypatch):
    async def _load(db, oid):
        return _order()
    monkeypatch.setattr(g, "_load", _load)
    seen = []

    async def refused(db, peer, env, **kw):
        seen.append(kw)
        return None, "card_signature"

    async def taken(db, peer, env, **kw):
        return {"home": "eu", "developer_ref": "7"}, "taken"
    monkeypatch.setenv("DECLARED_LINKS_ENABLED", "true")
    monkeypatch.setattr(dl, "take_owner_reference", refused)
    db = _G3Db([("INSERT INTO guild_bids", _Result([(12, 1)]))])
    out = await g.place_bid_federated(OID, _fed_bid(owner_reference={"payload": {}, "signature": {}}), db=db, peer_spiffe_id=EU_SVID)
    assert out["bid_id"] == 12 and out["owner_reference"] == "card_signature" and not db.wrote("owner_ref_home"), out
    assert seen == [{"bidder_did": "did:theprotocol:eu.test:worker", "order_id": OID, "payee_did": None}]

    monkeypatch.setattr(dl, "take_owner_reference", taken)
    db = _G3Db([("INSERT INTO guild_bids", _Result([(13, 1)]))])
    out = await g.place_bid_federated(OID, _fed_bid(owner_reference={"payload": {}, "signature": {}}), db=db, peer_spiffe_id=EU_SVID)
    assert out["owner_reference"] == "taken" and db.wrote("UPDATE guild_bids SET owner_ref_home"), db.sql

    monkeypatch.delenv("DECLARED_LINKS_ENABLED")                      # off: never read, never kept, and the answer is as before
    monkeypatch.setattr(dl, "take_owner_reference", refused)
    seen.clear()
    db = _G3Db([("INSERT INTO guild_bids", _Result([(14, 1)]))])
    out = await g.place_bid_federated(OID, _fed_bid(owner_reference={"payload": {}, "signature": {}}), db=db, peer_spiffe_id=EU_SVID)
    assert seen == [] and "owner_reference" not in out and not db.wrote("owner_ref"), out


async def test_the_bidders_home_attaches_its_owner_reference_only_where_the_switch_is_on(monkeypatch):
    from agentvault_registry.routers import guild
    sent = []

    class _Client:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, headers=None):
            return types.SimpleNamespace(status_code=404, json=lambda: {}, text="")

        async def post(self, url, json=None, headers=None):
            sent.append(json)
            return types.SimpleNamespace(status_code=200, json=lambda: {"ok": True}, text="")

    async def peer_url(db, url, route=None):
        return PeerAddress("https://asia.example", {"name": "asia", "peer_type": "frame"})

    async def reputation(db, did):
        return 0.5
    calls = []

    async def for_bid(db, agent, **kw):
        calls.append(kw)
        return {"payload": {"purpose": "guild_owner_reference"}, "signature": SIG}
    monkeypatch.setenv("GUILD_ENABLED", "true")
    monkeypatch.setattr(guild.httpx, "AsyncClient", _Client)
    monkeypatch.setattr(guild.peer_reader, "client", lambda site, *, cls, mode, page=None, items=None, **cfg: _Client(**cfg))
    monkeypatch.setattr(guild, "_resolve_peer_url", peer_url)
    monkeypatch.setattr(guild, "_fed_client_config", lambda url: ({}, {}))
    monkeypatch.setattr(guild, "_agent_reputation", reputation)
    monkeypatch.setattr(dl, "owner_reference_for_bid", for_bid)
    body = guild.GuildCrossRegistryProxyIn(target_registry_url="https://asia.example", order_id="gwo_far", action="bid", price=3.0)
    me = _agent("did:theprotocol:eu:me", 11)
    monkeypatch.setenv("DECLARED_LINKS_ENABLED", "true")
    await guild.guild_cross_registry_proxy(body, agent=me, db=_Db())
    assert sent[-1]["owner_reference"]["payload"]["purpose"] == "guild_owner_reference"
    assert calls == [{"order_id": "gwo_far", "target_registry_url": "https://asia.example", "payee_did": None}]
    monkeypatch.delenv("DECLARED_LINKS_ENABLED")
    sent.clear()
    calls.clear()
    await guild.guild_cross_registry_proxy(body, agent=me, db=_Db())
    assert "owner_reference" not in sent[-1] and calls == [], sent


# --- the card ----------------------------------------------------------------------------------------------------------------------------

def test_the_cards_block_is_a_home_extension_stated_where_a_card_is_served():
    from agentvault_registry.services import home_extensions as he
    assert dl.EXTENSION_URI in he.HOME_EXTENSION_URIS
    owner = {"name": "x", "extensions": [{"uri": dl.EXTENSION_URI, "params": {"links": [{"home": "ASIA", "developer_ref": "1"}]}}]}
    assert he.strip_home_extensions(owner)["extensions"] == [], "an owner never writes it"
    state = {"links": [{"home": "ASIA", "developer_ref": "41"}], "firms": [{"home": "ASIA", "org_id": "org-asia"}]}
    card = dl.inject_extension({"name": "x", "extensions": [{"uri": "urn:own"}]}, state)
    (block,) = [e for e in card["extensions"] if e.get("uri") == dl.EXTENSION_URI]
    assert block["params"] == {"version": 1, **state} and card["extensions"][0] == {"uri": "urn:own"}
    assert dl.inject_extension({"name": "x"}, None) == {"name": "x"}, "nothing to state: the card is untouched"
    assert dl.inject_extension({"name": "x", "extensions": [block]}, None) == {"name": "x", "extensions": []}, "a stale block goes"
    from agentvault_registry.routers import agent_discovery, federation_sync
    assert "_dl.inject_extension(" in inspect.getsource(he._derived)
    assert "_dl.card_state(" in inspect.getsource(he.derive_for_read) and "_dl.card_states(" in inspect.getsource(he.derive_for_read_batch)
    fs = inspect.getsource(federation_sync)
    assert "_dl.card_states(" in fs and "_dl.inject_extension(" in fs
    assert "_dl.inject_extension(" in inspect.getsource(agent_discovery)


# --- what it must never do -----------------------------------------------------------------------------------------------------------

def test_nothing_here_moves_a_unit_refuses_work_or_changes_an_orders_status():
    import ast
    import re
    tree = ast.parse(inspect.getsource(dl))
    modules = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
              {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | \
              {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and not n.module for a in n.names}   # from . import x
    money = re.compile(r"(^|[._])(teg|escrow|guild_escrow|transfer|settle|settlement|payout|treasury|org_treasury)([._]|$)")
    assert "exchange_passport" in modules and "code_passport" in modules, modules          # the control: the modules it does import
    assert not [m for m in modules if money.search(m.lower())], modules
    sql = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and "UPDATE" in n.value]
    assert sql and not [q for q in sql if "status" in q], sql
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.Raise) and "HTTPException" in ast.dump(n)], "it answers; it never refuses a rail"


# V0688 88-WA: this test drives a door with an identity no peer row stands for (or with a stand-in database); the home rule has its own tests
# (test_agent_home_88wa.py, test_agent_home_88wa_db.py, test_agent_home_routes_88wa.py), so here it only counts.
import pytest as _pytest_88wa  # noqa: E402


@_pytest_88wa.fixture(autouse=True)
def _home_rule_in_shadow_88wa(monkeypatch):
    monkeypatch.setenv("AGENT_HOME_MODE", "shadow")
