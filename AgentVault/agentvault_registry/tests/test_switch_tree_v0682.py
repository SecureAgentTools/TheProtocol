"""V0682 82-ST: the switch tree, what each switch reads on this registry and whether what it turns on works.

services/switch_tree resolves each switch of config/switches.json the way its own reader reads it, and answers ON, OFF,
SHADOW, BLOCKED (switched on, something it needs is missing) or UNKNOWN. Tested here:
  - the three worked examples, input by input: the gateway float keeper (its switch, the passport venue, the TEG's
    address, the console toggle's row and its stand-down word), voice input (the speech pack, the frame's speech
    service), audit grants (the policy engine holding agentvault/audit/allow while it enforces);
  - nothing reads ON on a guess: a word a reader does not take reads as that reader reads it, named in a warning; an
    undescribed switch's unknown word or empty value, a need nobody here can read and a row the view could not read
    are UNKNOWN;
  - a zero means off or unlimited, as the manifest states for each number;
  - each described switch's reading equals what its own reader function returns, over one matrix of values;
  - the view states what /public/registry-config states from the card's own reader, beside its reading, and never
    shows a text, secret or config value, not even one that reads like a switch word or a short number (the bridge
    owner's developer number): only the switch's type keeps those out;
  - GET /api/v1/admin/switches takes the platform admin flag, and nothing under it writes.
Red on 07f959d32: no services/switch_tree, no manifest, no route.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import os
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import TypeAdapter

from agentvault_registry import security
from agentvault_registry.config import settings
from agentvault_registry.core import network_profile
from agentvault_registry.services import switch_manifest as sm
from agentvault_registry.services import switch_tree as st

M = sm.read()
BY = sm.by_name(M)
PARSERS = M["parsers"]

KEEPER_ENV = {"GATEWAY_KEEPER_ENABLED": "true", "EXCHANGE_PASSPORT_ENABLED": "true", "TEG_API_BASE_URL": "http://teg:8000"}
KEEPER_ROW = {"db:gateway_float_keeper_config.enabled": True, "db:gateway_float_keeper_config.operator_mode": "worker",
              "db:gateway_float_keeper_config.max_move_per_cycle": Decimal("0")}


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def ctx(env=None, db=None, probes=None, teg=None, profile=None):
    return st.Context(env=env or {}, profile=profile or {}, db=db or {}, probes=probes or {}, teg=teg or {}, manifest=M)


def node(name, **kw):
    return st.resolve(BY[name], ctx(**kw))


def own(name, value):
    """A switch's own reading of one env value (unset: None), without its needs."""
    entry = BY[name]
    raw, source = st.read_raw(entry, ctx(env={} if value is None else {name: value}))
    return st.interpret(entry, raw, source, PARSERS)


# ── the gateway float keeper ──────────────────────────────────────────────────────────────────────────────────────

def test_the_keeper_works_with_every_input():
    n = node("GATEWAY_KEEPER_ENABLED", env=KEEPER_ENV, db=KEEPER_ROW)
    assert n["state"] == st.ON and n["missing"] == [] and n["decided_by"] == "GATEWAY_KEEPER_ENABLED"


@pytest.mark.parametrize("change, decided_by, said", [
    ({"db": {"db:gateway_float_keeper_config.enabled": False}}, "db:gateway_float_keeper_config.enabled", "reads off"),
    ({"db": {"db:gateway_float_keeper_config.enabled": st.NO_ROW}}, "db:gateway_float_keeper_config.enabled", "no row"),
    ({"db": {"db:gateway_float_keeper_config.operator_mode": "off"}}, "db:gateway_float_keeper_config.operator_mode",
     "reads off, not worker"),
    ({"env": {"EXCHANGE_PASSPORT_ENABLED": "false"}}, "EXCHANGE_PASSPORT_ENABLED", "reads off, not on"),
    ({"env": {"EXCHANGE_PASSPORT_ENABLED": "yes"}}, "EXCHANGE_PASSPORT_ENABLED", "'yes' is not a word its reader takes"),
    ({"env": {"TEG_API_BASE_URL": ""}}, "TEG_API_BASE_URL", "not set"),
    ({"env": {"TEG_API_BASE_URL": None}}, "TEG_API_BASE_URL", "not set"),
])
def test_the_keeper_is_blocked_by_each_missing_input(change, decided_by, said):
    env = dict(KEEPER_ENV)
    env.update(change.get("env") or {})
    env = {k: v for k, v in env.items() if v is not None}
    db = dict(KEEPER_ROW)
    db.update(change.get("db") or {})
    n = node("GATEWAY_KEEPER_ENABLED", env=env, db=db)
    assert n["state"] == st.BLOCKED, n
    assert n["decided_by"] == decided_by and any(said in m for m in n["missing"]), n["missing"]


def test_the_keeper_row_unread_is_unknown_never_on():
    n = node("GATEWAY_KEEPER_ENABLED", env=KEEPER_ENV, db={})
    assert n["state"] == st.UNKNOWN and n["decided_by"].startswith("db:gateway_float_keeper_config")


@pytest.mark.parametrize("value, state", [(None, st.OFF), ("", st.OFF), ("false", st.OFF), ("0", st.OFF), ("off", st.OFF),
                                          ("true", st.ON), ("1", st.ON), ("yes", st.ON), ("on", st.ON),
                                          ("enabled", st.OFF)])
def test_the_keeper_switch_reads_as_its_reader(value, state):
    got, word, warnings = own("GATEWAY_KEEPER_ENABLED", value)
    assert got == state
    assert bool(warnings) == (value == "enabled")


