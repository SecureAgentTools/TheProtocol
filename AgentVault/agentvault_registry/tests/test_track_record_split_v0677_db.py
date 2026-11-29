"""V0677 77-R2 (order gwo_1902995a7694aeb675b9795c; DESIGN_2026-11-25_INHOUSE_WORK.md, part R2), on a REAL PostgreSQL: the record reads
the related-party answer R1 records at the award (guild_work_orders.party_relation) in three groups, and under TRACK_RECORD_SPLIT_MODE=on
the headline follows the work for others; under off every read is the one before this part.

  W, an agent of developer 1 in organization ORG_W (listed), has settled: three orders for others (two posters, one of them twice: one
  repeat hire), three posted by its own developer's agent, one by a colleague of its organization, one whose poster this registry cannot
  see, one with no answer recorded; an awarded one (not settled); an in-house one in dispute; two verified travel credentials of version 1
  and one unverified.
    => on: the headline (jobs 3, volume 20, stars 4.0, on time 1 of 2, posters 2, repeat hires 1, the dates of those three) is the work
       for others; in-house 4 (volume 5); not stated 4 (two here, volume 8, and the two traveled jobs, 14, which a version 1 credential
       states no relation for); the dispute on in-house work still counts (disputes are not credit, and nothing against an agent is hidden).
    => off: 11 jobs, every field as before this part, and no split.
  V, a traveler: three verified credentials, whose hosts signed unrelated, same_developer and nothing (version 1).
  O, with only work for others, reads exactly as before in both modes (the design's control).
  S, all of whose work its own developer posted (the design's "session-release reads its jobs as in-house"), reads on: 0 jobs for others,
    5 in-house: no mark, no rank, and the record is still there; off: 5 jobs, the Established mark, as before.
  F, a firm (listed): one delivered for others, one its own treasury paid it for, one not stated; it commissioned one for others and two
    in-house; and on another registry it delivered two (credentials naming it), one whose host signed unrelated and one of version 1.
  G, a firm (listed) whose treasury paid its own member five times AS the firm: off it tops the Firms strip (10), on it reads 0 for others
    and is still listed, its work beside the counts.
  The federation feed (the real export, get_agent_cards_for_sync) carries the split on the card under on, and nothing new under off.
  The reading script (scripts/track_record_split_reading.py) reads these books in both modes and writes nothing.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...). Skipped, never silently passed.
Red before (the code before this fix pass): no switch, so off read the split headline, the firm surfaces counted every order under any mode,
a traveled job never read its host's relation, and there was no reading script.
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
import pathlib
import uuid
from decimal import Decimal

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import Response  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import track_record as tr  # noqa: E402

# the table a migration creates (0118_guild_travel_credentials); it has no ORM model, so create_all leaves it out
TRAVEL_DDL = """
    CREATE TABLE IF NOT EXISTS guild_travel_credentials (
        id            VARCHAR(40) PRIMARY KEY,
        order_id      VARCHAR(40) NOT NULL,
        host_registry VARCHAR(300) NOT NULL,
        worker_did    VARCHAR(120) NOT NULL,
        poster_did    VARCHAR(120) NOT NULL,
        stars         INTEGER,
        bounty        NUMERIC(30, 10),
        currency      VARCHAR(12),
        bundle        JSONB NOT NULL,
        pubkey_id     VARCHAR(32),
        verified      BOOLEAN NOT NULL DEFAULT FALSE,
        received_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
        CONSTRAINT uix_gtc_host_order UNIQUE (host_registry, order_id)
    )
