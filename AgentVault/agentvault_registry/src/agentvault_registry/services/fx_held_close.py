"""V0679 78-HS (Guild gwo_262d8e061cfb245224341393): a held swap dead letter is closed by an admin act on the ledger's own evidence.

A cross-currency swap (routers/teg_integration._fx_cross_currency_swap) whose lock, credit or refund leg answered with an outcome it could
not learn parks a dead letter in phase swap_unknown (FX_HELD_PHASES): HELD, nothing refunds or re-delivers it on its own. Before this,
only a hand edit could close one. Now one admin act (POST /api/v1/teg/fx/dead-letters/{id}/close-held, with a reason) closes it on what
the ledger itself holds, never on the caller's word.

THE EVIDENCE. Each of the swap's legs is read by its own key (routers/teg_integration.swap_leg_keys, the rule the swap derived them
with): on the TEG that ran it (GET /api/v1/admin/fx/move/{key}: what the TEG holds under fxref:<key>, a read that moves nothing), and,
for the legs on this frame, in this frame's event store too (the leg's LedgerBalanceChanged, whose `ref` is the leg's key). The TEG's
answer decides; the store's record stands beside it, and a disagreement refuses the close by name (an emit that was dropped reads as no
move in the store alone). The credit runs on the destination frame: read on its TEG over the lane the credit used; that frame's store is
not read from here, and the evidence says so.

THE OUTCOME, one of three, by the evidence (`decide`):
  nothing_owed   nothing moved (or the lock moved and its refund moved, so the sender holds it again): the row closes, nothing owed;
  refundable     only the lock moved: the row is handed to fx_router_keeper (phase swap_refundable), which runs the swap's OWN refund
                 leg (fx/move from @fx_reserve to the sender under the swap's refund key) until it moves; never a new money path;
  refused (409)  the credit moved: that is the delivery's, not this act's; the moved leg is named.
Anything not known now (a TEG or store that could not be read, a leg in flight, a row this act cannot place) refuses the close and
says what could not be read. Never closed on missing evidence.

V0686 86-TX, a swap into a frame of a partner root: a lock that has not moved yet may still be on its way to the TEG, so a row younger than
YOUNG_SECONDS is not closed as nothing owed on that; and its credit is asked about only where one may have run (`read_legs`).

THE WRITE. The evidence is read twice; the second read, right before the write, must answer what the first did (a leg that lands in
between refuses). The close is one conditional write (still swap_unknown, pending, unclaimed); a second call is refused by name. The
row keeps the evidence (who read, when, which keys, what each source answered), and an audit row is written (security_audit_logs).
"""
from __future__ import annotations

import datetime as _dt
import logging
import os
import re
from typing import Any, Dict, Optional, Tuple

from sqlalchemy import text

logger = logging.getLogger(__name__)

HELD_PHASE = "swap_unknown"
REFUNDABLE_PHASE = "swap_refundable"
STAGES = ("lock", "credit", "refund")
LOCAL_LEGS = ("lock", "refund")
# the park sites' own wording (routers/teg_integration._fx_cross_currency_swap), for a row parked before the stage was a column
NOTE_STAGES = (("the source lock's outcome is not known", "lock"),
               ("the credit's outcome is not known", "credit"),
               ("the credit was refused, the source refund", "refund"))
_NOTE_DEST = re.compile(r"credit key=\S+ on (\S+) \(")
REASON_MIN, REASON_MAX = 3, 300
YOUNG_SECONDS = 300
STORE_LIMIT = 50


class CloseRefused(Exception):
    def __init__(self, status: int, code: str, sentence: str, evidence: Optional[Dict[str, Any]] = None):
        super().__init__(sentence)
        self.status, self.code, self.sentence, self.evidence = status, code, sentence, evidence


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


# ── where the swap stopped ──────────────────────────────────────────────────────────────────────────────────────────

