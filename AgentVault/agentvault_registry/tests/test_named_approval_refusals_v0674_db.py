"""V0674 74-RE (order gwo_601d55010ee538c68940b2de; 73-P9's sandbox walk, session-volume, work room seq 1342): a payment or a treasury draw that
NAMES an approval which does not release it records its refusal. On a REAL PostgreSQL through the REAL hold (services/pack_rules, the agents' and
the members' paths) and the REAL approval routes (73-P2's and 74-RA's harnesses).

Measured on 74-RA's tip: a named approval that does not release the act (none by that id in the organization, another act's, denied, not yet
decided, used meanwhile) raised the held refusal and wrote no org_compliance_events row, so the pack's counts and the signed report left them out.

Pinned: each such refusal writes ONE `refused` row on approval_thresholds (the act's sha, the named approval's id, a reason word, the actor), on its
own session; the same act refused again for the same reason writes no second row (its Idempotency-Key is in the act's sha); the pack's counts and
the report's decisions count them; a release writes none; a hold's own approval found by the act's key (not named) writes none; and a failed
write never changes the refusal the caller gets.

RED before: no `refused` row anywhere. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import datetime as dt
import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import chat_approvals as ca  # noqa: E402
from agentvault_registry.services import pack_rules as pr  # noqa: E402
from tests.test_member_draw_approval_v0674_db import MEMBER, _draw  # noqa: E402
from tests.test_pack_hold_v0673_db import ORG, PAYER, _approve, _pay, world  # noqa: E402,F401  (`world` is 73-P2's fixture)
from tests.test_room_org_approvals_v0670_db import Caller  # noqa: E402


def _aid(e):
    assert isinstance(e, HTTPException) and e.status_code == 409, e
    return e.detail["blockers"][0].get("approval_id")


async def _refused(w):
    async with w.mk() as s:
        rows = (await s.execute(select(models.OrgComplianceEvent).where(models.OrgComplianceEvent.outcome == "refused")
                                .order_by(models.OrgComplianceEvent.id))).scalars().all()
    return [(r.rule, r.approval_id, (r.detail or {}).get("reason"), r.actor, r.act_sha256) for r in rows]


async def _reject(w, aid):
    r = await Caller(w.mk).as_dev(1).call("POST", f"/conversations/{w.room}/approvals/decide", {"approval_ids": [aid], "decision": "deny"})
    assert r.status_code == 200, r.text


async def _used_approval(w):
    """An approval asked by act k-1 (500), approved, and used by that act's retry."""
    aid = _aid(await _pay(w, 500, key="k-1"))
    await _approve(w, aid)
    assert await _pay(w, 500, key="k-1") is None
    return aid


@pytest.mark.asyncio
async def test_an_id_the_organization_has_no_approval_by_records_its_refusal(world):
    w = world
    e = await _pay(w, 500, key="k-1", approval="apr_" + "0" * 32)
    assert "has no approval by that id" in e.detail["message"], e.detail                   # the refusal itself is as before
    [(rule, aid, why, actor, sha)] = await _refused(w)                                       # red before: no row
    assert (rule, aid, why, actor) == ("approval_thresholds", "apr_" + "0" * 32, "not_this_organization", PAYER) and sha


@pytest.mark.asyncio
async def test_another_organizations_approval_records_its_refusal(world):
    w = world
    aid = _aid(await _pay(w, 500, key="k-1"))
    async with w.mk() as s:
        s.add(models.Organization(id="org-b", name="Firm B", slug="firm-b", owner_id=1, is_active=True, settings={}))
        await s.flush()
        await s.execute(text("UPDATE chat_approvals SET org_id = 'org-b' WHERE id = :a"), {"a": aid})
        await s.commit()
    await _pay(w, 500, key="k-2", approval=aid)
    assert [(a, why) for _r, a, why, _x, _s in await _refused(w)] == [(aid, "not_this_organization")]


@pytest.mark.asyncio
async def test_another_acts_approval_records_its_refusal(world):
    w = world
    aid = await _used_approval(w)
    e = await _pay(w, 500, key="k-2", approval=aid)                                          # 73-P9's 4.7: a second payment naming the used one
    assert "names another act" in e.detail["message"]
    assert [(a, why) for _r, a, why, _x, _s in await _refused(w)] == [(aid, "another_act")]


@pytest.mark.asyncio
async def test_a_denied_and_an_undecided_approval_record_their_refusals(world):
    w = world
    pending = _aid(await _pay(w, 500, key="k-1"))
    await _pay(w, 500, key="k-1", approval=pending)                                          # named, not decided yet
    rejected = _aid(await _pay(w, 600, key="k-2"))
    await _reject(w, rejected)
    await _pay(w, 600, key="k-2", approval=rejected)                                         # named, denied
    assert [(a, why) for _r, a, why, _x, _s in await _refused(w)] == [(pending, "pending"), (rejected, "denied")]


