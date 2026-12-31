"""V0685 85-B3X: the issuer binding is on, on this registry and on its TEG, before the bundle of a partner root's frame is
imported into this frame's SPIRE server.

Before the invitation rail (approve, finalize) or the host script (POST /api/v1/admin/federation/partners/binding)
imports such a bundle, ensure():
  1. keeps a hold for each trust domain named (federation_partner_binding_holds, in a session of its own, committed at
     once), which every worker of this registry reads (core/mtls_auth.refresh_binding_holds);
  2. keeps the same holds on this frame's TEG (POST /api/v1/admin/licence/partner-hold; core/partner_hold there);
  3. waits until every worker of both honours them: core/mtls_auth.binding_stale_seconds() after this registry's commit,
     and the TEG's ready_in after its answer;
  4. reads both back: this worker reads the holds again now and binds, and the TEG answers every hold kept and its
     binding on.
Only then may the import run; anything else raises BindingNotReady and the caller imports nothing. A hold is never
removed, so the binding stays on for as long as the frame runs: it only ever refuses more.

What is held (binding_targets): the trust domain of a peer that takes the partner path (or whose row reads partner);
and, for a peer this network has not verified as one of its own frames while this network's list names partner roots,
each of those roots, so the binding is on whichever root the peer belongs to.
"""
from __future__ import annotations

import logging
import math
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .. import stopping
from . import federation_licence as fl

logger = logging.getLogger(__name__)

TEG_HOLD_PATH = "/admin/licence/partner-hold"
# a hold first kept this recently gets the whole wait again (its time is the transaction's start, before the commit)
COMMIT_SLACK_SECONDS = 30.0


class BindingNotReady(Exception):
    """The binding could not be shown on before an import: nothing may be imported. `retry_after` (whole seconds) when
    it will be on after a wait longer than the caller takes; None when something failed."""

    def __init__(self, message: str, *, retry_after: Optional[int] = None):
        super().__init__(message)
        self.retry_after = retry_after


def binding_targets(*, trust_domain: str, partner: bool, partner_root: Optional[str], same_network: bool,
                    partner_roots: Iterable[str]) -> List[Tuple[str, Optional[str]]]:
    """The (trust domain, partner root) pairs to hold before a peer's bundle is imported. Pure.

    A peer of a partner root (`partner`: it takes the partner path, or this frame's row for it reads partner): its own
    trust domain. A peer this network has not verified as one of its frames (`same_network` False) while this network's
    list names partner roots: each root, so the binding is on whichever root it belongs to. Anything else: nothing (a
    frame of this network)."""
    td = fl.normalize_trust_domain(trust_domain)
    root = fl.normalize_trust_domain(partner_root or "") or None
    if partner and td:
        return [(td, root)]
    if not same_network:
        roots = sorted({fl.normalize_trust_domain(r) for r in (partner_roots or ())} - {""})
        return [(r, r) for r in roots]
    return []


async def keep_hold(trust_domain: str, *, partner_root: Optional[str], site: str, by: Optional[int],
                    session_factory=None, now=time.time) -> Dict[str, Any]:
    """Keep the hold for `trust_domain` in a session of its own, committed now (the caller's transaction may still roll
    back; the hold stays, it only refuses more). The first hold of a trust domain is kept. Returns {"trust_domain",
    "new" (this call kept it), "held_at" (epoch seconds of the kept row), "committed_at"}. Raises on a database error."""
    from sqlalchemy import text
    td = fl.normalize_trust_domain(trust_domain)
    if session_factory is None:
        from ..database import AsyncSessionLocal as session_factory
    async with session_factory() as s:
        res = await s.execute(text(
            "INSERT INTO federation_partner_binding_holds (trust_domain, partner_root, site, held_by) "
            "VALUES (:td, :root, :site, :by) ON CONFLICT (trust_domain) DO NOTHING RETURNING trust_domain"),
            {"td": td, "root": fl.normalize_trust_domain(partner_root or "") or None, "site": (site or "")[:32],
             "by": by})
        new = res.first() is not None
        held_at = (await s.execute(text("SELECT EXTRACT(EPOCH FROM held_at) FROM federation_partner_binding_holds "
                                        "WHERE trust_domain = :td"), {"td": td})).scalar()
        await s.commit()
    return {"trust_domain": td, "new": new, "held_at": float(held_at or 0.0), "committed_at": now()}


