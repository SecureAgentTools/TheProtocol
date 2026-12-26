"""V0688 87-KS: a proxy signs in with its agent's own key (`identity.sign_in: key`), and `tp-proxy register-key` hands that key
over. The registry is own_key_fake's, which reads what the key signs as strictly as a registry does."""
from __future__ import annotations

import asyncio
import json

import pytest
import yaml
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519

import proxy_fake as F
from own_key_fake import HAND_OVER, TOKEN, KeyRegistry, described, read
from registry_tls import Registry, private_pem
from theprotocol import _chips, keys
from theprotocol.proxy.cli import fetch_anchors, main, onboard
from theprotocol.proxy.identity import Identity, IdentityError
from theprotocol.proxy.migrate.commands import _client
from theprotocol.proxy.plugins import PluginError, Retry
from theprotocol.proxy.registry import RegistryClient
from theprotocol.proxy.runtime import Proxy
from theprotocol.proxy.spec import SpecError, parse

BY_KEY = {"agent_did": F.DID, "sign_in": "key", "private_key": "file:agent.pem"}
BY_SECRET = {"agent_did": F.DID, "client_id": F.CLIENT_ID, "client_secret": "file:.env.secret#CLIENT_SECRET"}


@pytest.fixture(autouse=True)
def fake_plugins(monkeypatch):
    from theprotocol.proxy import plugins
    monkeypatch.setitem(plugins.BUILTINS["source"], "list_source", "proxy_fake:ListSource")


@pytest.fixture
def own(tmp_path):
    key = ec.generate_private_key(ec.SECP256R1())
    (tmp_path / "agent.pem").write_text(private_pem(key))
    return key


@pytest.fixture
def registry(own):
    r = KeyRegistry()
    r.hold(own)
    return r


def recipe(tmp_path, identity=BY_KEY, **kw):
    return {**F.spec_doc(tmp_path, **kw), "identity": dict(identity)}


def spec_of(tmp_path, identity=BY_KEY, **kw):
    return parse(recipe(tmp_path, identity, **kw), base=tmp_path)


def identity_of(tmp_path, registry, identity=BY_KEY, **kw):
    return Identity.of(spec_of(tmp_path, identity), transport=registry.transport, **kw)


# ── the sign-in ──────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_the_key_signs_in_and_no_secret_is_sent(tmp_path, registry):
    now = [1_766_250_000.0]
    registry.clock = lambda: now[0]
    me = identity_of(tmp_path, registry, clock=registry.clock)
    first = await me.token()
    now[0] += registry.token_ttl - 130
    assert await me.token() == first and len(registry.forms) == 1
    now[0] += 20                                        # inside the last two minutes: a new one
    assert await me.token() != first
    assert [set(form) for form in registry.forms] == [{"grant_type", "client_assertion_type", "client_assertion"}] * 2
    assert len(set(registry.used)) == 2 and me.issued == 2 and me.last_error is None


@pytest.mark.parametrize("change,status,kind,words", [
    (lambda r: r.release(), 401, "own_key_released", "released its key"),
    (lambda r: r.hold(ec.generate_private_key(ec.SECP256R1())), 401, "unauthorized", "Invalid client credentials"),
    (lambda r: setattr(r, "address", "https://eu.registry.test"), 401, "signed_request_address", "https://eu.registry.test/api/v1/auth/agent/token"),
    (lambda r: setattr(r, "state", "suspended"), 403, "agent_suspended", "This agent is suspended"),
    (lambda r: setattr(r, "older", True), 422, "validation_error", "takes a registry from V0688 on"),
], ids=["released", "another key", "another address", "suspended", "an older registry"])
async def test_a_refusal_is_said_and_the_secret_is_not_tried_instead(tmp_path, registry, change, status, kind, words):
    change(registry)
    me = identity_of(tmp_path, registry, {**BY_SECRET, **BY_KEY})
    with pytest.raises(IdentityError) as e:
        await me.token()
    assert (e.value.status, e.value.error_type.rsplit("/", 1)[-1]) == (status, kind) and words in e.value.detail
    assert me.last_error == e.value.detail and me.last_error_type == e.value.error_type
    assert ("V0688" in e.value.detail) == (status == 422)
    assert len(registry.forms) == 1 and "password" not in registry.forms[0] and registry.tokens == {}


