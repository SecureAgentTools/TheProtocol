"""87-OU: the rules of the OPC UA source and sink that no setting lifts (theprotocol/proxy/opcua/guard.py and keys.py).

Every rule has a case that refuses and a case that lets the honest thing through, so a rule that grows too wide or too
narrow is red. The pure logic needs no OPC UA library: these tests run in sdk-tests with or without asyncua.
"""
from __future__ import annotations

import copy
import datetime
import pickle
import re
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

import opcua_fake as O
import proxy_fake as F
from theprotocol import keys as chips
from theprotocol.proxy.opcua import guard, keys
from theprotocol.proxy.spec import SpecError, parse


# ── node ids ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,ns,uri,kind,ident", [
    ("ns=2;s=Press1.State", 2, None, "s", "Press1.State"),
    ("ns=0;i=2257", 0, None, "i", "2257"),
    ("nsu=urn:plant:press;s=Press1.Parts", None, "urn:plant:press", "s", "Press1.Parts"),
    ("ns=3;g=09087e75-8e5e-499b-954f-f2a9603db28a", 3, None, "g", "09087e75-8e5e-499b-954f-f2a9603db28a"),
])
def test_a_node_id_is_read_as_written(text, ns, uri, kind, ident):
    ref = guard.parse_node(text)
    assert (ref.ns_index, ref.ns_uri, ref.kind, ref.ident, ref.text) == (ns, uri, kind, ident, text)


@pytest.mark.parametrize("text", ["Press1.State", "s=Press1.State", "ns=2;x=Foo", "ns=2;i=abc", "", None, 5, "ns=;s=a", "nsu=;s=a"])
def test_a_node_id_that_is_not_one_is_refused(text):
    with pytest.raises(ValueError):
        guard.parse_node(text)


# ── the deny list ──────────────────────────────────────────────────────────────

DENIED = [
    "Press1.SafetyDoor.State", "SafetyController.Status", "Press1.Sicherheit.Kreis", "EStop", "Press1.EStopActive",
    "ProgramEStop", "Cell.E_Stop", "Cell.E-STOP", "Emergency.Status", "NotAus.Taster", "Nothalt", "SafeTorqueOff", "Axis1.STO",
    "Axis1.SafeStop1", "SS1.Done", "SLS.Limit", "SIL2.Level", "Drive.PLd", "FailSafe.Status", "Lichtvorhang.Frei",
    "LightCurtain.Muted", "Press1.Interlock", "SafetyScanner.Zone",
    "Axis1.SetPoint", "Axis1.Setpoint", "Axis1.TargetPosition", "Axis1.TargetVelocity", "Axis1.CmdVel", "Axis1.VelocityCommand",
    "Axis1.JogForward", "MC_MoveAbsolute", "Axis1.MoveRel", "SpeedOverride", "Spindle.Override", "Press1.Sollwert",
    # the emergency stop as the standard writes it, and the other safety devices, in English and German (87-OU, after the read)
    "Press1.Not-Halt", "Press1.NOT_HALT", "Press1.NotHalt", "ProgramNotHalt", "Press1.Not Halt", "ProgramNot-Halt", "Cell7Not Halt",
    "Press1.Lichtgitter", "Press1.LightGrid", "Press1.Light_Grid", "Press1.Zweihand", "Press1.Zweihandsteuerung",
    "Press1.TwoHandControl", "Press1.Two-Hand", "Press1.EnablingDevice", "Press1.Enabling_Switch", "Press1.Zustimmtaster",
    "Press1.Zustimmschalter",
]
ALLOWED = [
    "Press1.State", "Press1.Parts", "Press1.PartsCounter", "Press1.ProgramHash", "Press1.EnergyKwh", "Press1.ParkRequest",
    "Press1.OperatorBadge", "PLC1.State", "PLC.ProgramHash", "History.Count", "Restore.Count", "Store.Level", "Press1.StopCount",
    "Press1.ActualPosition", "Press1.Temperature", "Spindle.Load", "Cell.Estimate", "Westop.Count", "Press1.Running",
    "Press1.Notes", "Press1.NotReady", "Press1.Handover", "Press1.OneHand", "Press1.Enable", "Press1.Grid", "Press1.Zustand",
    "Press1.Light", "Press1.Hand",
]


