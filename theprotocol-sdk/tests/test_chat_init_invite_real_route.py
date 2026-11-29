"""V0677 77-SI follow-up for 77-LR1/LR2 (the runner): `tp-chat init --invite` against the REGISTRY'S OWN ROUTE, not a double.

The registry's session invite (77-SI, AgentVault v0677/si-session-invites) is issued through its real route by the agent's owner, and the
runner's `init_from_invite` redeems it through the real POST /api/v1/chat/session-invites/redeem on a real PostgreSQL, with the agent's own
token; the session.yaml it writes is read back by this runner. Then every refusal by its name, each with nothing written: an invite used
twice (already_used), an expired one (expired), one redeemed by another agent (not_this_agent), one never given out (no_such_invite), and the
switch off (its sentence).

The agent's token comes from a stand-in for POST /api/v1/auth/agent/token that checks the client id and secret the runner read from its
references and mints exactly what that route mints (security.agent_token_claims), so the redeem's own token checks run for real.

Needs the registry's source and a throwaway database: TP_REGISTRY_SRC (agentvault_registry/src of a tree carrying 77-SI) and ORGS_TEST_DB
(a database it may WIPE). Skipped otherwise, never silently passed. Run in the registry image, e.g.
    PYTHONPATH=<AgentVault>/agentvault_registry/src:<stack>/theprotocol-sdk/src ORGS_TEST_DB=... TP_REGISTRY_SRC=... pytest this file
"""
from __future__ import annotations

import datetime as dt
import os
import sys

import pytest

URL, SRC = os.environ.get("ORGS_TEST_DB"), os.environ.get("TP_REGISTRY_SRC")
if not URL or not SRC:
    pytest.skip("needs the registry's source (TP_REGISTRY_SRC) and a REAL Postgres it may wipe (ORGS_TEST_DB)", allow_module_level=True)
if SRC not in sys.path:
    sys.path.insert(0, SRC)

import httpx  # noqa: E402
import yaml  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models, security  # noqa: E402
from agentvault_registry.database import get_db  # noqa: E402
from agentvault_registry.errors import register_error_handlers  # noqa: E402
from agentvault_registry.routers import chat as chat_routes  # noqa: E402
from agentvault_registry.routers import chat_session_invites as R  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402
from agentvault_registry.services import chat_session_invites as svc  # noqa: E402

from theprotocol.chat import cli  # noqa: E402
from theprotocol.chat.spec import read  # noqa: E402

REG = "https://eu.invites.example"
THEN = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)
CODE, OTHER = "did:theprotocol:ri-code", "did:theprotocol:ri-other"
ROOM_S, ROOM_R = "room-s", "room-r"
SECRETS = {"client-code": "secret-code-0123", "client-other": "secret-other-0123"}
ENV = {"TP_CHAT_CLIENT_ID": "client-code", "TP_CHAT_CLIENT_SECRET": "secret-code-0123"}


class Registry(httpx.AsyncBaseTransport):
    """The registry app on a real database; POST /auth/agent/token answered as that route answers (the client id and secret checked,
    agent_token_claims minted), everything else by the app's own routes."""

    def __init__(self, app: FastAPI, agents_by_client: dict):
        self.asgi = httpx.ASGITransport(app=app)
        self.agents = agents_by_client
        self.redeems = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/auth/agent/token":
            await request.aread()
            form = dict(x.split("=", 1) for x in request.content.decode().split("&"))
            agent = self.agents.get(form.get("username"))
            if agent is None or SECRETS.get(form.get("username")) != form.get("password"):
                return httpx.Response(401, json={"detail": "Incorrect client credentials"})
            return httpx.Response(200, json={"access_token": security.create_access_token(data=security.agent_token_claims(agent)),
                                             "token_type": "bearer"})
        if request.url.path == "/api/v1/chat/session-invites/redeem":
            self.redeems += 1
        return await self.asgi.handle_async_request(request)


