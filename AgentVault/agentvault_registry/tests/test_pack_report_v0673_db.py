"""V0673 73-P6 (order gwo_71dcd65ad177bbf2fd483344; design 2 section 3.5; session-lead's work room seq 896), on a REAL PostgreSQL through the
REAL report cycle (services/pack_report.run_cycle) and the REAL routes: the reporting rule writes the organization a signed report on its
interval, and a report a whole interval late reads overdue.

Pinned (the order's list): a report is signed and verifies OFFLINE with the registry's published key (and one changed byte fails it); a late
one is flagged overdue. Beside them: the report states each rule's mode, the pack's decisions in its period by rule, rail and outcome (another
pack's, another organization's and an out-of-period decision are not counted), the approvals that released holds, the rooms' windows, the
treasury at TPSA-2's cut (the settled seq and the fold's balance of the organization's treasury), or not_measured with what the store answered
(404: the cut is off there), never another figure; the reports chain (number, the previous digest) and a second cycle before the interval
writes nothing; shadow writes nothing; the frame's off reads nothing; current, due, overdue; a member reads the list and downloads the
envelope, a non-member does not, and a report of another organization is not found.

RED before: no report, no table, no route. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE. The event store is stubbed at
its two GETs (pack_report._cut_get): the cut's own arithmetic is the store's (71-A4's tests).
"""
from __future__ import annotations

import base64
import contextlib
import copy
import datetime as dt
import hashlib
import json
import os
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import pack_report as pr  # noqa: E402

ORG, OTHER = "org-a", "org-b"
TREASURY = "did:theprotocol:a.example:0000000a-0000-4000-8000-00000000ee01"
NOW = dt.datetime(2026, 11, 22, 12, 0, tzinfo=dt.timezone.utc)


def pack(interval=7, mode="enforce"):
    return {"compliance_packs": {
        "supervisor": {"reporting": {"interval_days": interval, "label": "Weekly supervisor report", "mode": mode},
                       "approval_thresholds": {"payment_amount": 100, "mode": "enforce"},
                       "retention": {"chat_message_days": 2, "mode": "enforce"}},
        "other": {"approval_thresholds": {"payment_amount": 5, "mode": "shadow"}}}}


def canonical(doc) -> bytes:
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def verify_offline(envelope: dict, jwks: dict):
    """The SDK verifier's steps (as tests/test_distribution_report_v0667_db.py), on the document and the published keys alone: (ok, reason)."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    if hashlib.sha256(canonical(envelope.get("report"))).hexdigest() != envelope.get("digest"):
        return False, "digest"
    sig = envelope.get("signature") or {}
    jwk = next((k for k in (jwks.get("keys") or []) if k.get("kid") == sig.get("kid")), None)
    if jwk is None:
        return False, "no key"
    payload = {p: envelope.get(p) for p in sig.get("signed_canonical", [])}
    raw = base64.urlsafe_b64decode(jwk["x"] + "=" * (-len(jwk["x"]) % 4))
    value = sig["value"]
    try:
        Ed25519PublicKey.from_public_bytes(raw).verify(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)), canonical(payload))
    except InvalidSignature:
        return False, "signature"
    return True, None


class Store:
    """The event store's two cut GETs: the settled seq and the fold at it (or the status a store answers)."""
    def __init__(self):
        self.status = 200
        self.calls = []
        self.balances = [{"account": TREASURY, "liquid": "1250.5", "staked": "100"}, {"account": "did:x:else", "liquid": "7", "staked": "0"}]

    async def get(self, path, params):
        self.calls.append(path)
        if self.status != 200:
            return self.status, {"detail": "Not Found"} if self.status == 404 else {"detail": "open"}
        if path.endswith("/settled-seq"):
            return 200, {"settled_seq": 4242, "waited_for": 0, "waited_ms": 3}
        assert params["seq"] == 4242 and params["balances"] == "true"
        return 200, {"method": "tpsa2-ledger-fold-v1", "as_of_event_seq": 4242, "settled_seq": 4242, "balances_root": "ab" * 32,
                     "total_circulating": "1357.5", "net_supply": "1357.5", "delta": "0", "balances": self.balances}