"""

THEN = dt.datetime(2026, 11, 20, 9, 0, tzinfo=dt.timezone.utc)


def _did(n):
    return f"did:theprotocol:a.example:{uuid.UUID(int=n)}"


W, M, C, P1, P2, O, S, S_POSTER, T, F_MEMBER, V, T2, G_MEMBER = (_did(i) for i in range(1, 14))
NOBODY = "did:theprotocol:b.example:poster-elsewhere"            # a poster this registry holds no row for
ORG_W, FIRM, FIRM_G = "org-w", "org-firm", "org-firm-g"
LISTED = {"public_listing": True}


def _h(hours, minutes=0):
    return THEN + dt.timedelta(hours=hours, minutes=minutes)


def exportable(did, name):
    """A card the export's own validity rule passes (the P5b harness's shape, tests/test_pack_residency_pay_export_v0673_db.py)."""
    from agentvault import AgentCard
    card = {"protocolVersion": "0.3.0", "humanReadableId": f"a/{name}", "agentVersion": "1.0.0", "name": name, "description": f"{name} works",
            "url": "https://a.example/a2a", "provider": {"name": "Acme Labs", "url": "https://a.example"}, "capabilities": {},
            "authSchemes": [{"scheme": "none"}], "defaultInputModes": ["text/plain"], "defaultOutputModes": ["text/plain"],
            "skills": [{"id": "work", "name": "Work", "description": "writes code", "tags": ["code"]}], "did": did}
    AgentCard.model_validate(card)
    return card


@pytest.fixture(autouse=True)
def _switch_unset(monkeypatch):
    """Each test names the mode it reads under; unset is off."""
    monkeypatch.delenv("TRACK_RECORD_SPLIT_MODE", raising=False)


def _mode(monkeypatch, mode):
    monkeypatch.setenv("TRACK_RECORD_SPLIT_MODE", mode)


@pytest.fixture
async def books():
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        await conn.execute(text(TRAVEL_DDL))
        # two migrations' columns the models do not carry (the engagement rows read the order's contract; the feed reads the mirror flag)
        await conn.execute(text("ALTER TABLE guild_work_orders ADD COLUMN IF NOT EXISTS contract_id VARCHAR(40)"))
        await conn.execute(text("ALTER TABLE agents ADD COLUMN IF NOT EXISTS is_federated_mirror boolean"))
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        for i in (1, 2, 3, 4, 5):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        await s.flush()
        for did, dev in ((W, 1), (M, 1), (C, 4), (P1, 2), (P2, 3), (O, 3), (S, 4), (S_POSTER, 4), (T, 2), (F_MEMBER, 3), (V, 5), (T2, 5),
                         (G_MEMBER, 5)):
            s.add(models.Agent(did=did, client_id=f"c-{did[-6:]}", hashed_client_secret="x", creator_developer_id=dev, status="active",
                               enforcement_status="active"))
        await s.flush()
        s.add(models.Organization(id=ORG_W, name="Org W", slug="org-w", owner_id=1, is_active=True, settings=dict(LISTED)))
        s.add(models.Organization(id=FIRM, name="Firm F", slug="firm-f", owner_id=2, is_active=True, treasury_agent_did=T,
                                  settings=dict(LISTED)))
        s.add(models.Organization(id=FIRM_G, name="Firm G", slug="firm-g", owner_id=5, is_active=True, treasury_agent_did=T2,
                                  settings=dict(LISTED)))
        await s.flush()
        await s.execute(text("UPDATE agents SET organization_id = :o WHERE did = ANY(:d)"), {"o": ORG_W, "d": [W, C]})
        await s.execute(text("UPDATE agents SET organization_id = :o WHERE did = :d"), {"o": FIRM, "d": F_MEMBER})
        await s.execute(text("UPDATE agents SET organization_id = :o WHERE did = :d"), {"o": FIRM_G, "d": G_MEMBER})

        seq = iter(range(1, 1000))

        def order(oid, poster, worker, bounty, relation, *, settled=None, status="settled", stars=None, eta=None, awarded=None,
                  submitted=None, payee=None, payee_org=None, dispute=None, worker_org=None, poster_org=None):
            s.add(models.GuildWorkOrder(id=oid, poster_did=poster, worker_did=worker, title=oid, bounty=bounty, currency="ECU", status=status,
                                        party_relation=relation, settled_at=settled, awarded_at=awarded, submitted_at=submitted,
                                        payee_did=payee, payee_org_id=payee_org, dispute_id=dispute, created_at=THEN,
                                        worker_org_at_award=worker_org, poster_org_at_award=poster_org))
            return oid, stars, eta

        ow = {"worker_org": ORG_W}                                   # W belonged to ORG_W at every award
        made = [
            # W: three for others (P1 twice: one repeat hire), with stars and on-time promises on two of them
            order("gwo_w01", P1, W, 10, "unrelated", settled=_h(1), stars=5, eta=3600, awarded=THEN, submitted=_h(0, 30), **ow),
            order("gwo_w02", P2, W, 4, "unrelated", settled=_h(2), stars=3, eta=600, awarded=THEN, submitted=_h(1), **ow),
            order("gwo_w03", P1, W, 6, "unrelated", settled=_h(3), **ow),
            # in-house: its own developer's agent, three times; a colleague of its organization once
            *(order(f"gwo_w0{i}", M, W, 1, "same_developer", settled=_h(i), stars=5, **ow) for i in (4, 5, 6)),
            order("gwo_w07", C, W, 2, "same_organization", settled=_h(7), poster_org=ORG_W, **ow),
            # not stated: a poster this registry cannot see, and an order with no answer recorded (never guessed)
            order("gwo_w08", NOBODY, W, 3, "not_stated", settled=_h(8), **ow),
            order("gwo_w09", P2, W, 5, None, settled=_h(9), **ow),
            # not settled: an awarded order for others, and an in-house one in dispute (the dispute still counts)
            order("gwo_w10", P1, W, 100, "unrelated", status="awarded", awarded=THEN, **ow),
            order("gwo_w11", M, W, 50, "same_developer", status="disputed", awarded=THEN, dispute="dsp_w11", **ow),
            # O: only work for others
            order("gwo_o01", P1, O, 8, "unrelated", settled=_h(1), stars=4),
            order("gwo_o02", P2, O, 2, "unrelated", settled=_h(2), stars=5, eta=1000, awarded=THEN, submitted=_h(0, 10)),
            # S: all of it posted by its own developer's agent
            *(order(f"gwo_s0{i}", S_POSTER, S, 1, "same_developer", settled=_h(i), stars=5) for i in range(1, 6)),
            # the firm F: delivered AS the firm (payee its treasury), and commissioned by its treasury
            order("gwo_f01", P2, F_MEMBER, 9, "unrelated", settled=_h(1), stars=4, payee=T, payee_org=FIRM),
            order("gwo_f02", T, F_MEMBER, 3, "same_organization", settled=_h(2), payee=T, payee_org=FIRM),
            order("gwo_f03", NOBODY, F_MEMBER, 1, "not_stated", settled=_h(3), payee=T, payee_org=FIRM),
            order("gwo_f04", T, P1, 6, "unrelated", settled=_h(4)),
            order("gwo_f05", T, F_MEMBER, 2, "same_organization", settled=_h(5)),
            # the firm G: its treasury paid its own member five times, as the firm
            *(order(f"gwo_g0{i}", T2, G_MEMBER, 1, "same_organization", settled=_h(i), payee=T2, payee_org=FIRM_G) for i in range(1, 6)),
        ]
        await s.flush()
        for oid, stars, eta in made:
            if stars is not None:
                s.add(models.GuildOrderEvent(order_id=oid, seq=next(seq), event_type="verified", payload={"stars": stars}))
            if eta is not None:
                bid = models.GuildBid(order_id=oid, bidder_did=W if oid.startswith("gwo_w") else O, price=1, eta_seconds=eta, status="awarded")
                s.add(bid)
                await s.flush()
                await s.execute(text("UPDATE guild_work_orders SET awarded_bid_id = :b WHERE id = :o"), {"b": bid.id, "o": oid})

        async def credential(cid, order_id, worker, stars, bounty, bundle, received, verified=True):
            rel = bundle.get("party_relation")
            if rel is not None:   # 78-CF: the host commits to its answer in a version 2 claim; the home keeps the opening that opened it
                from agentvault_registry.services import quantum_receipts as qr
                opening = {"party_relation": rel, "party_relation_because": None, "salt": "5a" * 32}
                bundle = {**{k: v for k, v in bundle.items() if k != "party_relation"}, "kind": "guild.work_credential.v2",
                          "acceptance": None, "party_relation_commitment": qr.digest_of(opening)}
                await s.execute(text("INSERT INTO guild_travel_openings (host_registry, order_id, opening) "
                                     "VALUES ('https://asia.example', :o, CAST(:x AS JSONB))"), {"o": order_id, "x": json.dumps(opening)})
            await s.execute(text(
                "INSERT INTO guild_travel_credentials (id, order_id, host_registry, worker_did, poster_did, stars, bounty, currency, bundle, "
                "verified, received_at) VALUES (:i, :o, 'https://asia.example', :w, 'did:theprotocol:asia.example:poster', :st, :b, 'ECU', "
                "CAST(:bu AS JSONB), :v, :r)"),
                {"i": cid, "o": order_id, "w": worker, "st": stars, "b": Decimal(bounty), "bu": json.dumps(bundle), "v": verified, "r": received})
        v1 = {"kind": "guild.work_credential.v1"}
        await credential("gtc_0", "h_0", W, 5, 7, v1, _h(10))
        await credential("gtc_1", "h_1", W, None, 7, v1, _h(11))
        await credential("gtc_2", "h_2", W, 5, 100, v1, _h(12), verified=False)
        # V: hosts that state their answer in the signed claim (the design's part R4 names the field party_relation), and one of version 1
        await credential("gtc_v0", "v_0", V, 4, 5, {"party_relation": "unrelated"}, _h(13))
        await credential("gtc_v1", "v_1", V, 5, 2, {"party_relation": "same_developer"}, _h(14))
        await credential("gtc_v2", "v_2", V, None, 3, v1, _h(15))
        # F on another registry: the credentials name the firm (its id and its treasury), one with the host's answer, one of version 1
        await credential("gtc_f0", "r_0", F_MEMBER, 5, 4, {"payee_org_id": FIRM, "payee_did": T, "party_relation": "unrelated"}, _h(16))
        await credential("gtc_f1", "r_1", F_MEMBER, None, 2, {"payee_org_id": FIRM, "payee_did": T}, _h(17))
        for did, name in ((W, "Worker W"), (S, "Worker S"), (O, "Worker O")):
            s.add(models.AgentCard(id=uuid.uuid4(), developer_id=1, agent_did=did, name=name, description=f"{name} works", is_active=True,
                                   card_data=exportable(did, name)))
        await s.commit()
    yield mk
    await engine.dispose()


def _vol(total, jobs):
    return [{"currency": "ECU", "total": f"{Decimal(total):.10f}", "jobs": jobs}]


async def _summaries(mk, *dids, mode=None):
    async with mk() as s:
        return await tr.track_record_summaries(s, list(dids), mode)


# ── the rule ─────────────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_the_sql_twin_and_the_python_rule_group_every_answer_alike(books):
    async with books() as s:
        for answer in ("unrelated", "same_developer", "same_organization", "not_stated", None, "", "something else"):
            got = (await s.execute(text(f"SELECT {tr.relation_group_sql('CAST(:a AS VARCHAR)')}"), {"a": answer})).scalar()
            assert got == tr.relation_group(answer), answer


# ── the record, off: the one before this part ────────────────────────────────────────────────────────────────────────────

async def test_under_off_the_record_is_the_one_before_this_part(books):
    """The batch plan's rule 6: production takes the cut with the switch off, so off must read every field as before (the values below are
    what the code before 77-R2 answers for these books) and publish no split."""
    s = (await _summaries(books, W))[W]
    assert s == {
        "jobs_verified": 11, "local_jobs": 9, "traveled_jobs": 2, "avg_stars": 4.67, "five_star": 5, "on_time": {"met": 1, "of": 2},
        "disputes": {"total": 1, "lost": 0, "open": 1}, "volume": _vol(47, 11), "cross_registry_jobs": 2, "distinct_hosts": 1,
        "distinct_posters": 5, "repeat_poster_jobs": 4, "first_verified_at": _h(1).isoformat(), "last_verified_at": _h(11).isoformat()}, s
    v = (await _summaries(books, V))[V]
    assert (v["jobs_verified"], v["traveled_jobs"], v["cross_registry_jobs"], v["avg_stars"]) == (3, 3, 3, 4.5) and "split" not in v
    async with books() as db:
        compact = (await tr.compact_track_records(db, [S]))[S]
    assert compact["jobs"] == 5 and "split" not in compact, "under off the marks read every settled order, as before"


# ── the record, on ───────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_the_headline_is_the_work_for_others_and_the_rest_is_beside_it(books, monkeypatch):
    _mode(monkeypatch, "on")
    s = (await _summaries(books, W))[W]
    assert (s["jobs_verified"], s["local_jobs"], s["traveled_jobs"]) == (3, 3, 0)
    assert s["volume"] == _vol(20, 3)
    assert (s["avg_stars"], s["five_star"]) == (4.0, 1), "the stars its own developer gave are not the headline's"
    assert s["on_time"] == {"met": 1, "of": 2}
    assert (s["distinct_posters"], s["repeat_poster_jobs"]) == (2, 1), "one poster hired it twice for others; its own hires are not repeat hires"
    assert (s["cross_registry_jobs"], s["distinct_hosts"]) == (0, 0), "the traveled jobs state no relation: not the headline's"
    assert (s["first_verified_at"], s["last_verified_at"]) == (_h(1).isoformat(), _h(3).isoformat())
    assert s["split"] == {
        "rule": "related_party/1",
        "for_others": {"jobs": 3, "local_jobs": 3, "traveled_jobs": 0, "volume": _vol(20, 3)},
        "in_house": {"jobs": 4, "local_jobs": 4, "traveled_jobs": 0, "volume": _vol(5, 4)},
        "not_stated": {"jobs": 4, "local_jobs": 2, "traveled_jobs": 2, "volume": _vol(22, 4)},
    }, s["split"]
    assert (await _summaries(books, W, mode="off"))[W]["jobs_verified"] == 11, "a caller naming the mode reads that mode"


async def test_a_traveled_job_reads_the_relation_its_host_signed(books, monkeypatch):
    """The review's finding 4: the host judged its parties, so the home reads the relation the host signed into the credential (the field
    77-R3's gate reads too); a version 1 credential states none and reads not stated."""
    _mode(monkeypatch, "on")
    v = (await _summaries(books, V))[V]
    assert (v["jobs_verified"], v["local_jobs"], v["traveled_jobs"], v["cross_registry_jobs"], v["distinct_hosts"]) == (1, 0, 1, 1, 1)
    assert (v["avg_stars"], v["five_star"], v["volume"]) == (4.0, 0, _vol(5, 1))
    assert v["split"]["for_others"] == {"jobs": 1, "local_jobs": 0, "traveled_jobs": 1, "volume": _vol(5, 1)}
    assert v["split"]["in_house"] == {"jobs": 1, "local_jobs": 0, "traveled_jobs": 1, "volume": _vol(2, 1)}
    assert v["split"]["not_stated"] == {"jobs": 1, "local_jobs": 0, "traveled_jobs": 1, "volume": _vol(3, 1)}


