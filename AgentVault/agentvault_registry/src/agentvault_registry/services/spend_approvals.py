"""B3 (RBAC plan) — the step-up approval queue behind ``require_approval_above``.

Before this module, an amount over the agent's approval threshold was a DEAD-END deny
("no approval flow exists — amounts above this limit are refused"). Now the deny PARKS:

  1. the gate calls :func:`step_up`; with no usable approval it creates a PENDING row,
     pushes to the owning human (``security.spend_approval``), and the request is still
     denied — but with an actionable ``approval_pending:<id>`` reason;
  2. the human approves or denies from the sheet the push opens, or from the Approvals panel
     (Settings → Approvals), via the rails in ``routers/agent_authz_api.py``;
  3. the agent RETRIES the same spend; :func:`step_up` consumes the APPROVED row
     atomically (single UPDATE … WHERE status='approved' RETURNING) and the spend
     proceeds. One approval authorizes exactly ONE spend of exactly that shape.

Money rules honored:
- Deny-only / pre-escrow: nothing here moves value — Δ-irrelevant by construction.
- The parked row is written through an ISOLATED session (fresh sessionmaker session),
  because the request that triggered it is about to 403 and roll its own transaction
  back — the same problem the liability gate solves with commit-before-raise, solved
  here without committing any of the caller's half-done state.
- Consume-then-allow, never allow-then-consume: if the spend later fails, the human
  re-approves a fresh request; the failure mode is a second ask, never a double spend.
- Expiry is lazy (every query filters ``expires_at``), so no sweeper — B2's pattern.
- Matching is deliberately STRICT: same agent, exact amount, and when both sides carry
  a counterparty/currency they must match. An approval is not a blank cheque.

91-IN (A7): a request whose maker does not answer finds the owner of the organization the agent works in. After
SPEND_ASK_OWNER_AFTER_MINUTES (unset: never) the request stands in that owner's list, the owner is rung once, and may
decide it, but never approve a payment to their own side. One guarded UPDATE says who was first.
"""
from __future__ import annotations

import datetime as _dt
import logging
import os
import secrets
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

PENDING_TTL_MIN = 30    # how long a parked ask waits for the human
APPROVED_TTL_MIN = 15   # how long an approval stays usable before it self-expires

# The owner of the organization the agent works in, by the rule that exists (owner_reads.MY_PARTY_DIDS, second half): an active
# organization they own and an active member of it made the agent. Only where that owner is not the maker; no administrator,
# no approver. Joins `agent_spend_approvals s`.
OWNED = ("JOIN agents ag ON ag.did = s.agent_did "
         "JOIN organizations org ON org.id = ag.organization_id AND org.is_active AND org.owner_id <> ag.creator_developer_id "
         "JOIN organization_members mem ON mem.organization_id = org.id AND mem.developer_id = ag.creator_developer_id AND mem.is_active")
OWN_SIDE = "This payment goes to your own side, so the person who made the agent decides it."
NO_KEY = "A spend request is decided in the console or in Pocket, signed in; an API key cannot decide it."
THE_MAKER = "the person who made you"
DECIDED_BY = {"maker": "the person who made the agent", "organization_owner": "the organization's owner",
              "administrator": "an administrator"}


def own_side_sql(receiver: str, person: str) -> str:
    """True where the receiver is an agent this person made, or a treasury they may act for: a payment the organization's owner can
    only refuse, so they are neither listed nor rung for it. Never NULL, so it can stand behind NOT. `receiver` and `person` are
    columns or parameters of the statement it stands in."""
    from agentvault_registry.services.work_items import MY_TREASURIES
    return (f"COALESCE(EXISTS (SELECT 1 FROM agents own WHERE own.did = {receiver} AND own.creator_developer_id = {person}) "
            f"OR {receiver} IN ({MY_TREASURIES.replace(':dev', person)}), false)")


