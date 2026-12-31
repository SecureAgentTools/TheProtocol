"""CROSS-FRAME CONTRACTS — the home frame's federation surface (2026-07-26).

Two endpoints, both peer-only, both on the frame that HOLDS THE ESCROW:

  * `GET  /federation/contract-digest`  — the authoritative digest + signed envelope. This is
    what makes the peer's reconciler a guarantee rather than a hope.
  * `POST /federation/contract-command` — a relayed action from a provider acting on their own
    home registry. The peer registry is a COURIER, never a principal: authority is re-derived
    here, for the relayed agent, against this frame's live state.

Mirrors `/federation/agora-vote`, which has relayed cross-frame shareholder votes in production
since 2026-06-22 — same guard, same shape, same reason.
"""
import json
import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry.core.federation_auth import require_peer_registry_identity
from agentvault_registry.database import get_db
from agentvault_registry.services import contract_cross_root as _cx
from agentvault_registry.services import contract_xframe as xf
from agentvault_registry.services import hand_again
from agentvault_registry.services.contract_views import AGREED, DELETED_DRAFT
from agentvault_registry.services import agent_home as _home
from agentvault_registry.services.agent_home_routes import asks_agent_home

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/federation", tags=["contract-federation"])

# What a peer may ask this frame to do. Anything not listed is refused by construction rather
# than by validation — a relay must never be a general-purpose remote procedure call.
# §TWOAGENT G2 (2026-09-23): exactly the PROVIDER's own acts, and each one is APPLIED in enforce. The client lives on
# this frame and acts here directly, so no client act is relayable (`milestone.accept` was in this set: a peer could
# have relayed the client's approval of a delivery, which releases money). `offer.decline` and `dispute.file` have no
# provider-side transition to apply yet, so they are refused rather than audited as if they had happened.
def _number_of(payload: dict) -> int:
    n = payload.get("number")
    if type(n) is not int or not 0 < n <= 100000:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="A proposal is named by its number")
    return n


RELAYABLE = {"offer.accept", "offer.refuse", "milestone.submit", "contract.cancel", "contract.dispute", "contract.let_go", "changes.stays",
             "contract.propose", "contract.sign", "contract.decline", "contract.take_back"}
# the most terms and parts one answer of contracts-for-peer carries, over all its contracts, and the most the whole answer takes: the asking
# registry reads it with the limit for a small document (core/peer_reader, class D1: 1 MB, in V0688 too) and drops a longer one whole
LIST_AGREED_MAX_BYTES = 512 * 1024
LIST_MAX_BYTES = 900 * 1024


def _sizes(env: Dict[str, Any]) -> tuple:
    """(what an envelope's block of terms and parts takes on the wire, what the whole envelope takes), never less than is sent."""
    block = env["payload"].get(AGREED)
    return (len(json.dumps(block, default=str)) if block else 0), len(json.dumps(env, default=str))


def _require_enabled():
    if not xf.enabled():
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            detail="Cross-frame contracts are not enabled on this registry")


@router.get("/contract-courier", summary="Can this registry carry a provider's contract actions? (peer registries only)")
async def contract_courier(peer_spiffe: str = Depends(require_peer_registry_identity)) -> Dict[str, Any]:
    """
    Whether this registry can carry contract actions for a provider homed here: a contract's home asks before it
    lets an offer reach such a provider. An older registry has no such route (404) and a registry with cross-frame
    contracts off holds no replicas; both read as "cannot carry it", so no offer is stranded. Peer registries only
    (mTLS).

    \f
    §TWOAGENT G2: the capability a contract's HOME asks before it lets an offer reach a provider homed here. An
    older registry has no such route (404) and a registry with cross-frame contracts off holds no replicas, so both
    read as "cannot carry it", which keeps the offer from being stranded.
    """
    from agentvault_registry.services.contract_test_read import COURIER_STEP
    from agentvault_registry.services.work_steps import COURIER_STEP as ROUNDS_STEP     # V0691 91-CH: orders are asked too
    from agentvault_registry.services.work_ways import FROM_HOME as WAYS_STEPS        # V0691 91-CH2
    return {"relay": xf.enabled(), "mode": xf.mode(), "actions": sorted(RELAYABLE), "steps": [COURIER_STEP, ROUNDS_STEP, *WAYS_STEPS]}


