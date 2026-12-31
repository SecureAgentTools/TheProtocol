"""Collecting what was promised (V0691): the service says "delivered" by itself for finished work, can refuse payers that do
not let it collect, and the payer's program answers from what arrived. No registry here: its two doors are stubbed."""
import datetime
import hashlib
import json

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from theprotocol.agent import BaseA2AAgent, a2a_method, create_a2a_router
from theprotocol.models import Message, Task, TaskState, TaskStatusUpdateEvent
from theprotocol.payment import DeliveryReporter, PaymentClient
from theprotocol.payment.verifier import PaymentVerifier, _verify_cache

AGENT = "did:theprotocol:00000000-0000-4000-8000-000000000000"
REGISTRY = "https://registry.invalid"
NOW = datetime.datetime(2027, 1, 2, tzinfo=datetime.timezone.utc)
PAID = {"X-Payment-Token": "apt_abc"}
SEND = {"jsonrpc": "2.0", "id": 1, "method": "message/send", "params": {"message": {"role": "user", "parts": [{"text": "hi"}]}}}
GET = {"jsonrpc": "2.0", "id": 2, "method": "tasks/get", "params": {"id": "t1"}}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    _verify_cache.clear()
    for k in ("REGISTRY_URL", "AGENT_DID", "PAYMENT_REQUIRED", "PAYMENT_REQUIRE_COLLECT", "AGENT_CLIENT_ID",
              "AGENT_CLIENT_SECRET", "SPIFFE_ENDPOINT_SOCKET", "ENABLE_MTLS"):
        monkeypatch.delenv(k, raising=False)
    yield
    _verify_cache.clear()


class Door:
    """The registry's sign-in and `/delivered`, as far as the reporter asks them."""

    def __init__(self, *answers):
        self.said, self.sign_ins, self.answers = [], 0, list(answers)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/auth/agent/token":
            self.sign_ins += 1
            return httpx.Response(200, json={"access_token": "h.e30.s"})
        assert request.url.path == "/api/v1/a2a-payment/delivered", request.url.path
        assert request.headers["authorization"] == "Bearer h.e30.s"
        self.said.append(json.loads(request.content))
        return httpx.Response(self.answers.pop(0) if self.answers else 200, json={})

    def reporter(self, **kw):
        return DeliveryReporter(REGISTRY, "client", "secret", transport=httpx.MockTransport(self), waits=(0, 0), **kw)


class _Agent(BaseA2AAgent):
    state = TaskState.COMPLETED
    end = TaskState.COMPLETED

    async def handle_task_send(self, task_id, message):
        return "t1"

    async def handle_task_get(self, task_id):
        return Task(id=task_id, state=self.state, createdAt=NOW, updatedAt=NOW)

    async def handle_subscribe_request(self, task_id):
        yield TaskStatusUpdateEvent(taskId=task_id, state=TaskState.WORKING, timestamp=NOW)
        yield TaskStatusUpdateEvent(taskId=task_id, state=self.end, timestamp=NOW)

    @a2a_method("sum")
    async def sum(self, a: int, b: int):
        return {"sum": a + b}


def _verifier(collect=None, **kw):
    v = PaymentVerifier(REGISTRY, AGENT, **kw)

    async def fake(url, token):
        answer = {"valid": True, "token_id": f"id-{token}", "caller_did": "did:caller", "target_agent_did": AGENT, "amount": "5"}
        return {**answer, "collect": collect} if collect else answer

    v._verify_with_registry = fake
    return v


ALLOWED = {"allowed": True, "object_minutes": 1440}


def _client(door, agent=None, collect=ALLOWED, **kw):
    app = FastAPI()
    app.include_router(create_a2a_router(agent or _Agent(), payment_verifier=_verifier(collect), delivery_reporter=door.reporter(),
                                         **kw), prefix="/a2a")
    return TestClient(app)


# ── the service says delivered ─────────────────────────────────────────────────

def test_a_completed_task_is_reported_with_the_fingerprint_of_what_was_sent():
    door = Door()
    answer = _client(door).post("/a2a/", json=SEND, headers=PAID)
    assert answer.status_code == 200, answer.text
    assert door.said == [{"token_id": "id-apt_abc", "answer_digest": hashlib.sha256(answer.content).hexdigest(), "task_id": "t1"}]


def test_a_task_still_running_is_not_delivered_until_it_is_and_then_once():
    door, agent = Door(), _Agent()
    agent.state = TaskState.WORKING
    client = _client(door, agent)
    client.post("/a2a/", json=SEND, headers=PAID)
    assert door.said == []
    agent.state = TaskState.COMPLETED
    done = client.post("/a2a/", json=GET, headers=PAID)
    client.post("/a2a/", json=GET, headers=PAID)
    assert [s["answer_digest"] for s in door.said] == [hashlib.sha256(done.content).hexdigest()]


