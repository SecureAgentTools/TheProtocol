"""90-TA (V0691): the two payment queues send one request to the ledger for many payments. What a caller of POST /transfer reads
for each way that request can end, with the queue's own code between the route and a faked ledger."""
import asyncio
import json
import types

import httpx
import pytest
from fastapi import HTTPException

from agentvault_registry.routers import teg_integration as ti
from agentvault_registry.services import payout_outcome as po
from agentvault_registry.services import teg_stream_proxy as sp
from tests.test_kept_money_routes import A, B, DONE, _local, _send, redis  # noqa: F401  (redis is a fixture)

GATE = {"detail": "ledger_unavailable: The ledger cannot record this right now.", "code": "ledger_unavailable"}


class _Answer:
    headers = {}

    def __init__(self, status, body):
        self.status_code, self.text = status, body if isinstance(body, str) else json.dumps(body)

    def json(self):
        return json.loads(self.text)


def _results(*results):
    return _Answer(200, {"results": list(results)})


# the ledger's end of the batch's request: what the caller reads, a sentence in it, and whether the payment may have been made
ENDS = {
    "never sent": (httpx.ConnectError("refused"), 503, po.NO_FUNDS_MOVED, False),
    "no connection free": (httpx.PoolTimeout(""), 503, po.NO_FUNDS_MOVED, False),
    "no answer": (httpx.ReadTimeout(""), 503, po.OUTCOME_UNKNOWN, True),
    "a dropped answer": (httpx.RemoteProtocolError("Server disconnected"), 503, po.OUTCOME_UNKNOWN, True),
    "a 502": (_Answer(502, "<html>bad gateway</html>"), 503, po.OUTCOME_UNKNOWN, True),
    "a 503 that is not the gate": (_Answer(503, {"detail": "upstream timeout"}), 503, po.OUTCOME_UNKNOWN, True),
    "a 200 nobody can read": (_Answer(200, "<html>"), 503, po.OUTCOME_UNKNOWN, True),
    "a 200 that is a list": (_Answer(200, "[]"), 503, po.OUTCOME_UNKNOWN, True),
    "no result for it": (_results(), 503, po.OUTCOME_UNKNOWN, True),
    "a result that is no object": (_results(None), 503, po.OUTCOME_UNKNOWN, True),
    "a 4xx for the batch": (_Answer(403, "forbidden"), 400, "Transfer failed via", False),
    "the ledger's gate": (_Answer(503, GATE), 503, "ledger_unavailable:", False),
    "this payment refused": (_results({"status": "failed", "error": "Insufficient balance"}), 400, "Insufficient", False),
}


class _Ledger:
    def __init__(self, end):
        self.end, self.calls = end, 0

    async def post(self, url, **kw):
        assert url.endswith("/token/transfer/bulk")
        self.calls += 1
        if isinstance(self.end, BaseException):
            raise self.end
        return self.end


class _Wire:
    """The stream path without Redis: submit() hands its entry to the flusher's own batch code, and the flusher's reply goes, as the
    text it publishes, to the subscriber's own handler."""

    def __init__(self):
        self.flusher, self.subscriber, self.sent = sp.TEGStreamFlusher(), sp.TEGStreamSubscriber(), 0
        self.flusher._emit_events_safe = lambda fields, result: None

    async def submit(self, **kw):
        self.sent += 1
        req_id = f"r{self.sent}"
        fut = asyncio.get_running_loop().create_future()
        sp._state.add(req_id, fut)
        fields = {"req_id": req_id, "reply_to": "w1", "sender_did": kw["sender_did"], "receiver_did": kw["receiver_did"],
                  "amount": kw["amount"], "fee_amount": kw["fee_amount"]}
        await self.flusher._process_batch([(f"{self.sent}-0", fields)], self)
        return await asyncio.wait_for(fut, 1)

    async def set(self, *args, **kw):
        return True

    async def publish(self, channel, data):
        self.subscriber._handle_message(data)

    async def xack(self, *args):
        return 1


def _setup(monkeypatch, path, end):
    """POST /transfer over one of the two queues; returns the faked ledger and the rows the route ended as "nothing moved"."""
    ledger, closed = _Ledger(end), []
    if path == "stream":
        _local(monkeypatch, None, _Wire())
        monkeypatch.setattr(sp, "_get_teg_client", lambda: ledger)
    else:
        queue = ti.TEGBulkProxy(max_batch_size=1, flush_interval_ms=5)      # the one submit flushes the batch
        _local(monkeypatch, queue)
        monkeypatch.setattr(ti, "_get_teg_client", lambda: ledger)
    monkeypatch.setattr(ti, "_emit_bulk_transfer_events", lambda *a, **k: None)

    async def _closed(transfer_id):
        closed.append(transfer_id)
    monkeypatch.setattr(ti.open_transfers, "close_nothing_moved", _closed)
    return ledger, closed


