"""90-KL: the administrators' page of reports about bundles. The list names the reporter and the bundle's maker each in their own
field, and hiding, showing again and closing a report are kept in the administrators' record with who, which and why.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE."""
from __future__ import annotations

import json
import os
import uuid
from types import SimpleNamespace

import pytest

DB = os.environ.get("ORGS_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import bundles_admin as ba  # noqa: E402
from agentvault_registry.security_oauth import audit_logger  # noqa: E402

MAKER, REPORTER, ADMIN = 1, 2, 3
TABLES = (  # migration 0075's two tables, the columns the three routes read and write
    "CREATE TABLE agent_bundles (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), name varchar(160) NOT NULL, slug varchar(160), "
    "source_dev_id integer REFERENCES developers(id), visibility varchar(16) NOT NULL DEFAULT 'private', "
    "is_official boolean NOT NULL DEFAULT false, is_hidden boolean NOT NULL DEFAULT false, updated_at timestamptz NOT NULL DEFAULT now())",
    "CREATE TABLE bundle_reports (id bigserial PRIMARY KEY, bundle_id uuid NOT NULL REFERENCES agent_bundles(id), "
    "reporter_dev_id integer NOT NULL REFERENCES developers(id), reason_code varchar(40) NOT NULL, comment text, "
    "resolved_at timestamptz, resolved_by_dev_id integer REFERENCES developers(id), resolution varchar(40), "
    "created_at timestamptz NOT NULL DEFAULT now())")


@pytest.fixture
async def world():
    engine = create_async_engine(DB, pool_size=4)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        values = ", ".join(f"'{e.value}'" for e in audit_logger.SecurityEventType)
        await conn.execute(text(f"CREATE TYPE security_event_type AS ENUM ({values})"))
        await conn.run_sync(audit_logger.Base.metadata.create_all)
        for ddl in TABLES:
            await conn.execute(text(ddl))
    mk = async_sessionmaker(engine, expire_on_commit=False)
    bundle = str(uuid.uuid4())
    async with mk() as s:
        for i, name in ((MAKER, "maker"), (REPORTER, "reporter"), (ADMIN, "root")):
            s.add(models.Developer(id=i, name=name, email=f"{name}@kl.test", hashed_password="x", handle=name))
        await s.flush()
        await s.execute(text("INSERT INTO agent_bundles (id, name, slug, source_dev_id, visibility) "
                             "VALUES (CAST(:i AS uuid), 'Ledger helper', 'ledger-helper', :m, 'public')"), {"i": bundle, "m": MAKER})
        await s.execute(text("INSERT INTO bundle_reports (bundle_id, reporter_dev_id, reason_code, comment) "
                             "VALUES (CAST(:i AS uuid), :r, 'spam', 'sends the same line again and again')"),
                        {"i": bundle, "r": REPORTER})
        await s.commit()
    yield SimpleNamespace(mk=mk, bundle=bundle, admin=SimpleNamespace(id=ADMIN))
    await engine.dispose()


async def _record(world):
    async with world.mk() as s:
        rows = (await s.execute(text(
            "SELECT action, actor_id, target_type, target_id, details FROM security_audit_logs ORDER BY timestamp, action"))).all()
    return [(r[0], str(r[1]), r[2], r[3], json.loads(r[4]) if isinstance(r[4], str) else r[4]) for r in rows]


async def test_the_list_names_the_reporter_and_the_maker_each_in_its_own_field(world):
    async with world.mk() as db:
        out = await ba.list_reports(status_filter="all", limit=50, offset=0, _admin=None, db=db)
    (row,) = out["reports"]
    assert (row["reporter_dev_id"], row["reporter_email"]) == (REPORTER, "reporter@kl.test")
    assert row["bundle"]["source_dev_id"] == MAKER
    assert (row["bundle"]["name"], row["bundle"]["slug"], row["bundle"]["visibility"], row["bundle"]["is_official"],
            row["bundle"]["is_hidden"], row["reason_code"], row["comment"]) == (
        "Ledger helper", "ledger-helper", "public", False, False, "spam", "sends the same line again and again")


async def test_closing_a_report_keeps_the_note_in_the_administrators_record(world):
    async with world.mk() as db:
        (report,) = (await db.execute(text("SELECT id FROM bundle_reports"))).one()
        out = await ba.dismiss_report(report_id=report, body=ba.DismissRequest(resolution="no_action", note="looked: it is a test run"),
                                      current_admin=world.admin, db=db)
        assert out == {"ok": True, "dismissed": True}
    ((action, actor, ttype, tid, details),) = await _record(world)
    assert (action, actor, ttype, tid) == ("admin.bundle.report_dismissed", str(ADMIN), "bundle_report", str(report))
    assert (details["note"], details["resolution"], details["bundle_id"]) == ("looked: it is a test run", "no_action", world.bundle)
    async with world.mk() as db:                                    # a second close changes nothing and records nothing
        again = await ba.dismiss_report(report_id=report, body=ba.DismissRequest(resolution="other"), current_admin=world.admin, db=db)
    assert again == {"ok": True, "already_resolved": True} and len(await _record(world)) == 1


async def test_hiding_and_showing_again_are_recorded_and_a_press_that_changes_nothing_is_not(world):
    reason = "asked for by the reporter, a long reason that the report's own column would cut off"
    async with world.mk() as db:
        assert (await ba.hide_bundle(bundle_id=world.bundle, body=ba.HideRequest(reason=reason), current_admin=world.admin, db=db))["hidden"]
    async with world.mk() as db:
        assert (await ba.hide_bundle(bundle_id=world.bundle, body=ba.HideRequest(reason="again"), current_admin=world.admin, db=db)
                )["already_hidden"]
    async with world.mk() as db:
        assert (await ba.unhide_bundle(bundle_id=world.bundle, current_admin=world.admin, db=db))["unhidden"]
    async with world.mk() as db:
        assert (await ba.unhide_bundle(bundle_id=world.bundle, current_admin=world.admin, db=db))["already_visible"]
    hidden, shown = await _record(world)
    assert hidden[:4] == ("admin.bundle.hidden", str(ADMIN), "agent_bundle", world.bundle)
    assert (hidden[4]["reason"], hidden[4]["name"]) == (reason, "Ledger helper")
    assert shown[:4] == ("admin.bundle.unhidden", str(ADMIN), "agent_bundle", world.bundle)
    async with world.mk() as s:                                     # the hide closed the open report, as before
        assert (await s.execute(text("SELECT resolved_by_dev_id FROM bundle_reports"))).scalar_one() == ADMIN
