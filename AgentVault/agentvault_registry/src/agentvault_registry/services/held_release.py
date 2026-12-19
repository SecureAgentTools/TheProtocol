"""V0686 86-DS: an administrator ends a release that is held.

A release to a provider on another registry that stopped without a clear answer is held (contract_settlement.RELEASING): its units
may have reached the provider, so nothing sends them again and nothing takes them back by itself, and its contract can be neither
cancelled nor split while it is. One act ends it, in one of two ways:

  paid      the provider has the units. The milestone is released, and nothing more goes to the provider.
  not_paid  the provider has none of them. What the escrow gave the client to send on comes back from the client's account, and
            the milestone can be released again. When the client no longer holds the units, nothing changes.

The records are asked first (services/transfer_records), and an ending they contradict is refused. Where they settle nothing, the
administrator is told so, with everything that may have carried the units, before anything changes: the ending is made once they
say that they have looked at the provider's account. The first ending chosen is the only one: it is written with its reason before
anything moves, and sent again it goes on where it stopped.

A release on this registry is held when the ledger shows another amount under one of its references than was due. Some of its units
have left the escrow then, so `paid` is its only ending, once every payee has theirs.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from . import contract_settlement as cs
from . import escrow
from .transfer_records import Said, transfer_said

logger = logging.getLogger(__name__)

PAID, NOT_PAID = "paid", "not_paid"
WORDS = {PAID: "paid", NOT_PAID: "not paid"}
# The refusal of an ending that no record settles, until the administrator says that they have looked (`checked`)
UNCHECKED = "held_release_unchecked"
# The last request of a release that stopped may still be running on the ledger. An ending waits until none can be.
QUIET_MINUTES = 5
# A payout that has not ended by itself after this long is shown to the administrators, held or not.
SHOWN_AFTER_MINUTES = 60


@dataclass(frozen=True)
class Held:
    """A held release, as its contract's events tell it."""
    claim: Optional[int]        # the number its moves are named by; None for one claimed before they were numbered
    since: datetime
    newest: int                 # the id of its newest event
    quiet: bool                 # nothing of it can still be running
    chosen: Optional[str]       # the ending chosen for it
    amount: Optional[str]       # what was to be sent on, as it was written; None when the release was cut off before it said so
    transfer: Optional[str]     # what is known of its transfer: not_sent, moved_nothing, unknown; None when it was cut off


@dataclass(frozen=True)
class Found:
    """What the records say about it."""
    said: Said                  # whether the units reached the provider
    staged: Optional[Decimal]   # what the escrow gave the client to send on
    returned: bool              # and whether that is back
    settled: FrozenSet[str]     # the legs that are not sent any more when it ends as paid
    rest: bool                  # whether any other leg is left to send then


def _doc(payload: Any) -> Dict[str, Any]:
    return payload if isinstance(payload, dict) else json.loads(payload or "{}")


async def _read(db: AsyncSession, cid: str, seq: int) -> Held:
    """The events of the milestone's newest release."""
    rows = (await db.execute(text("""
        SELECT id, event_type, payload, created_at, created_at < now() - make_interval(mins => :quiet) AS quiet FROM contract_events
        WHERE contract_id=:c AND payload->>'seq' = :s
          AND id >= COALESCE((SELECT MAX(id) FROM contract_events WHERE contract_id=:c AND event_type='releasing' AND payload->>'seq' = :s), 0)
        ORDER BY id
    """), {"c": cid, "s": str(seq), "quiet": QUIET_MINUTES})).mappings().all()
    claim = amount = transfer = chosen = None
    for row in rows:
        kind, doc = row["event_type"], _doc(row["payload"])
        claim = claim or doc.get("claim")
        if kind == "release_failed":
            amount, transfer = doc.get("amount"), doc.get("transfer")
        elif kind == "release_ending":
            chosen = doc.get("ending")
        elif kind == "release_ending_failed":
            chosen = None
    last = rows[-1]
    return Held(claim=claim, since=rows[0]["created_at"], newest=int(last["id"]), chosen=chosen, amount=amount, transfer=transfer,
                quiet=bool(last["quiet"]) or last["event_type"] == "release_ending_failed")


async def _take(db: AsyncSession, cid: str, seq: int, ending: str) -> Tuple[cs.Standing, Held]:
    """Lock the contract and read the held release. 409, with the reason, when it cannot be ended this way now."""
    at = await cs.lock_contract(db, cid)
    which = f"The release of milestone {seq} of contract {cid}"
    if seq not in at.held:
        cs.refuse(f"{which} is " + ("under way, and not held." if seq in at.releasing else "not held."))
    if ending == NOT_PAID:
        cs.refuse(at.no_release())
    held = await _read(db, cid, seq)
    if not held.quiet:
        cs.refuse(f"{which} was acted on less than {QUIET_MINUTES} minutes ago, and that request may still be running. Try again a little later.")
    if held.chosen not in (None, ending):
        cs.refuse(f"{which} is being ended as {WORDS[held.chosen]}: only that ending may follow.")
    return at, held


