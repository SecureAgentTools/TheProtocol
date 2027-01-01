"""V0677 77-W1 (order gwo_a9f66c693be265511ac95a13; DESIGN_2026-11-25_WORK_DESK.md, part W1): the work desk's one read.

ONE LIST OF WORK ITEMS. A Guild order and the contract it opened are ONE row: the order's `contract_id` (the mirror's link, migration 0130,
services/guild_contract_mirror.py), or the contract's own origin (`origin_surface='guild'`, `origin_ref` the order) when the link is missing.
A contract no order opened is a row of its own; a contract held on another registry, whose signed replica this one keeps (contract_replicas,
migration 0136), is a row too. Each row's `key` is unique across the three sources ("order:<id>", "contract:<id>", "replica:<id>").

PAGES. Newest first by (created_at, key) and a cursor that is the same pair compared as one row, so a page boundary inside one instant loses
nothing and repeats nothing (§DIRFEED-2: the statement is pinned compiled in tests/test_work_items_v0677.py, the walk with rows sharing one
instant runs on a real Postgres in tests/test_work_items_v0677_db.py). One row more than the page is read, so the last page carries no cursor.

THE FILTERS IT APPLIED, ECHOED BACK. A query parameter this read does not know is not dropped in silence (FastAPI drops what a route does not
declare): it is echoed in `filters.not_applied` with the reason, and so is a known filter that cannot run here (has_test while agreed tests
are switched off). Every filter that ran is echoed in `filters.applied` with its value.

THE SCOPES.
  mine   (a developer token) the work on which one of the account's parties stands: the agents it created and the agents an active member
         brought into an organization it owns (services/owner_reads, the one rule), every treasury it may act for (an organization it
         owns or administers: the developer door's award, verify and cancel ask the same roles), and work paid to such an organization as
         a firm (the payee).
  board  the open Guild orders, for anyone, as the board is public today.
  all    every item, for this registry's administrators.
`role` (payer or provider) narrows mine to one side.

PARTY BLOCKS WITH NAMES: {did, name, firm, home}. `name` is the agent's card name (agent_cards, local agents and mirrors alike); `firm` is the
organization that pays as the poster (its treasury posted the order) or that is paid (the firm award's payee), named by its row here or, for
a firm homed elsewhere, by its home's own statement on the worker's card (services/org_mark: the home states it only while the organization
is listed and the agent shows it); `home` names the party's registry by its display name: this registry as its card names itself
(registry_card_builder.federation_name), another by its verified card's registry_name, else its peer row's name; `home.network` is there only
when the party belongs to another network, and names it by its trust domain (V0687 87-TG). A party, firm or registry
nobody names reads null. An address is never a name (the design's never-do 1): a candidate that carries a scheme, a path or the host itself
is no name, and no row carries a registry address at all.

THE HOLD STATE, joined from the organizations' compliance events (org_compliance_events, services/pack_rules), where it lives today: the
approval_thresholds decisions that name this work, by their act's `ref` or by a rail that names it (the v1 accept,
`POST /api/v1/contracts/{id}/accept`, the one rail today that holds an act on work that already exists). Its state is the latest decision:
held (with the approval it waits for and that approval's own state), released, would_hold (shadow); none when no decision names the work;
not_read on the board (no organization's records are read for anyone) and on a replica (its decisions are its home's). A hold that stops an
act BEFORE its work exists (a Guild post, a contract offer, an organization's door) names no work, and so is on no row.

THE TEST (design 1, services/acceptance) and THE RELATION (design 3, services/related_party): an order's test is the copy the agreed test
keeps for lists (acceptance_kind, acceptance_state); a contract's is its latest test event, read the way that copy is written. Neither is read
while GUILD_ACCEPTANCE_MODE is off. The relation is the answer recorded at the award or the accept, with its reason code (never its basis).

WHAT IT MUST NEVER DO (the design's list, where a read can break it): show a registry address where a party's name belongs (above); draw "0"
or an empty list for a read that failed (any failure fails the whole answer: routers/work_items.py answers 503 with a sentence). It writes
nothing and moves no unit: every statement here is a SELECT.

THE SWITCH, WORK_ITEMS_ENABLED: off unless set (1, true, yes, on). Off: both routes answer 403 with the switch's sentence before anything is
read, and are left out of the OpenAPI schema; the public registry-config states it as `work_items_enabled`, read from `enabled()` below.
"""
from __future__ import annotations

import base64
import binascii
import datetime as dt
import json
import os
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlparse

from sqlalchemy import text

from .contract_views import DELETED_DRAFT, HELD, PAID, checked_block      # V0689 89-CS: one definition of each (`c` is the contract)
from agentvault_registry.services import guild_match  # 92-FN: what a list of tasks can be asked

SWITCH = "WORK_ITEMS_ENABLED"
SWITCHED_OFF = "the work-items read is switched off on this registry (WORK_ITEMS_ENABLED)"

SCOPES = ("mine", "board", "all")
ROLES = ("payer", "provider")
KINDS = ("order", "contract")
REGISTRIES = ("here", "elsewhere")
FILTERS = ("scope", "role", "kind", "state", "agent", "org", "registry", "has_test", "in_dispute",
           "q", "skill", "min_amount", "max_amount", "no_bond", "sort",   # 92-FN: services/guild_match
           "fits")                                                            # judged by the route: services/guild_fit
