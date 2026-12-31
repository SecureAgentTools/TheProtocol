"""V0677 77-WF1 (order gwo_9868cd8c59f6ccd83a49956b; DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part WF1): a workflow can belong to an
organization, and its run posts each step through the organization's door.

The door's post path (routers/org_commission.py) is ONE function, `commission_post`: the route and the workflow engine (services/workflows.py)
both call it, so every step of a run meets the door's checks in the door's order: who may commission (the organization's own agent with its
guild.post_for_org grant, checked at each post), the Idempotency-Key (derived from the workflow and the step), the replay, the limits, the
treasury's balance, then the Guild's post with the treasury as the poster. A refused post parks the step with the registry's sentence and is
never posted again by advance; an agent's own workflow posts as before. The run's room carries every step's order and one live progress card.

Over SQLite (the workflow tables as a migration makes them, by hand: they have no ORM model), with the door's outside effects stubbed as
tests/test_org_commission.py stubs them. The rows, the grants and the real limits run on a REAL Postgres in test_org_workflows_v0677_db.py.
Red before: no commission_post, no organization on a workflow, no parked step, no run card.
"""
from __future__ import annotations

import ast
import asyncio
import datetime as _dt
import json
import pathlib
import sqlite3
import types
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from agentvault_registry import models
from agentvault_registry.background_tasks import leader
from agentvault_registry.routers import guild as G
from tests._sqlite_db import sqlite_db
from tests._doubles import no_open_transfers

sqlite3.register_adapter(Decimal, str)
REAL_POST_ORDER = G._post_order          # the Guild's own post, before the rig stubs it (the escrow's refusals are read through it)

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry"
ORG, OTHER_ORG = "org-sessions", "org-elsewhere"
COMMISSIONER = "did:theprotocol:eu.test:commissioner"
COLLEAGUE = "did:theprotocol:eu.test:colleague"           # the same organization, its grant too
STRANGER = "did:theprotocol:eu.test:stranger"             # another organization's agent
OWNER = "did:theprotocol:eu.test:own-owner"               # an agent's own workflow
TREASURY = "did:theprotocol:orgtreasury-sessions-0001"
ROOM = "11111111-2222-3333-4444-555555555555"
GRANT_SENTENCE = "commissioning for this organization needs its guild.post_for_org grant"


class _Redis:
    def __init__(self):
        self.kv = {}

    async def set(self, key, value, ex=None, nx=False):
        if nx and key in self.kv:
            return None
        self.kv[key] = value
        return True

    async def get(self, key):
        return self.kv.get(key)

    async def delete(self, key):
        self.kv.pop(key, None)


def _tables():
    db = sqlite_db(models.Developer, models.Agent, models.AgentCard)
    s = db.sync
    s.connection().connection.dbapi_connection.create_function("now", 0, lambda: _dt.datetime.now(_dt.timezone.utc).isoformat(" "))
    s.add(models.Developer(id=1, name="d1", email="d1@example.test", hashed_password="x"))
    for n, did in enumerate((COMMISSIONER, COLLEAGUE, STRANGER, OWNER), start=1):
        s.add(models.Agent(id=n, did=did, client_id=f"c{n}", hashed_client_secret="x", creator_developer_id=1, status="active"))
    s.commit()
    s.execute(text("CREATE TABLE guild_work_orders (id TEXT PRIMARY KEY, poster_did TEXT, status TEXT, worker_did TEXT, deliverable TEXT, "
                   "announce_conversation_id TEXT, acceptance_kind TEXT, acceptance_state TEXT, bounty NUMERIC, posted_bounty NUMERIC)"))   # V0677 77-WF3: the run reads A10's copy of the order's test
    s.execute(text("CREATE TABLE guild_order_events (order_id TEXT, seq INTEGER, event_type TEXT, actor_did TEXT, payload TEXT)"))   # V0677 77-WF2: the pass rule reads the settle event
    s.execute(text("""CREATE TABLE agent_workflows (id TEXT PRIMARY KEY, owner_did TEXT, title TEXT, ruleset TEXT, ruleset_hash TEXT,
        total_budget NUMERIC, currency TEXT, status TEXT DEFAULT 'draft', created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT DEFAULT CURRENT_TIMESTAMP, template_id TEXT, template_version INTEGER, template_content_hash TEXT,
        organization_id TEXT, commissioner_did TEXT, started_at TEXT, room_id TEXT, card_message_id TEXT,
        commissioner_permit_id INTEGER)"""))   # 78-CF: migration 0299
    s.execute(text("""CREATE TABLE agent_workflow_steps (id INTEGER PRIMARY KEY AUTOINCREMENT, workflow_id TEXT, position INTEGER,
        step_key TEXT, role TEXT, spec TEXT, acceptance TEXT, budget NUMERIC, deadline_seconds INTEGER, ruleset TEXT, input_from TEXT,
        order_id TEXT, output_hash TEXT, receipt TEXT, parked_reason TEXT, parked_at TEXT,
        depends_on TEXT, attempt INTEGER NOT NULL DEFAULT 1, skipped_at TEXT, skipped_by TEXT,
        test TEXT)"""))   # V0677 77-WF2's four, and 77-WF3's step test (migration 0295)
    s.commit()
    return db


def _agent(did=COMMISSIONER, org=ORG):
    return types.SimpleNamespace(did=did, organization_id=org)


