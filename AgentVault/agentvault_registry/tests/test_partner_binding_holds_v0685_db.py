"""V0685 85-B3X: the issuer binding is on here and on this frame's TEG before a partner root's frame's bundle enters a
trust file (a REAL Postgres).

  - the holds are kept in federation_partner_binding_holds, each trust domain once with its first time, in a session of
    their own; every worker reads them together with the partner roots opted in to;
  - the invitation rail's approve and finalize hold the binding (services/partner_binding.ensure) before they import the
    bundle of a frame of a partner root, and import nothing when it cannot be shown on (409 with Retry-After when it is
    only a matter of time, 503 otherwise); a peer this network has not verified holds each partner root its list names;
    a frame of this network holds nothing (the control);
  - the host script's route (POST /api/v1/admin/federation/partners/binding) refuses, before anything is held or
    imported, a card that names another trust domain, a card of a frame of a partner root whose certificate does not
    name that trust domain, and a trust domain a row here holds for another peer; for the same peer, or a new one, it
    holds what the rail would and answers what it held;
  - migration 0320 creates the table twice without harm and its downgrade keeps it.

RED on f27432be1: there are no holds, the rail imports a partner's bundle with no binding on, and there is no route."""
from __future__ import annotations

import os
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.core import mtls_auth as ma  # noqa: E402
from agentvault_registry.services import federation_licence as fl  # noqa: E402
from tests.test_federation_partner_roots_v0685_db import (  # noqa: E402,F401  (genesis, mk and rail are fixtures)
    BFTD, BTD, CTD, GTD, STUB_PEM, _app, _call, _invitation, _item, _key, _list, _migration_runner, _rows,
    _treaty, genesis, mk, rail)

try:
    from agentvault_registry.services import partner_binding as pb
except ImportError:   # RED on the tip before this change: there is no such module
    pb = None

BINDING = "/api/v1/admin/federation/partners/binding"
ENDPOINT = f"https://{BFTD}:8443/.well-known/spiffe/bundle"


def _pb():
    assert pb is not None, "there is no services/partner_binding"
    return pb


# ------------------------------------------------------------------------------------------------ the holds
async def test_a_hold_is_kept_once_with_its_first_time_and_every_worker_reads_it_with_the_opt_ins(genesis, monkeypatch):
    g = genesis
    first = await _pb().keep_hold(BFTD.upper(), partner_root=BTD, site="approve", by=1, session_factory=g.mk)
    assert (first["trust_domain"], first["new"]) == (BFTD, True) and first["held_at"] > 0
    again = await _pb().keep_hold(BFTD, partner_root="other.example", site="script", by=None, session_factory=g.mk)
    assert (again["new"], again["held_at"]) == (False, first["held_at"]), "a second hold moved the first time"
    async with g.mk() as db:
        (row,) = (await db.execute(select(models.FederationPartnerBindingHold))).scalars().all()
        assert (row.trust_domain, row.partner_root, row.site, row.held_by) == (BFTD, BTD, "approve", 1)
        await fl.issue_partner(db, partner_genesis=g.broot, terms=g.terms, public_name="Genesis")
        await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash=fl.licence_hash(g.broot), by=1)
        await db.commit()

    @asynccontextmanager
    async def ctx():
        async with g.mk() as s:
            yield s
    monkeypatch.setattr("agentvault_registry.database.get_db_context", ctx)
    assert sorted(await ma._fetch_binding_holds()) == sorted([BFTD, BTD])
    # V0686 86-PJ: monkeypatch puts back the value a name had when IT first set it. This test used to arm the worker first and
    # set the names in a `finally` afterwards, so each was put back as the ARMED value, and every test that ran next in the
    # same worker met an armed binding holding two trust domains (tests/test_cert_chain_verification.py and
    # tests/test_registry_proxy_trust.py failed in the whole run and passed alone). The clean values are set before the arming.
    monkeypatch.setattr(ma, "_BINDING_ARMED", False)
    monkeypatch.setattr(ma, "_BINDING_HOLDS", frozenset())
    monkeypatch.setattr(ma, "_BINDING_READ_STARTED", 0.0)
    monkeypatch.setattr(ma, "_BINDING_LAST_TRY", 0.0)
    monkeypatch.setattr(ma, "_BINDING_LAST_ERROR", "")
    ma.arm_binding_holds()
    held = await ma.refresh_binding_holds(force=True)
    assert held == {BFTD, BTD} and ma.binding_on() is True


