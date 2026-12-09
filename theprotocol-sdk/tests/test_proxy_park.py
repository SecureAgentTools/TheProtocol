"""V0683 83-PH: the park loop (service.park).

Safe-park is a request, not a state. Whether park is required comes from the registry: the answer to the status report
(its state), a refusal typed agent_suspended or agent_revoked at the report or at the token route, a signed anchor's
answer, and the signed agent.safe_park_requested event. The newest reading wins; any other refusal, and no answer,
change nothing. While park is required and the machine does not read parked, the proxy asks the machine's controller to
come to rest on the MQTT sink's control lane: a fresh request (its own id, made now) when park becomes required, at each
reconnect (the broker's control lane, or the registry after it could not be reached), when the machine starts moving
under an order, and every repeat_s; after the controller declined, only at a reconnect or an order's start. When park is
no longer required nothing is sent: no resume. Each outcome is a line of the evidence and rides the next status report
and signed anchor.

The registry here (ParkRegistry) answers with the state the registry keeps (services/safe_park.state in the registry:
{status, safe_park, park: {required, reasons: [{class, since}]}}) and refuses a suspended or revoked agent with its own
problem type. Red before V0683 83-PH: there is no park loop, and the spec refuses service.park.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import socket
import time
from datetime import datetime, timezone

import httpx
import pytest

import mqtt_fake as M
import proxy_fake as F
from theprotocol.proxy.sinks.mqtt import MqttSink

SUSPENDED = "https://docs.theprotocol.cloud/errors/agent_suspended"
REVOKED = "https://docs.theprotocol.cloud/errors/agent_revoked"
FORBIDDEN = "https://docs.theprotocol.cloud/errors/forbidden"
CID = "tp-fleet"
INSTANT = "uagv/v2/acme/agv-7/instantActions"
HOOK = "registry-webhook-secret-for-the-park-tests"
REPORT = "/api/v1/agents/me/proxy-status"

INSTANT_SCHEMA = {
    "type": "object", "required": ["actions"], "additionalProperties": False,
    "properties": {"actions": {"type": "array", "minItems": 1, "items": {
        "type": "object", "required": ["actionType", "actionId"],
        "properties": {"actionType": {"enum": ["startPause", "stopPause", "cancelOrder"]},
                       "actionId": {"type": "string"}}}}}}
ORDER_SCHEMA = {"type": "object", "required": ["orderId"], "properties": {"orderId": {"type": "string"}}}


@pytest.fixture(autouse=True)
def fake_plugins(monkeypatch):
    from theprotocol.proxy import plugins
    monkeypatch.setitem(plugins.BUILTINS["source"], "machine_source", "proxy_fake:MachineSource")


@pytest.fixture
def broker(monkeypatch):
    b = M.FakeBroker()
    monkeypatch.setattr(MqttSink, "link_factory", staticmethod(b.pub_link))
    return b


class ParkRegistry(F.FakeRegistry):
    """The fake registry, keeping the agent's state as the registry does: its status, the owner's choice (freeze only,
    or freeze and a park request) and the open park requests. While the agent is active its status report is answered
    with that state; while it is suspended or revoked the token route and admission refuse it with the problem type of
    its own; the signed anchor route answers with the state at any time. `report_answer` (status, body) replaces the
    report's answer; `tls_fails` makes the report's connection fail its certificate check."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.status = "active"
        self.park_on = True
        self.open_requests: list = []
        self.report_answer = None
        self.tls_fails = False
        self.reports: list = []
        self.signed: list = []

    def state(self) -> dict:
        reasons = []
        if self.park_on:
            if self.status == "suspended":
                reasons.append({"class": "suspended", "since": "2026-12-07T17:00:00Z"})
            elif self.status == "revoked":
                reasons.append({"class": "revoked", "since": None})
            reasons.extend({"class": c, "since": "2026-12-07T17:00:00Z"} for c in self.open_requests)
        return {"status": self.status, "safe_park": "freeze_and_park" if self.park_on else "freeze_only",
                "park": {"required": bool(reasons), "reasons": reasons}}

    def _held(self, path: str) -> httpx.Response:
        kind = SUSPENDED if self.status == "suspended" else REVOKED
        return httpx.Response(403, json={"type": kind, "title": "Forbidden", "status": 403,
                                         "detail": f"This agent is {self.status}", "instance": path})

    def handle(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        if path == "/api/v1/auth/agent/token" and self.status != "active":
            self.calls.append({"method": method, "path": path, "key": None, "auth": ""})
            return self._held(path)
        if path == REPORT and method == "POST":
            self.calls.append({"method": method, "path": path, "key": request.headers.get("idempotency-key"),
                               "auth": ""})
            if self.tls_fails:
                raise httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed",
                                         request=request)
            if not self._authorized(request):
                return httpx.Response(401, json={"detail": "Could not validate credentials"})
            if self.status != "active":
                return self._held(path)
            body = json.loads(request.content)
            self.reports.append(body)
            if self.report_answer is not None:
                status, answer = self.report_answer
                return httpx.Response(status, json=answer)
            out = {"ok": True, "reported_at": "2026-12-07T17:00:01Z", "state": self.state()}
            if "anchor" in body:
                a = body["anchor"]
                out["anchor"] = {"taken": True, "seq": a["seq"], "key_id": a["key_id"],
                                 "received_at": "2026-12-07T17:00:01Z"}
            return httpx.Response(200, json=out)
        if path == "/api/v1/evidence-anchors" and method == "POST":
            self.calls.append({"method": method, "path": path, "key": None,
                               "auth": request.headers.get("authorization", "")})
            anchor = json.loads(request.content)
            self.signed.append(anchor)
            return httpx.Response(200, json={"taken": True, "seq": anchor["seq"], "key_id": anchor["key_id"],
                                             "received_at": "2026-12-07T17:00:01Z", "state": self.state()})
        return super().handle(request)


