"""V0671 71-A3 (order gwo_2d2247debd0f0b91cb304f2d; DESIGN_2026-11-21_REGULATOR_FRAME_AUDITOR_RAIL.md section 3.1, "a remote auditor"): an auditor
whose account is on ANOTHER registry reads under an audit grant through their home, on the code passport lane with a second purpose, audit_read.

THE AUDITOR'S HOME
  - for each read act the home signs a fresh developer card (services/code_passport's card, purpose audit_read) naming the grant and the read,
    writes its disclosure row FIRST (purpose audit_read, to the audited registry) and relays the act over the federation lane
    (services/exchange_passport.peer_request, federation mTLS). No row, no card: fail closed, as the code passport.
  - the card discloses what the audited registry records and nothing else: the auditor's id at home and public name, the home, their standing,
    the agent that carries the card. The act is the auditor's own request: asking to read is asking to be named to the audited registry.

THE AUDITED REGISTRY
  - the card's own checks: shape, purpose audit_read, at most CARD_MAX_AGE_SECONDS old (code_passport.card_refusal);
  - the presenter is the card's home by its verified identity: among the ACTIVE peer rows of the presenter's trust domain, the row the card's
    home names, else the frame's row, with a licence verdict that is not refused while the federation licence is enforced (code_passport.bind_home,
    one helper for both lanes since V0674 74-PB);
  - the signature verifies against the home's published keys (exchange_passport.verify_devcard_envelope);
  - a home in bad standing for its developer reads nothing;
  - then the grant's own read path (services/audit_grants.serve_read with the remote reader): the grant names this home and this id as its grantee,
    is live, in scope, under its cap, its issuer still holding; the read logged before it is served, naming the remote reader.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

PURPOSE = "audit_read"
FEDERATION_PATH = "/api/v1/federation/audit-read"


def _out(status: int, code: str, detail: str) -> Tuple[int, Dict[str, Any]]:
    return status, {"code": code, "detail": detail}


def card_payload(dev: Any, agent: Any, home: str, grant_id: str, read_name: str, now: dt.datetime,
                 params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The code passport's card for one read act: its fields, purpose audit_read, and the grant and the read it asks for; V0683 83-GR: and the
    read's question when it asks one (the audited registry checks it as it checks its own grantees')."""
    from . import code_passport as cp
    p = cp.card_payload(dev, agent, home, now)
    p.update({"purpose": PURPOSE, "grant_id": str(grant_id), "read": str(read_name)})
    if params:
        p["params"] = {str(k): str(v) for k, v in params.items()}
    return p


