"""V0686 86-DS: an administrator ends a release that is held.

A release to a provider on another registry that stopped without a clear answer is held (contract_settlement.RELEASING): its units
may have reached the provider, so nothing sends them again and nothing takes them back by itself, and its contract can be neither
cancelled nor split while it is. One act ends it, in one of two ways, by the rules of services/held_ending:

  paid      the provider has the units. The milestone is released, and nothing more goes to the provider.
  not_paid  the provider has none of them. What the escrow gave the client to send on comes back from the client's account, and
            the milestone can be released again. When the client no longer holds the units, nothing changes.

A release on this registry is held when the ledger shows another amount under one of its references than was due. Some of its units
have left the escrow then, so `paid` is its only ending, once every payee has theirs.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, FrozenSet, List, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from . import contract_cross_root as _cx
from . import contract_settlement as cs
from . import escrow, held_ending
from .held_ending import NOT_PAID, PAID, QUIET_MINUTES, SHOWN_AFTER_MINUTES, UNCHECKED  # noqa: F401 (named here since V0686)
from .transfer_records import Said, transfer_said


@dataclass(frozen=True)
class Told(held_ending.Told):
    """A held release, as its contract's events tell it."""
    claim: Optional[int]        # the number its moves are named by; None for one claimed before they were numbered
    transfer: Optional[str]     # what is known of its transfer: not_sent, moved_nothing, unknown; None when it was cut off


@dataclass(frozen=True)
class Found(held_ending.Found):
    """What the records say about it."""
    settled: FrozenSet[str]     # the legs that are not sent any more when it ends as paid
    rest: bool                  # whether any other leg is left to send then


def _doc(payload: Any) -> Dict[str, Any]:
    return payload if isinstance(payload, dict) else json.loads(payload or "{}")


async def _read(db: AsyncSession, cid: str, seq: int) -> Told:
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
    return Told(claim=claim, since=rows[0]["created_at"], newest=int(last["id"]), chosen=chosen, amount=amount, transfer=transfer,
                quiet=bool(last["quiet"]) or last["event_type"] == "release_ending_failed")


