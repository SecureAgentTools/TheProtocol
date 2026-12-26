"""V0686 86-DS: what a dispute split gives a provider on another registry is sent to that registry, on a REAL PostgreSQL through the
routes' own functions (an administrator's resolve, a ruling on the record).

  - the share goes to the market's gateway account with a credit that names the provider, and the market's worker sends it home whatever its
    size; a provider of this registry is paid directly, as before, and the client's part is the same either way;
  - where the share cannot travel (the market is switched off, the send route would refuse the provider) the split is refused with the reason,
    the preview shows the same one, nothing changes, and a split with nothing for the provider still goes through;
  - whatever stops on the way is finished once: the units leave the escrow once and one credit is written, also after the ledger has forgotten
    its keys, and a share an earlier attempt paid into an account here is not paid a second time.

The ledger is the double of test_contract_units_move_once_v0686_db, and the send route answers as paid. Skipped unless ORGS_TEST_DB names a
throwaway database it may WIPE.
"""
from __future__ import annotations

import json
import os
import uuid
from decimal import Decimal

import httpx
import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from tests.test_contract_units_move_once_v0686_db import (FULL, POSTER, REMOTE, THERE, TREASURY, WORKER, Ledger, _by_ruling, _contract,  # noqa: E402,F401
                                                          _events, _later, _no, _record, _rule, _run, _sql, _state, _stopped, _sweep, install, mk,
                                                          v2_resolve_by_admin)

from sqlalchemy import select, text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import contracts_v2 as v2  # noqa: E402
from agentvault_registry.services import contract_settlement as cs, dispute_settlement, exchange_service as market_service  # noqa: E402

GATEWAY = market_service.GATEWAY_DID
HALF = FULL / 2
AWAY = {"rail": "gateway_repat", "provider_home": THERE}
WAYS = [(v2_resolve_by_admin, HALF), (_by_ruling, FULL)]      # the act, and what it gives the provider
WAY_NAMES = ["resolve", "ruling"]


class Market(Ledger):
    """The ledger, and the send route the market's worker calls as the gateway: it answers that the units have arrived."""

    def __init__(self):
        super().__init__()
        self.sends = []

    async def post(self, url, **kw):
        if not str(url).endswith("/api/v1/teg/send"):
            return await super().post(url, **kw)
        self.sends.append((kw["json"]["receiver_did"], Decimal(kw["json"]["amount"])))
        return httpx.Response(200, json={"ok": True, "status": "completed", "transfer_id": f"s-{len(self.sends)}"},
                              request=httpx.Request("POST", str(url)))


@pytest.fixture
async def market(mk, monkeypatch):
    """A registry whose market is on and that holds the provider's card, as it does for every contract with another registry."""
    monkeypatch.setattr(market_service, "EXCHANGE_ENABLED", True)
    # what migration 0091 declares and the model does not
    await _sql(mk, "ALTER TABLE exchange_gateway_credits ALTER COLUMN status SET DEFAULT 'pending', ALTER COLUMN attempts SET DEFAULT 0")
    await _sql(mk, "TRUNCATE exchange_gateway_credits RESTART IDENTITY")
    await _sql(mk, "DELETE FROM agent_cards WHERE agent_did = :d", d=REMOTE)
    async with mk() as db:
        db.add(models.AgentCard(id=uuid.uuid4(), developer_id=1, agent_did=REMOTE, name="worker", is_active=True, card_data={
            "name": "worker", "federation_metadata": {"spiffe_id": "spiffe://there.example/agent/worker", "origin_registry_name": THERE}}))
        await db.commit()
    return install(monkeypatch, Market())


async def _disputed(mk, *, remote=True) -> str:
    """A disputed contract of 100 with its open record."""
    cid = await _contract(mk, "disputed", "submitted", remote=remote)
    await _record(mk, cid)
    return cid


async def _credits(mk, cid) -> list:
    async with mk() as db:
        rows = (await db.execute(text("SELECT did, home_registry, amount, origin, status FROM exchange_gateway_credits "
                                      "WHERE ref LIKE 'ctrref:' || CAST(:c AS TEXT) || ':%' ORDER BY id"), {"c": cid})).all()
    return [tuple(r) for r in rows]


