"""V0677 77-R3 (order gwo_9721f09ddf363895fc13df9b; DESIGN_2026-11-25_INHOUSE_WORK.md, part R3) on a REAL PostgreSQL: the design's proof for R3,
"after the replay the trust edges equal a fresh computation from the order books, and the supply delta is untouched (no unit moves)".

  - The past is written by the real edge writers: the Guild's fold for every verified order and every received travel credential (as before
    V0677), and a transfer's signal on one of the same edges. Then TRUST_FOLD_MODE=on and the replay. Then a fresh computation, in a schema
    of its own, by the same writers, of only what the rule scores (and the transfer): every row equal. The replay's own verify agrees; a
    second run finds nothing to do; no HTTP call, no escrow leg and no ledger event is made; every version 1 receipt's digest is unchanged;
    the bond's raters, transactions and volume and a workflow's proven orders read work for others.
  - The rollback puts every row and mark back: the plan is then the same plan again.
  - A row that holds less than the books say is reported and left alone (never driven below what it holds).
  - A plan the books have outgrown since it was read is refused, and nothing changes.
  - The real settle under on folds work for others only and says so on the order's own log; switched off, the replay folds back what on held,
    and switched on again takes it out again.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE. Red before: no module trust_replay, no column trust_fold (migration 0287).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import subprocess
import sys
from decimal import Decimal

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import guild_reputation as gr  # noqa: E402
from agentvault_registry.services import local_trust_updater as ltu  # noqa: E402
from agentvault_registry.services import trust_replay as tr  # noqa: E402

ALEMBIC = pathlib.Path(__file__).resolve().parents[1] / "alembic"
T0 = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)

P, M, X, S = "did:a:poster", "did:a:mine", "did:a:mine-too", "did:a:stranger"
T, C, B, W, F = "did:a:treasury-a", "did:a:colleague", "did:a:bonded-worker", "did:a:home-worker", "did:a:firm-treasury"
R, HP, HP2 = "did:b:remote-worker", "did:b:host-poster", "did:b:host-poster-2"
AGENTS = {P: 1, M: 1, X: 1, S: 3, T: 2, C: 4, B: 6, W: 5, F: 5}

# id, poster, worker, relation recorded at the award, stars (None: the verified event carries none), bounty, minutes after T0, verified?
ORDERS = [
    ("gwo_m1", P, M, "same_developer", 5, "10", 1, True),
    ("gwo_s1", P, S, "unrelated", 4, "7.5", 2, True),
    ("gwo_s2", P, S, "unrelated", 2, "3", 3, True),
    ("gwo_c1", T, C, "same_organization", 5, "20", 4, True),
    ("gwo_r1", P, R, "not_stated", 5, "4", 5, True),                 # its worker is homed elsewhere and its home stated no owner
    ("gwo_x1", P, X, "same_developer", 3, "2", 7, True),             # on the edge a transfer wrote at minute 6
    ("gwo_m2", P, M, "same_developer", 1, "1.25", 8, True),
    ("gwo_s3", P, S, "same_organization", 5, "1", 9, True),          # in-house at ITS award: both sides in one organization then
    ("gwo_b1", C, B, "same_organization", 5, "6", 10, True),
    ("gwo_b2", S, B, "unrelated", 5, "8", 11, True),
    ("gwo_split", P, S, "same_developer", None, "5", 12, False),     # a dispute split: settled with no verified event, never folded
    ("gwo_nostars", P, S, "same_developer", None, "5", 13, True),   # a verified event with no stars: the fold wrote nothing
]
# id, poster on the host, worker here, the signed claim's extra fields, stars, bounty, minutes after T0
CREDENTIALS = [
    ("gtc_1", HP, W, {}, 4, "6", 14),                                               # version 1: states no relation
    ("gtc_2", HP2, W, {"party_relation": "unrelated"}, 3, "2", 15),                 # a host that signed unrelated into it
    ("gtc_3", HP, W, {"payee_did": F, "payee_org_id": "org-f"}, 5, "9", 16),        # firm work, folded to the firm's treasury here
]
TRANSFER = (P, X, Decimal("2.5"), 6)
SCORED = {"gwo_s1", "gwo_s2", "gwo_b2", "gtc_2"}


def _fresh_schema():
    """A wiped database, then `alembic upgrade head` (migration 0287 included), in a process of its own, once for the module."""
    code = ("import asyncio, os\n"
            "from sqlalchemy import text\n"
            "from sqlalchemy.ext.asyncio import create_async_engine\n"
            "async def wipe():\n"
            "    e = create_async_engine(os.environ['DATABASE_URL'])\n"
            "    async with e.begin() as c:\n"
            "        for s in ('DROP SCHEMA IF EXISTS fresh CASCADE', 'DROP SCHEMA IF EXISTS public CASCADE', 'CREATE SCHEMA public'):\n"
            "            await c.execute(text(s))\n"
            "    await e.dispose()\n"
            "asyncio.run(wipe())\n"
            "from alembic.config import Config\n"
            "from alembic import command\n"
            "c = Config()\n"
            f"c.set_main_option('script_location', {str(ALEMBIC)!r})\n"
            "command.upgrade(c, 'head')\n")
    r = subprocess.run([sys.executable, "-c", code], env=dict(os.environ, DATABASE_URL=URL), capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, r.stderr[-3000:]


@pytest.fixture(scope="module")
def schema():
    _fresh_schema()
    yield


@pytest.fixture
async def mk(schema, monkeypatch):
    monkeypatch.setenv("TRUST_FOLD_MODE", "on")
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS fresh CASCADE"))
        await conn.execute(text("TRUNCATE developers, agents, guild_work_orders, guild_order_events, guild_travel_credentials, local_trust_scores, "
                                "global_trust_vectors, guild_travel_openings RESTART IDENTITY CASCADE"))
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
def no_money(monkeypatch):
    """Any money path the replay could reach refuses loudly: the TEG is reached only over HTTP, the escrows only through these functions,
    and the ledger only through the emitter."""
    import httpx
    from agentvault_registry import event_emitter
    from agentvault_registry.services import escrow, guild_escrow

    received = []   # every reach of a money path, kept even where a caller's except would swallow the refusal

    def refuse(*a, **k):
        received.append((a[1:] if a else a, k))
        raise AssertionError("a unit would move: the replay reached a money path")
    monkeypatch.setattr(httpx.AsyncClient, "__init__", refuse)
    for mod in (escrow, guild_escrow):
        monkeypatch.setattr(mod, "escrow_payout", refuse)
        monkeypatch.setattr(mod, "escrow_deposit", refuse)
    monkeypatch.setattr(event_emitter, "get_event_emitter", refuse)
    yield received
    assert received == [], f"the replay reached a money path (the TEG, an escrow or the ledger emitter): {received}"


def _at(minutes):
    return T0 + dt.timedelta(minutes=minutes)


async def _people(s, agents=AGENTS):
    for dev in sorted(set(agents.values())):
        s.add(models.Developer(id=dev, name=f"d{dev}", email=f"d{dev}@example.org", hashed_password="x", handle=f"d{dev}", is_verified=True))
    await s.flush()
    for did, dev in agents.items():
        s.add(models.Agent(did=did, client_id=f"c-{did.split(':')[-1]}", hashed_client_secret="x", creator_developer_id=dev, status="active",
                           created_at=T0))
    await s.flush()


async def _order(s, oid, poster, worker, relation, stars, bounty, minutes, verified, *, status="settled"):
    s.add(models.GuildWorkOrder(id=oid, poster_did=poster, worker_did=worker, title=oid, bounty=Decimal(bounty), currency="ECU", fee_bps=0,
                                status=status, created_at=T0, awarded_at=T0, submitted_at=_at(minutes) if status != "awarded" else None,
                                settled_at=_at(minutes) if status == "settled" else None, party_relation=relation,
                                worker_home_registry="https://b.example" if worker.startswith("did:b:") else None))
    await s.flush()
    if verified:
        s.add(models.GuildOrderEvent(order_id=oid, seq=1, event_type="verified", actor_did=poster,
                                     payload=({"stars": stars} if stars is not None else {})))
    if status == "settled":
        s.add(models.GuildOrderEvent(order_id=oid, seq=2, event_type="settled", actor_did=poster, payload={}))
    await s.flush()


async def _credential(s, cid, poster, worker, claim, stars, bounty, minutes):
    rel = claim.get("party_relation")
    bundle = {"kind": "guild.work_credential.v1", "order_id": f"host-{cid}", "worker_did": worker, "poster_did": poster, "stars": stars,
              "signature_pubkey_id": "k1", **{k: v for k, v in claim.items() if k != "party_relation"}}
    if rel is not None:   # 78-CF: the host commits to its answer in a version 2 claim; the home keeps the opening that opened it
        from agentvault_registry.services import quantum_receipts as qr
        opening = {"party_relation": rel, "party_relation_because": None, "salt": "5a" * 32}
        bundle = {**bundle, "kind": "guild.work_credential.v2", "acceptance": None, "party_relation_commitment": qr.digest_of(opening)}
        await s.execute(text("INSERT INTO guild_travel_openings (host_registry, order_id, opening) VALUES ('https://b.example', :o, CAST(:x AS JSONB))"),
                        {"o": f"host-{cid}", "x": json.dumps(opening)})
    await s.execute(text(
        "INSERT INTO guild_travel_credentials (id, order_id, host_registry, worker_did, poster_did, stars, bounty, currency, bundle, pubkey_id, "
        "verified, received_at) VALUES (:i, :o, 'https://b.example', :w, :p, :s, :b, 'BCU', CAST(:bu AS JSONB), 'k1', TRUE, :at)"),
        {"i": cid, "o": f"host-{cid}", "w": worker, "p": poster, "s": stars, "b": Decimal(bounty), "bu": json.dumps(bundle), "at": _at(minutes)})


def _old_fold_target(poster, worker, claim):
    payee = claim.get("payee_did")
    return payee if payee and payee != worker and payee in AGENTS else worker


async def _past(mk):
    """The books and the trust edges as the code before V0677 left them: every verified order folded at its settle, every received
    credential at its first delivery, and one transfer's signal, in the order they happened."""
    writes = []
    for oid, poster, worker, rel, stars, bounty, minutes, verified in ORDERS:
        if verified and stars is not None:
            writes.append((minutes, "fold", (poster, worker, stars, float(Decimal(bounty)))))
    for cid, poster, worker, claim, stars, bounty, minutes in CREDENTIALS:
        writes.append((minutes, "fold", (poster, _old_fold_target(poster, worker, claim), stars, float(Decimal(bounty)))))
    writes.append((TRANSFER[3], "transfer", TRANSFER[:3]))
    async with mk() as s:
        await _people(s)
        for row in ORDERS:
            await _order(s, *row)
        for row in CREDENTIALS:
            await _credential(s, *row)
        for _m, kind, args in sorted(writes, key=lambda w: w[0]):
            if kind == "fold":
                await gr.fold_work_reputation(s, *args)
            else:
                await ltu._upsert_local_trust(s, args[0], args[1], satisfactory_delta=1, volume_delta=args[2])
        await s.commit()


