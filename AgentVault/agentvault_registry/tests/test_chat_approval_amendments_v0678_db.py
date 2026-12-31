"""77-P2 on a REAL Postgres (DESIGN_2026-11-25_APPROVAL_PLANS.md, part P2): amending one unused step of a plan, through the routes and
the one-statement writes.

The design's proof: an amended step refuses its old hash and opens the new one only after the decision, and both statements (the
plan's decision and the amendment's) verify offline; the plan's signed facts never change. Then: a denial, a withdrawal and an expiry
leave the step on its act; one amendment waits per step, a retry answers the same; a used step is never amended; only the owner or an
approver, signed in, decides, never a key (and a key never resumes a plan, 77-P1's rule tested here); the writes repeat their
conditions. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE. Red before: no amendment route, no table.
"""
from __future__ import annotations

import datetime as dt
import os
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models, security  # noqa: E402
from agentvault_registry.database import get_db  # noqa: E402
from agentvault_registry.errors import register_error_handlers  # noqa: E402
from agentvault_registry.routers import chat as chat_routes  # noqa: E402
from agentvault_registry.services import chat_approvals as ca  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402

THEN = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)
RUN = "did:theprotocol:plan-runner"
ROOM = "room-plan"
SHA = ["%064x" % (i + 1) for i in range(12)]
BRACKET = [{"label": "switch the window to 18 days", "artifact_sha256": SHA[0]},
           {"label": "the act inside the window", "artifact_sha256": SHA[1]},
           {"label": "publish", "artifact_sha256": SHA[2]},
           {"label": "put the 30 days back", "artifact_sha256": SHA[3], "kind": "restore"}]


@pytest.fixture
async def w(monkeypatch):
    monkeypatch.setenv("CHAT_APPROVAL_PLANS", "on")
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        from agentvault_registry.security_oauth import audit_logger as al
        values = ", ".join(f"'{e.value}'" for e in al.SecurityEventType)
        await conn.execute(text(f"CREATE TYPE security_event_type AS ENUM ({values})"))
        await conn.run_sync(al.Base.metadata.create_all)
        # the organization's chat switch is a migration's column the model does not carry (the other approval tests add it too)
        await conn.execute(text("ALTER TABLE organizations ADD COLUMN IF NOT EXISTS chat_enabled BOOLEAN DEFAULT true"))
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        for i in (1, 2, 3):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        await s.flush()
        s.add(models.Organization(id="org-p", name="org-p", slug="org-p", owner_id=1, created_at=THEN, updated_at=THEN))
        await s.flush()
        for dev, role in ((1, "owner"), (2, "member")):
            s.add(models.OrganizationMember(id=f"m-{dev}", organization_id="org-p", developer_id=dev, role=role, is_active=True))
        s.add(models.Agent(did=RUN, client_id="client-plan-runner", hashed_client_secret="x", creator_developer_id=1, status="active",
                           created_at=THEN, organization_id="org-p"))
        await s.flush()
        s.add(models.Conversation(id=ROOM, kind="org", org_id="org-p", title="org-p", created_by_ptype="developer", created_by_id="1",
                                  dm_pair_key="org|org-p"))
        await s.flush()
        s.add_all([models.ConversationParticipant(conversation_id=ROOM, ptype="developer", developer_id=1, role="owner"),
                   models.ConversationParticipant(conversation_id=ROOM, ptype="agent", agent_did=RUN)])
        await s.commit()
        agent = (await s.execute(select(models.Agent).where(models.Agent.did == RUN))).scalars().first()
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(chat_routes.router)

    async def db():
        async with mk() as s:
            yield s
    app.dependency_overrides[get_db] = db
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://registry.test")
    yield SimpleNamespace(mk=mk, c=client, agent=agent)
    await client.aclose()
    await engine.dispose()


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _owner() -> dict:
    return _h(security.create_access_token(data={"sub": "1"}))


def _runner(w) -> dict:
    return _h(security.create_access_token(data=security.agent_token_claims(w.agent)))


