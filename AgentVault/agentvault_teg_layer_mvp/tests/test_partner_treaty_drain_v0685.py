"""V0685 85-B3: a frame of a partner root whose treaty with this frame drains, and the stop its registry places.

The registry's answer lists the frames whose treaty drains (`draining`). On this TEG:
  - the list counts only from a live read: the kept copy never carries it, a list of the wrong shape changes nothing;
  - under the licence copy's enforce a draining frame passes the refused list only while TEG_FX_PARTNERS names it and the
    live list naming it is fresh (so its replays reach the FX move); a stale, missing or unread list refuses it (a list
    never read refuses however young the clock), and the check fails closed, naming why;
  - it starts no move and reads nothing (the FX routes' active check says the treaty drains), and it stays fenced to
    the two FX routes without the env naming it;
  - the stop list (core/partner_stop) holds a partner root's frame for at least the time every worker needs to read the
    registry again and for one minute to one hour whatever it is asked, keeps the later of two ends, drops ended
    entries, and refuses when it cannot be read;
  - the stop route (POST /api/v1/admin/licence/partner-stop) takes 1 to 64 trust domains and 60 to 3600 seconds, keeps
    them, reads the registry again at once and moves no unit (core/ledger_gate classifies it).
RED on c0c9e1d3c: the licence copy has no draining list (a draining frame's replay is refused under enforce), and there
is no stop list and no stop route.
"""
from __future__ import annotations

import json
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from teg_core_service.core import licence_gate as lg
from teg_core_service.core import partner_fence as pf

try:
    from teg_core_service.core import partner_stop as ps
except ImportError:   # RED on the tip before this change: there is no such module
    ps = None

OWN, PEER, PARTNER, OTHER = ("sandbox-a.theprotocol.cloud", "sandbox-b.theprotocol.cloud", "partner-x.example",
                             "partner-y.example")
