"""V0679 79-CDP: the compliance check `residency` on a REAL Postgres (services/compliance_check_residency).

As DESIGN_2026-11-28_COMPLIANCE_POLL.md sections 5 and 6 ask:
  - one test per state against the check's own source: the peer row's verified, signed card (pack_rules.region_reading, the reader the
    residency gate uses through region_of), its card clock (card_last_pulled_at), each organization's residency entries
    (pack_rules.residency_decision on the previous and the present region) and, V0679 79-CDP2, 74-X25's served log (org_card_exports):
    an enforced drift is the LEVEL, a full copy the peer holds at the card's current version, so it stands until the act moves the version
    and a later switch to enforcing acts on it;
  - the act (touching the affected organizations' native cards, org_mark.touch_org_cards_no_commit) only in enforcing, never on the peer;
    dry_run records the reading and the count of cards it would touch;
  - an unreadable source (a stale card, a row not ACTIVE) never acts; unverified and unsigned are readings, not unreadable;
  - a control: the check's mode off reads nothing, and COMPLIANCE_PACKS_MODE off does not run it.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import datetime as dt
import os
import uuid
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

PEER = "https://asia.test:8443"
OLD = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)


def _card(region, *, signed=True):
    c = {"operator": {"name": "asia"}, "signature": {"signed_canonical": ["operator.name"] + (["operator.region"] if signed else [])}}
    if region is not None:
        c["operator"]["region"] = region
    return c


class _Emitter:
    def __init__(self):
        self.received = []

    async def emit(self, **kw):
        self.received.append(kw)


@pytest.fixture
async def w(monkeypatch):
    from agentvault_registry import event_emitter
    from agentvault_registry.models import (Agent, AgentCard, Base, Developer, Organization, PeerRegistry, REGISTRY_STATE_SINGLETON_ID,
                                            RegistryOperatingState)
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    now = dt.datetime.now(dt.timezone.utc)
    async with mk() as s:
        s.add(RegistryOperatingState(id=REGISTRY_STATE_SINGLETON_ID, compliance_enforcement_mode="dry_run",
                                     compliance_check_modes={"residency": "dry_run"}))
        dev = Developer(name="owner", email="owner@frame.example", hashed_password="x", is_verified=True)
        s.add(dev)
        await s.flush()
        orgs = {}
        for name, mode in (("Halden Analytics", "enforce"), ("Kestrel Chartering", "shadow"), ("Marlow Freight", None)):
            settings = {"compliance_packs": {"eu-data": {"data_residency": {"regions": ["eu"], "mode": mode}}}} if mode else {}
            o = Organization(id=str(uuid.uuid4()), name=name, slug=name.split()[0].lower(), owner_id=dev.id, settings=settings)
            s.add(o)
            await s.flush()
            orgs[name] = str(o.id)
            for i in range(2):
                did = f"did:theprotocol:{name.split()[0].lower()}-{i}"
                s.add(Agent(did=did, client_id=f"c-{did}", hashed_client_secret="x", creator_developer_id=dev.id, organization_id=o.id))
                s.add(AgentCard(developer_id=dev.id, name=did, card_data={"name": did}, agent_did=did, is_active=True))
        p = PeerRegistry(owner_developer_id=dev.id, name="asia", base_url=PEER, status="ACTIVE", peer_type="frame",
                         admin_contact_email="admin@asia.example", discovery_auth_info={}, trust_domain="asia.example",
                         cached_registry_card=_card("eu-de"), card_signature_verified=True, card_last_pulled_at=now)
        s.add(p)
        await s.commit()
        pid = p.id
    em = _Emitter()
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: em)
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://eu.test")
    from agentvault_registry.services import compliance_check_licence as lc
    monkeypatch.setattr(lc, "cycle_seconds", lambda: 30)
    yield SimpleNamespace(mk=mk, em=em, orgs=orgs, pid=pid)
    await engine.dispose()


async def _mode(w, master="dry_run", check="dry_run"):
    async with w.mk() as s:
        await s.execute(text("UPDATE registry_operating_state SET compliance_enforcement_mode = :m, compliance_check_modes = "
                             "CAST(:c AS JSONB)"), {"m": master, "c": '{"residency": "%s"}' % check})
        await s.commit()


async def _peer(w, **cols):
    from agentvault_registry.models import PeerRegistry
    async with w.mk() as s:
        p = await s.get(PeerRegistry, w.pid)
        for k, v in cols.items():
            setattr(p, k, v)
        await s.commit()


async def _cycle(w):
    from agentvault_registry.services import compliance_checks as cc
    async with w.mk() as s:
        master = (await s.execute(text("SELECT compliance_enforcement_mode FROM registry_operating_state"))).scalar_one()
        await s.execute(text("UPDATE registry_operating_state SET compliance_check_last_cycles = '{}'::jsonb"))
        await s.commit()
        return (await cc.run_checks(s, master)).get("residency")


async def _reading(w):
    async with w.mk() as s:
        rows = (await s.execute(text("SELECT * FROM compliance_check_readings WHERE check_name = 'residency'"))).mappings().all()
    return {r["subject_id"]: dict(r) for r in rows}.get(str(w.pid))


async def _touched(w):
    """The organizations whose cards moved since the fixture (by a card's updated_at past its created_at)."""
    async with w.mk() as s:
        rows = (await s.execute(text("SELECT a.organization_id, count(*) FROM agent_cards c JOIN agents a ON a.did = c.agent_did "
                                     "WHERE c.updated_at > c.created_at + interval '1 second' GROUP BY 1"))).all()
    return {str(r[0]): int(r[1]) for r in rows}


async def _serve(w, org="Halden Analytics", outcome="served", peer="asia"):
    """What the card feed's served log writes when the peer pulls this organization's cards under its enforced rule (pack_rules.served_rows:
    one row per card, peer and card version, the version being the card's updated_at as the feed read it)."""
    from agentvault_registry.models import AgentCard, OrgCardExport
    from sqlalchemy import select
    async with w.mk() as s:
        cards = (await s.execute(select(AgentCard).where(AgentCard.agent_did.like(f"did:theprotocol:{org.split()[0].lower()}-%")))).scalars().all()
        for c in cards:
            s.add(OrgCardExport(org_id=w.orgs[org], card_id=str(c.id), agent_did=c.agent_did, card_version=c.updated_at.isoformat(),
                                peer="spiffe://asia.example/service/asia-registry", peer_name=peer, peer_trust_domain="asia.example",
                                outcome=outcome, pack="eu-data", region="eu-de", rules=[{"pack": "eu-data", "regions": ["eu"]}]))
        await s.commit()


async def _age_cards(w):
    async with w.mk() as s:
        await s.execute(text("UPDATE agent_cards SET created_at = created_at - interval '1 hour', updated_at = updated_at - interval '1 hour'"))
        await s.commit()


# ── the reader the gate uses ─────────────────────────────────────────────────────────────────────────────────────────────────


async def test_region_reading_says_which_no_region_it_is_and_region_of_answers_as_before(w):
    from agentvault_registry.services import pack_rules as pr
    cases = [(dict(cached_registry_card=_card("eu-de"), card_signature_verified=True), ("eu-de", "declared")),
             (dict(cached_registry_card=_card(None), card_signature_verified=True), (None, "undeclared")),
             (dict(cached_registry_card=_card("eu-de", signed=False), card_signature_verified=True), (None, "unsigned")),
             (dict(cached_registry_card=_card("eu-de"), card_signature_verified=False), (None, "unverified")),
             (dict(cached_registry_card=_card("EUROPE!"), card_signature_verified=True), (None, "malformed"))]
    for cols, want in cases:
        await _peer(w, **cols)
        async with w.mk() as s:
            assert await pr.region_reading(s, PEER) == want, cols
            assert await pr.region_of(s, PEER) == want[0], "the gate's answer is region_reading's region"
    async with w.mk() as s:
        assert await pr.region_reading(s, "https://nobody.test") == (None, "unknown_registry")


# ── one test per state ───────────────────────────────────────────────────────────────────────────────────────────────────────


async def test_ok_a_first_reading_and_an_unchanged_one_name_the_region_and_who_refuses_it(w):
    out = await _cycle(w)
    r = await _reading(w)
    assert r["state"] == "ok" and r["saw"]["region"] == "eu-de" and r["saw"]["region_reading"] == "declared"
    assert r["saw"]["refused_by"] == [] and out["counts"]["ok"] == 1
    await _cycle(w)
    assert (await _reading(w))["state"] == "ok"


async def test_drift_a_peer_that_moves_out_of_an_enforced_region_names_the_change_and_the_organizations(w):
    await _cycle(w)
    await _serve(w)                    # while it was inside eu, the peer pulled Halden's two cards in full
    await _peer(w, cached_registry_card=_card("us-ca"))
    out = await _cycle(w)
    r = await _reading(w)
    assert r["state"] == "drift" and r["previous_state"] == "ok"
    assert (r["saw"]["previous_region"], r["saw"]["region"]) == ("eu-de", "us-ca")
    assert [o["name"] for o in r["saw"]["organizations"]] == ["Halden Analytics"], "the enforced organization; the shadow one is not drift"
    assert r["saw"]["full_copies"] == 2 and r["saw"]["organizations"][0]["full_copies"] == 2 and out["counts"]["would_act"] == 1
    assert await _touched(w) == {}, "dry_run touches nothing"
    assert [e["event_type"] for e in w.em.received].count("ComplianceCheckDrift") == 1


async def test_a_card_that_stops_verifying_is_a_reading_of_no_region_and_drifts_like_a_move(w):
    await _cycle(w)
    await _serve(w)
    await _peer(w, card_signature_verified=False)
    await _cycle(w)
    r = await _reading(w)
    assert r["state"] == "drift" and r["saw"]["region_reading"] == "unverified" and r["saw"]["region"] is None


async def test_ok_a_change_that_widens_or_only_shadow_entries_refuse_is_said_once(w):
    async with w.mk() as s:   # Halden's enforced rule allows eu and us
        await s.execute(text("UPDATE organizations SET settings = CAST(:s AS JSONB) WHERE name = 'Halden Analytics'"),
                        {"s": '{"compliance_packs": {"eu-data": {"data_residency": {"regions": ["eu", "us"], "mode": "enforce"}}}}'})
        await s.commit()
    await _cycle(w)
    await _peer(w, cached_registry_card=_card("us-ca"))
    await _cycle(w)
    r = await _reading(w)
    assert r["state"] == "ok" and r["saw"]["changed"] == "refused only by shadow entries"
    assert r["saw"]["shadow_organizations"] == ["Kestrel Chartering"] and r["saw"]["would_touch"] == 2
    await _cycle(w)
    assert "changed" not in (await _reading(w))["saw"], "said once"


async def test_unreadable_a_stale_card_or_a_row_not_active_never_acts_even_in_enforcing(w):
    await _mode(w, "enforcing", "enforcing")
    await _cycle(w)
    await _peer(w, cached_registry_card=_card("us-ca"), card_last_pulled_at=dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=11))
    await _age_cards(w)
    out = await _cycle(w)
    r = await _reading(w)
    assert r["state"] == "unreadable" and r["could_not_read"].startswith("the peer's registry card: last pulled ")
    await _peer(w, card_last_pulled_at=None)
    await _cycle(w)
    assert (await _reading(w))["could_not_read"] == "the peer's registry card: never pulled"
    await _peer(w, status="INACTIVE", card_last_pulled_at=dt.datetime.now(dt.timezone.utc))
    await _cycle(w)
    assert (await _reading(w))["could_not_read"] == "the peer row: not ACTIVE (INACTIVE)", "a peer it read before is followed"
    assert out["counts"]["acted"] == 0 and await _touched(w) == {}


