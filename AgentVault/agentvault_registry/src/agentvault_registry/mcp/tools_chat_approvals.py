"""MCP tools: approvals in the chat (V0650 (l), 2026-10-31, agentvault2-14; routers/chat.py, services/chat_approvals.py).

    requestChatApproval       agent JWT: ask the org's owner for a decision, in the agent's org room; with `options`
                              (V0652 (ab)) a choice: 2 to 5 labels, one of which the decider chooses
    getChatApprovalStatus     agent JWT or developer key: one request, its decision and the proof; wait_seconds holds
                              the answer up to 20 seconds while it is pending (the fastest way for a session to learn
                              the decision)
    decideChatApproval        developer key or JWT: approve or deny one request, several, or every pending one (the
                              org's owner or a named approver; an agent context is refused); choose (V0652 (ab)) one
                              option of one choice request
    consumeChatApproval       agent JWT (V0651 (o)): open ONE act with an approval the agent asked for, named by the
                              act's sha256; the registry records the use once and refuses a second
    changeChatApproval        agent JWT (91-IN): the agent that asked takes a waiting request back (or ends its plan),
                              reports a plan's step as failed, asks that a waiting step open another act, or takes
                              that ask back
    decideChatPlan            developer JWT (91-IN): what is decided about a plan after its first decision: a stopped
                              plan goes on, a change of a step is accepted or refused (the owner or a named approver)

A refusal carries its reason INSIDE `error` (the dispatcher renders a result carrying `error` as `Error: <error>` and
drops every other key, §BATCH3). A decision that waits for a phone confirmation answers `status: step_up_required`
WITHOUT an `error` key, so the challenge reaches the caller (castVote's rule).
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

import httpx

from .auth_bridge import MCPAuthContext, format_tool_exception, mcp_forwarded_headers, require_agent_auth, \
    require_developer_auth
from .auth_bridge import mcp_http_client  # D6-514: every client to this registry carries the MCP relay proof
from .refusal import refusal_reason
from .tools_agent import REGISTRY_SELF_URL
from ..core.path_segment import seg
from ..services.chat_act_facts import UNSEEN

logger = logging.getLogger(__name__)
_TIMEOUT = 15.0
WAIT_MAX_S = 20

_AGENT_JWT = {"type": "string", "description": "Optional: the asking agent's JWT (getAgentToken), when this "
                                               "connection holds a developer key"}


async def _call(method: str, path: str, *, token: str, params: Optional[dict] = None, body: Optional[dict] = None,
                timeout: float = _TIMEOUT) -> Tuple[Optional[httpx.Response], Optional[Dict[str, Any]]]:
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {token}", **mcp_forwarded_headers()}
    try:
        async with mcp_http_client(timeout=timeout) as client:
            r = await client.request(method, f"{REGISTRY_SELF_URL}{path}", params=params, json=body, headers=headers)
        return r, None
    except httpx.TimeoutException:
        return None, {"error": f"{method} {path} timed out"}
    except Exception as e:  # noqa: BLE001 — every failure reaches the caller as a sentence
        logger.error("chat approvals %s %s error: %s", method, path, e, exc_info=True)
        return None, {"error": format_tool_exception(e)}


def _answer(r: httpx.Response, op: str) -> Dict[str, Any]:
    if r.status_code in (200, 201):
        try:
            data = r.json()
        except ValueError:
            return {"error": f"{op} returned HTTP {r.status_code}: the registry's answer was not JSON"}
        return data if isinstance(data, dict) else {"items": data}
    return {"error": f"{op} returned HTTP {r.status_code}: {refusal_reason(r)}"}


def _token(auth: MCPAuthContext) -> Optional[Dict[str, Any]]:
    if auth.auth_type == "anonymous" or not auth.raw_token:
        return {"error": "This tool requires authentication (an agent JWT or a developer key)."}
    return None


async def request_chat_approval(auth: MCPAuthContext, conversation_id: str, title: str, client_ref: str,
                                reason: str = "", unlocks: str = "", expires_in_seconds: int = 3600,
                                artifact_sha256: str = "", artifact_label: str = "",
                                production_impact: bool = False, options: Optional[List[str]] = None,
                                steps: Optional[List[Dict[str, Any]]] = None, ordered: bool = True,
                                act_facts: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Ask the organization's owner (or a named approver) to approve something, in the org's room. The request shows
    pinned above the room's history with Approve and Deny; the decision arrives as an approval.decided card, on
    /chat/sync, and through getChatApprovalStatus. A repeat client_ref returns the original request (agent JWT)."""
    require_agent_auth(auth)
    if (miss := _token(auth)):
        return miss
    if not conversation_id or not title or not client_ref:
        return {"error": "conversation_id, title and client_ref are required"}
    body: Dict[str, Any] = {"client_ref": str(client_ref), "title": str(title),
                            "expires_in_seconds": int(expires_in_seconds or 3600),
                            "production_impact": bool(production_impact)}
    for k, v in (("reason", reason), ("unlocks", unlocks), ("artifact_sha256", artifact_sha256),
                 ("artifact_label", artifact_label)):
        if v:
            body[k] = str(v)
    if options:   # V0652 (ab): a choice; the registry checks the labels (2 to 5, each 1 to 80 characters, all distinct)
        if not isinstance(options, (list, tuple)):
            return {"error": "options must be a list of 2 to 5 short labels"}
        body["options"] = [str(o) for o in options]
    if steps:     # V0678 77-P3: a plan: 2 to 12 steps, each the act it opens; the registry checks them (CHAT_APPROVAL_PLANS)
        if not isinstance(steps, (list, tuple)):
            return {"error": "steps must be a list of 2 to 12 objects, each with a label and an artifact_sha256"}
        # each object as the route takes it; anything else goes as it is and the registry refuses it by name (its rule, not a copy)
        body["steps"] = [{"label": str(x.get("label") or ""), "artifact_sha256": str(x.get("artifact_sha256") or ""),
                          "production": bool(x.get("production", False)), "kind": str(x.get("kind") or "step"),
                          **({} if x.get("act_facts") is None else {"act_facts": x["act_facts"]})}
                         if isinstance(x, dict) else x for x in steps]
        body["ordered"] = bool(ordered)
    if act_facts is not None:   # 91-CA: what the act will do, as the card shows it; the registry checks and records it
        body["act_facts"] = act_facts
    r, err = await _call("POST", f"/api/v1/chat/conversations/{seg(conversation_id)}/approvals",
                         token=auth.raw_token, body=body)
    return err or _answer(r, "requestChatApproval")


