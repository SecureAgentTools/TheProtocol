"""V0688 ANP-KEY: what a DID document must say for the key of a request to count (ANP-03, ANP-02).

The registry reads the document as plain JSON. It never runs a JSON-LD processor: a processor fetches the remote contexts a document names, which
would be a second request outside the guards of did_document_fetch. `@context` is only read as text and never dereferenced.

What is accepted, and nothing wider:
  * the document's `id` is the name; it is not deactivated; a duplicate key anywhere in it refuses it;
  * the key of the request is a verification method of the document that its `authentication` lists, controlled by the name, and an Ed25519 key
    (a `Multikey` / `Ed25519VerificationKey2020` with `publicKeyMultibase`, or a JWK of type OKP/Ed25519). The ANP text names no other algorithm for
    a request; its secp256k1 form (`k1_`) is an optional extension this registry does not take;
  * for an `e1_` name (ANP-03 2.2.2, 2.5.2) the name is bound to a key: the request's key must be the one whose RFC 7638 thumbprint is the
    `e1_` segment, and the document's own `proof` (DataIntegrityProof, eddsa-jcs-2022, assertionMethod) must verify under that key. Other names
    are bound by the host's TLS alone, as in did:web.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .anp_refusal import AnpRefused
from .did_document_fetch import WbaName
from .ed25519_keys import public_key_accepted

DID_CONTEXT = "https://www.w3.org/ns/did/v1"
_MULTIBASE_TYPES = frozenset({"Multikey", "Ed25519VerificationKey2020"})
_JWK_TYPES = frozenset({"JsonWebKey", "JsonWebKey2020", "Ed25519VerificationKey2018"})
_ED25519_MULTICODEC = b"\xed\x01"

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_B58_INDEX = {c: i for i, c in enumerate(_B58)}


def b58decode(text: str) -> bytes:
    """Base58 (the Bitcoin alphabet) as multibase's `z` uses it. ValueError on a character outside it."""
    number = 0
    for char in text:
        if char not in _B58_INDEX:
            raise ValueError("not base58")
        number = number * 58 + _B58_INDEX[char]
    padding = len(text) - len(text.lstrip("1"))
    body = number.to_bytes((number.bit_length() + 7) // 8, "big") if number else b""
    return b"\x00" * padding + body


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def b64url_decode(text: str) -> bytes:
    if not isinstance(text, str) or not text.isascii():
        raise ValueError("not base64url")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


# --------------------------------------------------------------------------------------------------------------------------------------
# Canonical JSON (RFC 8785) for the values a DID document holds: strings, integers, booleans, null, lists and objects. A float is refused.
# --------------------------------------------------------------------------------------------------------------------------------------

_MAX_DEPTH = 64
_MAX_SAFE_INT = 2 ** 53 - 1


def canonical_json(value: Any) -> bytes:
    parts: List[str] = []

    def write_value(item: Any, depth: int) -> None:
        if depth > _MAX_DEPTH:
            raise ValueError("too deep")
        if item is None:
            parts.append("null")
        elif item is True:
            parts.append("true")
        elif item is False:
            parts.append("false")
        elif isinstance(item, int):
            if abs(item) > _MAX_SAFE_INT:
                raise ValueError("integer beyond the exact range")
            parts.append(str(item))
        elif isinstance(item, str):
            item.encode("utf-8")  # a lone surrogate raises here
            parts.append(json.dumps(item, ensure_ascii=False))
        elif isinstance(item, list):
            parts.append("[")
            for index, element in enumerate(item):
                if index:
                    parts.append(",")
                write_value(element, depth + 1)
            parts.append("]")
        elif isinstance(item, dict):
            parts.append("{")
            for index, key in enumerate(sorted(item, key=lambda k: k.encode("utf-16-be"))):
                if index:
                    parts.append(",")
                write_value(key, depth + 1)
                parts.append(":")
                write_value(item[key], depth + 1)
            parts.append("}")
        else:
            raise ValueError("a value JSON canonicalization does not cover here")

    write_value(value, 0)
    return "".join(parts).encode("utf-8")


# --------------------------------------------------------------------------------------------------------------------------------------
# The document
# --------------------------------------------------------------------------------------------------------------------------------------

def _no_duplicates(pairs):
    found: Dict[str, Any] = {}
    for key, value in pairs:
        if key in found:
            raise ValueError("duplicate key")
        found[key] = value
    return found


def _no_constant(_name):
    raise ValueError("not JSON")


def parse_document(raw: bytes) -> Dict[str, Any]:
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_duplicates, parse_constant=_no_constant)
    except (ValueError, RecursionError):
        raise AnpRefused(422, "The DID document of this name is not JSON this registry can read.") from None
    if not isinstance(doc, dict):
        raise AnpRefused(422, "The DID document of this name is not JSON this registry can read.")
    return doc


