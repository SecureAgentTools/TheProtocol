"""V0684 84-DA: one press of "add this device" asks the account's enrolled devices once.

A new device sends its registration again while it waits for an enrolled device's approval. A press is one
registration of one credential; its first send asks (a prompt on every enrolled device, counted toward the hourly
limit), and every later send of it is answered from that ask and asks nobody again:

* while the ask waits, it is answered as it is (also when the send names no ask, or an older one of the press);
* an enrolled device's approval is spent by the send that names it; one that came too late to be spent ends the press;
* an approval given with a code ends the press (403): a new device needs an enrolled device's fingerprint;
* an ask that lapsed ends the press (410), whatever the device's clock said; one already spent, too (409).

A new press (new options) asks as before. The route runs over a recording session that answers as Postgres does; the
press's sends are answered one at a time (tests/test_device_add_ask_limit_v0684_db.py, on a real Postgres).

RED on 5764382d3: every test but the control (each later send it answered with a NEW ask: a second prompt on every
enrolled device, counted, and left without the device that caused it).
"""
from __future__ import annotations

import datetime as dt

import pytest
from fastapi import HTTPException

from agentvault_registry import models
from agentvault_registry.services import device_enrollment as de
from agentvault_registry.services import stepup
from tests.test_device_enrolment_d6850 import (  # noqa: F401
    DEV, ENROL_WRITES, FakeDB, body_of, credential, now, options, quiet, register, run, status_of, with_device,
)


class PressDB(FakeDB):
    """The recording session, answering the read of a press's newest ask as Postgres does."""

    def __init__(self):
        super().__init__()
        self.on("AND action_ref = :r AND mandate_id IS NULL ORDER BY created_at DESC", self._newest_ask)

    def _newest_ask(self, s, p):
        mine = [o for o in self.added if isinstance(o, models.LiabilityChallenge) and o.developer_id == p.get("d")
                and o.action_type == p.get("a") and o.action_ref == p.get("r") and o.mandate_id is None]
        return [(mine[-1].id,)] if mine else []


def asks(db):
    return db.challenges(de.CONFIRM_ACTION)


def first_send(db, cred=b"one-press-credential"):
    """A press: new options, then the device's first send, which asks. Returns its body and its ask."""
    body = credential(options(db)["challenge"], cred=cred)
    answer = register(db, body)
    assert status_of(answer) == 428, body_of(answer)
    asked = body_of(answer)["step_up"]["challenge_id"]
    return body, next(o for o in asks(db) if o.id == asked)


def lapse(ch):
    ch.expires_at = now() - dt.timedelta(seconds=1)


def refused(db, body, confirm=None) -> HTTPException:
    with pytest.raises(HTTPException) as e:
        register(db, body, confirm=confirm)
    return e.value


def test_a_send_after_its_ask_lapsed_ends_the_press_and_asks_nobody_again(monkeypatch):
    with_device(monkeypatch)
    db = PressDB()
    body, ch = first_send(db)
    lapse(ch)
    e = refused(db, body, confirm=ch.id)
    assert e.status_code == 410 and "lapsed" in e.detail and "nobody was asked again" in e.detail
    assert [o.id for o in asks(db)] == [ch.id], "one ask for one press"
    assert not db.wrote(*ENROL_WRITES)


def test_a_send_that_names_no_ask_after_it_lapsed_ends_the_press_too(monkeypatch):
    """The device never received its first answer (or a later one): the registry knows the press by its registration."""
    with_device(monkeypatch)
    db = PressDB()
    body, ch = first_send(db)
    lapse(ch)
    assert refused(db, body).status_code == 410
    assert len(asks(db)) == 1


def test_a_send_that_names_no_ask_while_it_waits_is_answered_with_that_ask(monkeypatch):
    with_device(monkeypatch)
    db = PressDB()
    body, ch = first_send(db)
    again = register(db, body)
    assert status_of(again) == 428 and body_of(again)["step_up"]["challenge_id"] == ch.id
    assert len(asks(db)) == 1 and ch.status == "pending"


def test_a_send_naming_an_older_ask_of_the_press_is_answered_from_its_newest(monkeypatch):
    """Two asks for one press exist only from before this release: the press waits on its newest, and asks no third."""
    with_device(monkeypatch)
    db = PressDB()
    body, old = first_send(db)
    lapse(old)
    newer = run(stepup.mint_challenge(db, DEV, action_type=de.CONFIRM_ACTION, action_ref=old.action_ref,
                                      facts=dict(old.facts)))
    answer = register(db, body, confirm=old.id)
    assert status_of(answer) == 428 and body_of(answer)["step_up"]["challenge_id"] == newer.id
    assert len(asks(db)) == 2


def test_an_approval_given_with_a_code_ends_the_press_and_asks_nobody_again(monkeypatch):
    with_device(monkeypatch, totp=True)
    db = PressDB()
    body, ch = first_send(db)
    ch.status, ch.method = "approved", "totp"
    e = refused(db, body, confirm=ch.id)
    assert e.status_code == 403 and "not a code" in e.detail and "nobody was asked again" in e.detail
    assert len(asks(db)) == 1 and not db.wrote(*ENROL_WRITES)


def test_an_approval_is_spent_only_by_the_send_that_names_it(monkeypatch):
    with_device(monkeypatch)
    db = PressDB()
    body, ch = first_send(db)
    ch.status, ch.method = "approved", "webauthn_uv"
    unnamed = register(db, body)
    assert status_of(unnamed) == 428 and body_of(unnamed)["step_up"]["challenge_id"] == ch.id
    assert ch.status == "approved" and not db.wrote(*ENROL_WRITES)
    named = register(db, body, confirm=ch.id)
    assert status_of(named) == 200 and body_of(named)["approval"] == "enrolled_device"
    assert ch.status == "spent" and len(asks(db)) == 1


def test_an_approval_that_came_too_late_to_be_spent_ends_the_press(monkeypatch):
    with_device(monkeypatch)
    db = PressDB()
    body, ch = first_send(db)
    ch.status, ch.method = "approved", "webauthn_uv"
    lapse(ch)
    assert refused(db, body, confirm=ch.id).status_code == 410
    assert len(asks(db)) == 1 and not db.wrote(*ENROL_WRITES)


def test_a_spent_ask_ends_a_later_send(monkeypatch):
    with_device(monkeypatch)
    db = PressDB()
    body, ch = first_send(db)
    ch.status = "spent"
    e = refused(db, body, confirm=ch.id)
    assert e.status_code == 409 and "already used" in e.detail
    assert len(asks(db)) == 1


def test_control_each_new_press_asks_once_as_before(monkeypatch):
    with_device(monkeypatch)
    db = PressDB()
    _, first = first_send(db, cred=b"one-press-a")
    _, second = first_send(db, cred=b"one-press-b")
    assert first.id != second.id and len(asks(db)) == 2


def test_a_press_is_answered_one_send_at_a_time():
    """Its registration's row is held before its ask is read, so a second send waits for the first to commit."""
    db = PressDB()
    reg = type("Reg", (), {"id": "lch_reg_one_press"})()
    run(de.device_approval(db, DEV, registration=reg, credential_id="Y3JlZC0x", rp_id="localhost",
                           confirm_challenge_id=None))
    held = [i for i, (s, p) in enumerate(db.sql) if "FOR UPDATE" in s and p.get("r") == reg.id]
    read = [i for i, (s, _) in enumerate(db.sql) if "AND action_ref = :r AND mandate_id IS NULL" in s]
    assert held and read and held[0] < read[0], db.sql
