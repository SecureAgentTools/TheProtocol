"""V0689 89-NT: a lost answer between two networks is told as it is.

A transfer across registries: of the ledger's refusals only those that prove nothing moved are "failed". Every other one, a code nobody knows yet
among them, is "not known": a 503 with "(outcome not known)" and the transfer id, kept under the request's key and answered again. A contract act
carried to the registry that holds the contract: only a call that never left says that nothing changed.

The two-phase rail is the real one (_cross_registry_transfer_run), with the ledger answered by a script (tests/test_funds_hold_xreg_held_v0683).
"""
from __future__ import annotations

import asyncio

import httpx
import pytest
from fastapi import HTTPException

from agentvault_registry.background_tasks import leader
from agentvault_registry.routers import contracts_v2 as cv2
from agentvault_registry.routers import teg_integration as ti
from agentvault_registry.services import contract_cross_root
from agentvault_registry.services import contract_xframe as xf
from agentvault_registry.services import exchange_passport
from agentvault_registry.services import federation_license_gate
from agentvault_registry.services import payout_outcome as po
from agentvault_registry.services.idempotency import cache, durable
from tests.test_funds_hold_xreg_held_v0683 import DOWN, RECEIVER, SENDER, _Db, _Teg, rail  # noqa: F401  (rail: the two-phase rail)
from tests.test_idempotency_durable import FakeDurable
from tests.test_idempotency_kept_attempt import FakeRedis

# what the ledger's coordinator and its cross-TEG router say, per error code, and whether that proves that nothing moved
PROVEN = {
    "PREPARE_FAILED": "Failed to lock funds",
    "DECISION_NOT_KEPT": "Failed to lock funds: the debit was not written, nothing was committed",
    "REMOTE_PREPARE_FAILED": "Target TEG rejected transfer",
    "not the source": "This TEG (teg-a) is not the source TEG",
    "partner refused": "This TEG (teg-a) has no current partner teg-b (cross_teg_partner_refused): nothing moved",
}
NOT_PROVEN = {
    "PARTIAL_COMMIT": "Partial commit - manual intervention required",
    "TIMEOUT": "Transfer coordination timeout",
    "IN_FLIGHT": "transfer 0f0e0d0c-0000-4000-8000-000000000001 already in progress",
    "UNEXPECTED_ERROR": "list index out of range",
    "DB_ERROR": "could not connect to server",
    "a code nobody knows yet": "Coordinator said something new",
}


@pytest.mark.parametrize("code", sorted(PROVEN))
def test_a_refusal_that_proves_nothing_moved_is_failed(rail, code):
    out, _ = rail([(400, {"detail": PROVEN[code]})])
    assert not isinstance(out, HTTPException), (code, out.detail)
    assert out.status == "failed" and out.error_message == f"{PROVEN[code]} {po.NO_FUNDS_MOVED}"
    assert po.answer_moved_nothing(out) is True                              # the key is given back


@pytest.mark.parametrize("code", sorted(NOT_PROVEN))
def test_every_other_refusal_is_not_known_and_never_failed(rail, code):
    out, teg = rail([(400, {"detail": NOT_PROVEN[code]})])
    assert isinstance(out, HTTPException), (code, out)
    assert out.status_code == 503 and po.OUTCOME_UNKNOWN in out.detail and "transfer_id=" in out.detail, out.detail
    assert po.NO_FUNDS_MOVED not in out.detail and NOT_PROVEN[code] not in out.detail       # the ledger's words go to the log
    assert po.error_moved_nothing(out.status_code, out.detail) is False       # kept under the key, answered again
    assert po.stage_failure_outcome(httpx.Response(503, json={"detail": out.detail}), None).kind == po.HOLD     # the payouts hold


def test_a_proven_refusal_after_an_attempt_that_may_have_reached_the_ledger_is_not_known(rail):
    out, teg = rail([(503, DOWN), (400, {"detail": PROVEN["PREPARE_FAILED"]})])
    assert isinstance(out, HTTPException) and out.status_code == 503 and po.OUTCOME_UNKNOWN in out.detail, out
    assert teg.posts == ["/cross-teg/transfer", "/cross-teg/transfer"]


# ── a contract act carried to the registry that holds the contract ────────────

PROVIDER = "did:theprotocol:here:provider"


def _raised(error: Exception) -> Exception:
    """A PassportError as peer_request raises it: from inside the handling of the transport's error."""
    try:
        try:
            raise error
        except httpx.HTTPError:
            raise exchange_passport.PassportError(502, "peer 'Home' unreachable")
    except exchange_passport.PassportError as raised:
        return raised


