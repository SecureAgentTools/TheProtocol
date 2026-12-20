"""V0671 71-RG2 (order gwo_ac1ba35317820342333b06a5; DESIGN_2026-11-21_REGULATOR_FRAME_AUDITOR_RAIL.md section 3.2 and revision 2 points 2 to 5 and
10): regulatory certificates. One writer of `issued_certificates` (a regulator frame) and `held_certificates` (a certified frame): this module.

ON THE REGULATOR FRAME (REGULATOR_ROLE_ENABLED, and this registry's held frame licence carrying the role claim, services/regulator_role.py)
  - the facts are what the official decides: {kind, subject {trust_domain, name}, regulator {trust_domain, licence_hash, binding_sha256},
    permitted_actions (REGAUTH's closed vocabulary), jurisdiction, domain, issued_at, expires_at, profile_hash?, cut_seq?, co_hosted}. Their
    sha256 (the canonical JSON: sorted keys, tight separators) is the artifact of an approval card in the regulator's own organization
    (REGULATOR_ORGANIZATION_ID), decided WITH PRESENCE (the approval rail's own step-up) and consumed once for this certificate.
  - a certificate outside the claim (a jurisdiction or a domain it does not cover) is refused; so is an action outside REGAUTH's list.
  - signed as a compact JWS with its own typ, with this registry's licence key, the key its frame licence certifies (revision 2 point 2: the
    licence's format, no fourth one), under the card's 2,048-character string cap (point 4); the decider's ROLE is added, never the name.
  - delivered to the certified frame over the federation lane with this registry's frame licence beside it; a failed delivery is recorded and
    the certificate stands (it can be delivered again).
  - withdrawn on the regulator's word: the withdrawal goes on a signed list (/.well-known/regulatory-certificates.json, the licence lists'
    pattern) and is pushed to the certified frame.

ON THE CERTIFIED FRAME (REGULATORY_CERTIFICATES_MODE shadow or enforce; off: the routes answer 404, nothing is held or published)
  - a delivery is taken only from its regulator: the presenter's trust domain is the certificate's regulator, an ACTIVE peer whose licence
    verdict (this registry's own, kept on the peer row by the licence sync) passes and names the licence hash the certificate names; the
    licence presented beside it IS that licence, its role claim covers the jurisdiction and the domain, and the certificate verifies with the
    key that licence certifies; it names THIS frame and has not expired.
  - the card publishes the live ones (`compliance.regulatory_certificates`, under the compliance digest); a withdrawn one leaves it on the next
    build. The admin view states a jurisdiction that differs from this frame's declared country (LEGAL_PROVIDER_COUNTRY_CODE), as display only
    (revision 2 point 5), and whether the regulator runs on the same host (`co_hosted`, point 10).
RG3 makes a live certificate REGAUTH's cover under REGULATORY_CERTIFICATES_MODE=enforce.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

KIND = "tp.regulatory.certificate.v1"
TYP = "tp-regulatory-certificate+jws"
LIST_KIND = "tp.regulatory.withdrawals.v1"
LIST_TYP = "tp-regulatory-withdrawals+jws"
FEDERATION_PATH = "/api/v1/federation/regulatory-certificates"
WITHDRAWALS_PATH = "/api/v1/federation/regulatory-certificates/withdrawals"
# V0679 79-OPD (DESIGN_2026-11-29_OPERATOR_CERTIFICATES.md, option A): a cloud operator's certificate reaches it through its parent frame
RELAY_PATH = "/api/v1/federation/regulatory-certificates/relay"                         # the regulator -> the parent frame
RELAY_WITHDRAWALS_PATH = "/api/v1/federation/regulatory-certificates/relay/withdrawals"  # POST: the regulator's push; GET: the operator's pull
FROM_PARENT_PATH = "/api/v1/federation/regulatory-certificates/from-parent"              # the parent frame -> its operator
FROM_PARENT_WITHDRAWALS_PATH = "/api/v1/federation/regulatory-certificates/from-parent/withdrawals"
SUBJECT_KINDS = ("frame", "operator")
MAX_DAYS = 366
MAX_ON_CARD = 10
ACT_LABEL = "regulatory_certificate"
_JURISDICTION = re.compile(r"^[A-Z]{2}$")


class CertRefusal(Exception):
    def __init__(self, status: int, code: str, sentence: str) -> None:
        super().__init__(sentence)
        self.status, self.code, self.sentence = status, code, sentence


def mode() -> str:
    v = (os.getenv("REGULATORY_CERTIFICATES_MODE", "off") or "off").strip().lower()
    return v if v in ("off", "shadow", "enforce") else "off"


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")


def facts_digest(facts: Dict[str, Any]) -> str:
    """The sha256 the approval card names as its artifact: the facts' canonical JSON."""
    return hashlib.sha256(canonical(facts)).hexdigest()


def _time(v: Any) -> Optional[dt.datetime]:
    try:
        t = dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else None


