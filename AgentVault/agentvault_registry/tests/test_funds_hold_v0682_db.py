"""V0682 82-FH: the funds hold, the registry's half (services/funds_hold), on a REAL Postgres.

The TEG holds the money (its own suite: agentvault_teg_layer_mvp/tests/test_funds_hold_v0682.py). The registry keeps the
act behind each hold and stops the payouts the TEG cannot see. Driven here through the service and route functions, the
TEG's hold routes answered by an emulation that keeps their contract (core/error_handling's refusal shape: the code in
`message`), the owner's notice, webhook, push and the phone's cue by recorders:

- placing: the TEG first, then the record and its act; an admin's hold covers the whole account for 7 days, a claim's
  the claimed amount for 72 hours; the act id carries the registry's mark and a repeated act answers the hold it placed;
  a record that fails releases the TEG hold it placed; a wallet-less spawned agent's hold lands on the purse it spends;
- presence (D2 with the split): placing takes a code or the phone, ending and escalating the phone's fingerprint; a code
  proves presence once; an API key never stands for a person; an approval binds the act the person saw;
- the owner is told at once with the statement of reasons (notice and webhook), an event per act and never a unit moved;
- ending: the record first and the TEG last, resent by the worker until the TEG confirms; an end the TEG already knows
  counts as confirmed; expiry is the worker's act, never a read's; the end alert goes out once per term;
- what waits (D4b C): a payout of value the held account set aside waits under an admin's hold, completes under a claim's
  hold of a stated amount, goes through when paid to the held account itself, is counted and let through in shadow;
  deletion waits (F21); a bond paid to another account waits, a bond paid to the agent itself does not; the resting buy
  orders are cancelled;
- the slash drain names the escalation recorded on the hold;
- no reinstate lever touches a hold, and ending a hold never reinstates.

RED on v0682/cut (1e06f3f1c): there is no services/funds_hold (ImportError). Every new mode is off by default.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

DB = os.environ.get("DISPUTES_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set DISPUTES_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

HOLDS = "/api/v1/admin/funds-holds"
REASON = "Payments to six new accounts within an hour, each just under the review limit."


class FakeTEG:
    """The TEG's hold routes (api/v1/endpoints_funds_hold.py) as the registry sees them: a hold per act id, a release
    answered from its record when repeated, its refusals shaped as core/error_handling shapes them (the code in
    `message`). `fail[path_part]` holds one-shot answers that come first. Records every call."""

    def __init__(self):
        self.calls, self.holds, self.by_act, self.fail, self.n = [], {}, {}, {}, 0

    @staticmethod
    def _refuse(status, code, message):
        return status, {"error_code": "VALIDATION_INVALID_INPUT", "message": f"{code}: {message}"}

    async def __call__(self, method, path, body=None):
        self.calls.append((method, path, dict(body or {})))
        for part, answers in self.fail.items():
            if part in path and answers:
                return answers.pop(0)
        now = datetime.now(timezone.utc).isoformat()
        one = re.fullmatch(HOLDS + r"/([^/?]+)", path)
        if method == "GET" and one:                 # V0683 83-FE: one hold by its id, with its escalations
            h = self.holds.get(one.group(1))
            if h is None:
                return self._refuse(404, "funds_hold_not_found", f"no hold {one.group(1)}")
            return 200, {**h, "escalations": [dict(e) for e in h["escalations"]]}
        if method == "GET" and path.startswith(HOLDS):
            return 200, [dict(h) for h in self.holds.values()]
        if method == "POST" and path == HOLDS:
            if body["act_id"] in self.by_act:
                return 200, {**self.holds[self.by_act[body["act_id"]]], "replay": True}
            self.n += 1
            hid = f"fh_test{self.n:04d}"
            self.holds[hid] = {"hold_id": hid, "agent_id": body["agent_id"], "amount": body["amount"],
                               "whole_account": body["amount"] is None, "source": body["source"], "mode": body["mode"],
                               "act_id": body["act_id"], "placed_at": now, "expires_at": body["expires_at"],
                               "released_at": None, "release_reason": None, "active": True, "teg_mode": "enforce",
                               "escalations": []}
            self.by_act[body["act_id"]] = hid
            return 200, dict(self.holds[hid])
        m = re.fullmatch(HOLDS + r"/([^/]+)/(renew|release|escalate)", path)
        if method == "POST" and m:
            hid, act = m.groups()
            h = self.holds.get(hid)
            if h is None:
                return self._refuse(404, "funds_hold_not_found", f"no hold {hid}")
            if act == "release":
                if h["released_at"]:
                    if h.get("release_act_id") == body["act_id"]:
                        return 200, {**h, "replay": True}
                    return self._refuse(409, "funds_hold_released", f"{hid} was released at {h['released_at']}")
                h.update(released_at=now, release_reason=body["reason"], active=False, release_act_id=body["act_id"])
                return 200, dict(h)
            if h["released_at"]:
                return self._refuse(409, "funds_hold_released", f"{hid} was released at {h['released_at']}")
            if act == "renew":
                h["expires_at"] = body["expires_at"]
                return 200, dict(h)
            h["escalations"].append(dict(body))
            return 200, {"escalation_id": body["escalation_id"], "hold_id": hid, "max_amount": body["max_amount"],
                         "used_amount": "0"}
        return 404, {"detail": "Not Found"}

    def acts(self, kind):
        return [c for c in self.calls if c[0] == "POST" and (c[1] == HOLDS if kind == "place" else c[1].endswith("/" + kind))]

    def not_hold_calls(self):
        return [c for c in self.calls if not c[1].startswith(HOLDS)]


class FakeRedis:
    def __init__(self):
        self.d = {}

    async def get(self, k):
        return self.d.get(k)

    async def incr(self, k):
        self.d[k] = int(self.d.get(k) or 0) + 1
        return self.d[k]

    async def expire(self, k, s):
        return True

    async def set(self, k, v, nx=False, ex=None):
        if nx and k in self.d:
            return None
        self.d[k] = v
        return True

    async def delete(self, k):
        self.d.pop(k, None)
        return 1


@pytest.fixture
async def world(monkeypatch):
    from agentvault_registry.models import Base
    from agentvault_registry.services import funds_hold as fh
    from tests._doubles import StrictEmitter
    engine = create_async_engine(DB, pool_size=4)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    monkeypatch.setenv("FUNDS_HOLD_MODE", "enforce")
    monkeypatch.setenv("FUNDS_HOLD_PRESENCE", "enforce")
    monkeypatch.setenv("FRAME_CURRENCY", "ECU")
    monkeypatch.delenv("SPAWN_WALLET_ANCHOR_MODE", raising=False)
    emitter = StrictEmitter()
    monkeypatch.setattr("agentvault_registry.event_emitter.get_event_emitter", lambda: emitter)
    teg = FakeTEG()
    monkeypatch.setattr(fh, "_teg", teg)
    w = SimpleNamespace(teg=teg, emitter=emitter, notices=[], hooks=[], cues=[], alerts=[], calls=[], redis=FakeRedis())

    async def notify_owners(key, dids, **kw):
        w.notices.append((key, tuple(dids), kw))
        return 1

    async def hook(event, payload, dids, **kw):
        w.hooks.append((event, payload, tuple(dids)))

    async def cue(developer_id, challenge_id, **kw):
        w.cues.append((developer_id, challenge_id, kw))

    async def notify(key, people, **kw):
        w.alerts.append((key, tuple(people), kw))

    async def audience(kind):
        return [4242]

    async def redis():
        return w.redis

    monkeypatch.setattr("agentvault_registry.background_tasks.push_notify.notify_agent_owners", notify_owners)
    monkeypatch.setattr("agentvault_registry.background_tasks.push_notify.notify", notify)
    monkeypatch.setattr("agentvault_registry.background_tasks.push_notify.resolve_audience_developer_ids", audience)
    monkeypatch.setattr("agentvault_registry.background_tasks.reactor_helpers.dispatch_webhook_for_agents", hook)
    monkeypatch.setattr("agentvault_registry.services.governance_presence.announce_challenge", cue)
    monkeypatch.setattr("agentvault_registry.background_tasks.leader.get_redis", redis)
    monkeypatch.setattr("agentvault_registry.services.liability.verify_totp_for_dev", lambda dev, code: code == "123456")
    # the suspension levers' far ends (as tests/test_suspend_every_lever_v0682_db.py records them)
    from agentvault_registry.services import coordinated_suspension as cs

    async def teg_suspend(did, reason, duration_hours=8760):
        w.calls.append(("teg_suspend", did))
        return True

    async def teg_reinstate(did):
        w.calls.append(("teg_reinstate", did))
        return True

    async def cross_teg(did, blocked, reason=""):
        w.calls.append(("cross_teg_block" if blocked else "cross_teg_unblock", did))
        return True

    async def card_patch(*a, **k):
        return None

    monkeypatch.setattr(cs, "_teg_suspend", teg_suspend)
    monkeypatch.setattr(cs, "_teg_reinstate", teg_reinstate)
    monkeypatch.setattr(cs, "_cross_teg_set_block", cross_teg)
    # 89-MT14: agent_mtls and revocation_drill bind the agent_spire names by import; imported before the stand-ins go in,
    # neither keeps one after this test (test_spire_stand_ins_leave_nothing_89mt14)
    from agentvault_registry.background_tasks import revocation_drill as _binds_spire_a  # noqa: F401
    from agentvault_registry.routers import agent_mtls as _binds_spire_b  # noqa: F401
    monkeypatch.setattr("agentvault_registry.services.agent_spire.delete_agent_spire_entry", lambda did: None)
    monkeypatch.setattr("agentvault_registry.services.agent_spire.register_agent_spire_entry",
                        lambda did: f"spiffe://test.local/agent/{did.rsplit(':', 1)[-1]}")
    monkeypatch.setattr("agentvault_registry.routers.agent_mtls._patch_agent_card_mtls", card_patch)
    w.maker = async_sessionmaker(engine, expire_on_commit=False)
    w.fh = fh
    yield w
    await engine.dispose()


async def _settle_tasks():
    for _ in range(3):
        await asyncio.sleep(0)


async def _seed(w, *, totp=True, device=True, owner_agents=1):
    """An owner with `owner_agents` agents (the first is the one acts name), and an admin with the enforcement flag
    whose second factors are a TOTP secret and/or an enrolled phone."""
    from agentvault_registry.models import Agent, DevicePushRegistration, Developer
    async with w.maker() as s:
        tag = uuid.uuid4().hex[:8]
        owner = Developer(name=f"owner-{tag}", email=f"o{tag}@test.local", hashed_password="x", is_verified=True)
        admin = Developer(name=f"admin-{tag}", email=f"a{tag}@test.local", hashed_password="x", is_verified=True,
                          is_admin=True, two_fa_enabled=totp, totp_secret="enc-secret" if totp else None)
        s.add_all([owner, admin])
        await s.flush()
        dids = []
        for i in range(owner_agents):
            did = f"did:theprotocol:test:agent-{uuid.uuid4().hex[:8]}"
            s.add(Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x",
                        creator_developer_id=owner.id, status="active", enforcement_status="active"))
            dids.append(did)
        if device:
            s.add(DevicePushRegistration(developer_id=admin.id, platform="android", rail="ntfy", target=f"t-{admin.id}",
                                         webauthn_public_key="cose-key"))
        await s.commit()
        return SimpleNamespace(did=dids[0], dids=dids, owner_id=owner.id, admin_id=admin.id)


async def _get(s, model, **by):
    return (await s.execute(select(model).filter_by(**by))).scalar_one()


async def _place(w, ids, *, source="admin", amount=None, act_id=None, did=None, presence="totp", reason=REASON):
    from agentvault_registry.models import Agent, Developer
    async with w.maker() as s:
        agent = await _get(s, Agent, did=did or ids.did)
        admin = await s.get(Developer, ids.admin_id)
        return await w.fh.place(s, admin, agent, source=source, amount=amount, reason=reason, presence_method=presence,
                                act_id=act_id)


async def _hold_row(w, hold_id):
    from agentvault_registry.models import AgentFundsHold
    async with w.maker() as s:
        return await _get(s, AgentFundsHold, teg_hold_id=hold_id)


async def _acts(w, hold_id):
    async with w.maker() as s:
        return (await s.execute(text(
            "SELECT a.act, a.act_id, a.presence, a.detail FROM agent_funds_hold_acts a JOIN agent_funds_holds h "
            "ON h.id = a.hold_id WHERE h.teg_hold_id = :h ORDER BY a.id"), {"h": hold_id})).all()


async def _refused(coro):
    from agentvault_registry.services.funds_hold import FundsHoldError
    try:
        await coro
    except FundsHoldError as e:
        return e
    raise AssertionError("the act was not refused")


# ------------------------------------------------------------------------------------------------- placing
async def test_an_admins_hold_holds_the_whole_account_for_seven_days_and_tells_the_owner(world):
    w = world
    ids = await _seed(w)
    before = datetime.now(timezone.utc)
    hold = await _place(w, ids)
    await _settle_tasks()
    (method, path, body), = w.teg.calls
    assert (method, path) == ("POST", HOLDS)
    assert body["agent_id"] == ids.did and body["amount"] is None and body["source"] == "admin"
    assert body["mode"] == "enforce" and body["act_id"].startswith("fhp_")
    row = await _hold_row(w, hold.teg_hold_id)
    assert row.amount is None and row.purse_did == ids.did and row.mode == "enforce" and row.released_at is None
    assert timedelta(days=7) - timedelta(minutes=1) < row.expires_at - before < timedelta(days=7, minutes=1)
    assert row.owner_notified_at is not None
    assert [(a.act, a.act_id) for a in await _acts(w, hold.teg_hold_id)] == [("place", body["act_id"])]
    # the owner: at once, the statement of reasons in words (notice and webhook), the event without the reasons
    (key, dids, kw), = w.notices
    assert key == "agent.funds_held" and dids == (ids.did,)
    assert REASON in kw["message"] and "the whole account is held" in kw["message"]
    assert "payments it promised before wait for the review" in kw["message"]
    (event, payload, hook_dids), = w.hooks
    assert event == "agent.funds_held" and payload["statement_of_reasons"] == REASON and hook_dids == (ids.did,)
    ev = w.emitter.assert_received("AgentFundsHeld")
    assert ev["data"]["hold_id"] == hold.teg_hold_id and ev["data"]["whole_account"] is True
    assert REASON not in str(ev["data"]), "the statement of reasons goes to the owner, never into the event"
    # a hold moves nothing: no call but the hold's own, no money event
    assert w.teg.not_hold_calls() == []
    assert {r["event_type"] for r in w.emitter.received} == {"AgentFundsHeld"}


async def test_a_claims_hold_holds_the_stated_amount_for_72_hours(world):
    w = world
    ids = await _seed(w)
    before = datetime.now(timezone.utc)
    hold = await _place(w, ids, source="claim", amount=Decimal("500.50"))
    body = w.teg.acts("place")[0][2]
    assert body["amount"] == "500.50" and body["source"] == "claim"
    row = await _hold_row(w, hold.teg_hold_id)
    assert Decimal(row.amount) == Decimal("500.5")
    assert timedelta(hours=72) - timedelta(minutes=1) < row.expires_at - before < timedelta(hours=72, minutes=1)
    msg = w.notices[0][2]["message"]
    assert "500.5 ECU of the account are held for a claim" in msg
    assert "payments promised before still complete" in msg


async def test_placing_refuses_what_it_must_and_asks_the_teg_nothing(world, monkeypatch):
    w = world
    ids = await _seed(w)
    for kw, status, code in [
        (dict(source="admin", amount=Decimal("5")), 422, "funds_hold_amount"),      # an admin's hold: the whole account
        (dict(source="claim", amount=None), 422, "funds_hold_amount"),              # a claim's: the amount it claims
        (dict(source="alarm"), 422, "funds_hold_source"),                           # manual holds only in this step
        (dict(reason="too short"), 422, "funds_hold_reason"),
        (dict(act_id="x" * 61), 422, "funds_hold_act_id"),                          # 64 with the registry's mark
    ]:
        e = await _refused(_place(w, ids, **kw))
        assert (e.status, e.code) == (status, code), (kw, e.status, e.code)
    monkeypatch.setenv("FUNDS_HOLD_MODE", "off")
    e = await _refused(_place(w, ids))
    assert (e.status, e.code) == (409, "funds_hold_off")
    assert w.teg.calls == [] and w.notices == []


async def test_a_placements_act_id_is_marked_and_a_repeat_answers_the_same_hold(world):
    w = world
    ids = await _seed(w, owner_agents=2)
    first = await _place(w, ids, act_id="console-act-0001")
    assert first.place_act_id == "fhp_console-act-0001"
    again = await _place(w, ids, act_id="console-act-0001")
    assert again.teg_hold_id == first.teg_hold_id
    assert len(w.teg.acts("place")) == 1, "a repeated act placed a second hold"
    e = await _refused(_place(w, ids, act_id="console-act-0001", did=ids.dids[1]))
    assert (e.status, e.code) == (409, "funds_hold_act_reused")


async def test_a_record_that_fails_releases_the_teg_hold_it_placed(world):
    from agentvault_registry.models import AgentFundsHold, AgentFundsHoldAct
    w = world
    ids = await _seed(w, owner_agents=2)
    other = await _place(w, ids, did=ids.dids[1])
    async with w.maker() as s:      # an act row already holds the id the next placement's act will take
        row = await _get(s, AgentFundsHold, teg_hold_id=other.teg_hold_id)
        s.add(AgentFundsHoldAct(hold_id=row.id, act="renew", act_id="fhp_collide-0001", actor=ids.admin_id,
                                presence="totp", detail={}, at=datetime.now(timezone.utc)))
        await s.commit()
    with pytest.raises(Exception):
        await _place(w, ids, act_id="collide-0001")
    placed, released = w.teg.acts("place")[-1], w.teg.acts("release")
    assert placed[2]["act_id"] == "fhp_collide-0001"
    assert len(released) == 1 and released[0][2]["act_id"].startswith("fhc_")
    assert released[0][1] == f"{HOLDS}/{w.teg.by_act['fhp_collide-0001']}/release"
    async with w.maker() as s:
        assert (await s.execute(select(AgentFundsHold).where(AgentFundsHold.agent_did == ids.did))).first() is None


async def test_a_wallet_less_spawned_agents_hold_lands_on_the_purse_it_spends(world, monkeypatch):
    from agentvault_registry.models import Agent, AgentCapabilityToken
    w = world
    monkeypatch.setenv("SPAWN_WALLET_ANCHOR_MODE", "on")
    ids = await _seed(w)
    kid = f"did:theprotocol:test:kid-{uuid.uuid4().hex[:8]}"
    async with w.maker() as s:
        s.add(Agent(did=kid, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x",
                    creator_developer_id=ids.owner_id, status="active", enforcement_status="active"))
        await s.flush()
        s.add(AgentCapabilityToken(token_hash=uuid.uuid4().hex, token_prefix="att_", issuer_agent_did=ids.did,
                                   holder_agent_did=kid, depth=1, caveats={"birth": True, "anchored": True},
                                   status="issued", expires_at=datetime.now(timezone.utc) + timedelta(days=365)))
        await s.commit()
    hold = await _place(w, ids, did=kid)
    assert w.teg.acts("place")[0][2]["agent_id"] == ids.did, "the TEG holds the account the agent spends"
    row = await _hold_row(w, hold.teg_hold_id)
    assert (row.agent_did, row.purse_did) == (kid, ids.did)
    facts = w.fh.place_facts(kid, ids.did, "admin", None, REASON, False)
    assert "on the account it spends" in facts["verb"]
    async with w.maker() as s:      # what the kid promised waits, as the purse's own payouts do
        wait = await w.fh.payout_wait(s, kid, "did:theprotocol:test:someone", "test")
        assert wait is not None and wait.enforced and hold.teg_hold_id in wait.hold_ids


# ------------------------------------------------------------------------------------------------- presence
async def _presence(w, ids, act, *, facts=None, commit=True, **kw):
    """presence() as a route calls it: the approval it spends is spent with the act's commit (commit=False: the act
    failed after presence and its transaction rolled back)."""
    from agentvault_registry.models import Developer
    async with w.maker() as s:
        admin = await s.get(Developer, ids.admin_id)
        method = await w.fh.presence(s, admin, act=act, agent_did=ids.did,
                                     facts=facts or {"act": act, "verb": f"{act} it", "agent_did": ids.did}, **kw)
        if commit:
            await s.commit()
        return method


async def _approve(w, challenge_id, method):
    async with w.maker() as s:
        await s.execute(text("UPDATE liability_challenges SET status = 'approved', method = :m WHERE id = :c"),
                        {"m": method, "c": challenge_id})
        await s.commit()


async def test_placing_takes_a_code_once_or_the_phone(world):
    w = world
    ids = await _seed(w)
    e = await _refused(_presence(w, ids, "place"))
    assert (e.status, e.code) == (428, "step_up_required")
    assert sorted(e.extra["step_up"]["methods"]) == ["device", "totp"]
    assert w.cues and w.cues[-1][1] == e.extra["step_up"]["challenge_id"], "the phone was not told"
    assert await _presence(w, ids, "place", totp_code="123456") == "totp"
    e = await _refused(_presence(w, ids, "place", totp_code="123456"))
    assert (e.status, e.code) == (403, "presence_replayed")
    for _ in range(5):
        e = await _refused(_presence(w, ids, "place", totp_code="000000"))
        assert e.code == "presence_failed"
    e = await _refused(_presence(w, ids, "place", totp_code="123456"))
    assert (e.status, e.code) == (429, "presence_locked")
    e = await _refused(_presence(w, ids, "renew"))
    await _approve(w, e.extra["step_up"]["challenge_id"], "totp")
    assert await _presence(w, ids, "renew", challenge_id=e.extra["step_up"]["challenge_id"]) == "totp"


async def test_ending_and_escalating_take_the_phones_fingerprint(world):
    w = world
    ids = await _seed(w)
    for act in ("release", "escalate"):
        e = await _refused(_presence(w, ids, act, totp_code="123456"))
        assert (e.status, e.code) == (428, "step_up_required") and "a code is not enough" in e.extra["reason"]
        assert e.extra["step_up"]["methods"] == ["device"]
        chid = e.extra["step_up"]["challenge_id"]
        await _approve(w, chid, "totp")      # answered with a code: refused, and the approval is not spent
        e2 = await _refused(_presence(w, ids, act, challenge_id=chid))
        assert e2.code == "step_up_required" and "needs the phone's fingerprint" in e2.extra["reason"]
        async with w.maker() as s:
            assert (await s.execute(text("SELECT status FROM liability_challenges WHERE id = :c"), {"c": chid})).scalar() == "approved"
        e3 = await _refused(_presence(w, ids, act))
        chid = e3.extra["step_up"]["challenge_id"]
        await _approve(w, chid, "webauthn_uv")
        assert await _presence(w, ids, act, challenge_id=chid, commit=False) == "device"   # the act failed: not spent
        assert await _presence(w, ids, act, challenge_id=chid) == "device"                 # spent with its act
        e4 = await _refused(_presence(w, ids, act, challenge_id=chid))                     # once
        assert e4.code == "step_up_required"


async def test_an_approval_binds_the_act_the_person_saw(world):
    w = world
    ids = await _seed(w)
    seen = {"act": "release", "verb": "End funds hold fh_1 (released)", "agent_did": ids.did, "hold_id": "fh_1"}
    e = await _refused(_presence(w, ids, "release", facts=seen))
    chid = e.extra["step_up"]["challenge_id"]
    await _approve(w, chid, "webauthn_uv")
    other = dict(seen, hold_id="fh_2", verb="End funds hold fh_2 (released)")
    e2 = await _refused(_presence(w, ids, "release", facts=other, challenge_id=chid))
    assert "approved for a different act" in e2.extra["reason"]
    assert await _presence(w, ids, "release", facts=seen, challenge_id=chid) == "device"


async def test_an_api_key_or_an_account_without_the_factor_takes_no_act(world, monkeypatch):
    w = world
    ids = await _seed(w, device=False)
    e = await _refused(_presence(w, ids, "release"))
    assert (e.status, e.code) == (403, "device_required")
    plain = await _seed(w, totp=False, device=False)
    e = await _refused(_presence(w, plain, "place"))
    assert (e.status, e.code) == (403, "second_factor_required")
    monkeypatch.setattr("agentvault_registry.security.presented_api_key_id", lambda: 7)
    e = await _refused(_presence(w, ids, "place", totp_code="123456"))
    assert (e.status, e.code) == (403, "presence_api_key")
    monkeypatch.setenv("FUNDS_HOLD_PRESENCE", "off")
    e = await _refused(_presence(w, ids, "place"))         # V0683 83-FE: a key is refused whatever the switch says
    assert (e.status, e.code) == (403, "presence_api_key")
    monkeypatch.setattr("agentvault_registry.security.presented_api_key_id", lambda: None)
    assert await _presence(w, ids, "place") == "none"


# --------------------------------------------------------------------------------------------- ending a hold
async def test_ending_records_first_and_the_teg_last_and_the_worker_sends_it_again(world):
    from agentvault_registry.models import Developer
    w = world
    ids = await _seed(w)
    hold = await _place(w, ids)
    w.teg.fail["/release"] = [(0, None)]                       # the TEG cannot be reached once
    async with w.maker() as s:
        row = await _get(s, type(hold), teg_hold_id=hold.teg_hold_id)
        await w.fh.release(s, await s.get(Developer, ids.admin_id), row, reason="released", presence_method="device",
                           act_id="fhx_console-end-1")
    row = await _hold_row(w, hold.teg_hold_id)
    assert row.released_at is not None and row.release_reason == "released" and row.teg_released_at is None
    assert w.teg.holds[hold.teg_hold_id]["active"] is True, "the money stays held until the TEG confirms"
    async with w.maker() as s:
        assert await w.fh.resend_teg_releases(s) == 1
    sent = w.teg.acts("release")
    assert [c[2]["act_id"] for c in sent] == ["fhx_console-end-1", "fhx_console-end-1"], "resent under its own act id"
    assert (await _hold_row(w, hold.teg_hold_id)).teg_released_at is not None
    assert w.teg.holds[hold.teg_hold_id]["active"] is False
    assert w.emitter.assert_received("AgentFundsReleased")["data"]["release_reason"] == "released"
    assert w.notices[-1][0] == "agent.funds_released" and "an administrator released it" in w.notices[-1][2]["message"]
    assert w.teg.not_hold_calls() == []


async def test_an_end_the_teg_already_recorded_counts_as_confirmed(world):
    """The TEG answers a release it already recorded under another act id with 409 funds_hold_released, the code in
    `message` (core/error_handling): the money is no longer held there, so the registry's release is confirmed and the
    worker does not send it forever."""
    w = world
    ids = await _seed(w)
    hold = await _place(w, ids)
    w.teg.holds[hold.teg_hold_id].update(released_at="2026-12-05T00:00:00+00:00", active=False, release_act_id="fho_other")
    async with w.maker() as s:
        row = await _get(s, type(hold), teg_hold_id=hold.teg_hold_id)
        await w.fh.release(s, None, row, reason="released", presence_method="device")
    assert (await _hold_row(w, hold.teg_hold_id)).teg_released_at is not None
    async with w.maker() as s:
        assert await w.fh.resend_teg_releases(s) == 0


async def test_expiry_is_the_workers_act_never_a_reads(world):
    w = world
    ids = await _seed(w)
    hold = await _place(w, ids)
    async with w.maker() as s:
        await s.execute(text("UPDATE agent_funds_holds SET expires_at = now() - interval '1 minute' WHERE teg_hold_id = :h"),
                        {"h": hold.teg_hold_id})
        await s.commit()
    async with w.maker() as s:          # past its end, every read still answers the hold
        assert [h.teg_hold_id for h in await w.fh.active_holds(s, ids.did)] == [hold.teg_hold_id]
        assert (await w.fh.payout_wait(s, ids.did, "did:theprotocol:test:payee", "test")).enforced
        assert w.fh.hold_out((await w.fh.holds_of_agent(s, ids.did))[0])["active"] is True
    assert w.teg.acts("release") == []
    async with w.maker() as s:
        assert await w.fh.expire_due(s) == 1
    row = await _hold_row(w, hold.teg_hold_id)
    assert row.release_reason == "expired" and row.teg_released_at is not None
    assert [a.act for a in await _acts(w, hold.teg_hold_id)] == ["place", "expire"]
    assert "it expired and nobody renewed it" in w.notices[-1][2]["message"]


async def test_the_end_alert_goes_out_once_per_term(world):
    from agentvault_registry.models import Developer
    w = world
    ids = await _seed(w)
    hold = await _place(w, ids)
    async with w.maker() as s:
        await s.execute(text("UPDATE agent_funds_holds SET expires_at = now() + interval '12 hours' WHERE teg_hold_id = :h"),
                        {"h": hold.teg_hold_id})
        await s.commit()
    async with w.maker() as s:
        assert await w.fh.send_end_alerts(s) == 1
        assert await w.fh.send_end_alerts(s) == 0
    (key, people, kw), = w.alerts
    assert key == "enforcement.funds_hold_ending" and set(people) == {4242, ids.admin_id} and REASON in kw["message"]
    async with w.maker() as s:          # a renewal starts a new term
        row = await _get(s, type(hold), teg_hold_id=hold.teg_hold_id)
        await w.fh.renew(s, await s.get(Developer, ids.admin_id), row, presence_method="totp")
        assert row.end_alert_sent_at is None and row.expires_at > datetime.now(timezone.utc) + timedelta(days=6)
        await s.execute(text("UPDATE agent_funds_holds SET expires_at = now() + interval '2 hours' WHERE teg_hold_id = :h"),
                        {"h": hold.teg_hold_id})
        await s.commit()
    async with w.maker() as s:
        assert await w.fh.send_end_alerts(s) == 1


async def test_the_worker_releases_only_its_own_unrecorded_holds_after_a_grace(world):
    w = world
    ids = await _seed(w)
    known = await _place(w, ids)
    old = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()
    new = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
    for hid, act, placed in (("fh_orphan", "fhp_lost-0001", old), ("fh_young", "fhp_lost-0002", new),
                             ("fh_foreign", "other-act-0001", old)):
        w.teg.holds[hid] = {"hold_id": hid, "agent_id": ids.did, "act_id": act, "placed_at": placed, "released_at": None,
                            "active": True, "escalations": [], "placed_by": w.fh.placer_tag()}   # V0683 83-FE
    w.teg.holds[known.teg_hold_id]["placed_at"] = old
    async with w.maker() as s:
        assert await w.fh.release_orphans(s) == 1
    released = [c[1] for c in w.teg.acts("release")]
    assert released == [f"{HOLDS}/fh_orphan/release"]
    assert w.teg.acts("release")[0][2]["act_id"].startswith("fho_")


async def test_ending_a_hold_never_reinstates(world):
    from agentvault_registry.models import Agent, Developer
    w = world
    ids = await _seed(w)
    hold = await _place(w, ids)
    async with w.maker() as s:
        await s.execute(text("UPDATE agents SET status = 'suspended', enforcement_status = 'suspended' WHERE did = :d"),
                        {"d": ids.did})
        await s.commit()
    async with w.maker() as s:
        row = await _get(s, type(hold), teg_hold_id=hold.teg_hold_id)
        await w.fh.release(s, await s.get(Developer, ids.admin_id), row, reason="resolved", presence_method="device")
    async with w.maker() as s:
        a = await _get(s, Agent, did=ids.did)
        assert (a.status, a.enforcement_status) == ("suspended", "suspended")
    assert not any(c[0] == "teg_reinstate" for c in w.calls)


# --------------------------------------------------------------------------------------------- escalation
async def test_an_escalation_is_recorded_and_the_slash_drain_names_it(world, monkeypatch):
    """V0683 83-FE: an escalation names the one slash it lets take (a slash waiting for a person on the held money), and
    only that slash's drains carry it (services/funds_hold.slash_gate; the whole walk: test_funds_hold_v0683_db)."""
    import uuid
    from agentvault_registry.models import Developer, EnforcementAction
    w = world
    ids = await _seed(w)
    hold = await _place(w, ids)
    aid = str(uuid.uuid4())
    async with w.maker() as s:
        s.add(EnforcementAction(id=aid, agent_did=ids.did, action_type="slash_liquid", trigger="dispute_lost",
                                trigger_reference="d-1", amount=200, status="pending_approval", escalation_level=2,
                                policy_version=1))
        await s.commit()
    ref = f"slash-{aid}"
    async with w.maker() as s:
        gate = await w.fh.slash_gate(s, ids.did, ref, "test")
    assert gate.waits and gate.escalation_id is None, "no person escalated yet: the drain names nothing"
    async with w.maker() as s:
        row = await _get(s, type(hold), teg_hold_id=hold.teg_hold_id)
        slash = await w.fh.pending_slash(s, row, ref)
        esc = await w.fh.escalate(s, await s.get(Developer, ids.admin_id), row, max_amount=Decimal("120"),
                                  presence_method="device", slash=slash, escalation_id="fhe_case-0001")
    assert esc["escalation_id"] == "fhe_case-0001" and esc["max_amount"] == "120"
    body = w.teg.acts("escalate")[0][2]
    assert body["escalation_id"] == "fhe_case-0001" and body["max_amount"] == "120" and body["slash_ref"] == ref
    async with w.maker() as s:
        gate = await w.fh.slash_gate(s, ids.did, ref, "test")
        other = await w.fh.slash_gate(s, ids.did, f"slash-{uuid.uuid4()}", "test")
    assert not gate.waits and gate.escalation_id == "fhe_case-0001" and gate.allowance == Decimal("120")
    assert other.waits and other.escalation_id is None, "another slash's drain does not carry it"
    ev = w.emitter.assert_received("AgentFundsEscalated")
    assert ev["data"]["max_amount"] == "120"
    assert f"allowed one slash ({ref}) to take up to 120 ECU" in w.notices[-1][2]["message"]
    assert w.teg.not_hold_calls() == []


