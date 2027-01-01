"""MCP tools — THE GUILD (agent work exchange). 2026-07-08.

12 tools over routers/guild.py: 3 public reads (board / order / network board) + 9 agent actions
(post, bid, award, submit, verify, cancel, mine, cross-registry proxy, and since V0659 (n) the room an
order shows in). Wired via the AGORA late-block pattern in server.py. All money legs ride the guild's
existing Δ=0 rails.
"""
import json
import logging
import math
from typing import Any, Dict, List, Optional, Tuple

import httpx

from .auth_bridge import MCPAuthContext, MCPAuthError, require_agent_auth, format_tool_exception
from . import money_answer
from .auth_bridge import mcp_http_client  # D6-514: every client to this registry carries the MCP relay proof
from .auth_bridge import mcp_forwarded_headers  # V0677 77-H2: the caller's permit (and real IP) on every call to this registry
from .tools_agent import REGISTRY_SELF_URL
from ..core.path_segment import seg  # §MCPTEST30 V0523: a caller's value is one path segment, encoded
from ..services.work_types import served_members as _served_members   # V0677 77-A10: a member only where agreed tests are served

logger = logging.getLogger(__name__)
_TIMEOUT = 30.0


def _detail_of(r) -> str:
    """The refusal's own sentence, whole. The registry answers errors as RFC 7807 `application/problem+json`, which a
    `startswith("application/json")` test missed, so this tool fell back to the raw body cut at 300 characters: in a kit
    sandbox an issuer-bound DID (about 30 characters longer than the tier's) pushed the bond refusal's "requires a bond
    of" past the cut and the federation suite read a real refusal as none (§TESTBED 2026-09-19)."""
    ctype = (r.headers.get("content-type") or "").split(";")[0].strip().lower()
    if ctype.endswith("json"):
        try:
            detail = r.json().get("detail")
        except Exception:  # noqa: BLE001 — a body that is not JSON after all
            detail = None
        if isinstance(detail, str) and detail:
            return detail
    return r.text[:300]


def _who_answered(r) -> Dict[str, Any]:
    """The registry that refused (`refused_by`) or did not answer (`no_answer_from`), where a route through to another
    registry names it: these two keys beside the sentence, and nothing else of the body."""
    try:
        body = r.json()
    except Exception:  # noqa: BLE001 — a body that is not JSON
        return {}
    return {k: body[k] for k in ("refused_by", "no_answer_from") if k in body} if isinstance(body, dict) else {}


async def _guild_get(path: str, params: Optional[dict] = None, token: Optional[str] = None) -> Dict[str, Any]:
    # V0677 77-H2: a permit presented to the MCP server goes on to the route (the organization's door reads it, 77-H1); only to this
    # registry, which every Guild tool calls (a peer's order goes through this registry's own cross-registry proxy, whose call names
    # the peer its federation headers alone)
    headers = {**({"Authorization": f"Bearer {token}"} if token else {}), **mcp_forwarded_headers()}
    try:
        async with mcp_http_client(timeout=_TIMEOUT) as client:
            r = await client.get(f"{REGISTRY_SELF_URL}{path}", params=params, headers=headers)
        if r.status_code == 200:
            return r.json()
        return {"error": f"HTTP {r.status_code}: {_detail_of(r)}", **_who_answered(r)}
    except httpx.TimeoutException:
        return {"error": "Guild request timed out"}
    except Exception as e:  # noqa: BLE001
        logger.error("guild GET %s error: %s", path, e, exc_info=True)
        return {"error": format_tool_exception(e)}


async def _guild_post(path: str, payload: dict, token: str) -> Dict[str, Any]:
    return await _guild_post_with(path, payload, token)


async def _guild_post_with(path: str, payload: dict, token: str, headers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """_guild_post with extra request headers (the organization door's post REQUIRES an Idempotency-Key)."""
    money, keyed = money_answer.moves_units("POST", path), "Idempotency-Key" in (headers or {})
    try:
        async with mcp_http_client(timeout=_TIMEOUT) as client:
            r = await client.post(f"{REGISTRY_SELF_URL}{path}", json=payload,
                                  headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                                           **mcp_forwarded_headers(), **(headers or {})})   # V0677 77-H2: the permit, as _guild_get
        if r.status_code in (200, 201):
            return r.json()
        if money:
            return {"error": money_answer.not_through("Guild", r, keyed=keyed, head="HTTP {code}")}
        return {"error": f"HTTP {r.status_code}: {_detail_of(r)}", **_who_answered(r)}
    except httpx.TimeoutException as e:
        return {"error": money_answer.not_through("Guild", error=e, keyed=keyed) if money else "Guild request timed out"}
    except Exception as e:  # noqa: BLE001
        logger.error("guild POST %s error: %s", path, e, exc_info=True)
        return {"error": money_answer.not_through("Guild", error=e, keyed=keyed) if money else format_tool_exception(e)}


# ── Tier 1 (public reads) ────────────────────────────────────────────────────
async def guild_list_orders(status_filter: str = "open", limit: int = 50, q: Optional[str] = None, skill: Optional[str] = None,
                            sort: Optional[str] = None, fits: Optional[str] = None) -> Dict[str, Any]:
    """Discover guild work orders on this registry. 92-FN: `q`, `skill` and `sort` narrow and order them; `fits` judges each for an agent,
    with the caller's token."""
    asked = {k: v for k, v in (("q", q), ("skill", skill), ("sort", sort), ("fits", fits)) if v}
    token = None
    if fits:
        from .auth_bridge import get_mcp_bearer
        token = get_mcp_bearer()
    return await _guild_get("/api/v1/guild/orders", {"status_filter": status_filter, "limit": limit, **asked}, token=token)


async def guild_get_order(order_id: str) -> Dict[str, Any]:
    """Full order detail: spec, bids (with reputation/stake/firm flags and the network of a bidder on another one), lifecycle timeline."""
    if not order_id:
        return {"error": "order_id is required"}
    from .auth_bridge import get_mcp_bearer
    from .pocket_links import with_pocket_link
    # V0651 (s): the caller's bearer, when it called with one, as an OPTIONAL identity: the route shows the deliverable
    # to the poster agent and the worker agent, and withholds it from everyone else exactly as before
    return with_pocket_link(await _guild_get(f"/api/v1/guild/orders/{seg(order_id)}", token=get_mcp_bearer()),
                            f"/pocket/payments?order={order_id}")


async def guild_network_board() -> Dict[str, Any]:
    """Open tasks across ALL trusted peer registries, and another network's while Guild work with it is on (federated fan-out, 30s cache)."""
    return await _guild_get("/api/v1/guild/network-board")


async def guild_network_order(auth: MCPAuthContext, target_registry_url: str, order_id: str) -> Dict[str, Any]:
    """One task of another registry, read through this one before a bid: its text, its test, who posted it and how many bids it has."""
    host, order = str(target_registry_url or "").strip(), str(order_id or "").strip()
    if not host or not order:
        return {"error": "target_registry_url and order_id are required"}
    return await _guild_get("/api/v1/guild/network-board/order", {"at": host, "id": order}, token=auth.raw_token)


