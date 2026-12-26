"""V0684 83-EA: what the liability gate is asked, by the routes that ask it, and what an announcement may carry.

- A contract's creation (v2 and legacy) and an engagement ask under a reference of their own request: one confirmation
  is asked for one request, and a request on other terms is asked under another reference.
- A payment sent without an Idempotency-Key asks under a reference made from its request, so its retry cites the
  confirmation the first attempt asked (a reference drawn at random never matched any retry).
- A payment that already succeeded (the same key, body and caller) gets its kept answer and asks nobody again; reading
  that answer claims nothing.
- The gate is asked about the amount the payment token will hold (rounded as the token is), not the request's text.
- The facts a confirmation is compared over (the unit, the counterparty and its home) are text or null.
- An announcement's comparable facts are plain values; one an older registry stored that the pending read cannot carry
  never turns that read into an error.
- An announcement is kept per agent: another agent announcing under the same reference keeps its own.
- An announcement keeps the facts it stated apart from the ones it left out (an explicit "no counterparty").

RED on fe0bba062 (BASE): every test here but the controls named in their docstrings.
"""
from __future__ import annotations

import asyncio
import importlib
import json
import math
import types
from decimal import Decimal

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

ctr = importlib.import_module("agentvault_registry.routers.contracts_v2")
legacy = importlib.import_module("agentvault_registry.routers.contracts")
anchor = importlib.import_module("agentvault_registry.services.spawn_anchor")
liab = importlib.import_module("agentvault_registry.services.liability")
L = importlib.import_module("agentvault_registry.routers.liability")

PRINCIPAL = "did:theprotocol:sbx-alpha:principal-0000"
HAND = "did:theprotocol:sbx-alpha:hand-0000"
OTHER = "did:theprotocol:sbx-alpha:other-0000"
PAYER = "did:theprotocol:sbx-alpha:payer-0000"
PAYEE = "did:theprotocol:sbx-alpha:payee-0000"
MID = "lm_0000000000000000000000000000000000000001"


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class _Asked(Exception):
    """The gate was asked: the route stops there."""


@pytest.fixture
def gate_refs(monkeypatch):
    """The references the liability gate is asked under; a hand acts for PRINCIPAL, so the routes ask the gate."""
    refs = []

    async def _gate(db, agent_did, needed, **kw):
        refs.append(kw.get("action_ref"))
        raise _Asked()

    async def _resolve(db, agent, request):
        return (types.SimpleNamespace(did=PRINCIPAL), PRINCIPAL) if agent.did == HAND else (agent, agent.did)

    async def _load_card(db, did):
        return {}, "provider", None, None

    async def _load_engagement(db, did):
        return {"terms": {}}, "provider"

    monkeypatch.setattr(anchor, "resolve_spend_purse_agent", _resolve)
    monkeypatch.setattr(liab, "check_liability_gate", _gate)
    monkeypatch.setattr(liab, "presence_from_request", lambda request: None)
    monkeypatch.setattr(ctr, "_require_enabled", lambda: None)
    monkeypatch.setattr(ctr, "_load_card", _load_card)
    monkeypatch.setattr(ctr, "_load_engagement", _load_engagement)
    monkeypatch.setattr(ctr, "_engagement_to_draft",
                        lambda eng, did: {"title": "a service", "total_amount": "5", "contract_type": "service"})
    return refs


def _hand():
    return types.SimpleNamespace(did=HAND, id=1)


def _create_v2(**kw):
    body = ctr.ContractCreateIn(**{"title": "t", "contract_type": "work_order", "total_amount": "7",
                                   "provider_did": OTHER, **kw})
    with pytest.raises(_Asked):
        _run(ctr.create_contract_v2(body, None, agent=_hand(), db=None))


def _engage(**kw):
    with pytest.raises(_Asked):
        _run(ctr.engage_agent(OTHER, ctr.EngageIn(**kw), None, agent=_hand(), db=None))


def _create_legacy(**kw):
    body = legacy.ContractCreate(**{"client_agent_did": HAND, "scope_description": "build the parser, tested",
                                    "source_code_repo_url": "https://git.example/repo", "source_code_branch": "main",
                                    "acceptance_criteria": {"tests": "pass"}, "payment_amount": 40, **kw})
    with pytest.raises(_Asked):
        _run(legacy.create_contract(body, None, db=None, current_agent=_hand()))


# ── a contract's creation and an engagement: one reference per request ──────────────────────────────────────────────

def test_a_v2_create_on_other_terms_asks_under_another_reference(gate_refs):
    _create_v2()
    _create_v2()                                   # the same request again: its retry
    _create_v2(total_amount="70")
    _create_v2(terms={"deliverable": "another"})
    same, retry, more, other_terms = gate_refs
    assert same == retry
    assert len({same, more, other_terms}) == 3
    assert all(r.startswith("contract-create:") and len(r) <= 128 for r in gate_refs)