def _carry(monkeypatch, answer, sent=None):
    async def _nothing(*a, **k):
        return None

    async def _asked(db, home, method, path, body=None, **kw):
        if sent is not None:
            sent.append(body)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(xf, "enabled", lambda: True)
    monkeypatch.setattr(contract_cross_root, "refuse_relay", _nothing)
    monkeypatch.setattr(exchange_passport, "peer_request", _asked)
    rep = {"home_registry": "Home", "provider_did": PROVIDER, "seq": 1}
    with pytest.raises(HTTPException) as said:
        asyncio.run(cv2._relay_to_home(None, rep, PROVIDER, "offer.accept", cid="ctr_far"))
    return said.value


@pytest.mark.parametrize("error", [httpx.ConnectError("refused"), httpx.ConnectTimeout("slow")])
def test_a_call_that_never_left_says_nothing_changed(monkeypatch, error):
    said = _carry(monkeypatch, _raised(error))
    assert said.status_code == 502 and "Nothing changed; try again." in said.detail, said.detail


def test_a_call_refused_before_it_was_made_says_nothing_changed(monkeypatch):
    said = _carry(monkeypatch, exchange_passport.PassportError(502, "no ACTIVE peer registry 'Home'"))
    assert "Nothing changed; try again." in said.detail


@pytest.mark.parametrize("answer", [
    _raised(httpx.ReadTimeout("no answer")), _raised(httpx.RemoteProtocolError("dropped")), RuntimeError("boom"),
    (500, {"detail": "Internal Server Error"}), (504, {"detail": "Gateway Timeout"}),
])
def test_a_lost_answer_is_not_known_and_says_that_pressing_again_counts_once(monkeypatch, answer):
    said = _carry(monkeypatch, answer)
    assert said.status_code == 502 and po.OUTCOME_UNKNOWN in said.detail and "Press again, it counts once." in said.detail, said.detail
    assert "Nothing changed" not in said.detail


def test_pressing_again_sends_the_same_key_to_the_home(monkeypatch):
    sent = []
    for _ in range(2):
        _carry(monkeypatch, _raised(httpx.ReadTimeout("no answer")), sent)
    assert len(sent) == 2 and sent[0]["idempotency_key"] == sent[1]["idempotency_key"] == "xfr-ctr_far-offer.accept"


@pytest.mark.parametrize("answer,status", [
    ((409, {"detail": "Contract is completed"}), 409),
    ((503, {"detail": "ledger_unavailable: the ledger cannot record it"}), 503),
])
def test_the_homes_own_refusal_is_passed_on(monkeypatch, answer, status):
    said = _carry(monkeypatch, answer)
    assert (said.status_code, said.detail) == (status, answer[1]["detail"])


# ── the answer of this registry's own ledger is lost: the same press asks about the same transfer ────────────────────

SCOPE = "teg.cross-registry-transfer"
CALLER = cache.agent_caller(SENDER.did)
LOST = {
    "a 500 twice": [(500, DOWN), (500, DOWN)],
    "a gateway 502 twice": [(502, DOWN), (502, DOWN)],
    "no answer twice": [(httpx.ReadTimeout("no answer"), None)] * 2,
    "a 5xx, then the ledger cannot be reached": [(503, DOWN), (httpx.ConnectError("refused"), None)],
}
DONE = (200, {"transaction_hash": "0xabc"})


class _Store(FakeRedis):
    """FakeRedis that also knows the script by which a press takes over a kept answer."""

    async def eval(self, script, numkeys, *args):
        if script == getattr(cache, "_REPEAT_LUA", None):
            self._call("repeat")
            ck, beat, seen, claim, ttl, token, beat_ttl = args
            if self._alive(ck) != seen:
                return 0
            self.data[ck] = (claim, self.now + int(ttl))
            self.data[beat] = (token, self.now + int(beat_ttl))
            return 1
        return await super().eval(script, numkeys, *args)


class _Ledger(_Teg):
    """The scripted ledger: keeps what was sent to it; a status that is an exception is raised."""

    def __init__(self, script):
        super().__init__(script)
        self.sent = []

    async def post(self, url, *a, json=None, **k):
        self.sent.append(json)
        self.posts.append(url.split("/api/v1", 1)[-1])
        status, body = self.script.pop(0)
        if isinstance(status, Exception):
            raise status
        return httpx.Response(status, json=body, request=httpx.Request("POST", url))


