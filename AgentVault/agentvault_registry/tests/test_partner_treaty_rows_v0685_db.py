"""V0685 85-B3: the rows of a partner root a treaty's sever finds, and no path that revives a row a sever ended (a REAL
Postgres).

  - the approve and the finalize of a frame of a partner root, and the licence cycle that judges a row on the partner
    path, record the root on the row (partner_root, migration 0319); the first root recorded is kept;
  - a sever ends every row recorded under its root, whatever the row's type and verdict now read; a row recorded under
    another root is never severed with it, whatever its card names; a partner row it cannot attribute to any root is
    named in its report and left as it is, so the issuer binding stays on;
  - a row a sever ended (its reason, or a sever's report naming it) is never revived: the approve and the finalize refuse
    it without a live opt-in, whatever the licence mode, and adopt it as a partner row through the partner path with
    one; the reactivate route, an admission's completion, the URL self-heal, the sandbox keeper and the legacy sandbox
    bootstrap leave it as it is (each control shows the path still revives any other row);
  - migration 0319 adds the column twice without harm, and its downgrade keeps it.

RED on f27432be1: there is no partner_root, the sever finds rows only by their type, verdict, list or card, and the
approve, the finalize, the self-heal (by a report), the keeper and the bootstrap revive a severed row."""
from __future__ import annotations

import datetime as dt
import os
import time
import uuid
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.core import mtls_auth as ma  # noqa: E402
from agentvault_registry.services import federation_licence as fl  # noqa: E402
from tests._doubles import StrictEmitter  # noqa: E402
from tests.test_federation_partner_roots_v0685_db import (  # noqa: E402,F401  (frame, genesis, mk and rail are fixtures)
    BFTD, BTD, GTD, _approve, _call, _card, _finalize, _invitation, _item, _list, _migration_runner,
    _no_spire_no_events, _peer_row, _rows, _treaty, frame, genesis, mk, rail)
from tests.test_partner_treaty_v0685_db import (  # noqa: E402,F401  (two is a fixture)
    QTD, _opt_in, _peer, _row, _step, two)

try:
    from agentvault_registry.services import partner_treaty as pt
except ImportError:   # RED before 85-B3: there is no such module
    pt = None

UTC = dt.timezone.utc
REC = "precorded.example.net"     # a frame recorded under B whose type, verdict, list entry and card no longer say so
QREC = "qrecorded.example.com"    # a frame recorded under Q whose card names B
LOOSE = "loose.example.org"       # a partner row no root's list, card or record names


def _pt():
    assert pt is not None, "there is no services/partner_treaty"
    return pt


def _now():
    return dt.datetime.now(UTC)


async def _rec(db, name, td, *, root, peer_type="frame", status="ACTIVE", verdict=None, card=None, reason=None):
    """A peer row this frame recorded under the partner root `root`."""
    r = models.PeerRegistry(owner_developer_id=1, name=name, base_url=f"https://{td}:8443",
                            admin_contact_email="ops@example.org", status=status, discovery_auth_info={},
                            peer_type=peer_type, trust_domain=td, cached_registry_card=card, licence_state=verdict,
                            deactivated_reason=reason, partner_root=root)
    db.add(r)
    await db.flush()
    return r


async def _sever_b(two):
    async with two.mk() as db:
        await fl.withdraw_partner(db, trust_domain=BTD, by=1, reason="the treaty ends", emergency=True)
        await db.commit()
    async with two.mk() as db:
        out = await _step(db, two)
        await db.commit()
    return out


# ------------------------------------------------------------------------------------------------ the root on the row
def _b_list(r):
    return _list(r.b, BTD, [_item(r.bframe)])[0]


async def test_the_approve_and_the_finalize_record_the_root_on_the_partner_row(rail):
    await _treaty(rail)
    inv_id, _ = await _invitation(rail, certificate=rail.bframe, root_list=_b_list(rail))
    r = await _approve(rail, inv_id)
    assert r.status_code == 200, r.text
    (row,) = await _rows(rail)
    assert (row.peer_type, row.partner_root) == (fl.PARTNER, BTD)
    async with rail.mk() as db:
        await db.execute(text("DELETE FROM frame_invitations"))
        await db.execute(text("DELETE FROM peer_registries"))
        await db.commit()
    inv_id, nonce = await _invitation(rail, sent=True)
    r = await _finalize(rail, inv_id, nonce, root_list=_b_list(rail))
    assert r.status_code == 200, r.text
    (row,) = await _rows(rail)
    assert (row.peer_type, row.partner_root) == (fl.PARTNER, BTD)


