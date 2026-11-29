"""V0679 79-CDP (order gwo_591c05db22d938c43bca16d3): the compliance check `residency`, data residency packs against the peers' regions.

DESIGN_2026-11-28_COMPLIANCE_POLL.md section 5; it runs on operators too (Q4); enforcing acts only on this registry's own records (Q7).

The gap: every rail asks the residency gate (pack_rules.residency_gate) at its act, with the far registry's signed region. A PEER's declared
region can change (a move, a re-signed card), or its card can stop verifying or stop covering operator.region; then the cards already served
to it in full under the earlier region stay there until each card changes, because the gate applies only to new serves.

Where it runs: COMPLIANCE_PACKS_MODE shadow or enforce; with no organization keeping a data_residency entry it reads nothing (a peer it read
before reads not_applicable once, and leaves). Its mode is compliance_check_modes.residency, off unless set.

What it reads, local only, per ACTIVE peer (and each peer it read before, until it leaves): the peer's region as the gate reads it
(pack_rules.region_reading: a region, or which kind of "no region" it is), its card's clock (card_last_pulled_at), and each organization's
residency entries (pack_rules.residency_decision on the previous and the present region). The previous region is the last reading's `saw`.
  drift           V0679 79-CDP2, the LEVEL: an organization whose ENFORCED residency rule refuses the peer now has a card the peer holds in
                  full at the card's current version (74-X25's served log, org_card_exports: the card's latest row for that peer is `served`
                  and its card_version is the card's updated_at), a copy its next pull would not replace. It stands every cycle until the act
                  (or another touch) moves the version, so a later switch to enforcing acts on it, as 79-CDW acts on a standing withdrawal.
                  The reading names the organizations and their full copies, and the old reading when it changed this cycle.
                  Two limits, by construction: the log is written only while the rule is enforced (under the frame's enforce), so a card
                  served before that has no row (74-RT's touch when an enforced rule starts to apply makes its next serve logged); and
                  shadow entries keep the CHANGE reading below, since nothing is logged or enforced for them.
  ok              no full copy held; unchanged; or a change that widens, or that only shadow entries refuse (with their would-touch count),
                  said once
  unreadable      the peer row is not ACTIVE, or its card was not pulled in the last two federation-sync cycles (never under ten minutes):
                  its present region is not known. It never acts. (An unverified or unsigned card is NOT unreadable: the gate reads it as
                  "no region", so it is a reading of the state the gate acts on.)
  not_applicable  no organization here keeps a residency rule; the peer row is gone; or the row is this registry itself
The act (enforcing only, never on the peer): each affected organization's native cards are touched (org_mark.touch_org_cards_no_commit,
the act 74-RT makes when a pack tightens), so the peer's next pull carries the withheld form. No reversal is needed: a touch moves only
updated_at and the feed decides each card again.
"""
from __future__ import annotations

import datetime as _dt
import logging
from typing import Any, Dict, List, Optional, Tuple

from . import compliance_checks as cc
from . import pack_rules as pr

logger = logging.getLogger(__name__)

NAME = "residency"
CARD_STALE_CYCLES = 2
CARD_STALE_FLOOR_SECONDS = 600


def _iso(v: Optional[_dt.datetime]) -> Optional[str]:
    if v is None:
        return None
    return (v if v.tzinfo else v.replace(tzinfo=_dt.timezone.utc)).isoformat()


def card_stale_after_seconds() -> int:
    from .compliance_check_licence import cycle_seconds
    return max(CARD_STALE_FLOOR_SECONDS, CARD_STALE_CYCLES * cycle_seconds())


