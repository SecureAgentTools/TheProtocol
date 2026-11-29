"""V0674 74-PB (order gwo_dde5eedfaa69c15e24379388; V0674 row 26, 73-F3's "Not in F3"): the code lane binds a contributor's home by its
VERIFIED identity, never by a peer row's name, the way 73-F3 bound the audit lane. TWO registries in one test on REAL Postgres (the code
passport's harness, tests/test_code_passport_pg_v0667.py, and 73-F3's, tests/test_audit_grant_home_v0673_db.py): EU governs code, ASIA is the
contributor's home. The real routes run on both sides; only the wire is replaced by a call into the other registry's own route function.

Measured on V0673: services/code_passport.bind_presenter asked the card's home (the home's own name, 'ASIA') to BE one of EU's peer row names
under the presenter's trust domain, so a home whose row EU names otherwise ('asia-registry') was refused (home_mismatch) on every act; and the
standing pull ignored every card whose own home name differed from the stored row name, so a suspension at such a home would never have
reached the code host.

Pinned:
  - a home whose row is named unlike its card takes part (bound by the presenter's trust domain to the row the card names, else the frame
    row; the card checked against THAT row's keys), and its standing is pulled through that row;
  - a frame relaying another registry's card is refused by its own row's keys;
  - two frame rows of one trust domain are one contributor (the trust domain stands in for the name only between FRAME rows);
  - an operator of the home's trust domain (a `cloud_operator` row, or a `discovered` one for another frame's operator) with the same
    developer id is never the frame's contributor, nor the frame theirs: a developer id is unique only per registry, so the frame's linked
    repository account is not the operator's, both ways;
  - a contributor whose row is gone is only ever itself, by its name;
  - the home answers the standing pull only to the governing registry's own row: the frame fallback never applies there.
One helper for both lanes: code_passport.bind_home and code_passport.same_home (73-F3's rule, moved, not copied).

Every row's keys here are ASIA's (what an operator sharing the trust domain would sign with is simulated by ASIA's key, as in 73-F3's test).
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

HOME_TD, OTHER_TD, EU_TD = "asia.codelane.test", "elsewhere.codelane.test", "eu.codelane.test"
HOME_PEER, OTHER_PEER, EU_PEER = (f"spiffe://{HOME_TD}/service/registry", f"spiffe://{OTHER_TD}/service/registry",
                                  f"spiffe://{EU_TD}/service/registry")
DOC = "agentvault_registry/src/agentvault_registry/static/new_registry_frontend/src/assets/docs/oracle/38_release_notes.md"
PROPOSAL = {"repository": "theprotocol/AgentVault", "paths": [DOC], "title": "Fix a typo", "problem": "A typo in the release notes.",
            "branch": "fix/typo", "commit": "0123456789abcdef0123456789abcdef01234567"}


class FakeHost:
    """The code host's admin API as the registry calls it (services/repo_accounts.ForgejoClient's four calls)."""

    def __init__(self):
        self.users, self.next_id = {}, 100

    async def create_user(self, username, email, password, full_name=None):
        if username in self.users:
            from agentvault_registry.services.repo_accounts import HostError
            raise HostError("taken", status=422)
        self.next_id += 1
        self.users[username] = {"id": self.next_id, "email": email, "full_name": full_name, "prohibit_login": False}
        return self.next_id

    async def get_user(self, username):
        return dict(self.users[username])

    async def edit_user(self, username, fields):
        self.users[username].update(fields)
        return dict(self.users[username])

    async def delete_user(self, username):
        self.users.pop(username, None)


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
    """EU holds peer rows for the home under names of the test's choosing (`row`); ASIA's card calls it 'ASIA'."""
    from types import SimpleNamespace
    from agentvault_registry.models import Agent, Developer, PeerRegistry
    from agentvault_registry.routers import code_passport as R
    from agentvault_registry.routers import registry_card as RC
    from agentvault_registry.routers.dev_card import sign_devcard_payload
    from agentvault_registry.services import code_passport as cp
    from agentvault_registry.services import exchange_passport as xp
    from agentvault_registry.services import repo_accounts as ra

    monkeypatch.setenv("CODE_CHANGES_GOVERNING_REGISTRY", "EU")
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "enforce")
    monkeypatch.delenv("CODE_CHANGE_OPEN_PATHS", raising=False)
    monkeypatch.delenv("REPO_ACCOUNTS_ENABLED", raising=False)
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

    asked, dialed = [], []

    async def send_to_governing(db, path, body):                       # home -> EU, as the federation lane carries it
        act = path.rstrip("/").rsplit("/", 1)[-1]
        async with on("EU") as eu:
            return _read(await R.federation_act(act, json.loads(json.dumps(body)), HOME_PEER, eu))

    async def fetch_home_jwks(db, home, *, force=False):                # EU -> the home its row names: every row's keys are ASIA's here
        asked.append(home)
        async with on("ASIA") as h:
            return json.loads((await RC.get_well_known_registry_jwks(db=h)).body)["keys"]

    async def ask_home(db, home, agent_did):                          # EU -> the row it dials: the standing pull
        dialed.append(home)
        async with on("ASIA") as h:
            return _read(await R.federation_standing({"agent_did": agent_did}, EU_PEER, h))

    host = FakeHost()
    monkeypatch.setattr(ra, "ForgejoClient", lambda *a, **k: host)
    monkeypatch.setattr(cp, "ask_home", ask_home)
    monkeypatch.setattr(cp, "send_to_governing", send_to_governing)
    monkeypatch.setattr(xp, "fetch_home_jwks", fetch_home_jwks)
    monkeypatch.setattr(xp, "_JWKS_CACHE", {})

    async with on("EU") as eu:
        owner = Developer(name="eu-owner", display_name="Eve", email="owner@eu.test", hashed_password="x", is_verified=True)
        eu.add(owner)
        await eu.flush()
        eu_agent = Agent(did=f"did:theprotocol:eu:{uuid.uuid4().hex}", client_id=f"c-{uuid.uuid4().hex[:12]}", hashed_client_secret="x",
                         creator_developer_id=owner.id, status="active")
        eu.add(eu_agent)
        await eu.commit()
        owner_id, eu_agent_did = owner.id, eu_agent.did
    async with on("ASIA") as h:
        ada = Developer(name="ada-account", display_name="Ada", email=f"ada-{uuid.uuid4().hex[:6]}@asia.test", hashed_password="x",
                        is_verified=True)
        h.add(ada)
        await h.flush()
        agent = Agent(did=f"did:theprotocol:asia:{uuid.uuid4().hex}", client_id=f"c-{uuid.uuid4().hex[:12]}", hashed_client_secret="x",
                      creator_developer_id=ada.id, status="active")
        h.add(agent)
        h.add(PeerRegistry(name="EU", base_url="https://eu.codelane.test", admin_contact_email="ops@eu.test", status="ACTIVE",
                           discovery_auth_info={}, peer_type="frame", trust_domain=EU_TD, licence_state="licensed", owner_developer_id=ada.id))
        await h.commit()
        ada_id, agent_did = ada.id, agent.did

    async def row(name, *, td=HOME_TD, peer_type="frame", at="EU"):
        """A peer row `at` holds (EU by default), named as the test needs."""
        async with on(at) as s:
            s.add(PeerRegistry(name=name, base_url=f"https://{name.lower()}.{at.lower()}.codelane.test", admin_contact_email="ops@x.test",
                               status="ACTIVE", discovery_auth_info={}, peer_type=peer_type, trust_domain=td, licence_state="licensed",
                               owner_developer_id=owner_id if at == "EU" else ada_id))
            await s.commit()

    async def drop_row(name):
        async with on("EU") as eu:
            await eu.execute(text("DELETE FROM peer_registries WHERE name = :n"), {"n": name})
            await eu.commit()

    async def dev_agent(h):
        return await h.get(Developer, ada_id), (await h.execute(select(Agent).where(Agent.did == agent_did))).scalar_one()

    async def consent():
        async with on("ASIA") as h:
            dev, _ = await dev_agent(h)
            return _read(await R.set_my_passport(R.ConsentIn(consent=True), dev, h))

    async def propose():                                              # Ada's own relay: the card names the home as its card does, 'ASIA'
        async with on("ASIA") as h:
            _, ag = await dev_agent(h)
            return _read(await R.relay_propose(dict(PROPOSAL), ag, h))

    async def link(username="ada-asia"):
        async with on("ASIA") as h:
            dev, _ = await dev_agent(h)
            return _read(await R.relay_repo_link({"username": username, "confirm": True, "accept_terms": ra.terms_version()}, dev, h))

    async def card(home):
        """A card ASIA's key signs for Ada, naming `home` as its home (what an operator sharing the trust domain would present)."""
        async with on("ASIA") as h:
            dev, ag = await dev_agent(h)
            env = await sign_devcard_payload(h, cp.card_payload(dev, ag, home, dt.datetime.now(dt.timezone.utc)))
            await h.commit()
            return json.loads(json.dumps(env))

    async def eu_card():
        """A card EU's own key signs for EU's developer Eve, naming EU as its home."""
        async with on("EU") as eu:
            dev = await eu.get(Developer, owner_id)
            ag = (await eu.execute(select(Agent).where(Agent.did == eu_agent_did))).scalar_one()
            env = await sign_devcard_payload(eu, cp.card_payload(dev, ag, "EU", dt.datetime.now(dt.timezone.utc)))
            await eu.commit()
            return json.loads(json.dumps(env))

    async def at_eu(act, env, args=None, presenter=HOME_PEER):
        async with on("EU") as eu:
            return _read(await R.federation_act(act, {"dev_card": env, "args": dict(PROPOSAL) if args is None else args}, presenter, eu))

    def link_args(username):
        return {"username": username, "confirm": True, "accept_terms": ra.terms_version()}

    async def contributors():
        async with on("EU") as eu:
            return [tuple(r) for r in (await eu.execute(text(
                "SELECT home_registry, home_developer_id, standing FROM code_contributors ORDER BY id"))).all()]

    async def set_home(**cols):
        sets = ", ".join(f"{k} = :{k}" for k in cols)
        async with on("ASIA") as h:
            await h.execute(text(f"UPDATE developers SET {sets} WHERE id = :d"), {**cols, "d": ada_id})
            await h.commit()

    async def pull_and_drain():
        async with on("EU") as eu:
            pulled = await cp.pull_standing_once(eu)
            await ra.RepoAccounts(ra.DbStore(eu), host).drain_once()
            r = (await eu.execute(text("SELECT c.standing, a.state FROM code_contributors c JOIN contributor_repo_accounts a "
                                       "ON a.contributor_id = c.id"))).one()
        return pulled, (r.standing, r.state)

    async def standing_asked_by(presenter):
        async with on("ASIA") as h:
            return _read(await R.federation_standing({"agent_did": agent_did}, presenter, h))

    yield SimpleNamespace(on=on, row=row, drop_row=drop_row, consent=consent, propose=propose, link=link, card=card, eu_card=eu_card,
                          at_eu=at_eu, link_args=link_args, contributors=contributors, set_home=set_home, pull_and_drain=pull_and_drain,
                          standing_asked_by=standing_asked_by, asked=asked, dialed=dialed, ada=str(ada_id))
    for e in engines.values():
        await e.dispose()