def test_an_amount_written_another_way_is_the_same_create(gate_refs):
    """Control (green on BASE as well): one amount, two spellings, one request."""
    _create_v2(total_amount="7")
    _create_v2(total_amount="7.0")
    assert gate_refs[0] == gate_refs[1]


def test_an_engagement_on_other_terms_asks_under_another_reference(gate_refs):
    _engage(total_amount="5")
    _engage(total_amount="5")
    _engage(total_amount="50")
    _engage(total_amount="5", deadline_seconds=3600)
    same, retry, more, later = gate_refs
    assert same == retry
    assert len({same, more, later}) == 3
    assert all(r.startswith("contract-engage:") and len(r) <= 128 for r in gate_refs)


def test_a_legacy_create_on_other_terms_asks_under_another_reference(gate_refs):
    _create_legacy()
    _create_legacy()
    _create_legacy(payment_amount=400)
    _create_legacy(source_code_branch="another")
    same, retry, more, branch = gate_refs
    assert same == retry
    assert len({same, more, branch}) == 3
    assert all(r.startswith("contract-create:") and len(r) <= 128 for r in gate_refs)


# ── a payment: its reference, its kept answer, its amount ────────────────────────────────────────────────────────────

class _Redis:
    """The few calls of a Redis these routes make, in memory."""
    def __init__(self):
        self.kv, self.sets = {}, {}

    async def ping(self):
        return True

    async def get(self, k):
        return self.kv.get(k)

    async def set(self, k, v, ex=None, nx=False, **kw):
        if nx and k in self.kv:
            return None
        self.kv[k] = v
        return True

    async def setex(self, k, ttl, v):
        self.kv[k] = v
        return True

    async def delete(self, *ks):
        for k in ks:
            self.kv.pop(k, None)

    async def incr(self, k):
        self.kv[k] = int(self.kv.get(k) or 0) + 1
        return self.kv[k]

    async def expire(self, k, s):
        return True

    async def scard(self, k):
        return len(self.sets.get(k, ()))

    async def spop(self, k):
        s = self.sets.get(k)
        return s.pop() if s else None

    async def sadd(self, k, *m):
        self.sets.setdefault(k, set()).update(m)

    async def smembers(self, k):
        return set(self.sets.get(k, ()))

    async def srem(self, k, *m):
        self.sets.get(k, set()).difference_update(m)


@pytest.fixture
def pay(monkeypatch):
    """The authorize route up to the liability gate: the gate records what it is asked and refuses (403)."""
    from agentvault_registry.routers import a2a_payment as ap
    from tests._doubles import no_partner_frames
    redis = _Redis()
    asked = []
    no_partner_frames(monkeypatch)

    async def no_gate(*a, **k):
        return None

    async def refuse(db, did, needed, **kw):
        asked.append(kw)
        raise HTTPException(403, detail="Liability mandate required for 'a2a.pay' (presence_required)")

    async def get_redis():
        return redis
    monkeypatch.setenv("IDEMPOTENCY_DURABLE", "off")
    monkeypatch.setattr("agentvault_registry.background_tasks.leader.get_redis", get_redis)
    monkeypatch.setattr(ap._rb, "gate", no_gate)
    monkeypatch.setattr(ap._ep, "gate", no_gate)
    monkeypatch.setattr(liab, "check_liability_gate", refuse)

    def authorize(amount="60", key=None, caller=PAYER, payee=PAYEE):
        req = ap.AuthorizeRequest(target_agent_did=payee, amount=amount)
        return _run(ap.authorize_payment(req, types.SimpleNamespace(headers={}),
                                         current_agent=types.SimpleNamespace(did=caller, id=1), db=None,
                                         idempotency_key=key, liability_mandate=MID))
    return types.SimpleNamespace(ap=ap, redis=redis, asked=asked, authorize=authorize)


def _refused(pay, **kw):
    with pytest.raises(HTTPException) as e:
        pay.authorize(**kw)
    assert e.value.status_code == 403, e.value.detail
    return pay.asked[-1]


def test_a_payment_without_a_key_asks_under_a_reference_its_retry_names(pay):
    first = _refused(pay, amount="60")["action_ref"]
    retry = _refused(pay, amount="60")["action_ref"]
    other = _refused(pay, amount="61")["action_ref"]
    to_another = _refused(pay, amount="60", payee=OTHER)["action_ref"]
    by_another = _refused(pay, amount="60", caller=OTHER)["action_ref"]
    assert first == retry
    assert len({first, other, to_another, by_another}) == 4
    assert all(r.startswith("a2a-pay:body-") and len(r) <= 128 for r in (first, other, to_another, by_another))


