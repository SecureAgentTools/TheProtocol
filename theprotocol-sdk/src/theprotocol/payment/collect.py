"""
Collecting what was promised: the service's half.

A payer's owner can let one service collect what the agent promised it. The service then says "delivered", signed in as itself
(the payment token alone is not enough: the payer holds it too), and the registry pays where the payer neither settles nor
refuses in time.

    reporter = DeliveryReporter("https://api.theprotocol.cloud", client_id, client_secret)
    router = create_a2a_router(agent, delivery_reporter=reporter)

With AGENT_CLIENT_ID and AGENT_CLIENT_SECRET set, the router builds one by itself.
"""
import asyncio
import base64
import hashlib
import json
import logging
import os
import time
from collections import OrderedDict
from typing import Any, Mapping, Optional

import httpx

logger = logging.getLogger(__name__)

_KEPT = 5000          # payments remembered as reported, so a repeated call reports once
_EARLY = 60.0         # a token is renewed this long before it ends
_RETRIES = (1.0, 4.0)  # waits before the second and third try, after an answer that says nothing was decided


def _expiry(token: str, now: float) -> float:
    try:
        part = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        return float(claims["exp"])
    except (IndexError, KeyError, TypeError, ValueError):
        return now + 300 + _EARLY


def collectable(payment: Optional[Mapping[str, Any]]) -> bool:
    """Whether this work was taken up under a permission to collect (the verifier's `request.state.payment`)."""
    return bool(payment and payment.get("verified") and payment.get("token_id") and (payment.get("collect") or {}).get("allowed"))


class DeliveryReporter:
    """Says `delivered` for a service agent, once for a payment. A report that fails is logged and never disturbs the answer."""

    def __init__(self, registry_url: str, client_id: str, client_secret: str, *,
                 transport: Optional[httpx.AsyncBaseTransport] = None, waits: tuple = _RETRIES):
        self.registry_url = registry_url.rstrip("/")
        self._client_id = client_id
        self._client_secret = client_secret
        self._transport = transport
        self._waits = waits
        self._token: Optional[str] = None
        self._until = 0.0
        self._reported: "OrderedDict[str, None]" = OrderedDict()

    @classmethod
    def from_env(cls, registry_url: str) -> Optional["DeliveryReporter"]:
        client_id = os.environ.get("AGENT_CLIENT_ID", "")
        client_secret = os.environ.get("AGENT_CLIENT_SECRET", "")
        return cls(registry_url, client_id, client_secret) if registry_url and client_id and client_secret else None

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=10.0, transport=self._transport)

    async def _sign_in(self, client: httpx.AsyncClient) -> str:
        now = time.time()
        if self._token and now < self._until - _EARLY:
            return self._token
        resp = await client.post(f"{self.registry_url}/api/v1/auth/agent/token",
                                 data={"username": self._client_id, "password": self._client_secret})
        resp.raise_for_status()
        self._token = str(resp.json()["access_token"])
        self._until = _expiry(self._token, now)
        return self._token

    async def delivered(self, token_id: str, *, body: Optional[bytes] = None, task_id: Optional[str] = None,
                        note: Optional[str] = None, digest: Optional[str] = None) -> bool:
        """Report one delivery. `body`: the bytes sent as the answer, for the fingerprint the payer compares. True: recorded."""
        if token_id in self._reported:
            return True
        said: dict = {"token_id": token_id}
        if digest or body is not None:
            said["answer_digest"] = digest or hashlib.sha256(body).hexdigest()
        if task_id:
            said["task_id"] = str(task_id)[:255]
        if note:
            said["note"] = note[:200]
        for wait in (*self._waits, None):
            try:
                async with self._client() as client:
                    token = await self._sign_in(client)
                    resp = await client.post(f"{self.registry_url}/api/v1/a2a-payment/delivered", json=said,
                                             headers={"Authorization": f"Bearer {token}"})
                status = resp.status_code
                if status == 200:
                    self._reported[token_id] = None
                    while len(self._reported) > _KEPT:
                        self._reported.popitem(last=False)
                    return True
                if status == 401:
                    self._token = None      # the registry ended it: the next try signs in anew
                elif status < 500 and status != 429:
                    # decided: paid or refused already, the promise over, or not this agent's payment
                    logger.info("[collect] delivery of %s not recorded (HTTP %s)", token_id, status)
                    return False
                problem = f"HTTP {status}"
            except (httpx.HTTPError, KeyError, ValueError) as e:
                problem = type(e).__name__
            if wait is None:
                break
            await asyncio.sleep(wait)
        logger.warning("[collect] delivery of %s could not be reported (%s): this payment is not collected", token_id, problem)
        return False

    async def report(self, payment: Mapping[str, Any], *, body: Optional[bytes] = None, task_id: Optional[str] = None,
                     digest: Optional[str] = None) -> bool:
        """For the verifier's payment: reports where the work was taken up under a permission, at the registry that issued it."""
        if not collectable(payment) or str(payment.get("issuer_registry") or self.registry_url).rstrip("/") != self.registry_url:
            return False
        return await self.delivered(str(payment["token_id"]), body=body, task_id=task_id, digest=digest)
