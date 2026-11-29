"""77-P1 on a REAL Postgres (DESIGN_2026-11-25_APPROVAL_PLANS.md, part P1): approval plans through the routes and the one-statement writes.

The bracket of the design's proof P6, here on a throwaway store: a plan of four steps (a switch, an act, a publish, the restore) asked by
an agent, decided once by the organization's owner, each step opened once; a forced failure halts it, the restore still opens out of
order, the owner's signed resume reopens the failed step, the rest follows. Then: two runners racing for one step open one act; expiry
(a step refuses, the restore opens for an hour, then the owner is told once); the decider losing the right; the asker ending the plan;
the switch off; and rule 3 in the one-statement write itself (mark_consumed never opens a plan row, even one carrying an artifact).
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE. Red before: no plan, no table.
"""
from __future__ import annotations

import asyncio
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


async def test_the_bracket_a_failure_halts_the_restore_opens_the_resume_reopens(w):
    aid = await _plan(w)
    r = await w.c.get(f"/api/v1/chat/approvals/{aid}", headers=_owner())
    assert r.json()["plan"]["steps"][3]["kind"] == "restore" and r.json()["facts"]["steps"][0]["artifact_sha256"] == SHA[0]
    assert (await _use(w, aid, 2)).status_code == 409                                     # out of order
    one = await w.c.post(f"/api/v1/chat/approvals/{aid}/consume", headers=_runner(w),      # rule 3: the plan as a single act
                         json={"act_label": "the whole plan", "act_sha256": SHA[0], "production": False})
    assert one.status_code == 409 and "is a plan of 4 steps" in one.text
    assert (await _use(w, aid, 1)).status_code == 200
    again = await _use(w, aid, 1)
    assert again.status_code == 409 and "already used: it opened 'step 1'" in again.text
    assert (await _use(w, aid, 2)).status_code == 200
    f = await w.c.post(f"/api/v1/chat/approvals/{aid}/steps/2/fail", headers=_runner(w), json={"note": "timed out"})
    assert f.status_code == 200 and f.json()["approval"]["plan"]["halted"]["step"] == 2, f.text
    assert (await w.c.post(f"/api/v1/chat/approvals/{aid}/steps/2/fail", headers=_runner(w), json={})).json()["already"] is True
    halted = await _use(w, aid, 3)
    assert halted.status_code == 409 and "halted since step 2 failed" in halted.text
    assert (await _use(w, aid, 4)).status_code == 200                                     # the restore, out of order, while halted
    assert await _states(w, aid) == ["used", "failed", "waiting", "used"]
    res = await w.c.post(f"/api/v1/chat/approvals/{aid}/resume", headers=_owner(), json={"note": "try once more"})
    assert res.status_code == 200, res.text
    st = res.json()["statement"]
    assert st["failed_step"]["step"] == 2 and st["failed_step"]["used_act"] == "step 2" and st["failed_step"]["failure_note"] == "timed out"
    assert res.json()["approval"]["plan"]["halted"] is None and res.json()["approval"]["plan"]["resumes"] == 1
    assert (await _use(w, aid, 2)).status_code == 200 and (await _use(w, aid, 3)).status_code == 200
    assert await _states(w, aid) == ["used", "used", "used", "used"]
    async with w.mk() as s:
        acts = sorted(r[0] for r in (await s.execute(text(
            "SELECT action FROM security_audit_logs WHERE target_id = :a"), {"a": aid})).all())
    assert acts.count("chat.approval.step_used") == 5 and "chat.approval.step_failed" in acts and "chat.approval.plan_resumed" in acts


async def test_two_runners_racing_for_one_step_open_one_act(w):
    aid = await _plan(w)
    a, b = await asyncio.gather(_use(w, aid, 1), _use(w, aid, 1))
    assert sorted((a.status_code, b.status_code)) == [200, 409]
    async with w.mk() as s:
        n = (await s.execute(text("SELECT count(*) FROM chat_approval_steps WHERE approval_id = :a AND state = 'used'"),
                             {"a": aid})).scalar_one()
    assert n == 1


async def test_after_expiry_a_step_refuses_the_restore_opens_for_an_hour_then_the_owner_is_told_once(w):
    aid = await _plan(w)
    assert (await _use(w, aid, 1)).status_code == 200
    await _set(w, "UPDATE chat_approvals SET expires_at = now() - interval '10 minutes' WHERE id = :a", a=aid)
    late = await _use(w, aid, 2)
    assert late.status_code == 409 and "expired" in late.text
    await _set(w, "UPDATE chat_approvals SET expires_at = now() - interval '2 hours' WHERE id = :a", a=aid)
    closed = await _use(w, aid, 4)
    assert closed.status_code == 409 and "restore window" in closed.text
    told = []

    async def notify(kind, devs, **k):
        told.append((kind, devs))
    async with w.mk() as s:
        assert await ca.notify_unused_restores(s, await ca.db_now(s), notify=notify) == 1
    async with w.mk() as s:
        assert await ca.notify_unused_restores(s, await ca.db_now(s), notify=notify) == 0
    assert told == [("chat.plan_restore_unused", [1])]


