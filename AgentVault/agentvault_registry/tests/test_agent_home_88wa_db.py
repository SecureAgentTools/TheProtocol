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
from datetime import datetime, timezone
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
        # no model: migration 0136 makes it, and a rename moves the home of the copies it holds (89-CX)
        await c.execute(text("CREATE TABLE contract_replicas (cid VARCHAR(80) PRIMARY KEY, home_registry VARCHAR(300) NOT NULL)"))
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
    with pytest.raises(HTTPException):                               # and another family's frame does not
        await bl.federation_block_agent(d, None, None, BETA_ID, net.db)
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


async def _sister(net, name, slug):
    """A second operator of the alpha family whose row carries `name` and whose certificate carries `slug`."""
    host = "sister" if slug == "sisterop" else slug
    net.db.add(P(name=name, base_url=f"https://{host}.example.org:8443", admin_contact_email="ops@example.org", status="ACTIVE",
                 discovery_auth_info={}, peer_type="cloud_operator", trust_domain=A, owner_developer_id=net.owner.id,
                 spiffe_id=f"spiffe://{A}/operator/{slug}/registry", licence_state="licensed"))
    await net.db.commit()


@pytest.mark.parametrize("old,status_code", [("sbx-beta/registry", 422), (f"spiffe://{B}/service/registry", 422),
                                             ("sisterop", 409), ("Sister Op", 409), ("sister_op", 409)])
async def test_a_rename_rewrites_nothing_under_a_name_another_registry_answers_to(net, old, status_code):
    """89-AH: with no row of the very old name the door asks about the new name's row, the caller's own, while the act rewrites what
    stands under the old one. So the old name is a plain name, and no other row answers to it in any spelling."""
    await _sister(net, "Sister Display", "sisterop")
    await _sister(net, "sister-op", "other-slug")
    body = ren.OperatorRenameApplyBody(old_slug=old, new_slug="alphaop")
    with pytest.raises(HTTPException) as e:
        await ren.federation_apply_operator_rename(body, ALPHAOP_ID, net.db)
    assert e.value.status_code == status_code and net.seen.renames == [], e.value.detail


async def test_a_rename_rewrites_only_the_cards_of_the_renamed_rows_family(net):
    from agentvault_registry.services.operator_rename_apply import apply_operator_rename_local
    ours, theirs = did(A, "1"), did(B, "2")
    assert await _present(net, ALPHAOP_ID, A, ours) == "created"
    assert await _present(net, BETA_ID, B, theirs) == "created"
    for d, td in ((ours, A), (theirs, B)):
        (card,) = await _cards(net, d)
        meta = {**card.card_data["federation_metadata"], "origin_registry_name": "alphaop",
                "source_registry": f"spiffe://{td}/operator/alphaop/registry"}
        card.card_data = {**card.card_data, "federation_metadata": meta}
    await net.db.commit()
    out = await apply_operator_rename_local(net.db, old_slug="alphaop", new_slug="alphaop-new")
    net.db.expire_all()
    assert out["card_rows"] == 1, out
    assert (await _meta(net, ours))["origin_registry_name"] == "alphaop-new"
    assert (await _meta(net, ours))["source_registry"] == f"spiffe://{A}/operator/alphaop-new/registry"
    assert (await _meta(net, theirs))["origin_registry_name"] == "alphaop"


def test_a_slug_is_rewritten_as_a_whole_word_only():
    from agentvault_registry.services.operator_rename_apply import _reslug_value
    assert _reslug_value("spiffe://x/ns/a/sa/registry-london", "london", "paris") == "spiffe://x/ns/a/sa/registry-paris"
    assert _reslug_value("spiffe://x/ns/a/sa/registry-londonderry", "london", "paris") == "spiffe://x/ns/a/sa/registry-londonderry"


SISTER_ID = f"spiffe://{A}/operator/sisterop/registry"
LETTERED = f"did:theprotocol:{A}:00000000-0000-4000-8000-0000000000ab"


