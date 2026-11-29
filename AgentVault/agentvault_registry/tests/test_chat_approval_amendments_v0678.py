"""77-P2 (DESIGN_2026-11-25_APPROVAL_PLANS.md, part P2): amending one unused step of an approval plan by a new decision, the rules
(pure; the routes and the one-statement writes on a real Postgres are tests/test_chat_approval_amendments_v0678_db.py).

A waiting step's act is replaced only by a new decision, a signed statement of its own naming the plan's decision it amends; the plan's
signed facts never change. While an amendment waits its step opens nothing. Cases marked BASE fail on 77-P1's tip (edfbaa6d2);
test_control_* pass on both.
"""
from __future__ import annotations

import datetime as dt
from types import SimpleNamespace as NS


from agentvault_registry.services import chat_approvals as ca

NOW = dt.datetime(2026, 11, 28, 12, 0, tzinfo=dt.timezone.utc)
ASKER = "did:theprotocol:eu.test:runner"
SHA = ["%064x" % (i + 1) for i in range(12)]
NEW = "%064x" % 0xABC


def _plan(**kw):
    base = dict(id="apr_" + "a" * 32, requester_agent_did=ASKER, requester_developer_id=None, is_plan=True, status="approved",
                expires_at=NOW + dt.timedelta(hours=6), plan_ordered=True, plan_halted_at=None, plan_halted_step=None,
                plan_withdrawn_at=None, plan_resumes=None, decided_by_developer_id=7, consumed_at=None, options=None,
                production_impact=False, artifact_sha256=None, facts_digest="d" * 64, conversation_id="c1", title="the bracket",
                decision_statement={"decision": "approved"},
                facts={"steps": [{"step": i, "label": f"act {i}", "artifact_sha256": SHA[i - 1], "production": False,
                                  "kind": "restore" if i == 3 else "step"} for i in (1, 2, 3)], "ordered": True})
    base.update(kw)
    return NS(**base)


def _step(n, state="waiting", kind="step", **kw):
    base = dict(step=n, state=state, kind=kind, artifact_sha256=SHA[n - 1], production=False, label=f"act {n}", used_at=None,
                used_by_agent_did=None, used_act=None, used_act_sha256=None, failed_at=None, failure_note=None)
    base.update(kw)
    return NS(**base)


def _am(n=2, status="pending", **kw):
    base = dict(id="ama_" + "b" * 32, approval_id="apr_" + "a" * 32, step=n, status=status, client_ref="ref-amend-01",
                asked_by_agent_did=ASKER, old_label=f"act {n}", old_sha256=SHA[n - 1], new_label="act 2, fixed", new_sha256=NEW,
                reason="the script had a typo", facts={}, facts_digest="f" * 64, asked_at=NOW - dt.timedelta(minutes=5),
                expires_at=NOW + dt.timedelta(minutes=55), decided_by_developer_id=None, decided_by_role=None, decided_at=None,
                presence_method=None, decision_note=None, decision_statement=None)
    base.update(kw)
    return NS(**base)


STEPS = [_step(1), _step(2), _step(3, kind="restore")]


def _ask(row=None, steps=STEPS, amends=(), n=2, **kw):
    args = dict(agent_did=ASKER, new_sha256=NEW, now=NOW, mode="on")
    args.update(kw)
    return ca.amend_refusal(row if row is not None else _plan(), steps, amends, n, **args)


# ─────────────────────────────── asking an amendment ───────────────────────────────

def test_the_asker_may_ask_to_amend_a_waiting_step_of_a_running_plan():
    # BASE: no amendments
    assert _ask() is None