@pytest.fixture
def rig(monkeypatch):
    """The workflow engine over SQLite, the door's real commission_post, and every outside effect of the door recorded or stubbed."""
    no_open_transfers(monkeypatch)      # 91-SI: no database behind the deposit's row, which the door takes before it asks
    from agentvault_registry.routers import organizations
    from agentvault_registry.routers import org_commission as oc
    from agentvault_registry.services import admin_audit, escrow, org_treasury, organization_service, workflow_live_card
    from agentvault_registry.services import workflows as W
    from agentvault_registry.services.idempotency import cache
    from agentvault_registry.services.exchange_service import mover
    r = types.SimpleNamespace(W=W, oc=oc, db=_tables(), redis=_Redis(), granted={COMMISSIONER: True, COLLEAGUE: True}, caps=[], cap_error=None,
                              posted=[], lookups=[], stored=[], cache={}, audit_rows=[], org_events=[], cards=[], ids=[], fail_post=set(),
                              store_error=None, balance=Decimal(1000))
    monkeypatch.setenv("GUILD_ENABLED", "true")
    monkeypatch.setenv("ORG_AGENT_COMMISSION_ENABLED", "true")
    monkeypatch.setenv("ORG_WORKFLOWS_ENABLED", "true")

    async def _get_redis():
        return r.redis

    async def _grant(db, did, org_id, permission):
        assert permission == "guild.post_for_org"
        return org_id == ORG and r.granted.get(did, False)

    async def _poster(db, org_id):
        return types.SimpleNamespace(did=TREASURY)

    async def _lookup(scope, key, body, principal=None):
        r.lookups.append((scope, key, principal))
        return r.cache.get((scope, key, principal)), None

    async def _store(scope, key, body, response, principal=None):
        if r.store_error is not None:
            raise r.store_error
        r.cache[(scope, key, principal)] = dict(response)
        r.stored.append((scope, key, principal))

    async def _cap(db, org_id, developer_id, amount, **kw):
        r.caps.append((org_id, developer_id, amount, kw))
        if r.cap_error is not None:
            raise r.cap_error

    async def _balance(did):
        return r.balance

    def _new_id():
        r.ids.append(f"gwo_wf{len(r.ids) + 1}")
        return r.ids[-1]

    async def _post(body, agent, db, *, order_id=None, room_principal=None, actor_did=None, request=None, at_door=False):
        assert at_door is False                  # a run's post is not at a door: the run keeps the raw error
        r.posted.append((body, agent.did, {k: getattr(v, "did", v) for k, v in
                                           (("order_id", order_id), ("room_principal", room_principal), ("actor_did", actor_did)) if v is not None}))
        if len(r.posted) in r.fail_post:
            raise RuntimeError("the TEG did not answer")
        await db.execute(text("INSERT INTO guild_work_orders (id, poster_did, status, announce_conversation_id) VALUES (:i, :p, 'open', :room)"),
                         {"i": order_id, "p": agent.did, "room": body.room_id})
        await db.commit()
        return {"order_id": order_id, "status": "open", "room_id": body.room_id}

    async def _audit(db, **kw):
        r.audit_rows.append(kw)

    async def _org_event(event_type, org_id, data):
        r.org_events.append((event_type, org_id, data))

    async def _room_ok(db, room, agent):          # the Guild's room check reads the chat tables: its own tests, and the real-Postgres file here
        return None
    monkeypatch.setattr(leader, "get_redis", _get_redis)
    monkeypatch.setattr(G, "_room_refusal", _room_ok)
    monkeypatch.setattr(G, "_org_grant_exists", _grant)
    monkeypatch.setattr(G, "new_order_id", _new_id)
    monkeypatch.setattr(G, "_post_order", _post)
    async def _moved(db, refs):                  # 90-GW: the ledger's rows (asked for a short balance, a used-up limit, a cancel)
        return {ref: r.on_ledger[ref] for ref in refs if ref in r.on_ledger}
    r.on_ledger = {}
    monkeypatch.setattr(escrow, "moved_under", _moved)
    monkeypatch.setattr(organizations, "_org_poster_or_raise", _poster)
    monkeypatch.setattr(cache, "idempotency_lookup", _lookup)
    monkeypatch.setattr(cache, "idempotency_store", _store)
    monkeypatch.setattr(org_treasury, "_procurement_cap_or_raise", _cap)
    monkeypatch.setattr(mover, "agent_balance", _balance)
    monkeypatch.setattr(admin_audit, "log_admin_action", _audit)
    monkeypatch.setattr(organization_service, "_emit_org_event", _org_event)
    monkeypatch.setattr(workflow_live_card, "refresh_soon", lambda wid: r.cards.append(wid))
    return r


def _body(**kw):
    b = {"title": "The wave", "total_budget": 30, "organization_id": ORG,
         "steps": [{"key": "build", "role": "builder", "budget": 10, "spec": "build it"},
                   {"key": "review", "role": "reviewer", "budget": 10, "input_from": "build"}]}
    b.update(kw)
    return {k: v for k, v in b.items() if v is not None}


async def _make(r, agent=None, **kw):
    a = agent or _agent()
    return await r.W.create(r.db, a.did, _body(**kw), agent=a)


async def _step(r, wid, key):
    row = (await r.db.execute(text("SELECT * FROM agent_workflow_steps WHERE workflow_id=:w AND step_key=:k"), {"w": wid, "k": key})).mappings().first()
    return dict(row)


async def _settle(r, oid, deliverable=None):
    await r.db.execute(text("UPDATE guild_work_orders SET status='settled', worker_did=:w, deliverable=:d WHERE id=:o"),
                       {"w": "did:theprotocol:eu.test:a-worker", "d": json.dumps(deliverable or {"text": "done"}), "o": oid})
    await r.db.commit()


# ─────────────────────────────── one function, two callers ───────────────────────────────

async def test_the_door_route_posts_through_the_one_service_function(rig, monkeypatch):
    seen = []

    async def _spy(db, org_id, agent, payload, idempotency_key, **kw):
        seen.append((org_id, agent.did, payload.title, idempotency_key, kw))
        return {"order_id": "gwo_route", "status": "open"}
    monkeypatch.setattr(rig.oc, "commission_post", _spy)
    payload = rig.oc.OrgAgentOrderCreate(title="Fix the board", bounty="10")
    out = await rig.oc.post_org_order(payload, org_id=ORG, idempotency_key="k-1", agent=_agent(), db=rig.db)
    assert out == {"order_id": "gwo_route", "status": "open"}
    # the route adds only the permit the request presents (77-H1; none here): no order id, no run
    assert seen == [(ORG, COMMISSIONER, "Fix the board", "k-1", {"permit": None})]


