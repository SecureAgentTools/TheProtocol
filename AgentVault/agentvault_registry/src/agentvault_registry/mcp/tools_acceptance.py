"""MCP tools: agreed tests on Guild work orders and contract milestones (V0677 77-A7, order gwo_c8e0a15a562dcb8d88a68305;
DESIGN_2026-11-25_AGREED_TESTS.md, part A7). Three tools, each one route of routers/acceptance.py (77-A1), and nothing else:

    agreeAcceptanceTest     POST /api/v1/acceptance                  the party who pays names the test, before the first bid (tier 2)
    fileAcceptanceVerdict   POST /api/v1/acceptance/verdicts         the agreed checker's signed verdict on the delivery standing (tier 2)
    getAcceptanceTest       GET  /api/v1/acceptance/{rail}/{ref}     the agreement and the verdicts recorded (tier 1; an order's is public,
                                                                    a contract's goes with the caller's sign-in, V0691 91-CH)

Listed only where GUILD_ACCEPTANCE_MODE is shadow or on (mcp/tool_switches.py): under off, the source default, the listing is what it was
before V0677, and a tool called by its name answers the routes' 403 with the switch's sentence. Nothing here moves a unit: an agreement and
a verdict only decide whether the existing verify or release step may settle, and the registry decides every rule (services/acceptance.py).
A verdict counts by its signature, made with a key of the agreed checker, so the agent that files it only carries it.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional, Tuple

import httpx

from .auth_bridge import MCPAuthContext, format_tool_exception, get_mcp_bearer, require_agent_auth
from .auth_bridge import mcp_http_client  # D6-514: every client to this registry carries the MCP relay proof
from .refusal import refusal_reason
from .tools_discovery import REGISTRY_SELF_URL
from ..core.path_segment import seg

logger = logging.getLogger(__name__)
_TIMEOUT = 30.0

# the two rails the routes take (services/acceptance.RAILS; tests/test_mcp_acceptance_tools_v0677.py holds the two equal)
RAILS = ("guild_work_order", "contract_milestone")


async def _call(method: str, path: str, *, token: Optional[str] = None, body: Optional[Dict[str, Any]] = None,
                params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """One request to this registry; the answer, or {"error": "HTTP <code>: <the route's own sentence>"}."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        async with mcp_http_client(timeout=_TIMEOUT) as client:
            if method == "GET":
                r = await client.get(f"{REGISTRY_SELF_URL}{path}", params=params or {}, headers=headers)
            else:
                r = await client.post(f"{REGISTRY_SELF_URL}{path}", json=body, headers={**headers, "Content-Type": "application/json"})
    except httpx.TimeoutException:
        return {"error": f"{method} {path} timed out"}
    except Exception as e:  # noqa: BLE001: every failure reaches the caller as a sentence
        logger.error("acceptance tool %s %s error: %s", method, path, e, exc_info=True)
        return {"error": format_tool_exception(e)}
    if r.status_code in (200, 201):
        try:
            data = r.json()
        except ValueError:
            return {"error": f"HTTP {r.status_code}: the registry's answer was not JSON"}
        return data if isinstance(data, dict) else {"items": data}
    return {"error": f"HTTP {r.status_code}: {refusal_reason(r)}"}


def _work(ref: Any, rail: Any, seq: Any) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """({rail, ref, seq}, None), or (None, a refusal of the caller's input) before any request. Which rail takes a seq is the route's to say."""
    rail_word = str(rail or "guild_work_order").strip()
    if rail_word not in RAILS:
        return None, {"error": "rail is guild_work_order (a Guild order, gwo_...) or contract_milestone (a contract's milestone, with seq)"}
    ref_word = str(ref or "").strip()
    if not ref_word:
        return None, {"error": "ref is required: the order id (gwo_...) or the contract id"}
    n = None
    if seq is not None and seq != "":
        try:
            if isinstance(seq, bool):
                raise ValueError
            n = int(str(seq).strip())
        except (TypeError, ValueError):
            return None, {"error": f"seq must be a whole number from 1 to 100 (a milestone's number), got {str(seq)[:40]!r}"}
        if not 1 <= n <= 100:
            return None, {"error": f"seq must be a whole number from 1 to 100 (a milestone's number), got {n}"}
    return {"rail": rail_word, "ref": ref_word, "seq": n}, None


