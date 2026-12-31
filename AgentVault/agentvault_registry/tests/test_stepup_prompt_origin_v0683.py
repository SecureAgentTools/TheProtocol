"""V0683 83-DY: a step-up prompt is made only by the server's own step-up rails.

A step-up prompt confirms one act of the account's own: a decision on approval requests, a new device, an act on a funds
hold, a device key's removal or its cancel, an account recovery, a vote, a ballot, an agent's credential reset, a device's
registration, a mandate's ceiling raise. The rail of that act mints it (services/stepup.mint_challenge and its
neighbours), and the prompt carries no mandate. A mandate's confirmation is the other kind: it carries its mandate and
confirms an act under it (the create route, POST /api/v1/liability/challenges, and the liability gate's own step-up).

1. The create route takes only a verb a mandate's scope can carry (services/liability.CHALLENGE_VERBS: every permission a
   mandate can be given, and the console's self-test) and refuses each step-up action type by name
   (services/stepup.STEP_UP_ACTIONS), before anything is read or written.
2. Every consumer of a step-up prompt accepts only a prompt without a mandate, through one predicate
   (stepup.is_step_up_prompt): its spend (consume_approved), its pre-checks and its reuse of a waiting prompt alike. A
   tree scan finds every function of the registry that reads a prompt row: each asks the predicate or is named here with
   what it does instead, so a new consumer meets the rule.
3. A caller's facts never carry the keys the step-up rails write (stepup.STEP_UP_FACT_KEYS), so a mandate's prompt never
   shows a step-up prompt's lines. The list covers every key the console's prompt renderers read and every key the rails
   write; and it holds nothing else.

DB-free: the routes and services run against the recording fake session of tests/test_device_matching_removal_v0683.
The lookups that are SQL (the waiting prompt a resend is answered with, a device registration's challenge and its spend)
run on a real Postgres in tests/test_stepup_prompt_origin_v0683_db.py. BASE f349fd167 (83-DX's tip): the create route
made a prompt of any action type with any facts, and the consumers took a prompt whatever its kind; every test here but
the controls is red there.
"""
import ast
import datetime as dt
import pathlib
import re
import types
from decimal import Decimal

import pytest
from fastapi import HTTPException

from agentvault_registry import models
from agentvault_registry.routers import liability as L
from agentvault_registry.services import chat_approvals as ca
from agentvault_registry.services import device_enrollment as de
from agentvault_registry.services import device_removal as dr
from agentvault_registry.services import funds_hold as fh
from agentvault_registry.services import governance_presence as gp
from agentvault_registry.services import liability as liab
from agentvault_registry.services import physical_presence as pp
from agentvault_registry.services import stepup
from tests.test_device_matching_removal_v0683 import DEV, FakeDB, quiet, run, with_device  # noqa: F401

SRC = pathlib.Path(models.__file__).resolve().parent                    # .../src/agentvault_registry
CONSOLE = SRC / "static" / "new_registry_frontend" / "src"

# Every action type a step-up rail mints a prompt for, written out (the code's own set is checked against it below).
STEP_UP_TYPES = ("chat.approval", "device_add", "device_register", "device_key_remove", "device_removal.cancel",
                 "device_keys.recovery", "funds_hold.place", "funds_hold.renew", "funds_hold.release",
                 "funds_hold.escalate", "agent.reset_credentials", "agent.secret_off", "agent.release_own_key",
                 "governance.vote", "commons.ballot", "cockpit.ceiling_raise")
# Every permission a mandate's scope can carry, and the console's self-test of the phone (views/CockpitCard.vue).
MANDATE_VERBS = ("contracts.engage", "disputes.file", "a2a.pay", "reputation.signal", "teg.transfer", "teg.transfer_xreg",
                 "teg.system_transfer", "enforcement.act", "disputes.rule", "federation.manage", "cicd.deploy",
                 "bundle.write", "support.act", "cockpit.test")
MANDATE = types.SimpleNamespace(id="lmd_83dy", developer_id=DEV.id, status="signed",
                                agent_did="did:theprotocol:test:agent-83dy")


def now():
    return dt.datetime.now(dt.timezone.utc)


# ── 1. the create route ──────────────────────────────────────────────────────────────────────────

@pytest.fixture
def route(monkeypatch):
    """The create route's surroundings: liability on, the caller's signed mandate, the default posture, no evidence
    chain, no push. Returns the fake session."""
    async def _nothing(*a, **k):
        return None

    async def _posture(db, did):
        return "swift", {}

    monkeypatch.setattr(L, "liability_mode", lambda: "enforce")
    monkeypatch.setattr(L.cp, "for_agent", _posture)
    monkeypatch.setattr(L.liab, "append_evidence", _nothing)
    monkeypatch.setattr(L, "_push_challenge", _nothing)
    db = FakeDB()
    db.objects[("LiabilityMandate", MANDATE.id)] = MANDATE
    return db


def create(db, action_type, facts=None, action_ref="ref-83dy"):
    body = L.ChallengeCreateIn(mandate_id=MANDATE.id, action_type=action_type, action_ref=action_ref,
                               facts=dict(facts or {}))
    return run(L.create_challenge(body, dev=DEV, db=db))


def refused(db, action_type, facts=None):
    """The create route's refusal (status, detail); fails when it made a prompt."""
    try:
        out = create(db, action_type, facts)
    except HTTPException as e:
        return e.status_code, e.detail
    raise AssertionError(f"the create route made a prompt: {out.get('id')} for {action_type} with {sorted(out['facts'])}")


