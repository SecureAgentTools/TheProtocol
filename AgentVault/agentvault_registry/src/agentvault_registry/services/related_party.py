"""V0677 77-R1 (order gwo_23911e4fa4771b21685bab5a; DESIGN_2026-11-25_INHOUSE_WORK.md, part R1): one related-party rule, in one place.

For the two sides of a piece of work (who posts or pays, and who works or is paid) it answers one of:

  same_developer      both belong to one developer here: the worker's or the payee agent's developer is the poster's, or the organization
                      the work pays is owned by the poster's developer
  same_organization   one organization on both sides: the two sides' organizations at the award are the same; or the poster is an
                      organization's treasury and the worker belongs to that organization, or the organization paid is that one; or the
                      organization paid is the poster's own organization
  unrelated           this registry knows both owners and they differ
  not_stated          a side is homed elsewhere (or has no row here) and nothing stated its owner: never guessed

The answers are ordered: the first that holds is the answer. Each comes with its basis (a reason code and the facts it rested on: agent
DIDs, organization ids and whether an owner is known here; never a name, an address or a developer's number).

WHAT IT MUST NEVER DO (the design's list): refuse or hide in-house work (this module refuses nothing; the checks that call it keep their own
strictness), guess an owner (what this registry cannot see reads not_stated), publish an address or a name as an owner reference.

Callers: the Guild's award and the contract accepts record it (`record_on_order`, `record_on_contract`); the four checks that ask "is this
party independent?" ask it (services/guild_self_dealing.py, services/code_changes.py `_own_bounty`, services/workflow_rules.py
`independent_of`, and the bond's raters through `SQL_RATER_SAME_DEVELOPER`). Migration 0262 computes the past orders' and contracts' answers
from the books with the SQL twin of `relate`, and a real-Postgres test holds the two equal on every case.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, Optional

RULE = "related_party/1"

# ── who reads an answer (78-CF, after 77-R2's finding 7) ──────────────────────────────────────────────────────────────────────
# A row's answer and its basis say whether two agents share a developer or an organization: same_organization names an affiliation
# this registry states in public only while the organization is listed and the agent shows it (services/org_mark.py). So an order's
# and a contract's two members are stated to their parties and an admin only, as the order read already withholds a deliverable
# (routers/guild._may_see_deliverable; the contract reads, routers/contracts_v2._may_see_relation). Everyone else reads both null and
# `party_relation_withheld` true. The federation read of an order (routers/guild.federated_order_detail) names neither.
RELATION_MEMBERS = ("party_relation", "party_relation_basis")
WITHHELD_FLAG = "party_relation_withheld"


def has_answer(row: Any) -> bool:
    """Whether `row` (an order's or a contract's columns) states a relation or its basis."""
    return isinstance(row, dict) and any(row.get(k) is not None for k in RELATION_MEMBERS)


def withhold(row: Dict[str, Any]) -> Dict[str, Any]:
    """`row` as a reader who is no party reads it: the two members null and the flag set where they held an answer. Unchanged when
    they held none (an order before its award, a contract before its accept), as the order read's deliverable is."""
    if has_answer(row):
        for k in RELATION_MEMBERS:
            row[k] = None
        row[WITHHELD_FLAG] = True
    return row
ANSWERS = ("same_developer", "same_organization", "unrelated", "not_stated")
RELATED = frozenset({"same_developer", "same_organization"})

# The bond's raters (services/reputation_bond.py) count a rater independent unless it belongs to the rated agent's developer here; a rater
# with no row here (another registry's) counts, as it always did (the bond's own strictness). `ra` is the rater's agents row, `me` the rated
# agent's: this is relate()'s same_developer for two agents, as SQL.
SQL_RATER_SAME_DEVELOPER = "(ra.did IS NOT NULL AND ra.creator_developer_id = me.creator_developer_id)"


@dataclass(frozen=True)
class Side:
    """What this registry knows about one party. `known` is False for an agent with no row here (another registry's): its developer and
    organization are then None, and nothing is assumed about them."""
    did: Optional[str] = None
    known: bool = False
    developer_id: Optional[int] = None
    org_id: Optional[str] = None            # the organization at the award (or at the accept), as recorded
    treasury_of: Optional[str] = None       # the organization whose treasury this agent is, if any
    home: Optional[str] = None              # another registry's agent: its home
    owner_ref: Optional[tuple] = None       # (home, developer number there) its home stated (R5's owner reference); never an address