@pytest.fixture
async def world(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        for i in (1, 2, 3):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        await s.flush()
        s.add(models.Organization(id=ORG, name="Firm A", slug="firm-a", owner_id=1, is_active=True, settings=pack(), treasury_agent_did=TREASURY))
        s.add(models.Organization(id=OTHER, name="Firm B", slug="firm-b", owner_id=3, is_active=True, settings=pack()))
        await s.flush()
        s.add(models.OrganizationMember(id="om-1", organization_id=ORG, developer_id=1, role="owner", is_active=True))
        s.add(models.OrganizationMember(id="om-2", organization_id=ORG, developer_id=2, role="member", is_active=True))
        s.add(models.OrganizationMember(id="om-3", organization_id=OTHER, developer_id=3, role="owner", is_active=True))
        for rid, kind, org, own, host in (("room-1", "org", ORG, None, None), ("room-2", "room", ORG, 24, None),
                                          ("room-copy", "room", ORG, None, "https://elsewhere.example"), ("dm-1", "dm", None, None, None)):
            s.add(models.Conversation(id=rid, kind=kind, org_id=org, retention_hours=own, host_registry=host,
                                      created_by_ptype="dev", created_by_id="1"))
        await s.commit()

    @contextlib.asynccontextmanager
    async def _ctx():
        async with mk() as s:
            yield s
    from agentvault_registry import database
    monkeypatch.setattr(database, "get_db_context", _ctx)
    store = Store()
    monkeypatch.setattr(pr, "_cut_get", store.get)
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")
    yield SimpleNamespace(mk=mk, store=store)
    await engine.dispose()


async def event(w, *, org=ORG, pack_="supervisor", outcome="held", rail="POST /api/v1/teg/transfer", rule="approval_thresholds", at=None,
                approval=None):
    async with w.mk() as s:
        s.add(models.OrgComplianceEvent(org_id=org, rule=rule, pack=pack_, outcome=outcome, rail=rail, approval_id=approval,
                                        at=at or NOW - dt.timedelta(days=1)))
        await s.commit()


async def reports(w, org=ORG):
    async with w.mk() as s:
        return (await s.execute(text("SELECT number, pack, digest, envelope, period_start, period_end, settled_seq FROM org_compliance_reports "
                                     "WHERE org_id = :o ORDER BY number"), {"o": org})).mappings().all()


async def jwks(w) -> dict:
    async with w.mk() as s:
        rows = (await s.execute(text("SELECT registry_spiffe_id, rotation_seq, public_jwk, algorithm FROM registry_signing_keys "
                                     "WHERE expires_at IS NULL"))).mappings().all()
    return {"keys": [{**dict(r["public_jwk"]), "kid": f"{r['registry_spiffe_id']}#{r['rotation_seq']}", "alg": r["algorithm"]} for r in rows]}


@pytest.mark.asyncio
async def test_a_report_is_signed_and_verifies_offline_and_one_changed_byte_fails(world):
    out = await pr.run_cycle(now=NOW)
    assert [(x["org_id"], x["pack"], x["number"]) for x in out["written"]] == [(ORG, "supervisor", 1), (OTHER, "supervisor", 1)]
    (r,) = await reports(world)
    env = r["envelope"]
    keys = await jwks(world)
    assert env["kind"] == "compliance.pack.report" and env["signature"]["alg"] == "EdDSA" and env["digest"] == r["digest"]
    assert env["subject"] == f"organization:{ORG}/pack:supervisor/report:1"
    assert verify_offline(env, keys) == (True, None)
    for path in (("label",), ("treasury", "liquid"), ("decisions", "released_approvals")):
        bad = copy.deepcopy(env)
        node = bad["report"]
        for k in path[:-1]:
            node = node[k]
        node[path[-1]] = "x" if not isinstance(node[path[-1]], list) else ["apr_forged"]
        assert verify_offline(bad, keys) == (False, "digest"), path
    bad = copy.deepcopy(env)
    bad["report"] = copy.deepcopy(env["report"])
    bad["subject"] = f"organization:{OTHER}/pack:supervisor/report:1"
    assert verify_offline(bad, keys) == (False, "signature")


@pytest.mark.asyncio
async def test_the_report_states_the_packs_rules_decisions_rooms_and_treasury_at_the_cut(world):
    await event(world, outcome="held")
    await event(world, outcome="held")
    await event(world, outcome="released", approval="apr_2")
    await event(world, outcome="released", approval="apr_1", rail="POST /api/v1/contracts/v2")
    await event(world, outcome="would_hold", rail="POST /api/v1/a2a-payment/settle")
    await event(world, pack_="other", outcome="would_hold")                                   # another pack: not this report's
    await event(world, org=OTHER, outcome="held")                                             # another organization
    await event(world, outcome="held", at=NOW - dt.timedelta(days=9))                         # before the period (the 7 days before)
    await pr.run_cycle(now=NOW)
    rep = (await reports(world))[0]["envelope"]["report"]
    assert rep["organization"] == ORG and rep["pack"] == "supervisor" and rep["label"] == "Weekly supervisor report"
    assert rep["number"] == 1 and rep["previous"] is None and rep["interval_days"] == 7
    assert rep["period"] == {"start": (NOW - dt.timedelta(days=7)).isoformat(), "end": NOW.isoformat()}
    assert {r["rule"]: (r["mode"], r["effective"]) for r in rep["rules"]} == {
        "reporting": ("enforce", "enforce"), "approval_thresholds": ("enforce", "enforce"), "retention": ("enforce", "enforce")}
    assert rep["decisions"]["counts"] == [
        {"rule": "approval_thresholds", "rail": "POST /api/v1/a2a-payment/settle", "outcome": "would_hold", "count": 1},
        {"rule": "approval_thresholds", "rail": "POST /api/v1/contracts/v2", "outcome": "released", "count": 1},
        {"rule": "approval_thresholds", "rail": "POST /api/v1/teg/transfer", "outcome": "held", "count": 2},
        {"rule": "approval_thresholds", "rail": "POST /api/v1/teg/transfer", "outcome": "released", "count": 1}]
    assert rep["decisions"]["released_approvals"] == ["apr_1", "apr_2"]
    assert rep["rooms"] == {"pack_window": {"hours": 48, "mode": "enforce", "pack": "supervisor"},
                            "rooms": [{"room": "room-1", "own_hours": None, "effective_hours": 48},
                                      {"room": "room-2", "own_hours": 24, "effective_hours": 24}]}   # the copy and the DM are not its rooms
    t = rep["treasury"]
    assert (t["state"], t["account"], t["source"], t["as_of_event_seq"], t["liquid"], t["staked"], t["total"]) == (
        "measured", TREASURY, "org", 4242, "1250.5", "100", "1350.5")
    assert t["method"] == "tpsa2-ledger-fold-v1" and t["ledger"] == {"balances_root": "ab" * 32, "total_circulating": "1357.5",
                                                                     "net_supply": "1357.5", "delta": "0"}
    assert world.store.calls == ["/api/v1/projections/settled-seq", "/api/v1/projections/supply-at"]   # read once for the cycle
    assert (await reports(world))[0]["settled_seq"] == 4242


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [404, 503])
async def test_a_cut_the_store_does_not_answer_reads_not_measured_with_what_it_answered_never_another_figure(world, status):
    world.store.status = status
    await pr.run_cycle(now=NOW)
    (r,) = await reports(world)
    t = r["envelope"]["report"]["treasury"]
    assert t["state"] == "not_measured" and t["account"] == TREASURY and str(status) in t["why"] and "liquid" not in t
    assert ("SUPPLY_CUT_ENABLED" in t["why"]) == (status == 404)
    assert r["settled_seq"] is None