async def test_not_applicable_when_no_organization_keeps_a_residency_rule(w):
    await _cycle(w)
    async with w.mk() as s:
        await s.execute(text("UPDATE organizations SET settings = '{}'::jsonb"))
        await s.commit()
    await _cycle(w)
    r = await _reading(w)
    assert r["state"] == "not_applicable" and r["saw"]["why"] == "no organization here keeps a residency rule"


# ── the act, the control, where it runs ──────────────────────────────────────────────────────────────────────────────────────


async def test_enforcing_touches_only_the_affected_organizations_own_cards_never_the_peer(w):
    await _mode(w, "enforcing", "enforcing")
    await _cycle(w)
    await _age_cards(w)
    await _serve(w)
    await _peer(w, cached_registry_card=_card("us-ca"))
    out = await _cycle(w)
    assert out["counts"]["acted"] == 1
    assert await _touched(w) == {w.orgs["Halden Analytics"]: 2}, "the enforced organization's two native cards; the shadow one untouched"
    async with w.mk() as s:
        st = (await s.execute(text("SELECT status, cached_registry_card->'operator'->>'region' FROM peer_registries"))).one()
    assert tuple(st) == ("ACTIVE", "us-ca"), "nothing on the peer's row"


async def test_mode_off_reads_nothing_and_packs_off_does_not_run_it(w, monkeypatch):
    await _mode(w, "enforcing", "off")
    out = await _cycle(w)
    assert out["skipped"] == "its mode is off" and await _reading(w) is None
    await _mode(w, "enforcing", "enforcing")
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "off")
    out = await _cycle(w)
    assert out["skipped"] == "COMPLIANCE_PACKS_MODE is off: no residency rule acts here" and await _reading(w) is None


