"""V0683 83-PB: k of n bonded witnesses, a machine's state and who reads it, and the physical filters, on a REAL PostgreSQL.

- the agreed test witnessed names n witnesses and k: a witness is refused at the agreement without its own bond (none, one the
  treasury backstops, or one neither matured nor above the starting grant), when it is related to the poster, and when two
  witnesses are related; bonded, unrelated witnesses are accepted;
- the work settles at k signed passes over the delivery standing: fewer wait, a witness the agreement does not name, a second
  verdict of one witness and another key are refused; once so many say otherwise that k passes cannot stand, the gate says
  the test failed; a witness counts only while it still may witness (suspended, or its bond gone, its verdict stops counting
  at the step that pays);
- a witness's bond waits to leave (release and unlock) while its verdict is inside the dispute window, and not after;
- the machine's state word and read time reach its owner and the parties to an agreement with it (an agent, or its developer),
  and nobody else: anyone else reads only whether it is available; an ended agreement shows it no more;
- discovery's physical filters (payload as a number, zone, safe park, anchored in the last day, the kind) and facets, and the
  compute group's hardware class, on the real statement; the profile route says what this registry holds beside the card.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE. RED on v0683/83-ph's tip (3da0ed96a): no kind witnessed,
no machine view, no physical filters.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import uuid
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import acceptance as acc  # noqa: E402
from agentvault_registry.services import quantum_receipts as qr  # noqa: E402

THEN = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)
POSTER, MACHINE, PARTY = "did:a:poster", "did:a:machine", "did:a:party"
W1, W2, W3, W4, W5, W6, W7, WP = ("did:a:w1", "did:a:w2", "did:a:w3-young", "did:a:w4-treasury", "did:a:w5-unbonded",
                                  "did:a:w6-w1s-colleague", "did:a:w7", "did:a:wp-posters")
OWNER, PARTY_DEV, STRANGER = 2, 9, 10
# did -> (developer, bond: (status, amount, funded_by) or None)
AGENTS = {
    POSTER: (1, None), MACHINE: (OWNER, None), PARTY: (PARTY_DEV, None),
    W1: (3, ("matured", "250", "wallet")), W2: (4, ("locked", "1500", "wallet")), W3: (5, ("locked", "250", "wallet")),
    W4: (6, ("matured", "250", "treasury")), W5: (7, None), W6: (3, ("matured", "250", "wallet")),
    W7: (8, ("matured", "250", "wallet")), WP: (1, ("matured", "250", "wallet")),
}
PURI = "https://theprotocol.cloud/extensions/v1/physical/profile"
CURI = "https://theprotocol.cloud/extensions/v1/compute/workload"
KW = dict(q=None, origins=None, pricing=None, tag=None, verified_only=False, active_24h=False, encircled_only=False,
          foreign_only=False, answerable_only=False, bonded_only=False, include_unbonded=None, sort="newest",
          limit=30, offset=0, viewer=None)


@pytest.fixture
async def w(monkeypatch):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    monkeypatch.setenv("PHYSICAL_PROFILES_MODE", "on")
    for k in ("COMPUTE_WORKLOADS_MODE", "QUANTUM_WORKLOADS_MODE", "WITNESS_DISPUTE_WINDOW_DAYS", "PHYSICAL_MACHINE_FRESH_SECONDS",
              "REPUTATION_BOND_MODE", "FUNDS_HOLD_MODE", "REGISTRY_CARD_FANOUT_MODE", "ENFORCEMENT_PROPAGATION_MODE"):
        monkeypatch.delenv(k, raising=False)
    from agentvault_registry.config import settings
    monkeypatch.setattr(settings, "GENESIS_GRANT_ENABLED", True)
    monkeypatch.setattr(settings, "GENESIS_GRANT_AMOUNT", "1000.0")
    from agentvault_registry.services import code_changes as cc
    from agentvault_registry.services import quantum_acceptance as qa

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(qa, "settlement_gate", nothing)          # their own gates run before, untouched
    monkeypatch.setattr(cc, "settlement_gate", nothing)
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        # the status table has no model (services/proxy_status keeps it in text SQL): migration 0229's columns
        await conn.execute(text("CREATE TABLE agent_proxy_status (agent_did VARCHAR(120) PRIMARY KEY, "
                                "reported_at TIMESTAMPTZ NOT NULL DEFAULT now(), report TEXT NOT NULL)"))
    mk = async_sessionmaker(engine, expire_on_commit=False)
    ed25519, _s, _i = qr._crypto()
    keys = {did: ed25519.Ed25519PrivateKey.generate() for did in AGENTS}
    async with mk() as s:
        for i in (1, OWNER, 3, 4, 5, 6, 7, 8, PARTY_DEV, STRANGER):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True,
                                   is_admin=False))
        await s.flush()
        for did, (dev, bond) in AGENTS.items():
            s.add(models.Agent(did=did, client_id=f"c-{did.split(':')[-1]}", hashed_client_secret="x", creator_developer_id=dev,
                               status="active", created_at=THEN, public_key_jwk=qr.public_jwk(keys[did])))
        await s.flush()
        for did, (_dev, bond) in AGENTS.items():
            if bond:
                st, amount, funded = bond
                s.add(models.ReputationBond(id=f"rb-{did.split(':')[-1]}", agent_did=did, amount=amount, status=st, funded_by=funded,
                                            funder_did=did, locked_at=THEN, matured_at=THEN if st == "matured" else None))
        for i in range(1, 8):
            s.add(models.GuildWorkOrder(id=f"gwo_w{i}", poster_did=POSTER, title=f"order {i}", spec="move pallet 7 to dock a", bounty=5,
                                        currency="ECU", status="open", created_at=THEN))
        await s.commit()
    yield SimpleNamespace(mk=mk, keys=keys, other=ed25519.Ed25519PrivateKey.generate())
    await engine.dispose()


async def _agree(w, oid, witnesses, k):
    async with w.mk() as s:
        out = await acc.agree(s, rail="guild_work_order", ref=oid, seq=None, actor_did=POSTER,
                              doc={"kind": "witnessed", "params": {"k": k, "witnesses": witnesses}})
        await s.commit()
        return out


async def _deliver(w, oid):
    async with w.mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET status='submitted', worker_did=:w, payee_did=:w, "
                             "deliverable=CAST(:d AS JSONB), submitted_at=now() WHERE id=:o"),
                        {"w": MACHINE, "d": json.dumps({"pallet": 7, "dock": "a"}), "o": oid})
        await s.commit()


async def _verdict(w, oid, outcome, witness, *, key=None, named=None):
    async with w.mk() as s:
        row = await acc.work_row(s, "guild_work_order", oid, None)
        agreed, _v = await acc.recorded(s, "guild_work_order", oid)
        v = {"type": acc.VERDICT_TYPE, "agreement_digest": agreed["agreement_digest"],
             "delivery_digest": acc.delivery_digest("guild_work_order", row), "outcome": outcome,
             "evidence_digest": "sha256:" + "e" * 64, "checker": {"kind": "witness", "did": named or witness},
             "signed_at": "2026-12-07T20:00:00+00:00"}
        out = await acc.file_verdict(s, rail="guild_work_order", ref=oid, seq=None,
                                     verdict=acc.sign_verdict(v, key or w.keys[witness]), actor_did=witness)
        await s.commit()
        return out


async def _gate(w, oid):
    async with w.mk() as s:
        await acc.settlement_gate(s, "guild_work_order", oid)
        await s.commit()


async def _refused(coro, code):
    with pytest.raises(acc.AcceptanceRefusal) as e:
        await coro
    assert e.value.code == code, (e.value.code, e.value.sentence)
    return e.value.sentence


async def _gate_refuses(w, oid, code):
    with pytest.raises(HTTPException) as e:
        await _gate(w, oid)
    assert e.value.status_code == 409 and str(e.value.detail).startswith(code), e.value.detail
    return str(e.value.detail)


async def test_the_agreement_names_only_bonded_witnesses_unrelated_to_the_poster_and_to_each_other(w):
    said = await _refused(_agree(w, "gwo_w1", [W3, W1], 1), "witness_not_bonded")
    assert "not matured and not above this registry's starting grant (1000.0)" in said
    assert "treasury's backstop" in await _refused(_agree(w, "gwo_w1", [W4], 1), "witness_not_bonded")
    assert "holds no reputation bond" in await _refused(_agree(w, "gwo_w1", [W5], 1), "witness_not_bonded")
    await _refused(_agree(w, "gwo_w1", [WP], 1), "witness_related")
    await _refused(_agree(w, "gwo_w1", [W1, W6], 2), "witnesses_related")
    out = await _agree(w, "gwo_w1", [W1, W2, W7], 2)
    assert out["agreement"]["checker"] == {"kind": "witnesses"} and out["agreement"]["params"] == {"k": 2, "witnesses": [W1, W2, W7]}


async def test_k_signed_passes_settle_and_each_witness_counts_only_while_it_may_witness(w):
    await _agree(w, "gwo_w2", [W1, W2, W7], 2)
    await _deliver(w, "gwo_w2")
    said = await _gate_refuses(w, "gwo_w2", "acceptance_verdict_required")
    assert "2 of the named witnesses sign passed" in said
    out = await _verdict(w, "gwo_w2", "passed", W1)
    assert out["witnesses"]["passed"] == [W1] and out["witnesses"]["outcome"] is None
    await _gate_refuses(w, "gwo_w2", "acceptance_verdict_required")
    await _refused(_verdict(w, "gwo_w2", "passed", W5, named=W5), "not_the_checker")
    await _refused(_verdict(w, "gwo_w2", "passed", W1), "already_decided")
    await _refused(_verdict(w, "gwo_w2", "passed", W2, key=w.other), "bad_signature")
    out = await _verdict(w, "gwo_w2", "passed", W2)
    assert out["witnesses"]["outcome"] == "passed"
    async with w.mk() as s:
        assert (await s.execute(text("SELECT acceptance_state FROM guild_work_orders WHERE id='gwo_w2'"))).scalar() == "passed"
    await _gate(w, "gwo_w2")
    async with w.mk() as s:                      # asked again at the step that pays: a suspended witness's verdict stops counting
        await s.execute(text("UPDATE agents SET status='suspended' WHERE did=:d"), {"d": W2})
        await s.commit()
    await _gate_refuses(w, "gwo_w2", "acceptance_verdict_required")
    await _verdict(w, "gwo_w2", "passed", W7)
    await _gate(w, "gwo_w2")
    async with w.mk() as s:                      # and so does one whose bond is gone
        await s.execute(text("UPDATE reputation_bonds SET status='forfeited' WHERE agent_did=:d"), {"d": W7})
        await s.commit()
    await _gate_refuses(w, "gwo_w2", "acceptance_verdict_required")


async def test_once_k_passes_can_no_longer_stand_the_gate_says_the_test_failed(w):
    await _agree(w, "gwo_w3", [W1, W2, W7], 2)
    await _deliver(w, "gwo_w3")
    await _verdict(w, "gwo_w3", "failed", W1)
    await _gate_refuses(w, "gwo_w3", "acceptance_verdict_required")
    out = await _verdict(w, "gwo_w3", "could_not_check", W2)
    assert out["witnesses"]["outcome"] == "failed"
    said = await _gate_refuses(w, "gwo_w3", "acceptance_verdict_failed")
    assert "2 of 3 witnesses did not sign passed" in said


async def test_a_witnesss_bond_waits_out_the_dispute_window_of_its_verdict(w, monkeypatch):
    from agentvault_registry.services import acceptance_witness as aw
    from agentvault_registry.services import reputation_bond as rb
    async with w.mk() as s:
        assert await aw.release_waits_until(s, W1) is None
    await _agree(w, "gwo_w4", [W1, W2], 1)
    await _deliver(w, "gwo_w4")
    await _verdict(w, "gwo_w4", "passed", W1)
    async with w.mk() as s:
        until = await aw.release_waits_until(s, W1)
        now = dt.datetime.now(dt.timezone.utc)
        assert until is not None and dt.timedelta(days=29) < until - now <= dt.timedelta(days=30)
        assert await aw.release_waits_until(s, W2) is None, "a witness that signed nothing leaves when it may"
    async with w.mk() as s:
        a = await rb.load_agent(s, W1)
        for act in (rb.release, rb.unlock):
            with pytest.raises(HTTPException) as e:
                await act(s, a, actor="test")
            assert e.value.status_code == 409 and "as a witness" in e.value.detail["message"], (act, e.value.detail)
            assert e.value.detail["release_after"].startswith(until.date().isoformat())
    monkeypatch.setenv("WITNESS_DISPUTE_WINDOW_DAYS", "1")
    async with w.mk() as s:
        await s.execute(text("UPDATE guild_order_events SET created_at = now() - interval '2 days' WHERE event_type='test_verdict'"))
        await s.commit()
        assert await aw.release_waits_until(s, W1) is None


async def _report(w, did, state, age_s):
    at = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=age_s)).strftime("%Y-%m-%dT%H:%M:%SZ")
    async with w.mk() as s:
        await s.execute(text("INSERT INTO agent_proxy_status (agent_did, report) VALUES (:d, :r) ON CONFLICT (agent_did) DO UPDATE "
                             "SET report = excluded.report"), {"d": did, "r": json.dumps({"machine": {"state": state, "read_at": at}})})
        await s.commit()
    return at


async def _view(w, viewer):
    from agentvault_registry.services import physical_agent_card as P
    async with w.mk() as s:
        return await P.machine_view(s, MACHINE, viewer)


async def test_the_state_word_reaches_the_owner_and_the_parties_and_anyone_else_reads_only_available(w):
    at = await _report(w, MACHINE, "working", 30)
    owner = {"kind": "developer", "developer": SimpleNamespace(id=OWNER)}
    party_agent = {"kind": "agent", "agent_did": PARTY}
    party_dev = {"kind": "developer", "developer": SimpleNamespace(id=PARTY_DEV)}
    stranger = {"kind": "developer", "developer": SimpleNamespace(id=STRANGER)}
    seen = await _view(w, owner)
    assert seen["visible"] == "state" and seen["state"] == "working" and seen["read_at"] == at and seen["available"] is True
    for v in (None, stranger, party_agent, party_dev, {"kind": "agent", "agent_did": W1}):
        assert await _view(w, v) == {"available": True, "visible": "available"}, v
    async with w.mk() as s:                      # an agreement between the party and the machine: the order it posted, awarded
        s.add(models.GuildWorkOrder(id="gwo_party", poster_did=PARTY, worker_did=MACHINE, title="t", spec="s", bounty=5,
                                    currency="ECU", status="awarded", created_at=THEN))
        await s.commit()
    for v in (party_agent, party_dev):
        got = await _view(w, v)
        assert got["visible"] == "state" and got["state"] == "working", v
    assert (await _view(w, stranger))["visible"] == "available"
    async with w.mk() as s:                      # an ended agreement shows it no more
        await s.execute(text("UPDATE guild_work_orders SET status='settled' WHERE id='gwo_party'"))
        await s.commit()
    assert (await _view(w, party_agent))["visible"] == "available"
    await _report(w, MACHINE, "parked", 30)
    assert (await _view(w, None))["available"] is False
    await _report(w, MACHINE, "idle", 3600)
    assert (await _view(w, None))["available"] is False, "a reading older than the window is not available"
    async with w.mk() as s:
        await s.execute(text("DELETE FROM agent_proxy_status"))
        await s.commit()
    assert await _view(w, owner) == {"available": False, "visible": "state", "state": None, "read_at": None, "age_seconds": None,
                                     "source": "proxy status report"}


def _pcard(name, **params):
    p = {"version": "1.0", "kinematic_class": "forklift", "site_id": "hall-3", "payload_max_kg": "600",
         "controller": {"vendor": "v", "model": "m", "software_version": "1"}, "safe_park": {"supported": True, "protocol": "p"},
         "as_of": "2026-12-07T10:00:00Z"}
    p.update(params)
    return {"name": name, "description": "d", "url": "https://plant.example.org/a2a", "extensions": [{"uri": PURI, "params": p}]}


async def test_the_physical_filters_and_facets_on_the_real_statement_and_the_profile_route(w, monkeypatch):
    from agentvault_registry.routers import agent_cards as ac
    from agentvault_registry.routers import physical_agent_cards as R
    monkeypatch.setenv("COMPUTE_WORKLOADS_MODE", "shadow")
    cards = {
        "did:a:fork": _pcard("Fork", zone_ids=["dock-a", "aisle-4"], jurisdiction="DE", evidence_key_id="0123456789abcdef"),
        "did:a:arm": _pcard("Arm", kinematic_class="arm", payload_max_kg="12.5", safe_park={"supported": False}, site_id="cell-2"),
        "did:a:odd": _pcard("Odd", payload_max_kg="99999999999999999.5"),
        "did:a:plain": {"name": "Plain", "description": "d", "url": "https://x.example.org"},
        "did:a:lab": {"name": "Lab", "description": "d", "url": "https://lab.example.org", "extensions": [{"uri": CURI, "params": {
            "version": "1.0", "roles": ["provider"], "backends": [{"id": "r1", "hardware_class": "photonic", "as_of": "2026-12-01T10:00:00Z"}],
            "numeric": {"format": "fp16"}}}]},
    }
    async with w.mk() as s:
        for did, cd in cards.items():
            s.add(models.Agent(did=did, client_id=f"c-{did[6:]}", hashed_client_secret="x", creator_developer_id=OWNER, status="active",
                               created_at=THEN))
        await s.flush()
        for did, cd in cards.items():
            s.add(models.AgentCard(id=uuid.uuid4(), agent_did=did, developer_id=OWNER, name=cd["name"], description="d", is_active=True,
                                   unlisted=False, card_data=cd))
        s.add(models.AgentEvidenceKey(agent_did="did:a:fork", key_id="0123456789abcdef", public_key="k" * 44))
        s.add(models.AgentEvidenceAnchor(agent_did="did:a:fork", key_id="0123456789abcdef", seq=1, head_hash="a" * 64,
                                         manifest_sha256="b" * 64, written_at=THEN, via="token", agent_status="active", sig="s"))
        s.add(models.AgentEvidenceAnchor(agent_did="did:a:arm", key_id="fedcba9876543210", seq=1, head_hash="a" * 64,
                                         manifest_sha256="b" * 64, written_at=THEN, via="token", agent_status="active", sig="s",
                                         received_at=dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=3)))
        await s.commit()

    async def names(**f):
        async with w.mk() as s:
            page = await ac.discover_agent_cards(db=s, **{**KW, **f})
        return sorted(i["name"] for i in page["items"]), page

    got, page = await names(physical_only="true")
    assert got == ["Arm", "Fork", "Odd"]
    pf = page["facets"]["physical"]
    assert pf["total"] == 3 and pf["safe_park"] == 2 and pf["max_payload_kg"] == "99999999999999999.5"
    assert {r["name"]: r["count"] for r in pf["kinematic_classes"]} == {"forklift": 2, "arm": 1}
    assert {r["name"] for r in pf["zones"]} == {"dock-a", "aisle-4"} and pf["jurisdictions"] == [{"name": "DE", "count": 1}]
    assert (await names(physical_min_payload_kg="500"))[0] == ["Fork", "Odd"]
    assert (await names(physical_min_payload_kg="12.5"))[0] == ["Arm", "Fork", "Odd"], "a decimal compared as a number"
    assert (await names(physical_min_payload_kg="13"))[0] == ["Fork", "Odd"]
    assert (await names(physical_zone="dock-a"))[0] == ["Fork"] and (await names(physical_zone="dock-b"))[0] == []
    assert (await names(physical_safe_park="false"))[0] == ["Arm"]
    assert (await names(physical_anchored="true"))[0] == ["Fork"], "an anchor older than a day does not count"
    assert (await names(physical_kinematic_class="arm", physical_site="cell-2"))[0] == ["Arm"]
    assert (await names(physical_jurisdiction="de"))[0] == ["Fork"]
    got, page = await names(compute_hardware_class="photonic")
    assert got == ["Lab"] and page["facets"]["compute"]["hardware_classes"] == [{"name": "photonic", "count": 1}]
    assert page["items"][0]["compute"]["hardware_classes"] == ["photonic"] and page["items"][0]["physical"] is None
    all_names, page = await names()
    assert all_names == ["Arm", "Fork", "Lab", "Odd", "Plain"] and "quantum" not in page["facets"]

    await _report(w, "did:a:fork", "idle", 5)
    async with w.mk() as s:
        out = await R.get_agent_physical_profile(agent_did="did:a:fork", db=s, viewer=None)
    assert out["check"]["valid"] is True and out["declared"]["source"] == "declared"
    ev = out["evidence"]
    assert ev["source"] == "registry" and ev["key_in_force"] == "0123456789abcdef" and ev["declared_key_matches"] is True
    assert ev["last_anchor_age_seconds"] is not None and ev["last_anchor_age_seconds"] < 120
    assert out["machine"] == {"available": True, "visible": "available"} and out["witnessing"]["witnesses"] == []
    assert "emergency stop" in out["safety"]
    async with w.mk() as s:
        arm = await R.get_agent_physical_profile(agent_did="did:a:arm", db=s, viewer={"kind": "developer",
                                                                                     "developer": SimpleNamespace(id=OWNER)})
    assert arm["evidence"]["key_in_force"] is None and arm["evidence"]["declared_key_matches"] is None
    assert arm["machine"]["visible"] == "state" and arm["machine"]["state"] is None


async def test_the_profile_route_names_the_witnesses_of_the_machines_work(w):
    from agentvault_registry.routers import physical_agent_cards as R
    async with w.mk() as s:
        s.add(models.AgentCard(id=uuid.uuid4(), agent_did=MACHINE, developer_id=OWNER, name="Machine", description="d", is_active=True,
                               unlisted=False, card_data=_pcard("Machine")))
        s.add(models.AgentCard(id=uuid.uuid4(), agent_did=W1, developer_id=3, name="Witness One", description="d", is_active=True,
                               unlisted=False, card_data={"name": "Witness One"}))
        s.add(models.AgentCard(id=uuid.uuid4(), agent_did=W1, developer_id=3, name="A mirror of it", description="d", is_active=True,
                               unlisted=False, card_data={"name": "x", "federation_metadata": {"source_registry": "spiffe://peer"}}))
        await s.commit()
    await _agree(w, "gwo_w5", [W1, W2], 2)
    await _deliver(w, "gwo_w5")
    await _verdict(w, "gwo_w5", "passed", W1)
    await _verdict(w, "gwo_w5", "failed", W2)
    async with w.mk() as s:
        out = await R.get_agent_physical_profile(agent_did=MACHINE, db=s, viewer=None)
    ws = {e["witness"]: e for e in out["witnessing"]["witnesses"]}
    assert set(ws) == {W1, W2} and ws[W1]["passed"] == 1 and ws[W2]["passed"] == 0 and ws[W1]["verdicts"] == 1
    assert ws[W1]["bond_counts_now"] is True and ws[W1]["last_at"].endswith("Z")
    assert ws[W1]["name"] == "Witness One" and ws[W2]["name"] is None, "this registry's own card names it"
