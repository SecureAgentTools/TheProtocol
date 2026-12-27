"""V0689 89-SO: sign an agent out everywhere, on a REAL Postgres and through the routes. The world is test_agent_own_key_v0688_db's: an owner,
a stranger, a platform administrator, two agents of the owner with a secret each.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import json
import os

import pytest

DB = os.environ.get("DISPUTES_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set DISPUTES_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402

from agentvault_registry import security  # noqa: E402
from tests.test_agent_own_key_v0688_db import OWNERS, SECRETS, STATUS, enroll, hashed, rows, w  # noqa: E402,F401
from tests.test_agent_key_sign_in_v0688_db import LOG, RESET, TOKEN, with_the_secret  # noqa: E402,F401

OUT = "/api/v1/onboard/agents/{}/sign-out-everywhere"
ACTION = "agent.sign_out_everywhere"


async def the_agent(w, did=None):
    async with w.mk() as s:
        return dict((await s.execute(text("SELECT * FROM agents WHERE did = :d"), {"d": did or w.did})).mappings().one())


async def acts(w):
    return [r for r in await rows(w, LOG) if r["action"].endswith(ACTION)]


async def act(w, who="owner", did=None, **kw):
    return await w.outside.post(OUT.format(did or w.did), headers=w.person[who] if who else {}, **kw)


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


async def tried(w, token):
    """What an agent route answers this token: (status, the words)."""
    r = await w.outside.get(STATUS, headers=bearer(token))
    return r.status_code, r.text


async def developer(w, name):
    async with w.mk() as s:
        return (await s.execute(select(w.models.Developer).where(w.models.Developer.name == name))).scalar_one()


async def owner_token(w, did=None):
    async with w.mk() as s:
        agent = (await s.execute(select(w.models.Agent).where(w.models.Agent.did == (did or w.did)))).scalar_one()
        owner = (await s.execute(select(w.models.Developer).where(w.models.Developer.id == agent.creator_developer_id))).scalar_one()
        return security.create_owner_session_token(agent, owner)[0]


async def add(w, **values):
    """One more row of `agents`, the owner's."""
    async with w.mk() as s:
        s.add(w.models.Agent(**{"creator_developer_id": w.owner_id, "status": "active", "enforcement_status": "active",
                                "hashed_client_secret": "x", **values}))
        await s.commit()


async def test_every_token_ends_and_the_same_secret_signs_in_again(w):
    signed_in = (await with_the_secret(w)).json()["access_token"]
    owners = await owner_token(w)
    assert (await tried(w, signed_in))[0] == 200 and (await tried(w, owners))[0] == 200          # control
    before = await the_agent(w)
    r = await act(w)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["agent_did"] == w.did and body["kept"] == ["client secret", "own key", "certificate"] and body["signed_out_at"].endswith("Z")
    assert set(body) == {"agent_did", "signed_out_at", "took_effect", "kept", "next"}
    assert SECRETS[0] not in r.text and before["hashed_client_secret"] not in r.text
    for name, token in (("signed in", signed_in), ("the owner's session", owners), ("held from before", w.person["agent"]["Authorization"].split()[1])):
        status, said = await tried(w, token)
        assert (name, status) == (name, 401) and "signed out everywhere" in said
    after = await the_agent(w)
    assert after["credential_epoch"] == (before["credential_epoch"] or 0) + 1
    unchanged = {k for k in before if k != "credential_epoch" and k != "updated_at"}
    assert {k: after[k] for k in unchanged} == {k: before[k] for k in unchanged}                  # nothing else moved
    fresh = await with_the_secret(w)
    assert fresh.status_code == 200
    assert (await tried(w, fresh.json()["access_token"]))[0] == 200
    assert (await tried(w, await owner_token(w)))[0] == 200
    assert (await tried(w, w.person["second"]["Authorization"].split()[1]))[0] == 200             # another agent's token stands


async def test_the_act_is_one_audit_row_and_a_second_act_moves_the_counter_again(w):
    assert await acts(w) == []
    await act(w)
    row, = await acts(w)
    assert (row["actor_type"], row["actor_id"], row["action"], row["target_id"], row["severity"]) == (
        "developer", str(w.owner_id), f"developer.{ACTION}", w.did, "warning")
    details = json.loads(row["details"])
    assert details["by"] == "owner" and not details["words"]
    for secret in (SECRETS[0], (await the_agent(w))["hashed_client_secret"]):
        assert secret not in json.dumps(row, default=str)
    await act(w)
    assert len(await acts(w)) == 2 and (await the_agent(w))["credential_epoch"] == 2