def test_the_keeper_tree_shows_each_input_and_a_zero_cap_as_unlimited():
    t = st.tree(BY["GATEWAY_KEEPER_ENABLED"], ctx(env=KEEPER_ENV, db=KEEPER_ROW), "keeper")
    names = [i["name"] for i in t["inputs"]]
    assert names == ["EXCHANGE_PASSPORT_ENABLED", "TEG_API_BASE_URL", "db:gateway_float_keeper_config.enabled",
                     "db:gateway_float_keeper_config.operator_mode", "db:gateway_float_keeper_config.max_move_per_cycle"]
    cap = t["inputs"][-1]
    assert cap["word"] == "0: unlimited" and cap["shown_beside"] is True and cap["applies"] is False
    assert "holds" not in cap and cap["need"] is None
    assert t["inputs"][1]["value"] is None, "a config name's value is never shown"
    assert all(i["holds"] is True and i["when"] == [] for i in t["inputs"][:4]), t["inputs"][:4]
    off = st.tree(BY["GATEWAY_KEEPER_ENABLED"], ctx(env={**KEEPER_ENV, "EXCHANGE_PASSPORT_ENABLED": "false"}, db=KEEPER_ROW), "k")
    assert off["inputs"][0]["holds"] is False and "reads off" in off["inputs"][0]["reason"]


def test_a_tree_says_which_words_need_an_input_and_whether_it_holds():
    t = st.tree(BY["VOICE_INPUT_MODE"], ctx(env={"VOICE_INPUT_MODE": "off"}), "voice")
    by = {i["name"]: i for i in t["inputs"]}
    assert by["probe:speech_pack"]["when"] == ["device", "device+frame"] and by["probe:speech_socket"]["when"] == ["device+frame"]
    assert not any(i["applies"] for i in t["inputs"]), "off needs nothing: no input applies"
    t = st.tree(BY["VOICE_INPUT_MODE"], ctx(env={"VOICE_INPUT_MODE": "device"},
                                             probes={"speech_pack": st.Probe(False, "missing files")}), "voice")
    by = {i["name"]: i for i in t["inputs"]}
    assert by["probe:speech_pack"]["holds"] is False and by["probe:speech_pack"]["reason"] == "missing files"
    assert by["probe:speech_socket"]["applies"] is False, "device alone does not need the frame's speech service"
    g = st.tree(BY["AUDIT_GRANTS_MODE"], ctx(env={"AUDIT_GRANTS_MODE": "on"}, probes={"opa_audit_policy": st.Probe(None, "no answer")}), "g")
    by = {i["name"]: i for i in g["inputs"]}
    assert by["probe:opa_audit_policy"]["holds"] is None and g["state"] == st.UNKNOWN
    assert by["OPA_ENABLED"]["shown_beside"] is True and by["OPA_ENFORCE"]["shown_beside"] is True


# ── voice input ───────────────────────────────────────────────────────────────────────────────────────────────────

def test_voice_off_needs_nothing():
    for v in (None, "", "off", "loud"):
        n = node("VOICE_INPUT_MODE", env={} if v is None else {"VOICE_INPUT_MODE": v})
        assert n["state"] == st.OFF and n["needs"] == []
    assert node("VOICE_INPUT_MODE", env={"VOICE_INPUT_MODE": "loud"})["warnings"]


def test_voice_on_the_device_needs_the_pack():
    env = {"VOICE_INPUT_MODE": "device"}
    missing = node("VOICE_INPUT_MODE", env=env, probes={"speech_pack": st.Probe(False, "the speech pack is not usable")})
    assert missing["state"] == st.BLOCKED and missing["decided_by"] == "speech_pack"
    assert missing["missing"] == ["the speech pack is not usable"]
    assert node("VOICE_INPUT_MODE", env=env, probes={"speech_pack": st.Probe(True, "ok")})["state"] == st.ON
    assert node("VOICE_INPUT_MODE", env=env)["state"] == st.UNKNOWN, "a probe nobody read is UNKNOWN, never ON"


def test_voice_on_the_frame_needs_the_pack_and_the_service():
    env = {"VOICE_INPUT_MODE": "device+frame"}
    ok = st.Probe(True, "ok")
    no_socket = node("VOICE_INPUT_MODE", env=env, probes={"speech_pack": ok,
                                                           "speech_socket": st.Probe(False, "no speech service")})
    assert no_socket["state"] == st.BLOCKED and no_socket["decided_by"] == "speech_socket"
    both = node("VOICE_INPUT_MODE", env=env, probes={"speech_pack": ok, "speech_socket": ok})
    assert both["state"] == st.ON


def test_the_speech_probes_read_the_routes_own_functions(tmp_path, monkeypatch):
    st.reset_cache()
    monkeypatch.setenv("VOICE_PACK_DIR", str(tmp_path))
    monkeypatch.setenv("SPEECH_SERVICE_SOCKET", str(tmp_path / "speech.sock"))
    pack = _run(st.probe_speech_pack())
    assert pack.ok is False and "not usable" in pack.reason
    sock = _run(st.probe_speech_socket())
    assert sock.ok is False and "not running" in sock.reason


# ── audit grants ─────────────────────────────────────────────────────────────────────────────────────────────────

def _held(status, reason=None):
    async def held(path):
        assert path == "agentvault/audit/allow"
        return {"status": status, **({"reason": reason} if reason else {})}
    return held


