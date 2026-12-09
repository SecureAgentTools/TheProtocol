"""V0683 83-SM: the sandbox seed keeps developer@test.sandbox, the MCP tester's second non-admin principal.

It was created only by a frame's FIRST seed, behind "admin@test.sandbox exists -> skip". So sbx-beta (admin there already) had no
such developer at all and sbx-alpha's kept the password of an older env: the tester's second developer login answered 401 on
alpha from 2026-11-30 and the tester ran on without that principal, in silence. Both were repaired by hand on 2026-12-05/06;
the seed does it now, at every boot of a frame that seeds (SEED_TEST_ACCOUNTS=true), as it already did for non_admin_dev.

The real seed() runs here against an in-memory session (no database, no network): three frames, the one that stands up fresh,
the one with an admin and no such developer (beta), and the one whose developer holds an older password (alpha).
"""
from __future__ import annotations

import asyncio
import types

import pytest

from agentvault_registry import test_seed as TS
from agentvault_registry.security import hash_password, verify_password

NEW_PW = "the-frames-env-password-A1!"
OLD_PW = "an-older-password-B2!"
ENV = "SANDBOX_DEVELOPER_PASSWORD"


@pytest.fixture(autouse=True)
def _leave_a_current_event_loop():
    yield
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())


class _Result:
    def __init__(self, row):
        self._row = row

    def scalar_one_or_none(self):
        return self._row


class FakeDb:
    """A developers table in memory: rows by email, ids in the order they are flushed, a record of what was committed."""

    def __init__(self, rows=None):
        self.rows = dict(rows or {})
        self.pending = []
        self.flushed = 0
        self.committed = 0
        self.next_id = 100

    async def execute(self, stmt):
        email = next(iter(stmt.compile().params.values()))
        return _Result(self.rows.get(email))

    def add(self, obj):
        self.pending.append(obj)

    async def flush(self):
        for obj in self.pending:
            obj.id = self.next_id
            self.next_id += 1
            self.rows[obj.email] = obj
        self.pending = []
        self.flushed += 1

    async def commit(self):
        await self.flush()
        self.committed += 1

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


def _row(email, password=None, *, is_admin=False, is_verified=True, hashed=None):
    return types.SimpleNamespace(id=1, email=email, is_admin=is_admin, is_verified=is_verified,
                                 hashed_password=hashed if hashed is not None else hash_password(password))


def _developer(db):
    return db.rows.get("developer@test.sandbox")


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv(ENV, NEW_PW)
    monkeypatch.setitem(TS.TEST_DEVELOPER, "password", NEW_PW)
    return monkeypatch


def _run_seed(monkeypatch, db):
    class _Engine:
        async def dispose(self):
            return None
    monkeypatch.setattr(TS, "create_async_engine", lambda *a, **k: _Engine())
    monkeypatch.setattr(TS, "sessionmaker", lambda *a, **k: (lambda: db))
    asyncio.run(TS.seed())


# ── the whole seed, three frames ─────────────────────────────────────────────────────────────────────────────────────────

def test_a_fresh_frame_gets_every_fixture_once_and_in_the_old_order(env):
    db = FakeDb()
    _run_seed(env, db)
    assert [e for e, _ in sorted(((r.email, r.id) for r in db.rows.values()), key=lambda t: t[1])] == [
        "non_admin_dev@test.sandbox", "admin@test.sandbox", "developer@test.sandbox", "tutorial-admin@theprotocol.cloud"], \
        "the ids keep their order: the tester reads the runner's id from its token, and the admin must not move"
    dev = _developer(db)
    assert verify_password(NEW_PW, dev.hashed_password) and dev.is_admin is False and dev.is_verified is True


def test_beta_like_a_frame_with_its_admin_and_no_developer_gets_the_developer(env):
    """sbx-beta on 2026-12-05: admin@test.sandbox there, developer@test.sandbox not (no row, no audit mention)."""
    db = FakeDb({"admin@test.sandbox": _row("admin@test.sandbox", "x" * 12, is_admin=True)})
    assert _developer(db) is None
    _run_seed(env, db)
    dev = _developer(db)
    assert dev is not None, "the seed skipped the whole fixture set because the admin was there"
    assert verify_password(NEW_PW, dev.hashed_password) and dev.is_admin is False and dev.is_verified is True
    assert db.rows["admin@test.sandbox"].is_admin is True, "the admin is not touched"