@pytest.mark.parametrize("name", DENIED)
def test_a_name_on_the_deny_list_is_refused(name):
    assert guard.deny_reason(name), f"{name!r} must be refused"


@pytest.mark.parametrize("name", ALLOWED)
def test_a_machine_name_that_is_not_on_the_list_is_let_through(name):
    assert guard.deny_reason(name) is None, guard.deny_reason(name)


WRITE_DENIED = [
    "Press1.FeedRate", "Press1.Feed_Rate", "Press1.FEED-RATE", "Press1.Speed", "Spindle.SpeedLimit", "Axis1.Velocity", "Press1.Torque",
    "Press1.MaxForce", "Press1.Force", "Spindle.Rpm", "Spindle.RPM", "Spindle.Drehzahl", "Press1.Geschwindigkeit", "Press1.Vorschub",
    "Press1.Drehmoment",
]
WRITE_ALLOWED = [
    "Press1.ParkRequest", "Press1.FeedHoldRequest", "Press1.ParkPositionRequest", "Press1.Park", "Press1.StandRequest",
    "Press1.Enforcement", "Press1.Reinforced", "Press1.Fault", "Press1.ProgramRequest",
    "Press1.VorschubHalt", "Press1.Vorschub_Halt", "Press1.VORSCHUBHALT",
]


@pytest.mark.parametrize("name", WRITE_DENIED)
def test_a_park_request_may_not_write_a_name_that_is_a_speed_a_feed_a_torque_or_a_force(name):
    why = guard.write_name_reason(name)
    assert why and "flag, a code or a text" in why, name


@pytest.mark.parametrize("name", WRITE_ALLOWED)
def test_a_park_request_may_write_a_name_that_is_a_request(name):
    assert guard.write_name_reason(name) is None, guard.write_name_reason(name)


@pytest.mark.parametrize("data_type,refused", [("Float", True), ("Double", True), ("Boolean", False), ("Int32", False),
                                                ("UInt32", False), ("String", False), ("Byte", False), (None, False)])
def test_a_park_request_may_not_write_a_number_with_a_fraction(data_type, refused):
    assert bool(guard.write_type_reason(data_type)) is refused


def test_the_deny_list_reads_every_text_that_names_the_node():
    # the node id as written, the recipe's name, the browse name, the type and a parent: each alone is enough
    assert guard.deny_reason("ns=2;s=Press1.State", "estop_state")
    assert guard.deny_reason("ns=2;s=Press1.SafetyDoor", "door")
    assert guard.deny_reason(None, "", "Press1.State") is None


def test_a_namespace_or_a_type_of_opc_ua_safety_is_refused():
    assert guard.namespace_deny_reason("http://opcfoundation.org/UA/Safety/")
    assert guard.namespace_deny_reason("urn:acme:opcua-safety")
    assert guard.namespace_deny_reason("urn:plant:press") is None
    # the reason the evidence carries names the type as one of OPC UA Safety (the name pattern would catch these two anyway,
    # so the sentence is what tells the two checks apart)
    assert "is a type of OPC UA Safety" in guard.type_deny_reason("SafetyProviderType", "urn:plant:press")
    assert "is a type of OPC UA Safety" in guard.type_deny_reason("SafeConsumerType", None)
    assert "is a type of OPC UA Safety" in guard.type_deny_reason("SicherheitsDatenType", None)
    assert guard.type_deny_reason("AnyType", "http://opcfoundation.org/UA/Safety/")
    assert guard.type_deny_reason("AnalogItemType", "http://opcfoundation.org/UA/") is None
    assert guard.type_deny_reason("BaseDataVariableType", None) is None


