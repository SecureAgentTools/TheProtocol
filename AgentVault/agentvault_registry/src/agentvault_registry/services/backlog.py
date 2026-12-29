"""V0677 77-B1 (order gwo_4dc3de3b1963d721b364bffb; sessionlogs2026/DESIGN_2026-11-25_BACKLOG_TAB.md, design 4, part B1): the backlog, part 1.

One backlog for the protocol and one for each organization (and, where it has several, one of its release lines). A backlog item is its own
object, never a Guild order: it costs nothing and locks nothing until it is scheduled (part B2), it takes no bid and it shows on no board,
here or on another frame, since every board reads the Guild's own orders and an item lives in backlog_items.

THE ITEM (backlog_items, migration 0284): its scope (protocol, or one organization and its line); the title, the problem, what proves it done
(in words, and optionally a test of design 1, theprotocol.acceptance/1, or a published work type's template version), the paths it would
touch, its kind and size, a suggested bounty as a plain number (no unit; nothing is locked); its state (proposed, accepted, scheduled, in_work,
done, or dropped with a reason); its links: its order once scheduled and its code change once proposed (both written by part B2), and the
release that carried it.

WHO ACTS: a person whose account is linked to the code host, the link active (services/repo_accounts: a member's repo_accounts row, a passport
contributor's contributor_repo_accounts row, one reader for both). No link answers 403 with the sentence; a paused link reads and does not
act; a closed one does neither. A passport contributor (services/code_passport) acts through its home's relay, as for a code change, and
proposes for the protocol (an organization's backlog takes its members' items).
WHO DECIDES (accept, drop, mark security-sensitive, record the release that carried it): for the protocol, the maintainer
(CODE_CHANGES_MAINTAINER) and the platform's administrators (admin_platform on the request's credential); for an organization, its line's
deciders (services/code_distributions.deciders: the owners, the admins and the line's deciding team's leads, in good standing), its owners
and admins when the item names no line. A contributor from another registry never decides.
WHO SEES: the protocol's backlog is public; an organization's is its members' alone (a guest reads, and neither proposes nor offers work); an
item marked security-sensitive is seen only by its deciders until the release that carried its fix is recorded (the decisions, org room
seq 7073): the person who proposed it sees it no more either. The mark is raised by its proposer or a decider and is lifted only by that
release.
WHERE: on the registry that governs code (services/code_authority), as code changes and release lines are; elsewhere every act is refused
with the sentence naming that registry, and a read answers with it.
THE TREASURY that pays for protocol-scope items is a named setting, CODE_BACKLOG_TREASURY_ORGANIZATION_ID (today the Sessions organization),
never guessed: read and stated here, used from part B2.
THE SWITCH, CODE_BACKLOG_ENABLED: off unless set. Off, every route answers 403 with the switch's sentence and is left out of the schema, and
the passport's acts refuse with the same sentence.

WHAT IT MUST NEVER DO (the design's list): lock or move a unit for an item that is not scheduled (nothing here moves one, or calls out of the
process); let an item take a bid or show on a board; schedule past an organization's spend check or procurement limit (part B2's); pay a
bounty to the party that posted it (part B2's); show an organization's backlog to someone who is not its member.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import logging
import os
import re
import secrets
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

logger = logging.getLogger(__name__)

SWITCH = "CODE_BACKLOG_ENABLED"
TREASURY_SETTING = "CODE_BACKLOG_TREASURY_ORGANIZATION_ID"
SCOPES = ("protocol", "organization")
STATES = ("proposed", "accepted", "scheduled", "in_work", "done", "dropped")
KINDS = ("code", "test", "docs", "design", "ops", "research")
SIZES = ("S", "M", "L")
HAND_STATES = ("proposed", "accepted", "scheduled")          # a hand is raised on an item still to be taken
OPEN_ORDER_STATES = ("scheduled", "in_work")                 # an order holds the item's bounty (part B2)
PROPOSING_ROLES = ("owner", "admin", "member")               # code_distributions.ORG_PROPOSING_ROLES: a guest reads
PASSPORT_ACTS = ("backlog_read", "backlog_propose", "backlog_hand")
MAX_TITLE, MAX_PROBLEM, MAX_PROOF, MAX_REASON, MAX_RELEASE = 200, 6000, 4000, 500, 64
MAX_PATHS = 50
MAX_BOUNTY, BOUNTY_PLACES = Decimal("1000000"), 6
PAGE_DEFAULT, PAGE_MAX = 50, 200
ID = re.compile(r"^bli_[0-9a-f]{24}$")
RELEASE_NAME = re.compile(r"^V[0-9]{4}(_[a-z][a-z0-9-]{1,39})?$")
LINE_SLUG = re.compile(r"^[a-z][a-z0-9-]{1,39}$")
TEMPLATE_VERSION = re.compile(r"^ctpv_[0-9A-Za-z_-]{4,43}$")

SWITCHED_OFF = "the backlog is switched off on this registry (CODE_BACKLOG_ENABLED)"
NO_LINK = ("The backlog opens once your account is linked to the code host: press Link repository account on the Code changes page.")
NOT_OPEN_HERE = "Repository accounts are not open on this registry, so nothing can be linked here."
PAUSED = "your repository account is paused: you read the backlog, and act on it again once the account is active"
CLOSED = "your repository account is closed: the backlog's acts are over for it"
NOT_FOUND = "no backlog item with that id"
NO_ORGANIZATION = "no organization with that id"
NOT_DECIDER = {
    "protocol": "the protocol's backlog is decided by the maintainer and the platform's administrators",
    "organization": "an organization's backlog is decided by its owners, its admins and the leads of the item's line",
}
FILTERS = ("scope", "organization_id", "kind", "size", "state", "path")
_FIELDS = ("scope", "organization_id", "code_distribution", "title", "problem", "proof", "proof_test", "paths", "kind", "size",
           "suggested_bounty", "security_sensitive")
_LIGHT = ("id", "scope", "organization_id", "code_distribution_id", "kind", "size", "state", "security_sensitive", "released_in",
          "paths", "created_at")


class BacklogRefusal(Exception):
    def __init__(self, status: int, code: str, sentence: str) -> None:
        super().__init__(sentence)
        self.status, self.code, self.sentence = status, code, sentence

    def body(self) -> Dict[str, str]:
        return {"code": self.code, "detail": self.sentence}


def enabled() -> bool:
    """CODE_BACKLOG_ENABLED; off unless set."""
    return (os.getenv(SWITCH) or "").strip().lower() in ("1", "true", "yes", "on")


def require_enabled() -> None:
    if not enabled():
        raise BacklogRefusal(403, "switched_off", SWITCHED_OFF)


def treasury_organization_id() -> Optional[str]:
    """The organization whose treasury pays for protocol-scope items (part B2): named by the setting, else nobody (never guessed)."""
    return (os.getenv(TREASURY_SETTING) or "").strip() or None


def new_item_id() -> str:
    return "bli_" + secrets.token_hex(12)


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


# ── the gate ───────────────────────────────────────────────────────────────────────────────────────────────────────────────

def link_refusal(link: Optional[Mapping[str, Any]], *, to_act: bool) -> Optional[BacklogRefusal]:
    """THE GATE, one rule for a member and a passport contributor: what a person's link to the code host lets them do here. No link: 403
    with the sentence (and why linking itself is not possible, where it is not open). Closed: 403. Paused: reads, does not act. Only an
    active link acts; a state this rule does not know is read as paused, never as active."""
    if not link:
        from . import repo_accounts
        return BacklogRefusal(403, "repo_account_required", NO_LINK if repo_accounts.enabled() else f"{NO_LINK} {NOT_OPEN_HERE}")
    state = link.get("state")
    if state == "closed":
        return BacklogRefusal(403, "repo_account_closed", CLOSED)
    if state == "active":
        return None
    return BacklogRefusal(403, "repo_account_paused", PAUSED) if to_act else None


async def _link(db: Any, key: int) -> Optional[Dict[str, Any]]:
    """The person's code host account: a developer id reads repo_accounts, a contributor's negative key contributor_repo_accounts."""
    from . import repo_accounts
    return await repo_accounts.DbStore(db).account(key)


# ── who sees, who decides ──────────────────────────────────────────────────────────────────────────────────────────────────

@dataclasses.dataclass(frozen=True)
class OrgFacts:
    """One organization the viewer is an active member of: the role, whether it decides the organization's items with no line (an owner
    or an admin in good standing), and the lines whose items it decides (code_distributions.deciders)."""
    role: str
    decides_all: bool = False
    decides_lines: FrozenSet[str] = frozenset()


@dataclasses.dataclass(frozen=True)
class Viewer:
    """Who reads or acts: the person's key (a developer id; a passport contributor's negative key; None signed out), whether it decides the
    protocol's items, and the organizations it belongs to."""
    key: Optional[int] = None
    protocol_decider: bool = False
    orgs: Mapping[str, OrgFacts] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass(frozen=True)
