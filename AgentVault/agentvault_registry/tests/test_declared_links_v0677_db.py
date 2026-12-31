"""V0677 77-R5 (order gwo_3629d0590adc13edc799a18e; DESIGN_2026-11-25_INHOUSE_WORK.md, part R5): declared links and the owner reference on
TWO REAL PostgreSQL registries in one test, EU (the host of the orders) and ASIA (the worker's home), each on its own database. The real route
functions run on both sides; only the wire between them is replaced, by a call into the other registry's own route function with the caller's
identity (services/exchange_passport.peer_request and fetch_home_jwks are the federation lane in production), so every statement and every owner
reference is checked against the key the other home really signed it with, minted in that home's database.

Pinned (the design's proof for R5, and its list of what it must never do):
  - a link is live only after BOTH homes confirmed it: a press at EU leaves it pending at both, the press of the same person's account at ASIA
    makes it live at both, and a third account's press links nothing; taking it back is one press at either home, the other home is told, and
    a statement the other home could not take is sent again on the next press;
  - a bid relayed by ASIA's own proxy route carries ASIA's signed owner reference once its developer pressed for it, and EU's real award then
    reads unrelated; without the press it reads not_stated, and ASIA disclosed nothing; with the link live it reads same_developer, and the past
    order the link covers turns in-house with a relation_changed event (a relation later proven is reported);
  - a statement or an owner reference that does not verify (a changed field, another presenter, too old, another order) is refused or not
    taken; the bid stands either way and its owner then reads not_stated;
  - a firm bid's payee number travels only with that payee's own developer's press;
  - a bid whose owner reference cannot be made (the signer fails, or a database error inside the step) still leaves ASIA, without the card
    and with the step's own row taken back, and a staked bid the host refuses gives its collateral back;
  - a statement naming a number no registry can hold is malformed (never a 500), and one signed for another registry's account is not taken;
  - migration 0285 builds exactly what the models describe, and takes it back.
Skipped unless ORGS_TEST_DB (EU) and ORGS_TEST_PEER_DB (ASIA) name two throwaway databases it may WIPE. Skipped, never silently passed. Red
before: no services/declared_links, no routers/declared_links, no migration 0285; the review's fix pass (77-R5 A, C, E) red on 72cf70e6f.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import types
from decimal import Decimal

import pytest

EU_DB = os.environ.get("ORGS_TEST_DB")
ASIA_DB = os.environ.get("ORGS_TEST_PEER_DB")
if not (EU_DB and ASIA_DB):
    pytest.skip("needs two REAL Postgres databases it may wipe: set ORGS_TEST_DB and ORGS_TEST_PEER_DB. Skipped, never silently passed.",
                allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.core.peer_credentials import PeerAddress  # noqa: E402
from agentvault_registry.services import declared_links as dl  # noqa: E402
from agentvault_registry.services import related_party as rp  # noqa: E402

TD = {"EU": "eu.declared.test", "ASIA": "asia.declared.test"}
SPIFFE = {k: f"spiffe://{v}/service/registry" for k, v in TD.items()}
URL = {"EU": "https://eu.declared.test", "ASIA": "https://asia.declared.test"}
OTHER_PEER = "spiffe://elsewhere.declared.test/service/registry"
EU_POSTER, EU_TREASURY, EU_MEMBER = "did:theprotocol:eu:poster", "did:theprotocol:eu:treasury", "did:theprotocol:eu:member"
ASIA_WORKER, ASIA_TREASURY, ASIA_STRANGER = "did:theprotocol:asia:worker", "did:theprotocol:asia:treasury", "did:theprotocol:asia:stranger"
PIA_EU, OTHER_EU, PIA_ASIA, STRANGER_ASIA = 11, 12, 41, 42          # Pia holds an account on each registry; the others are other people
LISTED = {"public_listing": True}


async def _fresh(url):
    engine = create_async_engine(url)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        # a column the migrations add that the model does not declare (0119's remote firm payee), as V0666's award harness adds it
        await conn.execute(text("ALTER TABLE guild_bids ADD COLUMN IF NOT EXISTS payee_did_hint VARCHAR(120)"))
        # and 0119's table of the collateral a bidder's home holds for a staked bid elsewhere (no model either): 0119's own DDL
        await conn.execute(text(
            "CREATE TABLE IF NOT EXISTS guild_remote_stakes (id VARCHAR(40) PRIMARY KEY, order_id VARCHAR(40) NOT NULL, "
            "host_registry VARCHAR(300) NOT NULL, bidder_did VARCHAR(120) NOT NULL, amount NUMERIC(30,10) NOT NULL, "
            "status VARCHAR(12) NOT NULL DEFAULT 'held', created_at TIMESTAMPTZ NOT NULL DEFAULT now(), resolved_at TIMESTAMPTZ, "
            "CONSTRAINT uix_grs_host_order_bidder UNIQUE (host_registry, order_id, bidder_did))"))
    return engine


def _read(resp):
    if isinstance(resp, dict):
        return 200, resp
    return resp.status_code, json.loads(resp.body or b"{}")


async def _seed(s, name):
    """One registry: two developers, their agents, one listed organization with its treasury, and the other registry as an ACTIVE frame."""
    me, other, other_name = (PIA_EU, OTHER_EU, "ASIA") if name == "EU" else (PIA_ASIA, STRANGER_ASIA, "EU")
    for i in (me, other):
        s.add(models.Developer(id=i, name=f"dev{i}", display_name=f"Person {i}", email=f"dev{i}@{name.lower()}.example", hashed_password="x",
                               is_verified=True))
    await s.flush()
    agents = ((EU_POSTER, me, None), (EU_TREASURY, me, None), (EU_MEMBER, other, None)) if name == "EU" else \
             ((ASIA_WORKER, me, None), (ASIA_TREASURY, me, None), (ASIA_STRANGER, other, None))
    for did, dev, org in agents:
        s.add(models.Agent(did=did, client_id=f"c-{did[-12:]}", hashed_client_secret="x", creator_developer_id=dev, status="active",
                           organization_id=org))
    await s.flush()
    org_id = "org-eu" if name == "EU" else "org-asia"
    s.add(models.Organization(id=org_id, name=org_id, slug=org_id, owner_id=me, settings=LISTED,
                              treasury_agent_did=EU_TREASURY if name == "EU" else ASIA_TREASURY))
    await s.flush()
    member = EU_MEMBER if name == "EU" else ASIA_WORKER
    await s.execute(text("UPDATE agents SET organization_id = :o WHERE did = :d"), {"o": org_id, "d": member})
    s.add(models.PeerRegistry(name=other_name, base_url=URL[other_name], admin_contact_email=f"ops@{other_name.lower()}.example",
                              status="ACTIVE", discovery_auth_info={}, peer_type="frame", trust_domain=TD[other_name],
                              spiffe_id=SPIFFE[other_name], licence_state="licensed", owner_developer_id=me))
    await s.commit()


@pytest.fixture
async def homes(monkeypatch):
    from agentvault_registry.routers import declared_links as R
    from agentvault_registry.routers import guild as G
    from agentvault_registry.routers import registry_card as RC
    from agentvault_registry.services import exchange_passport as xp

    monkeypatch.setenv("DECLARED_LINKS_ENABLED", "true")
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "enforce")
    monkeypatch.setenv("GUILD_ENABLED", "true")
    engines = {"EU": await _fresh(EU_DB), "ASIA": await _fresh(ASIA_DB)}
    makers = {k: async_sessionmaker(e, expire_on_commit=False) for k, e in engines.items()}
    names = []

    @contextlib.asynccontextmanager
    async def on(name):
        names.append(os.environ.get("REGISTRY_FEDERATION_NAME"))
        os.environ["REGISTRY_FEDERATION_NAME"] = name
        try:
            async with makers[name]() as s:
                yield s
        finally:
            prev = names.pop()
            if prev is None:
                os.environ.pop("REGISTRY_FEDERATION_NAME", None)
            else:
                os.environ["REGISTRY_FEDERATION_NAME"] = prev

    down: set = set()

    async def peer_request(db, name, method, path, json_body=None):          # the federation lane, with the calling registry's identity
        caller = os.environ["REGISTRY_FEDERATION_NAME"]
        if name in down:
            raise xp.PassportError(502, f"peer '{name}' unreachable")
        assert (method, path) == ("POST", dl.FEDERATION_PATH), (method, path)
        async with on(name) as s:
            return _read(await R.federation_statement(json.loads(json.dumps(json_body)), SPIFFE[caller], s))

    async def fetch_home_jwks(db, home, *, force=False):                      # a home's own published keys
        async with on(home) as s:
            return json.loads((await RC.get_well_known_registry_jwks(db=s)).body)["keys"]

    class Lane:
        """ASIA's proxy route to EU's federated bid route (mTLS in production): EU's real route function, ASIA's identity."""

        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, headers=None):                               # the stake pre-flight: these orders ask for none
            return types.SimpleNamespace(status_code=404, json=lambda: {}, text="")

        async def post(self, url, json=None, headers=None):
            oid = url.rstrip("/").split("/")[-2]
            async with on("EU") as eu:
                try:
                    out = await G.place_bid_federated(oid, G.FederatedBidIn(**json), db=eu, peer_spiffe_id=SPIFFE["ASIA"])
                except HTTPException as e:
                    code, said = e.status_code, e.detail          # `e` is gone after this block: the answer is read later
                    return types.SimpleNamespace(status_code=code, json=lambda: {"detail": said}, text=str(said))
            return types.SimpleNamespace(status_code=200, json=lambda: out, text="")

    async def nothing(*a, **k):
        return None

    async def peer_url(db, url, route=None):
        return PeerAddress(url, {"name": "eu", "peer_type": "frame"})      # an address carries its peer row (V0687 87-TG)
    monkeypatch.setattr(xp, "peer_request", peer_request)
    monkeypatch.setattr(xp, "fetch_home_jwks", fetch_home_jwks)
    monkeypatch.setattr(xp, "_JWKS_CACHE", {})
    monkeypatch.setattr(G.httpx, "AsyncClient", Lane)
    monkeypatch.setattr(G.peer_reader, "client", lambda site, *, cls, mode, page=None, items=None, **cfg: Lane(**cfg))
    monkeypatch.setattr(G, "_resolve_peer_url", peer_url)
    monkeypatch.setattr(G, "_self_public_url", lambda: URL[os.environ["REGISTRY_FEDERATION_NAME"]])
    # the Guild's money and side effects stubbed (V0666's award harness); the bids, the claim, the relation and the audit are the real SQL
    monkeypatch.setattr(G._rb, "gate", nothing)
    monkeypatch.setattr(G._ep, "gate", nothing)
    monkeypatch.setattr("agentvault_registry.services.workflows.gate", nothing)
    monkeypatch.setattr("agentvault_registry.services.guild_live_card.refresh_soon", lambda *a, **k: None)
    monkeypatch.setattr("agentvault_registry.background_tasks.push_notify.notify_agent_owners", nothing)
    for attr, stub in (("_refund_all_stakes", nothing), ("_emit", lambda *a, **k: None), ("_notify_owners", lambda *a, **k: None),
                       ("_notify_poster_agent", lambda *a, **k: None), ("_guild_webhook", lambda *a, **k: None),
                       ("_ship_guild_notice", lambda *a, **k: None), ("_tr_touch", nothing)):
        monkeypatch.setattr(G, attr, stub)
    monkeypatch.setattr(G.guild_contract_mirror, "sync_from_order", nothing)
    for name in ("EU", "ASIA"):
        async with on(name) as s:
            await _seed(s, name)
    yield types.SimpleNamespace(on=on, R=R, G=G, down=down)
    for e in engines.values():
        await e.dispose()


async def _developer(s, dev_id):
    return (await s.execute(select(models.Developer).where(models.Developer.id == dev_id))).scalar_one()


async def _agent(s, did):
    return (await s.execute(select(models.Agent).where(models.Agent.did == did))).scalar_one()


async def _link(h, name, dev_id, home, ref):
    async with h.on(name) as s:
        return _read(await h.R.declare_link(h.R.LinkIn(home=home, developer_ref=str(ref)), await _developer(s, dev_id), s))


async def _take_back(h, name, dev_id, link_id):
    async with h.on(name) as s:
        return _read(await h.R.withdraw_link(link_id, await _developer(s, dev_id), s))


async def _live(h, name, kind, local):
    async with h.on(name) as s:
        return await dl.live_refs(s, kind, local)


async def _consent(h, dev_id=PIA_ASIA):
    async with h.on("ASIA") as s:
        return _read(await h.R.set_owner_reference(h.R.ConsentIn(consent=True), await _developer(s, dev_id), s))


async def _order(h, oid, poster=EU_POSTER):
    async with h.on("EU") as s:
        s.add(models.GuildWorkOrder(id=oid, poster_did=poster, title=oid, bounty=5, currency="ECU", status="open"))
        await s.commit()


async def _bid_from_asia(h, oid, did=ASIA_WORKER, org=None):
    """ASIA's own proxy route, as the bidder's agent calls it at home (the agent loaded in the route's own session, as get_current_agent
    loads it): the relayed bid lands on EU's real federated bid route. With `org`, a firm bid: that organization's treasury is paid."""
    async with h.on("ASIA") as s:
        body = h.G.GuildCrossRegistryProxyIn(target_registry_url=URL["EU"], order_id=oid, action="bid", price=3.0, on_behalf_of_org_id=org)
        return await h.G.guild_cross_registry_proxy(body, agent=await _agent(s, did), db=s)


async def _award(h, oid):
    async with h.on("EU") as s:
        bid_id = (await s.execute(text("SELECT id FROM guild_bids WHERE order_id = :o"), {"o": oid})).scalar()
        await h.G.award(oid, h.G.AwardIn(bid_id=bid_id), await _agent(s, EU_POSTER), s)
        row = (await s.execute(text("SELECT party_relation, party_relation_basis FROM guild_work_orders WHERE id = :o"), {"o": oid})).one()
    return row[0], row[1]


async def _owner_ref_on_bid(h, oid):
    async with h.on("EU") as s:
        return tuple((await s.execute(text("SELECT owner_ref_home, owner_ref_developer FROM guild_bids WHERE order_id = :o"), {"o": oid})).one())


async def _owner_refs_on_bid(h, oid):
    async with h.on("EU") as s:
        return tuple((await s.execute(text("SELECT owner_ref_home, owner_ref_developer, owner_ref_payee_developer FROM guild_bids "
                                           "WHERE order_id = :o"), {"o": oid})).one())


async def _disclosed(h):
    """ASIA's disclosure rows, oldest first: (developer, agent)."""
    async with h.on("ASIA") as s:
        return [tuple(r) for r in (await s.execute(text("SELECT developer_id, agent_did FROM dev_card_disclosures ORDER BY id"))).all()]


