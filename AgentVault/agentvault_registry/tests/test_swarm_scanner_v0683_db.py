"""V0683 83-SW: the swarm scanner's cycles on a real Postgres, its ledger a stand-in store.

The scanner reads the ledger by sequence number, writes a pattern it finds into the inbox with its evidence, tells the
admins once of a high one, leaves out the frame's own accounts, canaries, exclusions and delivered payments, keeps a
person's decision, reads on where a previous leader stopped, says it failed when the store cannot be read, and moves
no public count. Every cycle runs through the worker base's real loop.
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import os
import pathlib
import uuid
from contextlib import asynccontextmanager
from decimal import Decimal
from types import SimpleNamespace

import pytest

DB = os.environ.get("DISPUTES_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set DISPUTES_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from alembic.operations import Operations  # noqa: E402
from alembic.runtime.migration import MigrationContext  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

VERSIONS = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions"
ADMIN = SimpleNamespace(id=1, email="admin@test.local")


def _migration(name):
    spec = importlib.util.spec_from_file_location(name, VERSIONS / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


async def _migrate(engine, name, fn="upgrade"):
    mod = _migration(name)

    def go(sync_conn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            getattr(mod, fn)()
    async with engine.begin() as conn:
        await conn.run_sync(go)


@pytest.fixture
async def engine():
    from agentvault_registry.models import Base
    eng = create_async_engine(DB)
    async with eng.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    await _migrate(eng, "0306_forensic_findings")
    await _migrate(eng, "0312_swarm_findings")
    yield eng
    await eng.dispose()


class Store:
    """The store's export route as the scanner's client meets it: events by name, after a sequence number (or a time)."""

    def __init__(self, now):
        self.now = now
        self.events, self.seq, self.calls, self.raises, self.status = [], 1000, [], None, 200

    def transfer(self, frm, to, amount, at=None, tid=None, name="TokensTransferred"):
        self.seq += 1
        self.events.append({"event_type": name, "seq": self.seq, "timestamp": (at or self.now).isoformat(),
                            "data": {"from": frm, "to": to, "amount": str(amount),
                                     "transaction_id": tid or f"tx-{self.seq}"}})
        return f"tx-{self.seq}" if tid is None else tid

    def fx(self, frm, to, amount_in, at=None):
        self.seq += 1
        self.events.append({"event_type": "FxSwapSettled", "seq": self.seq, "timestamp": (at or self.now).isoformat(),
                            "data": {"from": frm, "to": to, "amount_in": str(amount_in), "amount_out": str(amount_in),
                                     "swap_id": f"swap-{self.seq}", "dest_currency": "SBXB"}})

    def client(self, *a, **k):
        store = self

        class _C:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def get(self, url, params=None, headers=None):
                store.calls.append(dict(params or {}))
                if store.raises:
                    raise store.raises
                name, limit = params["event_type"], int(params["limit"])
                if "since_seq" in params:
                    rows = [e for e in store.events if e["event_type"] == name and e["seq"] > int(params["since_seq"])]
                else:
                    since = dt.datetime.fromisoformat(params["since"])
                    rows = [e for e in store.events if e["event_type"] == name
                            and dt.datetime.fromisoformat(e["timestamp"]) > since]
                rows = sorted(rows, key=lambda e: e["seq"])[:limit]
                return SimpleNamespace(status_code=store.status, json=lambda: rows)
        return _C()


class World:
    def __init__(self, engine, monkeypatch):
        self.engine, self.mp = engine, monkeypatch
        self.maker = async_sessionmaker(engine, expire_on_commit=False)
        self.now = dt.datetime.now(dt.timezone.utc)      # each test's own clock: its payments end where its cycles run
        self.store, self.told, self.stamps = Store(self.now), [], []

    async def developer(self, name):
        from agentvault_registry.models import Developer
        async with self.maker() as s:
            d = Developer(name=name, email=f"{name}-{uuid.uuid4().hex[:6]}@test.local", hashed_password="x",
                          is_verified=True)
            s.add(d)
            await s.commit()
            return d.id

    async def agents(self, dev_id, n, tag, canary=False, created=None):
        from agentvault_registry.models import Agent
        dids = []
        async with self.maker() as s:
            for i in range(n):
                did = f"did:theprotocol:sbx.test:{tag}-{i}-{uuid.uuid4().hex[:6]}"
                a = Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:12]}", hashed_client_secret="x",
                          creator_developer_id=dev_id, status="active", enforcement_status="active", is_canary=canary)
                s.add(a)
                dids.append(did)
            await s.commit()
            if created is not None:
                await s.execute(text("UPDATE agents SET created_at = :c WHERE did = ANY(:d)"), {"c": created, "d": dids})
                await s.commit()
        return dids

    async def cycle(self, scanner=None):
        """One cycle of the real scanner through the base's real loop: (outcome, error, stats) as stamped."""
        from agentvault_registry.background_tasks import _worker_base as wb
        from agentvault_registry.background_tasks import swarm_scanner as ss
        scanner = scanner or ss.SwarmScanner()
        scanner.cold_start_delay_sec, scanner.interval_sec = 0, 0
        stamps = []

        @asynccontextmanager
        async def db_context():
            async with self.maker() as s:
                yield s

        async def leader(_key):
            return True

        async def stamp(worker_id, outcome, *, duration_ms=None, error=None, stats=None):
            stamps.append((outcome, error, stats or {}))
            scanner.running = False

        async def tell(title, message, key):
            self.told.append((key, title, message))
            return True

        self.mp.setenv("SWARM_SCANNER_MODE", "shadow")
        self.mp.setattr(ss, "get_db_context", db_context)
        self.mp.setattr(ss.httpx, "AsyncClient", self.store.client)
        self.mp.setattr(ss, "tell_admins", tell)
        self.mp.setattr(wb, "try_acquire_leadership", leader)
        self.mp.setattr(wb._vitals, "stamp", stamp)
        scanner.running = True
        await wb.asyncio.wait_for(scanner._run_loop(), timeout=60)
        assert len(stamps) == 1, stamps
        self.stamps.append(stamps[0])
        return stamps[0], scanner

    async def finding(self, key):
        async with self.engine.connect() as c:
            r = (await c.execute(text("SELECT * FROM forensic_findings WHERE finding_key = :k"), {"k": key})).mappings().first()
            return None if r is None else dict(r)

    async def keys(self):
        async with self.engine.connect() as c:
            return sorted(r[0] for r in (await c.execute(text("SELECT finding_key FROM forensic_findings"))).all())


