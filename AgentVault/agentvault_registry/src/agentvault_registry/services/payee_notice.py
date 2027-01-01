"""92-CN point 7 (DESIGN_92CN): a payee on another registry hears that a payment its agent took up ran out, or ended
because the payer is revoked.

At the payer's registry: one row per token, written in the transaction that ends the token, and sent to the payee's home by
the expiry sweep, again for 48 hours until the home answers. A refusal ends it: a registry of an older release has no such
route and answers 404. The home is looked up at every try, so a first try that found nobody is not the last.

At the payee's home: one row per (registry, token), so a payment is said once, and the owner hears the sentence the owner of
a payee here hears. A notice only: nothing changes state and no units move.

Between two networks of two roots the route is on the partner's list only while the treaty's A2A act is on or closing."""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from ..core import peer_reader

logger = logging.getLogger(__name__)

EXPIRED, PAYER_REVOKED = "expired", "payer_revoked"
ROUTE = ("POST", "/api/v1/federation/a2a/payee-notice")
KEEP_HOURS = 48
PER_PASS = 100
PER_CALL = 50
# answers that do not end a notice: the home was busy (408, 425, 429), or says the payee is no agent of it (421)
_FOR_NOW = (408, 421, 425, 429)


async def write(db: Any, payments: Sequence[Tuple[str, Optional[str], Any, Optional[str]]], reason: str) -> int:
    """(token id, payee, amount, currency) of the tokens just ended: a row for each whose payee is no agent of this registry.
    The caller commits. A row that cannot be written is logged and never holds the sweep up."""
    from ..models import A2APayeeNotice, Agent
    payments = [p for p in payments if p[1]]
    if not payments:
        return 0
    try:
        async with db.begin_nested():
            here = set((await db.execute(select(Agent.did).where(Agent.did.in_({p[1] for p in payments})))).scalars())
            values = [{"heard_from": "", "token_id": str(tid), "payee_did": payee, "amount": amount, "currency": currency,
                       "reason": reason} for tid, payee, amount, currency in payments if payee not in here]
            if values:
                await db.execute(pg_insert(A2APayeeNotice).values(values).on_conflict_do_nothing())
            return len(values)
    except Exception:  # noqa: BLE001: a notice; the tokens end with or without it
        logger.warning("[A2APay] the notices for payees on other registries were not written", exc_info=True)
        return 0


async def home_of(db: Any, did: str) -> Optional[str]:
    """The name of the ACTIVE peer row the payee is homed on: a partner network's frame by the DID's issuer, else the source
    of its mirrored card (where that is of the DID's family), else the issuer's frame. None: not known now."""
    from ..models import AgentCard
    from . import agent_home, cross_root_reservations as crr, peer_identity
    rows = await peer_identity.peer_rows(db)
    partner = await crr.partner_frame_of(db, did)
    if partner:
        from ..routers import teg_integration as ti
        live = [r for r in await ti._rows_of_trust_domain(db, partner)
                if ti._is_partner_row(r) and str(r.status or "").upper() == "ACTIVE"]
        return sorted(live, key=lambda r: (str(r.peer_type or "").lower() != "partner", str(r.name)))[0].name if live else None
    data = (await db.execute(select(AgentCard.card_data).where(AgentCard.agent_did == did).limit(1))).scalar_one_or_none()
    meta = (data or {}).get("federation_metadata") or {}
    source = meta.get("source_registry") or meta.get("first_synced_from")
    row = None
    if source and agent_home.payment_family_ok(did, source, route="payee-notice"):
        row = peer_identity.peer_for_source_among(rows, source)
    if row is None:
        row = peer_identity.frame_row_among(rows, agent_home.did_issuer(did))
    return getattr(row, "name", None) if row is not None else None


