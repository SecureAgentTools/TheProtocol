"""90-ER (V0690): the record of a room tool's call keeps no words of a room.

A line can be erased for good. A copy of its words in the record of tool calls could not: it would stand in the row of
everybody who sent or read it, and no erase finds it there. So a row of a tool whose arguments or answer carry words of a
room keeps ids, numbers, fixed words and lengths; every other text is replaced by how long it was. mcp/audit.py applies
the rule before a row is written, and background_tasks/audit_words_cleanup.py applies the same rule to the rows from
before. Who called which tool, when, on which room and with which result stays.

The rule is a list of what may stay, not of what must go: a field that a later version adds is replaced until somebody
names it here. Pure: no database, no network.
"""
from __future__ import annotations

import json
import re
from typing import Any

# The tools whose arguments or answer can carry words of a room. tests/test_audit_words_90er.py reads every schema's name,
# so a new tool of a chat, a thread or a conversation that is missing here turns the suite red.
ROOM_TOOLS = frozenset("theprotocol_" + name for name in (
    "sendChatMessage changeChatMessage readThread syncChat waitForMe getChatInbox listConversations "
    "getChatCardHistory getChatBoard updateChatBoard postChatProgress updateChatProgress listChatRoomFiles "
    "getChatAttachment listChatApprovals listWaitingChatApprovals requestChatApproval getChatApprovalStatus "
    "consumeChatApproval decideChatApproval changeChatApproval decideChatPlan getWhatWaits "
    "openChatRoom joinChatRoom findChatRooms actInChatRoom chatRoomLinks "
    "respondChatRequest adminReviewMessages getChatRoomRoles getChatUnreadCount markChatRead blockChatPrincipal "
    "unblockChatPrincipal getWebhookDeliveries getRecentWebhookDeliveries "
    "getMyMcpAuditLog getAdminMcpAuditLogByActor getAdminAuditLogs "
    "listChatPins searchChat getChatRoom listMyOrgRooms "
    # 91-BD: an order's questions and answers can be taken back by who wrote them, and the order's reads answer with them
    "guildGetOrder guildQuestion getGuildNetworkOrder "
    # V0692 92-M2: an entry of a memory can be erased, so no copy of it may stay in the record of calls
    "startMemory readMemory searchMemory writeMemory confirmMemory").split())
# (a delivery of chat.message.received carries the whole line, and a receiver's answer can repeat it; the last three answer
# with other rows' details, which can be rows from before the rule)

MARK_KEY, MARK_VALUE = "words", "removed"   # what a row's details say once the rule has been applied

ADMIN_REQUEST = "theprotocol_adminRequest"   # any route: its row counts when the path is one that answers with lines
_ROOM_PATH = re.compile(r"chat|support/review|webhook|notification|audit-log|memory", re.IGNORECASE)

_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_DID = r"did:[a-z0-9]+:[A-Za-z0-9_.:%-]{1,200}"
_URL = r"https?://[A-Za-z0-9.-]{1,200}(?::\d{1,5})?/?"
_ID = re.compile(rf"(?:{_UUID}|[a-z]{{2,10}}_[0-9a-f]{{8,64}}|[0-9a-f]{{16,64}}|\d{{1,18}})")
_WHO = re.compile(rf"(?:{_DID}|dev:\d{{1,12}}|agt:{_DID}|(?:{_DID}|[A-Za-z0-9_.-]{{1,64}})@{_URL}|room:{_UUID}@{_URL})")
_TIME = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,9})?)?(?:Z|[+-]\d{2}:?\d{2})?)?")
_WORD = re.compile(r"[a-z][a-z_.]{0,39}")
_ADDRESS = re.compile(_URL)
_PATH = re.compile(r"/?[A-Za-z0-9_./{}-]{1,200}")
_MARK = re.compile(r"<(?:\d+ chars|redacted[:a-z0-9 ]*|truncated:[a-z0-9 ]+|dropped:size|key \d+|unserializable|sanitize-error)>")
_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{0,48}")
# A field name stays as it is written, except where whoever wrote the data chooses the names: a card's data and refs (the
# card check lets further fields through) and the body and query of an adminRequest. There only these names stay.
_FREE_NAMES_UNDER = frozenset({"data", "refs"})
_CARD_KEYS = frozenset((
    "action agent_did amount attachment_id body bytes card client_ref contract_id conversation_id created_at currency data "
    "deleted did edited_at height id items kind label lines mentions message method mime name note options order_id path "
    "preview reason refs reply_to rev sender seq sha256 state status steps summary text title type unlocks updated_at url v "
    "value width").split())
# what a refusal of one of these tools starts with: the call's own name and the status, never the reason's words
_REFUSED = re.compile(r"^((?:Error: )?(?:[A-Za-z0-9_./-]{1,120} )?(?:returned HTTP \d{3}|refused \(HTTP \d{3}\))|(?:Error: )?Invalid params)")

