"""V0671 71-A6 (order gwo_2ac6c541618daff094397732; DESIGN_2026-11-21_REGULATOR_FRAME_AUDITOR_RAIL.md section 3.1, "the evidence bundle";
revision 2 point 2, no fourth signing format): the signed manifest of one audit grant's reads.

What the registry signs is the read log, never the answers: each read under a grant records the digest of the exact answer it served
(audit_grants.answer_digest, mig 0252). The manifest lists every read in the order served, a Merkle root over them, the grant it was served
under and who issued it, signed in the attestation bundle's own format (services/attestation_signer: canonical JSON with sorted keys and
tight separators, the `signature` field blank while signing, Ed25519, the key the registry publishes at GET
/api/v1/attestations/signing-pubkey). The auditor keeps the answers; theprotocol-sdk (theprotocol.registry.audit_evidence) joins the two
into one archive and checks it offline: the signature, the root, and every answer against its signed digest. A changed answer, a dropped or
added read, or an edited manifest fails.

The Merkle tree (RFC 6962's rule, so a leaf can never pass for a node): a leaf hash is sha256(0x00 || canonical(leaf)), a node is
sha256(0x01 || left || right), an odd node is carried up unpaired, and the root of no reads is sha256 of nothing. The SDK holds its own copy
of this rule; tests/test_audit_evidence_v0671_db.py pins both to one golden vector.

The manifest also carries, best-effort, this registry's signed card whole (its own signature over its own fields) and the frame's SPIRE trust
bundle, so the archive names who signed it as of the day it was made; and the event store's settled seq when the store serves it (71-A4's
cut, SUPPLY_CUT_ENABLED). Each is null when it cannot be read; none is needed for the offline check.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

KIND = "tp.audit.evidence.v1"
TRUST_BUNDLE_PATH = "/certs/bundle.0.pem"
TRUST_BUNDLE_MAX = 64 * 1024


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def leaf_hash(leaf: Dict[str, Any]) -> bytes:
    return hashlib.sha256(b"\x00" + canonical(leaf)).digest()


def merkle_root(leaves: List[Dict[str, Any]]) -> str:
    level = [leaf_hash(x) for x in leaves]
    if not level:
        return hashlib.sha256(b"").hexdigest()
    while len(level) > 1:
        nxt = [hashlib.sha256(b"\x01" + level[i] + level[i + 1]).digest() for i in range(0, len(level) - 1, 2)]
        if len(level) % 2:
            nxt.append(level[-1])
        level = nxt
    return level[0].hex()


def _iso(t: Optional[dt.datetime]) -> Optional[str]:
    if t is None:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)).isoformat()


def leaf_of(i: int, r: Any) -> Dict[str, Any]:
    """One read as the manifest lists it (the read log's own columns, nothing of the answer but its digest)."""
    leaf = {"i": i, "read": r.read_name, "endpoint": r.endpoint, "params_sha256": r.params_sha256, "rows_returned": int(r.rows_returned or 0),
            "answer_sha256": getattr(r, "answer_sha256", None), "read_at": _iso(r.read_at),
            "reader": (f"developer:{r.reader_developer_id}" if r.reader_developer_id is not None else (r.reader_remote or None))}
    stamp = getattr(r, "cross_root", None)
    if isinstance(stamp, dict) and stamp:      # V0686 86-AG: a read under a grant to an auditor of another network names its treaty (no key otherwise)
        leaf["cross_root"] = stamp
    return leaf


async def _settled_seq() -> Optional[int]:
    try:
        from agentvault_registry.routers import teg_transactions as tt
        out = await tt._es_get("/api/v1/projections/settled-seq", params={"timeout_s": 2})
        return int(out["settled_seq"]) if isinstance(out, dict) and "settled_seq" in out else None
    except Exception:  # noqa: BLE001 — the cut is context, never a condition of the manifest
        return None


async def _signed_card(db: Any) -> Optional[Dict[str, Any]]:
    try:
        from agentvault_registry.services.registry_card_builder import build_registry_card
        return await build_registry_card(db, sign=True)
    except Exception as e:  # noqa: BLE001
        logger.info("[AUDIT-EVIDENCE] the registry card was not added: %s", type(e).__name__)
        return None


def _trust_bundle() -> Optional[str]:
    try:
        p = Path(TRUST_BUNDLE_PATH)
        if p.is_file() and p.stat().st_size <= TRUST_BUNDLE_MAX:
            return p.read_text()
    except OSError:
        pass
    return None


async def manifest(db: Any, actor: Any, grant_id: str) -> Dict[str, Any]:
    """The signed manifest of a grant's reads, for its grantee or its audited side (anyone else: the grant is not found)."""
    from sqlalchemy import select
    from agentvault_registry import models
    from agentvault_registry.services import attestation_signer
    from agentvault_registry.services import audit_grants as ag
    from agentvault_registry.services import federation_licence as fl
    ag._require_enabled()
    grant = await ag._grant(db, grant_id)
    if grant is None or not (grant.grantee_developer_id == actor.id or await ag._audited_side(db, grant, actor.id)):
        raise ag.AuditRefusal(404, "not_found", ag.NOT_FOUND)
    rows = (await db.execute(select(models.AuditGrantRead).where(models.AuditGrantRead.grant_id == grant.id)
                             .order_by(models.AuditGrantRead.read_at, models.AuditGrantRead.id))).scalars().all()
    reads = [leaf_of(i, r) for i, r in enumerate(rows)]
    pub = ag.public(grant)
    granted = {k: pub.get(k) for k in ("id", "scope_kind", "scope_ref", "purpose", "reference", "granted_by_developer_id",
                                       "grantee_developer_id", "grantee_remote_registry", "grantee_remote_identity", "presence_method",
                                       "created_at", "expires_at", "revoked_at", "state")}
    if pub.get("cross_root"):                  # V0686 86-AG: the grant's own stamp, only on a grant that has one
        granted["cross_root"] = pub["cross_root"]
    body: Dict[str, Any] = {
        "kind": KIND,
        "issued_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "grant": granted,
        "issuer": {"trust_domain": fl.local_trust_domain(), "signing_pubkey_b64": attestation_signer.get_pubkey_b64(),
                   "registry_card": await _signed_card(db), "trust_bundle_pem": _trust_bundle()},
        "cut": {"settled_seq": await _settled_seq()},
        "read_count": len(reads),
        "reads": reads,
        "merkle_root": merkle_root(reads),
        "signature": "",
    }
    # the attestation bundle's signer: it sets signature_alg and signature_pubkey_id and signs the canonical body
    signed = attestation_signer.sign_bundle(json.loads(canonical(body)))
    return signed
