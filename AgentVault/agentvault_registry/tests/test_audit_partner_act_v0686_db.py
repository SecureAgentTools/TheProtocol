"""V0686 86-AG on a REAL Postgres: an audit grant across a treaty, from its issue to the sever that ends it.

  - the stamp {home_root, host_root, treaty, governing_policy} is named from this network's own certificates (the hash of its partner certificate
    for the auditor's root) and written on the grant and on each read's row; a grant whose treaty cannot be named is refused and nothing is written;
  - a draining treaty opens no new grant (`treaty_draining`) and the open ones read on; the audit switch off refuses a new one as before;
  - the sever revokes every live grant to a frame of that root in its own transaction, with the treaty's reason and its own time, counts them in its
    report, composes the notices the audited side is owed for an organization and for a person, and leaves a grant to an auditor of this network and
    a grant under another root alone; a read under a revoked grant is refused;
  - a grant written in the very moment of the sever (two sessions, both orders) is not left live: the share lock makes the sever wait for the
    grant, or the grant see the row no longer ACTIVE; the step for a severed treaty revokes again until none is left;
  - the compliance reading calls a partner grant ok while the treaty serves it and paused (nothing revoked) when the switch is off;
  - migration 0323 adds both columns twice without harm and its downgrade keeps them;
  - the independent read's findings: a row of the partner's trust domain that is no partner row is refused at issue; the cross_root columns hold
    SQL NULL (not JSON null) for a grant and a read that cross no root; a grant stored with its home written another way is still counted and
    revoked; a person ending a grant after the sever revoked it changes nothing and sends nothing; the partner homes list leaves out a row that
    is no partner and a card name that is one of ours; a withdrawal opens no new grant before the licence cycle copies it to the peer rows.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
RED on the base: no cross_root, no stamp, every partner auditor refused, a sever that revokes nothing."""
from __future__ import annotations

import asyncio
import datetime as dt
import os
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import audit_grants as ag  # noqa: E402
from agentvault_registry.services import federation_licence as fl  # noqa: E402
from agentvault_registry.services import partner_treaty as pt  # noqa: E402
from agentvault_registry.services import treaty_stamp  # noqa: E402
from tests.test_federation_partner_roots_v0685_db import (  # noqa: E402,F401  (frame, genesis and mk are fixtures)
    BTD, GTD, _card, _migration_runner, _no_spire_no_events, frame, genesis, mk)
from tests.test_partner_treaty_v0685_db import (  # noqa: E402,F401  (two is a fixture)
    QTD, _opt_in, _step, two)

UTC = dt.timezone.utc
AUD = "aud.example.net"          # a frame of the partner root B, the auditor's home
QAUD = "qaud.example.com"        # a frame of the partner root Q
SWITCH = "TREATY_AUDIT_GRANTS_MODE"
ORG = "org-audited"
REASON = f"the treaty with {BTD} is severed"


def _now():
    return dt.datetime.now(UTC)


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.setenv("AUDIT_GRANTS_MODE", "on")
    monkeypatch.setenv(SWITCH, "on")
    sent = []
    monkeypatch.setattr(ag, "_notice", lambda type_key, ids, **kw: sent.append((type_key, sorted(ids), kw.get("title"), kw.get("message"))))
    return sent


async def _aud(db, *, name="Aud Frame", td=AUD, root=BTD, verdict=fl.PARTNER, peer_type=fl.PARTNER):
    r = models.PeerRegistry(owner_developer_id=1, name=name, base_url=f"https://{td}:8443", admin_contact_email="ops@example.org",
                            status="ACTIVE", discovery_auth_info={}, peer_type=peer_type, trust_domain=td, licence_state=verdict,
                            partner_root=root, cached_registry_card=_card(name, td, root), card_signature_verified=True,
                            licence_checked_at=_now())
    db.add(r)
    await db.flush()
    return r


async def _people(db):
    db.add(models.Developer(id=2, name="member", email="member@example.org", hashed_password="x", handle="member", is_verified=True))
    await db.flush()
    db.add(models.Organization(id=ORG, name="Audited", slug="audited", owner_id=1, is_active=True, settings={}))
    await db.flush()
    for i, role in ((1, "owner"), (2, "member")):
        db.add(models.OrganizationMember(id=f"om-{i}", organization_id=ORG, developer_id=i, role=role, is_active=True))
    await db.flush()


def _actor():
    return SimpleNamespace(id=1, name="admin", is_admin=True)


async def _issue(db, name="Aud Frame", ident="auditor-1", scope="developer", **extra):
    body = {"scope_kind": scope, "grantee_remote_registry": name, "grantee_remote_identity": ident, "purpose": "the review",
            "expires_in_days": 7, **extra}
    if scope == "organization":
        body["scope_ref"] = ORG
    return await ag.issue(db, _actor(), body)


async def _grant(db, gid):
    return (await db.execute(select(models.AuditGrant).where(models.AuditGrant.id == gid))).scalar_one()


def _stamp(two, root=BTD):
    cert = two.pcert_b if root == BTD else two.pcert_q
    return {"home_root": root, "host_root": GTD, "treaty": fl.licence_hash(cert), "governing_policy": "host_frame"}


