"""V0688 87-TC (5b): the provider's own registry and a partner network's registry that holds the contract.

No event feed and no card sync reaches a partner network, so nothing is pushed here: the registry of the provider asks for the contracts that name
its agents, every cycle, and only while the contracts switch is on and the treaty serves contracts. What a partner hands over is stored only when
it is that registry's own contract of this registry's own agent (its signature alone is not enough). The provider's acts reach the contract's home
only while the switch carries them, and an accept not while the treaty winds down. No mirror is emitted for a contract whose home is a partner's.
"""
from __future__ import annotations

import importlib
import contextlib
import types

import pytest
from fastapi import HTTPException

from agentvault_registry.services import contract_cross_root as cx
from agentvault_registry.services import treaty_acts

worker = importlib.import_module("agentvault_registry.background_tasks.contract_xframe_worker")
ctr = importlib.import_module("agentvault_registry.routers.contracts_v2")
xf = importlib.import_module("agentvault_registry.services.contract_xframe")

from tests.test_twoagent_g2_contract_relay import _DB, _Res, _run  # noqa: E402

OWN = "eu.theprotocol.cloud"
THEIR_TD = "partner.example"
MINE = f"did:theprotocol:{OWN}:0a1b2c3d-0000-4000-8000-000000000001"
THEIRS = f"did:theprotocol:{THEIR_TD}:0a1b2c3d-0000-4000-8000-000000000002"
OTHER = "did:theprotocol:third.example:0a1b2c3d-0000-4000-8000-000000000003"
PARTNER = ("partner-eu", THEIR_TD)


def mode(monkeypatch, value):
    monkeypatch.setattr(treaty_acts, "mode", lambda act: value if act == "contracts" else "off")


def peer(name, *, kind="partner", verdict="partner", td=THEIR_TD, url="https://registry.partner.example"):
    return types.SimpleNamespace(name=name, peer_type=kind, licence_state=verdict, trust_domain=td, base_url=url)


# -- who is asked ---------------------------------------------------------------------------------------------------------------------------

def rows_db(*rows):
    return _DB([("FROM peer_registries", _Res(rows=list(rows)))])


@pytest.mark.parametrize("value", ["off", "closing"])
def test_nobody_is_asked_while_the_switch_is_not_on(monkeypatch, value):
    mode(monkeypatch, value)
    db = rows_db(peer("partner-eu"))
    assert _run(cx.partners_to_ask(db)) == []
    assert db.sql == []                                    # not even this registry's own peer table was read


def test_only_the_partner_frames_whose_treaty_serves_contracts_are_asked(monkeypatch):
    mode(monkeypatch, "on")
    db = rows_db(peer("partner-eu"),
                 peer("partner-severed", verdict="severed", td="gone.example"),
                 peer("asia", kind="frame", verdict="licensed", td="asia.theprotocol.cloud"))
    assert _run(cx.partners_to_ask(db)) == [("partner-eu", THEIR_TD)]


# -- what is stored ---------------------------------------------------------------------------------------------------------------------------

def envelope(**kw):
    p = {"cid": "ctr_x", "home_registry": "partner-eu", "client_did": THEIRS, "provider_did": MINE, "status": "offered", "seq": 1}
    p.update(kw)
    return {"payload": p, "digest": "d", "signature": {"value": "s"}}


@pytest.fixture()
def known(monkeypatch):
    """peer_for_name answers the partner's row for its own name and for nothing else; this registry's trust domain is OWN."""
    from agentvault_registry.services import peer_identity

    async def peer_for_name(db, name):
        return peer("partner-eu") if str(name).lower() == "partner-eu" else (peer("third", td="third.example") if name == "third" else None)
    monkeypatch.setattr(peer_identity, "peer_for_name", peer_for_name)
    monkeypatch.setattr(cx, "_own_td", lambda: OWN)


def refusal(env, partner=PARTNER):
    return _run(cx.replica_refusal(None, partner, env))


def test_a_contract_of_the_partner_that_names_an_agent_of_this_registry_is_stored(known):
    assert refusal(envelope()) is None


def test_an_envelope_that_carries_no_contract_is_not_stored(known):
    assert refusal({"digest": "d"}) == "it carries no contract" and refusal(None) == "it carries no contract"


@pytest.mark.parametrize("change, said", [
    ({"home_registry": "third"}, "its home is not partner-eu"),                      # another registry's contract, whatever its signature says
    ({"home_registry": "nobody"}, "its home is not partner-eu"),
    ({"client_did": OTHER}, f"its client is not an agent of {THEIR_TD}"),
    ({"client_did": MINE}, f"its client is not an agent of {THEIR_TD}"),
    ({"provider_did": THEIRS}, "its provider is not an agent of this registry"),
    ({"provider_did": OTHER}, "its provider is not an agent of this registry"),
    ({"provider_did": None}, "its provider is not an agent of this registry"),
])
def test_an_envelope_is_stored_only_when_home_client_and_provider_are_the_right_parties(known, change, said):
    assert refusal(envelope(**change)) == said