async def test_a_chat_key_is_judged_in_the_form_the_act_uses(net):
    """89-AH: the seat code strips `agt:` and lower-cases before it looks for a seat, so the question is asked about that same DID."""
    await _sister(net, "Sister Display", "sisterop")
    assert await _present(net, ALPHAOP_ID, A, LETTERED) == "created"
    at_beta = "https://sbx-beta.example.org"
    for caller, key in ((BETA_ID, f"agt:{net.native}@{at_beta}"), (BETA_ID, f"@agt:{net.native}@{at_beta}"),
                        (BETA_ID, f" AGT:{net.native}@{at_beta}"), (SISTER_ID, f"{LETTERED.upper()}@https://sister.example.org")):
        with pytest.raises(HTTPException) as e:
            await ah.require_key(net.db, caller, key, route="chat-join")
        assert e.value.status_code == 403, key
    verdict = await ah.require_key(net.db, ALPHAOP_ID, f"agt:{LETTERED.upper()}@https://alphaop.example.org", route="chat-join")
    assert verdict.allowed and verdict.why == ah.CALLER_IS_HOME
    assert await ah.require_key(net.db, BETA_ID, f"somebody@{at_beta}", route="chat-join") is None


async def test_a_home_that_is_only_a_family_does_not_open_a_strict_door(net):
    """89-AH: a stored card whose recorded origin no row answers to places the agent at a family, not at a registry."""
    assert await _present(net, ALPHAOP_ID, A, LETTERED) == "created"
    (card,) = await _cards(net, LETTERED)
    meta = {**card.card_data["federation_metadata"], "first_synced_from": f"spiffe://{A}/registry/unknown",
            "source_registry": f"spiffe://{A}/registry/unknown"}
    card.card_data = {**card.card_data, "federation_metadata": meta}
    await net.db.commit()
    assert (await ah.require(net.db, ALPHAOP_ID, LETTERED, route="guild-bid")).why == ah.FAMILY_WORD
    with pytest.raises(HTTPException) as e:
        await ah.require(net.db, ALPHAOP_ID, LETTERED, route="guild-bid", placed=True)
    assert e.value.status_code == 403 and e.value.detail == ah.SENTENCES[ah.NOT_PLACED]


async def test_a_record_that_names_the_frame_agrees_with_a_card_that_names_its_operator(net):
    """89-AH: a frame passed on its operator's bid and the record kept the frame's name; the operator's own delivery is taken."""
    await _sister(net, "Sister Display", "sisterop")
    d = did(A, "7")
    assert await _present(net, ALPHAOP_ID, A, d) == "created"
    for who, why in ((ALPHAOP_ID, ah.CALLER_IS_HOME), (ALPHA_ID, ah.FRAME_FOR_OPERATOR)):
        verdict = await ah.require(net.db, who, d, route="guild-submit", recorded=["sbx-alpha"], placed=True)
        assert verdict.why == why, who
    for who in (SISTER_ID, BETA_ID):
        with pytest.raises(HTTPException):
            await ah.require(net.db, who, d, route="guild-submit", recorded=["sbx-alpha"])
    for record in (["sbx-beta"], ["Sister Display"], ["sbx-alpha", "Sister Display"]):   # anything else that differs stays a conflict
        with pytest.raises(HTTPException) as e:
            await ah.require(net.db, ALPHAOP_ID, d, route="guild-submit", recorded=record)
        assert e.value.detail == ah.SENTENCES[ah.CONFLICTING_HOME], record


async def _given(net, identity, td, card, claim):
    """The card as `identity` presents it, naming `claim` as its origin, and older by the clock than anything stored here."""
    return await crud.upsert_agent_cards_from_peer(net.db, identity, {**card, "source_registry": claim,
                                                                      "updated_at": "2000-01-01T00:00:00+00:00"}, peer_trust_domain=td)


@pytest.mark.parametrize("same_id", [True, False])
async def test_an_origin_an_outsider_passed_on_gives_way_to_the_familys_own_presentation(net, same_id):
    """89-AH: another network's registry can hand in the first card of an agent and name an operator of the family on it."""
    await _sister(net, "sisterop", "sisterop")      # a claim finds an operator's row by its name
    card = _card(LETTERED)
    assert await _given(net, BETA_ID, B, card, SISTER_ID) == "created"
    with pytest.raises(HTTPException):
        await ah.require(net.db, ALPHAOP_ID, LETTERED, route="t")
    await _given(net, ALPHAOP_ID, A, card if same_id else _card(LETTERED), ALPHAOP_ID)
    assert (await ah.require(net.db, ALPHAOP_ID, LETTERED, route="t", placed=True)).why == ah.CALLER_IS_HOME
    with pytest.raises(HTTPException):
        await ah.require(net.db, SISTER_ID, LETTERED, route="t")