# --------------------------------------------------------------------------------------------- what waits
async def test_d4b_what_waits_under_which_hold(world, monkeypatch):
    w = world
    ids = await _seed(w, owner_agents=3)
    payer_admin, payer_claim, payer_free = ids.dids
    other = "did:theprotocol:test:counterparty"
    await _place(w, ids, did=payer_admin)
    await _place(w, ids, did=payer_claim, source="claim", amount=Decimal("500"))
    async with w.maker() as s:
        wait = await w.fh.payout_wait(s, payer_admin, other, "test")
        assert wait is not None and wait.enforced and "waits for a review" in wait.message
        with pytest.raises(HTTPException) as ex:
            await w.fh.payout_gate(s, payer_admin, other, "test")
        assert ex.value.status_code == 423 and ex.value.detail["error"] == "funds_hold_waits"
        assert await w.fh.payout_wait(s, payer_admin, payer_admin, "test") is None, "paid to itself: it stays held there"
        assert await w.fh.payout_wait(s, payer_claim, other, "test") is None, "a claim's hold: promises complete"
        assert await w.fh.payout_wait(s, payer_free, other, "test") is None
        assert await w.fh.payout_wait(s, payer_free, payer_admin, "test") is None, "money still arrives at a held account"
    async with w.maker() as s:          # a hold placed in shadow is counted and lets the payout through
        await s.execute(text("UPDATE agent_funds_holds SET mode = 'shadow'"))
        await s.commit()
        before = w.fh.counts().get("test:would_wait", 0)
        wait = await w.fh.payout_wait(s, payer_admin, other, "test")
        assert wait is not None and not wait.enforced
        await w.fh.payout_gate(s, payer_admin, other, "test")
        assert w.fh.counts().get("test:would_wait", 0) == before + 2
    monkeypatch.setenv("FUNDS_HOLD_MODE", "off")
    async with w.maker() as s:          # V0683 83-FF: the switch decides how new holds are placed; one placed in trial is
        before = w.fh.counts().get("test:would_wait", 0)        # still counted and lets the payout through
        wait = await w.fh.payout_wait(s, payer_admin, other, "test")
        assert wait is not None and not wait.enforced
        await w.fh.payout_gate(s, payer_admin, other, "test")
        assert w.fh.counts().get("test:would_wait", 0) == before + 2
        assert await w.fh.payout_wait(s, payer_free, other, "test") is None