async def test_a_runs_step_is_posted_through_the_door_as_the_treasury_with_the_commissioner(rig):
    v = await _make(rig, room_id=ROOM)
    wid = v["id"]
    assert v["status"] == "draft" and v["organization"]["id"] == ORG and v["organization"]["commissioner_did"] is None
    out = await rig.W.advance(rig.db, _agent(), wid)
    (body, poster, kw), = rig.posted
    assert poster == TREASURY                                                  # the treasury is the poster
    assert kw == {"order_id": "gwo_wf1", "room_principal": COMMISSIONER, "actor_did": COMMISSIONER}
    assert body.room_id == ROOM and body.bounty == 10.0 and body.title == "[The wave] builder"
    assert "Part of workflow " + wid in body.spec
    # the limits, asked of the commissioner for the treasury (the door's own call), and the key derived from the workflow and the step
    assert rig.caps == [(ORG, None, Decimal("10"), {"agent_did": COMMISSIONER, "commissioning_poster": TREASURY})]
    from agentvault_registry.services.idempotency.cache import agent_caller
    assert rig.lookups == [(f"org_agent_order:{ORG}", rig.W.door_key(wid, "build"), agent_caller(COMMISSIONER))]
    assert rig.W.door_key(wid, "build") == f"workflow-{wid}-build"
    assert out["posted_order_id"] == "gwo_wf1" and out["status"] == "running"
    assert out["organization"]["commissioner_did"] == COMMISSIONER and out["organization"]["started_at"]
    # the commissioner and the run in the audit rows: the admin row and the organization's event
    (row,) = rig.audit_rows
    assert row["actor_id"] == COMMISSIONER and row["action"] == "org.work_order_posted"
    assert row["details"] == {"order_id": "gwo_wf1", "bounty": "10", "title": "[The wave] builder", "workflow_id": wid,
                              "workflow_step": "build", "door": "agent"}
    assert rig.org_events == [("OrganizationWorkOrderPosted", ORG, {"organization_id": ORG, "by_agent_did": COMMISSIONER,
                                                                    "order_id": "gwo_wf1", "workflow_id": wid, "workflow_step": "build"})]
    assert rig.cards == [wid]                                                  # the run's card follows its advance


async def test_the_spend_check_and_the_limits_apply_at_every_post(rig):
    v = await _make(rig)
    await rig.W.advance(rig.db, _agent(), v["id"])
    await _settle(rig, "gwo_wf1")
    await rig.W.advance(rig.db, _agent(), v["id"])
    assert [c[0] for c in rig.caps] == [ORG, ORG] and len(rig.posted) == 2       # asked again for the second step, never carried over
    assert [k for _s, k, _p in rig.lookups] == [rig.W.door_key(v["id"], "build"), rig.W.door_key(v["id"], "review")]


# ─────────────────────────────── a refused post parks ───────────────────────────────

async def test_a_post_past_a_limit_parks_with_the_registrys_sentence_and_is_never_posted_again(rig):
    from agentvault_registry.services.org_treasury import ProcurementCapExceeded
    sentence = "the organization's budget is 10 a day: 6 is committed in the last 24 h, this draw is 10."
    rig.cap_error = ProcurementCapExceeded(sentence)
    v = await _make(rig)
    out = await rig.W.advance(rig.db, _agent(), v["id"])
    assert out["posted_order_id"] is None and out["parked"] == {"step": "build", "sentence": sentence}
    step = out["steps"][0]
    assert step["parked"]["sentence"] == sentence and step["parked"]["at"] and step["needs_attention"] is True and step["order_id"] is None
    assert rig.posted == [] and rig.stored == []                               # nothing posted, nothing moved
    assert (await _step(rig, v["id"], "build"))["order_id"] is None
    rig.cap_error = None                                                        # the limit is raised: advance still does not post it
    again = await rig.W.advance(rig.db, _agent(), v["id"])
    assert again["posted_order_id"] is None and rig.posted == [] and len(rig.caps) == 1      # no retry: the limit was asked once
    assert again["steps"][0]["parked"]["sentence"] == sentence and not rig.redis.kv


@pytest.mark.parametrize("refusal", ["balance", "room"])
async def test_every_refusal_before_the_escrow_parks_the_step_and_clears_its_claim(rig, monkeypatch, refusal):
    v = await _make(rig)
    if refusal == "balance":
        rig.balance = Decimal(4)
        want = "insufficient treasury balance: has 4, needs 10"
    else:
        want = "room_id: the poster's agent does not take part in this room"

        async def _refuse(body, agent, db, **kw):
            raise HTTPException(422, detail=want)
        monkeypatch.setattr(G, "_post_order", _refuse)
    out = await rig.W.advance(rig.db, _agent(), v["id"])
    assert out["parked"] == {"step": "build", "sentence": want}
    assert (await _step(rig, v["id"], "build"))["order_id"] is None and not rig.redis.kv   # nothing moved: the claim is cleared
    assert "kept_order_id" not in out["steps"][0]["parked"]
    assert (await rig.W.cancel(rig.db, _agent(COLLEAGUE), v["id"]))["status"] == "cancelled"   # a parked step without an id holds no cancel


