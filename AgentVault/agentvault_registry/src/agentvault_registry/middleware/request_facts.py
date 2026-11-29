"""V0673 73-P2 (design 2 section 3.2): the facts of the request a money rail is serving, for a check that runs deep inside it.

The compliance pack's payment hold (services/pack_rules.hold_payment) runs inside the spend gate (security.enforce_agent_spend), which twelve rails
call, six of them without their request. The hold binds one approval to one act: the rail (method and path) and the act's Idempotency-Key are part
of the act's facts, and an approval may be named by `X-Approval-Id`. This pure-ASGI middleware puts exactly those facts in a context variable for
the life of one HTTP request; nothing else, never a body, never a credential header.

  current()   the RequestFacts of the request being served, or None outside one (a worker, a test that calls a function directly)
"""
from __future__ import annotations

import contextvars
from typing import Dict, NamedTuple, Optional

from starlette.types import ASGIApp, Receive, Scope, Send

HEADERS = ("idempotency-key", "x-approval-id")       # the only headers kept; never Authorization, never a cookie


class RequestFacts(NamedTuple):
    method: str
    path: str
    headers: Dict[str, str]

    def header(self, name: str) -> Optional[str]:
        v = self.headers.get(name.lower())
        return v.strip() if isinstance(v, str) and v.strip() else None

    @property
    def rail(self) -> str:
        return f"{self.method} {self.path}"[:160]


_FACTS: "contextvars.ContextVar[Optional[RequestFacts]]" = contextvars.ContextVar("request_facts", default=None)


def current() -> Optional[RequestFacts]:
    return _FACTS.get()


def facts_of(scope: Scope) -> RequestFacts:
    kept: Dict[str, str] = {}
    for k, v in scope.get("headers") or []:
        name = k.decode("latin-1").lower()
        if name in HEADERS and name not in kept:
            kept[name] = v.decode("latin-1")[:255]
    return RequestFacts(str(scope.get("method") or ""), str(scope.get("path") or ""), kept)


class RequestFactsMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        token = _FACTS.set(facts_of(scope))
        try:
            await self.app(scope, receive, send)
        finally:
            _FACTS.reset(token)
