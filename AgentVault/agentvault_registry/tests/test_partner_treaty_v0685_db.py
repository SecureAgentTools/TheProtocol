"""V0685 85-B3 on a REAL PostgreSQL: a treaty's states on a frame, the sever, the partners page and the card's keys.

  - a withdrawal drains the treaty with the sunset its terms bind; an emergency one drains with 0, and on a draining
    treaty shortens the sunset to 0; a revocation on this network's list, or on the partner root's own list for this
    network, starts the drain on the next step and names what this frame's TEG stops;
  - an open FX dead letter naming the root holds the drain until the sunset; with none it severs once it has settled;
    one naming another root, or resolved, or closed, holds nothing;
  - a draining treaty still reads the root's own list from a frame of the root whose verdict reads draining; a plain
    frame's row is never asked, whatever its card names;
  - the sever: every frame row of the root reads revoked and goes INACTIVE with a guarded reason, keeping its type (a
    row already INACTIVE keeps its own reason); the approved and completed invitations of those rows are revoked (a
    pending one stays); SPIRE's relationship and bundle are deleted for each of their trust domains; one event per row;
    the opt-in records the sever; another root's rows and treaty are untouched; a new opt-in may follow; a severed
    treaty names no opted-in genesis to the cycle (a draining one still does); with licensing off, the cycle still
    severs an emergency withdrawal and writes no verdict;
  - a SPIRE step that failed is tried again by the next step until none is left;
  - one treaty whose step fails (a failed statement included) is rolled back alone: the other treaty steps, the session
    goes on, and the rows the failed step touched read as before on a plain attribute read, the last treaty's too; a
    drain whose recording failed leaves the treaty active until a later step begins it; opt-ins that cannot be read
    are reported and leave the session to the cycle;
  - the card carries `treaties` on the genesis and `partner_opt_ins` on a frame, each only when there are some; a
    treaty read that fails costs neither the block nor the session;
  - the partners page reads each treaty, its open dead letters and its frames' FX cap and use; the withdraw stops the
    root's frames on this frame's TEG and answers the treaty's state; an unknown root, and a severed one, is a 404; a
    dead-letter read that fails is reported on its root and costs the page nothing else;
  - migration 0318 adds the treaty's columns twice without harm, and its downgrade keeps them.

RED on c0c9e1d3c: there is no services/partner_treaty, no drain and no migration 0318 there. Skipped unless ORGS_TEST_DB
names a throwaway database it may WIPE. The SPIRE deletes and the events are stubbed and recorded.
"""
from __future__ import annotations

import datetime as dt
import os
import time
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import federation_licence as fl  # noqa: E402
from tests.test_federation_partner_roots_v0685_db import (  # noqa: E402,F401  (frame, genesis and mk are fixtures)
    BFTD, BTD, FTD, GTD, _app, _call, _card, _frame, _genesis, _item, _key, _list, _migration_runner,
    _no_spire_no_events, _partner_cert, _partner_item, _terms, frame, genesis, mk)

try:
    from agentvault_registry.services import partner_treaty as pt
except ImportError:   # RED on the tip before this change: there is no such module
    pt = None

UTC = dt.timezone.utc
QTD = "quartz.example.com"       # a second partner root (it sorts after BTD: its treaty steps second)
QFTD = "qframe.example.com"      # a frame of it
BF2 = "pframe-two.example.net"   # a frame of B whose row holds the partner verdict and a card naming B
BOFF = "pframe-off.example.net"  # a frame of B whose row an administrator deactivated


def _pt():
    assert pt is not None, "there is no services/partner_treaty"
    return pt


def _now():
    return dt.datetime.now(UTC)


async def _row(db, name, td, *, peer_type=fl.PARTNER, status="ACTIVE", verdict=None, card=None, reason=None):
    r = models.PeerRegistry(owner_developer_id=1, name=name, base_url=f"https://{td}:8443",
                            admin_contact_email="ops@example.org", status=status, discovery_auth_info={},
                            peer_type=peer_type, trust_domain=td, cached_registry_card=card, licence_state=verdict,
                            deactivated_reason=reason)
    db.add(r)
    await db.flush()
    return r


