"""V0680 80-PD (order gwo_b1620bccdbe4b308f7d88b2a): one real drift cycle (license_drift_monitor.run_once) on a REAL PostgreSQL, Nila's shape.

Nila's peer table on 2026-11-29: EU and ASIA as frames (synced), EU's operator amsterdam as a discovered row (reached through EU's
export), and two discovered rows for Rosa, a frame Nila does not federate with ('rosa' and 'Rosa Regulator', never synced). Added for
points 1 and 3: an operator row of Nila's own trust domain the provisioner wrote two minutes ago (its first sync not yet run), and one
written two hours ago whose URL lacks the mTLS port (never synced). Every row, the ORM, both federation_sync predicates and the licence
gate are real; SPIRE (frame drift, not under test) and the operator-network docker check are stubbed out.
  * the cycle emits peer_url_misconfigured for the broken operator row, and only for it;
  * it emits nothing for the two Rosa rows (no federation with rosa: the worker never dials them) nor for the fresh row (grace period).
RED before: the cycle emitted for the two Rosa rows and the fresh row as well. Skipped unless ORGS_TEST_DB names a throwaway database it
may WIPE.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import os
import uuid

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402

NILA_TD = "nila.theprotocol.cloud"


@pytest.fixture
async def cycle(monkeypatch):
    from agentvault_registry.background_tasks import license_drift_monitor as ldm
    from agentvault_registry.services import frame_trust_manager as ftm
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    now = dt.datetime.now(dt.timezone.utc)
    ids = {}
    async with mk() as db:
        db.add(models.Developer(id=1, name="admin", email="admin@example.org", hashed_password="x", handle="admin", is_verified=True,
                                is_admin=True))
        await db.flush()
        # the cycle's licence self-gate reads "any licence row?"; Nila's frame licence for EU stands in
        db.add(models.FederationLicense(id=str(uuid.uuid4()), operator_name="eu", operator_did="spiffe://eu.theprotocol.cloud",
                                        license_key_hash="h" * 64, license_key_prefix="fl_test", status="active",
                                        issued_at=now - dt.timedelta(days=1)))
        rows = [
            ("eu", "frame", "eu.theprotocol.cloud", now - dt.timedelta(hours=9), now - dt.timedelta(seconds=20)),
            ("asia", "frame", "asia.theprotocol.cloud", now - dt.timedelta(hours=9), now - dt.timedelta(seconds=20)),
            ("amsterdam", "discovered", "eu.theprotocol.cloud", now - dt.timedelta(hours=9), None),
            ("rosa", "discovered", "rosa.theprotocol.cloud", now - dt.timedelta(hours=9), None),
            ("Rosa Regulator", "discovered", "rosa.theprotocol.cloud", now - dt.timedelta(hours=9), None),
            ("op-fresh", "cloud_operator", NILA_TD, now - dt.timedelta(minutes=2), None),
            ("op-broken", "cloud_operator", NILA_TD, now - dt.timedelta(hours=2), None),
        ]
        for name, ptype, td, born, synced in rows:
            slug = name.lower().replace(" ", "-")
            url = (f"https://{slug}.nila.theprotocol.cloud" if name == "op-broken"            # the mTLS federation port missing
                   else f"https://{slug}.theprotocol.cloud:8443")
            r = models.PeerRegistry(owner_developer_id=1, name=name, base_url=url, admin_contact_email="ops@example.org",
                                    status="ACTIVE", discovery_auth_info={}, peer_type=ptype, trust_domain=td,
                                    registered_at=born, last_synced_at=synced)
            db.add(r)
            await db.flush()
            ids[name] = r.id
        await db.commit()

    @contextlib.asynccontextmanager
    async def _ctx():
        async with mk() as s:
            yield s

    from tests._doubles import StrictEmitter
    emitter = StrictEmitter()          # the strict double: the drift event's emit call is bound to EventEmitter.emit's own signature

    async def _no_topology():
        return []

    def _no_spire():
        raise RuntimeError("no SPIRE in this test: frame drift is not under test")

    monkeypatch.setattr(ldm, "get_db_context", _ctx)
    monkeypatch.setattr(ldm, "get_event_emitter", lambda: emitter)
    monkeypatch.setattr(ldm, "_check_operator_network_topology", _no_topology)
    monkeypatch.setattr(ftm, "get_frame_trust_manager", _no_spire)
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", NILA_TD)
    yield ldm, emitter, ids
    await engine.dispose()


def _url_drifts(emitter):
    out = set()
    for kw in emitter.received:
        payload = kw.get("data") or {}
        if isinstance(payload, dict) and payload.get("drift_type") == "peer_url_misconfigured":
            out.add(payload.get("peer_id"))
    return out


async def test_one_cycle_reports_the_broken_operator_and_nothing_else(cycle):
    ldm, emitter, ids = cycle
    total, counts = await ldm.run_once()
    emitter.assert_received("FederationStateDriftDetected")
    assert _url_drifts(emitter) == {ids["op-broken"]}, (_url_drifts(emitter), ids)
    assert counts["peer_url_misconfigured"] == 1, counts


async def test_without_the_grace_period_the_fresh_row_is_judged_too(cycle, monkeypatch):
    """The control for point 1: the same table with no grace period reports the fresh operator row as well; the Rosa rows stay quiet."""
    ldm, emitter, ids = cycle
    monkeypatch.setattr(ldm, "PEER_DRIFT_GRACE_SECONDS", 0)
    await ldm.run_once()
    assert _url_drifts(emitter) == {ids["op-broken"], ids["op-fresh"]}, (_url_drifts(emitter), ids)
