"""V0680 79-RB (order gwo_ef18aa8836a52b08fa0a1c18; DESIGN_2026-11-29_MORE_REGULATED_ACTS.md release 1 with the lead's picks), on a REAL
PostgreSQL through the REAL gates (services/regulated_transfers over services/jurisdiction and services/regulatory_auth): `fx.conversion` and
`transfer.cross_registry`, and the `fx` and `cross_transfer` features where the money moves.

The design's section 3, at each rail's gate (every rail calls exactly one of these, before money moves; test_regulated_transfers_sites_v0680
pins the call sites): with nothing declared, each gate is run three times (JURISDICTION_MODE off; shadow with nothing declared; enforce with
only the existing acts declared) and changes nothing: no refusal, no REGAUTH decision, no jurisdiction decision a rail did not count before,
and the commitment check never even asks how the payment would route. The control in the same file: each act declared in enforce with
nothing covering it parks (409), a recorded authorization or a live certificate naming it lets it through, and the two features deny where
the money moves (section 6). No money moves in any of these tests (each gate refuses before a leg is sent), so the supply delta is untouched.

RED before: the two acts are not in REG_ACTIONS and the module does not exist. Skipped unless ORGS_TEST_DB names a database it may WIPE.
"""
from __future__ import annotations

import datetime as dt
import os
from types import SimpleNamespace

import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import jurisdiction, regulated_transfers as rt, regulatory_auth as ra  # noqa: E402
from tests.test_regauth_certificate_cover_v0671_db import REGULATOR, declare, hold, mk  # noqa: F401,E402  (71-RG3's harness)

pytestmark = pytest.mark.asyncio
PAYEE = "did:theprotocol:far:payee-0001"
SENDER = "did:theprotocol:here:sender-0001"


def doc(acts=(), *, features=None, limits=None, mode="enforce"):
    d = {"name": "test", "version": 1}
    if acts:
        d["requires_authorization"] = {a: {"authority": "A", "mode": mode, "authority_frame": REGULATOR} for a in acts}
    if features:
        d["features"] = features
    if limits:
        d["limits"] = limits
    return d


@pytest.fixture
def seen(monkeypatch):
    """Every decision either gate records: REGAUTH's counter and the jurisdiction counter."""
    out = {"regauth": [], "juris": []}
    monkeypatch.setattr(ra, "_count", lambda action, decision, mode: out["regauth"].append((action, decision, mode)))

    class _Juris:
        def labels(self, **kw):
            out["juris"].append((kw["feature"], kw["decision"], kw["mode"]))
            return SimpleNamespace(inc=lambda: None)
    monkeypatch.setattr(jurisdiction, "_DECISIONS", _Juris())
    return out


@pytest.fixture
def route(monkeypatch):
    """How derive_route answers at a commitment (patched where check_commitment imports it); `asked` counts the calls."""
    from agentvault_registry.services import smart_transfer
    state = {"method": "2pc", "asked": 0}

    async def _derive(db, **kw):
        state["asked"] += 1
        return SimpleNamespace(method=state["method"])
    monkeypatch.setattr(smart_transfer, "derive_route", _derive)
    return state


def _mode(monkeypatch, m):
    from agentvault_registry.config import settings
    monkeypatch.setattr(settings, "JURISDICTION_MODE", m, raising=False)
    jurisdiction.clear_cache()


def _request(settles=False):
    return SimpleNamespace(state=SimpleNamespace(regauth_settles=settles))


async def _run(mk, gate):
    async with mk() as db:
        if gate == "fx":
            await rt.check_fx(db, actor="test")
        elif gate == "fx_dispatch":
            await rt.check_fx_dispatch(db, _request(), actor="test")
        elif gate == "commitment":
            await rt.check_commitment(db, sender_did=SENDER, payee_did=PAYEE, amount="5", actor="test")
        elif gate == "cross_registry":
            await rt.check_cross_registry(db, amount="5", actor="test")


async def _refusal(mk, gate):
    try:
        await _run(mk, gate)
    except HTTPException as e:
        return e.status_code
    return None


# ---- inert until declared (section 3) ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("gate", ["fx", "fx_dispatch", "commitment", "cross_registry"])
@pytest.mark.parametrize("run", ["off", "shadow_nothing_declared", "enforce_existing_acts_only"])
async def test_every_gate_changes_nothing_until_a_registry_declares_it(mk, monkeypatch, seen, route, gate, run):
    _mode(monkeypatch, {"off": "off", "shadow_nothing_declared": "shadow", "enforce_existing_acts_only": "enforce"}[run])
    if run == "enforce_existing_acts_only":
        await declare(mk, doc(("fiat.lane", "exchange.listing")))
    assert await _refusal(mk, gate) is None
    assert seen["regauth"] == [], "no REGAUTH decision for an act nobody declared"
    assert route["asked"] == 0, "the commitment check never asks how the payment routes while nothing is declared"
    if gate == "cross_registry" and run != "off":
        # the route read the cross_transfer feature before V0680 too: the same one decision, counted as before
        assert seen["juris"] == [("cross_transfer", "ALLOW", "shadow" if run.startswith("shadow") else "enforce")]
    else:
        assert seen["juris"] == [], "no jurisdiction decision where none was counted before"


# ---- the control: each act declared parks, and is covered ----------------------------------------------------------------------------

