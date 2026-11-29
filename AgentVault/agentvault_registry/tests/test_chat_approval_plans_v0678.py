"""77-P1 (DESIGN_2026-11-25_APPROVAL_PLANS.md, part P1): approval plans, the rules (pure; the SQL and the routes on a real Postgres
are tests/test_chat_approval_plans_v0678_db.py).

One approval row with steps; one decision over the digest of the whole sequence; each step opens one act, once. Its refusals each by
name: a second use of a step (409 naming the act), a step out of order, a step after a failure, a restore step after a failure (it
opens), a step after the decider lost the right, a step after expiry (a restore step still opens within the hour), and rule 3: a plan
row offered to the single-act consume (which holds and certificate issuance use), and a single-act row offered to a step. The limits:
2 to 12 steps, 12 hours, the runner's margin; CHAT_APPROVAL_PLANS off unless set, production steps only at `production`.
Cases marked BASE fail on V0677's cut (cd7bac01b); test_control_* pass on both.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest

from agentvault_registry.services import chat_approvals as ca

NOW = dt.datetime(2026, 11, 28, 12, 0, tzinfo=dt.timezone.utc)
ASKER = "did:theprotocol:eu.test:runner"
SHA = ["%064x" % (i + 1) for i in range(12)]


def _steps_facts(kinds=("step", "step", "restore")):
    return [{"step": i, "label": f"act {i}", "artifact_sha256": SHA[i - 1], "production": False, "kind": k}
            for i, k in enumerate(kinds, 1)]


def _plan(**kw):
    facts_steps = kw.pop("facts_steps", _steps_facts())
    base = dict(id="apr_" + "a" * 32, requester_agent_did=ASKER, requester_developer_id=None, is_plan=True, status="approved",
                expires_at=NOW + dt.timedelta(hours=6), plan_ordered=True, plan_halted_at=None, plan_halted_step=None,
                plan_withdrawn_at=None, plan_resumes=None, decided_by_developer_id=7, consumed_at=None, options=None,
                production_impact=False, artifact_sha256=None, facts={"steps": facts_steps, "ordered": True}, facts_digest="d" * 64,
                decision_statement={"decision": "approved"}, title="the bracket", request_message_id="m1", conversation_id="c1",
                decided_at=NOW, decided_by_role="owner", decision_note=None, presence_method=None, chosen_option=None)
    base.update(kw)
    return NS(**base)


def _step(n, state="waiting", kind="step", **kw):
    base = dict(step=n, state=state, kind=kind, artifact_sha256=SHA[n - 1], production=False, label=f"act {n}", used_at=None,
                used_by_agent_did=None, used_act=None, used_act_sha256=None, failed_at=None, failure_note=None)
    base.update(kw)
    return NS(**base)


def _refuse(row, steps, n, **kw):
    args = dict(agent_did=ASKER, act_sha256=SHA[n - 1], now=NOW, role="owner", production=False, mode="on")
    args.update(kw)
    return ca.step_refusal(row, steps, n, **args)


# ─────────────────────────────── asking: the steps, the limits, the switch ───────────────────────────────

def test_the_switch_is_off_unless_set_and_an_unreadable_value_is_off(monkeypatch):
    # BASE: no switch
    monkeypatch.delenv("CHAT_APPROVAL_PLANS", raising=False)
    assert ca.plans_mode() == "off"
    for v, want in (("on", "on"), ("production", "production"), ("yes please", "off"), ("OFF", "off")):
        monkeypatch.setenv("CHAT_APPROVAL_PLANS", v)
        assert ca.plans_mode() == want


def test_a_plan_has_two_to_twelve_steps_each_naming_its_act():
    # BASE: no steps
    ok, why = ca.normalize_steps([{"label": " switch  on ", "artifact_sha256": "sha256:" + SHA[0]},
                                  {"label": "switch back", "artifact_sha256": SHA[1], "kind": "restore"}], mode="on")
    assert why is None and ok == [{"step": 1, "label": "switch on", "artifact_sha256": SHA[0], "production": False, "kind": "step"},
                                  {"step": 2, "label": "switch back", "artifact_sha256": SHA[1], "production": False, "kind": "restore"}]
    for raw, part in (([{"label": "x", "artifact_sha256": SHA[0]}], "2 to 12"),
                      ([{"label": "x", "artifact_sha256": SHA[0]}] * 13, "2 to 12"),
                      ([{"label": "", "artifact_sha256": SHA[0]}, {"label": "y", "artifact_sha256": SHA[1]}], "label"),
                      ([{"label": "x", "artifact_sha256": "nope"}, {"label": "y", "artifact_sha256": SHA[1]}], "sha256"),
                      ([{"label": "x", "artifact_sha256": SHA[0], "kind": "undo"}, {"label": "y", "artifact_sha256": SHA[1]}], "kind"),
                      ([{"label": "x", "artifact_sha256": SHA[0], "kind": "restore"},
                        {"label": "y", "artifact_sha256": SHA[1], "kind": "restore"}], "at least one step")):
        assert ca.normalize_steps(raw, mode="on")[0] is None and part in ca.normalize_steps(raw, mode="on")[1]


def test_a_production_step_waits_for_the_production_switch():
    # BASE: no steps
    raw = [{"label": "roll", "artifact_sha256": SHA[0], "production": True}, {"label": "read back", "artifact_sha256": SHA[1]}]
    steps, why = ca.normalize_steps(raw, mode="on")
    assert steps is None and "production plans come a release after sandbox plans" in why
    steps, why = ca.normalize_steps(raw, mode="production")
    assert why is None and steps[0]["production"] is True


def test_control_a_single_acts_facts_and_their_digest_stay_what_they_were():
    facts = ca.request_facts(approval_id="apr_1", conversation_id="c1", org_id="o1", requester_agent_did=ASKER, title="t",
                             reason=None, unlocks=None, artifact_sha256=SHA[0], artifact_label=None, production_impact=True,
                             created_at=NOW, expires_at=NOW, client_ref="ref-00000001")
    assert "steps" not in facts and "ordered" not in facts
    assert ca.digest(facts) == ca.digest({k: v for k, v in facts.items()})


def test_a_plans_facts_carry_its_steps_and_order_so_the_one_decision_signs_the_sequence():
    # BASE: request_facts takes no steps
    common = dict(approval_id="apr_1", conversation_id="c1", org_id="o1", requester_agent_did=ASKER, title="t", reason=None,
                  unlocks=None, artifact_sha256=None, artifact_label=None, production_impact=False, created_at=NOW, expires_at=NOW,
                  client_ref="ref-00000001")
    a = ca.request_facts(**common, steps=_steps_facts(), ordered=True)
    b = ca.request_facts(**common, steps=list(reversed(_steps_facts())), ordered=True)
    assert a["steps"] == _steps_facts() and a["ordered"] is True and ca.digest(a) != ca.digest(b)


# ─────────────────────────────── rule 3: a plan is never a single act, and the reverse ───────────────────────────────

def test_a_plan_row_offered_to_the_single_act_consume_is_refused():
    # BASE: the plan row passes as an approval with no artifact (refused for another reason), never by name
    # the worst case: a plan row that names an act (as if a writer set artifact_sha256); V0677 consumes it as that single act
    why = ca.consume_refusal(_plan(artifact_sha256=SHA[0]), agent_did=ASKER, act_sha256=SHA[0], now=NOW, role="owner", production=False)
    assert why[0] == 409 and "is a plan of 3 steps" in why[1]


async def test_a_plan_row_offered_to_a_hold_is_refused_and_nothing_is_consumed(monkeypatch):
    # BASE: a plan row that names this act (as if a writer set artifact_sha256) passes consume_refusal and is consumed by the hold
    from fastapi import HTTPException
    from agentvault_registry.services import pack_rules
    plan = _plan(org_id="org-h", artifact_sha256=SHA[0], consumed_by_agent_did=None, consumed_act_sha256=None)
    consumed, refused = [], []

    class _S:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def rollback(self):
            pass

        async def commit(self):
            pass

        def add(self, row):
            consumed.append("recorded")

    async def isolated():
        return _S()

    async def fetch(s, aid, fresh=False):
        return plan

    async def db_now(s):
        return NOW

    async def decider_role(s, org, dev, owner=None):
        return "owner"

    async def mark_consumed(*a, **k):
        consumed.append(k)
        return NOW

    async def record_refusal(**k):
        refused.append(k["reason"])

    monkeypatch.setattr(pack_rules, "_isolated", isolated)
    monkeypatch.setattr(pack_rules, "_record_refusal", record_refusal)

    async def record_event(s, **k):
        consumed.append(k["outcome"])
    monkeypatch.setattr(pack_rules, "record_event", record_event)
    monkeypatch.setattr(ca, "fetch", fetch)
    monkeypatch.setattr(ca, "db_now", db_now)
    monkeypatch.setattr(ca, "decider_role", decider_role)
    monkeypatch.setattr(ca, "mark_consumed", mark_consumed)
    entry = pack_rules.RuleEntry(pack="p", values={}, mode="enforce")
    with pytest.raises(HTTPException) as e:
        await pack_rules._release_or_ask(org={"id": "org-h", "name": "Org H", "owner_id": 7}, payer_did=ASKER, entry=entry,
                                         threshold=Decimal(1), sha=SHA[0], rail="teg_transfer", detail={"field": "payment_over"},
                                         who="the pack", unit=" ECU", kind="payment", amt=Decimal(5), counterparty=None, named=plan.id)
    assert e.value.status_code == 409 and "is a plan of 3 steps" in e.value.detail["message"]
    assert consumed == [] and len(refused) == 1                       # one refused row on the pack's record, nothing released


async def test_a_plan_row_offered_to_certificate_issuance_is_refused_and_nothing_is_signed(monkeypatch):
    # BASE: the same plan row passes consume_refusal, and the regulator signs a certificate under it
    from agentvault_registry.services import regulatory_certificates as rc
    plan = _plan(org_id="org-reg", presence_method="device", artifact_sha256=SHA[0])
    signed = []

    async def own_role(db):
        return NS(hash="h", jws="j"), {"binding": {}}

    async def fetch(db, aid, fresh=False):
        return plan

    async def decider_role(db, org, dev, owner=None):
        return "owner"

    monkeypatch.setenv("REGULATOR_ORGANIZATION_ID", "org-reg")
    monkeypatch.setattr(rc, "_own_role", own_role)
    monkeypatch.setattr(rc, "validate_facts", lambda f, **k: {"subject": {"trust_domain": "t"}})
    monkeypatch.setattr(rc, "facts_digest", lambda f: SHA[0])
    monkeypatch.setattr(ca, "fetch", fetch)
    monkeypatch.setattr(ca, "decider_role", decider_role)
    from agentvault_registry.services import federation_licence as fl
    monkeypatch.setattr(fl, "local_trust_domain", lambda: "t")
    async def get_or_create_key(db):                                   # the first step of signing: V0677 reaches it with a plan row
        signed.append(1)
        raise RuntimeError("the regulator reached signing under a plan row")
    monkeypatch.setattr(fl, "get_or_create_key", get_or_create_key)
    with pytest.raises(rc.CertRefusal) as e:
        await rc.issue(NS(), NS(did=ASKER), {"approval_id": plan.id, "facts": {}})
    assert e.value.status == 409 and e.value.code == "approval" and "is a plan of 3 steps" in e.value.sentence and signed == []


def test_the_one_statement_writes_repeat_the_rule():
    # BASE: the writes do not name it
    import inspect
    for fn in (ca.mark_consumed, ca.mark_consumed_by_developer):
        assert "is_plan = false" in inspect.getsource(fn)


def test_a_single_act_row_offered_to_a_step_is_refused():
    # BASE: no steps
    single = _plan(is_plan=False, facts={})
    assert _refuse(single, [], 1)[0] == 409 and "opens one act, not steps" in _refuse(single, [], 1)[1]


# ─────────────────────────────── a step's use ───────────────────────────────

def test_the_first_step_of_an_approved_plan_opens():
    # BASE: no steps
    assert _refuse(_plan(), [_step(1), _step(2), _step(3, kind="restore")], 1) is None


def test_a_second_use_of_a_step_names_the_act_it_opened():
    # BASE: no steps
    used = _step(1, "used", used_act="switch on", used_act_sha256=SHA[0], used_at=NOW)
    code, why = _refuse(_plan(), [used, _step(2)], 1)
    assert code == 409 and "already used: it opened 'switch on'" in why


def test_a_step_out_of_order_is_refused_and_an_unordered_plan_takes_it():
    # BASE: no steps
    steps = [_step(1), _step(2), _step(3, kind="restore")]
    code, why = _refuse(_plan(), steps, 2)
    assert code == 409 and "comes after step 1, which is waiting" in why
    assert _refuse(_plan(plan_ordered=False), steps, 2) is None


def test_after_a_failure_the_later_steps_refuse_and_a_restore_step_opens():
    # BASE: no steps
    steps = [_step(1, "used"), _step(2, "failed", failed_at=NOW), _step(3, kind="restore")]
    halted = _plan(plan_halted_at=NOW, plan_halted_step=2)
    four = steps + [_step(4)]
    code, why = _refuse(halted, four, 4)
    assert code == 409 and "halted since step 2 failed" in why
    assert _refuse(halted, steps, 2)[0] == 409                        # the failed step itself
    assert _refuse(halted, steps, 3) is None                          # the restore closes the bracket, out of order


def test_a_step_after_the_decider_lost_the_right_is_refused():
    # BASE: no steps
    code, why = _refuse(_plan(), [_step(1), _step(2)], 1, role=None)
    assert code == 403 and "no longer owns this organization" in why


def test_after_expiry_a_step_refuses_and_a_restore_step_opens_for_an_hour():
    # BASE: no steps
    expired = _plan(expires_at=NOW - dt.timedelta(minutes=10))
    steps = [_step(1, "used"), _step(2, "used"), _step(3, kind="restore")]
    code, why = _refuse(expired, [_step(1), _step(2)], 1)
    assert code == 409 and "expired" in why
    assert _refuse(expired, steps, 3) is None
    late = _plan(expires_at=NOW - dt.timedelta(minutes=61))
    assert "restore window of this plan closed" in _refuse(late, steps, 3)[1]


def test_a_step_needs_the_runners_margin():
    # BASE: no steps
    code, why = _refuse(_plan(expires_at=NOW + dt.timedelta(minutes=20)), [_step(1), _step(2)], 1)
    assert code == 409 and "margin" in why


def test_switched_off_an_ended_plan_and_production_each_refuse_by_name():
    # BASE: no steps
    steps = [_step(1), _step(2, kind="restore")]
    assert "switched off" in _refuse(_plan(), steps, 1, mode="off")[1]
    waiting = [_step(1), _step(2), _step(3, kind="restore")]                 # the plan cannot go on: the restore opens out of order
    assert _refuse(_plan(plan_withdrawn_at=NOW), waiting, 3) is None and _refuse(_plan(), waiting, 3, mode="off") is None
    assert _refuse(_plan(expires_at=NOW - dt.timedelta(minutes=5)), waiting, 3) is None
    assert "comes after step 1" in _refuse(_plan(), waiting, 3)[1]          # a plan that goes on: the restore waits its turn
    assert _refuse(_plan(), [_step(1, "used"), _step(2, kind="restore")], 2, mode="off") is None     # a restore still opens
    assert "ended this plan" in _refuse(_plan(plan_withdrawn_at=NOW), steps, 1)[1]
    assert "asked without production" in _refuse(_plan(), steps, 1, production=True)[1]
    prod = [_step(1, production=True), _step(2, kind="restore", production=True)]     # decided at `production`, the switch now `on`
    assert "production plans are switched off" in _refuse(_plan(), prod, 1, production=True)[1]
    assert _refuse(_plan(), prod, 1, production=True, mode="production") is None
    assert _refuse(_plan(plan_halted_at=NOW, plan_halted_step=1), [_step(1, "failed", production=True), prod[1]], 2,
                   production=True) is None                                           # its restore still closes the bracket
    assert "names" in _refuse(_plan(), steps, 1, act_sha256=SHA[5])[1]
    assert _refuse(_plan(), steps, 1, agent_did="did:theprotocol:eu.test:other")[0] == 403
    assert _refuse(_plan(status="pending"), steps, 1)[0] == 409


# ─────────────────────────────── failure and resume ───────────────────────────────

def test_only_a_used_step_can_fail():
    # BASE: no steps
    assert "was not used" in ca.fail_refusal(_plan(), [_step(1), _step(2)], 1, agent_did=ASKER)[1]
    assert ca.fail_refusal(_plan(), [_step(1, "used"), _step(2)], 1, agent_did=ASKER) is None
    assert ca.fail_refusal(_plan(), [_step(1, "used")], 1, agent_did="did:theprotocol:eu.test:other")[0] == 403


def test_a_resume_needs_a_halted_plan_and_a_decider_now():
    # BASE: no resume
    halted = _plan(plan_halted_at=NOW, plan_halted_step=2)
    assert ca.resume_refusal(halted, decider_id=7, role="owner", now=NOW) is None
    assert "not halted" in ca.resume_refusal(_plan(), decider_id=7, role="owner", now=NOW)[1]
    assert ca.resume_refusal(halted, decider_id=7, role=None, now=NOW)[0] == 403
    assert "expired" in ca.resume_refusal(_plan(plan_halted_at=NOW, plan_halted_step=2, expires_at=NOW), decider_id=7, role="owner",
                                          now=NOW)[1]
    assert "ended" in ca.resume_refusal(_plan(plan_halted_at=NOW, plan_halted_step=2, plan_withdrawn_at=NOW), decider_id=7,
                                        role="owner", now=NOW)[1]


def test_the_resume_statement_names_the_decision_and_the_failed_steps_use(monkeypatch):
    # BASE: no resume
    monkeypatch.setattr(ca, "sign_or_say", lambda stmt, what: stmt)
    failed = _step(2, "failed", used_at=NOW, used_act="act 2", failed_at=NOW, failure_note="timeout")
    st = ca.build_resume_statement(_plan(plan_halted_at=NOW, plan_halted_step=2), failed, decided_at=NOW, decider_id=7,
                                   decider_name="Owner", role="owner", via={"credential": "session"}, presence=None)
    assert st["type"] == "theprotocol.chat-approval.plan-resume.v1"
    assert st["decision_digest"] == ca.digest({"decision": "approved"}) and st["failed_step"]["used_act"] == "act 2"


# ─────────────────────────────── what readers see ───────────────────────────────

def test_the_card_and_the_phone_list_every_step_and_the_card_shape_is_checked():
    # BASE: no steps on the card
    row = _plan()
    card = ca.request_card(row)
    assert card["type"] == "approval.request" and len(card["data"]["steps"]) == 3 and card["data"]["ordered"] is True
    assert ca.validate_card_data("approval.request", card["data"]) is None
    bad = dict(card["data"], steps=card["data"]["steps"][:1])
    assert "2 to 12" in ca.validate_card_data("approval.request", bad)
    facts = ca.challenge_facts("approve", [row], "c1")
    assert [x["sha256_tail"] for x in facts["plan_steps"]] == [SHA[i][-12:] for i in range(3)]


def test_control_a_single_acts_card_and_challenge_carry_no_steps():
    row = _plan(is_plan=False, facts={}, artifact_sha256=SHA[0])
    assert "steps" not in ca.request_card(row)["data"] and "plan_steps" not in ca.challenge_facts("approve", [row], "c1")


def test_the_read_shows_each_steps_state_and_use():
    # BASE: no plan block
    steps = [_step(1, "used", used_at=NOW, used_by_agent_did=ASKER, used_act="act 1", used_act_sha256=SHA[0]), _step(2), _step(3, kind="restore")]
    out = ca.serialize(_plan(created_at=NOW, reason=None, unlocks=None, artifact_label=None), NOW, steps=steps)
    plan = out["plan"]
    assert [s["state"] for s in plan["steps"]] == ["used", "waiting", "waiting"] and plan["steps"][0]["used"]["act"] == "act 1"
    assert plan["restore_until"] == ca.iso(NOW + dt.timedelta(hours=7)) and plan["steps_read"] is True


def test_the_routes_take_the_right_credentials():
    # BASE: no plan routes
    from agentvault_registry.routers import chat
    by = {(r.path, tuple(sorted(r.methods))): r for r in chat.router.routes if hasattr(r, "methods")}
    fail = by[("/api/v1/chat/approvals/{approval_id}/steps/{step}/fail", ("POST",))]
    resume = by[("/api/v1/chat/approvals/{approval_id}/resume", ("POST",))]
    names = lambda r: {getattr(d.call, "__name__", "") for d in r.dependant.dependencies}   # noqa: E731
    assert "get_current_agent" in names(fail) and "get_current_developer" in names(resume)
    assert "step" in chat.ApprovalConsumeBody.model_fields and "steps" in chat.ApprovalRequestBody.model_fields


def test_the_table_is_migrated_once_and_modelled():
    # BASE: no table
    import pathlib
    from agentvault_registry import models
    assert {"approval_id", "step", "state", "kind", "used_act_sha256"} <= set(models.ChatApprovalStep.__table__.columns.keys())
    assert {"is_plan", "plan_halted_at", "plan_resumes"} <= set(models.ChatApproval.__table__.columns.keys())
    versions = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions"
    adds = [p.name for p in versions.glob("*.py") if 'create_table(\n        "chat_approval_steps"' in p.read_text()]
    assert adds == ["0293_chat_approval_plans.py"]
