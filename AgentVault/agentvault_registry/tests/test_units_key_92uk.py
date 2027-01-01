"""92-UK: every route that reaches the ledger answers a second press with the first result and moves nothing more.
The case that matters is the lost answer: the ledger (or the act) did its work and the registry, or the caller, never
heard. Where the ledger keeps a key itself (issuing, returns, the cross-network send by its correlation id) the caller's
key goes down to it, and asking again gets the ledger's own answer. Where it keeps none (the system treasury, the two
lock moves, a recorded offense), an answer that may have moved something is kept and nothing runs again; an answer that
proves nothing moved gives the key back.
"""
import asyncio
import types

import httpx
import pytest
from fastapi import HTTPException, Response

from agentvault_registry.routers import enforcement_admin as ea
from agentvault_registry.routers import teg_integration as ti
from agentvault_registry.routers import teg_transactions as tt
from agentvault_registry.services import act_words
from agentvault_registry.services.idempotency import cache
from tests._doubles import StrictEmitter
from tests.test_idempotency_per_caller import FakeRedis

DID = "did:theprotocol:units-key-0001"


class _Agent:
    id = 7
    did = DID
    liquid_balance = 0
    staked_balance = 0


class _Admin:
    id = 3
    email = "admin@example.test"


class _Db:
    async def commit(self):
        pass

    async def execute(self, *_a, **_k):
        return types.SimpleNamespace(scalar_one_or_none=lambda: None)


class FakeLedger:
    """`books`: what really moved. `mode`: "ok", "lose" (books, the answer never arrives), "refuse" (400, nothing),
    "unsigned" (401, nothing), "unreached" (never sent), "broken" (500 after booking)."""

    def __init__(self):
        self.books, self.posts, self.kept, self.mode = [], [], {}, "ok"

    def post(self, url, body, headers):
        if url.endswith("/token/transfer/outcome"):              # a question about one id: nothing moves and it is no send
            said = {"transaction_id": body["transaction_id"], "outcome": "none"}
            if body["transaction_id"] in self.kept:
                said.update(outcome="other_move", status="completed")
            return httpx.Response(200, json=said)
        self.posts.append((url, body, dict(headers or {})))
        if self.mode == "unreached":
            raise httpx.ConnectError("no route")
        if self.mode in ("refuse", "unsigned"):
            return httpx.Response(400 if self.mode == "refuse" else 401, json={"detail": "not enough units"})
        # the ledger's own dedup: the Idempotency-Key at its issuing and return doors, the correlation id at the send
        key = (headers or {}).get("Idempotency-Key") if "/admin/" in url else None
        key = key or body.get("correlation_id")
        if key is not None and key in self.kept:
            return self.kept[key]
        self.books.append((url.rsplit("/", 1)[-1], body))
        answer = httpx.Response(200, json={
            "transaction_id": f"tx-{len(self.books)}", "status": "completed", "sender_agent_id": DID,
            "system_receiver_id": "treasury", "amount": body.get("amount"), "purpose": body.get("purpose") or "system_fee",
            "new_sender_balance": "1", "timestamp": "2026-12-30T00:00:00Z"})
        if key is not None:
            self.kept[key] = answer
        if self.mode == "lose":
            raise httpx.ReadTimeout("the answer was lost")
        if self.mode == "broken":
            return httpx.Response(500, json={"detail": "boom"})
        return answer


@pytest.fixture
def ledger(monkeypatch):
    store, fake = FakeRedis(), FakeLedger()

    async def _redis():
        return store

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None, timeout=None):
            return fake.post(url, json, headers)

        async def get(self, url, headers=None, timeout=None):
            return httpx.Response(200, json={"balance": "1000", "treasury_did": "did:theprotocol:teg_system_treasury"})

    async def _nothing(*a, **k):
        return None

    async def _token(*a):
        return "teg-token"

    from agentvault_registry import event_emitter
    from agentvault_registry.background_tasks import leader

    monkeypatch.setattr(leader, "get_redis", _redis)
    monkeypatch.setenv("IDEMPOTENCY_DURABLE", "off")
    monkeypatch.setattr(cache, "IDEMPOTENCY_INFLIGHT_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(cache, "IDEMPOTENCY_INFLIGHT_POLL_SECONDS", 0.005)
    monkeypatch.setattr(ti.httpx, "AsyncClient", _Client)
    monkeypatch.setattr(ti, "get_teg_token_for_agent", _token)
    monkeypatch.setattr(ti, "enforce_agent_spend", _nothing)
    monkeypatch.setattr(ti.spend_taken, "give_back", _nothing)
    monkeypatch.setattr(act_words, "keep_after", _nothing)
    events = StrictEmitter()
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: events)
    return fake


