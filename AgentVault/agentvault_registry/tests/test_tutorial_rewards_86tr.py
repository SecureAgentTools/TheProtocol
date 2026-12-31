"""V0686 86-TR: the tutorial rewards a frame's admin can set.

The 18 rows migration 0314 seeds pay 0 and no route changed them. GET/PUT /admin/achievement-rewards read and set a tutorial
row's payout and its switch, behind `admin_treasury`; each change writes an audit row in the same commit; an amount is a decimal
that is never negative and has a bound. A payout still goes through POST /achievements/record (and claim-pending): once per
developer and achievement, through the reward funding waterfall, to an agent the developer owns. No new money path.
RED on V0684's tree: the module, the router and the service do not exist.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import importlib
import json
import types
from decimal import Decimal

import pytest
from fastapi import HTTPException
from agentvault_registry.teg_client import TEGClient, TEGClientError

R = importlib.import_module("agentvault_registry.services.achievement_rewards")
adm = importlib.import_module("agentvault_registry.routers.admin_achievement_rewards")
ach = importlib.import_module("agentvault_registry.routers.achievements")
funding = importlib.import_module("agentvault_registry.services.reward_funding")
escrow = importlib.import_module("agentvault_registry.services.escrow")
rule = importlib.import_module("agentvault_registry.services.admin_route_rule")
from agentvault_registry.main import app  # noqa: E402

ADMIN = types.SimpleNamespace(id=41)
REQ = types.SimpleNamespace(client=types.SimpleNamespace(host="203.0.113.9"), headers={"user-agent": "pytest"})
ME = 7
MINE = "did:theprotocol:sbx-alpha:mine-0001"


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _tracks():
    """The rows migration 0314 seeds: 17 tracks and the one for finishing all, each paying 0, plus a row of an older catalog."""
    import re
    src = open(__import__("os").path.join(__import__("os").path.dirname(__file__), "..", "alembic", "versions",
                                          "0314_tutorial_achievements.py"), encoding="utf-8").read()
    kinds = re.findall(r'^\s*\("(tutorial_[a-z_]+)", "([^"]+)"\),', src, re.M)
    rows = [types.SimpleNamespace(achievement_type=k, achievement_name=f"Tutorial: {n}", description=f"Finish the {n} tutorial track.",
                                  payout_avt=0.0, enabled=True) for k, n in kinds]
    rows.append(types.SimpleNamespace(achievement_type="all_tutorials_complete", achievement_name="All tutorials complete",
                                      description="Finish every tutorial track.", payout_avt=0.0, enabled=True))
    rows.append(types.SimpleNamespace(achievement_type="first_agent", achievement_name="First agent", description=None,
                                      payout_avt=5.0, enabled=True))
    return rows


class _Result:
    def __init__(self, one=None, rows=()):
        self._one, self._rows = one, list(rows)

    def scalar_one_or_none(self):
        return self._one

    def first(self):
        return self._rows[0] if self._rows else None

    def scalars(self):
        return types.SimpleNamespace(all=lambda: list(self._rows))


class _DB:
    """One database for the admin route and the achievements routes: the catalog rows, the earned achievements and the audit rows."""
    def __init__(self, fail_commit=False):
        self.rows = _tracks()
        self.earned, self.audit, self.commits, self.rollbacks = [], [], 0, 0
        self.fail_commit = fail_commit
        self._pending = []
        self.statements = []

    async def execute(self, stmt):
        sql = str(stmt)
        self.statements.append(stmt)
        params = stmt.compile().params
        if "FROM achievement_rewards" in sql:
            want = params.get("achievement_type_1")
            if want is None:
                return _Result(rows=sorted(self.rows, key=lambda r: r.achievement_type))
            return _Result(one=next((r for r in self.rows if r.achievement_type == want), None))
        if "FROM agents" in sql:
            return _Result(rows=[(ME,)] if params.get("did_1") == MINE else [])
        if "FROM developer_achievements" in sql:
            kind = params.get("achievement_type_1")
            if params.get("payout_status_1") == "pending":
                return _Result(rows=[a for a in self.earned if a.payout_status == "pending"])
            return _Result(one=next((a for a in self.earned if a.achievement_type == kind and a.developer_id == params.get("developer_id_1", ME)), None))
        raise AssertionError(f"an unexpected statement: {sql[:120]}")

    def add(self, obj):
        self._pending.append(obj)

    async def commit(self):
        if self.fail_commit:
            raise RuntimeError("the audit table is gone")
        self.commits += 1
        for o in self._pending:
            if o.__class__.__name__ == "SecurityAuditLog":
                self.audit.append(o)
            else:
                if getattr(o, "awarded_at", None) is None:
                    o.awarded_at = dt.datetime.now(dt.timezone.utc)
                self.earned.append(o)
        self._pending = []

    async def rollback(self):
        self.rollbacks += 1
        self._pending = []


def _row(db, kind):
    return next(r for r in db.rows if r.achievement_type == kind)


def _set(db, kind, body, admin=ADMIN):
    return _run(adm.set_tutorial_reward(kind, REQ, body, db, admin))


def _http_status(call):
    with pytest.raises(HTTPException) as e:
        call()
    return e.value.status_code


# --------------------------------------------------------------------------------------------- the gate


def _flags_of(route):
    return rule._flags(route.dependant, set())


@pytest.mark.parametrize("method", ["GET", "PUT"])
def test_both_routes_need_the_treasury_flag(method):
    routes = [r for r in adm.router.routes if method in r.methods]
    assert len(routes) == 1
    assert _flags_of(routes[0]) == {"treasury"}


def test_the_routes_are_served_under_the_admin_path():
    paths = sorted(r.path for r in adm.router.routes)
    assert paths == ["/admin/achievement-rewards", "/admin/achievement-rewards/{achievement_type}"]


def test_the_app_serves_them_and_the_console_rule_names_the_flag():
    by = {(m, p): f for m, p, f in rule.admin_route_rule(app)["routes"]}
    assert by[("GET", "/api/v1/admin/achievement-rewards")] == ["treasury"]
    assert by[("PUT", "/api/v1/admin/achievement-rewards/{achievement_type}")] == ["treasury"]


# --------------------------------------------------------------------------------------------- the default and the read


def test_the_seeded_rows_pay_zero_and_the_read_lists_the_tutorial_rows_only():
    db = _DB()
    out = _run(adm.list_tutorial_rewards(db, ADMIN))
    kinds = [r["achievement_type"] for r in out["rewards"]]
    assert len(kinds) == 18 and "all_tutorials_complete" in kinds and "first_agent" not in kinds
    assert all(r["payout_avt"] == 0.0 and r["enabled"] is True for r in out["rewards"])
    assert out["max_payout"] == "1000" and out["max_decimals"] == 4


def test_the_migration_still_seeds_every_row_at_zero():
    import os
    src = open(os.path.join(os.path.dirname(__file__), "..", "alembic", "versions", "0314_tutorial_achievements.py"), encoding="utf-8").read()
    assert "VALUES (:kind, :name, 0, :enabled, :description)" in src


# --------------------------------------------------------------------------------------------- the amount's bounds


@pytest.mark.parametrize("raw,want", [(0, "0"), ("0", "0"), (1, "1"), ("2.5", "2.5"), (2.5, "2.5"), ("0.0001", "0.0001"),
                                      (1000, "1000"), ("1000.0000", "1000.0000"), (" 7 ", "7"),
                                      (0.1, "0.1"), (0.0001, "0.0001"), (999.9999, "999.9999"), (0.3, "0.3"), (12.3456, "12.3456")])
def test_an_amount_inside_the_bounds_is_taken(raw, want):
    assert R.parse_amount(raw) == Decimal(want)


@pytest.mark.parametrize("raw", [-1, "-0.5", -0.0001, "1000.0001", 1001, 10 ** 9, "abc", "", None, True, False, float("nan"),
                                 float("inf"), "NaN", "Infinity", "0.00001", 0.30000000000000004, [], {}, "1e-5"])
def test_an_amount_outside_the_bounds_is_refused(raw):
    with pytest.raises(ValueError):
        R.parse_amount(raw)


@pytest.mark.parametrize("raw", ["-0", "-0.0", "-0.0000", -0.0, "0", Decimal("-0")])
def test_minus_zero_is_the_plain_zero(raw):
    got = R.parse_amount(raw)
    assert got == 0 and not got.is_signed()


def test_a_minus_zero_is_never_stored_as_minus_zero():
    import math
    db = _DB()
    out = _set(db, "tutorial_federation", {"payout_avt": "-0", "enabled": False})
    assert out["status"] == "updated"
    assert math.copysign(1.0, _row(db, "tutorial_federation").payout_avt) == 1.0


def test_a_json_float_is_taken_as_the_number_it_was_typed_as():
    db = _DB()
    out = _set(db, "tutorial_federation", {"payout_avt": 0.1})
    assert out["reward"]["payout_avt"] == 0.1 and _row(db, "tutorial_federation").payout_avt == 0.1


def test_the_row_is_read_for_update_so_two_admins_take_turns():
    db = _DB()
    _set(db, "tutorial_federation", {"payout_avt": 1})
    row_reads = [s for s in db.statements if "FROM achievement_rewards" in str(s) and "WHERE" in str(s)]
    assert row_reads and all(getattr(s, "_for_update_arg", None) is not None for s in row_reads)


def test_the_route_refuses_each_bad_amount_with_422_and_changes_nothing():
    db = _DB()
    for raw in (-1, "1000.01", "x", True, None, "0.00001"):
        assert _http_status(lambda raw=raw: _set(db, "tutorial_federation", {"payout_avt": raw})) == 422
    assert _row(db, "tutorial_federation").payout_avt == 0.0 and db.audit == [] and db.commits == 0


# --------------------------------------------------------------------------------------------- the change and its audit row


def test_a_change_updates_the_row_and_writes_one_audit_row_with_who_which_old_new():
    db = _DB()
    out = _set(db, "tutorial_federation", {"payout_avt": "2.5"})
    assert out["status"] == "updated" and out["reward"]["payout_avt"] == 2.5 and out["previous"]["payout_avt"] == 0.0
    assert _row(db, "tutorial_federation").payout_avt == 2.5
    assert db.commits == 1 and len(db.audit) == 1
    a = db.audit[0]
    d = json.loads(a.details)
    assert (a.action, a.actor_id, a.target_type, a.target_id) == ("admin.achievement_reward.set", "41", "achievement_reward", "tutorial_federation")
    assert d["old_payout_avt"] == 0.0 and d["new_payout_avt"] == 2.5 and d["achievement_type"] == "tutorial_federation"
    assert d["old_enabled"] is True and d["new_enabled"] is True


def test_the_switch_alone_changes_and_is_audited():
    db = _DB()
    out = _set(db, "all_tutorials_complete", {"enabled": False})
    assert out["status"] == "updated" and _row(db, "all_tutorials_complete").enabled is False and _row(db, "all_tutorials_complete").payout_avt == 0.0
    d = json.loads(db.audit[0].details)
    assert d["old_enabled"] is True and d["new_enabled"] is False and d["old_payout_avt"] == d["new_payout_avt"] == 0.0


def test_a_second_change_records_the_first_as_the_old_amount():
    db = _DB()
    _set(db, "tutorial_federation", {"payout_avt": 3})
    _set(db, "tutorial_federation", {"payout_avt": 1})
    assert [json.loads(a.details)["old_payout_avt"] for a in db.audit] == [0.0, 3.0]
    assert [json.loads(a.details)["new_payout_avt"] for a in db.audit] == [3.0, 1.0]


def test_a_change_that_changes_nothing_writes_nothing():
    db = _DB()
    out = _set(db, "tutorial_federation", {"payout_avt": 0, "enabled": True})
    assert out["status"] == "unchanged" and db.audit == [] and db.commits == 0


def test_the_change_is_not_made_when_its_audit_row_cannot_be_written():
    db = _DB(fail_commit=True)
    assert _http_status(lambda: _set(db, "tutorial_federation", {"payout_avt": 5})) == 503
    assert db.rollbacks == 1 and db.audit == []


@pytest.mark.parametrize("body", [{}, {"foo": 1}, {"payout_avt": 1, "foo": 2}, {"enabled": "yes"}, {"enabled": 1}])
def test_a_body_that_names_nothing_to_set_or_something_unknown_is_422(body):
    db = _DB()
    assert _http_status(lambda: _set(db, "tutorial_federation", body)) == 422
    assert db.audit == []


@pytest.mark.parametrize("kind", ["first_agent", "nope", "tutorial_not_a_track", "all_tutorials", "TUTORIAL_FEDERATION"])
def test_only_a_tutorial_row_that_exists_can_be_set(kind):
    db = _DB()
    assert _http_status(lambda: _set(db, kind, {"payout_avt": 1})) == 404
    assert db.audit == [] and _row(db, "first_agent").payout_avt == 5.0


# --------------------------------------------------------------------------------------------- the payout keeps its path


async def _nothing_moved(db, refs):
    return {}

@pytest.fixture
def paid(monkeypatch):
    calls = []

    async def _fund(db, *, target_agent_did, amount, reason, reference_id, idempotency_key):
        calls.append({"to": target_agent_did, "amount": amount, "reason": reason, "ref": reference_id, "key": idempotency_key})
        return {"status": "completed", "first_transaction_id": f"tx-{len(calls)}", "legs": [{"source": "fee_collector"}], "funded_amount": amount}
    monkeypatch.setattr(funding, "fund_reward_via_waterfall", _fund)
    monkeypatch.setattr(escrow, "rows_under", _nothing_moved)     # 90-SM C11: the ledger is asked first
    return calls


def _record(db, kind="tutorial_federation", agent=MINE):
    me = types.SimpleNamespace(id=ME)
    return _run(ach.record_achievement(ach.RecordAchievementRequest(achievement_type=kind, agent_did=agent), me, db))


def test_at_the_default_a_record_pays_nothing_and_stays_pending(paid):
    db = _DB()
    out = _record(db)
    assert out["status"] == "awarded" and out["achievement"]["payout_avt"] == 0.0 and paid == []
    assert db.earned[0].payout_status == "pending"


def test_a_record_pays_the_set_amount_once_through_the_waterfall(paid):
    db = _DB()
    _set(db, "tutorial_federation", {"payout_avt": "2.5"})
    first = _record(db)
    second = _record(db)
    assert first["status"] == "awarded" and first["achievement"]["payout_avt"] == 2.5
    assert second["status"] == "already_earned"
    assert len(paid) == 1
    # 90-SM C11: the reference is the payout's own key, so the ledger's rows can be asked for one person's payout
    assert paid[0] == {"to": MINE, "amount": "2.5", "reason": "achievement", "ref": f"achievement-{ME}-tutorial_federation",
                       "key": f"achievement-{ME}-tutorial_federation"}


def test_the_amount_sent_to_the_waterfall_is_a_plain_decimal_for_every_amount_the_route_takes(paid):
    db = _DB()
    for i, amount in enumerate(("0.0001", "0.5", "999.9999", "1000")):
        kind = f"tutorial_{['federation', 'disputes_trust', 'smart_contracts', 'organizations'][i]}"
        _set(db, kind, {"payout_avt": amount})
        _record(db, kind)
    assert [c["amount"] for c in paid] == ["0.0001", "0.5", "999.9999", "1000.0"]
    for c in paid:
        assert "e" not in c["amount"].lower()


def test_every_amount_the_route_takes_survives_the_float_column_as_the_same_plain_decimal():
    """payout_avt is a float column and the payout path sends str(float) to the funding rail: at four places and at most 1000, that
    string is the amount itself and never an exponent. Four places is the line (0.00001 would read '1e-05')."""
    amounts = [Decimal(n) / Decimal(10000) for n in list(range(1, 3000)) + list(range(9_990_000, 10_000_001, 137))]
    amounts += [Decimal(n) / Decimal(10000) for n in range(30000, 9_990_000, 9973)]
    for a in amounts:
        assert R.parse_amount(str(a)) == a
        back = str(float(a))
        assert "e" not in back.lower(), back
        assert Decimal(back) == a, (a, back)
    assert "e" in str(float(Decimal("0.00001"))).lower()    # the control: one place more and the string is an exponent


def test_a_disabled_row_records_nothing_and_pays_nothing(paid):
    db = _DB()
    _set(db, "tutorial_federation", {"payout_avt": 4, "enabled": False})
    out = _record(db)
    assert out["status"] == "disabled" and paid == [] and db.earned == []


def test_a_record_for_an_agent_that_is_not_the_developers_is_held_pending_at_any_amount(paid):
    db = _DB()
    _set(db, "tutorial_federation", {"payout_avt": 10})
    out = _record(db, agent="did:theprotocol:sbx-alpha:theirs-0001")
    assert paid == [] and "payout_held" in out and db.earned[0].payout_status == "pending"


def test_a_row_set_after_the_track_was_finished_is_claimed_once_through_the_same_waterfall(paid):
    """The consequence an admin must know: a track finished while the row paid 0 is a pending record, and raising the row makes
    that record claimable, once, to one of the developer's own agents."""
    db = _DB()
    _record(db)
    assert paid == []
    _set(db, "tutorial_federation", {"payout_avt": 3})
    me = types.SimpleNamespace(id=ME)
    claim = ach.ClaimPendingRequest(agent_did=MINE)
    out = _run(ach.claim_pending_payouts(claim, me, db))
    assert out["claimed"] == 1 and out["total_paid"] == 3.0 and len(paid) == 1
    assert paid[0]["amount"] == "3.0" and paid[0]["reason"] == "achievement"
    assert paid[0]["key"] == f"achievement-{ME}-tutorial_federation"
    again = _run(ach.claim_pending_payouts(claim, me, db))
    assert again["status"] == "no_pending" and len(paid) == 1