# ── helpers ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def _schema(tmp_path, name, doc):
    raw = json.dumps(doc, sort_keys=True).encode()
    path = tmp_path / f"{name}.schema.json"
    path.write_bytes(raw)
    return str(path), hashlib.sha256(raw).hexdigest()


def _port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _doc(tmp_path, *, park=None, machine=None, events_port=None, anchors=False, evidence=None):
    from theprotocol.proxy.evidence import keygen
    instant, instant_pin = _schema(tmp_path, "instant", INSTANT_SCHEMA)
    order, order_pin = _schema(tmp_path, "order", ORDER_SCHEMA)
    if not (tmp_path / "evidence.pem").exists():
        keygen(str(tmp_path / "evidence.pem"))
    topics = {"order": {"template": "uagv/v2/{manufacturer}/{serial_number}/order", "schema_file": order,
                        "schema_sha256": order_pin},
              "instant": {"template": "uagv/v2/{manufacturer}/{serial_number}/instantActions", "lane": "control",
                          "schema_file": instant, "schema_sha256": instant_pin}}
    sinks = {"fleet": {"type": "mqtt", "config": {"host": "broker.test", "client_id": CID, "topics": topics,
                                                  "puback_timeout_s": 0.3, "connect_timeout_s": 0.3}},
             "export": {"type": "evidence", "config": {"dir": str(tmp_path / "export"),
                                                       "signing_key": "file:evidence.pem"}}}
    sources = {"machine": {"type": "machine_source", "config": {}}}
    if events_port is not None:
        (tmp_path / "hook.txt").write_text(HOOK)
        sources["events"] = {"type": "theprotocol_events",
                             "config": {"listen": f"127.0.0.1:{events_port}", "path": "/in/tp",
                                        "secret": "file:hook.txt"}}
    m = {"source": "machine", "state": "$.payload.state",
         "read_at": {"path": "$.payload.read_at", "required": False},
         "answer": {"path": "$.payload.answer", "required": False},
         "answer_for": {"path": "$.payload.answer_for", "required": False},
         "order": {"path": "$.payload.order", "required": False}}
    m.update(machine or {})
    p = {"sink": "fleet", "topic": "instant", "vars": {"manufacturer": "acme", "serial_number": "agv-7"},
         "payload": {"actions": [{"actionType": "startPause", "actionId": "{park_id}"}]},
         "evidence": "export", "machine": m}
    p.update(park or {})
    service = {"enabled": False, "park": p}
    if anchors:
        service["anchors"] = {"sink": "export", "every_s": 3600}
    extra = {"evidence": evidence} if evidence is not None else {}
    return F.spec_doc(tmp_path, sources=sources, actions={}, sinks=sinks,
                      mappings=[{"name": "machine", "version": 1, "from": "machine", "to": "export",
                                 "fields": {"state": "$.payload.state"}}],
                      service=service, **extra)