def made(db):
    return [o for o in db.added if isinstance(o, models.LiabilityChallenge)]


@pytest.mark.parametrize("action_type", STEP_UP_TYPES)
def test_the_create_route_refuses_each_step_up_action_type_by_name(route, action_type):
    st, detail = refused(route, action_type)
    assert st == 422 and detail["error"] == "step_up_action_type", detail
    assert f"'{action_type}'" in detail["message"], detail
    assert not made(route) and not route.sql, "a refused prompt read or wrote something"


@pytest.mark.parametrize("verb", ("contract.release", "support_reply", "cockpit.testing", "teg.transfer.extra",
                                  "authz.delegate", "contract.template.publish"))
def test_the_create_route_refuses_a_verb_no_mandate_carries(route, verb):
    # the last two are permissions a mandate never carries (services/liability.NON_DELEGATABLE)
    st, detail = refused(route, verb)
    assert st == 422 and detail["error"] == "not_a_mandate_verb", detail
    assert detail["verbs"] == sorted(MANDATE_VERBS), detail["verbs"]
    assert not made(route)


@pytest.mark.parametrize("verb", MANDATE_VERBS)
def test_control_a_mandate_verb_makes_its_confirmation(route, verb):
    out = create(route, verb, facts={"note": "the console asks", "amount": "2.50", "currency": "ECU",
                                     "counterparty_did": None})
    (ch,) = made(route)
    assert out["id"] == ch.id and ch.mandate_id == MANDATE.id and ch.action_type == verb and ch.status == "pending"
    assert ch.facts["verb"] == verb and ch.facts["note"] == "the console asks" and ch.facts["amount"] == "2.50"


def test_the_two_sets_are_the_rails_and_the_mandates_and_they_do_not_meet():
    assert set(STEP_UP_TYPES) == set(stepup.STEP_UP_ACTIONS), sorted(set(STEP_UP_TYPES) ^ set(stepup.STEP_UP_ACTIONS))
    assert set(MANDATE_VERBS) == set(liab.CHALLENGE_VERBS), sorted(set(MANDATE_VERBS) ^ set(liab.CHALLENGE_VERBS))
    assert not set(STEP_UP_TYPES) & set(MANDATE_VERBS)
    # every verb a mandate's scope can carry is a confirmation's verb: what each admin flag lets a mandate be given
    for flags in ([], *[[f] for f in liab._ADMIN_FLAGS], list(liab._ADMIN_FLAGS)):
        assert liab.delegatable_for(set(flags)) <= liab.CHALLENGE_VERBS, flags


def _py_files():
    for p in sorted(SRC.rglob("*.py")):
        if "static" not in p.parts:
            yield p


def _name(call):
    f = call.func
    return f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else None)


def _calls(names):
    """(file, function node or None, call node) for every call of one of `names` in the registry's source."""
    for p in _py_files():
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for fn in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
            for n in ast.walk(fn):
                if isinstance(n, ast.Call) and _name(n) in names:
                    yield p, fn, n


STEP_UP_ENTRIES = {"mint_challenge", "require", "require_how", "require_device", "require_presence"}


_STRINGS_OF = {}


def _strings_of(path):
    if path not in _STRINGS_OF:
        _STRINGS_OF[path] = _module_strings(ast.parse(path.read_text(encoding="utf-8")))
    return _STRINGS_OF[path]


def _every_module_string():
    out = {}
    for p in _py_files():
        for k, v in _strings_of(p).items():
            out.setdefault(k, set()).add(v)
    return out


def _values(expr, strings, every):
    """The strings an argument can be: a literal, a module-level name of its own module (`strings`), or `module.NAME`
    (every module's NAME); None when the code does not say (a parameter, a value built at run time)."""
    s = _literal_str(expr)
    if s is not None:
        return {s}
    if isinstance(expr, ast.Name) and expr.id in strings:
        return {strings[expr.id]}
    if isinstance(expr, ast.Attribute) and expr.attr in every:
        return every[expr.attr]
    return None


def _params(fn):
    a = fn.args
    return {x.arg for x in (*a.posonlyargs, *a.args, *a.kwonlyargs)}


# A step-up entry handed an action type the code builds at run time, with where its values are read instead.
BUILT_ACTION_TYPES = {
    ("services/funds_hold.py", "presence"): "funds_hold.<act>: each act is read from presence()'s callers",
}


def _rail_action_types(tree, rel, strings, every):
    """(the action types one module hands the step-up entries, the calls whose action type the code does not say):
    a parameter passed on is read at the callers; a value built at run time must be named in BUILT_ACTION_TYPES."""
    found, unread = set(), []
    for fn in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        for call in [n for n in ast.walk(fn) if isinstance(n, ast.Call) and _name(n) in STEP_UP_ENTRIES]:
            for kw in [k for k in call.keywords if k.arg == "action_type"]:
                values = _values(kw.value, strings, every)
                if values is not None:
                    found |= values
                elif not (isinstance(kw.value, ast.Name) and kw.value.id in _params(fn)) \
                        and (rel, fn.name) not in BUILT_ACTION_TYPES:
                    unread.append(f"{rel}:{call.lineno} {ast.unparse(kw.value)}")
    return found, unread


