"""§OURSTATE-3b — the peer-facing half of cross-registry chat.

Two endpoints, both PEER-authenticated (mTLS / license / internal secret, via
the shared `require_peer_registry_identity` gate — one gate, every federation
surface, so a revoked operator stops working everywhere at once):

  POST /api/v1/federation/chat/deliver      host → resident: mirror a message.
  POST /api/v1/federation/chat/relay-send   resident → host: a resident's own
                                            person wrote; the HOST assigns seq.

Both are idempotent, because the wire is at-least-once by design: `deliver`
lands a repeat once (unique conversation+remote_seq) and `relay-send` lands a
repeat once (unique conversation+sender+client_ref, the same key the offline
queue has always used).

Peer identity is checked TWICE on purpose: the transport proves which registry
is calling, and the envelope's `host_registry` must ALSO resolve to an active
peer row. A caller that authenticates as one peer cannot then claim to be
speaking for another.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.federation_auth import require_peer_registry_identity
from ..database import get_db
from ..models import Conversation, ConversationParticipant
from ..services import agent_home as _home
from ..services import chat_federation as fed
from ..services.agent_home_routes import asks_agent_home
from ..services import chat_service as cs

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/federation/chat", tags=["OurChat Federation"])


@router.get("/attachments/{attachment_id}")
async def attachment_for_host(
    attachment_id: str,
    peer: str = Depends(require_peer_registry_identity),
    db: AsyncSession = Depends(get_db),
):
    """A file one of OUR residents sent into a thread another registry hosts, for that thread's host alone: the host
    fetches it once when the card is relayed and serves it to the thread from then on (V0670 70-C5). Any other caller is
    refused (403), a removed file is 410. Never inline, never sniffed."""
    if not fed.federation_enabled():
        raise HTTPException(status_code=501, detail="cross-registry chat is not enabled on this registry")
    try:
        att = await fed.attachment_for_host(db, attachment_id, peer)
    except cs.ChatError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)
    from fastapi.responses import FileResponse
    return FileResponse(att["path"], media_type="application/octet-stream", filename=att["filename"],
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
                                 "X-Attachment-Sha256": str(att.get("sha256") or "")})


async def mtls_peer_identity(request: Request) -> Optional[str]:
    """V0674 74-AT: the calling registry as its client certificate names it, or None. The certificate ALONE: the shared gate also accepts a
    federation licence header and the internal secret, and a room's file is served over mTLS only. A missing or unverifiable certificate is
    None (the route then answers as it answers every refusal), never an error that would answer differently."""
    from ..core.mtls_auth import get_client_spiffe_id
    try:
        return await get_client_spiffe_id(request)
    except HTTPException:
        return None
    except Exception:  # noqa: BLE001 - an unreadable certificate is no identity
        logger.warning("[ROOMFILES] the client certificate could not be read", exc_info=True)
        return None


# the client certificate alone, so the description names the scheme itself (no licence-header dependency here gives it one)
@router.get("/rooms/{room_ref}/files/{attachment_id}", openapi_extra={"security": [{"mTLSPeer": []}]})
@asks_agent_home("room_ref", via="helper", through=("services.chat_room_files:serve_to_copy",))   # the caller is bound by chat_room_files.bind_caller, which is the function's own binder
async def room_file_for_copy(
    room_ref: str,
    attachment_id: str,
    peer: Optional[str] = Depends(mtls_peer_identity),
    db: AsyncSession = Depends(get_db),
):
    """V0674 74-AT: a file posted in a room this registry hosts, for a registry that keeps a copy of the room and seats a current member of it,
    fetched when one of its members opens the file (services/chat_room_files.serve_to_copy: the checks and their order). Every refusal is the
    same 404, so an outsider learns nothing about a file; a 410 tells an entitled registry the file's line is gone. Never inline, never sniffed;
    every fetch is logged."""
    from fastapi.responses import FileResponse, JSONResponse
    from ..services import chat_room_files as rf
    if not fed.federation_enabled():
        raise HTTPException(status_code=501, detail="cross-registry chat is not enabled on this registry")
    status_code, out = await rf.serve_to_copy(db, room_ref, attachment_id, peer)
    if status_code != 200:
        return JSONResponse(out, status_code=status_code)
    return FileResponse(out["path"], media_type="application/octet-stream", filename=out["filename"],
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
                                 "Content-Security-Policy": "default-src 'none'; sandbox",
                                 "X-Attachment-Sha256": str(out.get("sha256") or "")})


def _translate(e: Exception):
    if isinstance(e, fed.FederationOff):
        # 501, not 403: the capability is absent here, which is a different
        # fact from "you may not". A peer should stop trying, not retry.
        return HTTPException(status_code=501, detail=str(e))
    if isinstance(e, cs.ChatError):
        return HTTPException(status_code=e.status_code, detail=e.detail)
    return None


@router.post("/deliver")
async def deliver(
    envelope: Dict[str, Any],
    peer: str = Depends(require_peer_registry_identity),
    db: AsyncSession = Depends(get_db),
):
    """Mirror one message from the thread's HOST into this registry.

    Returns `duplicate: true` with 200 for a repeat: the host counts that as
    delivered and stops retrying, which is why the receive must never 500 on a
    message it already has.
    """
    if "event" in envelope and "message" not in envelope:
        # V0663: an edit, a take-back, a reaction, a pin or a room's archive or close the HOST made (services/chat_fed_events)
        from ..services import chat_fed_events as fev
        try:
            res = await fev.receive_event(db, envelope, peer)
        except Exception as e:  # noqa: BLE001
            http = _translate(e)
            if http:
                raise http
            logger.exception("[CHATFED] event receive failed")
            raise HTTPException(status_code=500, detail="event could not be applied")
        if not res.get("duplicate"):
            try:
                said = {**(envelope.get("event") or {}), "action": res.get("action")}
                if res.get("card"):
                    said["type"] = "card"        # V0689 89-OC: a card moved, which is no new line for anybody
                await fev.announce(db, res["conversation_id"], said,
                                   message_id=res.get("message_id"))
            except Exception:  # noqa: BLE001 — a missed live push costs a reader a refresh, never the change
                logger.warning("[CHATFED] the live push of an event failed", exc_info=True)
        return {k: v for k, v in res.items() if k != "fan"}
    try:
        out = await fed.receive_delivery(db, envelope, peer)
    except Exception as e:  # noqa: BLE001
        http = _translate(e)
        if http:
            raise http
        logger.exception("[CHATFED] receive failed")
        raise HTTPException(status_code=500, detail="delivery could not be mirrored")

    # Realtime for OUR residents, POST-COMMIT (§ESDUP) — they read their own
    # registry, so this is the only push that reaches them.
    if not out.get("duplicate") and (out.get("residents") or out.get("resident_agents")):
        m_in = envelope.get("message") or {}
        payload = {"id": out.get("message_id"), "seq": out.get("seq"), "host_seq": out.get("remote_seq"),
                   "conversation_id": out.get("conversation_id"),
                   "kind": m_in.get("kind"), "body": m_in.get("body"), "card": m_in.get("card"),
                   "sender_ptype": out.get("sender_ptype") or "remote",
                   "sender_id": out.get("sender_local") or (m_in.get("sender") or {}).get("id"),
                   "sender_name": out.get("sender_display"), "client_ref": m_in.get("client_ref"),
                   "reply_to": out.get("reply_to"),             # 90-KL: the copy's own id of the answered line, or none
                   "mentions": out.get("mentions") or []}       # Batch B P2: the live copy names them too
        if (out.get("sender_ptype") or "remote") == "remote":      # V0670 70-C9: a remote sender's stated identity, as the thread read serves it
            _sid = (await cs.remote_identities(db, [cs.principal_key("remote", out.get("sender_local") or "")])).get(
                cs.principal_key("remote", out.get("sender_local") or ""))
            if _sid:
                payload["sender_identity"] = _sid
        # §TWOAGENT G1 step 2: the recipients are the mirror's ACTIVE local rows (developers AND agents), never the
        # sender itself: our own relayed message coming home with its canonical seq must not wake the agent that
        # wrote it (the echo half of the loop guard). A pending agent is told of the knock instead.
        sender_key = cs.principal_key(out.get("sender_ptype") or "remote", out.get("sender_local") or "")
        conv = await cs._get_conversation(db, out["conversation_id"])
        recipients = await cs.recipients_snapshot(db, conv, _KeyOnly(sender_key))
        if str(m_in.get("client_ref") or "").startswith(("gstep-", "cstep-")):      # V0689 89-OC: a step's line carries its card
            line = await db.get(cs.ChatMessage, out.get("message_id"))
            if line is not None and cs.is_step_line(line):
                payload["reply_to"] = line.reply_to
                payload["step"] = True
                payload["cards"] = await cs.cards_beside(db, conv, line, "")
        # V0677 77-L1: under the copy's own kind. A copied room line was delivered as "dm", so live_wakes woke every on-call
        # agent here with every line of the room and notice_type_for made each one a direct-message notice
        if not m_in.get("erased"):                 # 90-ER: a line erased on the way is news to nobody
            cs.deliver(
                out["conversation_id"], conv.kind, payload, recipients,
                str(out.get("sender_display") or ""))
        for did in out.get("pending_agents") or []:
            cs.spawn(cs.notify_request_received(
                out["conversation_id"], conv.kind, did, payload, str(out.get("sender_display") or "")))
        for developer_id in out.get("invited_developers") or []:       # V0690 90-RM: a person invited into a room
            cs.spawn(cs.notify_room_invitation(
                out["conversation_id"], conv.title, str(out.get("sender_display") or ""), developer_id=developer_id))
    return out


class RelayEvent(BaseModel):
    """V0663: a resident's member asks this registry (the thread's host) for a change: an edit, a take-back, a reaction or a pin."""
    conversation_ref: str = Field(..., max_length=64, description="The HOST's conversation id")
    actor_key: str = Field(..., max_length=320, description="handle@https://their.registry")
    actor_display: str = Field("", max_length=200)
    type: str = Field(..., pattern="^(edit|delete|reaction|pin|erase)$")
    message_seq: int = Field(..., ge=1)
    body: Optional[str] = Field(None, max_length=8192)
    word: Optional[str] = Field(None, max_length=16)
    on: Optional[bool] = None
    reason: Optional[str] = Field(None, max_length=32, description="erase: one of personal_data, secret, insult, mistake, other")


@router.post("/relay-event")
@asks_agent_home("actor_key")
async def relay_event(
    req: RelayEvent,
    peer: str = Depends(require_peer_registry_identity),
    db: AsyncSession = Depends(get_db),
):
    """A resident's member changed a message in a thread WE host. The same rules as a local thread (sender only and the window
    for an edit, a room's operators for a pin, the closed reaction words); applied here, queued for every registry that has a member
    (the asker's included) and answered with this registry's own result. Peer registries only (mTLS)."""
    if not fed.federation_enabled():
        raise HTTPException(status_code=501, detail="cross-registry chat is not enabled on this registry")
    from ..services import chat_fed_events as fev
    await _home.require_key(db, peer, req.actor_key, route="chat-relay-event")   # V0688 88-WA: an agent's change is relayed by its home (or its frame)
    try:
        out = await fev.host_apply_relayed(db, req.model_dump(exclude_none=True), peer)
    except cs.ChatError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)
    fan = out.pop("_fan", None)
    if fan is not None:
        try:
            msg = fan.get("message") or {}
            await fev.announce(db, fan["conv"].id, fan["event"], message_id=msg.get("id") or out.get("message_id"),
                               actor_display=fan.get("display") or "")
        except Exception:  # noqa: BLE001
            logger.warning("[CHATFED] the live push of a relayed change failed", exc_info=True)
    return out


class AgentWordIn(BaseModel):
    dids: List[str] = Field(..., max_length=100, description="agents of THIS registry the caller (a room's host) has asked about")


@router.post("/agents/mtls")
async def agents_mtls_word(req: AgentWordIn, peer: str = Depends(require_peer_registry_identity), db: AsyncSession = Depends(get_db)):
    """V0671 71-RM2, HOME side: the mTLS word (enrolled, and when revoked) of this registry's own agents that hold a seat in a room the CALLER hosts: what a host
    asks before it admits a post in a room that asks agents for an active identity, instead of relying on the home's claim alone. Peer registries only (mTLS);
    nothing is said of an agent the caller has no seat for."""
    if not fed.federation_enabled():
        raise HTTPException(status_code=501, detail="cross-registry chat is not enabled on this registry")
    from ..services import chat_rooms as rooms
    return await rooms.word_for_host(db, peer, req.dids)


@router.get("/rooms/{room_ref}/rule")
async def room_rule(room_ref: str, peer: str = Depends(require_peer_registry_identity), db: AsyncSession = Depends(get_db)):
    """V0671 71-RM1: the room's agent-mTLS rule as it stands now, for a registry that has a member in it (a copy asks before it refuses
    one of its own agents for the rule). Peer registries only (mTLS); to a registry with no seat the room does not exist."""
    if not fed.federation_enabled():
        raise HTTPException(status_code=501, detail="cross-registry chat is not enabled on this registry")
    from ..services import chat_rooms as rooms
    try:
        return await rooms.rule_for_peer(db, room_ref, peer)
    except cs.ChatError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


class _KeyOnly:
    """The one attribute `recipients_snapshot` reads from a sender: its principal key."""

    def __init__(self, key: str):
        self.key = key


class StateChange(BaseModel):
    conversation_ref: str = Field(..., max_length=64, description="The HOST's conversation id")
    participant_key: str = Field(..., max_length=320, description="id@https://their.registry")
    state: str = Field(..., pattern="^(active|left|join)$")
    # §TWOAGENT G1 household seat (V0436): a join names the ACTIVE agent participant the owner joins through (its home
    # vouches for both), the owner's display name for the visible join, and that row's client_ref (chosen by the home).
    household_of: Optional[str] = Field(None, max_length=320)
    participant_display: Optional[str] = Field(None, max_length=200)
    client_ref: Optional[str] = Field(None, min_length=8, max_length=64)
    # Batch B P4: an agent's home gives its word for the agent's mTLS identity when it accepts an invite to a room
    member_mtls: Optional[Dict[str, Any]] = None


@router.post("/state")
@asks_agent_home("participant_key", "household_of")
async def state_change(
    req: StateChange,
    peer: str = Depends(require_peer_registry_identity),
    db: AsyncSession = Depends(get_db),
):
    """
    A resident's home says that its participant accepted (or left) a thread this registry hosts. Only the
    participant's own home may say so; accepting a pending request tells the requester's owner. Peer registries only
    (mTLS).

    \f
    §TWOAGENT G1 step 2: a resident's home says its participant ACCEPTED (or left) a thread this registry hosts.
    Only the participant's own home may say so; an accept of a pending knock tells the knocker's owner.
    """
    if not fed.federation_enabled():
        raise HTTPException(status_code=501, detail="cross-registry chat is not enabled on this registry")
    await _home.require_key(db, peer, req.participant_key, route="chat-state")   # V0688 88-WA
    await _home.require_key(db, peer, req.household_of, route="chat-state")
    try:
        return await fed.apply_remote_state(db, req.conversation_ref, req.participant_key, req.state, peer,
                                            household_of=req.household_of,
                                            participant_display=req.participant_display, client_ref=req.client_ref,
                                            member_mtls=req.member_mtls)
    except cs.ChatError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


class RoomJoin(BaseModel):
    """V0659 (f): a resident's home carries one of its own principals' join to a room this registry hosts."""
    room_ref: str = Field(..., max_length=64, description="The HOST's conversation id of the room")
    participant_key: str = Field(..., max_length=320, description="id@https://their.registry (the caller's own)")
    participant_display: Optional[str] = Field(None, max_length=200)
    # Batch B P4: an agent's home's word for its mTLS identity ({enrolled, revoked_at}); a room that asks for it reads it
    member_mtls: Optional[Dict[str, Any]] = None
    # V0670 70-C9: the public identity the joiner's own home states for it (a person's flare); kept only for the caller's own member
    participant_identity: Optional[Dict[str, Any]] = None


@router.post("/rooms/join")
@asks_agent_home("participant_key")
async def room_join(
    req: RoomJoin,
    peer: str = Depends(require_peer_registry_identity),
    db: AsyncSession = Depends(get_db),
):
    """
    A resident's home asks for its principal to join a room this registry hosts: seated active under the room's rule
    'anyone' (or an invite already seated), pending under 'request', refused under 'invited'. Answers the room's head.
    Peer registries only (mTLS); the calling registry may join only its own residents.

    \f
    V0659 (f): the binding rule (session-lead, room seq 2201) is chat_rooms.seat_remote's first check: the key's origin
    must be the authenticated peer, so one registry cannot join a room, or dodge its ban, in another's name.
    """
    if not fed.federation_enabled():
        raise HTTPException(status_code=501, detail="cross-registry chat is not enabled on this registry")
    from agentvault_registry.services import chat_rooms as rooms
    await _home.require_key(db, peer, req.participant_key, route="chat-join")   # V0688 88-WA: an agent joins through its home (or its frame)
    try:
        return await rooms.seat_remote(db, req.room_ref, req.participant_key, req.participant_display, peer,
                                       member_mtls=req.member_mtls, identity=req.participant_identity)
    except cs.ChatError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


class RoomLinkLook(BaseModel):
    """V0690 90-RM: a resident's home asks what a link to a room here opens, for one of its own."""
    secret: str = Field(..., min_length=16, max_length=128)
    participant_key: str = Field(..., max_length=320, description="id@https://their.registry (the caller's own)")


