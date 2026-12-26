"""87-HK: a private key in a TPM 2.0 or in a token (PKCS#11), against both in software: made there, used there, and a copy of the
box's disk beside another chip signs nothing. What happens when something is missing runs in a process of its own, because a
provider is loaded once per process."""
import base64
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import textwrap
import threading

import pytest

import chips

chips.wanted()

from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec, padding  # noqa: E402

from own_key_fake import read  # noqa: E402
from registry_tls import Authority, Registry, private_pem  # noqa: E402
from theprotocol import _chips, keys  # noqa: E402

AGENT = "spiffe://frame.example.org/agent/machine-1"


@pytest.fixture(scope="module")
def box(tmp_path_factory):
    """One box with both chips, as this test process sees them."""
    d = tmp_path_factory.mktemp("box")
    tpm, token = chips.Tpm(d / "tpm"), chips.Token(d / "hsm")
    os.environ["SOFTHSM2_CONF"] = str(token.conf)
    keys.configure(tpm2_tcti=tpm.tcti, pkcs11_module=token.module, pkcs11_pin=token.pin)
    yield type("Box", (), {"dir": d, "tpm": tpm, "token": token})
    tpm.close()


@pytest.fixture(scope="module")
def made(box):
    """One P-256 key in each chip."""
    return {keys.TPM2: keys.make(keys.TPM2), keys.PKCS11: keys.make(keys.PKCS11, token="box", label="machine", key_id="01")}


@pytest.fixture(scope="module")
def made_rsa(box):
    return {keys.TPM2: keys.make(keys.TPM2, rsa_bits=2048),
            keys.PKCS11: keys.make(keys.PKCS11, rsa_bits=2048, token="box", label="opc ua", key_id="a1")}


CHILD = """
import json
from theprotocol import keys

def why(f):
    try: f()
    except keys.KeyUnavailable as e: return str(e)
    return "no refusal"
"""


def elsewhere(code, **env):
    """Run a few lines in a process of their own; what they print as JSON."""
    r = subprocess.run([sys.executable, "-c", CHILD + textwrap.dedent(code)], capture_output=True, text=True, timeout=60, env={**os.environ, **env})
    assert r.returncode == 0, r.stderr[-800:]
    return json.loads(r.stdout.strip().splitlines()[-1])

KINDS = [keys.TPM2, keys.PKCS11]


# ── made there, used there ───────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind", KINDS)
def test_a_key_made_in_the_chip_signs_and_its_file_only_names_it(box, made, kind):
    pem = made[kind]
    assert keys.kind_of(pem) == kind
    key = keys.open_key(pem)
    assert (key.kind, key.alg, len(key.public_raw)) == (kind, keys.ES256, 33)
    sig = key.sign(b"a line of evidence")
    assert len(sig) == 64
    assert keys.verify(keys.ES256, key.public_raw, sig, b"a line of evidence")
    assert not keys.verify(keys.ES256, key.public_raw, sig, b"another line")
    with pytest.raises(ValueError):                     # no reader of key files takes it for a private key
        serialization.load_pem_private_key(pem.encode(), None)
    assert box.token.pin not in pem


def test_the_token_itself_says_that_the_key_was_made_there_and_cannot_leave(box, made):
    said = box.token.keys()
    assert "machine" in said and "never extractable" in said and "always sensitive" in said and "local" in said


def test_a_key_is_never_made_over_another_one_in_the_token(box, made):
    with pytest.raises(keys.KeyUnavailable, match="never made over another"):
        keys.make(keys.PKCS11, token="box", label="machine", key_id="01")


def test_a_key_the_tokens_own_tool_made_is_named_and_used(box):
    subprocess.run(["pkcs11-tool", "--module", box.token.module, "--token-label", "box", "--login", "--pin", box.token.pin, "--keypairgen",
                    "--key-type", "EC:prime256v1", "--label", "from the maker's tool", "--id", "77", "--usage-sign"],
                   env=box.token.env, check=True, capture_output=True)
    key = keys.open_key(keys.pkcs11_pem("box", "from the maker's tool"))
    assert keys.verify(key.alg, key.public_raw, key.sign(b"x"), b"x")


@pytest.mark.parametrize("kind", KINDS)
def test_a_key_that_is_opened_twice_goes_on_when_the_first_is_closed(box, made, kind):
    """As at a renewal: the old connection's key goes while the new one's is in use."""
    for _ in range(8):
        first = keys.open_key(made[kind])
        first.sign(b"x")
        second = keys.open_key(made[kind])
        del first
        assert keys.verify(second.alg, second.public_raw, second.sign(b"y"), b"y")


def test_a_tpm_key_with_a_password_of_its_own(box):
    pem = keys.make(keys.TPM2, password="one for this key")
    key = keys.open_key(pem, "one for this key")
    assert keys.verify(key.alg, key.public_raw, key.sign(b"x"), b"x")
    for wrong in ("another", None):                     # None: it is refused, and nobody is asked on the terminal
        with pytest.raises(keys.KeyUnavailable) as e:
            keys.open_key(pem, wrong)
        assert "password" in str(e.value) and "one for this key" not in str(e.value)