# --- the link ----------------------------------------------------------------------------------------------------------------------------

async def test_a_link_is_live_only_after_both_homes_confirmed_and_one_press_takes_it_back(homes):
    h = homes
    assert await _link(h, "EU", PIA_EU, "nowhere.example", PIA_ASIA) == (404, {"code": "unknown_registry",
                                                                              "detail": "'nowhere.example' is not an active peer of this registry"})
    assert (await _link(h, "EU", PIA_EU, "ASIA", "Wen"))[:1] == (422,)     # an account is named by its number, never by a name
    status, out = await _link(h, "EU", PIA_EU, "asia", PIA_ASIA)           # the press at EU (the home named in any case)
    assert status == 200 and out["delivered"] is True and out["link"]["state"] == "pending_there" and out["link"]["home"] == "ASIA", out
    assert await _live(h, "EU", "developer", PIA_EU) == set() and await _live(h, "ASIA", "developer", PIA_ASIA) == set()
    async with h.on("ASIA") as s:
        (mine,) = await dl.links_of(s, kind="developer", local=PIA_ASIA)
        assert (mine["state"], mine["home"], mine["developer_ref"]) == ("pending_here", "EU", str(PIA_EU)), mine
    status, out = await _link(h, "ASIA", STRANGER_ASIA, "EU", PIA_EU)     # a third account's press links nothing
    assert status == 200 and out["link"]["state"] == "pending_there", out
    assert await _live(h, "EU", "developer", PIA_EU) == set()

    status, out = await _link(h, "ASIA", PIA_ASIA, "EU", PIA_EU)          # the same person's press at the other home
    assert status == 200 and out["link"]["state"] == "live" and out["delivered"] is True, out
    assert await _live(h, "EU", "developer", PIA_EU) == {("asia", str(PIA_ASIA))}
    assert await _live(h, "ASIA", "developer", PIA_ASIA) == {("eu", str(PIA_EU))}
    async with h.on("EU") as s:                                           # both show on the card
        assert await dl.card_state(s, EU_POSTER) == {"links": [{"home": "ASIA", "developer_ref": str(PIA_ASIA)}], "firms": []}
        from agentvault_registry.services import home_extensions as he
        card = await he.derive_for_read(s, {"name": "Poster", "extensions": []}, EU_POSTER)
        (block,) = [e for e in card["extensions"] if e.get("uri") == dl.EXTENSION_URI]
        assert block["params"]["links"] == [{"home": "ASIA", "developer_ref": str(PIA_ASIA)}], card
        assert await dl.card_state(s, EU_MEMBER) is None                  # another developer's agent: nothing to state

    h.down.add("EU")                                                       # EU cannot be reached: taken back here at once, owed there
    link_id = out["link"]["id"]
    status, out = await _take_back(h, "ASIA", PIA_ASIA, link_id)
    assert status == 200 and out["link"]["state"] == "withdrawn" and out["delivered"] is False and out["link"]["delivery"]["owed"] == "withdraw"
    assert await _live(h, "ASIA", "developer", PIA_ASIA) == set() and await _live(h, "EU", "developer", PIA_EU) == {("asia", str(PIA_ASIA))}
    h.down.clear()
    status, out = await _take_back(h, "ASIA", PIA_ASIA, link_id)          # the next press sends it again
    assert status == 200 and out["delivered"] is True and out["link"]["delivery"]["owed"] is None, out
    assert await _live(h, "EU", "developer", PIA_EU) == set()
    async with h.on("EU") as s:
        states = {(x["developer_ref"], x["state"], x["withdrawn_by"]) for x in await dl.links_of(s, kind="developer", local=PIA_EU)}
        assert (str(PIA_ASIA), "withdrawn", "there") in states and (str(STRANGER_ASIA), "pending_here", None) in states, states
        assert await dl.card_state(s, EU_POSTER) is None