@pytest.mark.parametrize("answer", ["moved, then 400", "the ledger gate"])
async def test_a_refusal_from_the_escrows_answer_parks_the_step_and_keeps_its_id(rig, monkeypatch, answer):
    """Review fix 1: the Guild's real post (routers/guild._post_order) up to its escrow. The TEG can commit the deposit and still answer 400
    (its Window B, the answer kept for a retry under the same key); the Guild turns any answer but 200 into a 402. The step keeps the id
    whose escrow key (guildref:<id>:hold) answers that deposit, never clears it: a new id would take the bounty a second time."""
    from agentvault_registry.services import jurisdiction
    from agentvault_registry.services.ledger_unavailable import MARKER
    moved = []

    async def _deposit(did, amount, oid, *a, **k):
        moved.append((did, Decimal(str(amount)), oid))
        if answer == "the ledger gate":
            raise G.guild_escrow.GuildEscrowError(503, f"{MARKER} the ledger is not taking writes", headers={"Retry-After": "30"})
        raise G.guild_escrow.GuildEscrowError(400, "escrow deposit failed: Treasury receive failed")

    async def _nothing(*a, **k):
        return None

    async def _treasury(db, did):
        return True
    monkeypatch.setattr(G, "_post_order", REAL_POST_ORDER)
    monkeypatch.setattr(G, "_is_org_treasury", _treasury)
    monkeypatch.setattr(jurisdiction, "check_jurisdiction", _nothing)
    no_open_transfers(monkeypatch)      # 91-SI: no database behind the deposit's row
    monkeypatch.setattr(G.guild_escrow, "escrow_deposit", _deposit)
    v = await _make(rig)
    out = await rig.W.advance(rig.db, _agent(), v["id"])
    assert moved == [(TREASURY, Decimal(10), "gwo_wf1")]
    want = ("Escrow failed (insufficient balance?): escrow deposit failed: Treasury receive failed" if answer == "moved, then 400"
            else f"{MARKER} the ledger is not taking writes")
    assert out["posted_order_id"] is None and out["parked"] == {"step": "build", "sentence": want}
    step = await _step(rig, v["id"], "build")
    assert step["order_id"] == "gwo_wf1" and step["parked_reason"] == want                    # the id is kept, not cleared
    sv = out["steps"][0]
    assert sv["order_id"] == "gwo_wf1" and sv["needs_attention"] is True
    assert sv["parked"]["kept_order_id"] == "gwo_wf1" and sv["parked"]["deposit"] == rig.W.KEPT_NOTE
    assert (await rig.db.execute(text("SELECT count(*) FROM guild_work_orders"))).scalar() == 0 and not rig.redis.kv
    again = await rig.W.advance(rig.db, _agent(), v["id"])                                     # parked: never posted again by advance
    assert again["posted_order_id"] is None and len(moved) == 1 and rig.ids == ["gwo_wf1"]


async def test_a_refused_retry_of_a_kept_id_parks_and_still_keeps_the_id(rig):
    """Review fix 3: the first try ends in an error that is not a refusal (its deposit may have moved), the lock runs out, and the retry of
    the same id is refused by a limit. The step parks and still keeps that id: clearing it would cut the deposit off from its key."""
    from agentvault_registry.services.org_treasury import ProcurementCapExceeded
    W = rig.W
    rig.fail_post = {1}
    v = await _make(rig)
    with pytest.raises(RuntimeError):
        await W.advance(rig.db, _agent(), v["id"])
    rig.redis.kv.clear()                                                       # the lock ran out
    sentence = "procurement limit 5 for this agent: this draw is 10."
    rig.cap_error = ProcurementCapExceeded(sentence)
    out = await W.advance(rig.db, _agent(), v["id"])
    assert out["parked"] == {"step": "build", "sentence": sentence}
    step = await _step(rig, v["id"], "build")
    assert step["order_id"] == "gwo_wf1" and step["parked_reason"] == sentence    # kept for its next try
    assert out["steps"][0]["parked"]["kept_order_id"] == "gwo_wf1" and rig.ids == ["gwo_wf1"] and len(rig.posted) == 1


async def test_a_cancel_waits_while_a_parked_step_keeps_an_id(rig):
    """Review fix 4: a parked step that keeps an id may have its bounty in escrow with no order, which neither the Guild's cancel nor its
    reaper can refund: cancelling the run would leave it there for good. The cancel waits while the ledger holds it, naming the step and the
    id; the step's next post (the same id) is the way out."""
    W = rig.W
    rig.fail_post = {1}
    v = await _make(rig)
    with pytest.raises(RuntimeError):
        await W.advance(rig.db, _agent(), v["id"])                              # an error that is not a refusal: the id is kept
    rig.redis.kv.clear()
    rig.granted[COMMISSIONER] = False                                          # the retry is refused before the escrow: the grant went
    out = await W.advance(rig.db, _agent(), v["id"])
    assert out["parked"] == {"step": "build", "sentence": GRANT_SENTENCE}
    assert out["steps"][0]["parked"]["kept_order_id"] == "gwo_wf1"              # the view says the deposit may be held under it
    rig.on_ledger = {"guildref:gwo_wf1:hold": Decimal(10)}                     # 90-GW: and it is: the cancel asks the ledger
    with pytest.raises(HTTPException) as e:
        await W.cancel(rig.db, _agent(COLLEAGUE), v["id"])
    assert e.value.status_code == 409 and e.value.detail == W.HELD_SENTENCE.format(steps="build (order id gwo_wf1)")
    assert (await W.view(rig.db, v["id"]))["status"] == "running"
    rig.on_ledger = {}                                                          # it never moved: no dead end, the run can be cancelled
    rig.redis.kv.clear()
    assert (await W.cancel(rig.db, _agent(COLLEAGUE), v["id"]))["status"] == "cancelled"


async def test_a_retry_of_a_kept_id_reads_no_balance_in_front_of_its_escrow(rig):
    """Review 1, finding 4: an error after the post began keeps the step's id; the treasury then reads less than the bounty (the deposit that
    may have moved lowered it). The retry posts the same id without the door's balance read: the escrow's own key answers a deposit that
    went through. A fresh post (no kept id) still meets the balance read (test_every_refusal_before_the_escrow_parks_the_step_and_clears_its_claim)."""
    W = rig.W
    rig.fail_post = {1}
    v = await _make(rig)
    with pytest.raises(RuntimeError):
        await W.advance(rig.db, _agent(), v["id"])
    rig.redis.kv.clear()
    rig.balance = Decimal(4)
    out = await W.advance(rig.db, _agent(), v["id"])
    assert out["posted_order_id"] == "gwo_wf1" and out.get("parked") is None, out.get("parked")


