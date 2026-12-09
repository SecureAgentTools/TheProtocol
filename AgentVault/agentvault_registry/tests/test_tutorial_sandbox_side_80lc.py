"""V0681 80-LC: the sandbox side of the tutorial sessions: only a sandbox, only for the tester proxy key; an account of the person's
own (non-admin, verified, agents unlisted, a password nobody holds, a daily cap on new ones); operator acts bound to that account.
    python3 -m pytest agentvault_registry/tests/test_tutorial_sandbox_side_80lc.py -q
"""
import asyncio
import types

import pytest

from agentvault_registry.routers import tutorial_sessions as tsr
from agentvault_registry.services import tutorial_session as ts
from agentvault_registry.core import api_test_proxy_key as pk
from agentvault_registry import security

KEY = "k" * 48
PERSON = ts.person_ref(KEY, "eu.example", 6)


class Result:
    def __init__(self, v):
        self.v = v

    def scalar_one_or_none(self):
        return self.v

    def scalar_one(self):
        return self.v


class FakeDB:
    def __init__(self, answers):
        self.answers = list(answers)
        self.added = []

    async def execute(self, stmt):
        return Result(self.answers.pop(0) if self.answers else None)

    def add(self, obj):
        obj.id = 900 + len(self.added)
        obj.token_version = 0
        self.added.append(obj)

    async def commit(self):
        pass

    async def refresh(self, obj):
        pass


def req(key=KEY):
    return types.SimpleNamespace(headers={"X-Internal-Key": key} if key else {})


@pytest.fixture
def sandbox(monkeypatch):
    import agentvault_registry.background_tasks.agent_card_pullsync as pull
    monkeypatch.setattr(pull, "_is_sandbox_mode", lambda: True)
    monkeypatch.setattr(pk, "configured_key", lambda: KEY)
    monkeypatch.setattr(security, "hash_password", lambda p: "hashed")
    monkeypatch.setattr(tsr, "_card_facts", lambda: {"registry_name": "Sandbox Alpha", "public_url": "https://sandbox-a.example"})


def test_not_a_sandbox_answers_not_found(monkeypatch):
    import agentvault_registry.background_tasks.agent_card_pullsync as pull
    monkeypatch.setattr(pull, "_is_sandbox_mode", lambda: False)
    monkeypatch.setattr(pk, "configured_key", lambda: KEY)
    with pytest.raises(tsr.HTTPException) as e:
        asyncio.run(tsr.person_session(req(), {"person": PERSON}, db=FakeDB([])))
    assert e.value.status_code == 404


@pytest.mark.parametrize("key", [None, "wrong-" + "x" * 40])
def test_only_the_proxy_key_opens_it(sandbox, key):
    with pytest.raises(tsr.HTTPException) as e:
        asyncio.run(tsr.person_session(req(key), {"person": PERSON}, db=FakeDB([])))
    assert e.value.status_code == 401


def test_the_first_session_makes_an_account_of_the_persons_own(sandbox):
    db = FakeDB([None, 0])          # no account yet; none made today
    out = asyncio.run(tsr.person_session(req(), {"person": PERSON}, db=db))
    dev = db.added[0]
    assert dev.email == ts.tutorial_email(PERSON) and dev.is_admin is False and dev.is_verified is True
    assert dev.agents_unlisted_by_default is True and dev.hashed_password == "hashed"
    assert out["expires_in"] == 3600 and out["registry_name"] == "Sandbox Alpha"
    payload = security.jwt.decode(out["access_token"], security.SECRET_KEY, algorithms=[security.ALGORITHM])
    assert payload["sub"] == str(dev.id)
    assert "password" not in out and "recovery_keys" not in out


def test_a_later_session_reuses_the_account(sandbox):
    mine = types.SimpleNamespace(id=77, email=ts.tutorial_email(PERSON), is_admin=False, token_version=3,
                                 __table__=types.SimpleNamespace(columns=[]))
    db = FakeDB([mine])
    out = asyncio.run(tsr.person_session(req(), {"person": PERSON}, db=db))
    assert db.added == []
    assert security.jwt.decode(out["access_token"], security.SECRET_KEY, algorithms=[security.ALGORITHM])["tv"] == 3


def test_new_accounts_are_capped_per_day(sandbox, monkeypatch):
    monkeypatch.setattr(tsr, "ACCOUNTS_PER_DAY", 5)
    with pytest.raises(tsr.HTTPException) as e:
        asyncio.run(tsr.person_session(req(), {"person": PERSON}, db=FakeDB([None, 5])))
    assert e.value.status_code == 429


