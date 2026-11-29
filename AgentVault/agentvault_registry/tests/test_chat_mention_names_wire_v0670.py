"""V0670 70-C10 (Guild gwo_85ae7d22580560cbd28522cb): a copied line marks its mentions as written: the wire carries each mention's name beside its key.

The host resolves a line's mentions right (an agent by its card name, a person by handle) and stores each with the name as written (`token`). The wire carried keys only,
and the copy stored token = the key's id: a DID for an agent, the handle for a person, so the console (which marks a mention by its token in the body) never marked an agent's
mention on a copy, and a person's only where the name written equalled the handle. Now `message.mention_names` ({wire key: name as written}) rides beside `message.mentions`
(the keys list is unchanged, so an older copy still reads a newer host); the copy stores the name as the token. A keys-only delivery (an older host) still reads, marking
nothing a wrong word: the token stays the id. A name for a key the line does not list, a name that is not text or is too long, is ignored.
Over real (SQLite) rows, the host's half and the copy's. Red before: `fed.mention_names_wire` did not exist and a delivery's names were dropped.
"""
from __future__ import annotations

import asyncio
import types

from agentvault_registry import models
from agentvault_registry.services import chat_federation as fed
from agentvault_registry.services import chat_mentions as cm
from tests.test_chat_room_names_doors_b2 import B, HOST, OURS, SZ_C, envelope, mirror  # noqa: F401  (the copy's harness and fixture)


def run(coro):
    return asyncio.run(coro)


def _names(out):
    return {m["key"]: m["token"] for m in out["mentions"]}


def test_the_host_states_the_name_as_written_beside_each_key(mirror, monkeypatch):
    async def _wire(db, ptype, pid):
        return "ada" if ptype == "developer" else str(pid)
    monkeypatch.setattr(fed, "local_wire_id", _wire)
    msg = types.SimpleNamespace(mentions=[
        {"key": "dev:5", "ptype": "developer", "developer_id": 5, "token": "Commander"},
        {"key": f"rem:{SZ_C}", "ptype": "remote", "token": "session-code-sz"},
        {"key": "agt:did:theprotocol:b.example:x", "ptype": "agent", "agent_did": "did:theprotocol:b.example:X", "token": "session-lead"}])
    keys = run(fed.mentions_wire(mirror, msg))
    assert keys == [f"ada@{B}", SZ_C, f"did:theprotocol:b.example:x@{B}"], "the keys list is exactly what an older copy reads"
    assert run(fed.mention_names_wire(mirror, msg)) == {f"ada@{B}": "Commander", SZ_C: "session-code-sz", f"did:theprotocol:b.example:x@{B}": "session-lead"}


def test_a_mention_without_a_name_states_none_and_the_list_stays_aligned(mirror, monkeypatch):
    async def _wire(db, ptype, pid):
        return "ada"
    monkeypatch.setattr(fed, "local_wire_id", _wire)
    msg = types.SimpleNamespace(mentions=[{"key": "dev:5", "ptype": "developer", "developer_id": 5}, {"key": f"rem:{SZ_C}", "ptype": "remote", "token": ""}])
    assert run(fed.mention_names_wire(mirror, msg)) == {}
    assert run(fed.mentions_wire(mirror, msg)) == [f"ada@{B}", SZ_C]


def test_the_outgoing_message_carries_the_names_beside_the_keys():
    import inspect
    src = inspect.getsource(fed)
    assert 'payload["message"]["mention_names"] = await mention_names_wire(db, msg)' in src
    assert 'payload["message"]["mentions"] = await mentions_wire(db, msg)' in src


def test_the_copy_stores_each_name_as_written_for_an_agent_and_a_person(mirror):
    names = {OURS: "Ada", SZ_C: "session-code-sz"}
    out = run(fed.receive_delivery(mirror, envelope_with(names, mentions=[OURS, SZ_C]), HOST))
    assert _names(out) == {"dev:5": "Ada", f"rem:{SZ_C}": "session-code-sz"}
    stored = mirror.sync.query(models.ChatMessage).filter_by(id=out["message_id"]).one()
    assert {m["key"]: m["token"] for m in stored.mentions} == {"dev:5": "Ada", f"rem:{SZ_C}": "session-code-sz"}


def test_both_mentions_of_a_line_are_marked_in_its_body_as_the_console_marks_them(mirror):
    """The console marks a mention by its token in the body (ChatMessageBody): the stored tokens are the words the host marked."""
    names = {OURS: "Ada", SZ_C: "session-code-sz"}
    out = run(fed.receive_delivery(mirror, envelope_with(names, mentions=[OURS, SZ_C], body="@Ada and @session-code-sz please read"), HOST))
    body = "@Ada and @session-code-sz please read"
    tokens = [m["token"] for m in out["mentions"]]
    assert all(f"@{t}" in body for t in tokens) and len(tokens) == 2
    # and the same line from an older host (keys only): the tokens are the ids, so NOT the words written; marked nowhere, never a wrong word
    old = run(fed.receive_delivery(mirror, envelope(2, mentions=[OURS, SZ_C]), HOST))
    assert all(f"@{m['token']}" not in body for m in old["mentions"])


def test_a_keys_only_delivery_from_an_older_host_still_reads_as_before(mirror):
    out = run(fed.receive_delivery(mirror, envelope(1, mentions=[OURS, SZ_C, "garbage"]), HOST))
    assert [m["key"] for m in out["mentions"]] == ["dev:5", f"rem:{SZ_C}"]


def test_a_name_for_a_key_the_line_does_not_list_or_that_is_not_text_is_ignored(mirror):
    names = {OURS: 17, SZ_C: "x" * (cm.ALIAS_MAX + 1), f"someone@{B}": "Stranger", "garbage": "Nobody"}
    out = run(fed.receive_delivery(mirror, envelope_with(names, mentions=[OURS, SZ_C]), HOST))
    toks = {m["key"]: m["token"] for m in out["mentions"]}
    assert "Stranger" not in toks.values() and "Nobody" not in toks.values()
    assert toks["dev:5"] != 17 and not any(isinstance(t, int) for t in toks.values())
    assert toks[f"rem:{SZ_C}"] == SZ_C.split("@")[0], "an over-long name is not a name: the id stays"


def test_a_name_two_members_share_marks_only_the_member_the_host_resolved(mirror):
    """The host resolved @Scout to one of two members called Scout: its wire lists that one key, so the copy stores that one."""
    other = f"did:theprotocol:c.example:ffff0000@{C_BASE}"
    out = run(fed.receive_delivery(mirror, envelope_with({SZ_C: "Scout"}, mentions=[SZ_C]), HOST))
    assert [m["key"] for m in out["mentions"]] == [f"rem:{SZ_C}"] and out["mentions"][0]["token"] == "Scout"
    assert other not in str(out["mentions"])


C_BASE = "https://c.example"


def envelope_with(names, *, mentions, body=None):
    env = envelope(1, mentions=mentions)
    env["message"]["mention_names"] = names
    if body is not None:
        env["message"]["body"] = body
    return env
