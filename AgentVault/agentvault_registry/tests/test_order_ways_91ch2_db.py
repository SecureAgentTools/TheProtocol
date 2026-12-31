"""V0691 91-CH2: the ways out of a Guild order's dispute that need no ruling, through the routes, against a REAL Postgres (ORGS_TEST_DB).

The world is 90-HA's: an order of 5 with an agreed test, the dispute filed by the routes and the reaper themselves. The escrow is a
double that writes down what it was asked to pay, and can be told to fail."""
from __future__ import annotations

import datetime as dt
import os
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from tests.test_hand_in_again_90ha_db import (POSTER, WORKER, _award, _fail, _hand_in, _order, _refusal, _row, _verify,  # noqa: E402,F401
                                              poster, w, worker)
from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import guild_order_reaper as reaper  # noqa: E402
from agentvault_registry.routers import guild as g  # noqa: E402
from agentvault_registry.routers import org_commission as oc  # noqa: E402
from agentvault_registry.routers import organizations as orgs  # noqa: E402
from agentvault_registry.services import guild_cross_root as gcr  # noqa: E402
from agentvault_registry.services import held_payout, order_ways, work_steps, work_ways  # noqa: E402

OID = "gwo_h1"
PAYOUT = Decimal("4.875")       # 5 less the fee of 2.5 %


@pytest.fixture
def ledger(monkeypatch):
    class Book:
        def __init__(self):
            self.rows, self.fail = [], False

        def paid(self, to=None):
            return sum((a for t, a, _leg in self.rows if to in (None, t)), Decimal(0))

    book = Book()

    async def payout(db, to, amount, oid, leg):
        if book.fail:
            raise g.guild_escrow.GuildEscrowError(502, "the ledger did not answer")
        book.rows.append((to, Decimal(str(amount)), leg))
        return {}

    async def sent(db, oid, due):
        return set()

    async def moved(db, refs):
        out = {}
        for _to, amount, leg in book.rows:
            if (ref := f"guildref:{OID}:{leg}") in set(refs):
                out[ref] = out.get(ref, Decimal(0)) + amount
        return out
    monkeypatch.setattr(g._gs.escrow, "moved_under", moved)
    monkeypatch.setattr(g.guild_escrow, "escrow_payout", payout)
    monkeypatch.setattr(g.guild_escrow, "sent_before", sent)
    monkeypatch.setattr(g.guild_escrow, "sent_already", sent)
    return book


async def _call(w, route, *args, who=None, **kw):
    async with w.mk() as s:
        return await route(*args, agent=who, db=s, **kw)


async def _pay(w, who=poster, oid=OID, **body):
    async with w.mk() as s:
        return await g.pay_after_all(oid, g.DisputePayIn(**body), None, agent=who, db=s)


async def _let_go(w, who=poster, oid=OID, until=None):
    return await _call(w, g.let_go, oid, g.LetGoIn(until=until), who=who)


async def _give_back(w, who=worker, oid=OID, words=None):
    return await _call(w, g.give_back, oid, g.GiveBackIn(words=words), who=who)


async def _rejected(w, verdict="passed"):
    """Handed in, then refused by the poster: a dispute the poster opened. The agreed test's verdict is filed first."""
    await _award(w, OID)
    await _set(w, "UPDATE guild_work_orders SET fee_bps = 250 WHERE id = :o", o=OID)
    await _hand_in(w, OID, {"report": "the report"})
    await _fail(w, OID, outcome=verdict)
    out = await _verify(w, OID, False)
    assert out["status"] == "disputed"
    return out["ddr_dispute_id"]


async def _record(w, rid=None):
    sql = "SELECT status, ruling, outcome -> 'money' ->> 'kind' AS kind, ruled_by FROM disputes WHERE "
    return await _row(w, sql + ("id = :i" if rid else "guild_order_id = :o ORDER BY id DESC LIMIT 1"),
                      **({"i": int(rid)} if rid else {"o": OID}))


async def _steps(w, oid=OID):
    async with w.mk() as s:
        return [r[0] for r in (await s.execute(text("SELECT event_type FROM guild_order_events WHERE order_id = :o ORDER BY seq"),
                                                {"o": oid})).all()]


async def _set(w, sql, **params):
    async with w.mk() as s:
        await s.execute(text(sql), params)
        await s.commit()


def _soon(days=7) -> str:
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=days)).replace(microsecond=0).isoformat()


async def _silent(w):
    """Handed in, the poster said nothing: the reaper's own flag."""
    await _award(w, OID)
    await _hand_in(w, OID, {"report": "the report"})
    await _set(w, "UPDATE guild_work_orders SET submitted_at = now() - interval '30 days' WHERE id = :o", o=OID)
    async with w.mk() as s:
        assert await reaper._flag_disputed(s, OID, POSTER, WORKER, {"reason": "submitted_timeout", "days": 7}, from_status="submitted")


# ── pay after all ───────────────────────────────────────────────�

async def test_the_poster_pays_after_all_and_the_dispute_closes_without_a_ruling(w, ledger):
    rid = await _rejected(w)
    out = await _pay(w, stars=4)
    assert out["after_dispute"] is True and out["status"] == "settled", out
    assert ledger.paid(WORKER) == PAYOUT and ledger.paid() == PAYOUT
    assert (await _record(w, rid)) == {"status": "CLOSED", "ruling": "DISMISSED", "kind": "pay_after_all", "ruled_by": None}
    assert "pay_after_all" in await _steps(w) and (await _order(w, OID))["status"] == "settled"
    code, why = await _refusal(_pay(w))
    assert code == 409 and ledger.paid() == PAYOUT, why