# --- the payout race (the independent read's finding, folded into this order) --------------------------------------------------------
# Two record calls for one track at the same time: the TEG pays the first and answers the second 409 (the key is in flight). The second
# used to be stored as a pending row, which a claim then paid under another reason once the TEG's 24 hours had run out.

def _teg_error(status=None, text="fund_reward failed for x: HTTP 409 - Request with this idempotency key is already being processed"):
    err = TEGClientError(text)
    if status is not None:
        err.teg_status_code = status
    return err


@pytest.fixture
def teg_says(monkeypatch):
    """The waterfall answers what the test queues, in order (an exception is raised, a dict is returned); every call is kept."""
    calls, queue = [], []

    async def _fund(db, *, target_agent_did, amount, reason, reference_id, idempotency_key):
        calls.append({"to": target_agent_did, "amount": amount, "reason": reason, "ref": reference_id, "key": idempotency_key})
        out = queue.pop(0) if queue else {"status": "completed", "first_transaction_id": f"tx-{len(calls)}",
                                          "legs": [{"source": "fee_collector"}], "funded_amount": amount}
        if isinstance(out, BaseException):
            raise out
        return out
    monkeypatch.setattr(funding, "fund_reward_via_waterfall", _fund)
    monkeypatch.setattr(escrow, "rows_under", _nothing_moved)     # 90-SM C11: the ledger is asked first
    return types.SimpleNamespace(calls=calls, queue=queue)


