"""V0691 91-BD: an agent changes or takes back a bid on another registry, and an answer that got lost.

  1. A change and a take back go through the bidder's home to the host; the collateral goes back when the host has said `withdrawn`,
     and a bid placed again sets its own aside.
  2. A lost answer: the home keeps what it asked, gives nothing back, and asks the host until it knows whether the bid stands.
  3. A host of an earlier release has no such door, and nothing changes at home.
  4. Only the bidder's home reaches the host's doors.

The two registries, the home's proxy route and the host's routes are real (the harness of test_declared_links_v0677_db); the ledger is
the double of test_remote_collateral_v0690_db.

Two REAL Postgres databases it may wipe (ORGS_TEST_DB, ORGS_TEST_PEER_DB); skipped without them."""
import importlib.util
import json
import os
import pathlib
import types
from decimal import Decimal as D

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import text

# The skip stands before the harnesses are imported: they skip at import, and pytest would count that under their names.
if not (os.environ.get("ORGS_TEST_DB") and os.environ.get("ORGS_TEST_PEER_DB")):
    pytest.skip("needs two REAL Postgres databases it may wipe: set ORGS_TEST_DB and ORGS_TEST_PEER_DB. Skipped, never silently passed.",
                allow_module_level=True)

from tests.test_declared_links_v0677_db import (ASIA_WORKER, EU_POSTER, SPIFFE, URL, _agent, homes)  # noqa: F401,E402
from tests.test_remote_collateral_v0690_db import Ledger  # noqa: E402
from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import guild_order_reaper as reaper  # noqa: E402
from agentvault_registry.routers import guild as _guild  # noqa: E402

_RESOLVE = _guild._resolve_peer_url     # before a fixture puts a stand-in in its place

OID = "gwo_bidchange01"
LOST = "No answer from the host registry: we do not know yet whether your {} arrived. We keep asking."


def _upgrade(name):
    def run(conn):
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        path = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / f"{name}.py"
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with Operations.context(MigrationContext.configure(conn)):
            mod.upgrade()
    return run


