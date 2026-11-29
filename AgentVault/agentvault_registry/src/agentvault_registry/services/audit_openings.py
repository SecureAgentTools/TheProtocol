"""V0671 71-A7 (order gwo_2a90f22d66d48e16ccbc7bd8; DESIGN_2026-11-21_REGULATOR_FRAME_AUDITOR_RAIL.md section 3.1, "Openings"): ZKP openings
delivered under an audit grant.

An attestation proves a rule held for figures its agent COMMITTED to (a Poseidon2 commitment the circuit outputs); it does not show them. Under a
developer or an organization grant the auditor asks for the opening of one attestation's commitment, and the attestation's own agent answers
with the private figures and the salt SEALED to a key the grant names. The registry carries the sealed opening and never holds the key to read
it; the auditor opens it and checks it offline (theprotocol-sdk, theprotocol.registry.audit_openings: it re-runs the policy's own circuit with
the opened figures and refuses an opening whose commitment is not the attestation's). An opening never reaches the ledger or a public surface.

  set_key   the grantee names its X25519 public key on its grant (32 bytes, base64)
  request   the grantee asks for one attestation's opening: the grant live, a developer or organization grant, its key named, the attestation
            verified and of the grant's subject (the developer's own agents; the organization's agents)
  pending   an agent's requests waiting for it, each with the key to seal to and the HPKE info to seal under
  deliver   the attestation's own agent posts the sealed opening; only the shape is checked (the registry cannot open it)
  the read  `openings`, a read of both scopes: the grant's delivered openings, sealed, served and logged like every read (so 71-A6's manifest
            records each one's digest)

The envelope (theprotocol-sdk makes and opens it) is HPKE, RFC 9180, base mode, the suite DHKEM(X25519, HKDF-SHA256), HKDF-SHA256,
AES-256-GCM (cryptography's hazmat.primitives.hpke, single-shot): {"alg": ALG, "enc": base64 of the 32-byte encapsulated key, "ct": base64 of
the ciphertext}, sealed under `info_for(grant, attestation, agent)`, which binds the opening to its grant, its attestation and its agent (the
library's single-shot API takes no associated data; a different info derives a different key and the opening does not open).
"""
from __future__ import annotations

import base64
import datetime as dt
import logging
import secrets
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

ALG = "HPKE-base-X25519-HKDFSHA256-AES256GCM"   # RFC 9180 suite: KEM 0x0020, KDF 0x0001, AEAD 0x0002
SCOPES = ("developer", "organization")
MAX_CT = 16 * 1024


def info_for(grant_id: str, attestation_id: str, agent_did: str) -> str:
    """The HPKE info an opening is sealed under: it binds the opening to its grant, its attestation and its agent."""
    return f"tp.audit.opening.v1|{grant_id}|{attestation_id}|{agent_did}"


def _b64(s: Any, n: Optional[int] = None, max_len: Optional[int] = None) -> Optional[bytes]:
    try:
        raw = base64.b64decode(str(s), validate=True)
    except (ValueError, TypeError):
        return None
    if n is not None and len(raw) != n:
        return None
    if max_len is not None and not (0 < len(raw) <= max_len):
        return None
    return raw


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _iso(t: Optional[dt.datetime]) -> Optional[str]:
    return None if t is None else (t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)).isoformat()


async def _grantee_grant(db: Any, actor: Any, grant_id: str) -> Any:
    from agentvault_registry.services import audit_grants as ag
    ag._require_enabled()
    grant = await ag._grant(db, grant_id)
    if grant is None or grant.grantee_developer_id is None or int(grant.grantee_developer_id) != int(actor.id):
        raise ag.AuditRefusal(404, "not_found", ag.NOT_FOUND)
    if not ag.live(grant, _now()):
        raise ag.AuditRefusal(403, ag.state_of(grant, _now()), f"this grant is {ag.state_of(grant, _now())}")
    return grant


async def set_key(db: Any, actor: Any, grant_id: str, key_b64: Any) -> Dict[str, Any]:
    from agentvault_registry.services import audit_grants as ag
    grant = await _grantee_grant(db, actor, grant_id)
    if not key_usable(key_b64):
        raise ag.AuditRefusal(422, "opening_key", "the opening key is an X25519 public key the HPKE suite accepts: 32 bytes, base64")
    grant.opening_key = str(key_b64)
    await db.commit()
    return {"grant_id": grant.id, "opening_key": grant.opening_key}


def key_usable(key_b64: Any) -> bool:
    """32 bytes, and the HPKE suite seals to it (a degenerate point the library refuses is refused here, when the key is named)."""
    raw = _b64(key_b64, 32)
    if raw is None:
        return False
    try:
        from cryptography.hazmat.primitives import hpke
        from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey
        hpke.Suite(hpke.KEM.X25519, hpke.KDF.HKDF_SHA256, hpke.AEAD.AES_256_GCM).encrypt(
            b"", X25519PublicKey.from_public_bytes(raw), info=b"tp.audit.opening.key-check")
        return True
    except Exception:  # noqa: BLE001 — refused by the library, refused here
        return False


async def _subject_owns(db: Any, grant: Any, agent: Any) -> bool:
    from agentvault_registry.services import audit_grants as ag
    issuer = await ag._issuer_still_holds(db, grant)
    if issuer is None or agent is None:
        return False
    if grant.scope_kind == "developer":
        return int(agent.creator_developer_id or 0) == int(issuer.id)
    return str(getattr(agent, "organization_id", None) or "") == str(grant.scope_ref or "")