@pytest.fixture
async def w(engine, monkeypatch):
    return World(engine, monkeypatch)


async def _swarm(w, n_payers=30, owners=3, amount="0.01", tag="p", sink=None, spread=40):
    """`n_payers` new agents of `owners` owners pay one sink once each within the last `spread` seconds."""
    devs = [await w.developer(f"owner-{tag}-{i}") for i in range(owners)]
    sink = sink or (await w.agents(await w.developer(f"sink-{tag}"), 1, f"sink-{tag}"))[0]
    payers = []
    for i in range(n_payers):
        payers += await w.agents(devs[i % owners], 1, f"{tag}{i}")
    tids = [w.store.transfer(p, sink, amount, at=w.now - dt.timedelta(seconds=spread - spread * i / n_payers))
            for i, p in enumerate(payers)]
    return SimpleNamespace(sink=sink, payers=payers, devs=devs, tids=tids)


async def _filler(w, n=25):
    """Older agents, so the frame's newest accounts are a share of it (the calibration reads how old the newest are)."""
    dev = await w.developer("old")
    await w.agents(dev, n, "old", created=w.now - dt.timedelta(days=60))


# ── a pattern is written with its evidence, and the admins are told once ──────────────────────────────────────────

async def test_a_planted_fanin_is_written_with_its_evidence_and_a_high_one_is_told_once(w):
    await _filler(w)
    sw = await _swarm(w, n_payers=60)
    (outcome, error, stats), scanner = await w.cycle()
    assert (outcome, error) == ("ok", None), stats
    key = f"swarm:fanin:{sw.sink}"
    f = await w.finding(key)
    assert f is not None, await w.keys()
    assert (f["detector"], f["detector_version"], f["subject"], f["severity"], f["status"], f["count"], f["source"]) == \
        ("fanin", 1, sw.sink, "high", "open", 60, "swarm")
    ev = f["evidence"] if isinstance(f["evidence"], dict) else __import__("json").loads(f["evidence"])
    assert (ev["payers"], ev["owners"], ev["new_payers"]) == (60, 3, 60)
    assert f["alerted_at"] is not None and [t[0] for t in w.told] == [key]
    scanner._fanin_last.clear()                                        # every window due again: the same pattern found
    (outcome, _e, _s), _ = await w.cycle(scanner)                      # seen again: not told again
    assert outcome == "ok" and [t[0] for t in w.told] == [key]
    assert (await w.finding(key))["status"] == "open"


