"""V0683 83-PB: the proxy's a2a source, paid work for a machine taken only while the machine can do it.

The order of the checks is the point: the machine first (from the park loop's machine reading, the agent's state at its
registry, the evidence and the proxy's pause), then the payment at the registry, then one record per payment token. While
the machine cannot take work the caller gets 503 with Retry-After and a generic sentence, and its payment token is never
shown to the registry. The same token again gets the first answer back and nothing new. Red before V0683 83-PB: there is
no a2a source (the spec names an unknown plugin).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import uuid

import httpx
import pytest

import proxy_fake as F
import test_proxy_park as PK
from test_proxy_park import broker, fake_plugins  # noqa: F401  (fixtures)
from theprotocol.payment.verifier import PaymentVerifier

CALLER = "did:theprotocol:caller-of-the-machine"


class Payments:
    """The registry's verify route, as the verifier sees it: each token's answer, and every token it was shown."""

    def __init__(self):
        self.shown: list = []
        self.answers: dict = {}

    def token(self, *, amount="5", target=F.DID, valid=True) -> str:
        tok = "apt_" + uuid.uuid4().hex + uuid.uuid4().hex
        tid = "pay-" + uuid.uuid4().hex[:12]
        self.answers[tok] = ({"valid": True, "token_id": tid, "target_agent_did": target, "amount": amount,
                              "caller_did": CALLER, "contract_id": "ctr-1", "status": "CONSUMED"} if valid
                             else {"valid": False, "error": "Token expired"})
        return tok

    def tid(self, tok: str) -> str:
        return self.answers[tok]["token_id"]


@pytest.fixture
def pay(monkeypatch):
    p = Payments()

    async def verify(self, registry_url, token):
        p.shown.append(token)
        return dict(p.answers.get(token) or {"valid": False, "error": "unknown token"})
    monkeypatch.setattr(PaymentVerifier, "_verify_with_registry", verify)
    return p


def _doc(tmp_path, port, *, ready=None, with_park=True, listen=None, **kw):
    machine = {"charge": {"path": "$.payload.charge", "required": False},
               "fault": {"path": "$.payload.fault", "required": False}}
    doc = PK._doc(tmp_path, machine=machine, **kw)
    cfg = {"listen": listen or f"127.0.0.1:{port}", "path": "/a2a", "min_amount": "2"}
    if ready is not None:
        cfg["ready"] = ready
    doc["sources"]["jobs"] = {"type": "a2a", "config": cfg}
    doc["mappings"].append({"name": "jobs", "version": 1, "from": "jobs", "to": "export",
                            "fields": {"token_id": "$.payload.payment.token_id",
                                       "parts": "$.payload.message.parts"}})
    if not with_park:
        doc["service"].pop("park")
    return doc


def _proxy(tmp_path, reg, port, **kw):
    from theprotocol.proxy.runtime import Proxy
    from theprotocol.proxy.spec import parse
    p = Proxy(parse(_doc(tmp_path, port, **kw), base=tmp_path), transport=reg.transport, service=False, poll_s=0.01,
              report_every_s=0.05, park_repeat_s=60.0)
    p.report_floor_s = 0.02
    return p


def _send(text="lift pallet 7 to bay 3", method="message/send"):
    return {"jsonrpc": "2.0", "id": "req-1", "method": method,
            "params": {"message": {"role": "user", "messageId": "m-1", "parts": [{"kind": "text", "text": text}]}}}


async def _post(port, doc, token=None, raw=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Payment-Token"] = token
    async with httpx.AsyncClient() as http:
        return await http.post(f"http://127.0.0.1:{port}/a2a", headers=headers,
                               content=raw if raw is not None else json.dumps(doc).encode())


def _machine(p):
    return p.sources["machine"]


async def _ready(p, state="idle", charge=None, fault=None):
    payload = {"state": state}
    if charge is not None:
        payload["charge"] = charge
    if fault is not None:
        payload["fault"] = fault
    _machine(p).put(**payload)
    await PK._until(lambda: (p.park["machine"] or {}).get("state") == state and p.park["required"] is False,
                    what=f"the machine reading {state} and the registry's state")


def _rows(p, mapping="jobs"):
    return [r for r in p.outbox._x("SELECT key, record FROM outbox WHERE mapping = ?", (mapping,)).fetchall()]


# ── not ready: 503, the payment never shown ───────────────────────────────────────────────────────────────────────

async def _no_reading(p, reg):
    pass


async def _parked(p, reg):
    await _ready(p, "parked")


async def _offline(p, reg):
    await _ready(p, "offline")


async def _park_requested(p, reg):
    await _ready(p, "park_requested")


async def _stale(p, reg):
    await _ready(p, "idle")
    p._park_seen_at -= 61                            # the reading is older than max_age_s (60 by default)


async def _low_charge(p, reg):
    await _ready(p, "idle", charge=12)               # min_charge 30


async def _no_charge(p, reg):
    await _ready(p, "idle")                          # a floor is set and the machine reports no charge


async def _fault(p, reg):
    await _ready(p, "idle", fault=[{"error_type": "driveFault"}])   # the vehicle stands still with a FATAL error


async def _park_required(p, reg):
    await _ready(p, "working")
    reg.open_requests = ["permit_revoked"]
    await PK._until(lambda: p.park["required"] is True, what="park required")


async def _held(p, reg):
    await _ready(p, "idle")
    reg.park_on = False                              # freeze only: the agent held, no park request
    await PK._until(lambda: p.park["choice"] == "freeze_only", what="the owner's choice")
    reg.status = "suspended"
    await PK._until(lambda: (p.park["reading"] or {}).get("status") == "suspended", what="the suspension")
    assert p.park["required"] is False               # freeze only: what holds the work is the suspension itself


async def _paused(p, reg):
    await _ready(p, "idle")
    p.outbox.set_switch("pause", True)


async def _evidence_down(p, reg):
    await _ready(p, "idle")
    p.evidence_down = {"why": "no room left for the evidence", "since": "2026-12-07T21:00:00Z"}


NOT_READY = [
    (_no_reading, None, "no reading of the machine yet"),
    (_parked, None, "the machine reads parked"),
    (_offline, None, "the machine reads offline"),
    (_park_requested, None, "the machine reads park_requested"),
    (_stale, None, "s old"),
    (_low_charge, {"min_charge": 30}, "below 30"),
    (_no_charge, {"min_charge": 30}, "reports no charge"),
    (_fault, None, "reports a fatal error"),
    (_park_required, None, "a park is required"),
    (_held, None, "held at its registry"),
    (_paused, None, "the proxy is paused"),
    (_evidence_down, None, "the evidence cannot be written"),
]


@pytest.mark.parametrize("setup,ready,why", NOT_READY, ids=[s.__name__.strip("_") for s, _r, _w in NOT_READY])
async def test_while_the_machine_cannot_take_work_the_caller_gets_503_and_the_payment_is_never_shown(
        broker, tmp_path, pay, setup, ready, why):
    reg = PK.ParkRegistry()
    port = PK._port()
    extra = {"evidence": {"sink": "export", "record": ["delivered"]}} if setup is _evidence_down else {}
    p = _proxy(tmp_path, reg, port, ready={**(ready or {}), "retry_after_s": 45}, **extra)
    async with PK._running(p):
        await setup(p, reg)
        assert p.machine_ready(max_age_s=60, min_charge=(ready or {}).get("min_charge"))[1].find(why) >= 0
        tok = pay.token()
        r = await _post(port, _send(), tok)
        assert r.status_code == 503 and r.headers["Retry-After"] == "45"
        err = r.json()["error"]
        assert "the machine is not available now" in err["message"] and "no payment was taken" in err["message"]
        assert why not in err["message"]                 # the reason stays on the box
        assert pay.shown == []                           # the registry never saw the token
        assert _rows(p) == []
        assert PK._count(p, "tp_proxy_inbound_total", source="jobs", result="not_ready") == 1



async def test_a_fatal_error_holds_the_work_until_a_reading_without_one(broker, tmp_path, pay):
    """A FATAL error does not change the state word (a stopped vehicle with a drive fault reads idle), so the mapped fault
    holds the work by itself; the next reading without one makes the machine ready again."""
    reg = PK.ParkRegistry()
    port = PK._port()
    p = _proxy(tmp_path, reg, port)
    async with PK._running(p):
        await _ready(p, "idle", fault=[{"error_type": "driveFault"}])
        assert p.machine_ready() == (False, "the machine reports a fatal error")
        assert p.status()["park"]["fault"] is True
        r = await _post(port, _send(), pay.token())
        assert r.status_code == 503 and pay.shown == [] and _rows(p) == []
        _machine(p).put(state="idle", fault=[])            # an empty list is no error
        await PK._until(lambda: p.machine_ready()[0] is True, what="the reading without a fatal error")
        _machine(p).put(state="idle", fault=[{"error_type": "driveFault"}])
        await PK._until(lambda: p.machine_ready()[0] is False, what="the fault again")
        _machine(p).put(state="idle")                      # the field gone: the vehicle reports no error
        await PK._until(lambda: p.machine_ready()[0] is True, what="the reading with no fault field")
        assert p.status()["park"]["fault"] is False
        tok = pay.token()
        r = await _post(port, _send(), tok)
        assert r.status_code == 200 and pay.shown == [tok]


# ── ready and paid ────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("state", ["idle", "working"])
async def test_ready_and_paid_makes_one_record_named_by_the_token_id_without_the_token(broker, tmp_path, pay, state):
    reg = PK.ParkRegistry()
    port = PK._port()
    p = _proxy(tmp_path, reg, port, ready={"min_charge": 30})
    async with PK._running(p):
        await _ready(p, state, charge=80)
        tok = pay.token()
        r = await _post(port, _send(), tok)
        assert r.status_code == 200, r.text
        res = r.json()["result"]
        assert res == {"kind": "task", "id": pay.tid(tok), "status": {"state": "submitted"}}
        assert pay.shown == [tok]
        [(key, raw)] = _rows(p)
        assert tok not in raw                            # the token is a bearer secret: never kept
        rec = json.loads(raw)
        assert rec["record_id"] == pay.tid(tok)
        assert rec["payload"]["payment"] == {"token_id": pay.tid(tok), "caller_did": CALLER, "amount": "5",
                                             "contract_id": "ctr-1", "issuer_registry": "https://registry.test"}
        assert rec["payload"]["message"]["parts"] == [{"kind": "text", "text": "lift pallet 7 to bay 3"}]
        assert PK._count(p, "tp_proxy_inbound_total", source="jobs", result="accepted") == 1


async def test_the_same_token_again_gets_the_first_answer_and_nothing_new_even_after_a_restart(broker, tmp_path, pay):
    reg = PK.ParkRegistry()
    port = PK._port()
    p = _proxy(tmp_path, reg, port)
    tok = pay.token()
    async with PK._running(p):
        await _ready(p, "idle")
        first = await _post(port, _send(), tok)
        again = await _post(port, _send("lift pallet 8 instead"), tok)
        assert first.status_code == again.status_code == 200
        assert again.json()["result"] == first.json()["result"]
        assert len(_rows(p)) == 1
        assert PK._count(p, "tp_proxy_inbound_total", source="jobs", result="repeat") == 1
    p2 = _proxy(tmp_path, reg, port)                     # the same state file: the token ids it took are kept there
    async with PK._running(p2):
        await _ready(p2, "idle")
        third = await _post(port, _send(), tok)
        assert third.status_code == 200 and third.json()["result"] == first.json()["result"]
        assert len(_rows(p2)) == 1
        rows = p2.outbox._x("SELECT scope, key, value FROM state").fetchall()
        assert [r for r in rows if tok in json.dumps(r)] == []      # the token is never kept
        [(scope, key, _v)] = [r for r in rows if r[0] == "source:jobs"]
        assert key == "token:" + hashlib.sha256(pay.tid(tok).encode()).hexdigest()  # the token id's digest names it


async def test_a_mapped_charge_stays_on_the_box_and_the_status_report_carries_state_and_read_at_only(broker, tmp_path):
    reg = PK.ParkRegistry()
    p = _proxy(tmp_path, reg, PK._port())
    async with PK._running(p):
        await _ready(p, "idle", charge=64)
        n = len(reg.reports)
        await PK._until(lambda: any("machine" in r for r in reg.reports[n:]), what="a report with the machine")
        sent = [r["machine"] for r in reg.reports[n:] if "machine" in r][-1]
        assert set(sent) == {"state", "read_at"} and sent["state"] == "idle"
        assert p.status()["park"]["charge"] == 64.0 and p.machine_ready(min_charge=60) == (True, "")


@pytest.mark.parametrize("kind", ["invalid", "other_agent", "too_little", "none"])
async def test_a_refused_payment_answers_402_and_keeps_nothing(broker, tmp_path, pay, kind):
    reg = PK.ParkRegistry()
    port = PK._port()
    p = _proxy(tmp_path, reg, port)
    async with PK._running(p):
        await _ready(p, "idle")
        tok = {"invalid": lambda: pay.token(valid=False), "other_agent": lambda: pay.token(target="did:theprotocol:x"),
               "too_little": lambda: pay.token(amount="1"), "none": lambda: None}[kind]()
        r = await _post(port, _send(), tok)
        assert r.status_code == 402 and r.json()["error"]["code"] == -32002
        assert _rows(p) == []
        assert PK._count(p, "tp_proxy_inbound_total", source="jobs", result="payment_refused") == 1


@pytest.mark.parametrize("raw,doc,code", [
    (b"{not json", None, -32700),
    (None, {**_send(), "method": "tasks/get"}, -32601),
    (None, {**_send(), "params": {"message": {"parts": []}}}, -32602),
    (None, {**_send(), "jsonrpc": "1.0"}, -32600),
], ids=["not_json", "other_method", "no_parts", "not_jsonrpc_2"])
async def test_a_request_it_cannot_read_answers_400_before_any_check(broker, tmp_path, pay, raw, doc, code):
    reg = PK.ParkRegistry()
    port = PK._port()
    p = _proxy(tmp_path, reg, port)
    async with PK._running(p):
        await _ready(p, "idle")
        r = await _post(port, doc, pay.token(), raw=raw)
        assert r.status_code == 400 and r.json()["error"]["code"] == code
        assert pay.shown == [] and _rows(p) == []


async def test_the_older_method_name_tasks_send_is_taken_too(broker, tmp_path, pay):
    reg = PK.ParkRegistry()
    port = PK._port()
    p = _proxy(tmp_path, reg, port)
    async with PK._running(p):
        await _ready(p, "idle")
        tok = pay.token()
        r = await _post(port, _send(method="tasks/send"), tok)
        assert r.status_code == 200 and r.json()["result"]["id"] == pay.tid(tok)


async def test_a_dry_run_answers_503_after_the_machine_check_and_never_shows_the_payment(broker, tmp_path, pay):
    from theprotocol.proxy.runtime import Proxy
    from theprotocol.proxy.spec import parse
    reg = PK.ParkRegistry()
    port = PK._port()
    p = Proxy(parse(_doc(tmp_path, port), base=tmp_path), transport=reg.transport, service=False, poll_s=0.01,
              report_every_s=0.05, park_repeat_s=60.0, dry_run=True)
    p.report_floor_s = 0.02
    stop = asyncio.Event()
    task = asyncio.ensure_future(p.run(stop=stop))
    try:
        await PK._until(lambda: p.sources["jobs"].port is not None, what="the receiver")
        _machine(p).put(state="idle")
        await PK._until(lambda: (p.park["machine"] or {}).get("state") == "idle", what="the machine reading idle")
        assert p.machine_ready()[0] is True                  # the machine could take it: the dry run is what refuses
        r = await _post(port, _send(), pay.token())
        assert r.status_code == 503 and "dry run" in r.json()["error"]["message"]
        assert pay.shown == [] and _rows(p) == []
    finally:
        stop.set()
        await asyncio.wait_for(task, 20)
        p.close()


# ── the spec and the start ─────────────────────────────────────────────────────────────────────────────────────────

def test_the_spec_refuses_an_a2a_source_without_the_park_loops_machine_reading(tmp_path):
    from theprotocol.proxy.spec import SpecError, parse
    with pytest.raises(SpecError) as e:
        parse(_doc(tmp_path, PK._port(), with_park=False), base=tmp_path)
    assert any("an a2a source takes work only while the machine can do it" in s for s in e.value.problems)


async def test_the_receiver_listens_on_a_loopback_address_only(tmp_path):
    from theprotocol.proxy.plugins import PluginError
    from theprotocol.proxy.sources.a2a import A2ASource
    from types import SimpleNamespace
    ctx = SimpleNamespace(registry_url="https://registry.test", agent_did=F.DID, logger=None, dry_run=False)
    src = A2ASource({"listen": "0.0.0.0:0"}, ctx)
    with pytest.raises(PluginError, match="loopback address only"):
        await src.start()
