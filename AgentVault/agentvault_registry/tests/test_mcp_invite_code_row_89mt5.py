"""89-MT5: the tester's invite code row holds what was made, reads it back from the list, and keeps no code.

The stand-in is the admin bridge over a small store of codes, answering as the three tools answer. BASE: the row held the
count and the note, nothing read the list, and a failed row kept the code.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, Dict, List

import pytest

from agentvault_registry.api_tests.contracts import earned_ad_developers as D

CODE = "Tk9fbm90LWEtcmVhbC1jb2Rl"
OTHER = "c2Vjb25kLW5vdC1yZWFsLWNv"
MAKE, DROP, LIST = "theprotocol_generateInviteCodes", "theprotocol_revokeInviteCode", "theprotocol_getInviteCodes"


class Bridge:
    developer_jwt = "admin-jwt"

    def __init__(self, fields=None, made=(CODE,), count=None, listed=True, list_ok=True, keeps=False, revoke_error=None,
                 answer=None, list_fields=None):
        self.fields, self.made, self.count = fields or {}, list(made), count
        self.listed, self.list_ok, self.keeps, self.revoke_error, self.answer = listed, list_ok, keeps, revoke_error, answer
        self.store: List[Dict[str, Any]] = []
        self.list_fields = list_fields or {}
        self.calls: List[tuple] = []

    async def rpc_admin(self, tool, args, jwt=None, timeout=30):
        self.calls.append((tool, dict(args)))
        if tool == MAKE:
            if self.answer is not None:
                return True, self.answer, "200"
            codes = [{"code": c, "invite_url": f"https://x.example/ui#/register?invite={c}", "note": args["note"],
                      "status": "active", "use_count": 0, "max_uses": 1, "grants_admin": False, "admin_flags": [],
                      **self.fields} for c in self.made]
            self.store = list(codes)
            return True, {"codes": codes, "count": len(codes) if self.count is None else self.count}, "200"
        if tool == LIST:
            if not self.list_ok:
                return False, {"error": "HTTP 500: unreadable"}, "500"
            rows = [{**r, **self.list_fields} for r in self.store] if self.listed else []
            return True, {"invite_codes": rows, "total": len(rows)}, "200"
        if tool == DROP:
            if self.revoke_error:
                return False, {"error": self.revoke_error}, "500"
            if not any(r["code"] == args["code"] for r in self.store):
                return False, {"error": "HTTP 404: Code not found or already used"}, "404"
            if not self.keeps:
                self.store = [r for r in self.store if r["code"] != args["code"]]
            return True, {"status": "revoked"}, "200"
        raise AssertionError(f"unexpected admin call {tool}")


def drive(bridge: Bridge) -> Dict[str, dict]:
    outcomes: Dict[str, dict] = {}
    asyncio.run(D._invite_code(bridge, lambda body: body, outcomes))
    return outcomes


def red(outcomes: Dict[str, dict], tool: str) -> str:
    row = outcomes[D.effect_name(tool)]
    assert row["healthy"] is False, row
    return str(row["fail_reason"])


def assert_no_code_kept(outcomes: Dict[str, dict]) -> None:
    kept = json.dumps(outcomes, default=str)
    assert CODE not in kept and OTHER not in kept, kept


def test_a_code_as_asked_is_green_read_back_both_times_and_kept_nowhere():
    bridge = Bridge()
    outcomes = drive(bridge)
    assert all(row["healthy"] for row in outcomes.values()), outcomes
    assert [t for t, _ in bridge.calls] == [MAKE, LIST, DROP, LIST, DROP]
    assert bridge.store == []
    assert_no_code_kept(outcomes)


@pytest.mark.parametrize("fields", [{"status": "used"}, {"use_count": 1}, {"max_uses": 2}, {"grants_admin": True},
                                    {"admin_flags": ["admin_treasury"]}, {"note": "another"}],
                         ids=["status", "uses", "max-uses", "grants-admin", "admin-flags", "note"])
def test_each_field_of_the_new_code_is_held(fields):
    bridge = Bridge(fields=fields)
    outcomes = drive(bridge)
    why = red(outcomes, MAKE)
    assert f"{next(iter(fields))}=" in why and "(expected " in why, why    # the answer itself is judged
    assert bridge.store == [], "a wrong code is revoked all the same"
    assert_no_code_kept(outcomes)


def test_more_codes_than_asked_for_is_red_and_every_one_is_revoked():
    bridge = Bridge(made=(CODE, OTHER))
    outcomes = drive(bridge)
    assert "2 codes" in red(outcomes, MAKE) and bridge.store == []
    assert_no_code_kept(outcomes)


def test_a_count_that_does_not_match_is_red():
    assert "count=2" in red(drive(Bridge(count=2)), MAKE)


def test_a_code_the_list_does_not_hold_is_red():
    assert "0 times" in red(drive(Bridge(listed=False)), MAKE)


@pytest.mark.parametrize("fields", [{"status": "expired"}, {"note": "another"}], ids=["status", "note"])
def test_a_list_that_reads_the_new_code_differently_is_red(fields):
    why = red(drive(Bridge(list_fields=fields)), MAKE)
    assert "the list holds" in why and repr(next(iter(fields.values()))) in why, why


def test_a_list_that_cannot_be_read_is_red_and_no_pass():
    outcomes = drive(Bridge(list_ok=False))
    assert "could not be read" in red(outcomes, MAKE) and "could not be read" in red(outcomes, DROP)


def test_a_revoked_code_that_is_still_listed_is_red():
    outcomes = drive(Bridge(keeps=True))
    assert "still listed" in red(outcomes, DROP)


def test_a_refusal_that_repeats_the_code_keeps_it_nowhere():
    outcomes = drive(Bridge(revoke_error=f"HTTP 500: DELETE /api/v1/admin/invite-codes/{CODE} failed"))
    assert D.CODE_STAND_IN in red(outcomes, DROP)
    assert_no_code_kept(outcomes)


def test_an_answer_of_another_shape_keeps_no_value():
    outcomes = drive(Bridge(answer={"code": CODE, "count": 1}))
    assert "missing keys" in red(outcomes, MAKE)
    assert_no_code_kept(outcomes)
