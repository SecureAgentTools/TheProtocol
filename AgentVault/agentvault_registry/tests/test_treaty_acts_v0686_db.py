"""V0686 86-AG, the first commit, on a REAL Postgres: what a draining treaty still holds in live audit grants, and the early sever that waits for it.

  - count_live_for_frames counts the live grants (not revoked, not expired, any scope) whose auditor is homed on one of the frames given, whatever
    the case or the spiffe:// form of the trust domain, and no grant of a developer of this registry, of another frame or of a revoked or expired one;
  - the treaty step holds a draining treaty's early sever off while a live grant to a frame of that root stands, WHATEVER THE AUDIT SWITCH SAYS
    (on, closing, off or unset: the switch decides only about new grants, an open one waits), severs once the last one is revoked or has expired,
    is not held by a grant to another root's frame, and still severs at the sunset whatever stands;
  - with the switch unset and nothing open the step's report and reason are the V0685 ones, word for word.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
RED on the base: there is no count_live_for_frames, no services/treaty_acts, and the early sever looks at dead letters alone."""
from __future__ import annotations

import datetime as dt
import os
import secrets

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import audit_grants as ag  # noqa: E402
from agentvault_registry.services import federation_licence as fl  # noqa: E402
from tests.test_federation_partner_roots_v0685_db import (  # noqa: E402,F401  (frame, genesis and mk are fixtures)
    BFTD, BTD, _no_spire_no_events, frame, genesis, mk)
from tests.test_partner_treaty_v0685_db import (  # noqa: E402,F401  (two is a fixture)
    QFTD, QTD, _opt_in, _step, two)

UTC = dt.timezone.utc
SETTLED = "no open FX dead letter names the partner root"
SETTLED_ALL = "no open FX dead letter and no open act item names the partner root"


def _now():
    return dt.datetime.now(UTC)


async def _grant(db, *, td=BFTD, scope_ref="1", revoked=False, expires_in=3600, local=False, kind="developer"):
    g = models.AuditGrant(
        id=ag.ID_PREFIX + secrets.token_hex(16), scope_kind=kind, scope_ref=scope_ref,
        grantee_developer_id=1 if local else None,
        grantee_remote_registry=None if local else "partner-frame", grantee_remote_trust_domain=None if local else td,
        grantee_remote_identity=None if local else "auditor-1", purpose="a read for the audit", granted_by_developer_id=1,
        expires_at=_now() + dt.timedelta(seconds=expires_in), revoked_at=_now() if revoked else None)
    db.add(g)
    await db.flush()
    return g


# --- the count ---------------------------------------------------------------------------------------------------------

async def test_the_count_is_the_live_grants_whose_auditor_is_homed_on_the_frames_given(two):
    async with two.mk() as db:
        await _grant(db)                                          # live, to a frame of B
        await _grant(db, td=BFTD.upper())                         # the trust domain's case does not matter
        await _grant(db, kind="organization", scope_ref="org-1")  # any scope counts
        await _grant(db, revoked=True)                            # revoked
        await _grant(db, expires_in=-5)                           # expired
        await _grant(db, td=QFTD)                                 # a frame of Q
        await _grant(db, local=True)                              # a developer of this registry
        await db.commit()
    async with two.mk() as db:
        count = ag.count_live_for_frames
        assert await count(db, {BFTD}) == 3
        assert await count(db, [f"spiffe://{BFTD}/", " " + BFTD.upper()]) == 3
        assert await count(db, {QFTD}) == 1
        assert await count(db, {BFTD, QFTD}) == 4
        assert await count(db, {"nobody.example.net"}) == 0
        assert await count(db, set()) == 0 and await count(db, None) == 0 and await count(db, {"", " "}) == 0
        await _grant(db, td="x")                                  # no frame given asks for nothing, not for some placeholder
        await db.commit()
        assert await count(db, set()) == 0 and await count(db, {"", " "}) == 0 and await count(db, {"x"}) == 1


async def test_a_grant_ends_the_moment_it_is_revoked_or_its_time_is_up(two):
    async with two.mk() as db:
        g = await _grant(db, expires_in=3600)
        await db.commit()
        assert await ag.count_live_for_frames(db, {BFTD}) == 1
        assert await ag.count_live_for_frames(db, {BFTD}, now=_now() + dt.timedelta(seconds=3601)) == 0
        g.revoked_at = _now()
        await db.commit()
        assert await ag.count_live_for_frames(db, {BFTD}) == 0


# --- the step ----------------------------------------------------------------------------------------------------------

async def _drain(two, monkeypatch, *, settle="0", td=BTD):
    _no_spire_no_events(monkeypatch)
    monkeypatch.setenv("PARTNER_TREATY_SETTLE_SECONDS", settle)
    async with two.mk() as db:
        await fl.withdraw_partner(db, trust_domain=td, by=1)
        await db.commit()


