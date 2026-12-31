"""89-MT3: the writes of the run's own account and agents, each read back (api_tests/contracts/earned_ad_writes_own.py).

Each runs against a target that does what it says, and against one that answers exactly as well and changes nothing:
every row must pass on the first and turn red on the second.
"""
import ast
import asyncio
import inspect
import re
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.contracts import earned_agent_public as public
from agentvault_registry.api_tests.contracts import earned_ad_writes_own as own

DEV = 41
ROW = lambda tool: "admin_effect: " + tool.removeprefix("theprotocol_")
# 90-MV: what each signal door answers the receiver, as written (the TEG's endpoints_token; routers/reputation_signal)
DOOR_WORDS = {"applyReputationSignal": "Only the sender can apply reputation signal",
              "tegReputationSignal": "Only the transaction sender can submit signals"}


class Target:
    """The registry's state and the tools over it. honest=False: every write measured answers well and does nothing."""

    def __init__(self, honest=True, lie=""):
        self.honest, self.lie = honest, lie
        self.prefs, self.toolsets, self.members, self.schedules, self.calls = None, {}, {}, {}, []
        self.removed_bundles, self.bundle_listed, self.downloads, self.bundle_names = [], True, 0, []
        self.agents = {"did:a": DEV, "did:b": DEV}
        self.money = {"did:a": [0.0, 0.0], "did:b": [0.0, 0.0]}       # liquid, staked
        self.score = {"did:b": 50.0}
        self.stakes, self.disputes, self.reservations, self.tokens = {}, {}, {}, {}
        self.active = False

    def agent_of(self, jwt):
        return "did:" + jwt[-1]

    async def rpc(self, tool, args, jwt=None, timeout=30):
        name = tool.removeprefix("theprotocol_")
        self.calls.append(name)
        answer = getattr(self, name)(args)
        if "error" in answer:              # 90-MZ: a route's refusal, as the rig files it
            return False, answer, answer["error"][5:8] if answer["error"].startswith("HTTP ") else "403"
        return True, answer, "200"

    async def admin(self, tool, args, jwt=None, timeout=30):
        if args["endpoint"].endswith("/fund-agent"):
            self.money[args["body"]["target_agent_did"]][0] += float(args["body"]["amount"])
        return True, {"status_code": 200, "response": {}}, "200"

    async def db(self, sql, params, write=False):
        if "notification_prefs" in sql:
            return self.prefs, None
        if "team_members" in sql:            # a removed member keeps an inactive row
            row = self.members.get(params["d"])
            return int(row is not None and (row or "is_active" not in sql)), None
        if "last_active_at" in sql:
            return int(self.active), None
        if "a2a_payment" in sql:
            return self.reservations.get(params["id"]), None
        raise AssertionError(sql)

    # account
    def updateNotificationPrefs(self, args):
        if self.honest:
            self.prefs = args["rows"][0]["enabled"]
        return {"applied": 1, "deleted": 0}

    def invokeTool(self, args):
        return self.updateNotificationPrefs(args["arguments"])

    def enableToolset(self, args):
        self.toolsets["guild"] = True if self.honest else self.toolsets.get("guild", False)
        return {"enabled_toolsets": ["guild"]}

    def disableToolset(self, args):
        self.toolsets["guild"] = False if self.honest else True
        return {"enabled_toolsets": []}

    def listToolsets(self, args):
        return {"toolsets": [{"name": "guild", "enabled": self.toolsets.get("guild", False)}]}

    def createOrganization(self, args):
        return {"id": "org1"}

    def createOrganizationTeam(self, args):
        return {"id": "team1"}

    def addTeamMember(self, args):
        self.members[args["developer_id"]] = True
        return {"member_id": "m1"}

    def removeTeamMember(self, args):
        if self.honest:
            self.members[args["developer_id"]] = False
        return {"message": "removed"}

    def deleteOrganizationTeam(self, args):
        return {}

    def deleteOrganization(self, args):
        return {}

    # agent
    def agentHeartbeat(self, args):
        self.active = self.honest
        return {"status": "ok", "did": "did:a"}

    def getCircuits(self, args):
        return {"circuits": [{"circuit_id": "old/v1.0.0", "status": "retired"},
                             {"circuit_id": "x/v2.0.0", "status": "active"}]}

    def createAttestationSchedule(self, args):
        if self.honest:
            self.schedules[7] = {"id": 7, "enabled": True, "interval_hours": args["interval_hours"]}
        else:
            self.schedules.setdefault(7, None)
        return {"id": 7}

    def listMyAttestationSchedules(self, args):
        return {"items": [s for s in self.schedules.values() if s]}

    def disableMyAttestationSchedule(self, args):
        if self.honest:
            self.schedules[args["schedule_id"]]["enabled"] = False
        else:
            self.schedules[7] = {"id": 7, "enabled": True, "interval_hours": 24}
        return {"status": "disabled"}

    def exportAgentDev(self, args):
        return {"export_version": "1", "agent": {"name": "a"}}

    def importAgent(self, args):
        assert args["options"] == {"conflict_resolution": "rename"} and "agent" in args["agent_config"]
        if self.honest:
            self.agents["did:imported"] = DEV
        return {"success": True, "agent_did": "did:imported"}

    def createBundle(self, args):
        return {"id": "row1", "bundle_id": "bdl_public"}

    def _named(self, args):
        """90-SM C4: a door takes either name; lie="row_only" is the door before it, which took the row's id alone."""
        self.bundle_names.append(args["bundle_id"])
        return args["bundle_id"] == "row1" or (args["bundle_id"] == "bdl_public" and self.lie != "row_only")

    def restoreBundle(self, args):
        if not self._named(args):
            return {"error": "HTTP 404: Bundle not found"}
        if self.honest:
            self.agents["did:restored"] = DEV
        return {"success": True, "produced_agents": [{"agent_did": "did:restored"}]}

    def downloadBundle(self, args):
        if not self._named(args):
            return {"error": "HTTP 404: Bundle not found or not accessible"}
        if self.honest:
            self.downloads += 1
        return {"status": "ok", "content_type": "application/zip", "size_bytes": 10, "sha256": "ab"}

    def deleteBundle(self, args):
        self.removed_bundles.append(args["bundle_id"])
        if not self._named(args):
            return {"error": "HTTP 404: Bundle not found or not yours"}
        if self.honest or args["bundle_id"] == "row1":     # the run's own clean-up by the row always takes
            self.bundle_listed = False
        return {}

    def getMyAgentBundles(self, args):
        return {"bundles": [{"id": "row1", "download_count": self.downloads}] if self.bundle_listed else [], "total": 1}

    def getAgentByDID(self, args):
        did = args["did"]
        return {"did": did, "creator_developer_id": self.agents[did]} if did in self.agents else {"detail": "Not found"}

    # money
    def getMyBalance(self, args):
        liquid, staked = self.money[self.agent_of(args["agent_jwt"])]
        return {"liquid_balance": str(liquid), "staked_balance": str(staked)}

    def smartSend(self, args):
        if self.honest:
            self.money["did:a"][0] -= 1
            self.money[args["receiver_did"]][0] += 1
        return {"ok": True, "status": "completed"}

    def transferUnits(self, args):
        self.money["did:a"][0] -= 1
        self.money[args["recipient_did"]][0] += 1
        return {"transaction_id": "t-" + args["idempotency_key"]}

    def getAgentReputation(self, args):
        return {"reputation_score": self.score[args["agent_id"]]}

    def _not_the_sender(self, args, tool):
        """90-MZ: the receiver signalling the transfer it received; None where the sender asks or the lie lets it through.
        90-MV: each door says it in its own words (DOOR_WORDS); swapped or none, the refusal says nothing of who asked."""
        if self.agent_of(args["agent_jwt"]) == "did:a" or self.lie == "signal_by_receiver":
            return None
        if self.lie == "signal_refused_but_counted":
            self.score["did:b"] += 1
        if self.lie == "signal_refused_for_state":
            return {"error": "HTTP 409: You have already signaled this transaction"}
        if self.lie == "signal_words_swapped":
            return {"error": "HTTP 403: " + next(w for t, w in DOOR_WORDS.items() if t != tool)}
        if self.lie == "signal_without_words":
            return {"error": "HTTP 403: Forbidden"}
        return {"error": "HTTP 403: " + DOOR_WORDS[tool]}

    def applyReputationSignal(self, args):
        refused = self._not_the_sender(args, "applyReputationSignal")
        if refused:
            return refused
        if self.honest:
            self.score["did:b"] += 1
        return {"new_receiver_reputation": self.score["did:b"] + (0 if self.honest else 1)}

    def tegReputationSignal(self, args):
        refused = self._not_the_sender(args, "tegReputationSignal")
        if refused:
            return refused
        if self.honest:
            self.score["did:b"] += 1
        return {"success": True, "affected_agent": "did:b"}

    def authorizePayment(self, args):
        self.reservations["tok1"] = "authorized"
        return {"token_id": "tok1", "token": "apt_x"}

    def releasePaymentById(self, args):
        if self.agent_of(args["agent_jwt"]) != "did:a":         # the payer is the run's first agent
            if self.lie == "release_refused_but_released":
                self.reservations[args["token_id"]] = "released"
            if self.lie != "release_by_payee":
                if self.lie == "release_refused_for_state":
                    return {"error": "HTTP 409: Cannot release token in status: authorized"}
                return {"error": "HTTP 403: Only the caller can release a token"}
        if self.honest:
            self.reservations[args["token_id"]] = "released"
        return {"token_id": "tok1", "status": "released"}

    def logTegDispute(self, args):
        self.disputes["d1"] = "OPEN"
        return {"dispute_log_id": "d1"}

    def withdrawTegDispute(self, args):
        if self.honest:
            self.disputes[args["dispute_log_id"]] = "WITHDRAWN"
        return {"status": "WITHDRAWN"}

    def getTegDisputeDetail(self, args):
        return {"status": self.disputes[args["dispute_log_id"]]}

    def _stake(self, amount, sid):
        liquid, staked = self.money["did:a"]
        self.money["did:a"] = [liquid - amount, staked + amount]
        self.stakes[sid] = amount
        return {"stake_id": sid}

    def _unstake(self, sid):
        if self.honest:
            amount = self.stakes.pop(sid)
            liquid, staked = self.money["did:a"]
            self.money["did:a"] = [liquid + amount, staked - amount]
        return {"stake_id": sid}

    def tegLockDirect(self, args):
        return self._stake(float(args["amount"]), "teg1") if self.honest else {"stake_id": "teg1"}

    def lockUnits(self, args):
        return self._stake(float(args["amount"]), "reg1")

    def tegUnlockDirect(self, args):
        return self._unstake(args["stake_id"])

    def unlockUnits(self, args):
        return self._unstake(args["stake_id"])

    def tegSystemTransfer(self, args):
        if self.honest:
            self.money["did:a"][0] -= float(args["amount"])
        return {"transaction_id": "s1"}

    def getAgentToken(self, args):
        self.tokens["second"] = True
        return {"access_token": "second"}

    def oauthIntrospect(self, args):
        return {"active": self.tokens[args["token"]]}

    def oauthRevoke(self, args):
        if self.honest:
            self.tokens[args["token"]] = False
        return {"revoked": True}