@pytest.fixture
async def w(homes, monkeypatch):  # noqa: F811
    """An open order at EU that asks for a collateral of 2; ASIA's agent bids through ASIA. `lane.does` says what the way to EU does with
    the next request: None, "never_sent", "502", "answer_lost" (the host takes it, the answer is lost), "no_door" (an earlier release)."""
    G = homes.G
    async with homes.on("ASIA") as s:
        await (await s.connection()).run_sync(_upgrade("0332_guild_remote_work"))
        await s.execute(text("ALTER TABLE guild_remote_work ADD COLUMN IF NOT EXISTS state VARCHAR(20), ADD COLUMN IF NOT EXISTS state_seq INTEGER, "
                             "ADD COLUMN IF NOT EXISTS bid_version INTEGER, ADD COLUMN IF NOT EXISTS for_org BOOLEAN"))
        await s.execute(text("ALTER TABLE guild_work_orders ADD COLUMN IF NOT EXISTS resolved_worker_amt NUMERIC(30,10)"))
        await s.commit()
    async with homes.on("EU") as s:
        s.add(models.GuildWorkOrder(id=OID, poster_did=EU_POSTER, title=OID, bounty=5, currency="ECU", status="open", stake_required=2))
        await s.commit()
    ledger = Ledger()
    lane = types.SimpleNamespace(does=None, seen=[], meanwhile=None)

    def answered(code, body):
        return types.SimpleNamespace(status_code=code, json=lambda: body, text=json.dumps(body))

    async def at_eu(call):
        async with homes.on("EU") as eu:
            try:
                out = await call(eu)
            except HTTPException as e:
                return answered(e.status_code, {"detail": e.detail})
        return answered(200, out)

    class Lane:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, headers=None, params=None):
            lane.seen.append(("GET", url))
            if not url.endswith("/bid"):                    # the collateral pre-flight reads the order
                return answered(200, {"stake_required": 2})
            if lane.does == "no_door":                       # an earlier release has this path for POST only
                return answered(405, {"detail": "Method Not Allowed"})
            out = await at_eu(lambda eu: G.read_bid_federated(OID, params["bidder"], params["home_registry_url"], db=eu,
                                                              peer_spiffe_id=SPIFFE["ASIA"]))
            then, lane.meanwhile = lane.meanwhile, None
            if then:                                        # something happens after the host has looked, before its answer arrives
                await then()
            return out

        async def post(self, url, json=None, headers=None):
            does, lane.does = lane.does, None
            lane.seen.append(("POST", url))
            if does == "never_sent":
                raise httpx.ConnectError("refused")
            if does == "502":
                return answered(502, {"detail": "bad gateway"})
            if does == "no_door":
                return answered(404, {"detail": "Not Found"})
            if url.endswith("/question"):
                door, model = G.ask_question_federated, G.FederatedQuestionIn
            elif url.endswith("/question/withdraw"):
                door, model = G.withdraw_question_federated, G.FederatedQuestionBackIn
            elif url.endswith("/bid/change"):
                door, model = G.change_bid_federated, G.FederatedBidChangeIn
            elif url.endswith("/bid/withdraw"):
                door, model = G.withdraw_bid_federated, G.FederatedBidWithdrawIn
            elif url.endswith("/words/withdraw"):
                door, model = G.withdraw_words_federated, G.FederatedWordsBackIn
            else:
                door, model = G.place_bid_federated, G.FederatedBidIn
            out = await at_eu(lambda eu: door(OID, model(**json), db=eu, peer_spiffe_id=SPIFFE["ASIA"]))
            if does == "answer_lost":
                raise httpx.ReadTimeout("no answer")
            return out

    monkeypatch.setattr(G.httpx, "AsyncClient", Lane)
    monkeypatch.setattr(G.peer_reader, "client", lambda site, *, cls, mode, page=None, items=None, **cfg: Lane(**cfg))
    monkeypatch.setattr(G.guild_escrow, "escrow_deposit", ledger.deposit)
    monkeypatch.setattr(G.guild_escrow, "escrow_payout", ledger.payout)
    monkeypatch.setattr(G.guild_escrow, "sent_before", ledger.sent_before)
    monkeypatch.setattr(reaper, "AsyncSessionLocal", lambda: homes.on("ASIA"))

    async def act(action, **body):
        async with homes.on("ASIA") as s:
            call = G.GuildCrossRegistryProxyIn(target_registry_url=URL["EU"], order_id=OID, action=action, **body)
            try:
                out = await G.guild_cross_registry_proxy(call, agent=await _agent(s, ASIA_WORKER), db=s)
            except HTTPException as e:
                return e.status_code, e.detail
        if isinstance(out, dict):
            return 200, out
        return out.status_code, json.loads(out.body)["detail"]

    async def one(registry, sql, **params):
        async with homes.on(registry) as s:
            return (await s.execute(text(sql), params)).mappings().first()

    async def bid_at_eu():
        return await one("EU", "SELECT status, version, price, stake_status FROM guild_bids WHERE order_id = :o", o=OID)

    async def held():
        return await one("ASIA", "SELECT id, status FROM guild_remote_stakes WHERE order_id = :o", o=OID)

    async def record():
        return await one("ASIA", "SELECT price, state, bid_version FROM guild_remote_work WHERE order_id = :o", o=OID)

    async def asked():
        return await one("ASIA", "SELECT kind FROM guild_remote_asks WHERE order_id = :o", o=OID)

    async def ask_again():
        """Two minutes later: the reaper's question to the host."""
        async with homes.on("ASIA") as s:
            await s.execute(text("UPDATE guild_remote_asks SET asked_at = asked_at - interval '3 minutes', checked_at = NULL"))
            await s.commit()
        async with homes.on("ASIA") as s:
            return await reaper._settle_remote_asks(s)

    async def mine():
        async with homes.on("ASIA") as s:
            return await G.my_relayed_work(order_id=None, db=s, actor={"kind": "agent", "agent_did": ASIA_WORKER})

    yield types.SimpleNamespace(G=G, homes=homes, ledger=ledger, lane=lane, act=act, bid_at_eu=bid_at_eu, held=held, record=record,
                                asked=asked, ask_again=ask_again, mine=mine, one=one)


