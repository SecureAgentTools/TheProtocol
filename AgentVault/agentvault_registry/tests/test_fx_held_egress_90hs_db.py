"""90-HS row 4: a route held because a two-phase egress's answer was lost ends by what its own ledger's record says.

The gateway's letter (egress_2pc_unknown, or redelivery_unknown after the keeper's own re-delivery) names the transfer. Arrived:
the delivery is written here with the events the lost answer never wrote, and the letter is closed as delivered; the paying
network's letter then ends as already delivered and writes FxRouteSettled. Nothing moved: a converted route goes back to its
delivery from the paying network's letter and stays open (egress_not_sent) until a delivery ends it with its transfer, an
unconverted one goes back to the refund. Anything else waits. Never a second credit.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import datetime
import inspect
import os
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import event_emitter, models  # noqa: E402
from agentvault_registry.background_tasks import fx_router_keeper as fk  # noqa: E402
from agentvault_registry.routers import federation_sync as fs  # noqa: E402
from agentvault_registry.routers import teg_integration as ti  # noqa: E402
from tests._doubles import BackgroundEmitter, keeper_sessions  # noqa: E402

ROUTER = "did:theprotocol:fx-router-sbxb"
ORIGIN = "did:theprotocol:payer-1"
RECEIVER = "did:theprotocol:payee-1"
TEG = "teg-layer-sbxbetaop"


class Events(BackgroundEmitter):
    """The emitter's double (each call bound against the real signature), with what arrived by type."""

    def of(self, event_type):
        return [e for e in self.received if e["event_type"] == event_type]


@pytest.fixture
async def mk(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(models.Base.metadata.create_all)
        await c.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ux_fx_route_dead_letters_route_id ON fx_route_dead_letters (route_id)"))   # migration 0085
    maker = async_sessionmaker(engine, expire_on_commit=False)
    keeper_sessions(monkeypatch, maker)
    yield maker
    await engine.dispose()


@pytest.fixture
def events(monkeypatch):
    seen = Events()
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: seen)
    monkeypatch.setattr(ti, "_get_local_teg_id", lambda: "teg-layer-sbx-beta")
    monkeypatch.setattr(ti, "_local_frame_currency", lambda: "SBXB")
    return seen


class Ledger:
    """What the ledger's record says, by transfer id; {} is "could not be read". `asked` is every id asked."""

    def __init__(self, monkeypatch, **said):
        self.said, self.asked = said, []

        async def read(transfer_id):
            self.asked.append(transfer_id)
            record = self.said.get(transfer_id.replace("-", "_"), {})
            return {"transfer_id": transfer_id, **record} if record else {}
        monkeypatch.setattr(ti, "ledger_record", read)

    def says(self, transfer_id, outcome, **more):
        self.said[transfer_id.replace("-", "_")] = {"outcome": outcome, **more}


def egress_note(transfer_id, converted=True):
    said = "" if converted is None else (", converted" if converted else ", not converted")
    return (f"the 2PC egress's outcome is not known (transfer_id={transfer_id}, target {TEG}{said}): 2pc leg 400: Partial commit "
            "- manual intervention required")


async def hold(mk, *, transfer_id=None, note=None, phase="egress_2pc_unknown", amount="0.983877", age_min=60, memo=None):
    route, transfer_id = str(uuid.uuid4()), transfer_id or str(uuid.uuid4())
    async with mk() as s:
        await ti._record_fx_dead_letter(
            s, route_id=route, origin_did=ORIGIN, amount=amount, currency="SBXB", parked_at_did=ROUTER, phase=phase,
            receiver_did=RECEIVER, memo=memo, note=note if note is not None else egress_note(transfer_id),
            began=datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=age_min))
    return route, transfer_id


async def letter(mk, route):
    async with mk() as s:
        return (await s.execute(select(models.FxRouteDeadLetter).where(models.FxRouteDeadLetter.route_id == route))).scalar_one()


