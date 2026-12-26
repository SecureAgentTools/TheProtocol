"""V0688 87-KS: an agent signs in with its own key instead of its client secret (RFC 7523, at the agent token route).

The agent signs a short statement with the key this registry holds for it (services/agent_own_key): a JWS with ES256. It says who
signs in (iss and sub: the agent's DID or its client id), which registry it is for (aud: this registry's own token address),
when it was made and when it ends (iat and exp, at most LIFE seconds apart), and it has an id of its own (jti). It is checked in
this order:

1. its form, then the key and the signature. An agent nobody knows, one without a held key and a statement another key signed get
   one and the same answer, the one a wrong client secret gets: nobody learns from it which agents there are;
2. what only the holder of the key can be told: that the agent's owner released the key, that the statement names two agents,
   that it is for another address, that its time is wrong. That answer carries this registry's time, so a box whose clock is off
   can sign again. It never carries an address to sign for: a signer that followed it could be led to sign for another registry;
3. the agent's state, in the words a right client secret gets;
4. that it was not used before. Its id is kept in the database until after its end, so one statement counts once, with several
   workers and after a restart too.

`proof` reads the statement an agent hands its key over with. It has the same form, is signed by the key it carries (jwk), and is
told apart by its type (own-key+jwt) and by the address it is for (the own-key route): neither can be used as the other.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import time
from typing import Any, Dict, NamedTuple, Optional, Tuple
from urllib.parse import parse_qsl

from sqlalchemy import text

from agentvault_registry.core.public_url import own_addresses
from agentvault_registry.core.typed_refusal import TypedRefusal
from agentvault_registry.services import agent_own_key

ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
SIGN_IN = "/api/v1/auth/agent/token"
OWN_KEY = "/api/v1/agent/own-key"
LIFE = 300              # seconds a statement may live, from iat to exp
AHEAD = 60              # seconds the agent's clock may be ahead of this registry's
KEPT_AFTER = 600        # seconds a used statement is remembered after its end
MAX_CHARS = 4096
_SIGN_IN_TYPES = ("", "jwt", "client-authentication+jwt")
_PROOF_TYPES = ("own-key+jwt",)
_FIELDS = ("client_assertion", "client_assertion_type", "client_id", "grant_type")


class Statement(NamedTuple):
    header: Dict[str, Any]
    claims: Dict[str, Any]
    signed: bytes
    signature: bytes

    def by(self, public: Any) -> bool:
        """Whether this P-256 key signed it."""
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
        r, s = int.from_bytes(self.signature[:32], "big"), int.from_bytes(self.signature[32:], "big")
        try:
            public.verify(encode_dss_signature(r, s), self.signed, ec.ECDSA(hashes.SHA256()))
        except InvalidSignature:
            return False
        return True


def _refused(status: int, kind: str, why: str, **context: Any) -> TypedRefusal:
    e = TypedRefusal(status, why, kind, headers={"WWW-Authenticate": "Bearer"} if status == 401 else None)
    if context:
        e.context = context
    return e


def _now() -> float:
    return time.time()


def _utc(at: float) -> dt.datetime:
    return dt.datetime.fromtimestamp(at, dt.timezone.utc)


def _base64url(part: str) -> bytes:
    """Strict: the one spelling of these bytes, in this alphabet and without padding."""
    raw = base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
    if base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii") != part:
        raise ValueError("not base64url in its one spelling")
    return raw


def _object(raw: bytes) -> Dict[str, Any]:
    def once(pairs: Any) -> Dict[str, Any]:
        found = dict(pairs)
        if len(found) != len(pairs):
            raise ValueError("a name twice")
        return found

    def no_number(word: str) -> Any:
        raise ValueError(word)
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=once, parse_constant=no_number)
    if not isinstance(value, dict):
        raise ValueError("not an object")
    return value


def _read(raw: Any, types: Tuple[str, ...]) -> Statement:
    """The statement in a compact JWS, or a 400: one this registry would not look at any further."""
    what = f"The signed request cannot be read: it is one JWS of at most {MAX_CHARS} characters, signed with ES256"
    if not isinstance(raw, str) or len(raw) > MAX_CHARS or raw.count(".") != 2:
        raise _refused(400, "signed_request_form", what + ".")
    try:
        head, body, tail = raw.split(".")
        header, claims, signature = _object(_base64url(head)), _object(_base64url(body)), _base64url(tail)
    except ValueError:
        raise _refused(400, "signed_request_form", what + ".") from None
    if header.get("alg") != "ES256" or "crit" in header or len(signature) != 64:
        raise _refused(400, "signed_request_form", what + ", and its header asks for nothing else.")
    if str(header.get("typ") or "").lower().removeprefix("application/") not in types:
        raise _refused(400, "signed_request_form", "The signed request says it is something else (typ): here it is "
                                                   f"{types[-1]}.")
    return Statement(header, claims, f"{head}.{body}".encode("ascii"), signature)


def _name(value: Any) -> Optional[str]:
    return value if isinstance(value, str) and 0 < len(value) <= 255 and value.isascii() and value.isprintable() else None


def _seconds(value: Any) -> Optional[float]:
    return float(value) if isinstance(value, (int, float)) and abs(value) < 10 ** 12 else None


def _is_meant_here(claims: Dict[str, Any], path: str, status: int) -> None:
    """aud, against the addresses this registry's own settings name. The refusal says the right one in words, for a person."""
    own = own_addresses(path)
    if not own:
        raise _refused(503, "registry_address_missing", "This registry does not know its own address, so it can take no signed "
                                                        "request: the person who runs it sets PUBLIC_URL.")
    aud = claims.get("aud")
    if isinstance(aud, list) and len(aud) == 1:
        aud = aud[0]
    if aud not in own:
        raise _refused(status, "signed_request_address", f"The signed request is for another address (aud) than this registry's, "
                                                         f"which is {own[0]}: sign in at the registry the agent belongs to, by "
                                                         f"this address.")