def _ways(w):
    return (len(w.ledger.way("xfstake")), len(w.ledger.way("xfstake_back")), w.ledger.free)


async def test_a_change_and_a_take_back_reach_the_host_and_the_collateral_follows_its_answer(w):
    assert (await w.act("bid", price=3.0))[0] == 200
    code, out = await w.act("change", bid_version=1, price=2.5)
    assert code == 200 and (out["bid_version"], out["price"], out["acts_left"]) == (2, 2.5, 4), out
    assert ((await w.bid_at_eu())["version"], (await w.bid_at_eu())["price"]) == (2, D("2.5"))
    assert (await w.record())["price"] == D("2.5") and await w.asked() is None
    assert (await w.record())["bid_version"] == 2                    # what the console sends with the next change
    assert _ways(w) == (1, 0, D(8))                                  # the change moved nothing

    code, said = await w.act("change", bid_version=1, price=2.0)     # read before the change: refused in the host's words
    assert code == 409 and "award version" not in said and "version 2" in said, said

    code, out = await w.act("withdraw", bid_version=2)
    assert code == 200 and (out["status"], out["collateral"], out["collateral_amount"]) == ("withdrawn", "returned", 2.0), out
    bid = await w.bid_at_eu()
    assert (bid["status"], bid["stake_status"]) == ("withdrawn", "released")
    assert _ways(w) == (1, 1, D(10)) and (await w.held())["status"] == "released"
    assert (await w.record())["state"] == "withdrawn" and await w.asked() is None

    first = (await w.held())["id"]
    assert (await w.act("bid", price=3.0))[0] == 200                 # again: a deposit under its own name, the next version
    bid = await w.bid_at_eu()
    assert (bid["status"], bid["version"], bid["stake_status"]) == ("open", 3, "held")
    assert (await w.held())["id"] != first and _ways(w) == (2, 1, D(8)) and (await w.record())["state"] is None


async def test_a_take_back_whose_answer_is_lost_gives_nothing_back_until_the_host_is_asked(w):
    assert (await w.act("bid", price=3.0))[0] == 200
    w.lane.does = "answer_lost"
    code, said = await w.act("withdraw", bid_version=1)
    assert code == 503 and said.startswith(LOST.format("take back")) and "stays set aside" in said, said
    assert (await w.bid_at_eu())["status"] == "withdrawn"            # the host had taken it
    assert _ways(w) == (1, 0, D(8)) and (await w.asked())["kind"] == "withdraw"
    assert (await w.mine())["asks"][0]["kind"] == "withdraw"

    assert await w.ask_again() == 1
    assert _ways(w) == (1, 1, D(10)) and await w.asked() is None and (await w.record())["state"] == "withdrawn"
    assert await w.ask_again() == 0


async def test_a_take_back_the_host_never_had_leaves_the_bid_and_its_collateral(w):
    assert (await w.act("bid", price=3.0))[0] == 200
    w.lane.does = "502"
    code, said = await w.act("withdraw", bid_version=1)
    assert code == 502 and "We keep asking." in said and "stays set aside" in said, said
    assert await w.ask_again() == 1
    assert (await w.bid_at_eu())["status"] == "open" and _ways(w) == (1, 0, D(8)) and await w.asked() is None

    w.lane.does = "never_sent"                                       # the request did not leave: nothing to ask about
    assert (await w.act("withdraw", bid_version=1))[0] == 503
    assert await w.asked() is None and _ways(w) == (1, 0, D(8))