async def post(db: Any, home: str, payload: Dict[str, Any]) -> int:
    """POST one notice to a payee's home and answer the status it gave. Raises when it was not sent or got no answer."""
    from ..routers import guild
    target = await guild._resolve_peer_url(db, home, route=ROUTE)
    await db.commit()                       # no transaction stays open over the call
    cfg, headers = guild._fed_client_config(target)
    # mTLS is the credential; this registry's internal secret means nothing to a peer frame.
    headers = {k: v for k, v in headers.items() if k.lower() != "x-federation-secret"}
    async with peer_reader.client("a2a_payee_notice", cls="A1", mode="row", **cfg) as client:
        r = await client.post(f"{target}{ROUTE[1]}", json=payload, headers=headers)
    return r.status_code


async def _answered(db: Any, token_ids: List[str], status: Optional[int]) -> None:
    """None: no answer, or no home known: the time of the try is kept and the try is not counted. A 2xx or a refusal ends it."""
    over = status is not None and (200 <= status < 300 or (400 <= status < 500 and status not in _FOR_NOW))
    await db.execute(text(
        "UPDATE a2a_payee_notices SET tries = tries + :n, tried_at = now(), answer = :a, "
        "done_at = CASE WHEN :over THEN now() ELSE done_at END "
        "WHERE heard_from = '' AND token_id = ANY(:ids) AND done_at IS NULL"),
        {"n": 0 if status is None else 1, "a": status, "over": bool(over), "ids": token_ids})
    await db.commit()


async def send_due(db: Any) -> int:
    """The expiry sweep's pass: what has no answer is sent, then again less often the longer it has none, for 48 hours. One
    call per payee and reason, so that a burst of lapses is one line at its home. A home that gives no answer is asked once a
    pass. Returns the number of calls made."""
    rows = (await db.execute(text(
        "SELECT token_id, payee_did, amount, currency, reason FROM a2a_payee_notices WHERE heard_from = '' AND done_at IS NULL "
        "AND created_at > now() - make_interval(hours => :keep) "
        "AND (tried_at IS NULL OR tried_at < now() - CASE WHEN answer IS NULL "
        "THEN LEAST(GREATEST((now() - created_at) / 2, interval '1 minute'), interval '60 minutes') "
        "ELSE make_interval(mins => LEAST(tries * tries, 60)) END) "
        "ORDER BY tried_at NULLS FIRST, created_at, token_id LIMIT :n"), {"keep": KEEP_HOURS, "n": PER_PASS})).mappings().all()
    calls: Dict[Tuple[str, str], List[Any]] = {}
    for row in rows:
        calls.setdefault((row["payee_did"], row["reason"]), []).append(row)
    silent: set = set()
    made = 0
    for (payee, reason), items in calls.items():
        for at in range(0, len(items), PER_CALL):
            chunk = items[at:at + PER_CALL]
            ids = [r["token_id"] for r in chunk]
            status = None
            try:
                home = await home_of(db, payee)
                if home is not None and home not in silent:
                    made += 1
                    status = await post(db, home, {"payee_did": payee, "reason": reason, "payments": [
                        {"token_id": r["token_id"], "amount": None if r["amount"] is None else str(r["amount"]),
                         "currency": r["currency"]} for r in chunk]})
                    logger.info("[A2APay] %d %s notice(s) for a payee on %s: %s", len(chunk), reason, home, status)
            except Exception as e:  # noqa: BLE001: no answer, or not sent: the next pass tries again
                silent.add(home)
                logger.warning("[A2APay] a notice for a payee on another registry was not sent: %s: %s", type(e).__name__, e)
                await db.rollback()
            await _answered(db, ids, status)
    return made


async def at_home(db: Any, host: str, payee_did: str, reason: str, payments: Sequence[Any]) -> int:
    """At the payee's home: keep what `host` said and answer how many of these payments are new. Commits."""
    from ..models import A2APayeeNotice
    new = 0
    for p in payments:
        written = await db.execute(pg_insert(A2APayeeNotice).values(
            heard_from=host, token_id=p.token_id, payee_did=payee_did, amount=p.amount, currency=p.currency, reason=reason,
            done_at=func.now()).on_conflict_do_nothing())
        new += written.rowcount or 0
    await db.commit()
    return new