def test_a_failed_task_is_not_delivered():
    door, agent = Door(), _Agent()
    agent.state = TaskState.FAILED
    _client(door, agent).post("/a2a/", json=SEND, headers=PAID)
    assert door.said == []


def test_what_a_method_of_the_agent_returned_is_delivered():
    door = Door()
    answer = _client(door).post("/a2a/", json={"jsonrpc": "2.0", "id": 3, "method": "sum", "params": {"a": 1, "b": 2}}, headers=PAID)
    assert [s["answer_digest"] for s in door.said] == [hashlib.sha256(answer.content).hexdigest()]


def test_a_stream_that_ended_completed_is_delivered_with_the_fingerprint_of_every_byte():
    door = Door()
    body = {"jsonrpc": "2.0", "id": 4, "method": "tasks/sendSubscribe", "params": {"id": "t9"}}
    answer = _client(door).post("/a2a/", json=body, headers=PAID)
    assert door.said == [{"token_id": "id-apt_abc", "answer_digest": hashlib.sha256(answer.content).hexdigest(), "task_id": "t9"}]
    door, agent = Door(), _Agent()
    agent.end = TaskState.FAILED
    _client(door, agent).post("/a2a/", json=body, headers=PAID)
    assert door.said == []


@pytest.mark.parametrize("collect", [None, {"allowed": False, "object_minutes": 1440}])
def test_nothing_is_reported_where_the_work_was_not_taken_up_under_a_permission(collect):
    door = Door()
    assert _client(door, collect=collect).post("/a2a/", json=SEND, headers=PAID).status_code == 200
    assert door.said == [] and door.sign_ins == 0


def test_the_router_signs_in_from_the_environment_and_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("REGISTRY_URL", REGISTRY)
    monkeypatch.setenv("AGENT_DID", AGENT)
    monkeypatch.setenv("AGENT_CLIENT_ID", "client")
    monkeypatch.setenv("AGENT_CLIENT_SECRET", "secret")
    made = []
    monkeypatch.setattr(DeliveryReporter, "from_env", classmethod(lambda cls, url: made.append(url)))
    create_a2a_router(_Agent())
    assert made == [REGISTRY]
    create_a2a_router(_Agent(), delivery_reporter=False)
    assert made == [REGISTRY]


def test_payers_without_a_permission_are_refused_before_any_work_where_the_agent_says_so(monkeypatch):
    agent = _Agent()
    for collect, expected in ((ALLOWED, 200), (None, 402), ({"allowed": False, "object_minutes": 5}, 402)):
        _verify_cache.clear()
        app = FastAPI()
        app.include_router(create_a2a_router(agent, payment_verifier=_verifier(collect, require_collect=True)), prefix="/a2a")
        assert TestClient(app).post("/a2a/", json=SEND, headers=PAID).status_code == expected, collect
    monkeypatch.setenv("REGISTRY_URL", REGISTRY)
    monkeypatch.setenv("AGENT_DID", AGENT)
    monkeypatch.setenv("PAYMENT_REQUIRE_COLLECT", "true")
    assert create_a2a_router(agent).dependencies[0].dependency.require_collect is True


# ── the reporter ───────────────────────────────────────────────────────────────

async def test_an_answer_that_decided_nothing_is_tried_again_and_a_decision_is_not():
    door = Door(500, 401, 200)
    reporter = door.reporter()
    assert await reporter.delivered("p1") is True and len(door.said) == 3 and door.sign_ins == 2
    door = Door(409)
    assert await door.reporter().delivered("p2") is False and len(door.said) == 1
    door = Door(503, 503, 503)
    assert await door.reporter().delivered("p3") is False and len(door.said) == 3


async def test_a_payment_of_another_registry_is_not_reported_here():
    door = Door()
    paid = {"verified": True, "token_id": "p", "collect": ALLOWED, "issuer_registry": "https://elsewhere.invalid"}
    assert await door.reporter().report(paid) is False and door.said == []


# ── the payer answers ──────────────────────────────────────────────────────────

class Payer:
    def __init__(self, claimed):
        self.claimed, self.answered = claimed, []

    def __call__(self, request):
        if request.url.path.endswith("/my-tokens"):
            assert request.url.params["status"] == "claimed"
            return httpx.Response(200, json=self.claimed)
        if request.url.path.endswith("/authorize"):
            return httpx.Response(200, json={"token": "apt_mine", "token_id": "p-mine"})
        said = json.loads(request.content)
        self.answered.append(said)
        return httpx.Response(200, json={"results": [{"token_id": i, "ok": True} for i in said["token_ids"]]})

    def client(self):
        client = PaymentClient(REGISTRY)
        client._client = httpx.AsyncClient(transport=httpx.MockTransport(self))
        return client


