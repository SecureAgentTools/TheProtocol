"""What the tests of an agent's own key share (V0688 87-HK, 87-KS): one agent, certificate requests and signed statements as a client
writes them, certificates as SPIRE writes them, and the frame runner's operator socket."""
from __future__ import annotations

import asyncio
import base64
import datetime as dt
import json

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.x509.oid import AttributeOID, ExtendedKeyUsageOID, NameOID

from agentvault_registry.services import agent_spire as ih

DID = f"did:theprotocol:{ih.TRUST_DOMAIN}:4c783710-64d5-4f21-9b1e-2a1d5f0b8c11"
NAME = ih._build_spiffe_id(DID)
KEY = ec.generate_private_key(ec.SECP256R1())
CA = ec.generate_private_key(ec.SECP256R1())
US = [(NameOID.COUNTRY_NAME, "US"), (NameOID.ORGANIZATION_NAME, "SPIRE")]


def uri(name):
    return x509.UniformResourceIdentifier(name)


def made(names=(uri(NAME),), key=KEY, subject=(), more=(), critical=True, digest=hashes.SHA256(), word=None):
    """A certificate request; as it stands, the one an agent's certificate is made from."""
    b = x509.CertificateSigningRequestBuilder().subject_name(x509.Name([x509.NameAttribute(*a) for a in subject]))
    if names:
        b = b.add_extension(x509.SubjectAlternativeName(list(names)), critical=critical)
    for extension in more:
        b = b.add_extension(extension, critical=False)
    if word:
        b = b.add_attribute(AttributeOID.CHALLENGE_PASSWORD, word)
    return b.sign(key, None if isinstance(key, ed25519.Ed25519PrivateKey) else digest)


def pem(req):
    return req.public_bytes(Encoding.PEM).decode()


def b64u(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def part(value):
    """One of the first two parts of a JWS: the value as JSON, or these very bytes."""
    return b64u(value if isinstance(value, bytes) else json.dumps(value, separators=(",", ":")).encode())


def jws(claims, key=KEY, header=None, **more):
    """A compact JWS, signed with ES256: r and s, 32 bytes each."""
    signed = part({"alg": "ES256", **more} if header is None else header) + "." + part(claims)
    r, s = decode_dss_signature(key.sign(signed.encode("ascii"), ec.ECDSA(hashes.SHA256())))
    return signed + "." + b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big"))


def jwk(key=KEY):
    n = key.public_key().public_numbers()
    return {"kty": "EC", "crv": "P-256", "x": b64u(n.x.to_bytes(32, "big")), "y": b64u(n.y.to_bytes(32, "big"))}


def certificate(names=(uri(NAME),), key=KEY, ttl=600, ca=False, basic=True, subject=US, more=()):
    """A certificate as SPIRE writes it, for a private key or for a request's public one."""
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    public = key.public_key() if hasattr(key, "public_key") else key
    b = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(*a) for a in subject]))
         .issuer_name(x509.Name([x509.NameAttribute(*a) for a in US])).public_key(public).serial_number(x509.random_serial_number())
         .not_valid_before(now - dt.timedelta(seconds=10)).not_valid_after(now + dt.timedelta(seconds=ttl))
         .add_extension(x509.KeyUsage(True, False, True, False, True, False, False, False, False), critical=True)
         .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
         .add_extension(x509.SubjectKeyIdentifier.from_public_key(public), critical=False)
         .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(CA.public_key()), critical=False))
    if basic:
        b = b.add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
    if names:
        b = b.add_extension(x509.SubjectAlternativeName(list(names)), critical=False)
    for extension in more:
        b = b.add_extension(extension, critical=False)
    return b.sign(CA, hashes.SHA256()).public_bytes(Encoding.PEM).decode()


BUNDLE = certificate((), CA, ca=True)
NODE = "a" * 40


def _on_an_event_loop():
    try:
        return asyncio.get_running_loop() is not None
    except RuntimeError:
        return False


class Runner:
    """The frame runner's operator socket, in the place of services/spire_ops_client.call: it signs a request for its key and
    the name it is asked for, and keeps the SPIRE entries. `answer`, when set, is what it says to a request instead; `held_up`
    says of each request whether an event loop waited for it."""

    def __init__(self):
        self.asked, self.held_up, self.answer, self.entries = [], [], None, set()

    def call(self, op, *, timeout=30.0, **fields):
        if op != "spire_x509_sign":
            return {"rc": 0, "stderr": "", "stdout": self._entry(op, fields)}
        self.asked.append((op, fields))
        self.held_up.append(_on_an_event_loop())
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer if self.answer is not None else self.good(fields)

    @staticmethod
    def good(fields, **over):
        key = x509.load_pem_x509_csr(fields["csr"].encode()).public_key()
        return {"rc": 0, "stdout": "", "stderr": "", "bundle_pem": BUNDLE,
                "svid_pem": certificate(**{"names": (uri(fields["spiffe_id"]),), "key": key, "ttl": fields["ttl"], **over})}

    def _entry(self, op, fields):
        if op == "spire_agent_list":
            return f"SPIFFE ID : spiffe://{ih.TRUST_DOMAIN}/spire/agent/x509pop/{NODE}\n"
        if op == "spire_entry_create":
            self.entries.add(fields["spiffe_id"])
        if op == "spire_entry_delete":
            self.entries.discard(fields["entry_id"])
        if op == "spire_entry_show" and fields.get("spiffe_id") not in self.entries:
            return "Found 0 entries\n"
        return f"Found 1 entry\nEntry ID : {fields.get('spiffe_id') or fields.get('entry_id')}\n"