async def test_paying_after_all_is_refused_before_anything_moves(w, ledger):
    rid = await _rejected(w)
    assert (await _refusal(_pay(w, who=worker)))[0] == 403
    assert "newer delivery" in (await _refusal(_pay(w, delivery=2)))[1]
    await _set(w, "UPDATE disputes SET ruling = 'IN_FAVOR_OF_COMPLAINANT', status = 'CLOSED', ruled_at = now() WHERE id = :i", i=int(rid))
    assert "is ruled" in (await _refusal(_pay(w)))[1]
    assert ledger.rows == [] and (await _order(w, OID))["status"] == "disputed" and "pay_after_all" not in await _steps(w)


async def test_a_payment_that_stopped_takes_none_of_the_ways(w, ledger):
    await _rejected(w)
    await _set(w, "UPDATE guild_order_events SET actor_did = 'reaper', payload = CAST(:p AS JSONB) "
                  "WHERE order_id = :o AND event_type = 'disputed'", o=OID, p='{"stuck": "settling"}')
    for act in (_pay(w), _let_go(w), _let_go(w, who=worker), _give_back(w)):
        code, why = await _refusal(act)
        assert code == 409 and "stopped" in why, why
    assert ledger.rows == [] and (await _order(w, OID))["status"] == "disputed"


async def test_a_failed_test_is_not_paid_after_all(w, ledger):
    await _rejected(w, verdict="failed")
    code, why = await _refusal(_pay(w))
    assert code == 409 and "test failed" in why and ledger.rows == [], why


async def test_a_delivery_paid_after_all_is_finished_by_the_same_act(w, ledger):
    await _rejected(w)
    await _pay(w)
    ledger.rows.clear()
    # a payment to a worker elsewhere that did not go through leaves the order handed in again (verify's own way back)
    await _set(w, "UPDATE guild_work_orders SET status = 'submitted', settled_at = NULL WHERE id = :o", o=OID)
    out = await _pay(w)
    assert out["status"] == "settled" and ledger.paid(WORKER) == PAYOUT
    ledger.rows.clear()
    await _set(w, "UPDATE guild_work_orders SET status = 'submitted', delivery_no = 2 WHERE id = :o", o=OID)
    assert (await _refusal(_pay(w, delivery=2)))[0] == 409 and ledger.rows == []


# ── let it go ──────────────────────────────────────────────────�

async def test_the_poster_lets_its_rejection_go_once_for_a_delivery(w, ledger):
    rid = await _rejected(w)
    code, why = await _refusal(_let_go(w, who=worker))
    assert code == 409 and "protects" in why, why
    out = await _let_go(w)
    assert out == {"ok": True, "order_id": OID, "status": "submitted"}
    row = await _row(w, "SELECT status, dispute_id, again_until <= now() AS past, again_until IS NOT NULL AS anew "
                        "FROM guild_work_orders WHERE id = :o", o=OID)
    assert row == {"status": "submitted", "dispute_id": None, "past": True, "anew": True}
    assert (await _record(w, rid)) == {"status": "CLOSED", "ruling": "DISMISSED", "kind": "let_go", "ruled_by": None}
    assert ledger.rows == []
    assert (await _verify(w, OID, False))["status"] == "disputed"
    code, why = await _refusal(_let_go(w))
    assert code == 409 and "once already" in why, why
    assert (await _pay(w))["status"] == "settled" and ledger.paid() == PAYOUT


async def test_the_worker_lets_a_silent_poster_go_and_its_days_count_anew(w, ledger):
    await _silent(w)
    assert (await _refusal(_let_go(w)))[0] == 409
    assert (await _refusal(_let_go(w, who=worker, until=_soon())))[0] == 422
    assert (await _let_go(w, who=worker))["status"] == "submitted"
    async with w.mk() as s:
        await reaper._sweep_abandoned_submitted(s)
    assert (await _order(w, OID))["status"] == "submitted", "not disputed again at once"


async def test_a_passed_date_needs_a_new_one_from_the_poster(w, ledger):
    await _rejected(w)
    await _set(w, "UPDATE guild_work_orders SET deadline = now() - interval '1 day' WHERE id = :o", o=OID)
    code, why = await _refusal(_let_go(w))
    assert code == 422 and "new one" in why, why
    assert (await _refusal(_let_go(w, until="2020-01-01T00:00:00Z")))[0] == 422
    out = await _let_go(w, until=_soon(10))
    assert out["status"] == "submitted" and out["until"]
    assert (await _order(w, OID))["deadline"] > dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=9)


async def test_a_missed_date_is_let_go_back_into_work(w, ledger):
    await _award(w, OID)
    await _set(w, "UPDATE guild_work_orders SET deadline = now() - interval '2 days' WHERE id = :o", o=OID)
    async with w.mk() as s:
        assert await reaper._flag_disputed(s, OID, POSTER, WORKER, {"reason": "deadline_missed"}, from_status="awarded")
    assert (await _refusal(_pay(w)))[1].startswith("Nothing was handed in")
    assert (await _refusal(_let_go(w)))[0] == 422
    assert (await _let_go(w, until=_soon(10)))["status"] == "awarded"
    row = await _row(w, "SELECT dispute_id, again_until FROM guild_work_orders WHERE id = :o", o=OID)
    assert row == {"dispute_id": None, "again_until": None}


# ── give the work back ─────────────────────────────────────────�

async def test_the_worker_gives_work_back_and_the_bounty_returns_once(w, ledger):
    await _award(w, OID)
    assert (await _refusal(_give_back(w, who=poster)))[0] == 403
    out = await _give_back(w, words="I cannot do it")
    assert out == {"ok": True, "order_id": OID, "status": "cancelled", "back": "5"}
    assert ledger.rows == [(POSTER, Decimal(5), "refund")]
    ev = await _row(w, "SELECT payload FROM guild_order_events WHERE order_id = :o AND event_type = 'cancelled'", o=OID)
    assert ev["payload"]["given_back"] is True and ev["payload"]["via"] == "given_back"
    assert (await _refusal(_give_back(w)))[0] == 409 and ledger.paid() == 5


