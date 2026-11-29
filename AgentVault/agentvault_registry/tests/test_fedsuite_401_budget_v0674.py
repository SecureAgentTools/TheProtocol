"""V0674 74-TB (Guild gwo_baf489de5a39f40d5d5db497): the 401 contract test's budget is for its CALL, not its login.

V0673's pair proof, second run: error_401_has_rfc7807_fields took 23 to 26 s on a 20 s budget (once no status after 52 s) while the same
401 answers in 0.04 s asked directly. The test timed its admin login (a docker exec and a password check) inside the budget it gives the
call, and kept nothing about where the time went. Now the login is the test's setup (`warm`, outside `assert_within`), and the state keeps
what the call spent.

This file imports nothing of the new hop module at its top: its first test is the control, and on the cut's own tree it must fail for
the right reason (the login counted in the budget), not for an import error."""
from __future__ import annotations

import asyncio
import importlib
import time

import pytest


LOGIN_S = 0.50


class _FakeClient:
    """An MCP client whose admin login costs LOGIN_S the first time (warm, or the first call when nobody warmed) and whose
    adminRequest answers a 401 envelope at once. `times` is accepted as the real client does."""

    def __init__(self, call_s: float = 0.0, slow_verdict: str = ""):
        self._jwt = None
        self.order = []
        self.call_s = call_s
        self.slow_verdict = slow_verdict

    async def _login(self):
        if self._jwt is None:
            await asyncio.sleep(LOGIN_S)
            self._jwt = "jwt"

    async def warm(self) -> int:
        self.order.append("warm")
        t = time.monotonic()
        await self._login()
        return int((time.monotonic() - t) * 1000)

    async def call(self, tool, arguments=None, *, timeout=30, expect_error=False, times=None, **_kw):
        self.order.append("call")
        await self._login()                    # the OLD shape: a call nobody warmed pays the login inside itself
        if self.call_s:
            await asyncio.sleep(self.call_s)
        if times is not None:
            times.total_ms = int(self.call_s * 1000)
            if self.slow_verdict:
                times.slow = {"verdict": self.slow_verdict, "probes": {}}
        return {"status_code": 401, "response": {"type": "about:blank", "title": "Unauthorized", "detail": "x", "status": 401}}


def _rig(client):
    from agentvault_registry.api_tests.federation_suite.rig import FederationTestRig
    rig = FederationTestRig()
    rig.mcp = lambda label: client
    return rig


def _the_test():
    mod = importlib.import_module("agentvault_registry.api_tests.federation_suite.tests.test_error_contract_rfc7807")
    return mod.test_rfc7807_401


def test_the_login_is_not_part_of_what_the_budget_measures():
    """RED on the cut: the call paid the login inside `assert_within`, so the measured time read the login's 0.3 s as the call's."""
    client = _FakeClient()
    res = asyncio.run(_the_test()(_rig(client)))
    assert res.passed
    assert res.elapsed_sec < LOGIN_S / 2, f"the timed call read {res.elapsed_sec:.2f} s: the login ({LOGIN_S} s) was counted in it"


def test_the_login_runs_first_as_the_tests_setup():
    client = _FakeClient()
    res = asyncio.run(_the_test()(_rig(client)))
    assert client.order[0] == "warm" and "call" in client.order[1:]
    assert res.last_state["setup_login_ms"] >= int(LOGIN_S * 1000) - 50, "the login's time is kept as the setup's, apart from the call's"


def test_what_the_call_spent_is_kept_in_the_state():
    client = _FakeClient(call_s=0.05)
    res = asyncio.run(_the_test()(_rig(client)))
    call = res.last_state["call"]
    assert call["total_ms"] >= 40 and call["tool"] == ""   # the fake sets total only; the real client names the tool (tested with the real client)
    assert res.last_state["status_code"] == 401


def test_a_slow_call_says_which_hop_in_the_failure_detail():
    client = _FakeClient(call_s=0.2, slow_verdict="the call took 22.0 s; slow: docker daemon: exec create 11.0 s and inspect 10.0 s")
    mod = importlib.import_module("agentvault_registry.api_tests.federation_suite.tests.test_error_contract_rfc7807")
    # an answer that is not the 401 contract, so the poll runs its budget out and the failure detail is written
    async def _bad(tool, arguments=None, **kw):
        client.order.append("call")
        if kw.get("times") is not None:
            kw["times"].slow = {"verdict": client.slow_verdict, "probes": {}}
        return {"status_code": 500, "response": {}}
    client.call = _bad
    rig = _rig(client)
    # a short budget: the registered test's own is 20 s, so drive assert_within through the same test with a patched budget
    orig = rig.assert_within

    async def _short(**kw):
        kw["budget_sec"] = 1.2
        return await orig(**kw)
    rig.assert_within = _short
    res = asyncio.run(mod.test_rfc7807_401(rig))
    assert not res.passed
    assert "why: the call took 22.0 s; slow: docker daemon" in (res.failure_detail or "")


@pytest.mark.parametrize("name", ["test_rfc7807_404", "test_rfc7807_422"])
def test_the_404_and_422_tests_pay_no_login_inside_their_budgets_either(name):
    """The test that ran first on a client paid the login inside its own budget (measured live: the 404 test read 714 ms where the
    401 read 101). Same setup, same rule, for all three tests of the category."""
    mod = importlib.import_module("agentvault_registry.api_tests.federation_suite.tests.test_error_contract_rfc7807")

    class _C(_FakeClient):
        async def call(self, tool, arguments=None, *, timeout=30, expect_error=False, times=None, **_kw):
            await self._login()
            body = {"type": "about:blank", "title": "x", "detail": "x", "status": 404}
            return {"status_code": 422 if name.endswith("422") else 404, "response": body}
    client = _C()
    res = asyncio.run(getattr(mod, name)(_rig(client)))
    assert res.passed and client.order[0] == "warm"
    assert res.elapsed_sec < LOGIN_S / 2
