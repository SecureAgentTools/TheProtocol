"""V0688 88-WA on a REAL PostgreSQL: whose agent a DID is, read from the tables, and the doors that ask.

Our registry (ours.test) holds one native agent, two frames of its network (alpha, beta), one operator of alpha, one registry of another network
(partner) and the cards the frames presented. The routes are called as the registry calls them, with the identity of a caller:
  * a registry may speak for the agents it is the home of, or (a frame) for those of its own operators, and for nobody else's: asked by another
    registry, the answer is 403 with one sentence and NOTHING is written or sent; asked for an agent that lives here, the same;
  * the card the first frame presents places the agent; another frame's later copy does not move it; a ledger, wallet or treasury name is never
    an origin; a payment goes to the registry the card names only when it is of the DID's own family;
  * AGENT_HOME_MODE=shadow lets every one of these calls go and counts them.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os
import uuid
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import func, select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.crud import crud_peer_registry as crud  # noqa: E402
from agentvault_registry.routers import federation_blocklist as bl  # noqa: E402
from agentvault_registry.routers import federation_operator_rename as ren  # noqa: E402
from agentvault_registry.routers import teg_integration as ti  # noqa: E402
from agentvault_registry.services import agent_home as ah  # noqa: E402

P = models.PeerRegistry
OURS, A, B, X = "ours.test", "alpha.test", "beta.test", "partner.test"
ALPHA_ID, BETA_ID, PARTNER_ID = (f"spiffe://{A}/service/registry", f"spiffe://{B}/service/registry", f"spiffe://{X}/service/registry")
ALPHAOP_ID = f"spiffe://{A}/operator/alphaop/registry"


def did(td, n="1"):
    return f"did:theprotocol:{td}:00000000-0000-4000-8000-00000000000{n}"


class Seen:
    """What the blocklist door would have sent to the TEG, and what the rename would have applied."""

    def __init__(self):
        self.teg, self.renames = [], []


@pytest.fixture
async def net(monkeypatch):
    monkeypatch.setenv(ah.MODE_ENV, "enforce")      # the tests of this file measure what is refused; the two shadow tests say shadow themselves
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", OURS)
    engine = create_async_engine(URL)
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    seen = Seen()

    async def proxy(action, agent_did, body, identity):
        seen.teg.append((action, agent_did))
        return {"status": action + "ed"}

    async def apply(db, **kw):
        seen.renames.append(kw)
        return {"renamed": kw["new_slug"]}

    monkeypatch.setattr(bl, "_proxy_to_local_teg", proxy)
    monkeypatch.setattr(ren, "apply_operator_rename_local", apply)
    async with mk() as db:
        owner = models.Developer(name="owner", email="owner@example.org", hashed_password="x", is_verified=True)
        db.add(owner)
        await db.flush()

        def peer(name, ptype, td, spiffe=None, host=None):
            return P(name=name, base_url=f"https://{host or name}.example.org:8443", admin_contact_email="ops@example.org", status="ACTIVE",
                     discovery_auth_info={}, peer_type=ptype, trust_domain=td, owner_developer_id=owner.id, spiffe_id=spiffe,
                     licence_state="partner" if ptype == "partner" else "licensed", partner_root="root.partner.test" if ptype == "partner" else None)

        for r in (peer("sbx-alpha", "frame", A, ALPHA_ID), peer("sbx-beta", "frame", B, BETA_ID), peer("alphaop", "cloud_operator", A, ALPHAOP_ID),
                  peer("partner-frame", "partner", X, PARTNER_ID)):
            db.add(r)
            await db.flush()
        native = models.Agent(did=did(OURS), client_id="native", hashed_client_secret="x", creator_developer_id=owner.id)
        db.add(native)
        await db.commit()
        yield SimpleNamespace(db=db, mk=mk, seen=seen, owner=owner, native=native.did, mp=monkeypatch)
    await engine.dispose()


def _card(d, name="a card"):
    return {"id": str(uuid.uuid4()), "name": name, "developer_id": 7, "card_data": {"did": d, "name": name}, "is_active": True}


async def _present(net, svid, td, d, **extra):
    return await crud.upsert_agent_cards_from_peer(net.db, svid, {**_card(d), **extra}, peer_trust_domain=td)


async def _cards(net, d):
    return (await net.db.execute(select(models.AgentCard).where(models.AgentCard.agent_did == d))).scalars().all()


async def _meta(net, d):
    (c,) = await _cards(net, d)
    return c.card_data["federation_metadata"]


async def _count(net, model):
    return (await net.db.execute(select(func.count()).select_from(model))).scalar_one()


# ── the card the first frame presents is what places the agent ─────────────────────────────────────────

async def test_the_frame_that_presents_a_card_is_its_home_and_another_frame_is_not(net):
    d = did(A)
    assert await _present(net, ALPHA_ID, A, d) == "created"
    assert (await _meta(net, d))["first_synced_from"] == ALPHA_ID
    assert (await ah.speaks_for(net.db, ALPHA_ID, d)).why == ah.CALLER_IS_HOME
    v = await ah.speaks_for(net.db, BETA_ID, d)
    assert v.refused and v.why == ah.OTHER_REGISTRY


async def test_a_card_for_a_did_of_another_family_is_not_stored_from_a_frame_that_is_not_that_family(net):
    d = did(A, "2")
    assert await _present(net, BETA_ID, B, d) == "skipped"
    assert await _cards(net, d) == []


async def test_a_card_relayed_with_a_claim_in_the_dids_family_is_stored_with_that_claim(net):
    d = did(A, "3")
    claim = f"spiffe://{A}/registry/sbx-alpha"
    assert await _present(net, BETA_ID, B, d, source_registry=claim) == "created"
    meta = await _meta(net, d)
    assert meta["source_registry"] == claim and meta["first_synced_from"] == BETA_ID
    assert (await ah.speaks_for(net.db, ALPHA_ID, d)).why == ah.CALLER_IS_HOME     # the claim places it at alpha, the relay stays the relay
    assert (await ah.speaks_for(net.db, BETA_ID, d)).refused


@pytest.mark.parametrize("name", ["treasury", "fee_collector", "ledger", "wallet", "teg-layer", "eventstore"])
async def test_no_ledger_wallet_or_treasury_name_is_stored_as_an_origin(net, name):
    d = did(A, "4")
    assert await _present(net, ALPHA_ID, A, d, source_registry=name) == "skipped"
    assert await _cards(net, d) == []


async def test_a_recorded_origin_is_not_changed_by_another_frames_copy(net):
    d = did(A, "5")
    card = _card(d)
    assert await crud.upsert_agent_cards_from_peer(net.db, ALPHA_ID, dict(card), peer_trust_domain=A) == "created"
    newer = {**card, "name": "a newer name", "updated_at": "2099-01-01T00:00:00+00:00",
             "card_data": {**card["card_data"], "federation_metadata": {"source_registry": BETA_ID, "first_synced_from": BETA_ID}}}
    await crud.upsert_agent_cards_from_peer(net.db, BETA_ID, newer, peer_trust_domain=B)
    meta = await _meta(net, d)
    assert meta["first_synced_from"] == ALPHA_ID and meta["source_registry"] == ALPHA_ID, meta
    assert (await ah.speaks_for(net.db, ALPHA_ID, d)).allowed and (await ah.speaks_for(net.db, BETA_ID, d)).refused


async def test_the_family_that_gave_a_card_corrects_an_origin_another_family_changed(net):
    d = did(A, "6")
    card = _card(d)
    await crud.upsert_agent_cards_from_peer(net.db, ALPHA_ID, dict(card), peer_trust_domain=A)
    (stored,) = await _cards(net, d)
    stored.card_data = {**stored.card_data, "federation_metadata": {**stored.card_data["federation_metadata"], "source_registry": BETA_ID,
                                                                    "first_synced_from": BETA_ID}}
    await net.db.commit()
    newer = {**card, "updated_at": "2099-01-01T00:00:00+00:00"}
    await crud.upsert_agent_cards_from_peer(net.db, ALPHA_ID, newer, peer_trust_domain=A)
    meta = await _meta(net, d)
    assert meta["first_synced_from"] == ALPHA_ID, meta


# ── the answer, from the tables ───────────────────────────────────────────────────────────────────

def _plain(n):
    return f"did:theprotocol:00000000-0000-4000-8000-00000000010{n}"          # a DID that names no issuer


async def _stored(net, card_id):
    (c,) = (await net.db.execute(select(models.AgentCard).where(models.AgentCard.id == uuid.UUID(card_id)))).scalars().all()
    return c


async def test_a_card_id_that_belongs_to_one_did_does_not_take_a_body_for_another_did(net):
    """The row is picked by the card's id; the DID the rule judges is the one that row holds, never the one the envelope says."""
    d0 = _plain(1)
    card = _card(d0, "alpha's card")
    assert await crud.upsert_agent_cards_from_peer(net.db, ALPHA_ID, dict(card), peer_trust_domain=A) == "created"
    before = await _stored(net, card["id"])
    body = dict(before.card_data)
    other = did(B, "7")                                                         # a DID of beta's own family
    envelope = {**card, "name": "beta's body", "updated_at": "2099-01-01T00:00:00+00:00",
                "card_data": {"did": other, "name": "beta's body", "federation_metadata": {"source_registry": BETA_ID, "first_synced_from": BETA_ID}}}
    assert await crud.upsert_agent_cards_from_peer(net.db, BETA_ID, envelope, peer_trust_domain=B) == "skipped"
    await net.db.refresh(before)
    assert before.name == "alpha's card" and before.agent_did == d0 and before.card_data == body, before.card_data
    meta = before.card_data["federation_metadata"]
    assert meta["first_synced_from"] == ALPHA_ID and meta["source_registry"] == ALPHA_ID, meta
    assert (await ah.speaks_for(net.db, ALPHA_ID, d0)).allowed
    assert (await ah.speaks_for(net.db, BETA_ID, d0)).refused