@router.get("/contract-digest", summary="Authoritative digest for a contract (peer registries only)")
async def contract_digest(
    cid: str = Query(..., max_length=80),
    peer_spiffe: str = Depends(require_peer_registry_identity),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """The truth a replica reconciles against.

    Returns the signed envelope too, so a peer that finds itself behind can heal in the same
    round trip instead of waiting for the next mirror event to be re-emitted.
    """
    _require_enabled()
    row = (await db.execute(text("""
        SELECT c.id, c.status, c.client_did, c.provider_did, c.currency, c.total_amount, c.title,
               c.counterparty_home_registry
        FROM contracts c WHERE c.id = :c AND c.status <> 'draft' AND NOT """ + DELETED_DRAFT + """
    """), {"c": cid})).mappings().first()      # V0689 89-CS: a draft, sent or deleted unsent, is its client's alone
    if not row:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Unknown contract")
    if not row["counterparty_home_registry"]:
        # A purely local contract is nobody else's business, even for a trusted peer.
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Contract is not cross-frame")
    # §TWOAGENT (2026-09-23): and a cross-frame contract is only its counterparty's business. Any federated peer could
    # read the signed digest of a contract between this frame and ANOTHER one (parties, amount, title) given its id;
    # `contracts-for-peer` already scoped its rows by the caller and this route did not. The only callers are the
    # counterparty's reconciler and its post-relay refresh, both on the counterparty's own registry.
    partner = await _cx.partner_caller(db, peer_spiffe)      # V0688 87-TC: a frame of a partner root asks about the contract that names it
    if partner is not None:
        # its own agents' contracts only, as the list answers: the host decides, and the provider is homed on that frame
        if not (_cx.addressed_to(partner, row["counterparty_home_registry"]) and _cx.frame_of(row["provider_did"]) == partner.trust_domain):
            logger.warning("[XFRAME] contract-digest: caller %r is not the counterparty of %s", peer_spiffe, cid)
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Unknown contract")
    else:
        caller = None
        for cand in (peer_spiffe, (peer_spiffe or "").rstrip("/")):
            caller = await xf.resolve_peer_name(db, cand, licence_ok=True)      # the contract mirror's read (77-XP)
            if caller:
                break
        if not caller or caller != await xf.resolve_peer_name(db, row["counterparty_home_registry"], licence_ok=True):
            logger.warning("[XFRAME] contract-digest: caller %r is not the counterparty of %s", peer_spiffe, cid)
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Unknown contract")

    seq = (await db.execute(text(
        "SELECT COALESCE(MAX(seq), 0) FROM contract_events WHERE contract_id = :c"
    ), {"c": cid})).scalar() or 0
    env = await xf.signed_envelope_for(db, row, seq, agreed=True)      # V0689 89-CX: a signed-in pull, so the terms and parts go along
    return {"cid": cid, "digest": env["digest"], "seq": seq, "envelope": env}


@router.get("/contracts-for-peer", summary="Every cross-frame contract addressed to the CALLING peer")
async def contracts_for_peer(
    since_seq: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=500),
    peer_spiffe: str = Depends(require_peer_registry_identity),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """BOOTSTRAP. Push alone cannot establish a replica set.

    Mirrors are emitted with a deterministic idempotency key, so a re-emission of an unchanged
    transition is correctly deduplicated by the EventStore, which means a peer that begins
    listening *after* a mirror was published never hears about that contract at all, and the
    reconciler cannot rescue it because the reconciler only repairs replicas it already holds.

    So the peer pulls. The caller's identity decides the rows: a peer receives exactly the
    contracts whose counterparty resolves to itself, and nothing else.
    """
    _require_enabled()

    # Resolve the CALLER to a peer name; never trust a name supplied in the request.
    partner = await _cx.partner_caller(db, peer_spiffe)      # V0688 87-TC: the frame of a partner root that a contract names as its provider's home
    caller = partner.name if partner is not None else None
    for cand in (() if partner is not None else (peer_spiffe, (peer_spiffe or "").rstrip("/"))):
        caller = await xf.resolve_peer_name(db, cand, licence_ok=True)      # the contract mirror's bootstrap pull (77-XP)
        if caller:
            break
    if not caller:
        # A SPIFFE we cannot map to a known peer gets nothing — silence, not a guess.
        logger.warning("[XFRAME] contracts-for-peer: unresolvable caller %r", peer_spiffe)
        return {"caller": None, "contracts": [], "count": 0}

    rows = (await db.execute(text("""
        SELECT c.id, c.status, c.client_did, c.provider_did, c.currency, c.total_amount, c.title,
               c.counterparty_home_registry
        FROM contracts c
        WHERE counterparty_home_registry IS NOT NULL AND c.status <> 'draft' AND NOT """ + DELETED_DRAFT + """
        ORDER BY c.updated_at DESC NULLS LAST
        LIMIT :l
    """), {"l": limit * 3})).mappings().all()

    out, carried, size = [], 0, 0
    for row in rows:
        if partner is not None:     # its own agents' contracts only: the host decides, and the provider is homed on that frame
            if not (_cx.addressed_to(partner, row["counterparty_home_registry"]) and _cx.frame_of(row["provider_did"]) == partner.trust_domain):
                continue
        elif await xf.resolve_peer_name(db, row["counterparty_home_registry"], licence_ok=True) != caller:
            continue
        seq = (await db.execute(text(
            "SELECT COALESCE(MAX(seq), 0) FROM contract_events WHERE contract_id = :c"
        ), {"c": row["id"]})).scalar() or 0
        if seq < since_seq:
            continue
        # V0689 89-CX: the newest first carry their terms and parts, up to a bound on the answer; a copy left without asks for its own
        env = await xf.signed_envelope_for(db, row, seq, agreed=carried < LIST_AGREED_MAX_BYTES)
        block, whole = _sizes(env)
        if block and (carried + block > LIST_AGREED_MAX_BYTES or size + whole > LIST_MAX_BYTES):
            env = await xf.signed_envelope_for(db, row, seq)
            block, whole = _sizes(env)
        if size + whole > LIST_MAX_BYTES:
            break
        carried, size = carried + block, size + whole
        out.append(env)
        if len(out) >= limit:
            break
    return {"caller": caller, "contracts": out, "count": len(out)}


class ContractCommand(BaseModel):
    cid: str = Field(..., max_length=80)
    action: str = Field(..., max_length=32)
    actor_did: str = Field(..., max_length=120, description="the AGENT acting, not the relaying registry")
    seq: int = Field(default=0, ge=0)
    payload: Optional[Dict[str, Any]] = None
    idempotency_key: Optional[str] = Field(default=None, max_length=120)


async def _open_part(db: AsyncSession, cid: str, seq: Any) -> Dict[str, Any]:
    """{"hand_in_again": ...} while a failed test leaves this part open, else {}."""
    if type(seq) is not int:
        return {}
    row = (await db.execute(text("SELECT status, again_until, again_by, delivery_no FROM contract_milestones WHERE contract_id = :c AND seq = :s"),
                            {"c": cid, "s": seq})).mappings().first()
    still = hand_again.offer(row["again_until"], row["delivery_no"], row["again_by"]) if row and row["status"] == "submitted" else None
    return {"hand_in_again": still} if still else {}


async def _same_delivery_as_first(db: AsyncSession, cid: str, key: str, payload: Optional[Dict[str, Any]]) -> None:
    first = (await db.execute(text(
        "SELECT payload FROM contract_events WHERE contract_id = :c AND payload->>'relay_key' = :k "
        "AND COALESCE(payload->>'applied', 'true') <> 'false' ORDER BY seq LIMIT 1"), {"c": cid, "k": key})).scalar()
    if isinstance(first, str):
        first = json.loads(first)
    brought = ((first or {}).get("payload") or {}).get("deliverable")
    if not hand_again.same_content(brought, (payload or {}).get("deliverable")):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            detail="This delivery was already made with other content, so nothing was taken. Look at what the contract holds.")