@pytest.mark.parametrize("mode", ["off", "on"])
async def test_disputes_still_count_every_order_in_house_ones_included(books, monkeypatch, mode):
    _mode(monkeypatch, mode)
    s = (await _summaries(books, W))[W]
    assert s["disputes"] == {"total": 1, "lost": 0, "open": 1}, "a dispute is not credit: one on in-house work is shown, never hidden"


@pytest.mark.parametrize("mode", ["off", "on"])
async def test_an_agent_with_only_outside_work_reads_as_before(books, monkeypatch, mode):
    """The control the design names: every field the record had before this part reads the same, in both modes."""
    _mode(monkeypatch, mode)
    s = (await _summaries(books, O))[O]
    assert {k: v for k, v in s.items() if k != "split"} == {
        "jobs_verified": 2, "local_jobs": 2, "traveled_jobs": 0, "avg_stars": 4.5, "five_star": 1, "on_time": {"met": 1, "of": 1},
        "disputes": {"total": 0, "lost": 0, "open": 0}, "volume": _vol(10, 2), "cross_registry_jobs": 0, "distinct_hosts": 0,
        "distinct_posters": 2, "repeat_poster_jobs": 0, "first_verified_at": _h(1).isoformat(), "last_verified_at": _h(2).isoformat()}
    assert ("split" in s) == (mode == "on")