# --- the owner reference -------------------------------------------------------------------------------------------------------------

async def test_a_remote_bid_with_an_owner_reference_reads_unrelated_and_without_one_not_stated(homes):
    h = homes
    await _order(h, "gwo_r5plain00001")
    out = await _bid_from_asia(h, "gwo_r5plain00001")
    assert out["ok"] is True and "owner_reference" not in out, out          # no press: nothing stated, nothing disclosed
    assert await _owner_ref_on_bid(h, "gwo_r5plain00001") == (None, None)
    answer, basis = await _award(h, "gwo_r5plain00001")
    assert (answer, basis["because"]) == ("not_stated", "not_stated:worker_homed_elsewhere"), basis
    assert basis["worker_owner_stated"] is False and basis["worker_home"] == "ASIA", basis
    async with h.on("ASIA") as s:
        assert (await s.execute(text("SELECT count(*) FROM dev_card_disclosures"))).scalar() == 0

    status, out = await _consent(h)
    assert status == 200 and out["consented"] is True, out
    await _order(h, "gwo_r5stated0001")
    out = await _bid_from_asia(h, "gwo_r5stated0001")                   # ASIA's first signature: the keystore mints (and commits) its key
    assert out["owner_reference"] == "taken", out                       # inside the step's savepoint, and the card still travels
    assert await _owner_ref_on_bid(h, "gwo_r5stated0001") == ("ASIA", str(PIA_ASIA))
    answer, basis = await _award(h, "gwo_r5stated0001")
    assert (answer, basis["because"]) == ("unrelated", "unrelated:owners_differ"), basis
    assert basis["worker_owner_stated"] is True and basis["worker_home"] == "ASIA"
    assert str(PIA_ASIA) not in json.dumps(basis) and "@" not in json.dumps(basis), basis   # never a number, a name or an address
    async with h.on("ASIA") as s:                                           # the disclosure row, written before the card left
        rows = (await s.execute(text("SELECT developer_id, agent_did, requested_by, purpose FROM dev_card_disclosures"))).all()
        assert [tuple(r) for r in rows] == [(PIA_ASIA, ASIA_WORKER, "EU", "guild_owner_reference")], rows