async def test_the_cycle_records_the_root_of_a_row_it_judges_on_the_partner_path_and_keeps_the_first(frame,
                                                                                                    monkeypatch):
    from tests.test_federation_partner_roots_v0685_db import _partner_item
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "enforce")
    t = int(time.time())
    answers = {fl.FED_LIST_PATH: _list(frame.a, GTD, [_partner_item(frame.pcert, frame.terms)], at=t - 30)[0],
               fl.ROOT_LIST_PATH: _list(frame.b, BTD, [_item(frame.bframe)], at=t - 20)[0]}

    async def fetch_json(peer, path):
        if path == fl.FED_LIST_PATH and peer.name == "Genesis" or path == fl.ROOT_LIST_PATH:
            return 200, {"jws": answers[path]}
        return 404, {}
    lic = {"certificate": frame.bframe, "chain": [frame.broot], "hash": fl.licence_hash(frame.bframe)}
    await _peer_row(frame.mk, "Genesis", GTD, f"https://{GTD}:8443", peer_type="frame")
    await _peer_row(frame.mk, "Partner Frame", BFTD, f"https://{BFTD}:8443", peer_type="frame",
                    cached={"federation": {"licence": lic}})
    async with frame.mk() as db:
        await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash=fl.licence_hash(frame.broot), by=1)
        await db.commit()

    async def cycle():
        async with frame.mk() as db:
            peers = (await db.execute(select(models.PeerRegistry).order_by(models.PeerRegistry.id))).scalars().all()
            await fl.refresh_frame_cycle(db, peers=peers, fetch_json=fetch_json)
            await db.commit()
        async with frame.mk() as db:
            return (await db.execute(select(models.PeerRegistry).where(
                models.PeerRegistry.name == "Partner Frame"))).scalar_one()
    row = await cycle()                            # the first cycle keeps this network's list; the second judges with it
    row = await cycle()
    assert (row.peer_type, row.licence_state, row.partner_root) == (fl.PARTNER, fl.PARTNER, BTD), row.licence_reason
    async with frame.mk() as db:
        await db.execute(text("UPDATE peer_registries SET partner_root = 'first.example.net' WHERE name = 'Partner Frame'"))
        await db.commit()
    row = await cycle()
    assert row.partner_root == "first.example.net", "a cycle replaced the root recorded first"


# ------------------------------------------------------------------------------------------------ the sever's rows
async def test_a_sever_ends_every_row_recorded_under_its_root_whatever_its_type_and_verdict_now(two, monkeypatch):
    m = _pt()
    calls = _no_spire_no_events(monkeypatch)
    async with two.mk() as db:
        rec_id = (await _rec(db, "Recorded Frame", REC, root=BTD, verdict="licensed")).id
        await db.commit()
    out = await _sever_b(two)
    assert REC in out[BTD]["stop"], out
    assert ("spire", REC) in calls
    async with two.mk() as db:
        r = await _peer(db, rec_id)
        assert (r.status, r.deactivated_reason, r.licence_state, r.peer_type, r.partner_root) == \
            ("INACTIVE", m.SEVER_DEACTIVATION_REASON, "revoked", "frame", BTD)
        rep = (await _opt_in(db, BTD)).sever_report
        assert rec_id in rep["rows"] and REC in rep["trust_domains"]


async def test_a_row_recorded_under_another_root_is_never_severed_with_this_one_whatever_its_card_names(two,
                                                                                                         monkeypatch):
    m = _pt()
    calls = _no_spire_no_events(monkeypatch)
    async with two.mk() as db:
        q_id = (await _rec(db, "Quartz Recorded", QREC, root=QTD, peer_type=fl.PARTNER, verdict=fl.PARTNER,
                           card=_card("Quartz Recorded", QREC, BTD))).id
        await db.commit()
    out = await _sever_b(two)
    assert QREC not in out[BTD]["stop"] and ("spire", QREC) not in calls, (out, calls)
    async with two.mk() as db:
        r = await _peer(db, q_id)
        assert (r.status, r.licence_state, r.deactivated_reason) == ("ACTIVE", fl.PARTNER, None)
        rep = (await _opt_in(db, BTD)).sever_report
        assert q_id not in rep["rows"] and q_id not in (rep["unattributed"] or [])
        roots = await fl.partner_root_domains(db)
        assert q_id in [x.id for x in await m.rows_of_root(db, QTD, roots)]
        assert q_id not in [x.id for x in await m.rows_of_root(db, BTD, roots)]