async def get_chat_approval_status(auth: MCPAuthContext, approval_id: str, wait_seconds: int = 0) -> Dict[str, Any]:
    """One approval request: its status (pending, approved, denied, expired), and once decided who decided, when, in
    which role, how, the presence proof when one was asked for, and the registry's signed statement. wait_seconds
    (0 to 20) holds the answer while it is pending. Any member of the room may read it (agent JWT or developer key)."""
    if (miss := _token(auth)):
        return miss
    if not approval_id:
        return {"error": "approval_id is required"}
    try:
        w = max(0, min(WAIT_MAX_S, int(wait_seconds or 0)))
    except (TypeError, ValueError):
        return {"error": f"wait_seconds must be a whole number from 0 to {WAIT_MAX_S}"}
    r, err = await _call("GET", f"/api/v1/chat/approvals/{seg(approval_id)}", token=auth.raw_token,
                         params={"wait": w}, timeout=w + 10.0)
    return err or _answer(r, "getChatApprovalStatus")


def _step_number(step: Any) -> Optional[int]:
    """A plan's step, 1 to 12, or None for anything else."""
    try:
        n = int(step)
    except (TypeError, ValueError):
        return None
    return n if 1 <= n <= 12 else None


async def consume_chat_approval(auth: MCPAuthContext, approval_id: str, act_label: str, act_sha256: str,
                                production: bool = True, step: Optional[int] = None,
                                act_facts: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """V0651 (o): open one act with an approval you asked for: the registry checks it is approved by the org's owner
    or a named approver who still holds that right, unexpired, asked with production_impact (for a production act),
    names this act's sha256, and never used, then records the use once; a second use is refused naming the act it
    opened (agent JWT, the agent that asked)."""
    require_agent_auth(auth)
    if (miss := _token(auth)):
        return miss
    if not approval_id or not act_label or not act_sha256:
        return {"error": "approval_id, act_label and act_sha256 are required"}
    body: Dict[str, Any] = {"act_label": str(act_label), "act_sha256": str(act_sha256), "production": bool(production)}
    if step is not None:   # V0678 77-P3: a plan's step (1 to 12); the registry refuses a step of a single-act approval
        n = _step_number(step)
        if n is None:
            return {"error": "step must be a whole number from 1 to 12"}
        body["step"] = n
    if act_facts is not None:   # 91-CA: a card that showed facts opens only with the same ones
        body["act_facts"] = act_facts
    r, err = await _call("POST", f"/api/v1/chat/approvals/{seg(approval_id)}/consume", token=auth.raw_token, body=body)
    return err or _answer(r, "consumeChatApproval")


def _decided(r: httpx.Response, op: str, body: Dict[str, Any], again: str, digest: str) -> Dict[str, Any]:
    """A decision route's answer; a 428 for the phone's confirmation is no error: it carries the challenge and what to call again,
    `shown` named with it when `body` carried one, since the second call is asked for it too."""
    if r.status_code == 409 and UNSEEN in refusal_reason(r):   # 91-CA: the route's sentence speaks to a page
        return {"error": f"{op} returned HTTP 409: This card says what its act will do. Read it first (getChatApprovalStatus), "
                         f"then call again with its {digest} in shown. Nothing was decided."}
    if r.status_code == 428:
        try:
            pending = r.json()
        except ValueError:
            pending = None
        if isinstance(pending, dict) and pending.get("error") == "step_up_required":
            return {"status": "step_up_required", "message": pending.get("message") or "Confirm this decision on your phone.",
                    "step_up": pending.get("step_up"),
                    "next": (f"Approve the challenge in Pocket, Approvals, then call {op} again with {again}"
                             + (" and the same shown." if "shown" in body else "."))}
    return _answer(r, op)


CHANGE_ACTIONS = ("take_back", "step_failed", "change_step", "take_back_change")


async def change_chat_approval(auth: MCPAuthContext, approval_id: str, action: str, step: Optional[int] = None,
                               note: str = "", client_ref: str = "", artifact_sha256: str = "", label: str = "",
                               reason: str = "", expires_in_seconds: int = 3600, amendment_id: str = "",
                               act_facts: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """91-IN: what the agent that asked does with its own request or plan, each through the route that exists. Nothing here
    decides: a stopped plan and a changed step wait for the organization's owner or a named approver."""
    require_agent_auth(auth)
    if (miss := _token(auth)):
        return miss
    if action not in CHANGE_ACTIONS:
        return {"error": "action must be take_back, step_failed, change_step or take_back_change"}
    if not approval_id:
        return {"error": "approval_id is required"}
    base = f"/api/v1/chat/approvals/{seg(approval_id)}"
    body: Optional[Dict[str, Any]] = None
    if action == "take_back":
        path = f"{base}/withdraw"
    elif action == "take_back_change":
        if not amendment_id:
            return {"error": "take_back_change needs amendment_id (getChatApprovalStatus lists a plan's changes)"}
        path = f"{base}/amendments/{seg(amendment_id)}/withdraw"
    else:
        n = _step_number(step)
        if n is None:
            return {"error": f"{action} needs step, a whole number from 1 to 12"}
        if action == "step_failed":
            path, body = f"{base}/steps/{n}/fail", ({"note": str(note)[:500]} if note else {})
        else:
            if not client_ref or not artifact_sha256:
                return {"error": "change_step needs client_ref and artifact_sha256 (the act the step should open instead)"}
            path = f"{base}/steps/{n}/amend"
            body = {"client_ref": str(client_ref), "artifact_sha256": str(artifact_sha256),
                    "expires_in_seconds": int(expires_in_seconds or 3600)}
            if label:
                body["label"] = str(label)
            if reason:
                body["reason"] = str(reason)
            if act_facts is not None:   # 91-CA: the new act's facts, shown beside the ones approved before
                body["act_facts"] = act_facts
    r, err = await _call("POST", path, token=auth.raw_token, body=body)
    return err or _answer(r, "changeChatApproval")


# 91-IN: a tool of its own, apart from decideChatApproval: a change of a step is decided `approve` or `deny` only, and a tool's
# `decision` that also takes `choose` would advertise what that route refuses (tests/test_mcp_schemas_state_route_constraints.py)
PLAN_DECISIONS = ("go_on", "accept_change", "refuse_change")


async def decide_chat_plan(auth: MCPAuthContext, approval_id: str, act: str, amendment_id: str = "", note: str = "",
                           challenge_id: str = "", shown: Optional[List[str]] = None) -> Dict[str, Any]:
    """91-IN: a plan after its first decision: go_on lets a stopped plan try its failed step once more; accept_change and
    refuse_change decide one change of a step. The organization's owner or a named approver, signed in; never a key."""
    require_developer_auth(auth)
    if (miss := _token(auth)):
        return miss
    if act not in PLAN_DECISIONS:
        return {"error": "act must be go_on, accept_change or refuse_change"}
    if not approval_id:
        return {"error": "approval_id is required (the plan's id)"}
    base = f"/api/v1/chat/approvals/{seg(approval_id)}"
    body: Dict[str, Any] = {"surface": "mcp"}
    if act == "go_on":
        path = f"{base}/resume"
    else:
        if not amendment_id:
            return {"error": f"{act} needs amendment_id (getChatApprovalStatus lists a plan's changes)"}
        path = f"{base}/amendments/{seg(amendment_id)}/decide"
        body["decision"] = "approve" if act == "accept_change" else "deny"
        if shown and act == "accept_change":   # 91-CA: the change's facts_digest, read before it is accepted
            body["shown"] = [str(x) for x in shown]
    if note:
        body["note"] = str(note)[:500]
    if challenge_id:
        body["challenge_id"] = str(challenge_id)[:44]
    r, err = await _call("POST", path, token=auth.raw_token, body=body)
    return err or _decided(r, "decideChatPlan", body, "the same approval_id, act and amendment_id plus challenge_id", "facts_digest")


async def decide_chat_approval(auth: MCPAuthContext, conversation_id: str, decision: str,
                               approval_ids: Optional[List[str]] = None, note: str = "",
                               challenge_id: str = "", option: Optional[int] = None,
                               shown: Optional[List[str]] = None) -> Dict[str, Any]:
    """Approve or deny approval requests in an org room: the ids given, or with none given every request pending
    there now (read first, so the registry always decides an explicit set). The org's owner or a named approver only;
    an agent context is refused. Where the room asks for a phone confirmation the answer is status step_up_required
    with a challenge: approve it in Pocket, Approvals, then call again with challenge_id (developer key or JWT)."""
    require_developer_auth(auth)
    if (miss := _token(auth)):
        return miss
    if decision not in ("approve", "deny", "choose"):
        return {"error": "decision must be approve or deny (or choose, for a choice request)"}
    if not conversation_id:
        return {"error": "conversation_id is required"}
    ids = [str(i) for i in (approval_ids or []) if str(i).strip()]
    if decision == "choose" and (len(ids) != 1 or option is None):   # V0652 (ab)
        return {"error": "choose decides one choice request: give its id in approval_ids and the option's index"}
    if not ids:
        r, err = await _call("GET", f"/api/v1/chat/conversations/{seg(conversation_id)}/approvals",
                             token=auth.raw_token, params={"status": "pending", "limit": 50})
        if err:
            return err
        listing = _answer(r, "decideChatApproval")
        if "error" in listing:
            return listing
        # an approval is never decided as a choice, nor a choice approved (V0652 (ab)): "approve all" leaves choices;
        # V0678 77-P3: and plans, each approved by itself after its steps are read (the registry refuses one in a batch)
        ids = [i["id"] for i in listing.get("items") or [] if i.get("status") == "pending"
               and not (decision == "approve" and (i.get("options") or i.get("plan")))]
        if not ids:
            return {"decision": decision, "decided": [], "skipped": {}, "note": "nothing is pending in this room"}
    body: Dict[str, Any] = {"decision": decision, "approval_ids": ids[:50], "surface": "mcp"}
    if decision == "choose":
        body["option"] = int(option)
    if shown and decision == "approve":   # 91-CA: the digests of the requests whose facts were read; never filled in from a listing
        body["shown"] = [str(x) for x in shown]
    if note:
        body["note"] = str(note)[:500]
    if challenge_id:
        body["challenge_id"] = str(challenge_id)[:44]
    r, err = await _call("POST", f"/api/v1/chat/conversations/{seg(conversation_id)}/approvals/decide",
                         token=auth.raw_token, body=body)
    return err or _decided(r, "decideChatApproval", body, "the same conversation_id, decision and approval_ids plus challenge_id",
                           "request_digest")


_CONV = {"type": "string", "description": "The organization room's conversation id"}


def _act_facts(what: str) -> Dict[str, Any]:
    """91-CA: one `act_facts` argument. Its shape stands in the words only: the registry checks it, and a compact list stays small."""
    return {"type": "object", "description": what + " An object: does (1 to 6 lines of up to 160 characters: what the act will "
            "do), way_back (\"None\" or \"Yes: ...\"), and where they apply where (up to 12 names), version ({from, to}) and starts "
            "(ISO time with zone). Plain words, at most 2000 bytes, no links, mail addresses, DIDs or host names."}

CHAT_APPROVAL_AGENT_TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "name": "theprotocol_requestChatApproval",
        "description": ("Ask your organization's owner (or a named approver) for a decision, in the org's room: what "
                        "you ask, why, what it unlocks, how long it stays open. It shows pinned above the room's "
                        "history with Approve and Deny; the decision arrives as a card, on /chat/sync and through "
                        "getChatApprovalStatus. A repeat client_ref returns the original request. The answer's deciders_here "
                        "says how many people of the room can decide it; at 0 nobody can, as its note says. Agent JWT."),
        "inputSchema": {"type": "object", "properties": {
            "conversation_id": _CONV,
            "title": {"type": "string", "description": "What is asked, in one line (1 to 200 characters)"},
            "client_ref": {"type": "string", "description": "Your idempotency key (8 to 64 characters)"},
            "reason": {"type": "string", "description": "Why (up to 2000 characters)", "default": ""},
            "unlocks": {"type": "string", "description": "The action an approval unlocks", "default": ""},
            "expires_in_seconds": {"type": "integer", "description": "60 s to 7 days (default 3600)",
                                   "default": 3600},
            "artifact_sha256": {"type": "string", "description": "sha256 of the artifact the approval is about; the "
                                                                 "decision repeats it", "default": ""},
            "artifact_label": {"type": "string", "description": "A human name for that artifact", "default": ""},
            "production_impact": {"type": "boolean", "description": "The action touches production (you declare "
                                                                    "it; a room may ask for a phone confirmation)",
                                  "default": False},
            "options": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 80},
                        "minItems": 2, "maxItems": 5,
                        "description": "Optional: a choice instead of yes or no: 2 to 5 short labels; the decider "
                                       "taps one, or declines them all (V0652)"},
            "steps": {"type": "array", "minItems": 2, "maxItems": 12,
                      "items": {"type": "object", "properties": {
                          "label": {"type": "string", "minLength": 1, "maxLength": 200,
                                    "description": "What the step's act is, as the room reads it"},
                          "artifact_sha256": {"type": "string", "minLength": 64, "maxLength": 71,
                                              "description": "The sha256 of the act this step opens"},
                          "production": {"type": "boolean", "default": False,
                                         "description": "The act touches production (where the registry allows it)"},
                          "kind": {"type": "string", "enum": ["step", "restore"], "default": "step",
                                   "description": "restore: the act that closes the bracket, usable once the plan "
                                                  "cannot go on and until an hour after its expiry"},
                          "act_facts": _act_facts("Optional: what this step's act will do.")},
                          "required": ["label", "artifact_sha256"]},
                      "description": "Optional: a PLAN (V0678): 2 to 12 steps decided once, each opening one act "
                                     "once (consume with step). Leave artifact_sha256 and options out; at most 12 hours"},
            "ordered": {"type": "boolean", "default": True,
                        "description": "With steps: each step waits for the ones before it (false: any order)"},
            "act_facts": _act_facts("Optional, for one act: what it will do, shown to whoever decides; the use must bring "
                                    "the same."),
            "agent_jwt": _AGENT_JWT,
        }, "required": ["conversation_id", "title", "client_ref"]},
    },
    {
        "name": "theprotocol_getChatApprovalStatus",
        "description": ("One approval request or choice, as it stands. It is pending, approved, denied, chosen or expired, a choice's "
                        "options and the one chosen; once decided, who decided, when, "
                        "in which role, how (credential kind, MCP relay), the phone proof when one was asked for, and "
                        "the registry's signed statement. wait_seconds (0 to 20) holds the answer while it is "
                        "pending. Any member of the room may read it. Agent JWT or developer key."),
        "inputSchema": {"type": "object", "properties": {
            "approval_id": {"type": "string", "description": "The request's id (apr_...)"},
            "wait_seconds": {"type": "integer", "description": "Wait up to this many seconds while it is pending "
                                                               "(0 to 20)", "default": 0},
            "agent_jwt": _AGENT_JWT,
        }, "required": ["approval_id"]},
    },
    {
        "name": "theprotocol_consumeChatApproval",
        "description": ("Open ONE act with an approval you asked for. The registry checks (V0651) it is approved by "
                        "the org's owner or a named approver who still holds that right, unexpired, asked with "
                        "production_impact for a production act, names this act's sha256 (the artifact_sha256 it was "
                        "asked with), and never used; then it records the use once and posts a line under the "
                        "approval card. A second use is refused, naming the act it opened. Agent JWT: the agent that "
                        "asked."),
        "inputSchema": {"type": "object", "properties": {
            "approval_id": {"type": "string", "description": "The request's id (apr_...)"},
            "act_label": {"type": "string", "minLength": 1, "maxLength": 200,
                          "description": "What the act is, as the room should read it (1 to 200 characters)"},
            "act_sha256": {"type": "string", "minLength": 64, "maxLength": 71,
                           "description": "The act's sha256 (64 hex, `sha256:` accepted): it must equal the "
                                          "approval's artifact_sha256"},
            "production": {"type": "boolean", "description": "A production act: the approval must have been asked "
                                                            "with production_impact (default true)", "default": True},
            "step": {"type": "integer", "minimum": 1, "maximum": 12,
                     "description": "A plan's step (V0678): the step this act is; required for a plan, refused for a "
                                    "single-act approval. A second use of a step is refused, naming its act"},
            "act_facts": _act_facts("When the card (or the step) showed facts: the same ones."),
            "agent_jwt": _AGENT_JWT,
        }, "required": ["approval_id", "act_label", "act_sha256"]},
    },
    {
        "name": "theprotocol_changeChatApproval",
        "description": ("Change an approval or a plan you asked for. take_back: a request that still waits for its decision "
                        "leaves; an approved plan ends, and only its restore steps still open. step_failed: the act a plan's "
                        "step opened failed; the plan stops until the organization's owner or a named approver lets it go on "
                        "(step, and a note saying what failed). change_step: ask that one waiting step open another act (step, "
                        "client_ref, artifact_sha256, and why); it is decided anew, and the step opens nothing until then. "
                        "take_back_change: withdraw that ask (amendment_id). None of these decides anything. Agent JWT: the "
                        "agent that asked."),
        "inputSchema": {"type": "object", "properties": {
            "approval_id": {"type": "string", "description": "The request's or plan's id (apr_...)"},
            "action": {"type": "string", "enum": list(CHANGE_ACTIONS), "description": "What to do"},
            "step": {"type": "integer", "minimum": 1, "maximum": 12,
                     "description": "step_failed and change_step: the plan's step"},
            "note": {"type": "string", "description": "step_failed: what failed, for the decider (no secrets)"},
            "client_ref": {"type": "string",
                           "description": "change_step: your idempotency reference (8 to 64 characters)"},
            "artifact_sha256": {"type": "string",
                                "description": "change_step: the sha256 of the act the step should open instead"},
            "label": {"type": "string", "description": "change_step, optional: the step's new label"},
            "reason": {"type": "string", "description": "change_step, optional: why the act changes (no secrets)"},
            "act_facts": _act_facts("change_step: what the new act will do; required when the step showed facts."),
            "expires_in_seconds": {"type": "integer", "default": 3600,
                                   "description": "change_step: how long the ask waits for a decision"},
            "amendment_id": {"type": "string", "description": "take_back_change: the ask's id (ama_...)"},
            "agent_jwt": _AGENT_JWT,
        }, "required": ["approval_id", "action"]},
    },
]

