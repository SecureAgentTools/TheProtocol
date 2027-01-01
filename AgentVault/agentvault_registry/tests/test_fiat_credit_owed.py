"""§LEDGERGATE (V0599, 2026-10-11): a paid direct-flow fiat purchase whose credit did not land is OWED and retried with the
purchase's own key, never failed and forgotten; an exhausted waterfall is the partial it committed, never a failure.

Read on V0598 (fe/batch-v0598 4afe37cf; FINDINGS_2026-10-11_TEG_NONNEGATIVE_AND_OUTBOX_GATE.md §9 S3, corrected): the
webhook answers 200 at once and credits in a background task, through a private call of /admin/reward-fund with NO
Idempotency-Key and no TokensTransferred per leg; any non-200 (the ledger gate's refusal, a TEG error, AND an exhausted
waterfall whose partial legs are committed) marked the purchase failed "reward_fund_failed", for an admin replay that
would pay again in full.

  1. the worker's wait: 30 s, 1, 2, 5, then 10 min;
  2. a completed credit rides the shared rail with fiat-credit-<id>, the purchase marked owed BEFORE the call (intent
     first), then completed with its transaction and finished (FiatPurchaseSettled, the receipt);
  3. the gate's refusal is owed as ledger_unavailable, a connection failure as teg_error, both due again; past the budget
     the purchase is failed "reward_fund_failed" (the human path); nothing is finished, nothing emitted;
  4. an exhausted waterfall is failed "reward_fund_partial: ..." with its first transaction, never retried;
  5. a purchase that is not pending or processing is left alone (no credit);
  6. one worker cycle asks every due purchase with its own provider ids;
  7. the instruments: the scanner and the stuck-funds board name a partial, the board names the owed, the worker runs
     with the registry, the private call is gone, the migration is the next revision and hands owed rows to the human
     path on a downgrade.
RED on fe/batch-v0598 4afe37cf: all of them (no _credit_and_complete, no worker, no columns, no migration).
"""
from __future__ import annotations

import asyncio
import contextlib
import datetime
import inspect
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentvault_registry.background_tasks import fiat_credit_retry as fcr
from agentvault_registry.routers import fiat_onramp as fo

REFUSED = ('fund_reward failed for did:x: HTTP 503 — {"detail":"ledger_unavailable: The ledger cannot record this right '
           'now. Nothing was moved. Try again shortly.","code":"ledger_unavailable"}')
SRC = Path(__file__).resolve().parents[1]


def test_the_workers_wait():
    assert [fcr.credit_backoff_seconds(n) for n in range(0, 7)] == [30, 30, 60, 120, 300, 600, 600]


def _purchase(**kw):
    p = SimpleNamespace(id="fp-0001", status="pending", agent_did="did:theprotocol:buyer-0001", developer_id=None,
                        amount_avt=Decimal("2000"), amount_eur=Decimal("1.00"), tier_label="tier-1", anonymous_flow=False,
                        created_at=None, failure_reason=None, credit_attempts=0, credit_next_attempt_at=None,
                        avt_transfer_tx_id=None, completed_at=None, routed=False)
    for k, v in kw.items():
        setattr(p, k, v)
    return p


class _Db:
    def __init__(self, purchase):
        self.purchase, self.commits = purchase, 0

    async def get(self, _model, pid):
        return self.purchase if self.purchase is not None and pid == self.purchase.id else None

    async def commit(self):
        self.commits += 1

    async def refresh(self, _row):
        pass

    async def execute(self, *_a, **_k):      # the routed handler's two look-ups: no other row, no active partner
        return SimpleNamespace(scalar_one_or_none=lambda: None)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


