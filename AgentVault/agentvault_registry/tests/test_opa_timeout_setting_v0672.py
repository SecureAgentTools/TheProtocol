"""V0672 72-OPA1 (Guild gwo_b1cf1c9cf5f96e1814969330; V0671's console proof, session-release work seq 654-655): the OPA client's deadline is a
setting, and every decision OPA did not answer names its cause on the line that records it.

Measured: sbx-beta's OPA window read NOT CLEAN for 4 decisions with opa=null out of 11,205. Each was a timeout: the client's deadline
(opa_client._DEFAULT_TIMEOUT_SECONDS = 1.0, a constant) expired on two concurrent decisions. There were 0 blocks, 0 mismatches, 0 OPA restarts.
Under OPA_ENFORCE a null leaves the Python answer (fail open), so nothing was refused wrongly; the proof could not say WHY a decision had no answer.

Pinned, on a REAL loopback socket (a mock transport has no clock):
  - OPA_TIMEOUT_SECONDS is the deadline of every query: default 1.0 (unchanged), a number above 0 up to 30 is taken as is, a larger one is held at 30,
    and anything else (empty, text, zero, negative, nan, inf) is the default, never a crash and never "no deadline"
  - an answer slower than the setting is None and counted cause=timeout; the same answer under a longer setting arrives
  - the [OPA-SHADOW] line of a decision with opa=null names its cause (timeout, transport, status, body, no_result); a decision OPA answered carries no cause
RED on 3d73dccbd: the constant is the deadline (the setting is ignored) and the line carries no cause.
"""
from __future__ import annotations

import asyncio
import logging

import pytest

from agentvault_registry import opa_client as opa
from agentvault_registry import opa_shadow

POLICY = "agentvault/admin/allow"


