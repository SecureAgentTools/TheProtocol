"""V0689 89-CS: one rule for who reads a contract, at every door.

The two sides and whoever answers for them: a party agent or its hand, the developer who created a party, the owner of an organization whose
treasury is a party, an administrator. An open offer is anybody's to read. A draft, sent or deleted unsent, has only the client's side. On a REAL
PostgreSQL through the routes, with developer tokens as the registry issues them, and with a contract born from a Guild order.
"""
from __future__ import annotations

import os

import pytest
from fastapi import Request

URL = os.getenv("ORGS_TEST_DB", "")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402

from agentvault_registry import models, security  # noqa: E402
from agentvault_registry.routers import contracts as old_door  # noqa: E402
from tests import _treaty_guild as g  # noqa: E402
from tests._treaty_contracts import contract_world, create  # noqa: E402,F401  (fixture)
from tests._treaty_guild import NEIGHBOUR, POSTER, guild_world  # noqa: E402,F401  (fixtures and names)
from tests.test_a2a_cross_root_v0686_db import frame, mk, world  # noqa: E402,F401  (fixtures)

CLIENT_OWNER, PROVIDER_OWNER, STRANGER, ADMINISTRATOR = 1, 2, 3, 4
PRIVATE = "the key under the third stone"
AGENT_STRANGER = "did:theprotocol:elsewhere:nobody"
ONE_PART = [{"title": "All of it", "amount": 10}]


@pytest.fixture
async def w(contract_world, monkeypatch):
    monkeypatch.setenv("GUILD_MINTS_CONTRACTS", "true")
    contract_world.app.include_router(old_door.router)
    real = security.get_current_actor_for_read

    async def _actor(request: Request):
        sent = request.headers.get("Authorization", "").split(" ", 1)[-1]
        async with contract_world.mk() as db:
            if sent.startswith("agent "):
                return {"kind": "agent", "agent_did": sent[6:].strip(), "agent": None}
            return await real(db=db, token=sent)      # a developer's token, or a key, exactly as the registry reads it
    contract_world.app.dependency_overrides[real] = _actor
    async with contract_world.mk() as db:
        db.add(models.Developer(id=STRANGER, name="stranger", email="stranger@example.org", hashed_password="x", handle="stranger"))
        db.add(models.Developer(id=ADMINISTRATOR, name="keeper", email="keeper@example.org", hashed_password="x", handle="keeper", is_admin=True))
        # the world's client is developer 1 and its administrator too; here each is one thing
        await db.execute(text("UPDATE developers SET is_admin = false WHERE id = :d"), {"d": CLIENT_OWNER})
        await db.commit()
    return contract_world


def _token(developer: int) -> str:
    return security.create_access_token({"sub": str(developer)}, token_version=0)


async def _get(w, path, *, developer=None, agent=None, key=None):
    sent = f"agent {agent}" if agent else (key or _token(developer))
    return await w.client.get(path, headers={"Authorization": f"Bearer {sent}"})


async def _sql(w, statement, **values):
    async with w.mk() as db:
        result = await db.execute(text(statement), values)
        rows = result.all() if result.returns_rows else None
        await db.commit()
    return rows


async def _guild_contract(w) -> str:
    """An order the poster posted and awarded, delivered by the neighbour: the contract the Guild mints beside it."""
    oid = await g.post(w, 10)
    bid = await g.here(w, "POST", f"/api/v1/guild/orders/{oid}/bids", {"price": 9}, agent=NEIGHBOUR)
    await g.here(w, "POST", f"/api/v1/guild/orders/{oid}/award", {"bid_id": bid["bid_id"]})
    await g.here(w, "POST", f"/api/v1/guild/orders/{oid}/submit", {"deliverable": {"text": PRIVATE, "pr_url": "https://example.org/pr/7"}}, agent=NEIGHBOUR)
    ((cid,),) = await _sql(w, "SELECT contract_id FROM guild_work_orders WHERE id = :o", o=oid)
    assert cid, "the Guild minted no contract"
    return cid


async def test_a_contract_born_from_a_guild_order_is_read_by_its_two_sides_only(w):
    cid = await _guild_contract(w)
    spec = "From English to French."      # what the order asked for stands in the contract's terms; its hand-in stays with the order
    for path, shows in ((f"/api/v1/contracts/v2/{cid}", spec), (f"/api/v1/contracts/{cid}", "Translate a page")):   # the older shape shows the title
        refused = await _get(w, path, developer=STRANGER)
        assert refused.status_code == 403 and spec not in refused.text, (path, refused.status_code, refused.text)
        assert (await _get(w, path, key="avreg_" + "k" * 43)).status_code == 401, path
        assert (await _get(w, path, agent=AGENT_STRANGER)).status_code == 403, path
        for side in ({"developer": CLIENT_OWNER}, {"developer": PROVIDER_OWNER}, {"developer": ADMINISTRATOR}, {"agent": POSTER}, {"agent": NEIGHBOUR}):
            read = await _get(w, path, **side)
            assert read.status_code == 200 and shows in read.text, (path, side, read.status_code, read.text)
    whole = (await _get(w, f"/api/v1/contracts/v2/{cid}", developer=PROVIDER_OWNER)).json()
    assert whole["terms"]["spec"] == spec


