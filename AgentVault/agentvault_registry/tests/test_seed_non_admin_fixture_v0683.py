"""V0683 83-SN: the sandbox seed keeps non_admin_dev@test.sandbox by the rule the developer fixture follows.

The seed's non-admin fixture (the MCP tester's wrong-tier principal) rewrote its password at EVERY boot: to the env's value
when SANDBOX_NON_ADMIN_PASSWORD was set, to a RANDOM one nobody is told when it was not, which it is on sbx-alpha and sbx-beta.
Switching the seed on there (SEED_TEST_ACCOUNTS=true, which their start commands gate off) would have locked out whoever holds
the stored password at every boot. 83-SM gave developer@test.sandbox the safe rule (ensure_developer_fixture); the non-admin
fixture follows it now: created when missing, the password rewritten only when the variable is set and the stored hash does not
verify it (the anonymized `!deleted!` state included), the flags put back, nothing about a password in the log.

The real seed() runs here against the in-memory session of test_seed_second_developer_v0683 (no database, no network).
"""
from __future__ import annotations

import asyncio
import logging

import pytest

from agentvault_registry import test_seed as TS
from agentvault_registry.security import hash_password, verify_password
from tests.test_seed_second_developer_v0683 import FakeDb, _row, _run_seed

NA_ENV = "SANDBOX_NON_ADMIN_PASSWORD"
DEV_ENV = "SANDBOX_DEVELOPER_PASSWORD"
NA_PW = "the-non-admin-env-password-A1!"
OLD_PW = "an-older-non-admin-password-B2!"
DEV_PW = "the-developer-env-password-C3!"
IMPORT_RANDOM = "the-random-one-the-import-made-D4!"
NA_EMAIL = "non_admin_dev@test.sandbox"
ADMIN = "admin@test.sandbox"


@pytest.fixture(autouse=True)
def _leave_a_current_event_loop():
    yield
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())


@pytest.fixture
def na_set(monkeypatch):
    """A frame whose set holds SANDBOX_NON_ADMIN_PASSWORD (a standup's); the developer's variable is NOT set, so a
    non-admin fixture wired to the developer's variable name is told apart."""
    monkeypatch.setenv(NA_ENV, NA_PW)
    monkeypatch.delenv(DEV_ENV, raising=False)
    monkeypatch.setitem(TS.NON_ADMIN_DEV, "password", NA_PW)
    monkeypatch.setitem(TS.TEST_DEVELOPER, "password", IMPORT_RANDOM)
    return monkeypatch


@pytest.fixture
def na_unset(monkeypatch):
    """sbx-alpha and sbx-beta: SANDBOX_NON_ADMIN_PASSWORD unset (the import made a random value); the developer's IS set."""
    monkeypatch.delenv(NA_ENV, raising=False)
    monkeypatch.setenv(DEV_ENV, DEV_PW)
    monkeypatch.setitem(TS.NON_ADMIN_DEV, "password", IMPORT_RANDOM)
    monkeypatch.setitem(TS.TEST_DEVELOPER, "password", DEV_PW)
    return monkeypatch


def _na(db):
    return db.rows.get(NA_EMAIL)


def _with_admin(*extra):
    rows = {ADMIN: _row(ADMIN, "x" * 12, is_admin=True)}
    for r in extra:
        rows[r.email] = r
    return FakeDb(rows)


# ── the headline: an unset variable never rewrites what is stored ───────────────

def test_with_the_variable_unset_the_stored_password_survives_every_boot(na_unset):
    """sbx-alpha and sbx-beta once their start commands seed: the account's holder keeps logging in. (The parent fails here:
    it wrote a fresh random password into the row at every boot.)"""
    db = _with_admin(_row(NA_EMAIL, OLD_PW))
    stored = _na(db).hashed_password
    for _ in range(3):
        _run_seed(na_unset, db)
    assert _na(db).hashed_password == stored, "the seed rewrote a password nobody told it to"
    assert verify_password(OLD_PW, _na(db).hashed_password)
    assert not verify_password(IMPORT_RANDOM, _na(db).hashed_password)


def test_with_the_variable_set_a_hash_that_verifies_is_not_rewritten_at_every_boot(na_set):
    """(The parent fails here too: it rehashed at every boot, a new salt each time.)"""
    db = _with_admin(_row(NA_EMAIL, NA_PW))
    stored = _na(db).hashed_password
    _run_seed(na_set, db)
    _run_seed(na_set, db)
    assert _na(db).hashed_password == stored


def test_with_the_variable_set_a_moved_password_is_healed_in_the_same_account(na_set):
    db = _with_admin(_row(NA_EMAIL, OLD_PW))
    ident = id(_na(db))
    _run_seed(na_set, db)
    row = _na(db)
    assert id(row) == ident, "the same account (its id and its history), not a second one"
    assert verify_password(NA_PW, row.hashed_password) and not verify_password(OLD_PW, row.hashed_password)


def test_the_anonymized_state_is_healed_when_the_variable_is_set(na_set):
    """The state the fixture was written for: an anonymize flow left the `!deleted!` marker as the hash."""
    db = _with_admin(_row(NA_EMAIL, hashed="!deleted!"))
    _run_seed(na_set, db)
    assert verify_password(NA_PW, _na(db).hashed_password)


