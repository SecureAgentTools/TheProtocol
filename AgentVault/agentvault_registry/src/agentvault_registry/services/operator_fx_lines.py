"""The exchange route lines for a standing operator, printed. Nothing is changed (V0689 89-TX).

A new operator gets the lines when it is set up. An operator that was set up before its network had an exchange has
none. This verb prints what the provisioner would write today, from the same function
(cloud_provisioner.operator_fx_route), and names what the route needs beside them. Applying them is a step of a
release's runner.

Run it inside the network's own registry container:

    python -m agentvault_registry.services.operator_fx_lines <operator>

stdout: the env lines and nothing else. stderr: what was checked, and what is missing.
Exit 0: lines printed and everything checked was found. 1: lines printed, something is missing or could not be
checked. 2: no line (this network can give no exchange route, or has no such operator).
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import re
import sys
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Awaitable, Callable, List, Optional

# the ledger's partner rule names a peer by this key (agentvault_teg_layer_mvp core/cross_teg/partner_rule.py)
_PREFIXES = ("teg-layer-", "teg-", "registry-")
_DROP = re.compile(r"[^a-z0-9]")


@dataclass
class Report:
    code: int = 0
    lines: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    def refuse(self, why: str) -> "Report":
        self.code = 2
        self.notes.append(f"no line: {why}")
        return self

    def missing(self, what: str) -> None:
        self.code = 1
        self.notes.append(what)


def _peer_key(value: Any) -> str:
    v = str(value or "").strip().lower()
    for prefix in _PREFIXES:
        if v.startswith(prefix):
            v = v[len(prefix):]
            break
    return _DROP.sub("", v)


class _Rows:
    """Published peer rows, read by the route's own lookup in place of a database."""

    def __init__(self, rows: list):
        self._rows = rows

    async def execute(self, _statement):
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: list(self._rows)))


async def _operator_frames(base_url: str) -> list:
    """The network rows the operator publishes (its public topology), asked the way every peer crawl asks."""
    from agentvault_registry.routers.agent_locations import _crawl_client, _crawl_get, _get_public_url

    async with _crawl_client(10.0) as client:
        r = await _crawl_get(client, _get_public_url(base_url) or base_url, "/api/v1/public/topology")
    if r.status_code != 200:
        raise RuntimeError(f"its public topology answered {r.status_code}")
    frames = r.json().get("frames")
    if not isinstance(frames, list):
        raise RuntimeError("its public topology names no network rows")
    return frames


async def _ledger_partners() -> list:
    """The partners this network's own ledger holds."""
    from agentvault_registry.routers.teg_integration import TEG_API_BASE_URL, _get_teg_client

    r = await _get_teg_client().get(f"{TEG_API_BASE_URL}/api/v1/cross-teg/config",
                                    headers={"Authorization": f"Bearer {os.getenv('TEG_ADMIN_API_KEY', '')}"}, timeout=10.0)
    if r.status_code != 200:
        raise RuntimeError(f"the ledger answered {r.status_code}")
    return r.json()["partner_tegs"]


async def report(
    db, operator: str, *,
    frames_of: Callable[[str], Awaitable[list]] = _operator_frames,
    partners_of: Callable[[], Awaitable[list]] = _ledger_partners,
) -> Report:
    """The lines for `operator` and what the route needs beside them. Reads only."""
    from sqlalchemy import select

    from agentvault_registry import models
    from agentvault_registry.core.registry_slug import registry_slug
    from agentvault_registry.routers.teg_integration import _fx_route_find_active_peer
    from agentvault_registry.services import cloud_provisioner as cp

    out = Report()
    router_did = (os.getenv("FX_ROUTER_DID", "") or "").strip()
    if not router_did:
        return out.refuse("this network has no exchange account (FX_ROUTER_DID is not set)")
    card_name = await cp.own_card_name(db)
    if not (card_name or "").strip():
        return out.refuse("this network's card name cannot be read")
    if not cp.parent_has_fx_rail():
        return out.refuse("this network has no exchange switched on (FX_ENABLED, FX_ROUTE_ENABLED)")
    safe = cp._safe_name(operator)
    rows = (await db.execute(select(models.PeerRegistry))).scalars().all()
    mine = [r for r in rows if safe and cp._safe_name(r.name or "") == safe
            and (r.peer_type or "").lower() not in ("frame", "partner")]
    if not mine:
        return out.refuse(f"this network has no operator named {operator!r}")
    if (mine[0].status or "").upper() != "ACTIVE":
        return out.refuse(f"the operator's row here is {mine[0].status}, not ACTIVE")

    route = cp.operator_fx_route(cp.TRUST_DOMAIN, card_name, cp.BILATERAL_PEER_NAME, cp.peer_row_name_declared(),
                                 router_did, True)
    out.lines = route.env_lines()

    # 1. the operator's row for this network: the route finds its ledger's address through it
    try:
        frames = await frames_of(mine[0].base_url)
        active = [SimpleNamespace(name=str(f.get("name") or ""), status="ACTIVE") for f in frames
                  if isinstance(f, dict) and str(f.get("status") or "").upper() == "ACTIVE"]
        row = await _fx_route_find_active_peer(_Rows(active), route.registry_id)
        if row is None:
            names = ", ".join(repr(a.name) for a in active) or "none"
            out.missing(f"MISSING on the operator: no ACTIVE peer row for this network under the id {route.registry_id!r} "
                        f"(the network's card name is {card_name!r}; its ACTIVE network rows: {names})")
        else:
            out.notes.append(f"found on the operator: the row {row.name!r} (id {registry_slug(row.name)!r})")
    except Exception as e:  # noqa: BLE001
        out.missing(f"COULD NOT CHECK the operator's peer rows: {type(e).__name__}: {e}")

    # 2. the ledger's side: a transfer from the operator is refused unless this network's ledger holds it as a partner
    try:
        partners = await partners_of()
        key = _DROP.sub("", safe)
        held = sorted(str(p.get("teg_id")) for p in partners
                      if key in (_peer_key(p.get("teg_id")), _peer_key(p.get("registry_id"))))
        if held:
            out.notes.append(f"found on this network's ledger: the operator as partner {', '.join(held)}")
        else:
            out.missing(f"MISSING on this network's ledger: the operator is not a partner (add-partner teg-{safe})")
    except Exception as e:  # noqa: BLE001
        out.missing(f"COULD NOT CHECK this network's ledger partners: {type(e).__name__}: {e}")
    return out


async def _run(operator: str) -> Report:
    from agentvault_registry.database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        return await report(db, operator)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="operator_fx_lines",
                                 description="print a standing operator's exchange route lines; change nothing")
    ap.add_argument("operator")
    a = ap.parse_args(argv)
    # what the registry's modules print on import or log while they run belongs to stderr: stdout carries the lines only
    with contextlib.redirect_stdout(sys.stderr):
        result = asyncio.run(_run(a.operator))
    for line in result.lines:
        print(line)
    for note in result.notes:
        print(f"[operator-fx-lines] {note}", file=sys.stderr)
    return result.code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
