"""90-SM: a password alone cannot raise one sign-in question after another on a phone, on a real Postgres built by the migrations.
The phone is asked at most five times an hour and about somebody else at most once a minute; the question it shows keeps its
place; where it is not asked nobody goes on with the password alone; a new password starts both counts again.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://..., its name starting test_)."""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

PG = os.environ.get("FIRMS_TEST_DB")
if not PG:
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from starlette.responses import Response  # noqa: E402

from tests.test_chat_erase_90er_db import maker  # noqa: E402,F401
from agentvault_registry import models, schemas, security  # noqa: E402
from agentvault_registry.background_tasks import push_notify  # noqa: E402
from agentvault_registry.routers import auth, auth_secure, push_login  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402

PASSWORD = "A-long-password-9!"
NEW_PASSWORD = "Another-long-one-7?"
HOUR = "chat:rl:pushlogin:2"


def _from(ip, local="0"):
    return SimpleNamespace(client=SimpleNamespace(host=ip), headers={"user-agent": f"browser at {ip}", "x-push-login-local": local})


@pytest.fixture()
async def phone(maker, monkeypatch):
    """Bo signs in by phone approval; every push that would go out is counted."""
    cs._LOCAL_RL.clear()
    push_login._LAST_ASKED.clear()
    async with maker() as db:
        await db.execute(text("UPDATE developers SET hashed_password = :h, push_login_enabled = true WHERE id = 2"),
                         {"h": security.hash_password(PASSWORD)})
        await db.execute(text("INSERT INTO device_push_registrations (developer_id, target, webauthn_credential_id, enabled) "
                              "VALUES (2, 'bo-phone', 'cred-bo', true)"))
        await db.commit()
    sent = []

    async def notify(key, recipients, **k):
        sent.append(k.get("click") or key)
    monkeypatch.setattr(push_notify, "notify", notify)
    yield SimpleNamespace(maker=maker, sent=sent)
    cs._LOCAL_RL.clear()
    push_login._LAST_ASKED.clear()


async def _ask(phone, ip, *, local=False, minute_passed=False):
    if minute_passed:
        push_login._LAST_ASKED.clear()
    async with phone.maker() as db:
        dev = await db.get(models.Developer, 2)
        return await push_login.create_approval_for_login(db, dev, _from(ip), suppress_push=local)


async def _states(phone):
    async with phone.maker() as db:
        return dict((await db.execute(text("SELECT id, status FROM login_approvals"))).all())


async def test_the_same_browser_asking_again_is_sent_again_and_takes_the_place(phone):
    first = await _ask(phone, "10.0.0.1")
    second = await _ask(phone, "10.0.0.1")
    assert first["pushed"] and second["pushed"] and len(phone.sent) == 2 and second["approval_id"] in phone.sent[-1]
    states = await _states(phone)
    assert states[first["approval_id"]] == "expired" and states[second["approval_id"]] == "pending", states
    assert cs._LOCAL_RL[HOUR][0] == 2                                    # both count among the five


async def test_somebody_else_within_the_minute_sends_nothing_and_takes_nobodys_place(phone):
    theirs = await _ask(phone, "10.0.0.1")
    for _ in range(2):                                                   # twice: an unsent question is no "asking again"
        other = await _ask(phone, "10.0.0.9")
        assert (other["pushed"], other.get("limited")) == (False, "minute")
    states = await _states(phone)
    assert states[theirs["approval_id"]] == "pending" and states[other["approval_id"]] == "pending", states
    assert sorted(states.values()) == ["expired", "pending", "pending"] and len(phone.sent) == 1
    assert cs._LOCAL_RL[HOUR][0] == 1                                    # what was not sent does not count


async def test_after_the_minute_the_newer_question_is_sent_and_takes_the_place(phone):
    theirs = await _ask(phone, "10.0.0.1")
    later = await _ask(phone, "10.0.0.9", minute_passed=True)
    assert later["pushed"] and len(phone.sent) == 2
    states = await _states(phone)
    assert states[theirs["approval_id"]] == "expired" and states[later["approval_id"]] == "pending", states


async def test_after_five_in_an_hour_nothing_is_sent_and_the_open_question_stays(phone):
    for i in range(5):
        assert (await _ask(phone, "10.0.0.1", minute_passed=True))["pushed"], i
    mine = [a for a, s in (await _states(phone)).items() if s == "pending"]
    sixth = await _ask(phone, "10.0.0.9", minute_passed=True)
    assert (sixth["pushed"], sixth.get("limited"), len(phone.sent)) == (False, "hour", 5)
    states = await _states(phone)
    assert states[mine[0]] == "pending" and states[sixth["approval_id"]] == "pending", states
    n, _until = cs._LOCAL_RL[HOUR]
    cs._LOCAL_RL[HOUR] = (n, time.monotonic() - 1)                       # the hour has passed
    assert (await _ask(phone, "10.0.0.1", minute_passed=True))["pushed"] and len(phone.sent) == 6