def test_every_action_type_a_step_up_rail_mints_is_one_the_create_route_refuses():
    """A rail added later meets the create route's refusal: every action type handed to the step-up module's entry
    points (a literal, or a module-level name resolved to its string) and each act a funds hold's presence is asked
    for is in the set. An entry that passes on its own parameter is read at its callers; any other shape is named."""
    every = _every_module_string()
    found, unread = set(), []
    for p in _py_files():
        f, u = _rail_action_types(ast.parse(p.read_text(encoding="utf-8")), p.relative_to(SRC).as_posix(),
                                  _strings_of(p), every)
        found |= f
        unread += u
    for p, _fn, call in _calls({"presence"}):
        for kw in call.keywords:
            if kw.arg == "act":
                found |= {f"funds_hold.{a}" for a in (_values(kw.value, _strings_of(p), every) or ())}
    assert not unread, f"a step-up entry is handed an action type the scan cannot read: {unread}"
    assert {"agent.reset_credentials", "governance.vote", "commons.ballot", "funds_hold.place", ca.ACTION_TYPE,
            de.CONFIRM_ACTION, de.REMOVE_ACTION, dr.CANCEL_ACTION, dr.RECOVERY_ACTION} <= found, sorted(found)
    # minted outside those entries: the device registration's own row, the ceiling raise's prompt under its mandate,
    # and the funds hold's acts its routes pass on as variables
    named = {de.REGISTER_ACTION, L.CEILING_RAISE_VERB} | {f"funds_hold.{a}" for a in ("place", "renew", *fh.DEVICE_ACTS)}
    assert found | named <= stepup.STEP_UP_ACTIONS, sorted((found | named) - stepup.STEP_UP_ACTIONS)


def test_the_rail_scan_reads_a_module_level_name_and_names_what_it_cannot_read():
    tree = ast.parse('''
NEW_ACTION = "brand_new.act"


async def rail(db, dev, kind):
    await stepup.require_device(db, dev, action_type=NEW_ACTION, action_ref="r", facts={})
    await stepup.require_device(db, dev, action_type=other.OLD_ACTION, action_ref="r", facts={})
    await stepup.require_device(db, dev, action_type=kind, action_ref="r", facts={})
    await stepup.require_device(db, dev, action_type=f"x.{kind}", action_ref="r", facts={})
''')
    found, unread = _rail_action_types(tree, "x.py", _module_strings(tree), {"OLD_ACTION": {"old.act"}})
    assert found == {"brand_new.act", "old.act"}                       # read through the names
    assert unread == ["x.py:9 f'x.{kind}'"]                            # the parameter is read at the callers instead
    assert "brand_new.act" not in stepup.STEP_UP_ACTIONS               # so the real scan would refuse a rail like it


def test_the_gate_and_the_api_testers_ask_for_a_mandate_verb():
    """The liability gate's own step-up names the permission the act needs; the API tester's bodies for the create route
    name a mandate verb too (a step-up action type or another verb is refused there now)."""
    every = _every_module_string()
    gate, unread = set(), []
    for p, _fn, call in _calls({"check_liability_gate"}):
        needed = next((k.value for k in call.keywords if k.arg == "needed"), call.args[2] if len(call.args) >= 3 else None)
        values = _values(needed, _strings_of(p), every) if needed is not None else None
        if values is None:
            unread.append(f"{p.relative_to(SRC).as_posix()}:{call.lineno}")
        else:
            gate |= values
    assert not unread, f"a gate call whose verb the scan cannot read: {unread}"
    assert gate and gate <= liab.CHALLENGE_VERBS, sorted(gate)
    from agentvault_registry.api_tests.request_bodies import request_bodies
    assert request_bodies.get_body("/liability/challenges")["action_type"] in liab.CHALLENGE_VERBS
    tester = SRC / "routers" / "admin_api_test.py"
    verbs = [v.values[[k.value for k in v.keys].index("action_type")].value
             for v in ast.walk(ast.parse(tester.read_text(encoding="utf-8")))
             if isinstance(v, ast.Dict) and {"mandate_id", "action_type"} <= {getattr(k, "value", None) for k in v.keys}]
    assert verbs and set(verbs) <= liab.CHALLENGE_VERBS, verbs


# ── 2. the consumers ─────────────────────────────────────────────────────────────────────────────

def prompt(db, *, action_type, action_ref, status="approved", method="webauthn_uv", mandate_id=MANDATE.id):
    """A prompt row as the session reads it: a mandate's confirmation by default (mandate_id None: a step-up one)."""
    ch = models.LiabilityChallenge(
        id=f"lch_83dy_{len(db.added)}", mandate_id=mandate_id, developer_id=DEV.id, action_type=action_type,
        action_ref=action_ref, facts={"verb": action_type}, nonce="0" * 32, challenge_hash="ab" * 32, status=status,
        expires_at=now() + dt.timedelta(minutes=10), method=method)
    db.add(ch)
    return ch


def test_consume_approved_never_spends_a_mandates_confirmation():
    db = FakeDB()
    ch = prompt(db, action_type="funds_hold.release", action_ref="did:x#ab")
    ok, why = run(stepup.consume_approved(db, DEV, ch.id, action_type="funds_hold.release", action_ref="did:x#ab"))
    assert ok is False, why
    assert why == stepup.NOT_A_STEP_UP and ch.status == "approved" and not db.wrote("SET status='spent'")


def test_control_consume_approved_spends_a_step_up_prompt_once():
    db = FakeDB()
    ch = prompt(db, action_type="funds_hold.release", action_ref="did:x#ab", mandate_id=None)
    assert run(stepup.consume_approved(db, DEV, ch.id, action_type="funds_hold.release", action_ref="did:x#ab")) == (
        True, "ok")
    assert ch.status == "spent"
    assert run(stepup.consume_approved(db, DEV, ch.id, action_type="funds_hold.release",
                                       action_ref="did:x#ab"))[0] is False


