"""Offline check of a regulatory certificate (V0674 74-SV, order gwo_d2188b1c3c6e660924656852; 71-RG4's offline walk, now in the SDK).

A regulator frame (a public authority's frame) certifies another frame for a jurisdiction and a domain. Its certificate is a compact JWS
(typ ``tp-regulatory-certificate+jws``) signed with the regulator's licence key, and a certified frame publishes it on its registry card
(``compliance.regulatory_certificates``). This module checks one with NOTHING but public documents, no account and no registry code:

  - the network genesis's licence document  (``https://<genesis>/.well-known/federation-licence.json``: its root certificate and key)
  - the regulator's licence document         (``https://<regulator>/.well-known/federation-licence.json``: its frame licence)
  - the authority's binding                  (``https://<binding domain>/.well-known/theprotocol-regulator.json``, the domain the claim names)
  - the regulator's withdrawal list          (``https://<regulator>/.well-known/regulatory-certificates.json``)

``verify_certificate(certificate, genesis_licence=, regulator_licence=, binding=, withdrawal_list=, subject_trust_domain=)`` answers a
``CertificateReport``: one ``Check`` per rule (``CHECK_IDS``, in order), ``ok`` only when every one passed, and ``demonstration`` when the
certificate comes from a DEMONSTRATION regulator (V0674 74-DM: such a certificate covers no regulated act on a production registry). It never
raises: a document it cannot read fails the checks that need it, with the reason.

  genesis_root        the genesis's root certificate verifies with the key it publishes, and is a genesis certificate
  licence_signed      the regulator's licence is a frame licence for the regulator, signed by the genesis (and names the genesis's root)
  licence_current     the regulator's licence has not expired
  claim               the licence carries a regulator claim (roles.regulator, a public authority)
  signature           the certificate verifies with the key the regulator's licence certifies, under its own typ
  licence_named       the certificate names the regulator's licence it was signed under (its sha256)
  subject             the certificate names the frame it is for
  covers              the claim covers the certificate's jurisdiction and domain, and the domain is one a rail acts on (financial)
  binding_signature   the authority's binding is signed with the key it carries
  binding_recorded    the binding is the one the licence's claim records and the certificate names (sha256)
  binding_names       the binding names the regulator's frame and the licence key the licence certifies
  binding_current     the binding has not expired
  not_expired         the certificate has not expired
  withdrawals_signed  the regulator's withdrawal list verifies with the regulator's licence key and names the regulator
  not_withdrawn       the certificate is not on the withdrawal list
  demonstration_mark  a demonstration regulator's certificate says so (V0674 74-DM): a demonstration claim's certificate without the mark fails

Command line:
    python -m theprotocol.registry.regulatory_certificate --subject <frame> [--cert FILE] [--regulator <td>] [--genesis <td>]
fetches the public documents over HTTPS once (the certificate from the subject's card unless ``--cert`` names one), checks everything locally,
prints one line per check and the verdict, and exits 0 when it PASSED, 1 when it FAILED. Requires ``cryptography`` (pip install 'theprotocol-sdk[verify]').
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import sys
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from ._needs import MISSING, cryptography_missing

CERT_TYP = "tp-regulatory-certificate+jws"
CERT_KIND = "tp.regulatory.certificate.v1"
BINDING_KIND = "tp.regulator.binding.v1"
ACTING_DOMAINS = ("financial",)

CHECK_IDS = ("genesis_root", "licence_signed", "licence_current", "claim", "signature", "licence_named", "subject", "covers",
             "binding_signature", "binding_recorded", "binding_names", "binding_current", "not_expired", "withdrawals_signed",
             "not_withdrawn", "demonstration_mark")

SAYS = {
    "genesis_root": "the genesis root verifies with its own published key",
    "licence_signed": "the regulator's frame licence is signed by the genesis",
    "licence_current": "the regulator's licence is current",
    "claim": "the licence carries a regulator claim",
    "signature": "the certificate verifies with the regulator's licence key",
    "licence_named": "it names the regulator's licence it was signed under",
    "subject": "it names this frame as its subject",
    "covers": "the claim covers the certificate's jurisdiction and domain",
    "binding_signature": "the authority's binding is signed with the key it carries",
    "binding_recorded": "the binding is the one the licence's claim records (sha256)",
    "binding_names": "the binding names this regulator and its licence key",
    "binding_current": "the binding is current",
    "not_expired": "the certificate has not expired",
    "withdrawals_signed": "the regulator's withdrawal list verifies",
    "not_withdrawn": "the certificate is not on the withdrawal list",
    "demonstration_mark": "a demonstration regulator's certificate says so",
}


@dataclass
class Check:
    id: str
    ok: bool
    detail: str = ""


@dataclass
class CertificateReport:
    ok: bool
    checks: List[Check]
    demonstration: bool = False
    facts: Dict[str, Any] = field(default_factory=dict)

    def check(self, check_id: str) -> Check:
        return next(c for c in self.checks if c.id == check_id)

    def lines(self) -> List[str]:
        out = [f"{'ok  ' if c.ok else 'FAIL'} {SAYS[c.id]}" + (f" ({c.detail})" if c.detail else "") for c in self.checks]
        if self.demonstration:
            out.append("DEMONSTRATION: issued by a demonstration regulator; it covers no regulated act on a production registry")
        bad = [c.id for c in self.checks if not c.ok]
        n = len(self.checks)
        out.append(f"OFFLINE VERIFY {'PASSED' if not bad else 'FAILED'} ({n - len(bad)} of {n})" + ("" if not bad else ": " + ", ".join(bad)))
        return out


# ── the primitives (the registry's own formats: services/federation_licence, regulator_role) ────────────────────────────────────────

def _dec(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def thumbprint(jwk: Dict[str, Any]) -> str:
    """RFC 7638 thumbprint of an Ed25519 JWK (the `kid` the registry signs with)."""
    return _b64u(hashlib.sha256(json.dumps({"crv": jwk["crv"], "kty": jwk["kty"], "x": jwk["x"]}, sort_keys=True,
                                           separators=(",", ":")).encode()).digest())


def _canon(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")


def _verify_jws(token: Any, jwk: Any) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    """(payload, header) when `token` verifies with the Ed25519 `jwk`, else (None, header-or-{}). Never raises."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        h, p, s = str(token).split(".")
        hdr = json.loads(_dec(h))
    except Exception:  # noqa: BLE001 — not a compact JWS
        return None, {}
    try:
        if hdr.get("alg") != "EdDSA" or not isinstance(jwk, dict) or (hdr.get("kid") and hdr["kid"] != thumbprint(jwk)):
            return None, hdr
        Ed25519PublicKey.from_public_bytes(_dec(jwk["x"])).verify(_dec(s), f"{h}.{p}".encode("ascii"))
        payload = json.loads(_dec(p))
        return (payload if isinstance(payload, dict) else None), hdr
    except (InvalidSignature, ValueError, KeyError, TypeError):
        return None, hdr


