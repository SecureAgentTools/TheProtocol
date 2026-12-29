"""V0677 77-H1 (order gwo_7f5eafb342d48f00ea725f99; DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part H1): the organization's door
honours a narrowed permit.

Stubbed here (the store halves, a real issue, real revocations, counts and sums, run on a real Postgres in
test_org_door_permits_v0677_db.py):
  - the switch: the door reads a permit only with ORG_DOOR_PERMITS_ENABLED and AGENT_DELEGATION_MODE=enforce, and the public
    registry-config states it from the same function;
  - the permit's door block: five rights of the door's own, one organization, named orders or one run, a count and an amount per
    day; a child permit never carries one;
  - the door's routes under a permit: the right asked must be the permit's, the order one it names; the commissioner of record is
    the permit's issuer (its limits), the actor its holder; a hand never awards its own bid or verifies its own delivery, gives no
    work to a related worker (the door's own rule, door_worker_refusal), and never accepts and pays (part H5's); room, ruling payouts
    and held payouts read no permit;
  - the choke point: a day sum per commissioner (procurement_limits_day) beside the organization's, the permit's own limit per order;
    under a permit the compliance hold comes last and may not ask for an approval (refused instead);
  - a hand never decides an approval: the decide path takes a developer credential only, and nothing here reaches it;
  - the permit routes are out of the default schema while off.
RED before: no module org_door_permits.
"""
from __future__ import annotations

import ast
import pathlib
import types
from decimal import Decimal

import pytest
from fastapi import HTTPException

from agentvault_registry.services import org_door_permits as odp

ORG = "org-sessions"
LEAD = "did:theprotocol:eu.test:lead-0001"
HAND = "did:theprotocol:eu.test:hand-0001"
TREASURY = "did:theprotocol:orgtreasury-sessions-0001"
OID = "gwo_door0001"
OTHER_OID = "gwo_door0002"
REMOTE_WORKER = "did:theprotocol:asia.test:remote-worker"
SRC = pathlib.Path(odp.__file__).resolve().parent.parent


def _permit(rights=("read",), *, orders=(), run=None, day_count=None, day_amount=None, max_per_order=None, pid=41):
    return odp.DoorPermit(id=pid, issuer_did=LEAD, holder_did=HAND, org_id=ORG, rights=frozenset(rights), orders=tuple(orders),
                          run=run, day_count=day_count, day_amount=day_amount, max_per_order=max_per_order)


# ─────────────────────────────── the switch ───────────────────────────────

@pytest.mark.parametrize("switch,dmode,want", [
    (None, "enforce", "off"), ("false", "enforce", "off"), ("bogus", "enforce", "off"),
    ("true", "off", "off"), ("true", None, "off"), ("true", "shadow", "shadow"),
    ("true", "enforce", "enforce"), ("on", "enforce", "enforce"), ("1", "enforce", "enforce"), ("YES", "ENFORCE", "enforce"),
])
def test_the_door_reads_a_permit_only_with_its_switch_on_and_delegation_enforced(monkeypatch, switch, dmode, want):
    for k, v in (("ORG_DOOR_PERMITS_ENABLED", switch), ("AGENT_DELEGATION_MODE", dmode)):
        if v is None:
            monkeypatch.delenv(k, raising=False)
        else:
            monkeypatch.setenv(k, v)
    assert odp.mode() == want
    assert odp.served() is (want == "enforce")


@pytest.mark.parametrize("door_on,permits_on,want", [(True, True, True), (False, True, False), (True, False, False)])
def test_registry_config_states_it_from_the_function_the_routes_refuse_on(monkeypatch, door_on, permits_on, want):
    import asyncio
    from agentvault_registry import main as M
    from agentvault_registry.core import federation_view as fv
    from agentvault_registry.routers import org_commission as oc

    async def no_manifest():
        return None
    monkeypatch.setattr(fv, "manifest_now", no_manifest)
    monkeypatch.setenv("ORG_AGENT_COMMISSION_ENABLED", "true" if door_on else "false")
    monkeypatch.setenv("ORG_DOOR_PERMITS_ENABLED", "true" if permits_on else "false")
    monkeypatch.setenv("AGENT_DELEGATION_MODE", "enforce")
    route = next(r for r in M.app.routes if getattr(r, "path", "") == "/api/v1/public/registry-config")
    assert asyncio.run(route.endpoint())["org_door_permits_enabled"] is want
    assert oc.permits_served() is want


def test_unset_is_off_in_the_public_config(monkeypatch):
    import asyncio
    from agentvault_registry import main as M
    from agentvault_registry.core import federation_view as fv

    async def no_manifest():
        return None
    monkeypatch.setattr(fv, "manifest_now", no_manifest)
    for k in ("ORG_DOOR_PERMITS_ENABLED", "ORG_AGENT_COMMISSION_ENABLED", "AGENT_DELEGATION_MODE"):
        monkeypatch.delenv(k, raising=False)
    route = next(r for r in M.app.routes if getattr(r, "path", "") == "/api/v1/public/registry-config")
    assert asyncio.run(route.endpoint())["org_door_permits_enabled"] is False


# ─────────────────────────────── the permit's door block ───────────────────────────────

def test_the_door_names_five_rights_of_its_own_and_counts_the_four_that_act():
    assert odp.DOOR_RIGHTS == ("post", "award", "verify", "cancel", "read")
    assert odp.COUNTED_RIGHTS == frozenset({"post", "award", "verify", "cancel"})     # a read changes nothing: never counted


def test_a_block_is_written_in_one_form():
    block = odp.normalize(org_id=ORG, rights=["read", "post", "read"], orders=["gwo_b", "gwo_a", "gwo_b"], run=None,
                          day_count=3, day_amount=Decimal("12.50"), max_per_order=Decimal("5"))
    assert block == {"org_id": ORG, "rights": ["post", "read"], "orders": ["gwo_a", "gwo_b"], "day_count": 3,
                     "day_amount": "12.5", "max_per_order": "5"}
    p = odp.from_block(41, LEAD, HAND, block)
    assert p.rights == frozenset({"post", "read"}) and p.orders == ("gwo_a", "gwo_b") and p.day_amount == Decimal("12.5")