def test_the_sites_deny_list_only_adds():
    site, bad = guard.compile_site_deny([r"^coolant\b", "Line2"])
    assert not bad and len(site) == 2
    assert guard.deny_reason("Coolant.Pressure", extra=site)
    assert guard.deny_reason("Press1.Line2.State", extra=site)
    assert guard.deny_reason("Press1.State", extra=site) is None
    # an entry that matches nothing, or everything the built-in list names, takes nothing away
    site2, _ = guard.compile_site_deny(["^$", "nothing-at-all"])
    assert guard.deny_reason("Press1.EStop", extra=site2)
    assert guard.deny_reason("Axis1.SetPoint", extra=site2)
    assert guard.namespace_deny_reason("http://opcfoundation.org/UA/Safety/", site2)


def test_a_bad_site_pattern_is_named():
    site, bad = guard.compile_site_deny(["ok", "([unclosed", "", 5])
    assert len(site) == 1 and len(bad) == 3
    assert "deny[1]" in bad[0] and "deny[2]" in bad[1] and "deny[3]" in bad[2]


# ── the connection ─────────────────────────────────────────────────────────────

def _security(**kw):
    s = {"policy": "Basic256Sha256", "certificate_file": "/etc/tp/client.der", "private_key": "file:/etc/tp/client_key.pem",
         "server_certificates": ["/etc/tp/press.der"]}
    s.update(kw)
    return s


def test_a_signed_and_encrypted_policy_with_a_pinned_server_is_taken():
    assert guard.security_problems(_security()) == []
    for p in guard.POLICIES:
        assert guard.security_problems(_security(policy=p)) == []
    assert guard.security_problems(_security(mode="SignAndEncrypt")) == []


@pytest.mark.parametrize("policy,why", [("None", "signs nothing"), ("Basic128Rsa15", "SHA-1"), ("Basic256", "SHA-1")])
def test_a_policy_that_signs_nothing_or_is_outdated_is_refused_with_its_reason(policy, why):
    problems = guard.security_problems(_security(policy=policy))
    assert len(problems) == 1 and why in problems[0] and "refused" in problems[0]


@pytest.mark.parametrize("policy", ["basic256sha256", "Basic256Sha256 ", "Aes256_Sha256", "", None, 5, "http://opcfoundation.org/UA/SecurityPolicy#None"])
def test_a_policy_the_list_does_not_hold_is_refused(policy):
    problems = guard.security_problems(_security(policy=policy))
    assert problems and "no other policy is taken" in problems[0]


@pytest.mark.parametrize("mode", ["None", "Sign", "sign", "SignAndEncrypt ", "", 2])
def test_only_the_mode_sign_and_encrypt_is_taken(mode):
    problems = guard.security_problems(_security(mode=mode))
    assert problems and "the only mode" in problems[0]


def test_the_server_certificate_must_be_pinned():
    for pins in (None, [], "press.der"):
        problems = guard.security_problems(_security(server_certificates=pins))
        assert problems and "never trusted on first sight" in problems[0]
    s = _security()
    del s["server_certificates"]
    assert any("server_certificates" in p for p in guard.security_problems(s))


def test_the_client_certificate_and_key_are_required():
    for field in ("certificate_file", "private_key"):
        s = _security()
        del s[field]
        assert any(f"security.{field}" in p for p in guard.security_problems(s))
    assert any("required" in p for p in guard.security_problems(None))
    assert any("required" in p for p in guard.security_problems("Basic256Sha256"))


def test_the_key_is_never_read_from_the_environment():
    problems = guard.security_problems(_security(private_key="env:OPCUA_KEY"))
    assert problems and "environment" in problems[0]


@pytest.mark.parametrize("user", [None, {}, {"certificate": False}, {"username": ""}, {"username": "", "certificate": False}])
def test_an_anonymous_session_is_refused(user):
    problems = guard.user_problems(user)
    assert problems and "anonymous" in problems[0]


