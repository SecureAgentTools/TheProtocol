"""77-L7 (DESIGN_2026-11-25_CHAT_LINK.md, part L7; session-lead's word, work room 2565): the room rule "no secrets".

While a room's rule is on, its host refuses a line or an edit whose text is shaped like a credential (the chat link's shapes), with
422, before anything is written, and logs only that it refused. Judged in organization rooms and rooms on their host; a copy shows
the host's rule and does not judge. On for every room made from V0678 on; one that existed before keeps it off until its owner, signed
in, switches it on. The samples are built here at run time, so no file of the repository carries one. Cases marked BASE fail on
77-L5's branch (cf79dbc14); test_control_* pass on both.
"""
from __future__ import annotations

import logging
import pathlib
import types

import pytest

from agentvault_registry import models
from agentvault_registry.services import chat_service as cs
from tests._sqlite_db import sqlite_db

KEY = "avreg" + "_" + "Ab3" * 6
JWT = "ey" + "J" + "a" * 20 + "." + "b" * 20 + ".sig"
PASSWORD = "pass" + "word" + "=" + "hunter22x"
SAMPLES = [KEY, JWT, PASSWORD, "-----BEGIN RSA " + "PRIVATE KEY-----", "apt" + "_" + "0f" * 10]


def _conv(kind="org", on=True, host=None):
    return types.SimpleNamespace(id="c1", kind=kind, no_secrets=on, host_registry=host, archived_at=None, org_id="o1",
                                 created_by_ptype="developer", created_by_id="4")


# ─────────────────────────────── the shapes and who judges ───────────────────────────────

@pytest.mark.parametrize("sample", SAMPLES)
def test_each_shape_the_link_screens_is_a_secret_here_too(sample):
    # BASE: no module
    from agentvault_registry.services.chat_secrets import looks_like_a_secret
    assert looks_like_a_secret(f"here it is: {sample} thanks")


def test_ordinary_room_text_is_no_secret():
    # BASE: no module
    from agentvault_registry.services.chat_secrets import looks_like_a_secret
    for text in ("the password rotation is tomorrow", "see the key file under /root (a reference)", "apr_ab12 approved",
                 "eyJ alone is no token", None, ""):
        assert not looks_like_a_secret(text)


def test_the_host_of_an_org_room_or_a_room_judges_a_copy_and_a_pair_do_not():
    # BASE: no module
    from agentvault_registry.services.chat_secrets import judges
    assert judges(_conv("org")) and judges(_conv("room"))
    assert not judges(_conv("room", host="https://asia.example")) and not judges(_conv("dm")) and not judges(_conv(on=False))


# ─────────────────────────────── refused before anything is written ───────────────────────────────

class _Db:
    def __init__(self):
        self.sql = []

    async def execute(self, stmt, params=None):
        self.sql.append(" ".join(str(stmt).split()))
        raise AssertionError("nothing may be read or written for a refused line")


async def test_a_line_shaped_like_a_credential_is_refused_before_the_seq_moves_and_the_log_never_repeats_it(monkeypatch, caplog):
    # BASE: the line is written
    async def _open(*a, **k):
        return None
    monkeypatch.setattr(cs, "room_posting_gate", _open)
    db = _Db()
    sender = cs.Actor(ptype="agent", agent_did="did:theprotocol:eu.test:a1", display_name="A1", sent_with="agent")
    caplog.set_level(logging.INFO)
    with pytest.raises(cs.ChatError) as e:
        await cs.insert_message(db, _conv(), types.SimpleNamespace(state="active"), sender, "text", f"use {KEY} now", None,
                                client_ref="ref-0001")
    assert e.value.status_code == 422 and "credential" in e.value.detail and KEY not in e.value.detail
    assert db.sql == []
    assert any("[CHAT-SECRETS] refused" in r.getMessage() for r in caplog.records)
    assert not any(KEY in r.getMessage() or "use " in r.getMessage() for r in caplog.records)


async def test_a_card_carrying_one_deep_in_its_data_is_refused_too(monkeypatch):
    # BASE: the card is written
    async def _open(*a, **k):
        return None
    monkeypatch.setattr(cs, "room_posting_gate", _open)
    sender = cs.Actor(ptype="developer", developer_id=5, display_name="Dev 5", sent_with="session")
    card = {"v": 1, "type": "progress", "data": {"title": "deploy", "state": "running",
                                         "steps": [{"label": "push", "state": "done", "note": JWT}]}}
    assert cs.validate_card(card, rail_author=False, fiat_door=cs.FIAT_DOOR_OPEN) is None      # a valid card: only the rule refuses it
    with pytest.raises(cs.ChatError) as e:
        await cs.insert_message(_Db(), _conv("room"), types.SimpleNamespace(state="active"), sender, "card", None, card,
                                client_ref="ref-0002")
    assert e.value.status_code == 422 and "credential" in e.value.detail


async def test_a_line_from_a_member_on_a_copy_is_refused_by_the_host():
    # BASE: the relayed line is written
    with pytest.raises(cs.ChatError) as e:
        await cs.insert_remote_message(_Db(), _conv("room"), types.SimpleNamespace(ptype="remote", display_name=None),
                                       "did:theprotocol:asia.test:b1@https://asia.example", "B1", "text",
                                       f"{PASSWORD}", None, client_ref="ref-0003")
    assert e.value.status_code == 422 and "credential" in e.value.detail