def test_an_amendment_is_refused_by_name_where_it_cannot_stand():
    # BASE: no amendments
    cases = [
        (_ask(agent_did="did:theprotocol:eu.test:other"), 403, "only the agent that asked"),
        (_ask(row=_plan(is_plan=False)), 409, "opens one act, not steps"),
        (_ask(mode="off"), 409, "switched off"),
        (_ask(row=_plan(status="pending")), 409, "not approved"),
        (_ask(row=_plan(plan_withdrawn_at=NOW)), 409, "ended this plan"),
        (_ask(row=_plan(expires_at=NOW - dt.timedelta(minutes=1))), 409, "expired"),
        (_ask(n=5), 404, "no step 5"),
        (_ask(steps=[_step(1), _step(2, "used", used_act="act 2 ran"), _step(3, kind="restore")]), 409, "it opened 'act 2 ran'"),
        (_ask(steps=[_step(1), _step(2, "failed"), _step(3, kind="restore")]), 409, "is failed"),
        (_ask(amends=[_am()]), 409, "already waits for a decision"),
        (_ask(new_sha256=None), 422, "name the sha256"),
        (_ask(new_sha256=SHA[1]), 422, "already opens that act"),
    ]
    for got, status, words in cases:
        assert got is not None and got[0] == status and words in got[1], (got, status, words)


def test_an_amendment_past_its_expiry_no_longer_waits():
    # BASE: no amendments
    old = _am(expires_at=NOW - dt.timedelta(seconds=1))
    assert ca.amendment_status(old, NOW) == "expired" and ca.pending_amendment([old], 2, NOW) is None
    assert _ask(amends=[old]) is None


def test_the_amendment_facts_name_the_plan_its_decision_the_step_and_both_acts():
    # BASE: no amendments
    f = ca.amendment_facts(_plan(), STEPS[1], amendment_id="ama_1", new_label="act 2, fixed", new_sha256=NEW, reason="typo",
                           agent_did=ASKER, asked_at=NOW, expires_at=NOW, client_ref="ref-amend-01")
    assert f["type"] == "theprotocol.chat-approval.plan-amendment-request.v1"
    assert f["request_digest"] == "d" * 64 and f["decision_digest"] == ca.digest({"decision": "approved"})
    assert f["old"] == {"label": "act 2", "artifact_sha256": SHA[1]} and f["new"] == {"label": "act 2, fixed", "artifact_sha256": NEW}


# ─────────────────────────────── the step while an amendment waits ───────────────────────────────

def test_a_waiting_amendment_holds_its_step_and_only_its_step():
    # BASE: step_refusal takes no amendments
    args = dict(agent_did=ASKER, now=NOW, role="owner", production=False, mode="on")
    steps = [_step(1, "used"), _step(2), _step(3, kind="restore")]
    got = ca.step_refusal(_plan(), steps, 2, act_sha256=SHA[1], amendments=[_am()], **args)
    assert got[0] == 409 and "waits for a decision" in got[1]
    assert ca.step_refusal(_plan(), steps, 2, act_sha256=NEW, amendments=[_am()], **args)[0] == 409     # nor the new act
    assert ca.step_refusal(_plan(plan_ordered=False), [_step(1), _step(2), _step(3, kind="restore")], 1, act_sha256=SHA[0],
                           amendments=[_am()], **args) is None                                        # another step opens


def test_control_with_no_amendment_the_step_opens_as_before():
    args = dict(agent_did=ASKER, now=NOW, role="owner", production=False, mode="on")
    steps = [_step(1, "used"), _step(2), _step(3, kind="restore")]
    assert ca.step_refusal(_plan(), steps, 2, act_sha256=SHA[1], **args) is None


# ─────────────────────────────── deciding it ───────────────────────────────

def test_a_decision_on_an_amendment_is_refused_by_name_where_it_cannot_stand():
    # BASE: no amendments
    steps = [_step(1, "used"), _step(2), _step(3, kind="restore")]
    cases = [
        (ca.amend_decide_refusal(_plan(), steps, None, role="owner", now=NOW), 404, "no amendment"),
        (ca.amend_decide_refusal(_plan(), steps, _am(approval_id="apr_other"), role="owner", now=NOW), 404, "no amendment"),
        (ca.amend_decide_refusal(_plan(), steps, _am(status="denied"), role="owner", now=NOW), 409, "decided once"),
        (ca.amend_decide_refusal(_plan(), steps, _am(expires_at=NOW), role="owner", now=NOW), 409, "is expired"),
        (ca.amend_decide_refusal(_plan(plan_withdrawn_at=NOW), steps, _am(), role="owner", now=NOW), 409, "no longer runs"),
        (ca.amend_decide_refusal(_plan(), [_step(1, "used"), _step(2, "used"), _step(3)], _am(), role="owner", now=NOW), 409,
         "changed since"),
        (ca.amend_decide_refusal(_plan(), steps, _am(old_sha256=SHA[5]), role="owner", now=NOW), 409, "changed since"),
        (ca.amend_decide_refusal(_plan(), steps, _am(), role=None, now=NOW), 403, "owner or a named approver"),
    ]
    for got, status, words in cases:
        assert got is not None and got[0] == status and words in got[1], (got, status, words)
    assert ca.amend_decide_refusal(_plan(), steps, _am(), role="approver", now=NOW) is None