def _payload_unverified(token: Any) -> Dict[str, Any]:
    try:
        p = json.loads(_dec(str(token).split(".")[1]))
        return p if isinstance(p, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _time(v: Any) -> Optional[dt.datetime]:
    try:
        t = dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else None


def _doc(v: Any) -> Dict[str, Any]:
    if isinstance(v, dict):
        return v
    try:
        d = json.loads(v)
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


# ── the check ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def verify_certificate(certificate: Any, *, genesis_licence: Any, regulator_licence: Any, binding: Any, withdrawal_list: Any,
                       subject_trust_domain: str, now: Optional[dt.datetime] = None) -> CertificateReport:
    """Check a regulatory certificate against the public documents (see the module's text). `binding` is the authority's document as
    served (text) or parsed; `withdrawal_list` is the served document ({"list": jws}) or the JWS itself."""
    now = now or dt.datetime.now(dt.timezone.utc)
    checks: List[Check] = []

    def chk(cid: str, ok: Any, detail: str = "") -> None:
        checks.append(Check(cid, bool(ok), detail))

    gdoc, rdoc = _doc(genesis_licence), _doc(regulator_licence)
    root, _ = _verify_jws(gdoc.get("certificate"), gdoc.get("key"))
    chk("genesis_root", root is not None and root.get("type") == "genesis", str(gdoc.get("trust_domain") or ""))
    gkey = (root or {}).get("key") or gdoc.get("key")
    lic, _ = _verify_jws(rdoc.get("certificate"), gkey if root is not None else None)
    root_hash = hashlib.sha256(str(gdoc.get("certificate") or "").encode()).hexdigest()
    iss_licence = ((lic or {}).get("iss") or {}).get("licence")
    unverified = _payload_unverified(certificate)
    reg_td = str(((unverified.get("regulator") or {}).get("trust_domain")) or "").strip().lower()
    lic_sub = str((((lic or {}).get("sub") or {}).get("trust_domain")) or "").strip().lower()
    chk("licence_signed", lic is not None and lic.get("type") == "frame" and lic_sub == reg_td and (iss_licence in (None, root_hash)),
        lic_sub or "the licence does not verify with the genesis's key")
    lic = lic or {}
    exp = lic.get("exp")
    chk("licence_current", isinstance(exp, (int, float)) and exp > now.timestamp(),
        f"expires {dt.datetime.fromtimestamp(exp, dt.timezone.utc).date()}" if isinstance(exp, (int, float)) else "no expiry")
    claim = ((lic.get("roles") or {}).get("regulator") if isinstance(lic.get("roles"), dict) else None) or {}
    chk("claim", isinstance(claim, dict) and claim.get("kind") == "public_authority", str(claim.get("authority") or ""))

    pay, hdr = _verify_jws(certificate, lic.get("key"))
    chk("signature", pay is not None and hdr.get("typ") == CERT_TYP and pay.get("kind") == CERT_KIND, f"typ {hdr.get('typ')}")
    pay = pay or {}
    reg = pay.get("regulator") if isinstance(pay.get("regulator"), dict) else {}
    chk("licence_named", reg.get("licence_hash") == hashlib.sha256(str(rdoc.get("certificate") or "").encode()).hexdigest())
    subj = str(((pay.get("subject") or {}).get("trust_domain")) or "").strip().lower()
    chk("subject", bool(subj) and subj == str(subject_trust_domain or "").strip().lower(), subj)
    jur, dom = pay.get("jurisdiction"), pay.get("domain")
    chk("covers", jur in (claim.get("jurisdictions") or []) and dom in (claim.get("domains") or []) and dom in ACTING_DOMAINS,
        f"{jur} {dom}, permitted {pay.get('permitted_actions')}")

    bdoc = _doc(binding)
    bp = bdoc.get("payload") if isinstance(bdoc.get("payload"), dict) else {}
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        Ed25519PublicKey.from_public_bytes(_dec(bdoc["key"]["x"])).verify(
            _dec(bdoc["signature"]["value"]), json.dumps(bp, sort_keys=True, separators=(",", ":"), default=str).encode())
        bsig = bp.get("kind") == BINDING_KIND
    except Exception:  # noqa: BLE001 — no document, no key or no signature is no binding
        bsig = False
    chk("binding_signature", bsig)
    bsha = hashlib.sha256(_canon(bdoc)).hexdigest() if bdoc else None
    chk("binding_recorded", bsha is not None and bsha == (claim.get("binding") or {}).get("sha256") == reg.get("binding_sha256"))
    lkey = lic.get("key") if isinstance(lic.get("key"), dict) else None
    chk("binding_names", bool(bp) and str(bp.get("trust_domain") or "").lower() == reg_td and lkey is not None
        and bp.get("licence_key") == thumbprint(lkey), str(bp.get("trust_domain") or ""))
    until = _time(bp.get("valid_until"))
    chk("binding_current", until is not None and until > now, f"until {bp.get('valid_until')}")

    cexp = _time(pay.get("expires_at"))
    chk("not_expired", cexp is not None and cexp > now, f"until {pay.get('expires_at')}")
    wl = withdrawal_list.get("list") if isinstance(withdrawal_list, dict) else withdrawal_list
    wp, _ = _verify_jws(wl, lkey)
    chk("withdrawals_signed", wp is not None and str(wp.get("issuer") or "").lower() == reg_td)
    h = hashlib.sha256(str(certificate or "").encode("ascii", "replace")).hexdigest()
    withdrawn = [w.get("hash") for w in ((wp or {}).get("withdrawn") or []) if isinstance(w, dict)]
    chk("not_withdrawn", wp is not None and h not in withdrawn, f"a list of {len(withdrawn)}")

    claim_demo, cert_demo = claim.get("demonstration") is True, pay.get("demonstration") is True
    chk("demonstration_mark", not (claim_demo and not cert_demo),
        "a demonstration regulator" if claim_demo else ("marked demonstration" if cert_demo else "a regulator"))
    return CertificateReport(ok=all(c.ok for c in checks), checks=checks, demonstration=claim_demo or cert_demo, facts=pay)