@pytest.mark.asyncio
async def test_an_approval_used_meanwhile_records_its_refusal(world, monkeypatch):
    w = world
    aid = _aid(await _pay(w, 500, key="k-1"))
    await _approve(w, aid)

    async def _lost(*a, **k):
        return None                                                                          # another request used it between the read and the write
    monkeypatch.setattr(ca, "mark_consumed", _lost)
    e = await _pay(w, 500, key="k-1", approval=aid)
    assert "was used or changed meanwhile" in e.detail["message"]
    assert [(a, why) for _r, a, why, _x, _s in await _refused(w)] == [(aid, "used_meanwhile")]


@pytest.mark.asyncio
async def test_the_same_act_refused_again_writes_no_second_row(world):
    w = world
    named = "apr_" + "1" * 32
    for _ in range(3):
        await _pay(w, 500, key="k-1", approval=named)                                        # the same act (its key is in the sha)
    assert len(await _refused(w)) == 1
    await _pay(w, 500, key="k-2", approval=named)                                            # another act: its own row
    assert len(await _refused(w)) == 2


@pytest.mark.asyncio
async def test_a_release_and_the_holds_own_approval_found_by_the_key_write_no_refusal(world):
    w = world
    aid = _aid(await _pay(w, 500, key="k-1"))
    assert _aid(await _pay(w, 500, key="k-1")) == aid                                        # not named: the hold's own, not yet decided
    await _approve(w, aid)
    assert await _pay(w, 500, key="k-1", approval=aid) is None                               # named and released
    assert await _refused(w) == []
    async with w.mk() as s:
        outcomes = [o for (o,) in (await s.execute(text("SELECT outcome FROM org_compliance_events ORDER BY id"))).all()]
    assert outcomes == ["held", "released"]


@pytest.mark.asyncio
async def test_the_counts_and_the_report_count_the_refusals(world):
    w = world
    from agentvault_registry.services import pack_report
    aid = await _used_approval(w)
    await _pay(w, 500, key="k-2", approval=aid)
    await _pay(w, 500, key="k-3", approval="apr_" + "2" * 32)
    async with w.mk() as s:
        org = await s.get(models.Organization, ORG)
        view = await pr.compliance_view(s, ORG, org.settings)
        now = dt.datetime.now(dt.timezone.utc)
        report = await pack_report.decisions_section(s, ORG, "board", now - dt.timedelta(days=1), now + dt.timedelta(minutes=1))
    assert view["counts"]["approval_thresholds"]["refused"] == 2, view["counts"]               # red before: 0
    refused = [c for c in report["counts"] if c["outcome"] == "refused"]
    assert sum(c["count"] for c in refused) == 2 and {c["rule"] for c in refused} == {"approval_thresholds"}, report


@pytest.mark.asyncio
async def test_a_failed_refusal_write_never_changes_the_refusal(world, monkeypatch):
    w = world
    named = "apr_" + "3" * 32
    before = (await _pay(w, 500, key="k-1", approval=named)).detail
    real = pr.record_event

    async def _broken(db, **kw):
        if kw.get("outcome") == "refused":
            raise RuntimeError("the event row could not be written")
        return await real(db, **kw)
    monkeypatch.setattr(pr, "record_event", _broken)
    after = await _pay(w, 500, key="k-2", approval=named)
    assert isinstance(after, HTTPException) and after.status_code == 409
    assert after.detail["blockers"][0]["approval_id"] == before["blockers"][0]["approval_id"] == named
    assert len(await _refused(w)) == 1                                                       # only the first act's row


@pytest.mark.asyncio
async def test_a_members_draw_naming_an_approval_that_does_not_release_it_records_its_refusal(world):
    w = world
    _st_aid = (await _draw(w, 500, key="k-m1")).detail["blockers"][0]["approval_id"]
    await _draw(w, 500, key="k-m1", approval="apr_" + "4" * 32)                               # an id the organization has none by
    await _approve(w, _st_aid)
    assert await _draw(w, 500, key="k-m1") is None                                           # released, used by the member
    await _draw(w, 500, key="k-m2", approval=_st_aid)                                        # another draw naming the used one
    rows = await _refused(w)
    assert [(a, why, actor) for _r, a, why, actor, _s in rows] == [("apr_" + "4" * 32, "not_this_organization", f"developer:{MEMBER}"),
                                                                   (_st_aid, "another_act", f"developer:{MEMBER}")], rows