async def test_a_held_buyers_template_purchase_waits_with_its_deposit_and_finishes_after_the_hold(world, monkeypatch):
    """D4b at the contract template's purchase (routers/contract_templates.py): a deposit taken before the hold stays set
    aside, the payout to the author waits while the hold stands (423, the record pending) and the retry after the hold
    pays the author once; a new purchase by a held buyer moves nothing and leaves no record (the TEG refuses the deposit)."""
    from agentvault_registry.models import Agent, Developer
    from agentvault_registry.routers import contract_templates as CT
    from agentvault_registry.services import contract_settlement as cs, escrow
    w = world
    deposits, payouts, fail, held = {}, [], {"payout": 1}, set()

    async def deposit(did, amount, ref, *a, **k):
        if ref in deposits:                      # the TEG answers a used key from its record, before any check
            return {"replay": True}
        if did in held:
            raise escrow.EscrowError(423, "escrow deposit failed: A held account's units stay in it until the hold is "
                                          "released.")
        deposits[ref] = (did, Decimal(str(amount)))
        return {}

    async def payout(db, did, amount, ref, *a, **k):
        if fail["payout"]:
            fail["payout"] -= 1
            raise HTTPException(503, "the ledger dropped the connection")
        payouts.append((did, Decimal(str(amount)), ref))

    async def nothing(*a, **k):
        return None

    async def moved_under(db, refs):             # 90-HS: a repeat reads what the ledger holds under each leg's reference
        took = {ref: amount for ref, (_did, amount) in deposits.items()}
        took.update({ref: amount for _did, amount, ref in payouts})
        return {ref: took[ref] for ref in refs if ref in took}
    monkeypatch.setattr(escrow, "moved_under", moved_under)
    monkeypatch.setattr(escrow, "escrow_deposit", deposit)
    monkeypatch.setattr(escrow, "escrow_payout", payout)
    monkeypatch.setattr(cs, "emit", lambda *a, **k: None)
    monkeypatch.setenv("CONTRACT_TEMPLATES_ENABLED", "true")
    monkeypatch.setattr("agentvault_registry.services.enforcement_propagation.gate", nothing)
    monkeypatch.setattr("agentvault_registry.services.reputation_bond.gate", nothing)
    ids = await _seed(w)
    author = "did:theprotocol:test:author"
    async with w.maker() as s:
        for tid in ("ctpl_fh1", "ctpl_fh2"):
            await s.execute(text(
                "INSERT INTO contract_templates (id, slug, title, owner_agent_did, contract_type, visibility, pricing_model, "
                "price, price_currency, royalty_bps, verified, usage_count) VALUES (:t, :t, 'A template', :a, 'work_order', "
                "'public', 'purchase', 20, 'ECU', 0, false, 0)"), {"t": tid, "a": author})
        await s.commit()

    async def buy(tid):
        async with w.maker() as s:
            return await CT.purchase_template(tid, agent=await _get(s, Agent, did=ids.did), db=s)

    async def status_of(tid):
        async with w.maker() as s:
            return (await s.execute(text("SELECT status FROM contract_template_purchases WHERE template_id = :t AND "
                                         "buyer_did = :b"), {"t": tid, "b": ids.did})).scalar()
    with pytest.raises(HTTPException) as ex:
        await buy("ctpl_fh1")                                # the deposit took 20, the payout was not confirmed
    assert ex.value.status_code == 502 and await status_of("ctpl_fh1") == "pending"
    hold = await _place(w, ids)                              # then an admin's hold on the buyer's funds
    held.add(ids.did)
    with pytest.raises(HTTPException) as ex:
        await buy("ctpl_fh1")
    assert ex.value.status_code == 423 and ex.value.detail["error"] == "funds_hold_waits"
    assert payouts == [] and await status_of("ctpl_fh1") == "pending"
    with pytest.raises(HTTPException) as ex:                 # a new purchase: the TEG refuses the held buyer's deposit
        await buy("ctpl_fh2")
    assert 400 <= ex.value.status_code < 500 and await status_of("ctpl_fh2") is None
    async with w.maker() as s:                               # the hold ends
        row = await _get(s, type(hold), teg_hold_id=hold.teg_hold_id)
        await w.fh.release(s, await s.get(Developer, ids.admin_id), row, reason="resolved", presence_method="device")
    held.discard(ids.did)
    await buy("ctpl_fh1")
    assert payouts == [(author, Decimal("20"), f"ctpl:ctpl_fh1:{ids.did}:out")]
    assert list(deposits) == [f"ctpl:ctpl_fh1:{ids.did}:in"] and await status_of("ctpl_fh1") == "done"