def test_an_account_holding_an_admin_flag_gets_no_session(sandbox):
    flagged = types.SimpleNamespace(id=78, is_admin=True, token_version=0, __table__=types.SimpleNamespace(columns=[]))
    with pytest.raises(tsr.HTTPException) as e:
        asyncio.run(tsr.person_session(req(), {"person": PERSON}, db=FakeDB([flagged])))
    assert e.value.status_code == 409


def test_a_person_reference_that_is_not_one_is_refused(sandbox):
    with pytest.raises(tsr.HTTPException) as e:
        asyncio.run(tsr.person_session(req(), {"person": "6"}, db=FakeDB([])))
    assert e.value.status_code == 400


# ── operator acts ─────────────────────────────────────────────────────────────────────────────────────────────────────────

class Redis:
    def __init__(self):
        self.d = {}

    async def get(self, k):
        return self.d.get(k)

    async def incrbyfloat(self, k, v):
        self.d[k] = float(self.d.get(k, 0)) + v

    async def expire(self, k, s):
        pass

    async def set(self, k, v, nx=False, ex=None):
        if nx and k in self.d:
            return None
        self.d[k] = v
        return True

    async def delete(self, k):
        self.d.pop(k, None)


@pytest.fixture
def acts(sandbox, monkeypatch):
    me = types.SimpleNamespace(id=77)
    redis = Redis()

    async def _r():
        return redis

    async def _account(db, person, make):
        return me
    monkeypatch.setattr(tsr, "_redis", _r)
    monkeypatch.setattr(tsr, "_account", _account)
    return me, redis


def _act(act, args):
    return asyncio.run(tsr.operator_act(req(), {"person": PERSON, "act": act, "args": args}, db=FakeDB([])))


def test_funding_goes_only_to_an_agent_of_ones_own(acts, monkeypatch):
    async def owned(db, dev, did):
        return did == "did:theprotocol:mine"
    monkeypatch.setattr(tsr, "_owned", owned)
    with pytest.raises(tsr.HTTPException) as e:
        _act("fund-agent", {"target_agent_did": "did:theprotocol:someone-elses", "amount": "10"})
    assert e.value.status_code == 403


@pytest.fixture
def fund_calls(acts, monkeypatch):
    """The treasury rail replaced by a recorder; every agent is the person's own."""
    called = []

    async def owned(db, dev, did):
        return True

    async def fund(db, request, actor_label, idempotency_key=None):
        called.append((request.target_agent_did, request.amount, request.reason, request.reference_id, idempotency_key))
        return {"ok": True}
    import agentvault_registry.routers.teg_integration as tegi
    monkeypatch.setattr(tsr, "_owned", owned)
    monkeypatch.setattr(tegi, "_fund_agent_from_treasury_internal", fund)
    return called


def _fund(amount, did="did:theprotocol:mine", ref="tutorial-step", person=None):
    body = {"target_agent_did": did, "amount": str(amount), "reference_id": ref}
    return asyncio.run(tsr.operator_act(req(), {"person": person or PERSON, "act": "fund-agent", "args": body}, db=FakeDB([])))


def test_funding_is_capped_per_call_and_per_day(fund_calls):
    """80-LC2: a call up to the tracks' largest fund step, a person's day up to about two full walks."""
    with pytest.raises(tsr.HTTPException) as e:
        _fund(tsr.FUND_CAP_PER_CALL + 1)
    assert e.value.status_code == 400
    for i in range(4):
        _fund(tsr.FUND_CAP_PER_CALL, ref=f"step-{i}")
    with pytest.raises(tsr.HTTPException) as e:
        _fund(1, ref="one-more")
    assert e.value.status_code == 429 and "a day per person" in e.value.detail
    assert len(fund_calls) == 4 and all(c[2] == "tutorial_grant" for c in fund_calls)


def test_the_same_step_retried_pays_once_and_counts_once(fund_calls, acts):
    """test_treasury_fund_idempotency's rule: the payment carries a key per person, agent and step; a retry sends the same key
    (the rail answers it with the first payment) and the day's count is taken once."""
    me, redis = acts
    _fund(500, ref="tutorial-rep-fund-sender")
    _fund(500, ref="tutorial-rep-fund-sender")
    keys = [c[4] for c in fund_calls]
    assert len(keys) == 2 and keys[0] == keys[1] and keys[0].startswith("tutorial-fund-")
    assert fund_calls[0][3] == fund_calls[1][3] == f"tutorial:{PERSON[:12]}:tutorial-rep-fund-sender"
    today = tsr.datetime.date.today().isoformat()
    assert redis.d[f"tutorial:fund:{PERSON}:{today}"] == 500.0 and redis.d[f"tutorial:fund:all:{today}"] == 500.0


