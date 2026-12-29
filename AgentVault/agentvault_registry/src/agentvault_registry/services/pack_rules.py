"""V0673 73-P1 (order gwo_7391033ce6873b33b6b47f4f; DESIGN_2026-11-21_COMPLIANCE_PACKS_ACT.md sections 3.1 and 7): the ONE reader of an organization's stored compliance packs.

A pack is applied by the content-change rail to organizations.settings.compliance_packs[<name>] (services/content_changes, checked by services/compliance_packs). A rail that acts on a pack
reads it here, never the settings key itself, so the tripwire (tests/test_content_changes_checker_v0667.py) names every module that reads packs and every rail that calls this one.

  active()                        the frame's switch is not off (COMPLIANCE_PACKS_MODE); off is byte-inert: a caller asks this first and reads nothing more
  rule_entries(settings, rule)    every pack of the organization that carries the rule, in name order, as (pack, values, mode): mode is the rule's EFFECTIVE mode
                                  (the lower of the frame's and the rule's own; a pack stored before V0673 carries none and reads as shadow); an entry whose mode is
                                  off is left out, so under the frame's off the list is empty; values are the rule's fields without its mode, each capped by what the
                                  frame can honor (retention.audit_log_days at most the frame's audit retention, for a pack stored before the cap)

Which entry wins when two packs carry the same rule is the rail's question (the strictest, rule by rule: the lowest threshold, the shortest window, the regions every pack
allows), answered by the order that builds that rail. P1 builds the reader and no rail calls it yet: every pack is still a declaration.
"""
from __future__ import annotations

from typing import Any, Dict, List, NamedTuple, Optional

from . import compliance_packs as cp

SETTINGS_KEY = "compliance_packs"      # organizations.settings.compliance_packs: {name: rules}, the content-change rail's one writer (content_changes.COMPLIANCE_PACKS)


class RuleEntry(NamedTuple):
    pack: str
    values: Dict[str, Any]
    mode: str                          # shadow or enforce


def active(frame: Optional[str] = None) -> bool:
    """True when the frame lets packs act at all (COMPLIANCE_PACKS_MODE shadow or enforce)."""
    return (frame if frame in cp.FRAME_MODES else cp.frame_mode()) != "off"


def enforcing(frame: Optional[str] = None) -> bool:
    """True when the frame's switch is enforce (a rail that must fail closed asks; shadow and off never refuse)."""
    return (frame if frame in cp.FRAME_MODES else cp.frame_mode()) == "enforce"


def packs_of(settings: Any) -> Dict[str, Dict[str, Any]]:
    """The organization's stored packs by name; anything that is not a pack's shape is left out, never guessed into one."""
    packs = settings.get(SETTINGS_KEY) if isinstance(settings, dict) else None
    if not isinstance(packs, dict):
        return {}
    return {name: rules for name, rules in packs.items() if isinstance(name, str) and isinstance(rules, dict)}


def rule_entries(settings: Any, rule: str, frame: Optional[str] = None, caps: Optional[Dict[str, int]] = None) -> List[RuleEntry]:
    """Each pack's `rule` with its effective mode, in name order; empty when the frame is off or no pack carries the rule."""
    if rule not in cp.RULES:
        raise ValueError(f"{rule!r} is not a pack rule: {', '.join(cp.RULES)}")
    f = frame if frame in cp.FRAME_MODES else cp.frame_mode()
    if f == "off":
        return []
    caps = cp.frame_caps() if caps is None else caps
    out: List[RuleEntry] = []
    for name in sorted(packs_of(settings)):
        body = packs_of(settings)[name].get(rule)
        if not isinstance(body, dict):
            continue
        mode = cp.effective_mode_for(rule, body, f)          # V0677 77-A11: under the rule's own ceiling (agreed_tests: the agreed tests' switch)
        if mode == "off":
            continue
        values = {k: v for k, v in body.items() if k != "mode"}
        for k, cap in caps.items():
            if isinstance(values.get(k), int) and not isinstance(values.get(k), bool) and values[k] > cap:
                values[k] = cap
        out.append(RuleEntry(name, values, mode))
    return out


# ── V0673 73-P8 (order gwo_841bc55bb8992cf5b34ad14e): what an organization's members read about its packs ──────────────────────────────────────────
# The organization page's one read: every rule of the closed vocabulary with the packs that carry it (own mode and EFFECTIVE mode, so the frame's switch
# shows), the five outcomes counted by rule over the last WINDOW_DAYS, and the holds (a hold IS the approval it asked: held = asked, released = consumed).
# Read-only: it writes nothing, and the packs it names are read here, in the one reader, never from the settings key by the route.

WINDOW_DAYS = 30
HOLDS_LIMIT = 50
ACT_FACT_KEYS = ("kind", "amount", "currency", "threshold", "counterparty", "ref", "not_asked", "reason", "role")   # an allow-list of an event's detail


def listed_rules(settings: Any, rules: Optional[Any] = None) -> List[str]:
    """V0677 77-A11: the rules the organization page lists, in the closed set's order: every rule a pack takes on this frame (compliance_packs.rules_taken),
    every rule one of its packs carries, and `rules` (the rules its record holds rows of in the window). While agreed tests are off and nothing of
    agreed_tests is stored, that is the four rules the page listed before the rule existed (the design's never-do 6)."""
    taken, packs, extra = set(cp.rules_taken()), packs_of(settings), set(rules or ())
    return [r for r in cp.RULES if r in taken or r in extra or any(isinstance(p.get(r), dict) for p in packs.values())]


def rules_view(settings: Any, frame: Optional[str] = None, caps: Optional[Dict[str, int]] = None, rules: Optional[Any] = None) -> List[Dict[str, Any]]:
    """Each rule with the packs that carry it: own mode, effective mode (the lower of the frame's and the rule's; `off` under the frame's off) and its values
    (the same caps the readers apply). Every rule listed (listed_rules: each rule of the closed set a pack takes here, carries or has rows of) is present,
    with no packs where none carries it."""
    f = frame if frame in cp.FRAME_MODES else cp.frame_mode()
    caps = cp.frame_caps() if caps is None else caps
    packs = packs_of(settings)
    out: List[Dict[str, Any]] = []
    for rule in listed_rules(settings, rules):
        entries: List[Dict[str, Any]] = []
        for name in sorted(packs):
            body = packs[name].get(rule)
            if not isinstance(body, dict):
                continue
            values = {k: v for k, v in body.items() if k != "mode"}
            for k, cap in caps.items():
                if isinstance(values.get(k), int) and not isinstance(values.get(k), bool) and values[k] > cap:
                    values[k] = cap
            entries.append({"pack": name, "own_mode": cp.rule_mode(body), "effective_mode": cp.effective_mode_for(rule, body, f), "values": values})
        out.append({"rule": rule, "packs": entries})
    return out


async def compliance_view(db: Any, org_id: str, settings: Any) -> Dict[str, Any]:
    """The whole read for one organization (see above)."""
    from sqlalchemy import text as _text
    frame = cp.frame_mode()
    rows = (await db.execute(_text(
        "SELECT rule, outcome, count(*) FROM org_compliance_events WHERE org_id = :o AND at >= now() - make_interval(days => :d) GROUP BY rule, outcome"),
        {"o": str(org_id), "d": WINDOW_DAYS})).all()
    shown = listed_rules(settings, {r[0] for r in rows})       # V0677 77-A11: the rules the page lists, and only those are counted
    counts: Dict[str, Dict[str, int]] = {r: {o: 0 for o in OUTCOMES} for r in shown}
    for rule, outcome, n in rows:
        if rule in counts and outcome in counts[rule]:
            counts[rule][outcome] = int(n)
    held = (await db.execute(_text(
        "SELECT approval_id, rule, pack, rail, at, detail FROM org_compliance_events WHERE org_id = :o AND outcome = 'held' AND approval_id IS NOT NULL "
        "ORDER BY at DESC, id DESC LIMIT :n"), {"o": str(org_id), "n": HOLDS_LIMIT})).all()
    released: Dict[str, Any] = {}
    if held:
        for aid, at in (await db.execute(_text(
                "SELECT approval_id, min(at) FROM org_compliance_events WHERE org_id = :o AND outcome = 'released' AND approval_id = ANY(:ids) GROUP BY approval_id"),
                {"o": str(org_id), "ids": [h[0] for h in held]})).all():
            released[aid] = at
    holds = []
    for aid, rule, pack, rail, at, detail in held:
        d = detail if isinstance(detail, dict) else {}
        holds.append({"approval_id": aid, "rule": rule, "pack": pack, "rail": rail, "at": at.isoformat() if at else None,
                      "status": "released" if aid in released else "held",
                      "released_at": released[aid].isoformat() if aid in released else None,
                      "act": {k: d[k] for k in ACT_FACT_KEYS if k in d}})
    return {"org_id": str(org_id), "frame_mode": frame, "active": frame != "off", "window_days": WINDOW_DAYS,
            "rules": rules_view(settings, frame, rules=shown), "counts": counts, "holds": holds}


# ── V0673 73-P2 (order gwo_8e7473d75d80ac7a4d59a92c; design 2 section 3.2 and amendment 2): approval_thresholds HOLDS ────────────────────────
#
# A payment, a contract or a treasury draw at or above an enforced threshold of the organization that owns the payer is HELD: 409, before any
# escrow (deny-only, so delta 0 by construction). The hold IS the approval it asks: it asks the organization's owner in the organization's room
# (services/chat_approvals, through the request route itself), bound to the act's sha256 (the rail, the organization, the payer, the amount, the
# currency, the counterparty, the reference and the act's Idempotency-Key). A retry of the same act (the same key) finds that approval by its
# client reference and, once it is approved, consumes it (one use) and passes; any other act has another sha256 and meets its own hold. Every
# decision is one row in org_compliance_events (record_event, the ONE writer): would_hold (shadow), held, released. Every write rides an ISOLATED
# session: a rail's own transaction is never committed or rolled back here (the organization door's day-budget lock is held until its post commits).

