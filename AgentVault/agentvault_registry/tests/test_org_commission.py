"""Batch B P1, orders O1 and O2 (session-code, 2026-11-20; design sessionlogs2026/DESIGN_2026-11-20_B_ORG_COMMISSIONING.md):
the organization's agent door (routers/org_commission.py) and the payout to a worker on another registry staged through
the commissioning agent (routers/guild._verify's `stage_agent`).

Stubbed here: who may act at the door and what it hands the Guild; the developer door's two refusals that name the agent
door; the Guild's verify staging a remote payout through the calling agent (paid; refused, so the payout goes back to
escrow and the order reopens; an outcome nobody knows, held and naming the stage agent); and the cross-registry
transfer's spend refusal carrying the sentence that proves nothing moved. The grant rows, the treasury as poster and the
events' actor run on a real Postgres in test_org_commission_db.py.
"""
from __future__ import annotations

import contextlib
import json
import types
from decimal import Decimal

import httpx
import pytest
from fastapi import HTTPException

ORG = "org-sessions"
AGENT = "did:theprotocol:eu.test:commissioner"
OTHER_AGENT = "did:theprotocol:eu.test:someone-elses"
TREASURY = "did:theprotocol:orgtreasury-sessions-0001"
REMOTE_WORKER = "did:theprotocol:asia.test:remote-worker"
REMOTE_FIRM = "did:theprotocol:orgtreasury-shenzhen-firm-0001"
OID = "gwo_door0001"


@pytest.fixture(autouse=True)
def _no_funds_holds(monkeypatch):
    # V0683 83-FF: a payout asks the funds holds in every mode; the stand-in session holds no hold table, and no hold
    # binds anyone here (the holds' own tests: test_funds_hold_*_db.py)
    from tests._doubles import no_funds_holds
    no_funds_holds(monkeypatch)


class _Result:
    def __init__(self, rows=(), rowcount=None):
        self._rows = list(rows)
        self.rowcount = len(self._rows) if rowcount is None else rowcount

    def first(self):
        return self._rows[0] if self._rows else None

    def scalar(self):
        r = self.first()
        if r is None:
            return None
        return r[0] if isinstance(r, (tuple, list)) else r

    def mappings(self):
        return self


class _Db:
    """Records (sql, params); answers through (needle, result-or-callable) handlers, first match wins."""

    def __init__(self, handlers=()):
        self.handlers = list(handlers)
        self.calls = []

    async def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        self.calls.append((sql, params or {}))
        for needle, res in self.handlers:
            if needle in sql:
                return res(sql, params or {}) if callable(res) else res
        return _Result([], rowcount=0)

    async def commit(self):
        return None

    async def rollback(self):
        return None

    def begin_nested(self):
        """A savepoint that does nothing: the double has no transaction (services/payout_ties writes inside one)."""
        return contextlib.nullcontext()

    def sql_of(self, needle):
        return [s for s, _ in self.calls if needle in s]

    def params_of(self, needle):
        return [p for s, p in self.calls if needle in s]


def _agent(did=AGENT, org=ORG):
    return types.SimpleNamespace(did=did, organization_id=org)


# ─────────────────────────────── the door ───────────────────────────────

