"""V0685 85-B3: a treaty's states on this frame, per partner root, moved only by signed acts.

  active    this frame's opt-in to the partner root stands (federation_licence.opt_in_partner) and nothing asks it to
            drain.
  draining  from a signed act: this frame's administrator withdraws its opt-in (an emergency withdrawal drains with a
            sunset of 0), this network's list revokes its partner certificate for the root, or the partner root's own
            verified list revokes its partner certificate for this network (federation_licence.drain_due). The frames of
            the root read `draining`: no new swap starts either way, and moves already started settle (the TEG still
            answers a draining frame's replays of its own moves).
  severed   once no open FX dead letter names the partner root and the drain has lasted settle_seconds(), or once the
            sunset has passed (at once for a sunset of 0). The frames of the root read `revoked`; their SPIRE federation
            relationship and bundle are deleted through the frame trust manager (relationship first, as the revoke
            route does); their peer rows go INACTIVE with a guarded reason (never deleted, never revived) and keep their
            type, so the ledger keeps fencing them; the opt-in is withdrawn. What the sever did is kept on the opt-in row
            (sever_report); a SPIRE step that failed is retried by the next step.

A failed read is no act: an unreachable partner, or a list past its max age, moves nothing. The licence cycle runs
treaty_step after it refreshed the partner roots' lists and before it judges the peers, so that cycle's verdicts already
read the new states.
"""
from __future__ import annotations

import datetime as _dt
import logging
import os
from typing import Any, Dict, List, Optional

from . import federation_licence as fl

logger = logging.getLogger(__name__)

SEVER_DEACTIVATION_REASON = "partner_severed"   # in crud_peer_registry.PEER_DEACTIVATION_GUARD_REASONS: never revived
SETTLE_SECONDS_DEFAULT = 600


def settle_seconds() -> int:
    """How long a drain lasts at least before it may sever early (no open dead letter names the partner): a swap whose
    first leg ran just before the drain began finishes its legs within it. PARTNER_TREATY_SETTLE_SECONDS, 0 to 86400;
    the sunset still bounds it (a sunset shorter than this severs at the sunset)."""
    try:
        value = int(os.getenv("PARTNER_TREATY_SETTLE_SECONDS", str(SETTLE_SECONDS_DEFAULT)))
    except ValueError:
        value = SETTLE_SECONDS_DEFAULT
    return max(0, min(value, 86400))


def _aware(value: Optional[_dt.datetime]) -> Optional[_dt.datetime]:
    if value is None:
        return None
    return value.replace(tzinfo=_dt.timezone.utc) if value.tzinfo is None else value


def sever_due(row: Any, *, open_dead_letters: Optional[int], now: _dt.datetime,
              open_items: Optional[Dict[str, Optional[int]]] = None) -> Optional[str]:
    """Why a draining treaty severs now, None while it keeps draining. The sunset decides first (0: at once); before it,
    a drain that has lasted settle_seconds() with no open FX dead letter naming the partner severs early. V0686 86-AG:
    `open_items` is what each act still holds toward the partner root ({act: count}, treaty_acts.open_item_counts: live
    audit grants, open reservations); an act with one or more open items holds off the early sever, and so does an act
    whose count could not be read. An unreadable count (None) never severs early, and the sunset still ends everything.
    Pure."""
    if fl.treaty_state_of(row) != fl.TREATY_DRAINING:
        return None
    began = _aware(getattr(row, "drain_started_at", None))
    if began is None:
        return None
    sunset = getattr(row, "drain_sunset_seconds", None)
    sunset = fl.DRAIN_SUNSET_DEFAULT_SECONDS if sunset is None else max(0, int(sunset))
    age = (now - began).total_seconds()
    if age >= sunset:
        return ("the emergency withdrawal severs at once" if sunset == 0
                else f"the drain's sunset of {sunset} s has passed")
    if open_dead_letters == 0 and age >= min(settle_seconds(), sunset):
        held = {act: n for act, n in (open_items or {}).items() if n is None or n > 0}
        if held:
            return None
        return ("no open FX dead letter names the partner root" if not open_items
                else "no open FX dead letter and no open act item names the partner root")
    return None


