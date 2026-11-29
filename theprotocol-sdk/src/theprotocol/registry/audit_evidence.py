"""Offline check of an audit grant's evidence bundle (V0671 71-A6, order gwo_2ac6c541618daff094397732).

An auditor reads a frame under an audit grant; every answer it received is recorded by the frame as a digest in the grant's read log. The
frame serves the grant's MANIFEST (GET /api/v1/audit-grants/{id}/evidence): every read in the order served, each with the sha256 of its
answer, a Merkle root over them, signed with the frame's attestation bundle key (the key it publishes at
GET /api/v1/attestations/signing-pubkey), in the attestation bundle's format:

    canonical JSON = json.dumps(doc, sort_keys=True, separators=(",", ":")) (non-ASCII escaped), UTF-8, with "signature" set to "" while
    signing; signature = base64 Ed25519 over those bytes; "signature_alg": "Ed25519", "signature_pubkey_id": sha256(pubkey)[:16] hex.

The EVIDENCE BUNDLE is the manifest and the answers the auditor kept, one archive:

    {"kind": "tp.audit.evidence.bundle.v1", "manifest": {...}, "answers_jsonl": "<one answer per line, canonical JSON, in read order>\\n"}

``make_bundle(manifest, answers)`` builds it; ``verify_bundle(bundle, pubkey_b64)`` checks it with nothing but the frame's public key, no network,
years later. It answers (ok, reason):

  signature  the manifest does not verify with the key (one byte of it changed, or another key signed it)
  root       the manifest's Merkle root is not the root of its reads
  count      the manifest's read_count is not the number of reads it lists, or the bundle holds another number of answers
  answer     an answer is not the one the frame served: its digest is not its read's (changed, reordered, or swapped)
  kind       not a manifest or bundle of this kind
  malformed  anything else wrong with the shape; never an exception

The Merkle tree (RFC 6962's rule): leaf = sha256(0x00 || canonical(read)), node = sha256(0x01 || left || right), an odd node carried up
unpaired, the root of no reads sha256 of nothing. The frame's code holds the same rule (AgentVault services/audit_evidence.py); both are
pinned to one golden vector.

Command line:  python -m theprotocol.registry.audit_evidence <bundle.json> <pubkey_b64>   exits 0 and prints VALID, or 1 and NOT VALID and why.
Requires ``cryptography`` (pip install 'theprotocol-sdk[verify]').
"""
from __future__ import annotations

import base64
import hashlib
import json
import sys
from dataclasses import dataclass
from typing import Any, Dict, List, Optional
from ._needs import MISSING, cryptography_missing

MANIFEST_KIND = "tp.audit.evidence.v1"
BUNDLE_KIND = "tp.audit.evidence.bundle.v1"


@dataclass(frozen=True)
class EvidenceResult:
    ok: bool
    reason: Optional[str] = None
    detail: Optional[str] = None
    grant_id: Optional[str] = None
    reads: int = 0

    def __bool__(self) -> bool:
        return self.ok


def canonical(doc: Any) -> bytes:
    return json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8")


def answer_digest(answer: Any) -> str:
    """sha256 of an answer as received (the parsed JSON body of the read), canonicalized."""
    return hashlib.sha256(canonical(answer)).hexdigest()


def merkle_root(reads: List[Dict[str, Any]]) -> str:
    level = [hashlib.sha256(b"\x00" + canonical(r)).digest() for r in reads]
    if not level:
        return hashlib.sha256(b"").hexdigest()
    while len(level) > 1:
        nxt = [hashlib.sha256(b"\x01" + level[i] + level[i + 1]).digest() for i in range(0, len(level) - 1, 2)]
        if len(level) % 2:
            nxt.append(level[-1])
        level = nxt
    return level[0].hex()


def _no(reason: str, detail: str = "") -> EvidenceResult:
    return EvidenceResult(False, reason, detail or None)


def verify_manifest(manifest: Any, pubkey_b64: str) -> EvidenceResult:
    """The manifest alone: its kind, its signature with the frame's key, its root and its count."""
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:  # pragma: no cover
        return _no("malformed", "the check needs the cryptography package (pip install 'theprotocol-sdk[verify]')")
    if not isinstance(manifest, dict) or manifest.get("kind") != MANIFEST_KIND:
        return _no("kind", f"not a {MANIFEST_KIND}")
    reads = manifest.get("reads")
    if not isinstance(reads, list) or not all(isinstance(r, dict) for r in reads):
        return _no("malformed", "the manifest lists no reads")
    if manifest.get("signature_alg") not in (None, "Ed25519"):
        return _no("signature", f"unsupported signature_alg {manifest.get('signature_alg')!r}")
    try:
        sig = base64.b64decode(str(manifest.get("signature") or ""), validate=True)
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(pubkey_b64, validate=True))
    except (ValueError, TypeError):
        return _no("malformed", "the signature or the key is not base64 of the right length")
    if not sig:
        return _no("signature", "the manifest carries no signature")
    try:
        key.verify(sig, canonical({**manifest, "signature": ""}))
    except InvalidSignature:
        return _no("signature", "the manifest does not verify with this key")
    if manifest.get("merkle_root") != merkle_root(reads):
        return _no("root", "the Merkle root is not the root of the reads listed")
    if manifest.get("read_count") != len(reads):
        return _no("count", f"read_count {manifest.get('read_count')!r} against {len(reads)} reads listed")
    return EvidenceResult(True, grant_id=(manifest.get("grant") or {}).get("id"), reads=len(reads))


def make_bundle(manifest: Dict[str, Any], answers: List[Any]) -> Dict[str, Any]:
    """One archive: the manifest and the answers the auditor received, in the order it read them."""
    return {"kind": BUNDLE_KIND, "manifest": manifest,
            "answers_jsonl": "".join(canonical(a).decode("utf-8") + "\n" for a in answers)}


def verify_bundle(bundle: Any, pubkey_b64: str) -> EvidenceResult:
    """The whole archive: the manifest (as verify_manifest), then every answer against its read's signed digest, in order."""
    if not isinstance(bundle, dict) or bundle.get("kind") != BUNDLE_KIND:
        return _no("kind", f"not a {BUNDLE_KIND}")
    m = verify_manifest(bundle.get("manifest"), pubkey_b64)
    if not m.ok:
        return m
    text = bundle.get("answers_jsonl")
    if not isinstance(text, str):
        return _no("malformed", "the bundle carries no answers")
    try:
        answers = [json.loads(line) for line in text.splitlines() if line.strip()]
    except ValueError:
        return _no("malformed", "an answer line is not JSON")
    reads = bundle["manifest"]["reads"]
    if len(answers) != len(reads):
        return _no("count", f"{len(answers)} answers for {len(reads)} reads")
    for r, a in zip(reads, answers):
        if r.get("answer_sha256") != answer_digest(a):
            return _no("answer", f"the answer to read {r.get('i')} ({r.get('read')}) is not the one served")
    return m


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2:
        print("usage: python -m theprotocol.registry.audit_evidence <bundle.json> <pubkey_b64>")
        return 2
    if cryptography_missing():
        print(MISSING)
        return 2
    try:
        with open(args[0], "r", encoding="utf-8") as f:
            bundle = json.load(f)
    except (OSError, ValueError) as e:
        print(f"NOT VALID: {e}")
        return 1
    r = verify_bundle(bundle, args[1])
    if r.ok:
        print(f"VALID: grant {r.grant_id}, {r.reads} read(s), every answer the one the frame served, signed by the key given")
        return 0
    print(f"NOT VALID: {r.reason}: {r.detail}")
    return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