@pytest.mark.parametrize("off", [-7200, 7200], ids=["two hours behind", "two hours ahead"])
async def test_a_box_whose_clock_is_wrong_signs_for_the_registrys_time(tmp_path, registry, off):
    now = [1_766_250_000.0]                             # the registry's time; the box's clock is off
    registry.clock = lambda: now[0]
    me = identity_of(tmp_path, registry, clock=lambda: now[0] + off)
    token = await me.token()
    assert registry.answers == [401, 200] and len(registry.forms) == 2
    now[0] += registry.token_ttl - 130
    assert await me.token() == token                    # its end is read by the registry's clock too
    now[0] += 20
    assert await me.token() != token
    assert registry.answers == [401, 200, 200]          # and from now on it signs for the registry's time at once


async def test_a_time_that_is_refused_again_is_said(tmp_path, registry):
    times = iter(range(1_766_250_000, 1_866_250_000, 10_000))
    registry.clock = lambda: next(times)                # a registry whose own clock runs away
    me = identity_of(tmp_path, registry, clock=lambda: 1_700_000_000.0)
    with pytest.raises(IdentityError, match="The time of the signed request is refused"):
        await me.token()
    assert registry.answers == [401, 401]


async def test_a_key_that_cannot_be_used_now_is_tried_again_and_no_call_is_lost(tmp_path, registry):
    pem = (tmp_path / "agent.pem").read_text()
    (tmp_path / "agent.pem").write_text(keys.pkcs11_pem("box", "agent"))
    me = identity_of(tmp_path, registry)
    said = "the agent's own key cannot be used: the key is in a token, and nothing names the token's PKCS#11 library"
    with pytest.raises(keys.KeyUnavailable, match=said):
        await me.token()
    assert me.last_error.startswith(said) and me.last_error_type is None and registry.calls == []
    with pytest.raises(Retry, match=said):
        await RegistryClient(me, transport=registry.transport).call("GET", "/api/v1/agents/reputation-bond/status")
    me._private_key = pem                               # the chip is back
    assert await me.token() and me.last_error is None


async def test_a_key_of_another_kind_signs_nobody_in(tmp_path, registry):
    (tmp_path / "agent.pem").write_text(private_pem(ed25519.Ed25519PrivateKey.generate()))
    with pytest.raises(keys.KeyUnavailable, match="an agent's own key is a P-256 key"):
        await identity_of(tmp_path, registry).token()
    assert registry.calls == []


async def test_a_key_with_a_password(tmp_path, registry, own, monkeypatch):
    (tmp_path / "agent.pem").write_bytes(own.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                           serialization.BestAvailableEncryption(b"of its own")))
    monkeypatch.setenv("KEY_PW", "of its own")
    me = identity_of(tmp_path, registry, {**BY_KEY, "key_password": "env:KEY_PW"})
    assert await me.token() and "of its own" in me.secrets()


# ── handing the key over ─────────────────────────────────────────────────────────────────────────────────────────────

def with_both(registry, own, **kw):
    return Identity("https://registry.test", F.DID, F.CLIENT_ID, F.CLIENT_SECRET, transport=registry.transport,
                    private_key=private_pem(own), **kw)


async def test_the_key_is_handed_over_with_the_secret_and_signs_in_from_then_on(own):
    registry = KeyRegistry()
    me = with_both(registry, own)
    held = await me.hand_over()
    assert [c["path"] for c in registry.calls] == [TOKEN, HAND_OVER, TOKEN]
    assert [set(b) for b in registry.handed] == [{"proof", "client_secret"}] and registry.answers == [201, 200]
    assert set(registry.forms[0]) == {"username", "password"} and "client_assertion" in registry.forms[1]
    assert held["own_key"]["key_id"] == described(own.public_key())["key_id"] and registry.signed_in
    assert me.sign_in == "key" and registry.calls[1]["auth"] != f"Bearer {await me.token()}"
    again = with_both(registry, own)
    assert (await again.hand_over())["own_key"] == held["own_key"] and registry.answers[2:] == [200, 200]
    registry.release()
    again.invalidate()
    sent = len(registry.forms)
    with pytest.raises(IdentityError, match="released its key"):
        await again.token()                             # it still knows the secret, and does not fall back to it
    assert ["password" in form for form in registry.forms[sent:]] == [False]


