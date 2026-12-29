"""90-MW: the rows that judged a write by its answer alone now read its effect back (earned_ad_developers, earned_ad_agents,
earned_ad_devtools, earned_ad_platform, earned_agent_public).

Each read-back runs against a target that stores what the write said, and against targets that answer exactly as well and
store something else: green on the first, red (a BUG-FIND on the tool's row) on each of the others.
"""
import asyncio
import json
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.contracts import earned_ad_agents as agents
from agentvault_registry.api_tests.contracts import earned_ad_developers as devs
from agentvault_registry.api_tests.contracts import earned_ad_devtools as devtools
from agentvault_registry.api_tests.contracts import earned_ad_platform as platform
from agentvault_registry.api_tests.contracts import earned_agent_public as public
from agentvault_registry.api_tests.contracts import mcp_lifecycles as L

ROW = lambda tool: "admin_effect: " + tool.removeprefix("theprotocol_")


def red(outcomes, tool):
    """Whether a row of `tool` carries a BUG-FIND (an effect row or the tool's own)."""
    return any(str(r.get("fail_reason") or "").startswith("BUG-FIND") and tool.removeprefix("theprotocol_") in str(r.get("fail_reason"))
               for r in outcomes.values())


def green(outcomes, tool):
    rows = [r for k, r in outcomes.items() if k in (tool, ROW(tool))]
    return rows and all(r.get("healthy") for r in rows)


async def answer(value):
    return True, value, "200"


# ── the forced password reset and the provisioning ────────────────────────────────────────────────────────────────


class Developer:
    """One developer row: its reset token, the hours it is good for, its months, the days its unlock reaches; and how the
    reset and the logins behave. `lie` names what this target gets wrong."""

    def __init__(self, lie=""):
        self.lie, self.token, self.hours, self.months, self.days = lie, None, None, 0, None
        self.password, self.logins = "old-pass", []

    async def db(self, sql, params, write=False):
        return {devs._RESET_SQL: self.token, devs._RESET_HOURS_SQL: self.hours, devs._MONTHS_SQL: self.months,
                devs._UNLOCKED_DAYS_SQL: self.days}[sql], None

    async def admin(self, tool, args, jwt=None, timeout=30):
        name = tool.removeprefix("theprotocol_")
        if name == "forceDeveloperPasswordReset":
            if self.lie != "no_token":
                self.token, self.hours = "t0k3n", 2.0 if self.lie == "token_for_two_hours" else 24.0
            return await answer({"status": "reset_token_issued"})
        if name == "giftProvisioning":
            if self.lie != "gift_moves_nothing":
                self.months += 1
                self.days = 3.0 if self.lie == "unlock_three_days" else 30.0
            return await answer({"developer_id": 5})
        if name == "reconcileFiatProvisioning":
            added = 2 if self.lie == "reconcile_adds_unbought" else 0
            self.months += added
            total = self.months + (1 if self.lie == "reconcile_says_another_total" else 0)
            return await answer({"developer_id": 5, "months_added": added, "months_total": total})
        raise AssertionError(tool)

    async def rpc(self, tool, args, jwt=None, timeout=30):
        assert tool == "theprotocol_authResetPassword"
        if self.lie == "token_sets_nothing" or args["token"] != self.token:
            return True, {"error": "returned HTTP 400: This reset link is no longer valid"}, "400"
        self.password = args["new_password"]         # old_password_stays: the new one works, and the old one still does
        self.token = None
        return True, {"message": "Password has been reset"}, "200"

    async def login(self, email, password):
        self.logins.append(password)
        ok = password == self.password or (self.lie == "old_password_stays" and password == "old-pass")
        return (200, {"access_token": "fresh"}) if ok else (401, {})


class Relogin:
    def __init__(self, target):
        self.target = target

    async def relogin(self, dev):
        code, tok = await self.target.login(dev["email"], dev["password"])
        if code == 200:                             # as earned_fixtures.Throwaways.relogin: the token goes into dev
            dev["access_token"] = tok["access_token"]
        return tok.get("access_token") if code == 200 else None


def developer_run(lie=""):
    target = Developer(lie)
    outcomes = {}
    bag = SimpleNamespace(developer_jwt="admin", rpc_admin=target.admin, target_db=target.db, dev_login=target.login)
    dev = {"email": "t@throwaway-pl.example.com", "password": "old-pass", "access_token": "dev"}

    async def go():
        await devs._forced_reset(target.rpc, lambda b: b, bag, outcomes, Relogin(target), dev, 5)
        await devs._provisioning(bag, lambda b: b, outcomes, 5)
    asyncio.run(go())
    return outcomes, target, dev


RESET, GIFT, RECONCILE = ("theprotocol_forceDeveloperPasswordReset", "theprotocol_giftProvisioning",
                          "theprotocol_reconcileFiatProvisioning")