import logging as _logging
from decimal import Decimal as _Dec, InvalidOperation as _InvalidOp

_log = _logging.getLogger(__name__)

OUTCOMES = ("would_hold", "held", "released", "would_refuse", "refused")
HOLD_RULE = "approval_thresholds"
HOLD_FIELD = {"payment": "payment_amount", "contract": "contract_amount", "treasury_draw": "payment_amount"}
HOLD_TTL_S = 86400                     # how long a hold's approval stays decidable: one day

try:  # metrics are best-effort; observability never breaks the gate
    from prometheus_client import Counter as _Counter
    _DECISIONS = _Counter("compliance_pack_decisions_total", "Compliance pack decisions by rule and outcome", ["rule", "outcome"])
except Exception:  # pragma: no cover
    _DECISIONS = None


def _count(rule: str, outcome: str) -> None:
    if _DECISIONS is not None:
        try:
            _DECISIONS.labels(rule=rule, outcome=outcome).inc()
        except Exception:  # noqa: BLE001
            pass


async def record_event(db: Any, *, org_id: str, rule: str, pack: str, outcome: str, act_sha256: Optional[str] = None,
                       approval_id: Optional[str] = None, rail: Optional[str] = None, actor: Optional[str] = None,
                       detail: Optional[Dict[str, Any]] = None) -> None:
    """THE one writer of org_compliance_events (amendment 2): one row per decision. Append-only: nothing here or elsewhere updates a row."""
    if outcome not in OUTCOMES or rule not in cp.RULES:
        raise ValueError(f"an event is one of {OUTCOMES} on one of {cp.RULES}")
    from .. import models
    db.add(models.OrgComplianceEvent(org_id=str(org_id), rule=rule, pack=str(pack)[:40], outcome=outcome, act_sha256=act_sha256,
                                     approval_id=approval_id, rail=(rail or "")[:160] or None, actor=(actor or "")[:255] or None,
                                     detail=dict(detail or {})))
    await db.flush()
    _count(rule, outcome)


def plain(d: _Dec) -> str:
    """A Decimal as a person writes it (5000, 2.5), and as the act's facts carry it (one spelling per amount)."""
    s = format(d.normalize(), "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def act_facts(*, kind: str, rail: str, org_id: str, payer: str, amount: _Dec, currency: Optional[str], counterparty: Optional[str],
              ref: Optional[str], idempotency_key: Optional[str]) -> Dict[str, Any]:
    """The facts one approval releases: exactly one act. Its sha256 (act_sha256) is what the approval names."""
    return {"v": 1, "kind": kind, "rail": rail, "org": str(org_id), "payer": str(payer).lower(), "amount": plain(amount),
            "currency": currency or None, "counterparty": (str(counterparty).lower() if counterparty else None), "ref": ref or None,
            "idempotency_key": idempotency_key}


def act_sha256(facts: Dict[str, Any]) -> str:
    from . import chat_approvals as ca
    return ca.digest(facts)


def enforcing() -> bool:
    """Does this registry hold payments over an organization's pack (the switch is `enforce`)?"""
    return cp.frame_mode() == "enforce"


def payment_threshold(settings: Any) -> Optional[_Dec]:
    """The amount from which a payment of an organization with these settings is held, or None where no pack binds."""
    if not enforcing():
        return None
    binding = [t for e, t in thresholds(settings, HOLD_FIELD["payment"], frame=cp.frame_mode()) if e.mode == "enforce"]
    return min(binding) if binding else None


def threshold_hits(settings: Any, field: str, amount: _Dec, frame: Optional[str] = None, rule: str = HOLD_RULE) -> List[tuple]:
    """(entry, threshold) for every pack whose <rule>.<field> (approval_thresholds unless named: V0677 77-A11 asks agreed_tests.order_amount) is at or below
    the amount (0: every one), in name order."""
    return [(e, t) for e, t in thresholds(settings, field, frame, rule) if amount >= t]


def thresholds(settings: Any, field: str, frame: Optional[str] = None, rule: str = HOLD_RULE) -> List[tuple]:
    """(entry, threshold) for every pack that states <rule>.<field>, in name order."""
    out = []
    for e in rule_entries(settings, rule, frame=frame):
        raw = e.values.get(field)
        if raw is None or isinstance(raw, bool):
            continue
        try:
            out.append((e, _Dec(str(raw))))
        except (_InvalidOp, ValueError, TypeError):
            continue
    return out


async def org_of_agent(db: Any, agent_did: str) -> Optional[Dict[str, Any]]:
    """The organization that owns the agent (agents.organization_id), or None. Rides a SAVEPOINT, so a failed read never poisons the rail."""
    from sqlalchemy import text
    async with db.begin_nested():
        row = (await db.execute(text(
            "SELECT o.id, o.name, o.settings, o.owner_id FROM agents a JOIN organizations o ON o.id = a.organization_id "
            "WHERE a.did = CAST(:d AS VARCHAR) AND a.organization_id IS NOT NULL LIMIT 1"), {"d": agent_did})).first()
    return _org(row)


async def org_by_id(db: Any, org_id: str) -> Optional[Dict[str, Any]]:
    from sqlalchemy import text
    async with db.begin_nested():
        row = (await db.execute(text("SELECT id, name, settings, owner_id FROM organizations WHERE id = :o"), {"o": str(org_id)})).first()
    return _org(row)


def _org(row: Any) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    return {"id": str(row[0]), "name": row[1] or str(row[0]), "settings": row[2] if isinstance(row[2], dict) else {}, "owner_id": row[3]}


async def _isolated() -> Any:
    from agentvault_registry.database import get_async_session_maker
    return get_async_session_maker()()


def _held(message: str, **blocker: Any) -> Exception:
    from fastapi import HTTPException
    return HTTPException(status_code=409, detail={"message": message, "blockers": [{"kind": "compliance_hold", **blocker}]})


def _unreadable() -> Exception:
    from fastapi import HTTPException
    return HTTPException(status_code=503, detail=("the organization's compliance pack could not be read, so this payment was not sent "
                                                  "(nothing moved); retry shortly"))


async def hold_payment(db: Any, *, payer_did: str, amount: Any, currency: Optional[str] = None, counterparty: Optional[str] = None,
                       kind: str = "payment", ref: Optional[str] = None, org: Optional[Dict[str, Any]] = None,
                       same_registry: Optional[bool] = None, may_ask: bool = True) -> None:
    """Pre-escrow, deny-only: return to let the act proceed; raise 409 (held), 403 (the receiver's registry is outside the organization's regions, V0673 73-P5b), or 503
    (the pack could not be read under enforce). `same_registry` True: the rail says the payment stays in this registry, so no residency question is asked.
    `may_ask` False (V0677 77-H1: an act done under a permit for an organization's door, by a hand): where the act would be held it is refused (403) instead,
    and no approval is asked for or used: the hand is not the payer it would ask as, and one approval releases one act of the payer's."""
    frame = cp.frame_mode()
    if frame == "off":
        return                                                     # byte-inert: no read at all
    field = HOLD_FIELD.get(kind, "payment_amount")
    try:
        amt = _Dec(str(amount))
    except (_InvalidOp, ValueError, TypeError):
        return                                                     # the rail's own validation refuses a non-amount
    try:
        org = org if org is not None else await org_of_agent(db, payer_did)
    except Exception as exc:  # noqa: BLE001
        _log.warning("[COMPLIANCE] pack read failed payer=%s: %r", payer_did, exc)
        if frame == "enforce":
            raise _unreadable()
        return
    if not org:
        return
    from ..middleware import request_facts as rq
    rf = rq.current()
    rail = rf.rail if rf else f"in-process {kind}"
    if counterparty and same_registry is not True:
        # V0673 73-P5b: data_residency at the spend gate, with the receiver's registry (the cross-registry transfer and A2A paths): before any hold asks for an approval,
        # because an act the pack refuses is not one an approval should be asked for
        refused = await residency_gate_receiver(db, org=org, receiver_did=counterparty, rail=rail, actor=payer_did,
                                                detail={"kind": kind, "receiver": counterparty})
        if refused:
            from fastapi import HTTPException
            raise HTTPException(status_code=refused[0], detail=refused[1])
    hits = threshold_hits(org["settings"], field, amt, frame=frame)
    if not hits:
        return
    key = rf.header("idempotency-key") if rf else None
    enforcing = [h for h in hits if h[0].mode == "enforce"]
    entry, threshold = min(enforcing or hits, key=lambda h: h[1])            # the lowest threshold that binds
    facts = act_facts(kind=kind, rail=rail, org_id=org["id"], payer=payer_did, amount=amt, currency=currency, counterparty=counterparty,
                      ref=ref, idempotency_key=key)
    sha = act_sha256(facts)
    detail = {"kind": kind, "field": field, "amount": plain(amt), "currency": currency, "counterparty": counterparty, "ref": ref}
    if not enforcing:
        async with await _isolated() as s:
            for e, t in hits:
                await record_event(s, org_id=org["id"], rule=HOLD_RULE, pack=e.pack, outcome="would_hold", act_sha256=sha, rail=rail,
                                   actor=payer_did, detail={**detail, "threshold": plain(t)})
            await s.commit()
        _log.warning("[COMPLIANCE] decision=would-hold org=%s payer=%s amount=%s threshold=%s rail=%s", org["id"], payer_did, plain(amt),
                     plain(threshold), rail)
        return
    detail["threshold"] = plain(threshold)
    who = f"{org['name']}'s compliance pack {entry.pack!r}"
    unit = f" {currency}" if currency else ""
    if not may_ask:
        _log.warning("[COMPLIANCE] decision=refuse-unasked org=%s payer=%s amount=%s threshold=%s rail=%s", org["id"], payer_did, plain(amt),
                     plain(threshold), rail)
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail=(
            f"this {kind.replace('_', ' ')} is at or above {who}'s approval threshold, {plain(threshold)}{unit}: a permit's holder asks for no "
            "approval and uses none, so the organization's agent makes it itself"))
    if not key:
        raise _held(f"this {kind.replace('_', ' ')} is held: {who} asks for an approval at or above {plain(threshold)}{unit}, and one "
                    "approval releases one act, named by its Idempotency-Key. Send it with an Idempotency-Key header (the same key on "
                    "every retry): the hold then asks the organization's owner to approve exactly it",
                    pack=entry.pack, threshold=plain(threshold), needs="idempotency_key")
    await _release_or_ask(org=org, payer_did=payer_did, entry=entry, threshold=threshold, sha=sha, rail=rail, detail=detail, who=who,
                          unit=unit, kind=kind, amt=amt, counterparty=counterparty,
                          named=(rf.header("x-approval-id") if rf else None))