async def test_the_commissioners_grant_taken_away_the_next_post_parks(rig):
    v = await _make(rig)
    await rig.W.advance(rig.db, _agent(), v["id"])
    await _settle(rig, "gwo_wf1")
    rig.granted[COMMISSIONER] = False                                          # the grant is revoked after the start
    out = await rig.W.advance(rig.db, _agent(), v["id"])
    assert out["steps"][0]["receipt"]                                          # the settled step is still recorded
    assert out["parked"] == {"step": "review", "sentence": GRANT_SENTENCE}
    assert len(rig.posted) == 1 and len(rig.caps) == 1                         # refused before any limit was read


async def test_the_switches_off_refuse_a_start_and_park_a_post(rig, monkeypatch):
    W = rig.W
    monkeypatch.setenv("ORG_WORKFLOWS_ENABLED", "false")
    with pytest.raises(HTTPException) as e:
        await _make(rig)
    assert e.value.status_code == 403 and e.value.detail == W.ORG_OFF and "ORG_WORKFLOWS_ENABLED" in W.ORG_OFF
    monkeypatch.setenv("ORG_WORKFLOWS_ENABLED", "true")
    v = await _make(rig)
    monkeypatch.setenv("ORG_WORKFLOWS_ENABLED", "false")
    with pytest.raises(HTTPException) as e:
        await W.advance(rig.db, _agent(), v["id"])                              # not started: refused, nothing recorded
    assert e.value.status_code == 403 and e.value.detail == W.ORG_OFF
    assert (await W.view(rig.db, v["id"]))["organization"]["commissioner_did"] is None
    monkeypatch.setenv("ORG_WORKFLOWS_ENABLED", "true")
    await W.advance(rig.db, _agent(), v["id"])
    await _settle(rig, "gwo_wf1")
    monkeypatch.setenv("ORG_AGENT_COMMISSION_ENABLED", "false")               # the door's own switch, after the start
    out = await W.advance(rig.db, _agent(), v["id"])
    assert out["parked"] == {"step": "review", "sentence": W.DOOR_OFF} and "ORG_AGENT_COMMISSION_ENABLED" in W.DOOR_OFF
    assert len(rig.posted) == 1
    assert W.org_workflows_enabled() is True
    monkeypatch.delenv("ORG_WORKFLOWS_ENABLED")
    assert W.org_workflows_enabled() is False                                  # off unless set


async def test_the_workflows_switch_off_after_the_start_parks_the_next_step(rig, monkeypatch):
    """The reviews of 77-WF1: ORG_WORKFLOWS_ENABLED is the precise rollback for an engine that posts from a treasury (the door's own switch
    would stop every agent commissioning through it too). Turned off after a run started, the run's next step parks with its sentence and
    nothing is posted, while the door stays on."""
    W = rig.W
    v = await _make(rig)
    await W.advance(rig.db, _agent(), v["id"])
    await _settle(rig, "gwo_wf1")
    monkeypatch.setenv("ORG_WORKFLOWS_ENABLED", "false")
    out = await W.advance(rig.db, _agent(), v["id"])
    assert out["parked"] == {"step": "review", "sentence": W.ORG_OFF} and len(rig.posted) == 1
    assert W._door().commission_enabled() is True


# ─────────────────────────────── who acts ───────────────────────────────

async def test_only_the_runs_commissioner_advances_it_and_a_stranger_cannot_start_it(rig):
    W = rig.W
    v = await _make(rig)
    for who, why in ((_agent(STRANGER, OTHER_ORG), "only the organization's own agents commission for it"),):
        with pytest.raises(HTTPException) as e:
            await W.advance(rig.db, who, v["id"])
        assert e.value.status_code == 403 and e.value.detail == why
    rig.granted[COLLEAGUE] = False
    with pytest.raises(HTTPException) as e:
        await W.advance(rig.db, _agent(COLLEAGUE), v["id"])
    assert e.value.status_code == 403 and e.value.detail == GRANT_SENTENCE
    assert rig.posted == [] and (await W.view(rig.db, v["id"]))["organization"]["commissioner_did"] is None
    rig.granted[COLLEAGUE] = True
    await W.advance(rig.db, _agent(), v["id"])                                 # the commissioner starts it
    with pytest.raises(HTTPException) as e:
        await W.advance(rig.db, _agent(COLLEAGUE), v["id"])                    # a colleague with the grant does not post in its name
    assert e.value.status_code == 403 and COMMISSIONER in e.value.detail
    assert len(rig.posted) == 1


async def test_an_organizations_workflow_is_made_and_read_by_its_agents_through_the_door(rig):
    W = rig.W
    with pytest.raises(HTTPException) as e:
        await W.create(rig.db, STRANGER, _body(), agent=_agent(STRANGER, OTHER_ORG))
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        await W.create(rig.db, COMMISSIONER, _body())                          # no agent: never an organization's workflow on a guess
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        await W.create(rig.db, OWNER, _body(organization_id=None, room_id=ROOM), agent=_agent(OWNER, None))
    assert e.value.status_code == 422 and "room_id" in e.value.detail         # a room is an organization's run's
    v = await _make(rig)
    w = await W._load_workflow(rig.db, v["id"])
    await W.require_reader(rig.db, w, _agent(COLLEAGUE))                       # a colleague with the grant reads it
    with pytest.raises(HTTPException) as e:
        await W.require_reader(rig.db, w, _agent(STRANGER, OTHER_ORG))
    assert e.value.status_code == 403
    own = await W.create(rig.db, OWNER, _body(organization_id=None), agent=_agent(OWNER, None))
    ow = await W._load_workflow(rig.db, own["id"])
    with pytest.raises(HTTPException) as e:
        await W.require_reader(rig.db, ow, _agent(COMMISSIONER))
    assert e.value.status_code == 403 and e.value.detail == "Only the workflow's owner can do this"     # an agent's own: as before