async def test_an_administrator_may_and_nobody_else_may(w):
    admin = (await developer(w, "admin")).id
    r = await act(w, "admin")
    assert r.status_code == 200, r.text
    row, = await acts(w)
    assert (row["actor_type"], row["actor_id"], row["action"]) == ("admin", str(admin), f"admin.{ACTION}")
    assert json.loads(row["details"])["by"] == "administrator"
    stranger = await act(w, "stranger")
    nobody = await act(w, "stranger", did="did:theprotocol:nobody")
    assert stranger.status_code == nobody.status_code == 404
    assert {k: v for k, v in stranger.json().items() if k != "instance"} == {k: v for k, v in nobody.json().items() if k != "instance"}
    for who in ("agent", None):
        assert (await act(w, who)).status_code in (401, 403)
    assert len(await acts(w)) == 1 and (await the_agent(w))["credential_epoch"] == 1              # a refused act leaves no row and no move


async def test_the_support_flag_alone_opens_it_and_another_flag_does_not(w):
    async with w.mk() as s:
        await s.execute(text("UPDATE developers SET admin_support = true WHERE name = 'stranger'"))
        await s.commit()
    assert (await act(w, "stranger")).status_code == 200
    async with w.mk() as s:
        await s.execute(text("UPDATE developers SET admin_support = false, admin_platform = true WHERE name = 'stranger'"))
        await s.commit()
    assert (await act(w, "stranger")).status_code == 404
    assert (await the_agent(w))["credential_epoch"] == 1


async def test_the_administrators_second_factor_is_asked_and_the_owners_is_not(w, monkeypatch):
    monkeypatch.setattr(security, "admin_second_factor_ok", lambda dev: False)
    assert (await act(w, "admin")).status_code == 403
    assert (await act(w, "owner")).status_code == 200
    assert (await the_agent(w))["credential_epoch"] == 1


@pytest.mark.parametrize("did", ["did:theprotocol:orgtreasury-42", "did:theprotocol:org-acme-treasury", "did:theprotocol:agora-gateway"])
async def test_an_account_the_registry_keeps_is_nobodys_to_sign_out(w, did):
    await add(w, did=did, client_id=f"kept-{did[-8:]}")
    assert (await act(w, "owner", did=did)).status_code == 404                                  # its maker has no right over it
    refused = await act(w, "admin", did=did)
    assert refused.status_code == 409 and "registry keeps itself" in refused.text
    assert (await the_agent(w, did))["credential_epoch"] is None and await acts(w) == []


async def test_a_mirror_has_no_sign_in_here(w):
    did = "did:theprotocol:elsewhere.example:11111111-2222-4333-8444-555555555555"
    await add(w, did=did, client_id="mirror-1", is_federated_mirror=True)
    r = await act(w, "owner", did=did)
    assert r.status_code == 409 and "another registry" in r.text
    assert (await the_agent(w, did))["credential_epoch"] is None and await acts(w) == []


async def test_a_token_the_registry_makes_after_the_act_works_and_one_made_before_it_does_not(w):
    async def made():
        async with w.mk() as s:
            agent = (await s.execute(select(w.models.Agent).where(w.models.Agent.did == w.did))).scalar_one()
            return security.create_access_token(data=security.agent_token_claims(agent))
    early = await made()
    await act(w)
    assert (await tried(w, early))[0] == 401
    assert (await tried(w, await made()))[0] == 200


async def test_the_agent_keeps_its_own_key_and_certificate(w):
    await enroll(w)
    key_before = await rows(w)
    agent_before = await the_agent(w)
    await act(w, "owner")
    agent_after = await the_agent(w)
    assert await rows(w) == key_before
    for column in ("mtls_enabled", "spiffe_id", "mtls_enrolled_at", "secret_off_at", "status"):
        assert agent_after[column] == agent_before[column], column
    assert agent_after["mtls_enabled"] is True
    shown = await w.outside.get(OWNERS.format(w.did), headers=w.person["owner"])
    assert shown.status_code == 200 and shown.json()["own_key"] is not None