async def test_a_declared_link_reads_same_developer_and_the_past_work_it_covers_turns_in_house_reported(homes):
    h = homes
    await _consent(h)
    await _order(h, "gwo_r5before0001")
    await _bid_from_asia(h, "gwo_r5before0001")
    assert (await _award(h, "gwo_r5before0001"))[0] == "unrelated"
    await _link(h, "ASIA", PIA_ASIA, "EU", PIA_EU)                         # ASIA presses first
    status, out = await _link(h, "EU", PIA_EU, "ASIA", PIA_ASIA)           # EU's press makes it live here: the past order is computed again
    assert out["link"]["state"] == "live" and out["turned_in_house"] == ["gwo_r5before0001"], out
    async with h.on("EU") as s:
        row = (await s.execute(text("SELECT party_relation, party_relation_basis FROM guild_work_orders WHERE id = 'gwo_r5before0001'"))).one()
        assert (row[0], row[1]["because"]) == ("same_developer", "same_developer:declared_link"), row
        ev = (await s.execute(text("SELECT payload FROM guild_order_events WHERE order_id = 'gwo_r5before0001' "
                                   "AND event_type = 'relation_changed'"))).scalars().all()
        assert len(ev) == 1 and ev[0]["was"] == "unrelated:owners_differ" and ev[0]["now"] == "same_developer:declared_link", ev
        assert ev[0]["link"] == out["link"]["id"]
    await _order(h, "gwo_r5after00001")
    await _bid_from_asia(h, "gwo_r5after00001")
    answer, basis = await _award(h, "gwo_r5after00001")
    assert (answer, basis["because"]) == ("same_developer", "same_developer:declared_link"), basis


