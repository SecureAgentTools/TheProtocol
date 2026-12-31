"""
A2A Payment Client — helper for acquiring and settling payment tokens.

Used by orchestrators and agents that call other agents.

    client = PaymentClient("https://api.theprotocol.cloud")
    token = await client.get_token(agent_jwt, "did:theprotocol:weather", "0.5")
    # ... call agent A2A with X-Payment-Token header ...
    await client.settle(agent_jwt, token, task_id="weather-123")
"""
import hashlib
import logging
from collections import OrderedDict
from typing import Any, Dict, List, Mapping, Optional, Tuple

import httpx

logger = logging.getLogger(__name__)

_PAGE = 200      # the most the registry's list of payments gives at once


class PaymentClient:
    """Client for the registry A2A payment authorization system."""

    def __init__(self, registry_url: str):
        self.base = registry_url.rstrip("/")
        self._client: Optional[httpx.AsyncClient] = None
        self._ids: "OrderedDict[str, str]" = OrderedDict()      # token -> its id, for the payments this client authorized

    def _get_client(self) -> httpx.AsyncClient:
        """Get or create a persistent httpx client with connection pooling."""
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
                timeout=httpx.Timeout(45.0, connect=5.0),
            )
        return self._client

    async def close(self):
        """Close the persistent client."""
        if self._client and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    def a2a_headers(self, token: str) -> Dict[str, str]:
        """
        Build headers to include in an A2A request.
        Returns both X-Payment-Token and X-Payment-Issuer for cross-registry support.
        """
        return {
            "X-Payment-Token": token,
            "X-Payment-Issuer": self.base,
        }

    async def get_token(
        self,
        agent_jwt: str,
        target_did: str,
        amount: str,
        contract_id: Optional[int] = None,
        ttl_seconds: int = 900,
    ) -> str:
        """
        Request a payment token from the registry.

        Returns the plain token string to include as X-Payment-Token header.
        Use a2a_headers(token) to get both X-Payment-Token and X-Payment-Issuer.
        Raises on failure (insufficient balance, target not found, etc.).
        """
        client = self._get_client()
        resp = await client.post(
            f"{self.base}/api/v1/a2a-payment/authorize",
            json={
                "target_agent_did": target_did,
                "amount": amount,
                "contract_id": contract_id,
                "ttl_seconds": ttl_seconds,
            },
            headers={"Authorization": f"Bearer {agent_jwt}"},
        )
        if resp.status_code == 200:
            data = resp.json()
            if data.get("token_id"):
                self._ids[data["token"]] = data["token_id"]
                while len(self._ids) > 5000:
                    self._ids.popitem(last=False)
            logger.info(f"[PaymentClient] Payment authorization acquired: {amount} units → {target_did}")
            return data["token"]
        error = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {"detail": resp.text}
        detail = error.get("detail", str(error))
        raise RuntimeError(f"Payment authorization failed ({resp.status_code}): {detail}")

    async def settle(
        self,
        agent_jwt: str,
        token: str,
        task_id: Optional[str] = None,
        success: bool = True,
    ) -> Dict:
        """
        Settle a payment token after task completion.
        Triggers the actual TEG transfer from caller to target.
        """
        client = self._get_client()
        resp = await client.post(
            f"{self.base}/api/v1/a2a-payment/settle",
            json={
                "token": token,
                "task_id": task_id,
                "success": success,
            },
            headers={"Authorization": f"Bearer {agent_jwt}"},
        )
        if resp.status_code == 200:
            data = resp.json()
            logger.info(f"[PaymentClient] Settled: {data.get('settlement_tx_id', '?')}")
            return data
        error = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {"detail": resp.text}
        raise RuntimeError(f"Settlement failed ({resp.status_code}): {error.get('detail', str(error))}")

    async def release(self, agent_jwt: str, token: str) -> Dict:
        """Release an unused payment token (cancel)."""
        client = self._get_client()
        resp = await client.post(
            f"{self.base}/api/v1/a2a-payment/release",
            json={"token": token},
            headers={"Authorization": f"Bearer {agent_jwt}"},
        )
        if resp.status_code == 200:
            return resp.json()
        raise RuntimeError(f"Release failed ({resp.status_code})")

    # ── payments a service collects ────────────────────────────────────────────

    def token_id(self, token: str) -> Optional[str]:
        """The id of a payment this client authorized: what `/claims/answer` and the `payment.claimed` webhook name."""
        return self._ids.get(token)

    async def claimed(self, agent_jwt: str) -> List[Dict[str, Any]]:
        """Your payments that are claimed: a service said it delivered, and each is paid at its `collect_at` unless you answer."""
        rows, _cut = await self._claimed(agent_jwt)
        return rows

    async def _claimed(self, agent_jwt: str) -> Tuple[List[Dict[str, Any]], bool]:
        """(the claimed payments, newest first, each once; whether the list may go on). It may only where the registry takes no
        `offset` and gave the same full page again."""
        client = self._get_client()
        found: Dict[str, Dict[str, Any]] = {}
        offset = 0
        while True:
            resp = await client.get(f"{self.base}/api/v1/a2a-payment/my-tokens",
                                    params={"status": "claimed", "limit": _PAGE, "offset": offset},
                                    headers={"Authorization": f"Bearer {agent_jwt}"})
            if resp.status_code != 200:
                raise RuntimeError(f"Listing claimed payments failed ({resp.status_code})")
            page = resp.json()
            new = [p for p in page if p["token_id"] not in found]
            found.update((p["token_id"], p) for p in new)
            if len(page) < _PAGE:
                return list(found.values()), False
            if not new:
                return list(found.values()), True
            offset += len(page)

    async def answer(self, agent_jwt: str, token_ids: List[str], answer: str, *, reason: Optional[str] = None,
                     words: Optional[str] = None) -> List[Dict[str, Any]]:
        """Pay or refuse claimed payments (`answer`: "pay" or "refuse", which needs a `reason`); one result for each id."""
        client = self._get_client()
        results: List[Dict[str, Any]] = []
        for start in range(0, len(token_ids), 100):
            body: Dict[str, Any] = {"token_ids": token_ids[start:start + 100], "answer": answer}
            if reason:
                body["reason"] = reason
            if words:
                body["words"] = words[:200]
            resp = await client.post(f"{self.base}/api/v1/a2a-payment/claims/answer", json=body,
                                     headers={"Authorization": f"Bearer {agent_jwt}"})
            if resp.status_code != 200:
                raise RuntimeError(f"Answering claimed payments failed ({resp.status_code})")
            results.extend(resp.json().get("results", []))
        return results

    async def answer_claims(self, agent_jwt: str, seen: Mapping[str, Optional[bytes]], *,
                            words: Optional[str] = None) -> Dict[str, Any]:
        """
        Answer your claimed payments from what your program saw.

        `seen`: for a payment (its token or its id) the bytes that arrived as the answer (`response.content`, not parsed and
        written again), or None where you know that nothing arrived. The same bytes as the service's fingerprint: paid at once.
        Other bytes, or nothing: refused. A payment you do not name, or one without a fingerprint, is left to your owner.

        Returns {"paid": [ids], "refused": [ids], "left": [ids], "results": [...]}.
        """
        known: Dict[str, Optional[bytes]] = {}
        for key, body in seen.items():
            if body is not None and not isinstance(body, (bytes, bytearray)):
                raise TypeError("pass the bytes that arrived (response.content): a text written again has another fingerprint")
            known[self._ids.get(key, key)] = body
        pay: List[str] = []
        silent: List[str] = []
        other: List[str] = []
        left: List[str] = []
        results: List[Dict[str, Any]] = []
        seen_ids: set = set()
        while True:
            payments, may_go_on = await self._claimed(agent_jwt)
            now_pay: List[str] = []
            now_silent: List[str] = []
            now_other: List[str] = []
            for payment in payments:
                token_id = payment["token_id"]
                if token_id in seen_ids:
                    continue
                seen_ids.add(token_id)
                if token_id not in known:
                    left.append(token_id)
                elif known[token_id] is None:
                    now_silent.append(token_id)
                elif not payment.get("answer_digest"):
                    left.append(token_id)
                elif hashlib.sha256(known[token_id]).hexdigest() == payment["answer_digest"]:
                    now_pay.append(token_id)
                else:
                    now_other.append(token_id)
            if now_pay:
                results += await self.answer(agent_jwt, now_pay, "pay")
            if now_silent:
                results += await self.answer(agent_jwt, now_silent, "refuse", reason="refused_no_answer", words=words)
            if now_other:
                results += await self.answer(agent_jwt, now_other, "refuse", reason="refused_other_answer", words=words)
            pay, silent, other = pay + now_pay, silent + now_silent, other + now_other
            # a registry without `offset` shows older payments only once the answered ones have left the list
            if not may_go_on or not (now_pay or now_silent or now_other):
                break
        done = {r["token_id"] for r in results if r.get("ok")}
        return {"paid": [i for i in pay if i in done], "refused": [i for i in silent + other if i in done], "left": left,
                "results": results}
