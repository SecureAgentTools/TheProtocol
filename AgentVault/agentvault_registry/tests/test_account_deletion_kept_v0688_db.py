"""V0688 88-LN: what deleting an account does with the organizations the person owns and with the accounts the registry keeps for itself.

On a REAL Postgres, through the route and the worker:
  - a person who owns an open organization is told which ones (name and slug) and what to do (hand it over or close it) and nothing is recorded;
    once it is handed over or closed the request is taken;
  - an organization's treasury and a listing's account are never part of the person's agents, whoever made them: the anonymization neither drains
    them, nor revokes them, nor redacts their card, and neither a dispute nor a funds hold of theirs holds the deletion up. The person's own agents
    are treated as before;
  - the worker leaves a deletion pending while the person owns an open organization (one handed to them during the cooling-off) and goes on when
    it is handed over or closed.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import contextlib
import os
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import Depends, FastAPI  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models, security  # noqa: E402
from agentvault_registry.background_tasks import account_deletion_worker as worker  # noqa: E402
from agentvault_registry.database import get_db  # noqa: E402
from agentvault_registry.routers import account_deletion as ad  # noqa: E402
from agentvault_registry.services import funds_hold  # noqa: E402

PHRASE = ad.CONFIRMATION_PHRASE


def did(n):
    return f"did:theprotocol:ours.test:00000000-0000-4000-8000-{n:012d}"


class Kept:
    """What the anonymization asked of the ledger and of the funds hold."""

    def __init__(self):
        self.drained, self.hold_asked = [], []


@pytest.fixture
async def w(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    kept = Kept()

    async def drain(agent_did, amount, deletion_id, word=None):
        kept.drained.append(agent_did)
        return True

    async def hold_wait(db, dids, site="account_deletion"):
        kept.hold_asked.append(list(dids))
        return None

    async def no_mail(**kw):
        return None

    monkeypatch.setattr(ad, "_teg_drain_to_treasury", drain)
    monkeypatch.setattr(funds_hold, "deletion_wait", hold_wait)
    monkeypatch.setattr(ad, "send_themed_email", no_mail)
    monkeypatch.setattr(security, "verify_password", lambda plain, hashed: True)

    @contextlib.asynccontextmanager
    async def context():
        async with mk() as s:
            yield s
    monkeypatch.setattr(worker, "get_db_context", context)

    async def enqueue(db, dev_id, kind, why):
        return None
    import agentvault_registry.services.repo_accounts as repo_accounts
    monkeypatch.setattr(repo_accounts, "enqueue_in", enqueue)

    async with mk() as s:
        me = models.Developer(name="me", email="me@example.org", hashed_password="x", is_verified=True)
        other = models.Developer(name="other", email="other@example.org", hashed_password="x", is_verified=True)
        s.add_all([me, other])
        await s.commit()
        me_id, other_id = me.id, other.id

    app = FastAPI()
    app.include_router(ad.router)

    async def get_session():
        async with mk() as s:
            yield s

    async def current(db=Depends(get_db)):      # the same session as the route's own: its change is the one that is committed
        return await db.get(models.Developer, me_id)
    app.dependency_overrides[security.get_current_developer] = current
    app.dependency_overrides[get_db] = get_session
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

    class W:
        pass
    o = W()
    o.mk, o.kept, o.me, o.other, o.client, o.mp = mk, kept, me_id, other_id, client, monkeypatch
    yield o
    await client.aclose()
    await engine.dispose()


async def org(w, owner, name, slug, active=True):
    async with w.mk() as s:
        o = models.Organization(id=str(uuid.uuid4()), name=name, slug=slug, owner_id=owner, is_active=active)
        s.add(o)
        await s.commit()
        return o.id


async def agent(w, n, creator, liquid="0", **kw):
    name = kw.pop("did", None) or did(n)
    async with w.mk() as s:
        s.add(models.Agent(did=name, client_id=f"c{n}", hashed_client_secret="hash", creator_developer_id=creator,
                           liquid_balance=Decimal(liquid), status="active", **kw))
        await s.commit()
    return name


async def ask(w):
    return await w.client.post("/api/v1/account/request-deletion", json={"confirmation": PHRASE, "password": "x"})


async def status_of(w, dev_id):
    async with w.mk() as s:
        return (await s.get(models.Developer, dev_id)).deletion_status


async def test_an_owner_of_an_open_organization_is_told_which_and_nothing_is_recorded(w):
    await org(w, w.me, "Meridian Ledger Works", "meridian")
    await org(w, w.me, "Old Trading Co", "old-trading", active=False)
    await org(w, w.other, "Not Mine", "not-mine")
    r = await ask(w)
    assert r.status_code == 409, r.text
    said = r.json()["detail"]
    assert "Meridian Ledger Works (meridian)" in said and "Old Trading" not in said and "Not Mine" not in said
    assert "Hand it over" in said and "close it" in said and "never part of your agents" in said
    assert await status_of(w, w.me) is None


async def test_several_organizations_are_counted_and_the_first_ten_named(w):
    for i in range(12):
        await org(w, w.me, f"Org {i:02d}", f"org-{i:02d}")
    said = (await ask(w)).json()["detail"]
    assert said.startswith("You own 12 organizations: Org 00 (org-00)") and "Org 09 (org-09)" in said and "Org 10" not in said and "and 2 more" in said


async def test_the_request_is_taken_once_every_organization_is_handed_over_or_closed(w):
    a, b = await org(w, w.me, "First", "first"), await org(w, w.me, "Second", "second")
    assert (await ask(w)).status_code == 409
    async with w.mk() as s:
        (await s.get(models.Organization, a)).owner_id = w.other
        (await s.get(models.Organization, b)).is_active = False
        await s.commit()
    r = await ask(w)
    assert r.status_code == 202, r.text
    assert await status_of(w, w.me) == "pending_deletion"


async def test_a_person_without_an_organization_is_taken_as_before(w):
    assert (await ask(w)).status_code == 202 and await status_of(w, w.me) == "pending_deletion"


async def anonymize(w):
    async with w.mk() as s:
        dev = await s.get(models.Developer, w.me)
        report = await ad.anonymize_developer(s, dev)
        await s.commit()
        return report


async def test_an_organizations_accounts_are_not_the_persons_agents(w):
    """The person made the treasury of an organization that has another owner now, and the account of one of its listings and the gateway."""
    theirs = await agent(w, 1, w.me, "10")
    treasury = await agent(w, 2, w.me, "500", did="did:theprotocol:orgtreasury-meridian")
    listing = await agent(w, 3, w.me, "700", did="did:theprotocol:org-mrd-treasury")
    gateway = await agent(w, 4, w.me, "900", did="did:theprotocol:agora-gateway-ecu")
    async with w.mk() as s:
        for d in (theirs, treasury, listing, gateway):
            s.add(models.AgentCard(id=uuid.uuid4(), developer_id=w.me, name=f"card of {d}", agent_did=d, is_active=True,
                                   card_data={"did": d, "name": "x", "capabilities": []}))
        await s.commit()
    report = await anonymize(w)
    assert w.kept.drained == [theirs], "only the person's own agent is drained"
    assert (report["agents_revoked"], report["kept_accounts_left"], report["cards_redacted"], report["cards_kept_accounts_left"]) == (1, 3, 1, 3)
    async with w.mk() as s:
        rows = {a.did: a for a in (await s.execute(select(models.Agent))).scalars().all()}
        assert rows[theirs].status == "revoked" and rows[theirs].hashed_client_secret == ad.ANONYMIZED_PASSWORD_SENTINEL
        for d in (treasury, listing, gateway):
            assert rows[d].status == "active" and rows[d].hashed_client_secret == "hash", d
        cards = {c.agent_did: c for c in (await s.execute(select(models.AgentCard))).scalars().all()}
        assert cards[theirs].is_active is False and all(cards[d].is_active is True and cards[d].name == f"card of {d}" for d in (treasury, listing, gateway))


async def test_a_dispute_or_a_hold_of_an_organizations_account_does_not_hold_the_deletion_up(w):
    theirs = await agent(w, 1, w.me)
    treasury = await agent(w, 2, w.me, did="did:theprotocol:orgtreasury-meridian")
    async with w.mk() as s:
        s.add(models.Dispute(status="OPEN", complainant_did=treasury, defendant_did=did(99)))
        await s.commit()
        assert await ad._has_active_dispute(s, w.me) is False
        await ad._deletion_waits_for_holds(s, w.me, "test")
    assert w.kept.hold_asked == [[theirs]], "the hold is asked of the person's own agents only"
    async with w.mk() as s:                                                            # the control: a dispute of their own agent holds it up
        s.add(models.Dispute(status="VOTING", complainant_did=did(98), defendant_did=theirs))
        await s.commit()
        assert await ad._has_active_dispute(s, w.me) is True
    r = await ask(w)
    assert r.status_code == 409 and "active dispute" in r.json()["detail"]


async def pending(w, days):
    async with w.mk() as s:
        dev = await s.get(models.Developer, w.me)
        dev.deletion_status, dev.deletion_requested_at = "pending_deletion", datetime.now(timezone.utc) - timedelta(days=days)
        await s.commit()


async def test_the_worker_leaves_a_deletion_pending_while_the_person_owns_an_organization(w):
    await pending(w, 20)
    mine = await org(w, w.me, "Handed To Me", "handed")
    await agent(w, 1, w.me)
    first = await worker.AccountDeletionWorker()._scan_and_anonymize()
    assert first["anonymized"] == 0 and await status_of(w, w.me) == "pending_deletion" and w.kept.drained == []
    async with w.mk() as s:
        (await s.get(models.Organization, mine)).owner_id = w.other
        await s.commit()
    second = await worker.AccountDeletionWorker()._scan_and_anonymize()
    assert second["anonymized"] == 1 and await status_of(w, w.me) == "anonymized"