@dataclass(frozen=True)
class Relation:
    answer: str
    because: str
    facts: Dict[str, Any] = field(default_factory=dict)

    @property
    def related(self) -> bool:
        return self.answer in RELATED

    def basis(self) -> Dict[str, Any]:
        return {"rule": RULE, "because": self.because, **self.facts}


def _side_facts(name: str, s: Optional[Side]) -> Dict[str, Any]:
    if s is None or not s.did:
        return {}
    return {f"{name}_did": s.did, f"{name}_owner_known": bool(s.known and s.developer_id is not None),
            **({f"{name}_org": s.org_id} if s.org_id else {}),
            **({f"{name}_home": s.home, f"{name}_owner_stated": s.owner_ref is not None} if not s.known and s.home else {})}


def relate(poster: Side, worker: Side, *, payee: Optional[Side] = None, payee_org_id: Optional[str] = None,
           payee_org_owner: Optional[int] = None, payee_home: Optional[str] = None,
           declared_links: Iterable[tuple] = (), declared_firms: Iterable[tuple] = ()) -> Relation:
    """The one rule. `poster` posts or pays; `worker` works; `payee` is the agent paid instead of the worker (a firm's treasury), and
    `payee_org_id` the organization paid (on `payee_home` for another registry's firm), with `payee_org_owner` its owner's developer number
    (read here, never published). `declared_links` are the poster's developer's accounts on other registries, as (home, developer number),
    and `declared_firms` the poster organization's firms there, as (home, organization id): both confirmed declarations (part R5), empty
    until then."""
    links = {tuple(x) for x in declared_links}
    firms = {tuple(x) for x in declared_firms}
    facts = {**_side_facts("poster", poster), **_side_facts("worker", worker), **_side_facts("payee", payee),
             **({"payee_org": payee_org_id} if payee_org_id else {})}
    pdev = poster.developer_id if poster.known else None
    if pdev is not None:
        if worker.known and worker.developer_id == pdev:
            return Relation("same_developer", "same_developer:worker", facts)
        if payee is not None and payee.known and payee.developer_id == pdev:
            return Relation("same_developer", "same_developer:payee", facts)
        if payee_org_id and payee_org_owner is not None and payee_org_owner == pdev:
            return Relation("same_developer", "same_developer:payee_org_owner", facts)
    for s_ in (worker, payee):
        if s_ is not None and not s_.known and s_.owner_ref is not None and tuple(s_.owner_ref) in links:
            return Relation("same_developer", "same_developer:declared_link", facts)
    if poster.org_id and worker.org_id and poster.org_id == worker.org_id:
        return Relation("same_organization", "same_organization:org_at_award", facts)
    if poster.treasury_of:
        if worker.org_id and worker.org_id == poster.treasury_of:
            return Relation("same_organization", "same_organization:treasury_hires_its_member", facts)
        if payee_org_id and payee_org_id == poster.treasury_of:
            return Relation("same_organization", "same_organization:treasury_pays_its_org", facts)
        if payee_org_id and payee_home and (payee_home, payee_org_id) in firms:
            return Relation("same_organization", "same_organization:treasury_pays_its_declared_firm", facts)
    if payee_org_id and poster.org_id and payee_org_id == poster.org_id:
        return Relation("same_organization", "same_organization:pays_the_posters_org", facts)
    if not poster.known or pdev is None:
        return Relation("not_stated", "not_stated:poster_owner_unknown", facts)
    if (not worker.known or worker.developer_id is None) and worker.owner_ref is None:
        return Relation("not_stated", "not_stated:worker_homed_elsewhere", facts)
    if payee is not None and payee.did and (not payee.known or payee.developer_id is None) and payee.owner_ref is None:
        return Relation("not_stated", "not_stated:payee_homed_elsewhere", facts)
    return Relation("unrelated", "unrelated:owners_differ", facts)


def relate_developers(a: Optional[int], b: Optional[int]) -> Relation:
    """Two owners by developer number (a workflow step's worker against another's): same_developer, unrelated, or not_stated when either
    owner cannot be seen here."""
    if a is None or b is None:
        return Relation("not_stated", "not_stated:owner_unknown")
    return Relation("same_developer" if a == b else "unrelated", "same_developer:owner" if a == b else "unrelated:owners_differ")


# ── the facts, from the books ─────────────────────────────────────────────────────────────────────────────────────────────