def _claim(token_id, body=b"the answer"):
    return {"token_id": token_id, "answer_digest": hashlib.sha256(body).hexdigest() if body is not None else None}


async def test_the_payer_pays_what_arrived_as_said_and_refuses_the_rest_it_knows_about():
    payer = Payer([_claim("p-mine"), _claim("p-other"), _claim("p-nothing"), _claim("p-unnamed"), _claim("p-nodigest", None)])
    client = payer.client()
    await client.get_token("jwt", "did:service", "5")
    done = await client.answer_claims("jwt", {"apt_mine": b"the answer", "p-other": b"something else", "p-nothing": None,
                                              "p-nodigest": b"the answer"}, words="see the log")
    assert (done["paid"], done["refused"], sorted(done["left"])) == (["p-mine"], ["p-nothing", "p-other"],
                                                                   ["p-nodigest", "p-unnamed"])
    assert [(a["answer"], a.get("reason"), a["token_ids"]) for a in payer.answered] == [
        ("pay", None, ["p-mine"]), ("refuse", "refused_no_answer", ["p-nothing"]), ("refuse", "refused_other_answer", ["p-other"])]


async def test_a_text_in_place_of_the_bytes_is_refused_before_anything_is_answered():
    payer = Payer([_claim("p-1")])
    with pytest.raises(TypeError, match="response.content"):
        await payer.client().answer_claims("jwt", {"p-1": "the answer"})
    assert payer.answered == []


async def test_many_claims_are_answered_a_hundred_at_a_time():
    payer = Payer([_claim(f"p{n}") for n in range(150)])
    done = await payer.client().answer_claims("jwt", {f"p{n}": b"the answer" for n in range(150)})
    assert [len(a["token_ids"]) for a in payer.answered] == [100, 50] and len(done["paid"]) == 150


# ── 91-WQ: the payer's list is read to its end ──────────────────────────────────

class Paged(Payer):
    """The registry's list, newest first, 200 at a time; an answered payment leaves it. `knows_offset=False` ignores `offset`."""

    def __init__(self, claimed, knows_offset=True):
        super().__init__(list(claimed))
        self.knows_offset, self.read = knows_offset, []

    def __call__(self, request):
        if request.url.path.endswith("/my-tokens"):
            offset = int(request.url.params.get("offset", 0)) if self.knows_offset else 0
            limit = int(request.url.params["limit"])
            self.read.append(offset)
            assert len(self.read) < 40, "the list is read again and again"
            return httpx.Response(200, json=self.claimed[offset:offset + limit])
        answered = super().__call__(request)
        gone = set(self.answered[-1]["token_ids"])
        self.claimed = [p for p in self.claimed if p["token_id"] not in gone]
        return answered


MANY = [_claim(f"p{n:03d}") for n in range(450)]


async def test_the_whole_list_is_read_in_pages():
    payer = Paged(MANY)
    listed = await payer.client().claimed("jwt")
    assert [p["token_id"] for p in listed] == [p["token_id"] for p in MANY] and payer.read == [0, 200, 400]


async def test_a_registry_without_offset_gives_its_newest_page_and_the_reading_ends():
    payer = Paged(MANY, knows_offset=False)
    listed = await payer.client().claimed("jwt")
    assert [p["token_id"] for p in listed] == [p["token_id"] for p in MANY[:200]] and len(payer.read) == 2


@pytest.mark.parametrize("knows_offset", [True, False])
async def test_more_than_four_hundred_claims_are_answered_each_once(knows_offset):
    payer = Paged(MANY, knows_offset=knows_offset)
    done = await payer.client().answer_claims("jwt", {p["token_id"]: b"the answer" for p in MANY})
    sent = [i for a in payer.answered for i in a["token_ids"]]
    assert sorted(sent) == sorted(done["paid"]) == [p["token_id"] for p in MANY] and done["left"] == []
    assert payer.claimed == []


@pytest.mark.parametrize("knows_offset", [True, False])
async def test_what_is_not_named_is_left_once_and_the_reading_ends(knows_offset):
    payer = Paged(MANY, knows_offset=knows_offset)
    named = {p["token_id"]: b"the answer" for p in MANY[:3]}
    done = await payer.client().answer_claims("jwt", named)
    assert sorted(done["paid"]) == sorted(named) and len(done["left"]) == len(set(done["left"]))
    assert len(done["left"]) == (447 if knows_offset else 200)        # the newest page, then what moved up into it
