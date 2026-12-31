"""91-WQ: a new version of an agent uses what the request takes. `changelog` is the version's text where `release_notes` is not
given, and `config_snapshot` is kept as the caller's words in the version's configuration. The agent's card is saved as before, and
a rollback restores that card and nothing else. Both doors, on a REAL Postgres.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import agent_cicd as route  # noqa: E402
from agentvault_registry.services import agent_cicd_service as service_module  # noqa: E402
from tests._audit_log_table import make as audit_log_table  # noqa: E402

DID = "did:theprotocol:here:versioned"
CARD = {"name": "Versioned", "description": "as it was"}
WORDS = {"model": "small", "temperature": 0, "tools": ["search"]}
# agent_versions as the migrations build it (0001, 0340); the model declares another shape
AS_MIGRATED = ("DROP TABLE IF EXISTS agent_versions CASCADE",
               "CREATE TABLE agent_versions (id varchar PRIMARY KEY, agent_did varchar NOT NULL, version varchar(64) NOT NULL, "
               "changelog text, configuration json, is_current boolean, published_at timestamptz, created_at timestamptz NOT NULL, "
               "config_snapshot json, deployment_count integer, rollback_count integer, is_stable boolean)")


@pytest.fixture
async def w(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        await audit_log_table(conn)
        for statement in AS_MIGRATED:
            await conn.execute(text(statement))

    async def quiet(*a, **k):
        return None
    monkeypatch.setattr(service_module, "_emit_cicd_event", quiet)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as db:
        dev = models.Developer(name="d", email="d@test.local", hashed_password="x", is_verified=True)
        db.add(dev)
        await db.flush()
        agent = models.Agent(did=DID, client_id="c-v", hashed_client_secret="x", creator_developer_id=dev.id, status="active")
        db.add(agent)
        await db.flush()
        db.add(models.AgentCard(agent_did=DID, developer_id=dev.id, name=CARD["name"], card_data=dict(CARD)))
        await db.commit()
    yield SimpleNamespace(mk=mk, dev=dev, agent=agent)
    await engine.dispose()


async def _make(w, door="owner", **body):
    async with w.mk() as db:
        data = route.CreateVersionBody(**body)
        if door == "agent":
            return await route.create_version_as_agent(version_data=data, agent=w.agent, db=db)
        return await route.create_version(agent_did=DID, version_data=data, db=db, current_developer=w.dev)


async def _listed(w) -> dict:
    async with w.mk() as db:
        out = await route.list_versions(agent_did=DID, limit=10, offset=0, db=db, current_developer=w.dev)
    return {v["version"]: v for v in out["versions"]}


@pytest.mark.parametrize("door", ["owner", "agent"])
async def test_the_changelog_is_the_text_where_no_release_notes_are_given(w, door):
    await _make(w, door, version="1", changelog="what changed")
    assert (await _listed(w))["1"]["release_notes"] == "what changed"


async def test_release_notes_stay_the_text_where_they_are_given(w):
    await _make(w, version="1", release_notes="the notes")
    await _make(w, version="2", release_notes="the notes", changelog="what changed")
    await _make(w, version="3", release_notes=None, changelog="what changed")          # named and empty is not given
    await _make(w, version="4")
    got = {k: v["release_notes"] for k, v in (await _listed(w)).items()}
    assert got == {"1": "the notes", "2": "the notes", "3": "what changed", "4": ""}


@pytest.mark.parametrize("door", ["owner", "agent"])
async def test_the_callers_config_snapshot_is_kept_in_the_configuration(w, door):
    await _make(w, door, version="1", config_snapshot=WORDS)
    await _make(w, door, version="2", artifacts={"image": "a:1"})
    got = await _listed(w)
    assert got["1"]["config_snapshot"] == WORDS and got["1"]["artifacts"] == {}
    assert "config_snapshot" not in got["2"] and got["2"]["artifacts"] == {"image": "a:1"}
    async with w.mk() as db:          # the card's own snapshot, which a rollback reads, is the card
        card, config = (await db.execute(text("SELECT config_snapshot, configuration FROM agent_versions WHERE version = '1'"))).one()
        assert card["card_data"] == CARD and config["config_snapshot"] == WORDS


async def test_all_three_and_a_rollback_restores_the_card_and_nothing_else(w):
    made = await _make(w, version="1", release_notes="the notes", changelog="what changed", config_snapshot=WORDS)
    assert (await _listed(w))["1"]["release_notes"] == "the notes"
    async with w.mk() as db:
        await db.execute(text("UPDATE agent_cards SET card_data = CAST(:c AS JSON), description = 'later' WHERE agent_did = :d"),
                         {"c": '{"name": "Versioned", "description": "later"}', "d": DID})
        await db.commit()
    await _make(w, version="2", config_snapshot={"model": "large"})
    async with w.mk() as db:
        await service_module.agent_cicd_service.rollback_version(db, DID, made["version_id"], w.dev.id)
    async with w.mk() as db:
        card = (await db.execute(select(models.AgentCard).where(models.AgentCard.agent_did == DID))).scalar_one()
        assert card.card_data["description"] == "as it was"
        assert not {"model", "tools", "temperature", "config_snapshot"} & set(card.card_data)
    assert (await _listed(w))["2"]["config_snapshot"] == {"model": "large"}            # the versions keep their words
