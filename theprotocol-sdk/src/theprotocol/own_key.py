"""What an agent's own key signs for the agent's registry (V0688, RFC 7523): its sign-in, and the proof it is handed over with.

A registry can hold one P-256 key for an agent. From then on that key signs the agent in, instead of its client secret, and it is
the only key that gets a certificate for the agent. The registry is sent the public half and signatures, never the key, which may
live in a file or in a chip (theprotocol.keys):

    from theprotocol import keys, own_key

    key = keys.open_key(pem)
    httpx.post(registry + own_key.HAND_OVER, headers={"Authorization": f"Bearer {token}"},          # once, with the client secret
               json={"proof": own_key.proof(key, registry=registry, agent=did), "client_secret": secret})
    httpx.post(registry + own_key.SIGN_IN, data=own_key.sign_in(key, registry=registry, agent=did))  # answers a token

What the key signs is for one registry, by the address the agent knows it by, is good for LIFE seconds and counts once. A registry
whose clock says another time refuses it and names its own (`registry_time`): sign again for that time. An address is never taken
from an answer: whoever signs for an address somebody else names can be led to sign for another registry.

`tp-proxy register-key` does the first of the two, and a proxy with `identity.sign_in: key` the second.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from datetime import datetime, timezone
from typing import Any, Dict, Mapping, Optional
from urllib.parse import urlsplit

from .keys import ES256, Key, KeyUnavailable

__all__ = ["SIGN_IN", "HAND_OVER", "ASSERTION_TYPE", "LIFE", "key_id", "address", "sign_in", "proof", "registry_time"]

SIGN_IN = "/api/v1/auth/agent/token"
HAND_OVER = "/api/v1/agent/own-key"
ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
#: how long a signed request is good for, in seconds; a registry takes 300 at most
LIFE = 120


def key_id(key: Key) -> str:
    """The key's id, as the registry and the agent's page show it: the first 16 hex characters of its public half's SHA-256."""
    return hashlib.sha256(key.public_raw).hexdigest()[:16]


def address(registry: str) -> str:
    """A registry's address in the one way it is compared: the scheme and the host in small letters, no port where it is the
    scheme's own, no slash at the end."""
    p = urlsplit(registry.strip())
    host = (p.hostname or "").lower()
    if p.scheme not in ("http", "https") or not host:
        raise ValueError(f"not a registry's address: {registry!r}")
    port = "" if p.port in (None, 80 if p.scheme == "http" else 443) else f":{p.port}"
    return f"{p.scheme}://{f'[{host}]' if ':' in host else host}{port}{p.path.rstrip('/')}"


def sign_in(key: Key, *, registry: str, agent: str, at: Optional[float] = None) -> Dict[str, str]:
    """The form that signs the agent (its DID, or its client id) in at the registry's SIGN_IN. `at`: the time it is made at, in
    seconds since 1970, where the box's clock is not the registry's."""
    said = _signed(key, {"typ": "JWT", "kid": key_id(key)}, address(registry) + SIGN_IN, agent, at)
    return {"grant_type": "client_credentials", "client_assertion_type": ASSERTION_TYPE, "client_assertion": said}


def proof(key: Key, *, registry: str, agent: str, at: Optional[float] = None) -> str:
    """The proof that the agent has this key, for the registry's HAND_OVER. It carries the public half and signs nobody in."""
    point = _p256(key).public.public_numbers()
    jwk = {"kty": "EC", "crv": "P-256", "x": _b64(point.x.to_bytes(32, "big")), "y": _b64(point.y.to_bytes(32, "big"))}
    return _signed(key, {"typ": "own-key+jwt", "jwk": jwk}, address(registry) + HAND_OVER, agent, at)


def registry_time(answer: Any) -> Optional[float]:
    """The registry's time, in seconds since 1970, where `answer` (an HTTP answer) refuses a signed request for its time; else None."""
    try:
        error = answer.json()["error"]
        if error["type"] != "signed_request_time":
            return None
        return datetime.strptime(error["context"]["registry_time"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except (ValueError, KeyError, TypeError):
        return None


def _p256(key: Key) -> Key:
    if key.alg != ES256:
        raise KeyUnavailable("an agent's own key is a P-256 key")
    return key


def _signed(key: Key, header: Mapping[str, Any], to: str, agent: str, at: Optional[float]) -> str:
    now = int(time.time() if at is None else at)
    claims = {"iss": agent, "sub": agent, "aud": to, "iat": now, "exp": now + LIFE, "jti": secrets.token_urlsafe(24)}
    said = ".".join(_b64(json.dumps(part, separators=(",", ":")).encode("utf-8")) for part in ({"alg": ES256, **header}, claims))
    return f"{said}.{_b64(_p256(key).sign(said.encode('ascii')))}"


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