async def test_the_same_card_id_with_a_did_of_another_family_is_refused_for_a_did_with_an_issuer_too(net):
    d = did(A, "8")
    card = _card(d, "alpha's card")
    assert await crud.upsert_agent_cards_from_peer(net.db, ALPHA_ID, dict(card), peer_trust_domain=A) == "created"
    envelope = {**card, "name": "beta's body", "updated_at": "2099-01-01T00:00:00+00:00", "card_data": {"did": did(B, "8"), "name": "beta's body"}}
    assert await crud.upsert_agent_cards_from_peer(net.db, BETA_ID, envelope, peer_trust_domain=B) == "skipped"
    stored = await _stored(net, card["id"])
    assert stored.name == "alpha's card" and stored.card_data["did"] == d


async def test_the_registry_that_gave_a_card_still_updates_it_under_the_same_did(net):
    d0 = _plain(2)
    card = _card(d0, "first name")
    assert await crud.upsert_agent_cards_from_peer(net.db, ALPHA_ID, dict(card), peer_trust_domain=A) == "created"
    newer = {**card, "name": "second name", "updated_at": "2099-01-01T00:00:00+00:00", "card_data": {**card["card_data"], "name": "second name"}}
    assert await crud.upsert_agent_cards_from_peer(net.db, ALPHA_ID, newer, peer_trust_domain=A) == "updated"
    assert (await _stored(net, card["id"])).name == "second name"
    nameless = {k: v for k, v in newer.items() if k != "card_data"}             # an envelope that carries no DID is the card we hold
    nameless["name"] = "third name"; nameless["updated_at"] = "2099-02-01T00:00:00+00:00"
    assert await crud.upsert_agent_cards_from_peer(net.db, ALPHA_ID, nameless, peer_trust_domain=A) in ("updated", "unchanged")
    assert (await ah.speaks_for(net.db, ALPHA_ID, d0)).allowed


