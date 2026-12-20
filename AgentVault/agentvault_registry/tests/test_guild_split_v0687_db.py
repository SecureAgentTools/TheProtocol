"""V0687 87-SP: a disputed Guild order is split by the rules a contract's split follows, on a REAL PostgreSQL through the routes' own functions (an
administrator's resolve, a ruling on the order's record) and the Guild's reaper.

  - what is divided is what the escrow still holds, and each side is paid once. A worker on another registry, or at an operator of this one, is
    paid like a worker here: the market sends the share home, whatever its size;
  - a split that cannot be made now is refused with what it waits for, the ruler reads the same sentence before the ruling, and nothing changes;
  - a split whose payout stopped stays owed: the reaper finishes it, and so does any administrator who goes on with it, as it was begun;
  - a payout of the order that is held comes first, and a hold on the funds of the side that pays is waited for;
  - the administrators' queue shows a split that is held, or has not ended by itself within the hour.

The ledger is the double of test_contract_units_move_once_v0686_db, and the send route answers as paid. Skipped unless ORGS_TEST_DB names a
throwaway database it may WIPE.
"""
from __future__ import annotations

import asyncio
import os
import uuid
from decimal import Decimal

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from tests.test_contract_split_remote_v0686_db import CANNOT, GATEWAY, market  # noqa: E402,F401
from tests.test_contract_units_move_once_v0686_db import (AUTHOR, FEES, FULL, POSTER, REMOTE, THERE, TREASURY, WORKER, _no, _order, _rule,  # noqa: E402,F401
                                                          _run, _sql, mk)
from tests.test_mirrored_contract_v0686_db import _agent, _request  # noqa: E402

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import guild_order_reaper as reaper  # noqa: E402
from agentvault_registry.routers import guild  # noqa: E402
from agentvault_registry.services import dispute_queue, dispute_settlement, exchange_service as market_service, funds_hold, held_payout  # noqa: E402

HALF, STAKE = FULL / 2, Decimal(10)
OPERATOR, AT_OPERATOR = "operator-one", "did:theprotocol:operator-one:worker"
WORKERS = {"here": (WORKER, None), "there": (REMOTE, THERE), "operator": (AT_OPERATOR, OPERATOR)}      # the worker, and its home when that is elsewhere
AWAY = ["there", "operator"]
SLASHED, RELEASED = (f"stake_{way}:{WORKER[-12:]}" for way in ("slash", "release"))
ADMIN, OTHER_ADMIN = 3, 4
NOTE = "as both agreed"


@pytest.fixture
async def board(mk, market):
    """The market, an operator of this registry with its worker's card, and a second administrator."""
    for column in ("resolved_worker_amt", "resolved_poster_amt"):      # migration 0119
        await _sql(mk, f"ALTER TABLE guild_work_orders ADD COLUMN IF NOT EXISTS {column} NUMERIC(30,10)")
    async with mk() as db:
        if await db.get(models.Developer, OTHER_ADMIN) is None:
            db.add(models.Developer(id=OTHER_ADMIN, name="admin2", email="admin2@example.org", hashed_password="x", handle="admin2", is_verified=True,
                                    is_admin=True))
            await db.flush()
            db.add(models.PeerRegistry(name=OPERATOR, base_url="https://operator-one.example", trust_domain="operator-one.example", status="ACTIVE",
                                       owner_developer_id=1, admin_contact_email="ops@operator-one.example", discovery_auth_info={}))
        if (await db.execute(select(models.AgentCard).where(models.AgentCard.agent_did == AT_OPERATOR))).first() is None:
            db.add(models.AgentCard(id=uuid.uuid4(), developer_id=1, agent_did=AT_OPERATOR, name="worker", is_active=True, card_data={
                "name": "worker", "federation_metadata": {"spiffe_id": "spiffe://operator-one.example/agent/worker",
                                                          "origin_registry_name": OPERATOR}}))
        await db.commit()
    return market


async def _disputed(mk, where="here", *, stake=None, stake_at=None, payee=None) -> str:
    """A disputed order of 100 with its open record, and the stake its worker set aside: here, or at the registry that is named."""
    (worker, home), (oid, _cid) = WORKERS[where], await _order(mk, "disputed", remote=where != "here")
    async with mk() as db:
        record = models.Dispute(status="OPEN", complainant_did=POSTER, defendant_did=WORKER, evidence=[], guild_order_id=oid,
                                reason="rejected_by_poster", filed_by="party")
        db.add(record)
        await db.flush()
        await db.execute(text("UPDATE guild_work_orders SET worker_did = :w, worker_home_registry = :h, payee_did = :p, dispute_id = :d WHERE id = :o"),
                         {"w": worker, "h": home, "p": payee, "d": str(record.id), "o": oid})
        if stake:
            await db.execute(text("INSERT INTO guild_bids (order_id, bidder_did, price, status, stake_amount, stake_escrow_ref, stake_status) "
                                  "VALUES (:o, :w, 100, 'awarded', :a, :r, 'held')"),
                             {"o": oid, "w": worker, "a": stake, "r": f"remote:{stake_at}" if stake_at else f"guildref:{oid}:stake"})
        await db.commit()
    return oid


# ── the acts, and what is read after them ─────────────────────────────────────────────────────

