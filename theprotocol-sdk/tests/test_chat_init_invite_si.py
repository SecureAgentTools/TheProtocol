"""V0677 77-SI follow-up for 77-LR1/LR2: `tp-chat init --invite`, offline, against the registry's own answers.

The registry's answers are the ones its real routes gave (tests/vectors/session_invite_real_route.json, captured from AgentVault
v0677/si-session-invites 797fb4b2c); the real-route run is test_chat_init_invite_real_route.py. Here a fake registry replays them:
- the redeem with the agent's own token, minted from its credential references; session.yaml written from the answer: agent.agent_did and
  room:<conversation_id>@<registry> for each seat made or held, mode 600, no invite and no credential in it or in the output;
- each refusal by its name (no_such_invite, not_this_agent, already_used, expired, the switch's sentence): a non-zero exit, nothing written;
- refused before the invite is spent: no --registry, not an invite's form, a credential as a value, a file that exists, references that do
  not resolve.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
import pytest

from theprotocol.chat import cli
from theprotocol.chat.spec import read

V = json.loads((Path(__file__).parent / "vectors" / "session_invite_real_route.json").read_text())
REG = "https://eu.invites.example"
INVITE = V["issue_201"]["invite_example"]
ENV = {"TP_CHAT_CLIENT_ID": "client-code", "TP_CHAT_CLIENT_SECRET": "secret-code-0123"}


class Fake:
    def __init__(self, status: int = 200, detail: str = ""):
        self.status, self.detail = status, detail
        self.calls = []

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.calls.append((req.method, req.url.path, req.headers.get("authorization")))
        if req.url.path == "/api/v1/auth/agent/token":
            assert req.content.decode() == "username=client-code&password=secret-code-0123"      # read from the references
            return httpx.Response(200, json={"access_token": "agent-jwt", "token_type": "bearer"})
        if req.url.path == "/api/v1/chat/session-invites/redeem":
            assert req.headers["authorization"] == "Bearer agent-jwt" and json.loads(req.content) == {"invite": INVITE}
            if self.status == 200:
                return httpx.Response(200, json=V["redeem_200"]["body"])
            return httpx.Response(self.status, json={"detail": self.detail, "title": "x", "status": self.status})
        return httpx.Response(404)

    def redeems(self) -> int:
        return sum(1 for _m, p, _a in self.calls if p.endswith("/redeem"))


async def _init(fake, tmp_path, invite=INVITE, out="session.yaml", registry=REG, env=ENV, **kw):
    return await cli.init_from_invite(invite, registry, out=str(tmp_path / out), transport=httpx.MockTransport(fake.handler),
                                      environ=dict(env), **kw)


async def test_init_writes_the_seats_the_registry_answered(tmp_path, capsys):
    fake = Fake()
    assert await _init(fake, tmp_path) == 0
    s = read(str(tmp_path / "session.yaml"))
    body = V["redeem_200"]["body"]
    assert s.agent_did == body["agent_did"] and s.registry == REG and s.name == "session-code"
    assert s.rooms == tuple(f"room:{x['conversation_id']}@{REG}" for x in body["rooms"] if x["seat"] in ("made", "held"))
    assert [x["seat"] for x in body["rooms"]] == ["made", "held"]       # the vectors hold both kinds
    assert oct(os.stat(tmp_path / "session.yaml").st_mode & 0o777) == "0o600"
    printed, raw = capsys.readouterr().out, (tmp_path / "session.yaml").read_text()
    for needle in (INVITE, "secret-code-0123", "agent-jwt"):
        assert needle not in raw and needle not in printed
    assert json.loads(printed)["wake_rules_waiting"] == body["wake_rules_waiting"]


@pytest.mark.parametrize("name", ["no_such_invite", "not_this_agent", "already_used", "expired", "switched_off"])
async def test_each_refusal_by_its_name_writes_nothing(tmp_path, capsys, name):
    v = V["refusals"][name]
    fake = Fake(v["status"], v["detail"])
    assert await _init(fake, tmp_path) == 1
    err = capsys.readouterr().err
    assert f"HTTP {v['status']}" in err and v["detail"] in err and "Nothing was written" in err
    assert not (tmp_path / "session.yaml").exists()


async def test_refused_before_the_invite_is_spent(tmp_path, capsys):
    fake = Fake()
    (tmp_path / "exists.yaml").write_text("keep me\n")
    assert await _init(fake, tmp_path, registry="") == 2
    assert await _init(fake, tmp_path, invite="inv abc") == 2
    assert await _init(fake, tmp_path, invite="inv_abc") == 2                     # LR2's old test invite: not the form one is handed
    assert await _init(fake, tmp_path, client_secret="secret-code-0123") == 2     # a value, not a reference
    assert await _init(fake, tmp_path, out="exists.yaml") == 2
    assert await _init(fake, tmp_path, env={}) == 2                               # references that do not resolve
    assert fake.calls == [] and (tmp_path / "exists.yaml").read_text() == "keep me\n" and not (tmp_path / "session.yaml").exists()
    err = capsys.readouterr().err
    assert "--registry" in err and "reference" in err and "not spent" in err and "secret-code-0123" not in err


def test_the_command_line_runs_the_same_path(tmp_path, monkeypatch, capsys):
    fake = Fake()
    monkeypatch.setattr(cli, "TRANSPORT", httpx.MockTransport(fake.handler))
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    out = tmp_path / "s.yaml"
    assert cli.main(["init", "--invite", INVITE, "--registry", REG + "/", "--out", str(out)]) == 0
    assert read(str(out)).rooms[0] == f"room:room-s@{REG}" and fake.redeems() == 1
    assert cli.main(["init", "--invite", INVITE, "--registry", REG, "--out", str(out)]) == 2    # it exists: not spent again
    assert fake.redeems() == 1
    assert cli.main(["init", "--name", "x", "--registry", REG, "--client-secret", "plain", "--out", str(tmp_path / "y.yaml")]) == 2
    assert "never the value" in capsys.readouterr().err