async def delivery(mk, route):
    async with mk() as s:
        return (await s.execute(text("SELECT tx_id, amount, kind, receiver_did FROM fx_route_deliveries WHERE route_id = :r"),
                                {"r": route})).mappings().first()


async def run_step(mk):
    async with mk() as s:
        return await fk.FxRouterKeeper()._held_egress_step(s)


async def test_an_arrived_transfer_is_written_as_delivered_with_the_events_the_lost_answer_never_wrote(mk, events, monkeypatch):
    route, tid = await hold(mk)
    ledger = Ledger(monkeypatch)
    ledger.says(tid, "arrived", receiver_did=RECEIVER, amount="0.983877", memo=f"fxroute:{route}:egress")
    assert await run_step(mk) == {"arrived": 1, "not_sent": 0, "waiting": 0}

    row = await letter(mk, route)
    assert (row.status, row.resolution_tx, row.last_error) == ("delivered", tid, None) and row.resolved_at is not None
    done = await delivery(mk, route)
    assert (done["tx_id"], done["kind"], done["receiver_did"]) == (tid, "egress", RECEIVER)
    assert Decimal(str(done["amount"])) == Decimal("0.978958"), "the receiver holds the units less the 0.5 % fee"
    moved = events.of("TokensTransferred")
    assert [e["idempotency_key"] for e in moved] == [f"xfer-{tid}"]
    assert moved[0]["data"]["from"] == ROUTER and moved[0]["data"]["to"] == RECEIVER and moved[0]["data"]["amount"] == "0.983877"
    assert moved[0]["data"]["memo"] == f"cross_registry:fxroute:{route}:egress"
    assert [e["idempotency_key"] for e in events.of("CrossRegistryTransferCompleted")] == [f"cross_reg_completed:{tid}"]
    assert [e["idempotency_key"] for e in events.of("TransactionFeeCollected")] == [f"cross_reg_fee:{tid}"]

    again = len(events.received)
    assert await run_step(mk) == {}
    assert len(events.received) == again and ledger.asked == [tid], "an ended letter is not asked about again"


async def test_the_far_keepers_guard_then_finds_the_delivery_and_no_hold(mk, events, monkeypatch):
    route, tid = await hold(mk)
    Ledger(monkeypatch).says(tid, "arrived")
    async with mk() as s:
        assert await ti._fx_route_held_here(s, route) is not None
    await run_step(mk)
    async with mk() as s:
        assert await ti._fx_route_held_here(s, route) is None
        assert (await ti._fx_route_already_delivered(s, route))["tx_id"] == tid


@pytest.mark.parametrize("record", [{"amount": "5"}, {"receiver_did": "did:theprotocol:somebody-else"}])
async def test_a_record_that_names_another_amount_or_receiver_ends_nothing(mk, events, monkeypatch, record):
    route, tid = await hold(mk)
    Ledger(monkeypatch).says(tid, "arrived", **record)
    assert (await run_step(mk))["waiting"] == 1
    assert (await letter(mk, route)).status == "pending" and await delivery(mk, route) is None and not events.received


async def test_nothing_moved_gives_a_converted_route_back_to_its_delivery(mk, events, monkeypatch):
    route, tid = await hold(mk)
    Ledger(monkeypatch).says(tid, "no_record")
    assert (await run_step(mk))["not_sent"] == 1
    row = await letter(mk, route)
    assert (row.status, row.phase, row.retries, row.closed_at) == ("pending", ti.EGRESS_NOT_SENT_PHASE, 0, None) and tid in row.last_error
    assert ti.EGRESS_NOT_SENT_PHASE not in ti.FX_HELD_PHASES
    assert await delivery(mk, route) is None and not events.received
    async with mk() as s:
        assert await ti._fx_route_held_here(s, route) is None, "the far keeper may deliver it again"

    # that delivery's answer is lost too: the same route is held again, with the age of the NEW send
    second = str(uuid.uuid4())
    async with mk() as s:
        await ti._record_fx_dead_letter(s, route_id=route, origin_did=ORIGIN, amount="0.983877", currency="SBXB", parked_at_did=ROUTER,
                                        phase="redelivery_unknown", receiver_did=RECEIVER,
                                        note=f"the re-delivery's outcome is not known ({second}): 2pc leg 500")
    row = await letter(mk, route)
    assert (row.status, row.phase, row.retries, row.closed_by, row.closed_reason) == ("pending", "redelivery_unknown", 0, None, None)
    age = datetime.datetime.now(datetime.timezone.utc) - row.created_at
    assert age < datetime.timedelta(minutes=1), age
    async with mk() as s:
        assert await ti._fx_route_held_here(s, route) is not None