@pytest.fixture
def door(monkeypatch):
    """The agent door with every outside effect recorded or stubbed."""
    from tests._doubles import no_open_transfers
    no_open_transfers(monkeypatch)      # 91-SI: the door takes a deposit's row before it asks about a bounty
    from agentvault_registry.routers import guild, organizations, a2a_payment
    from agentvault_registry.routers import org_commission as oc
    from agentvault_registry.services import admin_audit, escrow, org_treasury, org_room_events
    from agentvault_registry.services.idempotency import cache
    from agentvault_registry.services.exchange_service import mover
    d = types.SimpleNamespace(oc=oc, granted=True, grants=[], cached=None, caps=[], posted=[], awarded=[], verified=[], disputed=[],
                              cancelled=[], rooms=[], receipts=[], refusal=None, asked=[], cap_error=None,
                              verify_answer={"ok": True, "status": "settled", "payout": 9.75},
                              order={"id": OID, "poster_did": TREASURY, "currency": "ECU", "title": "t",
                                     "worker_did": REMOTE_WORKER, "worker_home_registry": None})
    monkeypatch.setenv("ORG_AGENT_COMMISSION_ENABLED", "true")
    monkeypatch.setenv("GUILD_ENABLED", "true")

    async def _grant(db, did, org_id, permission):
        d.grants.append((did, org_id, permission))
        return d.granted

    async def _poster(db, org_id):
        return types.SimpleNamespace(did=TREASURY)

    async def _order(db, oid, treasury_did):
        assert treasury_did == TREASURY
        return dict(d.order)

    async def _lookup(scope, key, body, principal=None):
        return d.cached, None

    async def _nothing(*a, **k):
        return None

    async def _cap(db, org_id, developer_id, amount, **kw):
        d.caps.append((org_id, developer_id, amount, kw))
        if d.cap_error:
            raise d.cap_error

    async def _balance(did):
        return Decimal(100)

    async def _post(body, agent, db, **kw):
        d.posted.append((body, agent.did, {k: getattr(v, "did", v) for k, v in kw.items()}))
        return {"order_id": OID, "status": "open"}

    async def _award(oid, body, agent, db, **kw):
        d.awarded.append((oid, body.bid_id, agent.did, kw))
        return {"ok": True, "status": "awarded"}

    async def _verify(oid, body, request, agent, db, **kw):
        d.verified.append((oid, body.accept, agent.did, {k: getattr(v, "did", v) for k, v in kw.items()}))
        return dict(d.verify_answer)

    async def _cancel(oid, agent, db, body=None, **kw):
        d.cancelled.append((oid, agent.did, getattr(body, "reason", None), kw))
        return {"ok": True, "status": "cancelled"}

    async def _dispute(oid, request, agent, db, **kw):
        d.disputed.append((oid, agent.did, {k: getattr(v, "did", v) for k, v in kw.items()}))
        return {"ok": True, "status": "settled"}

    async def _room(oid, body, agent, db, **kw):
        d.rooms.append((oid, body.room_id, agent.did, {k: getattr(v, "did", v) for k, v in kw.items()}))
        return {"ok": True, "room_id": body.room_id}

    async def _refusal(db, payer, target, act_principal=None):
        d.asked.append((payer, target, act_principal))
        return d.refusal

    async def _receipt(db, org_id, **kw):
        d.receipts.append((org_id, kw))
    monkeypatch.setattr(guild, "_org_grant_exists", _grant)
    monkeypatch.setattr(organizations, "_org_poster_or_raise", _poster)
    monkeypatch.setattr(organizations, "_org_order_or_404", _order)
    monkeypatch.setattr(cache, "idempotency_lookup", _lookup)
    monkeypatch.setattr(cache, "idempotency_store", _nothing)
    async def _begin(scope, key, body, principal=None):
        return types.SimpleNamespace(replay=None)

    async def _run(attempt, fn, **kw):
        return await fn()

    async def _standing(db, oid):
        return d.cached
    monkeypatch.setattr(cache, "begin_attempt", _begin)
    monkeypatch.setattr(cache, "run_kept", _run)
    monkeypatch.setattr(guild, "_posted_answer", _standing)
    async def _nothing_on_the_ledger(db, refs):          # 90-GW: asked when a limit or a short balance would refuse a post
        return {}
    monkeypatch.setattr(escrow, "moved_under", _nothing_on_the_ledger)
    monkeypatch.setattr(org_treasury, "_procurement_cap_or_raise", _cap)
    monkeypatch.setattr(mover, "agent_balance", _balance)
    monkeypatch.setattr(guild, "_post_order", _post)
    monkeypatch.setattr(guild, "_award", _award)
    monkeypatch.setattr(guild, "_verify", _verify)
    monkeypatch.setattr(guild, "_cancel", _cancel)
    monkeypatch.setattr(guild, "_name_order_room", _room)
    monkeypatch.setattr(guild, "_dispute_payout", _dispute)
    monkeypatch.setattr(a2a_payment, "_settle_permission_refusal", _refusal)
    monkeypatch.setattr(org_room_events, "post_org_receipt", _receipt)
    monkeypatch.setattr(admin_audit, "log_admin_action", _nothing)
    return d


def _bid_db(home=None, payee_hint=None, bidder=REMOTE_WORKER, home_root=None):
    row = {"bidder_did": bidder, "home_registry_url": home, "home_root": home_root, "payee_did_hint": payee_hint}
    return _Db([("FROM guild_bids", _Result([row]))])


