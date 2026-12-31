"""V0686 86-TX on a REAL PostgreSQL: an A2A payment to a payee homed on a frame of a partner root, through the registry's own routes (authorize,
verify, settle, release, /teg/send, /teg/cross-registry-transfer) and the sweep, with the two ledgers stood in for over HTTP
(tests/_treaty_ledgers):

  - authorized only with room kept for it on the payee's home ledger; every case without it authorizes nothing and says why;
  - settled out of that room: by the unified send and with the flag off, once, whatever is asked twice or at the same moment;
  - a payout that ledger refuses returns the payer's units, frees the reservation and can be settled again; one whose outcome is not known
    leaves the token settling until it is known, and what became of it decides: paid, or back to the payer, and then the token is failed,
    because nothing pays it any more. One that ended without a word of how (its process stopped, or its end could not be written) is recorded
    for the administrators like any other, under the time it began;
  - whatever stops a payout before its first leg leaves nothing behind: the payment is as it was, and its payer settles it again;
  - that ledger's word `paid` settles a payment only where this registry sent the credit and does not know what became of it;
  - a treaty that winds down pays what was authorized before, and verify names its end; one that ended pays nothing, and verify says so
    without taking the token;
  - the switch `off` moves nothing and loses nothing; released, expired and settled payments give their room back;
  - a payment to a payee on this network takes none of these steps.

RED on the base: there is no services/a2a_cross_root there, and a payee on a partner's frame settles by no route. Skipped unless ORGS_TEST_DB
names a throwaway database it may WIPE.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import time
from decimal import Decimal
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from fastapi import Depends, FastAPI, HTTPException, Request  # noqa: E402
from sqlalchemy import delete, select, text, update  # noqa: E402
from sqlalchemy.exc import OperationalError  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import a2a_payment as a2a, teg_integration as ti, teg_send as ts  # noqa: E402
from agentvault_registry.services import federation_licence as fl, partner_treaty  # noqa: E402
from agentvault_registry.services.idempotency import cache as idempotency  # noqa: E402
from tests._doubles import StrictEmitter  # noqa: E402
from tests._treaty_ledgers import COLLECTOR, OWN_BASE, RESERVE, THEIR_BASE, OwnLedger, TheirLedger, Wire, lost_after  # noqa: E402
from tests.test_federation_partner_roots_v0685_db import (  # noqa: E402,F401  (frame and mk are fixtures)
    BFTD, BTD, FTD, GTD, _item, _list, _partner_item, frame, mk)

try:
    from agentvault_registry.background_tasks import a2a_payment_expiry as sweep
    from agentvault_registry.services import a2a_cross_root as xr, cross_root_reservations as crr
except ImportError:   # RED on the base: there are no such modules
    xr = crr = None

UTC = dt.timezone.utc
PAYER, HOME_PAYEE = f"did:theprotocol:{FTD}:payer", f"did:theprotocol:{FTD}:home-payee"
PAYEE, STRANGER = f"did:theprotocol:{BFTD}:payee", f"did:theprotocol:{BFTD}:no-account"
T, S = models.A2APaymentAuthorization, models.A2APaymentStatus
R = getattr(models, "CrossRootReservation", None)
L = getattr(models, "CrossRootLedger", None)
MOVE, LISTS = "/api/v1/admin/fx/move", "/api/v1/admin/fx/reservations"


def _now():
    return dt.datetime.now(UTC)


class _World(SimpleNamespace):
    @property
    def events(self):
        """What reached the event emitter, and the exchange's own events."""
        return [SimpleNamespace(type=r["event_type"], of=r.get("aggregate_id"), data=r.get("data"), key=r.get("idempotency_key"))
                for r in self.emitter.received]


def _app_of(maker):
    from agentvault_registry import security
    from agentvault_registry.database import get_db
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.routers import utils
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(a2a.router)
    app.include_router(ts.router)
    app.include_router(ti.router, prefix="/api/v1")

    async def _db():
        async with maker() as s:
            yield s

    async def _agent(request: Request, db=Depends(_db)):
        did = request.headers["Authorization"].removeprefix("Bearer agent ")
        return (await db.execute(select(models.Agent).where(models.Agent.did == did))).scalar_one()
    app.dependency_overrides[get_db] = _db
    for dependency in (security.get_current_agent, utils.get_current_agent):
        app.dependency_overrides[dependency] = _agent
    app.dependency_overrides[security.verify_agent_token] = lambda: {}
    return app


@pytest.fixture
async def world(frame, monkeypatch):
    """This registry (the frame FTD of GTD's network) holds an active treaty with B and an ACTIVE row of B's frame BFTD, which settles in BCU;
    the payer holds 1000 ECU here, the payee an empty account there; A2A payments across roots are switched on, on both sides."""
    assert xr is not None, "there is no services/a2a_cross_root"
    from agentvault_registry import database, event_emitter
    from agentvault_registry.background_tasks import push_notify, reactor_helpers
    from agentvault_registry.middleware.rate_limiter import shared_limiter
    f, t = frame, int(time.time())
    a_list, a_p = _list(f.a, GTD, [_partner_item(f.pcert, f.terms)], at=t - 60)
    b_list, b_p = _list(f.b, BTD, [_item(f.bframe)], at=t - 50)
    card = {"identity": {"registry_name": "Partner Frame", "trust_domain": BFTD}, "fees": {"settlement_currency": "BCU"},
            "federation": {"licence": {"network": BTD}}}
    async with f.mk() as db:
        # migration 0085's index, which the models do not carry: one record per swap
        await db.execute(text("CREATE UNIQUE INDEX ux_fx_route_dead_letters_route_id ON fx_route_dead_letters (route_id)"))
        for issuer, jws, payload in ((GTD, a_list, a_p), (BTD, b_list, b_p)):
            assert (await fl.store_verified_list(db, issuer_td=issuer, jws=jws, payload=payload))[0] is True
        await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash=fl.licence_hash(f.broot), by=1)
        db.add(models.PeerRegistry(owner_developer_id=1, name="Partner Frame", base_url=f"https://{BFTD}:8443", status="ACTIVE",
                                   admin_contact_email="ops@example.org", discovery_auth_info={}, peer_type=fl.PARTNER, trust_domain=BFTD,
                                   cached_registry_card=card, licence_state=fl.PARTNER, licence_checked_at=_now()))
        for did, units in ((PAYER, "1000"), (HOME_PAYEE, "0")):
            db.add(models.Agent(did=did, client_id=f"c-{did[-9:]}", hashed_client_secret="x", creator_developer_id=1, status="active",
                                liquid_balance=Decimal(units)))
        await db.commit()
    for name, value in {"TEG_API_BASE_URL": OWN_BASE, "TEG_ADMIN_API_KEY": "own-key", "FX_ENABLED": "true", "FX_RATE_MODE": "fixed",
                        "FX_FIXED_RATE_ECU_AVT": "1", "FX_FIXED_RATE_BCU_AVT": "2", "FX_FEE_PCT": "0.5", "FX_LEG_RESOLVE_DELAYS": "0,0",
                        "FX_PARTNER_TEGS": f"{BFTD}={THEIR_BASE}", "A2A_SETTLE_VIA_SMART_SEND": "true", "TREATY_A2A_MODE": "on",
                        "API_KEY_SECRET": "k3J9-vQ7x-Lm2p-Zr8w-Tn5b-Yh4d-Gf6s"}.items():
        monkeypatch.setenv(name, value)
    for name in ("REDIS_URL", "FX_RESERVE_FLOOR_BCU", "FX_SIZE_CAP_ECU", "AGENT_RBAC_MODE", "JURISDICTION_MODE", "FUNDS_HOLD_MODE",
                 "REPUTATION_BOND_MODE", "TREATY_WORK_CAP_SHARE", "TREATY_A2A_CAP_SHARE", "TREATY_RESERVE_MARGIN_PCT"):
        monkeypatch.delenv(name, raising=False)
    own = OwnLedger({PAYER: "1000", HOME_PAYEE: "0", RESERVE: "5000", COLLECTOR: "0"})
    theirs = TheirLedger({PAYEE: "0", RESERVE: "5000", COLLECTOR: "0"})
    wire, emitter, notices, pushes = Wire(own, theirs), StrictEmitter(), [], []

    async def _yes():
        return True

    async def _notice(event, data, dids, **_k):
        notices.append((event, data["token_id"], data["status"]))

    async def _push(kind, dids, **_k):
        pushes.append((kind, list(dids)))
        return 0
    monkeypatch.setattr(push_notify, "notify_agent_owners", _push)
    monkeypatch.setattr(shared_limiter, "enabled", False)
    monkeypatch.setattr(database, "AsyncSessionLocal", f.mk)
    monkeypatch.setattr(a2a, "AsyncSessionLocal", f.mk)
    monkeypatch.setattr(sweep, "async_session_factory", f.mk)
    monkeypatch.setattr(ti, "_partner_rows_held", _yes)
    monkeypatch.setattr(ti, "_teg_server_identity", lambda base: [f"spiffe://{BFTD}/service/pframe-nginx-teg"])
    monkeypatch.setattr(ti, "_get_teg_client", lambda: wire)
    monkeypatch.setattr(ti, "_emit_fx_event", lambda event_type, **kw: emitter.received.append({"event_type": event_type, "data": kw}))
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: emitter)
    monkeypatch.setattr(a2a, "get_event_emitter", lambda: emitter)
    monkeypatch.setattr(reactor_helpers, "dispatch_webhook_for_agents", _notice)
    app = _app_of(f.mk)
    loopback = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000")
    monkeypatch.setattr(a2a, "_get_settle_client", lambda: loopback)
    monkeypatch.setattr(ts, "_get_send_client", lambda: loopback)
    w = _World(f=f, mk=f.mk, own=own, theirs=theirs, wire=wire, emitter=emitter, notices=notices, pushes=pushes, app=app, client=loopback)
    yield w
    await _idle()
    await loopback.aclose()
    assert all(key is None for base, key in wire.keys if base == THEIR_BASE), "a key was sent to the partner's ledger"


async def _idle():
    """Wait for what a route left running (a settlement runs after its answer)."""
    while True:
        rest = [x for x in asyncio.all_tasks() if x is not asyncio.current_task()]
        if not rest:
            return
        await asyncio.wait_for(asyncio.gather(*rest, return_exceptions=True), 30)


async def _ask(w, path, body=None, *, agent=PAYER, method="POST", **headers):
    out = await w.client.request(method, path, json=body, headers={"Authorization": f"Bearer agent {agent}", **headers})
    return out


async def _authorize(w, amount="10", payee=PAYEE, **body):
    return await _ask(w, "/api/v1/a2a-payment/authorize", {"target_agent_did": payee, "amount": amount, **body})


async def _verify(w, token):
    out = await _ask(w, "/api/v1/a2a-payment/verify", {"token": token, "target_agent_did": PAYEE})
    assert out.status_code == 200, out.text
    return out.json()


async def _settle(w, token, *, wait=True, **body):
    out = await _ask(w, "/api/v1/a2a-payment/settle", {"token": token, **body})
    if wait:
        await _idle()
    return out


async def _given(w, amount="10", **body):
    """An authorized payment: its plain token and its id."""
    out = await _authorize(w, amount, **body)
    assert out.status_code == 200, out.text
    return out.json()["token"], out.json()["token_id"]


async def _token(w, token_id):
    async with w.mk() as db:
        return await db.get(T, token_id)


async def _row(w, token_id):
    async with w.mk() as db:
        return (await db.execute(select(R).where(R.reference == token_id))).scalar_one_or_none()


async def _rows(w):
    async with w.mk() as db:
        return list((await db.execute(select(R).order_by(R.created_at))).scalars().all())


async def _write(w, model, where, **values):
    async with w.mk() as db:
        await db.execute(update(model).where(where).values(**values))
        await db.commit()


async def _sweep(w):
    await sweep._expire_stale_tokens()
    await _idle()


async def _stale(w, token_id):
    """As if the settlement had begun two minutes ago (a token that was never verified has only the time it was made)."""
    token = await _token(w, token_id)
    ago = {} if token.consumed_at is None else {"consumed_at": _now() - dt.timedelta(seconds=120)}
    if token.settling_at is not None:     # V0691 91-PC: the sweep counts a send from its own start
        ago["settling_at"] = _now() - dt.timedelta(seconds=120)
    await _write(w, T, T.id == token_id, created_at=_now() - dt.timedelta(seconds=200), **ago)


async def _says_paid(w, token_id, *, move=None):
    """That ledger's next list says `paid` of this payment's reservation, by the name of its swap's credit unless another move is named."""
    row = await _row(w, token_id)
    w.theirs.script_path, w.theirs.script = LISTS, [w.theirs.say(200, {
        "room": w.theirs.room(), "treaty": w.theirs.said_treaty(), "closed": 0, "forgotten": 0,
        "reservations": {row.id: {"state": "paid", "reason": None, "move": move or ti.swap_leg_keys(row.swap_id)["credit"]}}})]


async def _keeper(w, max_retries=8):
    """One pass of the keeper over the held swaps an administrator closed as refundable."""
    from agentvault_registry.background_tasks.fx_router_keeper import FxRouterKeeper
    async with w.mk() as db:
        return await FxRouterKeeper()._refund_held_swaps(db, max_retries)


def _units(w):
    """(the payer's, our reserve's, the payee's, their reserve's and their fee collector's units)."""
    return tuple(w.own.accounts[a] for a in (PAYER, RESERVE)) + tuple(w.theirs.accounts[a] for a in (PAYEE, RESERVE, COLLECTOR))


NOTHING_MOVED = (Decimal("1000"), Decimal("5000"), Decimal("0"), Decimal("5000"), Decimal("0"))
PAID_TEN = (Decimal("990"), Decimal("5010"), Decimal("4.975"), Decimal("4995"), Decimal("0.025"))   # 10 ECU at 1:2, 0.5 % of it a fee
CREDIT_LOST = (Decimal("990"), Decimal("5010"), Decimal("4.975"), Decimal("4995.025"), Decimal("0"))  # the fee leg follows a known credit only