@pytest.fixture()
def rig(monkeypatch):
    """The router's collaborators recorded: the session, the shared rail, the finishing steps."""
    st = SimpleNamespace(calls=[], seen_at_call=[], emitted=[], mailed=[], flare=[], prov=[], failed=[], db=None, answer=None,
                         rows=[], legs=[])

    async def rows_under(_db, refs):
        if isinstance(st.rows, Exception):
            raise st.rows
        return {ref: st.rows for ref in refs if st.rows}

    async def legs(agent, reason, rows):
        st.legs.append((agent, reason, [r["transaction_id"] for r in rows]))
    monkeypatch.setattr("agentvault_registry.services.escrow.rows_under", rows_under)
    monkeypatch.setattr("agentvault_registry.services.reward_funding._emit_leg_events", legs)

    def use(purchase, answer):
        st.db, st.answer = _Db(purchase), answer
        monkeypatch.setattr(fo, "AsyncSessionLocal", lambda: st.db)

        async def fund(_db, **kw):
            st.calls.append(kw)
            st.seen_at_call.append((purchase.status, purchase.failure_reason, st.db.commits))
            if isinstance(st.answer, Exception):
                raise st.answer
            return st.answer
        monkeypatch.setattr("agentvault_registry.services.reward_funding.fund_reward_via_waterfall", fund)

        async def emit(**kw):
            st.emitted.append(kw)

        async def mail(*a):
            st.mailed.append(a)

        async def flare(**kw):
            st.flare.append(kw)

        async def prov(**kw):
            st.prov.append(kw)
        monkeypatch.setattr(fo, "_emit", emit)
        monkeypatch.setattr(fo, "_send_purchase_email", mail)
        monkeypatch.setattr(fo, "_grant_flare", flare)
        monkeypatch.setattr(fo, "_grant_provisioning_credit", prov)
        monkeypatch.setattr(fo, "_inc_purchase_failed", lambda provider, reason: st.failed.append(reason))
        return st
    return use


def _run(pid="fp-0001"):
    async def go():
        out = await fo._credit_and_complete(pid, provider="stripe", event_id="evt_1", session_id="cs_1")
        await asyncio.sleep(0)   # the receipt mail is a created task
        return out
    return asyncio.run(go())


def test_a_completed_credit_rides_the_shared_rail_with_the_purchases_key(rig):
    p = _purchase()
    st = rig(p, {"status": "completed", "first_transaction_id": "tx-1", "funded_amount": "2000", "shortfall": "0"})
    assert _run() == "completed"
    assert st.calls == [{"target_agent_did": p.agent_did, "amount": Decimal("2000"), "reason": "fiat_purchase",
                         "reference_id": "fiat-fp-0001", "idempotency_key": "fiat-credit-fp-0001"}]
    # intent first: the purchase was owed and committed BEFORE the TEG call
    assert st.seen_at_call == [("processing", "credit_owed: in_flight", 1)]
    assert (p.status, p.avt_transfer_tx_id, p.failure_reason, p.credit_next_attempt_at) == ("completed", "tx-1", None, None)
    assert p.completed_at is not None and st.db.commits == 2
    assert [e["event_type"] for e in st.emitted] == ["FiatPurchaseSettled"]
    assert st.emitted[0]["data"]["tx_id"] == "tx-1" and st.emitted[0]["data"]["stripe_event_id"] == "evt_1"
    assert len(st.mailed) == 1 and len(st.flare) == 1 and len(st.prov) == 1


@pytest.mark.parametrize("error,why", [
    ("refused", "ledger_unavailable"),
    ("connect", "teg_error"),
])
def test_a_credit_that_did_not_land_is_owed_and_due_again(rig, error, why):
    from agentvault_registry.teg_client import TEGClientError
    p = _purchase()
    exc = TEGClientError(REFUSED) if error == "refused" else ConnectionError("Failed to connect to the TEG")
    st = rig(p, exc)
    t0 = datetime.datetime.now(datetime.timezone.utc)
    assert _run() == "processing"
    assert p.failure_reason.startswith(f"credit_owed: {why}: ") and p.credit_attempts == 1
    wait = (p.credit_next_attempt_at - t0).total_seconds()
    assert 25 <= wait <= 35, wait
    assert not st.emitted and not st.mailed and not st.flare and p.avt_transfer_tx_id is None


def test_past_the_budget_the_purchase_takes_the_human_path(rig, monkeypatch):
    from agentvault_registry.teg_client import TEGClientError
    monkeypatch.setenv("FIAT_CREDIT_MAX_ATTEMPTS", "288")
    p = _purchase(status="processing", failure_reason="credit_owed: ledger_unavailable: x", credit_attempts=287)
    st = rig(p, TEGClientError(REFUSED))
    assert _run() == "failed"
    assert (p.failure_reason, p.credit_attempts, p.credit_next_attempt_at) == ("reward_fund_failed", 288, None)
    assert st.failed == ["reward_fund_failed"] and not st.emitted


