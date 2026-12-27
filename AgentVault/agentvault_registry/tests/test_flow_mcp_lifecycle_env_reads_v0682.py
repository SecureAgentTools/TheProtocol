"""V0682 82-SM: the MCP lifecycle flow reads a frame's environment in its own process, on the registry it runs in.

Three reads were shell commands in the target container: the two seeded non-admin logins (`P=$(printenv VAR); curl ...`)
and the posture modes (`printenv VAR || true`). The HTTP road runs a curl to the registry and nothing else, and no frame
holds a Docker socket, so on such a frame none of them ran: the logins were never sent (the second developer's since
2026-11-30 03:06Z) and every mode read as unset. Now, on the registry the tester runs in, the password and the modes are
read in process and the logins posted over the road; on another registry the modes come from what it states (its public
configuration states the liability mode, and neither IRONKEY mode), else they are not measured, with the reason. A mode
that was not read is never "unset", in the flow's posture or in the earned lifecycle that reads it.

The frame here has no Docker socket: the real exec_in_container and the HTTP road's own parser decide what runs, and only
the HTTP answers are fakes (the routes' shapes: a login's token or 401, the public configuration).
"""
from __future__ import annotations

import asyncio
import base64
import json
import re
import urllib.parse
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests import http_road
from agentvault_registry.api_tests import multiframe_helpers as mh
from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as flow
from agentvault_registry.api_tests.contracts import earned_agent_public as eap
from agentvault_registry.api_tests.contracts import earned_fixtures as ef

THIS = "sbx-alpha-registry"
OTHER = "cloud-op-sbxalphaop-registry"
SEEDED = {"non_admin_dev@test.sandbox": ("SANDBOX_NON_ADMIN_PASSWORD", "pw-non-admin-for-the-test"),
          "developer@test.sandbox": ("SANDBOX_DEVELOPER_PASSWORD", "pw-developer-for-the-test")}


def _jwt(claims):
    return "h." + base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=") + ".s"


class Frame:
    """A frame with no Docker socket: the real exec_in_container and the road's own parser, fake HTTP answers."""

    def __init__(self, config=None, config_status=200):
        self.config = config if config is not None else {"liability_mode": "shadow", "environment": "sandbox"}
        self.config_status = config_status
        self.posted = []         # (container, path, form) of each call the road took
        self.refused = []        # each command that needed docker exec (the socket was asked about)

    def run(self, container, args, timeout=30):
        script = http_road.registry_http_script(args)          # the road's own parser decides
        if script is None:
            return None
        base, how = http_road.registry_base(container)
        if base is None:
            return http_road.NOT_RUN_RC, how, 0
        path = re.search(r"'?http://localhost:8000(/[^' ]*)'?", script).group(1)
        m = re.search(r"echo '([A-Za-z0-9+/=]*)' \| base64 -d", script)
        form = urllib.parse.parse_qs(base64.b64decode(m.group(1)).decode()) if m else {}
        self.posted.append((container, path, form))
        status, body = self.answer(path, form)
        return 0, json.dumps(body) + f"\n{mh._HTTP_MARKER}{status}--", 3

    def answer(self, path, form):
        if path == "/api/v1/auth/login":
            user, pw = (form.get("username") or [""])[0], (form.get("password") or [""])[0]
            if user in SEEDED and SEEDED[user][1] == pw:
                return 200, {"access_token": f"token-of-{user}", "token_type": "bearer"}
            return 401, {"detail": "Incorrect email or password"}
        if path == "/api/v1/admin/api-test/reset-sandbox":
            return 200, {"sentinel": {"did": "did:theprotocol:sentinel", "client_id": "cid", "client_secret": "csecret"}}
        if path == "/api/v1/auth/agent/token":
            return 200, {"access_token": _jwt({"agent_id": 7})}
        if path == "/api/v1/admin/api-test/flow-values":
            return 200, {"flow_values": {}}
        if path == "/api/v1/public/registry-config":
            return self.config_status, (self.config if self.config_status == 200 else {"detail": "unavailable"})
        return 404, {"detail": "Not Found"}

    def socket(self):
        self.refused.append(True)
        return False


@pytest.fixture
def frame(monkeypatch):
    f = Frame()
    monkeypatch.setattr(http_road, "run", f.run)
    monkeypatch.setattr(http_road, "docker_socket_present", f.socket)
    monkeypatch.setattr(http_road, "registry_base",
                        lambda c: (http_road.LOCAL, "this registry itself, on loopback as the exec was") if c == THIS
                        else ("http://cloud-op-sbxalphaop-registry:8000", "its name, on a network this registry shares"))
    for user, (var, pw) in SEEDED.items():
        monkeypatch.setenv(var, pw)
    for var in flow._POSTURE_VARS:
        monkeypatch.delenv(var, raising=False)
    return f