def test_the_anonymized_state_is_left_alone_when_the_variable_is_unset(na_unset):
    """Nothing invents a password: with no value to give, the marker stays (a random one nobody holds helps no one)."""
    db = _with_admin(_row(NA_EMAIL, hashed="!deleted!"))
    _run_seed(na_unset, db)
    assert _na(db).hashed_password == "!deleted!"


# ── created when missing ───────────────────────────────────────────────

def test_a_frame_with_its_admin_and_no_such_account_gets_it(na_set):
    """Both long-lived frames, the moment they seed: the admin is there, the fixture row may not be. The seed must not skip
    the fixture because the admin exists."""
    db = _with_admin()
    assert _na(db) is None
    _run_seed(na_set, db)
    row = _na(db)
    assert row is not None
    assert verify_password(NA_PW, row.hashed_password) and row.is_admin is False and row.is_verified is True
    assert db.rows[ADMIN].is_admin is True, "the admin is not touched"


def test_created_with_the_variable_unset_it_gets_a_password_nobody_is_told(na_unset):
    db = _with_admin()
    _run_seed(na_unset, db)
    row = _na(db)
    assert row is not None and row.hashed_password, "created with some password, as every fixture is"
    assert verify_password(IMPORT_RANDOM, row.hashed_password)


def test_a_fresh_frame_keeps_the_ids_in_the_old_order(na_set):
    """The tester reads the runner's id from its token and the admin must not move: non_admin, admin, developer, tutorial."""
    db = FakeDb()
    _run_seed(na_set, db)
    by_id = [e for e, _ in sorted(((r.email, r.id) for r in db.rows.values()), key=lambda t: t[1])]
    assert by_id == [NA_EMAIL, ADMIN, "developer@test.sandbox", "tutorial-admin@theprotocol.cloud"]


# ── the flags, whatever the variable ──────────────────────────────────

@pytest.mark.parametrize("variable_set", [True, False])
def test_a_promoted_or_unverified_fixture_is_put_back(request, variable_set):
    mp = request.getfixturevalue("na_set" if variable_set else "na_unset")
    pw = NA_PW if variable_set else OLD_PW
    db = _with_admin(_row(NA_EMAIL, pw, is_admin=True, is_verified=False))
    stored = _na(db).hashed_password
    _run_seed(mp, db)
    row = _na(db)
    assert row.is_admin is False and row.is_verified is True, "the tester treats it as a wrong-tier credential"
    assert row.hashed_password == stored, "putting the flags back is not a reason to touch the password"


# ── the function's four outcomes, for this spec ───────────────────────────

@pytest.mark.parametrize("variable_set,stored_pw,expected", [
    (True, None, "created"),
    (True, OLD_PW, "healed"),
    (True, NA_PW, "unchanged"),
    (False, OLD_PW, "kept"),
])
def test_the_four_outcomes(request, variable_set, stored_pw, expected):
    request.getfixturevalue("na_set" if variable_set else "na_unset")
    db = FakeDb({NA_EMAIL: _row(NA_EMAIL, stored_pw)} if stored_pw else {})
    assert asyncio.run(TS.ensure_developer_fixture(db, TS.NON_ADMIN_DEV, NA_ENV)) == expected


# ── what the log says ──────────────────────────────────────────────

@pytest.mark.parametrize("variable_set", [True, False])
def test_the_log_names_the_outcome_and_never_a_password(request, caplog, variable_set):
    mp = request.getfixturevalue("na_set" if variable_set else "na_unset")
    caplog.set_level(logging.DEBUG)
    db = _with_admin(_row(NA_EMAIL, OLD_PW))
    _run_seed(mp, db)
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "Non-admin fixture" in text
    assert ("healed" if variable_set else "kept") in text.split("Non-admin fixture", 1)[1].splitlines()[0]
    assert "Reset non-admin fixture password" not in text, "the always-rewrite line of the old seed"
    for secret in (NA_PW, OLD_PW, IMPORT_RANDOM, DEV_PW):
        assert secret not in text


def test_the_warning_for_an_unset_variable_does_not_promise_a_new_password_to_an_existing_row(monkeypatch, caplog):
    """The import-time warning said the account 'gets a random password'; for an existing row that is no longer true."""
    monkeypatch.delenv("SANDBOX_PROBE_PASSWORD", raising=False)
    caplog.set_level(logging.WARNING, logger="test_seed")
    TS._seed_password("SANDBOX_PROBE_PASSWORD", "probe@test.sandbox")
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "SANDBOX_PROBE_PASSWORD is not set" in text
    assert "an existing row keeps its stored password" in text
    assert "probe@test.sandbox" in text


def test_the_seed_carries_the_marks_the_sandbox_rolls_gate_reads():
    """The stack's scripts/distribution/sandbox-seed-switch.py switches the seed on for sbx-alpha and sbx-beta only for an image whose
    test_seed.py has this call and not the old always-rewrite block; it reads those two strings. A reformat of either lands here,
    naming that gate, instead of making the roll refuse (or worse, wave through) an image."""
    src = open(TS.__file__, encoding="utf-8").read()
    assert 'ensure_developer_fixture(db, NON_ADMIN_DEV, "SANDBOX_NON_ADMIN_PASSWORD")' in src
    assert "Always rewrite the password" not in src