async def test_a_partner_row_the_sever_cannot_attribute_is_named_and_left_as_it_is_so_the_binding_stays_on(two,
                                                                                                             monkeypatch):
    calls = _no_spire_no_events(monkeypatch)
    async with two.mk() as db:
        loose_id = (await _row(db, "Loose Partner", LOOSE, verdict=fl.PARTNER)).id
        await db.commit()
    out = await _sever_b(two)
    assert LOOSE not in out[BTD]["stop"] and ("spire", LOOSE) not in calls
    async with two.mk() as db:
        rep = (await _opt_in(db, BTD)).sever_report
        assert rep["unattributed"] == [loose_id], rep
        assert two.ids["q_frame"] not in rep["unattributed"] and two.ids["own"] not in rep["unattributed"]
        rows = (await db.execute(select(models.PeerRegistry))).scalars().all()
        r = next(x for x in rows if x.id == loose_id)
        assert (r.status, r.peer_type, r.licence_state) == ("ACTIVE", fl.PARTNER, fl.PARTNER)
        assert LOOSE in ma.partner_binding_domains_from_peer_rows(
            [(x.peer_type, x.status, x.trust_domain, x.licence_state) for x in rows])


# ------------------------------------------------------------------------------------------------ no revival
async def _severed_row(mk, *, by_report=False, name="Partner Frame", td=BFTD, peer_type=fl.PARTNER, broot=None):
    """A row a sever ended: its reason reads partner_severed, or (by_report) it kept its own reason and the severed
    opt-in's report names it."""
    async with mk() as db:
        r = await _rec(db, name, td, root=BTD, peer_type=peer_type, status="INACTIVE", verdict="revoked",
                       reason=("admin_deactivated" if by_report else "partner_severed"))
        if broot is not None or by_report:
            o = await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash=fl.licence_hash(broot or "x"), by=1)
            o.withdrawn_at = o.severed_at = _now()
            o.withdrawn_reason = o.sever_reason = "the treaty ends"
            o.sever_report = {"rows": [r.id]}
        await db.commit()
        return r.id


@pytest.mark.parametrize("mode", ["observe", "off"])
async def test_the_approve_never_revives_a_severed_row_without_a_live_opt_in(rail, monkeypatch, mode):
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", mode)
    await _treaty(rail, opt_in=False)
    rid = await _severed_row(rail.mk, broot=rail.broot)
    inv_id, _ = await _invitation(rail, certificate=rail.bframe, root_list=_b_list(rail))
    r = await _approve(rail, inv_id)
    assert r.status_code == 409 and "severed treaty" in r.text, r.text
    assert rail.calls.imported == [] and rail.calls.order == []
    (row,) = await _rows(rail)
    assert (row.id, row.status, row.deactivated_reason, row.peer_type) == (rid, "INACTIVE", "partner_severed", fl.PARTNER)
    async with rail.mk() as db:
        assert (await db.get(models.FrameInvitation, inv_id)).status == "pending"


async def test_the_approve_adopts_a_severed_row_as_a_partner_row_through_the_partner_path_with_a_live_opt_in(rail):
    await _treaty(rail, opt_in=False)
    rid = await _severed_row(rail.mk, broot=rail.broot)
    async with rail.mk() as db:                    # the treaty entered again
        await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash=fl.licence_hash(rail.broot), by=1)
        await db.commit()
    inv_id, _ = await _invitation(rail, certificate=rail.bframe, root_list=_b_list(rail))
    r = await _approve(rail, inv_id)
    assert r.status_code == 200, r.text
    (row,) = await _rows(rail)
    assert (row.id, row.status, row.deactivated_reason, row.peer_type, row.licence_state, row.partner_root) == \
        (rid, "ACTIVE", None, fl.PARTNER, fl.PARTNER, BTD)
    assert rail.calls.imported == [BFTD]


@pytest.mark.parametrize("mode", ["observe", "off"])
async def test_the_finalize_never_revives_a_severed_row_without_a_live_opt_in(rail, monkeypatch, mode):
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", mode)
    await _treaty(rail, opt_in=False)
    rid = await _severed_row(rail.mk, by_report=True, broot=rail.broot)
    inv_id, nonce = await _invitation(rail, sent=True)
    r = await _finalize(rail, inv_id, nonce, root_list=_b_list(rail))
    assert r.status_code == 409 and "severed treaty" in r.text, r.text
    assert rail.calls.imported == []
    (row,) = await _rows(rail)
    assert (row.id, row.status, row.deactivated_reason) == (rid, "INACTIVE", "admin_deactivated")


