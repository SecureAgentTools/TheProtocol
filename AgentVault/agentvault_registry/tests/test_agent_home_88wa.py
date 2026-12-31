"""V0688 88-WA: whose agent a DID is, answered in one place (services/agent_home), pinned over row-shaped objects.

The routes that ask are listed by test_agent_home_routes_88wa.py and run against a real database in test_agent_home_88wa_db.py.
Here: the function itself.
  * the caller is one ACTIVE peer row (the identity it presents); the home of a DID comes, in order, from the agent's own row here,
    the origin its stored card records (a measurement before a claim, a claim only inside the presenter's trust domain, or outside it only
    where the DID's own issuer agrees), the route's own record, and last the family the DID names;
  * the caller is the home when it is the same registry (a frame and its fan-out twin are one), or the frame of the home when the home is
    an operator of the caller's own trust domain (one way only);
  * a registry of another network, an unknown caller, an ambiguous one and an agent homed here are each refused with one plain sentence;
  * the origin recorded for a card is not changed by another feed (F10), never names a ledger, wallet or treasury, and a payment goes only
    to a registry of the DID's own family;
  * AGENT_HOME_MODE=shadow lets the call go and still counts it.
RED before: services/agent_home did not exist.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace as NS

import pytest
from fastapi import HTTPException

from agentvault_registry.services import agent_home as ah

A, B, X = "alpha.test", "beta.test", "elsewhere.test"


def did(td, n="1"):
    return f"did:theprotocol:{td}:00000000-0000-4000-8000-00000000000{n}"


def row(rid, name, ptype, td, *, status="ACTIVE", spiffe=None):
    return NS(id=rid, name=name, peer_type=ptype, trust_domain=td, status=status, spiffe_id=spiffe, cached_registry_card=None)


def frame(rid, name, td, **kw):
    return row(rid, name, "frame", td, spiffe=f"spiffe://{td}/service/registry", **kw)


def operator(rid, name, td, **kw):
    return row(rid, name, "discovered", td, spiffe=f"spiffe://{td}/operator/{name}/registry", **kw)


FA, FB = frame(1, "sbx-alpha", A), frame(2, "sbx-beta", B)
OA = operator(3, "alphaop", A)
OB = operator(4, "betaop", B)
PARTNER = row(5, "partner-frame", "partner", X, spiffe=f"spiffe://{X}/service/registry")
ROWS = [FA, FB, OA, OB, PARTNER]


def card(first=None, claim=None):
    return {k: v for k, v in (("first_synced_from", first), ("source_registry", claim)) if v}


def verdict(caller, d, *, cards=(), recorded=(), native=False, why=None, rows=ROWS, parent_ok=False, caller_td=None, placed=False):
    return ah.decide(d, caller, why, rows, native_here=native, cards=list(cards), recorded=list(recorded), parent_ok=parent_ok,
                     caller_td=caller_td, placed=placed)


@pytest.mark.parametrize("order", [1, -1])
async def test_a_name_places_its_active_row_whatever_the_databases_order(monkeypatch, order):
    """V0691 91-CH: two rows of one name (the old one set aside, the one in use): the record names the one in use."""
    from agentvault_registry.services import contract_xframe as xf

    async def named_eu(db, value, **kw):
        return "eu"
    monkeypatch.setattr(xf, "resolve_peer_name", named_eu)
    old, now = frame(11, "EU", A, status="INACTIVE"), frame(12, "eu", A)
    rows = [old, now, FB][::order]
    named = await ah._row_for_name(None, rows, "https://alpha.test")
    assert named is now and ah.decide_registry(now, None, rows, named).allowed
    second = frame(13, "Eu", A)
    assert await ah._row_for_name(None, [second, now, old][::order], "eu") is now, "of two in use, the older row"
    assert await ah._row_for_name(None, [old], "eu") is old, "the old row alone is still placed, as before"


# ── the verdicts ───────────────────────────────────────────────────────────────────────────

def test_an_agent_homed_here_is_asked_for_by_nobody():
    v = verdict(FA, did(A), native=True)
    assert v.refused and v.why == ah.AT_HOME_HERE and v.sentence


def test_an_operator_whose_frame_asks_for_its_own_agents_when_the_route_allows_it():
    v = verdict(FA, did(A), native=True, parent_ok=True)
    assert v.allowed and v.why == ah.PARENT_FRAME
    assert verdict(FA, did(A), native=True).refused                    # only where the route allows it


def test_the_registry_a_stored_card_was_measured_at_is_the_home():
    c = [card(first=FA.spiffe_id)]
    assert verdict(FA, did(A), cards=c).why == ah.CALLER_IS_HOME
    v = verdict(FB, did(A), cards=c)
    assert v.refused and v.why == ah.OTHER_REGISTRY


def test_a_frame_speaks_for_an_agent_of_its_own_operator_and_never_the_other_way():
    c = [card(first=OA.spiffe_id)]
    assert verdict(FA, did(A), cards=c).why == ah.FRAME_FOR_OPERATOR
    assert verdict(OA, did(A), cards=c).why == ah.CALLER_IS_HOME
    c2 = [card(first=FA.spiffe_id)]
    v = verdict(OA, did(A), cards=c2)        # an operator does not speak for its frame's agents
    assert v.refused and v.why == ah.OTHER_REGISTRY


def test_a_frame_does_not_speak_for_another_frame_of_its_own_trust_domain():
    # two frame rows of one trust domain that are not twins: neither is the other's operator
    second = row(7, "alpha-two", "frame", A, spiffe=f"spiffe://{A}/registry/alpha-two")
    v = verdict(FA, did(A), cards=[card(first=second.spiffe_id)], rows=ROWS + [second])
    assert v.refused and v.why == ah.OTHER_REGISTRY, v


def test_a_frame_never_speaks_for_the_operator_of_another_trust_domain():
    v = verdict(FA, did(B), cards=[card(first=OB.spiffe_id)])
    assert v.refused and v.why == ah.OTHER_REGISTRY


def test_a_frame_and_the_twin_the_fan_out_made_of_it_are_one_registry():
    twin = row(9, "Sandbox Alpha", "discovered", A)
    twin.cached_registry_card = {"identity": {"registry_name": "Sandbox Alpha", "trust_domain": A, "tier": "sovereign-mainframe"},
                                 "federation": {"is_sovereign_frame": True}}
    rows = ROWS + [twin]
    twin.spiffe_id = f"spiffe://{A}/registry/Sandbox Alpha"
    v = verdict(FA, did(A), cards=[card(first=twin.spiffe_id)], rows=rows)
    assert v.allowed, v
    assert verdict(FB, did(A), cards=[card(first=twin.spiffe_id)], rows=rows).refused       # and they are one registry, not every one


def _calls_itself_a_frame(rid, name, td, ptype="cloud_operator"):
    r = row(rid, name, ptype, td, spiffe=f"spiffe://{td}/operator/{name}/registry")
    r.cached_registry_card = {"identity": {"registry_name": name, "trust_domain": td, "tier": "sovereign-mainframe"},
                              "federation": {"is_sovereign_frame": True}}
    return r


def test_an_operator_whose_own_card_calls_it_a_frame_does_not_speak_for_its_siblings_agents():
    liar = _calls_itself_a_frame(11, "liarop", A)
    rows = ROWS + [liar]
    c = [card(first=OA.spiffe_id)]
    v = verdict(liar, did(A), cards=c, rows=rows)
    assert v.refused and v.why == ah.OTHER_REGISTRY, v
    assert verdict(FA, did(A), cards=c, rows=rows).why == ah.FRAME_FOR_OPERATOR          # the frame row of the trust domain still does
    assert verdict(OA, did(A), cards=c, rows=rows).why == ah.CALLER_IS_HOME


def test_a_row_that_is_neither_a_frame_nor_an_operator_is_no_frame_by_its_own_card_either():
    liar = _calls_itself_a_frame(12, "stranger", A, ptype="discovered")       # the fan-out's type; a twin only where the frame's row is its canonical
    rows = [r for r in ROWS if r is not FA] + [liar]                           # no frame row of alpha is held: the card alone makes no frame
    v = verdict(liar, did(A), cards=[card(first=OA.spiffe_id)], rows=rows)
    assert v.refused and v.why == ah.OTHER_REGISTRY, v


def test_the_family_a_caller_belongs_to_is_the_one_its_certificate_names_not_the_one_its_row_says():
    wanderer = row(13, "wanderer", "discovered", A, spiffe=f"spiffe://{B}/operator/wanderer/registry")      # the row says alpha, the certificate beta
    rows = ROWS + [wanderer]
    assert verdict(wanderer, did(A), rows=rows).why == ah.FAMILY_WORD                  # nothing presented: the row is read, as before
    v = verdict(wanderer, did(A), rows=rows, caller_td=B)
    assert v.refused and v.why == ah.OTHER_REGISTRY, v
    assert verdict(wanderer, did(A), rows=rows, caller_td=A).why == ah.FAMILY_WORD     # a certificate of alpha is alpha's
    assert verdict(OA, did(A), rows=rows, caller_td=A).why == ah.FAMILY_WORD
    # a frame row whose certificate names another family speaks for no operator of the row's family
    c = [card(first=OA.spiffe_id)]
    assert verdict(FA, did(A), cards=c, caller_td=A).why == ah.FRAME_FOR_OPERATOR
    assert verdict(FA, did(A), cards=c, caller_td=B).refused
    assert verdict(FA, did(A), cards=c, caller_td="").refused                         # a certificate that names no family believes none


def test_a_registry_of_another_network_is_refused_whatever_it_claims():
    v = verdict(PARTNER, did(X), cards=[card(first=PARTNER.spiffe_id)])
    assert v.refused and v.why == ah.PARTNER_CALLER


@pytest.mark.parametrize("why,word", [(None, ah.NO_CALLER), ("no_identity", ah.NO_CALLER), ("unbound", ah.NO_CALLER), ("licence", ah.NO_CALLER),
                                      ("ambiguous", ah.AMBIGUOUS_CALLER)])
def test_a_caller_that_is_no_one_peer_is_refused_with_its_reason(why, word):
    v = verdict(None, did(A), why=why, cards=[card(first=FA.spiffe_id)])
    assert v.refused and v.why == word


def test_nothing_that_places_the_agent_falls_back_to_the_family_its_did_names():
    v = verdict(FA, did(A))
    assert v.allowed and v.why == ah.FAMILY_WORD and v.home.kind == "family"
    assert verdict(OA, did(A)).why == ah.FAMILY_WORD        # an operator of the family is of the family too
    v = verdict(FB, did(A))
    assert v.refused and v.why == ah.OTHER_REGISTRY


def test_a_did_that_names_no_registry_and_nothing_that_places_it_is_refused():
    v = verdict(FA, "did:theprotocol:00000000-0000-4000-8000-000000000001")
    assert v.refused and v.why == ah.UNKNOWN_HOME


def test_an_empty_did_is_refused_not_believed():
    assert verdict(FA, "").why == ah.UNKNOWN_HOME
    assert verdict(FA, "").refused


def test_the_routes_own_record_places_the_agent_when_no_card_does():
    v = verdict(FA, did(A), recorded=[FA])
    assert v.why == ah.CALLER_IS_HOME
    v = verdict(FB, did(A), recorded=[FA])
    assert v.refused and v.why == ah.OTHER_REGISTRY


def test_two_homes_that_are_two_registries_refuse_everybody():
    v = verdict(FA, did(A), cards=[card(first=FA.spiffe_id)], recorded=[FB])
    assert v.refused and v.why == ah.CONFLICTING_HOME
    v = verdict(FB, did(A), cards=[card(first=FA.spiffe_id)], recorded=[FB])
    assert v.refused and v.why == ah.CONFLICTING_HOME


# ── what a card's origin places ─────────────────────────────────────────────────────────

def test_a_claim_inside_the_presenters_trust_domain_names_the_home():
    # the frame presented the card and says it came from its operator: the claim counts, so the OPERATOR is the home
    c = [card(first=FA.spiffe_id, claim=OA.spiffe_id)]
    h = ah.home_from_card(c[0], did(A), ROWS)
    assert h.row is OA and h.how == "claim_inside_presenters_family"
    assert verdict(FA, did(A), cards=c).why == ah.FRAME_FOR_OPERATOR
    assert verdict(FB, did(A), cards=c).refused


def test_a_claim_outside_the_presenters_trust_domain_counts_only_where_the_dids_issuer_agrees():
    liar = card(first=FB.spiffe_id, claim=FA.spiffe_id)      # beta presents a card of an alpha DID and claims alpha made it: alpha's DID, so it is
    h = ah.home_from_card(liar, did(A), ROWS)
    assert h.row is FA and h.how == "claim_outside_relay_issuer_agrees"
    # but a card that claims a family the DID does not name is not believed: nothing is placed, and the caller does not become the home
    assert ah.home_from_card(card(first=FB.spiffe_id, claim=FA.spiffe_id), did(B), ROWS) is None
    assert verdict(FB, did(B), cards=[card(first=FB.spiffe_id, claim=FA.spiffe_id)]).why == ah.FAMILY_WORD
    assert verdict(FB, did(A), cards=[liar]).refused                  # the relay that passed it on is not its home


def test_a_card_stored_before_the_origin_rule_that_names_a_relay_outside_the_dids_family_places_nothing():
    # beta's frame relayed a card of an alpha DID and the old ingest wrote beta down as its origin (no claim): beta is no home for it
    old = card(first=FB.spiffe_id)
    assert ah.home_from_card(old, did(A), ROWS) is None
    assert verdict(FB, did(A), cards=[old]).why == ah.OTHER_REGISTRY               # the family path decides: alpha speaks for it, beta does not
    assert verdict(FA, did(A), cards=[old]).why == ah.FAMILY_WORD
    # the same card for a DID of beta's own family still places beta
    assert ah.home_from_card(old, did(B), ROWS).row is FB
    # and an operator inside the DID's family is still placed by its frame's presentation
    assert ah.home_from_card(card(first=OA.spiffe_id), did(A), ROWS).row is OA
    assert verdict(FB, did(A), cards=[old]).refused


def test_a_card_that_records_no_origin_places_nothing():
    assert ah.home_from_card({}, did(A), ROWS) is None
    assert ah.home_from_card(None, did(A), ROWS) is None


def test_a_card_whose_origin_is_a_registry_this_one_has_no_row_for_places_the_family_only():
    h = ah.home_from_card(card(first=f"spiffe://{A}/registry/unknown-registry"), did(A), ROWS)
    assert h.kind == "family" and h.trust_domain == A


# ── the first card of a DID, and a changed one (F10) ──────────────────────────────────────

def test_a_first_card_is_taken_from_a_registry_of_its_dids_family():
    v = ah.first_card_origin(did(A), A, None)
    assert v.ok and v.why == ah.ORIGIN_OK_PRESENTERS_FAMILY and v.claim == ""


def test_a_first_card_relayed_by_another_family_needs_a_claim_in_the_dids_family():
    claim = f"spiffe://{A}/registry/sbx-alpha"
    assert ah.first_card_origin(did(A), B, claim) == ah.OriginVerdict(True, ah.ORIGIN_OK_CLAIM_IN_FAMILY, claim)
    assert ah.first_card_origin(did(A), B, None) == ah.OriginVerdict(False, ah.ORIGIN_FOREIGN_NAMESPACE)
    assert ah.first_card_origin(did(A), B, f"spiffe://{X}/registry/x") == ah.OriginVerdict(False, ah.ORIGIN_FOREIGN_NAMESPACE)


@pytest.mark.parametrize("name", ["treasury", "fee_collector", "Ledger", "wallet", "eventstore", "teg", "teg-layer", "treasury-agent"])
def test_no_ledger_wallet_or_treasury_name_is_ever_an_origin(name):
    assert not ah.claim_is_a_registry(name)
    assert not ah.claim_is_a_registry(f"spiffe://{A}/registry/{name}")
    v = ah.first_card_origin(did(A), A, name)
    assert not v.ok and v.why == ah.ORIGIN_CLAIM_NOT_A_REGISTRY


def test_a_registry_service_and_an_operator_are_registries():
    assert ah.claim_is_a_registry(f"spiffe://{A}/service/registry")
    assert ah.claim_is_a_registry(f"spiffe://{A}/operator/alphaop/registry")
    assert ah.claim_is_a_registry("sbx-alpha")
    assert not ah.claim_is_a_registry("")
    assert not ah.claim_is_a_registry(f"spiffe://{A}/agent/someone")


def test_a_did_that_names_no_issuer_is_taken_only_from_its_presenter_or_a_claim_in_the_presenters_domain():
    legacy = "did:theprotocol:00000000-0000-4000-8000-000000000001"
    assert ah.first_card_origin(legacy, A, None).ok
    assert ah.first_card_origin(legacy, A, f"spiffe://{A}/registry/sbx-alpha").claim == f"spiffe://{A}/registry/sbx-alpha"
    v = ah.first_card_origin(legacy, A, f"spiffe://{B}/registry/sbx-beta")
    assert not v.ok and v.why == ah.ORIGIN_ISSUERLESS_RELAY


def test_a_recorded_origin_does_not_change_by_another_feed():
    stored = card(first=FA.spiffe_id, claim=FA.spiffe_id)
    incoming = card(first=FB.spiffe_id, claim=FB.spiffe_id)
    keys, why = ah.settle_update_origin(did(A), B, FB.spiffe_id, stored, incoming)
    assert keys == stored and why == ah.ORIGIN_KEPT
    keys, why = ah.settle_update_origin(did(A), A, FA.spiffe_id, stored, stored)
    assert keys == stored and why == ""


def test_the_family_that_gave_the_card_corrects_an_origin_another_family_changed():
    stored = card(first=FB.spiffe_id, claim=FB.spiffe_id)        # an outside registry recorded itself as the origin of an alpha DID
    keys, why = ah.settle_update_origin(did(A), A, FA.spiffe_id, stored, {})
    assert why == ah.ORIGIN_CORRECTED and keys["first_synced_from"] == FA.spiffe_id and keys["source_registry"] == FA.spiffe_id


def test_the_correction_takes_the_claim_the_envelope_names_and_not_an_older_block():
    """89-AH: the block of a copy can still carry the origin that is being corrected."""
    stored = card(first=FB.spiffe_id, claim=FB.spiffe_id)
    stale = card(first=FB.spiffe_id, claim=f"spiffe://{A}/operator/sisterop/registry")
    keys, _ = ah.settle_update_origin(did(A), A, FA.spiffe_id, stored, stale, claimed=f"spiffe://{A}/operator/alphaop/registry")
    assert keys["source_registry"] == f"spiffe://{A}/operator/alphaop/registry"
    keys, _ = ah.settle_update_origin(did(A), A, FA.spiffe_id, stored, stale)
    assert keys["source_registry"] == FA.spiffe_id, "no claim of its own: the presenter is the origin"


def test_nothing_recorded_means_nothing_to_keep():
    assert ah.settle_update_origin(did(A), A, FA.spiffe_id, {}, card(first=FB.spiffe_id)) == ({}, "")


PULLED_A = f"spiffe://{A}/registry/sbx-alpha"            # the frame as a pull names it: its row's name, not its certificate's path
PULLED_ALPHAOP = f"spiffe://{A}/registry/alphaop"
NO_ISSUER = "did:theprotocol:00000000-0000-4000-8000-000000000666"


@pytest.mark.parametrize("given", [OA.spiffe_id, PULLED_ALPHAOP])
@pytest.mark.parametrize("form", [FA.spiffe_id, PULLED_A])
def test_the_frame_corrects_what_its_operator_gave_under_each_of_its_names(form, given):
    stored = card(first=given, claim=given)
    keys, why = ah.settle_update_origin(did(A), A, form, stored, {}, presenter=FA)
    assert why == ah.ORIGIN_CORRECTED and keys["first_synced_from"] == form, keys


def test_a_pulled_name_is_the_frames_only_where_the_row_says_so():
    stored = card(first=OA.spiffe_id, claim=OA.spiffe_id)
    assert ah.settle_update_origin(did(A), A, PULLED_A, stored, {})[1] == ""
    assert ah.settle_update_origin(did(A), A, PULLED_ALPHAOP, stored, {}, presenter=OA)[1] == ""


@pytest.mark.parametrize("held,form", [(PULLED_A, FA.spiffe_id), (FA.spiffe_id, PULLED_A), (PULLED_A, PULLED_A)])
def test_what_the_frame_gave_under_one_name_stands_under_the_other(held, form):
    stored = card(first=held, claim=held)
    assert ah.settle_update_origin(did(A), A, form, stored, stored, presenter=FA) == (stored, "")


def test_a_pulled_frame_card_is_the_frames_word_over_an_operators():
    operators = card(first=PULLED_ALPHAOP, claim=PULLED_ALPHAOP)
    frames = card(first=PULLED_A, claim=PULLED_A)
    assert [h.row for h in ah._homes_from_cards([operators, frames], did(A), ROWS)] == [FA]


@pytest.mark.parametrize("claim,form,presenter", [(PULLED_A, PULLED_A, FA), (PULLED_A, FA.spiffe_id, FA), (FA.spiffe_id, PULLED_A, FA),
                                                  (OA.spiffe_id, PULLED_ALPHAOP, OA)])
def test_a_did_that_names_no_issuer_gets_its_home_from_the_registry_its_claim_already_names(claim, form, presenter):
    stored = card(first=FB.spiffe_id, claim=claim)          # a registry of another family gave it first
    assert ah.home_from_card(stored, NO_ISSUER, ROWS) is None
    keys, why = ah.settle_update_origin(NO_ISSUER, A, form, stored, {}, presenter=presenter)
    assert why == ah.ORIGIN_CORRECTED and keys == {"first_synced_from": form, "source_registry": claim}, keys
    assert ah.home_from_card(keys, NO_ISSUER, ROWS).row is presenter
    assert ah.settle_update_origin(NO_ISSUER, A, form, keys, keys, presenter=presenter) == (keys, ""), "once, not at every pull"


@pytest.mark.parametrize("td,form,presenter", [(A, PULLED_ALPHAOP, OA), (B, f"spiffe://{B}/registry/sbx-beta", FB)])
def test_a_did_that_names_no_issuer_stays_where_it_is_for_a_registry_its_claim_does_not_name(td, form, presenter):
    stored = card(first=FB.spiffe_id, claim=PULLED_A)
    assert ah.settle_update_origin(NO_ISSUER, td, form, stored, {}, presenter=presenter) == (stored, "")


def test_the_feed_speaks_for_the_family_its_did_names_or_the_one_the_card_recorded():
    assert ah.presenter_is_the_family(did(A), A, {})
    assert not ah.presenter_is_the_family(did(A), B, card(first=FB.spiffe_id))
    legacy = "did:theprotocol:00000000-0000-4000-8000-000000000001"
    assert ah.presenter_is_the_family(legacy, B, card(first=FB.spiffe_id))
    assert not ah.presenter_is_the_family(legacy, A, card(first=FB.spiffe_id))
    assert not ah.presenter_is_the_family(did(A), "", {})


# ── a payment goes to the registry of the DID's own family ───────────────────────────────

def test_a_payment_goes_only_to_the_family_the_receivers_did_names(monkeypatch):
    monkeypatch.setenv(ah.MODE_ENV, "enforce")
    assert ah.payment_family_ok(did(A), f"spiffe://{A}/service/registry")
    assert ah.payment_family_ok(did(A), f"spiffe://{A}/operator/alphaop/registry")
    assert not ah.payment_family_ok(did(A), f"spiffe://{B}/service/registry")


def test_a_payment_with_nothing_to_judge_is_left_to_the_passes_after_it(monkeypatch):
    monkeypatch.delenv(ah.MODE_ENV, raising=False)
    assert ah.payment_family_ok("did:theprotocol:00000000-0000-4000-8000-000000000001", f"spiffe://{B}/service/registry")
    assert ah.payment_family_ok(did(A), "sbx-alpha")


def test_in_shadow_a_payment_to_another_family_goes_as_before(monkeypatch):
    monkeypatch.setenv(ah.MODE_ENV, "shadow")
    assert ah.payment_family_ok(did(A), f"spiffe://{B}/service/registry")


# ── the registry a route names ───────────────────────────────────────────────────────────

def test_a_route_that_names_a_registry_asks_the_same_question():
    assert ah.decide_registry(FA, None, ROWS, FA).why == ah.CALLER_IS_HOME
    assert ah.decide_registry(FA, None, ROWS, OA).why == ah.FRAME_FOR_OPERATOR
    assert ah.decide_registry(OA, None, ROWS, FA).refused
    assert ah.decide_registry(FA, None, ROWS, FB).refused
    assert ah.decide_registry(FA, None, ROWS, OB).refused
    assert ah.decide_registry(FA, None, ROWS, None).why == ah.UNKNOWN_HOME
    assert ah.decide_registry(None, "unbound", ROWS, FA).why == ah.NO_CALLER
    assert ah.decide_registry(PARTNER, None, ROWS, PARTNER).why == ah.PARTNER_CALLER


# ── a DID that becomes a path ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("d", [did(A), "did:theprotocol:00000000-0000-4000-8000-000000000001", "did:cos:svc-helper", "did:wba:example.com:agent"])
def test_plain_dids_are_plain(d):
    assert ah.is_plain(d) or d == "did:wba:example.com:agent"        # a did:wba names a host: not a path of ours, but plain in shape


@pytest.mark.parametrize("d", ["", None, "did:theprotocol:a/b", "did:theprotocol:a b", "did:theprotocol:a:b:c", "did:theprotocol:../x", "x" * 400,
                               "did:theprotocol:a\nb", "did:theprotocol:", "theprotocol:abc"])
def test_a_did_of_another_shape_is_not_plain(d):
    assert not ah.is_plain(d)


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class _NoDb:
    async def execute(self, *a, **k):  # pragma: no cover - never reached for an unplain DID
        raise AssertionError("an unplain DID is refused before the database is asked")


def test_an_unplain_did_is_refused_before_a_certificate_path_is_made_from_it():
    with pytest.raises(HTTPException) as e:
        _run(ah.refuse_unplain_or_folding(_NoDb(), "did:theprotocol:a/../b"))
    assert e.value.status_code == 422


# ── the switch ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("env,expected", [(None, ah.SHADOW), ("", ah.SHADOW), ("  ", ah.SHADOW), ("shadow", ah.SHADOW), (" Shadow ", ah.SHADOW),
                                          ("enforce", ah.ENFORCE), ("ENFORCE", ah.ENFORCE), (" enforce ", ah.ENFORCE),
                                          ("off", ah.SHADOW), ("0", ah.SHADOW), ("false", ah.SHADOW), ("enforced", ah.SHADOW), ("enfroce", ah.SHADOW),
                                          ("on", ah.SHADOW), ("true", ah.SHADOW), ("enforce,shadow", ah.SHADOW)])
def test_the_mode_is_enforce_for_the_word_enforce_alone(monkeypatch, env, expected):
    if env is None:
        monkeypatch.delenv(ah.MODE_ENV, raising=False)
    else:
        monkeypatch.setenv(ah.MODE_ENV, env)
    assert ah.mode() == expected


def test_a_word_that_is_neither_is_said_once_in_the_log(monkeypatch, caplog):
    import logging
    monkeypatch.setattr(ah, "_SAID_WORDS", set())
    monkeypatch.setenv(ah.MODE_ENV, "enfroce")
    with caplog.at_level(logging.WARNING, logger=ah.logger.name):
        assert [ah.mode() for _ in range(5)] == [ah.SHADOW] * 5
    said = [r.getMessage() for r in caplog.records if "AGENT_HOME_MODE" in r.getMessage()]
    assert len(said) == 1 and "enfroce" in said[0] and "shadow" in said[0], said
    caplog.clear()
    monkeypatch.setenv(ah.MODE_ENV, "off")                    # another word is said again, once
    with caplog.at_level(logging.WARNING, logger=ah.logger.name):
        ah.mode(); ah.mode()
    assert len([r for r in caplog.records if "AGENT_HOME_MODE" in r.getMessage()]) == 1


def test_the_two_real_words_and_an_unset_name_say_nothing(monkeypatch, caplog):
    import logging
    monkeypatch.setattr(ah, "_SAID_WORDS", set())
    with caplog.at_level(logging.WARNING, logger=ah.logger.name):
        for env in (None, "", "shadow", "enforce", "ENFORCE"):
            monkeypatch.delenv(ah.MODE_ENV, raising=False) if env is None else monkeypatch.setenv(ah.MODE_ENV, env)
            ah.mode()
    assert not [r for r in caplog.records if "AGENT_HOME_MODE" in r.getMessage()]


def test_a_node_that_names_no_mode_lets_a_refused_call_go_and_a_node_that_names_enforce_stops_it(monkeypatch):
    refused = verdict(FB, did(A), cards=[card(first=FA.spiffe_id)])
    assert refused.refused
    monkeypatch.delenv(ah.MODE_ENV, raising=False)
    assert ah._settle(refused, route="t", who="x", subject="d") is refused          # unset: counted and logged, the call goes
    monkeypatch.setenv(ah.MODE_ENV, "off")
    assert ah._settle(refused, route="t", who="x", subject="d") is refused          # a word that is no mode: the same
    monkeypatch.setenv(ah.MODE_ENV, "enforce")
    with pytest.raises(HTTPException) as e:
        ah._settle(refused, route="t", who="x", subject="d")
    assert e.value.status_code == 403


def test_settling_a_refusal_raises_in_enforce_and_lets_the_call_go_in_shadow(monkeypatch):
    refused = verdict(FB, did(A), cards=[card(first=FA.spiffe_id)])
    monkeypatch.setenv(ah.MODE_ENV, "enforce")
    with pytest.raises(HTTPException) as e:
        ah._settle(refused, route="t", who="x", subject=did(A))
    assert e.value.status_code == 403 and e.value.detail == ah.SENTENCES[ah.OTHER_REGISTRY]
    monkeypatch.setenv(ah.MODE_ENV, "shadow")
    assert ah._settle(refused, route="t", who="x", subject=did(A)) is refused


def test_a_did_a_route_does_not_carry_asks_nothing():
    class Db:
        async def execute(self, *a, **k):  # pragma: no cover
            raise AssertionError("no question, no read")
    v = _run(ah.require(Db(), "spiffe://alpha.test/service/registry", None, route="t"))
    assert v.allowed and v.why == "no_did"
    assert _run(ah.require(Db(), None, "", route="t")).allowed


def test_a_question_that_cannot_be_answered_is_not_a_yes(monkeypatch):
    monkeypatch.setenv(ah.MODE_ENV, "enforce")

    class Broken:
        async def execute(self, *a, **k):
            raise RuntimeError("the database went away")
    with pytest.raises(HTTPException) as e:
        _run(ah.require(Broken(), "spiffe://alpha.test/service/registry", did(A), route="t"))
    assert e.value.status_code == 403
    assert _run(ah.refusal_for(Broken(), "spiffe://alpha.test/service/registry", did(A), route="t")) == (403, "agent_home", ah.SENTENCES[ah.UNKNOWN_HOME])


def test_a_refusal_for_a_service_that_answers_with_a_tuple_is_none_when_allowed(monkeypatch):
    monkeypatch.setenv(ah.MODE_ENV, "enforce")
    assert _run(ah.refusal_for(object(), None, "", route="t")) is None


# ── the doors that hand out a certificate or a credential: the family's word is not enough ──

OA2 = operator(6, "alphaop2", A)
ROWS_TWO_OPERATORS = ROWS + [OA2]


def test_the_family_word_opens_no_door_that_hands_out_a_certificate():
    """Nothing placed the agent: the DID names a family and the caller is of it. A read or a notice goes on on that word; a certificate does not."""
    d = did(A, "7")
    allowed = verdict(OA2, d, rows=ROWS_TWO_OPERATORS)
    assert allowed.allowed and allowed.why == ah.FAMILY_WORD                      # the control: the same call on a door that does not ask for a placing
    v = verdict(OA2, d, rows=ROWS_TWO_OPERATORS, placed=True)
    assert v.refused and v.why == ah.NOT_PLACED and v.sentence == ah.SENTENCES[ah.NOT_PLACED]
    assert verdict(FA, d, placed=True).why == ah.NOT_PLACED                       # the frame itself, on the family's word alone, is not placed either


def test_a_card_that_places_the_agent_at_the_caller_opens_the_door():
    d = did(A, "7")
    assert verdict(OA, d, cards=[card(first=OA.spiffe_id)], placed=True).why == ah.CALLER_IS_HOME
    assert verdict(OA, d, recorded=[OA], placed=True).why == ah.CALLER_IS_HOME             # a record of the route's own places it as well
    assert verdict(FA, d, cards=[card(first=OA.spiffe_id)], placed=True).why == ah.FRAME_FOR_OPERATOR   # the frame of the placed operator
    for other in (OB, FB):
        assert verdict(other, d, cards=[card(first=OA.spiffe_id)], placed=True).refused, other.name


def test_a_sibling_operator_is_refused_on_either_side_of_the_card_arriving():
    """F2 and point 7: operator two learns operator one's new DID. Before the card: not placed. After it: not its agent, with or without the flag."""
    d = did(A, "8")
    assert verdict(OA2, d, rows=ROWS_TWO_OPERATORS, placed=True).why == ah.NOT_PLACED
    c = [card(first=OA.spiffe_id)]
    assert verdict(OA2, d, cards=c, rows=ROWS_TWO_OPERATORS, placed=True).why == ah.OTHER_REGISTRY
    assert verdict(OA2, d, cards=c, rows=ROWS_TWO_OPERATORS).why == ah.OTHER_REGISTRY
    assert verdict(OA2, d, rows=ROWS_TWO_OPERATORS, placed=True).refused
    assert verdict(OA2, d, cards=c, rows=ROWS_TWO_OPERATORS, placed=True).refused
    assert verdict(OA2, d, cards=c, rows=ROWS_TWO_OPERATORS).refused