def _run(route, *args, key=None, **kw):
    """(status, answer or detail, replayed) as a caller sees the route."""
    resp = Response()

    async def _go():
        try:
            out = await route(*args, idempotency_key=key, http_response=resp, **kw)
        except HTTPException as exc:
            return exc.status_code, exc.detail, (exc.headers or {}).get(cache.REPLAYED_HEADER) == "true"
        out = out.model_dump(mode="json") if hasattr(out, "model_dump") else out
        return 200, out, resp.headers.get(cache.REPLAYED_HEADER) == "true"

    return asyncio.run(_go())


# -- issuing and returns: the ledger keeps the key ----------------------------------------------------------------

def _mint(key, amount="5"):
    req = ti.TreasuryMintRequest(target_agent_did=DID, amount=amount, reason="test")
    return _run(ti.mint_tokens, req, _Db(), _Admin(), key=key)


def _receive(key, amount="5"):
    req = ti.TreasuryReceiveRequest(source_agent_did=DID, amount=amount, reason="test", reference_id="ref-1")
    return _run(ti.return_to_treasury, req, _Db(), _Admin(), key=key)


@pytest.mark.parametrize("press", [_mint, _receive], ids=["mint", "receive"])
def test_a_lost_answer_and_a_second_press_move_once(ledger, press):
    ledger.mode = "lose"
    assert press("k-1")[0] == 503
    ledger.mode = "ok"
    status, out, _ = press("k-1")
    assert (status, out["transaction_id"]) == (200, "tx-1")
    assert len(ledger.books) == 1, "the second press was answered by the ledger's kept key"
    status, again, replayed = press("k-1")
    assert (status, again, replayed) == (200, out, True)
    assert len(ledger.posts) == 2, "a finished act is answered by the registry and reaches the ledger no more"


@pytest.mark.parametrize("press", [_mint, _receive], ids=["mint", "receive"])
def test_another_key_is_another_act_and_the_same_key_holds_its_body(ledger, press):
    assert press("k-1")[0] == 200 and press("k-2")[0] == 200 and len(ledger.books) == 2
    assert press("k-1", amount="6")[0] == 422 and len(ledger.books) == 2
    assert press(None)[0] == 200 and press(None)[0] == 200 and len(ledger.books) == 4, "no key: as before"


# -- the cross-network funding: the correlation id comes from the key -----------------------------------------------

@pytest.fixture
def partner(monkeypatch, ledger):
    async def _resolve(name, db):
        return ("https://partner.example", "partner")

    async def _may(db, name):
        return None

    monkeypatch.setattr(ti, "fund_origin_allowed", lambda *a: True)
    monkeypatch.setattr(ti, "_resolve_peer_target_for_cross_teg_fund", _resolve)
    monkeypatch.setattr(ti, "_assert_cross_teg_fund_peer_may_receive", _may)
    return ledger


def _fund(key, amount="5"):
    req = ti.CrossTEGTreasuryFundRequest(target_registry="Partner", amount=amount)
    return _run(ti.cross_teg_treasury_fund, req, _Db(), _Admin(), key=key)


def test_a_lost_send_to_a_partner_is_sent_once(partner):
    partner.mode = "lose"
    assert _fund("k-1")[0] == 503
    partner.mode = "ok"
    status, out, _ = _fund("k-1")
    assert status == 200 and len(partner.books) == 1
    first, second = (p[1]["correlation_id"] for p in partner.posts)
    assert first == second == out["correlation_id"]
    status, again, replayed = _fund("k-1")
    assert (status, again, replayed) == (200, out, True) and len(partner.posts) == 2
    assert _fund("k-2")[1]["correlation_id"] != out["correlation_id"] and len(partner.books) == 2