def test_the_last_try_of_a_tpm_is_never_used(tmp_path):
    """After a few wrong passwords a TPM refuses every key, also another program's: a service that starts again and again with a
    wrong one would stop the whole machine."""
    tpm = chips.Tpm(tmp_path / "tpm", tries=3)
    try:
        setting = f"keys.configure(tpm2_tcti={tpm.tcti!r})\nfrom theprotocol import _chips\n"
        guarded, right = elsewhere(setting + textwrap.dedent("""
            pem, plain = keys.make(keys.TPM2, password="right"), keys.make(keys.TPM2)
            keys.open_key(pem, "right")
            said = [why(lambda: keys.open_key(pem, w)) for w in ("wrong", None, "wrong", "wrong")]
            assert all("its password is wrong" in s for s in said[:2]) and "has counted 2 wrong passwords, and at 3" in said[2] and said[2] == said[3], said
            assert "forgets one every 1000 seconds" in said[2] and _chips._tpm_properties()[_chips._COUNTED] == 2
            keys.open_key(plain).sign(b"another key of this machine")
            print(json.dumps([pem, why(lambda: keys.open_key(pem, "right"))]))      # it was right here before: no guess
        """))
        assert right == "no refusal"
        again = setting + f"print(json.dumps(why(lambda: keys.open_key({guarded!r}, 'right'))))"
        assert "is not tried" in elsewhere(again)       # a process that does not know leaves the last try, also with the right one
        subprocess.run(["tpm2_dictionarylockout", "--clear-lockout"], env={**os.environ, "TPM2TOOLS_TCTI": tpm.tcti}, check=True, capture_output=True)
        assert elsewhere(again) == "no refusal"
    finally:
        tpm.close()


@pytest.mark.parametrize("rsa_bits", [None, 2048], ids=["P-256", "RSA"])
def test_a_tpm_keys_wrong_password_shows_at_the_start_and_not_at_every_handshake(box, ca, tmp_path, rsa_bits):
    pem = keys.make(keys.TPM2, rsa_bits=rsa_bits, password="right")
    folder = written(tmp_path, cert=ca.issue(keys.open_key(pem, "right").public, uris=[AGENT]), key=pem)
    pair = str(folder / "cert.pem"), str(folder / "key.pem")
    for wrong in ("wrong", None):
        with pytest.raises(keys.KeyUnavailable, match="the TPM did not sign: its password is wrong"):
            keys.open_key(pem, wrong)
        with pytest.raises(keys.KeyUnavailable, match="the TPM did not sign: its password is wrong"):
            keys.load_cert_chain(ssl.create_default_context(), *pair, wrong)
    keys.load_cert_chain(ssl.create_default_context(), *pair, "right")


def test_a_tpm_keys_file_says_whether_it_has_a_password(box, made):
    for pem, has in ((made[keys.TPM2], False), (keys.make(keys.TPM2, password="x"), True)):
        assert _chips.has_password(pem.encode()) is has
    raw = base64.b64decode("".join(made[keys.TPM2].splitlines()[1:-1]))
    silent = raw.replace(b"\xa0\x03\x01\x01\x01", b"", 1).replace(b"\xa0\x03\x01\x01\xff", b"", 1)
    assert len(silent) == len(raw) - 5 and _chips.has_password(b"-----\n" + base64.b64encode(silent) + b"\n-----\n")     # it may have one


# ── TLS ──────────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def ca():
    return Authority()


def written(folder, **files):
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (folder / f"{name}.pem").write_text(text)
    return folder


def shown(ctx, root, server):
    """Connect with `ctx` to a server that asks for a certificate: (the URIs the server read out of ours, the TLS version)."""
    srv = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    srv.load_cert_chain(server / "svid.pem", server / "key.pem")
    srv.load_verify_locations(cadata=root)
    srv.verify_mode = ssl.CERT_REQUIRED
    seen = {}
    with socket.create_server(("127.0.0.1", 0)) as s:
        def one():
            c, _ = s.accept()
            with srv.wrap_socket(c, server_side=True) as t:
                seen.update(t.getpeercert())
                t.sendall(b"ok")
        th = threading.Thread(target=one, daemon=True)
        th.start()
        with socket.create_connection(s.getsockname(), timeout=10) as c, ctx.wrap_socket(c, server_hostname="localhost") as t:
            assert t.recv(2) == b"ok"
            version = t.version()
        th.join(10)
    return [v for k, v in seen.get("subjectAltName", ()) if k == "URI"], version


def handshake(folder, root, server, version):
    ctx = ssl.create_default_context(cadata=root)
    ctx.minimum_version = ctx.maximum_version = version
    keys.load_cert_chain(ctx, str(folder / "svid.pem"), str(folder / "key.pem"))
    uris, spoken = shown(ctx, root, server)
    assert spoken == {ssl.TLSVersion.TLSv1_2: "TLSv1.2", ssl.TLSVersion.TLSv1_3: "TLSv1.3"}[version]
    return uris


@pytest.fixture(scope="module")
def server(ca, tmp_path_factory):
    key = ec.generate_private_key(ec.SECP256R1())
    return written(tmp_path_factory.mktemp("server"), svid=ca.issue(key.public_key(), dns=["localhost"], server=True), key=private_pem(key))


@pytest.mark.parametrize("version", [ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_3], ids=["1.2", "1.3"])
@pytest.mark.parametrize("kind", KINDS)
def test_a_tls_connection_signed_in_the_chip(box, made, ca, server, tmp_path, kind, version):
    key = keys.open_key(made[kind])
    folder = written(tmp_path, svid=ca.issue(key.public, uris=[AGENT]), key=made[kind])
    assert handshake(folder, ca.root, server, version) == [AGENT]