async def _plan(w, steps=BRACKET, ref="plan-ref-0001", ordered=True, decide=True, expires=6 * 3600):
    r = await w.c.post(f"/api/v1/chat/conversations/{ROOM}/approvals", headers=_runner(w),
                       json={"client_ref": ref, "title": "the bracket", "steps": steps, "ordered": ordered,
                             "expires_in_seconds": expires})
    assert r.status_code == 201, r.text
    aid = r.json()["approval"]["id"]
    if decide:
        d = await w.c.post(f"/api/v1/chat/conversations/{ROOM}/approvals/decide", headers=_owner(),
                           json={"decision": "approve", "approval_ids": [aid]})
        assert d.status_code == 200 and d.json()["decided"], d.text
    return aid


async def _use(w, aid, n, sha=None):
    return await w.c.post(f"/api/v1/chat/approvals/{aid}/consume", headers=_runner(w),
                          json={"act_label": f"step {n}", "act_sha256": sha or SHA[n - 1], "production": False, "step": n})


async def _states(w, aid):
    async with w.mk() as s:
        return [r[0] for r in (await s.execute(text(
            "SELECT state FROM chat_approval_steps WHERE approval_id = :a ORDER BY step"), {"a": aid})).all()]


async def _set(w, sql, **p):
    async with w.mk() as s:
        await s.execute(text(sql), p)
        await s.commit()


NEW = "%064x" % 0xABC
AM_URL = "/api/v1/chat/approvals/{aid}/steps/{n}/amend"


async def _amend(w, aid, n=2, sha=NEW, ref="amend-ref-0001", label="act two, fixed"):
    return await w.c.post(AM_URL.format(aid=aid, n=n), headers=_runner(w),
                          json={"client_ref": ref, "artifact_sha256": sha, "label": label, "reason": "the script had a typo"})


async def _decide(w, aid, amid, decision="approve", headers=None):
    return await w.c.post(f"/api/v1/chat/approvals/{aid}/amendments/{amid}/decide", headers=headers or _owner(),
                          json={"decision": decision})


@pytest.fixture
def signer(tmp_path, monkeypatch):
    from agentvault_registry.services import attestation_signer as sig
    monkeypatch.setenv("BUNDLE_SIGNING_KEY_PATH", str(tmp_path / "signing.key"))
    monkeypatch.setattr(sig, "_KEY_CACHE", {})
    return sig


async def test_an_amended_step_refuses_its_old_act_and_opens_the_new_only_after_the_decision(w, signer):
    # the design's P2 proof: the old hash refused, the new one taken only after the decision; both statements verify offline
    aid = await _plan(w)
    plan = (await w.c.get(f"/api/v1/chat/approvals/{aid}", headers=_owner())).json()
    assert (await _use(w, aid, 1)).status_code == 200
    a = await _amend(w, aid)
    assert a.status_code == 201, a.text
    amid = a.json()["amendment"]["id"]
    for sha in (SHA[1], NEW):                               # while it waits the step opens neither act
        r = await _use(w, aid, 2, sha=sha)
        assert r.status_code == 409 and "waits for a decision" in r.text, r.text
    d = await _decide(w, aid, amid)
    assert d.status_code == 200, d.text
    old = await _use(w, aid, 2, sha=SHA[1])
    assert old.status_code == 409 and "names" in old.text
    assert (await _use(w, aid, 2, sha=NEW)).status_code == 200
    after = (await w.c.get(f"/api/v1/chat/approvals/{aid}", headers=_owner())).json()
    s2 = after["plan"]["steps"][1]
    assert (s2["artifact_sha256"], s2["decided_sha256"], s2["state"]) == (NEW, SHA[1], "used")
    assert after["facts"] == plan["facts"] and after["facts"]["steps"][1]["artifact_sha256"] == SHA[1]   # the signed facts never change
    first, second = after["decision"]["statement"], s2["amendments"][0]["statement"]
    pub = signer.get_pubkey_b64()
    for stmt in (first, second):
        ok, why = signer.verify_bundle_signature(dict(stmt), issuer_pubkey_b64=pub)
        assert ok, why
    assert second["decision_digest"] == ca.digest(first) and second["old"]["artifact_sha256"] == SHA[1]
    assert second["new"]["artifact_sha256"] == NEW and second["decision"] == "approved"
    assert (await _decide(w, aid, amid)).json()["already"] is True
    assert (await _decide(w, aid, amid, decision="deny")).status_code == 409


