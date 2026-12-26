"""V0688 87-HK: the frame runner has an agent's certificate request signed, for a key that never comes here.

SPIRE signs any name its trust domain has, so the runner is what stands between a frame's registry and a service's or an
operator's identity. Every rule has its planted bad request, refused before SPIRE is asked, and its planted bad
certificate, kept back. The good pair is recorded: REQUEST was made by `cryptography`, ANSWER is what SPIRE 1.15.3 gave.
"""
import base64
import datetime
import importlib.util
import json
import os
import pathlib
import subprocess
import sys

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from cryptography.x509.oid import AttributeOID, ExtendedKeyUsageOID, NameOID

HERE = pathlib.Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("frame_runner_certificates", HERE.parent / "frame_runner.py")
fr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fr)
ac = fr.agent_certificate

TD = "frame.example.org"
AGENT = f"spiffe://{TD}/agent/did-theprotocol-frame.example.org-4c783710-64d5-4f21-9b1e-2a1d5f0b8c11"
SERVICE, OPERATOR = f"spiffe://{TD}/service/registry", f"spiffe://{TD}/operator/lisbon/registry"
REQUEST = base64.b64decode("""
MIIBRTCB7AIBADAAMFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEch1kdbMGiyLqh8wJdUxdpvdZvyHDjN8bbzwBgK9PbXpx6u9prvYLvbqxe0Pr0LonL9ul
a0JjrKDzSKOTieWLE6CBiTCBhgYJKoZIhvcNAQkOMXkwdzB1BgNVHREBAf8EazBphmdzcGlmZmU6Ly9mcmFtZS5leGFtcGxlLm9yZy9hZ2VudC9kaWQtdGhl
cHJvdG9jb2wtZnJhbWUuZXhhbXBsZS5vcmctNGM3ODM3MTAtNjRkNS00ZjIxLTliMWUtMmExZDVmMGI4YzExMAoGCCqGSM49BAMCA0gAMEUCIEf8mjuehnyR
4i/QdJLtj2m1D/ywrjWhPbMIUIw0kkbRAiEAn9YBTXwXAg7TSYLOs7EONmmWHsMadgGYRNzbN+X6+DE=""")
ANSWER = base64.b64decode("""
AAAAAtMK0AUK4wQwggJfMIICBqADAgECAhBbQdhVIMbMwIaqgsErDkXMMAoGCCqGSM49BAMCMFAxCzAJBgNVBAYTAlVTMQ8wDQYDVQQKEwZTUElGRkUxMDAu
BgNVBAUTJzI2ODQzNTQyNjU2ODA0MzgxMDgzODIyMzkwMzMxMDcwMjA0ODg3OTAeFw0yNjEyMjAwNDE1MDdaFw0yNjEyMjAwNTE1MTdaMB0xCzAJBgNVBAYT
AlVTMQ4wDAYDVQQKEwVTUElSRTBZMBMGByqGSM49AgEGCCqGSM49AwEHA0IABHIdZHWzBosi6ofMCXVMXab3Wb8hw4zfG288AYCvT216cervaa72C726sXtD
69C6Jy/bpWtCY6yg80ijk4nlixOjgfQwgfEwDgYDVR0PAQH/BAQDAgOoMB0GA1UdJQQWMBQGCCsGAQUFBwMBBggrBgEFBQcDAjAMBgNVHRMBAf8EAjAAMB0G
A1UdDgQWBBR6I6HtfyakdV4eI623E5hPSZ03hTAfBgNVHSMEGDAWgBQNU2+TayAbRc94Ajs3bHWiUpgkUjByBgNVHREEazBphmdzcGlmZmU6Ly9mcmFtZS5l
eGFtcGxlLm9yZy9hZ2VudC9kaWQtdGhlcHJvdG9jb2wtZnJhbWUuZXhhbXBsZS5vcmctNGM3ODM3MTAtNjRkNS00ZjIxLTliMWUtMmExZDVmMGI4YzExMAoG
CCqGSM49BAMCA0cAMEQCIBaBGBNdHljhG+CXrLZbyb10dnQlR0fIMubP4ZwYoJzaAiAdq0bbyG1Q8HWKyhbQqlUuCm3gkwLngVyJWiDySEBXfxJiChFmcmFt
ZS5leGFtcGxlLm9yZxJNL2FnZW50L2RpZC10aGVwcm90b2NvbC1mcmFtZS5leGFtcGxlLm9yZy00Yzc4MzcxMC02NGQ1LTRmMjEtOWIxZS0yYTFkNWYwYjhj
MTEY5cid2QY=""")
ENDS = int(datetime.datetime(2026, 12, 20, 5, 15, 17, tzinfo=datetime.timezone.utc).timestamp())      # ANSWER's certificate
BUNDLE = "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n"
KEY = ec.generate_private_key(ec.SECP256R1())
POINT = KEY.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)