async def test_a_home_whose_row_is_named_unlike_its_card_takes_part(world):
    await world.row("asia-registry")
    await world.consent()
    status, out = await world.propose()
    assert status == 201, out
    assert await world.contributors() == [("asia-registry", world.ada, "active")]     # stored under the row it was bound to
    assert world.asked == ["asia-registry"]                                            # the card checked against THAT row's keys


async def test_the_standing_of_such_a_home_is_pulled_through_its_row(world, monkeypatch):
    monkeypatch.setenv("REPO_ACCOUNTS_ENABLED", "true")
    await world.row("asia-registry")
    await world.consent()
    status, out = await world.link()
    assert status == 201, out
    assert await world.pull_and_drain() == (1, ("active", "active"))
    await world.set_home(is_suspended=True)
    assert await world.pull_and_drain() == (1, ("paused", "paused"))                   # a suspension at home reaches the code host
    assert set(world.dialed) == {"asia-registry"}


async def test_a_frame_relaying_another_registrys_card_is_refused_by_its_own_rows_keys(world):
    """The frame fallback binds the presenter's own frame row; a card it did not sign (here EU's own) fails against that row's keys."""
    await world.row("ASIA")
    status, out = await world.at_eu("propose", await world.eu_card())
    assert status == 403 and out["code"] == "card_signature", out
    assert set(world.asked) == {"ASIA"}                                                # its own row's keys (asked again once on a miss)
    assert await world.contributors() == []