def _refused_record(db):
    with pytest.raises(HTTPException) as e:
        _record(db)
    return e.value


def test_a_409_from_the_teg_on_a_record_refuses_with_a_retry_sentence_and_stores_nothing(teg_says):
    db = _DB()
    _set(db, "tutorial_federation", {"payout_avt": 2})
    teg_says.queue.append(_teg_error(409))
    commits = db.commits
    err = _refused_record(db)
    assert err.status_code == 409
    assert "another request" in err.detail and "nothing was recorded" in err.detail and "record it again" in err.detail
    assert err.headers.get("Retry-After") == "30"
    assert db.earned == [] and db._pending == [] and db.commits == commits and len(teg_says.calls) == 1


def test_the_record_asked_again_after_a_409_pays_once_and_nothing_is_left_to_claim(teg_says):
    """The race end to end: the second request is refused and stores nothing, the first one's answer is the only record, and a claim finds
    no pending row to pay a second time."""
    db = _DB()
    _set(db, "tutorial_federation", {"payout_avt": 2})
    teg_says.queue.append(_teg_error(409))
    _refused_record(db)
    again = _record(db)
    assert again["status"] == "awarded" and again["achievement"]["payout_avt"] == 2.0
    assert [a.payout_status for a in db.earned] == ["paid"]
    out = _run(ach.claim_pending_payouts(ach.ClaimPendingRequest(agent_did=MINE), types.SimpleNamespace(id=ME), db))
    assert out["status"] == "no_pending"
    assert len(teg_says.calls) == 2 and teg_says.calls[0]["key"] == teg_says.calls[1]["key"]