def pem(der):
    return f"-----BEGIN CERTIFICATE REQUEST-----\n{base64.encodebytes(der).decode()}-----END CERTIFICATE REQUEST-----\n"


def uri(name):
    return x509.UniformResourceIdentifier(name)


def made(names=(uri(AGENT),), key=KEY, subject=(), more=(), critical=True, digest=hashes.SHA256(), word=None):
    """A request as `cryptography` writes it."""
    b = x509.CertificateSigningRequestBuilder().subject_name(x509.Name([x509.NameAttribute(*a) for a in subject]))
    if names:
        b = b.add_extension(x509.SubjectAlternativeName(list(names)), critical=critical)
    for extension in more:
        b = b.add_extension(extension, critical=False)
    if word:
        b = b.add_attribute(AttributeOID.CHALLENGE_PASSWORD, word)
    return b.sign(key, None if isinstance(key, ed25519.Ed25519PrivateKey) else digest).public_bytes(Encoding.DER)


def parts(der):
    """(body, algorithm, signature) of a request, each whole."""
    return [whole for _, whole, _ in ac._elements(ac._only(der, 0x30, "x"), "x")]


def again(body, algorithm, signature):
    return ac._der(0x30, body, algorithm, signature)


# ── the request ──────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("critical", [True, False])
def test_the_one_request_is_taken_and_its_key_read(critical):
    der = made(critical=critical)
    assert ac.request(pem(der), AGENT) == (der, POINT)
    short = f"spiffe://{TD}/agent/a"                                      # a short name: every length is one byte
    assert ac.request("\n" + pem(made((uri(short),), critical=critical)) + "\n", short)[1] == POINT


def test_the_recorded_request_is_taken():
    assert ac.request(pem(REQUEST), AGENT)[0] == REQUEST


_COMPRESSED = KEY.public_key().public_bytes(Encoding.X962, PublicFormat.CompressedPoint)
_BODY, _ALGORITHM, _SIGNATURE = parts(made())
OTHERS = {
    "another agent's name": made((uri(AGENT[:-1] + "2"),)),
    "a service's name": made((uri(SERVICE),)),
    "an operator's name": made((uri(OPERATOR),)),
    "two names": made((uri(AGENT), uri(SERVICE))),
    "the name twice": made((uri(AGENT), uri(AGENT))),
    "a host name beside it": made((uri(AGENT), x509.DNSName("registry.example.org"))),
    "an address beside it": made((uri(AGENT), x509.IPAddress(__import__("ipaddress").ip_address("203.0.113.7")))),
    "a mail address beside it": made((uri(AGENT), x509.RFC822Name("a@example.org"))),
    "no name": made(()),
    "a subject": made(subject=[(NameOID.COMMON_NAME, "registry")]),
    "a CA's request": made(more=[x509.BasicConstraints(ca=True, path_length=None)]),
    "a use of its own": made(more=[x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CODE_SIGNING])]),
    "an attribute more": made(word=b"let me in"),
    "a P-384 key": made(key=ec.generate_private_key(ec.SECP384R1())),
    "an RSA key": made(key=rsa.generate_private_key(public_exponent=65537, key_size=2048)),
    "an Ed25519 key": made(key=ed25519.Ed25519PrivateKey.generate()),
    "signed with SHA-384": made(digest=hashes.SHA384()),
    "a compressed key": again(_BODY.replace(ac._key_info(POINT), ac._key_info(_COMPRESSED)), _ALGORITHM, _SIGNATURE),
    "a key that is no point": again(ac.body(AGENT, b"\x05" + POINT[1:]), _ALGORITHM, _SIGNATURE),
    "another version": again(_BODY.replace(b"\x02\x01\x00\x30\x00", b"\x02\x01\x01\x30\x00"), _ALGORITHM, _SIGNATURE),
    "a length written longer": b"\x30\x83\x00" + made()[2:],
    "a short length written long": again(_BODY, _ALGORITHM, b"\x03\x81" + _SIGNATURE[1:]),
    "another kind of list": b"\x31" + made()[1:],
    "bytes after it": made() + b"\x05\x00",
    "a part after the signature": ac._der(0x30, _BODY, _ALGORITHM, _SIGNATURE, b"\x05\x00"),
    "unused bits in the signature": again(_BODY, _ALGORITHM, b"\x03" + _SIGNATURE[1:2] + b"\x01" + _SIGNATURE[3:]),
    "no signature": ac._der(0x30, _BODY, _ALGORITHM),
    "cut short": made()[:-1],
    "not DER": b"hello, this is no request at all",
    "an endless length": b"\x30\x80" + made()[2:],
}