async def test_only_a_record_waiting_for_its_delivery_is_written_again(mk, events):
    route, _ = await hold(mk)
    async with mk() as s:
        await s.execute(text("UPDATE fx_route_dead_letters SET status='closed', closed_by='did:theprotocol:an-admin' WHERE route_id=:r"),
                        {"r": route})
        await s.commit()
    async with mk() as s:
        await ti._record_fx_dead_letter(s, route_id=route, origin_did=ORIGIN, amount="9", currency="SBXB", parked_at_did=ROUTER,
                                        phase="redelivery_unknown", receiver_did=RECEIVER, note="again")
    row = await letter(mk, route)
    assert (row.status, row.phase, row.closed_by) == ("closed", "egress_2pc_unknown", "did:theprotocol:an-admin")


async def test_nothing_moved_returns_an_unconverted_route_to_the_refund(mk, events, monkeypatch):
    tid = str(uuid.uuid4())
    route, _ = await hold(mk, transfer_id=tid, note=egress_note(tid, converted=False))
    Ledger(monkeypatch).says(tid, "nothing")
    assert (await run_step(mk))["not_sent"] == 1
    row = await letter(mk, route)
    assert (row.status, row.phase, row.retries) == ("pending", "pre_conversion", 0) and tid in row.last_error

async def test_a_send_the_ledger_gave_back_pays_the_person_who_swapped(mk, events, monkeypatch):
    """A send the ledger gave back reads "nothing" there (90-HS). Behind a swap the sender of the send is this network's router,
    so the letter goes back to the refund and the person who swapped gets the whole payment, not only the router its units."""
    tid = str(uuid.uuid4())
    route, _ = await hold(mk, transfer_id=tid, note=egress_note(tid, converted=False), amount="0.4975")
    Ledger(monkeypatch).says(tid, "nothing")
    assert (await run_step(mk))["not_sent"] == 1
    legs = []

    async def two_phase(db, **kw):
        legs.append(kw)
        return True, None, "0.5", "tx-refund"

    async def top_up(idem, target_did, amount, reference_id, reason="route_refund_fee"):
        return "tx-fees", False, ""

    async def home(db, did):
        return TEG, "registry-sbxbetaop"

    async def peer(db, rid):
        return None

    monkeypatch.setattr(ti, "_fx_route_1to1_2pc", two_phase)
    monkeypatch.setattr(ti, "_fee_collector_distribute", top_up)
    monkeypatch.setattr(ti, "_resolve_receiver_registry", home)
    monkeypatch.setattr(ti, "_fx_route_find_active_peer", peer)
    monkeypatch.setenv("FX_ROUTER_DID", ROUTER)
    then = datetime.datetime.now(datetime.timezone.utc)
    async with mk() as s:
        s.add(models.Developer(id=1, name="Router", email="r@example.invalid", hashed_password="x", is_verified=True,
                               profile_visibility="public", admin_treasury=False, admin_support=False, admin_enforcement=False,
                               admin_federation=False, admin_platform=False, agents_unlisted_by_default=False, is_suspended=False,
                               provisioning_months_total=0, created_at=then, updated_at=then))
        await s.commit()
        s.add(models.Agent(did=ROUTER, client_id="c-router", hashed_client_secret="x", creator_developer_id=1, status="active",
                           created_at=then, enforcement_status="active", reputation_bond_status="none", mtls_enabled=False,
                           is_canary=False, bears_corner_flare=False, bears_encirclement_flare=False))
        await s.commit()
    async with mk() as s:
        out = await fk.FxRouterKeeper()._process_dead_letters(s, SimpleNamespace(dead_letter_max_retries=8))
    assert out["refunded"] == 1, out
    assert [(leg["sender_did"], leg["receiver_did"], Decimal(leg["amount"])) for leg in legs] == [(ROUTER, ORIGIN, Decimal("0.502513"))], legs
    row = await letter(mk, route)
    assert (row.status, row.resolution_tx) == ("refunded", "tx-refund")