async def test_a_restore_after_expiry_within_the_hour_opens_even_with_steps_never_run(w):
    aid = await _plan(w)
    assert (await _use(w, aid, 1)).status_code == 200            # the switch ran; steps 2 and 3 never did
    await _set(w, "UPDATE chat_approvals SET expires_at = now() - interval '10 minutes' WHERE id = :a", a=aid)
    assert (await _use(w, aid, 4)).status_code == 200


async def test_a_step_after_the_decider_lost_the_right_is_refused(w):
    aid = await _plan(w)
    assert len((await w.c.get(f"/api/v1/chat/approvals/{aid}", headers=_owner())).json()["plan"]["steps"]) == 4
    await _set(w, "UPDATE organizations SET owner_id = 3 WHERE id = 'org-p'")
    await _set(w, "UPDATE organization_members SET role = 'member' WHERE developer_id = 1")
    r = await _use(w, aid, 1)
    assert r.status_code == 403 and "no longer owns this organization" in r.text


async def test_the_asker_ends_the_plan_its_steps_refuse_its_restore_opens(w):
    aid = await _plan(w)
    assert (await _use(w, aid, 1)).status_code == 200
    e = await w.c.post(f"/api/v1/chat/approvals/{aid}/withdraw", headers=_runner(w))
    assert e.status_code == 200 and e.json()["ended"] is True, e.text
    assert "ended this plan" in (await _use(w, aid, 2)).text
    assert (await _use(w, aid, 4)).status_code == 200


async def test_switched_off_no_plan_is_asked_and_only_a_restore_opens(w, monkeypatch):
    aid = await _plan(w)
    monkeypatch.setenv("CHAT_APPROVAL_PLANS", "off")
    r = await w.c.post(f"/api/v1/chat/conversations/{ROOM}/approvals", headers=_runner(w),
                       json={"client_ref": "plan-ref-0002", "title": "another", "steps": BRACKET})
    assert r.status_code == 501
    assert "switched off" in (await _use(w, aid, 1)).text
    assert (await _use(w, aid, 4)).status_code == 200            # the plan cannot go on: its restore opens out of order


async def test_rule_3_in_the_one_statement_write_and_the_control_of_a_single_act(w):
    aid = await _plan(w)
    await _set(w, "UPDATE chat_approvals SET artifact_sha256 = :s WHERE id = :a", s=SHA[0], a=aid)    # as if a writer named an act
    async with w.mk() as s:
        assert await ca.mark_consumed(s, aid, agent_did=RUN, act_label="whole plan", act_sha256=SHA[0]) is None
    single = await w.c.post(f"/api/v1/chat/conversations/{ROOM}/approvals", headers=_runner(w),
                            json={"client_ref": "single-ref-0001", "title": "one act", "artifact_sha256": SHA[5]})
    sid = single.json()["approval"]["id"]
    await w.c.post(f"/api/v1/chat/conversations/{ROOM}/approvals/decide", headers=_owner(), json={"decision": "approve", "approval_ids": [sid]})
    as_step = await w.c.post(f"/api/v1/chat/approvals/{sid}/consume", headers=_runner(w),
                             json={"act_label": "one", "act_sha256": SHA[5], "production": False, "step": 1})
    assert as_step.status_code == 409 and "opens one act, not steps" in as_step.text
    ok = await w.c.post(f"/api/v1/chat/approvals/{sid}/consume", headers=_runner(w),
                        json={"act_label": "one", "act_sha256": SHA[5], "production": False})
    assert ok.status_code == 200, ok.text


# ── mark_step_used on its own (session-lead's review of eb5c39b71): the ONE UPDATE is the belt under the lock and step_refusal, so
# each of its conditions is tested directly. Every case returns None and writes nothing; each goes red with its condition removed. ──

async def _direct(w, aid, n, *, sha=None, agent=RUN):
    async with w.mk() as s:
        got = await ca.mark_step_used(s, aid, n, agent_did=agent, act_label=f"direct {n}", act_sha256=sha or SHA[n - 1],
                                      now=await ca.db_now(s))
        await s.commit()
    return got


