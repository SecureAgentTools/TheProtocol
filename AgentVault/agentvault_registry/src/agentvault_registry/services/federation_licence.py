"""§FEDLICENCE (2026-09-28): federation licences as issuer-signed certificates.

The software is free to run (AGPL), membership in the network is licensed. Without an active licence a frame does
everything but federate with other frames, and still provisions its cloud operators. The EU registry is the genesis
registry, holding a genesis licence issued to itself; the licence hash shows on the registry card, a derived field, so
it cannot be tricked.

A hash a frame derives about itself is only as honest as that frame's build, and AGPL lets anyone run a modified build.
So a licence is a small certificate SIGNED by its issuer, and anybody can check the signature against the chain:

    genesis   self-signed by the network's root (EU in production); its hash is the network's pin
    frame     signed by the genesis; carries the frame's own licence-signing public key (`key`)
    operator  signed by its frame's key (under the FRAME's own operator policy: each frame decides)

The unit of network licensing is the TRUST DOMAIN (a frame and its operators share one): crossing between two trust
domains needs a genesis-issued licence on both sides, inside one trust domain nothing is checked. That is his "you can
still provision your cloud operators": a standalone frame keeps working with its own operators.

Format: a compact JWS (EdDSA / Ed25519) whose payload is canonical JSON (sorted keys, compact separators).
    licence hash = sha256(ascii compact JWS), hex. That is the value a card shows and a list names.
Revocation: every issuer serves a signed list of what it issued (`/.well-known/federation-licences.json`); a verdict
is `licensed` only when the chain verifies to the pinned root AND the issuer's list, fetched within
LIST_MAX_AGE_SECONDS, says active. Anything this module cannot decide is `unverified` with the reason, never guessed.

Pure functions (sign, parse, verify, chain, verdict) take no database and no network, so they are unit-testable and
the same code runs in the SDK-style verifier, the sync worker and the routes. The async helpers below them own the
storage.
"""
from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import json
import logging
import os
import re
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

logger = logging.getLogger(__name__)

KIND = "tp.federation.licence.v1"
LIST_KIND = "tp.federation.licence-list.v1"
JWS_TYP = "tp-licence+jws"
LIST_TYP = "tp-licence-list+jws"
TYPES = ("genesis", "frame", "operator", "partner")

# His plans (2026-09-28): private, research and non-profit perpetual and free; enterprise free for one year (terms may
# change, so the plan and the expiry ride IN the certificate and a later price is a renewal, not a code change);
# founding = grandfathered, perpetual; genesis = the root's own. Values are days of validity, None = perpetual.
# One category list (2026-09-28, the frame-commander form: a free licence for educational, research and non-profit
# organisations, not the same for enterprises and governments): educational joins the perpetual plans,
# government takes the enterprise term. The form, the site copy, the viewer and the legal text name the same list.
NETWORK_PLANS: Dict[str, Optional[int]] = {
    "genesis": None,
    "founding": None,
    "private": None,
    "educational": None,
    "research": None,
    "non-profit": None,
    "enterprise": 365,
    "government": 365,
}
_PLAN_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
_TD_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")

VERDICT_STATES = ("genesis", "licensed", "unlicensed", "expired", "revoked", "suspended", "unverified", "invalid",
                  "partner", "draining")
MAX_JWS_LEN = 2000  # under the card validator's 2048-character string cap, with room for nothing else to change
PASSING_STATES = ("genesis", "licensed")

# V0685 85-B1: two networks with separate genesis roots recognise each other by a treaty, a pair of `partner`
# certificates (each root's genesis key signs one naming the other root). A frame of a partner root that this frame
# opted in to reads PARTNER: neither passing (no membership: regulator certificates, ballots, release lines, topology)
# nor refused (the crossing check lets it through, to the treaty's routes only). Frames of the partner's partners read
# `invalid`, as every certificate of a foreign root does: a partner certificate is a cross-certification with a path
# length of zero.
PARTNER = "partner"
PARTNER_PLAN = "partner"
TERMS_KIND = "tp.federation.treaty-terms.v1"
DRAIN_SUNSET_DEFAULT_SECONDS = 72 * 3600
DRAIN_SUNSET_MAX_SECONDS = 30 * 24 * 3600
# V0685 85-B3: a treaty on a frame is active, draining or severed (services/partner_treaty.py moves it). A frame of a
# partner root whose treaty drains reads DRAINING: still a frame of another root (every rule that keeps a partner's
# frames apart keeps it apart), no longer one this frame holds active (no new swap starts either way), and not refused
# (it still reads this registry's licence lists and FX ledger, and its moves already started settle). A severed treaty
# reads `revoked`.
DRAINING = "draining"
PARTNER_VERDICTS = (PARTNER, DRAINING)
TREATY_ACTIVE, TREATY_DRAINING, TREATY_SEVERED = "active", "draining", "severed"
DRAIN_REASONS = ("withdrawn", "emergency", "root_revoked", "partner_revoked")


def is_partner_verdict(state: Any) -> bool:
    """Does a verdict say a frame of a partner root (held active, or with its treaty draining)?"""
    return str(state or "") in PARTNER_VERDICTS


FX_CAP_MAX = 10 ** 12
_UNIT_RE = re.compile(r"^[A-Z][A-Z0-9]{1,15}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


# ---------------------------------------------------------------------------------------------------------------------
# configuration
# ---------------------------------------------------------------------------------------------------------------------

def licence_mode() -> str:
    """off | observe | enforce (FEDERATION_LICENCE_MODE, source default off = byte-inert)."""
    m = (os.getenv("FEDERATION_LICENCE_MODE", "off") or "off").strip().lower()
    return m if m in ("off", "observe", "enforce") else "off"


def normalize_trust_domain(td: Optional[str]) -> str:
    return (td or "").strip().lower().removeprefix("spiffe://").strip("/")


def genesis_trust_domain() -> str:
    """The trust domain of the network's genesis (FEDERATION_GENESIS_TRUST_DOMAIN). Empty = no network configured."""
    return normalize_trust_domain(os.getenv("FEDERATION_GENESIS_TRUST_DOMAIN", ""))


def genesis_cert_pin() -> str:
    """Optional hardening: the exact hash of the genesis certificate (FEDERATION_GENESIS_CERT_HASH, hex)."""
    return (os.getenv("FEDERATION_GENESIS_CERT_HASH", "") or "").strip().lower()


def local_trust_domain() -> str:
    return normalize_trust_domain(os.getenv("SPIRE_TRUST_DOMAIN", "agentvault.com"))


def list_max_age_seconds() -> int:
    try:
        return max(60, int(os.getenv("FEDERATION_LICENCE_LIST_MAX_AGE_SECONDS", "86400")))
    except ValueError:
        return 86400


def terms_version() -> str:
    """The terms tag a license is issued under (the `terms` of the certificate): `fot-` and the set in which the Federation Operator Terms took the version
    served (core/legal_versions.OPERATOR_TERMS_SET_VERSION), so it moves with the legal set (V0686: the Operator Terms 1.4, set 2.9; it read `fot-2.2` since
    the first licenses). A frame sets its own with FEDERATION_LICENCE_TERMS."""
    from ..core import legal_versions as lv
    default = f"fot-{lv.OPERATOR_TERMS_SET_VERSION}"
    return (os.getenv("FEDERATION_LICENCE_TERMS", default) or default).strip()[:32]


def operator_policy() -> Dict[str, Any]:
    """THIS frame's operator licence policy (each frame decides its own licensing / fee model; free for now).
    FEDERATION_OPERATOR_LICENCE_PLAN (default 'operator-free') and FEDERATION_OPERATOR_LICENCE_DAYS (unset = perpetual).
    There is no payment rail: the plan names the terms, a price is the frame's own business."""
    plan = (os.getenv("FEDERATION_OPERATOR_LICENCE_PLAN", "operator-free") or "operator-free").strip().lower()
    if not _PLAN_RE.match(plan):
        plan = "operator-free"
    days_raw = (os.getenv("FEDERATION_OPERATOR_LICENCE_DAYS", "") or "").strip()
    days: Optional[int] = None
    if days_raw:
        try:
            days = max(1, int(days_raw))
        except ValueError:
            days = None
    return {"plan": plan, "days": days}


# ---------------------------------------------------------------------------------------------------------------------
# JWS primitives
# ---------------------------------------------------------------------------------------------------------------------

def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def _b64u_dec(s: str) -> bytes:
    s = s.strip()
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def public_jwk_of(priv: Ed25519PrivateKey) -> Dict[str, str]:
    raw = priv.public_key().public_bytes(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)
    return {"kty": "OKP", "crv": "Ed25519", "x": _b64u(raw)}


def jwk_thumbprint(jwk: Dict[str, Any]) -> str:
    """RFC 7638 thumbprint of an Ed25519 JWK (the required members only, lexical order)."""
    core = {"crv": jwk.get("crv"), "kty": jwk.get("kty"), "x": jwk.get("x")}
    return _b64u(hashlib.sha256(json.dumps(core, sort_keys=True, separators=(",", ":")).encode("utf-8")).digest())


def public_key_from_jwk(jwk: Dict[str, Any]) -> Ed25519PublicKey:
    if not isinstance(jwk, dict) or jwk.get("kty") != "OKP" or jwk.get("crv") != "Ed25519" or not jwk.get("x"):
        raise ValueError("not an Ed25519 JWK")
    return Ed25519PublicKey.from_public_bytes(_b64u_dec(str(jwk["x"])))


def sign_jws(payload: Dict[str, Any], priv: Ed25519PrivateKey, *, kid: str, typ: str = JWS_TYP) -> str:
    header = {"alg": "EdDSA", "kid": kid, "typ": typ}
    signing_input = _b64u(canonical(header)) + "." + _b64u(canonical(payload))
    return signing_input + "." + _b64u(priv.sign(signing_input.encode("ascii")))


# a certificate is kept under MAX_JWS_LEN at issue; a LIST grows with every licence an issuer ever signed (perpetual
# plans never drop out, renewals add rows), so it has its own, much larger cap (agentvault2-41, measured: under the
# certificate cap a list stopped verifying at 39 licences and revocation failed open across the network)
CERT_PARSE_MAX = 16384
LIST_PARSE_MAX = 8 * 1024 * 1024
# a signed list may be dated this far ahead of this registry's clock (clock skew between issuer and reader) and no more:
# a copy kept with a later time would make every honest list after it look older until real time caught up
LIST_FUTURE_SKEW_SECONDS = 300


def parse_jws(jws: str, *, max_len: int = CERT_PARSE_MAX) -> Tuple[Dict[str, Any], Dict[str, Any], bytes, bytes]:
    """(header, payload, signing_input, signature). Raises ValueError naming WHY: too long, or malformed."""
    if not isinstance(jws, str):
        raise ValueError("not a compact JWS (not a string)")
    if len(jws) > max_len:
        raise ValueError(f"too long: {len(jws)} characters, the limit for this kind is {max_len}")
    if jws.count(".") != 2:
        raise ValueError("not a compact JWS")
    h_b64, p_b64, s_b64 = jws.split(".")
    try:
        header = json.loads(_b64u_dec(h_b64))
        payload = json.loads(_b64u_dec(p_b64))
        sig = _b64u_dec(s_b64)
    except Exception as exc:  # noqa: BLE001 — every decode failure is the same verdict: malformed
        raise ValueError(f"malformed JWS: {type(exc).__name__}") from exc
    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise ValueError("JWS header or payload is not an object")
    if header.get("alg") != "EdDSA":
        raise ValueError(f"unsupported alg {header.get('alg')!r}")
    return header, payload, (h_b64 + "." + p_b64).encode("ascii"), sig


def verify_jws(jws: str, jwk: Dict[str, Any], *, max_len: int = CERT_PARSE_MAX) -> bool:
    try:
        header, _payload, signing_input, sig = parse_jws(jws, max_len=max_len)
        if header.get("kid") and header.get("kid") != jwk_thumbprint(jwk):
            return False
        public_key_from_jwk(jwk).verify(sig, signing_input)
        return True
    except (ValueError, InvalidSignature):
        return False
    except Exception:  # noqa: BLE001 — a verifier never raises; an unverifiable signature is a False
        return False


def licence_hash(jws: str) -> str:
    return hashlib.sha256((jws or "").strip().encode("ascii", "replace")).hexdigest()


def short_hash(h: Optional[str]) -> Optional[str]:
    return (h[:16] if h else None)


# ---------------------------------------------------------------------------------------------------------------------
# certificates
# ---------------------------------------------------------------------------------------------------------------------

def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def _ts(d: Optional[_dt.datetime]) -> Optional[int]:
    return int(d.timestamp()) if d else None


def build_payload(*, type_: str, sub: Dict[str, Any], iss: Dict[str, Any], plan: str, network: Optional[str],
                  key: Optional[Dict[str, Any]] = None, days: Optional[int] = None,
                  now: Optional[_dt.datetime] = None, lid: Optional[str] = None) -> Dict[str, Any]:
    """The certificate payload. `sub` = {trust_domain, name, url?, spiffe?}; `iss` = {trust_domain, name, kid,
    licence (the issuer's own network certificate hash, or None for a genesis / a standalone frame)}."""
    if type_ not in TYPES:
        raise ValueError(f"unknown licence type {type_!r}")
    if not _PLAN_RE.match(plan or ""):
        raise ValueError(f"bad plan {plan!r}")
    td = normalize_trust_domain(sub.get("trust_domain"))
    if not _TD_RE.match(td):
        raise ValueError(f"bad subject trust domain {sub.get('trust_domain')!r}")
    now = now or _now()
    payload: Dict[str, Any] = {
        "kind": KIND,
        "lid": lid or str(uuid.uuid4()),
        "type": type_,
        "sub": {k: v for k, v in {
            "trust_domain": td,
            "name": str(sub.get("name") or "")[:255],
            "url": (str(sub.get("url"))[:500] if sub.get("url") else None),
            "spiffe": (str(sub.get("spiffe"))[:255] if sub.get("spiffe") else None),
        }.items() if v is not None},
        "iss": {
            "trust_domain": normalize_trust_domain(iss.get("trust_domain")),
            "name": str(iss.get("name") or "")[:255],
            "kid": str(iss.get("kid") or ""),
            "licence": iss.get("licence") or None,
        },
        "network": normalize_trust_domain(network) or None,
        "plan": plan,
        "terms": terms_version(),
        "iat": _ts(now),
        "exp": (_ts(now + _dt.timedelta(days=int(days))) if days else None),
    }
    if key is not None:
        payload["key"] = {"kty": key.get("kty"), "crv": key.get("crv"), "x": key.get("x")}
    return payload


# ---------------------------------------------------------------------------------------------------------------------
# V0685 85-B1: treaty terms and the partner certificate
# ---------------------------------------------------------------------------------------------------------------------

_TERMS_FIELDS = frozenset(("kind", "roots", "drain_sunset_seconds", "jurisdiction_rule", "dispute_forum",
                           "arbitrator_root", "valid_from", "valid_until"))
_TERMS_ROOT_FIELDS = frozenset(("trust_domain", "genesis_hash", "unit", "fx_cap_per_24h"))
_TS_MAX = 4102444800  # 2100-01-01T00:00:00Z


def _terms_ts(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} is a time, not a boolean")
    if isinstance(value, int):
        ts = value
    elif isinstance(value, str) and value.strip():
        try:
            d = _dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"{name} is neither a unix time in seconds nor an ISO 8601 time") from exc
        if d.tzinfo is None:
            raise ValueError(f"{name} names no time zone")
        ts = int(d.timestamp())
    else:
        raise ValueError(f"{name} is required: a unix time in seconds or an ISO 8601 time with a zone")
    if ts <= 0 or ts >= _TS_MAX:
        raise ValueError(f"{name} is out of range")
    return ts


