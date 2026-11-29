"""V0674 74-X25 (order gwo_91236f91f0673f4151079a95 is the export rule; design 2 section 3.7, coherence rule 3), on a REAL PostgreSQL: the served-log of the card feed.

The feed is pull-based and kept no record of what it served, so "no card of an organization is exported to a peer outside its regions" could not be verified. Now one append-only row
(`org_card_exports`, mig 0256) is written for each (card, peer, card version, outcome) the feed puts on the wire, ONLY for the native cards of an organization whose data_residency
rule is ENFORCED (a shadow pack, no pack and the frame's off write nothing, so the table stays small):

  * `served`    the card left in full; `tombstone` it left as the content-free unlisted tombstone (what the pack holds back from a peer outside its regions);
  * the peer (its presented SPIFFE id, its registry's name and its trust domain), the region the residency decision used (None: the peer declared none, or the feed could not place it),
    and the ENFORCED packs' regions at that moment (a later edit of the pack never turns an old, lawful row into a breach);
  * the outcome is read off the envelope that actually left (a tombstone is recognised by its fixed name), not off what the decision meant to do, so a code path that bypassed the
    decision is exactly what the log shows;
  * a re-read of the same card version writes nothing more; a new version writes one; the log is evidence and never enforcement: a write that fails changes nothing about what was exported.
Retention: the audit-retention sweep deletes the rows past the frame's cap (EXTRA_TABLES) and past the organization's own window (purge_org_windows), like org_compliance_events.
RED before: the table, the writer and the rows do not exist.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import datetime as dt
import json
import os

import pytest

# this file skips itself first: importing the P5b harness below would raise ITS module-level skip, which the CI allowance counts against THAT file
if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402

from tests.test_pack_residency_pay_export_v0673_db import (  # noqa: E402  # noqa: F401 - `world` is a fixture; the rest is the P5b feed harness
    B, C, D, FREE_PAYER, LONER, ORG, PAYER, pack, pull, set_pack, world,
)

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import pack_rules as pr  # noqa: E402


async def rows(mk):
    async with mk() as s:
        got = (await s.execute(select(models.OrgCardExport).order_by(models.OrgCardExport.id))).scalars().all()
        return [{"org": r.org_id, "did": r.agent_did, "peer": r.peer, "peer_name": r.peer_name, "td": r.peer_trust_domain, "outcome": r.outcome,
                 "pack": r.pack, "region": r.region, "rules": r.rules, "version": r.card_version, "at": r.at, "card_id": r.card_id} for r in got]


async def test_to_a_peer_inside_the_regions_the_card_is_logged_served_with_what_the_decision_used(world):
    await pull(world, "B")
    (r,) = await rows(world)
    assert r["org"] == ORG and r["did"] == PAYER and r["outcome"] == "served"
    assert r["peer"] == "spiffe://b.example/registry/b" and r["peer_name"] == "B" and r["td"] == "b.example"
    assert r["region"] == "be" and r["pack"] == "supervisor"
    assert r["rules"] == [{"pack": "supervisor", "regions": ["de", "be"]}]
    assert r["version"] and r["at"] is not None and r["card_id"]


@pytest.mark.parametrize("peer,region,name", [("C", "us", "C"), ("D", None, "D")])
async def test_to_a_peer_outside_the_regions_or_with_none_the_card_is_logged_a_tombstone(world, peer, region, name):
    await pull(world, peer)
    (r,) = await rows(world)
    assert r["did"] == PAYER and r["outcome"] == "tombstone" and r["region"] == region and r["peer_name"] == name


async def test_a_peer_the_feed_cannot_place_is_logged_with_no_registry_name_and_no_region(world):
    await pull(world, "B", svid="spiffe://stranger.example/registry/stranger")
    (r,) = await rows(world)
    assert r["outcome"] == "tombstone" and r["region"] is None and r["peer_name"] is None and r["td"] == "stranger.example"


async def test_only_the_cards_of_an_organization_under_an_enforced_residency_rule_are_logged(world):
    await pull(world, "B")
    await pull(world, "C")
    got = await rows(world)
    assert {r["did"] for r in got} == {PAYER}, "the loner and the organization with no pack leave no row"
    assert {r["outcome"] for r in got} == {"served", "tombstone"}


async def test_a_shadow_pack_and_the_frames_off_write_nothing_and_the_frames_off_reads_nothing(world, monkeypatch):
    await set_pack(world, mode="shadow")
    await pull(world, "C")
    assert await rows(world) == []                                          # a shadow rule promises nothing to log
    await set_pack(world, mode="enforce")

    async def boom(*a, **k):
        raise AssertionError("the frame's off must read nothing")
    monkeypatch.setattr(pr, "export_log_basis", boom)
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "off")
    await pull(world, "C")
    assert await rows(world) == []


async def test_a_second_read_of_the_same_version_writes_nothing_and_a_new_version_writes_one(world):
    await pull(world, "B")
    await pull(world, "B")
    assert len(await rows(world)) == 1
    async with world() as s:                                               # the home edits the card: a new version
        await s.execute(text("UPDATE agent_cards SET updated_at = now() + interval '1 minute' WHERE agent_did = :d"), {"d": PAYER})
        await s.commit()
    await pull(world, "B")
    got = await rows(world)
    assert len(got) == 2 and got[0]["version"] != got[1]["version"] and {r["outcome"] for r in got} == {"served"}


async def test_the_pack_edited_later_never_changes_the_rules_a_row_was_written_under(world):
    await pull(world, "B")
    await set_pack(world, regions=("fr",))                                 # the organization narrows its regions afterwards
    (r,) = await rows(world)
    assert r["rules"] == [{"pack": "supervisor", "regions": ["de", "be"]}]


async def test_the_outcome_is_read_off_what_left_so_a_bypassed_decision_shows_as_a_served_row_outside_the_regions(world, monkeypatch):
    async def bypass(db, spiffe_id, frame=None):
        return {}                                                          # a code path that never asked the pack
    monkeypatch.setattr(pr, "export_residency", bypass)
    got = await pull(world, "C")
    assert PAYER in got
    (r,) = await rows(world)
    assert r["outcome"] == "served" and r["region"] == "us" and r["rules"] == [{"pack": "supervisor", "regions": ["de", "be"]}]


async def test_a_log_that_cannot_be_written_never_changes_what_the_feed_exports(world, monkeypatch):
    async def fail(rows_):
        raise RuntimeError("the log table is gone")
    monkeypatch.setattr(pr, "record_served", fail)
    inside = await pull(world, "B")
    outside = await pull(world, "C")
    assert inside[PAYER]["name"] == "Org Agent" and outside[PAYER]["name"] == "(unlisted)"          # served in full inside, the tombstone outside, as without the log
    assert await rows(world) == []


async def test_two_enforced_packs_are_both_named_in_the_rules_a_row_carries(world):
    async with world() as s:
        two = {"compliance_packs": {"supervisor": {"data_residency": {"regions": ["de", "be"], "mode": "enforce"}},
                                    "audit": {"data_residency": {"regions": ["be", "fr"], "mode": "enforce"}}}}
        await s.execute(text("UPDATE organizations SET settings = CAST(:v AS JSON) WHERE id = :o"), {"v": json.dumps(two), "o": ORG})
        await s.commit()
    await pull(world, "B")
    (r,) = await rows(world)
    assert r["outcome"] == "served" and r["pack"] == "audit"                # the first enforced pack in name order
    assert r["rules"] == [{"pack": "audit", "regions": ["be", "fr"]}, {"pack": "supervisor", "regions": ["de", "be"]}]


# ── retention ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

async def _aged(mk, *, days_old):
    async with mk() as s:
        s.add(models.OrgCardExport(org_id=ORG, card_id=f"card-{days_old}", agent_did=PAYER, card_version=f"v{days_old}", peer="spiffe://b.example/registry/b",
                                   peer_name="B", peer_trust_domain="b.example", outcome="served", pack="supervisor", region="be",
                                   rules=[{"pack": "supervisor", "regions": ["de", "be"]}],
                                   at=dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days_old)))
        await s.commit()


async def test_the_frames_audit_cap_deletes_the_log_rows_past_it(world):
    from agentvault_registry.background_tasks import audit_retention_worker as w
    assert ("org_card_exports", "at", True) in w.EXTRA_TABLES
    await _aged(world, days_old=400)
    await _aged(world, days_old=10)
    async with world() as s:
        res = await s.execute(w.purge_statement_for("org_card_exports", "at"), {"cutoff": w.cutoff_for().replace(tzinfo=dt.timezone.utc), "batch": 100})
        await s.commit()
        assert res.rowcount == 1
    assert [r["version"] for r in await rows(world)] == ["v10"]


async def _audit_table(mk):
    """The security audit table the window purge also reads: its own declarative base and its enum type (as the P4 test builds them)."""
    from agentvault_registry.security_oauth import audit_logger as al
    async with mk() as s:
        values = ", ".join(f"'{e.value}'" for e in al.SecurityEventType)
        await s.execute(text(f"CREATE TYPE security_event_type AS ENUM ({values})"))
        await s.run_sync(lambda sync_s: al.Base.metadata.create_all(sync_s.connection()))
        await s.commit()


async def test_an_organizations_shorter_window_deletes_its_log_rows_in_enforce_and_counts_them_in_shadow(world):
    from agentvault_registry.background_tasks import audit_retention_worker as w
    await _audit_table(world)
    window = {"compliance_packs": {"supervisor": {"data_residency": {"regions": ["de", "be"], "mode": "enforce"},
                                                  "retention": {"audit_log_days": 30, "mode": "shadow"}}}}
    async with world() as s:
        await s.execute(text("UPDATE organizations SET settings = CAST(:v AS JSON) WHERE id = :o"), {"v": json.dumps(window), "o": ORG})
        await s.commit()
    await _aged(world, days_old=60)
    await _aged(world, days_old=5)
    async with world() as s:
        shadow = await w.purge_org_windows(s)
    assert shadow[ORG]["mode"] == "shadow" and shadow[ORG]["exports"] == 1 and len(await rows(world)) == 2
    window["compliance_packs"]["supervisor"]["retention"]["mode"] = "enforce"
    async with world() as s:
        await s.execute(text("UPDATE organizations SET settings = CAST(:v AS JSON) WHERE id = :o"), {"v": json.dumps(window), "o": ORG})
        await s.commit()
    async with world() as s:
        done = await w.purge_org_windows(s)
    assert done[ORG]["mode"] == "enforce" and done[ORG]["exports"] == 1
    assert [r["version"] for r in await rows(world)] == ["v5"]


# ── the migration itself (the other tests build the table from the model, so only this one can see a difference between the two) ──────────────────────────────────

async def test_the_migration_builds_the_table_the_model_says_the_writer_works_on_it_and_the_downgrade_drops_it(world):
    import importlib.util
    import pathlib

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import inspect
    from sqlalchemy.dialects import postgresql

    path = pathlib.Path(models.__file__).resolve().parents[2] / "alembic" / "versions" / "0256_org_card_exports.py"
    spec = importlib.util.spec_from_file_location("mig0256", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.revision == "0256_org_card_exports" and mod.down_revision == "0255_org_compliance_reports" and len(mod.revision) <= 32

    def run(conn, fn):
        with Operations.context(MigrationContext.configure(conn)):
            fn()

    def shape(conn):
        i = inspect(conn)
        cols = {c["name"]: (c["type"].compile(dialect=postgresql.dialect()), bool(c["nullable"])) for c in i.get_columns("org_card_exports")}
        return {"cols": cols, "unique": {u["name"]: tuple(u["column_names"]) for u in i.get_unique_constraints("org_card_exports")},
                "indexes": {x["name"]: tuple(x["column_names"]) for x in i.get_indexes("org_card_exports")},
                "checks": {c["name"] for c in i.get_check_constraints("org_card_exports")}}

    engine = world.kw["bind"]
    async with engine.begin() as conn:                                      # the model's table is dropped, so what remains is what the migration builds
        await conn.execute(text("DROP TABLE org_card_exports"))
        await conn.run_sync(lambda c: run(c, mod.upgrade))
    async with engine.connect() as conn:
        built = await conn.run_sync(shape)
    table = models.OrgCardExport.__table__
    want_cols = {c.name: (c.type.compile(dialect=postgresql.dialect()), bool(c.nullable)) for c in table.columns}
    assert built["cols"] == want_cols, {k: (built["cols"].get(k), want_cols.get(k)) for k in set(built["cols"]) | set(want_cols) if built["cols"].get(k) != want_cols.get(k)}
    assert built["unique"] == {"uq_org_card_exports_card_peer_version": ("org_id", "card_id", "peer", "card_version", "outcome")}
    assert {n: c for n, c in built["indexes"].items() if n not in built["unique"]} == {"ix_org_card_exports_org_at": ("org_id", "at")}      # the unique constraint's own index aside
    assert built["checks"] == {"ck_org_card_exports_outcome"}

    # the writer's ON CONFLICT names that constraint: on the migrated table it writes a row once and ignores the same version again
    row = {"org_id": ORG, "card_id": "c1", "agent_did": "did:x", "card_version": "v1", "peer": "spiffe://p/x", "peer_name": None, "peer_trust_domain": "p",
           "outcome": "served", "pack": "p", "region": None, "rules": [{"pack": "p", "regions": ["de"]}]}
    await pr.record_served([row])
    await pr.record_served([row])
    async with world() as s:
        assert (await s.execute(text("SELECT count(*) FROM org_card_exports"))).scalar_one() == 1

    async with engine.begin() as conn:
        await conn.run_sync(lambda c: run(c, mod.downgrade))
    async with engine.connect() as conn:
        assert "org_card_exports" not in await conn.run_sync(lambda c: inspect(c).get_table_names())