@pytest.mark.parametrize("act, gates", [("fx.conversion", ("fx", "fx_dispatch")), ("transfer.cross_registry", ("cross_registry", "commitment"))])
async def test_each_act_declared_in_enforce_parks_until_covered(mk, monkeypatch, seen, route, act, gates):
    _mode(monkeypatch, "shadow")                       # as on EU and ASIA: only an entry in enforce parks
    await declare(mk, doc((act,)))
    for g in gates:
        assert await _refusal(mk, g) == 409, g
    await hold(mk, actions=(act,))                     # a live certificate from the entry's authority_frame naming the act
    for g in gates:
        assert await _refusal(mk, g) is None, g
    assert ("ALLOW_CERTIFICATE" in {d for _a, d, _m in seen["regauth"]})


async def test_a_recorded_authorization_covers_a_declared_act(mk, monkeypatch, route):
    _mode(monkeypatch, "shadow")
    await declare(mk, doc(("transfer.cross_registry",)))
    assert await _refusal(mk, "cross_registry") == 409
    now = dt.datetime.now(dt.timezone.utc)
    async with mk() as db:
        db.add(models.Developer(id=7, name="admin", email="admin@frame.test", hashed_password="x", is_verified=True))
        await db.flush()
        db.add(models.RegulatoryAuthorization(action="transfer.cross_registry", authority="A", jurisdiction="DE", reference_id="REF-1",
                                              status="active", valid_from=now - dt.timedelta(days=1), recorded_by_dev_id=7))
        await db.commit()
    assert await _refusal(mk, "cross_registry") is None


async def test_a_settlement_of_an_earlier_commitment_is_not_checked_again_at_the_fx_dispatch(mk, monkeypatch, route):
    _mode(monkeypatch, "enforce")
    await declare(mk, doc(("fx.conversion",)))
    async with mk() as db:
        with pytest.raises(HTTPException) as e:
            await rt.check_fx_dispatch(db, _request(settles=False), actor="test")
        assert e.value.status_code == 409
        await rt.check_fx_dispatch(db, _request(settles=True), actor="test")        # the route found this registry's own marker


# ---- where the commitment routes ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("method, refused", [("local", None), ("2pc", 409), ("async", 409), ("fx", 409), ("refused", 409)])
async def test_the_commitment_reads_the_cross_registry_act_for_a_payee_elsewhere(mk, monkeypatch, route, method, refused):
    _mode(monkeypatch, "shadow")
    await declare(mk, doc(("transfer.cross_registry",)))
    route["method"] = method
    assert await _refusal(mk, "commitment") == refused
    assert route["asked"] == 1


@pytest.mark.parametrize("method, refused", [("2pc", None), ("async", None), ("fx", 409), ("refused", 409)])
async def test_the_commitment_reads_the_fx_act_for_a_payee_in_another_unit_or_one_it_cannot_tell(mk, monkeypatch, route, method, refused):
    _mode(monkeypatch, "shadow")
    await declare(mk, doc(("fx.conversion",)))
    route["method"] = method
    assert await _refusal(mk, "commitment") == refused


async def test_a_route_that_cannot_be_told_is_checked_as_the_strictest(mk, monkeypatch):
    from agentvault_registry.services import smart_transfer
    _mode(monkeypatch, "shadow")
    await declare(mk, doc(("fx.conversion",)))

    async def _broken(db, **kw):
        raise RuntimeError("no card")
    monkeypatch.setattr(smart_transfer, "derive_route", _broken)
    assert await _refusal(mk, "commitment") == 409


# ---- section 6: the two features where the money moves -------------------------------------------------------------------------------

async def test_a_profile_denying_fx_is_kept_at_the_fx_dispatch_not_only_at_the_quote(mk, monkeypatch, seen):
    _mode(monkeypatch, "enforce")
    await declare(mk, doc(features={"fx": False}))
    assert await _refusal(mk, "fx_dispatch") == 403                                     # red before: nothing read fx past the quote
    async with mk() as db:
        await rt.check_fx_dispatch(db, _request(settles=True), actor="test")            # a settlement is not refused after delivery
    assert ("fx", "DENY", "enforce") in seen["juris"]


async def test_a_cross_transfer_deny_and_its_limit_apply_at_the_commitment(mk, monkeypatch, route):
    _mode(monkeypatch, "enforce")
    await declare(mk, doc(features={"cross_transfer": False}))
    assert await _refusal(mk, "commitment") == 403
    route["method"] = "local"
    assert await _refusal(mk, "commitment") is None, "a payee on this registry is no cross-registry transfer"
    route["method"] = "2pc"
    await declare(mk, doc(limits={"max_transfer_amount": 3}))
    assert await _refusal(mk, "commitment") == 403                                      # 5 is above the limit of 3


def test_both_acts_are_in_the_closed_vocabulary_at_registry_scope():
    assert {"fx.conversion", "transfer.cross_registry"} <= set(ra.REG_ACTIONS)
    assert ra.declared_scope("fx.conversion", {}) == ra.declared_scope("transfer.cross_registry", {}) == "registry"
    assert not ra.validate_requirements_block({"fx.conversion": {"authority": "A"}, "transfer.cross_registry": {"authority": "A"}})
    assert "fx.conversion" not in ra.DISPLAY_ONLY_ACTIONS and "transfer.cross_registry" not in ra.DISPLAY_ONLY_ACTIONS