async def side(db, did: Optional[str], *, org_id: Optional[str] = None, use_current_org: bool = False) -> Side:
    """A party as this registry knows it. `org_id` is the organization recorded for it (at the award); with `use_current_org` an agent with
    none recorded is read with its organization as the books hold it now (a contract's accept, which has no column of its own)."""
    from sqlalchemy import text
    if not did:
        return Side()
    row = (await db.execute(text("SELECT creator_developer_id, organization_id FROM agents WHERE did = :d"), {"d": did})).first()
    treasury_of = (await db.execute(text("SELECT id FROM organizations WHERE treasury_agent_did = :d"), {"d": did})).scalar()
    if row is None:
        return Side(did=did, known=False, treasury_of=treasury_of)
    org = org_id or (row[1] if use_current_org else None)
    return Side(did=did, known=True, developer_id=row[0], org_id=org, treasury_of=treasury_of)


async def org_owner(db, org_id: Optional[str]) -> Optional[int]:
    from sqlalchemy import text
    if not org_id:
        return None
    return (await db.execute(text("SELECT owner_id FROM organizations WHERE id = :o"), {"o": org_id})).scalar()


async def of_order(db, order: Dict[str, Any]) -> Relation:
    """An awarded Guild order's relation, from its own row: the poster, the worker, the payee agent and organization, and both sides'
    organizations at the award (the poster's treasury role read from the organizations table)."""
    poster = await side(db, order.get("poster_did"), org_id=order.get("poster_org_at_award"))
    worker = await side(db, order.get("worker_did"), org_id=order.get("worker_org_at_award"))
    payee = await side(db, order.get("payee_did")) if order.get("payee_did") and order.get("payee_did") != order.get("worker_did") else None
    # V0677 77-R5: the remote sides' home and the owner reference the awarded bid carried, and the poster's confirmed declarations
    # (services/declared_links; nothing read while DECLARED_LINKS_ENABLED is off)
    from . import declared_links as _dl
    worker, payee, declared = await _dl.relation_inputs(db, order, poster, worker, payee)
    return relate(poster, worker, payee=payee, payee_org_id=order.get("payee_org_id"),
                  payee_org_owner=await org_owner(db, order.get("payee_org_id")), **declared)


async def of_contract(db, contract: Dict[str, Any]) -> Relation:
    """An agreed contract's relation: the client pays, the provider works; organizations as the books hold them at the accept."""
    client = await side(db, contract.get("client_did"), use_current_org=True)
    provider = await side(db, contract.get("provider_did"), use_current_org=True)
    payee = (await side(db, contract.get("payee_did"), use_current_org=True)
             if contract.get("payee_did") and contract.get("payee_did") != contract.get("provider_did") else None)
    return relate(client, provider, payee=payee, payee_org_id=contract.get("payee_org_id"),
                  payee_org_owner=await org_owner(db, contract.get("payee_org_id")))


async def record_on_order(db, order_id: str) -> Optional[Relation]:
    """At the award, inside the award's own transaction: the relation and its basis on the order. Nothing is refused here."""
    from sqlalchemy import text
    row = (await db.execute(text(
        "SELECT poster_did, worker_did, payee_did, payee_org_id, poster_org_at_award, worker_org_at_award, awarded_bid_id, worker_home_registry "
        "FROM guild_work_orders WHERE id = :o"), {"o": order_id})).mappings().first()
    if row is None or not row["worker_did"]:
        return None
    rel = await of_order(db, dict(row))
    await db.execute(text("UPDATE guild_work_orders SET party_relation = :r, party_relation_basis = CAST(:b AS JSONB) WHERE id = :o"),
                     {"r": rel.answer, "b": json.dumps(rel.basis()), "o": order_id})
    return rel


async def record_on_contract(db, contract_id: str) -> Optional[Relation]:
    """At the accept, inside the accept's own transaction: the relation and its basis on the contract. Nothing is refused here."""
    from sqlalchemy import text
    row = (await db.execute(text("SELECT client_did, provider_did, payee_did, payee_org_id FROM contracts WHERE id = :c"),
                            {"c": contract_id})).mappings().first()
    if row is None or not row["provider_did"]:
        return None
    rel = await of_contract(db, dict(row))
    await db.execute(text("UPDATE contracts SET party_relation = :r, party_relation_basis = CAST(:b AS JSONB) WHERE id = :c"),
                     {"r": rel.answer, "b": json.dumps(rel.basis()), "c": contract_id})
    return rel
