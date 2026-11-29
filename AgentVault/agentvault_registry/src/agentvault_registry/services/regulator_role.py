"""V0671 71-RG1 (order gwo_7f68e3015226fb007184d92c; DESIGN_2026-11-21_REGULATOR_FRAME_AUDITOR_RAIL.md section 3.2 with revision 2): the regulator role.

A frame is a regulator frame only with TWO roots, both required:
  1. the network's: the genesis signs the frame licence with a role claim, `roles.regulator` = {jurisdictions, domains, authority, binding}. Only a
     frame licence carries it, and only the genesis issues frame licences (services/federation_licence.issue): a frame cannot put a role into an
     operator's licence. The claim rides inside the licence's size cap and is read through the licence's existing chain verdict.
  2. the state's: the authority binds the frame with its OWN document, served on the authority's own domain at
     /.well-known/theprotocol-regulator.json and fetched over HTTPS (v1 rests on that domain's certificate): {kind, trust_domain, licence_key
     (the thumbprint of the key the licence certifies), valid_until}, signed with the key the document carries, so the same bytes can be checked
     again later. The genesis records the document's hash in the claim; it never decides who a regulator is: it refuses to sign a role whose
     binding does not verify (no binding: 409; a binding for another trust domain or another key: refused).

His answers (design 1 R2.4): (1) public authorities with a statutory mandate only, never a private assessor (who works through audit grants);
(2) v1 binds with the authority's own domain and its certificate (an eIDAS seal later); (7) `financial` acts first, `data_protection` and
`ai_act` are display only until a rail reads them. Revision 2 point 11: the licence's `government` plan is a price class, not the role.

Two switches, one per meaning (V0675 75-RS), both off when unset:
  `REGULATOR_ROLE_ENABLED`: this frame HOLDS the regulator role (it reads its own licence's claim, issues certificates, stores the authority's
  binding). Off, `role_of` answers None for every licence and `holds_role` answers False.
  `REGULATOR_CLAIM_SIGNING_ENABLED`: this registry, as the genesis, SIGNS regulator claims into the frame licences it issues (`signed_claim`).
  A genesis that signs a claim holds no role by that, and a frame that holds one signs nothing.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import re
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

DOMAINS = ("financial", "data_protection", "ai_act")
ACTING_DOMAINS = ("financial",)
BINDING_PATH = "/.well-known/theprotocol-regulator.json"
BINDING_KIND = "tp.regulator.binding.v1"
BINDING_MAX_BYTES = 16 * 1024
SITE = "regulator_binding"
_JURISDICTION = re.compile(r"^[A-Z]{2}$")
_HOST = re.compile(r"^(?=.{4,253}$)[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")


class RoleRefusal(ValueError):
    """A refusal to sign a role, with the status the issue route answers."""

    def __init__(self, status: int, sentence: str) -> None:
        super().__init__(sentence)
        self.status = status


def _switch(name: str) -> bool:
    return (os.getenv(name, "false") or "false").strip().lower() in ("true", "1", "yes", "on")


def enabled() -> bool:
    """This frame holds the regulator role (REGULATOR_ROLE_ENABLED): the switch the regulator's own routes and its certificate issuer read."""
    return _switch("REGULATOR_ROLE_ENABLED")


def signing_enabled() -> bool:
    """V0675 75-RS: this registry, as the genesis, signs regulator claims (REGULATOR_CLAIM_SIGNING_ENABLED): read by `signed_claim` alone."""
    return _switch("REGULATOR_CLAIM_SIGNING_ENABLED")


def normalize_claim(raw: Any) -> Dict[str, Any]:
    """The claim as the genesis signs it, or RoleRefusal(422) naming what is wrong."""
    if not isinstance(raw, dict):
        raise RoleRefusal(422, "a regulator claim names its jurisdictions, its domains, the authority and the authority's own domain")
    jur = sorted({str(j).strip().upper() for j in (raw.get("jurisdictions") or []) if str(j).strip()})
    if not jur or len(jur) > 10 or not all(_JURISDICTION.match(j) for j in jur):
        raise RoleRefusal(422, "jurisdictions are 1 to 10 ISO 3166-1 alpha-2 codes (DE, FR, ...)")
    doms = sorted({str(d).strip().lower() for d in (raw.get("domains") or []) if str(d).strip()})
    if not doms or not set(doms) <= set(DOMAINS):
        raise RoleRefusal(422, f"domains are one or more of {', '.join(DOMAINS)}")
    authority = re.sub(r"[\x00-\x1f\x7f]", " ", str(raw.get("authority") or "")).strip()[:200]
    if not authority:
        raise RoleRefusal(422, "the claim names the authority (its legal name)")
    host = str(raw.get("binding_domain") or "").strip().lower().rstrip(".")
    if not _HOST.match(host):
        raise RoleRefusal(422, "the binding is served on the authority's own domain: name it (a host name, no scheme)")
    demo = raw.get("demonstration", False)
    if not isinstance(demo, bool):
        raise RoleRefusal(422, "demonstration is true or false (a demonstration regulator, as the sandbox's, is marked as one)")
    claim = {"kind": "public_authority", "jurisdictions": jur, "domains": doms, "authority": authority, "binding_domain": host}
    if demo:                                     # V0674 74-DM: signed only when true, so a real claim stays byte for byte what it was
        claim["demonstration"] = True
    return claim