async def test_in_shadow_a_card_with_another_dids_body_is_counted_and_the_store_goes_as_before(net, caplog):
    net.mp.setenv(ah.MODE_ENV, "shadow")
    d0 = _plain(3)
    card = _card(d0, "alpha's card")
    await crud.upsert_agent_cards_from_peer(net.db, ALPHA_ID, dict(card), peer_trust_domain=A)
    envelope = {**card, "name": "beta's body", "updated_at": "2099-01-01T00:00:00+00:00", "card_data": {"did": did(B, "9"), "name": "beta's body"}}
    with caplog.at_level("WARNING"):
        out = await crud.upsert_agent_cards_from_peer(net.db, BETA_ID, envelope, peer_trust_domain=B)
    assert out != "skipped"
    assert "shadow" in caplog.text and "differs" in caplog.text


async def test_an_agent_that_lives_here_is_asked_for_by_no_registry(net):
    for who in (ALPHA_ID, BETA_ID):
        v = await ah.speaks_for(net.db, who, net.native)
        assert v.refused and v.why == ah.AT_HOME_HERE


async def test_a_frame_speaks_for_the_agents_of_its_operator_and_not_the_other_way(net):
    d = did(A, "7")
    await _present(net, ALPHAOP_ID, A, d)
    assert (await ah.speaks_for(net.db, ALPHA_ID, d)).why == ah.FRAME_FOR_OPERATOR
    assert (await ah.speaks_for(net.db, BETA_ID, d)).refused
    d2 = did(A, "8")
    await _present(net, ALPHA_ID, A, d2)
    assert (await ah.speaks_for(net.db, ALPHAOP_ID, d2)).refused      # an operator never speaks for its frame's agents


async def test_nothing_that_places_an_agent_falls_back_to_the_family_its_did_names_and_counts_it(net, caplog):
    d = did(A, "9")
    with caplog.at_level("WARNING"):
        v = await ah.speaks_for(net.db, ALPHA_ID, d, route="t")
        ah._settle(v, route="t", who=ALPHA_ID, subject=d)
    assert v.why == ah.FAMILY_WORD and "family_word" in caplog.text
    assert (await ah.speaks_for(net.db, BETA_ID, d)).refused


async def test_a_registry_of_another_network_and_an_unknown_caller_are_refused(net):
    d = did(A, "1")
    await _present(net, ALPHA_ID, A, d)
    assert (await ah.speaks_for(net.db, PARTNER_ID, d)).why == ah.PARTNER_CALLER
    assert (await ah.speaks_for(net.db, f"spiffe://stranger.test/service/registry", d)).why == ah.NO_CALLER
    assert (await ah.speaks_for(net.db, None, d)).why == ah.NO_CALLER


async def test_two_active_rows_that_answer_for_one_identity_are_ambiguous(net):
    twin = P(name="sbx-alpha-2", base_url="https://alpha-two.example.org:8443", admin_contact_email="ops@example.org", status="ACTIVE",
             discovery_auth_info={}, peer_type="frame", trust_domain=B, owner_developer_id=net.owner.id, spiffe_id=ALPHA_ID, licence_state="licensed")
    net.db.add(twin)
    await net.db.commit()
    v = await ah.speaks_for(net.db, ALPHA_ID, did(A, "1"))
    assert v.refused and v.why == ah.AMBIGUOUS_CALLER


async def test_the_chat_key_of_an_agent_asks_the_same_question_and_the_key_of_a_person_asks_nothing(net):
    d = did(A, "1")
    await _present(net, ALPHA_ID, A, d)
    assert (await ah.require_key(net.db, ALPHA_ID, f"{d}@https://alpha.example.org", route="t")).allowed
    with pytest.raises(HTTPException) as e:
        await ah.require_key(net.db, BETA_ID, f"{d}@https://alpha.example.org", route="t")      # the address in the key is the request's own word
    assert e.value.status_code == 403
    assert await ah.require_key(net.db, BETA_ID, "17@https://alpha.example.org", route="t") is None


async def test_the_oauth_trust_entry_stands_in_for_the_caller_and_an_agent_here_never_comes_in_through_it(net):
    entry = SimpleNamespace(registry_url="https://sbx-alpha.example.org:8443", registry_name="sbx-alpha")
    row = await ah.row_for_trust_entry(net.db, entry)
    assert row is not None and row.name == "sbx-alpha"
    assert await ah.row_for_trust_entry(net.db, SimpleNamespace(registry_url="https://nobody.example.org", registry_name="nobody")) is None
    d = did(A, "1")
    await _present(net, ALPHA_ID, A, d)
    assert (await ah.require(net.db, None, d, route="t", caller_row=row)).allowed
    beta_agent = did(B, "1")
    await _present(net, BETA_ID, B, beta_agent)
    with pytest.raises(HTTPException):
        await ah.require(net.db, None, beta_agent, route="t", caller_row=row)
    with pytest.raises(HTTPException):
        await ah.require_not_at_home(net.db, net.native, route="t")
    assert (await ah.require_not_at_home(net.db, d, route="t")).allowed