# --- the stamp ---------------------------------------------------------------------------------------------------------

async def test_the_stamp_names_the_hosting_root_the_homes_root_and_this_networks_certificate_for_it(two):
    async with two.mk() as db:
        aud, qaud = await _aud(db), await _aud(db, name="Q Aud", td=QAUD, root=QTD)
        assert await treaty_stamp.for_partner_frame(db, aud) == _stamp(two)
        assert await treaty_stamp.for_partner_frame(db, qaud) == _stamp(two, QTD)
        assert _stamp(two)["treaty"] != _stamp(two, QTD)["treaty"]


async def test_a_row_naming_no_partner_root_cannot_be_stamped(two):
    async with two.mk() as db:
        aud = await _aud(db, root=None)
        aud.cached_registry_card = _card("Aud Frame", AUD, "unknown-network.example.net")
        with pytest.raises(treaty_stamp.StampRefusal) as e:
            await treaty_stamp.for_partner_frame(db, aud)
        assert "no partner root" in e.value.reason
        aud.partner_root = "unlisted.example.net"
        with pytest.raises(treaty_stamp.StampRefusal):
            await treaty_stamp.for_partner_frame(db, aud)


async def test_a_grant_to_a_partner_auditor_carries_the_stamp_and_so_does_each_read_of_it(two):
    async with two.mk() as db:
        await _aud(db)
        out = await _issue(db)
        assert out["cross_root"] == _stamp(two) and out["other_network"] == BTD and out["paused"] is False
        grant = await _grant(db, out["id"])
        assert grant.cross_root == _stamp(two) and grant.grantee_remote_trust_domain == AUD
        await ag._log_read(db, grant, "account", "/api/v1/federation/audit-read x", {}, 1, None, "auditor-1@Aud Frame", answer_sha256="a" * 64)
        read = (await db.execute(select(models.AuditGrantRead).where(models.AuditGrantRead.grant_id == grant.id))).scalar_one()
        assert read.cross_root == _stamp(two)


async def test_a_grant_to_an_auditor_of_this_network_has_no_stamp(two):
    async with two.mk() as db:
        out = await _issue(db, name="Frame Two", ident="ctl-1")
        assert "cross_root" not in out and (await _grant(db, out["id"])).cross_root is None
        grant = await _grant(db, out["id"])
        await ag._log_read(db, grant, "account", "e", {}, 1, None, "ctl-1@Frame Two", answer_sha256="b" * 64)
        read = (await db.execute(select(models.AuditGrantRead).where(models.AuditGrantRead.grant_id == grant.id))).scalar_one()
        assert read.cross_root is None


async def test_a_treaty_that_cannot_be_named_opens_no_grant_and_writes_nothing(two, monkeypatch):
    async def refuse(db, peer):
        raise treaty_stamp.StampRefusal("this network's list holds no partner certificate")
    monkeypatch.setattr(treaty_stamp, "for_partner_frame", refuse)
    async with two.mk() as db:
        await _aud(db)
        with pytest.raises(ag.AuditRefusal) as e:
            await _issue(db)
        assert (e.value.status, e.value.code) == (403, "treaty_unnamed") and "cannot be named" in e.value.sentence
        await db.rollback()
        assert (await db.execute(text("SELECT count(*) FROM audit_grants"))).scalar() == 0


# --- the switch and the drain ------------------------------------------------------------------------------------------

async def test_the_switch_off_refuses_a_new_grant_and_a_draining_treaty_opens_none(two, monkeypatch):
    async with two.mk() as db:
        aud = await _aud(db)
        first = await _issue(db)
        monkeypatch.setenv(SWITCH, "off")
        with pytest.raises(ag.AuditRefusal) as e:
            await _issue(db, ident="auditor-2")
        assert (e.value.status, e.value.code) == (403, "partner_root")
        monkeypatch.setenv(SWITCH, "on")
        aud.licence_state = fl.DRAINING                              # the licence cycle reads the treaty's drain onto its frames' verdicts
        with pytest.raises(ag.AuditRefusal) as e:
            await _issue(db, ident="auditor-3")
        assert (e.value.status, e.value.code) == (403, "treaty_draining")
        assert (await _grant(db, first["id"])).revoked_at is None, "a drain revoked a running grant"


# --- the sever ---------------------------------------------------------------------------------------------------------

async def _three_grants(two):
    async with two.mk() as db:
        await _people(db)
        await _aud(db)
        await _aud(db, name="Q Aud", td=QAUD, root=QTD)
        ids = SimpleNamespace(
            dev=(await _issue(db))["id"], org=(await _issue(db, ident="auditor-2", scope="organization"))["id"],
            ctl=(await _issue(db, name="Frame Two", ident="ctl-1"))["id"], other=(await _issue(db, name="Q Aud", ident="q-1"))["id"])
        await db.commit()
    return ids