@pytest.mark.parametrize("what", list(OTHERS))
def test_any_other_request_is_refused(what):
    with pytest.raises(ac.NotOurs):
        ac.request(pem(OTHERS[what]), AGENT)


@pytest.mark.parametrize("text", ["", None, 7, ["x"], "hello", pem(made()) + pem(made()), "note\n" + pem(made()), pem(made()).replace("REQUEST", "SIGNING"),
                                  pem(made()).replace("M", "*", 1), pem(made()).replace("-----END", "=\n-----END"), pem(made()) + " " * ac.MAX_REQUEST_CHARS])
def test_a_text_that_is_not_one_request_is_refused(text):
    with pytest.raises(ac.NotOurs, match="not one PEM certificate request"):
        ac.request(text, AGENT)


# ── SPIRE's two messages ─────────────────────────────────────────────────────────────────────────────────────────

def test_the_question_is_the_request_and_the_lifetime():
    asked = ac.question(REQUEST, 3600)
    assert asked == bytes.fromhex("000000014f") + b"\x0a\xc9\x02" + REQUEST + b"\x10\x90\x1c" and len(REQUEST) == 329


def test_the_answer_gives_the_certificate():
    certs = ac.chain(ANSWER)
    assert len(certs) == 1 and x509.load_der_x509_certificate(certs[0]).serial_number == int("5b41d85520c6ccc086aa82c12b0e45cc", 16)
    assert x509.load_pem_x509_certificate(ac.pem(certs).encode()).public_bytes(Encoding.DER) == certs[0]


def _framed(message):
    return b"\x00" + len(message).to_bytes(4, "big") + message


def _field(value, over=0):
    return b"\x0a" + ac._varint(len(value) + over) + value


CERT = ac.chain(ANSWER)[0]
BAD_ANSWERS = {
    "nothing": b"", "cut short": ANSWER[:-1], "more after it": ANSWER + b"\x18\x05", "compressed": b"\x01" + ANSWER[1:],
    "an empty message": _framed(b""), "no certificate": _framed(_field(b"\x18\x05")), "two certificates' answers": _framed(_field(_field(CERT)) * 2),
    "a certificate shorter than it says": _framed(_field(_field(CERT, over=1))), "a number that stops": _framed(_field(_field(CERT)) + b"\x18"),
    "a number without an end": _framed(_field(_field(CERT)) + b"\x98" + b"\x80" * 9 + b"\x00\x05"),
    "a kind of field these messages do not have": _framed(_field(_field(CERT)) + b"\x0d\x01"),
}


def test_the_answers_below_are_bad_for_one_thing_each():
    assert ac.chain(_framed(_field(_field(CERT)))) == [CERT] and ac.chain(_framed(_field(_field(CERT)) + b"\x18\x05")) == [CERT]


@pytest.mark.parametrize("what", list(BAD_ANSWERS))
def test_an_answer_that_is_not_whole_is_refused(what):
    with pytest.raises(ac.NotOurs):
        ac.chain(BAD_ANSWERS[what])


# ── the certificate ──────────────────────────────────────────────────────────────────────────────────────────────