def ask_owner_after() -> Optional[int]:
    """SPEND_ASK_OWNER_AFTER_MINUTES: how long the maker has alone. Unset, empty or not a whole number from 0: the owner is
    never asked, as before."""
    raw = (os.getenv("SPEND_ASK_OWNER_AFTER_MINUTES") or "").strip()
    if not raw:
        return None
    if not raw.isdigit():
        logger.warning("[B3-STEPUP] SPEND_ASK_OWNER_AFTER_MINUTES is not a number of minutes: the owner is not asked")
        return None
    return int(raw)


def _clock(at: _dt.datetime) -> str:
    return f"{at.astimezone(_dt.timezone.utc):%H:%M} UTC"


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def _dec(v) -> Optional[Decimal]:
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError, TypeError):
        return None


class StepUpVerdict:
    __slots__ = ("allowed", "reason", "approval_id", "refused_by_limit", "said")

    def __init__(self, allowed: bool, reason: str, approval_id: Optional[str] = None, refused_by_limit: bool = False,
                 said: Optional[str] = None):
        self.allowed = allowed
        self.reason = reason
        self.approval_id = approval_id
        self.refused_by_limit = refused_by_limit   # the approval is there and unused; a limit refused at the last moment
        self.said = said                           # the refusal's whole sentence where there is more to say than the reason


async def asked_of(db, approval_id: str) -> Optional[Dict[str, Any]]:
    """Who a waiting request asks and until when, as the agent hears it: roles and an organization's name, never a person's."""
    row = (await db.execute(text("SELECT expires_at FROM agent_spend_approvals WHERE id = :i"), {"i": approval_id})).first()
    if row is None:
        return None
    who = [THE_MAKER]
    after = ask_owner_after()
    if after is not None:
        owner = (await db.execute(text(
            f"SELECT org.name, s.created_at + make_interval(mins => :after) AS from_at FROM agent_spend_approvals s {OWNED} "
            "WHERE s.id = :i AND s.created_at + make_interval(mins => :after) < s.expires_at "
            f"AND NOT {own_side_sql('s.counterparty_did', 'org.owner_id')}"),
            {"i": approval_id, "after": after})).first()
        if owner is not None:
            who.append(f"the owner of {owner[0]} from {_clock(owner[1])}")
    return {"until": row[0].isoformat(), "who": who}


async def asked_now(db, agent_did: str) -> Optional[Dict[str, Any]]:
    """The agent's newest request that still waits for a yes or no, with who it asks; None where nothing waits."""
    row = (await db.execute(text(
        "SELECT id, amount, currency FROM agent_spend_approvals WHERE agent_did = :d AND status = 'pending' AND expires_at > now() "
        "ORDER BY created_at DESC, id LIMIT 1"), {"d": agent_did})).first()
    if row is None:
        return None
    return {"id": row[0], "amount": format(row[1].normalize(), "f"), "currency": row[2], **await asked_of(db, row[0])}


async def _said_waiting(s, approval_id: str, reason: str) -> Optional[str]:
    """The payment's refusal while a request waits: the reason, then who is asked and until when."""
    try:
        asked = await asked_of(s, approval_id)
        if asked is None:
            return None
        until = _dt.datetime.fromisoformat(asked["until"])
        return (f"Agent spend policy violation: {reason}. Asked: {', and '.join(asked['who'])}. "
                f"Open until {_clock(until)}.")
    except Exception:  # noqa: BLE001  the refusal stands without the addition
        logger.warning("[B3-STEPUP] who is asked was not read for %s", approval_id, exc_info=True)
        return None


async def _isolated() -> AsyncSession:
    from agentvault_registry.database import get_async_session_maker
    return get_async_session_maker()()


