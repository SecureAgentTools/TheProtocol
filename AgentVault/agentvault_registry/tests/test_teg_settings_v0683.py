"""V0683 83-ST item 1 (registry half): the switch view reads the five TEG settings the TEG now states.

TEG_FEDERATION_LICENCE_MODE, TEG_FUNDS_HOLD_MODE, TEG_MTLS_REQUIRED, TEG_ONBOARDING_MINT_ENABLED and TEG_TESTING_FAUCET_ENABLED are decided inside
the TEG (its core/gates.py states how each is set). The registry asks once a minute, through the read it already makes for the card's three gates,
and the switch tree shows each as the TEG states it; before, each read "cannot tell".

- one read serves both: teg_gates() still returns exactly the three GATE_KEYS (the card's posture block and the public configuration are
  frozen and spread that answer), teg_settings() returns the five;
- each value is checked against the words the TEG can say; a TEG on an older release does not state the five and each reads null;
- the tree maps each name to a word its manifest entry reads, and none of the eight typed TEG switches is left without a mapping.

RED control: on the parent services/teg_gates.py has no teg_settings and _teg_names maps three names, so each of the five reads UNKNOWN.
"""
import asyncio

import pytest

from agentvault_registry import teg_client
from agentvault_registry.services import switch_manifest as sm
from agentvault_registry.services import switch_tree as st
from agentvault_registry.services import teg_gates as tg
from agentvault_registry.services.registry_card_posture import POSTURE_KEYS, posture_fields

M = sm.read()
BY = sm.by_name(M)
PARSERS = M["parsers"]

GATES = {"ledger_gate_mode": "enforce", "ledger_gate_inert": False, "partner_rule_mode": "enforce"}
SETTINGS = {"federation_licence_mode": "enforce", "funds_hold_mode": "shadow", "mtls_required": True,
            "onboarding_mint_mounted": False, "test_faucet_enabled": False}
STATED = {**GATES, **SETTINGS}
NAME = {"federation_licence_mode": "TEG_FEDERATION_LICENCE_MODE", "funds_hold_mode": "TEG_FUNDS_HOLD_MODE", "mtls_required": "TEG_MTLS_REQUIRED",
        "onboarding_mint_mounted": "TEG_ONBOARDING_MINT_ENABLED", "test_faucet_enabled": "TEG_TESTING_FAUCET_ENABLED"}


class _Teg:
    def __init__(self, answer):
        self.answer, self.asked = answer, 0

    async def get_gates(self):
        self.asked += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return dict(self.answer)


@pytest.fixture
def teg(monkeypatch):
    tg._reset_for_tests()
    t = _Teg(STATED)
    monkeypatch.setattr(teg_client, "get_teg_client", lambda: t)
    yield t
    tg._reset_for_tests()


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# ── the registry's reading

def test_the_five_are_named_and_never_part_of_what_the_card_spreads():
    assert tg.SETTING_KEYS == tuple(SETTINGS) and not set(tg.SETTING_KEYS) & set(tg.GATE_KEYS)
    assert tuple(tg.unknown_settings()) == tg.SETTING_KEYS and set(tg.unknown_settings().values()) == {None}


async def test_a_reset_forgets_the_settings_as_well_as_the_gates(teg):
    await tg.teg_settings(now=1000.0)
    assert tg._STATE["settings"] == SETTINGS and tg._STATE["value"] == GATES
    tg._reset_for_tests()
    assert tg._STATE == {"value": None, "settings": None, "asked_at": None}, "one test's answer must not outlive it"


async def test_one_read_serves_the_card_and_the_switch_view(teg):
    assert await tg.teg_gates(now=1000.0) == GATES
    assert await tg.teg_settings(now=1001.0) == SETTINGS
    assert await tg.teg_settings(now=1059.0) == SETTINGS and await tg.teg_gates(now=1059.0) == GATES
    assert teg.asked == 1, "the settings ride the read the gates already make"
    assert await tg.teg_settings(now=1061.0) == SETTINGS and teg.asked == 2


async def test_teg_gates_still_returns_exactly_the_three_even_when_the_teg_states_the_five(teg):
    got = await tg.teg_gates(now=1.0)
    assert tuple(got) == tg.GATE_KEYS and not set(got) & set(tg.SETTING_KEYS)


def test_the_cards_posture_keys_are_the_three_and_carry_none_of_the_five(teg):
    assert POSTURE_KEYS[-3:] == tg.GATE_KEYS
    assert not set(POSTURE_KEYS) & set(tg.SETTING_KEYS)
    posture = _run(posture_fields())
    assert not set(posture) & set(tg.SETTING_KEYS) and {k: posture[k] for k in tg.GATE_KEYS} == GATES


async def test_a_value_the_teg_cannot_say_is_null(teg):
    teg.answer = {**GATES, "federation_licence_mode": "follow", "funds_hold_mode": "<script>", "mtls_required": "yes",
                  "onboarding_mint_mounted": 1, "test_faucet_enabled": "true"}
    assert await tg.teg_settings(now=1.0) == tg.unknown_settings()
    assert await tg.teg_gates(now=1.0) == GATES, "a bad setting never touches the gates"


