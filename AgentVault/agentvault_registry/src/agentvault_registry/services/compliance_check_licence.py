"""V0679 79-CDL (order gwo_71c1e567900ffa6406cec2e2): the compliance check `licence`, the federation network licence.

DESIGN_2026-11-28_COMPLIANCE_POLL.md section 2, refined by DESIGN_2026-11-28_COMPLIANCE_POLL_V2.md sections 2.2 and 2.3; notify only (Q2).

It reads local records only and dials nothing: the licence cycle (background_tasks/federation_sync.licence_cycle, through
services/federation_licence) already reads the peers over the federation lane and writes the verdicts the crossing gate uses, so a second
reader could only disagree with the gate.

On a frame (FEDERATION_LICENCE_MODE not off):
  - this frame's own network licence: the `held` certificate, its verdict (state, reason), `exp` and the cycle's clock (`checked_at`);
  - every ACTIVE peer: the four licence columns the cycle writes (licence_state, licence_reason, licence_hash, licence_checked_at) and the
    `exp` of the certificate on the peer's cached card (parsed, never verified: the verdict did that).
On an operator (OPERATOR_DID set; it holds no peer verdicts): only what the licence cycle installed from its parent: the frame's network
licence it rides (`held`, the frame's verdict) and its own operator licence (`held_operator`).

The states:
  drift           a refused verdict (federation_licence.REFUSED_STATES), named with its reason verbatim; the row keeps what it read before
  soon            a passing licence whose `exp` is inside the warning window (COMPLIANCE_LICENCE_WARN_DAYS, 30 days unless set)
  unreadable      the cycle's clock is null or older than ten licence cycles (never under five minutes), or the verdict is `unverified`
                  (the verdict itself could not decide; its reason verbatim); it never acts
  not_applicable  a peer in this frame's own trust domain (not a crossing), or a peer with no trust domain (the cycle does not read it)
  ok              a passing verdict, read recently
A changed licence hash with a passing verdict is not drift: the reading says it once (`renewed_from`).

The act (enforcing only, never on the peer: the crossing gate under FEDERATION_LICENCE_MODE=enforce already refuses a refused licence):
one notice to the frame's admins on the change to drift (catalog compliance.licence_changed), and one when the verdict passes again.
"""
from __future__ import annotations

import datetime as _dt
import logging
import os
from typing import Any, Dict, List, Optional, Tuple

from . import compliance_checks as cc
from . import federation_licence as fl

logger = logging.getLogger(__name__)

NAME = "licence"
STALE_CYCLES = 10               # the cycle's clock older than this many licence cycles is a clock that stopped
STALE_FLOOR_SECONDS = 300       # and never under five minutes (a 30 s cycle: ten cycles are five minutes)
WARN_DAYS_DEFAULT = 30
NOTICE_TYPE = "compliance.licence_changed"
HELD_ROLES = {"network": "held", "operator": "held_operator"}


def _is_operator() -> bool:
    return bool((os.getenv("OPERATOR_DID") or "").strip())   # as federation_sync.licence_cycle reads it


def warn_days() -> int:
    try:
        return max(1, int((os.getenv("COMPLIANCE_LICENCE_WARN_DAYS") or WARN_DAYS_DEFAULT)))
    except ValueError:
        return WARN_DAYS_DEFAULT


def cycle_seconds() -> int:
    """One licence cycle: the federation sync's interval (the licence cycle runs once per sync cycle)."""
    try:
        from ..background_tasks.federation_sync import get_sync_interval
        return max(1, int(get_sync_interval()))
    except Exception:  # noqa: BLE001
        try:
            from ..config import settings
            return max(1, int(getattr(settings, "FEDERATION_SYNC_INTERVAL_SECONDS", 600) or 600))
        except Exception:  # noqa: BLE001
            return 600


def stale_after_seconds() -> int:
    return max(STALE_FLOOR_SECONDS, STALE_CYCLES * cycle_seconds())


def _aware(v: Optional[_dt.datetime]) -> Optional[_dt.datetime]:
    if v is None:
        return None
    return v if v.tzinfo else v.replace(tzinfo=_dt.timezone.utc)


def _iso(v: Optional[_dt.datetime]) -> Optional[str]:
    v = _aware(v)
    return v.isoformat() if v else None


def _exp_dt(exp: Optional[int]) -> Optional[_dt.datetime]:
    return _dt.datetime.fromtimestamp(int(exp), _dt.timezone.utc) if exp else None