async def test_a_bid_whose_answer_is_lost_is_found_or_its_collateral_returns(w):
    w.lane.does = "answer_lost"
    code, said = await w.act("bid", price=3.0, order_title="A task")
    assert code == 503 and said.startswith(LOST.format("bid")), said
    assert await w.record() is None and (await w.asked())["kind"] == "bid"
    assert await w.ask_again() == 1                                  # it stands: the record says so
    assert (await w.record())["price"] == D("3") and _ways(w) == (1, 0, D(8)) and await w.asked() is None


async def test_a_bid_the_host_never_had_gives_the_collateral_back_when_asked(w):
    w.lane.does = "502"
    code, said = await w.act("bid", price=3.0)
    assert code == 502 and "We keep asking." in said, said
    assert _ways(w) == (1, 0, D(8))                                  # not before the host has said there is none
    assert await w.ask_again() == 1
    assert await w.bid_at_eu() is None and _ways(w) == (1, 1, D(10)) and await w.asked() is None


async def test_a_host_of_an_earlier_release_changes_nothing_at_home(w):
    assert (await w.act("bid", price=3.0))[0] == 200
    for action, body in (("change", {"price": 2.0}), ("withdraw", {})):
        w.lane.does = "no_door"
        assert await w.act(action, bid_version=1, **body) == (409, "That registry does not take changes to a bid yet.")
        assert await w.asked() is None
    assert (await w.bid_at_eu())["status"] == "open" and _ways(w) == (1, 0, D(8)) and (await w.record())["price"] == D("3")


async def test_only_the_bidders_home_reaches_the_hosts_doors(w):
    assert (await w.act("bid", price=3.0))[0] == 200
    G = w.G
    mine = {"bidder_did": ASIA_WORKER, "home_registry_url": URL["ASIA"], "bid_version": 1}
    for call in (lambda s: G.change_bid_federated(OID, G.FederatedBidChangeIn(**mine, price=1.0), db=s, peer_spiffe_id=SPIFFE["EU"]),
                 lambda s: G.withdraw_bid_federated(OID, G.FederatedBidWithdrawIn(**mine), db=s, peer_spiffe_id=SPIFFE["EU"]),
                 lambda s: G.read_bid_federated(OID, ASIA_WORKER, URL["ASIA"], db=s, peer_spiffe_id=SPIFFE["EU"])):
        async with w.homes.on("EU") as s:
            with pytest.raises(HTTPException) as e:
                await call(s)
            assert e.value.status_code == 403
    assert (await w.bid_at_eu())["status"] == "open"


async def test_a_bid_sent_while_the_host_is_asked_keeps_its_collateral(w):
    w.lane.does = "502"
    assert (await w.act("bid", price=3.0))[0] == 502                 # the host never had it; its collateral is held here
    again = []

    async def place_again():
        again.append(await w.act("bid", price=3.0))

    w.lane.meanwhile = place_again                                   # the answer on its way says there is no bid
    assert await w.ask_again() == 1
    assert again[0][0] == 200 and (await w.bid_at_eu())["stake_status"] == "held"
    assert _ways(w) == (1, 0, D(8)) and (await w.held())["status"] == "held"      # one deposit, and it stays with the bid
    assert await w.asked() is None and (await w.record())["state"] is None


async def test_a_host_without_the_read_is_not_asked_again(w):
    w.lane.does = "answer_lost"
    assert (await w.act("bid", price=3.0))[0] == 503
    w.lane.does = "no_door"
    assert await w.ask_again() == 1
    assert await w.asked() is None and _ways(w) == (1, 0, D(8))      # nothing is concluded: the collateral stays held
    assert await w.ask_again() == 0