async def send(db: Any, registry: str, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    """The wire: the audited registry over the federation lane (the Passport's mTLS channel)."""
    from .exchange_passport import PassportError, PeerAnswerTooLarge, PeerTooSlow, PeerUnreachable, peer_request, read_seconds
    try:
        return await peer_request(db, registry, "POST", FEDERATION_PATH, body, reads="audit_read")
    except PeerTooSlow:
        return _out(504, "registry_timeout", f"the other network did not answer within {read_seconds('audit_read'):g} seconds; "
                                             "it may have written this read into its log")
    except PeerAnswerTooLarge:
        return _out(502, "answer_too_large", "the answer is larger than this registry takes; ask for less")
    except PeerUnreachable as e:
        logger.warning("[audit-read] %s cannot be reached: %s", registry, e.detail)
        return _out(502, "registry_unreachable", "the other network cannot be reached now")
    except PassportError as e:
        return _out(502, "registry_unreachable", str(getattr(e, "detail", e)))


async def relay_read(db: Any, dev: Any, registry: str, grant_id: str, read_name: str, agent_did: Optional[str] = None,
                     params: Optional[Dict[str, Any]] = None) -> Tuple[int, Dict[str, Any]]:
    """At the auditor's home: sign the card for this read (its disclosure row first), send it, answer what the audited registry answered."""
    from .. import models
    from ..routers.dev_card import sign_devcard_payload
    from . import audit_grants as ag
    from . import code_passport as cp
    if not ag.enabled():
        return _out(404, "not_found", ag.NOT_FOUND)
    registry = str(registry or "").strip()
    if not registry or not str(grant_id or "").startswith(ag.ID_PREFIX) or not str(read_name or "").strip():
        return _out(422, "read_request", "name the registry, the grant and the read")
    if params and (len(params) > 8 or any(len(str(k)) > 40 or len(str(v)) > 200 for k, v in params.items())):
        return _out(422, "read_request", "a read's question names at most 8 values, each at most 200 characters")
    agent = await cp._first_agent(db, dev, agent_did)
    if agent is None:
        return _out(409, "no_agent", "a read on another registry is carried by one of your own agents: create one first")
    home = cp._home_name()
    if registry.casefold() == home.casefold():
        return _out(409, "same_registry", "this grant is on this registry: read it here")
    closed = await _partner_relay_refusal(db, registry)      # V0686 86-AG: before any disclosure row and before the card is signed
    if closed is not None:
        return closed
    payload = card_payload(dev, agent, home, grant_id, read_name, dt.datetime.now(dt.timezone.utc), params)
    db.add(models.DevCardDisclosure(developer_id=dev.id, agent_did=agent.did, requested_by=registry[:255], purpose=PURPOSE))
    await db.flush()
    env = await sign_devcard_payload(db, payload)
    await db.commit()
    return await send(db, registry, {"dev_card": env})


async def _partner_relay_refusal(db: Any, registry: str) -> Optional[Tuple[int, Dict[str, Any]]]:
    """V0686 86-AG: our developer reads on a frame of a partner root only while this registry's audit switch is on or closing and the treaty reads
    active or draining (the partner's own switch governs its side). The refusal is ours, at our edge, and nothing was written or disclosed."""
    from . import treaty_acts as ta
    from .federation_licence import PARTNER, is_partner_verdict
    from .peer_identity import peer_for_name
    peer = await peer_for_name(db, registry)
    if peer is None:
        # a row that is no longer ACTIVE (a severed treaty's frames are deactivated) is not an unknown name: it was a frame of a partner root
        from sqlalchemy import func, select
        from .. import models
        gone = (await db.execute(select(models.PeerRegistry).where(func.lower(models.PeerRegistry.name) == registry.casefold())
                                 .order_by(models.PeerRegistry.id))).scalars().all()
        if any(str(getattr(r, "peer_type", "") or "").lower() == PARTNER or is_partner_verdict(getattr(r, "licence_state", None)) for r in gone):
            return _out(403, "partner_root", f"{registry} was a frame of a partner root, and its treaty has ended: audit reads do not cross roots now")
        return None
    if not (str(getattr(peer, "peer_type", "") or "").lower() == PARTNER or is_partner_verdict(getattr(peer, "licence_state", None))):
        return None
    if ta.audit_lane_open(getattr(peer, "peer_type", None), getattr(peer, "licence_state", None)):
        return None
    if ta.mode(ta.AUDIT_GRANTS) in (ta.ON, ta.CLOSING):
        return _out(403, "partner_root", f"{peer.name} is a frame of a partner root, and the treaty does not serve audit reads now")
    return _out(403, "partner_root", f"{peer.name} is a frame of a partner root: audit reads do not cross roots on this registry")


async def accept_read(db: Any, peer_spiffe: str, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    """At the audited registry: the card, its presenter, its signature, its standing, then the grant's own read path."""
    from . import audit_grants as ag
    from . import code_passport as cp
    from .exchange_passport import PassportError, verify_devcard_envelope
    if not ag.enabled():
        return _out(404, "not_found", ag.NOT_FOUND)
    env = (body or {}).get("dev_card")
    refused = cp.card_refusal(env, dt.datetime.now(dt.timezone.utc), purpose=PURPOSE)
    if refused:
        return _out(*refused)
    p = env["payload"]
    if not (isinstance(p.get("grant_id"), str) and isinstance(p.get("read"), str) and p["grant_id"] and p["read"]):
        return _out(403, "card_malformed", "the card does not name the grant and the read it asks for")
    if p.get("params") is not None and not isinstance(p.get("params"), dict):
        return _out(403, "card_malformed", "the card's question is not a set of named values")
    mode = (os.getenv("FEDERATION_LICENCE_MODE", "off") or "off").strip().lower()
    bound, refused = cp.bind_home(await cp._peer_rows(db), peer_spiffe, p["home_registry"], mode, lane="audit-passport", partner_audit=True)
    if refused:
        return _out(*refused)
    home = bound["name"]
    try:
        await verify_devcard_envelope(db, p["agent_did"], env, home_hint=home)
    except PassportError as e:
        return _out(403, "card_signature", f"the card does not verify against {home}'s published keys: {getattr(e, 'detail', e)}")
    if str(bound.get("peer_type") or "").lower() != "partner":    # the partner audit lane (86-AG) keeps its own rule: the function names a partner no caller
        from . import agent_home
        unhomed = await agent_home.refusal_for(db, peer_spiffe, p["agent_did"], route="audit-read")   # V0688 88-WA: the card's agent is the presenter's
        if unhomed:
            return _out(*unhomed)
    if p.get("standing") != "active":
        return _out(403, "home_suspended", f"{home} says this developer is not in good standing: they read nothing here")
    try:
        out = await ag.serve_read(db, None, p["grant_id"], p["read"], endpoint=f"{FEDERATION_PATH} {p['grant_id']}/{p['read']}"[:300],
                                  params=p.get("params") or {}, remote=(home, p["developer_ref"]), remote_home=bound)
    except ag.AuditRefusal as r:
        return _out(r.status, r.code, r.sentence)
    return 200, out