def card_cert_exp(card: Any) -> Tuple[Optional[_dt.datetime], Optional[str]]:
    """The `exp` of the certificate on a peer's cached card (parse only), and the card's certificate hash."""
    lic = ((card.get("federation") or {}).get("licence") or {}) if isinstance(card, dict) else {}
    jws = lic.get("certificate") if isinstance(lic, dict) else None
    if not jws:
        return None, None
    try:
        cert = fl.load_cert(str(jws))
    except ValueError:
        return None, None
    return _exp_dt(cert.exp), cert.hash


class LicenceCheck(cc.Check):
    name = NAME

    def runs_here(self) -> Tuple[bool, str]:
        if _is_operator():
            return True, ""
        if fl.licence_mode() == "off":
            return False, "FEDERATION_LICENCE_MODE is off: the licence cycle writes no verdict here"
        return True, ""

    async def subjects(self, db: Any) -> List[cc.Subject]:
        if _is_operator():
            return [cc.Subject("held", "network", "the frame's network licence this operator rides"),
                    cc.Subject("held", "operator", "this operator's own licence")]
        from sqlalchemy import select
        from ..models import PeerRegistry
        peers = (await db.execute(select(PeerRegistry).where(PeerRegistry.status == "ACTIVE").order_by(PeerRegistry.id))).scalars().all()
        return [cc.Subject("held", "network", "this frame's network licence")] + [cc.Subject("peer", str(p.id), p.name) for p in peers]

    async def read(self, db: Any, subject: cc.Subject) -> cc.Reading:
        now = cc._now()
        if subject.kind == "held":
            reading = await self._read_held(db, subject, now)
        else:
            reading = await self._read_peer(db, subject, now)
        return await self._renewal(db, reading)

    # -- this registry's own licences -----------------------------------------------------------------------------------------------
    async def _read_held(self, db: Any, subject: cc.Subject, now: _dt.datetime) -> cc.Reading:
        role = HELD_ROLES.get(subject.id)
        if role is None:
            return cc.Reading(NAME, subject, "not_applicable", {"why": "not a licence this registry holds"})
        rows = [r for r in await fl.get_certs(db, role) if r.state != "replaced"]   # a refused verdict (revoked) stays this row
        operator = _is_operator()
        source = "the licence cycle's install" if operator else "the licence cycle"
        if not rows:
            if operator:
                return cc.unreadable(NAME, subject, source, f"has installed no {role} certificate here")
            return cc.Reading(NAME, subject, "drift", {"state": "unlicensed", "reason": "holds no network licence", "role": role})
        row = rows[0]
        saw = {"state": row.state, "reason": row.state_reason, "hash": fl.short_hash(row.hash), "role": role,
               "expires_at": _iso(row.expires_at), "checked_at": _iso(row.checked_at)}
        if not operator:
            summary = await fl.read_summary()
            saw["cycle_summary"] = summary.get("at") if summary.get("available", True) else "none in the last two hours"
        return self._judge(subject, row.state, row.state_reason, _aware(row.checked_at), _aware(row.expires_at), now, saw, source,
                           what=("has not installed a licence" if operator else "has not checked this frame's licence"))

    # -- the peers' verdicts (frames only) ------------------------------------------------------------------------------------------
    async def _read_peer(self, db: Any, subject: cc.Subject, now: _dt.datetime) -> cc.Reading:
        from ..models import PeerRegistry
        p = await db.get(PeerRegistry, int(subject.id))
        if p is None or (p.status or "") != "ACTIVE":
            return cc.Reading(NAME, subject, "not_applicable", {"why": "no longer an ACTIVE peer"})
        td = fl.normalize_trust_domain(getattr(p, "trust_domain", ""))
        if not td:
            return cc.Reading(NAME, subject, "not_applicable", {"why": "no trust domain: the licence cycle does not read it"})
        state = p.licence_state
        if state == "same-domain":
            return cc.Reading(NAME, subject, "not_applicable", {"state": state, "why": "this frame's own trust domain: not a crossing"})
        exp, _card_hash = card_cert_exp(getattr(p, "cached_registry_card", None))
        saw = {"state": state, "reason": p.licence_reason, "hash": fl.short_hash(p.licence_hash), "trust_domain": td,
               "expires_at": _iso(exp), "checked_at": _iso(p.licence_checked_at)}
        return self._judge(subject, state, p.licence_reason, _aware(p.licence_checked_at), exp, now, saw, "the licence cycle",
                           what=f"has not reached {p.name}")

    # -- the one rule for a verdict ---------------------------------------------------------------------------------------------------
    def _judge(self, subject: cc.Subject, state: Optional[str], reason: Optional[str], checked_at: Optional[_dt.datetime],
               exp: Optional[_dt.datetime], now: _dt.datetime, saw: Dict[str, Any], source: str, *, what: str) -> cc.Reading:
        if checked_at is None:
            return cc.unreadable(NAME, subject, source, what, saw)
        if (now - checked_at).total_seconds() > stale_after_seconds():
            return cc.unreadable(NAME, subject, source, f"{what} since {checked_at.isoformat()}", saw)
        if state == "unverified":
            return cc.unreadable(NAME, subject, "the licence verdict", f"unverified ({(reason or '').strip() or 'no reason given'})", saw)
        if state == fl.PARTNER:
            # V0685 85-B1: a frame of a partner root, admitted by the treaty: neither a member nor refused. What the reading
            # saw keeps the state `partner`; its own licence's expiry still warns
            saw = {**saw, "treaty": "a frame of a partner root: neither a member of this network nor refused"}
            if exp is not None and exp - now <= _dt.timedelta(days=warn_days()):
                return cc.Reading(NAME, subject, "soon", {**saw, "warn_days": warn_days()})
            return cc.Reading(NAME, subject, "ok", saw)
        if state == fl.DRAINING:
            # V0685 85-B3: a frame of a partner root whose treaty with this frame drains: it ends on its own (severed once
            # no parked swap names it, or at the treaty's sunset), so the reading says it ends soon
            return cc.Reading(NAME, subject, "soon", {**saw, "treaty": "a frame of a partner root whose treaty with this "
                                                                        "frame drains: no new swap starts either way"})
        if state in fl.REFUSED_STATES:
            return cc.Reading(NAME, subject, "drift", saw)
        if state in fl.PASSING_STATES:
            if exp is not None and exp - now <= _dt.timedelta(days=warn_days()):
                return cc.Reading(NAME, subject, "soon", {**saw, "warn_days": warn_days()})
            return cc.Reading(NAME, subject, "ok", saw)
        return cc.unreadable(NAME, subject, "the licence verdict", f"a state this check does not know ({str(state)[:40]})", saw)

    async def _renewal(self, db: Any, reading: cc.Reading) -> cc.Reading:
        """A passing licence whose hash changed since the last reading: said once, never drift."""
        if reading.state not in ("ok", "soon") or not reading.saw.get("hash"):
            return reading
        from sqlalchemy import select
        from ..models import ComplianceCheckReading
        s = reading.subject
        before = (await db.execute(select(ComplianceCheckReading.saw).where(
            ComplianceCheckReading.check_name == NAME, ComplianceCheckReading.subject_kind == s.kind,
            ComplianceCheckReading.subject_id == s.id))).scalar_one_or_none()
        old = (before or {}).get("hash") if isinstance(before, dict) else None
        if old and old != reading.saw["hash"]:
            reading.saw["renewed_from"] = old
        return reading

    # -- the act: a notice, never an act on the peer -----------------------------------------------------------------------------------
    async def act(self, db: Any, reading: cc.Reading, *, changed: bool) -> Optional[str]:
        if not changed:
            return None
        who = reading.subject.name or reading.subject.id
        state = reading.saw.get("state") or "refused"
        why = str(reading.saw.get("reason") or "")[:240]
        return _notice(f"A federation licence is refused: {str(who)[:80]}",
                       f"{str(who)[:80]}'s licence verdict is {state}" + (f" ({why})" if why else "") +
                       ". The crossing gate refuses it while FEDERATION_LICENCE_MODE is enforce; nothing else was done.")

    async def cleared(self, db: Any, reading: cc.Reading, *, previous: Optional[str]) -> Optional[str]:
        if previous != "drift":
            return None
        who = reading.subject.name or reading.subject.id
        return _notice(f"A federation licence passes again: {str(who)[:80]}",
                       f"{str(who)[:80]}'s licence verdict is {reading.saw.get('state') or 'passing'} again.")


def _notice(title: str, message: str) -> Optional[str]:
    try:
        from ..background_tasks import push_notify
        push_notify.spawn_notice(push_notify.notify_audience(NOTICE_TYPE, title=title, message=message, tags="warning",
                                                             click="/ui#/admin/compliance"))
        return "notice"
    except Exception:  # noqa: BLE001
        logger.debug("[ComplianceChecks] licence: the notice was not sent", exc_info=True)
        return None


cc.register(LicenceCheck())