async def _look_up(db: AsyncSession, c: dict, m: dict, held: Held) -> Found:
    """Ask the records. Raises forensic_readers.ReadFailed while the ledger gives no whole answer."""
    cid, seq = c["id"], int(m["seq"])
    _fee, legs = await cs.compute_release_legs(db, c, m)
    payee = c.get("payee_did") or c["provider_did"]
    theirs = [(due, name) for did, due, name in legs if did == payee]
    others = {f"ctrref:{cid}:{name}": name for did, _due, name in legs if did != payee}
    away = cs.provider_home(c) is not None
    names = cs.sent_on(cid, seq, held.claim) if away and held.claim is not None else None
    moved = await escrow.moved_under(db, [*others, *((names.stage, names.back) if names else ())])
    staged, returned = (moved.get(names.stage), names.back in moved) if names else (None, False)
    if m.get("payout_transfer_id"):
        said = Said(True, f"Transfer {m['payout_transfer_id']} is recorded for it.")
    elif not away:
        said = Said(True, "The provider is on this registry, and units of this release have left the escrow.")
    elif names is None:
        said = Said(None, "It was claimed before its moves were numbered, so this registry cannot look them up.")
    elif staged is None or held.transfer in ("not_sent", "moved_nothing"):
        said = Said(False, "Its units were not sent on to the provider.")
    elif returned:
        said = Said(False, "Its units are back in the escrow.")
    else:
        said = await transfer_said(db, payer=c["client_did"], payee=payee, message=names.message, key=names.key, since=held.since,
                                   amount=staged, written=held.amount or str(sum((due for due, _name in theirs), Decimal("0"))))
    settled = frozenset([name for _due, name in theirs] + [others[ref] for ref in moved if ref in others])
    return Found(said=said, staged=staged, returned=returned, settled=settled, rest=any(name not in settled for _did, _due, name in legs))


def _against(ending: str, held: Held, found: Found) -> Optional[str]:
    """Why the records refuse this ending; None when they do not."""
    if found.said.wait:
        return f"This release cannot be ended yet. {found.said.why}"
    if ending == PAID and found.said.left is False:
        return f"The provider was not paid by this release. {found.said.why} End it as not paid."
    if ending == NOT_PAID and found.said.left is True:
        return f"This release can only be ended as paid. {found.said.why}"
    if ending == NOT_PAID and held.claim is None:
        return f"{found.said.why} End it as paid once the provider has the units."
    return None


async def end(db: AsyncSession, cid: str, seq: int, ending: str, reason: str, *, actor: str, checked: bool = False) -> dict:
    """End a held release as `paid` or `not_paid`, on an administrator's word and within what the records allow. `checked`: they have
    looked at the provider's account; asked for where no record settles whether the provider has the units."""
    from .forensic_readers import ReadFailed
    at, held = await _take(db, cid, seq, ending)
    cs.refuse_mirrored(at.row)
    c, m = at.row, await cs.load_milestone(db, cid, seq)
    await db.commit()      # the records are read without the lock
    try:
        found = await _look_up(db, c, m, held)
    except ReadFailed as e:
        logger.warning("[CONTRACT] %s m%s: its records could not be read: %s", cid, seq, e)
        raise HTTPException(503, detail="The ledger could not be asked what it holds for this release, so nothing was changed. Try again later.")
    cs.refuse(_against(ending, held, found))
    if found.said.left is None and not checked and held.chosen != ending:
        raise HTTPException(409, detail={"error": UNCHECKED, "message": f"{found.said.why} Look at the provider's account on its own registry, then "
                                                                        f"send the ending again and say that you have checked."})
    if ending == PAID and found.rest:
        # what is left goes to others out of the client's escrow, and that waits while the client's funds are held (V0682 82-FH)
        from . import funds_hold
        await funds_hold.payout_gate(db, c["client_did"], c.get("payee_did") or c["provider_did"], "contract_release")
    at, now = await _take(db, cid, seq, ending)
    if now.newest != held.newest:
        cs.refuse(f"The release of milestone {seq} of contract {cid} changed while its records were read. Look at it again.")
    await cs.audit(db, cid, await cs.next_seq(db, cid), "release_ending", actor,
                   {"seq": seq, "claim": held.claim, "ending": ending, "reason": reason, "records": found.said.why,
                    **({"checked": True} if checked else {})})
    await db.commit()
    logger.warning("[CONTRACT] %s m%s: a held release is ended as %s by %s: %s (%s)", cid, seq, WORDS[ending], actor, reason, found.said.why)
    out = await (_paid if ending == PAID else _not_paid)(db, at.row, seq, held, found, actor)
    return {"contract_id": cid, "seq": seq, "ending": ending, "records": found.said.why, **out}


