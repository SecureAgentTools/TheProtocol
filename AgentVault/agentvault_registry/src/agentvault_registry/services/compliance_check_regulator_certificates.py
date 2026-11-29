"""V0679 79-CDC (order gwo_011b3d2ea096aee953738807): the compliance check `regulator_certificates`, on a regulator frame: the certificates
it issued, against what each subject's card carries.

DESIGN_2026-11-28_COMPLIANCE_POLL.md section 3.2 (unchanged in V2). A regulator delivers a certificate over the federation lane and pushes its
withdrawal list to the subject (services/regulatory_certificates.deliver, .withdraw). The delivery records its own outcome (delivered_at,
delivery_error), but nothing read back whether the subject carries what the regulator decided: a delivery or a push that failed left the
subject's card saying otherwise.

Where it runs: REGULATOR_ROLE_ENABLED, and a held frame licence carrying the regulator role (with none it reads nothing: it certifies
nothing). Its mode is compliance_check_modes.regulator_certificates, off unless set.

What it reads, local only, per certificate this registry issued that has not expired (and each it read before, until it leaves):
  - the certificate's own record: delivered_at, delivery_error, withdrawn_at;
  - the subject's ONE peer row (regulatory_certificates._subject_peer, the delivery's own rule), its card's signature verdict and its pull
    clock (card_last_pulled_at), and the certificates the card carries (compliance.regulatory_certificates, at most MAX_ON_CARD).
  drift           a live certificate its subject's card does not carry, read from a card pulled more than one federation-sync cycle after
                  the issue (the reading says the delivery's own recorded outcome); or a withdrawn certificate the card still carries,
                  from a card pulled more than one cycle after the withdrawal
  ok              the card carries what the regulator decided; or the card was pulled too soon after the issue or the withdrawal to say
  unreadable      the subject is not one ACTIVE peer row here; its card's signature is not verified here; its card was not pulled in two
                  sync cycles (never under ten minutes); or the card carries its MAX_ON_CARD certificates and not this one (it may be held
                  beyond them). It never acts.
  not_applicable  expired, or no longer a certificate of this registry
The act (enforcing only, the regulator's own recorded decision repeated, nothing added): a live certificate missing is delivered again
(the rail behind POST /api/v1/admin/regulator/certificates/{hash}/deliver); a withdrawal not taken pushes the signed list again (the push
`withdraw` makes). Each act is counted. Withdrawing stays the official's act.
"""
from __future__ import annotations

import datetime as _dt
import logging
from typing import Any, Dict, List, Optional, Set, Tuple

from . import compliance_checks as cc
from . import regulatory_certificates as rc

logger = logging.getLogger(__name__)

NAME = "regulator_certificates"


def _aware(v: Optional[_dt.datetime]) -> Optional[_dt.datetime]:
    return None if v is None else (v if v.tzinfo else v.replace(tzinfo=_dt.timezone.utc))


def _iso(v: Optional[_dt.datetime]) -> Optional[str]:
    v = _aware(v)
    return v.isoformat() if v else None


def carried(card: Any) -> Tuple[Set[str], int]:
    """The hashes of the certificates a card carries (compliance.regulatory_certificates, whole JWS), and how many it lists."""
    from . import federation_licence as fl
    lst = ((card.get("compliance") or {}).get("regulatory_certificates") or []) if isinstance(card, dict) else []
    out = {fl.licence_hash(j) for j in lst if isinstance(j, str) and j}
    return out, len(lst) if isinstance(lst, list) else 0