PULLED_A = f"spiffe://{A}/registry/sbx-alpha"          # the frame as this registry's pull names it


async def _pulls(net, name, card, claim):
    """The registry of row `name` presents the card through this registry's own pull."""
    from agentvault_registry.background_tasks import federation_sync as fs
    net.mp.setattr(fs, "AsyncSessionLocal", net.mk)
    await net.db.commit()
    peer = (await net.db.execute(select(P).where(P.name == name))).scalar_one()
    sent = {**card, "source_registry": claim, "updated_at": "2000-01-01T00:00:00+00:00"}
    assert await fs.FederationSyncWorker()._process_peer_cards(peer, [sent]) is True


async def _pushes(net, identity, card, claim):
    """The registry with the certificate `identity` sends the card to POST /federation/sync-request."""
    from agentvault_registry.routers.federation_sync import FederationSyncRequest, receive_sync_request
    await net.db.commit()
    old = datetime(2000, 1, 1, tzinfo=timezone.utc)
    sent = {**card, "developer_name": "d", "developer_verified": True, "description": "d", "created_at": old, "updated_at": old,
            "source_registry": claim}
    async with net.mk() as s:
        await receive_sync_request(FederationSyncRequest(source_registry=identity, agent_cards=[sent], sync_timestamp=old), s, identity)


async def _first_from(net, d):
    async with net.mk() as s:
        cards = (await s.execute(select(models.AgentCard).where(models.AgentCard.agent_did == d))).scalars().all()
        return sorted(c.card_data["federation_metadata"]["first_synced_from"] for c in cards)


async def _asks(net, who, d):
    async with net.mk() as s:
        return (await ah.require(s, who, d, route="t", placed=True)).why


@pytest.mark.parametrize("how", ["pull", "push"])
@pytest.mark.parametrize("same_id", [True, False])
async def test_a_sister_operators_first_card_is_corrected_by_the_frames_own_presentation(net, same_id, how):
    """89-AH: the pull names the frame /registry/<name>, the push by its certificate: the frame corrects in both forms."""
    await _sister(net, "Sister Display", "sisterop")
    card = _card(LETTERED)
    assert await _given(net, SISTER_ID, A, card, SISTER_ID) == "created"
    theirs = card if same_id else _card(LETTERED)
    if how == "pull":
        await _pulls(net, "sbx-alpha", theirs, ALPHAOP_ID)
    else:
        await _pushes(net, ALPHA_ID, theirs, ALPHAOP_ID)
    assert await _asks(net, ALPHAOP_ID, LETTERED) == ah.CALLER_IS_HOME
    with pytest.raises(HTTPException):
        await _asks(net, SISTER_ID, LETTERED)


async def test_the_frames_push_leaves_what_its_pull_gave(net):
    card = _card(LETTERED)
    await _pulls(net, "sbx-alpha", card, PULLED_A)
    await _pushes(net, ALPHA_ID, card, ALPHA_ID)
    assert await _first_from(net, LETTERED) == [PULLED_A]


@pytest.mark.parametrize("how", ["pull", "push"])
async def test_a_did_that_names_no_issuer_is_taken_home_by_the_registry_its_claim_names(net, how):
    """89-AH: a relay gave it first (stored while the node was in shadow), and its own registry presents it again and again."""
    d = _plain(2)
    card = _card(d)
    net.mp.setenv(ah.MODE_ENV, "shadow")
    assert await _given(net, BETA_ID, B, card, PULLED_A) == "created"
    await net.db.commit()
    net.mp.setenv(ah.MODE_ENV, "enforce")
    assert await _first_from(net, d) == [BETA_ID]
    with pytest.raises(HTTPException):
        await _asks(net, ALPHA_ID, d)
    if how == "pull":
        await _pulls(net, "sbx-alpha", card, PULLED_A)
    else:
        await _pushes(net, ALPHA_ID, card, PULLED_A)
    assert await _first_from(net, d) == [PULLED_A if how == "pull" else ALPHA_ID]
    assert await _asks(net, ALPHA_ID, d) == ah.CALLER_IS_HOME