def test_an_exhausted_waterfall_is_the_partial_it_committed(rig):
    p = _purchase()
    st = rig(p, {"status": "exhausted", "first_transaction_id": "tx-part", "funded_amount": "1500", "shortfall": "500"})
    assert _run() == "failed"
    assert p.failure_reason.startswith("reward_fund_partial: funded 1500 of 2000, shortfall 500")
    assert p.avt_transfer_tx_id == "tx-part" and p.credit_next_attempt_at is None
    assert st.failed == ["reward_fund_partial"] and not st.emitted and not st.mailed


@pytest.mark.parametrize("status", ["completed", "refunded", "failed"])
def test_a_purchase_that_is_not_open_is_left_alone(rig, status):
    p = _purchase(status=status)
    st = rig(p, {"status": "completed", "first_transaction_id": "tx-x"})
    assert _run() == status
    assert st.calls == [] and st.db.commits == 0 and not st.emitted


class _Rows:
    def __init__(self, rows=None, count=0):
        self.rows, self.count = rows or [], count

    def all(self):
        return self.rows

    def scalar(self):
        return self.count


class _CycleDb:
    def __init__(self, answer):
        self.answer = answer

    async def execute(self, _stmt):
        return self.answer


def test_one_cycle_asks_every_due_purchase_with_its_own_ids(monkeypatch):
    rows = [SimpleNamespace(id="fp-a", payment_provider="stripe", provider_event_id="evt_a", provider_session_id="cs_a"),
            SimpleNamespace(id="fp-b", payment_provider=None, provider_event_id="evt_b", provider_session_id=None)]
    answers = iter([_Rows(rows=rows), _Rows(count=1)])

    @contextlib.asynccontextmanager
    async def ctx():
        yield _CycleDb(next(answers))
    monkeypatch.setattr(fcr, "get_db_context", ctx)
    calls = []

    async def credit(pid, **kw):
        calls.append((pid, kw))
        return "completed" if pid == "fp-a" else "processing"
    monkeypatch.setattr(fo, "_credit_and_complete", credit)
    w = fcr.FiatCreditRetry()
    asyncio.run(w._cycle_once())
    assert calls == [("fp-a", {"provider": "stripe", "event_id": "evt_a", "session_id": "cs_a"}),
                     ("fp-b", {"provider": "stripe", "event_id": "evt_b", "session_id": None})]
    assert w._last_stats() == {"asked_this_cycle": 2, "outcomes": {"completed": 1, "processing": 1}, "owed_now": 1}


def test_the_instruments_the_worker_and_the_migration():
    src = inspect.getsource(fo)
    assert "/api/v1/admin/reward-fund" not in src and "_fund_via_reward_waterfall(" not in src
    assert "await _credit_and_complete(purchase.id, provider=event.provider, event_id=event_id, session_id=session_id)" \
        in inspect.getsource(fo._handle_checkout_completed)
    from agentvault_registry.background_tasks import forensic_scanner
    from agentvault_registry.routers import admin_health
    assert "failure_reason LIKE 'reward_fund_partial:%'" in inspect.getsource(forensic_scanner)
    board = inspect.getsource(admin_health)
    assert "failure_reason LIKE 'reward_fund_partial:%'" in board and 'cls="paid_credit_owed"' in board
    from agentvault_registry import main
    m = inspect.getsource(main)
    assert "await get_fiat_credit_retry().start()" in m and "lambda: get_fiat_credit_retry().stop()" in m
    text = (SRC / "alembic" / "versions" / "0189_fiat_credit_owed.py").read_text()
    assert 'revision = "0189_fiat_credit_owed"' in text and 'down_revision = "0188_genesis_grant_owed"' in text
    assert "SET status = 'failed', failure_reason = 'reward_fund_failed'" in text and len("0189_fiat_credit_owed") <= 32


# 92-UK2: what the ledger already booked for a purchase is not sent again, and an admin's replay takes the purchase's own path

def _row(amount, *, age_s=3600, tx="tx-9"):
    at = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=age_s)).isoformat()
    return {"amount": amount, "transaction_id": tx, "at": at, "sender": "did:theprotocol:teg_system_treasury",
            "receiver": "did:theprotocol:buyer-0001", "attached_message": "ref:fiat-fp-0001|via:treasury",
            "type": "reward_fund_treasury", "status": "completed"}