async def test_the_reactivate_route_refuses_a_severed_row_and_reactivates_another(genesis, monkeypatch):
    from agentvault_registry.background_tasks import reactor_helpers
    from agentvault_registry.routers import admin_federation as af
    from fastapi import HTTPException
    teg = []

    async def _teg(db, name, source_label=None):
        teg.append(name)
    monkeypatch.setattr(reactor_helpers, "register_peer_partner_on_teg", _teg)
    monkeypatch.setattr("agentvault_registry.event_emitter.get_event_emitter", lambda: StrictEmitter())
    by_reason = await _severed_row(genesis.mk)
    by_report = await _severed_row(genesis.mk, by_report=True, name="Partner Frame Two", td="pframe-two.example.net")
    async with genesis.mk() as db:
        other = (await _rec(db, "Plain Frame", "plain.example.org", root=None, status="INACTIVE",
                            reason="admin_deactivated")).id
        await db.commit()
    admin = SimpleNamespace(id=1, email="admin@example.org")
    for rid in (by_reason, by_report):
        async with genesis.mk() as db:
            with pytest.raises(HTTPException) as exc:
                await af.reactivate_peer_registry(peer_id=rid, db=db, current_admin=admin)
            assert exc.value.status_code == 409 and "severed treaty" in exc.value.detail
    async with genesis.mk() as db:
        out = await af.reactivate_peer_registry(peer_id=other, db=db, current_admin=admin)
        assert out.status == "ACTIVE"
    async with genesis.mk() as db:
        assert [(await _peer(db, i)).status for i in (by_reason, by_report)] == ["INACTIVE", "INACTIVE"]
    assert teg == ["Plain Frame"]


async def test_an_admissions_completion_never_revives_a_severed_row(genesis, monkeypatch):
    from agentvault_registry import event_emitter
    from agentvault_registry.routers import federation_admission as fa
    from fastapi import HTTPException
    em = StrictEmitter()
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: em)
    severed = await _severed_row(genesis.mk, by_report=True)
    async with genesis.mk() as db:
        other = (await _rec(db, "Admitted", "admitted.example.org", root=None, status="PENDING_APPROVAL")).id
        ids = {}
        for rid in (severed, other):
            c = models.FederatedRegistryCompliance(peer_registry_id=rid, policy_json={}, policy_hash="ab" * 32,
                                                   federation_status="pending")
            db.add(c)
            await db.flush()
            ids[rid] = str(c.id)
        await db.commit()
    admin = SimpleNamespace(id=1, email="admin@example.org")
    async with genesis.mk() as db:
        with pytest.raises(HTTPException) as exc:
            await fa.complete_admission(ids[severed], db=db, admin=admin)
        assert exc.value.status_code == 409 and "severed treaty" in exc.value.detail
    async with genesis.mk() as db:
        await fa.complete_admission(ids[other], db=db, admin=admin)
    async with genesis.mk() as db:
        assert ((await _peer(db, severed)).status, (await _peer(db, other)).status) == ("INACTIVE", "ACTIVE")
    em.assert_received("RegistryFederated", via="emit_event")
    assert [r["aggregate_id"] for r in em.of_type("RegistryFederated")] == [str(other)]


async def test_the_url_self_heal_never_revives_a_row_a_severs_report_names(genesis, monkeypatch):
    from agentvault_registry.background_tasks import reactor_peer_url_self_heal as rh

    async def _probe(cert_config, candidate):
        return (candidate, 200, None)
    monkeypatch.setattr(rh, "AsyncSessionLocal", genesis.mk)
    monkeypatch.setattr(rh, "_candidate_urls_for_peer", lambda peer: [peer.base_url])
    monkeypatch.setattr(rh, "svid_client", SimpleNamespace(get_client_cert_config=lambda **kw: {"verify": False}))
    monkeypatch.setattr(rh, "_probe_one", _probe)
    severed = await _severed_row(genesis.mk, by_report=True, peer_type="discovered")
    async with genesis.mk() as db:
        other = (await _rec(db, "Seen", "seen.example.org", root=None, peer_type="discovered", status="INACTIVE",
                            reason="admin_deactivated")).id
        await db.commit()
    reactor = rh.PeerUrlSelfHealReactor()
    for rid in (severed, other):
        await reactor.handle_event({"drift_type": "peer_url_misconfigured", "peer_id": rid})
    async with genesis.mk() as db:
        assert ((await _peer(db, severed)).status, (await _peer(db, other)).status) == ("INACTIVE", "ACTIVE")