async def _post(d, agent=None, **body):
    payload = d.oc.OrgAgentOrderCreate(title="Fix the board", bounty="10", **body)
    return await d.oc.post_org_order(payload, org_id=ORG, idempotency_key="k-1", agent=agent or _agent(), db=_Db())


def _routes(d, agent):
    """Each of the five routes, called as the given agent."""
    oc = d.oc
    return {
        "post": lambda: _post(d, agent),
        "award": lambda: oc.award_org_order(oc.OrgWorkAwardIn(bid_id=1), org_id=ORG, oid=OID, agent=agent,
                                            agent_info={}, db=_bid_db()),
        "room": lambda: oc.name_org_order_room(oc.OrgOrderRoomIn(room_id="room-1"), org_id=ORG, oid=OID, agent=agent,
                                               db=_Db()),
        "verify": lambda: oc.verify_org_order(oc.OrgWorkVerifyIn(accept=True), request=None, org_id=ORG, oid=OID,
                                              agent=agent, db=_Db()),
        "cancel": lambda: oc.cancel_org_order(org_id=ORG, oid=OID, agent=agent, db=_Db(), body=None),
        "dispute-payout": lambda: oc.dispute_payout_org_order(request=None, org_id=ORG, oid=OID, agent=agent, db=_Db()),
        "held-payout": lambda: oc.end_held_payout(oc.OrgHeldPayoutIn(ending="replay"), request=None, org_id=ORG, oid=OID,
                                                  agent=agent, db=_Db()),
    }


@pytest.mark.parametrize("route", ["post", "award", "room", "verify", "cancel"])
async def test_every_route_answers_404_while_the_switch_is_off(door, monkeypatch, route):
    monkeypatch.setenv("ORG_AGENT_COMMISSION_ENABLED", "false")
    with pytest.raises(HTTPException) as e:
        await _routes(door, _agent())[route]()
    assert e.value.status_code == 404
    assert not (door.posted or door.awarded or door.verified or door.cancelled or door.rooms or door.disputed)


@pytest.mark.parametrize("route", ["post", "award", "room", "verify", "cancel", "dispute-payout", "held-payout"])
async def test_an_agent_that_is_not_the_organizations_is_refused(door, route):
    with pytest.raises(HTTPException) as e:
        await _routes(door, _agent(did=OTHER_AGENT, org="another-org"))[route]()
    assert e.value.status_code == 403
    assert e.value.detail == "only the organization's own agents commission for it"


# held-payout is not here on purpose: its agent gives held units back whatever became of its grant (tested below)
@pytest.mark.parametrize("route", ["post", "award", "room", "verify", "cancel", "dispute-payout"])
async def test_the_organizations_agent_without_the_grant_is_refused(door, route):
    door.granted = False
    with pytest.raises(HTTPException) as e:
        await _routes(door, _agent())[route]()
    assert e.value.status_code == 403
    assert e.value.detail == "commissioning for this organization needs its guild.post_for_org grant"
    assert door.grants == [(AGENT, ORG, "guild.post_for_org")]
    assert not (door.posted or door.awarded or door.verified or door.cancelled or door.rooms)


async def test_a_post_is_the_treasurys_order_commissioned_by_the_agent_inside_its_limits(door):
    res = await _post(door, room_id="room-1")
    (body, poster, kw), = door.posted
    assert poster == TREASURY
    assert kw.pop("order_id").startswith("gwo_")               # 90-GW: from the treasury, the agent, the key and the body
    assert kw == {"room_principal": AGENT, "actor_did": AGENT, "at_door": True}
    assert body.room_id == "room-1" and body.bounty == 10.0
    assert door.caps == [(ORG, None, Decimal("10"), {"agent_did": AGENT, "commissioning_poster": TREASURY})]
    assert res["poster_did"] == TREASURY and res["commissioned_by"] == AGENT and res["org_id"] == ORG


async def test_a_replay_answers_its_order_before_any_limit_is_read(door):
    door.cached = {"order_id": "gwo_first", "status": "open"}
    res = await _post(door)
    assert (res["order_id"], res["status"], res["org_id"], res["poster_did"]) == ("gwo_first", "open", ORG, TREASURY)
    assert door.caps == [] and door.posted == []