class Own:
    adopted = []

    def __init__(self, *a):
        pass

    async def developer(self, role):
        return {"developer_id": DEV, "access_token": "dev"}

    async def agent(self, dev, label):
        return {"did": "did:" + label, "agent_jwt": "jwt-" + label, "client_id": "c", "client_secret": "s"}

    def adopt(self, did, jwt):
        Own.adopted.append(did)

    async def close(self):
        pass


def run(lifecycle, target, monkeypatch):
    monkeypatch.setattr(own, "Throwaways", Own)
    Own.adopted = []
    outcomes = {}
    bag = SimpleNamespace(developer_jwt="admin", rpc_admin=target.admin, target_db=target.db)
    asyncio.run(lifecycle(target.rpc, lambda body: body, bag, outcomes))
    return outcomes


GROUPS = {"account": (own.lifecycle_writes_account, own.ACCOUNT_TOOLS),
          "agent": (own.lifecycle_writes_agent, own.AGENT_TOOLS),
          "money": (own.lifecycle_writes_money, own.MONEY_TOOLS)}


@pytest.mark.parametrize("group", sorted(GROUPS))
def test_every_write_passes_where_the_second_call_shows_it(group, monkeypatch):
    lifecycle, tools = GROUPS[group]
    got = run(lifecycle, Target(), monkeypatch)
    bad = {t: got.get(ROW(t), {}).get("fail_reason") or got.get(ROW(t), {}).get("skip_reason")
           for t in tools if not got.get(ROW(t), {}).get("healthy")}
    assert bad == {}