@pytest.mark.parametrize("kind", KINDS)
def test_two_tls_connections_share_a_key_and_one_of_them_goes(box, made, ca, server, tmp_path, kind):
    """As at a renewal: the new certificate is for the same key."""
    folder = written(tmp_path, svid=ca.issue(keys.open_key(made[kind]).public, uris=[AGENT]), key=made[kind])

    def ready():
        ctx = ssl.create_default_context(cadata=ca.root)
        keys.load_cert_chain(ctx, str(folder / "svid.pem"), str(folder / "key.pem"))
        return ctx
    held = [ready()]
    for _ in range(4):
        assert shown(held[0], ca.root, server)[0] == [AGENT]
        held.append(ready())
        del held[0]


def test_a_key_in_a_file_connects_as_before_beside_both_chips(box, made, ca, server, tmp_path):
    for pem in made.values():
        keys.open_key(pem)                              # both providers are loaded
    key = ec.generate_private_key(ec.SECP256R1())
    folder = written(tmp_path, svid=ca.issue(key.public_key(), uris=[AGENT]), key=private_pem(key))
    assert handshake(folder, ca.root, server, ssl.TLSVersion.TLSv1_3) == [AGENT]


# ── the one this is for: a copy of the disk without its chip ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind", KINDS)
def test_a_copy_of_the_disk_beside_another_chip_signs_nothing_and_does_not_connect(box, made, ca, tmp_path, kind):
    key = keys.open_key(made[kind])
    folder = written(tmp_path / "copy", svid=ca.issue(key.public, uris=[AGENT]), key=made[kind])
    other, token = chips.Tpm(tmp_path / "tpm"), chips.Token(tmp_path / "hsm")        # another box: the same label, the same PIN, other chips
    try:
        out = elsewhere(f"""
            import ssl
            keys.configure(tpm2_tcti={other.tcti!r}, pkcs11_module={token.module!r}, pkcs11_pin={token.pin!r})
            pem = open({str(folder / 'key.pem')!r}).read()
            print(json.dumps([why(lambda: keys.open_key(pem)),
                              why(lambda: keys.load_cert_chain(ssl.create_default_context(), {str(folder / 'svid.pem')!r}, {str(folder / 'key.pem')!r}))]))
        """, SOFTHSM2_CONF=str(token.conf))
    finally:
        other.close()
    assert ("another TPM made it" if kind == keys.TPM2 else "has no key pkcs11:token=box;object=machine") in out[0]
    assert out[1] == out[0]                             # a TLS connection says the same


# ── the agent's certificate ──────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def registry(tmp_path, monkeypatch):
    r = Registry(tmp_path / "registry")
    monkeypatch.setenv("SSL_CERT_FILE", r.root_file)
    yield r
    r.close()


PROXY = """
import asyncio, ssl
from theprotocol.proxy.identity import Identity
from theprotocol.proxy.registry import RegistryClient

async def proxy(url, disk, calls, beside=None):
    who = Identity(url, "did:x", mtls_dir=disk + "/certs", private_key=open(disk + "/agent.pem").read(), sign_in="key")
    client, held = RegistryClient(who), ssl.create_default_context()
    if beside:                      # a machine's connection that shows a certificate of its own all the while
        keys.load_cert_chain(held, beside + "/svid.pem", beside + "/key.pem")
    for n in range(calls):
        who.invalidate()
        await who.iron.enroll(await who.token())
        await client.call("GET", f"/call/{n}")
    await client.aclose()
    return calls
"""


@pytest.mark.parametrize("kind", KINDS)
def test_the_agent_signs_in_with_its_key_in_the_chip_and_renews_its_certificate_for_it(box, registry, ca, tmp_path, kind):
    """The other connection of the box holds a second key in the same TPM: that is all the room there is."""
    (tmp_path / "agent.pem").write_text(keys.make(kind, **({} if kind == keys.TPM2 else {"token": "box", "label": "agent"})))
    machine = keys.make(kind, **({} if kind == keys.TPM2 else {"token": "box", "label": "broker"}))
    beside = written(tmp_path / "broker", key=machine, svid=ca.issue(keys.open_key(machine).public, uris=[AGENT]))
    out = elsewhere(PROXY + f"""
keys.configure(tpm2_tcti={box.tpm.tcti!r}, pkcs11_module={box.token.module!r}, pkcs11_pin={box.token.pin!r})
print(json.dumps(asyncio.run(proxy({registry.url!r}, {str(tmp_path)!r}, 4, {str(beside)!r}))))
""")
    assert out == 4
    assert [registry.calls(f"/call/{n}")[0].serial_number for n in range(4)] == [c.serial_number for c in registry.issued]
    own = keys.open_key((tmp_path / "agent.pem").read_text()).public
    assert all(c.public_key() == own for c in registry.issued)
    signed = [read(form["client_assertion"]) for form in registry.forms]
    assert len(signed) == 4 and all(by(own) for _, _, by in signed) and len({claims["jti"] for _, claims, _ in signed}) == 4
    assert all(set(a) == {"csr"} for a in registry.asked) and (tmp_path / "certs" / "key.pem").read_text() == (tmp_path / "agent.pem").read_text()