@pytest.fixture
def press(rail, monkeypatch):  # noqa: F811
    """press(script) -> (the answer or the HTTPException, the ledger): one request under one key, as the route runs it."""
    store = _Store()

    async def _get():
        return store
    monkeypatch.setattr(leader, "get_redis", _get)
    monkeypatch.setenv("IDEMPOTENCY_DURABLE", "off")

    async def _short(delay, *a, **k):      # the rail's backoff is skipped, the heartbeat of the key waits and lets the send go on
        await asyncio.tasks.sleep(delay if delay >= 1 else 0)
    monkeypatch.setattr(asyncio, "sleep", _short)

    def run(script, *, key="press-1", amount="1.5"):
        ledger = _Ledger(script)
        monkeypatch.setattr(ti.httpx, "AsyncClient", ledger)
        req = ti.CrossRegistryTransferRequest(receiver_did=RECEIVER, amount=amount)

        async def _go():
            attempt = await cache.begin_attempt(SCOPE, key, {**req.model_dump(mode="json"), "backend": "2pc"}, principal=CALLER)
            if attempt.replay is not None:
                return attempt.replay
            return await cache.run_kept(
                attempt, lambda: ti._cross_registry_transfer_run(req, None, "2pc", SENDER, _Db(), attempt),
                error_moved_nothing=po.error_moved_nothing, answer_moved_nothing=po.answer_moved_nothing)
        try:
            return asyncio.run(_go()), ledger
        except HTTPException as exc:
            return exc, ledger

    run.store = store
    return run


def _not_known(out):
    assert isinstance(out, HTTPException), out
    assert out.status_code == 503 and po.OUTCOME_UNKNOWN in out.detail and po.NO_FUNDS_MOVED not in out.detail, out.detail
    assert po.error_moved_nothing(out.status_code, out.detail) is False


@pytest.mark.parametrize("lost", sorted(LOST))
def test_a_lost_answer_is_not_known_and_the_same_press_asks_about_the_same_transfer(press, lost):
    first, ledger = press(list(LOST[lost]))
    _not_known(first)
    sent = ledger.sent[0]
    assert f"transfer_id={sent['transfer_id']}" in first.detail

    again, asked = press([DONE])
    assert not isinstance(again, HTTPException), again.detail
    assert again.status == "completed" and again.transfer_id == sent["transfer_id"]
    repeat = asked.sent[0]
    assert {k: repeat[k] for k in ("transfer_id", "idempotency_key", "amount", "target_agent_id", "target_teg_id", "expires_at")} == {
        k: sent[k] for k in ("transfer_id", "idempotency_key", "amount", "target_agent_id", "target_teg_id", "expires_at")}

    third, silent = press([])
    assert third["status"] == "completed" and third["transfer_id"] == sent["transfer_id"] and silent.sent == []


def test_a_press_that_never_reached_the_ledger_is_free_to_be_sent_again(press):
    refused = [(httpx.ConnectError("refused"), None)] * 2
    first, ledger = press(list(refused))
    assert isinstance(first, HTTPException) and po.NO_FUNDS_MOVED in first.detail, first
    again, asked = press([DONE])
    assert again.status == "completed" and asked.sent[0]["transfer_id"] != ledger.sent[0]["transfer_id"]


def test_a_partial_commit_is_not_known_until_the_ledger_says_that_it_is_through(press):
    first, ledger = press([(400, {"detail": NOT_PROVEN["PARTIAL_COMMIT"]})])
    _not_known(first)
    tid = ledger.sent[0]["transfer_id"]
    again, asked = press([(400, {"detail": f"transfer {tid} already in progress"})])
    _not_known(again)
    assert asked.sent[0]["transfer_id"] == tid
    through, asked = press([DONE])
    assert through.status == "completed" and through.transfer_id == tid and asked.sent[0]["transfer_id"] == tid


@pytest.mark.parametrize("refusal", [(402, {"detail": "Insufficient balance"}), (400, {"detail": PROVEN["PREPARE_FAILED"]}),
                                     (401, {"detail": "no"}), (403, {"detail": "blocked"})])
def test_a_repeat_never_says_that_nothing_moved(press, refusal):
    _not_known(press(list(LOST["a 500 twice"]))[0])
    again, asked = press([refusal])
    _not_known(again)
    assert len(asked.sent) == 1
    assert press([DONE])[0].status == "completed"      # and the key is still there to ask with


# two guards keep a refused repeat from saying that nothing moved, the rail's own and run_kept's: each is asked alone

