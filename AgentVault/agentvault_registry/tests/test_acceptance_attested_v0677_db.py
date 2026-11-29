"""V0677 77-A4 (order gwo_e3b6b2138052db9cade55706; DESIGN_2026-11-25_AGREED_TESTS.md, part A4): the attested kind on a REAL PostgreSQL.

The design's proof for A4 (for the kind one passing and one failing delivery, and a checker that is a party refused) and who may be one:
  - an agent without the attestor role is refused at the agreement; one an admin of this registry made an attestor, unrelated, is accepted;
  - a role its owner granted itself, an admin granted its own agent, that lapsed, whose granter is no admin, or held by a suspended agent,
    makes no checker;
  - a party, or an agent related to one, is refused: the poster itself, the poster's developer's agent, the worker, the worker's developer's;
  - an organization's treasury cannot name one of its own members, a member cannot name its organization's treasury, and the
    organization's owner's own agent is no checker of it (session-lead's ruling at A1, work room seq 1920), whether the organization pays,
    is a party's own (a member posts, a firm's member is paid directly) or was a party's at the award (the review of A4);
  - at the verdict, the attestor is independent of the firm paid: its owner's agent and the agent of the developer who made its treasury are
    refused, while the same attestor on work that pays no firm signs;
  - the attestor's signature verifies, another key's does not; a pass settles and a fail is refused at the step that pays;
  - an attestor signs only while it holds the role an admin granted: an admin's removal or a lapsed grant stops its verdicts on work it was
    already named on, and its own developer granting the role back restores nothing (the review of A4).
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE. Red before: the role, the organizations and the paid side unread.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import acceptance as acc  # noqa: E402
from agentvault_registry.services import quantum_receipts as qr  # noqa: E402

THEN = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)
ADMIN, FORMER_ADMIN = 9, 10
POSTER, WORKER, ATTESTOR, ATTESTOR_B = "did:a:poster", "did:a:worker", "did:a:attestor", "did:a:attestor-b"
NOROLE, SELFGRANT, EXPIRED, EXADMIN, SUSPENDED = "did:a:norole", "did:a:selfgrant", "did:a:expired", "did:a:exadmin", "did:a:suspended"
ADMIN_OWN, OWN_ATT, ATT_DEV_WORKER = "did:a:admin-own", "did:a:own-attestor", "did:a:attestors-colleague"
T_O, M_O, X_O = "did:a:treasury-o", "did:a:member-o", "did:a:owner-o"          # org-o: its treasury, a member, its owner's agent
T_F, W_F, X_F, Y_F = "did:a:treasury-f", "did:a:worker-f", "did:a:owner-f", "did:a:maker-f"   # firm-f: treasury, member, owner's, maker's
M2_F = "did:a:member2-f"                                                                       # firm-f: a second member, an attestor

# did -> (developer, organization, the developer who granted it the attestor role or None, the grant's expiry in hours or None, status)
AGENTS = {
    POSTER: (1, None, ADMIN, None, "active"), WORKER: (2, None, None, None, "active"),
    ATTESTOR: (3, None, ADMIN, None, "active"), ATTESTOR_B: (3, None, ADMIN, None, "active"), ATT_DEV_WORKER: (3, None, None, None, "active"),
    NOROLE: (4, None, None, None, "active"), SELFGRANT: (4, None, 4, None, "active"), EXPIRED: (4, None, ADMIN, -1, "active"),
    EXADMIN: (4, None, FORMER_ADMIN, None, "active"), SUSPENDED: (4, None, ADMIN, None, "suspended"),
    ADMIN_OWN: (ADMIN, None, ADMIN, None, "active"), OWN_ATT: (1, None, ADMIN, None, "active"),
    T_O: (7, None, ADMIN, None, "active"), M_O: (4, "org-o", ADMIN, None, "active"), X_O: (6, None, ADMIN, None, "active"),
    T_F: (11, None, None, None, "active"), W_F: (12, "firm-f", None, None, "active"), X_F: (8, None, ADMIN, None, "active"),
    Y_F: (11, None, ADMIN, None, "active"), M2_F: (13, "firm-f", ADMIN, None, "active"),
}


@pytest.fixture
async def w(monkeypatch):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    from agentvault_registry.services import code_changes as cc
    from agentvault_registry.services import quantum_acceptance as qa

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(qa, "settlement_gate", nothing)          # their own gates run before, untouched (A1's unit test pins that)
    monkeypatch.setattr(cc, "settlement_gate", nothing)
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    ed25519, _s, _i = qr._crypto()
    keys = {did: ed25519.Ed25519PrivateKey.generate() for did in AGENTS}
    async with mk() as s:
        for i in (1, 2, 3, 4, 6, 7, 8, ADMIN, FORMER_ADMIN, 11, 12, 13):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True,
                                   is_admin=(i == ADMIN)))
        await s.flush()
        for did, (dev, _org, _g, _e, st) in AGENTS.items():
            s.add(models.Agent(did=did, client_id=f"c-{did.split(':')[-1]}", hashed_client_secret="x", creator_developer_id=dev,
                               status=st, created_at=THEN, public_key_jwk=qr.public_jwk(keys[did])))
        await s.flush()
        s.add(models.Organization(id="org-o", name="org-o", slug="org-o", owner_id=6, treasury_agent_did=T_O, created_at=THEN, updated_at=THEN))
        s.add(models.Organization(id="firm-f", name="firm-f", slug="firm-f", owner_id=8, treasury_agent_did=T_F, created_at=THEN,
                                  updated_at=THEN))
        await s.flush()
        for did, (_dev, org, granter, hours, _st) in AGENTS.items():
            if org:
                await s.execute(text("UPDATE agents SET organization_id = :o WHERE did = :d"), {"o": org, "d": did})
            if granter is not None:
                exp = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=hours) if hours is not None else None
                s.add(models.AgentRoleGrant(agent_did=did, grant_type="role", value="attestor", granted_by_dev_id=granter, expires_at=exp))
        for oid, poster in [(f"gwo_p{i}", POSTER) for i in range(1, 10)] + [("gwo_o1", T_O), ("gwo_m1", M_O)]:
            s.add(models.GuildWorkOrder(id=oid, poster_did=poster, title=f"order {oid}", spec="deliver a translation", bounty=5,
                                        currency="ECU", status="open", created_at=THEN))
        await s.commit()
    yield SimpleNamespace(mk=mk, keys=keys, other=ed25519.Ed25519PrivateKey.generate())
    await engine.dispose()


async def _agree(w, oid, attestor, *, actor=POSTER):
    async with w.mk() as s:
        out = await acc.agree(s, rail="guild_work_order", ref=oid, seq=None, actor_did=actor,
                              doc={"kind": "attested", "checker": {"kind": "agent", "did": attestor}})
        await s.commit()
        return out


async def _deliver(w, oid, worker, deliverable, *, payee=None, payee_org=None, worker_org_at_award=None):
    async with w.mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET status='submitted', worker_did=:w, payee_did=:p, payee_org_id=:po, "
                             "worker_org_at_award=:wo, deliverable=CAST(:d AS JSONB), submitted_at=now() WHERE id=:o"),
                        {"w": worker, "p": payee or worker, "po": payee_org, "wo": worker_org_at_award, "d": json.dumps(deliverable),
                         "o": oid})
        await s.commit()


async def _verdict(w, oid, outcome, attestor, *, key=None):
    async with w.mk() as s:
        row = await acc.work_row(s, "guild_work_order", oid, None)
        agreed, _v = await acc.recorded(s, "guild_work_order", oid)
        v = {"type": acc.VERDICT_TYPE, "agreement_digest": agreed["agreement_digest"], "delivery_digest": acc.delivery_digest("guild_work_order", row),
             "outcome": outcome, "evidence_digest": "sha256:" + "e" * 64, "checker": {"kind": "agent", "did": attestor},
             "signed_at": "2026-11-25T20:00:00+00:00"}
        out = await acc.file_verdict(s, rail="guild_work_order", ref=oid, seq=None, verdict=acc.sign_verdict(v, key or w.keys[attestor]),
                                     actor_did=attestor)
        await s.commit()
        return out


async def _gate(w, oid):
    async with w.mk() as s:
        await acc.settlement_gate(s, "guild_work_order", oid)
        await s.commit()


async def _exec(w, sql, **params):
    async with w.mk() as s:
        await s.execute(text(sql), params)
        await s.commit()


async def _refused(coro):
    """(the refusal's code, its sentence)."""
    with pytest.raises((acc.AcceptanceRefusal, HTTPException)) as e:
        await coro
    if isinstance(e.value, acc.AcceptanceRefusal):
        return e.value.code, e.value.sentence
    return str(e.value.detail).split(":", 1)[0], str(e.value.detail)


async def _code(coro):
    return (await _refused(coro))[0]


async def test_an_agent_without_the_attestor_role_is_refused_and_one_an_admin_made_an_attestor_is_accepted(w):
    code, sentence = await _refused(_agree(w, "gwo_p1", NOROLE))
    assert code == "checker_not_attestor" and "/authz/roles" in sentence, sentence
    out = await _agree(w, "gwo_p1", ATTESTOR)
    assert out["agreement"]["checker"] == {"kind": "agent", "did": ATTESTOR}


async def test_a_role_no_admin_granted_another_agent_or_that_lapsed_or_whose_holder_is_suspended_makes_no_checker(w):
    for did in (SELFGRANT, ADMIN_OWN, EXPIRED, EXADMIN, SUSPENDED):
        assert await _code(_agree(w, "gwo_p2", did)) == "checker_not_attestor", did
    async with w.mk() as s:
        n = (await s.execute(text("SELECT count(*) FROM guild_order_events WHERE order_id = 'gwo_p2'"))).scalar()
    assert n == 0, "a refused agreement records nothing"


async def test_a_party_or_an_agent_related_to_one_is_refused(w):
    assert await _code(_agree(w, "gwo_p3", POSTER)) == "checker_related", "the poster itself"
    assert await _code(_agree(w, "gwo_p3", OWN_ATT)) == "checker_related", "an agent of the poster's developer"
    for oid, worker in (("gwo_p3", ATTESTOR), ("gwo_p4", ATT_DEV_WORKER)):        # named before the first bid, then it (its colleague) works
        await _agree(w, oid, ATTESTOR)
        await _deliver(w, oid, worker, {"translation": "v1"})
        assert await _code(_verdict(w, oid, "passed", ATTESTOR)) == "checker_related", worker


async def test_an_organizations_treasury_cannot_name_its_own_member_nor_a_member_its_treasury_nor_its_owners_agent(w):
    assert await _code(_agree(w, "gwo_o1", M_O, actor=T_O)) == "checker_related", "the treasury names one of its own members"
    assert await _code(_agree(w, "gwo_m1", T_O, actor=M_O)) == "checker_related", "a member names its organization's treasury"
    assert await _code(_agree(w, "gwo_o1", X_O, actor=T_O)) == "checker_related", "the organization's owner's own agent"
    out = await _agree(w, "gwo_o1", ATTESTOR, actor=T_O)
    assert out["agreement"]["checker"]["did"] == ATTESTOR, "an attestor from outside the organization"


async def test_at_its_verdict_the_attestor_is_independent_of_the_firm_paid(w):
    for oid, attestor in (("gwo_p5", X_F), ("gwo_p6", Y_F)):
        await _agree(w, oid, attestor)                                              # unrelated to the poster: it may be named
        await _deliver(w, oid, W_F, {"translation": "v1"}, payee=T_F, payee_org="firm-f")   # then a firm's member works it for the firm
        assert await _code(_verdict(w, oid, "passed", attestor)) == "checker_related", attestor
    await _agree(w, "gwo_p7", X_F)
    await _deliver(w, "gwo_p7", WORKER, {"translation": "v1"})
    assert (await _verdict(w, "gwo_p7", "passed", X_F))["outcome"] == "passed", "the control: the same attestor, work that pays no firm"


async def test_the_attestors_signature_verifies_another_keys_does_not_and_a_pass_settles_while_a_fail_is_refused(w):
    await _agree(w, "gwo_p8", ATTESTOR)
    await _deliver(w, "gwo_p8", WORKER, {"translation": "good"})
    assert await _code(_verdict(w, "gwo_p8", "passed", ATTESTOR, key=w.other)) == "bad_signature"
    assert await _code(_verdict(w, "gwo_p8", "passed", ATTESTOR, key=w.keys[X_F])) == "bad_signature", "another agent's registered key"
    assert (await _verdict(w, "gwo_p8", "passed", ATTESTOR))["outcome"] == "passed"
    await _gate(w, "gwo_p8")
    await _agree(w, "gwo_p9", ATTESTOR)
    await _deliver(w, "gwo_p9", WORKER, {"translation": "wrong"})
    await _verdict(w, "gwo_p9", "failed", ATTESTOR)
    assert (await _code(_gate(w, "gwo_p9"))) == "acceptance_verdict_failed"


async def _iron(w, call, did, dev, body):
    """One of IRONKEY's own role rails (routers/agent_authz_api.py) as developer `dev` uses it: the one-role grant (POST
    /agents/{did}/authz/roles), or the whole role set the access panel's save sends (PUT /agents/{did}/authz, through its own writer
    _apply_roles: the route's answer also reads spend-policy columns this test's schema, built from the models, does not carry)."""
    from agentvault_registry.routers import agent_authz_api as api
    async with w.mk() as s:
        me = await s.get(models.Developer, dev)
        if call == "add":
            return await api.add_agent_role(did, api.RoleAdd(**body), current=me, db=s)
        await api._load_owned_agent(s, did, me)
        await api._apply_roles(s, did, body["roles"], me.id)
        await s.commit()


async def test_an_attestor_signs_only_while_it_holds_the_role_an_admin_granted(w):
    """The review of A4: an admin who takes the role away, or whose time-boxed grant lapses, stops the attestor's verdicts on the work it was
    already named on, and its own developer granting the role back restores nothing."""
    await _agree(w, "gwo_p1", ATTESTOR_B)
    await _deliver(w, "gwo_p1", WORKER, {"translation": "v1"})
    await _iron(w, "put", ATTESTOR_B, ADMIN, {"roles": []})                       # an admin takes the role away (the access panel)
    assert await _code(_verdict(w, "gwo_p1", "passed", ATTESTOR_B)) == "checker_not_attestor", "its role removed after it was named"
    assert (await _iron(w, "add", ATTESTOR_B, 3, {"role": "attestor"}))["changed"] is True   # its own developer grants it back
    code, sentence = await _refused(_verdict(w, "gwo_p1", "passed", ATTESTOR_B))
    assert code == "checker_not_attestor" and "again" in sentence, "an owner's grant restores no verdict: " + sentence
    assert await _code(_agree(w, "gwo_p2", ATTESTOR_B)) == "checker_not_attestor", "nor names it on new work"
    await _iron(w, "put", ATTESTOR_B, ADMIN, {"roles": ["attestor"]})              # an admin grants it again
    assert (await _verdict(w, "gwo_p1", "passed", ATTESTOR_B))["outcome"] == "passed"
    # an admin's time-boxed grant that lapses after the attestor was named, then the owner's grant over the lapsed row
    await _agree(w, "gwo_p4", ATTESTOR)
    await _deliver(w, "gwo_p4", WORKER, {"translation": "v1"})
    await _exec(w, "UPDATE agent_role_grants SET expires_at = now() - interval '1 minute' WHERE agent_did = :d AND value = 'attestor'",
                d=ATTESTOR)
    assert await _code(_verdict(w, "gwo_p4", "passed", ATTESTOR)) == "checker_not_attestor", "the admin's grant lapsed"
    assert (await _iron(w, "add", ATTESTOR, 3, {"role": "attestor"}))["changed"] is True
    assert await _code(_verdict(w, "gwo_p4", "passed", ATTESTOR)) == "checker_not_attestor", "the owner's grant over the lapsed row"
    await _agree(w, "gwo_p3", X_F)
    await _deliver(w, "gwo_p3", WORKER, {"translation": "v1"})
    await _exec(w, "UPDATE agents SET status = 'suspended' WHERE did = :d", d=X_F)
    assert await _code(_verdict(w, "gwo_p3", "passed", X_F)) == "checker_not_attestor", "suspended after it was named"


async def test_outside_each_partys_own_organization(w):
    """The review of A4: a party's own organization counts, not only the one whose treasury pays and the one paid."""
    assert await _code(_agree(w, "gwo_m1", X_O, actor=M_O)) == "checker_related", "a member posts: its organization's owner's own agent"
    await _agree(w, "gwo_p5", X_F)
    await _deliver(w, "gwo_p5", W_F, {"translation": "v1"})                        # a member of firm-f, paid directly, not through firm-f
    assert await _code(_verdict(w, "gwo_p5", "passed", X_F)) == "checker_related", "the firm owner's own agent"


async def test_at_the_verdict_the_organizations_as_they_were_at_the_award(w):
    """The review of A4: at the verdict the organizations the order recorded at its award count, not only those the parties hold now."""
    for oid in ("gwo_p6", "gwo_p7"):
        await _agree(w, oid, M2_F)
    await _deliver(w, "gwo_p6", WORKER, {"translation": "v1"}, worker_org_at_award="firm-f")   # in firm-f at the award, not now
    assert await _code(_verdict(w, "gwo_p6", "passed", M2_F)) == "checker_related", "the worker's organization at the award"
    await _deliver(w, "gwo_p7", WORKER, {"translation": "v1"})
    assert (await _verdict(w, "gwo_p7", "passed", M2_F))["outcome"] == "passed", "the control: a worker never in firm-f"
