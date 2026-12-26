"""V0688 87-FU points 5, 7 and 12: a new operator starts with the functions the main registries have, its console shows notices, and
the secrets of a second factor are kept under a key of its own; the notice about new Terms leaves out placeholder accounts."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import pathlib

import pytest

_HERE = pathlib.Path(__file__).resolve()
_ROOT = _HERE.parents[1]
_SRC = pathlib.Path(os.environ["OPDIST_SRC"]) if os.environ.get("OPDIST_SRC") else _ROOT / "src" / "agentvault_registry"
FUNCTIONS = {
    "CHAT_SESSION_INVITES_ENABLED": "true", "DECLARED_LINKS_ENABLED": "true", "WORK_ITEMS_ENABLED": "true",
    "AUDIT_GRANTS_MODE": "on", "GUILD_ACCEPTANCE_MODE": "on", "TRACK_RECORD_SPLIT_MODE": "on", "TRUST_FOLD_MODE": "on",
    "GUILD_MINTS_CONTRACTS": "true", "ORG_AGENT_COMMISSION_ENABLED": "true", "ORG_WORKFLOWS_ENABLED": "true",
    "ORG_DOOR_PERMITS_ENABLED": "true", "CHAT_APPROVAL_PLANS": "on",
}


def _hw():
    spec = importlib.util.spec_from_file_location("_fu_hw", _SRC / "host_work.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _env(mod, tmp_path, monkeypatch, name="lisbon", spec_env=None, with_push=True):
    monkeypatch.chdir(tmp_path)
    stack = tmp_path / f"cloud-op-{name}"
    stack.mkdir(exist_ok=True)
    (stack / "docker-compose.operator.yml").write_text("services:\n  registry:\n    image: x\n", encoding="utf-8")
    if with_push:
        (stack / mod.PUSH_OVERRIDE).write_text(
            "services:\n  ntfy:\n    image: ${OPERATOR_NTFY_IMAGE:?x}\n    ports:\n      - \"127.0.0.1:${OPERATOR_PUSH_PORT:?y}:80\"\n",
            encoding="utf-8")
    spec = {"env": dict(spec_env or {}), "operator_secrets": {},
            "compose": {"domain": f"{name}.op.theprotocol.cloud", "reg_port": 31400}}
    notes: list = []
    path = mod._write_operator_env(spec, str(stack), name, notes)
    kv = dict(ln.split("=", 1) for ln in pathlib.Path(path).read_text(encoding="utf-8").splitlines()
              if "=" in ln and not ln.startswith("#"))
    return path, kv, notes


# ---- 7: the console's notification list ----------------------------------------------------------------------------------------------

def test_a_new_operators_console_has_its_notification_list_on(tmp_path, monkeypatch):
    mod = _hw()
    assert mod.push_env_values("x", "x.op.theprotocol.cloud", 31300)["NOTIFY_V2_MODE"] == "on"
    _p, kv, _n = _env(mod, tmp_path, monkeypatch)
    assert kv["NOTIFY_V2_MODE"] == "on"


def test_a_value_the_registry_already_sent_for_the_notification_list_is_not_overridden(tmp_path, monkeypatch):
    mod = _hw()
    _p, kv, _n = _env(mod, tmp_path, monkeypatch, spec_env={"NOTIFY_V2_MODE": "shadow"})
    assert kv["NOTIFY_V2_MODE"] == "shadow", "the steps fill what is missing, they never override"


# ---- 12: a key of the operator's own for second-factor secrets -------------------------------------------------------------------------

def test_each_operator_gets_a_key_of_its_own_that_a_second_factor_can_use(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet
    from agentvault_registry.services.two_factor_auth import TwoFactorAuthService as S
    mod = _hw()
    p1, kv1, notes1 = _env(mod, tmp_path, monkeypatch, name="lisbon")
    p2, kv2, notes2 = _env(mod, tmp_path, monkeypatch, name="shenzhen")
    k1, k2 = kv1["TWO_FACTOR_ENCRYPTION_KEY"], kv2["TWO_FACTOR_ENCRYPTION_KEY"]
    assert k1 != k2 and len(k1) == 44
    Fernet(k1.encode())                                                           # a key Fernet accepts
    assert S.decrypt_secret(S.encrypt_secret("JBSWY3DPEHPK3PXP", k1), k1) == "JBSWY3DPEHPK3PXP"
    assert oct(pathlib.Path(p1).stat().st_mode)[-3:] == "600"
    assert k1 not in " ".join(notes1) and k2 not in " ".join(notes2), "the value is never printed"
    assert any("two-factor" in n and "TWO_FACTOR_ENCRYPTION_KEY" in n for n in notes1), "the name is"


def test_a_key_already_in_the_file_is_kept_and_a_second_write_does_not_change_it(tmp_path, monkeypatch):
    mod = _hw()
    _p, kv, _n = _env(mod, tmp_path, monkeypatch, spec_env={"TWO_FACTOR_ENCRYPTION_KEY": "from-the-registry"})
    assert kv["TWO_FACTOR_ENCRYPTION_KEY"] == "from-the-registry"
    path = pathlib.Path(_p)
    before = path.read_text(encoding="utf-8")
    notes: list = []
    mod._fill_env(str(path), mod.two_factor_env_values(), "again", "two-factor", notes)
    assert path.read_text(encoding="utf-8") == before and "already set" in notes[0]


def test_the_key_is_written_also_when_the_stack_has_no_push_relay(tmp_path, monkeypatch):
    mod = _hw()
    _p, kv, _n = _env(mod, tmp_path, monkeypatch, with_push=False)
    assert len(kv["TWO_FACTOR_ENCRYPTION_KEY"]) == 44 and "NOTIFY_V2_MODE" not in kv   # the notification line travels with the push values (and the list below)


def test_the_provisioners_own_minimal_file_carries_a_key_too(tmp_path):
    from agentvault_registry.services import cloud_provisioner as cp
    a, b = tmp_path / "a.env", tmp_path / "b.env"
    cp._generate_env_file(str(a), "x")
    cp._generate_env_file(str(b), "y")
    ka = dict(ln.split("=", 1) for ln in a.read_text().splitlines() if "=" in ln)["TWO_FACTOR_ENCRYPTION_KEY"]
    kb = dict(ln.split("=", 1) for ln in b.read_text().splitlines() if "=" in ln)["TWO_FACTOR_ENCRYPTION_KEY"]
    assert len(ka) == 44 and ka != kb and oct(a.stat().st_mode)[-3:] == "600"


# ---- 5: the functions a person uses are in the operator switch list -----------------------------------------------------------------------

def test_the_operator_switch_list_carries_the_twelve_functions_for_every_profile_and_no_secret():
    from agentvault_registry.services import operator_switches as osw
    doc = osw.load(str(_ROOT / "config" / "operator_switches.json"))
    for profile in osw.profile_names(doc):
        got = {s["key"]: s["value"] for s in osw.switches_for(profile, doc)}
        for k, v in FUNCTIONS.items():
            assert got.get(k) == v, (profile, k)
    assert "TWO_FACTOR_ENCRYPTION_KEY" not in osw.known_keys(doc), "the list holds plain switches, a key is generated per operator"


def test_the_three_organization_switches_stand_in_the_order_they_need():
    doc = json.loads((_ROOT / "config" / "operator_switches.json").read_text(encoding="utf-8"))
    order = [s["key"] for s in doc["switches"] if s["added"] == "V0688"]
    assert order.index("ORG_AGENT_COMMISSION_ENABLED") < order.index("ORG_WORKFLOWS_ENABLED")
    assert order.index("ORG_AGENT_COMMISSION_ENABLED") < order.index("ORG_DOOR_PERMITS_ENABLED")
    assert order.index("TRACK_RECORD_SPLIT_MODE") < order.index("TRUST_FOLD_MODE") or order.index("TRUST_FOLD_MODE") - order.index("TRACK_RECORD_SPLIT_MODE") == 1


def test_the_provisioner_writes_the_functions_into_a_new_operators_file(monkeypatch, tmp_path):
    from agentvault_registry.services import cloud_provisioner as cp
    monkeypatch.setenv("OPERATOR_SWITCH_PROFILE", "production")
    monkeypatch.setenv("OPERATOR_SWITCHES_FILE", str(_ROOT / "config" / "operator_switches.json"))
    out = tmp_path / "e.env"
    with open(out, "w") as f:
        cp._write_operator_posture(f)
    kv = dict(ln.split("=", 1) for ln in out.read_text().splitlines() if "=" in ln)
    for k, v in FUNCTIONS.items():
        assert kv.get(k) == v, k


# ---- 7, second half: the notice about new Terms leaves out placeholder accounts -----------------------------------------------------------

def test_the_notice_about_new_terms_reads_no_placeholder_account():
    import re
    from agentvault_registry.services import security_notices as sn
    src = (_SRC / "services" / "security_notices.py").read_text(encoding="utf-8")
    body = src[src.index("async def tell_terms_updated"):]
    assert re.search(r"FROM developers WHERE[^\"]*NOT is_federation_shadow", body.replace('"\n                "', " ")), "the Terms: who accepts again"
    assert "models.Developer.is_federation_shadow.is_(False)" in body, "the operator terms: who is live"
    assert sn is not None