@pytest.mark.parametrize("failure", [_teg_error(None, "Failed to connect to TEG Layer for fund_reward: timed out"),
                                     _teg_error(500, "HTTP 500"), _teg_error(400, "HTTP 400"), _teg_error(404, "HTTP 404"),
                                     _teg_error(429, "HTTP 429"), RuntimeError("boom")])
def test_any_other_failure_of_the_payout_is_as_before_the_record_is_kept_pending(teg_says, failure):
    """Control for the refusal: only the TEG's 409 refuses. Anything else leaves the record stored and pending, as it always did."""
    db = _DB()
    _set(db, "tutorial_federation", {"payout_avt": 2})
    teg_says.queue.append(failure)
    out = _record(db)
    assert out["status"] == "awarded" and out["achievement"]["payout_avt"] == 0.0
    assert [a.payout_status for a in db.earned] == ["pending"]


def test_a_partial_payout_is_as_before_stored_pending(teg_says):
    db = _DB()
    _set(db, "tutorial_federation", {"payout_avt": 2})
    teg_says.queue.append({"status": "exhausted", "funded_amount": "0.5", "shortfall": "1.5", "legs": [], "first_transaction_id": None})
    out = _record(db)
    assert out["status"] == "awarded" and [a.payout_status for a in db.earned] == ["pending"]


