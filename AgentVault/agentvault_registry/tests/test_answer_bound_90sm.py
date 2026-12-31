"""V0691 90-SM C18: an answer from an address that somebody else names is read under a bound, packed or not.

core/outbound_guard.guarded_client puts core/peer_reader.BoundedTransport over its guard: 1 MB and 30 s where the caller
names nothing, gzip and deflate unpacked under that size, every other coding refused. No network: every address is a
public literal and every answer comes from a stand-in transport."""
from __future__ import annotations

import asyncio
import gzip
import json
from pathlib import Path

import httpx
import httpx._decoders as decoders
import pytest

from agentvault_registry.background_tasks import agent_health_checker as health
from agentvault_registry.core import outbound_guard, peer_reader
from agentvault_registry.core.outbound_guard import ANSWER_MAX_BYTES, guarded_client
from agentvault_registry.routers import agent_channels, agent_cicd
from agentvault_registry.services import forge_verify, service_purchase
from agentvault_registry.services.webhook_service import WebhookService
from tests import _peer_reader_fakes as fakes

URL = "https://93.184.216.34/answer"
MB = 1024 * 1024
ENDLESS = 1024                       # pieces of 64 KB: 64 MB, far over every bound here
ALLOW = json.loads((Path(__file__).resolve().parent / "data" / "raw_http_clients_v0688.json").read_text(encoding="utf-8"))


class _Stream(httpx.AsyncByteStream):
    """A body that is read piece by piece, so nothing of it is decoded before the reader asks. `times` repeats it: a body
    far longer than any bound here, and still with an end, so that a reader without the bound fails and does not spin.
    `sent` counts what was taken."""

    def __init__(self, *pieces: bytes, times: int = 1, pause: float = 0.0) -> None:
        self.pieces, self.times, self.pause, self.sent = list(pieces), times, pause, 0

    async def __aiter__(self):
        for _ in range(self.times):
            for piece in self.pieces:
                if self.pause:
                    await asyncio.sleep(self.pause)
                self.sent += 1
                yield piece


def _client(answer, **kw):
    return guarded_client("bound_test", inner=httpx.MockTransport(answer), **kw)


def _always(status=200, headers=None, stream=None):
    return lambda request: httpx.Response(status, headers=headers or {}, stream=stream)


async def _refused(answer, **kw) -> peer_reader.PeerAnswerRefused:
    async with _client(answer, **kw) as client:
        with pytest.raises(peer_reader.PeerAnswerRefused) as e:
            await client.get(URL)
    return e.value


async def test_a_brotli_answer_is_refused_and_never_unpacked(monkeypatch):
    unpacked = []

    class _Counting(decoders.ContentDecoder):
        def decode(self, data: bytes) -> bytes:
            unpacked.append(len(data))
            return data

        def flush(self) -> bytes:
            return b""

    monkeypatch.setitem(decoders.SUPPORTED_DECODERS, "br", _Counting)
    asked = []

    def answer(request):
        asked.append(request.headers["Accept-Encoding"])
        return httpx.Response(200, headers={"content-encoding": "br"}, stream=_Stream(b"packed"))

    e = await _refused(answer)
    assert (e.reason, e.status, unpacked) == ("encoded", 200, [])
    assert asked == ["gzip, deflate"]


async def test_a_packed_answer_that_grows_stops_at_the_size():
    blob = gzip.compress(b"\0" * (64 * MB))
    assert len(blob) < 100 * 1024
    e = await _refused(_always(headers={"content-encoding": "gzip"}, stream=_Stream(blob)))
    assert (e.reason, e.status) == ("too_large", 200)


async def test_a_plain_answer_that_never_ends_stops_at_the_size():
    body = _Stream(b"x" * 65536, times=ENDLESS)
    e = await _refused(_always(stream=body))
    assert e.reason == "too_large" and body.sent <= ANSWER_MAX_BYTES // 65536 + 1


async def test_an_ordinary_gzip_answer_reads():
    doc = {"words": "as usual", "n": 7}
    async with _client(_always(headers={"content-encoding": "gzip"},
                               stream=_Stream(gzip.compress(json.dumps(doc).encode())))) as client:
        assert (await client.get(URL)).json() == doc