@pytest.mark.parametrize("refusal", [(402, {"detail": "Insufficient balance"}), (400, {"detail": PROVEN["PREPARE_FAILED"]}),
                                     (401, {"detail": "no"})])
def test_the_rail_itself_calls_a_refused_repeat_not_known(press, monkeypatch, refusal):
    _not_known(press(list(LOST["a 500 twice"]))[0])

    async def _bare(attempt, run, **_):           # without run_kept's guard over it
        async with attempt.alive():
            return await run()
    monkeypatch.setattr(cache, "run_kept", _bare)
    again, asked = press([refusal])
    _not_known(again)
    assert len(asked.sent) == 1


@pytest.mark.parametrize("dispatched", [False, True])
def test_run_kept_itself_keeps_the_earlier_answer_of_a_refused_repeat(press, dispatched):
    first, _ = press(list(LOST["a 500 twice"]))
    _not_known(first)

    async def go():
        attempt = await cache.begin_attempt(SCOPE, "press-1", {**ti.CrossRegistryTransferRequest(
            receiver_did=RECEIVER, amount="1.5").model_dump(mode="json"), "backend": "2pc"}, principal=CALLER)
        assert attempt.repeat is not None

        async def _refused():                     # a rail that does say that nothing moved
            if dispatched:
                attempt.mark_dispatched()
            raise HTTPException(402, detail=f"Insufficient balance {po.NO_FUNDS_MOVED}")
        await cache.run_kept(attempt, _refused, error_moved_nothing=po.error_moved_nothing)
    with pytest.raises(HTTPException) as said:
        asyncio.run(go())
    assert (said.value.status_code, said.value.detail) == (first.status_code, first.detail)


def test_a_repeat_refused_before_it_is_sent_keeps_the_earlier_answer(press, monkeypatch):
    first, ledger = press(list(LOST["a 500 twice"]))
    _not_known(first)

    async def _over_the_limit(*a, **k):
        raise HTTPException(403, detail=f"over the daily limit {po.NO_FUNDS_MOVED}")
    with monkeypatch.context() as m:
        m.setattr(ti, "enforce_agent_spend", _over_the_limit)
        refused, asked = press([])
    assert (refused.status_code, refused.detail) == (first.status_code, first.detail) and asked.sent == []
    through, asked = press([DONE])
    assert through.status == "completed" and asked.sent[0]["transfer_id"] == ledger.sent[0]["transfer_id"]


def _threshold(monkeypatch, approvals: int):
    """The agent's own gate as it runs under enforce: the amount is above its threshold, and `approvals` asks have been approved. Gives the
    list of new asks the owner was sent."""
    from agentvault_registry import agent_authz, security
    from agentvault_registry.services import org_policy, pack_rules, spend_approvals
    left, asked = [approvals], []

    async def _policy(*a, **k):
        return False, "denied_above_approval_threshold:1 (waits for the owner)"

    async def _step_up(**k):
        if left[0]:
            left[0] -= 1
            return spend_approvals.StepUpVerdict(True, "approval_consumed:spa_1", "spa_1")
        asked.append(k["amount"])
        return spend_approvals.StepUpVerdict(False, "approval_pending:spa_2", "spa_2")

    async def _nothing(*a, **k):
        return None

    async def _no_settings(*a, **k):
        return {}
    monkeypatch.setattr(ti, "enforce_agent_spend", security.enforce_agent_spend)
    monkeypatch.setattr(agent_authz, "agent_rbac_mode", lambda: "enforce")
    monkeypatch.setattr(agent_authz, "check_spend_policy", _policy)
    monkeypatch.setattr(spend_approvals, "step_up", _step_up)
    monkeypatch.setattr(pack_rules, "hold_payment", _nothing)
    monkeypatch.setattr(org_policy, "get_org_settings", _no_settings)
    return asked


def test_an_approval_used_by_the_first_press_is_not_asked_again_for_the_same_send(press, monkeypatch):
    asked = _threshold(monkeypatch, approvals=1)
    first, ledger = press(list(LOST["a 500 twice"]))
    _not_known(first)
    assert asked == []
    through, repeat = press([DONE])
    assert through.status == "completed" and repeat.sent[0]["transfer_id"] == ledger.sent[0]["transfer_id"]
    assert asked == []                                            # no second ask, so no second push
    other, sent = press([DONE], key="press-2")                    # control: another key is another send and asks
    assert isinstance(other, HTTPException) and other.status_code == 403 and len(asked) == 1 and sent.sent == []