def test_control_another_step_agent_or_person_is_another_payment(fund_calls):
    _fund(10, ref="tutorial-rep-fund-sender")
    _fund(10, ref="tutorial-rep-fund-receiver")
    _fund(10, did="did:theprotocol:mine-2", ref="tutorial-rep-fund-sender")
    _fund(10, ref="tutorial-rep-fund-sender", person="b" * 32)
    assert len({c[4] for c in fund_calls}) == 4


def test_a_failed_payment_releases_its_step(acts, monkeypatch):
    """A payment the rail refused is no payment: its key is freed and nothing is counted, so the step can be tried again."""
    me, redis = acts

    async def owned(db, dev, did):
        return True
    seen = []

    async def fund(db, request, actor_label, idempotency_key=None):
        seen.append(idempotency_key)
        if len(seen) == 1:
            raise RuntimeError("the treasury did not answer")
        return {"ok": True}
    import agentvault_registry.routers.teg_integration as tegi
    monkeypatch.setattr(tsr, "_owned", owned)
    monkeypatch.setattr(tegi, "_fund_agent_from_treasury_internal", fund)
    with pytest.raises(RuntimeError):
        _fund(100)
    today = tsr.datetime.date.today().isoformat()
    assert f"tutorial:fund:{PERSON}:{today}" not in redis.d and not any(k.startswith("tutorial:fundkey:") for k in redis.d)
    _fund(100)
    assert seen[0] == seen[1] and redis.d[f"tutorial:fund:{PERSON}:{today}"] == 100.0


def test_all_tutorial_accounts_together_stop_at_the_global_cap(fund_calls, monkeypatch):
    """80-LC2: every tutorial account of the day together stops at FUND_CAP_GLOBAL_PER_DAY, so new accounts cannot drain the
    sandbox's treasury; the refusal says it is the sandbox's day, not the person's."""
    monkeypatch.setattr(tsr, "FUND_CAP_GLOBAL_PER_DAY", 1500.0)
    _fund(1000, person="c" * 32)
    with pytest.raises(tsr.HTTPException) as e:
        _fund(1000, person="d" * 32)
    assert e.value.status_code == 429 and "for today is spent on this sandbox" in e.value.detail
    _fund(500, person="d" * 32)
    assert [c[1] for c in fund_calls] == ["1000.0", "500.0"]


def test_the_global_cap_is_about_one_percent_of_the_treasury_or_less():
    """Sized against Sandbox Alpha's treasury (143,479,622 units, read 2026-12-01 01:54Z): at most about 1 % a day."""
    assert tsr.FUND_CAP_GLOBAL_PER_DAY <= 0.01 * 143_479_622


def _track_fund_steps():
    """Every fund step of the tutorial tracks: (file, amount). The literal amounts, and the guild track's agentSteps(...) calls
    whose fourth argument is the amount."""
    import glob
    import os
    import re
    here = os.path.dirname(os.path.abspath(__file__))
    tracks = None
    for root in (os.path.join(here, "..", "src"), "/w/src", "/app/src"):
        cand = os.path.join(root, "agentvault_registry", "static", "new_registry_frontend", "src", "views", "Tutorials", "data")
        if os.path.isdir(cand):
            tracks = cand
            break
    assert tracks, "the tutorial track files are not where the registry's source keeps them: this check would pass by not looking"
    out = []
    for f in sorted(glob.glob(os.path.join(tracks, "*.track.ts"))):
        src = open(f, encoding="utf-8").read()
        for m in re.finditer(r"path:\s*'/teg/treasury/fund-agent'", src):
            seg = src[m.end(): m.end() + 900]
            lit = re.search(r"amount:\s*'([0-9.]+)'", seg)
            if lit:
                out.append((os.path.basename(f), float(lit.group(1))))
            elif re.search(r"amount:\s*fund\b", seg):
                for call in re.finditer(r"agentSteps\(\s*'[^']*',\s*'[^']*',\s*'[^']*',\s*'([0-9.]+)'", src):
                    out.append((os.path.basename(f), float(call.group(1))))
            else:
                raise AssertionError(f"{os.path.basename(f)}: a fund step whose amount this check cannot read")
    return out