async def test_a_browser_that_proves_it_itself_counts_for_nothing_and_takes_nobodys_place(phone):
    theirs = await _ask(phone, "10.0.0.1")
    for _ in range(8):
        local = await _ask(phone, "10.0.0.9", local=True)
    assert (local["pushed"], bool(local.get("limited"))) == (False, False)
    assert (await _states(phone))[theirs["approval_id"]] == "pending" and HOUR in cs._LOCAL_RL
    assert cs._LOCAL_RL[HOUR][0] == 1 and len(phone.sent) == 1


async def test_the_question_route_answers_the_same_past_the_limit(phone):
    async with phone.maker() as db:
        email = (await db.get(models.Developer, 2)).email
    answers = []
    for i in range(6):
        async with phone.maker() as db:
            answers.append(await push_login.request_push_login(push_login.RequestIn(email=email, password=PASSWORD),
                                                               _from("10.0.0.1"), db))
    assert [sorted(a) for a in answers] == [["approval_id", "available", "expires_in"]] * 6 and len(phone.sent) == 5


def _sign_in():
    return getattr(auth_secure.login_for_access_token, "__wrapped__", auth_secure.login_for_access_token)


@pytest.mark.parametrize("why", ["hour", "minute"])
@pytest.mark.parametrize("has_code", [False, True])
async def test_where_the_phone_is_not_asked_nobody_goes_on_with_the_password_alone(phone, has_code, why):
    async with phone.maker() as db:
        email = (await db.get(models.Developer, 2)).email
        await db.execute(text("UPDATE developers SET two_fa_enabled = :c WHERE id = 2"), {"c": has_code})
        await db.commit()
    if why == "hour":
        cs._LOCAL_RL[HOUR] = (5, time.monotonic() + 3600)
    else:
        push_login._LAST_ASKED[2] = ("somebody else", time.monotonic() + 60)
    async with phone.maker() as db:
        answer = await _sign_in()(request=_from("10.0.0.1"), form_data=SimpleNamespace(username=email, password=PASSWORD),
                                  response=Response(), db=db)
    assert answer.access_token == "" and getattr(answer, "push_limited", None) == why and not phone.sent, answer
    assert ("set a new password" if why == "hour" else "refuse it there") in answer.message
    if has_code:
        assert answer.requires_2fa is True and answer.partial_token and not answer.requires_push_approval
    else:
        assert answer.requires_push_approval is True and answer.approval_id and not answer.requires_2fa


async def _change(db, dev):
    await auth_secure.change_password(current_password=PASSWORD, new_password=NEW_PASSWORD, current_developer=dev, db=db)


async def _by_mailed_link(db, dev):
    dev.password_reset_token, dev.password_reset_token_expires = "a-reset-token", datetime.now(timezone.utc) + timedelta(hours=1)
    await db.commit()
    door = getattr(auth_secure.reset_password_via_email, "__wrapped__", auth_secure.reset_password_via_email)
    await door(request=_from("10.0.0.1"), token="a-reset-token", new_password=NEW_PASSWORD, db=db)


async def _after_recovery(db, dev):
    await auth_secure.set_new_password_after_recovery(set_in=schemas.PasswordSetNew(new_password=NEW_PASSWORD), db=db,
                                                      claims=(2, int(dev.token_version or 0)))


async def _after_recovery_old_router(db, dev):
    await auth.set_new_password_after_recovery(set_in=schemas.PasswordSetNew(new_password=NEW_PASSWORD), db=db, developer_id=2)


@pytest.mark.parametrize("door", [_change, _by_mailed_link, _after_recovery, _after_recovery_old_router])
async def test_a_new_password_starts_both_counts_again(phone, door):
    cs._LOCAL_RL[HOUR] = (5, time.monotonic() + 3600)
    push_login._LAST_ASKED[2] = ("somebody else", time.monotonic() + 60)
    assert (await _ask(phone, "10.0.0.1")).get("limited") == "hour"
    async with phone.maker() as db:
        await door(db, await db.get(models.Developer, 2))
    after = await _ask(phone, "10.0.0.1")
    asked = [s for s in phone.sent if "approve-login" in s]              # a changed password sends a notice of its own
    assert after["pushed"] and len(asked) == 1 and after["approval_id"] in asked[0], (after, phone.sent)