@pytest.fixture
async def w(monkeypatch):
    monkeypatch.setenv(svc.SWITCH, "true")
    monkeypatch.setenv("PUBLIC_BASE_URL", REG)
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        from agentvault_registry.security_oauth import audit_logger as al
        values = ", ".join(f"'{e.value}'" for e in al.SecurityEventType)
        await conn.execute(text(f"CREATE TYPE security_event_type AS ENUM ({values})"))
        await conn.run_sync(al.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        s.add(models.Developer(id=1, name="d1", email="d1@example.org", hashed_password="x", handle="d1", is_verified=True))
        await s.flush()
        s.add(models.Organization(id="org-s", name="org-s", slug="org-s", owner_id=1, created_at=THEN, updated_at=THEN))
        await s.flush()
        s.add(models.OrganizationMember(id="m-org-s-1", organization_id="org-s", developer_id=1, role="owner", is_active=True))
        for did, cid in ((CODE, "client-code"), (OTHER, "client-other")):
            s.add(models.Agent(did=did, client_id=cid, hashed_client_secret="x", creator_developer_id=1, status="active",
                               created_at=THEN, organization_id="org-s"))
        await s.flush()
        C, P = models.Conversation, models.ConversationParticipant
        s.add_all([C(id=ROOM_S, kind="org", org_id="org-s", title="org-s", created_by_ptype="developer", created_by_id="1",
                     dm_pair_key="org|org-s"),
                   C(id=ROOM_R, kind="room", title="work", join_rule="invited", created_by_ptype="developer", created_by_id="1")])
        await s.flush()
        s.add_all([P(conversation_id=ROOM_S, ptype="developer", developer_id=1, role="owner"),
                   P(conversation_id=ROOM_R, ptype="developer", developer_id=1, role="owner"),
                   P(conversation_id=ROOM_R, ptype="agent", agent_did=CODE)])
        await s.commit()
        agents = {a.client_id: a for a in (await s.execute(select(models.Agent))).scalars().all()}
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(R.router)
    app.include_router(chat_routes.router)

    async def db():
        async with mk() as s:
            yield s
    app.dependency_overrides[get_db] = db
    reg = Registry(app, agents)
    owner = httpx.AsyncClient(transport=reg, base_url=REG, headers={"Authorization": f"Bearer {security.create_access_token(data={'sub': '1'})}"})
    yield type("W", (), {"mk": mk, "reg": reg, "owner": owner})
    await owner.aclose()
    await engine.dispose()


async def _issue(w, did=CODE, rooms=(ROOM_S, ROOM_R), role="code") -> str:
    r = await w.owner.post("/api/v1/chat/session-invites", json={"agent_did": did, "role": role, "rooms": list(rooms)})
    assert r.status_code == 201, r.text
    return r.json()["invite"]


async def _init(w, tmp_path, invite, out="session.yaml", env=ENV, registry=REG):
    return await cli.init_from_invite(invite, registry, out=str(tmp_path / out), transport=w.reg, environ=dict(env))


async def test_init_redeems_the_real_route_and_writes_the_rooms_it_seated(w, tmp_path, capsys):
    invite = await _issue(w)
    assert await _init(w, tmp_path, invite) == 0
    s = read(str(tmp_path / "session.yaml"))                          # the runner reads the file it wrote
    assert s.agent_did == CODE and s.registry == REG
    assert s.rooms == (f"room:{ROOM_S}@{REG}", f"room:{ROOM_R}@{REG}")  # conversation ids, made and held
    assert (s.client_id_ref, s.client_secret_ref) == ("env:TP_CHAT_CLIENT_ID", "env:TP_CHAT_CLIENT_SECRET")
    assert oct(os.stat(tmp_path / "session.yaml").st_mode & 0o777) == "0o600"
    raw = (tmp_path / "session.yaml").read_text()
    printed = capsys.readouterr().out
    for needle in (invite, "secret-code-0123", "eyJ"):                 # no invite, no credential, no token, in the file or the output
        assert needle not in raw and needle not in printed
    async with w.mk() as sess:                                         # the seat is real: the registry made it
        row = (await sess.execute(text("SELECT state, wake_mode FROM conversation_participants WHERE conversation_id = :c "
                                       "AND agent_did = :d"), {"c": ROOM_S, "d": CODE})).first()
    assert tuple(row) == ("active", "on-call")


async def test_each_refusal_by_its_name_and_nothing_written(w, tmp_path, capsys, monkeypatch):
    used = await _issue(w)
    assert await _init(w, tmp_path, used, out="first.yaml") == 0
    capsys.readouterr()
    # used twice
    assert await _init(w, tmp_path, used, out="twice.yaml") == 1
    assert "already_used:" in capsys.readouterr().err and not (tmp_path / "twice.yaml").exists()
    # expired
    old = await _issue(w)
    async with w.mk() as s:
        await s.execute(text("UPDATE chat_session_invites SET expires_at = now() - interval '1 second' WHERE token_sha256 = :h"),
                        {"h": svc.invite_hash(old)})
        await s.commit()
    assert await _init(w, tmp_path, old, out="expired.yaml") == 1
    assert "expired:" in capsys.readouterr().err and not (tmp_path / "expired.yaml").exists()
    # redeemed by another agent: the invite names CODE, the runner holds OTHER's credential
    theirs = await _issue(w)
    other = {"TP_CHAT_CLIENT_ID": "client-other", "TP_CHAT_CLIENT_SECRET": "secret-other-0123"}
    assert await _init(w, tmp_path, theirs, out="other.yaml", env=other) == 1
    assert "not_this_agent:" in capsys.readouterr().err and not (tmp_path / "other.yaml").exists()
    # never given out (an invite of the real form)
    assert await _init(w, tmp_path, svc.new_invite(), out="none.yaml") == 1
    assert "no_such_invite:" in capsys.readouterr().err and not (tmp_path / "none.yaml").exists()
    # the switch off: its sentence
    monkeypatch.setenv(svc.SWITCH, "false")
    assert await _init(w, tmp_path, theirs, out="off.yaml") == 1
    err = capsys.readouterr().err
    assert "HTTP 403" in err and svc.SWITCH in err and not (tmp_path / "off.yaml").exists()
    monkeypatch.setenv(svc.SWITCH, "true")
    assert await _init(w, tmp_path, theirs, out="after.yaml") == 0     # the refusals spent nothing: it still seats CODE once


async def test_what_is_refused_before_the_invite_is_spent(w, tmp_path, capsys):
    invite = await _issue(w)
    (tmp_path / "exists.yaml").write_text("keep me\n")
    before = w.reg.redeems
    assert await cli.init_from_invite(invite, "", out=str(tmp_path / "a.yaml"), transport=w.reg, environ=ENV) == 2      # no --registry
    assert await cli.init_from_invite("inv abc", REG, out=str(tmp_path / "a.yaml"), transport=w.reg, environ=ENV) == 2  # not its form
    assert await cli.init_from_invite(invite, REG, out=str(tmp_path / "a.yaml"), client_secret="secret-code-0123",
                                      transport=w.reg, environ=ENV) == 2                                               # a value, not a reference
    assert await cli.init_from_invite(invite, REG, out=str(tmp_path / "exists.yaml"), transport=w.reg, environ=ENV) == 2  # the file exists
    assert await cli.init_from_invite(invite, REG, out=str(tmp_path / "a.yaml"), transport=w.reg, environ={}) == 2      # refs do not resolve
    assert w.reg.redeems == before and (tmp_path / "exists.yaml").read_text() == "keep me\n" and not (tmp_path / "a.yaml").exists()
    assert "secret-code-0123" not in capsys.readouterr().err
    assert await _init(w, tmp_path, invite, out="a.yaml") == 0         # and the invite still works
