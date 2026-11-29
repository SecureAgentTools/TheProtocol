"""V0673 73-F3 (order gwo_f1ebab6f677a20e72baa96a7; found by 73-R3's gate G7 on V0672, work room seq 956-960): an audit grant knows its remote
auditor's home by the home's VERIFIED identity, never by a peer row's display name. TWO registries in one test on REAL Postgres (V0671 71-A3's
harness, tests/test_audit_remote_read_v0671_db.py): EU holds the grant, ASIA is the auditor's home. The real routes run on both sides; only the
wire is replaced by a call into the other registry's own route function.

Measured on V0672: the grant stored the audited registry's peer-row NAME for the home ('sandbox-r', the standup's stack name) while the home
presents itself by its card's registry name ('Sandbox Regulator'), so every remote read answered 404 (or 403 home_mismatch where no row carried
the card's name). Names are labels and drift; no peer row is renamed to fix it.

Pinned (the order's list): a home whose peer row is named unlike its card reads; the same when the grant names an older row of the home's trust
domain while the frame row is named as the card; a different home with the same display name is refused; an old grant (no trust domain stored)
is matched once by name, then completed with the trust domain. Beside them: an operator sharing the home's trust domain reads nothing on a
grant for the frame (one trust domain can hold a frame and its operators, and a developer id is only unique per registry); a completed grant
then refuses another trust domain; a `discovered` operator of the home's trust domain (another frame's operator, as Alpha holds sbxbetaop)
reads nothing on a grant for the frame, nor the frame on a grant for that operator, and a grant whose row is gone reads nothing: the trust
domain stands in for the name only between two FRAME rows (session-lead's review, work room seq 983).

RED before: the card's claimed home had to BE a peer row's name (bind_presenter) and that name had to equal the grant's stored row name.
Skipped unless CODE_PASSPORT_TEST_DB (EU) and CODE_PASSPORT_HOME_TEST_DB (the home) name throwaway databases it may WIPE.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import uuid

import pytest

EU_DB = os.environ.get("CODE_PASSPORT_TEST_DB")
HOME_DB = os.environ.get("CODE_PASSPORT_HOME_TEST_DB")
if not (EU_DB and HOME_DB):
    pytest.skip("needs two REAL Postgres databases it may wipe: set CODE_PASSPORT_TEST_DB and CODE_PASSPORT_HOME_TEST_DB. Skipped, "
                "never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

HOME_TD, OTHER_TD, EU_TD = "asia.audit.test", "elsewhere.audit.test", "eu.audit.test"
HOME_PEER, OTHER_PEER = f"spiffe://{HOME_TD}/service/registry", f"spiffe://{OTHER_TD}/service/registry"
CARD_NAME = "ASIA"                       # what the home's card calls it (REGISTRY_FEDERATION_NAME at home)


async def _fresh(url):
    from agentvault_registry.models import Base
    engine = create_async_engine(url)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    return engine


def _read(resp):
    if isinstance(resp, dict):
        return 200, resp
    return resp.status_code, json.loads(resp.body or b"{}")


@pytest.fixture
async def world(monkeypatch):
    """EU holds peer rows for the home under names of the test's choosing (`rows`, added by the test), never the card's name by default."""
    from types import SimpleNamespace
    from agentvault_registry.models import Agent, Developer, PeerRegistry
    from agentvault_registry.routers import audit_grants as R
    from agentvault_registry.routers import registry_card as RC
    from agentvault_registry.services import audit_grants as ag
    from agentvault_registry.services import audit_passport as ap
    from agentvault_registry.services import exchange_passport as xp

    monkeypatch.setenv("AUDIT_GRANTS_MODE", "on")
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "enforce")
    monkeypatch.setattr(ag, "_notice", lambda *a, **k: None)
    engines = {"EU": await _fresh(EU_DB), "ASIA": await _fresh(HOME_DB)}
    makers = {k: async_sessionmaker(e, expire_on_commit=False) for k, e in engines.items()}
    names = []

    @contextlib.asynccontextmanager
    async def on(name):
        names.append(os.environ.get("REGISTRY_FEDERATION_NAME"))
        os.environ["REGISTRY_FEDERATION_NAME"] = name
        try:
            async with makers[name]() as s:
                yield s
        finally:
            prev = names.pop()
            if prev is None:
                os.environ.pop("REGISTRY_FEDERATION_NAME", None)
            else:
                os.environ["REGISTRY_FEDERATION_NAME"] = prev

    peer = {"spiffe": HOME_PEER}
    asked = []

    async def send(db, registry, body):                                  # ASIA -> EU, as the federation lane carries it
        async with on("EU") as eu:
            return _read(await R.federation_audit_read(json.loads(json.dumps(body)), peer["spiffe"], eu))

    async def fetch_home_jwks(db, home, *, force=False):                 # EU -> the home its row names: here every row's keys are ASIA's
        asked.append(home)
        async with on("ASIA") as h:
            return json.loads((await RC.get_well_known_registry_jwks(db=h)).body)["keys"]

    monkeypatch.setattr(ap, "send", send)
    monkeypatch.setattr(xp, "fetch_home_jwks", fetch_home_jwks)
    monkeypatch.setattr(xp, "_JWKS_CACHE", {})

    async with on("EU") as eu:
        owner = Developer(name="eu-owner", email="owner@eu.test", hashed_password="x", is_verified=True)
        eu.add(owner)
        await eu.flush()
        eu.add(Agent(did=f"did:theprotocol:eu:{uuid.uuid4().hex}", client_id=f"c-{uuid.uuid4().hex[:12]}", hashed_client_secret="x",
                     creator_developer_id=owner.id, status="active"))
        await eu.commit()
        owner_id = owner.id
    async with on("ASIA") as h:
        ada = Developer(name="ada-account", display_name="Ada", email="ada@asia.test", hashed_password="x", is_verified=True)
        h.add(ada)
        await h.flush()
        agent = Agent(did=f"did:theprotocol:asia:{uuid.uuid4().hex}", client_id=f"c-{uuid.uuid4().hex[:12]}", hashed_client_secret="x",
                      creator_developer_id=ada.id, status="active")
        h.add(agent)
        h.add(PeerRegistry(name="EU", base_url="https://eu.audit.test", admin_contact_email="ops@eu.test", status="ACTIVE",
                           discovery_auth_info={}, peer_type="frame", trust_domain=EU_TD, licence_state="licensed", owner_developer_id=ada.id))
        await h.commit()
        ada_id = ada.id

    async def row(name, *, td=HOME_TD, peer_type="frame"):
        """A peer row EU holds (named as the test needs: the home's rows are named unlike its card unless the test says otherwise)."""
        async with on("EU") as eu:
            eu.add(PeerRegistry(name=name, base_url=f"https://{name.lower().replace(' ', '-')}.audit.test", admin_contact_email="ops@x.test",
                                status="ACTIVE", discovery_auth_info={}, peer_type=peer_type, trust_domain=td, licence_state="licensed",
                                owner_developer_id=owner_id))
            await eu.commit()

    async def issue(registry):
        """The EU owner gives Ada (at the home) read access to their account, naming the home by EU's row name (A1's issue route)."""
        async with on("EU") as eu:
            body = R.IssueIn(scope_kind="developer", grantee_remote_registry=registry, grantee_remote_identity=str(ada_id),
                             purpose="the external review", expires_in_days=7)
            status, out = _read(await R.issue(body, SimpleNamespace(id=owner_id), eu))
            assert status == 201, out
            return out["id"]

    async def relay(grant_id):
        """Ada, at home, asks to read through ASIA (the home's own relay route): the card names the home as its card does, 'ASIA'."""
        async with on("ASIA") as h:
            dev = await h.get(Developer, ada_id)
            return _read(await R.remote_read(R.RemoteReadIn(registry="EU", grant_id=grant_id, read="account"), dev, h))

    async def card(grant_id, home):
        """A card ASIA's key signs for Ada, naming `home` as its home (what an operator sharing the trust domain would present)."""
        from agentvault_registry.routers.dev_card import sign_devcard_payload
        async with on("ASIA") as h:
            dev, ag_ = await h.get(Developer, ada_id), (await h.execute(select(Agent).where(Agent.did == agent.did))).scalar_one()
            env = await sign_devcard_payload(h, ap.card_payload(dev, ag_, home, grant_id, "account", dt.datetime.now(dt.timezone.utc)))
            await h.commit()
            return json.loads(json.dumps(env))

    async def at_eu(env, presenter=HOME_PEER):
        async with on("EU") as eu:
            return _read(await R.federation_audit_read({"dev_card": env}, presenter, eu))

    async def grant_row(gid):
        from agentvault_registry.models import AuditGrant
        async with on("EU") as eu:
            return await eu.get(AuditGrant, gid)

    async def reads(gid):
        from agentvault_registry.models import AuditGrantRead
        async with on("EU") as eu:
            return (await eu.execute(select(AuditGrantRead).where(AuditGrantRead.grant_id == gid))).scalars().all()

    yield SimpleNamespace(on=on, row=row, issue=issue, relay=relay, card=card, at_eu=at_eu, grant_row=grant_row, reads=reads, asked=asked,
                          ada_id=ada_id)
    for e in engines.values():
        await e.dispose()


@pytest.mark.asyncio
async def test_a_home_whose_peer_row_is_named_unlike_its_card_reads(world):
    await world.row("sandbox-asia")                                      # the standup's stack name; the card says 'ASIA'
    gid = await world.issue("sandbox-asia")
    status, out = await world.relay(gid)
    assert status == 200, out
    assert [r.reader_remote for r in await world.reads(gid)] == [f"{world.ada_id}@sandbox-asia"]
    assert world.asked == ["sandbox-asia"]                               # the card verified against the keys of the row EU holds for that home


@pytest.mark.asyncio
async def test_a_grant_naming_an_older_row_of_the_homes_trust_domain_reads_while_the_frame_row_carries_the_card_name(world):
    """G7's measured case: the grant names one frame row of the home ('sandbox-asia'), another frame row is named as the card ('ASIA')."""
    await world.row("sandbox-asia")
    gid = await world.issue("sandbox-asia")
    await world.row(CARD_NAME)
    status, out = await world.relay(gid)
    assert status == 200, out
    assert len(await world.reads(gid)) == 1


@pytest.mark.asyncio
async def test_a_different_home_with_the_same_display_name_is_refused(world):
    """Control: another registry presents a card that calls its home 'ASIA' (and verifies with the keys EU holds for it): another trust domain."""
    await world.row("sandbox-asia")
    await world.row("elsewhere", td=OTHER_TD)
    gid = await world.issue("sandbox-asia")
    status, out = await world.at_eu(await world.card(gid, CARD_NAME), presenter=OTHER_PEER)
    assert status in (403, 404) and await world.reads(gid) == [], out


@pytest.mark.asyncio
async def test_an_operator_sharing_the_homes_trust_domain_reads_nothing_on_a_grant_for_the_frame(world):
    """Control: one trust domain holds the frame and its operator; a developer id is unique only per registry, so the operator's id 'Ada' is not
    the frame's. The operator presents its own card (verified with its own row's keys); the grant names the frame."""
    await world.row("sandbox-asia")
    await world.row("asiaop", peer_type="cloud_operator")
    gid = await world.issue("sandbox-asia")
    status, out = await world.at_eu(await world.card(gid, "asiaop"))
    assert (status, out.get("code")) == (404, "not_found"), out
    assert await world.reads(gid) == [] and world.asked == ["asiaop"]


@pytest.mark.asyncio
async def test_an_old_grant_is_matched_once_by_name_then_completed_with_the_trust_domain(world):
    await world.row("sandbox-asia")
    gid = await world.issue("sandbox-asia")
    async with world.on("EU") as eu:
        await eu.execute(text("UPDATE audit_grants SET grantee_remote_trust_domain = NULL WHERE id = :g"), {"g": gid})
        await eu.commit()
    status, out = await world.relay(gid)
    assert status == 200, out
    assert (await world.grant_row(gid)).grantee_remote_trust_domain == HOME_TD
    # completed: from now on the trust domain decides, so another trust domain is refused even under the same row name
    async with world.on("EU") as eu:
        await eu.execute(text("UPDATE peer_registries SET trust_domain = :t WHERE name = 'sandbox-asia'"), {"t": OTHER_TD})
        await eu.commit()
    status, out = await world.at_eu(await world.card(gid, CARD_NAME), presenter=OTHER_PEER)
    assert (status, out.get("code")) == (404, "not_found"), out
    assert len(await world.reads(gid)) == 1


@pytest.mark.asyncio
async def test_an_old_grant_whose_name_names_another_row_reads_nothing(world):
    await world.row("sandbox-asia")
    await world.row("someone-else", td=OTHER_TD)
    gid = await world.issue("someone-else")
    async with world.on("EU") as eu:
        await eu.execute(text("UPDATE audit_grants SET grantee_remote_trust_domain = NULL WHERE id = :g"), {"g": gid})
        await eu.commit()
    status, out = await world.relay(gid)
    assert (status, out.get("code")) == (404, "not_found"), out
    assert (await world.grant_row(gid)).grantee_remote_trust_domain is None


@pytest.mark.asyncio
async def test_a_discovered_operator_of_the_homes_trust_domain_reads_nothing_on_a_grant_for_the_frame(world):
    """Another frame's operator is a `discovered` row here (Alpha holds sbxbetaop so): same trust domain, its own developer with the same id,
    its own card verified with its own row's keys. Only a frame row stands in for a frame row."""
    await world.row("sandbox-asia")
    await world.row("asiaop", peer_type="discovered")
    gid = await world.issue("sandbox-asia")
    status, out = await world.at_eu(await world.card(gid, "asiaop"))
    assert (status, out.get("code")) == (404, "not_found"), out
    assert await world.reads(gid) == [] and world.asked == ["asiaop"]


@pytest.mark.asyncio
async def test_the_frame_reads_nothing_on_a_grant_for_a_discovered_operator_of_its_trust_domain(world):
    """The reverse: the grant names the operator's discovered row; the frame's own developer with the same id relays through the frame."""
    await world.row("sandbox-asia")
    await world.row("asiaop", peer_type="discovered")
    gid = await world.issue("asiaop")
    status, out = await world.relay(gid)                                 # the card names 'ASIA': bound to the frame row 'sandbox-asia'
    assert (status, out.get("code")) == (404, "not_found"), out
    assert await world.reads(gid) == []


@pytest.mark.asyncio
async def test_a_grant_whose_row_is_gone_reads_nothing(world):
    await world.row("sandbox-asia")
    gid = await world.issue("sandbox-asia")
    await world.row(CARD_NAME)                                           # the home's frame row as the card names it
    async with world.on("EU") as eu:
        await eu.execute(text("DELETE FROM peer_registries WHERE name = 'sandbox-asia'"))
        await eu.commit()
    status, out = await world.relay(gid)
    assert (status, out.get("code")) == (404, "not_found"), out
    assert await world.reads(gid) == []