async def test_an_agent_whose_work_is_all_in_house_reads_it_in_house_and_earns_no_mark(books, monkeypatch):
    """The design's proof for R2, in the shape of session-release's books: its jobs read in-house and its marks follow."""
    from agentvault_registry.services.pulse import tier_for
    _mode(monkeypatch, "on")
    s = (await _summaries(books, S))[S]
    assert s["jobs_verified"] == 0 and s["volume"] == [] and s["avg_stars"] is None and s["repeat_poster_jobs"] == 0
    assert s["split"]["in_house"] == {"jobs": 5, "local_jobs": 5, "traveled_jobs": 0, "volume": _vol(5, 5)}
    async with books() as db:
        compact = (await tr.compact_track_records(db, [S]))[S]
        scores = await tr.track_record_scores(db)
    assert compact["jobs"] == 0 and tier_for(compact["jobs"]) is None, "no mark: the browser's ladder starts at one job for others"
    assert compact["split"]["in_house"]["jobs"] == 5, "and the record is still there, never hidden"
    assert scores.get(S, 0.0) == 0.0, "no proven rank from in-house work"
    assert abs(scores[W] - tr.proof_score((await _summaries(books, W))[W])) < 1e-3 and scores[O] > 0.0   # recency moves with the clock


@pytest.mark.parametrize("mode", ["off", "on"])
async def test_an_engagement_row_names_no_group(books, monkeypatch, mode):
    """The review's finding 7, on the real statements: the rows are as before in both modes, every settled job listed, none labelled."""
    _mode(monkeypatch, mode)
    async with books() as s:
        rows = await tr.track_record_detail(s, W, limit=25)
    assert {r["order_id"] for r in rows} == {f"gwo_w0{i}" for i in range(1, 10)} | {"h_0", "h_1"}, "only settled work is a row, as before"
    assert all("relation" not in r for r in rows)