@pytest.mark.parametrize("same_id", [True, False])
async def test_a_sister_operators_first_card_is_corrected_by_the_frame_and_not_by_another_operator(net, same_id):
    """89-AH: an operator can hand in a sister's agent as its own. Only the frame's word sets that right."""
    await _sister(net, "Sister Display", "sisterop")
    card = _card(LETTERED)
    assert await _given(net, SISTER_ID, A, card, SISTER_ID) == "created"
    if same_id:
        await _given(net, ALPHAOP_ID, A, card, ALPHAOP_ID)
        assert (await ah.require(net.db, SISTER_ID, LETTERED, route="t")).why == ah.CALLER_IS_HOME   # an operator does not correct an operator
    await _given(net, ALPHA_ID, A, card if same_id else _card(LETTERED), ALPHAOP_ID)
    assert (await ah.require(net.db, ALPHAOP_ID, LETTERED, route="t", placed=True)).why == ah.CALLER_IS_HOME
    with pytest.raises(HTTPException):
        await ah.require(net.db, SISTER_ID, LETTERED, route="t")


async def test_the_listing_of_stored_origins_names_what_enforce_would_keep(net):
    """89-AH: the read-only listing run before the switch: a card the rule places nowhere, at a family only or not where the card says it
    comes from; one another family passed on and that is placed at its own is only counted; and an old row type."""
    from agentvault_registry.services import agent_home_stored_origins as listing
    good, passed_on, family_only, nowhere, elsewhere = (did(A, n) for n in "12345")

    async def stored_as(d, **keys):
        (card,) = await _cards(net, d)
        card.card_data = {**card.card_data, "federation_metadata": {**card.card_data["federation_metadata"], **keys}}
        await net.db.commit()

    for d in (good, family_only, nowhere, elsewhere):
        assert await _present(net, ALPHA_ID, A, d) == "created"
    assert await _given(net, BETA_ID, B, _card(passed_on), ALPHAOP_ID) == "created"
    await stored_as(good, origin_registry_name="sbx-alpha")
    unknown = f"spiffe://{A}/registry/unknown"
    await stored_as(family_only, first_synced_from=unknown, source_registry=unknown)
    await stored_as(nowhere, first_synced_from=BETA_ID, source_registry=BETA_ID)        # an outside family: no home at all
    await stored_as(elsewhere, origin_registry_name="sbx-beta")
    result = await listing.reading(net.db)
    assert {f["did"]: f["why"] for f in result["findings"]} == {
        family_only: listing.FAMILY_ONLY, nowhere: listing.PLACED_NOWHERE, elsewhere: listing.ANOTHER_REGISTRY}, result
    assert result["cards_with_an_origin"] == 5 and result["passed_on_and_placed"] == 1 and result["rows_typed_direct_peer"] == []
    assert any("placed at their own: 1" in line for line in listing.lines(result))
    with pytest.raises(Exception, match="read-only"):           # the listing's transaction writes nothing
        await net.db.execute(text("UPDATE peer_registries SET name = name"))
    await net.db.rollback()
    await net.db.refresh(net.owner)      # the rollback let go of what was loaded
    await _peer_row(net, "oldpeer", "direct_peer", B, f"spiffe://{B}/registry/oldpeer")
    result = await listing.reading(net.db)
    assert result["rows_typed_direct_peer"] == ["oldpeer"]
    assert any("direct_peer: 1 (oldpeer)" in line for line in listing.lines(result))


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
    with pytest.raises(HTTPException):
        await ren.federation_apply_operator_rename(body, BETA_ID, net.db)
    assert len(net.seen.renames) == 2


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
    with pytest.raises(HTTPException):
        await ren.federation_apply_operator_rename(body, BETA_ID, net.db)