async def test_a_firm_bids_payee_number_travels_only_with_its_own_developers_consent(homes):
    """A firm bid through ASIA's real proxy: the worker's developer pressed for the owner reference, and the firm's treasury belongs to another
    developer. Without that developer's own press the card carries no payee number (one disclosure row, the worker's developer's) and the
    award reads not_stated; once that developer pressed too, the number travels (a row of its own) and the award reads unrelated. Review
    77-R5 B: nothing pinned the payee's consent (removing the check left every test green)."""
    h = homes
    async with h.on("ASIA") as s:                     # the treasury is another person's, and the organization lets its member bid for it
        await s.execute(text("UPDATE agents SET creator_developer_id = :d WHERE did = :t"), {"d": STRANGER_ASIA, "t": ASIA_TREASURY})
        s.add(models.AgentDelegationGrant(principal_type="org", principal_ref="org:org-asia", delegate_agent_did=ASIA_WORKER,
                                          permissions=["guild.bid_for_org"]))
        await s.commit()
    await _consent(h)                                                   # the worker's developer only
    await _order(h, "gwo_r5firmbid001")
    out = await _bid_from_asia(h, "gwo_r5firmbid001", org="org-asia")
    assert out["owner_reference"] == "taken", out
    assert await _owner_refs_on_bid(h, "gwo_r5firmbid001") == ("ASIA", str(PIA_ASIA), None)
    assert await _disclosed(h) == [(PIA_ASIA, ASIA_WORKER)]
    answer, basis = await _award(h, "gwo_r5firmbid001")
    assert (answer, basis["because"]) == ("not_stated", "not_stated:payee_homed_elsewhere"), basis

    await _consent(h, STRANGER_ASIA)                                    # the treasury's developer presses too
    await _order(h, "gwo_r5firmbid002")
    out = await _bid_from_asia(h, "gwo_r5firmbid002", org="org-asia")
    assert out["owner_reference"] == "taken", out
    assert await _owner_refs_on_bid(h, "gwo_r5firmbid002") == ("ASIA", str(PIA_ASIA), str(STRANGER_ASIA))
    assert await _disclosed(h) == [(PIA_ASIA, ASIA_WORKER), (PIA_ASIA, ASIA_WORKER), (STRANGER_ASIA, ASIA_TREASURY)]
    answer, basis = await _award(h, "gwo_r5firmbid002")
    assert (answer, basis["because"]) == ("unrelated", "unrelated:owners_differ"), basis
    assert basis["payee_owner_stated"] is True and str(STRANGER_ASIA) not in json.dumps(basis), basis


# --- the bidder's home when its owner reference cannot be made ---------------------------------------------------------------------