def _aware(v: Optional[dt.datetime]) -> Optional[dt.datetime]:
    return None if v is None else (v if v.tzinfo else v.replace(tzinfo=dt.timezone.utc))


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def validate_facts(f: Any, *, own_td: str, own_licence_hash: str, role: Dict[str, Any], now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """The facts a regulator may sign, or CertRefusal. Pure."""
    from .federation_licence import _TD_RE, normalize_trust_domain
    from .regulatory_auth import REG_ACTIONS
    from .regulator_role import covers
    now = now or _now()
    if not isinstance(f, dict) or f.get("kind") != KIND:
        raise CertRefusal(422, "facts", f"the facts are a {KIND}")
    subj = f.get("subject") if isinstance(f.get("subject"), dict) else {}
    std = normalize_trust_domain(subj.get("trust_domain"))
    if not _TD_RE.match(std or "") or std == normalize_trust_domain(own_td):
        raise CertRefusal(422, "subject", "a certificate names another frame by its trust domain")
    if subj.get("kind") is not None and subj.get("kind") not in SUBJECT_KINDS:        # V0679 79-OPD
        raise CertRefusal(422, "subject", f"a subject's kind is one of {', '.join(SUBJECT_KINDS)} (frame when absent)")
    if subj.get("kind") == "operator" and not str(subj.get("name") or "").strip():
        raise CertRefusal(422, "subject", "an operator subject is named by the name its operator licence carries")
    reg = f.get("regulator") if isinstance(f.get("regulator"), dict) else {}
    if normalize_trust_domain(reg.get("trust_domain")) != normalize_trust_domain(own_td) or reg.get("licence_hash") != own_licence_hash:
        raise CertRefusal(409, "regulator", "the facts name this registry and the frame licence it holds now as the regulator")
    if reg.get("binding_sha256") != ((role.get("binding") or {}).get("sha256")):
        raise CertRefusal(409, "binding", "the facts name the authority's binding this registry's licence records")
    acts = f.get("permitted_actions")
    # V0680 80-RC: a new certificate names an act by its current id; an older one, signed under an earlier id, stays readable
    from .regulatory_auth import ACTION_ALIASES
    old = [a for a in acts if isinstance(a, str) and a in ACTION_ALIASES] if isinstance(acts, list) else []
    if old:
        raise CertRefusal(422, "permitted_actions", "; ".join(f"{a} is named {ACTION_ALIASES[a]} since V0680" for a in old))
    if not isinstance(acts, list) or not acts or len(set(acts)) != len(acts) or not set(acts) <= set(REG_ACTIONS):
        raise CertRefusal(422, "permitted_actions", f"the permitted actions are one or more of REGAUTH's: {', '.join(REG_ACTIONS)}")
    jur, dom = str(f.get("jurisdiction") or ""), str(f.get("domain") or "")
    if not _JURISDICTION.match(jur):
        raise CertRefusal(422, "jurisdiction", "the jurisdiction is an ISO 3166-1 alpha-2 code")
    if not covers(role, jur, dom):
        raise CertRefusal(403, "outside_the_claim", f"a certificate outside the claim is invalid: this registry's role does not cover {jur} {dom}")
    issued, expires = _time(f.get("issued_at")), _time(f.get("expires_at"))
    if issued is None or expires is None or issued > now + dt.timedelta(seconds=60) or expires <= now \
            or expires - issued > dt.timedelta(days=MAX_DAYS):
        raise CertRefusal(422, "validity", f"issued_at and expires_at (aware ISO times): issued now or before, valid at most {MAX_DAYS} days")
    if not isinstance(f.get("co_hosted"), bool):
        raise CertRefusal(422, "co_hosted", "the facts state whether the regulator runs on the host of the frame it certifies (co_hosted)")
    if f.get("cut_seq") is not None and not (isinstance(f["cut_seq"], int) and f["cut_seq"] >= 0):
        raise CertRefusal(422, "cut_seq", "the cut's sequence number is a whole number")
    if f.get("profile_hash") is not None and not (isinstance(f["profile_hash"], str) and len(f["profile_hash"]) <= 128):
        raise CertRefusal(422, "profile_hash", "the profile hash is a string")
    return f


# ---- the regulator ------------------------------------------------------------------------------------------------------

async def _own_role(db: Any) -> Tuple[Any, Dict[str, Any]]:
    from . import regulator_role
    if not regulator_role.enabled():
        raise CertRefusal(404, "not_found", "Not Found")
    held, role = await regulator_role.held_claim(db)      # V0675 75-RS: the one read behind regulator_role.holds_role too
    if held is None or role is None:
        raise CertRefusal(409, "no_role", "this registry's frame licence carries no regulator role: it certifies nothing")
    return held, role


async def issue(db: Any, agent: Any, body: Dict[str, Any]) -> Dict[str, Any]:
    """The regulator's agent turns a decided approval into a signed certificate, then delivers it."""
    from .. import models
    from . import chat_approvals as ca
    from . import federation_licence as fl
    held, role = await _own_role(db)
    org = (os.getenv("REGULATOR_ORGANIZATION_ID", "") or "").strip()
    if not org:
        raise CertRefusal(409, "no_organization", "name the organization whose officials decide certificates (REGULATOR_ORGANIZATION_ID)")
    now = _now()
    facts = validate_facts(body.get("facts"), own_td=fl.local_trust_domain(), own_licence_hash=held.hash, role=role, now=now)
    row = await ca.fetch(db, str(body.get("approval_id") or ""), fresh=True)
    if row is None or str(row.org_id or "") != org:
        raise CertRefusal(404, "no_approval", "no approval of the regulator's organization by that id")
    if not row.presence_method:
        raise CertRefusal(409, "no_presence", "a certificate is decided with presence: this approval was decided without it")
    decider = await ca.decider_role(db, org, int(row.decided_by_developer_id or 0)) if row.decided_by_developer_id else None
    digest = facts_digest(facts)
    refused = ca.consume_refusal(row, agent_did=agent.did, act_sha256=digest, now=now, role=decider, production=False)
    if refused:
        raise CertRefusal(refused[0], "approval", refused[1])
    payload = {**facts, "decided_by_role": row.decided_by_role or decider}
    from .regulator_role import is_demonstration
    if is_demonstration(role):                   # V0674 74-DM: a demonstration regulator's certificate says so, in its own signed payload
        payload["demonstration"] = True
    else:
        payload.pop("demonstration", None)       # never a mark the claim does not carry
    key_row, priv = await fl.get_or_create_key(db)
    jws = fl.sign_jws(payload, priv, kid=key_row.kid, typ=TYP)
    if len(jws) >= fl.MAX_JWS_LEN:
        raise CertRefusal(422, "too_long", f"the certificate would be {len(jws)} characters, over the {fl.MAX_JWS_LEN} a card may carry")
    if await ca.mark_consumed(db, row.id, agent_did=agent.did, act_label=ACT_LABEL, act_sha256=digest) is None:
        raise CertRefusal(409, "approval", "this approval was used or changed meanwhile: nothing was issued")
    h = fl.licence_hash(jws)
    cert = models.IssuedCertificate(hash=h, subject_trust_domain=facts["subject"]["trust_domain"].lower(),
                                    subject_name=str(facts["subject"].get("name") or "")[:255] or None, payload=payload, jws=jws,
                                    approval_id=row.id, issued_at=_time(facts["issued_at"]), expires_at=_time(facts["expires_at"]))
    db.add(cert)
    await db.commit()
    await deliver(db, cert, held.jws)
    return public_issued(cert)


def _plain_url(v: Any) -> str:
    return str(v or "").strip().lower().rstrip("/")


async def _subject_peer(db: Any, trust_domain: str, name: Optional[str] = None) -> Any:
    """V0673 73-F2: the ONE active peer row a certificate's subject (or a certificate's regulator) is, or None.

    A cloud operator's row shares its parent frame's trust domain, so the first row of a trust domain could be the operator's: Beta's
    certificate went to its operator on V0672 (73-R3's gate). Now, among the active rows of the trust domain:
      - the row the certificate NAMES (its subject name equal to a row's name, case aside, or to its base_url), when exactly one row is
        named: an operator certified by name gets its own row;
      - else the frame's row (peer_type `frame`), when exactly one: a frame named by a display name its row does not carry still reaches it;
      - never an operator's row by trust domain alone, and never a guess: no frame row is None, and two rows that both answer are refused
        (409 `ambiguous_subject`, both named);
      - V0676 76-RC: never a `discovered` row. The card fan-out adds one for a peer frame under its card's display name, with its console
        address (443, where no client certificate is asked), so a certificate naming its subject by that display name reached the subject
        without the regulator's certificate: its licence lane answered and refused (the rebuilt Sandbox Regulator's gate, work room seq 1831)."""
    from sqlalchemy import select
    from .. import models
    rows = (await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.status == "ACTIVE")
                             .order_by(models.PeerRegistry.id))).scalars().all()
    td = str(trust_domain or "").lower().removeprefix("spiffe://").strip("/")
    of_td = [p for p in rows if str(p.trust_domain or "").lower().removeprefix("spiffe://").strip("/") == td
             and str(p.peer_type or "").lower() != "discovered"]

    def one(found: List[Any], what: str) -> Any:
        if len(found) > 1:
            raise CertRefusal(409, "ambiguous_subject", f"two peer rows answer for {what} of {td}: "
                              + " and ".join(f"row {p.id} ('{p.name}', {p.peer_type}, {p.base_url})" for p in found[:2])
                              + "; nothing is sent to a guess")
        return found[0] if found else None
    n = str(name or "").strip()
    if n:
        def _names(p: Any) -> bool:
            return str(p.name or "").strip().lower() == n.lower() or _plain_url(p.base_url) == _plain_url(n)
        # V0679 79-OPC (DESIGN_2026-11-29_OPERATOR_CERTIFICATES.md section 2 b): a name that names one of the trust domain's OPERATORS (its
        # cloud_operator row, or any row whose signed card says posture.is_federated_operator) is refused, never delivered: before, a regulator
        # holding the operator only as a discovered row found no eligible row by the name and fell back to the frame row, and the frame held the
        # operator's certificate as its own. A frame's display-name twin (a discovered row whose card is the frame's) still reaches its frame.
        ops = [p for p in rows if str(p.trust_domain or "").lower().removeprefix("spiffe://").strip("/") == td and _names(p)
               and (str(p.peer_type or "").lower() == "cloud_operator" or _card_says_operator(p))]
        if ops:
            raise CertRefusal(409, "subject_is_an_operator", f"'{n}' is a cloud operator of {td} (row {ops[0].id}, {ops[0].peer_type}): an operator "
                                                            "is certified as an operator, through its parent frame; nothing is sent")
        named = one([p for p in of_td if _names(p)], f"the subject named '{n}'")
        if named is not None:
            return named
    return one([p for p in of_td if p.peer_type == "frame"], "the frame")