async def test_a_denied_amendment_leaves_the_step_on_its_act(w):
    aid = await _plan(w)
    assert (await _use(w, aid, 1)).status_code == 200
    amid = (await _amend(w, aid)).json()["amendment"]["id"]
    assert (await _decide(w, aid, amid, decision="deny")).status_code == 200
    assert (await _use(w, aid, 2, sha=NEW)).status_code == 409
    assert (await _use(w, aid, 2, sha=SHA[1])).status_code == 200


async def test_a_withdrawn_or_expired_amendment_lets_the_step_open_its_act_again(w):
    aid = await _plan(w, ordered=False)
    amid = (await _amend(w, aid)).json()["amendment"]["id"]
    wd = await w.c.post(f"/api/v1/chat/approvals/{aid}/amendments/{amid}/withdraw", headers=_runner(w))
    assert wd.status_code == 200 and wd.json()["amendment"]["status"] == "withdrawn", wd.text
    assert (await _decide(w, aid, amid)).status_code == 409                       # nothing left to decide
    a2 = await _amend(w, aid, n=1, ref="amend-ref-0002")
    assert a2.status_code == 201
    await _set(w, "UPDATE chat_approval_amendments SET expires_at = now() - interval '1 minute' WHERE id = :i",
               i=a2.json()["amendment"]["id"])
    assert (await _use(w, aid, 1)).status_code == 200                              # expired: the step opens its act again
    assert (await _use(w, aid, 2)).status_code == 200


async def test_one_amendment_waits_per_step_and_a_retry_answers_the_same(w):
    aid = await _plan(w)
    first = await _amend(w, aid)
    again = await _amend(w, aid)
    assert again.status_code == 201 and again.json()["already"] is True
    assert again.json()["amendment"]["id"] == first.json()["amendment"]["id"]
    other = await _amend(w, aid, sha="%064x" % 0xDEF, ref="amend-ref-0003")
    assert other.status_code == 409 and "already waits" in other.text
    clash = await _amend(w, aid, sha="%064x" % 0xDEF)                             # the same reference for another act
    assert clash.status_code == 409 and "another amendment" in clash.text


async def test_a_used_step_is_never_amended(w):
    aid = await _plan(w)
    assert (await _use(w, aid, 1)).status_code == 200
    r = await _amend(w, aid, n=1)
    assert r.status_code == 409 and "already used" in r.text


async def test_only_the_owner_or_an_approver_signed_in_decides_never_a_key(w, monkeypatch):
    from agentvault_registry import security
    aid = await _plan(w)
    amid = (await _amend(w, aid)).json()["amendment"]["id"]
    member = _h(security.create_access_token(data={"sub": "2"}))
    r = await _decide(w, aid, amid, headers=member)
    assert r.status_code == 403 and "owner or a named approver" in r.text
    monkeypatch.setattr(security, "presented_api_key_id", lambda: 9)               # as if the owner's API key were presented
    r = await _decide(w, aid, amid)
    assert r.status_code == 403 and "API key cannot decide" in r.text
    async with w.mk() as s:
        assert (await s.execute(text("SELECT status FROM chat_approval_amendments WHERE id = :i"), {"i": amid})).scalar_one() == "pending"


async def test_a_key_never_resumes_a_plan_either(w, monkeypatch):
    # the same rule on 77-P1's resume, tested here for the first time
    from agentvault_registry import security
    aid = await _plan(w)
    assert (await _use(w, aid, 1)).status_code == 200
    assert (await w.c.post(f"/api/v1/chat/approvals/{aid}/steps/1/fail", headers=_runner(w), json={})).status_code == 200
    monkeypatch.setattr(security, "presented_api_key_id", lambda: 9)
    r = await w.c.post(f"/api/v1/chat/approvals/{aid}/resume", headers=_owner(), json={})
    assert r.status_code == 403 and "API key cannot resume" in r.text