class Actor:
    """A person acting: a signed-in developer (key = its id), or a passport contributor from another registry (key = the negative of its
    code_contributors id, developer None) with its standing on this registry."""
    key: int
    developer: Any = None
    standing: str = "active"

    @property
    def contributor(self) -> bool:
        return self.key < 0


def decides(v: Viewer, it: Mapping[str, Any]) -> bool:
    """Whether the viewer decides this item: the protocol's deciders; or, inside an organization the viewer belongs to, its owners and
    admins (every item) and the deciders of the item's line."""
    if it.get("scope") == "protocol":
        return bool(v.protocol_decider)
    f = v.orgs.get(str(it.get("organization_id") or ""))
    if f is None:
        return False
    line = it.get("code_distribution_id")
    return f.decides_all or (line is not None and str(line) in f.decides_lines)


def sees(v: Viewer, it: Mapping[str, Any]) -> bool:
    """Whether the viewer sees this item at all (lists, counts, reads, hands): never-do 5 first, then the security-sensitive mark."""
    if it.get("scope") != "protocol" and str(it.get("organization_id") or "") not in v.orgs:
        return False
    if it.get("security_sensitive") and not it.get("released_in"):
        return decides(v, it)                  # its deciders alone, its proposer too sees it no more (the decisions, org room seq 7073)
    return True


def protocol_decider(developer: Any) -> bool:
    """The maintainer's account (CODE_CHANGES_MAINTAINER, the rule code changes read: services/code_changes.is_maintainer) or a platform
    administrator (require_admin_flag("admin_platform")'s rule read without refusing: security.admin_flag_credential), each on this
    request's credential: a key scoped below admin carries neither (the doctrine's §MCPSCOPE). The maintainer's authority is admin
    authority, so it asks what every admin check asks: no forced password change, and REQUIRE_ADMIN_2FA's second factor (D6-621)."""
    if developer is None:
        return False
    from ..security import admin_flag_credential, admin_second_factor_ok, api_key_grants_admin
    from .code_changes import is_maintainer
    if admin_flag_credential(developer, "admin_platform"):
        return True
    return (is_maintainer({"developer_id": getattr(developer, "id", None), "email": getattr(developer, "email", None)})
            and not bool(getattr(developer, "must_change_password", False)) and api_key_grants_admin()
            and admin_second_factor_ok(developer))


# ── the proposal ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def _text(body: Mapping[str, Any], key: str, limit: int, problems: List[str], *, one_line: bool = False) -> Optional[str]:
    v = body.get(key)
    if not isinstance(v, str) or not v.strip():
        problems.append(f"{key}: 1 to {limit} characters")
        return None
    v = " ".join(v.split()) if one_line else v.strip()
    if len(v) > limit:
        problems.append(f"{key}: 1 to {limit} characters")
        return None
    return v


def _bounty(v: Any, problems: List[str]) -> Optional[Decimal]:
    """A plain number above 0 and at most MAX_BOUNTY, with at most six decimals; no unit and nothing locked (part B2 takes it as the default
    of the order's bounty when the item is scheduled)."""
    if v is None:
        return None
    why = f"suggested_bounty: a plain number above 0 and at most {MAX_BOUNTY}, with at most {BOUNTY_PLACES} decimals"
    if isinstance(v, bool) or not isinstance(v, (int, float, str, Decimal)):
        problems.append(why)
        return None
    try:
        d = Decimal(str(v).strip())
    except (InvalidOperation, ValueError):
        problems.append(why)
        return None
    if not d.is_finite() or d <= 0 or d > MAX_BOUNTY or max(0, -d.as_tuple().exponent) > BOUNTY_PLACES:
        problems.append(why)
        return None
    n = d.normalize()
    return n.quantize(Decimal(1)) if n == n.to_integral_value() else n


def _proof_test(v: Any, problems: List[str]) -> Optional[Dict[str, Any]]:
    """What proves it done, as a machine can check it: a test of design 1 (an agreement, checked by services/acceptance.check_agreement,
    the rule an order's agreed test is held to; its binding is written by the registry when the item is scheduled) or a published work
    type's template version (its id; the version itself is read by the flow)."""
    if v is None:
        return None
    if not isinstance(v, dict) or len(v) != 1 or not set(v) <= {"agreement", "template_version_id"}:
        problems.append("proof_test: {agreement: a theprotocol.acceptance/1 document} or {template_version_id: a work type's template version}")
        return None
    if "template_version_id" in v:
        tid = v["template_version_id"]
        if not isinstance(tid, str) or not TEMPLATE_VERSION.match(tid):
            problems.append("proof_test: template_version_id names a template version (ctpv_...)")
            return None
        return {"template_version_id": tid}
    doc = v["agreement"]
    from . import acceptance
    from . import quantum_receipts as qr
    if not isinstance(doc, dict):
        problems.append("proof_test: the agreement is an object (theprotocol.acceptance/1)")
        return None
    if "binding" in doc:
        problems.append("proof_test: the agreement names no binding: the registry writes it when the item is scheduled and its order exists")
        return None
    found = acceptance.check_agreement(doc)
    if found:
        problems.append("proof_test: " + "; ".join(found))
        return None
    try:
        size = len(qr.canonical(doc))
    except ValueError as e:
        problems.append(f"proof_test: {e}")
        return None
    if size > acceptance.MAX_AGREEMENT_BYTES:
        problems.append(f"proof_test: the agreement is larger than {acceptance.MAX_AGREEMENT_BYTES} bytes")
        return None
    return {"agreement": doc}


def _paths(v: Any, problems: List[str]) -> List[str]:
    """The paths it would touch: at most MAX_PATHS, each named once, in the code change rail's shape (relative, forward slashes, no '..');
    no path is refused for being outside what a vote may change, since an item names work and a change is checked when it is proposed."""
    from .code_changes import MAX_PATH_LEN, _malformed
    if v is None:
        return []
    if not isinstance(v, list) or len(v) > MAX_PATHS:
        problems.append(f"paths: a list of at most {MAX_PATHS} paths")
        return []
    if len(set(map(str, v))) != len(v):
        problems.append("paths: a path is named twice")
        return []
    bad = [p for p in v if _malformed(p)]
    if bad:
        problems.append(f"paths: a malformed path {str(bad[0])[:80]!r} (relative, forward slashes, no '..', at most {MAX_PATH_LEN})")
        return []
    return list(v)


def check_proposal(body: Mapping[str, Any]) -> Dict[str, Any]:
    """What a proposal holds, each problem named at once (422 invalid); the normalized fields. The person's right to propose, the
    organization, its line and a template version are the flow's, which reads the database."""
    if not isinstance(body, Mapping):
        raise BacklogRefusal(422, "invalid", "a proposal is an object")
    problems: List[str] = []
    extra = sorted(str(k) for k in body if k not in _FIELDS)
    if extra:
        problems.append(f"unknown members: {', '.join(extra)}")
    scope = body.get("scope")
    if scope not in SCOPES:
        problems.append(f"scope: one of {', '.join(SCOPES)}")
    org = body.get("organization_id")
    if scope == "organization":
        if not isinstance(org, str) or not org.strip() or len(org) > 64:
            problems.append("organization_id: the organization the item is for")
    elif org is not None:
        problems.append("organization_id: only for the organization scope")
    line = body.get("code_distribution")
    if line is not None:
        if scope != "organization":
            problems.append("code_distribution: a release line names an organization's item")
        elif not isinstance(line, str) or not LINE_SLUG.match(line):
            problems.append("code_distribution: the slug of one of the organization's release lines")
    out = {
        "scope": scope, "organization_id": org.strip() if scope == "organization" and isinstance(org, str) else None,
        "code_distribution": line if isinstance(line, str) else None,
        "title": _text(body, "title", MAX_TITLE, problems, one_line=True),
        "problem": _text(body, "problem", MAX_PROBLEM, problems),
        "proof": _text(body, "proof", MAX_PROOF, problems),
        "proof_test": _proof_test(body.get("proof_test"), problems),
        "paths": _paths(body.get("paths"), problems),
        "kind": body.get("kind"), "size": body.get("size"),
        "suggested_bounty": _bounty(body.get("suggested_bounty"), problems),
        "security_sensitive": body.get("security_sensitive") if body.get("security_sensitive") is not None else False,
    }
    if out["kind"] not in KINDS:
        problems.append(f"kind: one of {', '.join(KINDS)}")
    if out["size"] not in SIZES:
        problems.append(f"size: one of {', '.join(SIZES)}")
    if not isinstance(out["security_sensitive"], bool):
        problems.append("security_sensitive: true or false")
    if problems:
        raise BacklogRefusal(422, "invalid", "; ".join(problems))
    return out


# ── filters and counts ─────────────────────────────────────────────────────────────────────────────────────────────────────