@pytest.fixture
async def two(frame, monkeypatch):
    """This frame (FTD) holds this network's list naming partner certificates for B (terms binding a sunset of 7200 s)
    and for Q, B's and Q's own lists naming their frames, an opt-in to both, and rows: B's genesis, a frame of B typed
    partner whose card now names another network (B's own list names it), a frame of B with the partner verdict and a
    card naming B, a frame of B an administrator deactivated, a frame of Q, a frame of this network."""
    from tests._doubles import no_partner_reservations
    no_partner_reservations(monkeypatch)   # V0686 86-TX: the drains here are about dead letters and grants
    f = frame
    q = _key()
    qroot = _genesis(q, QTD)
    boff, qframe = _frame(f.b, BTD, f.broot, BOFF), _frame(q, QTD, qroot, QFTD)
    terms_b = {**f.terms, "drain_sunset_seconds": 7200}
    terms_q = _terms(f.aroot, qroot, b_unit="QCU")
    pcert_b = _partner_cert(f.a, f.aroot, f.broot, terms_b)
    pcert_q = _partner_cert(f.a, f.aroot, qroot, terms_q)
    t = int(time.time())
    a_list, a_p = _list(f.a, GTD, [_partner_item(pcert_b, terms_b), _partner_item(pcert_q, terms_q)], at=t - 60)
    b_list, b_p = _list(f.b, BTD, [_item(f.bframe), _item(boff)], at=t - 50)
    q_list, q_p = _list(q, QTD, [_item(qframe)], at=t - 50)
    async with f.mk() as db:
        for issuer, jws, payload in ((GTD, a_list, a_p), (BTD, b_list, b_p), (QTD, q_list, q_p)):
            assert (await fl.store_verified_list(db, issuer_td=issuer, jws=jws, payload=payload))[0] is True
        await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash=fl.licence_hash(f.broot), by=1)
        await fl.opt_in_partner(db, trust_domain=QTD, genesis_hash=fl.licence_hash(qroot), by=1)
        rows = {
            "b_genesis": await _row(db, "Partner Root", BTD, verdict=fl.PARTNER),
            "b_frame": await _row(db, "Partner Frame", BFTD, verdict=fl.PARTNER,
                                  card=_card("Partner Frame", BFTD, "other.example.com")),
            "b_verdict": await _row(db, "Partner Frame Two", BF2, peer_type="frame", verdict=fl.PARTNER,
                                    card=_card("Partner Frame Two", BF2, BTD)),
            "b_off": await _row(db, "Partner Frame Off", BOFF, status="INACTIVE", verdict=fl.PARTNER,
                                reason="admin_deactivated"),
            "q_frame": await _row(db, "Quartz Frame", QFTD, verdict=fl.PARTNER),
            "own": await _row(db, "Frame Two", "frame-two.example.org", peer_type="frame", verdict="licensed"),
        }
        ids = {k: r.id for k, r in rows.items()}
        await db.commit()
    return SimpleNamespace(f=f, mk=f.mk, q=q, qroot=qroot, qframe=qframe, terms_b=terms_b, terms_q=terms_q,
                           pcert_b=pcert_b, pcert_q=pcert_q, ids=ids, t=t)


async def _step(db, two, **kw):
    """One treaty step, as the licence cycle runs it: with what this frame knows about each partner root."""
    return await _pt().treaty_step(db, partners=await fl.partner_roots(db, root=two.f.root, now_ts=int(time.time())),
                                   **kw)


async def _opt_in(db, td):
    return (await fl.newest_opt_ins(db))[td]


async def _peer(db, rid):
    return (await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.id == rid))).scalar_one()


def _letter(host_root, *, resolved=False, closed=False):
    stamp = None if host_root is None else {"home_root": GTD, "host_root": host_root, "treaty": "ab" * 32,
                                            "governing_policy": "host_frame"}
    return models.FxRouteDeadLetter(
        route_id=str(uuid.uuid4()), origin_did=f"did:theprotocol:{FTD}:sender", amount=Decimal("4"), currency="ECU",
        parked_at_did="@fx_reserve", phase="swap_unknown", status="pending", swap_stage="credit", cross_root=stamp,
        resolved_at=(_now() if resolved else None), closed_at=(_now() if closed else None))


# --- the drain ---------------------------------------------------------------------------------------------------------


async def test_a_withdrawal_drains_with_the_sunset_the_terms_bind_and_an_emergency_one_shortens_it_to_zero(two):
    async with two.mk() as db:
        row = await fl.withdraw_partner(db, trust_domain=BTD.upper(), by=1, reason="ended")
        assert (row.drain_reason, row.drain_sunset_seconds, row.drain_by, row.drain_note, row.withdrawn_at) == \
            ("withdrawn", 7200, 1, "ended", None)
        began = row.drain_started_at
        assert fl.treaty_state_of(row) == fl.TREATY_DRAINING and began is not None
        await db.commit()
    async with two.mk() as db:
        again = await fl.withdraw_partner(db, trust_domain=BTD, by=1)
        assert (again.drain_started_at, again.drain_reason, again.drain_sunset_seconds) == (began, "withdrawn", 7200)
        shorter = await fl.withdraw_partner(db, trust_domain=BTD, by=1, emergency=True)
        assert (shorter.drain_started_at, shorter.drain_reason, shorter.drain_sunset_seconds, shorter.drain_note) == \
            (began, "emergency", 0, "ended")
        q = await fl.withdraw_partner(db, trust_domain=QTD, by=1, reason="at once", emergency=True)
        assert (q.drain_reason, q.drain_sunset_seconds, q.drain_note) == ("emergency", 0, "at once")
        with pytest.raises(LookupError):
            await fl.withdraw_partner(db, trust_domain="nobody.example.org", by=1)
        await db.commit()
    async with two.mk() as db:
        assert [(e["partner_root"], e["state"]) for e in await fl.card_opt_ins(db)] == \
            [(BTD, fl.TREATY_DRAINING), (QTD, fl.TREATY_DRAINING)]
        with pytest.raises(ValueError, match="draining"):
            await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash=fl.licence_hash(two.f.broot), by=1)


