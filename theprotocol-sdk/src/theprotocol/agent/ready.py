"""Ready before payment (V0683 83-PB): a router's `ready` hook, asked before the payment token is.

An agent that drives a machine can be unable to work for a while (its machine offline, parked, charging). A caller who
paid then would pay for nothing, so `create_a2a_router(..., ready=hook)` asks the hook first: after authentication,
before the payment verifier sends the token to the registry. Not ready answers 503 with Retry-After, and the token is
never sent: the caller keeps it and tries again, or lets it expire.

The hook takes the request and answers (sync or async):
  - True: ready, the payment check runs next;
  - False: not ready, with the default sentence and Retry-After;
  - NotReady(reason, retry_after): not ready, with this sentence (it goes to the caller) and this Retry-After;
  - anything else, or an exception: not ready (a check that cannot answer never lets a payment through).

Without a hook nothing changes: the router's dependencies run in the order they always did.
"""
from __future__ import annotations

import inspect
import logging
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, Optional, Union

try:
    from starlette.requests import Request as StarletteRequest
except ImportError:  # the SDK without its server extra
    StarletteRequest = Any  # type: ignore

logger = logging.getLogger(__name__)

DEFAULT_RETRY_AFTER_S = 5
MAX_RETRY_AFTER_S = 3600
DEFAULT_REASON = "the agent cannot take work now"


@dataclass(frozen=True)
class NotReady:
    """A hook's answer when the agent cannot take work: the sentence the caller reads, and when to try again."""
    reason: str = DEFAULT_REASON
    retry_after: int = DEFAULT_RETRY_AFTER_S


ReadyHook = Callable[[Any], Union[bool, NotReady, Awaitable[Union[bool, NotReady]]]]


def _clamped(n: Any) -> int:
    try:
        n = int(n)
    except (TypeError, ValueError):
        return DEFAULT_RETRY_AFTER_S
    return max(1, min(MAX_RETRY_AFTER_S, n))


async def ask(ready: ReadyHook, request: Any) -> Optional[NotReady]:
    """None when the hook says ready, else why not (never raises)."""
    try:
        answer = ready(request)
        if inspect.isawaitable(answer):
            answer = await answer
    except Exception as e:  # noqa: BLE001 - a check that fails is a check that says not ready
        logger.warning("[A2A Router] the ready hook failed (%s): answering not ready", type(e).__name__)
        return NotReady("the agent could not check whether it can take work", DEFAULT_RETRY_AFTER_S)
    if answer is True:
        return None
    if isinstance(answer, NotReady):
        reason = str(answer.reason or DEFAULT_REASON)[:300]
        return NotReady(reason, _clamped(answer.retry_after))
    if answer is not False:
        logger.warning("[A2A Router] the ready hook answered %s, neither True, False nor NotReady: answering not ready",
                       type(answer).__name__)
    return NotReady(DEFAULT_REASON, DEFAULT_RETRY_AFTER_S)


class ReadyThenPay:
    """One router dependency: the ready hook, then the payment verifier (if any). Not ready raises 503 with Retry-After
    before the token is read. A payment that the authenticator would have taken as the caller's identity (no mTLS, no
    agent JWT) is recorded the same way here, since with a hook the authenticator no longer asks for it first."""

    def __init__(self, ready: ReadyHook, verifier: Any = None) -> None:
        self.ready = ready
        self.verifier = verifier

    async def __call__(self, request: StarletteRequest) -> Dict[str, Any]:
        from fastapi import HTTPException

        why = await ask(self.ready, request)
        if why is not None:
            raise HTTPException(status_code=503,
                                detail=f"Not ready: {why.reason}. No payment was taken; try again later.",
                                headers={"Retry-After": str(why.retry_after)})
        if self.verifier is None:
            return {"ready": True}
        result = await self.verifier(request)
        state = getattr(request, "state", None)
        auth = getattr(state, "mtls_auth", None) if state is not None else None
        if isinstance(auth, dict) and not auth.get("verified") and (result or {}).get("verified"):
            state.mtls_auth = {"verified": True, "method": "payment", "agent_did": result.get("caller_did"),
                               "spiffe_id": None, "payment_info": result}
        return result
