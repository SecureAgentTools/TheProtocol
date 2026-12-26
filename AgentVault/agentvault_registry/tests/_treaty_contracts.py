"""V0688 87-TC: the world of contracts with a provider on another network, for the tests that need a REAL PostgreSQL.

It is the Guild's world (tests/_treaty_guild.guild_world: this registry, its treaty with B, B's frame with its ledger and its registry, which comes in
through the real federation door) with the contract routes beside them. The client is the Guild's poster (1000 ECU here), the provider its worker
(an empty account there). A contract is made, accepted, handed in, released and ended through the product's own routes: the provider's acts arrive as
B's registry relays them (POST /api/v1/federation/contract-command), and the room for each milestone is asked of B's ledger as an accept does.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import pytest
from fastapi import Request
from sqlalchemy import select, text

from agentvault_registry import models, security
from agentvault_registry.background_tasks import reactor_helpers
from agentvault_registry.config import settings
from agentvault_registry.routers import contract_federation, contracts_v2
from tests import _treaty_guild as g
from tests._treaty_guild import BFTD, WORKER, guild_world  # noqa: F401  (fixture)
from tests.test_federation_partner_roots_v0685_db import _migration_runner
from tests.test_a2a_cross_root_v0686_db import _idle

MIGRATION = "0331_contract_cross_root"
# what the migrations add and the models do not declare (0129's default, 0136's replicas)
DDL = (
    "ALTER TABLE contract_milestones ALTER COLUMN status SET DEFAULT 'pending'",
    """CREATE TABLE IF NOT EXISTS contract_replicas (cid VARCHAR(80) PRIMARY KEY, home_registry VARCHAR(300) NOT NULL, client_did VARCHAR(120),
       provider_did VARCHAR(120), title VARCHAR(200), currency VARCHAR(12), total_amount NUMERIC(30,10), status VARCHAR(20) NOT NULL,
       seq INTEGER NOT NULL DEFAULT 0, digest VARCHAR(64) NOT NULL, signature TEXT, payload JSONB NOT NULL DEFAULT '{}'::jsonb,
       stale BOOLEAN NOT NULL DEFAULT false, last_synced_at TIMESTAMPTZ NOT NULL DEFAULT now(), created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
       updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""",
)
COURIER = "/api/v1/federation/contract-courier"
MILESTONES = [{"title": "Survey", "amount": 10}, {"title": "Draft", "amount": 20}]


@pytest.fixture
async def contract_world(guild_world, monkeypatch):
    """Contracts between the two networks are switched on on both sides, and both registries run the contract exchange in enforce."""
    w = guild_world
    async with w.mk() as db:
        db_conn = await db.connection()
        await db_conn.run_sync(_migration_runner(MIGRATION, "upgrade"))
        for statement in DDL:
            await db.execute(text(statement))
        await db.commit()
    for name, value in {"CONTRACTS_V2_ENABLED": "true", "TREATY_CONTRACTS_MODE": "on"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(settings, "CONTRACTS_XFRAME_MODE", "enforce", raising=False)       # read from the settings object, built at import
    async def _notice(event, data, dids, **_k):
        w.notices.append((event, data.get("contract_id") or data.get("id"), data.get("status")))
    monkeypatch.setattr(reactor_helpers, "dispatch_webhook_for_agents", _notice)
    w.theirs.acts_on = {"a2a", "guild", "contracts"}
    w.there.says[COURIER] = {"relay": True, "mode": "enforce", "actions": sorted(contract_federation.RELAYABLE)}      # the partner's courier
    w.app.include_router(contracts_v2.router)

    async def _actor(request: Request):
        did = request.headers.get("Authorization", "").split("agent ", 1)[-1].strip()
        async with w.mk() as db:
            agent = (await db.execute(select(models.Agent).where(models.Agent.did == did))).scalar_one_or_none()
        return {"kind": "agent", "agent_did": did, "agent": agent}
    w.app.dependency_overrides[security.get_current_actor_for_read] = _actor
    w.app.include_router(contract_federation.router)
    return w


# -- the two sides act ---------------------------------------------------------------------------------------------------------------------

async def create(w, *, milestones: Optional[List[Dict[str, Any]]] = None, provider: str = WORKER, status: Optional[int] = 200, **body) -> Any:
    """The client's offer to the provider; the contract id when it was made."""
    rows = MILESTONES if milestones is None else milestones
    out = await g.here(w, "POST", "/api/v1/contracts/v2", {"title": "Survey the harbour", "total_amount": sum(m["amount"] for m in rows), "milestones": rows,
                                                           "provider_did": provider, **body}, status=status)
    return out["id"] if status == 200 else out


async def relay(w, cid: str, action: str, *, status: Optional[int] = 200, actor: str = WORKER, frame: str = BFTD, key: Optional[str] = None,
                payload: Optional[Dict[str, Any]] = None) -> Any:
    """The provider's act, as the registry of the provider's frame relays it."""
    return await g.there(w, "POST", "/api/v1/federation/contract-command",
                         {"cid": cid, "action": action, "actor_did": actor, "idempotency_key": key or f"{action}-{cid}-{(payload or {}).get('seq', 0)}",
                          "payload": payload or {}}, status=status, frame=frame)


async def accept(w, cid: str, *, status: Optional[int] = 200) -> Any:
    return await relay(w, cid, "offer.accept", status=status)


async def hand_in(w, cid: str, seq: int, *, status: Optional[int] = 200) -> Any:
    return await relay(w, cid, "milestone.submit", payload={"seq": seq, "deliverable": {"text": f"Done {seq}."}}, status=status)


async def release(w, cid: str, seq: int, *, status: Optional[int] = 200) -> Any:
    return await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/milestones/{seq}/release", {"stars": 4}, status=status)


async def reject(w, cid: str, seq: int, *, status: Optional[int] = 200) -> Any:
    return await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/milestones/{seq}/reject", {"reason": "half of it is missing"}, status=status)


async def resolve(w, cid: str, pct: int, *, status: Optional[int] = 200) -> Any:
    """The administrator's split of a disputed contract."""
    return await g.here(w, "POST", f"/api/v1/admin/contracts/{cid}/resolve", {"provider_pct": pct, "note": "half was done"}, status=status)


async def accepted(w, **body) -> str:
    cid = await create(w, **body)
    await accept(w, cid)
    return cid


async def delivered(w, seqs=(1,), **body) -> str:
    cid = await accepted(w, **body)
    for seq in seqs:
        await hand_in(w, cid, seq)
    return cid


async def end_held(w, cid: str, ending: str, *, status: Optional[int] = 200, reason: str = "the treaty is over") -> Any:
    """The administrator's act on delivered work whose treaty ended."""
    return await g.end_held(w, cid, ending, status=status, reason=reason, act="contracts")


# -- what is read after them -------------------------------------------------------------------------------------------------------------------

async def contract(w, cid: str) -> Dict[str, Any]:
    return await g.row(w, "contracts", "id", cid)


async def milestones(w, cid: str) -> Dict[int, str]:
    async with w.mk() as db:
        rows = (await db.execute(text("SELECT seq, status FROM contract_milestones WHERE contract_id = :c ORDER BY seq"), {"c": cid})).all()
    return {int(seq): status for seq, status in rows}


async def events(w, cid: str) -> List[tuple]:
    """The contract's events: (what, who, what it says)."""
    async with w.mk() as db:
        rows = (await db.execute(text("SELECT event_type, actor_did, payload FROM contract_events WHERE contract_id = :c ORDER BY seq, id"), {"c": cid})).all()
    return [tuple(r) for r in rows]


async def kinds(w, cid: str) -> List[str]:
    return [kind for kind, _who, _says in await events(w, cid)]


async def rooms(w, cid: str) -> Dict[str, str]:
    """The room kept for each milestone, by its reference: open, ended."""
    async with w.mk() as db:
        rows = (await db.execute(text("SELECT reference, state FROM cross_root_reservations WHERE act = 'contracts' AND reference LIKE :r ORDER BY reference"),
                                 {"r": f"{cid}:m%"})).all()
    return {ref: state for ref, state in rows}


async def sweep(w) -> Dict[str, int]:
    """One round of the step that brings these contracts to where their payments and their treaty are."""
    from agentvault_registry.services import contract_cross_root
    async with w.mk() as db:
        out = await contract_cross_root.reconcile(db)
    await _idle()
    return {k: v for k, v in out.items() if v}