async def test_a_revocation_on_either_list_starts_the_drain_and_names_what_the_teg_stops(two, monkeypatch):
    m = _pt()
    monkeypatch.delenv("PARTNER_TREATY_SETTLE_SECONDS", raising=False)
    f = two.f
    # this network's list revokes the partner certificate for B; Q's own list revokes its certificate for this network
    a_list, a_p = _list(f.a, GTD, [_partner_item(two.pcert_b, two.terms_b, "revoked"),
                                   _partner_item(two.pcert_q, two.terms_q)], at=two.t - 30)
    back = {"hash": "cd" * 32, "type": fl.PARTNER, "sub_trust_domain": GTD, "state": "revoked", "iat": two.t - 500,
            "certificate": "h.p.s"}
    q_list, q_p = _list(two.q, QTD, [_item(two.qframe), back], at=two.t - 20)
    async with two.mk() as db:
        assert (await fl.store_verified_list(db, issuer_td=GTD, jws=a_list, payload=a_p))[0] is True
        assert (await fl.store_verified_list(db, issuer_td=QTD, jws=q_list, payload=q_p))[0] is True
        await db.commit()
    async with two.mk() as db:
        partners = await fl.partner_roots(db, root=f.root, now_ts=int(time.time()))
        assert (partners[BTD].state, partners[QTD].reciprocal) == ("revoked", "revoked")
        out = await m.treaty_step(db, partners=partners)
        await db.commit()
    assert out[BTD]["from"] == fl.TREATY_ACTIVE and out[BTD]["to"] == fl.TREATY_DRAINING, out
    assert "says revoked for its partner certificate for partner.example.net" in out[BTD]["why"], out
    assert out[BTD]["stop"] == sorted([BTD, BFTD, BF2, BOFF]), out
    assert (out[QTD]["to"], out[QTD]["stop"]) == (fl.TREATY_DRAINING, sorted([QTD, QFTD])), out
    async with two.mk() as db:
        b, q = await _opt_in(db, BTD), await _opt_in(db, QTD)
        assert (b.drain_reason, b.drain_sunset_seconds, b.drain_by) == ("root_revoked", 7200, None)
        assert (q.drain_reason, q.drain_sunset_seconds) == ("partner_revoked", fl.DRAIN_SUNSET_DEFAULT_SECONDS)
        # the next step finds both draining: nothing moves, nothing is asked of the TEG again
        again = await m.treaty_step(db, partners=await fl.partner_roots(db, root=f.root, now_ts=int(time.time())))
    assert again == {BTD: {"state": fl.TREATY_DRAINING, "open_dead_letters": 0},
                     QTD: {"state": fl.TREATY_DRAINING, "open_dead_letters": 0}}, again
    assert await m.after_commit({"treaties": again}) is None


async def test_an_open_dead_letter_naming_the_root_holds_the_drain_until_the_sunset(two, monkeypatch):
    m = _pt()
    _no_spire_no_events(monkeypatch)
    monkeypatch.setenv("PARTNER_TREATY_SETTLE_SECONDS", "0")
    async with two.mk() as db:
        held = _letter(BTD)
        for r in (held, _letter(BTD, resolved=True), _letter(BTD, closed=True), _letter(None), _letter(QTD)):
            db.add(r)
        await db.commit()
    async with two.mk() as db:
        open_b = await m.open_dead_letters(db, BTD.upper())
        assert [e["route_id"] for e in open_b] == [held.route_id] and open_b[0]["amount"] == "4.000000000000000000"
        assert len(await m.open_dead_letters(db, QTD)) == 1 and await m.open_dead_letters(db, "x.example.org") == []
        await fl.withdraw_partner(db, trust_domain=BTD, by=1)
        await fl.withdraw_partner(db, trust_domain=QTD, by=1)
        began = (await _opt_in(db, BTD)).drain_started_at
        out = await _step(db, two)
        assert out == {BTD: {"state": fl.TREATY_DRAINING, "open_dead_letters": 1},
                       QTD: {"state": fl.TREATY_DRAINING, "open_dead_letters": 1}}, out
        await db.execute(text("UPDATE fx_route_dead_letters SET resolved_at = now() WHERE cross_root ->> 'host_root' = :q"),
                         {"q": QTD})
        out = await _step(db, two)
        assert out[QTD]["to"] == fl.TREATY_SEVERED and out[QTD]["why"] == "no open FX dead letter names the partner root"
        assert out[BTD] == {"state": fl.TREATY_DRAINING, "open_dead_letters": 1}, out
        out = await _step(db, two, now=began + dt.timedelta(seconds=7200))
        assert (out[BTD]["to"], out[BTD]["why"]) == (fl.TREATY_SEVERED, "the drain's sunset of 7200 s has passed"), out
        await db.commit()


# --- the sever ---------------------------------------------------------------------------------------------------------


async def test_a_draining_treaty_reads_the_roots_list_from_a_frame_whose_verdict_reads_draining(two):
    f = two.f
    async with two.mk() as db:
        await fl.withdraw_partner(db, trust_domain=BTD, by=1)        # the treaty drains: its frames' verdicts read so
        await db.commit()
    newer = _list(f.b, BTD, [_item(f.bframe)], at=two.t - 10)[0]
    asked = []

    async def fetch_json(peer, path):
        asked.append((peer.name, path))
        return (200, {"jws": newer}) if path == fl.ROOT_LIST_PATH else (404, {})

    card = {"federation": {"licence": {"certificate": f.bframe, "chain": [f.broot]}}}

    def peer(name, td, peer_type, verdict):
        return SimpleNamespace(name=name, trust_domain=td, status="ACTIVE", peer_type=peer_type, licence_state=verdict,
                               cached_registry_card=card)
    peers = [peer("Plain Frame", "plain.example.net", "frame", "licensed"),
             peer("Draining Frame", BFTD, "frame", "draining")]
    async with two.mk() as db:
        ctx = (await fl.partner_roots(db, root=f.root, now_ts=int(time.time())))[BTD]
        summary = {"notes": []}
        kept = await fl._refresh_partner_list(db, ptd=BTD, ctx=ctx, root=f.root, peers=peers, fetch_json=fetch_json,
                                              summary=summary)
        await db.commit()
    assert kept is True and asked == [("Draining Frame", fl.ROOT_LIST_PATH)], (asked, summary)
    async with two.mk() as db:
        assert (await fl.partner_roots(db, root=f.root, now_ts=int(time.time())))[BTD].list_generated_at == two.t - 10


