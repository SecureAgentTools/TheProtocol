"""V0677 77-LR2: the runner's three wakers (a command, Claude Code, a webhook) and its commands.

The design's contract: never take a credential as a value (a waker's secret is a reference, never argv, and the runner's
own credentials never reach the agent's process), never wake twice for one line (a repeat carries the same wake id), a key
or an agent never decides an approval (the commands ask and consume; nothing here decides). Nothing reaches a network:
the registry and the webhook receiver are httpx.MockTransport, the agents are small python commands.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

import httpx
import pytest

pytest.importorskip("jsonschema")
yaml = pytest.importorskip("yaml")

from theprotocol.chat import Retry, Wake, parse
from theprotocol.chat import cli
from theprotocol.chat import wakers as W
from theprotocol.chat.spec import SessionError
from theprotocol.chat.wakers_builtin import ClaudeCodeWaker, CommandWaker, WebhookWaker, sign, verify

REG = "https://eu.example.test"
LINES = ({"conversation_id": "room-a", "seq": 3, "host_seq": 2201, "body": "@session-test look", "sender_ptype": "developer"},)


def _session(waker: Dict[str, Any], tmp_path: Path = None):
    return parse({"version": 1, "name": "session-test", "registry": REG,
                  "agent": {"agent_did": "did:theprotocol:t", "client_id": "env:TP_CHAT_CLIENT_ID",
                            "client_secret": "env:TP_CHAT_CLIENT_SECRET"}, "waker": waker}, base=tmp_path)


def _wake(wid: str = "w-1") -> Wake:
    return Wake(wid, "session-test", "did:theprotocol:t", LINES)


def _script(tmp_path: Path, name: str, body: str) -> List[str]:
    p = tmp_path / f"{name}.py"
    p.write_text(body)
    return [sys.executable, str(p)]


RECORDER = """import json, os, sys
out = {"stdin": sys.stdin.read(), "env": {k: v for k, v in os.environ.items() if k.startswith(("TP_CHAT", "MY_"))}}
open(os.environ.get("MY_OUT") or sys.argv[1], "w").write(json.dumps(out))
"""


# ---- the plugin group ---------------------------------------------------------------------------------------------

def test_the_three_wakers_ship_at_interface_version_1():
    assert {W.load(n).name for n in ("command", "claude-code", "webhook")} == {"command", "claude-code", "webhook"}
    with pytest.raises(W.WakerError, match="speaks interface"):
        W.load("command", 2)
    with pytest.raises(W.WakerError, match="no waker named"):
        W.load("telepathy")


# ---- command ------------------------------------------------------------------------------------------------------

async def test_the_command_waker_hands_the_wake_on_input_and_its_id_in_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("TP_CHAT_CLIENT_SECRET", "the-runners-own-secret")
    monkeypatch.setenv("MY_TOKEN_VALUE", "from-a-reference")
    out = tmp_path / "out.json"
    cfg = {"argv": _script(tmp_path, "agent", RECORDER) + [str(out)], "env": {"MY_KEY": "env:MY_TOKEN_VALUE", "MY_MODE": "plain"}}
    s = _session({"type": "command", "config": cfg}, tmp_path)
    await CommandWaker(cfg, s).wake(_wake("w-42"))
    got = json.loads(out.read_text())
    payload = json.loads(got["stdin"])
    assert payload["wake_id"] == "w-42" and payload["lines"][0]["host_seq"] == 2201 and payload["interface_version"] == 1
    assert got["env"]["TP_CHAT_WAKE_ID"] == "w-42" and got["env"]["TP_CHAT_LINES"] == "1"
    assert got["env"]["MY_KEY"] == "from-a-reference" and got["env"]["MY_MODE"] == "plain"
    assert "TP_CHAT_CLIENT_SECRET" not in got["env"] and "the-runners-own-secret" not in out.read_text()


def test_a_reference_on_the_command_line_is_refused():
    assert CommandWaker.problems({"argv": ["agent", "--key", "env:SECRET"]}) == [
        "argv carries a reference: a credential goes in env, never on the command line"]
    assert CommandWaker.problems({"argv": "agent --batch"}) == ["argv is a list of words (no shell)"]


def test_a_literal_secret_in_a_wakers_env_is_refused_when_the_file_is_read():
    with pytest.raises(SessionError, match="session.waker.config.env.API_TOKEN"):
        _session({"type": "command", "config": {"argv": ["a"], "env": {"API_TOKEN": "written-out"}}})


async def test_a_command_that_fails_or_hangs_is_retried_not_lost(tmp_path):
    s = _session({"type": "command", "config": {"argv": ["x"]}}, tmp_path)
    with pytest.raises(Retry, match="exited 3"):
        await CommandWaker({"argv": _script(tmp_path, "bad", "import sys; sys.exit(3)")}, s).wake(_wake())
    with pytest.raises(Retry, match="did not finish"):
        await CommandWaker({"argv": _script(tmp_path, "slow", "import time; time.sleep(5)"), "timeout": 0.5}, s).wake(_wake())
    with pytest.raises(Retry, match="could not start"):
        await CommandWaker({"argv": [str(tmp_path / "missing-binary")]}, s).wake(_wake())


# ---- claude-code -------------------------------------------------------------------------------------------------

async def test_claude_code_sends_the_peer_message_where_the_session_is_up(tmp_path):
    pid = tmp_path / "pid"
    pid.write_text(str(os.getpid()))
    peer, resume = tmp_path / "peer.json", tmp_path / "resume.json"
    cfg = {"session": "sess-7", "up": {"pidfile": str(pid)},
           "peer_command": _script(tmp_path, "peer", RECORDER) + [str(peer)],
           "resume_command": _script(tmp_path, "resume", RECORDER) + [str(resume), "{session}"]}
    s = _session({"type": "claude-code", "config": cfg}, tmp_path)
    await ClaudeCodeWaker(cfg, s).wake(_wake())
    assert peer.exists() and not resume.exists()
    assert "@session-test look" in json.loads(peer.read_text())["stdin"]


async def test_claude_code_resumes_the_session_where_it_is_down(tmp_path):
    peer, resume = tmp_path / "peer.json", tmp_path / "resume.json"
    resume_script = _script(tmp_path, "resume", "import json, os, sys\nopen(sys.argv[1], 'w').write(json.dumps({'argv': sys.argv[2:], 'stdin': sys.stdin.read()}))\n")
    cfg = {"session": "sess-7", "up": {"pidfile": str(tmp_path / "no-such-pid")},
           "peer_command": _script(tmp_path, "peer", RECORDER) + [str(peer)],
           "resume_command": resume_script + [str(resume), "--resume", "{session}"]}
    s = _session({"type": "claude-code", "config": cfg}, tmp_path)
    await ClaudeCodeWaker(cfg, s).wake(_wake())
    got = json.loads(resume.read_text())
    assert not peer.exists() and got["argv"] == ["--resume", "sess-7"] and "[room-a #2201]" in got["stdin"]


def test_claude_codes_config_is_checked():
    assert ClaudeCodeWaker.problems({}) == ["session names the Claude Code session to wake"]
    assert ClaudeCodeWaker.problems({"session": "s", "up": {"port": 1}}) == ["up is {socket: path} or {pidfile: path}"]


# ---- webhook -----------------------------------------------------------------------------------------------------

async def test_the_webhook_posts_a_signature_its_receiver_verifies(monkeypatch):
    monkeypatch.setenv("HOOK_KEY", "hmac-key-from-env")
    got = {}

    def receiver(req: httpx.Request) -> httpx.Response:
        got["ok"] = verify("hmac-key-from-env", req.headers["x-tp-chat-timestamp"], req.content,
                           req.headers["x-tp-chat-signature"])
        got["wake"], got["body"] = req.headers["x-tp-chat-wake-id"], json.loads(req.content)
        return httpx.Response(204)
    cfg = {"url": "https://agent.example.test/wake", "secret": "env:HOOK_KEY"}
    w = WebhookWaker(cfg, _session({"type": "webhook", "config": cfg}))
    w.transport = httpx.MockTransport(receiver)
    await w.wake(_wake("w-9"))
    assert got["ok"] and got["wake"] == "w-9" and got["body"]["lines"][0]["seq"] == 3


async def test_the_webhook_follows_no_redirect_and_retries_a_refusal(monkeypatch):
    monkeypatch.setenv("HOOK_KEY", "k")
    cfg = {"url": "https://agent.example.test/wake", "secret": "env:HOOK_KEY"}
    w = WebhookWaker(cfg, _session({"type": "webhook", "config": cfg}))
    w.transport = httpx.MockTransport(lambda r: httpx.Response(302, headers={"location": "https://elsewhere.test/"}))
    with pytest.raises(Retry, match="HTTP 302"):
        await w.wake(_wake())
    w.transport = httpx.MockTransport(lambda r: httpx.Response(500))
    with pytest.raises(Retry, match="HTTP 500"):
        await w.wake(_wake())


def test_the_webhooks_config_is_checked():
    assert "url must be https (plain http only to a loopback host)" in WebhookWaker.problems(
        {"url": "http://agent.example.test/w", "secret": "env:K"})
    assert WebhookWaker.problems({"url": "http://127.0.0.1:9/w", "secret": "env:K"}) == []
    assert "secret names the signing key by reference (env:NAME or file:/path)" in WebhookWaker.problems(
        {"url": "https://a.test/w", "secret": "plain"})
    assert "headers carry no credential (the signature is the authentication)" in WebhookWaker.problems(
        {"url": "https://a.test/w", "secret": "env:K", "headers": {"Authorization": "Bearer x"}})


def test_verify_refuses_another_body_another_key_and_an_old_wake():
    body, ts = b'{"wake_id":"w"}', 1_800_000_000
    sig = sign("k", ts, body)
    assert verify("k", ts, body, sig, now=ts + 10)
    assert not verify("k", ts, body + b" ", sig, now=ts)
    assert not verify("other", ts, body, sig, now=ts)
    assert not verify("k", ts, body, sig, now=ts + 301)


# ---- the commands ------------------------------------------------------------------------------------------------

class FakeMcp:
    def __init__(self, for_echo: bool = True):
        self.calls: List[Dict[str, Any]] = []
        self.for_echo = for_echo

    def handler(self, req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/v1/auth/agent/token":
            return httpx.Response(200, json={"access_token": "agent-jwt", "expires_in": 900})
        if req.url.path == "/api/v1/chat/sync":
            body = {"messages": [], "next_cursor": "c"}
            if self.for_echo:
                body["for"] = "me"
            return httpx.Response(200, json=body)
        if req.url.path == "/mcp/rpc":
            assert req.headers["authorization"] == "Bearer agent-jwt"
            j = json.loads(req.content)
            self.calls.append(j["params"] if j["method"] == "tools/call" else {"method": j["method"]})
            if j["method"] == "tools/list":
                return httpx.Response(200, json={"jsonrpc": "2.0", "id": j["id"], "result": {"tools": [{"name": "a"}, {"name": "b"}]}})
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": j["id"],
                                             "result": {"structuredContent": {"ok": True, "seq": 12}, "isError": False}})
        return httpx.Response(404)


@pytest.fixture
def session_file(tmp_path, monkeypatch):
    monkeypatch.setenv("TP_CHAT_CLIENT_ID", "cid")
    monkeypatch.setenv("TP_CHAT_CLIENT_SECRET", "csecret")
    p = tmp_path / "session.yaml"
    p.write_text(yaml.safe_dump({"version": 1, "name": "session-test", "registry": REG,
                                 "agent": {"client_id": "env:TP_CHAT_CLIENT_ID", "client_secret": "env:TP_CHAT_CLIENT_SECRET"},
                                 "waker": {"type": "command", "config": {"argv": ["true"]}}}))
    return p


def _with(fake: FakeMcp, monkeypatch):
    monkeypatch.setattr(cli, "TRANSPORT", httpx.MockTransport(fake.handler))


def test_send_read_ask_consume_and_inbox_call_the_registrys_tools(session_file, tmp_path, monkeypatch, capsys):
    fake = FakeMcp()
    _with(fake, monkeypatch)
    art = tmp_path / "runner.sh"
    art.write_text("echo act\n")
    room = f"room:room-a@{REG}"
    assert cli.main(["send", room, "hello", "-s", str(session_file)]) == 0
    assert cli.main(["read", "room-a", "--limit", "5", "-s", str(session_file)]) == 0
    assert cli.main(["ask", room, "Publish it", "--file", str(art), "--production", "-s", str(session_file)]) == 0
    assert cli.main(["consume", "apr_1", "--file", str(art), "--act", "Publish it", "-s", str(session_file)]) == 0
    assert cli.main(["inbox", "-s", str(session_file)]) == 0
    names = [c["name"] for c in fake.calls]
    assert names == ["theprotocol_sendChatMessage", "theprotocol_readThread", "theprotocol_requestChatApproval",
                     "theprotocol_consumeChatApproval", "theprotocol_getChatInbox"]
    send, ask, consume = fake.calls[0]["arguments"], fake.calls[2]["arguments"], fake.calls[3]["arguments"]
    assert send["conversation_id"] == "room-a" and send["body"] == "hello" and send["client_ref"]
    import hashlib
    sha = hashlib.sha256(art.read_bytes()).hexdigest()
    assert ask["artifact_sha256"] == sha and ask["production_impact"] is True and ask["conversation_id"] == "room-a"
    assert consume == {"approval_id": "apr_1", "act_label": "Publish it", "act_sha256": sha, "production": True}
    assert "csecret" not in capsys.readouterr().out


def test_consume_refuses_an_act_label_the_registry_would_cut_before_any_call(session_file, tmp_path, monkeypatch):
    fake = FakeMcp()
    _with(fake, monkeypatch)
    art = tmp_path / "a"
    art.write_text("x")
    assert cli.main(["consume", "apr_1", "--file", str(art), "--act", "x" * 201, "-s", str(session_file)]) == 2
    assert fake.calls == []


def test_doctor_reads_the_file_the_token_the_wait_and_the_tools(session_file, monkeypatch, capsys):
    _with(FakeMcp(), monkeypatch)
    assert cli.main(["doctor", "-s", str(session_file)]) == 0
    checks = json.loads(capsys.readouterr().out)
    assert [c["ok"] for c in checks] == [True] * len(checks) and len(checks) >= 6
    _with(FakeMcp(for_echo=False), monkeypatch)
    assert cli.main(["doctor", "-s", str(session_file)]) == 1
    bad = [c for c in json.loads(capsys.readouterr().out) if not c["ok"]]
    assert bad and "for=me" in bad[0]["detail"]


def test_init_writes_references_never_values_and_an_invite_needs_its_registry(tmp_path, capsys):
    out = tmp_path / "session.yaml"
    assert cli.main(["init", "--name", "session-x", "--registry", REG, "--waker", "webhook", "--out", str(out)]) == 0
    doc = yaml.safe_load(out.read_text())
    assert doc["agent"]["client_secret"].startswith(("env:", "file:")) and doc["waker"]["type"] == "webhook"
    assert oct(os.stat(out).st_mode & 0o777) == "0o600"
    parse(doc)
    assert cli.main(["init", "--name", "session-x", "--registry", REG, "--out", str(out)]) == 2
    # 77-SI: an invite of the form the registry hands out ("inv_" and 43 URL-safe characters) needs --registry, refused before any call
    assert cli.main(["init", "--invite", "inv_" + "A" * 43, "--out", str(tmp_path / "other.yaml")]) == 2
    assert "--registry" in capsys.readouterr().err and not (tmp_path / "other.yaml").exists()