async def test_cancel_waits_for_an_open_order_and_a_parked_step_does_not_hold_it(rig):
    from agentvault_registry.services.org_treasury import ProcurementCapExceeded
    W = rig.W
    v = await _make(rig)
    await W.advance(rig.db, _agent(), v["id"])
    with pytest.raises(HTTPException) as e:
        await W.cancel(rig.db, _agent(), v["id"])
    assert e.value.status_code == 409 and "build" in e.value.detail
    await _settle(rig, "gwo_wf1")
    rig.cap_error = ProcurementCapExceeded("procurement limit 5 for this agent: this draw is 10.")
    await W.advance(rig.db, _agent(), v["id"])                                 # the review step parks
    out = await W.cancel(rig.db, _agent(COLLEAGUE), v["id"])                   # an agent that may commission for it cancels it
    assert out["status"] == "cancelled"
    with pytest.raises(HTTPException) as e:
        await W.cancel(rig.db, _agent(STRANGER, OTHER_ORG), v["id"])
    assert e.value.status_code == 403


@pytest.mark.parametrize("next_step", ["to post", "parked"])
async def test_a_cancel_that_lands_during_an_advance_ends_the_run(rig, monkeypatch, next_step):
    """Review fix 2: a colleague's cancel commits after the commissioner's advance read the run and before it claims the next step. The
    claim finds the run cancelled (the run's row lock, then its status): nothing is posted from the treasury; and an advance with nothing
    to post never writes the run back to running."""
    from agentvault_registry.services.org_treasury import ProcurementCapExceeded
    W = rig.W
    v = await _make(rig)
    await W.advance(rig.db, _agent(), v["id"])
    await _settle(rig, "gwo_wf1")
    if next_step == "parked":
        rig.cap_error = ProcurementCapExceeded("procurement limit 5 for this agent: this draw is 10.")
        await W.advance(rig.db, _agent(), v["id"])                              # the review step parks
    real, fired = W._record_settled, []

    async def _then_a_cancel(db, steps, orders):
        await real(db, steps, orders)
        if not fired:
            fired.append(await W.cancel(rig.db, _agent(COLLEAGUE), v["id"]))
    monkeypatch.setattr(W, "_record_settled", _then_a_cancel)
    if next_step == "to post":
        with pytest.raises(HTTPException) as e:
            await W.advance(rig.db, _agent(), v["id"])
        assert e.value.status_code == 409 and e.value.detail == W.CANCELLED
        assert (await _step(rig, v["id"], "review"))["order_id"] is None
    else:
        assert (await W.advance(rig.db, _agent(), v["id"]))["status"] == "cancelled"
    assert fired[0]["status"] == "cancelled" and len(rig.posted) == 1                 # only the first step was ever posted
    assert (await W.view(rig.db, v["id"]))["status"] == "cancelled"


# ─────────────────────────────── a post tried twice yields one order ───────────────────────────────

async def test_advancing_twice_yields_one_order(rig):
    """One after the other here (two at once, on two sessions of a real Postgres: test_org_workflows_v0677_db.py)."""
    v = await _make(rig)
    first = await rig.W.advance(rig.db, _agent(), v["id"])
    again = await rig.W.advance(rig.db, _agent(), v["id"])
    assert first["posted_order_id"] == "gwo_wf1" and again["posted_order_id"] is None and len(rig.posted) == 1
    assert again["steps"][0]["order_id"] == "gwo_wf1"
    assert (await rig.db.execute(text("SELECT count(*) FROM guild_work_orders"))).scalar() == 1
    # the door's replay under the derived key answers the same order too (the key is the workflow's and the step's)
    payload = rig.oc.OrgAgentOrderCreate(title="[The wave] builder", bounty="10")
    from agentvault_registry.services.idempotency.cache import agent_caller
    rig.cache[(f"org_agent_order:{ORG}", rig.W.door_key(v["id"], "build"), agent_caller(COMMISSIONER))] = {"order_id": "gwo_wf1"}
    replay = await rig.oc.commission_post(rig.db, ORG, _agent(), payload, rig.W.door_key(v["id"], "build"), order_id="gwo_other")
    assert replay == {"order_id": "gwo_wf1"} and len(rig.posted) == 1


async def test_an_error_after_the_order_keeps_the_order_and_posts_nothing_more(rig):
    rig.store_error = RuntimeError("the replay cache is down")                 # after the order committed
    v = await _make(rig)
    out = await rig.W.advance(rig.db, _agent(), v["id"])
    assert out["posted_order_id"] == "gwo_wf1" and out["steps"][0]["order_id"] == "gwo_wf1"
    rig.store_error = None
    await rig.W.advance(rig.db, _agent(), v["id"])
    assert len(rig.posted) == 1 and not rig.redis.kv


async def test_an_error_before_the_order_keeps_the_claim_and_the_same_id_and_key_are_posted_again(rig):
    """An error that is not a refusal (the TEG did not answer) may have moved the escrow: the step keeps the id it claimed and the lock runs
    out on its own (after the door's replay claim), then the same id and the same key are posted again: the escrow's own key answers a deposit
    that went through, never a second one."""
    W = rig.W
    rig.fail_post = {1}
    v = await _make(rig)
    with pytest.raises(RuntimeError):
        await W.advance(rig.db, _agent(), v["id"])
    step = await _step(rig, v["id"], "build")
    assert step["order_id"] == "gwo_wf1" and step["parked_reason"] is None    # kept, not parked
    assert rig.redis.kv.get(W._lock_key(step["id"])) is not None               # the lock is left to run out
    with pytest.raises(HTTPException) as e:
        await W.advance(rig.db, _agent(), v["id"])
    assert e.value.status_code == 409 and len(rig.posted) == 1
    rig.redis.kv.clear()                                                       # the lock ran out
    out = await W.advance(rig.db, _agent(), v["id"])
    assert out["posted_order_id"] == "gwo_wf1" and rig.ids == ["gwo_wf1"]     # no new id was minted
    assert [p[2]["order_id"] for p in rig.posted] == ["gwo_wf1", "gwo_wf1"]
    assert [k for _s, k, _p in rig.lookups] == [W.door_key(v["id"], "build")] * 2
    assert (await rig.db.execute(text("SELECT count(*) FROM guild_work_orders"))).scalar() == 1


# ─────────────────────────────── an agent's own workflow, as before ───────────────────────────────

