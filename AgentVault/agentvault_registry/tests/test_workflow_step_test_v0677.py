"""V0677 77-WF3 follow-ups (session-code's second review, work room seq 2804; session-lead seq 2724), pure, so CI runs them:

1. A step's test is checked for size at create as the A10 hook checks it at the post (services/acceptance.MAX_AGREEMENT_BYTES, measured
   with the binding the registry adds there), so a run is refused up front rather than parking at the post.
2. While GUILD_ACCEPTANCE_MODE is off a step still posts without its test (an order's terms are fixed when it is posted), and the run says
   so for each step that carries one, from the create answer on: "agreed tests are off on this registry: this step's test will not bind its
   order".
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from agentvault_registry.services import acceptance as acc
from agentvault_registry.services import workflows as W

SMALL = {"kind": "schema", "params": {"schema": {"type": "object"}}}


def _big(n):
    # an attestor's test: its params carry no limit of their own (a schema's do, 16,000 bytes), so the agreement's size alone decides
    return {"kind": "attested", "checker": {"kind": "agent", "did": "did:theprotocol:eu.test:attestor"}, "params": {"note": "x" * n}}


def test_a_test_larger_than_the_post_takes_is_refused_at_create():
    W.step_test({"test": SMALL}, "s1", org=True)                               # a small one is taken
    with pytest.raises(HTTPException) as e:
        W.step_test({"test": _big(acc.MAX_AGREEMENT_BYTES)}, "s1", org=True)
    assert e.value.status_code == 422 and "larger than" in str(e.value.detail) and "step s1" in str(e.value.detail)


def test_a_test_that_fits_only_without_its_binding_is_refused_too():
    # the post measures the agreement WITH the binding it writes, so the create check counts a full-size one
    n = acc.MAX_AGREEMENT_BYTES - len(acc.qr.canonical(_big(0))) - 20        # under the limit alone, over it once bound
    doc = _big(n)
    assert len(acc.qr.canonical(doc)) <= acc.MAX_AGREEMENT_BYTES
    with pytest.raises(HTTPException) as e:
        W.step_test({"test": doc}, "s1", org=True)
    assert "larger than" in str(e.value.detail)


@pytest.mark.parametrize("mode, note", [("off", W.TESTS_OFF), ("on", None), ("shadow", None)])
def test_an_unposted_steps_test_says_it_will_not_bind_while_agreed_tests_are_off(monkeypatch, mode, note):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", mode)
    v = W._test_view({"test": SMALL}, None)
    assert v["agreed"] is None and v["note"] == note
    assert W.TESTS_OFF == "agreed tests are off on this registry: this step's test will not bind its order"
