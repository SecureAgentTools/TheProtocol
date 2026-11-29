"""tp-chat as a service: /health and /metrics on the session's status.listen (127.0.0.1 unless the file says otherwise).

    GET /health    200 {"status": "ok", ...} while the runner holds its wait with a valid token; 503 when degraded
    GET /metrics   Prometheus text: the runner's counters, the waiting lines, the store's counts

Neither names a line, a sender or a credential: they say whether the agent is reachable, not what it read.
"""
from __future__ import annotations

import json
from typing import Any, Tuple


def metrics_text(runner: Any) -> str:
    counts = runner.store.counts()
    out = []
    for name, value in sorted(runner.metrics.items()):
        kind = "counter" if name.endswith("_total") else "gauge"
        out.append(f"# TYPE tp_chat_{name} {kind}")
        out.append(f"tp_chat_{name} {float(value)}")
    out.append("# TYPE tp_chat_lines gauge")
    for status in ("pending", "claimed", "done"):
        out.append(f'tp_chat_lines{{status="{status}"}} {float(counts.get(status, 0))}')
    out.append("# TYPE tp_chat_token_ok gauge")
    out.append(f"tp_chat_token_ok {1.0 if runner.token_ok else 0.0}")
    return "\n".join(out) + "\n"


def split_listen(listen: str) -> Tuple[str, int]:
    host, _, port = listen.rpartition(":")
    return host or "127.0.0.1", int(port)


async def serve(runner: Any, listen: str):
    """Serve /health and /metrics; answers the aiohttp runner (await it.cleanup() to stop)."""
    from aiohttp import web

    async def _health(_request):
        doc = runner.health()
        return web.Response(text=json.dumps(doc), status=200 if doc["status"] == "ok" else 503,
                            content_type="application/json")

    async def _metrics(_request):
        return web.Response(text=metrics_text(runner), content_type="text/plain")

    app = web.Application()
    app.router.add_get("/health", _health)
    app.router.add_get("/metrics", _metrics)
    ar = web.AppRunner(app, access_log=None)
    await ar.setup()
    host, port = split_listen(listen)
    await web.TCPSite(ar, host, port).start()
    return ar