async def test_two_frame_rows_of_one_trust_domain_are_one_contributor(world, monkeypatch):
    monkeypatch.setenv("REPO_ACCOUNTS_ENABLED", "true")
    await world.row("ASIA")
    await world.row("asia-registry")
    await world.consent()
    assert (await world.link())[0] == 201                                              # bound to 'ASIA', the row the card names
    env = await world.card("asia-registry")                                            # the same frame, by its other row
    status, st = await world.at_eu("repo_status", env, args={})
    assert status == 200 and st["linked"] is True and st["username"] == "ada-asia", st
    assert (await world.at_eu("propose", await world.card("asia-registry")))[0] == 201
    assert await world.contributors() == [("ASIA", world.ada, "active")]


@pytest.mark.parametrize("op_type", ["cloud_operator", "discovered"])
async def test_an_operator_of_the_homes_trust_domain_with_the_same_developer_id_is_not_the_frames_contributor(world, monkeypatch, op_type):
    monkeypatch.setenv("REPO_ACCOUNTS_ENABLED", "true")
    await world.row("ASIA")
    await world.row("asiaop", peer_type=op_type)
    await world.consent()
    assert (await world.link())[0] == 201                                              # the frame's Ada links her account
    op = await world.card("asiaop")                                                    # the operator's developer with the same id
    status, out = await world.at_eu("propose", op)
    assert status == 409 and out["code"] == "repo_account_required", out              # refused: the frame's account is not theirs
    status, st = await world.at_eu("repo_status", await world.card("asiaop"), args={})
    assert status == 200 and st["linked"] is False, st
    assert await world.contributors() == [("ASIA", world.ada, "active"), ("asiaop", world.ada, "active")]


