"""A registry of a few routes behind real TLS, for the tests of the proxy's client certificate: it issues the agent's token and
its certificate (over its own key pair as always, or over a certificate request), and remembers the certificate each call came
with. Everything runs on localhost."""
import base64
import http.server
import json
import ssl
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

PEM, DER = serialization.Encoding.PEM, serialization.Encoding.DER


def private_pem(key):
    return key.private_bytes(PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()


def refusal(path, detail, kind, context=None, *, status=400):
    """A refusal as a registry sends it (errors.create_error_response): the nested form and RFC 7807's, side by side."""
    error = {"detail": detail, "type": kind, **({"context": context} if context else {})}
    return {"error": error, "type": f"https://docs.theprotocol.cloud/errors/{kind}", "title": http.HTTPStatus(status).phrase,
            "status": status, "detail": detail, "instance": path}


class Authority:
    """A certificate authority with the fields a real one's certificates carry."""

    def __init__(self):
        self.key, self.name = ec.generate_private_key(ec.SECP256R1()), x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test root")])
        self.root = self._sign(self.name, self.key.public_key(), [x509.BasicConstraints(True, None),
                               x509.KeyUsage(False, False, False, False, False, True, True, False, False)]).decode()

    def _sign(self, subject, public, extensions, ttl=3600):
        now = datetime.now(timezone.utc)
        b = (x509.CertificateBuilder().subject_name(subject).issuer_name(self.name).public_key(public)
             .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
             .not_valid_after(now + timedelta(seconds=ttl))
             .add_extension(x509.SubjectKeyIdentifier.from_public_key(public), False)
             .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(self.key.public_key()), False))
        for e in extensions:
            b = b.add_extension(e, not isinstance(e, x509.ExtendedKeyUsage))
        return b.sign(self.key, hashes.SHA256()).public_bytes(PEM)

    def issue(self, public, *, uris=(), dns=(), server=False, ttl=3600):
        san = [x509.UniformResourceIdentifier(u) for u in uris] + [x509.DNSName(d) for d in dns]
        use = ExtendedKeyUsageOID.SERVER_AUTH if server else ExtendedKeyUsageOID.CLIENT_AUTH
        return self._sign(x509.Name([]), public, [x509.SubjectAlternativeName(san), x509.ExtendedKeyUsage([use])], ttl).decode()


class Registry:
    """`seen` holds (path, the caller's certificate or None); `asked` the bodies of the enrollment calls; `forms` those of the
    sign-ins, each of which it answers with a token."""

    NAME = "spiffe://frame.example.org/agent/machine-1"

    def __init__(self, folder, *, takes_requests=True, ttl=1800):
        self.ca, self.ttl, self.takes_requests = Authority(), ttl, takes_requests
        self.name, self.seen, self.asked, self.issued, self.forms = self.NAME, [], [], [], []
        self.alter = lambda answer: answer              # a test's hand in the enrollment's answer
        self.hold = threading.Event()                   # /slow answers once it is set
        self.page = None                                # (status, page): what a gateway sends instead of the registry's answer
        folder.mkdir(parents=True, exist_ok=True)
        key = ec.generate_private_key(ec.SECP256R1())
        (folder / "server.pem").write_text(self.ca.issue(key.public_key(), dns=["localhost"], server=True))
        (folder / "server.key").write_text(private_pem(key))
        (folder / "root.pem").write_text(self.ca.root)
        self.root_file = str(folder / "root.pem")
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(folder / "server.pem", folder / "server.key")
        ctx.load_verify_locations(cadata=self.ca.root)
        ctx.verify_mode = ssl.CERT_OPTIONAL
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _any(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                der = self.connection.getpeercert(binary_form=True)
                outer.seen.append((self.path, x509.load_der_x509_certificate(der) if der else None))
                by_the_gateway = outer.page is not None and not self.path.endswith("/agent/token")
                status, answer = outer.page if by_the_gateway else outer.answer(self.path, body)
                out = answer.encode() if by_the_gateway else json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Type", "text/html" if by_the_gateway and answer.startswith("<") else "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
            do_GET = do_POST = _any                     # noqa: N815

            def log_message(self, *a):
                pass
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.httpd.socket = ctx.wrap_socket(self.httpd.socket, server_side=True)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"https://localhost:{self.httpd.server_address[1]}"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def calls(self, path):
        return [cert for p, cert in self.seen if p == path]

    def answer(self, path, body):
        if path == "/api/v1/auth/agent/token":
            self.forms.append(dict(urllib.parse.parse_qsl(body.decode())))
            claims = base64.urlsafe_b64encode(json.dumps({"exp": time.time() + 900, "sub": "did:x"}).encode()).decode().rstrip("=")
            return 200, {"access_token": f"h.{claims}.s"}
        if path == "/slow":
            self.hold.wait(10)
        if path != "/api/v1/agent/enable-mtls":
            return 200, {"ok": True}
        asked = json.loads(body or b"{}")
        self.asked.append(asked)
        svid = {"spiffe_id": self.name, "bundle_pem": self.ca.root, "ttl_seconds": self.ttl,
                "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=self.ttl)).isoformat()}
        if asked.get("csr") and self.takes_requests:
            csr = x509.load_pem_x509_csr(asked["csr"].encode())
            try:
                names = csr.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.UniformResourceIdentifier)
            except x509.ExtensionNotFound:
                names = []
            if not csr.is_signature_valid or names != [self.name]:
                return 400, refusal(path, "This request for a certificate does not name this agent.", "certificate_request_refused",
                                    {"expected_spiffe_id": self.name})
            public = csr.public_key()
        else:
            key = ec.generate_private_key(ec.SECP256R1())
            public, svid["key_pem"] = key.public_key(), private_pem(key)
        svid["svid_pem"] = self.ca.issue(public, uris=[self.name], ttl=self.ttl)
        self.issued.append(x509.load_pem_x509_certificate(svid["svid_pem"].encode()))
        return 200, self.alter({"status": "enrolled", "delivery": "inline", "spiffe_id": self.name, "svid": svid})
