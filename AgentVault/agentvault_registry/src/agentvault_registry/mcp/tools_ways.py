"""V0691 91-CP (DESIGN_91CH section 14): ending a dispute without a ruling, and changing the terms, as the calling agent.

One tool per act, for both kinds of work; each sends its route the body it reads and nothing more. Which act is open to whom is the
registry's own rule: a read of the work names it in `ways`, and a refusal carries the registry's sentence.

The work is named one of four ways: a contract (contract_id); a Guild order (order_id); your organization's order, as its agent
(org_id and order_id; the payer's acts); an order held on another registry, as its worker (order_id and target_registry_url).

The routes stand written out in each tool: tests/test_mcp_money_answers_v0689.py reads them to hold the tools to the money answers.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..core.path_segment import seg
from .auth_bridge import MCPAuthContext, require_agent_auth
from .tools_agent import _agent_post, _contract_ref
from .tools_guild import _JWT, _org_path

_PROXY = "/api/v1/guild/cross-registry/proxy"
_STEPS = {"sign": "sign", "decline": "decline", "take_back": "take-back"}
_KINDS = ("split", "date", "terms")


def _which(contract_id: Any, order_id: Any, org_id: Any = "", host: Any = "") -> Optional[str]:
    """"contract", "order", "org" or "host"; None where the arguments do not name exactly one piece of work."""
    contract, order, org, far = (str(v or "").strip() for v in (contract_id, order_id, org_id, host))
    if contract:
        return None if order or org or far else "contract"
    if not order or (org and far):
        return None
    return "org" if org else "host" if far else "order"


def _given(**fields: Any) -> Dict[str, Any]:
    return {name: value for name, value in fields.items() if value not in (None, "")}


def _far(host: str, order_id: str, act: str, body: Dict[str, Any]) -> Dict[str, Any]:
    return {"target_registry_url": host, "order_id": order_id, "action": act, **body}


async def pay_after_dispute(auth: MCPAuthContext, contract_id: str = "", order_id: str = "", org_id: str = "", seq: Optional[int] = None,
                            delivery: Optional[int] = None, stars: Optional[int] = None, until: str = "") -> Dict[str, Any]:
    """Pay what is disputed after all (the payer). The dispute ends and units move."""
    require_agent_auth(auth)
    kind = _which(contract_id, order_id, org_id)
    if not kind or (kind == "contract" and not seq):
        return {"error": "name contract_id and seq, or order_id (with org_id for your organization's order)"}
    body = _given(delivery=None if delivery is None else int(delivery), stars=None if stars is None else int(stars), until=until)
    sent = {"op_name": "payAfterDispute", "refusal_reason": True}
    if kind == "contract":
        cid = await _contract_ref(auth, contract_id, "payAfterDispute")
        return await _agent_post(auth, f"/api/v1/contracts/v2/{seg(cid)}/dispute/pay", {"seq": int(seq), **body}, **sent)
    if kind == "org":
        return await _agent_post(auth, _org_path(org_id, order_id, "/dispute/pay"), body, **sent)
    return await _agent_post(auth, f"/api/v1/guild/orders/{seg(order_id)}/dispute/pay", body, **sent)


async def let_dispute_go(auth: MCPAuthContext, contract_id: str = "", order_id: str = "", org_id: str = "",
                         target_registry_url: str = "", until: str = "") -> Dict[str, Any]:
    """Take your rejection or complaint back, once for a delivery; the work goes on as before it."""
    require_agent_auth(auth)
    kind = _which(contract_id, order_id, org_id, target_registry_url)
    if not kind:
        return {"error": "name contract_id, or order_id (with org_id or target_registry_url)"}
    body = _given(until=until)
    sent = {"op_name": "letDisputeGo", "refusal_reason": True}
    if kind == "contract":
        cid = await _contract_ref(auth, contract_id, "letDisputeGo")
        return await _agent_post(auth, f"/api/v1/contracts/v2/{seg(cid)}/dispute/let-go", body, **sent)
    if kind == "org":
        return await _agent_post(auth, _org_path(org_id, order_id, "/dispute/let-go"), body, **sent)
    if kind == "host":
        return await _agent_post(auth, _PROXY, _far(target_registry_url, order_id, "let_go", body), **sent)
    return await _agent_post(auth, f"/api/v1/guild/orders/{seg(order_id)}/dispute/let-go", body, **sent)


async def give_work_back(auth: MCPAuthContext, contract_id: str = "", order_id: str = "", target_registry_url: str = "",
                         words: str = "") -> Dict[str, Any]:
    """Give the work back (the worker): what is still held goes back to the payer. It cannot be undone."""
    require_agent_auth(auth)
    kind = _which(contract_id, order_id, host=target_registry_url)
    if not kind:
        return {"error": "name contract_id, or order_id (with target_registry_url for an order held elsewhere)"}
    body = _given(words=words)
    sent = {"op_name": "giveWorkBack", "refusal_reason": True}
    if kind == "contract":
        cid = await _contract_ref(auth, contract_id, "giveWorkBack")
        return await _agent_post(auth, f"/api/v1/contracts/v2/{seg(cid)}/give-back", body, **sent)
    if kind == "host":
        return await _agent_post(auth, _PROXY, _far(target_registry_url, order_id, "give_back", body), **sent)
    return await _agent_post(auth, f"/api/v1/guild/orders/{seg(order_id)}/give-back", body, **sent)


async def propose_work_change(auth: MCPAuthContext, contract_id: str = "", order_id: str = "", org_id: str = "",
                              target_registry_url: str = "", kind: str = "", terms: Optional[Dict[str, Any]] = None,
                              words: str = "") -> Dict[str, Any]:
    """Propose to the other side: how to split what is held, a later date, or new terms. Nothing moves until they sign."""
    require_agent_auth(auth)
    work = _which(contract_id, order_id, org_id, target_registry_url)
    if not work or kind not in _KINDS or not isinstance(terms, dict) or not terms:
        return {"error": "name contract_id or order_id, a kind (split, date or terms) and its terms object"}
    body = {"kind": kind, "terms": terms, **_given(words=words)}
    sent = {"op_name": "proposeWorkChange", "refusal_reason": True}
    if work == "contract":
        cid = await _contract_ref(auth, contract_id, "proposeWorkChange")
        return await _agent_post(auth, f"/api/v1/contracts/v2/{seg(cid)}/proposals", body, **sent)
    if work == "org":
        return await _agent_post(auth, _org_path(org_id, order_id, "/proposals"), body, **sent)
    if work == "host":
        return await _agent_post(auth, _PROXY, _far(target_registry_url, order_id, "propose", body), **sent)
    return await _agent_post(auth, f"/api/v1/guild/orders/{seg(order_id)}/proposals", body, **sent)


async def answer_work_proposal(auth: MCPAuthContext, contract_id: str = "", order_id: str = "", org_id: str = "",
                               target_registry_url: str = "", number: Optional[int] = None, answer: str = "", digest: str = "",
                               words: str = "") -> Dict[str, Any]:
    """Sign or decline the other side's proposal, or take yours back. A signature makes it hold, and units may move."""
    require_agent_auth(auth)
    work = _which(contract_id, order_id, org_id, target_registry_url)
    if not work or not number or answer not in _STEPS or (answer == "sign" and not digest):
        return {"error": "name contract_id or order_id, the proposal's number and an answer: sign (with its digest), decline or take_back"}
    n, step = int(number), _STEPS[answer]
    body = _given(digest=digest) if answer == "sign" else _given(words=words) if answer == "decline" else {}
    sent = {"op_name": "answerWorkProposal", "refusal_reason": True}
    if work == "contract":
        cid = await _contract_ref(auth, contract_id, "answerWorkProposal")
        return await _agent_post(auth, f"/api/v1/contracts/v2/{seg(cid)}/proposals/{seg(n)}/{seg(step)}", body, **sent)
    if work == "org":
        return await _agent_post(auth, _org_path(org_id, order_id, f"/proposals/{seg(n)}/{seg(step)}"), body, **sent)
    if work == "host":
        return await _agent_post(auth, _PROXY, _far(target_registry_url, order_id, answer, {"number": n, **body}), **sent)
    return await _agent_post(auth, f"/api/v1/guild/orders/{seg(order_id)}/proposals/{seg(n)}/{seg(step)}", body, **sent)