class ResidencyCheck(cc.Check):
    name = NAME

    def __init__(self) -> None:
        self._orgs: Optional[List[Dict[str, Any]]] = None

    def runs_here(self) -> Tuple[bool, str]:
        if not pr.active():
            return False, "COMPLIANCE_PACKS_MODE is off: no residency rule acts here"
        return True, ""

    async def _residency_orgs(self, db: Any) -> List[Dict[str, Any]]:
        from sqlalchemy import text
        rows = (await db.execute(text("SELECT id, name, settings, owner_id FROM organizations ORDER BY id"))).all()
        out = []
        for row in rows:
            org = pr._org(row)
            if org and pr.rule_entries(org["settings"], pr.RESIDENCY_RULE):
                out.append(org)
        return out

    async def subjects(self, db: Any) -> List[cc.Subject]:
        from sqlalchemy import select
        from ..models import ComplianceCheckReading, PeerRegistry
        self._orgs = await self._residency_orgs(db)       # once per cycle: a failure here is the check's own error, and the next check runs
        followed = set((await db.execute(select(ComplianceCheckReading.subject_id).where(
            ComplianceCheckReading.check_name == NAME, ComplianceCheckReading.subject_kind == "peer",
            ComplianceCheckReading.state != "not_applicable"))).scalars().all())
        ids = set(followed)
        if self._orgs:
            ids |= {str(i) for i in (await db.execute(select(PeerRegistry.id).where(PeerRegistry.status == "ACTIVE"))).scalars().all()}
        out = []
        for i in sorted(ids, key=lambda x: int(x) if x.isdigit() else 0):
            p = await db.get(PeerRegistry, int(i)) if i.isdigit() else None
            out.append(cc.Subject("peer", i, getattr(p, "name", None)))
        return out

    async def read(self, db: Any, subject: cc.Subject) -> cc.Reading:
        from ..models import ComplianceCheckReading, PeerRegistry
        from sqlalchemy import select
        from . import chat_federation as fed
        if not self._orgs:
            return cc.Reading(NAME, subject, "not_applicable", {"why": "no organization here keeps a residency rule"})
        p = await db.get(PeerRegistry, int(subject.id)) if subject.id.isdigit() else None
        if p is None:
            return cc.Reading(NAME, subject, "not_applicable", {"why": "no longer a peer row"})
        if p.base_url and fed.origin(fed.public_form(str(p.base_url))) == fed.origin(fed.public_form(fed.self_base_url())):
            return cc.Reading(NAME, subject, "not_applicable", {"why": "this registry itself: its data stays here"})
        if (p.status or "").upper() != "ACTIVE":
            return cc.unreadable(NAME, subject, "the peer row", f"not ACTIVE ({p.status or 'no status'})")
        pulled = p.card_last_pulled_at
        if pulled is not None and pulled.tzinfo is None:
            pulled = pulled.replace(tzinfo=_dt.timezone.utc)
        if pulled is None:
            return cc.unreadable(NAME, subject, "the peer's registry card", "never pulled")
        if (cc._now() - pulled).total_seconds() > card_stale_after_seconds():
            return cc.unreadable(NAME, subject, "the peer's registry card", f"last pulled {pulled.isoformat()}")
        region, why = await pr.region_reading(db, p.base_url)
        before = (await db.execute(select(ComplianceCheckReading.saw).where(
            ComplianceCheckReading.check_name == NAME, ComplianceCheckReading.subject_kind == "peer",
            ComplianceCheckReading.subject_id == subject.id))).scalar_one_or_none()
        prev_known = isinstance(before, dict) and "region_reading" in before
        prev_region = before.get("region") if prev_known else None
        prev_why = before.get("region_reading") if prev_known else None
        saw: Dict[str, Any] = {"region": region, "region_reading": why, "card_pulled_at": pulled.isoformat()}
        refused_now = []
        for o in self._orgs:
            d = pr.residency_decision(o["settings"], region)
            if d is not None and d.outcome == "refused":
                refused_now.append((o, d))
        saw["refused_by"] = [o["name"] for o, _ in refused_now]
        # V0679 79-CDP2: the LEVEL, read from the served log. A drift stands as long as the peer holds a full copy its next pull would not
        # replace, so a later switch to enforcing acts on it (as 79-CDW acts on a standing withdrawal).
        held = []
        for o, d in refused_now:
            n = await full_copies_held(db, o["id"], p.name)
            if n:
                held.append((o, d, n))
        if held:
            saw["organizations"] = [{"id": o["id"], "name": o["name"], "pack": d.pack, "regions": d.regions, "full_copies": n} for o, d, n in held]
            saw["full_copies"] = sum(n for _, _, n in held)
            saw["act"] = "enforcing touches these organizations' cards, so the peer's next pull carries the withheld form"
            if prev_known and (prev_region, prev_why) != (region, why):
                saw.update({"previous_region": prev_region, "previous_region_reading": prev_why})
            return cc.Reading(NAME, subject, "drift", saw)
        if not prev_known or (prev_region, prev_why) == (region, why):
            return cc.Reading(NAME, subject, "ok", saw)
        saw.update({"previous_region": prev_region, "previous_region_reading": prev_why})
        shadow = []
        for o in self._orgs:          # shadow entries keep the change reading: nothing is logged or enforced under the frame's shadow
            b = pr.residency_decision(o["settings"], prev_region)
            a = pr.residency_decision(o["settings"], region)
            if a is not None and a.outcome == "would_refuse" and b is None:
                shadow.append((o, a))
        if shadow:
            saw["shadow_organizations"] = [o["name"] for o, _ in shadow]
            saw["would_touch"] = await _native_cards(db, [o["id"] for o, _ in shadow])
        saw["changed"] = "widened or unchanged in what it allows" if not shadow else "refused only by shadow entries"
        return cc.Reading(NAME, subject, "ok", saw)

    async def act(self, db: Any, reading: cc.Reading, *, changed: bool) -> Optional[str]:
        """Touch each affected organization's native cards (on this registry only). V0679 79-CDP2: a drift stands while the peer holds a
        full copy at the card's current version, so a switch to enforcing acts on a drift dry_run recorded; the touch moves the version,
        and the next cycle reads ok before the peer even pulls."""
        from . import org_mark
        n = 0
        for o in reading.saw.get("organizations") or []:
            n += await org_mark.touch_org_cards_no_commit(db, str(o.get("id")))
        logger.warning("[ComplianceChecks] %s: peer %s's region reading tightened %d organization(s): %d card(s) touched", NAME,
                       reading.subject.name or reading.subject.id, len(reading.saw.get("organizations") or []), n)
        return "touched_cards"


