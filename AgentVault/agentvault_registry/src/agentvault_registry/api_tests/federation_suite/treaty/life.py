"""87-TS --life: what a registry's partners page says about the treaty with one partner root, as the numbers that must come back.

The life run (the doors and the refusals with every act switched off, after the treaty was ended, and after it was opened again) reads this
page of both registries in every phase. After the reopening the standing network must read what it read before: the same treaty state, the same
act switches, the same caps and shares. What is only used (moved, room, reserved) moves with the run's own payments and is not compared.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

ACTS = ("guild", "contracts", "a2a", "audit_grants")
STABLE = ("treaty", "root", "acts", "caps", "shares")      # the fields that must read the same after the reopening


def _root(s: Any) -> str:
    return str(s or "").strip().lower().rstrip("/")


def entry_for(page: Any, root: str) -> Optional[Dict[str, Any]]:
    """The opt-in entry of the partners page for `root`: the active one when there is one, else the newest (by opted_in_at); None when none."""
    entries = [e for e in ((page or {}).get("opt_ins") or []) if isinstance(e, dict) and _root(e.get("trust_domain")) == _root(root)] if isinstance(page, dict) else []
    if not entries:
        return None
    active = [e for e in entries if str(e.get("treaty") or "") == "active"]
    pool = active or entries
    return sorted(pool, key=lambda e: str(e.get("opted_in_at") or ""))[-1]


def state_of(page: Any, root: str) -> Dict[str, Any]:
    """What the page says about `root`: the treaty's state, the state of the root's own row, every act's switch word, the caps and shares per
    frame, and what is reserved or open right now. A page that could not be read, or has no entry for the root, says so in `error`."""
    if not isinstance(page, dict):
        return {"error": "the partners page could not be read"}
    e = entry_for(page, root)
    row = next((r for r in (page.get("roots") or []) if isinstance(r, dict) and _root(r.get("trust_domain")) == _root(root)), None)
    if e is None:
        return {"error": f"the partners page holds no opt-in entry for {root}", "root": (row or {}).get("state")}
    acts = {str(a.get("act")): str(a.get("mode")) for a in (e.get("acts") or []) if isinstance(a, dict) and a.get("act")}
    caps: Dict[str, Any] = {}
    shares: Dict[str, Any] = {}
    reserved: Dict[str, Any] = {}
    open_n = 0
    for f in e.get("frames") or []:
        if not isinstance(f, dict):
            continue
        td = str(f.get("trust_domain") or "?")
        inb, out = f.get("inbound") or {}, f.get("outbound") or {}
        nums = out.get("numbers") or {}
        caps[td] = {"fx_cap": f.get("fx_cap"), "inbound_cap": inb.get("cap"), "inbound_currency": inb.get("currency"),
                    "outbound_cap": nums.get("cap"), "outbound_currency": nums.get("currency"), "window_hours": inb.get("window_hours") or nums.get("window_hours")}
        shares[td] = dict(out.get("shares") or {})
        reserved[td] = {"inbound": inb.get("reserved"), "outbound": nums.get("reserved"), "by_act": nums.get("reserved_by_act") or {}}
        open_n += len(out.get("reservations") or []) + len(inb.get("open") or [])
    return {"treaty": str(e.get("treaty") or ""), "root": (row or {}).get("state"), "acts": acts, "caps": caps, "shares": shares,
            "reserved": reserved, "open_reservations": open_n, "dead_letters": int(e.get("open_dead_letter_count") or 0),
            "live_audit_grants": e.get("live_audit_grants"), "error": None}


def differences(before: Dict[str, Any], after: Dict[str, Any]) -> List[str]:
    """What read differently in the stable fields; an unreadable side is named, never read as equal."""
    out: List[str] = []
    for side in sorted(set(before) | set(after)):
        b, a = before.get(side) or {}, after.get(side) or {}
        if b.get("error") or a.get("error"):
            out.append(f"{side}: not comparable ({b.get('error') or a.get('error')})")
            continue
        for k in STABLE:
            if b.get(k) != a.get(k):
                out.append(f"{side}: {k} read {b.get(k)!r} before and reads {a.get(k)!r} now")
    return out


def open_reservations(state: Dict[str, Any]) -> Optional[int]:
    """How many reservations are still open on a side (None: unreadable). 'Paid or back' after the end means 0."""
    if not isinstance(state, dict) or state.get("error"):
        return None
    n = int(state.get("open_reservations") or 0)
    for r in (state.get("reserved") or {}).values():
        for k in ("inbound", "outbound"):
            try:
                n += 1 if float(r.get(k) or 0) > 0 else 0
            except (TypeError, ValueError):
                return None
    return n