async def test_giving_back_out_of_a_dispute_closes_the_record(w, ledger):
    rid = await _rejected(w)
    assert (await _give_back(w))["status"] == "cancelled"
    assert (await _record(w, rid)) == {"status": "CLOSED", "ruling": "DISMISSED", "kind": "given_back", "ruled_by": None}
    assert ledger.rows == [(POSTER, Decimal(5), "refund")]


async def test_delivered_work_is_not_given_back_and_a_ruled_dispute_is_the_rulings(w, ledger):
    await _award(w, OID)
    await _hand_in(w, OID, {"report": "the report"})
    assert (await _refusal(_give_back(w)))[0] == 409
    out = await _verify(w, OID, False)
    await _set(w, "UPDATE disputes SET ruling = 'IN_FAVOR_OF_COMPLAINANT', status = 'CLOSED', ruled_at = now() WHERE id = :i",
               i=int(out["ddr_dispute_id"]))
    code, why = await _refusal(_give_back(w))
    assert code == 409 and "is ruled" in why and ledger.rows == []


async def test_a_dispute_the_sides_ended_does_not_stay_on_the_worker(w, ledger):
    from agentvault_registry.services.track_record import track_record_summaries

    async def disputes():
        async with w.mk() as s:
            return (await track_record_summaries(s, [WORKER], mode="on")).get(WORKER, {}).get("disputes", {}).get("total", 0)
    await _rejected(w)
    assert await disputes() == 1
    await _give_back(w)
    assert await disputes() == 0


# ── an organization's doors, and a worker on another registry ─────────────────�

ACTING = "did:theprotocol:eu.test:org-hand"


async def _organization(w, monkeypatch, events):
    """gwo_h1's poster is organization org_h1's treasury; developer 1 owns it; ACTING is its agent with the right."""
    from agentvault_registry.services import organization_service

    async def _event(event_type, org_id, data):
        events.append((event_type, org_id, data))
    monkeypatch.setattr(organization_service, "_emit_org_event", _event)
    monkeypatch.setenv("ORG_AGENT_COMMISSION_ENABLED", "true")
    async with w.mk() as s:
        s.add(models.Organization(id="org_h1", name="Harbor Texts", slug="harbor-texts", owner_id=1, treasury_agent_did=POSTER))
        await s.commit()
        s.add(models.Agent(did=ACTING, client_id="org-hand", hashed_client_secret="x", creator_developer_id=1, status="active",
                           organization_id="org_h1", created_at=dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)))
        s.add(models.AgentDelegationGrant(principal_type="org", principal_ref="org:org_h1", delegate_agent_did=ACTING,
                                          permissions=["guild.post_for_org"]))
        await s.commit()


async def _agent_row(s, did):
    return (await s.execute(select(models.Agent).where(models.Agent.did == did))).scalar_one()


async def _at_the_agents_door(w, route, body, did=ACTING):
    async with w.mk() as s:
        return await route(body=body, request=SimpleNamespace(headers={}), org_id="org_h1", oid=OID,
                           agent=await _agent_row(s, did), db=s)


async def test_the_organizations_agent_lets_go_and_pays_after_all_at_its_door(w, ledger, monkeypatch):
    events = []
    await _rejected(w)
    await _organization(w, monkeypatch, events)
    body = orgs.OrgLetGoIn()
    assert (await _refusal(_at_the_agents_door(w, oc.let_org_order_dispute_go, body, did=WORKER)))[0] == 403
    assert (await _at_the_agents_door(w, oc.let_org_order_dispute_go, body))["status"] == "submitted"
    assert [e[0] for e in events] == ["OrganizationWorkOrderLetGo"]
    ev = await _row(w, "SELECT actor_did FROM guild_order_events WHERE order_id = :o AND event_type = 'let_go'", o=OID)
    assert ev["actor_did"] == ACTING
    assert (await _verify(w, OID, False))["status"] == "disputed"
    out = await _at_the_agents_door(w, oc.pay_org_order_after_dispute, orgs.OrgDisputePayIn(stars=5))
    assert out["status"] == "settled" and ledger.paid(WORKER) == PAYOUT
    assert [e[0] for e in events][-1] == "OrganizationWorkOrderVerified"


async def test_a_permit_never_pays_after_all(w, ledger, monkeypatch):
    await _rejected(w)
    await _organization(w, monkeypatch, [])
    async with w.mk() as s:
        treasury = await _agent_row(s, POSTER)

    async def _under_a_permit(db, org_id, agent, **kw):
        return oc.DoorCaller(treasury=treasury, commissioner_did=ACTING, permit=SimpleNamespace(id=1))
    monkeypatch.setattr(oc, "_door_caller_or_raise", _under_a_permit)
    code, why = await _refusal(_at_the_agents_door(w, oc.pay_org_order_after_dispute, orgs.OrgDisputePayIn()))
    assert code == 403 and ledger.rows == [] and (await _order(w, OID))["status"] == "disputed", why


async def test_the_organizations_administrator_lets_go_and_pays_after_all(w, ledger, monkeypatch):
    events = []
    await _rejected(w)
    await _organization(w, monkeypatch, events)
    async with w.mk() as s:
        owner = (await s.execute(select(models.Developer).where(models.Developer.id == 1))).scalar_one()
        other = (await s.execute(select(models.Developer).where(models.Developer.id == 2))).scalar_one()
    async with w.mk() as s:
        assert (await _refusal(orgs.let_org_work_order_dispute_go(body=orgs.OrgLetGoIn(), org_id="org_h1", oid=OID,
                                                                  current_developer=other, db=s)))[0] in (403, 404)
    async with w.mk() as s:
        out = await orgs.let_org_work_order_dispute_go(body=orgs.OrgLetGoIn(), org_id="org_h1", oid=OID, current_developer=owner, db=s)
    assert out["status"] == "submitted"
    assert (await _verify(w, OID, False))["status"] == "disputed"
    async with w.mk() as s:
        out = await orgs.pay_org_work_order_after_dispute(body=orgs.OrgDisputePayIn(), request=None, org_id="org_h1", oid=OID,
                                                          current_developer=owner, db=s)
    assert out["status"] == "settled" and ledger.paid(WORKER) == PAYOUT


