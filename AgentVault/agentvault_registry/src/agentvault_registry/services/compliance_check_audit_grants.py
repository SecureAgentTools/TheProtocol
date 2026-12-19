"""V0679 79-CDA (order gwo_598b224768f2f3d748200fbd): the compliance check `audit_grants`, grants this registry issued to an auditor whose
home is a peer.

DESIGN_2026-11-28_COMPLIANCE_POLL.md section 4; Q5 (no publication), N1 (never in a peer summary's counts), Q7 (enforcing acts only on
this registry's own records). At issue, audit_grants._remote_grantee refuses a home that is not an ACTIVE peer or whose licence is refused;
at each read the presenting home is bound by its verified trust domain. After issue, nothing told the audited party that the grantee's
home had changed standing: the grant kept reading `live` in Settings, Audit access.

Where it runs: AUDIT_GRANTS_MODE on. Its mode is compliance_check_modes.audit_grants, off unless set.

PRIVATE: nothing about a grant leaves this registry. The check is `private`: the frame emits no event for its readings (an operator's events
land on its parent's EventStore) and sets no per-state gauge, and the operator's summary to its parent carries its mode and last cycle,
never counts (compliance_checks.NO_COUNTS). Its readings stay in this registry's own table, for its own admins.

What it reads, local only, per LIVE grant with a remote grantee (and each grant it read before, until it leaves):
  - the grant's home: the peer row its name names; when that row is not ACTIVE, the ONE ACTIVE frame row of the trust domain the grant
    recorded (code_passport.same_home's two keys: a frame renamed is the same home);
  - that row's status, trust domain, licence verdict, licence_checked_at and card_signature_verified.
  drift           the home is no ACTIVE peer (deactivated, or no row); its licence verdict is refused; or the row the grant names carries
                  another trust domain than the one the grant recorded (the name now points at another identity)
  unreadable      the home's licence verdict is `unverified` or stale (its clock older than ten licence cycles, never under five minutes,
                  as the licence check reads it), or the home's card signature is not verified here. It never acts. Where this registry
                  writes no peer verdict (an operator, or FEDERATION_LICENCE_MODE off) the licence is not read, and the reading says so.
  ok              the home stands
  not_applicable  the grant ended (revoked or expired), is not remote, or is gone
The act (enforcing only): one notice per transition to the audited side (audit_grants._audited_people: the developer of a developer grant,
the owners and admins of an organization grant, the platform admins of a frame grant; catalog audit.grantee_home_changed), and one when the
home stands again. NEVER a revocation: the grant is the audited party's decision, and ending it stays theirs
(POST /api/v1/audit-grants/{grant_id}/revoke). The notice is in English (the German text is in the translation backlog).
"""
from __future__ import annotations

import datetime as _dt
import logging
import os
from typing import Any, Dict, List, Optional, Tuple

from . import audit_grants as ag
from . import compliance_checks as cc
from . import federation_licence as fl

logger = logging.getLogger(__name__)

NAME = "audit_grants"
NOTICE_TYPE = "audit.grantee_home_changed"


def _aware(v: Optional[_dt.datetime]) -> Optional[_dt.datetime]:
    return None if v is None else (v if v.tzinfo else v.replace(tzinfo=_dt.timezone.utc))


def _reads_peer_verdicts() -> Tuple[bool, str]:
    """Whether this registry writes peer licence verdicts (a frame whose FEDERATION_LICENCE_MODE is not off)."""
    if (os.getenv("OPERATOR_DID") or "").strip():
        return False, "this operator writes no peer verdicts"
    if fl.licence_mode() == "off":
        return False, "FEDERATION_LICENCE_MODE is off: no licence verdict is written here"
    return True, ""