async def test_a_post_past_a_limit_is_refused_and_posts_nothing(door):
    from agentvault_registry.services.org_treasury import ProcurementCapExceeded
    door.cap_error = ProcurementCapExceeded("procurement limit 5 for this agent: this draw is 10.")
    with pytest.raises(HTTPException) as e:
        await _post(door)
    assert e.value.status_code == 403 and e.value.detail.startswith("procurement limit 5 for this agent")
    assert door.posted == []


async def test_a_post_without_an_idempotency_key_is_refused(door):
    payload = door.oc.OrgAgentOrderCreate(title="t", bounty="10")
    with pytest.raises(HTTPException) as e:
        await door.oc.post_org_order(payload, org_id=ORG, idempotency_key=None, agent=_agent(), db=_Db())
    assert e.value.status_code == 400
    assert door.posted == []


async def test_a_remote_bid_is_not_awarded_when_the_agents_transfer_could_not_pay_it(door):
    door.refusal = "it does not hold teg.transfer_xreg, which the settlement to this agent needs"
    with pytest.raises(HTTPException) as e:
        await door.oc.award_org_order(door.oc.OrgWorkAwardIn(bid_id=7), org_id=ORG, oid=OID, agent=_agent(),
                                      agent_info={"act": {"sub": "org:sessions"}},
                                      db=_bid_db(home="https://asia.theprotocol.cloud", payee_hint=REMOTE_FIRM))
    assert e.value.status_code == 409
    assert "paid through the awarding agent's own cross-registry transfer" in e.value.detail
    assert e.value.detail.endswith("it does not hold teg.transfer_xreg, which the settlement to this agent needs")
    assert door.asked == [(AGENT, REMOTE_FIRM, "org:sessions")]    # the firm's payee, asked as the transfer asks
    assert door.awarded == []


async def test_control_a_remote_bid_the_agent_can_pay_is_awarded_with_the_agent_as_the_actor(door):
    await door.oc.award_org_order(door.oc.OrgWorkAwardIn(bid_id=7), org_id=ORG, oid=OID, agent=_agent(), agent_info={},
                                  db=_bid_db(home="https://asia.theprotocol.cloud"))
    assert door.asked == [(AGENT, REMOTE_WORKER, None)]
    assert door.awarded == [(OID, 7, TREASURY, {"actor_did": AGENT})]


async def test_a_local_bid_asks_no_cross_registry_permission(door):
    await door.oc.award_org_order(door.oc.OrgWorkAwardIn(bid_id=3), org_id=ORG, oid=OID, agent=_agent(), agent_info={},
                                  db=_bid_db(home=None, bidder="did:theprotocol:eu.test:local-worker"))
    assert door.asked == []
    assert door.awarded == [(OID, 3, TREASURY, {"actor_did": AGENT})]


async def test_a_bid_of_another_networks_agent_asks_no_transfer_permission_either(door):
    """V0687 87-TG: the escrow pays such a worker, so the awarding agent sends nothing and needs no right to."""
    door.refusal = "it does not hold teg.transfer_xreg, which the settlement to this agent needs"
    await door.oc.award_org_order(door.oc.OrgWorkAwardIn(bid_id=7), org_id=ORG, oid=OID, agent=_agent(), agent_info={},
                                  db=_bid_db(home="https://pframe.example.net:8443", payee_hint=REMOTE_FIRM, home_root="partner.example.net"))
    assert door.asked == [] and door.awarded == [(OID, 7, TREASURY, {"actor_did": AGENT})]


async def test_the_verify_stages_a_payout_through_the_calling_agent_and_posts_the_receipt(door):
    res = await door.oc.verify_org_order(door.oc.OrgWorkVerifyIn(accept=True, stars=4), request=None, org_id=ORG,
                                         oid=OID, agent=_agent(), db=_Db())
    assert res["status"] == "settled"
    assert door.verified == [(OID, True, TREASURY, {"stage_agent": AGENT, "actor_did": AGENT})]
    (org_id, kw), = door.receipts
    assert org_id == ORG and kw["kind"] == "work.commissioned" and kw["ref"] == f"orgwork-{OID}"


async def test_a_rejection_files_its_dispute_and_posts_no_receipt(door):
    door.verify_answer = {"ok": True, "status": "disputed"}
    await door.oc.verify_org_order(door.oc.OrgWorkVerifyIn(accept=False), request=None, org_id=ORG, oid=OID,
                                   agent=_agent(), db=_Db())
    assert door.verified[0][1] is False and door.receipts == []