# -- the provider's acts ----------------------------------------------------------------------------------------------------------------------

@pytest.fixture()
def home_row(monkeypatch):
    from agentvault_registry.services import peer_identity, treaty_stamp
    holder = types.SimpleNamespace(row=peer("partner-eu"))

    async def peer_for_name(db, name):
        return holder.row

    async def partner_root_of(db, row):
        return "the Partner Network"
    monkeypatch.setattr(peer_identity, "peer_for_name", peer_for_name)
    monkeypatch.setattr(treaty_stamp, "partner_root_of", partner_root_of)
    return holder


def relay(action="milestone.submit"):
    return cx.refuse_relay(None, "partner-eu", action)


def test_no_act_is_carried_to_a_partner_network_while_the_switch_is_off(monkeypatch, home_row):
    mode(monkeypatch, "off")
    for action in ("offer.accept", "milestone.submit", "contract.cancel"):
        with pytest.raises(HTTPException) as caught:
            _run(relay(action))
        assert caught.value.status_code == 409 and "the Partner Network" in caught.value.detail and "Nothing changed" in caught.value.detail


def test_a_treaty_that_winds_down_takes_no_new_accept_but_carries_the_hand_in_and_the_cancel(monkeypatch, home_row):
    mode(monkeypatch, "closing")
    with pytest.raises(HTTPException) as caught:
        _run(relay("offer.accept"))
    assert caught.value.status_code == 409 and "winding down" in caught.value.detail and "no new contract is accepted" in caught.value.detail
    assert _run(relay("milestone.submit")) is None and _run(relay("contract.cancel")) is None


def test_while_the_switch_is_on_every_act_is_carried(monkeypatch, home_row):
    mode(monkeypatch, "on")
    for action in ("offer.accept", "milestone.submit", "contract.cancel"):
        assert _run(relay(action)) is None


def test_a_registry_of_this_network_is_carried_to_as_before(monkeypatch, home_row):
    mode(monkeypatch, "off")
    home_row.row = peer("asia", kind="frame", verdict="licensed", td="asia.theprotocol.cloud", url="https://asia.theprotocol.cloud")
    assert _run(relay("offer.accept")) is None
    home_row.row = None
    assert _run(relay("offer.accept")) is None


def test_the_relay_of_a_provider_to_a_partner_is_refused_before_anything_leaves(monkeypatch, home_row):
    from agentvault_registry.services import exchange_passport
    mode(monkeypatch, "off")
    sent = []

    async def peer_request(*a, **k):
        sent.append(a)
        return 200, {}
    monkeypatch.setattr(exchange_passport, "peer_request", peer_request)
    monkeypatch.setattr(xf, "enabled", lambda: True)
    rep = {"home_registry": "partner-eu", "provider_did": MINE, "seq": 1}
    with pytest.raises(HTTPException) as caught:
        _run(ctr._relay_to_home(None, rep, MINE, "offer.accept", cid="ctr_x"))
    assert caught.value.status_code == 409 and sent == []


def test_the_home_takes_no_new_accept_from_a_partner_while_its_treaty_winds_down(monkeypatch):
    mode(monkeypatch, "closing")
    with pytest.raises(HTTPException) as caught:
        cx.refuse_new_accept("offer.accept")
    assert caught.value.status_code == 409 and "winding down" in caught.value.detail
    cx.refuse_new_accept("milestone.submit")
    cx.refuse_new_accept("contract.cancel")
    mode(monkeypatch, "on")
    cx.refuse_new_accept("offer.accept")


# -- the pull ---------------------------------------------------------------------------------------------------------------------------------

@pytest.fixture()
def pull(monkeypatch):
    """_pull_from_partners with the partner's answer, the checks and the store replaced by recorders."""
    from agentvault_registry.services import exchange_passport
    seen = types.SimpleNamespace(asked=[], stored=[], partners=[PARTNER], answer=(200, {"contracts": []}), signed=True, why=None, commits=0)

    async def partners_to_ask(db):
        return seen.partners

    async def peer_request(db, name, method, path, *a, **k):
        seen.asked.append((name, method, path))
        if isinstance(seen.answer, Exception):
            raise seen.answer
        return seen.answer

    async def replica_refusal(db, partner, env):
        return seen.why

    async def verify(db, env):
        return seen.signed

    async def upsert(db, env, *, verified):
        seen.stored.append(env["payload"]["cid"])
        return True
    monkeypatch.setattr(cx, "partners_to_ask", partners_to_ask)
    monkeypatch.setattr(cx, "replica_refusal", replica_refusal)
    monkeypatch.setattr(exchange_passport, "peer_request", peer_request)
    monkeypatch.setattr(xf, "verify_envelope", verify)
    monkeypatch.setattr(xf, "upsert_replica", upsert)

    class DB:
        async def commit(self):
            seen.commits += 1

        @contextlib.asynccontextmanager
        async def begin_nested(self):     # V0689 89-CS: each envelope is stored in a savepoint of its own
            yield
    seen.db = DB()
    return seen