def _bootstrap(monkeypatch, frame):
    minted = []

    async def _throwaway(container, role, invite=None):
        minted.append(role)
        return {"why": "no throwaway in this test"}

    async def _no_listing(target, jwt):
        return ""

    monkeypatch.setattr(flow, "_mint_throwaway_developer", _throwaway)
    monkeypatch.setattr(flow, "_live_exchange_listing", _no_listing)
    bag = asyncio.run(flow._bootstrap_fixtures(SimpleNamespace(a_registry_container=THIS), _jwt({"sub": "2"})))
    return bag, minted


# ── the two seeded logins ──────────────────────────────────────────────────────────────────────────────────────────────

def test_on_a_frame_with_no_socket_both_seeded_logins_are_sent_and_their_tokens_kept(monkeypatch, frame):
    bag, minted = _bootstrap(monkeypatch, frame)
    assert bag is not None
    assert bag.developer_jwt_nonadmin == "token-of-non_admin_dev@test.sandbox"
    assert bag.developer_jwt_nonadmin2 == "token-of-developer@test.sandbox"
    assert bag.nonadmin_source == "seeded non_admin_dev@test.sandbox"
    assert "principal" not in minted, "the seeded non-admin worked, so no throwaway stands in for it"
    logins = [(c, f["username"][0]) for c, p, f in frame.posted if p == "/api/v1/auth/login"]
    assert logins == [(THIS, "non_admin_dev@test.sandbox"), (THIS, "developer@test.sandbox")]
    assert frame.refused == [], "nothing in the bootstrap needed docker exec"


def test_the_login_reads_the_password_in_process_and_its_form_carries_it(frame):
    code, token, why = asyncio.run(flow._seeded_login(THIS, "developer@test.sandbox", "SANDBOX_DEVELOPER_PASSWORD"))
    assert (code, token, why) == ("200", "token-of-developer@test.sandbox", "")
    [(container, path, form)] = frame.posted
    assert container == THIS and path == "/api/v1/auth/login"
    assert form == {"username": ["developer@test.sandbox"], "password": ["pw-developer-for-the-test"]}


def test_an_unset_password_sends_nothing_and_says_so(frame, monkeypatch):
    monkeypatch.delenv("SANDBOX_DEVELOPER_PASSWORD")
    code, token, why = asyncio.run(flow._seeded_login(THIS, "developer@test.sandbox", "SANDBOX_DEVELOPER_PASSWORD"))
    assert token == "" and "SANDBOX_DEVELOPER_PASSWORD is not set on this registry" in why
    assert frame.posted == []


def test_a_refused_login_says_what_the_route_answered_and_never_the_password(frame, monkeypatch):
    monkeypatch.setenv("SANDBOX_DEVELOPER_PASSWORD", "a-stale-password")
    code, token, why = asyncio.run(flow._seeded_login(THIS, "developer@test.sandbox", "SANDBOX_DEVELOPER_PASSWORD"))
    assert code == "401" and token == ""
    assert "answered HTTP 401" in why and "Incorrect email or password" in why
    assert "a-stale-password" not in why


def test_on_another_registry_no_login_is_made_and_the_reason_is_named(frame):
    code, token, why = asyncio.run(flow._seeded_login(OTHER, "developer@test.sandbox", "SANDBOX_DEVELOPER_PASSWORD"))
    assert token == "" and frame.posted == []
    assert "read only on the registry the tester runs in" in why and OTHER in why


# ── the posture modes ──────────────────────────────────────────────────────────────────────────────────────────────────

def test_on_this_registry_the_modes_are_read_in_process(frame, monkeypatch):
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    monkeypatch.setenv("AGENT_DELEGATION_MODE", "enforce")
    posture, unread = asyncio.run(flow._read_posture(THIS))
    assert posture == {"AGENT_RBAC_MODE": "enforce", "AGENT_DELEGATION_MODE": "enforce", "LIABILITY_MODE": ""}
    assert unread == {}
    assert frame.posted == [] and frame.refused == []


def test_on_this_registry_an_unset_mode_is_measured_unset(frame):
    posture, unread = asyncio.run(flow._read_posture(THIS))
    assert posture == {v: "" for v in flow._POSTURE_VARS} and unread == {}
    assert any("IRONKEY is OFF" in c for c in flow._posture_complaints(posture))


def test_on_another_registry_a_mode_comes_from_what_it_states_else_not_measured(frame):
    posture, unread = asyncio.run(flow._read_posture(OTHER))
    assert posture == {"AGENT_RBAC_MODE": None, "AGENT_DELEGATION_MODE": None, "LIABILITY_MODE": "shadow"}
    assert set(unread) == {"AGENT_RBAC_MODE", "AGENT_DELEGATION_MODE"}
    for var, why in unread.items():
        assert OTHER in why and f"does not state {var}" in why, why
    assert [(c, p) for c, p, _ in frame.posted] == [(OTHER, "/api/v1/public/registry-config")]
    assert frame.refused == [], "no printenv was tried"