ONLY_THE_BOARD = "it narrows the open tasks (scope=board)"
PAGING = ("limit", "cursor")
DEFAULT_LIMIT, MAX_LIMIT = 50, 100
CURSOR_VERSION = 1

# The phase each status word stands for, one table per rail. Every word the rails write is here (tests/test_work_items_v0677.py reads the
# rails' own SQL); a word no table names reads "unknown", never a guess.
ORDER_PHASES = {
    "open": "open", "awarded": "agreed", "submitted": "delivered", "settling": "settling", "verified": "settled", "settled": "settled",
    "disputed": "disputed", "resolving": "disputed", "resolved": "disputed", "cancelled": "ended", "refunded": "ended", "expired": "ended",
}
CONTRACT_PHASES = {
    "draft": "draft", "offered": "offered", "agreed": "agreed", "in_progress": "delivered", "completed": "settled", "settled": "settled",
    "disputed": "disputed", "cancelled": "ended", "expired": "ended", "failed": "ended",
}
PHASES = ("draft", "offered", "open", "agreed", "delivered", "settling", "settled", "disputed", "ended", "unknown")

HOLD_RULE = "approval_thresholds"
HOLD_OUTCOMES = ("held", "released", "would_hold")
HOLD_ACT_KEYS = ("kind", "amount", "currency", "threshold")       # what of a decision's detail a row shows: no counterparty, no reference
NOT_A_FILTER = "not a filter of this read"
BOARD_HOLD = {"state": "not_read", "why": "the board reads no organization's compliance records"}
# what a party that may not act for the holding organization sees of its hold (the work is held, by whom, since when): the pack, the
# threshold, the amount and the approval are the organization's own records, which its compliance page shows to its members
HOLD_WITHHELD = "the organization's own records (its pack, its threshold, its approval) are shown to its owner and its admins"
HOLD_SHOWN_TO_ALL = ("state", "rule", "org", "at")
REPLICA_HOLD = {"state": "not_read", "why": "a replica's decisions are its home registry's"}


class WorkItemsRefusal(Exception):
    def __init__(self, status_code: int, code: str, sentence: str) -> None:
        super().__init__(sentence)
        self.status_code, self.code, self.sentence = status_code, code, sentence


def enabled() -> bool:
    """WORK_ITEMS_ENABLED; off unless set."""
    return str(os.getenv(SWITCH, "")).strip().lower() in ("1", "true", "yes", "on")


def served() -> Dict[str, bool]:
    """Which rails this registry serves, read from the functions their own routes refuse on: an order is read only where the Guild is,
    a contract only where the contracts rail is, a test only where agreed tests are."""
    from agentvault_registry.routers.contracts_v2 import contracts_v2_enabled
    from agentvault_registry.routers.guild import guild_enabled
    from agentvault_registry.services.acceptance import mode as acceptance_mode
    return {"orders": guild_enabled(), "contracts": contracts_v2_enabled(), "tests": acceptance_mode() != "off"}


# ── the phase ───────────────────────────────────────────────────────────────────────────────────────────────────────────────

def phase_of(kind: Optional[str], status: Optional[str]) -> str:
    table = ORDER_PHASES if kind == "order" else CONTRACT_PHASES if kind == "contract" else {}
    return table.get(str(status or ""), "unknown")


def _case(table: Mapping[str, str]) -> str:
    return "CASE w.status " + " ".join(f"WHEN '{w}' THEN '{p}'" for w, p in sorted(table.items())) + " ELSE 'unknown' END"


def phase_sql() -> str:
    """The same two tables as SQL, so the state filter and the rows' phase cannot disagree."""
    return f"(CASE w.kind WHEN 'order' THEN ({_case(ORDER_PHASES)}) ELSE ({_case(CONTRACT_PHASES)}) END)"


# ── the cursor ──────────────────────────────────────────────────────────────────────────────────────────────────────────────

def encode_cursor(created_at: dt.datetime, key: str) -> str:
    raw = json.dumps({"v": CURSOR_VERSION, "t": created_at.isoformat(), "k": key}, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(raw: str) -> Tuple[dt.datetime, str]:
    """The (created_at, key) a cursor of this read names; anything else is refused, never read as the first page."""
    bad = WorkItemsRefusal(422, "cursor", "cursor: not one this read gave (ask again without it for the first page)")
    try:
        s = str(raw or "").strip()
        if not s or len(s) > 600:
            raise bad
        doc = json.loads(base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)).decode())
        if not isinstance(doc, dict) or doc.get("v") != CURSOR_VERSION or not isinstance(doc.get("k"), str) or not doc["k"]:
            raise bad
        at = dt.datetime.fromisoformat(str(doc.get("t")))
    except WorkItemsRefusal:
        raise
    except (ValueError, TypeError, UnicodeDecodeError, binascii.Error):
        raise bad
    if at.tzinfo is None or doc["k"].split(":", 1)[0] not in ("order", "contract", "replica"):
        raise bad
    return at, doc["k"]


# ── the filters it applied ──────────────────────────────────────────────────────────────────────────────────────────────────

def _words(values: Any) -> List[str]:
    if values is None:
        return []
    seq = values if isinstance(values, (list, tuple)) else [values]
    out: List[str] = []
    for v in seq:
        out += [p.strip() for p in str(v).split(",") if p.strip()]
    return list(dict.fromkeys(out))