async def _paid(db: AsyncSession, c: dict, seq: int, held: Held, found: Found, actor: str) -> dict:
    """The provider has the units: the milestone is released, and only what others are still due goes out."""
    from .payout_ties import tie_milestone
    cs.refuse_mirrored(c)
    if found.said.transfer_id and await tie_milestone(db, c["id"], seq, found.said.transfer_id):
        await db.commit()
    out = await cs.drive_release(db, c, await cs.load_milestone(db, c["id"], seq), actor_did=actor, settled=found.settled)
    return {"status": "released", "completed": out["completed"]}


async def _not_paid(db: AsyncSession, c: dict, seq: int, held: Held, found: Found, actor: str) -> dict:
    """The provider has none of the units: they go back to the escrow, and the milestone can be released again."""
    from .ledger_unavailable import refusal_from_error
    from .payout_outcome import deposit_took_nothing
    cs.refuse_mirrored(c)
    cid = c["id"]
    if found.staged is not None and not found.returned:
        try:
            await escrow.escrow_deposit(c["client_did"], found.staged, cs.sent_on(cid, seq, held.claim).back, reason="contract_escrow")
        except Exception as e:  # noqa: BLE001 — only a proof that nothing was taken opens both endings again
            await db.rollback()
            why = cs.why_stopped(e)
            logger.error("[CONTRACT] %s m%s: the units of a held release did not come back: %s: %s", cid, seq, type(e).__name__, why)
            if not deposit_took_nothing(e):
                raise HTTPException(502, detail=f"Whether the units came back from the client's account is not known: {why}. Send the same "
                                                f"ending again in {QUIET_MINUTES} minutes: the ledger is asked first.")
            await cs.lock_contract(db, cid)
            await cs.audit(db, cid, await cs.next_seq(db, cid), "release_ending_failed", actor, {"seq": seq, "claim": held.claim, "error": why})
            await db.commit()
            raise refusal_from_error(e) or HTTPException(409, detail=(
                f"Nothing changed: the units did not come back from the client's account ({why}). The release is still held, and " + (
                    "either ending can be chosen." if found.said.left is None else
                    "it can be ended as not paid once the client's account holds the units again.")))
    at = await cs.lock_contract(db, cid)
    if seq not in at.held or (await _read(db, cid, seq)).claim != held.claim:
        cs.refuse(f"The release of milestone {seq} of contract {cid} has ended in the meantime.")
    await db.execute(text("UPDATE contract_milestones SET status='submitted' WHERE contract_id=:c AND seq=:s AND status='releasing'"),
                     {"c": cid, "s": seq})
    await cs.audit(db, cid, await cs.next_seq(db, cid), "milestone_reopened", actor,
                   {"seq": seq, "claim": held.claim, "ending": NOT_PAID, "returned": str(found.staged or 0)})
    await db.commit()
    return {"status": "submitted", "returned": str(found.staged or 0)}


# ── what waits for an administrator (services/dispute_queue shows it) ─────────────────────────────────────────────────────────

async def waiting(db: AsyncSession) -> List[Dict[str, Any]]:
    """The moves of contracts' units that are held, and those that have not ended by themselves within the hour, oldest first:
    a milestone's `release`, the payout of a contract's `end`, and an `accept` that still sets the client's units aside.
    `endings`: how an administrator can end it (end() above)."""
    from agentvault_registry.background_tasks.contract_reaper import OWED
    rows = (await db.execute(text(f"""
        SELECT c.id, c.title, c.client_did, c.provider_did, c.currency, w.what, w.seq, w.held, w.since,
               NULLIF(TRIM(c.counterparty_home_registry), '') IS NOT NULL AS away,
               CASE w.what WHEN 'release' THEN m.amount WHEN 'accept' THEN c.total_amount
                    ELSE (SELECT COALESCE(SUM(o.amount), 0) FROM contract_milestones o WHERE o.contract_id = c.id
                            AND o.status NOT IN ('released', 'cancelled', 'releasing')) END AS amount
        FROM (SELECT r.contract_id AS id, 'release' AS what, r.seq, r.held, r.since FROM ({cs.RELEASING}) r
              UNION ALL
              SELECT e.id, 'end', NULL, e.held, e.ended_at FROM ({OWED}) e
              UNION ALL
              SELECT a.id, 'accept', NULL, EXISTS (SELECT 1 FROM contract_events h WHERE h.contract_id = a.id AND h.event_type = 'escrow_held'),
                     a.agreed_at FROM contracts a WHERE {cs.SETTING_ASIDE}) w
        JOIN contracts c ON c.id = w.id
        LEFT JOIN contract_milestones m ON m.contract_id = w.id AND m.seq = w.seq
        WHERE w.held OR w.since < now() - make_interval(mins => :shown)
        ORDER BY w.since, w.id, w.seq
    """), {"stuck": cs.stuck_minutes(), "shown": SHOWN_AFTER_MINUTES})).mappings().all()
    return [{**dict(r), "endings": ([PAID, NOT_PAID] if r["away"] else [PAID]) if r["what"] == "release" and r["held"] else []} for r in rows]
