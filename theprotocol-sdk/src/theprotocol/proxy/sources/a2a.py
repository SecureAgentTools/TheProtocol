"""Paid A2A work for a machine behind the proxy, taken only while the machine can do it.

    sources:
      jobs:
        type: a2a
        config:
          listen: 127.0.0.1:8712        # loopback only: the site's TLS front (a reverse proxy, a gateway) stands before it
          path: /a2a
          min_amount: "2"               # optional: the least a payment may carry
          trusted_registries: []        # optional: other registries whose payment tokens this agent takes
          ready:
            max_age_s: 60               # the machine's last reading may be at most this old
            min_charge: 30              # optional: the charge the machine needs (service.park.machine.charge)
                                        # (and no fatal error, where service.park.machine maps fault)
            retry_after_s: 30           # how long a caller is asked to wait while the machine cannot take work

A POST carries one JSON-RPC 2.0 request: message/send (or the older tasks/send) with a message. The checks run in this
order. The machine first, from what the proxy last read of it (the park loop's machine reading, the agent's state at its
registry, the evidence, the proxy's pause): while it cannot take work the caller gets HTTP 503 with Retry-After and "the
machine is not available now" (the reason goes to the proxy's log, never to the caller), and the payment token is not
shown to the registry, so nothing is taken. Then the payment, at the registry (theprotocol.payment.PaymentVerifier: the
X-Payment-Token header, issued for this agent, at least min_amount): a refused payment answers 402. Then the work: one
record, its id the payment's token id, answered once it is in the proxy's outbox.

One token, one piece of work: the same token again (a caller sending again after a lost answer) gets the first answer
back and nothing new goes out. The proxy keeps the token ids it took in its state file (their SHA-256, never the token).
A record carries the message's parts and the payment's token id, caller, amount and contract; never the token itself.
In a dry run the receiver answers 503 after the machine check and before the payment, so nothing is taken.

Needs service.park (the machine reading) and the proxy's registry and identity; install the proxy-inbound extra.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, AsyncIterator, Dict, Optional, Tuple

from ..plugins import PluginError, Record, Source
from ..sources_builtin import _loopback

METHODS = ("message/send", "tasks/send")
NOT_AVAILABLE = "the machine is not available now"
MAX_PARTS = 64

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS = -32700, -32600, -32601, -32602
NOT_READY, PAYMENT_REFUSED, NOT_KEPT = -32003, -32002, -32004


def _error(req_id: Any, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


class A2ASource(Source):
    name = "a2a"
    description = ("Paid A2A requests (message/send) for a machine: refused while it cannot take work, then the payment "
                   "checked at the registry, then one record per payment token")
    config_schema = {
        "type": "object",
        "required": ["listen"],
        "additionalProperties": False,
        "properties": {
            "listen": {"type": "string", "pattern": r"^[^:]*:\d+$"},
            "path": {"type": "string", "pattern": "^/"},
            "min_amount": {"type": "string", "pattern": r"^\d+(\.\d+)?$"},
            "trusted_registries": {"type": "array", "items": {"type": "string", "pattern": "^https?://"}},
            "ready": {"type": "object", "additionalProperties": False,
                      "properties": {"max_age_s": {"type": "number", "exclusiveMinimum": 0, "maximum": 86400},
                                     "min_charge": {"type": "number", "minimum": 0, "maximum": 100},
                                     "retry_after_s": {"type": "integer", "minimum": 1, "maximum": 3600}}},
            "max_bytes": {"type": "integer", "minimum": 1024},
            "commit_timeout_s": {"type": "number", "exclusiveMinimum": 0},
        },
    }

    def __init__(self, config, ctx):
        super().__init__(config, ctx)
        self._queue: "asyncio.Queue[Tuple[Record, asyncio.Future]]" = asyncio.Queue()
        self._waiting: Dict[int, asyncio.Future] = {}
        self._runner = None
        self._verifier = None
        self.port: Optional[int] = None

    @property
    def _host_port(self) -> Tuple[str, int]:
        host, _, port = self.config["listen"].rpartition(":")
        return host or "127.0.0.1", int(port)

    def _ready_cfg(self) -> Dict[str, Any]:
        r = self.config.get("ready") or {}
        return {"max_age_s": float(r.get("max_age_s", 60)), "min_charge": r.get("min_charge"),
                "retry_after_s": int(r.get("retry_after_s", 30))}

    def _count(self, result: str) -> None:
        count = getattr(self.ctx, "count", None)
        if callable(count):
            count("tp_proxy_inbound_total", result=result)

    async def start(self) -> None:
        host, port = self._host_port
        if not _loopback(host):
            raise PluginError(f"the a2a receiver listens on a loopback address only, not {host}: put the site's TLS "
                              f"front (a reverse proxy) before it")
        if not getattr(self.ctx, "registry_url", "") or not getattr(self.ctx, "agent_did", ""):
            raise PluginError("the a2a receiver checks payments for the proxy's own agent: the spec needs its registry "
                              "and identity.agent_did")
        try:
            from ...payment.verifier import PaymentVerifier
            import fastapi  # noqa: F401  (the verifier answers through its HTTPException)
        except ImportError as e:
            raise PluginError(f"the a2a receiver needs the proxy-inbound extra ({e.name} is missing): "
                              f"pip install 'theprotocol-sdk[proxy-inbound]'") from None
        from aiohttp import web
        self._verifier = PaymentVerifier(self.ctx.registry_url, self.ctx.agent_did, required=True,
                                         min_amount=self.config.get("min_amount"),
                                         trusted_registries=self.config.get("trusted_registries") or None)
        app = web.Application(client_max_size=int(self.config.get("max_bytes") or 262144))
        app.router.add_post(self.config.get("path") or "/a2a", self._post)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, host, port)
        await site.start()
        sockets = getattr(getattr(site, "_server", None), "sockets", None) or []
        self.port = sockets[0].getsockname()[1] if sockets else port

    async def stop(self) -> None:
        for fut in self._waiting.values():
            if not fut.done():
                fut.cancel()
        self._waiting.clear()
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None

    # ── one request ───────────────────────────────────────────────────────────────────────────────────────────────

    def _read(self, body: bytes) -> Tuple[Any, Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """(request id, the message, None) or (request id, None, the JSON-RPC error)."""
        try:
            doc = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None, None, _error(None, PARSE_ERROR, "the body is not JSON")
        if not isinstance(doc, dict):
            return None, None, _error(None, INVALID_REQUEST, "the body is not a JSON-RPC request object")
        rid = doc.get("id")
        if doc.get("jsonrpc") != "2.0":
            return rid, None, _error(rid, INVALID_REQUEST, "'jsonrpc' must be '2.0'")
        if doc.get("method") not in METHODS:
            return rid, None, _error(rid, METHOD_NOT_FOUND, f"this receiver takes {' or '.join(METHODS)}")
        params = doc.get("params")
        msg = params.get("message") if isinstance(params, dict) else None
        if not isinstance(msg, dict) or not isinstance(msg.get("parts"), list) or not msg["parts"]:
            return rid, None, _error(rid, INVALID_PARAMS, "params.message with its parts is required")
        if len(msg["parts"]) > MAX_PARTS or not all(isinstance(p, dict) for p in msg["parts"]):
            return rid, None, _error(rid, INVALID_PARAMS, f"params.message.parts: at most {MAX_PARTS} objects")
        return rid, msg, None

    async def _paid(self, headers: Any) -> Tuple[Optional[Dict[str, Any]], Optional[Tuple[int, str, Dict[str, str]]]]:
        """The payment's facts, or (HTTP status, the reason, headers) when the payment is refused."""
        from fastapi import HTTPException
        shim = SimpleNamespace(headers=headers, state=SimpleNamespace())
        try:
            info = await self._verifier(shim)
        except HTTPException as e:
            return None, (int(e.status_code), str(e.detail), dict(e.headers or {}))
        except Exception as e:  # noqa: BLE001 - the registry could not be asked: nothing was taken
            self.ctx.logger.warning("the payment could not be checked (%s)", type(e).__name__)
            return None, (503, "the payment could not be checked now; try again", {"Retry-After": "5"})
        if not info.get("verified") or not info.get("token_id"):
            return None, (402, "the payment was not verified", {})
        return info, None

    async def _post(self, request):
        from aiohttp import web

        def answer(doc: Dict[str, Any], status: int = 200, headers: Optional[Dict[str, str]] = None):
            return web.json_response(doc, status=status, headers=headers)

        try:
            body = await request.read()
        except web.HTTPRequestEntityTooLarge:
            return answer(_error(None, INVALID_REQUEST, "the body is larger than this receiver takes"), 413)
        req_id, msg, problem = self._read(body)
        if problem is not None:
            self._count("bad_request")
            self.refused(problem["error"]["message"], status=400, peer=request.remote,
                         body_sha256=hashlib.sha256(body).hexdigest(), length=len(body))
            return answer(problem, 400)

        rc = self._ready_cfg()
        check = getattr(self.ctx, "machine_ready", None)
        ready, why = (check(max_age_s=rc["max_age_s"], min_charge=rc["min_charge"]) if callable(check)
                      else (False, "this core reads no machine state"))
        if not ready:
            self._count("not_ready")
            self.ctx.logger.info("a paid request waits: %s", why)
            return answer(_error(req_id, NOT_READY, f"{NOT_AVAILABLE}; no payment was taken, send it again later"),
                          503, {"Retry-After": str(rc["retry_after_s"])})
        if self.ctx.dry_run:
            return answer(_error(req_id, NOT_KEPT, "dry run: no payment was taken, nothing kept; send it again"), 503,
                          {"Retry-After": "60"})

        info, refusal = await self._paid(request.headers)
        if refusal is not None:
            status, reason, headers = refusal
            self._count("payment_refused" if status == 402 else "payment_unchecked")
            return answer(_error(req_id, PAYMENT_REFUSED if status == 402 else NOT_KEPT, reason), status, headers or None)

        token_id = str(info["token_id"])
        seen_key = "token:" + hashlib.sha256(token_id.encode("utf-8")).hexdigest()
        earlier = await self.ctx.state.get(seen_key)
        if earlier:
            self._count("repeat")
            return answer({"jsonrpc": "2.0", "id": req_id, "result": self._task(earlier["record_id"])})

        rec = Record(record_id=token_id,
                     payload={"message": {"parts": msg["parts"], "messageId": msg.get("messageId"),
                                          "contextId": msg.get("contextId")},
                              "payment": {"token_id": token_id, "caller_did": info.get("caller_did"),
                                          "amount": info.get("amount"), "contract_id": info.get("contract_id"),
                                          "issuer_registry": info.get("issuer_registry")}},
                     meta={"via": "a2a", "path": self.config.get("path") or "/a2a"})
        fut = asyncio.get_running_loop().create_future()
        self._waiting[id(rec)] = fut
        await self._queue.put((rec, fut))
        try:
            await asyncio.wait_for(fut, timeout=float(self.config.get("commit_timeout_s") or 30))
        except (asyncio.TimeoutError, asyncio.CancelledError):
            self._count("not_kept")
            return answer(_error(req_id, NOT_KEPT, "not kept in time; send it again with the same payment token"),
                          503, {"Retry-After": "5"})
        finally:
            self._waiting.pop(id(rec), None)
        await self.ctx.state.set(seen_key, {"record_id": token_id,
                                            "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
        self._count("accepted")
        return answer({"jsonrpc": "2.0", "id": req_id, "result": self._task(token_id)})

    @staticmethod
    def _task(record_id: str) -> Dict[str, Any]:
        return {"kind": "task", "id": record_id, "status": {"state": "submitted"}}

    async def records(self) -> AsyncIterator[Record]:
        while True:
            rec, _fut = await self._queue.get()
            yield rec

    async def committed(self, record: Record) -> None:
        fut = self._waiting.get(id(record))
        if fut is not None and not fut.done():
            fut.set_result(True)
