"""V0674 74-RB (order gwo_41101b8eeaa0f7803e858095; V0674 row 16, session-lead's nit on 73-P4): the organization retention sweep deletes in batches,
on a REAL PostgreSQL through the REAL sweep (background_tasks/audit_retention_worker.purge_org_windows; 73-P4's harness).

Measured on V0673: purge_org_windows deleted an organization's org_compliance_events past its audit_log_days in ONE unbounded DELETE, so a large
organization on its first enforce run could hold a long lock and a long transaction (its own security audit rows were already batched).

Pinned: every delete the sweep makes runs in bounded batches, one short transaction each, under a per-run cap; the next run continues where it
stopped, and a run that stopped at the cap says which of its deletes did. Shadow still only counts, and counts the same total the enforce runs
delete; off still reads nothing (73-P4's tests, unchanged).

RED before: the first run deleted every old event at once, in one statement past the batch.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import datetime as dt
import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import audit_retention_worker as arw  # noqa: E402
from tests.test_pack_audit_retention_v0673_db import MINE, NOW, ORG, world  # noqa: E402,F401  (`world` is 73-P4's fixture)

OLD_EVENTS, OLD_AUDIT = 7, 5          # past the organization's 90-day window
BATCH, CAP = 2, 2                     # rows per DELETE, DELETEs per run (and per delete loop)


async def seed(mk):
    async with mk() as s:
        aware_now = dt.datetime.now(dt.timezone.utc)
        for i in range(OLD_EVENTS):
            s.add(models.OrgComplianceEvent(org_id=ORG, rule="approval_thresholds", pack="supervisor", outcome="held",
                                            at=aware_now - dt.timedelta(days=100 + i)))
        s.add(models.OrgComplianceEvent(org_id=ORG, rule="approval_thresholds", pack="supervisor", outcome="held",
                                        at=aware_now - dt.timedelta(days=30)))                        # inside the window: kept
        for i in range(OLD_AUDIT):
            await s.execute(text(
                "INSERT INTO security_audit_logs (id, timestamp, event_type, actor_type, actor_id, target_type, target_id, action, outcome, "
                "severity) VALUES (:id, :ts, 'token_exchange_request', 'agent', :ai, 'transfer', 'x', 'test', 'success', 'info')"),
                {"id": f"mine-old-{i}", "ts": NOW - dt.timedelta(days=100 + i), "ai": MINE})
        await s.commit()


async def counts(mk):
    async with mk() as s:
        events = (await s.execute(text("SELECT count(*) FROM org_compliance_events WHERE org_id = :o"), {"o": ORG})).scalar_one()
        audit = (await s.execute(text("SELECT count(*) FROM security_audit_logs WHERE actor_id = :d"), {"d": MINE})).scalar_one()
    return int(events), int(audit)


async def sweep(mk):
    async with mk() as s:
        return (await arw.purge_org_windows(s, batch=BATCH, max_batches=CAP)).get(ORG)


@pytest.mark.asyncio
async def test_a_window_larger_than_one_batch_is_deleted_across_runs(world):
    await seed(world)
    first = await sweep(world)
    assert (first["events"], first["audit"]) == (BATCH * CAP, BATCH * CAP), first          # red before: every old event in the first run
    assert await counts(world) == (1 + OLD_EVENTS - BATCH * CAP, OLD_AUDIT - BATCH * CAP)
    second = await sweep(world)
    assert (second["events"], second["audit"]) == (OLD_EVENTS - BATCH * CAP, OLD_AUDIT - BATCH * CAP), second
    assert await counts(world) == (1, 0)                                                     # the window's row stays
    third = await sweep(world)
    assert (third["events"], third["audit"]) == (0, 0) and "capped" not in third


@pytest.mark.asyncio
async def test_the_per_run_cap_holds_and_the_run_says_which_delete_stopped_at_it(world):
    await seed(world)
    first = await sweep(world)
    assert first["capped"] == ["audit", "events"], first                                   # the next run continues them
    second = await sweep(world)
    assert "capped" not in second, second                                                  # drained under the cap: nothing said


@pytest.mark.asyncio
async def test_each_delete_is_bounded_by_the_batch_and_commits_on_its_own(world):
    await seed(world)
    trail = []
    async with world() as s:
        real_execute, real_commit = s.execute, s.commit

        async def execute(stmt, *a, **k):
            res = await real_execute(stmt, *a, **k)
            if str(stmt).lstrip().upper().startswith("DELETE"):
                trail.append(("delete", res.rowcount))
            return res

        async def commit():
            trail.append(("commit", None))
            return await real_commit()
        s.execute, s.commit = execute, commit
        await arw.purge_org_windows(s, batch=BATCH, max_batches=CAP)
    deletes = [n for kind, n in trail if kind == "delete"]
    assert deletes and all(n <= BATCH for n in deletes), trail                              # red before: one DELETE of all 7 events
    # the cap per delete loop, not one more: audit and events each stop at the cap; every other ORG_TABLES table (the V0674 cut adds
    # 74-X25's org_card_exports, unseeded here) makes one empty batch and stops
    assert len(deletes) == 2 * CAP + (len(arw.ORG_TABLES) - 1), trail
    for i, (kind, _n) in enumerate(trail):
        if kind == "delete":
            assert trail[i + 1][0] == "commit", trail                                       # one short transaction each


@pytest.mark.asyncio
async def test_shadow_counts_the_same_total_the_enforce_runs_delete(world, monkeypatch):
    await seed(world)
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "shadow")
    shadow = await sweep(world)
    assert shadow["mode"] == "shadow" and (shadow["events"], shadow["audit"]) == (OLD_EVENTS, OLD_AUDIT), shadow
    assert "capped" not in shadow and await counts(world) == (1 + OLD_EVENTS, OLD_AUDIT)    # counted, nothing deleted
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")
    total = {"events": 0, "audit": 0}
    for _ in range(4):
        run = await sweep(world)
        total = {k: total[k] + run[k] for k in total}
    assert total == {"events": shadow["events"], "audit": shadow["audit"]}, total