# -- the doors whose ledger keeps no key --------------------------------------------------------------------------

def _system(key):
    return _run(ti.transfer_teg_to_system, ti.TEGSystemTransferRequest(amount="4"), None, _Agent(), _Db(), key=key)


def _stake(key):
    return _run(ti.stake_tokens_proxy, ti.StakeRequest(amount="4", lock_period_days=30), _Agent(), _Db(), key=key)


def _unstake(key):
    return _run(ti.unstake_tokens_proxy, ti.UnstakeRequest(stake_id="s-1", amount="4"), _Agent(), _Db(), key=key)


NO_KEPT_KEY = [_system, _stake, _unstake]
IDS = ["system", "stake", "unstake"]


@pytest.mark.parametrize("press", NO_KEPT_KEY, ids=IDS)
def test_a_done_act_is_answered_again(ledger, press):
    status, out, _ = press("k-1")
    again = press("k-1")
    assert status == 200 and again == (200, out, True) and len(ledger.books) == 1


@pytest.mark.parametrize("press", NO_KEPT_KEY, ids=IDS)
@pytest.mark.parametrize("mode", ["lose", "broken"])
def test_what_may_have_moved_is_not_sent_again(ledger, press, mode):
    ledger.mode = mode
    status, detail, _ = press("k-1")
    ledger.mode = "ok"
    again = press("k-1")
    assert again == (status, detail, True) and status >= 500
    assert len(ledger.books) == 1 and len(ledger.posts) == 1


@pytest.mark.parametrize("press", NO_KEPT_KEY, ids=IDS)
@pytest.mark.parametrize("mode", ["refuse", "unsigned", "unreached"])
def test_what_moved_nothing_gives_the_key_back(ledger, press, mode):
    ledger.mode = mode
    assert press("k-1")[0] != 200
    ledger.mode = "ok"
    status, _, replayed = press("k-1")
    assert (status, replayed, len(ledger.books)) == (200, False, 1)


# -- a recorded offense -------------------------------------------------------------------------------------------

@pytest.fixture
def engine(monkeypatch, ledger):
    state = types.SimpleNamespace(offenses=0, mode="ok")

    class _Engine:
        async def evaluate_dispute_outcome(self, **kw):
            if state.mode == "no-agent":
                return None
            state.offenses += 1
            if state.mode == "died":
                raise RuntimeError("the slash ended without an answer")
            return types.SimpleNamespace(id=state.offenses, action_type="warning", status="executed",
                                         escalation_level=1, amount=0)

    from agentvault_registry.services import enforcement_engine
    monkeypatch.setattr(enforcement_engine, "get_enforcement_engine", lambda: _Engine())
    monkeypatch.setattr(act_words, "keep", lambda *a, **k: None)
    return state


def _offense(key, reference="d-1"):
    return _run(ea.record_offense, DID, ea.RecordOffenseRequest(reference=reference), _Db(), _Admin(), key=key)


def test_a_second_press_records_no_second_offense(engine):
    status, out, _ = _offense("k-1")
    assert _offense("k-1") == (200, out, True) and status == 200 and engine.offenses == 1
    assert _offense("k-1", reference="d-2")[0] == 422 and engine.offenses == 1
    assert _offense("k-2")[0] == 200 and engine.offenses == 2


def test_an_offense_whose_slash_did_not_answer_is_not_recorded_twice(engine):
    engine.mode = "died"
    assert _offense("k-1")[0] == 500
    engine.mode = "ok"
    status, _, replayed = _offense("k-1")
    assert (status, replayed, engine.offenses) == (500, True, 1)


def test_an_unknown_agent_gives_the_key_back(engine):
    engine.mode = "no-agent"
    assert _offense("k-1")[0] == 404
    engine.mode = "ok"
    assert _offense("k-1")[0] == 200 and engine.offenses == 1


# -- an order on another registry's market: the venue's order, then the funding send --------------------------------