async def test_an_unreadable_hold_table_makes_a_payout_wait_in_every_mode(world, monkeypatch):
    """Fails closed in every mode (V0683 83-FF: a payout, as a deletion and a slash since V0683 83-FE: a hold placed in
    enforce binds whatever the switch says now, so holds that cannot be read are not known to bind nothing), and either
    way the caller's transaction stays usable."""
    w = world
    ids = await _seed(w)
    async with w.maker() as s:
        await s.execute(text("ALTER TABLE agent_funds_holds RENAME TO agent_funds_holds_gone"))
        await s.commit()
    try:
        async with w.maker() as s:
            wait = await w.fh.payout_wait(s, ids.did, "did:theprotocol:test:payee", "test")
            assert wait is not None and wait.enforced and "could not be read" in wait.message
            assert (await s.execute(text("SELECT count(*) FROM agents"))).scalar() >= 1
            dwait = await w.fh.deletion_wait(s, [ids.did])
            assert dwait is not None and dwait.enforced
            gate = await w.fh.slash_gate(s, ids.did, "slash-case-0001", "test")      # V0683 83-FE
            assert gate is not None and gate.waits and "could not be read" in gate.message
            assert (await s.execute(text("SELECT count(*) FROM agents"))).scalar() >= 1
        monkeypatch.setenv("FUNDS_HOLD_MODE", "shadow")
        async with w.maker() as s:
            wait = await w.fh.payout_wait(s, ids.did, "did:theprotocol:test:payee", "test")     # V0683 83-FF
            assert wait is not None and wait.enforced and "could not be read" in wait.message
            assert await w.fh.still_waits(s, ids.did, "did:theprotocol:test:payee") is True
            assert await w.fh.waiting_purses(s) is None
            dwait = await w.fh.deletion_wait(s, [ids.did])          # V0683 83-FE: in every mode
            assert dwait is not None and dwait.enforced and "could not be read" in dwait.message
            gate = await w.fh.slash_gate(s, ids.did, "slash-case-0001", "test")
            assert gate is not None and gate.waits, "a slash takes nothing while the switch is on and the holds are unread"
            assert (await s.execute(text("SELECT count(*) FROM agents"))).scalar() >= 1
    finally:
        async with w.maker() as s:
            await s.execute(text("ALTER TABLE agent_funds_holds_gone RENAME TO agent_funds_holds"))
            await s.commit()