def _share(amount, status="pending") -> list:
    """The one credit a split leaves for the provider."""
    return [(REMOTE, THERE, amount, "contract_dispute", status)]


def _resolve(pct):
    async def act(db, cid):
        return await v2.admin_resolve_contract(cid, v2.ResolveIn(provider_pct=pct), dev=await db.get(models.Developer, 3), db=db)
    return act


async def _shown(mk, cid, ruling="IN_FAVOR_OF_DEFENDANT") -> dict:
    """What the ruler sees before ruling."""
    async with mk() as db:
        record = (await db.execute(select(models.Dispute).where(models.Dispute.contract_ref == cid))).scalar_one()
        return (await dispute_settlement.preview(db, record, ruling))["money"]


def _split_of(act, said) -> dict:
    return said["compensation"]["contract"]["split"] if act is _by_ruling else said


# ── where the share goes ──────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("act, share", WAYS, ids=WAY_NAMES)
async def test_the_share_of_a_provider_on_another_registry_is_sent_there(mk, market, act, share):
    cid = await _disputed(mk)
    shown = await _shown(mk, cid)
    assert shown["moves"] is True and shown["provider_home"] == THERE and Decimal(shown["provider_gets"]) == FULL
    split = _split_of(act, await _run(mk, act, cid))
    assert (Decimal(split["provider_amt"]), Decimal(split["client_amt"])) == (share, FULL - share)
    assert {k: split[k] for k in AWAY} == AWAY, "the answer names the way"
    assert market.paid(cid) == {who: due for who, due in ((GATEWAY, share), (POSTER, FULL - share)) if due}, "no account of the provider's here"
    assert await _credits(mk, cid) == _share(share)
    assert await _state(mk, cid) == ("completed", "cancelled")
    (ended,) = [p for e, p in await _events(mk, cid) if e == "resolved"]
    assert {k: ended[k] for k in AWAY} == AWAY and Decimal(ended["provider_amt"]) == share

    assert await _run(mk, market_service.repatriate_gateway_credits) == 1
    assert market.sends == [(REMOTE, share)] and await _credits(mk, cid) == _share(share, "paid"), "the market's worker sent it home"
    assert await _run(mk, market_service.repatriate_gateway_credits) == 0 and len(market.sends) == 1


@pytest.mark.parametrize("act, share", WAYS, ids=WAY_NAMES)
async def test_a_provider_of_this_registry_is_paid_directly_whether_the_market_is_on_or_not(mk, market, monkeypatch, act, share):
    for on in (True, False):
        monkeypatch.setattr(market_service, "EXCHANGE_ENABLED", on)
        cid = await _disputed(mk, remote=False)
        assert (await _shown(mk, cid))["provider_home"] is None
        split = _split_of(act, await _run(mk, act, cid))
        assert set(split) & set(AWAY) == set()
        assert market.paid(cid) == {who: due for who, due in ((WORKER, share), (POSTER, FULL - share)) if due}
        assert await _credits(mk, cid) == [] and await _state(mk, cid) == ("completed", "cancelled")


async def test_a_small_share_goes_home_whole_and_a_fragment_still_waits_for_more(mk, market):
    cid = await _disputed(mk)
    await _sql(mk, "UPDATE contract_milestones SET amount = 0.6 WHERE contract_id = :c", c=cid)
    await _run(mk, v2_resolve_by_admin, cid)
    small = Decimal("0.3")
    assert small < market_service.REPAT_DUST and await _credits(mk, cid) == _share(small)
    await _sql(mk, "INSERT INTO exchange_gateway_credits (did, home_registry, currency, amount, origin, ref) VALUES (:d, :h, 'ECU', 0.3, 'dividend', 'f')",
               d=REMOTE, h=THERE)
    await _run(mk, market_service.repatriate_gateway_credits)
    assert market.sends == [(REMOTE, small)] and await _credits(mk, cid) == _share(small, "paid")