def parse_filters(params: Mapping[str, Any], *, query_keys: Iterable[str], developer: bool, admin: bool,
                  tests_served: bool) -> Tuple[Dict[str, Any], List[Dict[str, str]]]:
    """(the filters that run, with their values; the query parameters that do not, each with why). Raises WorkItemsRefusal for a value
    no filter takes, or a scope the caller may not read."""
    scope = str(params.get("scope") or "mine").strip().lower()
    if scope not in SCOPES:
        raise WorkItemsRefusal(422, "scope", f"scope: one of {', '.join(SCOPES)}")
    if scope == "mine" and not developer:
        raise WorkItemsRefusal(401, "needs_developer", "scope=mine reads your own work and needs a developer token; scope=board reads the "
                                                       "open orders without one")
    if scope == "all" and not admin:
        raise WorkItemsRefusal(403, "admins_only", "scope=all is for this registry's administrators")
    applied: Dict[str, Any] = {"scope": scope}
    not_applied: List[Dict[str, str]] = []
    role = params.get("role")
    if role is not None:
        role = str(role).strip().lower()
        if role not in ROLES:
            raise WorkItemsRefusal(422, "role", f"role: one of {', '.join(ROLES)}")
        if scope != "mine":
            raise WorkItemsRefusal(422, "role", "role names your own side of the work: it filters scope=mine")
        applied["role"] = role
    kind = params.get("kind")
    if kind is not None:
        kind = str(kind).strip().lower()
        if kind not in KINDS:
            raise WorkItemsRefusal(422, "kind", f"kind: one of {', '.join(KINDS)}")
        applied["kind"] = kind
    phases = _words(params.get("state"))
    if phases:
        unknown = [p for p in phases if p not in PHASES]
        if unknown:
            raise WorkItemsRefusal(422, "state", f"state: one or more of {', '.join(PHASES)} (not {', '.join(unknown)})")
        applied["state"] = phases
    for name in ("agent", "org"):
        v = params.get(name)
        if v is not None and str(v).strip():
            applied[name] = str(v).strip()[:255]
    registry = params.get("registry")
    if registry is not None:
        registry = str(registry).strip().lower()
        if registry not in REGISTRIES:
            raise WorkItemsRefusal(422, "registry", f"registry: {' or '.join(REGISTRIES)} (where the other party is homed)")
        applied["registry"] = registry
    if params.get("has_test") is not None:
        if tests_served:
            applied["has_test"] = bool(params["has_test"])
        else:
            from agentvault_registry.routers.acceptance import SWITCHED_OFF as ACCEPTANCE_OFF
            not_applied.append({"name": "has_test", "why": ACCEPTANCE_OFF})
    if params.get("in_dispute") is not None:
        applied["in_dispute"] = bool(params["in_dispute"])
    try:
        asked = guild_match.ask({k: params.get(k) for k in guild_match.NAMES if k != "has_test"})
    except guild_match.Refused as e:
        raise WorkItemsRefusal(422, str(e).split(":", 1)[0], str(e))
    for name, value in asked.items():
        if scope == "board" or name == "sort":
            applied[name] = value
        else:
            not_applied.append({"name": name, "why": ONLY_THE_BOARD})
    if params.get("fits"):
        if scope == "board":
            applied["fits"] = params["fits"]
        else:
            not_applied.append({"name": "fits", "why": ONLY_THE_BOARD})
    known = set(FILTERS) | set(PAGING)
    not_applied += [{"name": k, "why": NOT_A_FILTER} for k in sorted(set(query_keys)) if k not in known]
    return applied, sorted(not_applied, key=lambda n: n["name"])


# ── the statement ───────────────────────────────────────────────────────────────────────────────────────────────────────────

ORDERS_BRANCH = (
    "SELECT 'order:' || o.id AS item_key, CAST('order' AS VARCHAR) AS kind, o.id AS order_id, o.contract_id AS contract_id, "
    "FALSE AS replica, CAST('guild' AS VARCHAR) AS origin, o.title AS title, o.bounty AS amount, o.currency AS currency, "
    "o.status AS status, o.deadline AS deadline, o.created_at AS created_at, "
    "o.poster_did AS payer_did, po.id AS payer_org_id, po.name AS payer_org_name, "
    "o.worker_did AS provider_did, o.payee_did AS payee_did, o.payee_org_id AS payee_org_id, pyo.name AS payee_org_name, "
    "CAST(NULL AS VARCHAR) AS payer_far, o.worker_home_registry AS provider_far, "
    "o.acceptance_kind AS test_kind, o.acceptance_state AS test_state, "
    "o.party_relation AS relation, o.party_relation_basis ->> 'because' AS relation_because, "
    "o.dispute_id AS dispute_id, CAST(NULL AS VARCHAR) AS legacy_ref, "
    # V0679 79-GP (B5): an order's open bids, counted as the Guild board counts them (routers/guild.py list_orders)
    "(SELECT count(*) FROM guild_bids b WHERE b.order_id = o.id AND b.status = 'open') AS bid_count, "
    # V0687 87-TG: the worker's network when it is another one than this registry's
    "o.cross_root ->> 'home_root' AS provider_network, "
    # V0689 89-CS: a contract row says what is paid and what is still held; an order's money is in the order's own read
    "CAST(NULL AS NUMERIC) AS paid, CAST(NULL AS NUMERIC) AS held "
    "FROM guild_work_orders o "
    "LEFT JOIN LATERAL (SELECT g.id, g.name FROM organizations g WHERE g.treasury_agent_did = o.poster_did ORDER BY g.id LIMIT 1) po ON TRUE "
    "LEFT JOIN organizations pyo ON pyo.id = o.payee_org_id"
)

