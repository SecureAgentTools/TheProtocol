"""V0678 78-JA (Guild gwo_a0ddc184e7eacd6d5624fd64): a retired signing key stays available to verify what it signed.

/.well-known/registry-jwks.json keeps its meaning: the keys that sign now, and the earlier ones inside their 7-day grace.
Records signed with the card key live much longer than that (a code distribution's release report or change record, a
federation ballot), and a third party checks them only against the keys the registry publishes, so each became
unverifiable a week after its key retired. The archive, /.well-known/registry-jwks-archive.json, publishes every retired
card key with its WINDOW (from the moment it first signed to the moment it was retired, its rotation) and its STATE:

  retired   it signed inside its window and signs nothing since (its private half is removed at retirement)
  revoked   it was revoked for compromise: it verifies NOTHING, whatever a record's time says

The archive serves the RE-VERIFICATION of records already received and kept (a stored ballot, a release report, a change
record); a record ARRIVING now (a ballot at its receipt) is checked against the JWKS alone, or a leaked retired key could
sign a backdated record today (session-code's review of 78-JA). A re-verifier asks the archive only when the published keys
do not carry the record's key, and accepts the archived key only when the record's OWN signed time (a ballot's cast_at, a
report's generated_at, both inside the signed bytes) lies inside that key's window. A record dated after its key's window is refused: whoever holds a key after its retirement is
not the registry. This module is the one rule (`key_from_archive`), pure, for every verifier in the registry; the SDK's
offline verifier (theprotocol.registry.distribution_report) carries the same rule, word for word.
"""
from __future__ import annotations

import datetime as _dt
from typing import Any, Dict, Iterable, Optional, Tuple

ARCHIVE_PATH = "/.well-known/registry-jwks-archive.json"
ARCHIVE_VERSION = 1
STATES = ("retired", "revoked")

# reasons key_from_archive answers (a verifier maps them onto its own words)
NO_KEY = "no_key"                 # the archive does not carry this kid either
REVOKED = "revoked"               # the key was revoked for compromise: it verifies nothing
NO_SIGNED_TIME = "no_signed_time"  # the record carries no readable signed time (ISO 8601 with a zone)
OUTSIDE_WINDOW = "outside_window"  # the record says it was signed before its key existed or after it retired
MALFORMED = "malformed"           # the archive's entry for this kid cannot be read


def _iso(ts: Optional[_dt.datetime]) -> Optional[str]:
    if ts is None:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=_dt.timezone.utc)
    return ts.astimezone(_dt.timezone.utc).isoformat()


def parse_time(value: Any) -> Optional[_dt.datetime]:
    """An ISO 8601 time WITH a zone, or None (a time without a zone says nothing about when)."""
    if not isinstance(value, str) or not value:
        return None
    try:
        t = _dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo is not None else None


def is_archived(row: Any) -> bool:
    """A row the archive publishes: retired by a rotation (expires_at set) or revoked."""
    return getattr(row, "expires_at", None) is not None or getattr(row, "revoked_at", None) is not None


def archive_entry(row: Any) -> Dict[str, Any]:
    """One archived key: its public JWK, kid, algorithm, state and window. The private half is never read here."""
    jwk = dict(row.public_jwk) if isinstance(getattr(row, "public_jwk", None), dict) else {}
    jwk["kid"] = f"{row.registry_spiffe_id}#{row.rotation_seq}"
    jwk["alg"] = row.algorithm
    jwk["use"] = "sig"
    revoked = getattr(row, "revoked_at", None) is not None
    jwk["state"] = "revoked" if revoked else "retired"
    jwk["window"] = {"from": _iso(row.created_at), "until": _iso(getattr(row, "retired_at", None) or getattr(row, "revoked_at", None))}
    if revoked:
        jwk["revoked_at"] = _iso(row.revoked_at)
        jwk["revoked_reason"] = getattr(row, "revoked_reason", None)
    return jwk


def archive_document(rows: Iterable[Any]) -> Dict[str, Any]:
    """The archive: every retired or revoked key, newest first per identity. Pure."""
    keys = [archive_entry(r) for r in rows if is_archived(r)]
    return {"archive_version": ARCHIVE_VERSION, "keys": keys,
            "about": ("Retired and revoked signing keys of this registry. A retired key verifies a record only when the "
                      "record's own signed time lies inside its window; a revoked key verifies nothing. The keys that sign "
                      "now are at /.well-known/registry-jwks.json.")}


def key_from_archive(kid: str, archive: Any, signed_at: Any) -> Tuple[Optional[Dict[str, Any]], str]:
    """The archived public key that may verify a record of this kid signed at `signed_at`, or (None, reason).

    Revoked verifies nothing, whatever the time; a retired key only for a record whose own signed time lies inside its
    window, both ends included (the next key was minted in the same transaction that retired this one)."""
    keys = archive.get("keys") if isinstance(archive, dict) else None
    entry = next((k for k in keys if isinstance(k, dict) and k.get("kid") == kid), None) if isinstance(keys, list) else None
    if entry is None:
        return None, NO_KEY
    if entry.get("state") == "revoked":
        return None, REVOKED
    if entry.get("state") != "retired":
        return None, MALFORMED
    window = entry.get("window") if isinstance(entry.get("window"), dict) else {}
    start, until = parse_time(window.get("from")), parse_time(window.get("until"))
    if start is None or until is None:
        return None, MALFORMED
    t = signed_at if isinstance(signed_at, _dt.datetime) else parse_time(signed_at)
    if t is None or t.tzinfo is None:
        return None, NO_SIGNED_TIME
    if not (start <= t <= until):
        return None, OUTSIDE_WINDOW
    return entry, "in_window"
