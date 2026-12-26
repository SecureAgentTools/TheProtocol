"""proxy_fake's registry with the two routes an agent's own key is used at: the sign-in and the hand-over. It reads what the key
signs as strictly as a registry does (one spelling, one address, one time, once) and refuses in a registry's words and form."""
from __future__ import annotations

import base64
import hashlib
import json
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

import proxy_fake as F
from registry_tls import refusal

TOKEN, HAND_OVER = "/api/v1/auth/agent/token", "/api/v1/agent/own-key"
WITH_THE_KEY = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"


class No(Exception):
    def __init__(self, status: int, detail: str, kind: str, **context: Any):
        self.status, self.detail, self.kind, self.context = status, detail, kind, context


def described(public: ec.EllipticCurvePublicKey) -> Dict[str, str]:
    point = public.public_bytes(Encoding.X962, PublicFormat.CompressedPoint)
    return {"alg": "ES256", "key_id": hashlib.sha256(point).hexdigest()[:16], "public_key": base64.b64encode(point).decode()}


def unpadded(part: str) -> bytes:
    raw = base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
    if base64.urlsafe_b64encode(raw).rstrip(b"=").decode() != part:
        raise No(400, "The signed request cannot be read.", "signed_request_form")
    return raw


def read(statement: str) -> Tuple[Dict[str, Any], Dict[str, Any], Any]:
    """(header, claims, whether this public key signed it) of a compact JWS."""
    head, body, tail = statement.split(".")
    signature = unpadded(tail)
    if len(statement) > 4096 or len(signature) != 64:
        raise No(400, "The signed request cannot be read.", "signed_request_form")

    def by(public: ec.EllipticCurvePublicKey) -> bool:
        der = encode_dss_signature(*(int.from_bytes(half, "big") for half in (signature[:32], signature[32:])))
        try:
            public.verify(der, f"{head}.{body}".encode(), ec.ECDSA(hashes.SHA256()))
        except InvalidSignature:
            return False
        return True
    return json.loads(unpadded(head)), json.loads(unpadded(body)), by