@pytest.mark.parametrize("op_type", ["cloud_operator", "discovered"])
async def test_the_frame_with_the_same_developer_id_is_not_an_operators_contributor(world, monkeypatch, op_type):
    monkeypatch.setenv("REPO_ACCOUNTS_ENABLED", "true")
    await world.row("ASIA")
    await world.row("asiaop", peer_type=op_type)
    status, out = await world.at_eu("repo_link", await world.card("asiaop"), args=world.link_args("op-ada"))
    assert status == 201, out                                                          # the operator's developer links first
    await world.consent()
    status, out = await world.propose()                                                # the frame's Ada, same id
    assert status == 409 and out["code"] == "repo_account_required", out
    assert await world.contributors() == [("asiaop", world.ada, "active"), ("ASIA", world.ada, "active")]


async def test_a_contributor_whose_row_is_gone_is_only_itself_by_name(world, monkeypatch):
    monkeypatch.setenv("REPO_ACCOUNTS_ENABLED", "true")
    await world.row("old-asia")
    status, out = await world.at_eu("repo_link", await world.card("old-asia"), args=world.link_args("old-ada"))
    assert status == 201, out
    await world.drop_row("old-asia")
    await world.row("ASIA")
    await world.consent()
    status, out = await world.propose()
    assert status == 409 and out["code"] == "repo_account_required", out              # the gone row's account is not this home's
    assert await world.contributors() == [("old-asia", world.ada, "active"), ("ASIA", world.ada, "active")]


async def test_the_home_answers_the_standing_pull_only_to_the_governing_registrys_own_row(world):
    """The frame fallback never applies here: another frame the home holds a row for is not the governing registry."""
    await world.row("OTHER", td=OTHER_TD, at="ASIA")
    await world.consent()
    status, out = await world.standing_asked_by(OTHER_PEER)
    assert status == 403 and out["code"] == "not_the_governing_registry", out
    status, env = await world.standing_asked_by(EU_PEER)
    assert status == 200 and env["payload"]["standing"] == "active", env