async def _fresh(mk):
    """A fresh computation from the books, in a schema of its own, by the same writers: only what the rule scores, and the transfer."""
    async with mk() as s:
        await s.execute(text("CREATE SCHEMA fresh"))
        await s.execute(text("CREATE TABLE fresh.local_trust_scores (LIKE public.local_trust_scores INCLUDING ALL)"))
        await s.commit()
    engine = create_async_engine(URL, connect_args={"server_settings": {"search_path": "fresh,public"}})
    writes = [(minutes, "fold", (poster, worker, stars, float(Decimal(bounty))))
              for oid, poster, worker, rel, stars, bounty, minutes, verified in ORDERS if oid in SCORED]
    writes += [(minutes, "fold", (poster, _old_fold_target(poster, worker, claim), stars, float(Decimal(bounty))))
               for cid, poster, worker, claim, stars, bounty, minutes in CREDENTIALS if cid in SCORED]
    writes.append((TRANSFER[3], "transfer", TRANSFER[:3]))
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        for _m, kind, args in sorted(writes, key=lambda w: w[0]):
            if kind == "fold":
                await gr.fold_work_reputation(s, *args)
            else:
                await ltu._upsert_local_trust(s, args[0], args[1], satisfactory_delta=1, volume_delta=args[2])
        await s.commit()
    await engine.dispose()