def test_a_credit_the_ledger_already_booked_is_finished_and_not_sent_again(rig):
    p = _purchase(status="pending")
    st = rig(p, {"status": "completed", "first_transaction_id": "tx-second"})
    st.rows = [_row("2000.0000000000")]
    assert _run() == "completed"
    assert st.calls == [] and p.avt_transfer_tx_id == "tx-9"
    assert st.legs == [(p.agent_did, "fiat_purchase", ["tx-9"])], "a credit whose answer got lost gets its history line"
    assert [e["event_type"] for e in st.emitted] == ["FiatPurchaseSettled"]


def test_a_part_booked_long_ago_is_a_partial_and_nothing_more_is_sent(rig):
    p = _purchase(status="processing")
    st = rig(p, {"status": "completed"})
    st.rows = [_row("500")]
    assert _run() == "failed"
    assert st.calls == [] and p.failure_reason.startswith("reward_fund_partial: funded 500 of 2000, shortfall 1500"), p.failure_reason


def test_a_part_booked_a_moment_ago_waits_for_its_rest(rig):
    p = _purchase(status="processing")
    st = rig(p, {"status": "completed"})
    st.rows = [_row("500", age_s=5)]
    assert _run() == "processing"
    assert st.calls == [] and p.failure_reason.startswith("credit_owed: "), p.failure_reason


def test_rows_that_cannot_be_read_send_nothing(rig):
    p = _purchase(status="processing")
    st = rig(p, {"status": "completed"})
    st.rows = RuntimeError("no whole answer")
    assert _run() == "processing"
    assert st.calls == [] and p.credit_next_attempt_at is not None


def _routed(**kw):
    base = dict(routed=True, agent_did=None, anonymous_flow=True, refunded_at=None, customer_email="a@example.org",
                stripe_session_id="cs_1", stripe_payment_intent_id="pi_1", stripe_event_id="evt_1", payment_provider="stripe",
                provider_event_id="evt_1", provider_session_id="cs_1", provider_payment_id="pi_1",
                target_operator_registry_name="nt-operator", target_operator_did="did:theprotocol:op-0001",
                status="processing", cross_teg_correlation_id=None, operator_callback_status=None)
    base.update(kw)
    return _purchase(**base)


def _direct(**kw):
    return _routed(**{"routed": False, "agent_did": "did:theprotocol:buyer-0001", "anonymous_flow": False,
                      "target_operator_registry_name": None, "target_operator_did": None, **kw})


@pytest.fixture()
def replay(rig, monkeypatch):
    """An admin's replay of one row: which handler starts, and what it finds on the row."""
    def press(purchase, *, this_registry="mainframe"):
        rig(purchase, {"status": "completed"})
        seen = []

        def handler(name):
            async def run(event):
                seen.append((name, purchase.failure_reason, event.metadata.get("operator_did")))
            return run
        monkeypatch.setattr(fo, "_handle_checkout_completed", handler("direct"))
        monkeypatch.setattr(fo, "_handle_routed_settle", handler("routed"))
        monkeypatch.setattr(fo, "_operator_registry_self_name", lambda: this_registry)
        asyncio.run(fo.admin_replay_purchase(purchase.id, db=fo.AsyncSessionLocal(), admin=SimpleNamespace(id=1)))
        return seen
    return press


def test_a_replay_of_a_routed_purchase_takes_the_routed_path(replay):
    seen = replay(_routed(status="pending"))
    assert [s[0] for s in seen] == ["routed"], seen
    assert seen[0][2] == "did:theprotocol:op-0001"


def test_a_replay_of_a_direct_purchase_takes_the_direct_path(replay):
    assert [s[0] for s in replay(_direct(status="failed", failure_reason="reward_fund_failed"))] == ["direct"]


@pytest.mark.parametrize("reason", [None, "cross_teg_fund_error: the process went away"])
def test_a_routed_replay_of_a_send_that_may_have_left_is_a_resume(replay, reason):
    seen = replay(_routed(status="processing", failure_reason=reason))
    assert seen[0][1].startswith(fo.UNCERTAIN_FUND_PREFIXES), seen


def test_a_routed_replay_keeps_what_the_row_knows_of_an_uncertain_send(replay):
    seen = replay(_routed(failure_reason="cross_teg_fund_5xx_pending_retry: 503 Peer TEG unreachable"))
    assert seen[0][1] == "cross_teg_fund_5xx_pending_retry: 503 Peer TEG unreachable"