async def test_a_wrong_clock_costs_one_more_proof_and_is_known_at_the_sign_in(own):
    registry = KeyRegistry()
    registry.clock = lambda: 1_766_250_000.0
    await with_both(registry, own, clock=lambda: 1_766_257_200.0).hand_over()
    assert registry.answers == [400, 201, 200] and len(registry.handed) == 2


def released(registry, own):
    registry.hold(own)
    registry.release()


@pytest.mark.parametrize("change,status,kind,words", [
    (lambda r, own: r.hold(ec.generate_private_key(ec.SECP256R1())), 409, "own_key_held", "holds this agent's own key"),
    (released, 409, "own_key_released", "released its key"),
    (lambda r, own: setattr(r, "older", True), 404, "not_found", "takes a registry from V0688 on"),
    (lambda r, own: setattr(r, "address", "https://eu.registry.test"), 400, "signed_request_address", "https://eu.registry.test/api/v1/agent/own-key"),
], ids=["another key is held", "released", "an older registry", "another address"])
async def test_a_key_that_is_not_taken_is_said_and_the_agent_signs_in_as_before(own, change, status, kind, words):
    registry = KeyRegistry()
    change(registry, own)
    me = with_both(registry, own)
    with pytest.raises(IdentityError) as e:
        await me.hand_over()
    assert (e.value.status, e.value.error_type.rsplit("/", 1)[-1]) == (status, kind) and words in e.value.detail
    assert e.value.detail.startswith("the registry did not take the agent's own key") and me.sign_in == "secret"
    me.invalidate()
    assert await me.token() and all("client_assertion" not in form for form in registry.forms)


# ── the recipe ───────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("identity,why", [
    ({"agent_did": F.DID, "sign_in": "key"}, ["spec.identity.private_key: the agent signs in with its own key (sign_in: key), so name that key here"]),
    ({"agent_did": F.DID}, [f"spec.identity.{n}: the agent signs in with its client id and client secret: name both, or a key of its own "
                            f"(sign_in: key and private_key)" for n in ("client_id", "client_secret")]),
    ({**BY_SECRET, "client_secret": ""}, ["spec.identity.client_secret: the agent signs in with its client id and client secret: name both, or "
                                          "a key of its own (sign_in: key and private_key)"]),
    ({**BY_SECRET, "key_password": "env:PW"}, ["spec.identity.key_password: the password of the agent's own key, and there is no private_key"]),
    ({**BY_SECRET, "private_key": "file:agent.pem"}, ["spec.identity.private_key: nothing uses this key: say sign_in: key to sign in with it, or "
                                                      "mtls: {enabled: true} for a certificate"]),
    ({**BY_SECRET, "sign_in": "password"}, ["spec.identity.sign_in: 'password' is not one of ['secret', 'key']"]),
    ({**BY_KEY, "mtls": {"enabled": True, "private_key": "file:agent.pem"}},
     ["spec.identity.mtls: Additional properties are not allowed ('private_key' was unexpected)"]),
    ({**BY_KEY, "private_key": f"-----BEGIN {'PRIVATE KEY'}-----"}, ["identity.private_key: a credential is written out: give it as env:NAME or file:/path"]),
])
def test_a_recipe_says_what_signs_the_agent_in(tmp_path, identity, why):
    with pytest.raises(SpecError) as e:
        spec_of(tmp_path, identity)
    assert e.value.problems == why


@pytest.mark.parametrize("identity", [
    BY_KEY, BY_SECRET, {**BY_SECRET, "sign_in": "secret"}, {**BY_SECRET, **BY_KEY}, {**BY_SECRET, "private_key": "file:a.pem", "sign_in": "secret"},
    {**BY_SECRET, "private_key": "file:a.pem", "mtls": {"enabled": True}}, {**BY_SECRET, "private_key": "file:a.pem", "mtls": {"enabled": False}},
])
def test_a_recipe_that_says_enough(tmp_path, identity):
    assert spec_of(tmp_path, identity).identity == identity


def test_what_the_key_signs_needs_the_registrys_address(tmp_path):
    for registry in ({}, {"registry": "https://"}):
        doc = {k: v for k, v in recipe(tmp_path).items() if k != "registry"}
        with pytest.raises(SpecError) as e:
            parse({**doc, **registry}, base=tmp_path)
        assert "spec.registry: what the agent's own key signs is for one registry, by its address: name it (https://...)" in e.value.problems