def _proxy(tmp_path, reg, *, repeat_s=60.0, report_every_s=0.05, **kw):
    from theprotocol.proxy.runtime import Proxy
    from theprotocol.proxy.spec import parse
    p = Proxy(parse(_doc(tmp_path, **kw), base=tmp_path), transport=reg.transport, service=False, poll_s=0.01,
              report_every_s=report_every_s, park_repeat_s=repeat_s)
    p.report_floor_s = 0.02
    return p


async def _until(cond, timeout=3.0, what="the condition"):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not cond():
        if loop.time() > end:
            raise AssertionError(f"timed out waiting for {what}")
        await asyncio.sleep(0.005)


@contextlib.asynccontextmanager
async def _running(p):
    stop = asyncio.Event()
    task = asyncio.ensure_future(p.run(stop=stop))
    try:
        await _until(lambda: p.targets["fleet"].control_connected(), what="the control lane")
        yield p
    finally:
        stop.set()
        await asyncio.wait_for(task, 20)
        p.close()


def _requests(broker) -> list:
    """The park requests the broker took, oldest first: each one's actionId."""
    return [json.loads(pl)["actions"][0]["actionId"] for (_, topic, pl, *_rest) in broker.published if topic == INSTANT]


def _reports(reg) -> list:
    return [c for c in reg.calls if c["path"] == REPORT]


def _count(p, metric, **labels) -> float:
    return p.counters.get((metric, tuple(sorted((k, str(v)) for k, v in labels.items()))), 0)


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _park_delivery(i, requested_at):
    """agent.safe_park_requested as the registry's webhook service sends it: signed as sent (hex HMAC-SHA256)."""
    doc = {"id": f"dlv-park-{i}", "event": "agent.safe_park_requested", "agent_did": F.DID,
           "timestamp": datetime.now(timezone.utc).isoformat(),
           "data": {"agent_did": F.DID, "reason": "suspended", "requested_at": requested_at, "park_deadline_s": 60}}
    body = json.dumps(doc, sort_keys=True)
    return body, hmac.new(HOOK.encode(), body.encode(), hashlib.sha256).hexdigest()


async def _post(port, body, sig):
    async with httpx.AsyncClient() as http:
        return await http.post(f"http://127.0.0.1:{port}/in/tp", content=body.encode(),
                               headers={"Content-Type": "application/json", "X-TheProtocol-Signature": sig})


def _park_lines(tmp_path) -> list:
    out = []
    for f in sorted((tmp_path / "export").glob("evidence-*.jsonl")):
        for ln in f.read_text().splitlines():
            ev = json.loads(ln)["event"]
            if ev["event_type"] == "proxy.park_request":
                out.append(ev["data"])
    return out


# ── when park is required ────────────────────────────────────────────────────────────────────────────────────────────

async def test_park_required_in_the_report_answer_sends_one_fresh_request_that_carries_its_own_id(broker, tmp_path):
    reg = ParkRegistry()
    p = _proxy(tmp_path, reg)
    async with _running(p):
        await _until(lambda: p.park["required"] is False, what="the first state answer")
        assert not _requests(broker)
        reg.open_requests = ["permit_revoked"]          # a permit naming the machine was revoked
        await _until(lambda: _requests(broker), what="a park request")
        await asyncio.sleep(0.25)                       # five more reports: park was already required, no new request
        [rid] = _requests(broker)
        assert rid.startswith("tp-park-") and rid == p.park["last"]["id"]
        assert p.park["last"]["outcome"] == "requested"
        assert p.park["reading"]["via"] == "report" and p.park["reading"]["reasons"] == ["permit_revoked"]
        assert _count(p, "tp_proxy_park_requests_total", reason="required") == 1


async def test_while_the_evidence_cannot_be_written_park_requests_still_go(broker, tmp_path, monkeypatch):
    """V0683 83-PH: no new work goes out while the evidence cannot be written, but a park request lowers risk: it goes,
    from the park loop's current reading."""
    from theprotocol.proxy.evidence import EvidenceSink
    monkeypatch.setattr(EvidenceSink, "writable", lambda self: "no room left for the evidence")
    reg = ParkRegistry()
    p = _proxy(tmp_path, reg, evidence={"sink": "export", "record": ["delivered", "spec"]})
    p.evidence_probe_s = (0.02, 0.02)
    async with _running(p):
        await _until(lambda: p.evidence_down is not None, what="the evidence down")
        assert p._work_held() and set(p._held()) == {"machine"}
        reg.open_requests = ["permit_revoked"]
        await _until(lambda: _requests(broker), what="a park request while the work is held")
        assert p.park["last"]["outcome"] == "requested" and p.evidence_down is not None


