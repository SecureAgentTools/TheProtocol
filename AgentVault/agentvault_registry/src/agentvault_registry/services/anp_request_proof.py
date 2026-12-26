"""V0688 ANP-KEY: the proof a request carries that its sender holds a did:wba name's key (ANP-02 v1.2, RFC 9421 HTTP message signatures).

The registry reads the three headers strictly and takes one shape only:

  Signature-Input: sig1=("@method" "@target-uri" ["@authority"] ["content-digest"]);created=<s>;expires=<s>;nonce="<id>";keyid="<did url>"
  Signature:       sig1=:<base64 of the 64 byte Ed25519 signature>:
  Content-Digest:  sha-256=:<base64>:                     (exactly when the request has a body)

  * one signature, one label; `@method` and `@target-uri` are covered, `@authority` may be, `content-digest` is covered when the request has a
    body and only then; no other component, no other parameter (`tag`, `alg` other than ed25519, ...), no repeated one;
  * `created` is at most 120 s old and at most 30 s ahead, `expires` is not past and at most 300 s after `created`, the nonce is 16 to 64 characters
    of base64url and is kept for 10 minutes: a request is taken once;
  * the target is this registry's own public address (a name from the configuration, never the request's Host header), so a request signed for
    another registry is of no use here.

Nothing here reads a DID document or the database. The key comes from the caller (the document, or the key kept on the row).
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
import time
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional, Sequence, Tuple

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .anp_refusal import AnpRefused
from .ed25519_keys import public_key_accepted

CREATED_MAX_AGE = 120
CREATED_MAX_AHEAD = 30
LIFETIME_MAX = 300
NONCE_KEEP_SECONDS = 600
NONCE_PREFIX = "anp:nonce:"

_COMPONENTS = ("@method", "@target-uri", "@authority", "content-digest")
_LABEL = re.compile(r"[a-z][a-z0-9_-]{0,31}")
_COMPONENT_LIST = re.compile(r'"[@a-z-]{1,32}"(?: "[@a-z-]{1,32}")*')
_PARAMS = re.compile(r';[a-z]{1,16}=(?:\d{1,12}|"[A-Za-z0-9._:%#-]{0,300}")')
_PARAM = re.compile(r';([a-z]{1,16})=(\d{1,12}|"[A-Za-z0-9._:%#-]{0,300}")')
_KEY_ID = re.compile(r"[A-Za-z0-9._:%-]{8,250}#[A-Za-z0-9._:%-]{1,64}")
_NONCE = re.compile(r"[A-Za-z0-9_-]{16,64}")
_SIGNATURE = re.compile(r"([a-z][a-z0-9_-]{0,31})=:([A-Za-z0-9+/]{86}==):")
_DIGEST = re.compile(r"sha-256=:([A-Za-z0-9+/]{43}=):")


@dataclass(frozen=True)
class RequestProof:
    label: str
    params_raw: str                  # the signature parameters exactly as sent: the last line of the signature base
    components: Tuple[str, ...]
    key_id: str
    did: str
    created: int
    expires: int
    nonce: str
    signature: bytes
    digest: Optional[str]            # the Content-Digest header's value, when the request has a body


def content_digest(body: bytes) -> str:
    return "sha-256=:" + base64.b64encode(hashlib.sha256(body).digest()).decode("ascii") + ":"


def _one(values: Sequence[str]) -> str:
    return values[0] if len(values) == 1 else ""


def parse_request_proof(*, signature_input: Sequence[str], signature: Sequence[str], digest: Sequence[str], body: bytes,
                        now: Optional[float] = None) -> RequestProof:
    """The proof of a request, or AnpRefused: 400 for headers this registry does not read, 401 for a proof out of its time."""
    if not signature_input or not signature:
        raise AnpRefused(401, "This registration needs the request signed with Signature-Input and Signature headers (RFC 9421). "
                              "The older DIDWba Authorization header is not taken.")
    raw_input, raw_signature = _one(signature_input), _one(signature)
    if not raw_input or not raw_signature:
        raise AnpRefused(400, "This registration takes one signature only: one Signature-Input and one Signature header.")
    label, sep, rest = raw_input.partition("=")
    if not sep or not _LABEL.fullmatch(label) or not rest.startswith("("):
        raise AnpRefused(400, "The Signature-Input header is not in the form this registry reads.")
    inner, close, params = rest[1:].partition(")")
    if not close or (inner and not _COMPONENT_LIST.fullmatch(inner)) or (params and not re.fullmatch(f"(?:{_PARAMS.pattern})+", params)):
        raise AnpRefused(400, "The Signature-Input header is not in the form this registry reads.")
    components = tuple(part[1:-1] for part in inner.split(" ")) if inner else ()
    has_body = bool(body)
    if (len(set(components)) != len(components) or not set(components) <= set(_COMPONENTS)
            or not {"@method", "@target-uri"} <= set(components) or ("content-digest" in components) != has_body):
        raise AnpRefused(400, "The signature must cover @method and @target-uri (and @authority), and content-digest exactly when the request has a body.")
    found = {}
    for name, value in _PARAM.findall(params):
        if name in found or name not in ("created", "expires", "nonce", "keyid", "alg"):
            raise AnpRefused(400, "The Signature-Input header carries a parameter this registry does not read, or one twice.")
        found[name] = value
    if "alg" in found and found["alg"] != '"ed25519"':
        raise AnpRefused(400, "This registry reads Ed25519 signatures only.")
    for need in ("created", "expires", "nonce", "keyid"):
        if need not in found:
            raise AnpRefused(400, "The signature needs created, expires, nonce and keyid.")
    if not found["created"].isdigit() or not found["expires"].isdigit() or not found["nonce"].startswith('"') or not found["keyid"].startswith('"'):
        raise AnpRefused(400, "The signature's created and expires are seconds and its nonce and keyid are strings.")
    created, expires = int(found["created"]), int(found["expires"])
    nonce, key_id = found["nonce"][1:-1], found["keyid"][1:-1]
    if not _NONCE.fullmatch(nonce):
        raise AnpRefused(400, "The nonce must be 16 to 64 characters of base64url.")
    if not _KEY_ID.fullmatch(key_id) or key_id.count("#") != 1 or not key_id.startswith("did:"):
        raise AnpRefused(400, "The keyid must be a DID URL: the name, a #, and the key's fragment.")
    sig_match = _SIGNATURE.fullmatch(raw_signature)
    if not sig_match or sig_match.group(1) != label:
        raise AnpRefused(400, "The Signature header is not one 64 byte signature under the label of the Signature-Input header.")
    try:
        signature_bytes = base64.b64decode(sig_match.group(2), validate=True)
    except (binascii.Error, ValueError):
        raise AnpRefused(400, "The Signature header is not one 64 byte signature under the label of the Signature-Input header.") from None
    if len(signature_bytes) != 64:
        raise AnpRefused(400, "The Signature header is not one 64 byte signature under the label of the Signature-Input header.")
    digest_value = None
    if has_body:
        digest_value = _one(digest)
        match = _DIGEST.fullmatch(digest_value) if digest_value else None
        if not match or not hmac.compare_digest(digest_value, content_digest(body)):
            raise AnpRefused(401, "The Content-Digest header is missing or is not the SHA-256 of the body.")
    moment = time.time() if now is None else now
    if created > moment + CREATED_MAX_AHEAD or created < moment - CREATED_MAX_AGE:
        raise AnpRefused(401, "The signature's created time is not within the last two minutes.")
    if expires < moment or expires > created + LIFETIME_MAX or expires < created:
        raise AnpRefused(401, "The signature has expired, or lasts longer than five minutes.")
    return RequestProof(label=label, params_raw=rest, components=components, key_id=key_id, did=key_id.split("#")[0],
                        created=created, expires=expires, nonce=nonce, signature=signature_bytes, digest=digest_value)


def signature_base(proof: RequestProof, *, method: str, target_uri: str, authority: str) -> bytes:
    """The text that was signed (RFC 9421 2.5): a line per covered component, then the signature parameters as sent."""
    values = {"@method": method.upper(), "@target-uri": target_uri, "@authority": authority, "content-digest": proof.digest or ""}
    lines = [f'"{name}": {values[name]}' for name in proof.components]
    lines.append(f'"@signature-params": {proof.params_raw}')
    return "\n".join(lines).encode("utf-8")


def signature_holds(proof: RequestProof, public: bytes, *, method: str, targets: Sequence[Tuple[str, str]]) -> bool:
    """True when the key signed this request for one of this registry's own addresses (each a (target uri, authority) pair). A key of small
    order or in a non-canonical form signs nothing."""
    if not public_key_accepted(public):
        return False
    try:
        key = Ed25519PublicKey.from_public_bytes(public)
    except ValueError:
        return False
    for target_uri, authority in targets:
        try:
            key.verify(proof.signature, signature_base(proof, method=method, target_uri=target_uri, authority=authority))
            return True
        except InvalidSignature:
            continue
    return False


# --------------------------------------------------------------------------------------------------------------------------------------
# A request is taken once
# --------------------------------------------------------------------------------------------------------------------------------------

async def _redis():
    from ..background_tasks.leader import get_redis
    return await get_redis()


Claim = Callable[[str, str], Awaitable[None]]


async def claim_nonce(key_id: str, nonce: str) -> None:
    """Take a (keyid, nonce) pair for 10 minutes, or refuse: a replay is a 401. No store to keep it in is a 503: nothing is accepted without one."""
    store = await _redis()
    if store is None:
        raise AnpRefused(503, "This registry cannot keep the record of used request numbers now, so it takes no signed registration now.")
    key = NONCE_PREFIX + hashlib.sha256(f"{key_id}\n{nonce}".encode("utf-8")).hexdigest()
    try:
        taken = await store.set(key, "1", nx=True, ex=NONCE_KEEP_SECONDS)
    except Exception:
        raise AnpRefused(503, "This registry cannot keep the record of used request numbers now, so it takes no signed registration now.") from None
    if not taken:
        raise AnpRefused(401, "This request's nonce has been used: every signed request takes a new one.")
