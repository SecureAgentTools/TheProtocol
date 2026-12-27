"""The MCP tester's lifecycle for the four funds-hold tools (contracts/earned_ad_holds).

A fake target answers the tools and routes the way the product does, and reads the run's passkey with the product's own
WebAuthn checks (services.webauthn), so a passkey the registry would refuse fails here too. Each test that says "turns
red" makes one answer wrong and asserts the tool's own effect row fails and says why. Where the target does not say it is
torn down, nothing is written and nobody is made an administrator. The cleanup is asserted: no hold standing, nothing
waiting, the administrator's flag taken back.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.contracts import earned_ad_holds as H
from agentvault_registry.api_tests.contracts.earned_ad_ephemeral import EPHEMERAL_ENV
from agentvault_registry.api_tests.contracts.earned_fixtures import effect_name
from agentvault_registry.services import webauthn as wa

FOUR = H.FOUR


def _answer(payload):
    return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}


class _Target:
    """Holds in small: an act asks a person (428 with a challenge), the passkey's answer approves it once, the same call
    with challenge_id takes the act. The third recorded offense leaves a slash waiting. `lie` makes one answer wrong."""

    def __init__(self, lie="", mode="enforce", presence="enforce"):
        self.lie, self.mode, self.presence, self.n = lie, mode, presence, 0
        self.admins, self.holds, self.challenges, self.pending, self.rejected, self.writes = set(), {}, {}, {}, [], []
        self.passkey, self.secret, self.used_codes, self.offenses, self.agents, self.deleted = None, None, [], 0, [], []
        self.tokens, self.funded = {}, []

    def _next(self):
        self.n += 1
        return self.n

    async def mint(self, role):
        i = self._next() + 100
        self.tokens[f"dev-{i}"] = i
        return {"email": f"mcp-throwaway-{i}@example.com", "password": "x" * 16, "developer_id": i, "access_token": f"dev-{i}"}

    async def target_db(self, sql, params, write=False):
        self.writes.append(sql)
        if sql == H.ADMIN_SQL:
            self.admins.add(params["d"])
        elif sql == H.UNADMIN_SQL:
            self.admins.discard(params["d"])
        else:
            raise AssertionError(f"an unexpected write: {sql}")
        return 1, None

    # -- routes ------------------------------------------------------------------------------------------------------
    def route(self, method, path, body, jwt):
        who = self.tokens.get(jwt)
        if path == "/api/v1/admin/enforcement/funds-holds":
            return 200, {"mode": self.mode, "presence": self.presence, "holds": []}
        if path == "/api/v1/teg/treasury/fund-agent":
            self.funded.append(body["target_agent_did"])
            return 200, {}
        assert who in self.admins, f"{path} asked by someone who is no administrator of the run"
        if path == "/api/v1/auth/2fa/setup":
            import pyotp
            self.secret = pyotp.random_base32()
            return 200, {"status": "setup_required", "secret_raw": self.secret}
        if path == "/api/v1/auth/2fa/verify":
            import pyotp
            if not pyotp.TOTP(self.secret).verify(body["code"], valid_window=1):
                return 400, {"detail": "Invalid code"}
            self.used_codes.append(body["code"])
            return 200, {"status": "enabled"}
        if path == "/api/v1/liability/webauthn/options":
            return 200, {"rp": {"id": "localhost"}, "challenge": "cmVnaXN0cmF0aW9uLWNoYWxsZW5nZQ"}
        if path == "/api/v1/liability/webauthn/register":
            if body.get("totp_code") in self.used_codes or self.lie == "no_passkey":
                return 428, {"error": "step_up_required", "message": "a current code"}
            cred, cose, _rp = wa.verify_registration(
                attestation_object_b64u=body["attestation_object"], client_data_json_b64u=body["client_data_json"],
                expected_challenge_b64u="cmVnaXN0cmF0aW9uLWNoYWxsZW5nZQ", expected_rp_ids=["localhost"])
            self.passkey = (cred, cose)
            return 200, {"status": "enrolled"}
        if path == "/api/v1/liability/challenges/pending":
            return 200, {"challenges": [{"id": k, "challenge_hash": v["hash"]} for k, v in self.challenges.items()
                                        if not v["approved"]]}
        if path.startswith("/api/v1/liability/challenges/") and path.endswith("/approve"):
            chid = path.split("/")[-2]
            ch = self.challenges[chid]
            import base64
            expected = base64.urlsafe_b64encode(bytes.fromhex(ch["hash"])).rstrip(b"=").decode()
            ok, why, _count = wa.verify_assertion(
                cose_public_key_b64u=self.passkey[1], client_data_json_b64u=body["client_data_json"],
                authenticator_data_b64u=body["authenticator_data"], signature_b64u=body["signature"],
                expected_challenge_b64u=expected, expected_rp_ids=["localhost"])
            if not ok or body["credential_id"] != self.passkey[0]:
                return 401, {"error": why or "another credential"}
            ch["approved"] = True
            return 200, {"status": "approved"}
        return 404, {"detail": f"no route {method} {path}"}

    # -- tools -------------------------------------------------------------------------------------------------------
    def _asks(self, tool, args):
        """The 428 of an act that no person has approved, or None."""
        ch = self.challenges.get(args.get("challenge_id") or "")
        if ch and ch["approved"] and ch["tool"] == tool and not ch["used"]:
            ch["used"] = True
            return None
        if self.presence == "off" or self.lie == "asks_nobody":
            return None
        chid = f"lch_{self._next()}"
        self.challenges[chid] = {"hash": f"{self.n:064x}", "approved": False, "used": False, "tool": tool}
        return (False, _answer({"error": f"HTTP 428: step_up_required: Confirm this act on your phone challenge_id={chid} "
                                         f"(approve it on the phone, then call again with challenge_id)"}), "428")

    def _view(self, h):
        return {k: v for k, v in h.items() if k != "acts"}

    async def rpc_admin(self, tool, args, jwt="", timeout=20):
        ok = lambda body: (True, _answer(body), "200")
        no = lambda body, code: (False, _answer(body), str(code))
        if tool == "theprotocol_adminRequest":
            status, body = self.route(args["method"], args["endpoint"], args.get("body") or {}, args.get("developer_jwt") or jwt)
            return ok({"status_code": status, "response": body})
        if tool == "theprotocol_forceEmailVerify":
            return ok({"status": "ok"})
        if tool == H.HOLDS:
            did = args["agent_did"]
            mine = [h for h in self.holds.values() if h["agent_did"] == did]
            held = any(h["active"] for h in mine) and self.lie != "not_held"
            return ok({"agent_did": did, "held": held, "holds": mine})
        if tool == H.OFFENSE:
            self.offenses += 1
            if self.offenses < 3 or self.lie == "no_slash":
                return ok({"action_id": f"act_{self.offenses}", "action_type": "warning", "status": "executed", "amount": None})
            self.pending[f"act_{self.offenses}"] = True
            return ok({"action_id": f"act_{self.offenses}", "action_type": "slash_liquid", "status": "pending_approval", "amount": 2})
        if tool == H.REJECT:
            self.rejected.append(args["action_id"])
            self.pending.pop(args["action_id"], None)
            return ok({"status": "rejected"})
        assert self.tokens.get(jwt) in self.admins, f"{tool} called by someone who is no administrator of the run"
        if self.lie == "flat_refusal" and tool == H.PLACE:
            return no({"error": "HTTP 500: Internal Server Error"}, 500)
        asked = self._asks(tool, args)
        if asked:
            return asked
        if tool == H.PLACE:
            hid = f"hold_{self._next()}"
            self.holds[hid] = {"hold_id": hid, "agent_did": args["agent_did"], "active": True, "source": "admin",
                               "expires_at": "2026-01-08T00:00:00+00:00", "renewed_at": None, "acts": [{"act": "place"}]}
            view = self._view(self.holds[hid])
            if self.lie == "place_agent":
                view = {**view, "agent_did": "did:theprotocol:Other"}
            return ok({"hold": view})
        h = self.holds.get(args.get("hold_id"))
        if not h or not h["active"]:
            return no({"error": "HTTP 409: the hold has ended"}, 409)
        if tool == H.RENEW:
            h["renewed_at"] = "2026-01-02T00:00:00+00:00"
            if self.lie != "renew_no_longer":
                h["expires_at"] = "2026-01-09T00:00:00+00:00"
            else:
                h["expires_at"] = "2026-01-07T00:00:00+00:00"
            h["acts"].append({"act": "renew"})
            return ok({"hold": self._view(h)})
        if tool == H.ESCALATE:
            assert args["slash_ref"].removeprefix("slash-") in self.pending
            if self.lie != "escalation_lost":
                h["acts"].append({"act": "escalate"})
            return ok({"hold": self._view(h), "escalation": {"max_amount": args["max_amount"]}})
        if tool == H.RELEASE:
            if self.lie != "stays_held":
                h["active"] = False
            h["acts"].append({"act": "release"})
            return ok({"hold": {**self._view(h), "active": False}})
        return no({"error": f"HTTP 404: no tool {tool}"}, 404)

    async def rpc(self, tool, args, jwt="", timeout=20):
        ok = lambda body, code="200": (True, _answer(body), code)
        if tool == "theprotocol_createAgent":
            did = f"did:theprotocol:Agent{self._next()}"
            self.agents.append(did)
            return ok({"did": did, "client_id": "c", "client_secret": "s"}, "201")
        if tool == "theprotocol_getAgentToken":
            return ok({"access_token": "agent-jwt"})
        if tool == "theprotocol_getBatchAgentBalances":
            return ok({"balances": {d: {"balance": "0"} for d in args["agent_dids"]}})
        if tool == "theprotocol_deleteMyAgentByDev":
            self.deleted.append(args["agent_did"])
            return ok({})
        if tool == "theprotocol_requestAccountDeletion":
            return ok({})
        return False, _answer({"error": f"Error: HTTP 404: no tool {tool}"}), "404"


@pytest.fixture(autouse=True)
def torn_down(monkeypatch):
    monkeypatch.setenv(EPHEMERAL_ENV, "true")


@pytest.fixture(autouse=True)
def own_clock(monkeypatch):
    """A two-factor code counts once and changes every 30 s, so the lifecycle waits for the next one. These tests keep
    their own time, which its sleep moves on: the codes and their checking read that clock and nothing really waits."""
    import datetime
    import time

    import pyotp
    clock = [time.time()]
    verify = pyotp.TOTP.verify

    async def sleep(seconds):
        clock[0] += seconds

    def at_the_clock(self, code, for_time=None, valid_window=0):
        return verify(self, code, for_time or datetime.datetime.fromtimestamp(clock[0]), valid_window)

    monkeypatch.setattr(H, "asyncio", SimpleNamespace(sleep=sleep))          # the lifecycle's own wait, nobody else's
    monkeypatch.setattr(pyotp.TOTP, "now", lambda self: self.at(int(clock[0])))
    monkeypatch.setattr(pyotp.TOTP, "verify", at_the_clock)
    return clock


def _run(target):
    bag = SimpleNamespace(developer_jwt="admin-jwt", developer_id="1", rpc_admin=target.rpc_admin,
                          mint_throwaway=target.mint, target_db=target.target_db, throwaway_balances=[])
    outcomes: dict = {}
    asyncio.run(H.lifecycle_earn_funds_hold(target.rpc, F._parse_rpc_result, bag, outcomes))
    return outcomes


def _row(outcomes, tool):
    return outcomes[effect_name(tool)]


def _clean(t):
    assert not any(h["active"] for h in t.holds.values()), t.holds
    assert t.pending == {} and t.admins == set()


@pytest.mark.parametrize("presence", ["enforce", "off"])
def test_an_honest_target_earns_all_four_rows_and_nothing_is_left_standing(presence):
    t = _Target(presence=presence)
    out = _run(t)
    for tool in FOUR:
        assert _row(out, tool)["healthy"] is True and not _row(out, tool).get("skip_reason"), _row(out, tool)
    _clean(t)
    assert t.rejected and t.funded == t.agents[:1]
    used = [c for c in t.challenges.values() if c["used"]]
    assert len(used) == (4 if presence == "enforce" else 0)          # each act approved with the passkey, once


def test_the_hold_lists_filter_row_is_asked_while_the_runs_hold_stands(monkeypatch):
    """89-MT5: the pass over every filtered list runs beside this lifecycle and found the hold list empty."""
    from agentvault_registry.api_tests.contracts import probe_seeds
    t = _Target()
    asked = []

    async def measure(tool, _bag, _outcomes, _where):
        asked.append((tool, sum(1 for h in t.holds.values() if h["active"])))
    monkeypatch.setattr(probe_seeds, "measure_own_filter", measure)
    _run(t)
    assert asked == [("theprotocol_getFundsHolds", 1)]


def test_a_target_that_is_not_torn_down_gets_no_administrator_and_no_call(monkeypatch):
    monkeypatch.delenv(EPHEMERAL_ENV)
    t = _Target()
    out = _run(t)
    assert t.writes == [] and t.holds == {} and t.agents == []
    for tool in FOUR:
        assert _row(out, tool)["skip_reason"].startswith("NOT MEASURED") and "torn down" in _row(out, tool)["skip_reason"]


def test_a_registry_with_the_hold_off_is_not_measured_and_gets_no_write():
    t = _Target(mode="off")
    out = _run(t)
    assert t.writes == [] and all(_row(out, tool)["skip_reason"] for tool in FOUR)


def test_a_passkey_the_registry_will_not_enrol_leaves_every_row_not_measured_and_the_flag_taken_back():
    t = _Target(lie="no_passkey")
    out = _run(t)
    assert all("passkey was not enrolled" in _row(out, tool)["skip_reason"] for tool in FOUR)
    assert t.holds == {} and t.admins == set()


def test_no_waiting_slash_leaves_only_escalate_not_measured():
    t = _Target(lie="no_slash")
    out = _run(t)
    assert "waited for a person" in _row(out, H.ESCALATE)["skip_reason"]
    for tool in (H.PLACE, H.RENEW, H.RELEASE):
        assert _row(out, tool)["healthy"] is True, _row(out, tool)
    _clean(t)


@pytest.mark.parametrize("lie,tool,words", [
    ("place_agent", H.PLACE, "not the hold just placed"),
    ("not_held", H.PLACE, "read back"),
    ("renew_no_longer", H.RENEW, "it ended"),
    ("escalation_lost", H.ESCALATE, "no escalation"),
    ("stays_held", H.RELEASE, "still held"),
])
def test_one_wrong_answer_turns_the_tools_row_red(lie, tool, words):
    t = _Target(lie=lie)
    out = _run(t)
    row = _row(out, tool)
    assert row["healthy"] is False and "BUG-FIND" in row["fail_reason"] and words in row["fail_reason"], row
    assert t.admins == set() and t.pending == {}


def test_an_act_taken_without_asking_a_person_fails_every_row_and_the_hold_is_still_released():
    t = _Target(lie="asks_nobody")
    out = _run(t)
    for tool in FOUR:
        assert _row(out, tool)["healthy"] is False and "without asking a person" in _row(out, tool)["fail_reason"], tool
    _clean(t)


def test_a_refusal_with_no_challenge_fails_the_row_rather_than_leaving_it_unmeasured():
    t = _Target(lie="flat_refusal")
    out = _run(t)
    row = _row(out, H.PLACE)
    assert row["healthy"] is False and "no challenge to approve (HTTP 500" in row["fail_reason"], row
    assert all("no hold was placed" in _row(out, tool)["skip_reason"] for tool in (H.RENEW, H.ESCALATE, H.RELEASE))
    assert t.holds == {} and t.admins == set()


@pytest.mark.parametrize("answer,want", [
    ({"status": "pending_approval", "action_type": "slash_liquid", "action_id": "a", "amount": 2}, ("a", "2")),
    ({"status": "pending_approval", "action_type": "slash_stake", "action_id": "a", "amount": 0}, None),
    ({"status": "pending_approval", "action_type": "suspend", "action_id": "a", "amount": 2}, None),
    ({"status": "executed", "action_type": "slash_liquid", "action_id": "a", "amount": 2}, None),
])
def test_only_a_waiting_slash_with_an_amount_is_taken(answer, want):
    assert H.waiting_slash(answer) == want


def test_the_runner_keeps_the_effect_rows():
    assert effect_name(H.PLACE).startswith(F._SYNTHETIC_ROW_PREFIXES)