def _card_says_operator(peer: Any) -> bool:
    """Whether a peer row's cached registry card says the registry is a cloud operator (`posture.is_federated_operator`)."""
    card = getattr(peer, "cached_registry_card", None)
    posture = card.get("posture") if isinstance(card, dict) else None
    return isinstance(posture, dict) and posture.get("is_federated_operator") is True


async def send(db: Any, peer_name: str, path: str, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    """The wire: the peer over the federation lane."""
    from .exchange_passport import PassportError, peer_request
    try:
        return await peer_request(db, peer_name, "POST", path, body)
    except PassportError as e:
        # V0687 87-TG: 403 is this registry's own refusal (a registry of a partner network): nothing was sent
        return e.status_code, {"code": "not_sent" if e.status_code == 403 else "unreachable", "detail": str(getattr(e, "detail", e))}


def subject_kind(payload: Any) -> str:
    """A certificate's subject kind: `operator`, else `frame` (every certificate before V0679 79-OPD names none)."""
    subj = (payload or {}).get("subject") if isinstance(payload, dict) else None
    return "operator" if isinstance(subj, dict) and subj.get("kind") == "operator" else "frame"


async def _delivery_address(db: Any, cert: Any) -> Tuple[Any, str]:
    """(the peer row a certificate goes to, the path). V0679 79-OPD: an operator's certificate goes to its parent frame's row (the trust
    domain's one frame row), on the relay path; a frame's to the frame itself, as before."""
    if subject_kind(cert.payload) == "operator":
        return await _subject_peer(db, cert.subject_trust_domain), RELAY_PATH
    return await _subject_peer(db, cert.subject_trust_domain, cert.subject_name), FEDERATION_PATH


async def deliver(db: Any, cert: Any, licence_jws: str) -> None:
    path = FEDERATION_PATH
    try:
        peer, path = await _delivery_address(db, cert)
    except CertRefusal as r:
        peer, cert.delivery_error = None, r.sentence[:240]
    if peer is None:
        cert.delivery_error = cert.delivery_error or (f"no active peer row of this registry is the certified frame {cert.subject_trust_domain} "
                                                      f"(a frame row, or a row its name names; an operator sharing the trust domain is never taken)")[:240]
    else:
        status, out = await send(db, peer.name, path, {"certificate": cert.jws, "licence": licence_jws})
        if status == 200:
            cert.delivered_at, cert.delivery_error = _now(), None
        else:
            cert.delivery_error = f"{status} {(out or {}).get('code') or ''}: {str((out or {}).get('detail') or '')}"[:240]
    await db.commit()


async def withdrawal_list(db: Any) -> str:
    """The regulator's signed list of the certificates it withdrew (the licence lists' pattern), signed with its licence key."""
    from sqlalchemy import select
    from .. import models
    from . import federation_licence as fl
    rows = (await db.execute(select(models.IssuedCertificate).where(models.IssuedCertificate.withdrawn_at.is_not(None))
                             .order_by(models.IssuedCertificate.withdrawn_at))).scalars().all()
    key_row, priv = await fl.get_or_create_key(db)
    doc = {"kind": LIST_KIND, "issuer": fl.local_trust_domain(), "iat": int(_now().timestamp()),
           "withdrawn": [{"hash": r.hash, "subject": r.subject_trust_domain, "at": _aware(r.withdrawn_at).isoformat()} for r in rows]}
    return fl.sign_jws(doc, priv, kid=key_row.kid, typ=LIST_TYP)


async def withdraw(db: Any, cert_hash: str, reason: Any) -> Dict[str, Any]:
    from .. import models
    await _own_role(db)
    cert = await db.get(models.IssuedCertificate, str(cert_hash or "").lower())
    if cert is None:
        raise CertRefusal(404, "not_found", "no certificate with that hash was issued here")
    if cert.withdrawn_at is not None:
        raise CertRefusal(409, "already_withdrawn", "this certificate was withdrawn already")
    cert.withdrawn_at, cert.withdrawn_reason = _now(), (str(reason or "").strip()[:240] or "withdrawn by the regulator")
    await db.commit()
    try:
        peer, path = await _delivery_address(db, cert)
    except CertRefusal as r:
        peer = None
        logger.warning("[regcert] the withdrawal of %s was not pushed: %s", cert.hash[:16], r.sentence)
    if peer is not None:
        from urllib.parse import quote
        path = WITHDRAWALS_PATH if path == FEDERATION_PATH else f"{RELAY_WITHDRAWALS_PATH}?operator={quote(str(cert.subject_name or ''))}"
        status, out = await send(db, peer.name, path, {"list": await withdrawal_list(db)})
        if status != 200:
            logger.warning("[regcert] the withdrawal of %s did not reach %s: %s %s", cert.hash[:16], peer.name, status, (out or {}).get("code"))
    return public_issued(cert)


def public_issued(c: Any) -> Dict[str, Any]:
    return {"hash": c.hash, "subject_trust_domain": c.subject_trust_domain, "subject_name": c.subject_name, "certificate": c.jws,
            "issued_at": _aware(c.issued_at).isoformat(), "expires_at": _aware(c.expires_at).isoformat(),
            "delivered_at": _aware(c.delivered_at).isoformat() if c.delivered_at else None, "delivery_error": c.delivery_error,
            "withdrawn_at": _aware(c.withdrawn_at).isoformat() if c.withdrawn_at else None, "withdrawn_reason": c.withdrawn_reason,
            "demonstration": (c.payload or {}).get("demonstration") is True}


# ---- V0679 79-OPC: a registry holds and counts only the certificates that name it ------------------------------------------

async def own_identity(db: Any) -> Dict[str, Any]:
    """Who this registry is, as a certificate's subject names it (DESIGN_2026-11-29_OPERATOR_CERTIFICATES.md section 2 a):
      - its trust domain;
      - on a cloud operator (OPERATOR_DID set): the name its operator licence carries (`held_operator`);
      - on a frame: the names it answers to (its held licence's sub_name, REGISTRY_NAME, REGISTRY_DISPLAY_NAME), and the names of its own
        operators (every operator licence it issued, every cloud_operator row), which never name it."""
    from sqlalchemy import select
    from .. import models
    from . import federation_licence as fl
    operator = bool((os.getenv("OPERATOR_DID") or "").strip())
    own: set = set()
    operators: set = set()

    def add(to: set, v: Any) -> None:
        if v and str(v).strip():
            to.add(str(v).strip().casefold())
    if operator:
        held = await fl.get_cert(db, "held_operator")
        add(own, getattr(held, "sub_name", None))
    else:
        held = await fl.get_cert(db, "held")
        for v in (getattr(held, "sub_name", None), os.getenv("REGISTRY_NAME"), os.getenv("REGISTRY_DISPLAY_NAME")):
            add(own, v)
        for r in await fl.get_certs(db, "issued"):
            if r.type == "operator":
                add(operators, r.sub_name)
        for n in (await db.execute(select(models.PeerRegistry.name).where(models.PeerRegistry.peer_type == "cloud_operator"))).scalars().all():
            add(operators, n)
    return {"trust_domain": fl.local_trust_domain(), "operator": operator, "own": own, "operators": operators}


def subject_names_this(subject: Any, ident: Dict[str, Any]) -> Tuple[bool, str]:
    """(whether a certificate's subject is this registry, why not). Pure. A subject's `kind` is `frame` when absent (every certificate before
    79-OPD). A frame holds a frame's certificate whose name is empty or one of its own names, and never one naming one of its operators; a cloud
    operator holds only a certificate naming it, by its operator licence's name, as kind `operator`."""
    from . import federation_licence as fl
    s = subject if isinstance(subject, dict) else {}
    if fl.normalize_trust_domain(s.get("trust_domain")) != ident.get("trust_domain"):
        return False, "the certificate names another registry's trust domain"
    kind = str(s.get("kind") or "frame").strip().lower()
    name = str(s.get("name") or "").strip().casefold()
    if ident.get("operator"):
        if kind != "operator":
            return False, "a frame's certificate: a cloud operator holds only a certificate that names it as an operator"
        if not name or name not in ident.get("own", ()):
            return False, "the certificate names another operator, not this one"
        return True, ""
    if kind != "frame":
        return False, f"a certificate for a registry of kind '{kind}': a frame holds only its own"
    if name and name in ident.get("operators", ()):
        return False, "the certificate names one of this frame's operators, not the frame"
    if name and name not in ident.get("own", ()):
        return False, "the certificate names another registry than this frame"
    return True, ""


async def live_held_naming_this(db: Any) -> List[Any]:
    """The live held certificates whose subject is this registry: what the card publishes and what REGAUTH takes as cover. A row an older image
    held for another registry (an operator of this frame) is skipped, loudly."""
    ident = await own_identity(db)
    out = []
    for r in await live_held(db):
        ok, why = subject_names_this((r.payload or {}).get("subject"), ident)
        if ok:
            out.append(r)
        else:
            logger.warning("[regcert] held certificate %s does not name this registry, so it is neither published nor cover: %s",
                           str(r.hash)[:16], why)
    return out


# ---- the certified frame ------------------------------------------------------------------------------------------------

def _require_receiving() -> None:
    if mode() == "off":
        raise CertRefusal(404, "not_found", "Not Found")


def _parse_certificate(jws: str) -> Dict[str, Any]:
    from . import federation_licence as fl
    try:
        header, payload, _si, _sig = fl.parse_jws(jws)
    except ValueError:
        raise CertRefusal(403, "malformed", "not a regulatory certificate")
    if payload.get("kind") != KIND or header.get("typ") != TYP:
        raise CertRefusal(403, "malformed", "not a regulatory certificate")
    return payload


def _check_against_licence(jws: str, payload: Dict[str, Any], lic: str, rtd: str) -> Tuple[Any, Dict[str, Any]]:
    """(the regulator's licence, the key it certifies): the licence presented is the one the certificate names, a frame licence of the
    regulator whose claim covers the certificate's jurisdiction and domain with the binding it names, the demonstration mark where the claim
    has one, a signature by the key the licence certifies, and a certificate that has not expired. Pure."""
    from . import federation_licence as fl
    from .regulator_role import claim_in, covers, is_demonstration
    reg = payload.get("regulator") if isinstance(payload.get("regulator"), dict) else {}
    if not lic or fl.licence_hash(lic) != reg.get("licence_hash"):
        raise CertRefusal(403, "licence", "the licence presented is not the one the certificate names")
    try:
        lc = fl.load_cert(lic)
    except ValueError:
        raise CertRefusal(403, "licence", "the licence presented is not a licence")
    claim = claim_in(lc.payload)
    if lc.type != "frame" or lc.sub_td != rtd or not covers(claim, payload.get("jurisdiction"), payload.get("domain")) \
            or (claim or {}).get("binding", {}).get("sha256") != reg.get("binding_sha256"):
        raise CertRefusal(403, "outside_the_claim", "the regulator's licence does not cover this certificate")
    if is_demonstration(claim) and payload.get("demonstration") is not True:
        # V0674 74-DM: a demonstration regulator's certificate carries the mark in its signed payload; one without it is not held
        raise CertRefusal(403, "unmarked_demonstration", "the regulator is a demonstration regulator and this certificate does not say so: "
                                                         "not held")
    key = lc.payload.get("key") or {}
    if not fl.verify_jws(jws, key):
        raise CertRefusal(403, "signature", "the certificate does not verify with the key the regulator's licence certifies")
    expires = _time(payload.get("expires_at"))
    if expires is None or expires <= _now():
        raise CertRefusal(403, "expired", "the certificate has expired")
    return lc, key


async def _check_from_its_regulator(db: Any, peer_spiffe: str, jws: str, payload: Dict[str, Any], lic: str) -> Tuple[str, Any, Any, Dict[str, Any]]:
    """(the regulator's trust domain, its peer row, its licence, its key): the presenter is the certificate's regulator, an ACTIVE frame peer
    of this registry whose licence verdict (this registry's own) passes and names the licence hash the certificate names; then
    `_check_against_licence`. Used by a frame's receive and by a parent frame's relay."""
    from . import federation_licence as fl
    from .code_passport import trust_domain_of
    reg = payload.get("regulator") if isinstance(payload.get("regulator"), dict) else {}
    rtd = fl.normalize_trust_domain(reg.get("trust_domain"))
    if trust_domain_of(peer_spiffe) != rtd:
        raise CertRefusal(403, "not_its_regulator", "only the certificate's regulator delivers it")
    peer = await _subject_peer(db, rtd)
    if peer is None or str(peer.licence_state or "") not in fl.PASSING_STATES or str(peer.licence_hash or "") != str(reg.get("licence_hash")):
        raise CertRefusal(403, "licence", "this frame does not hold a passing verdict about that regulator's licence")
    lc, key = _check_against_licence(jws, payload, lic, rtd)
    return rtd, peer, lc, key


async def _hold(db: Any, jws: str, payload: Dict[str, Any], rtd: str, issuer_name: Optional[str], key: Dict[str, Any]) -> str:
    from .. import models
    from . import federation_licence as fl
    h = fl.licence_hash(jws)
    if await db.get(models.HeldCertificate, h) is None:
        db.add(models.HeldCertificate(hash=h, issuer_trust_domain=rtd, issuer_name=issuer_name, payload=payload, jws=jws, issuer_key=key,
                                      expires_at=_time(payload.get("expires_at"))))
    await db.commit()
    return h


async def receive(db: Any, peer_spiffe: str, body: Dict[str, Any]) -> Dict[str, Any]:
    from . import federation_licence as fl
    _require_receiving()
    jws, lic = str((body or {}).get("certificate") or ""), str((body or {}).get("licence") or "")
    payload = _parse_certificate(jws)
    if str((payload.get("subject") or {}).get("trust_domain") or "").lower() != fl.local_trust_domain():
        raise CertRefusal(403, "not_for_this_frame", "the certificate names another frame")
    ok, why = subject_names_this(payload.get("subject"), await own_identity(db))    # V0679 79-OPC: the NAME, not only the trust domain
    if not ok:
        raise CertRefusal(403, "not_this_registry", why)
    rtd, peer, _lc, key = await _check_from_its_regulator(db, peer_spiffe, jws, payload, lic)
    return {"held": await _hold(db, jws, payload, rtd, peer.name, key), "state": "live"}


# ---- V0679 79-OPD: the parent frame relays its operator's certificate; the operator verifies it on its own -------------------------

def is_cloud_operator() -> bool:
    return bool((os.getenv("OPERATOR_DID") or "").strip())


async def _own_operator_row(db: Any, name: str) -> Any:
    """The ACTIVE cloud_operator row of one of THIS frame's operators, named by the operator licence this frame issued (ACTIVE too), else
    CertRefusal 403 `not_our_operator`. Never on an operator (an operator relays nothing)."""
    from sqlalchemy import select
    from .. import models
    from . import federation_licence as fl
    n = str(name or "").strip().casefold()
    if is_cloud_operator() or not n:
        raise CertRefusal(403, "not_our_operator", "only a frame relays, and only to an operator it names")
    licensed = any(r.type == "operator" and str(r.sub_name or "").strip().casefold() == n and r.state == "active"
                   for r in await fl.get_certs(db, "issued"))
    rows = (await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.peer_type == "cloud_operator",
                                                                models.PeerRegistry.status == "ACTIVE"))).scalars().all()
    row = next((r for r in rows if str(r.name or "").strip().casefold() == n), None)
    if not licensed or row is None:
        raise CertRefusal(403, "not_our_operator", f"'{name}' is not an active operator of this frame (an active operator licence it issued "
                                                   "and an active cloud_operator row): nothing is relayed")
    return row


