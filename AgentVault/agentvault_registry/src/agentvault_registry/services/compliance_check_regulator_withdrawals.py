"""V0679 79-CDW (order gwo_70d9604ad0ab106b2d59c848): the compliance check `regulator_withdrawals`, on a certified frame, every 30 minutes.

DESIGN_2026-11-28_COMPLIANCE_POLL.md section 3.3; Q6 (every 30 minutes). A regulator withdraws a certificate on its signed list and PUSHES
the list to the certified frame (services/regulatory_certificates.withdraw). Nothing pulled it, so a push that failed left a withdrawn
certificate live here, covering REGAUTH acts under REGULATORY_CERTIFICATES_MODE=enforce (regulatory_auth.certificate_cover).

Where it runs: REGULATORY_CERTIFICATES_MODE shadow or enforce (a registry that accepts certificates); with no certificate held it reads
nothing. Its mode is compliance_check_modes.regulator_withdrawals, off unless set.

What it reads, per certificate held live here (and each certificate whose last reading was not `not_applicable`, so a reading follows the
certificate until it leaves): its regulator's signed withdrawal list, pulled ONCE per cycle per regulator over the federation lane
(GET /api/v1/federation/regulatory-certificates/withdrawals, the push's path, with this registry's federation identity) and verified exactly
as a push is (regulatory_certificates.verify_withdrawal_list).
  drift           live here, and the verified list names it withdrawn: the push did not land
  ok              live here, and the verified list does not name it
  unreadable      its regulator is not an ACTIVE peer row of this registry; the list did not answer (the status, or "did not answer");
                  the list answered something that is not a list; or the list does not verify (a refusal of the list, said as such and
                  NEVER read as "nothing withdrawn"). It never acts.
  not_applicable  withdrawn here already, expired, or no longer held: it leaves the check
The act (enforcing only): the certificate is marked withdrawn on this registry's own record exactly as a push marks it (withdrawn_at, and
withdrawn_reason "on the regulator's withdrawal list, read by the compliance poll"), so it leaves REGAUTH's cover and the card on the next
build. No reversal on this side: a withdrawal is the regulator's act, recorded here late.
"""
from __future__ import annotations

import datetime as _dt
import logging
from typing import Any, Dict, List, Optional, Tuple

from . import compliance_checks as cc
from . import regulatory_certificates as rc

logger = logging.getLogger(__name__)

NAME = "regulator_withdrawals"
INTERVAL_SECONDS = 30 * 60
REASON = "on the regulator's withdrawal list, read by the compliance poll"
SOURCE = "the regulator's withdrawal list"


def _iso(v: Optional[_dt.datetime]) -> Optional[str]:
    v = rc._aware(v)
    return v.isoformat() if v else None


