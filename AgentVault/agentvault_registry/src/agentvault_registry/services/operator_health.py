"""89-OP: one measurement of a cloud operator's state, for the operator list and for the operator's own page.

  CLOUD_OP_HEALTH_HOST_IP set   the operator's public /health through this host's nginx (Host header), as before
  unset                         HTTP on the docker bridge gateway, where the operator's registry port is published; with no
                                HTTP answer, what the registry container says (the runner's census, or the docker socket)

The gateway, never 127.0.0.1: every frame registry runs on a bridge network, so its loopback is its own container.
Each step has its own short limit, so a list of operators measured side by side takes as long as the slowest one.
A state nobody can measure is None, with the reason.
"""
from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, Optional
from urllib.parse import urlparse

import httpx

LIMIT_S = 3.0


@dataclass(frozen=True)
class Health:
    healthy: Optional[bool]
    note: Optional[str] = None
    body: Optional[str] = None   # the first 500 characters of a 200 answer to /health


async def _get(url: str, headers: Optional[Dict[str, str]] = None) -> httpx.Response:
    async with httpx.AsyncClient(timeout=LIMIT_S, verify=False) as client:
        return await client.get(url, headers=headers)


def _answered(r: httpx.Response) -> Health:
    ok = r.status_code == 200
    return Health(ok, None, r.text[:500] if ok else None)


def from_container_status(status: Optional[str]) -> Health:
    """What one `docker ps` status line ("Up 2 hours (healthy)") says about the registry."""
    s = (status or "").strip()
    low = s.lower()
    if not s or low == "check failed":
        return Health(None, "the registry container could not be checked")
    if low == "not found":
        return Health(False, "no registry container")
    if not low.startswith("up") or "(paused)" in low or "(unhealthy)" in low:
        return Health(False, f"the registry container: {s[:80]}")
    if "(healthy)" in low:
        return Health(True)
    if "(health: starting)" in low:
        return Health(None, "the registry container is starting")
    return Health(None, "the registry container runs and reports no health")


async def measure(cloud_url: Optional[str], port: Optional[int],
                  containers: Callable[[], Awaitable[Dict[str, Any]]]) -> Health:
    """`containers` answers {"registry": status line, ...} or {"note": why it cannot be measured here}; it is asked only
    when the registry gave no HTTP answer."""
    host_ip = os.getenv("CLOUD_OP_HEALTH_HOST_IP", "").strip()
    if host_ip:
        if not cloud_url:
            return Health(None, "no address is recorded for this operator")
        try:
            r = await _get(f"https://{host_ip}/health", {"Host": urlparse(cloud_url).hostname})
        except Exception as exc:  # noqa: BLE001 — the probe's failure is the answer, named
            return Health(False, f"probe failed: {type(exc).__name__}")
        return _answered(r)

    if port:
        gateway = os.getenv("DOCKER_BRIDGE_GATEWAY", "172.17.0.1")
        try:
            return _answered(await _get(f"http://{gateway}:{port}/health"))
        except Exception as exc:  # noqa: BLE001 — no HTTP answer: the container is asked instead
            why = f"no answer on the gateway ({type(exc).__name__})"
    else:
        why = "no port is recorded for this operator"

    try:
        statuses = await asyncio.wait_for(containers(), LIMIT_S)
    except asyncio.TimeoutError:
        return Health(None, f"{why}; the container check did not answer within {LIMIT_S:.0f} s")
    except Exception as exc:  # noqa: BLE001 — a check that fails is an unknown state, named
        return Health(None, f"{why}; the container check failed ({type(exc).__name__})")
    if "note" in statuses:
        return Health(None, f"{why}; {statuses['note']}")
    seen = from_container_status(statuses.get("registry"))
    return seen if seen.healthy is not None else Health(None, f"{why}; {seen.note}")