async def test_two_first_holds_at_once_both_return_the_one_time_kept(genesis):
    import asyncio
    a, b = await asyncio.gather(*(_pb().keep_hold(BFTD, partner_root=BTD, site=s, by=1, session_factory=genesis.mk)
                                  for s in ("approve", "finalize")))
    assert sorted([a["new"], b["new"]]) == [False, True] and a["held_at"] == b["held_at"]


# ------------------------------------------------------------------------------------------------ the rail
def _bframe_list(r):
    return _list(r.b, BTD, [_item(r.bframe)])[0]


async def test_the_approve_holds_the_binding_before_it_imports_a_partner_frames_bundle(rail):
    _pb()
    await _treaty(rail)
    inv_id, _ = await _invitation(rail, certificate=rail.bframe, root_list=_bframe_list(rail))
    r = await _call(rail.app, "POST", f"/api/v1/admin/federation/frame-invitations/{inv_id}/approve", json={})
    assert r.status_code == 200, r.text
    assert rail.calls.order == [("binding", [(BFTD, BTD)], "approve"), ("import", BFTD)], rail.calls.order
    assert r.json()["partner_binding"] == {"held": [BFTD], "waited": 0.0}
    assert r.json()["trust_view"]["listed"] is True


@pytest.mark.parametrize("retry_after,status", [(None, 503), (12, 409)])
async def test_the_approve_imports_nothing_while_the_binding_cannot_be_shown_on(rail, monkeypatch, retry_after, status):
    await _treaty(rail)

    async def not_yet(targets, *, site, by=None, wait_max=15.0, **_kw):
        rail.calls.order.append(("binding", sorted(targets), site))
        raise _pb().BindingNotReady("this frame's TEG does not read the holds with its binding on",
                                    retry_after=retry_after)
    monkeypatch.setattr(_pb(), "ensure", not_yet)
    inv_id, _ = await _invitation(rail, certificate=rail.bframe, root_list=_bframe_list(rail))
    r = await _call(rail.app, "POST", f"/api/v1/admin/federation/frame-invitations/{inv_id}/approve", json={})
    assert r.status_code == status, r.text
    assert "Nothing was imported" in r.text and rail.calls.imported == [] and await _rows(rail) == []
    assert (r.headers.get("retry-after") == "12") is (retry_after is not None)
    async with rail.mk() as db:
        assert (await db.get(models.FrameInvitation, inv_id)).status == "pending"


async def test_the_finalize_holds_the_binding_before_it_imports_and_imports_nothing_without_it(rail, monkeypatch):
    await _treaty(rail)
    inv_id, nonce = await _invitation(rail, sent=True)
    body = {"approver_trust_domain": BFTD, "approver_bundle_endpoint_url": ENDPOINT,
            "approver_federation_endpoint_url": f"https://{BFTD}:8443", "approver_name": "Partner Frame",
            "approver_bundle_pem": STUB_PEM, "nonce_echo": nonce, "approver_licence_certificate": rail.bframe,
            "approver_licence_chain": [rail.broot], "approver_licence_root_list": _bframe_list(rail)}

    async def not_yet(targets, *, site, by=None, wait_max=15.0, **_kw):
        raise _pb().BindingNotReady("the binding hold could not be kept here (OperationalError)")
    with monkeypatch.context() as m:
        m.setattr(_pb(), "ensure", not_yet)
        r = await _call(rail.app, "POST", f"/api/v1/federation/frame-invitations/{inv_id}/finalize", json=body)
    assert r.status_code == 503 and rail.calls.imported == [] and await _rows(rail) == [], r.text
    r = await _call(rail.app, "POST", f"/api/v1/federation/frame-invitations/{inv_id}/finalize", json=body)
    assert r.status_code == 200, r.text
    assert rail.calls.order == [("binding", [(BFTD, BTD)], "finalize"), ("import", BFTD)], rail.calls.order


async def test_a_peer_this_network_has_not_verified_holds_each_partner_root_before_its_bundle(rail, monkeypatch):
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "observe")
    await _treaty(rail)
    inv_id, _ = await _invitation(rail)            # no certificate at all
    async with rail.mk() as db:
        inv = await db.get(models.FrameInvitation, inv_id)
        inv.initiator_trust_domain = CTD
        inv.initiator_bundle_endpoint_url = f"https://{CTD}:8443/.well-known/spiffe/bundle"
        inv.initiator_federation_endpoint_url = f"https://{CTD}:8443"
        await db.commit()
    r = await _call(rail.app, "POST", f"/api/v1/admin/federation/frame-invitations/{inv_id}/approve", json={})
    assert r.status_code == 200, r.text
    assert rail.calls.order == [("binding", [(BTD, BTD)], "approve"), ("import", CTD)], rail.calls.order