def test_a_user_is_a_name_with_a_password_or_the_certificate():
    assert guard.user_problems({"username": "tp-reader", "password": "env:PW"}) == []
    assert guard.user_problems({"certificate": True}) == []
    assert any("password" in p for p in guard.user_problems({"username": "tp-reader"}))
    assert any("username" in p for p in guard.user_problems({"password": "env:PW", "certificate": False}))
    assert any("not both" in p for p in guard.user_problems({"username": "a", "password": "env:PW", "certificate": True}))
    assert any("true or false" in p for p in guard.user_problems({"certificate": "yes"}))


# ── the node list (the first gate) ────────────────────────────────────────────

def test_the_node_list_is_required_and_each_node_is_checked():
    assert guard.node_problems([{"name": "state", "node": "ns=2;s=Press1.State"}]) == []
    assert any("first gate" in p for p in guard.node_problems(None))
    assert any("first gate" in p for p in guard.node_problems([]))
    assert any("nodes[0].node" in p for p in guard.node_problems([{"name": "state", "node": "Press1.State"}]))
    assert any("nodes[0].name" in p for p in guard.node_problems([{"name": "State", "node": "ns=2;s=a"}]))
    assert any("nodes[0].name" in p for p in guard.node_problems([{"name": "", "node": "ns=2;s=a"}]))
    dup = guard.node_problems([{"name": "a", "node": "ns=2;s=x"}, {"name": "a", "node": "ns=2;s=y"}])
    assert any("names nodes[0] too" in p for p in dup)
    dup = guard.node_problems([{"name": "a", "node": "ns=2;s=x"}, {"name": "b", "node": "ns=2;s=x"}])
    assert any("already" in p for p in dup)


def test_a_node_on_the_deny_list_is_refused_whatever_the_recipe_calls_it():
    by_id = guard.node_problems([{"name": "door", "node": "ns=2;s=Press1.SafetyDoor"}])
    by_name = guard.node_problems([{"name": "estop", "node": "ns=2;i=5001"}])
    by_ns = guard.node_problems([{"name": "x", "node": "nsu=http://opcfoundation.org/UA/Safety/;i=7"}])
    for found in (by_id, by_name, by_ns):
        assert len(found) == 1 and "refused" in found[0]
    site, _ = guard.compile_site_deny(["Coolant"])
    assert guard.node_problems([{"name": "c", "node": "ns=2;s=Coolant.Level"}], site)


@pytest.mark.parametrize("db,ok", [
    ({"type": "absolute", "value": 0.5}, True), ({"type": "percent", "value": 0}, True),
    ({"type": "relative", "value": 1}, False), ({"type": "absolute", "value": -1}, False),
    ({"type": "absolute", "value": True}, False), ({"type": "absolute"}, False), ("0.5", False),
])
def test_a_dead_band_has_its_shape(db, ok):
    got = guard.node_problems([{"name": "e", "node": "ns=2;s=Press1.EnergyKwh", "deadband": db}])
    assert (got == []) is ok


def test_the_park_target_is_checked_like_a_node():
    assert guard.write_target_problems({"node": "ns=2;s=Press1.ParkRequest", "value": True}, "park.write") == []
    ok = {"object": "ns=2;s=Press1", "method": "ns=2;s=Press1.Park"}
    assert guard.write_target_problems(ok, "park.call") == []
    assert guard.write_target_problems({"node": "ns=2;s=Press1.EStop"}, "park.write")
    assert guard.write_target_problems({"node": "ns=2;s=Axis1.SetPoint"}, "park.write")
    assert guard.write_target_problems({"object": "ns=2;s=SafetyController", "method": "ns=2;s=Park"}, "park.call")
    assert guard.write_target_problems({"object": "ns=2;s=Press1", "method": "ns=2;s=Press1.EmergencyStop"}, "park.call")
    assert guard.write_target_problems({"node": "Press1.Park"}, "park.write")
    assert guard.write_target_problems("ns=2;s=a", "park.write")