class KeyRegistry(F.FakeRegistry):
    """`key` is the public half it holds for the agent, `signed_in` whether the agent signed in with it, `secret_off` whether the
    owner switched the client secret off, `older` a release that knows nothing of it. `forms` holds every sign-in as it was sent."""

    def __init__(self, *, address: str = "https://registry.test", **kw: Any):
        super().__init__(**kw)
        self.address = address
        self.key: Optional[ec.EllipticCurvePublicKey] = None
        self.released: List[str] = []
        self.used: List[str] = []
        self.signed_in = self.secret_off = self.older = False
        self.state: Optional[str] = None                # "suspended", "revoked"
        self.forms: List[Dict[str, str]] = []
        self.handed: List[Dict[str, Any]] = []
        self.answers: List[int] = []

    def hold(self, private: Any) -> None:
        self.key = private.public_key()

    def release(self) -> None:
        self.released.append(described(self.key)["key_id"])
        self.key = None
        self.tokens.clear()

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        form = dict(urllib.parse.parse_qsl(request.content.decode())) if path == TOKEN else {}
        if path == TOKEN:
            self.forms.append(form)
            if self.secret_off:
                self.client_secret = "of nobody"
        if path != HAND_OVER and "client_assertion" not in form:
            return super().handle(request)
        self.calls.append({"method": request.method, "path": path, "key": None, "auth": request.headers.get("authorization", "")})
        try:
            answer = self._hand_over(request) if path == HAND_OVER else self._sign_in(form)
        except No as no:
            answer = httpx.Response(no.status, json=refusal(path, no.detail, no.kind, no.context, status=no.status))
        self.answers.append(answer.status_code)
        return answer

    def _in_time_and_here(self, claims: Dict[str, Any], path: str, status: int) -> None:
        if claims["aud"] != self.address + path:
            raise No(status, f"The signed request is for another address (aud) than this registry's, which is {self.address}{path}: sign "
                             f"in at the registry the agent belongs to, by this address.", "signed_request_address")
        now = self.clock()
        here = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if claims["iat"] > now + 60 or claims["exp"] <= now or not claims["iat"] < claims["exp"] <= claims["iat"] + 300:
            raise No(status, f"The time of the signed request is refused: by this registry's clock it is {here}.", "signed_request_time",
                     registry_time=here)

    def _sign_in(self, form: Dict[str, str]) -> httpx.Response:
        if self.older:
            raise No(422, "String should match pattern '^password$'", "validation_error")
        if form.get("client_assertion_type") != WITH_THE_KEY or form.get("grant_type") != "client_credentials" or len(form) != 3:
            raise No(400, "A sign-in with the agent's own key sends client_assertion and client_assertion_type.", "signed_request_form")
        header, claims, by = read(form["client_assertion"])
        if header.get("alg") != "ES256" or header.get("typ") != "JWT" or set(header) != {"alg", "typ", "kid"}:
            raise No(400, "The signed request says it is something else (typ).", "signed_request_form")
        if header["kid"] in self.released:
            raise No(401, f"The owner of this agent released its key {header['kid']}.", "own_key_released", key_id=header["kid"])
        if self.key is None or header["kid"] != described(self.key)["key_id"] or not by(self.key):
            raise No(401, "Invalid client credentials", "unauthorized")
        if {claims["iss"], claims["sub"]} - {self.did, self.client_id}:
            raise No(401, "The signed request does not name one agent.", "signed_request_names")
        self._in_time_and_here(claims, TOKEN, 401)
        if self.state:
            raise No(403, f"This agent is {self.state}.", f"agent_{self.state}")
        if claims["jti"] in self.used:
            raise No(401, "This signed request was used before.", "signed_request_used")
        self.used.append(claims["jti"])
        self.signed_in = True
        return self.token()

    def token(self) -> httpx.Response:
        exp = self.clock() + self.token_ttl
        tok = F.jwt({"sub": self.did, "exp": exp, "n": len(self.forms)})
        self.tokens[tok] = exp
        return httpx.Response(200, json={"access_token": tok, "token_type": "bearer"})

    def _hand_over(self, request: httpx.Request) -> httpx.Response:
        if self.older:
            raise No(404, "Not Found", "not_found")
        if not self._authorized(request):
            raise No(401, "Could not validate credentials", "unauthorized")
        body = json.loads(request.content)
        self.handed.append(body)
        if body["client_secret"] != self.client_secret:
            raise No(403, "The client secret is not this agent's of today.", "forbidden")
        header, claims, by = read(body["proof"])
        jwk = header.get("jwk") or {}
        if header.get("typ") != "own-key+jwt" or set(header) != {"alg", "typ", "jwk"} or set(jwk) != {"kty", "crv", "x", "y"}:
            raise No(400, "The signed request carries no P-256 public key.", "signed_request_form")
        public = ec.EllipticCurvePublicNumbers(*(int.from_bytes(unpadded(jwk[half]), "big") for half in "xy"), ec.SECP256R1()).public_key()
        if not by(public):
            raise No(400, "The signature does not hold under the key the signed request carries.", "signed_request_signature")
        self._in_time_and_here(claims, HAND_OVER, 400)
        new = described(public)
        if new["key_id"] in self.released:
            raise No(409, f"The owner of this agent released its key {new['key_id']}.", "own_key_released", key_id=new["key_id"])
        held = described(self.key)["key_id"] if self.key is not None else None
        if held not in (None, new["key_id"]):
            raise No(409, f"This registry holds this agent's own key, {held}, and no other.", "own_key_held", key_id=held)
        self.key = public
        return httpx.Response(200 if held else 201, json={"agent_did": self.did, "client_secret_off_at": None, "own_key": {
            **new, "held_at": "2026-12-20T12:00:00+00:00", "signed_in_at": None}})