# ── the firm record, the Firms strip, the listed organizations, the members' work ────────────────────────────────────────

async def test_the_firm_record_reads_the_work_for_others_and_shows_the_rest(books, monkeypatch):
    _mode(monkeypatch, "on")
    async with books() as s:
        rec = await tr.org_track_record(s, FIRM)
    assert (rec["verified_jobs"], rec["workers"], rec["stars_avg"], rec["stars_n"]) == (1, 1, 4.0, 1)
    assert rec["per_currency"] == [{"currency": "ECU", "jobs": 1, "earned": "9.0000000000"}]
    assert (rec["first_settled_at"], rec["last_settled_at"]) == (_h(1).isoformat(), _h(1).isoformat())
    assert rec["split"] == {
        "rule": "related_party/1",
        "for_others": {"jobs": 1, "per_currency": [{"currency": "ECU", "jobs": 1, "earned": "9.0000000000"}]},
        "in_house": {"jobs": 1, "per_currency": [{"currency": "ECU", "jobs": 1, "earned": "3.0000000000"}]},
        "not_stated": {"jobs": 1, "per_currency": [{"currency": "ECU", "jobs": 1, "earned": "1.0000000000"}]},
    }, rec["split"]
    com = rec["commissioned"]
    assert (com["orders"], com["workers_hired"]) == (1, 1), "its treasury hiring its own member is in-house, not a client's order"
    assert com["per_currency"] == [{"currency": "ECU", "orders": 1, "paid": "6.0000000000"}]
    assert com["split"]["for_others"] == {"orders": 1, "per_currency": [{"currency": "ECU", "orders": 1, "paid": "6.0000000000"}]}
    assert com["split"]["in_house"] == {"orders": 2, "per_currency": [{"currency": "ECU", "orders": 2, "paid": "5.0000000000"}]}
    assert com["split"]["not_stated"] == {"orders": 0, "per_currency": []}