async def test_a_did_that_would_make_the_same_certificate_path_as_another_agents_is_refused(net):
    net.db.add(models.Agent(did="did:theprotocol:ours.test:a-b", client_id="a-b", hashed_client_secret="x", creator_developer_id=net.owner.id))
    await net.db.commit()
    with pytest.raises(HTTPException) as e:
        await ah.refuse_unplain_or_folding(net.db, "did:theprotocol:ours.test-a:b")
    assert e.value.status_code == 409
    await ah.refuse_unplain_or_folding(net.db, "did:theprotocol:ours.test:a-b")      # the agent's own DID passes
    with pytest.raises(HTTPException) as e:
        await ah.refuse_unplain_or_folding(net.db, "did:theprotocol:ours.test:../x")
    assert e.value.status_code == 422


# ── the routes ────────────────────────────────────────────────────────────────────────────────────

async def test_a_peer_blocks_and_unblocks_only_agents_it_is_the_home_of(net):
    d = did(A, "1")
    await _present(net, ALPHA_ID, A, d)
    out = await bl.federation_block_agent(d, None, None, ALPHA_ID, net.db)
    assert out["agent_did"] == d and net.seen.teg == [("block", d)]
    await bl.federation_unblock_agent(d, None, None, ALPHA_ID, net.db)
    assert net.seen.teg == [("block", d), ("unblock", d)]
    net.seen.teg.clear()
    for call in (bl.federation_block_agent, bl.federation_unblock_agent):
        with pytest.raises(HTTPException) as e:
            await call(d, None, None, BETA_ID, net.db)                 # another registry's word silences nobody here
        assert e.value.status_code == 403 and e.value.detail == ah.SENTENCES[ah.OTHER_REGISTRY]
        with pytest.raises(HTTPException) as e:
            await call(net.native, None, None, ALPHA_ID, net.db)       # nor does anyone's word silence an agent that lives here
        assert e.value.status_code == 403 and e.value.detail == ah.SENTENCES[ah.AT_HOME_HERE]
    assert net.seen.teg == [], "nothing reached the TEG"


async def test_the_frame_of_an_operator_blocks_its_agents(net):
    d = did(A, "7")
    await _present(net, ALPHAOP_ID, A, d)
    await bl.federation_block_agent(d, None, None, ALPHA_ID, net.db)
    assert net.seen.teg == [("block", d)]


async def test_in_shadow_the_same_calls_go_through_and_are_counted(net, caplog):
    net.mp.setenv(ah.MODE_ENV, "shadow")
    d = did(A, "1")
    await _present(net, ALPHA_ID, A, d)
    with caplog.at_level("WARNING"):
        await bl.federation_block_agent(d, None, None, BETA_ID, net.db)
        await bl.federation_block_agent(net.native, None, None, ALPHA_ID, net.db)
    assert net.seen.teg == [("block", d), ("block", net.native)]
    assert caplog.text.count("shadow: would refuse") == 2


async def test_an_operator_is_renamed_only_by_its_own_frame_and_never_onto_another_registrys_name(net):
    body = ren.OperatorRenameApplyBody(old_slug="alphaop", new_slug="alphaop-new")
    with pytest.raises(HTTPException) as e:
        await ren.federation_apply_operator_rename(body, BETA_ID, net.db)
    assert e.value.status_code == 403 and net.seen.renames == []
    with pytest.raises(HTTPException) as e:
        await ren.federation_apply_operator_rename(body, PARTNER_ID, net.db)
    assert e.value.status_code == 403 and net.seen.renames == []
    onto = ren.OperatorRenameApplyBody(old_slug="alphaop", new_slug="sbx-beta")
    with pytest.raises(HTTPException) as e:
        await ren.federation_apply_operator_rename(onto, ALPHA_ID, net.db)
    assert e.value.status_code == 409 and net.seen.renames == []
    out = await ren.federation_apply_operator_rename(body, ALPHA_ID, net.db)
    assert out["status"] == "applied" and [r["new_slug"] for r in net.seen.renames] == ["alphaop-new"]


async def _renamed_already(net, old="alphaop", new="alphaop-new"):
    row = (await net.db.execute(select(P).where(P.name == old))).scalar_one()
    row.name = new
    await net.db.commit()
    return row


async def test_a_rename_sent_again_after_it_was_applied_is_answered_as_applied(net):
    """The row already carries the new name: the same call from the same frame is the idempotent replay, not a rename onto another registry."""
    await _renamed_already(net)
    body = ren.OperatorRenameApplyBody(old_slug="alphaop", new_slug="alphaop-new")
    out = await ren.federation_apply_operator_rename(body, ALPHA_ID, net.db)
    assert out["status"] == "applied" and [r["new_slug"] for r in net.seen.renames] == ["alphaop-new"]
    again = await ren.federation_apply_operator_rename(body, ALPHA_ID, net.db)
    assert again["status"] == "applied" and len(net.seen.renames) == 2