def test_the_reset_and_the_provisioning_pass_where_the_row_stores_what_was_said():
    outcomes, target, dev = developer_run()
    assert {t: outcomes[ROW(t)].get("fail_reason") for t in (RESET, GIFT, RECONCILE) if not outcomes[ROW(t)]["healthy"]} == {}
    assert dev["password"] == target.password != "old-pass" and dev["access_token"] == "fresh"
    assert target.logins[-3:] == [target.password, "old-pass", target.password]   # new, old refused, the relogin


@pytest.mark.parametrize("lie, tool", [("no_token", RESET), ("token_for_two_hours", RESET), ("token_sets_nothing", RESET),
                                       ("old_password_stays", RESET), ("gift_moves_nothing", GIFT),
                                       ("unlock_three_days", GIFT), ("reconcile_adds_unbought", RECONCILE),
                                       ("reconcile_says_another_total", RECONCILE)])
def test_each_lie_of_the_developer_row_is_red_on_its_own_tool(lie, tool):
    outcomes, _target, _dev = developer_run(lie)
    assert str(outcomes[ROW(tool)]["fail_reason"]).startswith("BUG-FIND"), outcomes[ROW(tool)]
    assert [t for t in (RESET, GIFT, RECONCILE) if t != tool and not outcomes[ROW(t)]["healthy"]] == []


def test_the_reset_token_is_in_no_row():
    for lie in ("", "token_for_two_hours", "token_sets_nothing", "old_password_stays"):
        outcomes, _t, _d = developer_run(lie)
        assert "t0k3n" not in repr(outcomes)


# ── the card's last pull ───────────────────────────────────────────────────────────────────────────────────────


def drift_run(outcome, moves):
    pulls = iter(["2026-12-27T10:00:00", "2026-12-27T19:00:00" if moves else "2026-12-27T10:00:00"])

    async def admin(tool, args, jwt=None, timeout=30):
        if tool == "theprotocol_getAgentCardDriftDetail":
            return await answer({"agent_did": "did:a", "last_pulled_at": next(pulls)})
        assert tool == "theprotocol_refreshAgentCardDrift"
        return await answer({"agent_did": "did:a", "outcome": {"status": outcome}})
    outcomes = {}
    asyncio.run(agents._card_drift(SimpleNamespace(developer_jwt="admin", rpc_admin=admin), lambda b: b, outcomes, "did:a"))
    return outcomes[ROW("theprotocol_refreshAgentCardDrift")]


@pytest.mark.parametrize("outcome, moves, ok", [("skipped", False, True), ("ok", True, True), ("skipped", True, False),
                                                ("ok", False, False), ("timeout", True, False)])
def test_a_pull_moves_the_last_pull_and_nothing_else_does(outcome, moves, ok):
    row = drift_run(outcome, moves)
    assert row["healthy"] is ok, row
    assert ok or str(row["fail_reason"]).startswith("BUG-FIND")


# ── the achievement in the developer's own list ─────────────────────────────────────────────────────────────────


def achievement_run(listed):
    async def rpc(tool, args, jwt=None, timeout=30):
        name = tool.removeprefix("theprotocol_")
        if name == "getAchievementCatalog":
            return await answer({"achievements": [{"type": "first_call", "payout_avt": 0}]})
        if name == "recordAchievement":
            rpc.n += 1
            return await answer({"status": "awarded", "achievement": {"type": "first_call", "payout_avt": 0}} if rpc.n == 1
                                else {"status": "already_earned"})
        assert name == "getMyAchievements"
        return await answer({"achievements": listed})
    rpc.n = 0
    outcomes = {}
    asyncio.run(devtools._achievement(rpc, lambda b: b, outcomes, "dev"))
    return outcomes


@pytest.mark.parametrize("listed, ok", [([{"type": "first_call", "payout_avt": 0}], True), ([], False),
                                        ([{"type": "first_call", "payout_avt": 0}] * 2, False),
                                        ([{"type": "first_call", "payout_avt": 5}], False)])
def test_the_achievement_is_listed_once_and_unpaid(listed, ok):
    outcomes = achievement_run(listed)
    tool = "theprotocol_recordAchievement"
    assert (green(outcomes, tool) and not red(outcomes, tool)) is ok, outcomes


# ── the dismissed report ──────────────────────────────────────────────────────────────────────────────────────


def _recorded(details, n=1):
    return json.dumps({"n": n, "details": json.dumps(details)}), None


HONEST_RECORD = {"bundle_id": "b-9", "resolution": "dismissed", "note": "its note"}