async def test_an_agents_own_workflow_posts_as_before_with_no_door(rig, monkeypatch):
    called = []

    async def _no_door(*a, **k):
        called.append(a)
        raise AssertionError("an agent's own workflow never posts through the organization's door")
    monkeypatch.setattr(rig.oc, "commission_post", _no_door)
    owner = _agent(OWNER, None)
    v = await rig.W.create(rig.db, OWNER, _body(organization_id=None), agent=owner)
    assert "organization" not in v and "parked" not in v["steps"][0]          # its view is the one it had
    out = await rig.W.advance(rig.db, owner, v["id"])
    (body, poster, kw), = rig.posted
    assert poster == OWNER and kw == {"order_id": "gwo_wf1"} and body.room_id is None
    assert called == [] and rig.caps == [] and rig.lookups == [] and rig.audit_rows == [] and rig.cards == []
    assert out["posted_order_id"] == "gwo_wf1" and "organization" not in out


# ─────────────────────────────── the run's card ───────────────────────────────

def test_the_runs_card_is_a_valid_progress_card_naming_each_steps_state():
    from agentvault_registry.services import chat_live_cards as lc
    from agentvault_registry.services import workflow_live_card as wl
    w = {"id": "wf_1", "title": "The wave", "status": "running"}
    steps = [{"step_key": "build", "role": "builder", "order_id": "gwo_1", "receipt": "r" * 64, "parked_reason": None},
             {"step_key": "review", "role": "reviewer", "order_id": "gwo_2", "receipt": None, "parked_reason": None},
             {"step_key": "docs", "role": "writer", "order_id": None, "receipt": None,
              "parked_reason": "the organization's budget is 10 a day: 6 is committed in the last 24 h, this draw is 6."},
             {"step_key": "ship", "role": "shipper", "order_id": None, "receipt": None, "parked_reason": None}]
    card = wl.run_card(w, steps, {"gwo_1": "settled", "gwo_2": "awarded"})
    assert card["type"] == "progress" and lc.validate_progress(card["data"]) is None
    assert card["data"]["title"] == "Workflow: The wave" and card["data"]["state"] == "running"
    assert [(s["label"], s["state"]) for s in card["data"]["steps"]] == [
        ("build: builder", "done"), ("review: reviewer", "running"), ("docs: writer", "failed"), ("ship: shipper", "pending")]
    assert card["data"]["steps"][2]["note"].startswith("parked: the organization's budget is 10 a day")
    assert "1 of 4 steps settled" in card["data"]["note"]
    assert wl.run_card({**w, "status": "done"}, steps, {})["data"]["state"] == "passed"
    assert wl.run_card({**w, "status": "cancelled"}, steps, {})["data"]["state"] == "cancelled"
    many = [{"step_key": f"s{i}", "role": "r" * 80, "order_id": None, "receipt": None, "parked_reason": "x" * 2000} for i in range(40)]
    big = wl.run_card(w, many, {})
    assert lc.validate_progress(big["data"]) is None and len(json.dumps(big)) <= 7000        # never refused for its size
    assert wl.card_client_ref("wf_" + "a" * 24) == "wflive-wf_" + "a" * 24


async def test_no_card_is_asked_for_a_run_without_a_room(rig):
    v = await _make(rig)
    await rig.W.advance(rig.db, _agent(), v["id"])
    assert rig.cards == []


# ─────────────────────────────── it must never ───────────────────────────────

def _calls(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            f = n.func
            names.append(f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None))
    return names


def test_the_engine_never_awards_verifies_or_pays_and_posts_only_through_the_guild_or_the_door():
    """The design's list: never award or verify by itself, never pay outside the verify step's gates. The engine and the card call no award,
    no verify, no payout and no balance mover; the agent's own workflow posts through the Guild's post, an organization's only through the door."""
    banned = {"_award", "award", "_verify", "verify", "escrow_payout", "escrow_deposit", "settle_submitted_order", "split_disputed_order",
              "_dispute_payout", "return_order_bounty", "agent_balance", "fund_agent_from_org", "remit_agent_to_org", "_cancel"}
    for f in (SRC / "services" / "workflows.py", SRC / "services" / "workflow_live_card.py"):
        calls = _calls(f)
        assert not banned & set(calls), (f.name, banned & set(calls))
    calls = _calls(SRC / "services" / "workflows.py")
    assert calls.count("_post_order") == 1 and calls.count("commission_post") == 1


@pytest.mark.parametrize("order_status", ["open", "awarded", "submitted", "settling", "disputed", "resolving", "resolved", "cancelled",
                                          "expired", "refunded", "settled"])
async def test_only_a_settled_order_passes_a_step(order_status):
    """Not worse than before: the one rule passes a step on `settled` only (a split after a dispute also ends settled: 77-WF2's red)."""
    from agentvault_registry.services import workflows as W

    class _Rec:
        def __init__(self):
            self.sql = []

        async def execute(self, stmt, params=None):
            self.sql.append(str(stmt))
    db = _Rec()
    steps = [{"id": 1, "step_key": "build", "order_id": "gwo_1", "receipt": None, "output_hash": None}]
    await W._record_settled(db, steps, {"gwo_1": {"id": "gwo_1", "status": order_status, "deliverable": {"text": "x"}}})
    if order_status == "settled":
        assert steps[0]["receipt"] and len(db.sql) == 1
    else:
        assert steps[0]["receipt"] is None and db.sql == []