def _resolve(share, who=ADMIN, note=NOTE):
    """An administrator's resolve on the board."""
    async def act(db, oid):
        return await guild.admin_resolve(oid, guild.DisputeResolveIn(worker_share=share, note=note), dev=await db.get(models.Developer, who), db=db)
    return act


async def _ruling(db, oid, ruling="IN_FAVOR_OF_DEFENDANT"):
    """A ruling on the order's record: for the worker, which gives it everything."""
    record = (await db.execute(text("SELECT id FROM disputes WHERE guild_order_id = :o"), {"o": oid})).scalar()
    return await _rule(db, record, ruling)


WAYS = [pytest.param(_resolve(0.5), HALF, id="resolve"), pytest.param(_ruling, FULL, id="ruling")]      # the act, and what it gives the worker


def _split_of(act, said) -> dict:
    return said["compensation"]["guild"]["split"] if act is _ruling else said


async def _shown(mk, oid, ruling="IN_FAVOR_OF_DEFENDANT", share=None) -> dict:
    """What the ruler reads before the ruling."""
    async with mk() as db:
        record = (await db.execute(select(models.Dispute).where(models.Dispute.guild_order_id == oid))).scalar_one()
        return (await dispute_settlement.preview(db, record, ruling, share))["money"]


async def _row(mk, table, where, oid) -> dict:
    async with mk() as db:
        return dict((await db.execute(text(f"SELECT * FROM {table} WHERE {where} = :o"), {"o": oid})).mappings().one())


async def _status(mk, oid) -> str:
    return (await _row(mk, "guild_work_orders", "id", oid))["status"]


async def _record(mk, oid) -> tuple:
    record = await _row(mk, "disputes", "guild_order_id", oid)
    return record["status"], record["ruling"], record["ruled_by"]


async def _trail(mk, oid) -> list:
    async with mk() as db:
        rows = (await db.execute(text("SELECT event_type, actor_did, payload FROM guild_order_events WHERE order_id = :o ORDER BY id"), {"o": oid})).all()
    return [tuple(r) for r in rows]


async def _kinds(mk, oid) -> list:
    return [kind for kind, _who, _said in await _trail(mk, oid)]


async def _credits(mk, oid) -> list:
    async with mk() as db:
        rows = (await db.execute(text("SELECT did, home_registry, amount, origin, status FROM exchange_gateway_credits "
                                      "WHERE ref LIKE 'guild-' || CAST(:o AS TEXT) || '-%' ORDER BY id"), {"o": oid})).all()
    return [tuple(r) for r in rows]


def _credit(where, amount, origin="guild_dispute", status="pending") -> tuple:
    return (*WORKERS[where], amount, origin, status)


def _got(where, share, *, stake=0) -> dict:
    """What the two sides have got: a worker's share that goes to another registry is with the market's gateway."""
    worker, home = WORKERS[where]
    return {who: due for who, due in ((GATEWAY if home else worker, share), (POSTER, FULL - share + stake)) if due}


async def _later(mk, oid, minutes) -> None:
    """This many minutes pass for the order."""
    for statement in ("UPDATE guild_order_events SET created_at = created_at - make_interval(mins => CAST(:m AS INTEGER)) WHERE order_id = :o",
                      "UPDATE guild_work_orders SET created_at = created_at - make_interval(mins => CAST(:m AS INTEGER)) WHERE id = :o"):
        await _sql(mk, statement, o=oid, m=minutes)


async def _round(mk) -> None:
    """One round of the reaper's sweeps that end a stopped order, in its own order."""
    async with mk() as db:
        await reaper._sweep_stuck_money_states(db)
        await reaper._sweep_owed_splits(db)


async def _event(mk, oid, kind, actor, said="{}") -> None:
    await _sql(mk, "INSERT INTO guild_order_events (order_id, seq, event_type, actor_did, payload) SELECT CAST(:o AS VARCHAR), COALESCE(MAX(seq), 0) + 1, "
                   "CAST(:e AS VARCHAR), CAST(:a AS VARCHAR), CAST(:p AS JSONB) FROM guild_order_events WHERE order_id = CAST(:o AS VARCHAR)",
               o=oid, e=kind, a=actor, p=said)


async def _untouched(mk, board, oid, *, sent=Decimal(0)) -> None:
    assert await _status(mk, oid) == "disputed" and await _trail(mk, oid) == [] and await _record(mk, oid) == ("OPEN", None, None)
    assert board.out(oid) == sent and await _credits(mk, oid) == []