async def _rows(mk, table="public.local_trust_scores", *, whole=False):
    cols = "id, from_did, to_did, satisfactory, unsatisfactory, local_trust, normalized, tx_volume, last_updated" if whole else \
        "from_did, to_did, satisfactory, unsatisfactory, local_trust, tx_volume"
    async with mk() as s:
        return {(r[1], r[2]) if whole else (r[0], r[1]): tuple(r) for r in
                (await s.execute(text(f"SELECT {cols} FROM {table} ORDER BY from_did, to_did"))).all()}


async def _marks(mk):
    async with mk() as s:
        ev = (await s.execute(text("SELECT order_id, event_type, actor_did, payload FROM guild_order_events "
                                   "WHERE event_type IN ('trust_unfolded', 'trust_refolded') ORDER BY order_id, seq"))).all()
        cr = dict((await s.execute(text("SELECT id, trust_fold FROM guild_travel_credentials ORDER BY id"))).all())
    return [tuple(e[:3]) for e in ev], [e[3] for e in ev], cr


async def _receipts(mk):
    from agentvault_registry.services import track_record
    out = {}
    async with mk() as s:
        for did in (M, X, S, C, B):
            for row in await track_record.track_record_detail(s, did, limit=50):
                if row["kind"] == "local":
                    out[row["order_id"]] = row["receipt_digest"]
    return out