async def approved_amounts(agent_did: str, counterparty_did: str, currency: str, limit: int = 3) -> List[Decimal]:
    """The amounts of this agent's approvals to this receiver that are approved and not used, oldest first (89-LH: the
    passport sends one of them again when the price moved a little). Reads only, on its own session; what cannot be read is
    no approval."""
    try:
        s = await _isolated()
        try:
            rows = (await s.execute(text(
                "SELECT amount FROM agent_spend_approvals WHERE agent_did = :d AND status = 'approved' AND expires_at > now() "
                "AND counterparty_did = :c AND currency = :cur ORDER BY resolved_at ASC LIMIT :n"
            ), {"d": agent_did, "c": counterparty_did, "cur": currency, "n": int(limit)})).all()
        finally:
            await s.close()
        return [Decimal(str(r[0])) for r in rows]
    except Exception as exc:  # noqa: BLE001  never a 500 on a money path over the queue
        logger.warning("[B3-STEPUP] approved amounts not read did=%s: %r", agent_did, exc)
        return []


async def step_up(*, agent_did: str, amount, currency: Optional[str],
                  counterparty_did: Optional[str], policy_reason: str, before_consume=None,
                  about: Optional[str] = None) -> StepUpVerdict:
    """Decide the over-threshold spend: consume a matching approval, or park a new ask.

    Runs entirely on its OWN session/transaction so the caller's inevitable 403 cannot
    roll the parked row away, and never raises — a step-up failure degrades to the
    original hard deny, never to a 500 on a money path.

    `about` (V0691 91-BD): what is asked in words, where "spend <amount>" would not say it (a raise moves less than the
    total that is judged). An approval is used only by a request with the same words: a yes to a raise pays nothing else.
    """
    amt = _dec(amount)
    if amt is None:
        return StepUpVerdict(False, policy_reason)
    s = await _isolated()
    try:
        # Lazy expiry sweep for this agent (cheap, indexed, keeps the queue honest).
        await s.execute(text(
            "UPDATE agent_spend_approvals SET status='expired', resolved_at=now() "
            "WHERE agent_did=:d AND status IN ('pending','approved') AND expires_at <= now()"
        ), {"d": agent_did})

        # 1. Atomic consume of ONE matching approval. NULL counterparty/currency on the
        #    approval means the ask itself carried none — then the retry must carry none
        #    either for those axes to match (strict, never a wildcard).
        row = (await s.execute(text(
            "UPDATE agent_spend_approvals SET status='consumed', consumed_at=now() "
            "WHERE id = (SELECT id FROM agent_spend_approvals "
            "            WHERE agent_did=:d AND status='approved' AND expires_at > now() "
            "              AND amount = CAST(:a AS NUMERIC) "
            "              AND counterparty_did IS NOT DISTINCT FROM CAST(:c AS VARCHAR) "
            "              AND currency IS NOT DISTINCT FROM CAST(:cur AS VARCHAR) "
            "              AND about IS NOT DISTINCT FROM CAST(:w AS VARCHAR) "
            "            ORDER BY resolved_at ASC LIMIT 1 FOR UPDATE SKIP LOCKED) "
            "RETURNING id"
        ), {"d": agent_did, "a": str(amt), "c": counterparty_did, "cur": currency, "w": about})).first()
        if row:
            # 89-LH: what the payment takes (its count in the hour, a capability's debit) is taken before the approval is
            # used up. A limit that refuses now leaves the approval as it was: it works when there is room again.
            why = await before_consume() if before_consume is not None else None
            if why:
                await s.rollback()
                return StepUpVerdict(False, why, row[0], refused_by_limit=True)
            await s.commit()
            await _audit("spend_approval_consumed", agent_did, row[0],
                         {"amount": str(amt), "currency": currency})
            logger.info("[B3-STEPUP] approval CONSUMED id=%s did=%s amount=%s",
                        row[0], agent_did, amt)
            return StepUpVerdict(True, f"approval_consumed:{row[0]}", row[0])

        # 2. A live pending twin? Don't spam a second row/push for the same retry loop.
        pend = (await s.execute(text(
            "SELECT id, status FROM agent_spend_approvals "
            "WHERE agent_did=:d AND status IN ('pending','denied') AND expires_at > now() "
            "  AND amount = CAST(:a AS NUMERIC) "
            "  AND counterparty_did IS NOT DISTINCT FROM CAST(:c AS VARCHAR) "
            "  AND about IS NOT DISTINCT FROM CAST(:w AS VARCHAR) "
            "ORDER BY created_at DESC LIMIT 1"
        ), {"d": agent_did, "a": str(amt), "c": counterparty_did, "w": about})).first()
        if pend:
            await s.commit()
            kind = "approval_pending" if pend[1] == "pending" else "approval_denied"
            said = await _said_waiting(s, pend[0], f"{kind}:{pend[0]}") if kind == "approval_pending" else None
            return StepUpVerdict(False, f"{kind}:{pend[0]}", pend[0], said=said)

        # 3. Park a fresh ask + push to the owning human.
        dev_id = (await s.execute(text(
            "SELECT creator_developer_id FROM agents WHERE did=:d"), {"d": agent_did})).scalar()
        if dev_id is None:
            await s.rollback()
            return StepUpVerdict(False, policy_reason)
        spa = f"spa_{secrets.token_hex(18)}"
        await s.execute(text(
            "INSERT INTO agent_spend_approvals "
            "(id, agent_did, developer_id, action, amount, currency, counterparty_did, "
            " status, reason, about, expires_at) VALUES "
            "(:id, :d, :dev, 'spend', CAST(:a AS NUMERIC), :cur, :c, 'pending', :r, :w, "
            " now() + make_interval(mins => :ttl))"
        ), {"id": spa, "d": agent_did, "dev": int(dev_id), "a": str(amt), "cur": currency,
            "c": counterparty_did, "r": policy_reason[:200], "w": about, "ttl": PENDING_TTL_MIN})
        await s.commit()
        await _audit("spend_approval_requested", agent_did, spa,
                     {"amount": str(amt), "currency": currency,
                      "counterparty": counterparty_did, "developer_id": int(dev_id)})
        await _push(int(dev_id), spa, agent_did, str(amt), currency, about)
        logger.info("[B3-STEPUP] approval PARKED id=%s did=%s amount=%s dev=%s",
                    spa, agent_did, amt, dev_id)
        return StepUpVerdict(False, f"approval_pending:{spa}", spa, said=await _said_waiting(s, spa, f"approval_pending:{spa}"))
    except Exception:  # noqa: BLE001 — degrade to the original deny, never 500 a money path
        logger.warning("[B3-STEPUP] step-up failed did=%s — falling back to hard deny",
                       agent_did, exc_info=True)
        try:
            await s.rollback()
        except Exception:  # noqa: BLE001
            pass
        return StepUpVerdict(False, policy_reason)
    finally:
        await s.close()


