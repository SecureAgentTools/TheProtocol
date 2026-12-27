"""89-LH: which mandate the gate takes, what signing and consenting accept and answer, on a real Postgres.

The newest signed, unexpired mandate that names the act is asked, and no older one when its limits refuse; an act nobody asks
is refused at signing; a consent comes about only through its confirmation and names an act its mandate covers; lowering it
answers what really changed; the public check says nothing about the rights of the human behind a mandate.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://..., its name starting with test_).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import uuid
from types import SimpleNamespace

import pytest

if not os.environ.get("FIRMS_TEST_DB"):
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402

from tests.test_spend_doors_v0669_db import AUTHOR, BUYER, world  # noqa: E402,F401

from agentvault_registry import models  # noqa: E402
from agentvault_registry.config import settings  # noqa: E402
from agentvault_registry.routers import liability as api  # noqa: E402
from agentvault_registry.services import liability as liab  # noqa: E402
from agentvault_registry.services import org_policy  # noqa: E402


def _table_of_migration_0167():
    """consent_previews is made by its migration and has no model; the confirm route reads it."""
    import importlib.util
    import pathlib

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    path = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0167_consent_previews.py"
    spec = importlib.util.spec_from_file_location("m0167", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def run(conn):
        with Operations.context(MigrationContext.configure(conn)):
            module.upgrade()
    return run


@pytest.fixture
async def previews(world):
    async with world() as s:
        await (await s.connection()).run_sync(_table_of_migration_0167())
        await s.commit()


@pytest.fixture
def reg(world, previews, monkeypatch):
    """The registry in enforce; the code of the authenticator, the notices and the audit rail answered here."""
    monkeypatch.setattr(settings, "LIABILITY_MODE", "enforce", raising=False)
    monkeypatch.setattr(settings, "LIABILITY_PRESENCE_THRESHOLD_AVT", 0.0, raising=False)

    async def org(db, did):
        return {}

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(org_policy, "get_org_settings", org)
    monkeypatch.setattr(api, "log_liability_action", nothing)
    monkeypatch.setattr(api, "_cue", nothing)
    monkeypatch.setattr(liab, "verify_totp_for_dev", lambda dev, code: True)
    return world


async def _dev(maker, i=1, **cols):
    async with maker() as s:
        await s.execute(text("UPDATE developers SET totp_secret = 'x' WHERE id = :i"), {"i": i})
        for col, value in cols.items():
            await s.execute(text(f"UPDATE developers SET {col} = :v WHERE id = :i"), {"v": value, "i": i})
        await s.commit()
        return await s.get(models.Developer, i)


async def _sign(maker, dev, agent=BUYER, **body):
    async with maker() as db:
        return await api.create_mandate(api.MandateCreateIn(agent_did=agent, totp_code="123456", **{"scope": ["a2a.pay"], **body}),
                                        dev=dev, db=db)


async def _row(maker, *, scope, limits=None, age_hours=0, expires_in_hours=None, agent=BUYER, dev=1, status="signed"):
    """A mandate written straight into the table, `age_hours` old."""
    mid = f"lm_{uuid.uuid4().hex}"
    now = dt.datetime.now(dt.timezone.utc)
    async with maker() as s:
        s.add(models.LiabilityMandate(
            id=mid, developer_id=dev, agent_did=agent, tier="T1", scope=scope, limits=limits, status=status, presence_method="totp",
            authority_snapshot={}, content_hash="0" * 64, issued_at=now - dt.timedelta(hours=age_hours),
            expires_at=None if expires_in_hours is None else now + dt.timedelta(hours=expires_in_hours)))
        await s.commit()
    return mid


async def _pay(maker, amount="5"):
    async with maker() as s:
        await liab.check_liability_gate(s, BUYER, "a2a.pay", amount=amount, currency="AVT", counterparty_did=AUTHOR,
                                        action_ref=f"pay:{uuid.uuid4().hex}")
        await s.commit()


async def _events(maker, mid):
    async with maker() as s:
        return [r[0] for r in (await s.execute(text(
            "SELECT event_type FROM liability_evidence WHERE mandate_id = :m ORDER BY seq"), {"m": mid})).all()]


# --- which mandate is asked ------------------------------------------------------------------------------------------------------

async def test_the_newest_mandate_that_names_the_act_is_the_one_asked(reg):
    older = await _row(reg, scope=["a2a.pay"], age_hours=3)
    newer = await _row(reg, scope=["contracts.engage"], age_hours=1)
    await _pay(reg)
    assert await _events(reg, older) == ["gate_pass"] and await _events(reg, newer) == []


async def test_a_tighter_mandate_binds_and_no_older_one_is_tried(reg):
    older = await _row(reg, scope=["a2a.pay"], age_hours=3)
    tight = await _row(reg, scope=["a2a.pay"], limits={"max_per_tx": "1"}, age_hours=1)
    with pytest.raises(HTTPException) as e:
        await _pay(reg)
    assert e.value.status_code == 403 and "over_mandate_max_per_tx:1" in e.value.detail
    assert await _events(reg, older) == [] and await _events(reg, tight) == ["gate_block"]


async def test_an_expired_mandate_does_not_stand_in_front_of_a_live_one(reg):
    older = await _row(reg, scope=["a2a.pay"], age_hours=3)
    await _row(reg, scope=["a2a.pay"], limits={"max_per_tx": "1"}, age_hours=1, expires_in_hours=-0.1)
    await _pay(reg)
    assert await _events(reg, older) == ["gate_pass"]


async def test_where_no_mandate_names_the_act_the_newest_one_carries_the_refusal(reg):
    await _row(reg, scope=["contracts.engage"], age_hours=3)
    newest = await _row(reg, scope=["contracts.engage"], age_hours=1)
    with pytest.raises(HTTPException) as e:
        await _pay(reg)
    assert "scope_missing:a2a.pay" in e.value.detail and await _events(reg, newest) == ["gate_block"]


# --- signing ---------------------------------------------------------------------------------------------------------------------

async def test_an_act_nobody_asks_is_refused_at_signing_whatever_the_human_holds(reg):
    dev = await _dev(reg, admin_treasury=True)
    with pytest.raises(HTTPException) as e:
        await _sign(reg, dev, scope=["a2a.pay", "teg.transfer", "disputes.file"])
    assert e.value.status_code == 422 and e.value.detail["error"] == "scope_not_asked"
    assert e.value.detail["offending"] == ["disputes.file", "teg.transfer"]
    async with reg() as db:
        offered = await api.get_delegatable(dev=dev, db=db)
    assert offered["delegatable"] == offered["base"] == ["a2a.pay", "contracts.engage"]


async def test_the_limits_are_written_as_signed_and_the_list_can_be_narrowed(reg):
    dev = await _dev(reg)
    made = await _sign(reg, dev, limits={"max_per_tx": "7", "currency": "AVT"})
    other = await _sign(reg, dev, scope=["contracts.engage"])
    assert made["limits"] == {"max_per_tx": "7", "currency": "AVT"} and other["limits"] is None
    async with reg() as db:
        await db.execute(text("UPDATE liability_mandates SET status = 'revoked' WHERE id = :m"), {"m": other["id"]})
        await db.commit()
    for state, agent, want in ((None, None, {made["id"], other["id"]}), ("signed", None, {made["id"]}),
                               ("signed", BUYER, {made["id"]}), ("signed", AUTHOR, set()), ("revoked", BUYER, {other["id"]})):
        async with reg() as db:
            got = await api.my_mandates(dev=dev, db=db, state=state, agent_did=agent)
        assert {m["id"] for m in got["mandates"]} == want, (state, agent)


# --- the standing consent --------------------------------------------------------------------------------------------------------

def _ceiling(**over):
    return api.CeilingIn(**{"scope": "a2a.pay", "max_per_tx": "10", "currency": "AVT", **over})


async def _ask(maker, dev, mid, **over):
    async with maker() as db:
        return await api.raise_ceiling(mid, _ceiling(**over), dev=dev, db=db)


async def _confirm(maker, monkeypatch, dev, chid):
    """The enrolled device's approval; the signature itself is answered here."""
    from agentvault_registry.services import webauthn as wa
    monkeypatch.setattr(wa, "verify_assertion", lambda **k: (True, None, 0))
    monkeypatch.setattr(api, "_rp_id_candidates", lambda request=None: [])
    async with maker() as s:
        device = models.DevicePushRegistration(developer_id=dev.id, target=f"t-{uuid.uuid4().hex}", webauthn_public_key="k")
        s.add(device)
        await s.commit()
    await asyncio.sleep(1.0)          # the time the facts must have been on screen
    body = api.ChallengeApproveIn(authenticator_data="a", client_data_json="c", signature="s", device_id=device.id)
    async with maker() as db:
        return await api.approve_challenge(chid, body, request=SimpleNamespace(headers={}), dev=dev, db=db)