async def test_the_sever_revokes_the_roots_live_grants_in_its_own_transaction_and_leaves_the_others(two, monkeypatch, _on):
    _no_spire_no_events(monkeypatch)
    ids = await _three_grants(two)
    async with two.mk() as db:
        await fl.withdraw_partner(db, trust_domain=BTD, by=1, reason="at once", emergency=True)
        await db.commit()
        out = await _step(db, two)
        step = out[BTD]
        assert step["to"] == fl.TREATY_SEVERED and step["grants_revoked"] == 2, out
        severed_at = (await _opt_in(db, BTD)).severed_at
        await db.commit()
    async with two.mk() as db:
        for gid in (ids.dev, ids.org):
            g = await _grant(db, gid)
            assert (g.revoked_at, g.revoked_by_developer_id, g.revoke_reason) == (severed_at, None, REASON), gid
            assert ag.public(g)["state"] == "revoked"
        for gid in (ids.ctl, ids.other):
            assert (await _grant(db, gid)).revoked_at is None, "a grant that is not this root's was revoked"
        report = (await _opt_in(db, BTD)).sever_report
        assert report["grants_revoked"] == 2 and report["grants_unrevoked"] is False and "_notices" not in report and "notices" not in report
        assert (await _opt_in(db, QTD)).severed_at is None
    # the audited side is owed its notices, sent after the commit, once, and never stored
    _on.clear()
    summary = {"treaties": out}

    async def stop(tds, **kw):
        return {"asked": True, "ok": True}
    monkeypatch.setattr(pt, "stop_on_teg", stop)
    await pt.after_commit(summary)
    assert "notices" not in summary["treaties"][BTD]
    kinds = sorted((t, ids_) for t, ids_, _title, _msg in _on)
    assert kinds == [("audit.grant_issued", [1]), ("audit.org_grant_ended", [1, 2])], kinds
    assert all(REASON.split(" is severed")[0].replace("the treaty with ", "") in m and "Nothing more is read" in m for _t, _i, _ti, m in _on)


async def test_a_read_under_a_revoked_grant_is_refused(two, monkeypatch):
    _no_spire_no_events(monkeypatch)
    ids = await _three_grants(two)
    async with two.mk() as db:
        await fl.withdraw_partner(db, trust_domain=BTD, by=1, reason="at once", emergency=True)
        await db.commit()
        await _step(db, two)
        await db.commit()
    async with two.mk() as db:
        home = {"name": "Aud Frame", "peer_type": "partner", "trust_domain": AUD}
        with pytest.raises(ag.AuditRefusal) as e:
            await ag.serve_read(db, None, ids.dev, "account", endpoint="x", remote=("Aud Frame", "auditor-1"), remote_home=home)
        assert (e.value.status, e.value.code) == (403, "revoked")


async def test_a_grant_written_after_the_sever_is_revoked_by_the_next_step_and_then_no_more(two, monkeypatch, _on):
    _no_spire_no_events(monkeypatch)
    await _three_grants(two)
    async with two.mk() as db:
        await fl.withdraw_partner(db, trust_domain=BTD, by=1, reason="at once", emergency=True)
        await db.commit()
        await _step(db, two)
        severed_at = (await _opt_in(db, BTD)).severed_at
        late = models.AuditGrant(id=ag.new_id(), scope_kind="developer", scope_ref="1", grantee_remote_registry="Aud Frame",
                                 grantee_remote_trust_domain=AUD, grantee_remote_identity="late-1", purpose="raced the sever",
                                 granted_by_developer_id=1, expires_at=_now() + dt.timedelta(days=3))
        db.add(late)
        await db.commit()
        out = await _step(db, two)
        assert out[BTD]["grants_revoked"] == 1 and out[BTD]["notices"], out
        await db.commit()
        g = await _grant(db, late.id)
        assert (g.revoked_at, g.revoke_reason) == (severed_at, REASON)
        out = await _step(db, two)
        assert "grants_revoked" not in out.get(BTD, {}), out


async def test_an_issue_that_read_the_row_before_the_sever_is_refused_when_the_sever_committed_first(two, monkeypatch):
    _no_spire_no_events(monkeypatch)
    async with two.mk() as db:
        await _aud(db)
        await db.commit()
    async with two.mk() as late:
        remote = await ag._remote_grantee(late, {"grantee_remote_registry": "Aud Frame", "grantee_remote_identity": "late-2"}, "developer")
        assert remote.peer.status == "ACTIVE"
        async with two.mk() as db:                                     # the sever, on its own session, committed
            await fl.withdraw_partner(db, trust_domain=BTD, by=1, reason="at once", emergency=True)
            await db.commit()
            await _step(db, two)
            await db.commit()
        with pytest.raises(ag.AuditRefusal) as e:
            await ag._stamp_for(late, remote)
        assert (e.value.status, e.value.code) == (404, "no_peer")
    async with two.mk() as db:
        assert (await db.execute(text("SELECT count(*) FROM audit_grants WHERE revoked_at IS NULL"))).scalar() == 0