def sunset_at(row: Any) -> Optional[_dt.datetime]:
    """V0686 86-TX: when a draining treaty ends at the latest (sever_due may end it sooner); None for one that does not drain. Pure."""
    began = _aware(getattr(row, "drain_started_at", None))
    if began is None or fl.treaty_state_of(row) != fl.TREATY_DRAINING:
        return None
    sunset = getattr(row, "drain_sunset_seconds", None)
    return began + _dt.timedelta(seconds=fl.DRAIN_SUNSET_DEFAULT_SECONDS if sunset is None else max(0, int(sunset)))


async def draining_until(db) -> Dict[str, float]:
    """V0686 86-TX: {trust domain: when its treaty with this frame ends at the latest, epoch seconds} for every frame of a partner root
    whose treaty drains here. Read from the opt-ins, so the end is known from the withdrawal on."""
    ends = {ptd: sunset_at(row) for ptd, row in (await fl.newest_opt_ins(db)).items()}
    if not any(ends.values()):
        return {}
    roots = await fl.partner_root_domains(db)
    return {td: at.timestamp() for ptd, at in ends.items() if at is not None for td in await frame_domains_of_root(db, ptd, roots)}


async def open_dead_letters(db, ptd: str) -> List[Dict[str, Any]]:
    """The FX dead letters of swaps into frames of the partner root `ptd` that are neither resolved nor closed: their
    cross-root stamp (migration 0317) names the root as `host_root`."""
    from sqlalchemy import text
    rows = (await db.execute(text(
        "SELECT id, route_id, amount, currency, phase, status, swap_stage, created_at FROM fx_route_dead_letters "
        "WHERE cross_root ->> 'host_root' = :ptd AND resolved_at IS NULL AND closed_at IS NULL "
        "ORDER BY created_at"), {"ptd": fl.normalize_trust_domain(ptd)})).all()
    return [{"id": r[0], "route_id": r[1], "amount": str(r[2]), "currency": r[3], "phase": r[4], "status": r[5],
             "swap_stage": r[6], "created_at": r[7].isoformat() if r[7] is not None else None} for r in rows]


def subjects_of(ctx: Any) -> frozenset:
    """The trust domains the partner root's own verified list names for its frames, operators and genesis
    (PartnerRoot.list_subjects), never one this network holds. Empty without a context."""
    if ctx is None:
        return frozenset()
    return frozenset(getattr(ctx, "list_subjects", None) or ()) - frozenset(getattr(ctx, "held_trust_domains", None) or ())


async def rows_of_root(db, ptd: str, roots: Any, subjects: Any = None) -> List[Any]:
    """The peer rows of the frames of the partner root `ptd`, in any status: first every row this frame recorded under the
    root when it federated with it (partner_root, migration 0319), whatever its type and verdict now; then rows typed
    partner or holding a partner verdict, recorded under no root, that are the root's own genesis row, or whose trust
    domain the root's own list names (`subjects`: subjects_of), or whose card names the root
    (federation_licence.partner_root_of_card). A row recorded under another root is never this root's."""
    from sqlalchemy import or_, select
    from .. import models
    ptd = fl.normalize_trust_domain(ptd)
    rows = (await db.execute(select(models.PeerRegistry).where(or_(
        models.PeerRegistry.partner_root == ptd,
        models.PeerRegistry.peer_type == fl.PARTNER,
        models.PeerRegistry.licence_state.in_(fl.PARTNER_VERDICTS))).order_by(models.PeerRegistry.id))).scalars().all()
    return [r for r in rows if _root_of_row(r, roots, ptd=ptd, subjects=subjects) == ptd]


