"""91-SI: a Guild deposit stands in the list before it leaves, on a real Postgres.

The post and the bid are the real ones (routers/guild), their row is in the real list (services/open_transfers, rail "deposit"), and the job
that ends a cut one is the real one. The ledger is a script of moves by reference (one execution per reference, as the TEG keeps them); a
"cut" is a process that ends there, so nothing after it runs.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://..., its name starting with test_).
"""
from __future__ import annotations

import os
from decimal import Decimal
from types import SimpleNamespace

import pytest
import httpx  # noqa: E402

if not os.environ.get("FIRMS_TEST_DB"):
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException, Response  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from agentvault_registry import models, security  # noqa: E402
from agentvault_registry.background_tasks import leader, open_transfer_sweeper as sweeper, push_notify  # noqa: E402
from agentvault_registry.routers import guild as G, teg_integration as ti  # noqa: E402
from agentvault_registry.services import escrow, guild_escrow, open_transfers, spend_taken  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402
from agentvault_registry.services.guild_escrow import GuildEscrowError, stake_leg  # noqa: E402
from agentvault_registry.services.idempotency import cache  # noqa: E402
from tests.test_guild_awarded_price_90gp_db import (  # noqa: E402,F401  (`world` and `ledger` are that file's fixtures)
    D, POSTER, WORKER, _agent_in, _bid, _post, ledger, world,
)
from tests.test_open_transfers_90hs_db import Redis  # noqa: E402

YOUNG = 301


class Cut(BaseException):
    """The process ends here: no handler of the request runs after it (a killed container)."""


class Book:
    """The ledger's side: one move per reference. `does` per leg name: "ok" (default), "refuse" (402, nothing moved), "silent" (no answer,
    nothing moved), "cut_before", "cut_after"."""

    def __init__(self):
        self.moves, self.does, self.told = {}, {}, []

    def _move(self, ref, frm, to, amount):
        does = self.does.get(ref.split(":", 2)[2], "ok")
        if does == "cut_before":
            raise Cut()
        if ref not in self.moves:
            if does == "refuse":
                raise GuildEscrowError(402, "escrow deposit failed: Insufficient agent balance")
            if does == "silent":
                raise GuildEscrowError(503, "escrow deposit failed: the ledger gave no answer")
            self.moves[ref] = (frm, to, Decimal(str(amount)))
        if does == "cut_after":
            raise Cut()
        return {}

    async def deposit(self, did, amount, oid, leg="hold", **_k):
        return self._move(f"guildref:{oid}:{leg}", did, "escrow", amount)

    async def payout(self, db, did, amount, oid, leg, *_a, **_k):
        return self._move(f"guildref:{oid}:{leg}", "escrow", did, amount)

    async def moved_under(self, db, refs):
        return {r: self.moves[r][2] for r in refs if r in self.moves}

    async def sent_before(self, db, due):
        return set(self.moves) & set(due)

    def net(self, did):
        return sum((a if to == did else -a if frm == did else Decimal(0)) for frm, to, a in self.moves.values())

    def legs(self):
        return sorted(ref.split(":", 2)[2] for ref in self.moves)


@pytest.fixture()
def book(ledger, world, monkeypatch):
    b = Book()
    b.redis, b.maker = Redis(), world

    async def _get_redis():
        return b.redis

    async def _tell(type_key, dids, **k):
        b.told.append((type_key, list(dids), k["title"], k["message"]))
        return 1

    async def _gate(db, did, amount, **_k):
        day = (await db.execute(text("INSERT INTO agent_spend_admitted (agent_did, amount) VALUES (:d, :a) RETURNING id"),
                                {"d": did, "a": Decimal(str(amount))})).scalar()
        return spend_taken.Taken(day=[day])

    monkeypatch.setattr(leader, "get_redis", _get_redis)
    monkeypatch.setattr(push_notify, "notify_agent_owners", _tell)
    monkeypatch.setattr(security, "enforce_agent_spend", _gate)
    monkeypatch.setattr(G.guild_escrow, "escrow_deposit", b.deposit)
    monkeypatch.setattr(G.guild_escrow, "escrow_payout", b.payout)
    monkeypatch.setattr(G.escrow_end, "sent_before", b.sent_before)
    monkeypatch.setattr("agentvault_registry.services.escrow.moved_under", b.moved_under)
    return b


