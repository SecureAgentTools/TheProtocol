"""87-HK: where a recipe says where the box's chips are (`keys`), the agent's own key as what its certificate is for
(`identity.private_key` with `identity.mtls`), and the two commands that make a key and ask for its certificate. Without a chip:
the chips' own tests are test_keys_in_a_chip.py. The same key as what signs the agent in: test_proxy_own_key_sign_in.py."""
from __future__ import annotations

import json

import pytest
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

import proxy_fake as F
from registry_tls import Registry, private_pem
from theprotocol import keys
from theprotocol.proxy.cli import main
from theprotocol.proxy.runtime import Proxy
from theprotocol.proxy.spec import SpecError, parse

CHIPS = {"tpm2": {"tcti": "device:/dev/tpmrm0"}, "pkcs11": {"module": "/usr/lib/softhsm/libsofthsm2.so", "pin": "env:TOKEN_PIN"}}


@pytest.fixture(autouse=True)
def fake_plugins(monkeypatch):
    from theprotocol.proxy import plugins
    monkeypatch.setitem(plugins.BUILTINS["source"], "list_source", "proxy_fake:ListSource")


def recipe(tmp_path, *, identity=None, **kw):
    doc = {**F.spec_doc(tmp_path), **kw}
    doc["identity"] = {**doc["identity"], **(identity or {})}
    return doc


def problems(doc, tmp_path):
    with pytest.raises(SpecError) as e:
        parse(doc, base=tmp_path)
    return e.value.problems


# ── the recipe ───────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_recipe_says_once_where_the_chips_are_and_the_proxy_hands_it_on(tmp_path, monkeypatch):
    given = []
    monkeypatch.setattr(keys, "configure", lambda **kw: given.append(kw))
    monkeypatch.setenv("TOKEN_PIN", "824713")
    spec = parse(recipe(tmp_path, keys=CHIPS), base=tmp_path)
    Proxy(spec).close()
    assert given == [{"tpm2_tcti": "device:/dev/tpmrm0", "pkcs11_module": "/usr/lib/softhsm/libsofthsm2.so", "pkcs11_pin": "824713"}]
    assert "824713" in spec.secret_values()             # what the log redactor never prints
    Proxy(parse(recipe(tmp_path, keys={"tpm2": CHIPS["tpm2"]}), base=tmp_path)).close()
    Proxy(parse(recipe(tmp_path), base=tmp_path)).close()
    assert given[1:] == [{"tpm2_tcti": "device:/dev/tpmrm0", "pkcs11_module": None, "pkcs11_pin": None}]


def test_the_proxy_knows_its_chips_before_it_reads_a_key(tmp_path, monkeypatch):
    order = []
    monkeypatch.setattr(keys, "configure", lambda **kw: order.append("chips"))
    monkeypatch.setattr("theprotocol.proxy.runtime.Identity.of", lambda *a, **kw: order.append("identity"))
    Proxy(parse(recipe(tmp_path, keys={"tpm2": CHIPS["tpm2"]}), base=tmp_path)).close()
    assert order == ["chips", "identity"]


@pytest.mark.parametrize("pin", ["824713", 824713, 1234])
def test_a_pin_written_out_is_refused_and_not_shown(tmp_path, pin):
    said = problems(recipe(tmp_path, keys={"pkcs11": {**CHIPS["pkcs11"], "pin": pin}}), tmp_path)
    assert len(said) == 1 and "keys.pkcs11.pin" in said[0] and str(pin) not in said[0]


def test_a_key_or_its_password_written_out_is_refused_with_its_path(tmp_path):
    written_out = {"private_key": f"-----BEGIN {'PRIVATE KEY'}-----", "key_password": "hunter2hunter2"}
    said = problems(recipe(tmp_path, identity={"mtls": {"enabled": True}, **written_out}), tmp_path)
    assert said == [f"identity.{k}: a credential is written out: give it as env:NAME or file:/path" for k in ("key_password", "private_key")]


