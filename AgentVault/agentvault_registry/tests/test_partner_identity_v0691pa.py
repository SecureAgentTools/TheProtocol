"""V0691 91-PA: the check code two people compare, and the measured answer to "does the copy we hold still open the
partner's address". The partner here is a real TLS server with an authority made in the test."""
import asyncio
import base64
import datetime as dt
import http.server
import json
import ssl
import tempfile
import threading

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from agentvault_registry.services import partner_identity as pi

TD = "partner.test"
NOW = dt.datetime.now(dt.timezone.utc)


def _name(text):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, text)])


class Authority:
    def __init__(self, label="ca", ends_in=dt.timedelta(days=7)):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.cert = (x509.CertificateBuilder().subject_name(_name(label)).issuer_name(_name(label))
                     .public_key(self.key.public_key()).serial_number(x509.random_serial_number())
                     .not_valid_before(NOW - dt.timedelta(days=30)).not_valid_after(NOW + ends_in)
                     .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
                     .add_extension(x509.SubjectKeyIdentifier.from_public_key(self.key.public_key()), critical=False)
                     .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                                  data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                                  crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
                     .sign(self.key, hashes.SHA256()))

    def server_certificate(self, spiffe_id=f"spiffe://{TD}/spire/server"):
        key = ec.generate_private_key(ec.SECP256R1())
        cert = (x509.CertificateBuilder().subject_name(_name("server")).issuer_name(self.cert.subject)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(NOW - dt.timedelta(days=1)).not_valid_after(NOW + dt.timedelta(hours=12))
                .add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(spiffe_id)]), critical=False)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(self.key.public_key()), critical=False)
                .sign(self.key, hashes.SHA256()))
        return cert, key

    def entry(self):
        der = self.cert.public_bytes(serialization.Encoding.DER)
        return {"use": "x509-svid", "kty": "EC", "x5c": [base64.b64encode(der).decode()]}


def jwt_entry(kid="k1"):
    numbers = ec.generate_private_key(ec.SECP256R1()).public_key().public_numbers()
    b64 = lambda n: base64.urlsafe_b64encode(n.to_bytes(32, "big")).rstrip(b"=").decode()  # noqa: E731
    return {"use": "jwt-svid", "kty": "EC", "crv": "P-256", "kid": kid, "x": b64(numbers.x), "y": b64(numbers.y)}


def document(*entries, **extra):
    return json.dumps({"keys": list(entries), "spiffe_sequence": 1, **extra})


class Partner:
    """A bundle endpoint on loopback: it serves `body` under a certificate of `signer`."""

    def __init__(self, signer, body, **who):
        cert, key = signer.server_certificate(**who)
        pem = cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        with tempfile.NamedTemporaryFile() as f:
            f.write(pem)
            f.flush()
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(f.name)

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body.encode())

            def log_message(self, *args):
                pass

        class Server(http.server.ThreadingHTTPServer):
            def handle_error(self, request, client_address):     # a refused handshake is the point of some tests
                pass

        self.server = Server(("127.0.0.1", 0), Handler)
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True, do_handshake_on_connect=False)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"https://127.0.0.1:{self.server.server_address[1]}"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


def run(coro):
    return asyncio.run(coro)


# -- the code ---------------------------------------------------------------------------------------------------------
def test_the_code_is_the_keys_and_nothing_else():
    a, b, j = Authority("a"), Authority("b"), jwt_entry()
    one = pi.trust_check_code(document(a.entry(), b.entry(), j))
    groups = one.split(" ")
    assert len(groups) == 16 and all(len(g) == 4 for g in groups)
    assert pi.trust_check_code(document(j, b.entry(), a.entry(), spiffe_refresh_hint=300, spiffe_sequence=9)) == one
    assert pi.trust_check_code(document(a.entry(), b.entry())) != one                      # one authority less
    assert pi.trust_check_code(document(a.entry(), Authority("b").entry(), j)) != one       # one is another
    assert pi.trust_check_code(document(a.entry(), b.entry(), jwt_entry())) != one          # the JWT key is another
    # an entry that is no authority changes nothing, and an install takes only what the code covers
    assert pi.trust_check_code(document(a.entry(), b.entry(), j, {"use": "something-else", "kty": "EC"})) == one
    assert [x.kind for x in pi.authorities(document(a.entry(), j, {"kty": "EC"}))] == ["x509", "jwt"]


@pytest.mark.parametrize("body", [
    "", "not json", "{}", '{"keys": {}}', '{"keys": [1]}', document(), document(jwt_entry()),
    document({"use": "x509-svid", "x5c": []}), document({"use": "x509-svid", "x5c": ["bm90IGEgY2VydA=="]}),
    document(Authority().entry(), {"use": "jwt-svid", "kty": "EC", "crv": "P-256", "x": "", "y": "a"}),
], ids=["empty", "not-json", "no-keys", "keys-not-a-list", "entry-not-an-object", "no-entries", "only-a-jwt-key",
        "x509-without-x5c", "x5c-not-a-certificate", "jwt-key-without-coordinates"])   # stable: the keys are new in every worker
def test_a_document_that_cannot_be_read_has_no_code(body):
    with pytest.raises(pi.TrustDocumentError):
        pi.trust_check_code(body)


def test_a_typed_code_counts_whole():
    code = pi.trust_check_code(document(Authority().entry()))
    assert pi.same_code(code, code)
    assert pi.same_code(code.lower().replace(" ", ""), code)
    assert pi.same_code("  " + "  ".join(code.split(" ")) + "\n", code)
    assert not pi.same_code(code[:40], code)
    assert not pi.same_code(code[:-1], code)
    assert not pi.same_code(code + "0", code)
    assert not pi.same_code("", code)
    assert not pi.same_code("", "")