def test_only_what_is_used_is_read(tmp_path, own):
    gone = {"client_id": "file:gone#CLIENT_ID", "client_secret": "file:gone#CLIENT_SECRET"}
    proxy = Proxy(spec_of(tmp_path, {**BY_KEY, **gone}))       # the secret's file is deleted, the recipe not yet changed
    assert (proxy.identity.sign_in, proxy.identity.own_key, proxy.identity.mtls_dir) == ("key", "file", None)
    proxy.close()
    (tmp_path / "agent.pem").unlink()
    proxy = Proxy(spec_of(tmp_path, {**BY_SECRET, "private_key": "file:agent.pem", "sign_in": "secret"}))
    assert (proxy.identity.sign_in, proxy.identity.own_key) == ("secret", None)
    proxy.close()


# ── the proxy ────────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_a_proxy_delivers_with_its_secret_switched_off(tmp_path, registry):
    registry.secret_off = True
    proxy = Proxy(spec_of(tmp_path, items=[{"id": "r1", "v": 7}]), transport=registry.transport, service=False)
    await proxy.run(until_idle=True)
    try:
        assert [e["attestation_data"]["claim"] for e in registry.effects] == [{"value": 7, "id": "r1"}]
        assert {k: proxy.status()["identity"][k] for k in ("sign_in", "own_key", "last_error")} == {"sign_in": "key", "own_key": "file", "last_error": None}
    finally:
        proxy.close()


async def test_one_key_signs_in_and_is_what_the_certificate_is_for(tmp_path, own, monkeypatch):
    registry = Registry(tmp_path / "registry")
    monkeypatch.setenv("SSL_CERT_FILE", registry.root_file)
    doc = {**recipe(tmp_path, {**BY_KEY, "agent_did": "did:x", "mtls": {"enabled": True}}), "registry": registry.url}
    proxy = Proxy(parse(doc, base=tmp_path), service=False)
    try:
        await proxy.start()
        await proxy.client.call("GET", "/work")
        header, claims, by = read(registry.forms[0]["client_assertion"])
        assert by(own.public_key()) and claims["aud"] == registry.url + TOKEN
        assert [c.public_key() for c in registry.calls("/work")] == [own.public_key()] and set(registry.asked[0]) == {"csr"}
    finally:
        await proxy.stop()
        proxy.close()
        registry.close()


async def test_a_token_the_registry_ended_does_not_keep_the_certificate_from_its_renewal(tmp_path, registry):
    me = identity_of(tmp_path, registry, {**BY_SECRET, "mtls": {"enabled": True}}, mtls=True)
    await me.token()
    registry.tokens.clear()                             # the credentials were reset, or the owner released a key
    renewal = me.start_svid_renewal(check_interval=0.01)
    try:
        for _ in range(400):
            if me.client_cert():
                break
            await asyncio.sleep(0.01)
        assert me.client_cert() and me.issued == 2
    finally:
        renewal.cancel()


async def test_a_command_looks_for_the_recipes_chips_and_needs_no_certificate(tmp_path, registry, monkeypatch):
    monkeypatch.setattr(_chips, "_settings", dict(_chips._settings))        # where the chips are is one setting of the process
    lib = _chips.openssl()
    if lib.OSSL_PROVIDER_load_ex is None:       # OpenSSL before 3.2 says so before it looks for the library: this test follows the recipe's setting
        monkeypatch.setattr(lib, "OSSL_PROVIDER_load_ex", lambda *args: None)
    (tmp_path / "agent.pem").write_text(keys.pkcs11_pem("box", "agent"))
    spec = parse({**recipe(tmp_path), "keys": {"pkcs11": {"module": "/opt/of-this-recipe.so"}}}, base=tmp_path)
    with pytest.raises(keys.KeyUnavailable, match="/opt/of-this-recipe.so is not there"):
        await _client(spec, registry.transport)[1].token()
    (tmp_path / "agent.pem").unlink()                   # what only the certificate is for, a command does not read
    me = _client(spec_of(tmp_path, {**BY_SECRET, "private_key": "file:agent.pem", "mtls": {"enabled": True}}), registry.transport)[1]
    assert await me.token() and me.mtls_dir is None