async def test_control_a_warn_finding_tells_nobody(w):
    await _filler(w)
    sw = await _swarm(w, n_payers=30)
    await w.cycle()
    assert (await w.finding(f"swarm:fanin:{sw.sink}"))["severity"] == "warn"
    assert w.told == []


# ── what never counts ─────────────────────────────────────────────────────────────────────────────────────────────

async def test_canaries_an_excluded_developer_and_the_frames_own_accounts_never_make_a_finding(w):
    from agentvault_registry.routers.admin_health import swarm_exclusions_add, swarm_exclusions_list
    await _filler(w)
    sim = await _swarm(w, tag="sim", owners=3)
    canary_dev = await w.developer("canary")
    canary_sink = (await w.agents(canary_dev, 1, "csink"))[0]
    for i, c in enumerate(await w.agents(canary_dev, 30, "canary", canary=True)):
        w.store.transfer(c, canary_sink, "0.01", at=w.now - dt.timedelta(seconds=30 - i))
    for i in range(40):                                                # the fee collector: a fan-in from every payer
        w.store.transfer(f"did:theprotocol:sbx.test:x{i}", "teg:system:fee_collector", "0.005",
                         at=w.now - dt.timedelta(seconds=20))
    control = await _swarm(w, tag="ctl")
    async with w.maker() as s:
        for d in sim.devs:
            await swarm_exclusions_add(body={"kind": "developer", "value": str(d), "reason": "the simulator"}, db=s,
                                       _admin=ADMIN)
        listed = await swarm_exclusions_list(db=s, _admin=ADMIN)
    assert listed["count"] == 3 and listed["exclusions"][0]["created_by"] == ADMIN.email
    (outcome, _e, stats), _ = await w.cycle()
    assert outcome == "ok", stats
    assert await w.keys() == [f"swarm:fanin:{control.sink}"]
    async with w.engine.connect() as c:
        accounts = {r[0] for r in (await c.execute(text("SELECT payee FROM swarm_flows"))).all()}
    assert "teg:system:fee_collector" not in accounts          # never even kept as a flow


async def test_payments_matched_to_an_a2a_settlement_are_left_out(w):
    from agentvault_registry.models import A2APaymentAuthorization
    await _filler(w)
    sw = await _swarm(w)
    async with w.maker() as s:
        for i, (p, tid) in enumerate(zip(sw.payers, sw.tids)):
            s.add(A2APaymentAuthorization(caller_did=p, target_agent_did=sw.sink, amount=Decimal("0.01"),
                                          token_hash=uuid.uuid4().hex + uuid.uuid4().hex[:32], token_prefix="apt_x",
                                          status="settled", settlement_tx_id=tid,
                                          expires_at=w.now + dt.timedelta(minutes=15)))
        await s.commit()
    (outcome, _e, stats), _ = await w.cycle()
    assert outcome == "ok" and await w.keys() == [], stats
    assert stats["delivered"] == 30


# ── a person's decision stays ─────────────────────────────────────────────────────────────────────────────────────

async def test_a_dismissed_finding_stays_dismissed_until_it_grows(w):
    from agentvault_registry.routers.admin_health import forensics_findings_state
    await _filler(w)
    sw = await _swarm(w)
    _, scanner = await w.cycle()
    key = f"swarm:fanin:{sw.sink}"
    async with w.maker() as s:
        row = await forensics_findings_state(finding_key=key, body={"state": "dismissed", "note": "a payroll run"},
                                             db=s, _admin=ADMIN)
    assert (row["status"], row["note"], row["resolved_by"]) == ("dismissed", "a payroll run", ADMIN.email)
    scanner._fanin_last.clear()
    await w.cycle(scanner)
    assert (await w.finding(key))["status"] == "dismissed"
    more = [p for d in sw.devs for p in await w.agents(d, 2, "more")]
    for p in more:
        w.store.transfer(p, sw.sink, "0.01", at=w.now - dt.timedelta(seconds=5))
    scanner._fanin_last.clear()
    await w.cycle(scanner)
    f = await w.finding(key)
    assert (f["status"], f["count"]) == ("open", 36)