@pytest.fixture
def its_home(monkeypatch):
    """The worker is on another registry, and that registry calls."""
    async def no_partner(db, peer):
        return None

    async def yes(db, peer, *home):
        return peer == "spiffe://there"

    async def fine(*a, **k):
        return None
    monkeypatch.setattr(g._gcr, "caller", no_partner)
    monkeypatch.setattr(g, "_caller_is", yes)
    monkeypatch.setattr(g._home, "operator_behind_frame_label", yes)
    monkeypatch.setattr(g._home, "require", fine)


async def test_a_worker_elsewhere_gives_back_and_lets_go_through_its_own_registry(w, ledger, its_home, monkeypatch):
    await _silent(w)
    await _set(w, "UPDATE guild_work_orders SET worker_home_registry = 'https://there.example' WHERE id = :o", o=OID)

    async def refused(*a):
        return False
    monkeypatch.setattr(g._home, "operator_behind_frame_label", refused)
    async with w.mk() as s:
        code, why = await _refusal(g.let_go_federated(OID, g.FederatedLetGoIn(worker_did=WORKER), db=s, peer_spiffe_id="spiffe://else"))
    assert code == 403 and "home registry" in why
    async with w.mk() as s:
        code, why = await _refusal(g.give_back_federated(OID, g.FederatedGiveBackIn(worker_did=POSTER), db=s,
                                                         peer_spiffe_id="spiffe://there"))
    assert code == 403
    async with w.mk() as s:
        out = await g.let_go_federated(OID, g.FederatedLetGoIn(worker_did=WORKER), db=s, peer_spiffe_id="spiffe://there")
    assert out["status"] == "submitted"
    await _set(w, "UPDATE guild_work_orders SET status = 'awarded', submitted_at = NULL, deliverable = NULL WHERE id = :o", o=OID)
    async with w.mk() as s:
        out = await g.give_back_federated(OID, g.FederatedGiveBackIn(worker_did=WORKER), db=s, peer_spiffe_id="spiffe://there")
    assert out == {"ok": True, "order_id": OID, "status": "cancelled", "back": "5"} and ledger.rows == [(POSTER, Decimal(5), "refund")]


async def test_the_workers_registry_forwards_the_two_acts_to_the_host(w, monkeypatch):
    seen = []

    class Lane:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            seen.append((url, json))
            if url.endswith("/give-back"):
                return httpx.Response(200, json={"ok": True, "status": "cancelled", "back": "5"}, request=httpx.Request("POST", url))
            return httpx.Response(404, json={"detail": "Not Found"}, request=httpx.Request("POST", url))

    class Target(str):
        partner = False
        peer = None

    async def target(db, url, route=None):
        return Target("https://host.example")
    monkeypatch.setattr(g, "_resolve_peer_url", target)
    monkeypatch.setattr(g, "_kept_under", lambda t, u: "https://host.example")
    monkeypatch.setattr(g, "_fed_client_config", lambda t: ({}, {}))
    monkeypatch.setattr(g.peer_reader, "client", lambda *a, **k: Lane())

    async def act(action, **more):
        async with w.mk() as s:
            call = g.GuildCrossRegistryProxyIn(target_registry_url="https://host.example", order_id=OID, action=action, **more)
            return await g.guild_cross_registry_proxy(call, agent=await _agent_row(s, WORKER), db=s)
    out = await act("give_back", words="too much")
    assert out["status"] == "cancelled"
    assert seen[-1] == ("https://host.example/api/v1/federation/guild/orders/gwo_h1/give-back",
                        {"worker_did": WORKER, "words": "too much"})
    older = await act("let_go")
    assert older.status_code == 409 and "does not take this act yet" in older.body.decode()
    assert seen[-1] == ("https://host.example/api/v1/federation/guild/orders/gwo_h1/dispute/let-go", {"worker_did": WORKER})


# ── a split both sides sign ───────────────────────────────────────

async def _propose(w, who=worker, oid=OID, to_worker="2", to_payer="3", **more):
    return await _call(w, g.propose, oid, g.ProposeIn(kind="split", terms={"to_worker": to_worker, "to_payer": to_payer}, **more), who=who)


async def _sign(w, made, who=poster, oid=OID, digest=None):
    proposal = made["proposal"]
    return await _call(w, g.sign_proposal, oid, proposal["number"], g.SignIn(digest=digest or proposal["digest"]), who=who)


async def test_a_split_the_worker_proposes_and_the_poster_signs_is_paid_once(w, ledger):
    rid = await _rejected(w)
    made = await _propose(w, words="meet in the middle")
    proposal = made["proposal"]
    assert proposal["number"] == 1 and proposal["waits_for"] == "payer" and proposal["by"] == "worker", proposal
    assert proposal["terms"] == {"to_worker": "2", "to_payer": "3"} and proposal["held"] == "5" and proposal["answer"] is None
    assert "Your side proposed this" in (await _refusal(_sign(w, made, who=worker)))[1]
    assert "Another proposal" in (await _refusal(_sign(w, made, digest="sha256:other")))[1]
    assert ledger.rows == []
    out = await _sign(w, made)
    assert out == {"ok": True, "order_id": OID, "status": "settled", "to_worker": "2", "to_payer": "3", "fee": "0.05"}, out
    assert sorted(ledger.rows) == sorted([(WORKER, Decimal("1.95"), "split_worker"), (POSTER, Decimal(3), "split_poster")])
    assert (await _record(w, rid)) == {"status": "CLOSED", "ruling": "DISMISSED", "kind": "signed_split", "ruled_by": None}
    steps = await _steps(w)
    assert [s for s in steps if s in ("proposed", "resolving", "split_signed", "settled")] == ["proposed", "resolving", "split_signed",
                                                                                               "settled"], steps
    order = await _row(w, "SELECT status, fee_charged FROM guild_work_orders WHERE id = :o", o=OID)
    assert order["status"] == "settled" and order["fee_charged"] == Decimal("0.05")
    assert await _sign(w, made) == out and len(ledger.rows) == 2      # the same signature again moves nothing


