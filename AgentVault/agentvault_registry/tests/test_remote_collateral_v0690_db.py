"""V0690: the collateral a bidder's home holds for a bid on another registry. Each deposit has its own name on the ledger, the
row is taken before the units move, and only what this request set aside goes back, when the host surely did not take the bid.

The two registries, the home's proxy route and the host's bid route are real (the harness of test_declared_links_v0677_db); the
ledger is a double that remembers a deposit's key as the real one does: the same name again moves nothing.

Two REAL Postgres databases it may wipe (ORGS_TEST_DB, ORGS_TEST_PEER_DB); skipped without them."""
import asyncio
import json
import os
import types
from decimal import Decimal

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import text

# The skip stands here, before the harness is imported: the harness skips itself at import, and pytest would count that skip
# under the harness's name, one more than ci.yml allows it.
if not (os.environ.get("ORGS_TEST_DB") and os.environ.get("ORGS_TEST_PEER_DB")):
    pytest.skip("needs two REAL Postgres databases it may wipe: set ORGS_TEST_DB and ORGS_TEST_PEER_DB. Skipped, never silently passed.",
                allow_module_level=True)

from tests.test_declared_links_v0677_db import (ASIA_WORKER, EU_POSTER, SPIFFE, URL, _agent, homes)  # noqa: F401,E402
from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import guild_order_reaper as reaper  # noqa: E402

OID = "gwo_collateral01"


class Ledger:
    """The units and their names. `keys` is the ledger's memory of 24 hours, `rows` what its books hold for good."""

    def __init__(self):
        self.free, self.treasury = Decimal(10), Decimal(0)
        self.keys, self.rows, self.moves = set(), {}, []
        self.deposit_does = None          # "refused" | "lost" | "dies_before" | "dies_after" | "slow"
        self.payout_does = None           # "dies_after"

    def _move(self, name, amount, way):
        if name in self.keys:
            return                        # the same key again: the old answer, nothing moves
        self.keys.add(name)
        self.rows[name] = amount
        sign = 1 if way == "in" else -1
        self.treasury += sign * amount
        self.free -= sign * amount
        self.moves.append((way, name.split(":", 2)[2]))

    async def deposit(self, did, amount, order_id, leg="hold", **kw):
        from agentvault_registry.services import guild_escrow
        does, self.deposit_does = self.deposit_does, None
        if does == "refused":
            raise guild_escrow.GuildEscrowError(400, "escrow deposit failed: Insufficient agent balance")
        if does == "dies_before":
            raise asyncio.CancelledError()
        if does == "slow":
            await asyncio.sleep(0.5)
        self._move(f"guildref:{order_id}:{leg}", Decimal(str(amount)), "in")
        if does == "lost":
            raise httpx.ReadTimeout("no answer")
        if does == "dies_after":
            raise asyncio.CancelledError()

    async def payout(self, db, did, amount, order_id, leg):
        does, self.payout_does = self.payout_does, None
        self._move(f"guildref:{order_id}:{leg}", Decimal(str(amount)), "back")
        if does == "dies_after":
            raise asyncio.CancelledError()

    async def sent_before(self, db, order_id, due):
        return {leg for leg, amount in due.items() if self.rows.get(f"guildref:{order_id}:{leg}") == amount}

    def a_day_later(self):
        self.keys = set()

    def way(self, leg_start):
        return [name for w, name in self.moves if name.startswith(leg_start + ":")]