PARTNER_REG = f"spiffe://{PARTNER}/service/registry"
OTHER_REG = f"spiffe://{OTHER}/service/registry"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", OWN)
    monkeypatch.setenv("TEG_OWN_SPIFFE_ID", f"spiffe://{OWN}/service/teg-layer")
    monkeypatch.setenv("TEG_FX_PEERS", f"{PEER}=100,{PARTNER}=50,{OTHER}=50")
    monkeypatch.setenv("TEG_FX_PARTNERS", PARTNER)
    for name in ("TEG_FEDERATION_LICENCE_MODE", "TEG_PARTNER_LIST_MAX_AGE_SECONDS", "TEG_LICENCE_REFRESH_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    saved = dict(lg._STATE)
    lg._STATE.update(mode="off", local="", refused=frozenset(), verdicts={}, loaded_at=0.0, last_error="",
                     partner=frozenset(), partner_read_at=0.0, binding=frozenset(), draining=frozenset())
    lg._WARNED.clear()
    yield
    lg._STATE.clear()
    lg._STATE.update(saved)
    lg._WARNED.clear()


def _payload(draining=(PARTNER,), partner=(), refused=(PARTNER,)):
    return {"mode": "enforce", "local_trust_domain": OWN, "refused": list(refused), "partner": list(partner),
            "draining": list(draining), "verdicts": {td: "draining" for td in draining}}


def _kept_db(kept):
    class _Q:
        def filter(self, *a):
            return self

        def scalar(self):
            return kept

    class _Db:
        def query(self, *a):
            return _Q()

        def close(self):
            pass

    return lambda: (lambda: _Db())


# ------------------------------------------------------------------------------------------------ the draining list
@pytest.mark.asyncio
async def test_the_draining_list_counts_only_from_a_live_read(monkeypatch):
    async def live():
        return _payload()

    assert await lg.refresh_once(fetch=live, now=lambda: 100.0) is True
    assert lg._STATE["draining"] == frozenset({PARTNER}) and lg.status()["draining"] == [PARTNER]
    kept = lg._content()
    assert "draining" not in kept, "the kept copy carries the draining list"
    assert PARTNER in kept["refused"], "the kept copy lost the refused entry that holds the frame"
    # a kept copy that names one anyway (written by hand, or by a TEG before this change) lists none
    lg._STATE.update(draining=frozenset(), loaded_at=0.0, partner_read_at=0.0)
    monkeypatch.setattr(lg, "_session_factory", _kept_db(json.dumps({**_payload(), "saved_at": "2026-12-12T00:00:00+00:00"})))
    assert lg.load_stored_verdicts(now=lambda: 10.0) is True
    assert lg._STATE["draining"] == frozenset() and PARTNER in lg._STATE["refused"]


def test_a_draining_list_of_the_wrong_shape_changes_nothing():
    assert lg.apply_payload(_payload(), now=5.0) is True
    assert lg.apply_payload({**_payload(), "draining": PARTNER}, now=6.0) is False
    assert lg._STATE["loaded_at"] == 5.0 and lg._STATE["draining"] == frozenset({PARTNER})
    assert "draining" in lg._STATE["last_error"]
    # the control: an answer without the list (a registry before this change) lists no draining frame
    assert lg.apply_payload({k: v for k, v in _payload().items() if k != "draining"}, now=7.0) is True
    assert lg._STATE["draining"] == frozenset()


def test_a_draining_frame_passes_the_refused_list_only_named_and_on_a_fresh_live_list(monkeypatch):
    monkeypatch.setenv("TEG_FEDERATION_LICENCE_MODE", "enforce")
    t = time.monotonic()
    assert lg.apply_payload(_payload(draining=(PARTNER, OTHER), refused=(PARTNER, OTHER)), now=t)
    lg._STATE["partner_read_at"] = t
    assert lg.refusal(PARTNER_REG) is None
    assert lg.refusal(OTHER_REG), "a draining frame TEG_FX_PARTNERS does not name crossed"
    lg._STATE["partner_read_at"] = t - 10_000
    assert lg.refusal(PARTNER_REG), "a stale draining list let a frame cross"
    lg._STATE["partner_read_at"] = 0.0
    assert lg.refusal(PARTNER_REG), "a kept copy (no live read) let a draining frame cross"
    assert lg.draining_list_refusal(PARTNER_REG, now=lambda: 5.0), "lists never read let a frame cross on a young clock"
    lg._STATE.update(partner_read_at=t, draining=frozenset())
    assert lg.refusal(PARTNER_REG), "a refused frame the live list does not name as draining crossed"
    # the control: a refused trust domain that is no partner stays refused, a passing one crosses
    lg._STATE.update(draining=frozenset({PARTNER}), refused=frozenset({PARTNER, PEER}))
    assert lg.refusal(f"spiffe://{PEER}/service/registry")
    lg._STATE["refused"] = frozenset({PARTNER})
    assert lg.refusal(f"spiffe://{PEER}/service/registry") is None


def test_a_draining_frame_starts_no_move_and_reads_nothing():
    t = time.monotonic()
    assert lg.apply_payload(_payload(), now=t)
    lg._STATE["partner_read_at"] = t
    why = pf.active_refusal(PARTNER_REG)
    assert why and "draining" in why and "still answered" in why, why
    assert pf.draining_refusal(PARTNER_REG) is None
    # once the registry lists it active again (a new treaty), it moves as an active partner
    lg._STATE.update(partner=frozenset({PARTNER}), draining=frozenset())
    assert pf.active_refusal(PARTNER_REG) is None
    assert pf.draining_refusal(PARTNER_REG)


def test_the_draining_check_fails_closed(monkeypatch):
    t = time.monotonic()
    assert lg.apply_payload(_payload(), now=t)
    lg._STATE["partner_read_at"] = t
    for odd in (None, "", "spiffe://", 42):
        assert lg.draining_list_refusal(odd), odd
        assert pf.draining_refusal(odd), odd
    for odd in (None, "", "spiffe://", "spiffe:///service/registry"):
        assert "names no trust domain" in lg.draining_list_refusal(odd), odd
    lg._STATE["draining"] = None   # an impossible state: the check refuses, it does not raise
    assert "could not be read" in lg.draining_list_refusal(PARTNER_REG)
    assert pf.draining_refusal(PARTNER_REG)

    def unreadable():
        raise RuntimeError("the env could not be read")
    monkeypatch.setattr(pf, "static_domains", unreadable)
    why = pf.draining_refusal(PARTNER_REG)
    assert why and "could not be checked" in why and "RuntimeError" in why, why


def test_a_draining_frame_is_fenced_without_the_env(monkeypatch):
    monkeypatch.delenv("TEG_FX_PARTNERS")
    for state in ({"draining": frozenset({OTHER})}, {"verdicts": {OTHER: "draining"}}):
        lg._STATE.update(draining=frozenset(), verdicts={})
        lg._STATE.update(state)
        assert pf.domains() == frozenset({OTHER}) and pf.static_domains() == frozenset(), state
        assert pf.route_refusal(OTHER_REG, "GET", "/api/v1/admin/treasury/info"), state
        assert pf.route_refusal(OTHER_REG, "POST", "/api/v1/admin/fx/move") is None, state
    lg._STATE.update(draining=frozenset({OWN}), verdicts={OWN: "draining"})
    assert pf.domains() == frozenset(), "this frame's own trust domain was fenced"


# ------------------------------------------------------------------------------------------------ the stop list
def _stop_module():
    assert ps is not None, "there is no core/partner_stop"
    return ps


@pytest.fixture
def stop_db():
    from teg_core_service.database.models import SystemConfig
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SystemConfig.__table__.create(engine)
    maker = sessionmaker(bind=engine, autoflush=False)
    db = maker()
    yield db
    db.close()
    engine.dispose()


def test_the_floor_outlasts_every_workers_copy(monkeypatch):
    m = _stop_module()
    assert m.floor_seconds() == 240   # the list's max age (180) and one refresh (60)
    monkeypatch.setenv("TEG_LICENCE_REFRESH_SECONDS", "300")
    assert m.floor_seconds() == 900   # the max age is at least two refreshes: 600 + 300
    monkeypatch.setenv("TEG_PARTNER_LIST_MAX_AGE_SECONDS", "100000")
    assert m.floor_seconds() == m.STOP_SECONDS_MAX


def test_a_stop_holds_at_least_the_floor_keeps_the_later_end_and_drops_ended_entries(stop_db):
    m = _stop_module()
    assert m.stop(stop_db, [PARTNER.upper()], 60, now=lambda: 1000.0) == {PARTNER: 1240.0}
    assert m.stop(stop_db, [PARTNER], 3600, now=lambda: 1000.0) == {PARTNER: 4600.0}
    assert m.stop(stop_db, [f"spiffe://{PARTNER}/"], 60, now=lambda: 1100.0) == {PARTNER: 4600.0}, \
        "a shorter stop shortened a longer one"
    assert m.stop(stop_db, [OTHER], 600, now=lambda: 2000.0) == {PARTNER: 4600.0, OTHER: 2600.0}
    assert m.stop(stop_db, [PEER], 600, now=lambda: 5000.0) == {PEER: 5600.0}, "an ended entry was kept"
    why = m.refusal(stop_db, PEER, now=lambda: 5599.0)
    assert why and "until" in why and "still answered" in why, why
    assert m.refusal(stop_db, PEER, now=lambda: 5601.0) is None
    assert m.refusal(stop_db, PARTNER, now=lambda: 5001.0) is None
    assert m.refusal(stop_db, "", now=lambda: 5001.0) is None


def test_a_stop_holds_one_minute_to_one_hour_whatever_it_is_asked(stop_db, monkeypatch):
    m = _stop_module()
    assert m.stop(stop_db, [PARTNER], 100_000, now=lambda: 1000.0) == {PARTNER: 4600.0}, "a stop held past an hour"
    monkeypatch.setenv("TEG_LICENCE_REFRESH_SECONDS", "5")
    monkeypatch.setenv("TEG_PARTNER_LIST_MAX_AGE_SECONDS", "10")
    assert m.floor_seconds() == 15   # the list's max age (10) and one refresh (5)
    assert m.stop(stop_db, [OTHER], 1, now=lambda: 1000.0) == {PARTNER: 4600.0, OTHER: 1060.0}, \
        "a stop held under a minute"


@pytest.mark.parametrize("value", ["not json", "[1, 2]", '"a string"'])
def test_a_stop_list_that_cannot_be_read_refuses(stop_db, value):
    m = _stop_module()
    from teg_core_service.database.models import SystemConfig
    stop_db.add(SystemConfig(key=m.STORE_KEY, value=value))
    stop_db.commit()
    why = m.refusal(stop_db, PARTNER, now=lambda: 1.0)
    assert why and "could not be read" in why, why


def test_the_stop_names_only_trust_domains():
    m = _stop_module()
    assert m.valid_domains([PARTNER, f"spiffe://{OTHER}/", PARTNER.upper()]) is None
    assert m.valid_domains([])
    assert m.valid_domains([f"p{i}.example" for i in range(m.MAX_DOMAINS + 1)])
    for bad in ("not a domain!", "a..b.example", "-x.example", "partner-x.example/path"):
        assert m.valid_domains([bad]), bad


# ------------------------------------------------------------------------------------------------ the stop route
@pytest.fixture
def route(monkeypatch, stop_db):
    from teg_core_service.api.v1 import endpoints_licence as el
    from teg_core_service.core.security import verify_admin_token
    from teg_core_service.database.db_session import get_db
    calls = []

    async def refresh(**kw):
        calls.append("refresh")
        return False   # the registry is not reached here: the live copy held stays
    monkeypatch.setattr(lg, "refresh_and_keep", refresh)
    app = FastAPI()
    app.include_router(el.router, prefix="/api/v1/admin")
    app.dependency_overrides[get_db] = lambda: stop_db
    app.dependency_overrides[verify_admin_token] = lambda: True
    return TestClient(app, raise_server_exceptions=False), calls


def test_the_route_keeps_the_stop_and_reads_the_registry_again(route):
    client, calls = route
    lg._STATE.update(draining=frozenset({PARTNER}))
    r = client.post("/api/v1/admin/licence/partner-stop", json={"trust_domains": [PARTNER.upper()], "seconds": 60})
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body["stopped"]) == {PARTNER} and body["stopped"][PARTNER] >= int(time.time()) + 230, body
    assert body["refreshed"] is False and body["draining"] == [PARTNER] and calls == ["refresh"]


@pytest.mark.parametrize("payload", [{"trust_domains": []}, {"trust_domains": ["not a domain!"]},
                                     {"trust_domains": [PARTNER], "seconds": 59},
                                     {"trust_domains": [PARTNER], "seconds": 3601},
                                     {"trust_domains": [f"p{i}.example" for i in range(65)]}, {}])
def test_the_route_refuses_anything_but_trust_domains_and_a_span(route, payload):
    client, calls = route
    r = client.post("/api/v1/admin/licence/partner-stop", json=payload)
    assert r.status_code == 422, r.text
    assert calls == []


def test_the_route_moves_no_unit_and_is_no_peer_route():
    from teg_core_service.core import internal_auth as ia
    from teg_core_service.core import ledger_gate
    assert ("POST", "/api/v1/admin/licence/partner-stop") in ledger_gate.NO_VALUE
    peer_routes = ia._PEER_ADMIN_ROUTES_DEFAULT
    assert "partner-stop" not in peer_routes and "fx/peers" not in peer_routes