class Release(held_ending.Held):
    """The held release of a milestone."""
    what, payee, purse = "release", "provider", "the client's account"
    CHOSEN, FAILED = "release_ending", "release_ending_failed"

    def __init__(self, db: AsyncSession, cid: str, seq: int):
        super().__init__(db)
        self.cid, self.seq = cid, seq
        self.which = f"The release of milestone {seq} of contract {cid}"
        self.at: Optional[cs.Standing] = None       # how the contract stood when it was locked
        self.milestone: Dict[str, Any] = {}

    async def lock(self) -> None:
        self.at = await cs.lock_contract(self.db, self.cid)

    async def read(self, ending: str) -> Told:
        at = self.at
        cs.refuse_mirrored(at.row)
        if self.seq not in at.held:
            cs.refuse(f"{self.which} is " + ("under way, and not held." if self.seq in at.releasing else "not held."))
        if ending == NOT_PAID:
            cs.refuse(at.no_release())
        told = await _read(self.db, self.cid, self.seq)
        self.milestone = await cs.load_milestone(self.db, self.cid, self.seq)
        if _cx.crossing(at.row) and not self.milestone.get("payout_transfer_id"):
            # V0688 87-TC: its payment is a swap out of the room kept for it, which leaves no stage and no way back to read here. `not_paid` would
            # open a milestone whose room was paid, and a refund would then pay the same units twice. The registry finishes it from the room's record.
            cs.refuse(f"The payment of milestone {self.seq} of contract {self.cid} goes out of the room kept for it on the other network's ledger: "
                      f"it is not ended here. The registry finishes it from that room's own record, and while the ledgers have not said what "
                      f"became of it, it waits.")
        return told

    async def look_up(self, told: Told) -> Found:
        db, c, m, cid, seq = self.db, self.at.row, self.milestone, self.cid, self.seq
        _fee, legs = await cs.compute_release_legs(db, c, m)
        payee = c.get("payee_did") or c["provider_did"]
        theirs = [(due, name) for did, due, name in legs if did == payee]
        others = {f"ctrref:{cid}:{name}": name for did, _due, name in legs if did != payee}
        away = cs.provider_home(c) is not None
        # V0691 91-CH2: a release a ruling claimed is paid through the market: no stage and no transfer stand for it, so their absence
        # proves nothing. It ends as one on this registry does, as paid.
        market = away and not _cx.crossing(c) and await cs.claimed_by_ruling(db, cid, seq)
        names = cs.sent_on(cid, seq, told.claim) if away and not market and told.claim is not None else None
        moved = await escrow.moved_under(db, [*others, *((names.stage, names.back) if names else ())])
        staged, returned = (moved.get(names.stage), names.back in moved) if names else (None, False)
        if m.get("payout_transfer_id"):
            said = Said(True, f"Transfer {m['payout_transfer_id']} is recorded for it.")
        elif market:
            said = Said(True, "The provider is on another registry and a ruling released this part: the market of this registry sends the "
                              "share, and units of it may have left the escrow. It ends as paid, once the provider has them.")
        elif not away:
            said = Said(True, "The provider is on this registry, and units of this release have left the escrow.")
        elif names is None:
            said = Said(None, "It was claimed before its moves were numbered, so this registry cannot look them up.")
        elif staged is None or told.transfer in ("not_sent", "moved_nothing"):
            said = Said(False, "Its units were not sent on to the provider.")
        elif returned:
            said = Said(False, "Its units are back in the escrow.")
        else:
            said = await transfer_said(db, payer=c["client_did"], payee=payee, message=names.message, key=names.key, since=told.since,
                                       amount=staged, written=told.amount or str(sum((due for due, _name in theirs), Decimal("0"))))
        settled = frozenset([name for _due, name in theirs] + [others[ref] for ref in moved if ref in others])
        return Found(said=said, staged=staged, returned=returned, settled=settled, rest=any(name not in settled for _did, _due, name in legs))

    def against(self, ending: str, told: Told, found: Found) -> Optional[str]:
        why = super().against(ending, told, found)
        if why is None and ending == NOT_PAID and told.claim is None:
            return f"{found.said.why} End it as paid once the provider has the units."
        return why

    async def gate(self, ending: str, found: Found) -> None:
        if ending == PAID and found.rest:
            # what is left goes to others out of the client's escrow, and that waits while the client's funds are held (V0682 82-FH)
            from . import funds_hold
            c = self.at.row
            await funds_hold.payout_gate(self.db, c["client_did"], c.get("payee_did") or c["provider_did"], "contract_release")

    async def note(self, event: str, told: Told, actor: str, said: Dict[str, Any]) -> None:
        cs.refuse_mirrored(self.at.row)
        await cs.audit(self.db, self.cid, await cs.next_seq(self.db, self.cid), event, actor, {"seq": self.seq, "claim": told.claim, **said})


async def end(db: AsyncSession, cid: str, seq: int, ending: str, reason: str, *, actor: str, checked: bool = False) -> dict:
    """End a held release as `paid` or `not_paid`, on an administrator's word and within what the records allow. `checked`: they have
    looked at the provider's account; asked for where no record settles whether the provider has the units."""
    release = Release(db, cid, seq)
    told, found = await release.choose(ending, reason, actor=actor, checked=checked)
    out = await (_paid if ending == PAID else _not_paid)(release, release.at.row, told, found, actor)
    return {"contract_id": cid, "seq": seq, "ending": ending, "records": found.said.why, **out}


async def _paid(release: Release, c: dict, told: Told, found: Found, actor: str) -> dict:
    """The provider has the units: the milestone is released, and only what others are still due goes out."""
    from .payout_ties import tie_milestone
    db, seq = release.db, release.seq
    cs.refuse_mirrored(c)
    if found.said.transfer_id and await tie_milestone(db, c["id"], seq, found.said.transfer_id):
        await db.commit()
    out = await cs.drive_release(db, c, await cs.load_milestone(db, c["id"], seq), actor_did=actor, settled=found.settled)
    return {"status": "released", "completed": out["completed"]}