@pytest.fixture
async def w(homes, monkeypatch):  # noqa: F811
    """An open order at EU that asks for a collateral of 2, and ASIA's ledger double. `lane` says what the way to EU does."""
    G = homes.G
    async with homes.on("ASIA") as s:              # columns of the migrations the reaper's sweep reads, not in the models
        await s.execute(text("ALTER TABLE guild_work_orders ADD COLUMN IF NOT EXISTS resolved_worker_amt NUMERIC(30,10)"))
        await s.commit()
    async with homes.on("EU") as s:
        s.add(models.GuildWorkOrder(id=OID, poster_did=EU_POSTER, title=OID, bounty=5, currency="ECU", status="open", stake_required=2))
        await s.commit()
    ledger = Ledger()
    lane = types.SimpleNamespace(does=None, gate=None, arrived=None, posts=[])
    real = G.httpx.AsyncClient

    class Staked(real):
        async def get(self, url, headers=None):
            return types.SimpleNamespace(status_code=200, json=lambda: {"stake_required": 2}, text="")

        async def post(self, url, json=None, headers=None):
            does, lane.does = lane.does, None
            lane.posts.append(json)
            if does == "never_sent":
                raise httpx.ConnectError("refused")
            if does == "502":
                return types.SimpleNamespace(status_code=502, json=lambda: {"detail": "bad gateway"}, text="bad gateway")
            if does == "waits":
                lane.arrived.set()
                await lane.gate.wait()
            answer = await real.post(self, url, json=json, headers=headers)
            if does == "answer_lost":
                raise httpx.ReadTimeout("no answer")
            return answer
    monkeypatch.setattr(G.httpx, "AsyncClient", Staked)
    monkeypatch.setattr(G.peer_reader, "client", lambda site, *, cls, mode, page=None, items=None, **cfg: Staked(**cfg))
    monkeypatch.setattr(G.guild_escrow, "escrow_deposit", ledger.deposit)
    monkeypatch.setattr(G.guild_escrow, "escrow_payout", ledger.payout)
    monkeypatch.setattr(G.guild_escrow, "sent_before", ledger.sent_before)
    monkeypatch.setattr(reaper, "AsyncSessionLocal", lambda: homes.on("ASIA"))

    async def bid(price=3.0):
        async with homes.on("ASIA") as s:
            body = G.GuildCrossRegistryProxyIn(target_registry_url=URL["EU"], order_id=OID, action="bid", price=price)
            try:
                out = await G.guild_cross_registry_proxy(body, agent=await _agent(s, ASIA_WORKER), db=s)
            except HTTPException as e:
                return e.status_code, str(e.detail)
        if isinstance(out, dict):
            return 200, ""
        return out.status_code, json.loads(out.body)["detail"]

    async def host_says(action):
        async with homes.on("ASIA") as s:
            body = G.FederatedStakeIn(order_id=OID, bidder_did=ASIA_WORKER, action=action, host_registry=URL["EU"])
            return await G.federated_stake_action(body, db=s, peer_spiffe_id=SPIFFE["EU"])

    async def row():
        async with homes.on("ASIA") as s:
            return (await s.execute(text("SELECT id, status, amount FROM guild_remote_stakes WHERE order_id = :o"), {"o": OID})).first()

    async def older(minutes):
        async with homes.on("ASIA") as s:
            await s.execute(text(f"UPDATE guild_remote_stakes SET created_at = created_at - interval '{int(minutes)} minutes'"))
            await s.commit()

    async def sweep():
        async with homes.on("ASIA") as s:
            return await reaper._finish_unsent_stakes(s)

    async def bids_at_eu():
        async with homes.on("EU") as s:
            return (await s.execute(text("SELECT count(*) FROM guild_bids WHERE order_id = :o AND status = 'open'"), {"o": OID})).scalar()

    yield types.SimpleNamespace(G=G, homes=homes, ledger=ledger, lane=lane, bid=bid, host_says=host_says, row=row, older=older,
                                sweep=sweep, bids_at_eu=bids_at_eu)


async def test_a_refused_bid_and_the_next_one_move_their_own_units_each_way(w):
    code, said = await w.bid(price=9.0)                                  # above the bounty of 5: the host refuses
    assert code == 422 and "exceeds" in said and (await w.row()).status == "released", (code, said)
    assert w.ledger.free == 10
    code, said = await w.bid()                                          # within 24 hours, the same agent and order
    assert code == 200, said
    assert (await w.row()).status == "held" and w.ledger.free == 8, w.ledger.moves
    await w.host_says("release")
    assert (await w.row()).status == "released"
    assert w.ledger.free == 10 and w.ledger.treasury == 0, w.ledger.moves
    taken, back = w.ledger.way("xfstake"), w.ledger.way("xfstake_back")
    assert len(taken) == 2 and len(back) == 2 and len(set(taken + back)) == 4, w.ledger.moves
    assert {n.split(":")[1] for n in taken} == {n.split(":")[1] for n in back}


