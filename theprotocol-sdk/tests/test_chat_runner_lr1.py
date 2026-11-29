"""V0677 77-LR1: tp-chat, its store and session.yaml (design: the chat link as part of OurChat, part 2).

Against a fake registry (httpx.MockTransport): nothing here reaches a network. The design's proofs for the runner:
killed between the record and the cursor, it wakes once after the restart; a literal credential in session.yaml is
refused at load. Its contract: never take a credential as a value, never wake twice for one line, a copy never speaks
for the host (the host's line number is the key), the roster and who may decide come from the room.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List

import httpx
import pytest

pytest.importorskip("jsonschema")

from theprotocol.chat import Retry, Store, Wake, Waker, line_key, parse
from theprotocol.chat import wakers as W
from theprotocol.chat.runner import Runner, SyncNotUnderstood
from theprotocol.chat.service import metrics_text
from theprotocol.chat.spec import SessionError
from theprotocol.messenger import MessengerClient

REG = "https://eu.example.test"
ENV = {"TP_CHAT_CLIENT_ID": "cid-1", "TP_CHAT_CLIENT_SECRET": "s3cret-value-never-printed"}


def _doc(**over: Any) -> Dict[str, Any]:
    d = {"version": 1, "name": "session-test", "registry": REG,
         "agent": {"agent_did": "did:theprotocol:test", "client_id": "env:TP_CHAT_CLIENT_ID",
                   "client_secret": "env:TP_CHAT_CLIENT_SECRET"},
         "sync": {"wait": 2, "for": "me"}, "waker": {"type": "memory", "version": 1}}
    d.update(over)
    return d


class MemoryWaker(Waker):
    name = "memory"

    def __init__(self, config, session):
        super().__init__(config, session)
        self.wakes: List[Wake] = []
        self.fail_next = 0

    async def wake(self, wake: Wake) -> None:
        self.wakes.append(wake)
        if self.fail_next:
            self.fail_next -= 1
            raise Retry("not reached")


def _msg(cid: str, seq: int, body: str, host_seq: Any = None) -> Dict[str, Any]:
    m = {"conversation_id": cid, "seq": seq, "body": body, "sender_ptype": "developer", "sender_id": 6}
    if host_seq is not None:
        m["host_seq"] = host_seq
    return m


class FakeRegistry:
    """Answers the token and the sync; `answers` maps a cursor (None = no cursor) to (messages, next_cursor)."""

    def __init__(self, answers: Dict[Any, Any], echo_for: bool = True):
        self.answers, self.echo_for, self.calls = answers, echo_for, []

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        if req.url.path == "/api/v1/auth/agent/token":
            form = dict(x.split("=", 1) for x in req.content.decode().split("&"))
            if form.get("username") != "cid-1":
                return httpx.Response(401, json={"detail": "no"})
            return httpx.Response(200, json={"access_token": "agent-jwt", "expires_in": 900})
        if req.url.path == "/api/v1/chat/sync":
            assert req.headers["authorization"] == "Bearer agent-jwt"
            msgs, nxt = self.answers.get(req.url.params.get("cursor"), ([], "c-end"))
            body = {"messages": msgs, "next_cursor": nxt}
            if self.echo_for and req.url.params.get("for") == "me":
                body["for"] = "me"
            return httpx.Response(200, json=body)
        return httpx.Response(404)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)


def _runner(tmp_path: Path, reg: FakeRegistry, waker: MemoryWaker = None, **doc_over):
    s = parse(_doc(**doc_over), base=tmp_path)
    waker = waker or MemoryWaker({}, s)
    return Runner(s, waker, Store(tmp_path / "state.db"), transport=reg.transport(), environ=ENV), waker


# ---- session.yaml -----------------------------------------------------------------------------------------------

def test_a_valid_session_reads_with_its_credentials_as_references():
    s = parse(_doc())
    assert (s.name, s.registry, s.for_me, s.wait) == ("session-test", REG, True, 2)
    assert s.credentials(ENV) == ("cid-1", "s3cret-value-never-printed")
    assert "s3cret" not in repr(s)


def test_a_literal_credential_is_refused_at_load():
    with pytest.raises(SessionError) as e:
        parse(_doc(agent={"client_id": "env:TP_CHAT_CLIENT_ID", "client_secret": "abc-literal"}))
    assert "session.agent.client_secret: a credential is written out" in str(e.value)
    assert "abc-literal" not in str(e.value)
    with pytest.raises(SessionError) as e:
        parse(_doc(waker={"type": "memory", "config": {"secret": "plain-hmac-key"}}))
    assert "session.waker.config.secret" in str(e.value)


def test_the_roster_roles_and_deciders_come_from_the_room_never_from_the_file():
    for key in ("roster", "roles", "deciders"):
        with pytest.raises(SessionError) as e:
            parse(_doc(**{key: ["developer:6"]}))
        assert f"session.{key}: the roster, the roles and who may decide come from the room" in str(e.value)


def test_the_schema_refuses_a_wrong_version_and_a_wait_past_the_registrys_bound():
    with pytest.raises(SessionError):
        parse(_doc(version=2))
    with pytest.raises(SessionError):
        parse(_doc(sync={"wait": 60}))


def test_a_reference_that_cannot_be_read_says_which():
    s = parse(_doc())
    with pytest.raises(SessionError) as e:
        s.credentials({})
    assert "TP_CHAT_CLIENT_ID is not set" in str(e.value)


def test_a_file_reference_reads_one_key_of_a_dotenv_file(tmp_path):
    f = tmp_path / "creds"
    f.write_text("CLIENT_ID=cid-1\nCLIENT_SECRET=from-file\n")
    s = parse(_doc(agent={"client_id": "file:creds#CLIENT_ID", "client_secret": "file:creds#CLIENT_SECRET"}), base=tmp_path)
    assert s.credentials({}) == ("cid-1", "from-file")


# ---- the store ----------------------------------------------------------------------------------------------------

def test_a_copy_and_its_host_are_the_same_line_by_the_hosts_number(tmp_path):
    assert line_key(_msg("room-a", 7, "x", host_seq=2135)) == ("room-a", 2135)
    assert line_key(_msg("room-a", 7, "x")) == ("room-a", 7)
    st = Store(tmp_path / "s.db")
    assert st.record([_msg("room-a", 7, "x", host_seq=2135)]) == 1
    assert st.record([_msg("room-a", 9, "x again", host_seq=2135)]) == 0
    assert st.counts()["pending"] == 1
    assert oct(os.stat(tmp_path / "s.db").st_mode & 0o777) == "0o600"


def test_a_done_line_is_never_offered_again(tmp_path):
    st = Store(tmp_path / "s.db")
    st.record([_msg("r", 1, "a"), _msg("r", 2, "b")])
    wake_id, lines = st.claim()
    assert [m["seq"] for m in lines] == [1, 2]
    st.done(wake_id)
    st.record([_msg("r", 1, "a"), _msg("r", 2, "b")])
    assert st.claim() is None


def test_an_unfinished_wake_is_offered_again_under_its_own_id(tmp_path):
    st = Store(tmp_path / "s.db")
    st.record([_msg("r", 1, "a")])
    first, _ = st.claim()
    st.record([_msg("r", 2, "b")])
    again, lines = st.claim()
    assert again == first and [m["seq"] for m in lines] == [1]
    st.done(first)
    nxt, lines = st.claim()
    assert nxt != first and [m["seq"] for m in lines] == [2]


# ---- the runner ---------------------------------------------------------------------------------------------------

async def test_one_step_records_moves_the_cursor_and_wakes_once(tmp_path):
    reg = FakeRegistry({None: ([_msg("room-a", 1, "@session-test please"), _msg("room-a", 2, "and this")], "c1")})
    r, waker = _runner(tmp_path, reg)
    await r.step()
    assert len(waker.wakes) == 1 and [m["seq"] for m in waker.wakes[0].lines] == [1, 2]
    assert r.store.cursor() == "c1"
    sync = [c for c in reg.calls if c.url.path.endswith("/sync")][0]
    assert sync.url.params["for"] == "me" and sync.url.params["wait"] == "2" and "since" in sync.url.params
    assert r.metrics["wakes_total"] == 1 and r.metrics["lines_recorded_total"] == 2


async def test_killed_between_the_record_and_the_cursor_it_wakes_once_after_the_restart(tmp_path):
    batch = [_msg("room-a", 1, "first"), _msg("room-a", 2, "second")]
    reg = FakeRegistry({None: (batch, "c1"), "c1": (batch, "c2")})   # the registry may repeat a line: the key holds
    r1, w1 = _runner(tmp_path, reg)

    def killed(_value):
        raise RuntimeError("killed")
    r1.store.set_cursor = killed
    with pytest.raises(RuntimeError, match="killed"):
        await r1.sync_once()
    assert w1.wakes == [] and r1.store.cursor() is None and r1.store.counts()["pending"] == 2
    r1.store.close()

    r2, w2 = _runner(tmp_path, reg)            # the restart: the same store, no cursor, the same lines again
    await r2.step()
    await r2.step()                            # the registry repeats them after c1: nothing is woken twice
    seqs = [m["seq"] for w in w2.wakes for m in w.lines]
    assert seqs == [1, 2] and len(w2.wakes) == 1


async def test_a_wake_not_delivered_is_offered_again_with_the_same_id(tmp_path):
    reg = FakeRegistry({None: ([_msg("room-a", 1, "x")], "c1")})
    s = parse(_doc(), base=tmp_path)
    waker = MemoryWaker({}, s)
    waker.fail_next = 1
    r, _ = _runner(tmp_path, reg, waker)
    await r.step()
    assert r.metrics["wake_retries_total"] == 1 and r.store.counts()["claimed"] == 1
    await r.step()
    assert len(waker.wakes) == 2 and waker.wakes[0].wake_id == waker.wakes[1].wake_id
    assert r.store.counts()["done"] == 1


async def test_a_registry_that_did_not_apply_for_me_stops_the_runner(tmp_path):
    reg = FakeRegistry({None: ([_msg("room-a", 1, "x")], "c1")}, echo_for=False)
    r, waker = _runner(tmp_path, reg)
    with pytest.raises(SyncNotUnderstood):
        await r.step()
    assert waker.wakes == [] and r.store.counts()["pending"] == 0


async def test_rooms_named_in_the_file_narrow_what_wakes(tmp_path):
    reg = FakeRegistry({None: ([_msg("room-a", 1, "a"), _msg("room-b", 1, "b")], "c1")})
    r, waker = _runner(tmp_path, reg, rooms=[f"room:room-b@{REG}"])
    await r.step()
    assert [m["conversation_id"] for m in waker.wakes[0].lines] == ["room-b"]


async def test_the_metrics_and_health_name_no_line_and_no_credential(tmp_path):
    reg = FakeRegistry({None: ([_msg("room-a", 1, "a private line")], "c1")})
    r, _ = _runner(tmp_path, reg)
    await r.step()
    text = metrics_text(r) + json.dumps(r.health())
    assert "a private line" not in text and "s3cret" not in text and "agent-jwt" not in text
    assert 'tp_chat_lines{status="done"} 1.0' in text and "tp_chat_wakes_total 1.0" in text
    assert r.health()["status"] == "ok"


async def test_a_refused_token_is_counted_and_nothing_is_recorded(tmp_path):
    reg = FakeRegistry({None: ([_msg("room-a", 1, "x")], "c1")})
    s = parse(_doc(), base=tmp_path)
    r = Runner(s, MemoryWaker({}, s), Store(tmp_path / "state.db"), transport=reg.transport(),
               environ={"TP_CHAT_CLIENT_ID": "wrong", "TP_CHAT_CLIENT_SECRET": "x"})
    with pytest.raises(RuntimeError, match="refused the agent's token"):
        await r.step()
    assert r.metrics["token_refused_total"] == 1 and r.store.counts()["pending"] == 0


# ---- the SDK's sync and the command ------------------------------------------------------------------------------

async def test_messenger_sync_learns_cursor_wait_and_for():
    seen = []

    def h(req: httpx.Request) -> httpx.Response:
        seen.append(dict(req.url.params))
        return httpx.Response(200, json={"messages": [], "next_cursor": "n", "for": "me"})
    m = MessengerClient(REG, transport=httpx.MockTransport(h))
    await m.sync("jwt", cursor="c9", wait=40, for_="me")
    await m.sync("jwt", since_iso="2026-11-25T00:00:00+00:00")
    assert seen[0] == {"cursor": "c9", "wait": "25", "for": "me"}
    assert seen[1] == {"since": "2026-11-25T00:00:00+00:00"}


def test_tp_chat_validate_refuses_a_literal_credential_and_accepts_references(tmp_path, monkeypatch, capsys):
    import yaml
    from theprotocol.chat import cli
    monkeypatch.setitem(W.BUILTINS, "memory", f"{__name__}:MemoryWaker")
    bad = tmp_path / "bad.yaml"
    bad.write_text(yaml.safe_dump(_doc(agent={"client_id": "env:X", "client_secret": "written-out"})))
    assert cli.main(["validate", str(bad)]) == 2
    assert "written-out" not in capsys.readouterr().err
    good = tmp_path / "session.yaml"
    good.write_text(yaml.safe_dump(_doc()))
    # V0678 78-TV: validate resolves the references as run will, so the ones this session names must resolve (as run needs)
    monkeypatch.setenv("TP_CHAT_CLIENT_ID", "cid-1")
    monkeypatch.setenv("TP_CHAT_CLIENT_SECRET", "secret-1")
    assert cli.main(["validate", str(good)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["valid"] is True and out["waker"] == "memory"
    assert cli.main(["status", str(good)]) == 0
    assert json.loads(capsys.readouterr().out)["started"] is False