@pytest.mark.parametrize("opa_on, enforce, held, ok", [
    (False, False, None, True),                       # the policy engine off: the registry's own rules decide
    (True, False, None, True),                        # it observes: the registry's own rules decide
    (True, True, _held("held"), True),
    (True, True, _held("missing"), False),            # under enforce every grant read answers 503
    (True, True, _held("not_measured", "no answer"), None),
])
def test_the_audit_policy_probe(opa_on, enforce, held, ok):
    p = _run(st.probe_opa_audit_policy(opa_on, enforce, held=held))
    assert p.ok is ok, p


@pytest.mark.parametrize("probe, state", [(st.Probe(True, "x"), st.ON), (st.Probe(False, "x"), st.BLOCKED),
                                          (st.Probe(None, "x"), st.UNKNOWN), (None, st.UNKNOWN)])
def test_audit_grants_follow_the_policy_probe(probe, state):
    probes = {} if probe is None else {"opa_audit_policy": probe}
    assert node("AUDIT_GRANTS_MODE", env={"AUDIT_GRANTS_MODE": "on"}, probes=probes)["state"] == state
    assert node("AUDIT_GRANTS_MODE", env={"AUDIT_GRANTS_MODE": "off"}, probes=probes)["state"] == st.OFF


def test_the_in_process_policy_read_never_says_held_without_a_sidecar(monkeypatch):
    from agentvault_registry import opa_policy_check
    monkeypatch.delenv("OPA_ENABLED", raising=False)
    assert _run(opa_policy_check.held_in_process("agentvault/audit/allow"))["status"] == "not_measured"


# ── nothing reads ON on a guess ──────────────────────────────────────────────────────────────────────────────────

def _other_reads_on(entry):
    if entry.get("type") == "bool":
        return PARSERS[entry["parser"]]["other"] == "on"
    if entry.get("type") == "mode" and entry.get("other"):
        w = entry["other"]
        return (entry.get("states") or {}).get(w, "OFF" if w == "off" else "SHADOW" if w in ("shadow", "observe") else "ON") == "ON"
    return False


def test_a_word_no_reader_takes_is_never_on_unless_its_reader_reads_it_on():
    garbage = "zz-no-reader-takes-this"
    for entry in M["switches"]:
        if entry.get("type") in ("text", "secret"):
            continue                                          # their ON says "set"
        name = entry["name"]
        c = ctx(env={name: garbage}, db={name: garbage}, teg={name: garbage})
        raw, source = st.read_raw(entry, c)
        state, word, warnings = st.interpret(entry, raw, source, PARSERS)
        if state == st.ON:
            assert _other_reads_on(entry), f"{name} reads ON on a word its reader does not take"
            assert warnings, f"{name}: no warning says its reader does not take the word"
        assert not any(garbage in w for w in warnings), f"{name}: a value that is no switch word is quoted"
        if entry.get("backfilled"):
            assert state == st.UNKNOWN, f"{name}: an undescribed switch's unknown word must be UNKNOWN, got {state}"


def test_an_undescribed_switch_reads_only_what_every_reader_agrees_on():
    entry = next(s for s in M["switches"] if s.get("backfilled") and "type" not in s and s.get("default") == "false"
                 and not s["name"].endswith("_MODE") and s.get("component") == "registry")
    name = entry["name"]
    assert own(name, None)[0] == st.OFF
    assert own(name, "true")[0] == st.ON
    for word in ("false", "0", "no", "off"):
        assert own(name, word)[0] == st.OFF
    for word in ("", "1", "yes", "on", "maybe"):
        assert own(name, word)[0] == st.UNKNOWN, (name, word)


def test_a_teg_switch_reads_as_the_teg_states_it_or_unknown():
    assert node("TEG_FUNDS_HOLD_MODE")["state"] == st.UNKNOWN
    assert node("TEG_LEDGER_GATE_MODE", teg={"TEG_LEDGER_GATE_MODE": None})["state"] == st.UNKNOWN
    stated = node("TEG_LEDGER_GATE_MODE", env={"TEG_LEDGER_GATE_MODE": "off"}, teg={"TEG_LEDGER_GATE_MODE": "enforce"})
    assert stated["state"] == st.ON and stated["source"] == "teg", "the registry's own env never stands for the TEG's"


def test_zero_means_off_or_unlimited_as_stated():
    cap = node("db:peer_registries.auto_slash_max_avt", db={"db:peer_registries.auto_slash_max_avt": Decimal("0")})
    assert cap["state"] == st.OFF and cap["word"] == "0: off"
    move = node("db:gateway_float_keeper_config.max_move_per_cycle",
                db={"db:gateway_float_keeper_config.max_move_per_cycle": Decimal("0")})
    assert move["state"] == st.ON and move["word"] == "0: unlimited"
    five = node("db:peer_registries.auto_slash_max_avt", db={"db:peer_registries.auto_slash_max_avt": Decimal("5.000")})
    assert five["state"] == st.ON and five["word"] == "5"


def test_a_pair_that_differs_is_named():
    n = node("AGENT_RBAC_MODE", env={"AGENT_RBAC_MODE": "enforce"})
    assert any("AGENT_DELEGATION_MODE" in w for w in n["warnings"])
    assert not node("AGENT_RBAC_MODE", env={"AGENT_RBAC_MODE": "enforce", "AGENT_DELEGATION_MODE": "enforce"})["warnings"]


