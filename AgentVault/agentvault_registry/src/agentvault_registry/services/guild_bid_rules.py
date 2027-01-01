"""92-FN: what refuses a bid, in one place, so that a list of open tasks can ask it before anybody presses.

The bid route (routers/guild.place_bid) and the list ask the SAME sentences from the same functions. The bid reads its own facts and counts
its gates' decisions; the list reads the facts of one agent once and those of a whole page in one go each, writes nothing and counts nothing.
A check added to the bid has to be named in AT_THE_BID and judged here (or be said to be the bid's alone): a test holds the two together.

Not judged in a list, because a list has no such thing: the price of a bid (also a workflow step's highest price) and a bid made for a firm.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from . import enforcement_propagation as _ep
from . import guild_reputation as _gr
from . import guild_self_dealing as _sd
from . import org_door_permits as _odp
from . import reputation_bond as _rb
from . import workflow_rules as _wr

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Why:
    """One reason a bid is refused: the rule's name, the status the bid answers with, and its sentence."""
    rule: str
    code: int
    words: str


#: Every check the bid asks, by the call that asks it, and the rule under which a list says the same (None: no list judges it, with why).
AT_THE_BID: Dict[str, Optional[str]] = {
    "_br.own_task": "own_task",
    "_rb.gate": "bond",
    "_ep.gate": "enforcement",
    "_firm_bounty_gate": "one_org",
    "_br.price_above": None,            # a list has no price
    "_br.below_minimum": "min_reputation",
    "_wf.gate": "workflow",
    "_sd.gate": "self_dealing",
    "_odp.hand_work_gate": "door_hand",
    "_validate_firm_bid": None,         # a list asks for the agent itself, not for a firm
    "_br.not_open": "not_open",
    "_br.bid_already_there": "have_bid",
}
#: The rules a list can name. "agent_state" stands before the route (signing in), "collateral" behind it (the ledger's own refusal).
RULES = tuple(sorted({r for r in AT_THE_BID.values() if r} | {"agent_state", "collateral"}))
#: What our own facts settle about an order of another registry: that registry decides the rest (92-FN, section 8, point 5).
OF_ANOTHER_REGISTRY = ("agent_state", "bond", "enforcement", "collateral")


def not_open(order: dict) -> Optional[Why]:
    return None if order["status"] == "open" else Why("not_open", 409, f"Order is {order['status']}")


def own_task(order: dict, did: str) -> Optional[Why]:
    return Why("own_task", 400, "Cannot bid on your own task") if did == order["poster_did"] else None


def order_target_org(order: dict) -> Optional[str]:
    """The organization a task is addressed to (the skill `for-org:<id>`), or None."""
    skills = order.get("required_skills")
    if isinstance(skills, str):
        try:
            skills = json.loads(skills)
        except Exception:  # noqa: BLE001
            return None
    if not isinstance(skills, list):
        return None
    for s in skills:
        if isinstance(s, str) and s.startswith("for-org:") and len(s) > 8:
            return s[8:]
    return None


def other_firm(order: dict, bidder_org_id: Any) -> Optional[Why]:
    target = order_target_org(order)
    if not target or (bidder_org_id and str(bidder_org_id) == str(target)):
        return None
    return Why("one_org", 403, "This bounty is addressed to a specific firm — only that organization's agents may bid on it.")


def price_above(order: dict, price: Decimal) -> Optional[Why]:
    return Why("price", 422, "Bid price exceeds the bounty") if price > Decimal(str(order["bounty"])) else None


def below_minimum(order: dict, reputation: Optional[float]) -> Optional[Why]:
    if order["min_reputation"] is None or (reputation or 0) >= float(order["min_reputation"]):
        return None
    return Why("min_reputation", 403, "Below the task's minimum reputation")


def bid_changes_max() -> int:
    """91-BD: how often a bidder may change their bid on one order or place it again, takings back counted among them
    (GUILD_BID_CHANGES_MAX, 5 unless set). Taking a bid back is never refused by the count. 0: a bid is neither changed, taken back nor placed
    again."""
    try:
        return max(0, min(100, int(os.getenv("GUILD_BID_CHANGES_MAX", "5") or "5")))
    except ValueError:
        return 5