def test_a_claim_pays_under_the_reason_and_the_key_of_the_record(teg_says):
    """One reason and one key whichever path pays: the TEG hashes the reason with the request, so a claim under another reason is a
    different request for the same key (a 409 inside 24 hours, a second payment after them)."""
    db = _DB()
    _set(db, "tutorial_federation", {"payout_avt": 2})
    _set(db, "tutorial_disputes_trust", {"payout_avt": 2})
    _record(db, "tutorial_federation")
    _set(db, "tutorial_disputes_trust", {"payout_avt": 0})
    _record(db, "tutorial_disputes_trust")
    _set(db, "tutorial_disputes_trust", {"payout_avt": 2})
    _run(ach.claim_pending_payouts(ach.ClaimPendingRequest(agent_did=MINE), types.SimpleNamespace(id=ME), db))
    recorded, claimed = teg_says.calls
    assert recorded["reason"] == claimed["reason"] == "achievement" == ach.PAYOUT_REASON
    assert recorded["key"] == f"achievement-{ME}-tutorial_federation" and claimed["key"] == f"achievement-{ME}-tutorial_disputes_trust"
    assert ach.payout_key(ME, "tutorial_federation") == recorded["key"]


def test_a_claim_the_teg_answers_409_stays_pending_and_is_not_marked_paid(teg_says):
    db = _DB()
    _record(db)
    _set(db, "tutorial_federation", {"payout_avt": 3})
    teg_says.queue.append(_teg_error(409))
    out = _run(ach.claim_pending_payouts(ach.ClaimPendingRequest(agent_did=MINE), types.SimpleNamespace(id=ME), db))
    assert out["claimed"] == 0 and [a.payout_status for a in db.earned] == ["pending"]
    retry = _run(ach.claim_pending_payouts(ach.ClaimPendingRequest(agent_did=MINE), types.SimpleNamespace(id=ME), db))
    assert retry["claimed"] == 1 and [a.payout_status for a in db.earned] == ["paid"]