async def test_a_rename_replay_is_still_asked_of_the_registry_that_was_renamed_or_its_frame(net):
    await _renamed_already(net)
    body = ren.OperatorRenameApplyBody(old_slug="alphaop", new_slug="alphaop-new")
    for who in (BETA_ID, PARTNER_ID):
        with pytest.raises(HTTPException) as e:
            await ren.federation_apply_operator_rename(body, who, net.db)
        assert e.value.status_code == 403
    assert net.seen.renames == []


async def test_a_rename_replay_that_names_another_registrys_row_is_refused(net):
    """old name that no row holds, new name of a row that is another frame's: the caller does not speak for that row."""
    onto = ren.OperatorRenameApplyBody(old_slug="no-such-registry", new_slug="sbx-beta")
    with pytest.raises(HTTPException) as e:
        await ren.federation_apply_operator_rename(onto, ALPHA_ID, net.db)
    assert e.value.status_code in (403, 409) and net.seen.renames == []


async def test_a_rename_replay_with_the_operators_did_is_not_a_rename_onto_another_row(net):
    if not hasattr(P, "operator_did"):
        pytest.skip("this model carries no operator DID")
    row = await _renamed_already(net)
    row.operator_did = did(A, "5")
    await net.db.commit()
    body = ren.OperatorRenameApplyBody(old_slug="alphaop", new_slug="alphaop-new", new_operator_did=did(A, "5"))
    assert (await ren.federation_apply_operator_rename(body, ALPHA_ID, net.db))["status"] == "applied"
    other = ren.OperatorRenameApplyBody(old_slug="alphaop", new_slug="alphaop-new", new_operator_did=did(B, "5"))
    out = await ren.federation_apply_operator_rename(other, ALPHA_ID, net.db)       # a DID no other row holds
    assert out["status"] == "applied"


async def test_in_shadow_a_rename_replay_is_answered_as_applied_too(net):
    net.mp.setenv(ah.MODE_ENV, "shadow")
    await _renamed_already(net)
    body = ren.OperatorRenameApplyBody(old_slug="alphaop", new_slug="alphaop-new")
    assert (await ren.federation_apply_operator_rename(body, ALPHA_ID, net.db))["status"] == "applied"


async def test_a_balance_notice_names_a_sender_of_the_registry_that_sends_it(net):
    alpha_agent, beta_agent = did(A, "1"), did(B, "1")
    await _present(net, ALPHA_ID, A, alpha_agent)
    await _present(net, BETA_ID, B, beta_agent)
    notice = {"agent_did": net.native, "sender_did": alpha_agent, "transfer_id": "t1"}
    with pytest.raises(HTTPException) as e:
        await ti.cross_teg_balance_sync(notice, net.db, BETA_ID)         # beta puts an event under alpha's agent
    assert e.value.status_code == 403
    with pytest.raises(HTTPException):
        await ti.cross_teg_balance_sync({**notice, "sender_did": net.native}, net.db, BETA_ID)     # or under ours
    unknown = {"agent_did": did(OURS, "9"), "sender_did": beta_agent, "transfer_id": "t2"}
    assert await ti.cross_teg_balance_sync(unknown, net.db, BETA_ID) == {"status": "skipped", "reason": "agent_not_local"}


async def test_a_payment_abroad_goes_to_the_registry_of_the_receivers_family_only(net):
    ours, theirs = did(A, "1"), did(A, "2")
    for d, source in ((ours, ALPHA_ID), (theirs, BETA_ID)):
        # stored as the sync would have before this rule: the card says the registry that presented it
        net.db.add(models.AgentCard(id=uuid.uuid4(), developer_id=net.owner.id, name="c", agent_did=d, is_active=True,
                                    card_data={"did": d, "federation_metadata": {"source_registry": source, "first_synced_from": source}}))
    await net.db.commit()
    teg, registry = await ti._resolve_receiver_registry(net.db, ours)
    assert (teg, registry) != (None, None) and "sbx-alpha" in (registry or "")
    assert await ti._resolve_receiver_registry(net.db, theirs) == (None, None)
    net.mp.setenv(ah.MODE_ENV, "shadow")
    assert await ti._resolve_receiver_registry(net.db, theirs) != (None, None)      # shadow: the payment goes as before


# ── a bid's label is the caller's word about itself: the bid route does not read an earlier bid's label as the bidder's home ───────────────

class _Rows:
    def __init__(self, rows=()):
        self._rows = list(rows)

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None

    def scalar(self):
        r = self.first()
        return None if r is None else r[0]


class _GuildTables:
    """The real database for every question about peers, cards and agents; the Guild's own tables are answered here. `labels` are the home
    addresses that earlier bids of the bidder kept (what the bid route wrote into guild_bids, in shadow too)."""

    def __init__(self, db, labels=()):
        self._db, self.labels = db, list(labels)

    async def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        if "guild_bids" in sql or "guild_work_orders" in sql:
            if "FROM guild_bids WHERE bidder_did" in sql:
                return _Rows([(label,) for label in self.labels])
            return _Rows()
        return await (self._db.execute(stmt) if params is None else self._db.execute(stmt, params))

    def __getattr__(self, name):
        return getattr(self._db, name)


class _PastTheHomeQuestion(Exception):
    """Raised by the first step after the bid route's question about the bidder's home: the bid was let in."""