class RegulatorCertificatesCheck(cc.Check):
    name = NAME

    def runs_here(self) -> Tuple[bool, str]:
        from . import regulator_role
        if not regulator_role.enabled():
            return False, "REGULATOR_ROLE_ENABLED is off: this registry issues no regulatory certificate"
        return True, ""

    async def subjects(self, db: Any) -> List[cc.Subject]:
        from sqlalchemy import select
        from ..models import ComplianceCheckReading, IssuedCertificate
        try:
            await rc._own_role(db)
        except rc.CertRefusal:
            return []                                           # no regulator role held: it certifies nothing
        now = rc._now()
        rows = (await db.execute(select(IssuedCertificate))).scalars().all()
        ids = {r.hash for r in rows if rc._aware(r.expires_at) > now}
        ids |= set((await db.execute(select(ComplianceCheckReading.subject_id).where(
            ComplianceCheckReading.check_name == NAME, ComplianceCheckReading.subject_kind == "certificate",
            ComplianceCheckReading.state != "not_applicable"))).scalars().all())
        by_hash = {r.hash: r for r in rows}
        return [cc.Subject("certificate", h, _label(by_hash.get(h))) for h in sorted(ids)]

    async def read(self, db: Any, subject: cc.Subject) -> cc.Reading:
        from ..models import IssuedCertificate
        from .compliance_check_licence import cycle_seconds
        from .compliance_check_residency import card_stale_after_seconds
        c = await db.get(IssuedCertificate, subject.id)
        if c is None:
            return cc.Reading(NAME, subject, "not_applicable", {"why": "no longer a certificate of this registry"})
        now = rc._now()
        if rc._aware(c.expires_at) <= now:
            return cc.Reading(NAME, subject, "not_applicable", {"why": "expired", "expires_at": _iso(c.expires_at)})
        saw: Dict[str, Any] = {"subject": c.subject_name or c.subject_trust_domain, "subject_trust_domain": c.subject_trust_domain,
                               "issued_at": _iso(c.issued_at), "delivered_at": _iso(c.delivered_at), "delivery_error": c.delivery_error,
                               "withdrawn_at": _iso(c.withdrawn_at)}
        try:
            peer = await rc._subject_peer(db, c.subject_trust_domain, c.subject_name)
        except rc.CertRefusal as r:
            return cc.unreadable(NAME, subject, "the subject's peer row", r.sentence, saw)
        if peer is None:
            return cc.unreadable(NAME, subject, "the subject's peer row", f"no ACTIVE peer row here is the certified frame {c.subject_trust_domain}", saw)
        saw["subject_row"] = peer.name
        if not bool(peer.card_signature_verified):
            return cc.unreadable(NAME, subject, "the subject's registry card", "its signature is not verified here", saw)
        pulled = _aware(peer.card_last_pulled_at)
        if pulled is None:
            return cc.unreadable(NAME, subject, "the subject's registry card", "never pulled", saw)
        if (now - pulled).total_seconds() > card_stale_after_seconds():
            return cc.unreadable(NAME, subject, "the subject's registry card", f"last pulled {pulled.isoformat()}", saw)
        saw["card_pulled_at"] = pulled.isoformat()
        hashes, listed = carried(peer.cached_registry_card)
        on_card = c.hash in hashes
        saw["on_card"] = on_card
        cycle = _dt.timedelta(seconds=cycle_seconds())
        if c.withdrawn_at is None:
            if on_card:
                return cc.Reading(NAME, subject, "ok", saw)
            if listed >= rc.MAX_ON_CARD:
                return cc.unreadable(NAME, subject, "the subject's registry card",
                                     f"it carries its first {rc.MAX_ON_CARD} certificates and not this one (it may be held beyond them)", saw)
            if pulled - rc._aware(c.issued_at) <= cycle:
                return cc.Reading(NAME, subject, "ok", {**saw, "pending": "the card was pulled within a sync cycle of the issue"})
            return cc.Reading(NAME, subject, "drift", {**saw, "change": "live here and not on its subject's card",
                                                       "act": "enforcing delivers it again"})
        if not on_card:
            return cc.Reading(NAME, subject, "ok", saw)
        if pulled - rc._aware(c.withdrawn_at) <= cycle:
            return cc.Reading(NAME, subject, "ok", {**saw, "pending": "the card was pulled within a sync cycle of the withdrawal"})
        return cc.Reading(NAME, subject, "drift", {**saw, "change": "withdrawn here and still on its subject's card",
                                                   "act": "enforcing pushes the signed withdrawal list again"})

    async def act(self, db: Any, reading: cc.Reading, *, changed: bool) -> Optional[str]:
        """The regulator's own recorded decision, repeated: deliver again, or push the withdrawal list again. Every drift cycle, until it lands."""
        from ..models import IssuedCertificate
        c = await db.get(IssuedCertificate, reading.subject.id)
        if c is None:
            return None
        if c.withdrawn_at is None:
            held, _role = await rc._own_role(db)
            await rc.deliver(db, c, held.jws)
            logger.warning("[ComplianceChecks] %s: certificate %s delivered again to %s (%s)", NAME, c.hash[:16], c.subject_trust_domain,
                           "delivered" if c.delivered_at and not c.delivery_error else c.delivery_error)
            return "delivered_again"
        peer = await rc._subject_peer(db, c.subject_trust_domain, c.subject_name)
        if peer is None:
            return None
        status, out = await rc.send(db, peer.name, rc.WITHDRAWALS_PATH, {"list": await rc.withdrawal_list(db)})
        logger.warning("[ComplianceChecks] %s: withdrawal list pushed again to %s for %s: %s %s", NAME, peer.name, c.hash[:16], status,
                       (out or {}).get("code") if isinstance(out, dict) else "")
        return "pushed_list_again"


def _label(c: Any) -> Optional[str]:
    if c is None:
        return None
    p = getattr(c, "payload", None) or {}
    what = " ".join(x for x in (str(p.get("domain") or ""), str(p.get("jurisdiction") or "")) if x)
    return (f"to {c.subject_name or c.subject_trust_domain}" + (f": {what}" if what else ""))[:255]


cc.register(RegulatorCertificatesCheck())
