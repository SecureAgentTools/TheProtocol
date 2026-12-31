"""91-QR: a ledger whose target did not answer says so. The registry waits for a silent network and does not wait for one that
refused, so "nobody answered" and "no" must not read the same. The move itself is the same clean abort either way."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from teg_core_service.core.cross_teg import client as cl
from teg_core_service.core.cross_teg import coordinator as co
from teg_core_service.core.cross_teg.messages import CrossTEGTransferRequest

PLAIN = "Target TEG rejected transfer"
SILENT = "Target TEG rejected transfer (no answer from the target ledger)"


def _request():
    return CrossTEGTransferRequest(
        transfer_id="qr-1", correlation_id="qr-1", source_agent_id="did:theprotocol:a", source_teg_id="teg-a",
        source_registry_id="registry-a", target_agent_id="did:theprotocol:b", target_teg_id="teg-b",
        target_registry_id="registry-b", amount=Decimal("5"), currency="ECU",
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5), authorization_token="t", idempotency_key="qr-1", memo="")


def _status_error(code: int) -> httpx.HTTPStatusError:
    asked = httpx.Request("POST", "http://teg-b/api/v1/cross-teg/prepare/qr-1")
    return httpx.HTTPStatusError(f"{code}", request=asked, response=httpx.Response(code, request=asked))


def _coordinator(prepare: AsyncMock) -> "co.DistributedTransactionCoordinator":
    c = object.__new__(co.DistributedTransactionCoordinator)
    c.teg_id = "teg-a"
    c.store = MagicMock()
    c.store.get_coordination.return_value = None
    c.active_coordinations = {}
    c._lock = asyncio.Lock()
    c.teg_client_factory = lambda *a, **k: SimpleNamespace(prepare_transfer=prepare)
    c._prepare_local = AsyncMock(return_value=True)

    async def _abort(coordination_id, why):
        c.active_coordinations.pop(coordination_id, None)      # as the real one: what it knew goes with it

    c._abort_coordination = _abort
    return c


@pytest.mark.parametrize("raised,said", [
    (cl.TEGUnanswered("Failed to communicate with TEG teg-b after 2 attempts: timed out"), SILENT),
    (cl.TEGUnanswered("Circuit breaker open for TEG teg-b. Retry in 9 seconds"), SILENT),
    (_status_error(429), SILENT),
    (_status_error(408), SILENT),
    (_status_error(400), PLAIN),
    (_status_error(403), PLAIN),
    (Exception("Failed to communicate with TEG teg-b after 2 attempts: 500"), PLAIN),
], ids=["no-connection", "breaker-open", "limit", "not-yet", "refused", "forbidden", "fault"])
def test_the_move_that_could_not_be_prepared_says_whether_anybody_answered(raised, said):
    c = _coordinator(AsyncMock(side_effect=raised))
    res = asyncio.run(c.coordinate_transfer(_request()))
    assert (res.success, res.error_code, res.message) == (False, "REMOTE_PREPARE_FAILED", said)
    assert res.message.startswith(PLAIN)      # the registry reads "nothing moved" by these first words


def test_a_target_that_answers_that_it_will_not_is_not_silent():
    c = _coordinator(AsyncMock(return_value={"status": "rejected"}))
    assert asyncio.run(c.coordinate_transfer(_request())).message == PLAIN


def _client(answer) -> "cl.CrossTEGClient":
    """A client whose transport answers with `answer`: a status, or an exception it raises."""
    def _handle(req):
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer, json={"status": "no"}, request=req)

    c = object.__new__(cl.CrossTEGClient)
    c.teg_id, c.teg_url, c.max_retries = "teg-b", "http://teg-b", 1
    c.failure_count, c.circuit_open, c.circuit_opened_at = 0, False, None
    c.circuit_breaker_threshold, c.circuit_breaker_timeout = 15, 15
    c._refresh_ssl_if_needed = lambda: None
    c.client = httpx.AsyncClient(base_url="http://teg-b", transport=httpx.MockTransport(_handle))
    return c


@pytest.mark.parametrize("answer,silent", [
    (httpx.ConnectError("refused"), True),
    (httpx.ReadTimeout("slow"), True),
    (502, True), (503, True), (504, True), (408, True), (425, True), (429, True),
    (500, False), (400, False), (403, False), (404, False),
], ids=["connect", "timeout", "502", "503", "504", "408", "425", "429", "500", "400", "403", "404"])
def test_what_the_client_raises_says_whether_the_other_ledger_answered(answer, silent):
    async def _run():
        with pytest.raises(Exception) as caught:
            await _client(answer)._make_request("POST", "/api/v1/cross-teg/prepare/qr-1", data={})
        return caught.value

    assert cl.unanswered(asyncio.run(_run())) is silent


def test_an_open_breaker_is_no_answer():
    c = _client(200)
    c.circuit_open, c.circuit_opened_at = True, datetime.now(timezone.utc)
    with pytest.raises(cl.TEGUnanswered):
        c._check_circuit_breaker()