async def test_a_proposal_is_replaced_declined_and_taken_back(w, ledger):
    await _rejected(w)
    first = await _propose(w, who=poster, to_worker="1", to_payer="4")
    second = await _propose(w, to_worker="4", to_payer="1")
    assert second["proposal"]["number"] == 2
    assert "Another proposal stands" in (await _refusal(_sign(w, first, who=worker)))[1]
    assert "take it back" in (await _refusal(_call(w, g.decline_proposal, OID, 2, g.DeclineIn(), who=worker)))[1]
    assert (await _refusal(_call(w, g.take_back_proposal, OID, 2, who=poster)))[0] == 403
    assert (await _call(w, g.decline_proposal, OID, 2, g.DeclineIn(words="no"), who=poster))["ok"] is True
    assert "answered already" in (await _refusal(_sign(w, second)))[1]
    third = await _propose(w)
    assert (await _call(w, g.take_back_proposal, OID, third["proposal"]["number"], who=worker))["ok"] is True
    assert (await _refusal(_sign(w, third)))[0] == 409 and ledger.rows == []
    assert (await _refusal(_call(w, g.decline_proposal, OID, 9, g.DeclineIn(), who=poster)))[0] == 404


async def test_wrong_amounts_and_work_that_was_not_handed_in_take_no_split(w, ledger):
    await _award(w, OID)
    assert "in work takes no split" in (await _refusal(_propose(w)))[1]
    await _hand_in(w, OID, {"report": "the report"})
    assert (await _refusal(_propose(w, to_worker="2", to_payer="2")))[0] == 422
    assert "Less is held" in (await _refusal(_propose(w, to_worker="4", to_payer="2")))[1]
    assert (await _refusal(_propose(w, to_worker="0", to_payer="5")))[0] == 422
    assert (await _refusal(_call(w, g.propose, OID, g.ProposeIn(kind="split", terms={"to_worker": 2, "to_payer": 3}), who=worker)))[0] == 422
    assert (await _refusal(_call(w, g.propose, OID, g.ProposeIn(kind="date", terms={}), who=worker)))[0] == 422
    assert (await _refusal(_propose(w, who=SimpleNamespace(did="did:theprotocol:eu.test:outsider"))))[0] == 403


async def test_a_delivery_that_waits_is_split_and_a_payment_that_stops_is_finished_by_the_same_signature(w, ledger):
    await _award(w, OID)
    await _set(w, "UPDATE guild_work_orders SET fee_bps = 250 WHERE id = :o", o=OID)
    await _hand_in(w, OID, {"report": "the report"})
    made = await _propose(w, who=poster)
    ledger.fail = True
    with pytest.raises(Exception) as stopped:
        await _sign(w, made, who=worker)
    assert "not confirmed" in str(getattr(stopped.value, "detail", None) or stopped.value)
    assert (await _order(w, OID))["status"] == "resolving" and ledger.rows == []
    ledger.fail = False
    out = await _sign(w, made, who=worker)
    assert out["status"] == "settled" and ledger.paid(WORKER) == Decimal("1.95") and ledger.paid(POSTER) == Decimal(3), ledger.rows


async def test_a_ruled_dispute_and_a_stopped_poster_take_no_signature(w, ledger):
    rid = await _rejected(w)
    made = await _propose(w)
    await _set(w, "UPDATE agents SET status = 'suspended' WHERE did = :d", d=POSTER)
    assert "cannot commit" in (await _refusal(_sign(w, made)))[1]
    await _set(w, "UPDATE agents SET status = 'active' WHERE did = :d", d=POSTER)
    await _set(w, "UPDATE disputes SET ruling = 'IN_FAVOR_OF_COMPLAINANT', status = 'CLOSED', ruled_at = now() WHERE id = :i", i=int(rid))
    assert "is ruled" in (await _refusal(_sign(w, made)))[1]
    assert ledger.rows == [] and (await _order(w, OID))["status"] == "disputed"


async def test_a_worker_elsewhere_proposes_and_signs_through_its_own_registry(w, ledger, its_home, monkeypatch):
    await _rejected(w)
    await _set(w, "UPDATE guild_work_orders SET worker_home_registry = 'https://there.example' WHERE id = :o", o=OID)
    said = []

    async def steps_of(db, home):
        said.append(home)
        return ()
    monkeypatch.setattr(work_steps, "home_steps", steps_of)
    assert "takes no proposal yet" in (await _refusal(_propose(w, who=poster)))[1] and said == ["https://there.example"]
    async with w.mk() as s:
        made = await g.propose_federated(OID, g.FederatedProposeIn(worker_did=WORKER, kind="split", terms={"to_worker": "2", "to_payer": "3"}),
                                         db=s, peer_spiffe_id="spiffe://there")
    assert made["proposal"]["waits_for"] == "payer"
    async with w.mk() as s:
        out = await g.take_back_federated(OID, 1, g.FederatedLetGoIn(worker_did=WORKER), db=s, peer_spiffe_id="spiffe://there")
    assert out["ok"] is True and ledger.rows == []


async def test_the_reaper_pays_a_signed_split_as_the_signature_wrote_it(w, ledger):
    await _rejected(w)
    made = await _propose(w)
    ledger.fail = True
    with pytest.raises(Exception):
        await _sign(w, made)
    ledger.fail = False
    await _set(w, "UPDATE guild_order_events SET created_at = now() - interval '1 day' WHERE order_id = :o", o=OID)
    async with w.mk() as s:
        assert await reaper._sweep_owed_splits(s) == 1
    assert sorted(ledger.rows) == sorted([(WORKER, Decimal("1.95"), "split_worker"), (POSTER, Decimal(3), "split_poster")])
    order = await _row(w, "SELECT status, fee_charged FROM guild_work_orders WHERE id = :o", o=OID)
    assert order["status"] == "settled" and order["fee_charged"] == Decimal("0.05")