async def _invitation(db, peer_id, status, td):
    db.add(models.FrameInvitation(
        id="inv-" + uuid.uuid4().hex[:12], initiator_trust_domain=td,
        initiator_bundle_endpoint_url=f"https://{td}:8443/.well-known/spiffe/bundle",
        initiator_federation_endpoint_url=f"https://{td}:8443", initiator_name=td, initiator_contact_email="ops@example.net",
        initiator_nonce=uuid.uuid4().hex, status=status, peer_registry_id=peer_id))
    await db.flush()


async def test_the_sever_keeps_the_rows_ends_the_federation_and_the_invitations_and_leaves_another_root_alone(two,
                                                                                                          monkeypatch):
    m = _pt()
    calls = _no_spire_no_events(monkeypatch)
    ids = two.ids
    async with two.mk() as db:
        for key, status in (("b_frame", "approved"), ("b_verdict", "completed"), ("b_frame", "pending"),
                            ("q_frame", "approved")):
            await _invitation(db, ids[key], status, "x.example.net")
        await fl.withdraw_partner(db, trust_domain=BTD, by=1, reason="the treaty ends", emergency=True)
        await db.commit()
    async with two.mk() as db:
        out = await _step(db, two)
        await db.commit()
    b_tds = sorted([BTD, BFTD, BF2, BOFF])
    assert out[BTD] == {"from": fl.TREATY_DRAINING, "to": fl.TREATY_SEVERED,
                        "why": "the emergency withdrawal severs at once", "spire_left": [], "stop": b_tds}, out
    assert QTD not in out, "an active treaty no act asks to drain reports nothing"
    b_ids = sorted(ids[k] for k in ("b_genesis", "b_frame", "b_verdict", "b_off"))
    assert calls == [("spire", td) for td in b_tds] + [("event", BTD, b_ids)], calls
    sentence = "this frame's treaty with partner.example.net is severed (the emergency withdrawal severs at once)"
    async with two.mk() as db:
        rows = {k: await _peer(db, ids[k]) for k in ids}
        for k in ("b_genesis", "b_frame", "b_verdict"):
            r = rows[k]
            assert (r.status, r.deactivated_reason, r.licence_state, r.licence_reason) == \
                ("INACTIVE", m.SEVER_DEACTIVATION_REASON, "revoked", sentence), k
        assert (rows["b_frame"].peer_type, rows["b_verdict"].peer_type) == (fl.PARTNER, "frame"), "a type was changed"
        assert (rows["b_off"].status, rows["b_off"].deactivated_reason, rows["b_off"].licence_state) == \
            ("INACTIVE", "admin_deactivated", "revoked")
        assert (rows["q_frame"].status, rows["q_frame"].licence_state) == ("ACTIVE", fl.PARTNER)
        assert (rows["own"].status, rows["own"].licence_state) == ("ACTIVE", "licensed")
        invs = {(i.peer_registry_id, i.status) for i in (await db.execute(select(models.FrameInvitation))).scalars()}
        assert invs == {(ids["b_frame"], "revoked"), (ids["b_verdict"], "revoked"), (ids["b_frame"], "pending"),
                        (ids["q_frame"], "approved")}, invs
        revoked = (await db.execute(select(models.FrameInvitation).where(
            models.FrameInvitation.status == "revoked"))).scalars().all()
        assert all(i.revoked_at is not None and i.revoked_reason == sentence for i in revoked)
        b = await _opt_in(db, BTD)
        assert fl.treaty_state_of(b) == fl.TREATY_SEVERED and b.severed_at == b.withdrawn_at
        assert (b.withdrawn_reason, b.sever_reason) == ("the treaty ends", "the emergency withdrawal severs at once")
        rep = b.sever_report
        assert (rep["rows"], sorted(rep["deactivated"]), rep["trust_domains"], rep["spire_left"]) == \
            (b_ids, sorted(ids[k] for k in ("b_genesis", "b_frame", "b_verdict")), b_tds, [])
        assert set(rep["spire"]) == set(b_tds) and all(v["relationship"] and v["bundle"] for v in rep["spire"].values())
        assert fl.treaty_state_of(await _opt_in(db, QTD)) == fl.TREATY_ACTIVE
        assert sorted(await fl.live_opt_ins(db)) == [QTD]
        # the treaty may be entered again: a new opt-in, active, beside the severed one kept
        fresh = await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash=fl.licence_hash(two.f.broot), by=1)
        assert fresh.id != b.id and fl.treaty_state_of(await _opt_in(db, BTD)) == fl.TREATY_ACTIVE
        await db.commit()