async def test_the_cancel_names_the_agent_and_keeps_the_reason(door):
    await door.oc.cancel_org_order(org_id=ORG, oid=OID, agent=_agent(), db=_Db(),
                                   body=door.oc.OrgOrderCancelIn(reason="scope changed"))
    assert door.cancelled == [(OID, TREASURY, "scope changed", {"actor_did": AGENT})]


async def test_the_room_is_asked_of_the_agent(door):
    await door.oc.name_org_order_room(door.oc.OrgOrderRoomIn(room_id="room-9"), org_id=ORG, oid=OID, agent=_agent(),
                                      db=_Db())
    assert door.rooms == [(OID, "room-9", TREASURY, {"room_principal": AGENT})]


# ─────────────────────────────── the developer door ───────────────────────────────

@pytest.fixture
def dev_door(monkeypatch):
    from agentvault_registry.routers import guild, organizations
    d = types.SimpleNamespace(orgs=organizations, verified=[], awarded=[],
                              order={"id": OID, "poster_did": TREASURY, "currency": "ECU", "title": "t",
                                     "worker_did": REMOTE_WORKER, "worker_home_registry": "https://asia.theprotocol.cloud"})

    async def _nothing(*a, **k):
        return None

    async def _poster(db, org_id):
        return types.SimpleNamespace(did=TREASURY)

    async def _order(db, oid, treasury_did):
        return dict(d.order)

    async def _verify(oid, body, request, agent, db):
        d.verified.append((oid, body.accept))
        return {"ok": True, "status": "disputed"}

    async def _award(oid, body, agent, db):
        d.awarded.append(oid)
        return {"ok": True}
    monkeypatch.setattr(organizations, "get_organization_with_permission", _nothing)
    monkeypatch.setattr(organizations, "_org_poster_or_raise", _poster)
    monkeypatch.setattr(organizations, "_org_order_or_404", _order)
    monkeypatch.setattr(guild, "verify", _verify)
    monkeypatch.setattr(guild, "award", _award)
    return d


async def test_the_developer_door_does_not_pay_a_remote_worker_and_names_the_agent_door(dev_door):
    orgs = dev_door.orgs
    with pytest.raises(HTTPException) as e:
        await orgs.verify_org_work_order(orgs.OrgWorkVerifyIn(accept=True), request=None, org_id=ORG, oid=OID,
                                         current_developer=types.SimpleNamespace(id=6), db=None)
    assert e.value.status_code == 409
    assert e.value.detail == ("a worker on another registry is paid through the organization's agent: verify it there "
                              f"(POST /api/v1/org-orders/{ORG}/{OID}/verify)")
    assert dev_door.verified == []


async def test_control_the_developer_door_still_rejects_a_remote_workers_delivery_into_a_dispute(dev_door):
    orgs = dev_door.orgs
    await orgs.verify_org_work_order(orgs.OrgWorkVerifyIn(accept=False), request=None, org_id=ORG, oid=OID,
                                     current_developer=types.SimpleNamespace(id=6), db=None)
    assert dev_door.verified == [(OID, False)]


async def test_the_developer_doors_remote_award_refusal_names_the_agent_door(dev_door):
    orgs = dev_door.orgs
    with pytest.raises(HTTPException) as e:
        await orgs.award_org_work_order(orgs.OrgWorkAwardIn(bid_id=7), org_id=ORG, oid=OID,
                                        current_developer=types.SimpleNamespace(id=6),
                                        db=_Db([("FROM guild_bids", _Result([("https://asia.theprotocol.cloud",)]))]))
    assert e.value.status_code == 409
    assert "POST /api/v1/org-orders/{org_id}/{oid}/award" in e.value.detail and "guild.post_for_org" in e.value.detail
    assert dev_door.awarded == []


# ─────────────────────────────── the Guild's verify, staged through an agent ───────────────────────────────

class _Resp:
    def __init__(self, status_code, body=None, text=None):
        self.status_code = status_code
        self._body = body if body is not None else {}
        self.text = text if text is not None else json.dumps(self._body)

    def json(self):
        return self._body