async def _replay(mk, run="r3-test"):
    async with mk() as s:
        p = await tr.plan(s)
    async with mk() as s:
        out = await tr.apply(s, expect=p["digest"], run=run)
        await s.commit()
    return p, out


async def test_after_the_replay_the_trust_edges_equal_a_fresh_computation_from_the_books_and_no_unit_moves(mk, no_money):
    from agentvault_registry.services import reputation_bond as rb
    await _past(mk)
    receipts = await _receipts(mk)
    async with mk() as s:
        bond_before = (await rb.activity_batch(s, [B]))[B]
    assert (bond_before["rated_peers"], bond_before["transactions"], bond_before["volume"]) == (2, 2, Decimal("14"))

    p, out = await _replay(mk)
    changed = {(e["from"], e["to"]): e["action"] for e in p["edges"]}
    assert changed == {(P, M): "delete", (P, S): "update", (T, C): "delete", (P, R): "delete", (P, X): "update", (C, B): "delete",
                       (HP, W): "delete", (HP, F): "delete"}, changed
    assert p["short"] == [] and out["edges"] == 8 and out["sources"] == 9 and p["empties_table"] is False

    await _fresh(mk)
    after, fresh = await _rows(mk), await _rows(mk, "fresh.local_trust_scores")
    assert after == fresh, {"replayed": after, "fresh": fresh}
    assert after[(P, S)][2:] == (1, 1, 0.25, Decimal("10.5")), "the kept work for others, its latest rating"
    assert after[(P, X)][2:] == (1, 0, 1.0, Decimal("2.5")), "the transfer's evidence kept whole; local_trust its writer's formula"

    async with mk() as s:
        v = await tr.verify(s)
    assert v["ok"] is True and v["pending"] == 0 and v["short"] == [] and v["mismatched"] == [], v

    events, payloads, creds = await _marks(mk)
    assert events == [(o, "trust_unfolded", "trust_replay") for o in ("gwo_b1", "gwo_c1", "gwo_m1", "gwo_m2", "gwo_r1", "gwo_s3", "gwo_x1")]
    assert {pl["run"] for pl in payloads} == {"r3-test"} and payloads[0]["relation"] == "same_organization"
    assert all(set(pl) == {"run", "rule", "mode", "from", "to", "relation", "stars", "satisfactory", "unsatisfactory", "volume"} for pl in payloads), \
        "the mark names the work's own DIDs, its counts and the relation's word: no owner reference, no name, no address"
    assert creds == {"gtc_1": "held", "gtc_2": None, "gtc_3": "held"}

    async with mk() as s:   # a second run finds nothing to do and changes nothing
        p2 = await tr.plan(s)
    assert p2["edges"] == [] and p2["short"] == []
    rows_before_second = await _rows(mk, whole=True)
    _p, out2 = await _replay(mk, run="r3-test-again")
    assert out2["edges"] == 0 and out2["sources"] == 0
    assert await _rows(mk, whole=True) == rows_before_second and (await _marks(mk))[0] == events

    assert await _receipts(mk) == receipts, "no version 1 receipt's digest changed"
    async with mk() as s:
        bond_after = (await rb.activity_batch(s, [B]))[B]
    assert (bond_after["rated_peers"], bond_after["transactions"], bond_after["volume"]) == (1, 1, Decimal("8")), \
        "the colleague's in-house rating is no longer a rater; the stranger's work for others still is"
    from agentvault_registry.services import workflows
    async with mk() as s:
        on = (await workflows._facts(s, S, None, [], {}, owners={}))["proven_orders"]
    assert on == 2, "work for others only: gwo_s1 and gwo_s2"