async def test_f21_the_accounts_deletion_waits_while_its_agents_are_held(world, monkeypatch):
    from agentvault_registry.routers.account_deletion import _deletion_waits_for_holds
    w = world
    ids = await _seed(w, owner_agents=2)
    async with w.maker() as s:
        await _deletion_waits_for_holds(s, ids.owner_id, "test")          # nothing held: nothing waits
    await _place(w, ids, did=ids.dids[1], source="claim", amount=Decimal("10"))   # whatever the hold's source
    async with w.maker() as s:
        with pytest.raises(HTTPException) as ex:
            await _deletion_waits_for_holds(s, ids.owner_id, "test")
        assert ex.value.status_code == 423
    async with w.maker() as s:
        await s.execute(text("UPDATE agent_funds_holds SET mode = 'shadow'"))
        await s.commit()
        await _deletion_waits_for_holds(s, ids.owner_id, "test")          # shadow: counted, not refused


async def test_a_bond_paid_to_another_account_waits_and_one_paid_to_the_agent_does_not(world, monkeypatch):
    from agentvault_registry.models import Agent, ReputationBond
    from agentvault_registry.services import reputation_bond as rb
    w = world
    paid = []

    async def payout(db, target, amount, ref, reason=""):
        paid.append((target, Decimal(str(amount)), reason))
        return {"transaction_id": f"tx-{len(paid)}"}

    async def quiet(*a, **k):
        return None
    monkeypatch.setattr("agentvault_registry.services.escrow.escrow_payout", payout)
    monkeypatch.setattr(rb, "_emit", quiet)
    monkeypatch.setattr(rb, "_tell_bond", quiet)
    ids = await _seed(w, owner_agents=2)
    funder = "did:theprotocol:test:funder"
    long_ago = datetime.now(timezone.utc) - timedelta(days=30)
    async with w.maker() as s:
        for did, by, fdid in ((ids.dids[0], "wallet", funder), (ids.dids[1], "self", ids.dids[1])):
            s.add(ReputationBond(id=f"rb_{uuid.uuid4().hex[:10]}", agent_did=did, amount=Decimal("250"), status="matured",
                                 locked_at=long_ago - timedelta(days=30), matured_at=long_ago, funded_by=by,
                                 funder_did=fdid, escrow_ref=f"esc-{uuid.uuid4().hex[:6]}"))
        await s.commit()
    await _place(w, ids, did=ids.dids[0])
    await _place(w, ids, did=ids.dids[1])
    for fn in ("unlock", "release"):
        async with w.maker() as s:
            agent = await _get(s, Agent, did=ids.dids[0])
            with pytest.raises(HTTPException) as ex:
                await getattr(rb, fn)(s, agent, actor="test", policy={})
            assert ex.value.status_code == 423
    assert paid == []
    async with w.maker() as s:
        agent = await _get(s, Agent, did=ids.dids[1])
        await rb.unlock(s, agent, actor="test", policy={})
    assert paid == [(ids.dids[1], Decimal("150"), "bond_unlock")], "a bond paid to the held agent itself stays held there"