async def _uses(w, aid):
    async with w.mk() as s:
        return [tuple(r) for r in (await s.execute(text(
            "SELECT step, state, used_act FROM chat_approval_steps WHERE approval_id = :a ORDER BY step"), {"a": aid})).all()]


async def test_the_write_refuses_a_step_already_used(w):
    aid = await _plan(w)
    assert (await _use(w, aid, 1)).status_code == 200
    before = await _uses(w, aid)
    assert await _direct(w, aid, 1) is None and await _uses(w, aid) == before          # step 1 keeps the act it opened


async def test_the_write_refuses_a_step_whose_earlier_step_waits_in_an_ordered_plan(w):
    aid = await _plan(w)
    before = await _uses(w, aid)
    assert await _direct(w, aid, 2) is None and await _uses(w, aid) == before


async def test_the_write_refuses_an_ordinary_step_of_a_halted_plan(w):
    aid = await _plan(w, ordered=False)                    # unordered: only the halt can refuse it
    await _set(w, "UPDATE chat_approvals SET plan_halted_at = now(), plan_halted_step = 1 WHERE id = :a", a=aid)
    before = await _uses(w, aid)
    assert await _direct(w, aid, 2) is None and await _uses(w, aid) == before


async def test_the_write_refuses_an_ordinary_step_of_an_ended_plan(w):
    aid = await _plan(w, ordered=False)
    await _set(w, "UPDATE chat_approvals SET plan_withdrawn_at = now() WHERE id = :a", a=aid)
    before = await _uses(w, aid)
    assert await _direct(w, aid, 2) is None and await _uses(w, aid) == before


async def test_the_write_refuses_a_step_past_the_runners_margin(w):
    aid = await _plan(w)
    await _set(w, "UPDATE chat_approvals SET expires_at = now() + interval '10 minutes' WHERE id = :a", a=aid)
    before = await _uses(w, aid)
    assert await _direct(w, aid, 1) is None and await _uses(w, aid) == before


async def test_the_write_refuses_another_acts_sha256(w):
    aid = await _plan(w)
    before = await _uses(w, aid)
    assert await _direct(w, aid, 1, sha=SHA[7]) is None and await _uses(w, aid) == before


async def test_the_write_refuses_another_agent(w):
    aid = await _plan(w)
    before = await _uses(w, aid)
    assert await _direct(w, aid, 1, agent="did:theprotocol:someone-else") is None and await _uses(w, aid) == before


async def test_the_write_refuses_a_restore_after_its_window(w):
    aid = await _plan(w, ordered=False)
    await _set(w, "UPDATE chat_approvals SET expires_at = now() - interval '2 hours' WHERE id = :a", a=aid)
    before = await _uses(w, aid)
    assert await _direct(w, aid, 4) is None and await _uses(w, aid) == before


async def test_the_write_refuses_a_plan_not_approved(w):
    aid = await _plan(w, decide=False)
    before = await _uses(w, aid)
    assert await _direct(w, aid, 1) is None and await _uses(w, aid) == before


async def test_control_the_write_opens_a_waiting_step_and_a_restore_of_a_halted_plan(w):
    aid = await _plan(w)
    assert await _direct(w, aid, 1) is not None
    await _set(w, "UPDATE chat_approvals SET plan_halted_at = now(), plan_halted_step = 1 WHERE id = :a", a=aid)
    assert await _direct(w, aid, 4) is not None                                       # out of order: the plan cannot go on
    assert [u[:2] for u in await _uses(w, aid)] == [(1, "used"), (2, "waiting"), (3, "waiting"), (4, "used")]


async def test_a_plan_is_approved_by_itself_never_in_a_batch(w):
    # V0678 77-P3: approve all leaves a plan alone; the registry refuses one approved in a batch, and decides nothing
    aid = await _plan(w, decide=False)
    one = await w.c.post(f"/api/v1/chat/conversations/{ROOM}/approvals", headers=_runner(w),
                         json={"client_ref": "single-ref-0009", "title": "one act", "artifact_sha256": SHA[8]})
    sid = one.json()["approval"]["id"]
    r = await w.c.post(f"/api/v1/chat/conversations/{ROOM}/approvals/decide", headers=_owner(),
                       json={"decision": "approve", "approval_ids": [sid, aid]})
    assert r.status_code == 409 and "approved by itself" in r.text, r.text
    async with w.mk() as s:
        st = dict((await s.execute(text("SELECT id, status FROM chat_approvals WHERE id IN (:a, :b)"), {"a": aid, "b": sid})).all())
    assert st == {aid: "pending", sid: "pending"}
    alone = await w.c.post(f"/api/v1/chat/conversations/{ROOM}/approvals/decide", headers=_owner(),
                           json={"decision": "approve", "approval_ids": [aid]})
    assert alone.status_code == 200 and alone.json()["decided"], alone.text
    assert (await w.c.post(f"/api/v1/chat/conversations/{ROOM}/approvals/decide", headers=_owner(),
                           json={"decision": "deny", "approval_ids": [sid]})).status_code == 200