# ── where the units go ────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("act, share", WAYS)
@pytest.mark.parametrize("where", WORKERS)
async def test_each_side_is_paid_once_wherever_the_worker_is(mk, board, act, share, where):
    (worker, home), oid = WORKERS[where], await _disputed(mk, where)
    shown = await _shown(mk, oid)
    assert shown["moves"] is True and shown["worker_home"] == home and Decimal(shown["worker_gets"]) == Decimal(shown["escrow"]) == FULL, shown
    said = _split_of(act, await _run(mk, act, oid))
    way = {"rail": "gateway_repat"} if home else {}
    assert (said["status"], said["worker_paid"], said["poster_refunded"], said.get("rail")) == ("settled", share, FULL - share, way.get("rail"))
    assert board.paid(oid) == _got(where, share) and await _credits(mk, oid) == ([_credit(where, share)] if home else [])
    order = await _row(mk, "guild_work_orders", "id", oid)
    assert order["status"] == "settled" and order["settled_at"] is not None
    assert (order["resolved_worker_amt"], order["resolved_poster_amt"]) == ((share, FULL - share) if home else (None, None))
    (claimed, _by, claim), (ended, by, end) = await _trail(mk, oid)
    assert (claimed, ended, by) == ("resolving", "settled", "admin:3") and claim["owed"] is True and claim["via"] == ("ddr_ruling" if act is _ruling else "admin_resolve")
    assert (Decimal(end["worker"]), Decimal(end["poster"]), end.get("rail")) == (share, FULL - share, way.get("rail"))
    assert await _record(mk, oid) == ("CLOSED", "IN_FAVOR_OF_DEFENDANT" if act is _ruling else "DISMISSED", ADMIN)
    if home:
        assert await _run(mk, market_service.repatriate_gateway_credits) == 1 and board.sends == [(worker, share)], "the market's worker sent it home"
        assert await _credits(mk, oid) == [_credit(where, share, status="paid")]
    assert "not disputed" in await _no(mk, _resolve(0.5), oid) and board.out(oid) == FULL


async def test_the_account_the_work_is_paid_to_gets_the_share(mk, board):
    """The account of the worker's organization, where the order names one, as when the order is settled."""
    oid = await _disputed(mk, payee=AUTHOR)
    await _run(mk, _resolve(0.5), oid)
    assert board.paid(oid) == {AUTHOR: HALF, POSTER: HALF}


async def test_a_small_share_goes_home_whole_and_a_fragment_still_waits_for_more(mk, board):
    oid, small = await _disputed(mk, "there"), Decimal("0.3")
    await _sql(mk, "UPDATE guild_work_orders SET bounty = 0.6 WHERE id = :o", o=oid)
    await _run(mk, _resolve(0.5), oid)
    assert small < market_service.REPAT_DUST and await _credits(mk, oid) == [_credit("there", small)]
    await _sql(mk, "INSERT INTO exchange_gateway_credits (did, home_registry, currency, amount, origin, ref) VALUES (:d, :h, 'ECU', 0.3, 'dividend', 'f')",
               d=REMOTE, h=THERE)
    await _run(mk, market_service.repatriate_gateway_credits)
    assert board.sends == [(REMOTE, small)] and await _credits(mk, oid) == [_credit("there", small, status="paid")]


@pytest.mark.parametrize("share, way, to", [(1, "released", WORKER), (0.99, "slashed", POSTER), (0, "slashed", POSTER)])
async def test_the_workers_stake_goes_back_with_the_whole_bounty_and_to_the_poster_otherwise(mk, board, share, way, to):
    oid = await _disputed(mk, stake=STAKE)
    shown = await _shown(mk, oid, "DISMISSED", Decimal(str(share)))
    assert shown["stake"] == {"amount": "10.0000000000", "goes_to": f"the {'worker' if to == WORKER else 'poster'} ({way})"}
    said = await _run(mk, _resolve(share), oid)
    assert said["stake"]["to"] == to and (await _row(mk, "guild_bids", "order_id", oid))["stake_status"] == way
    assert board.out(oid) == FULL + STAKE and board.paid(oid)[to] == (FULL * Decimal(str(share)) if to == WORKER else FULL * (1 - Decimal(str(share)))) + STAKE


# ── what it cannot be split now for ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("cannot, why", CANNOT, ids=[f.__name__.strip("_") for f, _w in CANNOT])
async def test_a_share_that_cannot_travel_refuses_the_split_and_the_order_stays_disputed(mk, board, monkeypatch, cannot, why):
    oid = await _disputed(mk, "there", stake=STAKE)
    await cannot(mk, monkeypatch)
    shown = await _shown(mk, oid)
    assert shown["moves"] is False and why in shown["why"] and f"Guild order {oid}" in shown["why"] and THERE in shown["why"], shown
    assert "Nothing is paid and the order stays disputed" in shown["why"]
    for act in (_resolve(0.5), _ruling):
        assert await _no(mk, act, oid) == shown["why"], "the preview and the refusal say the same"
        await _untouched(mk, board, oid)
    back = await _shown(mk, oid, "IN_FAVOR_OF_COMPLAINANT")
    assert back["moves"] is True and back["worker_home"] is None, "no registry is named where nothing goes"
    await _run(mk, _resolve(0), oid)
    assert board.paid(oid) == {POSTER: FULL + STAKE} and await _status(mk, oid) == "settled", "a split with nothing for the worker needs no way there"


async def test_nothing_is_claimed_while_the_ledger_cannot_be_asked(mk, board):
    oid, board.readable = await _disputed(mk), False
    shown = await _shown(mk, oid)
    assert shown["moves"] is False and f"could not be asked what Guild order {oid} has paid already" in shown["why"], shown
    for act in (_resolve(0.5), _ruling):
        assert await _no(mk, act, oid, code=503) == shown["why"]
    await _untouched(mk, board, oid)
    board.readable = True
    await _run(mk, _resolve(0.5), oid)
    assert board.paid(oid) == _got("here", HALF)


# a split that stopped before its claim said what each side gets: what the ledger shows of it, and the share it was begun with
BEGUN = [pytest.param("here", {"split_worker": 40}, 0.4, "0.4", id="worker"), pytest.param("here", {"split_worker": 40, "split_poster": 60}, 0.4, "0.4", id="both"),
         pytest.param("here", {"split_poster": 100}, 0, "0", id="poster"), pytest.param("there", {"split_worker_xfge": 40}, 0.4, "0.4", id="gateway")]