async def test_an_emergency_withdrawal_severs_while_licensing_is_off_and_no_verdict_is_written(two, monkeypatch):
    """V0685 85-B3: with FEDERATION_LICENCE_MODE off, the licence cycle steps the treaties of a frame that holds one: an
    emergency withdrawal severs at the next cycle, the root's rows go INACTIVE, this frame's TEG is asked to stop them, and
    no verdict about another peer is written. RED on f27432be1: the cycle returned `skipped` in off mode, so the treaty kept
    draining and nothing was severed."""
    from agentvault_registry.background_tasks import federation_sync as fs
    m = _pt()
    calls = _no_spire_no_events(monkeypatch)
    asked = []

    async def stop(tds, **kw):
        asked.append((sorted(tds), kw))
        return {"asked": True, "ok": True, "trust_domains": sorted(tds)}

    async def fetch(peer, path):
        return 0, {"error": "no network here"}

    async def save(summary):
        return None
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "off")
    monkeypatch.delenv("OPERATOR_DID", raising=False)
    monkeypatch.setattr(m, "stop_on_teg", stop)
    monkeypatch.setattr(fs, "AsyncSessionLocal", two.mk)
    monkeypatch.setattr(fs, "peer_fetch_json", fetch)
    monkeypatch.setattr(fl, "save_summary", save)
    async with two.mk() as db:
        await fl.withdraw_partner(db, trust_domain=BTD, by=1, reason="at once", emergency=True)
        await db.commit()
    out = await fs.licence_cycle()
    assert "skipped" not in out, out
    assert out["treaties"][BTD]["to"] == fl.TREATY_SEVERED, out
    b_tds = sorted([BTD, BFTD, BF2, BOFF])
    assert asked == [(b_tds, {"ended": True})], asked   # V0686 86-TX: what was reserved there ends with the treaty
    assert [c for c in calls if c[0] == "spire"] == [("spire", td) for td in b_tds]
    async with two.mk() as db:
        assert fl.treaty_state_of(await _opt_in(db, BTD)) == fl.TREATY_SEVERED
        assert fl.treaty_state_of(await _opt_in(db, QTD)) == fl.TREATY_ACTIVE
        rows = {k: await _peer(db, two.ids[k]) for k in two.ids}
        assert (rows["b_frame"].status, rows["b_frame"].deactivated_reason) == ("INACTIVE", m.SEVER_DEACTIVATION_REASON)
        assert (rows["own"].status, rows["own"].licence_state) == ("ACTIVE", "licensed"), "a verdict was written"
        assert (rows["q_frame"].status, rows["q_frame"].licence_state) == ("ACTIVE", fl.PARTNER)


async def test_a_severed_treaty_names_no_opted_in_genesis_to_the_cycle(two, monkeypatch):
    _pt()
    _no_spire_no_events(monkeypatch)

    async def roots():
        async with two.mk() as db:
            return await fl.partner_roots(db, root=two.f.root, now_ts=int(time.time()))
    async with two.mk() as db:
        await fl.withdraw_partner(db, trust_domain=BTD, by=1, emergency=True)
        await db.commit()
    b = (await roots())[BTD]
    assert (b.treaty, b.opted_in_hash) == (fl.TREATY_DRAINING, fl.licence_hash(two.f.broot)), "a draining one names it"
    async with two.mk() as db:
        assert (await _step(db, two))[BTD]["to"] == fl.TREATY_SEVERED
        await db.commit()
    after = await roots()
    assert (after[BTD].treaty, after[BTD].opted_in_hash) == (fl.TREATY_SEVERED, None)
    assert (after[QTD].treaty, after[QTD].opted_in_hash) == (fl.TREATY_ACTIVE, fl.licence_hash(two.qroot))


async def test_a_spire_step_that_failed_is_tried_again_by_the_next_step(two, monkeypatch):
    _pt()
    from agentvault_registry.routers import frame_invitations as fi
    _no_spire_no_events(monkeypatch)
    tries = []

    async def revoke(manager, td):
        tries.append(td)
        ok = SimpleNamespace(ok=True, message="ok")
        if td == BFTD and tries.count(td) == 1:
            return SimpleNamespace(ok=False, message="the server did not answer"), ok
        return ok, ok
    monkeypatch.setattr(fi, "revoke_spire_federation", revoke)
    async with two.mk() as db:
        await fl.withdraw_partner(db, trust_domain=BTD, by=1, emergency=True)
        first = await _step(db, two)
        await db.commit()
    assert (first[BTD]["to"], first[BTD]["spire_left"]) == (fl.TREATY_SEVERED, [BFTD]), first
    async with two.mk() as db:
        rep = (await _opt_in(db, BTD)).sever_report
        assert rep["spire"][BFTD] == {"relationship": False, "relationship_message": "the server did not answer",
                                      "bundle": True, "bundle_message": "ok"}
        second = await _step(db, two)
        await db.commit()
    assert second == {BTD: {"state": fl.TREATY_SEVERED, "spire_retried": True, "spire_left": []}}, second
    async with two.mk() as db:
        rep = (await _opt_in(db, BTD)).sever_report
        assert rep["spire_left"] == [] and rep["spire"][BFTD]["relationship"] is True and rep["retried_at"]
        assert await _step(db, two) == {}, "a step with nothing left to do reports nothing"
    assert tries.count(BFTD) == 2 and tries.count(BF2) == 1


async def test_one_treatys_failed_step_is_rolled_back_alone_and_the_rest_steps_on(two, monkeypatch):
    m = _pt()
    calls = _no_spire_no_events(monkeypatch)
    recorded = m._emit_severed

    async def emitted(rows, ptd, sentence, spire, now):
        await recorded(rows, ptd, sentence, spire, now)
        if ptd == BTD:
            raise RuntimeError("the event store is gone")
    monkeypatch.setattr(m, "_emit_severed", emitted)
    async with two.mk() as db:
        await fl.withdraw_partner(db, trust_domain=BTD, by=1, emergency=True)
        await fl.withdraw_partner(db, trust_domain=QTD, by=1, emergency=True)
        await db.commit()
    async with two.mk() as db:
        b_rows = [await _peer(db, two.ids[k]) for k in ("b_genesis", "b_frame", "b_verdict")]
        out = await _step(db, two)
        assert out[BTD] == {"error": "RuntimeError"} and out[QTD]["to"] == fl.TREATY_SEVERED, out
        # the rows B's step touched read as before, on a plain attribute read in the same session
        assert [(r.status, r.licence_state) for r in b_rows] == [("ACTIVE", fl.PARTNER)] * 3
        await db.commit()
    assert ("event", QTD, [two.ids["q_frame"]]) in calls
    async with two.mk() as db:
        b = await _opt_in(db, BTD)
        assert (fl.treaty_state_of(b), b.severed_at, b.sever_report) == (fl.TREATY_DRAINING, None, None)
        assert (await _peer(db, two.ids["b_frame"])).status == "ACTIVE"
        assert (await _peer(db, two.ids["q_frame"])).status == "INACTIVE"


