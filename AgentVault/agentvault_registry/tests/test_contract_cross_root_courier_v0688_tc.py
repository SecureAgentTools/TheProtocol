"""V0688 87-TC (5a): the contract routes of the client's registry (contract-digest, contracts-for-peer, contract-command) answer a frame of a
partner root, as the home of a provider that works for one of this registry's clients.

A partner's registry speaks for its own agents and for nobody else, and only for the provider's three acts (accept, hand in, cancel). Which
registry a contract is addressed to is decided by the WHOLE host of the provider's home, never by a name that begins like it; what a request says
about that registry's address is never read; the provider's home bond is not read for it (a bond is slashed by the network that holds it, and the
room kept at the accept stands for it); with the switch off, or for a registry that is not a frame of a partner root, nothing here changes.
"""
from __future__ import annotations

import types

import pytest
from fastapi import HTTPException

from agentvault_registry.services import contract_cross_root as cx
from agentvault_registry.services.guild_cross_root import Caller
from tests.test_twoagent_g2_contract_relay import (CID, CLIENT, _applied_calls, _cmd, _contract_row, _DB, _Res, _run, _wire_receiver, cf, ctr,  # noqa: F401
                                                    xf)

PARTNER_SVID = "spiffe://partner.example/service/registry"
PARTNER = Caller(trust_domain="partner.example", name="partner-eu", base_url="https://registry.partner.example", root="partner-root.example")
THEIRS = "did:theprotocol:partner.example:0a1b2c3d-0000-4000-8000-000000000002"
OTHER_FRAME = "did:theprotocol:third.example:0a1b2c3d-0000-4000-8000-000000000009"
HOME = "https://registry.partner.example:8443"


@pytest.fixture()
def partner(monkeypatch):
    """The caller is the registry of the partner's frame; `who.value` is what partner_caller answers."""
    from agentvault_registry.services import treaty_acts
    monkeypatch.setattr(treaty_acts, "mode", lambda act: "on")
    who = types.SimpleNamespace(value=PARTNER, asked=[])

    async def partner_caller(db, spiffe):
        who.asked.append(spiffe)
        return who.value
    monkeypatch.setattr(cx, "partner_caller", partner_caller)
    return who


def row(**kw):
    return _contract_row(**{"provider_did": THEIRS, "counterparty_home_registry": HOME, **kw})


def command(db, action="offer.accept", actor=THEIRS, payload=None, svid=PARTNER_SVID):
    return cf.contract_command(_cmd(action, actor, payload), peer_spiffe=svid, db=db)


def bond(monkeypatch):
    seen = []
    from agentvault_registry.services import reputation_bond as rb

    def escrow(site):
        seen.append(("cross_root_escrow", site))
        return {"decision": "cross_root_escrow"}
    monkeypatch.setattr(rb, "cross_root_escrow", escrow)
    return seen


# -- contract-command -----------------------------------------------------------------------------------------------------------------------

def test_a_partners_registry_accepts_for_its_own_provider_and_the_bond_of_its_home_is_not_read(monkeypatch, partner):
    db, audits = _wire_receiver(monkeypatch, row=row())
    calls, escrow = _applied_calls(monkeypatch), bond(monkeypatch)
    out = _run(command(db))
    assert out["applied"] is True and out["action"] == "offer.accept"
    assert [c[:1] for c in calls] == [("gate",), ("accept",)]                          # the enforcement gate still runs; the bond gate does not
    assert calls[0][1] == "contract_accept" and calls[1] == ("accept", CID, THEIRS)
    assert escrow == [("cross_root_escrow", "contract_accept")]
    event, actor, payload = audits[-1]
    assert event == "xframe_offer_accept" and actor == THEIRS and payload["partner_frame"] == "partner.example"
    assert partner.asked == [PARTNER_SVID]