@router.post("/contract-command", summary="Relay a contract action from a peer (peer registries only)")
@asks_agent_home("actor_did")
async def contract_command(
    body: ContractCommand,
    peer_spiffe: str = Depends(require_peer_registry_identity),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """Perform a relayed action on a contract this frame owns.

    Three properties this endpoint refuses to compromise on:

    1. **The peer is a courier.** `peer_spiffe` authenticates the CHANNEL. The principal is
       `actor_did`, and it must be the contract's own counterparty on the relaying frame: a
       peer cannot act as an agent that is not theirs, and cannot act on a contract that is not
       homed here.
    2. **Idempotent.** A retried relay is a no-op, not a second transition. The key is recorded
       in the contract's own event trail, which is the same trail the digest is derived from.
    3. **Enforce-gated.** In `shadow` the command is validated and logged and then explicitly
       NOT applied, so the rail can be exercised in production before it can change anything.
    """
    _require_enabled()

    if body.action not in RELAYABLE:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            detail=f"Action '{body.action}' is not relayable")

    row = (await db.execute(text("""
        SELECT id, status, client_did, provider_did, counterparty_home_registry, origin_surface, origin_ref
        FROM contracts WHERE id = :c
    """), {"c": body.cid})).mappings().first()
    if not row:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Unknown contract")
    if not row["counterparty_home_registry"]:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Contract is not cross-frame")

    # The relayed principal must actually be a party to THIS contract. Without this a trusted
    # peer could drive transitions on behalf of an agent that has nothing to do with it.
    if body.actor_did not in (row["client_did"], row["provider_did"]):
        logger.warning("[XFRAME] relay rejected: %s is not a party to %s (peer=%s)",
                       body.actor_did, body.cid, peer_spiffe)
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            detail="Actor is not a party to this contract")
    # §TWOAGENT G2 (2026-09-23): and it must be the PROVIDER, relayed by the provider's OWN registry. Being "a party"
    # admitted the client too, and the client lives here: a peer relaying the client's acts could have moved the
    # escrow. The caller is resolved from its SVID, never from anything it sends.
    if body.actor_did != row["provider_did"]:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            detail="Only the provider's actions are relayed; the client acts on this registry directly")
    # V0688 87-TC: a frame of a partner root speaks for its own agents and for nobody else, and only for the provider's three acts (RELAYABLE).
    # What a request says about that registry's address is not read: the contract's own provider home names the frame.
    partner = await _cx.partner_caller(db, peer_spiffe)
    if partner is not None:
        _cx.speaks_for(partner, body.actor_did)
        if not _cx.addressed_to(partner, row["counterparty_home_registry"]):
            logger.warning("[XFRAME] relay rejected: partner caller %r is not the provider's registry %r for %s",
                           peer_spiffe, row["counterparty_home_registry"], body.cid)
            raise HTTPException(status.HTTP_403_FORBIDDEN,
                                detail="Only the provider's own registry may relay its actions on this contract")
        _cx.refuse_new_accept(body.action)
    else:
        caller = None
        for cand in (peer_spiffe, (peer_spiffe or "").rstrip("/")):
            caller = await xf.resolve_peer_name(db, cand)
            if caller:
                break
        provider_home = await xf.resolve_peer_name(db, row["counterparty_home_registry"])
        if not caller or caller != provider_home:
            logger.warning("[XFRAME] relay rejected: caller %r is not the provider's registry %r for %s",
                           caller, provider_home, body.cid)
            raise HTTPException(status.HTTP_403_FORBIDDEN,
                                detail="Only the provider's own registry may relay its actions on this contract")
        # V0688 88-WA: the names above are two registries compared; the provider itself is asked of the one function, by the home this contract records
        await _home.require(db, peer_spiffe, row["provider_did"], route="contract-command", recorded=[row["counterparty_home_registry"]])
    from agentvault_registry.services import contract_settlement as cs
    cs.refuse_mirrored(row)   # in every mode, before the trail is written

    key = body.idempotency_key or f"ctr-{body.cid}-{body.seq}-{body.action}"
    # V0689 89-NT: only an act that was carried out counts as done. One that was recorded while this registry only watched (shadow) is carried
    # out when it comes again under enforce
    already = (await db.execute(text(
        "SELECT 1 FROM contract_events WHERE contract_id = :c AND payload->>'relay_key' = :k "
        "AND COALESCE(payload->>'applied', 'true') <> 'false' LIMIT 1"
    ), {"c": body.cid, "k": key})).first()
    if already:
        still: dict = {}
        if body.action == "milestone.submit":
            # 90-HA: a known key with other content than it brought the first time is not "already applied": a provider's registry of an
            # earlier release sends one key for every delivery of a part
            await _same_delivery_as_first(db, body.cid, key, body.payload)
            still = await _open_part(db, body.cid, (body.payload or {}).get("seq"))
        return {"ok": True, "cid": body.cid, "action": body.action,
                "applied": False, "reason": "already_applied", "idempotency_key": key, **still}

    seq = await cs.next_seq(db, body.cid)
    audit_payload = {
        "relay_key": key, "action": body.action, "actor_did": body.actor_did,
        "peer_spiffe": peer_spiffe, "mode": xf.mode(), **({"partner_frame": partner.trust_domain} if partner is not None else {}),
        "payload": body.payload or {},
    }

    if xf.mode() != "enforce":
        # Shadow: prove the rail end to end — authenticated, authorised, idempotent, audited —
        # while leaving the contract untouched.
        audit_payload["applied"] = False
        await cs.audit(db, body.cid, seq, "xframe_command_shadow", body.actor_did, audit_payload)
        await db.commit()
        return {"ok": True, "cid": body.cid, "action": body.action, "applied": False,
                "reason": "shadow_mode", "idempotency_key": key}

    # §TWOAGENT G2 (2026-09-23): APPLY it. This used to record `xframe_<action>` and answer applied:true without a
    # transition or an escrow, so a provider on another frame could never really accept. The transitions are the
    # local routes' own cores, so the rules are one set; the bond and enforcement gates run again here against the
    # provider's mirrored card (its own registry already gated it where it is native).
    from agentvault_registry.routers import contracts_v2 as ctr
    from agentvault_registry.services import enforcement_propagation as _ep
    from agentvault_registry.services import reputation_bond as _rb
    p = body.payload or {}
    try:
        if body.action == "offer.accept":
            if partner is not None:     # its home bond is not read here: a bond is slashed by the network that holds it, and the room stands for it
                _rb.cross_root_escrow("contract_accept")
            else:
                await _rb.gate(db, body.actor_did, site="contract_accept")
            await _ep.gate(db, body.actor_did, site="contract_accept")
            c = await ctr.accept_as(db, body.cid, body.actor_did)
            result = {"status": c["status"], "escrowed": bool(c.get("escrow_ref"))}
        elif body.action == "milestone.submit":
            number = p.get("delivery")
            result = await ctr.submit_as(db, body.cid, int(p.get("seq") or 0), body.actor_did, p.get("deliverable") or {},
                                         number if type(number) is int and 0 < number <= 1000 else None)
        elif body.action == "offer.refuse":     # V0689 89-CS
            reason = str(p.get("reason") or "").strip()[:500]
            if not reason:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="A refusal carries its reason")
            result = await ctr.refuse_as(db, body.cid, body.actor_did, reason)
        elif body.action == "contract.dispute":     # V0689 89-CD: the provider's, under the rule a provider here meets
            reason = str(p.get("reason") or "").strip()[:2000]
            if not reason:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="A dispute carries its reason")
            result = await ctr.dispute_as(db, body.cid, body.actor_did, reason)
        elif body.action == "contract.let_go":      # V0691 91-CH2: the provider lets its own dispute go
            result = await ctr.let_go_as(db, body.cid, body.actor_did, relayed=True)
        elif body.action == "contract.propose":     # V0691 91-CH2: the provider's split, and its answers to the client's
            result = await ctr.propose_as(db, body.cid, body.actor_did, ctr.ProposeIn(**{k: p.get(k) for k in ("kind", "terms", "words")}),
                                          relayed=True)
        elif body.action == "contract.sign":
            result = await ctr.sign_as(db, body.cid, _number_of(p), str(p.get("digest") or ""), body.actor_did)
        elif body.action in ("contract.decline", "contract.take_back"):
            result = await ctr.answer_proposal_as(db, body.cid, _number_of(p), body.actor_did,
                                                  said="declined" if body.action == "contract.decline" else "taken_back",
                                                  words=str(p.get("words") or "").strip()[:500] or None)
        elif body.action == "changes.stays":        # V0691 91-CH: the provider's answer to a round
            result = await ctr.stays_as(db, body.cid, int(p.get("seq") or 0), body.actor_did)
        else:  # contract.cancel
            why = (body.payload or {}).get("reason")
            said = {"reason": why.strip()[:500]} if isinstance(why, str) and why.strip() else {}
            result = await ctr.cancel_as(db, body.cid, body.actor_did, **said)
    except HTTPException as e:
        if e.status_code == status.HTTP_409_CONFLICT and body.action == "offer.accept":
            # A retry whose first attempt applied but whose answer was lost: the claim is already this provider's. It is agreed
            # once the client's units are set aside, and until then the same is said as to a provider here (V0686 86-DS).
            at = await cs.read_standing(db, body.cid)
            cur = at.row
            if cur["provider_did"] == body.actor_did and cur["status"] in ("agreed", "in_progress", "completed"):
                cs.refuse(at.no_delivery())
                return {"ok": True, "cid": body.cid, "action": body.action, "applied": False,
                        "reason": "already_applied", "status": cur["status"], "idempotency_key": key}
        if e.status_code == status.HTTP_409_CONFLICT and body.action == "offer.refuse":
            # the same for a refusal that applied and whose answer was lost: the record says who refused
            if (await db.execute(text("SELECT 1 FROM contract_events WHERE contract_id = :c AND event_type = 'refused' AND actor_did = :a"),
                                 {"c": body.cid, "a": body.actor_did})).first():
                return {"ok": True, "cid": body.cid, "action": body.action, "applied": False,
                        "reason": "already_applied", "status": "cancelled", "idempotency_key": key}
        if e.status_code == status.HTTP_409_CONFLICT and body.action == "contract.dispute":
            # the same for a dispute that was opened and whose answer was lost: the contract's step says who opened it
            if (await db.execute(text("SELECT 1 FROM contract_events e JOIN contracts c ON c.id = e.contract_id AND c.status = 'disputed' "
                                      "WHERE e.contract_id = :c AND e.event_type = 'disputed' AND e.actor_did = :a"),
                                 {"c": body.cid, "a": body.actor_did})).first():
                return {"ok": True, "cid": body.cid, "action": body.action, "applied": False,
                        "reason": "already_applied", "status": "disputed", "idempotency_key": key}
        if e.status_code == status.HTTP_409_CONFLICT and body.action == "contract.let_go":
            # the same for a let-go that applied and whose answer was lost: the contract's step says who let it go
            if (await db.execute(text("SELECT 1 FROM contract_events e JOIN contracts c ON c.id = e.contract_id AND c.status <> 'disputed' "
                                      "WHERE e.contract_id = :c AND e.event_type = 'let_go' AND e.actor_did = :a"),
                                 {"c": body.cid, "a": body.actor_did})).first():
                return {"ok": True, "cid": body.cid, "action": body.action, "applied": False,
                        "reason": "already_applied", "idempotency_key": key}
        raise
    if body.action == "milestone.submit" and isinstance(result, dict) and result.get("repeat"):
        # 90-HA: nothing was taken, so the key is not spent: a copy without the delivery's content sends its first delivery again
        # under the next number's key, and that key still has to bring the next delivery
        await db.rollback()
        return {"ok": True, "cid": body.cid, "action": body.action, "applied": False, "reason": "already_applied",
                "idempotency_key": key, **{k: v for k, v in result.items() if k in ("seq", "status", "delivery", "hand_in_again")}}
    seq = await cs.next_seq(db, body.cid)
    audit_payload["applied"] = True
    audit_payload["result"] = {k: (str(v) if v is not None else None) for k, v in result.items()} if isinstance(result, dict) else None
    await cs.audit(db, body.cid, seq, f"xframe_{body.action.replace('.', '_')}",
                   body.actor_did, audit_payload)
    await db.commit()
    logger.info("[XFRAME] applied relayed %s on %s by %s via %s", body.action, body.cid,
                body.actor_did, peer_spiffe)
    # `event_seq` is this relay's audit event; a submit's own `seq` (the milestone) comes through from the result.
    out = {"ok": True, "cid": body.cid, "action": body.action, "applied": True, "event_seq": seq, "idempotency_key": key}
    if isinstance(result, dict):
        out.update({k: v for k, v in result.items() if k not in ("ok", "contract_id")})
    return out