def sheet_link(approval_id: str) -> Optional[str]:
    """Where a push leads: the sheet that decides this one request."""
    from agentvault_registry.config import settings
    base = str(getattr(settings, "PUSH_APP_BASE_URL", "") or getattr(settings, "BASE_URL", "") or "").rstrip("/")
    return f"{base}/ui/#/pocket/needs-you?spend={approval_id}" if base else None


async def _notify(developer_id: int, approval_id: str, title: str, message: str, priority: str = "high") -> None:
    """Best-effort Pocket/desktop push — the human's phone is the whole point of B3."""
    try:
        from agentvault_registry.background_tasks.push_notify import notify
        await notify("security.spend_approval", [developer_id], title=title, message=message,
                     tags="moneybag", priority=priority, click=sheet_link(approval_id))
    except Exception:  # noqa: BLE001
        logger.debug("[B3-STEPUP] push skipped", exc_info=True)


async def _push(dev_id: int, approval_id: str, agent_did: str,
                amount: str, currency: Optional[str], about: Optional[str] = None) -> None:
    cur = f" {currency}" if currency else ""
    await _notify(dev_id, approval_id, "Spend approval needed",
                  f"Agent {agent_did[:28]}… {about or f'asks to spend {amount}{cur}'} (over its approval threshold). "
                  "Open this to allow it once or to refuse it.")