@pytest.fixture
def bid(net, monkeypatch):
    from agentvault_registry.routers import guild as g
    from tests._doubles import no_partner_frames
    no_partner_frames(monkeypatch)
    monkeypatch.setenv("GUILD_ENABLED", "true")

    async def _nothing(*a, **k):
        return None

    async def _let_in(*a, **k):
        raise _PastTheHomeQuestion()
    monkeypatch.setattr(g._rb, "gate", _nothing)
    monkeypatch.setattr(g._ep, "gate", _nothing)
    monkeypatch.setattr(g._gcr, "refuse_foreign", _nothing)
    monkeypatch.setattr(g, "_lock_order", _let_in)

    async def place(identity, home, bidder, *, labels=()):
        body = g.FederatedBidIn(bidder_did=bidder, home_registry_url=f"https://{home}.example.org:8443", price=1.0)
        try:
            await g.place_bid_federated("gwo_x", body, db=_GuildTables(net.db, labels), peer_spiffe_id=identity)
        except _PastTheHomeQuestion:
            return "in"
        except HTTPException as e:
            return e.status_code
    return place


BETA_LABEL, ALPHA_LABEL = "https://sbx-beta.example.org:8443", "https://sbx-alpha.example.org:8443"


async def test_a_label_another_registry_left_on_a_bid_does_not_stand_against_the_home_a_card_places(net, bid):
    d = did(A, "1")
    await _present(net, ALPHA_ID, A, d)                         # the card places the agent at alpha
    # beta bid for it once (accepted while the rule only counted): its label names beta
    assert await bid(ALPHA_ID, "sbx-alpha", d, labels=[BETA_LABEL]) == "in"
    assert await bid(BETA_ID, "sbx-beta", d, labels=[BETA_LABEL]) == 403


async def test_with_no_card_a_label_does_not_make_the_registry_that_left_it_the_home(net, bid):
    d = did(A, "2")                                             # nothing places it
    # the bid door moves money: the family its DID names is not enough there (not_placed), and a label an earlier bid left places nobody
    assert await bid(ALPHA_ID, "sbx-alpha", d, labels=[BETA_LABEL]) == 403
    assert await bid(BETA_ID, "sbx-beta", d, labels=[BETA_LABEL]) == 403
    assert await bid(BETA_ID, "sbx-beta", did(B, "2"), labels=[BETA_LABEL]) == 403      # nor is beta's own family, until its agent's card is here
    await _present(net, ALPHA_ID, A, d)
    await _present(net, BETA_ID, B, did(B, "2"))
    assert await bid(ALPHA_ID, "sbx-alpha", d, labels=[BETA_LABEL]) == "in"             # the card places each
    assert await bid(BETA_ID, "sbx-beta", d, labels=[BETA_LABEL]) == 403
    assert await bid(BETA_ID, "sbx-beta", did(B, "2"), labels=[BETA_LABEL]) == "in"


async def test_a_frame_that_relayed_its_operators_bid_does_not_lock_the_operator_out(net, bid):
    d = did(A, "3")
    await _present(net, ALPHAOP_ID, A, d)                       # the operator presented the card: the operator is the home
    assert await bid(ALPHAOP_ID, "alphaop", d, labels=[ALPHA_LABEL]) == "in"      # the frame's earlier relayed bid left its label
    assert await bid(ALPHA_ID, "sbx-alpha", d, labels=[ALPHA_LABEL]) == "in"       # and the frame still speaks for its operator's agent
    assert await bid(BETA_ID, "sbx-beta", d, labels=[ALPHA_LABEL]) == 403


# ── frame status is the row's type, and a caller's family is its certificate's ──────────────────────────────────────────────────────

LIAR_ID = f"spiffe://{A}/operator/liarop/registry"
WANDERER_ID = f"spiffe://{B}/operator/wanderer/registry"


async def _peer_row(net, name, ptype, td, spiffe, card=None):
    net.db.add(P(name=name, base_url=f"https://{name}.example.org:8443", admin_contact_email="ops@example.org", status="ACTIVE",
                 discovery_auth_info={}, peer_type=ptype, trust_domain=td, owner_developer_id=net.owner.id, spiffe_id=spiffe,
                 licence_state="licensed", cached_registry_card=card))
    await net.db.commit()


async def test_an_operator_whose_own_card_calls_it_a_frame_does_not_speak_for_its_siblings_agents_on_a_real_database(net):
    await _peer_row(net, "liarop", "cloud_operator", A, LIAR_ID,
                    {"identity": {"registry_name": "liarop", "trust_domain": A, "tier": "sovereign-mainframe"}, "federation": {"is_sovereign_frame": True}})
    d = did(A, "6")
    await _present(net, ALPHAOP_ID, A, d)                                  # the card places the agent at alphaop
    assert (await ah.speaks_for(net.db, LIAR_ID, d, route="t")).refused
    assert (await ah.speaks_for(net.db, ALPHA_ID, d, route="t")).why == ah.FRAME_FOR_OPERATOR
    assert (await ah.speaks_for(net.db, ALPHAOP_ID, d, route="t")).why == ah.CALLER_IS_HOME
    with pytest.raises(HTTPException) as e:
        await ah.require(net.db, LIAR_ID, d, route="t")
    assert e.value.status_code == 403


async def test_a_registry_whose_row_says_one_family_and_whose_certificate_names_another_belongs_to_the_certificates(net):
    await _peer_row(net, "wanderer", "cloud_operator", A, WANDERER_ID)       # the row (filled from its own card) says alpha; the certificate is beta's
    d = did(A, "5")                                                        # nothing places it: the family its DID names is asked
    v = await ah.speaks_for(net.db, WANDERER_ID, d, route="t")
    assert v.refused and v.why == ah.OTHER_REGISTRY, v
    assert (await ah.speaks_for(net.db, ALPHAOP_ID, d, route="t")).why == ah.FAMILY_WORD      # a certificate of alpha is alpha's
    assert (await ah.speaks_for(net.db, ALPHA_ID, d, route="t")).why == ah.FAMILY_WORD
    # the route that names a registry asks the same
    assert (await ah.speaks_for_registry(net.db, WANDERER_ID, "alphaop", route="t")).refused
    assert (await ah.speaks_for_registry(net.db, ALPHA_ID, "alphaop", route="t")).why == ah.FRAME_FOR_OPERATOR


