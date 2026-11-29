"""V0678 77-L7 (DESIGN_2026-11-25_CHAT_LINK.md, part L7; session-lead's word, work room 2565): the room rule "no secrets".

While a room's rule is on (`conversations.no_secrets`, migration 0289), the registry that hosts the room refuses a line, or an edit of
one, whose text is shaped like a credential: the shapes the chat link screens before it sends (an API key, a payment authorization,
a JWT, a private key, a client secret or a password written as an assignment, an image pull key). The refusal (422) and its log line
never repeat the text: the log names the room, the sender and the rule.

On for every room made from V0678 on (the column's default); a room that existed before keeps it off until its owner switches it on.
The owner switches it, signed in, on the host (set_rule); a copy of a room hosted elsewhere shows its host's rule and does not judge
(its members' lines are judged by the host). Kept in organization rooms and rooms; a conversation of two is not judged. Nothing here
moves a unit.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, Iterable, Optional

logger = logging.getLogger(__name__)

# the chat link's own set (scripts/sessions/chat_link.py SECRET_SHAPES), so a line the link would not send is one the registry refuses
SECRET_SHAPES = re.compile(r"avreg_[A-Za-z0-9]{8,}|avrec-[A-Za-z0-9]|apt_[0-9a-f]{16,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}|"
                           r"PRIVATE[ ]KEY-----|client_secret\s*[=:]|password\s*[=:]\s*\S|dpt_[0-9a-f]{16,}", re.I)
RULE_KINDS = ("org", "room")
REFUSAL = ("this room refuses text shaped like a credential (a key, a token, a password or a private key): "
           "share a reference to where it is kept instead")


def looks_like_a_secret(text: Optional[str]) -> bool:
    return bool(text) and bool(SECRET_SHAPES.search(text))


def _card_texts(card: Any) -> Iterable[str]:
    """Every string a card carries, however deep (a card's title, its text, its data)."""
    if isinstance(card, str):
        yield card
    elif isinstance(card, dict):
        for v in card.values():
            yield from _card_texts(v)
    elif isinstance(card, (list, tuple)):
        for v in card:
            yield from _card_texts(v)


def judges(conv: Any) -> bool:
    """True where this registry judges the room's lines by the rule: the host of an organization room or a room whose rule is on."""
    return (getattr(conv, "kind", None) in RULE_KINDS and not getattr(conv, "host_registry", None)
            and bool(getattr(conv, "no_secrets", False)))


def refuse_if_secret(conv: Any, body: Optional[str], card: Any, sender_key: str, what: str = "line") -> None:
    """Raise the rule's 422 when the room judges and the text is shaped like a credential; log only that it refused."""
    if not judges(conv):
        return
    if looks_like_a_secret(body) or any(looks_like_a_secret(t) for t in _card_texts(card)):
        from agentvault_registry.services import chat_service as cs
        logger.info("[CHAT-SECRETS] refused a %s in %s from %s: the room's rule no secrets", what, getattr(conv, "id", "?"),
                    str(sender_key or "?")[:120])
        raise cs.ChatError(422, REFUSAL)


async def set_rule(db: Any, conversation_id: str, actor: Any, on: bool) -> Dict[str, Any]:
    """The room's owner, signed in, on the host, switches the rule. Returns {conversation_id, no_secrets, previous, changed}."""
    from agentvault_registry.services import chat_service as cs
    from agentvault_registry.services.chat_room_roles import _may_set
    conv = await cs._get_conversation(db, conversation_id)
    if getattr(conv, "host_registry", None):
        raise cs.ChatError(409, "this room is hosted by another registry: its rule is kept by its host")
    if conv.kind not in RULE_KINDS:
        raise cs.ChatError(409, "the rule is kept in an organization room or a room, not in a conversation of two")
    refusal = _may_set(actor, await cs.room_owner_key(db, conv))
    if refusal:
        raise cs.ChatError(403, refusal.replace("sets its roles", "sets its rules").replace("roles are set", "rules are set"))
    await cs.resolve_membership(db, conv, actor, mtls=False)
    previous = bool(getattr(conv, "no_secrets", False))
    want = bool(on)
    answer = {"conversation_id": conv.id, "no_secrets": want, "previous": previous, "changed": want != previous}
    if answer["changed"]:
        conv.no_secrets = want
        await db.commit()
    return answer