async def test_a_failed_statement_in_one_treatys_step_leaves_the_session_to_the_rest(two, monkeypatch):
    m = _pt()
    _no_spire_no_events(monkeypatch)
    real = m.open_dead_letters

    async def letters(db, ptd):
        if ptd == BTD:
            await db.execute(text("SELECT no_such_column FROM fx_route_dead_letters"))
        return await real(db, ptd)
    monkeypatch.setattr(m, "open_dead_letters", letters)
    async with two.mk() as db:
        await fl.withdraw_partner(db, trust_domain=BTD, by=1)                   # a sunset of 7200 s
        await fl.withdraw_partner(db, trust_domain=QTD, by=1, emergency=True)
        await db.commit()
    async with two.mk() as db:
        out = await _step(db, two)
        assert out[BTD] == {"state": fl.TREATY_DRAINING, "open_dead_letters": None}, out
        assert out[QTD]["to"] == fl.TREATY_SEVERED, out
        assert (await _peer(db, two.ids["own"])).status == "ACTIVE"            # the session still answers
        await db.commit()
    async with two.mk() as db:
        assert fl.treaty_state_of(await _opt_in(db, QTD)) == fl.TREATY_SEVERED


async def test_the_rows_of_a_failed_last_step_are_loaded_again_by_the_step(two, monkeypatch):
    # Q's step is the only one that acts, and it fails: no later step reads its rows, the step itself loads them again
    m = _pt()
    calls = _no_spire_no_events(monkeypatch)
    recorded = m._emit_severed

    async def emitted(rows, ptd, sentence, spire, now):
        await recorded(rows, ptd, sentence, spire, now)
        raise RuntimeError("the event store is gone")
    monkeypatch.setattr(m, "_emit_severed", emitted)
    async with two.mk() as db:
        await fl.withdraw_partner(db, trust_domain=QTD, by=1, emergency=True)
        await db.commit()
    async with two.mk() as db:
        q_row, q_opt = await _peer(db, two.ids["q_frame"]), await _opt_in(db, QTD)
        out = await _step(db, two)
        assert out == {QTD: {"error": "RuntimeError"}}, out
        assert (q_row.status, q_row.licence_state, q_opt.severed_at) == ("ACTIVE", fl.PARTNER, None)
        await db.commit()
    assert ("event", QTD, [two.ids["q_frame"]]) in calls
    async with two.mk() as db:
        assert fl.treaty_state_of(await _opt_in(db, QTD)) == fl.TREATY_DRAINING


async def test_a_drain_whose_recording_failed_leaves_the_treaty_active_until_a_later_step(two, monkeypatch):
    _pt()
    _no_spire_no_events(monkeypatch)
    f = two.f
    real = fl.start_drain

    def half_recorded(row, *a, **kw):
        real(row, *a, **kw)
        raise RuntimeError("the drain could not be recorded")
    monkeypatch.setattr(fl, "start_drain", half_recorded)
    a_list, a_p = _list(f.a, GTD, [_partner_item(two.pcert_b, two.terms_b, "revoked"),
                                   _partner_item(two.pcert_q, two.terms_q)], at=two.t - 30)
    async with two.mk() as db:
        assert (await fl.store_verified_list(db, issuer_td=GTD, jws=a_list, payload=a_p))[0] is True
        await db.commit()
    async with two.mk() as db:
        out = await _step(db, two)
        await db.commit()
    assert out == {BTD: {"error": "RuntimeError"}}, out
    async with two.mk() as db:
        b = await _opt_in(db, BTD)
        assert (fl.treaty_state_of(b), b.drain_started_at, b.drain_reason, b.drain_sunset_seconds) == \
            (fl.TREATY_ACTIVE, None, None, None)
    monkeypatch.setattr(fl, "start_drain", real)
    async with two.mk() as db:
        assert (await _step(db, two))[BTD]["to"] == fl.TREATY_DRAINING
        await db.commit()


async def test_opt_ins_that_cannot_be_read_are_reported_and_leave_the_session_to_the_cycle(two, monkeypatch):
    m = _pt()

    async def unreadable(db):
        await db.execute(text("SELECT no_such_column FROM peer_registries"))
        return {}
    monkeypatch.setattr(fl, "newest_opt_ins", unreadable)
    async with two.mk() as db:
        out = await m.treaty_step(db, partners={})
        assert out["error"].startswith("the opt-ins could not be read: "), out
        assert (await _peer(db, two.ids["own"])).status == "ACTIVE"            # the session still answers
        await db.commit()


# --- the card ----------------------------------------------------------------------------------------------------------