@pytest.mark.parametrize("kw,needle", [
    ({"rights": []}, "at least one right"),
    ({"rights": ["read", "settle"]}, "settle"),
    ({"orders": ["gwo_a"], "run": "wf_1"}, "named orders or one run"),
    ({"orders": ["bad id"]}, "an order id"),
    ({"run": "has space"}, "a run id"),
    ({"day_count": 0}, "day_count"),
    ({"day_amount": Decimal("0")}, "day_amount"),
    ({"max_per_order": Decimal("-1")}, "max_per_order"),
    ({"org_id": ""}, "one organization"),
])
def test_a_block_outside_the_door_is_refused(kw, needle):
    args = {"org_id": ORG, "rights": ["read"], "orders": None, "run": None, "day_count": None, "day_amount": None,
            "max_per_order": None, **kw}
    with pytest.raises(odp.PermitRefusal) as e:
        odp.normalize(**args)
    assert e.value.status_code == 422 and needle in e.value.sentence


def test_a_stored_block_that_no_longer_reads_conveys_nothing():
    for broken in ({"org_id": ORG}, {"org_id": ORG, "rights": "read"}, {"org_id": ORG, "rights": ["read"], "day_count": "x"}, "x",
                   {"org_id": ORG, "rights": ["read"], "max_uses": 1}):            # a key this registry does not know: a bound it cannot apply
        with pytest.raises(odp.PermitRefusal) as e:
            odp.from_block(41, LEAD, HAND, broken)
        assert e.value.status_code == 403


def test_a_child_permit_never_carries_a_door_block_whatever_its_parent():
    from agentvault_registry.agent_delegation import caveats_subset_ok
    door = {"permissions": [], "org_door": {"org_id": ORG, "rights": ["read"]}, "no_redelegate": True}
    assert caveats_subset_ok({"permissions": [], "org_door": {"org_id": ORG, "rights": ["read"]}}, door)[0] is False
    assert caveats_subset_ok({"permissions": [], "org_door": {"org_id": ORG, "rights": ["read"]}}, {"permissions": []})[0] is False
    ok, why = caveats_subset_ok({"permissions": ["teg.transfer"]}, {"permissions": ["teg.transfer"]})
    assert ok and why is None                                                       # control: an ordinary child as before


# ─────────────────────────────── the rule at use ───────────────────────────────

@pytest.mark.parametrize("right", ["award", "verify", "cancel", "read"])
def test_a_permit_with_post_only_is_refused_every_other_right_by_name(right):
    why = odp.right_refusal(_permit(["post"]), right, order_id=OID)
    assert why and f"carries no {right}" in why


def test_a_permit_naming_one_order_reads_it_and_not_the_next_and_posts_none():
    p = _permit(["read", "post"], orders=[OID])
    assert odp.right_refusal(p, "read", order_id=OID) is None
    assert OTHER_OID in odp.right_refusal(p, "read", order_id=OTHER_OID)
    assert odp.right_refusal(p, "read") is None                                    # the list: filtered to the named order
    assert "posts no order" in odp.right_refusal(p, "post")


def test_a_permit_for_one_run_acts_on_that_runs_orders_and_posts_only_its_steps():
    p = _permit(["read", "post"], run="wf_run1")
    assert odp.right_refusal(p, "read", order_id=OID, order_run="wf_run1") is None
    assert "wf_run1" in odp.right_refusal(p, "read", order_id=OID, order_run="wf_other")
    assert "wf_run1" in odp.right_refusal(p, "read", order_id=OID, order_run=None)
    assert odp.right_refusal(p, "post", run_id="wf_run1") is None
    assert "wf_run1" in odp.right_refusal(p, "post")                              # the HTTP door names no run
    assert "wf_run1" in odp.right_refusal(p, "post", run_id="wf_other")


def test_an_org_wide_permit_acts_on_any_order_of_the_organization():
    p = _permit(["read", "post", "award"])
    assert odp.right_refusal(p, "read", order_id=OID) is None
    assert odp.right_refusal(p, "award", order_id=OTHER_OID) is None
    assert odp.right_refusal(p, "post") is None


# ─────────────────────────────── the door's routes under a permit ───────────────────────────────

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

    def all(self):
        return list(self._rows)


class _Db:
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


def _agent(did, org=None):
    return types.SimpleNamespace(did=did, organization_id=org)


def _req(token="att_" + "a" * 64):
    return types.SimpleNamespace(headers={"X-Capability-Token": token} if token else {}, state=types.SimpleNamespace())