# a contract's agreed test, read the way the order's copy is written (services/acceptance._copy_state): the latest test event's state, the
# kind of that milestone's agreement. 90-HA: a witness's verdict counts by what it decided with the others (`decided`): one that decided
# nothing is passed over; an event of an earlier release carries no such member and reads by its own outcome
CONTRACT_TEST = (
    "LEFT JOIN LATERAL (SELECT (SELECT a.payload -> 'agreement' ->> 'kind' FROM contract_events a WHERE a.contract_id = c.id "
    "AND a.event_type = 'test_agreed' AND a.payload ->> 'milestone' = e.payload ->> 'milestone' ORDER BY a.seq LIMIT 1) AS kind, "
    "CASE e.event_type WHEN 'test_agreed' THEN 'agreed' WHEN 'test_not_measured' THEN 'not_measured' "
    "ELSE (CASE COALESCE(e.payload ->> 'decided', e.payload -> 'verdict' ->> 'outcome') WHEN 'passed' THEN 'passed' WHEN 'failed' THEN 'failed' "
    "ELSE 'not_measured' END) END AS state "
    "FROM contract_events e WHERE e.contract_id = c.id AND e.event_type IN ('test_agreed', 'test_verdict', 'test_not_measured') "
    "AND NOT (COALESCE(e.payload -> 'verdict' -> 'checker' ->> 'kind', '') = 'witness' "
    "AND COALESCE(jsonb_typeof(e.payload -> 'decided'), '') = 'null') "
    "ORDER BY e.seq DESC LIMIT 1) t ON TRUE"
)

CONTRACTS_BRANCH = (
    "SELECT 'contract:' || c.id, CAST('contract' AS VARCHAR), CAST(NULL AS VARCHAR), c.id, FALSE, c.origin_surface, c.title, "
    "c.total_amount, c.currency, c.status, c.deadline, c.created_at, "
    "c.client_did, po.id, po.name, c.provider_did, c.payee_did, c.payee_org_id, pyo.name, "
    "CAST(NULL AS VARCHAR), c.counterparty_home_registry, t.kind, t.state, "
    "c.party_relation, c.party_relation_basis ->> 'because', c.dispute_id, CAST(c.legacy_ruc_id AS VARCHAR), CAST(NULL AS BIGINT), "
    "CAST(NULL AS VARCHAR), " + PAID + ", " + HELD + " "
    "FROM contracts c "
    "LEFT JOIN LATERAL (SELECT g.id, g.name FROM organizations g WHERE g.treasury_agent_did = c.client_did ORDER BY g.id LIMIT 1) po ON TRUE "
    "LEFT JOIN organizations pyo ON pyo.id = c.payee_org_id "
    + CONTRACT_TEST + " "
    # the contract an order opened rides on the order's row: linked by the order, or naming the order as its origin
    "WHERE NOT EXISTS (SELECT 1 FROM guild_work_orders x WHERE x.contract_id = c.id) "
    "AND NOT (c.origin_surface = 'guild' AND EXISTS (SELECT 1 FROM guild_work_orders x2 WHERE x2.id = c.origin_ref)) "
    "AND NOT " + DELETED_DRAFT
)

REPLICAS_BRANCH = (
    "SELECT 'replica:' || r.cid, CAST('contract' AS VARCHAR), CAST(NULL AS VARCHAR), r.cid, TRUE, CAST(NULL AS VARCHAR), r.title, "
    f"r.total_amount, r.currency, r.status, CAST({checked_block('r')} ->> 'deadline' AS TIMESTAMPTZ), r.created_at, "
    "r.client_did, CAST(NULL AS VARCHAR), CAST(NULL AS VARCHAR), r.provider_did, CAST(NULL AS VARCHAR), CAST(NULL AS VARCHAR), "
    "CAST(NULL AS VARCHAR), r.home_registry, r.home_registry, CAST(NULL AS VARCHAR), CAST(NULL AS VARCHAR), "
    "CAST(NULL AS VARCHAR), CAST(NULL AS TEXT), CAST(NULL AS VARCHAR), CAST(NULL AS VARCHAR), CAST(NULL AS BIGINT), CAST(NULL AS VARCHAR), "
    f"CAST({checked_block('r')} ->> 'paid' AS NUMERIC), CAST({checked_block('r')} ->> 'held' AS NUMERIC) "
    "FROM contract_replicas r"
)


def _my_dids() -> str:
    from agentvault_registry.services.owner_reads import MY_PARTY_DIDS
    return MY_PARTY_DIDS


# every treasury the account may act for: an active organization it owns, or in which it is an active owner or admin member (the roles the
# developer door's award, verify and cancel require)
_MY_ORGS_WHERE = (
    "FROM organizations g WHERE g.is_active AND g.treasury_agent_did IS NOT NULL AND (g.owner_id = :dev "
    "OR EXISTS (SELECT 1 FROM organization_members m WHERE m.organization_id = g.id AND m.developer_id = :dev AND m.is_active "
    "AND m.role IN ('owner', 'admin')))"
)
MY_TREASURIES = "SELECT g.treasury_agent_did " + _MY_ORGS_WHERE
MY_TREASURY_ROWS = "SELECT g.treasury_agent_did, g.id, g.name " + _MY_ORGS_WHERE