async def _genesis_list_jws(db: Any) -> str:
    """The genesis's signed licence list, as the operator needs it to judge the regulator's licence itself: this frame's own when it is the
    genesis, else fetched from the genesis over this frame's lane, passed through untouched. CertRefusal 502 when it cannot be had."""
    from sqlalchemy import select
    from .. import models
    from . import federation_licence as fl
    gtd = fl.genesis_trust_domain()
    if not gtd:
        raise CertRefusal(502, "no_genesis_list", "no network is configured (FEDERATION_GENESIS_TRUST_DOMAIN): no licence list to pass on")
    if fl.local_trust_domain() == gtd:
        from ..routers.federation_licence import _public_name
        jws, _payload = await fl.issued_list_jws(db, public_name=_public_name())
        return jws
    peers = (await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.status == "ACTIVE",
                                                                 models.PeerRegistry.peer_type == "frame"))).scalars().all()
    genesis = next((p for p in peers if fl.normalize_trust_domain(p.trust_domain) == gtd), None)
    if genesis is None:
        raise CertRefusal(502, "no_genesis_list", f"no ACTIVE frame row of this registry is the genesis {gtd}")
    try:
        status, out = await peer_get(db, genesis.name, fl.FED_LIST_PATH)
    except Exception as e:  # noqa: BLE001 -- one failed fetch is a refused relay, never a guess
        status, out = 0, {"detail": type(e).__name__}
    jws = (out or {}).get("jws") if isinstance(out, dict) else None
    if status != 200 or not isinstance(jws, str) or not jws:
        raise CertRefusal(502, "no_genesis_list", f"the genesis's licence list was not read (HTTP {status})")
    return jws