# --- the whole way -----------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("smart_send", ["true", ""])
async def test_a_payment_is_kept_room_for_verified_and_settled_out_of_it(world, monkeypatch, smart_send):
    w = world
    monkeypatch.setenv("A2A_SETTLE_VIA_SMART_SEND", smart_send)
    before = _now()
    token, tid = await _given(w)
    row, auth = await _row(w, tid), await _token(w, tid)
    assert (row.state, row.act, row.payee_did, row.wallet_did, row.partner_root, row.partner_frame) == ("open", "a2a", PAYEE, PAYER, BTD, BFTD)
    # what the payee gets and the fee that leaves their reserve, with the margin of 5 %: 5 BCU x 1.05
    assert (row.amount, row.currency, row.reserved_amount, row.reserved_currency) == (Decimal("10"), "ECU", Decimal("5.25"), "BCU")
    assert w.theirs.rows[row.id].amount == Decimal("5.25") and w.theirs.open_rows() == [row.id]
    stamp = {"home_root": GTD, "host_root": BTD, "treaty": fl.load_cert(w.f.pcert).hash, "governing_policy": "host_frame"}
    assert (auth.status, auth.payee_home_root, auth.currency, auth.cross_root) == ("authorized", BTD, "ECU", stamp)
    (event,) = [e for e in w.events if e.type == "A2APaymentAuthorized"]
    assert (event.data["reservation_id"], event.data["currency"], event.data["cross_root"]) == (row.id, "ECU", stamp)
    assert _units(w) == NOTHING_MOVED, "an authorization moves nothing"

    await _write(w, T, T.id == tid, expires_at=_now() + dt.timedelta(seconds=20))   # verified in its last seconds
    said = await _verify(w, token)
    assert (said["valid"], said["status"], said["treaty"]) == (True, "consumed", {"state": "active", "until": None}), said
    ends = dt.datetime.fromisoformat(said["expires_at"])
    assert ends >= before + dt.timedelta(seconds=300), "the first verify leaves the payer five minutes"
    again = await _verify(w, token)
    assert again["valid"] is True and again["expires_at"] == said["expires_at"], "a second verify moves the end no further"

    out = await _settle(w, token, task_id="task-1")
    assert (out.status_code, out.json()["status"]) == (200, "settling"), out.text
    row, auth = await _row(w, tid), await _token(w, tid)
    assert _units(w) == PAID_TEN
    assert (auth.status, auth.settlement_tx_id, auth.fx_route_id, auth.task_id) == ("settled", row.swap_id, row.swap_id, "task-1")
    (lock,), (credit,) = w.own.moved("fx_swap_lock"), w.theirs.moved("fx_swap_credit")
    assert auth.fx_transaction_id == row.transaction_id == lock["transaction_id"] and credit["reservation_id"] == row.id
    assert (row.state, row.reason, w.theirs.rows[row.id].state) == ("ended", "paid", "paid") and row.told_at is not None
    (receipt,) = [e for e in w.events if e.type == "A2APaymentSettled"]
    assert receipt.key == f"a2a-settled-{tid}" and receipt.data["fx_route_id"] == row.swap_id and receipt.data["cross_root"] == stamp
    assert (receipt.data["amount"], receipt.data["currency"], receipt.data["reservation_id"]) == ("10.000000", "ECU", row.id)
    assert w.notices == [("payment.settled", tid, "settled")]

    out = await _settle(w, token)
    assert (out.status_code, out.json()["status"], out.json()["settlement_tx_id"]) == (200, "settled", row.swap_id)
    await _sweep(w)
    assert _units(w) == PAID_TEN and len(w.notices) == 1
    assert [e.type for e in w.events] == ["A2APaymentAuthorized", "FxSwapSettled", "A2APaymentSettled"], "each once"
    assert (await _verify(w, token))["valid"] is False
    assert w.pushes == [("a2a.payment_authorized", [PAYEE])]
    await _write(w, R, R.id == row.id, swap_at=_now() - dt.timedelta(hours=1))
    await _sweep(w)
    async with w.mk() as db:
        assert (await db.execute(select(models.FxRouteDeadLetter))).scalars().all() == [], "a swap that was paid is held nowhere"


async def test_a_stopped_payers_payment_to_another_network_is_not_verified_until_the_stop_is_lifted(world):
    """89-LH: the cross-network verify asks the payer's living row in its claim, as the local one does."""
    w = world
    token, tid = await _given(w)
    await _write(w, models.Agent, models.Agent.did == PAYER, status="suspended")
    said = await _verify(w, token)
    assert (said["valid"], said["error"]) == (False, "The client cannot commit units at the moment"), said
    assert (await _token(w, tid)).status == "authorized"
    await _write(w, models.Agent, models.Agent.did == PAYER, status="active")
    assert (await _verify(w, token))["valid"] is True
    assert (await _token(w, tid)).status == "consumed"


async def test_a_payment_to_a_payee_on_this_network_takes_none_of_these_steps(world, monkeypatch):
    w = world
    asked = []

    async def _transfer(caller_jwt, receiver_did, amount, db, message="", contract_id=None, idempotency_key=None):
        asked.append((receiver_did, amount, idempotency_key))
        return "tx-home"
    monkeypatch.setattr(a2a, "_settle_via_transfer", _transfer)   # the local lane's own arguments, as before
    token, tid = await _given(w, payee=HOME_PAYEE)
    out = await _ask(w, "/api/v1/a2a-payment/verify", {"token": token})
    assert out.json()["valid"] is True and "treaty" not in out.json(), out.text
    auth = await _token(w, tid)
    assert (auth.currency, auth.payee_home_root, auth.cross_root, auth.fx_route_id) == (None, None, None, None)
    assert (auth.expires_at - auth.created_at).total_seconds() < 901, "its end stays where authorize put it"
    assert (await _settle(w, token)).json()["status"] == "settling"
    auth = await _token(w, tid)
    assert (auth.status, auth.settlement_tx_id, auth.fx_route_id) == ("settled", "tx-home", None)
    assert asked == [(HOME_PAYEE, Decimal("10"), a2a._settlement_key(tid, auth.token_hash))]
    assert await _rows(w) == [] and w.theirs.asked == [] and w.own.asked == []
    assert [e.type for e in w.events] == ["A2APaymentAuthorized"] and "reservation_id" not in w.events[0].data


# --- not authorized ----------------------------------------------------------------------------------------------------------------------


def _winds_down(w):
    w.theirs.wind_down(_now() + dt.timedelta(hours=3))


def _switch_off_there(w):
    w.theirs.acts_on = set()


def _older_ledger(w):
    w.theirs.has_route = False


def _no_answer(w):
    w.theirs.script_path, w.theirs.script = "/api/v1/admin/fx/reservation", [httpx.ReadTimeout("no answer")]


def _broken(w):
    w.theirs.script_path = "/api/v1/admin/fx/reservation"
    w.theirs.script = [w.theirs.say(503, {"message": "fx/reservation: the reservations could not be read; nothing was reserved"})]


def _full(w):
    w.theirs.cap = Decimal("40")   # half of it for such work, a fifth of that for A2A: 4 BCU


def _another_one(w):
    w.theirs.script_path = "/api/v1/admin/fx/reservation"
    w.theirs.script = [w.theirs.say(200, {"reservation": {"reservation_id": "crr_of_another_payment", "state": "open"}, "room": w.theirs.room()})]


def _not_open(w):
    w.theirs.script_path = "/api/v1/admin/fx/reservation"
    w.theirs.script = [lambda body: w.theirs.say(200, {"reservation": {"reservation_id": body["reservation_id"], "state": "closed"}, "room": w.theirs.room()})]


@pytest.mark.parametrize("arrange, code, words, told", [
    (_winds_down, 403, "gave no room for it: partner's treaty with this frame winds down", True),
    (_switch_off_there, 403, "this frame does not take a2a work from another network now", True),
    (_older_ledger, 409, "keeps no reservations yet", True),
    (_no_answer, 503, "gave no answer to the request for room (ReadTimeout); try again", False),
    (_broken, 503, "gave no room for it (HTTP 503: the reservations could not be read)", False),
    (_full, 429, "This needs 5.25 of room. The cap here is 40 in 24 hours", True),
    (_another_one, 503, "gave no room for it (HTTP 200", False),
    (_not_open, 503, "gave no room for it (HTTP 200", False),
])
async def test_without_room_there_nothing_is_authorized_and_the_reason_is_said(world, arrange, code, words, told):
    w = world
    arrange(w)
    out = await _authorize(w)
    assert out.status_code == code and words in out.json()["detail"], out.text
    async with w.mk() as db:
        assert (await db.execute(select(T))).scalars().all() == []
    (row,) = await _rows(w)
    assert row.state == "ended" and (row.told_at is not None) is told, "a refusal reserved nothing; an answer that is none may have"
    assert _units(w) == NOTHING_MOVED and w.events == []


async def test_a_payee_without_an_account_there_is_not_authorized(world):
    out = await _authorize(world, payee=STRANGER)
    assert out.status_code == 409 and "the payee holds no account on this TEG" in out.json()["detail"], out.text


@pytest.mark.parametrize("mode", ["off", "closing", ""])
async def test_while_the_switch_is_not_on_nothing_is_authorized_and_nobody_is_asked(world, monkeypatch, mode):
    w = world
    monkeypatch.setenv("TREATY_A2A_MODE", mode)
    out = await _authorize(w)
    assert out.status_code == 403 and BFTD in out.json()["detail"] and "another network" in out.json()["detail"], out.text
    assert out.json()["detail"].endswith("Nothing was authorized.")
    assert await _rows(w) == [] and w.theirs.asked == [] and w.own.asked == []


async def test_while_this_side_winds_down_nothing_new_is_authorized_and_a_preview_says_why(world, monkeypatch):
    """The preview a buyer reads asks what authorize asks, the treaty in place of a bond that is kept elsewhere."""
    w = world
    monkeypatch.setenv("REPUTATION_BOND_MODE", "enforce")
    async with w.mk() as db:
        assert await a2a.payee_refusal(db, PAYEE) is None, "control: with the treaty active and the act on it may be paid"
        assert "bond" in str(await a2a.payee_refusal(db, HOME_PAYEE)), "control: a payee of this network answers for its bond"
        await fl.withdraw_partner(db, trust_domain=BTD, by=1)
        await db.commit()
    await _write(w, models.PeerRegistry, models.PeerRegistry.trust_domain == BFTD, licence_state=fl.DRAINING, licence_checked_at=_now())
    async with w.mk() as db:
        why = await a2a.payee_refusal(db, PAYEE)
    assert why and "does not hold active now (verdict draining" in why, why
    out = await _authorize(w)
    assert (out.status_code, out.json()["detail"]) == (403, f"{why}. Nothing was authorized."), out.text
    assert await _rows(w) == [] and w.theirs.asked == [] and w.own.asked == [], "nobody is asked for room"
    monkeypatch.setenv("TREATY_A2A_MODE", "off")
    async with w.mk() as db:
        assert "another network now" in await a2a.payee_refusal(db, PAYEE)


async def test_a_registry_that_cannot_mark_its_settlements_authorizes_nothing_there(world, monkeypatch):
    """Without its own secret a settlement could not name its promise, so none is asked for."""
    w = world
    monkeypatch.setenv("API_KEY_SECRET", "")
    out = await _authorize(w)
    assert out.status_code == 503 and "cannot mark its own settlements" in out.json()["detail"], out.text
    assert await _rows(w) == [] and w.theirs.asked == [] and w.own.asked == []


async def test_an_agent_of_this_registry_is_paid_here_whoever_named_it(world):
    """An agent that moved here keeps the DID its first registry gave it: the own table is asked before the name."""
    w = world
    moved = f"did:theprotocol:{BFTD}:moved-here"
    async with w.mk() as db:
        db.add(models.Agent(did=moved, client_id="c-moved", hashed_client_secret="x", creator_developer_id=1, status="active", liquid_balance=Decimal("0")))
        await db.commit()
    _plain, tid = await _given(w, payee=moved)
    auth = await _token(w, tid)
    assert (auth.payee_home_root, auth.cross_root, auth.currency) == (None, None, None)
    assert await _rows(w) == [] and w.theirs.asked == [] and w.own.asked == []


async def test_a_payee_there_answers_for_the_treaty_not_for_a_bond(world, monkeypatch):
    """The bond of a payee homed on a partner's frame is kept on that frame: it is not read here, and the decision is counted on its own."""
    from agentvault_registry.services import reputation_bond as rb
    w = world
    monkeypatch.setenv("REPUTATION_BOND_MODE", "enforce")
    counted = []
    monkeypatch.setattr(rb, "_count", lambda *a, **k: counted.append(a))
    token, tid = await _given(w)
    assert (await _token(w, tid)).status == "authorized" and counted == [("a2a_payee", "enforce", "cross_root_escrow")], counted
    out = await _authorize(w, payee=HOME_PAYEE)
    assert out.status_code == 403, f"control: an unbonded payee of this network is refused: {out.text}"
    assert counted[1:] and "cross_root_escrow" not in counted[-1], counted


async def test_a_wallet_never_promises_more_than_it_holds(world):
    """Two payments at the same moment, each within the balance, together past it: one is authorized."""
    w = world
    w.theirs.cap = Decimal("50000")
    first, second = await asyncio.gather(_authorize(w, "600"), _authorize(w, "600"))
    codes = sorted((first.status_code, second.status_code))
    assert codes == [200, 402], (first.text, second.text)
    refused = first if first.status_code == 402 else second
    assert "1000 ECU available, 600 of it already promised to payees on other networks in 1 payment(s), 600 ECU required" in refused.json()["detail"]
    assert len(await _rows(w)) == 1
    out = await _authorize(w, "400")
    assert out.status_code == 200, f"the rest can still be promised: {out.text}"


def _promised(**other):
    """A reservation of another payment, as its request writes it."""
    return R(**{"id": "crr_of_another_payment", "act": "a2a", "reference": "another-payment", "partner_root": BTD, "partner_frame": BFTD, "payee_did": PAYEE,
                "wallet_did": PAYER, "amount": Decimal("600"), "currency": "ECU", "reserved_amount": Decimal("315"), "reserved_currency": "BCU",
                "cross_root": {}, "state": "asked", **other})


async def test_a_wallets_requests_are_counted_one_after_the_other(world):
    """A request waits while another of the same wallet writes its row, and then counts it."""
    w = world
    w.theirs.cap = Decimal("50000")
    async with w.mk() as other:
        await other.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"cross-root-wallet:a2a:{PAYER}"})
        asking = asyncio.create_task(_authorize(w, "600"))
        done, _rest = await asyncio.wait({asking}, timeout=1)
        other.add(_promised())
        await other.commit()
    out = await asking
    assert not done and out.status_code == 402 and "600 of it already promised" in out.json()["detail"], (done, out.text)