async def sql(book, q, **params):
    async with book.maker() as db:
        found = (await db.execute(text(q), params))
        out = found.mappings().all() if found.returns_rows else []
        await db.commit()
    return out


async def rows(book):
    async with book.maker() as db:
        return (await db.execute(select(models.OpenTransfer))).scalars().all()


async def orders(book):
    return [r["id"] for r in await sql(book, "SELECT id FROM guild_work_orders ORDER BY id")]


async def counted(book):
    return (await sql(book, "SELECT count(*) AS n FROM agent_spend_admitted"))[0]["n"]


async def post(book, key=None, bounty=3, **body):
    """The agent's own post, under its key when it names one, as the route runs it."""
    fields = G.OrderPostIn(title="A task", spec="s", bounty=bounty, currency="ECU", **body)
    async with book.maker() as db:
        agent = await _agent_in(db, POSTER)
        return await G.post_keyed(db, agent.did, key, fields.model_dump(mode="json", exclude_none=True), Response(),
                                  lambda oid: G._post_order(fields, agent, db, order_id=oid, at_door=True))


async def cut(book, run, leg="hold", how="cut_after"):
    """One request that ends at the deposit, and the beat of its claim gone with the process."""
    book.does[leg] = how
    with pytest.raises(Cut):
        await run()
    book.does.clear()
    for k in [k for k in book.redis.data if k.endswith(":beat")]:
        book.redis.data.pop(k)


async def job(book):
    """A round that comes once the deposit is old enough: its row and, with it, the kept claim of its key. What an earlier round read
    was read half a minute before."""
    await sql(book, "UPDATE open_transfers SET sent_at = now() - make_interval(secs => :s), "
                    "asked_at = asked_at - make_interval(secs => 30)", s=YOUNG)
    await sql(book, "UPDATE idempotency_kept SET created_at = now() - make_interval(secs => :s) WHERE state = 'claimed'", s=YOUNG)
    await sweeper.sweep_once()


async def twice(book):
    await job(book)
    await job(book)


async def three_rounds(book):
    """Two equal reads, then the word that the units go back, then the return itself."""
    for _ in range(3):
        await job(book)


# ── the request ends its own row ──────────────────────────────────────────────────────────────────────────────────────

async def test_the_row_stands_before_the_deposit_and_goes_with_the_commit_that_writes_the_order(book):
    seen = []
    real = book.deposit

    async def _deposit(did, amount, oid, leg="hold", **k):
        seen.extend(await rows(book))
        return await real(did, amount, oid, leg, **k)
    G.guild_escrow.escrow_deposit = _deposit
    out = await post(book, key="k1")
    [row] = seen
    assert (row.rail, row.payer_did, D(row.amount), row.send["kind"], row.send["order_id"], row.send["leg"]) == (
        "deposit", POSTER, D(3), "bounty", out["order_id"], "hold")
    assert row.key_slot and row.ends_at.year == 9999
    assert row.transfer_id == open_transfers.deposit_row_id(f"guildref:{out['order_id']}:post")
    assert await rows(book) == [] and await orders(book) == [out["order_id"]] and await counted(book) == 1


async def test_a_refused_deposit_leaves_no_row_and_nothing_counted(book):
    book.does["hold"] = "refuse"
    with pytest.raises((HTTPException, GuildEscrowError)):
        await post(book)
    assert await rows(book) == [] and await orders(book) == [] and await counted(book) == 0 and book.moves == {}


async def test_a_row_that_cannot_be_written_sends_nothing(book, monkeypatch):
    async def _broken(**kw):
        raise RuntimeError("the list cannot be written")
    monkeypatch.setattr(open_transfers, "write", _broken)
    with pytest.raises(HTTPException) as e:
        await post(book)
    assert e.value.status_code == 503 and "(no funds moved)" in e.value.detail
    assert book.moves == {} and await counted(book) == 0 and await orders(book) == []


# ── a process that ends between the deposit and the commit ────────────────────────────────────────────────────────────