# ── the spec check: the same rules, at the door ──────────────────────────────────

CID = "press"


def _source(tmp_path, **over):
    pki = O.make_pki(tmp_path / "pki")
    cfg = {"endpoint": "opc.tcp://press1.plant.local:4840/press",
           "security": {"policy": "Basic256Sha256", "certificate_file": pki["client"], "private_key": f"file:{pki['client_key']}",
                        "server_certificates": [pki["server"]]},
           "user": {"username": "tp-reader", "password": "env:PRESS_PASSWORD"},
           "nodes": [{"name": "state", "node": "nsu=urn:plant:press;s=Press1.State"},
                     {"name": "parts", "node": "nsu=urn:plant:press;s=Press1.Parts"}]}
    for k, v in over.items():
        cfg[k] = v
    return F.spec_doc(tmp_path, sources={CID: {"type": "opcua", "config": cfg}},
                      mappings=[{"name": "reading", "version": 1, "from": CID, "to": "attest",
                                 "fields": {"value": "$.payload.value", "id": "$.record_id"}}]), cfg


def test_a_recipe_that_keeps_the_rules_is_a_spec(tmp_path):
    doc, _ = _source(tmp_path)
    spec = parse(doc, base=tmp_path)
    assert spec.sources[CID].type == "opcua"


@pytest.mark.parametrize("change,where", [
    ({"security": {"policy": "None"}}, "security.policy"),
    ({"security": {"policy": "Basic128Rsa15"}}, "security.policy"),
    ({"security": {"mode": "Sign"}}, "security.mode"),
    ({"security": {"server_certificates": []}}, "server_certificates"),
    ({"security": {"private_key": "env:OPCUA_KEY"}}, "security.private_key"),
    ({"user": {}}, "anonymous"),
    ({"user": {"username": "a", "password": "hunter2-the-machines-password"}}, "password"),
    ({"nodes": [{"name": "door", "node": "ns=2;s=Press1.SafetyDoor"}]}, "refused"),
    ({"nodes": []}, "nodes"),
])
def test_a_recipe_that_breaks_a_rule_never_becomes_a_spec(tmp_path, change, where):
    doc, cfg = _source(tmp_path)
    for k, v in change.items():
        if isinstance(v, dict) and isinstance(cfg.get(k), dict):
            cfg[k] = {**cfg[k], **v}
            if v == {}:
                cfg[k] = {}
        else:
            cfg[k] = v
    with pytest.raises(SpecError, match=where):
        parse(doc, base=tmp_path)


@pytest.mark.parametrize("extra", [
    {"accept_any_certificate": True}, {"trust_server": True}, {"anonymous": True}, {"allow_none_policy": True},
    {"security": {"policy": "Basic256Sha256", "certificate_file": "a", "private_key": "file:b", "server_certificates": ["c"],
                  "trust_on_first_use": True}},
    {"user": {"anonymous": True, "username": "a", "password": "env:X"}},
    {"deny_list_off": True},
])
def test_there_is_no_setting_that_accepts_less(tmp_path, extra):
    doc, cfg = _source(tmp_path)
    cfg.update(extra)
    with pytest.raises(SpecError):
        parse(doc, base=tmp_path)


def test_the_sites_deny_list_is_a_list_of_expressions_and_adds_only(tmp_path):
    doc, cfg = _source(tmp_path, deny=["Coolant"])
    parse(doc, base=tmp_path)
    cfg["nodes"].append({"name": "cool", "node": "nsu=urn:plant:press;s=Coolant.Level"})
    with pytest.raises(SpecError, match="deny list"):
        parse(doc, base=tmp_path)
    doc, cfg = _source(tmp_path, deny=["([bad"])
    with pytest.raises(SpecError, match="deny\\[0\\]"):
        parse(doc, base=tmp_path)


# ── the key ────────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def pki(tmp_path_factory):
    return O.make_pki(tmp_path_factory.mktemp("opcua-pki"))