SECRETS = {"MINT_PROXY_SECRET": "planted-mint-secret-0x51", "SANDBOX_A_INTERNAL_URL": "http://10.9.8.7:8000/planted",
           "COMMANDER_AI_BRIDGE_OWNER_ID": "planted-owner-4242", "DATABASE_URL": "postgresql://u:planted-pw@h/db",
           "MCP_TESTER_TEST_GENESIS": "planted.genesis.example", "VOICE_INPUT_MODE": "http://planted.example/x"}


def test_no_text_secret_or_config_value_is_shown():
    c = ctx(env=dict(SECRETS))
    out = json.dumps([st.resolve(s, c) for s in M["switches"]] + [st.tree(BY[n], c, n) for n in
                     ("GATEWAY_KEEPER_ENABLED", "VOICE_INPUT_MODE", "AUDIT_GRANTS_MODE")], default=str)
    for v in SECRETS.values():
        assert v not in out and v.split("//")[-1] not in out, v


# A short number and a switch word pass the check that keeps every other value out of the view (a switch word or a
# number), so for these only the switch's type does. The real entry: COMMANDER_AI_BRIDGE_OWNER_ID, a developer number.
TEXT_OR_SECRET = sorted(s["name"] for s in M["switches"] if s.get("type") in ("text", "secret"))
WORDLIKE = ("6", "true")


def test_the_owner_number_is_a_text_switch_and_the_mint_secret_a_secret_one():
    assert BY["COMMANDER_AI_BRIDGE_OWNER_ID"]["type"] == "text" and BY["MINT_PROXY_SECRET"]["type"] == "secret"
    assert {"COMMANDER_AI_BRIDGE_OWNER_ID", "MINT_PROXY_SECRET"} <= set(TEXT_OR_SECRET)


@pytest.mark.parametrize("value", WORDLIKE)
@pytest.mark.parametrize("name", TEXT_OR_SECRET)
def test_a_text_or_secret_switch_shows_no_value_even_a_short_number_or_a_switch_word(name, value):
    entry = BY[name]
    # the control: the word and number check alone would let this value through
    assert st.NUMBER.match(value) or value in st._words(entry, PARSERS)
    n = node(name, db={name: value}) if name.startswith("db:") else node(name, env={name: value})
    assert n["source"] in ("set", "row"), n
    assert n["value"] is None, n
    assert n["word"] == "set", n
    assert not [w for w in n["warnings"] if repr(value) in w], n["warnings"]


def test_the_view_shows_no_value_for_the_owner_number_or_the_secret_set_to_a_switch_word(view_env, monkeypatch):
    monkeypatch.setenv("COMMANDER_AI_BRIDGE_OWNER_ID", "6")
    monkeypatch.setenv("MINT_PROXY_SECRET", "true")
    v = _run(st.build_view(_NoDatabase(), include_peers=False))
    by = {n["name"]: n for n in v["switches"]}
    for name in ("COMMANDER_AI_BRIDGE_OWNER_ID", "MINT_PROXY_SECRET"):
        assert by[name]["source"] == "set" and by[name]["value"] is None and by[name]["word"] == "set", by[name]


# ── each described switch reads as its own reader ────────────────────────────────────────────────────────────────

VALUES = [None, "", "true", "false", "1", "0", "yes", "no", "on", "off", "shadow", "enforce", "observe", "device",
          "device+frame", "production", "sandbox", "all", "disabled", "enabled", "lock", "member", "conditional",
          "required", "follow", "optional", "closing", "zz-garbage"]


def _as_settings_bool(value):
    try:
        return TypeAdapter(bool).validate_python(value)
    except ValueError:
        return False