@pytest.fixture
def venue(monkeypatch, ledger):
    """The other market (relay) and this registry's own /teg/send (funding), each able to lose its answer."""
    from agentvault_registry.routers import dev_card
    from agentvault_registry.routers import exchange as ex
    from agentvault_registry.services import exchange_passport as passport

    state = types.SimpleNamespace(orders=[], sends=[], relay="ok", send="ok", sent_with=[], told=[])

    async def _nothing(*a, **k):
        return None

    async def _told(db, venue_registry, order_id, agent_did, status_code, why=None):
        state.told.append(order_id)
        return True

    async def _card(*a, **k):
        return {}

    async def _relay(db, venue_registry, method, path, payload):
        if not path.endswith("/agora-order"):
            return 200, {}
        if state.relay == "refuse":
            return 409, {"detail": "market closed"}
        state.orders.append(payload)
        if state.relay == "lose":
            raise TimeoutError("the venue's answer was lost")
        return 200, {"order_id": f"v-{len(state.orders)}", "required_amount": "10", "currency": "AVT",
                     "gateway_did": "did:theprotocol:venue-gateway"}

    class _Self:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None, timeout=None):
            if state.send == "refuse":
                return httpx.Response(402, json={"detail": "Insufficient balance"})
            state.sends.append(json)
            state.sent_with.append(headers.get("Idempotency-Key"))
            if isinstance(state.send, tuple):
                return httpx.Response(state.send[0], json=state.send[1])
            if state.send == "lose":
                raise httpx.ReadTimeout("the send's answer was lost")
            return httpx.Response(200, json={"transfer_id": f"t-{len(state.sends)}"})

    monkeypatch.delenv("FRAME_CURRENCY", raising=False)
    monkeypatch.setattr(ex.limiter, "enabled", False)
    monkeypatch.setattr(ex, "_passport_enabled", lambda: True)
    monkeypatch.setattr(passport, "assert_carried", _nothing)
    monkeypatch.setattr(passport, "funding_mode", lambda: "off")
    monkeypatch.setattr(passport, "peer_request", _relay)
    monkeypatch.setattr(passport, "tell_venue_send_refused", _told)
    monkeypatch.setattr(dev_card, "build_signed_devcard", _card)
    monkeypatch.setattr(httpx, "AsyncClient", _Self)
    return state


def _order(key, side="buy", qty=2):
    from starlette.requests import Request

    from agentvault_registry.routers import exchange as ex

    request = Request({"type": "http", "method": "POST", "path": "/api/v1/agora/passport/orders", "query_string": b"",
                       "headers": [(b"authorization", b"Bearer t")], "client": ("127.0.0.1", 1)})
    body = ex.PassportOrderRequest(venue_registry="partner", listing="ACME", qty=qty, price="5", side=side)
    return _run(ex.passport_place_order, body, request, _Agent(), _Db(), key=key)


def test_a_second_press_places_no_second_foreign_order(venue):
    status, out, _ = _order("k-1")
    assert status == 200 and _order("k-1") == (200, out, True)
    assert (len(venue.orders), len(venue.sends)) == (1, 1)
    assert _order("k-1", qty=3)[0] == 422 and len(venue.sends) == 1


def test_a_funding_send_that_did_not_answer_is_not_sent_again(venue):
    venue.send = "lose"
    status, detail, _ = _order("k-1")
    venue.send = "ok"
    assert status == 502 and _order("k-1") == (502, detail, True)
    assert (len(venue.orders), len(venue.sends)) == (1, 1)


def test_a_relay_made_again_after_a_lost_answer_carries_the_same_reference(venue):
    venue.relay = "lose"
    with pytest.raises(TimeoutError):          # nothing of the home's had left, so the key is given back
        _order("k-1")
    venue.relay = "ok"
    assert _order("k-1")[0] == 200 and _order("k-2")[0] == 200
    refs = [o.get("order_ref") for o in venue.orders]
    assert refs[0] and refs[0] == refs[1] != refs[2], refs


def test_a_sale_whose_venue_did_not_answer_is_not_relayed_again(venue):
    venue.relay = "lose"
    assert _order("k-1", side="sell")[0] == 500
    venue.relay = "ok"
    assert _order("k-1", side="sell")[0] == 500 and len(venue.orders) == 1


