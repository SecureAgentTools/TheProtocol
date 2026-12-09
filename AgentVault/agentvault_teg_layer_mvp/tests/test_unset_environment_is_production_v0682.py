"""V0682 82-S4 (F24 of the 12-04 plan): ENVIRONMENT unset or empty means production in the TEG, as the registry reads
REGISTRY_ENVIRONMENT.

The TEG read ENVIRONMENT with the default "development" in both of its settings classes (core/config.py and
core/secure_config.py), and no running TEG sets it, so every TEG ran its development branches: the agent routes' check
accepted the admin key for an agent wherever the impersonation flag was on, the test faucet followed its flag alone,
/docs was served, the production checks of the configuration were skipped at boot and a failed boot check was only
logged. Both classes read ENVIRONMENT through core/environment.environment_from now: unset or empty is "production";
otherwise the value, spaces trimmed. The CORS default names no origin (no browser calls a TEG): the production check
refuses a wildcard, and the wildcard was the default.

Each case runs in a fresh interpreter with only the variables it names (the settings are read once per process), the
way a TEG boots. RED on V0681 cut3 (3ccdaaf61): unset and empty read development; a stated production refused the
default CORS at import; the admin key acted for an agent with ENVIRONMENT unset and the flag on; the faucet followed
its flag; /docs was served; a wildcard CORS was accepted; spaces around a stated value refused the boot. Controls: a
stated development keeps the development branches; staging stays staging; an unknown value is refused at boot.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
KEY = "ci-0123456789abcdef0123456789abcdef"            # no placeholder word, no test word, 35 chars
ADMIN = "teg-admin-k9Qe7vR2mX4tL8wZ1nB5cJ3hF6dS0aYp"
AGENT = "did:theprotocol:eu.theprotocol.cloud:aaaaaaaa-0000-4000-8000-00000000000a"
UNSET = object()


def _boot(code: str, cwd: Path, **env) -> dict:
    """Run `code` in a fresh interpreter as a TEG process starts: the variables named here and no others, no .env file."""
    e = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "PYTHONPATH": str(SRC),
         "PYTHONDONTWRITEBYTECODE": "1", "DATABASE_URL": "postgresql://ci:ci@localhost:5432/ci",
         "AVTP_SYSTEM_API_KEY": KEY, "TEG_TOKEN_SIGNING_KEY": KEY}
    for k, v in env.items():
        if v is UNSET:
            e.pop(k, None)
        else:
            e[k] = v
    p = subprocess.run([sys.executable, "-c", code], env=e, cwd=cwd, capture_output=True, text=True, timeout=180)
    for line in reversed(p.stdout.splitlines()):
        if line.startswith("RESULT "):
            return json.loads(line[len("RESULT "):])
    return {"boot_error": p.stderr[-800:] or "(no output)"}


SETTINGS = """
import json
from teg_core_service.core import config, secure_config
s, c = secure_config.get_settings(), config.get_settings()
print("RESULT " + json.dumps({"secure": s.environment, "plain": c.environment,
                               "cors": list(s.cors_allowed_origins), "plain_cors": list(c.cors_allowed_origins)}))
"""

IMPERSONATE = """
import json
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from teg_core_service.api import auth
from teg_core_service.core import security
out = {}
for name, check in (("agent_routes", security.verify_agent_token), ("money_routes", auth.verify_teg_access_token)):
    try:
        out[name] = {"acts_as": check(credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials=%r),
                                      x_act_as_agent=%r)}
    except HTTPException as e:
        out[name] = {"status": e.status_code, "detail": str(e.detail)}
print("RESULT " + json.dumps(out))
""" % (ADMIN, AGENT)

FAUCET = """
import asyncio, json
from teg_core_service.api.v1 import endpoints_token as et
from teg_core_service.api.v1.schemas import TestFaucetRequest
calls = []
def reached(*a, **k):                           # the faucet's first ledger step: reaching it means the gate let it through
    calls.append(1)
    raise RuntimeError("stopped at the ledger")
et.AgentCRUD.get_or_create = reached
status = None
try:
    asyncio.run(et.test_faucet(TestFaucetRequest(agent_did=%r), db=None))
except Exception as e:
    status = getattr(e, "status_code", None)