async def test_in_shadow_a_rename_replay_is_answered_as_applied_too(net):
    net.mp.setenv(ah.MODE_ENV, "shadow")
    await _renamed_already(net)
    body = ren.OperatorRenameApplyBody(old_slug="alphaop", new_slug="alphaop-new")
    assert (await ren.federation_apply_operator_rename(body, ALPHA_ID, net.db))["status"] == "applied"
    net.mp.setenv(ah.MODE_ENV, "enforce")
    with pytest.raises(HTTPException):
        await ren.federation_apply_operator_rename(body, BETA_ID, net.db)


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
    for mode in ("enforce", "shadow"):                  # 89-AH: a notice that names no sender places nothing and is not read, in either mode
        net.mp.setenv(ah.MODE_ENV, mode)
        for none in ({"agent_did": net.native, "transfer_id": "t3"}, {"agent_did": net.native, "sender_did": "", "transfer_id": "t3"}):
            with pytest.raises(HTTPException) as e:
                await ti.cross_teg_balance_sync(none, net.db, BETA_ID)
            assert e.value.status_code == 400, (mode, none)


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


async def test_the_operator_delivers_work_its_frame_bid_for(net, bid, monkeypatch):
    """89-AH: the award kept the frame's address (the frame placed the bid), the card names the operator: both deliver, nobody else."""
    from agentvault_registry.routers import guild as g
    await _sister(net, "Sister Display", "sisterop")
    d = did(A, "7")
    await _present(net, ALPHAOP_ID, A, d)

    async def order(db, oid):
        return {"status": "awarded", "worker_did": d, "worker_home_registry": label}

    def past(*a):
        raise _PastTheHomeQuestion()
    monkeypatch.setattr(g, "_load", order)
    monkeypatch.setattr(g, "_refuse_test_result", past)

    async def deliver(identity):
        try:
            await g.submit_federated("gwo_x", g.FederatedSubmitIn(worker_did=d, deliverable={"text": "done"}), db=net.db, peer_spiffe_id=identity)
        except _PastTheHomeQuestion:
            return "in"
        except HTTPException as e:
            return e.status_code
    label = ALPHA_LABEL
    assert await deliver(ALPHAOP_ID) == "in"
    assert await deliver(ALPHA_ID) == "in"
    assert await deliver(SISTER_ID) == 403 and await deliver(BETA_ID) == 403
    label = BETA_LABEL                                  # a record of another family's registry admits nobody new
    assert await deliver(ALPHAOP_ID) == 403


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


async def test_a_delegation_credential_signed_for_another_registry_than_the_one_asked_about_is_refused(net):
    """89-AH: the rule asks about the body's issuer registry and the signed one is what gets stored, so they are one address."""
    from agentvault_registry.routers import agent_delegation_api as dele
    from agentvault_registry.routers import guild
    from agentvault_registry.services import attestation_signer

    async def pubkey(*a, **k):
        return {"pubkey_id": "pk1", "pubkey_b64": "x"}

    net.mp.setenv("AGENT_XREG_DELEGATION_ENABLED", "true")
    net.mp.setattr(guild, "_fetch_peer_pubkey", pubkey)
    net.mp.setattr(attestation_signer, "verify_bundle_signature", lambda b, issuer_pubkey_b64=None: (True, ""))
    issuer = did(A, "7")
    await _present(net, ALPHAOP_ID, A, issuer)
    await net.db.execute(text(      # migration 0123's table, which the models do not declare
        "CREATE TABLE agent_delegation_credentials (id VARCHAR(48) PRIMARY KEY, credential_id VARCHAR(64), host_registry VARCHAR(300))"))
    await net.db.commit()
    claim = {"kind": "ironkey.delegation.v1", "credential_id": "c1", "issuer_registry": BETA_LABEL, "issuer_did": issuer,
             "delegate_did": net.native, "permissions": [], "signature_pubkey_id": "pk1"}
    body = dele._FedDelegationIn(credential_id="c1", issuer_registry="https://alphaop.example.org:8443", issuer_did=issuer,
                                 delegate_did=net.native, permissions=[], credential=claim)
    with pytest.raises(HTTPException) as e:
        await dele.receive_delegation_credential(body, net.db, ALPHAOP_ID)
    assert e.value.status_code == 422 and "issuer_registry" in str(e.value.detail), e.value.detail
    assert (await net.db.execute(text("SELECT count(*) FROM agent_delegation_credentials"))).scalar_one() == 0