def test_the_amendment_statement_names_what_it_amends_and_verifies_offline(tmp_path, monkeypatch):
    # BASE: no amendment statement
    from agentvault_registry.services import attestation_signer as sig
    monkeypatch.setenv("BUNDLE_SIGNING_KEY_PATH", str(tmp_path / "k"))
    monkeypatch.setattr(sig, "_KEY_CACHE", {})
    st = ca.build_amendment_statement(_plan(), _am(), decision="approved", decided_at=NOW, decider_id=7, decider_name="Owner",
                                      role="owner", via={"credential": "session"}, presence=None, note="fixed")
    assert st["type"] == "theprotocol.chat-approval.plan-amendment.v1" and st["amendment_digest"] == "f" * 64
    assert st["decision_digest"] == ca.digest({"decision": "approved"}) and st["old"]["artifact_sha256"] == SHA[1]
    assert st["new"]["artifact_sha256"] == NEW and st["signature"]
    ok, why = sig.verify_bundle_signature(dict(st), issuer_pubkey_b64=sig.get_pubkey_b64())
    assert ok, why
    tampered = dict(st, new={"label": "act 2, fixed", "artifact_sha256": SHA[9]})
    assert not sig.verify_bundle_signature(tampered, issuer_pubkey_b64=sig.get_pubkey_b64())[0]


# ─────────────────────────────── what readers see ───────────────────────────────

def test_the_read_shows_the_act_a_step_opens_now_the_act_first_decided_and_its_amendments():
    # BASE: no amendments in the read
    steps = [_step(1, "used"), _step(2, artifact_sha256=NEW, label="act 2, fixed"), _step(3, kind="restore")]
    blk = ca.plan_block(_plan(), steps, NOW, amendments=[_am(status="approved", decided_at=NOW)])
    s2 = blk["steps"][1]
    assert (s2["artifact_sha256"], s2["decided_sha256"], s2["label"], s2["decided_label"]) == (NEW, SHA[1], "act 2, fixed", "act 2")
    assert [a["status"] for a in s2["amendments"]] == ["approved"] and blk["steps"][0]["amendments"] == []
    assert "decided_sha256" not in blk["steps"][0]


def test_the_routes_take_the_right_credentials():
    # BASE: no amendment routes
    from agentvault_registry.routers import chat
    by = {(r.path, tuple(sorted(r.methods))): r for r in chat.router.routes if hasattr(r, "methods")}
    names = lambda r: {getattr(d.call, "__name__", "") for d in r.dependant.dependencies}   # noqa: E731
    assert "get_current_agent" in names(by[("/api/v1/chat/approvals/{approval_id}/steps/{step}/amend", ("POST",))])
    assert "get_current_developer" in names(by[("/api/v1/chat/approvals/{approval_id}/amendments/{amendment_id}/decide", ("POST",))])
    assert "get_current_agent" in names(by[("/api/v1/chat/approvals/{approval_id}/amendments/{amendment_id}/withdraw", ("POST",))])


def test_the_table_is_migrated_once_and_modelled():
    # BASE: no table
    import pathlib
    from agentvault_registry import models
    assert {"old_sha256", "new_sha256", "status", "decision_statement"} <= set(models.ChatApprovalAmendment.__table__.columns.keys())
    versions = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions"
    adds = [p.name for p in versions.glob("*.py") if '"chat_approval_amendments",' in p.read_text() and "create_table" in p.read_text()]
    assert adds == ["0296_chat_approval_amendments.py"]