def test_an_unreadable_configuration_leaves_every_mode_not_measured(frame):
    frame.config_status = 503
    posture, unread = asyncio.run(flow._read_posture(OTHER))
    assert posture == {v: None for v in flow._POSTURE_VARS}
    assert "answered HTTP 503" in unread["LIABILITY_MODE"]


def test_a_mode_not_read_is_neither_off_nor_a_disagreement():
    posture = {"AGENT_RBAC_MODE": None, "AGENT_DELEGATION_MODE": None, "LIABILITY_MODE": "shadow"}
    assert flow._posture_complaints(posture) == []
    assert flow._posture_complaints({**posture, "AGENT_RBAC_MODE": "enforce"}) == []


# ── the earned lifecycle that reads the operator's mode ────────────────────────────────────────────────────────────────

@pytest.fixture
def lifecycle(monkeypatch):
    asked = []

    class _NoSubjects:
        def __init__(self, *a, **k):
            pass

        async def agent(self, *a, **k):
            return {"why": "no attesting agent in this test"}

        async def close(self):
            return None

    async def _refusal_step(*a, **k):
        asked.append(a[2])
        return True

    monkeypatch.setattr(ef, "Throwaways", _NoSubjects)
    monkeypatch.setattr(ef, "refusal_step", _refusal_step)

    def run(posture, unread=None):
        bag = SimpleNamespace(target_posture=posture, target_posture_unread=unread or {}, sentinel_jwt="s",
                              sentinel_did="did:theprotocol:sentinel", developer_jwt="d", developer_id="2")
        outcomes = {}
        asyncio.run(eap.lifecycle_earned_teg_attestation(None, None, bag, outcomes))
        return outcomes, asked
    return run


ROW = ef.refusal_row("theprotocol_submitTegAttestation", "an agent without reputation.signal")


def test_the_refusal_is_not_measured_when_the_operators_mode_was_not_read(lifecycle):
    why = f"{OTHER} is not the registry the tester runs in (...), and a registry's public configuration does not state it"
    outcomes, asked = lifecycle({"AGENT_RBAC_MODE": None, "AGENT_DELEGATION_MODE": None, "LIABILITY_MODE": "off"},
                                {"AGENT_RBAC_MODE": why})
    text = json.dumps(outcomes[ROW], default=str)
    assert "was not measured" in text and why in text, text
    assert "unset" not in text, text
    assert asked == [], "the refusal is not asked where the mode is not known"


def test_the_refusal_is_asked_where_the_mode_enforces_and_skipped_where_it_is_unset(lifecycle):
    outcomes, asked = lifecycle({"AGENT_RBAC_MODE": "enforce"})
    assert asked == ["theprotocol_submitTegAttestation"] and ROW not in outcomes
    outcomes, _ = lifecycle({"AGENT_RBAC_MODE": ""})
    assert "AGENT_RBAC_MODE unset" in json.dumps(outcomes[ROW], default=str)


# ── 89-MT11: the read after the attestation holds the run's own one, and an empty list is no pass ──────────────────

@pytest.mark.parametrize("listed, said", [
    ([{"attestation_id": "att-1"}], None),
    ([], "does not list the attestation att-1"),
    ([{"attestation_id": "att-other"}], "does not list the attestation att-1"),
])
def test_the_attestation_the_agent_just_submitted_must_be_listed(monkeypatch, listed, said):
    checked = []

    class _OneAgent:
        def __init__(self, *a, **k):
            pass

        async def agent(self, *a, **k):
            return {"did": "did:theprotocol:attester", "agent_jwt": "A"}

        async def close(self):
            return None

    async def _rest(*a, **k):
        return 201, {}

    async def _step(rpc, parse, tool, tier, args, jwt, outcomes, **k):
        if tool == "theprotocol_submitTegAttestation":
            return True, {"attestation_id": "att-1"}
        checked.append(k["verify_against_check"]({"attestations": listed, "total": len(listed)}))
        return True, {}

    monkeypatch.setattr(ef, "Throwaways", _OneAgent)
    monkeypatch.setattr(eap, "_rest", _rest)
    monkeypatch.setattr(ef, "step", _step)
    bag = SimpleNamespace(target_posture={"AGENT_RBAC_MODE": ""}, target_posture_unread={}, sentinel_jwt="s",
                          sentinel_did="did:theprotocol:sentinel", developer_jwt="d", developer_id="2")
    asyncio.run(eap.lifecycle_earned_teg_attestation(None, None, bag, {}))
    assert len(checked) == 1, "the list was not read after the attestation"
    assert (checked[0] is None) if said is None else (said in (checked[0] or "")), checked

