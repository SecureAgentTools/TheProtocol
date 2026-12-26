"""The proxy's agent identity: its token, kept fresh, and optionally its IRONHAND SVID.

The token comes from POST /api/v1/auth/agent/token and is renewed before it expires, or at once after a 401. What the agent signs
in with, the spec says (`identity.sign_in`):

- `secret`, when it says nothing: the agent's client id and client secret. They are the Agent Forge starter's (`.env` names the
  agent and its registry, `.env.secret` holds CLIENT_ID and CLIENT_SECRET), the spec names them by reference, and they are sent
  form-encoded: username = the client id, password = the client secret.
- `key` (V0688 87-KS): a statement the agent's own key signs (theprotocol.own_key). The agent has handed that key over to its
  registry before (`hand_over`, `tp-proxy register-key`). The client secret is never sent then, whatever the registry answers.

With `identity.mtls.enabled`, the proxy also holds an X509-SVID (POST /api/v1/agent/enable-mtls, the SDK's IronhandClient) and
renews it before it expires by calling enable-mtls again, each time with a token that is still valid.

`identity.private_key` is the agent's own key, one for both: it signs the agent in, and the certificate is for it. The registry
never sees it, and it may live in a TPM or a hardware token (theprotocol.keys). It is opened for each use and let go of again,
because a chip has little room.

V0683 83-PH: every answer of the token route (a refusal too) also measures the proxy's clock against the registry's: its
Date header, which has a resolution of one second, against the middle of the request on the proxy's clock. `clock` holds
the last measurement {offset_ms (the registry's clock minus the proxy's), rtt_ms, measured_at}, and `on_clock` is called
with each one.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

import httpx

from .. import keys, own_key

log = logging.getLogger("theprotocol.proxy.identity")

TOKEN_PATH = own_key.SIGN_IN
#: renew the token this many seconds before its exp
RENEW_MARGIN_S = 120.0
#: said beside what a registry answers that has no such route, or reads no such form
OLDER = "a sign-in with the agent's own key takes a registry from V0688 on: "


class IdentityError(RuntimeError):
    """The registry did not issue the proxy a token; `status` is its HTTP status (None: it could not be reached), and
    `error_type` the problem type its answer named (RFC 7807 `type`; None when it named none)."""

    def __init__(self, detail: str, status: Optional[int] = None, error_type: Optional[str] = None):
        self.detail, self.status, self.error_type = detail, status, error_type
        super().__init__(detail)


def problem_type(r: Any) -> Optional[str]:
    """The problem type an answer names (its RFC 7807 `type`), or None. A client reads a refusal by its type, never by
    the text of its detail."""
    try:
        doc = r.json()
    except ValueError:
        return None
    t = doc.get("type") if isinstance(doc, dict) else None
    return t if isinstance(t, str) and t else None


def token_claims(token: str) -> Dict[str, Any]:
    """A JWT's claims, read without checking the signature (the registry checks it; the proxy only reads exp and sub)."""
    try:
        part = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError):
        return {}


def _detail(r: httpx.Response) -> str:
    try:
        body = r.json()
    except ValueError:
        return r.text[:200]
    d = body.get("detail") if isinstance(body, dict) else body
    return d if isinstance(d, str) else json.dumps(d, default=str)[:200]


