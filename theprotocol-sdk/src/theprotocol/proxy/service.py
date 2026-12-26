"""The proxy as a service: /health and /metrics (Prometheus text format), on the spec's service.listen.

    GET /health    200 {"status": "ok" | "degraded", ...} while it runs; 503 when it cannot get a token
                   ("degraded": a mapping is paused or stopped by its breaker, or the whole proxy is paused, or (V0683
                   83-PH) the proxy's clock is off the registry's by more than service.clock_max_offset_ms, or the
                   registry holds the agent suspended or revoked: the proxy runs on, reading its state and, with
                   service.park, asking its machine to park; identity.held names which; or the evidence cannot be
                   written: no new work goes out until it can, evidence.down says why)
    GET /metrics   the counters and gauges below, for Prometheus to scrape

Neither answer carries a secret: the status names the agent and the registry, never a credential or a token.

A spec that calls nothing on TheProtocol runs with no identity (no registry, no agent): it holds no token and needs
none, so /health answers on the outbox and the switches alone, and /metrics carries no identity gauge (one of 0 would
read as "the registry refused", one of 1 as "it holds a token").
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Tuple

HELP: Dict[str, Tuple[str, str]] = {
    "tp_proxy_records_total": ("counter", "Records written to the outbox, per source and mapping"),
    "tp_proxy_records_repeated_total": ("counter", "Records read again whose key was already in the outbox (not sent twice)"),
    "tp_proxy_sent_total": ("counter", "Calls and deliveries done (outcome done, or dry_run in a dry run)"),
    "tp_proxy_refused_total": ("counter", "Answers a retry will not change (the record went to the dead letters)"),
    "tp_proxy_retries_total": ("counter", "Transient failures (the record waits for its next attempt)"),
    "tp_proxy_dead_letters_total": ("counter", "Records moved to the dead letters"),
    "tp_proxy_source_errors_total": ("counter", "Times a source failed and was started again"),
    "tp_proxy_control_total": ("counter", "Control-lane instructions, per sink and result (published, waiting, dropped_*, "
                                          "superseded, refused, dry_run)"),
    "tp_proxy_anchors_total": ("counter", "Evidence anchors sent, per route (report, signed) and outcome"),
    "tp_proxy_park_readings_total": ("counter", "Readings of whether park is required, per route (report, token, signed, "
                                                "webhook) and answer"),
    "tp_proxy_park_requests_total": ("counter", "Park requests made, per reason (required, reconnect, registry, order, "
                                                "repeat)"),
    "tp_proxy_park_outcomes_total": ("counter", "Park requests' outcomes (requested, acknowledged, declined, unreachable, "
                                                "parked)"),
    "tp_proxy_park_machine_total": ("counter", "Records of the park loop's machine source, read or not (unread)"),
    "tp_proxy_outbox_pruned_total": ("counter", "Done outbox rows deleted by the prune (outbox.prune_done_after_s)"),
    "tp_proxy_ring_records_total": ("counter", "Raw messages a summarized mapping kept on the box (the ring), by mapping"),
    "tp_proxy_ring_dropped_total": ("counter", "Raw messages the ring dropped at its rows or age cap, oldest first, by mapping"),
    "tp_proxy_summaries_total": ("counter", "Summaries a summarized mapping made, by mapping and why (window, change, full)"),
    "tp_proxy_park_coalesced_total": ("counter", "Reconnects answered by a park request made just before (no second request)"),
    "tp_proxy_inbound_total": ("counter", "Paid A2A requests an a2a source answered, by source and result (accepted, "
                                          "repeat, not_ready, payment_refused, payment_unchecked, not_kept, bad_request)"),
    "tp_proxy_evidence_lines_total": ("counter", "Lines the proxy wrote to its evidence besides deliveries, by class"),
    "tp_proxy_evidence_suppressed_total": ("counter", "Evidence lines over a class's rate cap, counted, not written"),
    "tp_proxy_evidence_lost_total": ("counter", "Evidence lines dropped because too many waited to be written"),
    "tp_proxy_evidence_down_total": ("counter", "Times the evidence could not be written (no new work went out)"),
    "tp_proxy_dispatch_refused_total": ("counter", "Rows not sent because the machine did not report the certified weights"),
}


def _labels(pairs: Iterable[Tuple[str, str]]) -> str:
    items = list(pairs)
    if not items:
        return ""
    esc = lambda v: str(v).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')  # noqa: E731
    return "{" + ",".join(f'{k}="{esc(v)}"' for k, v in items) + "}"


def render_metrics(proxy: Any) -> str:
    out: List[str] = []
    by_metric: Dict[str, List[Tuple[Tuple[Tuple[str, str], ...], float]]] = {}
    for (metric, labels), value in sorted(proxy.counters.items()):
        by_metric.setdefault(metric, []).append((labels, value))
    for metric in sorted(set(HELP) | set(by_metric)):
        typ, help_ = HELP.get(metric, ("counter", metric))
        out.append(f"# HELP {metric} {help_}")
        out.append(f"# TYPE {metric} {typ}")
        for labels, value in by_metric.get(metric, []):
            out.append(f"{metric}{_labels(labels)} {value:g}")

    st = proxy.status()

    def gauge(name: str, help_: str, rows: Iterable[Tuple[Iterable[Tuple[str, str]], float]]) -> None:
        out.append(f"# HELP {name} {help_}")
        out.append(f"# TYPE {name} gauge")
        for labels, value in rows:
            out.append(f"{name}{_labels(labels)} {value:g}")

    gauge("tp_proxy_info", "The proxy: its name, its agent and the plugin interface it runs",
          [((("name", st["name"]), ("agent_did", st["agent_did"] or ""), ("interface", "1")), 1)])
    gauge("tp_proxy_outbox_rows", "Rows in the outbox, per status",
          [((("status", s),), n) for s, n in sorted(st["outbox"].items())])
    gauge("tp_proxy_mapping_rows", "Rows in the outbox, per mapping and status",
          [((("mapping", m), ("status", s)), v.get(s, 0)) for m, v in sorted(st["mappings"].items())
           for s in ("pending", "done", "dead")])
    gauge("tp_proxy_breaker_open", "1 while a mapping's breaker stops it (stopped, or cooling down)",
          [((("mapping", m),), 1 if v.get("breaker") else 0) for m, v in sorted(st["mappings"].items())])
    gauge("tp_proxy_mapping_paused", "1 while a mapping is paused by hand",
          [((("mapping", m),), 1 if v.get("paused") else 0) for m, v in sorted(st["mappings"].items())])
    gauge("tp_proxy_paused", "1 while the whole proxy is paused", [((), 1 if st["paused"] else 0)])
    gauge("tp_proxy_last_done_timestamp_seconds", "When each mapping's last row was done",
          [((("mapping", m),), t) for m, t in sorted(proxy.outbox.last_done().items())])
    ident = st["identity"]          # None: the spec calls nothing on TheProtocol, so there is no token to count
    if ident is not None:
        gauge("tp_proxy_tokens_issued", "Agent tokens the registry issued this process",
              [((), ident["tokens_issued"])])
        gauge("tp_proxy_identity_ok", "1 while the proxy holds a token (0: the registry refused or could not be reached)",
              [((), 0 if ident["last_error"] else 1)])
    clock = st.get("clock")         # None: not measured yet (no token answer read)
    if clock is not None:
        gauge("tp_proxy_clock_offset_ms", "The registry's clock minus the proxy's, measured at the last token (ms)",
              [((), clock["offset_ms"])])
        gauge("tp_proxy_clock_ok", "1 while the measured offset is within service.clock_max_offset_ms",
              [((), 1 if clock["ok"] else 0)])
    anchors = st.get("anchors")
    if anchors is not None and anchors.get("last") and anchors["last"].get("taken"):
        gauge("tp_proxy_anchor_last_seq", "The seq of the evidence head the registry last took", [((), anchors["last"]["seq"])])
    ev = st.get("evidence")
    if ev is not None:
        gauge("tp_proxy_evidence_ok", "1 while the evidence can be written (0: no new work goes out)",
              [((), 0 if ev["down"] else 1)])
        gauge("tp_proxy_evidence_waiting", "Evidence lines waiting to be written", [((), ev["waiting"])])
        if ev.get("mirror") is not None:
            gauge("tp_proxy_evidence_mirror_behind", "Evidence lines the mirror lacks (V0688 87-KS)", [((), ev["mirror"]["behind"])])
    park = st.get("park")           # None: no park loop; required None: no reading yet
    if park is not None and park.get("required") is not None:
        gauge("tp_proxy_park_required", "1 while the registry's newest reading says park is required",
              [((), 1 if park["required"] else 0)])
    return "\n".join(out) + "\n"


def health(proxy: Any) -> Tuple[int, Dict[str, Any]]:
    st = proxy.status()
    stopped = sorted(m for m, v in st["mappings"].items() if v.get("breaker") or v.get("paused"))
    body: Dict[str, Any] = {
        "status": "ok", "name": st["name"], "agent_did": st["agent_did"], "registry": st["registry"],
        "dry_run": st["dry_run"], "outbox": st["outbox"], "paused": st["paused"],
        "held_mappings": stopped, "identity": st["identity"], "clock": st.get("clock"),
    }
    if st.get("anchors") is not None:
        body["anchors"] = st["anchors"]
    if st.get("park") is not None:
        body["park"] = st["park"]
    if st.get("evidence") is not None:
        body["evidence"] = st["evidence"]
    held = (st["identity"] or {}).get("held")
    if st["identity"] is not None and st["identity"]["last_error"] and not held:   # None: a spec with no identity
        body["status"] = "failing"
        return 503, body
    if held or st["paused"] or stopped or (st.get("clock") is not None and not st["clock"]["ok"]) or \
            (st.get("evidence") is not None and st["evidence"]["down"]):
        body["status"] = "degraded"
    return 200, body


async def start_service(proxy: Any, listen: str):
    """Serve /health and /metrics on `listen` (host:port); answers the aiohttp runner (await runner.cleanup())."""
    from aiohttp import web

    async def _health(_request):
        code, body = health(proxy)
        return web.json_response(body, status=code)

    async def _metrics(_request):
        return web.Response(text=render_metrics(proxy), content_type="text/plain", charset="utf-8",
                            headers={"X-Content-Type-Options": "nosniff"})

    app = web.Application()
    app.router.add_get("/health", _health)
    app.router.add_get("/metrics", _metrics)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    host, _, port = listen.rpartition(":")
    site = web.TCPSite(runner, host or "127.0.0.1", int(port))
    await site.start()
    return runner