def no_more_bid_acts(changes: Any, *, then: str = "") -> Optional[Why]:
    """A change, or a bid placed again. `then` says what still works."""
    most = bid_changes_max()
    if most == 0:
        return Why("have_bid", 403, "This registry does not let a bid be changed or taken back.")
    if max(0, most - int(changes or 0)):
        return None
    return Why("have_bid", 409, f"You have changed or taken back your bid on this order {most} time{'' if most == 1 else 's'}. "
                                f"That is the most one order allows.{then}")


def bid_already_there(before: Any) -> Optional[Why]:
    """`before`: the bidder's row on this order, or None. An agent has one row on an order (91-BD)."""
    if before is None:
        return None
    if before.get("status") != "withdrawn":
        return Why("have_bid", 409, "You already have a live bid on this task")
    if before.get("stake_status") == "returning":
        return Why("have_bid", 409, "The collateral of the bid you took back is still on its way to you. Bid again when it has arrived.")
    return no_more_bid_acts(before.get("changes"))


async def bid_refusals(db: AsyncSession, orders: Iterable[dict], agent_did: str, *, free_units: Optional[Decimal] = None,
                       elsewhere: bool = False) -> Dict[str, List[Why]]:
    """For each of `orders` (rows of guild_work_orders, or of another registry's board) what stands between the agent and a bid of its own
    on it, as the bid would say it; an empty list means nothing does. Writes and counts nothing, and reads in a number of statements that
    does not grow with the number of orders.

    `free_units`: the agent's balance on the ledger, or None where it was not read (then collateral is not judged).
    `elsewhere`: the orders live on another registry, which decides about the bid; only what our own facts settle is judged."""
    orders = list(orders)
    if not orders:
        return {}
    a = (await db.execute(text("SELECT status, reputation_score, organization_id, creator_developer_id FROM agents WHERE did = :d"),
                          {"d": agent_did})).mappings().first()
    state = a["status"] if a else None
    reputation = float(a["reputation_score"]) if a and a["reputation_score"] is not None else None

    # Once for the agent. `decide`, never `gate`: a list adds nothing to what the gates counted.
    every: List[Why] = []
    if state in ("suspended", "revoked"):
        every.append(Why("agent_state", 403, f"Agent account is {state}"))
    bond, why_bond = await _rb.decide(db, agent_did, site="guild_bid")
    if why_bond:
        every.append(Why("bond", 403, why_bond))
    _, why_enforced = await _ep.decide(db, agent_did, site="guild_bid")
    if why_enforced:
        every.append(Why("enforcement", 403, why_enforced))

    ids = [o["id"] for o in orders]
    posters = sorted({o["poster_did"] for o in orders if o.get("poster_did")})
    mine: Dict[str, Any] = {}
    steps: Dict[str, List[str]] = {}
    poster_dev: Dict[str, Any] = {}
    hands_of: set = set()
    if not elsewhere:
        mine = {r["order_id"]: r for r in (await db.execute(text(
            "SELECT order_id, status, changes, stake_status FROM guild_bids WHERE bidder_did = :d AND order_id IN :ids"
        ).bindparams(bindparam("ids", expanding=True)), {"d": agent_did, "ids": ids})).mappings().all()}
        steps = await _step_refusals(db, ids, agent_did, a, reputation, bond.get("bonded"))
        if _sd.mode() == "enforce" and posters:
            poster_dev = {r["did"]: r["creator_developer_id"] for r in (await db.execute(text(
                "SELECT did, creator_developer_id FROM agents WHERE did IN :p").bindparams(bindparam("p", expanding=True)),
                {"p": posters})).mappings().all()}
        hands_of = await _odp.treasuries_a_hand_of(db, agent_did, posters)

    out: Dict[str, List[Why]] = {}
    for o in orders:
        oid = o["id"]
        collateral = _short_of_collateral(o, mine.get(oid), free_units)
        if elsewhere:
            out[oid] = [w for w in every + [collateral] if w]
            continue
        found = [not_open(o), own_task(o, agent_did)] + every + [
            other_firm(o, a["organization_id"] if a else None),
            below_minimum(o, reputation),
            Why("workflow", 403, _wr.refusal_sentence(steps[oid])) if steps.get(oid) else None,
            _same_house(o, agent_did, a["creator_developer_id"] if a else None, poster_dev),
            Why("door_hand", 403, _odp.HAND_WORK_SENTENCE) if o.get("poster_did") in hands_of else None,
            bid_already_there(mine.get(oid)),
            collateral]
        out[oid] = [w for w in found if w]
    return out