async def test_only_what_this_wallet_still_promises_counts(world):
    """A payment that has ended and another wallet's leave its balance free."""
    w = world
    w.theirs.cap = Decimal("50000")
    _plain, tid = await _given(w, "600")
    async with w.mk() as db:
        await xr.given_up(db, tid)
        db.add(_promised(wallet_did=HOME_PAYEE, state="open"))
        await db.commit()
    out = await _authorize(w, "600")
    assert out.status_code == 200, out.text
    # 89-LH: the token above still reads authorized and can never be paid; the new one can, and it is counted
    again = await _authorize(w, "600")
    assert again.status_code == 402 and "already authorized in 1 open payment(s)" in again.json()["detail"], again.text


async def test_a_promise_is_paid_to_its_payee_from_its_wallet_and_once(world):
    """What both money routes ask before the first leg. Every refusal says that nothing moved, but the one for a payment that was made."""
    w = world
    _plain, tid = await _given(w)
    mine = {"payee_did": PAYEE, "wallet_did": PAYER, "amount": Decimal("10"), "partner_frame": BFTD}

    async def _no(**other):
        with pytest.raises(HTTPException) as no:
            await crr.paying_from("a2a", tid, **{**mine, **other})
        return no.value.status_code, no.value.detail
    row = await crr.paying_from("a2a", tid, **mine)
    assert row.reference == tid, "control"
    for other in ({"payee_did": STRANGER}, {"wallet_did": HOME_PAYEE}, {"partner_frame": "other.example.net"}):
        code, why = await _no(**other)
        assert code == 403 and why.endswith("is kept for another payee or another wallet (no funds moved)"), why
    code, why = await _no(amount=Decimal("10.01"))
    assert code == 403 and why.endswith("is for 10 ECU, and the payout asks 10.01 (no funds moved)"), why
    await _write(w, R, R.id == row.id, swap_id="swap-1", swap_at=_now())
    code, why = await _no()
    assert code == 409 and why.endswith("ran before (swap swap-1) and its outcome is not known yet (no funds moved)"), why
    assert await crr.end(row.id, crr.PAID, told=True)
    code, why = await _no()
    assert code == 409 and why.endswith("was paid already (swap swap-1); it is not paid again"), why


async def test_two_payouts_of_one_promise_at_the_same_moment_run_one_swap(world):
    """Both read the reservation as free and ask the price; the one that writes its swap on it first runs."""
    w = world
    _plain, tid = await _given(w)
    row, ran = await crr.paying_from("a2a", tid, payee_did=PAYEE, wallet_did=PAYER, amount=Decimal("10"), partner_frame=BFTD), []

    async def _refused():
        with pytest.raises(HTTPException) as no:
            await crr.pay(row, _swap)
        assert no.value.status_code == 409
        assert no.value.detail == "Another payout under this reservation is running, or it has just ended (no funds moved)"

    async def _swap(*, swap_id, reservation_id, starting):
        assert ran or (await _row(w, tid)).swap_id is None, "nothing is on the row while the price is asked"
        await starting()
        ran.append((swap_id, reservation_id))
        assert (await _row(w, tid)).swap_id == swap_id, "its id is on the row before the first leg"
        await _refused()
        assert (await _row(w, tid)).last_refusal is None, "what the other one was told is not this one's"
        return SimpleNamespace(transaction_hash="tx-1")
    await crr.pay(row, _swap)
    await _refused()
    after = await _row(w, tid)
    assert len(ran) == 1 and ran[0] == (after.swap_id, row.id) and (after.state, after.reason, after.transaction_id) == ("ended", "paid", "tx-1")


async def test_an_authorization_that_fails_after_the_room_was_kept_gives_it_back(world, monkeypatch):
    """The token is written with its reservation or not at all; what was asked for and never committed is given back by the pass."""
    w = world
    real = xr.open_reservation

    async def _ended_meanwhile(db, promised):
        await crr.end_frames([BFTD], "the treaty has ended", told=False)
        await real(db, promised)
    monkeypatch.setattr(xr, "open_reservation", _ended_meanwhile)
    out = await _authorize(w)
    assert out.status_code == 409 and "given back before it was authorized" in out.json()["detail"], out.text
    async with w.mk() as db:
        assert (await db.execute(select(T))).scalars().all() == []
    (row,) = await _rows(w)
    assert row.state == "ended" and w.theirs.open_rows() == [row.id]
    await _sweep(w)
    assert w.theirs.open_rows() == [], "the next pass tells that ledger"


# --- before the first leg --------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def kept_answers(monkeypatch):
    """The store that keeps a route's answer under its Idempotency-Key (services/idempotency/cache), as a registry runs with."""
    from agentvault_registry.background_tasks import leader
    from tests.test_idempotency_per_caller import FakeRedis
    store = FakeRedis()

    async def _get():
        return store
    monkeypatch.setattr(leader, "get_redis", _get)
    monkeypatch.setenv("IDEMPOTENCY_DURABLE", "off")
    return store


def _first_session_lost(monkeypatch, *, landed):
    """From now on the first transaction of the reservations ends in an error; `landed`: what it wrote is there all the same."""
    real = crr._session

    class _Lost:
        async def __aenter__(self):
            self.session = real()
            db = await self.session.__aenter__()
            commit = db.commit

            async def _commit():
                if landed:
                    await commit()
                raise OperationalError("COMMIT", {}, OSError("connection reset"))
            db.commit = _commit
            return db

        async def __aexit__(self, *exc):
            return await self.session.__aexit__(*exc)

    def _session():
        monkeypatch.setattr(crr, "_session", real)
        return _Lost()
    monkeypatch.setattr(crr, "_session", _session)


NOT_CONFIRMED = "The other network did not confirm yet. Nothing was moved. Try again in a minute or two"


@pytest.mark.parametrize("trouble, why", [
    # V0687 87-PC: the other network's reserve that cannot be read reads "did not confirm yet" (it was "FX pool: reserve read failed")
    ("NaN", NOT_CONFIRMED), ("Infinity", NOT_CONFIRMED), ("-1", NOT_CONFIRMED), ("1e18", NOT_CONFIRMED),
    ("a read of our own database", "The payment could not be started (OperationalError)"),
    ("a refusal that says nobody knows", "The price could not be read"),
    ("the row is not written", "could not be written (OperationalError)"), ("the row is written and the answer lost", "could not be written (OperationalError)")])
async def test_a_payment_that_could_not_be_started_stays_as_it_was(world, kept_answers, monkeypatch, trouble, why):
    """Nothing was sent, so nothing of it stays: no swap on the reservation, no letter, no key in use. Its payer settles it again."""
    w = world
    token, tid = await _given(w)
    await _verify(w, token)
    with monkeypatch.context() as broken:
        if trouble == "a read of our own database":
            async def _away(*a, **k):
                raise OperationalError("SELECT 1", {}, OSError("connection reset"))
            broken.setattr(ti, "_resolve_peer_fx_pool_pct", _away)
        elif trouble == "a refusal that says nobody knows":
            async def _refused(*a, **k):
                raise HTTPException(status_code=502, detail="The price could not be read (outcome not known)")
            broken.setattr(ti, "_fx_cross_currency_swap", _refused)
        elif trouble.startswith("the row"):
            real = ti._fx_cross_currency_swap

            async def _swap(*a, starting, **kw):
                async def _begins():
                    _first_session_lost(broken, landed="answer lost" in trouble)
                    await starting()
                return await real(*a, starting=_begins, **kw)
            broken.setattr(ti, "_fx_cross_currency_swap", _swap)
        else:
            broken.setenv("FX_RATE_MODE", "pool")
            w.theirs.script_path, w.theirs.script = "/api/v1/admin/fx/reserve", [w.theirs.say(200, {"balance": trouble})]
        w.own.asked.clear()
        await _settle(w, token)
    auth, row = await _token(w, tid), await _row(w, tid)
    assert w.own.asked_for(MOVE) == [] == w.theirs.asked_for(MOVE), "control: no leg was sent"
    assert (auth.status, row.state, row.swap_id) == ("consumed", "open", None) and w.notices == [("payment.settlement_failed", tid, "consumed")]
    assert why in row.last_refusal and "no funds moved" not in row.last_refusal, "the partners page shows it"
    await _settle(w, token)
    assert (await _token(w, tid)).status == "settled" and _units(w) == PAID_TEN


async def test_a_reservation_that_ends_while_the_price_is_asked_pays_nothing(world, monkeypatch):
    """The payout had read it as open. It is asked once more right before the first leg."""
    w = world
    monkeypatch.setenv("FX_RATE_MODE", "pool")
    token, tid = await _given(w)
    await _verify(w, token)
    real = w.wire.get

    async def _ends(url, **kw):
        if url.startswith(THEIR_BASE) and url.endswith("/fx/reserve"):
            assert await crr.end_frames([BFTD], "the treaty has ended there", told=True) == 1
        return await real(url, **kw)
    monkeypatch.setattr(w.wire, "get", _ends)
    await _settle(w, token)
    row = await _row(w, tid)
    assert (await _token(w, tid)).status == "failed" and (row.state, row.reason, row.swap_id) == ("ended", "the treaty has ended there", None)
    assert w.own.moved() == [] and _units(w) == NOTHING_MOVED


@pytest.mark.parametrize("stopped", ["before its transfer", "before its swap"])
@pytest.mark.parametrize("verified", [True, False])
async def test_a_settlement_that_stopped_before_its_swap_began_is_given_back_by_the_sweep(world, kept_answers, monkeypatch, stopped, verified):
    """The transfer may have claimed its key: such a claim reads as a request that may have paid. The reservation names no swap: nothing was."""
    w = world
    monkeypatch.setenv("REDIS_URL", "redis://the-store-of-this-test")
    token, tid = await _given(w)
    if verified:
        await _verify(w, token)
    found = "consumed" if verified else "authorized"

    async def _gone(*a, **k):
        raise _Stopped()
    with monkeypatch.context() as broken:
        broken.setattr(*((a2a, "_settle_via_transfer") if stopped == "before its transfer" else (crr, "pay")), _gone)
        await _settle(w, token)
    beats = [k for k in kept_answers.data if k.endswith(":beat") and "teg.cross-registry-transfer" in k]
    assert len(beats) == (stopped == "before its swap"), "control: the transfer had claimed its key"
    await _stale(w, tid)
    await _sweep(w)
    assert (await _token(w, tid)).status == "settling", "it began a moment ago"
    await _write(w, R, R.reference == tid, swap_at=_now() - dt.timedelta(seconds=120))
    if beats:
        await _sweep(w)
        assert (await _token(w, tid)).status == "settling", "its claim is kept alive: it may be running"
        kept_answers.data.pop(beats[0])
    await _write(w, T, T.id == tid, expires_at=_now() - dt.timedelta(minutes=1))   # its end has passed meanwhile
    await _sweep(w)
    auth, row = await _token(w, tid), await _row(w, tid)
    assert (auth.status, row.state, row.swap_id) == (found, "open", None) and w.own.moved() == []
    assert auth.expires_at > _now() + dt.timedelta(seconds=280), "its payer asked in time"
    await _settle(w, token)
    assert (await _token(w, tid)).status == "settled" and _units(w) == PAID_TEN


async def test_a_payment_on_this_network_whose_transfer_stopped_waits_as_before(world, kept_answers, monkeypatch):
    """No reservation says what became of it, so its key stays in use and the token settling."""
    w = world
    monkeypatch.setenv("REDIS_URL", "redis://the-store-of-this-test")
    token, tid = await _given(w, payee=HOME_PAYEE)
    assert (await _ask(w, "/api/v1/a2a-payment/verify", {"token": token})).json()["valid"] is True

    async def _claims_and_stops(*a, **k):
        auth = await _token(w, tid)
        body = a2a._settlement_record_bodies(HOME_PAYEE, auth.amount, a2a._settlement_message(tid, None), True)[0]
        claimed = await idempotency.begin_attempt("teg.transfer", a2a._settlement_key(tid, auth.token_hash), body, principal=idempotency.agent_caller(PAYER))
        claimed.mark_dispatched()
        raise _Stopped()
    with monkeypatch.context() as broken:
        broken.setattr(a2a, "_settle_via_transfer", _claims_and_stops)
        await _settle(w, token)
    kept = [k for k in kept_answers.data if not k.endswith(":beat")]
    for k in [k for k in kept_answers.data if k.endswith(":beat")]:
        kept_answers.data.pop(k)
    await _stale(w, tid)
    await _sweep(w), await _sweep(w)
    assert len(kept) == 1 and kept[0] in kept_answers.data and (await _token(w, tid)).status == "settling"


@pytest.mark.parametrize("stopped", ["its process went away", "an error between its legs"])
async def test_a_settlement_that_stopped_after_its_swap_began_waits(world, kept_answers, monkeypatch, stopped):
    """The same claim, and the reservation names the swap: nobody knows yet whether it paid. An error of this registry is no refusal either."""
    w = world
    monkeypatch.setenv("REDIS_URL", "redis://the-store-of-this-test")
    token, tid = await _given(w)
    await _verify(w, token)
    with monkeypatch.context() as broken:
        if stopped == "its process went away":
            w.own.script_path, w.own.script = MOVE, [_stop()]
        else:
            move = ti._fx_move_until_known

            async def _breaks(base, key, **leg):
                if leg["reason"] == "fx_swap_credit":
                    raise RuntimeError("an error between the legs")
                return await move(base, key, **leg)
            broken.setattr(ti, "_fx_move_until_known", _breaks)
        await _settle(w, token)
    kept = {k for k in kept_answers.data if not k.endswith(":beat")}
    for k in [k for k in kept_answers.data if k.endswith(":beat")]:
        kept_answers.data.pop(k)
    await _stale(w, tid)
    await _write(w, R, R.reference == tid, swap_at=_now() - dt.timedelta(minutes=5))
    await _sweep(w)
    assert (await _token(w, tid)).status == "settling" and kept and kept <= set(kept_answers.data), "and its key stays in use"