CHAT_APPROVAL_DEVELOPER_TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "name": "theprotocol_decideChatApproval",
        "description": ("Approve or deny approval requests in an organization room: the ids given, or with none given "
                        "every request pending there now. Only pending, unexpired requests are decided; the rest are "
                        "listed in skipped by name. The org's owner or a named approver only; agents never decide. "
                        "Where the room asks for a phone confirmation the answer is status step_up_required with a "
                        "challenge to approve in Pocket, Approvals; call again with challenge_id. A signed-in "
                        "session (a developer JWT) only: an API key, a connector's included, cannot decide (V0653 "
                        "(w)); open the request in the console or Pocket instead. Read each request first "
                        "(getChatApprovalStatus): one that states act_facts is approved only with its request_digest in shown."),
        "inputSchema": {"type": "object", "properties": {
            "conversation_id": _CONV,
            "decision": {"type": "string", "enum": ["approve", "deny", "choose"],
                         "description": "approve or deny; choose decides one choice request by one of its options"},
            "option": {"type": "integer", "minimum": 0, "maximum": 4,
                       "description": "With choose: the index of the option chosen (0 for the first)"},
            "approval_ids": {"type": "array", "items": {"type": "string"},
                             "description": "The requests to decide (1 to 50); omit for every pending one"},
            "note": {"type": "string", "description": "Optional: a note kept with the decision", "default": ""},
            "challenge_id": {"type": "string", "description": "Optional: the challenge you approved on your phone "
                                                              "for THIS decision", "default": ""},
            "shown": {"type": "array", "items": {"type": "string"},
                      "description": "With approve: the request_digest of each request whose act_facts you read"},
        }, "required": ["conversation_id", "decision"]},
    },
    {
        "name": "theprotocol_decideChatPlan",
        "description": ("Decide about a plan after its first decision. go_on: a plan stopped at a failed step tries that step "
                        "once more, and the later steps follow. accept_change or refuse_change: one change of a waiting step "
                        "(amendment_id): accepted, the step opens the new act only; refused, the old one again. The "
                        "organization's owner or a named approver only; agents never decide. A signed-in session (a developer "
                        "JWT) only: an API key cannot decide. Where the room asks for a phone confirmation the answer is status "
                        "step_up_required with a challenge to approve in Pocket, Approvals; call again with challenge_id. Read the "
                        "plan first (getChatApprovalStatus): a change that states act_facts is accepted only with its facts_digest "
                        "in shown."),
        "inputSchema": {"type": "object", "properties": {
            "approval_id": {"type": "string", "description": "The plan's id (apr_...)"},
            "act": {"type": "string", "enum": list(PLAN_DECISIONS), "description": "What is decided"},
            "amendment_id": {"type": "string", "description": "accept_change and refuse_change: the change's id (ama_...)",
                             "default": ""},
            "note": {"type": "string", "description": "Optional: a note kept with the decision", "default": ""},
            "challenge_id": {"type": "string", "description": "Optional: the challenge you approved on your phone "
                                                              "for THIS decision", "default": ""},
            "shown": {"type": "array", "items": {"type": "string"},
                      "description": "With accept_change: the change's facts_digest, once you read its act_facts"},
        }, "required": ["approval_id", "act"]},
    },
]