_TIME_KEYS = frozenset({"since", "timestamp", "date"})
_WHO_KEYS = frozenset({"did", "member", "principal", "address", "target", "remote_key", "target_remote_key", "sender"})
_ID_KEYS = frozenset({"id", "reply_to", "before", "after", "client_ref"})
_URL_KEYS = frozenset({"host", "host_registry", "registry", "home_registry", "origin"})
_WORD_KEYS = frozenset({"kind", "type", "state", "status", "action", "ptype", "join_rule", "sender_relation", "method",
                        "conversation_kind", "event_type", "severity", "word", "reason_word", "outcome", "mode", "for"})


def carries_words(tool_name: str, arguments: Any) -> bool:
    """Does a row of this call have to be written without words?"""
    if tool_name in ROOM_TOOLS:
        return True
    if tool_name != ADMIN_REQUEST:
        return False
    path = arguments.get("path") if isinstance(arguments, dict) else None
    return not isinstance(path, str) or bool(_ROOM_PATH.search(path))   # a path that cannot be read counts


def length(value: str) -> str:
    return f"<{len(value)} chars>"


def _stays(value: str, key: str) -> bool:
    if not value or _MARK.fullmatch(value):
        return True
    k = key.lower()
    if k in _ID_KEYS or k.endswith("_id") or k.endswith("_ids"):
        return bool(_ID.fullmatch(value) or _WHO.fullmatch(value))
    if k in _TIME_KEYS or k.endswith("_at"):
        return bool(_TIME.fullmatch(value))
    if k in _WHO_KEYS or k.endswith("_did"):
        return bool(_WHO.fullmatch(value))
    if k in _URL_KEYS:
        return bool(_ADDRESS.fullmatch(value))
    if k in _WORD_KEYS:
        return bool(_WORD.fullmatch(value) or (k == "method" and value.isalpha() and len(value) <= 7))
    return False


def refusal(text: str) -> str:
    """An error's text as a row keeps it: the call and the status, then how long the rest was."""
    if not text or _MARK.fullmatch(text):
        return text
    head = _REFUSED.match(text)
    if not head:
        return length(text)
    rest = text[head.end():]
    if not rest or (rest.startswith(": ") and _MARK.fullmatch(rest[2:])):
        return text
    return f"{head.group(1)}: {length(rest.lstrip(': '))}"


def _path(value: str) -> str:
    """A route's path keeps what stands before the "?", which names the room; the query is kept as its length."""
    head, mark, query = value.partition("?")
    if not _PATH.fullmatch(head):
        return length(value)
    if not mark:
        return head
    return f"{head}?{query if _MARK.fullmatch(query) else length(query)}"


def _name(key: str, n: int, listed_only: bool) -> str:
    if _ID.fullmatch(key) or _WHO.fullmatch(key):
        return key
    if key in _CARD_KEYS if listed_only else _KEY.fullmatch(key):
        return key
    return f"<key {n}>"


def _walk(value: Any, key: str, answer: bool, listed_only: bool = False) -> Any:
    if isinstance(value, dict):
        out = {}
        for n, (k, v) in enumerate(value.items()):
            k = str(k)
            name = _name(k, n, listed_only)
            below = listed_only or k in _FREE_NAMES_UNDER
            if answer and k == "text" and value.get("type") == "text":   # a tool answer's content item: JSON, or a refusal
                out[name] = _content_text(v)
            elif k in ("error", "upstream_error", "detail") and isinstance(v, str):
                out[name] = refusal(v)
            else:
                out[name] = _walk(v, k, answer, below)
        return out
    if isinstance(value, (list, tuple)):
        return [_walk(v, key, answer, listed_only) for v in value]
    if isinstance(value, str):
        if key == "path":
            return _path(value) if not _MARK.fullmatch(value) else value
        return value if _stays(value, key) else length(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return length(str(value))


def _content_text(text: Any) -> Any:
    if not isinstance(text, str):
        return _walk(text, "", True)
    try:
        doc = json.loads(text)
    except ValueError:
        return refusal(text)
    if not isinstance(doc, (dict, list)):
        return length(text)
    return json.dumps(_walk(doc, "", True), ensure_ascii=False, separators=(",", ":"))


def arguments_without_words(arguments: Any) -> Any:
    """A call's arguments: a text of the caller's is never read as JSON, so nothing inside it stays. The body and query of
    an adminRequest are the caller's own, so there only the listed field names stay."""
    if isinstance(arguments, dict) and ("body" in arguments or "params" in arguments):
        free = {k: _walk(v, k, False, listed_only=True) for k, v in arguments.items() if k in ("body", "params")}
        return {**_walk(arguments, "", False), **free}
    return _walk(arguments, "", False)


def answer_without_words(result: Any) -> Any:
    """A tool's answer (the MCP payload, a raw result, or a stored summary of either); an exception's or a string's text
    is kept as a refusal."""
    if isinstance(result, (dict, list, tuple)):
        return _walk(result, "", True)
    if result is None or isinstance(result, (bool, int, float)):
        return result
    return refusal(str(result))