@pytest.mark.parametrize("make", [_routed, _direct])
def test_a_refunded_purchase_is_not_replayed(replay, make):
    p = make(status="failed", refunded_at=datetime.datetime.now(datetime.timezone.utc))
    with pytest.raises(fo.HTTPException) as e:
        replay(p)
    assert e.value.status_code == 400 and "refunded" in str(e.value.detail), e.value.detail
    assert p.status == "failed"


def test_the_operator_does_not_replay_a_routed_purchase(replay):
    with pytest.raises(fo.HTTPException) as e:
        replay(_routed(), this_registry="nt-operator")
    assert e.value.status_code == 400 and "mainframe" in str(e.value.detail).lower(), e.value.detail


def test_a_purchase_being_credited_now_is_not_replayed(replay):
    due = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=200)
    with pytest.raises(fo.HTTPException) as e:
        replay(_direct(status="processing", failure_reason="credit_owed: in_flight", credit_next_attempt_at=due))
    assert e.value.status_code == 409


@pytest.mark.parametrize("reason,refunds", [("cross_teg_fund_uncertain: replayed by an administrator", 0), (None, 1)])
def test_an_inactive_partner_refunds_only_what_never_left(rig, monkeypatch, reason, refunds):
    p = _routed(failure_reason=reason, status="processing", provider_event_id=None, stripe_event_id=None)
    rig(p, {"status": "completed"})
    asked = []

    async def refund(*a):
        asked.append(a)
        return "re_1"
    monkeypatch.setattr(fo, "_refund_stripe_payment_intent", refund)
    event = SimpleNamespace(provider="stripe", provider_event_id="evt_2", provider_session_id="cs_1",
                            provider_payment_id="pi_1", metadata={"fiat_purchase_id": p.id, "operator_did": "did:theprotocol:op-0001"})
    asyncio.run(fo._handle_routed_settle(event))
    assert len(asked) == refunds, asked
    assert p.status == ("failed" if refunds else "processing")


# ---- 92-UK2: a settled routed purchase stays settled -----------------------------------------------------------------------

def _late_event(p, event_id="evt_9"):
    return SimpleNamespace(provider="stripe", provider_event_id=event_id, provider_session_id="cs_1", provider_payment_id="pi_1",
                           metadata={"fiat_purchase_id": p.id, "operator_did": "did:theprotocol:op-0001"})


def _refunds(monkeypatch):
    asked = []

    async def refund(*a):
        asked.append(a)
        return "re_1"
    monkeypatch.setattr(fo, "_refund_stripe_payment_intent", refund)
    return asked


@pytest.mark.parametrize("state", [{"status": "completed"}, {"status": "refunded"},
                                   {"status": "failed", "refunded_at": datetime.datetime(2026, 12, 1)}])
def test_a_late_event_leaves_a_settled_routed_purchase_alone(rig, monkeypatch, state):
    p = _routed(provider_event_id=None, stripe_event_id=None, **state)
    st = rig(p, {"status": "completed"})
    asked = _refunds(monkeypatch)
    before = dict(vars(p))
    asyncio.run(fo._handle_routed_settle(_late_event(p)))
    assert vars(p) == before and not asked and st.db.commits == 0, (p, asked)


def test_a_routed_purchase_whose_units_left_is_never_refunded(rig, monkeypatch):
    p = _routed(provider_event_id=None, stripe_event_id=None, cross_teg_correlation_id="fp-0001")
    rig(p, {"status": "completed"})
    asked = _refunds(monkeypatch)
    asyncio.run(fo._handle_routed_settle(_late_event(p)))
    assert not asked and p.status == "processing", (p.status, asked)