class RoomLinkJoin(RoomLinkLook):
    """V0690 90-RM: and joins that one by it."""
    participant_display: Optional[str] = Field(None, max_length=200)
    member_mtls: Optional[Dict[str, Any]] = None
    participant_identity: Optional[Dict[str, Any]] = None


@router.post("/rooms/link-look")
@asks_agent_home("participant_key")
async def room_link_look(
    req: RoomLinkLook,
    peer: str = Depends(require_peer_registry_identity),
    db: AsyncSession = Depends(get_db),
):
    """
    What a link into a room this registry hosts opens, for a resident of the calling registry: the room's name, topic, owner
    and how many are in it. A link that is unknown, used, run out or taken back answers 404. Peer registries only (mTLS).

    \f
    V0690 90-RM: the secret travels in this body only, never in a path or a query; a look uses nothing.
    """
    if not fed.federation_enabled():
        raise HTTPException(status_code=501, detail="cross-registry chat is not enabled on this registry")
    from agentvault_registry.services import chat_room_links as links
    await _home.require_key(db, peer, req.participant_key, route="chat-join")
    try:
        return await links.look_for_peer(db, req.secret, req.participant_key, peer)
    except cs.ChatError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


@router.post("/rooms/link-join")
@asks_agent_home("participant_key")
async def room_link_join(
    req: RoomLinkJoin,
    peer: str = Depends(require_peer_registry_identity),
    db: AsyncSession = Depends(get_db),
):
    """
    A resident of the calling registry joins a room hosted here by its link, which is then used up. A ban, a full room and
    the room's own rules win over a link. Answers the room's head. Peer registries only (mTLS).

    \f
    V0690 90-RM (services/chat_room_links.use_for_peer): the calling registry may join only its own residents.
    """
    if not fed.federation_enabled():
        raise HTTPException(status_code=501, detail="cross-registry chat is not enabled on this registry")
    from agentvault_registry.services import chat_room_links as links
    await _home.require_key(db, peer, req.participant_key, route="chat-join")
    try:
        return await links.use_for_peer(db, req.secret, req.participant_key, req.participant_display, peer,
                                        member_mtls=req.member_mtls, identity=req.participant_identity)
    except cs.ChatError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