def is_demonstration(role: Optional[Dict[str, Any]]) -> bool:
    """V0674 74-DM (the legal draft's section 4.11(g)): the genesis signed this claim as a DEMONSTRATION regulator. Its frame card and every
    certificate it issues say so, and REGAUTH never takes such a certificate as cover outside a sandbox (regulatory_auth.certificate_cover)."""
    return isinstance(role, dict) and role.get("demonstration") is True


def canonical(doc: Any) -> bytes:
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")


def binding_hash(doc: Dict[str, Any]) -> str:
    return hashlib.sha256(canonical(doc)).hexdigest()


def _time(v: Any) -> Optional[dt.datetime]:
    try:
        t = dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else None


def verify_binding(doc: Any, *, trust_domain: str, licence_key_thumbprint: str, now: Optional[dt.datetime] = None) -> Tuple[bool, str, int]:
    """(ok, reason, status): the authority's document binds THIS frame (its trust domain) and THIS licence key, is still valid, and is signed by
    the key it carries. Pure: the document was fetched over HTTPS from the authority's own domain by the caller."""
    from .federation_licence import jwk_thumbprint, normalize_trust_domain
    from .registry_card_signer_impl import verify_with_jwk
    now = now or dt.datetime.now(dt.timezone.utc)
    if not isinstance(doc, dict) or not isinstance(doc.get("payload"), dict) or not isinstance(doc.get("key"), dict) \
            or not isinstance(doc.get("signature"), dict) or not doc["signature"].get("value"):
        return False, "the authority's binding is not a signed document", 409
    p = doc["payload"]
    if p.get("kind") != BINDING_KIND:
        return False, f"the authority's document is not a {BINDING_KIND}", 409
    if normalize_trust_domain(p.get("trust_domain")) != normalize_trust_domain(trust_domain):
        return False, f"the authority's binding names {p.get('trust_domain')!r}, not this frame ({trust_domain}): refused", 403
    if str(p.get("licence_key") or "") != str(licence_key_thumbprint):
        return False, "the authority's binding names another licence key than the one this licence certifies: refused", 403
    until = _time(p.get("valid_until"))
    if until is None or until <= now:
        return False, "the authority's binding has expired (or names no valid_until)", 409
    try:
        if jwk_thumbprint(doc["key"]) != str(doc["signature"].get("kid") or jwk_thumbprint(doc["key"])):
            return False, "the binding's signature names another key than the one it carries", 409
        if not verify_with_jwk(p, doc["signature"]["value"], doc["key"]):
            return False, "the authority's signature on its binding does not verify", 409
    except Exception:  # noqa: BLE001 — a key or signature that cannot be read is no signature
        return False, "the authority's signature on its binding could not be read", 409
    return True, "ok", 200


async def fetch_binding_reading(domain: str) -> Tuple[str, Optional[Dict[str, Any]], Optional[bytes]]:
    """V0679 79-CDB: the authority's document as fetch_binding reads it (the same outbound guard, the same size limit, no redirect followed),
    and HOW it was read: (how, document, raw bytes). `how` is "200" with the document; else the HTTP status as text ("404", "503", "301"),
    "too_large" (over BINDING_MAX_BYTES), "not_json", "refused" (the outbound guard refused the address) or the transport error's class
    ("ConnectError", "ConnectTimeout", ...). Never a guess about why."""
    import httpx
    from ..core import outbound_guard
    try:
        async with outbound_guard.guarded_client(SITE, timeout=8.0, verify=True) as client:
            response = await client.send(client.build_request("GET", f"https://{domain}{BINDING_PATH}",
                                                              headers={"Accept": "application/json"}), stream=True)
            try:
                if response.status_code != 200:
                    return str(response.status_code), None, None
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > BINDING_MAX_BYTES:
                        return "too_large", None, None
            finally:
                await response.aclose()
    except outbound_guard.OutboundRefused:
        return "refused", None, None
    except httpx.HTTPError as exc:
        return type(exc).__name__, None, None
    try:
        doc = json.loads(bytes(body))
    except ValueError:
        return "not_json", None, None
    return ("200", doc, bytes(body)) if isinstance(doc, dict) else ("not_json", None, None)