@pytest.mark.parametrize("group", sorted(GROUPS))
def test_every_write_that_answers_well_and_changes_nothing_is_red(group, monkeypatch):
    lifecycle, tools = GROUPS[group]
    target = Target(honest=False)
    target.prefs = None
    got = run(lifecycle, target, monkeypatch)
    # enabling: the group stays off; a lock that moved nothing leaves no stake for the unlock to show
    green = [t for t in tools if got.get(ROW(t), {}).get("healthy")]
    assert green == [], green
    failed = [t for t in tools if str(got.get(ROW(t), {}).get("fail_reason")).startswith("BUG-FIND")]
    assert len(failed) >= len(tools) - 1, {t: got.get(ROW(t), {}).get("skip_reason") for t in set(tools) - set(failed)}


@pytest.mark.parametrize("lie, says", [("release_by_payee", "the payee released the payer's reservation"),
                                       ("release_refused_but_released", "refused release left the reservation 'released'"),
                                       ("release_refused_for_state", "refused, but not for who asked (HTTP 409: ")])
def test_the_payees_release_is_refused_and_read_right_after(lie, says, monkeypatch):
    """90-MZ: the payee releasing the payer's reservation, let through or refused and done all the same, turns the row red."""
    got = run(own.lifecycle_writes_money, Target(lie=lie), monkeypatch)
    row = got[ROW(own.RELEASE)]
    assert not row.get("healthy") and says in str(row.get("fail_reason")), row
    assert [t for t in own.MONEY_TOOLS if not got[ROW(t)].get("healthy")] == [own.RELEASE]