async def test_the_rollback_puts_every_row_and_mark_back(mk, no_money, monkeypatch):
    await _past(mk)
    before = await _rows(mk, whole=True)
    p, out = await _replay(mk)
    assert await _rows(mk, whole=True) != before
    async with mk() as s:
        back = await tr.rollback(s, p, out)
        await s.commit()
    assert back["restored"] == 8 and back["changed_since"] == []
    assert await _rows(mk, whole=True) == before, "every row back as it was, its id and clock included"
    events, _payloads, creds = await _marks(mk)
    assert events == [] and creds == {"gtc_1": None, "gtc_2": None, "gtc_3": None}
    async with mk() as s:
        assert (await tr.plan(s))["digest"] == p["digest"], "the books and the rows are as the plan read them"
    from agentvault_registry.services import workflows
    monkeypatch.setenv("TRUST_FOLD_MODE", "off")
    async with mk() as s:
        assert (await workflows._facts(s, S, None, [], {}, owners={}))["proven_orders"] == 5, "under off every settled order counts"


async def test_a_row_that_holds_less_than_the_books_say_is_reported_and_left_alone(mk, no_money):
    await _past(mk)
    async with mk() as s:
        await _people(s, {"did:a:poster-2": 7, "did:a:mine-2": 7, "did:a:mine-3": 7})
        # in-house work the books say folded, on a row that holds none of it (the fold never landed) ...
        await _order(s, "gwo_short", "did:a:poster-2", "did:a:mine-2", "same_developer", 5, "3", 20, True)
        # ... and on a row that holds only a transfer's evidence: two folds by the books, one interaction in the row
        await _order(s, "gwo_short2", "did:a:poster-2", "did:a:mine-3", "same_developer", 5, "1", 21, True)
        await _order(s, "gwo_short3", "did:a:poster-2", "did:a:mine-3", "same_developer", 4, "1", 22, True)
        await ltu._upsert_local_trust(s, "did:a:poster-2", "did:a:mine-3", satisfactory_delta=1, volume_delta=Decimal("9"))
        await s.commit()
    held_row = (await _rows(mk))[("did:a:poster-2", "did:a:mine-3")]
    p, out = await _replay(mk)
    assert {(x["from"], x["to"]) for x in p["short"]} == {("did:a:poster-2", "did:a:mine-2"), ("did:a:poster-2", "did:a:mine-3")}
    assert out["edges"] == 8, "everything else is replayed"
    rows = await _rows(mk)
    assert ("did:a:poster-2", "did:a:mine-2") not in rows and rows[("did:a:poster-2", "did:a:mine-3")] == held_row, \
        "a row is never driven below what it holds: the transfer's evidence stays whole"
    async with mk() as s:
        v = await tr.verify(s)
    assert v["ok"] is False and {(x["from"], x["to"]) for x in v["short"]} == {("did:a:poster-2", "did:a:mine-2"), ("did:a:poster-2", "did:a:mine-3")}
    assert v["settled"] is True and v["pending"] == v["pending_on_short_rows"] == 3 and v["mismatched"] == [], \
        "everything the replay may do is done: the only sources left pending are the three on the two short rows, which it leaves alone"
    events, _pl, _cr = await _marks(mk)
    assert not [e for e in events if e[0].startswith("gwo_short")], "their sources keep their state: nothing is marked done"


