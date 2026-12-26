"""V0688 87-TC (2b): the offer of a contract to an agent of another network (services/contract_cross_root).

An offer is made only under a running treaty with the switch on, with contracts between registries in enforce on both sides, and for a contract
that is none of the left-out kinds; every refusal says what did not happen, and nothing is dialled while this registry's own side says no.
A DID of a network this registry holds no row of is refused with that network's name instead of "no agent with this DID is known". A provider of
this network is nobody's business here: admit_offer answers None and the offer goes on as before.

The real statements run in the Postgres tests of the order; here the database, the treaty's read and the call to the other registry are stood in
for, so each rule can be broken on its own (the deliberate breaks of the order's hand-in).
"""
from __future__ import annotations

import asyncio
import types

import pytest
from fastapi import HTTPException

from agentvault_registry.services import contract_cross_root as cx
from agentvault_registry.services import contract_xframe as xf
from agentvault_registry.services import cross_root_reservations as crr
from agentvault_registry.services import exchange_passport as ep
from agentvault_registry.services import treaty_stamp

OWN = "agentvault.com"
PARTNER = "partner.example"
STRANGER = "stranger.example"
PARTNER_AGENT = f"did:theprotocol:{PARTNER}:0a1b2c3d-0000-4000-8000-000000000001"
STRANGER_AGENT = f"did:theprotocol:{STRANGER}:0a1b2c3d-0000-4000-8000-000000000002"
OWN_AGENT = f"did:theprotocol:{OWN}:0a1b2c3d-0000-4000-8000-000000000003"


class _Result:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value

    def first(self):
        return None if self.value is None else (self.value,)


class FakeDb:
    """An `agents` table (and an `agent_cards` one) that holds what the test says, and nothing else."""

    def __init__(self, agents=(), cards=()):
        self.agents, self.cards = set(agents), set(cards)

    async def execute(self, stmt):
        text = str(stmt)
        held = self.cards if "agent_cards" in text else self.agents
        wanted = {p for p in stmt.compile().params.values() if isinstance(p, str) and p.startswith("did:")}
        return _Result(1 if held & wanted else None)


def peer(trust_domain, *, partner, name=None, base_url=None):
    return types.SimpleNamespace(trust_domain=trust_domain, peer_type="partner" if partner else "frame", name=name or trust_domain.split(".")[0],
                                 base_url=base_url or f"https://{trust_domain}", status="ACTIVE", licence_state="partner")


@pytest.fixture()
def world(monkeypatch):
    """This registry is OWN; it holds a partner row of PARTNER and nothing of STRANGER; the switch is on, the treaty runs, both sides enforce."""
    from agentvault_registry.routers import teg_integration as ti
    w = types.SimpleNamespace(rows={PARTNER: [peer(PARTNER, partner=True, name="Partner Frame")]}, refusal=None, courier=(200, {"relay": True, "mode": "enforce"}),
                              dialled=[], frame_error=None)
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", OWN)
    monkeypatch.setenv("TREATY_CONTRACTS_MODE", "on")
    monkeypatch.setattr(xf, "mode", lambda: "enforce")

    async def rows_of(db, td):
        return list(w.rows.get(ti._norm_td(td), []))
    monkeypatch.setattr(ti, "_rows_of_trust_domain", rows_of)
    monkeypatch.setattr(ti, "_is_partner_row", lambda r: r.peer_type == "partner")

    async def may_start(db, act, did, td):
        return w.refusal
    monkeypatch.setattr(crr, "may_start_refusal", may_start)

    async def partner_frame(db, *, receiver_did, partner_td, actor_did, kept=None):
        if w.frame_error is not None:
            raise w.frame_error
        return types.SimpleNamespace(trust_domain=partner_td, peer=w.rows[partner_td][0])
    monkeypatch.setattr(ti, "_partner_frame", partner_frame)

    async def root_of(db, row):
        return "partner-root.example"
    monkeypatch.setattr(treaty_stamp, "partner_root_of", root_of)

    async def peer_request(db, name, method, path, *a, **k):
        w.dialled.append((name, method, path))
        if isinstance(w.courier, Exception):
            raise w.courier
        return w.courier
    monkeypatch.setattr(ep, "peer_request", peer_request)
    cx.forget_courier()
    yield w
    cx.forget_courier()


def run(coro):
    return asyncio.run(coro)


def refused(coro):
    with pytest.raises(HTTPException) as caught:
        run(coro)
    return caught.value


# -- the left-out kinds ---------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("terms", [{"stake": 5}, {"stake_required": "10"}, {"Collateral": 1}, {"bond": True}, {"stake": "yes"}])
def test_a_contract_that_asks_a_stake_is_left_out(terms):
    assert "stake stays inside one network" in cx.left_out(terms=terms, milestones=None)