# ── the command line: the public documents fetched once, everything checked locally ─────────────────────────────────────────────────

def _get(url: str) -> str:
    import urllib.request
    with urllib.request.urlopen(url, timeout=30) as r:          # noqa: S310 — https only, the URLs below
        return r.read().decode("utf-8")


def main(argv: List[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m theprotocol.registry.regulatory_certificate",
                                 description="Check a regulatory certificate offline against public documents.")
    ap.add_argument("--subject", required=True, help="the certified frame's trust domain (its card carries the certificate)")
    ap.add_argument("--cert", help="a file holding the certificate (else the first one on the subject's card)")
    ap.add_argument("--regulator", help="the regulator's trust domain (else the one the certificate names)")
    ap.add_argument("--genesis", help="pin the network genesis's trust domain (else the one the regulator's licence names, said so)")
    a = ap.parse_args(argv)
    if cryptography_missing():
        print(MISSING)
        return 2
    if a.cert:
        cert = open(a.cert, encoding="utf-8").read().strip()
    else:
        card = json.loads(_get(f"https://{a.subject}/.well-known/registry-card.json"))
        certs = ((card.get("compliance") or {}).get("regulatory_certificates") or [])
        if not certs:
            print(f"FAIL {a.subject}'s card carries no regulatory certificate")
            return 1
        cert = certs[0]
    reg = a.regulator or str(((_payload_unverified(cert).get("regulator") or {}).get("trust_domain")) or "")
    rdoc = json.loads(_get(f"https://{reg}/.well-known/federation-licence.json"))
    gen = a.genesis or str(((_payload_unverified(rdoc.get("certificate")).get("iss") or {}).get("trust_domain")) or "")
    if not a.genesis:
        print(f"note the genesis is the one the regulator's licence names: {gen} (pass --genesis to pin it)")
    gdoc = json.loads(_get(f"https://{gen}/.well-known/federation-licence.json"))
    claim = ((_payload_unverified(rdoc.get("certificate")).get("roles") or {}).get("regulator") or {})
    bdomain = str(((claim.get("binding") or {}).get("domain")) or reg)
    binding = _get(f"https://{bdomain}/.well-known/theprotocol-regulator.json")
    wl = json.loads(_get(f"https://{reg}/.well-known/regulatory-certificates.json"))
    report = verify_certificate(cert, genesis_licence=gdoc, regulator_licence=rdoc, binding=binding, withdrawal_list=wl,
                                subject_trust_domain=a.subject)
    print("\n".join(report.lines()))
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