@pytest.mark.asyncio
async def test_the_reports_chain_and_a_cycle_before_the_interval_writes_nothing(world):
    await pr.run_cycle(now=NOW)
    out = await pr.run_cycle(now=NOW + dt.timedelta(days=6, hours=23))                       # not yet due
    assert out["written"] == [] and len(await reports(world)) == 1
    await event(world, outcome="held", at=NOW + dt.timedelta(days=3))
    await pr.run_cycle(now=NOW + dt.timedelta(days=7, hours=1))
    first, second = await reports(world)
    rep = second["envelope"]["report"]
    assert rep["number"] == 2 and rep["previous"] == {"number": 1, "digest": first["digest"]}
    assert rep["period"]["start"] == first["envelope"]["report"]["period"]["end"]             # contiguous: nothing falls between two reports
    assert [c["count"] for c in rep["decisions"]["counts"]] == [1]
    assert verify_offline(second["envelope"], await jwks(world)) == (True, None)


@pytest.mark.asyncio
async def test_shadow_writes_nothing_and_the_frames_off_reads_nothing(world, monkeypatch):
    async with world.mk() as s:
        await s.execute(text("UPDATE organizations SET settings = CAST(:v AS json)"), {"v": json.dumps(pack(mode="shadow"))})
        await s.commit()
    out = await pr.run_cycle(now=NOW)
    assert out["written"] == [] and {x["org_id"] for x in out["would_report"]} == {ORG, OTHER} and await reports(world) == []
    assert world.store.calls == []
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "off")
    assert await pr.run_cycle(now=NOW) == {"frame": "off", "written": [], "would_report": [], "skipped": []}
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "shadow")                                     # the frame's shadow lowers an enforced rule
    async with world.mk() as s:
        await s.execute(text("UPDATE organizations SET settings = CAST(:v AS json)"), {"v": json.dumps(pack())})
        await s.commit()
    assert (await pr.run_cycle(now=NOW))["written"] == [] and await reports(world) == []


