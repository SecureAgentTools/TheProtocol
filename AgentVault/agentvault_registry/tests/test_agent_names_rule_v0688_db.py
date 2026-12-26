"""V0688 88-LN point 5: the rule on the names of agents is a migration (0328_agent_names_rule), on a REAL Postgres.

The rule stood by hand under the name agents_did_form since 2026-12-20. The migration puts the same rule under the same name:

  - on a table that has no rule it adds it, and 26 names are tried against it (10 pass, 16 are refused) with this registry's own name set and
    with none;
  - on a table that has the rule already (the statement run by hand) it replaces it by the same one, in one transaction; run twice it still
    leaves one;
  - a row that stands and breaks the rule stops the migration with the ids named and nothing changed; a registry name that is no name does too;
  - the downgrade keeps the rule, and up, down and up again leaves one rule that is checked;
  - the rows that stand are not written.

The migration's own function runs on a table of its own in a schema of its own: the rule reads two columns, did and client_id.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os
import pathlib
import runpy

import pytest

DB = os.environ.get("DISPUTES_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set DISPUTES_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from alembic.operations import Operations  # noqa: E402
from alembic.runtime.migration import MigrationContext  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

MIGRATION = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0328_agent_names_rule.py"
OWN = "eu.example.org"
UUID = "11111111-2222-4333-8444-555555555555"
# What a hand-run statement of 2026-12-20 said for a registry named OWN (the form the stopgap wrote)
BY_HAND = (r"ALTER TABLE agents ADD CONSTRAINT agents_did_form CHECK (did ~ '^did:' AND did !~* '^teg:|^did:teg:|teg_system|^did:theprotocol:[^:]*_at_' "
           r"AND (client_id !~ '^agent_[0-9a-f]{8}$' OR did ~ '^did:(theprotocol|cos):(eu[.]example[.]org:)?([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-"
           r"[0-9a-f]{4}(-[0-9a-f]{12})?)(_(clone|imported)_[0-9]{14})*$'))")


def names(own):
    """(passes, did, client_id): the 26 names of the statement's own proof."""
    o = f"{own}:" if own else ""
    return [
        (True, f"did:theprotocol:{o}{UUID}", "agent-0123456789abcdef"), (True, f"did:theprotocol:{o}{UUID}", "agent_01234567"),
        (True, f"did:cos:{o}{UUID}", "agent_01234567"), (True, "did:theprotocol:11111111-2222-4333-8444", "agent_01234567"),
        (True, "did:theprotocol:11111111-2222-4333-8444_clone_20260906142937", "agent_01234567"),
        (True, f"did:theprotocol:{o}{UUID}_imported_20261220140000", "agent_01234567"),
        (True, "did:wba:example.org:agents:alice_at_work", "agent-0123456789abcdef"),
        (True, "did:theprotocol:agora-gateway-ecu", "agora-gateway-01234567"),
        (True, "did:theprotocol:org-acme-treasury", "agora-acme-treasury-01234567"),
        (True, "did:theprotocol:orgtreasury-acme", "orgtreasury-acme-01234567"),
        (False, "did:theprotocol:teg_system_treasury", "agent_01234567"), (False, "did:theprotocol:teg_system_treasury", "agent-0123456789abcdef"),
        (False, "did:theprotocol:teg_system_fx_reserve", "agent_01234567"), (False, "did:theprotocol:TEG_System_Treasury", "agent-0123456789abcdef"),
        (False, "teg:system:fee_collector", "agent_01234567"), (False, "teg:system:exchange_escrow", "agent-0123456789abcdef"),
        (False, "did:teg:treasury", "agent-0123456789abcdef"), (False, "did:theprotocol:alice_at_example.org", "agent_01234567"),
        (False, "did:theprotocol:alice_at_example.org", "agent-0123456789abcdef"), (False, "did:theprotocol:agora-gateway-ecu", "agent_01234567"),
        (False, "did:theprotocol:org-acme-treasury", "agent_01234567"), (False, "did:theprotocol:orgtreasury-acme", "agent_01234567"),
        (False, f"did:theprotocol:another.example.org:{UUID}", "agent_01234567"), (False, "did:wba:example.org:agents:alice", "agent_01234567"),
        (False, "did:theprotocol:teg_system_treasury_imported_20261220140000", "agent_01234567"),
        (False, "treasury", "agent-0123456789abcdef"),
    ]


@pytest.fixture
async def db(monkeypatch):
    """A schema of its own with a table agents of the two columns the rule reads (and an id)."""
    engine = create_async_engine(DB, connect_args={"server_settings": {"search_path": "nr88"}})
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA IF EXISTS nr88 CASCADE"))
        await c.execute(text("CREATE SCHEMA nr88"))
        await c.execute(text("CREATE TABLE nr88.agents (id serial PRIMARY KEY, did text, client_id text, status text DEFAULT 'active')"))
    monkeypatch.setenv("DID_ISSUER_NAMESPACE", OWN)
    yield engine
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA IF EXISTS nr88 CASCADE"))
    await engine.dispose()


async def migrate(engine, step):
    """Runs the migration's function in one transaction, as alembic does; an error rolls everything back."""
    module = runpy.run_path(str(MIGRATION))

    def run(conn):
        with Operations.context(MigrationContext.configure(conn)):
            module[step]()
    async with engine.begin() as c:
        await c.run_sync(run)


