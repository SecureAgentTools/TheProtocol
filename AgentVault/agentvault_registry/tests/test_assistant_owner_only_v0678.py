"""V0678 77-AI: the personal Claude bridge answers its OWNER's account alone, not every administrator.

The bridge rides one person's own Claude subscription; an administrator's login can be held by others (a frame admin's is held by
the sessions), so "admin-only" was not "his alone". COMMANDER_AI_BRIDGE_OWNER_ID names the one developer it answers on a registry
(the id differs per frame); switched on with none named it answers nobody. One rule (services/assistant_bridge.owner_refusal),
asked by the three callers: the status read (the door shows for the owner only), /assistant/ask and the in-chat /assist (its cases
are in test_chat_assistant_v0654.py). Cases marked BASE fail on V0677's cut (cd7bac01b); test_control_* pass on both.
"""
from __future__ import annotations

import asyncio
import importlib
import types

import pytest
from fastapi import HTTPException

ab = importlib.import_module("agentvault_registry.services.assistant_bridge")
assistant = importlib.import_module("agentvault_registry.routers.assistant")

HIM = types.SimpleNamespace(id=6, is_admin=True, email="owner@test.invalid")
FRAME_ADMIN = types.SimpleNamespace(id=2, is_admin=True, email="frame-admin@test.invalid")
MEMBER = types.SimpleNamespace(id=7, is_admin=False, email="member@test.invalid")
OWNER_ENV = "COMMANDER_AI_BRIDGE_OWNER_ID"


def _run(coro):
    return asyncio.run(coro)



def _stop():
    raise HTTPException(418, "past the gate: the bridge's address was read")


@pytest.fixture
def bridge_on(monkeypatch):
    monkeypatch.setattr(assistant, "_flag_on", lambda: True)
    monkeypatch.setattr(assistant, "_bridge_url", lambda: _stop())
    monkeypatch.setenv(OWNER_ENV, "6")
    return monkeypatch


def _ask(dev):
    with pytest.raises(HTTPException) as e:
        _run(assistant.assistant_ask(None, {"prompt": "what needs me today?"}, current_developer=dev, db=None))
    return e.value


def test_the_owner_value_is_one_positive_developer_id_or_nobody(monkeypatch):
    # BASE: no owner rule
    for raw, want in (("6", 6), (" 12 ", 12), ("", None), ("0", None), ("-3", None), ("six", None), ("6,7", None)):
        monkeypatch.setenv(OWNER_ENV, raw)
        assert ab.owner_id() == want, raw
    monkeypatch.delenv(OWNER_ENV, raising=False)
    assert ab.owner_id() is None


def test_his_account_gets_past_the_gate(bridge_on):
    # BASE: no owner rule (on the cut his account passes too, so this is the control of the next case)
    assert _ask(HIM).status_code == 418


def test_another_administrator_is_refused_by_name(bridge_on):
    # BASE: any administrator reaches the bridge
    e = _ask(FRAME_ADMIN)
    assert e.status_code == 403 and "answers only its owner's account, not every administrator" in e.detail


def test_switched_on_with_no_owner_named_it_answers_nobody(bridge_on):
    # BASE: any administrator reaches the bridge
    bridge_on.delenv(OWNER_ENV, raising=False)
    for dev in (HIM, FRAME_ADMIN):
        e = _ask(dev)
        assert e.status_code == 503 and "names no owner" in e.detail


def test_the_refusal_never_says_whose_account_it_answers(bridge_on):
    # BASE: no owner rule
    e = _ask(FRAME_ADMIN)
    assert e.status_code == 403 and "6" not in e.detail and "owner@" not in e.detail


def test_control_a_member_who_is_no_administrator_is_refused_as_before(bridge_on):
    e = _ask(MEMBER)
    assert e.status_code == 403 and "admin-only" in e.detail


def test_the_door_shows_for_the_owner_alone(monkeypatch):
    # BASE: every administrator sees the bridge enabled
    monkeypatch.setattr(assistant, "_flag_on", lambda: True)
    monkeypatch.setattr(assistant, "_bridge_url", lambda: "http://bridge.test:8787")
    monkeypatch.setenv(OWNER_ENV, "6")
    seen = {d.id: _run(assistant.assistant_status(current_developer=d))["bridge"] for d in (HIM, FRAME_ADMIN, MEMBER)}
    assert [seen[i]["enabled"] for i in (6, 2, 7)] == [True, False, False]
    assert seen[6]["owner_only"] is True
    monkeypatch.delenv(OWNER_ENV, raising=False)
    assert _run(assistant.assistant_status(current_developer=HIM))["bridge"]["enabled"] is False


def test_control_switched_off_the_door_is_closed_for_everyone(monkeypatch):
    monkeypatch.setattr(assistant, "_flag_on", lambda: False)
    monkeypatch.setenv(OWNER_ENV, "6")
    assert _run(assistant.assistant_status(current_developer=HIM))["bridge"]["enabled"] is False
    with pytest.raises(HTTPException) as e:
        _run(assistant.assistant_ask(None, {"prompt": "x"}, current_developer=HIM, db=None))
    assert e.value.status_code == 404