def _refusal_word(row: Any, status: str) -> str:
    """V0674 74-RE: why a named approval that exists, of this organization and for this act, does not release it: used, or its status
    (pending, denied, expired, withdrawn, chosen), else not_releasable (another asker, a decider gone, a choice, no artifact)."""
    if row.consumed_at is not None:
        return "used"
    return status if status != "approved" else "not_releasable"


async def _record_refusal(*, org, entry, sha, approval_id, reason, rail, actor, detail) -> None:
    """V0674 74-RE (73-P9's walk): a payment or draw that NAMES an approval which does not release it records ONE `refused` row on
    approval_thresholds (the act's sha, the named id, the reason word), so the pack's counts and the signed report count it. On its own
    session, under a lock per (act, approval, reason), and only once: the same act refused again for the same reason (its Idempotency-Key is in
    the sha) writes nothing more. Best effort: a failed write is logged and never changes the refusal the caller gets."""
    from sqlalchemy import text as _text
    aid = (str(approval_id) if approval_id else "")[:64] or None
    try:
        async with await _isolated() as s:
            await s.execute(_text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
                            {"k": f"pack_refusal:{org['id']}:{sha}:{aid}:{reason}"})
            seen = (await s.execute(_text(
                "SELECT 1 FROM org_compliance_events WHERE org_id = :o AND rule = :r AND outcome = 'refused' AND act_sha256 = :s "
                "AND approval_id IS NOT DISTINCT FROM :a AND detail->>'reason' = :w LIMIT 1"),
                {"o": org["id"], "r": HOLD_RULE, "s": sha, "a": aid, "w": reason})).first()
            if seen is None:
                await record_event(s, org_id=org["id"], rule=HOLD_RULE, pack=entry.pack, outcome="refused", act_sha256=sha, approval_id=aid,
                                   rail=rail, actor=actor, detail={**(detail or {}), "reason": reason})
            await s.commit()
    except Exception as exc:  # noqa: BLE001
        _log.warning("[COMPLIANCE] refusal row not written org=%s approval=%s reason=%s: %r", org.get("id"), aid, reason, exc)


async def _release_or_ask(*, org, payer_did, entry, threshold, sha, rail, detail, who, unit, kind, amt, counterparty, named) -> None:
    from . import chat_approvals as ca
    client_ref = "hold-" + sha[:56]
    label = f"the held {kind.replace('_', ' ')}: {plain(amt)}{unit}" + (f" to {counterparty}" if counterparty else "")
    async with await _isolated() as s:
        row = await ca.fetch(s, named, fresh=True) if named else await ca.by_client_ref(s, payer_did, client_ref)
        if named and (row is None or str(row.org_id or "") != org["id"]):
            await _record_refusal(org=org, entry=entry, sha=sha, approval_id=named, reason="not_this_organization", rail=rail,
                                  actor=payer_did, detail=detail)
            raise _held(f"approval {named} does not release this payment: {org['name']} has no approval by that id",
                        pack=entry.pack, approval_id=named, act_sha256=sha)
        if (row is not None and row.consumed_at is not None and row.consumed_act_sha256 == sha
                and str(row.consumed_by_agent_did or "").lower() == payer_did.lower()):
            return                                                 # the same act again, retried under its key: released already
        if row is not None:
            if row.artifact_sha256 != sha:
                if named:
                    await _record_refusal(org=org, entry=entry, sha=sha, approval_id=row.id, reason="another_act", rail=rail,
                                          actor=payer_did, detail=detail)
                raise _held(f"approval {row.id} does not release this payment: it names another act (sha256 "
                            f"{str(row.artifact_sha256 or '')[:12]}..., this one {sha[:12]}...)", pack=entry.pack, approval_id=row.id,
                            act_sha256=sha)
            now = await ca.db_now(s)
            role = (await ca.decider_role(s, org["id"], int(row.decided_by_developer_id), org["owner_id"])
                    if row.decided_by_developer_id else None)
            refusal = ca.consume_refusal(row, agent_did=payer_did, act_sha256=sha, now=now, role=role, production=False)
            if refusal is None:
                rid = row.id                                       # V0674 74-RE: read before the rollback below expires the row
                if await ca.mark_consumed(s, row.id, agent_did=payer_did, act_label=label, act_sha256=sha) is None:
                    await s.rollback()
                    if named:
                        await _record_refusal(org=org, entry=entry, sha=sha, approval_id=rid, reason="used_meanwhile", rail=rail,
                                              actor=payer_did, detail=detail)
                    raise _held(f"approval {rid} was used or changed meanwhile: nothing moved", pack=entry.pack, approval_id=rid,
                                act_sha256=sha)
                await record_event(s, org_id=org["id"], rule=HOLD_RULE, pack=entry.pack, outcome="released", act_sha256=sha,
                                   approval_id=row.id, rail=rail, actor=payer_did, detail=detail)
                await s.commit()
                _log.info("[COMPLIANCE] decision=released org=%s payer=%s approval=%s rail=%s", org["id"], payer_did, row.id, rail)
                return
            if named:
                await _record_refusal(org=org, entry=entry, sha=sha, approval_id=row.id, rail=rail, actor=payer_did, detail=detail,
                                      reason=_refusal_word(row, ca.effective_status(row.status, row.expires_at, now)))
            if ca.effective_status(row.status, row.expires_at, now) == "pending":
                raise _held(f"this {kind.replace('_', ' ')} is held until {org['name']}'s owner decides approval {row.id} (asked by the "
                            f"hold, {who}, at or above {plain(threshold)}{unit}). Retry with the same Idempotency-Key once it is approved",
                            pack=entry.pack, threshold=plain(threshold), approval_id=row.id, act_sha256=sha, state="pending")
            raise _held(f"approval {row.id} does not release this payment: {refusal[1]}. To ask again, send it with a new Idempotency-Key",
                        pack=entry.pack, approval_id=row.id, act_sha256=sha, state=ca.effective_status(row.status, row.expires_at, now))
        approval_id, why = await _ask(s, org, payer_did, client_ref, sha,
                                      title=f"Release {label}"[:200],
                                      reason=f"{who} asks for an approval of a {kind.replace('_', ' ')} at or above {plain(threshold)}{unit} "
                                             f"(approval_thresholds.{detail['field']}); this one is {plain(amt)}{unit}, on {rail}.",
                                      unlocks="this one act, retried with the same Idempotency-Key")
        await record_event(s, org_id=org["id"], rule=HOLD_RULE, pack=entry.pack, outcome="held", act_sha256=sha, approval_id=approval_id,
                           rail=rail, actor=payer_did, detail={**detail, **({"not_asked": why} if why else {})})
        await s.commit()
    _log.warning("[COMPLIANCE] decision=held org=%s payer=%s amount=%s threshold=%s approval=%s rail=%s", org["id"], payer_did, plain(amt),
                 plain(threshold), approval_id or "-", rail)
    if approval_id:
        raise _held(f"this {kind.replace('_', ' ')} is held: {who} asks for an approval at or above {plain(threshold)}{unit}. Approval "
                    f"{approval_id} is asked of its owner in the organization's room; retry with the same Idempotency-Key once it is approved",
                    pack=entry.pack, threshold=plain(threshold), approval_id=approval_id, act_sha256=sha, state="pending")
    raise _held(f"this {kind.replace('_', ' ')} is held: {who} asks for an approval at or above {plain(threshold)}{unit}, and none could be "
                f"asked: {why}", pack=entry.pack, threshold=plain(threshold), act_sha256=sha, state="not_asked")