async def test_with_the_owners_choice_of_freeze_only_a_suspension_sends_no_park_request(broker, tmp_path):
    reg = ParkRegistry()
    reg.park_on = False
    p = _proxy(tmp_path, reg, repeat_s=0.05)
    async with _running(p):
        await _until(lambda: p.park["choice"] == "freeze_only", what="the owner's choice")
        reg.status = "suspended"
        await _until(lambda: (p.park["reading"] or {}).get("status") == "suspended", what="the suspension's refusal")
        await asyncio.sleep(0.25)
        assert p.park["required"] is False and not _requests(broker)


async def test_when_park_is_no_longer_required_nothing_is_sent(broker, tmp_path):
    reg = ParkRegistry()
    reg.open_requests = ["permit_revoked"]
    p = _proxy(tmp_path, reg, repeat_s=0.05)
    async with _running(p):
        await _until(lambda: _requests(broker), what="a park request")
        reg.open_requests = []
        await _until(lambda: p.park["required"] is False, what="park no longer required")
        n = len(broker.published)
        await asyncio.sleep(0.3)                        # six repeat intervals
        assert len(broker.published) == n               # no resume, and no more requests


@pytest.mark.parametrize("answer,park", [
    # the text says suspended; the type does not: it is never read as park
    ({"type": FORBIDDEN, "title": "Forbidden", "status": 403, "detail": "This agent is suspended"}, False),
    ({"type": SUSPENDED, "title": "Forbidden", "status": 403, "detail": "Forbidden"}, True),
    ({"type": REVOKED, "title": "Forbidden", "status": 403, "detail": "Forbidden"}, True),
], ids=["forbidden", "agent_suspended", "agent_revoked"])
async def test_only_a_refusal_typed_agent_suspended_or_agent_revoked_reads_as_park(broker, tmp_path, answer, park):
    reg = ParkRegistry()
    p = _proxy(tmp_path, reg)
    async with _running(p):
        await _until(lambda: p.park["required"] is False, what="the first state answer")
        reg.report_answer = (403, answer)
        n = len(_reports(reg))
        await _until(lambda: len(_reports(reg)) >= n + 4, what="four refused reports")
        await asyncio.sleep(0.05)
        assert p.park["required"] is park
        assert bool(_requests(broker)) is park


async def test_a_typed_refusal_at_the_token_route_does_not_stop_the_proxy_and_it_asks_for_park(broker, tmp_path):
    from theprotocol.proxy import service
    reg = ParkRegistry()
    reg.status = "suspended"                            # suspended before the proxy starts: no token is issued
    p = _proxy(tmp_path, reg)
    async with _running(p):
        await _until(lambda: _requests(broker), what="a park request")
        assert p.park["reading"]["via"] == "token"
        assert p.status()["identity"]["held"] == "suspended"
        code, body = service.health(p)
        assert (code, body["status"]) == (200, "degraded")
        assert "tp_proxy_park_required 1" in service.render_metrics(p)


async def test_once_a_held_agents_token_runs_out_the_token_routes_typed_refusal_is_the_reading(broker, tmp_path):
    reg = ParkRegistry(token_ttl=1.0)                   # inside the renewal margin: every call asks the token route
    p = _proxy(tmp_path, reg)
    async with _running(p):
        await _until(lambda: p.park["required"] is False, what="the first state answer")
        reg.status = "revoked"
        await _until(lambda: _requests(broker), what="a park request")
        assert p.park["reading"]["via"] == "token" and p.park["reading"]["status"] == "revoked"


async def test_credentials_the_registry_refuses_still_stop_the_start(broker, tmp_path):
    from theprotocol.proxy.identity import IdentityError
    reg = ParkRegistry(client_secret="another-secret-entirely")
    p = _proxy(tmp_path, reg)
    with pytest.raises(IdentityError) as e:
        await p.start()
    assert e.value.status == 401
    await p.stop()
    p.close()