def _is_in_time(claims: Dict[str, Any], now: float, status: int) -> None:
    made, ends, here = _seconds(claims.get("iat")), _seconds(claims.get("exp")), _utc(now).strftime("%Y-%m-%dT%H:%M:%SZ")
    begins = _seconds(claims["nbf"]) if "nbf" in claims else made
    if None in (made, ends, begins) or not made < ends <= made + LIFE:
        why = f"it says when it was made (iat) and when it ends (exp), in seconds since 1970, at most {LIFE} seconds apart"
    elif max(made, begins) > now + AHEAD:
        why = f"it is from the future: by this registry's clock it is {here}"
    elif ends <= now:
        why = f"it has run out: by this registry's clock it is {here}"
    else:
        return
    raise _refused(status, "signed_request_time", f"The time of the signed request is refused: {why}.", registry_time=here)


async def _count(db: Any, did: str, claims: Dict[str, Any], now: float) -> None:
    """Write the statement down as used, in the caller's transaction, or refuse it: it was used before."""
    jti = _name(claims.get("jti"))
    if jti is None:
        raise _refused(401, "signed_request_used", "The signed request has no id of its own (jti), so it could be used twice: give "
                                                   "each one a new id, of at most 255 characters.")
    await db.execute(text(
        "DELETE FROM agent_sign_in_requests WHERE agent_did = :d AND jti_hash IN (SELECT jti_hash FROM agent_sign_in_requests "
        "WHERE agent_did = :d AND until < :t FOR UPDATE SKIP LOCKED)"), {"d": did, "t": _utc(now)})
    new = await db.execute(text(
        "INSERT INTO agent_sign_in_requests (agent_did, jti_hash, until) VALUES (:d, :j, :u) ON CONFLICT DO NOTHING RETURNING 1"),
        {"d": did, "j": hashlib.sha256(jti.encode("ascii")).hexdigest(), "u": _utc(float(claims["exp"]) + KEPT_AFTER)})
    if new.first() is None:
        raise _refused(401, "signed_request_used", "This signed request was used before: each one counts once, so sign a new one.")


async def form(request: Any) -> Optional[Dict[str, str]]:
    """The fields of a signed sign-in, or None for every other request, which is left as it is: one that is no urlencoded form,
    has no client_assertion, or sends a password (the client secret) as well."""
    kind = (request.headers.get("content-type") or "").partition(";")[0].strip().lower()
    if kind != "application/x-www-form-urlencoded":
        return None
    body = await request.body()
    if b"client_assertion" not in body:
        return None
    try:
        sent = parse_qsl(body.decode("utf-8"), keep_blank_values=True, max_num_fields=100)
    except ValueError:
        return None
    names = [name for name, _ in sent]
    if "password" in names or not {"client_assertion", "client_assertion_type"} & set(names):
        return None
    if any(names.count(name) > 1 for name in _FIELDS):
        raise _refused(400, "signed_request_form", "The sign-in form holds a field twice.")
    fields = {name: value for name, value in sent if name in _FIELDS}
    if fields.get("client_assertion_type") != ASSERTION_TYPE or fields.get("grant_type", "client_credentials") != "client_credentials":
        raise _refused(400, "signed_request_form", f"A sign-in with the agent's own key sends client_assertion (the signed request) "
                                                   f"and client_assertion_type, which is {ASSERTION_TYPE}; grant_type, when it is "
                                                   f"sent, is client_credentials.")
    return fields


