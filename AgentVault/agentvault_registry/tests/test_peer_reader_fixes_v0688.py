"""V0688 87-FU2, the reader's small corrections after the independent read.

  1. A call that runs past its class's total time is a refusal (reason too_slow) AND a read timeout: a handler a call site wrote for
     httpx's timeouts (the canary's `timeout` failure, a sync's retry) reads it as one, as it did before a call had a total time.
     Every other refusal stays no timeout.
  2. The cross-registry action of the Guild (a bid with a stake, a submit, an award) keeps the 30 seconds it had (15 to connect, 15 to
     read), not the class's 20.
  3. The showcase relay to the hosting frame is read through the reader (the sole raw post left in that function is the registry's own).
"""
from __future__ import annotations

import ast
import asyncio
import pathlib

import httpx
import pytest

from agentvault_registry.core import peer_reader

PKG = pathlib.Path(peer_reader.__file__).resolve().parent.parent


def _tree(rel):
    return ast.parse((PKG / rel).read_text(encoding="utf-8"))


def _calls(tree, base, attr):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == attr
            and isinstance(n.func.value, ast.Name) and n.func.value.id == base]


def _kw(call, name):
    return next((k.value for k in call.keywords if k.arg == name), None)


# --- 1. too slow is a timeout ---------------------------------------------------------------------------------------------------

def test_a_call_past_its_total_time_is_a_refusal_and_a_read_timeout():
    async def slow(request):
        await asyncio.sleep(5)
        return httpx.Response(200, json={})

    async def go():
        async with peer_reader.client("t_slow", cls="A1", mode="operator", total_seconds=0.2, timeout=0.1,
                                      inner=httpx.MockTransport(slow)) as c:
            await c.get("http://peer.example.com/x")
    with pytest.raises(peer_reader.PeerAnswerRefused) as caught:
        asyncio.run(go())
    e = caught.value
    assert e.reason == "too_slow"
    assert isinstance(e, httpx.TimeoutException) and isinstance(e, httpx.ReadTimeout) and isinstance(e, httpx.RequestError)
    assert isinstance(e, peer_reader.PeerAnswerTooSlow)


def test_a_body_that_trickles_past_the_total_time_is_the_same_timeout():
    class Slowly(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"{"
            await asyncio.sleep(5)
            yield b"}"

    async def handler(request):
        return httpx.Response(200, stream=Slowly())

    async def go():
        async with peer_reader.client("t_trickle", cls="A1", mode="operator", total_seconds=0.3, timeout=0.1,
                                      inner=httpx.MockTransport(handler)) as c:
            await c.get("http://peer.example.com/x")
    with pytest.raises(httpx.TimeoutException) as caught:
        asyncio.run(go())
    assert caught.value.reason == "too_slow"


def test_no_other_refusal_is_a_timeout():
    for reason in peer_reader.REASONS:
        e = peer_reader._refuse("t", reason)
        assert isinstance(e, peer_reader.PeerAnswerRefused) and e.reason == reason
        assert isinstance(e, httpx.TimeoutException) is (reason == "too_slow"), reason


def test_the_canary_fire_records_a_slow_call_as_a_timeout_and_names_the_mtls_reason_as_before():
    src = (PKG / "background_tasks" / "canary_runner.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fire = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "_fire_transfer")
    bearer = next(t for t in ast.walk(fire) if isinstance(t, ast.Try)
                  and any(isinstance(c, ast.Constant) and c.value == "canary_fire_bearer" for c in ast.walk(t.body[0])))
    handler = next(h for h in bearer.handlers if ast.unparse(h.type) == "httpx.TimeoutException")
    assert "'failure_type': 'timeout'" in ast.unparse(handler)
    assert '"ReadTimeout" if getattr(exc, "reason", "") == "too_slow"' in src or "'ReadTimeout' if getattr(exc, 'reason', '') == 'too_slow'" in src


# --- 2. the Guild's cross-registry action ---------------------------------------------------------------------------------------

def test_the_guild_cross_registry_action_keeps_its_thirty_seconds():
    (call,) = [c for c in _calls(_tree("routers/guild.py"), "peer_reader", "client")
               if isinstance(c.args[0], ast.Constant) and c.args[0].value == "guild_cross_registry_action"]
    assert isinstance(_kw(call, "total_seconds"), ast.Constant) and _kw(call, "total_seconds").value == 30.0
    cap, total = peer_reader.limits_for("A1", total_seconds=30.0, timeout=15.0)
    assert total == 30.0 and cap == peer_reader.CLASSES["A1"].max_bytes


def test_the_class_total_alone_would_have_been_shorter_than_the_old_budget():
    """The control for the test above: without the site's own total the class's 20 s applies."""
    assert peer_reader.limits_for("A1", timeout=15.0)[1] == 20.0


# --- 3. the showcase relay ------------------------------------------------------------------------------------------------------

def test_the_showcase_relay_is_read_through_the_reader_in_its_thirty_five_seconds():
    tree = _tree("main.py")
    relay = [c for c in _calls(tree, "peer_reader", "client")
             if isinstance(c.args[0], ast.Constant) and c.args[0].value == "showcase_relay"]
    assert len(relay) == 1
    call = relay[0]
    assert _kw(call, "cls").value == "A1" and _kw(call, "mode").value == "guarded" and _kw(call, "total_seconds").value == 35.0
    text = (PKG / "main.py").read_text(encoding="utf-8")
    assert "_hx.AsyncClient(timeout=35.0) as _relay" not in text
    cap, total = peer_reader.limits_for("A1", total_seconds=35.0, timeout=35.0)
    assert total == 35.0 and cap == 256 * 1024