async def test_a_sever_that_starts_while_a_grant_is_being_written_waits_for_it_and_then_revokes_it(two, monkeypatch):
    _no_spire_no_events(monkeypatch)
    async with two.mk() as db:
        await _aud(db)
        await db.commit()
    issuing = two.mk()
    issue_db = await issuing.__aenter__()
    try:
        remote = await ag._remote_grantee(issue_db, {"grantee_remote_registry": "Aud Frame", "grantee_remote_identity": "racer-1"}, "developer")
        stamp = await ag._stamp_for(issue_db, remote)                   # the row is held for share until this transaction ends
        assert stamp == _stamp(two)

        async def sever():
            async with two.mk() as db:                                       # the withdrawal comes after the grant began, then the step severs
                await fl.withdraw_partner(db, trust_domain=BTD, by=1, reason="at once", emergency=True)
                await db.commit()
            async with two.mk() as db:
                await _step(db, two)
                await db.commit()
        task = asyncio.ensure_future(sever())
        await asyncio.sleep(1.5)
        assert not task.done(), "the sever did not wait for the grant being written"
        issue_db.add(models.AuditGrant(id=ag.new_id(), scope_kind="developer", scope_ref="1", grantee_remote_registry="Aud Frame",
                                       grantee_remote_trust_domain=AUD, grantee_remote_identity="racer-1", purpose="the review",
                                       granted_by_developer_id=1, expires_at=_now() + dt.timedelta(days=7), cross_root=stamp))
        await issue_db.commit()
        await asyncio.wait_for(task, timeout=30)
    finally:
        await issuing.__aexit__(None, None, None)
    async with two.mk() as db:
        live = (await db.execute(text("SELECT count(*) FROM audit_grants WHERE revoked_at IS NULL"))).scalar()
        assert live == 0, "a grant written while the treaty was being severed is left live"


async def test_a_grant_to_the_roots_own_trust_domain_is_revoked_by_the_sever_too(two, monkeypatch):
    """The root's own genesis frame is a home too: revoke_for_frames is given the frames AND the root (`list(tds) + [ptd]`), also when this
    registry holds no row for the root's genesis (its frames' rows alone would not name the root's own trust domain)."""
    _no_spire_no_events(monkeypatch)
    async with two.mk() as db:
        assert (await db.execute(text("DELETE FROM peer_registries WHERE trust_domain = :t"), {"t": BTD})).rowcount == 1   # the fixture's genesis row
        db.add(models.AuditGrant(id=ag.new_id(), scope_kind="developer", scope_ref="1", grantee_remote_registry="Root Home",
                                 grantee_remote_trust_domain=BTD, grantee_remote_identity="root-1", purpose="the review",
                                 granted_by_developer_id=1, expires_at=_now() + dt.timedelta(days=3), cross_root=_stamp(two)))
        await db.commit()
        await fl.withdraw_partner(db, trust_domain=BTD, by=1, reason="at once", emergency=True)
        await db.commit()
        out = await _step(db, two)
        assert out[BTD]["to"] == fl.TREATY_SEVERED and out[BTD]["grants_revoked"] == 1, out
        await db.commit()
    async with two.mk() as db:
        assert (await db.execute(text("SELECT count(*) FROM audit_grants WHERE revoked_at IS NULL"))).scalar() == 0


async def test_a_database_failure_while_the_grants_are_revoked_costs_the_sever_nothing_and_the_next_step_revokes_them(two, monkeypatch):
    """The revoke runs in a savepoint of its own: a statement error inside it rolls back to the savepoint, the sever commits, its report says the
    grants were left, and the severed-state step revokes them at its next cycle."""
    _no_spire_no_events(monkeypatch)
    ids = await _three_grants(two)
    real = ag.revoke_for_frames

    async def broken(db, *a, **kw):
        await db.execute(text("SELECT 1/0"))                         # a Postgres error: it aborts the transaction unless a savepoint holds it

    monkeypatch.setattr(ag, "revoke_for_frames", broken)
    async with two.mk() as db:
        await fl.withdraw_partner(db, trust_domain=BTD, by=1, reason="at once", emergency=True)
        await db.commit()
        out = await _step(db, two)
        assert out[BTD]["to"] == fl.TREATY_SEVERED and out[BTD].get("grants_revoked", 0) == 0, out
        await db.commit()                                            # without the savepoint this commit fails: the transaction is aborted
    async with two.mk() as db:
        row = await _opt_in(db, BTD)
        assert row.severed_at is not None and row.sever_report["grants_unrevoked"] is True, row.sever_report
        assert (await _grant(db, ids.dev)).revoked_at is None and (await _grant(db, ids.org)).revoked_at is None
    monkeypatch.setattr(ag, "revoke_for_frames", real)
    async with two.mk() as db:
        out = await _step(db, two)
        assert out[BTD]["grants_revoked"] == 2, out
        await db.commit()
    async with two.mk() as db:
        assert (await _grant(db, ids.dev)).revoked_at is not None and (await _grant(db, ids.org)).revoked_at is not None
        assert (await _grant(db, ids.ctl)).revoked_at is None


