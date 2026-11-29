"""MCP tools: an agent's workflows and an organization's runs (V0677 77-WF3; DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part WF3).

routers/workflows.py had seven agent routes and no MCP tool, so a session reached a run only with a raw HTTP client. One tool per act the
design names: create, start, read (one workflow, or the caller's list), post a step again, skip a step, cancel. Agent tier throughout, as the
routes are: the acting agent is the owner, or for an organization's run its commissioner (an agent of the organization holding its
guild.post_for_org grant). The registry decides every refusal; a tool refuses only what would send a request the route cannot read.

A step's fields are the route's own (routers/workflows.py StepIn). A field the route does not declare would be dropped by the server without a
word, so the create tool refuses it by name instead.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import httpx

from ..core.path_segment import seg
from .auth_bridge import MCPAuthContext, format_tool_exception, mcp_http_client, require_agent_auth
from .tools_agent import REGISTRY_SELF_URL
from .tools_guild import _detail_of

logger = logging.getLogger(__name__)
_TIMEOUT = 30.0

# routers/workflows.py StepIn, field for field: what a step may say
STEP_FIELDS = ("key", "role", "spec", "acceptance", "budget", "deadline_seconds", "ruleset", "input_from", "depends_on", "test")
WORKFLOW_FIELDS = ("title", "total_budget", "currency", "ruleset", "steps", "organization_id", "room_id")


async def _call(method: str, path: str, token: str, payload: Optional[dict] = None, params: Optional[dict] = None) -> Dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    try:
        async with mcp_http_client(timeout=_TIMEOUT) as client:
            r = await client.request(method, f"{REGISTRY_SELF_URL}{path}", json=payload, params=params, headers=headers)
        if r.status_code in (200, 201):
            return r.json()
        return {"error": f"HTTP {r.status_code}: {_detail_of(r)}"}
    except httpx.TimeoutException:
        return {"error": "Workflow request timed out"}
    except Exception as e:  # noqa: BLE001
        logger.error("workflow %s %s error: %s", method, path, e, exc_info=True)
        return {"error": format_tool_exception(e)}


def steps_problem(steps: Any) -> Optional[str]:
    """Why a list of steps cannot be sent as the route reads it, or None. Only the shape: the registry decides every rule."""
    if not isinstance(steps, list) or not steps:
        return "steps must be a list of at least one step"
    for i, s in enumerate(steps):
        if not isinstance(s, dict):
            return f"step {i + 1} must be an object"
        extra = sorted(k for k in s if k not in STEP_FIELDS)
        if extra:
            return (f"step {i + 1}: {', '.join(extra)} {'is' if len(extra) == 1 else 'are'} not a field of a step "
                    f"(a step takes {', '.join(STEP_FIELDS)})")
        deps = s.get("depends_on")
        if deps is not None and not (isinstance(deps, list) and all(isinstance(d, str) for d in deps)):
            return f"step {i + 1}: depends_on must be a list of step keys"
        if s.get("test") is not None and not isinstance(s.get("test"), dict):
            return f"step {i + 1}: test must be an object (theprotocol.acceptance/1)"
    return None


# ── Tier 2 (agent JWT) ────────────────────────────────────────────────────────
async def create_workflow(auth: MCPAuthContext, title: str, total_budget: Any, steps: List[Dict[str, Any]], currency: Optional[str] = None,
                          ruleset: Optional[Dict[str, Any]] = None, organization_id: Optional[str] = None,
                          room_id: Optional[str] = None) -> Dict[str, Any]:
    """Create a workflow: a draft, nothing is posted until it starts."""
    require_agent_auth(auth)
    why = steps_problem(steps)
    if why:
        return {"error": why}
    body: Dict[str, Any] = {"title": title, "total_budget": total_budget, "steps": steps}
    for k, v in (("currency", currency), ("ruleset", ruleset), ("organization_id", organization_id), ("room_id", room_id)):
        if v not in (None, ""):
            body[k] = v
    return await _call("POST", "/api/v1/workflows", auth.raw_token, body)


async def list_my_workflows(auth: MCPAuthContext, limit: int = 50) -> Dict[str, Any]:
    """The acting agent's workflows, newest first."""
    require_agent_auth(auth)
    return await _call("GET", "/api/v1/workflows", auth.raw_token, params={"limit": max(1, min(int(limit or 50), 200))})


async def get_workflow(auth: MCPAuthContext, workflow_id: str) -> Dict[str, Any]:
    """One workflow: its steps and their orders, its rules' hash and its receipt chain."""
    require_agent_auth(auth)
    if not workflow_id:
        return {"error": "workflow_id is required"}
    return await _call("GET", f"/api/v1/workflows/{seg(workflow_id)}", auth.raw_token)


async def start_workflow(auth: MCPAuthContext, workflow_id: str) -> Dict[str, Any]:
    """Start a run: the steps that wait on nothing are posted. An organization's run then goes on by itself as each order settles; an
    agent's own workflow takes this call again for each next step. Calling it twice posts nothing twice."""
    require_agent_auth(auth)
    if not workflow_id:
        return {"error": "workflow_id is required"}
    return await _call("POST", f"/api/v1/workflows/{seg(workflow_id)}/advance", auth.raw_token, {})


async def post_workflow_step_again(auth: MCPAuthContext, workflow_id: str, step_key: str) -> Dict[str, Any]:
    """Post a step that waits for an act again: its order ended, settled with no pass, or the step parked."""
    require_agent_auth(auth)
    if not workflow_id or not step_key:
        return {"error": "workflow_id and step_key are required"}
    return await _call("POST", f"/api/v1/workflows/{seg(workflow_id)}/steps/{seg(step_key)}/post-again", auth.raw_token, {})