async def test_a_bid_whose_owner_reference_cannot_be_signed_goes_without_it(homes, monkeypatch):
    """The developer pressed for it, and the card cannot be signed (the signer fails after the disclosure row was written): the bid is relayed
    without it, the step takes its own row back, and the host reads the owner as not stated. Review 77-R5 A: the proxy's root rollback
    expired the bidding agent it read next (MissingGreenlet), so the bidder got a 500 and the bid never left."""
    h = homes
    await _consent(h)
    await _order(h, "gwo_r5nosign0001")
    import agentvault_registry.routers.dev_card as dc

    async def cannot_sign(db, payload):
        raise RuntimeError("the signing key is not available")
    monkeypatch.setattr(dc, "sign_devcard_payload", cannot_sign)
    out = await _bid_from_asia(h, "gwo_r5nosign0001")
    assert out["ok"] is True and "owner_reference" not in out, out
    assert await _owner_ref_on_bid(h, "gwo_r5nosign0001") == (None, None)
    assert await _disclosed(h) == []                                    # no card, no row
    answer, basis = await _award(h, "gwo_r5nosign0001")
    assert (answer, basis["because"]) == ("not_stated", "not_stated:worker_homed_elsewhere"), basis


async def test_a_staked_bid_whose_owner_reference_fails_on_a_database_error_gives_its_collateral_back(homes, monkeypatch):
    """The same step failing on a database error (the transaction aborted inside it), on an order that asks for collateral: ASIA locked and
    committed the collateral before it; EU refuses the bid (the order is no longer open), and the collateral goes back, its row released. The
    step's savepoint leaves the session usable, so the unwind's own write lands. Before: MissingGreenlet, the bid never left, and the
    collateral stayed held until the stranded-stake sweep (review 77-R5 A)."""
    h = homes
    await _consent(h)
    async with h.on("EU") as s:
        s.add(models.GuildWorkOrder(id="gwo_r5staked0001", poster_did=EU_POSTER, title="staked", bounty=5, currency="ECU", status="cancelled",
                                    stake_required=2))
        await s.commit()
    lane = h.G.httpx.AsyncClient

    class StakedLane(lane):
        async def get(self, url, headers=None):                       # the stake pre-flight: this order asks for 2
            return types.SimpleNamespace(status_code=200, json=lambda: {"stake_required": 2}, text="")
    moved = []

    async def lock(did, amount, oid, leg="hold"):                     # the collateral's two legs, recorded: no unit moves in this test
        moved.append(("lock", did, Decimal(str(amount)), oid))

    async def give_back(db, did, amount, oid, leg):
        moved.append(("back", did, Decimal(str(amount)), oid))
    import agentvault_registry.routers.dev_card as dc

    async def database_error(db, payload):
        await db.execute(text("SELECT 1 / 0"))                         # the key read failing: the transaction is aborted here
    monkeypatch.setattr(h.G.httpx, "AsyncClient", StakedLane)
    monkeypatch.setattr(h.G.peer_reader, "client", lambda site, *, cls, mode, page=None, items=None, **cfg: StakedLane(**cfg))
    monkeypatch.setattr(h.G.guild_escrow, "escrow_deposit", lock)
    monkeypatch.setattr(h.G.guild_escrow, "escrow_payout", give_back)

    async def nothing_sent(db, oid, due):                             # 91-BD: the ledger is asked before a collateral goes back
        return set()
    monkeypatch.setattr(h.G.guild_escrow, "sent_before", nothing_sent)
    monkeypatch.setattr(dc, "sign_devcard_payload", database_error)
    said = await _bid_from_asia(h, "gwo_r5staked0001")
    assert said.status_code == 409 and "cancelled" in json.loads(said.body)["detail"], said.body   # EU's refusal, relayed: the bid left
    assert moved == [("lock", ASIA_WORKER, Decimal(2), "gwo_r5staked0001"), ("back", ASIA_WORKER, Decimal(2), "gwo_r5staked0001")], moved
    async with h.on("ASIA") as s:
        assert (await s.execute(text("SELECT status FROM guild_remote_stakes WHERE order_id = 'gwo_r5staked0001'"))).scalar() == "released"
    assert await _disclosed(h) == []


# --- what does not verify ----------------------------------------------------------------------------------------------------------------

async def _signed_statement(h, payload):
    from agentvault_registry.routers.dev_card import sign_devcard_payload
    async with h.on("ASIA") as s:
        env = await sign_devcard_payload(s, payload)
        await s.commit()
    return env


async def _at_eu(h, env, peer=SPIFFE["ASIA"]):
    async with h.on("EU") as s:
        return _read(await h.R.federation_statement({"statement": env}, peer, s))