async def test_a_sweep_between_a_settle_and_its_transfer_leaves_the_settlement_alone(world, kept_answers, monkeypatch):
    """The payee worked for two minutes after its verify, so the token looks as if it had been settling for as long."""
    w = world
    monkeypatch.setenv("REDIS_URL", "redis://the-store-of-this-test")
    token, tid = await _given(w)
    await _verify(w, token)
    await _stale(w, tid)
    real, go = a2a._settle_via_transfer, asyncio.Event()

    async def _soon(*a, **k):
        await go.wait()
        return await real(*a, **k)
    monkeypatch.setattr(a2a, "_settle_via_transfer", _soon)
    assert (await _settle(w, token, wait=False)).json()["status"] == "settling"
    await sweep._expire_stale_tokens()
    between = (await _token(w, tid)).status
    go.set()
    await _idle()
    assert between == "settling" and (await _token(w, tid)).status == "settled" and _units(w) == PAID_TEN
    assert w.notices == [("payment.settled", tid, "settled")], "nobody heard that it failed"


# --- a payout that does not go through -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("verified", [True, False])
async def test_a_payout_that_ledger_refuses_returns_the_units_and_the_payment_can_be_settled_again(world, verified):
    """It goes back as the settle found it: one its payee never verified is not read as taken up."""
    w = world
    token, tid = await _given(w)
    if verified:
        assert (await _verify(w, token))["valid"]
    found = "consumed" if verified else "authorized"
    rid = (await _row(w, tid)).id
    w.theirs.rows[rid].state = "closed"
    w.theirs.rows[rid].reason = "the frame that asked for it no longer holds it"
    await _write(w, T, T.id == tid, expires_at=_now() + dt.timedelta(seconds=20))
    out = await _settle(w, token)
    assert out.json()["status"] == "settling"
    auth, row = await _token(w, tid), await _row(w, tid)
    assert _units(w) == NOTHING_MOVED and len(w.own.moved("fx_swap_refund")) == 1, "the first leg came back"
    assert auth.status == found and (row.state, row.swap_id) == ("open", None), "free again, not parked"
    assert auth.expires_at > _now() + dt.timedelta(seconds=280), "time to settle it again"
    assert "reservation " + rid + " is closed" in row.last_refusal and w.notices == [("payment.settlement_failed", tid, found)]
    async with w.mk() as db:
        assert (await db.execute(select(models.FxRouteDeadLetter))).scalars().all() == []

    w.theirs.rows[rid].state = "open"   # the same payment again, under the same key
    assert (await _settle(w, token)).json()["status"] == "settling"
    assert (await _token(w, tid)).status == "settled" and _units(w) == PAID_TEN
    assert len([e for e in w.events if e.type == "A2APaymentSettled"]) == 1


@pytest.mark.parametrize("words", ["nothing was moved", "refused after a partial commit; nothing was moved", "refused (Outcome not known); nothing was moved",
                                   "refused (no funds moved)"])
async def test_a_refused_payout_is_free_again_whatever_words_that_ledger_used(world, words):
    """What became of the swap is this registry's to say: it refunded the first leg itself."""
    w = world
    token, tid = await _given(w)
    await _verify(w, token)
    w.theirs.script_path, w.theirs.script = MOVE, [w.theirs.say(403, {"message": f"fx/move: {words}"})]
    ends = (await _token(w, tid)).expires_at
    await _settle(w, token)
    auth, row = await _token(w, tid), await _row(w, tid)
    assert _units(w) == NOTHING_MOVED and len(w.own.moved("fx_swap_refund")) == 1, "control"
    assert auth.status == "consumed" and (row.state, row.swap_id) == ("open", None) and "fx/move: " in row.last_refusal
    assert auth.expires_at == ends > _now() + dt.timedelta(seconds=310), "a later end than five minutes from now stays"
    await _settle(w, token)
    assert (await _token(w, tid)).status == "settled" and _units(w) == PAID_TEN and (await _row(w, tid)).last_refusal is None


@pytest.mark.parametrize("words", [None, "refused (no funds moved)", "ledger_unavailable: the event store does not answer"])
async def test_a_payout_whose_units_did_not_come_back_is_held_and_not_paid_again(world, monkeypatch, words):
    """That ledger refused the credit, and this one the refund of the first leg: the payer's units sit in the reserve. That ledger's own words,
    which speak of its leg alone, do not say otherwise."""
    w = world
    token, tid = await _given(w)
    await _verify(w, token)
    w.theirs.cap = Decimal("4")
    if words:
        w.theirs.script_path, w.theirs.script = MOVE, [w.theirs.say(403, {"message": words})]
    w.own.script_path, w.own.script = "/api/v1/admin/fx/move", [None, w.own.say(400, {"message": "the account takes nothing now"})]
    await _settle(w, token)
    row, letter = await _row(w, tid), await _letter(w)
    assert _units(w) == (Decimal("990"), Decimal("5010"), *NOTHING_MOVED[2:]) and (letter.route_id, letter.swap_stage) == (row.swap_id, "refund")
    assert (await _token(w, tid)).status == "settling" and (row.state, bool(row.swap_id)) == ("open", True), "not back with the payer"
    w.theirs.cap = Decimal("500")
    await _settle(w, token)
    await _sweep(w)
    assert (await _token(w, tid)).status == "settling" and len(w.own.moved("fx_swap_lock")) == 1, "nothing more is taken from it"
    asked = len(w.theirs.asked)
    w.theirs.silent = httpx.ReadTimeout("no answer")
    assert (await _close(w, monkeypatch))["outcome"] == "refundable" and len(w.theirs.asked) == asked, "that ledger's word is not needed for it"
    assert (await _keeper(w))["refunded"] == 1
    await _sweep(w)
    assert (await _token(w, tid)).status == "failed" and _units(w) == NOTHING_MOVED


async def test_a_cap_lowered_after_the_promise_refuses_the_payout_and_the_payment_waits(world):
    """The other operator may lower its cap at any time: the room that was kept does not pass it."""
    w = world
    token, tid = await _given(w)
    await _verify(w, token)
    w.theirs.cap = Decimal("4")
    await _settle(w, token)
    row = await _row(w, tid)
    assert _units(w) == NOTHING_MOVED and len(w.own.moved("fx_swap_refund")) == 1
    assert (await _token(w, tid)).status == "consumed" and (row.state, row.swap_id) == ("open", None) and "the cap on this TEG's FX reserve is 4" in row.last_refusal
    w.theirs.cap = Decimal("500")
    await _settle(w, token)
    assert (await _token(w, tid)).status == "settled" and _units(w) == PAID_TEN


async def test_a_price_past_the_margin_takes_free_room_and_waits_while_the_other_side_winds_down(world, monkeypatch):
    w = world
    (token, tid), (later, other) = await _given(w), await _given(w)
    for one in (token, later):
        await _verify(w, one)
    monkeypatch.setenv("FX_FIXED_RATE_BCU_AVT", "1.8")   # 10 ECU pay out 5.53 BCU now; 5.25 are kept
    await _settle(w, token)
    paid = w.theirs.accounts[PAYEE]
    assert (await _token(w, tid)).status == "settled" and Decimal("5.52") < paid < Decimal("5.53")
    w.theirs.wind_down(_now() + dt.timedelta(hours=3))
    await _settle(w, later)
    row = await _row(w, other)
    assert (await _token(w, other)).status == "consumed" and (row.state, row.swap_id, row.swap_at) == ("open", None, None)
    assert row.last_refusal.startswith("The price moved past the margin kept for this payment, so the payment waits.") and "keeps 5.25" in row.last_refusal
    assert w.theirs.accounts[PAYEE] == paid and w.own.accounts[PAYER] == Decimal("990"), "the first leg came back"
    monkeypatch.setenv("FX_FIXED_RATE_BCU_AVT", "1.95")   # inside the margin again: 5.10
    await _settle(w, later)
    assert (await _token(w, other)).status == "settled" and w.theirs.accounts[PAYEE] > paid


async def test_a_promise_is_not_paid_in_another_unit_than_it_was_made_in(world, monkeypatch):
    """The frame's card names another unit now: the room there was kept in the old one."""
    w = world
    monkeypatch.setenv("FX_FIXED_RATE_DCU_AVT", "2")
    token, tid = await _given(w)
    await _verify(w, token)
    P, card = models.PeerRegistry, {"identity": {"registry_name": "Partner Frame", "trust_domain": BFTD}, "fees": {"settlement_currency": "DCU"},
                                    "federation": {"licence": {"network": BTD}}}
    await _write(w, P, P.trust_domain == BFTD, cached_registry_card=card)
    out = await _settle(w, token)
    row = await _row(w, tid)
    assert out.status_code in (403, 409) and "(no funds moved)" in out.json()["detail"], out.text
    assert _units(w) == NOTHING_MOVED and (await _token(w, tid)).status == "consumed" and (row.state, row.swap_id) == ("open", None)
    assert row.last_refusal and row.last_refusal in out.json()["detail"]


async def test_a_price_asked_for_a_promise_does_not_count_as_a_trade(world, monkeypatch):
    """The breaker keeps the last price a swap ran at; asking one moves nothing, so it leaves that alone."""
    w = world
    seen = []

    async def _breaker(spot, **_k):
        seen.append(spot)
    monkeypatch.setenv("FX_RATE_MODE", "pool")
    monkeypatch.setattr(ti, "_fx_breaker_check_and_update", _breaker)
    token, tid = await _given(w)
    assert seen == [] and (await _row(w, tid)).state == "open"
    await _verify(w, token)
    await _settle(w, token)
    assert (await _token(w, tid)).status == "settled" and len(seen) == 1


async def test_one_settlement_uses_its_own_reservation_and_leaves_the_others(world):
    w = world
    given = [await _given(w, amount) for amount in ("10", "20", "30")]
    for token, _tid in given:
        assert (await _verify(w, token))["valid"]
    await _settle(w, given[1][0])
    rows = [await _row(w, tid) for _token_, tid in given]
    assert [(r.state, r.reason) for r in rows] == [("open", None), ("ended", "paid"), ("open", None)]
    assert [(await _token(w, tid)).status for _token_, tid in given] == ["consumed", "settled", "consumed"]
    assert w.theirs.open_rows() == sorted((rows[0].id, rows[2].id)) and w.theirs.accounts[PAYEE] == Decimal("9.95")
    assert [m["reservation_id"] for m in w.theirs.moved("fx_swap_credit")] == [rows[1].id]


async def _own_send_under(w, monkeypatch, other, amount, key):
    """The payer's own send under the settlement's key, as it passes where the door does not refuse it (V0691 91-PC: a key of a settlement
    is taken only with the registry's mark): what stands behind that refusal."""
    from agentvault_registry.services import regulated_transfers
    with monkeypatch.context() as m:
        m.setattr(regulated_transfers, "check_settlement_key", lambda *_a: None)
        return await _ask(w, "/api/v1/teg/send", {"receiver_did": other, "amount": amount}, **{"Idempotency-Key": key})


async def test_the_settlements_own_key_is_refused_to_a_send_of_the_payers_own(world):
    w = world
    other = f"did:theprotocol:{BFTD}:other-account"
    w.theirs.accounts[other] = Decimal("0")
    token, tid = await _given(w)
    key = a2a._settlement_key(tid, (await _token(w, tid)).token_hash)
    out = await _ask(w, "/api/v1/teg/send", {"receiver_did": other, "amount": "20"}, **{"Idempotency-Key": key})
    assert out.status_code == 422 and "belongs to the settlement of a payment" in out.text, out.text
    assert _units(w) == NOTHING_MOVED and w.theirs.accounts[other] == Decimal("0") and w.theirs.open_rows() == [(await _row(w, tid)).id]


async def test_the_settlements_own_key_on_a_send_to_another_account_uses_no_kept_room(world, monkeypatch):
    """The payer holds the plain token, so it can build the key its settlement will use. A send of its own under it names no promise: it has the
    free room only, to whomever it goes, and the reservation stays."""
    w = world
    other = f"did:theprotocol:{BFTD}:other-account"
    w.theirs.accounts[other], w.theirs.cap = Decimal("0"), Decimal("53")   # 5.25 of it kept: 47.75 are free
    token, tid = await _given(w)
    assert w.theirs.room()["room"] == "47.75"
    key = a2a._settlement_key(tid, (await _token(w, tid)).token_hash)
    out = await _own_send_under(w, monkeypatch, other, "100", key)
    assert out.status_code == 409 and "the cap on this TEG's FX reserve" in out.text, out.text
    assert _units(w) == NOTHING_MOVED and w.theirs.accounts[other] == Decimal("0") and w.theirs.open_rows() == [(await _row(w, tid)).id]
    sent = await _own_send_under(w, monkeypatch, other, "20", key)
    assert sent.status_code == 200 and w.theirs.accounts[other] == Decimal("9.95"), sent.text
    assert w.theirs.open_rows() == [(await _row(w, tid)).id] and (await _token(w, tid)).status == "authorized"


async def test_an_answer_kept_for_another_send_is_never_the_payment(world, kept_answers, monkeypatch):
    """The payer used its settlement's key for a send of its own first: the settle is refused and moves nothing, the token and its room stay."""
    w = world
    other = f"did:theprotocol:{BFTD}:other-account"
    w.theirs.accounts[other] = Decimal("0")
    token, tid = await _given(w)
    key = a2a._settlement_key(tid, (await _token(w, tid)).token_hash)
    sent = await _own_send_under(w, monkeypatch, other, "10", key)
    assert sent.status_code == 200 and w.theirs.accounts[other] == Decimal("4.975"), sent.text
    assert (await _verify(w, token))["valid"]
    units = _units(w)
    await _settle(w, token)
    row = await _row(w, tid)
    assert (await _token(w, tid)).status == "consumed" and (row.state, row.swap_id) == ("open", None)
    assert _units(w) == units and units[2] == 0 and w.theirs.open_rows() == [row.id]


async def test_a_settlement_whose_process_ended_is_settled_from_its_kept_answer(world, kept_answers, monkeypatch):
    """The payout answered and nothing was written down after it: the sweep finds that answer under the settlement's key, by the request
    that named the promise, and settles the payment without another ledger being asked."""
    w = world
    monkeypatch.setenv("REDIS_URL", "redis://the-store-of-this-test")
    token, tid = await _given(w)
    await _verify(w, token)

    async def _ended(*a, **kw):
        raise RuntimeError("the process ended")
    with monkeypatch.context() as m:
        m.setattr(crr, "end", _ended)
        m.setattr(xr, "after_attempt", _ended)
        await _settle(w, token)
    row = await _row(w, tid)
    assert ((await _token(w, tid)).status, row.state) == ("settling", "open") and row.swap_id and _units(w) == PAID_TEN
    await _stale(w, tid)
    w.theirs.silent = httpx.ConnectError("refused")
    await _sweep(w)
    auth, row = await _token(w, tid), await _row(w, tid)
    assert (auth.status, auth.settlement_tx_id) == ("settled", row.swap_id) and (row.state, row.reason) == ("ended", "paid")
    assert _units(w) == PAID_TEN and w.notices == [("payment.settled", tid, "settled")]