async def test_a_post_without_a_key_that_was_cut_gets_its_bounty_back_once(book):
    await cut(book, lambda: post(book))
    [row] = await rows(book)
    assert await orders(book) == [] and book.net(POSTER) == -3 and await counted(book) == 1
    await job(book)
    assert [x.said for x in await rows(book)] == ["uncounted"] and book.legs() == ["hold"], "one read gives nothing back"
    await job(book)
    assert [x.said for x in await rows(book)] == ["returning"] and book.legs() == ["hold"], "the word stands before anything is sent"
    await job(book)
    assert book.legs() == ["hold", "hold_back"] and book.net(POSTER) == 0
    assert await rows(book) == [] and await counted(book) == 0
    [(kind, dids, title, message)] = book.told
    assert (kind, dids, title) == ("money.send_not_sent", [POSTER], "Your deposit came back")
    assert message.startswith("3 ECU for the order ") and "your post was not completed" in message


async def test_a_post_repeated_while_its_row_stands_takes_it_over_and_pays_nothing_again(book):
    await cut(book, lambda: post(book, key="k1"))
    [row] = await rows(book)
    out = await post(book, key="k1")
    assert out["status"] == "open" and await orders(book) == [out["order_id"]] == [row.send["order_id"]]
    assert book.legs() == ["hold"] and await rows(book) == [] and await counted(book) == 1
    await twice(book)
    assert book.legs() == ["hold"] and book.told == []


async def test_what_was_read_before_a_repeat_took_the_row_counts_for_nothing(book, monkeypatch):
    await cut(book, lambda: post(book, key="k1"))
    await job(book)
    assert [x.said for x in await rows(book)] == ["uncounted"]
    real = open_transfers.end_within

    async def _die(db, transfer_id):
        raise Cut()
    monkeypatch.setattr(open_transfers, "end_within", _die)
    with pytest.raises(Cut):                       # the repeat ends too, before its commit
        await post(book, key="k1")
    monkeypatch.setattr(open_transfers, "end_within", real)
    for k in [k for k in book.redis.data if k.endswith(":beat")]:
        book.redis.data.pop(k)
    await job(book)
    assert [x.said for x in await rows(book)] == ["uncounted"] and book.legs() == ["hold"], "one read again gives nothing back"
    await twice(book)
    assert book.net(POSTER) == 0 and await rows(book) == [] and await counted(book) == 0


async def test_a_post_repeated_after_the_bounty_came_back_deposits_anew_and_is_one_order(book):
    await cut(book, lambda: post(book, key="k1"))
    await three_rounds(book)
    assert book.legs() == ["hold", "hold_back"] and await rows(book) == []
    out = await post(book, key="k1")
    assert await orders(book) == [out["order_id"]]
    assert book.legs() == ["hold", "hold:2", "hold_back"] and book.net(POSTER) == -3
    assert await rows(book) == [] and await counted(book) == 1
    assert (await post(book, key="k1"))["order_id"] == out["order_id"] and book.net(POSTER) == -3


async def test_a_bid_that_was_cut_gets_its_collateral_back_once_and_may_be_placed_again(book):
    oid = (await post(book, stake_required=2, deadline_seconds=86400))["order_id"]
    leg = stake_leg("stake", WORKER)
    await cut(book, lambda: _bid(book.maker, oid, 3), leg=leg)
    [row] = await rows(book)
    assert (row.send["kind"], row.payer_did, D(row.amount)) == ("collateral", WORKER, D(2))
    await job(book)
    assert book.net(WORKER) == -2 and [x.said for x in await rows(book)] == ["uncounted"]
    await twice(book)
    assert book.net(WORKER) == 0 and stake_leg("stake_refund", WORKER) in book.legs() and await rows(book) == []
    assert [(dids, title) for _k, dids, title, _m in book.told] == [([WORKER], "Your deposit came back")]
    await _bid(book.maker, oid, 3)
    assert book.net(WORKER) == -2 and stake_leg("stake", WORKER, 2) in book.legs() and await rows(book) == []