def test_a_repeat_that_would_pay_from_another_purse_sends_nothing(press, monkeypatch):
    from types import SimpleNamespace
    from agentvault_registry.services import spawn_anchor
    purse = [SENDER.did]

    async def _purse(db, agent, request):
        return SimpleNamespace(id=agent.id, did=purse[0]), purse[0]
    monkeypatch.setattr(spawn_anchor, "resolve_spend_purse_agent", _purse)
    first, ledger = press(list(LOST["a 500 twice"]))
    _not_known(first)
    purse[0] = "did:theprotocol:here:parent"
    again, asked = press([])
    assert (again.status_code, again.detail) == (first.status_code, first.detail) and asked.sent == []
    purse[0] = SENDER.did
    through, asked = press([DONE])                                # the key is still there for the one who paid
    assert through.status == "completed" and asked.sent[0]["transfer_id"] == ledger.sent[0]["transfer_id"]


def test_another_request_under_the_key_is_refused_while_one_is_not_known(press):
    _not_known(press(list(LOST["a 500 twice"]))[0])
    other, asked = press([], amount="2.5")
    assert other.status_code == 422 and asked.sent == []


def test_who_reads_the_key_still_reads_a_kept_answer(press):
    _not_known(press(list(LOST["a 500 twice"]))[0])
    state, answer = asyncio.run(po.stored_answer("press-1", scopes=(SCOPE,), callers=(CALLER,)))
    assert state == "held" and po.OUTCOME_UNKNOWN in answer["detail"]


def test_the_durable_copy_alone_also_asks_about_the_same_transfer(press, monkeypatch):
    copy = FakeDurable(press.store)
    monkeypatch.delenv("IDEMPOTENCY_DURABLE", raising=False)
    for name in ("get", "claim", "store", "settle", "release"):
        monkeypatch.setattr(durable, name, getattr(copy, name))
    first, ledger = press(list(LOST["a 500 twice"]))
    _not_known(first)
    press.store.data.clear()                             # what an eviction does
    again, asked = press([DONE])
    assert again.status == "completed" and asked.sent[0]["transfer_id"] == ledger.sent[0]["transfer_id"]


# ── a key the store cannot keep ──────────────────────────────────────────────────

def _copy(press, monkeypatch):
    copy = FakeDurable(press.store)
    monkeypatch.delenv("IDEMPOTENCY_DURABLE", raising=False)
    for name in ("get", "claim", "store", "settle", "release"):
        monkeypatch.setattr(durable, name, getattr(copy, name))
    return copy


def _away(press, monkeypatch, how="no connection"):
    """The store of this registry is configured and cannot be used."""
    monkeypatch.setenv("REDIS_URL", "redis://the-store-of-this-test")
    if how == "the claim fails":
        press.store.fail.add("eval")
        return

    async def _none():
        if how == "the client raises":
            raise ConnectionError("no")
        return None
    monkeypatch.setattr(leader, "get_redis", _none)


@pytest.mark.parametrize("how", ["no connection", "the client raises", "the claim fails"])
def test_a_send_whose_key_cannot_be_kept_is_not_sent(press, monkeypatch, how):
    _copy(press, monkeypatch)
    _away(press, monkeypatch, how)
    out, ledger = press([])
    assert isinstance(out, HTTPException) and out.status_code == 503 and ledger.sent == []
    assert out.detail.endswith(f"it counts once {po.NOT_SENT}.")
    assert po.NO_FUNDS_MOVED not in out.detail and po.error_moved_nothing(503, out.detail) is False
    assert po.classify(httpx.Response(503, json={"detail": out.detail}), None).kind == po.WAIT


def test_a_registry_without_a_store_sends_a_keyed_request_as_before(press, monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)

    async def _none():
        return None
    monkeypatch.setattr(leader, "get_redis", _none)
    out, ledger = press([DONE])
    assert out.status == "completed" and len(ledger.sent) == 1


@pytest.mark.parametrize("answers,said", [(list(LOST["a 500 twice"]), "lost"), ([DONE], "done")])
def test_with_the_store_away_what_the_copy_kept_answers(press, monkeypatch, answers, said):
    _copy(press, monkeypatch)
    first, ledger = press(list(answers))
    _away(press, monkeypatch)
    again, asked = press([])
    assert asked.sent == []
    if said == "lost":
        assert (again.status_code, again.detail) == (first.status_code, first.detail)
    else:
        assert again["transfer_id"] == first.transfer_id and again["status"] == "completed"