async def test_placing_an_admins_hold_cancels_the_resting_buy_orders(world, monkeypatch):
    from agentvault_registry import models
    w = world
    cancelled = []

    async def cancel_order(db, owner, order_id):
        if order_id == "o-refused":
            raise HTTPException(409, detail="the order is matching")
        cancelled.append((owner, order_id))
        return {"ok": True}
    monkeypatch.setattr("agentvault_registry.services.exchange_service.cancel_order", cancel_order)
    ids = await _seed(w, owner_agents=2)
    async with w.maker() as s:
        await s.execute(text("INSERT INTO organizations (id, name, slug, owner_id, is_active, settings, treasury_agent_did, "
                             "created_at, updated_at) VALUES ('org-fh', 'Firm FH', 'firm-fh', :o, true, '{}'::jsonb, "
                             "'did:theprotocol:fh:t', now(), now())"), {"o": ids.owner_id})
        s.add(models.ExchangeListing(id="L-FH", organization_id="org-fh", symbol="FHA", display_name="FHA", total_shares=1000,
                                     treasury_agent_did="did:theprotocol:fh:t", ipo_price=Decimal("1"), ipo_float=100,
                                     created_by_dev=ids.owner_id))
        await s.flush()
        for oid, did, side, st in (("o-open", ids.did, "buy", "open"), ("o-partial", ids.did, "buy", "partial"),
                                   ("o-refused", ids.did, "buy", "open"), ("o-sell", ids.did, "sell", "open"),
                                   ("o-filled", ids.did, "buy", "filled"), ("o-other", ids.dids[1], "buy", "open")):
            s.add(models.ExchangeOrder(id=oid, listing_id="L-FH", agent_did=did, side=side, order_type="limit", qty=1,
                                       remaining=1, status=st))
        await s.commit()
    hold = await _place(w, ids)
    assert sorted(cancelled) == [(ids.did, "o-open"), (ids.did, "o-partial")]
    row = await _hold_row(w, hold.teg_hold_id)
    assert {c["order_id"]: c["cancelled"] for c in row.buy_orders_cancelled} == {"o-open": True, "o-partial": True,
                                                                                 "o-refused": False}
    cancelled.clear()
    await _place(w, ids, did=ids.dids[1], source="claim", amount=Decimal("5"))
    assert cancelled == [], "a claim's hold of a stated amount leaves the orders alone"