async def _release_or_ask_member(*, org, developer_id: int, entry, threshold, sha, rail, detail, who, unit, amt, named) -> None:
    """V0674 74-RA: _release_or_ask for a MEMBER's own treasury draw: the same order of answers and the same one use, the member as the asker and
    the user. Kept beside the agents' path, which is unchanged (the rail production's approval cards use)."""
    from . import chat_approvals as ca
    actor = f"developer:{developer_id}"
    client_ref = "hold-" + sha[:56]
    label = f"the held treasury draw: {plain(amt)}{unit}"
    async with await _isolated() as s:
        row = await ca.fetch(s, named, fresh=True) if named else await ca.by_client_ref_developer(s, developer_id, client_ref)
        if named and (row is None or str(row.org_id or "") != org["id"]):
            await _record_refusal(org=org, entry=entry, sha=sha, approval_id=named, reason="not_this_organization", rail=rail,
                                  actor=actor, detail=detail)
            raise _held(f"approval {named} does not release this draw: {org['name']} has no approval by that id",
                        pack=entry.pack, approval_id=named, act_sha256=sha)
        if (row is not None and row.consumed_at is not None and row.consumed_act_sha256 == sha
                and row.consumed_by_developer_id is not None and int(row.consumed_by_developer_id) == developer_id):
            return                                                 # the same act again, retried under its key: released already
        if row is not None:
            if row.artifact_sha256 != sha:
                if named:
                    await _record_refusal(org=org, entry=entry, sha=sha, approval_id=row.id, reason="another_act", rail=rail,
                                          actor=actor, detail=detail)
                raise _held(f"approval {row.id} does not release this draw: it names another act (sha256 "
                            f"{str(row.artifact_sha256 or '')[:12]}..., this one {sha[:12]}...)", pack=entry.pack, approval_id=row.id,
                            act_sha256=sha)
            now = await ca.db_now(s)
            role = (await ca.decider_role(s, org["id"], int(row.decided_by_developer_id), org["owner_id"])
                    if row.decided_by_developer_id else None)
            refusal = ca.consume_refusal(row, agent_did=None, developer_id=developer_id, act_sha256=sha, now=now, role=role, production=False)
            if refusal is None:
                rid = row.id                                       # V0674 74-RE: read before the rollback below expires the row
                if await ca.mark_consumed_by_developer(s, row.id, developer_id=developer_id, act_label=label, act_sha256=sha) is None:
                    await s.rollback()
                    if named:
                        await _record_refusal(org=org, entry=entry, sha=sha, approval_id=rid, reason="used_meanwhile", rail=rail,
                                              actor=actor, detail=detail)
                    raise _held(f"approval {rid} was used or changed meanwhile: nothing moved", pack=entry.pack, approval_id=rid,
                                act_sha256=sha)
                await record_event(s, org_id=org["id"], rule=HOLD_RULE, pack=entry.pack, outcome="released", act_sha256=sha,
                                   approval_id=row.id, rail=rail, actor=actor, detail=detail)
                await s.commit()
                _log.info("[COMPLIANCE] decision=released org=%s member=%s approval=%s rail=%s", org["id"], developer_id, row.id, rail)
                return
            if named:
                await _record_refusal(org=org, entry=entry, sha=sha, approval_id=row.id, rail=rail, actor=actor, detail=detail,
                                      reason=_refusal_word(row, ca.effective_status(row.status, row.expires_at, now)))
            if ca.effective_status(row.status, row.expires_at, now) == "pending":
                raise _held(f"this treasury draw is held until {org['name']}'s owner or a named approver decides approval {row.id} (asked "
                            f"by your draw, {who}, at or above {plain(threshold)}{unit}). Retry with the same Idempotency-Key once it is approved",
                            pack=entry.pack, threshold=plain(threshold), approval_id=row.id, act_sha256=sha, state="pending")
            raise _held(f"approval {row.id} does not release this draw: {refusal[1]}. To ask again, send it with a new Idempotency-Key",
                        pack=entry.pack, approval_id=row.id, act_sha256=sha, state=ca.effective_status(row.status, row.expires_at, now))
        approval_id, why = await _ask_member(
            s, org, developer_id, client_ref, sha, title=f"Release {label}"[:200],
            reason=(f"{who} asks for an approval of a treasury draw at or above {plain(threshold)}{unit} "
                    f"(approval_thresholds.{detail['field']}); this one is {plain(amt)}{unit}, on {rail}, by a member who does not decide."),
            unlocks="this one draw, retried with the same Idempotency-Key")
        await record_event(s, org_id=org["id"], rule=HOLD_RULE, pack=entry.pack, outcome="held", act_sha256=sha, approval_id=approval_id,
                           rail=rail, actor=actor, detail={**detail, **({"not_asked": why} if why else {})})
        await s.commit()
    _log.warning("[COMPLIANCE] decision=held org=%s member=%s amount=%s threshold=%s approval=%s rail=%s", org["id"], developer_id, plain(amt),
                 plain(threshold), approval_id or "-", rail)
    if approval_id:
        raise _held(f"this treasury draw is held: {who} asks for an approval at or above {plain(threshold)}{unit}. Approval {approval_id} is "
                    "asked of its owner and named approvers in the organization's room; retry with the same Idempotency-Key once it is approved",
                    pack=entry.pack, threshold=plain(threshold), approval_id=approval_id, act_sha256=sha, state="pending")
    raise _held(f"this treasury draw is held: {who} asks for an approval at or above {plain(threshold)}{unit}, and none could be asked: {why}",
                pack=entry.pack, threshold=plain(threshold), act_sha256=sha, state="not_asked")


async def _ask_member(s: Any, org: Dict[str, Any], developer_id: int, client_ref: str, sha: str, *, title: str, reason: str,
                      unlocks: str) -> tuple:
    """V0674 74-RA: _ask as the MEMBER, through the member's ask path (chat_router.request_approval_as_developer)."""
    from fastapi import HTTPException
    from sqlalchemy import select
    from .. import models
    from ..routers import chat as chat_router
    from .chat_service import ChatError, room_pair_key
    conv = (await s.execute(select(models.Conversation.id).where(models.Conversation.dm_pair_key == room_pair_key(org["id"])))).scalar()
    if not conv:
        return None, f"{org['name']} has no room to ask in (its owner turns its chat on)"
    dev = await s.get(models.Developer, developer_id)
    if dev is None:
        return None, "the member is not on this registry"
    body = chat_router.ApprovalRequestBody(client_ref=client_ref, title=title, reason=reason[:2000], unlocks=unlocks[:500],
                                           expires_in_seconds=HOLD_TTL_S, artifact_sha256=sha, artifact_label="the held act",
                                           production_impact=False)
    try:
        out = await chat_router.request_approval_as_developer(s, str(conv), dev, body)
    except (HTTPException, ChatError) as e:
        return None, str(getattr(e, "detail", e))
    return ((out or {}).get("approval") or {}).get("id"), None


async def _ask(s: Any, org: Dict[str, Any], payer_did: str, client_ref: str, sha: str, *, title: str, reason: str, unlocks: str) -> tuple:
    """Ask the organization's owner, as the paying agent, in the organization's room, through the request route itself (its room, membership
    and posting rules, its card). (approval id, None), or (None, the sentence why it could not be asked)."""
    from fastapi import HTTPException
    from sqlalchemy import select
    from .. import models
    from ..routers import chat as chat_router
    from .chat_service import room_pair_key
    conv = (await s.execute(select(models.Conversation.id).where(models.Conversation.dm_pair_key == room_pair_key(org["id"])))).scalar()
    if not conv:
        return None, f"{org['name']} has no room to ask in (its owner turns its chat on)"
    agent = (await s.execute(select(models.Agent).where(models.Agent.did == payer_did))).scalars().first()
    if agent is None:
        return None, "the paying agent is not on this registry"
    body = chat_router.ApprovalRequestBody(client_ref=client_ref, title=title, reason=reason[:2000], unlocks=unlocks[:500],
                                           expires_in_seconds=HOLD_TTL_S, artifact_sha256=sha, artifact_label="the held act",
                                           production_impact=False)
    try:
        out = await chat_router.request_approval(conversation_id=str(conv), req=body, current_agent=agent, db=s)
    except HTTPException as e:
        return None, str(e.detail)
    return ((out or {}).get("approval") or {}).get("id"), None


async def hold_treasury_draw(db: Any, *, org_id: str, developer_id: Optional[int], agent_did: Optional[str], amount: Any,
                             currency: Optional[str] = None, ref: Optional[str] = None, may_ask: bool = True) -> None:
    """His answer 4: the threshold binds the organization's treasury draws too. An AGENT's draw (the commissioning door) asks through the same
    approval card, as that agent. A MEMBER's draw (a developer in the console): the organization's owner or a named approver draws (the person
    who would decide is the one acting: recorded as released, reason "decider's own draw"); any other member's draw is held and, since V0674
    74-RA, ASKS as that member, in the organization's room (chat_router.request_approval_as_developer): the owner or another named approver
    decides it, never the member, and the member's retry under the same Idempotency-Key uses it once (_release_or_ask_member)."""
    frame = cp.frame_mode()
    if frame == "off":
        return
    try:
        org = await org_by_id(db, org_id)
    except Exception as exc:  # noqa: BLE001
        _log.warning("[COMPLIANCE] pack read failed org=%s: %r", org_id, exc)
        if frame == "enforce":
            raise _unreadable()
        return
    if not org:
        return
    if agent_did:
        # V0677 77-H1: `may_ask` False for a draw under a permit (hold_payment: refused where it would ask)
        await hold_payment(db, payer_did=agent_did, amount=amount, currency=currency, kind="treasury_draw", ref=ref, org=org, may_ask=may_ask)
        return
    await _hold_member_draw(db, org=org, developer_id=developer_id, amount=amount, currency=currency, ref=ref, frame=frame)