@pytest.mark.parametrize("action, payload, called", [
    ("milestone.submit", {"seq": 2, "deliverable": {"url": "https://x"}}, "submit"),
    ("contract.cancel", None, "cancel"),
])
def test_a_partners_registry_hands_in_work_and_cancels_for_its_own_provider(monkeypatch, partner, action, payload, called):
    db, _audits = _wire_receiver(monkeypatch, row=row())
    calls = _applied_calls(monkeypatch)

    async def cancel(db_, cid, did):
        calls.append(("cancel", cid, did))
        return {"status": "cancelled"}
    monkeypatch.setattr(ctr, "cancel_as", cancel, raising=False)
    out = _run(command(db, action, payload=payload))
    assert out["applied"] is True and called in [c[0] for c in calls]


def test_a_partners_registry_speaks_for_its_own_agents_and_for_nobody_else(monkeypatch, partner):
    db, _audits = _wire_receiver(monkeypatch, row=row(provider_did=OTHER_FRAME))
    calls = _applied_calls(monkeypatch)
    with pytest.raises(HTTPException) as caught:
        _run(command(db, actor=OTHER_FRAME))
    assert caught.value.status_code == 403
    assert OTHER_FRAME in caught.value.detail and "partner.example" in caught.value.detail and "own agents only" in caught.value.detail
    assert [c for c in calls if c[0] in ("accept", "submit")] == []


def test_a_partners_registry_does_not_relay_for_a_contract_that_is_addressed_to_another_host(monkeypatch, partner):
    db, _audits = _wire_receiver(monkeypatch, row=row(counterparty_home_registry="https://registry.elsewhere.example"))
    calls = _applied_calls(monkeypatch)
    with pytest.raises(HTTPException) as caught:
        _run(command(db))
    assert caught.value.status_code == 403 and "provider's own registry" in caught.value.detail
    assert [c for c in calls if c[0] == "accept"] == []


def test_a_host_that_begins_like_the_partners_is_another_host(monkeypatch, partner):
    partner.value = Caller(trust_domain="partner.example", name="p", base_url="https://eu.partner.example", root="r")
    db, _audits = _wire_receiver(monkeypatch, row=row(counterparty_home_registry="https://eu.theprotocol.cloud"))
    calls = _applied_calls(monkeypatch)
    with pytest.raises(HTTPException) as caught:
        _run(command(db))
    assert caught.value.status_code == 403 and [c for c in calls if c[0] == "accept"] == []


def _no_agent_home(monkeypatch, word):
    """AGENT_HOME_MODE set to `word`, and the function of services/agent_home turned into a tripwire: it refuses a partner's registry outside the audit lane."""
    from agentvault_registry.services import agent_home
    monkeypatch.setenv(agent_home.MODE_ENV, word)

    async def never(*args, **kwargs):
        raise AssertionError("services/agent_home was asked")
    monkeypatch.setattr(agent_home, "require", never)


@pytest.mark.parametrize("word", ["shadow", "enforce"])
def test_the_partner_branch_has_the_same_verdicts_in_both_modes_of_the_agent_home_check(monkeypatch, partner, word):
    """V0688 89-AH: the partner branch is ruled by the contract's own record and the treaty, not by AGENT_HOME_MODE (services/agent_home_routes)."""
    _no_agent_home(monkeypatch, word)
    bond(monkeypatch)
    db, _audits = _wire_receiver(monkeypatch, row=row())
    calls = _applied_calls(monkeypatch)
    assert _run(command(db))["applied"] is True and ("accept", CID, THEIRS) in calls          # its own provider, at its own address: let through
    for contract, actor, said in (
            (row(provider_did=OTHER_FRAME), OTHER_FRAME, "own agents only"),                                          # another trust domain's agent
            (row(counterparty_home_registry="https://registry.elsewhere.example"), THEIRS, "provider's own registry")):   # another host's contract
        db, _audits = _wire_receiver(monkeypatch, row=contract)
        calls = _applied_calls(monkeypatch)
        with pytest.raises(HTTPException) as caught:
            _run(command(db, actor=actor))
        assert caught.value.status_code == 403 and said in caught.value.detail
        assert [c for c in calls if c[0] == "accept"] == []