def _mine_payer() -> str:
    return f"w.payer_did = ANY(ARRAY({_my_dids()} UNION {MY_TREASURIES}))"


def _mine_provider() -> str:
    return (f"(w.provider_did = ANY(ARRAY({_my_dids()})) OR w.payee_did = ANY(ARRAY({_my_dids()} UNION {MY_TREASURIES})))")


def statement(*, scope: str, applied: Mapping[str, Any], served: Mapping[str, bool], cursor: Optional[Tuple[Any, ...]],
              limit: int, developer_id: Optional[int]) -> Tuple[Optional[str], Dict[str, Any]]:
    """The one SELECT of a page: (SQL, bound values), or (None, {}) when this registry serves neither rail. Every filter is a bound value,
    never text in the statement."""
    branches = ([ORDERS_BRANCH] if served.get("orders") else []) + ([CONTRACTS_BRANCH, REPLICAS_BRANCH] if served.get("contracts") else [])
    if not branches:
        return None, {}
    params: Dict[str, Any] = {"lim": int(limit) + 1}
    if developer_id is not None:
        params["dev"] = int(developer_id)
        flags = f"({_mine_payer()}) AS mine_payer, ({_mine_provider()}) AS mine_provider"
    else:
        flags = "FALSE AS mine_payer, FALSE AS mine_provider"
    where: List[str] = []
    if scope == "mine":
        where.append(f"(({_mine_payer()}) OR {_mine_provider()})")
    elif scope == "board":
        where.append("w.kind = 'order' AND w.status = 'open'")
        if not applied.get("_ref"):
            # V0682 82-BF: the board's list leaves out the test suites' orders by the Guild board's own rule (one predicate, one marker,
            # both in routers/guild.py); an order still opens by its reference, as it does on the Guild
            from agentvault_registry.routers.guild import FIXTURE_TAG_PREFIX, no_fixture_tag_sql
            params["fx"] = FIXTURE_TAG_PREFIX
            narrow, bound = guild_match.clauses(applied, "f")          # 92-FN: words, skill, amount, test, bond
            params.update(bound)
            where.append("EXISTS (SELECT 1 FROM guild_work_orders f WHERE f.id = w.order_id AND "
                         + " AND ".join([no_fixture_tag_sql("f"), *narrow]) + ")")
    if applied.get("role") == "payer":
        where.append(f"({_mine_payer()})")
    elif applied.get("role") == "provider":
        where.append(_mine_provider())
    if "kind" in applied:
        params["kind"] = applied["kind"]
        where.append("w.kind = :kind")
    if "state" in applied:
        params["phases"] = list(applied["state"])
        where.append(f"{phase_sql()} = ANY(CAST(:phases AS VARCHAR[]))")
    if "agent" in applied:
        params["agent"] = applied["agent"]
        where.append("(w.payer_did = :agent OR w.provider_did = :agent OR w.payee_did = :agent)")
    if "org" in applied:
        params["org"] = applied["org"]
        where.append("(w.payer_org_id = :org OR w.payee_org_id = :org)")
    if applied.get("registry") == "here":
        where.append("(w.payer_far IS NULL AND w.provider_far IS NULL)")
    elif applied.get("registry") == "elsewhere":
        where.append("(w.payer_far IS NOT NULL OR w.provider_far IS NOT NULL)")
    if "has_test" in applied:
        where.append("w.test_kind IS NOT NULL" if applied["has_test"] else "w.test_kind IS NULL")
    if "in_dispute" in applied:
        where.append(f"{phase_sql()} {'=' if applied['in_dispute'] else '<>'} 'disputed'")
    if applied.get("_ref"):
        params["ref"] = applied["_ref"]
        where.append("(w.order_id = :ref OR w.contract_id = :ref)")
    cols = {"created": "w.created_at", "amount": "w.amount", "due": "w.deadline", "key": "w.item_key"}
    if cursor is not None:
        behind, bound = guild_match.below(applied.get("sort"), cursor, **cols)
        params.update(bound)
        where.append(behind)
    sql = (f"SELECT w.*, {flags} FROM (" + " UNION ALL ".join(branches) + ") w"
           + (" WHERE " + " AND ".join(where) if where else "")
           + " ORDER BY " + guild_match.order_by(applied.get("sort"), **cols) + " LIMIT :lim")
    return sql, params


# ── the names ───────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _is_a_name(value: Any, origin: Optional[str] = None) -> bool:
    """A name a person reads, not an address: no scheme, no path, not the host itself."""
    s = str(value or "").strip()
    if not s or "://" in s or "/" in s:
        return False
    host = (urlparse(origin).hostname or "") if origin else ""
    return not host or s.lower() != host.lower()


def registry_name(row_name: Any, card: Any, verified: bool, origin: str) -> Optional[str]:
    """A registry as a person reads it: its verified card's registry_name (or display_name), else its peer row's name; None when neither
    is a name (chat_federation.registry_display_names' order, without its last resort, the host name, which is an address)."""
    ident = card.get("identity") if verified and isinstance(card, dict) and isinstance(card.get("identity"), dict) else {}
    for cand in (ident.get("registry_name"), ident.get("display_name"), row_name):
        if _is_a_name(cand, origin):
            return str(cand).strip()
    return None