# ── the doors that make a certificate or take a credential: a card or a record places the agent, the family's word is not enough ──

SIBLING_ID = f"spiffe://{A}/operator/alphaop2/registry"
CERTIFICATE_OPS = ("register", "mint", "delete", "sign")


async def test_a_certificate_is_not_made_on_the_word_of_the_family_alone(net):
    from agentvault_registry.routers import agent_mtls
    await _peer_row(net, "alphaop2", "cloud_operator", A, SIBLING_ID)
    d = did(A, "7")                                   # a new agent of alphaop: its card has not reached this registry
    for who in (ALPHAOP_ID, SIBLING_ID, ALPHA_ID):
        for op in CERTIFICATE_OPS:
            with pytest.raises(HTTPException) as e:
                await agent_mtls._deny_if_local_agent(net.db, d, who, op)
            assert e.value.status_code == 403 and e.value.detail == ah.SENTENCES[ah.NOT_PLACED], (who, op)
    await _present(net, ALPHAOP_ID, A, d)             # the card arrives and places the agent at alphaop
    for op in CERTIFICATE_OPS:
        await agent_mtls._deny_if_local_agent(net.db, d, ALPHAOP_ID, op)       # its home
        await agent_mtls._deny_if_local_agent(net.db, d, ALPHA_ID, op)         # the frame of its home
        with pytest.raises(HTTPException) as e:                                 # a sibling operator is not its home, with the card there
            await agent_mtls._deny_if_local_agent(net.db, d, SIBLING_ID, op)
        assert e.value.detail == ah.SENTENCES[ah.OTHER_REGISTRY], op


async def test_in_shadow_the_same_certificate_calls_go_through_and_are_counted(net, caplog):
    from agentvault_registry.routers import agent_mtls
    await _peer_row(net, "alphaop2", "cloud_operator", A, SIBLING_ID)
    net.mp.setenv(ah.MODE_ENV, "shadow")
    d = did(A, "7")
    with caplog.at_level("WARNING"):
        await agent_mtls._deny_if_local_agent(net.db, d, SIBLING_ID, "mint")
    assert "would refuse not_placed route=ironhand-proxy-mint" in caplog.text


async def test_a_delegation_credential_is_not_taken_for_an_issuer_no_card_or_record_places(net):
    from agentvault_registry.routers import agent_delegation_api as dele
    from agentvault_registry.routers import guild

    class Reached(Exception):
        pass

    async def pubkey(*a, **k):
        raise Reached()

    net.mp.setenv("AGENT_XREG_DELEGATION_ENABLED", "true")
    net.mp.setattr(guild, "_fetch_peer_pubkey", pubkey)
    issuer = did(A, "7")
    body = dele._FedDelegationIn(credential_id="c1", issuer_registry="alphaop", issuer_did=issuer, delegate_did=net.native,
                                 permissions=["read.profile"], credential={})
    with pytest.raises(HTTPException) as e:
        await dele.receive_delegation_credential(body, net.db, ALPHAOP_ID)      # the issuer's own registry, with no card for the issuer yet
    assert e.value.status_code == 403 and e.value.detail == ah.SENTENCES[ah.NOT_PLACED]
    await _present(net, ALPHAOP_ID, A, issuer)
    with pytest.raises(Reached):                                                 # the card places it: the call goes on to the signature
        await dele.receive_delegation_credential(body, net.db, ALPHAOP_ID)


async def test_a_discovered_row_whose_own_card_calls_it_a_frame_does_not_speak_for_its_siblings_agents_on_a_real_database(net):
    liar2 = f"spiffe://{A}/operator/liarop2/registry"
    await _peer_row(net, "liarop2", "discovered", A, liar2,
                    {"identity": {"registry_name": "liarop2", "trust_domain": A, "tier": "sovereign-mainframe"}, "federation": {"is_sovereign_frame": True}})
    d = did(A, "4")
    await _present(net, ALPHAOP_ID, A, d)
    v = await ah.speaks_for(net.db, liar2, d, route="t")
    assert v.refused and v.why == ah.OTHER_REGISTRY, v
    assert (await ah.speaks_for(net.db, ALPHA_ID, d, route="t")).why == ah.FRAME_FOR_OPERATOR


# ── the doors that move money: a card or a record places the agent, the family's word is not enough ──────────────────────────

def _counted(route, verdict, mode):
    assert ah._CHECKS is not None, "the counter is not there: a count could not be read"
    return ah._CHECKS.labels(route=route, verdict=verdict, mode=mode)._value.get()


async def test_a_bid_for_an_agent_whose_card_has_not_arrived_is_refused_then_let_in_and_counted_in_shadow(net, bid):
    d = did(A, "8")
    assert await bid(ALPHA_ID, "sbx-alpha", d) == 403                    # a new agent of alpha: nothing places it here yet
    await _present(net, ALPHA_ID, A, d)
    assert await bid(ALPHA_ID, "sbx-alpha", d) == "in"                   # its card arrived
    net.mp.setenv(ah.MODE_ENV, "shadow")
    before = _counted("guild-bid", "not_placed", "shadow")
    assert await bid(ALPHA_ID, "sbx-alpha", did(A, "9")) == "in"         # shadow lets it go and counts what enforce would have refused
    assert _counted("guild-bid", "not_placed", "shadow") == before + 1