def check_filters(q: Mapping[str, Any]) -> Dict[str, Any]:
    """The filters a read takes (scope, organization_id, kind, size, state, path) and its page (limit, offset); a value outside the
    vocabulary is refused (422 filter), never read as no filter."""
    from .code_changes import _malformed
    out: Dict[str, Any] = {}
    org = q.get("organization_id")
    if org not in (None, ""):
        if not isinstance(org, str) or len(org) > 64:
            raise BacklogRefusal(422, "filter", "organization_id: an organization's id")
        out["organization_id"] = org
    for key, allowed in (("scope", SCOPES), ("kind", KINDS), ("size", SIZES), ("state", STATES)):
        v = q.get(key)
        if v in (None, ""):
            continue
        if v not in allowed:
            raise BacklogRefusal(422, "filter", f"{key}: one of {', '.join(allowed)}")
        out[key] = v
    p = q.get("path")
    if p not in (None, ""):
        p = str(p).rstrip("/")
        if not p or _malformed(p):
            raise BacklogRefusal(422, "filter", "path: a relative path, forward slashes, no '..'")
        out["path"] = p
    try:
        limit = PAGE_DEFAULT if q.get("limit") is None else int(q["limit"])
        offset = 0 if q.get("offset") is None else int(q["offset"])
    except (TypeError, ValueError):
        raise BacklogRefusal(422, "filter", f"limit: 1 to {PAGE_MAX}; offset: 0 or more") from None
    if not 1 <= limit <= PAGE_MAX or offset < 0:
        raise BacklogRefusal(422, "filter", f"limit: 1 to {PAGE_MAX}; offset: 0 or more")
    out["limit"], out["offset"] = limit, offset
    return out


def path_matches(paths: Iterable[Any], wanted: str) -> bool:
    """An item touches `wanted` when one of its paths is it, lies under it, or is a declared directory above it."""
    w = str(wanted).rstrip("/")
    for p in paths or []:
        q = str(p).rstrip("/")
        if q == w or q.startswith(w + "/") or w.startswith(q + "/"):
            return True
    return False


def matches(it: Mapping[str, Any], f: Mapping[str, Any]) -> bool:
    return (all(it.get(k) == f[k] for k in ("scope", "organization_id", "kind", "size", "state") if k in f)
            and ("path" not in f or path_matches(it.get("paths") or [], f["path"])))


def facet_counts(items: Iterable[Mapping[str, Any]]) -> Dict[str, Dict[str, int]]:
    """The count of each filter's every value over the items a reader sees in the scope read (not narrowed by the filters chosen, as Code
    changes counts its own): never an item hidden from the reader."""
    out = {"state": {s: 0 for s in STATES}, "kind": {k: 0 for k in KINDS}, "size": {s: 0 for s in SIZES}, "scope": {s: 0 for s in SCOPES}}
    for it in items:
        for facet, counts in out.items():
            v = it.get(facet)
            if v in counts:
                counts[v] += 1
    return out


# ── the database ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def _elsewhere_sentence(a: Mapping[str, Any]) -> str:
    return (f"The backlog is kept on {a.get('name')}, the registry that governs code; open it there"
            + (f": {a['console']}" if a.get("console") else "."))


async def _authority(db: Any) -> Dict[str, Any]:
    """What a read says of where the backlog lives (services/code_authority, the code changes' own answer)."""
    from . import code_authority as ca
    if not ca.is_governing():
        await ca.warm_peer_link(db, ca.governing_name() or ca.DEFAULT_NAME)
    a = ca.authority()
    return {"governing_here": bool(a["self"]), "name": a["name"], "console": a["console"],
            "sentence": None if a["self"] else _elsewhere_sentence(a)}


async def _require_governing(db: Any) -> None:
    from . import code_authority as ca
    if ca.is_governing():
        return
    await ca.warm_peer_link(db, ca.governing_name() or ca.DEFAULT_NAME)
    raise BacklogRefusal(403, "backlog_not_governed_here", _elsewhere_sentence(ca.authority()))


async def protocol_treasury(db: Any) -> Optional[Dict[str, Any]]:
    """The named treasury of protocol-scope items as the setting names it: None when nothing is named; `found` false when the id names no
    active organization here. Read only (paying is part B2's)."""
    oid = treasury_organization_id()
    if oid is None:
        return None
    from .. import models
    org = await db.get(models.Organization, oid)
    return {"organization_id": oid, "name": getattr(org, "name", None),
            "found": org is not None and bool(getattr(org, "is_active", True))}


async def _memberships(db: Any, developer_id: int, only: Optional[Sequence[str]] = None) -> Dict[str, str]:
    """{organization_id: role} of the developer's ACTIVE memberships of ACTIVE organizations (all, or among `only`)."""
    from sqlalchemy import select
    from .. import models
    M, O = models.OrganizationMember, models.Organization
    q = (select(M.organization_id, M.role).join(O, O.id == M.organization_id)
         .where(M.developer_id == developer_id, M.is_active.is_(True), O.is_active.is_(True)))
    if only is not None:
        ids = sorted({str(x) for x in only if x})
        if not ids:
            return {}
        q = q.where(M.organization_id.in_(ids))
    return {str(o): str(r) for o, r in (await db.execute(q)).all()}


async def viewer_for(db: Any, actor: Optional[Actor], org_ids: Optional[Sequence[str]] = None) -> Viewer:
    """The viewer's facts, read now: none signed out; a contributor's key and nothing else (no organization of this registry is theirs);
    a developer's protocol authority and, for each organization it belongs to (all, or among `org_ids`), its role and what it decides
    (code_distributions.deciders, THE rule for who decides a line, asked for the organization without a line and for each of its lines)."""
    if actor is None:
        return Viewer()
    if actor.developer is None:
        return Viewer(key=actor.key)
    from . import code_changes, code_distributions
    dev = actor.developer
    members = await _memberships(db, dev.id, org_ids)
    store = code_changes.store_for(db)
    orgs: Dict[str, OrgFacts] = {}
    for org, role in members.items():
        owners, _why = await code_distributions.deciders(store, {"organization_id": org, "decider_team_id": None})
        lines: Set[str] = set()
        if code_distributions.enabled():
            for d in await store.distributions(org):
                who, _why = await code_distributions.deciders(store, d)
                if dev.id in who:
                    lines.add(str(d["id"]))
        orgs[org] = OrgFacts(role=role, decides_all=dev.id in owners, decides_lines=frozenset(lines))
    return Viewer(key=dev.id, protocol_decider=protocol_decider(dev), orgs=orgs)


def _row(obj: Any) -> Dict[str, Any]:
    return {c.name: getattr(obj, c.name) for c in obj.__table__.columns}


async def _load(db: Any, item_id: Any, *, lock: bool = False) -> Dict[str, Any]:
    from sqlalchemy import select
    from .. import models
    if not isinstance(item_id, str) or not ID.match(item_id):
        raise BacklogRefusal(404, "not_found", NOT_FOUND)
    q = select(models.BacklogItem).where(models.BacklogItem.id == item_id)
    if lock:
        q = q.with_for_update()
    obj = (await db.execute(q)).scalar_one_or_none()
    if obj is None:
        raise BacklogRefusal(404, "not_found", NOT_FOUND)
    return _row(obj)


async def _update(db: Any, item_id: str, **fields: Any) -> None:
    from sqlalchemy import update
    from .. import models
    await db.execute(update(models.BacklogItem).where(models.BacklogItem.id == item_id).values(**fields))


async def _light(db: Any, *, protocol: bool, org_ids: Sequence[str]) -> List[Dict[str, Any]]:
    """The columns a read filters and counts on, of every item in the scopes read, newest first (the texts are read for the page alone)."""
    from sqlalchemy import or_, select
    from .. import models
    B = models.BacklogItem
    conds = ([B.scope == "protocol"] if protocol else []) + ([B.organization_id.in_(sorted(set(org_ids)))] if org_ids else [])
    if not conds:
        return []
    q = select(*[getattr(B, c) for c in _LIGHT]).where(or_(*conds)).order_by(B.created_at.desc(), B.id.desc())
    return [dict(r._mapping) for r in (await db.execute(q)).all()]