async def _not_paid(release: Release, c: dict, told: Told, found: Found, actor: str) -> dict:
    """The provider has none of the units: they go back to the escrow, and the milestone can be released again."""
    db, cid, seq = release.db, c["id"], release.seq
    cs.refuse_mirrored(c)
    await release.take_back(NOT_PAID, told, found, actor, lambda: escrow.escrow_deposit(
        c["client_did"], found.staged, cs.sent_on(cid, seq, told.claim).back, reason="contract_escrow", returns_stage=True))
    at = await cs.lock_contract(db, cid)
    if seq not in at.held or (await _read(db, cid, seq)).claim != told.claim:
        cs.refuse(f"{release.which} has ended in the meantime.")
    await db.execute(text("UPDATE contract_milestones SET status='submitted' WHERE contract_id=:c AND seq=:s AND status='releasing'"),
                     {"c": cid, "s": seq})
    await release.note("milestone_reopened", told, actor, {"ending": NOT_PAID, "returned": str(found.staged or 0)})
    await db.commit()
    return {"status": "submitted", "returned": str(found.staged or 0)}


# ── what waits for an administrator (services/dispute_queue shows it) ─────────────────────────────────────────────────────────

async def waiting(db: AsyncSession) -> List[Dict[str, Any]]:
    """The moves of contracts' units that are held, and those that have not ended by themselves within the hour, oldest first:
    a milestone's `release`, the payout of a contract's `end`, an `accept` that still sets the client's units aside, and a `change` of
    terms whose units are not confirmed yet (V0691 91-CH3, its `number`). `endings`: how an administrator can end it (end() above)."""
    from agentvault_registry.background_tasks.contract_reaper import OWED
    rows = (await db.execute(text(f"""
        SELECT c.id, c.title, c.client_did, c.provider_did, c.currency, w.what, w.seq, w.held, w.since,
               NULLIF(TRIM(c.counterparty_home_registry), '') IS NOT NULL AND NOT (w.ruled AND c.cross_root IS NULL) AS away,
               c.cross_root IS NOT NULL AND m.payout_transfer_id IS NULL AS record_ends,
               w.number, CASE w.what WHEN 'release' THEN m.amount WHEN 'accept' THEN c.total_amount WHEN 'change' THEN w.own
                    ELSE (SELECT COALESCE(SUM(o.amount), 0) FROM contract_milestones o WHERE o.contract_id = c.id
                            AND o.status NOT IN ('released', 'cancelled', 'releasing')) END AS amount
        FROM (SELECT r.contract_id AS id, 'release' AS what, r.seq, r.held, r.since, r.ruled, CAST(NULL AS INTEGER) AS number,
                     CAST(NULL AS NUMERIC) AS own FROM ({cs.RELEASING}) r
              UNION ALL
              SELECT e.id, 'end', NULL, e.held, e.ended_at, false, NULL, NULL FROM ({OWED}) e
              UNION ALL
              SELECT a.id, 'accept', NULL, EXISTS (SELECT 1 FROM contract_events h WHERE h.contract_id = a.id AND h.event_type = 'escrow_held'),
                     a.agreed_at, false, NULL, NULL FROM contracts a WHERE {cs.SETTING_ASIDE}
              UNION ALL
              SELECT k.contract_id, 'change', NULL, false, k.created_at, false, k.number, k.amount FROM contract_changes k
                WHERE k.state IN ('sent', 'returning')) w
        JOIN contracts c ON c.id = w.id
        LEFT JOIN contract_milestones m ON m.contract_id = w.id AND m.seq = w.seq
        WHERE w.held OR w.since < now() - make_interval(mins => :shown)
        ORDER BY w.since, w.id, w.seq
    """), {"stuck": cs.stuck_minutes(), "shown": SHOWN_AFTER_MINUTES})).mappings().all()
    # `record_ends`: a payment across a treaty that is not tied to its milestone is finished by the room's record, never by an administrator (Release.read)
    return [{**dict(r), "endings": ([PAID, NOT_PAID] if r["away"] else [PAID]) if r["what"] == "release" and r["held"] and not r["record_ends"] else []}
            for r in rows]
