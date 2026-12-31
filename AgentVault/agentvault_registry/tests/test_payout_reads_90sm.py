"""V0691 90-SM C9: the four reads about payouts on locked units need a sign-in: the agent, its owner or a treasury
administrator, as the ledger's own history route has it; a whole run's records a treasury administrator only.

No database: the sessions are stand-ins that record what was asked of them."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from agentvault_registry.core.staking_gate import require_staking_rewards_enabled
from agentvault_registry.database import get_db
from agentvault_registry.routers import staking_rewards as sr

DID = "did:theprotocol:local:00000000-0000-4000-8000-000000000001"
BASE = "/api/v1/staking/rewards"
READS = [f"{BASE}/estimate/{DID}", f"{BASE}/distributions/d-1/records", f"{BASE}/agents/{DID}/history",
         f"{BASE}/agents/{DID}/auto-compound"]


class _Db:
    """`owns`: whether the ownership question finds the caller's row. `asked` counts the statements."""

    def __init__(self, owns=False):
        self.owns, self.asked = owns, 0

    async def execute(self, statement):
        self.asked += 1
        return SimpleNamespace(first=lambda: (1,) if self.owns else None,
                               scalar_one_or_none=lambda: SimpleNamespace(auto_compound_enabled=True),
                               scalars=lambda: SimpleNamespace(all=lambda: []))


def _developer(**flags):
    return {"kind": "developer", "developer": SimpleNamespace(id=7, is_admin=False, admin_treasury=False,
                                                             must_change_password=False, **flags)}


@pytest.mark.parametrize("path", READS)
def test_without_a_sign_in_each_read_is_refused_before_anything_is_read(path):
    db = _Db()
    app = FastAPI()
    app.include_router(sr.router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_staking_rewards_enabled] = lambda: None
    assert TestClient(app).get(path).status_code == 401
    assert db.asked == 0


async def test_the_agent_reads_its_own_and_no_other_agents():
    db = _Db()
    await sr._require_reads_payouts(db, {"kind": "agent", "agent_did": DID}, DID)
    with pytest.raises(HTTPException) as e:
        await sr._require_reads_payouts(db, {"kind": "agent", "agent_did": DID + "9"}, DID)
    assert e.value.status_code == 403 and db.asked == 0


async def test_the_owner_and_a_treasury_administrator_read_and_nobody_else(monkeypatch):
    from agentvault_registry.routers import teg_transactions
    await sr._require_reads_payouts(_Db(owns=True), _developer(), DID)
    with pytest.raises(HTTPException) as e:
        await sr._require_reads_payouts(_Db(owns=False), _developer(), DID)
    assert e.value.status_code == 403
    admins = []
    monkeypatch.setattr(teg_transactions, "reads_every_ledger", lambda developer: admins.append(developer.id) or True)
    db = _Db(owns=False)
    await sr._require_reads_payouts(db, _developer(), DID)
    assert admins == [7] and db.asked == 0


@pytest.mark.parametrize("read", [sr.get_agent_reward_history, sr.get_auto_compound_settings])
async def test_a_stranger_reaches_nothing_of_the_agent(read):
    db = _Db(owns=False)
    kwargs = {"limit": 30, "offset": 0} if read is sr.get_agent_reward_history else {}
    with pytest.raises(HTTPException) as e:
        await read(agent_did=DID, db=db, actor=_developer(), **kwargs)
    assert e.value.status_code == 403 and db.asked == 1          # the ownership question and nothing after it


async def test_the_owner_still_gets_both(monkeypatch):
    assert (await sr.get_auto_compound_settings(agent_did=DID, db=_Db(owns=True), actor=_developer())).enabled is True
    assert await sr.get_agent_reward_history(agent_did=DID, db=_Db(owns=True), actor=_developer(), limit=30, offset=0) == []
