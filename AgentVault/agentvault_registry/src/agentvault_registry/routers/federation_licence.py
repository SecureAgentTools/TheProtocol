"""§FEDLICENCE (2026-09-28): the routes of the signed federation licence (services/federation_licence.py).

Public (anyone may verify a licence without trusting the frame that shows it):
  GET  /.well-known/federation-licence.json          this registry's own network licence (the card's block)
  GET  /.well-known/federation-licences.json         the signed list of every licence this registry issued
  GET  /api/v1/federation/licence/own | /list        the same two, on the path a frame's federation proxy serves
  GET  /api/v1/public/federation/licences/{hash}     one licence this registry issued, as issued
  GET  /api/v1/federation/licence/verdicts           what this registry decided about each peer (its TEG copies it)
  GET  /api/v1/federation/licence/root-list          this network's genesis's signed list (V0685 85-B1: the genesis its
                                                     own, a frame the copy it verified), for a partner root's frames
Federation (mTLS, this frame's own operators):
  GET  /api/v1/federation/licence/mine               an operator's own licence + its frame's network licence
  GET  /api/v1/federation/licence/refused            the registries this frame refuses, for its own operators
Admin (admin_federation):
  POST /api/v1/admin/federation/licence/key          this frame's licence-signing public key (minted on first call)
  POST /api/v1/admin/federation/licence/genesis      the genesis ceremony (only where FEDERATION_GENESIS_TRUST_DOMAIN
                                                     names this registry's own trust domain; once)
  POST /api/v1/admin/federation/licence/issue        a frame licence (genesis only) or an operator licence
  POST /api/v1/admin/federation/licence/install      install the network licence a genesis issued to this frame
  POST /api/v1/admin/federation/licence/{hash}/revoke|suspend|reinstate
  GET  /api/v1/admin/federation/licence/issued       what this registry issued
  GET  /api/v1/admin/federation/licence/status       mode, root, own verdict, every peer's verdict, the last cycle
  POST /api/v1/admin/federation/licence/refresh      run one verdict cycle now (proofs; the worker runs it anyway)
V0685 85-B1 (partner roots):
  POST /api/v1/admin/federation/licence/partner      sign a partner certificate for another network's genesis (genesis
                                                     only); revoked, suspended and reinstated by the routes above
  GET  /api/v1/admin/federation/partners             the partner roots this registry knows, its opt-ins, their frames
  POST /api/v1/admin/federation/partners/opt-in      this frame accepts frames of a partner root
  POST /api/v1/admin/federation/partners/withdraw    this frame withdraws that (a local act; a cycle runs at once):
                                                     V0685 85-B3: the treaty drains, or with `emergency` is severed
  POST /api/v1/admin/federation/partners/binding     V0685 85-B3X: the host script asks it before it imports a peer's
                                                     bundle: the issuer binding is put on here and on the TEG first
  POST /api/v1/admin/treaty/held/{act}/{reference}   V0687 87-TG (admin_enforcement): end delivered work that nobody can pay
                                                     since the treaty it ran under ended: its units go back, or it is paid
                                                     (V0688 87-TC: Guild orders and contracts)
V0673 73-R2 (a regulator frame serves the authority's binding of it; REGULATOR_ROLE_ENABLED for the writes):
  GET    /.well-known/theprotocol-regulator.json      the stored binding, byte for byte (404 when none is stored)
  PUT    /api/v1/admin/federation/regulator-binding   store it: refused unless it binds THIS frame's trust domain and licence key
  GET    /api/v1/admin/federation/regulator-binding   what is stored, and whether it still verifies against this frame now
  DELETE /api/v1/admin/federation/regulator-binding   remove it (the file then answers 404)
"""
from __future__ import annotations

import logging
import os
from typing import Annotated, Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Security
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import models, security
from agentvault_registry.config import settings
from agentvault_registry.core import unread
from agentvault_registry.core.federation_auth import require_peer_registry_identity
from agentvault_registry.core.mainframe_gate import require_mainframe_only
from agentvault_registry.database import get_db
from agentvault_registry.services import federation_licence as fl
from agentvault_registry.services import parent_refusals

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Federation Licence"])

_HASH_RE = r"^[0-9a-f]{64}$"


def _public_name() -> str:
    return (os.environ.get("REGISTRY_FEDERATION_NAME") or getattr(settings, "REGISTRY_NAME", "") or
            fl.local_trust_domain())[:255]


def _public_url() -> str:
    from agentvault_registry.services.registry_card_builder import _public_web_url
    return _public_web_url()


def _is_operator() -> bool:
    return bool((os.getenv("OPERATOR_DID") or "").strip())


# ---------------------------------------------------------------------------------------------------------------------
# public
# ---------------------------------------------------------------------------------------------------------------------