async def peer_get(db: Any, peer_name: str, path: str) -> Tuple[int, Dict[str, Any]]:
    """A GET over the federation lane; a dial that fails is status 0, never an exception."""
    from .exchange_passport import PassportError, peer_request
    try:
        return await peer_request(db, peer_name, "GET", path)
    except PassportError:
        return 0, {"code": "unreachable"}


async def relay(db: Any, peer_spiffe: str, body: Dict[str, Any]) -> Dict[str, Any]:
    """ON THE PARENT FRAME: a regulator's certificate for one of this frame's operators. Checked as receive() checks a certificate for this
    frame (its regulator, this frame's verdict on its licence, the licence, the claim, the signature, the clock), then: the subject is kind
    `operator`, in this frame's trust domain, named by an active operator licence this frame issued, with its active cloud_operator row.
    Nothing is held here. Forwarded with the genesis's signed licence list; the operator's answer is the answer."""
    from . import federation_licence as fl
    _require_receiving()                                         # a parent relays only while its own mode is not off (79-OPD ruling)
    jws, lic = str((body or {}).get("certificate") or ""), str((body or {}).get("licence") or "")
    payload = _parse_certificate(jws)
    subj = payload.get("subject") if isinstance(payload.get("subject"), dict) else {}
    if subject_kind(payload) != "operator" or fl.normalize_trust_domain(subj.get("trust_domain")) != fl.local_trust_domain():
        raise CertRefusal(403, "not_for_our_operator", "a relay carries a certificate for one of this frame's operators (kind operator, this "
                                                       "frame's trust domain)")
    await _check_from_its_regulator(db, peer_spiffe, jws, payload, lic)
    row = await _own_operator_row(db, subj.get("name"))
    status, out = await send(db, row.name, FROM_PARENT_PATH, {"certificate": jws, "licence": lic, "genesis_list": await _genesis_list_jws(db)})
    if status != 200:
        raise CertRefusal(status if 400 <= status < 600 else 502, str((out or {}).get("code") or "operator_refused"),
                          f"the operator '{row.name}' answered {status}: {str((out or {}).get('detail') or '')[:160]}")
    return {"relayed": fl.licence_hash(jws), "operator": row.name, **({"held": out["held"]} if isinstance(out, dict) and out.get("held") else {})}