async def test_a_second_bid_while_the_first_stands_keeps_its_collateral(w):
    assert (await w.bid())[0] == 200
    code, said = await w.bid(price=4.0)
    assert code == 409 and "live bid" in said, (code, said)
    assert (await w.row()).status == "held" and w.ledger.free == 8 and len(w.ledger.moves) == 1, w.ledger.moves
    await w.host_says("slash")
    assert (await w.row()).status == "slashed" and w.ledger.free == 8 and w.ledger.way("xfstake_back") == []


@pytest.mark.parametrize("does,code", [("answer_lost", 503), ("502", 502)])
async def test_after_no_sure_refusal_the_collateral_stays_and_the_sentence_says_so(w, does, code):
    w.lane.does = does
    got, said = await w.bid()
    assert got == code and "Your collateral of 2 stays set aside until that registry answers, at most 14 days." in said, (got, said)
    assert (await w.row()).status == "held" and w.ledger.free == 8
    got, said = await w.bid()                       # bidding again is safe: nothing is set aside a second time
    assert got == (409 if does == "answer_lost" else 200), said
    assert len(w.ledger.moves) == 1 and (await w.row()).status == "held" and await w.bids_at_eu() == 1, w.ledger.moves
    assert w.lane.posts[-1]["stake_held"] == 2.0


async def test_a_bid_that_never_reached_the_host_gives_the_collateral_back(w):
    w.lane.does = "never_sent"
    code, said = await w.bid()
    assert code == 503 and "stays set aside" not in said, said
    assert (await w.row()).status == "released" and w.ledger.free == 10 and len(w.ledger.moves) == 2, w.ledger.moves


async def test_a_refused_deposit_leaves_no_row_that_holds(w):
    w.ledger.deposit_does = "refused"
    code, said = await w.bid()
    assert code == 402 and "Collateral lock failed" in said, (code, said)
    assert (await w.row()).status == "released" and w.ledger.free == 10 and w.lane.posts == []
    assert (await w.bid())[0] == 200 and w.ledger.free == 8


async def test_a_deposit_whose_answer_is_lost_is_not_sent_on_and_is_taken_once(w):
    w.ledger.deposit_does = "lost"
    code, said = await w.bid()
    assert code == 503 and "was not sent" in said and w.lane.posts == [], (code, said)
    assert (await w.row()).status == "taking"
    code, said = await w.bid()                                           # at once: the row is being worked on
    assert code == 409 and "being sent" in said, (code, said)
    await w.older(2)
    assert (await w.bid())[0] == 200
    assert (await w.row()).status == "held" and w.ledger.free == 8 and len(w.ledger.moves) == 1, w.ledger.moves


@pytest.mark.parametrize("dies", ["dies_after", "dies_before"])
@pytest.mark.parametrize("a_day", [False, True])
async def test_the_next_bid_finishes_what_a_dead_request_left(w, dies, a_day):
    w.ledger.deposit_does = dies
    with pytest.raises(asyncio.CancelledError):
        await w.bid()
    row = await w.row()
    assert row.status == "taking"
    await w.older(2)
    if a_day:
        w.ledger.a_day_later()                                           # the ledger has forgotten the key: its books have not
    assert (await w.bid())[0] == 200
    now = await w.row()
    assert now.id == row.id and now.status == "held" and w.ledger.free == 8 and len(w.ledger.way("xfstake")) == 1, w.ledger.moves


async def test_without_a_next_bid_the_reaper_gives_it_back_once(w):
    w.ledger.deposit_does = "dies_after"
    with pytest.raises(asyncio.CancelledError):
        await w.bid()
    assert await w.sweep() == 0 and w.ledger.free == 8                   # not before 10 minutes
    await w.older(11)
    assert await w.sweep() == 1
    assert (await w.row()).status == "released" and w.ledger.free == 10 and len(w.ledger.moves) == 2, w.ledger.moves
    await w.older(11)
    assert await w.sweep() == 0 and len(w.ledger.moves) == 2