def treaty_terms(raw: Any) -> Dict[str, Any]:
    """The treaty terms in their one canonical form, or ValueError naming the first thing wrong. Both roots hold the same
    document: each side normalises what its administrator gave (the two roots sorted by trust domain, the unit names in
    capitals), so both partner certificates carry the same terms hash.

      roots                 the two roots, each {trust_domain, genesis_hash (the hash of its genesis certificate), unit
                            (the name of its unit; the two must differ, the send path routes by that name),
                            fx_cap_per_24h (the cap this root sets for itself: whole units of its own unit per 24 hours)}
      drain_sunset_seconds  how long work in flight may settle after a withdrawal (default 72 hours)
      jurisdiction_rule     "host_frame": what happens on a frame is governed by that frame's own policy
      dispute_forum         "host_frame"
      arbitrator_root       null (reserved)
      valid_from, valid_until   unix seconds, or ISO 8601 times with a zone"""
    if not isinstance(raw, dict):
        raise ValueError("the terms are a JSON object")
    extra = sorted(set(raw) - _TERMS_FIELDS)
    if extra:
        raise ValueError(f"unknown terms field(s): {', '.join(extra)}")
    if raw.get("kind", TERMS_KIND) != TERMS_KIND:
        raise ValueError(f"the terms are of kind {raw.get('kind')!r}, expected {TERMS_KIND!r}")
    roots_in = raw.get("roots")
    if not isinstance(roots_in, list) or len(roots_in) != 2:
        raise ValueError("the terms name exactly two roots")
    roots: List[Dict[str, Any]] = []
    for r in roots_in:
        if not isinstance(r, dict):
            raise ValueError("each root in the terms is an object")
        extra_r = sorted(set(r) - _TERMS_ROOT_FIELDS)
        if extra_r:
            raise ValueError(f"unknown root field(s): {', '.join(extra_r)}")
        td = normalize_trust_domain(r.get("trust_domain"))
        if not _TD_RE.match(td):
            raise ValueError(f"bad root trust domain {r.get('trust_domain')!r}")
        gh = str(r.get("genesis_hash") or "").strip().lower()
        if not _HEX64_RE.match(gh):
            raise ValueError(f"the root {td} names no genesis certificate hash (64 hex characters)")
        unit = str(r.get("unit") or "").strip().upper()
        if not _UNIT_RE.match(unit):
            raise ValueError(f"the root {td} names no usable unit ({r.get('unit')!r}: 2 to 16 letters and digits)")
        cap = r.get("fx_cap_per_24h")
        if isinstance(cap, bool) or not isinstance(cap, int) or cap <= 0 or cap > FX_CAP_MAX:
            raise ValueError(f"the root {td} names no FX cap per 24 hours (a whole number from 1 to {FX_CAP_MAX})")
        roots.append({"trust_domain": td, "genesis_hash": gh, "unit": unit, "fx_cap_per_24h": cap})
    roots.sort(key=lambda x: x["trust_domain"])
    if roots[0]["trust_domain"] == roots[1]["trust_domain"]:
        raise ValueError("the two roots are one trust domain")
    if roots[0]["genesis_hash"] == roots[1]["genesis_hash"]:
        raise ValueError("the two roots name one genesis certificate")
    if roots[0]["unit"] == roots[1]["unit"]:
        raise ValueError(f"both roots name their unit {roots[0]['unit']}: the units of two roots must differ")
    sunset = raw.get("drain_sunset_seconds", DRAIN_SUNSET_DEFAULT_SECONDS)
    if isinstance(sunset, bool) or not isinstance(sunset, int) or not 0 <= sunset <= DRAIN_SUNSET_MAX_SECONDS:
        raise ValueError(f"drain_sunset_seconds is a whole number from 0 to {DRAIN_SUNSET_MAX_SECONDS}")
    for k in ("jurisdiction_rule", "dispute_forum"):
        if raw.get(k, "host_frame") != "host_frame":
            raise ValueError(f"{k} is \"host_frame\"")
    if raw.get("arbitrator_root") is not None:
        raise ValueError("arbitrator_root is reserved and must be null")
    valid_from = _terms_ts(raw.get("valid_from"), "valid_from")
    valid_until = _terms_ts(raw.get("valid_until"), "valid_until")
    if valid_until <= valid_from:
        raise ValueError("valid_until is not after valid_from")
    return {"kind": TERMS_KIND, "roots": roots, "drain_sunset_seconds": sunset, "jurisdiction_rule": "host_frame",
            "dispute_forum": "host_frame", "arbitrator_root": None, "valid_from": valid_from,
            "valid_until": valid_until}


def terms_hash(terms: Any) -> str:
    return hashlib.sha256(canonical(treaty_terms(terms))).hexdigest()


def build_partner_payload(*, partner_genesis: "Cert", terms: Dict[str, Any], iss: Dict[str, Any], network: str,
                          now: Optional[_dt.datetime] = None, lid: Optional[str] = None) -> Dict[str, Any]:
    """A partner certificate's payload. Its subject is the other root: that root's genesis trust domain, the hash of its
    genesis certificate (`partner.genesis_hash`) and its genesis key (`key`, the key that signs that root's frame
    certificates and its licence list). `partner.path_len` 0: it recognises frames of that root only, never a root that
    root recognises. Valid from and until as the terms say; `partner.terms_hash` binds the terms."""
    t = treaty_terms(terms)
    if not partner_genesis.key:
        raise ValueError("the partner's genesis certificate carries no key")
    psub = partner_genesis.payload.get("sub") or {}
    payload = build_payload(type_="partner",
                            sub={"trust_domain": partner_genesis.sub_td,
                                 "name": partner_genesis.sub_name or partner_genesis.sub_td, "url": psub.get("url")},
                            iss=iss, plan=PARTNER_PLAN, network=network, key=partner_genesis.key, days=None, now=now,
                            lid=lid)
    payload["nbf"] = t["valid_from"]
    payload["exp"] = t["valid_until"]
    payload["partner"] = {"genesis_hash": partner_genesis.hash, "terms_hash": terms_hash(t), "path_len": 0}
    return payload


@dataclass
class Cert:
    jws: str
    header: Dict[str, Any]
    payload: Dict[str, Any]
    hash: str

    @property
    def type(self) -> str:
        return str(self.payload.get("type") or "")

    @property
    def sub_td(self) -> str:
        return normalize_trust_domain((self.payload.get("sub") or {}).get("trust_domain"))

    @property
    def sub_name(self) -> str:
        return str((self.payload.get("sub") or {}).get("name") or "")

    @property
    def iss_td(self) -> str:
        return normalize_trust_domain((self.payload.get("iss") or {}).get("trust_domain"))

    @property
    def iss_licence(self) -> Optional[str]:
        v = (self.payload.get("iss") or {}).get("licence")
        return str(v).lower() if v else None

    @property
    def key(self) -> Optional[Dict[str, Any]]:
        k = self.payload.get("key")
        return k if isinstance(k, dict) else None

    @property
    def plan(self) -> str:
        return str(self.payload.get("plan") or "")

    @property
    def exp(self) -> Optional[int]:
        v = self.payload.get("exp")
        return int(v) if isinstance(v, (int, float)) else None

    @property
    def iat(self) -> Optional[int]:
        v = self.payload.get("iat")
        return int(v) if isinstance(v, (int, float)) else None

    @property
    def nbf(self) -> Optional[int]:
        v = self.payload.get("nbf")
        return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    @property
    def partner(self) -> Optional[Dict[str, Any]]:
        p = self.payload.get("partner")
        return p if isinstance(p, dict) else None


def load_cert(jws: str) -> Cert:
    """Parse (never verify) a certificate. Raises ValueError when it is not one of ours."""
    header, payload, _si, _sig = parse_jws(jws)
    if payload.get("kind") != KIND:
        raise ValueError(f"not a licence certificate (kind {payload.get('kind')!r})")
    if payload.get("type") not in TYPES:
        raise ValueError(f"unknown licence type {payload.get('type')!r}")
    return Cert(jws=jws.strip(), header=header, payload=payload, hash=licence_hash(jws))


# ---------------------------------------------------------------------------------------------------------------------
# verdicts (pure: no database, no network)
# ---------------------------------------------------------------------------------------------------------------------

@dataclass
class Verdict:
    state: str
    reason: str = ""
    hash: Optional[str] = None
    type: Optional[str] = None
    plan: Optional[str] = None
    issuer: Optional[str] = None
    network: Optional[str] = None
    expires_at: Optional[int] = None
    list_state: Optional[str] = None
    details: Dict[str, Any] = field(default_factory=dict)

    @property
    def passes(self) -> bool:
        return self.state in PASSING_STATES

    def as_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["passes"] = self.passes
        return d


# the reason a verdict carries when this frame holds no root at all (unknown_root_advice keys on it)
NO_ROOT_REASON = "no genesis certificate known"


def verify_root(root_jws: Optional[str], *, genesis_td: str, pin: str = "") -> Tuple[Optional[Cert], str]:
    """(root cert, "") when `root_jws` is a self-signed genesis certificate for `genesis_td` (and matches the pin when
    one is set), else (None, why)."""
    if not root_jws:
        return None, NO_ROOT_REASON
    try:
        root = load_cert(root_jws)
    except ValueError as exc:
        return None, f"genesis certificate unreadable: {exc}"
    if root.type != "genesis":
        return None, f"the root is a {root.type!r} certificate, not a genesis"
    if not genesis_td or root.sub_td != genesis_td or root.iss_td != genesis_td:
        return None, f"the root names {root.sub_td!r}, the network's genesis is {genesis_td or '(unset)'!r}"
    if pin and root.hash != pin:
        return None, "the genesis certificate does not match FEDERATION_GENESIS_CERT_HASH"
    if not root.key or not verify_jws(root.jws, root.key):
        return None, "the genesis certificate's self-signature does not verify"
    return root, ""


def _temporal(cert: Cert, now_ts: int) -> Optional[str]:
    if cert.iat and cert.iat > now_ts + 300:
        return "issued in the future"
    if cert.nbf is not None and cert.nbf > now_ts + 300:   # only a partner certificate carries one (its valid_from)
        return "not valid yet"
    if cert.exp is not None and cert.exp <= now_ts:
        return "expired"
    return None


# the issuer's list states, mapped EXPLICITLY (agentvault2-41's review): anything not named here is `unverified`, which
# enforce allows, so every state an issuer can publish must be listed. `superseded` = the subject was issued a newer
# licence, so the older one no longer licenses anybody.
LIST_VERDICT = {"active": "licensed", "revoked": "revoked", "superseded": "revoked", "suspended": "suspended",
                "expired": "expired"}


def _subject_key(row: Any) -> Tuple[str, str, str]:
    """One licensee: a frame is its trust domain; an operator is its frame's trust domain plus its name."""
    t = str(getattr(row, "type", "") or "")
    return (t, str(getattr(row, "sub_trust_domain", "") or ""),
            str(getattr(row, "sub_name", "") or "") if t == "operator" else "")


def _list_state(lists: Dict[str, Dict[str, Any]], issuer_td: str, cert_hash: str, now_ts: int,
                max_age: int) -> Tuple[Optional[str], str]:
    """(state from the issuer's verified list, why). None when the list is missing or stale."""
    entry = (lists or {}).get(issuer_td) or {}
    fetched = entry.get("fetched_at")
    if not entry or not isinstance(fetched, (int, float)):
        return None, f"no verified licence list from {issuer_td}"
    if now_ts - int(fetched) > max_age:
        return None, f"the licence list from {issuer_td} is {now_ts - int(fetched)} s old (max {max_age})"
    states = entry.get("states") or {}
    st = states.get(cert_hash)
    if st is None:
        return None, f"{issuer_td}'s list does not name this certificate"
    return str(st), ""


@dataclass
class PartnerRoot:
    """What this frame knows about one partner root, for evaluate() (V0685 85-B1): this network's partner certificate for
    it and that certificate's state on this network's list, this frame's opt-in, and the partner root's own list
    (already verified with the key the partner certificate names)."""
    trust_domain: str
    certificate: Optional[str] = None             # this network's partner certificate for the root (the newest listed)
    state: Optional[str] = None                   # its state on this network's list
    listed_at: Optional[int] = None               # when this network's list naming it was verified (freshness)
    opted_in_hash: Optional[str] = None           # the genesis certificate hash this frame's opt-in names; None: none
    list_states: Optional[Dict[str, str]] = None  # the partner root's own list: {certificate hash: state}
    list_generated_at: Optional[int] = None       # that list's SIGNED time: a copy can be replayed, never re-dated
    reciprocal: Optional[str] = None              # the partner root's own partner certificate for this network: its state
    held_trust_domains: frozenset = frozenset()   # this network's own trust domains here: never a partner frame's
    # V0685 85-B3: this frame's treaty with the root, from its newest opt-in row: active | draining | severed, None when
    # this frame never opted in to it
    treaty: Optional[str] = None
    terms: Optional[Dict[str, Any]] = None        # the terms this network's list carries beside the partner certificate
    opt_in_id: Optional[int] = None
    drain_started_at: Optional[int] = None
    drain_reason: Optional[str] = None
    drain_sunset_seconds: Optional[int] = None
    severed_at: Optional[int] = None
    sever_reason: Optional[str] = None
    # the trust domains the partner root's own verified list names, but its partner certificates' (its frames,
    # operators and genesis): a sever finds their rows by these, whatever their cards now say
    list_subjects: frozenset = frozenset()


def verify_partner_cert(partner_jws: Optional[str], *, root: Cert, partner_td: str) -> Tuple[Optional[Cert], str]:
    """(certificate, "") when `partner_jws` is a partner certificate this network's genesis (`root`) signed for the root
    `partner_td`, with a well-formed partner block and path length 0, else (None, why). Dates are not checked here."""
    if not partner_jws:
        return None, "no partner certificate"
    try:
        pc = load_cert(partner_jws)
    except ValueError as exc:
        return None, f"unreadable: {exc}"
    if pc.type != "partner":
        return None, f"a {pc.type} certificate, not a partner certificate"
    if pc.iss_td != root.sub_td or (pc.iss_licence and pc.iss_licence != root.hash):
        return None, f"issued by {pc.iss_td!r}, not by this network's genesis"
    if pc.sub_td != normalize_trust_domain(partner_td):
        return None, f"it names {pc.sub_td!r}, not {partner_td!r}"
    blk = pc.partner or {}
    path_len = blk.get("path_len")
    if type(path_len) is not int or path_len != 0:
        return None, "its path length is not 0"
    if not _HEX64_RE.match(str(blk.get("genesis_hash") or "")) or not _HEX64_RE.match(str(blk.get("terms_hash") or "")):
        return None, "it names no genesis certificate hash or no terms hash"
    try:
        public_key_from_jwk(pc.key or {})
    except ValueError:
        return None, "it carries no usable key"
    if not verify_jws(pc.jws, root.key or {}):
        return None, "this network's genesis signature does not verify"
    return pc, ""


_DRAIN_WHY = {
    "withdrawn": "this frame's administrator withdrew its opt-in",
    "emergency": "this frame's administrator withdrew its opt-in in an emergency",
    "root_revoked": "this network's genesis revoked its partner certificate for the root",
    "partner_revoked": "the partner root revoked its partner certificate for this network",
}


def drain_due(ctx: PartnerRoot, *, root_td: str) -> Optional[Tuple[str, str]]:
    """V0685 85-B3: (reason, sentence) when a signed act asks this frame's treaty with the root of `ctx` to drain: this
    network's list revokes its partner certificate for the root, or the partner root's own verified list revokes its
    partner certificate for this network. None otherwise: an unreachable partner, or a list past its max age, is no
    such act and changes nothing. Pure."""
    if ctx.state in ("revoked", "superseded"):
        return "root_revoked", f"{root_td}'s list says {ctx.state} for its partner certificate for {ctx.trust_domain}"
    if ctx.reciprocal in ("revoked", "superseded"):
        return "partner_revoked", (f"{ctx.trust_domain}'s list says {ctx.reciprocal} for its partner certificate for "
                                   "this network")
    return None