@pytest.mark.parametrize("answers", [list(LOST["a 500 twice"]), [DONE]], ids=["lost", "done"])
def test_an_answer_reaches_the_copy_although_the_store_went_away_while_the_send_ran(press, monkeypatch, answers):
    copy = _copy(press, monkeypatch)
    real = _Ledger.post

    async def _post(self, *a, **k):
        _away(press, monkeypatch)
        return await real(self, *a, **k)
    monkeypatch.setattr(_Ledger, "post", _post)
    press(list(answers))
    assert [r["state"] for r in copy.rows.values()] == ["error" if answers != [DONE] else "answer"]


def test_with_neither_readable_an_earlier_send_stays_not_known(press, monkeypatch):
    copy = _copy(press, monkeypatch)
    copy.fail.add("get")
    _away(press, monkeypatch)
    out, ledger = press([])
    assert out.status_code == 503 and po.OUTCOME_UNKNOWN in out.detail and ledger.sent == []
    assert po.NO_FUNDS_MOVED not in out.detail and po.NOT_SENT not in out.detail


def test_a_held_key_that_cannot_be_read_says_nothing_about_the_earlier_send(press, monkeypatch):
    _not_known(press(list(LOST["a 500 twice"]))[0])
    monkeypatch.setenv("REDIS_URL", "redis://the-store-of-this-test")
    press.store.fail.add("get")
    out, ledger = press([])
    assert out.status_code == 503 and po.OUTCOME_UNKNOWN in out.detail and po.NO_FUNDS_MOVED not in out.detail and ledger.sent == []


def test_a_kept_send_the_store_will_not_hand_over_answers_as_it_did(press):
    first, _ = press(list(LOST["a 500 twice"]))
    press.store.fail.add("repeat")
    again, asked = press([])
    assert (again.status_code, again.detail) == (first.status_code, first.detail) and asked.sent == []
    assert again.headers[cache.REPLAYED_HEADER] == "true"


def test_the_older_keyed_routes_follow_the_same_rule(press, monkeypatch):
    def look():
        return asyncio.run(cache.idempotency_lookup("fiat.checkout", "k-1", {"a": 1}, principal=CALLER))
    _copy(press, monkeypatch)
    assert look() == (None, None)                                       # the store is there: the key is claimed
    _away(press, monkeypatch)
    with pytest.raises(HTTPException) as refused:
        look()
    assert refused.value.status_code == 503 and po.NOT_SENT in refused.value.detail
    press.store.fail.add("get")                                          # held by another request, and unreadable
    monkeypatch.setattr(leader, "get_redis", _returns(press.store))
    with pytest.raises(HTTPException) as held:
        look()
    assert po.OUTCOME_UNKNOWN in held.value.detail and po.NO_FUNDS_MOVED not in held.value.detail
    monkeypatch.delenv("REDIS_URL")
    assert look() == (None, None)


def _returns(store):
    async def _get():
        return store
    return _get


# ── after the ledger's wait: its record is asked (V0689 89-NE) ───────────────

def _record(monkeypatch, *answers):
    """The ledger's record route: each ask gets the next of `answers`, (status, outcome) or (an exception, None); an outcome that is a dict
    is the whole body. Gives the asks as (path, headers)."""
    left, asked = list(answers), []
    monkeypatch.setenv("TEG_ADMIN_API_KEY", "the-admin-key-of-this-test")

    class _Client:
        async def get(self, url, headers=None, timeout=None):
            asked.append((url.split("/api/v1", 1)[-1], headers))
            status, outcome = left.pop(0)
            if isinstance(status, Exception):
                raise status
            body = outcome if isinstance(outcome, dict) else {"transfer_id": url.rsplit("/", 1)[-1], "outcome": outcome}
            return httpx.Response(status, json=body, request=httpx.Request("GET", url))
    monkeypatch.setattr(ti, "_get_teg_client", lambda: _Client())
    return asked


def _lost_send(press, monkeypatch, wait=-1000):
    """A press whose answer is lost; `wait` below 0 makes the send's end time lie that many seconds in the past."""
    monkeypatch.setattr(ti, "_XREG_LEDGER_WAIT_S", wait)
    first, ledger = press(list(LOST["a 500 twice"]))
    _not_known(first)
    monkeypatch.setattr(ti, "_XREG_LEDGER_WAIT_S", 300)
    return first, ledger.sent[0]


def _sends(ledger):
    return [p for p in ledger.sent if p and "target_teg_id" in p]