async def teg_hold(method: str, body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """One call to this frame's TEG's hold route (POST keeps holds, GET reads them). Raises BindingNotReady on any
    answer but 200 and when the TEG cannot be reached."""
    try:
        from ..routers.teg_integration import TEG_ADMIN_API_KEY, TEG_API_BASE_URL, TEG_API_V1_PREFIX, _get_teg_client
        url = f"{TEG_API_BASE_URL}{TEG_API_V1_PREFIX}{TEG_HOLD_PATH}"
        headers = {"Authorization": f"Bearer {TEG_ADMIN_API_KEY}"}
        client = _get_teg_client()
        if method == "POST":
            resp = await client.post(url, json=body or {}, headers=headers, timeout=10.0)
        else:
            resp = await client.get(url, headers=headers, timeout=10.0)
    except Exception as exc:  # noqa: BLE001
        raise BindingNotReady(f"this frame's TEG was not reached for the binding hold ({type(exc).__name__})") from exc
    if resp.status_code != 200:
        raise BindingNotReady(f"this frame's TEG answered {resp.status_code} to the binding hold: "
                              f"{(resp.text or '')[:200]}")
    try:
        data = resp.json()
    except ValueError as exc:
        raise BindingNotReady("this frame's TEG answered the binding hold with no JSON") from exc
    if not isinstance(data, dict):
        raise BindingNotReady("this frame's TEG answered the binding hold with something else than a map")
    return data


async def ensure(targets: List[Tuple[str, Optional[str]]], *, site: str, by: Optional[int] = None,
                 wait_max: float = 15.0, keep=keep_hold, teg=teg_hold, sleep=stopping.sleep,
                 now=time.time) -> Dict[str, Any]:
    """Hold `targets` here and on this frame's TEG, wait until every worker of both honours the holds, and read both
    back. Returns what was held and how long it waited. Raises BindingNotReady (nothing may be imported): with
    retry_after when the holds are honoured only after more than `wait_max` seconds, without it when anything failed."""
    from ..core import mtls_auth
    pairs = [(fl.normalize_trust_domain(td), root) for td, root in (targets or [])]
    pairs = [(td, root) for td, root in pairs if td]
    if not pairs:
        return {"held": [], "waited": 0.0}
    tds = sorted({td for td, _root in pairs})
    w_reg = mtls_auth.binding_stale_seconds()
    ready = now()
    for td, root in pairs:
        try:
            kept = await keep(td, partner_root=root, site=site, by=by)
        except Exception as exc:  # noqa: BLE001
            raise BindingNotReady(f"the binding hold for {td} could not be kept here ({type(exc).__name__})") from exc
        if kept.get("new") or kept["committed_at"] - kept["held_at"] < w_reg + COMMIT_SLACK_SECONDS:
            ready = max(ready, kept["committed_at"] + w_reg + 0.5)
    answer = await teg("POST", {"trust_domains": tds})
    missing = [td for td in tds if td not in (answer.get("held") or {})]
    if missing:
        raise BindingNotReady(f"this frame's TEG does not list {', '.join(missing)} as held")
    try:
        ready = max(ready, now() + float(answer.get("ready_in") or 0.0))
    except (TypeError, ValueError) as exc:
        raise BindingNotReady("this frame's TEG answered the hold without a wait it can be read for") from exc
    wait = ready - now()
    if wait > wait_max:
        raise BindingNotReady(f"the binding holds on {', '.join(tds)} are honoured by every worker in {wait:.1f} s, "
                              f"longer than this call waits ({wait_max:.0f} s)", retry_after=int(math.ceil(wait)))
    if wait > 0 and await sleep(wait):
        # the registry was told to stop before the holds are honoured by every worker: not ready, never carry on (DESIGN_90TA)
        left = max(1, int(math.ceil(ready - now())))
        raise BindingNotReady(f"the binding holds on {', '.join(tds)} are honoured by every worker in {left} s; this "
                              "registry is stopping", retry_after=left)
    held = await mtls_auth.refresh_binding_holds(force=True)
    unread = [td for td in tds if td not in held]
    if unread or not mtls_auth.binding_on():
        raise BindingNotReady(f"this registry does not read {', '.join(unread) or 'the holds'} with its binding on")
    back = await teg("GET")
    unread = [td for td in tds if td not in (back.get("held") or {})]
    if unread or back.get("binding_on") is not True:
        raise BindingNotReady(f"this frame's TEG does not read {', '.join(unread) or 'the holds'} with its binding on")
    logger.warning("[partner-binding] %s: the issuer binding is on here and on this frame's TEG for %s (waited %.1f s)",
                   site, ", ".join(tds), max(0.0, wait))
    return {"held": tds, "waited": round(max(0.0, wait), 1)}


__all__ = ["BindingNotReady", "binding_targets", "keep_hold", "teg_hold", "ensure", "TEG_HOLD_PATH"]