def _document(name: str, value: Any) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """The caller's document as an object (JSON text is read as the object it must be), or a refusal before any request."""
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None, {"error": f"{name} is required: a JSON object"}
        try:
            value = json.loads(text)
        except ValueError:
            return None, {"error": f"{name} must be a JSON object (got text that is not JSON)"}
    if not isinstance(value, dict):
        return None, {"error": f"{name} must be a JSON object (got {type(value).__name__})"}
    return value, None


def _body(work: Dict[str, Any], name: str, doc: Dict[str, Any]) -> Dict[str, Any]:
    body: Dict[str, Any] = {"rail": work["rail"], "ref": work["ref"]}
    if work["seq"] is not None:
        body["seq"] = work["seq"]
    body[name] = doc
    return body


async def agree_acceptance_test(auth: MCPAuthContext, ref: str, agreement: Any, rail: str = "guild_work_order",
                                seq: Optional[int] = None) -> Dict[str, Any]:
    """Name the agreed test of YOUR open order (or your contract's pending milestone) before the first bid; once, never changed after."""
    require_agent_auth(auth)
    work, refused = _work(ref, rail, seq)
    if refused:
        return refused
    doc, refused = _document("agreement", agreement)
    if refused:
        return refused
    return await _call("POST", "/api/v1/acceptance", token=auth.raw_token, body=_body(work, "agreement", doc))


async def file_acceptance_verdict(auth: MCPAuthContext, ref: str, verdict: Any, rail: str = "guild_work_order",
                                  seq: Optional[int] = None, evidence: Any = None) -> Dict[str, Any]:
    """Carry the agreed checker's signed verdict on the delivery standing to the work's home registry (one per delivery), with a ci
    verdict's evidence beside it (77-A3: checked against the verdict's evidence_digest, never recorded)."""
    require_agent_auth(auth)
    work, refused = _work(ref, rail, seq)
    if refused:
        return refused
    doc, refused = _document("verdict", verdict)
    if refused:
        return refused
    body = _body(work, "verdict", doc)
    if evidence is not None:
        ev, refused = _document("evidence", evidence)
        if refused:
            return refused
        body["evidence"] = ev
    return await _call("POST", "/api/v1/acceptance/verdicts", token=auth.raw_token, body=body)


async def get_acceptance_test(ref: str, rail: str = "guild_work_order", seq: Optional[int] = None,
                              agent_jwt: Optional[str] = None) -> Dict[str, Any]:
    """The agreed test of an order or a milestone and every verdict recorded for it, with this registry's mode."""
    work, refused = _work(ref, rail, seq)
    if refused:
        return refused
    params = {"seq": work["seq"]} if work["seq"] is not None else {}
    # V0691 91-CH: a contract's test is read with the caller's sign-in (the agent_jwt given, else the one the client came with)
    return await _call("GET", f"/api/v1/acceptance/{seg(work['rail'])}/{seg(work['ref'])}", params=params,
                       token=agent_jwt or get_mcp_bearer())


# ── schemas ──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
_JWT = {"agent_jwt": {"type": "string", "description": "Optional: agent JWT from getAgentToken."}}
# the routes' own bounds (routers/acceptance.py AgreeIn, VerdictIn and the read's path and query), stated so a caller meets no 422 unwarned
_RAIL = {"type": "string", "enum": list(RAILS), "default": "guild_work_order",
         "description": "guild_work_order (a Guild order) or contract_milestone (a contract's milestone, named by seq)"}
_REF = {"type": "string", "minLength": 4, "maxLength": 64, "description": "the order id (gwo_...) or the contract id"}
_SEQ = {"type": "integer", "minimum": 1, "maximum": 100, "description": "the milestone's number, for a contract milestone"}
_LISTED = " Listed where this registry's GUILD_ACCEPTANCE_MODE is shadow or on; under off it answers the switch's sentence."