def test_the_tripwire_fires_for_a_registry_of_this_network(monkeypatch, partner):
    partner.value = None
    _no_agent_home(monkeypatch, "shadow")
    db, _audits = _wire_receiver(monkeypatch, row=_contract_row())
    _applied_calls(monkeypatch)
    from tests.test_twoagent_g2_contract_relay import ASIA_SVID, PROVIDER
    with pytest.raises(AssertionError, match="services/agent_home was asked"):
        _run(cf.contract_command(_cmd("offer.accept", PROVIDER), peer_spiffe=ASIA_SVID, db=db))


def test_a_partners_registry_does_not_relay_the_clients_acts(monkeypatch, partner):
    db, _audits = _wire_receiver(monkeypatch, row=row())
    calls = _applied_calls(monkeypatch)
    with pytest.raises(HTTPException) as caught:
        _run(command(db, actor=CLIENT))
    assert caught.value.status_code == 403 and "Only the provider's actions are relayed" in caught.value.detail
    assert [c for c in calls if c[0] == "accept"] == []


def test_only_the_three_acts_of_a_provider_are_relayed(monkeypatch, partner):
    db, _audits = _wire_receiver(monkeypatch, row=row())
    _applied_calls(monkeypatch)
    for action in ("milestone.accept", "milestone.release", "offer.decline", "dispute.file"):
        with pytest.raises(HTTPException) as caught:
            _run(command(db, action))
        assert caught.value.status_code == 400 and "not relayable" in caught.value.detail


def test_a_registry_that_is_not_a_partner_is_matched_by_its_name_as_before(monkeypatch, partner):
    partner.value = None
    db, _audits = _wire_receiver(monkeypatch, row=_contract_row())              # the contract of the two-agent trial: provider on 'asia'
    calls = _applied_calls(monkeypatch)
    from tests.test_twoagent_g2_contract_relay import ASIA_SVID, PROVIDER
    out = _run(cf.contract_command(_cmd("offer.accept", PROVIDER), peer_spiffe=ASIA_SVID, db=db))
    assert out["applied"] is True and ("accept", CID, PROVIDER) in calls


def test_a_partner_that_no_switch_serves_has_no_name_among_the_registries_of_this_network(monkeypatch, partner):
    partner.value = None                                                         # the switch is off (or the treaty does not serve the act)
    db, _audits = _wire_receiver(monkeypatch, row=row())
    calls = _applied_calls(monkeypatch)
    with pytest.raises(HTTPException) as caught:
        _run(command(db))
    assert caught.value.status_code == 403 and [c for c in calls if c[0] == "accept"] == []


# -- contract-digest ------------------------------------------------------------------------------------------------------------------------

def digest(db, svid=PARTNER_SVID):
    return cf.contract_digest(cid=CID, peer_spiffe=svid, db=db)


@pytest.fixture()
def envelope(monkeypatch):
    async def signed(db, r, seq, *, agreed=False):
        return {"digest": f"digest-of-{r['id']}", "cid": r["id"], "seq": seq, "payload": {}}
    monkeypatch.setattr(xf, "signed_envelope_for", signed)


def test_the_digest_of_a_contract_that_names_the_partners_host_is_read_by_that_partner(monkeypatch, partner, envelope):
    db, _a = _wire_receiver(monkeypatch)
    db.answers = [("COALESCE(MAX(seq)", _Res(scalar=4)), ("FROM contracts c WHERE c.id", _Res(row=row()))]
    out = _run(digest(db))
    assert out["cid"] == CID and out["seq"] == 4 and out["digest"] == f"digest-of-{CID}"


def test_the_digest_of_a_contract_of_another_host_is_unknown_to_a_partner(monkeypatch, partner, envelope):
    _wire_receiver(monkeypatch)
    db = _DB([("COALESCE(MAX(seq)", _Res(scalar=4)),
              ("FROM contracts c WHERE c.id", _Res(row=row(counterparty_home_registry="https://registry.elsewhere.example")))])
    with pytest.raises(HTTPException) as caught:
        _run(digest(db))
    assert caught.value.status_code == 404 and caught.value.detail == "Unknown contract"