async def test_a_statement_or_an_owner_reference_that_does_not_verify_is_not_taken(homes):
    h = homes
    now = dt.datetime.now(dt.timezone.utc)
    async with h.on("ASIA"):                                                # each payload names its home as ASIA does
        good = dl.statement_payload("developer", PIA_ASIA, "EU", str(PIA_EU), "confirm", now)
        old = dl.statement_payload("developer", PIA_ASIA, "EU", str(PIA_EU), "confirm", now - dt.timedelta(seconds=dl.CARD_MAX_AGE_SECONDS + 5))
        nobody = dl.statement_payload("developer", PIA_ASIA, "EU", "999", "confirm", now)
    forged = await _signed_statement(h, good)
    forged["payload"]["ref"] = str(STRANGER_ASIA)                           # a field changed after signing
    status, out = await _at_eu(h, forged)
    assert status == 403 and out["code"] == "card_signature", out
    assert (await _at_eu(h, await _signed_statement(h, good), peer=OTHER_PEER))[1]["code"] == "unknown_peer"
    assert (await _at_eu(h, await _signed_statement(h, old)))[1]["code"] == "card_expired"
    status, out = await _at_eu(h, await _signed_statement(h, nobody))
    assert status == 404 and out["code"] == "no_such_account", out
    assert await _live(h, "EU", "developer", PIA_EU) == set()
    async with h.on("EU") as s:
        assert (await s.execute(text("SELECT count(*) FROM declared_links"))).scalar() == 0

    await _consent(h)                                                       # an owner reference changed after signing: the bid stands
    await _order(h, "gwo_r5forged0001")
    async with h.on("ASIA") as s:
        env = await dl.owner_reference_for_bid(s, await _agent(s, ASIA_WORKER), order_id="gwo_r5forged0001", target_registry_url=URL["EU"])
    for change, code in (({"developer_ref": str(STRANGER_ASIA)}, "card_signature"), ({"order_id": "gwo_another00001"}, "another_order")):
        bad = {**env, "payload": {**env["payload"], **change}}
        async with h.on("EU") as s:
            out = await h.G.place_bid_federated("gwo_r5forged0001", h.G.FederatedBidIn(
                bidder_did=ASIA_WORKER, home_registry_url=URL["ASIA"], price=3.0, owner_reference=bad), db=s, peer_spiffe_id=SPIFFE["ASIA"])
        assert out["ok"] is True and out["owner_reference"] == code, out
        async with h.on("EU") as s:
            await s.execute(text("DELETE FROM guild_bids WHERE order_id = 'gwo_r5forged0001'"))
            await s.commit()
    async with h.on("EU") as s:                                             # the control: the untouched card is taken
        out = await h.G.place_bid_federated("gwo_r5forged0001", h.G.FederatedBidIn(
            bidder_did=ASIA_WORKER, home_registry_url=URL["ASIA"], price=3.0, owner_reference=env), db=s, peer_spiffe_id=SPIFFE["ASIA"])
    assert out["owner_reference"] == "taken", out
    assert await _owner_ref_on_bid(h, "gwo_r5forged0001") == ("ASIA", str(PIA_ASIA))


async def test_a_statement_naming_a_number_no_registry_can_hold_is_malformed(homes):
    """developers.id is an integer on every registry of the federation: a statement whose account number is digits past it is refused as
    malformed, nothing written (review 77-R5 C: digits only let 99999999999 reach the integer column, a 500 at the federation route)."""
    h = homes
    now = dt.datetime.now(dt.timezone.utc)
    async with h.on("ASIA"):
        too_big = dl.statement_payload("developer", PIA_ASIA, "EU", "99999999999", "confirm", now)
    status, out = await _at_eu(h, await _signed_statement(h, too_big))
    assert (status, out["code"]) == (403, "card_malformed"), out
    async with h.on("EU") as s:
        assert (await s.execute(text("SELECT count(*) FROM declared_links"))).scalar() == 0


async def test_a_confirmation_signed_for_another_registrys_account_is_not_taken_here(homes):
    """A link is live only after BOTH homes confirmed it, each for THIS pair of accounts: a confirmation ASIA signed for account 11 on
    another registry, presented here, never makes EU's own pending press for ASIA's 41 live (review 77-R5 E: it was taken, and that press
    went live on it). The control, a statement addressed to this registry (its name in another case), is taken."""
    h = homes
    now = dt.datetime.now(dt.timezone.utc)
    status, out = await _link(h, "EU", PIA_EU, "ASIA", PIA_ASIA)           # EU's press: a confirmation from ASIA's 41 would make it live
    assert (status, out["link"]["state"]) == (200, "pending_there"), out
    async with h.on("ASIA"):
        elsewhere = dl.statement_payload("developer", PIA_ASIA, "NOWHERE", str(PIA_EU), "confirm", now)
        here = dl.statement_payload("developer", PIA_ASIA, "eu", str(PIA_EU), "confirm", now)
    status, out = await _at_eu(h, await _signed_statement(h, elsewhere))
    assert (status, out["code"]) == (403, "another_registry"), out
    assert await _live(h, "EU", "developer", PIA_EU) == set()
    async with h.on("EU") as s:
        rows = await dl.links_of(s, kind="developer", local=PIA_EU)
    assert [(x["home"], x["developer_ref"], x["state"]) for x in rows] == [("ASIA", str(PIA_ASIA), "pending_there")], rows
    status, out = await _at_eu(h, await _signed_statement(h, here))       # the control
    assert (status, out["state"]) == (200, "live"), out
    assert await _live(h, "EU", "developer", PIA_EU) == {("asia", str(PIA_ASIA))}


# --- an organization's firm elsewhere ------------------------------------------------------------------------------------------------

async def _firm(h, name, dev_id, org_id, home, ref):
    async with h.on(name) as s:
        return _read(await h.R.declare_firm(org_id, h.R.FirmIn(home=home, org_id=ref), await _developer(s, dev_id), s))


