"""§RELEASECHANNEL: the kit's reader of the signed release channel (frame-update.py imports it beside itself).

The same document, the same public key and the same version rules as the registry's
`agentvault_registry/core/release_channel.py` (tests pin the key identical; the vectors in the CLI's tests pin the
rules). Nothing in a document is trusted before its signature verifies: unsigned or altered means "no channel".
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from typing import Any, Dict, List, Optional, Tuple

RELEASE_PUBKEY_B64 = "uo4QBdIX1BlSn3Kq08My/ba0+ZLroVWWz/vqnJliVIQ="
# Every key a document may be signed with. One today; a second key joins this list a release before it is used alone.
RELEASE_PUBKEYS_B64 = (RELEASE_PUBKEY_B64,)
SCHEMA = "theprotocol-release/1"
DEFAULT_URL = "https://theprotocol.cloud/downloads/frame-kit/latest.json"
KINDS = ("stable", "hotfix", "security")
KIND_RANK = {"stable": 0, "hotfix": 1, "security": 2}
MAX_BYTES = 1_000_000

_KIT_VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-(alpha|beta|rc)\.(\d+))?$")
_SOFTWARE_VERSION_RE = re.compile(r"V(\d{3,6})$")
_PRE_RANK = {"alpha": 0, "beta": 1, "rc": 2}


def canonical(doc: Dict[str, Any]) -> bytes:
    body = {k: v for k, v in doc.items() if k != "signature"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def kid_of(pub: bytes) -> str:
    return hashlib.sha256(pub).hexdigest()[:16]


def keys_that_count(pubkey_b64: Optional[str] = None) -> List[bytes]:
    """Every key of the baked list, unless the caller names one, which then counts alone."""
    keys = [base64.b64decode(v) for v in ([pubkey_b64] if pubkey_b64 else RELEASE_PUBKEYS_B64)]
    if not keys or any(len(k) != 32 for k in keys):
        raise ValueError("the release public key is not a 32-byte Ed25519 key")
    return keys


SIGNATURE_FIELDS = ("signature", "signature_next")


def signed_bytes(doc: Dict[str, Any], field: str) -> bytes:
    """What a signature field is made over: `signature_next` over the document without either field, `signature` over the
    document with `signature_next` in it, so a reader that knows only `signature` goes on verifying."""
    if field == "signature_next":
        doc = {k: v for k, v in doc.items() if k != "signature_next"}
    return canonical(doc)


def check_signature(doc: Dict[str, Any], pubkey_b64: Optional[str] = None) -> Tuple[bool, str]:
    """(ok, reason): `signature` or `signature_next` was made by a key that counts. The key is the one the field's `kid`
    names; each is tried when it names none. Never raises."""
    why = ""
    try:
        keys = keys_that_count(pubkey_b64)
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        for field in SIGNATURE_FIELDS:
            sig = doc.get(field)
            if not isinstance(sig, dict):
                continue
            if sig.get("alg") != "Ed25519":
                why = why or f"unsupported signature algorithm {sig.get('alg')!r}"
                continue
            named = [k for k in keys if not sig.get("kid") or sig.get("kid") == kid_of(k)]
            if not named:
                why = why or "signed by a key this reader does not carry"
                continue
            for pub in named:
                try:
                    Ed25519PublicKey.from_public_bytes(pub).verify(base64.b64decode(str(sig.get("sig") or "")), signed_bytes(doc, field))
                    return True, "ok"
                except Exception as exc:  # noqa: BLE001 — every failure is one answer: not verified
                    why = why or f"signature does not verify ({type(exc).__name__})"
    except Exception as exc:  # noqa: BLE001
        why = why or f"signature does not verify ({type(exc).__name__})"
    return False, why or "unsigned"


def verify(doc: Any, pubkey_b64: Optional[str] = None) -> Tuple[bool, str]:
    """(ok, reason). Never raises."""
    if not isinstance(doc, dict):
        return False, "not a JSON object"
    ok, why = check_signature(doc, pubkey_b64)
    if not ok:
        return False, why
    if doc.get("schema") != SCHEMA:
        return False, f"unknown schema {doc.get('schema')!r}"
    rels = doc.get("releases")
    if not isinstance(rels, list) or not rels or not all(isinstance(r, dict) and r.get("version") for r in rels):
        return False, "no releases"
    for r in rels:
        if r.get("kind") not in KINDS:
            return False, f"release {r.get('version')} has an unknown kind {r.get('kind')!r}"
    return True, "ok"


def parse_kit_version(s: Optional[str]) -> Optional[Tuple[int, int, int, int, int]]:
    m = _KIT_VERSION_RE.match((s or "").strip())
    if not m:
        return None
    major, minor, patch, pre, n = m.groups()
    return (int(major), int(minor), int(patch), _PRE_RANK[pre] if pre else 3, int(n) if n else 0)


def parse_software_version(s: Optional[str]) -> Optional[int]:
    m = _SOFTWARE_VERSION_RE.search((s or "").strip())
    return int(m.group(1)) if m else None


def is_newer(candidate: Dict[str, Any], running: Dict[str, Any]) -> Optional[bool]:
    rk, ck = parse_kit_version(running.get("kit_version")), parse_kit_version(candidate.get("version"))
    if rk is not None and ck is not None:
        return ck > rk
    rs = parse_software_version(running.get("software_version"))
    cs = parse_software_version(candidate.get("registry_software_version"))
    if rs is not None and cs is not None:
        return cs > rs
    return None


def running_from_version_string(local: Optional[str]) -> Dict[str, Any]:
    """An operator's VERSION line is either a kit version (the public lineage) or a software version string (the
    author's own lineage); `is_newer` compares like with like."""
    if parse_kit_version(local):
        return {"kit_version": local, "software_version": None}
    return {"kit_version": None, "software_version": local}


def assess(doc: Dict[str, Any], running: Dict[str, Any]) -> Dict[str, Any]:
    releases = [r for r in (doc.get("releases") or []) if isinstance(r, dict) and r.get("version")]
    latest = releases[0] if releases else None
    newer: List[Dict[str, Any]] = []
    comparable = True
    for r in releases:
        verdict = is_newer(r, running)
        if verdict is None:
            comparable = False
            continue
        if verdict:
            newer.append(r)
    kind = "stable"
    for r in newer:
        if KIND_RANK.get(r.get("kind"), 0) > KIND_RANK[kind]:
            kind = r["kind"]
    return {"latest": latest, "newer": newer, "update_available": bool(newer), "kind": kind if newer else None,
            "comparable": comparable}


def find_release(doc: Dict[str, Any], version: str) -> Optional[Dict[str, Any]]:
    for r in doc.get("releases") or []:
        if isinstance(r, dict) and r.get("version") == version:
            return r
    return None