async def fetch_binding(domain: str) -> Optional[Dict[str, Any]]:
    """The authority's document at https://<domain>/.well-known/theprotocol-regulator.json, through the outbound guard, size-bounded, no redirect
    followed (it lives on the authority's own domain or nowhere). None when it is not there or not a JSON document."""
    how, doc, _raw = await fetch_binding_reading(domain)
    return doc if how == "200" else None


async def signed_claim(raw: Any, *, trust_domain: str, licence_key: Dict[str, Any]) -> Dict[str, Any]:
    """The `roles` field a frame licence carries, or RoleRefusal: the signing switch on, the claim well formed, the binding fetched and verified."""
    from .federation_licence import jwk_thumbprint
    if not signing_enabled():
        raise RoleRefusal(403, "this registry does not sign regulator claims (REGULATOR_CLAIM_SIGNING_ENABLED)")
    claim = normalize_claim(raw)
    doc = await fetch_binding(claim["binding_domain"])
    if doc is None:
        raise RoleRefusal(409, f"no binding at https://{claim['binding_domain']}{BINDING_PATH}: the authority binds the frame first")
    ok, reason, status = verify_binding(doc, trust_domain=trust_domain, licence_key_thumbprint=jwk_thumbprint(licence_key))
    if not ok:
        raise RoleRefusal(status, reason)
    host = claim.pop("binding_domain")
    return {"regulator": {**claim, "binding": {"domain": host, "sha256": binding_hash(doc)}}}


def claim_in(payload: Any) -> Optional[Dict[str, Any]]:
    """The regulator claim a frame licence's payload carries, whatever this registry's own switch says (V0671 71-RG2: a certified frame reads
    the claim in its REGULATOR's licence; it is not a regulator itself). The caller holds the licence's verdict."""
    if not isinstance(payload, dict) or payload.get("type") != "frame":
        return None
    role = (payload.get("roles") or {}).get("regulator") if isinstance(payload.get("roles"), dict) else None
    return role if isinstance(role, dict) else None


def role_of(payload: Any) -> Optional[Dict[str, Any]]:
    """The regulator claim a frame licence's payload carries, read only while the switch is on (a genesis-issued frame licence; the caller has
    the licence's chain verdict)."""
    return claim_in(payload) if enabled() else None


async def held_claim(db: Any) -> Tuple[Optional[Any], Optional[Dict[str, Any]]]:
    """This registry's held frame licence and the regulator claim it carries: (row, claim), the claim None when the licence carries none or is not
    in force (passing or active), (None, None) when none is held. The one read behind `holds_role` and the certificate issuer's own role."""
    from . import federation_licence as fl
    held = await fl.get_cert(db, "held")
    if held is None:
        return None, None
    if str(getattr(held, "state", "") or "") not in fl.PASSING_STATES + ("active",):
        return held, None
    return held, claim_in(fl.load_cert(held.jws).payload)


async def holds_role(db: Any = None) -> bool:
    """V0675 75-RS: this frame HOLDS the regulator role: the switch on AND its held frame licence carrying a regulator claim (what the certificate
    issuer refuses 409 no_role without). Off answers at once, with no read. Without a session it opens its own; a read that fails answers True
    (unknown: the console asks, as it did before the config said)."""
    if not enabled():
        return False
    try:
        if db is not None:
            return (await held_claim(db))[1] is not None
        from ..database import get_db_context
        async with get_db_context() as own:
            return (await held_claim(own))[1] is not None
    except Exception as e:  # noqa: BLE001 - the public config must answer
        logger.warning("[REGULATOR] whether this frame holds the role could not be read: %s", type(e).__name__)
        return True


def covers(role: Optional[Dict[str, Any]], jurisdiction: str, domain: str) -> bool:
    """Whether a claim lets its frame act for this jurisdiction and domain: in the claim, and a domain a rail reads (financial in v1)."""
    return bool(role) and str(jurisdiction or "").upper() in (role.get("jurisdictions") or []) \
        and domain in (role.get("domains") or []) and domain in ACTING_DOMAINS