async def test_an_organization_names_its_firm_elsewhere_and_both_show_on_the_card(homes):
    h = homes
    with pytest.raises(HTTPException) as e:                                 # its owner only
        await _firm(h, "EU", OTHER_EU, "org-eu", "ASIA", "org-asia")
    assert e.value.status_code == 403
    status, out = await _firm(h, "EU", PIA_EU, "org-eu", "ASIA", "org-asia")
    assert status == 200 and out["link"]["state"] == "pending_there" and out["link"]["org_id"] == "org-asia", out
    assert await _live(h, "EU", "organization", "org-eu") == set()
    status, out = await _firm(h, "ASIA", PIA_ASIA, "org-asia", "EU", "org-eu")
    assert out["link"]["state"] == "live", out
    assert await _live(h, "EU", "organization", "org-eu") == {("asia", "org-asia")}
    async with h.on("EU") as s:                                             # the treasury's order paying that firm on ASIA
        s.add(models.GuildWorkOrder(id="gwo_r5firm000001", poster_did=EU_TREASURY, title="firm", bounty=5, currency="ECU", status="awarded",
                                    worker_did=ASIA_WORKER, payee_did=ASIA_TREASURY, payee_org_id="org-asia",
                                    worker_home_registry=URL["ASIA"]))
        await s.commit()
        rel = await rp.record_on_order(s, "gwo_r5firm000001")
        await s.commit()
        assert (rel.answer, rel.because) == ("same_organization", "same_organization:treasury_pays_its_declared_firm"), rel
        assert await dl.card_state(s, EU_MEMBER) == {"links": [], "firms": [{"home": "ASIA", "org_id": "org-asia"}]}
        await s.execute(text("UPDATE organizations SET settings = CAST(:s AS JSON) WHERE id = 'org-eu'"), {"s": json.dumps({"public_listing": False})})
        await s.commit()
        assert await dl.card_state(s, EU_MEMBER) is None                    # an unlisted organization leaves no trace on the card
    async with h.on("ASIA") as s:
        assert await dl.card_state(s, ASIA_WORKER) == {"links": [], "firms": [{"home": "EU", "org_id": "org-eu"}]}
    status, out = await _firm(h, "EU", PIA_EU, "org-eu", "ASIA", "org-asia")   # pressing again is harmless: still one live firm
    assert out["link"]["state"] == "live"
    async with h.on("EU") as s:
        status, out = _read(await h.R.withdraw_firm("org-eu", out["link"]["id"], await _developer(s, PIA_EU), s))
    assert status == 200 and out["delivered"] is True and out["link"]["state"] == "withdrawn"
    assert await _live(h, "ASIA", "organization", "org-asia") == set() and await _live(h, "EU", "organization", "org-eu") == set()


# --- the migration -------------------------------------------------------------------------------------------------------------------

async def test_migration_0272_builds_what_the_models_describe_and_takes_it_back():
    import importlib.util
    import pathlib
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    path = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0285_declared_links.py"
    spec = importlib.util.spec_from_file_location("m0272", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    # its parent is a revision of this tree (re-chained at each cut, so the test names no literal parent)
    assert mod.down_revision and len(mod.revision) <= 32
    assert (pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / f"{mod.down_revision}.py").is_file(), mod.down_revision
    engine = await _fresh(EU_DB)
    cols = (("guild_bids", "owner_ref_home"), ("guild_bids", "owner_ref_developer"), ("guild_bids", "owner_ref_payee_developer"),
            ("developers", "owner_reference_consent_at"))

    async def shape(conn):
        # every catalog read is this schema's (the whole suite leaves tables of the same name in other schemas of the database)
        cons = (await conn.execute(text("SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                                        "WHERE conrelid = 'declared_links'::regclass ORDER BY 1"))).all()
        idx = (await conn.execute(text("SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = current_schema() AND tablename = 'declared_links' "
                                       "ORDER BY 1"))).all()
        got = []
        for t, c in cols:
            got += (await conn.execute(text("SELECT table_name, column_name, data_type, character_maximum_length, is_nullable "
                                            "FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = :t AND column_name = :c"),
                                       {"t": t, "c": c})).all()
        tcols = (await conn.execute(text("SELECT column_name, data_type, is_nullable FROM information_schema.columns "
                                         "WHERE table_schema = current_schema() AND table_name = 'declared_links' ORDER BY column_name"))).all()
        return dict(cons), dict(idx), [tuple(r) for r in got], [tuple(r) for r in tcols]

    def run(sync_conn, fn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            fn()

    async with engine.begin() as conn:
        from_models = await shape(conn)
        await conn.run_sync(run, mod.downgrade)
        assert (await conn.execute(text("SELECT to_regclass('declared_links')"))).scalar() is None
        for t, c in cols:
            assert (await conn.execute(text("SELECT count(*) FROM information_schema.columns WHERE table_schema = current_schema() "
                                                 "AND table_name = :t AND column_name = :c"),
                                       {"t": t, "c": c})).scalar() == 0, (t, c)
        await conn.run_sync(run, mod.upgrade)
        from_migration = await shape(conn)
    await engine.dispose()
    assert from_migration == from_models, (from_migration, from_models)
    assert len(from_models[2]) == 4 and "uq_declared_links_open" in from_models[1] and "WHERE (withdrawn_at IS NULL)" in \
        from_models[1]["uq_declared_links_open"], from_models