async def test_a_note_from_before_does_not_say_and_nothing_moved_waits(mk, events, monkeypatch):
    tid = str(uuid.uuid4())
    route, _ = await hold(mk, transfer_id=tid, note=egress_note(tid, converted=None))
    Ledger(monkeypatch).says(tid, "no_record")
    assert (await run_step(mk))["waiting"] == 1
    row = await letter(mk, route)
    assert (row.status, row.phase, row.retries) == ("pending", "egress_2pc_unknown", 1) and row.last_error == egress_note(tid, None)


async def test_a_young_leg_with_no_record_is_not_yet_nothing(mk, events, monkeypatch):
    route, tid = await hold(mk, age_min=2)       # the leg may still be accepted until five minutes after it was sent
    Ledger(monkeypatch).says(tid, "no_record")
    assert (await run_step(mk))["waiting"] == 1
    assert (await letter(mk, route)).status == "pending"


@pytest.mark.parametrize("outcome", ["on_its_way", "open"])
async def test_anything_else_waits_and_is_asked_again(mk, events, monkeypatch, outcome):
    route, tid = await hold(mk)
    ledger = Ledger(monkeypatch)
    ledger.says(tid, outcome)
    assert (await run_step(mk))["waiting"] == 1
    await run_step(mk)
    row = await letter(mk, route)
    assert (row.status, row.phase, row.retries) == ("pending", "egress_2pc_unknown", 2) and row.last_error == egress_note(tid)
    assert ledger.asked == [tid, tid] and not events.received


async def test_a_re_delivery_held_with_a_transfer_is_read_and_one_held_with_a_key_is_not(mk, events, monkeypatch):
    tid = str(uuid.uuid4())
    read, _ = await hold(mk, transfer_id=tid, phase="redelivery_unknown", note=f"the re-delivery's outcome is not known ({tid}): 2pc")
    keyed, _ = await hold(mk, phase="redelivery_unknown",
                          note="the re-delivery's outcome is not known (key fxroute:r:egress-local): TEG 500")
    ledger = Ledger(monkeypatch)
    ledger.says(tid, "arrived")

    async def where(db, did):
        return TEG, "sbx-beta"
    monkeypatch.setattr(ti, "_resolve_receiver_registry", where)
    out = await run_step(mk)
    assert (out["arrived"], out["waiting"]) == (1, 1) and ledger.asked == [tid]
    assert (await delivery(mk, read))["kind"] == "recovery" and (await letter(mk, keyed)).status == "pending"
    assert (await letter(mk, keyed)).retries == 1, "counted too, so that it does not stay at the front"
    assert events.of("TokensTransferred")[0]["data"]["memo"] == f"cross_registry:fxroute:{read}:recovery"