async def _hold_member_draw(db: Any, *, org, developer_id, amount, currency, ref, frame) -> None:
    from . import chat_approvals as ca
    try:
        amt = _Dec(str(amount))
    except (_InvalidOp, ValueError, TypeError):
        return
    hits = threshold_hits(org["settings"], HOLD_FIELD["treasury_draw"], amt, frame=frame)
    if not hits:
        return
    from ..middleware import request_facts as rq
    rf = rq.current()
    rail = rf.rail if rf else "in-process treasury_draw"
    actor = f"developer:{developer_id}"
    enforcing = [h for h in hits if h[0].mode == "enforce"]
    entry, threshold = min(enforcing or hits, key=lambda h: h[1])
    detail = {"kind": "treasury_draw", "field": HOLD_FIELD["treasury_draw"], "amount": plain(amt), "currency": currency, "ref": ref,
              "threshold": plain(threshold)}
    role = await ca.decider_role(db, org["id"], int(developer_id), org["owner_id"]) if developer_id is not None else None
    outcome = ("would_hold" if not enforcing else "released" if role in ("owner", "approver") else "held")
    if outcome == "held" and developer_id is not None:
        # V0674 74-RA: a member who does not decide asks, as the member, for exactly this act (named by its Idempotency-Key)
        unit = f" {currency}" if currency else ""
        who = f"{org['name']}'s compliance pack {entry.pack!r}"
        key = rf.header("idempotency-key") if rf else None
        if not key:
            raise _held(f"this treasury draw is held: {who} asks for an approval at or above {plain(threshold)}{unit}, and one approval releases "
                        "one act, named by its Idempotency-Key. Send it with an Idempotency-Key header (the same key on every retry): the hold "
                        "then asks the organization's owner to approve exactly it", pack=entry.pack, threshold=plain(threshold),
                        needs="idempotency_key")
        facts = act_facts(kind="treasury_draw", rail=rail, org_id=org["id"], payer=actor, amount=amt, currency=currency, counterparty=None,
                          ref=ref, idempotency_key=key)
        await _release_or_ask_member(org=org, developer_id=int(developer_id), entry=entry, threshold=threshold, sha=act_sha256(facts),
                                     rail=rail, detail=detail, who=who, unit=unit, amt=amt,
                                     named=(rf.header("x-approval-id") if rf else None))
        return
    async with await _isolated() as s:
        await record_event(s, org_id=org["id"], rule=HOLD_RULE, pack=entry.pack, outcome=outcome, rail=rail, actor=actor,
                           detail={**detail, **({"reason": "decider's own draw", "role": role} if outcome == "released" else {})})
        await s.commit()
    if outcome == "held":
        unit = f" {currency}" if currency else ""
        raise _held(f"this draw is held: {org['name']}'s compliance pack {entry.pack!r} asks for an approval at or above {plain(threshold)}{unit}, "
                    "and a member's draw cannot ask one. The organization's owner or a named approver makes this draw, or one of its "
                    "agents does it through the organization's door (the agent's draw asks the owner)",
                    pack=entry.pack, threshold=plain(threshold), state="decider_only")


# ── V0673 73-P3 (order gwo_b4e1adec0d5cb689912d1e6f; design 2 section 3.3, his answer 1): retention.chat_message_days ───────────────────────────────
#
# A MAXIMUM: every room the organization OWNS (conversations.org_id, a hosted room: host_registry NULL) keeps messages at most that long; the window of such a room is the
# shorter of its own timer (retention_hours) and the pack's. A direct thread is never the organization's room. The chat retention sweeper (background_tasks/
# chat_retention_sweeper) is the rail that deletes, deriving the window at each sweep (nothing is stored on the room, so a removed pack lifts at once); shadow counts what it would
# delete. The rooms' copies on other registries get the ENFORCED window with the room's state (pack_window_hours, on every delivery) and keep it as their own timer.

CHAT_FIELD = "chat_message_days"
CHAT_KINDS = ("room", "org")           # the kinds an organization's room can be; never "dm" or "support"


def count_decision(rule: str, outcome: str) -> None:
    """Count one decision of a rule that writes no org_compliance_events row (a worker's cycle): the same counter the hold uses."""
    _count(rule, outcome)


async def chat_windows(db: Any, frame: Optional[str] = None) -> List[Dict[str, Any]]:
    """Each organization whose packs carry retention.chat_message_days at an effective mode, with its shortest window: the shortest ENFORCED one, else the shortest shadow one;
    {org_id, hours, mode, pack}. The frame's off reads nothing."""
    from sqlalchemy import text
    f = frame if frame in cp.FRAME_MODES else cp.frame_mode()
    if f == "off":
        return []
    rows = (await db.execute(text(
        "SELECT id, settings FROM organizations WHERE CAST(settings AS TEXT) LIKE '%chat_message_days%'"))).all()
    out: List[Dict[str, Any]] = []
    for org_id, settings in rows:
        hits = [(e, e.values[CHAT_FIELD]) for e in rule_entries(settings, "retention", frame=f)
                if isinstance(e.values.get(CHAT_FIELD), int) and not isinstance(e.values.get(CHAT_FIELD), bool) and e.values[CHAT_FIELD] > 0]
        if not hits:
            continue
        enforcing = [h for h in hits if h[0].mode == "enforce"]
        entry, days = min(enforcing or hits, key=lambda h: h[1])
        out.append({"org_id": str(org_id), "hours": int(days) * 24, "mode": entry.mode, "pack": entry.pack})
    return out


async def pack_window_hours(db: Any, conv: Any, frame: Optional[str] = None) -> Optional[int]:
    """The window an organization's ENFORCED pack puts on this hosted room, in hours; None for a direct thread, a room no organization owns, a copy of another registry's room
    (its host's window reaches it through the delivery), a shadow window (it deletes nothing, so it states nothing) and the frame's off."""
    if getattr(conv, "kind", None) not in CHAT_KINDS or not getattr(conv, "org_id", None) or getattr(conv, "host_registry", None):
        return None
    for w in await chat_windows(db, frame):
        if w["org_id"] == str(conv.org_id) and w["mode"] == "enforce":
            return int(w["hours"])
    return None


# ── V0673 73-P4 (order gwo_1b35cfe921760e0e59a34b45; design 2 section 3.3, his answer 1, amendment 2): retention.audit_log_days ───────────────────
#
# A MAXIMUM: the organization's own audit records go sooner, never later than the frame's audit cap (P1's checker refuses a longer value; a pack
# stored before that reads at the cap). Its own records: the security audit rows its agents wrote, the rows its active members wrote ON the
# organization (target organization, its id: a member acting for it), and its org_compliance_events. Every other row keeps the frame's cap. The
# daily audit retention worker (background_tasks/audit_retention_worker) is the rail that deletes; shadow counts what it would delete.

AUDIT_FIELD = "audit_log_days"


async def audit_windows(db: Any, frame: Optional[str] = None) -> List[Dict[str, Any]]:
    """Each organization whose packs carry retention.audit_log_days at an effective mode, with its shortest window: the shortest ENFORCED one,
    else the shortest shadow one; {org_id, days, mode, pack}. The frame's off reads nothing."""
    from sqlalchemy import text
    f = frame if frame in cp.FRAME_MODES else cp.frame_mode()
    if f == "off":
        return []
    rows = (await db.execute(text(
        "SELECT id, settings FROM organizations WHERE CAST(settings AS TEXT) LIKE '%audit_log_days%'"))).all()
    out: List[Dict[str, Any]] = []
    for org_id, settings in rows:
        hits = [(e, e.values[AUDIT_FIELD]) for e in rule_entries(settings, "retention", frame=f)
                if isinstance(e.values.get(AUDIT_FIELD), int) and not isinstance(e.values.get(AUDIT_FIELD), bool)]
        if not hits:
            continue
        enforcing = [h for h in hits if h[0].mode == "enforce"]
        entry, days = min(enforcing or hits, key=lambda h: h[1])
        out.append({"org_id": str(org_id), "days": int(days), "mode": entry.mode, "pack": entry.pack})
    return out


# ── V0673 73-P5 (order gwo_758d1bb1589c8666e29e7729; design 2 section 3.4, his answer 3): data_residency REFUSES ─────────────────────────────────
#
# An act that would send the organization's data to a registry outside the regions its pack names is refused (enforce) or counted (shadow). Each rail already knows the far registry; this
# is the ONE decision and the ONE gate. A registry's region is the one it declares on its signed card (operator.region): a registry that declares none is outside every list under
# enforce, because what cannot be verified fails closed (the REGAUTH rule, regulatory_auth.py); shadow counts it. A country allows its subdivisions (de allows de-by), a
# subdivision does not allow its country; two packs allow the regions EVERY pack allows; an enforced pack decides first. Every decision is one org_compliance_events row
# (would_refuse, refused) through record_event, the one writer (amendment 2).

RESIDENCY_RULE = "data_residency"


class ResidencyDecision(NamedTuple):
    outcome: str                       # "would_refuse" (shadow) or "refused" (enforce)
    pack: str
    regions: List[str]
    far_region: Optional[str]


def _norm_region(code: Any) -> Optional[str]:
    c = str(code or "").strip().lower()
    return c or None


def _region_allowed(far: Optional[str], regions: List[str]) -> bool:
    if far is None:
        return False
    return any(far == r or far.startswith(r + "-") for r in (_norm_region(x) for x in regions) if r)


def residency_decision(settings: Any, far_region: Optional[str], frame: Optional[str] = None) -> Optional[ResidencyDecision]:
    """The organization's data_residency decision for one far registry whose declared region is `far_region` (None: it declares none). None: allowed, or no residency pack
    acts. Enforced packs are asked first (all of them must allow); then shadow ones. The frame's off decides nothing."""
    far = _norm_region(far_region)
    entries = rule_entries(settings, RESIDENCY_RULE, frame=frame)
    for mode in ("enforce", "shadow"):
        mine = [e for e in entries if e.mode == mode and isinstance(e.values.get("regions"), list)]
        for e in mine:
            regions = [str(x) for x in e.values["regions"]]
            if not _region_allowed(far, regions):
                return ResidencyDecision("refused" if mode == "enforce" else "would_refuse", e.pack, regions, far)
    return None


def _enforced_regions(settings: Any, frame: Optional[str] = None) -> List[List[str]]:
    """The region lists of the residency rules that ENFORCE (at the effective mode: the lower of the frame's and the rule's)."""
    return [[str(x) for x in e.values["regions"]] for e in rule_entries(settings, RESIDENCY_RULE, frame=frame)
            if e.mode == "enforce" and isinstance(e.values.get("regions"), list)]


def residency_tightened(before: Any, after: Any, frame: Optional[str] = None) -> bool:
    """V0674 74-RT (73-P5b's finding): does the organization's residency, as it ACTS (enforced rules only), refuse a region after this write that
    it allowed before? True when residency starts to apply (no enforced rule before, one after) or narrows (a region removed, a pack added); False
    when it widens, stays the same, or only shadow rules change (shadow acts on nothing). Exact without enumerating regions: an allowance covers a
    region and its subdivisions, so a region allowed before and refused after implies the deepest region a before-list names on its line is too."""
    b, a = _enforced_regions(before, frame), _enforced_regions(after, frame)
    if not a:
        return False
    if not b:
        return True
    for lst in b:
        for x in lst:
            r = _norm_region(x)
            if r and all(_region_allowed(r, B) for B in b) and not all(_region_allowed(r, A) for A in a):
                return True
    return False