@pytest.mark.parametrize("path", ["bulk", "stream"])
@pytest.mark.parametrize("name", list(ENDS))
def test_each_end_of_a_batch_reads_as_what_is_known(redis, monkeypatch, path, name):  # noqa: F811
    end, status, sentence, may_have_been_made = ENDS[name]
    ledger, closed = _setup(monkeypatch, path, end)
    with pytest.raises(HTTPException) as first:
        _send()
    assert (first.value.status_code, sentence in first.value.detail) == (status, True), first.value.detail
    assert (po.OUTCOME_UNKNOWN in first.value.detail) is may_have_been_made, first.value.detail
    assert ledger.calls == 1
    with pytest.raises(HTTPException):
        _send()                                                    # the same key again
    if may_have_been_made:                                         # the row stays, the key answers, nothing is sent twice
        assert closed == [] and ledger.calls == 1 and "transaction_id=" in first.value.detail
    else:                                                          # the row goes and the key is free
        assert len(closed) == 2 and ledger.calls == 2


@pytest.mark.parametrize("path", ["bulk", "stream"])
def test_a_completed_batch_is_answered_as_before(redis, monkeypatch, path):  # noqa: F811
    ledger, closed = _setup(monkeypatch, path, _results(DONE))
    assert _send().transaction_id == "tx1" and _send()["transaction_id"] == "tx1"
    assert ledger.calls == 1 and closed == []


@pytest.mark.parametrize("name,pattern", [("a 502", "status"), ("no result for it", "none"), ("a 200 nobody can read", "none")])
def test_both_queues_say_it_in_the_same_words(redis, monkeypatch, name, pattern):  # noqa: F811
    words = []
    for path, key in (("bulk", "k-bulk"), ("stream", "k-stream")):
        _setup(monkeypatch, path, ENDS[name][0])
        with pytest.raises(HTTPException) as e:
            _send(key)
        words.append(e.value.detail.split(": ", 1)[1].split(" (transaction_id=")[0])
    assert words[0] == words[1]
    if pattern == "status":
        assert ti._BULK_BATCH_UNKNOWN.match(words[0]), words[0]
    else:
        assert words[0].startswith("No result returned from TEG"), words[0]


@pytest.mark.parametrize("path", ["bulk", "stream"])
def test_three_payments_of_one_batch_hear_three_ends(monkeypatch, path):
    """Made, refused, and no result for the third: each payment of the batch hears its own end."""
    ledger = _Ledger(_results(DONE, {"status": "failed", "error": "Insufficient balance"}))
    monkeypatch.setattr(ti, "_emit_bulk_transfer_events", lambda *a, **k: None)

    async def go():
        if path == "bulk":
            monkeypatch.setattr(ti, "_get_teg_client", lambda: ledger)
            queue = ti.TEGBulkProxy(max_batch_size=3, flush_interval_ms=5)
            return await asyncio.gather(*(queue.submit(A, B, "0.5", "0", None, "t", transaction_id=f"x{i}") for i in range(3)),
                                        return_exceptions=True)
        monkeypatch.setattr(sp, "_get_teg_client", lambda: ledger)
        wire, futures, entries = _Wire(), [], []
        for i in range(3):
            futures.append(asyncio.get_running_loop().create_future())
            sp._state.add(f"three{i}", futures[i])
            entries.append((f"{i}-0", {"req_id": f"three{i}", "reply_to": "w1", "sender_did": A, "receiver_did": B,
                                       "amount": "0.5", "fee_amount": "0"}))
        await wire.flusher._process_batch(entries, wire)
        return await asyncio.wait_for(asyncio.gather(*futures, return_exceptions=True), 1)

    made, refused, unknown = asyncio.run(go())
    assert made == DONE, made
    assert isinstance(refused, Exception) and "Insufficient" in str(refused) and po.OUTCOME_UNKNOWN not in str(refused), refused
    assert isinstance(unknown, Exception) and "Insufficient" not in str(unknown) and isinstance(unknown, po.QueueNotKnown), unknown
    assert ledger.calls == 1


@pytest.mark.parametrize("status,known", [(403, True), (422, True), (408, False), (409, False), (502, False)])
def test_a_408_or_409_for_the_whole_batch_is_not_known(status, known):
    assert isinstance(po.queue_status_error(_Answer(status, "words")), po.QueueNotKnown) is (not known)