# ── V0679 79-CDP2: the level ─────────────────────────────────────────────────────────────────────────────────────────────────


async def test_a_dry_run_drift_stands_then_enforcing_acts_on_that_cycle_and_the_next_reads_ok_before_any_pull(w):
    await _cycle(w)
    await _age_cards(w)
    await _serve(w)
    await _peer(w, cached_registry_card=_card("us-ca"))
    for _ in range(2):
        out = await _cycle(w)
        assert (await _reading(w))["state"] == "drift" and out["counts"]["would_act"] == 1, "it stands while the copies are held"
    assert [e["event_type"] for e in w.em.received].count("ComplianceCheckDrift") == 1, "one event: the drift began once"
    assert await _touched(w) == {}
    await _mode(w, "enforcing", "enforcing")
    out = await _cycle(w)
    assert out["counts"]["acted"] == 1 and await _touched(w) == {w.orgs["Halden Analytics"]: 2}, "the act runs on the cycle enforcing is on"
    await _cycle(w)                    # the peer has not pulled: the served rows still name the old version
    r = await _reading(w)
    assert r["state"] == "ok" and r["previous_state"] == "drift", "the touch moved the version: no full copy at the current version"
    assert "ComplianceCheckCleared" in [e["event_type"] for e in w.em.received]