def check_document(doc: Dict[str, Any], name: WbaName) -> None:
    if doc.get("id") != name.did:
        raise AnpRefused(422, "The DID document of this name does not carry this name as its id.")
    if doc.get("deactivated") not in (None, False):
        raise AnpRefused(422, "The DID document of this name says the name is no longer in use.")
    context = doc.get("@context")
    items = [context] if isinstance(context, str) else context
    if (not isinstance(items, list) or len(items) > 12 or not all(isinstance(i, str) and len(i) <= 256 for i in items)
            or DID_CONTEXT not in items):
        raise AnpRefused(422, "The DID document of this name has no @context naming the DID context, or one this registry does not read.")


def _expand(ref: Any, did: str) -> Optional[str]:
    if not isinstance(ref, str):
        return None
    return did + ref if ref.startswith("#") else ref


def _listed(doc: Dict[str, Any], relation: str, did: str) -> Dict[str, Optional[Dict[str, Any]]]:
    """The ids a relationship of the document lists (a reference, or a method written out in it), each with the method object when it is written out."""
    items = doc.get(relation)
    found: Dict[str, Optional[Dict[str, Any]]] = {}
    if not isinstance(items, list):
        return found
    for item in items:
        if isinstance(item, str):
            ref = _expand(item, did)
            if ref:
                found.setdefault(ref, None)
        elif isinstance(item, dict):
            ref = _expand(item.get("id"), did)
            if ref:
                found[ref] = item
    return found


@dataclass(frozen=True)
class DocumentKey:
    key_id: str
    jwk: Dict[str, str]
    public_bytes: bytes


def _accepted(raw: bytes) -> bytes:
    """The 32 bytes of a key, when they are a key this registry takes (services/ed25519_keys): a canonical point that is not of small order."""
    if not public_key_accepted(raw):
        raise AnpRefused(422, "The key of the signature in the DID document of this name is not one this registry takes: a key of small order, or one written in a non-canonical form.")
    return raw


def _public_bytes(method: Dict[str, Any]) -> bytes:
    kind, multibase, jwk = method.get("type"), method.get("publicKeyMultibase"), method.get("publicKeyJwk")
    not_ed25519 = AnpRefused(422, "The key of the signature in the DID document of this name is not an Ed25519 key, the only kind this registry reads.")
    if (multibase is None) == (jwk is None):
        raise AnpRefused(422, "The key of the signature in the DID document of this name is not given in a form this registry reads.")
    try:
        if multibase is not None:
            if not isinstance(kind, str) or kind not in _MULTIBASE_TYPES or not isinstance(multibase, str) or not multibase.startswith("z"):
                raise not_ed25519
            raw = b58decode(multibase[1:])
            if len(raw) != 34 or raw[:2] != _ED25519_MULTICODEC:
                raise not_ed25519
            return _accepted(raw[2:])
        if not isinstance(kind, str) or kind not in _JWK_TYPES or not isinstance(jwk, dict) or "d" in jwk:
            raise not_ed25519
        if jwk.get("kty") != "OKP" or jwk.get("crv") != "Ed25519" or not isinstance(jwk.get("x"), str):
            raise not_ed25519
        raw = b64url_decode(jwk["x"])
        if len(raw) != 32:
            raise not_ed25519
        return _accepted(raw)
    except ValueError:
        raise not_ed25519 from None


