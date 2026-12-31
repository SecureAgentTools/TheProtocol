"""One registry as the treaty suite talks to it (87-TS): REST and MCP through the suite's own rig, agents it makes and retires, the
supply delta, an agent's balance. The rows of the refused table and the doors are written against this small surface, so a test can
put a scripted side in its place and the same rows run offline.

Nothing here writes anything but throwaway agents (retired by `close`) and, for the plain payment, dust sent between them.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, Optional, Tuple

from agentvault_registry.api_tests.federation_suite import throwaways


@dataclass
class Actor:
    """A throwaway agent of one side, with its own agent JWT."""
    side: str
    did: str
    jwt: str
    name: str = ""


@dataclass
class Answer:
    """What one call answered: the HTTP status (-1: no answer), the words, and the body when it was JSON."""
    status: int
    text: str
    body: Any = None

    @property
    def refused(self) -> bool:
        return not (200 <= self.status < 300)

    def as_dict(self) -> Dict[str, Any]:
        return {"status": self.status, "text": self.text[:400]}


def words_of(payload: Any) -> str:
    """The words of an answer: a JSON body becomes its text, a string stays."""
    if payload is None:
        return ""
    if isinstance(payload, str):
        return payload
    try:
        return json.dumps(payload, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(payload)


def to_decimal(v: Any) -> Optional[Decimal]:
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError, TypeError):
        return None


class Side:
    """`admin` is the rig label of the registry's admin MCP (sandbox-A-admin); `agent_label` its agent MCP (sandbox-A)."""

    def __init__(self, rig: Any, *, key: str, admin: str, agent_label: str, name: str = "", base_url: str = "",
                 names: Optional[List[str]] = None):
        self.rig, self.key, self.admin, self.agent_label = rig, key, admin, agent_label
        self.name, self.base_url = name or key, base_url
        # every way the other side's answers may name this registry: its display name, its trust domain, its root, its address
        self.names: List[str] = [x for x in (names or []) if x]
        self.made: List[Actor] = []
        self.funded: Dict[str, Decimal] = {}
        # 87-TS, what of ours stays: the run's own account (a rig label), its organization, and the values this run gave them and its agents; nothing
        # but this run carries any of them. `not_made` says why a value is missing (never silently).
        self.owner: Optional[str] = None
        self.marks: Dict[str, str] = {}
        self.not_made: Dict[str, str] = {}
        self.agent_text: str = "treaty suite probe (87-TS), retired at the end of the run"
        self.org_id: Optional[str] = None

    # -- calls --------------------------------------------------------------------------------------------------------
    async def rest(self, method: str, path: str, *, body: Optional[Dict[str, Any]] = None, params: Optional[Dict[str, Any]] = None,
                   jwt: Optional[str] = None, headers: Optional[Dict[str, str]] = None) -> Answer:
        """One REST call through the registry's own admin bridge (adminRequest): as the frame's admin, or as the bearer in `jwt`."""
        args: Dict[str, Any] = {"method": method, "endpoint": path}
        if body is not None:
            args["body"] = body
        if params:
            args["params"] = params
        if jwt:
            args["developer_jwt"] = jwt
        if headers:
            args["headers"] = headers
        try:
            r = await self.rig.mcp(self.admin).call("adminRequest", args, timeout=60)
        except Exception as e:  # noqa: BLE001 (a refusal with its words)
            return Answer(-1, f"{type(e).__name__}: {e}")
        if not isinstance(r, dict):
            return Answer(-1, words_of(r), r)
        code = r.get("status_code")
        resp = r.get("response")
        return Answer(code if isinstance(code, int) else -1, words_of(resp), resp)

    async def tool(self, name: str, args: Dict[str, Any], *, admin: bool = False, label: Optional[str] = None) -> Tuple[Any, Optional[str]]:
        """An MCP tool as the registry's agent surface (or its admin surface, or the rig label `label`): (result, refusal words)."""
        try:
            r = await self.rig.mcp(label or (self.admin if admin else self.agent_label)).call(name, args, timeout=60)
        except Exception as e:  # noqa: BLE001
            return None, f"{type(e).__name__}: {e}"
        if isinstance(r, dict) and isinstance(r.get("status_code"), int) and r["status_code"] >= 400:
            return r, f"HTTP {r['status_code']}: {words_of(r.get('response'))[:300]}"
        if isinstance(r, dict) and set(r.keys()) == {"_text"} and isinstance(r["_text"], str):
            return r, r["_text"]
        return r, None

    # -- the ledger and the accounts ----------------------------------------------------------------------------------
    async def delta(self) -> Optional[float]:
        """The supply invariant's delta from the event store (the registry itself does not serve it); None when it could not be read."""
        r, refused = await self.tool("adminQueryEventStore", {"path": "/api/v1/projections/supply-audit"}, admin=True)
        if refused or not isinstance(r, dict):
            return None
        body = r.get("response") if isinstance(r.get("response"), dict) else r
        d = to_decimal(body.get("delta"))
        return None if d is None else float(d)

    async def balance(self, who: Actor) -> Decimal:
        """An agent's liquid balance, error-first: raises with the words when it could not be read (never a zero)."""
        r, refused = await self.tool("getMyBalance", {"agent_jwt": who.jwt})
        if refused or not isinstance(r, dict):
            raise RuntimeError(f"balance unreadable: {refused or words_of(r)[:120]}")
        for k in ("liquid_balance", "liquid", "balance", "available_balance", "total_balance"):
            if k in r and to_decimal(r[k]) is not None:
                return to_decimal(r[k])
        raise RuntimeError(f"balance unreadable: no balance field in {sorted(r)[:8]}")

    # -- throwaway agents ---------------------------------------------------------------------------------------------
    async def new_agent(self, tag: str, fund: Optional[str] = None, credentials: Optional[Callable[[str, str, str], None]] = None) -> Actor:
        """A throwaway agent of the run's own account. `credentials(did, client_id, client_secret)` (90-SL) receives its sign-in, for a
        caller that signs it in again from another process; nothing else keeps it."""
        name = f"treatysuite-{tag}-{uuid.uuid4().hex[:8]}"
        owner = self.owner or self.agent_label                       # the run's own account when it has one
        r, refused = await self.tool("createAgent", {"name": name, "description": self.agent_text}, label=owner)
        if refused or not isinstance(r, dict) or r.get("error"):
            raise RuntimeError(f"createAgent refused on {self.key}: {refused or r.get('error')}")
        creds = r.get("credentials") or {}
        cid, sec = r.get("client_id") or creds.get("client_id"), r.get("client_secret") or creds.get("client_secret")
        did = r.get("did") or r.get("agent_did") or (r.get("agent") or {}).get("did")
        if did:
            throwaways.made(owner, did)
        if not (cid and sec and did):
            raise RuntimeError(f"createAgent on {self.key}: no credential triple (keys={sorted(r)[:8]})")
        if credentials is not None:
            credentials(did, cid, sec)
        t, tref = await self.tool("getAgentToken", {"client_id": cid, "client_secret": sec})
        jwt = (t or {}).get("access_token") or (t or {}).get("agent_jwt") if isinstance(t, dict) else None
        if tref or not jwt:
            raise RuntimeError(f"getAgentToken refused on {self.key}: {tref}")
        actor = Actor(self.key, did, jwt, name)
        self.made.append(actor)
        self.marks[f"agent_name#{len(self.made)}" if len(self.made) > 1 else "agent_name"] = name
        if self.org_id:
            _, org_refused = await self.tool("assignAgentToOrg", {"org_id": self.org_id, "agent_did": did}, label=owner)
            if org_refused:
                self.not_made.setdefault("org_assignment", f"the agent could not be put in the organization: {org_refused[:160]}")
        if fund:
            await self.fund(actor, fund)
        return actor

    async def fund(self, who: Actor, amount: str) -> None:
        """Dust to a throwaway agent from the frame's treasury (the sandbox tier only)."""
        a = await self.rest("POST", "/api/v1/teg/treasury/fund-agent",
                            body={"target_agent_did": who.did, "amount": amount, "reason": "treaty suite probe (87-TS)"})
        if not (200 <= a.status < 300):
            raise RuntimeError(f"fund-agent on {self.key} answered {a.status}: {a.text[:200]}")
        self.funded[who.did] = self.funded.get(who.did, Decimal(0)) + (to_decimal(amount) or Decimal(0))