async def test_a_refused_peer_that_holds_no_full_copy_is_ok(w):
    await _cycle(w)                    # inside eu, and it never pulled Halden's cards in full
    await _peer(w, cached_registry_card=_card("us-ca"))
    await _cycle(w)
    r = await _reading(w)
    assert r["state"] == "ok" and r["saw"]["refused_by"] == ["Halden Analytics"], "refused, and nothing in full to recall"
    await _serve(w)                    # a full copy at the present version: drift
    await _cycle(w)
    assert (await _reading(w))["state"] == "drift"
    await _serve(w, outcome="tombstone")
    await _cycle(w)
    assert (await _reading(w))["state"] == "ok", "the latest row decides: the cards left again as the withheld form"


async def test_a_full_copy_at_an_older_version_is_not_held_and_another_peer_s_copies_are_not_this_peer_s(w):
    await _cycle(w)
    await _serve(w)
    await _age_cards(w)                # the cards moved since that serve: the peer's next pull carries their present form
    await _peer(w, cached_registry_card=_card("us-ca"))
    await _cycle(w)
    assert (await _reading(w))["state"] == "ok"
    await _serve(w, peer="op-shenzhen")
    await _cycle(w)
    assert (await _reading(w))["state"] == "ok", "the log names each peer by its row's name: op-shenzhen's copies are not asia's"