def _region_code(value: Any) -> Optional[str]:
    """A declared region in the pack's own shape (lowercase letters, an optional subdivision); anything else is no declaration."""
    c = _norm_region(value)
    return c if c and cp.REGION.match(c) else None


def _region_is_signed(card: Any) -> bool:
    """Whether a peer's card names operator.region in the paths its own signature covers: a card relayed through a third registry could have the leaf changed, and an unsigned
    region would be nobody's word."""
    sig = card.get("signature") if isinstance(card, dict) else None
    signed = sig.get("signed_canonical") if isinstance(sig, dict) else None
    return isinstance(signed, list) and "operator.region" in signed


REGION_READINGS = ("declared", "undeclared", "unsigned", "unverified", "malformed", "unknown_registry")


async def region_reading(db: Any, registry_url: Optional[str]) -> tuple:
    """V0679 79-CDP: (region | None, why) for a registry, by the one rule region_of answers with. `why` says which of the states the gate reads as "no region" it is:
      declared          a region, from this registry's own stored card or a peer's verified card whose signature covers operator.region
      undeclared        the card names no region
      unsigned          a peer's verified card names a region its signature does not cover
      unverified        a peer's card whose signature is not verified here
      malformed         a region in no region's shape
      unknown_registry  no peer row (or no address) is that registry
    Never a guess: only `declared` carries a region."""
    from sqlalchemy import text
    from . import chat_federation as fed
    if not registry_url:
        return None, "unknown_registry"
    want = fed.origin(fed.public_form(str(registry_url)))
    found = False
    async with db.begin_nested():
        if want == fed.origin(fed.public_form(fed.self_base_url())):
            row = (await db.execute(text("SELECT card_json FROM registry_card WHERE id = 1"))).first()
            card, verified, own = (row[0] if row else None), True, True
            found = True
        else:
            card, verified, own = None, False, False
            for base, cached, ver in (await db.execute(text(
                    "SELECT base_url, cached_registry_card, card_signature_verified FROM peer_registries WHERE base_url IS NOT NULL "
                    "ORDER BY (UPPER(COALESCE(status, '')) = 'ACTIVE') DESC, name"))).all():
                if fed.origin(fed.public_form(str(base or ""))) == want:
                    card, verified, found = cached, bool(ver), True
                    break
    if not found:
        return None, "unknown_registry"
    if not own and not verified:
        return None, "unverified"
    op = card.get("operator") if isinstance(card, dict) and isinstance(card.get("operator"), dict) else {}
    raw = op.get("region")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None, "undeclared"
    if not own and not _region_is_signed(card):
        return None, "unsigned"
    code = _region_code(raw)
    return (code, "declared") if code else (None, "malformed")


async def region_of(db: Any, registry_url: Optional[str]) -> Optional[str]:
    """The region a registry DECLARES on its signed card (operator.region), or None: this registry's own from its stored card, a peer's from the cached card whose signature was
    verified AND covers the region (an unverified card, or one whose signature does not name the leaf, is no declaration), a registry nobody knows, a card with none and a
    malformed value. Never a guess (design 3.4). V0679 79-CDP: answered by region_reading, which also says which of those it is."""
    region, _why = await region_reading(db, registry_url)
    return region


def _refusal(org: Dict[str, Any], d: ResidencyDecision, registry: str) -> str:
    return (f"{org['name']}'s compliance pack {d.pack!r} keeps its data in {', '.join(d.regions)}; "
            f"{registry} declares {d.far_region or 'no region'}")


async def residency_gate(db: Any, *, far_registry: Optional[str], rail: str, org: Optional[Dict[str, Any]] = None, org_id: Optional[str] = None,
                         agent_did: Optional[str] = None, actor: Optional[str] = None, detail: Optional[Dict[str, Any]] = None,
                         unresolved: Optional[str] = None) -> Optional[tuple]:
    """THE residency gate every rail calls with the far registry its act reaches, and the organization named by `org`, its `org_id` or the `agent_did` that acts for it
    (org_of_poster: the organization's own treasury, or an agent it owns; V0677 77-A11, as the Guild award names its poster).
    None: the act proceeds. (403, sentence): an ENFORCED pack refuses it (nothing was done); (503, sentence): the pack or the region could not be read under enforce (fail
    closed, nothing was done). A shadow pack counts it (would_refuse) and returns None. A local act (no far registry, or this one) and an organization with no residency pack
    decide nothing; the frame's off reads nothing. The event is written on its OWN session, so a refusal's row survives the rail's rollback.
    `unresolved` (V0673 73-P5b): the far registry exists but the rail could not place it (a receiver nobody here knows the registry of); it is named by that label and declares
    no region, so it is outside every list under enforce."""
    frame = cp.frame_mode()
    if frame == "off" or not (far_registry or unresolved):
        return None
    from . import chat_federation as fed
    may_refuse = True                                              # until the pack is read, an enforced rule cannot be ruled out
    try:
        if org is None:
            if org_id:
                org = await org_by_id(db, org_id)
            elif agent_did:
                org = await org_of_poster(db, agent_did)           # V0677 77-A11: an organization's own treasury carries no organization_id (73-P5's gap)
        if not org:
            return None
        entries = rule_entries(org["settings"], RESIDENCY_RULE, frame=frame)
        if not entries:
            return None
        may_refuse = any(e.mode == "enforce" for e in entries)
        if far_registry and fed.origin(fed.public_form(str(far_registry))) == fed.origin(fed.public_form(fed.self_base_url())):
            return None                                            # the data stays in this registry
        far_region = await region_of(db, far_registry) if far_registry else None
        d = residency_decision(org["settings"], far_region, frame=frame)
    except Exception as exc:  # noqa: BLE001
        _log.warning("[COMPLIANCE] residency read failed registry=%s: %r", far_registry, exc)
        if frame == "enforce" and may_refuse:
            return (503, "the organization's compliance pack could not be read, so this act was not done (nothing happened); retry shortly")
        return None
    if d is None:
        return None
    far = far_registry or unresolved
    facts = {"far_registry": far, "far_region": d.far_region, "regions": d.regions, **(detail or {})}
    async with await _isolated() as s:
        await record_event(s, org_id=org["id"], rule=RESIDENCY_RULE, pack=d.pack, outcome=d.outcome, rail=rail, actor=actor, detail=facts)
        await s.commit()
    msg = _refusal(org, d, str(far))
    if d.outcome == "refused":
        return (403, msg)
    _log.warning("[COMPLIANCE] decision=would-refuse org=%s rail=%s %s", org["id"], rail, msg)
    return None


# ── V0673 73-P5b (order gwo_23db76f2a3ee13b6f447bf5c): the receiver's registry at the spend gate, and the card export ──────────────────────────────────

def _slug(value: Any) -> str:
    return "".join(c for c in str(value or "").lower() if c.isalnum())


async def receiver_registry(db: Any, did: str) -> tuple:
    """Where a payment's receiver lives: ("local", None) when it is one of this registry's own agents (or carries this registry's DID namespace);
    ("peer", base_url) when its registry is placed; ("unknown", label) when it cannot be. A DID with a namespace is placed by the peer whose own card declares that
    namespace (identity.did_namespace, the issuer guard's record); a legacy DID (no namespace) through the card this registry mirrored for it, whose origin registry
    (federation_metadata) is matched to a peer by name. Never a guess: what is not placed is unknown, and unknown is outside every list under enforce."""
    from sqlalchemy import text
    from .. import identifiers
    async with db.begin_nested():
        own = (await db.execute(text("SELECT 1 FROM agents WHERE did = CAST(:d AS VARCHAR) AND is_federated_mirror IS NOT TRUE LIMIT 1"), {"d": did})).first()
    if own:
        return ("local", None)
    issuer = identifiers.agent_did_issuer(did)
    try:
        mine = identifiers.registry_issuer()
    except ValueError:
        mine = None
    if issuer and mine and issuer.lower() == mine.lower():
        return ("local", None)
    async with db.begin_nested():
        peers = (await db.execute(text(
            "SELECT name, base_url, cached_registry_card FROM peer_registries WHERE base_url IS NOT NULL "
            "ORDER BY (UPPER(COALESCE(status, '')) = 'ACTIVE') DESC, name"))).all()
        card = None
        if not issuer:
            card = (await db.execute(text(
                "SELECT card_data FROM agent_cards WHERE agent_did = CAST(:d AS VARCHAR) ORDER BY is_active DESC, updated_at DESC LIMIT 1"), {"d": did})).scalar()

    def ident(cached: Any) -> Dict[str, Any]:
        i = cached.get("identity") if isinstance(cached, dict) else None
        return i if isinstance(i, dict) else {}
    if issuer:
        for name, base, cached in peers:
            if str(ident(cached).get("did_namespace") or "").lower() == issuer.lower():
                return ("peer", str(base))
        return ("unknown", issuer)
    meta = (card.get("federation_metadata") if isinstance(card, dict) else None) or {}
    wanted = {_slug(meta.get(k)) for k in ("origin_registry_name", "origin_registry") if meta.get(k)}
    src = str(meta.get("source_registry") or meta.get("first_synced_from") or "")
    wanted |= {_slug(seg) for seg in src.split("/") if seg and seg not in ("spiffe:", "operator", "service", "registry", "ns", "sa", "agentvault.com")}
    wanted.discard("")
    if wanted:
        for name, base, cached in peers:
            have = {_slug(name), _slug(ident(cached).get("registry_name")), _slug(ident(cached).get("display_name"))}
            have.discard("")
            if have & wanted:
                return ("peer", str(base))
    return ("unknown", str(meta.get("origin_registry_name") or "the receiver's registry"))


