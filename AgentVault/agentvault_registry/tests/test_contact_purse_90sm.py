"""V0691 90-SM C3: an account the registry keeps (an organization's or a listing's treasury, the exchange's gateway) is
nobody's contact purse, whoever's id its row carries."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from agentvault_registry.services import contact_policy as cp
from agentvault_registry.services.chat_service import ChatError

KEPT = ["did:theprotocol:orgtreasury-7", "did:theprotocol:org-acme-treasury", "did:theprotocol:agora-gateway",
        "did:theprotocol:agora-gateway-2", " DID:TheProtocol:OrgTreasury-7 "]


class _Db:
    """Says yes to the ownership question, so only the rule under test can refuse."""

    def __init__(self):
        self.asked = []

    async def execute(self, statement, params=None):
        self.asked.append(dict(params or {}))
        return SimpleNamespace(first=lambda: (1,))

    async def commit(self):
        pass


@pytest.mark.parametrize("purse", KEPT)
async def test_an_account_the_registry_keeps_is_no_purse(purse):
    db = _Db()
    with pytest.raises(ChatError) as e:
        await cp.set_declaration(db, 1, purse_did=purse)
    assert e.value.status_code == 422 and db.asked == []


async def test_an_agent_of_ones_own_still_is(monkeypatch):
    async def declaration(db, developer_id):
        return {"ok": True}

    monkeypatch.setattr(cp, "declaration", declaration)
    db = _Db()
    assert await cp.set_declaration(db, 1, purse_did="did:theprotocol:local:agent-1") == {"ok": True}
    assert [p.get("pd") for p in db.asked] == [None, "did:theprotocol:local:agent-1"]     # the ownership look, the write
