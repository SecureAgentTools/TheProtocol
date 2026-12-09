"""V0682 82-SM: the Ledger Forensics proxies name the event store's own-frame refusal.

The store answers forensic search, trace and scan only to its own frame's services; an operator, whose store is its parent
frame's, is refused with 403 and the store's sentence. The registry's proxies answered that as "eventstore 403" over an
empty result, which the console showed as "0 events" and "No events match in this window". They now answer one sentence
with `refused`, and only for that refusal: a 403 the store gives for anything else, and every other failure, keep their
status.

The fake store answers as the real one does: the RFC 7807 envelope with the legacy detail (agentvault-event-store main.py).
"""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from agentvault_registry.routers import admin_health as ah

# agentvault-event-store routers/forensics.py OWN_FRAME_ONLY, as the store sends it
STORE_SENTENCE = ("Forensic search, trace and scan answer only this frame's own services; a peer frame, an operator or "
                  "a federation licence keeps export (/api/v1/events/export) for replication")


def _problem(status, detail):
    return {"detail": detail, "type": "https://docs.theprotocol.cloud/errors/forbidden", "title": "Forbidden",
            "status": status, "instance": "/api/v1/forensics/search"}


class _Store:
    def __init__(self, status, body):
        self.status, self.body = status, body
        self.urls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, params=None, headers=None):
        self.urls.append(url)
        content = self.body if isinstance(self.body, bytes) else json.dumps(self.body).encode()
        return httpx.Response(self.status, content=content, headers={"content-type": "application/problem+json"},
                              request=httpx.Request("GET", url))


@pytest.fixture
def store(monkeypatch):
    held = {"answer": (200, {})}

    def _client(*a, **k):
        held["store"] = _Store(*held["answer"])
        return held["store"]

    monkeypatch.setattr(ah.httpx, "AsyncClient", _client)
    monkeypatch.setattr(ah, "_resolve_event_store", lambda frame: ("http://store.example:8200", "key-for-the-test"))
    return held


READS = {
    "search": (lambda: ah.forensics_search(frame="local", _admin=None), "events"),
    "trace": (lambda: ah.forensics_trace("tx-1", frame="local", _admin=None), "events"),
    "scan": (lambda: ah.forensics_scan(frame="local", _admin=None), "findings"),
}


@pytest.mark.parametrize("read", sorted(READS))
def test_the_stores_own_frame_refusal_is_one_named_sentence(store, read):
    store["answer"] = (403, _problem(403, STORE_SENTENCE))
    call, rows = READS[read]
    out = asyncio.run(call())
    assert out["refused"] is True, out
    assert out["error"] == ah.FORENSICS_REFUSED
    assert "eventstore" not in out["error"] and "403" not in out["error"]
    assert out[rows] == []
    assert store["store"].urls and "/api/v1/forensics/" in store["store"].urls[0]


def test_the_sentence_says_where_an_operators_forensics_run():
    assert ah.FORENSICS_REFUSED.count(". ") == 0 and ah.FORENSICS_REFUSED.endswith(".")
    assert "parent frame's console" in ah.FORENSICS_REFUSED


@pytest.mark.parametrize("read", sorted(READS))
@pytest.mark.parametrize("answer", [
    (403, _problem(403, "Invalid internal key")),
    (403, b"<html>forbidden</html>"),
    (500, _problem(500, "database unavailable")),
    (401, _problem(401, "Missing authentication")),
])
def test_any_other_failure_keeps_its_status_and_is_not_a_refusal(store, read, answer):
    store["answer"] = answer
    call, rows = READS[read]
    out = asyncio.run(call())
    assert "refused" not in out, out
    assert out["error"].startswith(f"eventstore {answer[0]}"), out["error"]
    assert out[rows] == []


@pytest.mark.parametrize("read", sorted(READS))
def test_an_answer_passes_through_untouched(store, read):
    call, rows = READS[read]
    store["answer"] = (200, {rows: [{"id": "e1"}], "count": 1})
    out = asyncio.run(call())
    assert "refused" not in out and "error" not in out, out
    assert out[rows] == [{"id": "e1"}]