async def rules(engine):
    async with engine.connect() as c:
        return (await c.execute(text("SELECT conname, convalidated, pg_get_constraintdef(oid) FROM pg_constraint "
                                     "WHERE conrelid = 'nr88.agents'::regclass AND contype = 'c' ORDER BY conname"))).all()


async def tried(engine, did, client_id):
    """True when the table takes the row. Each try is its own transaction, and nothing stays."""
    try:
        async with engine.begin() as c:
            await c.execute(text("INSERT INTO agents (did, client_id) VALUES (:d, :c)"), {"d": did, "c": client_id})
            await c.execute(text("DELETE FROM agents WHERE did = :d AND client_id = :c"), {"d": did, "c": client_id})
        return True
    except Exception as e:  # noqa: BLE001
        assert "agents_did_form" in str(e), e
        return False


@pytest.mark.parametrize("own", [OWN, ""])
async def test_the_rule_stands_under_its_name_and_26_names_are_tried_against_it(db, monkeypatch, own):
    monkeypatch.setenv("DID_ISSUER_NAMESPACE", own)
    await migrate(db, "upgrade")
    [(name, checked, _)] = await rules(db)
    assert (name, checked) == ("agents_did_form", True)
    wrong = [(passes, did, client_id) for passes, did, client_id in names(own) if await tried(db, did, client_id) is not passes]
    assert wrong == []
    assert sum(1 for passes, *_ in names(own) if passes) == 10 and len(names(own)) == 26


async def test_a_table_that_has_the_rule_by_hand_gets_the_same_one_and_twice_leaves_one(db):
    async with db.begin() as c:
        await c.execute(text(BY_HAND))
    by_hand = await rules(db)
    await migrate(db, "upgrade")
    assert [(n, v) for n, v, _ in await rules(db)] == [("agents_did_form", True)]
    assert await rules(db) == by_hand, "the migration's rule reads as the statement run by hand"
    await migrate(db, "upgrade")
    assert await rules(db) == by_hand


async def test_the_downgrade_keeps_the_rule_and_up_down_up_leaves_one(db):
    await migrate(db, "upgrade")
    once = await rules(db)
    await migrate(db, "downgrade")
    assert await rules(db) == once, "a rollback does not open the table to the names the rule keeps out"
    await migrate(db, "upgrade")
    assert await rules(db) == once and len(once) == 1


async def test_rows_that_stand_are_not_written_and_rows_that_break_the_rule_stop_the_migration(db):
    async with db.begin() as c:
        for passes, did, client_id in names(OWN):
            if passes:
                await c.execute(text("INSERT INTO agents (did, client_id) VALUES (:d, :c)"), {"d": did, "c": client_id})
    async with db.connect() as c:
        before = (await c.execute(text("SELECT id, did, client_id, status, xmin::text FROM agents ORDER BY id"))).all()
    await migrate(db, "upgrade")
    async with db.connect() as c:
        assert (await c.execute(text("SELECT id, did, client_id, status, xmin::text FROM agents ORDER BY id"))).all() == before
    await migrate(db, "downgrade")
    async with db.begin() as c:
        await c.execute(text("ALTER TABLE agents DROP CONSTRAINT agents_did_form"))
        await c.execute(text("INSERT INTO agents (did, client_id) VALUES ('did:theprotocol:person_at_example_dot_org', 'agent-0123456789abcdef')"))
        await c.execute(text("INSERT INTO agents (did, client_id) VALUES ('teg:system:fee_collector', 'agent-aaaaaaaaaaaaaaaa')"))
        broken = [r[0] for r in (await c.execute(text("SELECT id FROM agents WHERE did LIKE '%person_at%' OR did LIKE 'teg:%' ORDER BY id"))).all()]
    with pytest.raises(Exception) as e:
        await migrate(db, "upgrade")
    assert all(str(i) in str(e.value) for i in broken) and "nothing was changed" in str(e.value), e.value
    assert await rules(db) == [], "no rule that only looks at new rows"


async def test_a_rule_that_stands_by_hand_is_kept_when_a_row_breaks_it(db):
    """The rows are looked at before the rule is dropped: where the rule stands (here not checked over old rows) and a row breaks it, the
    migration stops and the rule that stands is still there, as it was."""
    async with db.begin() as c:
        await c.execute(text("INSERT INTO agents (did, client_id) VALUES ('teg:system:x', 'agent-aaaaaaaaaaaaaaaa')"))
        await c.execute(text(BY_HAND + " NOT VALID"))
    before = await rules(db)
    with pytest.raises(Exception) as e:
        await migrate(db, "upgrade")
    assert "nothing was changed" in str(e.value)
    assert await rules(db) == before and [v for _, v, _ in before] == [False]


@pytest.mark.parametrize("bad", ["Not A Name", "eu", "eu.example.org:8443", "eu..example.org"])
async def test_a_registry_name_that_is_no_name_is_an_error_and_never_a_pattern(db, monkeypatch, bad):
    monkeypatch.setenv("DID_ISSUER_NAMESPACE", bad)
    with pytest.raises(RuntimeError) as e:
        await migrate(db, "upgrade")
    assert "is not a name" in str(e.value)
    assert await rules(db) == []


def test_the_revision_is_named_and_chained_as_planned():
    m = runpy.run_path(str(MIGRATION))
    assert m["revision"] == "0328_agent_names_rule" and len(m["revision"]) <= 32
    assert m["down_revision"] == "0327_agent_key_sign_in"