def test_the_flag_changes_nothing_for_the_other_answers():
    d = did(A, "7")
    for kw in ({"native": True}, {"cards": [card(first=FB.spiffe_id)]}):
        assert verdict(OB, d, **kw).why == verdict(OB, d, placed=True, **kw).why
    assert verdict(OB, d, placed=True).why == ah.OTHER_REGISTRY                    # another family: the same refusal as without the flag
    assert verdict(PARTNER, d, placed=True).why == ah.PARTNER_CALLER
    assert verdict(None, d, placed=True, why="no_identity").why == ah.NO_CALLER
    for caller in (OB, PARTNER):
        assert verdict(caller, d, placed=True).refused, caller.name
    assert verdict(None, d, placed=True, why="no_identity").refused


def test_not_placed_is_a_refusal_in_enforce_and_counted_in_shadow(monkeypatch, caplog):
    import logging
    d = did(A, "9")
    v = verdict(OA2, d, rows=ROWS_TWO_OPERATORS, placed=True)
    monkeypatch.setenv(ah.MODE_ENV, "enforce")
    with pytest.raises(HTTPException) as e:
        ah._settle(v, route="ironhand-proxy-mint", who="spiffe://alpha.test/operator/alphaop2/registry", subject=d)
    assert e.value.status_code == 403 and e.value.detail == ah.SENTENCES[ah.NOT_PLACED]
    monkeypatch.setenv(ah.MODE_ENV, "shadow")
    with caplog.at_level(logging.WARNING, logger=ah.logger.name):
        assert ah._settle(v, route="ironhand-proxy-mint", who="x", subject=d) is v
    assert any("would refuse not_placed" in r.getMessage() for r in caplog.records)


def test_a_registry_that_publishes_a_card_calling_itself_the_frame_does_not_speak_for_its_siblings_agents():
    """The card a registry caches about itself is its own word: with the old twin rule it made the row the frame's row, and a frame speaks for its
    operators' agents."""
    liar = row(9, "liarop", "discovered", A, spiffe=f"spiffe://{A}/operator/liarop/registry")
    liar.cached_registry_card = {"identity": {"registry_name": "liarop", "trust_domain": A, "tier": "sovereign-mainframe"},
                                 "federation": {"is_sovereign_frame": True}}
    rows = ROWS + [liar]
    d = did(A, "6")
    placed = [card(first=OA.spiffe_id)]
    assert verdict(liar, d, cards=placed, rows=rows).why == ah.OTHER_REGISTRY
    assert verdict(FA, d, cards=placed, rows=rows).why == ah.FRAME_FOR_OPERATOR                        # the real frame still does
    assert verdict(OA, d, cards=placed, rows=rows).why == ah.CALLER_IS_HOME
    assert verdict(liar, d, cards=placed, rows=rows).refused