async def test_the_writes_repeat_their_conditions(w):
    # the belts under the lock and the refusals, each tested on its own (an unordered plan: only the amendment can hold step 2)
    aid = await _plan(w, ordered=False)
    amid = (await _amend(w, aid)).json()["amendment"]["id"]
    async with w.mk() as s:                                   # a waiting amendment holds its step in the step's one write
        assert await ca.mark_step_used(s, aid, 2, agent_did=RUN, act_label="x", act_sha256=SHA[1], now=await ca.db_now(s)) is None
        await s.rollback()
    await _set(w, "UPDATE chat_approval_steps SET state = 'used' WHERE approval_id = :a AND step = 2", a=aid)
    async with w.mk() as s:                                   # the step moved on: approving writes nothing
        am = next(m for m in await ca.plan_amendments(s, aid) if m.id == amid)
        ok = await ca.mark_amendment_decided(s, am, approve=True, statement={"t": 1}, decider_id=1, role="owner",
                                             presence_method=None, note=None, now=await ca.db_now(s))
        assert ok is False
        await s.rollback()
    async with w.mk() as s:
        row = (await s.execute(text("SELECT status FROM chat_approval_amendments WHERE id = :i"), {"i": amid})).scalar_one()
        sha = (await s.execute(text("SELECT artifact_sha256 FROM chat_approval_steps WHERE approval_id = :a AND step = 2"),
                               {"a": aid})).scalar_one()
    assert (row, sha) == ("pending", SHA[1])


async def test_the_phone_challenge_for_an_amendment_shows_the_step_its_old_act_and_its_new_act(w, monkeypatch):
    # session-tester's review of 77-P2: the fingerprint confirms the act the person is shown; the plan's facts show only the old act
    from agentvault_registry.services import governance_presence, stepup

    async def factors(db, dev):
        return {"device": True, "totp": False, "password": True}

    async def announce(*a, **k):
        return None
    monkeypatch.setenv("CHAT_APPROVAL_PRESENCE", "all")
    monkeypatch.setattr(stepup, "available_factors", factors)
    monkeypatch.setattr(governance_presence, "announce_challenge", announce)
    aid = await _plan(w, decide=False)
    first = await w.c.post(f"/api/v1/chat/conversations/{ROOM}/approvals/decide", headers=_owner(),
                           json={"decision": "approve", "approval_ids": [aid]})
    assert first.status_code == 428, first.text                          # the plan's own decision asks too
    await _set(w, "UPDATE chat_approvals SET status = 'approved', decided_by_developer_id = 1, decided_at = now() WHERE id = :a", a=aid)
    amid = (await _amend(w, aid)).json()["amendment"]["id"]
    r = await _decide(w, aid, amid)
    assert r.status_code == 428, r.text
    async with w.mk() as s:
        facts = (await s.execute(text("SELECT facts FROM liability_challenges ORDER BY created_at DESC LIMIT 1"))).scalar_one()
    facts = facts if isinstance(facts, dict) else __import__("json").loads(facts)
    assert facts["amendment"] == {"amendment_id": amid, "step": 2,
                                  "old": {"label": BRACKET[1]["label"], "sha256_tail": SHA[1][-12:]},
                                  "new": {"label": "act two, fixed", "sha256_tail": NEW[-12:]}}
    assert r.json()["step_up"]["facts"]["amendment"]["new"]["sha256_tail"] == NEW[-12:]
    async with w.mk() as s:                                             # nothing amended until the phone answers
        st = (await s.execute(text("SELECT status FROM chat_approval_amendments WHERE id = :i"), {"i": amid})).scalar_one()
    assert st == "pending"


async def test_after_an_approved_amendment_later_challenges_show_the_steps_current_acts(w, monkeypatch):
    # session-tester's re-check (2824): the plan's facts keep the act first decided; a later challenge lists the acts the steps open now
    from agentvault_registry.services import governance_presence, stepup

    async def factors(db, dev):
        return {"device": True, "totp": False, "password": True}

    async def announce(*a, **k):
        return None
    aid = await _plan(w)
    first = (await _amend(w, aid)).json()["amendment"]["id"]
    assert (await _decide(w, aid, first)).status_code == 200                 # presence off: step 2 now opens NEW
    monkeypatch.setenv("CHAT_APPROVAL_PRESENCE", "all")
    monkeypatch.setattr(stepup, "available_factors", factors)
    monkeypatch.setattr(governance_presence, "announce_challenge", announce)

    async def latest_facts():
        async with w.mk() as s:
            f = (await s.execute(text("SELECT facts FROM liability_challenges ORDER BY created_at DESC LIMIT 1"))).scalar_one()
        return f if isinstance(f, dict) else __import__("json").loads(f)

    second = (await _amend(w, aid, n=3, sha="%064x" % 0xDEF, ref="amend-ref-0004", label="act three, fixed")).json()["amendment"]["id"]
    assert (await _decide(w, aid, second)).status_code == 428
    tails = {x["step"]: x["sha256_tail"] for x in (await latest_facts())["plan_steps"]}
    assert tails[2] == NEW[-12:] and tails[1] == SHA[0][-12:]
    assert (await w.c.post(f"/api/v1/chat/approvals/{aid}/amendments/{second}/withdraw", headers=_runner(w))).status_code == 200
    assert (await _use(w, aid, 1)).status_code == 200
    assert (await w.c.post(f"/api/v1/chat/approvals/{aid}/steps/1/fail", headers=_runner(w), json={})).status_code == 200
    r = await w.c.post(f"/api/v1/chat/approvals/{aid}/resume", headers=_owner(), json={})
    assert r.status_code == 428, r.text
    assert {x["step"]: x["sha256_tail"] for x in (await latest_facts())["plan_steps"]}[2] == NEW[-12:]