async def _limits(maker, mid):
    async with maker() as s:
        return (await s.get(models.LiabilityMandate, mid)).limits or {}


async def test_a_consent_names_an_act_its_mandate_covers(reg):
    dev = await _dev(reg)
    mid = await _row(reg, scope=["contracts.engage", "teg.transfer"])
    for act in ("a2a.pay", "teg.transfer", "cockpit.test"):
        with pytest.raises(HTTPException) as e:
            await _ask(reg, dev, mid, scope=act)
        assert e.value.status_code == 422 and e.value.detail["covers"] == ["contracts.engage"], act


@pytest.mark.parametrize("cap", ["Infinity", "NaN"])
async def test_a_cap_that_is_not_a_finite_number_is_not_asked_for(reg, cap):
    dev = await _dev(reg)
    mid = await _row(reg, scope=["a2a.pay"])
    with pytest.raises(HTTPException) as e:
        await _ask(reg, dev, mid, max_per_tx=cap)
    assert e.value.status_code == 422 and e.value.detail == "max_per_tx must be numeric", e.value.detail
    assert "auto_ceiling" not in (await _limits(reg, mid) or {})


async def test_an_approved_consent_is_written_and_answered(reg, monkeypatch):
    dev = await _dev(reg)
    mid = await _row(reg, scope=["a2a.pay"])
    asked = await _ask(reg, dev, mid)
    answer = await _confirm(reg, monkeypatch, dev, asked["id"])
    written = (await _limits(reg, mid))["auto_ceiling"]
    assert answer["ceiling"] == written and written["granted_by_decision"] == asked["id"]
    assert liab.ceiling_covers({"auto_ceiling": written}, needed="a2a.pay", amount="10", currency="AVT")[0] is True