@pytest.mark.parametrize("terms", [None, {}, {"stake": 0}, {"stake": "no"}, {"stake": False}, {"stake": ""}, {"scope": "stake out the site"}])
def test_a_contract_that_asks_no_stake_is_not(terms):
    assert cx.left_out(terms=terms, milestones=None) is None


def test_a_stake_in_a_milestones_terms_is_left_out_too():
    assert cx.left_out(terms=None, milestones=[{"terms": {"stake": 2}}]) is not None
    assert cx.left_out(terms=None, milestones=[types.SimpleNamespace(terms={"stake": 2})]) is not None
    assert cx.left_out(terms=None, milestones=[types.SimpleNamespace(terms=None)]) is None


def test_a_contract_made_from_a_guild_order_is_left_out():
    assert "Guild" in cx.left_out(terms=None, milestones=None, origin_surface="guild")
    assert cx.left_out(terms=None, milestones=None, origin_surface="direct") is None


@pytest.mark.parametrize("total", [0, "0", "0.00", 0.0, "", False])
def test_a_contract_that_pays_nothing_is_left_out(total):
    assert "pays nothing" in cx.left_out(terms=None, milestones=None, total=total)


@pytest.mark.parametrize("total", [None, 1, "10", "0.5", 25.5])
def test_a_contract_that_pays_something_or_whose_total_is_not_asked_is_not(total):
    assert cx.left_out(terms=None, milestones=None, total=total) is None


def test_the_milestone_count_has_a_limit_that_names_itself():
    assert cx.left_out(terms=None, milestones=[{}] * cx.MOST_MILESTONES) is None
    said = cx.left_out(terms=None, milestones=[{}] * (cx.MOST_MILESTONES + 1))
    assert str(cx.MOST_MILESTONES) in said and str(cx.MOST_MILESTONES + 1) in said


# -- a network no row names -----------------------------------------------------------------------------------------------------------

def test_a_did_of_a_network_this_registry_holds_no_row_of_is_refused_with_that_networks_name(world):
    said = run(cx.not_open_with(FakeDb(), STRANGER_AGENT))
    assert STRANGER in said and "contracts are not open" in said and "another network" in said and said.endswith("Nothing was offered.")


@pytest.mark.parametrize("did, db", [
    (OWN_AGENT, FakeDb()),                                              # this registry's own trust domain
    ("did:theprotocol:0a1b2c3d-0000-4000-8000-000000000009", FakeDb()),  # no issuer: the old answer
    (PARTNER_AGENT, FakeDb()),                                          # a held network: admit_offer decides
    (STRANGER_AGENT, FakeDb(agents=[STRANGER_AGENT])),                  # an agent row here stands for it
])
def test_not_open_with_leaves_every_other_did_to_the_old_answer(world, did, db):
    assert run(cx.not_open_with(db, did)) is None


# -- admit_offer ----------------------------------------------------------------------------------------------------------------------

def test_a_provider_of_this_network_is_nobodys_business_here(world):
    world.rows[OWN] = []
    assert run(cx.admit_offer(FakeDb(), OWN_AGENT)) is None
    world.rows["sibling.example"] = [peer("sibling.example", partner=False)]
    assert run(cx.admit_offer(FakeDb(), "did:theprotocol:sibling.example:0a1b2c3d-0000-4000-8000-000000000004")) is None
    assert run(cx.admit_offer(FakeDb(agents=[PARTNER_AGENT]), PARTNER_AGENT)) is None       # a row of this registry's own agents, whatever the DID says
    assert world.dialled == []


def test_a_network_no_row_names_is_not_admitted_here(world):
    assert run(cx.admit_offer(FakeDb(), STRANGER_AGENT)) is None          # not_open_with says that, at the door that knows the card is missing


def test_an_offer_to_a_partner_frame_is_admitted_and_names_where_it_goes(world):
    got = run(cx.admit_offer(FakeDb(), PARTNER_AGENT, terms={"scope": "a report"}, milestones=[{}, {}]))
    assert got == cx.Provider(frame=PARTNER, network="partner-root.example", peer_name="Partner Frame", address=f"https://{PARTNER}")
    assert world.dialled == [("Partner Frame", "GET", "/api/v1/federation/contract-courier")]


def test_the_switch_and_the_treaty_come_first_and_nothing_is_dialled(world):
    world.refusal = f"{PARTNER_AGENT} is homed on {PARTNER}, a frame of a partner root, and this registry does not start contracts with another network now"
    said = refused(cx.admit_offer(FakeDb(), PARTNER_AGENT))
    assert said.status_code == 403 and "does not start contracts with another network" in said.detail and said.detail.endswith("Nothing was offered.")
    assert world.dialled == []


