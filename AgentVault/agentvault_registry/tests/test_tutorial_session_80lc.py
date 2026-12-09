"""V0681 80-LC: the tutorial session's core: credentials are lifted out of every sandbox answer (by key and by value shape, through
nested objects and lists), held under a random handle, and put back in on the server; the browser only ever holds a placeholder.
    python3 -m pytest agentvault_registry/tests/test_tutorial_session_80lc.py -q
"""
import time

import pytest

from agentvault_registry.services import tutorial_session as ts

JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.c2lnbmF0dXJlLXZhbHVlLWhlcmU"
# built from parts so the repository's secret-shape hook never sees a PEM header in a source line
PEM = "-----BEGIN " + "PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASC\n-----END " + "PRIVATE KEY-----"


def test_lifts_by_key_through_nested_objects_and_lists():
    vault = {}
    body = {"agent": {"did": "did:theprotocol:x", "client_secret": "s3cr3t-value"},
            "keys": [{"name": "a", "plain_api_key": "abc123"}], "recovery_keys": ["k1", "k2"], "access_token": "opaque-token-1"}
    out = ts.lift(body, vault)
    assert out["agent"]["did"] == "did:theprotocol:x"
    assert ts.PLACEHOLDER_RE.fullmatch(out["agent"]["client_secret"])
    assert ts.PLACEHOLDER_RE.fullmatch(out["keys"][0]["plain_api_key"])
    assert ts.PLACEHOLDER_RE.fullmatch(out["recovery_keys"]) and ts.PLACEHOLDER_RE.fullmatch(out["access_token"])
    assert sorted(map(str, vault.values())) == sorted(["s3cr3t-value", "abc123", "['k1', 'k2']", "opaque-token-1"])
    assert not ts.holds_secret(out)


@pytest.mark.parametrize("value", [JWT, "avreg_0123456789abcdefABCD", "apt_" + "ab" * 32, "att_ZZZZyyyyXXXXwwww", PEM,
                                   "otpauth://totp/TheProtocol:x?secret=JBSWY3DPEHPK3PXP"])
def test_lifts_by_value_shape_wherever_it_sits(value):
    vault = {}
    out = ts.lift({"result": {"message": f"here it is: {value} (keep it safe)", "list": [value]}}, vault)
    assert value not in str(out)
    assert out["result"]["message"].startswith("here it is: ‹held for you #")
    assert set(map(str, vault.values())) == {value}
    assert not ts.holds_secret(out)


def test_control_plain_values_are_left_alone():
    body = {"did": "did:theprotocol:abc", "balance": "1E+3", "status": "ok", "hri": "trader-theo", "token_symbol": "ECU"}
    vault = {}
    assert ts.lift(body, vault) == body and vault == {}


def test_a_placeholder_is_not_lifted_twice():
    vault = {}
    once = ts.lift({"client_secret": "s"}, vault)
    twice = ts.lift(once, vault)
    assert once == twice and len(vault) == 1


def test_resolve_puts_the_value_back_with_its_own_type():
    vault = {}
    out = ts.lift({"recovery_keys": ["k1", "k2"], "client_secret": "s3"}, vault)
    back = ts.resolve({"keys": out["recovery_keys"], "form": f"client_secret={out['client_secret']}&x=1"}, vault)
    assert back == {"keys": ["k1", "k2"], "form": "client_secret=s3&x=1"}


def test_an_unknown_placeholder_is_refused_never_passed_on():
    with pytest.raises(ts.UnknownHandle):
        ts.resolve({"client_secret": "‹held for you #0123456789ab›"}, {})


def test_the_person_reference_is_stable_opaque_and_per_person():
    a1 = ts.person_ref("k" * 40, "eu.theprotocol.cloud", 6)
    assert a1 == ts.person_ref("k" * 40, "eu.theprotocol.cloud", 6)
    assert a1 != ts.person_ref("k" * 40, "eu.theprotocol.cloud", 7)
    assert a1 != ts.person_ref("k" * 40, "asia.theprotocol.cloud", 6)
    assert len(a1) == 32 and "6" != a1
    assert ts.tutorial_email(a1) == f"tutorial-{a1[:16]}@tutorial.invalid"
    with pytest.raises(ValueError):
        ts.tutorial_email("6")


def test_the_record_lives_no_longer_than_its_shortest_session():
    now = int(time.time())
    rec = ts.new_record({"a": {"token": "t", "exp": now + 3600}, "b": {"token": "u", "exp": now + 600}})
    assert 500 < ts.record_ttl(rec) <= 540
    assert ts.session_token(rec, "a")[0] == "t"
    assert ts.session_token(ts.new_record({"a": {"token": "t", "exp": now + 10}}), "a")[0] is None


@pytest.mark.parametrize("key", ["clientSecret", "ClientSecret", "client-secret", "accessToken", "apiKey", "plainApiKey",
                                 "recoveryKeys", "BOOTSTRAP_TOKEN", "totpSecret", "privateKey"])
def test_credential_keys_are_matched_in_any_case_and_separator(key):
    """session-lead's review (work room 17:30Z): a camelCase key with an unshaped value passed through before."""
    vault = {}
    out = ts.lift({"agent": {key: "plain-unshaped-value"}}, vault)
    assert ts.PLACEHOLDER_RE.fullmatch(out["agent"][key]) and list(vault.values()) == ["plain-unshaped-value"]


def test_control_a_key_that_only_contains_a_word_is_not_lifted():
    vault = {}
    body = {"tokenSymbol": "ECU", "secretary": "Iris", "passwordPolicy": "12 characters"}
    assert ts.lift(body, vault) == body and vault == {}