@pytest.mark.parametrize("acked,status", [(True, "completed"), (False, "processing")])
def test_a_routed_settle_that_sends_keeps_no_reason_from_an_earlier_try(rig, monkeypatch, acked, status):
    p = _routed(provider_event_id=None, stripe_event_id=None, stripe_payment_intent_id="pi_1",
                failure_reason="cross_teg_fund_uncertain: replayed by an administrator", requested_developer_name=None,
                requested_agent_name=None, operator_callback_attempts=0)
    st = rig(p, {"status": "completed"})
    found = iter([None, SimpleNamespace(name="nt-operator"), SimpleNamespace(id=1)])   # the event's row, the partner, the admin

    async def execute(*_a, **_k):
        value = next(found)
        return SimpleNamespace(scalar_one_or_none=lambda: value)
    st.db.execute = execute

    async def fund(**kw):
        return {"status": "completed", "correlation_id": "fp-0001"}

    async def callback(**kw):
        return acked, "" if acked else "no answer"
    monkeypatch.setattr("agentvault_registry.routers.teg_integration.cross_teg_treasury_fund", fund)
    monkeypatch.setattr(fo, "_post_operator_callback", callback)
    asyncio.run(fo._handle_routed_settle(_late_event(p)))
    assert (p.status, p.failure_reason, p.cross_teg_correlation_id) == (status, None, "fp-0001"), p


# ---- 92-UK2: the operator's half asks the ledger's rows before it pays ------------------------------------------------------

BUYER = "did:theprotocol:buyer-0001"


def _paid_to(who):
    return [{"transaction_id": "tx-paid", "receiver": who, "amount": "2000", "attached_message": "ref:fp-0001",
             "type": "treasury_fiat_purchase", "status": "completed"}]


@pytest.fixture()
def till(rig, monkeypatch):
    """The operator's ledger as its treasury route sees it: what was posted to it."""
    st = rig(None, {"status": "completed"})
    st.posts = []

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None, json=None):
            st.posts.append((url, headers, json))
            return SimpleNamespace(status_code=200, json=lambda: {"transaction_id": "tx-new"}, text="")

        async def get(self, url, headers=None):
            return SimpleNamespace(status_code=200, json=lambda: {"status": "completed"}, text="")
    monkeypatch.setattr(fo.httpx, "AsyncClient", _Client)
    st.client = _Client
    return st


def _operator_row():
    return _routed(agent_did=BUYER, anonymous_flow=False, developer_id=None, mainframe_fiat_purchase_id="mf-1",
                   status="processing", requested_developer_name=None, requested_agent_name=None)


@pytest.mark.parametrize("rows,posts,tx", [(_paid_to(BUYER), 0, "tx-paid"), ([], 1, "tx-new"),
                                           (_paid_to("did:theprotocol:the-operators-treasury"), 1, "tx-new")])
def test_the_operator_pays_a_purchase_the_ledger_holds_no_payment_of(till, rows, posts, tx):
    till.rows, p = rows, _operator_row()
    asyncio.run(fo._operator_settle_routed_purchase(_Db(p), p, {}, source="test"))
    assert (len(till.posts), p.status, p.avt_transfer_tx_id) == (posts, "completed", tx), (till.posts, p)


def test_the_operator_pays_nothing_while_the_ledgers_rows_cannot_be_read(till):
    till.rows, p = RuntimeError("no answer"), _operator_row()
    with pytest.raises(fo.HTTPException) as e:
        asyncio.run(fo._operator_settle_routed_purchase(_Db(p), p, {}, source="test"))
    assert e.value.status_code == 503 and not till.posts and p.status == "processing", (e.value, till.posts, p.status)


@pytest.mark.parametrize("rows,posts,tx", [(_paid_to(BUYER), 0, "tx-paid"), ([], 1, "tx-new")])
def test_the_local_reconciler_asks_the_rows_and_sends_under_the_purchases_key(till, monkeypatch, rows, posts, tx):
    from agentvault_registry.background_tasks import fiat_routed_local_reconciler as rec
    till.rows, p = rows, _operator_row()
    monkeypatch.setenv("MAINFRAME_PROXY_URL", "https://mainframe.example")
    monkeypatch.setenv("FEDERATION_LICENSE_KEY", "licence")
    monkeypatch.setattr(rec.peer_reader, "client", lambda *a, **k: till.client())

    @contextlib.asynccontextmanager
    async def context():
        yield _Db(p)
    monkeypatch.setattr(rec, "get_db_context", context)
    monkeypatch.setattr(rec.httpx, "AsyncClient", till.client)
    asyncio.run(rec.FiatRoutedLocalReconciler()._reconcile_one(p))
    assert (len(till.posts), p.status, p.avt_transfer_tx_id) == (posts, "completed", tx), (till.posts, p)
    assert all(h["Idempotency-Key"] == "fiat-routed-fp-0001" for _u, h, _b in till.posts), till.posts
