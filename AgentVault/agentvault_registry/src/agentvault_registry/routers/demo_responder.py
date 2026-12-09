"""V0681 80-DR (order gwo_48cdef497d08314fe79aefda): a sandbox-only stand-in that answers for the demo agents a registry's own cards name.

On Sandbox Gallery every demo agent's card names https://sandbox-g.theprotocol.cloud/api/v1/demo/<agent> as its endpoint, and nothing
answered there: the health checker asks the declared address itself (HEAD, then GET; a 404 reads unhealthy), so the desk read the wallet
UNHEALTHY, and an eval's call to it scored 0. This route answers for those agents, and only:

- on a registry that states it is a sandbox (core/registry_environment: REGISTRY_ENVIRONMENT is exactly "sandbox"). Anywhere else every path
  here answers 404, before anything is read.
- for an agent whose own active card on this registry (a native agent's card, never a mirror) names exactly this path as its endpoint: its
  `url`, `agent_host` or an interface's url. Any other name answers 404.

What it answers:
- GET or HEAD on the agent's address, or on /health under it: healthy, with the agent's name and DID and a line saying it is a demonstration.
- POST, a plain A2A message ({"parts": [...]}, as the eval runner sends) or a JSON-RPC message/send: a reply that is a pure function of the
  agent and the text it was sent, so the same message always gets the same words and an eval can score it.

It reads the agent's card and nothing else: no money moves, nothing is written, and every reply says so. Out of the OpenAPI schema (and so out
of the developers' API reference), like the API tester's sandbox-internal routes: it is a gallery's stand-in, not an API a developer builds on.
"""
from __future__ import annotations

import re
import uuid
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.registry_environment import registry_environment
from ..database import get_db

router = APIRouter(prefix="/demo", tags=["demo"], include_in_schema=False)

PATH_PREFIX = "/api/v1/demo/"
NOT_HERE = "Not found"
DEMO_LINE = ("This is a demonstration agent on a sandbox registry: it answers every message the same way, does no work, moves no units and "
             "writes nothing.")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_REPLY_ID = uuid.UUID("6f1c2e1a-80d2-4c0b-9a5e-0d3e5f7a8b91")   # the namespace of a reply's id: same agent and text, same id
_ECHO_MAX = 280

# A native agent's card (the agents row is this registry's own agent), active, with no federation source; the LIKE narrows the read to cards
# that mention the path, and demo_agent() then checks the path exactly (a name's `_` is a LIKE wildcard and is checked as a letter there).
_CANDIDATES = text(
    "SELECT c.agent_did, c.name, c.card_data FROM agents a JOIN agent_cards c ON c.agent_did = a.did "
    "WHERE c.is_active AND c.card_data #>> '{federation_metadata,source_registry}' IS NULL "
    "AND c.card_data::text LIKE :needle ORDER BY c.updated_at DESC, c.id LIMIT 20"
)


def _is_sandbox() -> bool:
    return registry_environment() == "sandbox"


def _endpoints(card: Dict[str, Any]) -> List[str]:
    """Every address a card declares for its agent, in the order the readers ask them (the eval runner: agent_host, url, interfaces)."""
    out: List[str] = [v for v in (card.get("agent_host"), card.get("url")) if isinstance(v, str) and v]
    ifaces = card.get("supportedInterfaces") or card.get("interfaces") or []
    if isinstance(ifaces, list):
        out += [i["url"] for i in ifaces if isinstance(i, dict) and isinstance(i.get("url"), str) and i["url"]]
    return out


def names_this_path(card: Dict[str, Any], agent: str) -> bool:
    want = PATH_PREFIX + agent
    for url in _endpoints(card if isinstance(card, dict) else {}):
        try:
            if urlparse(url).path.rstrip("/") == want:
                return True
        except ValueError:
            continue
    return False


async def demo_agent(db: AsyncSession, agent: str) -> Optional[Dict[str, Any]]:
    """{did, name} of the agent this registry's own card names at /api/v1/demo/<agent>, or None. One read; no write."""
    if not _NAME.match(agent or ""):
        return None
    rows = (await db.execute(_CANDIDATES, {"needle": f"%{PATH_PREFIX}{agent}%"})).all()
    for did, name, card in rows:
        if names_this_path(card or {}, agent):
            return {"did": did, "name": (name or (card or {}).get("name") or agent)}
    return None


async def _answering(db: AsyncSession, agent: str) -> Dict[str, Any]:
    if not _is_sandbox():
        raise HTTPException(404, NOT_HERE)          # off a sandbox: nothing here, and nothing is read
    found = await demo_agent(db, agent)
    if not found:
        raise HTTPException(404, NOT_HERE)
    return found


def _text_of(body: Any) -> str:
    """The text an A2A message carries: a plain message, {"message": ...}, or JSON-RPC's params.message; text parts joined."""
    if not isinstance(body, dict):
        return ""
    msg = body
    if isinstance(body.get("params"), dict) and isinstance(body["params"].get("message"), dict):
        msg = body["params"]["message"]
    elif isinstance(body.get("message"), dict):
        msg = body["message"]
    parts = msg.get("parts") if isinstance(msg, dict) else None
    if not isinstance(parts, list):
        return ""
    return " ".join(str(p.get("text")).strip() for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str)).strip()


def demo_reply(name: str, said: str) -> str:
    """The reply's words: a pure function of the agent's name and what it was sent."""
    said = " ".join(said.split())[:_ECHO_MAX]
    heard = f'You sent: "{said}".' if said else "You sent no text."
    return f"Hello from {name}. {heard} {DEMO_LINE}"


def _message(found: Dict[str, Any], said: str) -> Dict[str, Any]:
    words = demo_reply(found["name"], said)
    return {"kind": "message", "role": "agent", "messageId": str(uuid.uuid5(_REPLY_ID, f"{found['did']}\n{said}")),
            "parts": [{"kind": "text", "text": words}], "metadata": {"demo": True}}


def _health(found: Dict[str, Any]) -> Dict[str, Any]:
    return {"status": "healthy", "agent": found["name"], "did": found["did"], "demo": True, "note": DEMO_LINE}


# HEAD is declared, not left to the framework: FastAPI's GET route answers HEAD with 405, and the health checker reads a 405 as "there and
# answering" (healthy), so off a sandbox the agent would have read healthy. A declared HEAD meets the same gate (404 off a sandbox).
@router.api_route("/{agent}", methods=["GET", "HEAD"], summary="A demo agent's address on a sandbox: healthy (V0681 80-DR)")
async def demo_address(agent: str, db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    return _health(await _answering(db, agent))


@router.api_route("/{agent}/health", methods=["GET", "HEAD"], summary="A demo agent's health on a sandbox (V0681 80-DR)")
async def demo_health(agent: str, db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    return _health(await _answering(db, agent))


@router.post("/{agent}", summary="A demo agent's reply on a sandbox: the same words for the same message (V0681 80-DR)")
async def demo_message(agent: str, request: Request, db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    found = await _answering(db, agent)
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 — a body that is not JSON is a message with no text
        body = None
    if isinstance(body, dict) and body.get("jsonrpc") == "2.0":
        if body.get("method") not in ("message/send", "tasks/send"):
            return {"jsonrpc": "2.0", "id": body.get("id"),
                    "error": {"code": -32601, "message": "This demonstration agent answers message/send only."}}
        return {"jsonrpc": "2.0", "id": body.get("id"), "result": _message(found, _text_of(body))}
    msg = _message(found, _text_of(body))
    return {"role": msg["role"], "parts": msg["parts"], "messageId": msg["messageId"], "demo": True}
