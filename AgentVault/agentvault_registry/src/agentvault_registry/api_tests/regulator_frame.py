"""V0677 77-RT: what a REGULATOR FRAME checks with its own identity and public documents (the suite `flow_regulator_frame_complete`).

The stack's regulator gate (scripts/regulator/regulator_gate.py, 73-R3) is one run on Sandbox Regulator. Its certificate legs (ask, decide with
presence, issue, withdraw) and its audit-grant legs sign with two people's presence keys and log in as the subject frames' admins: a registry
never holds those, so they stay in the gate script with its host checks (images, switches, monitoring, the auditor, file modes), and the gate
runs THIS suite as one of its steps. What moves here is everything the regulator frame can check by itself:

  G1  its card is served; its licence carries the regulator role; it holds the role (registry-config); it sees the frames it regulates
  G3  its licence reads licensed (its own admin read); the public chain the gate's offline verifier walks: the genesis root, the regulator's
      frame licence signed by it, current, with a regulator claim; the authority's binding signed with the key it carries, recorded by the
      claim (sha256), naming this frame and its licence key, current
  G6  the regulator's withdrawal list verifies (its licence key, this frame as issuer)
  G5  every certificate a subject it sees publishes under ITS licence verifies offline from public documents only, and a changed byte fails

The checks are the gate's (scripts/regulator/verify_offline.py), line for line; `fetch` is injected (the tests serve real signed fixtures).
A check that cannot be made says NOT MEASURED and why (ok None), never passes.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

Fetch = Callable[[str, Optional[Dict[str, str]]], Awaitable[Tuple[int, str]]]
CERT_TYP = "tp-regulatory-certificate+jws"


def dec(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def thumb(j: Dict[str, Any]) -> str:
    return b64u(hashlib.sha256(json.dumps({"crv": j["crv"], "kty": j["kty"], "x": j["x"]}, sort_keys=True, separators=(",", ":")).encode()).digest())


def canon(o: Any) -> bytes:
    return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode()


def canon_bind(p: Any) -> bytes:
    return json.dumps(p, sort_keys=True, separators=(",", ":"), default=str).encode()


def jws_verify(jws: str, jwk: Any) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    try:
        h, p, s = jws.split(".")
        hdr = json.loads(dec(h))
    except (ValueError, AttributeError):
        return None, {}
    if not isinstance(jwk, dict) or not all(k in jwk for k in ("crv", "kty", "x")):
        return None, hdr  # a chain with a missing key is a FAIL of its link, never a crash of the verifier
    if hdr.get("alg") != "EdDSA" or (hdr.get("kid") and hdr["kid"] != thumb(jwk)):
        return None, hdr
    try:
        Ed25519PublicKey.from_public_bytes(dec(jwk["x"])).verify(dec(s), (h + "." + p).encode("ascii"))
    except (InvalidSignature, ValueError):
        return None, hdr
    return json.loads(dec(p)), hdr


def unverified_payload(jws: Any) -> Dict[str, Any]:
    try:
        return json.loads(dec(str(jws).split(".")[1]))
    except (ValueError, IndexError):
        return {}


def tampered(cert: str) -> str:
    h, p, s = cert.split(".")
    raw = bytearray(dec(p)); raw[len(raw) // 2] ^= 1
    return h + "." + b64u(bytes(raw)) + "." + s


def _td(v: Any) -> str:
    return str(v or "").strip().lower().rstrip(".")


def certificate_rows(cert: str, lic: Dict[str, Any], lic_jws: str, claim: Dict[str, Any], subj: str, wp: Optional[Dict[str, Any]],
                     now: dt.datetime) -> List[Tuple[str, bool, str]]:
    """The gate verifier's steps 3, 4 and 6 for one certificate (steps 1, 2 and 5 are the regulator's chain, checked once)."""
    rows: List[Tuple[str, bool, str]] = []
    pay, hdr = jws_verify(cert, lic.get("key") or {})
    rows.append(("the certificate verifies with the regulator's licence key", pay is not None and hdr.get("typ") == CERT_TYP, f"(typ {hdr.get('typ')})"))
    pay = pay or {}
    rows.append(("it names the regulator's licence it was signed under",
                 (pay.get("regulator") or {}).get("licence_hash") == hashlib.sha256(lic_jws.encode()).hexdigest(), ""))
    rows.append(("it names its subject", _td((pay.get("subject") or {}).get("trust_domain")) == subj, f"({subj})"))
    rows.append(("the claim covers the certificate's jurisdiction and domain",
                 pay.get("jurisdiction") in (claim.get("jurisdictions") or []) and pay.get("domain") in (claim.get("domains") or []),
                 f"({pay.get('jurisdiction')} {pay.get('domain')}, permitted {pay.get('permitted_actions')})"))
    try:
        exp = dt.datetime.fromisoformat(pay["expires_at"]) if pay.get("expires_at") else None
    except (TypeError, ValueError):
        exp = None
    rows.append(("the certificate has not expired", exp is not None and exp > now, f"(until {pay.get('expires_at')})"))
    h = hashlib.sha256(cert.encode("ascii", "replace")).hexdigest()
    rows.append(("the certificate is not on the withdrawal list",
                 wp is not None and h not in [w.get("hash") for w in (wp or {}).get("withdrawn", [])], f"(list of {len((wp or {}).get('withdrawn', []))})"))
    return rows


async def run_checks(fetch: Fetch, base: str, admin_headers: Optional[Dict[str, str]] = None,
                     now: Optional[dt.datetime] = None, no_token_why: str = "") -> List[Dict[str, Any]]:
    """Every check, in order: [{group, name, ok (True | False | None = not measured), said}]."""
    now = now or dt.datetime.now(dt.timezone.utc)
    base = base.rstrip("/")
    rows: List[Dict[str, Any]] = []

    def chk(group: str, name: str, ok: Any, said: str = "") -> bool:
        rows.append({"group": group, "name": name, "ok": bool(ok), "said": said})
        return bool(ok)

    def not_measured(group: str, name: str, why: str) -> None:
        rows.append({"group": group, "name": name, "ok": None, "said": why})

    async def get_json(url: str, headers: Optional[Dict[str, str]] = None) -> Tuple[Optional[Any], str]:
        try:
            status, text = await fetch(url, headers)
        except Exception as e:  # noqa: BLE001 - an unreadable document is a check's failure, never the suite's crash
            return None, f"{url} did not answer ({type(e).__name__})"
        if status != 200:
            return None, f"{url} answered HTTP {status}"
        try:
            return json.loads(text), ""
        except ValueError:
            return None, f"{url} did not answer JSON"

    # ── G1: the frame is itself ──────────────────────────────────────────────────────────────────────────────────────
    card, why = await get_json(f"{base}/.well-known/registry-card.json")
    if not chk("G1", "this frame's card is served", isinstance(card, dict), why):
        return rows
    reg = _td((card.get("identity") or {}).get("trust_domain"))
    card_lic = ((card.get("federation") or {}).get("licence") or {}).get("certificate")
    card_claim = (unverified_payload(card_lic).get("roles") or {}).get("regulator") if card_lic else None
    chk("G1", "its licence carries the regulator role", bool(card_claim), f"({reg})")
    config, why = await get_json(f"{base}/api/v1/public/registry-config")
    chk("G1", "it holds the role (regulator_role_enabled)", isinstance(config, dict) and config.get("regulator_role_enabled") is True,
        why or f"regulator_role_enabled {None if not isinstance(config, dict) else config.get('regulator_role_enabled')}")
    trusted, why = await get_json(f"{base}/api/v1/agents/locations/trusted-registries")
    subjects = sorted({_td(x.get("trust_domain")) for x in ((trusted or {}).get("registries") or []) if isinstance(x, dict)} - {reg, ""}) \
        if isinstance(trusted, dict) else []
    chk("G1", "it sees the frames it regulates", bool(subjects), why or ", ".join(subjects) or "none listed")

    # ── G3: its licence and binding, and the public chain ──────────────────────────────────────────────────────────────
    if admin_headers:
        st, why = await get_json(f"{base}/api/v1/admin/federation/licence/status", admin_headers)
        me = (st or {}).get("self") or {} if isinstance(st, dict) else {}
        verdict = me.get("verdict") or me.get("state") or (st or {}).get("verdict") if isinstance(st, dict) else None
        chk("G3", "its licence reads licensed (its own admin read)", verdict == "licensed", why or str(verdict))
    else:
        not_measured("G3", "its licence reads licensed (its own admin read)", "the suite ran without this frame's admin token"
                     + (f": {no_token_why}" if no_token_why else ""))
    beta, why_b = await get_json(f"{base}/.well-known/federation-licence.json")
    lic_jws = (beta or {}).get("certificate") if isinstance(beta, dict) else None
    if not chk("G3", "its public licence document is readable", bool(lic_jws), why_b):
        return rows
    lic_unverified = unverified_payload(lic_jws)
    gen = _td(lic_unverified.get("network") or (lic_unverified.get("iss") or {}).get("trust_domain"))
    alpha, why_a = await get_json(f"https://{gen}/.well-known/federation-licence.json") if gen else (None, "its licence names no genesis")
    bdoc, why_d = await get_json(f"{base}/.well-known/theprotocol-regulator.json")
    wl_doc, why_w = await get_json(f"{base}/.well-known/regulatory-certificates.json")
    if not chk("G3", "the genesis' public licence document is readable", isinstance(alpha, dict), why_a or f"({gen})"):
        return rows
    root, _ = jws_verify(alpha.get("certificate") or "", alpha.get("key"))
    chk("G3", "the genesis root verifies against its own published key", root is not None and root.get("type") == "genesis", f"({gen})")
    lic, _ = jws_verify(lic_jws, alpha.get("key"))
    chk("G3", "the regulator's frame licence is signed by the genesis",
        lic is not None and lic.get("type") == "frame" and _td((lic.get("sub") or {}).get("trust_domain")) == reg)
    lic = lic or {}
    chk("G3", "the licence is current", (lic.get("exp") or 0) > now.timestamp(),
        f"(expires {dt.datetime.fromtimestamp(lic.get('exp') or 0, dt.timezone.utc).date()})")
    claim = (lic.get("roles") or {}).get("regulator") or {}
    chk("G3", "the licence carries a regulator claim", claim.get("kind") == "public_authority", f"({claim.get('authority')})")
    bsig, bp = False, {}
    if isinstance(bdoc, dict):
        try:
            bp, bk, sig = bdoc["payload"], bdoc["key"], bdoc["signature"]
            Ed25519PublicKey.from_public_bytes(dec(bk["x"])).verify(dec(sig["value"]), canon_bind(bp))
            bsig = True
        except (KeyError, TypeError, ValueError, InvalidSignature):
            bsig, bp = False, {}
    chk("G3", "the authority's binding is signed with the key it carries", bsig, why_d)
    chk("G3", "the binding is the one the licence's claim records (sha256)",
        isinstance(bdoc, dict) and hashlib.sha256(canon(bdoc)).hexdigest() == (claim.get("binding") or {}).get("sha256"))
    lic_key = lic.get("key") if isinstance(lic.get("key"), dict) else {}
    chk("G3", "the binding names this frame and this licence key",
        _td(bp.get("trust_domain")) == reg and all(k in lic_key for k in ("crv", "kty", "x")) and bp.get("licence_key") == thumb(lic_key))
    try:
        b_current = bool(bp) and dt.datetime.fromisoformat(bp["valid_until"]) > now
    except (KeyError, TypeError, ValueError):
        b_current = False
    chk("G3", "the binding is current", b_current, f"(until {bp.get('valid_until')})")

    # ── G6: the withdrawal list ───────────────────────────────────────────────────────────────────────────────────────
    wp = None
    if isinstance(wl_doc, dict) and wl_doc.get("list"):
        wp, _ = jws_verify(wl_doc["list"], lic.get("key") or {})
    chk("G6", "the regulator's withdrawal list verifies", wp is not None and _td((wp or {}).get("issuer")) == reg,
        why_w or f"({len((wp or {}).get('withdrawn', []))} withdrawn)")

    # ── G5: every certificate the subjects publish under this licence, offline ──────────────────────────────────────────
    lic_hash = hashlib.sha256(lic_jws.encode()).hexdigest()
    held = 0
    for subj in subjects:
        scard, why = await get_json(f"https://{subj}/.well-known/registry-card.json")
        if not isinstance(scard, dict):
            not_measured("G5", f"{subj}: its public card", why)
            continue
        certs = [c for c in ((scard.get("compliance") or {}).get("regulatory_certificates") or []) if isinstance(c, str)]
        mine = [c for c in certs if ((unverified_payload(c).get("regulator") or {}).get("licence_hash")) == lic_hash]
        for i, cert in enumerate(mine, 1):
            held += 1
            label = f"{subj} certificate {i} of {len(mine)}"
            for name, ok, said in certificate_rows(cert, lic, lic_jws, claim, subj, wp, now):
                chk("G5", f"{label}: {name}", ok, said)
            t_rows = certificate_rows(tampered(cert), lic, lic_jws, claim, subj, wp, now)
            chk("G5", f"{label}: a changed byte fails", not all(ok for _, ok, _ in t_rows), f"{sum(1 for _, ok, _ in t_rows if not ok)} checks red")
    if not held:
        not_measured("G5", "offline verification of the certificates the subjects hold",
                     f"none of the {len(subjects)} frames it sees publishes a certificate under its licence now; the gate script runs this "
                     "suite while one is held")
    return rows