def test_a_key_file_becomes_a_handle_that_signs_and_decrypts(pki):
    cert = keys.read_certificate(pki["client"])
    h = keys.load_key(f"file:{pki['client_key']}", None, cert)
    assert h.key_size == 2048
    sig = h.sign(b"hello", padding.PKCS1v15(), hashes.SHA256())
    cert.public_key().verify(sig, b"hello", padding.PKCS1v15(), hashes.SHA256())
    ct = cert.public_key().encrypt(b"secret nonce", padding.OAEP(padding.MGF1(hashes.SHA1()), hashes.SHA1(), None))
    assert h.decrypt(ct, padding.OAEP(padding.MGF1(hashes.SHA1()), hashes.SHA1(), None)) == b"secret nonce"


def test_a_handle_has_no_way_back_to_the_text_of_the_key(pki):
    h = keys.load_key(f"file:{pki['client_key']}", None)
    pem = Path(pki["client_key"]).read_text()
    body = pem.splitlines()[1]
    for name in ("private_bytes", "private_numbers", "_key", "key", "export", "to_pem"):
        assert not hasattr(h, name), name
    assert not hasattr(h, "__dict__")
    for text in (repr(h), str(h), f"{h}", f"{h!r}"):
        assert "BEGIN" not in text and body not in text
        assert "file:" in text and "RSA 2048" in text
    with pytest.raises(TypeError):
        pickle.dumps(h)
    with pytest.raises(TypeError):
        copy.copy(h)
    with pytest.raises(TypeError):
        copy.deepcopy(h)
    with pytest.raises(AttributeError):
        h.key_size = 1
    with pytest.raises(AttributeError):
        h.secret = "x"


def test_a_key_reference_in_the_environment_or_of_an_unknown_provider_is_refused(pki):
    with pytest.raises(keys.KeyRefused, match="environment"):
        keys.load_key("env:OPCUA_KEY", None)
    with pytest.raises(keys.KeyRefused, match="no key provider for 'pkcs11'"):
        keys.load_key("pkcs11:token=plant;object=opcua", None)
    with pytest.raises(keys.KeyRefused):
        keys.load_key("/etc/tp/client_key.pem", None)
    with pytest.raises(keys.KeyRefused):
        keys.load_key(f"file:{pki['client_key']}.missing", None)


def test_another_provider_can_serve_the_key_from_a_chip(pki):
    """The seam 87-HK needs: a provider registered for its own reference kind answers an object that signs and decrypts."""
    seen = []

    class ChipKey:
        key_size = 2048

        def sign(self, data, pad, algorithm):
            seen.append(("sign", len(data)))
            return b"s" * 256

        def decrypt(self, ct, pad):
            seen.append(("decrypt", len(ct)))
            return b"d"

    keys.register_key_provider("chip", lambda ref, pw: ChipKey())
    try:
        got = keys.load_key("chip:slot=1", None)
        assert isinstance(got, ChipKey)
        assert keys.KEY_PROVIDERS["file"] is not keys.KEY_PROVIDERS["chip"]
    finally:
        keys.KEY_PROVIDERS.pop("chip", None)
    with pytest.raises(keys.KeyRefused, match="no key provider"):
        keys.load_key("chip:slot=1", None)


def test_the_key_must_be_the_certificates_own(pki, tmp_path):
    other = O.make_pki(tmp_path / "other")
    cert = keys.read_certificate(pki["client"])
    with pytest.raises(keys.KeyRefused, match="not the key of the client certificate"):
        keys.load_key(f"file:{other['client_key']}", None, cert)


