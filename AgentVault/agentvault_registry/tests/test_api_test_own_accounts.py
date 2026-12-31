"""The accounts the testers use are their own: a second person the run makes and retires, and the federation suite's
standing accounts, which hold an admin right only while a run lasts (89-AM)."""
from __future__ import annotations

import asyncio
import base64
import json

import httpx
import pytest

from agentvault_registry.api_tests import second_person
from agentvault_registry.api_tests.federation_suite import runner
from agentvault_registry.api_tests.federation_suite import standing_accounts as standing
from agentvault_registry.api_tests.federation_suite.tests import test_event_emission_matrix as matrix
from agentvault_registry.api_tests.federation_suite.tests import test_rbac_5cluster_matrix as rbac_matrix


def run(coro):
    return asyncio.run(coro)


# ─── the run's second person ──────────────────────────────────────────────────

def registry(monkeypatch, *, environment, verified=True):
    """A registry that records what is asked of it."""
    seen, state = [], {"verified": verified}

    def answer(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        seen.append((request.method, path, request.content.decode()))
        if path.endswith("/public/registry-config"):
            return httpx.Response(200, json={"environment": environment})
        if path.endswith("/auth/register"):
            return httpx.Response(201, json={})
        if path.endswith("/auth/login"):
            return httpx.Response(200, json={"access_token": "t"}) if state["verified"] else httpx.Response(403, json={})
        if path.endswith("/developers/me"):
            return httpx.Response(200, json={"id": 7})
        if path.endswith("/admin/developers"):
            email = json.loads(next(body for m, p, body in seen if p.endswith("/auth/register")))["email"]
            return httpx.Response(200, json={"developers": [{"id": 7, "email": email}]})
        if path.endswith("/force-email-verify"):
            state["verified"] = True
            return httpx.Response(200, json={})
        if path.endswith("/account/request-deletion"):
            return httpx.Response(202, json={})
        return httpx.Response(404, json={})

    monkeypatch.setattr(second_person, "_client",
                        lambda base: httpx.AsyncClient(base_url="http://target", transport=httpx.MockTransport(answer)))
    return seen


def test_a_second_person_is_made_by_the_run_and_retired(monkeypatch):
    seen = registry(monkeypatch, environment="sandbox")
    person, why = run(second_person.make("http://target"))
    assert why == "" and person.token == "t" and person.email.startswith("apitest-second-")
    again, _ = run(second_person.make("http://target"))
    assert again.email != person.email and again.password != person.password
    assert run(second_person.retire("http://target", person)) == ""
    method, path, body = seen[-1]
    assert (method, path) == ("POST", "/api/v1/account/request-deletion")
    assert json.loads(body) == {"password": person.password, "confirmation": "DELETE MY ACCOUNT"}


def test_nobody_is_registered_on_a_registry_that_states_no_sandbox(monkeypatch):
    seen = registry(monkeypatch, environment="production")
    person, why = run(second_person.make("http://target"))
    assert person is None and "production" in why
    assert [path for _, path, _ in seen] == ["/api/v1/public/registry-config"]


def test_a_registry_that_verifies_mail_is_answered_by_the_runs_admin(monkeypatch):
    registry(monkeypatch, environment="sandbox", verified=False)
    person, why = run(second_person.make("http://target"))
    assert person is None and "could not sign in" in why
    seen = registry(monkeypatch, environment="sandbox", verified=False)
    person, why = run(second_person.make("http://target", "admin-token"))
    assert person is not None and why == ""
    assert any(path == "/api/v1/admin/developers/7/force-email-verify" for _, path, _ in seen)


# ─── the federation suite's standing accounts ─────────────────────────────────

def token_of(developer_id):
    claims = base64.urlsafe_b64encode(json.dumps({"sub": str(developer_id)}).encode()).decode().rstrip("=")
    return f"h.{claims}.s"


class Admin:
    """The admin's MCP tools over a registry held in a dict."""

    def __init__(self, *, refuse=(), dead=False, names=()):
        self.accounts, self.refuse, self.dead, self.calls = {}, set(refuse), dead, []
        self.names = set(names)    # developer names already held on this registry: unique, as routers/auth.register

    async def call(self, tool, args=None, **kw):
        self.calls.append(tool)
        if self.dead:
            raise ConnectionError("gone")
        if tool == "adminGetDeveloperToken":
            row = self.accounts.get(args["email"])
            ok = row and row["password"] == args["password"]
            return {"access_token": token_of(row["id"])} if ok else {"error": "401"}
        if tool == "adminRequest" and args["method"] == "POST":
            body = args["body"]
            if body["name"].lower() in {n.lower() for n in self.names}:     # crud.developer: case-insensitive
                return {"status_code": 409, "response": {"detail": "Username (developer name) already exists."}}
            self.names.add(body["name"])
            self.accounts[body["email"]] = {"id": 100 + len(self.accounts), "password": body["password"], "flags": {}}
            return {"status_code": 201}
        if tool == "adminRequest":
            rows = [{"id": row["id"], "email": email, **row["flags"]} for email, row in self.accounts.items()]
            return {"status_code": 200, "response": {"developers": rows}}
        if tool == "updateDeveloperAdminFlags":
            if args["developer_id"] not in self.refuse:
                row = next(r for r in self.accounts.values() if r["id"] == args["developer_id"])
                row["flags"] = dict(args["admin_flags"])
        return {}

    def held(self):
        return {e.split("-")[0]: sorted(f for f, on in r["flags"].items() if on) for e, r in self.accounts.items()}


class Rig:
    def __init__(self, admin):
        self.admin = admin

    def mcp(self, label):
        assert label == "sandbox-A-admin"
        return self.admin


@pytest.fixture(autouse=True)
def node_secret(monkeypatch):
    monkeypatch.setenv("API_KEY_SECRET", "node-one")


def test_two_nodes_get_their_own_standing_accounts(monkeypatch):
    mine = standing.email_for("rbac_treasury"), standing.password_for("x@test.sandbox")
    monkeypatch.setenv("API_KEY_SECRET", "node-two")
    assert (standing.email_for("rbac_treasury"), standing.password_for("x@test.sandbox")) != mine
    monkeypatch.delenv("API_KEY_SECRET")
    with pytest.raises(standing.PreconditionUnmet):
        standing.password_for("x@test.sandbox")


def test_a_standing_account_is_made_on_first_use_and_holds_exactly_what_was_asked():
    admin = Admin()
    token, developer_id = run(standing.sign_in(Rig(admin), "rbac_treasury", "admin_treasury"))
    assert developer_id == 100 and token == token_of(100)
    assert admin.held() == {"rbac_treasury": ["admin_treasury"]}
    assert run(standing.sign_in(Rig(admin), "rbac_treasury"))[1] == 100 and admin.calls.count("forceEmailVerify") == 1


def test_a_standing_account_is_made_where_an_older_account_holds_the_roles_plain_name():
    """TESTER_NIGHT_20261229.md: on sbx-alpha four accounts of September hold "rbac_support" and its siblings, and a
    developer name is unique. The display name carries the node's mark, so every role's account is made all the same."""
    admin = Admin(names={role for role in standing.ROLES})
    for flag in standing.ADMIN_FLAGS:
        got = run(standing.sign_in(Rig(admin), flag.replace("admin_", "rbac_"), flag))
        assert got is not None, flag
    assert sorted(admin.held()) == sorted(flag.replace("admin_", "rbac_") for flag in standing.ADMIN_FLAGS)


@pytest.mark.parametrize("cluster", ["admin_support", "admin_enforcement", "admin_federation", "admin_platform"])
def test_the_rbac_matrix_makes_its_account_where_older_accounts_hold_the_plain_names(monkeypatch, cluster):
    """TESTER_NIGHT_20261229.md: the four rbac_admin_*_owner_matrix rows met 409 on sbx-alpha. The matrix registers
    its account itself; with the node's mark in the name it is made beside the older accounts."""
    plain = cluster.replace("admin_", "")
    monkeypatch.setattr(rbac_matrix, "_DEV_CACHE", {})
    admin = Admin(names={f"rbac_{plain}", f"RBAC-{plain}"})
    developer_id, token = run(rbac_matrix._ensure_rbac_dev(Rig(admin), cluster))
    assert developer_id == 100 and token == token_of(100)
    assert admin.held() == {f"rbac_{plain}": [cluster]}


def test_the_display_name_carries_the_same_mark_as_the_address(monkeypatch):
    name, email = standing.name_for("rbac_support"), standing.email_for("rbac_support")
    assert name != "rbac_support" and email == f"{name}@test.sandbox"
    monkeypatch.setenv("API_KEY_SECRET", "node-two")
    assert standing.name_for("rbac_support") != name


def test_the_end_of_a_run_takes_every_right_back():
    admin = Admin()
    for flag in standing.ADMIN_FLAGS:
        run(standing.sign_in(Rig(admin), flag.replace("admin_", "rbac_"), flag))
    admin.accounts["somebody@test.sandbox"] = {"id": 1, "password": "p", "flags": {"admin_platform": True}}
    assert run(standing.take_rights_back(Rig(admin))) == []
    held = admin.held()
    assert held.pop("somebody@test.sandbox") == ["admin_platform"]        # not the suite's: untouched
    assert held and not any(held.values())


def test_a_right_that_stays_is_named_and_an_unreachable_registry_is_not_a_clean_answer():
    admin = Admin()
    _, developer_id = run(standing.sign_in(Rig(admin), "rbac_platform", "admin_platform"))
    admin.refuse = {developer_id}
    assert run(standing.take_rights_back(Rig(admin))) == [developer_id]
    assert run(standing.take_rights_back(Rig(Admin(dead=True)))) is None


def test_the_suite_takes_the_rights_back_even_when_the_run_breaks(monkeypatch):
    asked = []

    async def breaks(*a, **kw):
        raise RuntimeError("the run broke")

    async def no_preflight(*a, **kw):
        return None

    async def take(rig):
        asked.append(rig)
        return []

    monkeypatch.setattr(runner, "execute_all", breaks)
    monkeypatch.setattr(runner, "_preflight_credentials", no_preflight)
    monkeypatch.setattr(runner, "FederationTestRig", lambda: "the rig")
    monkeypatch.setattr(standing, "take_rights_back", take)
    with pytest.raises(RuntimeError):
        run(runner.run_federation_suite())
    assert asked == ["the rig"]


# ─── the event matrix's account that holds a right for a moment ─────────────

GIVES_AND_TAKES = "/api/v1/admin/developers/5/admin-flags"
LIFECYCLE = ["force-email-verify", "admin-flags", "gift-provisioning", "revoke-api-keys", "force-password-reset",
             "disable-2fa", "suspend", "reinstate"]


@pytest.mark.parametrize("broken, how", [(None, None), ("the events", "raises")]
                         + [(step, how) for step in LIFECYCLE for how in ("refused", "raises")])
def test_the_lifecycle_test_takes_its_right_back_whatever_step_fails(monkeypatch, broken, how):
    calls, made = [], {}

    async def rest(rig, method, path, *, body=None, **kw):
        calls.append((method, path, body))
        if path == "/api/v1/auth/register":
            made["email"] = body["email"]
            return 201, {}
        if path.startswith("/api/v1/admin/developers?search="):
            return 200, {"developers": [{"id": 5, "email": made["email"]}]}
        if broken and path.endswith("/" + broken) and (body or {}).get("admin_support") is not False:
            if how == "raises":
                raise ConnectionError("gone")
            return 500, {"detail": "the step broke"}
        return 200, {}

    async def measured(*args, **kwargs):
        if broken == "the events":
            raise ConnectionError("gone")
        return "measured"

    monkeypatch.setattr(matrix, "_rest", rest)
    monkeypatch.setattr(matrix, "_await_events", measured)
    if broken is None:
        assert run(matrix.test_developer_admin_lifecycle_events(object())) == "measured"
    else:
        with pytest.raises((matrix.PreconditionUnmet, ConnectionError)):
            run(matrix.test_developer_admin_lifecycle_events(object()))
        assert broken == "the events" or any(path.endswith("/" + broken) for _, path, _ in calls)
    method, path, body = [c for c in calls if c[1].startswith("/api/v1/admin/developers/5/")][-1]
    assert (method, path, body["admin_support"]) == ("PUT", GIVES_AND_TAKES, False)