async def test_a_deposit_that_never_reached_the_ledger_ends_after_two_reads_and_tells_nobody(book):
    await cut(book, lambda: post(book, key="k1"), how="cut_before")
    await job(book)
    assert [x.said for x in await rows(book)] == ["nothing_there"] and await counted(book) == 1, "one read ends nothing"
    await job(book)
    assert await rows(book) == [] and await counted(book) == 0 and book.moves == {} and book.told == []
    assert (await post(book, key="k1"))["status"] == "open", "the key is free again"


async def test_a_deposit_that_lands_between_two_reads_is_given_back(book):
    await cut(book, lambda: post(book), how="cut_before")
    [row] = await rows(book)
    await job(book)
    book.moves[f"guildref:{row.send['order_id']}:hold"] = (POSTER, "escrow", D(3))
    await job(book)
    assert [x.said for x in await rows(book)] == ["uncounted"]
    await twice(book)
    assert book.net(POSTER) == 0 and await rows(book) == []


async def test_an_answer_that_never_came_leaves_the_row(book):
    book.does["hold"] = "silent"
    with pytest.raises(HTTPException) as e:
        await post(book)
    assert e.value.status_code == 502
    assert len(await rows(book)) == 1 and await counted(book) == 1


# ── what else must hold ──────────────────────────────────────────────────────────────────────────────────────────────

async def test_the_job_leaves_a_young_deposit_alone(book):
    await cut(book, lambda: post(book))
    await sql(book, "UPDATE open_transfers SET sent_at = now() - interval '200 seconds'")
    await sweeper.sweep_once()
    assert [x.said for x in await rows(book)] == [None]


async def test_a_row_a_repeat_took_after_the_round_chose_it_is_left(book):
    await cut(book, lambda: post(book, key="k1"))
    [row] = await rows(book)
    await sql(book, "UPDATE open_transfers SET sent_at = now() - make_interval(secs => :s)", s=YOUNG)
    assert await open_transfers.keep(row.transfer_id)          # what a repeat does first
    await sweeper._one(row.transfer_id)                        # the round had chosen the row before that
    await sweeper._one(row.transfer_id)
    assert [x.said for x in await rows(book)] == [None] and book.legs() == ["hold"]


async def test_a_bid_that_holds_the_orders_lock_is_waited_for(book):
    oid = (await post(book, stake_required=2, deadline_seconds=86400))["order_id"]
    await cut(book, lambda: _bid(book.maker, oid, 3), leg=stake_leg("stake", WORKER))
    async with book.maker() as holder:
        await holder.execute(text("SELECT id FROM guild_work_orders WHERE id = :o FOR UPDATE"), {"o": oid})
        await twice(book)
        assert [x.said for x in await rows(book)] == ["waiting"] and book.net(WORKER) == -2
    await three_rounds(book)
    assert book.net(WORKER) == 0 and await rows(book) == []


async def test_a_row_left_beside_its_order_goes_without_a_return(book):
    out = await post(book)
    oid = out["order_id"]
    await open_transfers.write(
        send={"transfer_id": open_transfers.deposit_row_id(f"guildref:{oid}:post"), "rail": "deposit", "kind": "bounty", "order_id": oid,
              "leg": "hold", "back": "hold_back", "unit": "ECU", "expires_at": open_transfers.NEVER_ENDS},
        payer_did=POSTER, actor_did=POSTER, receiver_did=None, amount="3", message=None, taken=None, key=None, rail="deposit")
    await job(book)
    assert await rows(book) == [] and book.legs() == ["hold"] and book.told == []


async def test_a_post_whose_row_the_job_ended_writes_no_order(book):
    real = book.deposit

    async def _deposit(did, amount, oid, leg="hold", **k):
        out = await real(did, amount, oid, leg, **k)
        await sql(book, "DELETE FROM open_transfers")      # what the job does once it has given the units back
        return out
    G.guild_escrow.escrow_deposit = _deposit
    with pytest.raises(HTTPException) as e:
        await post(book)
    assert e.value.status_code == 503 and await orders(book) == []


async def test_a_deposit_is_not_given_back_by_hand(book):
    await cut(book, lambda: post(book))
    [row] = await rows(book)
    async with book.maker() as db:
        with pytest.raises(HTTPException) as e:
            await ti.open_transfer_return.__wrapped__(None, row.transfer_id, ti.OpenTransferReturnIn(reason="by hand"), db, object())
    assert e.value.status_code == 409 and "deposit" in e.value.detail