def test_the_key_must_be_rsa_of_a_size_the_policies_take(tmp_path):
    small = rsa.generate_private_key(public_exponent=65537, key_size=1024)
    with pytest.raises(keys.KeyRefused, match="1024 bits"):
        keys.handle_for(small, "t")
    big = type("Big", (rsa.RSAPrivateKey,), {**{n: (lambda *a, **k: None) for n in rsa.RSAPrivateKey.__abstractmethods__},
                                              "key_size": 8192})()
    with pytest.raises(keys.KeyRefused, match="8192 bits"):
        keys.handle_for(big, "t")
    from cryptography.hazmat.primitives.asymmetric import ec
    with pytest.raises(keys.KeyRefused, match="not RSA"):
        keys.handle_for(ec.generate_private_key(ec.SECP256R1()), "t")
    ok = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert keys.handle_for(ok, "t").key_size == 2048


def test_an_encrypted_key_file_needs_its_password_and_no_message_repeats_it(pki, tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pw = "correct-horse-battery-1f9a"
    path = tmp_path / "enc_key.pem"
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.BestAvailableEncryption(pw.encode())))
    with pytest.raises(keys.KeyRefused, match="key_password") as e1:
        keys.load_key(f"file:{path}", None)
    with pytest.raises(keys.KeyRefused) as e2:
        keys.load_key(f"file:{path}", "wrong-one-d2c8")
    assert keys.load_key(f"file:{path}", pw).key_size == 2048
    for e in (e1, e2):
        text = str(e.value)
        assert pw not in text and "wrong-one-d2c8" not in text and "BEGIN" not in text
    junk = tmp_path / "junk.pem"
    junk.write_text("not a key at all")
    with pytest.raises(keys.KeyRefused, match="not a private key"):
        keys.load_key(f"file:{junk}", None)


class Token:
    """An RSA key in a token that is not there: the same Key object, what it was asked to do, and what it does not do."""

    def __init__(self, monkeypatch, pki):
        self.key = serialization.load_pem_private_key(Path(pki["client_key"]).read_bytes(), None)
        self.asked, self.refuses, self.passwords, self.gone = [], set(), [], 0
        monkeypatch.setattr(chips, "open_key", self._open)

    def _open(self, pem, password=None):
        assert chips.kind_of(pem) == chips.PKCS11
        if self.gone % 2:
            raise chips.KeyUnavailable("no token is in the reader")
        self.passwords.append(password)
        was = self.gone

        def do(what, name, work):
            self.asked.append(name)
            if self.gone != was or name in self.refuses:
                raise chips.KeyUnavailable(f"the token did not {what}")
            return work()
        return chips.Key(chips.PKCS11, self.key.public_key(),
                         lambda data, how: do("sign", type(how[0]).__name__, lambda: self.key.sign(data, *how)),
                         lambda sealed, pad: do("decrypt", pad.algorithm.name, lambda: self.key.decrypt(sealed, pad)))


@pytest.fixture()
def token(pki, tmp_path, monkeypatch):
    t = Token(monkeypatch, pki)
    (tmp_path / "opcua.pem").write_text(chips.pkcs11_pem("plant", "opc ua"))
    t.ref, t.cert = f"file:{tmp_path / 'opcua.pem'}", keys.read_certificate(pki["client"])
    return t


@pytest.mark.parametrize("policy,signs,opens", [("Basic256Sha256", "PKCS1v15", "sha1"), ("Aes128_Sha256_RsaOaep", "PKCS1v15", "sha1"),
                                                ("Aes256_Sha256_RsaPss", "PSS", "sha256")])
def test_at_the_start_a_key_does_what_its_policy_will_ask_of_it(token, policy, signs, opens):
    """A chip may allow a key one scheme only: that is said at the start, and not by a server that breaks the connection off."""
    h = keys.load_key(token.ref, "its own", token.cert, policy)
    assert token.asked == [signs, opens] and token.passwords == ["its own"] and h.key_size == 2048
    for name, what in ((signs, "sign"), (opens, "decrypt")):
        token.refuses = {name}
        with pytest.raises(keys.KeyRefused, match=f"cannot do what the policy {policy} asks of it: the token did not {what}"):
            keys.load_key(token.ref, None, token.cert, policy)