# the same two reads under /api/v1/federation/licence/: a frame's federation proxy (nginx-federation, the mTLS lane its
# peers dial) serves /api/v1/federation/ and three named well-known files only, so a peer's sync worker fetches THESE
@router.get("/.well-known/federation-licence.json")
@router.get("/api/v1/federation/licence/own")
async def well_known_own_licence(db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    """This registry's network licence, exactly as its card derives it (state, hash, certificate, chain, and on a frame
    its licence-signing public key and operator policy). A peer verifies the certificate itself; the state is only
    this registry's own reading."""
    block = await fl.card_block(db, is_operator=_is_operator())
    return {"trust_domain": fl.local_trust_domain(), "name": _public_name(), **block}


@router.get("/.well-known/federation-licences.json")
@router.get("/api/v1/federation/licence/list")
async def well_known_issued_list(db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    """The signed list of every licence this registry issued: the revocation source verifiers read. The payload is
    repeated unsigned for humans; a verifier reads the one inside the JWS. An operator issues nothing and creates no key
    (its card key has no passphrase at rest), so it answers 404."""
    if _is_operator():
        raise HTTPException(status_code=404, detail="an operator issues no licences; its frame's list names it")
    if await fl.active_key_jwk(db) is None:
        # a public GET never mints a key: a frame that has issued nothing and holds no licence key has no list to sign
        return {"jws": None, "payload": None, "count": 0,
                "note": "this registry holds no licence key and has issued no licence"}
    jws, payload = await fl.issued_list_jws(db, public_name=_public_name())
    return {"jws": jws, "payload": payload, "count": len(payload.get("licences") or [])}


@router.get("/api/v1/federation/licence/root-list")
async def root_list_mirror(db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    """V0685 85-B1: this network's genesis's signed licence list, for the frames of a partner root, which read it through
    any frame of this network they federate with: the genesis serves its own, a frame the copy it verified and kept. The
    genesis's key signs it and its signed time dates it, so a frame can serve it but cannot change or re-date it."""
    if _is_operator():
        raise HTTPException(status_code=404, detail="an operator serves no list; its frame does")
    gtd = fl.genesis_trust_domain()
    if not gtd:
        raise HTTPException(status_code=404, detail="no network is configured here")
    if gtd == fl.local_trust_domain():
        if await fl.active_key_jwk(db) is None:
            raise HTTPException(status_code=404, detail="this genesis holds no licence key yet")
        jws, payload = await fl.issued_list_jws(db, public_name=_public_name())
        return {"jws": jws, "issuer": gtd, "generated_at": payload.get("generated_at"), "source": "genesis"}
    row = await fl.stored_list(db, gtd)
    if row is None:
        raise HTTPException(status_code=404, detail="this frame holds no verified copy of its genesis's list yet")
    return {"jws": row.jws, "issuer": gtd, "generated_at": fl._ts(row.generated_at),
            "verified_at": row.verified_at.isoformat() if row.verified_at else None, "source": "mirror"}


@router.get("/api/v1/public/federation/licences/{cert_hash}")
async def public_licence_lookup(cert_hash: str = Path(..., pattern=_HASH_RE),
                                db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    row = (await db.execute(
        select(models.FederationLicenceCert).where(
            models.FederationLicenceCert.hash == cert_hash, models.FederationLicenceCert.role == "issued",
        )
    )).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="no licence with that hash was issued by this registry")
    states = await fl.own_issued_states(db)
    return {**fl.cert_row_brief(row), "state": states.get(row.hash, row.state), "certificate": row.jws,
            "issuer_name": _public_name()}


@router.get("/api/v1/federation/licence/verdicts")
async def licence_verdicts() -> Dict[str, Any]:
    """The licence verdict this registry reached about each peer trust domain, its mode, and the domains it refuses.
    Its own TEG copies this and refuses the same domains on the cross-TEG legs (2026-09-28: the cross-TEG
    cut-off on a revoke), so a revoked or suspended frame is cut off at the TEGs as well as the registries. Not
    secret: every frame publishes its own licence and the genesis publishes the list of every licence it issued."""
    from agentvault_registry.core import mtls_auth
    # V0687 87-PC: from rows read within a few seconds, not the minute the other callers accept: the age of a partner's last
    # check is judged against the clock now, and a copy a minute old dropped a partner the table said was checked seconds ago
    await mtls_auth.refresh_peer_trust_domains(max_age=mtls_auth.ROUTE_PEER_COPY_MAX_AGE_SECONDS)
    await mtls_auth.refresh_binding_holds()
    await mtls_auth.refresh_draining_until()
    return mtls_auth.licence_verdicts_snapshot()


# ---------------------------------------------------------------------------------------------------------------------
# federation (a frame's own operators)
# ---------------------------------------------------------------------------------------------------------------------

@router.get("/api/v1/federation/licence/mine", dependencies=[Depends(require_mainframe_only)])
async def operator_asks_for_its_licence(
    spiffe_id: str = Depends(require_peer_registry_identity),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """An operator of THIS frame asks for its licence over mTLS. While this frame's operator policy auto-issues (his
    word: free for now), the first ask issues it; the frame's own network licence and root ride along. A frame whose
    licensing is off (FEDERATION_LICENCE_MODE=off, the source default) answers 409 and issues nothing."""
    if fl.licence_mode() == "off":
        raise HTTPException(status_code=409, detail="licensing is off on this frame (FEDERATION_LICENCE_MODE=off)")
    try:
        answer = await fl.parent_answer_for_operator(db, spiffe_id=spiffe_id, public_name=_public_name())
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    await db.commit()
    return answer


@router.get("/api/v1/federation/licence/refused", dependencies=[Depends(require_mainframe_only)])
async def operator_asks_what_is_refused(
    spiffe_id: str = Depends(require_peer_registry_identity),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """V0691 90-SM: which registries this frame refuses (quarantine, blacklist, an ended licence), for its own operators:
    before money moves with a sibling an operator asks here (services/parent_refusals)."""
    if not fl._operator_slug_from_spiffe(spiffe_id, fl.local_trust_domain()):
        raise HTTPException(status_code=403, detail="only this frame's own operators read this list here")
    return {"refused": await parent_refusals.refused_here(db)}


# ---------------------------------------------------------------------------------------------------------------------
# admin
# ---------------------------------------------------------------------------------------------------------------------

_admin = [Security(security.require_admin_flag("admin_federation"))]


class GenesisBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: Optional[str] = Field(None, max_length=500, pattern=r"^https://")


class IssueBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["frame", "operator"]
    trust_domain: str = Field(..., min_length=3, max_length=255)
    name: str = Field(..., min_length=1, max_length=255)
    url: Optional[str] = Field(None, max_length=500, pattern=r"^https://")
    spiffe: Optional[str] = Field(None, max_length=255, pattern=r"^spiffe://")
    key: Optional[Dict[str, Any]] = Field(None, description="frame licences: the frame's licence-signing public key "
                                                             "(an Ed25519 JWK, from its /.well-known/federation-licence.json)")
    plan: str = Field("", max_length=40, description="frame: founding | private | educational | research | non-profit (perpetual) | enterprise | government (365 days); "
                                                    "operator: empty = this frame's operator policy")
    days: Optional[int] = Field(None, ge=1, le=3650, description="empty = the plan's term (enterprise and government 365 days, the others perpetual)")
    # V0671 71-RG1: a frame licence's regulator role (REGULATOR_ROLE_ENABLED): {jurisdictions, domains, authority, binding_domain}
    regulator: Optional[Dict[str, Any]] = Field(None, description="frame licences: the regulator role, signed only once the authority's "
                                                                  "binding at https://<binding_domain>/.well-known/theprotocol-regulator.json verifies")


class InstallBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    certificate: str = Field(..., min_length=64, max_length=8192)
    chain: List[str] = Field(default_factory=list, max_length=4)


class StateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field("", max_length=240)


class PartnerIssueBody(BaseModel):
    """V0685 85-B1: the partner root's genesis certificate and the terms both roots agree to."""
    model_config = ConfigDict(extra="forbid")
    partner_genesis: str = Field(..., min_length=64, max_length=8192)
    terms: Dict[str, Any]


class OptInBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    trust_domain: str = Field(..., min_length=3, max_length=255)
    genesis_hash: str = Field(..., pattern=_HASH_RE)


class BindingBody(BaseModel):
    """V0685 85-B3X: what the host script (frame-federate) sends before it imports a peer's bundle."""
    model_config = ConfigDict(extra="forbid")
    trust_domain: str = Field(..., min_length=3, max_length=255)
    card: Dict[str, Any]                                   # the peer's registry card, as the script read it
    bundle_endpoint: str = Field(..., min_length=8, max_length=512)   # where the script fetches the bundle from
    wait: float = Field(15.0, ge=0, le=30)                 # how long this call waits for the binding to be honoured


class WithdrawBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    trust_domain: str = Field(..., min_length=3, max_length=255)
    reason: str = Field("", max_length=240)
    # V0685 85-B3: an emergency withdrawal drains with a sunset of 0, so the cycle run at once severs the treaty
    emergency: bool = False


class TreatyHeldBody(BaseModel):
    """V0687 87-TG: how an administrator ends delivered work that nobody can pay since the treaty it ran under ended."""
    model_config = ConfigDict(extra="forbid")
    ending: Literal["returned", "paid"] = Field(..., description="`returned`: the units go back to who set them aside. `paid`: a treaty with the "
                                                                 "worker's network runs again, and the worker is paid.")
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)] = Field(
        ..., description="Why, for the order's events. Anyone can read them.")


# ---------------------------------------------------------------------------------------------------------------------
# V0673 73-R2: the regulator binding this frame serves (services/regulator_role)
# ---------------------------------------------------------------------------------------------------------------------

@router.get("/.well-known/theprotocol-regulator.json")
async def well_known_regulator_binding(db: AsyncSession = Depends(get_db)):
    """The authority's signed binding of this frame, exactly as its administrator uploaded it, for the genesis to fetch over HTTPS and verify
    (services/regulator_role.fetch_binding). 404 when none is stored: never a guess."""
    from fastapi.responses import Response
    from agentvault_registry.services import regulator_role as rr
    row = await rr.stored_binding(db)
    if row is None:
        raise HTTPException(status_code=404, detail="no regulator binding is stored on this registry")
    return Response(content=bytes(row.content), media_type="application/json", headers={"Cache-Control": "no-cache"})


def _role_switched_on() -> None:
    from agentvault_registry.services import regulator_role as rr
    if not rr.enabled():
        raise HTTPException(status_code=403, detail="the regulator role is not switched on here (REGULATOR_ROLE_ENABLED)")


@router.put("/api/v1/admin/federation/regulator-binding", dependencies=[Depends(require_mainframe_only)])
async def put_regulator_binding(request: Request, current_developer: Any = Security(security.require_admin_flag("admin_federation")),
                                db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    """Store the authority's signed binding of this frame (the request body, a JSON document of at most 16 KB, kept byte for byte). Refused
    unless it binds THIS frame: its trust domain and the thumbprint of its active licence key, signed by the key it carries, still valid."""
    from agentvault_registry.services import regulator_role as rr
    _role_switched_on()
    raw = await request.body()
    try:
        out = await rr.store_binding(db, raw, developer_id=getattr(current_developer, "id", None))
    except rr.RoleRefusal as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    await db.commit()
    logger.warning("[regulator] binding stored sha256=%s valid_until=%s", out["sha256"][:16], out.get("valid_until"))
    return {"stored": True, **out}


@router.get("/api/v1/admin/federation/regulator-binding", dependencies=_admin)
async def regulator_binding_status(db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    from agentvault_registry.services import regulator_role as rr
    return await rr.binding_status(db)


@router.delete("/api/v1/admin/federation/regulator-binding", dependencies=[Depends(require_mainframe_only), *_admin])
async def delete_regulator_binding(db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    from agentvault_registry.services import regulator_role as rr
    _role_switched_on()
    row = await rr.stored_binding(db)
    if row is not None:
        await db.delete(row)
        await db.commit()
        logger.warning("[regulator] binding removed")
    return {"removed": row is not None}


@router.post("/api/v1/admin/federation/licence/key", dependencies=[Depends(require_mainframe_only), *_admin])
async def licence_key(db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    """This frame's licence-signing PUBLIC key, created on first call (the private half encrypted at rest). A genesis
    issues this frame's network licence for exactly this key; the frame then installs it."""
    row, _priv = await fl.get_or_create_key(db)
    await db.commit()
    return {"kid": row.kid, "key": dict(row.public_jwk), "trust_domain": fl.local_trust_domain()}


@router.post("/api/v1/admin/federation/licence/genesis", dependencies=[Depends(require_mainframe_only), *_admin])
async def genesis_ceremony(body: Optional[GenesisBody] = None, db: AsyncSession = Depends(get_db),
                           current: models.Developer = Depends(security.get_current_developer)) -> Dict[str, Any]:
    try:
        row, cert = await fl.issue(db, type_="genesis", sub={"url": (body.url if body and body.url else _public_url())},
                                   plan="genesis", days=None, public_name=_public_name(), created_by=current.id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    await db.commit()
    logger.warning("[fedlicence] GENESIS CEREMONY: %s self-issued the network root %s (admin %s)",
                   fl.local_trust_domain(), cert.hash, current.id)
    return {"hash": cert.hash, "certificate": cert.jws, "trust_domain": cert.sub_td, "state": "genesis",
            "pin_hint": "FEDERATION_GENESIS_CERT_HASH=" + cert.hash}


@router.post("/api/v1/admin/federation/licence/issue", dependencies=[Depends(require_mainframe_only), *_admin])
async def issue_licence(body: IssueBody, db: AsyncSession = Depends(get_db),
                        current: models.Developer = Depends(security.get_current_developer)) -> Dict[str, Any]:
    sub: Dict[str, Any] = {"trust_domain": body.trust_domain, "name": body.name, "url": body.url, "spiffe": body.spiffe}
    if body.key is not None:
        sub["key"] = body.key
    try:
        row, cert = await fl.issue(db, type_=body.type, sub=sub, plan=body.plan, days=body.days,
                                   public_name=_public_name(), created_by=current.id, regulator=body.regulator)
    except ValueError as exc:
        raise HTTPException(status_code=int(getattr(exc, "status", 422) or 422), detail=str(exc))
    root = await fl.get_cert(db, "root")
    await db.commit()
    return {**fl.cert_row_brief(row), "certificate": cert.jws,
            "chain": ([root.jws] if (body.type == "frame" and root is not None) else [])}


@router.post("/api/v1/admin/federation/licence/partner", dependencies=[Depends(require_mainframe_only), *_admin])
async def issue_partner_certificate(body: PartnerIssueBody, db: AsyncSession = Depends(get_db),
                                    current: models.Developer = Depends(security.get_current_developer)) -> Dict[str, Any]:
    """V0685 85-B1: sign a partner certificate for another network's genesis root (only the genesis signs one). It rides
    this network's list, so every frame of this network reads it at its next cycle; a frame accepts frames of that root
    only once its own administrator opted in. The terms come back in their canonical form with their hash: the partner
    root signs the same document for this network."""
    try:
        row, cert = await fl.issue_partner(db, partner_genesis=body.partner_genesis, terms=body.terms,
                                           public_name=_public_name(), created_by=current.id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    await db.commit()
    logger.warning("[fedlicence] partner certificate %s for the root %s signed (admin %s)", cert.hash[:16], cert.sub_td,
                   current.id)
    return {**fl.cert_row_brief(row), "certificate": cert.jws, "terms": row.terms,
            "terms_hash": fl.terms_hash(row.terms)}


async def _cycle_now() -> Dict[str, Any]:
    from agentvault_registry.background_tasks.federation_sync import licence_cycle
    from agentvault_registry.core import mtls_auth
    try:
        out = await licence_cycle()
    except Exception as exc:  # noqa: BLE001 - the act is recorded; the worker's own cycle follows anyway
        out = {"error": f"the cycle did not run now: {type(exc).__name__}"}
    await mtls_auth.refresh_peer_trust_domains(force=True)
    return out


def _treaty_brief(row: Any) -> Dict[str, Any]:
    """V0685 85-B3: what an opt-in row records about its treaty (services/partner_treaty)."""
    def _iso(d):
        return d.isoformat() if d is not None else None
    started = getattr(row, "drain_started_at", None)
    sunset = getattr(row, "drain_sunset_seconds", None)
    sunset_at = None
    if started is not None and sunset is not None:
        import datetime as _dt
        sunset_at = (started + _dt.timedelta(seconds=int(sunset))).isoformat()
    return {"treaty": fl.treaty_state_of(row), "genesis_hash": getattr(row, "partner_genesis_hash", None),
            "opted_in_at": _iso(getattr(row, "opted_in_at", None)), "drain_started_at": _iso(started),
            "drain_reason": getattr(row, "drain_reason", None), "drain_note": getattr(row, "drain_note", None),
            "drain_sunset_seconds": sunset, "sunset_at": sunset_at,
            "severed_at": _iso(getattr(row, "severed_at", None)), "sever_reason": getattr(row, "sever_reason", None),
            "withdrawn_at": _iso(getattr(row, "withdrawn_at", None)),
            "sever_report": getattr(row, "sever_report", None)}


async def _teg_fx_peers() -> Dict[str, Any]:
    """V0685 85-B3: what this frame's TEG says each named FX peer may take out of its reserve per window and took in the
    last one (GET /api/v1/admin/fx/peers there). Never raises: {"error": ...} when it cannot be read."""
    try:
        from agentvault_registry.routers.teg_integration import (TEG_ADMIN_API_KEY, TEG_API_BASE_URL, TEG_API_V1_PREFIX,
                                                                 _get_teg_client)
        resp = await _get_teg_client().get(f"{TEG_API_BASE_URL}{TEG_API_V1_PREFIX}/admin/fx/peers",
                                           headers={"Authorization": f"Bearer {TEG_ADMIN_API_KEY}"}, timeout=5.0)
        if resp.status_code != 200:
            return {"error": f"this frame's TEG answered HTTP {resp.status_code}"}
        body = resp.json()
        return body if isinstance(body, dict) else {"error": "this frame's TEG answered no object"}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"this frame's TEG could not be read: {type(exc).__name__}"}


@router.get("/api/v1/admin/federation/partners", dependencies=[Depends(require_mainframe_only), *_admin])
async def partners_status(db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    """V0685 85-B1: each partner root this network's list names (its partner certificate, the state, the terms hash),
    this frame's opt-in, the partner root's own list as last verified here, and the peer rows of its frames.

    V0685 85-B3: each treaty's state on this frame (active, draining, severed, with the drain's reason and sunset and what
    the sever did), the FX dead letters still open that name the root, and for each of its frames what this frame's TEG
    lets it take out of the FX reserve per window and what it took in the last one.

    V0686 86-TX: per frame the room between the two ledgers, each side in its own unit: `inbound`, what that frame may take out of this
    frame's reserve and holds reserved here; `outbound`, what this frame may take there by its ledger's last answer, how the treaty stands on
    that side, and the payouts promised to its payees. Each is null when there is nothing to say or it could not be read.

    V0687 87-TG: per root `guild_work`, the Guild orders awarded between the two networks that are not over yet: `here`, orders of this registry
    with a worker over there (also after the treaty's end), `there`, orders of that network's registries with a worker here, as far as room is
    kept for them on this frame's ledger. Null where it could not be read.

    V0688 87-TC: per root `contract_work`, the same for contracts: `here`, contracts of this registry whose provider is over there and that are not
    over yet; `there`, the rooms that network's registries keep on this frame's ledger for their contracts (one for each milestone)."""
    import time as _time
    from agentvault_registry.core.frame_currency import frame_currency
    from agentvault_registry.services import cross_root_reservations as crr
    from agentvault_registry.services import partner_treaty as pt
    now_ts = int(_time.time())
    root_row = await fl.get_cert(db, "root")
    root_cert, why = fl.verify_root(root_row.jws if root_row else None, genesis_td=fl.genesis_trust_domain(),
                                    pin=fl.genesis_cert_pin())
    roots: List[Dict[str, Any]] = []
    contexts: Dict[str, Any] = {}
    if root_cert is not None:
        contexts = await fl.partner_roots(db, root=root_cert, now_ts=now_ts)
        for ptd, ctx in sorted(contexts.items()):
            pc = fl.load_cert(ctx.certificate) if ctx.certificate else None
            roots.append({"trust_domain": ptd, "partner_certificate": pc.hash if pc else None, "state": ctx.state,
                          "terms_hash": (pc.partner or {}).get("terms_hash") if pc else None,
                          "valid_until": pc.exp if pc else None, "opted_in": ctx.opted_in_hash,
                          "their_list_signed_at": ctx.list_generated_at, "their_certificate_for_us": ctx.reciprocal,
                          "this_networks_list_read_at": ctx.listed_at})
    rows = (await db.execute(select(models.PeerRegistry).where(
        models.PeerRegistry.peer_type == fl.PARTNER).order_by(models.PeerRegistry.name))).scalars().all()
    treaties = await fl.newest_opt_ins(db)
    names = await fl.partner_root_domains(db)
    fx = await _teg_fx_peers() if treaties else {}
    usage = {fl.normalize_trust_domain(e.get("trust_domain")): e for e in (fx.get("peers") or [])
             if isinstance(e, dict)} if isinstance(fx, dict) else {}
    opt_ins: List[Dict[str, Any]] = []
    for td, r in sorted(treaties.items()):
        entry: Dict[str, Any] = {"trust_domain": td, **_treaty_brief(r)}
        try:
            async with db.begin_nested():   # a failed read costs neither this page's other reads nor its session
                letters = await pt.open_dead_letters(db, td)
            entry["open_dead_letters"], entry["open_dead_letter_count"] = letters[:50], len(letters)
        except Exception as exc:  # noqa: BLE001 - a page never fails on one read
            entry["open_dead_letters"], entry["open_dead_letter_count"] = None, None
            entry["open_dead_letters_error"] = type(exc).__name__
        frames = await pt.frame_domains_of_root(db, td, names, pt.subjects_of(contexts.get(td)))
        entry["frames"] = [{"trust_domain": f, "fx_cap": (usage.get(f) or {}).get("cap"),
                            "fx_used": (usage.get(f) or {}).get("used")} for f in frames]
        outbound: Dict[str, Any] = {}
        try:
            async with db.begin_nested():
                outbound = await crr.outbound_for_page(db, frames)
        except Exception as exc:  # noqa: BLE001 - a page never fails on one read
            logger.warning("[partners] what is reserved with the frames of %s could not be read: %s", td, type(exc).__name__)
        for one in entry["frames"]:
            one["inbound"] = crr.inbound_for_page(usage.get(one["trust_domain"]), currency=frame_currency(),
                                                  window_hours=fx.get("window_hours") if isinstance(fx, dict) else None)
            one["outbound"] = outbound.get(one["trust_domain"])
        # V0686 86-AG: the switch of each act a treaty can carry, and the audit grants still live to auditors homed on this root's frames (what a
        # sever would revoke: null when the count could not be read)
        from agentvault_registry.services import audit_grants as _ag
        from agentvault_registry.services import guild_cross_root as _gcr
        from agentvault_registry.services import treaty_acts as _ta
        entry["acts"] = [{"act": a, "label": _ta.ACT_LABELS[a], "mode": _ta.mode(a)} for a in _ta.ACTS]
        try:
            async with db.begin_nested():
                entry["live_audit_grants"] = await _ag.count_live_for_frames(db, list(frames) + [td])
        except Exception as exc:  # noqa: BLE001 - a page never fails on one read
            logger.warning("[partners] the live audit grants toward %s could not be counted: %s", td, type(exc).__name__)
            entry["live_audit_grants"] = None
        # V0687 87-TG: the Guild work under way, by whose board it stands on: this registry's own orders, and theirs by the room they hold on
        # this frame's ledger (null when a side could not be read)
        entry["guild_work"] = work = {"here": None, "there": None}
        try:
            async with db.begin_nested():
                work["here"] = await _gcr.count_here(db, td)
            if isinstance(fx, dict) and not fx.get("error"):
                work["there"] = crr.count_theirs(usage, frames, _ta.GUILD)
        except Exception as exc:  # noqa: BLE001 - a page never fails on one read
            logger.warning("[partners] the Guild work with %s could not be counted: %s", td, type(exc).__name__)
        # V0688 87-TC: and the contracts, the same way: `here` counts this registry's contracts with a provider over there, `there` the rooms that
        # network's registries keep on this frame's ledger for their contracts with a provider here (one room for each milestone)
        from agentvault_registry.services import contract_cross_root as _cx
        entry["contract_work"] = cwork = {"here": None, "there": None}
        try:
            async with db.begin_nested():
                cwork["here"] = await _cx.count_here(db, td)
            if isinstance(fx, dict) and not fx.get("error"):
                cwork["there"] = crr.count_theirs(usage, frames, _ta.CONTRACTS)
        except Exception as exc:  # noqa: BLE001 - a page never fails on one read
            logger.warning("[partners] the contracts with %s could not be counted: %s", td, type(exc).__name__)
        opt_ins.append(entry)
    return {"roots": roots, "root_unreadable": (why if root_cert is None else None),
            "opt_ins": opt_ins, "fx_window_hours": fx.get("window_hours") if isinstance(fx, dict) else None,
            "fx_peers_error": fx.get("error") if isinstance(fx, dict) else None,
            "settle_seconds": pt.settle_seconds(),
            "partner_rows": [{"id": r.id, "name": r.name, "trust_domain": r.trust_domain, "status": r.status,
                              "licence_state": r.licence_state, "licence_reason": r.licence_reason,
                              "deactivated_reason": getattr(r, "deactivated_reason", None)} for r in rows]}


@router.post("/api/v1/admin/federation/partners/opt-in", dependencies=[Depends(require_mainframe_only), *_admin])
async def partner_opt_in(body: OptInBody, db: AsyncSession = Depends(get_db),
                         current: models.Developer = Depends(security.get_current_developer)) -> Dict[str, Any]:
    """V0685 85-B1: this frame accepts frames of the partner root (its genesis trust domain and the hash of its genesis
    certificate), while this network's partner certificate for it is active and fresh on this network's list."""
    try:
        row = await fl.opt_in_partner(db, trust_domain=body.trust_domain, genesis_hash=body.genesis_hash, by=current.id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    await db.commit()
    logger.warning("[fedlicence] opt-in to the partner root %s (admin %s)", row.partner_trust_domain, current.id)
    return {"trust_domain": row.partner_trust_domain, "genesis_hash": row.partner_genesis_hash,
            "opted_in_at": row.opted_in_at.isoformat() if row.opted_in_at else None}


def _same_address(a: Optional[str], b: Optional[str]) -> bool:
    a, b = (a or "").strip().rstrip("/").lower(), (b or "").strip().rstrip("/").lower()
    return bool(a) and a == b


@router.post("/api/v1/admin/federation/partners/binding", dependencies=[Depends(require_mainframe_only), *_admin])
async def partner_binding_before_import(body: BindingBody, db: AsyncSession = Depends(get_db),
                                        current: models.Developer = Depends(security.get_current_developer)
                                        ) -> Dict[str, Any]:
    """V0685 85-B3X: asked by the host script (frame-federate) before it imports a peer's bundle into this frame's SPIRE
    server, whatever the licence mode. Refused with 409, before anything is held or imported:
      - a card whose identity.trust_domain is not `trust_domain`, or is this frame's own;
      - a card of a frame of a partner root without a certificate of that root naming `trust_domain`, or with one naming
        a trust domain this network holds;
      - a trust domain a peer row here names for another peer: a row counts as the same peer when the bundle endpoint it
        recorded is `bundle_endpoint`, or, when it recorded none, when its address is the card's federation address;
        and every refusal of the invitation rail's row lookup (an address another trust domain holds, two rows) and of
        its severed-row rule.
    Otherwise the issuer binding is put on here and on this frame's TEG and read back (services/partner_binding), for a
    frame of a partner root (or a peer whose row reads partner), and for a peer this network has not verified as one of
    its frames while this network's list names partner roots. 200 names what was held (nothing when nothing needs it);
    409 with Retry-After when the binding is honoured only after a longer wait than `wait`; 503 when it cannot be shown
    on. The script checks this frame's SPIRE server itself (a bundle already held under the trust domain)."""
    from agentvault_registry.routers import frame_invitations as fi
    from agentvault_registry.services import partner_binding as pb
    td = fl.normalize_trust_domain(body.trust_domain)
    if not td or td == fl.local_trust_domain():
        raise HTTPException(status_code=409, detail=f"{td or '(empty)'} is this frame's own trust domain")
    fi._refuse_bad_namespace(td, site="binding")
    ident = body.card.get("identity") if isinstance(body.card.get("identity"), dict) else {}
    card_td = fl.normalize_trust_domain(str(ident.get("trust_domain") or ""))
    if card_td != td:
        raise HTTPException(status_code=409, detail=(
            f"the card names the trust domain {card_td or '(none)'}, not {td}: nothing is held or imported"))
    fed = body.card.get("federation") if isinstance(body.card.get("federation"), dict) else {}
    lic = fed.get("licence") if isinstance(fed.get("licence"), dict) else {}
    cert = lic.get("certificate") if isinstance(lic.get("certificate"), str) and lic.get("certificate") else None
    chain = [c for c in (lic.get("chain") or []) if isinstance(c, str)][:2] if cert else []
    verdict = (await fl.presented_verdict_db(db, cert, chain, expect_trust_domain=td, carried_root_list=None)
               if cert else None)
    roots = await fl.partner_root_domains(db)
    root_of_card = fl.partner_root_of_card(body.card, roots)
    partner_root = fl.took_partner_path(verdict)
    if root_of_card and not partner_root:
        raise HTTPException(status_code=409, detail=(
            f"the card of {td} shows a frame of the partner root {root_of_card}, and no certificate of that root on it "
            f"names {td} ({(verdict.state + ': ' + verdict.reason) if verdict else 'it carries no certificate'}): "
            "nothing is held or imported"))
    if partner_root and verdict.details.get("held_trust_domain"):
        raise HTTPException(status_code=409, detail=(
            f"{td} presents a certificate of the partner root {partner_root} for a trust domain this network holds: "
            "nothing is held or imported"))
    fed_url = str(ident.get("federation_base_url") or "").strip().rstrip("/") or None
    rows = (await db.execute(select(models.PeerRegistry).where(
        models.PeerRegistry.trust_domain.is_not(None)).order_by(models.PeerRegistry.id))).scalars().all()
    for row in rows:
        if fl.normalize_trust_domain(row.trust_domain or "") != td:
            continue
        recorded = (getattr(row, "spiffe_bundle_endpoint_url", None) or "").strip()
        same = (_same_address(recorded, body.bundle_endpoint) if recorded
                else _same_address(row.base_url, fed_url))
        if not same:
            raise HTTPException(status_code=409, detail=(
                f"{td} is held here by peer row {row.id} ('{row.name}', {row.peer_type}, {row.status}) for another "
                f"peer than this card: the row recorded {'the bundle endpoint ' + recorded if recorded else 'the address ' + (row.base_url or '(none)')}, "
                f"this run uses {body.bundle_endpoint if recorded else (fed_url or 'no federation address')}. "
                "Nothing is held or imported"))
    existing = await fi._peer_row_for(db, trust_domain=td, base_url=fed_url, site="binding")
    await fi._refuse_severed_row(db, existing, partner_root=partner_root, verdict=verdict, site="binding")
    partner = bool(partner_root) or fi._row_is_partner(existing)
    same_network = bool(verdict is not None and verdict.passes and not partner_root)
    targets = pb.binding_targets(trust_domain=td, partner=partner,
                                 partner_root=partner_root or getattr(existing, "partner_root", None),
                                 same_network=same_network, partner_roots=roots)
    try:
        held = (await pb.ensure(targets, site="script", by=current.id, wait_max=body.wait) if targets
                else {"held": [], "waited": 0.0})
    except pb.BindingNotReady as exc:
        raise HTTPException(
            status_code=409 if exc.retry_after else 503,
            detail=(f"the issuer binding is not on yet here and on this frame's TEG: {exc}. Import nothing"
                    + (f"; ask again in {exc.retry_after} s" if exc.retry_after else "")),
            headers=({"Retry-After": str(exc.retry_after)} if exc.retry_after else None))
    return {"trust_domain": td, "partner": partner, "partner_root": partner_root, "same_network": same_network,
            "verdict": (verdict.as_dict() if verdict else None),
            "existing_row": ({"id": existing.id, "peer_type": existing.peer_type, "status": existing.status}
                             if existing is not None else None),
            **held}


@router.post("/api/v1/admin/federation/partners/withdraw", dependencies=[Depends(require_mainframe_only), *_admin])
async def partner_withdraw(body: WithdrawBody, db: AsyncSession = Depends(get_db),
                           current: models.Developer = Depends(security.get_current_developer)) -> Dict[str, Any]:
    """V0685 85-B1: withdraw this frame's opt-in to a partner root (a local act that needs nobody).

    V0685 85-B3: the treaty drains: the root's frames read `draining`, no new swap starts either way, moves already
    started settle; it is severed once no FX dead letter names the root (after PARTNER_TREATY_SETTLE_SECONDS) or at the
    sunset its terms set. `emergency` severs it at once. This frame's TEG stops the root's frames' new moves at once
    (services/partner_treaty.stop_on_teg), then the verdict cycle runs and the trust check reloads."""
    from agentvault_registry.services import partner_treaty as pt
    try:
        row = await fl.withdraw_partner(db, trust_domain=body.trust_domain, by=current.id, reason=body.reason,
                                        emergency=body.emergency)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    ptd = fl.normalize_trust_domain(row.partner_trust_domain)
    stop = await pt.frame_domains_of_root(db, ptd, await fl.partner_root_domains(db),
                                          pt.subjects_of(await fl.treaty_context(db, ptd)))
    await db.commit()
    logger.warning("[fedlicence] withdrew the opt-in to the partner root %s%s (admin %s): the treaty drains", ptd,
                   " in an emergency" if body.emergency else "", current.id)
    # V0686 86-TX: in an emergency the moves reserved before stop with the new ones; otherwise they are still made until the treaty ends
    teg_stop = await pt.stop_on_teg(stop, **({"ended": True} if body.emergency else {}))
    cycle = await _cycle_now()
    await db.refresh(row)
    return {"trust_domain": ptd, **_treaty_brief(row), "teg_stop": teg_stop, "cycle": cycle}


@router.post("/api/v1/admin/treaty/held/{act}/{reference}",
             summary="End delivered work of another network's agent that its parties can not decide any more: the units go back, or the worker is paid (admin)")
async def end_treaty_held(body: TreatyHeldBody, act: str = Path(..., max_length=32, description="The kind of work: `guild` or `contracts`."),
                          reference: str = Path(..., max_length=64, description="Which one: the id of the Guild order, or of the contract."),
                          current: models.Developer = Security(security.require_admin_flag("admin_enforcement")),  # as the queue that offers it
                          db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    """
    Work for an agent of another network is paid from the room that was kept for it on that agent's ledger. When the treaty between the two
    networks ends, on whichever side, nothing crosses any more. Work that was delivered by then stays with its units in escrow here, until you
    end it in one of two ways. `returned`: the units go back to who set them aside. `paid`: a treaty with that network runs, new room is
    kept there, and the worker is paid.

    It is refused (409) while the room that was kept stands, because the parties decide the work then, and while the outcome of an earlier
    payment is not known. While the ledger cannot be asked nothing is changed. Nobody is rated, and an open dispute record about the work is
    closed in nobody's favour.

    A dispute that was ruled on while nobody knew what became of its payment, and whose payment never arrived, is ended here too. The ruling
    stands and counts once: `paid` pays it again as it was ruled, out of the room that was kept or, once that is gone, out of new room.

    A contract (`contracts`) is ended in the same two ways, and the milestones that were not handed in have already gone back to the client by
    themselves. `returned`: everything the contract still holds goes back to the client, and a dispute record on it is dismissed. `paid`: every
    milestone that was handed in is paid its provider's part, one at a time, from new room kept for it. A disputed contract can only go back:
    its payout is a ruling, which needs a treaty that runs.
    """
    from agentvault_registry.services import treaty_held
    from agentvault_registry.services.admin_audit import log_admin_action
    who = str(current.id)
    out = await treaty_held.end(db, act, reference, body.ending, body.reason, actor=f"admin:{who}")
    await log_admin_action(db, action="treaty.held.end", actor_id=who, target_type=f"treaty_{act}", target_id=reference,
                           details={**out, "reason": body.reason})
    return {"ok": True, **out}


@router.post("/api/v1/admin/federation/licence/install", dependencies=[Depends(require_mainframe_only), *_admin])
async def install_licence(body: InstallBody, db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    """Install the network licence a genesis issued to THIS frame. It must name this frame's trust domain and carry
    this frame's own licence key; the chain's root must be a self-signed genesis for the configured network. The
    verdict is recomputed right away and again every cycle."""
    return await _install(db, body.certificate, body.chain)


async def _install(db: AsyncSession, certificate: str, chain: List[str]) -> Dict[str, Any]:
    try:
        row, v = await fl.install_network_licence(db, certificate, chain)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    await db.commit()
    return {"installed": row.hash, "verdict": v.as_dict()}


@router.post("/api/v1/admin/federation/licence/{cert_hash}/{action}",
             dependencies=[Depends(require_mainframe_only), *_admin])
async def change_state(cert_hash: str = Path(..., pattern=_HASH_RE),
                       action: Literal["revoke", "suspend", "reinstate"] = Path(...),
                       body: Optional[StateBody] = None, db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    target = {"revoke": "revoked", "suspend": "suspended", "reinstate": "active"}[action]
    try:
        row = await fl.set_issued_state(db, cert_hash, target, (body.reason if body else ""))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    await db.commit()
    logger.warning("[fedlicence] %s licence %s (%s) -> %s", action, row.hash[:16], row.sub_trust_domain, row.state)
    return fl.cert_row_brief(row)


@router.get("/api/v1/admin/federation/licence/issued", dependencies=_admin)
async def list_issued(db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    states = await fl.own_issued_states(db)
    rows = await fl.get_certs(db, "issued")
    return {"count": len(rows), "licences": [{**fl.cert_row_brief(r), "state": states.get(r.hash, r.state)} for r in rows]}


@router.get("/api/v1/admin/federation/licence/status", dependencies=_admin)
async def licence_status(db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    from agentvault_registry.core import mtls_auth as _mtls  # this worker's trust-check state (None = not refreshed yet)
    root = await fl.get_cert(db, "root")
    peers = (await db.execute(
        select(models.PeerRegistry).where(models.PeerRegistry.status == "ACTIVE")
        .order_by(models.PeerRegistry.name)
    )).scalars().all()
    last_cycle, redis_read = await fl.summary_for_status()
    return unread.named({
        "mode": fl.licence_mode(),
        "genesis_trust_domain": fl.genesis_trust_domain() or None,
        "genesis_cert_pin": fl.genesis_cert_pin() or None,
        "local_trust_domain": fl.local_trust_domain(),
        "is_operator": _is_operator(),
        "root": None if root is None else fl.cert_row_brief(root),
        "self": await fl.card_block(db, is_operator=_is_operator()),
        "last_cycle": last_cycle,
        "verdicts_loaded_by_trust_check": _mtls._LICENCE_VERDICTS_AVAILABLE,
        "peers": [{
            "name": p.name, "trust_domain": p.trust_domain, "peer_type": p.peer_type,
            "licence_state": p.licence_state, "licence_reason": p.licence_reason, "licence_hash": p.licence_hash,
            "licence_checked_at": p.licence_checked_at.isoformat() if p.licence_checked_at else None,
        } for p in peers],
    }, redis=[] if redis_read else [None])


@router.post("/api/v1/admin/federation/licence/refresh", dependencies=_admin)
async def refresh_now(db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    """One verdict cycle now, through the same code the sync worker runs (proofs need not wait a cycle)."""
    from agentvault_registry.background_tasks.federation_sync import licence_cycle
    return await licence_cycle()