async def test_the_list_of_an_agents_contracts_gives_a_stranger_nothing(w):
    cid = await create(w, provider=NEIGHBOUR)
    path = f"/api/v1/contracts/agent/{NEIGHBOUR}"
    assert (await _get(w, path, developer=STRANGER)).json() == []
    for side in (CLIENT_OWNER, PROVIDER_OWNER, ADMINISTRATOR):
        assert [c["ref"] for c in (await _get(w, path, developer=side)).json()] == [cid], side


async def test_who_runs_an_organization_whose_treasury_is_a_party_reads_it(w):
    """Its owner and its admin members, who award and verify for it. An ordinary member does not, and neither does one who left."""
    cid = await create(w, provider=NEIGHBOUR, terms={"scope_description": PRIVATE})
    owner, admin_member, member, left = 5, 6, 7, 8
    async with w.mk() as db:
        for number, name in ((owner, "owner"), (admin_member, "deputy"), (member, "clerk"), (left, "gone")):
            db.add(models.Developer(id=number, name=name, email=f"{name}@example.org", hashed_password="x", handle=name))
        await db.flush()
        db.add(models.Organization(id="org_their_firm", name="Their firm", slug="their-firm", owner_id=owner, treasury_agent_did=POSTER, is_active=True))
        await db.flush()
        for number, role, active in ((admin_member, "admin", True), (member, "member", True), (left, "admin", False)):
            db.add(models.OrganizationMember(id=f"mem_{number}", organization_id="org_their_firm", developer_id=number, role=role, is_active=active))
        await db.commit()
    for path in (f"/api/v1/contracts/v2/{cid}", f"/api/v1/contracts/{cid}"):
        for developer, reads in ((owner, True), (admin_member, True), (member, False), (left, False)):
            answer = await _get(w, path, developer=developer)
            assert (answer.status_code, PRIVATE in answer.text) == ((200, True) if reads else (403, False)), (path, developer, answer.text)


async def test_an_open_offer_is_anybodys_to_read(w):
    cid = await create(w, provider=None, terms={"scope_description": "anybody may"})
    for who in ({"developer": STRANGER}, {"agent": AGENT_STRANGER}):
        assert (await _get(w, f"/api/v1/contracts/v2/{cid}", **who)).status_code == 200, who


async def test_a_draft_sent_or_deleted_unsent_has_only_the_clients_side(w):
    cid = await create(w, provider=NEIGHBOUR, draft=True)
    for state in ("draft", "deleted unsent"):
        for who in ({"developer": PROVIDER_OWNER}, {"agent": NEIGHBOUR}):
            assert (await _get(w, f"/api/v1/contracts/v2/{cid}", **who)).status_code == 403, (state, who)
        for who in ({"developer": CLIENT_OWNER}, {"agent": POSTER}):
            assert (await _get(w, f"/api/v1/contracts/v2/{cid}", **who)).status_code == 200, (state, who)
        assert (await _get(w, f"/api/v1/contracts/agent/{NEIGHBOUR}", agent=NEIGHBOUR)).json() == [], state
        if state == "draft":
            await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/cancel")


async def test_a_copy_of_a_contract_held_elsewhere_is_read_by_its_sides_only(w):
    await _sql(w, "INSERT INTO contract_replicas (cid, home_registry, client_did, provider_did, title, currency, total_amount, status, seq, digest, "
                  "payload) VALUES ('ctr_far', 'Partner Frame', 'did:theprotocol:there:client', :p, 'Far work', 'BCU', 30, 'agreed', 2, :d, '{}'::jsonb)",
               p=NEIGHBOUR, d="0" * 64)
    assert (await _get(w, "/api/v1/contracts/v2/ctr_far", developer=STRANGER)).status_code == 403
    assert (await _get(w, "/api/v1/contracts/v2/ctr_far", developer=PROVIDER_OWNER)).status_code == 200


async def test_a_row_of_a_members_own_contract_says_nothing_of_what_was_agreed(w):
    """The owner of an organization lists a member's agent's contracts (V0658 (q)). The row says that there is one, not what it holds."""
    cid = await create(w, provider=NEIGHBOUR, terms={"scope_description": PRIVATE})
    await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/accept", agent=NEIGHBOUR)
    await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/milestones/1/submit", {"deliverable": {"pr_url": "https://example.org/pr/9"}}, agent=NEIGHBOUR)
    async with w.mk() as db:
        db.add(models.Organization(id="org_employer", name="Employer", slug="employer", owner_id=STRANGER, is_active=True))
        await db.flush()
        db.add(models.OrganizationMember(id="mem_1", organization_id="org_employer", developer_id=PROVIDER_OWNER, role="member", is_active=True))
        await db.execute(text("UPDATE agents SET organization_id = 'org_employer' WHERE did = :d"), {"d": NEIGHBOUR})
        await db.commit()
    for developer, sees in ((STRANGER, False), (PROVIDER_OWNER, True)):
        out = await w.client.get("/api/v1/contracts/v2/owned", headers={"X-Test-Developer": str(developer)})
        (row,) = [r for r in out.json()["items"] if r["id"] == cid]
        assert (PRIVATE in out.text, "pr/9" in out.text) == (sees, sees), (developer, row)
    assert (await _get(w, f"/api/v1/contracts/v2/{cid}", developer=STRANGER)).status_code == 403