def test_a_key_in_a_chip_is_a_handle_like_any_other(token, pki, tmp_path):
    h = keys.load_key(token.ref, None)
    assert "signs and decrypts" in repr(h) and "opcua.pem" in repr(h) and not hasattr(h, "__dict__")
    with pytest.raises(TypeError):
        pickle.dumps(h)
    other = keys.read_certificate(O.make_pki(tmp_path / "other")["client"])
    with pytest.raises(keys.KeyRefused, match="not the key of the client certificate"):
        keys.load_key(token.ref, None, other)


def test_a_key_in_a_token_that_was_out_and_is_back_goes_on(token):
    h = keys.load_key(token.ref, "its own")
    pad = padding.PKCS1v15()
    token.gone += 1
    for _ in range(2):
        with pytest.raises(chips.KeyUnavailable):
            h.sign(b"x", pad, hashes.SHA256())
    token.gone += 1                                     # back in its reader: the key that was open is dead, and is opened anew
    token.cert.public_key().verify(h.sign(b"x", pad, hashes.SHA256()), b"x", pad, hashes.SHA256())
    h.sign(b"y", pad, hashes.SHA256())
    assert token.passwords == ["its own"] * 2, "opened twice, and not for every signature"


def test_a_key_in_a_chip_that_cannot_be_opened_is_refused_with_the_chips_reason(token, monkeypatch):
    token.gone += 1
    with pytest.raises(keys.KeyRefused, match=r"private key .*opcua\.pem: no token is in the reader"):
        keys.load_key(token.ref, None)
    from cryptography.hazmat.primitives.asymmetric import ec
    monkeypatch.setattr(chips, "open_key", lambda pem, pw=None: chips.Key(chips.TPM2, ec.generate_private_key(ec.SECP256R1()).public_key(), None))
    with pytest.raises(keys.KeyRefused, match=r"private key .*opcua\.pem: the key is not an RSA key"):
        keys.load_key(token.ref, None)


def test_a_certificate_is_checked_for_its_key_and_its_dates(tmp_path):
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    good = O._cert("c", k, k, O.APP_URI)
    keys.check_certificate(good, "c")
    old = O._cert("c", k, k, O.APP_URI, not_before=datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc), days=30)
    with pytest.raises(keys.KeyRefused, match="ran out"):
        keys.check_certificate(old, "server")
    future = O._cert("c", k, k, O.APP_URI, not_before=datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=30))
    with pytest.raises(keys.KeyRefused, match="not valid before"):
        keys.check_certificate(future, "server")
    small = rsa.generate_private_key(public_exponent=65537, key_size=1024)
    with pytest.raises(keys.KeyRefused, match="1024 bits"):
        keys.check_certificate(O._cert("c", small, small, O.APP_URI), "server")
    from cryptography.hazmat.primitives.asymmetric import ec
    e = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.oid.NameOID.COMMON_NAME, "ec")])
    ec_cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(e.public_key())
               .serial_number(1).not_valid_before(datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1))
               .not_valid_after(datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=1)).sign(e, hashes.SHA256()))
    with pytest.raises(keys.KeyRefused, match="not RSA"):
        keys.check_certificate(ec_cert, "server")


def test_a_certificate_is_read_as_pem_or_der_and_named_by_its_uri(pki, tmp_path):
    der = keys.read_certificate(pki["client"])
    pem_path = tmp_path / "client.pem"
    pem_path.write_bytes(der.public_bytes(serialization.Encoding.PEM))
    assert keys.read_certificate(str(pem_path)) == der
    assert keys.application_uris(der) == (O.APP_URI,)
    assert re.fullmatch(r"[0-9a-f]{40}", keys.thumbprint(der))
    junk = tmp_path / "junk.der"
    junk.write_bytes(b"\x00\x01\x02")
    with pytest.raises(keys.KeyRefused, match="not an X.509"):
        keys.read_certificate(str(junk))
    with pytest.raises(keys.KeyRefused, match="cannot be read"):
        keys.read_certificate(str(tmp_path / "missing.der"))