def test_every_tracks_fund_step_fits_the_caps():
    """Red on 6073f7fd5: the caps were 1,000 a call and 5,000 a day while the tracks fund up to 50,000 in one step."""
    steps = _track_fund_steps()
    assert len(steps) >= 18, steps
    over = [s for s in steps if s[1] > tsr.FUND_CAP_PER_CALL]
    assert not over, f"fund steps above the per-call cap {tsr.FUND_CAP_PER_CALL}: {over}"
    total = sum(a for _, a in steps)
    assert total <= tsr.FUND_CAP_PER_DAY, f"one walk of every track funds {total}, above a person's day ({tsr.FUND_CAP_PER_DAY})"
    assert total <= tsr.FUND_CAP_GLOBAL_PER_DAY


def test_a_ruling_only_on_ones_own_dispute(acts, monkeypatch):
    import agentvault_registry.crud.crud_disputes as cd

    async def get(db, i):
        return types.SimpleNamespace(complainant_did="did:a", defendant_did="did:b")

    async def owned(db, dev, did):
        return False
    monkeypatch.setattr(cd, "get_dispute_by_id", get)
    monkeypatch.setattr(tsr, "_owned", owned)
    with pytest.raises(tsr.HTTPException) as e:
        _act("dispute-ruling", {"dispute_id": "5", "ruling": "DISMISSED"})
    assert e.value.status_code == 403


def test_a_listing_approval_only_for_ones_own_listing(acts, monkeypatch):
    other = types.SimpleNamespace(symbol="ABC123", created_by_dev=1)
    with pytest.raises(tsr.HTTPException) as e:
        asyncio.run(tsr.operator_act(req(), {"person": PERSON, "act": "listing-approve", "args": {"listing_ref": "ABC123"}},
                                     db=FakeDB([other])))
    assert e.value.status_code == 403


def test_any_other_act_is_refused(acts):
    with pytest.raises(tsr.HTTPException) as e:
        _act("mint", {"amount": "1000000"})
    assert e.value.status_code == 400


# ── the real ownership check (80-LC's walk on V0681, 2026-12-01) ─────────────────────────────────────────────────────────
# Every test above replaces _owned with a stub, so the real function never ran: it read Agent.developer_id, which does not
# exist (the owner column is creator_developer_id), and every fund step and the dispute ruling answered 500 on both
# sandboxes. These run the real _owned against a real models.Agent row.

def _agent(did, owner):
    from agentvault_registry import models
    return models.Agent(did=did, creator_developer_id=owner)


def test_owned_reads_the_agents_real_owner_column():
    me, other = types.SimpleNamespace(id=77), types.SimpleNamespace(id=78)
    assert asyncio.run(tsr._owned(FakeDB([_agent("did:theprotocol:mine", 77)]), me, "did:theprotocol:mine")) is True
    assert asyncio.run(tsr._owned(FakeDB([_agent("did:theprotocol:theirs", 78)]), me, "did:theprotocol:theirs")) is False
    assert asyncio.run(tsr._owned(FakeDB([None]), other, "did:theprotocol:nobody")) is False


def test_a_fund_step_reaches_the_treasury_through_the_real_ownership_check(acts, monkeypatch):
    me, redis = acts
    called = []

    async def fund(db, request, actor_label, idempotency_key=None):
        called.append((request.target_agent_did, idempotency_key))
        return {"ok": True}
    import agentvault_registry.routers.teg_integration as tegi
    monkeypatch.setattr(tegi, "_fund_agent_from_treasury_internal", fund)
    body = {"person": PERSON, "act": "fund-agent",
            "args": {"target_agent_did": "did:theprotocol:mine", "amount": "500", "reference_id": "tutorial-fund-001"}}
    out = asyncio.run(tsr.operator_act(req(), body, db=FakeDB([_agent("did:theprotocol:mine", me.id)])))
    assert out == {"ok": True} and called and called[0][0] == "did:theprotocol:mine"
    with pytest.raises(tsr.HTTPException) as e:
        asyncio.run(tsr.operator_act(req(), dict(body, args=dict(body["args"], target_agent_did="did:theprotocol:theirs")),
                                     db=FakeDB([_agent("did:theprotocol:theirs", me.id + 1)])))
    assert e.value.status_code == 403 and len(called) == 1