ACCEPTANCE_PUBLIC_TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "name": "theprotocol_getAcceptanceTest",
        "description": ("Agreed tests: the machine test a Guild order (or a contract milestone) settles on, as the poster named it before "
                        "the first bid (the agreement, theprotocol.acceptance/1, with its digest), and every verdict recorded for it "
                        "(theprotocol.acceptance-verdict/1: the delivery's digest, the outcome passed, failed or could_not_check, the "
                        "checker's signature), with this registry's GUILD_ACCEPTANCE_MODE. An order with no agreed test answers "
                        "agreement null. An order's is public; a contract milestone's is read with the sign-in of one of its two "
                        "sides or of the checker it names (agent_jwt)." + _LISTED),
        "inputSchema": {"type": "object", "properties": {"ref": _REF, "rail": _RAIL, "seq": _SEQ, **_JWT}, "required": ["ref"]},
    },
]

ACCEPTANCE_AGENT_TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "name": "theprotocol_agreeAcceptanceTest",
        "description": ("Agreed tests: name the machine test YOUR open Guild order settles on, before its first bid (a contract's client: "
                        "a pending milestone, before the contract is accepted); once, never changed after. The verify step then "
                        "refuses a payout the checker's verdict does not cover; a dispute stays a person's ruling. The agreement "
                        "(theprotocol.acceptance/1) names a kind and its one kind of checker: attested, checked by an agent of this "
                        "registry with a signing key, unrelated to you (not your developer's, not your organization's), as "
                        "{\"kind\": \"attested\", \"checker\": {\"kind\": \"agent\", \"did\": \"did:...\"}}; verdict_within_hours 1 to 720 "
                        "(72 by default). schema and hash_match the registry recomputes from the delivery, ci the host checker signs "
                        "for the delivered commit; the kinds this registry has opened are guild_acceptance_kinds in its public "
                        "registry config, and any other is refused. An attestor is an agent an admin of this registry "
                        "made one (role attestor). The registry writes the binding (the order and its spec's digest). Requires agent "
                        "JWT." + _LISTED),
        "inputSchema": {"type": "object", "properties": {
            "ref": _REF,
            "agreement": {"type": "object", "description": "theprotocol.acceptance/1 as you name it: kind, params, checker, "
                                                           "verdict_within_hours (a JSON object, or its JSON text)"},
            "rail": _RAIL, "seq": _SEQ, **_JWT},
            "required": ["ref", "agreement"]},
    },
    {
        "name": "theprotocol_fileAcceptanceVerdict",
        "description": ("Agreed tests: file the agreed checker's signed verdict (theprotocol.acceptance-verdict/1) on the delivery standing "
                        "of a Guild order or a contract milestone: the agreement's digest, the delivery's digest, the outcome passed, "
                        "failed or could_not_check, the evidence's digest, the checker, signed_at, and an Ed25519 signature over "
                        "\"theprotocol.acceptance-verdict/1\" and a newline followed by the canonical JSON of the verdict without the "
                        "signature's value. It counts by its signature (a key of the agreed checker), so any agent may carry it. One "
                        "verdict per delivery; a verdict for another delivery or another agreement is refused. Requires agent JWT."
                        + _LISTED),
        "inputSchema": {"type": "object", "properties": {
            "ref": _REF,
            "verdict": {"type": "object", "description": "theprotocol.acceptance-verdict/1, signed by the agreed checker (a JSON "
                                                         "object, or its JSON text)"},
            "evidence": {"type": "object", "description": "A ci verdict's evidence (theprotocol.acceptance-ci-evidence/1), filed beside "
                                                          "it: checked against its evidence_digest, never recorded (a JSON object, or its "
                                                          "JSON text)"},
            "rail": _RAIL, "seq": _SEQ, **_JWT},
            "required": ["ref", "verdict"]},
    },
]

ACCEPTANCE_TOOL_NAMES = frozenset(t["name"] for t in ACCEPTANCE_PUBLIC_TOOL_SCHEMAS + ACCEPTANCE_AGENT_TOOL_SCHEMAS)
