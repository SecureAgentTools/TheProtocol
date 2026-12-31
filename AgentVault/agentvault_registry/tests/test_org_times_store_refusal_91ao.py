"""V0691 91-AO: the pass that looks for the first days, on a registry the record refuses. An operator's store is its parent
frame's, and that store answers forensic search only to its own services (403): the answer stays the same every time it is asked,
so the rows keep the day they have, count as looked for, and one line says so. A store that does not answer at all (no
connection, a timeout, a 5xx) is asked again.
RED on b9ae477f1: a 403 was read as no answer, and the job failed every ten minutes for ever."""
import datetime as dt
import logging

import httpx
import pytest

from agentvault_registry.routers import teg_transactions as tt
from agentvault_registry.services import org_times

SINCE = dt.datetime(2026, 11, 5, 10, tzinfo=dt.timezone.utc)


class _Row:
    def __init__(self, n, organization_id):
        self.id, self.agent_did, self.organization_id, self.since = n, f"did:x:{n}", organization_id, SINCE


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows


class _Db:
    def __init__(self):
        self.rows, self.written = [_Row(1, "org-a"), _Row(2, "org-a"), _Row(3, "org-b")], []

    async def execute(self, statement, *a, **k):
        if statement.is_select:
            return _Result(self.rows)
        self.written.append(statement.compile().params)
        return _Result([])

    async def commit(self):
        pass


def _store(monkeypatch, answer):
    """The real `_es_get`, with this in the store's place."""
    asked, real = [], httpx.AsyncClient

    def handler(request):
        asked.append(request.url.params.get("aggregate_id"))
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer, json={"detail": "Forensic search, trace and scan answer only this frame's own services"})

    monkeypatch.setattr(tt.httpx, "AsyncClient", lambda **_kw: real(transport=httpx.MockTransport(handler)))
    return asked


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 403])
async def test_a_refusal_is_an_answer(monkeypatch, caplog, status):
    db, asked = _Db(), _store(monkeypatch, status)
    with caplog.at_level(logging.WARNING, logger=org_times.logger.name):
        assert await org_times.seek_first_days(db) == 0, "nothing is left to look for"
    assert [(w["since"], w["day_sought"]) for w in db.written] == [(SINCE, True)] * 3, "each row keeps the day it has"
    assert asked == ["org-a"], "the refusal is about who asks: the other organizations are not asked"
    said = [r.getMessage() for r in caplog.records if r.name == org_times.logger.name]
    assert len(said) == 1 and str(status) in said[0] and "3 row(s)" in said[0], said


@pytest.mark.asyncio
@pytest.mark.parametrize("silence", [500, 502, 503, httpx.ConnectError("no route"), httpx.ReadTimeout("too slow")],
                         ids=["500", "502", "503", "no connection", "timeout"])
async def test_no_answer_is_asked_again(monkeypatch, silence):
    db, asked = _Db(), _store(monkeypatch, silence)
    assert await org_times.seek_first_days(db) == 3, "all of them still to be looked for"
    assert db.written == [] and asked == ["org-a", "org-b"]