class Identity:
    """One agent's token (and SVID) for the proxy's calls."""

    def __init__(self, registry: str, agent_did: str, client_id: Optional[str] = None, client_secret: Optional[str] = None, *,
                 mtls_dir: Optional[str] = None, transport: Optional[httpx.AsyncBaseTransport] = None,
                 clock: Callable[[], float] = time.time, timeout: float = 20.0,
                 private_key: Optional[str] = None, key_password: Optional[str] = None, sign_in: str = "secret"):
        self.registry = registry.rstrip("/")
        self.agent_did = agent_did
        self.sign_in = sign_in                          # what signs the agent in: "secret" or "key"
        self._client_id = client_id
        self._client_secret = client_secret
        self._transport = transport
        self._clock = clock
        self._timeout = timeout
        self._token: Optional[str] = None
        self._exp: float = 0.0
        self._ahead = 0.0        # the registry's clock minus ours, once it has refused a statement for its time
        self._lock = asyncio.Lock()
        self.mtls_dir = mtls_dir
        # the agent's own private key (a PEM that holds it, or names it in a chip), or None: the registry makes the pair
        self._private_key, self.key_password = private_key, key_password
        self._iron = None
        self.issued = 0          # tokens issued in this process (the metrics read it)
        self.last_error: Optional[str] = None
        self.last_error_type: Optional[str] = None      # the problem type of the last refusal (V0683 83-PH)
        # V0683 83-PH: the last measurement of the registry's clock against the proxy's, and who hears of each one
        self.clock: Optional[Dict[str, Any]] = None
        self.on_clock: Optional[Callable[[Dict[str, Any]], None]] = None

    @classmethod
    def of(cls, spec: Any, *, mtls: bool = False, **kw: Any) -> "Identity":
        """The identity a spec names. Its references are read here, and only those that are used: the client id and secret, or the
        agent's own key; and with `mtls` (a proxy that runs) the key for the certificate too, where the spec turns that on."""
        i, cert = spec.identity, spec.identity.get("mtls") or {}
        by_key = i.get("sign_in") == "key"
        if mtls and cert.get("enabled"):
            kw["mtls_dir"] = str(Path(spec.base or ".") / (cert.get("dir") or "certs"))
        if by_key or "mtls_dir" in kw:
            spec.use_keys()
            kw.update({name: spec.value(i.get(name)) for name in ("private_key", "key_password")})
        if not by_key:
            kw.update({name: spec.value(i[name]) for name in ("client_id", "client_secret")})
        return cls(spec.registry, spec.value(i["agent_did"]), sign_in="key" if by_key else "secret", **kw)

    # ── the token ─────────────────────────────────────────────────────────────────────────────────────────────────

    def secrets(self) -> Tuple[str, ...]:
        """The values the log redactor must never print."""
        return tuple(v for v in (self._client_secret, self._token, self._private_key, self.key_password) if v)

    def invalidate(self) -> None:
        """Forget the token (the registry answered 401): the next call asks for a new one."""
        self._token, self._exp = None, 0.0

    async def token(self) -> str:
        """A token valid for at least RENEW_MARGIN_S more seconds (or one just issued)."""
        if self._token and self._clock() < self._exp - RENEW_MARGIN_S:
            return self._token
        async with self._lock:
            if self._token and self._clock() < self._exp - RENEW_MARGIN_S:
                return self._token
            if self.sign_in == "key":
                r = await self._signed(TOKEN_PATH, lambda key, at: {"data": own_key.sign_in(
                    key, registry=self.registry, agent=self.agent_did, at=at)})
            else:
                r = await self._post(TOKEN_PATH, data={"username": self._client_id, "password": self._client_secret})
            if r.status_code != 200:
                older = OLDER if self.sign_in == "key" and r.status_code == 422 else ""
                raise self._refused(f"the registry refused the proxy's credentials (HTTP {r.status_code}): {older}{_detail(r)}", r)
            token = (r.json() or {}).get("access_token") or ""
            claims = token_claims(token)
            sub = claims.get("sub") or claims.get("agent_did")
            if self.agent_did and sub and sub != self.agent_did:
                raise self._refused(f"the credentials are {sub}'s, not {self.agent_did}'s", r)
            exp = claims.get("exp")
            # by our clock; a token without a readable exp is used for five minutes, then asked for again
            self._exp = float(exp) - self._ahead if isinstance(exp, (int, float)) else self._clock() + 300 + RENEW_MARGIN_S
            self._token = token
            self.issued += 1
            self.last_error = None
            self.last_error_type = None
            return token

    async def hand_over(self) -> Dict[str, Any]:
        """Hand the agent's own key over to its registry, with the proof that the agent has it. It takes the agent's token and its
        client secret, so it is asked of an identity that signs in with the secret and has a key; from then on it signs in with that
        key, which this does once: its owner can switch the client secret off after it. Answers what the registry holds."""
        token = await self.token()
        r = await self._signed(own_key.HAND_OVER, lambda key, at: {
            "headers": {"Authorization": f"Bearer {token}"},
            "json": {"proof": own_key.proof(key, registry=self.registry, agent=self.agent_did, at=at), "client_secret": self._client_secret}})
        if r.status_code not in (200, 201):
            older = OLDER if r.status_code in (404, 405) else ""
            raise self._refused(f"the registry did not take the agent's own key (HTTP {r.status_code}): {older}{_detail(r)}", r)
        self.sign_in = "key"
        self.invalidate()
        await self.token()
        return r.json()

    async def _signed(self, path: str, request: Callable[[keys.Key, float], Dict[str, Any]]) -> httpx.Response:
        """POST what the agent's own key signs: `request` makes it, with the key and for a time. A registry that refuses it for its
        time says its own, and is sent a new one for that time, once; every later one is made for the registry's time too."""
        async def send() -> httpx.Response:
            def made() -> Dict[str, Any]:
                return request(keys.open_key(self._private_key or "", self.key_password), self._clock() + self._ahead)
            try:
                ready = await asyncio.to_thread(made)   # a chip takes its time
            except keys.KeyUnavailable as e:            # this is no answer of the registry's, and the chip may be back in a moment
                self.last_error, self.last_error_type = f"the agent's own key cannot be used: {e}", None
                raise keys.KeyUnavailable(self.last_error) from None
            return await self._post(path, **ready)
        r = await send()
        told = own_key.registry_time(r)
        if told is None:
            return r
        self._ahead = told - self._clock()
        return await send()

    async def _post(self, path: str, **kw: Any) -> httpx.Response:
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout) as http:
                sent = self._clock()
                r = await http.post(f"{self.registry}{path}", **kw)
                self._measure(r, sent, self._clock())
                return r
        except httpx.HTTPError as e:
            raise self._refused(f"the registry could not be reached: {type(e).__name__}") from None

    def _refused(self, why: str, r: Optional[httpx.Response] = None) -> IdentityError:
        """Why there is no token, kept for whoever reads the status; the error to raise."""
        self.last_error, self.last_error_type = why, problem_type(r) if r is not None else None
        return IdentityError(why, r.status_code if r is not None else None, self.last_error_type)

    def _measure(self, r: httpx.Response, sent: float, answered: float) -> None:
        """The registry's clock minus the proxy's, from the answer's Date header (whole seconds: its middle is taken)
        against the middle of the request. An answer without a readable Date measures nothing."""
        try:
            at = parsedate_to_datetime(r.headers.get("date") or "")
        except (TypeError, ValueError, IndexError):
            return
        if at is None or at.tzinfo is None or answered < sent:
            return
        self.clock = {"offset_ms": int(round((at.timestamp() + 0.5 - (sent + answered) / 2.0) * 1000.0)),
                      "rtt_ms": int(round((answered - sent) * 1000.0)), "measured_at": answered}
        if self.on_clock is not None:
            try:
                self.on_clock(dict(self.clock))
            except Exception:  # noqa: BLE001 - a listener never stops a token
                log.exception("the clock listener failed")

    # ── IRONHAND (optional) ───────────────────────────────────────────────────────────────────────────────────────

    @property
    def own_key(self) -> Optional[str]:
        """Where the agent's own key is ("file", "tpm2", "pkcs11"); None when it has none."""
        return keys.kind_of(self._private_key) if self._private_key else None

    @property
    def iron(self):
        if self._iron is None and self.mtls_dir:
            from ..mtls import IronhandClient
            self._iron = IronhandClient(self.registry, cert_dir=self.mtls_dir, transport=self._transport,
                                        private_key=self._private_key, key_password=self.key_password)
        return self._iron

    def svid(self) -> Optional[Any]:
        """The enrollment whose certificate is on disk now (each renewal is another one); None without one."""
        last = getattr(self.iron, "last_enrollment", None)
        return last if last is not None and last.has_files else None

    def client_cert(self) -> Optional[Tuple[str, str]]:
        """(svid.pem, key.pem) once an inline SVID is on disk; None otherwise."""
        return (self.iron.svid_path, self.iron.key_path) if self.svid() is not None else None

    async def ensure_svid(self) -> Optional[Any]:
        """Enroll, or renew the SVID once it is inside its margin (a no-op otherwise, and without IRONHAND)."""
        if self.iron is None:
            return None
        return await self.iron.ensure_fresh(await self.token())

    def start_svid_renewal(self, *, check_interval: float = 60.0) -> Optional["asyncio.Task"]:
        """Keep the SVID fresh until cancelled, asking for the current token on every renewal."""
        if self.iron is None:
            return None

        def failed(why: Exception) -> None:
            if getattr(why, "status_code", None) == 401:
                self.invalidate()                       # the registry has ended this token: the next try signs in again
            log.warning("the certificate is not renewed yet (it is asked for again each minute): %s", why)
        return self.iron.start_auto_rotate(self.token, check_interval=check_interval, on_error=failed)