def _readers():
    from agentvault_registry import agent_authz, opa_client, opa_shadow
    from agentvault_registry.background_tasks import audit_words_cleanup, gateway_float_keeper, reactor_poller, swarm_scanner
    from agentvault_registry.core.registry_environment import registry_environment
    from agentvault_registry.middleware import readonly_mode
    from agentvault_registry.routers import liability, operator_applications, teg_integration
    from agentvault_registry.services import (a2a_collect, audit_grants, chat_approvals, code_distributions, commons, compliance_packs,
                                              exchange_passport, federation_ballot, membership, owner_freeze,
                                              physical_presence, physical_weights, regulator_role,
                                              regulatory_certificates, speech_pack, treaty_acts)
    from agentvault_registry.services import limit_tests, memory_store
    from agentvault_registry.services.registry_card_posture import regulation_fields
    from agentvault_registry.core import compute_mode, landing_page, machine_proxy_mode, mtls_auth, physical_mode, regulator_writes
    from agentvault_registry.core.slash_attestation_mode import slash_attestation_mode
    from agentvault_registry.mcp import learned_toolsets
    from agentvault_registry.services import agent_home
    from agentvault_registry.routers import guild
    from agentvault_registry.services import acceptance, guild_reputation, guild_self_dealing, org_door_permits
    return {
        "GATEWAY_KEEPER_ENABLED": lambda: gateway_float_keeper.env_inputs()["GATEWAY_KEEPER_ENABLED"],
        "EXCHANGE_PASSPORT_ENABLED": exchange_passport.passport_enabled,
        "VOICE_INPUT_MODE": speech_pack.mode,
        "AUDIT_GRANTS_MODE": audit_grants.mode,
        "LIMIT_TESTS_MODE": limit_tests.on,                                   # V0691 91-GL
        "MEMORY_MODE": memory_store.offered,                                  # V0692 92-M2
        "OPA_ENABLED": opa_client.opa_enabled,
        "OPA_ENFORCE": opa_shadow.opa_enforce,
        "READONLY_MODE": readonly_mode._flag,
        "TREASURY_MINT_ON_DEMAND_ENABLED": teg_integration._mint_on_demand_enabled,
        # the licence gate acts on observe and enforce alone; any other word lets every peer through, as off
        "FEDERATION_LICENCE_MODE": lambda: "off" if mtls_auth.licence_allows("spiffe://peer.example/x") and
        (os.getenv("FEDERATION_LICENCE_MODE") or "off").strip().lower() not in ("observe", "enforce")
        else (os.getenv("FEDERATION_LICENCE_MODE") or "off").strip().lower(),
        "AGENT_RBAC_MODE": agent_authz.agent_rbac_mode,
        "AGENT_DELEGATION_MODE": agent_authz.agent_delegation_mode,
        "CHAT_APPROVAL_PLANS": chat_approvals.plans_mode,
        "CHAT_APPROVAL_PRESENCE": chat_approvals.registry_presence,
        # every value but exactly sandbox acts as production (the tester's check is exact)
        "REGISTRY_ENVIRONMENT": lambda: "sandbox" if registry_environment() == "sandbox" else "production",
        "REGULATOR_ROLE_ENABLED": regulator_role.enabled,
        "REGULATOR_CLAIM_SIGNING_ENABLED": regulator_role.signing_enabled,
        "COMPLIANCE_PACKS_MODE": compliance_packs.frame_mode,
        "REGULATORY_CERTIFICATES_MODE": regulatory_certificates.mode,
        # a regulator frame's writes outside its named routes; off for any word the module does not know
        "REGULATOR_WRITE_MODE": regulator_writes.mode,
        "JURISDICTION_MODE": lambda: regulation_fields()["jurisdiction_mode"],
        "CODE_DISTRIBUTIONS_ENABLED": code_distributions.enabled,
        "COMMONS_ENABLED": commons.commons_enabled,
        "GOVERNANCE_WEIGHT_MODE": membership.weight_mode,
        "GOVERNANCE_PRESENCE_MODE": membership.presence_mode,
        "FEDERATION_BALLOT_MODE": federation_ballot.ballot_mode,
        "LIABILITY_MODE": liability.liability_mode,
        "SWARM_SCANNER_MODE": swarm_scanner.scanner_mode,
        "MINTING_AUTHORITY": lambda: "disabled" if os.environ.get("MINTING_AUTHORITY") == "disabled" else "enabled",
        # the registry's copy, read when the store's own /health does not say (no EVENT_STORE_URL here)
        "EVENTSTORE_MTLS_REQUIRED": lambda: _run(operator_applications._event_store_mtls_required())[0],
        # V0683 83-PH: an owner's freeze, a person's presence for a machine's permit, the certified model at a release
        "OWNER_SUSPEND_MODE": owner_freeze.mode,
        "PHYSICAL_PRESENCE_MODE": physical_presence.mode,
        "PHYSICAL_WEIGHTS_MODE": physical_weights.mode,
        "COMPUTE_WORKLOADS_MODE": compute_mode.compute_workloads_mode,      # V0683 83-PH: the compute workload extension
        "MACHINE_PROXY_MODE": machine_proxy_mode.machine_proxy_mode,       # V0683 83-PH: anchors and safe-park
        "PHYSICAL_PROFILES_MODE": physical_mode.physical_profiles_mode,    # V0683 83-PB: the physical profile extension
        "AGENT_HOME_MODE": agent_home.mode,                                 # V0688 88-WA: whose agent a DID is, shadow or enforce
        "LANDING_PAGE": landing_page.landing_page,                         # V0685 85-LB1: which landing page the console shows
        "SLASH_ATTESTATION_MODE": slash_attestation_mode,                  # V0685 85-SR: a slash's attestation reduction
        "MCP_LEARNED_TOOLSETS": learned_toolsets.enabled,                   # V0685 85-MD: off for the word off alone
        "REACTOR_SHARED_POLLER": reactor_poller.switch_on,                  # V0686 86-E1: one shared poll per process; off, false, 0 or no gives each reactor its own
        # V0687 87-EV: what a treaty with another network lets agents do, one switch per act
        "TREATY_A2A_MODE": lambda: treaty_acts.mode(treaty_acts.A2A),
        "TREATY_AUDIT_GRANTS_MODE": lambda: treaty_acts.mode(treaty_acts.AUDIT_GRANTS),
        "TREATY_CONTRACTS_MODE": lambda: treaty_acts.mode(treaty_acts.CONTRACTS),       # V0688 87-TC
        "TREATY_GUILD_MODE": lambda: treaty_acts.mode(treaty_acts.GUILD),
        # F8: what a passport order is opened from at the venue; off for any word that is not exactly shadow or enforce
        "AGORA_PASSPORT_FUNDING_MODE": exchange_passport.funding_mode,
        # V0690 90-OP: the Guild's and the door permits' switches, described for the operator chapter on chat, the Guild
        # and organizations; the permit switch's own word (its needs are depends_on, judged by the tree)
        "GUILD_ENABLED": guild.guild_enabled,
        "GUILD_ACCEPTANCE_MODE": acceptance.mode,
        "GUILD_ORG_BID_MODE": guild._org_bid_mode,
        "GUILD_SELF_DEALING_MODE": guild_self_dealing.mode,
        "TRUST_FOLD_MODE": guild_reputation.fold_mode,
        "ORG_DOOR_PERMITS_ENABLED": org_door_permits._switch_on,
        # V0689 89-LI: a settings bool; the words pydantic refuses stop the boot, so none of them reads on
        "LIABILITY_ABSENT_RING": lambda: _as_settings_bool(settings.LIABILITY_ABSENT_RING),
        "MCP_AUDIT_WORDS_CLEANUP_ENABLED": audit_words_cleanup.enabled,     # V0690 90-ER: the stored tool records, once
        "A2A_COLLECT_MODE": a2a_collect.mode,                               # V0691 91-PC: a service collects what was promised
    }