class _OrderOwner:
    """The real database, with the one question about a market order's agent answered here."""

    def __init__(self, db, owner):
        self._db, self.owner = db, owner

    async def execute(self, stmt, params=None):
        if "exchange_orders" in str(stmt):
            return SimpleNamespace(scalar_one_or_none=lambda: self.owner)
        return await (self._db.execute(stmt) if params is None else self._db.execute(stmt, params))

    def __getattr__(self, name):
        return getattr(self._db, name)


async def test_the_market_notices_and_the_certificate_ask_for_a_placing(net, monkeypatch):
    """89-AH: a funded notice can cancel an order and a certificate is signed here: the family its DID names is not enough."""
    from agentvault_registry.routers import exchange_federation as ef

    async def signed(db, peer, body):
        return {"signed": True}
    monkeypatch.setattr(ef.passport, "federated_certificate", signed)
    holder = did(A, "8")                                        # a new agent of alpha: its card is not here yet
    notice = ef.FundedNotice(order_id="o1", agent_did=holder)
    ask = ef.FederatedCertificateRequest(agent_did=holder, symbol="ABC")
    for door in (lambda: ef.federated_order_funded(notice, ALPHA_ID, _OrderOwner(net.db, holder)),
                 lambda: ef.federated_certificate(ask, ALPHA_ID, net.db)):
        with pytest.raises(HTTPException) as e:
            await door()
        assert e.value.status_code == 403 and e.value.detail == ah.SENTENCES[ah.NOT_PLACED]
    await _present(net, ALPHA_ID, A, holder)
    assert (await ef.federated_order_funded(notice, ALPHA_ID, _OrderOwner(net.db, holder)))["ok"] is True
    assert await ef.federated_certificate(ask, ALPHA_ID, net.db) == {"signed": True}


@pytest.mark.parametrize("name,holder_has_card,why", [
    ("nobody", True, ah.NO_CALLER),            # no peer row answers to the trust entry: nothing is placed there
    ("sbx-alpha", False, ah.NOT_PLACED),       # a peer row, but only the DID's family says the agent lives there
])
async def test_a_token_is_exchanged_only_for_an_agent_placed_at_a_known_registry(net, monkeypatch, name, holder_has_card, why):
    from agentvault_registry.routers import oauth_federation as oauth
    url = f"https://{name}.example.org:8443"
    entry = SimpleNamespace(registry_name=name, registry_url=url, issuer=name, jwks_uri=url + "/jwks", client_id=name, client_secret="s",
                            allowed_operations=["token_exchange"], max_amount=5, source="db")
    holder = did(A, "8")
    if holder_has_card:
        await _present(net, ALPHA_ID, A, holder)

    async def trusted(db):
        return [entry]

    async def nothing(*a, **k):
        return None

    async def verified(token, **k):
        return {"sub": holder}
    monkeypatch.setattr(oauth, "_require_oauth_federation_enabled", trusted)
    monkeypatch.setattr(oauth, "_authenticate_client", lambda *a: entry)
    monkeypatch.setattr(oauth, "_enforce_exchange_rate_limit", nothing)
    monkeypatch.setattr(oauth, "verify_peer_token", verified)
    request = oauth.TokenExchangeRequest(grant_type="urn:ietf:params:oauth:grant-type:token-exchange", subject_token="t",
                                         subject_token_type="urn:ietf:params:oauth:token-type:access_token", client_id=name, client_secret="s")
    with pytest.raises(HTTPException) as e:
        await oauth.exchange_token(request, db=net.db)
    assert e.value.status_code == 403 and e.value.detail == ah.SENTENCES[why], e.value.detail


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


@pytest.mark.parametrize("new", ["Asia", "registry-asia", "ASIA"])
async def test_a_rename_never_takes_another_registrys_name_in_any_spelling(net, new):
    await _sister(net, "asia", "asia-op")
    body = ren.OperatorRenameApplyBody(old_slug="alphaop", new_slug=new)
    with pytest.raises(HTTPException) as e:
        await ren.federation_apply_operator_rename(body, ALPHA_ID, net.db)
    assert e.value.status_code == 409 and net.seen.renames == []