async def test_a_live_grant_to_a_frame_of_the_root_holds_the_early_sever_off_until_it_ends(two, monkeypatch):
    monkeypatch.setenv("TREATY_AUDIT_GRANTS_MODE", "on")
    await _drain(two, monkeypatch)
    async with two.mk() as db:
        g = await _grant(db)
        await db.commit()
        out = await _step(db, two)
        assert out == {BTD: {"state": fl.TREATY_DRAINING, "open_dead_letters": 0, "open_items": {"audit_grants": 1}}}, out
        g.revoked_at = _now()
        await db.commit()
        out = await _step(db, two)
        assert (out[BTD]["to"], out[BTD]["why"]) == (fl.TREATY_SEVERED, SETTLED_ALL), out
        await db.commit()


async def test_the_switch_closing_off_or_unset_holds_it_too(two, monkeypatch):
    """The switch decides only about new grants: a live one is open whatever it says, and a treaty in wind-down does not end after minutes
    while a grant is still live."""
    await _drain(two, monkeypatch)
    async with two.mk() as db:
        await _grant(db)
        await db.commit()
    for value in ("closing", "off", "on", None):
        if value is None:
            monkeypatch.delenv("TREATY_AUDIT_GRANTS_MODE", raising=False)
        else:
            monkeypatch.setenv("TREATY_AUDIT_GRANTS_MODE", value)
        async with two.mk() as db:
            out = await _step(db, two)
            assert out[BTD] == {"state": fl.TREATY_DRAINING, "open_dead_letters": 0, "open_items": {"audit_grants": 1}}, (value, out)


async def test_with_the_switch_unset_and_nothing_open_the_report_and_the_reason_are_the_v0685_ones(two, monkeypatch):
    monkeypatch.delenv("TREATY_AUDIT_GRANTS_MODE", raising=False)
    await _drain(two, monkeypatch, settle="86400")
    async with two.mk() as db:
        out = await _step(db, two)
        assert out[BTD] == {"state": fl.TREATY_DRAINING, "open_dead_letters": 0}, out          # no `open_items` key: nothing is held, nothing is named
    monkeypatch.setenv("PARTNER_TREATY_SETTLE_SECONDS", "0")                                    # the drain has now settled
    async with two.mk() as db:
        out = await _step(db, two)
        assert (out[BTD]["to"], out[BTD]["why"]) == (fl.TREATY_SEVERED, SETTLED), out           # the V0685 reason: no act item is named
        await db.commit()


async def test_a_grant_to_another_roots_frame_does_not_hold_this_root(two, monkeypatch):
    monkeypatch.setenv("TREATY_AUDIT_GRANTS_MODE", "on")
    await _drain(two, monkeypatch)
    async with two.mk() as db:
        await _grant(db, td=QFTD)
        await _grant(db, local=True)
        await db.commit()
        out = await _step(db, two)
        assert (out[BTD]["to"], out[BTD]["why"]) == (fl.TREATY_SEVERED, SETTLED_ALL), out
        assert QTD not in out, out                      # Q's treaty is active: nothing to report
        await db.commit()


async def test_the_sunset_severs_whatever_grant_stands(two, monkeypatch):
    monkeypatch.setenv("TREATY_AUDIT_GRANTS_MODE", "on")
    await _drain(two, monkeypatch)
    async with two.mk() as db:
        await _grant(db, expires_in=86400)
        await db.commit()
        began = (await _opt_in(db, BTD)).drain_started_at
        out = await _step(db, two)
        assert out[BTD]["open_items"] == {"audit_grants": 1}, out
        out = await _step(db, two, now=began + dt.timedelta(seconds=7200))
        assert (out[BTD]["to"], out[BTD]["why"]) == (fl.TREATY_SEVERED, "the drain's sunset of 7200 s has passed"), out
        assert out[BTD]["grants_revoked"] == 1, out                       # whatever stands is ended with the treaty
        await db.commit()
        assert await ag.count_live_for_frames(db, [BFTD]) == 0


async def test_a_count_that_cannot_be_read_never_severs_early(two, monkeypatch):
    monkeypatch.setenv("TREATY_AUDIT_GRANTS_MODE", "on")
    await _drain(two, monkeypatch)

    async def broken(db, frames, now=None):
        raise RuntimeError("the count failed")
    monkeypatch.setattr(ag, "count_live_for_frames", broken)
    async with two.mk() as db:
        out = await _step(db, two)
        assert out[BTD] == {"state": fl.TREATY_DRAINING, "open_dead_letters": 0, "open_items": {"audit_grants": None}}, out
        await db.commit()


async def test_a_step_whose_count_raises_outside_the_act_never_severs_early(two, monkeypatch):
    monkeypatch.setenv("TREATY_AUDIT_GRANTS_MODE", "on")
    await _drain(two, monkeypatch)
    from agentvault_registry.services import treaty_acts

    async def broken(db, frames):
        raise RuntimeError("the counts failed as a whole")
    monkeypatch.setattr(treaty_acts, "open_item_counts", broken)
    async with two.mk() as db:
        out = await _step(db, two)
        assert out[BTD] == {"state": fl.TREATY_DRAINING, "open_dead_letters": 0, "open_items": {"unreadable": None}}, out
        await db.commit()