async def test_a_ledger_that_does_not_answer_stops_the_pass_and_the_rows_asked_go_last(mk, events, monkeypatch):
    first, a = await hold(mk, age_min=90)
    second, b = await hold(mk, age_min=60)
    ledger = Ledger(monkeypatch)
    assert await run_step(mk) == {"arrived": 0, "not_sent": 0, "waiting": 1}
    assert ledger.asked == [a]
    ledger.says(b, "arrived")
    assert (await run_step(mk))["arrived"] == 1, "the row asked once comes after the one not asked yet"
    assert (await letter(mk, second)).status == "delivered" and (await letter(mk, first)).status == "pending"


async def test_the_cycle_runs_the_step_with_the_float_manager_off(mk, events, monkeypatch):
    route, tid = await hold(mk)
    Ledger(monkeypatch).says(tid, "arrived")
    import contextlib

    @contextlib.asynccontextmanager
    async def ctx():
        async with mk() as s:
            yield s
    monkeypatch.setattr(fk, "get_db_context", ctx)
    monkeypatch.setenv("FX_REMOTE_RECOVERY_MODE", "off")
    keeper = fk.FxRouterKeeper()
    await keeper._cycle_once()
    assert (await letter(mk, route)).status == "delivered" and keeper._stats["held_egress"]["arrived"] == 1


# ── the record that waits for its delivery ───────────────────────────────────────────────────────────

class Redis:
    async def set(self, *a, **k):
        return True

    async def delete(self, *a):
        return 1


class Paying:
    """The paying network: what it lists as parked at this gateway, and what it is told."""

    def __init__(self, monkeypatch, *rows):
        self.rows, self.told = list(rows), []
        paying = self

        class Client:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def get(self, url, params=None):
                return Answer({"rows": paying.rows})

            async def post(self, url, json=None):
                if url.endswith("parked-resolve"):
                    paying.told.append((json["route_id"], json["outcome"], json.get("resolution_tx")))
                return Answer({})

        class Answer:
            status_code = 200

            def __init__(self, body):
                self.body = body

            def json(self):
                return self.body

        class Peer:
            name, base_url = "sbx-alpha", "https://a.invalid"

        async def redis():
            return Redis()

        async def peers(keeper, db):
            return [Peer()]

        async def client(keeper, peer):
            return Client(), "https://a.invalid"
        monkeypatch.setattr("agentvault_registry.background_tasks.leader.get_redis", redis)
        monkeypatch.setattr(fk.FxRouterKeeper, "_origin_peers", peers)
        monkeypatch.setattr(fk.FxRouterKeeper, "_peer_client", client)
        monkeypatch.setenv("FX_REMOTE_RECOVERY_MODE", "on")
        monkeypatch.setenv("FX_ROUTER_DID", ROUTER)


async def router_agent(mk):
    then = datetime.datetime.now(datetime.timezone.utc)
    async with mk() as s:
        s.add(models.Developer(id=1, name="Gate", email="g@example.invalid", hashed_password="x", is_verified=True,
                               profile_visibility="public", admin_treasury=False, admin_support=False, admin_enforcement=False,
                               admin_federation=False, admin_platform=False, agents_unlisted_by_default=False, is_suspended=False,
                               provisioning_months_total=0, created_at=then, updated_at=then))
        await s.flush()
        s.add(models.Agent(did=ROUTER, client_id="c-router", hashed_client_secret="x", creator_developer_id=1, status="active",
                           created_at=then, enforcement_status="active", reputation_bond_status="none", mtls_enabled=False,
                           is_canary=False, bears_corner_flare=False, bears_encirclement_flare=False))
        await s.commit()


async def not_sent(mk, monkeypatch):
    route, tid = await hold(mk)
    Ledger(monkeypatch).says(tid, "no_record")
    assert (await run_step(mk))["not_sent"] == 1
    return route


async def recover(mk):
    async with mk() as s:
        return await fk.FxRouterKeeper()._process_remote_parked(s, None)