SETTINGS_READ = {"LIABILITY_MODE", "JURISDICTION_MODE", "LIABILITY_ABSENT_RING"}      # read from the settings object, filled from the env at boot
# a reader that folds a need into its answer: OPA_ENFORCE counts only with OPA_ENABLED (opa_shadow.opa_enforce), so its
# answer is the tree's resolved state, over each value of the switch it needs
STACKED = {"OPA_ENFORCE": ("OPA_ENABLED", (None, "true", "TRUE", "false", "yes"))}


def test_each_described_switch_reads_as_its_own_reader(monkeypatch):
    monkeypatch.setattr(network_profile, "load", lambda: {})
    monkeypatch.delenv("EVENT_STORE_URL", raising=False)
    readers = _readers()
    described = {s["name"] for s in M["switches"] if not s.get("backfilled") and s.get("component") in ("registry", "both")
                 and s.get("type") in ("bool", "mode") and not s["name"].startswith("db:")}
    assert described - set(readers) <= {"FUNDS_HOLD_MODE", "FUNDS_HOLD_PRESENCE"}, sorted(described - set(readers))
    wrong = []
    for name, reader in readers.items():
        entry = BY[name]
        base, base_values = STACKED.get(name, (None, (None,)))
        for b in base_values:
            if base and b is None:
                monkeypatch.delenv(base, raising=False)
            elif base:
                monkeypatch.setenv(base, b)
            for v in VALUES:
                if v is None:
                    monkeypatch.delenv(name, raising=False)
                else:
                    monkeypatch.setenv(name, v)
                if name in SETTINGS_READ:
                    monkeypatch.setattr(settings, name, entry.get("default") if v is None else v, raising=False)
                got = reader()
                if base:
                    n = node(name, env={k: x for k, x in ((name, v), (base, b)) if x is not None})
                    state, word = n["state"], n["word"]
                else:
                    state, word, _ = own(name, v)
                mine = (state == st.ON) if isinstance(got, bool) else word
                if mine != got:
                    with_base = f" with {base}={b!r}" if base else ""
                    wrong.append(f"{name}={v!r}{with_base}: the reader says {got!r}, the tree {mine!r} ({state})")
        monkeypatch.delenv(name, raising=False)
        if base:
            monkeypatch.delenv(base, raising=False)
    assert not wrong, "\n".join(wrong)



def _canonical(entry):
    if entry.get("type") == "bool":
        p = PARSERS[entry["parser"]]
        return [None] + list(p["on"]) + list(p["off"])
    return [None] + list(entry.get("values") or [])


TEG_GATE = {"TEG_LEDGER_GATE_MODE": "ledger_gate_mode", "CROSS_TEG_PARTNER_RULE_MODE": "partner_rule_mode",
            "TEG_BALANCE_OUTBOX_ENABLED": "ledger_gate_inert"}


def test_the_card_states_what_the_tree_reads_as_set(monkeypatch):
    """What /public/registry-config states for a switch is that switch's own reading here (its value as its reader reads
    it, before what it needs): the card's reader is the one reader of what is set, and the tree shows what works beside
    it. The card's regulator_role_enabled is the role held (the switch, and a regulator claim on the frame's licence):
    with the claim held it is the switch's own reading, which is what this compares. The TEG's three come from the TEG's
    own report, which the card and the tree both read."""
    from agentvault_registry.services import regulator_role, teg_gates
    from agentvault_registry.services.registry_card_posture import posture_fields, regulation_fields
    monkeypatch.setattr(network_profile, "load", lambda: {})
    gates = {}

    async def held(db=None):
        return regulator_role.enabled()

    async def report(now=None):
        return {"ledger_gate_mode": None, "ledger_gate_inert": None, "partner_rule_mode": None, **gates}

    monkeypatch.setattr(regulator_role, "holds_role", held)
    monkeypatch.setattr(teg_gates, "teg_gates", report)
    wrong, compared = [], 0
    for entry in M["switches"]:
        key, name = entry.get("posture_key"), entry["name"]
        if not key:
            continue
        for v in _canonical(entry):
            gates.clear()
            if name in TEG_GATE:
                gates[TEG_GATE[name]] = (None if v is None else v != "true") if name == "TEG_BALANCE_OUTBOX_ENABLED" else v
            elif v is None:
                monkeypatch.delenv(name, raising=False)
            else:
                monkeypatch.setenv(name, v)
            if name in SETTINGS_READ:
                monkeypatch.setattr(settings, name, entry.get("default") if v is None else v, raising=False)
            card = {**_run(posture_fields()), **regulation_fields()}[key]
            if entry.get("posture_invert") and isinstance(card, bool):
                card = not card
            c = ctx(env={} if v is None or name in TEG_GATE else {name: v}, teg=_run(st._teg_names()))
            raw, source = st.read_raw(entry, c)
            state, word, _ = st.interpret(entry, raw, source, PARSERS)
            if name in TEG_GATE and v is None:
                assert state == st.UNKNOWN and card is None, (name, state, card)
                continue
            mine = state in (st.ON, st.SHADOW) if isinstance(card, bool) else word
            compared += 1
            if mine != card:
                wrong.append(f"{name}={v!r}: the card states {card!r} ({key}), the tree reads {mine!r} ({state})")
        monkeypatch.delenv(name, raising=False)
    assert not wrong, "\n".join(wrong)
    assert compared > 40


