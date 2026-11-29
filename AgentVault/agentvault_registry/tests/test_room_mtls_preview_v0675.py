"""V0675 backlog order gwo_97290162c6b5e8a368ac946a (his report at work seq 580: "our chat settings needs mtls setting for the room in the fe too"): the room's settings say what
turning the agent mTLS rule on would do BEFORE it is turned on. The room's detail (rooms.room_info) now carries `mtls_rule` on the host:
  - for every seated member: `refusal`, the sentence an agent without an active identity reads (one source, chat_service.mtls_refusal, never retyped in the console);
  - for the OWNER while the rule is off: `would_hold` (the agents of this registry in the room that have no active identity, by name) and `remote_agents` (how many agents
    of other registries are in the room: each one's home is asked when the rule goes on, and the ones it does not vouch for are held, as the act's line then names).
People are never asked and never listed. A copy on another registry carries none (its host decides).
Over the same real (SQLite) rows as test_room_agent_mtls_c4.py, whose harness this reuses.
"""
from __future__ import annotations

from agentvault_registry.services import chat_rooms as rooms
from agentvault_registry.services import chat_service as cs
from tests.test_room_agent_mtls_c4 import (A_OFF, A_ON, A_REV, OFF, ON, OWNER, PERSON, REV, SZ, _room, _seat, host, run)  # noqa: F401


def _rule(d, rid, actor=OWNER):
    return run(rooms.room_info(d, actor, rid)).get("mtls_rule")


def test_the_owner_sees_which_agents_the_rule_would_hold_before_it_is_on(host):
    rid = _room(host)
    for a in (A_ON, A_OFF, A_REV):
        _seat(host, rid, a)
    _seat(host, rid, PERSON)
    _seat(host, rid, remote=SZ)
    info = run(rooms.room_info(host, OWNER, rid))
    rule = info["mtls_rule"]
    assert rule["refusal"] == cs.mtls_refusal(None)
    names = {m["pid"]: m["name"] for m in info["members"]}              # the name the member list itself shows for each seat
    assert sorted(rule["would_hold"]) == sorted([names[OFF], names[REV]])   # the enrolled agent and the person are not held
    assert names[ON] not in rule["would_hold"] and len(rule["would_hold"]) == 2
    assert rule["remote_agents"] == 1


def test_every_seated_member_reads_the_sentence_and_only_the_owner_the_preview(host):
    rid = _room(host)
    _seat(host, rid, PERSON)
    _seat(host, rid, A_OFF)
    rule = _rule(host, rid, PERSON)
    assert rule == {"refusal": cs.mtls_refusal(None)}                  # no list for a member: the owner decides, the member reads the sentence


def test_once_the_rule_is_on_the_preview_is_gone_and_the_sentence_stays(host):
    rid = _room(host)
    _seat(host, rid, A_ON)
    _seat(host, rid, A_OFF)
    run(rooms.room_action(host, rid, OWNER, "mtls", value="on"))
    rule = _rule(host, rid)
    assert rule == {"refusal": cs.mtls_refusal(None)}                  # the members' own rows now carry each agent's state


def test_an_empty_room_has_nothing_to_hold(host):
    rid = _room(host)
    rule = _rule(host, rid)
    assert rule["would_hold"] == [] and rule["remote_agents"] == 0


def test_a_copy_on_another_registry_carries_no_rule_block(host):
    rid = _room(host)
    conv = host.sync.query(cs.Conversation if hasattr(cs, "Conversation") else __import__("agentvault_registry.models", fromlist=["Conversation"]).Conversation).filter_by(id=rid).one()
    conv.host_registry = "https://a.example"
    host.sync.commit()
    info = run(rooms.room_info(host, OWNER, rid))
    assert "mtls_rule" not in info or info["mtls_rule"] is None