def test_the_digest_of_a_contract_whose_provider_is_homed_on_another_frame_is_unknown_to_a_partner_of_the_same_host(monkeypatch, partner, envelope):
    """The list asks that the provider is homed on the caller's own frame, and so does the digest: a contract is read by the frame whose agent works."""
    _wire_receiver(monkeypatch)
    db = _DB([("COALESCE(MAX(seq)", _Res(scalar=4)), ("FROM contracts c WHERE c.id", _Res(row=row(provider_did=OTHER_FRAME)))])
    with pytest.raises(HTTPException) as caught:
        _run(digest(db))
    assert caught.value.status_code == 404 and caught.value.detail == "Unknown contract"


# -- contracts-for-peer -----------------------------------------------------------------------------------------------------------------------

def for_peer(db, svid=PARTNER_SVID):
    return cf.contracts_for_peer(since_seq=0, limit=200, peer_spiffe=svid, db=db)


def test_a_partner_reads_the_contracts_that_name_its_host_and_whose_provider_is_homed_on_its_frame_and_no_others(monkeypatch, partner, envelope):
    _wire_receiver(monkeypatch)
    theirs = row(id="ctr_theirs")
    other_host = row(id="ctr_other_host", counterparty_home_registry="https://registry.elsewhere.example")
    other_frame = row(id="ctr_other_frame", provider_did=OTHER_FRAME)
    local = _contract_row(id="ctr_local", counterparty_home_registry="asia")
    db = _DB([("COALESCE(MAX(seq)", _Res(scalar=4)),
              ("WHERE counterparty_home_registry IS NOT NULL", _Res(rows=[theirs, other_host, other_frame, local]))])
    out = _run(for_peer(db))
    assert out["caller"] == "partner-eu" and out["count"] == 1
    assert [e["cid"] for e in out["contracts"]] == ["ctr_theirs"]


def test_a_contract_with_no_provider_is_not_handed_to_a_partner(monkeypatch, partner, envelope):
    _wire_receiver(monkeypatch)
    db = _DB([("COALESCE(MAX(seq)", _Res(scalar=4)),
              ("WHERE counterparty_home_registry IS NOT NULL", _Res(rows=[row(id="ctr_open", provider_did=None)]))])
    assert _run(for_peer(db))["contracts"] == []


def test_the_pull_of_a_registry_of_this_network_is_answered_as_before(monkeypatch, partner, envelope):
    partner.value = None
    _wire_receiver(monkeypatch)
    from tests.test_twoagent_g2_contract_relay import ASIA_SVID
    db = _DB([("COALESCE(MAX(seq)", _Res(scalar=4)),
              ("WHERE counterparty_home_registry IS NOT NULL", _Res(rows=[_contract_row(id="ctr_asia"), row(id="ctr_partner")]))])
    out = _run(for_peer(db, ASIA_SVID))
    assert out["caller"] == "asia" and [e["cid"] for e in out["contracts"]] == ["ctr_asia"]


# -- who is a partner's registry: the act's own switch --------------------------------------------------------------------------------------

@pytest.mark.parametrize("modes, reads", [
    ({"guild": "on", "contracts": "off"}, False),         # the Guild's switch does not open the contract routes
    ({"guild": "off", "contracts": "on"}, True),          # and the contracts switch opens them alone
    ({"guild": "off", "contracts": "closing"}, True),     # a treaty that winds down still serves the accepted work
])
def test_the_caller_is_read_only_while_the_acts_own_switch_is_not_off(monkeypatch, modes, reads):
    from agentvault_registry.routers import teg_integration as ti
    from agentvault_registry.services import guild_cross_root as gcr
    from agentvault_registry.services import treaty_acts
    asked = []

    async def rows_held():
        asked.append("read")
        return False                                       # no partner row at all: the answer after the read is None
    monkeypatch.setattr(treaty_acts, "mode", lambda act: modes[act])
    monkeypatch.setattr(ti, "_partner_rows_held", rows_held)
    assert _run(gcr.caller(None, PARTNER_SVID, act="contracts")) is None
    assert bool(asked) is reads