async def test_a_consent_on_a_revoked_mandate_is_not_approved(reg, monkeypatch):
    dev = await _dev(reg)
    mid = await _row(reg, scope=["a2a.pay"])
    asked = await _ask(reg, dev, mid)
    async with reg() as s:
        await s.execute(text("UPDATE liability_mandates SET status = 'revoked' WHERE id = :m"), {"m": mid})
        await s.commit()
    with pytest.raises(HTTPException) as e:
        await _confirm(reg, monkeypatch, dev, asked["id"])
    assert e.value.status_code == 409 and "auto_ceiling" not in await _limits(reg, mid)


async def _lower(maker, dev, mid, body):
    async with maker() as db:
        return await api.tighten_ceiling(mid, body, dev=dev, db=db)


async def test_lowering_a_consent_answers_what_really_changed(reg):
    dev = await _dev(reg)
    consent = {"scope": "a2a.pay", "max_per_tx": "10", "currency": "AVT", "granted_by_decision": "lch_1",
               "decays_at": (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)).isoformat()}
    bare = await _row(reg, scope=["a2a.pay"])
    assert await _lower(reg, dev, bare, None) == {"mandate_id": bare, "ceiling": None, "removed": False, "changed": False}
    assert await _events(reg, bare) == []
    mid = await _row(reg, scope=["a2a.pay"], limits={"auto_ceiling": consent})
    same = await _lower(reg, dev, mid, _ceiling())
    assert same == {"mandate_id": mid, "ceiling": consent, "removed": False, "changed": False} and await _events(reg, mid) == []
    for body in (_ceiling(scope="contracts.engage", max_per_tx="5"), _ceiling(currency="ECU", max_per_tx="5"),
                 _ceiling(max_per_tx="5", hours=2)):
        with pytest.raises(HTTPException) as e:
            await _lower(reg, dev, mid, body)
        assert e.value.status_code == 422 and e.value.detail["error"] == "only_the_amount_can_be_lowered"
    lowered = await _lower(reg, dev, mid, _ceiling(max_per_tx="4", currency="avt"))
    assert lowered["changed"] is True and lowered["removed"] is False and lowered["ceiling"] == {**consent, "max_per_tx": "4"}
    gone = await _lower(reg, dev, mid, None)
    assert gone == {"mandate_id": mid, "ceiling": None, "removed": True, "changed": True}
    assert await _events(reg, mid) == ["ceiling_tightened", "ceiling_tightened"]


# --- the public check ------------------------------------------------------------------------------------------------------------

async def test_the_public_check_says_nothing_about_the_rights_of_the_human(reg):
    await _dev(reg, admin_treasury=True, admin_federation=True)
    mid = await _row(reg, scope=["a2a.pay", "teg.system_transfer", "federation.manage"])
    async with reg() as db:
        said = await api.verify_mandate(mid, db=db)
    assert said["effective_scope"] == ["a2a.pay"] and "authority_now" not in said
    assert not [word for word in ("admin_", "system_transfer", "federation") if word in str(said)], said
