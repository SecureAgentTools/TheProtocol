"""What waits for a person, in one read (91-IN, DESIGN_91IN section 2).

The list holds only what this person can decide: the agents they created that can act (active, not suspended or revoked, the rule by
which an owner's session is opened) and the organizations they own or administer (services/work_items.MY_TREASURIES), never everything
they may read. It changes nothing: no read mark, no expiry written.
One statement per kind and no loop over agents. Each kind reads inside its own savepoint, so one that fails is named in
`not_read` and takes nothing with it; `number` sums what was read."""
from __future__ import annotations

import datetime as dt
import json
import logging
from decimal import Decimal, InvalidOperation
from typing import Any, Awaitable, Callable, Dict, List, Mapping, NamedTuple, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ChatApproval, ChatApprovalAmendment
from ..security import came_by_api_key
from . import chat_approvals as ca
from . import chat_service as cs
from . import membership, memory_page, memory_store, spend_approvals
from .contract_views import checked_block
from .work_items import MY_TREASURIES

logger = logging.getLogger(__name__)

PER_KIND = 50
NOW_WITHIN = dt.timedelta(hours=1)
OFFER_LAPSES_WITHIN = dt.timedelta(hours=48)
ATTESTATION_LAPSES_WITHIN = dt.timedelta(days=14)
SAYS_MAX = 280
LINK_MAX = 2000

GROUPS = ("now", "holds", "rest", "votes", "know")
# the group a kind stands in until it runs out within the hour, when the counted ones move to "now"
BASE_GROUP = {"card": "rest", "plan_stopped": "holds", "plan_change": "holds", "spend": "holds", "confirm": "rest", "bids": "holds",
              "delivery": "holds", "part": "holds", "claim": "holds", "proposal": "holds", "offer": "rest", "join": "rest", "dispute": "holds", "step": "holds",
              "funding": "holds", "memory": "rest", "question": "votes", "vote": "votes", "code_vote": "votes", "look_vote": "votes", "work": "know",
              "lapses": "know"}
COUNTED = frozenset(k for k, g in BASE_GROUP.items() if g in ("holds", "rest"))
# kinds whose page is opened by acting as the agent concerned (an organization's rows open its own page instead)
ACTS_AS = frozenset({"bids", "delivery", "part", "claim", "proposal", "offer", "dispute", "step", "work", "lapses", "question"})

_ALL_AGENTS = "SELECT a.did FROM agents a WHERE a.creator_developer_id = :dev"
# those that can act: a page opened for any other has no button (routers/developers.owner_mint_refusal)
_AGENTS = _ALL_AGENTS + " AND a.status = 'active' AND COALESCE(a.enforcement_status, 'active') NOT IN ('suspended', 'revoked')"
_AGENTS_ARRAY = f"ANY(ARRAY({_AGENTS}))"
# the agents and the organization treasuries this person decides for
_DIDS_ARRAY = f"ANY(ARRAY({_AGENTS} UNION {MY_TREASURIES}))"
# every organization this person owns or administers (MY_TREASURIES' rule without asking for a treasury)
_ADMINISTERED = ("SELECT g.id FROM organizations g WHERE g.is_active AND (g.owner_id = :dev OR EXISTS (SELECT 1 FROM organization_members m "
                 "WHERE m.organization_id = g.id AND m.developer_id = :dev AND m.is_active AND m.role IN ('owner', 'admin')))")
# a contract an order opened belongs to the order's row (work_items.CONTRACTS_BRANCH's rule)
_NOT_AN_ORDERS = ("NOT EXISTS (SELECT 1 FROM guild_work_orders x WHERE x.contract_id = c.id) "
                  "AND NOT (c.origin_surface = 'guild' AND EXISTS (SELECT 1 FROM guild_work_orders x2 WHERE x2.id = c.origin_ref))")
# the accept that is still setting the client's units aside (contract_views.turn's own exception)
_NOT_SETTING_ASIDE = ("NOT (c.status = 'agreed' AND c.escrow_ref IS NULL AND COALESCE(c.total_amount, 0) > 0 "
                      "AND c.origin_surface IS DISTINCT FROM 'legacy')")


class Who(NamedTuple):
    developer: Any
    dev: int
    actor: Any


class Found(NamedTuple):
    rows: List[Dict[str, Any]]      # at most what is shown (before the cap), each as _row builds it
    total: int                      # how many there are, shown or not


NOTHING = Found([], 0)


# ── small words ──────────────────────────────────────────────────────────────

def amount_text(value: Any) -> Optional[str]:
    """An amount as plain words: no exponent and no zeros at the end ("12.5", "3")."""
    if value is None:
        return None
    try:
        d = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite():
        return None
    return format(d.normalize(), "f")


def says_of(value: Any) -> Optional[str]:
    """The first lines of what somebody wrote: words only, at most SAYS_MAX characters."""
    if not isinstance(value, str):
        return None
    words = " ".join("".join(ch if ch.isprintable() or ch.isspace() else " " for ch in value).split())
    if not words:
        return None
    return words if len(words) <= SAYS_MAX else words[:SAYS_MAX - 1].rstrip() + "…"


def link_of(value: Any) -> Optional[str]:
    """An address a page may open: https or http, one token, nothing else."""
    if not isinstance(value, str) or len(value) > LINK_MAX or any(ch.isspace() or not ch.isprintable() for ch in value):
        return None
    return value if value.lower().startswith(("https://", "http://")) else None