async def test_a_caller_that_needs_more_says_so_and_a_smaller_one_bites():
    body = b"y" * (MB + MB // 2)
    assert (await _refused(_always(stream=_Stream(body)))).reason == "too_large"
    async with _client(_always(stream=_Stream(body)), max_bytes=2 * MB) as client:
        assert len((await client.get(URL)).content) == len(body)
    assert (await _refused(_always(stream=_Stream(b"z" * 100)), max_bytes=10)).reason == "too_large"


async def test_the_whole_time_is_counted_and_is_never_below_the_callers_own():
    e = await _refused(_always(stream=_Stream(b"drip", times=60, pause=0.05)), total_seconds=0.2)
    assert isinstance(e, peer_reader.PeerAnswerTooSlow) and e.status is None
    async with _client(_always()) as client:
        assert (client._transport.total_seconds, client._transport.max_bytes) == (30.0, MB)
    async with _client(_always(), timeout=45.0) as client:
        assert client._transport.total_seconds == 45.0


async def test_a_heads_content_length_names_no_body():
    async with _client(_always(headers={"content-length": str(50 * MB)}, stream=_Stream())) as client:
        assert (await client.head(URL)).status_code == 200


@pytest.mark.parametrize("status, verdict", [(200, "healthy"), (401, "healthy"), (500, "unhealthy")])
@pytest.mark.parametrize("declared", [True, False])
async def test_the_ping_reads_the_status_of_an_answer_too_large_to_read(status, verdict, declared):
    """The agent answered: what it says is not read, the status it gave decides as before."""
    def answer(request):
        if request.method == "HEAD":
            return httpx.Response(404)
        headers = {"content-length": str(5 * MB)} if declared else {}
        return httpx.Response(status, headers=headers, stream=_Stream(b"x" * 65536, times=ENDLESS))

    async with _client(answer) as client:
        assert await health._probe_declared(client, URL) == (verdict, f"GET {status}")


async def test_a_bought_service_says_why_its_answer_was_not_taken():
    async with _client(_always(stream=_Stream(b"x" * 65536, times=ENDLESS)),
                       max_bytes=service_purchase.answer_max_bytes()) as client:
        out = await service_purchase.call_agent(client, "https://93.184.216.34/a2a", {}, None, None)
    assert out["ok"] is False and out["error"] == f"The agent's answer is larger than {MB} bytes"
    assert out["http_status"] == 200


def test_the_buy_reads_with_the_larger_of_the_two_sizes(monkeypatch):
    assert service_purchase.answer_max_bytes() == ANSWER_MAX_BYTES
    monkeypatch.setattr(service_purchase, "_CALL_MAX_BYTES", 4 * MB)
    assert service_purchase.answer_max_bytes() == 4 * MB


async def test_a_relay_and_a_verifier_are_read_under_the_bound(monkeypatch):
    huge = _Stream(b"x" * 65536, times=ENDLESS)
    monkeypatch.setattr(peer_reader, "client", fakes.stand_in(lambda request: httpx.Response(200, stream=huge)))
    with pytest.raises(agent_cicd.HTTPException) as ei:
        await agent_cicd._relay_call("https://93.184.216.34", "did:example:a", "relay_status", {}, 5)
    assert ei.value.status_code == 502
    after_relay = huge.sent
    assert 0 < after_relay <= MB // 65536 + 1                      # it was read, and only up to the size
    async with peer_reader.client("forge_verify", cls="D1", mode="operator", timeout=30.0) as client:
        assert await forge_verify._dispatch_one(client, "https://93.184.216.34", {}) is None
    assert after_relay < huge.sent <= 2 * (MB // 65536 + 1)


@pytest.mark.parametrize("named_by, dialled", [("the verifier's card", False), ("the operator's setting", True)])
async def test_a_verifier_is_dialled_inside_only_where_the_operator_names_it(monkeypatch, named_by, dialled):
    asked = []

    def answer(request):
        asked.append(str(request.url))
        return httpx.Response(200, json={"test_fraction": 1.0})

    class _Db:
        async def execute(self, statement, params=None):
            return type("R", (), {"first": lambda self: None})()

    async def verifiers(db, exclude_did, limit):
        return ["did:example:verifier"]

    async def endpoint(db, did):
        return "http://10.1.2.3:9000"

    async def nothing(*a, **k):
        return None

    monkeypatch.setenv("FORGE_ENABLED", "true")
    monkeypatch.setenv("FORGE_VERIFIER_QUORUM", "1")
    monkeypatch.delenv("FORGE_VERIFIER_ENDPOINT_OVERRIDE", raising=False)
    if named_by == "the operator's setting":
        monkeypatch.setenv("FORGE_VERIFIER_ENDPOINT_OVERRIDE", "http://10.1.2.3:9000")
    monkeypatch.setattr(peer_reader, "client", fakes.stand_in(answer))
    monkeypatch.setattr(forge_verify, "select_verifiers", verifiers)
    monkeypatch.setattr(forge_verify, "verifier_require_sig", lambda: False)
    monkeypatch.setattr(forge_verify, "_sig_ok", nothing)
    monkeypatch.setattr(forge_verify, "_pay_verifiers", nothing)
    score, meta = await forge_verify.run_quorum(_Db(), type("T", (), {"id": 1})(), "did:example:candidate", endpoint)
    assert (bool(asked), meta["responders"]) == (dialled, 1 if dialled else 0)


@pytest.mark.parametrize("status", [200, 500])
@pytest.mark.parametrize("coding", [None, "br"])
async def test_a_webhook_receiver_that_answers_too_much_keeps_its_status(status, coding):
    """A delivery the receiver took is not a failure: not sent again, and the webhook is not switched off over it. The
    first delivery, the retry, the test button and the deployment webhook all post through this one function."""
    def answer(request):
        headers = {"content-encoding": coding} if coding else {}
        return httpx.Response(status, headers=headers, stream=_Stream(b"x" * 65536, times=ENDLESS))

    sender = WebhookService()
    sender.client = httpx.AsyncClient(transport=httpx.MockTransport(answer), timeout=5)
    out = await sender._post_to_checked_address("https://93.184.216.34/hook", b"{}", {})
    assert (out.status_code, out.text) == (status, peer_reader.ANSWER_NOT_READ)


@pytest.mark.parametrize("status, refusal", [(200, None), (204, None), (500, "Instruction not delivered (refused): agent answered HTTP 500")])
async def test_an_instruction_the_agent_took_reads_delivered(monkeypatch, status, refusal):
    """The owner must not be told "unreachable" for an agent that answered: they would send it again."""
    card = {"supportedInterfaces": [{"protocolBinding": "JSONRPC", "url": "https://93.184.216.34/a2a"}]}

    class _Db:
        async def execute(self, statement, params=None):
            return type("R", (), {"fetchone": lambda self: ("did:example:a", card)})()

        async def commit(self):
            pass

    def guarded(site, **kw):
        return outbound_guard.guarded_client(site, inner=httpx.MockTransport(
            lambda request: httpx.Response(status, headers={"content-length": str(5 * MB)} if status != 204 else {},
                                           stream=_Stream(b"x" * 65536, times=ENDLESS))), **kw)

    monkeypatch.setattr(agent_channels, "guarded_client", guarded)
    call = agent_channels.instruct_agent(did="did:example:a", body=agent_channels.InstructIn(text="do it once"),
                                         request=None, dev=type("D", (), {"id": 7})(), db=_Db())
    if refusal:
        with pytest.raises(agent_cicd.HTTPException) as e:
            await call
        assert e.value.detail == refusal
        return
    out = await call
    assert out["delivered"] is True and out["agent_reply"] == {"raw": peer_reader.ANSWER_NOT_READ}


# Plain clients, outside both readers, at an address somebody else names. A new one turns this red.
PLAIN_AT_ANOTHERS_ADDRESS = {
    ("background_tasks/release_channel_checker.py", "fetch_document"),   # the published channel or the operator's setting
    ("services/did_document_fetch.py", "_read_one"),                     # refuses every coding and counts raw bytes
    ("services/webhook_service.py", "WebhookService.__aenter__"),        # the connection layer under a guarded client
}


def test_no_new_plain_client_dials_an_address_somebody_else_names():
    named_by_others = {"agent_endpoint", "webhook_delivery", "bounded_stream"}
    assert {(f, fn) for f, rows in ALLOW.items() for fn, c in rows.items() if c in named_by_others} == PLAIN_AT_ANOTHERS_ADDRESS


def test_the_guarded_client_is_the_bounded_one():
    client = outbound_guard.guarded_client("bound_test")
    assert isinstance(client._transport, peer_reader.BoundedTransport)
    assert isinstance(client._transport._base, outbound_guard.GuardedTransport)
