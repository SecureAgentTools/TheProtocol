"""Offline verifier of the reports a registry signs: an organization's release report, a signed change record (V0667 D7, order
gwo_0f317438b7dfc6dfacd3e9b7) and the periodic report of an organization's compliance pack (V0691).

The registry serves, for a release line of an organization (a code distribution), a signed ENVELOPE:

    {"envelope_version": 1, "registry_spiffe_id": ..., "kind": "distribution.release.report" | "distribution.change.record" |
     "compliance.pack.report", "subject": <the release, the change id or the organization's report>,
     "digest": <sha256 hex of the canonical JSON of "report">, "report": {...},
     "signature": {"alg": "EdDSA", "kid": "<spiffe_id>#<rotation_seq>", "signed_canonical": [...], "value": <base64url>}}

The signature is the registry's card key's (the key published at /.well-known/registry-jwks.json) over the canonical JSON of {registry_spiffe_id, kind, subject, digest}. Canonical JSON is the registry card's
own: ``json.dumps(doc, sort_keys=True, separators=(",", ":"))`` (non-ASCII escaped), UTF-8.

``verify_distribution_envelope(envelope, jwks)`` needs the document and the registry's published keys, and nothing else: no network. It answers (ok, reason):

  digest    the report's digest is not the envelope's: one byte of the report changed (or it was added to or cut)
  signature the signature does not verify with the key the kid names (a re-made digest over an altered report lands here)
  no_key    the JWKS holds no key of that kid (nor the archive, when one is given)
  revoked   the archive publishes the key as revoked: it verifies nothing (V0678 78-JA)
  outside_window the report's own signed generated_at lies outside the archived key's window: retired keys sign nothing
  no_signed_time the report carries no signed time with a zone (generated_at; the periodic report: issued_at) to place it in its archived key's window
  kind      the kind is not one of the three, or the report does not say the same kind as the envelope
  counts    the report's own counts disagree with the changes it lists (signed, but the registry's own statement contradicts itself)
  signed_fields the document names another list of signed fields than the four this verifier checks
  malformed anything else wrong with the shape; never an exception

The list of signed fields is THIS module's, never the document's: a document that names any other list (only the digest, say) is refused (signed_fields).

The periodic report has no list of changes: its number and the previous report's digest let a reader who holds the reports see that
one is missing or changed.

A record signed long ago names a key that may have left the JWKS (a retired key stays there 7 days). Give the registry's
ARCHIVE (/.well-known/registry-jwks-archive.json) as ``archive`` and it is read ONLY when the JWKS lacks the kid: a key it
publishes as ``retired`` verifies the record only when the report's own signed ``generated_at`` lies inside the key's
window (``window.from`` .. ``window.until``, both ends included); a key published as ``revoked`` verifies nothing. The same
rule as the registry's (agentvault_registry.services.registry_key_archive.key_from_archive).

Command line:  python -m theprotocol.registry.distribution_report <document.json> <jwks.json> [<archive.json>]   exits 0 and prints VALID, or 1 and prints NOT VALID and why.
Requires ``cryptography`` (pip install 'theprotocol-sdk[verify]').
"""
from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import json
import sys
from dataclasses import dataclass
from typing import Any, Dict, List, Optional
from ._needs import MISSING, cryptography_missing

REPORT_KIND = "distribution.release.report"
RECORD_KIND = "distribution.change.record"
PACK_KIND = "compliance.pack.report"
SIGNED_PATHS = ["registry_spiffe_id", "kind", "subject", "digest"]


@dataclass(frozen=True)
class VerifyResult:
    ok: bool
    reason: Optional[str] = None
    kind: Optional[str] = None
    subject: Optional[str] = None
    changes: Optional[int] = None

    def __bool__(self) -> bool:
        return self.ok