async def test_every_other_command_signs_in_the_same_way(tmp_path, registry):
    spec = spec_of(tmp_path)
    assert (await onboard(spec, transport=registry.transport))["credentials"].endswith(f"issued a token for {F.DID}")
    with pytest.raises(PluginError):                    # this stand-in keeps no anchors
        await fetch_anchors(spec, transport=registry.transport)
    client, me = _client(spec, registry.transport)
    await me.token()
    assert ["client_assertion" in form for form in registry.forms] == [True] * 3


# ── tp-proxy register-key ────────────────────────────────────────────────────────────────────────────────────────────

def ran(capsys, registry, *argv):
    code = main(list(argv), transport=registry.transport)
    out = capsys.readouterr()
    assert F.CLIENT_SECRET not in out.out + out.err and all(t not in out.out + out.err for t in registry.tokens)
    return code, out.out, out.err


def write(tmp_path, identity):
    (tmp_path / "proxy.yaml").write_text(yaml.safe_dump(recipe(tmp_path, identity)))
    return str(tmp_path / "proxy.yaml")


def test_register_key_hands_the_recipes_key_over_and_says_what_comes_next(tmp_path, own, capsys):
    registry = KeyRegistry()
    path = write(tmp_path, {**BY_SECRET, "private_key": "file:agent.pem", "sign_in": "secret"})
    code, out, _ = ran(capsys, registry, "register-key", path)
    key = described(own.public_key())
    assert code == 0 and json.loads(out) == {
        "own_key": {"key_id": key["key_id"], "public_key": key["public_key"], "in": "file"},
        "signed_in": f"{F.DID} signed in at https://registry.test with this key",
        "next": "say sign_in: key in the spec, start the proxy again; the agent's owner can then switch the client secret off, on the "
                "agent's page in the console"}
    assert registry.signed_in


def test_register_key_takes_new_credentials_for_a_recipe_that_names_none(tmp_path, own, capsys, monkeypatch):
    registry = KeyRegistry(client_id="agent-of-today")
    path = write(tmp_path, BY_KEY)
    code, _, err = ran(capsys, registry, "register-key", path)
    assert code == 2 and "--client-id and --client-secret" in err and registry.calls == []
    code, _, err = ran(capsys, registry, "register-key", path, "--client-id", "agent-of-today", "--client-secret", "written-out")
    assert code == 2 and "--client-secret: not a reference" in err and "written-out" not in err and registry.calls == []
    monkeypatch.setenv("NEW_SECRET", F.CLIENT_SECRET)
    code, out, _ = ran(capsys, registry, "register-key", path, "--client-id", "agent-of-today", "--client-secret", "env:NEW_SECRET")
    assert code == 0 and registry.signed_in and json.loads(out)["next"].startswith("start the proxy again")


@pytest.mark.parametrize("identity,before,code,said", [
    (BY_SECRET, lambda r, p: None, 2, "register-key: the spec names no agent with a key of its own"),
    ({**BY_SECRET, **BY_KEY}, lambda r, p: setattr(r, "client_secret", "another"), 3, "Incorrect client_id or client_secret"),
    ({**BY_SECRET, **BY_KEY}, lambda r, p: r.hold(ec.generate_private_key(ec.SECP256R1())), 3, "holds this agent's own key"),
    ({**BY_SECRET, **BY_KEY}, lambda r, p: (p / "agent.pem").write_text(keys.pkcs11_pem("box", "agent")), 1, "the agent's own key cannot be used"),
], ids=["no key named", "a wrong secret", "another key is held", "a chip that is not there"])
def test_register_key_says_why_not(tmp_path, own, capsys, identity, before, code, said):
    registry = KeyRegistry()
    before(registry, tmp_path)
    got, out, err = ran(capsys, registry, "register-key", write(tmp_path, identity))
    assert got == code and said in out + err and not registry.signed_in


def test_a_proxy_whose_chip_is_not_there_says_so_and_does_not_start(tmp_path, registry, capsys):
    (tmp_path / "agent.pem").write_text(keys.pkcs11_pem("box", "agent"))
    code, _, err = ran(capsys, registry, "run", write(tmp_path, BY_KEY), "--once", "--no-service")
    assert code == 1 and err.strip().splitlines()[-1].startswith("tp-proxy: the agent's own key cannot be used: the key is in a token")