async def test_the_sever_waits_for_a_grant_a_person_is_ending_and_leaves_that_persons_reason(two):
    """revoke_for_frames locks the rows it reads: a person's revoke that has not committed yet is waited for, and the grant they ended is not
    revoked again with the sever's reason."""
    ids = await _three_grants(two)
    mine = await two.mk().__aenter__()
    try:
        await mine.execute(text("UPDATE audit_grants SET revoked_at = now(), revoked_by_developer_id = 1, revoke_reason = 'ended by the owner' "
                                "WHERE id = :i"), {"i": ids.dev})

        async def sever():
            async with two.mk() as db:
                got = await ag.revoke_for_frames(db, [AUD], reason=REASON)
                await db.commit()
                return sorted(g.id for g in got)
        task = asyncio.ensure_future(sever())
        await asyncio.sleep(1.0)
        assert not task.done(), "the sever read the grants without waiting for the person's revoke"
        await mine.commit()
        revoked = await asyncio.wait_for(task, timeout=30)
    finally:
        await mine.close()
    assert revoked == [ids.org], revoked
    async with two.mk() as db:
        g = await _grant(db, ids.dev)
        assert (g.revoked_by_developer_id, g.revoke_reason) == (1, "ended by the owner"), "the person's reason was overwritten by the sever's"


async def test_a_grant_that_predates_the_treaty_has_no_stamp_and_reads_as_not_crossing_roots_even_when_the_lane_is_open(two):
    """A grant with no stamp to a home that is now a frame of a partner root is not a grant the treaty serves: the reading says drift."""
    from agentvault_registry.services import compliance_check_audit_grants as cag
    from agentvault_registry.services import compliance_checks as cc
    async with two.mk() as db:
        await _people(db)
        old = (await _issue(db, name="Frame Two", ident="ctl-1"))["id"]
        await db.commit()
        row = (await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.name == "Frame Two"))).scalar_one()
        row.peer_type, row.licence_state, row.partner_root = fl.PARTNER, fl.PARTNER, BTD
        await db.flush()
        assert (await _grant(db, old)).cross_root is None
        reading = await cag.AuditGrantsCheck().read(db, cc.Subject("grant", old, "x"))
        assert reading.state == "drift" and "does not cross roots" in reading.saw["change"], reading


# --- what the console is fed -------------------------------------------------------------------------------------------

async def test_the_grant_form_is_told_which_registries_belong_to_another_network_and_whether_a_new_grant_opens_there(two, monkeypatch):
    async with two.mk() as db:
        aud = await _aud(db)
        aud.cached_registry_card = _card("Aud Registry", AUD, BTD)          # the card names the home otherwise than our row does
        await _aud(db, name="Q Aud", td=QAUD, root=QTD, verdict=fl.DRAINING)
        homes = await ag.partner_homes(db)
        by = {h["name"]: h for h in homes}
        assert {"Aud Frame", "Aud Registry", "Q Aud"} <= set(by), homes     # the card's own name too
        assert {"Frame Two", "Partner Frame Off"}.isdisjoint(by), homes     # no row of this network, and no inactive row
        assert by["Aud Frame"] == {"name": "Aud Frame", "other_network": BTD, "open": True} == {**by["Aud Registry"], "name": "Aud Frame"}
        assert by["Q Aud"]["other_network"] == QTD and by["Q Aud"]["open"] is False        # a draining treaty opens no new grant
        monkeypatch.setenv(SWITCH, "closing")
        assert all(h["open"] is False for h in await ag.partner_homes(db))
        monkeypatch.delenv(SWITCH)
        assert all(h["open"] is False for h in await ag.partner_homes(db))                 # off: still named, nothing opens
        monkeypatch.setenv(SWITCH, "on")
        (await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.name == "Aud Frame"))).scalar_one().status = "INACTIVE"
        await db.flush()
        assert "Aud Frame" not in {h["name"] for h in await ag.partner_homes(db)}          # an inactive row is no home


async def test_the_list_carries_the_partner_homes_the_grants_their_network_and_the_log_the_treaty_of_each_read(two, monkeypatch):
    async with two.mk() as db:
        await _aud(db)
        out = await _issue(db)
        ctl = await _issue(db, name="Frame Two", ident="ctl-1")
        for gid, who in ((out["id"], "auditor-1@Aud Frame"), (ctl["id"], "ctl-1@Frame Two")):
            await ag._log_read(db, await _grant(db, gid), "account", "e", {}, 1, None, who, answer_sha256="c" * 64)
        listed = await ag.list_for(db, _actor())
        assert "Aud Frame" in [h["name"] for h in listed["partner_homes"]] and "Frame Two" not in [h["name"] for h in listed["partner_homes"]]
        mine = {g["id"]: g for g in listed["about_me"]}
        assert mine[out["id"]]["other_network"] == BTD and mine[out["id"]]["paused"] is False
        assert "other_network" not in mine[ctl["id"]] and "paused" not in mine[ctl["id"]]
        reads = await ag.reads_of(db, out["id"])
        assert reads[0]["cross_root"] == _stamp(two) and reads[0]["other_network"] == BTD
        assert "cross_root" not in (await ag.reads_of(db, ctl["id"]))[0] and "other_network" not in (await ag.reads_of(db, ctl["id"]))[0]
        monkeypatch.setenv(SWITCH, "off")
        assert {g["id"]: g for g in (await ag.list_for(db, _actor()))["about_me"]}[out["id"]]["paused"] is True


