"""tp-chat: the chat link's runner, beside tp-proxy (design: the chat link as part of OurChat).

The registry delivers (GET /chat/sync with cursor, wait and for=me), the runner wakes, a client that speaks MCP needs
neither. One runner per agent, its one file session.yaml (theprotocol.chat.spec), its store (theprotocol.chat.store),
its waker (theprotocol.chat.wakers, interface version 1), /health and /metrics (theprotocol.chat.service), the command
tp-chat (theprotocol.chat.cli). Credentials are references, never values; the roster, the roles and who may decide come
from the room.
"""
from .spec import SPEC_VERSION, Session, SessionError, parse, read
from .store import Store, line_key
from .wakers import INTERFACE_VERSION, Retry, Wake, Waker, WakerError

__all__ = ["SPEC_VERSION", "Session", "SessionError", "parse", "read", "Store", "line_key", "INTERFACE_VERSION",
           "Retry", "Wake", "Waker", "WakerError"]