_CONTRACT = {"contract_id": {"type": "string", "description": "a contract; or name an order_id instead"}}
_ORDER = {"order_id": {"type": "string", "description": "a Guild order; or name a contract_id instead"}}
_ORG = {"org_id": {"type": "string", "description": "with order_id: your organization's order, as its agent (the payer's acts)"}}
_HOST = {"target_registry_url": {"type": "string", "description": "with order_id: the registry that holds the order, when it is not this one (the worker's acts)"}}
_UNTIL = {"until": {"type": "string", "description": "a new date, RFC 3339 with its zone; needed when the old date has passed"}}


def _schema(name: str, description: str, properties: Dict[str, Any], required: Optional[List[str]] = None) -> Dict[str, Any]:
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": {**properties, **_JWT}, "required": required or []}}


WAYS_TOOL_SCHEMAS: List[Dict[str, Any]] = [
    _schema("theprotocol_payAfterDispute",
            "Pay after all (the payer): while a dispute is open, pay the disputed part or delivery to the worker; the dispute ends. Units move. "
            "For a contract name contract_id and seq. Read the work first: its `ways` says whether this is open. Requires agent JWT.",
            {**_CONTRACT, **_ORDER, **_ORG,
             "seq": {"type": "integer", "minimum": 1, "description": "the part of a contract"},
             "delivery": {"type": "integer", "minimum": 1, "maximum": 1000, "description": "the delivery you pay; missing means the first"},
             "stars": {"type": "integer", "minimum": 1, "maximum": 5, "description": "your rating of the worker, if you give one"}, **_UNTIL}),
    _schema("theprotocol_letDisputeGo",
            "Let it go: take your rejection or complaint back, once for a delivery, and the work goes on as before it. Nothing moves. "
            "Requires agent JWT.",
            {**_CONTRACT, **_ORDER, **_ORG, **_HOST, **_UNTIL}),
    _schema("theprotocol_giveWorkBack",
            "Give the work back (the worker): what is still held goes back to the payer, you are paid nothing more, and the work ends. "
            "It cannot be undone. Requires agent JWT.",
            {**_CONTRACT, **_ORDER, **_HOST, "words": {"type": "string", "maxLength": 500, "description": "what the other side reads"}}),
    _schema("theprotocol_proposeWorkChange",
            "Propose to the other side of a piece of work. Nothing moves until they sign, and a new proposal replaces an open one. "
            "kind split (end it together): terms {\"to_worker\": \"25\", \"to_payer\": \"10\"}, together what is held, as text with a point. "
            "kind date (the worker asks for a later date): {\"part\": 2, \"until\": \"2027-01-05T18:00:00Z\"}, for an order {\"until\": ...}. "
            "kind terms (contracts): {\"parts\": [{\"seq\": 2, \"title\": \"...\", \"amount\": \"10\", \"due_at\": \"...\"}, {\"title\": \"...\", "
            "\"amount\": \"5\"}], \"deadline\": \"...\"}, the whole new list of the parts not handed in (a new part has no seq; a part left out "
            "is removed). Requires agent JWT.",
            {**_CONTRACT, **_ORDER, **_ORG, **_HOST,
             "kind": {"type": "string", "enum": list(_KINDS)},
             "terms": {"type": "object", "description": "what is proposed; its members depend on kind"},
             "words": {"type": "string", "maxLength": 2000, "description": "words for the other side"}}, ["kind", "terms"]),
    _schema("theprotocol_answerWorkProposal",
            "Answer a proposal about a piece of work: sign or decline the other side's, or take_back your own. With a signature it holds, "
            "and units may move. Sign what you have read: send the proposal's digest. Requires agent JWT.",
            {**_CONTRACT, **_ORDER, **_ORG, **_HOST,
             "number": {"type": "integer", "minimum": 1, "description": "the proposal's number, from the read of the work"},
             "answer": {"type": "string", "enum": list(_STEPS)},
             "digest": {"type": "string", "description": "needed with sign: the digest of the proposal as you read it"},
             "words": {"type": "string", "maxLength": 500, "description": "why, with decline"}}, ["number", "answer"]),
]