def test_alpha_like_a_developer_with_an_older_password_logs_in_with_the_envs(env):
    """sbx-alpha: developer 3 of 2026-09-03; the env's password moved and the stored hash did not."""
    db = FakeDb({"admin@test.sandbox": _row("admin@test.sandbox", "x" * 12, is_admin=True),
                 "developer@test.sandbox": _row("developer@test.sandbox", OLD_PW)})
    ident = id(_developer(db))
    _run_seed(env, db)
    dev = _developer(db)
    assert id(dev) == ident, "the same account (its id, its agents, its history), not a second one"
    assert verify_password(NEW_PW, dev.hashed_password) and not verify_password(OLD_PW, dev.hashed_password)


def test_a_second_boot_changes_nothing(env):
    db = FakeDb({"admin@test.sandbox": _row("admin@test.sandbox", "x" * 12, is_admin=True)})
    _run_seed(env, db)
    first = _developer(db).hashed_password
    _run_seed(env, db)
    assert _developer(db).hashed_password == first, "a hash that verifies is not rewritten at every boot"


# ── the function ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def _ensure(db):
    return asyncio.run(TS.ensure_developer_fixture(db, TS.TEST_DEVELOPER, ENV))


def test_missing_is_created_with_the_envs_password(env):
    db = FakeDb()
    assert _ensure(db) == "created"
    assert verify_password(NEW_PW, _developer(db).hashed_password)


def test_a_wrong_password_is_healed_a_right_one_is_left(env):
    db = FakeDb({"developer@test.sandbox": _row("developer@test.sandbox", OLD_PW)})
    assert _ensure(db) == "healed"
    keep = _developer(db).hashed_password
    assert _ensure(db) == "unchanged" and _developer(db).hashed_password == keep


@pytest.mark.parametrize("hashed", ["!deleted!", "", None, "not-a-hash"])
def test_an_anonymized_or_unreadable_hash_is_healed_and_never_raises(env, hashed):
    db = FakeDb({"developer@test.sandbox": _row("developer@test.sandbox", is_admin=False, hashed=hashed if hashed is not None else "")})
    if hashed is None:
        _developer(db).hashed_password = None
    assert _ensure(db) == "healed"
    assert verify_password(NEW_PW, _developer(db).hashed_password)


def test_a_promoted_or_unverified_fixture_is_put_back(env):
    db = FakeDb({"developer@test.sandbox": _row("developer@test.sandbox", NEW_PW, is_admin=True, is_verified=False)})
    assert _ensure(db) == "healed"
    dev = _developer(db)
    assert dev.is_admin is False and dev.is_verified is True, "the tester treats it as a wrong-tier credential"


def test_with_the_variable_unset_an_existing_password_is_kept(monkeypatch):
    """No env value means the seed would invent a random password each boot and lock out whoever holds the stored one."""
    monkeypatch.delenv(ENV, raising=False)
    db = FakeDb({"developer@test.sandbox": _row("developer@test.sandbox", OLD_PW)})
    stored = _developer(db).hashed_password
    assert _ensure(db) == "kept"
    assert _developer(db).hashed_password == stored and verify_password(OLD_PW, stored)


def test_with_the_variable_unset_a_missing_account_is_still_created(monkeypatch):
    monkeypatch.delenv(ENV, raising=False)
    db = FakeDb()
    assert _ensure(db) == "created"
    assert _developer(db).hashed_password


def test_no_log_line_of_the_fixture_carries_a_password(env, caplog):
    caplog.set_level("DEBUG")
    db = FakeDb({"admin@test.sandbox": _row("admin@test.sandbox", "x" * 12, is_admin=True),
                 "developer@test.sandbox": _row("developer@test.sandbox", OLD_PW)})
    _run_seed(env, db)
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "developer fixture: healed" in text
    assert NEW_PW not in text and OLD_PW not in text