async def test_the_partners_page_is_fed_each_acts_switch_and_the_live_audit_grants_of_the_roots_frames(two, monkeypatch):
    from agentvault_registry.routers import federation_licence as route
    from agentvault_registry.services import treaty_acts as ta

    async def no_fx():
        return {}
    monkeypatch.setattr(route, "_teg_fx_peers", no_fx)
    monkeypatch.setenv("TREATY_GUILD_MODE", "closing")
    monkeypatch.setenv(SWITCH, "on")
    async with two.mk() as db:
        await _people(db)
        await _aud(db)
        await _aud(db, name="Q Aud", td=QAUD, root=QTD)
        await _issue(db)
        await _issue(db, ident="auditor-2", scope="organization")
        await _issue(db, name="Q Aud", ident="q-1")
        await _issue(db, name="Frame Two", ident="ctl-1")
        await db.commit()
        status = await route.partners_status(db)
        entry = {e["trust_domain"]: e for e in status["opt_ins"]}
        assert [(a["act"], a["mode"]) for a in entry[BTD]["acts"]] == [(ta.GUILD, "closing"), (ta.CONTRACTS, "off"), (ta.A2A, "off"), (ta.AUDIT_GRANTS, "on")]
        assert all(a["label"] for a in entry[BTD]["acts"])
        assert entry[BTD]["live_audit_grants"] == 2 and entry[QTD]["live_audit_grants"] == 1, {k: v["live_audit_grants"] for k, v in entry.items()}


# --- what the independent read found ----------------------------------------------------------------------------------

async def test_a_row_of_the_partners_trust_domain_that_is_no_partner_row_is_refused_at_issue_in_every_mode(two, monkeypatch):
    """The edge fences by trust domain: an operator row of the partner's frame (typed cloud_operator, verdict licensed) is the partner's too."""
    async with two.mk() as db:
        await _aud(db)
        db.add(models.PeerRegistry(owner_developer_id=1, name="Aud Operator", base_url=f"https://{AUD}:8444", admin_contact_email="ops@example.org",
                                   status="ACTIVE", discovery_auth_info={}, peer_type="cloud_operator", trust_domain=AUD, licence_state="licensed"))
        await db.flush()
        body = {"grantee_remote_registry": "Aud Operator", "grantee_remote_identity": "op-1"}
        for mode in ("on", "closing", "off", None):
            if mode is None:
                monkeypatch.delenv(SWITCH, raising=False)
            else:
                monkeypatch.setenv(SWITCH, mode)
            for scope in ("developer", "organization", "frame_money", "frame_compliance"):
                with pytest.raises(ag.AuditRefusal) as e:
                    await ag._remote_grantee(db, body, scope)
                assert e.value.code == "partner_root", (mode, scope, e.value.code)
        # control: with no partner row on that trust domain the operator row is an ordinary peer again
        await db.execute(text("UPDATE peer_registries SET status = 'INACTIVE' WHERE name = 'Aud Frame'"))
        got = await ag._remote_grantee(db, body, "developer")
        assert got[1] == AUD


async def test_the_cross_root_columns_hold_sql_null_for_every_grant_and_read_that_crosses_no_root(two):
    async with two.mk() as db:
        await _people(db)
        g = models.AuditGrant(id=ag.new_id(), scope_kind="developer", scope_ref="1", grantee_developer_id=2, purpose="the review",
                              granted_by_developer_id=1, expires_at=_now() + dt.timedelta(days=3), cross_root=None)
        db.add(g)
        await db.flush()
        await ag._log_read(db, g, "account", "GET /x", {}, 1, 2)
    async with two.mk() as db:
        sql = lambda q: db.execute(text(q))  # noqa: E731
        assert (await sql("SELECT count(*) FROM audit_grants WHERE cross_root IS NULL")).scalar() == 1
        assert (await sql("SELECT count(*) FROM audit_grant_reads WHERE cross_root IS NULL")).scalar() == 1
        assert (await sql("SELECT count(*) FROM audit_grants WHERE jsonb_typeof(cross_root) = 'null'")).scalar() == 0
        assert (await sql("SELECT count(*) FROM audit_grant_reads WHERE jsonb_typeof(cross_root) = 'null'")).scalar() == 0


async def test_a_grant_stored_with_its_home_written_another_way_is_still_counted_and_revoked(two):
    async with two.mk() as db:
        for i, spelling in enumerate(("SPIFFE://Aud.Example.NET/", "  aud.example.net  ", "aud.example.net/", AUD.upper(), "other.example.org")):
            db.add(models.AuditGrant(id=ag.new_id(), scope_kind="developer", scope_ref="1", grantee_remote_registry="Aud Frame",
                                     grantee_remote_trust_domain=spelling, grantee_remote_identity=f"a-{i}", purpose="the review",
                                     granted_by_developer_id=1, expires_at=_now() + dt.timedelta(days=3), cross_root=_stamp(two)))
        await db.commit()
        assert await ag.count_live_for_frames(db, [AUD]) == 4
        got = await ag.revoke_for_frames(db, ["spiffe://" + AUD + "/"], reason=REASON)
        assert len(got) == 4
        await db.commit()
        assert await ag.count_live_for_frames(db, [AUD]) == 0 and await ag.count_live_for_frames(db, ["other.example.org"]) == 1