async def test_a_park_event_older_than_the_newest_reading_changes_nothing_and_a_newer_one_counts(broker, tmp_path):
    port = _port()
    reg = ParkRegistry()
    p = _proxy(tmp_path, reg, events_port=port)
    async with _running(p):
        await _until(lambda: p.park["required"] is False and p.sources["events"].port, what="a state answer")
        body, sig = _park_delivery(1, _iso(time.time() - 30))        # delivered late: a reading since says no
        assert (await _post(port, body, sig)).status_code == 202
        await _until(lambda: _count(p, "tp_proxy_park_readings_total", via="webhook", required="true") == 1,
                     what="the event read")
        await asyncio.sleep(0.1)
        assert p.park["required"] is False and not _requests(broker)
        reg.tls_fails = True                            # the state cannot be read now: the event counts
        n = len(_reports(reg))
        await _until(lambda: len(_reports(reg)) >= n + 2, what="reports that fail their certificate check")
        body, sig = _park_delivery(2, _iso(time.time()))
        assert (await _post(port, body, sig)).status_code == 202
        await _until(lambda: _requests(broker), what="a park request")
        assert p.park["required"] is True and p.park["reading"]["via"] == "webhook"


async def test_a_signed_park_event_makes_the_proxy_read_its_state_at_once(broker, tmp_path):
    port = _port()
    reg = ParkRegistry()
    p = _proxy(tmp_path, reg, events_port=port, report_every_s=30.0)
    async with _running(p):
        await _until(lambda: len(_reports(reg)) == 1 and p.sources["events"].port, what="the first report")
        reg.status = "suspended"
        body, sig = _park_delivery(1, _iso(time.time()))
        assert (await _post(port, body, sig)).status_code == 202
        await _until(lambda: len(_reports(reg)) == 2, timeout=2.0, what="a report at once, not in 30 s")
        await _until(lambda: (p.park["reading"] or {}).get("via") == "report", what="the state read")
        assert p.park["required"] is True


# ── how often it asks ────────────────────────────────────────────────────────────────────────────────────────────────

async def test_a_machine_that_reads_parked_is_asked_no_more(broker, tmp_path):
    reg = ParkRegistry()
    reg.open_requests = ["permit_revoked"]
    p = _proxy(tmp_path, reg, repeat_s=0.05)
    async with _running(p):
        await _until(lambda: _requests(broker), what="a park request")
        p.sources["machine"].put(state="parked", read_at=_iso(time.time()))
        await _until(lambda: (p.park["last"] or {}).get("outcome") == "parked", what="parked")
        n = len(_requests(broker))
        await asyncio.sleep(0.3)
        assert len(_requests(broker)) == n
        assert p.park["machine"]["state"] == "parked"


async def test_while_park_is_required_a_fresh_request_goes_every_repeat_s_and_never_faster(broker, tmp_path):
    reg = ParkRegistry()
    reg.open_requests = ["permit_revoked"]
    p = _proxy(tmp_path, reg, repeat_s=0.1)
    async with _running(p):
        await _until(lambda: _requests(broker), what="the first park request")
        await asyncio.sleep(0.55)
        ids = _requests(broker)
        assert 4 <= len(ids) <= 8, ids                  # about one every 0.1 s
        assert len(set(ids)) == len(ids)                # each one fresh, with its own id
        assert _count(p, "tp_proxy_park_requests_total", reason="repeat") >= 3


async def test_after_a_decline_it_asks_again_only_at_a_broker_reconnect_or_an_order_start(broker, tmp_path):
    reg = ParkRegistry()
    p = _proxy(tmp_path, reg, repeat_s=0.05)
    machine = p.sources["machine"]

    async def decline():
        rid = p.park["last"]["id"]
        machine.put(state="working", order="o-1", answer="declined", answer_for=rid)
        await _until(lambda: p.park["last"]["outcome"] == "declined", what="the decline")
        n = len(_requests(broker))
        await asyncio.sleep(0.3)                        # six repeat intervals: none
        assert len(_requests(broker)) == n
        return n

    async with _running(p):
        machine.put(state="working", order="o-1")
        await _until(lambda: (p.park["machine"] or {}).get("state") == "working", what="the machine at work")
        reg.open_requests = ["permit_revoked"]
        await _until(lambda: _requests(broker), what="a park request")
        n = await decline()
        broker.drop()                                   # both lanes drop and connect again
        await _until(lambda: len(_requests(broker)) == n + 1, what="a request at the reconnect")
        assert _count(p, "tp_proxy_park_requests_total", reason="reconnect") == 1
        n = await decline()
        machine.put(state="working", order="o-2")       # another order: the machine starts moving under it
        await _until(lambda: len(_requests(broker)) == n + 1, what="a request at the order's start")
        assert _count(p, "tp_proxy_park_requests_total", reason="order") == 1