@pytest.mark.parametrize("kind", KINDS)
def test_a_copy_of_the_proxys_disk_without_its_chip_can_use_none_of_its_keys(box, registry, tmp_path, kind):
    """The agent's own key, which signs it in and which its certificate is for, the key of the evidence, and an MQTT and an OPC UA
    connection's. There is no client secret on this disk: a proxy that signs in with its key needs none."""
    disk, names = tmp_path / "disk", ["agent", "evidence", "mqtt", "opcua"]
    disk.mkdir()
    for name in names:
        where = {} if kind == keys.TPM2 else {"token": "box", "label": f"{name} {tmp_path.name}"}
        (disk / f"{name}.pem").write_text(keys.make(kind, rsa_bits=2048 if name == "opcua" else None, **where))
    uses = """
def use(disk, name): keys.certificate_request(keys.open_key(open(f"{disk}/{name}.pem").read()), common_name=name)
"""
    setting = "keys.configure(tpm2_tcti={!r}, pkcs11_module={!r}, pkcs11_pin={!r})\n"
    out = elsewhere(PROXY + uses + setting.format(box.tpm.tcti, box.token.module, box.token.pin)
                    + f"print(json.dumps([asyncio.run(proxy({registry.url!r}, {str(disk)!r}, 1)), *[use({str(disk)!r}, n) for n in {names!r}]]))")
    assert out == [1, None, None, None, None] and len(registry.issued) == 1     # at home each of them works
    copy = tmp_path / "copy"
    shutil.copytree(disk, copy)                         # everything on the disk: the key's PEM, the certificate, the bundle
    other, token = chips.Tpm(tmp_path / "tpm"), chips.Token(tmp_path / "hsm")
    try:
        out = elsewhere(PROXY + uses + setting.format(other.tcti, token.module, token.pin) + f"""
from types import SimpleNamespace
def sign_in(): asyncio.run(proxy({registry.url!r}, {str(copy)!r}, 1))
def renew():
    "somebody has a token of the agent's too"
    who = Identity({registry.url!r}, "did:x", mtls_dir={str(copy / 'certs')!r}, private_key=open({str(copy / 'agent.pem')!r}).read())
    asyncio.run(who.iron.enroll("a.b.c"))
def present():
    "the certificate on the copied disk is valid for a while yet"
    who = Identity({registry.url!r}, "did:x", "client", "secret", mtls_dir={str(copy / 'certs')!r})
    who.iron.last_enrollment = SimpleNamespace(has_files=True)
    asyncio.run(RegistryClient(who)._client())
print(json.dumps([why(sign_in), why(renew), why(present), *[why(lambda: use({str(copy)!r}, n)) for n in {names!r}]]))
""", SOFTHSM2_CONF=str(token.conf))
    finally:
        other.close()
    reason = "another TPM made it" if kind == keys.TPM2 else "has no key pkcs11:"
    assert len(out) == 7 and all(reason in o for o in out), out
    assert (len(registry.forms), len(registry.issued), len([c for _, c in registry.seen if c])) == (1, 1, 1), "the registry saw the agent at home alone"


# ── the evidence export ──────────────────────────────────────────────────────────────────────────────────────────────

EXPORT = """
import asyncio
from theprotocol.proxy.evidence import EvidenceSink, verify
from theprotocol.proxy.plugins import Event, PluginError
from theprotocol.proxy.testing import FakeContext

async def export(disk, state, *numbers):
    ctx = FakeContext(secrets={"file:evidence.pem": open(disk + "/evidence.pem").read()})
    ctx.state.data.update(state)
    sink = EvidenceSink({"dir": disk + "/export", "signing_key": "file:evidence.pem"}, ctx)
    try: await sink.start()
    except PluginError as e: return {"refused": str(e)}
    for n in numbers:
        await sink.deliver(Event(event_id=f"e{n}", event_type="t", aggregate_id="a", data={"n": n}), key=f"k{n}", dry_run=False)
    anchor = await sink.anchor()
    pinned = {k: anchor[k] for k in ("key_id", "public_key", "alg")}
    listing = {"agent_did": ctx.agent_did, "keys": [pinned], "anchors": [{k: v for k, v in anchor.items() if k != "public_key"}]}
    problems, summary = verify(disk + "/export", anchors=listing)
    return {"problems": problems, "alg": summary["alg"], "lines": summary["lines"], "checked": summary["anchors"]["checked"],
            "key": len(anchor["public_key"]), "state": ctx.state.data}
"""


@pytest.mark.parametrize("kind", KINDS)
def test_the_evidence_is_signed_in_the_chip_and_a_copied_export_goes_no_further(box, tmp_path, kind):
    disk = tmp_path / "disk"
    disk.mkdir()
    (disk / "evidence.pem").write_text(keys.make(kind, **({} if kind == keys.TPM2 else {"token": "box", "label": "evidence"})))
    setting = "keys.configure(tpm2_tcti={!r}, pkcs11_module={!r}, pkcs11_pin={!r})\n"
    out = elsewhere(EXPORT + setting.format(box.tpm.tcti, box.token.module, box.token.pin)
                    + f"print(json.dumps(asyncio.run(export({str(disk)!r}, {{}}, 1, 2, 3))))")
    assert (out["problems"], out["alg"], out["lines"], out["checked"], out["key"]) == ([], "ES256", 3, 1, 44)
    copy = tmp_path / "copy"
    shutil.copytree(disk, copy)
    other, token = chips.Tpm(tmp_path / "tpm"), chips.Token(tmp_path / "hsm")
    try:
        cut = elsewhere(EXPORT + setting.format(other.tcti, token.module, token.pin)
                        + f"print(json.dumps(asyncio.run(export({str(copy)!r}, {out['state']!r}, 4))))", SOFTHSM2_CONF=str(token.conf))
    finally:
        other.close()
    assert "the evidence signing key cannot be used" in cut["refused"]
    assert ("another TPM made it" if kind == keys.TPM2 else "has no key pkcs11:") in cut["refused"]
    assert len((copy / "export" / next(f.name for f in (copy / "export").glob("evidence-*.jsonl"))).read_text().splitlines()) == 3
    # at home the export goes on
    out = elsewhere(EXPORT + setting.format(box.tpm.tcti, box.token.module, box.token.pin)
                    + f"print(json.dumps(asyncio.run(export({str(disk)!r}, {out['state']!r}, 4))))")
    assert (out["problems"], out["lines"]) == ([], 4)