def place(row: Any) -> Optional[Dict[str, Any]]:
    """{stage, dest_teg_id, dest_registry_id, placed_by} for a held swap row, or None when this act cannot place it. The swap's park sites
    write the stage and the destination (migration 0301); a row parked before that is placed from its note's fixed wording."""
    stage = getattr(row, "swap_stage", None)
    if stage in STAGES:
        return {"stage": stage, "dest_teg_id": getattr(row, "dest_teg_id", None),
                "dest_registry_id": getattr(row, "dest_registry_id", None), "placed_by": "recorded"}
    note = str(getattr(row, "last_error", "") or "")
    stage = next((st for prefix, st in NOTE_STAGES if note.startswith(prefix)), None)
    if stage is None:
        return None
    m = _NOTE_DEST.search(note)
    return {"stage": stage, "dest_teg_id": m.group(1) if m else None, "dest_registry_id": None, "placed_by": "note"}


def dest_is_partner(row: Any) -> bool:
    """V0685 85-B2: is the held swap's destination a frame of a partner root? Decided by the row alone: the swap's park
    sites write its cross-root stamp (migration 0317) on a swap into a frame of a partner root and on no other, so a peer
    row renamed or deleted since the swap cannot change the answer, and nothing is read to give it."""
    return bool(getattr(row, "cross_root", None))


# ── the two reads of a leg ─────────────────────────────────────────────────────────────────────────────────────────

async def read_teg_leg(base: Optional[str], key: str) -> Dict[str, Any]:
    """What a TEG holds under one leg's key: moved | not_run | in_flight | unreadable, with its executions."""
    if not base:
        return {"answer": "unreadable", "why": "no TEG to read it on"}
    from agentvault_registry.routers.teg_integration import _get_teg_client
    admin_key = os.environ.get("TEG_ADMIN_API_KEY", "")
    try:
        r = await _get_teg_client().get(f"{base}/api/v1/admin/fx/move/{key}", headers={"Authorization": f"Bearer {admin_key}"},
                                        timeout=15.0)
    except Exception as e:  # noqa: BLE001 — a TEG that cannot be read is a read that failed, said as one
        return {"answer": "unreadable", "why": f"the TEG could not be read: {type(e).__name__}"}
    if r.status_code != 200:
        return {"answer": "unreadable", "why": f"the TEG answered {r.status_code}"}
    try:
        body = r.json()
        executions = [{k: x.get(k) for k in ("transaction_id", "status", "from_did", "to_did", "amount")} for x in body.get("executions") or []]
        moved, in_flight = bool(body["moved"]), bool(body["in_flight"])
    except (ValueError, KeyError, TypeError, AttributeError):
        return {"answer": "unreadable", "why": "the TEG's answer could not be read"}
    return {"answer": "moved" if moved else ("in_flight" if in_flight else "not_run"), "executions": executions}


async def read_store_leg(key: str, around: _dt.datetime) -> Dict[str, Any]:
    """This frame's event store's record of one leg (its LedgerBalanceChanged, `ref` the leg's key): recorded | none | unreadable."""
    from agentvault_registry.routers.admin_health import _resolve_event_store
    url, internal_key = _resolve_event_store("local")
    if not url:
        return {"answer": "unreadable", "why": "no event store is configured here"}
    start = around - _dt.timedelta(hours=1)
    end = min(_now(), around + _dt.timedelta(days=30))
    params = {"event_type": "LedgerBalanceChanged", "ref": key, "start": start.isoformat(), "end": end.isoformat(),
              "limit": STORE_LIMIT, "order": "asc"}
    try:
        import httpx
        from agentvault_registry.es_ssl_helper import get_httpx_verify
        async with httpx.AsyncClient(timeout=20.0, verify=get_httpx_verify()) as c:
            r = await c.get(f"{url}/api/v1/forensics/search", params=params, headers={"X-Internal-Key": internal_key})
    except Exception as e:  # noqa: BLE001
        return {"answer": "unreadable", "why": f"the event store could not be read: {type(e).__name__}"}
    if r.status_code != 200:
        return {"answer": "unreadable", "why": f"the event store answered {r.status_code}"}
    try:
        body = r.json()
        events = [e for e in body.get("events") or [] if (e.get("data") or {}).get("ref") == key]
    except (ValueError, AttributeError, TypeError):
        return {"answer": "unreadable", "why": "the event store's answer could not be read"}
    filtered = (body.get("applied_filters") or {}).get("ref") == key
    if not filtered and body.get("truncated"):
        # a store that does not know the ref filter answered the whole window, and the window was full
        return {"answer": "unreadable", "why": "the event store did not apply the ref filter and its window was full"}
    return {"answer": "recorded" if events else "none", "events": [str(e.get("id")) for e in events]}


