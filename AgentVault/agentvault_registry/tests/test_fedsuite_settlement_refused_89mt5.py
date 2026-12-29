"""89-MT5: the settlement every registry refuses is read, closed and not closed twice (a pair only).

A scripted pair answers as the routes do (routers/federation_disputes, crud_disputes' refused branch,
routers/admin_agents' hard delete).
"""
from __future__ import annotations

import asyncio
from typing import Dict

import pytest

from agentvault_registry.api_tests.federation_suite import skip_codes, throwaways
from agentvault_registry.schemas import AgentHardDeleteRequest
from agentvault_registry.api_tests.federation_suite.rig import PreconditionUnmet
from agentvault_registry.api_tests.federation_suite.tests import test_cross_registry_settlement_reject as reject
from agentvault_registry.api_tests.federation_suite.tests import test_cross_registry_settlement_refused as flow
from tests._binds import bind_problem

SID = "5d1c2b0e-3f9a-4c8e-9b7d-2a6f1e0c4d33"
ADMIN_MAIL = "an-administrator@example.com"      # the close's answer names who closed; no evidence may carry it
LEGS = {"the_origin_mirrors_the_defendant", "the_origin_takes_the_dispute", "the_evidence_names_the_amount",
        "the_defendants_home_no_longer_holds_it", "the_ruling_ends_refused_by_every_peer",
        "getFederationDisputeSettlement_reads_it_refused", "the_home_holds_no_settlement_of_it",
        "closeDisputeSettlement_closes_it", "the_settlement_reads_closed", "a_second_close_is_refused"}


class _Legs:
    def __init__(self):
        self.seen: Dict[str, bool] = {}
        self.evidence: list = []

    def check(self, name, ok, evidence=None):
        self.seen[name] = bool(ok)
        self.evidence.append(str(evidence))
        return bool(ok)


def _drive(monkeypatch, *, deletes=True, outcome="refused", home_holds=False, no_list=False, url_left=False,
           unaudited=False, stays=False, closes_twice=False):
    st = {"origin": None, "deleted": False, "calls": []}

    async def call(rig, label, tool, args):
        st["calls"].append((label, tool))
        why = bind_problem(tool, args, admin=label in reject._ADMIN.values())   # what the dispatcher refuses first
        if why:
            return None, f"HTTP 400: {why}"
        if tool == "createAgent":
            tag = "c" if label == reject._A else "d"
            return {"did": f"did:theprotocol:{tag}", "client_id": "c", "client_secret": "s"}, None
        if tool == "getAgentToken":
            return {"access_token": "jwt"}, None
        if tool == "submitDispute":
            assert not st["deleted"], "it deleted the defendant before the origin held the dispute"
            return {"id": 276}, None
        if tool == "submitDisputeEvidence":
            return {"ok": True}, None
        if tool == "deleteAdminAgent":
            assert label == reject._ADMIN[reject._B]
            assert args["agent_did"] == args["confirm_did"] == "did:theprotocol:d"
            AgentHardDeleteRequest(reason=args["reason"], confirm_did=args["confirm_did"])   # the route's own body
            if not deletes:
                return None, "HTTP 400: Cannot hard-delete agent involved in open disputes"
            st["deleted"] = True
            return {"agent_did": "did:theprotocol:d", "action": "hard_delete", "status": "deleted"}, None
        if tool == "updateDisputeRuling":
            assert st["deleted"], "it ruled while the home still held the defendant"
            st["origin"] = "REFUSED" if outcome == "refused" else "PENDING_SLASH"
            comp = {"settlement_id": SID, "settlement_status": outcome, "reason": "every peer registry refused"}
            if outcome == "not_delivered":
                comp["reason"] = "CROSS_REGISTRY_SETTLEMENT_DELIVERY is off on this registry"
            return {"compensation": comp}, None
        if tool == "getFederationDisputeSettlement":
            assert label == reject._A and args == {"settlement_id": SID}
            return {"settlement": {"id": SID, "status": st["origin"], "dispute_id": 276,
                                   "defendant_registry_url": "https://peer.example" if url_left else ""}}, None
        if tool == "getFederationDisputeSettlements":
            assert label == reject._B
            if no_list:
                return {"detail": "nothing"}, None
            mine = [{"id": SID, "defendant_did": "did:theprotocol:d", "dispute_id": 276}] if home_holds else []
            return {"settlements": mine + [{"id": "x", "defendant_did": "did:theprotocol:other", "dispute_id": 1}]}, None
        if tool == "closeDisputeSettlement":
            assert label == reject._A and args["reason"]
            if st["origin"] == "CLOSED" and not closes_twice:
                return None, f"HTTP 409: Settlement {SID} is CLOSED: a settlement that moved money is not closed"
            previous = st["origin"]
            if not stays:
                st["origin"] = "CLOSED"
            return {"settlement_id": SID, "status": "CLOSED", "previous_status": previous, "closed_by": ADMIN_MAIL,
                    "audit_recorded": not unaudited}, None
        raise AssertionError(f"unexpected call {label} {tool}")

    async def rest(rig, method, endpoint, label, body=None, jwt=None):
        return 200, {"agent_did": "did:theprotocol:d", "is_active": True}

    async def until(fn, sec):
        return await fn()

    legs, made, retired = _Legs(), [], []

    async def run(rig, planned, title, body):
        assert set(planned) == LEGS
        await body(legs, made, [])
        return legs

    async def back(rig, did, label):
        assert (did, label) == ("did:theprotocol:d", reject._B) and not st["deleted"]
        return None

    for mod in (flow, reject):
        monkeypatch.setattr(mod, "_call", call)
    monkeypatch.setattr(reject, "_rest", rest)
    monkeypatch.setattr(flow, "_until", until)
    monkeypatch.setattr(flow, "_run", run)
    monkeypatch.setattr(throwaways, "made", lambda label, did: None)
    monkeypatch.setattr(throwaways, "retired", retired.append)
    monkeypatch.setattr(throwaways, "return_balance", back)
    monkeypatch.setenv(flow.EPHEMERAL_ENV, "true")
    asyncio.run(flow.test_xframe_settlement_refused_and_closed(None))
    return legs, made, retired, st


