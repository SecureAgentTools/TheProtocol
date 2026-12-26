"""V0688 87-HK: a certificate for a key the agent made itself (enable-mtls with a certificate request).

An agent whose private key lives in a chip, or that simply does not want a key from elsewhere, sends a certificate request
(PKCS#10, RFC 2986) instead of receiving a key pair. The registry takes the public key from it and nothing else; the name in
the certificate is always the one this registry gives. So a request is the one an agent's certificate is made from (the
agent's SPIFFE id as its one URI, an empty subject, a P-256 key, signed with ECDSA and SHA-256, and nothing more), or it is
refused, and the refusal says the name it should have had (`error.context.expected_spiffe_id`): an agent that asks for the
first time cannot know it.

The finished certificate is read again before the agent gets it: this name alone, the request's key, no CA, no longer life
than was asked for. The frame runner, which has SPIRE sign it, checks both on its side as well (tools/frame-runner).

What the registry knows afterwards is that it never saw the private key. It does not know where the agent keeps it.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
from typing import Any, Dict, Tuple

from agentvault_registry.core.typed_refusal import TypedRefusal

ERROR_TYPE = "certificate_request_refused"
MAX_REQUEST_CHARS = 8 * 1024
_EXTENSION_REQUEST = "1.2.840.113549.1.9.14"          # PKCS#9 extensionRequest, the one attribute a request has here
# two clocks may differ by this much when a certificate's end is compared with what was asked for
CLOCKS = dt.timedelta(seconds=60)


class RequestRefused(TypedRefusal):
    """400: the certificate request is not one this agent's certificate is made from."""

    def __init__(self, why: str, spiffe_id: str):
        super().__init__(400, f"The certificate request was refused: {why}. A request for this agent holds {spiffe_id} as its one "
                              f"name (a URI), an empty subject and a P-256 key, is signed with ECDSA and SHA-256, and holds nothing "
                              f"else.", ERROR_TYPE)
        self.context = {"expected_spiffe_id": spiffe_id}


def read(csr: Any, spiffe_id: str) -> Tuple[Any, str]:
    """(the public key, the request as PEM) of a request for this agent's certificate alone; anything else is RequestRefused."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import SignatureAlgorithmOID
    if not isinstance(csr, str) or len(csr) > MAX_REQUEST_CHARS:
        raise RequestRefused("it is not one PEM certificate request", spiffe_id)
    try:
        req = x509.load_pem_x509_csr(csr.encode("ascii"))
        public, algorithm = req.public_key(), req.signature_algorithm_oid
        subject, attributes, extensions = list(req.subject), [a.oid.dotted_string for a in req.attributes], list(req.extensions)
        der = public.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        signed = req.is_signature_valid
    except Exception:  # noqa: BLE001 - cryptography names many reasons; a request it cannot read is refused
        raise RequestRefused("it cannot be read", spiffe_id) from None
    if not isinstance(public, ec.EllipticCurvePublicKey) or not isinstance(public.curve, ec.SECP256R1) or der not in req.tbs_certrequest_bytes:
        raise RequestRefused("its key is not a P-256 key", spiffe_id)
    if not signed or algorithm != SignatureAlgorithmOID.ECDSA_WITH_SHA256:
        raise RequestRefused("its signature does not hold under its key", spiffe_id)
    names = [list(e.value) for e in extensions if isinstance(e.value, x509.SubjectAlternativeName)]
    if names != [[x509.UniformResourceIdentifier(spiffe_id)]]:
        raise RequestRefused("it does not name this agent alone", spiffe_id)
    if subject or len(extensions) != 1 or attributes != [_EXTENSION_REQUEST]:
        raise RequestRefused("it asks for more than the agent's name", spiffe_id)
    return public, req.public_bytes(serialization.Encoding.PEM).decode("ascii")


def describe(public: Any) -> Dict[str, str]:
    """A P-256 key as it is named everywhere: `public_key` is its compressed point in base64, as `tp-proxy keygen` prints it,
    and `key_id` the first 16 hex characters of that point's SHA-256."""
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    point = public.public_bytes(Encoding.X962, PublicFormat.CompressedPoint)
    return {"alg": "ES256", "key_id": hashlib.sha256(point).hexdigest()[:16], "public_key": base64.b64encode(point).decode("ascii")}


def named(public_key: str) -> Any:
    """The P-256 key that `describe` names by this `public_key`."""
    from cryptography.hazmat.primitives.asymmetric import ec
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), base64.b64decode(public_key))


def issued(svid_pem: Any, spiffe_id: str, public: Any, ttl_seconds: int) -> Any:
    """The agent's certificate, the first of the chain in `svid_pem`, once it is the one that was asked for; else RuntimeError."""
    from cryptography import x509
    from cryptography.x509.oid import ExtensionOID, NameOID
    usual = {ExtensionOID.SUBJECT_ALTERNATIVE_NAME, ExtensionOID.BASIC_CONSTRAINTS, ExtensionOID.KEY_USAGE,
             ExtensionOID.EXTENDED_KEY_USAGE, ExtensionOID.SUBJECT_KEY_IDENTIFIER, ExtensionOID.AUTHORITY_KEY_IDENTIFIER}
    try:
        cert = x509.load_pem_x509_certificates(str(svid_pem or "").encode("ascii"))[0]
        key, found = cert.public_key(), {e.oid: e.value for e in cert.extensions}
    except Exception:  # noqa: BLE001 - whatever came back, it is no certificate to hand out
        raise RuntimeError("the certificate that came back cannot be read") from None
    if key != public:
        raise RuntimeError("the certificate that came back is for another key")
    if list(found.get(ExtensionOID.SUBJECT_ALTERNATIVE_NAME, ())) != [x509.UniformResourceIdentifier(spiffe_id)] or \
            cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME):
        raise RuntimeError("the certificate that came back has another name, or more than the agent's")
    basic = found.get(ExtensionOID.BASIC_CONSTRAINTS)
    if (basic is not None and basic.ca) or set(found) - usual:
        raise RuntimeError("the certificate that came back is a CA's, or holds something nobody asked for")
    if cert.not_valid_after_utc > dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=ttl_seconds) + CLOCKS:
        raise RuntimeError("the certificate that came back lives longer than was asked for")
    return cert