def dismissed_run(resolution, still_open, record=lambda k: _recorded(HONEST_RECORD), again=(True, "200"), reads=None):
    """90-KL: `record(k)` answers the k-th read of the administrators' record; `again` the second dismiss."""
    reads = [] if reads is None else reads

    async def db(sql, params, write=False):
        if sql == platform._RESOLVED_SQL:
            assert params == {"i": 9}
            return resolution, None
        assert sql == L._ADMIN_RECORD_SQL and params == {"a": "admin.bundle.report_dismissed", "t": "bundle_report", "i": "9"}
        reads.append(params)
        return record(len(reads))

    async def admin(tool, args, jwt=None, timeout=30):
        if tool == "theprotocol_dismissBundleReport":
            assert args == {"report_id": 9, "resolution": "dismissed", "note": "its note"}
            return again[0], {"ok": True, "already_resolved": True} if again[0] else {"_text": "down"}, again[1]
        assert tool == "theprotocol_listAdminBundlesReports"
        return await answer({"reports": [{"id": 9}] if still_open else [{"id": 8}]})
    outcomes = {ROW("theprotocol_dismissBundleReport"): {"healthy": True, "fail_reason": None, "skip_reason": None}}
    asyncio.run(platform._dismissed(SimpleNamespace(developer_jwt="admin", rpc_admin=admin, target_db=db), lambda b: b,
                                    outcomes, 9, "b-9", "its note"))
    return outcomes[ROW("theprotocol_dismissBundleReport")]


@pytest.mark.parametrize("resolution, still_open, ok", [("dismissed", False, True), (None, False, False),
                                                        ("upheld", False, False), ("dismissed", True, False)])
def test_a_dismissed_report_is_resolved_and_out_of_the_queue(resolution, still_open, ok):
    row = dismissed_run(resolution, still_open)
    assert row["healthy"] is ok, row


def test_a_dismissal_leaves_one_row_in_the_administrators_record_and_a_second_press_none():
    reads = []
    row = dismissed_run("dismissed", False, reads=reads)
    assert row["healthy"] is True and not row.get("read_back") and len(reads) == 2, (row, reads)


@pytest.mark.parametrize("record, said", [
    (lambda k: _recorded({}, n=0), "holds 0 rows of admin.bundle.report_dismissed on its bundle_report, not one"),
    (lambda k: _recorded(HONEST_RECORD, n=k), "after a second dismissBundleReport that changed nothing, not one"),
    (lambda k: _recorded({**HONEST_RECORD, "note": None}), "does not hold what was asked in note"),
    (lambda k: _recorded({**HONEST_RECORD, "bundle_id": "b-8"}), "does not hold what was asked in bundle_id"),
    (lambda k: _recorded({**HONEST_RECORD, "resolution": "upheld"}), "does not hold what was asked in resolution"),
], ids=["no row", "a second row for nothing", "no note", "another bundle", "another resolution"])
def test_each_way_the_record_is_wrong_turns_the_dismissal_red(record, said):
    row = dismissed_run("dismissed", False, record=record)
    assert row["healthy"] is False and said in str(row["fail_reason"]), row


def test_a_record_that_cannot_be_read_or_a_second_press_refused_is_said_and_judges_nothing():
    row = dismissed_run("dismissed", False, record=lambda k: (None, "no database"))
    assert row["healthy"] is True and "record was not read: no database" in row["read_back"], row
    row = dismissed_run("dismissed", False, again=(False, "503"))
    assert row["healthy"] is True and "answered HTTP 503" in row["read_back"], row


# ── a reset by mail ───────────────────────────────────────────────────────────────────────────────────────────


class Mail:
    def __init__(self, lie=""):
        self.lie, self.token, self.password = lie, None, "before"

    async def rpc(self, tool, args, jwt=None, timeout=30):
        name = tool.removeprefix("theprotocol_")
        if name == "authForgotPassword":
            self.token = "m41l"
            return await answer({"message": "sent"})
        assert name == "authResetPassword"
        if args["token"] != self.token or self.token is None:
            return True, {"error": "returned HTTP 400: This reset link is no longer valid"}, "400"
        self.password = args["new_password"]
        if self.lie != "token_kept":
            self.token = None
        return await answer({"message": "Password has been reset"})

    async def db(self, sql, params, write=False):
        if "IS NULL" in sql:
            return self.token is None, None
        return self.token, None

    async def login(self, email, password):
        ok = password == self.password or (self.lie == "old_password_stays" and password == "before")
        return (200, {}) if ok else (401, {})


@pytest.mark.parametrize("lie, ok", [("", True), ("token_kept", False), ("old_password_stays", False)])
def test_a_reset_by_mail_spends_its_token_and_ends_the_old_password(lie, ok):
    target = Mail(lie)
    outcomes = {}
    bag = SimpleNamespace(developer_jwt="admin", target_db=target.db)
    final = asyncio.run(public._reset_by_mail(target.rpc, lambda b: b, bag, outcomes, "t@x.example.com", 5, "before",
                                              target.login))
    row = outcomes["theprotocol_authResetPassword"]
    assert row["healthy"] is ok, row
    assert "m41l" not in repr(outcomes)
    assert not ok or final == target.password      # a kept token lets the reuse probe set yet another password