async def read_legs(row: Any, placed: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Every leg of the swap, read now: {leg: {key, teg, store}}. The credit of a swap that stopped at its lock was never attempted, and one whose
    refund is what stopped had its credit refused: a partner root's frame is not asked about either."""
    from agentvault_registry.routers.teg_integration import swap_leg_keys, _resolve_dest_teg_mtls_base
    keys = swap_leg_keys(str(row.route_id))
    local_base = os.environ.get("TEG_API_BASE_URL", "http://teg-layer:8080")
    around = row.created_at if getattr(row, "created_at", None) else _now()
    if around.tzinfo is None:
        around = around.replace(tzinfo=_dt.timezone.utc)
    legs: Dict[str, Dict[str, Any]] = {}
    for leg in LOCAL_LEGS:
        legs[leg] = {"key": keys[leg], "teg": await read_teg_leg(local_base, keys[leg]), "store": await read_store_leg(keys[leg], around)}
    if placed["stage"] == "lock" and (placed.get("dest_partner") or not placed.get("dest_teg_id")):
        legs["credit"] = {"key": keys["credit"], "teg": {"answer": "not_attempted",
                                                         "why": "the swap stops at a lock whose outcome is not known: no credit follows"},
                          "store": {"answer": "not_read", "why": "the destination frame's store is not read from here"}}
        return legs
    if placed["stage"] == "refund" and placed.get("dest_partner"):
        legs["credit"] = {"key": keys["credit"], "teg": {"answer": "not_run", "why": "the destination refused it, and the swap asked no more"},
                          "store": {"answer": "not_read", "why": "the destination frame's store is not read from here"}}
        return legs
    if placed.get("dest_partner"):
        # V0685 85-B2: a frame of a partner root is never sent the shared TEG key, and its TEG takes this frame's swap legs
        # only, never a read of them: the credit is read there, by hand. V0686 86-TX: but for a payout from a reservation, of
        # which that TEG says what became of it
        from agentvault_registry.services import cross_root_reservations
        said = await cross_root_reservations.credit_of_swap(str(row.route_id))
        legs["credit"] = {"key": keys["credit"],
                          "teg": said or {"answer": "unreadable",
                                          "why": "the destination is a frame of a partner root, whose TEG is not read from here"},
                          "store": {"answer": "not_read", "why": "the destination frame's store is not read from here"}}
        return legs
    base = None
    if placed.get("dest_teg_id"):
        try:
            base = await _resolve_dest_teg_mtls_base(placed["dest_teg_id"], placed.get("dest_registry_id") or "")
        except Exception as e:  # noqa: BLE001
            base = None
            logger.warning("[FX-HELD] the destination TEG %s of %s could not be resolved: %s", placed["dest_teg_id"], row.route_id, e)
    credit = await read_teg_leg(base, keys["credit"])
    if base is None:
        credit = {"answer": "unreadable", "why": f"the destination TEG ({placed.get('dest_teg_id') or 'not named'}) could not be reached"}
    legs["credit"] = {"key": keys["credit"], "teg": credit,
                      "store": {"answer": "not_read", "why": "the destination frame's store is not read from here"}}
    return legs


# ── the one decision ──────────────────────────────────────────────────────────────────────────────────────────────────

def decide(stage: str, legs: Dict[str, Dict[str, Any]]) -> Tuple[str, str, Optional[str]]:
    """(outcome, sentence, leg) from the evidence: outcome nothing_owed | refundable | moved | unknown | disagree. Pure."""
    for leg in ("lock", "credit", "refund"):
        t = legs[leg]["teg"]["answer"]
        if t == "unreadable":
            return "unknown", f"the {leg} could not be read on its TEG ({legs[leg]['teg'].get('why')}): nothing is closed", leg
        if t == "in_flight":
            return "unknown", f"the {leg} is in flight on its TEG: read again later, nothing is closed", leg
    for leg in LOCAL_LEGS:
        t, st = legs[leg]["teg"]["answer"], legs[leg]["store"]["answer"]
        if st == "unreadable":
            return "unknown", f"the {leg} could not be read in the event store ({legs[leg]['store'].get('why')}): nothing is closed", leg
        if (t == "moved") != (st == "recorded"):
            said = "moved it and the store holds no record of it" if t == "moved" else "holds no move and the store records one"
            return "disagree", f"the {leg}'s sources disagree: its TEG {said}; nothing is closed", leg
    lock, credit, refund = (legs[x]["teg"]["answer"] for x in ("lock", "credit", "refund"))
    if credit == "moved":
        return "moved", "the credit moved at the destination: that is the delivery's, not this act's; nothing is closed", "credit"
    if refund == "moved" and lock != "moved":
        return "disagree", "the refund moved and the lock did not: nothing is closed; read the ledger by hand", "refund"
    if lock == "moved" and refund == "moved":
        return "nothing_owed", "the lock moved and its refund moved: the sender holds it again, nothing is owed", None
    if lock == "moved":
        return "refundable", "only the lock moved: the keeper refunds the sender on the swap's own refund leg", "lock"
    return "nothing_owed", "no leg moved: nothing is owed", None


def _same(a: Dict[str, Dict[str, Any]], b: Dict[str, Dict[str, Any]]) -> Optional[str]:
    """The first leg whose answers differ between two reads, or None."""
    for leg in a:
        if a[leg]["teg"]["answer"] != b.get(leg, {}).get("teg", {}).get("answer") or \
                a[leg]["store"]["answer"] != b.get(leg, {}).get("store", {}).get("answer"):
            return leg
    return None


# ── the act ───────────────────────────────────────────────────────────────────────────────────────────────────────

async def _load(db, row_id: str):
    from sqlalchemy import select
    from agentvault_registry import models
    return (await db.execute(select(models.FxRouteDeadLetter).where(models.FxRouteDeadLetter.id == row_id))).scalar_one_or_none()


def _state_refusal(row: Any) -> Optional[CloseRefused]:
    if row.phase == REFUNDABLE_PHASE or (row.status == "closed" and getattr(row, "closed_at", None)):
        by = getattr(row, "closed_by", None) or "an admin"
        at = row.closed_at.isoformat() if getattr(row, "closed_at", None) else "earlier"
        what = "handed to the keeper as refundable" if row.phase == REFUNDABLE_PHASE else "closed, nothing owed"
        return CloseRefused(409, "already_closed", f"this dead letter was already {what}, by {by} at {at}")
    if row.phase != HELD_PHASE:
        return CloseRefused(409, "not_a_held_swap", f"this dead letter is in phase {row.phase}, not {HELD_PHASE}: this act closes a held swap only")
    if row.status != "pending" or getattr(row, "claimed_by", None):
        return CloseRefused(409, "not_pending", f"this dead letter is {row.status}{', claimed' if row.claimed_by else ''}: nothing to close")
    return None


async def close_held(db, row_id: str, *, actor: str, reason: str) -> Dict[str, Any]:
    """The act. Returns {id, outcome, sentence, evidence}; raises CloseRefused (with the evidence read so far) otherwise."""
    reason = " ".join(str(reason or "").split())
    if not (REASON_MIN <= len(reason) <= REASON_MAX):
        raise CloseRefused(422, "reason", f"name why this held swap is closed ({REASON_MIN} to {REASON_MAX} characters)")
    row = await _load(db, row_id)
    if row is None:
        raise CloseRefused(404, "not_found", f"no FX dead letter {row_id} on this registry")
    refusal = _state_refusal(row)
    if refusal:
        raise refusal
    swap_id = str(row.route_id)      # read off the row now: after the write's commit an attribute read would be a lazy load
    placed = place(row)
    if placed is None:
        raise CloseRefused(409, "not_placed", "this act cannot tell where the swap stopped (no recorded stage, and its note is not the "
                                              "swap's wording): nothing is closed")
    placed["dest_partner"] = dest_is_partner(row)
    first_at, first = _now().isoformat(), await read_legs(row, placed)
    outcome, sentence, leg = decide(placed["stage"], first)
    evidence: Dict[str, Any] = {"read_by": actor, "reason": reason, "swap_id": swap_id, "stage": placed["stage"],
                                "placed_by": placed["placed_by"], "dest_teg_id": placed.get("dest_teg_id"),
                                "reads": [{"at": first_at, "legs": first}], "outcome": outcome, "sentence": sentence}
    if outcome not in ("nothing_owed", "refundable"):
        raise CloseRefused(409 if outcome in ("moved", "disagree") else 503, outcome, sentence, evidence)
    if placed["dest_partner"] and outcome == "nothing_owed" and first["lock"]["teg"]["answer"] != "moved":
        asked_again = row.created_at + _dt.timedelta(seconds=YOUNG_SECONDS)
        if _now() < asked_again:
            evidence["outcome"], evidence["sentence"] = "too_early", (
                f"no leg has moved so far, and the lock may still be on its way to the TEG: nothing is closed before "
                f"{asked_again.isoformat(timespec='seconds')}")
            raise CloseRefused(425, "too_early", evidence["sentence"], evidence)
    # the second read, right before the write: a leg that landed in between refuses the close
    second_at, second = _now().isoformat(), await read_legs(row, placed)
    evidence["reads"].append({"at": second_at, "legs": second})
    changed = _same(first, second)
    if changed:
        evidence["outcome"], evidence["sentence"] = "changed", f"the {changed} changed between the two reads: nothing is closed; read again"
        raise CloseRefused(409, "changed", evidence["sentence"], evidence)
    import json
    params = {"i": row_id, "ev": json.dumps(evidence, default=str), "by": actor[:120], "why": reason[:300]}
    if outcome == "nothing_owed":
        sql = ("UPDATE fx_route_dead_letters SET status = 'closed', resolved_at = now(), close_evidence = CAST(:ev AS JSONB), "
               "closed_by = :by, closed_reason = :why, closed_at = now(), last_error = :note "
               "WHERE id = :i AND phase = 'swap_unknown' AND status = 'pending' AND claimed_by IS NULL")
        params["note"] = f"closed, nothing owed: {sentence}"[:480]
    else:
        sql = ("UPDATE fx_route_dead_letters SET phase = 'swap_refundable', close_evidence = CAST(:ev AS JSONB), closed_by = :by, "
               "closed_reason = :why, closed_at = now(), last_error = :note "
               "WHERE id = :i AND phase = 'swap_unknown' AND status = 'pending' AND claimed_by IS NULL")
        params["note"] = f"handed to the keeper: {sentence}"[:480]
    res = await db.execute(text(sql), params)
    if getattr(res, "rowcount", 0) != 1:
        await db.rollback()
        raise CloseRefused(409, "raced", "another close or a keeper took this dead letter between the read and the write: nothing is "
                                         "closed here", evidence)
    await db.commit()
    try:
        from agentvault_registry.services.admin_audit import log_admin_action
        await log_admin_action(db, action="fx.dead_letter.close_held", actor_id=actor, target_type="fx_route_dead_letter",
                               target_id=row_id, outcome="success",
                               details={"outcome": outcome, "swap_id": swap_id, "stage": placed["stage"], "reason": reason})
    except Exception:  # noqa: BLE001 — the close stands and its evidence is on the row; the audit row is the second record
        logger.warning("[FX-HELD] the audit row of the close of %s was not written", row_id, exc_info=True)
    logger.warning("[FX-HELD] dead letter %s (swap %s) %s by %s: %s", row_id, swap_id, outcome, actor, sentence)
    return {"id": row_id, "outcome": outcome, "sentence": sentence, "evidence": evidence}