class RelaySend(BaseModel):
    conversation_ref: str = Field(..., max_length=64,
                                  description="The HOST's conversation id")
    sender_key: str = Field(..., max_length=320,
                            description="handle@https://sender.registry")
    sender_display: str = Field("", max_length=200)
    kind: str = Field("text", max_length=12)
    body: Optional[str] = Field(None, max_length=8192)
    card: Optional[Dict[str, Any]] = None
    client_ref: str = Field(..., min_length=8, max_length=64)
    reply_to_seq: Optional[int] = Field(None, ge=1, description="The HOST's number of the line this one answers")   # V0689 89-CL
    # Batch B P4: an agent sender's home's word for its mTLS identity ({enrolled, revoked_at}), asked in a room that wants it
    sender_mtls: Optional[Dict[str, Any]] = None
    # V0670 70-C9: the public identity the sender's own home states for a person sender (their flare); kept on their seat only
    sender_identity: Optional[Dict[str, Any]] = None


@router.post("/relay-send", status_code=201)
@asks_agent_home("sender_key")
async def relay_send(
    req: RelaySend,
    peer: str = Depends(require_peer_registry_identity),
    db: AsyncSession = Depends(get_db),
):
    """A resident's person wrote in a thread WE host. We assign the seq (the
    host is the only writer of it), store, and fan out to everyone, including
    back to the sender's own registry, so their mirror carries the canonical
    ordering rather than a local guess."""
    if not fed.federation_enabled():
        raise HTTPException(status_code=501,
                            detail="cross-registry chat is not enabled on this registry")
    parsed = fed.parse_remote_key(req.sender_key)
    if not parsed:
        raise HTTPException(status_code=422,
                            detail="sender_key must be handle@https://their.registry")
    sender_handle, sender_base = parsed
    try:
        await fed.assert_peer_allowed(db, sender_base)
    except cs.ChatError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)
    # §TWOAGENT G1 step 2: caps per thread and per peer, and a tighter one for an AGENT sender, because two agents
    # that answer automatically would otherwise relay into each other forever (the loop guard's rate half).
    spent = []
    if not await fed.fed_rate_ok("relay_thread", req.conversation_ref):
        spent.append(("relay_thread", req.conversation_ref))
    if not await fed.fed_rate_ok("relay_peer", sender_base):
        spent.append(("relay_peer", sender_base))
    if sender_handle.lower().startswith("did:") and not await fed.fed_rate_ok("relay_agent_thread", req.conversation_ref):
        spent.append(("relay_agent_thread", req.conversation_ref))
    if spent:
        # V0664: the wait the sender is told is the longest of the caps that were spent (less would only be refused again)
        wait = max([await fed.fed_rate_wait(k, p) for k, p in spent])
        raise HTTPException(status_code=429, headers={"Retry-After": str(int(wait))},
                            detail="this thread's cross-registry message rate is capped; slow down "
                                   "(an agent answering automatically is capped tighter)")
    # §TWOAGENT (2026-09-23): only the sender's own home may relay for it. Any active peer could relay as another
    # peer's participant, because the caller was checked against nothing.
    if not await fed.caller_is(db, peer, sender_base):
        raise HTTPException(status_code=403, detail="the calling registry is not the sender's home registry")

    conv = (await db.execute(select(Conversation).where(
        Conversation.id == req.conversation_ref))).scalars().first()
    if conv is None or conv.host_registry:
        # Either we do not know it, or we are a mirror too — in both cases we
        # are not the host and must not invent a seq for someone else's thread.
        raise HTTPException(status_code=404, detail="this registry does not host that thread")

    part = (await db.execute(select(ConversationParticipant).where(
        ConversationParticipant.conversation_id == conv.id,
        ConversationParticipant.ptype == "remote",
        ConversationParticipant.remote_key.in_(fed.remote_key_forms(req.sender_key))))).scalars().first()   # V0670 70-C12
    if part is None:
        raise HTTPException(status_code=403,
                            detail=f"'{req.sender_key}' is not a participant in that thread")
    if part.state == "left":
        raise HTTPException(status_code=409, detail="that participant has left the thread")
    # V0688 88-WA: an agent's line comes from its home (or its frame); the seat this registry stored is the record of the home, the key is only the word
    _seat = fed.parse_remote_key(part.remote_key or "")
    await _home.require_key(db, peer, req.sender_key, route="chat-relay-send", recorded=[_seat[1]] if _seat else [])
    # V0659 (f): in a room, the host's own gates (seated and active, not muted, not banned) before any seq is taken
    from agentvault_registry.services import chat_rooms as rooms
    try:
        await rooms.relay_gate(db, conv, part)
        # Batch B P4: in a room that asks for agent mTLS, every relayed post of an agent carries its home's word for it, and the host asks the home
        # itself (V0671 71-RM2: a lapse the post's own word does not carry is refused here too). V0674 74-KS: the one predicate the seat was kept on
        # (rooms.vouch_verdict), never this registry's copy of its card; a withdrawn vouch refuses the post and drops the seat.
        sk = fed.parse_remote_key(req.sender_key or "")
        if cs.room_requires_agent_mtls(conv) and sk and rooms._is_agent_key(sk[0]):
            await rooms.post_vouched_or_hold(db, part, sk[0], sk[1], req.sender_mtls)
    except cs.ChatError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)

    # V0670 70-C9: what its home states for this sender is kept on its seat (the caller was proved to BE the sender's home above, so it states for
    # its own member only: keep_on_seat refuses a block for anyone else's)
    from agentvault_registry.services import chat_remote_identity as _rid
    _rid.keep_on_seat(part, req.sender_identity, sender_base)
    # V0669: the name its home stated, else the one this registry knows (its seat, our copy of its card, the fallback): never
    # the raw key, which used to name the line on the host's live payload and in every delivery to the other members' homes
    sender_name = cs.clean_display_name(req.sender_display) or await cs.remote_known_name(db, req.sender_key)
    actor = cs.Actor("remote", display_name=sender_name)
    # Actor has no 'remote' branch by design (it models THIS registry's
    # principals); the insert path takes the sender fields explicitly instead.
    queued = []

    async def _queue(m):
        # §TWOAGENT G1 step 4: out to every remote participant's home (the sender's too, so its mirror learns the
        # canonical seq), in the message's own transaction: a failure here stores nothing and the sender's home
        # answers "NOT sent", where it used to store a message no other registry would ever receive.
        try:
            queued.append(await fed.enqueue_delivery(db, conv, m, sender_name))
        except Exception as e:  # noqa: BLE001 — refused by name, never swallowed
            await db.rollback()
            logger.warning("[CHATFED] relay-send: delivery rows not written for %s: %s", conv.id, type(e).__name__)
            raise cs.ChatError(503, "the relayed message could not be queued for delivery; nothing was stored") from e
    try:
        # V0670 70-C5: a file card's file is fetched from the sender's home and kept here under the card's id, before
        # anything is stored, so the host serves the file the card names; any refusal stores nothing (the home says NOT sent)
        card = await fed.take_relayed_file(db, conv, req.sender_key, sender_base, req.card) if req.kind == "card" else req.card
        msg, duplicate = await cs.insert_remote_message(
            db, conv, part, req.sender_key, req.sender_display,
            req.kind, req.body, card, req.client_ref, before_commit=_queue, reply_to_seq=req.reply_to_seq)
    except cs.ChatError as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)
    del actor

    payload = cs.serialize_message(msg)
    payload["sender_name"] = sender_name
    _sid = (await cs.remote_identities(db, [cs.principal_key("remote", req.sender_key)])).get(cs.principal_key("remote", req.sender_key))
    if _sid:
        payload["sender_identity"] = _sid          # V0670 70-C9: the sender's stated identity rides the live line too
    if not duplicate:
        # §TWOAGENT G1 step 3: the REAL sender, so a participant here who blocks that remote principal is skipped
        # (it used to be a stand-in developer -1, which nobody could block)
        recipients = await cs.recipients_snapshot(db, conv, _KeyOnly(cs.principal_key("remote", req.sender_key)))
        cs.deliver(
            conv.id, conv.kind, payload, recipients, payload["sender_name"])
        logger.info("[CHATFED] relay-send accepted seq=%s, %s deliveries queued", msg.seq, sum(queued))
    return {"seq": int(msg.seq), "duplicate": duplicate, "conversation_id": conv.id,
            "peer": peer}