async def test_a_person_ending_a_grant_after_the_sever_revoked_it_changes_nothing_and_sends_nothing(two, _on):
    async with two.mk() as db:
        await _people(db)
        await _aud(db)
        gid = (await _issue(db))["id"]
        await db.commit()
    _on.clear()
    async with two.mk() as person:
        loaded = await ag._grant(person, gid)                              # the person's session read the grant before the sever
        assert loaded.revoked_at is None
        async with two.mk() as sever:
            assert len(await ag.revoke_for_frames(sever, [AUD], reason=REASON)) == 1
            await sever.commit()
        with pytest.raises(ag.AuditRefusal) as e:
            await ag.revoke(person, _actor(), gid, "ended by the owner")
        assert (e.value.status, e.value.code) == (409, "already_revoked")
    async with two.mk() as db:
        g = await _grant(db, gid)
        assert (g.revoked_by_developer_id, g.revoke_reason) == (None, REASON)
    assert _on == [], "a second notice was sent"


async def test_a_person_ending_a_grant_waits_for_a_sever_that_is_revoking_it_and_leaves_the_severs_reason(two, _on):
    """The other order of the test above: the sever has revoked the grant and not committed; the person's revoke waits on the row's lock and then
    sees it revoked. Without the lock the person's revoke would read it live and write over the sever's reason."""
    async with two.mk() as db:
        await _people(db)
        await _aud(db)
        gid = (await _issue(db))["id"]
        await db.commit()
    _on.clear()
    sever = await two.mk().__aenter__()
    try:
        assert len(await ag.revoke_for_frames(sever, [AUD], reason=REASON)) == 1          # revoked, not yet committed

        async def person():
            async with two.mk() as db:
                try:
                    await ag.revoke(db, _actor(), gid, "ended by the owner")
                except ag.AuditRefusal as e:
                    return (e.status, e.code)
                return None
        task = asyncio.ensure_future(person())
        await asyncio.sleep(1.0)
        assert not task.done(), "the person's revoke read the grant without waiting for the sever that was revoking it"
        await sever.commit()
        assert await asyncio.wait_for(task, timeout=30) == (409, "already_revoked")
    finally:
        await sever.close()
    async with two.mk() as db:
        g = await _grant(db, gid)
        assert (g.revoked_by_developer_id, g.revoke_reason) == (None, REASON)
    assert _on == [], "a second notice was sent"


async def test_the_presenter_check_also_holds_for_a_row_of_the_partners_trust_domain_that_is_no_partner_row(two):
    """A read is presented by a row typed otherwise (an operator row) whose trust domain a partner row holds: the edge fences by trust domain, and
    so does the grant's own side. An unstamped grant is refused; a stamped one under an active treaty, and any presenter of another domain, pass."""
    async with two.mk() as db:
        await _people(db)
        await _aud(db)
        plain = models.AuditGrant(id=ag.new_id(), scope_kind="developer", scope_ref="1", grantee_remote_registry="Aud Frame", grantee_remote_identity="a-1",
                                  purpose="the review", granted_by_developer_id=1, expires_at=_now() + dt.timedelta(days=3), cross_root=None)
        stamped = models.AuditGrant(id=ag.new_id(), scope_kind="developer", scope_ref="1", grantee_remote_registry="Aud Frame", grantee_remote_identity="a-2",
                                    purpose="the review", granted_by_developer_id=1, expires_at=_now() + dt.timedelta(days=3), cross_root=_stamp(two))
        db.add_all([plain, stamped])
        await db.flush()
        operator = {"trust_domain": AUD, "peer_type": "cloud_operator"}
        with pytest.raises(ag.AuditRefusal) as e:
            await ag._partner_presenter_refusal(db, plain, operator)
        assert (e.value.status, e.value.code) == (403, "partner_root")
        assert await ag._partner_presenter_refusal(db, stamped, operator) is None                       # the control: stamped, treaty active
        assert await ag._partner_presenter_refusal(db, plain, {"trust_domain": "elsewhere.example.org", "peer_type": "frame"}) is None
        assert await ag._partner_presenter_refusal(db, plain, None) is None


async def test_the_partner_homes_list_leaves_out_a_row_that_is_no_partner_and_a_card_name_that_is_one_of_ours(two):
    async with two.mk() as db:
        await _aud(db)                                                          # the partner's frame: listed, by its row and by its card
        await _aud(db, name="Not A Partner", td="plain.example.org", root=BTD, verdict="licensed", peer_type="frame")      # names the root, is no partner row
        imp = await _aud(db, name="Imposter", td="imp.example.net")
        imp.cached_registry_card = _card("Frame Two", "imp.example.net", BTD)  # its card calls itself what one of OUR frames is called
        await db.flush()
        names = [h["name"] for h in await ag.partner_homes(db)]
        assert "Aud Frame" in names and "Imposter" in names
        assert "Not A Partner" not in names, names
        assert "Frame Two" not in names, names