async def test_an_edit_cannot_bring_one_in(monkeypatch):
    # BASE: the edit is applied
    msg = types.SimpleNamespace(id="m1", kind="text", body="hello", deleted_at=None, origin_registry=None, created_at=cs.message_clock(),
                                seq=3, sender_ptype="developer", sender_id="5")
    sender = cs.Actor(ptype="developer", developer_id=5, display_name="Dev 5", sent_with="session")

    async def _target(db, cid, mid, actor):
        return _conv(), types.SimpleNamespace(state="active"), msg

    async def _revs(db, mid):
        return 0
    monkeypatch.setattr(cs, "_change_target", _target)
    monkeypatch.setattr(cs, "_edit_revs", _revs)
    monkeypatch.setattr(cs, "sender_key_of", lambda m: "dev:5")
    with pytest.raises(cs.ChatError) as e:
        await cs.edit_message(_Db(), "c1", "m1", sender, f"hello {KEY}")
    assert e.value.status_code == 422 and "credential" in e.value.detail and msg.body == "hello"


async def test_control_with_the_rule_off_the_same_line_goes_on_to_be_written(monkeypatch):
    async def _open(*a, **k):
        return None
    monkeypatch.setattr(cs, "room_posting_gate", _open)
    db = _Db()
    sender = cs.Actor(ptype="agent", agent_did="did:theprotocol:eu.test:a1", display_name="A1", sent_with="agent")
    with pytest.raises(AssertionError):                    # it reached the first statement: nothing refused it
        await cs.insert_message(db, _conv(on=False), types.SimpleNamespace(state="active"), sender, "text", f"use {KEY}", None,
                                client_ref="ref-0004")
    assert db.sql


# ─────────────────────────────── the owner's switch (real rows) ───────────────────────────────

def _db(kind="org", host=None, on=False):
    db = sqlite_db(models.Developer, models.Organization, models.OrganizationMember, models.Conversation,
                   models.ConversationParticipant)
    s = db.sync
    for i, handle in ((4, "owner"), (5, "member")):
        s.add(models.Developer(id=i, name=f"Dev {i}", email=f"d{i}@example.invalid", hashed_password="x", handle=handle))
    s.add(models.Organization(id="o1", name="Sessions", slug="sessions", owner_id=4))
    for i, role in ((4, "owner"), (5, "member")):
        s.add(models.OrganizationMember(id=f"m{i}", organization_id="o1", developer_id=i, role=role, is_active=True))
    s.add(models.Conversation(id="c1", kind=kind, org_id="o1" if kind == "org" else None, created_by_ptype="developer",
                              created_by_id="4", host_registry=host, no_secrets=on))
    for n, (dev, role) in enumerate(((4, "owner"), (5, "member"))):
        s.add(models.ConversationParticipant(id=f"p{n}", conversation_id="c1", ptype="developer", developer_id=dev,
                                             state="active", role=role))
    s.commit()
    return db


def _dev(dev_id, sent_with="session"):
    return cs.Actor(ptype="developer", developer_id=dev_id, display_name=f"Dev {dev_id}", sent_with=sent_with)


async def test_the_owner_signed_in_switches_the_rule_on_an_existing_room():
    # BASE: no switch
    from agentvault_registry.services.chat_secrets import set_rule
    db = _db(on=False)
    out = await set_rule(db, "c1", _dev(4), True)
    assert out == {"conversation_id": "c1", "no_secrets": True, "previous": False, "changed": True}
    assert (await set_rule(db, "c1", _dev(4), True))["changed"] is False


@pytest.mark.parametrize("actor,kind,host,status", [(_dev(5), "org", None, 403), (_dev(4, "api_key"), "org", None, 403),
                                                     (_dev(4), "room", "https://asia.example", 409), (_dev(4), "dm", None, 409)])
async def test_nobody_else_switches_it_and_a_copy_or_a_pair_refuses(actor, kind, host, status):
    # BASE: no switch
    from agentvault_registry.services.chat_secrets import set_rule
    with pytest.raises(cs.ChatError) as e:
        await set_rule(_db(kind=kind, host=host), "c1", actor, False)
    assert e.value.status_code == status


def test_a_new_room_starts_with_the_rule_and_the_migration_keeps_existing_rooms_off():
    # BASE: no column
    col = models.Conversation.__table__.columns["no_secrets"]
    assert col.default.arg is True and str(col.server_default.arg) == "true"
    src = (pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0289_chat_no_secrets.py").read_text()
    assert 'add_column("conversations", sa.Column("no_secrets", sa.Boolean(), nullable=False, server_default=sa.false()))' in src
    assert 'alter_column("conversations", "no_secrets", server_default=sa.true())' in src


def test_the_switch_route_takes_no_key():
    # BASE: no route
    from agentvault_registry.routers import chat
    put = next(r for r in chat.router.routes
               if getattr(r, "path", "") == "/api/v1/chat/conversations/{conversation_id}/secrets-rule" and "PUT" in r.methods)
    deps = {getattr(d.call, "__name__", "") for d in put.dependant.dependencies}
    assert "get_current_actor_for_read" in deps and "get_current_actor_for_read_or_key" not in deps