def test_current_due_and_overdue():
    end = NOW
    assert pr.state_of(None, 7, NOW)["state"] == "due"
    assert pr.state_of(end, 7, NOW + dt.timedelta(days=6))["state"] == "current"
    assert pr.state_of(end, 7, NOW + dt.timedelta(days=7))["state"] == "due"
    late = pr.state_of(end, 7, NOW + dt.timedelta(days=14))
    assert late == {"state": "overdue", "due_at": (NOW + dt.timedelta(days=7)).isoformat(), "overdue_at": (NOW + dt.timedelta(days=14)).isoformat()}


# ── the routes ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────


def app_for(w):
    from fastapi import FastAPI
    from agentvault_registry.database import get_db
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.routers import organizations as route
    from agentvault_registry.security import get_current_developer
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(route.router)

    async def _db():
        async with w.mk() as s:
            yield s
    app.dependency_overrides[get_db] = _db
    app.state.as_dev = 1
    app.dependency_overrides[get_current_developer] = lambda: SimpleNamespace(id=app.state.as_dev, is_admin=False)
    return app


async def get(app, path, as_dev):
    app.state.as_dev = as_dev
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://r.example") as c:
        return await c.get(path)


@pytest.mark.asyncio
async def test_a_late_report_is_flagged_overdue_on_the_organizations_list(world, monkeypatch):
    await pr.run_cycle(now=NOW)
    app = app_for(world)
    real = pr.organization_reports

    async def at(db, org, **kw):
        return await real(db, org, now=at.now, **kw)
    monkeypatch.setattr(pr, "organization_reports", at)
    for days, state in ((1, "current"), (8, "due"), (15, "overdue")):
        at.now = NOW + dt.timedelta(days=days)
        body = (await get(app, f"/api/v1/organizations/{ORG}/compliance-reports", 2)).json()
        (p,) = body["packs"]
        assert (p["pack"], p["mode"], p["interval_days"], p["state"]) == ("supervisor", "enforce", 7, state), body
        assert p["last"]["number"] == 1 and p["overdue_at"] == (NOW + dt.timedelta(days=14)).isoformat()
    assert [r["number"] for r in body["reports"]] == [1] and body["reports"][0]["pack"] == "supervisor"


@pytest.mark.asyncio
async def test_a_member_downloads_the_signed_envelope_and_no_one_else_does(world):
    await pr.run_cycle(now=NOW)
    app = app_for(world)
    lst = (await get(app, f"/api/v1/organizations/{ORG}/compliance-reports", 2)).json()
    rid = lst["reports"][0]["id"]
    env = (await get(app, f"/api/v1/organizations/{ORG}/compliance-reports/{rid}", 2)).json()
    assert verify_offline(env, await jwks(world)) == (True, None)
    assert (await get(app, f"/api/v1/organizations/{ORG}/compliance-reports/{rid}", 3)).status_code == 403     # not a member
    assert (await get(app, f"/api/v1/organizations/{ORG}/compliance-reports", 3)).status_code == 403
    other_id = (await get(app, f"/api/v1/organizations/{OTHER}/compliance-reports", 3)).json()["reports"][0]["id"]
    assert (await get(app, f"/api/v1/organizations/{ORG}/compliance-reports/{other_id}", 2)).status_code == 404  # another organization's