def _verified_genesis_list(root: Any, list_jws: str) -> Dict[str, Any]:
    """The genesis's licence list as the operator verifies it: signed by the root's key, naming the root's trust domain, and no older than
    the licence list's maximum age. CertRefusal 403 `licence` otherwise: a stale or unsigned list is never read as passing."""
    from . import federation_licence as fl
    payload, why = fl.verify_list(str(list_jws or ""), root.key or {}, issuer_td=root.sub_td)
    if payload is None:
        raise CertRefusal(403, "licence", f"the genesis's licence list carried with it was refused: {why}")
    gen = payload.get("generated_at")
    if not isinstance(gen, (int, float)) or _now().timestamp() - float(gen) > fl.list_max_age_seconds() \
            or float(gen) > _now().timestamp() + 60:
        raise CertRefusal(403, "licence", "the genesis's licence list carried with it is not fresh")
    return payload


async def receive_from_parent(db: Any, peer_spiffe: str, body: Dict[str, Any]) -> Dict[str, Any]:
    """ON A CLOUD OPERATOR: a certificate for it, relayed by its parent frame, and verified HERE from signed documents only: the regulator's
    frame licence against the genesis root this operator holds and the genesis's signed list carried beside it, then the claim, the
    signature and the clock, and a subject that is this operator. The parent is a courier: nothing is taken on its word."""
    from . import federation_licence as fl
    from .compliance_checks import is_parent_frame_caller
    _require_receiving()
    if not is_cloud_operator() or not is_parent_frame_caller(peer_spiffe):
        raise CertRefusal(403, "not_our_parent", "an operator takes a relayed certificate from its parent frame only")
    jws, lic = str((body or {}).get("certificate") or ""), str((body or {}).get("licence") or "")
    payload = _parse_certificate(jws)
    ok, why = subject_names_this(payload.get("subject"), await own_identity(db))
    if not ok:
        raise CertRefusal(403, "not_this_registry", why)
    reg = payload.get("regulator") if isinstance(payload.get("regulator"), dict) else {}
    rtd = fl.normalize_trust_domain(reg.get("trust_domain"))
    root_row = await fl.get_cert(db, "root")
    if root_row is None:
        raise CertRefusal(403, "licence", "this operator holds no genesis root: it cannot judge a regulator's licence")
    root = fl.load_cert(root_row.jws)                      # the row stores the certificate; its key and trust domain are in the certificate
    states = fl.list_states(_verified_genesis_list(root, (body or {}).get("genesis_list")))
    verdict = fl.evaluate(lic, None, expect_trust_domain=rtd, root_jws=root_row.jws, genesis_td=root.sub_td, pin=fl.genesis_cert_pin(),
                          lists={root.sub_td: {"fetched_at": int(_now().timestamp()), "states": states}})
    if verdict.state not in fl.PASSING_STATES or verdict.hash != reg.get("licence_hash"):
        raise CertRefusal(403, "licence", f"the regulator's licence does not pass here: {verdict.state} ({verdict.reason})")
    lc, key = _check_against_licence(jws, payload, lic, rtd)
    return {"held": await _hold(db, jws, payload, rtd, lc.sub_name, key), "state": "live"}


def _list_issuer(jws: str) -> str:
    """The issuer a withdrawal list names, read before it is verified (only to choose the key it must verify with)."""
    from . import federation_licence as fl
    try:
        _h, doc, _si, _sig = fl.parse_jws(str(jws or ""), max_len=fl.LIST_PARSE_MAX)
    except ValueError:
        raise CertRefusal(403, "malformed", "not a withdrawal list")
    return fl.normalize_trust_domain(doc.get("issuer"))