def key_from_document(doc: Dict[str, Any], name: WbaName, key_id: str) -> DocumentKey:
    """The key the request named: a method of the document, listed under `authentication`, controlled by the name, an Ed25519 key."""
    methods = _listed(doc, "verificationMethod", name.did)
    authentication = _listed(doc, "authentication", name.did)
    if key_id not in authentication:
        raise AnpRefused(401, "The key named in the signature is not one the DID document of this name lists for authentication.")
    method = authentication[key_id] or methods.get(key_id)
    if method is None:
        raise AnpRefused(401, "The key named in the signature is not a verification method of the DID document of this name.")
    if _expand(method.get("controller"), name.did) != name.did:
        raise AnpRefused(401, "The key named in the signature is not controlled by this name in its DID document.")
    public = _public_bytes(method)
    return DocumentKey(key_id=key_id, jwk={"kty": "OKP", "crv": "Ed25519", "x": b64url(public)}, public_bytes=public)


def jwk_thumbprint(public: bytes) -> str:
    """The RFC 7638 thumbprint of an Ed25519 key: SHA-256 of the three members in order, base64url without padding."""
    member = '{"crv":"Ed25519","kty":"OKP","x":"%s"}' % b64url(public)
    return b64url(hashlib.sha256(member.encode("ascii")).digest())


_B64URL_SIGNATURE = re.compile(r"[A-Za-z0-9_-]{86}")


def _proof_signature(value: object) -> Tuple[Optional[bytes], bool]:
    """The 64 signature bytes of a proofValue and whether it was written as multibase. Two forms, told apart by how they are written and never tried
    one after the other: base58-btc multibase (`z` and 64 bytes, what ANP-03 asks for) or the base64url without padding (86 characters) that the
    reference library writes today. Anything else is (None, False)."""
    if not isinstance(value, str):
        return None, False
    if value.startswith("z"):
        try:
            decoded = b58decode(value[1:])
        except ValueError:
            decoded = b""
        if len(decoded) == 64:
            return decoded, True
    if _B64URL_SIGNATURE.fullmatch(value):
        try:
            decoded = b64url_decode(value)
        except ValueError:
            return None, False
        if len(decoded) == 64:
            return decoded, False
    return None, False


def verify_binding(doc: Dict[str, Any], name: WbaName, key: DocumentKey) -> None:
    """For an e1_ name: the request's key is the key the name is bound to, and the document's proof verifies under it. Else nothing."""
    if name.kind != "e1":
        return
    if jwk_thumbprint(key.public_bytes) != name.fingerprint:
        raise AnpRefused(401, "The key of the signature is not the key this e1_ name is bound to.")
    proof = doc.get("proof")
    if not isinstance(proof, dict):
        raise AnpRefused(422, "The DID document of this e1_ name carries no proof.")
    if (proof.get("type") != "DataIntegrityProof" or proof.get("cryptosuite") != "eddsa-jcs-2022"
            or proof.get("proofPurpose") != "assertionMethod"):
        raise AnpRefused(422, "The proof of this DID document is not the kind this registry reads.")
    if _expand(proof.get("verificationMethod"), name.did) != key.key_id:
        raise AnpRefused(422, "The proof of this DID document was made by another key than the one of the signature.")
    if key.key_id not in _listed(doc, "assertionMethod", name.did):
        raise AnpRefused(422, "The DID document of this e1_ name does not let its key assert.")
    signature, multibase = _proof_signature(proof.get("proofValue"))
    if signature is None:
        raise AnpRefused(422, "The proof of this DID document is not written in the form this registry reads.")
    unsecured = {k: v for k, v in doc.items() if k != "proof"}
    config = {k: v for k, v in proof.items() if k != "proofValue"}
    if multibase and "@context" in unsecured:          # the multibase form carries the document's context into the proof configuration
        config["@context"] = unsecured["@context"]
    try:
        signed = hashlib.sha256(canonical_json(config)).digest() + hashlib.sha256(canonical_json(unsecured)).digest()
    except (ValueError, RecursionError):
        raise AnpRefused(422, "The DID document of this e1_ name holds a value this registry cannot canonicalize.") from None
    try:
        Ed25519PublicKey.from_public_bytes(key.public_bytes).verify(signature, signed)
    except (InvalidSignature, ValueError):
        raise AnpRefused(422, "The proof of this DID document does not verify.") from None