def _same_house(order: dict, did: str, developer: Any, poster_dev: Dict[str, Any]) -> Optional[Why]:
    theirs = poster_dev.get(order.get("poster_did"))
    if theirs is None:          # the switch is off, or the poster is not an agent of this registry: the bid lets both pass
        return None
    why = _sd.between(order.get("poster_did"), theirs, did, developer)
    return Why("self_dealing", 403, why) if why else None


def _short_of_collateral(order: dict, before: Any, free_units: Optional[Decimal]) -> Optional[Why]:
    """What the ledger would answer. A collateral the agent already has held (a bid that stands) is not asked for again."""
    need = Decimal(str(order.get("stake_required") or 0))
    if need <= 0 or free_units is None or free_units >= need or (before is not None and before.get("status") != "withdrawn"):
        return None
    return Why("collateral", 402, f"Collateral of {need.normalize():f} {order.get('currency') or 'ECU'} is needed; "
                                  f"{free_units.normalize():f} is free.")


async def _step_refusals(db: AsyncSession, ids: List[str], agent_did: str, a: Any, reputation: Optional[float],
                         bonded: Optional[bool]) -> Dict[str, List[dict]]:
    """For each order that is a workflow's step, the rules of the step the agent fails (services/workflow_rules decides, as in
    services/workflows.gate). The steps of a whole page in one statement, and with them the owner of each sibling step's worker."""
    rows = (await db.execute(text(
        "SELECT s.order_id AS asked, w.ruleset AS wf_rules, s.ruleset AS step_rules, sib.step_key AS sibling, "
        "ag.creator_developer_id AS sibling_owner "
        "FROM agent_workflow_steps s JOIN agent_workflows w ON w.id = s.workflow_id "
        "JOIN agent_workflow_steps sib ON sib.workflow_id = s.workflow_id "
        "LEFT JOIN guild_work_orders o ON o.id = sib.order_id "
        "LEFT JOIN agents ag ON ag.did = o.worker_did "
        "WHERE s.order_id IN :ids"
    ).bindparams(bindparam("ids", expanding=True)), {"ids": ids})).mappings().all()
    if not rows:
        return {}
    rules: Dict[str, dict] = {}
    owners: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        rules[r["asked"]] = _wr.merge(_json(r["wf_rules"]), _json(r["step_rules"]))
        if r["sibling_owner"] is not None:
            owners.setdefault(r["asked"], {})[r["sibling"]] = r["sibling_owner"]
    proven = 0
    if any("min_proven_orders" in v for v in rules.values()):
        proven = (await db.execute(text("SELECT count(*) FROM guild_work_orders WHERE worker_did=:d AND status='settled'"
                                        + _gr.sql_scored_clause()), {"d": agent_did})).scalar() or 0
    if bonded is None and any(v.get("bonded_only") for v in rules.values()):      # the bond gate's switch is off: nothing read it yet
        bonded = await _rb.is_bonded_did(db, agent_did)
    facts = {"bonded": bonded, "reputation": reputation, "proven_orders": int(proven), "proven_for_others": _gr.fold_mode() == "on",
             "price": None, "org_id": str(a["organization_id"]) if a and a["organization_id"] else None,
             "owner": a["creator_developer_id"] if a else None}
    out: Dict[str, List[dict]] = {}
    for oid, ruleset in rules.items():
        no_price = {k: v for k, v in ruleset.items() if k != "max_price"}
        fails = _wr.evaluate(no_price, {**facts, "owners_by_step": owners.get(oid, {})}) if no_price else []
        if fails:
            out[oid] = fails
    return out


def _json(v: Any) -> dict:
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return {}
    return v if isinstance(v, dict) else {}