# ── where it cannot travel ────────────────────────────────────────────────────────────────────

async def _market_off(mk, monkeypatch):
    monkeypatch.setattr(market_service, "EXCHANGE_ENABLED", False)


async def _card_gone(mk, monkeypatch):
    await _sql(mk, "DELETE FROM agent_cards WHERE agent_did = :d", d=REMOTE)


async def _other_unit(mk, monkeypatch):
    monkeypatch.setenv("FRAME_CURRENCY", "ECU")
    for name in ("FX_ENABLED", "FX_ROUTE_ENABLED"):
        monkeypatch.delenv(name, raising=False)


CANNOT = [(_market_off, "switched off (EXCHANGE_ENABLED)"), (_card_gone, "no federated agent card is cached"), (_other_unit, "cannot pay in another currency")]   # V0688 87-FU: the sentence says it so, and names no frame


@pytest.mark.parametrize("cannot, why", CANNOT, ids=[f.__name__.strip("_") for f, _w in CANNOT])
async def test_a_share_that_cannot_travel_refuses_the_split_and_the_contract_stays_disputed(mk, market, monkeypatch, cannot, why):
    cid = await _disputed(mk)
    await cannot(mk, monkeypatch)
    shown = await _shown(mk, cid)
    assert shown["moves"] is False and why in shown["why"] and THERE in shown["why"], shown
    for act, _share_ in WAYS:
        assert await _no(mk, act, cid) == shown["why"], "the preview and the refusal say the same"
    assert market.out(cid) == 0 and await _credits(mk, cid) == [] and await _events(mk, cid) == []
    assert await _state(mk, cid) == ("disputed", "submitted")
    async with mk() as db:
        record = (await db.execute(select(models.Dispute).where(models.Dispute.contract_ref == cid))).scalar_one()
        assert record.status == "OPEN", "and the ruling is not written"
        said = await cs.settle_linked_contract_for_ruling(db, record, "IN_FAVOR_OF_DEFENDANT")      # the way turned out closed after the ruling
        assert said["split"] == f"waits: {shown['why']}" and "provider_pct" not in said
    assert market.out(cid) == 0 and await _state(mk, cid) == ("disputed", "submitted")


@pytest.mark.parametrize("way", WAY_NAMES)
async def test_a_split_with_nothing_for_the_provider_needs_no_way_there(mk, market, monkeypatch, way):
    await _market_off(mk, monkeypatch)
    cid = await _disputed(mk)
    if way == "resolve":
        await _run(mk, _resolve(0), cid)
    else:
        async with mk() as db:
            record = (await db.execute(text("SELECT id FROM disputes WHERE contract_ref = :c"), {"c": cid})).scalar()
            shown = await _shown(mk, cid, "IN_FAVOR_OF_COMPLAINANT")
            assert shown["moves"] is True and shown["provider_home"] is None, "no registry is named where nothing goes"
            await _rule(db, record, "IN_FAVOR_OF_COMPLAINANT")
    assert market.paid(cid) == {POSTER: FULL} and await _state(mk, cid) == ("completed", "cancelled")

    empty = await _disputed(mk)      # its escrow paid out already: there is no share to send
    await _sql(mk, "UPDATE contract_milestones SET status = 'released' WHERE contract_id = :c", c=empty)
    await _run(mk, v2_resolve_by_admin, empty)
    assert market.out(empty) == 0 and (await _state(mk, empty))[0] == "completed" and await _credits(mk, empty) == []


# ── what stopped on the way ───────────────────────────────────────────────────────────────────

async def _until_done(mk, market, cid) -> None:
    """The reaper's later rounds, each with the ledger's keys forgotten as after a day."""
    for _ in range(3):
        await _later(mk, cid, 60 * 24)
        market.forget()
        await _sweep(mk)


