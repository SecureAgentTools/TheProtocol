"""V0688 87-CR: whether a node a crawl is about to write a row for can be reached the way a crawl-written row is dialled.

The topology walk writes a row only for a registry it asked itself (its own answer, through the guard or the same-host path). The registry
card fan-out writes a row from a parent's table: the node has not been asked at all. `reached(base_url)` asks it once, the same way every
later flow will dial the row it becomes: peer client mode `row`, with the host decided as a crawl-written row's host before the row exists
(`crawl_rows.candidate`). A node that answers `/api/v1/public/registry-config` with a JSON object is reached; a refused address (private,
loopback, link-local, a special-use name), a refused port, no answer, another status or a body that is not an object is not. Any other error a client raises on a listed name reads as not reached too: the check never raises, because
a name taken from another registry's table must not be able to stop the fan-out of the cards that follow it.

A node that was not reached is not asked again for RETRY_SECONDS: a parent's table can keep listing a name this registry cannot reach, and
each cycle would otherwise wait out the read's limit for it again. The memory is per process, small (the names asked, at most MAX_REMEMBERED),
and forgets by age.
"""
from __future__ import annotations

import logging
import time
from typing import Dict, Optional
from urllib.parse import urlsplit

from . import crawl_rows, peer_reader
from .host_names import canonical_host

logger = logging.getLogger(__name__)

READ_TIMEOUT_SECONDS = 4.0
RETRY_SECONDS = 300.0
MAX_REMEMBERED = 512
MAX_PER_CYCLE = 20           # the nodes one pass of the card fan-out may ask (a node asked before and remembered as not reached costs none)
ROUTE = "/api/v1/public/registry-config"

_failed_at: Dict[str, float] = {}


def public_origin(base_url: object) -> Optional[str]:
    """scheme://host of a stored address, the port dropped: a node's public console answers on the scheme's own port, whatever lane its row names."""
    try:
        parts = urlsplit(str(base_url or "").strip())
        host = parts.hostname
        parts.port                      # a port that is no number is a ValueError: the address is no address
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not host:
        return None
    return f"{parts.scheme}://[{host}]" if ":" in host else f"{parts.scheme}://{host}"


class Budget:
    """How many nodes one pass of the card fan-out may still ask. A parent's table names as many nodes as it likes; each unanswered one costs up to
    READ_TIMEOUT_SECONDS, so a pass asks at most MAX_PER_CYCLE and the names it did not get to are asked on the next pass (a node reached becomes a
    row and is not asked again; one not reached is remembered for RETRY_SECONDS and costs nothing meanwhile)."""

    def __init__(self, left: Optional[int] = None):
        self.left = MAX_PER_CYCLE if left is None else left
        self.refused = 0

    def take(self) -> bool:
        if self.left <= 0:
            self.refused += 1
            return False
        self.left -= 1
        return True


def _remember(host: str, now: float) -> None:
    if len(_failed_at) >= MAX_REMEMBERED:
        for old in sorted(_failed_at, key=_failed_at.get)[: MAX_REMEMBERED // 4]:
            _failed_at.pop(old, None)
    _failed_at[host] = now


async def reached(base_url: object, *, budget: Optional[Budget] = None, now=time.monotonic) -> bool:
    """Whether the node at `base_url` answers its public registry config the way a crawl-written row is dialled. With a `budget` (one pass of the
    fan-out), a node that is not remembered as unreached is asked only while the budget lasts: out of it, the answer is False and `budget.refused` counts it."""
    origin = public_origin(base_url)
    if origin is None:
        return False
    host = canonical_host(urlsplit(origin).hostname)
    t = now()
    last = _failed_at.get(host)
    if last is not None and t - last < RETRY_SECONDS:
        return False
    if budget is not None and not budget.take():
        return False
    ok = False
    try:
        with crawl_rows.candidate(host):
            async with peer_reader.client("crawl_reach", cls="D1", mode="row", timeout=READ_TIMEOUT_SECONDS,
                                          headers={"Accept": "application/json"}) as client:
                r = await client.get(f"{origin}{ROUTE}", follow_redirects=False)
        if r.status_code == 200:
            try:
                ok = isinstance(r.json(), dict)
            except ValueError:
                ok = False
    except Exception as exc:  # noqa: BLE001 - whatever a client can raise on a listed name: not reached, no row, the caller carries on
        logger.info("[crawl-reach] %s not reached: %s", host, type(exc).__name__)
    if ok:
        _failed_at.pop(host, None)
    else:
        _remember(host, t)
    return ok