async def test_under_off_the_firm_record_is_the_one_before_this_part(books):
    async with books() as s:
        rec = await tr.org_track_record(s, FIRM)
    assert rec == {
        "verified_jobs": 3, "workers": 1, "stars_avg": 4.0, "stars_n": 1, "first_settled_at": _h(1).isoformat(),
        "last_settled_at": _h(3).isoformat(), "per_currency": [{"currency": "ECU", "jobs": 3, "earned": "13.0000000000"}],
        "commissioned": {"orders": 3, "workers_hired": 2, "per_currency": [{"currency": "ECU", "orders": 3, "paid": "11.0000000000"}],
                         "first_settled_at": _h(2).isoformat(), "last_settled_at": _h(5).isoformat()},
        "attribution": "snapshot-at-verification: payee_org_id is written when the work settles; departures do not rewrite history"}, rec


async def _firms(mk):
    from agentvault_registry.routers import organizations
    async with mk() as db:
        out = await organizations.discover_firms(limit=25, db=db)
    return [f["org_id"] for f in out["firms"]], {f["org_id"]: f for f in out["firms"]}


async def test_the_firms_strip_ranks_and_counts_the_work_for_others_and_still_lists_an_in_house_firm(books, monkeypatch):
    """The review's finding 2: a treasury that keeps paying its own members climbed the strip. Off: G (5 delivered and 5 commissioned, all
    in-house) ranks above F, exactly as before. On: F ranks first on its work for others, and G is still listed with its work beside."""
    order_off, off = await _firms(books)
    assert order_off == [FIRM_G, FIRM], order_off
    assert {k: off[FIRM][k] for k in ("verified_jobs", "remote_jobs", "commissioned", "stars_avg", "stars_n")} == \
        {"verified_jobs": 5, "remote_jobs": 2, "commissioned": 3, "stars_avg": 4.0, "stars_n": 1}
    assert off[FIRM]["last_settled_at"] == _h(17).isoformat() and "split" not in off[FIRM] and "split" not in off[FIRM_G]
    assert (off[FIRM_G]["verified_jobs"], off[FIRM_G]["commissioned"]) == (5, 5)
    assert off[FIRM]["member_work"] == {"jobs": 0, "commissioned": 0}

    _mode(monkeypatch, "on")
    order_on, on = await _firms(books)
    assert order_on == [FIRM, FIRM_G], "ranked by the work for others; the in-house firm is still listed, never hidden"
    f = on[FIRM]
    assert {k: f[k] for k in ("verified_jobs", "remote_jobs", "commissioned", "stars_avg", "stars_n")} == \
        {"verified_jobs": 2, "remote_jobs": 1, "commissioned": 1, "stars_avg": 4.0, "stars_n": 1}
    assert f["last_settled_at"] == _h(16).isoformat()
    assert f["split"] == {"rule": "related_party/1",
                          "for_others": {"verified_jobs": 2, "remote_jobs": 1, "commissioned": 1},
                          "in_house": {"verified_jobs": 1, "remote_jobs": 0, "commissioned": 2},
                          "not_stated": {"verified_jobs": 2, "remote_jobs": 1, "commissioned": 0}}, f["split"]
    g = on[FIRM_G]
    assert (g["verified_jobs"], g["commissioned"], g["stars_avg"], g["last_settled_at"]) == (0, 0, None, None)
    assert g["split"]["in_house"] == {"verified_jobs": 5, "remote_jobs": 0, "commissioned": 5}
    assert f["member_work"] == tr.empty_member_work("on")