class AuditGrantsCheck(cc.Check):
    name = NAME
    private = True

    def runs_here(self) -> Tuple[bool, str]:
        if not ag.enabled():
            return False, "AUDIT_GRANTS_MODE is off: no audit grant is served here"
        return True, ""

    async def subjects(self, db: Any) -> List[cc.Subject]:
        from sqlalchemy import select
        from ..models import AuditGrant, ComplianceCheckReading
        now = ag._now()
        grants = (await db.execute(select(AuditGrant).where(AuditGrant.grantee_remote_registry.is_not(None),
                                                            AuditGrant.revoked_at.is_(None)))).scalars().all()
        ids = {g.id for g in grants if ag.live(g, now)}
        ids |= set((await db.execute(select(ComplianceCheckReading.subject_id).where(
            ComplianceCheckReading.check_name == NAME, ComplianceCheckReading.subject_kind == "grant",
            ComplianceCheckReading.state != "not_applicable"))).scalars().all())
        out = []
        for gid in sorted(ids):
            g = await db.get(AuditGrant, gid)
            out.append(cc.Subject("grant", gid, _label(g)))
        return out

    async def read(self, db: Any, subject: cc.Subject) -> cc.Reading:
        from sqlalchemy import func, select
        from ..models import AuditGrant, PeerRegistry
        g = await db.get(AuditGrant, subject.id)
        if g is None:
            return cc.Reading(NAME, subject, "not_applicable", {"why": "no longer a grant"})
        if not ag.live(g):
            return cc.Reading(NAME, subject, "not_applicable", {"why": f"the grant is {ag.state_of(g)}"})
        home = str(g.grantee_remote_registry or "").strip()
        if not home:
            return cc.Reading(NAME, subject, "not_applicable", {"why": "the grantee is on this registry"})
        recorded = fl.normalize_trust_domain(g.grantee_remote_trust_domain)
        saw: Dict[str, Any] = {"home": home, "recorded_trust_domain": recorded or None, "expires_at": _aware(g.expires_at).isoformat()}
        named = (await db.execute(select(PeerRegistry).where(func.lower(PeerRegistry.name) == home.lower())
                                  .order_by(PeerRegistry.id))).scalars().all()
        row = next((p for p in named if (p.status or "").upper() == "ACTIVE"), None)
        if row is None and recorded:
            frames = [p for p in (await db.execute(select(PeerRegistry).where(PeerRegistry.status == "ACTIVE"))).scalars().all()
                      if (p.peer_type or "").lower() in (("frame", fl.PARTNER) if getattr(g, "cross_root", None) else ("frame",))
                      and fl.normalize_trust_domain(p.trust_domain) == recorded]
            row = frames[0] if len(frames) == 1 else None
        if row is None:
            status = (named[0].status if named else None)
            return cc.Reading(NAME, subject, "drift", {**saw, "home_row": named[0].name if named else None,
                                                       "change": (f"its home is no longer an ACTIVE peer ({status})" if named
                                                                  else "its home is no peer row of this registry")})
        td = fl.normalize_trust_domain(row.trust_domain)
        saw.update({"home_row": row.name, "trust_domain": td or None, "licence_state": row.licence_state})
        if recorded and td and td != recorded:
            return cc.Reading(NAME, subject, "drift", {**saw, "change": f"the row named {home} now carries another trust domain ({td})"})
        # V0685 85-B1: an audit grant does not cross roots, so a home that is (now) a frame of a partner root no longer stands
        if (row.peer_type or "").lower() == fl.PARTNER or fl.is_partner_verdict(row.licence_state):
            from .treaty_acts import audit_lane_open
            if not (getattr(g, "cross_root", None) and audit_lane_open(row.peer_type, row.licence_state)):
                return cc.Reading(NAME, subject, "drift", {**saw, "change": (
                    "its home is a frame of a partner root, and this registry serves no audit reads of another network now: the grant is "
                    "paused and nothing was revoked" if getattr(g, "cross_root", None) else
                    "its home is a frame of a partner root: an audit grant does not cross roots")})
        reads, why_not = _reads_peer_verdicts()
        if reads:
            state = str(row.licence_state or "")
            if state in fl.REFUSED_STATES:
                return cc.Reading(NAME, subject, "drift", {**saw, "change": f"its home's federation licence is {state}",
                                                           "licence_reason": row.licence_reason})
            from .compliance_check_licence import stale_after_seconds
            checked = _aware(row.licence_checked_at)
            if checked is None:
                return cc.unreadable(NAME, subject, "the licence cycle", f"has not reached {row.name}", saw)
            if (ag._now() - checked).total_seconds() > stale_after_seconds():
                return cc.unreadable(NAME, subject, "the licence cycle", f"has not reached {row.name} since {checked.isoformat()}", saw)
            if state == "unverified":
                return cc.unreadable(NAME, subject, "the home's licence verdict",
                                     f"unverified ({(row.licence_reason or '').strip() or 'no reason given'})", saw)
        else:
            saw["licence"] = f"not read: {why_not}"
        if not bool(row.card_signature_verified):
            return cc.unreadable(NAME, subject, "the home's registry card", "its signature is not verified here", saw)
        return cc.Reading(NAME, subject, "ok", saw)

    async def act(self, db: Any, reading: cc.Reading, *, changed: bool) -> Optional[str]:
        if not changed:
            return None
        g = await _grant_of(db, reading.subject.id)
        if g is None:
            return None
        people = await ag._audited_people(db, g)
        what = str(reading.saw.get("change") or "its home changed standing")
        ag._notice(NOTICE_TYPE, people, title="An auditor's home has changed standing",
                   message=(f"The audit grant {g.id} lets an auditor on {g.grantee_remote_registry} read this account's records. {what[:200]}. "
                            "The grant is still live: ending it is your decision (Settings, Audit access)."))
        return "notice" if people else None

    async def cleared(self, db: Any, reading: cc.Reading, *, previous: Optional[str]) -> Optional[str]:
        if previous != "drift":
            return None
        g = await _grant_of(db, reading.subject.id)
        if g is None or not ag.live(g):
            return None
        people = await ag._audited_people(db, g)
        ag._notice(NOTICE_TYPE, people, title="An auditor's home stands again",
                   message=f"The home of the auditor that audit grant {g.id} names, {g.grantee_remote_registry}, is an ACTIVE peer in good standing again.")
        return "notice" if people else None


async def _grant_of(db: Any, gid: str) -> Any:
    from ..models import AuditGrant
    return await db.get(AuditGrant, gid)


def _label(g: Any) -> Optional[str]:
    if g is None:
        return None
    return f"{g.scope_kind} grant to an auditor on {g.grantee_remote_registry}"[:255]


cc.register(AuditGrantsCheck())