def test_a_payment_with_a_key_asks_under_its_key(pay):
    """Control (green on BASE as well)."""
    assert _refused(pay, amount="60", key="tpx-1")["action_ref"] == "a2a-pay:tpx-1"


def _kept(pay, key, amount="60", caller=PAYER, answer=None):
    from agentvault_registry.services.idempotency.cache import agent_caller, idempotency_store
    body = pay.ap.AuthorizeRequest(target_agent_did=PAYEE, amount=amount).model_dump(mode="json")
    answer = answer or {"payment_token": "apt_kept", "amount": amount, "status": "AUTHORIZED"}
    _run(idempotency_store("a2a.authorize", key, body, answer, principal=agent_caller(caller)))
    return answer


def test_a_payment_that_already_succeeded_gets_its_kept_answer_and_asks_nobody(pay):
    answer = _kept(pay, "tpx-2")
    assert pay.authorize(amount="60", key="tpx-2") == answer
    assert pay.asked == []


def test_a_kept_answer_is_only_for_its_own_request_and_caller(pay):
    """Control (green on BASE as well): another body or another caller under the key is asked as any payment is."""
    _kept(pay, "tpx-3")
    _refused(pay, amount="61", key="tpx-3")
    _refused(pay, amount="60", key="tpx-3", caller=OTHER)
    assert len(pay.asked) == 2


def test_reading_for_a_kept_answer_claims_nothing(pay):
    """Control (green on BASE as well): a payment the gate refuses leaves no claim under its key behind."""
    _refused(pay, amount="60", key="tpx-4")
    assert pay.redis.kv == {}


def test_the_gate_is_asked_about_the_amount_the_token_will_hold(pay):
    assert _refused(pay, amount="99.9999995", key="tpx-5")["amount"] == Decimal("100.000000")
    assert _refused(pay, amount="12.3456781", key="tpx-6")["amount"] == Decimal("12.345678")


def test_an_amount_the_token_cannot_hold_is_refused_before_the_gate(pay):
    """The amount is read as the token will hold it before anybody is asked: an amount the token cannot hold is
    refused with the answers and words it always had, and no confirmation is asked for it."""
    for amount, words in (("0.0000001", "at least 0.000001"), ("-5", "must be positive")):
        with pytest.raises(HTTPException) as e:
            pay.authorize(amount=amount, key="tpx-7")
        assert e.value.status_code == 400 and words in str(e.value.detail)
    assert pay.asked == []


# ── the facts a confirmation is compared over are text or null ──────────────────────────────────────────────────────

def _facts(**kw):
    args = {"verb": "contracts.engage", "action_ref": "r", "mandate_id": MID, "agent_did": PRINCIPAL,
            "amount": "5", "currency": "ECU", "counterparty_did": OTHER, "auto_stepped_up": False, **kw}
    return liab.build_facts_v2(**args)


@pytest.mark.parametrize("key,value", [
    ("counterparty_did", {"did": OTHER}), ("counterparty_did", [OTHER]), ("counterparty_did", 7),
    ("counterparty_home_registry", {"home": "eu"}), ("counterparty_home_registry", 3.5),
    ("currency", ["ECU"]), ("currency", True),
])
def test_a_fact_compared_over_that_is_not_text_is_refused(key, value):
    facts, err = _facts(**{key: value})
    assert facts is None and err == f"facts_v2_not_text:{key}"


def test_an_extra_fact_cannot_bring_a_compared_fact_that_is_not_text():
    facts, err = _facts(extra={"acting_hand_did": {"did": HAND}})
    assert facts is None and err == "facts_v2_not_text:acting_hand_did"


def test_text_and_null_facts_are_taken():
    """Control (green on BASE as well)."""
    facts, err = _facts(counterparty_did=None, counterparty_home_registry="eu.example")
    assert err is None and facts["counterparty_did"] is None and facts["counterparty_home_registry"] == "eu.example"


# ── announcements: what they carry, and the read of them ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("value", [
    float("nan"), float("inf"), -float("inf"), 2 ** 53 + 1, -(2 ** 53) - 1, {"amount": "5"}, ["5"],
    "x" * 513,
])
def test_an_announcement_with_a_comparable_fact_no_reader_can_take_is_refused(value):
    with pytest.raises(ValidationError):
        L.IntentIn(action_type="a2a.pay", action_ref="r", facts_preview={"amount": value})