async def test_a_row_whose_counts_cover_its_books_but_whose_volume_does_not_is_short_and_left_alone(mk, no_money):
    """The review's finding 2: the guard reads the volume as well as the counts. Before migration 0171 (2026-09-04) tx_volume was an integer
    column, so a row folded then holds its counts and a rounded volume; it is reported and left whole, never written with a volume below the
    work it keeps or below zero."""
    async with mk() as s:
        await _people(s, {P: 1, M: 1, S: 3})
        await _order(s, "gwo_vol", P, M, "same_developer", 5, "3.7", 1, True)
        await gr.fold_work_reputation(s, P, M, 5, 3.7)
        await _order(s, "gwo_vol_s", P, S, "unrelated", 4, "1", 2, True)
        await gr.fold_work_reputation(s, P, S, 4, 1.0)
        await s.execute(text("UPDATE local_trust_scores SET tx_volume = 3 WHERE from_did = :f AND to_did = :t"), {"f": P, "t": M})
        await s.commit()
    before = await _rows(mk, whole=True)
    assert before[(P, M)][3:5] == (1, 0), "its counts cover its book; only its volume does not"
    p, out = await _replay(mk)
    assert [(x["from"], x["to"]) for x in p["short"]] == [(P, M)] and p["edges"] == [] and out["edges"] == 0
    assert Decimal(p["short"][0]["books"]["tx_volume"]) == Decimal("3.7")
    assert await _rows(mk, whole=True) == before, "the row is left whole"
    async with mk() as s:
        v = await tr.verify(s)
    assert [(x["from"], x["to"]) for x in v["short"]] == [(P, M)] and v["short"][0]["residual"][:2] == [0, 0]
    assert Decimal(v["short"][0]["residual"][2]) == Decimal("-0.7") and v["settled"] is True and v["ok"] is False


Y1, Y2, Y3 = "did:a:stranger-1", "did:a:stranger-2", "did:a:stranger-3"
# the review's finding 3: rows that hold a transfer's evidence AND kept work for others, the two writers in both orders.
# id, poster, worker, relation, stars, bounty, minutes; and the transfers' minutes, each of 2.5 on its edge
MIXED_ORDERS = [
    ("gwo_h1", P, Y1, "same_developer", 5, "2", 2), ("gwo_k1", P, Y1, "unrelated", 2, "3", 3),     # transfer at 1: the Guild wrote last
    ("gwo_h2", P, Y2, "same_developer", 5, "4", 4), ("gwo_k2", P, Y2, "unrelated", 4, "5", 5),     # transfer at 6: the transfer wrote last
    ("gwo_k3", P, Y3, "unrelated", 3, "7", 8), ("gwo_h3", P, Y3, "same_developer", 1, "6", 9),     # transfer at 7: the order of 7 and 8 is
]                                                                                                  # in no book (the held work wrote last)
MIXED_TRANSFERS = [(P, Y1, 1), (P, Y2, 6), (P, Y3, 7)]