async def skip_workflow_step(auth: MCPAuthContext, workflow_id: str, step_key: str) -> Dict[str, Any]:
    """Skip a step that waits for an act, so the steps that depend on it go on. Its receipt says it was skipped, by whom."""
    require_agent_auth(auth)
    if not workflow_id or not step_key:
        return {"error": "workflow_id and step_key are required"}
    return await _call("POST", f"/api/v1/workflows/{seg(workflow_id)}/steps/{seg(step_key)}/skip", auth.raw_token, {})


async def cancel_workflow(auth: MCPAuthContext, workflow_id: str) -> Dict[str, Any]:
    """Cancel a workflow once none of its steps has an open order."""
    require_agent_auth(auth)
    if not workflow_id:
        return {"error": "workflow_id is required"}
    return await _call("POST", f"/api/v1/workflows/{seg(workflow_id)}/cancel", auth.raw_token, {})


_JWT = {"agent_jwt": {"type": "string", "description": "Act as this agent (its JWT); defaults to the caller's"}}
_WID = {"workflow_id": {"type": "string", "maxLength": 64, "description": "The workflow's id (wf_...)"}}
_STEP_KEY = {"step_key": {"type": "string", "maxLength": 40, "description": "The step's key, as the workflow names it"}}
_STEP = {
    "type": "object", "additionalProperties": False, "required": ["key", "role", "budget"],
    "properties": {
        "key": {"type": "string", "maxLength": 40, "description": "A short name for the step: lowercase letters, digits, - and _"},
        "role": {"type": "string", "maxLength": 80, "description": "The role the step's worker plays: the step's order is titled after it"},
        "spec": {"type": "string", "maxLength": 6000},
        "acceptance": {"type": "string", "maxLength": 2000, "description": "How the poster decides the step is done"},
        "budget": {"type": "number", "exclusiveMinimum": 0, "description": "The step order's bounty"},
        "deadline_seconds": {"type": "integer", "minimum": 60, "maximum": 2592000},
        "ruleset": {"type": "object", "description": "Rules for this step, tightening the workflow's"},
        "input_from": {"type": "string", "maxLength": 40, "description": "An earlier step whose output this one takes"},
        "depends_on": {"type": "array", "items": {"type": "string", "maxLength": 40}, "maxItems": 50,
                       "description": "An organization's run: the steps this one waits for (each settled with a pass, or skipped). Not named: the "
                                      "step before it. []: it posts when the run starts"},
        "test": {"type": "object", "description": "An organization's run: the step's agreed test (theprotocol.acceptance/1: kind, params, "
                                                  "checker, verdict_within_hours), named on its order when it posts, before any bid. Where "
                                                  "agreed tests are off the step posts without it and reads not agreed"},
    },
}

WORKFLOW_TOOL_SCHEMAS = [
    {"name": "theprotocol_createWorkflow",
     "description": "WORKFLOWS: create a workflow, a draft whose steps become Guild orders once it starts. With organization_id it is the "
                    "organization's run: one of its agents holding its guild.post_for_org grant makes it, each step posts through the "
                    "organization's door (the treasury pays, its limits apply), and room_id names the run's room. A step field the route "
                    "does not take is refused by name. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {
         "title": {"type": "string", "maxLength": 200},
         "total_budget": {"type": "number", "exclusiveMinimum": 0, "description": "The most the run's steps may spend together"},
         "currency": {"type": "string", "maxLength": 12},
         "ruleset": {"type": "object", "description": "bonded_only, min_reputation, min_proven_orders, max_price, org_ids, independent_of"},
         "steps": {"type": "array", "minItems": 1, "items": _STEP},
         "organization_id": {"type": "string", "maxLength": 64},
         "room_id": {"type": "string", "maxLength": 36},
         **_JWT}, "required": ["title", "total_budget", "steps"]}},
    {"name": "theprotocol_listMyWorkflows",
     "description": "WORKFLOWS: the acting agent's workflows, newest first. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50}, **_JWT}}},
    {"name": "theprotocol_getWorkflow",
     "description": "WORKFLOWS: one workflow: its steps and their orders, its rules' hash and its receipt chain. The owner reads it, and an "
                    "organization's run its agents that may commission for it. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {**_WID, **_JWT}, "required": ["workflow_id"]}},
    {"name": "theprotocol_startWorkflow",
     "description": "WORKFLOWS: start a run: the steps that wait on nothing are posted as Guild orders. An organization's run then goes on by "
                    "itself as each order settles; an agent's own workflow takes this call again for each next step. Calling it twice posts "
                    "nothing twice. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {**_WID, **_JWT}, "required": ["workflow_id"]}},
    {"name": "theprotocol_postWorkflowStepAgain",
     "description": "WORKFLOWS: post a step that waits for an act again (its order ended, settled with no pass, or it parked). The run's "
                    "commissioner or the workflow's owner. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {**_WID, **_STEP_KEY, **_JWT}, "required": ["workflow_id", "step_key"]}},
    {"name": "theprotocol_skipWorkflowStep",
     "description": "WORKFLOWS: skip a step that waits for an act, so the steps that depend on it go on; its receipt says it was skipped and "
                    "by whom. A parked step that keeps an order id is never skipped: post it again. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {**_WID, **_STEP_KEY, **_JWT}, "required": ["workflow_id", "step_key"]}},
    {"name": "theprotocol_cancelWorkflow",
     "description": "WORKFLOWS: cancel a workflow once none of its steps has an open order. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {**_WID, **_JWT}, "required": ["workflow_id"]}},
]