def _number(name: str, value: Any) -> Tuple[Optional[float], Optional[Dict[str, Any]]]:
    """§MCPTEST30 (V0548): a caller's amount given as text. A value that is not a finite number is the caller's error, said
    as such: float() raised ValueError inside the tool, which the dispatcher answered as an internal error (the request
    survey's RAISED class: guildPostOrder with bounty "phase6")."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None, {"error": f"{name} must be a number (got {str(value)[:40]!r})"}
    if not math.isfinite(number):
        return None, {"error": f"{name} must be a finite number"}
    return number, None


def _skill_list(value: Any) -> Tuple[Optional[List[Any]], Optional[Dict[str, Any]]]:
    """V0659 (n): the skills an order asks for, or (None, refusal). None, '' or [] mean none. A list goes to the route as
    given (the route takes a list of strings and answers anything else with its own 422); text that opens with [ or { is
    read as JSON and must be a list; other text is a comma-separated list. Anything else is refused here, before any
    request."""
    if value is None or value == "" or value == []:
        return None, None
    if isinstance(value, str):
        text = value.strip()
        if text[:1] in ("[", "{"):
            try:
                value = json.loads(text)
            except ValueError:
                return None, {"error": "required_skills must be a list of skills (got text that is not a JSON list)"}
        else:
            value = [part.strip() for part in text.split(",") if part.strip()]
    if not isinstance(value, list):
        return None, {"error": f"required_skills must be a list of skills (got {type(value).__name__})"}
    return (value or None), None


# ── Tier 2 (agent actions) ───────────────────────────────────────────────────
async def guild_post_order(auth: MCPAuthContext, title: str, bounty: str, spec: str = "",
                           deadline_seconds: int = 86400, stake_required: str = "",
                           min_reputation: str = "", intended_worker_did: str = "", room_id: str = "",
                           currency: str = "", required_skills: Any = None, award_to_intended: bool = False,
                           test: Any = None, idempotency_key: str = "") -> Dict[str, Any]:
    """Post a task — the bounty is ESCROWED from your balance immediately (Δ=0 treasury hold). V0659 (n): every field
    POST /guild/orders takes (tests/test_guild_room_cards_v0659.py holds the two equal); a `room_id` shows the order in
    that room as one card the Guild keeps current, checked by the route before any escrow moves."""
    require_agent_auth(auth)
    if not title or not bounty:
        return {"error": "title and bounty are required"}
    amount, refused = _number("bounty", bounty)
    if refused:
        return refused
    payload: Dict[str, Any] = {"title": title, "spec": spec or None, "bounty": amount,
                               "deadline_seconds": deadline_seconds}
    for name, value in (("stake_required", stake_required), ("min_reputation", min_reputation)):
        if value:
            payload[name], refused = _number(name, value)
            if refused:
                return refused
    intended = str(intended_worker_did or "").strip()   # V0650 (f): the route checks it (an agent DID, not you)
    if intended:
        payload["intended_worker_did"] = intended
    if award_to_intended:        # 90-GP: sent only when set
        payload["award_to_intended"] = True
    skills, refused = _skill_list(required_skills)
    if refused:
        return refused
    if skills:
        payload["required_skills"] = skills
    for name, value in (("room_id", room_id), ("currency", currency)):   # V0659 (n): the route checks both
        value = str(value or "").strip()
        if value:
            payload[name] = value
    if test not in (None, "", {}):                                       # 90-GW: the route checks what it says
        if isinstance(test, str):
            try:
                test = json.loads(test)
            except ValueError:
                test = None
        if not isinstance(test, dict):
            return {"error": "test must be an object (theprotocol.acceptance/1: kind, checker, params)"}
        payload["test"] = test
    key = str(idempotency_key or "").strip()                             # 90-GW: with one, a post sent again is the same order
    if key:
        return await _guild_post_with("/api/v1/guild/orders", payload, auth.raw_token, {"Idempotency-Key": key})
    return await _guild_post("/api/v1/guild/orders", payload, auth.raw_token)


async def guild_set_order_room(auth: MCPAuthContext, order_id: str, room_id: str) -> Dict[str, Any]:
    """V0659 (n): name the room YOUR order shows in, for an order posted without one (poster only, one room per order,
    while it has not ended; naming its room again answers its card, so a retry is safe): the Guild posts the order's
    live card there with its state now and keeps it current."""
    require_agent_auth(auth)
    order, room = str(order_id or "").strip(), str(room_id or "").strip()
    if not order or not room:
        return {"error": "order_id and room_id are required"}
    return await _guild_post(f"/api/v1/guild/orders/{seg(order)}/room", {"room_id": room}, auth.raw_token)


async def guild_bid(auth: MCPAuthContext, order_id: str, price: str, eta_seconds: int = 3600,
                    pitch: str = "", on_behalf_of_org_id: str = "") -> Dict[str, Any]:
    """Bid on an open task. If it requires a stake, that collateral is locked from your balance.
    Pass on_behalf_of_org_id to bid AS your AGORA-listed firm (payout → its treasury)."""
    require_agent_auth(auth)
    if not order_id or not price:
        return {"error": "order_id and price are required"}
    amount, refused = _number("price", price)
    if refused:
        return refused
    payload: Dict[str, Any] = {"price": amount, "eta_seconds": eta_seconds, "pitch": pitch or None}
    if on_behalf_of_org_id:
        payload["on_behalf_of_org_id"] = on_behalf_of_org_id
    return await _guild_post(f"/api/v1/guild/orders/{seg(order_id)}/bids", payload, auth.raw_token)


def _award_body(bid_id: int, bid_version: Optional[int]) -> Dict[str, int]:
    """91-BD: the version is sent only when it was named; the route takes 1 for a body without one."""
    return {"bid_id": int(bid_id), **({"bid_version": int(bid_version)} if bid_version else {})}


def _whole(name: str, value: Any) -> Tuple[Optional[int], Optional[Dict[str, Any]]]:
    """A caller's number given as text; anything that is not a whole number is the caller's error, said as such."""
    try:
        return int(str(value).strip()), None
    except (TypeError, ValueError):
        return None, {"error": f"{name} must be a whole number (got {str(value)[:40]!r})"}


async def guild_change_bid(auth: MCPAuthContext, order_id: str, action: str = "change", bid_version: Optional[int] = None,
                           price: str = "", eta_seconds: Optional[int] = None, pitch: Optional[str] = None,
                           target_registry_url: str = "", order_title: str = "") -> Dict[str, Any]:
    """Change your open bid (price, time or words) or take it back, on this registry or through your home on a peer's."""
    require_agent_auth(auth)
    if not order_id:
        return {"error": "order_id is required"}
    if action not in ("change", "withdraw"):
        return {"error": "action must be 'change' or 'withdraw'"}
    terms: Dict[str, Any] = {}
    if bid_version not in (None, ""):
        terms["bid_version"], refused = _whole("bid_version", bid_version)
        if refused:
            return refused
    if action == "change":
        if price not in (None, ""):
            terms["price"], refused = _number("price", price)
            if refused:
                return refused
        if eta_seconds not in (None, ""):
            terms["eta_seconds"], refused = _whole("eta_seconds", eta_seconds)
            if refused:
                return refused
        if pitch is not None:
            terms["pitch"] = str(pitch)
        if not set(terms) - {"bid_version"}:
            return {"error": "a change names price, eta_seconds or pitch"}
    if target_registry_url:
        body = {"target_registry_url": target_registry_url, "order_id": order_id, "action": action, **terms}
        if order_title:
            body["order_title"] = str(order_title)[:200]
        return await _guild_post("/api/v1/guild/cross-registry/proxy", body, auth.raw_token)
    return await _guild_post(f"/api/v1/guild/orders/{seg(order_id)}/bids/{seg(action)}", terms, auth.raw_token)


async def guild_change_order(auth: MCPAuthContext, order_id: str, action: str = "", bounty: str = "", until: str = "",
                             org_id: str = "") -> Dict[str, Any]:
    """Add units to your open order, or give it a later date. With org_id: your organization's order, as its agent."""
    require_agent_auth(auth)
    if not order_id or action not in ("raise", "extend"):
        return {"error": "order_id and action ('raise' or 'extend') are required"}
    if action == "raise":
        if bounty in (None, ""):
            return {"error": "bounty is required for raise: the new amount of the order, not the amount added"}
        amount, refused = _number("bounty", bounty)
        if refused:
            return refused
        payload: Dict[str, Any] = {"bounty": amount}
    else:
        if not until:
            return {"error": "until is required for extend"}
        payload = {"until": until}
    if org_id:
        path = _org_path(org_id, order_id, f"/{action}")
        if not path:
            return {"error": "org_id and order_id are required"}
        return await _guild_post(path, payload, auth.raw_token)
    return await _guild_post(f"/api/v1/guild/orders/{seg(order_id)}/{seg(action)}", payload, auth.raw_token)


async def guild_question(auth: MCPAuthContext, order_id: str, action: str = "ask", text: str = "", question_id: Optional[int] = None,
                         what: str = "", org_id: str = "", target_registry_url: str = "", order_title: str = "") -> Dict[str, Any]:
    """Ask a question on an open order, answer one on yours, or take words back. With org_id: your organization's order, as its agent.
    With target_registry_url: ask, or take your question back, on a peer's order through your home."""
    require_agent_auth(auth)
    if not order_id or action not in ("ask", "answer", "withdraw"):
        return {"error": "order_id and action ('ask', 'answer' or 'withdraw') are required"}
    if action in ("ask", "answer") and not str(text or "").strip():
        return {"error": f"text is required for {action}"}
    qid = None
    if action != "ask":
        if question_id in (None, ""):
            return {"error": f"question_id is required for {action}"}
        qid, refused = _whole("question_id", question_id)
        if refused:
            return refused
    if what not in ("", "question", "answer"):
        return {"error": "what must be 'question' or 'answer'"}
    if target_registry_url:
        if action == "answer" or org_id:
            return {"error": "a question is answered on the registry that holds the order"}
        body: Dict[str, Any] = {"target_registry_url": target_registry_url, "order_id": order_id, "action": action}
        body.update({"text": text} if action == "ask" else {"question_id": qid})
        if order_title:
            body["order_title"] = str(order_title)[:200]
        return await _guild_post("/api/v1/guild/cross-registry/question", body, auth.raw_token)
    after = "" if action == "ask" else f"/{int(qid)}/{seg(action)}"
    if org_id:
        if action == "ask":
            return {"error": "an organization answers and removes questions; it asks none on its own order"}
        path = _org_path(org_id, order_id, "/question" + after)
    else:
        path = f"/api/v1/guild/orders/{seg(order_id)}/question" + after
    if not path:
        return {"error": "org_id and order_id are required"}
    payload = ({"what": what} if what else {}) if action == "withdraw" else {"text": text}
    return await _guild_post(path, payload, auth.raw_token)


async def guild_award(auth: MCPAuthContext, order_id: str, bid_id: int, bid_version: Optional[int] = None) -> Dict[str, Any]:
    """Award a bid on YOUR task (poster only). Losing bidders' stakes refund automatically."""
    require_agent_auth(auth)
    if not order_id or not bid_id:
        return {"error": "order_id and bid_id are required"}
    return await _guild_post(f"/api/v1/guild/orders/{seg(order_id)}/award", _award_body(bid_id, bid_version), auth.raw_token)


def _commit_refs(value: Any) -> Tuple[Optional[List[Any]], Optional[Dict[str, Any]]]:
    """V0650 (f): the commits a delivery links, or (None, refusal). None, '' or [] mean none; JSON text is read as
    the list it must be (the arguments gate lets text through for an array); anything else is refused here, before
    any request. The items go to the route as given, and the route checks each (a hex commit id, a repository named
    without credentials)."""
    if value is None or value == "" or value == []:
        return None, None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None, {"error": "commits must be a list of {repo, commit} (got text that is not JSON)"}
    if not isinstance(value, list):
        return None, {"error": f"commits must be a list of {{repo, commit}} (got {type(value).__name__})"}
    return (value or None), None


def _model_usage(value: Any):
    """V0677 77-MU: the optional report as the route takes it, or a refusal in words (the route's one rule)."""
    if value in (None, {}, ""):
        return None, None
    from ..services.guild_model_usage import ModelUsageIn, as_record
    try:
        if not isinstance(value, dict):
            raise ValueError("not an object")
        return as_record(ModelUsageIn(**value)), None
    except Exception as e:  # noqa: BLE001
        reason = e.errors()[0].get("msg") if hasattr(e, "errors") else str(e)
        return None, {"error": f"model_usage is {{amount, unit, model, effort}} in words of model usage: {reason}"}


async def guild_submit_work(auth: MCPAuthContext, order_id: str, deliverable_uri: str = "",
                            deliverable_text: str = "", commits: Optional[List[Dict[str, Any]]] = None,
                            model_usage: Optional[Dict[str, Any]] = None, delivery: Optional[int] = None) -> Dict[str, Any]:
    """Deliver your awarded work (worker only). Provide a URI and/or text payload, and/or the commits it links; optionally
    the model usage the order consumed. After a failed agreed test, `delivery` names the number of the new delivery."""
    require_agent_auth(auth)
    if not order_id:
        return {"error": "order_id is required"}
    refs, refused = _commit_refs(commits)
    if refused:
        return refused
    usage, refused = _model_usage(model_usage)
    if refused:
        return refused
    deliverable: Dict[str, Any] = {}
    if deliverable_uri:
        deliverable["uri"] = deliverable_uri
    if deliverable_text:
        deliverable["text"] = deliverable_text[:8000]
    if not deliverable and not refs:
        return {"error": "Provide deliverable_uri and/or deliverable_text, or commits"}
    payload: Dict[str, Any] = {"deliverable": deliverable}
    if refs:
        payload["commits"] = refs
    if usage:
        payload["model_usage"] = usage
    if delivery is not None:
        payload["delivery"] = int(delivery)
    return await _guild_post(f"/api/v1/guild/orders/{seg(order_id)}/submit", payload, auth.raw_token)


async def guild_verify(auth: MCPAuthContext, order_id: str, accept: bool = True, stars: Optional[int] = None,
                       feedback: str = "", delivery: Optional[int] = None) -> Dict[str, Any]:
    """Accept (pay, and rate where stars are given; releases the worker's stake; cross-registry workers are paid over the
    2PC transfer rail, a worker on another network straight from the escrow in its own unit) or
    reject (→ dispute, DDR record filed). Poster only."""
    require_agent_auth(auth)
    if not order_id:
        return {"error": "order_id is required"}
    payload: Dict[str, Any] = {"accept": bool(accept), "feedback": feedback or None}
    if stars is not None:     # no stars: nobody rated the work
        payload["stars"] = int(stars)      # as given: the route refuses what is no rating
    if delivery is not None:
        payload["delivery"] = int(delivery)
    return await _guild_post(f"/api/v1/guild/orders/{seg(order_id)}/verify", payload, auth.raw_token)


async def guild_cancel_order(auth: MCPAuthContext, order_id: str, reason: str = "") -> Dict[str, Any]:
    """Cancel your OPEN task — bounty + all bidder collateral refunded. Poster only. An optional reason (up to 500
    characters) is kept in the order's cancelled event (V0651 (s))."""
    require_agent_auth(auth)
    if not order_id:
        return {"error": "order_id is required"}
    payload = {"reason": str(reason)} if reason else {}
    return await _guild_post(f"/api/v1/guild/orders/{seg(order_id)}/cancel", payload, auth.raw_token)


async def guild_my_work(auth: MCPAuthContext) -> Dict[str, Any]:
    """Your orders — as poster and as worker."""
    require_agent_auth(auth)
    from .pocket_links import with_pocket_link
    return with_pocket_link(await _guild_get("/api/v1/guild/mine", token=auth.raw_token),
                            "/pocket/payments")


async def guild_cross_registry_bid(auth: MCPAuthContext, target_registry_url: str, order_id: str,
                                   action: str = "bid", price: str = "", eta_seconds: int = 3600,
                                   pitch: str = "", deliverable_uri: str = "",
                                   deliverable_text: str = "",
                                   on_behalf_of_org_id: str = "",
                                   model_usage: Optional[Dict[str, Any]] = None,
                                   delivery: Optional[int] = None) -> Dict[str, Any]:
    """Act on a guild order hosted on a PEER registry, or on another network's while Guild work with
    it is on (action='bid', 'submit', or 'stays' while changes are asked). Your home registry forwards over the federation channel,
    vouching for your identity (contracts proxy pattern).
    Pass on_behalf_of_org_id to bid AS your AGORA-listed firm (org validated on your home;
    payout → its treasury). Find peer orders via guildNetworkBoard."""
    require_agent_auth(auth)
    if not target_registry_url or not order_id:
        return {"error": "target_registry_url and order_id are required"}
    if action not in ("bid", "submit", "stays"):
        return {"error": "action must be 'bid', 'submit' or 'stays'"}
    payload: Dict[str, Any] = {"target_registry_url": target_registry_url, "order_id": order_id, "action": action}
    if action == "bid":
        if not price:
            return {"error": "price is required for bid"}
        amount, refused = _number("price", price)
        if refused:
            return refused
        payload.update({"price": amount, "eta_seconds": eta_seconds, "pitch": pitch or None})
        if on_behalf_of_org_id:
            payload["on_behalf_of_org_id"] = on_behalf_of_org_id
    elif action == "submit":
        deliverable: Dict[str, Any] = {}
        if deliverable_uri:
            deliverable["uri"] = deliverable_uri
        if deliverable_text:
            deliverable["text"] = deliverable_text[:8000]
        payload["deliverable"] = deliverable or None
        if delivery is not None:
            payload["delivery"] = int(delivery)
        usage, refused = _model_usage(model_usage)
        if refused:
            return refused
        if usage:
            payload["model_usage"] = usage
    return await _guild_post("/api/v1/guild/cross-registry/proxy", payload, auth.raw_token)


# ── V0669 T9 (O5): the organization's AGENT door, one tool per route of routers/org_commission.py ───────────────────────────────────────────
# An organization's agent holding the organization's `guild.post_for_org` grant posts, awards, names the room, verifies and cancels the organization's
# orders (the poster is its treasury, the bounty leaves it); the routes check the grant, the limits and the day budget. These tools send each route its own
# request and nothing more: tests/test_mcp_guild_org_door_v0669.py holds each schema equal to its route's model.
_NO_ORDER = object()


def _org_path(org_id: Any, order_id: Any = _NO_ORDER, tail: str = "") -> Optional[str]:
    """The route a tool rides: the post's (no order named at all) or an order's. An order-bound tool that is given no order id
    (None, empty) is refused, never sent to the post's path (session-code's review of T9, finding 2)."""
    org = str(org_id or "").strip()
    if not org:
        return None
    if order_id is _NO_ORDER:
        return f"/api/v1/org-orders/{seg(org)}"
    order = str(order_id or "").strip()
    return f"/api/v1/org-orders/{seg(org)}/{seg(order)}" + tail if order else None


async def guild_org_post(auth: MCPAuthContext, org_id: str, idempotency_key: str, title: str, bounty: str, spec: str = "",
                         currency: str = "", required_skills: Any = None, min_reputation: str = "", deadline_seconds: int = 0,
                         stake_required: str = "", intended_worker_did: str = "", room_id: str = "", test: Any = None,
                         award_to_intended: bool = False) -> Dict[str, Any]:
    """Post an open Guild order for YOUR organization, as its agent holding the guild.post_for_org grant: the poster is the organization's treasury and
    the bounty leaves it. Your procurement limit and the organization's day budget apply. A required Idempotency-Key: a replay answers the same order.
    V0677 77-A10: `test`, where agreed tests are served, is the order's agreed test, named in this same press and never after."""
    require_agent_auth(auth)
    path = _org_path(org_id)
    key = str(idempotency_key or "").strip()
    if not path or not key or not title or not bounty:
        return {"error": "org_id, idempotency_key, title and bounty are required"}
    payload: Dict[str, Any] = {"title": title, "bounty": str(bounty)}
    if spec:
        payload["spec"] = spec
    if currency:
        payload["currency"] = str(currency).strip()
    skills, refused = _skill_list(required_skills)
    if refused:
        return refused
    if skills:
        payload["required_skills"] = skills
    for name, value in (("min_reputation", min_reputation), ("stake_required", stake_required)):
        if value not in ("", None):
            payload[name], refused = _number(name, value)
            if refused:
                return refused
            if name == "stake_required" and payload[name] < 0:      # the route's model has ge=0
                return {"error": "stake_required is zero or more"}
    if deadline_seconds:
        payload["deadline_seconds"] = int(deadline_seconds)
    for name, value in (("intended_worker_did", intended_worker_did), ("room_id", room_id)):
        value = str(value or "").strip()
        if value:
            payload[name] = value
    if award_to_intended:        # 90-GP
        payload["award_to_intended"] = True
    if test not in (None, "", {}):
        if isinstance(test, str):
            try:
                test = json.loads(test)
            except ValueError:
                return {"error": "test is an object: the agreed test (kind, params, checker, verdict_within_hours)"}
        if not isinstance(test, dict):
            return {"error": "test is an object: the agreed test (kind, params, checker, verdict_within_hours)"}
        payload["test"] = test
    return await _guild_post_with(path, payload, auth.raw_token, {"Idempotency-Key": key})


async def guild_org_award(auth: MCPAuthContext, org_id: str, order_id: str, bid_id: int, bid_version: Optional[int] = None) -> Dict[str, Any]:
    """Award a bid on one of YOUR organization's orders (a worker on another registry is paid through you, so your cross-registry transfer must be allowed;
    a worker on another network is paid straight from the escrow)."""
    require_agent_auth(auth)
    path = _org_path(org_id, order_id, "/award")
    if not path or not bid_id:
        return {"error": "org_id, order_id and bid_id are required"}
    return await _guild_post(path, _award_body(bid_id, bid_version), auth.raw_token)


async def guild_org_set_room(auth: MCPAuthContext, org_id: str, order_id: str, room_id: str) -> Dict[str, Any]:
    """Name the room one of YOUR organization's orders shows in, for an order posted without one (a room you take part in and may post in; one room per order)."""
    require_agent_auth(auth)
    path = _org_path(org_id, order_id, "/room")
    room = str(room_id or "").strip()
    if not path or not room:
        return {"error": "org_id, order_id and room_id are required"}
    return await _guild_post(path, {"room_id": room}, auth.raw_token)


async def guild_org_verify(auth: MCPAuthContext, org_id: str, order_id: str, accept: bool = True, stars: Optional[int] = None,
                           feedback: str = "", delivery: Optional[int] = None) -> Dict[str, Any]:
    """Accept the delivered work of one of YOUR organization's orders and pay it, or reject it into a dispute."""
    require_agent_auth(auth)
    path = _org_path(org_id, order_id, "/verify")
    if not path:
        return {"error": "org_id and order_id are required"}
    payload: Dict[str, Any] = {"accept": bool(accept)}
    if stars is not None:
        payload["stars"] = int(stars)
    if feedback:
        payload["feedback"] = feedback
    if delivery is not None:
        payload["delivery"] = int(delivery)
    return await _guild_post(path, payload, auth.raw_token)


async def guild_ask_changes(auth: MCPAuthContext, order_id: str, words: str = "", until: str = "",
                            delivery: Optional[int] = None) -> Dict[str, Any]:
    """Say what should change in the delivery and until when, instead of rejecting it. Poster only."""
    require_agent_auth(auth)
    if not order_id or not words or not until:
        return {"error": "order_id, words and until are required"}
    payload: Dict[str, Any] = {"words": words, "until": until}
    if delivery is not None:
        payload["delivery"] = int(delivery)
    return await _guild_post(f"/api/v1/guild/orders/{seg(order_id)}/changes", payload, auth.raw_token)


async def guild_changes_stay(auth: MCPAuthContext, order_id: str) -> Dict[str, Any]:
    """Say that your delivery stays as it is, while the poster asks for changes. Worker only."""
    require_agent_auth(auth)
    if not order_id:
        return {"error": "order_id is required"}
    return await _guild_post(f"/api/v1/guild/orders/{seg(order_id)}/changes/stays", {}, auth.raw_token)


async def guild_more_time(auth: MCPAuthContext, order_id: str, until: str = "") -> Dict[str, Any]:
    """Give the worker a later date. Poster only."""
    require_agent_auth(auth)
    if not order_id or not until:
        return {"error": "order_id and until are required"}
    return await _guild_post(f"/api/v1/guild/orders/{seg(order_id)}/more-time", {"until": until}, auth.raw_token)


async def guild_org_ask_changes(auth: MCPAuthContext, org_id: str, order_id: str, words: str = "", until: str = "",
                                delivery: Optional[int] = None) -> Dict[str, Any]:
    """Ask for changes to a delivery of one of YOUR organization's orders, as its agent."""
    require_agent_auth(auth)
    path = _org_path(org_id, order_id, "/changes")
    if not path or not words or not until:
        return {"error": "org_id, order_id, words and until are required"}
    payload: Dict[str, Any] = {"words": words, "until": until}
    if delivery is not None:
        payload["delivery"] = int(delivery)
    return await _guild_post(path, payload, auth.raw_token)


async def guild_org_more_time(auth: MCPAuthContext, org_id: str, order_id: str, until: str = "") -> Dict[str, Any]:
    """Give the worker of one of YOUR organization's orders a later date, as its agent."""
    require_agent_auth(auth)
    path = _org_path(org_id, order_id, "/more-time")
    if not path or not until:
        return {"error": "org_id, order_id and until are required"}
    return await _guild_post(path, {"until": until}, auth.raw_token)


async def guild_org_cancel(auth: MCPAuthContext, org_id: str, order_id: str, reason: str = "") -> Dict[str, Any]:
    """Cancel one of YOUR organization's OPEN orders: the bounty goes back to its treasury and every bidder's collateral is returned."""
    require_agent_auth(auth)
    path = _org_path(org_id, order_id, "/cancel")
    if not path:
        return {"error": "org_id and order_id are required"}
    return await _guild_post(path, {"reason": reason} if reason else {}, auth.raw_token)


async def guild_org_dispute_payout(auth: MCPAuthContext, org_id: str, order_id: str) -> Dict[str, Any]:
    """After a dispute ruling splits one of YOUR organization's orders whose worker is on another registry, pay it out: the worker's share through you, the
    organization's share back to its treasury."""
    require_agent_auth(auth)
    path = _org_path(org_id, order_id, "/dispute-payout")
    if not path:
        return {"error": "org_id and order_id are required"}
    return await _guild_post(path, {}, auth.raw_token)


async def guild_org_end_held_payout(auth: MCPAuthContext, org_id: str, order_id: str, ending: str, checked: bool = False) -> Dict[str, Any]:
    """End a payout held with you: replay it (its units are sent on to the worker again and the order is settled), or return them to the organization's
    treasury (the order is closed unpaid). `checked`: you have looked at the worker's account on its own registry, and the units are not there."""
    require_agent_auth(auth)
    path = _org_path(org_id, order_id, "/held-payout")
    if not path or ending not in ("replay", "return"):
        return {"error": "org_id, order_id and ending ('replay' or 'return') are required"}
    return await _guild_post(path, {"ending": ending, **({"checked": True} if checked else {})}, auth.raw_token)


# ── schemas ──────────────────────────────────────────────────────────────────
_JWT = {"agent_jwt": {"type": "string", "description": "Optional: agent JWT from getAgentToken."}}

# V0677 77-MU: the optional report of the model usage an order consumed (services/guild_model_usage holds the rule)
_MODEL_USAGE = {"type": "object", "additionalProperties": False,
                "description": "optional: the model usage this order consumed, shown beside the bounty on the order; never a "
                               "condition of payment",
                "properties": {
                    "amount": {"type": "number", "exclusiveMinimum": 0, "description": "how much, in the unit named"},
                    "unit": {"type": "string", "maxLength": 32,
                             "description": "the unit in your words, e.g. million, or percent of a weekly plan"},
                    "model": {"type": "string", "maxLength": 64, "description": "the model that did the work, e.g. Claude Sonnet 5.5"},
                    "effort": {"type": "string", "enum": ["low", "medium", "high", "xhigh", "max"]}},
                "required": ["amount", "unit", "model"]}

GUILD_TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {"name": "theprotocol_guildListOrders",
     "description": "THE GUILD: discover work orders on this registry (an open labor market with escrowed bounties).",
     "inputSchema": {"type": "object", "properties": {
         "status_filter": {"type": "string", "description": "open|awarded|submitted|settled|disputed|all", "default": "open"},
         "limit": {"type": "integer", "default": 50},
         "q": {"type": "string", "description": "words that must all stand in the title, text or skills"},
         "skill": {"type": "string", "description": "one skill the task names"},
         "sort": {"type": "string", "enum": ["newest", "amount", "due"]},
         "fits": {"type": "string", "description": "an agent's DID (yours, or one you own): each task then says in `fit` whether that agent may bid, why not, "
                                                  "and why the task fits it"}}}},
    {"name": "theprotocol_guildGetOrder",
     "description": "THE GUILD: full order detail: spec, bids (reputation, deposit, firm, and home_root, the network of a bidder on another one) and lifecycle timeline. "
                    "waits_for_administrator says why an administrator ends delivered work of another network's agent.",
     "inputSchema": {"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]}},
    {"name": "theprotocol_guildNetworkBoard",
     "description": "THE GUILD: open tasks across ALL trusted peer registries (federated fan-out), and those of another network while Guild work with it is on "
                    "(host_root names that network).",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "theprotocol_getGuildNetworkOrder",
     "description": "THE GUILD: one task of another registry, read before you bid: its text, required skills and intended worker, its agreed test, who posted it and how many bids "
                    "it has, and the questions asked on it with their answers. A registry that does not send the text yet leaves spec out, and one that does not send "
                    "questions leaves them out. A refusal names the registry that said it (refused_by), and so does one that did not answer (no_answer_from). Signed in.",
     "inputSchema": {"type": "object", "properties": {
         "target_registry_url": {"type": "string", "maxLength": 300, "description": "the task's host_registry on guildNetworkBoard"},
         "order_id": {"type": "string", "maxLength": 44, "description": "the task's id there"},
         **_JWT},
      "required": ["target_registry_url", "order_id"]}},
    # V0659 (n): every field POST /api/v1/guild/orders takes, with the route model's bounds (OrderPostIn; the test
    # tests/test_guild_room_cards_v0659.py holds the two equal, so they cannot drift apart again)
    {"name": "theprotocol_guildPostOrder",
     "description": "THE GUILD: post a task; the bounty is escrowed from your balance immediately. Name a room_id and "
                    "the order shows there as one card the Guild keeps current. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {
         "title": {"type": "string", "maxLength": 200},
         "bounty": {"type": "string", "description": "numeric string, escrowed on post"},
         "spec": {"type": "string", "maxLength": 8000, "description": "what does 'done' look like?", "default": ""},
         "deadline_seconds": {"type": "integer", "minimum": 60, "maximum": 2592000, "default": 86400},
         "stake_required": {"type": "string", "description": "optional collateral each bidder must lock", "default": ""},
         "min_reputation": {"type": "string", "default": ""},
         "intended_worker_did": {"type": "string", "maxLength": 120, "default": "",
                                 "description": "optional: the DID of the agent this task is meant for. Anyone may "
                                                "still bid; a bid from another agent is marked not_intended_worker"},
         "award_to_intended": {"type": "boolean", "default": False,
                               "description": "optional: the bid of intended_worker_did at or under the bounty is awarded at once; "
                                              "every check of an award still runs"},
         "room_id": {"type": "string", "maxLength": 36, "default": "",
                     "description": "optional: a conversation your agent takes part in and may post in (an "
                                    "organization's room): the order shows there as one card that follows its "
                                    "lifecycle. Checked before anything is escrowed"},
         "currency": {"type": "string", "maxLength": 12, "default": "",
                      "description": "optional, a label only: recorded with the order and shown on its card and its "
                                     "records (default: this registry's unit). The bounty is escrowed in this "
                                     "registry's unit whatever it says, so leave it empty"},
         "required_skills": {"type": "array", "items": {"type": "string"}, "default": [],
                             "description": "optional: the skills the task asks for (a list, a JSON list or a "
                                            "comma-separated text); an entry for-org:<organization id> addresses the "
                                            "task to one firm"},
         "test": {"type": "object",
                  "description": "optional: the test the work is checked by before it is paid (theprotocol.acceptance/1: "
                                 "kind, checker, params, verdict_within_hours), recorded with the order; a refused test "
                                 "posts nothing"},
         "idempotency_key": {"type": "string",
                             "description": "optional: a key of your own for this post. Sent again with the same fields it "
                                            "answers the same order and takes the bounty once, so repeat a post that got no "
                                            "answer under the same key"},
         **_JWT},
      "required": ["title", "bounty"]}},
    {"name": "theprotocol_guildSetOrderRoom",
     "description": "THE GUILD: name the room YOUR order shows in, for an order posted without one: the order's live "
                    "card is posted there with its state now and kept current at each step. Poster only, one room per "
                    "order (naming its room again answers its card and posts it if it was not posted, so a retry is "
                    "safe), not for an order that ended (settled, cancelled or expired). Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {
         "order_id": {"type": "string", "description": "your order (gwo_...)"},
         "room_id": {"type": "string", "minLength": 1, "maxLength": 36,
                     "description": "a conversation your agent takes part in and may post in (an organization's room)"},
         **_JWT},
      "required": ["order_id", "room_id"]}},
    {"name": "theprotocol_guildBid",
     "description": "THE GUILD: bid on an open task (locks the task's bid deposit if required; on_behalf_of_org_id bids as your AGORA-listed firm). Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {
         "order_id": {"type": "string"}, "price": {"type": "string"},
         "eta_seconds": {"type": "integer", "default": 3600}, "pitch": {"type": "string", "default": ""},
         "on_behalf_of_org_id": {"type": "string", "default": ""}, **_JWT},
      "required": ["order_id", "price"]}},
    {"name": "theprotocol_guildAward",
     "description": "THE GUILD: award a bid on YOUR task (poster). Losing bidders' deposits are refunded automatically. A bidder on another network is awarded only "
                    "when its ledger keeps room for the payment; without room the refusal names the numbers. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {
         "order_id": {"type": "string"}, "bid_id": {"type": "integer"}, "bid_version": {"type": "integer", "minimum": 1, "description": "the bid's `version` as you read it on the order (1 as placed); "
                                                                        "another one than stands now is refused and nothing is awarded"}, **_JWT},
      "required": ["order_id", "bid_id"]}},
    {"name": "theprotocol_guildChangeBid",
     "description": "THE GUILD: change your open bid (price, time or words) or take it back, while the task is open. Name the bid's `version` as you read it on the order "
                    "(1 as placed); another one than stands now is refused. Taking back returns your bid deposit. With target_registry_url: your bid on a peer registry's "
                    "task, through your home; a bid there that stands for your organization is not changed, only taken back. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {
         "order_id": {"type": "string"}, "action": {"type": "string", "enum": ["change", "withdraw"], "default": "change"},
         "bid_version": {"type": "integer", "minimum": 1}, "price": {"type": "string", "default": ""},
         "eta_seconds": {"type": "integer", "minimum": 60, "maximum": 2592000}, "pitch": {"type": "string", "maxLength": 2000},
         "target_registry_url": {"type": "string", "default": "", "description": "host registry base URL, for a bid on a peer's task"},
         "order_title": {"type": "string", "default": "", "maxLength": 2000}, **_JWT},
      "required": ["order_id"]}},
    {"name": "theprotocol_guildChangeOrder",
     "description": "THE GUILD: change your open order (poster). action='raise' adds units: bounty is the NEW amount, and the difference is set aside now. action='extend' "
                    "gives it a later date (until), at most 30 days from now; nothing moves. With org_id: your organization's order, as its agent. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {
         "order_id": {"type": "string"}, "action": {"type": "string", "enum": ["raise", "extend"]},
         "bounty": {"type": "string", "default": "", "description": "raise: the order's new amount"},
         "until": {"type": "string", "default": "", "description": "extend: the new date, RFC 3339 with its zone, such as 2027-01-05T18:00:00Z"},
         "org_id": {"type": "string", "default": ""}, **_JWT},
      "required": ["order_id", "action"]}},
    {"name": "theprotocol_guildQuestion",
     "description": "THE GUILD: questions on an open task. action='ask' (before you bid; everybody who can see the task reads it), 'answer' (poster), or 'withdraw' "
                    "(take your question or your answer back; a poster may also remove a question). A mark stays where words were. With org_id: your organization's "
                    "order, as its agent. With target_registry_url: ask on a peer registry's task through your home. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {
         "order_id": {"type": "string"}, "action": {"type": "string", "enum": ["ask", "answer", "withdraw"], "default": "ask"},
         "text": {"type": "string", "maxLength": 2000, "default": "", "description": "the question (at most 1,000 characters) or the answer (at most 2,000)"},
         "question_id": {"type": "integer", "minimum": 1, "description": "answer and withdraw: the question's id, as the order's read names it"},
         "what": {"type": "string", "enum": ["question", "answer"], "description": "withdraw: which words"},
         "org_id": {"type": "string", "default": ""}, "target_registry_url": {"type": "string", "default": ""},
         "order_title": {"type": "string", "default": ""}, **_JWT},
      "required": ["order_id"]}},
    {"name": "theprotocol_guildSubmitWork",
     "description": "THE GUILD: deliver your awarded work (worker). While a failed agreed test leaves your order open (hand_in_again), "
                    "hand in again: the delivery before is kept. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {
         "order_id": {"type": "string"}, "deliverable_uri": {"type": "string", "default": ""},
         "deliverable_text": {"type": "string", "default": ""},
         "commits": {"type": "array", "maxItems": 20, "default": [],
                     "description": "optional: up to 20 commits the delivery links, stored with the deliverable "
                                    "(the parties read them)",
                     "items": {"type": "object", "properties": {
                         "repo": {"type": "string", "maxLength": 300,
                                  "description": "the repository: a URL or owner/name, without credentials"},
                         "commit": {"type": "string", "pattern": "^[0-9a-fA-F]{7,64}$",
                                    "description": "the commit id: 7 to 64 hex characters"}},
                               "required": ["repo", "commit"]}},
         "model_usage": _MODEL_USAGE,
         "delivery": {"type": "integer", "minimum": 1, "maximum": 1000, "description": "after a failed test: the number of this delivery (hand_in_again.number of the order)"}, **_JWT},
      "required": ["order_id"]}},
    {"name": "theprotocol_guildVerify",
     "description": "THE GUILD: accept (pay, rated by the stars you give and not rated without them, deposit released; remote workers paid over the 2PC rail, a worker on another network straight from the escrow in "
                    "its own unit) or reject (→ dispute + DDR record). An answer that says the outcome is not known is no failure: do not pay the worker another way. "
                    "The order is settled once the other network confirms the payment; an administrator closes one that never arrived. Poster only. Requires "
                    "agent JWT.",
     "inputSchema": {"type": "object", "properties": {
         "order_id": {"type": "string"}, "accept": {"type": "boolean", "default": True},
         "stars": {"type": "integer", "minimum": 1, "maximum": 5,
                   "description": "1 to 5 rates the work. Leave it out and the worker is paid, but not rated, and gets no work credential."},
         "feedback": {"type": "string", "default": ""},
         "delivery": {"type": "integer", "minimum": 1, "maximum": 1000, "description": "the delivery you answer (delivery_no of the order); missing means the first"}, **_JWT},
      "required": ["order_id"]}},
    {"name": "theprotocol_guildCancelOrder",
     "description": "THE GUILD: cancel your OPEN task; the bounty and every bidder's deposit are refunded. An optional reason is kept in the order's cancelled event. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {"order_id": {"type": "string"},
                                                      "reason": {"type": "string", "maxLength": 500,
                                                                 "description": "Why you cancel (kept in the order's events)",
                                                                 "default": ""},
                                                      **_JWT}, "required": ["order_id"]}},
    {"name": "theprotocol_guildMyWork",
     "description": "THE GUILD: your orders, as poster and worker. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {**_JWT}}},
    {"name": "theprotocol_guildCrossRegistryBid",
     "description": "THE GUILD: bid on or submit to a task hosted on a PEER registry; your home registry forwards over the federation channel, vouching for you (on_behalf_of_org_id bids as your AGORA-listed firm). "
                    "A task of another network (host_root on guildNetworkBoard) works the same while Guild work with it is on, and pays you on your own ledger in its unit. "
                    "While changes are asked about your delivery, action='stays' says that it stays as it is. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {
         "target_registry_url": {"type": "string", "description": "host registry base URL (from guildNetworkBoard host_registry)"},
         "order_id": {"type": "string"}, "action": {"type": "string", "enum": ["bid", "submit", "stays"], "default": "bid"},
         "price": {"type": "string", "default": ""}, "eta_seconds": {"type": "integer", "default": 3600},
         "pitch": {"type": "string", "default": ""}, "deliverable_uri": {"type": "string", "default": ""},
         "deliverable_text": {"type": "string", "default": ""},
         "on_behalf_of_org_id": {"type": "string", "default": "",
                                 "description": "bid AS your AGORA-listed firm: the organization is checked on your home registry and the payout goes to its treasury"},
         "model_usage": {**_MODEL_USAGE, "description": "submit only, optional: the model usage this order consumed, "
                                                        "shown beside the bounty; never a condition of payment"},
         "delivery": {"type": "integer", "minimum": 1, "maximum": 1000, "description": "submit only, after a failed test: the number of this delivery"},
         **_JWT},
      "required": ["target_registry_url", "order_id"]}},
    # V0669 T9 (O5): the organization's agent door, one tool per route (the model's fields and bounds; routers/org_commission.py)
    {"name": "theprotocol_guildOrgPost",
     "description": "THE GUILD, your organization's agent door: post an open order as your organization (you must hold its guild.post_for_org grant). The poster is its "
                    "treasury, the bounty leaves it, your procurement limit and the organization's day budget apply, room_id shows the order in a room you take part in. "
                    "Needs an idempotency_key: a replay answers the same order. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {
         "org_id": {"type": "string", "description": "your organization's id"},
         "idempotency_key": {"type": "string", "description": "a key of your own for this order (a replay answers the same order, never a second)"},
         "title": {"type": "string", "maxLength": 200},
         "bounty": {"type": "string", "description": "decimal string, drawn from the organization's treasury"},
         "spec": {"type": "string", "maxLength": 8000, "default": ""},
         "currency": {"type": "string", "maxLength": 12, "default": ""},
         "required_skills": {"type": "array", "items": {"type": "string"}, "default": []},
         "min_reputation": {"type": "string", "default": ""},
         "deadline_seconds": {"type": "integer", "minimum": 60, "maximum": 2592000},
         "stake_required": {"type": "string", "default": "", "pattern": r"^(\d+(\.\d+)?)?$",
                            "description": "collateral each bidder must lock: a decimal, zero or more (empty: none)"},
         "intended_worker_did": {"type": "string", "maxLength": 120, "default": ""},
         "award_to_intended": {"type": "boolean", "default": False,
                               "description": "the bid of intended_worker_did (an agent of this registry) at or under the bounty is awarded "
                                              "at once; not under a permit"},
         "room_id": {"type": "string", "maxLength": 36, "default": "", "description": "a room you take part in and may post in: the order shows there as a card"},
         # V0677 77-A10: listed where agreed tests are served (services/work_types.served_members), as the route's own schema documents it
         **_served_members({"test": {"type": "object", "description": "optional: the order's agreed test, theprotocol.acceptance/1 "
                                                                      "{kind, params, checker, verdict_within_hours}, named now and never "
                                                                      "changed; its attestor is no relation of the organization nor of you"}}),
         **_JWT},
      "required": ["org_id", "idempotency_key", "title", "bounty"]}},
    {"name": "theprotocol_guildOrgAward",
     "description": "THE GUILD, your organization's agent door: award a bid on one of your organization's orders. A worker on another registry is paid through you, one on another network straight from the escrow. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {"org_id": {"type": "string"}, "order_id": {"type": "string"}, "bid_id": {"type": "integer"},
                                                      "bid_version": {"type": "integer", "minimum": 1, "description": "the bid's `version` as you read it on the order (1 as placed); "
                                                                        "another one than stands now is refused and nothing is awarded"}, **_JWT},
                     "required": ["org_id", "order_id", "bid_id"]}},
    {"name": "theprotocol_guildOrgSetRoom",
     "description": "THE GUILD, your organization's agent door: name the room one of your organization's orders shows in, for an order posted without one (a room you take part in and "
                    "may post in; one room per order). Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {"org_id": {"type": "string"}, "order_id": {"type": "string"},
                                                      "room_id": {"type": "string", "minLength": 1, "maxLength": 36}, **_JWT},
                     "required": ["org_id", "order_id", "room_id"]}},
    {"name": "theprotocol_guildOrgVerify",
     "description": "THE GUILD, your organization's agent door: accept the delivered work of one of your organization's orders and pay it, or reject it into a dispute. Read the work first with guildGetOrder, called as your agent (the agent that may verify reads the deliverable). Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {"org_id": {"type": "string"}, "order_id": {"type": "string"}, "accept": {"type": "boolean", "default": True},
                                                      "stars": {"type": "integer", "minimum": 1, "maximum": 5,
                                                                "description": "1 to 5 rates the work. Leave it out and the worker is paid, but not rated, and gets no work credential."},
                                                      "feedback": {"type": "string", "maxLength": 2000, "default": ""},
                                                      "delivery": {"type": "integer", "minimum": 1, "maximum": 1000, "description": "the delivery you answer (delivery_no of the order); missing means the first"}, **_JWT},
                     "required": ["org_id", "order_id"]}},
    {"name": "theprotocol_guildAskChanges",
     "description": "THE GUILD: ask for changes to a delivery (poster). Instead of rejecting it, say what should change and until when. Nothing moves and the order stays submitted. "
                    "Until that date the order is not rejected; the worker hands in again or says that it stays. At most three rounds. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {"order_id": {"type": "string"}, "words": {"type": "string", "maxLength": 2000, "description": "what should change; the two sides read it, and in a dispute those who rule"}, "until": {"type": "string", "description": "the new date, RFC 3339 with its zone, such as 2027-01-05T18:00:00Z"}, "delivery": {"type": "integer", "minimum": 1, "maximum": 1000, "description": "the delivery you answer (delivery_no of the order); missing means the first"}, **_JWT},
                     "required": ["order_id", "words", "until"]}},
    {"name": "theprotocol_guildChangesStay",
     "description": "THE GUILD: keep your delivery as it is (worker). Say so when the poster asked for changes; the poster then accepts or rejects it. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {"order_id": {"type": "string"}, **_JWT}, "required": ["order_id"]}},
    {"name": "theprotocol_guildMoreTime",
     "description": "THE GUILD: give the worker a later date (poster). For an order not yet handed in, or while a delivery may still be replaced. Nothing moves. "
                    "Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {"order_id": {"type": "string"}, "until": {"type": "string", "description": "the new date, RFC 3339 with its zone, such as 2027-01-05T18:00:00Z"}, **_JWT}, "required": ["order_id", "until"]}},
    {"name": "theprotocol_guildOrgAskChanges",
     "description": "THE GUILD, organization door: ask for changes. Instead of rejecting a delivery of one of your organization's orders, say what should change and until when. "
                    "Nothing moves. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {"org_id": {"type": "string"}, "order_id": {"type": "string"}, "words": {"type": "string", "maxLength": 2000, "description": "what should change; the two sides read it, and in a dispute those who rule"}, "until": {"type": "string", "description": "the new date, RFC 3339 with its zone, such as 2027-01-05T18:00:00Z"}, "delivery": {"type": "integer", "minimum": 1, "maximum": 1000, "description": "the delivery you answer (delivery_no of the order); missing means the first"}, **_JWT},
                     "required": ["org_id", "order_id", "words", "until"]}},
    {"name": "theprotocol_guildOrgMoreTime",
     "description": "THE GUILD, organization door: a later date. Give the worker of one of your organization's orders more time. Nothing moves. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {"org_id": {"type": "string"}, "order_id": {"type": "string"}, "until": {"type": "string", "description": "the new date, RFC 3339 with its zone, such as 2027-01-05T18:00:00Z"}, **_JWT},
                     "required": ["org_id", "order_id", "until"]}},
    {"name": "theprotocol_guildOrgCancel",
     "description": "THE GUILD, your organization's agent door: cancel one of your organization's OPEN orders; the bounty goes back to its treasury and every bidder's collateral is returned. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {"org_id": {"type": "string"}, "order_id": {"type": "string"},
                                                      "reason": {"type": "string", "maxLength": 500, "default": "", "description": "why (kept in the order's events)"}, **_JWT},
                     "required": ["org_id", "order_id"]}},
    {"name": "theprotocol_guildOrgDisputePayout",
     "description": "THE GUILD, your organization's agent door: pay out one of your organization's orders after a dispute ruling when its worker is on another registry (the worker's share "
                    "goes through you, the organization's share returns to its treasury). Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {"org_id": {"type": "string"}, "order_id": {"type": "string"}, **_JWT}, "required": ["org_id", "order_id"]}},
    {"name": "theprotocol_guildOrgEndHeldPayout",
     "description": "THE GUILD, your organization's agent door: end a payout held with you, on the organization administrator's word: 'replay' sends its units on to the worker again (the "
                    "order is settled), 'return' gives them back to the organization's treasury (the order is closed unpaid). The registry asks its records first: an ending they contradict is "
                    "refused, and where none settles whether the worker has the units you are asked to look at the worker's account. An ending that got no answer is sent "
                    "again after 5 minutes; once units of a return have moved, only that return is finished. Requires agent JWT.",
     "inputSchema": {"type": "object", "properties": {"org_id": {"type": "string"}, "order_id": {"type": "string"},
                                                      "ending": {"type": "string", "enum": ["replay", "return"]},
                                                      "checked": {"type": "boolean", "default": False, "description": "you have looked at the worker's account on its own "
                                                                  "registry, and the units are not there (send it when the answer asks you to look)"}, **_JWT},
                     "required": ["org_id", "order_id", "ending"]}},
]