# ── RSA, as OPC UA asks for it ───────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind", KINDS)
def test_an_rsa_key_signs_and_decrypts_with_opc_uas_paddings(box, made_rsa, kind):
    key = keys.open_key(made_rsa[kind])
    h = key.rsa_handle()
    assert (key.alg, h.key_size) == ("RSA", 2048)
    for pad in (padding.PKCS1v15(), padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32)):
        key.public.verify(h.sign(b"a channel", pad, hashes.SHA256()), b"a channel", pad, hashes.SHA256())
    for md in (hashes.SHA1(), hashes.SHA256()):
        pad = padding.OAEP(mgf=padding.MGF1(md), algorithm=md, label=None)
        sealed = key.public.encrypt(b"a nonce of 32 bytes, as it happens", pad)
        if kind == keys.PKCS11 and md.name == "sha256":         # SoftHSM decrypts with SHA-1 only (two of the three policies)
            with pytest.raises(keys.KeyUnavailable, match="the token did not decrypt"):
                h.decrypt(sealed, pad)
        else:
            assert h.decrypt(sealed, pad) == b"a nonce of 32 bytes, as it happens"
    with pytest.raises(keys.KeyUnavailable, match="signs with a padding"):
        key.sign(b"x")


# ── a machine's connections: MQTT and OPC UA ─────────────────────────────────────────────────────────────────────────

METERS = "urn:plant:meters"


@pytest.mark.parametrize("which", ["P-256", "RSA"])
@pytest.mark.parametrize("kind", KINDS)
def test_an_mqtt_connection_shows_a_certificate_for_a_key_in_the_chip(box, made, made_rsa, ca, server, tmp_path, kind, which):
    from theprotocol.proxy.sources.mqtt import tls_context
    pem = {"P-256": made, "RSA": made_rsa}[which][kind]
    csr = x509.load_pem_x509_csr(keys.certificate_request(keys.open_key(pem), common_name="meters", uris=[METERS]).encode())
    assert csr.is_signature_valid                       # what the broker's authority is sent
    folder = written(tmp_path, meters=ca.issue(csr.public_key(), uris=[METERS]), root=ca.root)
    ctx = tls_context(ca_file=str(folder / "root.pem"), cert_file=str(folder / "meters.pem"), private_key=pem)
    assert shown(ctx, ca.root, server)[0] == [METERS]


def test_an_mqtt_key_that_cannot_be_used_is_named_at_the_start(box, made, ca, tmp_path):
    from theprotocol.proxy.plugins import PluginError
    from theprotocol.proxy.sources.mqtt import tls_context
    folder = written(tmp_path, meters=ca.issue(keys.open_key(made[keys.TPM2]).public, uris=[METERS]))
    with pytest.raises(PluginError, match=r"mqtt: tls\.private_key: the token 'box' has no key pkcs11:token=box;object=meters"):
        tls_context(cert_file=str(folder / "meters.pem"), private_key=keys.pkcs11_pem("box", "meters"))
    with pytest.raises(PluginError, match=r"mqtt: tls\.private_key: the certificate .*meters\.pem belongs to another key"):
        tls_context(cert_file=str(folder / "meters.pem"), private_key=made[keys.PKCS11])


URI, POLICIES = "urn:plant:press-1:proxy", ["Basic256Sha256", "Aes128_Sha256_RsaOaep", "Aes256_Sha256_RsaPss"]


@pytest.fixture(scope="module", params=KINDS)
def press(request, box, made_rsa, tmp_path_factory):
    """The press cell's machine as a server process of its own, and one user: the holder of the certificate for this chip's key."""
    import opcua_fake
    import opcua_server
    d, kind = tmp_path_factory.mktemp("press"), request.param
    pki = opcua_fake.make_pki(d)
    pem = keys.self_signed(keys.open_key(made_rsa[kind]), common_name="press-1 proxy", uri=URI, days=30, dns=["localhost"])
    written(d, ours=pem, key=made_rsa[kind])
    (d / "ours.der").write_bytes(x509.load_pem_x509_certificate(pem.encode()).public_bytes(serialization.Encoding.DER))
    s = opcua_server.ServerProc(str(d), user_cert=str(d / "ours.der"))
    yield type("Press", (), {"kind": kind, "server": s, "security": {
        "certificate_file": str(d / "ours.pem"), "private_key": f"file:{d / 'key.pem'}", "server_certificates": [pki["server"]]}})
    s.close()


def opc_ua(press, policy, sink=False):
    from theprotocol.proxy.sinks.opcua import OpcUaSink
    from theprotocol.proxy.sources.opcua import OpcUaSource
    from theprotocol.proxy.testing import FakeContext
    where = {"endpoint": press.server.endpoint, "security": {**press.security, "policy": policy}, "user": {"certificate": True},
             "timeout_s": 10}
    if sink:
        return OpcUaSink({**where, "park": {"write": {"node": "nsu=urn:plant:press;s=Press1.ParkRequest", "value": True}}}, FakeContext())
    return OpcUaSource({**where, "publishing_ms": 100, "nodes": [{"name": "state", "node": "nsu=urn:plant:press;s=Press1.State", "sampling_ms": 50}]},
                       FakeContext())