@pytest.mark.parametrize("where, moved, share, named", BEGUN)
async def test_a_split_that_was_begun_is_finished_as_it_was_begun(mk, board, where, moved, share, named):
    oid, payees = await _disputed(mk, where), {"split_worker": WORKER, "split_worker_xfge": GATEWAY, "split_poster": POSTER}
    for leg, amount in moved.items():
        board.row(f"ref:guildref:{oid}:{leg}|via:treasury", "reward_fund_guild_settle", TREASURY, payees[leg], amount)
    shown = await _shown(mk, oid)
    assert shown["moves"] is False and f"gave the worker a share of {named}, and a part of it is paid" in shown["why"], shown
    for act in (_resolve(0.5), _ruling):
        assert await _no(mk, act, oid) == shown["why"]
    await _untouched(mk, board, oid, sent=sum(moved.values()))
    board.forget()
    for _ in range(2):
        if await _status(mk, oid) == "disputed":
            await _run(mk, _resolve(share), oid)
    given = FULL * Decimal(str(share))
    assert board.paid(oid) == _got(where, given) and await _credits(mk, oid) == ([_credit(where, given)] if where != "here" else [])


@pytest.mark.parametrize("leg", ["settle", "settle_roy0", "settle_roy1", "settle_roy2", "settle_roy3"])
async def test_what_the_order_has_paid_already_is_not_divided(mk, board, leg):
    oid = await _disputed(mk)
    board.row(f"ref:guildref:{oid}:{leg}|via:treasury", "reward_fund_guild_settle", TREASURY, AUTHOR, 10)
    shown = await _shown(mk, oid, "DISMISSED", Decimal("0.5"))
    assert [Decimal(shown[k]) for k in ("escrow", "paid_before", "worker_gets", "poster_gets")] == [90, 10, 45, 45], shown
    await _run(mk, _resolve(0.5), oid)
    assert board.paid(oid) == {AUTHOR: 10, WORKER: 45, POSTER: 45}


async def test_units_that_a_settlement_left_at_the_gateway_go_home(mk, board):
    oid, parked = await _disputed(mk, "there"), Decimal("97.5")
    board.row(f"ref:guildref:{oid}:settle_xfge|via:treasury", "reward_fund_guild_settle", TREASURY, GATEWAY, parked)
    await _run(mk, _resolve(1), oid)
    assert board.paid(oid) == {GATEWAY: FULL}
    assert sorted(await _credits(mk, oid)) == sorted([_credit("there", parked, "guild_settle"), _credit("there", FULL - parked)])


@pytest.mark.parametrize("leg, way, to", [(SLASHED, "slashed", POSTER), (RELEASED, "released", WORKER)], ids=["slashed", "released"])
async def test_a_stake_that_left_already_goes_no_other_way(mk, board, leg, way, to):
    oid, share = await _disputed(mk, stake=STAKE), 1 if way == "slashed" else 0
    board.row(f"ref:guildref:{oid}:{leg}|via:treasury", "reward_fund_guild_refund", TREASURY, to, STAKE)
    assert f"({way})" in (await _shown(mk, oid, "DISMISSED", Decimal(share)))["stake"]["goes_to"]
    await _run(mk, _resolve(share), oid)
    assert board.out(oid) == FULL + STAKE and board.paid(oid)[to] == STAKE and (await _row(mk, "guild_bids", "order_id", oid))["stake_status"] == way


# ── a payout that stopped ─────────────────────────────────────────────────────────────────────

STOPS = [pytest.param("here", leg, id=f"here-{leg.partition(':')[0]}") for leg in ("split_worker", "split_poster", SLASHED)]
STOPS += [pytest.param(where, leg, id=f"{where}-{leg}") for where in AWAY for leg in ("split_worker_xfge", "split_poster")]


@pytest.mark.parametrize("where, leg", STOPS)
@pytest.mark.parametrize("ends", ["lost", "unanswered", "unsent", "refused"])
async def test_a_split_whose_payout_stopped_is_finished_once(mk, board, where, leg, ends):
    oid, stake = await _disputed(mk, where, stake=STAKE if where == "here" else None), STAKE if where == "here" else 0
    board.ends[leg] = [ends]
    said = await _no(mk, _resolve(0.5), oid, code=502)
    assert said.startswith(f"Guild order {oid} is split, but its payout is not confirmed: ") and "sends what is missing by itself" in said, said
    assert await _status(mk, oid) == "resolving" and await _kinds(mk, oid) == ["resolving", "payout_failed"], "the split stands and its payout is owed"
    assert await _record(mk, oid) == ("OPEN", None, None)
    shown = await _shown(mk, oid)
    assert shown["moves"] is False and "is split, but its payout is not confirmed" in shown["why"], shown
    assert await _no(mk, _ruling, oid) == shown["why"]

    sent = board.out(oid)
    board.forget()      # the keys have run out, as after a day
    await _round(mk)
    assert board.out(oid) == sent and await _status(mk, oid) == "resolving", "not at once"
    board.readable = False
    await _later(mk, oid, 6)
    await _round(mk)
    assert board.out(oid) == sent and await _kinds(mk, oid) == ["resolving", "payout_failed", "payout_failed"], "nothing is sent while the ledger cannot be asked"
    board.readable = True
    await _later(mk, oid, 6)
    await _round(mk)
    assert await _status(mk, oid) == "resolving", "the second try comes later than the first"
    await _later(mk, oid, 6)
    await _round(mk)
    assert board.paid(oid) == _got(where, HALF, stake=stake) and await _credits(mk, oid) == ([_credit(where, HALF)] if where != "here" else [])
    assert await _status(mk, oid) == "settled" and (await _trail(mk, oid))[-1][:2] == ("settled", "reaper")
    record = await _row(mk, "disputes", "guild_order_id", oid)
    assert (record["status"], record["ruling"], record["ruled_by"], record["ruling_note"]) == ("CLOSED", "DISMISSED", ADMIN, NOTE), "as the administrator split it"
    await _later(mk, oid, 60 * 24 * 2)
    board.forget()
    await _round(mk)
    assert board.out(oid) == FULL + stake, "and it is over"