@pytest.mark.parametrize("doc,why", [
    ({"keys": {"tpm2": {}}}, "keys.tpm2: 'tcti' is a required property"),
    ({"keys": {"pkcs11": {"pin": "env:PIN"}}}, "keys.pkcs11: 'module' is a required property"),
    ({"keys": {"pkcs11": {"module": "libsofthsm2.so"}}}, "keys.pkcs11.module: 'libsofthsm2.so' does not match '^/'"),
    ({"keys": {"yubikey": {}}}, "keys: Additional properties are not allowed ('yubikey' was unexpected)"),
])
def test_what_does_not_go_together_is_said(tmp_path, doc, why):
    said = problems(recipe(tmp_path, **doc), tmp_path)
    assert len(said) == 1 and why in said[0], said


# ── the agent's own key, over real TLS ───────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def registry(tmp_path, monkeypatch):
    r = Registry(tmp_path / "registry")
    monkeypatch.setenv("SSL_CERT_FILE", r.root_file)
    yield r
    r.close()


def at(registry, tmp_path, **own):
    return recipe(tmp_path, registry=registry.url, identity={"mtls": {"enabled": True, "dir": "certs"}, **own,
                                                             "agent_did": "did:x"})      # whose token the test's registry issues


async def test_the_recipes_own_key_is_what_the_agents_certificate_is_for(registry, tmp_path):
    own = ec.generate_private_key(ec.SECP256R1())
    (tmp_path / "agent.pem").write_bytes(own.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                           serialization.BestAvailableEncryption(b"of its own")))
    (tmp_path / "password").write_text("of its own\n")
    proxy = Proxy(parse(at(registry, tmp_path, private_key="file:agent.pem", key_password="file:password"), base=tmp_path), service=False)
    await proxy.start()
    try:
        await proxy.client.call("GET", "/work")
        assert [c.public_key() for c in registry.calls("/work")] == [own.public_key()]
        assert [set(a) for a in registry.asked] == [{"csr"}, {"csr"}]
        assert {k: proxy.status()["identity"][k] for k in ("mtls", "svid", "own_key")} == {"mtls": True, "svid": True, "own_key": "file"}
    finally:
        await proxy.stop()
        proxy.close()


async def test_without_one_the_registry_makes_the_pair_as_before(registry, tmp_path):
    proxy = Proxy(parse(at(registry, tmp_path), base=tmp_path), service=False)
    await proxy.start()
    try:
        assert registry.asked == [{}] and proxy.status()["identity"]["own_key"] is None
    finally:
        await proxy.stop()
        proxy.close()


def test_a_certificate_that_is_switched_off_needs_no_key(tmp_path):
    proxy = Proxy(parse(recipe(tmp_path, identity={"mtls": {"enabled": False}, "private_key": "file:not-made-yet.pem"}), base=tmp_path))
    assert proxy.identity.own_key is None and proxy.identity.mtls_dir is None
    proxy.close()


def run(doc, tmp_path, capsys):
    (tmp_path / "proxy.yaml").write_text(yaml.safe_dump(doc))
    code = main(["run", str(tmp_path / "proxy.yaml"), "--once", "--no-service"])
    return code, capsys.readouterr().err.strip().splitlines()[-1]


def test_what_keeps_the_agent_from_its_certificate_is_one_sentence(registry, tmp_path, capsys):
    (tmp_path / "agent.pem").write_text(private_pem(ec.generate_private_key(ec.SECP256R1())))
    registry.takes_requests = False
    code, said = run(at(registry, tmp_path, private_key="file:agent.pem"), tmp_path, capsys)
    assert code == 1 and said.startswith("tp-proxy: the agent has no certificate: ") and "does not take a certificate request" in said
    (tmp_path / "agent.pem").write_text(keys.pkcs11_pem("box", "agent"))
    code, said = run(at(registry, tmp_path, private_key="file:agent.pem"), tmp_path, capsys)
    assert code == 1 and said.startswith("tp-proxy: the key is in a token, and nothing names the token's PKCS#11 library (keys.pkcs11.module")


# ── the commands ─────────────────────────────────────────────────────────────────────────────────────────────────────