@pytest.mark.parametrize("policy", POLICIES)
async def test_a_machine_is_read_over_opc_ua_with_a_key_in_the_chip(press, policy):
    """The channel is signed and opened in the chip, and so is the user's proof: the same certificate."""
    from theprotocol.proxy.plugins import PluginError
    if press.kind == keys.PKCS11 and policy == "Aes256_Sha256_RsaPss":
        for sink in (False, True):                      # SoftHSM decrypts with SHA-1 only: this policy is refused before a connection
            with pytest.raises(PluginError, match="opcua: private key: it cannot do what the policy Aes256_Sha256_RsaPss asks of it: the token did not decrypt"):
                await opc_ua(press, policy, sink).start()
        return
    from opcua_fake import Reader
    src = opc_ua(press, policy)
    await src.start()
    try:
        record, = await Reader(src).take(1, timeout=20)
        assert (record.payload["name"], record.payload["value"]) == ("state", "Idle")
        assert "in a" not in repr(src._key) and "signs and decrypts" in repr(src._key)
    finally:
        await src.stop()


async def test_an_opc_ua_connection_says_that_the_chip_is_what_fails(press):
    from theprotocol.proxy.opcua.link import AsyncuaLink, LinkError
    src = opc_ua(press, "Basic256Sha256")
    await src.start()
    await src.stop()

    class Gone:
        key_size = 2048

        def sign(self, *_):
            raise keys.KeyUnavailable("the token 'box' is not there")
        decrypt = sign
    import dataclasses
    with pytest.raises(LinkError, match="our private key cannot be used now: the token 'box' is not there"):
        await AsyncuaLink(dataclasses.replace(src._settings, key=Gone())).open()


# ── the request for a certificate ────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind", KINDS)
def test_the_request_is_signed_in_the_chip_and_says_the_name_and_nothing_else(box, made, kind):
    key = keys.open_key(made[kind])
    csr = x509.load_pem_x509_csr(keys.certificate_request(key, uris=[AGENT]).encode())
    assert csr.is_signature_valid and csr.public_key() == key.public
    assert csr.subject == x509.Name([]) and len(csr.attributes) == 1 and len(csr.extensions) == 1
    assert list(csr.extensions[0].value) == [x509.UniformResourceIdentifier(AGENT)]


@pytest.mark.parametrize("kind", KINDS)
def test_an_opc_ua_certificate_is_signed_by_its_own_key_in_the_chip(box, made, made_rsa, kind):
    key = keys.open_key(made_rsa[kind])
    cert = x509.load_pem_x509_certificate(keys.self_signed(key, common_name="press-1 proxy", uri=URI, days=90).encode())
    cert.verify_directly_issued_by(cert)
    assert cert.public_key() == key.public and (cert.not_valid_after_utc - cert.not_valid_before_utc).days == 90
    said = {type(e.value).__name__: e.value for e in cert.extensions}
    assert list(said["SubjectAlternativeName"]) == [x509.UniformResourceIdentifier(URI)] and said["BasicConstraints"].ca is False
    uses = said["KeyUsage"]
    assert uses.digital_signature and uses.content_commitment and uses.key_encipherment and uses.data_encipherment
    for wrong in ({"days": 0}, {"days": 4000}, {"uri": ""}, {"common_name": ""}):
        with pytest.raises(keys.KeyUnavailable, match="1 to 3650 days"):
            keys.self_signed(key, **{"common_name": "n", "uri": URI, "days": 30, **wrong})
    with pytest.raises(keys.KeyUnavailable, match="take an RSA key"):
        keys.self_signed(keys.open_key(made[kind]), common_name="n", uri=URI, days=30)


# ── the commands ─────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def tp_proxy(box, tmp_path):
    """Run `tp-proxy` in an empty folder that has a recipe naming this box's chips, and the PIN in a file."""
    (tmp_path / "pin").write_text(f"{box.token.pin}\n")
    (tmp_path / "proxy.yaml").write_text(json.dumps({"version": 1, "name": "box", "keys": {
        "tpm2": {"tcti": box.tpm.tcti}, "pkcs11": {"module": box.token.module, "pin": "file:pin"}}}))

    def run(*argv, **env):
        r = subprocess.run([sys.executable, "-m", "theprotocol.proxy.cli", *argv], cwd=tmp_path, capture_output=True, text=True, timeout=120,
                           env={**os.environ, **env})
        assert "Traceback" not in r.stderr and box.token.pin not in r.stderr + r.stdout, r.stderr[-800:]
        return r.returncode, r.stdout, r.stderr
    return run