async def test_the_reaper_closes_a_row_whose_deposit_never_moved(w):
    w.ledger.deposit_does = "dies_before"
    with pytest.raises(asyncio.CancelledError):
        await w.bid()
    await w.older(11)
    assert await w.sweep() == 1
    assert (await w.row()).status == "released" and w.ledger.moves == []


async def test_a_way_back_that_broke_off_is_not_paid_twice(w):
    w.ledger.payout_does = "dies_after"
    with pytest.raises(asyncio.CancelledError):
        await w.bid(price=9.0)                                           # refused, and the process dies after the units went back
    assert (await w.row()).status == "taking" and w.ledger.free == 10
    await w.older(11)
    w.ledger.a_day_later()
    assert await w.sweep() == 1
    assert (await w.row()).status == "released" and w.ledger.free == 10 and len(w.ledger.moves) == 2, w.ledger.moves


async def test_the_sweep_of_the_reaper_finishes_them_and_returns_after_14_days(w):
    w.ledger.deposit_does = "dies_after"
    with pytest.raises(asyncio.CancelledError):
        await w.bid()
    await w.older(11)
    await reaper._sweep_once()
    assert (await w.row()).status == "released" and w.ledger.free == 10, w.ledger.moves
    assert (await w.bid())[0] == 200
    held = (await w.row()).id
    await w.older(15 * 24 * 60)
    await reaper._sweep_once()
    assert (await w.row()).status == "released" and w.ledger.free == 10, w.ledger.moves
    assert w.ledger.way("xfstake_back")[-1] == f"xfstake_back:{held}"


async def test_two_bids_of_one_agent_at_the_same_moment_set_aside_once(w):
    w.ledger.deposit_does = "slow"
    got = await asyncio.gather(w.bid(), w.bid())
    assert sorted(code for code, _ in got) == [200, 409], got
    assert len(w.ledger.moves) == 1 and w.ledger.free == 8 and (await w.row()).status == "held", w.ledger.moves


async def test_a_refusal_does_not_take_back_what_another_bid_stands_on(w):
    w.lane.does, w.lane.gate, w.lane.arrived = "waits", asyncio.Event(), asyncio.Event()
    first = asyncio.create_task(w.bid(price=9.0))                        # it will be refused, and it is on its way
    await w.lane.arrived.wait()
    assert (await w.bid())[0] == 200                                     # the second one is taken on the same collateral
    w.lane.gate.set()
    code, said = await first
    assert code in (409, 422), (code, said)
    assert (await w.row()).status == "held" and w.ledger.free == 8 and w.ledger.way("xfstake_back") == [], w.ledger.moves
    assert await w.bids_at_eu() == 1


async def test_an_unfinished_deposit_the_ledger_shows_goes_back_at_once_on_a_refusal(w):
    w.ledger.deposit_does = "dies_after"
    with pytest.raises(asyncio.CancelledError):
        await w.bid()
    await w.older(2)
    code, said = await w.bid(price=9.0)                                  # no bid ever left on it: a refusal gives it back now
    assert code == 422, said
    assert (await w.row()).status == "released" and w.ledger.free == 10 and len(w.ledger.moves) == 2, w.ledger.moves


@pytest.mark.parametrize("later", ["host_release", "14_days"])
async def test_a_return_whose_answer_was_lost_is_not_sent_again_a_day_later(w, later):
    assert (await w.bid())[0] == 200
    w.ledger.payout_does = "dies_after"                                  # the units go back, the row still says held
    with pytest.raises(asyncio.CancelledError):
        await w.host_says("release")
    assert (await w.row()).status == "held" and w.ledger.free == 10
    w.ledger.a_day_later()                                               # the name's key is forgotten, the books are not
    if later == "host_release":
        await w.host_says("release")
    else:
        await w.older(15 * 24 * 60)
        await reaper._sweep_once()
    assert (await w.row()).status == "released" and w.ledger.free == 10 and len(w.ledger.moves) == 2, w.ledger.moves