async def test_after_a_decline_a_reconnect_to_the_registry_asks_again(broker, tmp_path):
    reg = ParkRegistry()
    reg.open_requests = ["permit_revoked"]
    p = _proxy(tmp_path, reg, repeat_s=0.05)
    async with _running(p):
        await _until(lambda: _requests(broker), what="a park request")
        p.sources["machine"].put(state="working", answer="declined", answer_for=p.park["last"]["id"])
        await _until(lambda: p.park["last"]["outcome"] == "declined", what="the decline")
        n = len(_requests(broker))
        reg.report_answer = (503, {"detail": "registry unavailable"})
        m = len(_reports(reg))
        await _until(lambda: len(_reports(reg)) >= m + 3, what="reports the registry could not take")
        assert len(_requests(broker)) == n
        reg.report_answer = None
        await _until(lambda: len(_requests(broker)) == n + 1, what="a request at the registry's return")
        assert _count(p, "tp_proxy_park_requests_total", reason="registry") == 1


async def test_a_broker_cut_longer_than_the_age_limit_gives_a_fresh_request_at_the_reconnect(broker, tmp_path):
    reg = ParkRegistry()
    p = _proxy(tmp_path, reg, repeat_s=0.05, park={"max_age_ms": 200})
    async with _running(p):
        await _until(lambda: p.park["required"] is False, what="the first state answer")
        broker.drop(reconnect=False)
        await _until(lambda: not p.targets["fleet"].control_connected(), what="the control lane's loss")
        reg.open_requests = ["permit_revoked"]
        await _until(lambda: (p.park["last"] or {}).get("outcome") == "unreachable", what="unreachable")
        await asyncio.sleep(0.3)                        # longer than the age limit
        assert not _requests(broker)
        broker.reconnect()
        await _until(lambda: _requests(broker), what="a request at the reconnect")
        rid = _requests(broker)[0]                      # the loop repeats every 0.05 s: later ones are its repeats
        [sent] = [r for r in p.targets["fleet"].control_log
                  if r.get("source") == f"park:{rid}" and r["result"] == "published"]
        assert sent["age_ms"] < 200                     # made at the reconnect, not kept from before the cut
        assert p.park["last"]["outcome"] == "requested" and p.park["last"]["id"] in _requests(broker)
    # while the lane was down no request was made: the evidence records it unreachable, then the fresh one (and only
    # the loop's repeats of a fresh request after it, each one the broker took)
    lines = [(ln["outcome"], ln["request_id"]) for ln in _park_lines(tmp_path)]
    assert lines[:2] == [("unreachable", None), ("requested", rid)]
    assert all(o == "requested" and r in _requests(broker) for o, r in lines[2:])


async def test_a_second_episode_with_the_lane_down_is_recorded_unreachable_with_no_request(broker, tmp_path):
    """Park required, asked, parked; no longer required; the machine works again; the broker goes; park required again.
    The second episode's first pass makes no request (the lane is down) and says so in the evidence, against no request:
    the first episode's parked request is history, not the answer."""
    reg = ParkRegistry()
    reg.open_requests = ["permit_revoked"]
    p = _proxy(tmp_path, reg)
    machine = p.sources["machine"]
    async with _running(p):
        await _until(lambda: _requests(broker), what="the first episode's request")
        rid = p.park["last"]["id"]
        machine.put(state="parked")
        await _until(lambda: p.park["last"]["outcome"] == "parked", what="parked")
        reg.open_requests = []
        await _until(lambda: p.park["required"] is False, what="park no longer required")
        machine.put(state="working")
        await _until(lambda: p.park["machine"]["state"] == "working", what="the machine at work again")
        broker.drop(reconnect=False)
        await _until(lambda: not p.targets["fleet"].control_connected(), what="the control lane's loss")
        n = len(_requests(broker))
        reg.open_requests = ["permit_revoked"]
        await _until(lambda: (p.park["last"] or {}).get("outcome") == "unreachable", what="the second episode's unreachable")
        assert p.park["last"]["id"] is None and len(_requests(broker)) == n
        broker.reconnect()
        await _until(lambda: len(_requests(broker)) > n, what="a request at the reconnect")
        fresh = _requests(broker)[n]
        await _until(lambda: [ln["outcome"] for ln in _park_lines(tmp_path)][3:4] == ["requested"], what="its line")
    lines = [(ln["outcome"], ln["request_id"]) for ln in _park_lines(tmp_path)]
    assert lines[:4] == [("requested", rid), ("parked", rid), ("unreachable", None), ("requested", fresh)]
    assert fresh != rid