async def test_a_resolved_finding_stays_resolved_for_the_payments_it_was_about(w):
    from agentvault_registry.routers.admin_health import forensics_findings_state
    await _filler(w)
    sw = await _swarm(w)
    _, scanner = await w.cycle()
    key = f"swarm:fanin:{sw.sink}"
    async with w.maker() as s:
        await forensics_findings_state(finding_key=key, body={"state": "resolved"}, db=s, _admin=ADMIN)
    scanner._fanin_last.clear()
    await w.cycle(scanner)
    assert (await w.finding(key))["status"] == "resolved"
    async with w.maker() as s:                     # a later occurrence: the same pattern, every payment after it
        await s.execute(text("UPDATE forensic_findings SET resolved_at = now() - interval '2 hours' WHERE finding_key = :k"),
                        {"k": key})
        await s.commit()
    scanner._fanin_last.clear()
    await w.cycle(scanner)
    assert (await w.finding(key))["status"] == "open"


async def test_the_rail_scanners_findings_keep_a_dismissal_too(w):
    from agentvault_registry.services import forensic_findings as ff
    async with w.maker() as s:
        await ff.upsert(s, key="reg:bridge_locked", source="registry", severity="high", title="t", detail="d", count=2)
        await ff.set_state(s, "reg:bridge_locked", "dismissed", "admin@test.local", None)
        w1 = await ff.upsert(s, key="reg:bridge_locked", source="registry", severity="high", title="t", detail="d", count=2)
        w2 = await ff.upsert(s, key="reg:bridge_locked", source="registry", severity="high", title="t", detail="d", count=3)
        await s.commit()
    assert (w1.status, w2.status, w2.was, w2.opened) == ("dismissed", "open", "dismissed", True)


# ── a leader change, a store that cannot be read ──────────────────────────────────────────────────────────────────

async def test_a_new_leader_reads_on_where_the_last_one_stopped_and_keeps_its_window(w):
    await _filler(w)
    devs = [await w.developer(f"o{i}") for i in range(3)]
    sink = (await w.agents(await w.developer("sink"), 1, "sink"))[0]
    payers = [p for i in range(30) for p in await w.agents(devs[i % 3], 1, f"lc{i}")]
    for i, p in enumerate(payers[:15]):
        w.store.transfer(p, sink, "0.01", at=w.now - dt.timedelta(seconds=40 - i))
    (o1, _e, s1), _ = await w.cycle()
    assert o1 == "ok" and await w.keys() == [] and s1["events_read"] == 15
    # what the cycle cost is recorded beside what it read
    assert isinstance(s1["seconds"], float) and 0 <= s1["seconds"] < 60, s1
    for i, p in enumerate(payers[15:]):
        w.store.transfer(p, sink, "0.01", at=w.now - dt.timedelta(seconds=20 - i / 2))
    w.store.calls.clear()
    (o2, _e, s2), _ = await w.cycle()                 # another worker, a fresh instance: it holds nothing in memory
    assert o2 == "ok" and s2["events_read"] == 15, s2
    first = [c for c in w.store.calls if c["event_type"] == "TokensTransferred"][0]
    assert "since_seq" in first and int(first["since_seq"]) == 1015          # where the last one stopped
    assert (await w.finding(f"swarm:fanin:{sink}"))["count"] == 30