async def sign_in(db: Any, fields: Dict[str, str]) -> Tuple[Any, str]:
    """(agent, "ok"), or (None, why) with the reasons of crud/agent.agent_credentials_status: "invalid", "suspended", "revoked", "no_sign_in".
    What only the holder of the key may be told is raised (typed, 401). The use is committed before the agent is answered."""
    from agentvault_registry.crud import agent as agent_crud
    from agentvault_registry.identifiers import no_sign_in
    from agentvault_registry.services import act_words, agent_certificate
    s = _read(fields.get("client_assertion"), _SIGN_IN_TYPES)
    sub, kid, now = _name(s.claims.get("sub")), s.header.get("kid"), _now()
    if sub is None or (kid is not None and _name(kid) is None):
        return None, "invalid"
    by = agent_crud.get_agent_by_did if sub.startswith("did:") else agent_crud.get_agent_by_client_id
    agent = await by(db, sub)
    key = await agent_own_key.for_sign_in(db, agent.did, kid) if agent is not None else None
    if key is None or not s.by(agent_certificate.named(key.public_key)):
        return None, "invalid"
    if key.ended_at is not None:
        raise agent_own_key.KeyReleased(key.key_id, 401)
    if any(name not in (agent.did, agent.client_id) for name in (s.claims.get("iss"), fields.get("client_id", sub))):
        raise _refused(401, "signed_request_names", "The signed request does not name one agent: iss, sub and client_id are each "
                                                    "this agent's DID or its client id of today.")
    _is_meant_here(s.claims, SIGN_IN, 401)
    _is_in_time(s.claims, now, 401)
    if agent.status in ("suspended", "revoked"):
        return None, agent.status
    if no_sign_in(agent):
        return None, "no_sign_in"
    await _count(db, agent.did, s.claims, now)
    first = await agent_own_key.signed_in(db, key.id, _utc(now))
    if first is None:
        raise agent_own_key.KeyReleased(key.key_id, 401)
    if first:
        act_words.keep(db, action="own_key.first_sign_in", actor=("agent", agent.did), target_type="agent", target_id=agent.did,
                       words={}, key_id=key.key_id)
    await db.commit()
    await agent_crud.update_agent_last_active(db, agent.id)
    return agent, "ok"


def proof(raw: Any, agent: Any) -> Any:
    """The public key this agent hands over, once the statement proves that the agent has it; else a typed 400."""
    from cryptography.hazmat.primitives.asymmetric import ec
    s = _read(raw, _PROOF_TYPES)
    jwk = s.header.get("jwk")
    try:
        if not isinstance(jwk, dict) or set(jwk) != {"kty", "crv", "x", "y"} or (jwk["kty"], jwk["crv"]) != ("EC", "P-256"):
            raise ValueError("another key")
        x, y = (_base64url(jwk[part]) for part in ("x", "y"))
        if (len(x), len(y)) != (32, 32):
            raise ValueError("another length")
        public = ec.EllipticCurvePublicNumbers(int.from_bytes(x, "big"), int.from_bytes(y, "big"), ec.SECP256R1()).public_key()
    except (ValueError, TypeError):
        raise _refused(400, "signed_request_form", "The signed request carries no P-256 public key: its header has jwk with kty, "
                                                   "crv, x and y, and nothing more. A private key never leaves the agent.") from None
    if not s.by(public):
        raise _refused(400, "signed_request_signature", "The signature does not hold under the key the signed request carries.")
    if any(s.claims.get(name) not in (agent.did, agent.client_id) for name in ("iss", "sub")):
        raise _refused(400, "signed_request_names", "The signed request names another agent: iss and sub are each the DID or the "
                                                    "client id of the agent that is signed in here.")
    _is_meant_here(s.claims, OWN_KEY, 400)
    _is_in_time(s.claims, _now(), 400)
    return public