def _root_of_row(row: Any, roots: Any, *, ptd: str, subjects: Any = None) -> Optional[str]:
    """The partner root a peer row belongs to as far as this frame can tell: the root recorded on it; else `ptd` when the
    row is the root's genesis row, or its trust domain is in `subjects` (the root's own list), or its card names `ptd`;
    else the root its card names. None when it cannot be told. Pure."""
    recorded = fl.normalize_trust_domain(getattr(row, "partner_root", None) or "")
    if recorded:
        return recorded
    named = {fl.normalize_trust_domain(str(t)) for t in (subjects or ())} - {""}
    td = fl.normalize_trust_domain(getattr(row, "trust_domain", ""))
    if td == ptd or td in named:
        return ptd
    if td and td in {fl.normalize_trust_domain(str(t)) for t in (roots or ())}:
        return td
    return fl.partner_root_of_card(getattr(row, "cached_registry_card", None), roots) or None


async def unattributed_rows(db, roots: Any, *, known: Any = None) -> List[Any]:
    """Peer rows typed partner or holding a partner verdict, in any status, that belong to no partner root this frame can
    tell (_root_of_row with no root's list, and a trust domain not in `known`: the trust domains the opted-in roots' own
    lists name). A sever names them in its report and leaves them as they are, so the issuer binding they keep on stays
    on."""
    from sqlalchemy import or_, select
    from .. import models
    known_tds = {fl.normalize_trust_domain(str(t)) for t in (known or ())} - {""}
    rows = (await db.execute(select(models.PeerRegistry).where(or_(
        models.PeerRegistry.peer_type == fl.PARTNER,
        models.PeerRegistry.licence_state.in_(fl.PARTNER_VERDICTS))).order_by(models.PeerRegistry.id))).scalars().all()
    return [r for r in rows if fl.normalize_trust_domain(getattr(r, "trust_domain", "")) not in known_tds
            and _root_of_row(r, roots, ptd="") is None]


async def severed_row_ids(db) -> frozenset:
    """The ids of every peer row a treaty's sever on this frame ended (each severed opt-in's sever_report rows), in any
    status and with any reason now: an already INACTIVE row kept its own reason when it was severed."""
    from sqlalchemy import select
    from .. import models
    reports = (await db.execute(select(models.FederationPartnerOptIn.sever_report).where(
        models.FederationPartnerOptIn.severed_at.is_not(None)))).scalars().all()
    out = set()
    for rep in reports:
        for rid in ((rep or {}).get("rows") or []) if isinstance(rep, dict) else []:
            if isinstance(rid, int):
                out.add(rid)
    return frozenset(out)


async def row_was_severed(db, row: Any) -> bool:
    """Did a treaty's sever end this peer row (its deactivation reason, or a sever's report names it)? Such a row is
    never revived as a plain frame: a new federation with its root goes through the partner path with a live opt-in."""
    if row is None:
        return False
    if (getattr(row, "deactivated_reason", "") or "") == SEVER_DEACTIVATION_REASON:
        return True
    rid = getattr(row, "id", None)
    return rid is not None and rid in await severed_row_ids(db)


async def frame_domains_of_root(db, ptd: str, roots: Any, subjects: Any = None) -> List[str]:
    """The trust domains of the partner root `ptd`'s frames this registry holds a row of (rows_of_root), and the root's
    own: what this frame's TEG is asked to stop."""
    ptd = fl.normalize_trust_domain(ptd)
    rows = await rows_of_root(db, ptd, roots, subjects)
    return sorted(({fl.normalize_trust_domain(getattr(r, "trust_domain", "")) for r in rows} | {ptd}) - {""})


TEG_STOP_PATH = "/admin/licence/partner-stop"


