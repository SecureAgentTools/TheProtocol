"""91-IN A7 (DESIGN_91IN section 4): a spend request finds somebody, on a REAL PostgreSQL.

The organization's owner before and after the set time; an administrator of the organization, a named approver and a former owner
refused; the owner's own agent and treasury as receiver refused for "yes" and allowed for "no"; two who decide at once (one wins and
the other hears who); a maker who left the organization ends the owner's right; the setting unset changes nothing; the ring once; and
what the refused agent is told.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE. Red before: nobody but the maker and an administrator could decide.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
from decimal import Decimal
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from fastapi import FastAPI, Request  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models, security  # noqa: E402
from agentvault_registry.database import get_db  # noqa: E402
from agentvault_registry.routers import agent_authz_api  # noqa: E402
from agentvault_registry.routers import waiting as waiting_routes  # noqa: E402
from agentvault_registry.security import get_current_developer  # noqa: E402
from agentvault_registry.services import spend_approvals as sa  # noqa: E402
from agentvault_registry.services import step_notices  # noqa: E402
from tests.test_waiting_91in_db import TABLES, _insert, _migrate_once  # noqa: E402

OWNER, MAKER, ORG_ADMIN, APPROVER, STRANGER, PLATFORM = 1, 2, 3, 4, 5, 6
SCOUT, OWNERS, SELLER, TREASURY = "did:a:scout", "did:a:owners", "did:a:seller", "did:t:harbor"


def _at(**delta):
    return dt.datetime.now(dt.timezone.utc) + dt.timedelta(**delta)


async def _seed(mk):
    async with mk() as s:
        await s.execute(text("TRUNCATE " + ", ".join(sorted(set(TABLES) | {"security_audit_logs"})) + " RESTART IDENTITY CASCADE"))
        then = _at(days=-30)
        for dev in (OWNER, MAKER, ORG_ADMIN, APPROVER, STRANGER, PLATFORM):
            s.add(models.Developer(id=dev, name=f"Person{dev}", email=f"p{dev}@example.invalid", hashed_password="x", is_verified=True,
                                   profile_visibility="public", admin_treasury=False, admin_support=False, admin_enforcement=False,
                                   admin_federation=False, admin_platform=False, agents_unlisted_by_default=False, is_suspended=False,
                                   provisioning_months_total=0, created_at=then, updated_at=then))
        await s.flush()
        s.add(models.Organization(id="org-h", name="Harbor House", slug="harbor", owner_id=OWNER, treasury_agent_did=TREASURY, is_active=True))
        await s.flush()
        for did, dev, org in ((SCOUT, MAKER, "org-h"), (OWNERS, OWNER, None), (SELLER, STRANGER, None), (TREASURY, OWNER, "org-h")):
            s.add(models.Agent(did=did, client_id=did.replace(":", "-"), hashed_client_secret="x", creator_developer_id=dev, status="active", organization_id=org,
                               enforcement_status="active"))
        await s.flush()
        for did, dev, name in ((SCOUT, MAKER, "Scout"), (SELLER, STRANGER, "Printer")):
            s.add(models.AgentCard(developer_id=dev, agent_did=did, name=name, description="x", is_active=True, card_data={"name": name}))
        for mid, dev, role, approves in (("om-1", OWNER, "owner", False), ("om-2", MAKER, "member", False),
                                         ("om-3", ORG_ADMIN, "admin", False), ("om-4", APPROVER, "member", True)):
            s.add(models.OrganizationMember(id=mid, organization_id="org-h", developer_id=dev, role=role, is_active=True,
                                            can_approve=approves))
        await s.commit()


async def _ask(mk, ident="spa_1", *, to=SELLER, age=11, amount="5", agent=SCOUT, maker=MAKER, lives=30):
    async with mk() as s:
        await _insert(s, "agent_spend_approvals", id=ident, agent_did=agent, developer_id=maker, amount=Decimal(amount), currency="ECU",
                      counterparty_did=to, status="pending", created_at=_at(minutes=-age), expires_at=_at(minutes=lives - age))
        await s.commit()


async def _row(mk, ident="spa_1"):
    async with mk() as s:
        return (await s.execute(text("SELECT * FROM agent_spend_approvals WHERE id = :i"), {"i": ident})).mappings().one()


@pytest.fixture
async def w(monkeypatch):
    monkeypatch.setenv("SPEND_ASK_OWNER_AFTER_MINUTES", "10")
    _migrate_once()
    engine = create_async_engine(URL)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    await _seed(mk)
    rung, told, keyed = [], [], []

    async def notify(type_key, developer_ids, **kw):
        rung.append((type_key, list(developer_ids), kw))
        return 1
    monkeypatch.setattr("agentvault_registry.background_tasks.push_notify.notify", notify)
    monkeypatch.setattr("agentvault_registry.database.get_async_session_maker", lambda: mk)
    monkeypatch.setattr(step_notices, "spend_event", lambda ident, status: told.append((ident, status)))
    monkeypatch.setattr(security, "presented_api_key_id", lambda: keyed[0] if keyed else None)
    app = FastAPI()
    app.include_router(waiting_routes.router)
    app.include_router(agent_authz_api.router)

    async def db():
        async with mk() as s:
            yield s

    async def dev(request: Request):
        who = int(request.headers["x-test-dev"])
        # the mark a developer session made from an API key carries, as the real sign-in check notes it
        security._note_session_origin({"via": security.SESSION_VIA_KEY} if request.headers.get("x-test-from-key") else {})
        return SimpleNamespace(id=who, name=f"d{who}", handle=f"d{who}", is_admin=who == PLATFORM, admin_treasury=False,
                               two_fa_enabled=True, must_change_password=False)
    app.dependency_overrides[get_db] = db
    app.dependency_overrides[get_current_developer] = dev
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://reg") as client:
        def as_(who):
            return {"x-test-dev": str(who)}

        async def decide(who, verb="approve", ident="spa_1", from_key=False):
            headers = {**as_(who), **({"x-test-from-key": "1"} if from_key else {})}
            return await client.post(f"/agents/authz/spend-approvals/{ident}/{verb}", headers=headers)

        async def see(who, ident="spa_1"):
            return await client.get(f"/agents/authz/spend-approvals/{ident}", headers=as_(who))

        async def listed(who):
            r = await client.get("/api/v1/waiting", headers=as_(who))
            assert r.status_code == 200, r.text
            return [i for i in r.json()["items"] if i["kind"] == "spend"]
        yield SimpleNamespace(mk=mk, decide=decide, see=see, listed=listed, rung=rung, told=told, keyed=keyed)
    await engine.dispose()


async def test_the_owner_decides_once_the_maker_has_had_their_time_and_not_before(w):
    await _ask(w.mk, age=9)
    assert await w.listed(OWNER) == []
    assert (await w.see(OWNER)).status_code == 404
    early = await w.decide(OWNER)
    assert early.status_code == 403 and "asked first; you can decide it from" in early.json()["detail"], early.text
    assert [i["opens"]["id"] for i in await w.listed(MAKER)] == ["spa_1"]
    async with w.mk() as s:
        await s.execute(text("UPDATE agent_spend_approvals SET created_at = now() - interval '11 minutes'"))
        await s.commit()
    (row,) = await w.listed(OWNER)
    assert row["for"] == {"agent_did": SCOUT, "agent_name": "Scout", "org_id": "org-h", "org_name": "Harbor House"}
    assert (row["title"], row["to"], row["amount"]) == ("Printer", SELLER, "5")
    seen = (await w.see(OWNER)).json()
    assert (seen["you_are"], seen["may_allow"], seen["organization"]["name"], seen["to"]["name"], seen["agent"]["name"]) == (
        "organization_owner", True, "Harbor House", "Printer", "Scout")
    said = await w.decide(OWNER)
    assert said.status_code == 200 and said.json() == {"id": "spa_1", "status": "approved", "resolved_as": "organization_owner",
                                                        "usable_for_minutes": 15}, said.text
    after = await _row(w.mk)
    assert (after["status"], after["resolved_as"], after["resolved_by_developer_id"]) == ("approved", "organization_owner", OWNER)
    assert w.told == [("spa_1", "approved")]
    ((kind, people, sent),) = w.rung                                       # the maker hears that the owner decided
    assert (kind, people) == ("security.spend_approval", [MAKER]) and "allowed" in sent["message"] and "5 ECU" in sent["message"]
    async with w.mk() as s:
        written = (await s.execute(text("SELECT details FROM security_audit_logs WHERE action = 'ironkey.spend_approval_approved'"))).scalar()
    assert "organization_owner" in str(written)
    assert await w.listed(OWNER) == [] and await w.listed(MAKER) == []


async def test_nobody_else_of_the_organization_and_no_stranger(w):
    await _ask(w.mk)
    for who in (ORG_ADMIN, APPROVER, STRANGER):
        assert await w.listed(who) == [], who
        assert (await w.see(who)).status_code == 404, who
        for verb in ("approve", "deny"):
            r = await w.decide(who, verb)
            assert r.status_code == 403 and r.json()["detail"] == "Not your agent's approval", (who, verb, r.text)
    assert (await _row(w.mk))["status"] == "pending"


async def test_a_former_owner_has_no_say_and_the_new_one_has(w):
    await _ask(w.mk)
    async with w.mk() as s:
        await s.execute(text("UPDATE organizations SET owner_id = :d WHERE id = 'org-h'"), {"d": APPROVER})
        await s.commit()
    assert await w.listed(OWNER) == []
    assert (await w.decide(OWNER)).status_code == 403
    assert [i["opens"]["id"] for i in await w.listed(APPROVER)] == ["spa_1"]
    assert (await w.decide(APPROVER, "deny")).status_code == 200


@pytest.mark.parametrize("to", [OWNERS, TREASURY])
async def test_the_owner_never_allows_a_payment_to_their_own_side_and_may_refuse_it(w, to):
    await _ask(w.mk, to=to)
    seen = (await w.see(OWNER)).json()
    assert seen["may_allow"] is False and seen["why_not"] == sa.OWN_SIDE
    r = await w.decide(OWNER)
    assert r.status_code == 403 and r.json()["detail"] == sa.OWN_SIDE, r.text
    assert (await _row(w.mk))["status"] == "pending"
    assert (await w.decide(OWNER, "deny")).status_code == 200
    assert (await _row(w.mk))["status"] == "denied"


@pytest.mark.parametrize("to", [OWNERS, TREASURY])
async def test_an_own_side_payment_neither_rings_the_owner_nor_stands_in_their_list(w, to):
    """Nothing waits for them: a yes is not theirs to give. Whoever opens it may still refuse it (the test above)."""
    await _ask(w.mk, to=to)
    assert await w.listed(OWNER) == [] and [r["id"] for r in await w.listed(MAKER)] == ["spend:spa_1"]
    assert await sa.ring_owners() == 0 and w.rung == []
    assert (await _row(w.mk))["owner_asked_at"] is None
    async with w.mk() as s:
        assert (await sa.asked_now(s, SCOUT))["who"] == ["the person who made you"]
    # a payment to somebody else beside it: listed and rung as before
    await _ask(w.mk, "spa_2", to=SELLER)
    assert [r["id"] for r in await w.listed(OWNER)] == ["spend:spa_2"]
    assert await sa.ring_owners() == 1 and [people for _, people, _ in w.rung] == [[OWNER]]


async def test_an_own_side_refusal_holds_before_the_time_and_for_an_owner_who_is_also_an_administrator(w):
    await _ask(w.mk, to=OWNERS, age=1)
    assert (await w.decide(OWNER)).json()["detail"] == sa.OWN_SIDE
    async with w.mk() as s:
        await s.execute(text("UPDATE organizations SET owner_id = :d WHERE id = 'org-h'"), {"d": PLATFORM})
        await s.execute(text("UPDATE agents SET creator_developer_id = :d WHERE did = :a"), {"d": PLATFORM, "a": OWNERS})
        await s.commit()
    r = await w.decide(PLATFORM)
    assert r.status_code == 403 and r.json()["detail"] == sa.OWN_SIDE, r.text


async def test_two_who_decide_at_once_one_wins_and_the_other_hears_who(w):
    for n in range(4):
        ident = f"spa_{n}"
        await _ask(w.mk, ident, amount=str(n + 1))
        first, second = await asyncio.gather(w.decide(MAKER, "approve", ident), w.decide(OWNER, "deny", ident))
        assert sorted((first.status_code, second.status_code)) == [200, 409], (first.text, second.text)
        lost = first if first.status_code == 409 else second
        winner = "the organization's owner" if first.status_code == 409 else "the person who made the agent"
        assert f"decided by {winner} at " in lost.json()["detail"], lost.text
        row = await _row(w.mk, ident)
        assert (row["status"], row["resolved_as"]) == (("approved", "maker") if first.status_code == 200
                                                       else ("denied", "organization_owner"))


async def test_a_maker_who_left_the_organization_ends_the_owners_right(w):
    await _ask(w.mk)
    async with w.mk() as s:
        await s.execute(text("UPDATE organization_members SET is_active = false WHERE developer_id = :d"), {"d": MAKER})
        await s.commit()
    assert await w.listed(OWNER) == []
    assert (await w.decide(OWNER)).status_code == 403
    assert await sa.ring_owners() == 0


async def test_without_the_setting_everything_is_as_before(w, monkeypatch):
    await _ask(w.mk)
    for value in ("", "soon", None):
        if value is None:
            monkeypatch.delenv("SPEND_ASK_OWNER_AFTER_MINUTES")
        else:
            monkeypatch.setenv("SPEND_ASK_OWNER_AFTER_MINUTES", value)
        assert await w.listed(OWNER) == [], value
        assert (await w.see(OWNER)).status_code == 404
        r = await w.decide(OWNER)
        assert r.status_code == 403 and r.json()["detail"] == "Not your agent's approval", (value, r.text)
        assert await sa.ring_owners() == 0
    assert (await _row(w.mk))["owner_asked_at"] is None and w.rung == []
    assert (await w.decide(MAKER)).status_code == 200


async def test_the_owner_is_rung_once_when_the_time_has_passed(w):
    await _ask(w.mk, age=9)
    assert await sa.ring_owners() == 0 and w.rung == []
    async with w.mk() as s:
        await s.execute(text("UPDATE agent_spend_approvals SET created_at = now() - interval '11 minutes'"))
        await s.commit()
    assert sum(await asyncio.gather(sa.ring_owners(), sa.ring_owners())) == 1
    assert await sa.ring_owners() == 0
    ((kind, people, sent),) = w.rung
    assert (kind, people) == ("security.spend_approval", [OWNER])
    assert sent["title"] == "Spend request in Harbor House" and "Scout asks to spend 5 ECU" in sent["message"]
    assert (await _row(w.mk))["owner_asked_at"] is not None


async def test_a_request_another_pass_rang_meanwhile_is_not_rung_again(w, monkeypatch):
    await _ask(w.mk)
    real, meanwhile = sa._isolated, []

    async def session():
        s = await real()
        execute = s.execute

        async def and_then(*a, **k):
            out = await execute(*a, **k)
            if not meanwhile:                                  # right after this pass read what is due, another rings it
                meanwhile.append(1)
                async with w.mk() as other:
                    await other.execute(text("UPDATE agent_spend_approvals SET owner_asked_at = now()"))
                    await other.commit()
            return out
        s.execute = and_then
        return s
    monkeypatch.setattr(sa, "_isolated", session)
    assert await sa.ring_owners() == 0 and meanwhile == [1] and w.rung == []


async def test_a_yes_that_comes_after_anothers_no_changes_nothing(w, monkeypatch):
    await _ask(w.mk)
    real = sa._facts

    async def facts(db, developer, approval_id):
        found = await real(db, developer, approval_id)
        if developer.id == OWNER:                              # the maker's "no" lands after the owner's request was read
            async with w.mk() as other:
                await other.execute(text("UPDATE agent_spend_approvals SET status = 'denied', resolved_at = now(), resolved_as = 'maker'"))
                await other.commit()
        return found
    monkeypatch.setattr(sa, "_facts", facts)
    r = await w.decide(OWNER)
    assert r.status_code == 409 and "Approval is denied: decided by the person who made the agent at " in r.json()["detail"], r.text
    assert (await _row(w.mk))["status"] == "denied" and w.told == [] and w.rung == []


async def test_an_api_key_decides_no_spend_request(w):
    await _ask(w.mk)
    w.keyed.append(7)
    for who in (MAKER, OWNER, PLATFORM):
        for what in ("approve", "deny"):
            r = await w.decide(who, what)
            assert r.status_code == 403 and r.json()["detail"] == sa.NO_KEY, (who, what, r.text)
    assert (await _row(w.mk))["status"] == "pending"
    w.keyed.clear()
    assert (await w.decide(MAKER)).status_code == 200


async def test_a_session_made_from_a_key_decides_no_spend_request(w):
    """No key is presented with it, and it is still a key's word, not a person's (as in the rooms)."""
    await _ask(w.mk)
    for what in ("approve", "deny"):
        r = await w.decide(MAKER, what, from_key=True)
        assert r.status_code == 403 and r.json()["detail"] == sa.NO_KEY, (what, r.text)
    assert (await _row(w.mk))["status"] == "pending"
    assert (await w.decide(MAKER)).status_code == 200


async def test_a_request_that_ran_out_says_so(w):
    await _ask(w.mk, age=31)
    assert (await w.see(MAKER)).json()["status"] == "expired"
    r = await w.decide(MAKER)
    assert r.status_code == 409 and r.json()["detail"] == "Approval expired", r.text


async def test_the_refused_agent_is_told_who_is_asked_and_until_when(w, monkeypatch):
    from agentvault_registry.mcp.refusal import ASK_WHAT_MAY_I, names_the_limits
    verdict = await sa.step_up(agent_did=SCOUT, amount="7", currency="ECU", counterparty_did=SELLER, policy_reason="over")
    assert not verdict.allowed and verdict.reason.startswith("approval_pending:spa_")
    row = await _row(w.mk, verdict.approval_id)
    from_, until = (f"{(row['created_at'] + dt.timedelta(minutes=10)).astimezone(dt.timezone.utc):%H:%M}",
                    f"{row['expires_at'].astimezone(dt.timezone.utc):%H:%M}")
    assert verdict.said == (f"Agent spend policy violation: {verdict.reason}. Asked: the person who made you, and the owner of "
                            f"Harbor House from {from_} UTC. Open until {until} UTC.")
    assert names_the_limits(verdict.said).endswith(ASK_WHAT_MAY_I)
    again = await sa.step_up(agent_did=SCOUT, amount="7", currency="ECU", counterparty_did=SELLER, policy_reason="over")
    assert again.said == verdict.said
    async with w.mk() as s:
        asked = await sa.asked_now(s, SCOUT)
    assert asked == {"id": verdict.approval_id, "amount": "7", "currency": "ECU", "until": row["expires_at"].isoformat(),
                     "who": ["the person who made you", f"the owner of Harbor House from {from_} UTC"]}
    assert "Person" not in str(asked) + verdict.said                        # no person's name reaches the agent
    monkeypatch.delenv("SPEND_ASK_OWNER_AFTER_MINUTES")
    async with w.mk() as s:
        assert (await sa.asked_now(s, SCOUT))["who"] == ["the person who made you"]
        assert await sa.asked_now(s, SELLER) is None