async def test_the_sandbox_keeper_never_flips_a_severed_row_back(genesis, monkeypatch):
    from contextlib import asynccontextmanager
    from agentvault_registry.background_tasks import peer_activation_keeper as pk

    @asynccontextmanager
    async def ctx():
        async with genesis.mk() as s:
            yield s
    monkeypatch.setattr(pk, "get_db_context", ctx)
    monkeypatch.setenv("REGISTRY_NAME", "sandboxalpha")   # it keeps Registry-Test, Registry-Test-B and sandboxdelta
    by_reason = await _severed_row(genesis.mk, name="Registry-Test-B", td="sandbox-b.example.test")
    by_report = await _severed_row(genesis.mk, by_report=True, name="sandboxdelta", td="sandbox-d.example.test",
                                   peer_type="operator")
    async with genesis.mk() as db:
        other = (await _rec(db, "Registry-Test", "sandbox-a.example.test", root=None, status="INACTIVE",
                            reason="admin_deactivated")).id
        await db.commit()
    await pk.PeerActivationKeeper()._cycle_once()
    async with genesis.mk() as db:
        assert [(await _peer(db, i)).status for i in (by_reason, by_report, other)] == ["INACTIVE", "INACTIVE", "ACTIVE"]


@pytest.mark.parametrize("severed", [True, False])
async def test_the_legacy_sandbox_bootstrap_never_revives_a_severed_row_or_its_invitation(genesis, severed):
    from agentvault_registry import sandbox_bootstrap as sb
    td = "sandbox-b.example.test"
    ctx = {"peer_name": "Registry-Test-B", "peer_td": td, "peer_bundle_endpoint": f"https://{td}:8443",
           "peer_base_url": "http://registry-test-b:8000", "peer_es_url": "http://es-b:8000"}
    if severed:
        rid = await _severed_row(genesis.mk, by_report=True, name="Registry-Test-B", td=td)
    else:
        async with genesis.mk() as db:
            rid = (await _rec(db, "Registry-Test-B", td, root=None, status="INACTIVE", reason="admin_deactivated")).id
            await db.commit()
    async with genesis.mk() as db:
        db.add(models.FrameInvitation(id="inv-" + uuid.uuid4().hex[:12], initiator_trust_domain=td,
                                      initiator_bundle_endpoint_url=f"https://{td}:8443", initiator_name=td,
                                      initiator_federation_endpoint_url=f"https://{td}:8443",
                                      initiator_contact_email="ops@example.net", initiator_nonce=uuid.uuid4().hex,
                                      status="revoked", peer_registry_id=rid))
        await db.commit()
    async with genesis.mk() as db:
        got = await sb._seed_peer_registry_row(db, ctx, 1)
        if got is not None:
            await sb._seed_frame_invitation_row(db, ctx, 1, got)
        await db.commit()
    async with genesis.mk() as db:
        row = await _peer(db, rid)
        inv = (await db.execute(select(models.FrameInvitation))).scalar_one()
    if severed:
        assert (got, row.status, row.peer_type, inv.status) == (None, "INACTIVE", fl.PARTNER, "revoked")
    else:
        assert (got, row.status, row.peer_type, inv.status) == (rid, "ACTIVE", "frame", "completed")


# ------------------------------------------------------------------------------------------------ the migration
async def test_migration_0319_adds_the_root_column_twice_without_harm_and_its_downgrade_keeps_it(mk):
    import importlib.util
    import pathlib
    path = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0319_peer_partner_root.py"
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert (mig.revision, mig.down_revision) == ("0319_peer_partner_root", "0318_partner_treaty_states")
    engine = create_async_engine(URL)
    try:
        async with engine.begin() as c:            # the schema of the image before this one
            await c.execute(text("ALTER TABLE peer_registries DROP COLUMN partner_root"))
        for _ in range(2):
            async with engine.begin() as c:
                await c.run_sync(_migration_runner("0319_peer_partner_root", "upgrade"))
        async with engine.begin() as c:
            await c.run_sync(_migration_runner("0319_peer_partner_root", "downgrade"))   # keeps the column
        async with engine.connect() as c:
            dtype = (await c.execute(text(
                "SELECT data_type FROM information_schema.columns WHERE table_schema = 'public' "
                "AND table_name = 'peer_registries' AND column_name = 'partner_root'"))).scalar()
    finally:
        await engine.dispose()
    assert dtype == "character varying"
    async with mk() as db:                         # the rows the code writes fit the migrated table
        rid = (await _rec(db, "Recorded Frame", REC, root=BTD)).id
        await db.commit()
    async with mk() as db:
        assert (await _peer(db, rid)).partner_root == BTD