async def test_the_listed_organizations_read_the_same(books, monkeypatch):
    from agentvault_registry.routers import organizations
    monkeypatch.setattr("agentvault_registry.core.public_url.public_ui_origin", lambda: "https://a.example")
    monkeypatch.setattr("agentvault_registry.core.public_url.public_ui_url_static", lambda: "https://a.example/ui")

    async def listed():
        async with books() as db:
            out = await organizations.list_listed_organizations(limit=200, offset=0, db=db)
        return {o["id"]: o for o in out["organizations"]}

    off = await listed()
    assert (off[FIRM]["settled_work"], off[FIRM]["settled_work_remote"], off[FIRM_G]["settled_work"]) == (5, 2, 5)
    assert off[ORG_W]["member_work"] == {"jobs": 11, "commissioned": 1}, "the members' own work, every order, as before"
    assert all("split" not in o for o in off.values())

    _mode(monkeypatch, "on")
    on = await listed()
    assert (on[FIRM]["settled_work"], on[FIRM]["settled_work_remote"], on[FIRM_G]["settled_work"]) == (2, 1, 0)
    assert on[FIRM]["split"] == {"rule": "related_party/1",
                                 "for_others": {"settled_work": 2, "settled_work_remote": 1},
                                 "in_house": {"settled_work": 1, "settled_work_remote": 0},
                                 "not_stated": {"settled_work": 2, "settled_work_remote": 1}}
    assert on[FIRM_G]["split"]["in_house"] == {"settled_work": 5, "settled_work_remote": 0}
    assert on[ORG_W]["member_work"] == {"jobs": 3, "commissioned": 0, "split": {
        "rule": "related_party/1", "for_others": {"jobs": 3, "commissioned": 0}, "in_house": {"jobs": 4, "commissioned": 1},
        "not_stated": {"jobs": 4, "commissioned": 0}}}, on[ORG_W]["member_work"]


async def test_the_members_work_and_the_remote_firm_work_read_the_same(books, monkeypatch):
    async with books() as db:
        assert await tr.member_agents_work(db, [ORG_W]) == {ORG_W: {"jobs": 11, "commissioned": 1}}
        assert await tr.remote_firm_work(db) == {FIRM: {"jobs": 2, "last_settled": _h(17)}}
    _mode(monkeypatch, "on")
    async with books() as db:
        member = await tr.member_agents_work(db, [ORG_W])
        remote = await tr.remote_firm_work(db)
    assert member[ORG_W]["jobs"] == 3 and member[ORG_W]["split"]["in_house"] == {"jobs": 4, "commissioned": 1}
    assert remote == {FIRM: {"jobs": 1, "last_settled": _h(16), "all_jobs": 2, "split": {"for_others": 1, "in_house": 0, "not_stated": 1}}}


