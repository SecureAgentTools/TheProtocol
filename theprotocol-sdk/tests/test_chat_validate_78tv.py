"""V0678 78-TV (session-volume's find at the runner's first use, work room seq 2552): `tp-chat validate` passed a session.yaml that
`run` then refused, and a `file:/path#KEY` reference could not read our agents' credential files, which are JSON.

1. validate resolves every reference the way run will (the two credentials at start, a waker's own at each wake) and refuses what
   would not resolve, naming the path, the reference and why. It prints no value, refused or accepted.
2. `file:/path#KEY` reads a JSON object's key as well as a KEY=value line: the file's own form decides.
Nothing reaches a network.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

import pytest

pytest.importorskip("jsonschema")
yaml = pytest.importorskip("yaml")

from theprotocol.chat import cli, parse
from theprotocol.chat.spec import SessionError
from theprotocol.proxy.spec import SpecError, resolve

REG = "https://eu.example.test"
SECRET = "s3cr3t-value-never-printed"


def _doc(agent: Dict[str, str] = None, waker: Dict[str, Any] = None) -> Dict[str, Any]:
    return {"version": 1, "name": "session-test", "registry": REG,
            "agent": {"agent_did": "did:theprotocol:t", **(agent or {"client_id": "env:TP_CHAT_CLIENT_ID",
                                                                     "client_secret": "env:TP_CHAT_CLIENT_SECRET"})},
            "waker": waker or {"type": "command", "config": {"argv": ["true"]}}}


def _write(tmp_path: Path, doc: Dict[str, Any]) -> Path:
    p = tmp_path / "session.yaml"
    p.write_text(yaml.safe_dump(doc))
    return p


@pytest.fixture
def creds_env(monkeypatch):
    monkeypatch.setenv("TP_CHAT_CLIENT_ID", "cid-1")
    monkeypatch.setenv("TP_CHAT_CLIENT_SECRET", SECRET)


# ---- 1: validate refuses what run would refuse ----------------------------------------------------------------------------

def test_validate_refuses_a_credential_reference_that_does_not_resolve_and_names_it(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TP_CHAT_CLIENT_ID", "cid-1")
    monkeypatch.delenv("TP_CHAT_CLIENT_SECRET", raising=False)
    assert cli.main(["validate", str(_write(tmp_path, _doc()))]) == 2
    err = capsys.readouterr().err
    assert "session.agent.client_secret (env:TP_CHAT_CLIENT_SECRET)" in err and "is not set" in err
    assert "session.agent.client_id" not in err            # the one that resolves is not named
    assert "cid-1" not in err


def test_run_refuses_the_same_session_at_start(tmp_path, monkeypatch):
    """The control: what validate now refuses, run refused already (the credentials are read at start)."""
    monkeypatch.delenv("TP_CHAT_CLIENT_SECRET", raising=False)
    monkeypatch.setenv("TP_CHAT_CLIENT_ID", "cid-1")
    s = parse(_doc(), base=tmp_path)
    with pytest.raises(SessionError, match="TP_CHAT_CLIENT_SECRET is not set"):
        s.credentials()


def test_validate_names_every_reference_that_fails_a_missing_file_and_a_missing_key(tmp_path, capsys):
    (tmp_path / "creds.env").write_text("CLIENT_ID=cid-1\n")
    doc = _doc(agent={"client_id": "file:creds.env#CLIENT_ID", "client_secret": "file:creds.env#CLIENT_SECRET"},
               waker={"type": "webhook", "config": {"url": "https://agent.example.test/wake", "secret": "file:nowhere.key"}})
    assert cli.main(["validate", str(_write(tmp_path, doc))]) == 2
    err = capsys.readouterr().err
    assert "session.agent.client_secret (file:creds.env#CLIENT_SECRET)" in err and "no line CLIENT_SECRET=" in err
    assert "session.waker.config.secret (file:nowhere.key)" in err and "cannot be read" in err
    assert "cid-1" not in err


def test_validate_refuses_a_wakers_env_reference_the_wake_would_not_resolve(tmp_path, creds_env, monkeypatch, capsys):
    monkeypatch.delenv("MY_AGENT_KEY", raising=False)
    doc = _doc(waker={"type": "command", "config": {"argv": ["true"], "env": {"MY_AGENT_KEY": "env:MY_AGENT_KEY",
                                                                              "PLAIN": "env-looking-not"}}})
    assert cli.main(["validate", str(_write(tmp_path, doc))]) == 2
    err = capsys.readouterr().err
    assert "session.waker.config.env.MY_AGENT_KEY (env:MY_AGENT_KEY)" in err and "is not set" in err
    assert "PLAIN" not in err                               # a plain value is not a reference
    assert SECRET not in err


def test_validate_accepts_when_every_reference_resolves_and_prints_no_value(tmp_path, creds_env, monkeypatch, capsys):
    monkeypatch.setenv("MY_AGENT_KEY", "agent-key-value")
    (tmp_path / "hook.key").write_text("hook-signing-key\n")
    for waker in ({"type": "command", "config": {"argv": ["true"], "env": {"MY_AGENT_KEY": "env:MY_AGENT_KEY"}}},
                  {"type": "webhook", "config": {"url": "https://agent.example.test/wake", "secret": "file:hook.key"}}):
        assert cli.main(["validate", str(_write(tmp_path, _doc(waker=waker)))]) == 0, capsys.readouterr().err
        out, err = capsys.readouterr()
        doc = json.loads(out)
        assert doc["valid"] is True and doc["references"] == 3
        for value in (SECRET, "cid-1", "agent-key-value", "hook-signing-key"):
            assert value not in out + err


# ---- 2: file:/path#KEY reads a JSON object's key -------------------------------------------------------------------------

def test_a_file_reference_reads_a_json_objects_key(tmp_path):
    (tmp_path / "agent.secret.json").write_text(json.dumps({"agent_did": "did:theprotocol:t", "client_id": "cid-1",
                                                            "client_secret": SECRET, "port": 8000}, indent=1))
    assert resolve("file:agent.secret.json#client_secret", base=tmp_path) == SECRET
    assert resolve("file:agent.secret.json#client_id", base=tmp_path) == "cid-1"
    assert resolve("file:agent.secret.json#port", base=tmp_path) == "8000"


def test_a_json_file_without_the_key_or_with_no_text_there_is_refused_by_name(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps({"client_id": "cid-1", "nested": {"x": 1}, "on": True, "none": None}))
    with pytest.raises(SpecError, match="has no key client_secret"):
        resolve("file:a.json#client_secret", base=tmp_path)
    for key in ("nested", "on", "none"):
        with pytest.raises(SpecError, match=f"key {key} holds no text"):
            resolve(f"file:a.json#{key}", base=tmp_path)


def test_a_dotenv_file_still_reads_its_line(tmp_path):
    (tmp_path / ".env.secret").write_text("# the starter's file\nCLIENT_SECRET=from-dotenv\n")
    assert resolve("file:.env.secret#CLIENT_SECRET", base=tmp_path) == "from-dotenv"
    with pytest.raises(SpecError, match="no line NOPE="):
        resolve("file:.env.secret#NOPE", base=tmp_path)


def test_validate_and_run_take_a_json_credentials_file_without_a_launcher(tmp_path, capsys):
    """The runner's first use: session.yaml naming the agent's own JSON credentials file."""
    (tmp_path / "agent.secret.json").write_text(json.dumps({"client_id": "cid-1", "client_secret": SECRET}))
    doc = _doc(agent={"client_id": "file:agent.secret.json#client_id", "client_secret": "file:agent.secret.json#client_secret"})
    assert cli.main(["validate", str(_write(tmp_path, doc))]) == 0
    out, err = capsys.readouterr()
    assert json.loads(out)["valid"] is True and SECRET not in out + err
    assert parse(doc, base=tmp_path).credentials({}) == ("cid-1", SECRET)