async def test_a_bid_on_a_partner_network_writes_no_question_and_promises_none(w, monkeypatch):
    class Partnered(str):
        partner, peer = True, None

    async def partnered(db, url, route=None):
        return Partnered(URL["EU"])

    async def going(db, target):
        return None

    monkeypatch.setattr(w.G, "_resolve_peer_url", partnered)
    monkeypatch.setattr(w.G._gcr, "admit_going", going)
    monkeypatch.setattr(w.G, "_fed_client_config", lambda target: ({}, {}))
    w.lane.does = "502"
    code, said = await w.act("bid", price=3.0)
    assert code == 502 and said == "bad gateway" and await w.asked() is None, said
    w.lane.does = "answer_lost"
    code, said = await w.act("bid", price=3.0)
    assert code == 503 and "We keep asking." not in said and "Read the task again" in said and await w.asked() is None, said


async def test_a_take_back_the_host_does_not_know_keeps_the_question_while_collateral_is_held(w):
    w.lane.does = "502"
    assert (await w.act("bid", price=3.0))[0] == 502
    async with w.homes.on("ASIA") as s:                              # a bid whose answer was lost before questions were written down
        await s.execute(text("DELETE FROM guild_remote_asks"))
        await s.commit()
    code, said = await w.act("withdraw", bid_version=1)
    assert code == 404 and "goes back to you as soon as that registry confirms it" in said, said
    assert (await w.asked())["kind"] == "withdraw" and _ways(w) == (1, 0, D(8))
    assert await w.ask_again() == 1
    assert _ways(w) == (1, 1, D(10)) and await w.asked() is None


async def _ask_from_asia(w, **body):
    async with w.homes.on("ASIA") as s:
        try:
            out = await w.G.guild_cross_registry_question(
                w.G.CrossRegistryQuestionIn(target_registry_url=URL["EU"], order_id=OID, **body), agent=await _agent(s, ASIA_WORKER), db=s)
        except HTTPException as e:
            return e.status_code, e.detail
    if isinstance(out, dict):
        return 200, out
    return out.status_code, json.loads(out.body)["detail"]


async def test_a_question_from_another_registry_is_asked_there_answered_and_told_at_home(w):
    from agentvault_registry.services import step_outbox
    G = w.G
    code, out = await _ask_from_asia(w, action="ask", text="Which format?", order_title="An order")
    assert code == 200 and out["via"] == "federation", (code, out)
    qid = out["question_id"]
    assert (await w.one("EU", "SELECT home_registry_url, question FROM guild_order_questions WHERE id = :q", q=qid))["home_registry_url"] == URL["ASIA"]
    assert (await w.one("ASIA", "SELECT asker_did FROM guild_remote_questions WHERE order_id = :o", o=OID))["asker_did"] == ASIA_WORKER

    async with w.homes.on("EU") as s:
        await G.answer_question(OID, qid, G.guild_questions.AnswerIn(text="Plain text."), await _agent(s, EU_POSTER), s)
    row = await w.one("EU", "SELECT id, order_id, seq, worker_did, home, kind FROM guild_step_outbox WHERE order_id = :o", o=OID)
    assert (row["kind"], row["worker_did"], row["home"]) == ("answered", ASIA_WORKER, URL["ASIA"]), dict(row)
    async with w.homes.on("EU") as s:
        notice = await step_outbox.body_of(s, row)
    assert "Plain text." not in json.dumps(notice) and "Which format?" not in json.dumps(notice), notice

    async def arrives():
        async with w.homes.on("ASIA") as s:
            return await G.receive_guild_notice(G.GuildNoticeIn(**notice), db=s, peer_spiffe_id=SPIFFE["EU"])

    assert (await arrives())["notified"] is True
    assert (await arrives())["notified"] is False                       # the same notice again tells nobody a second time

    code, out = await _ask_from_asia(w, action="withdraw", question_id=qid)
    assert code == 200 and out["taken_back"] == "question", (code, out)
    assert (await w.one("EU", "SELECT question FROM guild_order_questions WHERE id = :q", q=qid))["question"] is None