ANSWERS = (("approved", "webauthn_uv"), ("approved", "totp"), ("pending", None), ("denied", "webauthn_uv"))


@pytest.mark.parametrize("status,method", ANSWERS)
def test_a_device_step_up_never_takes_a_mandates_confirmation(monkeypatch, status, method):
    """require_device (a removal's cancel, an account recovery): a mandate's confirmation of the same action is neither
    spent nor answered again as the waiting prompt; a fresh step-up prompt is minted, saying why."""
    with_device(monkeypatch)
    db = FakeDB()
    ch = prompt(db, action_type=dr.CANCEL_ACTION, action_ref="removal:7", status=status, method=method)
    ok, body, minted = run(stepup.require_device(db, DEV, action_type=dr.CANCEL_ACTION, action_ref="removal:7",
                                                 facts={"action": "Cancel a device removal"}, challenge_id=ch.id))
    assert ok is False and minted is True and body["challenge_id"] != ch.id, body
    assert body["reason"] == stepup.NOT_A_STEP_UP and ch.status == status


def test_control_a_device_step_up_takes_its_own_prompt(monkeypatch):
    with_device(monkeypatch)
    db = FakeDB()
    ch = prompt(db, action_type=dr.CANCEL_ACTION, action_ref="removal:7", mandate_id=None)
    assert run(stepup.require_device(db, DEV, action_type=dr.CANCEL_ACTION, action_ref="removal:7",
                                     facts={"action": "Cancel a device removal"}, challenge_id=ch.id)) == (
        True, None, False)
    assert ch.status == "spent"


@pytest.mark.parametrize("status,method", (("approved", "webauthn_uv"), ("approved", "totp")))
def test_a_code_or_device_step_up_never_takes_a_mandates_confirmation(monkeypatch, status, method):
    """require_how (an agent's credential reset, a device key's removal, a vote): the same, with and without the reuse
    of a waiting prompt."""
    with_device(monkeypatch)
    for reuse in (False, True):
        db = FakeDB()
        ch = prompt(db, action_type="agent.reset_credentials", action_ref="did:theprotocol:test:a1", status=status,
                    method=method)
        ok, payload, how = run(stepup.require_how(db, DEV, action_type="agent.reset_credentials",
                                                  action_ref="did:theprotocol:test:a1", facts={"action": "Reset"},
                                                  challenge_id=ch.id, reuse_pending=reuse))
        assert ok is False and how is None and payload["challenge_id"] != ch.id, (reuse, payload)
        assert payload["reason"] == stepup.NOT_A_STEP_UP and ch.status == status


def _rows():
    return [types.SimpleNamespace(id="apr_83dy", title="Deploy the release", artifact_sha256="cd" * 32,
                                  production_impact=False, is_plan=False, facts={})]


@pytest.mark.parametrize("status,method", (("approved", "webauthn_uv"), ("approved", "totp")))
def test_a_decision_on_approval_requests_never_takes_a_mandates_confirmation(monkeypatch, status, method):
    with_device(monkeypatch)
    db = FakeDB()
    ref = ca.action_ref_for("approve", ["apr_83dy"], "conv_83dy")
    ch = prompt(db, action_type=ca.ACTION_TYPE, action_ref=ref, status=status, method=method)
    with pytest.raises(ca.ApprovalError) as e:
        run(ca.require_device_presence(db, DEV, decision="approve", rows=_rows(), conversation_id="conv_83dy",
                                       challenge_id=ch.id))
    assert e.value.status_code == 428, e.value.detail
    assert e.value.body["reason"] == stepup.NOT_A_STEP_UP and e.value.body["step_up"]["challenge_id"] != ch.id
    assert ch.status == status


def test_control_a_decision_takes_its_own_prompt(monkeypatch):
    with_device(monkeypatch)
    db = FakeDB()
    ref = ca.action_ref_for("approve", ["apr_83dy"], "conv_83dy")
    ch = prompt(db, action_type=ca.ACTION_TYPE, action_ref=ref, mandate_id=None)
    out = run(ca.require_device_presence(db, DEV, decision="approve", rows=_rows(), conversation_id="conv_83dy",
                                         challenge_id=ch.id))
    assert out["method"] == "webauthn_uv" and out["challenge_id"] == ch.id and ch.status == "spent"


@pytest.mark.parametrize("status,method", ANSWERS)
def test_a_new_device_is_never_added_on_a_mandates_confirmation(monkeypatch, status, method):
    """device_approval: a mandate's confirmation of the same new device neither adds it, nor is answered as the waiting
    prompt, nor ends the registration as a denial would."""
    db = FakeDB()
    reg = types.SimpleNamespace(id="wreg_83dy", status="pending")
    ref = de.confirm_action_ref(reg.id, "Y3JlZC04M2R5")
    ch = prompt(db, action_type=de.CONFIRM_ACTION, action_ref=ref, status=status, method=method)
    ok, body, minted = run(de.device_approval(db, DEV, registration=reg, credential_id="Y3JlZC04M2R5",
                                              rp_id="localhost", confirm_challenge_id=ch.id))
    assert ok is False and minted is True and body["step_up"]["challenge_id"] != ch.id, body
    assert body["step_up"]["reason"] == stepup.NOT_A_STEP_UP and ch.status == status


def test_control_a_new_device_is_added_on_its_own_prompt():
    db = FakeDB()
    reg = types.SimpleNamespace(id="wreg_83dy", status="pending")
    ref = de.confirm_action_ref(reg.id, "Y3JlZC04M2R5")
    ch = prompt(db, action_type=de.CONFIRM_ACTION, action_ref=ref, mandate_id=None)
    assert run(de.device_approval(db, DEV, registration=reg, credential_id="Y3JlZC04M2R5", rp_id="localhost",
                                  confirm_challenge_id=ch.id)) == (True, None, False)
    assert ch.status == "spent"