@pytest.mark.parametrize("status,want", [(409, True), (400, False), (404, False), (408, False), (429, False), (500, False), (None, False)])
def test_only_the_409_is_the_idempotency_refusal(status, want):
    assert ach.is_idempotency_refusal(_teg_error(status)) is want
    assert ach.is_idempotency_refusal(RuntimeError("x")) is False


class _TegAnswering(TEGClient):
    """The real client, with the HTTP answer set by the test."""
    def __init__(self, status, body):
        super().__init__("http://teg-layer:8080")
        self._answer = types.SimpleNamespace(status_code=status, text=json.dumps(body), json=lambda: body)

    @property
    def _client(self):
        async def _post(*a, **k):
            return self._answer
        return types.SimpleNamespace(post=_post)


@pytest.mark.parametrize("status", [409, 422, 500, 503])
def test_the_teg_client_carries_the_http_status_on_a_refused_payout(status):
    client = _TegAnswering(status, {"detail": "Request with this idempotency key is already being processed"})
    with pytest.raises(TEGClientError) as e:
        _run(client.fund_reward("did:x", "2", "achievement", "tutorial_federation", "achievement-7-tutorial_federation"))
    assert e.value.teg_status_code == status
    assert ach.is_idempotency_refusal(e.value) is (status == 409)


def test_the_teg_client_keeps_the_400_and_its_exhausted_body_as_before():
    body = {"status": "exhausted", "funded_amount": "0.5", "total_amount": "2", "shortfall": "1.5"}
    with pytest.raises(TEGClientError) as e:
        _run(_TegAnswering(400, body).fund_reward("did:x", "2", "achievement"))
    assert e.value.teg_status_code == 400 and e.value.teg_response == body


# --- 90-SM C11: a payout that could not be made is said to wait, and what the ledger holds is never paid again --------------------
# The ledger here keeps its rows by reference, as the real one does, and forgets nothing.

KEY = f"achievement-{ME}-tutorial_federation"