async def test_a_secret_never_leaves_home_and_a_host_without_the_door_takes_no_question(w):
    code, said = await _ask_from_asia(w, action="ask", text="Is avreg_abcdefgh12345678 the key?")
    assert code == 422 and not w.lane.seen, (code, said, w.lane.seen)
    w.lane.does = "no_door"
    code, said = await _ask_from_asia(w, action="ask", text="Which format?")
    assert (code, said) == (409, "That registry does not take questions yet."), (code, said)


# --- 5. one name for a registry elsewhere ---------------------------------------------------------------------------------------------

async def _act_at(w, at, action, **body):
    """As `act`, with the host named as the caller typed it."""
    async with w.homes.on("ASIA") as s:
        call = w.G.GuildCrossRegistryProxyIn(target_registry_url=at, order_id=OID, action=action, **body)
        out = await w.G.guild_cross_registry_proxy(call, agent=await _agent(s, ASIA_WORKER), db=s)
    return out if isinstance(out, dict) else json.loads(out.body)


async def _collateral(w):
    return await w.one("ASIA", "SELECT host_registry, status FROM guild_remote_stakes WHERE order_id = :o", o=OID)


@pytest.fixture
def peers(w, monkeypatch):
    """The way to another registry as it is: the peer row is found by its name or its address."""
    monkeypatch.setattr(w.G, "_resolve_peer_url", _RESOLVE)
    return w


async def test_a_bid_by_address_is_taken_back_by_the_peers_name(peers):
    w = peers
    assert (await w.act("bid", price=3.0))[0] == 200
    out = await _act_at(w, "EU", "withdraw", bid_version=1)
    assert (out["status"], out["collateral"]) == ("withdrawn", "returned"), out
    assert _ways(w) == (1, 1, D(10)) and (await w.held())["status"] == "released" and (await w.record())["state"] == "withdrawn"


async def test_a_bid_by_the_peers_name_is_found_by_the_hosts_release(peers):
    w = peers
    assert (await _act_at(w, "EU", "bid", price=3.0)).get("ok")
    assert (await _collateral(w))["host_registry"] == "eu.declared.test"
    assert (await w.record())["price"] == D("3")
    async with w.homes.on("ASIA") as s:
        out = await w.G.federated_stake_action(w.G.FederatedStakeIn(order_id=OID, bidder_did=ASIA_WORKER, action="release",
                                                                    host_registry=URL["EU"]), db=s, peer_spiffe_id=SPIFFE["EU"])
    assert out["action"] == "release", out
    assert _ways(w) == (1, 1, D(10)) and (await _collateral(w))["status"] == "released"


async def test_collateral_written_under_the_typed_name_is_still_found(peers):
    w = peers
    assert (await w.act("bid", price=3.0))[0] == 200
    async with w.homes.on("ASIA") as s:
        await s.execute(text("UPDATE guild_remote_stakes SET host_registry = 'eu' WHERE order_id = :o"), {"o": OID})
        await s.commit()
    out = await _act_at(w, "EU", "withdraw", bid_version=1)
    assert out["collateral"] == "returned" and _ways(w) == (1, 1, D(10)), out


# --- 6. a bid that stands for an organization, and a registry that is not the home -----------------------------------------------------

async def test_a_bid_that_stands_for_an_organization_is_not_changed_from_elsewhere(w):
    assert (await w.act("bid", price=3.0))[0] == 200
    async with w.homes.on("EU") as s:
        await s.execute(text("UPDATE guild_bids SET on_behalf_of_org_id = 'org-asia' WHERE order_id = :o"), {"o": OID})
        await s.commit()
    code, said = await w.act("change", bid_version=1, price=2.5)
    assert code == 409 and "This bid stands for an organization. Take it back and bid again." in said, (code, said)
    assert (await w.bid_at_eu())["price"] == D("3") and await w.asked() is None
    assert (await w.act("withdraw", bid_version=1))[0] == 200