def public(o: Any) -> Dict[str, Any]:
    return {"id": o.id, "grant_id": o.grant_id, "attestation_id": o.attestation_id, "agent_did": o.agent_did, "state": o.state,
            "requested_at": _iso(o.requested_at), "delivered_at": _iso(o.delivered_at)}


async def request(db: Any, actor: Any, grant_id: str, attestation_id: Any) -> Dict[str, Any]:
    from sqlalchemy import select
    from agentvault_registry import models
    from agentvault_registry.services import audit_grants as ag
    grant = await _grantee_grant(db, actor, grant_id)
    if grant.scope_kind not in SCOPES:
        raise ag.AuditRefusal(403, "out_of_scope", "openings are asked under a developer or an organization grant")
    if not grant.opening_key:
        raise ag.AuditRefusal(409, "no_opening_key", "name the key the opening is sealed to first (PUT .../opening-key)")
    att_id = str(attestation_id or "")
    try:
        import uuid as _uuid
        att = await db.get(models.Attestation, _uuid.UUID(att_id))
    except (ValueError, TypeError):
        att = None
    agent = None if att is None else (await db.execute(select(models.Agent).where(models.Agent.did == att.agent_did))).scalar_one_or_none()
    if att is None or not att.verified or not await _subject_owns(db, grant, agent):
        raise ag.AuditRefusal(404, "no_attestation", "no verified attestation of this grant's subject by that id")
    existing = (await db.execute(select(models.AuditOpening).where(models.AuditOpening.grant_id == grant.id,
                                                                    models.AuditOpening.attestation_id == att_id))).scalar_one_or_none()
    if existing is not None:
        return public(existing)
    o = models.AuditOpening(id="aop_" + secrets.token_hex(16), grant_id=grant.id, attestation_id=att_id, agent_did=att.agent_did,
                            state="requested", requested_by=f"developer:{actor.id}", requested_at=_now())
    db.add(o)
    await db.commit()
    ag._notice("audit.opening_requested", await ag._audited_people(db, grant), title="An auditor asks to open an attestation",
               message=f"Under a {grant.scope_kind} grant, for attestation {att_id} ({att.circuit_id}). Your agent answers it sealed.")
    return public(o)


async def pending(db: Any, agent: Any) -> Dict[str, Any]:
    from sqlalchemy import select
    from agentvault_registry import models
    from agentvault_registry.services import audit_grants as ag
    ag._require_enabled()
    rows = (await db.execute(select(models.AuditOpening, models.AuditGrant)
                             .join(models.AuditGrant, models.AuditGrant.id == models.AuditOpening.grant_id)
                             .where(models.AuditOpening.agent_did == agent.did, models.AuditOpening.state == "requested")
                             .order_by(models.AuditOpening.requested_at))).all()
    now = _now()
    return {"openings": [{**public(o), "alg": ALG, "seal_to": g.opening_key, "info": info_for(o.grant_id, o.attestation_id, o.agent_did)}
                         for o, g in rows if ag.live(g, now) and g.opening_key]}


async def deliver(db: Any, agent: Any, opening_id: str, sealed: Any) -> Dict[str, Any]:
    from agentvault_registry import models
    from agentvault_registry.services import audit_grants as ag
    ag._require_enabled()
    o = await db.get(models.AuditOpening, str(opening_id or ""))
    if o is None or o.agent_did != agent.did:
        raise ag.AuditRefusal(404, "not_found", "no opening asked of this agent by that id")
    grant = await ag._grant(db, o.grant_id)
    if grant is None or not ag.live(grant, _now()):
        raise ag.AuditRefusal(403, "grant_ended", "the grant this opening was asked under has ended")
    if o.state != "requested":
        raise ag.AuditRefusal(409, "already_delivered", "this opening was delivered already")
    s = sealed if isinstance(sealed, dict) else {}
    ct = _b64(s.get("ct"), max_len=MAX_CT)
    if s.get("alg") != ALG or _b64(s.get("enc"), 32) is None or ct is None or len(ct) < 16:
        raise ag.AuditRefusal(422, "sealed", f"a sealed opening is {{alg: {ALG}, enc: 32 bytes, ct: 16 to {MAX_CT} bytes}}, base64 (RFC 9180)")
    o.sealed = {"alg": ALG, "enc": s["enc"], "ct": s["ct"]}
    o.state, o.delivered_at = "delivered", _now()
    await db.commit()
    if grant.grantee_developer_id is not None:
        ag._notice("audit.opening_delivered", [int(grant.grantee_developer_id)], title="An opening you asked for arrived",
                   message=f"For attestation {o.attestation_id}, sealed to your key. Read it under the grant and check it offline.")
    return public(o)


async def read_openings(db: Any, grant: Any, issuer: Any) -> List[Dict[str, Any]]:
    """The read `openings`: the grant's delivered openings, sealed, with the associated data to open them under."""
    from sqlalchemy import select
    from agentvault_registry import models
    rows = (await db.execute(select(models.AuditOpening).where(models.AuditOpening.grant_id == grant.id, models.AuditOpening.state == "delivered")
                             .order_by(models.AuditOpening.delivered_at))).scalars().all()
    return [{**public(o), "sealed": o.sealed, "info": info_for(o.grant_id, o.attestation_id, o.agent_did)} for o in rows]