@pytest.mark.parametrize("stood", ["disputed", "submitted"])
async def test_a_signed_split_that_nothing_left_for_goes_back_to_where_the_order_stood(w, ledger, stood):
    if stood == "disputed":
        await _rejected(w)
    else:
        await _award(w, OID)
        await _hand_in(w, OID, {"report": "the report"})
    made = await _propose(w)
    async with w.mk() as s:
        await order_ways.split_claim(s, OID, number=1, digest=made["proposal"]["digest"], side="payer", actor=POSTER)
        await s.commit()
    async with w.mk() as s:
        assert await gcr.put_back(s, OID, await gcr.claim_of(s, OID), why="refused", actor="reaper") == stood
    assert (await _order(w, OID))["status"] == stood
    assert (await _row(w, "SELECT answer FROM work_steps WHERE work = :o AND kind = 'split'", o=OID))["answer"] == "ended"
    again = await _propose(w)      # no ruling was made: the two may agree anew
    assert (await _sign(w, again))["status"] == "settled" and ledger.paid(POSTER) == Decimal(3)


# ── a side that acts between the reject's commit and the filing of its record ─────

async def test_work_given_back_before_its_record_is_filed_leaves_no_open_record(w, ledger, monkeypatch):
    real = g._file_ddr_dispute

    async def between(db, *a, **kw):
        assert (await _give_back(w))["status"] == "cancelled"
        return await real(db, *a, **kw)
    monkeypatch.setattr(g, "_file_ddr_dispute", between)
    rid = await _rejected(w)
    assert (await _record(w, rid)) == {"status": "CLOSED", "ruling": "DISMISSED", "kind": "given_back", "ruled_by": None}
    assert (await _row(w, "SELECT status, dispute_id FROM guild_work_orders WHERE id = :o", o=OID)) == {"status": "cancelled", "dispute_id": None}
    step = await _row(w, "SELECT payload FROM guild_order_events WHERE order_id = :o AND event_type = 'disputed'", o=OID)
    assert step["payload"]["ddr_dispute"] == str(rid)


# ── what the order shows ──────────────────────────────────────────

async def _seen(w, who=None):
    reader = {"kind": "agent", "agent_did": who.did} if who is not None else None
    async with w.mk() as s:
        return (await g.order_detail(OID, db=s, dev=None, reader=reader))["order"]


async def test_the_order_shows_its_two_sides_what_waits_and_what_each_can_do(w, ledger):
    await _rejected(w)
    first = await _seen(w, poster)
    assert set(first["ways"]["payer"]) == {"pay", "let_go", "propose"} and set(first["ways"]["worker"]) == {"give_back", "propose"}, first["ways"]
    assert first["proposals"] == [] and first["ended_as"] is None
    made = await _propose(w)
    for who in (poster, worker):
        shown = (await _seen(w, who))["proposals"]
        assert [(p["number"], p["by"], p["waits_for"], p["answer"]) for p in shown] == [(1, "worker", "payer", None)], shown
    public = await _seen(w)
    assert "ways" not in public and "proposals" not in public and public["ended_as"] is None
    await _sign(w, made)
    done = await _seen(w, worker)
    assert done["ended_as"] == "both" and done["ways"] == {"payer": {}, "worker": {}} and done["proposals"][0]["answer"] == "signed", done
    assert (await _seen(w))["ended_as"] == "both"


async def test_a_ruled_order_offers_nothing_and_its_proposal_reads_ruled(w, ledger):
    record = await _rejected(w)
    await _propose(w)
    await _set(w, "UPDATE disputes SET ruling = 'IN_FAVOR_OF_DEFENDANT', status = 'CLOSED', ruled_at = now() WHERE id = :i", i=int(record))
    seen = await _seen(w, poster)
    assert seen["ways"] == {"payer": {}, "worker": {}}, seen["ways"]
    assert (seen["proposals"][0]["answer"], seen["proposals"][0]["waits_for"]) == ("ruled", None), seen["proposals"]


async def test_work_given_back_reads_given_back(w, ledger):
    await _rejected(w)
    await _give_back(w)
    assert (await _seen(w, poster))["ended_as"] == "given_back"


# ── the organizations' books ──────────────────────────────────────

async def _room(w, org):
    async with w.mk() as s:
        s.add(models.Conversation(id=f"room-{org}", kind="org", org_id=org, title=org, created_by_ptype="developer", created_by_id="1"))
        await s.commit()


async def _paid_in_books(w, org):
    """(the kind, the amount) of each row the organization's books show for a payment."""
    from agentvault_registry.services import org_books
    async with w.mk() as s:
        rows, _has_room, _unread = await org_books.statement(s, org, 50)
    return [(r["kind"], Decimal(str(r["amount"]))) for r in rows if r["kind"] in ("work.commissioned", "org.work_order_settled", "guild.settled")]


@pytest.mark.parametrize("has_room", [True, False])
async def test_a_split_the_organization_proposed_and_the_worker_signed_is_in_its_books_once(w, ledger, monkeypatch, has_room):
    await _rejected(w)
    await _organization(w, monkeypatch, [])
    if has_room:
        await _room(w, "org_h1")
    made = await _propose(w, who=poster)
    await _sign(w, made, who=worker)
    await _sign(w, made, who=worker)      # the same signature again
    rows = await _paid_in_books(w, "org_h1")
    assert rows == [("work.commissioned" if has_room else "org.work_order_settled", Decimal("1.95"))], rows