@pytest.mark.parametrize("rsa", [False, True], ids=["P-256", "RSA"])
@pytest.mark.parametrize("kind", KINDS)
def test_tp_proxy_makes_a_key_in_the_chip_and_its_certificate(box, tp_proxy, tmp_path, kind, rsa):
    where = ["--tcti", box.tpm.tcti] if kind == keys.TPM2 else ["--module", box.token.module, "--pin", "file:pin", "--token", "box", "--label", f"made {rsa}"]
    code, out, err = tp_proxy("keygen", "machine.pem", "--in", kind, *where, *(["--rsa", "2048"] if rsa else []))
    assert code == 0, err
    said, key = json.loads(out), keys.open_key((tmp_path / "machine.pem").read_text())
    assert (said["written"], said["in"], said["alg"]) == ("machine.pem", kind, key.alg) and key.alg == ("RSA" if rsa else "ES256")
    assert base64.b64decode(said["public_key"]) == key.public_raw and key.kind == kind
    code, out, err = tp_proxy("csr", "machine.pem", "--spec", "proxy.yaml", "--name", "meters", "--uri", METERS)
    csr = x509.load_pem_x509_csr(out.encode())
    assert code == 0 and csr.is_signature_valid and csr.public_key() == key.public
    code, out, err = tp_proxy("csr", "machine.pem", "--spec", "proxy.yaml", "--name", "press-1 proxy", "--uri", URI, "--self-signed", "30")
    assert (code == 0 and x509.load_pem_x509_certificate(out.encode()).public_key() == key.public) if rsa else (code == 1 and "take an RSA key" in err)
    before = (tmp_path / "machine.pem").read_text()
    code, _, err = tp_proxy("keygen", "machine.pem", "--in", kind, *where[:-1], "another")
    assert code == 1 and "never written over" in err and (tmp_path / "machine.pem").read_text() == before
    if kind == keys.PKCS11:                             # and no key was made in the token for a file that could not be written
        with pytest.raises(keys.KeyUnavailable, match="has no key"):
            keys.open_key(keys.pkcs11_pem("box", "another"))


def test_tp_proxy_names_a_key_the_tokens_own_tool_made(box, tp_proxy, tmp_path):
    where = ["--in", "pkcs11", "--spec", "proxy.yaml", "--token", "box", "--label", "by the maker", "--existing"]
    code, _, err = tp_proxy("keygen", "theirs.pem", *where)
    assert code == 1 and "the token 'box' has no key" in err and not (tmp_path / "theirs.pem").exists()
    subprocess.run(["pkcs11-tool", "--module", box.token.module, "--token-label", "box", "--login", "--pin", box.token.pin, "--keypairgen",
                    "--key-type", "EC:prime256v1", "--label", "by the maker", "--id", "78", "--usage-sign"],
                   env=box.token.env, check=True, capture_output=True)
    code, out, err = tp_proxy("keygen", "theirs.pem", *where)
    assert code == 0 and base64.b64decode(json.loads(out)["public_key"]) == keys.open_key((tmp_path / "theirs.pem").read_text()).public_raw


def test_tp_proxy_makes_a_tpm_key_with_a_password(tp_proxy, tmp_path):
    code, _, err = tp_proxy("keygen", "guarded.pem", "--in", "tpm2", "--spec", "proxy.yaml", "--password", "env:KEY_PW", KEY_PW="a password")
    assert code == 0, err
    asked = ["csr", "guarded.pem", "--spec", "proxy.yaml", "--name", "n"]
    assert tp_proxy(*asked, "--password", "env:KEY_PW", KEY_PW="a password")[0] == 0
    code, out, err = tp_proxy(*asked)
    assert (code, out) == (1, "") and "its password is wrong" in err
    assert len(err.splitlines()) == 1, err              # one sentence, and not the TPM libraries' own lines, until they are asked for
    assert len(tp_proxy(*asked, TSS2_LOG="all+ERROR")[2].splitlines()) > 1


# ── the room of a TPM ────────────────────────────────────────────────────────────────────────────────────────────────

def test_keys_that_are_not_for_tls_each_have_a_connection_of_their_own(box):
    """A connection holds two keys at most; ten are open here at the same time."""
    held = [keys.open_key(keys.make(keys.TPM2)) for _ in range(10)]
    for key in held:
        assert keys.verify(key.alg, key.public_raw, key.sign(b"x" * 5000), b"x" * 5000)


def test_tls_connections_hold_two_keys_of_a_tpm_at_a_time_and_a_third_is_told_so(box, ca, tmp_path):
    out = elsewhere(f"""
        import ssl
        from cryptography import x509
        keys.configure(tpm2_tcti={box.tpm.tcti!r})
        held = []
        def load(n):
            ctx = ssl.create_default_context()
            keys.load_cert_chain(ctx, f"{tmp_path}/{{n}}/svid.pem", f"{tmp_path}/{{n}}/key.pem")
            held.append(ctx)
        said = [why(lambda: load(n)) for n in range(3)]
        del held[0]
        print(json.dumps(said + [why(lambda: load(2))]))
    """ if [written(tmp_path / str(n), key=(pem := keys.make(keys.TPM2)), svid=ca.issue(keys.open_key(pem).public, uris=[AGENT])) for n in range(3)] else "")
    assert out[:2] == ["no refusal"] * 2 and "two keys of a TPM at a time" in out[2]
    assert out[3] == "no refusal"                       # room again, once a connection's context has gone


def test_a_bare_tpm_takes_one_connection_and_every_key_shares_it(tmp_path):
    tpm = chips.Tpm(tmp_path / "tpm", manager=False)
    try:
        out = elsewhere(f"""
            keys.configure(tpm2_tcti={tpm.tcti!r})
            from theprotocol import _chips
            a, b = keys.make(keys.TPM2), keys.make(keys.TPM2)
            held = [keys.open_key(a), keys.open_key(b)]
            out = [keys.verify(k.alg, k.public_raw, k.sign(b"x"), b"x") for k in held] + [why(lambda: keys.open_key(a))]
            del held
            print(json.dumps(out + [why(lambda: keys.open_key(keys.make(keys.TPM2, password="x"), w)) for w in ("x", "y")] + [_chips._tpm_properties()]))
        """)
    finally:
        tpm.close()
    assert out[:2] == [True, True] and "it has no room" in out[2]
    assert out[3] == "no refusal" and "its password is wrong" in out[4] and out[5] == {}    # what it has counted takes a second one