async def test_control_a_frame_of_this_network_holds_nothing(rail, monkeypatch):
    await _treaty(rail)
    inv_id, _ = await _invitation(rail)
    async with rail.mk() as db:
        inv = await db.get(models.FrameInvitation, inv_id)
        inv.initiator_trust_domain = CTD
        inv.initiator_bundle_endpoint_url = f"https://{CTD}:8443/.well-known/spiffe/bundle"
        inv.initiator_federation_endpoint_url = f"https://{CTD}:8443"
        inv.initiator_licence_key = _key().jwk     # the key this network's licence for it names
        await db.commit()
    r = await _call(rail.app, "POST", f"/api/v1/admin/federation/frame-invitations/{inv_id}/approve",
                    json={"network_licence_plan": "research"})
    assert r.status_code == 200, r.text
    assert rail.calls.order == [("import", CTD)], rail.calls.order
    assert r.json()["partner_binding"] is None


# ------------------------------------------------------------------------------------------------ the script's route
@pytest.fixture
async def route(rail, monkeypatch):
    from agentvault_registry.routers import federation_licence as fr
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", GTD)
    return SimpleNamespace(**{**vars(rail), "app": _app(rail.mk, fr)})


def _partner_card(r, td=BFTD, *, cert=None, fed=None):
    return {"identity": {"registry_name": "Partner Frame", "trust_domain": td,
                         "federation_base_url": fed or f"https://{td}:8443"},
            "federation": {"spire_bundle_endpoint": f"https://{td}:8443/.well-known/spiffe/bundle",
                           "licence": {"state": "licensed", "network": BTD, "certificate": cert or r.bframe,
                                       "chain": [r.broot]}}}


async def _ask(r, card, *, td=BFTD, endpoint=ENDPOINT, wait=15.0):
    return await _call(r.app, "POST", BINDING, json={"trust_domain": td, "card": card, "bundle_endpoint": endpoint,
                                                     "wait": wait})


async def test_the_route_holds_the_binding_for_a_partner_frame_and_answers_what_it_held(route):
    _pb()
    await _treaty(route)
    jws, payload = _list(route.b, BTD, [_item(route.bframe)])
    async with route.mk() as db:                   # the partner root's own list, as this frame holds it
        assert (await fl.store_verified_list(db, issuer_td=BTD, jws=jws, payload=payload))[0] is True
        await db.commit()
    r = await _ask(route, _partner_card(route))
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["partner"], body["partner_root"], body["same_network"], body["held"]) == (True, BTD, False, [BFTD])
    assert body["verdict"]["state"] == fl.PARTNER and body["existing_row"] is None
    assert route.calls.order == [("binding", [(BFTD, BTD)], "script")]
    assert route.calls.imported == []


@pytest.mark.parametrize("case", ["card names another domain", "certificate names another domain", "own domain"])
async def test_the_route_refuses_a_card_that_does_not_name_the_trust_domain(route, case):
    await _treaty(route)
    td, card = {
        "card names another domain": (BFTD, _partner_card(route, "pframe-x.example.net")),
        "certificate names another domain": ("pframe-x.example.net", _partner_card(route, "pframe-x.example.net")),
        "own domain": (GTD, _partner_card(route, GTD)),
    }[case]
    r = await _ask(route, card, td=td)
    assert r.status_code == 409, r.text
    assert route.calls.order == [], route.calls.order
    async with route.mk() as db:
        assert (await db.execute(select(models.FederationPartnerBindingHold))).scalars().all() == []


async def test_the_route_refuses_a_trust_domain_a_row_here_holds_for_another_peer(route):
    await _treaty(route)
    async with route.mk() as db:
        db.add(models.PeerRegistry(owner_developer_id=1, name="Elsewhere", base_url="https://elsewhere.example.org:8443",
                                   admin_contact_email="ops@example.org", status="ACTIVE", discovery_auth_info={},
                                   peer_type=fl.PARTNER, trust_domain=BFTD,
                                   spiffe_bundle_endpoint_url="https://elsewhere.example.org:8443/bundle"))
        await db.commit()
    r = await _ask(route, _partner_card(route))
    assert r.status_code == 409 and "for another peer" in r.text and route.calls.order == [], r.text
    async with route.mk() as db:
        row = (await db.execute(select(models.PeerRegistry))).scalar_one()
        row.spiffe_bundle_endpoint_url = ENDPOINT + "/"   # the same peer, as recorded at its federation
        await db.commit()
    r = await _ask(route, _partner_card(route))
    assert r.status_code == 200, r.text
    assert r.json()["existing_row"]["peer_type"] == fl.PARTNER
    assert route.calls.order == [("binding", [(BFTD, BTD)], "script")]