NOW = datetime.datetime(2026, 12, 20, 4, 0, tzinfo=datetime.timezone.utc)
LATEST = int(NOW.timestamp()) + 600


def issued(names=(uri(AGENT),), key=KEY.public_key(), subject=((NameOID.ORGANIZATION_NAME, "SPIRE"),), ca=False, more=(), seconds=600, end=None):
    ours = ec.generate_private_key(ec.SECP256R1())
    b = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(*a) for a in subject])).issuer_name(x509.Name([]))
         .public_key(key).serial_number(7).not_valid_before(NOW).not_valid_after(end or NOW + datetime.timedelta(seconds=seconds)))
    if names:
        b = b.add_extension(x509.SubjectAlternativeName(list(names)), critical=False)
    if ca is not None:
        b = b.add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
    for extension in more:
        b = b.add_extension(extension, critical=False)
    return b.sign(ours, hashes.SHA256()).public_bytes(Encoding.DER)


def test_the_certificate_spire_gave_goes_out():
    cert, key = ac.chain(ANSWER)[0], ac.request(pem(REQUEST), AGENT)[1]
    ac.check(cert, AGENT, key, ENDS)
    with pytest.raises(ac.NotOurs, match="lives longer"):
        ac.check(cert, AGENT, key, ENDS - 1)
    ac.check(issued(), AGENT, POINT, LATEST)
    ac.check(issued(ca=None), AGENT, POINT, LATEST)                       # no word about a CA is no CA


@pytest.mark.parametrize("over, why", [
    (dict(names=(uri(SERVICE),)), "another name"), (dict(names=(uri(AGENT), uri(SERVICE))), "another name"), (dict(names=()), "another name"),
    (dict(names=(uri(AGENT), x509.DNSName("registry.example.org"))), "another name"),
    (dict(subject=((NameOID.COMMON_NAME, "registry.example.org"),)), "another name"),
    (dict(key=ec.generate_private_key(ec.SECP256R1()).public_key()), "another key"),
    (dict(ca=True), "a CA's"), (dict(more=[x509.OCSPNoCheck()]), "nobody asked for"), (dict(seconds=601), "lives longer"),
    (dict(end=datetime.datetime(2050, 1, 1, tzinfo=datetime.timezone.utc)), "cannot be read")])
def test_another_certificate_is_kept_back(over, why):
    with pytest.raises(ac.NotOurs, match=why):
        ac.check(issued(**over), AGENT, POINT, LATEST)


def test_a_certificate_that_cannot_be_read_is_kept_back():
    good = issued()
    body, algorithm, signature = [whole for _, whole, _ in ac._elements(ac._only(good, 0x30, "x"), "x")]
    fields = [whole for _, whole, _ in ac._elements(ac._only(body, 0x30, "x"), "x")]
    listed = ac._only(ac._only(fields[7], 0xA3, "x"), 0x30, "x")
    first = ac._elements(listed, "x")[0][1]
    twice = ac._der(0xA3, ac._der(0x30, listed, first))
    for bad in (good[:-1], good + b"\x05\x00", b"", ac._der(0x30, body), ac._der(0x30, ac._der(0x30, *fields[:7]), algorithm, signature),
                ac._der(0x30, ac._der(0x30, *fields[:7], twice), algorithm, signature),
                ac._der(0x30, ac._der(0x30, *fields[:7], b"\xa3\x00"), algorithm, signature),
                ac._der(0x30, ac._der(0x30, *fields[:4], ac._der(0x30, b"\x17\x03abc", b"\x17\x03abc"), *fields[5:]), algorithm, signature),
                ac._der(0x30, ac._der(0x30, *fields[:4], ac._der(0x30, b"\x04\x00", b"\x04\x0d261220040000Z"), *fields[5:]), algorithm, signature)):
        with pytest.raises(ac.NotOurs):
            ac.check(bad, AGENT, POINT, LATEST)