@pytest.fixture
def door(monkeypatch):
    """The agent door with every outside effect recorded or stubbed, and the permit resolved to `door.permit`."""
    from agentvault_registry.routers import guild, organizations, a2a_payment
    from agentvault_registry.routers import org_commission as oc
    from agentvault_registry.services import admin_audit, org_treasury, org_room_events
    from agentvault_registry.services.idempotency import cache
    from agentvault_registry.services.exchange_service import mover
    d = types.SimpleNamespace(oc=oc, permit=_permit(["read"], orders=[OID]), resolved=[], counted=[], recorded=[], grants=[],
                              caps=[], posted=[], awarded=[], verified=[], cancelled=[], rooms=[], disputed=[], read=[], asked=[],
                              order={"id": OID, "poster_did": TREASURY, "currency": "ECU", "title": "t", "worker_did": "did:w:local",
                                     "worker_home_registry": None},
                              bid={"bidder_did": "did:w:local", "home_registry_url": None, "home_root": None, "payee_did_hint": None},
                              granted=True, refusal=None)
    for k, v in (("ORG_AGENT_COMMISSION_ENABLED", "true"), ("GUILD_ENABLED", "true"), ("ORG_DOOR_PERMITS_ENABLED", "true"),
                 ("AGENT_DELEGATION_MODE", "enforce")):
        monkeypatch.setenv(k, v)

    async def _resolve(db, token, holder_did, org_id):
        d.resolved.append((token, holder_did, org_id))
        if isinstance(d.permit, Exception):
            raise d.permit
        return d.permit

    async def _day_check(db, p, *, amount=None):
        d.counted.append((p.id, amount))

    async def _record(db, p, right, *, order_id=None, amount=None):
        d.recorded.append((p.id, right, order_id, amount))

    async def _order_run(db, oid):
        return None

    async def _grant(db, did, org_id, permission):
        d.grants.append((did, org_id, permission))
        return d.granted

    async def _poster(db, org_id):
        return types.SimpleNamespace(did=TREASURY)

    async def _order(db, oid, treasury_did):
        assert treasury_did == TREASURY
        return dict(d.order, id=oid)

    async def _lookup(scope, key, body, principal=None):
        return None, None

    async def _nothing(*a, **k):
        return None

    async def _cap(db, org_id, developer_id, amount, **kw):
        d.caps.append((org_id, developer_id, amount, kw))

    async def _balance(did):
        return Decimal(100)

    async def _post(body, agent, db, **kw):
        d.posted.append((body, agent.did, {k: getattr(v, "did", v) for k, v in kw.items()}))
        return {"order_id": kw.get("order_id") or OID, "status": "open"}

    async def _award(oid, body, agent, db, **kw):
        d.awarded.append((oid, body.bid_id, agent.did, kw))
        return {"ok": True, "status": "awarded"}

    async def _verify(oid, body, request, agent, db, **kw):
        d.verified.append((oid, body.accept, agent.did, {k: getattr(v, "did", v) for k, v in kw.items()}))
        return {"ok": True, "status": "disputed" if not body.accept else "settled", "payout": 9.75}

    async def _cancel(oid, agent, db, body=None, **kw):
        d.cancelled.append((oid, agent.did, kw))
        return {"ok": True, "status": "cancelled"}

    async def _room(oid, body, agent, db, **kw):
        d.rooms.append(oid)
        return {"ok": True}

    async def _dispute(oid, request, agent, db, **kw):
        d.disputed.append(oid)
        return {"ok": True}

    async def _detail(oid, db=None, dev=None, reader=None):
        d.read.append((oid, dev, reader))
        return {"order": {"id": oid, "deliverable": {"report": "the work"}}, "bids": [], "events": [], "names": {}}

    async def _refusal(db, payer, target, act_principal=None):
        d.asked.append((payer, target, act_principal))
        return d.refusal
    monkeypatch.setattr(odp, "resolve", _resolve)
    monkeypatch.setattr(odp, "day_check", _day_check)
    monkeypatch.setattr(odp, "record_use", _record)
    monkeypatch.setattr(odp, "order_run", _order_run)
    monkeypatch.setattr(guild, "_org_grant_exists", _grant)
    monkeypatch.setattr(organizations, "_org_poster_or_raise", _poster)
    monkeypatch.setattr(organizations, "_org_order_or_404", _order)
    monkeypatch.setattr(cache, "idempotency_lookup", _lookup)
    monkeypatch.setattr(cache, "idempotency_store", _nothing)
    monkeypatch.setattr(org_treasury, "_procurement_cap_or_raise", _cap)
    monkeypatch.setattr(mover, "agent_balance", _balance)
    monkeypatch.setattr(guild, "_post_order", _post)
    monkeypatch.setattr(guild, "_award", _award)
    monkeypatch.setattr(guild, "_verify", _verify)
    monkeypatch.setattr(guild, "_cancel", _cancel)
    monkeypatch.setattr(guild, "_name_order_room", _room)
    monkeypatch.setattr(guild, "_dispute_payout", _dispute)
    monkeypatch.setattr(guild, "order_detail", _detail)
    monkeypatch.setattr(a2a_payment, "_settle_permission_refusal", _refusal)
    monkeypatch.setattr(org_room_events, "post_org_receipt", _nothing)
    monkeypatch.setattr(admin_audit, "log_admin_action", _nothing)
    return d


def _bid_db(d):
    return _Db([("FROM guild_bids", _Result([d.bid]))])


def _calls(d, agent, req):
    oc = d.oc
    return {
        "post": lambda: oc.post_org_order(oc.OrgAgentOrderCreate(title="t", bounty="10"), org_id=ORG, idempotency_key="k-1",
                                          request=req, agent=agent, db=_Db()),
        "award": lambda: oc.award_org_order(oc.OrgWorkAwardIn(bid_id=1), org_id=ORG, oid=OID, request=req, agent=agent,
                                            agent_info={}, db=_bid_db(d)),
        "verify": lambda: oc.verify_org_order(oc.OrgWorkVerifyIn(accept=True), request=req, org_id=ORG, oid=OID, agent=agent,
                                              db=_Db()),
        "cancel": lambda: oc.cancel_org_order(org_id=ORG, oid=OID, request=req, agent=agent, db=_Db(), body=None),
        "read": lambda: oc.read_org_order(org_id=ORG, oid=OID, request=req, agent=agent, db=_Db()),
    }


def _reached(d):
    return d.posted or d.awarded or d.verified or d.cancelled or d.read


@pytest.mark.parametrize("right", ["award", "verify", "cancel", "read"])
async def test_a_hand_with_post_only_is_refused_award_verify_cancel_and_read(door, right):
    door.permit = _permit(["post"])
    with pytest.raises(HTTPException) as e:
        await _calls(door, _agent(HAND), _req())[right]()
    assert e.value.status_code == 403 and f"carries no {right}" in e.value.detail
    assert not _reached(door) and door.recorded == [] and door.grants == []    # the hand is not asked for a grant of its own


async def test_a_hand_with_read_on_one_order_reads_it_as_its_commissioner_and_is_refused_the_next(door):
    door.permit = _permit(["read"], orders=[OID])
    out = await door.oc.read_org_order(org_id=ORG, oid=OID, request=_req(), agent=_agent(HAND), db=_Db())
    assert out["order"]["deliverable"] == {"report": "the work"}
    assert door.read == [(OID, None, {"kind": "agent", "agent_did": LEAD})]       # read as the permit's issuer reads it
    assert out["door"] == {"commissioner": LEAD, "acted_by": HAND, "permit_id": 41}
    assert door.recorded == [] and door.counted == []                              # a read is never counted
    with pytest.raises(HTTPException) as e:
        await door.oc.read_org_order(org_id=ORG, oid=OTHER_OID, request=_req(), agent=_agent(HAND), db=_Db())
    assert e.value.status_code == 403 and OTHER_OID in e.value.detail
    assert len(door.read) == 1