async def stop_on_teg(trust_domains: List[str], *, seconds: Optional[int] = None, ended: bool = False) -> Dict[str, Any]:
    """Ask this frame's TEG to stop the new moves and reserve reads of these partner frames at once, on every worker
    (its route keeps them in its database until a time and reads this registry's verdicts again). A move such a frame
    already made is still answered there. Never raises: a TEG that cannot be reached stops them at its next read of this
    registry's verdicts (TEG_LICENCE_REFRESH_SECONDS), as before.

    V0686 86-TX: while a treaty winds down the TEG still makes the moves it reserved room for before. `ended` (a severed treaty, an
    emergency withdrawal) stops those too, and closes what these frames hold reserved there."""
    tds = sorted({fl.normalize_trust_domain(t) for t in (trust_domains or [])} - {""})[:64]
    if not tds:
        return {"asked": False, "why": "no partner frame to stop"}
    body: Dict[str, Any] = {"trust_domains": tds}
    if seconds is not None:
        body["seconds"] = int(seconds)
    if ended:
        body["ended"] = True
    try:
        from ..routers.teg_integration import TEG_ADMIN_API_KEY, TEG_API_BASE_URL, TEG_API_V1_PREFIX, _get_teg_client
        resp = await _get_teg_client().post(f"{TEG_API_BASE_URL}{TEG_API_V1_PREFIX}{TEG_STOP_PATH}", json=body,
                                            headers={"Authorization": f"Bearer {TEG_ADMIN_API_KEY}"}, timeout=10.0)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[partner-treaty] this frame's TEG was not reached to stop %s: %s", tds, type(exc).__name__)
        return {"asked": True, "ok": False, "trust_domains": tds, "error": type(exc).__name__}
    out: Dict[str, Any] = {"asked": True, "ok": resp.status_code == 200, "status": resp.status_code,
                           "trust_domains": tds}
    if resp.status_code == 200:
        try:
            out["refreshed"] = bool((resp.json() or {}).get("refreshed"))
        except ValueError:
            out["refreshed"] = None
    else:
        out["error"] = (resp.text or "")[:200]
        logger.warning("[partner-treaty] this frame's TEG answered %s to the stop of %s", resp.status_code, tds)
    return out