async def test_a_store_that_cannot_be_read_fails_the_cycle_and_the_inbox_says_so(w):
    import httpx
    from agentvault_registry.background_tasks import vitals
    from agentvault_registry.routers.admin_health import forensics_findings
    w.store.raises = httpx.ConnectError("refused")
    (outcome, error, stats), _ = await w.cycle()
    assert outcome == "error" and "the store's export of TokensTransferred: ConnectError" in error, error

    async def state(worker_id):
        return {"last_outcome": "error", "last_error": error} if worker_id == "swarm_scanner" else None
    w.mp.setattr(vitals, "state", state, raising=False)
    async with w.maker() as s:
        body = await forensics_findings(status=None, detector=None, db=s, _admin=ADMIN)
    assert (body["count"], body["swarm_failing"], body["swarm"]["mode"]) == (0, True, "shadow"), body
    assert body["swarm"]["last_error"] == error


async def test_control_a_store_that_answers_makes_a_clean_cycle(w):
    (outcome, error, stats), _ = await w.cycle()
    assert (outcome, error) == ("ok", None), stats


# ── settings, chains, and nothing public moves ────────────────────────────────────────────────────────────────────

async def test_a_saved_settings_version_is_read_by_the_next_cycle_and_a_bad_one_is_refused(w):
    from agentvault_registry.routers.admin_health import swarm_config_get, swarm_config_put
    await _filler(w)
    sw = await _swarm(w)
    async with w.maker() as s:
        with pytest.raises(HTTPException) as e:
            await swarm_config_put(body={"changes": {"fanin": {"min_payer": 40}}}, db=s, _admin=ADMIN)
        assert e.value.status_code == 422
        saved = await swarm_config_put(body={"changes": {"fanin": {"min_payers": 40}}, "note": "tuning"}, db=s,
                                       _admin=ADMIN)
    assert saved["version"] == 1 and saved["config"]["fanin"]["min_payers"] == 40
    (outcome, _e, stats), _ = await w.cycle()
    assert outcome == "ok" and stats["config_version"] == 1 and await w.keys() == []
    async with w.maker() as s:
        await swarm_config_put(body={"changes": {}, "note": "back to the defaults"}, db=s, _admin=ADMIN)
        cfg = await swarm_config_get(db=s, _admin=ADMIN)
    assert cfg["version"] == 2 and cfg["calibration"]["small_amount"] == "0.010000000000000000"
    await w.cycle()
    assert await w.keys() == [f"swarm:fanin:{sw.sink}"]


async def test_a_fast_chain_ending_in_an_fx_swap_is_a_peel_finding(w):
    await _filler(w)
    dev = await w.developer("chain")
    c = await w.agents(dev, 4, "chain")
    w.store.transfer(c[0], c[1], "500", at=w.now - dt.timedelta(seconds=80))
    w.store.transfer(c[1], c[2], "490", at=w.now - dt.timedelta(seconds=60))
    w.store.transfer(c[2], c[3], "480", at=w.now - dt.timedelta(seconds=40))
    w.store.fx(c[3], "did:theprotocol:sandbox-b.test:far", "470", at=w.now - dt.timedelta(seconds=20))
    (outcome, _e, stats), _ = await w.cycle()
    assert outcome == "ok", stats
    f = await w.finding(f"swarm:peel:{c[0]}")
    assert f is not None and (f["detector"], f["count"]) == ("peel", 4), await w.keys()


async def test_writing_findings_moves_no_public_health_count(w):
    from agentvault_registry.routers.registry_health import _build_reputation_graph
    await _filler(w)
    await _swarm(w, n_payers=60)
    async with w.maker() as s:
        before = await _build_reputation_graph(s, None)
        flags_before = (await s.execute(text("SELECT count(*) FROM auditor_flag_logs"))).scalar()
    await w.cycle()
    assert len(await w.keys()) == 1
    async with w.maker() as s:
        after = await _build_reputation_graph(s, None)
        flags_after = (await s.execute(text("SELECT count(*) FROM auditor_flag_logs"))).scalar()
    assert before == after and flags_before == flags_after == 0


async def test_the_scanner_off_reads_nothing(w, monkeypatch):
    from agentvault_registry.background_tasks import swarm_scanner as ss
    monkeypatch.setenv("SWARM_SCANNER_MODE", "enforce")      # not a mode it knows: off
    assert ss.scanner_mode() == "off" and not ss.SwarmScanner()._should_run()
    monkeypatch.setenv("SWARM_SCANNER_MODE", "shadow")
    assert ss.SwarmScanner()._should_run()