def self_name() -> Optional[str]:
    """This registry as its own card names it (identity.registry_name), or None when that is no name."""
    from agentvault_registry.services.registry_card_builder import federation_name
    name = federation_name()
    return str(name).strip() if _is_a_name(name) else None


def _origin(url: Optional[str]) -> Optional[str]:
    if not url:
        return None
    from agentvault_registry.services import chat_federation as fed
    pub = fed.public_form(str(url))
    return fed.origin(pub) if pub else None


async def _registry_names(db, urls: Iterable[Optional[str]]) -> Dict[str, Optional[str]]:
    from agentvault_registry.services import chat_federation as fed
    want = {o for o in (_origin(u) for u in urls) if o}
    out: Dict[str, Optional[str]] = {o: None for o in want}
    if not want:
        return out
    rows = (await db.execute(text(
        "SELECT name, base_url, cached_registry_card, card_signature_verified FROM peer_registries WHERE base_url IS NOT NULL "
        "ORDER BY (UPPER(COALESCE(status, '')) = 'ACTIVE') DESC, name"))).all()
    for name, base, card, verified in rows:
        pub = fed.public_form(str(base or ""))
        o = fed.origin(pub) if pub else None
        if o in out and out[o] is None:
            out[o] = registry_name(name, card, bool(verified), o)
    return out


async def _local_dids(db, dids: Sequence[str]) -> set:
    if not dids:
        return set()
    rows = (await db.execute(text("SELECT did FROM agents WHERE did = ANY(:d)"), {"d": list(dids)})).all()
    return {r[0] for r in rows}


async def _far_firms(db, dids: Iterable[str]) -> Dict[str, Tuple[str, Optional[str]]]:
    """provider DID -> (organization id, name) as its home states them on the worker's newest active card (services/org_mark); a row
    takes the name only when the id is its own payee organization's."""
    wanted = sorted({d for d in dids if d})
    if not wanted:
        return {}
    from agentvault_registry.services.org_mark import extension_from_card
    rows = (await db.execute(text("SELECT agent_did, card_data FROM agent_cards WHERE agent_did = ANY(:d) AND is_active "
                                  "ORDER BY updated_at DESC NULLS LAST"), {"d": wanted})).all()
    out: Dict[str, Tuple[str, Optional[str]]] = {}
    for did, card in rows:
        if did in out:
            continue
        ext = extension_from_card(card) or {}
        out[did] = (str(ext.get("id") or ""), str(ext["name"]).strip() if _is_a_name(ext.get("name")) else None)
    return out


async def _treasuries(db, developer_id: Optional[int]) -> Dict[str, Dict[str, Any]]:
    """treasury DID -> its organization, for every treasury the account may act for (MY_TREASURIES' rule, with the names)."""
    if developer_id is None:
        return {}
    rows = (await db.execute(text(MY_TREASURY_ROWS), {"dev": int(developer_id)})).all()
    return {r[0]: {"id": str(r[1]), "name": r[2]} for r in rows}


# ── the hold state ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def _accept_rails(row: Mapping[str, Any]) -> List[str]:
    out = [f"POST /api/v1/contracts/{row['contract_id']}/accept"]
    if row.get("legacy_ref"):
        out.append(f"POST /api/v1/contracts/{row['legacy_ref']}/accept")
    return out


def _approval_state(status: Optional[str], expires_at: Optional[dt.datetime], consumed_at: Optional[dt.datetime], now: dt.datetime) -> str:
    if status is None:
        return "unknown"
    if consumed_at is not None:
        return "used"
    from agentvault_registry.services.chat_approvals import effective_status
    return effective_status(status, expires_at, now)