def _hold_act(act):
    did = "did:theprotocol:test:held-83dy"
    facts = {"act": act, "verb": f"{act} it", "agent_did": did}
    return did, facts, fh.presence_ref(did, facts)


@pytest.mark.parametrize("act", ("place", "renew", "release", "escalate"))
@pytest.mark.parametrize("method", ("webauthn_uv", "totp"))
def test_an_act_on_a_funds_hold_never_takes_a_mandates_confirmation(monkeypatch, act, method):
    with_device(monkeypatch)
    monkeypatch.setenv(fh.PRESENCE_ENV, "enforce")
    db = FakeDB()
    did, facts, ref = _hold_act(act)
    ch = prompt(db, action_type=f"funds_hold.{act}", action_ref=ref, method=method)
    with pytest.raises(fh.FundsHoldError) as e:
        run(fh.presence(db, DEV, act=act, agent_did=did, facts=facts, challenge_id=ch.id))
    assert (e.value.status, e.value.code) == (428, "step_up_required"), e.value.body()
    assert e.value.extra["reason"] == stepup.NOT_A_STEP_UP and e.value.extra["step_up"]["challenge_id"] != ch.id
    assert ch.status == "approved"


def test_control_an_act_on_a_funds_hold_takes_its_own_prompt(monkeypatch):
    with_device(monkeypatch)
    monkeypatch.setenv(fh.PRESENCE_ENV, "enforce")
    db = FakeDB()
    did, facts, ref = _hold_act("release")
    ch = prompt(db, action_type="funds_hold.release", action_ref=ref, mandate_id=None)
    assert run(fh.presence(db, DEV, act="release", agent_did=did, facts=facts, challenge_id=ch.id)) == "device"
    assert ch.status == "spent"


LIFT_DID = "did:theprotocol:test:frozen-83dy"
LIFT_FACTS = {"act": "lift the owner's freeze", "agent_did": LIFT_DID, "freeze_id": 1, "placed_at": "2026-12-08T00:00:00Z"}


def _presence_heard(monkeypatch):
    """physical_presence.prove's surroundings: one phone enrolled (id 7) and a code set up, both older than any freeze;
    the posture's floor met; no push."""
    async def devices(db, dev, before):
        return {7: types.SimpleNamespace(id=7)}

    async def floor_ok(db, agent_did, method):
        return True, "none"

    async def cue(*a, **k):
        return None

    monkeypatch.setattr(pp, "devices_before", devices)
    monkeypatch.setattr(pp, "totp_before", lambda dev, before: True)
    monkeypatch.setattr(pp, "_floor_ok", floor_ok)
    monkeypatch.setattr(gp, "announce_challenge", cue)


def _lift_prompt(db, **kw):
    ch = prompt(db, action_type="agent.owner_lift", action_ref=pp.ref_for(LIFT_DID, LIFT_FACTS), **kw)
    ch.device_id = 7
    return ch


def _prove_lift(db, challenge_id):
    return run(pp.prove(db, DEV, agent_did=LIFT_DID, action_type="agent.owner_lift", facts=dict(LIFT_FACTS),
                        challenge_id=challenge_id, title="Lift your agent's freeze", message="Lift the freeze"))


@pytest.mark.parametrize("method,device_id", (("webauthn_uv", 7), ("webauthn_uv", 99), ("totp", None),
                                               ("webauthn", None)))
def test_a_persons_presence_never_takes_a_mandates_confirmation(monkeypatch, method, device_id):
    """physical_presence.prove (a permit that names a machine, an owner's freeze lifted): a mandate's confirmation of the
    same act is neither spent nor answered as the person's presence, whichever way it was answered (a phone enrolled or
    not, a code, a method that cannot be heard); a fresh step-up prompt is minted, saying why."""
    _presence_heard(monkeypatch)
    db = FakeDB()
    ch = _lift_prompt(db, method=method)
    ch.device_id = device_id
    with pytest.raises(pp.PresenceError) as e:
        _prove_lift(db, ch.id)
    assert (e.value.status, e.value.code) == (428, "step_up_required"), e.value.body()
    assert e.value.extra["reason"] == stepup.NOT_A_STEP_UP and e.value.extra["step_up"]["challenge_id"] != ch.id
    assert ch.status == "approved"


def test_control_a_persons_presence_takes_its_own_prompt(monkeypatch):
    _presence_heard(monkeypatch)
    db = FakeDB()
    ch = _lift_prompt(db, mandate_id=None)
    assert _prove_lift(db, ch.id) == ("webauthn_uv", 7)
    assert ch.status == "spent"


def test_the_predicate_is_the_prompts_kind():
    assert stepup.is_step_up_prompt(types.SimpleNamespace(mandate_id=None)) is True
    assert stepup.is_step_up_prompt(types.SimpleNamespace(mandate_id="lmd_1")) is False
    assert stepup.is_step_up_prompt(None) is False
    assert stepup.is_step_up_prompt({"id": "lch_1", "mandate_id": None}) is True
    assert stepup.is_step_up_prompt({"id": "lch_1", "mandate_id": "lmd_1"}) is False


