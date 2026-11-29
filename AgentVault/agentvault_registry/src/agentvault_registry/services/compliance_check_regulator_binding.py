"""V0679 79-CDB (order gwo_1d469c5c8c237a3a2d79fa07): the compliance check `regulator_binding`, a regulator's binding still served and still
verifying on its authority's domain. Notify only (Q3a).

DESIGN_2026-11-28_COMPLIANCE_POLL.md section 3.1. A regulator frame stands on two roots: the genesis-signed claim in its frame licence
(`roles.regulator`, naming the binding's domain and sha256) and the authority's own document at https://<domain>/.well-known/theprotocol-
regulator.json. The binding was fetched once, when the genesis signed the claim, and never again by anyone.

Where it runs: REGULATOR_CLAIM_SIGNING_ENABLED (the genesis) or REGULATOR_ROLE_ENABLED (a regulator frame). Its mode is
compliance_check_modes.regulator_binding, off unless set. It is the one check that reads the public internet: through the outbound guard
(regulator_role.fetch_binding_reading: the same guard, size limit and no-redirect rule as the genesis's own fetch), never the federation lane.

What it reads:
  - on the genesis, each ACTIVE frame peer whose frame licence (on its cached card) carries a regulator claim, only while its licence
    verdict passes: the claim, the authority's document, verify_binding against the peer's trust domain and the key its licence certifies,
    and binding_hash against the claim's binding_sha256;
  - on a regulator frame, its own held claim the same way, and also the stored copy it serves (binding_status) against the fetched bytes.
  drift           the authority's server answered 404 (a verified TLS connection: the authority's own domain says the binding is not there);
                  the document verifies but its hash is not the claim's (the claim names a document no longer served); the document no
                  longer verifies (verify_binding's reason, verbatim); on the regulator frame, the stored copy differs from the served one
  soon            valid_until inside 30 days
  unreadable      a transport error or TLS failure, an outbound refusal, an HTTP status other than 200 or 404, a body over the limit or not
                  JSON (each named as read, never why); the peer's licence verdict not passing (its claim is not read while the licence does
                  not hold). It never acts.
  not_applicable  the peer's (or this frame's) licence carries no regulator claim; the peer is no longer an ACTIVE frame row
The act (enforcing only, Q3a): one notice per transition to this frame's admins (catalog compliance.regulator_binding_changed), and one when
the binding verifies again. Never a suspension, never a reissue of a licence.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import logging
from typing import Any, Dict, List, Optional, Tuple

from . import compliance_checks as cc
from . import federation_licence as fl
from . import regulator_role as rr

logger = logging.getLogger(__name__)

NAME = "regulator_binding"
WARN_DAYS = 30
NOTICE_TYPE = "compliance.regulator_binding_changed"
SOURCE = "the authority's binding"


def _peer_claim(peer: Any) -> Tuple[Optional[Dict[str, Any]], Optional[str], str]:
    """(the regulator claim the peer's frame licence carries, the thumbprint of the key that licence certifies, its trust domain)."""
    card = getattr(peer, "cached_registry_card", None) or {}
    lic = ((card.get("federation") or {}).get("licence") or {}) if isinstance(card, dict) else {}
    jws = lic.get("certificate") if isinstance(lic, dict) else None
    if not jws:
        return None, None, ""
    try:
        cert = fl.load_cert(str(jws))
    except ValueError:
        return None, None, ""
    key = cert.key
    return rr.claim_in(cert.payload), (fl.jwk_thumbprint(key) if key else None), cert.sub_td


class RegulatorBindingCheck(cc.Check):
    name = NAME

    def runs_here(self) -> Tuple[bool, str]:
        if rr.signing_enabled() or rr.enabled():
            return True, ""
        return False, "neither REGULATOR_CLAIM_SIGNING_ENABLED nor REGULATOR_ROLE_ENABLED is on: no regulator claim is signed or held here"

    async def subjects(self, db: Any) -> List[cc.Subject]:
        from sqlalchemy import select
        from ..models import ComplianceCheckReading, PeerRegistry
        out: Dict[Tuple[str, str], Optional[str]] = {}
        if rr.enabled():
            out[("held", "own")] = "this frame's regulator claim"
        if rr.signing_enabled():
            for p in (await db.execute(select(PeerRegistry).where(PeerRegistry.status == "ACTIVE"))).scalars().all():
                if (p.peer_type or "").lower() == "frame" and _peer_claim(p)[0] is not None:
                    out[("peer", str(p.id))] = p.name
        for kind, sid in (await db.execute(select(ComplianceCheckReading.subject_kind, ComplianceCheckReading.subject_id).where(
                ComplianceCheckReading.check_name == NAME, ComplianceCheckReading.state != "not_applicable"))).all():
            out.setdefault((kind, sid), None)
        return [cc.Subject(k, i, n) for (k, i), n in sorted(out.items())]

    async def read(self, db: Any, subject: cc.Subject) -> cc.Reading:
        if subject.kind == "held":
            return await self._read_own(db, subject)
        return await self._read_peer(db, subject)

    async def _read_peer(self, db: Any, subject: cc.Subject) -> cc.Reading:
        from ..models import PeerRegistry
        p = await db.get(PeerRegistry, int(subject.id)) if subject.id.isdigit() else None
        if p is None or (p.status or "").upper() != "ACTIVE" or (p.peer_type or "").lower() != "frame":
            return cc.Reading(NAME, subject, "not_applicable", {"why": "no longer an ACTIVE frame peer"})
        if str(p.licence_state or "") not in fl.PASSING_STATES:
            return cc.unreadable(NAME, subject, "the peer's licence verdict",
                                 f"{p.licence_state or 'none'}: its claim is not read while its licence does not hold")
        claim, thumb, td = _peer_claim(p)
        if claim is None:
            return cc.Reading(NAME, subject, "not_applicable", {"why": "its frame licence carries no regulator claim"})
        return await self._judge(subject, claim, trust_domain=td or fl.normalize_trust_domain(p.trust_domain), thumbprint=thumb or "")

    async def _read_own(self, db: Any, subject: cc.Subject) -> cc.Reading:
        held, claim = await rr.held_claim(db)
        if claim is None:
            return cc.Reading(NAME, subject, "not_applicable", {"why": "this frame's licence carries no regulator claim (or is not in force)"})
        thumb = await rr.own_licence_key_thumbprint(db) or ""
        reading = await self._judge(subject, claim, trust_domain=fl.local_trust_domain(), thumbprint=thumb, keep_raw=True)
        raw = reading.saw.pop("_raw", None)
        if reading.state not in ("ok", "soon") or raw is None:
            return reading
        stored = await rr.stored_binding(db)
        if stored is None:
            return cc.Reading(NAME, subject, reading.state, {**reading.saw, "stored_copy": "none stored here"})
        if hashlib.sha256(bytes(stored.content)).hexdigest() != hashlib.sha256(raw).hexdigest():
            return cc.Reading(NAME, subject, "drift", {**reading.saw, "change": "the copy this frame serves differs from the one the authority serves"})
        return cc.Reading(NAME, subject, reading.state, {**reading.saw, "stored_copy": "the same bytes"})

    async def _judge(self, subject: cc.Subject, claim: Dict[str, Any], *, trust_domain: str, thumbprint: str,
                     keep_raw: bool = False) -> cc.Reading:
        binding = claim.get("binding") if isinstance(claim.get("binding"), dict) else {}
        domain = str(binding.get("domain") or "")
        want = str(binding.get("sha256") or "")
        saw: Dict[str, Any] = {"domain": domain, "claim_sha256": want[:16] or None, "trust_domain": trust_domain}
        if not domain:
            return cc.unreadable(NAME, subject, "the regulator claim", "names no binding domain", saw)
        how, doc, raw = await rr.fetch_binding_reading(domain)
        source = f"{SOURCE} (https://{domain}{rr.BINDING_PATH})"
        if how == "404":
            return cc.Reading(NAME, subject, "drift", {**saw, "change": "the authority's server answered 404: the binding is not there"})
        if how != "200" or doc is None:
            words = {"too_large": f"a body over {rr.BINDING_MAX_BYTES} bytes", "not_json": "a body that is not a JSON document",
                     "refused": "refused by the outbound guard"}
            return cc.unreadable(NAME, subject, source, words.get(how) or (f"answered HTTP {how}" if how.isdigit() else how), saw)
        ok, reason, _status = rr.verify_binding(doc, trust_domain=trust_domain, licence_key_thumbprint=thumbprint)
        if not ok:
            return cc.Reading(NAME, subject, "drift", {**saw, "change": reason})
        served = rr.binding_hash(doc)
        saw["served_sha256"] = served[:16]
        if want and served != want:
            return cc.Reading(NAME, subject, "drift", {**saw, "change": "the authority serves another document than the one the claim names"})
        until = rr._time((doc.get("payload") or {}).get("valid_until"))
        saw["valid_until"] = until.isoformat() if until else None
        if keep_raw:
            saw["_raw"] = raw
        if until is not None and until - _dt.datetime.now(_dt.timezone.utc) <= _dt.timedelta(days=WARN_DAYS):
            return cc.Reading(NAME, subject, "soon", {**saw, "warn_days": WARN_DAYS})
        return cc.Reading(NAME, subject, "ok", saw)

    async def act(self, db: Any, reading: cc.Reading, *, changed: bool) -> Optional[str]:
        if not changed:
            return None
        who = reading.subject.name or "this frame"
        return _notice(f"A regulator's binding changed: {str(who)[:80]}",
                       f"{str(who)[:80]}: {str(reading.saw.get('change') or 'the binding no longer holds')[:240]} "
                       f"(https://{reading.saw.get('domain')}{rr.BINDING_PATH}). Nothing was suspended or reissued.")

    async def cleared(self, db: Any, reading: cc.Reading, *, previous: Optional[str]) -> Optional[str]:
        if previous != "drift":
            return None
        who = reading.subject.name or "this frame"
        return _notice(f"A regulator's binding holds again: {str(who)[:80]}",
                       f"{str(who)[:80]}: the authority serves its binding and it verifies again (https://{reading.saw.get('domain')}{rr.BINDING_PATH}).")


def _notice(title: str, message: str) -> Optional[str]:
    try:
        from ..background_tasks import push_notify
        push_notify.spawn_notice(push_notify.notify_audience(NOTICE_TYPE, title=title, message=message, tags="warning",
                                                             click="/ui#/admin/compliance"))
        return "notice"
    except Exception:  # noqa: BLE001
        logger.debug("[ComplianceChecks] regulator_binding: the notice was not sent", exc_info=True)
        return None


cc.register(RegulatorBindingCheck())