async def test_what_lies_in_escrow_is_the_newest_name_that_was_not_given_back(book):
    book.moves = {f"guildref:{o}:{leg}": ("a", "b", D(1)) for o, leg in (
        ("kept", "hold"), ("back", "hold"), ("back", "hold_back"), ("anew", "hold"), ("anew", "hold_back"), ("anew", "hold:2"))}
    async with book.maker() as db:
        assert await guild_escrow.bounties_held(db, ["kept", "back", "anew", "none"]) == {"kept", "anew"}


async def test_an_idempotency_record_of_a_stopped_post_names_the_post(book):
    said = cache._stopped_send_error({"rail": "deposit", "transfer_id": "t", "until": open_transfers.REPEAT_UNTIL})
    assert said["status_code"] == 503 and "same post again" in said["detail"] and cache._repeat_of(said)


# ── a return that is still under way ──────────────────────────────────────────────────────────────────────────────────

def late_return(book, leg="hold_back"):
    """The return is sent and its answer never comes: the ledger holds it back until `land()`."""
    held = []
    real = book.payout

    async def _payout(db, did, amount, oid, name, *a, **k):
        if name != leg:
            return await real(db, did, amount, oid, name, *a, **k)
        held.append((f"guildref:{oid}:{name}", "escrow", did, amount))
        raise GuildEscrowError(503, "escrow payout failed: the ledger gave no answer")
    G.guild_escrow.escrow_payout = _payout

    def land():
        ref, frm, to, amount = held[0]
        book.moves[ref] = (frm, to, D(amount))
    return held, land


async def test_a_post_repeated_while_its_return_is_under_way_writes_no_order(book):
    held, land = late_return(book)
    await cut(book, lambda: post(book, key="k1"))
    await three_rounds(book)
    assert held
    with pytest.raises(HTTPException) as e:
        await post(book, key="k1")
    assert e.value.status_code == 503           # this repeat took the stopped post's answer over, which says to send it again
    assert await orders(book) == [] and book.legs() == ["hold"] and await counted(book) == 1
    assert [x.said for x in await rows(book)] == ["returning"]
    [row] = await rows(book)
    fields = G.OrderPostIn(title="A task", spec="s", bounty=3, currency="ECU")
    async with book.maker() as db:              # as a server's own caller posts under the id it named, without the key
        with pytest.raises(HTTPException) as e:
            await G._post_order(fields, await _agent_in(db, POSTER), db, order_id=row.send["order_id"], at_door=True)
    assert e.value.status_code == 503 and "on its way back" in e.value.detail and await orders(book) == []
    land()                                                     # the return arrives after all
    await job(book)
    assert await rows(book) == [] and await counted(book) == 0 and book.net(POSTER) == 0
    out = await post(book, key="k1")
    assert await orders(book) == [out["order_id"]] and book.legs() == ["hold", "hold:2", "hold_back"] and book.net(POSTER) == -3


async def test_a_return_that_landed_before_the_repeat_is_left_behind_under_the_next_name(book):
    held, land = late_return(book)
    await cut(book, lambda: post(book, key="k1"))
    await three_rounds(book)
    land()                                                     # it arrives, and the repeat comes before the job does
    out = await post(book, key="k1")
    assert await orders(book) == [out["order_id"]] and book.legs() == ["hold", "hold:2", "hold_back"]
    assert book.net(POSTER) == -3 and await rows(book) == [] and await counted(book) == 1
    await twice(book)
    assert book.net(POSTER) == -3 and book.told == []


async def test_the_returning_word_stands_when_the_job_ends_while_it_sends(book):
    await cut(book, lambda: post(book, key="k1"))
    book.does["hold_back"] = "cut_before"
    with pytest.raises(Cut):                       # the job's process ends while its return runs
        await three_rounds(book)
    book.does.clear()
    with pytest.raises(HTTPException) as e:
        await post(book, key="k1")
    assert e.value.status_code == 503 and await orders(book) == [], "the word was written before anything was sent"
    assert [x.said for x in await rows(book)] == ["returning"] and book.legs() == ["hold"]
    await job(book)
    assert await rows(book) == [] and book.net(POSTER) == 0