async def relay_withdrawals(db: Any, peer_spiffe: str, operator: str, body: Dict[str, Any]) -> Dict[str, Any]:
    """ON THE PARENT FRAME: a regulator pushes its withdrawal list for one of this frame's operators. The presenter is the list's issuer, a
    regulator this frame holds a passing verdict about; the operator verifies the list's signature itself."""
    from . import federation_licence as fl
    from .code_passport import trust_domain_of
    _require_receiving()
    jws = str((body or {}).get("list") or "")
    rtd = _list_issuer(jws)
    if trust_domain_of(peer_spiffe) != rtd:
        raise CertRefusal(403, "not_its_regulator", "only the list's issuer pushes it")
    peer = await _subject_peer(db, rtd)
    if peer is None or str(peer.licence_state or "") not in fl.PASSING_STATES:
        raise CertRefusal(403, "licence", "this frame does not hold a passing verdict about that regulator's licence")
    row = await _own_operator_row(db, operator)
    status, out = await send(db, row.name, FROM_PARENT_WITHDRAWALS_PATH, {"list": jws})
    if status != 200:
        raise CertRefusal(status if 400 <= status < 600 else 502, str((out or {}).get("code") or "operator_refused"),
                          f"the operator '{row.name}' answered {status}")
    return {"relayed": True, "operator": row.name, **(out if isinstance(out, dict) else {})}


async def relay_withdrawals_pull(db: Any, peer_spiffe: str, issuer: str) -> Dict[str, Any]:
    """ON THE PARENT FRAME: one of its own operators pulls a regulator's signed withdrawal list (79-CDW's poll); fetched over this frame's lane
    and returned untouched (the operator verifies it)."""
    from . import federation_licence as fl
    _require_receiving()
    slug = fl._operator_slug_from_spiffe(peer_spiffe, fl.local_trust_domain())
    if not slug:
        raise CertRefusal(403, "not_our_operator", "only this frame's own operators pull through it")
    await _own_operator_row(db, slug)
    peer = await _subject_peer(db, fl.normalize_trust_domain(issuer))
    if peer is None:
        raise CertRefusal(404, "no_regulator", f"no ACTIVE frame row of this registry is {issuer}")
    status, out = await fetch_withdrawal_list(db, peer.name)
    if status != 200 or not isinstance(out, dict) or not out.get("list"):
        raise CertRefusal(502, "unreachable", f"the regulator's list was not read (HTTP {status})")
    return {"list": out["list"]}


async def fetch_withdrawal_list_via_parent(db: Any, parent_name: str, issuer_td: str) -> Tuple[int, Dict[str, Any]]:
    """ON A CLOUD OPERATOR: the regulator's signed withdrawal list, pulled through its parent frame. Status 0 when the dial fails."""
    from urllib.parse import quote
    return await peer_get(db, parent_name, f"{RELAY_WITHDRAWALS_PATH}?issuer={quote(issuer_td)}")


async def _apply_withdrawals(db: Any, doc: Dict[str, Any], held: List[Any]) -> int:
    gone = set(withdrawn_hashes(doc))
    n = 0
    for h in held:
        if h.hash in gone and h.withdrawn_at is None:
            h.withdrawn_at, h.withdrawn_reason, n = _now(), "on the regulator's withdrawal list", n + 1
    await db.commit()
    return n


async def receive_withdrawals_from_parent(db: Any, peer_spiffe: str, body: Dict[str, Any]) -> Dict[str, Any]:
    """ON A CLOUD OPERATOR: a regulator's withdrawal list, relayed by its parent; verified with the key its held certificates carry."""
    from .compliance_checks import is_parent_frame_caller
    _require_receiving()
    if not is_cloud_operator() or not is_parent_frame_caller(peer_spiffe):
        raise CertRefusal(403, "not_our_parent", "an operator takes a relayed list from its parent frame only")
    jws = str((body or {}).get("list") or "")
    doc, held = await verify_withdrawal_list(db, jws, _list_issuer(jws))
    return {"withdrawn": await _apply_withdrawals(db, doc, held)}


async def verify_withdrawal_list(db: Any, jws: str, issuer_td: str) -> Tuple[Dict[str, Any], List[Any]]:
    """A regulator's signed withdrawal list, verified as a push is verified: its kind and typ, its issuer equal to `issuer_td` (the
    presenter's trust domain on a push; the certificates' regulator on a pull), and a signature that verifies with a key the certificates
    held from that regulator carry. Returns (the list, the certificates held from it); refuses with CertRefusal (403 malformed or signature).
    V0679 79-CDW: one verifier for the push and for the compliance poll's pull."""
    from sqlalchemy import select
    from .. import models
    from . import federation_licence as fl
    rtd = fl.normalize_trust_domain(issuer_td)
    try:
        header, doc, _si, _sig = fl.parse_jws(str(jws or ""), max_len=fl.LIST_PARSE_MAX)   # a list grows: the list cap
    except ValueError:
        raise CertRefusal(403, "malformed", "not a withdrawal list")
    if doc.get("kind") != LIST_KIND or header.get("typ") != LIST_TYP or fl.normalize_trust_domain(doc.get("issuer")) != rtd:
        raise CertRefusal(403, "malformed", "not this regulator's withdrawal list")
    held = (await db.execute(select(models.HeldCertificate).where(models.HeldCertificate.issuer_trust_domain == rtd))).scalars().all()
    if not held or not any(fl.verify_jws(jws, h.issuer_key or {}, max_len=fl.LIST_PARSE_MAX) for h in held):
        raise CertRefusal(403, "signature", "the list does not verify with the key this regulator's certificates carry")
    return doc, list(held)


def withdrawn_hashes(doc: Dict[str, Any]) -> Dict[str, str]:
    """{certificate hash: when the regulator withdrew it} from a verified list."""
    return {str(w.get("hash")): str(w.get("at") or "") for w in (doc.get("withdrawn") or []) if isinstance(w, dict) and w.get("hash")}


async def fetch_withdrawal_list(db: Any, peer_name: str) -> Tuple[int, Dict[str, Any]]:
    """V0679 79-CDW: the regulator's signed withdrawal list, pulled over the federation lane (GET WITHDRAWALS_PATH, the push's path).
    A dial that fails is status 0 with code `unreachable`, never an exception."""
    from .exchange_passport import PassportError, peer_request
    try:
        return await peer_request(db, peer_name, "GET", WITHDRAWALS_PATH)
    except PassportError:
        return 0, {"code": "unreachable"}