async def test_the_genesis_card_names_the_treaties_it_signed(genesis):
    g = genesis
    async with g.mk() as db:
        before = await fl.card_block(db, is_operator=False)
        assert "treaties" not in before and "partner_opt_ins" not in before
        _row_, cert = await fl.issue_partner(db, partner_genesis=g.broot, terms=g.terms, public_name="Genesis")
        await db.commit()
    async with g.mk() as db:
        block = await fl.card_block(db, is_operator=False)
    assert block["treaties"] == [{"partner_root": BTD, "hash": cert.hash,
                                  "terms_hash": fl.terms_hash(fl.treaty_terms(g.terms)), "state": "active"}], block
    async with g.mk() as db:
        await fl.set_issued_state(db, cert.hash, "revoked", "the treaty ends")
        await db.commit()
    async with g.mk() as db:
        revoked = await fl.card_block(db, is_operator=False)
    assert revoked["treaties"][0]["state"] == "revoked"
    assert len({fl.etag_token(before), fl.etag_token(block), fl.etag_token(revoked)}) == 3


async def test_a_frames_card_names_its_treaty_with_each_root_and_its_state(frame):
    f = frame
    async with f.mk() as db:
        none = await fl.card_block(db, is_operator=False)
        assert "partner_opt_ins" not in none and "treaties" not in none
        await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash=fl.licence_hash(f.broot), by=1)
        await db.commit()
    async with f.mk() as db:
        active = await fl.card_block(db, is_operator=False)
        row = await _opt_in(db, BTD)
        assert active["partner_opt_ins"] == [{"partner_root": BTD, "genesis_hash": fl.licence_hash(f.broot),
                                              "state": fl.TREATY_ACTIVE, "since": row.opted_in_at.isoformat()}]
        await fl.withdraw_partner(db, trust_domain=BTD, by=1)
        await db.commit()
    async with f.mk() as db:
        draining = await fl.card_block(db, is_operator=False)
        row = await _opt_in(db, BTD)
    assert draining["partner_opt_ins"][0]["state"] == fl.TREATY_DRAINING
    assert draining["partner_opt_ins"][0]["since"] == row.drain_started_at.isoformat()
    assert len({fl.etag_token(none), fl.etag_token(active), fl.etag_token(draining)}) == 3


async def test_a_failed_treaty_read_costs_neither_the_cards_block_nor_the_session(frame, monkeypatch):
    f = frame

    async def unreadable(db):
        await db.execute(text("SELECT no_such_column FROM peer_registries"))
        return []
    monkeypatch.setattr(fl, "card_treaties", unreadable)
    async with f.mk() as db:
        await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash=fl.licence_hash(f.broot), by=1)
        await db.commit()
    async with f.mk() as db:
        block = await fl.card_block(db, is_operator=False)
        assert block is not None and "treaties" not in block and "partner_opt_ins" not in block, block
        assert (await db.execute(text("SELECT 1"))).scalar_one() == 1      # the session still answers


# --- the partners page and the withdraw route --------------------------------------------------------------------------


async def test_the_partners_page_reads_each_treaty_and_the_withdraw_stops_the_roots_frames(two, monkeypatch):
    m = _pt()
    from agentvault_registry.routers import federation_licence as route
    _no_spire_no_events(monkeypatch)
    stops, cycles = [], []

    async def _cycle():
        cycles.append(1)
        return {"ran": True}

    async def _stop(tds, **kw):
        stops.append(sorted(tds))
        return {"asked": True, "ok": True, "trust_domains": sorted(tds)}

    async def _fx_peers():
        return {"window_hours": 24, "peers": [{"trust_domain": BFTD.upper(), "cap": "50", "used": "13"}, "junk"]}
    monkeypatch.setattr(route, "_cycle_now", _cycle)
    monkeypatch.setattr(m, "stop_on_teg", _stop)
    monkeypatch.setattr(route, "_teg_fx_peers", _fx_peers)
    async with two.mk() as db:
        db.add(_letter(BTD))
        await db.commit()
    app = _app(two.mk, route)
    page = (await _call(app, "GET", "/api/v1/admin/federation/partners")).json()
    b, q = page["opt_ins"]
    assert (b["trust_domain"], b["treaty"], b["open_dead_letter_count"], q["trust_domain"], q["treaty"],
            q["open_dead_letter_count"]) == (BTD, fl.TREATY_ACTIVE, 1, QTD, fl.TREATY_ACTIVE, 0), page
    assert {f_["trust_domain"]: (f_["fx_cap"], f_["fx_used"]) for f_ in b["frames"]} == {
        BTD: (None, None), BFTD: ("50", "13"), BF2: (None, None), BOFF: (None, None)}, b
    assert (page["fx_window_hours"], page["fx_peers_error"], page["settle_seconds"]) == (24, None, 600)
    assert {r["trust_domain"]: r["deactivated_reason"] for r in page["partner_rows"]}[BOFF] == "admin_deactivated"
    w = await _call(app, "POST", "/api/v1/admin/federation/partners/withdraw", json={"trust_domain": BTD,
                                                                                    "reason": "ended"})
    assert w.status_code == 200, w.text
    body = w.json()
    assert (body["treaty"], body["drain_reason"], body["drain_sunset_seconds"], body["drain_note"]) == \
        (fl.TREATY_DRAINING, "withdrawn", 7200, "ended"), body
    began = dt.datetime.fromisoformat(body["drain_started_at"])
    assert body["sunset_at"] == (began + dt.timedelta(seconds=7200)).isoformat()
    assert body["teg_stop"]["trust_domains"] == stops[-1] == sorted([BTD, BFTD, BF2, BOFF])
    assert body["cycle"] == {"ran": True} and len(cycles) == 1
    e = await _call(app, "POST", "/api/v1/admin/federation/partners/withdraw", json={"trust_domain": QTD,
                                                                                    "emergency": True})
    assert e.status_code == 200 and (e.json()["drain_reason"], e.json()["drain_sunset_seconds"]) == ("emergency", 0)
    assert stops[-1] == sorted([QTD, QFTD])
    async with two.mk() as db:          # the cycle this test stubbed would sever Q at once: one step does
        assert (await _step(db, two))[QTD]["to"] == fl.TREATY_SEVERED
        await db.commit()
    for td in (QTD, "nobody.example.org"):
        gone = await _call(app, "POST", "/api/v1/admin/federation/partners/withdraw", json={"trust_domain": td})
        assert gone.status_code == 404 and "holds no opt-in" in gone.text, (td, gone.text)
    page = (await _call(app, "GET", "/api/v1/admin/federation/partners")).json()
    q = {o["trust_domain"]: o for o in page["opt_ins"]}[QTD]
    assert (q["treaty"], q["sever_reason"], q["sever_report"]["spire_left"]) == \
        (fl.TREATY_SEVERED, "the emergency withdrawal severs at once", [])
    bad = await _call(app, "POST", "/api/v1/admin/federation/partners/withdraw", json={"trust_domain": BTD,
                                                                                      "emergency": "soon"})
    assert bad.status_code == 422