# ── the operation, on the runner ─────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def rig(tmp_path, monkeypatch):
    cfg = fr.Config(conf={"images": {}, "allowed_uids": [0, 1000]}, socket=str(tmp_path / "run" / "fr.sock"), state=str(tmp_path / "state"), driver="x",
                    teardown="x", python=sys.executable, stack_root=str(tmp_path), protected_list=str(tmp_path / "p"), template=str(tmp_path / "t"))
    os.makedirs(cfg.state)
    runner = fr.Runner(cfg)
    seen = {"exec": [], "asked": [], "bundle": {"rc": 0, "stdout": BUNDLE, "stderr": ""}, "answer": {"rc": 0, "answer": ANSWER, "stderr": ""}}
    monkeypatch.setattr(runner, "_frame_spire", lambda project: ("frame-spire-server", TD))
    monkeypatch.setattr(fr, "container_of_pid", lambda pid: "c" if pid == 4242 else None)
    monkeypatch.setattr(runner, "_project_of_container", lambda cid: "frame-1788464843")
    monkeypatch.setattr(runner, "_spire_exec", lambda spire, argv, stdin=None, timeout=30: seen["exec"].append((spire, argv)) or dict(seen["bundle"]))
    monkeypatch.setattr(runner, "_spire_sign", lambda spire, question, timeout=20: seen["asked"].append((spire, question)) or dict(seen["answer"]))
    monkeypatch.setattr(fr.time, "time", lambda: ENDS - 3600.0)
    return runner, seen, cfg


def ask(runner, **fields):
    req = {"op": "spire_x509_sign", "spiffe_id": AGENT, "ttl": 3600, "csr": pem(REQUEST), **fields}
    return runner.handle(req, 1000, fr.OPERATOR_OPS, pid=4242)


def test_an_agent_gets_its_certificate_and_the_audit_names_no_request(rig):
    runner, seen, cfg = rig
    out = ask(runner)
    assert out["rc"] == 0 and out["trust_domain"] == TD and out["bundle_pem"] == BUNDLE
    assert x509.load_pem_x509_certificate(out["svid_pem"].encode()).public_bytes(Encoding.DER) == ac.chain(ANSWER)[0]
    assert seen["exec"] == [("frame-spire-server", ["bundle", "show", "-format", "pem"])]
    assert seen["asked"] == [("frame-spire-server", ac.question(REQUEST, 3600))]
    said = [json.loads(line) for line in open(os.path.join(cfg.state, "audit.jsonl"))]
    assert [sorted(s) for s in said] == [["frame", "op", "project", "rc", "spiffe_id", "ts", "ttl", "uid"]]
    assert said[0]["op"] == "spire_x509_sign" and said[0]["spiffe_id"] == AGENT


@pytest.mark.parametrize("fields, why", [
    (dict(spiffe_id=SERVICE, csr=pem(OTHERS["a service's name"])), "is not under /agent/"),
    (dict(spiffe_id=OPERATOR, csr=pem(OTHERS["an operator's name"])), "is not under /agent/"),
    (dict(spiffe_id="spiffe://other.example.org/agent/a"), "not under this frame's trust domain"),
    (dict(spiffe_id=AGENT[:-1] + "2"), "not a request for this agent's certificate alone"),
    (dict(csr=pem(OTHERS["a service's name"])), "not a request for this agent's certificate alone"),
    (dict(csr=None), "not one PEM certificate request"), (dict(ttl=59), "outside"), (dict(ttl=86401), "outside"), (dict(ttl="long"), "not a number"),
    (dict(frame="other"), "not the calling frame")])
def test_what_may_not_be_asked_never_reaches_spire(rig, fields, why):
    runner, seen, _ = rig
    with pytest.raises(fr.Refused, match=why):
        ask(runner, **fields)
    assert seen["exec"] == [] and seen["asked"] == []


def test_it_is_served_on_the_operator_socket_only(rig):
    runner, _, _ = rig
    assert "spire_x509_sign" in fr.OPERATOR_OPS and "spire_x509_sign" not in fr.OPS
    with pytest.raises(fr.Refused, match="not served on this socket"):
        runner.handle({"op": "spire_x509_sign"}, 1000, fr.OPS, pid=4242)


def test_spires_own_refusal_is_passed_on(rig):
    runner, seen, _ = rig
    seen["answer"] = {"rc": 1, "answer": b"", "stderr": "failed to verify CSR signature"}
    assert {k: v for k, v in ask(runner).items() if k not in ("frame", "trust_domain")} == {"rc": 1, "stdout": "", "stderr": "failed to verify CSR signature"}