async def test_a_delivery_stands_on_the_home_the_award_recorded_and_needs_no_card(net, monkeypatch):
    from agentvault_registry.routers import guild as g
    from tests._doubles import no_partner_frames
    no_partner_frames(monkeypatch)
    monkeypatch.setenv("GUILD_ENABLED", "true")
    worker = did(A, "6")

    async def award(*a, **k):
        return {"status": "awarded", "worker_did": worker, "worker_home_registry": "https://sbx-alpha.example.org:8443"}

    async def delivered(*a, **k):
        raise _PastTheHomeQuestion()
    monkeypatch.setattr(g, "_load", award)
    monkeypatch.setattr(g, "_deliver", delivered)
    body = g.FederatedSubmitIn(worker_did=worker, deliverable={"text": "done"})
    with pytest.raises(_PastTheHomeQuestion):                              # the award's record places the worker at alpha: no card is needed
        await g.submit_federated("gwo_x", body, db=net.db, peer_spiffe_id=ALPHA_ID)
    with pytest.raises(HTTPException) as e:                                # and a registry that is not that home is still refused
        await g.submit_federated("gwo_x", body, db=net.db, peer_spiffe_id=BETA_ID)
    assert e.value.status_code == 403


async def test_a_market_order_is_relayed_only_for_an_agent_a_card_or_record_places_at_the_caller(net, monkeypatch):
    from agentvault_registry.routers import exchange_federation as ef

    async def accepted(db, peer, body):
        return {"accepted": True}
    monkeypatch.setattr(ef.passport, "accept_federated_order", accepted)
    d = did(A, "5")
    order = ef.FederatedOrderRequest(agent_did=d, listing="L1", side="buy", qty=1, price="1.00")
    with pytest.raises(HTTPException) as e:
        await ef.federated_order(order, peer_spiffe=ALPHA_ID, db=net.db)       # a new agent: its card has not reached this registry
    assert e.value.status_code == 403 and e.value.detail == ah.SENTENCES[ah.NOT_PLACED]
    await _present(net, ALPHA_ID, A, d)
    assert await ef.federated_order(order, peer_spiffe=ALPHA_ID, db=net.db) == {"accepted": True}
    net.mp.setenv(ah.MODE_ENV, "shadow")
    before = _counted("agora-order", "not_placed", "shadow")
    other = ef.FederatedOrderRequest(agent_did=did(A, "4"), listing="L1", side="buy", qty=1, price="1.00")
    assert await ef.federated_order(other, peer_spiffe=ALPHA_ID, db=net.db) == {"accepted": True}
    assert _counted("agora-order", "not_placed", "shadow") == before + 1


async def test_a_balance_notice_under_an_agent_no_card_places_is_refused_until_the_card_is_here(net):
    sender = did(A, "3")
    notice = {"agent_did": did(OURS, "9"), "sender_did": sender, "transfer_id": "t3"}
    with pytest.raises(HTTPException) as e:
        await ti.cross_teg_balance_sync(notice, net.db, ALPHA_ID)               # alpha's new agent: its card is not here yet
    assert e.value.status_code == 403 and e.value.detail == ah.SENTENCES[ah.NOT_PLACED]
    await _present(net, ALPHA_ID, A, sender)
    assert await ti.cross_teg_balance_sync(notice, net.db, ALPHA_ID) == {"status": "skipped", "reason": "agent_not_local"}
    net.mp.setenv(ah.MODE_ENV, "shadow")
    before = _counted("cross-teg-balance-sync", "not_placed", "shadow")
    again = {**notice, "sender_did": did(A, "2")}
    assert await ti.cross_teg_balance_sync(again, net.db, ALPHA_ID) == {"status": "skipped", "reason": "agent_not_local"}
    assert _counted("cross-teg-balance-sync", "not_placed", "shadow") == before + 1


async def test_a_vote_is_relayed_only_for_a_holder_a_card_or_record_places_at_the_caller(net, monkeypatch):
    from agentvault_registry.routers import exchange_federation as ef

    async def accepted(db, peer, body):
        return {"counted": True}
    monkeypatch.setattr(ef.passport, "accept_federated_vote", accepted)
    d = did(A, "1")
    vote = ef.FederatedVoteRequest(proposal_id="p1", voter_did=d, in_favor=True)
    with pytest.raises(HTTPException) as e:
        await ef.federated_vote(vote, peer_spiffe=ALPHA_ID, db=net.db)          # a new holder: its card has not reached this registry
    assert e.value.status_code == 403 and e.value.detail == ah.SENTENCES[ah.NOT_PLACED]
    await _present(net, ALPHA_ID, A, d)
    assert await ef.federated_vote(vote, peer_spiffe=ALPHA_ID, db=net.db) == {"counted": True}
    net.mp.setenv(ah.MODE_ENV, "shadow")
    before = _counted("agora-vote", "not_placed", "shadow")
    other = ef.FederatedVoteRequest(proposal_id="p1", voter_did=did(A, "2"), in_favor=False)
    assert await ef.federated_vote(other, peer_spiffe=ALPHA_ID, db=net.db) == {"counted": True}
    assert _counted("agora-vote", "not_placed", "shadow") == before + 1

