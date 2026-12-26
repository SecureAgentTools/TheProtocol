"""The proxy's one way to TheProtocol: every action's call goes through here, as the proxy's agent.

What this layer guarantees, whatever a plugin does:

* every call carries the agent's token, renewed before it expires and asked for again once after a 401 (one exception,
  `anonymous`: the signed evidence anchor, the one route a registry takes without a token, V0683 83-PH);
* every write (anything but GET, HEAD and OPTIONS) carries the record's Idempotency-Key, and a write without one is
  refused here, before it leaves the proxy;
* a dry run sends no write at all;
* the proxy's certificate (IRONHAND), when it has one, is presented on every call, and the renewed one from its renewal on;
* a registry that cannot be reached, or does not answer in time, raises `Retry`, and so does a gateway in front of it that
  does not take the proxy's certificate, and a key of the agent's own that cannot be used just now; credentials the registry
  refuses raise `Refused` with its answer (a token route that is down, `Retry`). Every answer the registry gives (a 429 and a
  5xx included) is returned to the plugin, which reads it, Retry-After included.
"""
from __future__ import annotations

import asyncio
import gc
import ssl
from typing import Any, Dict, Mapping, Optional

import httpx

from ..keys import FILE, KeyUnavailable, kind_of, load_cert_chain
from .identity import Identity, IdentityError
from .plugins import PluginError, Refused, Retry

READS = frozenset({"GET", "HEAD", "OPTIONS"})
#: with less than this left, the certificate in use is replaced at once; before that, when no call is under way
SVID_ENDS_S = 60.0
#: nginx's own words, on a page with status 400, for a client certificate it does not take and for one it misses
CERTIFICATE_REFUSED = ("The SSL certificate error", "No required SSL certificate was sent")


def retry_after(r: Any) -> Optional[float]:
    """The seconds a Retry-After header names (a number of seconds; a date is left to the backoff)."""
    v = next((val for k, val in dict(getattr(r, "headers", {}) or {}).items() if str(k).lower() == "retry-after"), None)
    try:
        return max(0.0, float(v)) if v is not None else None
    except ValueError:
        return None