def test_a_step_passes_by_the_one_receipt_rule_for_both_kinds_of_workflow():
    """WF2 fixes a split after a dispute (today it reads settled and passes); WF1 must not make it worse: both paths record a step by the one
    rule (_record_settled), and nothing else in the engine writes a receipt."""
    src = (SRC / "services" / "workflows.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fns = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.AsyncFunctionDef, ast.FunctionDef))}
    writers = [name for name, fn in fns.items() if "receipt=:r" in ast.get_source_segment(src, fn)]
    assert writers == ["_record_settled"], writers
    for path in ("advance", "_advance_org"):
        assert "_record_settled" in [getattr(c.func, "id", None) for c in ast.walk(fns[path]) if isinstance(c, ast.Call)], path


# ─────────────────────────────── the public configuration ───────────────────────────────

@pytest.fixture
def registry_config(monkeypatch):
    from agentvault_registry import main as M
    from agentvault_registry.core import federation_view as fv

    async def no_manifest():
        return None
    monkeypatch.setattr(fv, "manifest_now", no_manifest)
    route = next(x for x in M.app.routes if getattr(x, "path", "") == "/api/v1/public/registry-config")
    return lambda: asyncio.run(route.endpoint())


@pytest.mark.parametrize("value,want", [("true", True), ("on", True), ("1", True), ("false", False), ("", False), ("enforce", False)])
def test_registry_config_states_the_switch(registry_config, monkeypatch, value, want):
    monkeypatch.setenv("ORG_WORKFLOWS_ENABLED", value)
    from agentvault_registry.services import workflows as W
    assert registry_config()["org_workflows_enabled"] is want and W.org_workflows_enabled() is want


def test_registry_config_unset_is_off(registry_config, monkeypatch):
    monkeypatch.delenv("ORG_WORKFLOWS_ENABLED", raising=False)
    assert registry_config()["org_workflows_enabled"] is False


# ─────────────────────────────── V0677 77-WF2: the run advancing by itself ───────────────────────────────

def test_wf2_every_settle_the_guild_emits_wakes_the_run_and_no_other_event_does(monkeypatch):
    """Every settle (a verify's, an eval bounty's, a dispute's split or held payout) emits GuildOrderSettled or GuildOrderResolved after
    its commit, through routers/guild._emit: that one place wakes the organization's run whose step the order is."""
    from agentvault_registry import event_emitter
    from agentvault_registry.routers import guild
    from agentvault_registry.services import workflows as W
    woke, received = [], []
    monkeypatch.setattr(W, "wake_for_order", lambda oid: woke.append(oid))

    class _Emitter:   # records what reaches the ledger emitter (tests/test_doubles_assert_receipt.py)
        def emit_background(self, **kw):
            received.append(kw.get("event_type"))
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: _Emitter())
    events = ("GuildOrderSettled", "GuildOrderResolved", "GuildOrderPosted", "GuildBidPlaced", "GuildOrderVerified")
    for event_type in events:
        guild._emit(event_type, f"gwo_{event_type}", {})
    assert woke == ["gwo_GuildOrderSettled", "gwo_GuildOrderResolved"]
    assert received == list(events), "every one still reaches the ledger: the wake is beside the emit, never instead of it"


@pytest.mark.asyncio
async def test_wf2_the_wake_runs_only_while_organizations_workflows_are_on(monkeypatch):
    import asyncio
    from agentvault_registry.services import workflows as W
    ran = []

    async def _wake(oid):
        ran.append(oid)
    monkeypatch.setattr(W, "_wake", _wake)
    monkeypatch.delenv("ORG_WORKFLOWS_ENABLED", raising=False)
    W.wake_for_order("gwo_off")
    monkeypatch.setenv("ORG_WORKFLOWS_ENABLED", "true")
    W.wake_for_order("gwo_on")
    W.wake_for_order(None)
    await asyncio.gather(*list(W._WAKES))
    assert ran == ["gwo_on"]


async def test_91mt_a_colleague_with_the_grant_neither_posts_again_nor_skips_the_commissioners_step(rig):
    """91-MT: on an organization's run only its commissioner acts on a step that waits for an act
    (services/workflows._acting_on): a colleague holding the same grant is refused for who it is (403, ONLY_COMMISSIONER), and
    the step's row, the run and the posts read as before; the commissioner's own post-again then goes through, so the step
    was one an act could move."""
    W = rig.W
    v = await _make(rig)
    await W.advance(rig.db, _agent(), v["id"])                                 # the commissioner starts it: build is posted
    await rig.db.execute(text("UPDATE guild_work_orders SET status='cancelled' WHERE id='gwo_wf1'"))
    await rig.db.commit()                                                      # build's order ended: it waits for an act
    step0, posted0 = await _step(rig, v["id"], "build"), len(rig.posted)
    run0 = dict((await rig.db.execute(text("SELECT status, commissioner_did FROM agent_workflows WHERE id=:w"),
                                      {"w": v["id"]})).mappings().first())
    for act in (W.post_again, W.skip):
        with pytest.raises(HTTPException) as e:
            await act(rig.db, _agent(COLLEAGUE), v["id"], "build")
        assert e.value.status_code == 403 and e.value.detail == W.ONLY_COMMISSIONER.format(who=COMMISSIONER), (act, e.value.detail)
        assert await _step(rig, v["id"], "build") == step0 and len(rig.posted) == posted0, act
        assert dict((await rig.db.execute(text("SELECT status, commissioner_did FROM agent_workflows WHERE id=:w"),
                                          {"w": v["id"]})).mappings().first()) == run0, act
    out = await W.post_again(rig.db, _agent(), v["id"], "build")
    assert out["acted"] == {"step": "build", "act": "post_again"} and len(rig.posted) == posted0 + 1


async def test_91mt_a_room_the_commissioner_does_not_take_part_in_makes_no_workflow(rig, monkeypatch):
    """91-MT: createWorkflow's room right, at the create (services/workflows._may_make_org_workflow): the Guild's room check
    refuses an organization's agent a room it does not take part in, 422 with room_id's words, and no workflow is written.
    The control: the same body naming a room it takes part in is made."""
    said = "the poster's agent does not take part in this room"

    async def _not_in(db, room, agent):
        return said if room == ROOM else None
    monkeypatch.setattr(G, "_room_refusal", _not_in)

    async def count():
        return (await rig.db.execute(text("SELECT count(*) FROM agent_workflows"))).scalar()
    before = await count()
    with pytest.raises(HTTPException) as e:
        await _make(rig, room_id=ROOM)
    assert e.value.status_code == 422 and e.value.detail == f"room_id: {said}"
    assert await count() == before
    v = await _make(rig, room_id="22222222-2222-3333-4444-555555555555")
    assert v["id"] and await count() == before + 1