async def test_the_route_takes_a_row_that_recorded_no_endpoint_as_the_same_peer_only_at_the_cards_address(route):
    await _treaty(route)
    async with route.mk() as db:
        db.add(models.PeerRegistry(owner_developer_id=1, name="Seen", base_url=f"https://{BFTD}:8443",
                                   admin_contact_email="ops@example.org", status="ACTIVE", discovery_auth_info={},
                                   peer_type="discovered", trust_domain=BFTD))
        await db.commit()
    r = await _ask(route, _partner_card(route, fed="https://somewhere-else.example.net:8443"))
    assert r.status_code == 409 and "the address" in r.text, r.text
    r = await _ask(route, _partner_card(route))
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("retry_after,status", [(None, 503), (20, 409)])
async def test_the_route_answers_a_binding_not_yet_on_and_holds_nothing_more(route, monkeypatch, retry_after, status):
    await _treaty(route)

    async def not_yet(targets, *, site, by=None, wait_max=15.0, **_kw):
        raise _pb().BindingNotReady("this frame's TEG was not reached", retry_after=retry_after)
    monkeypatch.setattr(_pb(), "ensure", not_yet)
    r = await _ask(route, _partner_card(route))
    assert r.status_code == status and "Import nothing" in r.text, r.text
    assert (r.headers.get("retry-after") == "20") is (retry_after is not None)


async def test_the_route_holds_each_partner_root_for_a_peer_this_network_has_not_verified(route):
    await _treaty(route)
    card = {"identity": {"registry_name": "Third", "trust_domain": CTD, "federation_base_url": f"https://{CTD}:8443"}}
    r = await _ask(route, card, td=CTD, endpoint=f"https://{CTD}:8443/bundle")
    assert r.status_code == 200, r.text
    assert (r.json()["partner"], r.json()["same_network"], r.json()["held"]) == (False, False, [BTD])
    assert route.calls.order == [("binding", [(BTD, BTD)], "script")]


async def test_control_without_partner_roots_the_route_holds_nothing(route):
    card = {"identity": {"registry_name": "Third", "trust_domain": CTD, "federation_base_url": f"https://{CTD}:8443"}}
    r = await _ask(route, card, td=CTD, endpoint=f"https://{CTD}:8443/bundle")
    assert r.status_code == 200, r.text
    assert r.json()["held"] == [] and route.calls.order == []


# ------------------------------------------------------------------------------------------------ the migration
async def test_migration_0320_creates_the_holds_twice_without_harm_and_its_downgrade_keeps_them(mk):
    import importlib.util
    import pathlib
    path = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0320_partner_binding_holds.py"
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert (mig.revision, mig.down_revision) == ("0320_partner_binding_holds", "0319_peer_partner_root")
    engine = create_async_engine(URL)
    try:
        async with engine.begin() as c:            # the schema of the image before this one
            await c.execute(text("DROP TABLE federation_partner_binding_holds"))
        for _ in range(2):
            async with engine.begin() as c:
                await c.run_sync(_migration_runner("0320_partner_binding_holds", "upgrade"))
        async with engine.begin() as c:
            await c.run_sync(_migration_runner("0320_partner_binding_holds", "downgrade"))   # keeps the table
        async with engine.connect() as c:
            cols = {r[0]: r[1] for r in (await c.execute(text(
                "SELECT column_name, data_type FROM information_schema.columns WHERE table_schema = 'public' "
                "AND table_name = 'federation_partner_binding_holds'"))).all()}
    finally:
        await engine.dispose()
    assert set(cols) == set(models.Base.metadata.tables["federation_partner_binding_holds"].columns.keys())
    assert (cols["trust_domain"], cols["held_at"]) == ("character varying", "timestamp with time zone")
    first = await _pb().keep_hold(BFTD, partner_root=BTD, site="approve", by=1, session_factory=mk)
    assert first["new"] is True and time.time() - first["held_at"] < 120