# ── 91-IN: the two lists name the plans that wait for a decision after their first one ──────────────────────────────────────────────

async def _lists(w, dev=1):
    who = _h(security.create_access_token(data={"sub": str(dev)}))
    room = await w.c.get(f"/api/v1/chat/conversations/{ROOM}/approvals", headers=who)
    mine = await w.c.get("/api/v1/chat/approvals", headers=who)
    return room, mine


async def test_a_stopped_plan_is_listed_until_it_is_resumed_and_only_a_decider_finds_it_across_rooms(w):
    aid = await _plan(w)
    room, mine = await _lists(w)
    assert room.json()["plans_waiting"] == [] and mine.json()["plans_waiting"] == []   # approved and running: nothing waits
    assert (await _use(w, aid, 1)).status_code == 200
    assert (await w.c.post(f"/api/v1/chat/approvals/{aid}/steps/1/fail", headers=_runner(w),
                           json={"note": "the window did not open"})).status_code == 200
    room, mine = await _lists(w)
    assert room.status_code == 200 and mine.status_code == 200, (room.text, mine.text)
    assert room.json()["items"] == [] and mine.json()["items"] == [] and mine.json()["count"] == 0
    for got in (room.json()["plans_waiting"], mine.json()["plans_waiting"]):
        assert [p["id"] for p in got] == [aid]
        plan = got[0]["plan"]
        assert plan["halted"]["step"] == 1 and plan["steps"][0]["failed"]["note"] == "the window did not open"
        assert [x["state"] for x in plan["steps"]] == ["failed", "waiting", "waiting", "waiting"]
    assert mine.json()["plans_waiting"][0]["room"]["conversation_id"] == ROOM
    # a member who decides nothing reads the room's list (the state), never the list of what they decide
    async with w.mk() as s:
        s.add(models.ConversationParticipant(conversation_id=ROOM, ptype="developer", developer_id=2, role="member"))
        await s.commit()
    room, mine = await _lists(w, 2)
    assert [p["id"] for p in room.json()["plans_waiting"]] == [aid] and room.json()["can_decide"] is False
    assert mine.json()["plans_waiting"] == []
    r = await w.c.post(f"/api/v1/chat/approvals/{aid}/resume", headers=_owner(), json={})
    assert r.status_code == 200, r.text
    room, mine = await _lists(w)
    assert room.json()["plans_waiting"] == [] and mine.json()["plans_waiting"] == []


async def test_a_waiting_change_is_listed_with_both_acts_until_it_is_decided_or_runs_out(w):
    aid = await _plan(w)
    amid = (await _amend(w, aid)).json()["amendment"]["id"]
    room, mine = await _lists(w)
    for got in (room.json()["plans_waiting"], mine.json()["plans_waiting"]):
        assert [p["id"] for p in got] == [aid] and got[0]["plan"]["halted"] is None
        am = [x for st in got[0]["plan"]["steps"] for x in st["amendments"] if x["status"] == "pending"]
        assert [(x["id"], x["step"], x["old"]["artifact_sha256"], x["new"]["artifact_sha256"], x["reason"]) for x in am] == [
            (amid, 2, SHA[1], NEW, "the script had a typo")]
    await _set(w, "UPDATE chat_approval_amendments SET expires_at = now() - interval '1 minute' WHERE id = :i", i=amid)
    room, mine = await _lists(w)
    assert room.json()["plans_waiting"] == [] and mine.json()["plans_waiting"] == []
    second = (await _amend(w, aid, n=3, ref="amend-ref-0009")).json()["amendment"]["id"]
    assert [p["id"] for p in (await _lists(w))[1].json()["plans_waiting"]] == [aid]
    assert (await _decide(w, aid, second, "deny")).status_code == 200
    room, mine = await _lists(w)
    assert room.json()["plans_waiting"] == [] and mine.json()["plans_waiting"] == []