async def test_a_bid_placed_while_its_return_is_under_way_is_refused_until_it_has_arrived(book):
    oid = (await post(book, stake_required=2, deadline_seconds=86400))["order_id"]
    leg = stake_leg("stake", WORKER)
    held, land = late_return(book, leg=stake_leg("stake_refund", WORKER))
    await cut(book, lambda: _bid(book.maker, oid, 3), leg=leg)
    await three_rounds(book)
    assert held
    with pytest.raises(HTTPException) as e:
        await _bid(book.maker, oid, 3)
    assert e.value.status_code == 503 and "same bid again" in e.value.detail
    assert await sql(book, "SELECT 1 FROM guild_bids WHERE order_id = :o", o=oid) == [] and book.net(WORKER) == -2
    land()
    await job(book)
    assert book.net(WORKER) == 0 and await rows(book) == []
    await _bid(book.maker, oid, 3)
    assert book.net(WORKER) == -2 and len(await sql(book, "SELECT 1 FROM guild_bids WHERE order_id = :o", o=oid)) == 1
    await twice(book)
    assert book.net(WORKER) == -2


async def test_a_slow_post_that_comes_back_while_its_bounty_is_returning_writes_no_order(book):
    held, land = late_return(book)
    real = book.deposit

    async def _deposit(did, amount, oid, leg="hold", **k):
        out = await real(did, amount, oid, leg, **k)
        await three_rounds(book)                               # the job gives it back while this request is still away
        return out
    G.guild_escrow.escrow_deposit = _deposit
    with pytest.raises(HTTPException) as e:
        await post(book)
    assert held and e.value.status_code == 503 and await orders(book) == []
    land()
    await job(book)
    assert book.net(POSTER) == 0 and book.legs() == ["hold", "hold_back"] and await rows(book) == []


async def test_the_word_to_the_payer_names_the_order_and_where_the_units_are(book):
    await cut(book, lambda: post(book))
    await three_rounds(book)
    [(_kind, _dids, _title, message)] = book.told
    assert message == ('3 ECU for the order "A task": your post was not completed, the units are back on the account that paid them.')


async def test_the_list_itself_leaves_a_returning_row_to_the_job(book):
    await cut(book, lambda: post(book))
    await twice(book)
    [row] = await rows(book)
    assert row.said == "returning"
    again = dict(payer_did=POSTER, actor_did=POSTER, receiver_did=None, amount="3", message=None, taken=None, key=None, rail="deposit")
    with pytest.raises(RuntimeError):                  # the same deposit while its units are on their way back
        await open_transfers.write(send=dict(row.send), **again)
    await open_transfers.close(row.transfer_id)
    await open_transfers.close_nothing_moved(row.transfer_id)
    assert [x.said for x in await rows(book)] == ["returning"] and await counted(book) == 1
    await open_transfers.write(send={**row.send, "leg": "hold:2", "back": "hold:2_back"}, **again)      # the ledger shows the return
    assert [(x.send["leg"], x.said) for x in await rows(book)] == [("hold:2", None)]


# ── 91-SI: a repeat, a bid and a return that went in part ────────────────────────────────────────────────────────────

def _refusal(status, sentence):
    """A refusal of the ledger's, in the form its handler answers: the sentence is `detail`, and there is no `message`."""
    return httpx.Response(status, json={"type": "about:blank", "title": "Refused", "status": status, "detail": sentence,
                                        "instance": "/api/v1/admin/treasury/receive", "request_id": "r-1"})


def _ledger_answers(monkeypatch, status, sentence):
    """The ledger answers every deposit with this refusal, and the registry's own client reads it."""
    real = httpx.AsyncClient
    monkeypatch.setattr(escrow, "_teg", lambda: ("http://teg.example", "/api/v1", "k", lambda: True))
    monkeypatch.setattr(escrow, "httpx", SimpleNamespace(AsyncClient=lambda *a, **k: real(
        transport=httpx.MockTransport(lambda request: _refusal(status, sentence)))))