async def test_a_hand_posts_for_the_treasury_inside_its_issuers_limits_and_its_permits(door):
    door.permit = _permit(["post"], day_count=3, day_amount=Decimal("20"))
    res = await _calls(door, _agent(HAND), _req())["post"]()
    (body, poster, kw), = door.posted
    assert poster == TREASURY and kw["actor_did"] == HAND and kw["room_principal"] == HAND
    oid = kw["order_id"]
    assert oid.startswith("gwo_")                                                  # named before the post, so the use names it
    (org_id, developer_id, amount, ckw), = door.caps
    assert (org_id, developer_id, amount) == (ORG, None, Decimal("10"))
    assert ckw == {"agent_did": LEAD, "commissioning_poster": TREASURY, "permit": door.permit}   # the issuer's limits, and the permit's
    assert door.recorded == [(41, "post", oid, Decimal("10"))]
    assert res["commissioned_by"] == LEAD and res["acted_by"] == HAND and res["permit_id"] == 41


async def test_award_verify_and_cancel_under_a_permit_are_counted_and_acted_by_the_hand(door):
    door.permit = _permit(["award", "verify", "cancel"])
    calls = _calls(door, _agent(HAND), _req())
    calls["verify"] = lambda: door.oc.verify_org_order(door.oc.OrgWorkVerifyIn(accept=False), request=_req(), org_id=ORG, oid=OID,
                                                       agent=_agent(HAND), db=_Db())     # a hand's verify rejects; it never pays
    for right in ("award", "verify", "cancel"):
        out = await calls[right]()
        assert out["acted_by"] == HAND and out["commissioned_by"] == LEAD and out["permit_id"] == 41
    assert door.counted == [(41, None)] * 3
    assert [(r, o) for _p, r, o, _a in door.recorded] == [("award", OID), ("verify", OID), ("cancel", OID)]
    assert door.awarded[0][2] == TREASURY and door.awarded[0][3] == {"actor_did": HAND}
    assert door.verified[0][2] == TREASURY and door.verified[0][3] == {"stage_agent": HAND, "actor_did": HAND}
    assert door.cancelled[0][1] == TREASURY and door.cancelled[0][2] == {"actor_did": HAND}


async def test_a_hand_never_awards_its_own_bid(door):
    door.permit = _permit(["award"])
    door.bid = {"bidder_did": HAND, "home_registry_url": None, "home_root": None, "payee_did_hint": None}
    with pytest.raises(HTTPException) as e:
        await _calls(door, _agent(HAND), _req())["award"]()
    assert e.value.status_code == 403 and "its own bid" in e.value.detail and door.awarded == []


async def test_a_hand_never_verifies_its_own_delivery(door):
    door.permit = _permit(["verify"])
    door.order = dict(door.order, worker_did=HAND)
    with pytest.raises(HTTPException) as e:
        await _calls(door, _agent(HAND), _req())["verify"]()
    assert e.value.status_code == 403 and "its own" in e.value.detail and door.verified == []


@pytest.mark.parametrize("home", [None, "https://asia.theprotocol.cloud"])
async def test_a_hand_never_accepts_and_pays_a_local_worker_or_a_remote_one(door, home):
    """The design's decision 4: the verifier hand (one that pays) waits for the checker's signed verdicts and its own switch (part H5).
    Until then a permit's `verify` rejects into a dispute (nothing moves) and never accepts: a local payout from escrow, or a remote one
    that would stage through the hand's own wallet and token. The organization's agent, as itself, accepts as before."""
    door.permit = _permit(["verify"])
    door.order = dict(door.order, worker_did=REMOTE_WORKER if home else "did:w:local", worker_home_registry=home)
    with pytest.raises(HTTPException) as e:
        await _calls(door, _agent(HAND), _req())["verify"]()
    assert e.value.status_code == 403 and "does not accept and pay" in e.value.detail and "H5" in e.value.detail
    assert door.verified == []
    out = await door.oc.verify_org_order(door.oc.OrgWorkVerifyIn(accept=False), request=_req(), org_id=ORG, oid=OID,
                                         agent=_agent(HAND), db=_Db())
    assert out["status"] == "disputed" and door.verified == [(OID, False, TREASURY, {"stage_agent": HAND, "actor_did": HAND})]
    out = await _calls(door, _agent(LEAD, org=ORG), _req(token=None))["verify"]()   # the organization's agent itself: as before
    assert out["status"] == "settled" and door.verified[-1][:3] == (OID, True, TREASURY)


async def test_a_hand_gives_no_work_to_a_related_worker_at_award_or_verify_and_without_a_permit_nothing_is_asked(door, monkeypatch):
    """Under a permit the award and the verify ask the door's own rule (org_door_permits.door_worker_refusal: an agent of the permit's
    issuer's developer, or another hand of this organization), before the Guild's step; a caller acting as itself is not asked it."""
    asked = []

    async def _related(db, permit, worker_did, *, payee_did=None, payee_org_id=None):
        asked.append((permit.id, worker_did, payee_org_id))
        return "the worker is related"
    monkeypatch.setattr(odp, "door_worker_refusal", _related)
    door.permit = _permit(["award", "verify"])
    door.bid = {"bidder_did": "did:w:sibling", "home_registry_url": None, "home_root": None, "payee_did_hint": None, "on_behalf_of_org_id": "org-firm"}
    door.order = dict(door.order, worker_did="did:w:sibling")
    with pytest.raises(HTTPException) as e:
        await _calls(door, _agent(HAND), _req())["award"]()
    assert e.value.status_code == 403 and e.value.detail == "the worker is related" and door.awarded == []
    with pytest.raises(HTTPException) as e:
        await door.oc.verify_org_order(door.oc.OrgWorkVerifyIn(accept=False), request=_req(), org_id=ORG, oid=OID,
                                       agent=_agent(HAND), db=_Db())
    assert e.value.status_code == 403 and door.verified == []
    assert asked == [(41, "did:w:sibling", "org-firm"), (41, "did:w:sibling", None)]
    await _calls(door, _agent(LEAD, org=ORG), _req(token=None))["award"]()           # as itself: the Guild's own award decides
    assert len(asked) == 2 and len(door.awarded) == 1


async def test_a_remote_bid_awarded_under_a_permit_asks_the_commissioners_transfer(door):
    door.permit = _permit(["award"])
    door.bid = {"bidder_did": REMOTE_WORKER, "home_registry_url": "https://asia.theprotocol.cloud", "home_root": None, "payee_did_hint": None}
    door.refusal = "it does not hold teg.transfer_xreg"
    with pytest.raises(HTTPException) as e:
        await _calls(door, _agent(HAND), _req())["award"]()
    assert e.value.status_code == 409 and e.value.detail.endswith("it does not hold teg.transfer_xreg")
    assert door.asked == [(LEAD, REMOTE_WORKER, None)] and door.awarded == []