@pytest.mark.parametrize("lie, says", [("signal_by_receiver", "the receiver signalled the transfer it received"),
                                       ("signal_refused_but_counted", "refused signal moved its own reputation"),
                                       ("signal_refused_for_state", "refused, but not for who asked (HTTP 409: "),
                                       ("signal_words_swapped", "refused, but not for who asked (HTTP 403: "),
                                       ("signal_without_words", "refused, but not for who asked (HTTP 403: ")])
def test_the_receivers_own_signal_is_refused_and_its_reputation_read_right_after(lie, says, monkeypatch):
    """90-MZ: on both signal tools the receiver asks first; let through, counted though refused, or refused for another reason
    turns each row red."""
    got = run(own.lifecycle_writes_money, Target(lie=lie), monkeypatch)
    for tool in (own.SIGNAL, own.TEG_SIGNAL):
        row = got[ROW(tool)]
        assert not row.get("healthy") and says in str(row.get("fail_reason")), row
    assert [t for t in own.MONEY_TOOLS if not got[ROW(t)].get("healthy")] == [own.SIGNAL, own.TEG_SIGNAL]


def test_90mv_each_signal_tool_is_held_to_its_own_doors_words(monkeypatch):
    """90-MV: tegReputationSignal's door answers "Only the transaction sender can submit signals", applyReputationSignal's
    "Only the sender can apply reputation signal". One sentence for both turned the honest tegReputationSignal row red."""
    assert own.ONLY_THE_SENDER == {own.SIGNAL: DOOR_WORDS["applyReputationSignal"],
                                   own.TEG_SIGNAL: DOOR_WORDS["tegReputationSignal"]}
    target = Target()
    got = run(own.lifecycle_writes_money, target, monkeypatch)
    for tool in (own.SIGNAL, own.TEG_SIGNAL):
        row = got[ROW(tool)]
        assert row.get("healthy") is True and not row.get("fail_reason"), (tool, row)
    assert target.score["did:b"] == 52.0                    # the receiver refused twice, the sender's two signals counted