def test_without_a_trust_bundle_nothing_is_signed(rig):
    runner, seen, _ = rig
    seen["bundle"] = {"rc": 1, "stdout": "", "stderr": "no server"}
    assert ask(runner)["stderr"] == "no server" and seen["asked"] == []


def test_a_certificate_for_something_else_is_kept_back(rig, monkeypatch):
    runner, seen, _ = rig
    mine = pem(made())                                                    # my key; SPIRE's answer is for the recorded one
    out = ask(runner, csr=mine)
    assert out["rc"] == 1 and out["stderr"] == "SPIRE's answer is kept back: the certificate is for another key" and "svid_pem" not in out
    monkeypatch.setattr(fr.time, "time", lambda: ENDS - 3601.0)
    assert "lives longer" in ask(runner)["stderr"]
    seen["answer"]["answer"] = ANSWER[:-1]
    assert "cannot be read" in ask(runner)["stderr"]


# ── the call ─────────────────────────────────────────────────────────────────────────────────────────────────────

class _Ran:
    def __init__(self, returncode=0, stdout=b"", stderr=b""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


HEAD = b"HTTP/2 200 \r\ncontent-type: application/grpc\r\n"


def _call(tmp_path, monkeypatch, ran, pid=4711):
    runner = fr.Runner(fr.Config(conf={"images": {}}, state=str(tmp_path)))
    asked = []

    def run(cmd, **kw):
        asked.append((cmd, kw))
        if isinstance(ran, Exception):
            raise ran
        return ran
    monkeypatch.setattr(runner, "_docker_inspect", lambda name: {"State": {"Pid": pid}} if pid is not None else None)
    monkeypatch.setattr(fr.subprocess, "run", run)
    return runner._spire_sign("frame-spire-server", b"question"), asked


def test_the_call_is_one_argument_list_to_the_servers_own_socket(tmp_path, monkeypatch):
    out, asked = _call(tmp_path, monkeypatch, _Ran(stdout=ANSWER, stderr=HEAD + b"\r\ngrpc-status: 0\r\ngrpc-message: \r\n"))
    assert out == {"rc": 0, "answer": ANSWER, "stderr": ""}
    (cmd, kw), = asked
    assert cmd[:2] == ["curl", "-q"] and cmd[-1] == "http://localhost/spire.api.server.svid.v1.SVID/MintX509SVID"
    assert cmd[cmd.index("--unix-socket") + 1] == "/proc/4711/root/tmp/spire-server/private/api.sock" and kw["input"] == b"question" and "shell" not in kw


@pytest.mark.parametrize("ran, pid, rc, why", [
    (_Ran(stderr=HEAD + b"grpc-status: 3\r\ngrpc-message: failed to verify CSR signature%3A no%20\r\n\r\n"), 1, 1, "failed to verify CSR signature: no "),
    (_Ran(stdout=ANSWER, stderr=HEAD + b"\r\n"), 1, 1, "no reason given"),                            # no status is no success
    (_Ran(stdout=ANSWER, stderr=HEAD + b"\r\ngrpc-status: 13\r\ngrpc-message: \r\n"), 1, 1, "no reason given"),
    (_Ran(28, stderr=HEAD + b"\r\ngrpc-status: 0\r\ncurl: (28) Operation timed out\n"), 1, 28, "curl: (28) Operation timed out"),
    (_Ran(7, stderr=b"curl: (7) Couldn't connect to server\n"), 1, 7, "curl: (7) Couldn't connect to server"),
    (FileNotFoundError("curl"), 1, 127, "this host has no curl, which the frame runner needs for this"),
    (subprocess.TimeoutExpired("curl", 20), 1, 124, "frame-spire-server gave no answer within 20s"),
    (_Ran(), 0, 1, "frame-spire-server is not running"), (_Ran(), None, 1, "frame-spire-server is not running")])
def test_a_call_that_failed_says_why(tmp_path, monkeypatch, ran, pid, rc, why):
    out, asked = _call(tmp_path, monkeypatch, ran, pid)
    assert out == {"rc": rc, "answer": b"", "stderr": why} and len(asked) == (1 if pid else 0)