async def _full(db: Any, ids: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    from sqlalchemy import select
    from .. import models
    if not ids:
        return {}
    rows = (await db.execute(select(models.BacklogItem).where(models.BacklogItem.id.in_(list(ids))))).scalars().all()
    return {r.id: _row(r) for r in rows}


async def _hands(db: Any, ids: Sequence[str], key: Optional[int]) -> Tuple[Dict[str, int], Set[str]]:
    """The hands raised on each item, and the items among them the viewer raised its own on."""
    from sqlalchemy import func, select
    from .. import models
    H = models.BacklogHand
    if not ids:
        return {}, set()
    counts = {i: int(n) for i, n in (await db.execute(select(H.item_id, func.count()).where(H.item_id.in_(list(ids)))
                                                     .group_by(H.item_id))).all()}
    mine: Set[str] = set()
    if key is not None:
        mine = set((await db.execute(select(H.item_id).where(H.person_key == key, H.item_id.in_(list(ids))))).scalars().all())
    return counts, mine


async def _names(db: Any, rows: Iterable[Mapping[str, Any]]) -> Dict[str, Dict[Any, Any]]:
    """The organizations', lines' and people's names a page shows, each in one statement: a person by their PUBLIC name (a developer's
    display name or "Member #<id>", services/code_changes.public_developer_name; a contributor as its home names them,
    services/code_passport.host_full_name), never an account name or an address."""
    from sqlalchemy import select
    from .. import models
    from .code_changes import public_developer_name
    from .code_passport import host_full_name
    rows = list(rows)
    org_ids = sorted({str(r["organization_id"]) for r in rows if r.get("organization_id")})
    line_ids = sorted({str(r["code_distribution_id"]) for r in rows if r.get("code_distribution_id")})
    keys = {int(r["proposer_key"]) for r in rows}
    out: Dict[str, Dict[Any, Any]] = {"orgs": {}, "lines": {}, "people": {}}
    out["orgs"] = await _org_names(db, org_ids)
    if line_ids:
        D = models.CodeDistribution
        for i, slug, title, base in (await db.execute(select(D.id, D.slug, D.title, D.base_release).where(D.id.in_(line_ids)))).all():
            out["lines"][str(i)] = {"slug": slug, "title": title, "release_name": f"{base}_{slug}"}
    devs = sorted(k for k in keys if k > 0)
    if devs:
        D = models.Developer
        for i, name in (await db.execute(select(D.id, D.display_name).where(D.id.in_(devs)))).all():
            out["people"][int(i)] = public_developer_name(name, int(i))
    contributors = sorted(-k for k in keys if k < 0)
    if contributors:
        C = models.CodeContributor
        for i, name, home, ref in (await db.execute(select(C.id, C.display_name, C.home_registry, C.home_developer_id)
                                                     .where(C.id.in_(contributors)))).all():
            out["people"][-int(i)] = host_full_name(name, home, ref)
    return out


async def _org_names(db: Any, ids: Sequence[str]) -> Dict[str, str]:
    from sqlalchemy import select
    from .. import models
    if not ids:
        return {}
    O = models.Organization
    return {str(i): n for i, n in (await db.execute(select(O.id, O.name).where(O.id.in_(sorted(set(ids)))))).all()}


def _iso(v: Any) -> Any:
    return v.isoformat() if isinstance(v, (dt.datetime, dt.date)) else v


def _order_view(r: Mapping[str, Any], v: Viewer, orders: Mapping[str, Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    """V0679 79-LO: the item's order as the item's read names it, for an item that holds one (scheduled or in work); None otherwise.
    A live order: its status. One no longer live: lapsed (the Guild expired it) or cancelled, when it ended, whether its bounty is back
    with the treasury (its `refunded` event) or its refund is still owed, and for a decider the offer to schedule it again: B2's own
    schedule, which answers 409 refund_owed while the refund is owed (the sentence rides here as why_not). An order the read cannot
    find is said so (read False) and is never shown live. Read only: no money moves."""
    oid = r.get("order_id")
    if r.get("state") not in OPEN_ORDER_STATES or not oid:
        return None
    o = orders.get(str(oid))
    if o is None:
        return {"id": oid, "read": False, "status": None, "live": None, "ended": None, "ended_at": None, "refunded": None,
                "refund_owed": None, "schedule_again": False, "why_not": None}
    status = str(o["status"])
    if status not in ORDER_RETURNED:
        return {"id": oid, "read": True, "status": status, "live": True, "ended": None, "ended_at": None, "refunded": None,
                "refund_owed": None, "schedule_again": False, "why_not": None}
    refunded = bool(o["refunded"])
    ended = "lapsed" if o.get("lapsed") else ORDER_ENDED_WORDS[status]       # the reaper lapses an awarded order through a cancel
    again = decides(v, r)
    # V0679 79-LOF: the offer and the sentence that holds it are a decider's alone; the public read (the roadmap) and a member who does not
    # decide read the order's state, never the offer
    return {"id": oid, "read": True, "status": status, "live": False, "ended": ended,
            "ended_at": _iso(o["ended_at"]), "refunded": refunded, "refund_owed": not refunded, "schedule_again": again,
            "why_not": REFUND_OWED if (again and not refunded) else None}


async def _order_standing(db: Any, rows: Sequence[Mapping[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """V0679 79-LO: in one statement, the orders the items hold: their status, when they ended (their `cancelled` or `expired` event,
    else the time the Guild closed them) and whether their bounty is back (their `refunded` event, written after the refund leg)."""
    ids = sorted({str(r["order_id"]) for r in rows if r.get("order_id") and r.get("state") in OPEN_ORDER_STATES})
    if not ids:
        return {}
    from sqlalchemy import bindparam, text as _text
    got = (await db.execute(_text(
        "SELECT o.id, o.status, COALESCE((SELECT max(e.created_at) FROM guild_order_events e WHERE e.order_id = o.id "
        "AND e.event_type IN ('cancelled', 'expired')), o.settled_at) AS ended_at, "
        "EXISTS (SELECT 1 FROM guild_order_events e WHERE e.order_id = o.id AND e.event_type = 'refunded') AS refunded, "
        "EXISTS (SELECT 1 FROM guild_order_events e WHERE e.order_id = o.id AND e.event_type = 'cancelled' "
        "AND e.payload ->> 'via' = :lapse_via) AS lapsed "
        "FROM guild_work_orders o WHERE o.id IN :ids").bindparams(bindparam("ids", expanding=True)),
        {"ids": ids, "lapse_via": REAPER_LAPSE_VIA})).mappings().all()
    return {str(g["id"]): dict(g) for g in got}


def _view(r: Mapping[str, Any], v: Viewer, names: Mapping[str, Mapping[Any, Any]], hands: Mapping[str, int], mine: Set[str],
          orders: Optional[Mapping[str, Mapping[str, Any]]] = None) -> Dict[str, Any]:
    org, line = r.get("organization_id"), r.get("code_distribution_id")
    bounty = r.get("suggested_bounty")
    return {
        "id": r["id"], "scope": r["scope"],
        "organization": {"id": org, "name": names["orgs"].get(str(org))} if org else None,
        "line": ({"id": line, **names["lines"].get(str(line), {})} if line else None),
        "title": r["title"], "problem": r["problem"], "proof": r["proof"], "proof_test": r.get("proof_test"), "paths": list(r.get("paths") or []),
        "kind": r["kind"], "size": r["size"], "suggested_bounty": float(bounty) if bounty is not None else None,
        "security_sensitive": bool(r["security_sensitive"]), "state": r["state"], "drop_reason": r.get("drop_reason"),
        "proposer": names["people"].get(int(r["proposer_key"])),
        "links": {"order_id": r.get("order_id"), "code_change_id": r.get("code_change_id"), "released_in": r.get("released_in"),
                  "shipped_at": _iso(r.get("shipped_at"))},
        "accepted_at": _iso(r.get("accepted_at")), "dropped_at": _iso(r.get("dropped_at")),
        "scheduled_at": _iso(r.get("scheduled_at")),                                  # V0677 77-B2
        "created_at": _iso(r.get("created_at")), "updated_at": _iso(r.get("updated_at")),
        "hands": int(hands.get(r["id"], 0)), "my_hand": r["id"] in mine, "you_decide": decides(v, r),
        "order": _order_view(r, v, orders or {}),                                    # V0679 79-LO
    }


async def _views(db: Any, rows: Sequence[Mapping[str, Any]], v: Viewer) -> List[Dict[str, Any]]:
    ids = [str(r["id"]) for r in rows]
    names = await _names(db, rows)
    counts, mine = await _hands(db, ids, v.key)
    orders = await _order_standing(db, rows)                                         # V0679 79-LO
    return [_view(r, v, names, counts, mine, orders) for r in rows]


async def _item_view(db: Any, item_id: str, v: Viewer) -> Dict[str, Any]:
    return (await _views(db, [await _load(db, item_id)], v))[0]


# ── the rail: reads ────────────────────────────────────────────────────────────────────────────────────────────────────────

async def _page(db: Any, rows: List[Dict[str, Any]], v: Viewer, f: Mapping[str, Any]) -> Dict[str, Any]:
    visible = [r for r in rows if sees(v, r)]
    picked = [r for r in visible if matches(r, f)]
    page_ids = [r["id"] for r in picked[f["offset"]:f["offset"] + f["limit"]]]
    full = await _full(db, page_ids)
    return {"items": await _views(db, [full[i] for i in page_ids if i in full], v), "total": len(picked),
            "counts": facet_counts(visible), "filters": {k: f[k] for k in FILTERS if k in f},
            "limit": f["limit"], "offset": f["offset"], "authority": await _authority(db), "protocol_treasury": await protocol_treasury(db)}


async def list_items(db: Any, reader: Any, params: Mapping[str, Any]) -> Dict[str, Any]:
    """The public read: the protocol's backlog (everyone; a security-sensitive item only for its deciders), or with
    organization_id that organization's (its members alone: anyone else is told there is no such organization, never-do 5). The
    organizations' backlogs together are the tab's read (my_backlog), so the organization scope here names its organization."""
    require_enabled()
    f = check_filters(params)
    organization_id = f.get("organization_id")
    if f.get("scope") == "organization" and not organization_id:
        raise BacklogRefusal(422, "filter", "scope organization: name the organization (organization_id)")
    actor = Actor(key=reader.id, developer=reader) if reader is not None else None
    if organization_id:
        v = await viewer_for(db, actor, [organization_id])
        if organization_id not in v.orgs:
            raise BacklogRefusal(404, "no_organization", NO_ORGANIZATION)
        return await _page(db, await _light(db, protocol=False, org_ids=[organization_id]), v, f)
    v = await viewer_for(db, actor, [])
    return await _page(db, await _light(db, protocol=True, org_ids=[]), v, f)


async def read_item(db: Any, reader: Any, item_id: Any) -> Dict[str, Any]:
    require_enabled()
    it = await _load(db, item_id)
    actor = Actor(key=reader.id, developer=reader) if reader is not None else None
    v = await viewer_for(db, actor, [it["organization_id"]] if it.get("organization_id") else [])
    if not sees(v, it):
        raise BacklogRefusal(404, "not_found", NOT_FOUND)
    return (await _views(db, [it], v))[0]


async def my_backlog(db: Any, actor: Actor, params: Mapping[str, Any]) -> Dict[str, Any]:
    """The tab: the protocol's backlog and the backlog of every organization the person belongs to, filtered and counted. No link answers
    403 with the sentence; a paused link reads, and can_act says it does not act."""
    require_enabled()
    link = await _gate(db, actor, to_act=False)
    f = check_filters(params)
    v = await viewer_for(db, actor, None)
    out = await _page(db, await _light(db, protocol=True, org_ids=list(v.orgs)), v, f)
    names = await _org_names(db, list(v.orgs))
    out["organizations"] = [{"id": o, "name": names.get(o), "role": fx.role, "decides": fx.decides_all} for o, fx in sorted(v.orgs.items())]
    out["link"] = {"state": link.get("state"), "username": link.get("username")}
    out["can_act"] = link.get("state") == "active" and actor.standing == "active" and out["authority"]["governing_here"]
    return out


# ── the rail: acts ─────────────────────────────────────────────────────────────────────────────────────────────────────────

async def _gate(db: Any, actor: Actor, *, to_act: bool) -> Dict[str, Any]:
    link = await _link(db, actor.key)
    refused = link_refusal(link, to_act=to_act)
    if refused:
        raise refused
    if to_act and actor.contributor and actor.standing != "active":     # the passport refuses such an act first; held here too
        raise BacklogRefusal(403, "home_suspended", "your home registry says you are not in good standing: you read the backlog and do not act")
    return dict(link or {})


async def _line_for(db: Any, org_id: str, slug: Optional[str]) -> Optional[str]:
    """The item's line: the one named (it must be the organization's); else the organization's only line; none where it has none; and
    where it has several, one must be named. A paused line takes no proposal, as it takes no change. With release lines not open here
    (CODE_DISTRIBUTIONS_ENABLED off) an item names none."""
    from . import code_changes, code_distributions
    if not code_distributions.enabled():
        if slug:
            raise BacklogRefusal(422, "invalid", "code_distribution: release lines are not open on this registry (CODE_DISTRIBUTIONS_ENABLED)")
        return None
    lines = await code_changes.store_for(db).distributions(org_id)
    if slug:
        d = next((x for x in lines if x["slug"] == slug), None)
        if d is None:
            raise BacklogRefusal(422, "invalid", "code_distribution: not one of this organization's release lines")
    elif not lines:
        return None
    elif len(lines) == 1:
        d = lines[0]
    else:
        raise BacklogRefusal(422, "line_required", f"this organization has {len(lines)} release lines: name the item's (code_distribution)")
    if d["state"] != "active":
        raise BacklogRefusal(409, "line_paused", f"the release line {d['slug']} is paused and takes no proposal")
    return str(d["id"])


async def _template_published(db: Any, version_id: str) -> None:
    from .. import models
    row = await db.get(models.ContractTemplateVersion, version_id)
    if row is None or row.published_at is None:
        raise BacklogRefusal(422, "invalid", "proof_test: template_version_id names no published template version")


async def propose(db: Any, actor: Actor, body: Mapping[str, Any]) -> Dict[str, Any]:
    """Propose an item. The switch, where code is governed, the person's active link, then the proposal's own checks, then the scope: an
    organization's item is proposed by its member (not a guest); a contributor from another registry proposes for the protocol."""
    require_enabled()
    await _require_governing(db)
    await _gate(db, actor, to_act=True)
    f = check_proposal(body)
    org_id, line_id = None, None
    if f["scope"] == "organization":
        if actor.contributor:
            raise BacklogRefusal(403, "not_a_member", "an organization's backlog takes its members' items: from another registry, propose "
                                                      "for the protocol")
        org_id = f["organization_id"]
        role = (await _memberships(db, actor.key, [org_id])).get(org_id)
        if role is None:
            raise BacklogRefusal(404, "no_organization", NO_ORGANIZATION)
        if role not in PROPOSING_ROLES:
            raise BacklogRefusal(403, "guest", "a guest reads an organization's backlog and proposes nothing to it")
        line_id = await _line_for(db, org_id, f["code_distribution"])
    test = f["proof_test"]
    if test and "template_version_id" in test:
        await _template_published(db, test["template_version_id"])
    from .. import models
    now = _now()
    item_id = new_item_id()
    db.add(models.BacklogItem(
        id=item_id, scope=f["scope"], organization_id=org_id, code_distribution_id=line_id, title=f["title"], problem=f["problem"],
        proof=f["proof"], proof_test=test, paths=f["paths"], kind=f["kind"], size=f["size"], suggested_bounty=f["suggested_bounty"],
        security_sensitive=f["security_sensitive"], state="proposed", drop_reason=None, proposer_key=actor.key, created_at=now,
        updated_at=now))
    await db.flush()
    await db.commit()
    logger.info("[backlog] %s proposed %s (%s%s)", actor.key, item_id, f["scope"], f", {org_id}" if org_id else "")
    await tell(db, NOTICE_PROPOSED, item_id, actor_key=actor.key)          # V0677 77-B4: its deciders
    v = await viewer_for(db, actor, [org_id] if org_id else [])
    return await _item_view(db, item_id, v)


async def _decision(db: Any, actor: Actor, item_id: Any) -> Tuple[Dict[str, Any], Viewer]:
    """A decider's step: the switch, the governing registry, the active link, the item (locked), and the viewer seeing it and deciding
    it. An item the person cannot see is no item to them (404); one they see and do not decide is 403."""
    require_enabled()
    await _require_governing(db)
    await _gate(db, actor, to_act=True)
    it = await _load(db, item_id, lock=True)
    v = await viewer_for(db, actor, [it["organization_id"]] if it.get("organization_id") else [])
    if not sees(v, it):
        raise BacklogRefusal(404, "not_found", NOT_FOUND)
    if not decides(v, it):
        raise BacklogRefusal(403, "not_a_decider", NOT_DECIDER.get(it["scope"], NOT_DECIDER["organization"]))
    return it, v


async def accept(db: Any, actor: Actor, item_id: Any) -> Dict[str, Any]:
    it, v = await _decision(db, actor, item_id)
    if it["state"] != "proposed":
        raise BacklogRefusal(409, "not_proposed", f"the item is {it['state']}: a proposed item is accepted")
    now = _now()
    await _update(db, it["id"], state="accepted", accepted_by=actor.key, accepted_at=now, updated_at=now)
    await db.commit()
    return await _item_view(db, it["id"], v)


async def drop(db: Any, actor: Actor, item_id: Any, reason: Any) -> Dict[str, Any]:
    """Drop an item with a reason, before it is scheduled (a scheduled item's order holds its bounty: it is dropped once that order is
    cancelled, part B2)."""
    it, v = await _decision(db, actor, item_id)
    why = " ".join(str(reason or "").split())
    if not why or len(why) > MAX_REASON:
        raise BacklogRefusal(422, "invalid", f"reason: a drop says why, in 1 to {MAX_REASON} characters")
    if it["state"] == "dropped":
        raise BacklogRefusal(409, "already_dropped", "the item is dropped already")
    if it["state"] in OPEN_ORDER_STATES and (await _order_status(db, it.get("order_id"))) not in ORDER_RETURNED:
        raise BacklogRefusal(409, "order_open", f"the item is {it['state']}: its order holds its bounty, and the item is dropped once that "
                                                "order is cancelled")
    if it["state"] == "done":
        raise BacklogRefusal(409, "done", "a done item is not dropped")
    now = _now()
    await _update(db, it["id"], state="dropped", drop_reason=why, dropped_by=actor.key, dropped_at=now, updated_at=now)
    await db.commit()
    return await _item_view(db, it["id"], v)


async def ship(db: Any, actor: Actor, item_id: Any, release: Any) -> Dict[str, Any]:
    """Record the release that carried the item (its fix has shipped): the item is done, and a security-sensitive one is public from
    now on. An item done outside the backlog's own order (proposed or accepted, nothing locked) closes here; a scheduled one closes with
    its order (part B2)."""
    it, v = await _decision(db, actor, item_id)
    name = str(release or "").strip()
    if not RELEASE_NAME.match(name):
        raise BacklogRefusal(422, "invalid", "release: a release name such as V0678, or a line's such as V0678_line")
    if it.get("released_in"):
        raise BacklogRefusal(409, "already_shipped", f"the release that carried it is recorded already: {it['released_in']}")
    if it["state"] == "dropped":
        raise BacklogRefusal(409, "dropped", "a dropped item ships in no release")
    if it["state"] in OPEN_ORDER_STATES and (await _order_status(db, it.get("order_id"))) not in ORDER_PAID:
        raise BacklogRefusal(409, "order_open", f"the item is {it['state']}: it is done when its order is")
    now = _now()
    await _update(db, it["id"], state="done", released_in=name, shipped_at=now, shipped_by=actor.key, updated_at=now)
    await db.commit()
    if it["state"] != "done":
        await tell(db, NOTICE_DONE, it["id"], actor_key=actor.key)          # V0677 77-B4 (a change's merge told it done already)
    return await _item_view(db, it["id"], v)


async def mark_sensitive(db: Any, actor: Actor, item_id: Any) -> Dict[str, Any]:
    """Mark an item security-sensitive: from now on only its deciders see it (its proposer too sees it no more), until the release that
    carried its fix is recorded. Its proposer or a decider marks it; nothing unmarks it but that release. The answer is the item as the
    actor has just marked it."""
    require_enabled()
    await _require_governing(db)
    await _gate(db, actor, to_act=True)
    it = await _load(db, item_id, lock=True)
    v = await viewer_for(db, actor, [it["organization_id"]] if it.get("organization_id") else [])
    if not sees(v, it):
        raise BacklogRefusal(404, "not_found", NOT_FOUND)
    if not (decides(v, it) or it["proposer_key"] == actor.key):
        raise BacklogRefusal(403, "not_a_decider", "an item is marked security-sensitive by its proposer or its deciders")
    if it.get("released_in"):
        raise BacklogRefusal(409, "already_shipped", "the release that carried its fix is recorded: the item is public")
    if not it["security_sensitive"]:
        await _update(db, it["id"], security_sensitive=True, updated_at=_now())
        logger.info("[backlog] %s marked %s security-sensitive", actor.key, it["id"])
    await db.commit()
    return await _item_view(db, it["id"], v)


async def raise_hand(db: Any, actor: Actor, item_id: Any) -> Dict[str, Any]:
    """"I would take this": once per person per item (the table's primary key), no weight, no vote; on an item still to be taken."""
    from sqlalchemy import func, select
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from .. import models
    require_enabled()
    await _require_governing(db)
    await _gate(db, actor, to_act=True)
    it = await _load(db, item_id)
    v = await viewer_for(db, actor, [it["organization_id"]] if it.get("organization_id") else [])
    if not sees(v, it):
        raise BacklogRefusal(404, "not_found", NOT_FOUND)
    if it["scope"] == "organization" and v.orgs[str(it["organization_id"])].role not in PROPOSING_ROLES:
        raise BacklogRefusal(403, "guest", "a guest reads an organization's backlog and offers it no work")
    if it["state"] not in HAND_STATES:
        raise BacklogRefusal(409, "not_open_for_hands", f"the item is {it['state']}: a hand is raised on an item still to be taken")
    H = models.BacklogHand
    raised = (await db.execute(pg_insert(H).values(item_id=it["id"], person_key=actor.key, raised_at=_now())
                               .on_conflict_do_nothing(index_elements=["item_id", "person_key"]).returning(H.item_id))).first()
    if raised is None:
        await db.rollback()
        raise BacklogRefusal(409, "already_raised", "your hand is raised on this item already: one per person")
    await db.commit()
    n = (await db.execute(select(func.count()).select_from(H).where(H.item_id == it["id"]))).scalar_one()
    return {"item_id": it["id"], "hands": int(n), "my_hand": True}


# ── the passport ───────────────────────────────────────────────────────────────────────────────────────────────────────────

async def passport_act(db: Any, key: int, act: str, args: Mapping[str, Any], *, standing: str = "active") -> Tuple[int, Dict[str, Any]]:
    """A passport contributor's act on the registry that governs code, after services/code_passport.accept bound its home, verified its
    card and applied its standing: the contributor's own key (negative) and standing, through the same steps and the same gate as a
    member's."""
    if not enabled():
        return 403, {"code": "switched_off", "detail": SWITCHED_OFF}
    actor = Actor(key=int(key), standing=standing)
    args = dict(args or {})
    try:
        if act == "backlog_read":
            return 200, await my_backlog(db, actor, args)
        if act == "backlog_propose":
            return 201, await propose(db, actor, args)
        if act == "backlog_hand":
            return 201, await raise_hand(db, actor, args.get("item_id"))
    except BacklogRefusal as r:
        await db.rollback()
        return r.status, r.body()
    return 404, {"code": "unknown_act", "detail": "the backlog's acts from another registry: read, propose, raise a hand"}


# ── V0677 77-B2: scheduling posts the item's order through the organization's door ─────────────────────────────────────

NO_TREASURY = ("no treasury is named for the protocol's items here (CODE_BACKLOG_TREASURY_ORGANIZATION_ID names the organization whose "
               "treasury pays them), so a protocol item is not scheduled")
NO_BOUNTY = "bounty: a positive amount, the order's bounty (the item suggests none)"


ORDER_RETURNED = ("cancelled", "expired")     # the order ended; its bounty is back with its poster once its `refunded` event is written
ORDER_PAID = ("settled",)                     # the order paid out (its verify, or its change's merge); a dispute's `resolved` is decided, not paid
ORDER_ENDED_WORDS = {"expired": "lapsed", "cancelled": "cancelled"}   # V0679 79-LO: how the item's read names an order that ended
REAPER_LAPSE_VIA = "reaper_lapse"   # the reaper lapses an AWARDED order with no hand-in through the Guild's bounty-return helper, which writes `cancelled`
REFUND_OWED = ("the item's last order ended and its bounty has not come back to the treasury yet (its refund is owed): the item is "
               "scheduled again once it has, so it never holds a second bounty beside a stuck one")
MAX_ORDER_ATTEMPTS = 50


def item_order_id(item_id: str, attempt: int = 1) -> str:
    """The Guild order an item is scheduled as: an id derived from the item (one item, one order at a time), so a schedule tried twice, or
    tried again after a stop between its escrow and its record, posts this same id, whose escrow key (guildref:<id>:hold) answers a deposit
    that went through and never takes a second one. An order whose bounty went back (cancelled, lapsed, its change failed) leaves the item
    accepted, and its next schedule is the next attempt's id."""
    import hashlib
    seed = f"backlog-item:{item_id}" if attempt == 1 else f"backlog-item:{item_id}:{attempt}"
    return "gwo_" + hashlib.sha256(seed.encode()).hexdigest()[:24]


async def _order_row(db: Any, oid: Optional[str]) -> Optional[Mapping[str, Any]]:
    """The item's order as the backlog reads it (its status, bounty and unit): with _order_standing (79-LO, the page's read), one of the
    two statements here that name the Guild's table, both reads."""
    if not oid:
        return None
    from sqlalchemy import text as _text
    return (await db.execute(_text("SELECT status, bounty, currency FROM guild_work_orders WHERE id = :o"), {"o": oid})).mappings().first()


async def _order_status(db: Any, oid: Optional[str]) -> Optional[str]:
    row = await _order_row(db, oid)
    return str(row["status"]) if row is not None else None


async def _bounty_back(db: Any, oid: Optional[str]) -> bool:
    """Whether an ended order's bounty is back with its poster: its own `refunded` event, written by the Guild after the refund leg
    committed (routers/guild._refunded). The `cancelled` or `expired` status is claimed before the money, so it alone says nothing."""
    if not oid:
        return False
    from sqlalchemy import text as _text
    return (await db.execute(_text("SELECT 1 FROM guild_order_events WHERE order_id = :o AND event_type = 'refunded' LIMIT 1"),
                             {"o": oid})).first() is not None


async def _next_order(db: Any, item_id: str) -> Tuple[str, bool]:
    """The id this schedule posts (fresh) or finds live (a schedule that stopped between its escrow and its record): the first attempt
    whose order does not exist or still holds the bounty. An attempt whose order paid out means the item's work was paid for: 409."""
    for n in range(1, MAX_ORDER_ATTEMPTS + 1):
        oid = item_order_id(item_id, n)
        st = await _order_status(db, oid)
        if st is None:
            return oid, True
        if st in ORDER_RETURNED:
            if not await _bounty_back(db, oid):
                raise BacklogRefusal(409, "refund_owed", REFUND_OWED)
            continue
        if st in ORDER_PAID:
            raise BacklogRefusal(409, "order_paid", "the item's order paid out already: record the release that carried it")
        return oid, False
    raise BacklogRefusal(409, "too_many_orders", f"the item was scheduled {MAX_ORDER_ATTEMPTS} times; propose it again as a new item")


def _order_spec(it: Mapping[str, Any]) -> str:
    lines = [str(it.get("problem") or "").strip(), "", f"What proves it done: {str(it.get('proof') or '').strip()}"]
    if it.get("paths"):
        lines += ["", "Paths: " + ", ".join(str(p) for p in it["paths"])]
    lines += ["", f"Backlog item {it['id']}."]
    return "\n".join(lines)


async def _item_test(db: Any, it: Mapping[str, Any], fill: Any, poster_did: str) -> Optional[Dict[str, Any]]:
    """The order's agreed test from what the item names as its proof (an agreement, or a work type's template version, read through
    77-A10's own reader as the order's poster would post from it: seen by the poster, not royalty-priced, not staged, its terms public or
    the poster's own; only its test is taken), completed by what the scheduling decider names where it leaves something open
    (services/work_types.complete: an attestor test's attestor, its params). None when the item names no test and none is named."""
    from fastapi import HTTPException
    from . import work_types as wt
    proof = it.get("proof_test") or {}
    block = None
    try:
        if proof.get("agreement") is not None:
            block = dict(proof["agreement"])
        elif proof.get("template_version_id"):
            from sqlalchemy import text as _text
            row = (await db.execute(_text("SELECT template_id, version FROM contract_template_versions WHERE id = :v AND published_at IS NOT NULL"),
                                    {"v": proof["template_version_id"]})).first()
            if row is None:
                raise BacklogRefusal(409, "template_gone", "the work type's template version the item names is not published here")
            src = await wt.source_for(db, poster_did, template_id=row[0], version=row[1])
            block = src.get("acceptance") if isinstance(src.get("acceptance"), dict) else None
        return wt.complete(block, fill)
    except wt.WorkTypeRefusal as r:
        raise BacklogRefusal(r.status_code, r.code, r.sentence)
    except HTTPException as e:                                      # the template library's own refusals (not found, not visible)
        raise BacklogRefusal(e.status_code, "template_refused", str(e.detail))


async def schedule(db: Any, actor: Actor, item_id: Any, body: Mapping[str, Any]) -> Dict[str, Any]:
    """A decider schedules an accepted item: its Guild order is posted through the organization's door, the treasury the poster (the item's
    organization's, or for a protocol item the named treasury's), the procurement limit and the spend check applied now and the escrow
    taken now; the order carries the item's test from its first moment (routers/guild._post_order's acceptance) and points back to the
    item. One item, one order: a second schedule answers the item's order and escrows nothing (the item is locked, and the order's id is
    derived from the item). A refusal leaves the item accepted and moves nothing."""
    it, v = await _decision(db, actor, item_id)
    if it["state"] in OPEN_ORDER_STATES and it.get("order_id"):
        if await _order_status(db, it["order_id"]) not in ORDER_RETURNED:
            await db.rollback()
            return await _item_view(db, it["id"], v)          # scheduled already: its one order
        # its order's bounty went back (cancelled, lapsed): the item holds nothing and is scheduled anew, as an accepted one
    elif it["state"] != "accepted":
        raise BacklogRefusal(409, "not_accepted", f"the item is {it['state']}: an accepted item is scheduled")
    if actor.developer is None:
        raise BacklogRefusal(403, "not_a_decider", NOT_DECIDER["protocol"])
    org_id = it["organization_id"] if it["scope"] == "organization" else treasury_organization_id()
    if not org_id:
        raise BacklogRefusal(409, "no_treasury", NO_TREASURY)
    raw = body.get("bounty") if body.get("bounty") not in (None, "") else it.get("suggested_bounty")
    try:
        amt = Decimal(str(raw)) if raw is not None else None
    except (InvalidOperation, ValueError):
        amt = None
    if amt is None or not amt.is_finite() or amt <= 0:
        raise BacklogRefusal(422, "invalid", NO_BOUNTY)
    oid, fresh = await _next_order(db, it["id"])
    from sqlalchemy import text as _text
    if fresh:
        from ..routers import guild as _guild
        from ..routers.organizations import _org_poster_or_raise
        from .exchange_service import mover
        from .org_treasury import ProcurementCapExceeded, _procurement_cap_or_raise
        treasury = await _org_poster_or_raise(db, org_id)
        acceptance = await _item_test(db, it, body.get("test"), treasury.did)
        try:
            await _procurement_cap_or_raise(db, org_id, actor.developer.id, amt, commissioning_poster=treasury.did)
        except ProcurementCapExceeded as exc:
            # 90-GW: an earlier try of this order may have taken its bounty before the budget was used up: then only its order is written
            if not await _guild._bounty_landed(db, oid, Decimal(str(float(amt))), keyed=False):
                raise BacklogRefusal(403, "procurement_limit", str(exc))
        bal = await mover.agent_balance(treasury.did)
        # a short balance after an earlier try: the ledger is asked whether that try took this order's bounty already (90-GW)
        if bal < amt and not await _guild._bounty_landed(db, oid, Decimal(str(float(amt))), keyed=False):
            raise BacklogRefusal(409, "insufficient_treasury", f"insufficient treasury balance: has {bal}, needs {amt}")
        order = _guild.OrderPostIn(title=f"Backlog: {it['title']}"[:200], spec=_order_spec(it)[:8000], bounty=float(amt),
                                   currency=(str(body.get("currency")).strip() or None) if body.get("currency") else None,
                                   deadline_seconds=body.get("deadline_seconds"))
        try:
            res = await _guild._post_order(order, treasury, db, order_id=oid, acceptance=acceptance)
        except Exception:
            await db.rollback()                                # the order's refusal (its test, its escrow): nothing kept, the item accepted
            raise
        oid = res["order_id"]
        await db.execute(_text("SELECT id FROM backlog_items WHERE id = :i FOR UPDATE"), {"i": it["id"]})
    now = _now()
    await _update(db, it["id"], state="scheduled", order_id=oid, code_change_id=None, scheduled_by=actor.key, scheduled_at=now, updated_at=now)
    await db.commit()
    try:
        from .admin_audit import log_admin_action
        await log_admin_action(db, action="backlog.scheduled", actor_id=str(actor.key), target_type="backlog_item", target_id=it["id"],
                               outcome="success", details={"order_id": oid, "bounty": str(amt), "organization_id": org_id})
    except Exception:  # noqa: BLE001 — the audit row never undoes a schedule that committed
        pass
    await tell(db, NOTICE_SCHEDULED, it["id"], actor_key=actor.key)          # V0677 77-B4: those who raised a hand
    return await _item_view(db, it["id"], v)



# ── V0677 77-B2: a change takes a scheduled item's order ───────────────────────────────────────────────────────────

async def take_for_change(db: Any, *, developer_id: Optional[int], agent_did: Optional[str], item_id: Any, cid: str,
                          line_id: Optional[str]) -> Dict[str, Any]:
    """A change proposed for a scheduled item takes the item's order instead of posting one: the poster stays the treasury and the worker is
    the proposer's agent. Here, before anything is written: the switch, the governing registry, the proposer's active link, the item
    (locked) seen by them and scheduled, its order still open, the change on the item's line (a protocol item on the main line), and the
    Guild's own rule against self-dealing (a bounty is never paid to the party that posted it). The item is marked in work for the change;
    the change's own insert commits both, so two proposers never take one order. Returns the order (id, bounty, poster)."""
    require_enabled()
    await _require_governing(db)
    from .. import models
    dev = await db.get(models.Developer, developer_id) if developer_id is not None else None
    if dev is None:
        raise BacklogRefusal(403, "not_a_member", "a member of this registry takes an item's order, through their own agent")
    actor = Actor(key=int(developer_id), developer=dev)
    await _gate(db, actor, to_act=True)
    it = await _load(db, item_id, lock=True)
    v = await viewer_for(db, actor, [it["organization_id"]] if it.get("organization_id") else [])
    if not sees(v, it):
        raise BacklogRefusal(404, "not_found", NOT_FOUND)
    if it["state"] != "scheduled" or not it.get("order_id"):
        raise BacklogRefusal(409, "not_scheduled", f"the item is {it['state']}: a change takes the order of a scheduled item")
    if it["scope"] == "protocol":
        if line_id is not None:
            raise BacklogRefusal(409, "wrong_line", "a protocol item is changed on the main line")
    else:
        from sqlalchemy import text as _text
        org = (await db.execute(_text("SELECT organization_id FROM code_distributions WHERE id = :l"), {"l": line_id})).scalar() if line_id else None
        if org != it["organization_id"] or (it.get("code_distribution_id") and it["code_distribution_id"] != line_id):
            raise BacklogRefusal(409, "wrong_line", "an organization's item is changed on its organization's line"
                                                     + (" (the line it names)" if it.get("code_distribution_id") else ""))
    from ..routers import guild as _guild
    order = await _guild._load(db, it["order_id"])
    if order["status"] != "open":
        raise BacklogRefusal(409, "order_taken", f"the item's order is {order['status']}: a change takes an open order")
    from fastapi import HTTPException
    from . import guild_self_dealing as _sd
    try:
        await _sd.gate(db, order, worker_did=agent_did, stage="bid")
    except HTTPException as e:
        raise BacklogRefusal(e.status_code, "self_dealing", str(e.detail))
    await _update(db, it["id"], state="in_work", code_change_id=cid, updated_at=_now())
    return {"order_id": order["id"], "bounty": Decimal(str(order["bounty"])), "poster_did": order["poster_did"], "item_id": it["id"]}


async def release_take(db: Any, *, item_id: str, cid: str) -> None:
    """The take was refused by the order before anything moved (its bid or its award): the item is scheduled again, its order untouched."""
    await _update_where(db, "UPDATE backlog_items SET state = 'scheduled', code_change_id = NULL, updated_at = :n "
                            "WHERE id = :i AND code_change_id = :c AND state = 'in_work'", i=item_id, c=cid)


async def after_change(db: Any, cid: str, outcome: str) -> None:
    """A change's money closed (services/code_changes.close_money): paid on its merge record, the item is done (the release that carried it
    is recorded by ship); its bounty returned (a failed ballot, a veto, a withdrawal), the item is accepted again and holds nothing, and its
    next schedule posts a new order. Idempotent: only an item in work for this change moves."""
    from sqlalchemy import text as _text
    items = [str(r[0]) for r in (await db.execute(_text("SELECT id FROM backlog_items WHERE code_change_id = :c AND state = 'in_work'"),
                                                  {"c": cid})).all()]
    if outcome == "paid":
        sql = "UPDATE backlog_items SET state = 'done', updated_at = :n WHERE code_change_id = :c AND state = 'in_work'"
    else:
        sql = ("UPDATE backlog_items SET state = 'accepted', order_id = NULL, code_change_id = NULL, scheduled_by = NULL, scheduled_at = NULL, "
               "updated_at = :n WHERE code_change_id = :c AND state = 'in_work'")
    await _update_where(db, sql, c=cid)
    if outcome == "paid":
        for item_id in items:
            await tell(db, NOTICE_DONE, item_id)                               # V0677 77-B4


async def _update_where(db: Any, sql: str, **kw: Any) -> None:
    from sqlalchemy import text as _text
    await db.execute(_text(sql), {**kw, "n": _now()})
    await db.commit()


# ── V0677 77-B4: the three notices ─────────────────────────────────────────────────────────────────────────────────

NOTICE_PROPOSED = "backlog.item_proposed"        # to the item's deciders
NOTICE_SCHEDULED = "backlog.item_scheduled"      # to those who raised a hand on it
NOTICE_DONE = "backlog.item_done"                # to its proposer and those who raised a hand on it


async def deciders_of(db: Any, it: Mapping[str, Any]) -> Set[int]:
    """The developers who decide this item, as the decisions name them: for the protocol, the maintainer (CODE_CHANGES_MAINTAINER, by id or
    email) and the platform's administrators; for an organization, its owners and admins and, for an item on a line, that line's deciders
    (code_distributions.deciders, THE rule). Read for a notice: who would be refused is never told (the notice opens nothing)."""
    from sqlalchemy import or_, select
    from .. import models
    from . import code_changes, code_distributions
    D = models.Developer
    if it.get("scope") == "protocol":
        conds = [D.admin_platform.is_(True)]
        m = code_changes.maintainer()
        if m:
            conds.append(D.id == int(m) if m.isdigit() else D.email == m)
        rows = (await db.execute(select(D.id).where(or_(*conds), D.is_suspended.is_not(True), D.deleted_at.is_(None)))).scalars().all()
        return {int(x) for x in rows}
    store = code_changes.store_for(db)
    org = str(it.get("organization_id") or "")
    owners, _why = await code_distributions.deciders(store, {"organization_id": org, "decider_team_id": None})
    out = {int(x) for x in owners}
    if it.get("code_distribution_id") and code_distributions.enabled():
        line = await store.distribution(it["code_distribution_id"])
        if line:
            who, _why = await code_distributions.deciders(store, line)
            out |= {int(x) for x in who}
    return out


async def _who_may_see(db: Any, it: Mapping[str, Any], people: Iterable[Any], deciders: Set[int]) -> Set[int]:
    """Of these people (a developer's key; a passport contributor's negative key is never told here), those who see the item now: never-do
    5 (an organization's item, its active members alone) and the security-sensitive mark (its deciders alone until the release that carried
    it is recorded)."""
    keep = {int(p) for p in people if p is not None and int(p) > 0}
    if it.get("security_sensitive") and not it.get("released_in"):
        keep &= deciders
    if it.get("scope") != "protocol" and keep:
        from sqlalchemy import select
        from .. import models
        M, O = models.OrganizationMember, models.Organization
        members = (await db.execute(select(M.developer_id).join(O, O.id == M.organization_id).where(
            M.organization_id == it["organization_id"], M.developer_id.in_(sorted(keep)), M.is_active.is_(True),
            O.is_active.is_(True)))).scalars().all()
        keep &= {int(x) for x in members}
    return keep


async def _hand_keys(db: Any, item_id: str) -> List[int]:
    from sqlalchemy import text as _text
    return [int(r[0]) for r in (await db.execute(_text("SELECT person_key FROM backlog_hands WHERE item_id = :i"), {"i": item_id})).all()]


def _where(it: Mapping[str, Any], org_name: Optional[str]) -> str:
    return "the protocol's backlog" if it.get("scope") == "protocol" else f"{org_name or 'an organization'}'s backlog"


async def tell(db: Any, kind: str, item_id: str, *, actor_key: Optional[int] = None) -> int:
    """One of the three notices for an item, after the act that caused it committed; never undoes that act (a notice that cannot be sent is
    logged and counted by push_notify, never raised). The person who acted is not told of their own act. Returns how many were told."""
    try:
        it = await _load(db, item_id)
        deciders = await deciders_of(db, it)
        if kind == NOTICE_PROPOSED:
            people: Iterable[Any] = deciders
        elif kind == NOTICE_SCHEDULED:
            people = await _hand_keys(db, it["id"])
        elif kind == NOTICE_DONE:
            people = [it.get("proposer_key"), *await _hand_keys(db, it["id"])]
        else:
            raise ValueError(f"no backlog notice {kind!r}")
        to = await _who_may_see(db, it, people, deciders) - ({int(actor_key)} if actor_key is not None else set())
        if not to:
            return 0
        org_name = (await _org_names(db, [it["organization_id"]])).get(str(it["organization_id"])) if it.get("organization_id") else None
        name, where = str(it["title"])[:120], _where(it, org_name)
        if kind == NOTICE_PROPOSED:
            title, message = "Backlog: an item to decide", f"“{name}” was proposed for {where}. You decide it: accept it or drop it."
        elif kind == NOTICE_SCHEDULED:
            row = await _order_row(db, it.get("order_id"))
            bounty = f"{Decimal(str(row['bounty'])).normalize():f} {row['currency'] or ''}".strip() if row is not None else None
            title = "Backlog: an item you would take is scheduled"
            message = (f"“{name}” in {where} is scheduled: its Guild order is open" + (f", its bounty {bounty}" if bounty is not None else "")
                       + ". Bid on it, or propose a change for it.")
        else:
            release = it.get("released_in")
            title = "Backlog: an item is done"
            message = f"“{name}” in {where} is done" + (f": it shipped in {release}." if release else ": its change merged and its order paid.")
        from ..background_tasks import push_notify
        await push_notify.notify(kind, sorted(to), title=title, message=message, tags="memo")
        return len(to)
    except Exception:  # noqa: BLE001: a notice never undoes the act that committed before it
        logger.warning("[BACKLOG] the %s notice for %s was not sent", kind, item_id, exc_info=True)
        return 0