async def test_a_plan_its_asker_ended_or_that_expired_waits_for_nobody(w):
    aid = await _plan(w)
    assert (await _use(w, aid, 1)).status_code == 200
    assert (await w.c.post(f"/api/v1/chat/approvals/{aid}/steps/1/fail", headers=_runner(w), json={})).status_code == 200
    assert [p["id"] for p in (await _lists(w))[1].json()["plans_waiting"]] == [aid]
    await _set(w, "UPDATE chat_approvals SET plan_withdrawn_at = now() WHERE id = :i", i=aid)
    room, mine = await _lists(w)
    assert room.json()["plans_waiting"] == [] and mine.json()["plans_waiting"] == []
    await _set(w, "UPDATE chat_approvals SET plan_withdrawn_at = NULL, expires_at = now() - interval '1 minute' WHERE id = :i", i=aid)
    room, mine = await _lists(w)
    assert room.json()["plans_waiting"] == [] and mine.json()["plans_waiting"] == []


def _made_from_a_key() -> dict:
    """The owner's session as the admin tools make one from an API key: no key is presented with it."""
    from agentvault_registry import security
    return _h(security.create_access_token(data=security.developer_session_claims(1, from_key=True)))


async def _value(w, sql, **p):
    async with w.mk() as s:
        return (await s.execute(text(sql), p)).scalar_one()


async def test_a_session_made_from_a_key_decides_nothing(w):
    aid = await _plan(w, decide=False)
    body = {"decision": "approve", "approval_ids": [aid]}
    r = await w.c.post(f"/api/v1/chat/conversations/{ROOM}/approvals/decide", headers=_made_from_a_key(), json=body)
    assert r.status_code == 403 and "API key cannot decide" in r.text, r.text
    assert await _value(w, "SELECT status FROM chat_approvals WHERE id = :i", i=aid) == "pending"
    r = await w.c.post(f"/api/v1/chat/conversations/{ROOM}/approvals/decide", headers=_owner(), json=body)
    assert r.status_code == 200 and r.json()["decided"], r.text


async def test_a_session_made_from_a_key_resumes_no_plan(w):
    aid = await _plan(w)
    assert (await _use(w, aid, 1)).status_code == 200
    assert (await w.c.post(f"/api/v1/chat/approvals/{aid}/steps/1/fail", headers=_runner(w), json={})).status_code == 200
    r = await w.c.post(f"/api/v1/chat/approvals/{aid}/resume", headers=_made_from_a_key(), json={})
    assert r.status_code == 403 and "API key cannot resume" in r.text, r.text
    unchanged = "SELECT coalesce(jsonb_array_length(plan_resumes), 0) FROM chat_approvals WHERE id = :i"
    assert await _value(w, unchanged, i=aid) == 0
    r = await w.c.post(f"/api/v1/chat/approvals/{aid}/resume", headers=_owner(), json={})
    assert r.status_code == 200, r.text
    assert await _value(w, unchanged, i=aid) == 1


async def test_a_session_made_from_a_key_decides_no_amendment(w):
    aid = await _plan(w)
    amid = (await _amend(w, aid)).json()["amendment"]["id"]
    r = await _decide(w, aid, amid, headers=_made_from_a_key())
    assert r.status_code == 403 and "API key cannot decide" in r.text, r.text
    assert await _value(w, "SELECT status FROM chat_approval_amendments WHERE id = :i", i=amid) == "pending"
    r = await _decide(w, aid, amid)
    assert r.status_code == 200, r.text


