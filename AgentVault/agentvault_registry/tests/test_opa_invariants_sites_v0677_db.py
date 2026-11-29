"""V0677 77-OI (order gwo_24baeb7443c4454e438f7d7d): O1 and O5 observed at their real call sites, on a REAL PostgreSQL through the real routes.

  O1 approval_decider_ok   the decide route (routers/chat.py): a member deciding their own request is refused and observed with Python's
                           refusal and the asker equal to the decider; the owner deciding it is observed allowed; an API key is refused and
                           observed as a key. (V0674 74-RA's harness, tests/test_member_draw_approval_v0674_db.py.)
  O5 audit_read_logged_ok  serve_read (services/audit_grants.py): a served read is observed served, and its input, read back from the read log
                           on a session of its own, finds the row; a read that could not be logged is observed not served and finds none.
                           (V0671 71-A1's harness, tests/test_audit_grants_v0671_db.py.)

The observations are captured where the call site hands them over; the policies' own answers are tests/test_opa_invariants_rego_v0677.py.
Red before: no observation. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from agentvault_registry import opa_invariants as oi  # noqa: E402
from agentvault_registry.services import audit_grants as ag  # noqa: E402
from tests.test_audit_grants_v0671_db import AUDITOR, call, grant, mk, reads  # noqa: E402,F401  (`mk` is 71-A1's fixture)
from tests.test_member_draw_approval_v0674_db import MEMBER, _draw, _set_member, _state  # noqa: E402
from tests.test_pack_hold_v0673_db import _approvals, world  # noqa: E402,F401  (`world` is 73-P2's fixture)
from tests.test_room_org_approvals_v0670_db import Caller  # noqa: E402

OWNER = 1
DECIDER = "agentvault/invariants/approval_decider_ok"
READ_LOGGED = "agentvault/invariants/audit_read_logged_ok"


@pytest.fixture
def seen(monkeypatch):
    calls = []
    monkeypatch.setenv("OPA_ENABLED", "true")
    monkeypatch.setattr(oi, "observe_invariant", lambda p, d, py, label: calls.append((p, d, py, label)))
    monkeypatch.setattr(oi, "observe_invariant_later", lambda p, b, py, label: calls.append((p, b, py, label)))
    return calls


async def _decide(w, dev, aid):
    return await Caller(w.mk).as_dev(dev).call("POST", f"/conversations/{w.room}/approvals/decide", {"approval_ids": [aid], "decision": "approve"})


# --- O1 --------------------------------------------------------------------------------------------------------------------

async def test_the_asker_deciding_is_observed_refused_and_the_owner_deciding_is_observed_allowed(world, seen):
    w = world
    _st, aid = _state(await _draw(w))
    await _set_member(w, can_approve=True)
    r = await _decide(w, MEMBER, aid)
    assert r.status_code == 403, r.text
    r = await _decide(w, OWNER, aid)
    assert r.status_code == 200, r.text
    assert (await _approvals(w))[0].status == "approved"
    got = [(d, py) for p, d, py, label in seen if p == DECIDER]
    assert got == [({"credential": "session", "asker_developer_id": MEMBER, "decider_developer_id": MEMBER}, False),
                   ({"credential": "session", "asker_developer_id": MEMBER, "decider_developer_id": OWNER}, True)], got


async def test_a_key_deciding_is_observed_as_a_key(world, seen, monkeypatch):
    from agentvault_registry import security
    w = world
    _st, aid = _state(await _draw(w))
    monkeypatch.setattr(security, "presented_api_key_id", lambda: 7)
    r = await _decide(w, OWNER, aid)
    assert r.status_code == 403 and "API key" in r.text, r.text
    assert [(d, py) for p, d, py, _l in seen if p == DECIDER] == [
        ({"credential": "api_key", "asker_developer_id": None, "decider_developer_id": OWNER}, False)]
    assert (await _approvals(w))[0].status == "pending"


# --- O5 --------------------------------------------------------------------------------------------------------------------

async def test_a_served_read_is_observed_served_and_its_row_is_found(mk, seen, monkeypatch):
    monkeypatch.setattr(oi, "_sessions", lambda: mk)
    gid = await grant(mk)
    r = await call(mk, AUDITOR, "GET", f"/api/v1/audit/{gid}/account")
    assert r.status_code == 200, r.text
    [(path, build, served, label)] = [c for c in seen if c[0] == READ_LOGGED]
    assert served is True and label == "audit.read"
    assert await build() == {"log_row_exists": True}
    assert len(await reads(mk, gid)) == 1


async def test_a_read_that_cannot_be_logged_is_observed_not_served_and_no_row_is_found(mk, seen, monkeypatch):
    monkeypatch.setattr(oi, "_sessions", lambda: mk)
    gid = await grant(mk)

    async def fails(*a, **k):
        raise RuntimeError("the log is down")
    monkeypatch.setattr(ag, "_log_read", fails)
    r = await call(mk, AUDITOR, "GET", f"/api/v1/audit/{gid}/account")
    assert r.status_code == 503, r.text
    [(path, build, served, label)] = [c for c in seen if c[0] == READ_LOGGED]
    assert served is False
    assert await build() == {"log_row_exists": False}
