"""V0688 ANP-KEY: what the tests of the did:wba registration share.

- a throwaway CA and a local TLS server (a DID document is read over https from an address the test gives the resolver);
- DID documents of the three kinds of name, with the `eddsa-jcs-2022` proof an `e1_` name carries, written here WITHOUT the registry's canonicalizer
  (sorted keys, no spaces: for the ASCII documents of these tests that is RFC 8785), so the registry's reading is not compared with itself;
- a signer for the request headers, in the form the ANP reference library writes them (components quoted, created, expires, nonce, keyid).
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import http.server
import json
import secrets
import ssl
import threading
import time
from typing import Any, Dict, List, Optional, Sequence

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.x509.oid import NameOID

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def b58encode(data: bytes) -> str:
    number = int.from_bytes(data, "big")
    out = ""
    while number:
        number, rest = divmod(number, 58)
        out = _B58[rest] + out
    return "1" * (len(data) - len(data.lstrip(b"\x00"))) + out


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def public_bytes(key: Ed25519PrivateKey) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def thumbprint(key: Ed25519PrivateKey) -> str:
    member = '{"crv":"Ed25519","kty":"OKP","x":"%s"}' % b64url(public_bytes(key))
    return b64url(hashlib.sha256(member.encode()).digest())


def multikey(key: Ed25519PrivateKey) -> str:
    return "z" + b58encode(b"\xed\x01" + public_bytes(key))


def canon(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


CONTEXT = ["https://www.w3.org/ns/did/v1", "https://w3id.org/security/data-integrity/v2", "https://w3id.org/security/multikey/v1"]


def did_document(did: str, key: Ed25519PrivateKey, *, form: str = "multikey", fragment: str = "key-1", **extra) -> Dict[str, Any]:
    """The DID document a name serves: one Ed25519 method, listed for authentication (and assertion)."""
    key_id = f"{did}#{fragment}"
    if form == "multikey":
        method = {"id": key_id, "type": "Multikey", "controller": did, "publicKeyMultibase": multikey(key)}
    else:
        method = {"id": key_id, "type": "JsonWebKey", "controller": did,
                  "publicKeyJwk": {"kty": "OKP", "crv": "Ed25519", "x": b64url(public_bytes(key))}}
    doc = {"@context": list(CONTEXT), "id": did, "verificationMethod": [method], "authentication": [key_id], "assertionMethod": [key_id]}
    doc.update(extra)
    return doc


def with_proof(doc: Dict[str, Any], key: Ed25519PrivateKey, *, method: Optional[str] = None, purpose: str = "assertionMethod",
               form: str = "multibase", written: Optional[str] = None) -> Dict[str, Any]:
    """The document with the Data Integrity proof an e1_ name carries (eddsa-jcs-2022: hash(options) + hash(document), signed).

    form "multibase": proofValue is `z` + base58-btc and the options that are signed carry the document's @context (ANP-03, W3C Data Integrity);
    form "legacy": proofValue is base64url without padding and the options carry no @context (what the reference library writes today)."""
    unsecured = {k: v for k, v in doc.items() if k != "proof"}
    options = {"type": "DataIntegrityProof", "cryptosuite": "eddsa-jcs-2022", "created": "2025-01-01T00:00:00Z",
               "verificationMethod": method or unsecured["authentication"][0], "proofPurpose": purpose}
    signed_options = {**options, "@context": unsecured["@context"]} if form == "multibase" else options
    signed = hashlib.sha256(canon(signed_options)).digest() + hashlib.sha256(canon(unsecured)).digest()
    signature = key.sign(signed)
    proof = dict(options)
    proof["proofValue"] = "z" + b58encode(signature) if (written or form) == "multibase" else b64url(signature)   # `written`: the encoding, when it is not the form's
    return {**unsecured, "proof": proof}


def e1_did(host: str, path: Sequence[str], key: Ed25519PrivateKey) -> str:
    return ":".join(["did:wba", host, *path, "e1_" + thumbprint(key)])


# ---- the request ----------------------------------------------------------------------------------------------------------------------

def sign_request(key: Ed25519PrivateKey, key_id: str, *, target_uri: str, method: str = "POST", body: bytes = b"", created: Optional[int] = None,
                 expires: Optional[int] = None, nonce: Optional[str] = None, components: Optional[Sequence[str]] = None,
                 label: str = "sig1", extra_params: str = "", authority: bool = True) -> Dict[str, str]:
    created = int(time.time()) if created is None else created
    expires = created + 300 if expires is None else expires
    nonce = nonce or secrets.token_hex(16)
    netloc = target_uri.split("/", 3)[2]
    parts = list(components) if components is not None else ["@method", "@target-uri"] + (["@authority"] if authority else [])
    digest = "sha-256=:" + base64.b64encode(hashlib.sha256(body).digest()).decode() + ":"
    if components is None and body:
        parts.append("content-digest")
    params = f'({" ".join(chr(34) + c + chr(34) for c in parts)});created={created};expires={expires};nonce="{nonce}";keyid="{key_id}"{extra_params}'
    values = {"@method": method.upper(), "@target-uri": target_uri, "@authority": netloc, "content-digest": digest, "content-type": "application/json"}
    base = "\n".join([f'"{c}": {values[c]}' for c in parts] + [f'"@signature-params": {params}']).encode()
    headers = {"Signature-Input": f"{label}={params}", "Signature": f"{label}=:{base64.b64encode(key.sign(base)).decode()}:"}
    if body:
        headers["Content-Digest"] = digest
    return headers


# ---- a throwaway CA and a local https server ------------------------------------------------------------------------------------------------

class Authority:
    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "anp test ca")])
        now = dt.datetime.now(dt.timezone.utc)
        self.cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(self.key.public_key()).serial_number(1)
                     .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=2))
                     .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
                     .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False, data_encipherment=False,
                                                  key_agreement=False, key_cert_sign=True, crl_sign=True, encipher_only=False, decipher_only=False),
                                    critical=True)
                     .add_extension(x509.SubjectKeyIdentifier.from_public_key(self.key.public_key()), critical=False)
                     .sign(self.key, hashes.SHA256()))
        self.pem = self.cert.public_bytes(serialization.Encoding.PEM).decode()

    def client_context(self) -> ssl.SSLContext:
        return ssl.create_default_context(cadata=self.pem)

    def serve_context(self, dns_name: str, tmp_dir) -> ssl.SSLContext:
        key = ec.generate_private_key(ec.SECP256R1())
        now = dt.datetime.now(dt.timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, dns_name)])).issuer_name(self.cert.subject)
                .public_key(key.public_key()).serial_number(secrets.randbits(63)).not_valid_before(now - dt.timedelta(days=1))
                .not_valid_after(now + dt.timedelta(days=1)).add_extension(x509.SubjectAlternativeName([x509.DNSName(dns_name)]), critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(self.key.public_key()), critical=False)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
                .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                .sign(self.key, hashes.SHA256()))
        crt, pk = tmp_dir / f"{secrets.token_hex(4)}.crt", tmp_dir / f"{secrets.token_hex(4)}.key"
        crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        pk.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(crt), str(pk))
        return context


class Route:
    def __init__(self, *, status: int = 200, headers: Optional[Dict[str, str]] = None, body: bytes = b"", chunks: Optional[List[bytes]] = None,
                 chunk_delay: float = 0.0, hold: Optional[threading.Event] = None, declared: Optional[int] = None):
        self.status, self.headers, self.body, self.chunks, self.chunk_delay, self.hold = status, headers or {}, body, chunks, chunk_delay, hold
        self.declared = declared                       # a Content-Length that is not the body's length


class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        return

    def do_GET(self):
        server = self.server
        server.seen.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}})
        route = server.routes.get(self.path)
        if route is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()
            return
        if route.hold is not None:
            route.hold.wait(10)
        self.send_response(route.status)
        for k, v in route.headers.items():
            self.send_header(k, v)
        self.send_header("Connection", "close")
        try:
            if route.chunks is not None:
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                for chunk in route.chunks:
                    self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                    self.wfile.flush()
                    if route.chunk_delay:
                        time.sleep(route.chunk_delay)
                self.wfile.write(b"0\r\n\r\n")
            else:
                self.send_header("Content-Length", str(len(route.body) if route.declared is None else route.declared))
                self.end_headers()
                self.wfile.write(route.body)
        except (BrokenPipeError, ConnectionResetError, ssl.SSLError):
            return


class Server:
    """A https server on 127.0.0.1 with a certificate for `dns_name`, answering the paths of `routes`; `seen` is every request it got."""

    def __init__(self, authority: Authority, dns_name: str, tmp_dir):
        self.routes: Dict[str, Route] = {}
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.httpd.daemon_threads = True
        self.httpd.routes, self.httpd.seen = self.routes, []
        self.seen = self.httpd.seen
        self.httpd.socket = authority.serve_context(dns_name, tmp_dir).wrap_socket(self.httpd.socket, server_side=True)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        return False