@pytest.mark.parametrize("why", ["the permit was not accepted (status_revoked)", "the permit conveys nothing now: its issuer holds no grant"])
async def test_a_permit_that_does_not_resolve_is_refused_and_never_falls_back_to_the_callers_own_authority(door, why):
    door.permit = odp.PermitRefusal(403, why)
    with pytest.raises(HTTPException) as e:
        await _calls(door, _agent(LEAD, org=ORG), _req())["post"]()              # the lead itself holds the whole door
    assert e.value.status_code == 403 and e.value.detail == why
    assert door.posted == [] and door.grants == []


async def test_the_organizations_own_agent_presenting_a_permit_acts_under_it(door):
    door.permit = _permit(["read"])
    with pytest.raises(HTTPException) as e:
        await _calls(door, _agent(LEAD, org=ORG), _req())["post"]()
    assert e.value.status_code == 403 and "carries no post" in e.value.detail and door.posted == []


@pytest.mark.parametrize("env", [{"ORG_DOOR_PERMITS_ENABLED": "false"}, {"AGENT_DELEGATION_MODE": "shadow"},
                                 {"AGENT_DELEGATION_MODE": "off"}])
async def test_with_the_door_not_reading_permits_a_hand_is_itself_and_refused(door, monkeypatch, env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    if env.get("AGENT_DELEGATION_MODE") != "shadow":
        door.permit = AssertionError("the permit is not read")
    for right in ("post", "award", "verify", "cancel"):
        with pytest.raises(HTTPException) as e:
            await _calls(door, _agent(HAND), _req())[right]()
        assert e.value.status_code == 403 and e.value.detail == "only the organization's own agents commission for it"
    assert not _reached(door) and door.recorded == []


async def test_without_a_permit_header_todays_grant_holder_acts_as_before(door):
    res = await _calls(door, _agent(LEAD, org=ORG), _req(token=None))["post"]()
    (body, poster, kw), = door.posted
    assert kw.pop("order_id").startswith("gwo_")                                  # 90-GW: the route's post names it from its key
    assert kw == {"room_principal": LEAD, "actor_did": LEAD, "at_door": True}     # no permit: nothing else is handed on
    assert door.caps == [(ORG, None, Decimal("10"), {"agent_did": LEAD, "commissioning_poster": TREASURY})]
    assert door.grants == [(LEAD, ORG, "guild.post_for_org")] and door.resolved == [] and door.recorded == []
    assert res["commissioned_by"] == LEAD and "permit_id" not in res and "acted_by" not in res


@pytest.mark.parametrize("route", ["room", "dispute-payout", "held-payout"])
async def test_room_ruling_payout_and_held_payout_read_no_permit(door, route):
    oc = door.oc
    hand = _agent(HAND)
    calls = {
        "room": lambda: oc.name_org_order_room(oc.OrgOrderRoomIn(room_id="room-1"), org_id=ORG, oid=OID, agent=hand, db=_Db()),
        "dispute-payout": lambda: oc.dispute_payout_org_order(request=_req(), org_id=ORG, oid=OID, agent=hand, db=_Db()),
        "held-payout": lambda: oc.end_held_payout(oc.OrgHeldPayoutIn(ending="replay"), request=_req(), org_id=ORG, oid=OID,
                                                  agent=hand, db=_Db()),
    }
    with pytest.raises(HTTPException) as e:
        await calls[route]()
    assert e.value.status_code == 403 and e.value.detail == "only the organization's own agents commission for it"
    assert door.resolved == [] and not (door.rooms or door.disputed)


async def test_the_door_read_routes_answer_404_while_permits_are_not_served(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from agentvault_registry.routers import org_commission as oc
    app = FastAPI()
    app.include_router(oc.permits_router)
    monkeypatch.setenv("ORG_AGENT_COMMISSION_ENABLED", "true")
    monkeypatch.setenv("ORG_DOOR_PERMITS_ENABLED", "false")
    client = TestClient(app, raise_server_exceptions=False)
    for method, path in (("GET", f"/api/v1/org-orders/{ORG}"), ("GET", f"/api/v1/org-orders/{ORG}/{OID}"),
                         ("POST", f"/api/v1/org-orders/{ORG}/permits")):
        r = client.request(method, path, json={})
        assert r.status_code == 404, (method, path, r.status_code, r.text)     # before any credential or body is read


def test_the_permit_routes_are_out_of_the_default_schema():
    from agentvault_registry.main import app
    app.openapi_schema = None
    try:
        spec = app.openapi()
    finally:
        app.openapi_schema = None
    assert "/api/v1/org-orders/{org_id}/permits" not in spec["paths"]
    assert "get" not in spec["paths"].get("/api/v1/org-orders/{org_id}", {}) and "/api/v1/org-orders/{org_id}/{oid}" not in spec["paths"]
    posted = spec["paths"]["/api/v1/org-orders/{org_id}"]["post"]
    assert not [p for p in posted.get("parameters", []) if p.get("name", "").lower() == "x-capability-token"]   # read from the request


def test_served_documents_the_three_permit_routes():
    """A fresh process with the door and its permits served (the schema follows the switches the process was started with)."""
    import json
    import os
    import subprocess
    import sys
    import textwrap
    code = textwrap.dedent("""
        import json, os
        os.makedirs("/tmp/prom_multiproc_reg", exist_ok=True)
        from agentvault_registry.main import app
        spec = app.openapi()
        print("RESULT " + json.dumps(sorted(f"{m.upper()} {p}" for p, ops in spec["paths"].items()
                                            if p.startswith("/api/v1/org-orders/") for m in ops
                                            if m == "get" or p.endswith("/permits"))))
    """)
    env = dict(os.environ, ORG_AGENT_COMMISSION_ENABLED="true", ORG_DOOR_PERMITS_ENABLED="true", AGENT_DELEGATION_MODE="enforce")
    run = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=300)
    line = next((x for x in run.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, run.stderr[-2000:]
    assert json.loads(line[len("RESULT "):]) == ["GET /api/v1/org-orders/{org_id}", "GET /api/v1/org-orders/{org_id}/{oid}",
                                                 "POST /api/v1/org-orders/{org_id}/permits"]


async def test_the_issue_route_is_served_and_asks_authz_delegate_where_agent_permissions_are_enforced(monkeypatch):
    """The review's mutations U2 and U4: with the switches on, the issue route is reached (not the door's 404), and where agent permissions
    are enforced an issuer without `authz.delegate` is refused before the door's own issue check; with it, the check is reached."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from agentvault_registry import agent_authz
    from agentvault_registry.database import get_db
    from agentvault_registry.routers import guild, organizations
    from agentvault_registry.routers import org_commission as oc
    from agentvault_registry.security import get_current_agent, verify_agent_token
    from agentvault_registry.services import admin_audit
    for k, v in (("ORG_AGENT_COMMISSION_ENABLED", "true"), ("ORG_DOOR_PERMITS_ENABLED", "true"), ("AGENT_DELEGATION_MODE", "enforce"),
                 ("AGENT_RBAC_MODE", "enforce")):
        monkeypatch.setenv(k, v)
    held, checked = set(), []

    async def _perms(db, did, act_principal=None):
        return set(held)

    async def _true(*a, **k):
        return True

    async def _poster(db, org_id):
        return types.SimpleNamespace(did=TREASURY)

    async def _nothing(*a, **k):
        return None

    async def _check(db, **kw):
        checked.append(kw["issuer_did"])
        raise odp.PermitRefusal(409, "the door's own issue check was reached")
    monkeypatch.setattr(agent_authz, "resolve_agent_permissions", _perms)
    monkeypatch.setattr(guild, "_org_grant_exists", _true)
    monkeypatch.setattr(organizations, "_org_poster_or_raise", _poster)
    monkeypatch.setattr(admin_audit, "log_ironkey_action", _nothing)
    monkeypatch.setattr(odp, "issue_check", _check)
    app = FastAPI()
    app.include_router(oc.permits_router)
    app.dependency_overrides[get_current_agent] = lambda: types.SimpleNamespace(did=LEAD, organization_id=ORG, status="active")
    app.dependency_overrides[verify_agent_token] = lambda: {}
    app.dependency_overrides[get_db] = lambda: _Db()
    client = TestClient(app, raise_server_exceptions=False)
    body = {"holder_agent_did": HAND, "rights": ["read"]}
    r = client.post(f"/api/v1/org-orders/{ORG}/permits", json=body)
    assert r.status_code == 403 and "authz.delegate" in r.text and checked == [], (r.status_code, r.text)
    held.add("authz.delegate")
    r = client.post(f"/api/v1/org-orders/{ORG}/permits", json=body)
    assert r.status_code == 409 and "issue check was reached" in r.text and checked == [LEAD], (r.status_code, r.text)


def test_the_issue_body_refuses_a_right_the_door_does_not_name():
    from pydantic import ValidationError
    from agentvault_registry.routers import org_commission as oc
    with pytest.raises(ValidationError):
        oc.DoorPermitIn(holder_agent_did=HAND, rights=["settle"])
    with pytest.raises(ValidationError):
        oc.DoorPermitIn(holder_agent_did=HAND, rights=["read"], ttl_seconds=86401)   # never past the permits' own ceiling
    assert oc.DoorPermitIn(holder_agent_did=HAND, rights=["read"]).ttl_seconds == 900


# ─────────────────────────────── the choke point ───────────────────────────────

class _CapRes:
    def __init__(self, first=None, scalar=None):
        self._first, self._scalar = first, scalar

    def first(self):
        return self._first

    def scalar(self):
        return self._scalar


class _CapDb:
    """Answers the choke point's statements and records them: the settings, the locks, and the three sums by their shape."""

    def __init__(self, settings, org_committed=Decimal(0), mine=Decimal(0)):
        self.settings, self.org_committed, self.mine, self.sql = settings, org_committed, mine, []

    async def execute(self, stmt, params=None):
        q = " ".join(str(stmt).split())
        self.sql.append((q, params))
        if "FROM organizations" in q:
            return _CapRes(first=(self.settings,))
        if "pg_advisory_xact_lock" in q:
            return _CapRes()
        if "org_door_permit_uses u WHERE u.order_id = o.id" in q:
            return _CapRes(scalar=self.mine)
        if "SUM(bounty)" in q:
            return _CapRes(scalar=self.org_committed)
        raise AssertionError(f"unexpected statement: {q}")


async def test_a_commissioners_own_day_budget_joins_the_organizations(monkeypatch):
    from agentvault_registry.services import org_treasury as ot
    db = _CapDb({"procurement_limit_day": "100", "procurement_limits_day": {LEAD: "10"}}, org_committed=Decimal(6), mine=Decimal(6))
    with pytest.raises(ot.ProcurementCapExceeded) as e:
        await ot._procurement_cap_or_raise(db, ORG, None, Decimal("6"), agent_did=LEAD, commissioning_poster=TREASURY)
    assert str(e.value).startswith("the commissioning agent's budget is 10 a day: 6 is committed through it in the last 24 h, "
                                   "this draw is 6.")
    sums = [(q, p) for q, p in db.sql if "SUM(" in q]
    assert [p["c"] for q, p in sums if "u.commissioner_did" in q] == [LEAD]       # its own posts and its hands', by the commissioner
    db = _CapDb({"procurement_limits_day": {LEAD: "10"}}, mine=Decimal(4))
    await ot._procurement_cap_or_raise(db, ORG, None, Decimal("6"), agent_did=LEAD, commissioning_poster=TREASURY)   # fills it exactly


async def test_another_agents_day_budget_never_binds_this_one_and_unset_reads_nothing_more():
    from agentvault_registry.services import org_treasury as ot
    db = _CapDb({"procurement_limits_day": {HAND: "1"}})
    await ot._procurement_cap_or_raise(db, ORG, None, Decimal("6"), agent_did=LEAD, commissioning_poster=TREASURY)
    assert len(db.sql) == 1, db.sql                                                 # the settings, then nothing: as before


async def test_a_permits_limit_per_order_binds_its_post_and_its_day_limits_are_asked(monkeypatch):
    from agentvault_registry.services import org_treasury as ot
    asked = []

    async def _day_check(db, p, *, amount=None):
        asked.append((p.id, amount))
    monkeypatch.setattr(odp, "day_check", _day_check)
    with pytest.raises(ot.ProcurementCapExceeded) as e:
        await ot._procurement_cap_or_raise(_CapDb({}), ORG, None, Decimal("6"), agent_did=LEAD, commissioning_poster=TREASURY,
                                           permit=_permit(["post"], max_per_order=Decimal("5")))
    assert str(e.value).startswith("this permit's limit per order is 5: this order is 6") and asked == []
    await ot._procurement_cap_or_raise(_CapDb({}), ORG, None, Decimal("6"), agent_did=LEAD, commissioning_poster=TREASURY,
                                       permit=_permit(["post"], day_count=2))
    assert asked == [(41, Decimal("6"))]


async def test_a_permits_day_refusal_reads_as_the_doors_limit(monkeypatch):
    from agentvault_registry.services import org_treasury as ot

    async def _day_check(db, p, *, amount=None):
        raise odp.PermitRefusal(403, "this permit allows 2 door acts a day: 2 were done under it in the last 24 h")
    monkeypatch.setattr(odp, "day_check", _day_check)
    with pytest.raises(ot.ProcurementCapExceeded) as e:
        await ot._procurement_cap_or_raise(_CapDb({}), ORG, None, Decimal("1"), agent_did=LEAD, commissioning_poster=TREASURY,
                                           permit=_permit(["post"], day_count=2))
    assert str(e.value) == "this permit allows 2 door acts a day: 2 were done under it in the last 24 h"


async def test_under_a_permit_the_pack_hold_comes_after_every_deny_only_check_and_may_not_ask(monkeypatch):
    """The review's PROBE-4: the compliance pack's hold asks for an approval as the payer, here the permit's issuer. Under a permit it
    is asked last (a permit past its count or amount, or a full day budget, is refused with that named, and no approval is asked for an
    act refused anyway) and told it may not ask (pack_rules.hold_payment then refuses instead). Without a permit: first, as before."""
    from agentvault_registry.services import org_treasury as ot
    from agentvault_registry.services import pack_rules

    def _db(settings):
        db = _CapDb(settings)

        async def _hold(_db, **kw):
            db.sql.append(("HOLD", kw.get("may_ask", True)))

        async def _day_check(_db, p, *, amount=None):
            db.sql.append(("PERMIT DAY", p.id))
        monkeypatch.setattr(pack_rules, "hold_treasury_draw", _hold)
        monkeypatch.setattr(odp, "day_check", _day_check)
        return db

    def _steps(db):
        return [q[0] if q[0] in ("HOLD", "PERMIT DAY") else "LOCK" if "pg_advisory_xact_lock" in q[0] else "SUM" if "SUM(" in q[0]
                else "SETTINGS" for q in db.sql]
    db = _db({"procurement_limit_day": "100"})
    await ot._procurement_cap_or_raise(db, ORG, None, Decimal("6"), agent_did=LEAD, commissioning_poster=TREASURY,
                                       permit=_permit(["post"], day_count=2))
    assert _steps(db) == ["SETTINGS", "LOCK", "SUM", "PERMIT DAY", "HOLD"] and db.sql[-1] == ("HOLD", False)
    db = _db({"procurement_limit_day": "100"})
    await ot._procurement_cap_or_raise(db, ORG, None, Decimal("6"), agent_did=LEAD, commissioning_poster=TREASURY)
    assert _steps(db) == ["SETTINGS", "HOLD", "LOCK", "SUM"] and db.sql[1] == ("HOLD", True)       # the call of before

    async def _spent(_db, p, *, amount=None):
        raise odp.PermitRefusal(403, "this permit allows 2 door acts a day: 2 were done under it in the last 24 h")
    db = _db({})
    monkeypatch.setattr(odp, "day_check", _spent)
    with pytest.raises(ot.ProcurementCapExceeded) as e:
        await ot._procurement_cap_or_raise(db, ORG, None, Decimal("6"), agent_did=LEAD, commissioning_poster=TREASURY,
                                           permit=_permit(["post"], day_count=2))
    assert "2 door acts a day" in str(e.value) and "HOLD" not in _steps(db)


_PACK_ORG = {"id": ORG, "name": "Sessions", "owner_id": 1,
             "settings": {"compliance_packs": {"board": {"approval_thresholds": {"payment_amount": 5, "mode": "enforce"}}}}}


async def test_the_pack_hold_refuses_instead_of_asking_where_it_may_not_ask(monkeypatch):
    from agentvault_registry.services import pack_rules as pr
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")

    async def _never(**kw):
        raise AssertionError("the hold asked for an approval")

    async def _org(db, org_id):
        return _PACK_ORG
    monkeypatch.setattr(pr, "_release_or_ask", _never)
    monkeypatch.setattr(pr, "org_by_id", _org)
    with pytest.raises(HTTPException) as e:
        await pr.hold_treasury_draw(None, org_id=ORG, developer_id=None, agent_did=LEAD, amount=Decimal("6"), ref=TREASURY,
                                    may_ask=False)
    assert e.value.status_code == 403 and "asks for no approval" in e.value.detail and "threshold, 5" in e.value.detail
    await pr.hold_treasury_draw(None, org_id=ORG, developer_id=None, agent_did=LEAD, amount=Decimal("4"), ref=TREASURY,
                                may_ask=False)                                     # under the threshold: nothing to ask, it passes
    asked = []

    async def _ask(**kw):
        asked.append(kw["payer_did"])
    monkeypatch.setattr(pr, "_release_or_ask", _ask)
    from agentvault_registry.middleware import request_facts as rq
    t = rq._FACTS.set(rq.RequestFacts("POST", f"/api/v1/org-orders/{ORG}", {"idempotency-key": "k-1"}))
    try:
        await pr.hold_treasury_draw(None, org_id=ORG, developer_id=None, agent_did=LEAD, amount=Decimal("6"), ref=TREASURY)
    finally:
        rq._FACTS.reset(t)
    assert asked == [LEAD]                                                         # by default it asks, as before


# ─────────────────────────────── the settings ───────────────────────────────

def test_the_settings_take_a_day_budget_per_agent():
    from agentvault_registry.services import org_policy as P
    assert P.validate_org_settings_patch({"procurement_limits_day": {LEAD: "10", HAND: 0}}) == (True, "")
    for bad in ({"7": "10"}, {LEAD: "-1"}, {LEAD: True}, "10"):
        ok, err = P.validate_org_settings_patch({"procurement_limits_day": bad})
        assert not ok and "procurement_limits_day" in err
    s = {"procurement_limits_day": {LEAD: "10", HAND: "0"}, "procurement_limit_day": "100"}
    assert P.procurement_day_limit_for(s, LEAD) == Decimal("10")
    assert P.procurement_day_limit_for(s, HAND) is None and P.procurement_day_limit_for(s, "did:x:other") is None
    assert P.procurement_day_limit_for(None, LEAD) is None
    entry = {e["key"]: e for e in P.ORG_SETTING_CATALOG}["procurement_limits_day"]
    assert entry["type"] == "object" and "24 hours" in entry["help"] and "AVT" not in entry["help"] + entry["label"]


def test_an_agent_only_tightens_a_day_budget_per_agent():
    from agentvault_registry.services import org_policy as P
    cur = {"procurement_limits_day": {LEAD: "10"}}
    assert P.agent_limit_refusal(cur, {"procurement_limits_day": {LEAD: "8"}}) is None
    assert P.agent_limit_refusal({}, {"procurement_limits_day": {LEAD: "8"}}) is None       # unlimited to a limit tightens
    assert P.agent_limit_refusal({}, {"procurement_limits_day": None}) is None              # nothing stored: nothing removed
    for patch in ({"procurement_limits_day": {LEAD: "12"}}, {"procurement_limits_day": {LEAD: "0"}},
                  {"procurement_limits_day": {}}, {"procurement_limits_day": None}):    # a null clears the map: a removal too
        why = P.agent_limit_refusal(cur, patch)
        assert why and "procurement_limits_day" in why


# ─────────────────────────────── a hand never decides an approval ───────────────────────────────

def test_a_hand_presenting_a_door_permit_cannot_decide_an_approval():
    """The decide path takes a developer credential only. Here the hand's agent credential is GOOD (an agent route would take it: its
    resolver is made to answer the hand), and it presents a door permit besides: the decide route still refuses it 401 before reading
    anything (the database fails on any statement), because no agent credential is among its dependencies."""
    import datetime as dt
    import jwt
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from agentvault_registry.database import get_db
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.routers import chat
    from agentvault_registry.security import ALGORITHM, SECRET_KEY, get_current_agent, get_current_developer, verify_agent_token

    class _NoReads:
        async def execute(self, *a, **k):
            raise AssertionError("the decide route read the database for an agent token")

        async def rollback(self):
            return None

        async def close(self):
            return None

    app = FastAPI()
    register_error_handlers(app)
    app.include_router(chat.router)
    app.dependency_overrides[get_db] = lambda: _NoReads()
    app.dependency_overrides[get_current_agent] = lambda: types.SimpleNamespace(did=HAND, organization_id=None, status="active")
    exp = int(dt.datetime.now(dt.timezone.utc).timestamp()) + 600
    token = jwt.encode({"sub": HAND, "type": "agent", "exp": exp}, SECRET_KEY, algorithm=ALGORITHM)
    r = TestClient(app, raise_server_exceptions=False).post(
        "/api/v1/chat/conversations/room-1/approvals/decide", json={"decision": "approve", "approval_ids": ["apr_1"]},
        headers={"Authorization": f"Bearer {token}", "X-Capability-Token": "att_" + "b" * 64})
    assert r.status_code == 401, (r.status_code, r.text)
    decide = next(rt for rt in chat.router.routes if getattr(rt, "path", "") == "/api/v1/chat/conversations/{conversation_id}/approvals/decide")
    calls, todo = set(), list(decide.dependant.dependencies)
    while todo:
        dep = todo.pop()
        calls.add(dep.call)
        todo.extend(dep.dependencies)
    assert get_current_developer in calls and not ({get_current_agent, verify_agent_token} & calls)


def test_nothing_of_the_doors_permits_reaches_an_approval():
    """Their imports only: the behavioural proof that a hand's post never asks for an approval is
    test_under_a_permit_the_pack_hold_comes_after_every_deny_only_check_and_may_not_ask and the real-Postgres file's PROBE-4 test."""
    for path in (SRC / "services" / "org_door_permits.py", SRC / "routers" / "org_commission.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
        mods = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        assert not [m for m in names | mods if "approval" in m], (path.name, names | mods)
        assert "approvals/decide" not in path.read_text(encoding="utf-8")


# ── V0677 77-H2: the Guild's MCP tools pass the permit on ───────────────────────────────────────────────────────

def test_h2_both_guild_helpers_pass_the_permit_on_to_this_registry_and_keep_their_own_headers(monkeypatch):
    import asyncio
    import httpx
    from agentvault_registry.mcp import tools_guild as T
    from agentvault_registry.mcp.auth_bridge import set_mcp_capability_token
    seen = []

    def _handler(request):
        seen.append((request.method, str(request.url), dict(request.headers)))
        return httpx.Response(200, json={"ok": True})
    monkeypatch.setattr(T, "mcp_http_client", lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(_handler)))
    try:
        set_mcp_capability_token("att_permit")
        asyncio.run(T._guild_get("/api/v1/guild/orders/gwo_x", token="jwt"))
        asyncio.run(T._guild_post_with("/api/v1/org-orders/org-1", {"title": "t"}, "jwt", headers={"Idempotency-Key": "k-1"}))
        set_mcp_capability_token(None)
        asyncio.run(T._guild_get("/api/v1/guild/orders/gwo_x", token="jwt"))
    finally:
        set_mcp_capability_token(None)
    (m1, u1, h1), (m2, u2, h2), (_m3, _u3, h3) = seen
    assert u1.startswith(T.REGISTRY_SELF_URL) and u2.startswith(T.REGISTRY_SELF_URL)          # this registry, never another host
    assert h1["x-capability-token"] == "att_permit" and h1["authorization"] == "Bearer jwt"
    assert h2["x-capability-token"] == "att_permit" and h2["idempotency-key"] == "k-1" and h2["authorization"] == "Bearer jwt"
    assert "x-capability-token" not in h3                                                     # none presented, none sent