async def test_a_mode_is_one_of_its_words_and_a_bool_is_a_bool(teg):
    for licence in ("off", "observe", "enforce"):
        teg.answer = {**STATED, "federation_licence_mode": licence}
        tg._reset_for_tests()
        assert (await tg.teg_settings(now=1.0))["federation_licence_mode"] == licence
    for hold in ("off", "shadow", "enforce"):
        teg.answer = {**STATED, "funds_hold_mode": hold}
        tg._reset_for_tests()
        assert (await tg.teg_settings(now=1.0))["funds_hold_mode"] == hold
    # a word of the OTHER mode switch is not this one's
    teg.answer = {**STATED, "funds_hold_mode": "observe", "federation_licence_mode": "shadow"}
    tg._reset_for_tests()
    got = await tg.teg_settings(now=1.0)
    assert got["funds_hold_mode"] is None and got["federation_licence_mode"] is None
    for key in ("mtls_required", "onboarding_mint_mounted", "test_faucet_enabled"):
        for value in (True, False):
            teg.answer = {**STATED, key: value}
            tg._reset_for_tests()
            assert (await tg.teg_settings(now=1.0))[key] is value


async def test_a_teg_on_an_older_release_states_the_three_only_and_the_five_read_null(teg):
    teg.answer = dict(GATES)
    assert await tg.teg_gates(now=1.0) == GATES
    assert await tg.teg_settings(now=1.0) == tg.unknown_settings()


async def test_unknown_before_the_first_answer_and_the_last_answer_kept_after(teg):
    teg.answer = teg_client.TEGClientError("TEG gates query failed with status 404")
    assert await tg.teg_settings(now=0.0) == tg.unknown_settings()
    teg.answer = STATED
    assert await tg.teg_settings(now=61.0) == SETTINGS
    teg.answer = teg_client.TEGClientError("Failed to connect to TEG Layer: ConnectError")
    assert await tg.teg_settings(now=122.0) == SETTINGS and teg.asked == 3


# ── the tree's reading

def _names(teg):
    return _run(st._teg_names())


def test_the_tree_maps_the_five_to_words_their_manifest_entries_read(teg):
    names = _names(teg)
    assert names["TEG_FEDERATION_LICENCE_MODE"] == "enforce" and names["TEG_FUNDS_HOLD_MODE"] == "shadow"
    assert names["TEG_MTLS_REQUIRED"] == "true" and names["TEG_ONBOARDING_MINT_ENABLED"] == "false" and names["TEG_TESTING_FAUCET_ENABLED"] == "false"
    for n in ("TEG_LEDGER_GATE_MODE", "CROSS_TEG_PARTNER_RULE_MODE", "TEG_BALANCE_OUTBOX_ENABLED"):
        assert n in names, "the three it read before are still read"


@pytest.mark.parametrize("key,value,state", [
    ("mtls_required", True, st.ON), ("mtls_required", False, st.OFF),
    ("onboarding_mint_mounted", True, st.ON), ("onboarding_mint_mounted", False, st.OFF),
    ("test_faucet_enabled", True, st.ON), ("test_faucet_enabled", False, st.OFF)])
def test_a_stated_bool_reads_on_or_off_never_cannot_tell(teg, key, value, state):
    teg.answer = {**STATED, key: value}
    node = _resolve(teg, NAME[key])
    assert node["state"] == state and node["source"] == "teg", node


@pytest.mark.parametrize("key,value,state", [
    ("federation_licence_mode", "off", st.OFF), ("federation_licence_mode", "observe", st.SHADOW), ("federation_licence_mode", "enforce", st.ON),
    ("funds_hold_mode", "off", st.OFF), ("funds_hold_mode", "shadow", st.SHADOW), ("funds_hold_mode", "enforce", st.ON)])
def test_a_stated_mode_reads_as_its_word(teg, key, value, state):
    teg.answer = {**STATED, key: value}
    node = _resolve(teg, NAME[key])
    assert node["state"] == state and node["word"] == value and node["source"] == "teg", node


def test_before_the_teg_answers_or_on_an_older_teg_each_reads_cannot_tell(teg):
    teg.answer = dict(GATES)           # an older TEG: the three, not the five
    for n in NAME.values():
        node = _resolve(teg, n)
        assert node["state"] == st.UNKNOWN, n


def test_the_registrys_own_env_never_stands_for_the_tegs_five(teg, monkeypatch):
    teg.answer = {**STATED, "mtls_required": False}
    monkeypatch.setenv("TEG_MTLS_REQUIRED", "true")          # the registry's own environment names it too
    node = _resolve(teg, "TEG_MTLS_REQUIRED", env={"TEG_MTLS_REQUIRED": "true"})
    assert node["state"] == st.OFF and node["source"] == "teg"


def test_every_typed_teg_switch_has_a_mapping_so_none_reads_cannot_tell_for_want_of_one(teg):
    typed = {e["name"] for e in M["switches"] if e.get("component") == "teg" and e.get("type")}
    assert typed == {"CROSS_TEG_PARTNER_RULE_MODE", "TEG_BALANCE_OUTBOX_ENABLED", "TEG_FEDERATION_LICENCE_MODE", "TEG_FUNDS_HOLD_MODE",
                     "TEG_LEDGER_GATE_MODE", "TEG_MTLS_REQUIRED", "TEG_ONBOARDING_MINT_ENABLED", "TEG_TESTING_FAUCET_ENABLED"}
    assert typed <= set(_names(teg)), "a typed TEG switch the tree is not given reads 'read by the TEG, which does not state it'"


def _resolve(teg, name, env=None):
    names = _names(teg)
    c = st.Context(env=env or {}, profile={}, db={}, probes={}, teg=names, manifest=M)
    return st.resolve(BY[name], c)