async def ring_owners(limit: int = 50) -> int:
    """The requests that have waited for their maker the set time: each is marked asked and then its organization's owner is
    rung, one transaction per request, so of two passes one rings. Run by the reapers' pass; never raises."""
    after = ask_owner_after()
    if after is None:
        return 0
    told = 0
    try:
        s = await _isolated()
        try:
            rows = (await s.execute(text(
                "SELECT s.id, s.agent_did, s.amount, s.currency, s.about, org.owner_id, org.name AS org_name, "
                f"(SELECT c.name FROM agent_cards c WHERE c.agent_did = s.agent_did LIMIT 1) AS agent_name FROM agent_spend_approvals s {OWNED} "
                "WHERE s.status = 'pending' AND s.expires_at > now() AND s.owner_asked_at IS NULL "
                f"AND NOT {own_side_sql('s.counterparty_did', 'org.owner_id')} "
                "AND s.created_at <= now() - make_interval(mins => :after) ORDER BY s.created_at, s.id LIMIT :n"),
                {"after": after, "n": int(limit)})).mappings().all()
            for row in rows:
                taken = (await s.execute(text(
                    "UPDATE agent_spend_approvals SET owner_asked_at = now() WHERE id = :i AND owner_asked_at IS NULL "
                    "AND status = 'pending' AND expires_at > now() RETURNING id"), {"i": row["id"]})).first()
                await s.commit()
                if not taken:
                    continue
                told += 1
                await _audit("spend_approval_owner_asked", row["agent_did"], row["id"], {"owner_developer_id": int(row["owner_id"])})
                cur = f" {row['currency']}" if row["currency"] else ""
                who = row["agent_name"] or f"{row['agent_did'][:28]}…"
                await _notify(int(row["owner_id"]), row["id"], f"Spend request in {row['org_name']}",
                              f"{who} {row['about'] or 'asks to spend ' + format(row['amount'].normalize(), 'f') + cur}. The person who made it has not "
                              "answered; as the organization's owner you can decide it.")
        finally:
            await s.close()
    except Exception as exc:  # noqa: BLE001  the reapers' pass goes on
        logger.warning("[B3-STEPUP] owners were not rung: %s: %s", type(exc).__name__, exc)
    return told


async def _audit(action: str, actor_id: str, approval_id: str, details: Dict[str, Any],
                 actor_type: str = "agent") -> None:
    """Durable lifecycle row on an ISOLATED session (the B1 pattern, rollback-proof)."""
    try:
        s = await _isolated()
        try:
            from agentvault_registry.services.admin_audit import log_ironkey_action
            await log_ironkey_action(
                s, action=action, actor_type=actor_type, actor_id=actor_id,
                target_type="spend_approval", target_id=approval_id,
                outcome="success", severity="info", details=details,
            )
            await s.commit()
        finally:
            await s.close()
    except Exception as e:  # noqa: BLE001
        # §S4: log_ironkey_action guards its own write, but the commit above does
        # not — a failure here means the spend decision happened and its IRONKEY
        # audit row does not exist. Best-effort stays best-effort; silent does not.
        logger.warning(
            "[B3-STEPUP] audit row NOT written for approval=%s action=%s: %s",
            approval_id, action, e,
        )


# ─────────────────────── developer-facing queue operations ───────────────────────