print("RESULT " + json.dumps({"reached_the_ledger": bool(calls), "status": status}))
""" % AGENT

DOCS = """
import json
from teg_core_service import main
print("RESULT " + json.dumps({"docs": main.app.docs_url, "redoc": main.app.redoc_url, "openapi": main.app.openapi_url}))
"""


def test_red_unset_environment_is_production_in_both_settings(tmp_path):
    r = _boot(SETTINGS, tmp_path, ENVIRONMENT=UNSET)
    assert (r.get("secure"), r.get("plain")) == ("production", "production"), r


@pytest.mark.parametrize("value", ["", "   "])
def test_red_empty_environment_is_production_in_both_settings(tmp_path, value):
    r = _boot(SETTINGS, tmp_path, ENVIRONMENT=value)
    assert (r.get("secure"), r.get("plain")) == ("production", "production"), r


def test_red_spaces_around_a_stated_environment_are_trimmed(tmp_path):
    r = _boot(SETTINGS, tmp_path, ENVIRONMENT=" development ")
    assert (r.get("secure"), r.get("plain")) == ("development", "development"), r


def test_red_a_teg_that_states_production_boots_with_cors_unset(tmp_path):
    r = _boot(SETTINGS, tmp_path, ENVIRONMENT="production", CORS_ALLOWED_ORIGINS=UNSET)
    assert r.get("secure") == "production" and r.get("cors") == [] and r.get("plain_cors") == [], r


def test_red_a_wildcard_cors_is_refused_at_boot_where_environment_is_unset(tmp_path):
    r = _boot(SETTINGS, tmp_path, ENVIRONMENT=UNSET, CORS_ALLOWED_ORIGINS='["*"]')
    assert "Wildcard CORS origins not allowed in production" in r.get("boot_error", ""), r


def test_red_the_admin_key_does_not_act_for_an_agent_where_environment_is_unset(tmp_path):
    r = _boot(IMPERSONATE, tmp_path, ENVIRONMENT=UNSET, ENABLE_ADMIN_IMPERSONATION="true", ADMIN_API_KEY=ADMIN)
    for route in ("agent_routes", "money_routes"):
        got = r.get(route) or {}
        assert got.get("status") == 403 and "production" in got.get("detail", ""), r


def test_red_the_test_faucet_stays_closed_where_environment_is_unset_whatever_its_flag(tmp_path):
    r = _boot(FAUCET, tmp_path, ENVIRONMENT=UNSET, TEG_TESTING_FAUCET_ENABLED="true")
    assert r == {"reached_the_ledger": False, "status": 403}, r


def test_red_docs_are_not_served_where_environment_is_unset(tmp_path):
    r = _boot(DOCS, tmp_path, ENVIRONMENT=UNSET)
    assert (r.get("docs"), r.get("redoc"), r.get("openapi")) == (None, None, "/api/v1/openapi.json"), r


def test_control_a_stated_development_keeps_the_development_branches(tmp_path):
    s = _boot(SETTINGS, tmp_path, ENVIRONMENT="development")
    assert (s.get("secure"), s.get("plain")) == ("development", "development"), s
    i = _boot(IMPERSONATE, tmp_path, ENVIRONMENT="development", ENABLE_ADMIN_IMPERSONATION="true", ADMIN_API_KEY=ADMIN)
    assert i.get("agent_routes") == {"acts_as": AGENT} and i.get("money_routes") == {"acts_as": AGENT}, i
    f = _boot(FAUCET, tmp_path, ENVIRONMENT="development", TEG_TESTING_FAUCET_ENABLED="true")
    assert f.get("reached_the_ledger") is True, f
    d = _boot(DOCS, tmp_path, ENVIRONMENT="development")
    assert d.get("docs") == "/docs", d


def test_control_staging_stays_staging(tmp_path):
    r = _boot(SETTINGS, tmp_path, ENVIRONMENT="staging")
    assert (r.get("secure"), r.get("plain")) == ("staging", "staging"), r


def test_control_an_unknown_environment_is_refused_at_boot(tmp_path):
    r = _boot(SETTINGS, tmp_path, ENVIRONMENT="prod")
    assert "environment" in r.get("boot_error", "").lower(), r