@pytest.mark.parametrize("which,side", [("send", "buy"), ("relay", "sell")])
def test_a_refused_foreign_order_gives_the_key_back(venue, which, side):
    setattr(venue, which, "refuse")
    assert _order("k-1", side=side)[0] == (402 if which == "send" else 409)     # a refusal goes on as the 4xx it is

    setattr(venue, which, "ok")
    status, _, replayed = _order("k-1", side=side)
    assert (status, replayed) == (200, False)

def _wrapped(words):
    """A refusal of an inner route as /teg/send passes it on."""
    return {"detail": {"smart_send_method": "fx", "via": "/api/v1/teg/fx-route", "inner": words}}


_NOT_KNOWN = {
    "ingress unknown": (409, _wrapped("FX route ingress failed (outcome not known) (route_id=r), and is followed from here: do not send "
                                      "it again. 2pc leg 500")),
    "gateway silent": (409, _wrapped("FX route has no answer yet (route_id=r): the ingress is parked at the gateway, partner is asked "
                                     "again from here (outcome not known). Do not send it again")),
    "parked": (409, _wrapped("FX route did not settle (route_id=r) and the gateway did not report a refund; the ingress is parked at "
                             "the gateway: insufficient balance there")),
    "refund unknown": (409, _wrapped("the source refund's outcome is not known (outcome not known)")),
    "a rail's 409 without proof": (409, _wrapped("Transaction with this key is already in progress")),
    "a 500": (500, _wrapped("boom")),
}


@pytest.mark.parametrize("answer", list(_NOT_KNOWN), ids=list(_NOT_KNOWN))
def test_a_send_that_may_have_moved_keeps_the_key_and_tells_the_market_nothing(venue, answer):
    venue.send = _NOT_KNOWN[answer]
    status, detail, _ = _order("k-1")
    venue.send = "ok"
    assert status == 502 and "(outcome not known)" in detail, (status, detail)
    assert _order("k-1") == (502, detail, True)
    assert (len(venue.orders), len(venue.sends), venue.told) == (1, 1, []), (venue.orders, venue.sends, venue.told)


@pytest.mark.parametrize("sent,answered", [
    ((409, {"detail": "receiver unknown"}), 409),                                    # the sender's own refusal, before it dispatched
    ((403, _wrapped("Org spend ceiling exceeded (no funds moved)")), 403),
    ((429, _wrapped("Rate limit exceeded: 300 per 1 minute")), 429),
    ((423, _wrapped("the account's funds are held (no funds moved)")), 423),
    ((503, _wrapped("The ledger does not answer, so the payment was not sent (no funds moved)")), 502),
])
def test_a_proven_refusal_of_the_send_tells_the_market_and_goes_on(venue, sent, answered):
    venue.send = sent
    assert _order("k-1")[0] == answered and venue.told == ["v-1"]
    venue.send = "ok"
    assert _order("k-1")[0] == 200 and len(venue.sends) == 2                          # the key was given back


def test_a_send_that_answers_failed_is_no_payment(venue):
    venue.send = (200, {"status": "failed", "detail": {"error_message": "the prepare was aborted (no funds moved)"}})
    status, detail, _ = _order("k-1")
    assert status == 409 and "nothing moved" in detail and venue.told == ["v-1"], (status, detail)
    venue.send = "ok"
    assert _order("k-1")[0] == 200 and len(venue.sends) == 2


def test_a_failed_send_without_proof_is_not_known(venue):
    venue.send = (200, {"status": "failed", "detail": {"error_message": "commit failed"}})
    status, detail, _ = _order("k-1")
    venue.send = "ok"
    assert status == 502 and "(outcome not known)" in detail and venue.told == []
    assert _order("k-1") == (502, detail, True) and len(venue.sends) == 1


def test_one_order_is_funded_under_one_key(venue):
    assert _order("k-1")[0] == 200 and _order(None)[0] == 200
    assert venue.sent_with == ["agora-fund:v-1", "agora-fund:v-2"]


# -- the agents' tools of these acts hand their key to the route ----------------------------------------------------

_ADMIN_TOOLS = [("record_agent_offense", {"agent_did": "did:theprotocol:a"}), ("teg_treasury_mint", {"amount": "5", "reason": "r"}),
                ("teg_treasury_receive", {"source_agent_did": "did:theprotocol:a", "amount": "5", "reason": "r"}),
                ("teg_cross_teg_fund", {"target_registry": "asia", "amount": "5", "reason": "r"}),
                ("slash_agent_stake", {"agent_did": "did:theprotocol:a", "amount": 5, "reason": "r"})]