def test_a_row_that_does_not_say_whether_it_has_a_mandate_is_not_a_step_up_prompt():
    """A row read without the column (a raw SELECT's row or mapping) or an object without the attribute: the question
    fails closed, so a consumer that forgot to read the column spends nothing."""
    from sqlalchemy import create_engine, text as sql
    engine = create_engine("sqlite://")
    with engine.connect() as c:
        row = c.execute(sql("SELECT 'lch_1' AS id, 'approved' AS status")).first()
        mapping = c.execute(sql("SELECT 'lch_1' AS id, 'approved' AS status")).mappings().first()
        with_the_column = c.execute(sql("SELECT 'lch_1' AS id, NULL AS mandate_id")).first()
        with_a_mandate = c.execute(sql("SELECT 'lch_1' AS id, 'lmd_1' AS mandate_id")).mappings().first()
    engine.dispose()
    assert stepup.is_step_up_prompt(row) is False
    assert stepup.is_step_up_prompt(mapping) is False
    assert stepup.is_step_up_prompt({"id": "lch_1", "status": "approved"}) is False
    assert stepup.is_step_up_prompt(types.SimpleNamespace(id="lch_1", status="approved")) is False
    assert stepup.is_step_up_prompt(with_the_column) is True                # control: the column, and it is empty
    assert stepup.is_step_up_prompt(with_a_mandate) is False


# Every function of the registry that reads or writes a prompt row and does not ask the predicate, with what it does
# instead. A function that spends, or answers with, a prompt it was handed asks is_step_up_prompt (or keeps the clause
# in its query); a new reader is named here only once it is clear it is no such consumer.
NOT_CONSUMERS = {
    ("background_tasks/liability_expiry.py", "_sweep_challenges"): "expires the waiting prompts of every kind",
    ("services/liability.py", "_question_waits_unopened"): "asks whether a question of the gate already waits unopened, before the phone rings",
    ("routers/admin_broadcast.py", "get_unread_notifications"): "counts the waiting prompts for the bell",
    ("routers/liability.py", "_streak_escalated_floor"): "reads a mandate's recent prompts for its posture",
    ("routers/liability.py", "raise_ceiling"): "makes the ceiling raise's prompt, under its mandate",
    ("routers/liability.py", "create_challenge"): "makes a mandate's confirmation (_refuse_a_step_up_shape first)",
    ("routers/liability.py", "pending_challenges"): "lists an account's waiting prompts to it",
    ("services/waiting.py", "_confirms"): "lists an account's waiting prompts to it, among everything that waits (91-IN)",
    ("routers/liability.py", "ack_challenge"): "records that a prompt was seen",
    ("routers/liability.py", "approve_challenge"): "records the person's answer to a prompt of either kind",
    ("routers/liability.py", "deny_challenge"): "records the person's decline",
    ("routers/liability.py", "_receipts"): "reads a mandate's evidence with the prompts it names, for the receipts view",
    ("services/device_enrollment.py", "issue_registration_challenge"): "makes a registration challenge, no mandate",
    ("services/device_enrollment.py", "prompt_cap"): "counts the prompts an account received",
    ("services/device_enrollment.py", "refuse_after_denial"): "ends a registration a person denied",
    ("services/device_enrollment.py", "check_typed_code"): "the approve route's check of a typed code",
    ("services/device_removal.py", "schedule"): "expires the prompts a scheduled removal ends",
    ("services/liability.py", "verify_presence_citation"): "spends a mandate's prompt for that mandate only",
    ("services/liability.py", "check_liability_gate"): "makes the gate's prompt, under its mandate",
    ("services/liability.py", "_hold_cited"): "holds the cited row for verify_presence_citation, which reads it next",
    ("services/liability.py", "_waiting_gate_prompt"): "finds the gate's own waiting prompt for one act, under its mandate",
    ("services/liability.py", "_gate_prompts_last_hour"): "counts the gate's prompts under one mandate",
    ("services/stepup.py", "mint_challenge"): "makes a step-up prompt, no mandate",
    ("services/stepup.py", "require_how"): "spends through consume_approved and reuses through pending_challenge",
    ("services/stepup.py", "_payload"): "describes a prompt already chosen",
}
CONSUMERS = {
    ("services/stepup.py", "consume_approved"), ("services/stepup.py", "pending_challenge"),
    ("services/stepup.py", "require_device"), ("services/funds_hold.py", "presence"),
    ("services/chat_approvals.py", "require_device_presence"), ("services/device_enrollment.py", "device_approval"),
    ("services/device_enrollment.py", "find_registration_challenge"),
    ("services/device_enrollment.py", "spend_registration_challenge"), ("services/physical_presence.py", "prove"),
}


def _literal_str(v):
    """A string literal, or literals joined with +; anything else is None."""
    if isinstance(v, ast.Constant) and isinstance(v.value, str):
        return v.value
    if isinstance(v, ast.BinOp) and isinstance(v.op, ast.Add):
        a, b = _literal_str(v.left), _literal_str(v.right)
        return a + b if a is not None and b is not None else None
    return None


def _module_strings(tree):
    """NAME -> its string, for every module-level assignment of a string to a name (an SQL text kept beside the
    function that runs it is read as part of that function)."""
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            target, value = node.targets[0].id, node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            target, value = node.target.id, node.value
        else:
            continue
        s = _literal_str(value)
        if s is not None:
            out[target] = s
    return out


def _code_strings(fn, strings):
    """Every string a function's code holds or names (a module-level string it uses by name included); its docstring
    is not code."""
    body = fn.body
    doc = body[0].value if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) else None
    for n in ast.walk(fn):
        if n is doc:
            continue
        if isinstance(n, ast.Constant) and isinstance(n.value, str):
            yield n.value
        elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id in strings:
            yield strings[n.id]