def test_plain_comparable_facts_are_announced():
    """Control (green on BASE as well): text, finite numbers, true, false and null; other facts are not read."""
    body = L.IntentIn(action_type="a2a.pay", action_ref="r", facts_preview={
        "amount": 5, "currency": "ECU", "counterparty_did": None, "counterparty_home_registry": "x" * 512,
        "verb": True, "acting_hand_did": 2 ** 53, "note": {"anything": [float("nan")]}})
    assert body.facts_preview["amount"] == 5


def _announce(redis, monkeypatch, agent_did, ref="r-1", facts=None):
    class _DB:
        async def execute(self, *a, **k):
            return types.SimpleNamespace(mappings=lambda: types.SimpleNamespace(
                all=lambda: [{"id": MID, "developer_id": 6}]))

    async def _get_redis():
        return redis

    async def _cue(*a, **k):
        return None
    monkeypatch.setattr(L, "_redis", _get_redis)
    monkeypatch.setattr(L, "_cue", _cue)
    monkeypatch.setattr(L, "_require_enabled", lambda: None)
    body = L.IntentIn(action_type="a2a.pay", action_ref=ref, facts_preview=facts or {"amount": "5", "currency": "ECU"})
    announce = getattr(L.announce_intent, "__wrapped__", L.announce_intent)

    async def go():
        out = await announce(types.SimpleNamespace(), types.SimpleNamespace(), body,
                             agent=types.SimpleNamespace(did=agent_did), db=_DB())
        await asyncio.sleep(0)                            # the cues it scheduled
        return out
    return _run(go())


def _pending(redis, monkeypatch):
    async def _get_redis():
        return redis
    monkeypatch.setattr(L, "_redis", _get_redis)
    monkeypatch.setattr(L, "_require_enabled", lambda: None)
    return _run(L.pending_intents(dev=types.SimpleNamespace(id=6)))


def test_another_agents_announcement_under_the_same_reference_keeps_this_ones(monkeypatch):
    redis = _Redis()
    _announce(redis, monkeypatch, PRINCIPAL, facts={"amount": "5", "currency": "ECU"})
    _announce(redis, monkeypatch, OTHER, facts={"amount": "500", "currency": "ECU"})
    out = _pending(redis, monkeypatch)
    assert sorted((i["agent_did"], i["facts_preview"]["amount"]) for i in out["items"]) == [
        (OTHER, "500"), (PRINCIPAL, "5")]


def test_an_announcement_keeps_a_counterparty_it_stated_as_none_apart_from_one_it_left_out(monkeypatch):
    redis = _Redis()
    _announce(redis, monkeypatch, PRINCIPAL, ref="said-none",
              facts={"amount": "5", "currency": "ECU", "counterparty_did": None})
    _announce(redis, monkeypatch, PRINCIPAL, ref="left-out", facts={"amount": "5", "currency": "ECU"})
    items = {i["action_ref"]: i for i in _pending(redis, monkeypatch)["items"]}
    assert "counterparty_did" in items["said-none"]["facts_stated"]
    assert "counterparty_did" not in items["left-out"]["facts_stated"]
    assert items["said-none"]["facts_digest"] == items["left-out"]["facts_digest"]   # the server's sameness is as before


@pytest.mark.parametrize("stored", [
    json.dumps({"id": "lin-x", "action_ref": "old", "facts_preview": {"amount": math.nan},
                "created_at": "2026-12-11T00:00:00+00:00"}),
    json.dumps(["not", "an", "announcement"]),
    json.dumps(5),
    "{not json",
])
def test_an_announcement_the_read_cannot_carry_is_dropped_and_the_rest_answered(monkeypatch, stored):
    """Text that is not JSON at all was dropped before as well (that case is the control)."""
    redis = _Redis()
    _announce(redis, monkeypatch, PRINCIPAL, ref="fine")
    redis.sets[L._intent_index(6)].add("stored-before")
    redis.kv[L._intent_key(6, "stored-before")] = stored
    out = _pending(redis, monkeypatch)
    json.dumps(out, allow_nan=False)                      # what the route's answer is rendered with
    assert [i["action_ref"] for i in out["items"]] == ["fine"]
    assert "stored-before" not in redis.sets[L._intent_index(6)]


@pytest.fixture(autouse=True)
def _the_provider_is_of_this_network(monkeypatch):
    """V0688 87-TC: these tests stand in for the database and drive the doors with providers of this network, which the question of
    services/contract_cross_root (is this agent homed on a frame of a partner root?) answers 'no' for; that question has its own tests
    (test_contract_cross_root_offer_v0688_tc.py)."""
    from agentvault_registry.services import contract_cross_root as cx

    async def nobody(*args, **kwargs):
        return None
    for name in ("admit_offer", "refuse_other_doors", "not_open_with"):
        monkeypatch.setattr(cx, name, nobody)