def test_after_the_ledgers_wait_a_send_that_arrived_answers_as_done_and_nothing_is_sent(press, monkeypatch):
    _, sent = _lost_send(press, monkeypatch)
    asked = _record(monkeypatch, (200, "arrived"))
    again, ledger = press([])
    assert not isinstance(again, HTTPException), again.detail
    assert again.status == "completed" and again.transfer_id == sent["transfer_id"] and _sends(ledger) == []
    assert asked == [(f"/cross-teg/record/{sent['transfer_id']}", {"Authorization": "Bearer the-admin-key-of-this-test"})]
    third, silent = press([])
    assert third["status"] == "completed" and third["transfer_id"] == sent["transfer_id"] and silent.sent == [] and len(asked) == 1


@pytest.mark.parametrize("said", ["nothing", "no_record"])
def test_after_the_ledgers_wait_a_send_that_moved_nothing_runs_again_under_the_same_key(press, monkeypatch, said):
    _, sent = _lost_send(press, monkeypatch)
    _record(monkeypatch, (200, said))
    again, ledger = press([DONE])
    assert not isinstance(again, HTTPException), again.detail
    assert again.status == "completed" and len(_sends(ledger)) == 1
    assert _sends(ledger)[0]["transfer_id"] != sent["transfer_id"] and again.transfer_id == _sends(ledger)[0]["transfer_id"]


@pytest.mark.parametrize("wait,answer", [
    (-5, (200, "nothing")),            # ended without a debit, but the ledger may still decide for a minute
    (-5, (200, "no_record")),
    (-1000, (200, "on_its_way")),
    (-1000, (200, "open")),
    (-1000, (404, "nothing")),         # an older ledger has no such route
    (-1000, (500, "arrived")),
    (-1000, (200, {"transfer_id": "another-send", "outcome": "arrived"})),
    (-1000, (httpx.ReadTimeout("slow"), None)),
])
def test_after_the_ledgers_wait_everything_else_keeps_the_kept_answer(press, monkeypatch, wait, answer):
    first, sent = _lost_send(press, monkeypatch, wait)
    asked = _record(monkeypatch, answer)
    again, ledger = press([])
    assert (again.status_code, again.detail) == (first.status_code, first.detail) and ledger.sent == [] and len(asked) == 1
    assert again.headers[cache.REPLAYED_HEADER] == "true"
    _record(monkeypatch, (200, "arrived"))                 # the key and the send are still there: a later press is told
    later, _ = press([])
    assert later.status == "completed" and later.transfer_id == sent["transfer_id"]


def test_a_send_that_arrived_is_booked_for_the_purse_that_paid_it(press, monkeypatch):
    from types import SimpleNamespace
    from agentvault_registry.services import spawn_anchor
    purse = [SENDER.did]

    async def _purse(db, agent, request):
        return SimpleNamespace(id=agent.id, did=purse[0]), purse[0]
    monkeypatch.setattr(spawn_anchor, "resolve_spend_purse_agent", _purse)
    _lost_send(press, monkeypatch)
    purse[0] = "did:theprotocol:here:parent"
    booked = []

    async def _booked(client, headers, agent, sender_did, *a):
        booked.append((agent.did, sender_did))

    async def _payer(self, *a, **k):
        return SimpleNamespace(scalar_one=lambda: SimpleNamespace(id=SENDER.id, did=SENDER.did))
    monkeypatch.setattr(ti, "record_two_phase_success", _booked)
    monkeypatch.setattr(_Db, "execute", _payer)
    _record(monkeypatch, (200, "arrived"))
    again, ledger = press([])
    assert not isinstance(again, HTTPException), again.detail
    assert again.status == "completed" and booked == [(SENDER.did, SENDER.did)] and ledger.sent == []


# V0691 90-SM B2: the address a ledger is paid at is asked before anything is sent. Where that asking refuses
# (test_ledger_address_90sm_db.py holds when), a first press moves nothing and a repeat stays not known.

def _refuse_the_address(monkeypatch):
    async def _no(address, trust_domain, registry_id):
        return "it is somebody else"
    monkeypatch.setattr(ti, "_why_not_that_registry", _no)
    ti._forget_shown_names()


def test_a_first_press_whose_address_is_refused_adds_no_partner_and_sends_nothing(press, monkeypatch):
    monkeypatch.setenv("PARTNER_TEGS", "[]")                      # so a partner would be added now
    ti._runtime_partner_cache.clear()
    _refuse_the_address(monkeypatch)
    out, ledger = press([])
    assert isinstance(out, HTTPException) and out.status_code == 503, out
    assert out.detail == f"{ti.NOT_ITS_OWN_NAME} {po.NO_FUNDS_MOVED}"
    assert ledger.sent == [] and ledger.posts == []