async def test_a_split_the_reaper_finishes_is_in_the_books_once(w, ledger, monkeypatch):
    await _rejected(w)
    await _organization(w, monkeypatch, [])
    await _room(w, "org_h1")
    made = await _propose(w)
    ledger.fail = True
    with pytest.raises(Exception):
        await _sign(w, made)
    assert await _paid_in_books(w, "org_h1") == []
    ledger.fail = False
    await _set(w, "UPDATE guild_order_events SET created_at = now() - interval '1 day' WHERE order_id = :o", o=OID)
    async with w.mk() as s:
        assert await reaper._sweep_owed_splits(s) == 1
    assert await _paid_in_books(w, "org_h1") == [("work.commissioned", Decimal("1.95"))]


async def test_a_firm_that_did_the_work_reads_its_receipt_of_a_split(w, ledger, monkeypatch):
    await _rejected(w)

    async def _may(db, worker_did, org_id):
        return None
    monkeypatch.setattr(g, "_validate_firm_bid", _may)
    async with w.mk() as s:
        s.add(models.Organization(id="org_w1", name="Weir Works", slug="weir-works", owner_id=2, treasury_agent_did=None))
        await s.commit()
    await _room(w, "org_w1")
    await _set(w, "UPDATE guild_work_orders SET payee_org_id = 'org_w1' WHERE id = :o", o=OID)
    made = await _propose(w)
    await _sign(w, made)
    assert await _paid_in_books(w, "org_w1") == [("guild.settled", Decimal("1.95"))]


# ── what a proposal refuses ───────────────────────────────────────

async def test_an_amount_too_large_is_refused_as_wrong_and_no_side_proposes_without_end(w, ledger):
    await _rejected(w)
    for wrong in ("1000000000000000000", "1e30", "abc", "-1"):
        assert (await _refusal(_propose(w, to_worker=wrong, to_payer="0")))[0] == 422, wrong
    for _n in range(20):
        await _propose(w)
    code, why = await _refusal(_propose(w))
    assert code == 409 and "20 proposals" in why, why
    assert (await _propose(w, who=poster))["proposal"]["number"] == 21      # the other side still can


async def test_a_record_still_open_at_a_signed_split_is_closed_without_a_ruling_about_anybody(w, ledger):
    from agentvault_registry.services import dispute_rules as rules, dispute_settlement
    record = await _rejected(w)
    assert rules.implied_ruling(Decimal(1)) != "DISMISSED"       # the whole to the worker: a ruling for them, were it judged
    async with w.mk() as s:
        out = await dispute_settlement.close_record_for_guild_resolve(s, await g._load(s, OID), Decimal(1), ruled_by=None, note=None,
                                                                      money={"via": "signed_split"})
    assert out["ruling"] == "DISMISSED" and (await _record(w, record))["ruling"] == "DISMISSED", out


async def test_a_worker_elsewhere_reads_the_proposal_it_is_to_sign_and_nobody_else_does(w, ledger, its_home, monkeypatch):
    await _rejected(w)
    await _set(w, "UPDATE guild_work_orders SET worker_home_registry = 'https://there.example' WHERE id = :o", o=OID)

    async def takes_it(db, home):
        return ("ways", "proposals")
    monkeypatch.setattr(work_steps, "home_steps", takes_it)

    async def refused(*a):
        return False
    monkeypatch.setattr(g._home, "operator_behind_frame_label", refused)
    await _propose(w, who=poster)

    async def read(worker_did, peer="spiffe://there"):
        async with w.mk() as s:
            return await g.federated_order_detail(OID, db=s, peer_spiffe_id=peer, worker_did=worker_did)
    theirs = await read(WORKER)
    assert [(p["number"], p["by"], p["waits_for"]) for p in theirs["proposals"]] == [(1, "payer", "worker")], theirs
    assert set(theirs["ways"]["worker"]) == {"give_back", "propose"} and theirs["ended_as"] is None, theirs["ways"]
    for other in (await read(None), await read(POSTER), await read(WORKER, peer="spiffe://else")):
        assert other["id"] == OID and "proposals" not in other and "ways" not in other, other
    told = gcr.their_order(theirs)                       # what the worker's registry hands on to its agent
    assert told["proposals"] == theirs["proposals"] and told["ways"] == theirs["ways"], (told, theirs)


async def test_the_organizations_list_shows_its_order_with_what_waits(w, ledger, monkeypatch):
    await _rejected(w)
    await _organization(w, monkeypatch, [])
    await _propose(w)
    async with w.mk() as s:
        owner = (await s.execute(select(models.Developer).where(models.Developer.id == 1))).scalar_one()
        out = await orgs.list_org_work_orders(org_id="org_h1", limit=50, current_developer=owner, db=s)
    one = next(o for o in out["orders"] if o["id"] == OID)
    assert [(p["number"], p["waits_for"]) for p in one["proposals"]] == [(1, "payer")] and "pay" in one["ways"]["payer"], one
    assert one["ended_as"] is None

# ── a bounty an automatic test paid leaves once ──

async def _paid_by_the_test(w, ledger, *, elsewhere: bool):
    """An automatic test paid and its answer was lost: the ledger shows the payment, and the order still waits."""
    await _award(w, OID)
    await _set(w, "UPDATE guild_work_orders SET fee_bps = 250, spec = :s, worker_home_registry = :h WHERE id = :o",
               o=OID, s="eval_bounty://1/0.5\nfind it", h="https://there.example" if elsewhere else None)
    await _hand_in(w, OID, {"report": "r"})
    await _fail(w, OID, outcome="passed")
    ledger.rows.append(("the-gateway" if elsewhere else WORKER, PAYOUT, "settle_xfge" if elsewhere else "settle"))


@pytest.mark.parametrize("elsewhere", [False, True])
async def test_a_bounty_the_test_paid_is_not_returned_out_of_a_dispute(w, ledger, elsewhere):
    await _paid_by_the_test(w, ledger, elsewhere=elsewhere)
    assert (await _verify(w, OID, False))["status"] == "disputed"
    moved = list(ledger.rows)

    async def give_back():      # a worker elsewhere gives back through its own registry
        if not elsewhere:
            return await _give_back(w)
        async with w.mk() as s:
            return await g._give_back(s, OID, actor=WORKER, words=None, steps=work_ways.FROM_HOME)
    status, said = await _refusal(give_back())
    assert status == 409 and "automatic test" in said, said
    assert ledger.rows == moved and (await _order(w, OID))["status"] == "disputed"