def has_residency(org: Optional[Dict[str, Any]], frame: Optional[str] = None) -> bool:
    return bool(org) and bool(rule_entries(org["settings"], RESIDENCY_RULE, frame=frame))


async def residency_gate_receiver(db: Any, *, org: Optional[Dict[str, Any]], receiver_did: Optional[str], rail: str, actor: Optional[str] = None,
                                  detail: Optional[Dict[str, Any]] = None) -> Optional[tuple]:
    """The residency gate for a payment to `receiver_did`: the receiver's registry is placed first (a local receiver is no question). Same answers as residency_gate; nothing is
    read while the frame is off or the organization has no residency pack."""
    frame = cp.frame_mode()
    if frame == "off" or not receiver_did or not org:
        return None
    entries = rule_entries(org["settings"], RESIDENCY_RULE, frame=frame)
    if not entries:
        return None
    try:
        where, value = await receiver_registry(db, receiver_did)
    except Exception as exc:  # noqa: BLE001
        _log.warning("[COMPLIANCE] receiver registry read failed receiver=%s: %r", receiver_did, exc)
        if any(e.mode == "enforce" for e in entries):
            return (503, "the organization's compliance pack could not be read, so this payment was not sent (nothing moved); retry shortly")
        return None
    if where == "local":
        return None
    if where == "peer":
        return await residency_gate(db, far_registry=value, rail=rail, org=org, actor=actor, detail=detail)
    return await residency_gate(db, far_registry=None, unresolved=value, rail=rail, org=org, actor=actor, detail=detail)


async def peer_row_of(db: Any, spiffe_id: Optional[str]) -> Optional[Any]:
    """The peer registry row that `spiffe_id` presented as (the way the S3 binding resolves an identity), or None when it is no peer row here."""
    from sqlalchemy import select
    from .. import models
    from ..core.federation_auth import identity_is_peer_row
    if not spiffe_id:
        return None
    async with db.begin_nested():
        rows = (await db.execute(select(models.PeerRegistry).order_by(models.PeerRegistry.name))).scalars().all()
    rows.sort(key=lambda r: 0 if str(getattr(r, "status", "") or "").upper() == "ACTIVE" else 1)
    for r in rows:
        if r.base_url and identity_is_peer_row(spiffe_id, r):
            return r
    return None


async def peer_base_of(db: Any, spiffe_id: Optional[str]) -> Optional[str]:
    """The base address of the peer registry that presented `spiffe_id`, or None when it is no peer row here."""
    r = await peer_row_of(db, spiffe_id)
    return str(r.base_url) if r is not None else None


async def export_residency(db: Any, spiffe_id: Optional[str], frame: Optional[str] = None) -> Dict[str, tuple]:
    """For the card export to the peer that presented `spiffe_id`: {organization id: (organization, decision)} for each organization whose residency pack does not allow that
    peer (an enforced one, else a shadow one: decision.outcome says which). Empty while the frame is off or no organization has a residency pack, and then nothing but one
    query was read. A peer the feed cannot place declares no region (outside every list under enforce). A read that fails is answered by the caller (fail closed under enforce)."""
    from sqlalchemy import text
    f = frame if frame in cp.FRAME_MODES else cp.frame_mode()
    if f == "off":
        return {}
    rows = (await db.execute(text("SELECT id, name, settings, owner_id FROM organizations WHERE CAST(settings AS TEXT) LIKE '%data_residency%'"))).all()
    orgs = [o for o in (_org(r) for r in rows) if has_residency(o, f)]
    if not orgs:
        return {}
    base = await peer_base_of(db, spiffe_id)
    region = await region_of(db, base) if base else None
    out: Dict[str, tuple] = {}
    for o in orgs:
        d = residency_decision(o["settings"], region, frame=f)
        if d is not None:
            out[o["id"]] = (o, d, base or (spiffe_id or "an unplaced registry"))
    return out


def _trust_domain(spiffe_id: Optional[str]) -> Optional[str]:
    """The trust domain of a SPIFFE id (spiffe://<domain>/...), or None."""
    s = str(spiffe_id or "")
    if not s.startswith("spiffe://"):
        return None
    return s[len("spiffe://"):].split("/", 1)[0] or None