async def test_a_withdrawal_opens_no_new_grant_from_the_moment_it_is_made_before_the_licence_cycle_copies_it(two, monkeypatch):
    """The verdict on the peer row still reads `partner` until the next cycle; the treaty's own state (the opt-in row) already says draining."""
    _no_spire_no_events(monkeypatch)
    async with two.mk() as db:
        await _people(db)
        await _aud(db)
        await db.commit()
        await fl.withdraw_partner(db, trust_domain=BTD, by=1, reason="the partner asked")
        await db.commit()
        row = (await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.name == "Aud Frame"))).scalar_one()
        assert row.licence_state == fl.PARTNER
        with pytest.raises(ag.AuditRefusal) as e:
            await _issue(db)
        assert e.value.code == "treaty_unnamed" and "draining" in e.value.sentence, (e.value.code, e.value.sentence)
        await db.rollback()
        assert (await db.execute(text("SELECT count(*) FROM audit_grants"))).scalar() == 0


# --- the compliance reading --------------------------------------------------------------------------------------------

async def test_the_compliance_reading_calls_a_served_partner_grant_ok_and_a_paused_one_paused(two, monkeypatch):
    from agentvault_registry.services import compliance_check_audit_grants as cag
    from agentvault_registry.services import compliance_checks as cc
    async with two.mk() as db:
        aud = await _aud(db)
        out = await _issue(db)
        check, subject = cag.AuditGrantsCheck(), cc.Subject("grant", out["id"], "x")
        assert (await check.read(db, subject)).state == "ok"
        aud.licence_state = fl.DRAINING
        assert (await check.read(db, subject)).state == "ok"           # a draining treaty still serves its running grants
        monkeypatch.setenv(SWITCH, "off")
        reading = await check.read(db, subject)
        assert reading.state == "drift" and "nothing was revoked" in reading.saw["change"]
        monkeypatch.setenv(SWITCH, "closing")
        assert (await check.read(db, subject)).state == "ok"
        monkeypatch.setenv(SWITCH, "on")
        aud.peer_type = "frame"
        aud.name = "Aud Frame"
        assert (await check.read(db, subject)).state == "drift"       # a row no longer typed partner is not the partner's row


# --- the migration -----------------------------------------------------------------------------------------------------

async def test_migration_0323_adds_the_columns_twice_without_harm_and_its_downgrade_keeps_them(mk):
    import importlib.util
    import pathlib
    path = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0323_audit_grant_cross_root.py"
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert (mig.revision, mig.down_revision) == ("0323_audit_grant_cross_root", "0322_peer_card_identity")
    engine = create_async_engine(URL)
    try:
        async with engine.begin() as c:                                # the schema of the image before this one
            await c.execute(text("ALTER TABLE audit_grants DROP COLUMN cross_root"))
            await c.execute(text("ALTER TABLE audit_grant_reads DROP COLUMN cross_root"))
        for _ in range(2):
            async with engine.begin() as c:
                await c.run_sync(_migration_runner("0323_audit_grant_cross_root", "upgrade"))
        async with engine.begin() as c:
            await c.run_sync(_migration_runner("0323_audit_grant_cross_root", "downgrade"))      # keeps both
        async with engine.connect() as c:
            cols = {(r[0], r[1]): r[2] for r in (await c.execute(text(
                "SELECT table_name, column_name, data_type FROM information_schema.columns WHERE table_schema = 'public' "
                "AND column_name = 'cross_root' AND table_name IN ('audit_grants', 'audit_grant_reads')"))).all()}
    finally:
        await engine.dispose()
    assert cols == {("audit_grants", "cross_root"): "jsonb", ("audit_grant_reads", "cross_root"): "jsonb"}
    async with mk() as db:                                              # the rows the code writes fit the migrated tables
        db.add(models.AuditGrant(id=ag.new_id(), scope_kind="developer", scope_ref="1", grantee_remote_registry="r", grantee_remote_identity="i",
                                 purpose="p", granted_by_developer_id=1, expires_at=_now() + dt.timedelta(days=1),
                                 cross_root={"home_root": "a", "host_root": "b", "treaty": "c", "governing_policy": "host_frame"}))
        await db.commit()
        row = (await db.execute(select(models.AuditGrant))).scalar_one()
        assert row.cross_root["governing_policy"] == "host_frame"


async def test_the_other_network_withdrawing_alone_opens_no_new_grant_before_the_treaty_cycle_has_run(two, monkeypatch):
    """V0688 87-FU: this frame's opt-in row still reads active and this network's list says active, but the partner root's own verified list revokes
    its partner certificate for this network (`ctx.reciprocal`): the treaty is asked to drain, and no grant is opened under it from that moment."""
    real = fl.partner_roots

    async def _says(db, *, root, now_ts, **kw):
        out = await real(db, root=root, now_ts=now_ts, **kw)
        out[BTD].reciprocal = "revoked"
        return out
    async with two.mk() as db:
        aud = await _aud(db)
        assert await treaty_stamp.for_partner_frame(db, aud) == _stamp(two), "control: without the other network's word the stamp is named"
        monkeypatch.setattr(fl, "partner_roots", _says)
        with pytest.raises(treaty_stamp.StampRefusal) as e:
            await treaty_stamp.for_partner_frame(db, aud)
        assert "revoked" in e.value.reason and "opens no new act" in e.value.reason
        with pytest.raises(ag.AuditRefusal) as r:
            await _issue(db)
        assert r.value.code == "treaty_unnamed" and "revoked" in str(r.value)