# ── the rows any one admin can change ─────────────────────────────────────────────────────────────────────────────

class _Rows:
    """A session whose one query answers the given rows (the automatic slash read asks one)."""

    def __init__(self, rows):
        self.rows = rows

    def begin_nested(self):
        return _NoDatabase().begin_nested()

    async def execute(self, *a, **k):
        rows = self.rows
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: list(rows)))


def _peer(name, enabled, mx, cap, status="ACTIVE"):
    return SimpleNamespace(name=name, peer_type="frame", status=status, auto_slash_enabled=enabled,
                           auto_slash_max_avt=mx, auto_slash_daily_cap=cap)


def test_each_peer_says_whether_its_automatic_slash_can_take_anything():
    rows = _run(st.auto_slash_rows(_Rows([
        _peer("a-zero-ceiling", True, Decimal("0"), None), _peer("b-works", True, Decimal("5.000"), None),
        _peer("c-zero-cap", True, Decimal("5"), Decimal("0")), _peer("d-off", False, Decimal("5"), Decimal("10")),
        _peer("e-capped", True, Decimal("2.5"), Decimal("7.25")),
    ])))
    assert rows["read"] == "ok" and "with no proposal" in rows["who_changes"] and "peer-slash-config" in rows["who_changes"]
    by = {p["peer"]: p for p in rows["peers"]}
    assert by["a-zero-ceiling"]["works"] is False and by["a-zero-ceiling"]["max_means"].startswith("0: off")
    assert by["b-works"]["works"] is True and by["b-works"]["max_per_request"] == "5"
    assert by["b-works"]["daily_cap"] is None and by["b-works"]["daily_cap_means"].startswith("unset")
    assert by["c-zero-cap"]["works"] is False and by["c-zero-cap"]["daily_cap_means"].startswith("0: off")
    assert by["d-off"]["works"] is False
    assert by["e-capped"]["works"] is True and by["e-capped"]["daily_cap"] == "7.25" and by["e-capped"]["daily_cap_means"] is None
    vals = st.per_peer_values(rows)
    assert vals["db:peer_registries.auto_slash_enabled"].summary == "on for 4 of 5 peer(s); works for 2"
    assert vals["db:peer_registries.auto_slash_enabled"].any_on is True
    n = node("db:peer_registries.auto_slash_enabled", db=vals)
    assert n["state"] == st.ON and n["value"] == "on for 4 of 5 peer(s); works for 2"
    none_on = st.per_peer_values(_run(st.auto_slash_rows(_Rows([_peer("x", False, Decimal("5"), None)]))))
    assert node("db:peer_registries.auto_slash_enabled", db=none_on)["state"] == st.OFF
    assert _run(st.auto_slash_rows(_NoDatabase()))["read"].startswith("not read")


def test_the_enforcement_policy_says_which_levels_wait_for_review_and_who_changes_it(monkeypatch):
    from datetime import datetime, timezone
    from agentvault_registry.services import frame_policy
    doc = {"dispute_escalation": {"levels": {
        "10": {"slash_percent": 50, "action_types": ["slash", "suspend"], "admin_review_required": True},
        "1": {"slash_percent": 0, "action_types": ["warning"]},
        "2": {"slash_percent": 10, "action_types": ["slash"], "pause_days": 3, "admin_review_required": False}}},
        "governance": {"policy_change_requires_proposal": True}}

    async def load(db):
        return SimpleNamespace(version=4, source="amended", modified_by=7, doc=doc, hash=lambda: "h4",
                               modified_at=datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc))

    monkeypatch.setattr(frame_policy, "load", load)
    p = _run(st.enforcement_policy(_NoDatabase()))
    assert p["read"] == "ok" and p["source"] == "amended" and p["version"] == 4
    assert [lv["level"] for lv in p["levels"]] == ["1", "2", "10"]
    assert [lv["admin_review_required"] for lv in p["levels"]] == [False, False, True]
    assert p["levels"][1]["pause_days"] == 3
    assert p["policy_change_requires_proposal"] is True and p["policy_change_requires_proposal_read"].startswith("no code reads it")
    assert "with no proposal" in p["who_changes"] and "enforcement" in p["who_changes"]

    async def broken(db):
        raise RuntimeError("no table")

    monkeypatch.setattr(frame_policy, "load", broken)
    assert _run(st.enforcement_policy(_NoDatabase()))["read"] == "not read (RuntimeError)"

# ── the view ─────────────────────────────────────────────────────────────────────────────────────────────────────

class _NoDatabase:
    """A session whose every query fails: each database switch must then read UNKNOWN, never OFF."""

    def begin_nested(self):
        class _Tx:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False
        return _Tx()

    async def execute(self, *a, **k):
        raise RuntimeError("no database in this test")