def test_a_caller_that_the_treaty_does_not_serve_is_refused_in_the_acts_own_words(monkeypatch):
    from agentvault_registry.core import federation_auth
    from agentvault_registry.routers import teg_integration as ti
    from agentvault_registry.services import guild_cross_root as gcr
    from agentvault_registry.services import treaty_acts

    async def held():
        return True

    async def rows_of(db, domain):
        return [types.SimpleNamespace(status="ACTIVE", peer_type="partner", licence_state="severed", name="p", base_url="https://registry.partner.example",
                                      trust_domain=domain)]
    monkeypatch.setattr(treaty_acts, "mode", lambda act: "on")
    monkeypatch.setattr(treaty_acts, "is_served", lambda act, state: False)
    monkeypatch.setattr(ti, "_partner_rows_held", held)
    monkeypatch.setattr(ti, "_rows_of_trust_domain", rows_of)
    monkeypatch.setattr(ti, "_is_partner_row", lambda r: True)
    monkeypatch.setattr(federation_auth, "identity_is_peer_row", lambda spiffe, row: True)
    with pytest.raises(HTTPException) as caught:
        _run(gcr.caller(None, PARTNER_SVID, act="contracts"))
    assert caught.value.status_code == 403 and "only that registry asks about contracts here" in caught.value.detail


# -- an accept that took nothing ages out: the rooms end with it ------------------------------------------------------------------------------

class _Standing:
    def __init__(self, row, setting_aside=True):
        self.row, self.setting_aside = row, setting_aside


def _reaper_run(monkeypatch, *, stamp, against=None):
    """_end_accept(db, cid, None) on a contract an accept claimed and that took nothing; returns (result, what ran, the update's SQL)."""
    from agentvault_registry.background_tasks import contract_reaper as reaper
    from agentvault_registry.services import contract_settlement as cs
    ran, sql = [], []

    async def lock(db, cid):
        return _Standing({"id": cid, "total_amount": "60", "cross_root": stamp})

    async def give_back(db, cid, why):
        ran.append(("give_back", cid, why))
        return against

    async def audit(db, cid, seq, ev, actor, payload):
        ran.append(("audit", ev))

    async def next_seq(db, cid):
        return 9
    monkeypatch.setattr(cs, "lock_contract", lock)
    monkeypatch.setattr(cs, "audit", audit)
    monkeypatch.setattr(cs, "next_seq", next_seq)
    monkeypatch.setattr(cx, "give_back", give_back)

    class DB:
        async def execute(self, clause, params=None):
            sql.append(str(clause))
            return _Res(scalar=True)

        async def commit(self):
            ran.append(("commit",))

        async def rollback(self):
            ran.append(("rollback",))
    return _run(reaper._end_accept(DB(), "ctr_aged", None)), ran, sql


def test_a_crossing_accept_that_aged_out_ends_its_rooms_and_forgets_the_stamp(monkeypatch):
    stamp = {"home_root": "a", "host_root": "b", "treaty": "t"}
    out, ran, sql = _reaper_run(monkeypatch, stamp=stamp)
    assert out == 1
    assert ran[0][0] == "give_back" and ran[0][1] == "ctr_aged"
    update = [s for s in sql if "UPDATE contracts SET status='offered'" in s][0]
    assert "cross_root=NULL" in update.replace(" ", "")
    assert ("audit", "escrow_reverted") in ran


def test_a_crossing_accept_with_a_payout_against_it_is_not_reverted(monkeypatch):
    stamp = {"home_root": "a", "host_root": "b", "treaty": "t"}
    out, ran, sql = _reaper_run(monkeypatch, stamp=stamp, against="a payout under it was made")
    assert out == 0 and ("rollback",) in ran
    assert [s for s in sql if "UPDATE contracts SET status='offered'" in s] == []
    assert ("audit", "escrow_reverted") not in ran


def test_an_accept_inside_one_network_that_aged_out_asks_no_room_question(monkeypatch):
    out, ran, _sql = _reaper_run(monkeypatch, stamp=None)
    assert out == 1 and [r for r in ran if r[0] == "give_back"] == []