async def test_a_ruling_whose_split_stopped_is_answered_as_made_and_its_split_finished(mk, board):
    oid = await _disputed(mk)
    board.ends["split_worker"] = ["lost"]
    said = await _run(mk, _ruling, oid)
    assert said["status"] == "CLOSED" and said["compensation"]["applied"] is False and said["compensation"]["guild"]["order_status"] == "resolving", said
    assert said["compensation"]["guild"]["split"].startswith(f"owed when the ruling was made: Guild order {oid} is split, but its payout is not confirmed"), said
    board.forget()
    await _later(mk, oid, 6)
    await _round(mk)
    assert board.paid(oid) == {WORKER: FULL} and await _status(mk, oid) == "settled"
    assert await _record(mk, oid) == ("CLOSED", "IN_FAVOR_OF_DEFENDANT", ADMIN)


async def test_a_stop_between_the_payout_and_its_credit_is_made_good(mk, board, monkeypatch):
    oid, write = await _disputed(mk, "there"), market_service._add_gateway_credit

    async def stops(*a, **kw):
        raise RuntimeError("the database went away")
    monkeypatch.setattr(market_service, "_add_gateway_credit", stops)
    await _no(mk, _resolve(0.5), oid, code=502)
    assert board.paid(oid) == {GATEWAY: HALF} and await _credits(mk, oid) == []
    monkeypatch.setattr(market_service, "_add_gateway_credit", write)
    board.forget()
    await _later(mk, oid, 6)
    await _round(mk)
    assert board.paid(oid) == _got("there", HALF) and await _credits(mk, oid) == [_credit("there", HALF)]


async def _cut_off(mk, oid, monkeypatch) -> None:
    """The process goes away right after the claim."""
    async def gone(*a, **kw):
        raise asyncio.CancelledError()
    with monkeypatch.context() as patch:
        patch.setattr(guild, "_pay_split", gone)
        with pytest.raises(asyncio.CancelledError):
            await _run(mk, _resolve(0.5), oid)
    assert await _kinds(mk, oid) == ["resolving"]


async def test_a_split_that_was_cut_off_after_its_claim_is_made(mk, board, monkeypatch):
    oid = await _disputed(mk)
    await _cut_off(mk, oid, monkeypatch)
    await _later(mk, oid, 29)
    await _round(mk)
    assert board.out(oid) == 0 and await _status(mk, oid) == "resolving", "its own request may still be under way"
    await _later(mk, oid, 2)
    shown = await _shown(mk, oid)
    assert "its request was cut off" in shown["why"], shown
    await _round(mk)
    assert board.paid(oid) == _got("here", HALF) and await _status(mk, oid) == "settled"


async def test_any_administrator_goes_on_with_a_split_that_stopped(mk, board):
    oid = await _disputed(mk, stake=STAKE)
    board.ends["split_poster"] = ["refused", "unsent"]
    await _no(mk, _resolve(0.5), oid, code=502)
    assert "with a worker's share of 0.5: only that split may be finished" in await _no(mk, _resolve(1, OTHER_ADMIN), oid)
    assert await _kinds(mk, oid) == ["resolving", "payout_failed"], "a refusal writes nothing"
    await _no(mk, _resolve(0.5, OTHER_ADMIN), oid, code=502)
    said = await _run(mk, _resolve(0.5, OTHER_ADMIN, note=None), oid)
    assert said["status"] == "settled" and board.paid(oid) == _got("here", HALF, stake=STAKE)
    assert [(kind, who) for kind, who, _said in await _trail(mk, oid)] == [
        ("resolving", "admin:3"), ("payout_failed", "admin:3"), ("payout_failed", "admin:4"), ("settled", "admin:4")]
    record = await _row(mk, "disputes", "guild_order_id", oid)
    assert (record["status"], record["ruled_by"], record["ruling_note"]) == ("CLOSED", OTHER_ADMIN, NOTE)


async def test_a_split_that_is_under_way_is_left_to_its_own_request(mk, board):
    oid = await _disputed(mk)
    held = board.pause("split_worker")
    first = asyncio.create_task(_run(mk, _resolve(0.5), oid))
    await asyncio.wait_for(held.reached.wait(), 20)
    for act in (_resolve(0.5, OTHER_ADMIN), _ruling):
        assert await _no(mk, act, oid) == (await _shown(mk, oid))["why"] == f"The split of Guild order {oid} is under way. Try again in a few minutes."
    await _round(mk)
    held.go.set()
    await asyncio.wait_for(first, 20)
    assert board.paid(oid) == _got("here", HALF) and await _kinds(mk, oid) == ["resolving", "settled"]