def _asks(node, strings=None):
    """The predicate, asked in code (a call of is_step_up_prompt), in a query built with SQLAlchemy
    (LiabilityChallenge.mandate_id.is_(None)) or in SQL text ("mandate_id IS NULL", in the function or in a module-level
    text it runs): never in a comment or a docstring."""
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            if _name(n) == "is_step_up_prompt":
                return True
            f = n.func
            if (isinstance(f, ast.Attribute) and f.attr == "is_" and isinstance(f.value, ast.Attribute)
                    and f.value.attr == "mandate_id" and n.args and isinstance(n.args[0], ast.Constant)
                    and n.args[0].value is None):
                return True
    return any(re.search(r"\bmandate_id IS NULL\b", s) for s in _code_strings(node, strings or {}))


def _reads_a_prompt(node, strings=None):
    for n in ast.walk(node):
        if isinstance(n, ast.Attribute) and n.attr == "LiabilityChallenge":
            return True
        if isinstance(n, ast.Name) and n.id == "LiabilityChallenge":
            return True
    return any(re.search(r"\bliability_challenges\b", s) for s in _code_strings(node, strings or {}))


def _readers_in(text):
    """{function name: does it ask} for every function of one module that reads a prompt row."""
    tree = ast.parse(text)
    strings = _module_strings(tree)
    return {fn.name: _asks(fn, strings) for fn in ast.walk(tree)
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and _reads_a_prompt(fn, strings)}


def _prompt_readers():
    out = {}
    for p in _py_files():
        text = p.read_text(encoding="utf-8")
        if "LiabilityChallenge" not in text and "liability_challenges" not in text:
            continue
        for name, asks in _readers_in(text).items():
            out[(p.relative_to(SRC).as_posix(), name)] = asks
    return out


def test_the_scan_reads_a_query_kept_beside_its_function_and_never_takes_a_docstring_for_the_predicate():
    found = _readers_in('''
_READ = "SELECT id, status FROM liability_challenges WHERE id = :c"
_ASKED = ("SELECT id, status FROM liability_challenges "
          "WHERE id = :c AND mandate_id IS NULL")
_TEXT: str = "SELECT count(*) FROM " + "liability_challenges"


async def reads_through_a_module_text(db, c):
    return await db.execute(text(_READ), {"c": c})


async def says_it_in_its_docstring_only(db, c):
    """mandate_id IS NULL"""
    return await db.execute(text("SELECT id FROM liability_challenges WHERE id = :c"), {"c": c})


async def asks_through_a_module_text(db, c):
    return await db.execute(text(_ASKED), {"c": c})


async def counts_through_a_joined_text(db):
    return await db.execute(text(_TEXT))


def reads_nothing():
    """liability_challenges"""
    return _ASKED_NOT
''')
    assert found == {"reads_through_a_module_text": False, "says_it_in_its_docstring_only": False,
                     "asks_through_a_module_text": True, "counts_through_a_joined_text": False}, found


def test_every_function_that_reads_a_prompt_asks_the_predicate_or_is_named_with_what_it_does():
    found = _prompt_readers()
    assert CONSUMERS <= set(found), sorted(CONSUMERS - set(found))          # the scan sees every consumer
    unasked = sorted(k for k in CONSUMERS if not found[k])
    assert not unasked, f"these spend or answer with a step-up prompt and do not ask is_step_up_prompt: {unasked}"
    unnamed = sorted(k for k, asks in found.items() if not asks and k not in NOT_CONSUMERS)
    assert not unnamed, ("a function reads a prompt row and does not ask stepup.is_step_up_prompt: let it ask, or name "
                         f"it in NOT_CONSUMERS with what it does instead: {unnamed}")
    stale = sorted(k for k in NOT_CONSUMERS if k not in found)
    assert not stale, f"named here, but no longer reading a prompt: {stale}"


# ── 3. a caller's facts ──────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("key", ("action", "decision", "titles", "artifact_sha256", "production_impact", "plan_steps",
                                 "amendment", "kind", "proposal_id", "proposal_title", "choice", "season_id",
                                 "season_title", "total_points", "weight", "registry", "code", "consequence", "devices",
                                 "account", "hold_id", "ceiling_new"))
def test_a_callers_facts_never_carry_a_step_up_prompts_key(route, key):
    st, detail = refused(route, "contracts.engage", facts={"note": "n", key: "x"})
    assert st == 422 and detail["error"] == "step_up_fact_keys" and detail["keys"] == [key], detail
    assert not made(route) and not route.sql


def test_a_mandates_prompt_never_shows_a_decision_on_approval_requests(route):
    st, detail = refused(route, "contracts.engage", facts={"action": "chat.approval", "decision": "approve",
                                                           "titles": ["Deploy to production"], "production_impact": True})
    assert st == 422 and detail["keys"] == ["action", "decision", "production_impact", "titles"], detail


def _canonical():
    """The keys the create route writes itself (services/liability.build_facts_v2) and the four a caller hands it."""
    facts, err = liab.build_facts_v2(verb="contracts.engage", action_ref="r", mandate_id="m", agent_did="did:a",
                                     amount="1", currency="ECU", counterparty_did=None, counterparty_home_registry="h",
                                     auto_stepped_up=False, extra={})
    assert facts is not None, err
    return set(facts) | {"amount", "currency", "counterparty_did", "counterparty_home_registry"}