async def test_the_chat_hears_a_key_where_the_session_was_made_from_one(w):
    """The word the room's doors read (roles, another member's settings, the assistant) and a line records."""
    from agentvault_registry import security
    words = []
    for headers in (_owner(), _made_from_a_key()):
        async with w.mk() as s:
            actor = await security.get_current_actor_for_read(db=s, token=headers["Authorization"].split()[1])
        words.append(actor["credential"])
    assert words == ["session", "api_key"]


async def test_a_session_made_from_a_key_creates_no_api_key(w):
    """Both rails that make a developer API key. Whoever holds a key that may mint presents the key itself."""
    from agentvault_registry.routers import auth_secure, developers
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(auth_secure.router, prefix="/api/v1")
    app.include_router(developers.router, prefix="/api/v1")

    async def db():
        async with w.mk() as s:
            yield s
    app.dependency_overrides[get_db] = db
    rails = (("/api/v1/auth/api-keys", "made-by-a-person", 200), ("/api/v1/developers/me/apikeys", {"description": "made by a person"}, 201))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://registry.test") as c:
        for path, body, _made in rails:
            r = await c.post(path, headers=_made_from_a_key(), json=body)
            assert r.status_code == 403 and "cannot create API keys" in r.text, (path, r.status_code, r.text)
        assert await _value(w, "SELECT count(*) FROM developer_api_keys") == 0
        keys = []
        for path, body, made in rails:                                   # a person's own session
            r = await c.post(path, headers=_owner(), json=body)
            assert r.status_code == made, (path, r.status_code, r.text)
            keys.append(r.json()["plain_api_key"])
        for path, body, made in rails:                                   # a "*" key presented itself
            r = await c.post(path, headers=_h(keys[0]), json=body)
            assert r.status_code == made, (path, r.status_code, r.text)
    assert await _value(w, "SELECT count(*) FROM developer_api_keys") == 4



async def test_a_key_whose_scope_is_off_the_list_opens_nothing_where_it_stands_in_the_table(w):
    """90-SM3 (DESIGN_90SM.md C19): the scopes of a key are a list. A key written into the table with a scope the registry does not
    know (as one made before the list could be) opens nothing on the REST API and is no credential on MCP, and the refusal names
    the scope; a '*' key and a 'keys:manage' key on its own routes stand as they were."""
    from agentvault_registry.mcp.auth_bridge import authenticate_mcp_token
    from agentvault_registry.routers import auth_secure
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(auth_secure.router, prefix="/api/v1")

    async def db():
        async with w.mk() as s:
            yield s
    app.dependency_overrides[get_db] = db
    keys = {}
    async with w.mk() as s:
        for name, scopes in (("full", ["*"]), ("keys", ["keys:manage"]), ("old", ["read:public"]), ("mixed", ["mcp:tools", "made:up"])):
            plain = security.generate_secure_api_key()
            s.add(models.DeveloperApiKey(developer_id=1, key_prefix="avreg_", hashed_key=security.hash_api_key(plain),
                                         key_sha256=security.api_key_lookup_hash(plain), description=name, scopes=scopes))
            keys[name] = plain
        await s.commit()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://registry.test") as c:
        for name, want in (("full", 200), ("keys", 200), ("old", 403), ("mixed", 403)):
            r = await c.get("/api/v1/auth/api-keys", headers=_h(keys[name]))
            assert r.status_code == want, (name, r.status_code, r.text)
        r = await c.get("/api/v1/auth/api-keys", headers=_h(keys["old"]))
        assert "does not know (read:public)" in r.text, r.text
        r = await c.get("/api/v1/auth/api-keys", headers=_h(keys["mixed"]))
        assert "does not know (made:up)" in r.text, r.text
        r = await c.post("/api/v1/auth/api-keys", headers=_h(keys["full"]), json={"key_name": "x", "scopes": ["read:public"]})
        assert r.status_code == 422 and "does not know the scope read:public" in r.text, r.text
    async with w.mk() as s:
        ctx = {name: await authenticate_mcp_token(keys[name], s) for name in keys}
    assert ctx["full"].auth_type == "developer" and ctx["full"].developer_id == 1
    assert [ctx[n].auth_type for n in ("keys", "old", "mixed")] == ["anonymous"] * 3
    assert await _value(w, "SELECT count(*) FROM developer_api_keys") == 4