_AGENT_TOOLS = [("teg_system_transfer", {"amount": "5"}), ("teg_stake_direct", {"amount": "5"}), ("teg_unstake_direct", {"stake_id": "s1"})]


@pytest.fixture
def wire(monkeypatch):
    """every POST a tool makes, with its headers"""
    sent = []

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, params=None, headers=None, **k):
            sent.append(headers or {})
            return httpx.Response(503, json={"detail": "later"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "AsyncClient", _Client)
    return sent


@pytest.mark.parametrize("name,args,kind", [(n, a, "admin") for n, a in _ADMIN_TOOLS] + [(n, a, "agent") for n, a in _AGENT_TOOLS],
                         ids=[n for n, _ in _ADMIN_TOOLS + _AGENT_TOOLS])
def test_a_tool_of_a_money_act_hands_its_key_to_the_route(wire, name, args, kind):
    from agentvault_registry.mcp import tools_admin, tools_agent
    from agentvault_registry.mcp.auth_bridge import MCPAuthContext

    auth = (MCPAuthContext(auth_type="developer", developer_id=7, is_admin=True, raw_token="dev.jwt") if kind == "admin"
            else MCPAuthContext(auth_type="agent", agent_did="did:theprotocol:me", raw_token="agt.jwt"))
    tool = getattr(tools_admin if kind == "admin" else tools_agent, name)
    keyed = asyncio.run(tool(auth, **args, idempotency_key="act-1"))
    plain = asyncio.run(tool(auth, **args))
    assert wire[0]["Idempotency-Key"].endswith(":act-1") and "Idempotency-Key" not in wire[1]
    assert "same idempotency_key" in keyed["error"] and "same idempotency_key" not in plain["error"]


def test_the_tools_of_money_acts_state_their_key():
    from agentvault_registry.mcp import tools_admin, tools_agent

    schemas = {t["name"]: t for m in (tools_admin, tools_agent) for v in vars(m).values() if isinstance(v, list)
               for t in v if isinstance(t, dict) and "inputSchema" in t}
    for tool in ("recordAgentOffense", "tegTreasuryIssue", "tegTreasuryReceive", "tegCrossTegFund", "tegSystemTransfer", "tegLockDirect", "tegUnlockDirect", "slashAgent"):
        entry = schemas["theprotocol_%s" % tool]
        assert entry["inputSchema"]["properties"].get("idempotency_key") == {"type": "string"}, tool
        assert "reuse it on a retry" in entry["description"], tool


# -- a forced-release slash made by hand ------------------------------------------------------------------------------

@pytest.fixture
def slasher(monkeypatch, ledger):
    """the release service: it keeps its own record under the key it is handed, as services/slash_steps does"""
    state = types.SimpleNamespace(released=[], asked=[], mode="ok")

    class _Service:
        async def force_unstake_for_slash(self, *, required_amount, slash_key=None, **kw):
            state.asked.append(slash_key)
            first = slash_key is None or slash_key not in [k for k, _ in state.released]
            if first:
                state.released.append((slash_key, required_amount))
            if state.mode == "lose":
                raise RuntimeError("the answer was lost")
            unsure = state.mode == "move-unsure"
            return {"slashed": 0 if unsure else required_amount, "penalty": 1, "penalty_moved": 0 if unsure else 1,
                    "slash_error": "no answer" if unsure else None, "slash_unknown": unsure, "replayed": not first}

    monkeypatch.setattr(ea, "get_force_unstake_service", lambda: _Service())
    return state


def _slash(key, amount=50):
    return _run(ea.slash_stake_execute, DID, ea.SlashStakeRequest(amount=amount, reason="misconduct"), _Db(), _Admin(), key=key)


def test_a_second_press_slashes_once(slasher):
    status, out, _ = _slash("k-1")
    assert _slash("k-1") == (200, out, True) and status == 200 and len(slasher.asked) == 1
    assert _slash("k-1", amount=60)[0] == 422 and len(slasher.asked) == 1
    assert _slash("k-2")[0] == 200 and len(slasher.released) == 2


def test_a_lost_slash_answer_releases_nothing_new(slasher):
    slasher.mode = "lose"
    with pytest.raises(RuntimeError):
        _slash("k-1")
    slasher.mode = "ok"
    assert _slash("k-1")[0] == 200
    assert len(slasher.released) == 1 and slasher.asked[0] and slasher.asked[0] == slasher.asked[1]


def test_a_slash_with_an_unconfirmed_move_is_asked_again(slasher):
    slasher.mode = "move-unsure"
    assert _slash("k-1")[0] == 200
    slasher.mode = "ok"
    status, out, replayed = _slash("k-1")
    assert (status, replayed, out["slash_unknown"]) == (200, False, False) and len(slasher.released) == 1 and len(slasher.asked) == 2


def test_a_slash_without_a_key_runs_each_time(slasher):
    assert _slash(None)[0] == 200 and _slash(None)[0] == 200 and len(slasher.released) == 2 and slasher.asked == [None, None]


# -- the sweep of the router's left-over units ------------------------------------------------------------------------

class _AgentDb(_Db):
    async def execute(self, *_a, **_k):
        return types.SimpleNamespace(scalar_one_or_none=lambda: _Agent())


@pytest.fixture
def sweeper(monkeypatch, ledger):
    state = types.SimpleNamespace(sent=[], mode="ok")

    async def _leg(db, *, amount, **kw):
        if state.mode == "refused":
            return (False, ti._LegError("2pc leg 400: not enough", nothing_moved=True), "0", "t")
        state.sent.append(amount)
        if state.mode == "unsure":
            return (False, ti._LegError("2pc leg 502: no answer"), "0", "t")
        return (True, None, amount, f"tx-{len(state.sent)}")

    async def _resolve(db, did):
        return ("teg-b", "reg-b")

    async def _peer(db, rrid):
        return None

    monkeypatch.setattr(ti, "_fx_route_1to1_2pc", _leg)
    monkeypatch.setattr(ti, "_fx_route_local_router_did", lambda: "did:theprotocol:router")
    monkeypatch.setattr(ti, "_resolve_receiver_registry", _resolve)
    monkeypatch.setattr(ti, "_fx_route_find_active_peer", _peer)
    monkeypatch.setattr(ti.limiter, "enabled", False)
    return state


def _sweep(key, amount="5"):
    return _run(ti.fx_route_sweep, ti.FxRouteSweepRequest(to_did=DID, amount=amount), None, _AgentDb(), _Admin(), key=key)


def test_a_second_press_sweeps_once(sweeper):
    status, out, _ = _sweep("k-1")
    assert _sweep("k-1") == (200, out, True) and status == 200 and sweeper.sent == ["5"]
    assert _sweep("k-1", amount="6")[0] == 422 and _sweep("k-2")[0] == 200 and sweeper.sent == ["5", "5"]


def test_a_sweep_that_did_not_answer_is_not_sent_again(sweeper):
    sweeper.mode = "unsure"
    status, detail, _ = _sweep("k-1")
    assert status == 409 and "(outcome not known)" in detail
    sweeper.mode = "ok"
    assert _sweep("k-1") == (409, detail, True) and sweeper.sent == ["5"]


def test_a_refused_sweep_gives_the_key_back(sweeper):
    sweeper.mode = "refused"
    status, detail, _ = _sweep("k-1")
    assert status == 409 and "(outcome not known)" not in detail
    sweeper.mode = "ok"
    assert _sweep("k-1")[0] == 200 and sweeper.sent == ["5"]


# -- the two batches ----------------------------------------------------------------------------------------------------

@pytest.fixture
def payer(monkeypatch, ledger):
    """the transfer a batch calls for each item: it keeps its answer under the key it is handed"""
    state = types.SimpleNamespace(moved=[], kept={}, die_after=None)

    async def _transfer(*, transfer_request, current_agent, idempotency_key=None, **kw):
        if idempotency_key in state.kept:
            return state.kept[idempotency_key]
        if state.die_after == len(state.moved):
            raise asyncio.CancelledError()
        state.moved.append((transfer_request.receiver_agent_id, transfer_request.amount, idempotency_key))
        answer = {"transaction_id": f"tx-{len(state.moved)}", "fee_amount": "0"}
        if idempotency_key:
            state.kept[idempotency_key] = answer
        return answer

    class _Sender:
        did = DID
        creator_developer_id = _Admin.id

    class _SenderDb(_Db):
        async def execute(self, *_a, **_k):
            return types.SimpleNamespace(scalar_one_or_none=lambda: _Sender())

    monkeypatch.setattr(ti, "transfer_teg_tokens", _transfer)
    monkeypatch.setattr(tt, "no_sign_in", lambda _agent: None)
    state.db = _SenderDb()
    return state


def _batch(payer, door, key, items=None):
    items = items or [{"from": DID, "to": "did:theprotocol:units-key-0002", "amount": "1"}, {"from": DID, "to": "did:theprotocol:units-key-0003", "amount": "2"}]
    if door == "batch-transfer":
        return _run(tt.batch_transfer, None, {"transfers": items}, _Admin(), payer.db, key=key)
    return _run(tt.batch_transactions, None, {"transactions": items}, _Admin(), payer.db, key=key)


_BATCHES = ["batch-transfer", "transactions-batch"]


@pytest.mark.parametrize("door", _BATCHES)
def test_a_second_press_pays_a_batch_once(payer, door):
    status, out, _ = _batch(payer, door, "k-1")
    assert _batch(payer, door, "k-1") == (200, out, True) and status == 200 and len(payer.moved) == 2
    assert _batch(payer, door, "k-1", [{"from": DID, "to": "did:theprotocol:units-key-0002", "amount": "9"}])[0] == 422
    assert _batch(payer, door, "k-2")[0] == 200 and len(payer.moved) == 4


@pytest.mark.parametrize("door", _BATCHES)
def test_a_batch_cut_off_half_way_pays_only_the_rest(payer, door):
    payer.die_after = 1
    with pytest.raises(asyncio.CancelledError):
        _batch(payer, door, "k-1")
    payer.die_after = None
    status, out, _ = _batch(payer, door, "k-1")
    assert status == 200 and [m[1] for m in payer.moved] == ["1", "2"]
    assert [r["transaction_id"] for r in out["results"]] == ["tx-1", "tx-2"]


def test_an_item_keeps_its_own_key_and_no_key_runs_each_time(payer):
    own = [{"from": DID, "to": "did:theprotocol:units-key-0002", "amount": "1", "idempotency_key": "mine"}]
    assert _batch(payer, "batch-transfer", "k-1", own)[0] == 200 and payer.moved[0][2] == "mine"
    assert _batch(payer, "batch-transfer", None)[0] == 200 and _batch(payer, "batch-transfer", None)[0] == 200
    assert len(payer.moved) == 5 and [m[2] for m in payer.moved[1:]] == [None] * 4


@pytest.mark.parametrize("door", _BATCHES)
def test_a_batch_with_an_unconfirmed_item_is_asked_again(payer, monkeypatch, door):
    paying, lost = ti.transfer_teg_tokens, {"second": True}

    async def _transfer(**kw):
        answer = await paying(**kw)
        if lost["second"] and len(payer.moved) == 2:
            raise HTTPException(status_code=502, detail="no answer from the ledger (outcome not known)")
        return answer

    monkeypatch.setattr(ti, "transfer_teg_tokens", _transfer)
    status, out, _ = _batch(payer, door, "k-1")
    assert status == 200 and out["unknown"] == 1
    lost["second"] = False
    status, out, replayed = _batch(payer, door, "k-1")
    assert (status, replayed, out["unknown"], out["succeeded"]) == (200, False, 0, 2) and len(payer.moved) == 2


def test_the_staking_repair_moves_nothing_while_another_run_is_going():
    from agentvault_registry.routers import staking_rewards as srew

    async def run(dry_run):
        return await srew.reconcile_teg_locks(db=None, current_developer=types.SimpleNamespace(is_admin=True, id=1),
                                              payload={"dry_run": dry_run}, mine=False)
    with pytest.raises(HTTPException) as said:
        asyncio.run(run(False))
    assert said.value.status_code == 409 and "nothing was changed" in said.value.detail