async def list_for_dev(db: AsyncSession, developer_id: int,
                       status: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
    q = ("SELECT id, agent_did, action, amount, currency, counterparty_did, status, reason, about, resolved_as, "
         "created_at, expires_at, resolved_at, consumed_at FROM agent_spend_approvals "
         "WHERE developer_id=:dev ")
    p: Dict[str, Any] = {"dev": developer_id, "lim": max(1, min(int(limit), 200))}
    if status:
        q += "AND status=:st "
        p["st"] = status
    q += "ORDER BY created_at DESC LIMIT :lim"
    rows = (await db.execute(text(q), p)).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        d["amount"] = str(d["amount"])
        for k in ("created_at", "expires_at", "resolved_at", "consumed_at"):
            if d.get(k) is not None:
                d[k] = d[k].isoformat()
        out.append(d)
    return out


async def _facts(db: AsyncSession, developer, approval_id: str) -> Dict[str, Any]:
    """The request with what this person is to it: the maker, the owner of the agent's organization (and whether it is their
    turn yet), an administrator, or nobody."""
    row = (await db.execute(text(
        "SELECT id, developer_id, agent_did, amount, currency, counterparty_did, status, reason, about, created_at, expires_at, "
        "resolved_at, resolved_as FROM agent_spend_approvals WHERE id = :id"), {"id": approval_id})).mappings().first()
    if row is None:
        return {}
    maker = row["developer_id"] == developer.id
    after = ask_owner_after()
    owner = None
    if not maker and after is not None:
        owner = (await db.execute(text(
            "SELECT org.id, org.name, s.created_at + make_interval(mins => :after) AS from_at, "
            f"s.created_at <= now() - make_interval(mins => :after) AS turn FROM agent_spend_approvals s {OWNED} "
            "WHERE s.id = :id AND org.owner_id = :dev"), {"id": approval_id, "dev": developer.id, "after": after})).mappings().first()
    return {"row": row, "maker": maker, "owner": owner, "admin": bool(getattr(developer, "is_admin", False))}


async def _own_side(db: AsyncSession, developer_id: int, did: Optional[str]) -> bool:
    """Is the receiver an agent this person created, or a treasury they may act for?"""
    if not did:
        return False
    return bool((await db.execute(text("SELECT " + own_side_sql("CAST(:c AS VARCHAR)", ":dev")),
                                  {"c": did, "dev": developer_id})).scalar())


def _decided(status_: str, as_: Optional[str], at: Optional[_dt.datetime]) -> str:
    """What the second one to decide is told: by whom and when."""
    if status_ == "expired" or at is None or as_ not in DECIDED_BY:
        return f"Approval is {status_}"
    return f"Approval is {status_}: decided by {DECIDED_BY[as_]} at {at.astimezone(_dt.timezone.utc):%Y-%m-%d %H:%M} UTC"


async def resolve(db: AsyncSession, developer, approval_id: str, decision: str, *, by_api_key: bool = False) -> Dict[str, Any]:
    """Approve or deny ONE pending ask, signed in: its maker, the owner of the agent's organization once it has waited the set
    time (never a payment to their own side), or a platform administrator. Raises HTTPException."""
    from fastapi import HTTPException, status as http_status
    if decision not in ("approved", "denied"):
        raise HTTPException(http_status.HTTP_422_UNPROCESSABLE_ENTITY, detail="decision must be approve|deny")
    facts = await _facts(db, developer, approval_id)
    if not facts:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, detail="Approval not found")
    row, owner, admin = facts["row"], facts["owner"], facts["admin"]
    if not (facts["maker"] or owner or admin):
        raise HTTPException(http_status.HTTP_403_FORBIDDEN, detail="Not your agent's approval")
    if by_api_key:                                           # a person says yes or no signed in, as in the rooms
        raise HTTPException(http_status.HTTP_403_FORBIDDEN, detail=NO_KEY)
    if row["status"] != "pending":
        raise HTTPException(http_status.HTTP_409_CONFLICT, detail=_decided(row["status"], row["resolved_as"], row["resolved_at"]))
    if owner and decision == "approved" and await _own_side(db, developer.id, row["counterparty_did"]):
        raise HTTPException(http_status.HTTP_403_FORBIDDEN, detail=OWN_SIDE)
    if owner and not admin:
        if not owner["turn"]:
            raise HTTPException(http_status.HTTP_403_FORBIDDEN,
                                detail=f"The person who made the agent is asked first; you can decide it from {_clock(owner['from_at'])}.")
    as_ = "maker" if facts["maker"] else "organization_owner" if owner and owner["turn"] else "administrator"
    # approve → the approval itself gets a FRESH short fuse; deny → resolved terminally.
    # ⚠ asyncpg deduces ONE type per parameter: reusing :st for the varchar SET and a
    # text comparison raises AmbiguousParameterError — so the branch is its own boolean.
    upd = (await db.execute(text(
        "UPDATE agent_spend_approvals SET status=:st, resolved_at=now(), "
        "resolved_by_developer_id=:by, resolved_as=:as_, "
        "expires_at = CASE WHEN CAST(:appr AS BOOLEAN) "
        "  THEN now() + make_interval(mins => :ttl) ELSE expires_at END "
        "WHERE id=:id AND status='pending' AND expires_at > now() RETURNING id"
    ), {"st": decision, "appr": decision == "approved", "by": developer.id, "as_": as_,
        "id": approval_id, "ttl": APPROVED_TTL_MIN})).first()
    if not upd:
        now = (await db.execute(text("SELECT status, resolved_as, resolved_at FROM agent_spend_approvals WHERE id = :id"),
                                {"id": approval_id})).first()
        raise HTTPException(http_status.HTTP_409_CONFLICT,
                            detail=_decided(now[0], now[1], now[2]) if now and now[0] != "pending" else "Approval expired")
    await db.commit()
    await _audit(f"spend_approval_{decision}",
                 str(developer.id), approval_id,
                 {"by_developer_id": developer.id, "resolved_as": as_}, actor_type="developer")
    if as_ == "organization_owner":
        cur = f" {row['currency']}" if row["currency"] else ""
        did_it = "allowed" if decision == "approved" else "refused"
        await _notify(int(row["developer_id"]), approval_id, f"The owner of {owner['name']} {did_it} a payment",
                      f"The owner of {owner['name']} {did_it} your agent's payment of {format(row['amount'].normalize(), 'f')}{cur}.",
                      priority="default")
    from agentvault_registry.services import step_notices
    step_notices.spend_event(approval_id, decision)        # V0689 89-ES: the agent that asked hears the answer
    return {"id": approval_id, "status": decision, "resolved_as": as_,
            "usable_for_minutes": APPROVED_TTL_MIN if decision == "approved" else 0}