def test_on_a_pair_every_leg_holds_and_the_deleted_agent_is_left_alone(monkeypatch):
    legs, made, retired, st = _drive(monkeypatch)
    assert set(legs.seen) == LEGS and all(legs.seen.values()), legs.seen
    assert made == [(reject._A, "did:theprotocol:c")] and retired == ["did:theprotocol:d"]
    assert not [e for e in legs.evidence if ADMIN_MAIL in e]


@pytest.mark.parametrize("fault,leg", [
    ({"home_holds": True}, "the_home_holds_no_settlement_of_it"),
    ({"no_list": True}, "the_home_holds_no_settlement_of_it"),
    ({"url_left": True}, "getFederationDisputeSettlement_reads_it_refused"),
    ({"unaudited": True}, "closeDisputeSettlement_closes_it"),
    ({"stays": True}, "the_settlement_reads_closed"),
    ({"closes_twice": True}, "a_second_close_is_refused"),
])
def test_each_defect_is_red_at_its_own_leg(monkeypatch, fault, leg):
    legs, _m, _r, _st = _drive(monkeypatch, **fault)
    red = [name for name, ok in legs.seen.items() if not ok]
    assert red[0] == leg and (fault.get("stays") or red == [leg]), legs.seen


def test_a_home_that_will_not_delete_stops_the_flow_and_keeps_the_agent_for_the_cleanup(monkeypatch):
    legs, made, retired, st = _drive(monkeypatch, deletes=False)
    assert legs.seen["the_defendants_home_no_longer_holds_it"] is False
    assert (reject._B, "did:theprotocol:d") in made and retired == []
    assert "updateDisputeRuling" not in [t for _l, t in st["calls"]]


def test_a_request_that_is_not_refused_is_red_and_nothing_is_closed(monkeypatch):
    legs, _m, _r, st = _drive(monkeypatch, outcome="pending_remote_slash")
    assert legs.seen["the_ruling_ends_refused_by_every_peer"] is False
    assert "closeDisputeSettlement" not in [t for _l, t in st["calls"]]


def test_an_origin_that_sends_nothing_is_not_measured(monkeypatch):
    with pytest.raises(PreconditionUnmet) as e:
        _drive(monkeypatch, outcome="not_delivered")
    assert skip_codes.classify_skip(str(e.value)) == "settlement_origin_internal"


def test_a_standing_frame_skips_it_named(monkeypatch):
    monkeypatch.delenv(flow.EPHEMERAL_ENV, raising=False)
    with pytest.raises(PreconditionUnmet) as e:
        asyncio.run(flow.test_xframe_settlement_refused_and_closed(None))
    assert skip_codes.classify_skip(str(e.value)) == "pair_only"
    assert skip_codes.BASELINE_SKIPS["pair_only"] == 2


@pytest.fixture(autouse=True)
def _leave_a_current_event_loop():
    yield
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())