async def test_of_two_splits_at_once_one_is_made(mk, board):
    for _ in range(3):
        oid = await _disputed(mk)
        said = await asyncio.gather(_run(mk, _resolve(1), oid), _run(mk, _resolve(0, OTHER_ADMIN), oid), return_exceptions=True)
        (refused,) = [s for s in said if isinstance(s, Exception)]
        assert isinstance(refused, HTTPException) and refused.status_code == 409, refused
        assert board.out(oid) == FULL and len(board.paid(oid)) == 1 and await _kinds(mk, oid) == ["resolving", "settled"]


@pytest.mark.parametrize("late", ["elsewhere", "ok"], ids=["refused", "answered"])
async def test_who_comes_late_to_a_split_that_another_request_has_ended_writes_nothing(mk, board, monkeypatch, late):
    """The ledger refuses the late request, or answers it as it answered the first one."""
    announced, oid = [], await _disputed(mk)
    monkeypatch.setattr(guild, "_emit", lambda kind, *a, **kw: announced.append(kind))
    board.ends["split_poster"] = ["refused", "ok", late]
    await _no(mk, _resolve(0.5), oid, code=502)
    one = board.pause("split_poster")
    first = asyncio.create_task(_run(mk, _resolve(0.5), oid))
    await asyncio.wait_for(one.reached.wait(), 20)
    two = board.pause("split_poster")
    second = asyncio.create_task(_run(mk, _resolve(0.5, OTHER_ADMIN), oid))
    await asyncio.wait_for(two.reached.wait(), 20)
    one.go.set()
    await asyncio.wait_for(first, 20)
    two.go.set()
    if late == "ok":
        assert (await asyncio.wait_for(second, 20))["status"] == "settled"
    else:
        with pytest.raises(HTTPException) as e:
            await asyncio.wait_for(second, 20)
        assert (e.value.status_code, e.value.detail) == (409, "Order is settled, not disputed")
    assert await _kinds(mk, oid) == ["resolving", "payout_failed", "settled"] and announced == ["GuildOrderResolved"]
    assert board.paid(oid) == _got("here", HALF) and await _record(mk, oid) == ("CLOSED", "DISMISSED", ADMIN)


async def test_a_share_with_the_same_four_digits_goes_on_with_the_split_as_it_was_made(mk, board):
    """An answer names a share with four digits, so an administrator sends that."""
    oid = await _disputed(mk)
    board.ends["split_poster"] = ["refused"]
    await _no(mk, _resolve(0.99995), oid, code=502)
    assert "with a worker's share of 1:" in await _no(mk, _resolve(0.5), oid)
    said = await _run(mk, _resolve(1, OTHER_ADMIN), oid)
    assert said["worker_share"] == "0.99995" and board.paid(oid) == {WORKER: Decimal("99.995"), POSTER: Decimal("0.005")}
    assert await _record(mk, oid) == ("CLOSED", "DISMISSED", OTHER_ADMIN), "the poster got a part, so it is no ruling for the worker"


async def test_the_reapers_round_finishes_a_split_that_stopped(mk, board, monkeypatch):
    """The whole round, as it runs by itself."""
    await _sql(mk, "CREATE TABLE IF NOT EXISTS guild_remote_stakes (id VARCHAR(40) PRIMARY KEY, order_id VARCHAR(40), bidder_did VARCHAR(120), "
                   "amount NUMERIC(30,10), status VARCHAR(12), created_at TIMESTAMPTZ, resolved_at TIMESTAMPTZ)")      # migration 0119
    monkeypatch.setattr(reaper, "AsyncSessionLocal", mk)
    oid = await _disputed(mk)
    board.ends["split_poster"] = ["lost"]
    await _no(mk, _resolve(0.5), oid, code=502)
    await _later(mk, oid, 6)
    assert await reaper._sweep_once() == 1
    assert await _status(mk, oid) == "settled" and board.paid(oid) == _got("here", HALF)


async def test_a_payout_the_ledger_shows_with_another_amount_is_held_until_it_is_made_up(mk, board, monkeypatch):
    oid = await _disputed(mk)
    await _cut_off(mk, oid, monkeypatch)
    board.row(f"ref:guildref:{oid}:split_worker|via:fee_collector", "transfer", FEES, WORKER, 30)
    await _later(mk, oid, 31)
    for _ in range(3):
        await _round(mk)
        await _later(mk, oid, 60 * 24)
    assert board.out(oid) == 0 and await _kinds(mk, oid) == ["resolving", "payout_held"]
    held = f"Guild order {oid} is split, but its payout is held for an administrator: the ledger shows 30 under guildref:{oid}:split_worker, where 50"
    assert (await _shown(mk, oid))["why"].startswith(held) and (await _no(mk, _resolve(0.5), oid, code=502)).startswith(held)
    board.readable = False
    assert (await _no(mk, _resolve(0.5), oid, code=502)).startswith(held), "whatever came of a later attempt"
    board.readable = True
    assert (await _shown(mk, oid))["why"].startswith(held) and (await _kinds(mk, oid))[-2:] == ["payout_held", "payout_failed"] and board.out(oid) == 0
    board.row(f"ref:guildref:{oid}:split_worker|via:treasury", "reward_fund_guild_settle", TREASURY, WORKER, 20)
    await _later(mk, oid, 6)
    await _round(mk)
    assert await _status(mk, oid) == "settled" and board.paid(oid) == {WORKER: Decimal(20), POSTER: HALF}, "what was missing was sent by hand"