async def _write_in_time_order(s, orders, transfers):
    writes = [(m, "fold", (po, wo, st, float(Decimal(b)))) for _o, po, wo, _r, st, b, m in orders]
    writes += [(m, "transfer", (f, t)) for f, t, m in transfers]
    for _m, kind, args in sorted(writes, key=lambda w: w[0]):
        if kind == "fold":
            await gr.fold_work_reputation(s, *args)
        else:
            await ltu._upsert_local_trust(s, args[0], args[1], satisfactory_delta=1, volume_delta=Decimal("2.5"))


async def test_a_mixed_row_with_kept_work_ends_on_the_writer_a_fresh_computation_ends_on_and_an_unknown_order_is_named(mk, no_money):
    """A row with a transfer's evidence and work for others kept: where the row's own local_trust says which writer came last, the replay
    writes what a fresh computation in time order writes (the latest kept rating, or the counts); where it cannot be told, the counts, and the
    plan names the row order_unknown. Counts and volume are a fresh computation's in every case."""
    async with mk() as s:
        await _people(s, {P: 1, Y1: 3, Y2: 3, Y3: 3})
        for oid, po, wo, rel, st, b, m in MIXED_ORDERS:
            await _order(s, oid, po, wo, rel, st, b, m, True)
        await _write_in_time_order(s, MIXED_ORDERS, MIXED_TRANSFERS)
        await s.commit()
    p, out = await _replay(mk)
    how = {(e["from"], e["to"]): (e["action"], e["kind"], e["local_trust_from"]) for e in p["edges"]}
    assert how == {(P, Y1): ("update", "mixed", "latest_kept_rating"), (P, Y2): ("update", "mixed", "counts"),
                   (P, Y3): ("update", "mixed", "order_unknown")}, how
    assert p["counts"]["order_unknown"] == 1 and out["edges"] == 3 and p["short"] == []
    async with mk() as s:
        await s.execute(text("CREATE SCHEMA fresh"))
        await s.execute(text("CREATE TABLE fresh.local_trust_scores (LIKE public.local_trust_scores INCLUDING ALL)"))
        await s.commit()
    engine = create_async_engine(URL, connect_args={"server_settings": {"search_path": "fresh,public"}})
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        await _write_in_time_order(s, [o for o in MIXED_ORDERS if o[3] == "unrelated"], MIXED_TRANSFERS)
        await s.commit()
    await engine.dispose()
    after, fresh = await _rows(mk), await _rows(mk, "fresh.local_trust_scores")
    assert after[(P, Y1)] == fresh[(P, Y1)] and after[(P, Y1)][2:5] == (1, 1, 0.25), "the Guild wrote last: the kept work's rating"
    assert after[(P, Y2)] == fresh[(P, Y2)] and after[(P, Y2)][2:5] == (2, 0, 2.0), "the transfer wrote last: its formula"
    assert after[(P, Y3)][2:4] == fresh[(P, Y3)][2:4] and after[(P, Y3)][5] == fresh[(P, Y3)][5], "counts and volume as fresh"
    assert (after[(P, Y3)][4], fresh[(P, Y3)][4]) == (2.0, 0.5), "the order was in no book: the counts formula, and the plan named the row"
    async with mk() as s:
        assert (await tr.verify(s))["ok"] is True


async def test_a_plan_the_books_have_outgrown_is_refused_and_changes_nothing(mk, no_money):
    await _past(mk)
    async with mk() as s:
        p = await tr.plan(s)
    async with mk() as s:   # meanwhile an in-house order settles on one of the plan's rows, before the rule was on for it
        await _order(s, "gwo_late", P, M, "same_developer", 5, "2", 30, True)
        await gr.fold_work_reputation(s, P, M, 5, 2.0)
        await s.commit()
    rows = await _rows(mk, whole=True)
    async with mk() as s:
        with pytest.raises(tr.ReplayRefused):
            await tr.apply(s, expect=p["digest"], run="r3-stale")
        await s.rollback()
    assert await _rows(mk, whole=True) == rows and (await _marks(mk))[0] == []


