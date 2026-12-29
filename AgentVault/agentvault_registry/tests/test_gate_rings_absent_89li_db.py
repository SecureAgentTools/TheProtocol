"""V0689 89-LI (LIABILITY_ABSENT_RING): a decision that waits for a person reaches their phone once.

With presence gating on and nobody at a desk or phone, the gate asks anyway where the person has a push address: the question waits a
day unopened, the phone rings once (further questions of the same agent join the list without ringing), and the question's own time
starts when a person opens it, never when a screen merely draws it. One that lapses unopened was not answered, which is not recorded
as a refusal. Without a push address, or with the setting off, the act is refused and nobody is asked, as before.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import pathlib
import re
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest

DB = os.environ.get("DISPUTES_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set DISPUTES_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

PAYEE = "did:theprotocol:test:payee-0001"
VERSIONS = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions"


async def _migrate(conn, name, fn="upgrade"):
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    spec = importlib.util.spec_from_file_location(name, VERSIONS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    def go(sync_conn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            getattr(mod, fn)()
    await conn.run_sync(go)


@pytest.fixture
async def world(monkeypatch):
    from agentvault_registry.models import Base
    from agentvault_registry.services import liability as liab
    from agentvault_registry.services import org_policy
    from agentvault_registry.config import settings
    engine = create_async_engine(DB, pool_size=4)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
        from agentvault_registry.security_oauth import audit_logger as al
        values = ", ".join(f"'{e.value}'" for e in al.SecurityEventType)
        await conn.execute(text(f"CREATE TYPE security_event_type AS ENUM ({values})"))
        await conn.run_sync(al.Base.metadata.create_all)
        # the two columns as their migrations make them, 0166 with the table of what a screen showed
        await conn.execute(text("ALTER TABLE liability_challenges DROP COLUMN delivery_acked_at"))
        await conn.execute(text("ALTER TABLE liability_challenges DROP COLUMN open_seconds"))
        await _migrate(conn, "0166_cockpit_consent")
        await _migrate(conn, "0346_challenge_open_seconds")
        await _migrate(conn, "0346_challenge_open_seconds", "downgrade")
        await _migrate(conn, "0346_challenge_open_seconds")
    maker = async_sessionmaker(engine, expire_on_commit=False)
    for name, value in (("LIABILITY_MODE", "enforce"), ("LIABILITY_PRESENCE_THRESHOLD_AVT", 0.0), ("LIABILITY_ABSENT_RING", True),
                        ("PUSH_NOTIFY_ENABLED", True), ("NOTIFY_V2_MODE", "off")):
        monkeypatch.setattr(settings, name, value, raising=False)
    monkeypatch.setenv("LIABILITY_CHALLENGE_TTL_SECONDS", "300")
    pushed = []

    async def org_settings(db, agent_did):
        return {"liability": {"mode": "enforce", "presence_threshold_avt": 1}, "consent_posture": "guarded"}

    async def resolve(db, mandate, dev):
        return {"valid": True, "effective_scope": ["a2a.pay"], "reasons": []}

    async def absent(dev_id):
        return "absent"

    async def notify(kind, ids, **kw):
        pushed.append(SimpleNamespace(kind=kind, ids=list(ids), title=kw.get("title"), message=kw.get("message")))
        return 1

    async def broadcast(*a, **k):
        return None
    monkeypatch.setattr(org_policy, "get_org_settings", org_settings)
    monkeypatch.setattr(liab, "resolve_mandate", resolve)
    monkeypatch.setattr(liab, "presence_state", absent)
    monkeypatch.setattr("agentvault_registry.background_tasks.push_notify.notify", notify)
    monkeypatch.setattr("agentvault_registry.routers.websocket.manager.broadcast", broadcast)
    from agentvault_registry.services import consent_posture as cp
    real = cp.resolve

    def gated(*a, **k):
        name, bundle = real(*a, **k)
        return name, {**bundle, "presence_gated_raise": True}
    monkeypatch.setattr(cp, "resolve", gated)
    yield SimpleNamespace(maker=maker, liab=liab, pushed=pushed, settings=settings)
    await asyncio.sleep(0)
    await engine.dispose()


async def _person(w, *, rail="webpush", prefs=None, device=True):
    from agentvault_registry.models import Developer, DevicePushRegistration
    tag = uuid.uuid4().hex[:8]
    async with w.maker() as s:
        dev = Developer(name=f"owner-{tag}", email=f"o{tag}@test.local", hashed_password="x", is_verified=True)
        s.add(dev)
        await s.flush()
        if device:
            s.add(DevicePushRegistration(developer_id=dev.id, rail=rail, target=f"https://push.test/{tag}", prefs=prefs))
        await s.commit()
        return dev.id


async def _agent(w, dev_id, name="Scribe"):
    """One signed mandate for one agent of this person, the agent named by its card."""
    from agentvault_registry.models import AgentCard, LiabilityMandate
    did = f"did:theprotocol:test:agent-{uuid.uuid4().hex[:8]}"
    async with w.maker() as s:
        mid = f"lm_{uuid.uuid4().hex}"
        s.add(LiabilityMandate(id=mid, developer_id=dev_id, agent_did=did, tier="T1", scope=["a2a.pay"], limits={}, status="signed",
                               presence_method="totp", authority_snapshot={}, content_hash="0" * 64))
        s.add(AgentCard(developer_id=dev_id, agent_did=did, name=name, card_data={"name": name}))
        await s.commit()
    return SimpleNamespace(dev_id=dev_id, mid=mid, agent=did)


async def _refused(w, m, ref="a2a-pay:one", amount="40", chid=None) -> str:
    with pytest.raises(HTTPException) as e:
        await _gate(w, m, ref, amount, chid)
    assert e.value.status_code == 403, e.value.detail
    return e.value.detail


async def _gate(w, m, ref="a2a-pay:one", amount="40", chid=None):
    presence = {"method": "challenge", "challenge_id": chid} if chid else None
    async with w.maker() as s:
        await w.liab.check_liability_gate(s, m.agent, "a2a.pay", presence=presence, action_ref=ref, amount=Decimal(amount),
                                          currency="AVT", counterparty_did=PAYEE)
        await s.commit()
    await asyncio.sleep(0)          # the push the gate scheduled


def _asked_in(detail):
    found = re.search(r"presence challenge (lch_[0-9a-f]+)", detail)
    return found.group(1) if found else None


async def _row(w, chid):
    async with w.maker() as s:
        return (await s.execute(text("SELECT status, open_seconds, expires_at, delivery_acked_at, "
                                     "extract(epoch FROM expires_at - now()) AS left_s FROM liability_challenges WHERE id = :c"),
                                {"c": chid})).mappings().first()


async def _questions(w):
    async with w.maker() as s:
        return (await s.execute(text("SELECT count(*) FROM liability_challenges"))).scalar()


async def _older(w, chid, seconds):
    async with w.maker() as s:
        await s.execute(text("UPDATE liability_challenges SET created_at = created_at - make_interval(secs => :s), "
                             "expires_at = expires_at - make_interval(secs => :s) WHERE id = :c"), {"c": chid, "s": seconds})
        await s.commit()


async def _events(w, chid):
    async with w.maker() as s:
        rows = (await s.execute(text("SELECT event_type, payload FROM liability_evidence WHERE payload->>'challenge_id' = :c "
                                     "ORDER BY seq"), {"c": chid})).all()
    return [(e, (p if isinstance(p, dict) else json.loads(p)).get("reason")) for e, p in rows]


async def _route(w, fn, dev_id, *args, **kw):
    from agentvault_registry.models import Developer
    async with w.maker() as s:
        dev = await s.get(Developer, dev_id)
        return await fn(*args, dev=dev, db=s, **kw)


async def _ack(w, dev_id, chid, opened):
    from agentvault_registry.routers import liability as route
    return await _route(w, route.ack_challenge, dev_id, chid, route.ChallengeAckIn(surface="desk", opened=opened))


async def _listed(w, dev_id):
    from agentvault_registry.routers import liability as route
    out = await _route(w, route.pending_challenges, dev_id)
    return {c["id"]: c for c in out["challenges"]}


async def _sweep(w):
    from agentvault_registry.background_tasks import liability_expiry as sweep
    async with w.maker() as s:
        n = await sweep._sweep_challenges(s)
        await s.commit()
    return n


# ── asked, and rung once ──────────────────────────────────────────────────────────

async def test_an_absent_person_is_asked_and_rung_once_and_the_question_waits_a_day(world):
    m = await _agent(world, await _person(world))
    detail = await _refused(world, m)
    chid = _asked_in(detail)
    assert chid and "human_away" not in detail, detail
    assert "their phone was rung once" in detail and "waits until" in detail and '"challenge_id":"' + chid in detail, detail
    row = await _row(world, chid)
    assert row["status"] == "pending" and row["open_seconds"] == 300, dict(row)
    assert 86_000 < row["left_s"] <= 86_400, row["left_s"]
    assert [(p.kind, p.ids) for p in world.pushed] == [("security.liability_challenge", [m.dev_id])]
    assert "Scribe asks to pay an agent, 40 AVT." in world.pushed[0].message, world.pushed[0].message
    assert "starts when you open it" in world.pushed[0].message


async def test_further_questions_of_the_same_agent_join_the_list_without_ringing(world):
    dev = await _person(world)
    first, second = await _agent(world, dev), await _agent(world, dev, "Clerk")
    await _refused(world, first)
    joined = await _refused(world, first, ref="a2a-pay:two", amount="41")
    assert "were not rung again" in joined and _asked_in(joined), joined
    again = await _refused(world, first)                                  # the same act is the same question
    assert "nobody was asked again" in again, again
    assert await _questions(world) == 2 and len(world.pushed) == 1, world.pushed
    await _refused(world, second, ref="a2a-pay:three")                    # another agent is another stack
    assert len(world.pushed) == 2 and "Clerk asks to" in world.pushed[1].message


async def test_without_a_push_address_nobody_is_asked_as_before_and_the_refusal_says_so(world):
    for person in (await _person(world, device=False), await _person(world, rail="local"),
                   await _person(world, prefs={"event_types": ["LoginApproval"]})):
        detail = await _refused(world, await _agent(world, person))
        assert "human_away" in detail and "no confirmation was minted" in detail, detail
        assert "Nobody could be reached by push" in detail, detail
    assert await _questions(world) == 0 and world.pushed == []


async def test_under_the_new_notices_a_muted_device_is_still_rung(world, monkeypatch):
    monkeypatch.setattr(world.settings, "NOTIFY_V2_MODE", "on", raising=False)
    m = await _agent(world, await _person(world, rail="ntfy", prefs={"event_types": []}))
    assert _asked_in(await _refused(world, m))


@pytest.mark.parametrize("off", ["LIABILITY_ABSENT_RING", "PUSH_NOTIFY_ENABLED"])
async def test_with_the_setting_or_push_off_an_empty_room_is_refused_and_nothing_is_written(world, monkeypatch, off):
    monkeypatch.setattr(world.settings, off, False, raising=False)
    detail = await _refused(world, await _agent(world, await _person(world)))
    assert "human_away" in detail and await _questions(world) == 0 and world.pushed == [], detail
    assert ("Nobody could be reached by push" in detail) == (off == "PUSH_NOTIFY_ENABLED"), detail


# ── the time starts when a person opens it ────────────────────────────────────────

async def test_drawn_on_an_idle_desk_and_not_touched_the_question_still_waits_after_ten_minutes(world):
    m = await _agent(world, await _person(world))
    chid = _asked_in(await _refused(world, m))
    got = await _ack(world, m.dev_id, chid, opened=False)                  # the queue drew it, nobody was there
    assert got["opened_now"] is False and got["waits_unopened"] is True
    await _older(world, chid, 600)
    listed = await _listed(world, m.dev_id)
    assert chid in listed and listed[chid]["waits_unopened"] is True, listed
    assert (await _row(world, chid))["delivery_acked_at"] is not None      # the ack keeps its meaning


async def test_opening_starts_the_time_once(world):
    m = await _agent(world, await _person(world))
    chid = _asked_in(await _refused(world, m))
    await _older(world, chid, 3600)
    got = await _ack(world, m.dev_id, chid, opened=True)
    row = await _row(world, chid)
    assert got["opened_now"] is True and got["waits_unopened"] is False and row["open_seconds"] is None
    assert 290 < row["left_s"] <= 300, row["left_s"]
    assert got["expires_at"] == row["expires_at"]
    assert (await _listed(world, m.dev_id))[chid]["waits_unopened"] is False
    second = await _ack(world, m.dev_id, chid, opened=True)
    assert second["opened_now"] is False and (await _row(world, chid))["expires_at"] == row["expires_at"]


async def test_someone_elses_question_is_not_opened(world):
    m = await _agent(world, await _person(world))
    chid = _asked_in(await _refused(world, m))
    with pytest.raises(HTTPException) as e:
        await _ack(world, await _person(world), chid, opened=True)
    assert e.value.status_code == 404 and (await _row(world, chid))["open_seconds"] == 300


async def test_a_lapsed_question_is_not_revived_by_opening_it(world):
    m = await _agent(world, await _person(world))
    chid = _asked_in(await _refused(world, m))
    await _older(world, chid, 86_400 + 5)
    got = await _ack(world, m.dev_id, chid, opened=True)
    assert got["opened_now"] is False and (await _row(world, chid))["left_s"] < 0


async def test_one_that_lapses_unopened_was_not_answered_and_one_that_was_opened_was_refused(world):
    m = await _agent(world, await _person(world))
    unopened = _asked_in(await _refused(world, m))
    opened = _asked_in(await _refused(world, m, ref="a2a-pay:two", amount="41"))
    await _ack(world, m.dev_id, opened, opened=True)
    await _older(world, unopened, 86_400 + 5)
    await _older(world, opened, 305)
    assert await _sweep(world) == 2
    assert (await _events(world, unopened))[-1] == ("challenge_unanswered", "not_opened")
    assert (await _events(world, opened))[-1] == ("challenge_denied", "expired")
    assert (await _row(world, unopened))["status"] == "expired"


async def test_approving_a_question_that_lapsed_unopened_says_it_was_not_answered(world):
    from agentvault_registry.routers import liability as route
    m = await _agent(world, await _person(world))
    chid = _asked_in(await _refused(world, m))
    await _older(world, chid, 86_400 + 5)
    with pytest.raises(HTTPException) as e:
        await _route(world, route.approve_challenge, m.dev_id, chid, route.ChallengeApproveIn(totp_code="000000"), None)
    assert e.value.status_code == 410 and "not answered" in e.value.detail, e.value.detail
    assert (await _events(world, chid))[-1] == ("challenge_unanswered", "not_opened")


async def test_the_yes_of_a_person_who_came_back_lets_the_act_through_once(world):
    """A page from before this release never says opened: the question waits its day and can still be answered."""
    m = await _agent(world, await _person(world))
    chid = _asked_in(await _refused(world, m))
    async with world.maker() as s:
        await s.execute(text("UPDATE liability_challenges SET status = 'approved', method = 'webauthn' WHERE id = :c"), {"c": chid})
        await s.commit()
    await _gate(world, m, chid=chid)
    assert "challenge_already_spent" in await _refused(world, m, chid=chid)