def drain_sentence(ctx: PartnerRoot, *, root_td: str = "") -> str:
    """V0685 85-B3: the verdict's reason while a treaty drains. Pure."""
    why = _DRAIN_WHY.get(ctx.drain_reason or "", ctx.drain_reason or "a signed act")
    since = f" since {_iso(ctx.drain_started_at)}" if ctx.drain_started_at else ""
    return (f"this frame's treaty with {ctx.trust_domain} is draining{since} ({why}): no new swap starts either way, "
            "moves already started settle")


def treaty_sunset_seconds(terms: Any, bound_terms_hash: Optional[str]) -> int:
    """V0685 85-B3: the drain sunset the treaty's terms set, when the terms this network's list carries are the ones the
    partner certificate's terms hash binds; DRAIN_SUNSET_DEFAULT_SECONDS otherwise. Pure."""
    try:
        t = treaty_terms(terms)
        if bound_terms_hash and terms_hash(t) == str(bound_terms_hash).strip().lower():
            return max(0, min(int(t["drain_sunset_seconds"]), DRAIN_SUNSET_MAX_SECONDS))
    except (ValueError, TypeError, KeyError):
        pass
    return DRAIN_SUNSET_DEFAULT_SECONDS


def ctx_sunset_seconds(ctx: Optional[PartnerRoot]) -> int:
    """The drain sunset of the treaty `ctx` describes (treaty_sunset_seconds over its terms and partner certificate)."""
    if ctx is None or not ctx.certificate:
        return DRAIN_SUNSET_DEFAULT_SECONDS
    try:
        bound = (load_cert(ctx.certificate).partner or {}).get("terms_hash")
    except ValueError:
        return DRAIN_SUNSET_DEFAULT_SECONDS
    return treaty_sunset_seconds(ctx.terms, bound)


def treaty_state_of(row: Any) -> Optional[str]:
    """V0685 85-B3: the treaty state an opt-in row records: severed once withdrawn, draining from a signed act, else
    active; None for no row."""
    if row is None:
        return None
    if getattr(row, "withdrawn_at", None) is not None or getattr(row, "severed_at", None) is not None:
        return TREATY_SEVERED
    if getattr(row, "drain_started_at", None) is not None:
        return TREATY_DRAINING
    return TREATY_ACTIVE


def start_drain(row: Any, reason: str, sunset_seconds: Optional[int], *, by: Optional[int] = None,
                note: Optional[str] = None, now: Optional[_dt.datetime] = None) -> bool:
    """V0685 85-B3: an active opt-in row begins to drain (True); a row already draining or withdrawn is left as it is
    (False). The sunset is clamped to 0..DRAIN_SUNSET_MAX_SECONDS (the default when None)."""
    if treaty_state_of(row) != TREATY_ACTIVE:
        return False
    s = DRAIN_SUNSET_DEFAULT_SECONDS if sunset_seconds is None else int(sunset_seconds)
    row.drain_started_at = now or _now()
    row.drain_reason = reason if reason in DRAIN_REASONS else "withdrawn"
    row.drain_sunset_seconds = max(0, min(s, DRAIN_SUNSET_MAX_SECONDS))
    row.drain_by = by
    row.drain_note = (note or "")[:240] or None
    return True


def _partner_verdict(cert: Cert, v: Verdict, *, ptd: str, root: Cert, ctx: Optional[PartnerRoot], now_ts: int,
                     max_age: int) -> Verdict:
    """The verdict about a certificate of another root this network may hold a treaty with: `partner` only when this
    network's partner certificate for that root verifies, is in date and active on this network's fresh list, this frame
    opted in to that root, the presented certificate is signed by the key the partner certificate names (a frame
    certificate that root issued, or that root's own genesis certificate), and the partner root's own list, fresh by its
    signed time, says active. A certificate of a root the partner recognises never reaches here: only this network's own
    partner certificates name a key, so the path has length 0.

    V0685 85-B3: this frame's treaty with the root decides first. Severed: `revoked`. Draining, or active while a signed
    act asks it to drain (drain_due): DRAINING once the certificate itself verifies, whatever the lists' freshness. Never
    opted in: `revoked` when this network's list revokes the partner certificate, else `invalid`."""
    v.details["partner_root"] = ptd
    v.issuer = ptd
    if ctx is None or not ctx.certificate:
        v.state, v.reason = "invalid", f"issued by {ptd!r}, a root this network holds no partner certificate for"
        return v
    pc, why = verify_partner_cert(ctx.certificate, root=root, partner_td=ptd)
    if pc is None:
        v.state, v.reason = "invalid", f"this network's partner certificate for {ptd} does not verify: {why}"
        return v
    blk = pc.partner or {}
    v.details["treaty"] = pc.hash
    v.details["terms_hash"] = blk.get("terms_hash")
    if ctx.reciprocal is not None:
        v.details["reciprocal"] = ctx.reciprocal
    st = ctx.state
    # a context that names an opt-in and records no treaty state is an active treaty (partner_roots records one)
    treaty = ctx.treaty if ctx.treaty is not None else (TREATY_ACTIVE if ctx.opted_in_hash else None)
    if treaty is not None:
        v.details["treaty_state"] = treaty
    if treaty == TREATY_SEVERED:
        # V0685 85-B3: a severed treaty is over on this frame: the root's frames read revoked until a new opt-in
        v.state, v.reason = "revoked", (f"this frame's treaty with {ptd} is severed"
                                        + (f" ({ctx.sever_reason})" if ctx.sever_reason else ""))
        return v
    if treaty is None:
        if st in ("revoked", "superseded"):
            # a revocation is final: it holds however old the list that said so
            v.state, v.reason = "revoked", f"{root.sub_td}'s list says {st} for its partner certificate for {ptd}"
            return v
        # this frame's own setting decides before any list's freshness: a frame that never opted in refuses the root's
        # frames whatever its copy of a list says or how old it is
        v.state, v.reason = "invalid", f"this frame has not opted in to {ptd}"
        return v
    if ctx.opted_in_hash != blk.get("genesis_hash"):
        v.state, v.reason = "invalid", f"this frame's opt-in names another genesis certificate for {ptd}"
        return v
    # V0685 85-B3: a treaty that drains (or that a signed act asks to drain: the cycle records it) admits the root's
    # frames as DRAINING once their certificate verifies; no list's freshness or state is asked any more
    draining = drain_sentence(ctx, root_td=root.sub_td) if treaty == TREATY_DRAINING else None
    if draining is None and treaty == TREATY_ACTIVE:
        due = drain_due(ctx, root_td=root.sub_td)
        draining = due[1] if due else None
    if draining is None:
        if ctx.listed_at is None or now_ts - int(ctx.listed_at) > max_age:
            v.reason = f"{root.sub_td}'s list is not fresh: the state of its partner certificate for {ptd} cannot be read"
            return v
        if st != "active":
            v.state = LIST_VERDICT.get(str(st), "unverified") if st else "unverified"
            v.reason = (f"{root.sub_td}'s list says {st} for its partner certificate for {ptd}" if st
                        else f"{root.sub_td}'s list does not name its partner certificate for {ptd}")
            return v
    t = _temporal(pc, now_ts)
    if t:
        v.state, v.reason = "invalid", f"this network's partner certificate for {ptd} is {t}"
        return v
    if cert.type == "genesis":
        if cert.hash != blk.get("genesis_hash") or cert.sub_td != ptd or cert.iss_td != ptd:
            v.state, v.reason = "invalid", f"not the genesis certificate of {ptd} the partner certificate names"
            return v
        if not cert.key or jwk_thumbprint(cert.key) != jwk_thumbprint(pc.key or {}):
            v.state, v.reason = "invalid", f"the genesis certificate of {ptd} carries another key than the partner certificate names"
            return v
    elif cert.iss_licence and cert.iss_licence != blk.get("genesis_hash"):
        v.state, v.reason = "invalid", f"issued under another genesis certificate of {ptd} than the partner certificate names"
        return v
    if cert.sub_td == root.sub_td:
        v.state, v.reason = "invalid", f"a certificate of {ptd} naming this network's genesis trust domain"
        return v
    if cert.sub_td in (ctx.held_trust_domains or ()):
        # a trust domain this network holds (a frame row here, or this network's list) is never a partner root's frame
        v.details["held_trust_domain"] = cert.sub_td
        v.state, v.reason = "invalid", (f"a certificate of {ptd} naming {cert.sub_td}, a trust domain this network holds "
                                        "(an ACTIVE frame row here, or this network's list names it)")
        return v
    if not verify_jws(cert.jws, pc.key or {}):
        v.state, v.reason = "invalid", f"the signature of {ptd}'s genesis does not verify"
        return v
    t = _temporal(cert, now_ts)
    if t:
        v.state, v.reason = ("expired" if t == "expired" else "invalid"), t
        return v
    if draining is not None:
        # the partner root's own list still decides about its frame when it names it in another state than active
        lst = (ctx.list_states or {}).get(cert.hash)
        if lst is not None and lst != "active":
            v.list_state = lst
            v.state, v.reason = LIST_VERDICT.get(lst, "unverified"), f"{ptd}'s list says {lst}"
            return v
        v.state, v.reason = DRAINING, draining
        return v
    if ctx.list_states is None or ctx.list_generated_at is None:
        v.reason = f"no verified licence list from {ptd}"
        return v
    age = now_ts - int(ctx.list_generated_at)
    if age < -LIST_FUTURE_SKEW_SECONDS:
        v.reason = f"{ptd}'s licence list is signed {-age} s in the future"
        return v
    if age > max_age:
        v.reason = f"{ptd}'s licence list was signed {age} s ago (max {max_age})"
        return v
    lst = ctx.list_states.get(cert.hash)
    v.list_state = lst
    if lst is None:
        v.reason = f"{ptd}'s list does not name this certificate"
        return v
    if lst != "active":
        v.state = LIST_VERDICT.get(lst, "unverified")
        v.reason = f"{ptd}'s list says {lst}"
        return v
    v.state = PARTNER
    v.reason = (f"a {'genesis' if cert.type == 'genesis' else 'frame'} certificate of the partner root {ptd}, active on "
                f"its list; partner certificate {pc.hash[:16]} active on {root.sub_td}'s list; this frame opted in")
    return v


def evaluate(cert_jws: Optional[str], chain: Optional[List[str]], *, expect_trust_domain: str, root_jws: Optional[str],
             genesis_td: str, pin: str = "", lists: Optional[Dict[str, Dict[str, Any]]] = None,
             now_ts: Optional[int] = None, max_age: Optional[int] = None,
             partners: Optional[Dict[str, PartnerRoot]] = None) -> Verdict:
    """The verdict about a NETWORK licence presented for `expect_trust_domain` (a frame's own certificate, or the frame
    certificate an operator rides). `lists` maps an issuer trust domain to {"fetched_at": ts, "states": {hash: state}}
    for lists whose signature was already verified. `partners` maps a partner root's genesis trust domain to what this
    frame knows about it (V0685 85-B1): a certificate of such a root is judged by _partner_verdict, every other
    certificate of another root stays `invalid`. Never raises."""
    now_ts = int(now_ts if now_ts is not None else _now().timestamp())
    max_age = int(max_age if max_age is not None else list_max_age_seconds())
    expect = normalize_trust_domain(expect_trust_domain)
    if not cert_jws:
        return Verdict("unlicensed", "no network licence presented")
    try:
        cert = load_cert(cert_jws)
    except ValueError as exc:
        return Verdict("invalid", str(exc))
    v = Verdict("unverified", hash=cert.hash, type=cert.type, plan=cert.plan, issuer=cert.iss_td,
                network=normalize_trust_domain(cert.payload.get("network")) or None, expires_at=cert.exp)
    if cert.type not in ("genesis", "frame"):
        v.state, v.reason = "invalid", f"a {cert.type} certificate is not a network licence"
        return v
    if cert.sub_td != expect:
        v.state, v.reason = "invalid", f"the certificate names {cert.sub_td!r}, the peer is {expect!r}"
        return v
    root, why = verify_root(root_jws, genesis_td=genesis_td, pin=pin)
    if root is None:
        v.reason = why
        return v
    if cert.type == "genesis":
        if cert.hash != root.hash:
            if partners and cert.sub_td != root.sub_td and cert.sub_td in partners:
                return _partner_verdict(cert, v, ptd=cert.sub_td, root=root, ctx=partners.get(cert.sub_td),
                                        now_ts=now_ts, max_age=max_age)
            v.state, v.reason = "invalid", "a second genesis certificate: only the network's pinned root is a genesis"
            return v
        v.state, v.reason = "genesis", "the network's root"
        return v
    # a frame certificate: issued by the genesis, signed by the root's key
    if cert.iss_td != root.sub_td or (cert.iss_licence and cert.iss_licence != root.hash):
        if partners and cert.iss_td != root.sub_td and cert.iss_td in partners:
            return _partner_verdict(cert, v, ptd=cert.iss_td, root=root, ctx=partners.get(cert.iss_td),
                                    now_ts=now_ts, max_age=max_age)
        v.state, v.reason = "invalid", f"issued by {cert.iss_td!r}, not by the network's genesis"
        return v
    if not verify_jws(cert.jws, root.key or {}):
        v.state, v.reason = "invalid", "the genesis signature does not verify"
        return v
    t = _temporal(cert, now_ts)
    if t:
        v.state, v.reason = ("expired" if t == "expired" else "invalid"), t
        return v
    st, why = _list_state(lists or {}, root.sub_td, cert.hash, now_ts, max_age)
    v.list_state = st
    if st is None:
        v.reason = why
        return v
    v.state = LIST_VERDICT.get(st, "unverified")
    v.reason = (f"signed by {root.sub_td}, active on its list" if st == "active"
                else f"{root.sub_td}'s list says {st}" + (" (a newer licence replaced it)" if st == "superseded" else ""))
    return v


def evaluate_operator(op_jws: Optional[str], *, frame_cert_jws: Optional[str], frame_td: str,
                      lists: Optional[Dict[str, Dict[str, Any]]] = None, now_ts: Optional[int] = None,
                      max_age: Optional[int] = None) -> Verdict:
    """The verdict about an OPERATOR licence: it must be signed by the key its frame's network certificate carries, and
    the frame's own list decides its state. A standalone frame holds no network certificate, so nobody outside it can
    check its operators' signatures: that verdict is `unverified`, never a guess."""
    now_ts = int(now_ts if now_ts is not None else _now().timestamp())
    max_age = int(max_age if max_age is not None else list_max_age_seconds())
    if not op_jws:
        return Verdict("unlicensed", "no operator licence presented")
    try:
        op = load_cert(op_jws)
    except ValueError as exc:
        return Verdict("invalid", str(exc))
    v = Verdict("unverified", hash=op.hash, type=op.type, plan=op.plan, issuer=op.iss_td, expires_at=op.exp,
                network=normalize_trust_domain(op.payload.get("network")) or None)
    if op.type != "operator":
        v.state, v.reason = "invalid", f"a {op.type} certificate is not an operator licence"
        return v
    ftd = normalize_trust_domain(frame_td)
    if op.sub_td != ftd or op.iss_td != ftd:
        v.state, v.reason = "invalid", f"the operator licence names {op.sub_td!r} / issuer {op.iss_td!r}, the frame is {ftd!r}"
        return v
    if not frame_cert_jws:
        v.reason = "the issuing frame holds no network certificate carrying its key"
        return v
    try:
        frame = load_cert(frame_cert_jws)
    except ValueError as exc:
        v.reason = f"the frame's certificate is unreadable: {exc}"
        return v
    if not frame.key or not verify_jws(op.jws, frame.key):
        v.state, v.reason = "invalid", "the frame's signature does not verify"
        return v
    t = _temporal(op, now_ts)
    if t:
        v.state, v.reason = ("expired" if t == "expired" else "invalid"), t
        return v
    st, why = _list_state(lists or {}, ftd, op.hash, now_ts, max_age)
    v.list_state = st
    if st is None:
        v.reason = why
        return v
    v.state = LIST_VERDICT.get(st, "unverified")
    v.reason = f"signed by {ftd}, {st} on its list"
    return v


