"""V0688 88-LN: an agent an administrator gives to another owner starts there as a new agent, on a REAL Postgres.

The transfer used to move the row and the card and nothing else: the old owner kept the agent's secret, the permits it held or had issued
(a spawned agent kept spending its parent's purse, the agent's own children kept spending its purse), the grants made to it and by it, and the
organization it was assigned to. Now the transfer ends all of that in its own transaction, shows nobody the new secret (the new owner resets it),
refuses an account the registry keeps itself, and tells both owners.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os
import types
import uuid
from datetime import datetime, timedelta, timezone

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models, schemas, security  # noqa: E402
from agentvault_registry.routers import admin_agents  # noqa: E402
from agentvault_registry.services import notification_catalog, owner_change  # noqa: E402
from tests import _audit_log_table as audit_log_table  # noqa: E402

AGENT = "did:theprotocol:ours.test:00000000-0000-4000-8000-0000000000a1"
OTHER = "did:theprotocol:ours.test:00000000-0000-4000-8000-0000000000b2"      # another agent of the old owner
CHILD = "did:theprotocol:ours.test:00000000-0000-4000-8000-0000000000c3"      # a child the agent spawned
TREASURY = "did:theprotocol:orgtreasury-meridian"
REASON = "the owner left the company and asked us"                           # what the administrator types


@pytest.fixture
async def w(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(models.Base.metadata.create_all)
        await audit_log_table.make(c)                                       # the audit log has a base of its own
    mk = async_sessionmaker(engine, expire_on_commit=False)
    told, emitted = [], []

    async def notify(type_key, developer_ids, **kw):
        told.append((type_key, list(developer_ids), kw))
        return 1

    async def emit(**kw):
        emitted.append(kw)
    import agentvault_registry.background_tasks.push_notify as pn
    monkeypatch.setattr(pn, "notify", notify)
    monkeypatch.setattr(admin_agents, "_emit_admin_action", emit)
    async with mk() as s:
        devs = {}
        for name in ("old", "new", "colleague", "admin"):
            d = models.Developer(name=name, email=f"{name}@example.org", hashed_password="x", is_verified=True)
            s.add(d)
            devs[name] = d
        await s.flush()
        old_secret = "the-old-secret"
        org = models.Organization(id=str(uuid.uuid4()), name="Meridian", slug="meridian", owner_id=devs["old"].id, is_active=True)
        s.add(org)
        for who in ("old", "colleague"):
            s.add(models.OrganizationMember(id=str(uuid.uuid4()), organization_id=org.id, developer_id=devs[who].id, role="member", is_active=True))
        await s.flush()
        for did, n in ((AGENT, 1), (OTHER, 2), (CHILD, 3)):
            s.add(models.Agent(did=did, client_id=f"c{n}", hashed_client_secret=security.hash_password(old_secret), creator_developer_id=devs["old"].id,
                               status="active", organization_id=org.id if did == AGENT else None))
        s.add(models.Agent(did=TREASURY, client_id="orgtreasury-meridian", hashed_client_secret=security.hash_password("x"), creator_developer_id=devs["old"].id,
                           status="active", organization_id=org.id))
        s.add(models.AgentCard(id=uuid.uuid4(), developer_id=devs["old"].id, name="Ledger helper", agent_did=AGENT, is_active=True,
                               card_data={"did": AGENT, "name": "Ledger helper", "capabilities": []}))
        await s.commit()
        seen = types.SimpleNamespace(s=s, mk=mk, devs=devs, org_id=org.id, old_secret=old_secret, told=told, emitted=emitted)
        yield seen
    await engine.dispose()


def body(to, reason=REASON):
    return schemas.AgentOwnershipTransferRequest(new_creator_developer_id=to.id, reason=reason)


async def transfer(w, to="new", did=AGENT):
    return await admin_agents.transfer_ownership(did, body(w.devs[to]), w.s, w.devs["admin"])


async def token(w, *, issuer, holder, parent=None, caveats=None, status="issued"):
    row = models.AgentCapabilityToken(token_hash=uuid.uuid4().hex, token_prefix="att_", issuer_agent_did=issuer, holder_agent_did=holder,
                                      parent_token_id=parent, depth=0 if parent is None else 1, caveats=caveats or {}, status=status,
                                      expires_at=datetime.now(timezone.utc) + timedelta(days=1))
    w.s.add(row)
    await w.s.flush()
    return row.id


async def grant(w, *, kind, ref, delegate):
    w.s.add(models.AgentDelegationGrant(principal_type=kind, principal_ref=ref, delegate_agent_did=delegate, permissions=["read.profile"]))
    await w.s.flush()


async def status_of_tokens(w):
    return {r[0]: r[1] for r in (await w.s.execute(text("SELECT id, status FROM agent_capability_tokens"))).all()}


async def revoked_grants(w):
    return {(r[0], r[1], r[2]) for r in (await w.s.execute(text(
        "SELECT principal_type, principal_ref, delegate_agent_did FROM agent_delegation_grants WHERE revoked_at IS NOT NULL"))).all()}


async def row(w, did=AGENT):
    return (await w.s.execute(text("SELECT creator_developer_id, hashed_client_secret, organization_id, team_id FROM agents WHERE did = :d"),
                              {"d": did})).one()


async def test_the_agent_starts_at_the_new_owner_with_a_secret_nobody_knows(w):
    before = (await row(w))[1]
    assert security.verify_password(w.old_secret, before)
    r = await transfer(w)
    now = await row(w)
    assert now[0] == w.devs["new"].id
    assert now[1] != before and not security.verify_password(w.old_secret, now[1])
    assert r.status == "transferred" and "nobody knows" in r.message and now[1] not in r.message
    card_owner = (await w.s.execute(text("SELECT developer_id FROM agent_cards WHERE agent_did = :d"), {"d": AGENT})).scalar_one()
    assert card_owner == w.devs["new"].id
    other = await row(w, OTHER)                                                   # nothing else of the old owner's was touched
    assert other[0] == w.devs["old"].id and security.verify_password(w.old_secret, other[1])


async def test_the_permits_the_agent_holds_or_issued_end_with_everything_below_them(w):
    held = await token(w, issuer=OTHER, holder=AGENT, caveats={"birth": True})              # a spawned agent's way to its parent's purse
    below_held = await token(w, issuer=AGENT, holder=CHILD, parent=held)
    issued = await token(w, issuer=AGENT, holder=CHILD, caveats={"birth": True})            # the agent's own child's way to its purse
    below_issued = await token(w, issuer=CHILD, holder=OTHER, parent=issued)
    unrelated = await token(w, issuer=OTHER, holder=CHILD)
    already = await token(w, issuer=AGENT, holder=OTHER, status="revoked")
    spent = await token(w, issuer=AGENT, holder=OTHER, status="exhausted")   # 89-LH: what was promised under it ends with it
    await w.s.commit()
    await transfer(w)
    states = await status_of_tokens(w)
    assert [states[i] for i in (held, below_held, issued, below_issued, spent)] == ["revoked"] * 5
    assert states[unrelated] == "issued" and states[already] == "revoked"
    assert (await w.s.execute(text("SELECT revoke_reason FROM agent_capability_tokens WHERE id = :i"), {"i": held})).scalar_one() == "agent changed owner"


async def test_the_grants_made_to_the_agent_and_by_it_end_and_no_other(w):
    await grant(w, kind="dev", ref=str(w.devs["old"].id), delegate=AGENT)
    await grant(w, kind="agent", ref=OTHER, delegate=AGENT)
    await grant(w, kind="agent", ref=AGENT, delegate=OTHER)
    await grant(w, kind="dev", ref=str(w.devs["old"].id), delegate=OTHER)
    await w.s.commit()
    await transfer(w)
    assert await revoked_grants(w) == {("dev", str(w.devs["old"].id), AGENT), ("agent", OTHER, AGENT), ("agent", AGENT, OTHER)}


async def test_the_organization_goes_with_the_old_owner_unless_the_new_one_belongs_to_it(w):
    await grant(w, kind="org", ref=f"org:{w.org_id}", delegate=AGENT)
    await grant(w, kind="org", ref="org:meridian", delegate=AGENT)
    await w.s.commit()
    await transfer(w, "new")                                                       # not a member
    assert (await row(w))[2] is None
    assert {g for g in await revoked_grants(w) if g[0] == "org"} == {("org", f"org:{w.org_id}", AGENT), ("org", "org:meridian", AGENT)}
    assert (await row(w, TREASURY))[2] == w.org_id                                 # the organization's own account stays where it is


async def test_an_agent_handed_to_a_colleague_stays_in_the_organization_and_keeps_its_grants(w):
    await grant(w, kind="org", ref=f"org:{w.org_id}", delegate=AGENT)
    await grant(w, kind="dev", ref=str(w.devs["old"].id), delegate=AGENT)
    await w.s.commit()
    await transfer(w, "colleague")
    assert (await row(w))[2] == w.org_id
    assert await revoked_grants(w) == {("dev", str(w.devs["old"].id), AGENT)}


@pytest.mark.parametrize("did", [TREASURY, "did:theprotocol:org-mrd-treasury", "did:theprotocol:agora-gateway-ecu"])
async def test_an_account_the_registry_keeps_is_given_to_nobody(w, did):
    if did != TREASURY:
        w.s.add(models.Agent(did=did, client_id=f"k-{did[-6:]}", hashed_client_secret=security.hash_password("x"), creator_developer_id=w.devs["old"].id, status="active"))
        await w.s.commit()
    with pytest.raises(HTTPException) as e:
        await transfer(w, did=did)
    assert e.value.status_code == 409 and "given to nobody" in e.value.detail
    assert (await row(w, did))[0] == w.devs["old"].id and w.told == [] and w.emitted == []


async def test_both_owners_are_told_and_no_typed_word_is_in_the_notice(w):
    await transfer(w)
    assert [(t, ids) for t, ids, _ in w.told] == [("agent.owner_changed", [w.devs["old"].id]), ("agent.owner_changed", [w.devs["new"].id])]
    old_says, new_says = (kw["title"] + " " + kw["message"] for _, _, kw in w.told)
    assert "Ledger helper" in old_says and "left your account" in old_says
    assert "Ledger helper" in new_says and "reset it" in new_says and "nobody knows" in new_says
    assert not any("left the company" in kw["message"] or REASON in kw["message"] for _, _, kw in w.told)
    assert w.emitted and w.emitted[0]["event_type"] == "AgentOwnershipTransferred"


async def test_a_notice_that_cannot_be_sent_does_not_undo_the_transfer(w, monkeypatch):
    import agentvault_registry.background_tasks.push_notify as pn

    async def broken(*a, **k):
        raise RuntimeError("push service down")
    monkeypatch.setattr(pn, "notify", broken)
    r = await transfer(w)
    assert r.status == "transferred" and (await row(w))[0] == w.devs["new"].id


async def test_the_audit_row_says_what_ended_beside_the_words(w):
    held = await token(w, issuer=OTHER, holder=AGENT)
    await grant(w, kind="dev", ref=str(w.devs["old"].id), delegate=AGENT)
    await w.s.commit()
    await transfer(w)
    import json
    details = json.loads((await w.s.execute(text("SELECT details FROM security_audit_logs WHERE action = 'admin.agent.owner_changed'"))).scalar_one())
    assert (details["secret_replaced"], details["permits_ended"], details["grants_ended"], details["left_organization"]) == (True, 1, 1, True)
    assert details["words"] == {"reason": REASON} and held


async def test_the_cut_that_holds_an_agents_own_key_ends_it_with_the_owner(w):
    """87-KS's key (services/agent_own_key) and the agent's credential epoch: the key this registry holds for the agent ends with its owner and
    every token the agent has goes with it (the epoch moves); another agent of the old owner keeps its key and its epoch. An agent that holds no
    key still has its tokens ended: the epoch moves for it too."""
    from sqlalchemy import select
    for agent in (await w.s.execute(select(models.Agent).where(models.Agent.did.in_((AGENT, OTHER, CHILD))))).scalars():
        agent.credential_epoch = 4
    for did, key in ((AGENT, "k-agent"), (OTHER, "k-other")):
        w.s.add(models.AgentOwnKey(agent_did=did, alg="Ed25519", key_id=key, public_key="p" * 43, held_at=datetime.now(timezone.utc)))
    await w.s.commit()
    await transfer(w)
    await transfer(w, to="colleague", did=CHILD)
    async with w.mk() as s:
        epochs = {r[0]: r[1] for r in (await s.execute(text("SELECT did, credential_epoch FROM agents WHERE did IN (:a, :o, :c)"),
                                                       {"a": AGENT, "o": OTHER, "c": CHILD})).all()}
        keys = {r[0]: (r[1] is not None, r[2]) for r in (await s.execute(text("SELECT agent_did, ended_at, ended_by FROM agent_own_keys"))).all()}
    assert keys == {AGENT: (True, "owner"), OTHER: (False, None)}, keys                    # the moved agent's key ended, the other agent's stands
    assert epochs[AGENT] > 4 and epochs[CHILD] > 4 and epochs[OTHER] == 4, epochs        # the moved agents' tokens ended, the other agent's stand


def test_the_notice_is_in_the_catalog_and_every_language_names_it():
    import json
    import pathlib
    entry = notification_catalog.get_type("agent.owner_changed")
    assert entry is not None and not entry.mandatory and entry.category == "agents"
    assert all(entry.default_enabled.get(c) for c in ("inapp", "email", "push_desktop", "push_mobile"))
    locales = pathlib.Path(models.__file__).parent / "static/new_registry_frontend/src/i18n/locales"
    names = sorted(p.stem for p in locales.glob("*.json"))
    assert {"en", "de", "es", "fr", "pt", "ru", "ja", "ko", "zh"} <= set(names), names
    for loc in names:
        label = json.loads((locales / f"{loc}.json").read_text(encoding="utf-8")).get("notifCatalog", {}).get("agent_owner_changed", {}).get("label")
        assert label, loc


async def test_the_service_alone_ends_what_links_the_agent_and_does_not_move_the_row(w):
    from sqlalchemy import select
    agent = (await w.s.execute(select(models.Agent).where(models.Agent.did == AGENT))).scalar_one()
    report = await owner_change.end_what_the_old_owner_holds(w.s, agent, new_developer_id=w.devs["new"].id)
    assert report["secret"] and report["organization"] and agent.creator_developer_id == w.devs["old"].id