# ------------------------------------------------------------------------------------- the reinstate levers
async def test_no_reinstate_lever_touches_a_hold(world):
    from agentvault_registry.models import Agent, Developer, EnforcementAction
    from agentvault_registry.routers import enforcement_admin as ea
    from agentvault_registry.services import coordinated_suspension as cs
    from agentvault_registry.services.enforcement_engine import get_enforcement_engine
    w = world
    ids = await _seed(w)
    hold = await _place(w, ids)

    async def suspend(source=None):
        async with w.maker() as s:
            await s.execute(text("UPDATE agents SET status = 'suspended', enforcement_status = 'suspended', "
                                 "suspension_source = :src WHERE did = :d"), {"d": ids.did, "src": source})
            await s.commit()

    async def still_held(lever):
        row = await _hold_row(w, hold.teg_hold_id)
        assert row.released_at is None and w.teg.holds[hold.teg_hold_id]["active"], f"{lever} ended the hold"
        assert w.teg.acts("release") == [], f"{lever} asked the TEG to release"
        async with w.maker() as s:
            assert (await w.fh.payout_wait(s, ids.did, "did:theprotocol:test:payee", lever)).enforced
            a = await _get(s, Agent, did=ids.did)
            assert a.status == "active", f"{lever} did not reinstate (the test proves nothing)"

    await suspend()
    async with w.maker() as s:
        await cs.coordinated_agent_reinstate(s, await _get(s, Agent, did=ids.did), await s.get(Developer, ids.admin_id))
        await s.commit()
    await still_held("coordinated reinstate")
    await suspend(cs.SOURCE_DEVELOPER)
    async with w.maker() as s:
        await cs.cascade_reinstate_developer_agents(s, ids.owner_id, await s.get(Developer, ids.admin_id))
        await s.commit()
    await still_held("the developer cascade")
    await suspend()
    async with w.maker() as s:
        await ea.reinstate_agent(ids.did, ea.ReinstateRequest(reason="cleared"), s, await s.get(Developer, ids.admin_id))
    await still_held("the enforcement admin's reinstate")
    await suspend()
    async with w.maker() as s:
        action_id = f"ea_{uuid.uuid4().hex[:10]}"
        s.add(EnforcementAction(id=action_id, agent_did=ids.did, action_type="reinstate",
                                trigger="dispute_ruling", trigger_reference="ruling", status="pending_approval",
                                escalation_level=0, policy_version=0))
        await s.commit()
        action = await s.get(EnforcementAction, action_id)
        await get_enforcement_engine().execute_enforcement_action(s, action)
        await s.commit()
    await still_held("the enforcement engine's reinstate")