def test_a_key_made_under_one_that_is_kept_in_the_tpm(box):
    subprocess.run("set -e; cd {d}; export TPM2TOOLS_TCTI={t!r}; tpm2_createprimary -Q -C o -g sha256 -G ecc -c p.ctx; tpm2_evictcontrol -Q -C o -c p.ctx 0x81000001"
                   .format(d=box.tpm.folder, t=box.tpm.tcti), shell=True, check=True, capture_output=True)
    pem = keys.make(keys.TPM2, parent="0x81000001")
    key = keys.open_key(pem)
    assert keys.verify(key.alg, key.public_raw, key.sign(b"x"), b"x")
    with pytest.raises(keys.KeyUnavailable, match="a handle like 0x81000001"):
        keys.make(keys.TPM2, parent="the first one")


# ── when something is missing or wrong: one sentence each ────────────────────────────────────────────────────────────

def test_a_wrong_pin_is_tried_once_and_is_never_shown(box, made):
    """Every wrong try counts in a token, and after a few it locks itself."""
    log = box.dir / "provider.log"
    out = elsewhere(f"""
        keys.configure(pkcs11_module={box.token.module!r}, pkcs11_pin="not the PIN")
        print(json.dumps([why(lambda: keys.open_key({made[keys.PKCS11]!r})) for _ in range(3)]))
    """, PKCS11_PROVIDER_DEBUG=f"file:{log},level:2")
    assert "does not take the PIN" in out[0] and len(set(out)) == 1 and "not the PIN" not in str(out).replace("take the PIN", "")
    assert log.read_text(errors="replace").count("Calling C_Login") == 1
    assert keys.open_key(made[keys.PKCS11]).sign(b"x")  # the token is as it was


def test_a_token_that_is_not_there_and_a_key_it_does_not_have(box, made):
    with pytest.raises(keys.KeyUnavailable, match=r"no token named 'another box' is there \(the library shows: 'box'"):
        keys.open_key(keys.pkcs11_pem("another box", "machine"))
    with pytest.raises(keys.KeyUnavailable, match="the token 'box' has no key pkcs11:token=box;object=nobody;type=private"):
        keys.open_key(keys.pkcs11_pem("box", "nobody"))
    said = elsewhere(f"keys.configure(pkcs11_module={box.token.module!r})\nprint(json.dumps(why(lambda: keys.open_key({made[keys.PKCS11]!r}))))")
    assert "no PIN is set" in said


def test_a_certificate_for_another_key_is_named(box, made, ca, tmp_path):
    folder = written(tmp_path, svid=ca.issue(keys.open_key(made[keys.PKCS11]).public, uris=[AGENT]), key=made[keys.TPM2])
    with pytest.raises(keys.KeyUnavailable, match="svid.pem belongs to another key"):
        keys.load_cert_chain(ssl.create_default_context(), str(folder / "svid.pem"), str(folder / "key.pem"))


def test_no_tpm_no_provider_no_library_no_setting(box, made, tmp_path):
    def asked(pem, setting="pass", **env):
        return elsewhere(f"{setting}\nprint(json.dumps(why(lambda: keys.open_key({pem!r}))))", **env)
    tpm, token = made[keys.TPM2], made[keys.PKCS11]
    assert "no TPM answers here (device:/dev/there-is-none)" in asked(tpm, "keys.configure(tpm2_tcti='device:/dev/there-is-none')")
    (tmp_path / "empty").mkdir()
    for pem, package in ((tpm, "tpm2-openssl"), (token, "pkcs11-provider")):
        none = asked(pem, f"keys.configure(pkcs11_module={box.token.module!r})", OPENSSL_MODULES=str(tmp_path / "empty"))
        assert "is not installed here" in none and package in none
    assert "keys.pkcs11.module" in asked(token)
    assert "/nowhere.so is not there" in asked(token, "keys.configure(pkcs11_module='/nowhere.so')")
    (tmp_path / "broken.so").write_text("not a library")
    assert "does not start" in asked(token, f"keys.configure(pkcs11_module={str(tmp_path / 'broken.so')!r})")


def test_a_setting_cannot_change_once_the_provider_is_loaded(box, made):
    keys.ready(keys.TPM2)
    with pytest.raises(keys.KeyUnavailable, match="loaded already"):
        keys.configure(tpm2_tcti="device:/dev/tpm7")
    keys.configure(tpm2_tcti=box.tpm.tcti)              # the same one is no change


def test_the_pin_is_kept_no_longer_than_the_token_needs_it(box, made):
    """Also when it is given again, by a second proxy in the same process, say."""
    assert keys.open_key(made[keys.PKCS11]).sign(b"x") and _chips._settings["pin"] is None
    keys.configure(pkcs11_module=box.token.module, pkcs11_pin=box.token.pin)
    assert _chips._settings["pin"] is None and keys.open_key(made[keys.PKCS11]).sign(b"x")


def test_many_threads_sign_at_the_same_time(box, made):
    for kind in KINDS:
        key, bad = keys.open_key(made[kind]), []

        def work(n):
            for i in range(5):
                data = f"{n}-{i}".encode()
                if not keys.verify(keys.ES256, key.public_raw, key.sign(data), data):
                    bad.append(data)
        ts = [threading.Thread(target=work, args=(n,)) for n in range(6)]
        [t.start() for t in ts]
        [t.join(60) for t in ts]
        assert not bad and not any(t.is_alive() for t in ts)
