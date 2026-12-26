"""V0688 87-FU point 22: the event of a direct release of stakes carries the release's own key.

An administrator's direct release (admin_did alone) had the key `force_unstake:admin:<admin>:<agent>`, so a second release of the same agent by the
same administrator was dropped as a repeat and sent no event. A release that serves an enforcement action or a slash keeps its key by that
reference: a retry of the same step must still be one event. Uses the slash-order test's doubles (the TEG, the database, the emitter).
"""
from __future__ import annotations

import pytest

from tests.test_one_slash_order_v0658 import World, _run


@pytest.fixture(autouse=True)
def _no_funds_holds(monkeypatch):
    from tests._doubles import no_funds_holds
    no_funds_holds(monkeypatch)


def _release(w, did, **kw):
    from agentvault_registry.services import force_unstake as fu
    return _run(fu.get_force_unstake_service().force_unstake_for_slash(db=w.db, agent_did=did, required_amount=9, **kw))


def _keys(w):
    return [r["idempotency_key"] for r in w.emitter.of_type("StakeForceUnstaked")]


def test_two_direct_releases_by_one_administrator_send_two_events(monkeypatch):
    w = World(monkeypatch)
    d = w.agent(w.developer(), "staker", liquid=0, locked=100)
    _release(w, d.did, admin_did="did:developer:1", reason="first")
    _release(w, d.did, admin_did="did:developer:1", reason="second")
    keys = _keys(w)
    assert len(keys) == 2 and keys[0] != keys[1], keys
    assert all(k.startswith("force_unstake:force-unstake-") and k.endswith(f":{d.did}") for k in keys), keys


def test_a_release_for_an_enforcement_action_keeps_its_key_so_a_retry_is_one_event(monkeypatch):
    w = World(monkeypatch)
    d = w.agent(w.developer(), "staker", liquid=0, locked=100)
    _release(w, d.did, admin_did="did:developer:1", enforcement_action_id="ea-1", reason="x")
    _release(w, d.did, admin_did="did:developer:1", enforcement_action_id="ea-1", reason="x")
    keys = [k for k in _keys(w)]
    assert keys and set(keys) == {f"force_unstake:ea-1:{d.did}"}, keys