# ── session-tester's second review of 77-P1: a resume names ONE failed step and reopens that one alone ──

async def _fail(w, aid, n):
    r = await w.c.post(f"/api/v1/chat/approvals/{aid}/steps/{n}/fail", headers=_runner(w), json={"note": f"step {n} failed"})
    assert r.status_code == 200, r.text
    return r


async def _resume(w, aid):
    r = await w.c.post(f"/api/v1/chat/approvals/{aid}/resume", headers=_owner(), json={})
    assert r.status_code == 200, r.text
    return r.json()


async def _halt(w, aid):
    async with w.mk() as s:
        return (await s.execute(text("SELECT plan_halted_step FROM chat_approvals WHERE id = :a"), {"a": aid})).scalar_one()


async def test_a_resume_reopens_the_step_it_names_and_the_plan_halts_again_at_another_failed_one(w):
    aid = await _plan(w)                                    # ordered, the bracket
    assert (await _use(w, aid, 1)).status_code == 200 and (await _use(w, aid, 2)).status_code == 200
    await _fail(w, aid, 2)                                  # halts at 2
    await _fail(w, aid, 1)                                  # a second failure keeps the first halt
    first = await _resume(w, aid)
    assert first["statement"]["failed_step"]["step"] == 2
    assert await _states(w, aid) == ["failed", "waiting", "waiting", "waiting"] and await _halt(w, aid) == 1
    again = await _use(w, aid, 1)
    assert again.status_code == 409 and "step 1 failed" in again.text            # never opened a second time unnamed
    second = await _resume(w, aid)
    assert second["statement"]["failed_step"]["step"] == 1 and await _halt(w, aid) is None
    assert (await _use(w, aid, 1)).status_code == 200 and (await _use(w, aid, 2)).status_code == 200


async def test_the_same_in_an_unordered_plan(w):
    aid = await _plan(w, ordered=False)
    assert (await _use(w, aid, 1)).status_code == 200 and (await _use(w, aid, 3)).status_code == 200
    await _fail(w, aid, 1)
    await _fail(w, aid, 3)
    await _resume(w, aid)                                   # names step 1
    assert await _states(w, aid) == ["waiting", "waiting", "failed", "waiting"] and await _halt(w, aid) == 3
    assert (await _use(w, aid, 3)).status_code == 409


async def test_an_unstarted_plans_restore_raises_no_notice_and_a_started_ones_does(w):
    told = []

    async def notify(kind, devs, **k):
        told.append(kind)
    unstarted = await _plan(w, ref="plan-ref-0101")
    started = await _plan(w, ref="plan-ref-0102")
    assert (await _use(w, started, 1)).status_code == 200
    for aid in (unstarted, started):
        await _set(w, "UPDATE chat_approvals SET expires_at = now() - interval '2 hours' WHERE id = :a", a=aid)
    async with w.mk() as s:
        assert await ca.notify_unused_restores(s, await ca.db_now(s), notify=notify) == 1
    async with w.mk() as s:
        rows = dict((await s.execute(text("SELECT id, plan_restore_noticed_at IS NOT NULL FROM chat_approvals "
                                          "WHERE id IN (:a, :b)"), {"a": unstarted, "b": started})).all())
    assert told == ["chat.plan_restore_unused"] and rows == {unstarted: False, started: True}


async def test_a_bracket_run_failed_resumed_then_abandoned_is_still_told(w):
    # session-tester's re-check (2823): the resume reset the step to waiting, so "a step was used" alone would miss this bracket
    told = []

    async def notify(kind, devs, **k):
        told.append(kind)
    aid = await _plan(w, ref="plan-ref-0103")
    assert (await _use(w, aid, 1)).status_code == 200
    await _fail(w, aid, 1)
    await _resume(w, aid)
    assert await _states(w, aid) == ["waiting", "waiting", "waiting", "waiting"]       # nothing reads used any more
    await _set(w, "UPDATE chat_approvals SET expires_at = now() - interval '2 hours' WHERE id = :a", a=aid)
    async with w.mk() as s:
        assert await ca.notify_unused_restores(s, await ca.db_now(s), notify=notify) == 1
    assert told == ["chat.plan_restore_unused"]