class RegistryClient:
    """Calls to one registry as one agent."""

    def __init__(self, identity: Identity, *, transport: Optional[httpx.AsyncBaseTransport] = None,
                 timeout: float = 30.0):
        self.identity = identity
        self._transport = transport
        self._timeout = timeout
        self._http: Optional[httpx.AsyncClient] = None
        self._cert = None
        self._svid: Optional[Any] = None        # the enrollment self._http presents
        self._under_way = 0
        self._switch = asyncio.Lock()
        self.calls = 0           # the metrics read these
        self.writes = 0

    async def _request(self, method: str, url: str, **kw: Any) -> httpx.Response:
        async with self._switch:
            http = await self._client()
            self._under_way += 1
        try:
            r = await http.request(method, url, **kw)
        finally:
            self._under_way -= 1
        if r.status_code == 400 and "html" in r.headers.get("content-type", ""):
            said = next((words for words in CERTIFICATE_REFUSED if words in r.text), None)
            if said:                    # no answer of the registry's, and none about the record: the next certificate may do
                raise Retry(f"{method} {url}: the gateway in front of the registry does not take the proxy's certificate ({said})")
        return r

    async def _client(self) -> httpx.AsyncClient:
        """The connections of the certificate that is valid now. A renewed one gets new connections, at a moment when no call
        is under way, or at once when the one in use is about to end (such a call is asked again, under its own key)."""
        svid, old = self.identity.svid(), self._http
        if old is not None:
            left = self._svid.seconds_remaining() if self._svid is not None else None
            if svid is self._svid or (self._under_way and (left is None or left > SVID_ENDS_S)):
                return old
        kw: Dict[str, Any] = {"timeout": self._timeout, "transport": self._transport}
        cert = self.identity.client_cert()
        if cert:
            try:
                kw["verify"] = await self._context(cert)
            except KeyUnavailable:
                if old is None:
                    raise
                # a TPM holds two keys for TLS at a time: let go of the one in use, then load the renewed pair
                self._http = None
                await old.aclose()
                old = None
                gc.collect()
                kw["verify"] = await self._context(cert)
        self._http, self._cert, self._svid = httpx.AsyncClient(**kw), cert, svid
        if old is not None:
            await old.aclose()
        return self._http

    async def _context(self, cert: Any) -> ssl.SSLContext:
        """The SVID is presented on every call; the registry's own certificate is checked as always."""
        ctx = ssl.create_default_context()
        with open(cert[1], "rb") as f:
            in_a_file = kind_of(f.read(4096)) == FILE
        if in_a_file:                                   # at once: a renewal writes the pair in this loop, and is not halfway here
            load_cert_chain(ctx, *cert, password=self.identity.key_password)
        else:                                           # a chip takes its time, and its PEM never changes
            await asyncio.to_thread(load_cert_chain, ctx, *cert, password=self.identity.key_password)
        return ctx

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    async def _headers(self, extra: Optional[Mapping[str, str]], key: Optional[str]) -> Dict[str, str]:
        try:
            token = await self.identity.token()
        except IdentityError as e:
            if e.status is None or e.status >= 500 or e.status == 429:
                raise Retry(e.detail, status=e.status) from None
            # the problem type rides along (V0683 83-PH: a suspended or revoked agent's refusal is read by its type)
            raise Refused(e.detail, status=e.status, answer={"type": e.error_type} if e.error_type else None) from None
        except KeyUnavailable as e:
            raise Retry(str(e)) from None
        h = {k: v for k, v in (extra or {}).items() if k.lower() not in ("authorization", "idempotency-key")}
        h["Authorization"] = f"Bearer {token}"
        if key:
            h["Idempotency-Key"] = key
        return h

    async def call(self, method: str, path: str, *, json: Any = None, params: Optional[Mapping[str, Any]] = None,
                   idempotency_key: Optional[str] = None, headers: Optional[Mapping[str, str]] = None,
                   dry_run: bool = False) -> httpx.Response:
        m = method.upper()
        if not path.startswith("/"):
            raise PluginError(f"a call names a path on the registry (/api/v1/...), not {path!r}")
        if m not in READS:
            if dry_run:
                raise PluginError(f"a dry run sends nothing: the plugin called {m} {path}")
            if not idempotency_key:
                raise PluginError(f"{m} {path} without the record's key: every write carries its Idempotency-Key")
        url = f"{self.identity.registry}{path}"
        for attempt in (1, 2):
            h = await self._headers(headers, idempotency_key if m not in READS else None)
            try:
                self.calls += 1
                if m not in READS:
                    self.writes += 1
                r = await self._request(m, url, json=json, params=params, headers=h)
            except httpx.TimeoutException as e:
                raise Retry(f"{m} {path}: no answer in time ({type(e).__name__})") from None
            except httpx.HTTPError as e:
                raise Retry(f"{m} {path}: the registry could not be reached ({type(e).__name__})") from None
            except KeyUnavailable as e:
                raise Retry(f"{m} {path}: the proxy's certificate cannot be used now: {e}") from None
            if r.status_code == 401 and attempt == 1:
                self.identity.invalidate()     # a token the registry no longer takes: ask for a new one, once
                continue
            return r
        return r  # pragma: no cover - the loop returns

    async def anonymous(self, method: str, path: str, *, json: Any = None) -> httpx.Response:
        """V0683 83-PH: a call WITHOUT the agent's token, for the one route that takes none: a signed evidence anchor while
        the registry issues the agent no token (POST /api/v1/evidence-anchors). Retry when the registry cannot be
        reached; every answer is returned."""
        m = method.upper()
        if not path.startswith("/"):
            raise PluginError(f"a call names a path on the registry (/api/v1/...), not {path!r}")
        try:
            self.calls += 1
            if m not in READS:
                self.writes += 1
            return await self._request(m, f"{self.identity.registry}{path}", json=json)
        except httpx.TimeoutException as e:
            raise Retry(f"{m} {path}: no answer in time ({type(e).__name__})") from None
        except httpx.HTTPError as e:
            raise Retry(f"{m} {path}: the registry could not be reached ({type(e).__name__})") from None
        except KeyUnavailable as e:
            raise Retry(f"{m} {path}: the proxy's certificate cannot be used now: {e}") from None