def verify_list(list_jws: str, issuer_jwk: Dict[str, Any], *, issuer_td: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """(payload, "") when `list_jws` is a licence list signed by `issuer_jwk` naming `issuer_td`, else (None, why)."""
    try:
        header, payload, _si, _sig = parse_jws(list_jws, max_len=LIST_PARSE_MAX)
    except ValueError as exc:
        return None, str(exc)
    if payload.get("kind") != LIST_KIND:
        return None, f"not a licence list (kind {payload.get('kind')!r})"
    if normalize_trust_domain((payload.get("issuer") or {}).get("trust_domain")) != normalize_trust_domain(issuer_td):
        return None, "the list names another issuer"
    if not verify_jws(list_jws, issuer_jwk, max_len=LIST_PARSE_MAX):
        return None, "the list's signature does not verify"
    return payload, ""


def list_subjects(list_payload: Dict[str, Any]) -> frozenset:
    """V0685 85-B3: every trust domain a list names but those of its partner certificates. Pure."""
    out = set()
    for item in (list_payload or {}).get("licences") or []:
        if isinstance(item, dict) and item.get("type") != PARTNER:
            td = normalize_trust_domain(str(item.get("sub_trust_domain") or ""))
            if td:
                out.add(td)
    return frozenset(out)


def list_states(list_payload: Dict[str, Any]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for item in list_payload.get("licences") or []:
        if isinstance(item, dict) and item.get("hash"):
            out[str(item["hash"]).lower()] = str(item.get("state") or "")
    return out


# ---------------------------------------------------------------------------------------------------------------------
# storage (async; the routes and the sync worker call these)
# ---------------------------------------------------------------------------------------------------------------------

async def get_or_create_key(db) -> Tuple[Any, Ed25519PrivateKey]:
    """(row, private key) of this registry's active licence-signing key, minted on first use. The private half is
    encrypted with the registry-card keystore's scheme (and refused in plaintext where that keystore refuses)."""
    from sqlalchemy import select
    from .. import models
    from .registry_card_keystore import _decrypt_pem, _encrypt_pem

    row = (await db.execute(
        select(models.FederationLicenceKey)
        .where(models.FederationLicenceKey.retired_at.is_(None))
        .order_by(models.FederationLicenceKey.id.desc())
        .limit(1)
    )).scalar_one_or_none()
    if row is not None:
        pem = _decrypt_pem(row.private_pem_encrypted)
        return row, serialization.load_pem_private_key(pem.encode("utf-8"), password=None)
    priv = Ed25519PrivateKey.generate()
    pem = priv.private_bytes(
        encoding=serialization.Encoding.PEM, format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    jwk = public_jwk_of(priv)
    row = models.FederationLicenceKey(kid=jwk_thumbprint(jwk), public_jwk=jwk, private_pem_encrypted=_encrypt_pem(pem))
    db.add(row)
    await db.flush()
    logger.info("[fedlicence] minted this registry's licence-signing key kid=%s", row.kid)
    return row, priv


async def get_certs(db, role: str) -> List[Any]:
    from sqlalchemy import select
    from .. import models
    return list((await db.execute(
        select(models.FederationLicenceCert)
        .where(models.FederationLicenceCert.role == role)
        .order_by(models.FederationLicenceCert.id.desc())
    )).scalars().all())


async def get_cert(db, role: str) -> Optional[Any]:
    """The newest certificate in `role` that is not revoked (held / held_operator / root are one-per-registry)."""
    for row in await get_certs(db, role):
        if row.state not in ("revoked", "replaced"):
            return row
    return None


async def store_cert(db, cert: Cert, *, role: str, chain: Optional[List[str]] = None, state: str = "active",
                     created_by: Optional[int] = None) -> Any:
    """Insert (or refresh) the row for (cert.hash, role). A held/held_operator/root cert REPLACES the previous one in
    that role (the old row is marked `replaced`, never deleted)."""
    from sqlalchemy import select
    from .. import models
    existing = (await db.execute(
        select(models.FederationLicenceCert).where(
            models.FederationLicenceCert.hash == cert.hash, models.FederationLicenceCert.role == role,
        )
    )).scalar_one_or_none()
    if role in ("held", "held_operator", "root"):
        for other in await get_certs(db, role):
            if other.hash != cert.hash and other.state not in ("revoked", "replaced"):
                other.state, other.state_reason = "replaced", f"replaced by {cert.hash[:16]}"
    if existing is not None:
        existing.chain = list(chain or existing.chain or [])
        if existing.state == "replaced":
            existing.state, existing.state_reason = state, None
        await db.flush()
        return existing
    p = cert.payload
    sub = p.get("sub") or {}
    row = models.FederationLicenceCert(
        hash=cert.hash, role=role, lid=str(p.get("lid") or "")[:36], type=cert.type,
        sub_trust_domain=cert.sub_td, sub_name=cert.sub_name[:255] or cert.sub_td,
        sub_url=(str(sub.get("url"))[:500] if sub.get("url") else None),
        iss_trust_domain=cert.iss_td, network=(normalize_trust_domain(p.get("network")) or None),
        plan=cert.plan, issued_at=_dt.datetime.fromtimestamp(cert.iat or 0, _dt.timezone.utc),
        expires_at=(_dt.datetime.fromtimestamp(cert.exp, _dt.timezone.utc) if cert.exp else None),
        state=state, jws=cert.jws, chain=list(chain or []), created_by=created_by,
    )
    db.add(row)
    await db.flush()
    return row


def cert_row_brief(row: Any) -> Dict[str, Any]:
    return {
        "hash": row.hash, "role": row.role, "lid": row.lid, "type": row.type,
        "sub_trust_domain": row.sub_trust_domain, "sub_name": row.sub_name, "sub_url": row.sub_url,
        "issuer": row.iss_trust_domain, "network": row.network, "plan": row.plan,
        "issued_at": row.issued_at.isoformat() if row.issued_at else None,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "state": row.state, "state_reason": row.state_reason,
        "checked_at": row.checked_at.isoformat() if row.checked_at else None,
    }


async def issued_list_jws(db, *, public_name: str) -> Tuple[str, Dict[str, Any]]:
    """The signed list of every certificate this registry issued (its revocation source). (jws, payload)."""
    key_row, priv = await get_or_create_key(db)
    rows = await get_certs(db, "issued")
    payload = {
        "kind": LIST_KIND,
        "issuer": {"trust_domain": local_trust_domain(), "name": public_name, "kid": key_row.kid},
        "generated_at": int(_now().timestamp()),
        "licences": [{
            "hash": r.hash, "lid": r.lid, "type": r.type, "sub_trust_domain": r.sub_trust_domain,
            "sub_name": r.sub_name, "plan": r.plan,
            "iat": _ts(r.issued_at), "exp": _ts(r.expires_at),
            "state": ("expired" if (r.expires_at and r.expires_at <= _now() and r.state == "active") else r.state),
            "updated_at": _ts(r.updated_at),
            # V0685 85-B1: a partner certificate rides its own entry, with its terms: a frame of this network reads the
            # partner root's key from it, and a frame of the partner root the terms this network agreed to
            **({"certificate": r.jws, "terms": r.terms} if r.type == PARTNER else {}),
        } for r in rows],
    }
    return sign_jws(payload, priv, kid=key_row.kid, typ=LIST_TYP), payload


async def issue(db, *, type_: str, sub: Dict[str, Any], plan: str, days: Optional[int], public_name: str,
                created_by: Optional[int] = None, regulator: Optional[Dict[str, Any]] = None) -> Tuple[Any, Cert]:
    """Issue a certificate signed by THIS registry's licence key. Rules:
       genesis   only where this registry's trust domain IS the configured genesis, self-issued, once
       frame     only by the genesis (it holds the network's root)
       operator  by any frame, for a subject in its OWN trust domain, under its own operator policy
    V0671 71-RG1: a frame licence may carry the regulator role (`regulator`, services/regulator_role.py), signed by the genesis
    only after the authority's own binding verifies; no other licence carries it.
    Returns (row, cert). Raises ValueError with the refusal sentence (regulator_role.RoleRefusal, a ValueError, carries its status)."""
    if regulator is not None and type_ != "frame":
        raise ValueError("only a frame licence carries the regulator role: the genesis signs it, never a frame for its operators")
    local_td = local_trust_domain()
    gtd = genesis_trust_domain()
    key_row, priv = await get_or_create_key(db)
    held = await get_cert(db, "held")
    held_hash = held.hash if held is not None else None
    if type_ == "genesis":
        if not gtd or gtd != local_td:
            raise ValueError(f"this registry ({local_td}) is not the configured genesis "
                             f"(FEDERATION_GENESIS_TRUST_DOMAIN={gtd or 'unset'})")
        existing_root = await get_cert(db, "root")
        if existing_root is not None and existing_root.type == "genesis" and existing_root.sub_trust_domain == local_td:
            raise ValueError(f"this registry already holds its genesis certificate {existing_root.hash[:16]}; "
                             "a second genesis would split the network")
        sub = {"trust_domain": local_td, "name": public_name, "url": sub.get("url")}
        payload = build_payload(type_="genesis", sub=sub, iss={"trust_domain": local_td, "name": public_name,
                                                              "kid": key_row.kid, "licence": None},
                                plan="genesis", network=local_td, key=key_row.public_jwk, days=None)
    elif type_ == "frame":
        root = await get_cert(db, "root")
        if not gtd or gtd != local_td or root is None or root.sub_trust_domain != local_td:
            raise ValueError("only the network's genesis issues frame licences, and this registry is not it "
                             "(or has not self-issued its genesis certificate yet)")
        sub_td = normalize_trust_domain(sub.get("trust_domain"))
        if sub_td == local_td:
            raise ValueError("a frame licence names another trust domain; the genesis holds its own genesis certificate")
        if plan not in NETWORK_PLANS or plan == "genesis":
            raise ValueError(f"plan must be one of {sorted(p for p in NETWORK_PLANS if p != 'genesis')}")
        subject_key = sub.get("key")
        if not isinstance(subject_key, dict):
            raise ValueError("a frame licence carries the frame's licence-signing public key (sub.key, an Ed25519 JWK); "
                             "read it from the frame's GET /api/v1/admin/federation/licence/status or its public "
                             "/.well-known/federation-licence.json")
        public_key_from_jwk(subject_key)  # raises ValueError on a bad key
        payload = build_payload(type_="frame", sub=sub, iss={"trust_domain": local_td, "name": public_name,
                                                            "kid": key_row.kid, "licence": root.hash},
                                plan=plan, network=local_td, key=subject_key,
                                days=(days if days is not None else NETWORK_PLANS.get(plan)))
        if regulator is not None:
            from . import regulator_role
            payload["roles"] = await regulator_role.signed_claim(regulator, trust_domain=sub_td, licence_key=subject_key)
    elif type_ == "operator":
        sub_td = normalize_trust_domain(sub.get("trust_domain") or local_td)
        if sub_td != local_td:
            raise ValueError(f"an operator licence names this frame's own trust domain ({local_td}); "
                             f"{sub_td!r} is another network")
        pol = operator_policy()
        payload = build_payload(type_="operator", sub={**sub, "trust_domain": local_td},
                                iss={"trust_domain": local_td, "name": public_name, "kid": key_row.kid,
                                     "licence": held_hash},
                                plan=(plan or pol["plan"]),
                                network=(held.network if held is not None else None),
                                days=(days if days is not None else pol["days"]))
    else:
        raise ValueError(f"unknown licence type {type_!r}")
    jws = sign_jws(payload, priv, kid=key_row.kid)
    if len(jws) >= MAX_JWS_LEN:
        # every peer's card validator refuses a WHOLE card holding a string over 2048 characters, and the certificate
        # rides on the licensee's card: a longer one would take the licensee off every peer's map
        raise ValueError(f"the certificate would be {len(jws)} characters, over the {MAX_JWS_LEN} a card may carry; "
                         "shorten the name or url")
    cert = load_cert(jws)
    if type_ in ("frame", "operator"):
        # agentvault2-41's review: one subject holds ONE live licence. A renewal or a plan change retires the older
        # ones, or revoking the current licence would leave an older, still-active one licensing the subject.
        _new_key = (type_, cert.sub_td, cert.sub_name if type_ == "operator" else "")
        for older in await get_certs(db, "issued"):
            if _subject_key(older) == _new_key and older.state in ("active", "suspended"):
                older.state, older.state_reason = "superseded", f"superseded by {cert.hash[:16]}"
    row = await store_cert(db, cert, role="issued", created_by=created_by)
    if type_ == "genesis":
        await store_cert(db, cert, role="root", created_by=created_by)
        await store_cert(db, cert, role="held", created_by=created_by)
    logger.info("[fedlicence] issued %s licence %s to %s (%s) plan=%s", type_, cert.hash[:16],
                cert.sub_td, cert.sub_name, cert.plan)
    return row, cert


async def set_issued_state(db, cert_hash: str, state: str, reason: str) -> Any:
    """Revoke, suspend or reinstate. A revoke or a suspend acts on the SUBJECT (agentvault2-41's review, measured): every
    licence this registry issued to that frame (an operator: that frame's operator of that name) that could still
    license it, so an older certificate cannot stand in for the one revoked. A reinstate lifts only the named licence's
    suspension (a superseded or revoked licence stays so)."""
    if state not in ("active", "suspended", "revoked"):
        raise ValueError("state must be active, suspended or revoked")
    h = (cert_hash or "").strip().lower()
    issued = await get_certs(db, "issued")
    row = next((r for r in issued if r.hash == h), None)
    if row is None:
        raise LookupError("no certificate with that hash was issued here")
    if row.type == "genesis":
        raise ValueError("the genesis certificate is the network's root; it is not suspended or revoked from a list")
    if row.state == "revoked" and state != "revoked":
        raise ValueError("a revoked licence stays revoked; issue a new one")
    if state == "active" and row.state == "superseded":
        raise ValueError("a superseded licence stays superseded; the subject's newer licence is the live one")
    why = (reason or "")[:240] or None
    if state == "active":
        row.state, row.state_reason = "active", why
    else:
        key = _subject_key(row)
        for r in issued:
            if _subject_key(r) != key:
                continue
            if state == "revoked" and r.state != "revoked":
                r.state, r.state_reason = "revoked", why
            elif state == "suspended" and r.state == "active":
                r.state, r.state_reason = "suspended", why
    await db.flush()
    return row


# ---------------------------------------------------------------------------------------------------------------------
# the card block, the ETag token
# ---------------------------------------------------------------------------------------------------------------------

def _iso(ts: Optional[int]) -> Optional[str]:
    return _dt.datetime.fromtimestamp(ts, _dt.timezone.utc).isoformat() if ts else None


async def active_key_jwk(db) -> Optional[Dict[str, Any]]:
    """This registry's licence-signing public key, when one exists (read only: the card build never mints)."""
    from sqlalchemy import select
    from .. import models
    row = (await db.execute(
        select(models.FederationLicenceKey)
        .where(models.FederationLicenceKey.retired_at.is_(None))
        .order_by(models.FederationLicenceKey.id.desc()).limit(1)
    )).scalar_one_or_none()
    return dict(row.public_jwk) if row is not None else None


async def stated_genesis(db: Any = None) -> Tuple[Optional[str], Optional[str]]:
    """V0681 80-OG: the genesis this registry's /public/registry-config states, the anchor a console checks a regulator's licence
    against (the console's services/regulator/licenceAnchor.readGenesisAnchor: the card's Verify door, its plates, the regulator pages).
    The network this registry is configured with (FEDERATION_GENESIS_TRUST_DOMAIN, FEDERATION_GENESIS_CERT_HASH) when set; else, on a
    cloud operator (OPERATOR_DID), the root it already follows: the genesis certificate its parent handed over, which install_from_parent
    verified and stored as `root` (its trust domain, and its hash as the pin). A READ for the console only: configured(), the licence sync
    worker and every verdict keep reading the env (genesis_trust_domain), so nothing on the server starts judging peers. (None, None) when
    neither names one, or the table cannot be read."""
    gtd = genesis_trust_domain()
    if gtd:
        return gtd, (genesis_cert_pin() or None)
    if not (os.getenv("OPERATOR_DID") or "").strip():
        return None, None
    try:
        if db is not None:
            root = await get_cert(db, "root")
        else:
            from ..database import get_db_context
            async with get_db_context() as own:
                root = await get_cert(own, "root")
    except Exception as e:  # noqa: BLE001 - the public config must answer; no anchor is stated then, as before
        logger.warning("[FEDLICENCE] the root this operator follows could not be read for the public config (%s)", e)
        return None, None
    if root is None or str(getattr(root, "type", "") or "") != "genesis":
        return None, None
    return (normalize_trust_domain(getattr(root, "sub_trust_domain", "")) or None), (str(getattr(root, "hash", "") or "").lower() or None)


def configured() -> bool:
    """A network is configured here (a genesis trust domain named, or licensing switched on). Without it and without a
    held licence, the CARD carries no licence block at all: a frame on an image that knows licences, in a network that
    has not held its genesis ceremony yet, must not read "standalone" on its card."""
    return bool(genesis_trust_domain()) or licence_mode() != "off"


async def card_block(db, *, is_operator: bool, for_card: bool = False) -> Optional[Dict[str, Any]]:
    """`federation.licence`, DERIVED at card-build time from the certificates this registry holds and the verdict its
    own sync worker last reached about them. Never read from the operator-editable card JSON (the admin PUT model has
    no key for it). A frame shows its own network licence; an operator shows the network licence of the frame it rides
    AND its own operator licence. `for_card`: None when no network is configured and nothing is held (the card then
    carries no block); the public route always answers, with the frame's key, so a genesis can issue it a licence."""
    held = await get_cert(db, "held")
    root = await get_cert(db, "root")
    if for_card and held is None and not configured() and (not is_operator or await get_cert(db, "held_operator") is None):
        return None
    block: Dict[str, Any] = {
        "state": "unlicensed",
        "hash": None,
        "network": genesis_trust_domain() or None,
        "issuer": None,
        "plan": None,
        "expires_at": None,
        "certificate": None,
        "chain": [],
        "checked_at": None,
        "reason": "holds no network licence",
    }
    if held is not None:
        block.update({
            "state": held.state if held.state in VERDICT_STATES else "unverified",
            "hash": held.hash,
            "network": held.network or block["network"],
            "issuer": held.iss_trust_domain,
            "plan": held.plan,
            "expires_at": held.expires_at.isoformat() if held.expires_at else None,
            "certificate": held.jws,
            "chain": [c for c in (held.chain or []) if isinstance(c, str)][:2],
            "checked_at": held.checked_at.isoformat() if held.checked_at else None,
            "reason": (held.state_reason or "")[:240],
        })
        if held.type == "genesis" and root is not None and root.hash == held.hash:
            block["state"], block["chain"] = "genesis", []
    if is_operator:
        op = await get_cert(db, "held_operator")
        block["operator"] = None if op is None else {
            "state": op.state if op.state in VERDICT_STATES else "unverified",
            "hash": op.hash, "issuer": op.iss_trust_domain, "plan": op.plan,
            "expires_at": op.expires_at.isoformat() if op.expires_at else None,
            "certificate": op.jws,
            "checked_at": op.checked_at.isoformat() if op.checked_at else None,
        }
    else:
        block["key"] = await active_key_jwk(db)
        block["operator_policy"] = operator_policy()
        # V0685 85-B3: the treaties this registry is party to; neither key on a registry that holds none. Read in a
        # savepoint, so a failed read costs neither the block nor the rest of the card's reads
        try:
            async with db.begin_nested():
                treaties = await card_treaties(db)
                opt_ins = await card_opt_ins(db)
            if treaties:
                block["treaties"] = treaties
            if opt_ins:
                block["partner_opt_ins"] = opt_ins
        except Exception as exc:  # noqa: BLE001 - the treaty keys never cost the licence block
            logger.warning("[fedlicence] the treaty keys of the card could not be built: %s", type(exc).__name__)
    return block


async def card_treaties(db) -> List[Dict[str, Any]]:
    """V0685 85-B3: on the genesis, each partner certificate it issued: the partner root, the certificate's hash, the
    hash of the terms it binds and its state on the genesis's own list. Empty elsewhere."""
    gtd = genesis_trust_domain()
    if not gtd or local_trust_domain() != gtd:
        return []
    states = await own_issued_states(db)
    out = []
    for r in await get_certs(db, "issued"):
        if r.type != PARTNER or not r.sub_trust_domain:
            continue
        try:
            th = terms_hash(treaty_terms(r.terms))
        except (ValueError, TypeError, KeyError):
            th = None
        out.append({"partner_root": normalize_trust_domain(r.sub_trust_domain), "hash": r.hash, "terms_hash": th,
                    "state": states.get(r.hash, r.state)})
    return sorted(out, key=lambda e: (e["partner_root"], e["hash"] or ""))


async def card_opt_ins(db) -> List[Dict[str, Any]]:
    """V0685 85-B3: this frame's treaty with each partner root it ever opted in to (its newest opt-in): the root, the
    genesis certificate it accepts, the treaty's state and since when."""
    out = []
    for td, r in sorted((await newest_opt_ins(db)).items()):
        state = treaty_state_of(r)
        since = {TREATY_ACTIVE: r.opted_in_at, TREATY_DRAINING: r.drain_started_at,
                 TREATY_SEVERED: (r.severed_at or r.withdrawn_at)}.get(state)
        out.append({"partner_root": td, "genesis_hash": r.partner_genesis_hash, "state": state,
                    "since": since.isoformat() if since is not None else None})
    return out


def etag_token(block: Optional[Dict[str, Any]]) -> str:
    """The licence's share of the card ETag basis: a rotation, a revocation or a verdict change is never hidden behind
    a 304. V0685 85-B3: nor a treaty's state (a part added only when the block carries treaty keys)."""
    b = block or {}
    op = b.get("operator") or {}
    token = "|".join(str(x or "") for x in (b.get("state"), b.get("hash"), op.get("state"), op.get("hash")))
    if b.get("treaties") or b.get("partner_opt_ins"):
        part = json.dumps([b.get("treaties") or [], b.get("partner_opt_ins") or []], sort_keys=True,
                          separators=(",", ":"))
        token += "|" + hashlib.sha256(part.encode()).hexdigest()[:16]
    return token


# ---------------------------------------------------------------------------------------------------------------------
# the per-cycle refresh (the leader-elected federation sync worker calls this once a cycle)
# ---------------------------------------------------------------------------------------------------------------------

# the paths a peer's sync worker reads over the federation lane: a frame's nginx-federation serves /api/v1/federation/
# and three named well-known files only, so the /.well-known/federation-licence(s).json names would 404 there
FED_OWN_PATH = "/api/v1/federation/licence/own"
FED_LIST_PATH = "/api/v1/federation/licence/list"

# the last VERIFIED list per issuer trust domain: {"fetched_at": ts, "states": {hash: state}}; in-process on purpose
# (the leader computes every verdict and writes it to the database; a restart re-fetches within one cycle)
_LISTS: Dict[str, Dict[str, Any]] = {}
_LAST_SUMMARY: Dict[str, Any] = {}


def last_summary() -> Dict[str, Any]:
    return dict(_LAST_SUMMARY)


_SUMMARY_KEY = "fedlicence:last_cycle"
_SUMMARY_TTL_S = 7200


async def save_summary(summary: Dict[str, Any]) -> None:
    """The last cycle's summary, shared by every worker (agentvault2-41: an in-process summary answered {} from 7 of 8
    workers, so "all quiet" and "this worker never ran a cycle" read the same). Best effort, TTL two hours."""
    try:
        from ..background_tasks.leader import get_redis
        r = await get_redis()
        if r is not None:
            await r.set(_SUMMARY_KEY, json.dumps(summary, default=str), ex=_SUMMARY_TTL_S)
    except Exception as exc:  # noqa: BLE001 — a summary never costs a cycle
        logger.debug("[fedlicence] summary not shared: %s", exc)


async def _summary_in_redis() -> Tuple[bool, Optional[Dict[str, Any]]]:
    """(did Redis answer, the last cycle's summary it holds)."""
    try:
        from ..background_tasks.leader import get_redis
        r = await get_redis()
        if r is None:
            return False, None
        raw = await r.get(_SUMMARY_KEY)
        return True, json.loads(raw.decode() if isinstance(raw, bytes) else raw) if raw else None
    except Exception as exc:  # noqa: BLE001
        logger.warning("[fedlicence] the last cycle's summary could not be read: %s: %s", type(exc).__name__, exc)
        return False, None


def _no_cycle() -> Dict[str, Any]:
    return {"available": False, "why": "no licence cycle has run in the last two hours (the leader runs one per "
                                       "federation-sync cycle while FEDERATION_LICENCE_MODE is not off)"}


async def read_summary() -> Dict[str, Any]:
    """The last cycle's summary from Redis (any worker), else this worker's own, else a sentence saying there is none."""
    _answered, found = await _summary_in_redis()
    return found or dict(_LAST_SUMMARY) or _no_cycle()


async def summary_for_status() -> Tuple[Optional[Dict[str, Any]], bool]:
    """Order 89-AN, for the status page: (the summary, whether Redis could be read). Without Redis only the one this
    worker kept is known; with none kept there is no answer, not "no cycle has run"."""
    answered, found = await _summary_in_redis()
    if answered:
        return found or dict(_LAST_SUMMARY) or _no_cycle(), True
    return (dict(_LAST_SUMMARY) or None), False


async def own_issued_states(db) -> Dict[str, str]:
    now = _now()
    out: Dict[str, str] = {}
    for r in await get_certs(db, "issued"):
        st = r.state
        if st == "active" and r.expires_at and r.expires_at <= now:
            st = "expired"
        out[r.hash] = st
    return out


def _operator_slug_from_spiffe(spiffe_id: str, local_td: str) -> Optional[str]:
    m = re.match(r"^spiffe://([^/]+)/operator/([A-Za-z0-9._-]{1,120})(/|$)", spiffe_id or "")
    if not m or normalize_trust_domain(m.group(1)) != local_td:
        return None
    return m.group(2)


async def parent_answer_for_operator(db, *, spiffe_id: str, public_name: str,
                                     operator_url: Optional[str] = None) -> Dict[str, Any]:
    """What a frame hands ITS OWN operator that asks over mTLS: the operator's licence (issued on first ask while the
    frame's operator policy auto-issues: free for now), the frame's own network certificate and chain, and
    the frame's verdict about both. Raises PermissionError for an identity that is not one of this frame's operators."""
    local_td = local_trust_domain()
    slug = _operator_slug_from_spiffe(spiffe_id, local_td)
    if not slug:
        raise PermissionError("only this frame's own operators ask for their licence here")
    issued = [r for r in await get_certs(db, "issued") if r.type == "operator" and r.sub_name == slug]
    live = next((r for r in issued if r.state in ("active", "suspended")), None)
    created = False
    if live is None and (os.getenv("FEDERATION_OPERATOR_LICENCE_AUTO_ISSUE", "true") or "").strip().lower() in (
            "1", "true", "yes", "on"):
        live, _cert = await issue(db, type_="operator", sub={"trust_domain": local_td, "name": slug,
                                                             "spiffe": spiffe_id, "url": operator_url},
                                  plan="", days=None, public_name=public_name)
        created = True
    held = await get_cert(db, "held")
    root = await get_cert(db, "root")
    states = await own_issued_states(db)
    return {
        "operator": None if live is None else {
            "certificate": live.jws, "hash": live.hash, "state": states.get(live.hash, live.state), "issued_now": created,
        },
        "network": None if held is None else {
            "certificate": held.jws, "chain": list(held.chain or []), "hash": held.hash,
            "state": ("genesis" if (held.type == "genesis" and root is not None and root.hash == held.hash) else held.state),
            "reason": held.state_reason, "checked_at": held.checked_at.isoformat() if held.checked_at else None,
        },
        "root": None if root is None else {"certificate": root.jws, "hash": root.hash},
        "policy": operator_policy(),
        "frame_trust_domain": local_td,
    }


async def install_from_parent(db, answer: Dict[str, Any]) -> Dict[str, Any]:
    """The operator side of `parent_answer_for_operator`: store the frame's network certificate as `held` (its state is
    the FRAME's verdict: an operator rides its frame), its own operator certificate as `held_operator`, and the root.
    Signatures are checked where this operator can check them; nothing is taken because the parent said so except the
    parent's own verdict about its network licence, which the operator has no other way to reach."""
    now = _now()
    out: Dict[str, Any] = {"network": None, "operator": None, "root": None}
    local_td = local_trust_domain()
    root_jws = ((answer.get("root") or {}).get("certificate")) or None
    # an operator follows its frame: with no network configured on the operator itself, the network is the one whose
    # root the parent (same trust domain, mTLS-authenticated) hands over. Its own env, when set, still wins.
    gtd = genesis_trust_domain()
    if not gtd and root_jws:
        try:
            gtd = load_cert(root_jws).sub_td
        except ValueError:
            gtd = ""
    if root_jws:
        root_cert, why = verify_root(root_jws, genesis_td=gtd, pin=genesis_cert_pin())
        if root_cert is not None:
            await store_cert(db, root_cert, role="root")
            out["root"] = root_cert.hash
        else:
            out["root"] = f"refused: {why}"
    net = answer.get("network") or {}
    if net.get("certificate"):
        try:
            cert = load_cert(net["certificate"])
            if cert.sub_td != local_td:
                raise ValueError(f"the frame's certificate names {cert.sub_td!r}, this operator is in {local_td!r}")
            row = await store_cert(db, cert, role="held", chain=[c for c in (net.get("chain") or []) if isinstance(c, str)])
            st = str(net.get("state") or "unverified")
            row.state = st if st in VERDICT_STATES else "unverified"
            row.state_reason = (f"the frame's verdict: {net.get('reason') or ''}")[:240]
            row.checked_at = now
            out["network"] = cert.hash
        except ValueError as exc:
            out["network"] = f"refused: {exc}"
    op = answer.get("operator") or {}
    if op.get("certificate"):
        frame_jws = net.get("certificate")
        v = evaluate_operator(op["certificate"], frame_cert_jws=frame_jws, frame_td=local_td,
                              lists={local_td: {"fetched_at": int(now.timestamp()),
                                                "states": {str(op.get("hash") or ""): str(op.get("state") or "")}}})
        try:
            cert = load_cert(op["certificate"])
            row = await store_cert(db, cert, role="held_operator")
            row.state, row.state_reason, row.checked_at = v.state, v.reason[:240], now
            out["operator"] = {"hash": cert.hash, "state": v.state, "reason": v.reason}
        except ValueError as exc:
            out["operator"] = f"refused: {exc}"
    await db.flush()
    return out


def _card_licence_issuer(peer: Any) -> Optional[str]:
    """The issuer of the network licence a peer's cached card presents (its certificate decides, not the card's word)."""
    card = getattr(peer, "cached_registry_card", None) or {}
    lic = ((card.get("federation") or {}).get("licence") or {}) if isinstance(card, dict) else {}
    cert_jws = lic.get("certificate") if isinstance(lic, dict) else None
    if not isinstance(cert_jws, str):
        return None
    try:
        return load_cert(cert_jws).iss_td or None
    except ValueError:
        return None


async def _refresh_partner_list(db, *, ptd: str, ctx: PartnerRoot, root: Cert, peers: List[Any], fetch_json,
                                summary: Dict[str, Any]) -> bool:
    """V0685 85-B1: fetch the partner root's own list from the first peer that serves a copy verifying with the key this
    network's partner certificate names: the partner genesis itself (its own list), else a frame of that root (its
    mirror, ROOT_LIST_PATH). Kept when not older than the copy held. A failed read changes nothing."""
    pc, why = verify_partner_cert(ctx.certificate, root=root, partner_td=ptd)
    if pc is None:
        summary["notes"].append(f"this network's partner certificate for {ptd} does not verify: {why}")
        return False
    direct = [p for p in peers if normalize_trust_domain(getattr(p, "trust_domain", "")) == ptd
              and (getattr(p, "status", None) or "ACTIVE") == "ACTIVE"]
    mirrors = [p for p in peers if p not in direct and (getattr(p, "status", None) or "ACTIVE") == "ACTIVE"
               and ((getattr(p, "peer_type", "") or "").lower() == PARTNER
                    or is_partner_verdict(getattr(p, "licence_state", None)))
               and _card_licence_issuer(p) == ptd]
    tried = 0
    for p, path in [(x, FED_LIST_PATH) for x in direct] + [(x, ROOT_LIST_PATH) for x in mirrors]:
        if tried >= 3:
            break
        tried += 1
        try:
            st, body = await fetch_json(p, path)
        except Exception as exc:  # noqa: BLE001
            summary["notes"].append(f"{ptd}'s list from {getattr(p, 'name', '?')} failed: {type(exc).__name__}")
            continue
        if st != 200 or not isinstance(body, dict) or not body.get("jws"):
            continue
        payload, why = verify_list(str(body["jws"]), pc.key or {}, issuer_td=ptd)
        if payload is None:
            summary["notes"].append(f"{ptd}'s list from {getattr(p, 'name', '?')} was refused: {why}")
            continue
        async with db.begin_nested():
            kept, why = await store_verified_list(db, issuer_td=ptd, jws=str(body["jws"]), payload=payload,
                                                  source=getattr(p, "name", None))
        if kept:
            return True
        summary["notes"].append(f"{ptd}'s list from {getattr(p, 'name', '?')} was not kept: {why}")
    if not direct and not mirrors:
        summary["notes"].append(f"no ACTIVE peer serves the partner root {ptd}'s list")
    return False


async def _partner_roots_and_treaties(db, *, root_jws: Optional[str], gtd: str, pin: Optional[str], peers: List[Any],
                                     fetch_json, summary: Dict[str, Any], now_ts: int) -> Tuple[Dict[str, Any], Optional[Cert]]:
    """Steps 2b and 2c of a cycle: the partner roots this frame opted in to, each one's own list refreshed, then each
    treaty's step (services/partner_treaty). Returns (the partner roots as this cycle ends, the root when it verifies).
    Never raises."""
    partners: Dict[str, PartnerRoot] = {}
    root_cert_ok: Optional[Cert] = None
    try:
        root_cert_ok, _rwhy = verify_root(root_jws, genesis_td=gtd, pin=pin)
        if root_cert_ok is not None:
            partners = await partner_roots(db, root=root_cert_ok, now_ts=now_ts)
            if any(c.opted_in_hash and c.state in _LIVE for c in partners.values()):
                for ptd, ctx in partners.items():
                    if ctx.opted_in_hash and ctx.state in _LIVE:
                        await _refresh_partner_list(db, ptd=ptd, ctx=ctx, root=root_cert_ok, peers=peers,
                                                    fetch_json=fetch_json, summary=summary)
                partners = await partner_roots(db, root=root_cert_ok, now_ts=now_ts)
            summary["partners"] = {ptd: {"state": c.state, "opted_in": bool(c.opted_in_hash),
                                         "list_signed_at": c.list_generated_at, "reciprocal": c.reciprocal}
                                   for ptd, c in partners.items()}
    except Exception as exc:  # noqa: BLE001 - a partner root's trouble never costs the cycle
        summary["notes"].append(f"the partner roots could not be read: {type(exc).__name__}")
    # 2c. V0685 85-B3: each treaty's step (services/partner_treaty): a signed act starts a drain, the sunset or an empty
    # dead-letter queue severs, before the peers are judged, so this cycle's verdicts read the new states. It runs when
    # the root does not verify too (a sunset needs no read); a read that failed is no act and moves nothing
    try:
        from .partner_treaty import treaty_step
        steps = await treaty_step(db, partners=partners)
        if steps:
            summary["treaties"] = steps
        moved = any(isinstance(s_, dict) and s_.get("to") for s_ in steps.values())
        if moved and root_cert_ok is not None:
            partners = await partner_roots(db, root=root_cert_ok, now_ts=now_ts)
    except Exception as exc:  # noqa: BLE001 - a treaty's trouble never costs the cycle
        summary["notes"].append(f"the treaties could not be stepped: {type(exc).__name__}")
    return partners, root_cert_ok


async def holds_a_treaty(db) -> bool:
    """V0685 85-B3: does this frame hold an opt-in to a partner root (in any state) or a peer row of one (typed partner, or
    holding a partner verdict)? A read that fails answers False (the caller reports it)."""
    from sqlalchemy import or_, select
    from .. import models
    async with db.begin_nested():
        if (await db.execute(select(models.FederationPartnerOptIn.id).limit(1))).first() is not None:
            return True
        return (await db.execute(select(models.PeerRegistry.id).where(or_(
            models.PeerRegistry.peer_type == PARTNER,
            models.PeerRegistry.licence_state.in_(PARTNER_VERDICTS))).limit(1))).first() is not None


async def treaty_cycle(db, *, peers: List[Any], fetch_json) -> Dict[str, Any]:
    """V0685 85-B3: a cycle's treaty steps alone, for a frame whose FEDERATION_LICENCE_MODE is off: a treaty's drain, its
    sunset and an emergency sever do not wait for licensing (federation_sync.licence_cycle runs this while the frame holds
    a treaty: holds_a_treaty). The root is the one this frame kept; each partner root's own list is refreshed as in a full
    cycle (_partner_roots_and_treaties). No verdict about this frame or a peer is written. Writes rows through `db` (the
    caller commits). Never raises."""
    now = _now()
    now_ts = int(now.timestamp())
    gtd = genesis_trust_domain()
    summary: Dict[str, Any] = {"at": now.isoformat(), "mode": licence_mode(), "genesis": gtd or None,
                               "local": local_trust_domain(), "treaties_only": True, "notes": []}
    root_jws: Optional[str] = None
    if gtd:
        try:
            async with db.begin_nested():
                root_row = await get_cert(db, "root")
            root_jws = root_row.jws if root_row is not None else None
        except Exception as exc:  # noqa: BLE001 - a sunset needs no root
            summary["notes"].append(f"the kept root could not be read: {type(exc).__name__}")
    await _partner_roots_and_treaties(db, root_jws=root_jws, gtd=gtd, pin=genesis_cert_pin(), peers=peers,
                                      fetch_json=fetch_json, summary=summary, now_ts=now_ts)
    await db.flush()
    return summary


async def refresh_frame_cycle(db, *, peers: List[Any], fetch_json) -> Dict[str, Any]:
    """One cycle on a FRAME (the genesis included): the root, the genesis's list, this frame's own verdict, and a
    verdict about every ACTIVE peer's network licence. `fetch_json(peer, path)` returns (status, json) over the
    worker's own mTLS client for that peer. Writes rows through `db` (the caller commits). Never raises."""
    now = _now()
    now_ts = int(now.timestamp())
    local_td = local_trust_domain()
    gtd = genesis_trust_domain()
    pin = genesis_cert_pin()
    summary: Dict[str, Any] = {"at": now.isoformat(), "mode": licence_mode(), "genesis": gtd or None,
                               "local": local_td, "self": None, "peers": {}, "counts": {}, "notes": []}
    if not gtd:
        summary["notes"].append("FEDERATION_GENESIS_TRUST_DOMAIN is unset: no network is configured, nothing checked")
        _LAST_SUMMARY.clear(); _LAST_SUMMARY.update(summary)
        return summary
    root_row = await get_cert(db, "root")
    genesis_peer = next((p for p in peers if normalize_trust_domain(getattr(p, "trust_domain", "")) == gtd
                         and (getattr(p, "peer_type", "") or "").lower() == "frame"), None)
    # 1. the root
    if local_td != gtd and genesis_peer is not None:
        try:
            st, body = await fetch_json(genesis_peer, FED_OWN_PATH)
            cand = None
            if st == 200 and isinstance(body, dict):
                cand = body.get("certificate") if body.get("state") == "genesis" else None
            if cand:
                root_cert, why = verify_root(cand, genesis_td=gtd, pin=pin)
                if root_cert is None:
                    summary["notes"].append(f"the genesis offered a root that does not verify: {why}")
                elif root_row is None or root_row.hash == root_cert.hash:
                    root_row = await store_cert(db, root_cert, role="root")
                elif pin and root_cert.hash == pin:
                    root_row = await store_cert(db, root_cert, role="root")
                    summary["notes"].append("the root was replaced by the pinned FEDERATION_GENESIS_CERT_HASH")
                else:
                    summary["notes"].append(f"the genesis now offers another root {root_cert.hash[:16]} than the one "
                                            f"trusted here ({root_row.hash[:16]}); kept the old one (set "
                                            "FEDERATION_GENESIS_CERT_HASH to accept a new root)")
            elif st != 200:
                summary["notes"].append(f"the genesis's own licence answered HTTP {st}")
        except Exception as exc:  # noqa: BLE001 — one failed fetch never costs the cycle
            summary["notes"].append(f"root fetch failed: {type(exc).__name__}")
    root_jws = root_row.jws if root_row is not None else None
    # 2. the genesis's list
    if local_td == gtd:
        _LISTS[gtd] = {"fetched_at": now_ts, "states": await own_issued_states(db)}
    elif genesis_peer is not None and root_row is not None:
        try:
            st, body = await fetch_json(genesis_peer, FED_LIST_PATH)
            if st == 200 and isinstance(body, dict) and body.get("jws"):
                root_cert = load_cert(root_jws)
                payload, why = verify_list(str(body["jws"]), root_cert.key or {}, issuer_td=gtd)
                if payload is not None:
                    _LISTS[gtd] = {"fetched_at": now_ts, "states": list_states(payload)}
                    # V0685 85-B1: kept, so every worker reads it (the invitation rail) and this frame can serve it
                    # to a partner root's frames (ROOT_LIST_PATH)
                    try:
                        async with db.begin_nested():
                            _kept, _kwhy = await store_verified_list(db, issuer_td=gtd, jws=str(body["jws"]),
                                                                     payload=payload,
                                                                     source=getattr(genesis_peer, "name", None))
                        if not _kept:
                            summary["notes"].append(f"the genesis's list was not kept: {_kwhy}")
                    except Exception as exc:  # noqa: BLE001 - keeping a copy never costs the cycle
                        summary["notes"].append(f"the genesis's list could not be kept: {type(exc).__name__}")
                else:
                    summary["notes"].append(f"the genesis's list was refused: {why}")
                    # loud: a refused list means revocations stop arriving and, after the max age, every licence
                    # reads `unverified` (which enforce allows); a note in a summary is not enough
                    logger.warning("[fedlicence] the genesis %s's licence list was REFUSED: %s (revocations do not "
                                   "arrive while this lasts)", gtd, why)
            else:
                summary["notes"].append(f"the genesis's list answered HTTP {st}")
        except Exception as exc:  # noqa: BLE001
            summary["notes"].append(f"list fetch failed: {type(exc).__name__}")
    elif genesis_peer is None and local_td != gtd:
        summary["notes"].append(f"no ACTIVE frame peer row for the genesis {gtd}: its root and list are not reachable")
    # 2b. V0685 85-B1: the partner roots this frame opted in to, and each one's own list; 2c. V0685 85-B3: each
    # treaty's step (_partner_roots_and_treaties)
    partners, root_cert_ok = await _partner_roots_and_treaties(db, root_jws=root_jws, gtd=gtd, pin=pin, peers=peers,
                                                               fetch_json=fetch_json, summary=summary,
                                                               now_ts=now_ts)
    # 3. this frame's own verdict
    held = await get_cert(db, "held")
    if held is not None:
        v = evaluate(held.jws, list(held.chain or []), expect_trust_domain=local_td, root_jws=root_jws,
                     genesis_td=gtd, pin=pin, lists=_LISTS, now_ts=now_ts)
        held.state, held.state_reason, held.checked_at = v.state, v.reason[:240], now
        summary["self"] = {"state": v.state, "reason": v.reason, "hash": short_hash(held.hash)}
    else:
        summary["self"] = {"state": "unlicensed", "reason": "holds no network licence"}
    # 4. every peer
    no_licence_of_its_own: List[Any] = []
    for p in peers:
        td = normalize_trust_domain(getattr(p, "trust_domain", ""))
        if not td:
            continue
        if td == local_td:
            st_, why_, h_ = "same-domain", "this frame's own trust domain: not a crossing", None
        else:
            # agentvault2-41's review: the CERTIFICATE decides, whatever the card's own signature says: it is issuer-
            # signed and names the peer's trust domain, so an unverifiable card cannot hide a revoked licence behind
            # `unverified`. Only a card that is unverified AND presents no certificate stays `unverified`.
            card = getattr(p, "cached_registry_card", None) or {}
            lic = ((card.get("federation") or {}).get("licence") or {}) if isinstance(card, dict) else {}
            if not isinstance(lic, dict):
                lic = {}
            card_ok = bool(getattr(p, "card_signature_verified", False))
            cert_jws = lic.get("certificate")
            if not cert_jws:
                no_licence_of_its_own.append(p)
            if cert_jws and lic.get("hash") and licence_hash(str(cert_jws)) != str(lic.get("hash")).strip().lower():
                st_, why_, h_ = "invalid", "the card's signed hash does not match the certificate it carries", lic.get("hash")
            elif not cert_jws and not card_ok:
                st_, why_, h_ = "unverified", "the peer's card signature is not verified here and it presents no licence", None
            else:
                v = evaluate(cert_jws, lic.get("chain") or [], expect_trust_domain=td, root_jws=root_jws,
                             genesis_td=gtd, pin=pin, lists=_LISTS, now_ts=now_ts, partners=partners)
                st_, why_, h_ = v.state, v.reason, v.hash
                if not card_ok:
                    why_ = f"{why_} (the peer's card signature is not verified here; the certificate decided)"
                # V0685 85-B1: a frame of a partner root holds its own row type, so the trust set, the federation
                # lane's route list and the fan-out see it for what it is; never typed back by a cycle
                if took_partner_path(v) and not getattr(p, "partner_root", None):
                    p.partner_root = normalize_trust_domain(took_partner_path(v))   # V0685 85-B3: the root, recorded
                if took_partner_path(v) and (getattr(p, "peer_type", "") or "").lower() == "frame":
                    p.peer_type = PARTNER
                    summary["notes"].append(f"{getattr(p, 'name', td)} is a frame of the partner root "
                                            f"{took_partner_path(v)}: its row is typed partner")
                    logger.warning("[fedlicence] peer %s (%s) is a frame of the partner root %s: row typed partner",
                                   getattr(p, "name", td), td, took_partner_path(v))
        p.licence_state, p.licence_reason, p.licence_hash, p.licence_checked_at = st_, why_[:240], h_, now
    # 5. agentvault2-a4 (the V0478 sandbox proof): the crossing check resolves each trust domain from its ACTIVE frame
    # rows (core.mtls_auth.licence_states_from_peer_rows; other rows only where a domain has no frame row), but this
    # summary named every ROW in a refused state. Another frame's operator that had not installed its licence yet read
    # `unlicensed` and was listed in would_refuse (and `refused` under enforce) while every crossing from its trust
    # domain was allowed. The report now resolves with the crossing check's own function, and an operator row that
    # presents no licence of its own shows the verdict of the frame it rides, and says so.
    from ..core.mtls_auth import licence_states_from_peer_rows
    rows = [((getattr(p, "peer_type", "") or ""), (getattr(p, "status", None) or "ACTIVE"),
             normalize_trust_domain(getattr(p, "trust_domain", "")), getattr(p, "licence_state", None)) for p in peers]
    domains = {td: st_ for td, st_ in licence_states_from_peer_rows(rows).items() if td != local_td}
    frame_rows: Dict[str, List[Any]] = {}
    for p in peers:
        td = normalize_trust_domain(getattr(p, "trust_domain", ""))
        if td and td != local_td and (getattr(p, "peer_type", "") or "").lower() == "frame" and p.licence_state:
            frame_rows.setdefault(td, []).append(p)
    for p in no_licence_of_its_own:
        td = normalize_trust_domain(getattr(p, "trust_domain", ""))
        if (getattr(p, "peer_type", "") or "").lower() == "frame" or td not in frame_rows:
            continue
        rides = next((f for f in frame_rows[td] if f.licence_state == domains.get(td)), frame_rows[td][0])
        p.licence_state, p.licence_hash = rides.licence_state, rides.licence_hash
        p.licence_reason = (f"presents no licence of its own; rides its frame {getattr(rides, 'name', td)}'s network "
                            f"licence ({rides.licence_state})")[:240]
    counts: Dict[str, int] = {}
    refused: List[str] = []
    for p in peers:
        td = normalize_trust_domain(getattr(p, "trust_domain", ""))
        if not td or getattr(p, "licence_state", None) is None:
            continue
        name = getattr(p, "name", td)
        summary["peers"][name] = p.licence_state
        counts[p.licence_state] = counts.get(p.licence_state, 0) + 1
        if td != local_td and domains.get(td) in REFUSED_STATES:
            refused.append(name)
    summary["counts"] = counts
    summary["domains"] = domains
    summary["would_refuse" if summary["mode"] != "enforce" else "refused"] = sorted(refused)
    await db.flush()
    _LAST_SUMMARY.clear(); _LAST_SUMMARY.update(summary)
    return summary


# the verdicts `enforce` refuses. `unverified` is NOT refused on purpose: a genesis outage (its list unreachable)
# must never partition the network; it is counted, reported and alerted instead.
REFUSED_STATES = ("unlicensed", "expired", "revoked", "suspended", "invalid")


async def install_network_licence(db, certificate: str, chain: List[str]) -> Tuple[Any, Verdict]:
    """Install the network licence a genesis issued to THIS frame (from the finalize callback or the admin route). It
    must name this frame's trust domain and carry this frame's own licence-signing key; the chain's root must be a
    self-signed genesis for the configured network (and match the pin, and the root already trusted here). Returns
    (row, verdict); raises ValueError with the refusal sentence."""
    local_td = local_trust_domain()
    gtd = genesis_trust_domain()
    cert = load_cert(certificate)
    if cert.type != "frame" or cert.sub_td != local_td:
        raise ValueError(f"a {cert.type} licence for {cert.sub_td!r} is not this frame's network licence ({local_td})")
    own_key = await active_key_jwk(db)
    if not own_key or not cert.key or jwk_thumbprint(cert.key) != jwk_thumbprint(own_key):
        raise ValueError("the licence does not carry this frame's licence-signing key (it was issued for another key, "
                         "or this frame has no key yet)")
    root_jws = next((c for c in (chain or []) if isinstance(c, str)), None)
    root, why = verify_root(root_jws, genesis_td=gtd, pin=genesis_cert_pin())
    if root is None:
        raise ValueError(f"the chain's root does not verify: {why}")
    if not verify_jws(cert.jws, root.key or {}):
        raise ValueError("the genesis signature on the licence does not verify")
    # agentvault2-41's review: a delivered chain must never INTRODUCE a root. The finalize callback is authenticated by
    # the invitation nonce, not by SPIFFE, so the frame that approved could be any frame, not the genesis. A new root is
    # trusted only through the pin, or when the sync cycle fetches it from the genesis over mTLS (SPIFFE proves who
    # answered). Until then the licence is held `unverified` and says why.
    pin = genesis_cert_pin()
    existing_root = await get_cert(db, "root")
    trusted_root: Optional[Cert] = None
    if existing_root is not None:
        if existing_root.hash != root.hash and pin != root.hash:
            raise ValueError("the chain's root differs from the root this frame already trusts")
        trusted_root = root
    elif pin and root.hash == pin:
        trusted_root = root
    if trusted_root is not None:
        await store_cert(db, trusted_root, role="root")
    row = await store_cert(db, cert, role="held", chain=[root.jws])
    if trusted_root is not None:
        v = evaluate(cert.jws, [root.jws], expect_trust_domain=local_td, root_jws=trusted_root.jws, genesis_td=gtd,
                     pin=pin, lists=_LISTS)
    else:
        v = Verdict("unverified", UNPINNED_ROOT_REASON,
                    hash=cert.hash, type=cert.type, plan=cert.plan, issuer=cert.iss_td,
                    network=normalize_trust_domain(cert.payload.get("network")) or None, expires_at=cert.exp)
    row.state, row.state_reason, row.checked_at = v.state, v.reason[:240], _now()
    await db.flush()
    logger.info("[fedlicence] installed this frame's network licence %s (verdict %s: %s)", cert.hash[:16], v.state,
                v.reason)
    return row, v


# V0686 86-NW: a delivered root is stored only through the pin, and the sync cycle fetches one only from a genesis this
# frame already federates with (a peer row the approve of that genesis writes, and that approve needs the root): a new
# frame's way in is the pin. Kept under 240 characters, the stored reason's width.
UNPINNED_ROOT_REASON = ("the network's root is not trusted here yet: set FEDERATION_GENESIS_CERT_HASH to the licence hash "
                        "on the genesis's registry card and recreate the registry (the sync cycle fetches the root only "
                        "from a genesis this frame federates with)")


def unknown_root_advice(verdict: Optional[Verdict], initiator_td: str) -> Optional[str]:
    """V0686 86-NW: what the approve tells an admin whose frame could not judge a presented licence because it holds no
    root yet (the verdict's reason is NO_ROOT_REASON): pin the genesis, and when the frame asking is not the genesis,
    federate with the genesis first. None for any other verdict, so the caller keeps its own sentence."""
    if verdict is None or verdict.state != "unverified" or verdict.reason != NO_ROOT_REASON:
        return None
    gtd = genesis_trust_domain()
    if not gtd:
        return ("This frame names no network genesis: set FEDERATION_GENESIS_TRUST_DOMAIN and "
                "FEDERATION_GENESIS_CERT_HASH (the licence hash on the genesis's registry card), recreate the registry, "
                "then approve again.")
    pin = (f"set FEDERATION_GENESIS_CERT_HASH to the licence hash on {gtd}'s registry card and recreate the registry "
           "(the sync cycle fetches the root only from a genesis this frame already federates with)")
    if normalize_trust_domain(initiator_td) == gtd:
        return f"This frame does not trust the network's root yet, and {gtd} is the genesis that holds it: {pin}, then approve again."
    return (f"This frame does not trust the network's root yet: {pin}, and federate with the genesis {gtd} first (it "
            "issues this frame's licence, which every other licensed frame asks for), then approve again.")


def presented_verdict(certificate: Optional[str], chain: Optional[List[str]], *, expect_trust_domain: str,
                      root_jws: Optional[str]) -> Verdict:
    """The verdict about a certificate an INITIATOR presents with its invitation (the approve's enforce check)."""
    return evaluate(certificate, chain or [], expect_trust_domain=expect_trust_domain, root_jws=root_jws,
                    genesis_td=genesis_trust_domain(), pin=genesis_cert_pin(), lists=_LISTS)


# ---------------------------------------------------------------------------------------------------------------------
# V0685 85-B1: partner roots. The genesis signs a partner certificate, each frame opts in on its own, the lists are kept
# (this network's genesis's and each partner root's, each the newest verified copy), and every worker builds the same
# partner context from them.
# ---------------------------------------------------------------------------------------------------------------------

# a frame serves the copy of its genesis's list it verified here, a genesis its own: a frame of a partner root reads this
# network's list through any frame of it that it federates with. Signed by the genesis key, so a mirror cannot change it;
# dated by its own signed time, so an old copy reads stale wherever it is replayed.
ROOT_LIST_PATH = "/api/v1/federation/licence/root-list"
_LIVE = ("active", "suspended")


def _list_signed_at(payload: Optional[Dict[str, Any]]) -> Optional[int]:
    v = (payload or {}).get("generated_at")
    return int(v) if isinstance(v, int) and not isinstance(v, bool) and v > 0 else None


def partner_entries(list_payload: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """{partner root trust domain: entry} from a licence list: per root, its live partner certificate (active or
    suspended) when the list names one, else its newest. Pure."""
    best: Dict[str, Dict[str, Any]] = {}
    for item in (list_payload or {}).get("licences") or []:
        if not isinstance(item, dict) or item.get("type") != PARTNER or not item.get("hash"):
            continue
        td = normalize_trust_domain(item.get("sub_trust_domain"))
        cert = item.get("certificate")
        if not td or not isinstance(cert, str):
            continue
        e = {"hash": str(item["hash"]).lower(), "state": str(item.get("state") or ""), "certificate": cert,
             "terms": item.get("terms"), "iat": item.get("iat") if isinstance(item.get("iat"), int) else 0}
        cur = best.get(td)
        rank = (e["state"] in _LIVE, e["iat"])
        if cur is None or rank > (cur["state"] in _LIVE, cur["iat"]):
            best[td] = e
    return best


async def issue_partner(db, *, partner_genesis: str, terms: Any, public_name: str,
                        created_by: Optional[int] = None) -> Tuple[Any, Cert]:
    """Sign a partner certificate for another network's genesis root (only this network's genesis signs one). The terms
    name this network's root (its genesis trust domain, the hash of the genesis certificate it holds, this frame's own
    unit) and the partner root, whose genesis certificate must be self-signed and match the hash the terms name. One live
    partner certificate per partner root: a new one supersedes the older ones. Raises ValueError with the refusal."""
    from ..core.frame_currency import frame_currency
    local_td = local_trust_domain()
    gtd = genesis_trust_domain()
    root = await get_cert(db, "root")
    if not gtd or gtd != local_td or root is None or root.type != "genesis" or root.sub_trust_domain != local_td:
        raise ValueError("only the network's genesis signs a partner certificate, and this registry is not it "
                         "(or has not self-issued its genesis certificate yet)")
    t = treaty_terms(terms)
    ours = next((r for r in t["roots"] if r["trust_domain"] == local_td), None)
    theirs = next((r for r in t["roots"] if r["trust_domain"] != local_td), None)
    if ours is None or theirs is None:
        raise ValueError(f"the terms do not name this network's root {local_td}")
    if ours["genesis_hash"] != root.hash:
        raise ValueError("the terms name another genesis certificate for this network than the one this registry holds")
    if ours["unit"] != frame_currency():
        raise ValueError(f"the terms name {ours['unit']} as this network's unit; this registry settles in {frame_currency()}")
    pcert, why = verify_root(partner_genesis, genesis_td=theirs["trust_domain"], pin=theirs["genesis_hash"])
    if pcert is None:
        raise ValueError(f"the partner's genesis certificate does not verify: {why}")
    key_row, priv = await get_or_create_key(db)
    root_key = (load_cert(root.jws).key or {})
    if not root_key or jwk_thumbprint(dict(key_row.public_jwk)) != jwk_thumbprint(root_key):
        raise ValueError("this registry's licence key is not the key its genesis certificate names: a partner "
                         "certificate signed with it would not verify anywhere")
    payload = build_partner_payload(partner_genesis=pcert, terms=t,
                                    iss={"trust_domain": local_td, "name": public_name, "kid": key_row.kid,
                                         "licence": root.hash},
                                    network=local_td)
    jws = sign_jws(payload, priv, kid=key_row.kid)
    if len(jws) >= MAX_JWS_LEN:
        raise ValueError(f"the partner certificate would be {len(jws)} characters, over {MAX_JWS_LEN}; shorten the "
                         "partner genesis's name or url")
    cert = load_cert(jws)
    for older in await get_certs(db, "issued"):
        if older.type == PARTNER and older.sub_trust_domain == cert.sub_td and older.state in _LIVE:
            older.state, older.state_reason = "superseded", f"superseded by {cert.hash[:16]}"
    row = await store_cert(db, cert, role="issued", created_by=created_by)
    row.terms = t
    await db.flush()
    logger.info("[fedlicence] issued partner certificate %s for the root %s (terms %s)", cert.hash[:16], cert.sub_td,
                terms_hash(t)[:16])
    return row, cert


async def live_opt_ins(db) -> Dict[str, Any]:
    """{partner root trust domain: row} of this frame's opt-ins that are not withdrawn."""
    from sqlalchemy import select
    from .. import models
    rows = (await db.execute(select(models.FederationPartnerOptIn).where(
        models.FederationPartnerOptIn.withdrawn_at.is_(None)))).scalars().all()
    return {normalize_trust_domain(r.partner_trust_domain): r for r in rows}


async def newest_opt_ins(db) -> Dict[str, Any]:
    """V0685 85-B3: {partner root trust domain: row}, this frame's live opt-in to each root, else its newest withdrawn
    one: the treaty's last state on this frame (treaty_state_of)."""
    from sqlalchemy import select
    from .. import models
    rows = (await db.execute(select(models.FederationPartnerOptIn).order_by(
        models.FederationPartnerOptIn.id))).scalars().all()
    out: Dict[str, Any] = {}
    for r in rows:
        td = normalize_trust_domain(r.partner_trust_domain)
        cur = out.get(td)
        if cur is None or r.withdrawn_at is None or cur.withdrawn_at is not None:
            out[td] = r
    return out


async def opt_in_partner(db, *, trust_domain: str, genesis_hash: str, by: Optional[int]) -> Any:
    """This frame accepts frames of the partner root `trust_domain` whose genesis certificate is `genesis_hash` (while
    this network's partner certificate for it stays active). Idempotent for the same hash; another hash needs a
    withdrawal first. Raises ValueError."""
    from .. import models
    td = normalize_trust_domain(trust_domain)
    gh = str(genesis_hash or "").strip().lower()
    if not _TD_RE.match(td):
        raise ValueError(f"bad partner root trust domain {trust_domain!r}")
    if td in (local_trust_domain(), genesis_trust_domain()):
        raise ValueError(f"{td} is this network's own: a partner root is another network's genesis")
    if not _HEX64_RE.match(gh):
        raise ValueError("genesis_hash is the partner root's genesis certificate hash (64 hex characters)")
    live = (await live_opt_ins(db)).get(td)
    if live is not None and treaty_state_of(live) == TREATY_DRAINING:
        # V0685 85-B3: a treaty that drains is not reopened by an opt-in; a new one starts once it is severed
        raise ValueError(f"this frame's treaty with {td} is draining (since {_iso(_ts(live.drain_started_at))}); "
                         "opt in again once it is severed")
    if live is not None:
        if live.partner_genesis_hash == gh:
            return live
        raise ValueError(f"this frame already opted in to {td} under another genesis certificate "
                         f"({live.partner_genesis_hash[:16]}); withdraw that first")
    from sqlalchemy.exc import IntegrityError
    row = models.FederationPartnerOptIn(partner_trust_domain=td, partner_genesis_hash=gh, opted_in_by=by)
    try:
        async with db.begin_nested():
            db.add(row)
            await db.flush()
    except IntegrityError:
        # another opt-in to the same root landed between the read above and this insert (one live opt-in per root)
        live = (await live_opt_ins(db)).get(td)
        if live is not None and live.partner_genesis_hash == gh:
            return live
        raise ValueError(f"another opt-in to {td} was recorded at the same moment"
                         + (f" under another genesis certificate ({live.partner_genesis_hash[:16]}); withdraw that first"
                            if live is not None else "; read the partners page and try again"))
    logger.info("[fedlicence] opted in to the partner root %s (genesis %s)", td, gh[:16])
    return row


async def withdraw_partner(db, *, trust_domain: str, by: Optional[int], reason: str = "",
                           emergency: bool = False) -> Any:
    """Withdraw this frame's opt-in to a partner root (a local act that needs nobody). Raises LookupError.

    V0685 85-B3: the treaty begins to drain (no new swap starts either way; moves already started settle) with the
    sunset its terms set; services/partner_treaty.py severs it once no parked FX dead letter names the partner or the
    sunset has passed. An emergency withdrawal drains with a sunset of 0, so the next step severs it at once; on a treaty
    already draining it shortens the sunset to 0. The opt-in itself is withdrawn when the treaty is severed."""
    td = normalize_trust_domain(trust_domain)
    live = (await live_opt_ins(db)).get(td)
    if live is None:
        raise LookupError(f"this frame holds no opt-in to {td}")
    note = (reason or "")[:240] or None
    if treaty_state_of(live) == TREATY_ACTIVE:
        sunset = 0 if emergency else ctx_sunset_seconds(await treaty_context(db, td))
        start_drain(live, "emergency" if emergency else "withdrawn", sunset, by=by, note=note)
    elif emergency:
        live.drain_reason, live.drain_sunset_seconds, live.drain_by = "emergency", 0, by
        live.drain_note = note or live.drain_note
    await db.flush()
    logger.warning("[fedlicence] %s the opt-in to the partner root %s: the treaty drains (sunset %s s)",
                   "withdrew in an emergency" if emergency else "withdrew", td, live.drain_sunset_seconds)
    return live


async def treaty_context(db, ptd: str) -> Optional[PartnerRoot]:
    """V0685 85-B3: what this frame knows about the partner root `ptd` (partner_roots), None when this registry's root
    does not verify or the list names no partner certificate for it. Never raises."""
    try:
        gtd = genesis_trust_domain()
        root_row = await get_cert(db, "root")
        root_cert, _why = verify_root(root_row.jws if root_row is not None else None, genesis_td=gtd,
                                      pin=genesis_cert_pin())
        if root_cert is None:
            return None
        return (await partner_roots(db, root=root_cert, now_ts=int(_now().timestamp()))).get(normalize_trust_domain(ptd))
    except Exception as exc:  # noqa: BLE001 - the caller falls back to the default sunset
        logger.warning("[fedlicence] the partner root %s could not be read: %s", ptd, type(exc).__name__)
        return None


async def stored_list(db, issuer_td: str) -> Optional[Any]:
    from sqlalchemy import select
    from .. import models
    return (await db.execute(select(models.FederationLicenceList).where(
        models.FederationLicenceList.issuer_trust_domain == normalize_trust_domain(issuer_td)))).scalar_one_or_none()


async def store_verified_list(db, *, issuer_td: str, jws: str, payload: Dict[str, Any],
                              source: Optional[str] = None) -> Tuple[bool, str]:
    """Keep a list whose signature the caller verified, when it is not older (by its signed time) than the copy held:
    an older copy is never put back. (stored, why not)."""
    from .. import models
    signed_at = _list_signed_at(payload)
    if signed_at is None:
        return False, "the list carries no signed time"
    ahead = signed_at - int(_now().timestamp())
    if ahead > LIST_FUTURE_SKEW_SECONDS:
        return False, (f"signed {ahead} s ahead of this registry's clock (more than {LIST_FUTURE_SKEW_SECONDS} s): "
                       "not kept, a copy dated ahead would make every honest list after it look older")
    td = normalize_trust_domain(issuer_td)
    when = _dt.datetime.fromtimestamp(signed_at, _dt.timezone.utc)
    row = await stored_list(db, td)
    if row is not None and row.generated_at is not None and row.generated_at > when:
        return False, f"older than the copy held ({_ts(row.generated_at)} > {signed_at})"
    if row is None:
        row = models.FederationLicenceList(issuer_trust_domain=td, jws=jws, generated_at=when, verified_at=_now(),
                                           source=(source or None) and str(source)[:255])
        db.add(row)
    else:
        row.jws, row.generated_at, row.verified_at = jws, when, _now()
        row.source = (source or None) and str(source)[:255]
    await db.flush()
    return True, ""


async def _own_partner_entries(db) -> Dict[str, Dict[str, Any]]:
    """On the genesis: the partner certificates it issued, with their states as its own list publishes them."""
    states = await own_issued_states(db)
    items = [{"type": PARTNER, "hash": r.hash, "sub_trust_domain": r.sub_trust_domain, "certificate": r.jws,
              "terms": r.terms, "state": states.get(r.hash, r.state), "iat": _ts(r.issued_at) or 0}
             for r in await get_certs(db, "issued") if r.type == PARTNER]
    return partner_entries({"licences": items})


async def partner_roots(db, *, root: Cert, now_ts: int,
                        carried: Optional[Dict[str, str]] = None) -> Dict[str, PartnerRoot]:
    """What this frame knows about each partner root this network's list names, for evaluate(): the partner certificate
    and its state on this network's list (the genesis: its own rows, always fresh; a frame: the copy of the genesis's list
    it verified, as fresh as that), this frame's opt-in, and the partner root's own list, verified here with the key the
    partner certificate names (the stored copy, or a copy `carried` with an invitation when that one is newer: a carried
    copy is read, never stored). Never raises on a bad stored or carried list: it simply is not there."""
    from sqlalchemy import select
    from .. import models
    gtd = genesis_trust_domain()
    local_td = local_trust_domain()
    entries: Dict[str, Dict[str, Any]] = {}
    listed_at: Optional[int] = None
    # the trust domains this network holds: this registry's own, every subject of this network's list that is not a
    # partner certificate (its frames and operators, whatever their state), and every ACTIVE frame row here
    held: set = {local_td} if local_td else set()
    if gtd and local_td == gtd:
        entries, listed_at = await _own_partner_entries(db), now_ts
        held.update(normalize_trust_domain(r.sub_trust_domain) for r in await get_certs(db, "issued")
                    if r.type != PARTNER and r.sub_trust_domain)
    elif gtd:
        row = await stored_list(db, gtd)
        if row is not None:
            payload, _why = verify_list(row.jws, root.key or {}, issuer_td=gtd)
            if payload is not None:
                entries, listed_at = partner_entries(payload), _ts(row.verified_at)
                held.update(normalize_trust_domain(item.get("sub_trust_domain")) for item in payload.get("licences") or []
                            if isinstance(item, dict) and item.get("type") != PARTNER)
    held.update(normalize_trust_domain(td) for (td,) in (await db.execute(
        select(models.PeerRegistry.trust_domain).where(models.PeerRegistry.status == "ACTIVE",
                                                       models.PeerRegistry.peer_type == "frame"))).all())
    held.discard("")
    treaties = await newest_opt_ins(db)
    out: Dict[str, PartnerRoot] = {}
    for ptd, e in entries.items():
        trow = treaties.get(ptd)
        tstate = treaty_state_of(trow)
        ctx = PartnerRoot(trust_domain=ptd, certificate=e["certificate"], state=e["state"] or None,
                          listed_at=listed_at,
                          opted_in_hash=(trow.partner_genesis_hash if tstate in (TREATY_ACTIVE, TREATY_DRAINING)
                                         else None),
                          held_trust_domains=frozenset(held),
                          treaty=tstate, terms=(e.get("terms") if isinstance(e.get("terms"), dict) else None),
                          opt_in_id=(trow.id if trow is not None else None))
        if trow is not None:
            ctx.drain_started_at = _ts(trow.drain_started_at)
            ctx.drain_reason = trow.drain_reason
            ctx.drain_sunset_seconds = trow.drain_sunset_seconds
            if tstate == TREATY_SEVERED:
                ctx.severed_at = _ts(trow.severed_at or trow.withdrawn_at)
                ctx.sever_reason = trow.sever_reason or trow.withdrawn_reason
        pc, _why = verify_partner_cert(e["certificate"], root=root, partner_td=ptd)
        if pc is not None:
            best: Optional[Tuple[int, Dict[str, Any]]] = None
            cands: List[str] = []
            srow = await stored_list(db, ptd)
            if srow is not None:
                cands.append(srow.jws)
            if carried and isinstance(carried.get(ptd), str):
                cands.append(carried[ptd])
            for jws in cands:
                payload, _why = verify_list(jws, pc.key or {}, issuer_td=ptd)
                signed = _list_signed_at(payload)
                if (payload is not None and signed is not None and signed <= now_ts + LIST_FUTURE_SKEW_SECONDS
                        and (best is None or signed > best[0])):
                    best = (signed, payload)
            if best is not None:
                ctx.list_generated_at, ctx.list_states = best[0], list_states(best[1])
                ctx.list_subjects = list_subjects(best[1])
                back = partner_entries(best[1]).get(gtd)
                ctx.reciprocal = back["state"] if back else None
        out[ptd] = ctx
    return out


async def lists_for_verdicts(db, *, now_ts: int) -> Dict[str, Dict[str, Any]]:
    """The lists a verdict reads on any worker: the leader's in-process copies, and this network's list as every worker
    can read it (the genesis: its own rows; a frame: the copy of the genesis's list it verified and stored)."""
    lists = dict(_LISTS)
    gtd = genesis_trust_domain()
    if not gtd:
        return lists
    if local_trust_domain() == gtd:
        lists[gtd] = {"fetched_at": now_ts, "states": await own_issued_states(db)}
        return lists
    root_row = await get_cert(db, "root")
    row = await stored_list(db, gtd)
    if root_row is None or row is None:
        return lists
    payload, _why = verify_list(row.jws, load_cert(root_row.jws).key or {}, issuer_td=gtd)
    at = _ts(row.verified_at)
    if payload is not None and at and int((lists.get(gtd) or {}).get("fetched_at") or 0) < at:
        lists[gtd] = {"fetched_at": at, "states": list_states(payload)}
    return lists


def _carried_issuer(list_jws: Optional[str]) -> Optional[str]:
    if not list_jws:
        return None
    try:
        _h, payload, _si, _sig = parse_jws(list_jws, max_len=LIST_PARSE_MAX)
    except ValueError:
        return None
    return normalize_trust_domain((payload.get("issuer") or {}).get("trust_domain")) or None


async def presented_verdict_db(db, certificate: Optional[str], chain: Optional[List[str]], *, expect_trust_domain: str,
                               carried_root_list: Optional[str] = None) -> Verdict:
    """The verdict about a certificate a frame presents on the invitation rail (the approve, the finalize), from what
    every worker reads: the root, this network's list (lists_for_verdicts) and the partner roots (partner_roots), with
    the presenting frame's genesis's list when it carried one. Never raises."""
    gtd = genesis_trust_domain()
    pin = genesis_cert_pin()
    now_ts = int(_now().timestamp())
    root_row = await get_cert(db, "root")
    root_jws = root_row.jws if root_row is not None else None
    lists = await lists_for_verdicts(db, now_ts=now_ts)
    partners: Optional[Dict[str, PartnerRoot]] = None
    root_cert, _why = verify_root(root_jws, genesis_td=gtd, pin=pin)
    if root_cert is not None:
        itd = _carried_issuer(carried_root_list)
        partners = await partner_roots(db, root=root_cert, now_ts=now_ts,
                                       carried=({itd: carried_root_list} if itd else None))
    return evaluate(certificate, chain or [], expect_trust_domain=expect_trust_domain, root_jws=root_jws,
                    genesis_td=gtd, pin=pin, lists=lists, now_ts=now_ts, partners=partners)


def took_partner_path(v: Optional[Verdict]) -> Optional[str]:
    """The partner root a verdict was judged under (the partner path), else None."""
    return (v.details.get("partner_root") or None) if v is not None else None


# a list a frame carries with its invitation (or hands back at finalize) stays small enough for any console edge: a
# larger one is not attached, and the other side then reads the copy it holds (the verdict says when it holds none)
ROOT_LIST_CARRY_MAX = 512 * 1024


async def own_root_list_jws(db, *, public_name: str) -> Optional[str]:
    """This network's genesis's signed list as this registry can hand it on: the genesis signs its own now, a frame hands
    on the copy it verified. None when there is none, or when it is over ROOT_LIST_CARRY_MAX. Never raises."""
    try:
        gtd = genesis_trust_domain()
        if not gtd:
            return None
        if gtd == local_trust_domain():
            if await active_key_jwk(db) is None:
                return None
            jws, _payload = await issued_list_jws(db, public_name=public_name)
        else:
            row = await stored_list(db, gtd)
            jws = row.jws if row is not None else None
    except Exception as exc:  # noqa: BLE001 - a list that cannot be read is simply not carried
        logger.warning("[fedlicence] this network's list could not be read to carry: %s", type(exc).__name__)
        return None
    if not jws or len(jws) > ROOT_LIST_CARRY_MAX:
        return None
    return jws


async def verify_carried_list(db, list_jws: Optional[str]) -> Tuple[Optional[str], str]:
    """(issuer, "") when a list another frame carried verifies under a partner certificate on this network's list as
    this registry reads it now (so only a partner root's own signed list is ever kept from a public request); else
    (None, why). Never raises."""
    try:
        itd = _carried_issuer(list_jws)
        if not itd:
            return None, "it is not a licence list"
        gtd = genesis_trust_domain()
        if not gtd or itd == gtd:
            return None, "it is not a partner root's list"
        root_row = await get_cert(db, "root")
        root_cert, why = verify_root(root_row.jws if root_row is not None else None, genesis_td=gtd,
                                     pin=genesis_cert_pin())
        if root_cert is None:
            return None, f"this registry's root does not verify: {why}"
        ctx = (await partner_roots(db, root=root_cert, now_ts=int(_now().timestamp()))).get(itd)
        if ctx is None:
            return None, f"{itd} is not a partner root on this network's list"
        pc, why = verify_partner_cert(ctx.certificate, root=root_cert, partner_td=itd)
        if pc is None:
            return None, f"this network's partner certificate for {itd} does not verify: {why}"
        payload, why = verify_list(str(list_jws), pc.key or {}, issuer_td=itd)
        if payload is None:
            return None, why
        return itd, ""
    except Exception as exc:  # noqa: BLE001
        return None, f"it could not be read: {type(exc).__name__}"


async def partner_root_domains(db) -> frozenset:
    """V0685 85-B1: the partner roots this network's list names, in any state (the genesis: the partner certificates it
    issued; a frame: the copy of the genesis's list it verified). Empty when no network is configured or this registry
    holds no readable list: with no treaty every partner rule stays inert. Never raises."""
    try:
        gtd = genesis_trust_domain()
        if not gtd:
            return frozenset()
        if local_trust_domain() == gtd:
            return frozenset(normalize_trust_domain(r.sub_trust_domain) for r in await get_certs(db, "issued")
                             if r.type == PARTNER and r.sub_trust_domain)
        root_row = await get_cert(db, "root")
        row = await stored_list(db, gtd)
        if root_row is None or row is None:
            return frozenset()
        payload, _why = verify_list(row.jws, load_cert(root_row.jws).key or {}, issuer_td=gtd)
        return frozenset(partner_entries(payload)) if payload is not None else frozenset()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[fedlicence] the partner roots on this network's list could not be read: %s", type(exc).__name__)
        return frozenset()


def partner_root_of_card(card: Any, partner_tds: Any) -> Optional[str]:
    """V0685 85-B1: the partner root a registry card belongs to, keyed on trust domains: the root its licence certificate
    names (a frame certificate's issuer, a genesis certificate's own domain), else the network its licence block names,
    when that is one of `partner_tds` (partner_root_domains); None otherwise, and always None when `partner_tds` is
    empty, so with no treaty no card is withheld. Pure; never raises."""
    tds = {normalize_trust_domain(str(t)) for t in (partner_tds or ()) if t}
    tds.discard("")
    if not tds or not isinstance(card, dict):
        return None
    fed = card.get("federation")
    lic = fed.get("licence") if isinstance(fed, dict) else None
    if not isinstance(lic, dict):
        return None
    cert_jws = lic.get("certificate")
    if isinstance(cert_jws, str) and cert_jws:
        try:
            c = load_cert(cert_jws)
            root_td = c.sub_td if c.type == "genesis" else c.iss_td
            if c.type in ("genesis", "frame") and root_td in tds:
                return root_td
        except Exception:  # noqa: BLE001 - a card is a peer's text: an unreadable certificate names no root here
            pass
    net = normalize_trust_domain(str(lic.get("network") or ""))
    return net if net in tds else None