async def test_a_bid_sent_for_an_organization_is_marked_at_home(w, monkeypatch):
    """The pages here offer no change for such a bid: what the home recorded says so. A bid of the agent's own, placed again, unmarks it."""
    async def payee(db, agent_did, org_id):
        return "did:theprotocol:asia:org-treasury"
    monkeypatch.setattr(w.G, "_validate_firm_bid", payee)

    async def marked():
        async with w.homes.on("ASIA") as s:
            return (await s.execute(text("SELECT for_org FROM guild_remote_work WHERE order_id = :o"), {"o": OID})).scalar()
    assert (await w.act("bid", price=3.0, on_behalf_of_org_id="org-asia"))[0] == 200
    assert await marked() is True
    assert (await w.act("withdraw", bid_version=1))[0] == 200
    assert (await w.act("bid", price=3.0))[0] == 200
    assert await marked() is False


async def test_another_registry_that_names_itself_as_the_home_is_refused(w):
    assert (await w.act("bid", price=3.0))[0] == 200
    G, rosa, caller = w.G, "https://rosa.declared.test", "spiffe://rosa.declared.test/service/registry"
    async with w.homes.on("EU") as s:
        s.add(models.PeerRegistry(name="ROSA", base_url=rosa, admin_contact_email="ops@rosa.example", status="ACTIVE",
                                  discovery_auth_info={}, peer_type="frame", trust_domain="rosa.declared.test", spiffe_id=caller,
                                  licence_state="licensed", owner_developer_id=11))
        await s.commit()
    mine = {"bidder_did": ASIA_WORKER, "home_registry_url": rosa, "bid_version": 1}
    for call in (lambda s: G.change_bid_federated(OID, G.FederatedBidChangeIn(**mine, price=1.0), db=s, peer_spiffe_id=caller),
                 lambda s: G.withdraw_bid_federated(OID, G.FederatedBidWithdrawIn(**mine), db=s, peer_spiffe_id=caller),
                 lambda s: G.read_bid_federated(OID, ASIA_WORKER, rosa, db=s, peer_spiffe_id=caller)):
        async with w.homes.on("EU") as s:
            with pytest.raises(HTTPException) as e:
                await call(s)
            assert e.value.status_code == 403, e.value.detail
    assert (await w.bid_at_eu())["status"] == "open" and (await w.bid_at_eu())["price"] == D("3")


async def test_another_registry_does_not_take_back_a_question_it_did_not_bring(w):
    code, out = await _ask_from_asia(w, action="ask", text="How long is the list?", order_title="An order")
    assert code == 200, (code, out)
    G, rosa, caller = w.G, "https://rosa.declared.test", "spiffe://rosa.declared.test/service/registry"
    async with w.homes.on("EU") as s:
        s.add(models.PeerRegistry(name="ROSA", base_url=rosa, admin_contact_email="ops@rosa.example", status="ACTIVE",
                                  discovery_auth_info={}, peer_type="frame", trust_domain="rosa.declared.test", spiffe_id=caller,
                                  licence_state="licensed", owner_developer_id=11))
        await s.commit()
    qid = (await w.one("EU", "SELECT id FROM guild_order_questions WHERE order_id = :o", o=OID))["id"]
    async with w.homes.on("EU") as s:
        with pytest.raises(HTTPException) as e:
            await G.withdraw_question_federated(OID, G.FederatedQuestionBackIn(asker_did=ASIA_WORKER, home_registry_url=rosa,
                                                                               question_id=qid), db=s, peer_spiffe_id=caller)
        assert e.value.status_code == 403, e.value.detail
    row = await w.one("EU", "SELECT question_withdrawn_at FROM guild_order_questions WHERE id = :q", q=qid)
    assert row["question_withdrawn_at"] is None