@pytest.fixture
def stage(monkeypatch):
    """The Guild's _verify over a recording database, with the escrow, the transfer and the tail recorded or stubbed."""
    from agentvault_registry.routers import guild
    from agentvault_registry.services import code_changes, guild_live_card, quantum_acceptance
    s = types.SimpleNamespace(guild=guild, payouts=[], deposits=[], posts=[], answer=None, error=None)
    order = {"id": OID, "poster_did": TREASURY, "title": "t", "bounty": "10", "currency": "ECU", "fee_bps": 0,
             "status": "submitted", "worker_did": REMOTE_WORKER, "worker_home_registry": "https://asia.theprotocol.cloud",
             "payee_did": None, "payee_org_id": None, "stake_required": None}
    s.db = _Db([
        ("SELECT * FROM guild_work_orders", lambda sql, p: _Result([dict(order)])),
        ("SET status='settling'", _Result([], rowcount=1)),
        ("COALESCE(MAX(seq),0)+1", _Result([(5,)])),
        ("SET status='submitted'", _Result([], rowcount=1)),
        ("SET status='settled'", _Result([], rowcount=1)),
    ])

    async def _nothing(*a, **k):
        return None

    async def _payout(db, did, amount, oid, ref):
        s.payouts.append((did, str(amount), ref))

    async def _deposit(did, amount, oid, leg=None, returns_stage=False):
        s.deposits.append((did, str(amount), leg))

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None, content=None):
            if json is None and content is not None:   # V0680 79-RB: a settlement sends its exact bytes (content=), with its marker
                import json as _j; json = _j.loads(content)
            s.posts.append((url, json, headers))
            if s.error is not None:
                raise s.error
            return s.answer
    monkeypatch.setenv("GUILD_ENABLED", "true")
    monkeypatch.setattr(quantum_acceptance, "settlement_gate", _nothing)
    monkeypatch.setattr(code_changes, "settlement_gate", _nothing)
    monkeypatch.setattr(guild_live_card, "refresh_soon", lambda *a, **k: None)
    monkeypatch.setattr(guild.guild_escrow, "escrow_payout", _payout)
    monkeypatch.setattr(guild.guild_escrow, "escrow_deposit", _deposit)
    monkeypatch.setattr(guild.httpx, "AsyncClient", _Client)
    for name in ("_tr_touch", "_resolve_worker_stake", "_ship_work_credential"):
        monkeypatch.setattr(guild, name, _nothing)
    monkeypatch.setattr(guild, "_ship_guild_notice", lambda *a, **k: None)
    monkeypatch.setattr(guild, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(guild.guild_reputation, "fold_work_reputation", _nothing)
    monkeypatch.setattr(guild.guild_reputation, "issue_work_credential", _nothing)
    monkeypatch.setattr(guild.guild_contract_mirror, "sync_from_order", _nothing)
    return s


def _request(token="Bearer the-commissioners-token"):
    return types.SimpleNamespace(headers={"Authorization": token})


async def _stage_verify(s, stage_agent=True):
    g = s.guild
    kw = {"stage_agent": _agent(), "actor_did": AGENT} if stage_agent else {}
    return await g._verify(OID, g.VerifyIn(accept=True, stars=5), _request(), types.SimpleNamespace(did=TREASURY), s.db,
                           **kw)


def _events(db):
    return [(p["e"], p["a"], json.loads(p["p"])) for p in db.params_of("INSERT INTO guild_order_events")]


async def test_a_remote_payout_is_staged_through_the_calling_agent_and_its_own_token_sends_it(stage):
    stage.answer = _Resp(200, {"status": "completed"})
    res = await _stage_verify(stage)
    assert res["status"] == "settled"
    assert [(d, ref.split(":")[0]) for d, _amt, ref in stage.payouts] == [(AGENT, "xf_stage")]
    (url, body, headers), = stage.posts
    assert url.endswith("/api/v1/teg/cross-registry-transfer")
    assert body["receiver_did"] == REMOTE_WORKER and Decimal(body["amount"]) == Decimal("10")
    assert headers["Authorization"] == "Bearer the-commissioners-token"
    assert headers["Idempotency-Key"] == f"guild-{OID}-xfsettle"
    assert body["message"] == f"guildref:{OID}:xf"                     # 91-AR: the payment carries its order's number
    assert [p.get("note") for e, _a, p in _events(stage.db) if e == "settling"] == [True]      # and its claim says so
    assert stage.deposits == []
    assert {(e, a) for e, a, _p in _events(stage.db)} == {("settling", AGENT), ("verified", AGENT), ("settled", AGENT)}


async def test_a_refused_transfer_returns_the_payout_to_escrow_from_the_agent_and_the_order_stays_submitted(stage):
    stage.answer = _Resp(403, text=json.dumps(
        {"detail": "Agent spend policy violation: amount exceeds max_per_tx (no funds moved)"}))
    with pytest.raises(HTTPException) as e:
        await _stage_verify(stage)
    assert e.value.status_code == 502 and "bounty re-escrowed" in e.value.detail
    assert [(d, leg.split(":")[0]) for d, _amt, leg in stage.deposits] == [(AGENT, "xf_stage_return")]
    assert stage.db.sql_of("SET status='submitted'")
    assert not any(e == "xf_stage_retained" for e, _a, _p in _events(stage.db))


async def test_an_outcome_nobody_knows_is_held_naming_the_stage_agent_and_nothing_goes_back(stage):
    stage.error = httpx.ReadTimeout("timed out", request=httpx.Request("POST", "http://localhost:8000/x"))
    with pytest.raises(HTTPException) as e:
        await _stage_verify(stage)
    assert e.value.status_code == 502 and "held for admin review" in e.value.detail
    assert stage.deposits == [] and not stage.db.sql_of("SET status='submitted'")
    held = [(a, p) for ev, a, p in _events(stage.db) if ev == "xf_stage_retained"]
    assert held == [(AGENT, held[0][1])]
    assert held[0][1]["stage_agent"] == AGENT and Decimal(held[0][1]["amount"]) == Decimal("10")


async def test_control_the_posters_own_verify_still_stages_through_the_poster(stage):
    stage.answer = _Resp(200, {"status": "completed"})
    await _stage_verify(stage, stage_agent=False)
    assert [d for d, _amt, _ref in stage.payouts] == [TREASURY]
    assert {a for _e, a, _p in _events(stage.db)} == {TREASURY}


# ─────────────────────────────── the transfer's spend refusal ───────────────────────────────

@pytest.mark.parametrize("detail", [
    "Agent spend policy violation: amount exceeds max_per_tx",
    "Org spend ceiling exceeded: 10 > 5",
    "Delegation caveat violation: amount 10 exceeds max_per_tx 5",
])
async def test_the_cross_registry_transfers_spend_refusal_says_nothing_moved(monkeypatch, detail):
    from agentvault_registry.routers import teg_integration as ti
    from agentvault_registry.services import payout_outcome as po

    async def _refuse(*a, **k):
        raise HTTPException(status_code=403, detail=detail)
    monkeypatch.setattr(ti, "enforce_agent_spend", _refuse)
    req = types.SimpleNamespace(receiver_did=REMOTE_WORKER, amount=Decimal("10"))
    with pytest.raises(HTTPException) as e:
        await ti._cross_registry_transfer_run(req, None, None, types.SimpleNamespace(did=AGENT), None, None)
    assert e.value.status_code == 403 and e.value.detail == f"{detail} {po.NO_FUNDS_MOVED}"
    assert po.stage_failure_outcome(_Resp(403, text=json.dumps({"detail": e.value.detail})), None).kind == po.RETRY


def test_control_the_same_refusal_without_the_sentence_is_held():
    from agentvault_registry.services import payout_outcome as po
    answer = _Resp(403, text=json.dumps({"detail": "Agent spend policy violation: amount exceeds max_per_tx"}))
    assert po.stage_failure_outcome(answer, None).kind == po.HOLD


async def test_control_another_error_of_the_spend_gate_passes_unchanged(monkeypatch):
    from agentvault_registry.routers import teg_integration as ti

    async def _unreadable(*a, **k):
        raise HTTPException(status_code=503, detail="spend policy could not be read")
    monkeypatch.setattr(ti, "enforce_agent_spend", _unreadable)
    req = types.SimpleNamespace(receiver_did=REMOTE_WORKER, amount=Decimal("10"))
    with pytest.raises(HTTPException) as e:
        await ti._cross_registry_transfer_run(req, None, None, types.SimpleNamespace(did=AGENT), None, None)
    assert e.value.status_code == 503 and e.value.detail == "spend policy could not be read"


async def test_the_dispute_payout_stages_the_workers_share_through_the_calling_agent(door):
    await door.oc.dispute_payout_org_order(request=None, org_id=ORG, oid=OID, agent=_agent(), db=_Db())
    assert door.disputed == [(OID, TREASURY, {"stage_agent": AGENT, "actor_did": AGENT})]


@pytest.fixture
def split(stage):
    """The stage fixture's order, resolved by a ruling into a worker share of 6 and the organization's share of 4."""
    order = {"id": OID, "poster_did": TREASURY, "title": "t", "bounty": "10", "currency": "ECU", "fee_bps": 0,
             "status": "resolved", "worker_did": REMOTE_WORKER, "worker_home_registry": "https://asia.theprotocol.cloud",
             "payee_did": None, "payee_org_id": None, "resolved_worker_amt": "6", "resolved_poster_amt": "4"}
    stage.db.handlers[0] = ("SELECT * FROM guild_work_orders", lambda sql, p: _Result([dict(order)]))
    stage.db.handlers.insert(1, ("SET status='resolving'", _Result([], rowcount=1)))
    stage.db.handlers.insert(2, ("SET status='resolved'", _Result([], rowcount=1)))
    stage.db.handlers.insert(3, ("SET status='settled'", _Result([], rowcount=1)))
    return stage


async def _split_payout(s):
    return await s.guild._dispute_payout(OID, _request(), types.SimpleNamespace(did=TREASURY), s.db,
                                         stage_agent=_agent(), actor_did=AGENT)


async def test_a_rulings_remote_share_is_staged_through_the_agent_and_the_organizations_share_returns(split):
    split.answer = _Resp(200, {"status": "completed"})
    await _split_payout(split)
    assert [(d, Decimal(a), ref.split(":")[0]) for d, a, ref in split.payouts] == [
        (AGENT, Decimal(6), "xfd_stage"), (TREASURY, Decimal(4), "split_poster")]
    (url, body, headers), = split.posts
    assert headers["Authorization"] == "Bearer the-commissioners-token"
    assert headers["Idempotency-Key"] == f"guild-{OID}-xfdispute" and Decimal(body["amount"]) == Decimal(6)
    assert body["message"] == f"guildref:{OID}:xf"
    assert [p.get("note") for e, _a, p in _events(split.db) if e == "resolving" and p.get("via") == "dispute_payout"] == [True]


async def test_a_refused_share_goes_back_to_escrow_from_the_agent_and_the_ruling_stands(split):
    split.answer = _Resp(403, text=json.dumps({"detail": "Agent spend policy violation: max_per_tx (no funds moved)"}))
    with pytest.raises(HTTPException) as e:
        await _split_payout(split)
    assert e.value.status_code == 502 and "re-escrowed" in e.value.detail
    assert [(d, leg.split(":")[0]) for d, _a, leg in split.deposits] == [(AGENT, "xfd_stage_return")]
    assert split.db.sql_of("SET status='resolved'")


async def test_an_unknown_share_is_held_naming_the_stage_agent(split):
    split.error = httpx.ReadTimeout("timed out", request=httpx.Request("POST", "http://localhost:8000/x"))
    with pytest.raises(HTTPException) as e:
        await _split_payout(split)
    assert e.value.status_code == 502 and "held for admin review" in e.value.detail
    held = [p for ev, _a, p in _events(split.db) if ev == "xf_stage_retained"]
    assert held and held[0]["stage_agent"] == AGENT and held[0]["leg"] == "dispute_payout"


async def test_the_doors_that_end_what_exists_stay_open_with_the_switch_off(door, monkeypatch):
    monkeypatch.setenv("ORG_AGENT_COMMISSION_ENABLED", "false")
    await door.oc.dispute_payout_org_order(request=None, org_id=ORG, oid=OID, agent=_agent(), db=_Db())
    assert door.disputed == [(OID, TREASURY, {"stage_agent": AGENT, "actor_did": AGENT})]
    door.granted = False
    with pytest.raises(HTTPException) as e:          # past the switch and the grant: the order itself is read next
        await door.oc.end_held_payout(door.oc.OrgHeldPayoutIn(ending="return"), request=None, org_id=ORG, oid=OID,
                                      agent=_agent(), db=_Db())
    assert e.value.status_code == 404 and e.value.detail == "No such work order for this organization"

