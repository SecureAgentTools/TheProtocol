"""V0671 71-RM3 (order gwo_591fcd64; L-O4's finding F, sessionlogs2026/handins_v0671/L-O4.md and 71-RM1.md): a room's outbox never lets ONE permanent refusal hold
every later delivery behind it, on a REAL Postgres (the hold is a SQL predicate), the host's real drain.

What the walk showed: an invite the far side could never apply ("HTTP 404: no local account matches the addressed participants", the wrong key form) sat at
the head of the room's deliveries to Shenzhen at attempt 9, backing off to the hour step; the outbox holds a thread's later rows behind an earlier one that is
backing off, so for hours nothing after it went: the owner's "rule off" line sat queued, and two refused approval cards later held 13 lines the same way.

What this pins:
  1. a permanent refusal (a 4xx the far side's own app answers and will answer again: 400, 404, 410, 413, 422, as JSON) at the head is set aside in a visible
     dead state with its reason, at once, and the rows after it go in the SAME pass and in order (red before the change);
  2. a passing failure at the head (503, a 403, a timeout, a 404 that is not the peer's own answer: a proxy's page) keeps today's back-off and ordering: the
     later rows wait behind it, however many passes;
  3. the dead row is readable: on the row (who: nobody, when, why) and in the delivery panel's line for the peer (`dead`), and the room's operators see it in
     the room's head with the line's seq and its reason; a plain member does not.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os
import uuid

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from tests.test_room_join_states_v0670_db import (  # noqa: E402,F401  (`two` is the harness's fixture)
    HOME, HOST, LEAD, MAX, _call, _drain, two,
)

from sqlalchemy import select  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import chat_delivery  # noqa: E402
from agentvault_registry.services import chat_federation as fed  # noqa: E402

NO_ACCOUNT = '{"error":{"detail":"no local account matches the addressed participants","type":"not_found"},"detail":"no local account matches the addressed participants"}'
REASON_PREFIX = "refused for good"


async def _rows(w, seqs):
    """Outbox rows to the home for the given seqs of the room, as an invite (seq 3) would be queued."""
    async with w.host() as db:
        for n in seqs:
            db.add(models.ChatFederationOutbox(id=str(uuid.uuid4()), conversation_id=w.room, seq=n, peer_base_url=HOME,
                                               payload={"message": {"seq": n}}))
        await db.commit()


def _answers(monkeypatch, by_seq):
    """The far side's answers by the line's seq (the transport is the only stand-in); returns the seqs it was sent, in order."""
    sent = []

    async def _post(target, kwargs, headers, payload):
        n = int(payload["message"]["seq"])
        sent.append(n)
        return by_seq.get(n, (True, "HTTP 200"))
    monkeypatch.setattr(fed, "_post_envelope", _post)

    async def _target(db, base):
        return "http://home.test", {}, {}
    monkeypatch.setattr(fed, "federation_target", _target)
    return sent


async def _state(w, n):
    async with w.host() as db:
        r = (await db.execute(select(models.ChatFederationOutbox).where(
            models.ChatFederationOutbox.conversation_id == w.room, models.ChatFederationOutbox.seq == n))).scalars().first()
        return {"attempts": r.attempts, "delivered": r.delivered_at is not None, "dropped": r.dropped_at is not None,
                "by": r.dropped_by, "reason": r.drop_reason, "error": r.last_error, "id": r.id}


async def test_a_permanent_refusal_at_the_head_is_set_aside_and_the_later_rows_go_in_the_same_pass_in_order(two, monkeypatch):
    await _rows(two, [3, 4, 5])
    sent = _answers(monkeypatch, {3: (False, f"HTTP 404: {NO_ACCOUNT}")})
    out = await _drain(two)
    assert sent == [3, 4, 5], sent                                   # the head was tried once, the rest went after it, in order
    head = await _state(two, 3)
    assert head["dropped"] and not head["delivered"] and head["by"] is None
    assert head["reason"].startswith(REASON_PREFIX) and "no local account matches" in head["reason"]
    assert (await _state(two, 4))["delivered"] and (await _state(two, 5))["delivered"]
    assert out.get("dead") == 1 and out["delivered"] == 2


async def test_a_dead_head_never_holds_a_pass_that_comes_after(two, monkeypatch):
    await _rows(two, [3])
    sent = _answers(monkeypatch, {3: (False, f"HTTP 422: {NO_ACCOUNT}")})
    await _drain(two)
    await _rows(two, [4])
    await _drain(two)                                                # at once: the dead row is not backing off, it is gone from the hold
    assert sent == [3, 4] and (await _state(two, 4))["delivered"]


async def test_a_passing_failure_at_the_head_still_holds_the_order(two, monkeypatch):
    await _rows(two, [3, 4])
    sent = _answers(monkeypatch, {3: (False, "HTTP 500: upstream broke")})   # 91-QR: a 503 is silence, which counts no try
    for _ in range(3):
        await _drain(two)
    assert sent == [3], sent                                         # later rows wait behind the head, however many passes
    head = await _state(two, 3)
    assert not head["dropped"] and head["attempts"] == 1 and head["error"].startswith("HTTP 500")
    assert not (await _state(two, 4))["delivered"]


@pytest.mark.parametrize("answer", [
    "HTTP 403: {\"detail\":\"the calling registry is not this thread's host\"}",     # a peer may allow it later
    "HTTP 404: <html><body>404 Not Found</body></html>",                            # a proxy's page, not the peer's own answer
    "HTTP 429: {\"detail\":\"slow down\"}",
    "ConnectError: refused",
])
async def test_other_failures_are_passing_ones_and_hold(two, monkeypatch, answer):
    await _rows(two, [3, 4])
    _answers(monkeypatch, {3: (False, answer)})
    await _drain(two)
    await _drain(two)
    assert not (await _state(two, 3))["dropped"]
    assert not (await _state(two, 4))["delivered"]


async def test_the_dead_row_is_readable_on_the_row_in_the_panel_and_in_the_rooms_head_for_its_operators(two, monkeypatch):
    await _rows(two, [3, 4])
    _answers(monkeypatch, {3: (False, f"HTTP 404: {NO_ACCOUNT}")})
    await _drain(two)
    dead = await _state(two, 3)
    async with two.host() as db:
        row = await chat_delivery.read_row(db, dead["id"])
        assert row["drop_reason"].startswith(REASON_PREFIX) and row["dropped_by"] is None
        import datetime as dt
        lines = await chat_delivery.delivery_by_peer(db, now=dt.datetime.now(dt.timezone.utc))
    mine = next(l for l in lines if l["peer_base_url"] == HOME)
    assert mine["dead"] == 1 and mine["dropped"] == 1
    r = await _call(two, "host", LEAD, "GET", f"/api/v1/chat/rooms/{two.room}")
    assert r.status_code == 200, r.text
    seen = r.json().get("dead_deliveries")
    assert seen and seen[0]["seq"] == 3 and seen[0]["peer"] == HOME and "no local account matches" in seen[0]["reason"], seen
    r = await _call(two, "host", MAX, "GET", f"/api/v1/chat/rooms/{two.room}")
    assert r.status_code == 200 and not r.json().get("dead_deliveries"), r.text      # a member does not see the machinery