def _canonical(doc: Any) -> bytes:
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def _b64url_dec(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _no(reason: str) -> VerifyResult:
    return VerifyResult(False, reason)


def _parse_time(value: Any) -> Optional[_dt.datetime]:
    if not isinstance(value, str) or not value:
        return None
    try:
        t = _dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo is not None else None


def key_from_archive(kid: str, archive: Any, signed_at: Any):
    """The archived public JWK that may verify a record of this kid signed at ``signed_at``, or (None, reason): revoked
    verifies nothing; a retired key only for a record whose own signed time lies inside its window, both ends included."""
    keys = archive.get("keys") if isinstance(archive, dict) else None
    entry = next((k for k in keys if isinstance(k, dict) and k.get("kid") == kid), None) if isinstance(keys, list) else None
    if entry is None:
        return None, "no_key"
    if entry.get("state") == "revoked":
        return None, "revoked"
    window = entry.get("window") if isinstance(entry.get("window"), dict) else {}
    start, until = _parse_time(window.get("from")), _parse_time(window.get("until"))
    if entry.get("state") != "retired" or start is None or until is None:
        return None, "malformed"
    t = _parse_time(signed_at)
    if t is None:
        return None, "no_signed_time"
    if not (start <= t <= until):
        return None, "outside_window"
    return entry, "in_window"


def verify_distribution_envelope(envelope: Any, jwks: Any, archive: Any = None) -> VerifyResult:
    """Verify a report the registry signed (release report, change record, periodic report) against its published keys. Never raises on malformed input; ImportError only when ``cryptography`` is missing."""
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError as e:  # pragma: no cover - env-dependent
        raise ImportError("verify_distribution_envelope requires the 'cryptography' package (pip install 'theprotocol-sdk[verify]')") from e
    if not isinstance(envelope, dict) or not isinstance(jwks, dict):
        return _no("malformed")
    report, digest, sig = envelope.get("report"), envelope.get("digest"), envelope.get("signature")
    kind, subject = envelope.get("kind"), envelope.get("subject")
    if not isinstance(report, dict) or not isinstance(digest, str) or not isinstance(sig, dict) or not isinstance(sig.get("kid"), str) or not isinstance(sig.get("value"), str):
        return _no("malformed")
    if kind not in (REPORT_KIND, RECORD_KIND, PACK_KIND) or report.get("kind") != kind or not isinstance(subject, str):
        return _no("kind")
    if sig.get("signed_canonical") != SIGNED_PATHS:
        return _no("signed_fields")
    if hashlib.sha256(_canonical(report)).hexdigest() != digest:
        return _no("digest")
    keys = jwks.get("keys")
    jwk = next((k for k in keys if isinstance(k, dict) and k.get("kid") == sig["kid"]), None) if isinstance(keys, list) else None
    if jwk is None and archive is not None:             # V0678 78-JA: a retired key, from the registry's archive
        jwk, why = key_from_archive(sig["kid"], archive, report.get("issued_at" if kind == PACK_KIND else "generated_at"))
        if jwk is None:
            return _no(why)
    if jwk is None:
        return _no("no_key")
    try:
        public = Ed25519PublicKey.from_public_bytes(_b64url_dec(str(jwk["x"])))
        public.verify(_b64url_dec(sig["value"]), _canonical({p: envelope.get(p) for p in SIGNED_PATHS}))
    except (InvalidSignature, KeyError, ValueError, TypeError):
        return _no("signature")
    changes: Optional[int] = None
    if kind == REPORT_KIND:
        listed = report.get("changes")
        counts = report.get("counts")
        if not isinstance(listed, list) or not isinstance(counts, dict) or counts.get("changes") != len(listed):
            return _no("counts")
        changes = len(listed)
    elif kind == RECORD_KIND:
        changes = 1 if isinstance(report.get("change"), dict) else 0
    return VerifyResult(True, None, kind, subject, changes)


def verify_files(document_path: str, jwks_path: str, archive_path: Optional[str] = None) -> VerifyResult:
    with open(document_path, "r", encoding="utf-8") as f:
        envelope = json.load(f)
    with open(jwks_path, "r", encoding="utf-8") as f:
        jwks = json.load(f)
    archive = None
    if archive_path:
        with open(archive_path, "r", encoding="utf-8") as f:
            archive = json.load(f)
    return verify_distribution_envelope(envelope, jwks, archive)


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) not in (2, 3):
        print("usage: python -m theprotocol.registry.distribution_report <document.json> <jwks.json> [<archive.json>]")
        return 2
    if cryptography_missing():
        print(MISSING)
        return 2
    try:
        r = verify_files(args[0], args[1], args[2] if len(args) == 3 else None)
    except (OSError, ValueError) as e:
        print(f"NOT VALID: {e}")
        return 1
    if r.ok:
        counted = "" if r.changes is None else f" ({r.changes} change(s))"
        print(f"VALID: {r.kind} {r.subject}{counted}, signed by the registry's published key")
        return 0
    print(f"NOT VALID: {r.reason}")
    return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