async def test_without_a_record_at_the_paying_side_it_stays_open(mk, events, monkeypatch):
    route = await not_sent(mk, monkeypatch)
    await router_agent(mk)
    Paying(monkeypatch)
    for _ in range(10):
        await run_step(mk)
        assert (await recover(mk))["offered"] == 0
    row = await letter(mk, route)
    assert (row.status, row.phase, row.resolution_tx) == ("pending", ti.EGRESS_NOT_SENT_PHASE, None)


async def test_the_delivery_ends_it_with_its_transfer(mk, events, monkeypatch):
    route = await not_sent(mk, monkeypatch)
    await router_agent(mk)
    paying = Paying(monkeypatch, {"route_id": route, "receiver_did": RECEIVER, "amount": "0.983877", "currency": "SBXB",
                                  "origin_did": ORIGIN, "memo": None, "created_at": None})
    tx = str(uuid.uuid4())

    async def deliver(keeper, db, router_agent, router_did, rid, receiver, amount, memo="", origin=""):
        return True, None, "0.978958", tx
    monkeypatch.setattr(fk.FxRouterKeeper, "_deliver_one", deliver)
    assert (await recover(mk))["recovered"] == 1
    row = await letter(mk, route)
    assert (row.status, row.resolution_tx, row.last_error) == ("delivered", tx, None) and row.resolved_at is not None
    assert (await delivery(mk, route))["tx_id"] == tx and paying.told == [(route, "swept", tx)]


async def test_a_delivery_found_later_ends_it_too_and_nothing_is_sent(mk, events, monkeypatch):
    route = await not_sent(mk, monkeypatch)
    await router_agent(mk)
    async with mk() as s:
        await s.execute(text("INSERT INTO fx_route_deliveries (route_id, receiver_did, amount, currency, kind, tx_id, delivered_at) "
                             "VALUES (:r, :rcv, '0.978958', 'SBXB', 'recovery', 'earlier-tx', now())"), {"r": route, "rcv": RECEIVER})
        await s.commit()
    paying = Paying(monkeypatch, {"route_id": route, "receiver_did": RECEIVER, "amount": "0.983877", "currency": "SBXB",
                                  "origin_did": ORIGIN, "memo": None, "created_at": None})

    async def deliver(*a, **k):
        raise AssertionError("an already delivered route is not sent")
    monkeypatch.setattr(fk.FxRouterKeeper, "_deliver_one", deliver)
    assert (await recover(mk))["already_delivered"] == 1
    row = await letter(mk, route)
    assert (row.status, row.resolution_tx) == ("delivered", "earlier-tx") and paying.told == [(route, "delivered", "earlier-tx")]


async def test_a_held_record_is_not_ended_by_that_step(mk, events):
    route, _ = await hold(mk)
    async with mk() as s:
        await fk.FxRouterKeeper()._end_not_sent(s, route, "some-tx")
    assert (await letter(mk, route)).status == "pending"


# ── the paying network's side ───────────────────────────────────────────────────────────────────────

async def parked(mk, note="converted from 1.0 SBXA and not delivered by sandbox-beta; memo ctrref:ctr_1:m1"):
    route = str(uuid.uuid4())
    async with mk() as s:
        await ti._record_fx_dead_letter(s, route_id=route, origin_did=ORIGIN, amount="0.983877", currency="SBXB", parked_at_did=ROUTER,
                                        phase="post_conversion_remote", receiver_did=RECEIVER, note=note,
                                        began=datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1))
        await s.execute(text("UPDATE fx_route_dead_letters SET status='sweeping' WHERE route_id=:r"), {"r": route})
        await s.commit()
    return route


async def resolve(mk, monkeypatch, route, **body):
    async def ok(*a, **k):
        return None
    monkeypatch.setattr(fs, "_fxsh_require_enabled", lambda: None)
    monkeypatch.setattr(fs, "_fxsh_validate_router", ok)
    async with mk() as s:
        return await inspect.unwrap(fs.fx_parked_resolve)(
            body=fs.FxParkedResolveBody(route_id=route, router_did=ROUTER, **body), db=s, spiffe_id="spiffe://frame-b/service/registry")