def _answers(monkeypatch, status, sentence):
    _ledger_answers(monkeypatch, status, sentence)

    async def _deposit(did, amount, oid, leg="hold", **_k):
        return await escrow.escrow_deposit(did, amount, f"guildref:{oid}:{leg}", reason="guild_escrow")
    monkeypatch.setattr(G.guild_escrow, "escrow_deposit", _deposit)


@pytest.mark.parametrize("how", ["cut_before", "cut_after"])
async def test_two_rounds_within_a_moment_end_nothing(book, how):
    await cut(book, lambda: post(book), how=how)
    await job(book)
    [first] = await rows(book)
    await sql(book, "UPDATE open_transfers SET sent_at = now() - make_interval(secs => :s)", s=YOUNG)
    await sweeper.sweep_once()
    [row] = await rows(book)
    assert (row.said, row.asked_at) == (first.said, first.asked_at), "the first read keeps its time"
    assert book.legs() == ([] if how == "cut_before" else ["hold"]) and await counted(book) == 1


async def test_a_return_of_a_part_is_no_return(book):
    await cut(book, lambda: post(book, key="k1"))
    [row] = await rows(book)
    oid = row.send["order_id"]
    book.moves[f"guildref:{oid}:hold_back"] = ("escrow", POSTER, D(1))          # the ledger's second step did not happen
    await three_rounds(book)
    await job(book)
    assert [x.said for x in await rows(book)] == ["returning"] and book.told == [] and await counted(book) == 1
    assert await guild_escrow.bounties_held(None, [oid]) == {oid}, "what is left of it lies in the escrow"
    with pytest.raises(HTTPException) as e:
        await post(book, key="k1")
    assert e.value.status_code == 409 and "only a part" in e.value.detail, e.value.detail
    assert await orders(book) == [] and book.legs() == ["hold", "hold_back"]


async def test_a_repeat_is_not_refused_by_what_its_own_first_try_counted(book, monkeypatch):
    async def _one_a_day(db, did, amount, **_k):
        if (await db.execute(text("SELECT count(*) FROM agent_spend_admitted"))).scalar():
            raise HTTPException(403, "Agent spend policy violation: per_day_cap_exceeded")
        day = (await db.execute(text("INSERT INTO agent_spend_admitted (agent_did, amount) VALUES (:d, :a) RETURNING id"),
                                {"d": did, "a": D(amount)})).scalar()
        return spend_taken.Taken(day=[day])
    monkeypatch.setattr(security, "enforce_agent_spend", _one_a_day)
    await cut(book, lambda: post(book, key="k1"), how="cut_before")
    assert await counted(book) == 1
    out = await post(book, key="k1")
    assert out["status"] == "open" and await counted(book) == 1 and await rows(book) == [] and book.legs() == ["hold"]


async def test_a_repeat_is_believed_only_in_what_the_ledger_says_after_the_key(book, monkeypatch):
    await cut(book, lambda: post(book, key="k1"), how="cut_before")
    _answers(monkeypatch, 401, "not signed in")          # said before the key is looked up: nothing about the first try
    with pytest.raises(HTTPException) as e:
        await post(book, key="k1")
    assert e.value.status_code >= 500 and "outcome not known" in e.value.detail, e.value.detail
    assert len(await rows(book)) == 1 and await counted(book) == 1
    _answers(monkeypatch, 400, "Insufficient agent balance for treasury receive")
    with pytest.raises(HTTPException) as e:
        await post(book, key="k1")
    assert e.value.status_code == 402 and await rows(book) == [] and await counted(book) == 0


async def test_after_a_take_over_the_posts_own_refusal_is_said_and_the_key_is_free(book, monkeypatch):
    real = G.guild_escrow.escrow_deposit
    await cut(book, lambda: post(book, key="k1"), how="cut_before")
    _answers(monkeypatch, 400, "Insufficient agent balance for treasury receive")
    with pytest.raises(HTTPException) as e:
        await post(book, key="k1")
    assert e.value.status_code == 402, e.value.detail
    assert await rows(book) == [] and await counted(book) == 0
    monkeypatch.setattr(G.guild_escrow, "escrow_deposit", real)
    assert (await post(book, key="k1"))["status"] == "open"