RENDERERS = ("components/cockpit/presentation.ts", "components/cockpit/DecisionQueue.vue",
             "components/membership/StepUpConfirm.vue", "views/PocketApprovals.vue",
             "composables/useThisDeviceApproval.ts", "services/cockpit/deviceEnrol.ts", "services/chat/approvalPlans.ts",
             "components/chat/ChallengeActs.vue")


def _keys_shown():
    """Every facts key the console's prompt renderers read, and the names presentation.ts gives its lines."""
    keys, lines = set(), set()
    for rel in RENDERERS:
        text = (CONSOLE / rel).read_text(encoding="utf-8")
        keys |= set(re.findall(r"facts\??\.([A-Za-z_][A-Za-z0-9_]*)", text))
        keys |= set(re.findall(r"facts\??\[['\"]([A-Za-z0-9_]+)['\"]\]", text))
        keys |= set(re.findall(r"'([A-Za-z0-9_]+)' in facts", text))
        lines |= set(re.findall(r"push\('([a-z_]+)'", text))
    return keys, lines


def _keys_written():
    """Every key a step-up rail writes into its prompt's facts: its facts builders, run; and the dict literals each rail
    hands the step-up module (directly, or through a name it assigned), the device registration's, and the ceiling
    raise's own lines."""
    keys = set()
    row = types.SimpleNamespace(id="apr_1", title="t", artifact_sha256="ab" * 32, production_impact=True, is_plan=True,
                                facts={"steps": [{"step": 1, "label": "l", "kind": "k", "production": True,
                                                  "artifact_sha256": "cd" * 32}]})
    keys |= set(ca.challenge_facts("approve", [row], "conv", extra=ca.current_plan_steps_facts(row, [])))
    single = types.SimpleNamespace(id="apr_2", title="t", artifact_sha256="ab" * 32, production_impact=True, is_plan=False,
                                   facts={"act_facts": {"does": ["d"], "way_back": "None"}})     # 91-CA: an act that states facts
    keys |= set(ca.challenge_facts("approve", [single], "conv"))
    am = types.SimpleNamespace(id="am_1", step=1, old_label="o", old_sha256="ef" * 32, new_label="n", new_sha256="12" * 32)
    keys |= set(ca.amendment_challenge_facts(am))
    keys |= set(fh.place_facts("did:a", "did:p", next(iter(fh.DURATION)), Decimal("5"), "r", True))
    hold_extras = {kw.arg for _p, _fn, call in _calls({"hold_facts"}) for kw in call.keywords if kw.arg}
    assert {"lasts_hours", "release_reason", "max_amount"} <= hold_extras, hold_extras
    hold = types.SimpleNamespace(teg_hold_id="fh_1", agent_did="did:a", purse_did="did:p", amount=Decimal("5"))
    for act in ("renew", "release", "escalate"):
        keys |= set(fh.hold_facts(act, hold, **{k: Decimal("1") for k in hold_extras}))
    keys |= set(gp.vote_facts(proposal_id=1, title="t", in_favor=True, points=10))
    keys |= set(de._device_facts("Y3JlZA", "localhost"))

    def literal(v, assigned):
        if isinstance(v, ast.Dict):
            return {k.value for k in v.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}
        if isinstance(v, ast.Name):
            return assigned.get(v.id, set())
        return set()
    for _p, fn, call in _calls(STEP_UP_ENTRIES | {"LiabilityChallenge", "build_facts_v2"}):
        name = _name(call)
        if name == "LiabilityChallenge" and fn.name != "issue_registration_challenge":
            continue                     # the mandate prompts' rows: their facts are the canonical builder's
        if name == "build_facts_v2" and fn.name != "raise_ceiling":
            continue
        assigned = {}
        for n in ast.walk(fn):
            if isinstance(n, ast.Assign) and isinstance(n.value, ast.Dict):
                for t in n.targets:
                    if isinstance(t, ast.Name):
                        assigned.setdefault(t.id, set()).update(literal(n.value, {}))
        for kw in call.keywords:
            if kw.arg in ("facts", "extra_facts") or (name == "build_facts_v2" and kw.arg == "extra"):
                keys |= literal(kw.value, assigned)
    return keys


def test_the_refused_keys_are_every_key_a_step_up_prompt_shows_or_carries_and_nothing_else():
    canonical = _canonical()
    shown, lines = _keys_shown()
    written = _keys_written()
    # the reads see the renderers and the rails (a scan that found nothing would pass the checks below)
    assert {"decision", "titles", "proposal_title", "choice", "code", "plan_steps"} <= shown, sorted(shown)
    assert {"account", "devices", "agent_name", "allocation_digest", "device", "when", "ceiling_new", "scope",
            "release_reason", "max_amount", "plan_steps", "amendment", "site"} <= written, sorted(written)
    refused_keys = set(stepup.STEP_UP_FACT_KEYS)
    assert not refused_keys & canonical, sorted(refused_keys & canonical)         # a caller's amount stays its own
    missing = sorted((shown | written) - canonical - refused_keys)
    assert not missing, f"a step-up prompt shows or carries these, and a caller may still set them: {missing}"
    extra = sorted(refused_keys - shown - written - lines)
    assert not extra, f"refused, but no step-up prompt shows or carries them: {extra}"


def test_control_a_callers_own_facts_stay(route):
    facts = {"note": "a line of the caller's", "amount": "3", "currency": "ECU", "counterparty_did": "did:theprotocol:x",
             "counterparty_home_registry": "eu.theprotocol.cloud", "invoice": "INV-7"}
    out = create(route, "a2a.pay", facts=facts)
    (ch,) = made(route)
    assert {k: ch.facts.get(k) for k in facts} == facts and out["facts"] == ch.facts
