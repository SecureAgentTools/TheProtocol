"""V0683 83-DY: the step-up lookups that are SQL take only a prompt without a mandate, on a REAL Postgres.

The DB-free half (tests/test_stepup_prompt_origin_v0683.py) drives each consumer's own check of the prompt it is handed.
The lookups below are queries, so they run against the table itself, with a mandate's confirmation of the very same
action and reference beside each step-up prompt: the waiting prompt a resend is answered with (stepup.pending_challenge,
through require_device and through require_how's reuse), a device registration's challenge
(device_enrollment.find_registration_challenge) and its spend, and an act on a funds hold end to end. RED on f349fd167:
each lookup returns the mandate's row, and the funds hold's act takes it.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest

DB = os.environ.get("DISPUTES_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set DISPUTES_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from sqlalchemy import text  # noqa: E402

from tests.test_funds_hold_v0682_db import _approve, _presence, _refused, _seed, world  # noqa: E402,F401


async def _row(w, ids, *, action_type, action_ref, status, method=None, mandate=True, challenge_hash=None):
    """A prompt row of the admin's: a mandate's confirmation (under a signed mandate of its own) or a step-up one."""
    from agentvault_registry.models import LiabilityChallenge, LiabilityMandate
    async with w.maker() as s:
        mid = None
        if mandate:
            mid = f"lm_{uuid.uuid4().hex[:24]}"
            s.add(LiabilityMandate(id=mid, developer_id=ids.admin_id, agent_did=ids.did, tier="T1",
                                   scope=["contracts.engage"], status="signed", presence_method="totp",
                                   authority_snapshot={}, content_hash="0" * 64))
            await s.flush()
        chid = f"lch_{uuid.uuid4().hex}"
        s.add(LiabilityChallenge(id=chid, mandate_id=mid, developer_id=ids.admin_id, action_type=action_type,
                                 action_ref=action_ref, facts={"verb": action_type}, nonce="0" * 32,
                                 challenge_hash=challenge_hash or uuid.uuid4().hex * 2, status=status, method=method,
                                 expires_at=datetime.now(timezone.utc) + timedelta(minutes=10)))
        await s.commit()
        return chid


async def _status(w, chid):
    async with w.maker() as s:
        return (await s.execute(text("SELECT status FROM liability_challenges WHERE id = :c"), {"c": chid})).scalar()


async def _admin(s, ids):
    from agentvault_registry.models import Developer
    return await s.get(Developer, ids.admin_id)


async def test_a_resend_is_never_answered_with_a_mandates_waiting_confirmation(world):
    from agentvault_registry.services import stepup
    w = world
    ids = await _seed(w)
    theirs = await _row(w, ids, action_type="device_removal.cancel", action_ref="removal:83", status="pending")
    async with w.maker() as s:
        assert await stepup.pending_challenge(s, await _admin(s, ids), action_type="device_removal.cancel",
                                              action_ref="removal:83") is None
        ok, body, minted = await stepup.require_device(s, await _admin(s, ids), action_type="device_removal.cancel",
                                                       action_ref="removal:83", facts={"action": "Cancel"})
        await s.commit()
    assert ok is False and minted is True and body["challenge_id"] != theirs, body
    mine = body["challenge_id"]
    async with w.maker() as s:                  # the step-up prompt now waiting is the one a resend is answered with
        waiting = await stepup.pending_challenge(s, await _admin(s, ids), action_type="device_removal.cancel",
                                                 action_ref="removal:83")
        assert waiting is not None and waiting.id == mine
        ok, body, minted = await stepup.require_device(s, await _admin(s, ids), action_type="device_removal.cancel",
                                                       action_ref="removal:83", facts={"action": "Cancel"})
    assert (ok, minted, body["challenge_id"]) == (False, False, mine)
    assert await _status(w, theirs) == "pending"


async def test_a_code_step_ups_reuse_never_answers_with_a_mandates_waiting_confirmation(world):
    from agentvault_registry.services import stepup
    w = world
    ids = await _seed(w)
    theirs = await _row(w, ids, action_type="device_key_remove", action_ref="device:83", status="pending")
    async with w.maker() as s:
        ok, payload, how = await stepup.require_how(s, await _admin(s, ids), action_type="device_key_remove",
                                                    action_ref="device:83", facts={"action": "Remove"},
                                                    reuse_pending=True)
        await s.commit()
    assert ok is False and how is None and payload["challenge_id"] != theirs, payload
    assert await _status(w, theirs) == "pending"


async def test_a_device_registration_never_finds_or_spends_a_mandates_row(world):
    from agentvault_registry.services import device_enrollment as de
    from agentvault_registry.services import liability as liab
    w = world
    ids = await _seed(w)
    h = uuid.uuid4().hex * 2
    theirs = await _row(w, ids, action_type=de.REGISTER_ACTION, action_ref="self", status="issued", challenge_hash=h)
    async with w.maker() as s:
        admin = await _admin(s, ids)
        assert await de.find_registration_challenge(s, admin, liab.b64u_from_hex(h)) is None
        assert await de.spend_registration_challenge(s, type("R", (), {"id": theirs})()) is False
        await s.commit()
    assert await _status(w, theirs) == "issued"
    # control: the registration's own challenge (no mandate) is found and spent once
    h2 = uuid.uuid4().hex * 2
    mine = await _row(w, ids, action_type=de.REGISTER_ACTION, action_ref="self", status="issued", mandate=False,
                      challenge_hash=h2)
    async with w.maker() as s:
        admin = await _admin(s, ids)
        found = await de.find_registration_challenge(s, admin, liab.b64u_from_hex(h2))
        assert found is not None and found.id == mine
        assert await de.spend_registration_challenge(s, found) is True
        assert await de.spend_registration_challenge(s, found) is False
        await s.commit()
    assert await _status(w, mine) == "consumed"


async def test_an_act_on_a_funds_hold_never_takes_a_mandates_confirmation(world):
    from agentvault_registry.services import stepup
    w = world
    ids = await _seed(w)
    facts = {"act": "release", "verb": "release it", "agent_did": ids.did}
    ref = w.fh.presence_ref(ids.did, facts)
    theirs = await _row(w, ids, action_type="funds_hold.release", action_ref=ref, status="approved",
                        method="webauthn_uv")
    e = await _refused(_presence(w, ids, "release", facts=facts, challenge_id=theirs))
    assert (e.status, e.code) == (428, "step_up_required") and e.extra["reason"] == stepup.NOT_A_STEP_UP, e.body()
    assert await _status(w, theirs) == "approved"
    # control: the step-up prompt it was handed instead, approved on the phone, stands for the act once
    mine = e.extra["step_up"]["challenge_id"]
    await _approve(w, mine, "webauthn_uv")
    assert await _presence(w, ids, "release", facts=facts, challenge_id=mine) == "device"
    assert await _status(w, mine) == "spent"