async def after_commit(summary: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """After the licence cycle committed: the frames of every treaty that cycle moved to draining or severed are stopped
    on this frame's TEG at once (stop_on_teg; those of a severed one as ended). None when no treaty moved."""
    steps = (summary or {}).get("treaties") or {}
    stops: Dict[str, List[str]] = {fl.TREATY_DRAINING: [], fl.TREATY_SEVERED: []}
    for step in steps.values():
        if isinstance(step, dict) and step.get("notices"):   # V0686 86-AG: the audited side's notices, owed once the sever committed
            try:
                from . import audit_grants as ag
                ag.send_notices(step.pop("notices"))
            except Exception as exc:  # noqa: BLE001
                step.pop("notices", None)
                logger.warning("[partner-treaty] the notices of the revoked audit grants were not sent: %s", type(exc).__name__)
        if isinstance(step, dict) and step.get("to") in stops:
            stops[step["to"]].extend(step.get("stop") or [])
    answers = []
    if stops[fl.TREATY_SEVERED]:
        answers.append(await stop_on_teg(stops[fl.TREATY_SEVERED], ended=True))
    if stops[fl.TREATY_DRAINING]:
        answers.append(await stop_on_teg(stops[fl.TREATY_DRAINING]))
    if len(answers) < 2:
        return answers[0] if answers else None
    shown = next((a for a in answers if not a.get("ok")), answers[0])   # one answer for both: the one that did not go through, if any
    return {**shown, "trust_domains": sorted({td for a in answers for td in a.get("trust_domains") or []})}


async def _cut_spire(manager, tds: List[str]) -> Dict[str, Dict[str, Any]]:
    from ..routers.frame_invitations import revoke_spire_federation
    out: Dict[str, Dict[str, Any]] = {}
    for td in tds:
        try:
            relationship, bundle = await revoke_spire_federation(manager, td)
            out[td] = {"relationship": bool(relationship.ok), "relationship_message": str(relationship.message)[:200],
                       "bundle": bool(bundle.ok), "bundle_message": str(bundle.message)[:200]}
        except Exception as exc:  # noqa: BLE001 - reported, and retried by the next step
            out[td] = {"relationship": False, "bundle": False, "error": type(exc).__name__}
    return out


def _spire_left(spire: Dict[str, Dict[str, Any]]) -> List[str]:
    return sorted(td for td, r in (spire or {}).items() if not (r.get("relationship") and r.get("bundle")))


async def sever(db, row: Any, ptd: str, *, why: str, roots: Any, subjects: Any = None, manager=None,
                now: Optional[_dt.datetime] = None, known: Any = None,
                notices_out: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Sever this frame's treaty with the partner root `ptd` (its opt-in row `row`): every frame row of the root goes
    INACTIVE and reads `revoked`, the SPIRE relationship and bundle of each of their trust domains are deleted, and the
    opt-in is withdrawn. A partner row it cannot attribute to any root (unattributed_rows; `known`: the trust domains the
    roots' own lists name) is named in the report and left as it is. Returns the report it keeps on the row. V0686 86-AG: the live audit
    grants of the root's frames are revoked in the same transaction (the report counts them); the notices the audited side is owed are
    appended to `notices_out`, for after_commit. V0686 86-TX: what this frame holds reserved on their ledgers is given back while they can
    still be reached, and ends here in the same transaction."""
    from sqlalchemy import select
    from .. import models
    from .frame_trust_manager import get_frame_trust_manager
    now = now or fl._now()
    ptd = fl.normalize_trust_domain(ptd)
    rows = await rows_of_root(db, ptd, roots, subjects)
    sentence = f"this frame's treaty with {ptd} is severed ({why})"
    tds = sorted({fl.normalize_trust_domain(getattr(r, "trust_domain", "")) for r in rows} - {""})
    given_back = await _give_back(db, ptd, tds)
    spire = await _cut_spire(manager or get_frame_trust_manager(), tds)
    deactivated = []
    for r in rows:
        r.licence_state, r.licence_reason, r.licence_checked_at = "revoked", sentence[:240], now
        if (getattr(r, "status", "") or "").upper() == "ACTIVE":
            r.status, r.deactivated_reason, r.deactivated_at = "INACTIVE", SEVER_DEACTIVATION_REASON, now
            deactivated.append(r.id)
    ids = [r.id for r in rows]
    # V0686 86-AG: every live audit grant to an auditor homed on a frame of this root ends with the treaty, in this transaction (reading what
    # the sever wrote: the rows above are INACTIVE and revoked); a failure leaves them to the next step, which revokes again until none is left
    grants_revoked, grants_unrevoked, notices = await _end_grants(db, ptd, tds, now)
    reservations_ended = await _end_reservations(db, ptd, tds)
    # V0685 85-B3: a partner row this sever cannot attribute to any root is named, and left as it is (typed partner or
    # holding a partner verdict, it keeps the issuer binding on)
    try:
        async with db.begin_nested():
            loose = [r.id for r in await unattributed_rows(db, roots, known=known) if r.id not in ids]
    except Exception as exc:  # noqa: BLE001 - the sever stands; the report says the count was not read
        logger.warning("[partner-treaty] the unattributed partner rows could not be read: %s", type(exc).__name__)
        loose = None
    if ids:
        invs = (await db.execute(select(models.FrameInvitation).where(
            models.FrameInvitation.peer_registry_id.in_(ids),
            models.FrameInvitation.status.in_(("approved", "completed"))))).scalars().all()
        for inv in invs:
            inv.status, inv.revoked_at, inv.revoked_reason = "revoked", now, sentence[:2000]
    report = {"severed_at": now.isoformat(), "why": why, "rows": ids, "deactivated": deactivated,
              "trust_domains": tds, "spire": spire, "spire_left": _spire_left(spire), "unattributed": loose,
              "grants_revoked": grants_revoked, "grants_unrevoked": grants_unrevoked}
    if given_back or reservations_ended != 0:
        report["reservations_ended"], report["reservations_given_back"] = reservations_ended, given_back
    row.severed_at = now
    row.withdrawn_at = row.withdrawn_at or now
    row.withdrawn_reason = row.withdrawn_reason or (row.drain_note or why)[:240]
    row.sever_reason = why[:240]
    row.sever_report = report
    await db.flush()
    logger.warning("[partner-treaty] severed the treaty with %s (%s): %d row(s) INACTIVE, SPIRE left %s", ptd, why,
                   len(deactivated), report["spire_left"] or "none")
    if loose:
        logger.warning("[partner-treaty] the sever of %s could not attribute the partner rows %s to any root: they are "
                       "left as they are, and the issuer binding stays on", ptd, loose)
    await _emit_severed(rows, ptd, sentence, spire, now)
    if notices_out is not None:
        notices_out.extend(notices)   # sent by after_commit; never part of the report, which is stored on the opt-in row
    return report


def grant_reason(ptd: str) -> str:
    return f"the treaty with {fl.normalize_trust_domain(ptd)} is severed"


async def _end_grants(db, ptd: str, tds: List[str], now: _dt.datetime):
    """(grants revoked, grants a failure left live, the notices owed) for a sever of the treaty with `ptd`: audit_grants.revoke_for_frames in a
    savepoint of its own, so a failed read costs the sever nothing."""
    try:
        from . import audit_grants as ag
        async with db.begin_nested():
            grants = await ag.revoke_for_frames(db, list(tds) + [ptd], reason=grant_reason(ptd), now=now)
            notices = await ag.severed_notices(db, grants, ptd)
        return len(grants), False, notices
    except Exception as exc:  # noqa: BLE001 - the sever stands; the step for a severed treaty revokes again
        logger.warning("[partner-treaty] the audit grants of the severed treaty with %s were not revoked now: %s", ptd, type(exc).__name__)
        return 0, True, []


async def _give_back(db, ptd: str, tds: List[str]) -> Dict[str, str]:
    """V0686 86-TX: before the trust with a root's frames is cut, tell their ledgers what this frame still holds reserved there
    (cross_root_reservations.give_back_before_sever): {frame: what it answered}, empty when nothing is held. A ledger that is not reached
    closes them when its own side of the treaty ends. Never raises, and a failed read costs the sever nothing."""
    try:
        from . import cross_root_reservations as crr
        async with db.begin_nested():
            return await crr.give_back_before_sever(db, tds)
    except Exception as exc:  # noqa: BLE001 - the sever stands
        logger.warning("[partner-treaty] what is reserved with frames of %s was not given back: %s", ptd, type(exc).__name__)
        return {}


async def _end_reservations(db, ptd: str, tds: List[str]) -> Optional[int]:
    """How many promised payouts to the root's frames end with the treaty, in the sever's transaction; None when they could not be ended now:
    the step for a severed treaty ends them again. A payout that was running when it ended is kept as paid if it was made."""
    try:
        from . import cross_root_reservations as crr
        async with db.begin_nested():
            return await crr.end_frames(list(tds) + [ptd], grant_reason(ptd), db=db, told=True)
    except Exception as exc:  # noqa: BLE001 - the sever stands
        logger.warning("[partner-treaty] the reservations of the severed treaty with %s were not ended now: %s", ptd, type(exc).__name__)
        return None


async def _emit_severed(rows: List[Any], ptd: str, sentence: str, spire: Dict[str, Dict[str, Any]],
                        now: _dt.datetime) -> None:
    """One FrameFederationRevoked per row, the same event the revoke route emits (its reactor propagates a webhook). Its
    reason is a code (V0687 87-EV); the sentence with the cause is on the row and on the treaty."""
    try:
        from ..event_emitter import get_event_emitter
        emitter = get_event_emitter()
        for r in rows:
            td = fl.normalize_trust_domain(getattr(r, "trust_domain", ""))
            await emitter.emit(event_type="FrameFederationRevoked", aggregate_id=f"peer_registry:{r.id}",
                               aggregate_type="PeerRegistry",
                               data={"peer_id": r.id, "peer_name": getattr(r, "name", None), "trust_domain": td,
                                     "reason": "treaty_severed", "partner_root": ptd,
                                     "spire_relationship_remove_ok": bool((spire.get(td) or {}).get("relationship")),
                                     "spire_bundle_remove_ok": bool((spire.get(td) or {}).get("bundle")),
                                     "revoked_at": now.isoformat()})
    except Exception as exc:  # noqa: BLE001 - the sever stands; the event is its audit trail only
        logger.warning("[partner-treaty] the sever of %s emitted no event (%s): %s", ptd, sentence, type(exc).__name__)


async def retry_spire(db, row: Any, *, manager=None) -> Optional[Dict[str, Any]]:
    """For a severed treaty whose report names SPIRE steps left: run them again. None when nothing is left."""
    from .frame_trust_manager import get_frame_trust_manager
    report = dict(getattr(row, "sever_report", None) or {})
    left = list(report.get("spire_left") or [])
    if not left:
        return None
    again = await _cut_spire(manager or get_frame_trust_manager(), left)
    spire = dict(report.get("spire") or {})
    spire.update(again)
    report["spire"], report["spire_left"] = spire, _spire_left(spire)
    report["retried_at"] = fl._now().isoformat()
    row.sever_report = report
    await db.flush()
    return report


async def _revoke_late_grants(db, row: Any, ptd: str, now: _dt.datetime):
    """(count, notices) when this step revoked a live audit grant to a frame of a severed treaty's root, else None. The frames are the ones the
    sever's report names, with the root's own trust domain. Never raises: the next step tries again."""
    try:
        report = getattr(row, "sever_report", None) or {}
        tds = list(report.get("trust_domains") or []) + [ptd]
        from . import audit_grants as ag
        async with db.begin_nested():
            grants = await ag.revoke_for_frames(db, tds, reason=grant_reason(ptd), now=getattr(row, "severed_at", None) or now)
            notices = await ag.severed_notices(db, grants, ptd) if grants else []
        if not grants:
            return None
        logger.warning("[partner-treaty] revoked %d audit grant(s) issued to frames of %s after its sever", len(grants), ptd)
        return len(grants), notices
    except Exception as exc:  # noqa: BLE001
        logger.warning("[partner-treaty] the audit grants of the severed treaty with %s were not read: %s", ptd, type(exc).__name__)
        return None


async def _reload_expired(db) -> None:
    """A savepoint that rolled back expired the objects changed inside it, and an async session cannot load them on a
    plain attribute read: load them again here, before the cycle reads its peer rows."""
    from sqlalchemy import inspect
    for obj in list(db.sync_session.identity_map.values()):
        if inspect(obj).expired_attributes:
            await db.refresh(obj)


async def treaty_step(db, *, partners: Dict[str, Any], roots: Any = None, manager=None,
                      now: Optional[_dt.datetime] = None) -> Dict[str, Any]:
    """One step of every treaty on this frame (`partners`: federation_licence.partner_roots). An active treaty a signed
    act asks to drain begins to drain with its terms' sunset; a draining one severs once sever_due says so; a severed one
    whose SPIRE steps did not all succeed tries them again. Returns {partner root: what happened}. Never raises: each
    read and each change runs in its own savepoint, so one treaty's trouble (a failed statement included) is reported,
    rolled back alone and leaves the others and the rest of the cycle alone; a drain that began stays begun when its
    sever then fails."""
    now = now or fl._now()
    out: Dict[str, Any] = {}
    try:
        async with db.begin_nested():
            treaties = await fl.newest_opt_ins(db)
            if roots is None:
                roots = await fl.partner_root_domains(db)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"the opt-ins could not be read: {type(exc).__name__}"}
    for ptd, row in sorted(treaties.items()):
        try:
            state = fl.treaty_state_of(row)
            ctx = (partners or {}).get(ptd)
            subjects = subjects_of(ctx)
            if state == fl.TREATY_ACTIVE:
                due = fl.drain_due(ctx, root_td=fl.genesis_trust_domain()) if ctx is not None else None
                if due is not None:
                    async with db.begin_nested():
                        fl.start_drain(row, due[0], fl.ctx_sunset_seconds(ctx), now=now)
                    out[ptd] = {"from": state, "to": fl.TREATY_DRAINING, "why": due[1], "stop": [ptd]}
                    state = fl.TREATY_DRAINING
                    async with db.begin_nested():
                        out[ptd]["stop"] = await frame_domains_of_root(db, ptd, roots, subjects)
            if state == fl.TREATY_DRAINING:
                try:
                    async with db.begin_nested():
                        count: Optional[int] = len(await open_dead_letters(db, ptd))
                except Exception as exc:  # noqa: BLE001 - an unreadable count never severs early
                    logger.warning("[partner-treaty] the dead letters naming %s could not be read: %s", ptd,
                                   type(exc).__name__)
                    count = None
                # V0686 86-AG: what each act still holds toward the root's frames (live audit grants, ...), WHATEVER ITS SWITCH SAYS: the switch
                # decides only about new things, and what is open waits. An act that is off and holds nothing is not named (the report and the
                # reason stay what V0685 wrote); one that holds something, or whose count could not be read, always is.
                items: Dict[str, Optional[int]] = {}
                try:
                    from . import treaty_acts
                    async with db.begin_nested():
                        frames = await frame_domains_of_root(db, ptd, roots, subjects)
                    async with db.begin_nested():
                        counted = await treaty_acts.open_item_counts(db, frames)
                    items = {a: n for a, n in counted.items() if n is None or n > 0 or treaty_acts.mode(a) != treaty_acts.OFF}
                except Exception as exc:  # noqa: BLE001 - an unreadable count never severs early
                    logger.warning("[partner-treaty] the open acts toward %s could not be counted: %s", ptd,
                                   type(exc).__name__)
                    items = {"unreadable": None}
                why = sever_due(row, open_dead_letters=count, open_items=items, now=now)
                if why:
                    known = set().union(*(subjects_of(c) for c in (partners or {}).values()))
                    owed: List[Dict[str, Any]] = []
                    async with db.begin_nested():
                        report = await sever(db, row, ptd, why=why, roots=roots, subjects=subjects, manager=manager,
                                             now=now, known=known, notices_out=owed)
                    out[ptd] = {"from": out.get(ptd, {}).get("from", state), "to": fl.TREATY_SEVERED, "why": why,
                                "spire_left": report["spire_left"],
                                "stop": sorted(set(report["trust_domains"]) | {ptd})}
                    if report.get("grants_revoked") or report.get("grants_unrevoked"):
                        out[ptd]["grants_revoked"] = report.get("grants_revoked", 0)
                    if owed:
                        out[ptd]["notices"] = owed
                elif ptd not in out:
                    out[ptd] = {"state": state, "open_dead_letters": count}
                    if items:
                        out[ptd]["open_items"] = items
            elif state == fl.TREATY_SEVERED:
                async with db.begin_nested():
                    again = await retry_spire(db, row, manager=manager)
                if again is not None:
                    out[ptd] = {"state": state, "spire_retried": True, "spire_left": again["spire_left"]}
                # V0686 86-AG: a grant issued in the very moment of the sever must not stay live: revoke again, every step, until none is left
                late = await _revoke_late_grants(db, row, ptd, now)
                if late is not None:
                    out[ptd] = {**(out.get(ptd) or {"state": state}), "grants_revoked": late[0]}
                    if late[1]:
                        out[ptd]["notices"] = late[1]
                # V0686 86-TX: nor may a reservation that was asked for in that moment stay open
                frames = list((getattr(row, "sever_report", None) or {}).get("trust_domains") or [])
                ended = await _end_reservations(db, ptd, frames)
                if ended:
                    out[ptd] = {**(out.get(ptd) or {"state": state}), "reservations_ended": ended}
        except Exception as exc:  # noqa: BLE001 - reported; the next step tries again
            logger.warning("[partner-treaty] the treaty with %s could not be stepped: %s", ptd, type(exc).__name__)
            out[ptd] = {**(out.get(ptd) or {}), "error": type(exc).__name__}
            try:
                await _reload_expired(db)
            except Exception as again:  # noqa: BLE001 - the cycle's own reads report a database that is gone
                logger.warning("[partner-treaty] the rows a rolled-back step changed were not loaded again: %s",
                               type(again).__name__)
    return out


__all__ = ["SEVER_DEACTIVATION_REASON", "settle_seconds", "sever_due", "sunset_at", "draining_until", "open_dead_letters", "subjects_of", "rows_of_root",
           "unattributed_rows", "severed_row_ids", "row_was_severed", "frame_domains_of_root", "stop_on_teg", "after_commit", "sever", "retry_spire", "treaty_step"]