@pytest.fixture()
def view_env(monkeypatch, tmp_path):
    from agentvault_registry.services import regulator_role, teg_gates

    async def gates(now=None):
        return {"ledger_gate_mode": "enforce", "ledger_gate_inert": False, "partner_rule_mode": "enforce"}

    async def holds_role(db=None):
        return False

    monkeypatch.setattr(teg_gates, "teg_gates", gates)
    monkeypatch.setattr(regulator_role, "holds_role", holds_role)
    monkeypatch.setattr(network_profile, "load", lambda: {})
    for k, v in {**SECRETS, "VOICE_INPUT_MODE": "device", "VOICE_PACK_DIR": str(tmp_path), "AUDIT_GRANTS_MODE": "on",
                 "GATEWAY_KEEPER_ENABLED": "true", "EXCHANGE_PASSPORT_ENABLED": "true",
                 "TEG_API_BASE_URL": "http://teg.invalid:8000"}.items():
        monkeypatch.setenv(k, v)
    for k in ("OPA_ENABLED", "OPA_ENFORCE"):
        monkeypatch.delenv(k, raising=False)
    st.reset_cache()
    yield
    st.reset_cache()


def test_the_view(view_env):
    from agentvault_registry.services.registry_card_posture import posture_fields, regulation_fields
    v = _run(st.build_view(_NoDatabase(), include_peers=True))
    names = [n["name"] for n in v["switches"]]
    assert sorted(names) == sorted(s["name"] for s in M["switches"]) and len(names) == len(set(names))
    trees = {t["id"]: t for t in v["trees"]}
    assert set(trees) == {"gateway_keeper", "voice", "audit_grants"}
    assert trees["voice"]["state"] == st.BLOCKED and trees["voice"]["head"]["decided_by"] == "speech_pack"
    assert trees["audit_grants"]["state"] == st.ON, "OPA off: the registry's own rules decide every grant read"
    assert trees["gateway_keeper"]["state"] == st.UNKNOWN, "the keeper's row could not be read: UNKNOWN, never ON"
    by_name = {n["name"]: n for n in v["switches"]}
    db = {n: by_name[n] for n in v["database"]}
    assert all(n["state"] == st.UNKNOWN for n in db.values()), [n["name"] for n in db.values() if n["state"] != st.UNKNOWN]
    assert v["rows"]["auto_slash"]["read"].startswith("not read") and v["rows"]["enforcement_policy"]["read"].startswith("not read")
    assert v["peers"] and v["peers"][0]["read"]
    stated = {**_run(posture_fields()), **regulation_fields()}
    by = {n["name"]: n for n in v["switches"]}
    for s in M["switches"]:
        if s.get("posture_key"):
            want = stated[s["posture_key"]]
            if s.get("posture_invert"):
                want = not want
            assert by[s["name"]]["stated"] == st._stated(want), s["name"]
    assert set(v["env_only"]) >= {"OPA_ENABLED", "AUDIT_GRANTS_MODE", "CHAT_APPROVAL_PRESENCE"}
    out = json.dumps(v, default=str)
    for secret in SECRETS.values():
        assert secret not in out, secret
    assert sum(v["summary"]["states"].values()) == len(M["switches"])


def test_the_view_leaves_the_card_as_it_is(view_env):
    from agentvault_registry.services.registry_card_posture import posture_fields
    before = _run(posture_fields())
    _run(st.build_view(_NoDatabase(), include_peers=False))
    assert _run(posture_fields()) == before
    import agentvault_registry.services.registry_card_posture as p
    import agentvault_registry.services.registry_card_builder as b
    for mod in (p, b):
        assert "switch_tree" not in inspect.getsource(mod), "the card must not read the tree: what is set, one reader"


# ── the route ────────────────────────────────────────────────────────────────────────────────────────────────────

def _dev(**kw):
    base = dict(id=7, email="a@example.test", name="A", is_admin=False, admin_treasury=False, admin_support=False,
                admin_enforcement=False, admin_federation=False, admin_platform=False, admin_regulator=False,
                must_change_password=False, two_fa_enabled=True, is_federation_operator=False)
    base.update(kw)
    return SimpleNamespace(**base)


def test_the_route_takes_the_platform_flag(monkeypatch):
    from agentvault_registry.main import app
    from agentvault_registry.routers import admin_health
    from agentvault_registry.services import admin_route_rule as R
    by = {(meth, path): flags for meth, path, flags in R.admin_route_rule(app)["routes"]}
    assert by[("GET", "/api/v1/admin/switches")] == ["platform"]
    served = [r for r in R.served_routes(app) if getattr(r, "path", "").startswith("/api/v1/admin/switches")]
    assert [sorted(r.methods) for r in served if r.path == "/api/v1/admin/switches"] == [["GET"]], \
        "the walk reaches the view (an included router is not in app.routes itself)"
    writes = [(sorted(r.methods), r.path) for r in served if set(getattr(r, "methods", None) or ()) - {"GET", "HEAD"}]
    assert writes == [], "nothing under the switch view changes a setting"
    check = inspect.signature(admin_health.get_switch_tree).parameters["current_developer"].default.dependency
    token = security._PRESENTED_KEY_SCOPES.set(None)
    monkeypatch.setattr(settings, "REQUIRE_ADMIN_2FA", False)
    try:
        for refused in (_dev(), _dev(admin_treasury=True), _dev(admin_federation=True, admin_enforcement=True)):
            with pytest.raises(HTTPException) as e:
                _run(check(current_developer=refused))
            assert e.value.status_code == 403
        ok = _dev(admin_platform=True)
        assert _run(check(current_developer=ok)) is ok
    finally:
        security._PRESENTED_KEY_SCOPES.reset(token)