# ── V0673 73-R2 (order gwo_5a7bac5a0591360ea6637cb6; 71-RG4's finding 1): the regulator frame SERVES its own binding ─────────────────────────────
#
# The walk (71-RG4) had to add a location to the shared edge for /.well-known/theprotocol-regulator.json, because no registry served it; a
# reprovision drops such a hand edit. Now the frame's administrator uploads the authority's signed document once and the registry serves it, byte
# for byte, from its durable card assets (registry_card_assets, kind `regulator`: the bytes the registry publishes about itself, as its icon).
# The upload is refused unless verify_binding (the same check the genesis runs) passes against THIS frame: its trust domain and the thumbprint of
# its own active licence key. Nothing is guessed: no stored binding answers 404.

ASSET_KIND = "regulator"                     # registry_card_assets.kind (16 characters at most)


async def own_licence_key_thumbprint(db: Any) -> Optional[str]:
    """The thumbprint of this frame's active licence-signing key (the key its network licence certifies), or None before one is minted. A read,
    never a mint."""
    from sqlalchemy import select
    from .. import models
    from .federation_licence import jwk_thumbprint
    row = (await db.execute(select(models.FederationLicenceKey).where(models.FederationLicenceKey.retired_at.is_(None))
                            .order_by(models.FederationLicenceKey.id.desc()).limit(1))).scalar_one_or_none()
    return jwk_thumbprint(dict(row.public_jwk)) if row is not None else None


def check_upload(raw: bytes, *, trust_domain: str, licence_key_thumbprint: Optional[str],
                 now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """The uploaded document, or RoleRefusal naming why this frame does not serve it."""
    if not raw:
        raise RoleRefusal(422, "the body is the authority's signed binding document (JSON)")
    if len(raw) > BINDING_MAX_BYTES:
        raise RoleRefusal(413, f"a binding is at most {BINDING_MAX_BYTES} bytes, the size the genesis reads")
    if not licence_key_thumbprint:
        raise RoleRefusal(409, "this frame has no licence key yet (POST /api/v1/admin/federation/licence/key mints it): a binding names it")
    try:
        doc = json.loads(raw)
    except ValueError:
        raise RoleRefusal(422, "the binding is not a JSON document")
    ok, reason, status = verify_binding(doc, trust_domain=trust_domain, licence_key_thumbprint=licence_key_thumbprint, now=now)
    if not ok:
        raise RoleRefusal(status, reason)
    return doc


def describe(raw: bytes, doc: Dict[str, Any]) -> Dict[str, Any]:
    p = doc.get("payload") or {}
    return {"sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw), "binding_sha256": binding_hash(doc),
            "trust_domain": p.get("trust_domain"), "licence_key": p.get("licence_key"), "valid_until": p.get("valid_until"),
            "path": BINDING_PATH}


async def stored_binding(db: Any) -> Optional[Any]:
    from .. import models
    return await db.get(models.RegistryCardAsset, ASSET_KIND)


async def store_binding(db: Any, raw: bytes, *, developer_id: Optional[int]) -> Dict[str, Any]:
    """Verify, then keep the bytes as they came (they are served exactly so). The caller commits."""
    from .. import models
    from .federation_licence import local_trust_domain
    doc = check_upload(raw, trust_domain=local_trust_domain(), licence_key_thumbprint=await own_licence_key_thumbprint(db))
    row = await stored_binding(db)
    if row is None:
        row = models.RegistryCardAsset(kind=ASSET_KIND, content=raw, mime="application/json", ext="json",
                                       sha256=hashlib.sha256(raw).hexdigest(), size_bytes=len(raw), updated_by=developer_id)
        db.add(row)
    else:
        row.content, row.sha256, row.size_bytes, row.updated_by = raw, hashlib.sha256(raw).hexdigest(), len(raw), developer_id
        row.updated_at = dt.datetime.now(dt.timezone.utc)
    await db.flush()
    return describe(raw, doc)


async def binding_status(db: Any) -> Dict[str, Any]:
    """What is stored, and whether it still verifies against this frame now (a rotated key or a passed valid_until says so here)."""
    from .federation_licence import local_trust_domain
    row = await stored_binding(db)
    if row is None:
        return {"stored": False, "path": BINDING_PATH}
    raw = bytes(row.content)
    try:
        doc = check_upload(raw, trust_domain=local_trust_domain(), licence_key_thumbprint=await own_licence_key_thumbprint(db))
        return {"stored": True, "verifies": True, **describe(raw, doc), "updated_at": row.updated_at.isoformat() if row.updated_at else None}
    except RoleRefusal as e:
        return {"stored": True, "verifies": False, "why": str(e), "sha256": row.sha256, "size": row.size_bytes, "path": BINDING_PATH}