async def test_the_partners_page_says_when_the_teg_cannot_be_read(two, monkeypatch):
    from agentvault_registry.routers import federation_licence as route

    async def _fx_peers():
        return {"error": "this frame's TEG answered HTTP 503"}
    monkeypatch.setattr(route, "_teg_fx_peers", _fx_peers)
    page = (await _call(_app(two.mk, route), "GET", "/api/v1/admin/federation/partners")).json()
    assert page["fx_peers_error"] == "this frame's TEG answered HTTP 503" and page["fx_window_hours"] is None
    assert all(f_["fx_cap"] is None for o in page["opt_ins"] for f_ in o["frames"])


async def test_a_dead_letter_read_that_fails_is_reported_on_its_root_and_costs_the_page_nothing_else(two, monkeypatch):
    m = _pt()
    from agentvault_registry.routers import federation_licence as route
    real = m.open_dead_letters

    async def letters(db, ptd):
        if ptd == BTD:
            await db.execute(text("SELECT no_such_column FROM fx_route_dead_letters"))
        return await real(db, ptd)

    async def _fx_peers():
        return {"window_hours": 24, "peers": []}
    monkeypatch.setattr(m, "open_dead_letters", letters)
    monkeypatch.setattr(route, "_teg_fx_peers", _fx_peers)
    r = await _call(_app(two.mk, route), "GET", "/api/v1/admin/federation/partners")
    assert r.status_code == 200, r.text
    b, q = r.json()["opt_ins"]
    assert (b["trust_domain"], b["open_dead_letters"], b["open_dead_letter_count"], b["open_dead_letters_error"]) == \
        (BTD, None, None, "ProgrammingError"), b
    assert {f_["trust_domain"] for f_ in b["frames"]} == {BTD, BFTD, BF2, BOFF}, b
    assert (q["trust_domain"], q["open_dead_letter_count"], q.get("open_dead_letters_error")) == (QTD, 0, None), q


# --- the migration -----------------------------------------------------------------------------------------------------

_TREATY_COLUMNS = ("drain_started_at", "drain_reason", "drain_by", "drain_note", "drain_sunset_seconds", "severed_at",
                   "sever_reason", "sever_report")


async def test_migration_0318_adds_the_treatys_columns_twice_without_harm_and_its_downgrade_keeps_them(mk, monkeypatch):
    import importlib.util
    import pathlib
    path = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0318_partner_treaty_states.py"
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert (mig.revision, mig.down_revision) == ("0318_partner_treaty_states", "0317_fx_dead_letter_cross_root")
    engine = create_async_engine(URL)
    try:
        async with engine.begin() as c:            # the schema of the image before this one
            await c.execute(text("ALTER TABLE federation_partner_opt_ins " +
                                 ", ".join(f"DROP COLUMN {col}" for col in _TREATY_COLUMNS)))
        for _ in range(2):
            async with engine.begin() as c:
                await c.run_sync(_migration_runner("0318_partner_treaty_states", "upgrade"))
        async with engine.begin() as c:
            await c.run_sync(_migration_runner("0318_partner_treaty_states", "downgrade"))   # keeps every column
        async with engine.connect() as c:
            cols = {r[0]: r[1] for r in (await c.execute(text(
                "SELECT column_name, data_type FROM information_schema.columns WHERE table_schema = 'public' "
                "AND table_name = 'federation_partner_opt_ins'"))).all()}
    finally:
        await engine.dispose()
    assert set(cols) == set(models.Base.metadata.tables["federation_partner_opt_ins"].columns.keys())
    assert (cols["drain_started_at"], cols["sever_report"], cols["drain_sunset_seconds"]) == \
        ("timestamp with time zone", "jsonb", "integer")
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", FTD)
    async with mk() as db:                         # the rows the code writes fit the migrated table
        row = await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash="ab" * 32, by=1)
        fl.start_drain(row, "withdrawn", 60, by=1, note="ended")
        row.severed_at, row.sever_reason, row.sever_report = _now(), "test", {"rows": [], "spire_left": []}
        await db.commit()
    async with mk() as db:
        back = await _opt_in(db, BTD)
        assert (back.drain_reason, back.drain_sunset_seconds, back.drain_by, back.sever_report["rows"]) == \
            ("withdrawn", 60, 1, [])