async def _holds(db, rows: Sequence[Mapping[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """item key -> its hold block, for the rows whose decisions this registry holds (never a replica's)."""
    by_ref: Dict[str, str] = {}
    by_rail: Dict[str, str] = {}
    for r in rows:
        if r["replica"]:
            continue
        for ref in (r["order_id"], r["contract_id"]):
            if ref:
                by_ref[str(ref)] = r["item_key"]
        if r["contract_id"]:
            for rail in _accept_rails(r):
                by_rail[rail] = r["item_key"]
    if not by_ref:
        return {}
    events = (await db.execute(text(
        "SELECT e.org_id, g.name AS org_name, e.pack, e.outcome, e.approval_id, e.at, e.detail, e.rail, "
        "ap.status AS approval_status, ap.expires_at AS approval_expires_at, ap.consumed_at AS approval_consumed_at, now() AS db_now "
        "FROM org_compliance_events e LEFT JOIN organizations g ON g.id = e.org_id LEFT JOIN chat_approvals ap ON ap.id = e.approval_id "
        "WHERE e.rule = :rule AND e.outcome = ANY(CAST(:outcomes AS VARCHAR[])) "
        "AND (e.detail ->> 'ref' = ANY(CAST(:refs AS VARCHAR[])) OR e.rail = ANY(CAST(:rails AS VARCHAR[]))) "
        "ORDER BY e.at DESC, e.id DESC"),
        {"rule": HOLD_RULE, "outcomes": list(HOLD_OUTCOMES), "refs": sorted(by_ref), "rails": sorted(by_rail)})).mappings().all()
    out: Dict[str, Dict[str, Any]] = {}
    for e in events:
        detail = e["detail"] if isinstance(e["detail"], dict) else {}
        key = by_ref.get(str(detail.get("ref") or "")) or by_rail.get(str(e["rail"] or ""))
        if not key or key in out:
            continue                                               # the latest decision on the work counts
        approval = None
        if e["approval_id"]:
            approval = {"id": e["approval_id"], "status": _approval_state(e["approval_status"], e["approval_expires_at"],
                                                                       e["approval_consumed_at"], e["db_now"])}
        out[key] = {"state": e["outcome"], "rule": HOLD_RULE, "pack": e["pack"], "org": {"id": str(e["org_id"]), "name": e["org_name"]},
                    "approval": approval, "at": e["at"].isoformat() if e["at"] else None,
                    "act": {k: detail[k] for k in HOLD_ACT_KEYS if k in detail}}
    return out


# ── the rows ────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _plain(v: Any) -> Optional[str]:
    if v is None:
        return None
    d = v if isinstance(v, Decimal) else Decimal(str(v))
    s = format(d.normalize(), "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def _iso(v: Any) -> Optional[str]:
    return v.isoformat() if isinstance(v, (dt.datetime, dt.date)) else (str(v) if v is not None else None)


def _my_role(r: Mapping[str, Any]) -> Optional[str]:
    payer, provider = bool(r.get("mine_payer")), bool(r.get("mine_provider"))
    return "both" if payer and provider else "payer" if payer else "provider" if provider else None


async def name_parties(db, rows: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """{payer, provider} of each row, each {did, name, firm, home}, in one set of reads for the whole page (the work list's rows, and
    V0689 89-CS: the contract lists'). A row gives payer_did, provider_did, their firms (payer_org_id/_name, payee_org_id/_name), the
    address each is homed at when that is another registry (payer_far, provider_far) and the provider's network (provider_network)."""
    from agentvault_registry.services.dispute_parties import names_for
    dids = sorted({d for r in rows for d in (r["payer_did"], r["provider_did"]) if d})
    local = await _local_dids(db, dids)
    names = await names_for(db, dids)
    far_urls = [r["payer_far"] for r in rows if r["payer_did"] not in local] + [r["provider_far"] for r in rows if r["provider_did"] not in local]
    reg_names = await _registry_names(db, far_urls)
    here = self_name()
    far_firms = await _far_firms(db, [r["provider_did"] for r in rows
                                      if r["provider_did"] and r["payee_org_id"] and r["payee_org_name"] is None and r["provider_did"] not in local])

    def home(did: str, far: Optional[str], network: Optional[str] = None) -> Dict[str, Any]:
        if did in local:
            return {"here": True, "name": here}
        o = _origin(far)
        return {"here": False, "name": reg_names.get(o) if o else None, **({"network": network} if network else {})}

    out: List[Dict[str, Any]] = []
    for r in rows:
        payer_firm = ({"id": str(r["payer_org_id"]), "name": r["payer_org_name"], "source": "this_registry"}
                      if r["payer_org_id"] else None)
        provider_firm = None
        if r["payee_org_id"]:
            if r["payee_org_name"] is not None:
                provider_firm = {"id": str(r["payee_org_id"]), "name": r["payee_org_name"], "source": "this_registry"}
            else:
                ext_id, ext_name = far_firms.get(r["provider_did"]) or ("", None)
                stated = ext_name if ext_id == str(r["payee_org_id"]) else None
                provider_firm = {"id": str(r["payee_org_id"]), "name": stated, "source": "home_card" if stated else None}
        out.append({
            "payer": ({"did": r["payer_did"], "name": names.get(r["payer_did"]), "firm": payer_firm, "home": home(r["payer_did"], r["payer_far"])}
                      if r["payer_did"] else None),
            "provider": ({"did": r["provider_did"], "name": names.get(r["provider_did"]), "firm": provider_firm,
                          "home": home(r["provider_did"], r["provider_far"], r["provider_network"])} if r["provider_did"] else None),
        })
    return out


async def _rows_out(db, rows: Sequence[Mapping[str, Any]], *, scope: str, developer_id: Optional[int],
                    tests_served: bool) -> List[Dict[str, Any]]:
    from agentvault_registry.services import owner_reads
    named = await name_parties(db, rows)
    holds = await _holds(db, rows) if scope != "board" else {}
    mine: List[List[Dict[str, Any]]] = [[] for _ in rows]
    treasuries: Dict[str, Dict[str, Any]] = {}
    if developer_id is not None:
        rail_rows = [({"poster_did": r["payer_did"], "worker_did": r["provider_did"]} if r["kind"] == "order"
                      else {"client_did": r["payer_did"], "provider_did": r["provider_did"]}) for r in rows]
        mine = await owner_reads.owned_parties(db, developer_id, rail_rows, owner_reads.GUILD_ROLES + owner_reads.CONTRACT_ROLES)
        treasuries = await _treasuries(db, developer_id)
    my_orgs = {str(t["id"]) for t in treasuries.values() if t.get("id") is not None}

    out: List[Dict[str, Any]] = []
    for r, my, parties in zip(rows, mine, named):
        order = r["kind"] == "order"
        my = list(my)
        for did, role, via in ((r["payer_did"], "poster" if order else "client", "treasury"), (r["payee_did"], "payee", "firm")):
            if did and did in treasuries:
                org = treasuries[did]
                my.append({"role": role, "agent_did": did, "name": org["name"], "via": via, "organization_id": org["id"],
                           "organization_name": org["name"]})
        phase = phase_of(r["kind"], r["status"])
        if scope == "board":
            hold = dict(BOARD_HOLD)
        elif r["replica"]:
            hold = dict(REPLICA_HOLD)
        else:
            hold = holds.get(r["item_key"]) or {"state": "none"}
            org_id = (hold.get("org") or {}).get("id")
            if org_id and scope != "all" and org_id not in my_orgs:
                # a party that may not act for the holding organization (its counterparty): the hold, never the organization's records
                hold = {**{k: hold[k] for k in HOLD_SHOWN_TO_ALL if k in hold}, "why": HOLD_WITHHELD}
        item: Dict[str, Any] = {
            "key": r["item_key"], "kind": r["kind"], "order_id": r["order_id"], "contract_id": r["contract_id"],
            "replica": bool(r["replica"]), "origin": r["origin"], "title": r["title"],
            "amount": _plain(r["amount"]), "currency": r["currency"],
            "paid": _plain(r["paid"]), "held": _plain(r["held"]),
            "state": {"status": r["status"], "phase": phase},
            "deadline": _iso(r["deadline"]), "created_at": _iso(r["created_at"]),
            "parties": parties,
            "my_role": _my_role(r) if developer_id is not None else None,
            "my_parties": my if developer_id is not None else [],
            "test": ({"kind": r["test_kind"], "state": r["test_state"]} if tests_served and r["test_kind"] else None),
            "relation": ({"answer": r["relation"], "because": r["relation_because"]} if r["relation"] else None),
            "dispute": ({"id": r["dispute_id"], "open": phase == "disputed"} if (r["dispute_id"] or phase == "disputed") else None),
            "hold": hold,
        }
        # the rail's own party fields, which the console's one owner-parties module reads (services/ownerParties.ts)
        if order:
            item.update({"poster_did": r["payer_did"], "worker_did": r["provider_did"],
                         "bid_count": int(r["bid_count"]) if r["bid_count"] is not None else None})
        else:
            item.update({"client_did": r["payer_did"], "provider_did": r["provider_did"], "bid_count": None})
        out.append(item)
    return out


# ── the reads ───────────────────────────────────────────────────────────────────────────────────────────────────────────────

async def read_page(db, *, applied: Dict[str, Any], not_applied: List[Dict[str, str]], cursor: Optional[str], limit: int,
                    developer_id: Optional[int]) -> Dict[str, Any]:
    """One page of work items. Raises WorkItemsRefusal for a cursor this read did not give; any failure of a read inside propagates."""
    limit = max(1, min(MAX_LIMIT, int(limit or DEFAULT_LIMIT)))
    sort = applied.get("sort")
    try:
        at = guild_match.decode(sort, cursor) if cursor else None
    except guild_match.Refused as e:
        raise WorkItemsRefusal(422, "cursor", str(e))
    srv = served()
    scope = applied["scope"]
    sql, params = statement(scope=scope, applied=applied, served=srv, cursor=at, limit=limit, developer_id=developer_id)
    rows = [dict(r) for r in (await db.execute(text(sql), params)).mappings().all()] if sql else []
    more = len(rows) > limit
    rows = rows[:limit]
    items = await _rows_out(db, rows, scope=scope, developer_id=developer_id, tests_served=srv["tests"])
    return {
        "scope": scope,
        "items": items,
        "next_cursor": guild_match.encode(sort, rows[-1]["item_key"], created=rows[-1]["created_at"], amount=rows[-1]["amount"],
                                          due=rows[-1]["deadline"]) if more else None,
        "filters": {"applied": {k: v for k, v in applied.items() if not k.startswith("_")}, "not_applied": not_applied},
        "served": srv,
    }


async def read_one(db, ref: str, *, developer_id: Optional[int], admin: bool) -> Optional[Dict[str, Any]]:
    """The one work item an order id, a contract id or a contract's legacy number names (a contract an order opened names the order's row),
    read under the first scope that may read it: all for an administrator, mine for its parties' owner, the board for an open order; None
    when none may. The legacy number is what a dispute names a migrated contract by (`disputes.contract_id`), so its link lands too."""
    ref = str(ref)
    srv = served()
    if ref.isdigit():
        found = (await db.execute(text("SELECT id FROM contracts WHERE legacy_ruc_id = :n"), {"n": int(ref)})).scalar()
        if not found:
            return None
        ref = str(found)
    if ref.startswith("ctr_"):
        origin = (await db.execute(text(
            "SELECT c.origin_ref FROM contracts c WHERE c.id = :r AND c.origin_surface = 'guild' "
            "AND EXISTS (SELECT 1 FROM guild_work_orders o WHERE o.id = c.origin_ref)"), {"r": ref})).scalar()
        if origin:
            ref = str(origin)
    scopes = (["all"] if admin else []) + (["mine"] if developer_id is not None else []) + ["board"]
    for scope in scopes:
        sql, params = statement(scope=scope, applied={"scope": scope, "_ref": ref}, served=srv, cursor=None, limit=1,
                                developer_id=developer_id)
        if not sql:
            return None
        rows = [dict(r) for r in (await db.execute(text(sql), params)).mappings().all()][:1]
        if rows:
            items = await _rows_out(db, rows, scope=scope, developer_id=developer_id, tests_served=srv["tests"])
            return {"scope": scope, "item": items[0], "served": srv}
    return None