async def test_a_payment_that_moved_nothing_is_settled_again_under_the_same_key(world, kept_answers):
    """Its route gives the key back for such an answer; the one of a payment that was made is kept, and a third settle runs nothing."""
    w = world
    token, tid = await _given(w)
    await _verify(w, token)
    w.theirs.cap = Decimal("4")   # that ledger refuses the payout, and the first leg comes back
    await _settle(w, token)
    assert (await _token(w, tid)).status == "consumed" and _units(w) == NOTHING_MOVED
    w.theirs.cap = Decimal("500")
    await _settle(w, token)
    assert (await _token(w, tid)).status == "settled" and _units(w) == PAID_TEN
    out = await _settle(w, token)
    assert out.json()["status"] == "settled" and _units(w) == PAID_TEN and len(w.theirs.moved("fx_swap_credit")) == 1, out.text


@pytest.mark.parametrize("smart_send", ["true", ""])
async def test_the_money_route_asks_the_switch_itself_and_keeps_why_a_payout_waits(world, monkeypatch, smart_send):
    """The switch may turn after the settle asked it."""
    w = world
    monkeypatch.setenv("A2A_SETTLE_VIA_SMART_SEND", smart_send)
    _plain, tid = await _given(w)
    auth = await _token(w, tid)
    monkeypatch.setenv("TREATY_A2A_MODE", "off")
    async with w.mk() as db:
        assert await a2a._settle_via_transfer(f"agent {PAYER}", PAYEE, Decimal("10"), db, message="a payment",
                                              idempotency_key=a2a._settlement_key(tid, auth.token_hash), commitment=xr.commitment(tid)) is None
    row = await _row(w, tid)
    assert _units(w) == NOTHING_MOVED and (row.state, row.swap_id) == ("open", None)
    assert "switched off on this registry" in row.last_refusal and "no funds moved" not in row.last_refusal, "the partners page shows it"


@pytest.mark.parametrize("smart_send,why", [("true", "unknown to this registry"), ("", "is not homed on a frame of a partner root this registry holds now")])
async def test_a_payment_takes_no_other_way_once_its_frame_is_no_partners(world, monkeypatch, smart_send, why):
    """The frame's row reads as one of this network now: the promise was made toward the partner's, so nothing is paid on the rails for that."""
    w = world
    monkeypatch.setenv("A2A_SETTLE_VIA_SMART_SEND", smart_send)
    _plain, tid = await _given(w)
    auth, P = await _token(w, tid), models.PeerRegistry
    await _write(w, P, P.trust_domain == BFTD, peer_type="frame", licence_state="licensed")
    said = []
    monkeypatch.setattr(a2a.logger, "error", lambda text, *a: said.append(str(text) % a if a else str(text)))
    async with w.mk() as db:
        paid = await a2a._settle_via_transfer(f"agent {PAYER}", PAYEE, Decimal("10"), db, message="a payment",
                                              idempotency_key=a2a._settlement_key(tid, auth.token_hash), commitment=xr.commitment(tid))
    assert paid is None and _units(w) == NOTHING_MOVED, "nothing is paid"
    assert len(said) == 1 and why in said[0], said
    assert (await _row(w, tid)).state == "open"


async def test_an_answer_that_was_lost_after_the_credit_is_the_payment(world):
    w = world
    token, tid = await _given(w)
    await _verify(w, token)
    w.theirs.script_path, w.theirs.script = "/api/v1/admin/fx/move", [lost_after(w.theirs)]
    await _settle(w, token)
    assert (await _token(w, tid)).status == "settled" and _units(w) == PAID_TEN and len(w.theirs.moved("fx_swap_credit")) == 1


async def _unknown(w, *, carried_out):
    """A settlement whose credit gets no answer at all; `carried_out`: that ledger made the move all the same."""
    token, tid = await _given(w)
    await _verify(w, token)
    silent = httpx.ReadTimeout("no answer")
    w.theirs.script_path, w.theirs.script = "/api/v1/admin/fx/move", [lost_after(w.theirs) if carried_out else silent, silent, silent]
    await _settle(w, token)
    return token, tid


async def _letter(w, *where):
    async with w.mk() as db:
        return (await db.execute(select(models.FxRouteDeadLetter).where(*where))).scalar_one()


async def _close(w, monkeypatch, *where):
    """An administrator closes the held swap (services/fx_held_close), with this frame's event store agreeing with its ledger."""
    from agentvault_registry.services import fx_held_close as hc
    w.looked_around = set()

    async def _store(key, around):
        w.looked_around.add(around)
        return {"answer": "recorded" if key in w.own.moves else "none"}
    monkeypatch.setattr(hc, "read_store_leg", _store)
    letter = await _letter(w, *where)
    async with w.mk() as db:
        return await hc.close_held(db, letter.id, actor="admin@example.org", reason="the payer asked for its units")


async def test_a_payout_that_never_arrived_is_closed_by_an_administrator_and_the_payer_has_its_units_back(world, monkeypatch):
    """That ledger is asked about the reservation, which gives it back: the credit did not run and cannot run any more."""
    from agentvault_registry.background_tasks.fx_router_keeper import FxRouterKeeper
    w = world
    token, tid = await _unknown(w, carried_out=False)
    rid, swap_id = (await _row(w, tid)).id, (await _row(w, tid)).swap_id
    said = await _close(w, monkeypatch)
    credit = said["evidence"]["reads"][0]["legs"]["credit"]["teg"]
    assert (said["outcome"], credit["answer"], credit["reservation_id"]) == ("refundable", "not_run", rid), said
    assert w.theirs.rows[rid].state == "closed" and (await _token(w, tid)).status == "settling", "its units are still on their way back"
    row = await _row(w, tid)
    assert (row.state, row.swap_id) == ("ended", swap_id) and row.reason.startswith(f"closed by the ledger of {BFTD}: ")
    async with w.mk() as db:
        assert (await FxRouterKeeper()._refund_held_swaps(db, 8))["refunded"] == 1
    await _sweep(w)
    auth, row = await _token(w, tid), await _row(w, tid)
    assert (auth.status, row.state, row.swap_id) == ("failed", "ended", None) and _units(w) == NOTHING_MOVED
    assert w.notices == [("payment.settlement_failed", tid, "failed")], "the payer is told at once"
    out, said = await _settle(w, token), await _verify(w, token)
    assert out.status_code == 400 and "failed" in out.json()["detail"], out.text
    assert (said["valid"], said["status"]) == (False, "failed") and _units(w) == NOTHING_MOVED, said


async def test_a_payout_whose_process_stopped_on_that_ledger_is_in_flight_for_two_minutes_and_then_returned(world, monkeypatch):
    """That ledger recorded the move and did not make it. It says so once the move can be nobody's any more."""
    from agentvault_registry.background_tasks.fx_router_keeper import FxRouterKeeper
    from agentvault_registry.services.fx_held_close import CloseRefused
    w = world
    token, tid = await _given(w)
    await _verify(w, token)
    w.theirs.script_path, w.theirs.script = "/api/v1/admin/fx/move", [w.theirs.leave_pending]
    await _settle(w, token)
    rid = (await _row(w, tid)).id
    assert (await _token(w, tid)).status == "settling" and w.theirs.rows[rid].state == "taken" and w.theirs.accounts[PAYEE] == Decimal("0")
    with pytest.raises(CloseRefused) as no:
        await _close(w, monkeypatch)
    assert (no.value.status, no.value.code) == (503, "unknown") and "in flight" in no.value.sentence
    w.theirs.rows[rid].since -= dt.timedelta(minutes=3)
    assert (await _close(w, monkeypatch))["outcome"] == "refundable"
    async with w.mk() as db:
        assert (await FxRouterKeeper()._refund_held_swaps(db, 8))["refunded"] == 1
    await _sweep(w)
    assert (await _token(w, tid)).status == "failed" and _units(w) == NOTHING_MOVED


async def test_a_payout_that_arrived_is_closed_as_made_and_settles_at_once(world, monkeypatch):
    from agentvault_registry.services.fx_held_close import CloseRefused
    w = world
    _token_, tid = await _unknown(w, carried_out=True)
    rid = (await _row(w, tid)).id
    w.theirs.rows[rid].state = "taken"   # the move is not done yet there
    with pytest.raises(CloseRefused) as no:
        await _close(w, monkeypatch)
    assert (no.value.status, no.value.code) == (503, "unknown") and "in flight" in no.value.sentence
    assert (await _letter(w)).status == "pending" and (await _row(w, tid)).state == "open"
    w.theirs.rows[rid].state = "paid"
    assert (await _close(w, monkeypatch))["outcome"] == "made"
    await _sweep(w)
    assert (await _token(w, tid)).status == "settled" and (await _letter(w)).status == "delivered" and _units(w) == CREDIT_LOST


async def test_a_refund_whose_answer_was_lost_is_closed_with_nothing_owed_at_once(world, monkeypatch):
    """Both legs on this frame's own ledger moved: there is no first leg on its way to wait for."""
    w, silent = world, httpx.ReadTimeout("no answer")
    token, tid = await _given(w)
    await _verify(w, token)
    w.theirs.cap = Decimal("4")
    w.own.script_path, w.own.script = MOVE, [lambda body: None, lost_after(w.own), silent, silent]
    await _settle(w, token)
    assert (await _letter(w)).swap_stage == "refund" and _units(w) == NOTHING_MOVED
    assert (await _close(w, monkeypatch))["outcome"] == "nothing_owed"
    await _sweep(w)
    assert (await _token(w, tid)).status == "failed" and _units(w) == NOTHING_MOVED


@pytest.mark.parametrize("first_leg", ["arrives late", "never arrives"])
async def test_a_first_leg_that_may_still_arrive_keeps_the_swap_held(world, monkeypatch, first_leg):
    """This frame's own ledger is slow with the lock in its hands: the swap gives up, and a close that finds no leg waits for five minutes. That
    ledger is not asked: no credit follows such a lock."""
    from agentvault_registry.services.fx_held_close import CloseRefused
    w, sent = world, []
    token, tid = await _given(w)
    await _verify(w, token)

    def _slow(body):
        sent.append(dict(body))
        raise httpx.ReadTimeout("no answer")
    w.own.script_path, w.own.script = MOVE, [_slow] * 3
    await _settle(w, token)
    letter, asked = await _letter(w), len(w.theirs.asked)
    assert letter.swap_stage == "lock" and _units(w) == NOTHING_MOVED
    w.theirs.silent = httpx.ReadTimeout("no answer")
    with pytest.raises(CloseRefused) as no:
        await _close(w, monkeypatch)
    again_at = letter.created_at + dt.timedelta(minutes=5)
    assert (no.value.status, no.value.code) == (425, "too_early") and again_at.isoformat(timespec="seconds") in no.value.sentence
    assert no.value.evidence["outcome"] == "too_early" and no.value.evidence["reads"], "what was read is shown"
    assert (await _letter(w)).status == "pending"
    if first_leg == "arrives late":
        assert w.own.move(sent[0]).status_code == 200 and _units(w) == LOCKED
        assert (await _close(w, monkeypatch))["outcome"] == "refundable"
        assert (await _keeper(w))["refunded"] == 1
    else:
        await _write(w, models.FxRouteDeadLetter, models.FxRouteDeadLetter.id == letter.id, created_at=_now() - dt.timedelta(seconds=301))
        assert (await _close(w, monkeypatch))["outcome"] == "nothing_owed"
    assert len(w.theirs.asked) == asked
    await _sweep(w)
    assert (await _token(w, tid)).status == "failed" and _units(w) == NOTHING_MOVED


@pytest.mark.parametrize("at", ["fx_swap_lock", "fx_swap_credit"])
async def test_that_ledgers_word_while_the_swap_runs_settles_nothing(world, at):
    """It says `paid` before the swap has ended, by the name of the very credit. The swap puts its own end on the row: refused, the payment is
    its payer's again."""
    w, heard, real = world, [], world.wire.post
    token, tid = await _given(w)
    await _verify(w, token)

    async def _post(url, *, json=None, headers=None, timeout=None):
        if url.endswith(MOVE) and json["reason"] == at and not heard:
            await _says_paid(w, tid)
            heard.append((await crr.ledger_pass())[BFTD]["paid"])
            if at == "fx_swap_lock":
                return w.own.say(400, {"message": "fx/move transfer failed: Insufficient balance"})
            w.theirs.cap = Decimal("4")
        return await real(url, json=json, headers=headers, timeout=timeout)
    w.wire.post = _post
    await _settle(w, token)
    row = await _row(w, tid)
    assert heard == [0] and _units(w) == NOTHING_MOVED
    assert (await _token(w, tid)).status == "consumed" and (row.state, row.swap_id) == ("open", None)
    w.theirs.cap = Decimal("500")
    await _settle(w, token)
    assert (await _token(w, tid)).status == "settled" and _units(w) == PAID_TEN


