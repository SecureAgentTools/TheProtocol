"""V0683 83-PC: what a pending confirmation can be answered with, as the pending list labels it (`methods`).

A phone offers a code only where one can succeed. A chat approval's presence, a new device's approval, and ending or
escalating a funds hold take only an enrolled device's fingerprint, so their rows say ["device"] whatever the account
holds. Every other step-up takes the account's code as well, where the account has one. A mandate's confirm follows
its posture's method floor (and a ceiling raise takes the device in every posture). The list of device-only decisions
names every consumer that refuses a code. V0683 83-DW: a device removal's prompt joins them (a code removes a device by
being sent with the removal itself, which then waits a day; the prompt a removal puts on the devices is a device's).

DB-free: the route runs against a small fake session. RED on v0682/cut2 (a5ab1de62): no row carries `methods`, and the
step-up rail has no list of device-only decisions.
"""
import datetime as dt
import types

import pytest

from agentvault_registry.routers import liability as L
from agentvault_registry.services import chat_approvals, device_enrollment, funds_hold, stepup


class _Res:
    def __init__(self, rows):
        self.rows = list(rows)

    def first(self):
        return self.rows[0] if self.rows else None

    def mappings(self):
        return types.SimpleNamespace(all=lambda: list(self.rows), first=self.first)

    def scalars(self):
        return types.SimpleNamespace(all=lambda: list(self.rows), first=self.first)


class FakeDB:
    """Answers the pending read, the account's device rows (stepup.available_factors) and a mandate's agent."""

    def __init__(self, challenges, *, device=True):
        self.challenges, self.device, self.sql = challenges, device, []

    async def execute(self, stmt, params=None):
        s = str(stmt)
        self.sql.append(s)
        if "FROM liability_challenges" in s:
            return _Res(self.challenges)
        if "device_push_registrations" in s:
            return _Res([11] if self.device else [])
        if "FROM liability_mandates" in s:
            return _Res([(None,)])
        raise AssertionError(f"unexpected statement: {s[:120]}")


def _row(cid, action_type, mandate_id=None):
    now = dt.datetime.now(dt.timezone.utc)
    return {"id": cid, "mandate_id": mandate_id, "action_type": action_type, "action_ref": f"ref-{cid}",
            "facts": {"action": action_type}, "challenge_hash": "ab" * 32, "created_at": now,
            "expires_at": now + dt.timedelta(seconds=120)}


def _dev(totp=True):
    return types.SimpleNamespace(id=42, two_fa_enabled=totp, totp_secret="enc-secret" if totp else None)


async def _methods(rows, *, totp=True, device=True, db_out=None):
    db = FakeDB(rows, device=device)
    out = await L.pending_challenges(dev=_dev(totp), db=db)
    if db_out is not None:
        db_out.append(db)
    return {c["id"]: c.get("methods") for c in out["challenges"]}


async def test_a_device_only_decision_never_offers_a_code_even_to_an_account_that_has_one():
    dbs = []
    got = await _methods([_row("c1", "chat.approval"), _row("c2", "device_add"),
                          _row("c3", "funds_hold.release"), _row("c4", "funds_hold.escalate")], db_out=dbs)
    assert got == {"c1": ["device"], "c2": ["device"], "c3": ["device"], "c4": ["device"]}
    reads = [s for s in dbs[0].sql if "device_push_registrations" in s]
    assert len(reads) == 1, "the account's factors are read once for the whole list, not once per row"


async def test_any_other_step_up_offers_the_code_the_account_has():
    rows = [_row("r1", "agent.reset_credentials"), _row("r3", "funds_hold.place"), _row("r4", "governance.vote")]
    assert await _methods(rows) == {k: ["device", "totp"] for k in ("r1", "r3", "r4")}
    assert await _methods(rows, totp=False) == {k: ["device"] for k in ("r1", "r3", "r4")}, \
        "no code is offered to an account that has none"


async def test_a_removal_prompt_is_answered_by_a_device_alone():
    """V0683 83-DW: the code goes with the removal itself (it then waits a day); its prompt is a device's to answer."""
    assert await _methods([_row("r2", "device_key_remove")]) == {"r2": ["device"]}


@pytest.mark.parametrize("posture,device,expected", [
    ("swift", True, ["device", "totp"]),
    ("hardened", True, ["device"]),            # the floor is the device
    ("balanced", True, ["device"]),            # a code only while no device is enrolled
    ("balanced", False, ["device", "totp"]),
])
async def test_a_mandates_confirm_follows_its_posture(monkeypatch, posture, device, expected):
    monkeypatch.setenv("COCKPIT_POSTURE", posture)
    got = await _methods([_row("m1", "contract.release", mandate_id="mnd-1")], device=device)
    assert got == {"m1": expected}


async def test_a_ceiling_raise_takes_the_device_in_every_posture(monkeypatch):
    monkeypatch.setenv("COCKPIT_POSTURE", "swift")
    got = await _methods([_row("m2", L.CEILING_RAISE_VERB, mandate_id="mnd-1"), _row("m3", "contract.release",
                                                                                     mandate_id="mnd-1")])
    assert got == {"m2": ["device"], "m3": ["device", "totp"]}


def test_the_device_only_list_names_every_consumer_that_refuses_a_code():
    assert chat_approvals.ACTION_TYPE in stepup.DEVICE_ONLY_ACTIONS
    assert device_enrollment.CONFIRM_ACTION in stepup.DEVICE_ONLY_ACTIONS
    for act in funds_hold.DEVICE_ACTS:
        assert f"funds_hold.{act}" in stepup.DEVICE_ONLY_ACTIONS
    assert "funds_hold.place" not in stepup.DEVICE_ONLY_ACTIONS, "placing a hold takes a code (once)"
    assert device_enrollment.REMOVE_ACTION in stepup.DEVICE_ONLY_ACTIONS, \
        "a removal's prompt is a device's to answer (a code goes with the removal itself)"