@pytest.mark.parametrize("where", ["here", "there"])
async def test_a_split_from_before_its_claim_said_what_each_side_gets_goes_back_to_disputed(mk, board, where):
    """The reaper marks the one whose worker is elsewhere as it marks a payout that stopped half-way. It is none: the work was verified once,
    and nothing left the escrow."""
    oid = await _disputed(mk, where)
    await _event(mk, oid, "settling", POSTER)
    await _sql(mk, "UPDATE guild_work_orders SET status = 'resolving' WHERE id = :o", o=oid)
    await _event(mk, oid, "resolving", "admin:3", '{"via": "admin_resolve"}')
    assert "is in flight" in (await _shown(mk, oid))["why"] and "not disputed" in await _no(mk, _resolve(0.5), oid)
    await _later(mk, oid, 31)
    await _round(mk)
    assert await _status(mk, oid) == "disputed" and board.out(oid) == 0
    await _run(mk, _resolve(0.5), oid)
    assert board.paid(oid) == _got(where, HALF)


async def test_a_settlement_here_that_the_ledger_refuses_is_split(mk, board):
    """The reaper brings it before the administrators, and it is no payout that is held: nothing of it can be on its way."""
    oid, _cid = await _order(mk, "submitted")
    await _sql(mk, "UPDATE guild_work_orders SET status = 'settling' WHERE id = :o", o=oid)
    await _event(mk, oid, "settling", POSTER)
    board.ends["settle"] = ["barred"]
    await _later(mk, oid, 31)
    await _round(mk)
    assert await _status(mk, oid) == "disputed" and await _kinds(mk, oid) == ["settling", "disputed"]
    await _run(mk, _resolve(0), oid)
    assert board.paid(oid) == {POSTER: FULL}


# ── holds on the funds of the side that pays ──────────────────────────────────────────────────

@pytest.mark.parametrize("order, share, holds, waits", [
    ({}, 0.5, {POSTER}, True), ({}, 0.5, {WORKER}, True), ({}, 0.5, None, True), ({}, 0.5, {AUTHOR}, False), ({}, 1, {WORKER}, False),
    ({}, 0, {POSTER}, False), ({"payee": POSTER}, 1, {POSTER}, False), ({"stake_at": THERE}, 0.5, {WORKER}, False)],
    ids=["poster", "worker-stake", "unreadable", "another", "worker-released", "poster-gets-all", "poster-is-paid", "stake-elsewhere"])
async def test_the_reaper_waits_for_a_hold_on_the_side_that_pays(mk, board, monkeypatch, order, share, holds, waits):
    """The poster's bounty pays the worker, and a slashed stake of the worker's pays the poster. What goes back to the account it came from
    waits for nothing, and a stake that another registry keeps pays nobody here."""
    async def told(*a):
        return True
    monkeypatch.setattr(guild, "_notify_home_stake", told)
    oid, beside = await _disputed(mk, stake=STAKE, **order), await _disputed(mk)
    for one, leg in ((oid, "split_worker" if share else "split_poster"), (beside, "split_poster")):
        board.ends[leg] = ["unsent"]
        await _no(mk, _resolve(share if one == oid else 0), one, code=502)
        await _later(mk, one, 60 * (2 if one == oid else 1))      # the one that waits is the older one

    async def purses(db, *a):
        return holds
    monkeypatch.setattr(reaper, "OWED_READ", 1)      # one that waits takes no other's place
    monkeypatch.setattr(funds_hold, "waiting_purses", purses)
    await _round(mk)
    if not waits:
        await _round(mk)
    assert await _status(mk, oid) == ("resolving" if waits else "settled") and await _status(mk, beside) == "settled"
    assert (board.out(oid) == 0) is waits


@pytest.mark.parametrize("held, site", [(POSTER, "guild_split"), (WORKER, "guild_split_stake")], ids=["poster", "worker-stake"])
async def test_an_administrators_split_waits_for_a_hold_whether_it_begins_or_goes_on(mk, board, monkeypatch, held, site):
    oid = await _disputed(mk, stake=STAKE)

    async def gate(db, payer, payee, where):
        if payer == held:
            raise HTTPException(423, detail=f"{payer} waits at {where}")
    with monkeypatch.context() as patch:
        patch.setattr(funds_hold, "payout_gate", gate)
        assert await _no(mk, _resolve(0.5), oid, code=423) == f"{held} waits at {site}"
    await _untouched(mk, board, oid)
    board.ends["split_worker"] = ["unsent"]
    await _no(mk, _resolve(0.5), oid, code=502)
    monkeypatch.setattr(funds_hold, "payout_gate", gate)
    assert await _no(mk, _resolve(0.5), oid, code=423) == f"{held} waits at {site}"
    assert board.out(oid) == 0 and await _kinds(mk, oid) == ["resolving", "payout_failed"]


# ── a payout that is held comes first ─────────────────────────────────────────────────────────