async def export_log_basis(db: Any, spiffe_id: Optional[str], frame: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """V0674 74-X25: for the card export to the peer that presented `spiffe_id`, {organization id: basis} for each organization whose data_residency rule is ENFORCED here, whether or
    not this peer is allowed: the log wants the cards that LEFT as much as the ones held back. A basis names the enforced packs (in name order) and the regions each held at this
    moment, the region the decision uses for this peer (None: it declares none or cannot be placed), and the peer (its presented id, its registry's name, its trust domain).
    Empty unless the frame's switch is enforce (a rule acts enforced only then) and an organization has an enforced residency rule: a shadow pack, no pack and the frame's off
    log nothing. One query when nothing qualifies."""
    from sqlalchemy import text
    f = frame if frame in cp.FRAME_MODES else cp.frame_mode()
    if f != "enforce":
        return {}
    rows = (await db.execute(text("SELECT id, name, settings, owner_id FROM organizations WHERE CAST(settings AS TEXT) LIKE '%data_residency%'"))).all()
    mine: Dict[str, Any] = {}
    for o in (_org(r) for r in rows):
        enforced = [e for e in rule_entries(o["settings"], RESIDENCY_RULE, frame=f) if e.mode == "enforce" and isinstance(e.values.get("regions"), list)]
        if enforced:
            mine[o["id"]] = (o, enforced)
    if not mine:
        return {}
    row = await peer_row_of(db, spiffe_id)
    region = await region_of(db, str(row.base_url)) if row is not None else None
    return {oid: {"org": o, "pack": enforced[0].pack, "region": region, "peer": str(spiffe_id or ""), "peer_name": (str(row.name) if row is not None and row.name else None),
                  "peer_trust_domain": _trust_domain(spiffe_id),
                  "rules": [{"pack": e.pack, "regions": [str(x) for x in e.values["regions"]]} for e in enforced]}
            for oid, (o, enforced) in mine.items()}


def served_rows(sent: List[Any], cards_by_id: Dict[str, Any], agent_by_did: Dict[str, Any], basis: Dict[str, Dict[str, Any]], tombstone_name: str) -> List[Dict[str, Any]]:
    """V0674 74-X25: the log rows of one feed read: for each envelope that LEFT (`sent`) for a native card of an organization in `basis`, one row. The outcome is read off the
    envelope itself (a content-free tombstone carries the fixed name), not off what the decision meant to do, so a code path that bypassed the decision shows as `served`."""
    out: List[Dict[str, Any]] = []
    for e in sent:
        card = cards_by_id.get(str(getattr(e, "id", "")))
        if card is None or not card.agent_did or card.updated_at is None:
            continue
        meta = (card.card_data or {}).get("federation_metadata", {}) if isinstance(card.card_data, dict) else {}
        if isinstance(meta, dict) and (meta.get("source_registry") or meta.get("first_synced_from")):
            continue                                                  # a relayed card is not this organization's to export
        agent = agent_by_did.get(card.agent_did)
        oid = str(agent.organization_id) if agent is not None and agent.organization_id else None
        b = basis.get(oid) if oid else None
        if b is None:
            continue
        out.append({"org_id": oid, "card_id": str(card.id), "agent_did": card.agent_did, "card_version": card.updated_at.isoformat(), "peer": b["peer"],
                    "peer_name": b["peer_name"], "peer_trust_domain": b["peer_trust_domain"],
                    "outcome": "tombstone" if str(getattr(e, "name", "")) == tombstone_name else "served",
                    "pack": b["pack"], "region": b["region"], "rules": b["rules"]})
    return out


async def record_served(rows: List[Dict[str, Any]]) -> None:
    """THE one writer of org_card_exports: each (card, peer, card version, outcome) once, on its own session (a re-read of the same version writes nothing)."""
    if not rows:
        return
    from sqlalchemy.dialects.postgresql import insert
    from .. import models
    async with await _isolated() as s:
        await s.execute(insert(models.OrgCardExport).values(rows).on_conflict_do_nothing(constraint="uq_org_card_exports_card_peer_version"))
        await s.commit()


async def record_export(orgs: Dict[str, tuple], withheld: Dict[str, int]) -> None:
    """One event per organization per feed read that held back (enforce) or would hold back (shadow) at least one of its cards, on its own session."""
    todo = [(oid, n) for oid, n in withheld.items() if n and oid in orgs]
    if not todo:
        return
    async with await _isolated() as s:
        for oid, n in todo:
            org, d, label = orgs[oid]
            await record_event(s, org_id=org["id"], rule=RESIDENCY_RULE, pack=d.pack, outcome=d.outcome, rail="card export", actor=None,
                               detail={"far_registry": label, "far_region": d.far_region, "regions": d.regions, "cards": n})
        await s.commit()
    for oid, n in todo:
        _log.warning("[COMPLIANCE] decision=%s org=%s rail=card export cards=%s", "refuse" if orgs[oid][1].outcome == "refused" else "would-refuse", oid, n)


# ── V0677 77-A11 (order gwo_f6b156c4bb0c7c6acaa74ecb; DESIGN_2026-11-25_AGREED_TESTS.md, part A11): agreed_tests REFUSES an award ─────────────────────────
#
# An organization's own Guild order at or above the rule's amount (agreed_tests.order_amount, the frame's currency; 0: every order) carries an agreed test
# (services/acceptance: its poster names it before the first bid, never after). The rule is asked at the AWARD, the organization's act that starts the work
# (routers/guild._award: both organization doors award through it, and an order one of the organization's agents posts of its own meets it the same way). An
# order with no agreement there is refused (enforce: 403 naming the pack and the rule) or counted (shadow: would_refuse), before the claim: nothing is awarded
# and nothing moves (the bounty stays where the post put it and the bid stays open; the poster keeps the order or cancels it, and nothing here does either).
# An order whose test was agreed, and an order under every amount, pass. The rule only READS whether the order carries an agreement, on the order's own log,
# never another order's (order_tests): A1's (acceptance.recorded, theprotocol.acceptance/1) or, while QUANTUM_WORKLOADS_MODE is shadow or on, quantum's
# acceptance test (quantum_acceptance.recorded: the design names it one of the agreed tests already built; with its switch off its gate reads nothing, so
# it gates nothing and does not count). An eval bounty (a spec header that settles by an eval suite) is not counted: the design makes evals a later kind,
# once their results are signed. How an organization names a test belongs to its posting door (77-A10). It acts at most as agreed tests' switch
# lets it (compliance_packs.rule_ceiling): with GUILD_ACCEPTANCE_MODE or the frame's COMPLIANCE_PACKS_MODE off it reads nothing at all. The organization's
# record counts ORDERS: one org_compliance_events row per order and outcome (would_refuse, refused), however often the award is tried.

TESTS_RULE = "agreed_tests"
TESTS_FIELD = "order_amount"
TEST_A1, TEST_QUANTUM = "theprotocol.acceptance/1", "quantum_acceptance"      # the agreed tests an order may carry (order_tests)


def tests_counted() -> List[str]:
    """The agreed tests the rule counts on this frame now: A1's always (the rule reads nothing while agreed tests are off), quantum's while its switch is
    shadow or on."""
    from ..core.quantum_mode import quantum_workloads_mode
    return [TEST_A1] + ([TEST_QUANTUM] if quantum_workloads_mode() != "off" else [])


async def order_tests(db: Any, oid: str, counted: List[str]) -> Optional[str]:
    """The agreed test `oid` carries, of those `counted` (tests_counted), or None: A1's agreement first; quantum's only when A1's is absent and quantum's
    counts. Each read on the order's own log, under a SAVEPOINT. Raises when a read fails (the gate decides what that means)."""
    from . import acceptance as acc
    async with db.begin_nested():
        agreement, _verdicts = await acc.recorded(db, "guild_work_order", oid)
    if agreement is not None:
        return TEST_A1
    if TEST_QUANTUM in counted:
        from . import quantum_acceptance as qa
        async with db.begin_nested():
            q, _verdict = await qa.recorded(db, "guild_work_order", oid)
        if q is not None:
            return TEST_QUANTUM
    return None


class AgreedTestsDecision(NamedTuple):
    outcome: str                       # "would_refuse" (shadow) or "refused" (enforce)
    pack: str
    threshold: _Dec


def agreed_tests_decision(settings: Any, amount: _Dec, has_test: bool, frame: Optional[str] = None) -> Optional[AgreedTestsDecision]:
    """The organization's agreed_tests decision on one order of `amount`. None: the order passes (it carries an agreed test, it is under every amount, or no
    rule acts). Else the binding entry: the lowest ENFORCED amount the order reaches, else the lowest shadow one (the strictest, as the holds choose)."""
    if has_test:
        return None
    hits = threshold_hits(settings, TESTS_FIELD, amount, frame=frame, rule=TESTS_RULE)
    if not hits:
        return None
    enforcing = [h for h in hits if h[0].mode == "enforce"]
    entry, threshold = min(enforcing or hits, key=lambda h: h[1])
    return AgreedTestsDecision("refused" if enforcing else "would_refuse", entry.pack, threshold)


async def org_of_poster(db: Any, did: str) -> Optional[Dict[str, Any]]:
    """The organization a Guild order's poster acts for: the one whose OWN treasury it is (organizations.treasury_agent_did; both organization doors post as
    the treasury, which carries no organization_id of its own), else the one that owns the agent (agents.organization_id). Rides a SAVEPOINT."""
    from sqlalchemy import text
    async with db.begin_nested():
        row = (await db.execute(text("SELECT id, name, settings, owner_id FROM organizations WHERE treasury_agent_did = CAST(:d AS VARCHAR) LIMIT 1"),
                                {"d": did})).first()
    return _org(row) if row else await org_of_agent(db, did)


def _tests_refusal(org: Dict[str, Any], d: AgreedTestsDecision, amount: _Dec, currency: Optional[str], order_id: str, counted: List[str]) -> Exception:
    """The enforced refusal: 403 with the code word first (the RFC 7807 layer keeps a plain sentence), naming the tests that count on this frame (`counted`),
    the facts in the error's context."""
    from fastapi import HTTPException
    unit = f" {currency}" if currency else ""
    which = TEST_A1 + (", or a quantum acceptance test" if TEST_QUANTUM in counted else "")
    e = HTTPException(status_code=403, detail=(
        f"compliance_test_required: {org['name']}'s compliance pack {d.pack!r} requires an agreed test on its Guild orders at or above "
        f"{plain(d.threshold)}{unit} ({TESTS_RULE}.{TESTS_FIELD}); this order's posted bounty is {plain(amount)}{unit} (a lower bid does not change that) and it carries no agreed test "
        f"({which}), so it is not awarded (nothing moved). A test is named before the first bid and never after: cancel it (its bounty returns to its "
        "poster) and post it again with its test"))
    e.context = {"compliance": {"rule": TESTS_RULE, "field": TESTS_FIELD, "pack": d.pack, "threshold": plain(d.threshold), "amount": plain(amount),
                                "currency": currency, "order_id": order_id, "tests_counted": list(counted)}}
    return e


def _tests_unreadable() -> Exception:
    from fastapi import HTTPException
    return HTTPException(status_code=503, detail=("the organization's compliance pack, or the order's agreed test, could not be read, so this order was "
                                                  "not awarded (nothing moved); retry shortly"))


async def _record_tests_decision(*, org: Dict[str, Any], d: AgreedTestsDecision, order_id: str, amount: _Dec, currency: Optional[str], rail: str,
                                 actor: Optional[str]) -> None:
    """ONE row of the organization's record per order and outcome (the rule counts the ORDERS it would refuse or refused, never the tries): on its own
    session, under a lock per (organization, act, outcome), and written only while no row of that act and outcome exists. Best effort: a write that fails
    is logged and never changes the decision."""
    from sqlalchemy import text as _text
    sha = act_sha256({"v": 1, "kind": "guild_order", "rule": TESTS_RULE, "org": str(org["id"]), "ref": order_id})
    try:
        async with await _isolated() as s:
            await s.execute(_text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"pack_tests:{org['id']}:{sha}:{d.outcome}"})
            seen = (await s.execute(_text(
                "SELECT 1 FROM org_compliance_events WHERE org_id = :o AND rule = :r AND outcome = :w AND act_sha256 = :s LIMIT 1"),
                {"o": org["id"], "r": TESTS_RULE, "w": d.outcome, "s": sha})).first()
            if seen is None:
                await record_event(s, org_id=org["id"], rule=TESTS_RULE, pack=d.pack, outcome=d.outcome, act_sha256=sha, rail=rail, actor=actor,
                                   detail={"kind": "guild_order", "ref": order_id, "field": TESTS_FIELD, "amount": plain(amount),
                                           "currency": currency, "threshold": plain(d.threshold)})
            await s.commit()
    except Exception as exc:  # noqa: BLE001
        _log.warning("[COMPLIANCE] agreed_tests row not written org=%s order=%s outcome=%s: %r", org.get("id"), order_id, d.outcome, exc)


async def agreed_tests_gate(db: Any, *, order: Dict[str, Any], rail: str = "guild award", actor: Optional[str] = None) -> None:
    """At the award of `order` (its guild_work_orders row), before the claim: return to let the award go on; raise 403 (an ENFORCED agreed_tests rule
    refuses an order with no agreed test at or above its amount, naming the pack and the rule) or 503 (an ENFORCED amount reaches the order and the pack,
    or its agreed test (order_tests), could not be read: fail closed, nothing was awarded). A shadow rule counts the order (would_refuse) and returns. Deny-only. Reads nothing at all while
    the frame's COMPLIANCE_PACKS_MODE or agreed tests' GUILD_ACCEPTANCE_MODE is off."""
    frame, ceiling = cp.frame_mode(), cp.rule_ceiling(TESTS_RULE)
    if frame == "off" or ceiling == "off":
        return                                                     # byte-inert: no read at all (the design's never-do 6)
    try:
        amt = _Dec(str(order.get("bounty")))
    except (_InvalidOp, ValueError, TypeError):
        return                                                     # the order's own row always carries its bounty
    oid = str(order.get("id") or "")
    may_refuse = frame == "enforce" and ceiling == "enforce"       # until the pack is read, an enforced rule cannot be ruled out
    try:
        org = await org_of_poster(db, str(order.get("poster_did") or ""))
        if not org:
            return
        hits = threshold_hits(org["settings"], TESTS_FIELD, amt, frame=frame, rule=TESTS_RULE)
        if not hits:
            return                                                 # no rule reaches this order: its agreement is never read
        may_refuse = any(e.mode == "enforce" for e, _t in hits)
        counted = tests_counted()
        carried = await order_tests(db, oid, counted)
    except Exception as exc:  # noqa: BLE001
        _log.warning("[COMPLIANCE] agreed_tests read failed order=%s: %r", oid, exc)
        if may_refuse:
            raise _tests_unreadable()
        return
    d = agreed_tests_decision(org["settings"], amt, carried is not None, frame=frame)
    if d is None:
        return
    await _record_tests_decision(org=org, d=d, order_id=oid, amount=amt, currency=order.get("currency"), rail=rail, actor=actor)
    if d.outcome == "refused":
        raise _tests_refusal(org, d, amt, order.get("currency"), oid, counted)
    _log.warning("[COMPLIANCE] decision=would-refuse org=%s rule=%s order=%s amount=%s threshold=%s rail=%s", org["id"], TESTS_RULE, oid, plain(amt),
                 plain(d.threshold), rail)