class _SlowOpa:
    """An OPA sidecar on a loopback socket: answers after `delay` seconds with `status` and `body`."""

    def __init__(self, delay=0.0, status=200, body=b'{"result": true}'):
        self.delay, self.status, self.body = delay, status, body

    async def handle(self, reader, writer):
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            length = next((int(line.split(b":", 1)[1]) for line in head.split(b"\r\n") if line.lower().startswith(b"content-length:")), 0)
            await reader.readexactly(length)
            await asyncio.sleep(self.delay)
            writer.write(b"HTTP/1.1 %d X\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n%s" % (self.status, len(self.body), self.body))
            await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setenv("OPA_ENABLED", "true")
    monkeypatch.delenv("OPA_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("OPA_ENFORCE", raising=False)
    monkeypatch.setattr(opa, "svid_stamp", lambda: ())
    monkeypatch.setattr(opa, "get_httpx_verify", lambda: False)
    monkeypatch.setattr(opa, "_client", None)
    monkeypatch.setattr(opa, "_client_stamp", ())


async def _serve(sidecar, monkeypatch):
    server = await asyncio.start_server(sidecar.handle, "127.0.0.1", 0)
    monkeypatch.setenv("OPA_URL", f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}")
    return server


async def _stop(server):
    server.close()
    await server.wait_closed()
    await opa.close_client()


def test_the_default_deadline_is_one_second_unchanged():
    assert opa.opa_timeout_seconds() == 1.0


@pytest.mark.parametrize("raw,want", [("2.5", 2.5), (" 0.3 ", 0.3), ("30", 30.0), ("999", 30.0), ("0.001", 0.001),
                                      ("", 1.0), ("abc", 1.0), ("0", 1.0), ("-1", 1.0), ("nan", 1.0), ("inf", 1.0), ("-inf", 1.0)])
def test_the_setting_is_read_and_a_bad_value_is_the_default(monkeypatch, raw, want):
    monkeypatch.setenv("OPA_TIMEOUT_SECONDS", raw)
    assert opa.opa_timeout_seconds() == want


def test_an_answer_slower_than_the_setting_is_none_and_counted_as_a_timeout(monkeypatch):
    monkeypatch.setenv("OPA_TIMEOUT_SECONDS", "0.2")

    async def run():
        server = await _serve(_SlowOpa(delay=0.6), monkeypatch)
        before = opa.errors_by_cause().get("timeout", 0)
        got = await opa.query_opa(POLICY, {"n": 1})
        after = opa.errors_by_cause().get("timeout", 0)
        await _stop(server)
        return got, after - before

    got, counted = asyncio.run(run())
    assert got is None, "0.6 s against a 0.2 s deadline must not answer (RED: the constant 1.0 s let it through)"
    assert counted == 1


def test_the_same_answer_arrives_under_a_longer_setting(monkeypatch):
    monkeypatch.setenv("OPA_TIMEOUT_SECONDS", "3")

    async def run():
        server = await _serve(_SlowOpa(delay=1.4), monkeypatch)
        got = await opa.query_opa(POLICY, {"n": 1})
        await _stop(server)
        return got

    got = asyncio.run(run())
    assert got is not None and got["result"] is True, "1.4 s under a 3 s deadline must answer (RED: the 1.0 s constant timed it out)"


def test_the_setting_is_read_at_each_query_not_once(monkeypatch):
    async def run():
        server = await _serve(_SlowOpa(delay=0.5), monkeypatch)
        monkeypatch.setenv("OPA_TIMEOUT_SECONDS", "0.1")
        first = await opa.query_opa(POLICY, {"n": 1})
        monkeypatch.setenv("OPA_TIMEOUT_SECONDS", "2")
        second = await opa.query_opa(POLICY, {"n": 2})
        await _stop(server)
        return first, second

    first, second = asyncio.run(run())
    assert first is None and second is not None, "a client built under the first setting must honour the second"


# ── the cause on the line that records the decision ────────────────────────────────────────────────────────────────

def _shadow_lines(caplog):
    return [r.getMessage() for r in caplog.records if "[OPA-SHADOW]" in r.getMessage()]


async def _decide(monkeypatch, caplog, sidecar=None, setting=None, url=None):
    """One decision under OPA_ENFORCE (awaited inline, so its line is written before the call returns)."""
    monkeypatch.setenv("OPA_ENFORCE", "true")
    if setting:
        monkeypatch.setenv("OPA_TIMEOUT_SECONDS", setting)
    server = await _serve(sidecar, monkeypatch) if sidecar else None
    if url:
        monkeypatch.setenv("OPA_URL", url)
    try:
        with caplog.at_level(logging.INFO, logger="agentvault_registry.opa_shadow"):
            effective = await opa_shadow.shadow_check(POLICY, {"n": 1}, True, "v0672-cause")
    except opa_shadow.OpaPolicyNotLoaded as exc:  # V0677 77-OC: an enforced allow the sidecar cannot answer refuses
        effective = exc
    finally:
        if server:
            await _stop(server)
        else:
            await opa.close_client()
    return effective, _shadow_lines(caplog)


def test_a_timed_out_decision_names_its_cause_and_python_still_decides(monkeypatch, caplog):
    effective, lines = asyncio.run(_decide(monkeypatch, caplog, _SlowOpa(delay=0.6), setting="0.2"))
    assert effective is True, "an OPA error leaves the Python answer (the documented fail-open)"
    assert len(lines) == 1 and " opa=null " in lines[0] and lines[0].rstrip().endswith("cause=timeout"), lines


def test_an_unreachable_opa_names_transport(monkeypatch, caplog):
    effective, lines = asyncio.run(_decide(monkeypatch, caplog, url="http://127.0.0.1:1"))
    assert effective is True
    assert len(lines) == 1 and " opa=null " in lines[0] and lines[0].rstrip().endswith("cause=transport"), lines


def test_a_non_200_answer_names_status(monkeypatch, caplog):
    effective, lines = asyncio.run(_decide(monkeypatch, caplog, _SlowOpa(status=500, body=b"{}")))
    assert len(lines) == 1 and " opa=null " in lines[0] and lines[0].rstrip().endswith("cause=status"), lines


def test_an_answer_with_no_boolean_names_no_result(monkeypatch, caplog):
    # V0677 77-OC: under enforce, an allow the policy service answers with no result is refused (503, the policy is not loaded) rather
    # than left to Python's allow; the decision's line still names the cause
    effective, lines = asyncio.run(_decide(monkeypatch, caplog, _SlowOpa(body=b"{}")))
    assert isinstance(effective, opa_shadow.OpaPolicyNotLoaded) and effective.status_code == 503, effective
    assert len(lines) == 1 and " opa=null " in lines[0] and lines[0].rstrip().endswith("cause=no_result"), lines


def test_CONTROL_an_answered_decision_carries_no_cause(monkeypatch, caplog):
    effective, lines = asyncio.run(_decide(monkeypatch, caplog, _SlowOpa()))
    assert effective is True
    assert len(lines) == 1 and " opa=true " in lines[0] and "cause=" not in lines[0], lines


def test_CONTROL_the_cause_of_one_decision_does_not_leak_into_the_next(monkeypatch, caplog):
    async def run():
        first = await _decide(monkeypatch, caplog, url="http://127.0.0.1:1")
        caplog.clear()
        second = await _decide(monkeypatch, caplog, _SlowOpa())
        return first, second

    (_, l1), (_, l2) = asyncio.run(run())
    assert l1[0].rstrip().endswith("cause=transport")
    assert "cause=" not in l2[0] and " opa=true " in l2[0], l2