async def one_for(db: AsyncSession, developer, approval_id: str) -> Dict[str, Any]:
    """One request as the sheet that decides it shows it: to its maker, the organization's owner once it is their turn, or an
    administrator. Anybody else hears that there is none."""
    from fastapi import HTTPException, status as http_status
    facts = await _facts(db, developer, approval_id)
    owner = facts.get("owner")
    if not facts or not (facts["maker"] or facts["admin"] or (owner and owner["turn"])):
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, detail="Approval not found")
    row = facts["row"]
    names: Dict[str, str] = {}
    for did in (row["agent_did"], row["counterparty_did"]):
        if did:
            name = (await db.execute(text("SELECT name FROM agent_cards WHERE agent_did = :d LIMIT 1"), {"d": did})).scalar()
            if name:
                names[did] = name
    org = (await db.execute(text(
        f"SELECT org.id, org.name FROM agent_spend_approvals s {OWNED} WHERE s.id = :id"), {"id": approval_id})).first()
    gone = row["status"] == "pending" and row["expires_at"] <= (await db.execute(text("SELECT now()"))).scalar()
    why_not = None
    if owner and not facts["maker"] and await _own_side(db, developer.id, row["counterparty_did"]):
        why_not = OWN_SIDE
    return {
        "id": row["id"], "status": "expired" if gone else row["status"],
        "amount": format(row["amount"].normalize(), "f"), "currency": row["currency"], "reason": row["reason"], "about": row["about"],
        "created_at": row["created_at"].isoformat(), "expires_at": row["expires_at"].isoformat(),
        "agent": {"did": row["agent_did"], "name": names.get(row["agent_did"])},
        "to": {"did": row["counterparty_did"], "name": names.get(row["counterparty_did"])} if row["counterparty_did"] else None,
        "organization": {"id": str(org[0]), "name": org[1]} if org else None,
        "you_are": "maker" if facts["maker"] else "organization_owner" if owner else "administrator",
        "may_allow": why_not is None, "why_not": why_not,
        "decided": ({"as": row["resolved_as"], "at": row["resolved_at"].isoformat()}
                    if row["resolved_as"] and row["resolved_at"] else None),
        "usable_for_minutes": APPROVED_TTL_MIN,
    }