GRANT = "4f1c2b7e-9a3d-4e5f-8b6a-0c1d2e3f4a5b"


def _envelope(detail):
    """An administrator's refusal as adminRequest wraps it: the route's words stand past character 160 of its text."""
    return {"status_code": 403, "endpoint": f"/api/v1/admin/support/review/{GRANT}/messages", "method": "GET",
            "response": {"detail": detail}, "ok": False}


def _rule_paths():
    """The three callers of the one who-may rule, each as (held, the record's sentence or None)."""
    from agentvault_registry.api_tests.contracts import earned_ad_compared_acts as acts
    from agentvault_registry.api_tests.contracts import mcp_lifecycles as lc

    def writes_own(answer, words):
        outcomes = {}
        held = own._Run(None, None, SimpleNamespace(), outcomes).must_refuse(
            "theprotocol_t", own.REFUSED, "403", "done", "what", own.MAY_NOT, answer, words)
        return held, str((outcomes.get(ROW("theprotocol_t")) or {}).get("fail_reason") or "") or None

    def compared_acts(answer, words):
        outcomes = {}
        held = acts._refused(acts.Env(None, None, SimpleNamespace(), outcomes), "theprotocol_t", own.REFUSED, "403",
                             "done", "what", own.MAY_NOT, answer, words)
        return held, str((outcomes.get(ROW("theprotocol_t")) or {}).get("fail_reason") or "") or None

    def lifecycles(answer, words):
        why = lc._not_for_who(403, answer, own.MAY_NOT, words)
        return why is None, why
    return {"must_refuse": writes_own, "compared_acts._refused": compared_acts, "mcp_lifecycles._not_for_who": lifecycles}


@pytest.mark.parametrize("path", ["must_refuse", "compared_acts._refused", "mcp_lifecycles._not_for_who"])
def test_90mv_the_doors_words_past_character_160_are_found_and_a_refusal_without_them_is_red(path):
    """90-MV: said() cuts at 160 characters. The words are looked for in the whole answer; the row's sentence stays short."""
    import json
    judge = _rule_paths()[path]
    whole = _envelope("this review grant was revoked (by the granter)")
    assert json.dumps(whole, default=str).index("revoked") > 160
    held, why = judge(whole, "revoked")
    assert held is True and why is None, (path, why)
    held, why = judge(_envelope("Admin access required"), "revoked")
    assert held is False and "refused, but not for who asked (HTTP 403" in str(why), (path, why)
    held, why = judge({"_text": "Error: HTTP 403: " + "x" * 200 + " Only the transaction sender can submit signals"},
                      "Only the transaction sender can submit signals")
    assert held is True and why is None, (path, why)


def test_the_signers_409_is_never_held_without_the_doors_word():
    """90-MZ: NOT_THE_SIGNER (fileAcceptanceVerdict alone) holds a 409 only together with the door's own word."""
    with pytest.raises(ValueError, match="door's own word"):
        own._Run.must_refuse(None, "t", own.REFUSED, "409", "done", "what", own.NOT_THE_SIGNER)


def test_what_a_write_makes_is_adopted_to_be_cleared_away(monkeypatch):
    run(own.lifecycle_writes_agent, Target(), monkeypatch)
    assert Own.adopted == ["did:imported", "did:restored"]


def test_the_run_record_of_a_write_is_the_effect_row_alone(monkeypatch):
    """A setup call records nothing: every row of these lifecycles is one of the writes it measures."""
    for lifecycle, tools in GROUPS.values():
        got = run(lifecycle, Target(), monkeypatch)
        assert set(got) == {ROW(t) for t in tools}