async def test_a_bid_that_cannot_be_written_gives_nothing_back_itself(book, monkeypatch):
    oid = (await post(book, stake_required=2, deadline_seconds=86400))["order_id"]
    monkeypatch.setattr(G._gcr, "BID_AGAIN_SET", " ON CONFLICT (no_such_column) DO UPDATE SET price = 1 ")
    with pytest.raises(HTTPException) as e:
        await _bid(book.maker, oid, 3)
    assert e.value.status_code == 503 and "collateral is taken once" in e.value.detail, e.value.detail
    leg = stake_leg("stake", WORKER)
    assert leg in book.legs() and stake_leg("stake_refund", WORKER) not in book.legs() and len(await rows(book)) == 1
    await three_rounds(book)
    assert book.net(WORKER) == 0 and await rows(book) == []


async def test_a_bid_whose_deposit_got_no_answer_says_so(book):
    oid = (await post(book, stake_required=2, deadline_seconds=86400))["order_id"]
    leg = stake_leg("stake", WORKER)
    book.does[leg] = "silent"
    with pytest.raises(HTTPException) as e:
        await _bid(book.maker, oid, 3)
    assert e.value.status_code == 502 and "outcome not known" in e.value.detail and "once" in e.value.detail, e.value.detail
    assert len(await rows(book)) == 1
    book.does.clear()
    await _bid(book.maker, oid, 3)
    assert book.net(WORKER) == -2 and await rows(book) == []


async def test_a_door_that_asks_about_a_bounty_keeps_its_row_and_refuses_one_on_its_way_back(book):
    await cut(book, lambda: post(book, key="k1"))
    [row] = await rows(book)
    oid = row.send["order_id"]
    await job(book)
    assert [x.said for x in await rows(book)] == ["uncounted"]
    async with book.maker() as db:
        assert await G._bounty_landed(db, oid, D(3), keyed=False) is True
    [kept] = await rows(book)
    assert kept.said is None and kept.asked_at is None, "the job leaves it while the door decides"
    await twice(book)
    assert [x.said for x in await rows(book)] == ["returning"]
    async with book.maker() as db:
        with pytest.raises(HTTPException) as e:
            await G._bounty_landed(db, oid, D(3), keyed=False)
    assert e.value.status_code == 503 and "on its way back" in e.value.detail


async def test_a_count_is_given_back_once_when_the_commit_of_the_row_was_lost(book, monkeypatch):
    real = AsyncSession.commit
    once = [1]

    async def _lost(self):
        a_row = any(isinstance(x, models.OpenTransfer) for x in self.new)
        await real(self)
        if a_row and once:
            once.pop()
            raise RuntimeError("the answer of the commit was lost")
    monkeypatch.setattr(AsyncSession, "commit", _lost)
    with pytest.raises(HTTPException) as e:
        await post(book)
    assert e.value.status_code == 503 and book.moves == {}
    assert len(await rows(book)) == 1 and await counted(book) == 1, "the row holds the count"
    await twice(book)
    assert await rows(book) == [] and await counted(book) == 0


def test_a_workflow_step_with_an_earlier_try_frees_its_id_only_on_what_the_ledger_says_after_the_key():
    from agentvault_registry.services import workflows
    early = GuildEscrowError(401, "escrow deposit failed: not signed in")
    after = GuildEscrowError(400, "escrow deposit failed: Insufficient agent balance", again=True)
    assert workflows._may_hold_the_bounty(early, True) is True and workflows._may_hold_the_bounty(early, False) is False
    assert workflows._may_hold_the_bounty(after, True) is False


@pytest.mark.parametrize("status_code,sentence,again", [(400, "Insufficient agent balance for treasury receive", True),
                                                        (400, "amount: not a number", False), (401, "Not authenticated", False),
                                                        (403, "agent_suspended: the account is stopped", True),
                                                        (423, "the funds of this account are held", True)])
async def test_a_deposits_refusal_says_whether_it_counts_for_a_repeat(monkeypatch, status_code, sentence, again):
    _ledger_answers(monkeypatch, status_code, sentence)
    with pytest.raises(GuildEscrowError) as e:
        await escrow.escrow_deposit("did:x", D(1), "guildref:o:hold")
    assert (e.value.status_code, e.value.again) == (status_code, again)