def test_the_end_is_the_last_authoritys():
    early, late = Authority("a", dt.timedelta(days=1)), Authority("b", dt.timedelta(days=9))
    end = pi.ends_at(document(early.entry(), late.entry()))
    assert abs((end - (NOW + dt.timedelta(days=9))).total_seconds()) < 2


def test_which_addresses_are_an_administrators():
    for url in ("https://eu-spire-server:8443", "https://10.1.2.3:8443", "https://172.16.0.9", "https://[fd00::1]:8443",
                "https://127.0.0.1:1"):
        assert pi.administrators_address(url), url
    for url in ("https://id.partner.example.com:8443", "https://93.184.216.34:8443", "https://169.254.169.254", "https://"):
        assert not pi.administrators_address(url), url


# -- does the held copy still open the address ---------------------------------------------------------------------
def test_a_tie_that_renews_itself():
    ca = Authority()
    body = document(ca.entry())
    with Partner(ca, body) as partner:
        assert run(pi.read_partner(partner.url)) == (body, "")
        assert run(pi.renews_itself(partner.url, body, TD)) is True
    assert pi.never_seen(body, body) is False


def test_a_partner_with_a_new_identity_cannot_be_checked_however_young_our_copy_is():
    old, new = Authority("old"), Authority("new")
    held = document(old.entry())
    with Partner(new, document(new.entry())) as partner:
        answered, why = run(pi.read_partner(partner.url))
        assert why == "" and answered
        assert run(pi.renews_itself(partner.url, held, TD)) is False
    assert pi.never_seen(held, answered) is True


def test_a_copy_valid_by_its_dates_while_the_partner_signs_with_its_next_authority():
    """What an age rule and "at least one authority in common" both call healthy."""
    first, second = Authority("first"), Authority("second")
    held = document(first.entry())
    body = document(first.entry(), second.entry())
    with Partner(second, body) as partner:
        assert pi.ends_at(held) > NOW
        assert run(pi.renews_itself(partner.url, held, TD)) is False
    assert pi.never_seen(held, body) is False


def test_the_next_authority_only_announced_changes_nothing():
    first, second = Authority("first"), Authority("second")
    with Partner(first, document(first.entry(), second.entry())) as partner:
        assert run(pi.renews_itself(partner.url, document(first.entry()), TD)) is True


def test_the_certificate_has_to_name_the_partners_identity_server():
    ca = Authority()
    held = document(ca.entry())
    for spiffe_id in (f"spiffe://{TD}/operator/x", "spiffe://someone.else/spire/server"):
        with Partner(ca, held, spiffe_id=spiffe_id) as partner:
            assert run(pi.renews_itself(partner.url, held, TD)) is False, spiffe_id


def test_an_ended_copy_opens_nothing():
    ca = Authority("ended", ends_in=-dt.timedelta(hours=1))
    held = document(ca.entry())
    with Partner(ca, held) as partner:
        assert run(pi.renews_itself(partner.url, held, TD)) is False


def test_an_address_that_answers_nothing_usable_says_why_for_the_log():
    ca = Authority()
    with Partner(ca, '{"keys": []}') as partner:
        body, why = run(pi.read_partner(partner.url))
        assert body is None and "x509" in why
    body, why = run(pi.read_partner("https://127.0.0.1:1", timeout=2.0))
    assert body is None and why


def test_an_outside_name_that_turned_private_is_not_dialled():
    """The address came from the identity server's list, and it is judged again at the dial."""
    body, why = run(pi.read_partner("https://localhost.localdomain:1", timeout=2.0))
    assert body is None and ("internal" in why or "resolve" in why), why


# -- what our identity server says ---------------------------------------------------------------------------------
class Spire:
    def __init__(self, listing="", bundles=None):
        self.listing, self.bundles, self.asked = listing, bundles or {}, []

    async def _spire(self, argv):
        self.asked.append(argv[1:])
        if argv[1:3] == ["federation", "list"]:
            return 0, self.listing, ""
        held = self.bundles.get(argv[argv.index("-id") + 1])
        return (0, held, "") if held else (1, "", "not found")


LISTING = """Found 2 federation relationships

Trust domain              : other.test
Bundle endpoint URL       : https://other-spire-server:8443
Bundle endpoint profile   : https_spiffe
Endpoint SPIFFE ID        : spiffe://other.test/spire/server

Trust domain              : partner.test
Bundle endpoint URL       : https://id.partner.test:9443
Bundle endpoint profile   : https_spiffe
Endpoint SPIFFE ID        : spiffe://partner.test/spire/server
"""


def test_the_address_is_the_one_our_identity_server_renews_from():
    spire = Spire(LISTING)
    assert run(pi.renewal_address(spire, "spiffe://Partner.Test")) == ("https://id.partner.test:9443", "")
    url, why = run(pi.renewal_address(spire, "stranger.test"))
    assert url is None and why == "no entry for this partner"


def test_the_held_copy_is_read_by_an_act_the_runner_allows():
    from agentvault_registry.services.spire_ops_client import op_for_argv
    body = document(Authority().entry())
    spire = Spire(bundles={f"spiffe://{TD}": body})
    assert run(pi.held_copy(spire, TD)) == body
    assert run(pi.held_copy(spire, "stranger.test")) is None
    op, fields = op_for_argv(["/opt/spire/bin/spire-server", *spire.asked[0]])
    assert op == "spire_bundle_list" and fields == {"trust_domain": TD, "format": "spiffe"}


def test_the_look_is_limited_to_ten_an_hour():
    from agentvault_registry.routers import federation_peers as routes
    held = routes.limiter._route_limits.get(f"{routes.__name__}.look_at_partner_identity") or []
    assert [str(x.limit) for x in held] == ["10 per 1 hour"], [str(x.limit) for x in held]