@pytest.fixture
def ledger(monkeypatch):
    """rows: {reference: [row]}. `next`: what the next sends do, in order: a Decimal/str (that much moves, "exhausted" when
    short), an exception (nothing moves), "lost" (all of it moves and the answer is lost). Default: all of it moves."""
    rows, sends, queue, stored = {}, [], [], {}
    age, lines = {"s": 3600}, []        # how old a row the ledger holds is (seconds), and the history lines written for rows

    def row(ref, amount, tx, target):
        at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=age["s"])
        return {"amount": str(amount), "transaction_id": tx, "sender": "did:theprotocol:treasury", "receiver": target,
                "attached_message": f"ref:{ref}|via:treasury", "at": at.isoformat()}

    async def _lines(target_agent_did, reason, legs, memo=""):
        lines.extend((target_agent_did, reason, leg["transaction_id"]) for leg in legs)
        return len(legs)
    monkeypatch.setattr(funding, "_emit_leg_events", _lines)

    async def _rows(db, refs):
        if stored.get("unread"):
            raise escrow_read_failed("TEG rows: no answer")
        return {r: rows[r] for r in refs if r in rows}

    async def _fund(db, *, target_agent_did, amount, reason, reference_id, idempotency_key):
        sends.append({"amount": amount, "ref": reference_id, "key": idempotency_key})
        if idempotency_key in stored:              # in flight under this key: the TEG answers 409
            raise _teg_error(409)
        stored[idempotency_key] = True
        await asyncio.sleep(0)
        what = queue.pop(0) if queue else amount
        stored.pop(idempotency_key)
        if isinstance(what, BaseException):
            raise what
        if isinstance(what, tuple):              # two legs, each booked on its own, a pause between them
            first = what[1]
            rows.setdefault(reference_id, []).append(row(reference_id, first, f"tx-{len(sends)}a", target_agent_did))
            await asyncio.sleep(0.05)
            rows[reference_id].append(row(reference_id, Decimal(amount) - Decimal(first), f"tx-{len(sends)}b", target_agent_did))
            return {"status": "completed", "funded_amount": str(amount), "first_transaction_id": f"tx-{len(sends)}a",
                    "legs": [{"source": "fee_collector"}, {"source": "treasury"}]}
        moves = amount if what == "lost" else what
        if Decimal(moves):
            rows.setdefault(reference_id, []).append(row(reference_id, moves, f"tx-{len(sends)}", target_agent_did))
        if what == "lost":
            raise _teg_error(None, "Failed to connect to TEG Layer for fund_reward: timed out")
        done = Decimal(moves) == Decimal(amount)
        return {"status": "completed" if done else "exhausted", "funded_amount": str(moves),
                "first_transaction_id": f"tx-{len(sends)}" if Decimal(moves) else None, "legs": [{"source": "treasury"}]}
    monkeypatch.setattr(funding, "fund_reward_via_waterfall", _fund)
    monkeypatch.setattr(escrow, "rows_under", _rows)
    return types.SimpleNamespace(rows=rows, sends=sends, queue=queue, stored=stored, age=age, lines=lines, row=row)


def escrow_read_failed(text):
    return importlib.import_module("agentvault_registry.services.forensic_readers").ReadFailed(text)


def _claim(db):
    return ach.claim_pending_payouts(ach.ClaimPendingRequest(agent_did=MINE), types.SimpleNamespace(id=ME), db)


def _pending(db):
    """A track recorded while its row paid nothing, then set to pay 2: a row to claim."""
    _record(db)
    _set(db, "tutorial_federation", {"payout_avt": 2})


def test_a_part_stays_pending_with_what_was_paid_and_a_later_claim_sends_only_the_rest(ledger):
    db = _DB()
    _set(db, "tutorial_federation", {"payout_avt": 2})
    ledger.queue.append("0.5")
    out = _record(db)
    assert out["achievement"]["payout_avt"] == 0.5 and [a.payout_status for a in db.earned] == ["pending"]
    out = _run(_claim(db))                                                        # a day later
    assert out["status"] == "claimed" and out["claimed"] == 1 and out["waiting"] == []
    assert ledger.sends[1] == {"amount": "1.5", "ref": KEY, "key": f"{KEY}-after-0.5"}
    assert sum(Decimal(r["amount"]) for r in ledger.rows[KEY]) == 2
    assert [(a.payout_status, a.payout_avt) for a in db.earned] == [("paid", 2.0)]