@pytest.mark.parametrize("outcome", ["delivered", "swept"])
async def test_the_paying_network_writes_the_route_as_settled(mk, events, monkeypatch, outcome):
    route = await parked(mk)
    tx = str(uuid.uuid4())
    assert (await resolve(mk, monkeypatch, route, outcome=outcome, resolution_tx=tx, credited="0.978958"))["resolved"]
    told = events.of("FxRouteSettled")
    assert [e["idempotency_key"] for e in told] == [f"FxRouteSettled:{route}"]
    d = told[0]["data"]
    assert (d["route_id"], d["from"], d["to"], d["gateway"], d["status"]) == (route, ORIGIN, RECEIVER, ROUTER, "settled")
    assert (d["amount_in"], d["source_currency"], d["dest_currency"], d["amount_out"]) == ("1", "SBXB", "SBXB", "0.978958")
    assert d["hops"][0]["tid"] == tx and d["hops"][0]["amount_in"] == "0.983877"
    assert (await letter(mk, route)).status == outcome


async def test_an_older_delivering_frame_and_a_written_over_note_still_settle(mk, events, monkeypatch):
    route = await parked(mk, note="delivery failed: cannot resolve receiver")
    await resolve(mk, monkeypatch, route, outcome="delivered", resolution_tx="t1")
    d = events.of("FxRouteSettled")[0]["data"]
    assert (d["amount_in"], d["amount_out"]) == ("", "0.983877")


@pytest.mark.parametrize("said,written", [("0", "0"), ("0.983877", "0.983877"), ("abc", "0.983877"), ("-1", "0.983877"),
                                          ("2", "0.983877"), ("NaN", "0.983877"), ("Infinity", "0.983877")])
async def test_what_the_other_network_says_was_credited_is_a_number_within_the_amount(mk, events, monkeypatch, said, written):
    route = await parked(mk)
    await resolve(mk, monkeypatch, route, outcome="swept", resolution_tx="t2", credited=said)
    d = events.of("FxRouteSettled")[0]["data"]
    assert (d["amount_out"], d["hops"][0]["credited"]) == (written, written)


async def test_a_released_letter_writes_nothing(mk, events, monkeypatch):
    route = await parked(mk)
    await resolve(mk, monkeypatch, route, outcome="released", error="again later")
    assert not events.received and (await letter(mk, route)).status == "pending"


async def test_the_delivering_frame_says_what_the_receiver_got():
    sent = []

    class Client:
        async def post(self, url, json=None):
            sent.append(json)

            class R:
                status_code = 200
            return R()
    keeper = fk.FxRouterKeeper()
    await keeper._resolve(Client(), "https://a", ROUTER, "route-0001", "delivered", tx="t", credited="0.978958")
    await keeper._resolve(Client(), "https://a", ROUTER, "route-0001", "released", err="no", credited="1")
    assert sent[0]["credited"] == "0.978958" and "credited" not in sent[1]


async def test_a_row_whose_reading_fails_goes_to_the_back_and_the_session_stays_usable(mk, events, monkeypatch):
    first, a = await hold(mk, age_min=90)
    second, b = await hold(mk, age_min=60)
    Ledger(monkeypatch).says(b, "arrived")

    async def read(transfer_id):
        if transfer_id == a:
            raise RuntimeError("an answer nobody can read")
        return {"transfer_id": transfer_id, "outcome": "arrived"}
    monkeypatch.setattr(ti, "ledger_record", read)
    async with mk() as s:
        keeper = fk.FxRouterKeeper()
        assert "error" in await keeper._held_egress_step(s)
        assert (await s.execute(text("SELECT count(*) FROM fx_route_dead_letters"))).scalar() == 2, "the session still works"
    out = await run_step(mk)
    assert "error" in out and (await letter(mk, second)).status == "delivered" and (await letter(mk, first)).status == "pending"