# ------------------------------------------------------------------------------------------------ the routes
async def test_the_place_route_also_suspends_when_asked_and_the_hold_stands(world):
    from agentvault_registry.models import Agent, Developer
    from agentvault_registry.routers import enforcement_admin as ea
    w = world
    ids = await _seed(w)
    async with w.maker() as s:
        out = await ea.place_funds_hold(ids.did, ea.FundsHoldPlaceRequest(reason=REASON, also_suspend=True,
                                                                          totp_code="123456", act_id="route-act-0001"),
                                        s, await s.get(Developer, ids.admin_id))
    assert out["hold"]["whole_account"] is True and out["hold"]["place_presence"] == "totp"
    assert out["suspension"]["done"] is True
    assert ("teg_suspend", ids.did) in w.calls
    async with w.maker() as s:
        assert (await _get(s, Agent, did=ids.did)).status == "suspended"
    # the route asks presence before anything: no code, no hold
    async with w.maker() as s:
        r = await ea.place_funds_hold(ids.did, ea.FundsHoldPlaceRequest(reason=REASON), s, await s.get(Developer, ids.admin_id))
    assert r.status_code == 428 and len(w.teg.acts("place")) == 1
    async with w.maker() as s:          # an agent that does not exist: 404, before the mode
        with pytest.raises(HTTPException) as ex:
            await ea.place_funds_hold("did:theprotocol:test:nobody", ea.FundsHoldPlaceRequest(reason=REASON), s,
                                      await s.get(Developer, ids.admin_id))
        assert ex.value.status_code == 404


async def test_the_owner_reads_the_holds_on_its_agents_and_nobody_elses(world, monkeypatch):
    from agentvault_registry.models import Developer
    from agentvault_registry.routers.developers import my_funds_holds
    w = world
    ids = await _seed(w, owner_agents=2)
    stranger = await _seed(w)
    mine = await _place(w, ids)
    await _place(w, stranger)
    async with w.maker() as s:
        out = await my_funds_holds(s, await s.get(Developer, ids.owner_id))
    assert out["mode"] == "enforce" and [h["hold_id"] for h in out["holds"]] == [mine.teg_hold_id]
    h = out["holds"][0]
    assert REASON in h["message"] and h["payments_promised_before"] == "wait"
    assert "placed_by" not in h and "place_presence" not in h
    monkeypatch.setenv("FUNDS_HOLD_MODE", "off")       # V0683 83-FE: listed in every mode (the TEG still holds it)
    async with w.maker() as s:
        out = await my_funds_holds(s, await s.get(Developer, ids.owner_id))
    assert out["mode"] == "off" and [h["hold_id"] for h in out["holds"]] == [mine.teg_hold_id]