def test_a_payment_whose_answer_got_lost_is_found_and_nothing_is_sent_again(ledger):
    db = _DB()
    _pending(db)
    ledger.queue.append("lost")
    out = _run(_claim(db))
    assert out["status"] == "waiting" and out["claimed"] == 0
    assert [(w["type"], w["reason"]) for w in out["waiting"]] == [("tutorial_federation", "not_known")]
    out = _run(_claim(db))                                                        # a day later
    assert out["status"] == "claimed" and len(ledger.sends) == 1
    assert [(a.payout_status, a.payout_transaction_id) for a in db.earned] == [("paid", "tx-1")]


def test_two_claims_at_once_pay_once(ledger):
    db = _DB()
    _pending(db)

    async def _both():
        return await asyncio.gather(_claim(db), _claim(db))
    a, b = _run(_both())
    assert sorted([a["status"], b["status"]]) == ["claimed", "waiting"]
    assert sum(Decimal(r["amount"]) for r in ledger.rows[KEY]) == 2
    assert [s["key"] for s in ledger.sends] == [KEY, KEY]


@pytest.mark.parametrize("what,reason", [("0", "funds"), (_teg_error(403, "HTTP 403 - suspended"), "refused"),
                                         (_teg_error(500, "HTTP 500"), "not_known"),
                                         (_teg_error(503, "HTTP 503 - ledger_unavailable"), "ledger"),
                                         (None, "not_known")],
                         ids=["no-funds", "refused", "5xx", "ledger-gate", "rows-unread"])
def test_nothing_paid_is_never_said_to_be_claimed(ledger, what, reason):
    marker = importlib.import_module("agentvault_registry.services.ledger_unavailable").MARKER
    db = _DB()
    _pending(db)
    if what is None:
        ledger.stored["unread"] = True
    else:
        if reason == "ledger":
            what = _teg_error(503, f"HTTP 503 - {marker} the ledger cannot record")
        ledger.queue.append(what)
    out = _run(_claim(db))
    assert out["status"] == "waiting" and out["claimed"] == 0 and out["total_paid"] == 0.0
    assert [(w["reason"], w["message"]) for w in out["waiting"]] == [(reason, ach.WAITING[reason])]
    assert [(a.payout_status, a.payout_avt) for a in db.earned] == [("pending", 0.0)]
    assert len(ledger.sends) == (0 if what is None else 1), "with the rows unread nothing is sent"



def test_a_second_claim_between_two_legs_of_a_payout_sends_nothing_more(ledger):
    db = _DB()
    _pending(db)
    ledger.age["s"] = 0
    ledger.queue.append(("two", "0.5"))

    async def both():
        first = asyncio.create_task(_claim(db))
        await asyncio.sleep(0.02)
        second = await _claim(db)
        return await first, second
    one, two = _run(both())
    assert sum(Decimal(r["amount"]) for r in ledger.rows[KEY]) == 2, ledger.rows[KEY]
    assert len(ledger.sends) == 1 and one["status"] == "claimed"
    assert two["status"] == "waiting" and two["waiting"][0]["reason"] == "not_known"


@pytest.mark.parametrize("age,sends", [(30, 0), (290, 0), (320, 1)])
def test_the_rest_of_a_payout_waits_until_the_first_try_is_over(ledger, age, sends):
    db = _DB()
    _pending(db)
    ledger.age["s"] = age
    ledger.rows[KEY] = [ledger.row(KEY, "0.5", "tx-old", MINE)]
    out = _run(_claim(db))
    assert len(ledger.sends) == sends and out["status"] == ("claimed" if sends else "waiting")


@pytest.mark.parametrize("at", [None, "", "yesterday"])
def test_a_part_whose_time_cannot_be_read_is_left_alone(ledger, at):
    db = _DB()
    _pending(db)
    ledger.rows[KEY] = [dict(ledger.row(KEY, "0.5", "tx-old", MINE), at=at)]
    out = _run(_claim(db))
    assert out["waiting"][0]["reason"] == "not_known" and ledger.sends == []


def test_the_rows_the_ledger_holds_get_their_history_line(ledger):
    db = _DB()
    _pending(db)
    ledger.queue.append("lost")
    assert _run(_claim(db))["status"] == "waiting" and ledger.lines == []
    out = _run(_claim(db))
    assert out["status"] == "claimed" and len(ledger.sends) == 1
    assert ledger.lines == [(MINE, "achievement", "tx-1")]