async def test_a_broker_cut_that_takes_the_machines_link_too_gives_one_request_at_the_reconnect(broker, tmp_path):
    """The cut takes the vehicle's link as well: at the reconnect the lane asks once, and the vehicle's state coming
    back (offline, then working on the same order) is that same reconnect, not an order's start: no second request.
    Back from offline on another order it is an order's start."""
    reg = ParkRegistry()
    p = _proxy(tmp_path, reg, repeat_s=60.0)
    machine = p.sources["machine"]
    async with _running(p):
        machine.put(state="working", order="o-1")
        await _until(lambda: (p.park["machine"] or {}).get("state") == "working", what="the machine at work")
        broker.drop(reconnect=False)
        await _until(lambda: not p.targets["fleet"].control_connected(), what="the control lane's loss")
        machine.put(state="offline")                    # the link's last will names no order
        reg.open_requests = ["permit_revoked"]
        await _until(lambda: (p.park["last"] or {}).get("outcome") == "unreachable", what="unreachable")
        broker.reconnect()
        await _until(lambda: _requests(broker) and p.park["last"]["outcome"] == "requested", what="a request at the reconnect")
        machine.put(state="working", order="o-1")       # the vehicle's state, back on the same order
        await _until(lambda: _count(p, "tp_proxy_park_coalesced_total") == 1, what="the machine's return read")
        await asyncio.sleep(0.2)
        assert len(_requests(broker)) == 1
        assert _count(p, "tp_proxy_park_requests_total", reason="reconnect") == 1
        assert _count(p, "tp_proxy_park_requests_total", reason="order") == 0
        machine.put(state="offline")
        machine.put(state="working", order="o-2")       # back on another order: it took new work
        await _until(lambda: len(_requests(broker)) == 2, what="a request at the order's start")
        assert _count(p, "tp_proxy_park_requests_total", reason="order") == 1


async def test_the_machine_starting_an_order_is_asked_at_once(broker, tmp_path):
    reg = ParkRegistry()
    reg.open_requests = ["permit_revoked"]
    p = _proxy(tmp_path, reg, repeat_s=60.0)
    machine = p.sources["machine"]
    async with _running(p):
        machine.put(state="idle")
        await _until(lambda: _requests(broker) and (p.park["machine"] or {}).get("state") == "idle",
                     what="a park request and the machine idle")
        n = len(_requests(broker))
        machine.put(state="working", order="o-9")
        await _until(lambda: len(_requests(broker)) == n + 1, timeout=1.0, what="a request at once")
        assert _count(p, "tp_proxy_park_requests_total", reason="order") == 1


async def test_an_answer_that_fails_its_certificate_check_changes_nothing(broker, tmp_path):
    reg = ParkRegistry()
    reg.tls_fails = True
    reg.open_requests = ["permit_revoked"]              # the registry would say park; it cannot be read
    p = _proxy(tmp_path, reg, repeat_s=0.05)
    async with _running(p):
        await _until(lambda: len(_reports(reg)) >= 3, what="three reports")
        assert p.park["required"] is None and not _requests(broker)
        reg.tls_fails = False
        await _until(lambda: _requests(broker), what="a park request")
        reg.tls_fails, reg.open_requests = True, []     # the registry would now say no; it cannot be read
        n = len(_reports(reg))
        await _until(lambda: len(_reports(reg)) >= n + 3, what="three more reports")
        assert p.park["required"] is True               # the newest reading stands
        k = len(_requests(broker))
        await _until(lambda: len(_requests(broker)) > k, what="the loop still asking")


# ── what it records ──────────────────────────────────────────────────────────────────────────────────────────────────