class RegulatorWithdrawalsCheck(cc.Check):
    name = NAME
    interval_seconds = INTERVAL_SECONDS

    def __init__(self) -> None:
        self._lists: Dict[str, Tuple[str, Any]] = {}

    def runs_here(self) -> Tuple[bool, str]:
        if rc.mode() == "off":
            return False, "REGULATORY_CERTIFICATES_MODE is off: this registry accepts no regulatory certificate"
        return True, ""

    async def subjects(self, db: Any) -> List[cc.Subject]:
        from sqlalchemy import select
        from ..models import ComplianceCheckReading, HeldCertificate
        self._lists = {}                                       # each regulator's list is pulled once per cycle
        live = {r.hash: r for r in await rc.live_held(db)}
        followed = (await db.execute(select(ComplianceCheckReading.subject_id).where(
            ComplianceCheckReading.check_name == NAME, ComplianceCheckReading.subject_kind == "certificate",
            ComplianceCheckReading.state != "not_applicable"))).scalars().all()
        rows = dict(live)
        for h in followed:
            if h not in rows:
                row = await db.get(HeldCertificate, h)
                rows[h] = row
        out = []
        for h, r in sorted(rows.items()):
            out.append(cc.Subject("certificate", h, _label(r)))
        return out

    async def read(self, db: Any, subject: cc.Subject) -> cc.Reading:
        from ..models import HeldCertificate
        row = await db.get(HeldCertificate, subject.id)
        if row is None:
            return cc.Reading(NAME, subject, "not_applicable", {"why": "no longer held here"})
        issuer = str(row.issuer_trust_domain or "").lower()
        saw: Dict[str, Any] = {"issuer": issuer, "expires_at": _iso(row.expires_at)}
        if row.withdrawn_at is not None:
            return cc.Reading(NAME, subject, "not_applicable", {**saw, "withdrawn_here_at": _iso(row.withdrawn_at),
                                                                 "withdrawn_reason": row.withdrawn_reason})
        if rc._aware(row.expires_at) <= rc._now():
            return cc.Reading(NAME, subject, "not_applicable", {**saw, "why": "expired"})
        kind, got = await self._list_of(db, issuer)
        if kind == "unreadable":
            return cc.unreadable(NAME, subject, got[0], got[1], saw)
        peer_name, gone, iat = got
        saw.update({"regulator_row": peer_name, "list_iat": iat, "withdrawn_on_list": len(gone)})
        if subject.id in gone:
            return cc.Reading(NAME, subject, "drift", {**saw, "withdrawn_at_regulator": gone[subject.id] or None,
                                                       "act": "enforcing marks it withdrawn here"})
        return cc.Reading(NAME, subject, "ok", saw)

    async def _list_of(self, db: Any, issuer: str) -> Tuple[str, Any]:
        if issuer in self._lists:
            return self._lists[issuer]
        self._lists[issuer] = got = await self._pull(db, issuer)
        return got

    async def _pull(self, db: Any, issuer: str) -> Tuple[str, Any]:
        # V0679 79-OPD: a cloud operator holds no dialable row for its regulator (it reaches it through its parent): it pulls through the
        # parent frame's row (its own trust domain's frame row), which fetches over its lane and returns the signed list untouched
        on_operator = rc.is_cloud_operator()
        from . import federation_licence as _fl
        try:
            peer = await rc._subject_peer(db, _fl.local_trust_domain() if on_operator else issuer)
        except rc.CertRefusal as r:
            return "unreadable", ("the parent frame's peer row" if on_operator else "the regulator's peer row", r.sentence)
        if peer is None:
            return "unreadable", (("the parent frame's peer row", "no ACTIVE frame row of this operator's trust domain") if on_operator
                                  else ("the regulator's peer row", f"no ACTIVE frame row of this registry is {issuer}"))
        status, body = (await rc.fetch_withdrawal_list_via_parent(db, peer.name, issuer) if on_operator
                        else await rc.fetch_withdrawal_list(db, peer.name))
        if status == 0:
            return "unreadable", (f"{SOURCE} ({peer.name})", "did not answer over the federation lane")
        if status != 200:
            code = (body or {}).get("code") if isinstance(body, dict) else None
            return "unreadable", (f"{SOURCE} ({peer.name})", f"answered HTTP {status}" + (f" ({str(code)[:40]})" if code else ""))
        jws = (body or {}).get("list") if isinstance(body, dict) else None
        if not isinstance(jws, str) or not jws:
            return "unreadable", (f"{SOURCE} ({peer.name})", "answered HTTP 200 with no list")
        try:
            doc, _held = await rc.verify_withdrawal_list(db, jws, issuer)
        except rc.CertRefusal as r:
            return "unreadable", (f"{SOURCE} ({peer.name})", f"refused: {r.sentence}")
        iat = doc.get("iat")
        iat_iso = _dt.datetime.fromtimestamp(int(iat), _dt.timezone.utc).isoformat() if isinstance(iat, (int, float)) else None
        return "read", (peer.name, rc.withdrawn_hashes(doc), iat_iso)

    async def act(self, db: Any, reading: cc.Reading, *, changed: bool) -> Optional[str]:
        """Mark it withdrawn exactly as a push does. Idempotent: a certificate already marked is left as it is."""
        from ..models import HeldCertificate
        row = await db.get(HeldCertificate, reading.subject.id)
        if row is None or row.withdrawn_at is not None:
            return None
        row.withdrawn_at, row.withdrawn_reason = rc._now(), REASON
        await db.flush()
        logger.warning("[ComplianceChecks] %s: certificate %s from %s marked withdrawn (on its regulator's list; the push had not landed)",
                       NAME, reading.subject.id[:16], row.issuer_trust_domain)
        return "marked_withdrawn"


def _label(r: Any) -> Optional[str]:
    if r is None:
        return None
    p = getattr(r, "payload", None) or {}
    what = " ".join(x for x in (str(p.get("domain") or ""), str(p.get("jurisdiction") or "")) if x)
    return (f"{r.issuer_name or r.issuer_trust_domain}" + (f": {what}" if what else ""))[:255]


cc.register(RegulatorWithdrawalsCheck())
