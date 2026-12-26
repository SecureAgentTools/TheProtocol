"""V0682: a proxy whose spec calls nothing on TheProtocol answers /health and /metrics.

Since V0664 a spec with no registry and no identity runs (system to system, or an edge log that only writes evidence),
and the proxy's status names its identity None. /health and /metrics read the identity's last error and its token count,
so both raised on such a proxy (a TypeError: the service answered each with an error). Such a proxy holds no token and
needs none: /health answers on the outbox and the switches alone, and /metrics carries no identity gauge (one of 0
would read as "the registry refused", one of 1 as "it holds a token"). A proxy with an identity answers as before.

V0687: `tp-proxy run` writes its log for such a spec too: there is no token to keep out of it.
"""
from __future__ import annotations

import json
import socket

import httpx
import pytest

from theprotocol.proxy import cli, spec as S
from theprotocol.proxy.runtime import Proxy
from theprotocol.proxy.service import health, render_metrics, start_service

EDGE_LOG = {
    "version": 1, "name": "edge-log",
    "sources": {"old": {"type": "filedrop", "config": {"path": "in"}}},
    "sinks": {"new": {"type": "file_out", "config": {"path": "out", "format": "jsonl"}}},
    "mappings": [{"name": "m", "version": 1, "from": "old", "to": "new", "fields": {"a": "$.payload.row"}}],
}


@pytest.fixture
def proxy(tmp_path):
    p = Proxy(S.parse(EDGE_LOG, base=tmp_path), service=False)
    assert p.identity is None and p.status()["identity"] is None
    yield p
    p.close()


def test_health_answers_without_an_identity(proxy):
    code, body = health(proxy)
    assert (code, body["status"]) == (200, "ok")
    assert body["identity"] is None and body["agent_did"] is None


def test_health_without_an_identity_still_says_a_paused_proxy_is_degraded(proxy):
    real = proxy.status

    def paused():
        return {**real(), "paused": True}
    proxy.status = paused
    code, body = health(proxy)
    assert (code, body["status"]) == (200, "degraded")


def test_metrics_carry_no_identity_gauge_without_an_identity(proxy):
    text = render_metrics(proxy)
    assert 'tp_proxy_outbox_rows{status="pending"} 0' in text and 'tp_proxy_paused 0' in text
    assert "tp_proxy_identity_ok" not in text and "tp_proxy_tokens_issued" not in text
    assert 'agent_did="None"' not in text and 'tp_proxy_info{name="edge-log",agent_did="",interface="1"} 1' in text


def test_health_still_fails_when_the_registry_refuses_the_identity(proxy):
    real = proxy.status

    def refused():
        return {**real(), "identity": {"tokens_issued": 0, "last_error": "401 invalid client", "mtls": False,
                                       "svid": False}}
    proxy.status = refused
    code, body = health(proxy)
    assert (code, body["status"]) == (503, "failing")
    assert "tp_proxy_identity_ok 0" in render_metrics(proxy)


async def test_the_service_answers_both_over_http_without_an_identity(proxy):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    runner = await start_service(proxy, f"127.0.0.1:{port}")
    try:
        async with httpx.AsyncClient() as c:
            h = await c.get(f"http://127.0.0.1:{port}/health")
            m = await c.get(f"http://127.0.0.1:{port}/metrics")
    finally:
        await runner.cleanup()
    assert (h.status_code, h.json()["status"]) == (200, "ok")
    assert m.status_code == 200 and "tp_proxy_outbox_rows" in m.text


def test_the_log_of_a_run_without_an_identity_is_written(tmp_path, capsys):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "a.jsonl").write_text('{"row": 1}\n')
    doc = json.loads(json.dumps(EDGE_LOG).replace('"in"', json.dumps(str(tmp_path / "in"))).replace('"out"', json.dumps(str(tmp_path / "out"))))
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps(doc))
    assert cli.main(["run", str(spec), "--once", "--no-service", "--log-level", "debug"]) == 0
    err = capsys.readouterr().err
    assert "Logging error" not in err and "Traceback" not in err
    lines = [json.loads(ln) for ln in err.splitlines()]
    assert lines and "the source has no more records" in [ln.get("msg") or ln.get("message") for ln in lines], lines