async def test_each_park_outcome_is_a_line_of_the_evidence(broker, tmp_path):
    reg = ParkRegistry()
    reg.open_requests = ["permit_revoked"]
    p = _proxy(tmp_path, reg)
    machine = p.sources["machine"]
    async with _running(p):
        await _until(lambda: _requests(broker), what="a park request")
        rid = p.park["last"]["id"]
        machine.put(state="working", answer="declined", answer_for="tp-park-another")   # another request's: ignored
        machine.put(state="working", answer="acknowledged", answer_for=rid)
        machine.put(state="parked")
        await _until(lambda: p.park["last"]["outcome"] == "parked", what="parked")
    lines = _park_lines(tmp_path)
    assert [(ln["outcome"], ln["request_id"]) for ln in lines] == [
        ("requested", rid), ("acknowledged", rid), ("parked", rid)]
    assert all(ln["required_by"] == "report" for ln in lines)
    assert lines[-1]["machine"]["state"] == "parked"


async def test_the_status_report_carries_the_machine_state_and_the_newest_outcome(broker, tmp_path):
    reg = ParkRegistry()
    reg.open_requests = ["permit_revoked"]
    p = _proxy(tmp_path, reg)
    async with _running(p):
        await _until(lambda: _requests(broker), what="a park request")
        p.sources["machine"].put(state="working", read_at="2026-12-07T17:00:05.250+00:00")
        await _until(lambda: reg.reports and "machine" in reg.reports[-1] and "park" in reg.reports[-1],
                     what="a report with both")
        last = reg.reports[-1]
        assert last["machine"] == {"state": "working", "read_at": "2026-12-07T17:00:05Z"}
        assert set(last["park"]) == {"outcome", "at"} and last["park"]["outcome"] == "requested"
        assert datetime.strptime(last["park"]["at"], "%Y-%m-%dT%H:%M:%SZ")


async def test_a_signed_anchor_carries_the_machine_state_and_the_outcome_and_verifies(broker, tmp_path):
    from theprotocol.proxy.evidence import anchor_signature_ok
    reg = ParkRegistry()
    reg.open_requests = ["permit_revoked"]
    p = _proxy(tmp_path, reg, anchors=True)
    async with _running(p):
        await _until(lambda: _requests(broker), what="a park request")
        p.sources["machine"].put(state="working", read_at=_iso(time.time()))
        await _until(lambda: (p.park["machine"] or {}).get("state") == "working", what="the machine read")
        reg.status = "suspended"                        # the shutdown anchor goes signed, without a token
        await _until(lambda: (p.park["reading"] or {}).get("status") == "suspended", what="the suspension read")
    [a] = reg.signed
    assert a["machine"] == p.park["machine"] and a["park"] == {"outcome": "requested", "at": p.park["last"]["at"]}
    assert anchor_signature_ok(a, a["public_key"])


# ── what the spec and the start refuse ───────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("change,problem", [
    (lambda d: (d.pop("registry"), d.pop("identity")),
     "spec.service.park: the park loop follows the agent's state at its registry"),
    (lambda d: d["service"]["park"].update(sink="nowhere"), "spec.service.park.sink: 'nowhere' is not a sink"),
    (lambda d: d["service"]["park"].update(sink="export"), "the sink 'export' (evidence) has no control lane"),
    (lambda d: d["service"]["park"].update(evidence="fleet"),
     "spec.service.park.evidence: 'fleet' is not an evidence sink"),
    (lambda d: d["service"]["park"]["machine"].update(source="nowhere"),
     "spec.service.park.machine.source: no source called 'nowhere'"),
    (lambda d: d["service"]["park"]["machine"].update(state={"path": "$.payload.state", "case": "sideways"}),
     "spec.service.park.machine.state"),
], ids=["no-registry", "unknown-sink", "no-control-lane", "not-evidence", "unknown-source", "bad-node"])
def test_the_spec_names_what_is_wrong_with_its_park_section(tmp_path, change, problem):
    from theprotocol.proxy.spec import SpecError, parse
    doc = _doc(tmp_path)
    parse(doc, base=tmp_path)                           # as written: taken
    change(doc)
    with pytest.raises(SpecError) as e:
        parse(doc, base=tmp_path)
    assert problem in str(e.value)


async def test_a_park_request_the_sink_would_refuse_stops_the_proxy_when_it_loads(broker, tmp_path):
    from theprotocol.proxy.plugins import PluginError
    reg = ParkRegistry()
    with pytest.raises(PluginError, match="would refuse the park request: .*pinned schema"):
        _proxy(tmp_path, reg, park={"payload": {"actions": [{"actionType": "park", "actionId": "{park_id}"}]}})