def _obj(value: Any) -> Dict[str, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


# 90-HA: `again_until` ahead of now means the worker may hand in again, so the delivery waits on the worker, not on the payer
_NOT_AGAIN = "({0}.again_until IS NULL OR {0}.again_until <= now())"


def _hand_in_due(part: Mapping[str, Any], now: dt.datetime) -> Optional[dt.datetime]:
    """Until when a part of another registry's contract is to be handed in: its date while it is pending, the end of the time to
    hand in again while a failed test leaves it open."""
    if part.get("status") == "pending":
        return _when(part.get("due_at"))
    again = _when(part.get("again_until")) if part.get("status") == "submitted" else None
    return again if again and again > now else None


def _when(value: Any) -> Optional[dt.datetime]:
    if isinstance(value, str):
        try:
            value = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if isinstance(value, dt.datetime):
        return value if value.tzinfo else value.replace(tzinfo=dt.timezone.utc)
    return None


def _row(kind: str, ident: Any, *, title: str, page: str, opens_id: Any, for_did: Optional[str] = None, org: Optional[Tuple[str, str]] = None,
         from_did: Optional[str] = None, from_name: Optional[str] = None, amount: Any = None, currency: Optional[str] = None,
         until: Any = None, since: Any = None, says: Any = None, link: Any = None, count: Optional[int] = None,
         act_as: Optional[str] = None, ref: Optional[str] = None, to: Optional[str] = None) -> Dict[str, Any]:
    return {"id": f"{kind}:{ident}", "kind": kind, "title": title or "", "amount": amount_text(amount), "currency": currency or None,
            "until": _when(until), "since": _when(since), "says": says_of(says), "link": link_of(link), "count": count,
            # `ref`: the record inside the page (the card a room's link opens)
            "opens": {"page": page, "id": None if opens_id is None else str(opens_id), "act_as": act_as, "org_id": org[0] if org else None,
                      "ref": ref},
            # `to`: whom a spend request pays, beside the name in its title (a name is chosen freely, so both are shown)
            "to": to, "_for_did": for_did, "_org": org, "_from_did": from_did, "_from_name": from_name}


def _found(rows: List[Dict[str, Any]], result_rows: List[Mapping[str, Any]]) -> Found:
    return Found(rows, int(result_rows[0]["total"]) if result_rows else 0)


async def _all(db: AsyncSession, sql: str, **params: Any) -> List[Mapping[str, Any]]:
    return list((await db.execute(text(sql), params)).mappings().all())


def _guild_on() -> bool:
    from ..routers.guild import guild_enabled
    return guild_enabled()


def _contracts_on() -> bool:
    from ..routers.contracts_v2 import contracts_v2_enabled
    return contracts_v2_enabled()


# ── cards ────────────────────────────────────────────────────────────────────

async def _decidable(db: AsyncSession, who: Who, query) -> List[Any]:
    """The rows of a mine_to_decide query this person may read in their rooms today (the list's own read rule)."""
    return await ca.of_rooms_read(db, [tuple(r) for r in (await db.execute(query)).all()], who.actor)


async def _card_rows(db: AsyncSession, who: Who, kind: str, found: List[Any]) -> Found:
    rows = [item[0] for item in found]
    agents, _devs = await ca.names_for(db, rows)
    out = []
    for item in found:
        card, conv, org = item[0], item[1], item[2]
        asked_by_member = getattr(card, "requester_developer_id", None) is not None
        out.append(_row(kind, card.id, title=card.title, page="room", opens_id=conv.id, ref=card.id, org=(org.id, org.name),
                        from_did=None if asked_by_member else card.requester_agent_did,
                        from_name=agents.get(ca.requester_key(card)) or None,
                        until=card.expires_at, since=card.created_at))
    return Found(out, len(out))


async def _cards(db: AsyncSession, who: Who, now: dt.datetime) -> Found:
    if not ca.enabled():
        return NOTHING
    return await _card_rows(db, who, "card", await _decidable(db, who, ca.mine_to_decide(
        who.dev, ChatApproval.status == "pending", ChatApproval.expires_at > now)))


async def _plans_stopped(db: AsyncSession, who: Who, now: dt.datetime) -> Found:
    if not ca.enabled():
        return NOTHING
    return await _card_rows(db, who, "plan_stopped", await _decidable(db, who, ca.mine_to_decide(
        who.dev, ChatApproval.is_plan.is_(True), ChatApproval.status == "approved", ChatApproval.plan_halted_at.isnot(None),
        ChatApproval.plan_withdrawn_at.is_(None), ChatApproval.expires_at > now)))


async def _plan_changes(db: AsyncSession, who: Who, now: dt.datetime) -> Found:
    if not ca.enabled():
        return NOTHING
    query = (ca.mine_to_decide(who.dev, ChatApproval.status == "approved", ChatApproval.plan_withdrawn_at.is_(None),
                               ChatApproval.expires_at > now)
             .add_columns(ChatApprovalAmendment)
             .join(ChatApprovalAmendment, ChatApprovalAmendment.approval_id == ChatApproval.id)
             .where(ChatApprovalAmendment.status == "pending", ChatApprovalAmendment.expires_at > now))
    out = []
    for card, conv, org, change in await _decidable(db, who, query):
        out.append(_row("plan_change", change.id, title=card.title, page="room", opens_id=conv.id, ref=card.id, org=(org.id, org.name),
                        from_did=change.asked_by_agent_did, until=change.expires_at, since=change.asked_at))
    return Found(out, len(out))


# ── spend requests and confirmations ─────────────────────────────────────────

async def _spend(db: AsyncSession, who: Who, now: dt.datetime) -> Found:
    columns = "SELECT s.id, s.agent_did, s.amount, s.currency, s.counterparty_did, s.about, s.created_at, s.expires_at, "
    pending = "s.status = 'pending' AND s.expires_at > :now"
    mine = f"{columns}NULL AS org_id, NULL AS org_name FROM agent_spend_approvals s WHERE s.developer_id = :dev AND {pending}"
    params: Dict[str, Any] = {"dev": who.dev, "now": now, "cap": PER_KIND}
    after = spend_approvals.ask_owner_after()
    if after is not None:       # 91-IN A7: what a member's agent has waited for long enough also stands with its organization's owner
        mine += (f" UNION ALL {columns}CAST(org.id AS VARCHAR) AS org_id, org.name AS org_name FROM agent_spend_approvals s "
                 f"{spend_approvals.OWNED} WHERE org.owner_id = :dev AND s.developer_id <> :dev AND {pending} AND s.created_at <= :cutoff "
                 f"AND NOT {spend_approvals.own_side_sql('s.counterparty_did', ':dev')}")
        params["cutoff"] = now - dt.timedelta(minutes=after)
    got = await _all(db, f"SELECT *, count(*) OVER () AS total FROM ({mine}) q ORDER BY expires_at, id LIMIT :cap", **params)
    # "who asks" is the agent itself; the title names whom it pays (_name_all), and `to` carries that one's DID
    return _found([_row("spend", r["id"], title=r["counterparty_did"] or "", to=r["counterparty_did"], page="spend", opens_id=r["id"], for_did=r["agent_did"],
                        org=(r["org_id"], r["org_name"]) if r["org_id"] else None,
                        from_did=r["agent_did"], amount=r["amount"], currency=r["currency"], until=r["expires_at"], since=r["created_at"],
                        says=r["about"])                          # 91-BD: what moves, where the amount alone would mislead
                   for r in got], got)


async def _confirms(db: AsyncSession, who: Who, now: dt.datetime) -> Found:
    got = await _all(db, (
        "SELECT c.id, c.action_type, c.facts, c.created_at, c.expires_at, m.agent_did, count(*) OVER () AS total "
        "FROM liability_challenges c LEFT JOIN liability_mandates m ON m.id = c.mandate_id "
        "WHERE c.developer_id = :dev AND c.status = 'pending' AND c.expires_at > :now ORDER BY c.expires_at, c.id LIMIT :cap"),
        dev=who.dev, now=now, cap=PER_KIND)
    out = []
    for r in got:
        facts = _obj(r["facts"])
        # no fact beyond the sum leaves here: some carry a code that the asking screen shows and the person types
        out.append(_row("confirm", r["id"], title=r["action_type"], page="confirm", opens_id=r["id"], for_did=r["agent_did"],
                        amount=facts.get("amount"), currency=facts.get("currency") if isinstance(facts.get("currency"), str) else None,
                        until=r["expires_at"], since=r["created_at"]))
    return _found(out, got)


# ── orders ───────────────────────────────────────────────────────────────────

async def _bids(db: AsyncSession, who: Who, now: dt.datetime) -> Found:
    if not _guild_on():
        return NOTHING
    got = await _all(db, (
        "SELECT o.id, o.title, o.bounty, o.currency, o.deadline, o.created_at, o.poster_did, b.n AS bids, count(*) OVER () AS total "
        "FROM guild_work_orders o "
        "JOIN LATERAL (SELECT count(*) AS n FROM guild_bids g WHERE g.order_id = o.id AND g.status = 'open') b ON b.n > 0 "
        f"WHERE o.status = 'open' AND o.poster_did = {_DIDS_ARRAY} ORDER BY o.deadline ASC NULLS LAST, o.id LIMIT :cap"),
        dev=who.dev, cap=PER_KIND)
    return _found([_row("bids", r["id"], title=r["title"], page="order", opens_id=r["id"], for_did=r["poster_did"], amount=r["bounty"],
                        currency=r["currency"], until=r["deadline"], since=r["created_at"], count=int(r["bids"])) for r in got], got)


async def _questions(db: AsyncSession, who: Who, now: dt.datetime) -> Found:
    """91-BD: open orders with a question nobody has answered yet, one row per order: the first one, and how many."""
    if not _guild_on():
        return NOTHING
    got = await _all(db, (
        "SELECT o.id, o.title, o.deadline, o.poster_did, q.n AS questions, q.since, q.says, q.asker_did, count(*) OVER () AS total "
        "FROM guild_work_orders o "
        "JOIN LATERAL (SELECT count(*) AS n, min(x.created_at) AS since, (array_agg(x.question ORDER BY x.id))[1] AS says, "
        "(array_agg(x.asker_did ORDER BY x.id))[1] AS asker_did FROM guild_order_questions x WHERE x.order_id = o.id "
        "AND x.answered_at IS NULL AND x.question_withdrawn_at IS NULL) q ON q.n > 0 "
        f"WHERE o.status = 'open' AND o.poster_did = {_DIDS_ARRAY} ORDER BY o.deadline ASC NULLS LAST, o.id LIMIT :cap"),
        dev=who.dev, cap=PER_KIND)
    return _found([_row("question", r["id"], title=r["title"], page="order", opens_id=r["id"], for_did=r["poster_did"],
                        from_did=r["asker_did"], until=r["deadline"], since=r["since"], says=r["says"], count=int(r["questions"]))
                   for r in got], got)


async def _deliveries(db: AsyncSession, who: Who, now: dt.datetime) -> Found:
    """Orders whose work waits for the person's answer, and only while their yes would be taken: not while a code change of the order
    is unmerged (services/code_changes.settlement_gate) nor while an agreed test's verdict is still to come. Everybody listed here
    posted the order (their agent or their treasury), so routers/guild._may_see_deliverable answers yes for each."""
    if not _guild_on():
        return NOTHING
    from ..background_tasks.guild_order_reaper import submitted_timeout_days
    from . import acceptance
    from .asleep import off_since_sql
    tested = acceptance.payer_waits_sql("guild_work_order", "o.id", "o.submitted_at")
    got = await _all(db, (
        "SELECT o.id, o.title, o.bounty, o.currency, o.submitted_at, o.created_at, o.poster_did, o.worker_did, "
        "o.deliverable ->> 'text' AS says, o.deliverable ->> 'uri' AS link, count(*) OVER () AS total, "
        f"{off_since_sql('o.submitted_at')} AS off "       # V0691 91-SC: the time this network was off does not count
        f"FROM guild_work_orders o WHERE o.status = 'submitted' AND o.poster_did = {_DIDS_ARRAY} AND {_NOT_AGAIN.format('o')} "
        "AND NOT COALESCE((SELECT c.state <> 'merged' FROM code_changes c WHERE c.order_id = o.id ORDER BY c.created_at DESC LIMIT 1), FALSE) "
        f"AND NOT ({tested}) ORDER BY o.submitted_at ASC NULLS LAST, o.id LIMIT :cap"), dev=who.dev, cap=PER_KIND)
    days = submitted_timeout_days()
    out = []
    for r in got:
        handed = _when(r["submitted_at"])
        out.append(_row("delivery", r["id"], title=r["title"], page="order", opens_id=r["id"], for_did=r["poster_did"],
                        from_did=r["worker_did"], amount=r["bounty"], currency=r["currency"],
                        until=handed + dt.timedelta(days=days) + r["off"] if handed else None, since=handed or r["created_at"],
                        says=r["says"], link=r["link"]))
    return _found(out, got)


# ── contracts ────────────────────────────────────────────────────────────────

async def _parts(db: AsyncSession, who: Who, now: dt.datetime) -> Found:
    """Parts handed in on contracts whose client is the person's side, while their yes would be taken. A contract's home is its
    client's registry, so a copy held elsewhere never waits for its client here. What ends the payer's time is the contract's deadline
    and its grace (background_tasks/contract_reaper._sweep_deadline_disputes), not the date the part was due."""
    if not _contracts_on():
        return NOTHING
    from . import acceptance
    from .deadline_grace import grace_hours
    tested = acceptance.payer_waits_sql("contract_milestone", "p.contract_id", "p.submitted_at", seq="p.seq")
    got = await _all(db, (
        "SELECT c.id, c.title, c.currency, c.client_did, c.provider_did, c.created_at, c.deadline, c.origin_surface, m.amount, "
        "m.first_at, m.first AS part, count(*) OVER () AS total "
        "FROM contracts c JOIN LATERAL (SELECT sum(p.amount) AS amount, min(p.submitted_at) AS first_at, "
        "  (array_agg(CAST(p.deliverable AS TEXT) ORDER BY p.seq))[1] AS first FROM contract_milestones p "
        f"  WHERE p.contract_id = c.id AND p.status = 'submitted' AND {_NOT_AGAIN.format('p')} AND NOT ({tested}) "
        "  HAVING count(*) > 0) m ON TRUE "
        f"WHERE c.status IN ('agreed', 'in_progress') AND c.client_did = {_DIDS_ARRAY} AND {_NOT_SETTING_ASIDE} AND {_NOT_AN_ORDERS} "
        "ORDER BY c.deadline ASC NULLS LAST, c.id LIMIT :cap"), dev=who.dev, cap=PER_KIND)
    grace = dt.timedelta(hours=grace_hours())
    out = []
    for r in got:
        delivered = _obj(r["part"])
        # the sweep's own condition: a deadline, and a contract that is not an order's mirror
        deadline = _when(r["deadline"]) if r["origin_surface"] not in (None, "guild") else None
        out.append(_row("part", r["id"], title=r["title"], page="contract", opens_id=r["id"], for_did=r["client_did"],
                        from_did=r["provider_did"], amount=r["amount"], currency=r["currency"],
                        until=deadline + grace if deadline else None, since=r["first_at"] or r["created_at"],
                        says=delivered.get("text"), link=delivered.get("pr_url") or delivered.get("uri")))
    return _found(out, got)


async def _copies(db: AsyncSession, who: Who, where: str, **params: Any) -> List[Mapping[str, Any]]:
    """Contracts held on their client's registry whose provider is an agent of this person: the copy here, with its block where this
    registry has checked it. `where` is SQL of this module."""
    block = checked_block("r")
    return await _all(db, (
        f"SELECT r.cid, r.title, r.currency, r.total_amount, r.client_did, r.provider_did, r.created_at, {block} AS view, "
        f"count(*) OVER () AS total FROM contract_replicas r WHERE r.provider_did = {_AGENTS_ARRAY} AND {where} "
        "ORDER BY r.created_at, r.cid LIMIT :cap"), dev=who.dev, cap=PER_KIND, **params)


async def _offers(db: AsyncSession, who: Who, now: dt.datetime) -> Found:
    if not _contracts_on():
        return NOTHING
    got = await _all(db, (
        "SELECT c.id, c.title, c.total_amount, c.currency, c.client_did, c.provider_did, c.offer_expires_at, c.created_at, "
        "count(*) OVER () AS total FROM contracts c "
        f"WHERE c.status = 'offered' AND c.provider_did = {_AGENTS_ARRAY} AND (c.offer_expires_at IS NULL OR c.offer_expires_at > :now) "
        f"AND {_NOT_AN_ORDERS} ORDER BY c.offer_expires_at ASC NULLS LAST, c.id LIMIT :cap"), dev=who.dev, now=now, cap=PER_KIND)
    ends = f"CAST(({checked_block('r')}) ->> 'offer_expires_at' AS timestamptz)"
    far = await _copies(db, who, f"r.status = 'offered' AND COALESCE({ends} > :now, TRUE)", now=now)
    out = [_row("offer", r["id"], title=r["title"], page="contract", opens_id=r["id"], for_did=r["provider_did"],
                from_did=r["client_did"], amount=r["total_amount"], currency=r["currency"], until=r["offer_expires_at"],
                since=r["created_at"]) for r in got]
    out += [_row("offer", r["cid"], title=r["title"], page="contract", opens_id=r["cid"], for_did=r["provider_did"],
                 from_did=r["client_did"], amount=r["total_amount"], currency=r["currency"],
                 until=_obj(r["view"]).get("offer_expires_at"), since=r["created_at"]) for r in far]
    return Found(out, (int(got[0]["total"]) if got else 0) + (int(far[0]["total"]) if far else 0))


# ── organizations, disputes, runs, the treasury's queue ──────────────────────

async def _joins(db: AsyncSession, who: Who, now: dt.datetime) -> Found:
    got = await _all(db, (
        "SELECT r.id, r.agent_did, r.created_at, g.id AS org_id, g.name AS org_name, count(*) OVER () AS total "
        "FROM organization_agent_requests r JOIN organizations g ON g.id = r.organization_id "
        f"WHERE r.status = 'pending' AND g.id = ANY(ARRAY({_ADMINISTERED})) ORDER BY r.created_at, r.id LIMIT :cap"),
        dev=who.dev, cap=PER_KIND)
    return _found([_row("join", r["id"], title="", page="organization", opens_id=r["org_id"], org=(r["org_id"], r["org_name"]),
                        from_did=r["agent_did"], since=r["created_at"]) for r in got], got)


async def _disputes(db: AsyncSession, who: Who, now: dt.datetime) -> Found:
    got = await _all(db, (
        f"SELECT d.id, d.complainant_did, d.defendant_did, d.created_at, (d.complainant_did = {_DIDS_ARRAY}) AS mine_complains, "
        "count(*) OVER () AS total FROM disputes d WHERE d.status IN ('OPEN', 'VOTING') "
        f"AND (d.complainant_did = {_DIDS_ARRAY} OR d.defendant_did = {_DIDS_ARRAY}) ORDER BY d.created_at, d.id LIMIT :cap"),
        dev=who.dev, cap=PER_KIND)
    out = []
    for r in got:
        mine, other = ((r["complainant_did"], r["defendant_did"]) if r["mine_complains"]
                       else (r["defendant_did"], r["complainant_did"]))
        out.append(_row("dispute", r["id"], title=f"#{r['id']}", page="dispute", opens_id=r["id"], for_did=mine, from_did=other,
                        since=r["created_at"]))
    return _found(out, got)


async def _steps(db: AsyncSession, who: Who, now: dt.datetime) -> Found:
    """Runs with a step that needs attention (services/workflows._step_view): parked, or its order ended or settled with no pass.
    An organization's run is acted on by its commissioner only, so it is the row of the person whose agent that is."""
    if not _guild_on():
        return NOTHING
    got = await _all(db, (
        "SELECT w.id, w.title, w.owner_did, w.organization_id, w.commissioner_did, w.created_at, g.name AS org_name, "
        "count(*) OVER () AS total FROM agent_workflows w LEFT JOIN organizations g ON g.id = w.organization_id "
        "WHERE w.status = 'running' "
        f"AND ((w.organization_id IS NULL AND w.owner_did = {_AGENTS_ARRAY}) "
        f"  OR (w.organization_id IS NOT NULL AND w.commissioner_did = {_AGENTS_ARRAY})) "
        "AND EXISTS (SELECT 1 FROM agent_workflow_steps s LEFT JOIN guild_work_orders o ON o.id = s.order_id "
        "  WHERE s.workflow_id = w.id AND (s.parked_reason IS NOT NULL OR (s.receipt IS NULL AND s.skipped_at IS NULL "
        "    AND (o.status IN ('cancelled', 'refunded', 'expired') OR (o.status = 'settled' AND "
        "      (SELECT e.payload ->> 'resolution' FROM guild_order_events e WHERE e.order_id = o.id AND e.event_type = 'settled' "
        "       ORDER BY e.seq DESC LIMIT 1) IS NOT NULL)))) ) ORDER BY w.created_at, w.id LIMIT :cap"),
        dev=who.dev, cap=PER_KIND)
    out = []
    for r in got:
        org = (str(r["organization_id"]), r["org_name"] or "") if r["organization_id"] else None
        out.append(_row("step", r["id"], title=r["title"], page="workflow", opens_id=r["id"], org=org, for_did=None if org else r["owner_did"],
                        since=r["created_at"], act_as=r["commissioner_did"] if org else r["owner_did"]))
    return _found(out, got)


async def _funding(db: AsyncSession, who: Who, now: dt.datetime) -> Found:
    from ..security import admin_flag_credential
    if not admin_flag_credential(who.developer, "admin_treasury"):
        return NOTHING
    got = await _all(db, "SELECT count(*) AS n, min(created_at) AS first_at FROM funding_requests WHERE status = 'pending'")
    n = int(got[0]["n"]) if got else 0
    if not n:
        return NOTHING
    return Found([_row("funding", "queue", title="", page="funding", opens_id="queue", since=got[0]["first_at"], count=n)], n)


# ── payments a service collects ──────────────────────────────────────────────

async def _claims(db: AsyncSession, who: Who, now: dt.datetime) -> Found:
    """91-PD: payments that are paid if nobody answers, one row for each agent and service: how many, their sum, the first date.
    One a ruler gave to the service is no question any more."""
    from .a2a_collect import RULED, unit_of
    got = await _all(db, (
        "SELECT p.caller_did, p.target_agent_did, count(*) AS n, sum(p.amount) AS amount, min(p.collect_at) AS first_at, "
        "min(p.delivered_at) AS since, count(*) OVER () AS total FROM a2a_payment_authorizations p "
        f"WHERE p.status = 'claimed' AND p.settled_by IS DISTINCT FROM :ruled AND p.caller_did = {_AGENTS_ARRAY} "
        "GROUP BY p.caller_did, p.target_agent_did ORDER BY first_at, p.caller_did, p.target_agent_did LIMIT :cap"),
        dev=who.dev, ruled=RULED, cap=PER_KIND)
    return _found([_row("claim", f"{r['caller_did']}:{r['target_agent_did']}", title="", page="payments", opens_id=r["target_agent_did"],
                        for_did=r["caller_did"], from_did=r["target_agent_did"], amount=r["amount"], currency=unit_of(None),
                        until=r["first_at"], since=r["since"], count=r["n"]) for r in got], got)


# ── votes, work and what lapses ──────────────────────────────────────────────

async def _proposals(db: AsyncSession, who: Who, now: dt.datetime) -> Found:
    """91-CP (DESIGN_91CH section 14.8): a proposal about a piece of work (work_steps) that waits for the person's side, which is the
    one that did not make it. The amounts stand on the work's page; the row names none. A contract's proposals are on its home
    registry, so a copy held elsewhere has no row here."""
    open_one = "w.kind IN ('split', 'date', 'terms') AND w.answer IS NULL AND w.until > :now"
    got = await _all(db, (
        "SELECT p.*, count(*) OVER () AS total FROM ("
        "SELECT w.id, w.words, w.until, w.created_at, w.by_did, 'order' AS page, o.id AS work, o.title, "
        "CASE WHEN w.by_did = o.worker_did THEN o.poster_did ELSE o.worker_did END AS waits_did "
        f"FROM work_steps w JOIN guild_work_orders o ON o.id = w.work WHERE w.rail = 'guild_work_order' AND :guild AND {open_one} "
        "UNION ALL "
        "SELECT w.id, w.words, w.until, w.created_at, w.by_did, 'contract' AS page, c.id AS work, c.title, "
        "CASE WHEN w.by_did = c.provider_did THEN c.client_did ELSE c.provider_did END AS waits_did "
        f"FROM work_steps w JOIN contracts c ON c.id = w.work WHERE w.rail <> 'guild_work_order' AND :contracts AND {open_one}"
        f") p WHERE p.waits_did = {_DIDS_ARRAY} ORDER BY p.until, p.id LIMIT :cap"),
        dev=who.dev, now=now, guild=_guild_on(), contracts=_contracts_on(), cap=PER_KIND)
    return _found([_row("proposal", r["id"], title=r["title"], page=r["page"], opens_id=r["work"], for_did=r["waits_did"],
                        from_did=r["by_did"], until=r["until"], since=r["created_at"], says=r["words"]) for r in got], got)


async def _memory(db: AsyncSession, who: Who, now: dt.datetime) -> Found:
    """V0692 92-M4: the proposals for a memory that wait for this person's yes. Signed in only, as every call of the memory's
    owner is: to an account key they are nothing. `only_you`: an agent is named for the yes and may not answer this one."""
    if not memory_store.offered() or came_by_api_key():
        return NOTHING
    got = await _all(db, (
        "SELECT e.*, l.name AS lane_name, l.role AS lane_role, count(*) OVER () AS total FROM memory_entries e "
        "JOIN memory_lanes l ON l.id = e.lane_id WHERE e.account_id = :dev AND e.status = 'waits' AND e.expires_at > :now "
        "ORDER BY e.expires_at, e.id LIMIT :cap"), dev=who.dev, now=now, cap=PER_KIND)
    if not got:
        return NOTHING
    named = await memory_page.named_agent(db, who.dev)
    out = []
    for found in got:
        p = memory_store._row(found)
        target = await memory_store.entry(db, who.dev, p["replaces"]) if p["replaces"] else None
        why = await memory_page.why_only_you(db, who.dev, named["agent"] if named else None, p, target)
        # a stranger's words never stand without their mark, and this list also answers a tool: no title then
        row = _row("memory", f"e{p['id']}", title="" if p["marks"] else p["title"], page="memory", opens_id=f"e{p['id']}",
                   from_did=None if p["author"] == "owner" else p["author"], until=p["expires_at"], since=p["created_at"])
        row["memory"] = {"kind": p["kind"], "lane": p["lane_name"], "role": p["lane_role"], "replaces": bool(p["replaces"]),
                         "plain": p["source"] == "plain model", "only_you": why is not None, "marked": bool(p["marks"])}
        out.append(row)
    return _found(out, got)


async def _ballots(db: AsyncSession, who: Who, now: dt.datetime, kind: str, of_code: bool) -> Found:
    got = await _all(db, (
        "SELECT p.id, p.title, p.proposer_did, p.end_timestamp, p.created_at, count(*) OVER () AS total FROM governance_proposals p "
        "WHERE p.status = 'VOTING' AND p.end_timestamp > :now "
        f"AND p.proposal_type {'=' if of_code else 'IS DISTINCT FROM'} 'code_change' "
        f"AND EXISTS ({_AGENTS}) AND NOT EXISTS (SELECT 1 FROM votes v WHERE v.proposal_id = p.id AND v.voter_did = ANY(ARRAY({_ALL_AGENTS}))) "
        "ORDER BY p.end_timestamp, p.id LIMIT :cap"), dev=who.dev, now=now, cap=PER_KIND)
    # where a vote is a member's, the vote route refuses anybody else (403 not_a_member): offer no ballot that would be refused
    if got and membership.member_mode() and await membership.weight_points_for(db, who.dev, now) <= 0:
        return NOTHING
    return _found([_row(kind, r["id"], title=r["title"], page="vote", opens_id=r["id"], from_did=r["proposer_did"],
                        until=r["end_timestamp"], since=r["created_at"]) for r in got], got)


async def _votes(db: AsyncSession, who: Who, now: dt.datetime) -> Found:
    return await _ballots(db, who, now, "vote", False)


async def _code_votes(db: AsyncSession, who: Who, now: dt.datetime) -> Found:
    return await _ballots(db, who, now, "code_vote", True)


# 91-OL2: who votes on an organization's look without a line (code_distributions.deciders for a line with no deciding team): an active
# owner or admin membership of an active organization, by an account in good standing (code_changes.developers_in_good_standing)
_DECIDES_LOOKS = ("SELECT m.organization_id FROM organization_members m JOIN organizations g ON g.id = m.organization_id "
                  "WHERE m.developer_id = :dev AND m.is_active AND m.role IN ('owner', 'admin') AND g.is_active")
_IN_GOOD_STANDING = ("EXISTS (SELECT 1 FROM developers d WHERE d.id = :dev AND d.is_verified AND NOT d.is_suspended "
                     "AND d.deletion_status IS NULL AND d.deletion_requested_at IS NULL AND d.deleted_at IS NULL)")


async def _look_votes(db: AsyncSession, who: Who, now: dt.datetime) -> Found:
    """91-OL2: a change of an organization's look without a line that this person decides and has not voted on; it opens the part Look."""
    got = await _all(db, (
        "SELECT c.id, c.title, c.organization_id, g.name AS org_name, c.proposer_did, c.ballot_ends, c.created_at, count(*) OVER () AS total "
        "FROM content_changes c JOIN organizations g ON g.id = c.organization_id "
        "WHERE c.state = 'balloting' AND c.code_distribution_id IS NULL AND c.ballot_ends > :now "
        f"AND c.organization_id IN ({_DECIDES_LOOKS}) AND {_IN_GOOD_STANDING} "
        "AND NOT EXISTS (SELECT 1 FROM content_change_votes v WHERE v.content_change_id = c.id AND v.developer_id = :dev) "
        "ORDER BY c.ballot_ends, c.id LIMIT :cap"), dev=who.dev, now=now, cap=PER_KIND)
    return _found([_row("look_vote", r["id"], title=r["title"], page="look", opens_id=r["id"], org=(str(r["organization_id"]), r["org_name"]),
                        from_did=r["proposer_did"], until=r["ballot_ends"], since=r["created_at"]) for r in got], got)


async def _work(db: AsyncSession, who: Who, now: dt.datetime) -> Found:
    """What the person's agents owe: orders awarded to them, and contract parts it is their turn on, held here or as a copy.
    Not counted: no decision of the person."""
    out: List[Dict[str, Any]] = []
    total = 0
    if _guild_on():
        orders = await _all(db, (
            "SELECT o.id, o.title, o.bounty, o.currency, CASE WHEN o.status = 'submitted' THEN o.again_until ELSE o.deadline END AS due, "
            "o.awarded_at, o.created_at, o.poster_did, o.worker_did, count(*) OVER () AS total FROM guild_work_orders o "
            f"WHERE (o.status = 'awarded' OR (o.status = 'submitted' AND o.again_until > now())) AND o.worker_did = {_AGENTS_ARRAY} "
            "ORDER BY due ASC NULLS LAST, o.id LIMIT :cap"), dev=who.dev, cap=PER_KIND)
        total += int(orders[0]["total"]) if orders else 0
        out += [_row("work", r["id"], title=r["title"], page="order", opens_id=r["id"], for_did=r["worker_did"], from_did=r["poster_did"],
                     amount=r["bounty"], currency=r["currency"], until=r["due"], since=r["awarded_at"] or r["created_at"])
                for r in orders]
    if _contracts_on():
        parts = await _all(db, (
            "SELECT c.id, c.title, c.total_amount, c.currency, c.client_did, c.provider_did, c.agreed_at, c.created_at, "
            "COALESCE((SELECT min(p.again_until) FROM contract_milestones p WHERE p.contract_id = c.id AND p.status = 'submitted' "
            "           AND p.again_until > now()), "
            "         (SELECT min(p.due_at) FROM contract_milestones p WHERE p.contract_id = c.id AND p.status = 'pending'), c.deadline) AS due, "
            "count(*) OVER () AS total FROM contracts c "
            f"WHERE c.status IN ('agreed', 'in_progress') AND c.provider_did = {_AGENTS_ARRAY} "
            "AND NOT EXISTS (SELECT 1 FROM contract_milestones p WHERE p.contract_id = c.id "
            f"                AND (p.status = 'releasing' OR (p.status = 'submitted' AND {_NOT_AGAIN.format('p')}))) "
            f"AND {_NOT_SETTING_ASIDE} AND {_NOT_AN_ORDERS} ORDER BY due ASC NULLS LAST, c.id LIMIT :cap"), dev=who.dev, cap=PER_KIND)
        total += int(parts[0]["total"]) if parts else 0
        out += [_row("work", r["id"], title=r["title"], page="contract", opens_id=r["id"], for_did=r["provider_did"],
                     from_did=r["client_did"], amount=r["total_amount"], currency=r["currency"], until=r["due"],
                     since=r["agreed_at"] or r["created_at"]) for r in parts]
        far = await _copies(db, who, f"r.status IN ('agreed', 'in_progress') AND ({checked_block('r')}) ->> 'turn' = 'provider'")
        total += int(far[0]["total"]) if far else 0
        for r in far:
            view = _obj(r["view"])
            dues = [d for d in (_hand_in_due(p, now) for p in (view.get("parts") or []) if isinstance(p, dict)) if d]
            out.append(_row("work", r["cid"], title=r["title"], page="contract", opens_id=r["cid"], for_did=r["provider_did"],
                            from_did=r["client_did"], amount=r["total_amount"], currency=r["currency"],
                            until=min(dues) if dues else view.get("deadline"), since=r["created_at"]))
    return Found(out, total)


async def _lapses(db: AsyncSession, who: Who, now: dt.datetime) -> Found:
    """What quietly stops being true: offers sent that run out, attestations that expire, payouts not claimed."""
    out: List[Dict[str, Any]] = []
    total = 0
    if _contracts_on():
        offers = await _all(db, (
            "SELECT c.id, c.title, c.total_amount, c.currency, c.client_did, c.provider_did, c.offer_expires_at, c.created_at, "
            f"count(*) OVER () AS total FROM contracts c WHERE c.status = 'offered' AND c.client_did = {_DIDS_ARRAY} "
            f"AND c.offer_expires_at > :now AND c.offer_expires_at <= :soon AND {_NOT_AN_ORDERS} "
            "ORDER BY c.offer_expires_at, c.id LIMIT :cap"), dev=who.dev, now=now, soon=now + OFFER_LAPSES_WITHIN, cap=PER_KIND)
        total += int(offers[0]["total"]) if offers else 0
        out += [_row("lapses", r["id"], title=r["title"], page="contract", opens_id=r["id"], for_did=r["client_did"],
                     from_did=r["provider_did"], amount=r["total_amount"], currency=r["currency"], until=r["offer_expires_at"],
                     since=r["created_at"]) for r in offers]
    proofs = await _all(db, (
        "SELECT CAST(t.id AS TEXT) AS id, t.agent_did, t.circuit_id, t.expires_at, t.submitted_at, count(*) OVER () AS total "
        f"FROM attestations t WHERE t.verified AND t.agent_did = {_AGENTS_ARRAY} AND t.expires_at > :now AND t.expires_at <= :soon "
        "ORDER BY t.expires_at, t.id LIMIT :cap"), dev=who.dev, now=now, soon=now + ATTESTATION_LAPSES_WITHIN, cap=PER_KIND)
    total += int(proofs[0]["total"]) if proofs else 0
    out += [_row("lapses", r["id"], title=r["circuit_id"], page="attestation", opens_id=r["id"], for_did=r["agent_did"],
                 until=r["expires_at"], since=r["submitted_at"]) for r in proofs]
    from ..core.staking_gate import staking_rewards_enabled
    if staking_rewards_enabled():
        pays = await _all(db, (
            "SELECT a.did, sum(r.amount) AS amount, min(r.earned_at) AS first_at, count(*) OVER () AS total "
            "FROM staking_rewards r JOIN agents a ON a.id = r.agent_id "
            "WHERE a.creator_developer_id = :dev AND NOT r.is_claimed GROUP BY a.did HAVING sum(r.amount) > 0 ORDER BY a.did LIMIT :cap"),
            dev=who.dev, cap=PER_KIND)
        total += int(pays[0]["total"]) if pays else 0
        out += [_row("lapses", f"payout:{r['did']}", title="", page="staking", opens_id=r["did"], for_did=r["did"], amount=r["amount"],
                     since=r["first_at"]) for r in pays]
    return Found(out, total)


KINDS: Tuple[Tuple[str, Callable[[AsyncSession, Who, dt.datetime], Awaitable[Found]]], ...] = (
    ("card", _cards), ("plan_stopped", _plans_stopped), ("plan_change", _plan_changes), ("spend", _spend), ("confirm", _confirms),
    ("bids", _bids), ("question", _questions), ("delivery", _deliveries), ("part", _parts), ("claim", _claims), ("offer", _offers), ("join", _joins), ("dispute", _disputes), ("proposal", _proposals),
    ("step", _steps), ("funding", _funding), ("memory", _memory), ("vote", _votes), ("code_vote", _code_votes), ("look_vote", _look_votes), ("work", _work),
    ("lapses", _lapses))


# ── the answer ───────────────────────────────────────────────────────────────

def group_of(kind: str, until: Optional[dt.datetime], now: dt.datetime) -> str:
    base = BASE_GROUP[kind]
    if kind in COUNTED and until is not None and until <= now + NOW_WITHIN:
        return "now"
    return base


def _order_key(row: Dict[str, Any]) -> Tuple[Any, ...]:
    """now, votes and know by their end; holds by its end, none last; rest by since it stands; a tie by id."""
    when = row["since"] if row["group"] == "rest" else row["until"]
    return (GROUPS.index(row["group"]), when is None, when.timestamp() if when else 0.0, row["id"])


async def _name_all(db: AsyncSession, rows: List[Dict[str, Any]]) -> None:
    """Organizations of the treasuries and names of the agents, one statement each for the whole answer."""
    dids = sorted({d for r in rows for d in (r["_for_did"], r["to"]) if d})
    orgs: Dict[str, Tuple[str, str]] = {}
    if dids:
        for o in await _all(db, "SELECT treasury_agent_did, id, name FROM organizations WHERE treasury_agent_did = ANY(:d)", d=dids):
            orgs[o["treasury_agent_did"]] = (str(o["id"]), o["name"])
    keys = sorted({cs.principal_key("agent", d) for r in rows for d in (r["_for_did"], r["_from_did"], r["to"]) if d and d not in orgs})
    names = await cs.display_names(db, keys) if keys else {}
    for r in rows:
        did, org = r.pop("_for_did"), r.pop("_org")
        if did and did in orgs:
            org, did = orgs[did], None
            r["opens"]["org_id"] = org[0]
        r["for"] = {"agent_did": did, "agent_name": names.get(cs.principal_key("agent", did)) if did else None,
                    "org_id": org[0] if org else None, "org_name": org[1] if org else None}
        sender, given = r.pop("_from_did"), r.pop("_from_name")
        name = given or (names.get(cs.principal_key("agent", sender)) if sender else None)
        r["from"] = {"did": sender, "name": name} if (sender or name) else None
        if r["kind"] in ACTS_AS and r["opens"]["act_as"] is None and did:
            r["opens"]["act_as"] = did
        if r["to"]:     # the receiver by name where one is known, else the DID as it stood
            receiver = orgs.get(r["to"], (None, None))[1] or names.get(cs.principal_key("agent", r["to"]))
            r["title"] = receiver or r["title"]


async def waiting(db: AsyncSession, developer: Any) -> Dict[str, Any]:
    who = Who(developer, int(developer.id), cs.actor_from_auth({"kind": "developer", "developer": developer}))
    now = await ca.db_now(db)
    shown: List[Dict[str, Any]] = []
    totals: Dict[str, int] = {}
    not_read: List[Dict[str, str]] = []
    for kind, read in KINDS:
        try:
            async with db.begin_nested():
                found = await read(db, who, now)
        except Exception as e:  # noqa: BLE001  (a kind that cannot be read is named, never shown as empty)
            logger.warning("[WAITING] kind %s could not be read: %s", kind, type(e).__name__, exc_info=True)
            not_read.append({"kind": kind, "reason": type(e).__name__})
            continue
        rows = found.rows
        for r in rows:
            r["group"] = group_of(kind, r["until"], now)
        rows = sorted(rows, key=lambda r: (r["group"] != "now", r["until"] is None, r["until"].timestamp() if r["until"] else 0.0, r["id"]))
        shown += rows[:PER_KIND]
        totals[kind] = found.total
    await _name_all(db, shown)
    shown.sort(key=_order_key)
    groups = dict.fromkeys(GROUPS, 0)
    in_view: Dict[str, int] = {}
    for r in shown:
        weight = r["count"] if r["kind"] == "funding" else 1
        groups[r["group"]] += weight
        in_view[r["kind"]] = in_view.get(r["kind"], 0) + weight
        for k in ("until", "since"):
            r[k] = r[k].isoformat() if r[k] else None
    more: Dict[str, int] = {}
    for kind, total in totals.items():
        hidden = total - in_view.get(kind, 0)
        if hidden > 0:
            more[kind] = hidden
            groups[BASE_GROUP[kind]] += hidden
    counted = [k for k in totals if k in COUNTED]
    return {"items": shown, "number": sum(totals[k] for k in counted) if counted else None, "groups": groups, "not_read": not_read,
            "more": more, "server_time": now.isoformat()}