@pytest.mark.parametrize("act, share, leg", [      # the ruling gives the client nothing, so only the resolve has a part for it
    (v2_resolve_by_admin, HALF, "resolve_provider_xfge"), (v2_resolve_by_admin, HALF, "resolve_client"), (_by_ruling, FULL, "resolve_provider_xfge"),
], ids=["resolve-provider", "resolve-client", "ruling-provider"])
@pytest.mark.parametrize("ends", ["lost", "unanswered", "unsent", "refused"])
async def test_a_split_that_stopped_is_finished_once(mk, market, act, share, leg, ends):
    cid = await _disputed(mk)
    market.ends[leg] = [ends]
    await _stopped(mk, act, cid)
    assert await _state(mk, cid) == ("completed", "submitted"), "the end stands and its payout is owed"
    assert await _credits(mk, cid) == (_share(share) if leg == "resolve_client" else []), "a credit says that the units are with the gateway"
    market.readable = False
    await _later(mk, cid, 6)
    await _sweep(mk)
    sent = market.out(cid)
    market.readable = True
    assert await _state(mk, cid) == ("completed", "submitted"), "nothing is sent while the ledger cannot be asked"
    await _until_done(mk, market, cid)
    assert sent <= FULL and market.paid(cid) == {who: due for who, due in ((GATEWAY, share), (POSTER, FULL - share)) if due}
    assert await _credits(mk, cid) == _share(share) and await _state(mk, cid) == ("completed", "cancelled")


async def test_a_stop_between_the_payout_and_its_credit_is_made_good(mk, market, monkeypatch):
    cid = await _disputed(mk)
    write = market_service._add_gateway_credit

    async def stops(*a, **kw):
        raise RuntimeError("the database went away")
    monkeypatch.setattr(market_service, "_add_gateway_credit", stops)
    await _stopped(mk, v2_resolve_by_admin, cid)
    assert market.paid(cid) == {GATEWAY: HALF} and await _credits(mk, cid) == []
    monkeypatch.setattr(market_service, "_add_gateway_credit", write)
    await _until_done(mk, market, cid)
    assert market.paid(cid) == {GATEWAY: HALF, POSTER: HALF} and await _credits(mk, cid) == _share(HALF)


async def _claimed(mk, pct=50) -> str:
    """A split that was claimed half an hour ago and has not ended."""
    cid = await _contract(mk, "completed", "submitted", remote=True)
    await _sql(mk, "INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload) VALUES (:c, 1, 'resolving', 'admin:3', "
                   "CAST(:p AS JSONB))", c=cid, p=json.dumps({"provider_pct": pct, "owed": True}))
    await _later(mk, cid, 31)
    return cid


async def test_a_split_that_was_cut_off_after_its_claim_is_made(mk, market):
    cid = await _claimed(mk)
    await _sweep(mk)
    assert market.paid(cid) == {GATEWAY: HALF, POSTER: HALF} and await _credits(mk, cid) == _share(HALF)
    assert await _state(mk, cid) == ("completed", "cancelled")


async def test_a_share_that_an_earlier_attempt_paid_into_an_account_here_is_not_paid_again(mk, market):
    cid = await _claimed(mk)
    market.row(f"ref:ctrref:{cid}:resolve_provider|via:treasury", "reward_fund_contract_settle", TREASURY, REMOTE, 50)
    await _until_done(mk, market, cid)
    assert market.paid(cid) == {REMOTE: HALF, POSTER: HALF} and await _credits(mk, cid) == []
    (ended,) = [p for e, p in await _events(mk, cid) if e == "resolved"]
    assert set(ended) & set(AWAY) == set() and await _state(mk, cid) == ("completed", "cancelled")


@pytest.mark.parametrize("leg", ["resolve_provider_xfge", "resolve_provider"])
async def test_a_share_the_ledger_shows_with_another_amount_is_held(mk, market, leg):
    cid = await _claimed(mk)
    market.row(f"ref:ctrref:{cid}:{leg}|via:treasury", "reward_fund_contract_settle", TREASURY, GATEWAY, 30)
    await _until_done(mk, market, cid)
    assert market.out(cid) == 30 and await _credits(mk, cid) == [] and await _state(mk, cid) == ("completed", "submitted")
    assert [e for e, _p in await _events(mk, cid)] == ["resolving", "payout_held"]
