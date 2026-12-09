"""V0683 83-TR: the walk's readers: each account's answer is kept with the account it was asked for, a failed read is a
named failure (never an empty answer), rows are asked in batches and a refused store read fails every part it held."""
from __future__ import annotations

import asyncio

import httpx
import pytest

from agentvault_registry.services.forensic_readers import PARENT_STORE, FrameReaders, ReadFailed


class _Teg:
    base_url, api_prefix = "http://teg", "/api/v1"


class _Http:
    def __init__(self, answers):
        self.answers, self.calls = list(answers), []

    async def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append((url, json, headers))
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        status, body = a
        return httpx.Response(status, json=body, request=httpx.Request("POST", url))


def _r(*answers):
    h = _Http(answers)
    return FrameReaders(db=None, frame="alpha.test", teg=_Teg(), store_url="https://store:8443", store_key="k", http=h), h


ACCOUNTS = [{"agent_id": "A", "since": "s1", "until": "u"}, {"agent_id": "B", "since": "s2", "until": "u"}]


def test_each_account_keeps_its_own_answer_and_the_teg_admin_route_is_asked(monkeypatch):
    monkeypatch.setenv("TEG_ADMIN_API_KEY", "teg-key")
    r, h = _r((200, {"accounts": [{"rows": [1]}, {"error": "timeout"}]}))
    got = asyncio.run(r.outflows(ACCOUNTS))
    assert got == {("A", "s1"): {"rows": [1]}, ("B", "s2"): {"error": "timeout"}}
    url, body, headers = h.calls[0]
    assert url == "http://teg/api/v1/admin/forensics/outflows" and body["accounts"] == ACCOUNTS
    assert headers["Authorization"] == "Bearer teg-key"


@pytest.mark.parametrize("answer", [(503, {}), (200, {"accounts": [{"rows": []}]}), httpx.ConnectError("refused")])
def test_a_failed_or_short_answer_is_an_error_for_each_account_it_did_not_answer(answer):
    r, _ = _r(answer)
    got = asyncio.run(r.journal(ACCOUNTS))
    assert "error" in got[("B", "s2")]
    if not isinstance(answer, tuple) or answer[0] != 200:
        assert "error" in got[("A", "s1")]


def test_rows_are_asked_in_batches_and_a_failed_batch_raises():
    ids = [f"t{i}" for i in range(250)]
    r, h = _r((200, {"rows": [{"transaction_id": "t1", "type": "transfer"}]}),
              (200, {"rows": [{"transaction_id": "t1", "type": "transfer"}, {"transaction_id": "t249", "type": "transfer"}]}))
    rows = asyncio.run(r.rows(transaction_ids=ids))
    assert [len(c[1]["transaction_ids"]) for c in h.calls] == [200, 50]
    assert [x["transaction_id"] for x in rows] == ["t1", "t249"]
    bad, _ = _r((502, {}))
    with pytest.raises(ReadFailed):
        asyncio.run(bad.rows(transaction_ids=["t1"]))


def test_a_refused_store_read_fails_every_part_it_held():
    r, h = _r((403, {"detail": "mtls_required"}))
    got = asyncio.run(r.edges(senders=[{"did": "A", "since": "s", "until": "u"}], ids={"route_id": ["r1"]}))
    assert got["senders"] == [{"did": "A", "error": "the store answered HTTP 403"}]
    assert got["ids"] == {"route_id": {"error": "the store answered HTTP 403"}}
    url, body, headers = h.calls[0]
    assert url == "https://store:8443/api/v1/forensics/edges" and headers == {"X-Internal-Key": "k"}


def test_an_operators_store_refusal_says_where_its_events_are():
    own = "Forensic search, trace and scan answer only this frame's own services; a peer frame, an operator or ..."
    r, _ = _r((403, {"detail": own}))
    got = asyncio.run(r.edges(ids={"transaction_id": ["t1"]}))
    assert got["ids"] == {"transaction_id": {"error": PARENT_STORE}} and got["error"] == PARENT_STORE
    other, _ = _r((403, {"detail": "mtls_required"}))
    assert asyncio.run(other.edges(ids={"transaction_id": ["t1"]}))["error"] == "the store answered HTTP 403"


class _BrokenDb:
    """A database session whose every statement fails, and which records its rollbacks."""

    def __init__(self):
        self.rollbacks = 0

    async def execute(self, *a, **k):
        raise RuntimeError("connection reset")

    async def rollback(self):
        self.rollbacks += 1


@pytest.mark.parametrize("read, args, words", [
    ("trades", ("did:theprotocol:a", None, None), "the exchange trades read failed"),
    ("dead_letters", (["r1"],), "the parked route deliveries read failed"),
    ("saga_rows", (["t1"],), "the cross-frame transfer records read failed"),
])
def test_the_registrys_own_reads_raise_a_named_failure_never_an_empty_answer(read, args, words):
    db = _BrokenDb()
    r = FrameReaders(db=db, frame="alpha.test", teg=_Teg(), store_url="https://store:8443", store_key="k", http=_Http([]))
    with pytest.raises(ReadFailed) as e:
        asyncio.run(getattr(r, read)(*args))
    assert str(e.value).startswith(words) and "RuntimeError" in str(e.value)
    assert db.rollbacks >= 1