async def test_a_replay_that_would_leave_the_trust_table_empty_is_refused_unless_asked(mk, no_money):
    """An EMPTY local_trust_scores makes the next EigenTrust epoch rebuild it from the event store's transfers (services/eigentrust_engine.py,
    step 0), escrow and treasury legs included: a replay that would empty it says so in its plan and is refused unless asked."""
    async with mk() as s:
        await _people(s, {P: 1, M: 1})
        await _order(s, "gwo_only", P, M, "same_developer", 5, "4", 1, True)
        await gr.fold_work_reputation(s, P, M, 5, 4.0)
        await s.commit()
    async with mk() as s:
        p = await tr.plan(s)
    assert p["empties_table"] is True and [(e["from"], e["to"], e["action"]) for e in p["edges"]] == [(P, M, "delete")]
    rows = await _rows(mk, whole=True)
    async with mk() as s:
        with pytest.raises(tr.ReplayRefused, match="empty"):
            await tr.apply(s, expect=p["digest"], run="r3-empty")
        await s.rollback()
    assert await _rows(mk, whole=True) == rows and (await _marks(mk))[0] == []
    async with mk() as s:
        out = await tr.apply(s, expect=p["digest"], run="r3-empty-asked", allow_empty=True)
        await s.commit()
    assert out["edges"] == 1 and await _rows(mk) == {}
    async with mk() as s:
        assert (await tr.verify(s))["ok"] is True


async def test_the_real_settle_folds_work_for_others_only_and_off_folds_back_what_on_held(mk, no_money, monkeypatch):
    from agentvault_registry.routers import guild as G
    from agentvault_registry.services import guild_live_card
    paid = []

    async def payout(db, payee, amount, oid, *, ask_first=False):
        paid.append((payee, amount))

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(G, "_payout_with_royalty", payout)
    monkeypatch.setattr(G, "_resolve_worker_stake", nothing)
    monkeypatch.setattr(G, "_tr_touch", nothing)
    monkeypatch.setattr(G, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(G, "_guild_webhook", lambda *a, **k: None)
    monkeypatch.setattr(guild_live_card, "refresh_soon", lambda *a, **k: None)
    async with mk() as s:
        await _people(s)
        await _order(s, "gwo_live_in", P, M, "same_developer", None, "5", 40, False, status="submitted")
        await _order(s, "gwo_live_out", P, S, "unrelated", None, "5", 41, False, status="submitted")
        await s.commit()
    for oid in ("gwo_live_in", "gwo_live_out"):
        async with mk() as s:
            out = await G.settle_submitted_order(s, oid, actor="code-change:t", via="governed_code")
        assert out["status"] == "settled", "the work is paid and settled either way: nothing is refused"
    assert [x[0] for x in paid] == [M, S]
    rows = await _rows(mk)
    assert (P, M) not in rows and rows[(P, S)][2:] == (1, 0, 1.0, Decimal("5")), rows
    async with mk() as s:
        notes = dict((await s.execute(text("SELECT order_id, payload->>'trust' FROM guild_order_events WHERE event_type='verified'"))).all())
        assert notes == {"gwo_live_in": "held", "gwo_live_out": "folded"}
        assert (await tr.verify(s))["ok"] is True

    monkeypatch.setenv("TRUST_FOLD_MODE", "off")
    p, out = await _replay(mk, run="r3-off")
    assert [(e["from"], e["to"], e["action"]) for e in p["edges"]] == [(P, M, "insert")] and out["sources"] == 1
    assert (await _rows(mk))[(P, M)][2:] == (1, 0, 1.0, Decimal("5")), "folded back exactly as the settle would have"
    async with mk() as s:
        assert (await tr.verify(s))["ok"] is True

    monkeypatch.setenv("TRUST_FOLD_MODE", "on")
    p, out = await _replay(mk, run="r3-on-again")
    assert [(e["from"], e["to"], e["action"]) for e in p["edges"]] == [(P, M, "delete")]
    assert (P, M) not in await _rows(mk)
    events, _pl, _cr = await _marks(mk)
    assert events == [("gwo_live_in", "trust_refolded", "trust_replay"), ("gwo_live_in", "trust_unfolded", "trust_replay")]
