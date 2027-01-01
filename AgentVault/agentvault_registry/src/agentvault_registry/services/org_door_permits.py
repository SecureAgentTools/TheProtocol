"""V0677 77-H1 (order gwo_7f5eafb342d48f00ea725f99; DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part H1): the organization's door
honours a narrowed permit.

THE RIGHTS. The organization's agent door (routers/org_commission.py) names five rights of its own: post, award, verify, cancel and
read. An agent of the organization holding its `guild.post_for_org` grant holds all five, as it held the whole door before: the grant
is their sum. Naming a room, a ruling's payout and a held payout stay with the grant's holder; no permit carries them.

THE PERMIT, an `att_` capability token (agent_delegation.py), carries the door in one block of its caveats, `org_door`:
    {"org_id": "<organization id>", "rights": ["read", ...], "orders": ["gwo_...", ...] or "run": "<workflow run id>",
     "day_count": <door acts per 24 h>, "day_amount": "<bounties posted per 24 h>", "max_per_order": "<one order's bounty>"}
  - one organization;
  - named orders or one run, never both, and neither means every order of the organization. A permit naming orders posts none; a
    permit for one run posts only that run's steps, which only the run's own engine names (the run id is opaque here);
  - a count and an amount per day, each optional: the door acts done under the permit in any 24 hours (post, award, verify and
    cancel; a read changes nothing and is never counted), and the bounties posted under it in any 24 hours, cancelled and expired
    orders not counted, as the organization's own day budget counts them; and a limit per order.

ISSUED FROM THE ORGANIZATION'S GRANT, for these rights only (the door's own issue route, routers/org_commission.issue_door_permit;
every other permission of a permit still comes from its issuer's roles, agent_delegation_api._issue_root_token): the issuer is the
organization's own active agent holding a live `guild.post_for_org` grant whose row carries the organization's consent to hand it on
(`may_redelegate`, the column's documented meaning), and the holder is an agent of the issuer's own developer (a hand). Always
narrowed: never wider than the issuer at issue (its amount per day no higher than the issuer's own day budget and the organization's,
its limit per order no higher than the issuer's procurement limit), and re-intersected at every use. A door permit is a root permit
marked no_redelegate: it is not attenuated further, and a child permit never carries a door block (agent_delegation.caveats_subset_ok).

AT EVERY USE (`resolve`): the permit is the caller's, live (not revoked, not expired), for this organization, and its issuer is still
the organization's active agent holding that grant with that consent, its holder still of the issuer's developer. A grant taken away,
the consent withdrawn, the issuer unassigned or suspended: the next call is refused. The issuer is the commissioner of record: its
procurement limit per order and its own day budget (`procurement_limits_day`, services/org_treasury._procurement_cap_or_raise) bind its
hands' posts, which count in the organization's day budget like any other order of its treasury.

Never: decide an approval, ask for one or use one (the approvals' decide path takes a developer credential only, and a post under a
permit tells the compliance pack's hold it may not ask: services/org_treasury._procurement_cap_or_raise, pack_rules.hold_payment);
let a hand work on its own organization's order, by a rule of the door's own whatever the self-dealing rule's mode or whose developer
the treasury is (`hand_work_gate` at the Guild's bid and award: a holder of a live permit for this organization's door neither bids on
its orders nor wins one; `door_worker_refusal` under a permit: a hand gives no award and verifies no delivery of an agent of the permit
issuer's own developer, or of another hand; and never its own bid or delivery); accept and pay (the verifier hand waits for the
checker's verdicts and its own switch, the design's part H5: a permit's `verify` rejects into a dispute, which moves nothing, and a
payout never stages through a hand); outlive the issuer's authority; widen a limit.

ORG_DOOR_PERMITS_ENABLED (off unless set) with AGENT_DELEGATION_MODE=enforce: only then is a permit read at the door (`mode`). Under
shadow a permit presented there is resolved and logged; off, it is not read. Either way the caller then acts as itself, as before. No
unit moves here: every unit still moves through the Guild's own steps.
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Optional

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

CAVEAT = "org_door"
DOOR_RIGHTS = ("post", "award", "verify", "cancel", "read")
COUNTED_RIGHTS = frozenset({"post", "award", "verify", "cancel"})
# 91-BD: a later date is asked under the `post` right and counted as an act of its own (a 'post' row is a posted order's amount)
COUNTED_ACTS = COUNTED_RIGHTS | {"extend"}
GRANT_PERMISSION = "guild.post_for_org"
MAX_ORDERS = 50
MAX_DAY_COUNT = 1000
MAX_AMOUNT = Decimal("10000000")                 # the ceiling every other money rail uses (services/org_treasury.MAX_AMOUNT)
UNCOUNTED_STATUSES = ("cancelled", "expired")     # their bounty went back: services/org_treasury counts the organization's day so
_KEYS = frozenset({"org_id", "rights", "orders", "run", "day_count", "day_amount", "max_per_order"})
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")


class PermitRefusal(Exception):
    """A permit refused at the door, with the status and the sentence the route answers."""

    def __init__(self, status_code: int, sentence: str):
        super().__init__(sentence)
        self.status_code = status_code
        self.sentence = sentence


def _switch_on() -> bool:
    return os.getenv("ORG_DOOR_PERMITS_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")


def mode() -> str:
    """off | shadow | enforce: off unless ORG_DOOR_PERMITS_ENABLED, then AGENT_DELEGATION_MODE's word (agent_authz.agent_delegation_mode,
    off for any word it does not know). Only enforce lets a permit act at the door: a permit both widens its holder (the door's rights)
    and narrows them, and shadow, which never lets a permit narrow, must not let it widen either."""
    if not _switch_on():
        return "off"
    from agentvault_registry.agent_authz import agent_delegation_mode
    return agent_delegation_mode()


def served() -> bool:
    return mode() == "enforce"


@dataclass(frozen=True)
class DoorPermit:
    """A permit resolved for the door: its id, its issuer (the commissioner of record), its holder (the hand) and its door block."""
    id: int
    issuer_did: str
    holder_did: str
    org_id: str
    rights: frozenset
    orders: tuple = ()
    run: Optional[str] = None
    day_count: Optional[int] = None
    day_amount: Optional[Decimal] = None
    max_per_order: Optional[Decimal] = None

    @property
    def has_day_limits(self) -> bool:
        return self.day_count is not None or self.day_amount is not None


def _plain(d: Decimal) -> str:
    """A Decimal as a person writes it (6, 2.5), not as a Numeric(30,10) column returns it."""
    s = format(d, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def _amount(name: str, v: Any) -> Optional[Decimal]:
    if v is None:
        return None
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError, TypeError):
        raise PermitRefusal(422, f"{name} must be a positive amount") from None
    if isinstance(v, bool) or not d.is_finite() or d <= 0 or d > MAX_AMOUNT:
        raise PermitRefusal(422, f"{name} must be a positive amount, at most {MAX_AMOUNT}")
    return d


def normalize(*, org_id: Any, rights: Optional[Iterable[str]], orders: Optional[Iterable[str]] = None, run: Any = None,
              day_count: Any = None, day_amount: Any = None, max_per_order: Any = None) -> dict:
    """The door block in its one form (rights in the door's order, orders sorted and once, amounts as plain strings), or a 422."""
    if not isinstance(org_id, str) or not org_id.strip() or len(org_id) > 64:
        raise PermitRefusal(422, "a permit for the door names one organization")
    names = list(rights) if rights is not None and not isinstance(rights, str) else None
    if names is None:
        raise PermitRefusal(422, "a permit for the door carries at least one right of the door's five")
    bad = [r for r in names if r not in DOOR_RIGHTS]
    if bad:
        raise PermitRefusal(422, f"the door names five rights (post, award, verify, cancel, read): not {bad[0]!r}")
    if not names:
        raise PermitRefusal(422, "a permit for the door carries at least one right of the door's five")
    block: dict = {"org_id": org_id, "rights": [r for r in DOOR_RIGHTS if r in names]}
    if orders is not None and run is not None:
        raise PermitRefusal(422, "a permit for the door names named orders or one run, never both")
    if orders is not None:
        ids = list(orders) if not isinstance(orders, str) else None
        if not ids or len(set(ids)) > MAX_ORDERS:
            raise PermitRefusal(422, f"a permit for the door names 1 to {MAX_ORDERS} orders")
        wrong = next((o for o in ids if not isinstance(o, str) or not _ID.match(o)), None)
        if wrong is not None:
            raise PermitRefusal(422, f"{wrong!r} is not an order id")
        block["orders"] = sorted(set(ids))
    if run is not None:
        if not isinstance(run, str) or not _ID.match(run):
            raise PermitRefusal(422, f"{run!r} is not a run id")
        block["run"] = run
    if day_count is not None:
        if isinstance(day_count, bool) or not isinstance(day_count, int) or not 1 <= day_count <= MAX_DAY_COUNT:
            raise PermitRefusal(422, f"day_count is 1 to {MAX_DAY_COUNT} door acts a day")
        block["day_count"] = day_count
    for name, v in (("day_amount", day_amount), ("max_per_order", max_per_order)):
        d = _amount(name, v)
        if d is not None:
            block[name] = _plain(d)
    return block


def from_block(token_id: Any, issuer_did: str, holder_did: str, block: Any) -> DoorPermit:
    """A stored door block as a DoorPermit. A block that no longer reads, or names a key this registry does not know (a bound it
    could not apply), conveys nothing: refused (403), never read wider than it was written."""
    try:
        if not isinstance(block, dict) or set(block) - _KEYS or not isinstance(block.get("rights"), list):
            raise ValueError
        norm = normalize(org_id=block.get("org_id"), rights=block.get("rights"), orders=block.get("orders"), run=block.get("run"),
                         day_count=block.get("day_count"), day_amount=block.get("day_amount"),
                         max_per_order=block.get("max_per_order"))
    except (PermitRefusal, ValueError, TypeError):
        raise PermitRefusal(403, "this permit's door block no longer reads: it conveys nothing") from None
    return DoorPermit(id=int(token_id), issuer_did=str(issuer_did), holder_did=str(holder_did), org_id=norm["org_id"],
                      rights=frozenset(norm["rights"]), orders=tuple(norm.get("orders") or ()), run=norm.get("run"),
                      day_count=norm.get("day_count"),
                      day_amount=Decimal(norm["day_amount"]) if "day_amount" in norm else None,
                      max_per_order=Decimal(norm["max_per_order"]) if "max_per_order" in norm else None)


def right_refusal(p: DoorPermit, right: str, *, order_id: Optional[str] = None, run_id: Optional[str] = None,
                  order_run: Optional[str] = None) -> Optional[str]:
    """Why `p` does not let its holder do `right` here, or None. `order_id`: the order acted on (None for a post or a list, which the
    read route filters to what the permit names); `run_id`: the run a post is a step of (only the run's engine names one; the HTTP
    door never does); `order_run`: the run the order belongs to (agent_workflow_steps)."""
    if right not in p.rights:
        held = ", ".join(r for r in DOOR_RIGHTS if r in p.rights)
        return f"this permit carries no {right} at this organization's door (it carries {held})"
    if right == "post":
        if p.orders:
            return "a permit naming orders posts no order: posting needs a permit for the organization's orders or for one run"
        if p.run is not None and run_id != p.run:
            return f"this permit is for run {p.run}: it posts only that run's steps, which the run posts itself"
        return None
    if order_id is None:
        return None
    if p.orders and order_id not in p.orders:
        return f"this permit names other orders of this organization, not {order_id}"
    if p.run is not None and order_run != p.run:
        return f"this permit is for run {p.run}: {order_id} is not one of its orders"
    return None


async def order_run(db: AsyncSession, oid: Optional[str]) -> Optional[str]:
    """The workflow run an order is a step of (agent_workflow_steps), or None."""
    if not oid:
        return None
    v = (await db.execute(text("SELECT workflow_id FROM agent_workflow_steps WHERE order_id = :o LIMIT 1"), {"o": oid})).scalar()
    return str(v) if v else None


async def door_grant_refusal(db: AsyncSession, agent_did: str, org_id: str) -> Optional[str]:
    """Why `agent_did` may not hand on this organization's door now, or None: it must be an active agent of the organization, which is
    active, holding a live `guild.post_for_org` grant of it (by its id or its slug, as routers/guild._org_grant_exists reads one) whose
    row carries the organization's consent to hand it on (may_redelegate). Asked at issue and at every use of a permit."""
    a = (await db.execute(text("SELECT status, organization_id FROM agents WHERE did = :d"), {"d": agent_did})).first()
    if a is None:
        return "is not an agent of this registry"
    if str(a[0] or "").strip().lower() != "active":
        return f"is not active ({a[0]})"
    if str(a[1] or "") != str(org_id):
        return "is not the organization's own agent"
    org = (await db.execute(text("SELECT slug, is_active FROM organizations WHERE id = :o"), {"o": str(org_id)})).first()
    if org is None or not org[1]:
        return "belongs to an organization that is not active here"
    rows = (await db.execute(text(
        "SELECT may_redelegate FROM agent_delegation_grants WHERE delegate_agent_did = :d AND principal_type = 'org' "
        "AND (principal_ref = :r1 OR principal_ref = :r2) AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now()) "
        "AND :perm = ANY(permissions)"
    ), {"d": agent_did, "r1": f"org:{org_id}", "r2": f"org:{org[0]}", "perm": GRANT_PERMISSION})).all()
    if not rows:
        return f"holds no live {GRANT_PERMISSION} grant of this organization"
    if not any(bool(r[0]) for r in rows):
        return (f"holds this organization's {GRANT_PERMISSION} grant without its consent to hand it on (may_redelegate): an "
                "owner or admin of the organization grants it again with may_redelegate true")
    return None


async def hand_refusal(db: AsyncSession, issuer_did: str, holder_did: str) -> Optional[str]:
    """Why `holder_did` is not a hand of `issuer_did`, or None: a hand is an agent of the issuer's own developer. That alone keeps no
    hand off the organization's orders: the Guild's self-dealing rule compares a worker with the POSTER's developer (the treasury's,
    which need not be the issuer's) and only logs under shadow. The door's own rules do that (`hand_work_gate`, `door_worker_refusal`)."""
    rows = (await db.execute(text("SELECT did, creator_developer_id FROM agents WHERE did IN (:a, :b)"),
                             {"a": issuer_did, "b": holder_did})).all()
    by = {str(r[0]): r[1] for r in rows}
    if str(holder_did) not in by:
        return "its holder is no agent of this registry"
    issuer_dev = by.get(str(issuer_did))
    if issuer_dev is None or by[str(holder_did)] != issuer_dev:
        return "its holder must be an agent of the issuer's own developer (a hand)"
    return None


# ── a hand never works on its own organization's order, nor pays (the review of 77-H1: three findings, each a rule of the door's own) ──

HAND_WORK_SENTENCE = ("a hand of this organization (it holds a permit for the organization's door) does not work on the organization's "
                      "orders: it acts for the organization, and a Guild order is for someone else's work")
ISSUER_DEVELOPER_SENTENCE = ("under a permit a hand gives none of the organization's work to an agent of the permit's issuer's own "
                             "developer (the hands share that developer): the organization's agent decides on it itself")
NO_ACCEPT_SENTENCE = ("a permit's holder does not accept and pay: a verifier hand waits for the checker's signed verdicts and its own "
                      "switch (DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part H5). The organization's agent accepts it itself; under "
                      "a permit with `verify`, a hand may reject it into a dispute, which moves nothing")


_LIVE_PERMIT_OF_THE_HOLDER = ("t.holder_agent_did = :d AND t.status IN ('issued', 'active') AND t.revoked_at IS NULL "
                              "AND t.expires_at > now()")


async def door_permit_held(db: AsyncSession, worker_did: Optional[str], *, org_id: Optional[str] = None,
                           treasury_did: Optional[str] = None) -> Optional[int]:
    """The id of a live permit (issued or active, not revoked, not expired) for an organization's door that `worker_did` holds, or None:
    the organization named by `org_id`, or the one whose own treasury is `treasury_did` (a Guild order's poster)."""
    if not worker_did or not (org_id or treasury_did):
        return None
    where, params = (("g.id = :o", {"o": str(org_id)}) if org_id else ("g.treasury_agent_did = :p", {"p": treasury_did}))
    v = (await db.execute(text(
        "SELECT t.id FROM agent_capability_tokens t JOIN organizations g ON g.id = t.caveats -> 'org_door' ->> 'org_id' "
        f"WHERE {where} AND {_LIVE_PERMIT_OF_THE_HOLDER} LIMIT 1"
    ), {**params, "d": worker_did})).scalar()
    return int(v) if v is not None else None


async def treasuries_a_hand_of(db: AsyncSession, worker_did: str, treasuries: list) -> set:
    """92-FN: which of these order posters `worker_did` is a hand of, in one statement; what hand_work_gate asks one by one."""
    if not served() or not worker_did or not treasuries:
        return set()
    rows = await db.execute(text(
        "SELECT g.treasury_agent_did FROM agent_capability_tokens t JOIN organizations g ON g.id = t.caveats -> 'org_door' ->> 'org_id' "
        f"WHERE g.treasury_agent_did IN :p AND {_LIVE_PERMIT_OF_THE_HOLDER}"
    ).bindparams(bindparam("p", expanding=True)), {"p": list(treasuries), "d": worker_did})
    return {r[0] for r in rows.all()}


async def hand_work_gate(db: AsyncSession, order: dict, *, worker_did: Optional[str], stage: str) -> None:
    """At the Guild's bid and award (routers/guild: both organization doors award through it): a hand of the organization whose
    treasury posted `order` does not bid on it or win it, whoever awards and whatever the self-dealing rule's mode (it compares the
    worker with the treasury's developer only, and only logs under shadow). 403, before any collateral or escrow. Where permits are
    not served (`served`), nothing is read: as before."""
    if not served() or not worker_did:
        return
    pid = await door_permit_held(db, worker_did, treasury_did=order.get("poster_did"))
    if pid is None:
        return
    logger.warning("[ORG-DOOR-PERMIT] a hand at %s on %s: %s holds door permit %s of the poster's organization", stage, order.get("id"),
                   worker_did, pid)
    from fastapi import HTTPException
    raise HTTPException(status_code=403, detail=HAND_WORK_SENTENCE)


async def door_worker_refusal(db: AsyncSession, p: DoorPermit, worker_did: Optional[str], *, payee_did: Optional[str] = None,
                              payee_org_id: Optional[str] = None) -> Optional[str]:
    """Under permit `p`: why its holder may not award this worker's bid or verify its delivery, or None. The worker, the payee agent or
    the organization the work pays belongs to the permit's issuer's developer (services/related_party.relate's same_developer, with the
    issuer in the poster's place: the hands' developer, which the self-dealing rule does not compare when the treasury is another's), or
    the worker is another hand of this organization. An agent with no row here (another registry's) is not related here."""
    from . import related_party as rp
    issuer = await rp.side(db, p.issuer_did)
    if issuer.known and issuer.developer_id is not None and worker_did:
        owner = ((await db.execute(text("SELECT owner_id FROM organizations WHERE id = :o"), {"o": str(payee_org_id)})).scalar()
                 if payee_org_id else None)
        rel = rp.relate(issuer, await rp.side(db, worker_did), payee=await rp.side(db, payee_did) if payee_did else None,
                        payee_org_id=payee_org_id, payee_org_owner=owner)
        if rel.answer == "same_developer":
            return ISSUER_DEVELOPER_SENTENCE
    if await door_permit_held(db, worker_did, org_id=p.org_id) is not None:
        return HAND_WORK_SENTENCE
    return None


async def resolve(db: AsyncSession, token: str, holder_did: str, org_id: str) -> DoorPermit:
    """The permit `token` as `holder_did` presents it at `org_id`'s door, or PermitRefusal (403). Resolved as every permit is
    (agent_delegation.resolve_capability: this holder's, live, not exhausted), then the door's own rules, read now: a door block for
    this organization, a root permit naming its holder, its issuer still holding the organization's grant with its consent, its holder
    still a hand of the issuer. The issuer's role permissions play no part: the door's rights come from the grant alone."""
    from agentvault_registry import agent_delegation as capmod
    cap, reason = await capmod.resolve_capability(db, token, holder_did)
    return await _door_permit(db, cap, reason, holder_did, org_id)


async def resolve_id(db: AsyncSession, token_id: int, holder_did: str, org_id: str) -> DoorPermit:
    """`resolve` for the permit a run was started under (78-CF), which the run holds by id: read again now, with every rule `resolve`
    reads (live, this holder's, the issuer still holding the organization's grant with its consent, the holder still its hand). A
    permit revoked, expired or no longer the issuer's to give is refused with the same sentence, and the run's step parks on it."""
    from agentvault_registry import agent_delegation as capmod
    cap, reason = await capmod.resolve_capability_id(db, token_id, holder_did)
    return await _door_permit(db, cap, reason, holder_did, org_id)


async def _door_permit(db: AsyncSession, cap: Optional[dict], reason: Optional[str], holder_did: str, org_id: str) -> DoorPermit:
    """The door's own rules over a resolved capability (resolve and resolve_id)."""
    if cap is None:
        raise PermitRefusal(403, f"the permit was not accepted ({reason})")
    caveats = cap.get("caveats") if isinstance(cap.get("caveats"), dict) else {}
    block = caveats.get(CAVEAT)
    if block is None:
        raise PermitRefusal(403, "this permit carries no rights at an organization's door")
    row = (await db.execute(text("SELECT holder_agent_did, depth FROM agent_capability_tokens WHERE id = :i"),
                            {"i": cap["id"]})).first()
    if row is None or not row[0] or str(row[0]) != str(holder_did) or int(row[1] or 0) != 0:
        raise PermitRefusal(403, "a permit for an organization's door names its holder and comes from the organization's agent itself")
    p = from_block(cap["id"], cap["issuer_did"], holder_did, block)
    if p.org_id != str(org_id):
        raise PermitRefusal(403, "this permit is for another organization's door")
    why = await door_grant_refusal(db, p.issuer_did, org_id)
    if why:
        raise PermitRefusal(403, f"the permit conveys nothing now: its issuer {why}")
    why = await hand_refusal(db, p.issuer_did, holder_did)
    if why:
        raise PermitRefusal(403, f"the permit conveys nothing now: {why}")
    return p


async def issue_check(db: AsyncSession, *, issuer_did: str, org_id: str, treasury_did: str, holder_did: str,
                      rights: Iterable[str], orders: Optional[Iterable[str]] = None, run: Optional[str] = None,
                      day_count: Optional[int] = None, day_amount: Any = None, max_per_order: Any = None) -> dict:
    """The door block a permit is issued with, or PermitRefusal: from the issuer's grant of this organization (with its consent to
    hand it on), to a hand of the issuer, naming only this organization's orders, and never wider than the issuer's limits read now
    (an amount the permit leaves unnamed is the issuer's own, read at every use)."""
    block = normalize(org_id=str(org_id), rights=rights, orders=orders, run=run, day_count=day_count, day_amount=day_amount,
                      max_per_order=max_per_order)
    why = await door_grant_refusal(db, issuer_did, org_id)
    if why:
        raise PermitRefusal(403, f"this agent does not hand on this organization's door: it {why}")
    h = (await db.execute(text("SELECT status FROM agents WHERE did = :d"), {"d": holder_did})).first()
    if h is None:
        raise PermitRefusal(422, f"{holder_did} names no agent of this registry: a permit's holder is an agent here")
    if str(h[0] or "").strip().lower() != "active":
        raise PermitRefusal(422, f"{holder_did} is not active ({h[0]})")
    why = await hand_refusal(db, issuer_did, holder_did)
    if why:
        raise PermitRefusal(403, f"this permit cannot go to {holder_did}: {why}")
    if block.get("orders"):
        found = {str(r[0]) for r in (await db.execute(text(
            "SELECT id FROM guild_work_orders WHERE poster_did = :t AND id IN :ids"
        ).bindparams(bindparam("ids", expanding=True)), {"t": treasury_did, "ids": list(block["orders"])})).all()}
        missing = [o for o in block["orders"] if o not in found]
        if missing:
            raise PermitRefusal(422, f"{missing[0]} is not an order of this organization")
    from agentvault_registry.services.org_policy import procurement_cap, procurement_day_limit, procurement_day_limit_for
    row = (await db.execute(text("SELECT settings FROM organizations WHERE id = :o"), {"o": str(org_id)})).first()
    settings = row[0] if row and isinstance(row[0], dict) else None
    if "day_amount" in block:
        amt = Decimal(block["day_amount"])
        org_day = procurement_day_limit(settings)
        if org_day is not None and amt > org_day:
            raise PermitRefusal(403, f"this permit's amount per day, {_plain(amt)}, is above the organization's budget per day, "
                                     f"{_plain(org_day)}")
        own = procurement_day_limit_for(settings, issuer_did)
        if own is not None and amt > own:
            raise PermitRefusal(403, f"this permit's amount per day, {_plain(amt)}, is above the issuing agent's budget per day, "
                                     f"{_plain(own)}")
    if "max_per_order" in block:
        mpo = Decimal(block["max_per_order"])
        cap = procurement_cap(settings, None, agent_did=issuer_did)
        if cap is not None and mpo > cap:
            raise PermitRefusal(403, f"this permit's limit per order, {_plain(mpo)}, is above the issuing agent's limit per order, "
                                     f"{_plain(cap)}")
    return block


async def day_check(db: AsyncSession, p: DoorPermit, *, amount: Optional[Decimal] = None) -> None:
    """The permit's count and amount per day, or PermitRefusal (403) naming them. Under a lock per permit held to the act's own
    commit, which carries the act's use (record_use): two acts at once are counted one after the other. `amount`: a post's bounty."""
    if not p.has_day_limits:
        return
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"org_door_permit:{p.id}"})
    if p.day_count is not None:
        used = int((await db.execute(text(
            # 91-BD: a raise is a door act of its own, written in guild_order_raises
            "SELECT count(*) + (SELECT count(*) FROM guild_order_raises r WHERE r.permit_id = :p AND r.state <> 'closed' "
            "AND r.created_at > clock_timestamp() - interval '24 hours') "
            "FROM org_door_permit_uses WHERE permit_id = :p AND door_right IN :counted "
            "AND created_at > clock_timestamp() - interval '24 hours'"
        ).bindparams(bindparam("counted", expanding=True)), {"p": p.id, "counted": sorted(COUNTED_ACTS)})).scalar() or 0)
        if used >= p.day_count:
            raise PermitRefusal(403, f"this permit allows {p.day_count} door acts a day: {used} were done under it in the last 24 h")
    if amount is not None and p.day_amount is not None:
        committed = Decimal(str((await db.execute(text(
            # 91-BD: and what was raised under this permit, where the order's bounty above does not hold it already
            "SELECT COALESCE(SUM(o.bounty), 0) + (SELECT COALESCE(SUM(r.amount), 0) FROM guild_order_raises r "
            "JOIN guild_work_orders w ON w.id = r.order_id WHERE r.permit_id = :p "
            "AND r.created_at > clock_timestamp() - interval '24 hours' AND w.status NOT IN :uncounted AND (r.state = 'sent' OR "
            "(r.state = 'counted' AND NOT (w.created_at > clock_timestamp() - interval '24 hours' AND EXISTS (SELECT 1 FROM "
            "org_door_permit_uses x WHERE x.permit_id = :p AND x.order_id = w.id AND x.door_right = 'post'))))) "
            "FROM org_door_permit_uses u JOIN guild_work_orders o ON o.id = u.order_id "
            "WHERE u.permit_id = :p AND u.door_right = 'post' AND o.created_at > clock_timestamp() - interval '24 hours' "
            "AND o.status NOT IN :uncounted"
        ).bindparams(bindparam("uncounted", expanding=True)), {"p": p.id, "uncounted": list(UNCOUNTED_STATUSES)})).scalar() or 0))
        if committed + amount > p.day_amount:
            raise PermitRefusal(403, f"this permit allows {_plain(p.day_amount)} a day in orders: {_plain(committed)} is committed "
                                     f"under it in the last 24 h, this order is {_plain(amount)}")


async def record_use(db: AsyncSession, p: DoorPermit, right: str, *, order_id: Optional[str] = None,
                     amount: Optional[Decimal] = None) -> None:
    """One act done under the permit, written in the act's own transaction (no commit here: the act's commit carries it, and a refused
    act leaves none). A read is never recorded. The commissioner of record is the permit's issuer: a post's row puts its order in the
    issuer's own day budget (services/org_treasury.commissioner_day_committed)."""
    if right not in COUNTED_ACTS:
        return
    await db.execute(text(
        "INSERT INTO org_door_permit_uses (permit_id, org_id, commissioner_did, holder_did, door_right, order_id, amount) "
        "VALUES (:p, :o, :c, :h, :r, :oid, :a)"
    ), {"p": p.id, "o": p.org_id, "c": p.issuer_did, "h": p.holder_did, "r": right, "oid": order_id, "a": amount})