def test_the_async_rail_asks_for_the_address_too(rail, monkeypatch):  # noqa: F811
    _refuse_the_address(monkeypatch)
    out, teg = rail([], backend="async")
    assert isinstance(out, HTTPException) and out.status_code == 503, out
    assert out.detail == f"{ti.NOT_ITS_OWN_NAME} {po.NO_FUNDS_MOVED}" and teg.posts == []


def test_a_repeat_whose_address_is_refused_is_not_known(press, monkeypatch):
    first, ledger = press(list(LOST["a 500 twice"]))
    _not_known(first)
    _refuse_the_address(monkeypatch)

    async def _bare(attempt, run, **_):      # the rail's own guard, without run_kept's over it
        async with attempt.alive():
            return await run()
    monkeypatch.setattr(cache, "run_kept", _bare)
    again, silent = press([])
    _not_known(again)
    assert silent.sent == [] and f"transfer_id={ledger.sent[0]['transfer_id']}" in again.detail


def test_the_routes_leg_whose_address_is_refused_moved_nothing(monkeypatch):
    async def _no(db, registry_id, receiver_did=None):
        raise HTTPException(status_code=503, detail=f"{ti.NOT_ITS_OWN_NAME} {po.NO_FUNDS_MOVED}")
    async def _none(*a, **k):
        return None
    monkeypatch.setattr(federation_license_gate, "quarantined_registry", _none)
    monkeypatch.setattr(ti, "get_teg_token_for_agent", _none)
    monkeypatch.setattr(ti, "_peer_ledger_address", _no)
    monkeypatch.setattr(ti, "_get_teg_client", lambda: (_ for _ in ()).throw(AssertionError("the ledger was asked")))
    ok, err, credited, _tx = asyncio.run(ti._fx_route_1to1_2pc(
        None, sender_agent=SENDER, sender_did=SENDER.did, receiver_did=RECEIVER, amount="2.0", target_teg_id="teg-b",
        target_registry_id="sbx-beta", target_peer=None, memo="m"))
    assert ok is False and credited == "0" and err.nothing_moved is True and ti.NOT_ITS_OWN_NAME in str(err)


# V0691 90-SM C10: a plain refusal of the ledger's is told as one, with its own sentence and status.
@pytest.mark.parametrize("code,body,said", [
    (403, {"detail": "Not authorized to transfer from this agent"}, "Not authorized to transfer from this agent"),
    (403, {"detail": {"code": "blocked", "message": "Cross-TEG transfer refused: sender is blocked"}},
     "Cross-TEG transfer refused: sender is blocked"),
    (422, {"detail": [{"loc": ["body", "amount"], "msg": "bad"}]}, "The ledger refused the transfer."),
    (429, {"message": "Too many transfers"}, "Too many transfers"),
], ids=["403", "object", "422", "429"])
def test_a_plain_refusal_is_told_as_one(rail, code, body, said):  # noqa: F811
    out, teg = rail([(code, body)])
    assert isinstance(out, HTTPException) and out.status_code == code, out
    assert out.detail == f"{said} {po.NO_FUNDS_MOVED}" and po.error_moved_nothing(out.status_code, out.detail) is True
    assert teg.posts == ["/cross-teg/transfer"]


def test_a_429_keeps_its_retry_after():
    answer = httpx.Response(429, json={"detail": "slow down"}, headers={"Retry-After": "7"})
    assert ti._ledger_said_no(answer).headers == {"Retry-After": "7"}
    assert ti._ledger_said_no(httpx.Response(403, json={"detail": "no"}, headers={"Retry-After": "7"})).headers is None


def test_a_certificate_the_ledger_does_not_take_is_an_outage_that_moved_nothing(rail):  # noqa: F811
    out, _teg = rail([(403, {"detail": "cross_teg_transfer_refused: a transfer is started by this TEG's own frame"})])
    assert out.status_code == 503 and out.detail == f"Cross-registry transfer service unavailable {po.NO_FUNDS_MOVED}"


@pytest.mark.parametrize("code", [408, 409])
def test_a_408_or_409_proves_nothing(rail, code):  # noqa: F811
    out, _teg = rail([(code, {"detail": "still running"})])
    assert po.NO_FUNDS_MOVED not in out.detail and po.error_moved_nothing(out.status_code, out.detail) is False


def test_after_an_attempt_that_may_have_reached_the_ledger_a_refusal_stays_not_known(rail):  # noqa: F811
    out, _teg = rail([(503, DOWN), (403, {"detail": "no"})])
    _not_known(out)