async def _held_settle(mk, board, *, cut_off=False) -> str:
    """A verified order whose transfer to the worker's registry has no known outcome, brought before an administrator by the reaper."""
    oid, _cid = await _order(mk, "submitted", remote=True)
    board.ends["transfer"] = ["lost"]
    if cut_off:
        await _sql(mk, "UPDATE guild_work_orders SET status = 'settling' WHERE id = :o", o=oid)
        await _event(mk, oid, "settling", POSTER)
    else:
        async with mk() as db:
            with pytest.raises(HTTPException) as e:
                await guild.verify(oid, guild.VerifyIn(accept=True), _request(), agent=await _agent(db, POSTER), db=db)
            assert e.value.status_code == 502, e.value.detail
    await _later(mk, oid, 31)
    await _round(mk)
    return oid


async def _held_dispute_payout(mk, board, *, cut_off=False) -> str:
    """The same for the share of an order that an earlier release had split and left to its poster to pay."""
    oid, _cid = await _order(mk, "disputed", remote=True)
    await _sql(mk, "UPDATE guild_work_orders SET status = 'resolved', resolved_worker_amt = 60, resolved_poster_amt = 40 WHERE id = :o", o=oid)
    board.ends["transfer"] = ["lost"]
    if cut_off:
        await _sql(mk, "UPDATE guild_work_orders SET status = 'resolving' WHERE id = :o", o=oid)
        await _event(mk, oid, "resolving", POSTER, '{"via": "dispute_payout"}')
    else:
        async with mk() as db:
            with pytest.raises(HTTPException) as e:
                await guild.dispute_payout(oid, _request(), agent=await _agent(db, POSTER), db=db)
            assert e.value.status_code == 502, e.value.detail
    await _later(mk, oid, 31)
    await _round(mk)
    return oid


@pytest.mark.parametrize("cut_off", [False, True], ids=["unknown", "cut-off"])
@pytest.mark.parametrize("held, leg, amount", [(_held_settle, "settle", FULL), (_held_dispute_payout, "dispute_payout", Decimal(60))], ids=["settle", "dispute-payout"])
async def test_an_order_whose_payout_is_held_is_not_split(mk, board, held, leg, amount, cut_off):
    oid = await held(mk, board, cut_off=cut_off)
    assert await _status(mk, oid) == "disputed"
    async with mk() as db:
        found = await held_payout.read(db, oid)
    assert (found.leg, found.amount and Decimal(found.amount), found.agent) == (leg, None if cut_off else amount, None if cut_off else POSTER)
    sent, kinds = board.out(oid), await _kinds(mk, oid)
    shown = await _shown(mk, oid)
    assert shown["moves"] is False and shown["why"] == held_payout.waits(oid)
    assert shown["why"].endswith("End that payout first: as paid it settles the order, and as not paid the order can be split.")
    for act in (_resolve(0.5), _resolve(0), _ruling):
        assert await _no(mk, act, oid) == shown["why"]
    assert board.out(oid) == sent and await _kinds(mk, oid) == kinds and await _status(mk, oid) == "disputed"
    await _event(mk, oid, "stage_returned", "admin:3")      # its units came back
    assert (await _shown(mk, oid))["moves"] is True


async def test_a_split_that_stopped_under_an_earlier_release_stages_nothing_and_is_not_held(mk, board):
    oid = await _disputed(mk, "there")
    await _event(mk, oid, "resolving", "admin:3", '{"via": "admin_resolve"}')
    await _event(mk, oid, "disputed", "reaper", '{"stuck": "resolving", "xreg": true}')
    async with mk() as db:
        assert await held_payout.read(db, oid) is None
    await _run(mk, _resolve(0.5), oid)
    assert board.paid(oid) == _got("there", HALF)


# ── the administrators' queue ─────────────────────────────────────────────────────────────────

async def _queue(mk) -> dict:
    """What waits for an administrator, by kind: why, what is at stake, and the acts that end it."""
    async with mk() as db:
        items = (await dispute_queue.queue(db))["items"]
    return {i["kind"]: (i["guild_order_id"], i["reason_text"], Decimal(i["at_stake"]["amount"]), i.get("endings")) for i in items}


async def test_the_queue_shows_a_split_that_has_not_ended_by_itself_within_the_hour(mk, board):
    oid = await _disputed(mk)
    open_ = (oid, "The poster rejected the work", FULL, None)
    assert await _queue(mk) == {"dispute": open_}
    board.ends["split_worker"] = ["unsent"]
    await _no(mk, _resolve(0.5), oid, code=502)
    divided = {"dispute": (*open_[:2], Decimal(0), None)}
    await _later(mk, oid, 59)
    assert await _queue(mk) == divided, "a ruling has nothing left to give, and the registry's own tries come first"
    await _later(mk, oid, 2)
    assert await _queue(mk) == {**divided, "held": (oid, dispute_queue.GUILD_WAITS[("split", False)], FULL, [])}
    await _round(mk)
    assert await _status(mk, oid) == "settled" and await _queue(mk) == {}


async def test_the_queue_shows_at_once_when_the_ledger_shows_another_amount_for_a_split(mk, board, monkeypatch):
    oid = await _disputed(mk)
    await _cut_off(mk, oid, monkeypatch)
    board.row(f"ref:guildref:{oid}:split_worker|via:fee_collector", "transfer", FEES, WORKER, 30)
    await _later(mk, oid, 31)
    assert set(await _queue(mk)) == {"dispute"}
    await _round(mk)
    assert (await _queue(mk))["held"] == (oid, dispute_queue.GUILD_WAITS[("split", True)], FULL, [])