@pytest.mark.parametrize("first_leg", ["did not run", "ran, and its answer was lost"])
async def test_a_swap_held_at_its_first_leg_is_not_settled_by_that_ledgers_word(world, caplog, first_leg):
    """No credit followed it, so nothing was paid there under this reservation, whatever is said."""
    w, silent = world, httpx.ReadTimeout("no answer")
    token, tid = await _given(w)
    await _verify(w, token)
    w.own.script_path, w.own.script = MOVE, [silent if first_leg == "did not run" else lost_after(w.own), silent, silent]
    await _settle(w, token)
    assert (await _letter(w)).swap_stage == "lock" and w.theirs.asked_for(MOVE) == []
    await _says_paid(w, tid)
    assert (await crr.ledger_pass())[BFTD]["paid"] == 0
    await _stale(w, tid)
    await _sweep(w)
    row = await _row(w, tid)
    assert (await _token(w, tid)).status == "settling" and (row.state, bool(row.swap_id), row.told_at) == ("open", True, None)
    assert any("nothing is settled on that word" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("heard", ["before the units are back", "after"])
async def test_units_that_go_back_to_the_payer_are_not_settled_by_that_ledgers_word(world, monkeypatch, heard):
    """That ledger gave the reservation back, so an administrator returned the payer's units; then it says `paid`."""
    w = world
    token, tid = await _unknown(w, carried_out=False)
    assert (await _close(w, monkeypatch))["outcome"] == "refundable"
    if heard == "after":
        assert (await _keeper(w))["refunded"] == 1
    await _says_paid(w, tid)
    assert (await crr.ledger_pass())[BFTD]["paid"] == 0
    if heard != "after":
        assert (await _keeper(w))["refunded"] == 1
    await _sweep(w), await _sweep(w)
    auth, row = await _token(w, tid), await _row(w, tid)
    assert (auth.status, auth.settlement_tx_id, row.state, row.swap_id) == ("failed", None, "ended", None) and row.reason != "paid"
    assert _units(w) == NOTHING_MOVED and (await _letter(w)).status == "refunded"
    assert w.notices == [("payment.settlement_failed", tid, "failed")]


async def test_a_swap_closed_with_nothing_owed_is_not_settled_by_that_ledgers_word(world, monkeypatch):
    """Its process stopped before the first leg was made, so its letter reads as held at the credit. An administrator read the legs: none moved."""
    w = world
    token, tid = await _given(w)
    await _verify(w, token)
    w.own.script_path, w.own.script = MOVE, [_stop()]
    await _settle(w, token)
    await _write(w, R, R.reference == tid, swap_at=_now() - dt.timedelta(minutes=16))
    await crr.ledger_pass()
    assert (await _letter(w)).swap_stage == "credit" and (await _close(w, monkeypatch))["outcome"] == "nothing_owed"
    await _says_paid(w, tid)
    assert (await crr.ledger_pass())[BFTD]["paid"] == 0
    await _sweep(w)
    assert (await _token(w, tid)).status == "failed" and (await _row(w, tid)).reason != "paid" and _units(w) == NOTHING_MOVED


async def test_a_close_and_that_ledgers_word_at_the_same_moment_decide_one_after_the_other(world):
    """The close holds the letter when the word `paid` arrives: that one waits, and then reads what was decided."""
    w, D = world, models.FxRouteDeadLetter
    _plain, tid = await _unknown(w, carried_out=True)
    async with w.mk() as closing:
        letter = (await closing.execute(select(D).with_for_update())).scalar_one()
        letter.phase = "swap_refundable"
        await closing.flush()
        heard = asyncio.create_task(crr.ledger_pass())
        await asyncio.sleep(1)
        assert not heard.done()
        await closing.commit()
    assert (await heard)[BFTD]["paid"] == 0 and (await _row(w, tid)).state == "open" and (await _letter(w)).status == "pending"


async def test_paid_is_the_last_word_whatever_became_of_its_letter(world):
    """Two writers: the payment's own row reads paid, and an administrator closed its letter at about the same time."""
    w, D = world, models.FxRouteDeadLetter
    _plain, tid = await _unknown(w, carried_out=True)
    swap = (await _row(w, tid)).swap_id
    await _write(w, R, R.reference == tid, state="ended", reason="paid", ended_at=_now())
    await _write(w, D, D.route_id == swap, status="closed", closed_reason="by hand")
    async with w.mk() as db:
        out = await xr.reconcile(db)
    row = await _row(w, tid)
    assert (out["settled"], out["returned"]) == (1, 0) and (row.reason, row.swap_id) == ("paid", swap)
    assert (await _token(w, tid)).status == "settled"


async def test_a_payment_is_settled_by_the_name_of_its_own_credit_only(world, monkeypatch):
    """That ledger may have paid something else under the reservation, or say so."""
    from agentvault_registry.services.fx_held_close import CloseRefused
    w = world
    token, tid = await _unknown(w, carried_out=True)
    await _says_paid(w, tid, move="another-move")
    assert (await crr.ledger_pass())[BFTD]["paid"] == 0
    await _says_paid(w, tid, move="another-move")
    with pytest.raises(CloseRefused) as no:
        await _close(w, monkeypatch)
    assert (no.value.status, no.value.code) == (503, "unknown") and "names another move than that credit" in no.value.sentence
    await _sweep(w)
    assert (await _token(w, tid)).status == "settling" and (await _row(w, tid)).state == "open" and (await _letter(w)).status == "pending"
    assert (await crr.ledger_pass())[BFTD]["paid"] == 1
    await _sweep(w)
    assert (await _token(w, tid)).status == "settled" and _units(w) == CREDIT_LOST


@pytest.mark.parametrize("the_refund", ["did not run", "ran, and its answer was lost"])
async def test_a_refund_without_an_answer_is_asked_again_and_made_once(world, monkeypatch, caplog, the_refund):
    """It has the swap's own key, so it can be asked at any time, and nothing else returns these units."""
    w, silent = world, httpx.ReadTimeout("no answer")
    token, tid = await _unknown(w, carried_out=False)
    assert (await _close(w, monkeypatch))["outcome"] == "refundable"
    w.own.script_path, w.own.script = MOVE, [silent if the_refund == "did not run" else lost_after(w.own), silent, silent]
    assert await _keeper(w) == {"refunded": 0, "held": 1, "retry": 0}
    letter = await _letter(w)
    assert (letter.phase, letter.status, letter.retries) == ("swap_refundable", "pending", 1) and "outcome not known" in letter.last_error
    assert len([r for r in caplog.records if r.levelname == "ERROR" and "is not returned yet" in r.getMessage()]) == 1
    await _sweep(w)
    assert (await _token(w, tid)).status == "settling", "nobody knows yet"
    assert (await _keeper(w))["refunded"] == 1 and await _keeper(w) == {}
    await _sweep(w)
    assert (await _token(w, tid)).status == "failed" and _units(w) == NOTHING_MOVED and len(w.own.moved("fx_swap_refund")) == 1


async def test_a_refund_that_is_refused_is_asked_until_it_is_made(world, monkeypatch, caplog):
    """However often: while the reserve cannot give the units back, its operator puts that right, and the next pass returns them."""
    w = world
    token, tid = await _unknown(w, carried_out=False)
    assert (await _close(w, monkeypatch))["outcome"] == "refundable"
    w.own.held.add(RESERVE)
    for n in range(1, 8):
        assert await _keeper(w, 3) == {"refunded": 0, "held": 0, "retry": 1}
        letter = await _letter(w)
        assert (letter.phase, letter.status, letter.retries) == ("swap_refundable", "pending", n) and "was refused" in letter.last_error
        assert len([r for r in caplog.records if r.levelname == "ERROR" and "is not returned yet" in r.getMessage()]) == n // 3, "every third time"
    w.own.held.clear()
    assert (await _keeper(w, 3))["refunded"] == 1
    await _sweep(w)
    assert (await _token(w, tid)).status == "failed" and _units(w) == NOTHING_MOVED


async def _two_to_refund(w, monkeypatch):
    """Two held payouts of which only the first leg moved, closed as refundable: the keys of their refunds, the older first."""
    (_t, first), (_t2, second) = await _unknown(w, carried_out=False), await _unknown(w, carried_out=False)
    keys, D = [], models.FxRouteDeadLetter
    for tid in (first, second):
        swap = (await _row(w, tid)).swap_id
        keys.append(ti.swap_leg_keys(swap)["refund"])
        assert (await _close(w, monkeypatch, D.route_id == swap))["outcome"] == "refundable"
    w.own.asked.clear()
    return keys


async def test_a_refund_that_is_refused_does_not_hold_up_the_others(world, monkeypatch):
    """A refusal is an answer: the pass goes on to the next one."""
    w = world
    keys = await _two_to_refund(w, monkeypatch)
    w.own.script_path, w.own.script = MOVE, [w.own.say(423, {"message": "the funds of this account are held for a review"})]
    assert await _keeper(w) == {"refunded": 1, "held": 0, "retry": 1}
    assert [b["idempotency_key"] for b in w.own.asked_for(MOVE)] == keys
    assert (await _keeper(w))["refunded"] == 1 and _units(w) == NOTHING_MOVED


async def test_a_refund_that_waits_lets_the_others_through(world, monkeypatch):
    """A pass stops at the first one its ledger leaves without an answer, and the next pass begins with those asked least."""
    w, silent = world, httpx.ReadTimeout("no answer")
    keys = await _two_to_refund(w, monkeypatch)
    w.own.script_path, w.own.script = MOVE, [silent] * 3
    assert await _keeper(w) == {"refunded": 0, "held": 1, "retry": 0}
    assert {b["idempotency_key"] for b in w.own.asked_for(MOVE)} == {keys[0]}
    w.own.asked.clear()
    assert (await _keeper(w))["refunded"] == 2
    assert [b["idempotency_key"] for b in w.own.asked_for(MOVE)] == [keys[1], keys[0]]


@pytest.mark.parametrize("trouble", ["no answer", "never had it", "no route", "unreadable"])
async def test_a_payout_whose_ledger_does_not_tell_stays_held(world, monkeypatch, trouble):
    from agentvault_registry.services.fx_held_close import CloseRefused
    w = world
    _token_, tid = await _unknown(w, carried_out=False)
    if trouble == "no answer":
        w.theirs.silent = httpx.ReadTimeout("no answer")
    elif trouble == "never had it":
        w.theirs.rows.clear()
    elif trouble == "no route":
        w.theirs.has_route = False
    else:
        def _boom():
            raise RuntimeError("no database")
        monkeypatch.setattr(crr, "_session", _boom)
    with pytest.raises(CloseRefused) as no:
        await _close(w, monkeypatch)
    assert (no.value.status, no.value.code) == (503, "unknown") and "could not be read" in no.value.sentence, no.value.sentence
    assert (await _letter(w)).status == "pending" and (await _row(w, tid)).state == "open" and (await _token(w, tid)).status == "settling"


class _Stopped(BaseException):
    """The process that ran a settlement went away."""


def _stop(after=None):
    def _run(body):
        if after is not None:
            after.move(body)
        raise _Stopped()
    return _run


LOCKED = (Decimal("990"), Decimal("5010"), *NOTHING_MOVED[2:])


@pytest.mark.parametrize("ended, left", [
    ("before its first leg", (NOTHING_MOVED, "closed")),
    ("after its first leg", (LOCKED, "refunded")),
    ("with a letter that was not written", (LOCKED, "refunded")),
    ("with an error of this registry", (LOCKED, "refunded")),
    ("with an end that was not written", (NOTHING_MOVED, "closed"))])
async def test_a_settlement_that_left_no_word_is_recorded_and_an_administrator_returns_the_units(world, monkeypatch, ended, left):
    w = world
    token, tid = await _given(w)
    await _verify(w, token)
    silent = httpx.ReadTimeout("no answer")
    with monkeypatch.context() as broken:
        w.theirs.script_path = w.own.script_path = "/api/v1/admin/fx/move"
        if ended == "before its first leg":
            w.own.script = [_stop()]
        elif ended == "after its first leg":
            w.theirs.script = [_stop()]
        elif ended == "with a letter that was not written":
            async def _lost(db, **_k):
                return None   # it never raises
            w.theirs.script = [silent, silent, silent]
            broken.setattr(ti, "_record_fx_dead_letter", _lost)
        elif ended == "with an error of this registry":
            move = ti._fx_move_until_known

            async def _breaks(base, key, **leg):
                if leg["reason"] == "fx_swap_credit":
                    raise RuntimeError("an error between the legs")
                return await move(base, key, **leg)
            broken.setattr(ti, "_fx_move_until_known", _breaks)
        else:   # refused there and refunded here, and then the database was away
            real = crr._session

            def _away(body):
                broken.setattr(crr, "_session", _no_database)
                return None

            def _no_database():
                broken.setattr(crr, "_session", real)   # back for the next one
                raise OSError("no database")
            w.theirs.script = [_away]
            w.theirs.cap = Decimal("4")
        await _settle(w, token)
    row = await _row(w, tid)
    assert (await _token(w, tid)).status == "settling" and row.swap_id and row.swap_at and _units(w) == left[0]
    began = _now() - dt.timedelta(minutes=14)   # it may be running still
    await _write(w, R, R.id == row.id, swap_at=began)
    await _stale(w, tid)
    await _sweep(w)
    async with w.mk() as db:
        assert (await db.execute(select(models.FxRouteDeadLetter))).scalars().all() == []
    began = _now() - dt.timedelta(hours=5)      # the registry was away for hours
    await _write(w, R, R.id == row.id, swap_at=began)
    for _ in range(2):
        await _sweep(w)
        letter = await _letter(w)   # one, whatever is asked twice
    assert (letter.route_id, letter.phase, letter.status, letter.swap_stage, letter.created_at) == (row.swap_id, "swap_unknown", "pending", "credit", began)
    assert (letter.origin_did, letter.receiver_did, letter.amount, letter.currency, letter.cross_root) == (PAYER, PAYEE, Decimal("10"), "ECU", row.cross_root)
    assert (letter.dest_registry_id, letter.dest_teg_id) == ("registry-partner-frame", "teg-layer-partner-frame"), "named as the swap names them"
    assert (await _token(w, tid)).status == "settling" and _units(w) == left[0], "a record moves nothing"

    from agentvault_registry.background_tasks.fx_router_keeper import FxRouterKeeper
    await _close(w, monkeypatch)
    assert w.looked_around == {began}, "the legs are looked for at the time the swap began"
    async with w.mk() as db:
        await FxRouterKeeper()._refund_held_swaps(db, 5)
    assert (await _letter(w)).status == left[1] and _units(w) == NOTHING_MOVED
    await _sweep(w)
    assert (await _token(w, tid)).status == "failed" and (await _row(w, tid)).swap_id is None


async def test_a_settlement_whose_process_stopped_after_the_credit_is_settled_by_that_ledgers_word(world):
    w = world
    token, tid = await _given(w)
    await _verify(w, token)
    w.theirs.script_path, w.theirs.script = "/api/v1/admin/fx/move", [_stop(after=w.theirs)]
    await _settle(w, token)
    row = await _row(w, tid)
    await _write(w, R, R.id == row.id, swap_at=_now() - dt.timedelta(minutes=16))
    await _stale(w, tid)
    await _sweep(w)
    assert (await _letter(w)).status == "pending" and (await _token(w, tid)).status == "settling"
    assert (await crr.ledger_pass())[BFTD]["paid"] == 1
    await _sweep(w)
    assert (await _token(w, tid)).status == "settled" and (await _letter(w)).status == "delivered" and _units(w) == CREDIT_LOST


@pytest.mark.parametrize("resolved_by", ["the sweep", "a close"])
async def test_a_letter_whose_reservation_reads_paid_is_resolved_whenever_it_was_written(world, monkeypatch, resolved_by):
    """The row may read paid first: that ledger said so while the swap still asked for its answer, or the swap itself after the sweep had recorded
    it. Nothing else would end the letter then."""
    w = world
    token, tid = await _unknown(w, carried_out=True)
    row, D = await _row(w, tid), models.FxRouteDeadLetter
    assert await crr.end(row.id, crr.PAID, told=True) and (await _letter(w)).status == "pending"
    async with w.mk() as db:
        db.add(D(route_id="another-swap", origin_did=PAYER, amount=Decimal("1"), currency="ECU", parked_at_did=RESERVE, phase="swap_unknown",
                 status="pending", retries=0))
        await db.commit()
    if resolved_by == "the sweep":
        await _sweep(w)
    else:
        assert (await _close(w, monkeypatch, D.route_id == row.swap_id))["outcome"] == "made"
    letter, other = await _letter(w, D.route_id == row.swap_id), await _letter(w, D.route_id == "another-swap")
    assert (letter.status, letter.resolved_at is not None) == ("delivered", True)
    assert other.status == "pending", "a swap of no reservation is not touched"
    assert _units(w) == CREDIT_LOST


async def test_a_letter_that_was_handed_to_the_keeper_is_left_to_it(world):
    """An administrator has closed it and the units are on their way back (phase swap_refundable): only the keeper ends it."""
    w = world
    _plain, tid = await _unknown(w, carried_out=False)
    row, D = await _row(w, tid), models.FxRouteDeadLetter
    await _write(w, D, D.route_id == row.swap_id, phase="swap_refundable")
    assert await crr.end(row.id, crr.PAID, told=True)
    await _sweep(w)
    assert (await _letter(w)).status == "pending"


async def test_a_payment_whose_outcome_is_not_known_waits_and_that_ledgers_word_settles_it(world):
    w = world
    token, tid = await _unknown(w, carried_out=True)
    auth, row = await _token(w, tid), await _row(w, tid)
    assert auth.status == "settling" and row.swap_id and row.state == "open", "never failed: its payer may not pay twice"
    letter = await _letter(w)
    assert (letter.route_id, letter.phase, letter.swap_stage) == (row.swap_id, "swap_unknown", "credit")
    await _stale(w, tid)
    await _sweep(w)
    assert (await _token(w, tid)).status == "settling", "the sweep does not guess"
    out = await _settle(w, token)
    assert out.status_code == 400 and "settling" in out.json()["detail"], out.text
    assert len(w.theirs.moved("fx_swap_credit")) == 1

    said = await crr.ledger_pass()   # the licence cycle's: that ledger says paid
    assert said[BFTD]["paid"] == 1, said
    await _sweep(w)
    auth, row = await _token(w, tid), await _row(w, tid)
    assert (auth.status, auth.fx_route_id, row.state, row.reason) == ("settled", row.swap_id, "ended", "paid")
    assert w.notices == [("payment.settled", tid, "settled")] and len([e for e in w.events if e.type == "A2APaymentSettled"]) == 1
    letter = await _letter(w)
    assert (letter.status, letter.resolved_at is not None) == ("delivered", True), "what it was held for is known"


@pytest.mark.parametrize("stage", ["lock", "credit", "refund"])
@pytest.mark.parametrize("closed_as, says", [("refunded", "was refunded to the payer"), ("closed", "was closed with nothing owed")])
async def test_a_payment_whose_units_came_back_is_over_and_its_room_goes_back(world, closed_as, says, stage):
    """Also when its reservation stood open until then: the payment has ended, whichever step its swap stopped at, and that ledger hears it."""
    w = world
    token, tid = await _unknown(w, carried_out=False)
    row, D, ended_at = await _row(w, tid), models.FxRouteDeadLetter, _now() - dt.timedelta(minutes=2)
    await _write(w, D, D.route_id == row.swap_id, status=closed_as, closed_reason="read on both ledgers", resolved_at=ended_at, swap_stage=stage)
    w.own.move({"idempotency_key": "keeper", "from_did": RESERVE, "to_did": PAYER, "amount": "10", "reason": "refund"})
    assert w.theirs.open_rows() == [row.id]
    await _sweep(w)
    auth, after = await _token(w, tid), await _row(w, tid)
    assert (auth.status, auth.fx_route_id, after.state, after.swap_id, after.swap_at) == ("failed", None, "ended", None, None)
    assert after.reason == f"swap {row.swap_id} {says} (read on both ledgers)" and w.theirs.open_rows() == [] and after.told_at is not None
    assert w.notices == [("payment.settlement_failed", tid, "failed")] and _units(w) == NOTHING_MOVED
    assert (await _settle(w, token)).status_code == 400
    letter = await _letter(w)
    assert (letter.status, letter.closed_reason, letter.resolved_at) == (closed_as, "read on both ledgers", ended_at), "as it was ended"


async def test_a_payment_made_while_its_token_could_not_be_written_is_settled_from_its_reservation(world, monkeypatch):
    """The process stopped between the two: the row reads paid, the token does not. A settle asked meanwhile answers settled and pays nothing;
    without one the sweep writes it; either way once."""
    w = world
    real = xr.after_attempt

    async def _stopped(*a, **k):
        raise RuntimeError("the process stopped here")
    for asked in (True, False):
        token, tid = await _given(w)
        await _verify(w, token)
        monkeypatch.setattr(xr, "after_attempt", _stopped)
        await _settle(w, token)
        monkeypatch.setattr(xr, "after_attempt", real)
        assert (await _token(w, tid)).status == "settling" and (await _row(w, tid)).reason == "paid", "never failed"
        moved = len(w.own.moves)
        if asked:
            out = await _settle(w, token)
            assert (out.status_code, out.json()["status"]) == (200, "settled"), out.text
        else:
            await _sweep(w)
        auth, row = await _token(w, tid), await _row(w, tid)
        assert (auth.status, auth.settlement_tx_id) == ("settled", row.swap_id) and len(w.own.moves) == moved
    assert len([e for e in w.events if e.type == "A2APaymentSettled"]) == 2 == len(w.notices)


async def test_a_payment_made_after_its_token_was_given_back_is_seen_by_the_next_verify(world):
    """Its settle had stopped waiting, and the payout ran after all: the payee reads settled, and the token says so from then on."""
    w = world
    token, tid = await _given(w)
    await _verify(w, token)
    row = await _row(w, tid)
    await _write(w, R, R.id == row.id, swap_id="swap-1", swap_at=_now())
    assert await crr.end(row.id, crr.PAID, told=True, transaction_id="tx-1")
    assert (await _token(w, tid)).status == "consumed"
    said, auth = await _verify(w, token), await _token(w, tid)
    assert (said["valid"], said["status"], said["error"]) == (False, "settled", "Token status: settled"), said
    assert (auth.status, auth.settlement_tx_id, auth.fx_transaction_id) == ("settled", "swap-1", "tx-1")
    assert w.notices == [("payment.settled", tid, "settled")]


async def test_a_payment_is_recorded_once_whoever_learns_of_it(world):
    """The sweep may have settled it while its own attempt was on the way back: one receipt, one notice, one time."""
    w = world
    token, tid = await _given(w)
    await _verify(w, token)
    await _settle(w, token)
    first = await _token(w, tid)
    assert first.status == "settled"
    async with w.mk() as db:
        assert await xr.after_attempt(db, tid, paid=True, tx_id="late") == xr.SETTLED_
    again = await _token(w, tid)
    assert (again.settlement_tx_id, again.settled_at) == (first.settlement_tx_id, first.settled_at)
    assert w.notices == [("payment.settled", tid, "settled")] and len([e for e in w.events if e.type == "A2APaymentSettled"]) == 1


async def test_a_payment_whose_reservation_could_not_be_put_away_is_made_once(world, monkeypatch):
    """The units moved and the row could not be written: the payment is settled, and the sweep ends the row as paid."""
    w = world
    token, tid = await _given(w)
    await _verify(w, token)
    real, tries = crr.end, []

    async def _once_not(rid, reason, **kw):
        tries.append(reason)
        if len(tries) == 1:
            raise RuntimeError("no database")
        return await real(rid, reason, **kw)
    monkeypatch.setattr(crr, "end", _once_not)
    await _settle(w, token)
    auth, row = await _token(w, tid), await _row(w, tid)
    assert (auth.status, auth.settlement_tx_id, row.state) == ("settled", row.swap_id, "open") and tries == ["paid"] and _units(w) == PAID_TEN
    await _sweep(w)
    row = await _row(w, tid)
    assert (row.state, row.reason, row.swap_id) == ("ended", "paid", auth.settlement_tx_id) and _units(w) == PAID_TEN
    assert w.notices == [("payment.settled", tid, "settled")] and len([e for e in w.events if e.type == "A2APaymentSettled"]) == 1


async def test_held_funds_put_the_payment_back(world):
    w = world
    token, tid = await _given(w)
    await _verify(w, token)
    w.own.held.add(PAYER)
    await _settle(w, token)
    row = await _row(w, tid)
    assert (await _token(w, tid)).status == "consumed" and (row.state, row.swap_id) == ("open", None) and _units(w) == NOTHING_MOVED
    w.own.held.clear()
    await _settle(w, token)
    assert (await _token(w, tid)).status == "settled"


async def test_a_payment_whose_reservation_ends_while_it_is_settled_is_over(world, monkeypatch):
    """Between the settle's question and its payout: nothing moves, and the payer reads that it needs a new authorization."""
    w = world
    token, tid = await _given(w)
    await _verify(w, token)
    real = a2a._settle_via_transfer

    async def _ends_first(*a, **kw):
        assert await crr.end_frames([BFTD], "the treaty has ended there", told=True) == 1
        return await real(*a, **kw)
    monkeypatch.setattr(a2a, "_settle_via_transfer", _ends_first)
    assert (await _settle(w, token)).json()["status"] == "settling"
    assert (await _token(w, tid)).status == "failed" and _units(w) == NOTHING_MOVED
    assert w.notices == [("payment.settlement_failed", tid, "failed")] and w.own.moved("fx_swap_lock") == []
    assert (await _settle(w, token)).status_code == 400


async def test_a_token_that_was_decided_meanwhile_stays_as_it_was_decided(world):
    """An attempt that moved nothing reports after another act has written the token."""
    w = world
    _plain, tid = await _given(w)
    for status in ("settled", "released", "failed"):
        await _write(w, T, T.id == tid, status=status)
        async with w.mk() as db:
            assert await xr.after_attempt(db, tid) == xr.LEFT
        assert (await _token(w, tid)).status == status
    assert w.notices == [], "and nobody is told a second time"


async def test_two_settles_at_the_same_moment_pay_once(world):
    w = world
    token, tid = await _given(w)
    await _verify(w, token)
    out = await asyncio.gather(*[_settle(w, token, wait=False) for _ in range(4)])
    await _idle()
    assert sorted(o.status_code for o in out).count(200) >= 1 and all(o.status_code in (200, 400, 409) for o in out), [o.text for o in out]
    assert (await _token(w, tid)).status == "settled" and _units(w) == PAID_TEN


# --- the treaty ends -----------------------------------------------------------------------------------------------------------------------


async def test_while_the_other_side_winds_down_a_payment_authorized_before_is_still_made(world):
    w = world
    token, tid = await _given(w)
    until = (_now() + dt.timedelta(hours=3)).replace(microsecond=0)
    w.theirs.wind_down(until)
    assert (await crr.ledger_pass())[BFTD]["ok"] is True
    said = await _verify(w, token)
    assert (said["valid"], said["treaty"]) == (True, {"state": "draining", "until": until.isoformat()}), said
    assert (await _authorize(w)).status_code == 403, "no new one"
    plain_send = await _ask(w, "/api/v1/teg/send", {"receiver_did": PAYEE, "amount": "3"})
    assert plain_send.status_code == 409 and "winds down" in plain_send.text, plain_send.text
    await _settle(w, token)
    assert (await _token(w, tid)).status == "settled" and w.theirs.accounts[PAYEE] == Decimal("4.975")


async def test_while_this_side_winds_down_a_payment_authorized_before_is_still_made(world):
    w = world
    token, tid = await _given(w)
    async with w.mk() as db:
        opt_in = await fl.withdraw_partner(db, trust_domain=BTD, by=1)
        await db.commit()
    await _write(w, models.PeerRegistry, models.PeerRegistry.trust_domain == BFTD, licence_state=fl.DRAINING, licence_checked_at=_now())
    said = await _verify(w, token)
    ends = opt_in.drain_started_at + dt.timedelta(seconds=opt_in.drain_sunset_seconds)
    assert said["valid"] is True and said["treaty"]["state"] == "draining", said
    assert dt.datetime.fromisoformat(said["treaty"]["until"]) == ends
    out = await _authorize(w)
    assert out.status_code == 403 and "does not hold active now (verdict draining" in out.json()["detail"], out.text
    await _settle(w, token)
    assert (await _token(w, tid)).status == "settled"


@pytest.mark.parametrize("whose", ["this network's root", "the other root"])
async def test_a_certificate_revoked_on_either_roots_list_winds_both_sides_down_and_a_payment_authorized_before_is_still_made(world, whose):
    """Both frames read both lists. Once this network's own list revokes the certificate no new stamp can be taken: the payment keeps the one
    it was promised under."""
    w, f, t = world, world.f, int(time.time())
    token, tid = await _given(w)
    stamp = (await _token(w, tid)).cross_root
    if whose == "this network's root":
        issuer, (jws, payload) = GTD, _list(f.a, GTD, [_partner_item(f.pcert, f.terms, "revoked")], at=t - 5)
    else:
        back = {"hash": "cd" * 32, "type": fl.PARTNER, "sub_trust_domain": GTD, "state": "revoked", "iat": t - 500, "certificate": "h.p.s"}
        issuer, (jws, payload) = BTD, _list(f.b, BTD, [_item(f.bframe), back], at=t - 5)
    async with w.mk() as db:
        assert (await fl.store_verified_list(db, issuer_td=issuer, jws=jws, payload=payload))[0] is True
        out = await partner_treaty.treaty_step(db, partners=await fl.partner_roots(db, root=f.root, now_ts=t))
        await db.commit()
    assert out[BTD]["to"] == fl.TREATY_DRAINING, out
    await _write(w, models.PeerRegistry, models.PeerRegistry.trust_domain == BFTD, licence_state=fl.DRAINING, licence_checked_at=_now())
    w.theirs.wind_down(_now() + dt.timedelta(hours=3))
    await crr.ledger_pass()
    assert (await _authorize(w)).status_code == 403, "no new one"
    said = await _verify(w, token)
    assert (said["valid"], said["treaty"]["state"]) == (True, "draining"), said
    await _settle(w, token)
    auth = await _token(w, tid)
    assert (auth.status, auth.cross_root) == ("settled", stamp) and _units(w)[2] == Decimal("4.975")
    (swap,) = [e for e in w.events if e.type == "FxSwapSettled"]
    assert swap.data["cross_root"] == stamp


async def test_of_two_ends_verify_names_the_earlier_one_and_past_it_takes_no_token(world):
    w = world
    token, tid = await _given(w)
    async with w.mk() as db:
        await fl.withdraw_partner(db, trust_domain=BTD, by=1)   # this side: in days
        await db.commit()
    await _write(w, models.PeerRegistry, models.PeerRegistry.trust_domain == BFTD, licence_state=fl.DRAINING, licence_checked_at=_now())
    until = (_now() + dt.timedelta(hours=1)).replace(microsecond=0)
    w.theirs.wind_down(until)
    await crr.ledger_pass()
    assert (await _verify(w, token))["treaty"]["until"] == until.isoformat()
    await _write(w, L, L.trust_domain == BFTD, treaty_until=_now() - dt.timedelta(seconds=1))
    await _write(w, T, T.id == tid, status="authorized", consumed_at=None)
    said = await _verify(w, token)
    assert said["valid"] is False and "ended at" in said["error"] and said["status"] == "authorized", said


async def test_a_settle_after_this_sides_own_end_is_refused_as_its_verify_is(world):
    """The end has passed, and the licence cycle has not severed the treaty yet."""
    w = world
    (token, tid), (other, _tid) = await _given(w), await _given(w, "4")
    await _verify(w, token)
    async with w.mk() as db:
        row = await fl.withdraw_partner(db, trust_domain=BTD, by=1)
        row.drain_started_at -= dt.timedelta(seconds=row.drain_sunset_seconds + 1)
        await db.commit()
    await _write(w, models.PeerRegistry, models.PeerRegistry.trust_domain == BFTD, licence_state=fl.DRAINING, licence_checked_at=_now())
    said, out = await _verify(w, other), await _settle(w, token)
    assert said["valid"] is False and f"the treaty with {BTD} ended at" in said["error"], said
    assert out.status_code == 409 and out.json()["detail"] == f"{said['error']} (no funds moved)", out.text
    assert (await _token(w, tid)).status == "consumed" and _units(w) == NOTHING_MOVED
    assert (await _row(w, tid)).last_refusal == said["error"], "the partners page shows it"


async def test_this_sides_withdrawal_counts_for_a_payment_from_the_moment_it_is_made(world):
    """The frame's verdict follows with the next licence cycle; the withdrawal's own record is read at once, and names its end."""
    w = world
    (token, tid), (other, other_tid) = await _given(w), await _given(w, "4")
    async with w.mk() as db:
        row = await fl.withdraw_partner(db, trust_domain=BTD, by=1)
        await db.commit()
    ends = row.drain_started_at + dt.timedelta(seconds=row.drain_sunset_seconds)
    said = await _verify(w, token)
    assert (said["valid"], said["treaty"]["state"], dt.datetime.fromisoformat(said["treaty"]["until"])) == (True, "draining", ends), said
    await _settle(w, token)
    assert (await _token(w, tid)).status == "settled"
    paid = _units(w)
    await _verify(w, other)
    async with w.mk() as db:
        await fl.withdraw_partner(db, trust_domain=BTD, by=1, emergency=True)
        await db.commit()
    out = await _settle(w, other)
    assert out.status_code == 409 and f"the treaty with {BTD} ended at" in out.json()["detail"], out.text
    assert (await _token(w, other_tid)).status == "consumed" and _units(w) == paid, "an emergency: nothing more is paid, before the cycle severs the treaty"


@pytest.mark.parametrize("verified", [False, True])
async def test_after_the_treaty_ended_verify_says_so_and_nothing_moves(world, verified):
    w = world
    token, tid = await _given(w)
    if verified:
        assert (await _verify(w, token))["valid"]
    w.theirs.end_treaty()
    await crr.ledger_pass()
    row = await _row(w, tid)
    assert (row.state, row.reason) == ("ended", f"closed by the ledger of {BFTD}: the treaty with its frame has ended here") and row.told_at is not None
    state = "consumed" if verified else "authorized"
    said = await _verify(w, token)
    assert (said["valid"], said["status"]) == (False, state) and "the treaty with its frame has ended here" in said["error"], said
    out = await _settle(w, token)
    assert out.status_code == 409 and "has ended" in out.json()["detail"] and "(no funds moved)" in out.json()["detail"], out.text
    assert (await _token(w, tid)).status == state and _units(w) == NOTHING_MOVED


# --- the switch, and what gives the room back ------------------------------------------------------------------------------------------------


async def test_switched_off_a_verified_payment_waits_and_is_paid_once_it_is_on_again(world, monkeypatch):
    w = world
    token, tid = await _given(w)
    unverified, other = await _given(w, "20")
    await _verify(w, token)
    monkeypatch.setenv("TREATY_A2A_MODE", "off")
    out = await _settle(w, token)
    assert out.status_code == 403 and "switched off" in out.json()["detail"] and "the payment waits" in out.json()["detail"], out.text
    assert (await _token(w, tid)).status == "consumed" and _units(w) == NOTHING_MOVED
    assert "the payment waits" in (await _row(w, tid)).last_refusal, "the partners page shows why"
    assert (await _verify(w, token))["valid"] is True, "the payee's work is owed"
    said = await _verify(w, unverified)
    assert (said["valid"], said["status"]) == (False, "authorized") and "switched off" in said["error"], "no new work is taken up"

    for one in (tid, other):   # both ends come while the switch is off
        await _write(w, T, T.id == one, expires_at=_now() + dt.timedelta(seconds=30))
    await _sweep(w)
    await _write(w, T, T.id == other, expires_at=_now() - dt.timedelta(seconds=1))
    await _sweep(w)
    kept, gone = await _token(w, tid), await _token(w, other)
    assert kept.status == "consumed" and kept.expires_at > _now() + dt.timedelta(minutes=55)
    assert gone.status == "expired" and (await _row(w, other)).reason == "the payment is expired"
    assert w.theirs.open_rows() == [(await _row(w, tid)).id]

    for mode in ("closing", "on"):
        monkeypatch.setenv("TREATY_A2A_MODE", mode)
        if mode == "closing":
            assert (await _authorize(w)).status_code == 403
            await _settle(w, token)
        assert (await _token(w, tid)).status == "settled"


async def test_switched_off_a_payment_whose_room_is_gone_does_not_wait(world, monkeypatch):
    """Nothing can pay it any more, so it ends at its time."""
    w = world
    token, tid = await _given(w)
    await _verify(w, token)
    monkeypatch.setenv("TREATY_A2A_MODE", "off")
    assert await crr.end((await _row(w, tid)).id, "the treaty has ended", told=True)
    await _write(w, T, T.id == tid, expires_at=_now() - dt.timedelta(seconds=1))
    await _sweep(w)
    assert (await _token(w, tid)).status == "expired"


async def test_switched_off_a_payment_on_this_network_ends_at_its_own_time(world, monkeypatch):
    """The switch's default state costs it nothing: it is not kept past its end, and no reservation is looked for."""
    w = world
    monkeypatch.setenv("TREATY_A2A_MODE", "off")
    token, tid = await _given(w, payee=HOME_PAYEE)
    assert (await _ask(w, "/api/v1/a2a-payment/verify", {"token": token})).json()["valid"] is True
    ends = _now() + dt.timedelta(seconds=30)
    await _write(w, T, T.id == tid, expires_at=ends)
    with monkeypatch.context() as m:
        m.setattr(crr, "model", lambda: pytest.fail("a reservation is looked for"))
        async with w.mk() as db:
            assert await xr.keep_while_off(db, _now()) == 0
    await _sweep(w)
    assert (await _token(w, tid)).expires_at == ends


@pytest.mark.parametrize("how", ["release", "by-id", "settle-unsuccessful"])
async def test_a_released_payment_gives_its_room_back_here_at_once_and_there_within_a_sweep(world, how):
    w = world
    token, tid = await _given(w)
    if how == "release":
        out = await _ask(w, "/api/v1/a2a-payment/release", {"token": token})
    elif how == "by-id":
        out = await _ask(w, f"/api/v1/a2a-payment/release-by-id/{tid}")
    else:
        out = await _settle(w, token, success=False)
    assert out.status_code == 200 and out.json()["status"] == "released", out.text
    row = await _row(w, tid)
    assert (row.state, row.reason) == ("ended", "the payment was released") and w.theirs.open_rows() == [row.id]
    await _sweep(w)
    assert w.theirs.open_rows() == [] and (await _row(w, tid)).told_at is not None
    assert (await _settle(w, token)).status_code == 400 and _units(w) == NOTHING_MOVED


@pytest.mark.parametrize("over", ["failed", "released", "expired", "gone"])
async def test_a_reservation_whose_payment_is_over_ends_with_the_next_sweep(world, over):
    """However the payment ended, also where its reservation was not seen to (a process that stopped, an older version of this registry)."""
    w = world
    (_t, tid), (_t2, held) = await _given(w), await _given(w, "4")
    rid = (await _row(w, tid)).id
    if over == "gone":
        async with w.mk() as db:
            await db.execute(delete(T).where(T.id == tid))
            await db.commit()
    else:
        await _write(w, T, T.id == tid, status=over)
    await _sweep(w)
    row = await _row(w, tid)
    assert (row.state, row.reason) == ("ended", "no payment keeps it any more" if over == "gone" else f"the payment is {over}")
    assert w.theirs.open_rows() == [(await _row(w, held)).id] and w.theirs.rows[rid].state == "closed"


@pytest.mark.parametrize("verified", [False, True])
async def test_an_expired_payment_gives_its_room_back(world, verified):
    """A verified one as well: only while the switch is off does its end move on."""
    w = world
    token, tid = await _given(w)
    if verified:
        ends = (await _token(w, tid)).expires_at
        assert (await _verify(w, token))["valid"] is True
        assert (await _token(w, tid)).expires_at == ends, "a verify in good time leaves the end where it was"
    await _write(w, T, T.id == tid, expires_at=_now() - dt.timedelta(seconds=1))
    await _sweep(w)
    assert (await _token(w, tid)).status == "expired"
    row = await _row(w, tid)
    assert (row.state, row.reason) == ("ended", "the payment is expired") and w.theirs.open_rows() == []


async def test_a_release_that_loses_to_a_settle_keeps_the_reservation(world, monkeypatch):
    """The token is taken by a settle between the release's read and its write: 409, and the row stays the settle's."""
    w = world
    token, tid = await _given(w)
    real = xr.release

    async def _late(db, auth):
        await _write(w, T, T.id == tid, status="settling")
        await real(db, auth)
    monkeypatch.setattr(xr, "release", _late)
    out = await _ask(w, "/api/v1/a2a-payment/release", {"token": token})
    assert out.status_code == 409 and "settling" in out.json()["detail"], out.text
    assert (await _row(w, tid)).state == "open" and (await _token(w, tid)).status == "settling"


async def test_a_release_while_a_payout_is_on_its_way_leaves_the_reservation_to_it(world):
    """The settle gave up waiting for its own route and gave the token back; the swap started after that."""
    w = world
    token, tid = await _given(w)
    rid = (await _row(w, tid)).id
    await _write(w, R, R.id == rid, swap_id="swap-1", swap_at=_now() - dt.timedelta(minutes=16))
    out = await _ask(w, "/api/v1/a2a-payment/release", {"token": token})
    assert out.status_code == 200, out.text
    await _sweep(w)
    row = await _row(w, tid)
    assert (row.state, row.swap_id) == ("open", "swap-1") and w.theirs.open_rows() == [rid], "what it is for is not known yet"
    w.theirs.rows[rid].state, w.theirs.rows[rid].key = "paid", ti.swap_leg_keys("swap-1")["credit"]
    await crr.ledger_pass()
    await _sweep(w)
    assert (await _token(w, tid)).status == "settled" and (await _row(w, tid)).reason == "paid"


async def test_a_verify_that_loses_to_a_release_says_so(world, monkeypatch):
    w = world
    token, tid = await _given(w)
    real = crr.treaty_of

    async def _released_meanwhile(*a, **k):
        await _write(w, T, T.id == tid, status="released")
        return await real(*a, **k)
    monkeypatch.setattr(crr, "treaty_of", _released_meanwhile)
    said = await _verify(w, token)
    assert (said["valid"], said["error"]) == (False, "Token status: released"), said


# --- who may name a promise ----------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/api/v1/teg/send", "/api/v1/teg/cross-registry-transfer"])
async def test_a_promise_is_paid_by_this_registrys_own_settlement_only(world, path):
    """A payer that names its own token's reservation in a send of its own is refused, and the reservation stays."""
    w = world
    token, tid = await _given(w)
    out = await _ask(w, path, {"receiver_did": PAYEE, "amount": "10", "commitment": {"act": "a2a", "reference": tid}},
                     **{"Idempotency-Key": "my-own-key-1"})
    assert out.status_code == 403 and "Only a settlement of this registry's own" in out.text and "(no funds moved)" in out.text, out.text
    assert _units(w) == NOTHING_MOVED and (await _row(w, tid)).state == "open"
    sent = await _ask(w, path, {"receiver_did": PAYEE, "amount": "10"}, **{"Idempotency-Key": "my-own-key-2"})
    assert sent.status_code == 200, f"control: the same send without the name runs, beside the kept room: {sent.text}"
    assert w.theirs.accounts[PAYEE] == Decimal("4.975") and (await _row(w, tid)).state == "open" and len(w.theirs.open_rows()) == 1
