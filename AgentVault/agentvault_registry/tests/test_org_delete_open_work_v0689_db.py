"""V0689 89-NT: an organization with orders or contracts that have not ended is not deleted; each is named, so a page can link to it.

Its orders: posted from its treasury, or won by it as a firm, a held payout among them. Its contracts: offered or running, with its treasury on a
side or the firm as payee. What has ended, and a draft, holds nobody up. On a REAL PostgreSQL, through the delete route.
"""
from __future__ import annotations

import os
import types
from decimal import Decimal

import pytest
from fastapi import HTTPException

URL = os.getenv("ORGS_TEST_DB", "")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import guild as guild_router  # noqa: E402
from agentvault_registry.routers import organizations as orgs_router  # noqa: E402
from agentvault_registry.services import org_treasury  # noqa: E402
from agentvault_registry.services.exchange_service import mover  # noqa: E402
from tests._treaty_contracts import contract_world  # noqa: E402,F401  (fixture: the contracts' tables, the replicas' among them)
from tests._treaty_guild import guild_world  # noqa: E402,F401  (fixture)
from tests.test_a2a_cross_root_v0686_db import frame, mk, world  # noqa: E402,F401  (fixtures)

ORG = "org_open_work"
TREASURY = "did:theprotocol:here:firm-treasury"
OTHER = "did:theprotocol:here:someone"
D = Decimal


@pytest.fixture
async def w(contract_world, monkeypatch):
    async def _nothing_held(did):
        return D(0)

    monkeypatch.setattr(mover, "agent_balance", _nothing_held)
    async with contract_world.mk() as db:
        db.add(models.Organization(id=ORG, name="Open Work", slug="open-work", owner_id=1, treasury_agent_did=TREASURY, is_active=True))
        await db.commit()
    return contract_world


def _order(n: str, status: str, *, poster: str = TREASURY, payee_org: str = None) -> models.GuildWorkOrder:
    return models.GuildWorkOrder(id=f"gwo_{n}", poster_did=poster, title=f"Order {n}", bounty=D(5), currency="ECU", status=status, payee_org_id=payee_org)


def _contract(n: str, status: str, *, client: str = TREASURY, provider: str = OTHER, payee_org: str = None, origin: str = "direct",
              ref: str = None) -> models.Contract:
    return models.Contract(id=f"ctr_{n}", contract_type="work_order", origin_surface=origin, origin_ref=ref, client_did=client, provider_did=provider,
                           payee_org_id=payee_org, title=f"Contract {n}", total_amount=D(7), currency="ECU", status=status)


async def _rows(w, *rows):
    async with w.mk() as db:
        for row in rows:
            db.add(row)
        await db.commit()


async def _delete(w):
    async with w.mk() as db:
        return await orgs_router.delete_organization(org_id=ORG, current_developer=types.SimpleNamespace(id=1), db=db)


async def _blockers(w):
    with pytest.raises(HTTPException) as refused:
        await _delete(w)
    assert refused.value.status_code == 409, refused.value.detail
    return refused.value.detail["blockers"]


async def test_open_orders_and_held_payouts_stop_the_deletion_and_are_named(w):
    await _rows(w, _order("open", "open"), _order("won", "awarded", poster=OTHER, payee_org=ORG), _order("stuck", "disputed"),
                _order("paid", "settled"), _order("gone", "cancelled"), _order("late", "expired"), _order("others", "open", poster=OTHER))
    async with w.mk() as db:
        await guild_router._audit(db, "gwo_stuck", 1, "xf_stage_retained", "system",
                                  {"amount": "5", "stage_agent": OTHER, "error": "x", "held_for": "admin", "outcome_unknown": True})
        await db.commit()
    said = {b["order_id"]: b for b in await _blockers(w)}
    assert sorted(said) == ["gwo_open", "gwo_stuck", "gwo_won"]
    assert (said["gwo_open"]["kind"], said["gwo_open"]["side"], said["gwo_open"]["title"], D(said["gwo_open"]["amount"]), said["gwo_open"]["currency"]) == \
        ("open_order", "poster", "Order open", 5, "ECU")
    assert (said["gwo_won"]["kind"], said["gwo_won"]["side"]) == ("open_order", "payee")
    assert said["gwo_stuck"]["kind"] == "held_payout"


async def test_offered_and_running_contracts_stop_the_deletion_and_an_orders_contract_is_named_once(w):
    await _rows(w, _order("open", "awarded"))
    await _rows(w, _contract("offered", "offered"), _contract("running", "in_progress", client=OTHER, provider=TREASURY),
                _contract("firm", "disputed", client=OTHER, provider=OTHER, payee_org=ORG),
                _contract("draft", "draft"), _contract("done", "completed"), _contract("dropped", "cancelled"), _contract("others", "in_progress", client=OTHER),
                _contract("mirror", "agreed", origin="guild", ref="gwo_open"))
    said = await _blockers(w)
    assert sorted((b["kind"], b.get("contract_id") or b.get("order_id"), b["side"]) for b in said) == [
        ("open_contract", "ctr_firm", "provider"), ("open_contract", "ctr_offered", "client"), ("open_contract", "ctr_running", "provider"),
        ("open_order", "gwo_open", "poster")]


async def test_a_contract_held_on_another_network_stops_it_too(w):
    async with w.mk() as db:
        await db.execute(text(
            "INSERT INTO contract_replicas (cid, home_registry, client_did, provider_did, title, currency, total_amount, status, seq, digest, payload) "
            "VALUES ('ctr_far', 'elsewhere', :c, :p, 'Far contract', 'ECU', 9, 'in_progress', 1, 'd', CAST('{}' AS JSONB))"), {"c": OTHER, "p": TREASURY})
        await db.commit()
    (row,) = await _blockers(w)
    assert (row["kind"], row["contract_id"], row["side"], row["title"]) == ("open_contract", "ctr_far", "provider", "Far contract")


async def test_once_the_work_has_ended_the_organization_is_deleted(w):
    await _rows(w, _order("open", "open"), _contract("running", "in_progress"))
    assert len(await _blockers(w)) == 2
    async with w.mk() as db:
        await db.execute(text("UPDATE guild_work_orders SET status = 'cancelled' WHERE id = 'gwo_open'"))
        await db.execute(text("UPDATE contracts SET status = 'completed' WHERE id = 'ctr_running'"))
        await db.commit()
    assert (await _delete(w))["message"] == "Organization deleted successfully"
    async with w.mk() as db:
        assert await org_treasury.org_treasury_blockers(db, ORG) == []
