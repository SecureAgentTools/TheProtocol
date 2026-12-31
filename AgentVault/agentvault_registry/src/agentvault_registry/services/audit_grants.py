"""V0671 71-A1 (order gwo_bc797b0dc3a1650e20590841): the audit grant, a read authority for a party that owns nothing.

DESIGN_2026-11-21_REGULATOR_FRAME_AUDITOR_RAIL.md section 3.1, with its revision 2 governing (points 6, 7 and 8). The audited party gives an auditor (a
developer of this registry) the right to READ one scope for at most 30 days: a developer for themself, an organization's owner for the organization.
`AUDIT_GRANTS_MODE` (off | on, default off): off, every route of the rail answers 404 and nothing is written.

The rules, each in one place here:
  - Who issues: the developer for their own scope; the organization's owner for the organization; for the frame-wide scopes (V0671 71-A2, his
    answer 6) one administrator holding admin_platform, with a presence proof at issue (the two-factor step-up, services/liability.py
    verify_totp_for_dev), signed in or with an admin-scoped key. Who sees and revokes on the audited side: the same developer; the organization's
    owners and admins; for a frame-wide grant, the frame's platform administrators. The grantee sees the grant and may end it too.
  - A read is served only when the grant is live (not revoked, not expired), the caller IS its grantee, the read is in the scope's closed list (READS),
    the grant is under its hourly cap, and the issuer still holds the authority it granted (re-derived at every read, never snapshotted: an owner who
    is no longer an owner has granted nothing). OPA asks the same question beside Python (policy agentvault.audit, a mirror); in enforce it can only
    refuse more.
  - A read reuses what already exists and builds no second assembler (revision 2 point 6): the developer scope serves the owner's own export
    (routers/developers.py, export_my_account) and the ledger events of their own agents (routers/teg_transactions.py's helpers); the organization
    scope serves the organization's own routes, called as its issuing owner.
  - Never in any answer: an e-mail address, a password, a key, a client secret, TOTP material, a token, a direct message (`withheld`): removed by key
    name and by value shape before anything leaves, whatever the reused read returned.
  - Every served read writes one row into audit_grant_reads BEFORE the answer leaves; a read that cannot be logged is not served (503), as the code
    passport's disclosure row (services/code_passport.py).
  - The audited party is told when a grant is issued for it and on the first read of each day; the grantee when it receives one.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import logging
import os
import re
import secrets
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

FRAME_SCOPES = ("frame_money", "frame_compliance")
SCOPES = ("developer", "organization") + FRAME_SCOPES
FRAME_REF = "frame"                          # a frame-wide grant's scope_ref: this registry
PRESENCE_KEY = "registry:audit:presence:"    # V0671 71-A2H: the used codes and the wrong-code counts, in the shared store
PRESENCE_USED_SECONDS = 180                  # a code is accepted across three 30-second steps (90 s); remembered for twice that
PRESENCE_LOCK_SECONDS = 900                  # wrong codes counted for 15 minutes; AUDIT_PRESENCE_MAX_FAILS (5) of them lock issuing
MAX_DAYS = 30
PURPOSE_MAX = 500
REFERENCE_MAX = 200
REASON_MAX = 240
ID_PREFIX = "agr_"
NOT_FOUND = "Not Found"
ORG_AUDITED_ROLES = ("owner", "admin")       # see and revoke an organization's grants
ORG_ISSUING_ROLES = ("owner",)               # issue one (the design's least authority)


class AuditRefusal(Exception):
    """A refusal the route answers with its status, a short code and a sentence (the code-change rail's shape)."""

    def __init__(self, status: int, code: str, sentence: str, headers: Optional[Dict[str, str]] = None) -> None:
        super().__init__(sentence)
        self.status, self.code, self.sentence, self.headers = status, code, sentence, headers or {}


def mode() -> str:
    v = (os.getenv("AUDIT_GRANTS_MODE", "off") or "off").strip().lower()
    return v if v in ("off", "on") else "off"


def enabled() -> bool:
    return mode() == "on"


def default_rate_per_hour() -> int:
    try:
        return max(1, min(600, int(os.getenv("AUDIT_GRANT_RATE_PER_HOUR", "60") or 60)))
    except ValueError:
        return 60


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _aware(v: Optional[dt.datetime]) -> Optional[dt.datetime]:
    if v is None:
        return None
    return v if v.tzinfo is not None else v.replace(tzinfo=dt.timezone.utc)


def _iso(v: Any) -> Any:
    return v.isoformat() if hasattr(v, "isoformat") else v


def new_id() -> str:
    return ID_PREFIX + secrets.token_hex(16)


# ---- what never leaves ------------------------------------------------------------------------------------------------

NEVER_KEYS = frozenset({
    "email", "password", "hashed_password", "secret", "client_secret", "hashed_client_secret", "token", "access_token", "refresh_token",
    "api_key", "plain_api_key", "private_key", "totp_secret", "two_fa_secret", "recovery_keys", "recovery_codes", "backup_codes",
    "notification_prefs",
})
NEVER_PARTS = ("email", "password", "secret", "private_key", "totp")
NEVER_SUFFIXES = ("_token", "_api_key")
# a value of one of these shapes is a credential, whatever its key says (developer API keys, payment tokens, capability tokens, pull grants, keys)
_SECRET_VALUE = re.compile(r"^(avreg_|apt_|att_|dpg_|dpt_)[A-Za-z0-9_-]{8,}|-{5}BEGIN [A-Z ]*PRIVATE KEY-{5}")
_EMAIL_VALUE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
WITHHELD = "[withheld]"


def _never_key(k: Any) -> bool:
    n = str(k).lower()
    return n in NEVER_KEYS or any(p in n for p in NEVER_PARTS) or n.endswith(NEVER_SUFFIXES)


def withheld(obj: Any) -> Any:
    """The answer without anything an audit grant never serves: keys by name dropped, credential- and e-mail-shaped values replaced."""
    if isinstance(obj, dict):
        return {k: withheld(v) for k, v in obj.items() if not _never_key(k)}
    if isinstance(obj, list):
        return [withheld(v) for v in obj]
    if isinstance(obj, str) and (_SECRET_VALUE.search(obj) or _EMAIL_VALUE.match(obj.strip())):
        return WITHHELD
    return obj


def count_rows(data: Any) -> int:
    """How many rows an answer carries: a list's length, or the longest list of records (mappings) among a mapping's values, never a list of words
    (the export's own `not_included` note); one for a single object."""
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        lists = [len(v) for v in data.values() if isinstance(v, list) and all(isinstance(x, dict) for x in v)]
        return max(lists) if lists else 1
    return 0 if data is None else 1


def params_digest(params: Dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(params or {}, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def _plain(result: Any) -> Any:
    """A reused route's answer as plain JSON data (a Response's body, a model, a list of models). A route that answered with a refusal (a
    response of status 400 or more: its switch is off, its subject is gone) is that refusal, never data."""
    from fastapi.encoders import jsonable_encoder
    from starlette.responses import Response
    if isinstance(result, Response) and int(getattr(result, "status_code", 200) or 200) >= 400:
        try:
            body = json.loads(result.body)
        except (ValueError, AttributeError):
            body = {}
        body = body if isinstance(body, dict) else {}
        raise AuditRefusal(int(result.status_code), str(body.get("code") or "refused"), str(body.get("detail") or "the read was refused"))
    if isinstance(result, Response):
        try:
            return json.loads(result.body)
        except (ValueError, AttributeError):
            return None
    return jsonable_encoder(result)


# ---- the reads: a closed list per scope -----------------------------------------------------------------------------------

ReadFn = Callable[[Any, Any, Any], Awaitable[Any]]      # (db, grant, issuer developer) -> data
# V0683 83-GR: a read that takes a question (services/audit_ledger.QUESTIONS) is called with the checked question as a fourth argument


async def _developer_account(db: Any, grant: Any, issuer: Any) -> Any:
    """The owner's own account export (Art. 20), minus what a grant never serves: the e-mail, notification and saved preferences, the support desk's
    conversations, and the webhook addresses (an address can carry a secret)."""
    from agentvault_registry.routers.developers import export_my_account
    from agentvault_registry.services.audit_ledger import owned_agents
    body = await asyncio.to_thread(_plain, await export_my_account(current_developer=issuer, db=db)) or {}
    if isinstance(body, dict):
        # V0683 83-GR: the agents the owner owns now (an organization's accounts only while they own it), as every developer grant's read
        owned = {d for (d, _c) in await owned_agents(db, issuer.id)}
        body["agents"] = [a for a in body.get("agents") or [] if isinstance(a, dict) and a.get("did") in owned]
        for k in ("preferences", "support_tickets"):
            body.pop(k, None)
        if isinstance(body.get("profile"), dict):
            body["profile"].pop("email", None)
            body["profile"].pop("notification_prefs", None)
        for h in body.get("webhooks") or []:
            if isinstance(h, dict):
                h.pop("url", None)
        body["served_under"] = "audit grant"
    return body


# V0682 82-S3 (F11): how the developer transactions read asks the ledger
TX_WINDOW = dt.timedelta(days=31)      # the store's widest forensic search window
TX_PAGE = 1000                         # the store's largest page
TX_PARTIES_PER_READ = 40               # accounts per store read (the store takes 100; 40 keeps the request line well under 8 KB)
TX_CAP = 10_000                        # the most transactions one read serves
TX_SKEW = dt.timedelta(days=1)         # the reading starts a day before the account or its first agent was created (clocks differ)


async def _developer_transactions(db: Any, grant: Any, issuer: Any) -> Any:
    """The ledger events of the owner's own agents, as the transaction export reads them (its helpers), never every account's: the scope is always the
    owner's agents, even when the owner is a treasury administrator.

    V0682 82-S3 (F11): it read the oldest 10,000 events of the whole frame and kept the owner's, so on a busy frame the answer missed every later
    transaction and still read as complete. It asks the ledger itself now: the store's forensic search for the events whose parties (aggregate,
    from, to, agent_did: teg_transactions' own helpers) include the owner's agents, newest first, window by window from now back to the day before
    the owner's account or the first of its agents was created, whichever is earlier (an imported agent keeps its DID and history but is created
    anew). The answer says what it covers (`window`) and whether it is all of it (`complete`: false when it reached TX_CAP). A store that does not
    echo the parties filter would have answered every account's events; that read is refused, nothing served.

    V0683 83-GR: a party that is not one of the owner's agents or the frame's own accounts reads "outside party N"; no memo or free text leaves.
    """
    from agentvault_registry.routers import teg_transactions as tt
    from agentvault_registry.services.audit_ledger import owned_agents
    rows = await owned_agents(db, issuer.id)       # V0683 83-GR: the agents the owner owns now
    dids = sorted({d for (d, _c) in rows if d})
    now = dt.datetime.now(dt.timezone.utc)
    if not dids:
        return {"agents": [], "transactions": [], "total": 0, "complete": True, "window": None, "source": "event_store"}
    starts = [_aware(c) for (d, c) in rows if d and isinstance(c, dt.datetime)]
    if isinstance(getattr(issuer, "created_at", None), dt.datetime):
        starts.append(_aware(issuer.created_at))
    floor = min(starts, default=now - TX_WINDOW) - TX_SKEW
    scope, types = set(dids), ",".join(sorted(tt._TX_TYPES))
    seen: set = set()
    out: List[Dict[str, Any]] = []
    complete, end = True, now
    while complete and end > floor:
        start = max(floor, end - TX_WINDOW)
        for i in range(0, len(dids), TX_PARTIES_PER_READ):
            parties = ",".join(dids[i:i + TX_PARTIES_PER_READ])
            offset = 0
            while complete:
                body = await tt._es_get("/api/v1/forensics/search", params={
                    "start": start.isoformat(), "end": end.isoformat(), "event_type": types, "parties": parties,
                    "limit": TX_PAGE, "offset": offset, "order": "desc"})
                if body is None:
                    raise AuditRefusal(503, "ledger_unreachable", "the ledger did not answer; nothing was served", {"Retry-After": "30"})
                if not isinstance(body, dict) or (body.get("applied_filters") or {}).get("parties") != parties:
                    raise AuditRefusal(503, "ledger_unfiltered", "the ledger could not read the account's agents alone; nothing was served",
                                       {"Retry-After": "300"})
                page = body.get("events") or []
                for evt in page:
                    eid = str(evt.get("id", ""))
                    if eid in seen or evt.get("event_type", "") not in tt._TX_TYPES or not tt._in_scope(evt, scope):
                        continue
                    if len(out) >= TX_CAP:
                        complete = False
                        break
                    seen.add(eid)
                    out.append(evt)
                if len(page) < TX_PAGE:
                    break
                offset += TX_PAGE
            if not complete:
                break
        end = start
    out.sort(key=lambda t: str(t.get("timestamp") or ""), reverse=True)
    # V0683 83-GR: the answer names the parties as the ledger reads do: the owner's agents and the frame's own accounts as they are, every
    # other party "outside party N" (the same N within the answer, in the order it first shows them); the data keeps the money fields only
    from agentvault_registry.services import audit_ledger
    names = audit_ledger.Names(dids)
    txs: List[Dict[str, Any]] = []
    for evt in out:
        raw = evt.get("data", {}) or {}
        shown = audit_ledger.project(evt, names)
        txs.append({"id": shown["id"], "event_type": shown["event_type"], "aggregate_id": shown["aggregate_id"],
                    "from": names(raw.get("from", raw.get("agent_did", ""))), "to": names(raw.get("to", raw.get("agent_did", ""))),
                    "amount": str(raw.get("amount", "0")), "timestamp": shown["timestamp"], "data": shown["data"]})
    return {"agents": dids, "transactions": txs, "total": len(txs), "complete": complete,
            "window": {"start": floor.isoformat(), "end": now.isoformat()}, "source": "event_store"}


async def _ledger_search(db: Any, grant: Any, issuer: Any, question: Dict[str, Any]) -> Any:
    from agentvault_registry.services import audit_ledger
    return await audit_ledger.search(db, grant, issuer, question)


async def _ledger_trace(db: Any, grant: Any, issuer: Any, question: Dict[str, Any]) -> Any:
    from agentvault_registry.services import audit_ledger
    return await audit_ledger.trace(db, grant, issuer, question)


async def _ledger_findings(db: Any, grant: Any, issuer: Any, question: Dict[str, Any]) -> Any:
    from agentvault_registry.services import audit_ledger
    return await audit_ledger.findings(db, grant, issuer, question)


_LEDGER: Dict[str, Tuple[ReadFn, str]] = {
    "ledger_search": (_ledger_search, "a search of the ledger events of the scope's accounts, in a window of at most 31 days"),
    "ledger_trace": (_ledger_trace, "every leg of one transaction of the scope's accounts"),
    "ledger_findings": (_ledger_findings, "the ledger checks over the scope's accounts' events, in a window of at most 7 days"),
}


def _org_actor(issuer: Any) -> Dict[str, Any]:
    return {"kind": "developer", "developer": issuer}


async def _org_members(db: Any, grant: Any, issuer: Any) -> Any:
    from agentvault_registry.routers.organizations import list_organization_members
    return _plain(await list_organization_members(actor=_org_actor(issuer), org_id=grant.scope_ref, db=db))


async def _openings(db: Any, grant: Any, issuer: Any) -> Any:
    """V0671 71-A7: the grant's delivered ZKP openings, sealed to the grant's opening key (services/audit_openings.py)."""
    from agentvault_registry.services import audit_openings
    return await audit_openings.read_openings(db, grant, issuer)


async def _org_agents(db: Any, grant: Any, issuer: Any) -> Any:
    from agentvault_registry.routers.organizations import list_organization_agents
    return _plain(await list_organization_agents(actor=_org_actor(issuer), org_id=grant.scope_ref, team_id=None, db=db))


async def _org_teams(db: Any, grant: Any, issuer: Any) -> Any:
    from agentvault_registry.routers.organizations import list_teams
    return _plain(await list_teams(org_id=grant.scope_ref, current_developer=issuer, db=db))


async def _org_trail(db: Any, grant: Any, issuer: Any) -> Any:
    from agentvault_registry.routers.organizations import get_org_audit
    return _plain(await get_org_audit(org_id=grant.scope_ref, event_types=None, limit=500, current_developer=issuer, db=db))


async def _org_treasury(db: Any, grant: Any, issuer: Any) -> Any:
    from agentvault_registry.routers.organizations import get_org_treasury_account
    return _plain(await get_org_treasury_account(org_id=grant.scope_ref, current_developer=issuer, db=db))


async def _org_work_orders(db: Any, grant: Any, issuer: Any) -> Any:
    from agentvault_registry.routers.organizations import list_org_work_orders
    return _plain(await list_org_work_orders(org_id=grant.scope_ref, limit=200, current_developer=issuer, db=db))


async def _org_release_lines(db: Any, grant: Any, issuer: Any) -> Any:
    from agentvault_registry.routers.code_distributions import list_for_org
    return _plain(await list_for_org(org_id=grant.scope_ref, developer=issuer, db=db))


async def _org_content_changes(db: Any, grant: Any, issuer: Any) -> Any:
    from agentvault_registry.routers.content_changes import list_changes
    return _plain(await list_changes(code_distribution=None, state=None, kind=None, organization_id=grant.scope_ref, limit=200,
                                     developer=issuer, db=db))


async def _frame_supply(db: Any, grant: Any, issuer: Any) -> Any:
    """This frame's supply verdict, as its own event store states it (the store helper the transaction export uses)."""
    from agentvault_registry.routers import teg_transactions as tt
    out = await tt._es_get("/api/v1/projections/supply-audit")
    if out is None:
        raise AuditRefusal(503, "ledger_unreachable", "the ledger did not answer; nothing was served", {"Retry-After": "30"})
    return out


async def _frame_balances(db: Any, grant: Any, issuer: Any) -> Any:
    """The balances by DID, as the store projects them (the admin read, routers/admin_health.py): DIDs only, no account table."""
    from agentvault_registry.routers.admin_health import get_eventstore_balances
    return _plain(await get_eventstore_balances(current_developer=issuer))


async def _frame_emission_policy(db: Any, grant: Any, issuer: Any) -> Any:
    from agentvault_registry.routers.admin_health import get_event_emission_policies
    return _plain(await get_event_emission_policies(current_developer=issuer, db=db))


async def _frame_jurisdiction(db: Any, grant: Any, issuer: Any) -> Any:
    from agentvault_registry.routers.admin_jurisdiction import get_jurisdiction_profile
    return _plain(await get_jurisdiction_profile(db=db, admin=issuer))


async def _frame_regulatory_authorizations(db: Any, grant: Any, issuer: Any) -> Any:
    from agentvault_registry.routers.admin_jurisdiction import list_regulatory_authorizations
    return _plain(await list_regulatory_authorizations(include_revoked=True, action=None, db=db, admin=issuer))


async def _frame_code_changes(db: Any, grant: Any, issuer: Any) -> Any:
    """The governed code changes with their checker records and ballots (public on the governing registry; the same read)."""
    from agentvault_registry.routers.code_changes import list_changes
    return _plain(await list_changes(state=None, limit=200, code_distribution=None, upstream=False, db=db, reader=issuer))


_FRAME_MONEY: Dict[str, Tuple[ReadFn, str]] = {
    "supply": (_frame_supply, "this frame's supply verdict, from its own ledger"),
    "balances": (_frame_balances, "the balances by DID (DIDs only)"),
    "emission_policy": (_frame_emission_policy, "the event emission policy"),
}

READS: Dict[str, Dict[str, Tuple[ReadFn, str]]] = {
    "developer": {
        "account": (_developer_account, "the account's own export: profile, agents and cards, API-key and webhook metadata, memberships, purchases, legal acceptances"),
        "transactions": (_developer_transactions, "the ledger events of the account's own agents"),
        "openings": (_openings, "the attestation openings delivered under this grant, sealed to its opening key"),
        **_LEDGER,
    },
    "organization": {
        "members": (_org_members, "the members: names and roles"),
        "agents": (_org_agents, "the organization's agents"),
        "teams": (_org_teams, "its teams"),
        "trail": (_org_trail, "its audit trail (the organization's own events)"),
        "treasury": (_org_treasury, "its treasury account and live balance"),
        "work_orders": (_org_work_orders, "its Guild work orders"),
        "release_lines": (_org_release_lines, "its release lines (where this registry governs code)"),
        "content_changes": (_org_content_changes, "its content changes, its compliance packs among them"),
        "openings": (_openings, "the attestation openings delivered under this grant, sealed to its opening key"),
        **_LEDGER,
    },
    "frame_money": dict(_FRAME_MONEY),
    "frame_compliance": {
        **_FRAME_MONEY,
        "jurisdiction": (_frame_jurisdiction, "the frame's jurisdiction profile"),
        "regulatory_authorizations": (_frame_regulatory_authorizations, "its recorded regulatory authorizations, revoked ones included"),
        "code_changes": (_frame_code_changes, "the governed code changes, with their checker records and ballots"),
    },
}


# V0683 83-GR: a grant serves the reads its owner saw listed when it was opened. READS_VERSION is the list a grant opened now covers; a read
# added later names the version it came with (SINCE), so it serves only grants opened from then on. A read taken away is gone for every grant.
READS_VERSION = 2
SINCE: Dict[str, int] = {name: 2 for name in _LEDGER}


def reads_for(scope_kind: str, version: Any = READS_VERSION) -> Dict[str, Tuple[ReadFn, str]]:
    v = int(version or 1)
    return {k: fn for k, fn in READS.get(scope_kind, {}).items() if SINCE.get(k, 1) <= v}


def read_list(scope_kind: str, version: Any = READS_VERSION) -> List[Dict[str, str]]:
    return [{"name": k, "reads": v[1]} for k, v in reads_for(scope_kind, version).items()]


# ---- the store -----------------------------------------------------------------------------------------------------------

async def _org_role(db: Any, org_id: str, developer_id: Optional[int]) -> Optional[str]:
    from sqlalchemy import select
    from agentvault_registry import models
    if developer_id is None:
        return None
    row = (await db.execute(select(models.OrganizationMember.role).where(
        models.OrganizationMember.organization_id == org_id,
        models.OrganizationMember.developer_id == int(developer_id),
        models.OrganizationMember.is_active.is_(True)))).first()
    return str(row[0]).lower() if row and row[0] is not None else None


async def _developer(db: Any, developer_id: Optional[int]) -> Any:
    from sqlalchemy import select
    from agentvault_registry import models
    if developer_id is None:
        return None
    return (await db.execute(select(models.Developer).where(models.Developer.id == int(developer_id)))).scalar_one_or_none()


def _usable(dev: Any) -> bool:
    return dev is not None and getattr(dev, "deleted_at", None) is None and not bool(getattr(dev, "is_suspended", False))


async def _grant(db: Any, grant_id: str) -> Any:
    from sqlalchemy import select
    from agentvault_registry import models
    if not str(grant_id or "").startswith(ID_PREFIX):
        return None
    return (await db.execute(select(models.AuditGrant).where(models.AuditGrant.id == grant_id))).scalar_one_or_none()


def live(grant: Any, now: Optional[dt.datetime] = None) -> bool:
    now = now or _now()
    return grant is not None and grant.revoked_at is None and _aware(grant.expires_at) > now


async def count_live_for_frames(db: Any, frame_domains: Any, now: Optional[dt.datetime] = None) -> int:
    """V0686 86-AG: how many live grants (not revoked, not expired) name an auditor whose home is one of `frame_domains` (trust domains, any case):
    what a draining treaty with the frames' root still holds, and what its sever revokes. Counts the grants of every scope."""
    from sqlalchemy import func, select
    from agentvault_registry import models
    tds = _frame_tds(frame_domains)
    if not tds:
        return 0
    now = now or _now()
    G = models.AuditGrant
    return int((await db.execute(select(func.count()).select_from(G).where(
        _plain_td(G.grantee_remote_trust_domain).in_(tds), G.revoked_at.is_(None), G.expires_at > now))).scalar() or 0)


def _frame_tds(frame_domains: Any) -> List[str]:
    return sorted({str(t or "").strip().lower().removeprefix("spiffe://").strip("/") for t in (frame_domains or ())} - {""})


def _plain_td(column: Any) -> Any:
    """The SQL form of federation_licence.normalize_trust_domain over a stored trust domain (any case, a spiffe:// prefix, spaces, edge slashes):
    a grant stored with its home written another way is still the frame's grant."""
    from sqlalchemy import func
    return func.regexp_replace(func.lower(column), r"^\s*(spiffe://)?/*|[/\s]+$", "", "g")


async def revoke_for_frames(db: Any, frame_domains: Any, *, reason: str, now: Optional[dt.datetime] = None) -> List[Any]:
    """V0686 86-AG: revoke every LIVE grant whose auditor is homed on one of `frame_domains` (a severed treaty's frames), in the caller's transaction
    (nothing is committed here): `revoked_at` is `now` (the sever's own time), by nobody, with `reason`. The rows are locked first, so a read being
    logged against one waits for this transaction. Returns the grants revoked."""
    from sqlalchemy import select
    from agentvault_registry import models
    tds = _frame_tds(frame_domains)
    if not tds:
        return []
    now = now or _now()
    G = models.AuditGrant
    rows = list((await db.execute(select(G).where(_plain_td(G.grantee_remote_trust_domain).in_(tds), G.revoked_at.is_(None), G.expires_at > now)
                                  .order_by(G.created_at).with_for_update())).scalars().all())
    for g in rows:
        g.revoked_at, g.revoked_by_developer_id, g.revoke_reason = now, None, _text(reason, REASON_MAX)
    if rows:
        await db.flush()
    return rows


async def severed_notices(db: Any, grants: Any, root: str) -> List[Dict[str, Any]]:
    """V0686 86-AG: the notices the audited side is owed for grants a sever revoked, composed now (the people are read inside the sever's
    transaction) and sent by send_notices after it committed: an organization's every active member (as _tell_org_members_ended does), else the
    person whose account the grant reads. Never raises."""
    out: List[Dict[str, Any]] = []
    for g in grants or ():
        try:
            people: List[int]
            type_key = "audit.grant_issued"
            if g.scope_kind == "organization":
                from agentvault_registry.services import audit_grant_notices as gn
                people, type_key = list(await gn.members_to_tell(db, g.scope_ref, exclude=[])), gn.ENDED
            else:
                people = list(await _audited_people(db, g))
            if people:
                out.append({"type": type_key, "ids": [int(i) for i in people], "title": "An audit grant ended: the treaty ended",
                            "message": (f"The audit grant {g.id} for an auditor on {g.grantee_remote_registry} ended because the treaty with "
                                        f"{root} is severed. Nothing more is read under it.")[:1900]})
        except Exception:  # noqa: BLE001 - the revoke stands; the notice is owed, not a condition
            logger.warning("[AUDIT] the audited side of grant %s was not told that the treaty ended", getattr(g, "id", "?"), exc_info=True)
    return out


def send_notices(notices: Any) -> None:
    """Send what severed_notices composed (after the sever's commit)."""
    for n in notices or ():
        _notice(str(n.get("type")), list(n.get("ids") or []), title=str(n.get("title") or ""), message=str(n.get("message") or ""))


def state_of(grant: Any, now: Optional[dt.datetime] = None) -> str:
    if grant.revoked_at is not None:
        return "revoked"
    return "live" if live(grant, now) else "expired"


async def _audited_side(db: Any, grant: Any, developer_id: Optional[int]) -> bool:
    """Whether this developer is the audited party of the grant: the developer of a developer scope; an owner or admin of an organization scope."""
    if developer_id is None:
        return False
    if grant.scope_kind == "developer":
        return str(grant.scope_ref) == str(int(developer_id))
    if grant.scope_kind == "organization":
        return await _org_role(db, grant.scope_ref, developer_id) in ORG_AUDITED_ROLES
    if grant.scope_kind in FRAME_SCOPES:
        return holds_platform(await _developer(db, developer_id))
    return False


def holds_platform(dev: Any) -> bool:
    """The authority a frame-wide grant needs and keeps needing: admin_platform (a legacy full admin holds every flag), on a live account."""
    return _usable(dev) and bool(getattr(dev, "is_admin", False) or getattr(dev, "admin_platform", False))


async def _audited_people(db: Any, grant: Any) -> List[int]:
    from sqlalchemy import select
    from agentvault_registry import models
    if grant.scope_kind == "developer":
        return [int(grant.scope_ref)]
    if grant.scope_kind in FRAME_SCOPES:
        from sqlalchemy import or_
        devs = (await db.execute(select(models.Developer).where(
            or_(models.Developer.is_admin.is_(True), models.Developer.admin_platform.is_(True))))).scalars().all()
        return sorted({int(d.id) for d in devs if holds_platform(d)})
    rows = (await db.execute(select(models.OrganizationMember.developer_id).where(
        models.OrganizationMember.organization_id == grant.scope_ref,
        models.OrganizationMember.is_active.is_(True),
        models.OrganizationMember.role.in_(ORG_AUDITED_ROLES)))).all()
    return sorted({int(r[0]) for r in rows if r[0] is not None})


def public(grant: Any, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    return {"id": grant.id, "scope_kind": grant.scope_kind, "scope_ref": grant.scope_ref, "grantee_developer_id": grant.grantee_developer_id,
            "grantee_remote_registry": grant.grantee_remote_registry, "grantee_remote_identity": grant.grantee_remote_identity,
            "purpose": grant.purpose, "reference": grant.reference, "granted_by_developer_id": grant.granted_by_developer_id,
            "created_at": _iso(grant.created_at), "expires_at": _iso(grant.expires_at), "revoked_at": _iso(grant.revoked_at),
            "revoked_by_developer_id": grant.revoked_by_developer_id, "revoke_reason": grant.revoke_reason, "rate_per_hour": grant.rate_per_hour,
            "read_count": int(grant.read_count or 0), "last_read_at": _iso(grant.last_read_at), "state": state_of(grant, now),
            "presence_method": getattr(grant, "presence_method", None),
            "reads_version": int(getattr(grant, "reads_version", None) or 1),
            "reads_available": read_list(grant.scope_kind, getattr(grant, "reads_version", None)),
            **treaty_view(grant, now)}


def treaty_view(grant: Any, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """V0686 86-AG: what a person is told of a grant whose auditor's home belongs to another network: nothing for any other grant (no keys), else
    `cross_root` (the stamp), `other_network` (the partner root's name, for the form's and the card's sentence) and `paused` with `paused_why`
    while this registry's audit switch for partner roots is not on or closing (the grant stays open and nothing was revoked: its reads are
    refused until the switch is back). A grant that is revoked or past its day is not paused: it reads no more whatever the switch says."""
    stamp = getattr(grant, "cross_root", None)
    if not isinstance(stamp, dict) or not stamp:
        return {}
    from . import treaty_acts as ta
    root = str(stamp.get("home_root") or "")
    out: Dict[str, Any] = {"cross_root": dict(stamp), "other_network": root, "paused": False, "paused_why": None}
    if ta.mode(ta.AUDIT_GRANTS) not in (ta.ON, ta.CLOSING) and live(grant, now):
        out["paused"] = True
        out["paused_why"] = ("this registry's audit access for auditors of another network is switched off: reads under this grant are "
                             "refused until it is back on, and nothing was revoked")
    return out


def _require_enabled() -> None:
    if not enabled():
        raise AuditRefusal(404, "not_found", NOT_FOUND)


def _text(v: Any, limit: int) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", " ", str(v or "")).strip()[:limit]


async def issue(db: Any, actor: Any, body: Dict[str, Any]) -> Dict[str, Any]:
    from agentvault_registry import models
    _require_enabled()
    scope = str(body.get("scope_kind") or "").strip().lower()
    if scope not in SCOPES:
        raise AuditRefusal(422, "scope_kind", f"a grant's scope is one of {', '.join(SCOPES)}")
    presence = None
    if scope in FRAME_SCOPES:
        ref, presence = FRAME_REF, await _frame_presence(db, actor, body)
    elif scope == "developer":
        ref = str(actor.id)
        if body.get("scope_ref") not in (None, "", ref, actor.id):
            raise AuditRefusal(403, "not_your_scope", "a developer grants reads of their own account only")
    else:
        ref = str(body.get("scope_ref") or "").strip()
        if not ref:
            raise AuditRefusal(422, "scope_ref", "an organization grant names the organization")
        if await _org_role(db, ref, actor.id) not in ORG_ISSUING_ROLES:
            raise AuditRefusal(403, "not_owner", "only the organization's owner grants reads of the organization")
    purpose = _text(body.get("purpose"), PURPOSE_MAX)
    if not purpose:
        raise AuditRefusal(422, "purpose", "a grant states its purpose (1 to 500 characters)")
    try:
        days = int(body.get("expires_in_days"))
    except (TypeError, ValueError):
        raise AuditRefusal(422, "expires_in_days", f"a grant lasts 1 to {MAX_DAYS} days")
    if not 1 <= days <= MAX_DAYS:
        raise AuditRefusal(422, "expires_in_days", f"a grant lasts 1 to {MAX_DAYS} days")
    remote = await _remote_grantee(db, body, scope)
    stamp = await _stamp_for(db, remote)
    grantee = None
    if remote is None:
        grantee = await _resolve_grantee(db, body)
        if grantee is None or not _usable(grantee):
            raise AuditRefusal(404, "no_grantee", "no active developer of this registry by that id or handle")
        if int(grantee.id) == int(actor.id):
            raise AuditRefusal(422, "self", "a grant goes to someone else: you read your own data already")
    now = _now()
    row = models.AuditGrant(
        id=new_id(), scope_kind=scope, scope_ref=ref, grantee_developer_id=int(grantee.id) if grantee is not None else None,
        grantee_remote_registry=remote[0] if remote else None, grantee_remote_trust_domain=remote[1] if remote else None,
        grantee_remote_identity=remote[2] if remote else None, purpose=purpose,
        reference=_text(body.get("reference"), REFERENCE_MAX) or None, granted_by_developer_id=int(actor.id), created_at=now,
        expires_at=now + dt.timedelta(days=days), rate_per_hour=default_rate_per_hour(), read_count=0, presence_method=presence,
        reads_version=READS_VERSION, cross_root=stamp)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    if grantee is not None:      # a remote auditor learns of it from the one who gave it (their home is not told by this registry)
        _notice("audit.grant_received", [int(grantee.id)], title="You hold an audit grant",
                message=f"Read access to a {scope} for {days} days: {purpose[:120]}")
    if scope == "organization":
        # V0674 74-GN: every active member is told, not only the owners and admins (who held the older, shorter notice)
        await _tell_org_members_opened(db, row, actor, grantee, remote)
    else:
        others = [d for d in await _audited_people(db, row) if d != int(actor.id)]
        if others:
            _notice("audit.grant_issued", others, title="An audit grant was issued",
                    message=f"Read access to your {scope} for {days} days: {purpose[:120]}")
    return public(row, now)


async def _stamp_for(db: Any, remote: Any) -> Optional[Dict[str, str]]:
    """V0686 86-AG: for a grant to an auditor homed on a frame of a partner root, the cross-root stamp (services/treaty_stamp), and the peer row
    held for share until this transaction ends, so that a treaty's sever, which updates that row, waits for the grant to be written (and the
    grant, seeing the row no longer ACTIVE, is refused). None for any other grant."""
    peer = getattr(remote, "peer", None)
    if remote is None or peer is None or not _is_partner_peer(peer):
        return None
    from sqlalchemy import select
    from agentvault_registry import models
    from .treaty_stamp import StampRefusal, for_partner_frame
    held = (await db.execute(select(models.PeerRegistry.id).where(models.PeerRegistry.id == peer.id, models.PeerRegistry.status == "ACTIVE")
                             .with_for_update(read=True))).scalar_one_or_none()
    if held is None:
        raise AuditRefusal(404, "no_peer", f"{peer.name} is not an active peer of this registry")
    try:
        return await for_partner_frame(db, peer)
    except StampRefusal as e:
        raise AuditRefusal(403, "treaty_unnamed", f"{peer.name} is a frame of a partner root, and the treaty this grant would run under "
                                                  f"cannot be named here: {e.reason}")


async def _tell_org_members_opened(db: Any, row: Any, actor: Any, grantee: Any, remote: Any) -> None:
    """V0674 74-GN: the opening notice to every active member but the issuer and the grantee. Never in the caller's way."""
    try:
        from agentvault_registry.services import audit_grant_notices as gn
        people = await gn.members_to_tell(db, row.scope_ref, exclude=[int(actor.id), int(grantee.id) if grantee is not None else None])
        if not people:
            return
        title, body = gn.opened_notice(row, await gn.org_name(db, row.scope_ref), gn.grantee_label(row, grantee))
        _notice(gn.OPENED, people, title=title, message=body)
    except Exception:  # noqa: BLE001
        logger.warning("[AUDIT] the members of %s were not told of grant %s", row.scope_ref, row.id, exc_info=True)


async def _tell_org_members_ended(db: Any, grant: Any, actor: Any, *, withdrawn: bool) -> None:
    """V0674 74-GN: the closing notice (withdrawn by an owner or admin, or closed early by the grantee) to every active member but the actor."""
    try:
        from agentvault_registry.services import audit_grant_notices as gn
        people = await gn.members_to_tell(db, grant.scope_ref, exclude=[int(actor.id)])
        if not people:
            return
        grantee = await _developer(db, grant.grantee_developer_id) if grant.grantee_developer_id is not None else None
        title, body = gn.ended_notice(grant, await gn.org_name(db, grant.scope_ref), gn.grantee_label(grant, grantee), withdrawn=withdrawn)
        _notice(gn.ENDED, people, title=title, message=body)
    except Exception:  # noqa: BLE001
        logger.warning("[AUDIT] the members of %s were not told that grant %s ended", grant.scope_ref, grant.id, exc_info=True)


async def _frame_presence(db: Any, actor: Any, body: Dict[str, Any]) -> str:
    """A frame-wide grant: one administrator holding admin_platform, with the two-factor step-up checked now (his answer 6). The account is read
    afresh (its flags and its second factor), never taken from the caller's object; an API key without admin scope issues none."""
    from agentvault_registry import security
    from agentvault_registry.services import liability
    me = await _developer(db, actor.id)
    if not holds_platform(me):
        raise AuditRefusal(403, "not_platform_admin", "a frame-wide grant is issued by an administrator holding admin_platform")
    if not security.api_key_grants_admin():
        raise AuditRefusal(403, "key_scope", "this key may not issue a frame-wide grant: sign in, or use a key with admin scope")
    if not (getattr(me, "two_fa_enabled", False) and getattr(me, "totp_secret", None)):
        raise AuditRefusal(412, "two_factor_required", "a frame-wide grant needs a presence proof: turn on two-factor sign-in first")
    # V0671 71-A2H: a code proves presence ONCE, and wrong codes are counted. verify_totp_for_dev accepts a code across three 30-second
    # steps, so the same code could open a second grant inside that span, and nothing limited the attempts of a stolen admin session.
    # Both live in the shared store (every worker sees them); without it no frame-wide grant is issued (fail closed).
    r = await _presence_store()
    if r is None:
        raise AuditRefusal(503, "presence_unchecked", "this registry cannot check that a code is used once right now: try again shortly",
                           {"Retry-After": "30"})
    fails_key = f"{PRESENCE_KEY}fail:{me.id}"
    fails = int(await r.get(fails_key) or 0)
    if fails >= presence_max_fails():
        wait = max(int(await r.ttl(fails_key) or 0), 1)
        raise AuditRefusal(429, "presence_locked", f"too many wrong codes: a frame-wide grant can be issued again in {wait // 60 + 1} minutes",
                           {"Retry-After": str(wait)})
    code = str(body.get("totp_code") or "").strip()
    if not liability.verify_totp_for_dev(me, code):
        if int(await r.incr(fails_key)) == 1:
            await r.expire(fails_key, PRESENCE_LOCK_SECONDS)
        raise AuditRefusal(403, "presence_failed", "the two-factor code did not verify: no grant was issued")
    used_key = f"{PRESENCE_KEY}used:{me.id}:{hashlib.sha256(code.encode()).hexdigest()}"
    if not await r.set(used_key, "1", nx=True, ex=PRESENCE_USED_SECONDS):
        raise AuditRefusal(403, "presence_replayed", "this code was used already: wait for the next one (a code proves presence once)")
    await r.delete(fails_key)
    return "totp"


async def _presence_store() -> Any:
    from agentvault_registry.background_tasks.leader import get_redis
    try:
        return await get_redis()
    except Exception:  # noqa: BLE001 — an unreachable store is no store: the caller refuses
        return None


def presence_max_fails() -> int:
    try:
        return max(1, min(20, int(os.getenv("AUDIT_PRESENCE_MAX_FAILS", "5") or 5)))
    except ValueError:
        return 5


class Remote(tuple):
    """What _remote_grantee answers: (the peer's own name, its trust domain, the id there), exactly as before, and `.peer`, the peer row it was
    read from (None when a caller built it without one)."""

    def __new__(cls, name: str, trust_domain: Optional[str], ident: str, peer: Any = None):
        self = super().__new__(cls, (name, trust_domain, ident))
        self.peer = peer
        return self


def _is_partner_peer(peer: Any) -> bool:
    from .federation_licence import PARTNER, is_partner_verdict
    return (str(getattr(peer, "peer_type", "") or "").lower() == PARTNER) or is_partner_verdict(getattr(peer, "licence_state", None))


async def _td_holds_partner_row(db: Any, trust_domain: Any) -> bool:
    """V0686 86-AG: does an ACTIVE peer row of this trust domain (any row type) stand as a frame of a partner root (typed partner, or a partner or
    draining verdict)? The edge's fence is by trust domain, so a row of that domain is the partner's too."""
    from sqlalchemy import select
    from agentvault_registry import models
    from .federation_licence import normalize_trust_domain
    td = normalize_trust_domain(trust_domain)
    if not td:
        return False
    rows = (await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.status == "ACTIVE",
                                                               models.PeerRegistry.trust_domain.isnot(None)))).scalars().all()
    return any(normalize_trust_domain(r.trust_domain) == td and _is_partner_peer(r) for r in rows)


def _partner_refusal(peer: Any, scope: Optional[str]) -> Optional[AuditRefusal]:
    """V0686 86-AG: why an auditor homed on a frame of a partner root may not be given a grant of `scope` now (None: they may). The audit switch
    must be `on`; the row must be the partner's own row (typed partner, with a trust domain on record) and read `partner`; a draining treaty
    opens no new grant; and the two frame-wide scopes stay closed to an auditor of another network."""
    from . import treaty_acts as ta
    name = getattr(peer, "name", "")
    mode = ta.mode(ta.AUDIT_GRANTS)
    if mode == ta.CLOSING:
        return AuditRefusal(403, "partner_root", f"{name} is a frame of a partner root, and audit access for auditors of another network is "
                                                 "closing on this registry: it opens no new grant, and the ones open read on until they end")
    if mode != ta.ON:
        return AuditRefusal(403, "partner_root", f"{name} is a frame of a partner root: an audit grant does not cross roots")
    from .federation_licence import PARTNER
    state = ta.state_of_verdict(getattr(peer, "licence_state", None))
    if str(getattr(peer, "peer_type", "") or "").lower() != PARTNER or state is None:
        return AuditRefusal(403, "partner_root", f"{name} is a frame of a partner root: an audit grant does not cross roots")
    if not getattr(peer, "trust_domain", None):
        return AuditRefusal(403, "partner_root", f"{name} is a frame of a partner root with no trust domain on record here: an audit grant "
                                                 "does not cross roots")
    if state == ta.DRAINING:
        return AuditRefusal(403, "treaty_draining", f"the treaty with {name}'s network is draining: it opens no new audit grant, and the ones "
                                                    "open read on until they end")
    if scope in FRAME_SCOPES:
        return AuditRefusal(403, "partner_frame_scope", f"a frame-wide audit grant ({scope}) goes to an auditor of this network only: an "
                                                        f"auditor of another network ({name}) reads a person's own account or an organization")
    return None


async def _remote_grantee(db: Any, body: Dict[str, Any], scope: Optional[str] = None) -> Optional[Tuple[str, Optional[str], str]]:
    """V0671 71-A3: an auditor on another registry, named by that registry and their id there: (the peer's own name, its trust domain, the id).
    The registry must be an ACTIVE peer whose licence verdict is not refused; their reads arrive over the passport lane with their home's card.
    V0686 86-AG: a home that is a frame of a partner root is accepted only under the audit switch and the treaty's state (_partner_refusal)."""
    from .federation_licence import REFUSED_STATES
    reg = str(body.get("grantee_remote_registry") or "").strip()
    ident = _text(body.get("grantee_remote_identity"), 255)
    if not reg and not ident:
        return None
    if not (reg and ident):
        raise AuditRefusal(422, "remote_grantee", "an auditor on another registry is named by that registry and their id there")
    # V0681 80-PP: a person names the auditor's registry as it names itself (its card), so 'Rosa Regulator' is EU's ACTIVE row
    # 'rosa'; an ACTIVE row of that very name still comes first, and an inactive one is never the peer
    from .peer_identity import peer_for_name
    peer = await peer_for_name(db, reg)
    if peer is None:
        raise AuditRefusal(404, "no_peer", f"{reg} is not an active peer of this registry")
    if str(getattr(peer, "licence_state", "") or "") in REFUSED_STATES:
        raise AuditRefusal(403, "licence_refused", f"{peer.name}'s federation licence is {peer.licence_state}")
    # V0685 85-B1: an auditor's home that is a frame of a partner root: an audit grant does not cross roots, unless the treaty's audit act is on.
    # V0686 86-AG: also a row of a trust domain that holds a partner row (an operator or discovered row of the partner's frame): the edge fences by
    # trust domain, so a grant to it would read there with no stamp and any scope
    if _is_partner_peer(peer) or await _td_holds_partner_row(db, getattr(peer, "trust_domain", None)):
        refusal = _partner_refusal(peer, scope)
        if refusal is not None:
            raise refusal
    return Remote(str(peer.name), (getattr(peer, "trust_domain", None) or None), ident, peer)


async def _resolve_grantee(db: Any, body: Dict[str, Any]) -> Any:
    from sqlalchemy import func, select
    from agentvault_registry import models
    if body.get("grantee_developer_id") not in (None, ""):
        try:
            return await _developer(db, int(body["grantee_developer_id"]))
        except (TypeError, ValueError):
            return None
    handle = str(body.get("grantee_handle") or "").strip().lstrip("@").lower()
    if not handle or not hasattr(models.Developer, "handle"):
        return None
    return (await db.execute(select(models.Developer).where(func.lower(models.Developer.handle) == handle))).scalar_one_or_none()


async def list_for(db: Any, actor: Any) -> Dict[str, Any]:
    from sqlalchemy import or_, select
    from agentvault_registry import models
    _require_enabled()
    org_ids = [r[0] for r in (await db.execute(select(models.OrganizationMember.organization_id).where(
        models.OrganizationMember.developer_id == actor.id, models.OrganizationMember.is_active.is_(True),
        models.OrganizationMember.role.in_(ORG_AUDITED_ROLES)))).all()]
    conds = [(models.AuditGrant.scope_kind == "developer") & (models.AuditGrant.scope_ref == str(actor.id))]
    if org_ids:
        conds.append((models.AuditGrant.scope_kind == "organization") & (models.AuditGrant.scope_ref.in_([str(o) for o in org_ids])))
    if holds_platform(await _developer(db, actor.id)):
        conds.append(models.AuditGrant.scope_kind.in_(FRAME_SCOPES))
    now = _now()
    about = (await db.execute(select(models.AuditGrant).where(or_(*conds)).order_by(models.AuditGrant.created_at.desc()).limit(200))).scalars().all()
    held = (await db.execute(select(models.AuditGrant).where(models.AuditGrant.grantee_developer_id == actor.id)
                             .order_by(models.AuditGrant.created_at.desc()).limit(200))).scalars().all()
    about_out, held_out = [public(g, now) for g in about], [public(g, now) for g in held]
    await _with_names(db, about_out + held_out)
    return {"about_me": about_out, "held": held_out, "partner_homes": await partner_homes(db)}


async def partner_homes(db: Any) -> List[Dict[str, Any]]:
    """V0686 86-AG: the registries this one holds as frames of a partner root (another network), for the grant form, which says before a grant
    is given that the auditor's home belongs to another network and names it: [{name, other_network, open}], one entry for the row's name and one
    for the name its card gives itself when that differs (a person types either; peer_identity resolves both). `other_network` is the partner
    root; `open` is whether a NEW grant to an auditor homed there would be accepted now (the same test the issue makes: _partner_refusal). Never
    raises: a form without the list says nothing about other networks, and the server refuses all the same."""
    try:
        from sqlalchemy import select
        from agentvault_registry import models
        from . import federation_licence as fl
        from .peer_identity import card_registry_name
        roots = await fl.partner_root_domains(db)
        if not roots:
            return []
        rows = (await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.status == "ACTIVE")
                                 .order_by(models.PeerRegistry.name))).scalars().all()
        out: List[Dict[str, Any]] = []
        ours = {str(r.name).casefold() for r in rows if not _is_partner_peer(r)}       # a partner's card may call itself what one of ours is called
        for row in rows:
            if not _is_partner_peer(row):
                continue
            home = fl.normalize_trust_domain(getattr(row, "partner_root", None) or "") or fl.partner_root_of_card(
                getattr(row, "cached_registry_card", None), roots)
            home = fl.normalize_trust_domain(home or "")
            if not home:
                continue
            is_open = _partner_refusal(row, "developer") is None
            names = [str(row.name)]
            card_name = card_registry_name(getattr(row, "cached_registry_card", None))
            if card_name and card_name.casefold() not in {n.casefold() for n in names} | ours:
                names.append(card_name)
            out.extend({"name": n, "other_network": home, "open": is_open} for n in names)
        return out
    except Exception:  # noqa: BLE001 - the list is a courtesy of the form
        logger.warning("[AUDIT] the registries of other networks could not be listed for the grant form", exc_info=True)
        return []


def _public_name(*candidates: Any) -> Optional[str]:
    """The first non-empty candidate that is not an e-mail address (an address never leaves in an answer, and a name typed as one is not a
    name)."""
    for c in candidates:
        v = (c or "").strip() if isinstance(c, str) else ""
        if v and "@" not in v:
            return v
    return None


async def _with_names(db: Any, rows: List[Dict[str, Any]]) -> None:
    """V0681 80-F2: each listed grant names who granted it (`granted_by_name`: the account's display name, else the name on it) and what it
    covers (`scope_name`: the organization, or the audited account), so a grant never reads as "from developer #5003". None where nobody is
    named. Two reads for the whole list; `public()` itself is unchanged."""
    from sqlalchemy import select
    from agentvault_registry import models
    dev_ids = {int(r["granted_by_developer_id"]) for r in rows if r.get("granted_by_developer_id") is not None}
    dev_ids |= {int(r["scope_ref"]) for r in rows if r.get("scope_kind") == "developer" and str(r.get("scope_ref") or "").isdigit()}
    org_ids = {str(r["scope_ref"]) for r in rows if r.get("scope_kind") == "organization" and r.get("scope_ref")}
    devs: Dict[int, str] = {}
    if dev_ids:
        for i, display, name in (await db.execute(select(models.Developer.id, models.Developer.display_name, models.Developer.name)
                                                  .where(models.Developer.id.in_(sorted(dev_ids))))).all():
            named = _public_name(display, name)
            if named:
                devs[int(i)] = named
    orgs: Dict[str, str] = {}
    if org_ids:
        for i, name in (await db.execute(select(models.Organization.id, models.Organization.name)
                                         .where(models.Organization.id.in_(sorted(org_ids))))).all():
            named = _public_name(name)
            if named:
                orgs[str(i)] = named
    for r in rows:
        by = r.get("granted_by_developer_id")
        r["granted_by_name"] = devs.get(int(by)) if by is not None else None
        kind, ref = r.get("scope_kind"), str(r.get("scope_ref") or "")
        r["scope_name"] = orgs.get(ref) if kind == "organization" else devs.get(int(ref)) if kind == "developer" and ref.isdigit() else None


def answer_digest(answer: Any) -> str:
    """V0671 71-A6: sha256 of an answer as its reader receives it: FastAPI's JSON encoding of it, then the attestation bundle's canonical form
    (sorted keys, tight separators, JSON's ASCII escaping). A reader recomputes it from the body it parsed (theprotocol-sdk's audit evidence
    check does)."""
    from fastapi.encoders import jsonable_encoder
    return hashlib.sha256(json.dumps(jsonable_encoder(answer), sort_keys=True, separators=(",", ":"))
                          .encode("utf-8")).hexdigest()


async def reads_of(db: Any, grant_id: str, limit: int = 500) -> List[Dict[str, Any]]:
    from sqlalchemy import select
    from agentvault_registry import models
    rows = (await db.execute(select(models.AuditGrantRead).where(models.AuditGrantRead.grant_id == grant_id)
                             .order_by(models.AuditGrantRead.read_at.desc(), models.AuditGrantRead.id.desc()).limit(limit))).scalars().all()
    return [{"read_name": r.read_name, "endpoint": r.endpoint, "params_sha256": r.params_sha256, "question": getattr(r, "question", None),
             "rows_returned": r.rows_returned,
             "reader_developer_id": r.reader_developer_id, "reader_remote": getattr(r, "reader_remote", None),
             "answer_sha256": getattr(r, "answer_sha256", None), "read_at": _iso(r.read_at), **_read_treaty(r)}
            for r in rows]


def _read_treaty(read: Any) -> Dict[str, Any]:
    """V0686 86-AG: the treaty a read ran under (`cross_root`, and `other_network`: the partner root), only on a read under a grant to an auditor of
    another network: no key at all on any other read."""
    stamp = getattr(read, "cross_root", None)
    if not isinstance(stamp, dict) or not stamp:
        return {}
    return {"cross_root": dict(stamp), "other_network": str(stamp.get("home_root") or "")}


async def detail(db: Any, actor: Any, grant_id: str) -> Dict[str, Any]:
    _require_enabled()
    grant = await _grant(db, grant_id)
    if grant is None or not (grant.grantee_developer_id == actor.id or await _audited_side(db, grant, actor.id)):
        raise AuditRefusal(404, "not_found", NOT_FOUND)       # a grant's existence is not disclosed to anyone else
    return {**public(grant), "reads": await reads_of(db, grant.id)}


async def revoke(db: Any, actor: Any, grant_id: str, reason: Any) -> Dict[str, Any]:
    _require_enabled()
    grant = await _grant(db, grant_id)
    audited = grant is not None and await _audited_side(db, grant, actor.id)
    if grant is None or not (audited or grant.grantee_developer_id == actor.id):
        raise AuditRefusal(404, "not_found", NOT_FOUND)
    # V0686 86-AG: read again under the row's lock: a sever (or another person) that revoked it first is seen, and its time, its reason and its
    # notice are not written over
    await db.refresh(grant, with_for_update=True)
    if grant.revoked_at is not None:
        raise AuditRefusal(409, "already_revoked", "this grant was revoked already")
    grant.revoked_at = _now()
    grant.revoked_by_developer_id = int(actor.id)
    grant.revoke_reason = _text(reason, REASON_MAX) or ("returned by the grantee" if not audited else "revoked")
    await db.commit()
    await db.refresh(grant)
    if grant.scope_kind == "organization":
        await _tell_org_members_ended(db, grant, actor, withdrawn=audited)      # V0674 74-GN: every active member, in place of the owners-and-admins notice
    elif not audited:
        _notice("audit.grant_issued", await _audited_people(db, grant), title="An audit grant was returned",
                message="The grantee ended its read access.")
    return public(grant)


# ---- the read path -------------------------------------------------------------------------------------------------------

async def _issuer_still_holds(db: Any, grant: Any) -> Any:
    """The issuer's authority re-derived now: a developer scope's own developer, an organization scope's issuer while it is still an owner."""
    issuer = await _developer(db, grant.granted_by_developer_id)
    if issuer is None or getattr(issuer, "deleted_at", None) is not None:
        return None
    if grant.scope_kind == "developer":
        return issuer if str(issuer.id) == str(grant.scope_ref) else None
    if grant.scope_kind == "organization":
        return issuer if await _org_role(db, grant.scope_ref, issuer.id) in ORG_ISSUING_ROLES else None
    if grant.scope_kind in FRAME_SCOPES:
        return issuer if holds_platform(issuer) else None
    return None


async def _reads_last_hour(db: Any, grant_id: str) -> int:
    from sqlalchemy import func, select
    from agentvault_registry import models
    since = _now() - dt.timedelta(hours=1)
    return int((await db.execute(select(func.count(models.AuditGrantRead.id)).where(
        models.AuditGrantRead.grant_id == grant_id, models.AuditGrantRead.read_at >= since))).scalar() or 0)


async def _log_read(db: Any, grant: Any, read_name: str, endpoint: str, params: Dict[str, Any], rows: int, reader_id: Optional[int],
                    reader_remote: Optional[str] = None, answer_sha256: Optional[str] = None, now: Optional[dt.datetime] = None) -> None:
    """One read's row: `params` is the checked question (V0683 83-GR), kept as asked beside its fingerprint (none for a read that takes none)."""
    from agentvault_registry import models
    now = now or _now()
    db.add(models.AuditGrantRead(grant_id=grant.id, read_name=read_name, endpoint=endpoint[:300], params_sha256=params_digest(params),
                                 question=dict(params) if params else None,
                                 rows_returned=int(rows), reader_developer_id=int(reader_id) if reader_id is not None else None,
                                 reader_remote=reader_remote[:255] if reader_remote else None, answer_sha256=answer_sha256, read_at=now,
                                 cross_root=dict(grant.cross_root) if isinstance(getattr(grant, "cross_root", None), dict) else None))
    grant.read_count = int(grant.read_count or 0) + 1
    grant.last_read_at = now
    await db.commit()


async def _same_home(db: Any, grant: Any, home: str, verified: Optional[Dict[str, Any]]) -> bool:
    """V0673 73-F3: is the home a relayed read arrived from the home the grant names? By the home's VERIFIED trust domain (the presenter's
    SVID, its card checked against that row's keys: code_passport.bind_home), never by a display name, and only between FRAMES: the rule is
    code_passport.same_home, one copy for the audit and code lanes since V0674 74-PB (session-lead's review, work room seq 983). A grant
    stored without its home's trust domain is matched once by its row's name, then completed with the verified trust domain (saved with the
    read's row)."""
    from sqlalchemy import select
    from agentvault_registry import models
    from .code_passport import plain_trust_domain, same_home

    td = plain_trust_domain((verified or {}).get("trust_domain"))
    if (verified and td and not plain_trust_domain(grant.grantee_remote_trust_domain)
            and str(grant.grantee_remote_registry or "").casefold() == str(home or "").casefold()):
        grant.grantee_remote_trust_domain = td

    async def row_type(name: str) -> Optional[str]:
        return (await db.execute(select(models.PeerRegistry.peer_type).where(models.PeerRegistry.name == name))).scalar_one_or_none()
    return await same_home(verified, home, grant.grantee_remote_registry, grant.grantee_remote_trust_domain, row_type)


def policy_input(grant: Any, read_name: str, *, grant_live: bool, is_grantee: bool, in_scope: bool, issuer_holds: bool,
                 params: Optional[Dict[str, Any]], question: Optional[Dict[str, Any]], valid: bool) -> Dict[str, Any]:
    """The facts the policy service judges a read on (identity-fabric/policies/agentvault_audit.rego): the grant's, and since V0683 83-GR the
    read's own and its question's (services/audit_ledger.policy_facts)."""
    from agentvault_registry.services import audit_ledger
    return {"grant_live": grant_live, "is_grantee": is_grantee, "read_in_scope": in_scope, "issuer_holds": issuer_holds, "method": "GET",
            "scope_kind": grant.scope_kind, "read_name": read_name, **audit_ledger.policy_facts(read_name, params, question, valid)}


def _finished(grant_id: str, read_name: str, served_at: str, result: Any) -> Tuple[Dict[str, Any], str, int]:
    """(the answer as it goes out, withheld of what never leaves; its digest; its row count)."""
    data = withheld(result)
    answer = {"grant_id": grant_id, "read": read_name, "served_at": served_at, "data": data}
    return answer, answer_digest(answer), count_rows(data)


async def serve_read(db: Any, actor: Any, grant_id: str, read_name: str, *, endpoint: str, params: Optional[Dict[str, Any]] = None,
                     remote: Optional[Tuple[str, str]] = None, remote_home: Optional[Dict[str, Any]] = None) -> Any:
    """One read under a grant: every check, then the answer withheld of what never leaves, then its row in the read log, then the answer.
    `actor` is a developer of this registry; or `remote` = (their home registry, their id there) for a read relayed over the passport lane
    (V0671 71-A3, services/audit_passport.py), whose card the caller has verified and bound to its presenting home."""
    from agentvault_registry.opa_shadow import shadow_check
    _require_enabled()
    params = dict(params or {})
    grant = await _grant(db, grant_id)
    if remote is not None:
        home, ref = remote
        is_grantee = (grant is not None and grant.grantee_remote_identity is not None
                      and str(grant.grantee_remote_identity) == str(ref)
                      and await _same_home(db, grant, home, remote_home))
        reader_id, reader_remote = None, f"{ref}@{home}"
    else:
        is_grantee = grant is not None and grant.grantee_developer_id is not None and int(grant.grantee_developer_id) == int(actor.id)
        reader_id, reader_remote = int(actor.id), None
    if grant is None or not is_grantee:
        raise AuditRefusal(404, "not_found", NOT_FOUND)
    now = _now()
    grant_live = live(grant, now)
    available = reads_for(grant.scope_kind, getattr(grant, "reads_version", None))
    in_scope = read_name in available
    issuer = await _issuer_still_holds(db, grant) if grant_live else None
    # V0683 83-GR: the read's question, checked before anything is read; the policy service judges the same clamp beside Python
    from agentvault_registry.services import audit_ledger
    question: Dict[str, Any] = {}
    asked_wrong: Optional[AuditRefusal] = None
    if in_scope:
        try:
            question = audit_ledger.validate(read_name, params, now)
        except AuditRefusal as e:
            asked_wrong = e
    python_allow = bool(grant_live and in_scope and is_grantee and issuer is not None and asked_wrong is None)
    allow = await shadow_check("agentvault/audit/allow", policy_input(
        grant, read_name, grant_live=grant_live, is_grantee=is_grantee, in_scope=in_scope, issuer_holds=issuer is not None,
        params=params, question=question, valid=asked_wrong is None), python_allow, label="audit_grant")
    if not grant_live:
        raise AuditRefusal(403, state_of(grant, now), f"this grant is {state_of(grant, now)}")
    if remote is not None:
        await _partner_presenter_refusal(db, grant, remote_home)       # V0686 86-AG: before anything is read
    if not in_scope:
        raise AuditRefusal(403, "out_of_scope", f"this {grant.scope_kind} grant reads only: {', '.join(available)}")
    if issuer is None:
        raise AuditRefusal(403, "issuer_lapsed", "the authority that issued this grant no longer holds: it grants nothing")
    if asked_wrong is not None:
        raise asked_wrong
    if not allow:
        raise AuditRefusal(403, "policy", "refused by the frame's policy")
    if await _reads_last_hour(db, grant.id) >= int(grant.rate_per_hour or default_rate_per_hour()):
        raise AuditRefusal(429, "rate", f"this grant reads at most {grant.rate_per_hour} times an hour", {"Retry-After": "300"})
    fn = available[read_name][0]
    result = await (fn(db, grant, issuer, question) if read_name in audit_ledger.QUESTIONS else fn(db, grant, issuer))
    previous = _aware(grant.last_read_at)
    # V0671 71-A6: the answer is whole before its row is written, and the row records its digest (the evidence manifest signs it).
    # V0691 90-SM C8: all of it is plain work over the whole answer, so it runs beside the worker's event loop, not on it
    answer, digest, rows = await asyncio.to_thread(_finished, grant.id, read_name, now.isoformat(), result)
    try:
        await _log_read(db, grant, read_name, endpoint, question, rows, reader_id, reader_remote,
                        answer_sha256=digest, now=now)
    except Exception as e:  # noqa: BLE001 — a read that cannot be logged is not served
        logger.warning("[AUDIT] read of grant %s not logged, so not served: %s", grant.id, type(e).__name__)
        _observe_read_logged(grant.id, digest, False)
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise AuditRefusal(503, "read_not_logged", "this read could not be written to the grant's read log, so it is not served",
                           {"Retry-After": "30"})
    _observe_read_logged(grant.id, digest, True)
    if previous is None or previous.date() != now.date():
        _notice("audit.grant_read", await _audited_people(db, grant), title="Your audit grant was read",
                message=f"First read today under a {grant.scope_kind} grant ({read_name}).")
    return answer


async def _partner_presenter_refusal(db: Any, grant: Any, remote_home: Optional[Dict[str, Any]]) -> None:
    """V0686 86-AG: a read presented by a frame of a partner root (its row typed partner, or its trust domain held by a partner row) is served only
    under a grant issued for such an auditor: one with the cross-root stamp, not frame-wide, whose treaty still serves (active, or draining and
    before its sunset: the opt-in row's own state, not the verdict the next licence cycle copies onto the peer rows). The audit lane opens to the
    partner's trust domain at the edge; this is the grant's own side of the same fence."""
    from .federation_licence import PARTNER, newest_opt_ins, normalize_trust_domain, treaty_state_of, TREATY_ACTIVE, TREATY_DRAINING, DRAIN_SUNSET_DEFAULT_SECONDS
    td = normalize_trust_domain((remote_home or {}).get("trust_domain"))
    if not (str((remote_home or {}).get("peer_type") or "").lower() == PARTNER or (td and await _td_holds_partner_row(db, td))):
        return
    stamp = getattr(grant, "cross_root", None)
    if not isinstance(stamp, dict) or not stamp or grant.scope_kind in FRAME_SCOPES:
        raise AuditRefusal(403, "partner_root", "an auditor of another network reads only under a grant issued to an auditor of another network, "
                                                "and this grant was not")
    row = (await newest_opt_ins(db)).get(normalize_trust_domain(stamp.get("home_root")))
    state = treaty_state_of(row)
    served = state == TREATY_ACTIVE
    if state == TREATY_DRAINING:
        began = _aware(getattr(row, "drain_started_at", None))
        sunset = getattr(row, "drain_sunset_seconds", None)
        sunset = DRAIN_SUNSET_DEFAULT_SECONDS if sunset is None else max(0, int(sunset))
        served = began is not None and _now() < began + dt.timedelta(seconds=sunset)
    if not served:
        raise AuditRefusal(403, "treaty_ended", "the treaty this grant runs under no longer serves reads")


def _observe_read_logged(grant_id: str, digest: str, served: bool) -> None:
    """V0677 77-OI O5, in shadow: an audit-grant read is answered only after its log row exists. The row is read back from the read log on a
    session of its own, after the commit; detached and never binding."""
    try:
        from agentvault_registry import opa_invariants as _oi
        _oi.observe_invariant_later("agentvault/invariants/audit_read_logged_ok", _oi.audit_read_input(grant_id, digest), served, "audit.read")
    except Exception:  # noqa: BLE001
        pass


def _notice(type_key: str, developer_ids: List[int], *, title: str, message: str) -> None:
    """In-app and as the person's preferences say (the notification catalog's types audit.*); never in the caller's way."""
    if not developer_ids:
        return
    try:
        from agentvault_registry.background_tasks import push_notify
        push_notify.spawn_notice(push_notify.notify(type_key, developer_ids, title=title, message=message, tags="eyes",
                                                    click="/ui/#/settings?tab=audit"))
    except Exception:  # noqa: BLE001
        logger.debug("[AUDIT] notice %s not sent", type_key, exc_info=True)