def test_a_frame_that_is_not_held_in_good_standing_is_refused_with_its_own_sentence(world):
    world.frame_error = HTTPException(403, f"The receiver {PARTNER_AGENT} is homed on {PARTNER}, a frame of a partner root that this registry does not hold active now")
    said = refused(cx.admit_offer(FakeDb(), PARTNER_AGENT))
    assert said.status_code == 403 and "does not hold active now" in said.detail and said.detail.endswith("Nothing was offered.")
    assert world.dialled == []


def test_a_left_out_kind_is_refused_before_the_other_registry_is_asked(world):
    said = refused(cx.admit_offer(FakeDb(), PARTNER_AGENT, terms={"stake": 3}))
    assert said.status_code == 403 and "stake" in said.detail
    assert world.dialled == []


def test_watch_only_contracts_here_refuse_the_offer_and_say_so(world, monkeypatch):
    monkeypatch.setattr(xf, "mode", lambda: "shadow")
    said = refused(cx.admit_offer(FakeDb(), PARTNER_AGENT))
    assert "shadow" in said.detail and "partner-root.example" in said.detail and said.detail.endswith("Nothing was offered.")
    assert world.dialled == []


def test_watch_only_contracts_there_refuse_the_offer_and_say_so(world):
    world.courier = (200, {"relay": True, "mode": "shadow"})
    said = refused(cx.admit_offer(FakeDb(), PARTNER_AGENT))
    assert said.status_code == 409 and "shadow" in said.detail and "partner-root.example" in said.detail


@pytest.mark.parametrize("answer", [(404, {}), (403, {"detail": "refused"})])
def test_a_registry_with_no_courier_or_the_act_off_refuses_the_offer(world, answer):
    world.courier = answer
    said = refused(cx.admit_offer(FakeDb(), PARTNER_AGENT))
    assert said.status_code == 409 and "does not take contracts with another network now" in said.detail


@pytest.mark.parametrize("answer", [ep.PassportError(502, "unreachable"), (500, {}), (200, {"relay": False, "mode": "off"})])
def test_a_courier_that_could_not_be_asked_or_cannot_relay_is_never_an_offer(world, answer):
    world.courier = answer
    said = refused(cx.admit_offer(FakeDb(), PARTNER_AGENT))
    assert said.status_code == 409 and said.detail.endswith("Nothing was offered.")


def test_a_courier_answer_stands_for_a_minute_and_a_failed_call_is_asked_again(world):
    run(cx.admit_offer(FakeDb(), PARTNER_AGENT))
    run(cx.admit_offer(FakeDb(), PARTNER_AGENT))
    assert len(world.dialled) == 1
    cx.forget_courier()
    world.courier = ep.PassportError(502, "unreachable")
    refused(cx.admit_offer(FakeDb(), PARTNER_AGENT))
    refused(cx.admit_offer(FakeDb(), PARTNER_AGENT))
    assert len(world.dialled) == 3


def test_a_courier_answer_ends_after_its_minute(world, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(cx.time, "monotonic", lambda: now[0])
    run(cx.admit_offer(FakeDb(), PARTNER_AGENT))
    now[0] += cx.COURIER_ANSWER_SECONDS - 1
    run(cx.admit_offer(FakeDb(), PARTNER_AGENT))
    assert len(world.dialled) == 1
    now[0] += 2
    world.courier = (200, {"relay": True, "mode": "shadow"})           # the other registry changed its mind meanwhile
    refused(cx.admit_offer(FakeDb(), PARTNER_AGENT))
    assert len(world.dialled) == 2


# -- the doors that read a card -------------------------------------------------------------------------------------------------------

def test_the_card_doors_name_the_door_an_agent_of_a_partner_network_is_offered_through(world):
    said = refused(cx.refuse_other_doors(FakeDb(), PARTNER_AGENT))
    assert said.status_code == 403 and "createContract" in said.detail and said.detail.endswith("Nothing was offered.")


def test_the_card_doors_name_a_network_no_row_names_unless_a_card_is_held(world):
    said = refused(cx.refuse_other_doors(FakeDb(), STRANGER_AGENT))
    assert said.status_code == 409 and STRANGER in said.detail
    assert run(cx.refuse_other_doors(FakeDb(cards=[STRANGER_AGENT]), STRANGER_AGENT)) is None


def test_the_card_doors_leave_this_networks_agents_alone(world):
    assert run(cx.refuse_other_doors(FakeDb(), OWN_AGENT)) is None
    assert run(cx.refuse_other_doors(FakeDb(), "did:theprotocol:0a1b2c3d-0000-4000-8000-000000000009")) is None