def ran(capsys, *argv):
    code = main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_keygen_without_a_chip_is_what_it_was(tmp_path, capsys):
    code, out, _ = ran(capsys, "keygen", str(tmp_path / "evidence.pem"))
    doc = json.loads(out)
    assert code == 0 and set(doc) == {"written", "public_key"} and len(doc["public_key"]) == 44
    assert keys.open_key((tmp_path / "evidence.pem").read_text()).alg == keys.ED25519


@pytest.mark.parametrize("options,why", [
    (["--rsa", "2048"], "--rsa does not go with a key in a file"),
    (["--token", "box", "--pin", "env:PIN"], "--pin does not go with a key in a file"),
    (["--in", "tpm2", "--label", "x"], "--label does not go with a key in tpm2"),
    (["--in", "pkcs11", "--token", "box", "--label", "x", "--password", "env:PW"], "--password does not go with a key in pkcs11"),
    (["--in", "pkcs11", "--token", "box"], "needs --token (the token's label) and --label"),
    (["--in", "pkcs11", "--token", "box", "--label", "x", "--existing", "--rsa", "2048"], "--existing makes no key"),
    (["--in", "pkcs11", "--token", "box", "--label", "x", "--pin", "824713"], "--pin: not a reference (env:NAME or file:/path)"),
])
def test_keygen_refuses_what_does_not_go_together(tmp_path, capsys, options, why):
    code, out, err = ran(capsys, "keygen", str(tmp_path / "k.pem"), *options)
    assert code == 2 and why in err and out == "" and "824713" not in err
    assert not (tmp_path / "k.pem").exists()


def test_no_key_is_made_that_no_file_names(tmp_path):
    made = []
    (tmp_path / "k.pem").write_text("another key")
    with pytest.raises(keys.KeyUnavailable, match="never written over"):
        keys.write_new(tmp_path / "k.pem", lambda: made.append(1) or "PEM")
    assert made == [] and (tmp_path / "k.pem").read_text() == "another key"

    def fails():
        raise keys.KeyUnavailable("no TPM answers here")
    with pytest.raises(keys.KeyUnavailable, match="no TPM"):
        keys.write_new(tmp_path / "new.pem", fails)
    assert not (tmp_path / "new.pem").exists()          # and nothing is left behind that looks like one
    assert keys.write_new(tmp_path / "new.pem", lambda: "PEM") == "PEM" == (tmp_path / "new.pem").read_text()
    assert (tmp_path / "new.pem").stat().st_mode & 0o777 == 0o600


def test_csr_asks_for_a_certificate_or_makes_opc_uas_own(tmp_path, capsys, monkeypatch):
    key = rsa.generate_private_key(65537, 2048)
    (tmp_path / "opcua.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                           serialization.BestAvailableEncryption(b"its own")))
    monkeypatch.setenv("KEY_PW", "its own")
    asked = ["csr", str(tmp_path / "opcua.pem"), "--name", "press-1 proxy", "--uri", "urn:plant:press-1:proxy", "--password", "env:KEY_PW"]
    code, out, _ = ran(capsys, *asked, "--dns", "edge-1")
    csr = x509.load_pem_x509_csr(out.encode())
    assert code == 0 and csr.is_signature_valid and csr.public_key() == key.public_key()
    assert [n.value for n in csr.extensions[0].value] == ["urn:plant:press-1:proxy", "edge-1"]
    code, out, _ = ran(capsys, *asked, "--self-signed", "365")
    cert = x509.load_pem_x509_certificate(out.encode())
    cert.verify_directly_issued_by(cert)
    assert code == 0 and (cert.not_valid_after_utc - cert.not_valid_before_utc).days == 365
    for extra, said, rc in ((["--self-signed", "0"], "1 to 3650 days", 1), (["--self-signed", "30", "--uri", "urn:b"], "names one --uri", 2)):
        code, out, err = ran(capsys, *asked, *extra)
        assert (code, out) == (rc, "") and said in err
    assert ran(capsys, "csr", str(tmp_path / "none.pem"), "--name", "n")[0] == 1