def test_no_money_means_every_money_row_but_the_revocation_says_why(monkeypatch):
    target = Target()

    async def refused(tool, args, jwt=None, timeout=30):
        return True, {"status_code": 402, "response": {"detail": "no"}}, "200"

    target.admin = refused
    got = run(own.lifecycle_writes_money, target, monkeypatch)
    assert got[ROW(own.REVOKE)]["healthy"] is True
    for tool in set(own.MONEY_TOOLS) - {own.REVOKE}:
        assert "treasury" in got[ROW(tool)]["skip_reason"], tool


def test_the_dispute_read_back_by_id():
    made = {"dispute_id": 5}
    assert public._dispute_read_back(made, {"id": 5, "defendant_did": "did:p"}, "did:p") is None
    assert "nothing" in public._dispute_read_back(made, None, "did:p")
    assert public._dispute_read_back(made, {"id": 6, "defendant_did": "did:p"}, "did:p")
    assert public._dispute_read_back(made, {"id": 5, "defendant_did": "did:q"}, "did:p")


def test_the_offer_read_back_by_id():
    assert public._contract_read_back("c1", {"id": "c1", "client_did": "did:s"}, "did:s") is None
    assert "nothing" in public._contract_read_back("c1", None, "did:s")
    assert public._contract_read_back("c1", {"id": "c2", "client_did": "did:s"}, "did:s")
    assert public._contract_read_back("c1", {"id": "c1", "client_did": "did:o"}, "did:s")


def test_every_statement_binds_for_an_operators_database():
    """A cloud operator's database is reached through psql with the values written into the text (_bind_sql)."""
    from agentvault_registry.api_tests.categories.flow_mcp_lifecycle.test_flow_mcp_lifecycle import _bind_sql

    found = [n.value for n in ast.walk(ast.parse(inspect.getsource(own)))
             if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.startswith("SELECT ")]
    assert len(found) >= 4, len(found)
    for sql in found:
        names = re.findall(r"(?<![:\w\\]):(\w+)", sql)
        assert ":" not in "".join(re.findall(r"'[^']*'", _bind_sql(sql, {n: "x" for n in names}))), sql


def test_the_bundle_is_downloaded_restored_and_deleted_by_its_public_name(monkeypatch):
    """90-SM C4: the three doors are asked by the name the create answers ("bdl_..."); the delete took, so no second one."""
    target = Target()
    got = run(own.lifecycle_writes_agent, target, monkeypatch)
    assert target.removed_bundles == ["bdl_public"] and target.downloads == 1 and not target.bundle_listed
    assert all(got[ROW(t)]["healthy"] for t in (own.DOWNLOAD, own.RESTORE, own.DELETE_BUNDLE))
    names = [c for c in target.calls if c in ("downloadBundle", "restoreBundle", "deleteBundle")]
    assert names == ["downloadBundle", "restoreBundle", "deleteBundle"]
    assert target.bundle_names == ["bdl_public"] * 3, target.bundle_names


def test_doors_that_take_only_the_row_turn_the_three_rows_red_and_the_bundle_still_goes(monkeypatch):
    """90-SM C4: on the doors before the fix each of the three refuses the public name; the run clears its bundle away by the
    row all the same."""
    target = Target(lie="row_only")
    got = run(own.lifecycle_writes_agent, target, monkeypatch)
    for tool in (own.DOWNLOAD, own.RESTORE, own.DELETE_BUNDLE):
        assert not got[ROW(tool)]["healthy"] and "404" in str(got[ROW(tool)]), (tool, got[ROW(tool)])
    assert target.removed_bundles == ["bdl_public", "row1"] and not target.bundle_listed
    assert [t for t in own.AGENT_TOOLS if not got[ROW(t)].get("healthy")] == [own.RESTORE, own.DOWNLOAD, own.DELETE_BUNDLE]


def test_a_create_without_the_public_name_measures_none_of_the_three_and_clears_its_row(monkeypatch):
    target = Target()
    target.createBundle = lambda args: {"id": "row1"}
    got = run(own.lifecycle_writes_agent, target, monkeypatch)
    for tool in (own.DOWNLOAD, own.RESTORE, own.DELETE_BUNDLE):
        assert "both its names" in str(got[ROW(tool)].get("skip_reason")), got[ROW(tool)]
    assert target.removed_bundles == ["row1"]