# ── the card the federation exports, and the reading ─────────────────────────────────────────────────────────────────────

async def _feed(mk, monkeypatch):
    from agentvault_registry.routers.federation_sync import get_agent_cards_for_sync
    monkeypatch.setattr("agentvault_registry.core.public_url.public_base_url_static", lambda: "https://a.example")
    async with mk() as db:
        page = await get_agent_cards_for_sync(since=None, limit=100, paged=False, peer_protocol_version="1.0", listing_carry=False, db=db,
                                              spiffe_id="spiffe://b.example/registry/b", response=Response())
    cards = {}
    for c in page:
        c = c.model_dump(mode="json") if hasattr(c, "model_dump") else dict(c)
        cards[(c["card_data"] or {}).get("did")] = c["card_data"]
    assert {W, S, O} <= set(cards), set(cards)
    return cards


def _exported_compact(card):
    ext = [e for e in card["capabilities"]["extensions"] if e.get("uri") == tr.TRACK_RECORD_EXTENSION_URI]
    assert len(ext) == 1
    return ext[0]["params"]["compact"]


async def test_the_federation_export_carries_the_split_under_on_and_a_peer_reads_it_back(books, monkeypatch):
    _mode(monkeypatch, "on")
    cards = await _feed(books, monkeypatch)
    async with books() as db:
        want = await tr.compact_track_records(db, [W, S])
    for did in (W, S):
        assert _exported_compact(cards[did])["split"] == want[did]["split"], did
        got = tr.compact_from_card(cards[did])
        assert got is not None and got["split"] == want[did]["split"] and got["jobs"] == want[did]["jobs"], did
    assert tr.compact_from_card(cards[S])["split"]["in_house"]["jobs"] == 5, "on the peer, S's in-house work is shown, never hidden"
    assert tr.compact_shape(cards[W]) == 2


async def test_under_off_the_federation_export_carries_nothing_new(books, monkeypatch):
    cards = await _feed(books, monkeypatch)
    async with books() as db:
        want = await tr.compact_track_records(db, [W, S])
    for did in (W, S):
        assert _exported_compact(cards[did]) == want[did] and "split" not in want[did], did
        assert tr.compact_shape(cards[did]) == 1
    assert _exported_compact(cards[S])["jobs"] == 5 and _exported_compact(cards[W])["jobs"] == 11


def _reading_module():
    for cand in (pathlib.Path(__file__).resolve().parents[1] / "scripts" / "track_record_split_reading.py",
                 pathlib.Path("/w/scripts/track_record_split_reading.py")):
        if cand.exists():
            spec = importlib.util.spec_from_file_location("track_record_split_reading", cand)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    raise AssertionError("scripts/track_record_split_reading.py is not where the suite mounts the registry: the reading cannot be proven")


async def test_the_reading_script_reads_the_books_in_both_modes_and_writes_nothing(books, monkeypatch):
    """The instrument for the design's proof on a copy of EU's books (the review's finding 3): whatever this node's switch says, it reads
    the record off and on, names the agents of a developer, holds the control for every agent with only outside work, and its session is
    READ ONLY."""
    _mode(monkeypatch, "off")
    rd = _reading_module()
    async with books() as db:
        r = await rd.reading(db, dids=[O], developer=4)
        with pytest.raises(Exception, match="read-only transaction"):
            await db.execute(text("UPDATE guild_work_orders SET bounty = 0"))
        await db.rollback()
    named = {n["did"]: n for n in r["named"]}
    assert named[S] == {"did": S, "history": True, "off": {"jobs": 5, "mark": "Established"}, "on": {"jobs": 0, "mark": None},
                        "split": {"for_others": 0, "in_house": 5, "not_stated": 0}}, named[S]
    assert named[O]["off"] == named[O]["on"] == {"jobs": 2, "mark": "Proven"}
    assert named[C] == {"did": C, "history": False} and named[S_POSTER] == {"did": S_POSTER, "history": False}
    assert (r["agents"], r["only_outside"], r["only_outside_same"], r["only_outside_differ"]) == (7, 2, 2, [])
    assert (r["with_in_house"], r["with_not_stated"]) == (5, 3)
    async with books() as db:
        assert (await db.execute(text("SELECT sum(bounty) FROM guild_work_orders"))).scalar() > 0, "nothing was written"