def run_pull(seen):
    return _run(worker._pull_from_partners(seen.db))


def test_the_pull_asks_each_partner_for_the_contracts_that_name_its_agents_and_stores_what_verifies(pull):
    pull.answer = (200, {"contracts": [envelope(cid="ctr_a"), envelope(cid="ctr_b")]})
    assert run_pull(pull) == 2
    assert pull.asked == [("partner-eu", "GET", "/api/v1/federation/contracts-for-peer")]
    assert pull.stored == ["ctr_a", "ctr_b"] and pull.commits == 1


def test_an_envelope_that_does_not_verify_is_not_stored(pull):
    pull.answer, pull.signed = (200, {"contracts": [envelope(cid="ctr_a")]}), False
    assert run_pull(pull) == 0 and pull.stored == [] and pull.commits == 0


def test_a_verified_envelope_of_another_registrys_contract_is_not_stored(pull):
    pull.answer, pull.why = (200, {"contracts": [envelope(cid="ctr_a")]}), "its home is not partner-eu"
    assert run_pull(pull) == 0 and pull.stored == []


@pytest.mark.parametrize("answer", [(503, {}), (200, None), (200, "x"), RuntimeError("carried nowhere")])
def test_a_partner_that_does_not_answer_is_asked_again_next_cycle(pull, answer):
    pull.answer = answer
    assert run_pull(pull) == 0 and pull.stored == [] and len(pull.asked) == 1


def test_nobody_is_asked_when_no_partner_is_to_be_asked(pull):
    pull.partners = []
    assert run_pull(pull) == 0 and pull.asked == []


# -- the mirror outbox ------------------------------------------------------------------------------------------------------------------------

def test_a_partners_contract_is_marked_mirrored_and_no_mirror_is_emitted_for_it(monkeypatch):
    mirrored, emitted = [], []

    async def pending(db, limit):
        return [{"cid": "ctr_p", "max_seq": 5, "home": "https://registry.partner.example"},
                {"cid": "ctr_n", "max_seq": 3, "home": "https://asia.theprotocol.cloud"}]

    async def is_partner_home(db, home):
        return "partner" in str(home)

    async def emit(db, cid, reason):
        emitted.append(cid)
        return {"cid": cid}

    async def mark(db, cid, seq):
        mirrored.append((cid, seq))

    class DB:
        async def commit(self):
            pass
    monkeypatch.setattr(xf, "pending_mirrors", pending)
    monkeypatch.setattr(xf, "emit_mirror", emit)
    monkeypatch.setattr(xf, "mark_mirrored", mark)
    monkeypatch.setattr(cx, "is_partner_home", is_partner_home)
    assert _run(worker._sweep_outbox(DB())) == 1
    assert emitted == ["ctr_n"] and mirrored == [("ctr_p", 5), ("ctr_n", 3)]


def test_a_home_is_a_partners_by_the_whole_host_of_a_partner_row():
    rows = [peer("partner-eu", url="https://registry.partner.example"), peer("asia", kind="frame", verdict="licensed", url="https://asia.theprotocol.cloud")]
    db = _DB([("FROM peer_registries", _Res(rows=rows))])
    assert _run(cx.is_partner_home(db, "https://registry.partner.example:8443")) is True
    assert _run(cx.is_partner_home(db, "https://registry.partner.example.evil.test")) is False
    assert _run(cx.is_partner_home(db, "https://eu.partner.example")) is False           # another host of the same domain
    assert _run(cx.is_partner_home(db, "https://asia.theprotocol.cloud")) is False        # a registry of this network
    assert _run(cx.is_partner_home(db, None)) is False and _run(cx.is_partner_home(db, "")) is False


def test_a_partners_accept_is_refused_while_the_treaty_winds_down_and_its_hand_in_is_not(monkeypatch):
    from tests.test_contract_cross_root_courier_v0688_tc import PARTNER as P, _applied_calls, _wire_receiver, bond, command, row
    mode(monkeypatch, "closing")
    who = types.SimpleNamespace(value=P, asked=[])

    async def partner_caller(db, spiffe):
        return who.value
    monkeypatch.setattr(cx, "partner_caller", partner_caller)
    db, _audits = _wire_receiver(monkeypatch, row=row())
    calls = _applied_calls(monkeypatch)
    bond(monkeypatch)
    with pytest.raises(HTTPException) as caught:
        _run(command(db))
    assert caught.value.status_code == 409 and "winding down" in caught.value.detail
    assert [c for c in calls if c[0] == "accept"] == []
    out = _run(command(db, "milestone.submit", payload={"seq": 1, "deliverable": {"url": "https://x"}}))
    assert out["applied"] is True and "submit" in [c[0] for c in calls]