async def receive_withdrawals(db: Any, peer_spiffe: str, body: Dict[str, Any]) -> Dict[str, Any]:
    from .code_passport import trust_domain_of
    _require_receiving()
    jws = str((body or {}).get("list") or "")
    rtd = trust_domain_of(peer_spiffe)
    doc, held = await verify_withdrawal_list(db, jws, rtd)
    return {"withdrawn": await _apply_withdrawals(db, doc, held)}


async def live_held(db: Any) -> List[Any]:
    from sqlalchemy import select
    from .. import models
    now = _now()
    rows = (await db.execute(select(models.HeldCertificate).where(models.HeldCertificate.withdrawn_at.is_(None))
                             .order_by(models.HeldCertificate.expires_at.desc()))).scalars().all()
    return [r for r in rows if _aware(r.expires_at) > now]


HELD_LIST_MAX = 200   # the longest list the admin route answers; the live ones are never cut (see all_held)


def held_state(r: Any, now: Optional[dt.datetime] = None) -> str:
    """V0675 75-WC: `live`, `withdrawn` or `expired`. A withdrawal outranks the clock (a withdrawn certificate whose end has also passed reads withdrawn),
    and an end date that cannot be read is never called live. The console's own rule (`heldState`), now said by the registry too."""
    if getattr(r, "withdrawn_at", None) is not None:
        return "withdrawn"
    try:
        return "live" if _aware(r.expires_at) > (now or _now()) else "expired"
    except Exception:
        return "expired"


async def all_held(db: Any, limit: int = HELD_LIST_MAX) -> Tuple[List[Any], int]:
    """V0675 75-WC: every certificate this frame holds, live first, then withdrawn (newest withdrawal first), then expired (the one that ended last first), at most `limit`,
    and the total held. The live ones come first and are never cut by the limit. READ ONLY: what the registry ACCEPTS (the card, the cover) still reads `live_held`."""
    from sqlalchemy import func, select
    from .. import models
    live = await live_held(db)
    total = int((await db.execute(select(func.count()).select_from(models.HeldCertificate))).scalar() or 0)
    room = max(0, limit - len(live))
    rest = (await db.execute(select(models.HeldCertificate).where(models.HeldCertificate.hash.not_in([r.hash for r in live]) if live else True)
                             .order_by(func.coalesce(models.HeldCertificate.withdrawn_at, models.HeldCertificate.expires_at).desc()).limit(room))).scalars().all()
    now = _now()
    withdrawn = [r for r in rest if held_state(r, now) == "withdrawn"]
    expired = [r for r in rest if held_state(r, now) == "expired"]
    return (live + withdrawn + expired)[:limit], total


async def card_held(db: Any) -> List[Any]:
    """The held rows the card publishes: the live certificates whose subject is this registry (V0679 79-OPC), at most MAX_ON_CARD, none while
    the mode is off. The ONE read behind `compliance.regulatory_certificates` and `compliance.regulators` (V0679 79-JS), so the card never
    names the issuer of a certificate it does not publish."""
    if mode() == "off":
        return []
    return (await live_held_naming_this(db))[:MAX_ON_CARD]


async def card_certificates(db: Any) -> List[str]:
    """`compliance.regulatory_certificates`: the live certificates this frame holds, whole, at most MAX_ON_CARD (none while the mode is off)."""
    return [r.jws for r in await card_held(db)]


def _norm_td(v: Any) -> str:
    return str(v or "").strip().lower().removeprefix("spiffe://").strip("/")


async def _console_urls() -> Dict[str, str]:
    """Each known frame's console address by trust domain, from the frame manifest (core/federation_view: built from the active peer
    rows and their verified cards); {} when it cannot be read."""
    try:
        from ..core import federation_view as fv
        m = await fv.manifest_now()
    except Exception as e:  # noqa: BLE001
        logger.debug("[regcert] frame manifest unreadable for the card's regulators: %s", e)
        return {}
    if not isinstance(m, dict):
        return {}
    out: Dict[str, str] = {}
    for e in [m.get("self") or {}] + list(m.get("peers") or []):
        td, url = _norm_td(e.get("trust_domain")), e.get("console_url") or e.get("public_url")
        if td and isinstance(url, str) and url.startswith("https://") and td not in out:
            out[td] = url.rstrip("/")
    return out


async def card_regulators(db: Any, certificates: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """V0679 79-JS: `compliance.regulators` (card 0.8): per issuer of the certificates `card_certificates` publishes, in their order,
    what this registry read about the regulator when it took them: its name (the regulator's peer name, as held_view's `regulator`),
    its demonstration mark (a demonstration regulator's every certificate carries it, refused unmarked at receipt), and its console
    address from the frame manifest (None when this registry knows none). A reader whose own registry does not know the regulator
    still reads the name and the mark. The rows are `card_held`'s, the ones `card_certificates` publishes; a caller that has the published
    certificates passes them (`certificates`), and only their issuers are named."""
    rows = await card_held(db)
    if certificates is not None:
        published = set(certificates)
        rows = [r for r in rows if r.jws in published]
    if not rows:
        return []
    consoles = await _console_urls()
    out: List[Dict[str, Any]] = []
    by_td: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        td = _norm_td(r.issuer_trust_domain)
        demo = (r.payload or {}).get("demonstration") is True
        if td in by_td:
            by_td[td]["demonstration"] = by_td[td]["demonstration"] or demo
            continue
        entry = {"trust_domain": td, "regulator": (r.issuer_name or td)[:120], "demonstration": demo, "console_url": consoles.get(td)}
        by_td[td] = entry
        out.append(entry)
    return out


def held_view(r: Any) -> Dict[str, Any]:
    from ..core.provider_facts import provider_facts
    from .regulatory_auth import canonical_action
    p = r.payload or {}
    country = provider_facts().country_code
    jur = str(p.get("jurisdiction") or "")
    return {"hash": r.hash, "regulator": r.issuer_name or r.issuer_trust_domain, "jurisdiction": jur, "domain": p.get("domain"),
            # V0680 80-RC: each act under its current id (a certificate signed under an earlier id permits the same act)
            "permitted_actions": [canonical_action(a) for a in (p.get("permitted_actions") or [])], "expires_at": _aware(r.expires_at).isoformat(),
            "withdrawn_at": _aware(r.withdrawn_at).isoformat() if r.withdrawn_at else None, "withdrawn_reason": getattr(r, "withdrawn_reason", None),
            "state": held_state(r), "co_hosted": bool(p.get("co_hosted")),
            "demonstration": p.get("demonstration") is True,
            "warning": (f"this frame declares its country as {country}, the certificate names {jur}" if country and jur and country != jur else None)}