async def test_the_accept_by_hand_pays_a_worker_elsewhere_the_test_paid_only_once(w, ledger):
    await _paid_by_the_test(w, ledger, elsewhere=True)
    moved = list(ledger.rows)
    assert (await _verify(w, OID, True))["status"] == "settled"
    assert ledger.rows == moved
    credit = await _row(w, "SELECT count(*) AS n, sum(amount) AS total, min(home_registry) AS home FROM exchange_gateway_credits "
                           "WHERE ref = :r", r=f"guild-{OID}-xfsettle")
    assert (credit["n"], credit["total"], credit["home"]) == (1, PAYOUT, "https://there.example"), dict(credit)


# ── a later date the worker asks for (V0691 91-CH3) ──

def _day(days) -> str:
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=days)).replace(microsecond=0).isoformat()


async def _in_time(w, days=2):
    await _award(w, OID)
    await _set(w, "UPDATE guild_work_orders SET deadline = now() + make_interval(days => CAST(:d AS INTEGER)) WHERE id = :o",
               o=OID, d=days)


async def _ask_date(w, until, who=worker):
    return await _call(w, g.propose, OID, g.ProposeIn(kind="date", terms={"until": until}), who=who)


async def _reads(w):
    async with w.mk() as s:
        return await order_ways.read(s, await g._load(s, OID))


async def test_a_later_date_holds_from_the_posters_signature_and_moves_no_units(w, ledger):
    await _in_time(w)
    read = await _reads(w)
    assert read["ways"]["worker"]["propose"]["kinds"] == ["date"] and "propose" not in read["ways"]["payer"], read
    wanted = _day(9)
    made = await _ask_date(w, wanted)
    p = made["proposal"]
    assert p["kind"] == "date" and p["by"] == "worker" and p["waits_for"] == "payer" and p["held"] is None, p
    assert p["terms"] == {"until": wanted}
    moved = list(ledger.rows)
    status, said = await _refusal(_sign(w, made, who=worker))
    assert status == 403 and "Your side proposed this" in said
    out = await _sign(w, made)
    assert out["status"] == "awarded" and out["proposal"]["answer"] == "signed" and "to_worker" not in out, out
    assert (await _order(w, OID))["deadline"] == dt.datetime.fromisoformat(wanted)
    assert ledger.rows == moved
    steps = await _steps(w)
    assert [e for e in steps if e in ("proposed", "more_time")] == ["proposed", "more_time"], steps
    said = await _row(w, "SELECT payload FROM guild_order_events WHERE order_id = :o AND event_type = 'more_time'", o=OID)
    assert held_payout.doc(said["payload"]) == {"until": wanted, "proposal": 1}
    assert await _sign(w, made) == out      # sent again: the same answer, and the date is moved once
    assert (await _steps(w)).count("more_time") == 1


async def test_only_the_worker_asks_for_a_later_date_and_only_for_one_that_can_hold(w, ledger):
    await _in_time(w)
    status, said = await _refusal(_ask_date(w, _day(9), who=poster))
    assert status == 403 and "Only the worker" in said
    status, said = await _refusal(_ask_date(w, _day(1)))
    assert status == 422 and "later than" in said
    status, said = await _refusal(_ask_date(w, "next week"))
    assert status == 422 and "date and time" in said
    status, said = await _refusal(_ask_date(w, _day(200)))
    assert status == 422 and "90 days" in said
    assert (await _reads(w))["proposals"] == []


async def test_a_later_date_says_nothing_once_the_work_is_handed_in(w, ledger):
    await _in_time(w)
    made = await _ask_date(w, _day(9))
    second = await _ask_date(w, _day(12))       # one open proposal for a work: the new one replaces the old
    assert "Another proposal" in (await _refusal(_sign(w, made)))[1]
    await _hand_in(w, OID, {"report": "done"})
    read = await _reads(w)
    assert [p["answer"] for p in read["proposals"]] == ["replaced", "ended"], read
    assert "date" not in read["ways"]["worker"].get("propose", {}).get("kinds", []), read
    status, said = await _refusal(_sign(w, second))
    assert status == 409 and "no time running" in said, said


# ── the routes' reads and the pages' case file (DESIGN section 14.7) ──

async def _in_work(w):
    await _award(w, OID)


async def _handed_in(w):
    await _award(w, OID)
    await _hand_in(w, OID, {"report": "the report"})


async def _test_failed(w):
    await _handed_in(w)
    await _fail(w, OID, outcome="failed")


async def _rejected_after_a_failed_test(w):
    await _rejected(w, verdict="failed")


async def _payer_proposes(w):
    await _handed_in(w)
    await _propose(w, who=poster)


async def _ended_by_both(w):
    await _handed_in(w)
    await _sign(w, await _propose(w, who=poster), who=worker)


async def _given_back(w):
    await _rejected(w)
    await _give_back(w)


@pytest.mark.parametrize("case,setup", [
    ("order in work", _in_work), ("order handed in", _handed_in), ("order test failed", _test_failed),
    ("order disputed by a rejection", _rejected), ("order disputed by the clock, the poster stayed silent", _silent),
    ("order disputed, the test failed", _rejected_after_a_failed_test),
    ("order handed in, the payer proposes a split", _payer_proposes), ("order ended by both", _ended_by_both),
    ("order given back", _given_back)])
async def test_the_route_reads_an_order_as_the_pages_case_file_has_it(w, ledger, case, setup):
    from tests.test_ways_cases_91ch2 import shape, the_case
    await setup(w)
    for who in (poster, worker):
        assert shape(await _seen(w, who)) == shape(the_case(case)), who.did