async def full_copies_held(db: Any, org_id: str, peer_name: Optional[str]) -> int:
    """V0679 79-CDP2: how many of the organization's active native cards the peer holds in FULL at the card's current version, by 74-X25's
    served log (org_card_exports): the card's latest row for that peer is `served` and its card_version is the card's present updated_at.
    A card touched since moved its version (the peer's next pull carries the withheld form); a latest row that is a tombstone is no full
    copy. The log names the peer by its row's name (peer_name), the name its presented identity resolved to.
    The log is written only while the organization's rule is enforced (under the frame's enforce): a card served before that has no row,
    and 74-RT's touch when an enforced rule starts to apply makes its next serve logged."""
    from sqlalchemy import text
    if not peer_name:
        return 0
    last = (await db.execute(text(
        "SELECT DISTINCT ON (card_id) card_id, outcome, card_version FROM org_card_exports WHERE org_id = :o AND peer_name = :p "
        "ORDER BY card_id, at DESC, id DESC"), {"o": str(org_id), "p": str(peer_name)})).all()
    served = {str(r[0]): str(r[2]) for r in last if r[1] == "served"}
    if not served:
        return 0
    from .org_mark import _NATIVE
    cards = (await db.execute(text(
        "SELECT CAST(id AS TEXT), updated_at FROM agent_cards WHERE CAST(id AS TEXT) = ANY(:ids) AND is_active = TRUE AND " + _NATIVE),
        {"ids": list(served)})).all()
    return sum(1 for cid, upd in cards if upd is not None and upd.isoformat() == served.get(str(cid)))


async def _native_cards(db: Any, org_ids: List[str]) -> int:
    """How many active native cards these organizations' agents have: what a peer may hold in full."""
    from sqlalchemy import text
    from .org_mark import _NATIVE
    if not org_ids:
        return 0
    return int((await db.execute(text(
        "SELECT count(*) FROM agent_cards WHERE is_active = TRUE AND " + _NATIVE + " "
        "AND agent_did IN (SELECT did FROM agents WHERE organization_id = ANY(:o))"), {"o": [str(x) for x in org_ids]})).scalar() or 0)


cc.register(ResidencyCheck())
