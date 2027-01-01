"""
Organizations and Teams API Router

Provides REST API endpoints for managing organizations, teams, and memberships.
"""

from typing import List, Optional, Dict, Any, Annotated, NamedTuple, Union
import logging
import types
from fastapi import APIRouter, Depends, File, HTTPException, Query, Path, Body, Security, Header, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, EmailStr, field_validator

from agentvault_registry.core.web_address import web_address_or_empty
from sqlalchemy import text as sa_text
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry.database import get_db
from agentvault_registry.identifiers import is_kept_account
from agentvault_registry.models import Developer, Organization, Team, OrganizationMember, TeamMember
from agentvault_registry.services.organization_service import (
    OrganizationService,
    TeamService,
    TeamNameTaken,
    InvitationService
)
from agentvault_registry.security import get_current_developer, get_current_developer_optional, get_current_actor_for_read
from agentvault_registry.security import get_current_actor_for_read_or_key
from agentvault_registry.services import org_actor
from agentvault_registry.services.org_audit import audited, body_names, names_of, result_id   # V0669 T6: the organization's audit trail at every door
from agentvault_registry.services import org_mark
from agentvault_registry.services import org_books
from agentvault_registry.services import guild_questions, work_proposals, work_steps
from agentvault_registry.services import work_types as _work_types   # V0677 77-A10: an organization's order names its test at the door
from agentvault_registry.core.caller_errors import internal_detail   # V0653 (am) item 2: no exception text

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/organizations",
    # §pass56 PR-5+PR-6: tags= dropped; main.py:include_router supplies "Organizations"
    responses={404: {"description": "Not found"}},
)


# --- Pydantic Models ---

class OrganizationCreate(BaseModel):
    """Schema for creating an organization."""
    name: str = Field(..., min_length=3, max_length=255, description="Organization name")
    description: Optional[str] = Field(None, max_length=1000, description="Organization description")
    website: Optional[str] = Field(None, max_length=500, description="Organization website URL")
    logo_url: Optional[str] = Field(None, max_length=500, description="Organization logo URL")
    settings: Optional[Dict[str, Any]] = Field(default_factory=dict, description="Organization settings")

    # §FESUITE 135: the website is a link everyone who opens the organization can press; only http(s) is stored
    @field_validator("website")
    @classmethod
    def _website(cls, v):
        return web_address_or_empty(v, "website")


class OrganizationUpdate(BaseModel):
    """Schema for updating an organization."""
    name: Optional[str] = Field(None, min_length=3, max_length=255)
    description: Optional[str] = Field(None, max_length=1000)
    website: Optional[str] = Field(None, max_length=500)
    logo_url: Optional[str] = Field(None, max_length=500)
    settings: Optional[Dict[str, Any]] = None

    @field_validator("website")
    @classmethod
    def _website(cls, v):
        return web_address_or_empty(v, "website")


class OrganizationResponse(BaseModel):
    """Schema for organization response."""
    id: str
    name: str
    slug: str
    owner_id: int
    description: Optional[str]
    website: Optional[str]
    logo_url: Optional[str]
    created_at: str
    updated_at: str
    is_active: bool
    settings: Dict[str, Any]
    limits: Dict[str, int]
    member_count: Optional[int] = None
    team_count: Optional[int] = None
    agent_count: Optional[int] = None    # V0669 T6: the agents assigned to the organization (it answered null while 7 were assigned)
    # §ORGPOCKET (2026-08-28) — what the caller IS here, and whether something is
    # waiting on them. Both were only knowable by extra per-org round trips.
    my_role: Optional[str] = None
    pending_owner_is_me: Optional[bool] = None
    # V0657 (b), item 3: the logo this registry hosts for the organization (a path on this registry's own origin), or
    # None. `logo_url` is kept for the record but no longer shown: a link to another host showed every viewer to it.
    logo: Optional[str] = None
    # V0657 (b), item 2: whether the organization is listed (its name in public, its mark on its agents' cards)
    listed: bool = False
    # V0691 91-OL: its own look after its vote, as its members read it (services/org_look.look: only what the checker accepts today; the welcome is theirs)
    look: Optional[Dict[str, Any]] = None


class TeamCreate(BaseModel):
    """Schema for creating a team."""
    name: str = Field(..., min_length=3, max_length=255, description="Team name")
    description: Optional[str] = Field(None, max_length=1000, description="Team description")
    permissions: Optional[List[str]] = Field(
        default=["read_agents", "create_agents"],
        description="Team permissions"
    )


class TeamUpdate(BaseModel):
    """Schema for updating a team."""
    name: Optional[str] = Field(None, min_length=3, max_length=255)
    description: Optional[str] = Field(None, max_length=1000)
    permissions: Optional[List[str]] = None


class TeamResponse(BaseModel):
    """Schema for team response."""
    id: str
    organization_id: str
    name: str
    description: Optional[str]
    created_at: str
    updated_at: str
    is_active: bool
    permissions: List[str]
    member_count: Optional[int] = None
    # §ORGLIFE T4 — who is actually in this team, on the card. The count was already
    # here; the names were behind a modal, so a teams tab could not answer the first
    # question anyone asks of a team. Capped at the card's width by the caller.
    member_names: List[str] = []


class MemberInvite(BaseModel):
    """Schema for inviting a member."""
    email: EmailStr = Field(..., description="Email address to invite")
    role: str = Field("member", pattern="^(admin|member|guest)$", description="Role for the invited member")


class MemberResponse(BaseModel):
    """Schema for member response."""
    id: str
    developer_id: int
    developer_name: str
    developer_email: str
    role: str
    joined_at: str
    is_active: bool
    # V0650 (l): named by the owner to decide the approval requests agents post in the org's room.
    can_approve: bool = False


class MemberApproverUpdate(BaseModel):
    """V0650 (l): name (or un-name) a member as an approver of the org room's approval requests (owner only)."""
    can_approve: bool = Field(..., description="May this member decide the approval requests agents post in the "
                                               "organization's room")


class TeamMemberAdd(BaseModel):
    """Schema for adding a team member."""
    developer_id: int = Field(..., description="Developer ID to add to team")
    role: str = Field("member", pattern="^(lead|member)$", description="Role in the team")


class MemberRoleUpdate(BaseModel):
    """Schema for changing a member's org role. 'owner' is deliberately not
    settable — ownership moves via transfer, never a role edit."""
    role: str = Field(..., pattern="^(admin|member|guest)$", description="New role for the member")


class OwnershipTransferCreate(BaseModel):
    """E1a — owner offers the org to an existing active ADMIN member."""
    to_developer_id: int = Field(..., description="Developer ID of the admin member to offer ownership to")


class OwnershipTransferRespond(BaseModel):
    """E1a — the offered developer accepts or declines."""
    accept: bool = Field(..., description="true = accept ownership (and its liability), false = decline")


# --- Helper Functions ---

async def get_organization_with_permission(
    org_id: str,
    developer: Developer,
    db: AsyncSession,
    required_role: Optional[str] = None
) -> Organization:
    """Get organization and verify developer has permission."""
    
    org = await OrganizationService.get_organization(db, org_id)
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")
    
    has_permission = await OrganizationService.check_member_permission(
        db, org_id, developer.id, required_role
    )
    
    if not has_permission:
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    
    return org


async def _logo_paths(db: AsyncSession, org_ids: List[str]) -> Dict[str, Optional[str]]:
    """V0657 (b): the hosted logo's path for each organization (one query for a page)."""
    ids = [str(i) for i in org_ids if i]
    if not ids:
        return {}
    try:
        rows = (await db.execute(sa_text(
            "SELECT organization_id, sha256 FROM organization_logos WHERE organization_id = ANY(:ids)"),
            {"ids": ids})).fetchall()
    except Exception as e:  # noqa: BLE001 — a missing logo never fails an organization's read
        logger.warning("organization logos unreadable: %s", e)
        return {}
    return {str(r[0]): org_mark.logo_path(str(r[0]), r[1]) for r in rows}


def _public_website(v: Optional[str]) -> Optional[str]:
    """An organization's website as a public list may show it: an http(s) address, else nothing (a row from before the
    website was checked may hold anything)."""
    try:
        return web_address_or_empty(v, "website") or None
    except ValueError:
        return None


def _sql_transparent(alias: str) -> str:
    """V0657 (b), polish 10: the one opt-in test both public listings ask (the JSON boolean true only, as
    org_policy.transparency_public reads it); discover/firms matched the string "true" as well."""
    from agentvault_registry.services.org_policy import sql_transparency_public
    return sql_transparency_public(alias)


def _listed(org) -> bool:
    from agentvault_registry.services.org_policy import listed_public
    return listed_public(getattr(org, "settings", None))


def _look(org, *, members: bool) -> Dict[str, Any]:
    """V0691 91-OL: the organization's own look after its vote, as the checker accepts it today (services/org_look). `members`: the reader is one
    of its members, the only readers of its welcome."""
    from agentvault_registry.services import org_look
    return org_look.look(getattr(org, "settings", None), members=members, own=org_look.own_names(), org_name=getattr(org, "name", None))


# The caller of a route an agent may use as well (V0657 (b), item 8): a person's login or key, or an agent's token. What
# each may do is org_actor.org_authority's: a person by the membership role, an agent by its live organization grant.
OrgCaller = Annotated[dict, Depends(get_current_actor_for_read_or_key)]

async def _agent_counts(db: AsyncSession, org_ids: List[str]) -> Dict[str, int]:
    """V0669 T6: {organization id: agents assigned to it}, one grouped query for the whole list. GET /organizations/{id} answered agent_count null while 7 agents were assigned."""
    if not org_ids:
        return {}
    rows = (await db.execute(sa_text(
        "SELECT organization_id, count(*) AS n FROM agents WHERE organization_id = ANY(:ids) GROUP BY organization_id"), {"ids": list(org_ids)})).all()
    return {str(r[0]): int(r[1]) for r in rows}




async def _authority(db: AsyncSession, org_id: str, actor: dict, people: Optional[str], agents: Optional[str] = None,
                     *, people_only: bool = False):
    """(org, who). `people` is the role a person needs (None: any member), `agents` the level an agent needs (defaults
    to the people's)."""
    need = agents if (actor.get("kind") == "agent" and agents) else (people or "guest")
    return await org_actor.org_authority(db, org_id, actor, need, people_only=people_only)


async def _inviter(db: AsyncSession, org, who: "org_actor.OrgActor"):
    """(invited_by developer id, the name the mail gives). A person invites as themself; an agent's invitation is
    recorded under its owner (the person liable for it) and the mail names the agent and its organization."""
    if who.kind == "developer":
        return who.developer.id, None
    row = (await db.execute(sa_text(
        "SELECT a.creator_developer_id, c.name FROM agents a LEFT JOIN agent_cards c ON c.agent_did = a.did "
        "AND (c.card_data#>>'{federation_metadata,source_registry}') IS NULL WHERE a.did = :d LIMIT 1"),
        {"d": who.agent_did})).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    name = (row[1] or "").strip() or who.agent_did
    return int(row[0]), f"{name}, an agent of {org.name}"


# --- Organization Endpoints ---

@router.post("", response_model=OrganizationResponse)
async def create_organization(
    org_data: OrganizationCreate,
    current_developer: Annotated[Developer, Security(get_current_developer)],
    db: AsyncSession = Depends(get_db)
):
    """Create a new organization with the current user as owner."""

    # §OCOPTIN (2026-08-28): creation-time settings go through the SAME catalog
    # allowlist as PUT /settings — before this, create accepted any JSON and a
    # key nothing reads would echo back forever (the exact class §ORGPOCKET
    # closed on the PUT). This is what makes "opt in on firm creation" real:
    # {"public_transparency_opt_in": true} is a validated catalog key.
    if org_data.settings:
        from agentvault_registry.services import org_policy
        ok, err = org_policy.validate_org_settings_patch(org_data.settings)
        if not ok:
            raise HTTPException(status_code=422, detail=err)

    try:
        org = await OrganizationService.create_organization(
            db=db,
            name=org_data.name,
            owner=current_developer,
            description=org_data.description,
            website=org_data.website,
            logo_url=org_data.logo_url,
            settings=org_data.settings
        )
        
        return OrganizationResponse(
            id=org.id,
            name=org.name,
            slug=org.slug,
            owner_id=org.owner_id,
            description=org.description,
            website=org.website,
            logo_url=org.logo_url,
            created_at=org.created_at.isoformat(),
            updated_at=org.updated_at.isoformat(),
            is_active=org.is_active,
            settings=org.settings or {},
            limits=org.limits or {},
            member_count=1,  # Owner is the first member
            team_count=1,  # Default team created
            listed=_listed(org),
        )
    except Exception as e:
        logger.error(f"Internal error: {e}")
        raise HTTPException(status_code=400, detail="An internal error occurred")


@router.get("", response_model=List[OrganizationResponse])
async def list_organizations(
    current_developer: Annotated[Developer, Security(get_current_developer)],
    db: AsyncSession = Depends(get_db)
):
    """List all organizations the current user is a member of."""
    
    orgs = await OrganizationService.list_developer_organizations(
        db, current_developer.id
    )

    # §ORGPOCKET — counts and standing in TWO grouped queries for the whole list,
    # never one pair per org. `member_count`/`team_count` were declared on this
    # response (and non-optional in the FE type) while every row answered null.
    ids = [o.id for o in orgs]
    counts: Dict[str, Dict[str, int]] = {}
    roles: Dict[str, str] = {}
    if ids:
        from sqlalchemy import text as _sa_text
        mrows = (await db.execute(_sa_text(
            "SELECT organization_id, count(*) AS n FROM organization_members "
            "WHERE organization_id = ANY(:ids) AND is_active = true GROUP BY organization_id"
        ), {"ids": ids})).all()
        # §DOCSFIX D6-502 (2026-10-16): a deleted team keeps its row, inactive; it is not a team any more
        trows = (await db.execute(_sa_text(
            "SELECT organization_id, count(*) AS n FROM teams "
            "WHERE organization_id = ANY(:ids) AND is_active = true GROUP BY organization_id"
        ), {"ids": ids})).all()
        for oid, n in mrows:
            counts.setdefault(str(oid), {})["m"] = int(n)
        for oid, n in trows:
            counts.setdefault(str(oid), {})["t"] = int(n)
        rrows = (await db.execute(_sa_text(
            "SELECT organization_id, role FROM organization_members "
            "WHERE organization_id = ANY(:ids) AND developer_id = :d AND is_active = true"
        ), {"ids": ids, "d": current_developer.id})).all()
        for oid, role in rrows:
            roles[str(oid)] = str(role)
    logos = await _logo_paths(db, ids)

    return [
        OrganizationResponse(
            id=org.id,
            name=org.name,
            slug=org.slug,
            owner_id=org.owner_id,
            description=org.description,
            website=org.website,
            logo_url=org.logo_url,
            created_at=org.created_at.isoformat(),
            updated_at=org.updated_at.isoformat(),
            is_active=org.is_active,
            settings=org.settings or {},
            limits=org.limits or {},
            member_count=counts.get(org.id, {}).get("m", 0),
            team_count=counts.get(org.id, {}).get("t", 0),
            # ownership is the org column, not a membership row: an owner who was
            # never inserted into organization_members is still the owner.
            my_role=("owner" if org.owner_id == current_developer.id
                     else roles.get(org.id)),
            pending_owner_is_me=(getattr(org, "pending_owner_id", None) == current_developer.id),
            logo=logos.get(str(org.id)),
            listed=_listed(org),
            look=_look(org, members=True),
        )
        for org in orgs
    ]


@router.get("/{org_id}", response_model=OrganizationResponse)
async def get_organization(
    actor: OrgCaller,
    org_id: str = Path(..., description="Organization ID"),
    db: AsyncSession = Depends(get_db)
):
    """Get organization details by ID: a member, or an agent holding the organization's authority (V0657 (b))."""

    org, _who = await _authority(db, org_id, actor, None)
    
    # Get counts
    org_with_relations = await OrganizationService.get_organization(
        db, org_id, include_members=True, include_teams=True
    )
    
    return OrganizationResponse(
        id=org.id,
        name=org.name,
        slug=org.slug,
        owner_id=org.owner_id,
        description=org.description,
        website=org.website,
        logo_url=org.logo_url,
        created_at=org.created_at.isoformat(),
        updated_at=org.updated_at.isoformat(),
        is_active=org.is_active,
        settings=org.settings or {},
        limits=org.limits or {},
        # §DOCSFIX D6-502: active rows only, as the list route counts them (a deleted team keeps an inactive row)
        member_count=sum(1 for m in org_with_relations.members if m.is_active) if org_with_relations else 0,
        team_count=sum(1 for t in org_with_relations.teams if t.is_active) if org_with_relations else 0,
        agent_count=(await _agent_counts(db, [str(org.id)])).get(str(org.id), 0),
        logo=(await _logo_paths(db, [org.id])).get(str(org.id)),
        listed=_listed(org),
        look=_look(org, members=True),
    )


@router.get("/slug/{slug}", response_model=OrganizationResponse)
async def get_organization_by_slug(
    slug: str = Path(..., description="Organization slug"),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """Get organization details by slug."""
    
    org = await OrganizationService.get_organization_by_slug(db, slug)
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")
    
    # Check permission
    has_permission = await OrganizationService.check_member_permission(
        db, org.id, current_developer.id
    )
    
    if not has_permission:
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    
    return OrganizationResponse(
        id=org.id,
        name=org.name,
        slug=org.slug,
        owner_id=org.owner_id,
        description=org.description,
        website=org.website,
        logo_url=org.logo_url,
        created_at=org.created_at.isoformat(),
        updated_at=org.updated_at.isoformat(),
        is_active=org.is_active,
        settings=org.settings or {},
        limits=org.limits or {},
        logo=(await _logo_paths(db, [org.id])).get(str(org.id)),
        listed=_listed(org),
    )


@router.put("/{org_id}", response_model=OrganizationResponse)
@audited("OrganizationUpdated", extra=body_names("org_update"))
async def update_organization(
    actor: OrgCaller,
    org_id: str = Path(..., description="Organization ID"),
    org_update: OrganizationUpdate = Body(...),
    db: AsyncSession = Depends(get_db)
):
    """Update organization details (requires admin or owner role). `settings`, when given, is a partial patch
    validated and merged exactly as `PUT /{org_id}/settings` does it.

    \f
    §SECFIX D6-492 (2026-10-16): `settings` here REPLACED organizations.settings wholesale with no validation at all:
    keys outside the catalog, values outside it, an intake agent outside the organization, a key another door owns
    (room_assistant_present), or {} wiping every setting the organization had."""

    # V0657 (b), item 8: a person by the admin role, an agent by the organization's owner authority (its settings)
    current, who = await _authority(db, org_id, actor, "admin", "owner")
    fields = org_update.model_dump(exclude_unset=True)
    patch = fields.pop("settings", None)
    was_name, was_listed = current.name, _listed(current)
    if patch is not None:
        fields["settings"] = await _merged_settings(db, current, org_id, patch, who)
    # the mark its agents' cards carry moves when the name or the listing does: touched in the same commit
    from agentvault_registry.services.org_policy import listed_public
    if (fields.get("name") not in (None, was_name)) or (
            "settings" in fields and listed_public(fields["settings"]) != was_listed):
        await org_mark.touch_org_cards_no_commit(db, org_id)

    org = await OrganizationService.update_organization(
        db, org_id, **fields
    )

    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")
    if who.kind == "agent":
        await org_actor.audit(db, who, "update", org_id, details={"fields": sorted(fields)})
    
    return OrganizationResponse(
        id=org.id,
        name=org.name,
        slug=org.slug,
        owner_id=org.owner_id,
        description=org.description,
        website=org.website,
        logo_url=org.logo_url,
        created_at=org.created_at.isoformat(),
        updated_at=org.updated_at.isoformat(),
        is_active=org.is_active,
        settings=org.settings or {},
        limits=org.limits or {},
        logo=(await _logo_paths(db, [org.id])).get(str(org.id)),
        listed=_listed(org),
    )


async def _refuse_agent_limits(db: AsyncSession, who, org_id: str, current: Any, patch: Any, *, entry_only: bool = False) -> None:
    """V0674 74-TO: an agent's write to the spend limits only tightens (org_policy.agent_limit_refusal). A refusal is on the organization's audit
    trail (`org.settings_refused`, outcome denied) and answers 403 naming the rule; nothing is written. A person's write is never asked."""
    if who is None or who.kind != "agent":
        return
    from agentvault_registry.services import org_policy
    why = org_policy.agent_limit_refusal(current, patch, entry_only=entry_only)
    if why:
        await org_actor.audit(db, who, "settings_refused", org_id, outcome="denied",
                              details={"keys": sorted(k for k in (patch or {}) if str(k).startswith("procurement_limit")), "reason": why})
        raise HTTPException(status_code=403, detail=why)


PRESENCE_OWNER_RULE = "presence for approval cards (chat_approvals.presence) is set by the organization's owner, a person"


async def _refuse_presence_write(db: AsyncSession, who, org_id: str, current: Any, patch: Any) -> None:
    """V0674 74-CP: `chat_approvals.presence` is the owner's, a person's: a CHANGE of it by an agent (whatever its grant), an admin person or a
    member is refused 403 and nothing is written; a value below the frame's floor (CHAT_APPROVAL_PRESENCE) is refused 422, because an
    organization asks for more presence than the frame, never less (chat_approvals.presence_policy takes the stricter either way). A patch
    that repeats the stored value changes nothing and passes (the console's settings form saves every field it shows)."""
    if not isinstance(patch, dict) or "chat_approvals" not in patch:
        return
    block = patch.get("chat_approvals") if isinstance(patch.get("chat_approvals"), dict) else {}
    stored = (((current or {}).get("chat_approvals") or {}) if isinstance((current or {}).get("chat_approvals"), dict) else {}).get("presence")
    if str(block.get("presence") or "") == str(stored or ""):
        return
    if who is None or who.kind != "developer" or who.level != "owner":
        if who is not None and who.kind == "agent":
            await org_actor.audit(db, who, "settings_refused", org_id, outcome="denied",
                                  details={"keys": ["chat_approvals"], "reason": PRESENCE_OWNER_RULE})
        raise HTTPException(status_code=403, detail=PRESENCE_OWNER_RULE)
    from agentvault_registry.services import chat_approvals as _ca
    asked = str(block.get("presence") or "")
    floor = _ca.registry_presence()
    if asked and _ca._PRESENCE_RANK.get(asked, 0) < _ca._PRESENCE_RANK.get(floor, 0):
        raise HTTPException(status_code=422, detail=(
            f"this registry's floor for approval presence is {floor} (CHAT_APPROVAL_PRESENCE): an organization can ask for more "
            f"presence than the registry, never less ({asked!r} asked)"))


async def _merged_settings(db: AsyncSession, org: Organization, org_id: str, patch: Any, who=None) -> Dict[str, Any]:
    """`org`'s settings with `patch` applied: the one way organizations.settings is written, for PUT /{org_id}/settings
    and the `settings` of PUT /{org_id}. The patch is validated against the catalog (org_policy, 422 on refusal), the
    intake agent against the database, then deep-merged (liability by sub-key). Keys the patch does not name are kept,
    those another door owns (room_assistant_present) included."""
    from agentvault_registry.services import org_policy
    ok, err = org_policy.validate_org_settings_patch(patch)
    if not ok:
        raise HTTPException(status_code=422, detail=err)
    # §FIRMHIRE — intake_agent_did has a DB half the pure validator can't check:
    # it must be an ACTIVE agent ASSIGNED to THIS org (empty clears the door).
    intake = patch.get("intake_agent_did")
    if intake:
        row = (await db.execute(sa_text(
            "SELECT status, organization_id FROM agents WHERE did = :d"
        ), {"d": intake})).first()
        if not row:
            raise HTTPException(status_code=422, detail="intake_agent_did: agent not found")
        if str(row[0]).lower() != "active":
            raise HTTPException(status_code=422,
                                detail=f"intake_agent_did: agent is not active (status={row[0]})")
        if not row[1] or str(row[1]) != str(org_id):
            raise HTTPException(status_code=422,
                                detail="intake_agent_did: agent is not assigned to this organization")
    # V0670 70-C2: merged onto the row as it stands under its lock, never onto the copy read with the authority: two saves
    # of different keys at the same moment both land (the second waits for the first's commit and reads it)
    current = (await db.execute(select(Organization.settings).where(Organization.id == org_id).with_for_update())).scalar()
    await _refuse_agent_limits(db, who, org_id, current if isinstance(current, dict) else (org.settings or {}), patch)
    await _refuse_presence_write(db, who, org_id, current if isinstance(current, dict) else (org.settings or {}), patch)   # V0674 74-CP
    merged = dict(current if isinstance(current, dict) else (org.settings or {}))
    for k, v in patch.items():
        if k == "liability" and isinstance(v, dict):
            cur = dict(merged.get("liability") or {})
            cur.update(v)
            merged["liability"] = cur
        else:
            merged[k] = v
    return merged


async def _procurement_day(db: AsyncSession, org) -> dict:
    """The day budget and what is committed in the last 24 hours (services/org_treasury.day_committed, the sum the post's day check reads). The limit is None when none is
    set; committed is 0 for an organization without a treasury of its own."""
    from agentvault_registry.services import org_policy
    from agentvault_registry.services.org_treasury import day_committed
    limit = org_policy.procurement_day_limit(org.settings or {})
    treasury = getattr(org, "treasury_agent_did", None)
    committed = await day_committed(db, treasury) if treasury else 0
    return {"limit": None if limit is None else str(limit), "committed": str(committed), "window_hours": 24}


@router.get("/{org_id}/settings", summary="Org configurable settings + catalog + registry posture")
async def get_organization_settings(
    actor: OrgCaller,
    org_id: str = Path(..., description="Organization ID"),
    db: AsyncSession = Depends(get_db),
):
    """This org's configurable settings, the catalog of what an org admin may set, and the registry's
    current liability posture, so the UI can show that org policy is TIGHTEN-ONLY on top of it."""
    from agentvault_registry.services import org_policy
    from agentvault_registry.config import settings as app_settings
    from agentvault_registry.services.chat_approvals import registry_presence as _approval_floor
    org, _who = await _authority(db, org_id, actor, None)
    reg_mode = (getattr(app_settings, "LIABILITY_MODE", "off") or "off").lower()
    reg_thr = float(getattr(app_settings, "LIABILITY_PRESENCE_THRESHOLD_AVT", 0) or 0)
    # E1a — the pending ownership offer rides the settings payload (the Settings tab is
    # where the ownership card lives). Reading it here also self-retires an expired offer.
    pending = await OrganizationService.pending_transfer_state(db, org)
    return {
        "org_id": org.id,
        "settings": org.settings or {},
        "catalog": org_policy.ORG_SETTING_CATALOG,
        "registry": {"liability_mode": reg_mode, "presence_threshold_avt": reg_thr,
                     # V0674 74-CP: the floor an organization's chat_approvals.presence tightens on top of (CHAT_APPROVAL_PRESENCE)
                     "approval_presence": _approval_floor()},
        "owner_id": org.owner_id,
        "pending_ownership_transfer": pending,
        # V0669 T17: the commissioning budget per day beside what the organization's orders have committed in the last 24 hours (the post's own sum)
        "procurement_day": await _procurement_day(db, org),
    }


@router.put("/{org_id}/settings", summary="Update org configurable settings (admin/owner, tighten-only)")
@audited("OrganizationSettingsChanged", extra=lambda kw, out: {"keys": names_of(kw.get("patch"))})
async def update_organization_settings(
    actor: OrgCaller,
    org_id: str = Path(..., description="Organization ID"),
    patch: Dict[str, Any] = Body(..., description="Partial settings to merge (see the catalog from GET)"),
    db: AsyncSession = Depends(get_db),
):
    """Validate + deep-merge a settings PATCH into organizations.settings (admin/owner only; an agent needs the
    organization's owner authority). Liability is enforced TIGHTEN-ONLY at the gate regardless of what is stored; this
    validates shape + range. Turning the listing (`public_listing`) on or off moves the mark on the agents' cards."""
    org, who = await _authority(db, org_id, actor, "admin", "owner")
    was_listed = _listed(org)
    merged = await _merged_settings(db, org, org_id, patch, who)
    from agentvault_registry.services.org_policy import listed_public
    if listed_public(merged) != was_listed:
        await org_mark.touch_org_cards_no_commit(db, org_id)      # in the settings' own commit
    updated = await OrganizationService.update_organization(db, org_id, settings=merged)
    if not updated:
        raise HTTPException(status_code=404, detail="Organization not found")
    if who.kind == "agent":
        await org_actor.audit(db, who, "settings", org_id, details={"keys": sorted(patch or {})})
    return {"org_id": org_id, "settings": updated.settings or {}}


class ProcurementLimitIn(BaseModel):
    amount: Union[str, int, float] = Field(..., description="A decimal >= 0 in this registry's currency (0 = unlimited for this member or agent)")


# V0670 70-C2: ONE entry of procurement_limits per call, written by one UPDATE of the row, so two owners saving different
# entries at the same moment both land and a save of one entry touches no other (the whole PUT replaced the map, and its
# merge read the map before the other save's commit). The map is computed as jsonb from the row the UPDATE locks (Postgres
# re-reads a row another transaction changed before updating it) and stored back as the column's json; a value that is not
# a map is read as an empty one. Returns the stored settings, or None when no active organization has the id.
_LIMITS_MAP = ("CASE WHEN jsonb_typeof(COALESCE(settings::jsonb, '{}'::jsonb) -> 'procurement_limits') = 'object' "
               "THEN settings::jsonb -> 'procurement_limits' ELSE '{}'::jsonb END")
_SETTINGS_MAP = "CASE WHEN jsonb_typeof(settings::jsonb) = 'object' THEN settings::jsonb ELSE '{}'::jsonb END"


async def _write_procurement_limit(db: AsyncSession, org_id: str, key: str, amount: Optional[str]) -> Optional[Dict[str, Any]]:
    entry = (f"{_LIMITS_MAP} || jsonb_build_object(CAST(:k AS text), CAST(:v AS text))" if amount is not None
             else f"{_LIMITS_MAP} - CAST(:k AS text)")
    params = {"o": org_id, "k": key, **({"v": amount} if amount is not None else {})}
    row = (await db.execute(sa_text(
        f"UPDATE organizations SET settings = jsonb_set({_SETTINGS_MAP}, '{{procurement_limits}}', {entry})::json, "
        "updated_at = now() WHERE id = :o AND is_active = true RETURNING settings::text"), params)).first()
    if row is None:
        return None
    import json as _json
    return _json.loads(row[0]) if row[0] else {}


def _limit_key(key: str) -> str:
    """The entry's key as the map holds it (a member's developer id or an agent's DID), refused in the map's own words."""
    from agentvault_registry.services import org_policy
    k = (key or "").strip()
    ok, err = org_policy.validate_org_settings_patch({"procurement_limits": {k: "0"}})
    if not ok:
        raise HTTPException(status_code=422, detail=err)
    return k


@router.put("/{org_id}/settings/procurement-limits/{key}",
            summary="Set ONE procurement limit (admin/owner): a member's developer id or an agent's DID -> per-transaction cap")
@audited("OrganizationSettingsChanged", extra=lambda kw, out: {"keys": ["procurement_limits"], "entry": str(kw.get("key") or "")})
async def set_procurement_limit(
    actor: OrgCaller,
    org_id: str = Path(..., description="Organization ID"),
    key: str = Path(..., max_length=120, description="A member's developer id, or one of the organization's agents' DID"),
    body: ProcurementLimitIn = Body(...),
    db: AsyncSession = Depends(get_db),
):
    """Set one entry of `procurement_limits` and no other: the per-transaction cap on treasury draws by this member, or on
    the work this agent commissions for the organization (0 = unlimited for it). Two saves of different entries at the same
    moment both land; two saves of the same entry leave one of them. The settings PUT still replaces the whole map."""
    from agentvault_registry.services import org_policy
    _org, who = await _authority(db, org_id, actor, "admin", "owner")
    k = _limit_key(key)
    amount = str(body.amount).strip()
    ok, err = org_policy.validate_org_settings_patch({"procurement_limits": {k: amount}})
    if not ok:
        raise HTTPException(status_code=422, detail=err)
    if who.kind == "agent":                                    # V0674 74-TO: read under the row's lock, as the write below takes it
        cur = (await db.execute(select(Organization.settings).where(Organization.id == org_id).with_for_update())).scalar()
        await _refuse_agent_limits(db, who, org_id, cur, {"procurement_limits": {k: amount}}, entry_only=True)
    stored = await _write_procurement_limit(db, org_id, k, amount)
    if stored is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    if who.kind == "agent":
        await org_actor.audit(db, who, "settings", org_id, details={"keys": ["procurement_limits"], "entry": k})
    await db.commit()
    return {"org_id": org_id, "key": k, "amount": amount, "settings": stored}


@router.delete("/{org_id}/settings/procurement-limits/{key}",
               summary="Remove ONE procurement limit (admin/owner); the default binds that member or agent again")
@audited("OrganizationSettingsChanged", extra=lambda kw, out: {"keys": ["procurement_limits"], "entry": str(kw.get("key") or "")})
async def remove_procurement_limit(
    actor: OrgCaller,
    org_id: str = Path(..., description="Organization ID"),
    key: str = Path(..., max_length=120, description="A member's developer id, or one of the organization's agents' DID"),
    db: AsyncSession = Depends(get_db),
):
    """Remove one entry of `procurement_limits` and no other (the default binds that member or agent again). Removing an
    entry the map does not hold answers `removed: false`, so a retry is safe."""
    _org, who = await _authority(db, org_id, actor, "admin", "owner")
    k = _limit_key(key)
    before = (await db.execute(select(Organization.settings).where(Organization.id == org_id).with_for_update())).scalar()
    held = isinstance(before, dict) and isinstance(before.get("procurement_limits"), dict) and k in before["procurement_limits"]
    if held and who.kind == "agent":                           # V0674 74-TO: removing an entry lets the default bind: a person decides
        await _refuse_agent_limits(db, who, org_id, before, {"procurement_limits": {}})
    stored = await _write_procurement_limit(db, org_id, k, None)
    if stored is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    if who.kind == "agent":
        await org_actor.audit(db, who, "settings", org_id, details={"keys": ["procurement_limits"], "entry": k})
    await db.commit()
    return {"org_id": org_id, "key": k, "removed": bool(held), "settings": stored}


@router.delete("/{org_id}")
async def delete_organization(
    org_id: str = Path(..., description="Organization ID"),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """Delete an organization (requires owner role)."""
    
    org = await get_organization_with_permission(
        org_id, current_developer, db
    )
    
    # Only owner can delete
    if org.owner_id != current_developer.id:
        raise HTTPException(status_code=403, detail="Only the owner can delete the organization")

    # E1b — the corporate-death sequence. Deletion is refused while money would be
    # stranded: a non-delisted AGORA listing keeps its own governed purse, and a funded
    # org treasury is keyless, so a deactivated org would put its balance beyond every
    # user-facing rail. The 409 detail is a checklist the FE renders verbatim.
    from agentvault_registry.services import org_treasury as org_treasury_svc
    blockers = await org_treasury_svc.org_treasury_blockers(db, org_id)
    if blockers:
        raise HTTPException(status_code=409, detail={
            "message": "Organization cannot be deleted yet: resolve these first",
            "blockers": blockers,
        })

    # Teardown rides the SAME transaction the soft-delete commits: authority from a dead
    # org must die with it (the resolver also checks org liveness — belt and braces), and
    # agents must not keep pointing at a dead org. The zero-balance keyless treasury agent
    # and the treasury_agent_did column stay for audit; both are inert.
    from sqlalchemy import text as _text
    revoked = (await db.execute(_text(
        "UPDATE agent_delegation_grants SET revoked_at = now(), revoke_reason = 'org deleted' "
        "WHERE principal_type = 'org' AND (principal_ref = :ref_slug OR principal_ref = :ref_id) "
        "AND revoked_at IS NULL"
    ), {"ref_slug": f"org:{org.slug}", "ref_id": f"org:{org.id}"})).rowcount or 0
    # V0657 (b): its agents' cards move before they leave it, so every peer drops the organization's mark
    await org_mark.touch_org_cards_no_commit(db, org_id)
    unassigned = (await db.execute(_text(
        "UPDATE agents SET organization_id = NULL, team_id = NULL WHERE organization_id = :o"
    ), {"o": str(org_id)})).rowcount or 0

    success = await OrganizationService.delete_organization(db, org_id)

    if not success:
        raise HTTPException(status_code=500, detail="Failed to delete organization")

    logger.info("[ORG-DELETE] org=%s by dev=%s grants_revoked=%d agents_unassigned=%d",
                org_id, current_developer.id, revoked, unassigned)
    return {"message": "Organization deleted successfully",
            "grants_revoked": revoked, "agents_unassigned": unassigned}


# --- Team Endpoints ---

@router.post("/{org_id}/teams", response_model=TeamResponse)
@audited("OrganizationTeamCreated", extra=result_id("id"))
async def create_team(
    org_id: str = Path(..., description="Organization ID"),
    team_data: TeamCreate = Body(...),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """Create a new team within an organization (requires admin or owner role)."""
    
    await get_organization_with_permission(
        org_id, current_developer, db, required_role="admin"
    )
    
    try:
        team = await TeamService.create_team(
            db=db,
            organization_id=org_id,
            name=team_data.name,
            description=team_data.description,
            permissions=team_data.permissions
        )
        
        return TeamResponse(
            id=team.id,
            organization_id=team.organization_id,
            name=team.name,
            description=team.description,
            created_at=team.created_at.isoformat(),
            updated_at=team.updated_at.isoformat(),
            is_active=team.is_active,
            permissions=team.permissions or [],
            member_count=0
        )
    except TeamNameTaken as e:   # §MCPTEST30 (V0524): the name is taken by an active team: a conflict, not a bad request
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        # 2026-07-16: a ValueError here is a USER-facing validation rejection
        # (e.g. "Developer is already a team member", invalid/expired invitation
        # token) — surfacing str(e) instead of the generic "An internal error
        # occurred" tells the caller WHY the 400 happened. The tester was
        # (correctly) counting the masked message as a red because it looked
        # like a 500. Only ValueError is surfaced; bare Exception handlers stay
        # generic so genuine internals aren't leaked.
        logger.warning(f"Organization validation rejected: {e}")
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/{org_id}/teams", response_model=List[TeamResponse])
async def list_teams(
    org_id: str = Path(..., description="Organization ID"),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """List all teams in an organization."""
    
    await get_organization_with_permission(
        org_id, current_developer, db
    )
    
    teams = await TeamService.list_organization_teams(db, org_id)

    # §ORGLIFE T4 — ONE grouped query for every team's roster, replacing a
    # get_team(include_members=True) per team (an N+1 that only ever produced a
    # count). Names come from the same read, so the card can finally answer
    # "who is in this team" without opening the modal.
    rosters: Dict[str, List[str]] = {}
    counts: Dict[str, int] = {}
    if teams:
        from sqlalchemy import text as _text
        # §DOCSFIX D6-502 (2026-10-16): a member removed from a team keeps an inactive row; the roster is who is in it
        for tid, dname, demail, n in (await db.execute(_text(
            "SELECT tm.team_id, d.name, d.email, count(*) OVER (PARTITION BY tm.team_id) "
            "  FROM team_members tm JOIN developers d ON d.id = tm.developer_id "
            " WHERE tm.team_id = ANY(:tids) AND tm.is_active = true ORDER BY tm.team_id, tm.id"
        ), {"tids": [t.id for t in teams]})).fetchall():
            counts[str(tid)] = int(n)
            rosters.setdefault(str(tid), []).append(dname or (demail or "").split("@")[0])

    return [
        TeamResponse(
            id=team.id,
            organization_id=team.organization_id,
            name=team.name,
            description=team.description,
            created_at=team.created_at.isoformat(),
            updated_at=team.updated_at.isoformat(),
            is_active=team.is_active,
            permissions=team.permissions or [],
            member_count=counts.get(str(team.id), 0),
            member_names=rosters.get(str(team.id), [])[:6],
        )
        for team in teams
    ]


async def _team_of_org(db: AsyncSession, org_id: str, team_id: str):
    """§MCPTEST30 (2026-10-01): the team a route acts on, refused unless it belongs to the org whose authority the route
    checked. Without it, the routes below took the caller's role in org_id and acted on team_id of ANY org (the read
    and the delete already asked this; the update asked it after it had written, the member routes never)."""
    team = await TeamService.get_team(db, team_id)
    if not team or team.organization_id != org_id:
        raise HTTPException(status_code=404, detail="Team not found")
    return team


@router.get("/{org_id}/teams/{team_id}", response_model=TeamResponse)
async def get_team(
    org_id: str = Path(..., description="Organization ID"),
    team_id: str = Path(..., description="Team ID"),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """Get team details by ID."""
    
    await get_organization_with_permission(
        org_id, current_developer, db
    )
    
    team = await TeamService.get_team(db, team_id, include_members=True)
    
    if not team or team.organization_id != org_id:
        raise HTTPException(status_code=404, detail="Team not found")
    
    return TeamResponse(
        id=team.id,
        organization_id=team.organization_id,
        name=team.name,
        description=team.description,
        created_at=team.created_at.isoformat(),
        updated_at=team.updated_at.isoformat(),
        is_active=team.is_active,
        permissions=team.permissions or [],
        member_count=sum(1 for m in team.members if m.is_active) if team.members else 0  # §DOCSFIX D6-502
    )


@router.put("/{org_id}/teams/{team_id}", response_model=TeamResponse)
@audited("OrganizationTeamUpdated")
async def update_team(
    org_id: str = Path(..., description="Organization ID"),
    team_id: str = Path(..., description="Team ID"),
    team_update: TeamUpdate = Body(...),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """Update team details (requires admin or owner role)."""
    
    await get_organization_with_permission(
        org_id, current_developer, db, required_role="admin"
    )
    # §MCPTEST30 (2026-10-01): the team must belong to the org whose authority was just checked, BEFORE the write.
    # The check used to follow update_team, which commits: an admin of ANY org (anyone can found one) rewrote another
    # org's team (name, description, permissions) and was answered 404, as if refused.
    await _team_of_org(db, org_id, team_id)
    
    try:
        team = await TeamService.update_team(
            db, team_id, **team_update.model_dump(exclude_unset=True)
        )
    except TeamNameTaken as e:   # §MCPTEST30 (V0524)
        raise HTTPException(status_code=409, detail=str(e))
    
    if not team or team.organization_id != org_id:
        raise HTTPException(status_code=404, detail="Team not found")
    
    return TeamResponse(
        id=team.id,
        organization_id=team.organization_id,
        name=team.name,
        description=team.description,
        created_at=team.created_at.isoformat(),
        updated_at=team.updated_at.isoformat(),
        is_active=team.is_active,
        permissions=team.permissions or []
    )


@router.delete("/{org_id}/teams/{team_id}")
@audited("OrganizationTeamDeleted")
async def delete_team(
    org_id: str = Path(..., description="Organization ID"),
    team_id: str = Path(..., description="Team ID"),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """Delete a team (requires admin or owner role)."""
    
    await get_organization_with_permission(
        org_id, current_developer, db, required_role="admin"
    )
    
    # Get the team first to verify it belongs to this organization
    team = await TeamService.get_team(db, team_id)
    
    if not team or team.organization_id != org_id:
        raise HTTPException(status_code=404, detail="Team not found")
    
    # Check if it's the default team - don't allow deletion
    if team.name.lower() == "default team":
        raise HTTPException(status_code=400, detail="Cannot delete the default team")

    # V0666 D1: a team a code distribution names as its deciders is not deleted (never a silent fall back to the
    # organization's owners and admins); the line names another team, or none, first
    from agentvault_registry.services.code_distributions import team_in_use
    line = await team_in_use(db, team_id)
    if line:
        raise HTTPException(status_code=409, detail=f"the code distribution {line} names this team as its deciders: "
                                                    f"name another team (or none) on the line first")
    
    success = await TeamService.delete_team(db, team_id)
    
    if not success:
        raise HTTPException(status_code=500, detail="Failed to delete team")
    
    return {"message": "Team deleted successfully"}


# --- Member Management Endpoints ---

@router.get("/{org_id}/members", response_model=List[MemberResponse])
async def list_organization_members(
    actor: OrgCaller,
    org_id: str = Path(..., description="Organization ID"),
    db: AsyncSession = Depends(get_db)
):
    """List all members of an organization (a member, or an agent holding the organization's authority)."""

    await _authority(db, org_id, actor, None)
    
    # Need to eagerly load developer relationship for members
    from sqlalchemy.orm import selectinload
    from sqlalchemy import select
    
    stmt = select(Organization).where(
        Organization.id == org_id
    ).options(
        selectinload(Organization.members).selectinload(OrganizationMember.developer)
    )
    
    result = await db.execute(stmt)
    org = result.scalar_one_or_none()
    
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")
    
    members = []
    for member in org.members:
        if member.is_active:
            members.append(
                MemberResponse(
                    id=member.id,
                    developer_id=member.developer_id,
                    developer_name=member.developer.name,
                    developer_email=member.developer.email,
                    role=member.role,
                    joined_at=member.joined_at.isoformat(),
                    is_active=member.is_active,
                    can_approve=bool(getattr(member, "can_approve", False)),
                )
            )
    
    return members


@router.post("/{org_id}/invite")
async def invite_member(
    actor: OrgCaller,
    org_id: str = Path(..., description="Organization ID"),
    invite: MemberInvite = Body(...),
    db: AsyncSession = Depends(get_db)
):
    """Invite a new member to the organization (requires admin or owner role; an agent, the organization's admin
    authority: the mail names the agent, and its owner is recorded as the inviter)."""

    org, who = await _authority(db, org_id, actor, "admin")
    inviter_id, inviter_name = await _inviter(db, org, who)

    try:
        invitation, mail_sent = await InvitationService.create_invitation(
            db=db,
            organization_id=org_id,
            email=invite.email,
            role=invite.role,
            invited_by_id=inviter_id,
            inviter_name=inviter_name,
        )
        if who.kind == "agent":
            await org_actor.audit(db, who, "invite", org_id, target_type="invitation", target_id=str(invitation.id),
                                  details={"role": invite.role})
        
        return {
            # §FESUITE (V0594): what happened to the mail, said (it said "sent" whatever the send did); the invitation
            # stands either way, and without its mail the invited person has no link to accept it with
            "message": (f"Invitation sent to {invite.email}" if mail_sent
                        else f"Invitation created for {invite.email}, but its mail could not be sent"),
            "mail_sent": mail_sent,
            "invitation_id": invitation.id,
            # §ORGINVITE (2026-08-28) — `id` under its plain name too, so a caller
            # that has just invited someone can withdraw it without going back to
            # the list route. Additive; `invitation_id` stays for every existing
            # caller.
            "id": invitation.id,
            # ⚠ The token stays, DELIBERATELY and narrowly. It was added to make a
            # flow test pass ("ADD THIS LINE" is what the comment said) and the
            # API tester still reads it, so removing it here would break a suite
            # rather than close a hole: the caller is the org admin who created
            # this invitation seconds ago. It is recorded as a decision rather
            # than left as an artefact — and note that the LIST route added by
            # this batch deliberately does NOT carry it, because a list is what
            # ends up in a log, a screenshot or a support ticket.
            "token": invitation.token,
            "expires_at": invitation.expires_at.isoformat()
        }
    except ValueError as e:
        # 2026-07-16: a ValueError here is a USER-facing validation rejection
        # (e.g. "Developer is already a team member", invalid/expired invitation
        # token) — surfacing str(e) instead of the generic "An internal error
        # occurred" tells the caller WHY the 400 happened. The tester was
        # (correctly) counting the masked message as a red because it looked
        # like a 500. Only ValueError is surfaced; bare Exception handlers stay
        # generic so genuine internals aren't leaked.
        logger.warning(f"Organization validation rejected: {e}")
        raise HTTPException(status_code=400, detail=str(e))


def _invitation_status(row) -> str:
    """The status an invitation ACTUALLY has, which is not always the one stored.

    §ORGJOIN put this rule in the preview endpoint; §ORGINVITE needed the same
    answer in the list, so it lives in one place. A row past `expires_at` still
    says `pending` until somebody tries to accept it — the sweep that rewrites
    the column runs there and nowhere else. Two surfaces computing this
    separately is how a list ends up offering "withdraw" on an invitation the
    accept rail has already given up on.
    """
    from datetime import datetime, timezone
    status = str(getattr(row, "status", None) or "pending")
    exp = getattr(row, "expires_at", None)
    if status == "pending" and exp is not None and exp < datetime.now(timezone.utc):
        return "expired"
    return status


@router.get("/{org_id}/invitations", summary="Invitations this organization has sent")
async def list_organization_invitations(
    actor: OrgCaller,
    org_id: str = Path(..., description="Organization ID"),
    db: AsyncSession = Depends(get_db),
):
    """
    Who has been invited, and who has not answered: every invitation this organization has sent, with its status
    (owner or admin). The invitation token is never in this answer, since it is a bearer secret; a row is addressed
    by its `id`, which the withdraw route takes. The invitee's address is shown in full, so a typo can be spotted.

    \f
    Who has been invited, and who has not answered.

    §ORGINVITE (2026-08-28). There was no way to ask this. Measured: an owner who
    mistyped an address had no route and no screen that would show it, no way to
    withdraw it, and — because `create_invitation` refuses a second pending
    invitation for the same address — no way to send a correct one either. The
    address was simply held for seven days by an invitation nobody would receive.
    The members list cannot answer it: an invitation is not a membership until it
    is accepted, so `list_members` is reading a different table.

    🔴 THE TOKEN IS NEVER IN THIS PAYLOAD. It is a bearer secret — whoever holds
    it can accept the invitation from any account whose address matches — and a
    list is exactly the sort of thing that ends up in a log, a screenshot or a
    support ticket. The row is addressed by its `id`, and the withdraw route
    below takes that id. (`POST /{org_id}/invite` does return the token today,
    with a comment saying it was added to fix a flow test; that is the caller who
    just created it, and it is flagged in this batch's findings rather than
    changed underneath the tests that rely on it.)

    The invitee's ADDRESS is here in full, unlike the public preview, and that is
    deliberate: an org admin typed it. Masking it here would defeat the one thing
    the screen exists for — spotting the typo.
    """
    from sqlalchemy import select
    from agentvault_registry.models import OrganizationInvitation

    await _authority(db, org_id, actor, "admin")
    rows = (await db.execute(
        select(OrganizationInvitation)
        .where(OrganizationInvitation.organization_id == org_id)
        .order_by(OrganizationInvitation.created_at.desc())
        .limit(200)
    )).scalars().all()

    # invited-by as a NAME, resolved in one query rather than one per row
    inviter_ids = {r.invited_by for r in rows if r.invited_by is not None}
    names: Dict[int, str] = {}
    if inviter_ids:
        for d in (await db.execute(select(Developer).where(Developer.id.in_(inviter_ids)))).scalars().all():
            names[d.id] = getattr(d, "name", None) or getattr(d, "email", "") or ""

    return {
        "org_id": org_id,
        "invitations": [
            {
                "id": r.id,
                "email": r.email,
                "role": r.role,
                "status": _invitation_status(r),
                "invited_by": r.invited_by,
                "invited_by_name": names.get(r.invited_by),
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "expires_at": r.expires_at.isoformat() if r.expires_at else None,
                "accepted_at": r.accepted_at.isoformat() if getattr(r, "accepted_at", None) else None,
            }
            for r in rows
        ],
    }


@router.delete("/{org_id}/invitations/{invitation_id}", summary="Withdraw a pending invitation")
@audited("OrganizationInvitationRevoked")
async def revoke_organization_invitation(
    actor: OrgCaller,
    org_id: str = Path(..., description="Organization ID"),
    invitation_id: str = Path(..., description="Invitation id from the list route"),
    db: AsyncSession = Depends(get_db),
):
    """
    Withdraw an invitation that has not been answered yet. This also frees the address for a new invitation (a
    second pending invitation to the same address is refused). An invitee who follows a withdrawn link is told it
    was withdrawn. An accepted invitation answers 409: remove the membership with DELETE
    /api/v1/organizations/{org_id}/members/{developer_id} instead.

    \f
    Withdraw an invitation that has not been answered yet.

    `OrganizationInvitation.status` has listed `cancelled` in the model and its
    docstring since the table existed, and NOTHING in the codebase could set it —
    building a fixture for one required hand-written SQL. This makes the state
    reachable, and §ORGJOIN's page already renders it: an invitee who follows a
    withdrawn link is told *"This invitation was withdrawn."*

    Withdrawing also FREES THE ADDRESS. `create_invitation` refuses a second
    pending invitation for the same email, so until now a mistyped or lost
    invitation blocked that address for its full seven days. Cancel, then invite
    again — that is the repair path this route exists for.

    Only a live invitation can be withdrawn. An ACCEPTED one is a record of
    something that happened, not a pending act, and taking it back here would say
    nothing about the membership it produced — which is removed with
    `DELETE /{org_id}/members/{developer_id}`, a different decision with different
    consequences. Refused as a 409 that says which.
    """
    from sqlalchemy import select, and_
    from agentvault_registry.models import OrganizationInvitation

    _org, who = await _authority(db, org_id, actor, "admin")
    row = (await db.execute(
        select(OrganizationInvitation).where(and_(
            OrganizationInvitation.id == invitation_id,
            OrganizationInvitation.organization_id == org_id,   # scope: never another org's row
        ))
    )).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Invitation not found in this organization")

    effective = _invitation_status(row)
    if effective == "accepted":
        raise HTTPException(status_code=409, detail=(
            "That invitation was already accepted. Remove the member instead: "
            "DELETE /organizations/{org_id}/members/{developer_id}"))
    if effective == "cancelled":
        return {"id": row.id, "status": "cancelled", "already": True}

    row.status = "cancelled"
    await db.commit()
    logger.info("org %s: invitation %s withdrawn by %s %s", org_id, invitation_id, who.kind, who.ref)
    if who.kind == "agent":
        await org_actor.audit(db, who, "invitation_withdraw", org_id, target_type="invitation", target_id=invitation_id)
    return {"id": row.id, "email": row.email, "status": "cancelled", "already": False}


@router.get("/invitations/{token}", summary="Look at an invitation without accepting it")
async def preview_invitation(
    token: str = Path(..., description="Invitation token from the invitation email"),
    db: AsyncSession = Depends(get_db),
    viewer: Optional[Developer] = Depends(get_current_developer_optional),
):
    """
    What is behind an invitation link, without accepting it: its status, the organization and the role offered, and
    when it expires. Public: the caller holds the single-purpose token that was mailed to the invitee. The invitee's
    address is masked; a signed-in caller is told whether the invitation is addressed to them. An unknown or spent
    invitation is an answer, not an error.

    \f
    What is behind an invitation link, WITHOUT taking the decision for the person.

    §ORGJOIN (2026-08-28). Until now the only endpoint was POST .../accept, so any
    surface built on this API had to either accept blind on arrival or show the
    invitee nothing to decide about. Neither is acceptable for a link a stranger
    clicks out of an email: you are asked to join an organization, so you get to
    see WHICH one and as WHAT first.

    PUBLIC BY NECESSITY, and safe by the same reasoning invitation links have
    always used: the caller is holding a 43-character single-purpose token that
    was mailed to the invitee. Without a public read there is nothing to render
    before login, which is the state most invitees arrive in.

    ⚠ The invitee's address is MASKED. The holder of the token almost certainly
    knows it — it is their own mailbox — but "almost certainly" is not a reason
    to publish an address to whoever has the link. The hint is enough to answer
    the one question it exists for: *am I signed in as the wrong person?*

    Never raises for a bad token. An unknown or spent invitation is an ANSWER, not
    an error, and it has to arrive as a sentence the page can show.
    """
    # Local imports, matching this router's idiom (list_members does the same):
    # `select`, the datetime pair and the invitation model are not module-level here.
    # pyflakes named all four the moment this handler was written — py_compile
    # would have passed every one of them.
    from sqlalchemy import select, func, and_
    from agentvault_registry.models import OrganizationInvitation, OrganizationMember

    row = (await db.execute(
        select(OrganizationInvitation).where(OrganizationInvitation.token == token)
    )).scalar_one_or_none()
    if row is None:
        return {"valid": False, "status": "unknown"}

    status = _invitation_status(row)
    expires_at = row.expires_at

    org = (await db.execute(
        select(Organization).where(Organization.id == row.organization_id)
    )).scalar_one_or_none()

    email = str(row.email or "")
    local, _, domain = email.partition("@")
    hint = f"{local[:1]}{'•' * max(len(local) - 1, 1)}@{domain}" if local and domain else ""

    # "Is this invitation for ME?" is answered by the SERVER, which holds both
    # addresses, and never by comparing a masked hint to a local string — a page
    # that guesses at identity from an elided address will eventually guess wrong,
    # and this is the branch that decides whether someone is told to switch
    # accounts. `viewer` is optional precisely so the logged-out arrival, which is
    # the common one, still gets an answer.
    you_match = None
    already_member = None
    if viewer is not None:
        you_match = (str(getattr(viewer, "email", "") or "").lower() == email.lower())
        already_member = (await db.execute(
            select(func.count()).select_from(OrganizationMember).where(
                and_(OrganizationMember.organization_id == row.organization_id,
                     OrganizationMember.developer_id == viewer.id,
                     OrganizationMember.is_active == True)  # noqa: E712
            )
        )).scalar() > 0

    return {
        "valid": status == "pending",
        "status": status,                       # pending | accepted | expired | cancelled | unknown
        "organization_id": row.organization_id,
        "organization_name": (org.name if org else None),
        "role": row.role,
        "invited_email_hint": hint,
        "expires_at": expires_at.isoformat() if expires_at else None,
        "you_match": you_match,                 # null when nobody is signed in
        "already_member": already_member,       # null when nobody is signed in
    }


@router.post("/invitations/{token}/accept")
async def accept_invitation(
    token: str = Path(..., description="Invitation token"),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """Accept an invitation to join an organization."""
    
    try:
        member = await InvitationService.accept_invitation(
            db=db,
            token=token,
            developer=current_developer
        )
        
        return {
            "message": "Invitation accepted successfully",
            "organization_id": member.organization_id,
            "role": member.role
        }
    except ValueError as e:
        # 2026-07-16: a ValueError here is a USER-facing validation rejection
        # (e.g. "Developer is already a team member", invalid/expired invitation
        # token) — surfacing str(e) instead of the generic "An internal error
        # occurred" tells the caller WHY the 400 happened. The tester was
        # (correctly) counting the masked message as a red because it looked
        # like a 500. Only ValueError is surfaced; bare Exception handlers stay
        # generic so genuine internals aren't leaked.
        logger.warning(f"Organization validation rejected: {e}")
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{org_id}/teams/{team_id}/members")
@audited("OrganizationTeamMemberAdded")
async def add_team_member(
    org_id: str = Path(..., description="Organization ID"),
    team_id: str = Path(..., description="Team ID"),
    member_data: TeamMemberAdd = Body(...),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """Add a member to a team (requires admin or team lead role)."""
    
    await get_organization_with_permission(
        org_id, current_developer, db, required_role="admin"
    )
    await _team_of_org(db, org_id, team_id)   # §MCPTEST30: an admin of one org added members to any org's team
    # §MCPTEST30 (2026-10-01): the developer added must belong to THIS organization. Any id was accepted, and the team
    # roster (GET /{org}/teams) then printed that developer's name, or the local part of their e-mail: anybody who
    # founded an organization could read the name behind every developer id. One answer for an unknown id and a
    # non-member, so the refusal is no oracle either.
    in_org = (await db.execute(select(OrganizationMember.id).where(
        OrganizationMember.organization_id == org_id,
        OrganizationMember.developer_id == member_data.developer_id,
        OrganizationMember.is_active.is_(True)).limit(1))).first()
    if in_org is None:
        raise HTTPException(status_code=400, detail="That developer is not a member of this organization")
    
    try:
        member = await TeamService.add_team_member(
            db=db,
            team_id=team_id,
            developer_id=member_data.developer_id,
            role=member_data.role
        )
        
        return {
            "message": "Member added to team successfully",
            "member_id": member.id,
            "role": member.role
        }
    except ValueError as e:
        # 2026-07-16: a ValueError here is a USER-facing validation rejection
        # (e.g. "Developer is already a team member", invalid/expired invitation
        # token) — surfacing str(e) instead of the generic "An internal error
        # occurred" tells the caller WHY the 400 happened. The tester was
        # (correctly) counting the masked message as a red because it looked
        # like a 500. Only ValueError is surfaced; bare Exception handlers stay
        # generic so genuine internals aren't leaked.
        logger.warning(f"Organization validation rejected: {e}")
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/{org_id}/teams/{team_id}/members/{developer_id}")
@audited("OrganizationTeamMemberRemoved")
async def remove_team_member(
    org_id: str = Path(..., description="Organization ID"),
    team_id: str = Path(..., description="Team ID"),
    developer_id: int = Path(..., description="Developer ID to remove"),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """Remove a member from a team (requires admin or team lead role)."""
    
    await get_organization_with_permission(
        org_id, current_developer, db, required_role="admin"
    )
    await _team_of_org(db, org_id, team_id)   # §MCPTEST30: and removed them from any org's team
    
    success = await TeamService.remove_team_member(
        db=db,
        team_id=team_id,
        developer_id=developer_id
    )
    
    if not success:
        raise HTTPException(status_code=404, detail="Team member not found")
    
    return {"message": "Member removed from team successfully"}


@router.delete("/{org_id}/members/{developer_id}")
async def remove_org_member(
    actor: OrgCaller,
    org_id: str = Path(..., description="Organization ID"),
    developer_id: int = Path(..., description="Developer ID to remove"),
    db: AsyncSession = Depends(get_db)
):
    """Remove a member from an organization (requires admin role). Hard deletes for UniqueConstraint compatibility."""
    
    # V0657 (b), item 8: a person by the admin role, an agent by the organization's owner authority (the roles)
    org_row, who = await _authority(db, org_id, actor, "admin", "owner")
    
    try:
        success = await OrganizationService.remove_member(
            db=db,
            org_id=org_id,
            developer_id=developer_id
        )
    except ValueError as e:
        # 2026-07-16: a ValueError here is a USER-facing validation rejection
        # (e.g. "Developer is already a team member", invalid/expired invitation
        # token) — surfacing str(e) instead of the generic "An internal error
        # occurred" tells the caller WHY the 400 happened. The tester was
        # (correctly) counting the masked message as a red because it looked
        # like a 500. Only ValueError is surfaced; bare Exception handlers stay
        # generic so genuine internals aren't leaked.
        logger.warning(f"Organization validation rejected: {e}")
        raise HTTPException(status_code=400, detail=str(e))
    
    if not success:
        raise HTTPException(status_code=404, detail="Organization member not found")

    # §ORGLIFE L2 — leaving the org gives up the org's AUTHORITY, at the moment of
    # removal. An org: grant is a standing permission the organization extended to this
    # person's agents BECAUSE this person was in the org; when the membership row goes,
    # the basis for the grant goes with it. Measured before writing this: without it a
    # removed member's agent still resolved all ten org-only permissions — including
    # guild.bid_for_org, i.e. bidding for work in the organization's name (L1_FINDINGS.md).
    #
    # The ASSIGNMENT is deliberately left alone. It is a record — this agent did work for
    # this org — and destroying someone else's record on their way out is the silent sweep
    # §ORGJOIN refused. list_organization_agents() now reports the resulting state
    # (creator_is_member / org_authority) so the org can unassign deliberately.
    #
    # Scoped by creator AND this org, so it can never reach another org's grants or
    # another person's agents. begin_nested() because a bare except around failing SQL
    # leaves the transaction ABORTED and poisons everything after it (§ORGLEAK).
    try:
        async with db.begin_nested():
            revoked = (await db.execute(sa_text("""
                UPDATE agent_delegation_grants SET revoked_at = now(),
                       revoke_reason = 'member removed from organization'
                 WHERE principal_type = 'org'
                   AND principal_ref IN (:ref_slug, :ref_id)
                   AND revoked_at IS NULL
                   AND delegate_agent_did IN (
                        SELECT did FROM agents
                         WHERE creator_developer_id = :d AND organization_id = :o)
            """), {"ref_slug": f"org:{org_row.slug}", "ref_id": f"org:{org_row.id}",
                   "d": int(developer_id), "o": str(org_id)})).rowcount or 0
        await db.commit()
        if revoked:
            logger.info("[ORGLIFE] org=%s dev=%s org-grants revoked on removal: %d",
                        org_id, developer_id, revoked)
    except Exception as e:  # noqa: BLE001 — the member IS out; never fail removal over this
        logger.warning("[ORGLIFE] org-grant revoke failed for dev %s / org %s: %s",
                       developer_id, org_id, e)

    # §ORGLEAK — leaving the org leaves the org's ROOM, at the moment of removal.
    # resolve_membership() refuses an ex-member on the next touch regardless, so
    # this is not the security boundary; it is what makes the room disappear from
    # their list immediately instead of lingering until they tap it.
    try:
        await db.execute(sa_text("""
            UPDATE conversation_participants SET state = 'left'
            WHERE ptype = 'developer' AND developer_id = :d
              AND guest_seat = false   -- V0662: a member who is also a guest keeps the guest seat: only the membership ends
              AND conversation_id IN (
                SELECT id FROM conversations WHERE kind = 'org' AND org_id = :o)
        """), {"d": int(developer_id), "o": str(org_id)})
        await db.commit()
    except Exception as e:  # noqa: BLE001 — never fail the removal over the room
        logger.warning("org room detach failed for dev %s / org %s: %s",
                       developer_id, org_id, e)

    if who.kind == "agent":
        await org_actor.audit(db, who, "member_remove", org_id, target_type="developer", target_id=str(developer_id))
    return {"message": "Member removed from organization successfully"}


@router.put("/{org_id}/members/{developer_id}/role", response_model=MemberResponse)
async def update_org_member_role(
    actor: OrgCaller,
    org_id: str = Path(..., description="Organization ID"),
    developer_id: int = Path(..., description="Developer ID whose role to change"),
    role_data: MemberRoleUpdate = Body(...),
    db: AsyncSession = Depends(get_db)
):
    """Change a member's organization role (requires admin role; an agent, the organization's owner authority).

    The owner row is refused (400), since ownership is not a role edit, and an
    admin can grant at most 'admin', mirroring the invite clamp.
    """

    org, who = await _authority(db, org_id, actor, "admin", "owner")
    changed_by = who.developer_id if who.kind == "developer" else (await _inviter(db, org, who))[0]

    try:
        member = await OrganizationService.update_member_role(
            db=db,
            org_id=org_id,
            developer_id=developer_id,
            new_role=role_data.role,
            changed_by=changed_by,
        )
        if who.kind == "agent":
            await org_actor.audit(db, who, "member_role", org_id, target_type="developer", target_id=str(developer_id),
                                  details={"role": role_data.role})
    except ValueError as e:
        # USER-facing validation rejection (owner immutability, bad role) —
        # surface str(e), same convention as remove_org_member above.
        logger.warning(f"Organization validation rejected: {e}")
        raise HTTPException(status_code=400, detail=str(e))

    if not member:
        raise HTTPException(status_code=404, detail="Organization member not found")

    # The update path doesn't eager-load the developer relationship the
    # response needs — re-select with it (async lazy-load would raise).
    from sqlalchemy.orm import selectinload
    from sqlalchemy import select

    stmt = select(OrganizationMember).where(
        OrganizationMember.id == member.id
    ).options(selectinload(OrganizationMember.developer))
    member = (await db.execute(stmt)).scalar_one()

    return MemberResponse(
        id=member.id,
        developer_id=member.developer_id,
        developer_name=member.developer.name,
        developer_email=member.developer.email,
        role=member.role,
        joined_at=member.joined_at.isoformat(),
        is_active=member.is_active,
        can_approve=bool(getattr(member, "can_approve", False)),
    )


@router.put("/{org_id}/members/{developer_id}/approver", response_model=MemberResponse,
            summary="Name or un-name an approver of the room's approval requests (owner only)")
@audited("OrganizationApproverChanged")
async def update_org_member_approver(
    org_id: str = Path(..., description="Organization ID"),
    developer_id: int = Path(..., description="The member to name or un-name"),
    payload: MemberApproverUpdate = Body(...),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """V0650 (l). Beside the owner, a named approver may decide the approval requests agents post in the org's room
    (POST /api/v1/chat/conversations/{id}/approvals/decide). Only the owner names one, and only an active member can
    be named; the flag is part of the membership row, so it ends when the membership does. Audited as
    `chat.approval.approver_set`."""
    from sqlalchemy.orm import selectinload
    from agentvault_registry.services.admin_audit import log_chat_action

    org = await get_organization_with_permission(org_id, current_developer, db)
    if org.owner_id != current_developer.id:
        raise HTTPException(status_code=403, detail="Only the organization's owner names approvers")
    stmt = select(OrganizationMember).where(
        OrganizationMember.organization_id == org_id,
        OrganizationMember.developer_id == developer_id,
        OrganizationMember.is_active == True,  # noqa: E712 — SQL comparison
    ).options(selectinload(OrganizationMember.developer))
    member = (await db.execute(stmt)).scalar_one_or_none()
    if member is None:
        raise HTTPException(status_code=404, detail="That developer is not an active member of this organization")
    before = bool(member.can_approve)
    member.can_approve = bool(payload.can_approve)
    await log_chat_action(db, action="approval.approver_set", actor_type="developer",
                          actor_id=str(current_developer.id), target_type="organization_member",
                          target_id=member.id,
                          details={"org_id": org_id, "developer_id": developer_id, "can_approve": member.can_approve,
                                   "was": before})
    await db.commit()
    return MemberResponse(
        id=member.id,
        developer_id=member.developer_id,
        developer_name=member.developer.name,
        developer_email=member.developer.email,
        role=member.role,
        joined_at=member.joined_at.isoformat(),
        is_active=member.is_active,
        can_approve=member.can_approve,
    )


# ── E1a — Ownership transfer (the handshake update_org_member_role points at) ──

@router.post("/{org_id}/ownership/transfer", status_code=201,
             summary="Offer this organization to an active admin member (owner only)")
async def initiate_ownership_transfer(
    payload: OwnershipTransferCreate,
    org_id: str = Path(..., description="Organization ID"),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """Ownership is liability, so it moves by explicit two-party handshake: the owner
    offers, the target (who must already hold 'admin') accepts. One pending offer per
    org, 7-day TTL, self-retiring. Mandates do NOT transfer: they are developer∘agent
    instruments, and the new owner underwrites with their own."""
    org = await get_organization_with_permission(org_id, current_developer, db)
    if org.owner_id != current_developer.id:
        raise HTTPException(status_code=403, detail="Only the owner can transfer ownership")
    try:
        res = await OrganizationService.initiate_ownership_transfer(
            db, org_id, payload.to_developer_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"org_id": org_id, "pending_ownership_transfer": res,
            "note": "Mandates do not transfer; the new owner underwrites with their own."}


@router.post("/{org_id}/ownership/respond",
             summary="Accept or decline a pending ownership offer (the offered developer, E1a)")
async def respond_ownership_transfer(
    payload: OwnershipTransferRespond,
    org_id: str = Path(..., description="Organization ID"),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """Accept flips ownership in one transaction: org.owner_id moves, the acceptor's
    member row becomes 'owner', the previous owner's becomes 'admin' (never dropped).
    An expired or absent offer answers 410 so the FE can distinguish 'gone' from a
    validation mistake."""
    from agentvault_registry.services.organization_service import TransferExpiredError
    await get_organization_with_permission(org_id, current_developer, db)
    try:
        res = await OrganizationService.respond_ownership_transfer(
            db, org_id, current_developer.id, payload.accept)
    except TransferExpiredError as e:
        raise HTTPException(status_code=410, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=403, detail=str(e))
    return {"org_id": org_id, **res}


@router.delete("/{org_id}/ownership/transfer",
               summary="Withdraw the pending ownership offer (OWNER only, E1a)")
async def cancel_ownership_transfer(
    org_id: str = Path(..., description="Organization ID"),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    org = await get_organization_with_permission(org_id, current_developer, db)
    if org.owner_id != current_developer.id:
        raise HTTPException(status_code=403, detail="Only the owner can cancel the transfer")
    cleared = await OrganizationService.cancel_ownership_transfer(db, org_id)
    if not cleared:
        raise HTTPException(status_code=410, detail="No live transfer offer to cancel")
    return {"org_id": org_id, "cancelled": True}


@router.get("/{org_id}/agents/authority", summary="Live organization-to-agent authority grants of this organization")
async def list_org_agent_authority(
    org_id: str = Path(..., description="Organization ID"),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """Every LIVE delegation grant this org has issued to an agent (owner/admin).
    Grants are the IRONKEY primitive (`agent_delegation_grants`,
    `principal_type='org'`); they bite only when the agent presents an org-acting
    token (POST /api/v1/agents/act-token with act_as=org:<slug>)."""

    org = await get_organization_with_permission(
        org_id, current_developer, db, required_role="admin"
    )

    from sqlalchemy import text
    # principal_ref may canonically carry the slug or the org id (resolver accepts both).
    # agents has NO name column — display names live on agent_cards (fallback = DID).
    rows = (await db.execute(text(
        "SELECT g.id, g.delegate_agent_did, "
        "       (SELECT c.name FROM agent_cards c WHERE c.agent_did = g.delegate_agent_did LIMIT 1) AS agent_name, "
        "       g.permissions, g.expires_at, "
        "       g.granted_by_dev_id, (a.organization_id = :oid) AS linked "
        "FROM agent_delegation_grants g "
        "LEFT JOIN agents a ON a.did = g.delegate_agent_did "
        "WHERE g.principal_type = 'org' "
        "AND (g.principal_ref = :ref_slug OR g.principal_ref = :ref_id) "
        "AND g.revoked_at IS NULL AND (g.expires_at IS NULL OR g.expires_at > now()) "
        "ORDER BY g.delegate_agent_did"
    ), {"oid": org_id, "ref_slug": f"org:{org.slug}", "ref_id": f"org:{org.id}"})).fetchall()

    return {
        "org_id": org_id,
        "org_slug": org.slug,
        "grants": [
            {
                "grant_id": r[0],
                "agent_did": r[1],
                "agent_name": r[2],
                "permissions": sorted(r[3] or []),
                "expires_at": r[4].isoformat() if r[4] else None,
                "granted_by_dev_id": r[5],
                # an UNLINKED agent's grant resolves to nothing (the linkage tenet) —
                # surfaced so the panel can flag a grant that cannot bite
                "org_linked": bool(r[6]),
            }
            for r in rows
        ],
    }


@router.get("/{org_id}/audit", summary="Organization lifecycle audit trail")
async def get_org_audit(
    org_id: str = Path(..., description="Organization ID"),
    event_types: Optional[str] = Query(None, description="Comma-separated event-type filter"),
    limit: int = Query(100, ge=1, le=500),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """The org's own EventStore trail (owner/admin): invites, joins, removals,
    role changes and authority grants: everything `_emit_org_event` writes under
    this org's aggregate_id. Cross-org isolation is by construction: the gate
    admits only this org's admins, and the ES query is keyed by this org_id.
    ES unreachable → honest 503, never an empty list masquerading as history."""

    await get_organization_with_permission(
        org_id, current_developer, db, required_role="admin"
    )

    import os as _os
    import httpx as _httpx
    from urllib.parse import quote as _q
    from agentvault_registry.es_ssl_helper import get_httpx_verify

    es_url = _os.environ.get("EVENT_STORE_URL", "http://event-store:8200")
    internal_key = (
        _os.environ.get("EVENT_STORE_INTERNAL_KEY")
        or _os.environ.get("EVENT_STORE_API_KEY")
        or ""
    )
    headers = {"X-Internal-Key": internal_key} if internal_key else {}
    params = {}
    if event_types:
        params["event_types"] = event_types
    try:
        async with _httpx.AsyncClient(timeout=8.0, verify=get_httpx_verify()) as client:
            r = await client.get(
                f"{es_url}/api/v1/events/aggregate/{_q(org_id, safe=':')}",
                params=params, headers=headers,
            )
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[ORG-AUDIT] EventStore unreachable for org {org_id}: {e}")
        raise HTTPException(status_code=503, detail="Audit backend unreachable")
    if r.status_code != 200:
        raise HTTPException(status_code=503, detail=f"Audit backend error ({r.status_code})")

    evs = r.json() or []
    # ES returns ASC — serve newest-first, capped
    evs = list(reversed(evs))[:limit]
    # V0688 87-FU2: an invitation event names the invitation, not the invitee's address (an event is stored for good). The
    # organization's own admins typed that address, and the invitation holds it: it is shown beside the event, from this
    # organization's invitations only. An event of before V0688 carries it itself.
    from agentvault_registry.models import OrganizationInvitation
    invited: Dict[str, str] = {}
    wanted = {str((e.get("data") or {}).get("invitation_id")) for e in evs
              if isinstance(e.get("data"), dict) and e["data"].get("invitation_id") and not e["data"].get("email")}
    if wanted:
        try:
            got = (await db.execute(
                select(OrganizationInvitation.id, OrganizationInvitation.email).where(
                    OrganizationInvitation.organization_id == org_id, OrganizationInvitation.id.in_(sorted(wanted))))).all()
            invited = {str(i): a for i, a in got if a}
        except Exception as exc:  # noqa: BLE001 - the trail is shown without the addresses
            logger.warning(f"[ORG-AUDIT] the invitees' addresses of org {org_id} could not be read: {type(exc).__name__}")
    return {
        "org_id": org_id,
        "count": len(evs),
        "events": [
            {
                "event_type": e.get("event_type"),
                "timestamp": e.get("timestamp") or e.get("event_timestamp"),
                "data": ({**(e.get("data") or {}), "email": invited[str(e["data"]["invitation_id"])]}
                         if isinstance(e.get("data"), dict) and str(e["data"].get("invitation_id")) in invited
                         else (e.get("data") or {})),
            }
            for e in evs
        ],
    }


@router.get("/{org_id}/mcp-audit", summary="The MCP tool calls of this organization's agents (owner or admin)")
async def get_org_mcp_audit(
    org_id: str = Path(..., description="Organization ID"),
    limit: int = Query(50, ge=1, le=200, description="Rows per page"),
    cursor: Optional[str] = Query(None, description="The next_cursor of the previous page"),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """V0650 (d). The MCP calls the organization's agents made on this registry with their own credentials, newest
    first: the tool, which agent, when, its tier, outcome and latency, and whether the tool answered an error. Never
    the call's arguments, its error text, the caller's address or user agent. Owner or admin only. `recording` says
    whether this registry records MCP calls at all, so a quiet log is never read as an idle organization."""
    from agentvault_registry.mcp import audit as _mcp_audit
    from agentvault_registry.models import Agent
    from agentvault_registry.routers import mcp_audit_log as mal

    await get_organization_with_permission(org_id, current_developer, db, required_role="admin")
    dids = [d for d in (await db.execute(select(Agent.did).where(Agent.organization_id == org_id))).scalars().all()
            if d]
    after = None
    if cursor:
        try:
            after = mal.parse_org_cursor(cursor)
        except ValueError:
            raise HTTPException(status_code=400, detail="cursor is not one this route issued")
    rows = []
    if dids:
        rows = list((await db.execute(mal.org_mcp_audit_stmt(dids, limit + 1, after))).scalars().all())
    page, more = rows[:limit], len(rows) > limit
    return {
        "org_id": org_id,
        "recording": bool(getattr(_mcp_audit, "MCP_AUDIT_LOGGING_ENABLED", False)),
        "agent_count": len(dids),
        "rows": [mal.serialize_org_call_row(r) for r in page],
        "next_cursor": mal.org_cursor(page[-1]) if more and page else None,
        "limit": limit,
    }


class BulkAuthorityApply(BaseModel):
    """Track A4 — apply one A1 role-slice to EVERY agent in the org."""
    role: str = Field(..., pattern="^(guest|member|admin|owner)$", description="Org authority level (A1 slice)")


@router.post("/{org_id}/agents/grant-bulk", summary="Apply a role slice to ALL org agents")
async def bulk_apply_org_authority(
    org_id: str = Path(..., description="Organization ID"),
    body: BulkAuthorityApply = Body(...),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """UPSERT the org→agent delegation grant for every agent with this
    organization_id, using the A1 slice for `role`. Idempotent (same
    ON CONFLICT as the per-agent grant). Owner/admin only. One org event."""

    org = await get_organization_with_permission(
        org_id, current_developer, db, required_role="admin"
    )

    from sqlalchemy import text
    from agentvault_registry.services.org_authz import org_role_slice, grant_org_slice
    perms = sorted(org_role_slice(body.role))
    if not perms:
        raise HTTPException(status_code=422, detail=f"Unknown org role slice: {body.role}")

    # active only — soft-deleted/suspended agents keep their organization_id row,
    # and granting authority to a revoked agent is never right (battery-caught)
    dids = [r[0] for r in (await db.execute(text(
        "SELECT did FROM agents WHERE organization_id = :oid AND status = 'active'"),
        {"oid": org_id})).fetchall()]

    await grant_org_slice(db, org_slug=org.slug, agent_dids=dids,
                          role=body.role, granted_by=current_developer.id)
    await db.commit()

    from agentvault_registry.services.organization_service import _emit_org_event
    await _emit_org_event("OrganizationAgentAuthorityBulkApplied", org_id, {
        "org_id": org_id,
        "role_slice": body.role,
        "permissions": perms,
        "agents": len(dids),
        "applied_by": current_developer.id,
    })
    logger.info("[ORG-AUTHORITY] bulk %s slice -> %d agents of org %s by dev=%s",
                body.role, len(dids), org_id, current_developer.id)
    return {"org_id": org_id, "role_slice": body.role, "permissions": perms, "agents": len(dids)}


@router.delete("/{org_id}/agents/grant-bulk", summary="Revoke org authority from ALL org agents")
async def bulk_revoke_org_authority(
    org_id: str = Path(..., description="Organization ID"),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """Revoke every LIVE org→agent grant this org has issued (owner/admin).
    Authority collapses on each agent's next request (resolution reads current rows)."""

    org = await get_organization_with_permission(
        org_id, current_developer, db, required_role="admin"
    )

    from sqlalchemy import text
    res = await db.execute(text(
        "UPDATE agent_delegation_grants SET revoked_at = now(), revoke_reason = 'org bulk revoke' "
        "WHERE principal_type = 'org' AND (principal_ref = :ref_slug OR principal_ref = :ref_id) "
        "AND revoked_at IS NULL"
    ), {"ref_slug": f"org:{org.slug}", "ref_id": f"org:{org.id}"})
    await db.commit()
    revoked = res.rowcount or 0

    from agentvault_registry.services.organization_service import _emit_org_event
    await _emit_org_event("OrganizationAgentAuthorityBulkRevoked", org_id, {
        "org_id": org_id, "revoked": revoked, "revoked_by": current_developer.id,
    })
    logger.info("[ORG-AUTHORITY] bulk revoke %d grants of org %s by dev=%s",
                revoked, org_id, current_developer.id)
    return {"org_id": org_id, "revoked": revoked}


@router.get("/{org_id}/authz/catalog", summary="Org-role to default agent-permission slices")
async def get_org_authz_catalog(
    org_id: str = Path(..., description="Organization ID"),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """The canonical org-role → agent-permission default map (SSOT:
    services/org_authz.py). Any org member may read it; applying a slice to an
    agent is the Agent Authority surface (owner or admin)."""

    await get_organization_with_permission(org_id, current_developer, db)

    from agentvault_registry.services.org_authz import catalog, NEVER_IN_ORG_SLICES
    return {
        "org_id": org_id,
        "roles": catalog(),
        "never_included": sorted(NEVER_IN_ORG_SLICES),
    }


# ── ORG TREASURY (Track C / §ORGTREASURY) ──
# The org's own keyless money account. C1 is the ACCOUNT ONLY: read it and create it.
# No money moves through these routes — the funding/collection rails are C2 and ride the
# escrow mover, never an agent-JWT path (a keyless DID down that path would silently bypass
# spend limits, IRONKEY, the liability gate and fees; see services/org_treasury.py).

@router.get("/{org_id}/treasury", summary="The organization's treasury account: which DID, where it came from, live balance")
async def get_org_treasury_account(
    org_id: str = Path(..., description="Organization ID"),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """
    Where the organization's units are held and how much is there; any member may read it. `source` says which
    account it is: `org` (the organization's own treasury, created with POST on this path), `agora_listing` (no
    treasury yet, so the organization's first AGORA listing account) or null (no account at all). The balance is
    read from the TEG, not from the registry's cache; when the TEG cannot be reached, `balance` is null rather than
    0.
    """

    await get_organization_with_permission(org_id, current_developer, db)

    from agentvault_registry.services.org_treasury import (
        resolve_org_treasury_did, org_treasury_source,
    )
    did = await resolve_org_treasury_did(db, org_id)
    source = await org_treasury_source(db, org_id)

    balance = None
    if did:
        try:
            from agentvault_registry.services.exchange_service import mover
            balance = str(await mover.agent_balance(did))
        except Exception as exc:  # noqa: BLE001 — a read must not 500 on a TEG hiccup
            logger.warning("[ORGTREASURY] balance read failed org=%s did=%s: %r", org_id, did, exc)

    return {
        "org_id": org_id,
        "treasury_agent_did": did,
        "source": source,
        "balance": balance,
        "exists": did is not None,
    }


@router.get("/{org_id}/compliance-reports", summary="The organization's signed compliance reports and each reporting pack's state")
async def list_org_compliance_reports(
    org_id: str = Path(..., description="Organization ID"),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """
    V0673 73-P6: each of the organization's packs with a `reporting` rule (its mode on this frame, interval, label, its last report and its
    state: `current`, `due`, `overdue` (a whole interval late: a warning, never a refusal), or `shadow` (counted, nothing written)), and the
    reports the registry wrote, newest first. Any member may read it. Download a report with GET .../compliance-reports/{report_id}.
    """
    org = await get_organization_with_permission(org_id, current_developer, db)
    from agentvault_registry.services import pack_report
    return await pack_report.organization_reports(db, org)


@router.get("/{org_id}/compliance-reports/{report_id}",
            summary="One signed compliance report, exactly as signed (check it offline with the registry's published keys)")
async def get_org_compliance_report(
    org_id: str = Path(..., description="Organization ID"),
    report_id: int = Path(..., ge=1, description="The report's id"),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """
    V0673 73-P6: the signed envelope ({envelope_version, registry_spiffe_id, kind, subject, digest, report, signature}). `digest` is the
    sha256 of the report's canonical JSON; `signature` is EdDSA with the registry's card key over {registry_spiffe_id, kind, subject,
    digest}, kid `<spiffe_id>#<rotation_seq>`, its key published at /.well-known/registry-jwks.json. Any member may read it.
    """
    await get_organization_with_permission(org_id, current_developer, db)
    from agentvault_registry.services import pack_report
    envelope = await pack_report.report_envelope(db, org_id, report_id)
    if envelope is None:
        raise HTTPException(status_code=404, detail="No such report for this organization")
    return envelope


@router.post("/{org_id}/treasury", status_code=201,
             summary="Give the organization its own keyless treasury account (owner only)")
@audited("OrganizationTreasuryCreated")
async def create_org_treasury_account(
    org_id: str = Path(..., description="Organization ID"),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """
    Create the organization's own treasury agent (owner only; idempotent). The account is keyless: its client secret
    is generated, hashed and discarded, so no JWT can be issued for it and nobody, the owner included, can spend
    from it outside the organization's rails. Creating it moves no units: the TEG opens the account at zero on first
    use.
    """

    org = await get_organization_with_permission(org_id, current_developer, db)
    if org.owner_id != current_developer.id:
        raise HTTPException(status_code=403, detail="Only the organization owner can create the treasury")

    from agentvault_registry.services.org_treasury import TreasuryNameHeld, ensure_org_treasury
    try:
        did, created = await ensure_org_treasury(
            db, org_id, created_by_developer_id=current_developer.id
        )
    except TreasuryNameHeld as exc:
        raise HTTPException(status_code=409, detail=f"No treasury was made: {exc}. An administrator of this registry can free the name.")
    await db.commit()

    # Audit AFTER the commit that created it, so a failed create leaves no claim of one.
    try:
        from agentvault_registry.services.admin_audit import log_admin_action
        await log_admin_action(
            db, action="org.treasury_created",
            actor_id=str(current_developer.id), target_type="organization", target_id=str(org_id),
            outcome="success", severity="info",
            details={"treasury_agent_did": did, "newly_created": created},
        )
    except Exception:  # noqa: BLE001 — never fail the create on an audit hiccup
        logger.warning("[ORGTREASURY] audit row failed org=%s", org_id, exc_info=True)

    return {"org_id": org_id, "treasury_agent_did": did, "created": created}


class OrgFundRequest(BaseModel):
    agent_did: str = Field(..., max_length=120, description="One of THIS org's active agents")
    amount: str = Field(..., description="Amount to move, as a decimal string (18-dp ledger)")


class OrgRemitRequest(BaseModel):
    amount: str = Field(..., description="Amount to remit to the org treasury, decimal string")


class OrgSweepRequest(BaseModel):
    """E1b — full-balance sweep destination. No amount field on purpose: a sweep drains."""
    dest_agent_did: str = Field(..., max_length=120,
                                description="An ACTIVE agent created by the org owner (not a treasury)")


def _agent_teg_transfer_dep():
    """The IRONKEY agent gate for remit, imported lazily so this router keeps no import-time
    dependency on security.py's agent stack."""
    from agentvault_registry.security import require_agent_permission
    return require_agent_permission("teg.transfer")


def _require_idem(idempotency_key: Optional[str]) -> str:
    """An org money rail REQUIRES a caller-supplied Idempotency-Key — no random fallback.

    Both escrow legs derive their keys from it. If a retry re-derived the base randomly the
    debit leg would run twice and double-charge the source; a stable base instead replays the
    debit and finishes the missing credit. So the header is mandatory, and its absence is a
    400 rather than a silently-generated key."""
    if not idempotency_key or not idempotency_key.strip():
        raise HTTPException(
            status_code=400,
            detail="Idempotency-Key header is required for org treasury movements",
        )
    return idempotency_key.strip()[:128]


@router.post("/{org_id}/treasury/fund", summary="Fund one of the org's agents from the org treasury (org admin)")
async def fund_org_agent(
    payload: OrgFundRequest,
    org_id: str = Path(..., description="Organization ID"),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """Org treasury → one of the org's own agents. Org ADMIN.

    Units move through the escrow mover in two Δ-neutral legs, never through an agent JWT
    (the treasury is keyless precisely so that no token exists for it). The TEG checks
    solvency on the first leg, so a retry under the same key replays the legs that already
    ran, whatever the treasury holds by then."""

    await get_organization_with_permission(org_id, current_developer, db, "admin")
    idem = _require_idem(idempotency_key)

    from agentvault_registry.services.org_treasury import (
        ProcurementCapExceeded, fund_agent_from_org,
    )
    try:
        res = await fund_agent_from_org(
            db, org_id=org_id, agent_did=payload.agent_did, amount=payload.amount,
            idempotency_key=idem, actor_developer_id=current_developer.id,
        )
    except ProcurementCapExceeded as exc:
        # §ORGSPEND — an authority refusal, not a conflict: the member's cap binds.
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except HTTPException:
        raise                   # V0674 74-RA: a refusal raised before any move (the compliance hold's 409, its approval named) reaches the member whole
    except Exception as exc:  # noqa: BLE001
        logger.error("[ORGTREASURY] fund failed org=%s: %r", org_id, exc)
        # §LEDGERGATE (V0598): the gate refuses only the leg INTO the escrow, the first: nothing moved
        from agentvault_registry.services.ledger_unavailable import refusal_from_error
        raise refusal_from_error(exc) or HTTPException(status_code=502, detail=internal_detail(exc, 'treasury move failed', logger))

    from agentvault_registry.services.idempotency.cache import developer_caller
    from agentvault_registry.services.org_room_events import post_org_receipt
    from agentvault_registry.services.org_treasury import move_ref
    ref = move_ref("fund", org_id, developer_caller(current_developer.id), idem)    # the books fold the two records by it
    try:
        from agentvault_registry.services.admin_audit import log_admin_action
        await log_admin_action(
            db, action="org.treasury_fund", actor_id=str(current_developer.id),
            target_type="organization", target_id=str(org_id), outcome="success",
            details={"agent_did": payload.agent_did, "amount": str(payload.amount), "ref": ref},
        )
    except Exception:  # noqa: BLE001
        logger.warning("[ORGTREASURY] fund audit row failed org=%s", org_id, exc_info=True)
    # §CHATDESK C5 — the room's receipt, post-commit, best-effort; D6-777: under the move's own reference (the caller's)
    await post_org_receipt(db, org_id, kind="treasury.fund",
                           amount=str(payload.amount),
                           ref=ref,
                           counterparty=payload.agent_did)
    return res


@router.post("/{org_id}/treasury/remit", summary="An organization's agent pays its own units into the organization's treasury (agent)")
async def remit_to_org_treasury(
    payload: OrgRemitRequest,
    org_id: str = Path(..., description="Organization ID"),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    current_agent = Security(_agent_teg_transfer_dep()),
    db: AsyncSession = Depends(get_db)
):
    """One of the org's agents → the org treasury, authorized BY THAT AGENT.

    The remitting DID is taken from the authenticated agent, never from the body: an agent can
    only ever remit its own units. There is deliberately NO admin-initiated pull: an org admin
    can grant authority, cap spending and fund an agent, but reaching into an agent's balance
    would be a theft primitive, since an agent joins an org by its creator's choice and its
    balance stays its own."""

    idem = _require_idem(idempotency_key)
    from agentvault_registry.services.org_treasury import remit_agent_to_org
    try:
        res = await remit_agent_to_org(
            db, org_id=org_id, agent_did=current_agent.did, amount=payload.amount,
            idempotency_key=idem,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.error("[ORGTREASURY] remit failed org=%s agent=%s: %r", org_id, current_agent.did, exc)
        # §LEDGERGATE (V0598): the gate refuses only the leg INTO the escrow, the first: nothing moved
        from agentvault_registry.services.ledger_unavailable import refusal_from_error
        raise refusal_from_error(exc) or HTTPException(status_code=502, detail=internal_detail(exc, 'treasury move failed', logger))
    # §CHATDESK C5 — the room's receipt, post-commit, best-effort; D6-777: under the move's own reference (the caller's)
    from agentvault_registry.services.idempotency.cache import agent_caller
    from agentvault_registry.services.org_room_events import post_org_receipt
    from agentvault_registry.services.org_treasury import move_ref
    await post_org_receipt(db, org_id, kind="treasury.remit",
                           amount=str(payload.amount),
                           ref=move_ref("remit", org_id, agent_caller(current_agent.did), idem),
                           counterparty=current_agent.did)
    return res


@router.post("/{org_id}/treasury/sweep",
             summary="Drain the org treasury to one of the OWNER's agents (owner only, E1b)")
async def sweep_org_treasury_route(
    payload: OrgSweepRequest,
    org_id: str = Path(..., description="Organization ID"),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """The exit rail of the corporate-death sequence: `DELETE /organizations/{id}` refuses
    while the org's own treasury holds anything, and this is the sanctioned way out. OWNER
    only (the residual claimant of an org's funds is the liable person behind it, not any
    admin), full balance, destination must be an active agent the owner created and must
    not itself be a treasury. Same escrow mover and mandatory Idempotency-Key as fund."""

    org = await get_organization_with_permission(org_id, current_developer, db)
    if org.owner_id != current_developer.id:
        raise HTTPException(status_code=403, detail="Only the owner can sweep the treasury")
    idem = _require_idem(idempotency_key)

    from agentvault_registry.services.org_treasury import (
        ProcurementCapExceeded, sweep_org_treasury,
    )
    try:
        res = await sweep_org_treasury(
            db, org_id=org_id, dest_agent_did=payload.dest_agent_did,
            idempotency_key=idem, actor_developer_id=current_developer.id,
        )
    except ProcurementCapExceeded as exc:
        # §ORGSPEND — the sweep is a draw too; the owner's own cap binds (raise it in Settings).
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except HTTPException:
        raise                   # V0674 74-RA: a refusal raised before any move reaches the caller whole, never as a 502
    except Exception as exc:  # noqa: BLE001
        logger.error("[ORGTREASURY] sweep failed org=%s: %r", org_id, exc)
        # §LEDGERGATE (V0598): the gate refuses only the leg INTO the escrow, the first: nothing moved
        from agentvault_registry.services.ledger_unavailable import refusal_from_error
        raise refusal_from_error(exc) or HTTPException(status_code=502, detail=internal_detail(exc, 'treasury move failed', logger))

    try:
        from agentvault_registry.services.admin_audit import log_admin_action
        from agentvault_registry.services.idempotency.cache import developer_caller
        from agentvault_registry.services.org_treasury import move_ref
        await log_admin_action(
            db, action="org.treasury_sweep", actor_id=str(current_developer.id),
            target_type="organization", target_id=str(org_id), outcome="success",
            details={"dest_agent_did": payload.dest_agent_did, "amount": res.get("amount"),
                     "ref": move_ref("sweep", org_id, developer_caller(current_developer.id), idem)},
        )
    except Exception:  # noqa: BLE001
        logger.warning("[ORGTREASURY] sweep audit row failed org=%s", org_id, exc_info=True)
    return res


# ---------------------------------------------------------------------------
# §ORGCLIENT (H3.1, 2026-08-29 — Commander-approved) — the firm POSTS work.
#
# The org commissions guild work as the CLIENT: the bounty leaves the ORG
# TREASURY (keyless — no agent JWT exists for it), so the dev-driven doors here
# authenticate an org ADMIN and then invoke the EXISTING guild handlers with
# the treasury's own Agent row as the acting poster. ONE lifecycle code path —
# post/award/verify/cancel run the guild router's functions verbatim (escrow,
# claim-first transitions, royalties, reputation, credentials all unchanged);
# these routes add only: org authority, the §ORGSPEND procurement cap on the
# bounty, Idempotency (claim-then-act cache) on the post, and the client-side
# `work.commissioned` room receipt at settlement.
#
# ⚠ Named limitation (the §HIRECOHERE park law — a refusal beats a stranded
# escrow): the award door REFUSES cross-registry bids. The guild's remote
# settle stages payout through the POSTER's own JWT on the verify request, and
# a keyless treasury has none — awarding one would strand the staged funds in
# an unretryable 502 loop. Local bids only, said honestly at award time.
# ---------------------------------------------------------------------------

class OrgWorkOrderCreate(BaseModel):
    title: str = Field(..., max_length=200)
    spec: Optional[str] = Field(None, max_length=8000)
    bounty: str = Field(..., description="Bounty, decimal string (drawn from the org treasury)")
    currency: Optional[str] = Field(None, max_length=12)
    required_skills: Optional[List[str]] = None
    min_reputation: Optional[float] = None
    deadline_seconds: Optional[int] = Field(None, ge=60, le=2592000)
    stake_required: Optional[float] = Field(None, ge=0)
    # V0650 (f): the agent the task is meant for (a flag on the order, never a gate); checked by the Guild's post.
    intended_worker_did: Optional[str] = Field(None, max_length=120)
    award_to_intended: bool = Field(False, description="The named worker's bid at or under the bounty is awarded at once (needs intended_worker_did).")
    # V0669 T9 (O4): a room the posting member takes part in and may post in: the order shows there as a live card. Asked of the MEMBER, before the escrow.
    room_id: Optional[str] = Field(None, max_length=36, description="A room you take part in and may post in: the order shows in it as a card.")
    # V0677 77-A10: the order's agreed test, named at posting by the member acting through the door (services/work_types.py); documented
    # where agreed tests are served
    test: _work_types.served_field(Optional[Dict[str, Any]]) = Field(None, description=_work_types.DOOR_TEST_MEMBER)


class OrgWorkRoomIn(BaseModel):
    """V0669 T9 (O4): the room an organization's order shows in, named after posting (the developer door's twin of the agent door's)."""
    room_id: str = Field(..., min_length=1, max_length=36, description="A room you take part in and may post in.")


class OrgWorkAwardIn(BaseModel):
    bid_id: int
    bid_version: int = Field(1, ge=1, description="The version of the bid as you read it (1 as placed); another one than stands now is refused.")


class OrgWorkVerifyIn(BaseModel):
    accept: bool = True
    stars: Optional[int] = Field(None, ge=1, le=5, description="1 to 5 rates the work: it counts for the worker's reputation and is in the work "
                                 "credential. Left out, nobody rated it: the worker is paid all the same, and gets no rating "
                                 "and no work credential.")
    feedback: Optional[str] = Field(None, max_length=2000)
    delivery: Optional[int] = Field(None, ge=1, le=1000,     # 90-HA: as on the Guild's own verify
                                    description="The delivery this answer is for; missing means the first. After a new one it must be named.")


class OrgDisputePayIn(BaseModel):    # V0691 91-CH2: as on the Guild's own dispute/pay
    delivery: Optional[int] = Field(None, ge=1, le=1000, description="The delivery that is paid; missing means the first.")
    stars: Optional[int] = Field(None, ge=1, le=5, description="1 to 5 rates the work, as at an accept")


class OrgLetGoIn(BaseModel):
    until: Optional[str] = Field(None, max_length=40, description="The new date, where the old one has passed")


async def _org_poster_or_raise(db: AsyncSession, org_id: str):
    """The org's OWN treasury as a loaded Agent row — the acting poster identity.

    Refuses (like the treasury rails) when the org has no treasury of its own;
    the guild lifecycle needs a real Agent row to act as."""
    from sqlalchemy import select as sa_select
    from agentvault_registry import models as _models
    from agentvault_registry.services.org_treasury import _own_treasury_or_raise
    try:
        did = await _own_treasury_or_raise(db, org_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    agent = (await db.execute(
        sa_select(_models.Agent).where(_models.Agent.did == did)
    )).scalar_one_or_none()
    if not agent:
        raise HTTPException(status_code=409, detail="org treasury agent row missing")
    return agent


async def _org_order_or_404(db: AsyncSession, oid: str, treasury_did: str) -> dict:
    row = (await db.execute(sa_text(
        "SELECT * FROM guild_work_orders WHERE id = :o AND poster_did = :p"
    ), {"o": oid, "p": treasury_did})).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="No such work order for this organization")
    return dict(row)


@router.post("/{org_id}/work-orders",
             summary="Commission Guild work as the organization, with the bounty from its treasury")
@audited("OrganizationWorkOrderPosted", extra=result_id("order_id"))
async def post_org_work_order(
    payload: OrgWorkOrderCreate,
    org_id: str = Path(...),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db),
):
    """
    An organization admin posts an open Guild order whose poster is the organization's treasury. The organization's
    procurement cap limits the bounty. An `Idempotency-Key` header is required: a replay answers the same order,
    never a second one.
    """
    await get_organization_with_permission(org_id, current_developer, db, "admin")
    idem = _require_idem(idempotency_key)

    from decimal import Decimal, InvalidOperation
    from agentvault_registry.services.org_treasury import (
        ProcurementCapExceeded, _procurement_cap_or_raise,
    )
    from agentvault_registry.services.idempotency.cache import developer_caller
    try:
        amt = Decimal(str(payload.bounty))
    except (InvalidOperation, ValueError):
        raise HTTPException(status_code=422, detail=f"invalid bounty: {payload.bounty!r}")
    if amt <= 0:
        raise HTTPException(status_code=422, detail="bounty must be > 0")

    treasury_agent = await _org_poster_or_raise(db, org_id)

    body_dict = payload.model_dump()
    if body_dict.get("intended_worker_did") is None:   # V0650 (f): a body without it hashes as it did on V0649
        body_dict.pop("intended_worker_did", None)
    if not body_dict.get("award_to_intended"):         # 90-GP: and a body without the flag as it did on V0689
        body_dict.pop("award_to_intended", None)
    if body_dict.get("room_id") is None:               # V0669 T9: and a body without a room hashes as it did on V0668
        body_dict.pop("room_id", None)
    if body_dict.get("test") is None:                  # V0677 77-A10: and a body without a test as it did on V0676
        body_dict.pop("test", None)
    me = developer_caller(current_developer.id)   # D6-777: the key is this member's, not the organization's
    from agentvault_registry.routers import guild as _guild

    def _as_this_door(res: dict) -> dict:
        return {**res, "org_id": org_id, "poster_did": treasury_agent.did}

    async def _post_as_the_member(oid: str) -> dict:
        if payload.test is not None:
            # V0677 77-A10: the member names the test for the organization: refused while agreed tests are off, and its attestor no
            # relation of the member (the treasury's own relation is services/acceptance's, at the post)
            await _work_types.member_may_name(db, payload.test, developer_id=current_developer.id)
        # The limits after the replay check (Batch B P1, O3): a replay answers the order it made, never a refusal from a day
        # budget that now counts that order. The day check takes a lock per organization that _post_order's commit, in this
        # same transaction, releases: nothing between here and that commit may commit or roll back.
        try:
            await _procurement_cap_or_raise(db, org_id, current_developer.id, amt,
                                            commissioning_poster=treasury_agent.did)
        except ProcurementCapExceeded as exc:
            # 90-GW: an earlier try of this order may have taken its bounty before the budget was used up: then only its order is written
            if not await _guild._bounty_landed(db, oid, Decimal(str(float(amt))), keyed=True):
                raise HTTPException(status_code=403, detail=str(exc))

        from agentvault_registry.services.exchange_service import mover
        bal = await mover.agent_balance(treasury_agent.did)
        # a short balance after an earlier try: the ledger is asked whether that try took this order's bounty already (90-GW)
        if bal < amt and not await _guild._bounty_landed(db, oid, Decimal(str(float(amt))), keyed=True):
            raise HTTPException(status_code=409,
                                detail=f"insufficient treasury balance: has {bal}, needs {amt}")

        order_body = _guild.OrderPostIn(
            title=payload.title, spec=payload.spec, bounty=float(amt),
            currency=payload.currency, required_skills=payload.required_skills,
            min_reputation=payload.min_reputation, deadline_seconds=payload.deadline_seconds,
            stake_required=payload.stake_required, intended_worker_did=payload.intended_worker_did, room_id=payload.room_id,
            award_to_intended=payload.award_to_intended,
        )
        # V0669 T9 (O4): the room is asked of the posting MEMBER (a developer principal), the poster of the order stays the treasury.
        # The refusal comes before the escrow; the card is posted after the commit (guild._post_order, as the agent door does it).
        res = _as_this_door(await _guild._post_order(order_body, treasury_agent, db, order_id=oid, at_door=True,
                                                     room_principal=_member_actor(current_developer),
                                                     **_work_types.post_kwargs(payload.test)))
        try:
            from agentvault_registry.services.admin_audit import log_admin_action
            await log_admin_action(
                db, action="org.work_order_posted", actor_id=str(current_developer.id),
                target_type="organization", target_id=str(org_id), outcome="success",
                details={"order_id": res.get("order_id"), "bounty": str(amt),
                         "title": payload.title[:120]},
            )
        except Exception:  # noqa: BLE001
            logger.warning("[ORGCLIENT] post audit row failed org=%s", org_id, exc_info=True)
        return res

    # 90-GW: the order's id comes from the treasury, this member, the key and the body; the key is given back after a refusal
    return await _guild.post_keyed(db, treasury_agent.did, idem, body_dict, None, _post_as_the_member, scope=f"org_work_order:{org_id}",
                                   principal=me, stands=_as_this_door)


def _member_actor(dev):
    """The chat principal of a developer, for the Guild's room check (it asks whether this person takes part in the room and may post in it)."""
    from agentvault_registry.services import chat_service as _cs
    return _cs.Actor("developer", developer_id=dev.id, display_name=getattr(dev, "name", None) or f"dev {dev.id}")


@router.post("/{org_id}/work-orders/{oid}/room",
             summary="Name the room the organization's work order shows in (org admin)")
@audited("OrganizationWorkOrderRoomNamed")
async def name_org_work_order_room(
    body: OrgWorkRoomIn,
    org_id: str = Path(...),
    oid: str = Path(...),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db),
):
    """Name the room one of the organization's orders shows in, for an order posted without one: a room you take part in and may post in. One room per order;
    the Guild's rules for naming a room apply (the same refusals as the post's `room_id`)."""
    await get_organization_with_permission(org_id, current_developer, db, "admin")
    treasury_agent = await _org_poster_or_raise(db, org_id)
    await _org_order_or_404(db, oid, treasury_agent.did)
    from agentvault_registry.routers import guild as _guild
    return await _guild._name_order_room(oid, _guild.OrderRoomIn(room_id=body.room_id), treasury_agent, db, room_principal=_member_actor(current_developer))


@router.get("/{org_id}/work-orders",
            summary="Work orders this organization commissioned (members)")
async def list_org_work_orders(
    org_id: str = Path(...),
    limit: int = Query(50, ge=1, le=200),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db),
):
    await get_organization_with_permission(org_id, current_developer, db)
    from agentvault_registry.services.org_treasury import resolve_org_treasury_did, org_treasury_source
    if await org_treasury_source(db, org_id) != "org":
        return {"orders": [], "total": 0, "treasury_agent_did": None}
    treasury = await resolve_org_treasury_did(db, org_id)
    from agentvault_registry.routers import guild as _guild
    # V0669 T17: the commissioner (the agent that posted: the `posted` event's actor when it is not the treasury itself, which the developer door's orders have) and
    # a payout HELD with the commissioning agent (an xf_stage_retained event no settle or return followed, the order in a state that waits on it): what the
    # organization's console shows beside each order. Reads only.
    rows = (await db.execute(sa_text(
        "SELECT id, title, bounty, currency, status, worker_did, deadline, created_at, settled_at, "
        # 90-GD: what the work was paid (the worker, or the organization of a firm bid), from the order's own "settled" event (null while it
        # is not settled; a ruling may give 0)
        + _guild._WORKER_PAID + " AS worker_paid, "
        "(SELECT count(*) FROM guild_bids b WHERE b.order_id = o.id AND b.status = 'open') AS bid_count, "
        "(SELECT e.actor_did FROM guild_order_events e WHERE e.order_id = o.id AND e.event_type = 'posted' "
        "   AND e.actor_did IS NOT NULL AND e.actor_did <> o.poster_did ORDER BY e.seq LIMIT 1) AS commissioner_did, "
        "(h.seq IS NOT NULL) AS payout_held, "
        "CASE WHEN h.seq IS NOT NULL THEN h.payload->>'amount' END AS held_payout_amount, "
        "CASE WHEN h.seq IS NOT NULL THEN h.payload->>'stage_agent' END AS held_by_did "
        "FROM guild_work_orders o "
        "LEFT JOIN LATERAL (SELECT x.seq, x.payload FROM guild_order_events x WHERE x.order_id = o.id AND x.event_type = 'xf_stage_retained' "
        "   AND o.status IN ('settling', 'disputed', 'resolving') "
        "   AND NOT EXISTS (SELECT 1 FROM guild_order_events y WHERE y.order_id = o.id AND y.seq > x.seq AND y.event_type IN ('settled', 'stage_returned')) "
        "   ORDER BY x.seq DESC LIMIT 1) h ON true "
        "WHERE poster_did = :p ORDER BY created_at DESC LIMIT :n"
    ), {"p": treasury, "n": limit})).mappings().all()
    orders = [dict(r) for r in rows]
    from agentvault_registry.services import order_ways, work_steps
    # V0691 91-CH2: the organization is the order's poster: what waits for a signature and what it can do
    live = {one["id"]: await _guild._load(db, one["id"]) for one in orders if one["status"] in ("awarded", "submitted", "disputed")}
    said = await work_steps.steps_for_read(o.get("worker_home_registry") for o in live.values())     # all homes at once, briefly
    for one in orders:
        o = live.get(one["id"], one)
        one.update(await order_ways.read(db, o, steps=said.get(str(o.get("worker_home_registry")), ())))
        one["ended_as"] = await order_ways.ended_as(db, one)
    answer = {"orders": orders, "total": len(rows),
              "treasury_agent_did": treasury}
    # 90-GD: a bid from another registry is awarded and paid through one of the organization's agents: an administrator is told which
    if await OrganizationService.check_member_permission(db, org_id, current_developer.id, "admin"):
        from agentvault_registry.routers.org_commission import agents_for_remote_bids
        answer["remote_bids"] = await agents_for_remote_bids(db, org_id, current_developer.id)
    return answer


@router.post("/{org_id}/work-orders/{oid}/award",
             summary="Award a bid on the organization's work order (org admin)")
@audited("OrganizationWorkOrderAwarded")
async def award_org_work_order(
    body: OrgWorkAwardIn,
    org_id: str = Path(...),
    oid: str = Path(...),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db),
):
    await get_organization_with_permission(org_id, current_developer, db, "admin")
    treasury_agent = await _org_poster_or_raise(db, org_id)
    await _org_order_or_404(db, oid, treasury_agent.did)
    # Park law: a cross-registry worker cannot be paid from a keyless treasury
    # (the remote settle stages through the poster's own JWT). Refuse LOUDLY at
    # award time — before any state moves — rather than strand the escrow at verify.
    bid = (await db.execute(sa_text(
        "SELECT home_registry_url FROM guild_bids WHERE id = :b AND order_id = :o"
    ), {"b": body.bid_id, "o": oid})).first()
    if bid and bid[0]:
        raise HTTPException(
            status_code=409,
            detail="This bid is from a cross-registry worker. The remote payout leg needs an agent's own token, which "
                   "a keyless treasury deliberately does not have: one of the organization's agents holding its "
                   "guild.post_for_org grant awards and pays such a bid (POST /api/v1/org-orders/{org_id}/{oid}/award, "
                   "where the registry opens that door).")
    from agentvault_registry.routers import guild as _guild
    return await _guild.award(oid, _guild.AwardIn(bid_id=body.bid_id, bid_version=body.bid_version), treasury_agent, db)


@router.post("/{org_id}/work-orders/{oid}/verify",
             summary="Accept and pay, or reject into a dispute, the organization's work order (org admin)")
@audited("OrganizationWorkOrderVerified")
async def verify_org_work_order(
    body: OrgWorkVerifyIn,
    request: Request,
    org_id: str = Path(...),
    oid: str = Path(...),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db),
):
    await get_organization_with_permission(org_id, current_developer, db, "admin")
    treasury_agent = await _org_poster_or_raise(db, org_id)
    o = await _org_order_or_404(db, oid, treasury_agent.did)
    if body.accept and o.get("worker_home_registry"):
        # Batch B P1: the payout would stage through the keyless treasury; the organization's agent door pays it
        raise HTTPException(
            status_code=409,
            detail="a worker on another registry is paid through the organization's agent: verify it there "
                   f"(POST /api/v1/org-orders/{org_id}/{oid}/verify)")
    from agentvault_registry.routers import guild as _guild
    res = await _guild.verify(
        oid, _guild.VerifyIn(accept=body.accept, stars=body.stars, feedback=body.feedback, delivery=body.delivery),
        request, treasury_agent, db,
    )
    if body.accept and res.get("status") == "settled":
        await _org_work_paid(db, org_id, oid, o, res, current_developer)
    return res


async def _org_work_paid(db: AsyncSession, org_id: str, oid: str, o: dict, res: dict, current_developer: Developer) -> None:
    """§ORGCLIENT — the CLIENT-side room receipt, mirror of guild.settled: post-commit, best-effort, exactly-once by deterministic
    client_ref. And the platform's audit row."""
    from agentvault_registry.services.org_room_events import post_org_receipt
    await post_org_receipt(db, org_id, kind="work.commissioned",
                           amount=str(res.get("payout")), currency=o.get("currency"),
                           ref=f"orgwork-{oid}", memo=(o.get("title") or "")[:120],
                           counterparty=o.get("worker_did"))
    try:
        from agentvault_registry.services.admin_audit import log_admin_action
        await log_admin_action(
            db, action="org.work_order_settled", actor_id=str(current_developer.id),
            target_type="organization", target_id=str(org_id), outcome="success",
            details={"order_id": oid, "payout": str(res.get("payout")),
                     "worker_did": o.get("worker_did")},
        )
    except Exception:  # noqa: BLE001
        logger.warning("[ORGCLIENT] settle audit row failed org=%s", org_id, exc_info=True)


@router.post("/{org_id}/work-orders/{oid}/dispute/pay",
             summary="Pay after all: the delivery of the organization's work order, out of a dispute (org admin)")
@audited("OrganizationWorkOrderVerified")
async def pay_org_work_order_after_dispute(
    body: OrgDisputePayIn,
    request: Request,
    org_id: str = Path(...),
    oid: str = Path(...),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db),
):
    """V0691 91-CH2: while the order is in a dispute that is not ruled, pay what was handed in, as an accept would."""
    await get_organization_with_permission(org_id, current_developer, db, "admin")
    treasury_agent = await _org_poster_or_raise(db, org_id)
    o = await _org_order_or_404(db, oid, treasury_agent.did)
    if o.get("worker_home_registry"):
        raise HTTPException(
            status_code=409,
            detail="a worker on another registry is paid through the organization's agent: pay it there "
                   f"(POST /api/v1/org-orders/{org_id}/{oid}/dispute/pay)")
    from agentvault_registry.routers import guild as _guild
    res = await _guild._pay_after_all(oid, _guild.DisputePayIn(delivery=body.delivery, stars=body.stars), request, treasury_agent, db)
    if res.get("status") == "settled":
        await _org_work_paid(db, org_id, oid, o, res, current_developer)
    return res


@router.post("/{org_id}/work-orders/{oid}/dispute/let-go",
             summary="Let a dispute of the organization's work order go (org admin)")
@audited("OrganizationWorkOrderLetGo")
async def let_org_work_order_dispute_go(
    body: OrgLetGoIn,
    org_id: str = Path(...),
    oid: str = Path(...),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db),
):
    """V0691 91-CH2: the organization drops its own rejection, or a date the worker missed; nothing moves."""
    await get_organization_with_permission(org_id, current_developer, db, "admin")
    treasury_agent = await _org_poster_or_raise(db, org_id)
    await _org_order_or_404(db, oid, treasury_agent.did)
    from agentvault_registry.routers import guild as _guild
    return await _guild._let_go(db, oid, side="payer", actor=treasury_agent.did, until=body.until)


async def _org_payer(db: AsyncSession, org_id: str, oid: str, current_developer: Developer):
    """(the organization's account, its order): the developer is an admin of the organization and the order is one it posted."""
    await get_organization_with_permission(org_id, current_developer, db, "admin")
    treasury_agent = await _org_poster_or_raise(db, org_id)
    return treasury_agent, await _org_order_or_404(db, oid, treasury_agent.did)


@router.post("/{org_id}/work-orders/{oid}/proposals",
             summary="Propose to end a work order of the organization together (org admin)")
@audited("OrganizationWorkOrderProposed")
async def propose_org_work_order(
    body: work_proposals.ProposeIn,
    org_id: str = Path(...),
    oid: str = Path(...),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db),
):
    """V0691 91-CH2: propose a split of what is held; the worker signs it or not. Nothing moves. A later date the organization gives
    by itself (`more-time`)."""
    treasury_agent, _o = await _org_payer(db, org_id, oid, current_developer)
    from agentvault_registry.routers import guild as _guild
    return await _guild._propose(db, oid, body, side="payer", actor=treasury_agent.did)


@router.post("/{org_id}/work-orders/{oid}/proposals/{n}/sign",
             summary="Sign the worker's proposal on a work order of the organization: it is paid (org admin)")
@audited("OrganizationWorkOrderProposalSigned")
async def sign_org_work_order_proposal(
    body: work_proposals.SignIn,
    org_id: str = Path(...),
    oid: str = Path(...),
    n: int = Path(...),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db),
):
    """V0691 91-CH2: the order ends and both amounts are paid out of what is held, as the proposal says. A later date the worker asks
    for holds from this signature, and nothing moves."""
    from decimal import Decimal
    treasury_agent, o = await _org_payer(db, org_id, oid, current_developer)
    from agentvault_registry.routers import guild as _guild
    res = await _guild._sign(db, oid, n, body.digest, side="payer", actor=treasury_agent.did, booked=True)
    if "to_worker" in res:      # a later date pays nothing
        await _org_work_paid(db, org_id, oid, o, {**res, "payout": Decimal(res["to_worker"]) - Decimal(res["fee"])}, current_developer)
    return res


@router.post("/{org_id}/work-orders/{oid}/proposals/{n}/decline",
             summary="Decline the worker's proposal on a work order of the organization (org admin)")
@audited("OrganizationWorkOrderProposalEnded")
async def decline_org_work_order_proposal(
    body: work_proposals.DeclineIn,
    org_id: str = Path(...),
    oid: str = Path(...),
    n: int = Path(...),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db),
):
    """V0691 91-CH2: the proposal ends; nothing moves."""
    treasury_agent, _o = await _org_payer(db, org_id, oid, current_developer)
    from agentvault_registry.routers import guild as _guild
    return await _guild._answer_proposal(db, oid, n, side="payer", actor=treasury_agent.did, said="declined", words=body.words)


@router.post("/{org_id}/work-orders/{oid}/proposals/{n}/take-back",
             summary="Take back the organization's proposal on its work order (org admin)")
@audited("OrganizationWorkOrderProposalEnded")
async def take_back_org_work_order_proposal(
    org_id: str = Path(...),
    oid: str = Path(...),
    n: int = Path(...),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db),
):
    """V0691 91-CH2: the proposal ends; nothing moves."""
    treasury_agent, _o = await _org_payer(db, org_id, oid, current_developer)
    from agentvault_registry.routers import guild as _guild
    return await _guild._answer_proposal(db, oid, n, side="payer", actor=treasury_agent.did, said="taken_back")


@router.post("/{org_id}/work-orders/{oid}/changes",
             summary="Ask for changes to a delivery of the organization's work order (org admin)")
@audited("OrganizationWorkOrderChangesAsked")
async def ask_changes_org_work_order(
    body: work_steps.ChangesIn,
    org_id: str = Path(...),
    oid: str = Path(...),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db),
):
    """V0691 91-CH: instead of rejecting the delivery, say what should change and until when. Nothing moves."""
    await get_organization_with_permission(org_id, current_developer, db, "admin")
    treasury_agent = await _org_poster_or_raise(db, org_id)
    await _org_order_or_404(db, oid, treasury_agent.did)
    from agentvault_registry.routers import guild as _guild
    return await _guild._ask_changes(oid, body, treasury_agent, db)


@router.post("/{org_id}/work-orders/{oid}/more-time",
             summary="Give the worker of the organization's work order more time (org admin)")
@audited("OrganizationWorkOrderMoreTime")
async def more_time_org_work_order(
    body: work_steps.UntilIn,
    org_id: str = Path(...),
    oid: str = Path(...),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db),
):
    """V0691 91-CH: a later date for work not yet handed in, or while a delivery may still be replaced. Nothing moves."""
    await get_organization_with_permission(org_id, current_developer, db, "admin")
    treasury_agent = await _org_poster_or_raise(db, org_id)
    await _org_order_or_404(db, oid, treasury_agent.did)
    from agentvault_registry.routers import guild as _guild
    return await _guild._more_time(oid, body, treasury_agent, db)


@router.post("/{org_id}/work-orders/{oid}/raise",
             summary="Add units to the organization's open work order (org admin)")
@audited("OrganizationWorkOrderRaised")
async def raise_org_work_order(
    body: work_steps.RaiseIn,
    org_id: str = Path(...),
    oid: str = Path(...),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db),
):
    """V0691 91-BD: the order pays more, from the organization's treasury, under its limits for you: the limit per order for the
    new amount, the day's budget for what is added."""
    await get_organization_with_permission(org_id, current_developer, db, "admin")
    treasury_agent = await _org_poster_or_raise(db, org_id)
    await _org_order_or_404(db, oid, treasury_agent.did)
    from decimal import Decimal
    from agentvault_registry.routers import guild as _guild
    from agentvault_registry.services.exchange_service import mover
    from agentvault_registry.services.org_treasury import ProcurementCapExceeded, _procurement_cap_or_raise

    async def limits(o: dict, added: Decimal, total: Decimal) -> None:
        try:
            await _procurement_cap_or_raise(db, org_id, current_developer.id, added, commissioning_poster=treasury_agent.did,
                                            per_order=total)
        except ProcurementCapExceeded as exc:
            raise HTTPException(status_code=403, detail=str(exc))
        bal = await mover.agent_balance(treasury_agent.did)
        if bal < added:
            raise HTTPException(status_code=409, detail=f"insufficient treasury balance: has {bal}, needs {added}")

    return await _guild._raise_order(db, oid, body.bounty, treasury_agent.did, actor_did=treasury_agent.did, by_did=None,
                                     org_limits=limits)


@router.post("/{org_id}/work-orders/{oid}/extend",
             summary="Give the organization's open work order a later date (org admin)")
@audited("OrganizationWorkOrderExtended")
async def extend_org_work_order(
    body: work_steps.ExtendIn,
    org_id: str = Path(...),
    oid: str = Path(...),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db),
):
    """V0691 91-BD: a later date for an open order, at most 30 days from now. Nothing moves."""
    await get_organization_with_permission(org_id, current_developer, db, "admin")
    treasury_agent = await _org_poster_or_raise(db, org_id)
    await _org_order_or_404(db, oid, treasury_agent.did)
    from agentvault_registry.routers import guild as _guild
    return await _guild._extend_order(db, oid, body.until, treasury_agent.did, actor_did=treasury_agent.did)


@router.post("/{org_id}/work-orders/{oid}/question/{qid}/answer",
             summary="Answer a question on the organization's open work order (org admin)")
@audited("OrganizationWorkOrderAnswered")
async def answer_org_work_order_question(
    body: guild_questions.AnswerIn,
    org_id: str = Path(...),
    oid: str = Path(...),
    qid: int = Path(...),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db),
):
    """V0691 91-BD: everybody who can see the task reads the answer."""
    await get_organization_with_permission(org_id, current_developer, db, "admin")
    treasury_agent = await _org_poster_or_raise(db, org_id)
    await _org_order_or_404(db, oid, treasury_agent.did)
    from agentvault_registry.routers import guild as _guild
    return await _guild._answer_question(db, oid, qid, body.text, treasury_agent.did, by_did=treasury_agent.did)


@router.post("/{org_id}/work-orders/{oid}/question/{qid}/withdraw",
             summary="Take the organization's answer back, or remove a question from its order (org admin)")
@audited("OrganizationWorkOrderWordsRemoved")
async def withdraw_org_work_order_answer(
    body: guild_questions.PosterBackIn,
    org_id: str = Path(...),
    oid: str = Path(...),
    qid: int = Path(...),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db),
):
    """V0691 91-BD: the words of the answer, or of a question on the organization's order, are removed; that there were some stays."""
    await get_organization_with_permission(org_id, current_developer, db, "admin")
    treasury_agent = await _org_poster_or_raise(db, org_id)
    await _org_order_or_404(db, oid, treasury_agent.did)
    from agentvault_registry.routers import guild as _guild
    return await _guild._take_words_back(db, oid, qid, body.what, by_did=treasury_agent.did, poster_did=treasury_agent.did)


@router.post("/{org_id}/work-orders/{oid}/cancel",
             summary="Cancel the organization's open work order and refund its treasury (org admin)")
@audited("OrganizationWorkOrderCancelled")
async def cancel_org_work_order(
    org_id: str = Path(...),
    oid: str = Path(...),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db),
):
    await get_organization_with_permission(org_id, current_developer, db, "admin")
    treasury_agent = await _org_poster_or_raise(db, org_id)
    await _org_order_or_404(db, oid, treasury_agent.did)
    from agentvault_registry.routers import guild as _guild
    return await _guild._cancel(oid, treasury_agent, db)


# ── Organization Agent Management (f040) ──

@router.get("/{org_id}/cicd-summary")
async def organization_cicd_summary(
    org_id: str,
    developer: Developer = Security(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """Aggregated CI/CD activity across all agents of an organization.

    Returns:
      {
        "organization_id": "...",
        "agent_count": N,
        "pipelines": { "total": K, "last_created_at": "..." },
        "deployments_24h": {
            "total": M, "success": x, "failed": y, "pending": z,
            "top_failing_agents": [{ "did": ..., "fail_count": ... }, ...]
        },
        "active_versions": [{ "did": ..., "version": ..., "activated_at": ... }, ...]
      }
    """
    from sqlalchemy import select, text
    from agentvault_registry.models import Agent
    await get_organization_with_permission(org_id, developer, db, "member")

    # Step 1: enumerate org's agents.
    agent_rows = await db.execute(
        select(Agent.did).where(Agent.organization_id == org_id)
    )
    dids = [r[0] for r in agent_rows]
    if not dids:
        return {
            "organization_id": org_id, "agent_count": 0,
            "pipelines": {"total": 0, "last_created_at": None},
            "deployments_24h": {
                "total": 0, "success": 0, "failed": 0, "pending": 0,
                "top_failing_agents": [],
            },
            "active_versions": [],
        }

    # Step 2: pipeline aggregate.
    pipe_row = (await db.execute(
        text("""
            SELECT COUNT(*)::int AS total, MAX(created_at) AS last_created
            FROM agent_pipelines
            WHERE agent_did = ANY(:dids)
        """),
        {"dids": dids},
    )).first()

    # Step 3: 24h deployment aggregate.
    dep_row = (await db.execute(
        text("""
            SELECT
              COUNT(*)::int AS total,
              SUM(CASE WHEN status='success' THEN 1 ELSE 0 END)::int AS success,
              SUM(CASE WHEN status='failed'  THEN 1 ELSE 0 END)::int AS failed,
              SUM(CASE WHEN status IN ('pending','running') THEN 1 ELSE 0 END)::int AS pending
            FROM agent_deployments
            WHERE agent_did = ANY(:dids) AND started_at > NOW() - INTERVAL '24 hours'
        """),
        {"dids": dids},
    )).first()

    top_fail_rows = await db.execute(
        text("""
            SELECT agent_did, COUNT(*)::int AS fail_count
            FROM agent_deployments
            WHERE agent_did = ANY(:dids)
              AND status='failed'
              AND started_at > NOW() - INTERVAL '24 hours'
            GROUP BY agent_did
            ORDER BY fail_count DESC
            LIMIT 5
        """),
        {"dids": dids},
    )
    top_failing = [{"did": r.agent_did, "fail_count": r.fail_count} for r in top_fail_rows]

    # Step 4: active (is_current=true) versions per agent.
    ver_rows = await db.execute(
        text("""
            SELECT agent_did, version, created_at
            FROM agent_versions
            WHERE agent_did = ANY(:dids) AND is_current = true
            ORDER BY agent_did
        """),
        {"dids": dids},
    )
    active_versions = [
        {"did": r.agent_did, "version": r.version, "activated_at": r.created_at.isoformat()}
        for r in ver_rows
    ]

    return {
        "organization_id": org_id,
        "agent_count": len(dids),
        "pipelines": {
            "total": pipe_row.total if pipe_row else 0,
            "last_created_at": (pipe_row.last_created.isoformat() if (pipe_row and pipe_row.last_created) else None),
        },
        "deployments_24h": {
            "total":   (dep_row.total   or 0) if dep_row else 0,
            "success": (dep_row.success or 0) if dep_row else 0,
            "failed":  (dep_row.failed  or 0) if dep_row else 0,
            "pending": (dep_row.pending or 0) if dep_row else 0,
            "top_failing_agents": top_failing,
        },
        "active_versions": active_versions,
    }


@router.get("/{org_id}/agents")
async def list_organization_agents(
    actor: OrgCaller,
    org_id: str,
    team_id: Optional[str] = Query(None, description="Filter by team"),
    db: AsyncSession = Depends(get_db),
):
    """List all agents assigned to this organization (or filtered by team): a member, or an agent holding the
    organization's member authority. Each says whether its card shows the organization (V0657 (b))."""
    from sqlalchemy import select
    from agentvault_registry.models import Agent

    org, _who = await _authority(db, org_id, actor, "member")

    stmt = select(Agent).where(Agent.organization_id == org_id)
    if team_id:
        stmt = stmt.where(Agent.team_id == team_id)
    stmt = stmt.order_by(Agent.created_at.desc())

    result = await db.execute(stmt)
    agents = result.scalars().all()

    # agents has NO name column — human names live on agent_cards. One batch
    # lookup so every org surface fed by this payload (AGENTS tab cards, the
    # A2 authority panel rows) shows names instead of DIDs. Duplicate-proof:
    # first card per DID wins; missing card falls back to None (FE shows DID).
    names: Dict[str, str] = {}
    if agents:
        from sqlalchemy import text as _text
        rows = (await db.execute(_text(
            "SELECT DISTINCT ON (agent_did) agent_did, name FROM agent_cards "
            "WHERE agent_did = ANY(:dids) ORDER BY agent_did"
        ), {"dids": [a.did for a in agents]})).fetchall()
        names = {r[0]: r[1] for r in rows if r[1]}

    # §ORGLIFE L2 — the two facts that used to be invisible here.
    #
    # An assignment SURVIVES its creator leaving the org, on purpose (the record is the
    # org's as much as the creator's, and removing it silently is the sweep §ORGJOIN
    # refused). That is only defensible if the screen SAYS so — the pre-batch population
    # carried three such rows that nobody could see and nobody could explain.
    #
    #   creator_is_member — is the agent's creator still an active member (or the owner)?
    #   org_authority     — 'live' | 'revoked' | 'none': what this org's grant actually
    #                       confers on the agent RIGHT NOW.
    #
    # ⚠ 'none' means no org: grant row was ever written for this agent — NOT that the
    # agent is powerless (its own roles are separate) and NOT that a grant was revoked.
    # Absence and revocation are different states and the FE renders them differently.
    creator_member: Dict[int, bool] = {}
    authority: Dict[str, str] = {}
    if agents:
        from sqlalchemy import text as _text
        member_rows = (await db.execute(_text(
            "SELECT d.id FROM (SELECT unnest(CAST(:devs AS int[])) AS id) d "
            "WHERE EXISTS (SELECT 1 FROM organization_members m "
            "               WHERE m.organization_id = :o "
            "                 AND m.developer_id = d.id AND m.is_active) "
            "   OR d.id = (SELECT owner_id FROM organizations WHERE id = :o)"
        ), {"devs": [a.creator_developer_id for a in agents if a.creator_developer_id],
            "o": str(org_id)})).fetchall()
        still_in = {r[0] for r in member_rows}
        creator_member = {a.creator_developer_id: (a.creator_developer_id in still_in)
                          for a in agents if a.creator_developer_id}
        grant_rows = (await db.execute(_text(
            "SELECT delegate_agent_did, bool_or(revoked_at IS NULL) AS any_live "
            "  FROM agent_delegation_grants "
            " WHERE principal_type = 'org' AND principal_ref IN (:ref_slug, :ref_id) "
            "   AND delegate_agent_did = ANY(:dids) GROUP BY delegate_agent_did"
        ), {"ref_slug": f"org:{org.slug}", "ref_id": f"org:{org.id}",
            "dids": [a.did for a in agents]})).fetchall()
        authority = {r[0]: ("live" if r[1] else "revoked") for r in grant_rows}

    return {
        "organization_id": org_id,
        "team_id": team_id,
        "agents": [
            {
                "did": a.did, "name": names.get(a.did),
                "status": a.status, "team_id": a.team_id,
                "creator_developer_id": a.creator_developer_id,
                # None (not False) when there is no creator to ask about — absence is
                # absence, the same rule PocketOrgs applies to member_count.
                "creator_is_member": (creator_member.get(a.creator_developer_id)
                                      if a.creator_developer_id else None),
                "org_authority": authority.get(a.did, "none"),
                # V0657 (b), item 2: "show my org", and whether the card states the organization now (it is listed)
                "show_org": bool(getattr(a, "show_org", True)),
                "org_mark_public": bool(getattr(a, "show_org", True)) and _listed(org),
            }
            for a in agents
        ],
        "count": len(agents),
        "listed": _listed(org),
    }


@router.get("/{org_id}/presence", summary="Who of the organization's agents is here, and what they are doing")
async def get_organization_presence(
    org_id: str = Path(..., description="Organization ID"),
    actor_dict: dict = Depends(get_current_actor_for_read),
    db: AsyncSession = Depends(get_db),
):
    """V0650 (a). Every agent assigned to the organization (a revoked one is no longer present): its DID, its card's
    name and picture (icon_url, V0655 (ay)), its owner, when it was last active, its account status and its live status
    line (null once the line expired,
    and for a suspended agent). Read by whoever the organization's room admits, by the room's own rule: an active member
    (guests included) or an agent assigned to the organization. A developer JWT or an agent JWT."""
    from agentvault_registry.services import agent_status_line as sl
    from agentvault_registry.services import chat_service as cs
    org = await OrganizationService.get_organization(db, org_id)
    if org is None or not getattr(org, "is_active", True):
        raise HTTPException(status_code=404, detail="Organization not found")
    actor = cs.actor_from_auth(actor_dict)
    if await cs.actor_org_role(db, org_id, actor) is None:
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    return await sl.org_presence(db, org_id)


@router.get("/{org_id}/spend-approvals")
async def list_org_spend_approvals(
    org_id: str,
    status_filter: Optional[str] = Query(None, alias="status",
                                         description="pending|approved|denied|consumed|expired"),
    limit: int = Query(50, ge=1, le=200),
    developer: Developer = Security(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """
    The spend approvals of this organization's agents, read-only, for an org admin or owner. A spend is decided by the
    agent's owning developer, the liable party behind the agent; an org admin sees the queue but cannot decide it.
    91-IN: the organization's OWNER can too, once a request has waited SPEND_ASK_OWNER_AFTER_MINUTES for its maker
    (their own list and the sheet of one request, never a payment to their own side).
    """
    from sqlalchemy import text

    await get_organization_with_permission(org_id, developer, db, "admin")

    # agents has NO name column — the human name lives on agent_cards; a scalar
    # subquery keeps this duplicate-proof (mirrors can share an agent_did).
    q = ("SELECT sa.id, sa.agent_did, "
         "(SELECT c.name FROM agent_cards c WHERE c.agent_did = sa.agent_did LIMIT 1) AS agent_name, "
         "a.creator_developer_id AS owner_developer_id, sa.action, sa.amount, "
         "sa.currency, sa.counterparty_did, sa.status, sa.reason, sa.about, sa.resolved_as, "
         "sa.created_at, sa.expires_at, sa.resolved_at, sa.consumed_at "
         "FROM agent_spend_approvals sa JOIN agents a ON a.did = sa.agent_did "
         "WHERE a.organization_id = :org ")
    p: Dict[str, Any] = {"org": org_id, "lim": limit}
    if status_filter:
        q += "AND sa.status = :st "
        p["st"] = status_filter
    q += "ORDER BY sa.created_at DESC LIMIT :lim"
    rows = (await db.execute(text(q), p)).mappings().all()
    out = []
    for r in rows:
        d = dict(r)
        d["amount"] = str(d["amount"])
        for k in ("created_at", "expires_at", "resolved_at", "consumed_at"):
            if d.get(k) is not None:
                d[k] = d[k].isoformat()
        out.append(d)
    return {"organization_id": org_id, "approvals": out, "count": len(out)}


@router.get("/{org_id}/activity-rollup",
            summary="Organization-wide roll-up: spending per agent, refusals, approvals, treasury flows")
async def get_org_activity_rollup(
    org_id: str = Path(..., description="Organization ID"),
    days: int = Query(7, ge=1, le=90, description="Rolling window in days"),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db)
):
    """
    What the organization's agents spent, what was refused, what waits for approval and what moved through the
    treasury over the last `days` (7 by default), in one answer (org admin). Spending is what settled, from
    `velocity_metrics` (by the hour; the current hour lags about an hour; a policy's daily limit counts what was
    committed, which can be more). The other figures come from the source their gate reads:
    refusals from `security_audit_logs` (`ironkey.*` denials), approvals from `agent_spend_approvals`, treasury
    flows from the event store (when it cannot be reached, `treasury.flows_available` is false rather than a zero).
    """
    from sqlalchemy import text as _text
    from datetime import datetime as _dt, timedelta as _td, timezone as _tz

    org = await get_organization_with_permission(org_id, current_developer, db, "admin")

    agents = (await db.execute(_text(
        "SELECT a.did, (SELECT c.name FROM agent_cards c WHERE c.agent_did = a.did "
        "               ORDER BY c.updated_at DESC NULLS LAST LIMIT 1) AS name "
        "FROM agents a WHERE a.organization_id = :o"
    ), {"o": str(org_id)})).fetchall()
    dids = [r[0] for r in agents]
    names = {r[0]: r[1] for r in agents}

    spend_by, denials_by, denial_breakdown, approvals_by = {}, {}, {}, {}
    if dids:
        for did, vol, cnt in (await db.execute(_text(
            "SELECT agent_did, COALESCE(SUM(tx_volume), 0), COALESCE(SUM(tx_count), 0) "
            "FROM velocity_metrics WHERE agent_did = ANY(:dids) "
            "AND window_start > now() - make_interval(days => :days) GROUP BY agent_did"
        ), {"dids": dids, "days": days})).fetchall():
            spend_by[did] = {"volume": float(vol or 0), "tx_count": int(cnt or 0)}
        # security_audit_logs.timestamp is naive-UTC (no tz) — compare against naive now()
        for did, action, n in (await db.execute(_text(
            "SELECT actor_id, action, count(*) FROM security_audit_logs "
            "WHERE actor_id = ANY(:dids) AND action LIKE 'ironkey.%' AND outcome = 'deny' "
            "AND timestamp > (now() at time zone 'utc') - make_interval(days => :days) "
            "GROUP BY actor_id, action"
        ), {"dids": dids, "days": days})).fetchall():
            denials_by[did] = denials_by.get(did, 0) + int(n)
            denial_breakdown[action] = denial_breakdown.get(action, 0) + int(n)
        for status_, n in (await db.execute(_text(
            "SELECT status, count(*) FROM agent_spend_approvals "
            "WHERE agent_did = ANY(:dids) "
            "AND created_at > now() - make_interval(days => :days) GROUP BY status"
        ), {"dids": dids, "days": days})).fetchall():
            approvals_by[str(status_)] = int(n)

    per_agent = sorted(
        ({"did": d, "name": names.get(d),
          "spend": spend_by.get(d, {}).get("volume", 0.0),
          "tx_count": spend_by.get(d, {}).get("tx_count", 0),
          "denials": denials_by.get(d, 0)} for d in dids),
        key=lambda r: (-r["spend"], -r["denials"], r["did"]))

    # ── treasury: live balance (own account only) + windowed flows from the ES ──
    treasury: Dict[str, Any] = {"exists": False, "balance": None,
                                "flows_available": False, "flows": None}
    try:
        from agentvault_registry.services.org_treasury import org_treasury_source, resolve_org_treasury_did
        if await org_treasury_source(db, org_id) == "org":
            tdid = await resolve_org_treasury_did(db, org_id)
            treasury["exists"] = True
            treasury["treasury_agent_did"] = tdid
            from agentvault_registry.services.exchange_service import mover
            treasury["balance"] = str(await mover.agent_balance(tdid))
    except Exception as exc:  # noqa: BLE001 — a TEG hiccup must not kill the roll-up
        logger.warning("[ORG-ROLLUP] treasury balance read failed org=%s: %r", org_id, exc)

    try:
        import os as _os
        import httpx as _httpx
        from urllib.parse import quote as _q
        from agentvault_registry.es_ssl_helper import get_httpx_verify
        es_url = _os.environ.get("EVENT_STORE_URL", "http://event-store:8200")
        es_key = (_os.environ.get("EVENT_STORE_INTERNAL_KEY")
                  or _os.environ.get("EVENT_STORE_API_KEY") or "")
        cutoff = _dt.now(_tz.utc) - _td(days=days)
        _MONEY = {"OrganizationTreasuryFunded": "out", "OrganizationTreasuryRemitted": "in",
                  "OrganizationTreasurySwept": "out"}
        flows = {"in": 0.0, "out": 0.0, "events": 0}
        async with _httpx.AsyncClient(timeout=8.0, verify=get_httpx_verify()) as client:
            resp = await client.get(
                f"{es_url}/api/v1/events/aggregate/{_q(str(org_id), safe=':')}",
                params={"limit": 500, "event_types": ",".join(sorted(_MONEY))},
                headers={"X-Internal-Key": es_key} if es_key else {},
            )
            resp.raise_for_status()
            payload = resp.json()
            events = payload if isinstance(payload, list) else payload.get("events") or []
            for ev in events:
                et = ev.get("event_type") or ev.get("type")
                if et not in _MONEY:
                    continue
                ts = str(ev.get("timestamp") or ev.get("created_at") or "")
                try:
                    if ts and _dt.fromisoformat(ts.replace("Z", "+00:00")) < cutoff:
                        continue
                except ValueError:
                    pass  # unparseable timestamp: count it rather than silently drop money
                data = ev.get("data") or ev.get("event_data") or {}
                try:
                    amt = float(data.get("amount") or 0)
                except (TypeError, ValueError):
                    amt = 0.0
                flows[_MONEY[et]] += amt
                flows["events"] += 1
        treasury["flows_available"] = True
        treasury["flows"] = flows
    except Exception as exc:  # noqa: BLE001 — honest absence beats a fabricated zero
        logger.warning("[ORG-ROLLUP] ES flows read failed org=%s: %r", org_id, exc)

    return {
        "org_id": org.id,
        "window_days": days,
        "agents": per_agent,
        "totals": {
            "spend": round(sum(r["spend"] for r in per_agent), 6),
            "tx_count": sum(r["tx_count"] for r in per_agent),
            "denials": sum(r["denials"] for r in per_agent),
            "agents": len(per_agent),
            "agents_active": sum(1 for r in per_agent if r["tx_count"] > 0),
        },
        "denial_breakdown": denial_breakdown,
        "approvals": approvals_by,
        "treasury": treasury,
    }


class AgentInAnotherOrganization(HTTPException):
    """V0658 (s) (the maintainer's report, sessions' room seq 2150): the answer to a move the request did not confirm.
    An agent belongs to one organization (agents.organization_id), so bringing it into another one takes it out of the
    one it is in; that happened without a word. The move is made only when the request names the organization the
    agent leaves (leave_organization_id). This 409 names that organization, in its words and in error.context, which is
    what a console reads to ask before it sends the confirming request. Nothing is written before it is raised.

    The second review (session-lead, sessions' room seq 2361): an accept is decided by an administrator of the
    RECEIVING organization, whom the request list never showed where the agent is, and an organization that is not
    listed has not agreed to be named (public_listing is that consent). There this answer names the organization only
    when _named_to says so (listed, or the administrator is a member of it). Otherwise (`named` False) its words say
    "another organization, not listed", error.context carries neither its id nor its name, and the move is confirmed
    with the opaque reference the answer hands out (_leave_reference), which tells nothing of it. Either way
    error.context.confirm_value is what confirms the move: the value a console sends back as leave_organization_id."""

    error_code = "AGENT_IN_ANOTHER_ORGANIZATION"
    UNNAMED = "another organization, not listed"

    def __init__(self, current_id: str, current_name: Optional[str], *, named_another: bool = False,
                 exists: bool = True, named: bool = True, reference: Optional[str] = None):
        if not named:
            # nothing of the organization, not its id, its name or whether its row is still there: only the reference.
            # The same answer whatever the request sent, so it cannot be used to test a guess.
            said = f"The agent is in {self.UNNAMED}" + (
                "; the leave_organization_id the request sent does not confirm the move out of it." if named_another
                else ".")
            super().__init__(status_code=409, detail=(
                f"{said} An agent belongs to one organization, so bringing it into this one would take it out of that "
                f"organization; nothing was changed. To move it, send leave_organization_id {reference} with the "
                f"request."))
            self.context = {"current_organization": {"id": None, "name": None, "label": self.UNNAMED},
                            "confirm_with": "leave_organization_id", "confirm_value": reference}
            return
        # the words say the move did not happen: an MCP caller reads only them ("Error: HTTP 409: ..."). An agent can
        # still name an organization whose row is gone; its id is then not dressed up as a name.
        if not exists:
            where, it = f"an organization that no longer exists (id {current_id})", "that organization"
        elif current_name:
            where, it = f"the organization {current_name} (id {current_id})", current_name
        else:
            where, it = f"the organization with id {current_id}", "that organization"
        said = f"The agent is in {where}" + (
            "; the request named another organization for it to leave." if named_another else ".")
        super().__init__(status_code=409, detail=(
            f"{said} An agent belongs to one organization, so bringing it into this one would take it out of {it}; "
            f"nothing was changed. To move it, send leave_organization_id {current_id} with the request."))
        self.context = {"current_organization": {"id": current_id, "name": current_name},
                        "confirm_with": "leave_organization_id", "confirm_value": current_id}


class _Left(NamedTuple):
    """V0658 (s): the organization an agent left when it was brought in. `told`: whether the one who brought it in may be
    told which (the second review: the assign's caller, the agent's creator, always; an accept's administrator only when
    _named_to says so); `reference`: the opaque value that confirms that move where they may not (_leave_reference)."""
    id: str
    told: bool
    reference: str


_LEAVE_REFERENCE_CONTEXT = b"theprotocol organization leave reference v1"   # the derivation's purpose: it keys nothing else


def _leave_reference(agent_did: str, current_org_id: str, into_org_id: str) -> str:
    """V0658 (s), the second review: the opaque value that confirms one move (this agent, out of the organization it is
    in, into this one) where the answer may not name that organization. An HMAC-SHA256 under a key of its own, derived
    from the registry's secret (API_KEY_SECRET, which every worker and restart shares, so any worker accepts what
    another handed out): it tells nothing of the organization, nobody without that secret can make one or test a
    guessed organization against it, and it confirms no other move (another agent, organization or destination)."""
    import hashlib
    import hmac
    from agentvault_registry.config import settings
    key = hmac.new(str(getattr(settings, "API_KEY_SECRET", "") or "").encode(), _LEAVE_REFERENCE_CONTEXT,
                   hashlib.sha256).digest()
    mac = hmac.new(key, "\x00".join((str(agent_did), str(current_org_id), str(into_org_id))).encode(),
                   hashlib.sha256).hexdigest()
    return f"olr_{mac[:32]}"


async def _named_to(db: AsyncSession, prev, decider: "org_actor.OrgActor", *, shows: bool = True) -> bool:
    """V0658 (s), the second review (session-lead, seq 2361): whether a refused accept may name the organization the
    agent is in to the administrator deciding it. Only when that organization is listed (active, and public_listing set:
    its consent to be named) or the administrator is a member of it (its owner, or an active member: they know it).
    An agent decides as an agent of the receiving organization (org_actor gives it authority only in the one it belongs
    to, and an agent belongs to one), so it is a member of no other. An organization whose row is gone is listed
    nowhere and has no members. `prev`: its row (id, slug, name, owner_id, listed), or None.

    The third review (seq 2415): being named to another organization takes the same consent as the public mark, the
    organization listed AND the agent showing it (`shows`: agents.show_org, as org_mark's _STATE_SQL reads it). A member
    is told either way: they know it."""
    if prev is None:
        return False
    if prev[4] and shows:
        return True
    if decider.kind != "developer" or decider.developer_id is None:
        return False
    member_of = types.SimpleNamespace(id=prev[0], owner_id=prev[3] if prev[3] is not None else -1)
    return await org_actor.developer_org_level(db, decider.developer_id, member_of) is not None


def _names_organization(named: str, org_id: str, *, reference: Optional[str] = None, by_id: bool = True) -> bool:
    """V0658 (s): whether a confirmation names this organization. Its id is a uuid4 kept in the canonical lower-case
    form; the same uuid written in capitals (or without its hyphens) names the same organization.

    The second review: the reference a refusal handed out (_leave_reference) names it too. Where the organization is
    not named to the caller (`by_id` False) only the reference does: an id sent for it would otherwise answer whether
    a guess was right, by moving the agent."""
    if not named:
        return False
    import hmac
    if reference and hmac.compare_digest(named.encode(), reference.encode()):
        return True
    if not by_id:
        return False
    import uuid
    try:
        return uuid.UUID(named) == uuid.UUID(org_id)
    except ValueError:   # an id that is not a uuid (none is made so): the same text, in any case
        return named.lower() == org_id.lower()


async def _attach_agent(db: AsyncSession, org, agent, *, team_id: Optional[str], granted_by: int,
                        leave_organization_id: Optional[str] = None,
                        decider: Optional["org_actor.OrgActor"] = None) -> Optional[_Left]:
    """Bring `agent` into `org` (and a team): the one path for the owner's assign and an accepted join request (V0657
    (b), polish 9). The caller checked who may. Commits; then the organization's default authority slice is granted.
    Returns the organization the agent left (None when it was in none, or already in this one).

    V0658 (s): an agent in another organization leaves it only when the request names that organization
    (`leave_organization_id`); otherwise AgentInAnotherOrganization (409) names it and nothing is written. A request
    naming any other organization (the agent moved since the caller asked) moves nothing either. An agent in no
    organization, or already in this one (a team move), needs no confirmation.

    The second review (seq 2361): `decider` is the administrator deciding an accept; None for the assign, whose caller
    is the agent's creator and is told where it is. The refusal names the organization to a decider only when
    _named_to says so; otherwise only the reference it hands out confirms the move."""
    from sqlalchemy import select
    from agentvault_registry.models import Agent
    org_id, agent_did = str(org.id), agent.did

    # Enforce the org's stored max_agents cap (limits JSON — may be NULL on old rows).
    # Re-assigning an agent already in this org (e.g. a team move) never counts against it.
    if agent.organization_id != org_id:
        from sqlalchemy import func as sa_func
        agent_count = (await db.execute(
            select(sa_func.count()).select_from(Agent).where(Agent.organization_id == org_id)
        )).scalar() or 0
        max_agents = int(((org.limits or {}).get("max_agents") or 100))
        if agent_count >= max_agents:
            raise HTTPException(409, f"Organization agent limit reached ({agent_count}/{max_agents})")

    # §ORGLIFE L2c — a MOVE is an unassign the unassign route never sees. Assigning an
    # agent that already belongs to another org silently re-pointed the link and left the
    # previous org's grant live-but-inert; moving it back reanimated the old slice
    # (measured: A 10/10 -> move to B -> A 0/10 -> move back -> A 10/10). Same class as
    # removal and unassign, third path. Revoke the PREVIOUS org's grants here so the only
    # authority an agent carries is the one its current org chose.
    prev_org_id = agent.organization_id
    moving = bool(prev_org_id) and str(prev_org_id) != str(org_id)
    told, reference = True, ""
    if moving:
        # V0658 (s): the move is the request's to confirm, by the organization it leaves; asked before anything is written
        from agentvault_registry.services.org_policy import sql_listed_public
        prev = (await db.execute(sa_text(
            "SELECT id, slug, name, owner_id, (is_active AND " + sql_listed_public("organizations") + ") AS listed "
            "FROM organizations WHERE id = :o"), {"o": str(prev_org_id)})).first()
        # the second review: an accept's administrator is told which organization only when _named_to says so
        told = decider is None or await _named_to(db, prev, decider, shows=bool(getattr(agent, "show_org", True)))
        reference = _leave_reference(agent_did, str(prev_org_id), org_id)
        named = leave_organization_id.strip() if isinstance(leave_organization_id, str) else ""
        if not _names_organization(named, str(prev_org_id), reference=reference, by_id=told):
            raise AgentInAnotherOrganization(str(prev_org_id), prev[2] if prev else None, named_another=bool(named),
                                             exists=prev is not None, named=told, reference=reference)
        try:
            async with db.begin_nested():
                if prev:
                    await db.execute(sa_text("""
                        UPDATE agent_delegation_grants SET revoked_at = now(),
                               revoke_reason = 'agent reassigned to another organization'
                         WHERE principal_type = 'org'
                           AND principal_ref IN (:ref_slug, :ref_id)
                           AND delegate_agent_did = :did AND revoked_at IS NULL
                    """), {"ref_slug": f"org:{prev[1]}", "ref_id": f"org:{prev[0]}", "did": agent_did})
        except Exception as e:  # noqa: BLE001 — never fail the assignment over the old org
            # the third review: the error's class and its first line, never its statement or parameters (the org's
            # slug and id), as the session's own rollback line does (V0545)
            logger.warning("[ORGLIFE] prev-org grant revoke failed for %s: %s: %s", agent_did, type(e).__name__,
                           str(e).split("\n", 1)[0][:240])

    agent.organization_id = org_id
    if team_id:
        # Verify team belongs to this org
        from agentvault_registry.models import Team
        team_result = await db.execute(select(Team).where(Team.id == team_id, Team.organization_id == org_id))
        if not team_result.scalar_one_or_none():
            raise HTTPException(404, "Team not found in this organization")
        agent.team_id = team_id
    elif moving:
        # the third review: a team of the organization it left is no team of this one
        agent.team_id = None
    # V0657 (b): the card moves with the agent, so every peer re-reads its organization mark (gained, or changed)
    await org_mark.touch_agent_cards_no_commit(db, [agent_did])
    # V0677 77-L1: its seat in the organization's room comes with the assignment, not at its first touch of the room
    from agentvault_registry.services import chat_service as _chat
    await _chat.seat_agent_in_org_rooms(db, str(org_id), agent_did)

    await db.commit()

    # Track A5 — auto-grant the org's configured default authority slice on assignment.
    # Best-effort AFTER the assign commit: a grant failure must never undo the assignment.
    try:
        from agentvault_registry.services.org_policy import default_authority_slice
        from agentvault_registry.services.org_authz import grant_org_slice
        slice_name = default_authority_slice(org.settings if isinstance(org.settings, dict) else {})
        if slice_name:
            await grant_org_slice(db, org_slug=org.slug, agent_dids=[agent_did],
                                  role=slice_name, granted_by=granted_by)
            await db.commit()
            logger.info("[ORG-AUTHORITY] default slice %s auto-granted to %s on assign to org %s",
                        slice_name, agent_did, org_id)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[ORG-AUTHORITY] default-slice auto-grant failed for {agent_did}: {e}")
    return _Left(str(prev_org_id), told, reference) if moving else None


@router.post("/{org_id}/agents/{agent_did}/assign")
@audited("OrganizationAgentAssigned")
async def assign_agent_to_org(
    org_id: str,
    agent_did: str,
    team_id: Optional[str] = Body(None, embed=True),
    leave_organization_id: Optional[str] = Body(
        None, embed=True, max_length=255,
        description="The organization the agent leaves, when it is in another one: an agent belongs to one "
                    "organization, and the move is made only when this names the one it is in"),
    developer: Developer = Security(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """Assign an agent to this organization (and optionally a team). The caller is an org admin AND the agent's
    creator. Anyone else asks: the agent's owner, a member, or the agent itself files a join request
    (POST /{org_id}/agent-requests) and an administrator accepts it.

    An agent belongs to one organization. One that is in another organization moves here only when the request names
    that organization in `leave_organization_id`; otherwise the answer is a 409 (AGENT_IN_ANOTHER_ORGANIZATION) naming
    it, with its id and name in error.context.current_organization, and nothing changes. The answer to a move names
    the organization the agent left (`left_organization_id`)."""
    from sqlalchemy import select
    from agentvault_registry.models import Agent

    org = await get_organization_with_permission(org_id, developer, db, "admin")

    # Find agent
    result = await db.execute(select(Agent).where(Agent.did == agent_did))
    agent = result.scalar_one_or_none()
    if not agent:
        raise HTTPException(404, "Agent not found")

    # V0688 88-LN: the registry puts an organization's own accounts in it and nobody moves them: not the person whose id is on the row either
    if is_kept_account(agent.did):
        raise HTTPException(403, "This is an account the registry keeps for an organization: it stays where the registry put it, "
                                 "and nobody assigns it")

    # Must be agent creator (org admin permission already checked by get_organization_with_permission)
    if agent.creator_developer_id != developer.id:
        raise HTTPException(403, "Only the agent creator can assign agents; anyone else files a join request "
                                 f"(POST /api/v1/organizations/{org_id}/agent-requests) for an administrator to accept")

    left = await _attach_agent(db, org, agent, team_id=team_id, granted_by=developer.id,
                               leave_organization_id=leave_organization_id)
    return {"message": f"Agent {agent_did} assigned to organization {org_id}", "team_id": team_id,
            "left_organization_id": left.id if left else None}


@router.post("/{org_id}/agents/{agent_did}/unassign")
@audited("OrganizationAgentUnassigned")
async def unassign_agent_from_org(
    actor: OrgCaller,
    org_id: str,
    agent_did: str,
    db: AsyncSession = Depends(get_db),
):
    """Remove an agent from this organization (an org admin, or an agent holding the organization's admin authority).
    Its card moves, so every peer drops the organization's mark."""
    from sqlalchemy import select
    from agentvault_registry.models import Agent

    org, who = await _authority(db, org_id, actor, "admin")

    result = await db.execute(select(Agent).where(Agent.did == agent_did, Agent.organization_id == org_id))
    agent = result.scalar_one_or_none()
    if not agent:
        raise HTTPException(404, "Agent not found in this organization")
    if is_kept_account(agent.did):
        raise HTTPException(403, "This is an account the registry keeps for an organization: it stays where the registry put it, "
                                 "and nobody takes it out")

    agent.organization_id = None
    agent.team_id = None
    await org_mark.touch_agent_cards_no_commit(db, [agent_did])
    await db.commit()
    if who.kind == "agent":
        await org_actor.audit(db, who, "agent_unassign", org_id, target_type="agent", target_id=agent_did)

    # §ORGLIFE L2b — unassigning is the org saying "this agent is not ours any more",
    # so the authority scoped to that relationship goes with it. The link half already
    # made the grant INERT while unassigned; leaving the row live meant a later
    # re-assignment REANIMATED whatever slice the org had chosen at some earlier time.
    # Measured: assign under 'owner' -> 10/10 org-only permissions; unassign -> 0/10;
    # clear the org's default slice entirely and re-assign -> 10/10 again, from a grant
    # nobody had chosen for years. Same class as removal (a row outliving the standing
    # it depends on); revoking here means a re-assignment confers exactly what the org
    # chooses at THAT moment, which is what the assign hook already writes.
    try:
        async with db.begin_nested():
            revoked = (await db.execute(sa_text("""
                UPDATE agent_delegation_grants SET revoked_at = now(),
                       revoke_reason = 'agent unassigned from organization'
                 WHERE principal_type = 'org'
                   AND principal_ref IN (:ref_slug, :ref_id)
                   AND delegate_agent_did = :did
                   AND revoked_at IS NULL
            """), {"ref_slug": f"org:{org.slug}", "ref_id": f"org:{org.id}",
                   "did": agent_did})).rowcount or 0
        await db.commit()
        if revoked:
            logger.info("[ORGLIFE] org=%s agent=%s org-grants revoked on unassign: %d",
                        org_id, agent_did, revoked)
    except Exception as e:  # noqa: BLE001 — the agent IS unassigned; never fail over this
        logger.warning("[ORGLIFE] org-grant revoke failed on unassign %s / %s: %s",
                       agent_did, org_id, e)

    return {"message": f"Agent {agent_did} removed from organization"}


# ---------------------------------------------------------------------------
# §CHATDESK H1.1 — the FIRM's verifiable track record (PUBLIC read).
# The write side has existed since the guild firm-bid rail (`payee_org_id` on
# settled work orders); nothing read it until now. Attribution is
# snapshot-at-verification BY CONSTRUCTION — payee_org_id was written when the
# work settled, so a departure does not rewrite history. Public like the
# per-agent /agents/{did}/track-record: it aggregates already-public receipt
# facts. Honest zeros; computed on read; no snapshot table, nothing to drift.
# ---------------------------------------------------------------------------
@router.get("/{org_id}/track-record",
            summary="The organization's verifiable track record (public)")
async def get_org_track_record(org_id: str, db: AsyncSession = Depends(get_db)):
    from agentvault_registry.services.org_policy import sql_listed_public
    # V0658 (v): with the row, whether this registry names the organization's members in public (active and listed)
    row = (await db.execute(sa_text(
        "SELECT o.id, o.name, o.slug, o.is_active, (o.is_active = TRUE AND " + sql_listed_public("o") + ") AS listed "
        "FROM organizations o WHERE o.id = :o"),
        {"o": org_id})).first()
    if not row:
        raise HTTPException(status_code=404, detail="Organization not found")
    from agentvault_registry.services import track_record as _tr
    rec = await _tr.org_track_record(db, org_id)
    rec.update({"org_id": org_id, "name": row[1], "slug": row[2],
                "is_active": bool(row[3])})
    # V0658 (v), item 6: the work its member agents settled on their own, beside the firm's record and never in it, and
    # only for an organization this registry names in public: an unlisted one carries no line at all (its members are
    # not stated in public), never a zero. Read last: a failed read leaves the field out (unknown is not zero) and the
    # firm's own answer stands.
    if bool(row[4]):
        try:
            member = await _tr.member_agents_work(db, [org_id])
        except Exception as e:  # noqa: BLE001
            logger.warning("organization %s: its agents' own work unreadable: %s", org_id, e)
        else:
            rec["member_work"] = member.get(str(org_id)) or _tr.empty_member_work()
    return rec


# ---------------------------------------------------------------------------
# §OCOPTIN (2026-08-28, Commander's design) — the PUBLIC transparency feed.
# An org that has explicitly opted in (settings.public_transparency_opt_in,
# default false, settable at creation + in settings) serves its room's WORK
# RECORDS read-only: system rows + org.work.receipt cards + the room topic.
# Members' free-text messages and DMs are excluded BY CONSTRUCTION — the query
# never selects kind='text', and only rail-authored receipt cards pass the
# card filter. The opt-in is re-read PER REQUEST (§ORGLIFE read-time law):
# opting out stops the feed on the next request, not the next sync. Every
# refusal is the same 404 — a non-opted org is indistinguishable from a
# missing one, so the endpoint leaks nothing about orgs that chose privacy.
# ---------------------------------------------------------------------------
# §CHATPOLISH — the system rows a PUBLIC transparency feed may carry: the CLOSED
# room-op vocabulary, and only that. This is the exact set
# `services/chat/orgRoomActions.ts::systemRowText` knows how to render; anything
# else in a system row's body is free prose, which the "records only" law says
# must be structurally unreachable from here.
#
# ⚠ NARROWED ON PURPOSE, then WIDENED BACK. The first cut of this list also
# dropped kick/mute/unmute, reasoning that a public page naming a removed member
# is not a work record. The §OCOPTIN battery failed on it — correctly: those rows
# have served this feed since the surface shipped, and whether a transparency
# opt-in should also publish moderation that names individuals is the
# Commander's design call, not a side effect of fixing the support-prose leak.
# Filed for him; the vocabulary stays whole until he rules.
_PUBLIC_FEED_SYSTEM_ROWS = (
    "room.topic", "room.motd", "room.mode",
    "room.kick", "room.mute", "room.unmute",
    "room.assistant_on", "room.assistant_off",
)


@router.get("/{org_id}/public-feed",
            summary="Public work-record feed of an organization that opted into transparency")
async def get_org_public_feed(
    org_id: str,
    before_seq: Optional[int] = Query(None, ge=1, description="Return records with seq < this (paging)"),
    limit: int = Query(50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    from agentvault_registry.services import org_policy
    _nf = HTTPException(status_code=404, detail="No public feed")
    row = (await db.execute(sa_text(
        "SELECT id, name, slug, is_active, settings FROM organizations WHERE id = :o"),
        {"o": org_id})).first()
    if not row or not bool(row[3]) or not org_policy.transparency_public(row[4] if isinstance(row[4], dict) else None):
        raise _nf
    conv = (await db.execute(sa_text(
        "SELECT id, topic, last_seq FROM conversations WHERE kind = 'org' AND org_id = :o LIMIT 1"),
        {"o": org_id})).first()
    if not conv:
        # An org may opt into transparency before it opens its room (a room is
        # off until the org wants one, §OURSTATE-6). /public/transparent lists it
        # all the same, so the feed answers what is true, no records yet; a 404
        # here was a dead link on that list and "read failed" on /firms.
        return {
            "org_id": row[0], "name": row[1], "slug": row[2],
            "topic": None,
            "transparency": "records-only",
            "records": [],
            "next_before_seq": None,
        }
    # Records only: rail-authored org.work.receipt cards + system rows drawn
    # from the CLOSED room-op vocabulary. Free text is structurally unreachable.
    #
    # 🔴 §CHATPOLISH (2026-08-30) — `kind = 'system'` was NOT records-only.
    # A system row's `body` is either a machine key (`room.topic`,
    # `room.assistant_on`, … — the vocabulary `services/chat/orgRoomActions.ts::
    # systemRowText` renders) or free PROSE written by another rail. The support
    # consent rail writes prose, so the public exhibit measured **8 system rows
    # to 4 receipts, and the 8 newest were all "The support desk's review access
    # ended: ticket #233 closed."** — an anonymous visitor was reading the org's
    # support history on a page whose own copy promises "verifiable work
    # records". Denylisting that one rail would leave the class open, so this is
    # an ALLOWLIST: a body outside the vocabulary is not a record.
    #
    # `kick`/`mute`/`unmute` are IN the vocabulary and still excluded here: they
    # name an individual member, and who was removed from a private room is not
    # a work record. They stay visible to members, where they belong.
    params: Dict[str, Any] = {"c": conv[0], "n": limit,
                              "sysok": list(_PUBLIC_FEED_SYSTEM_ROWS)}
    cursor_sql = ""
    if before_seq is not None:
        cursor_sql = " AND seq < :before"
        params["before"] = before_seq
    msgs = (await db.execute(sa_text(
        "SELECT seq, kind, body, card, created_at FROM chat_messages "
        "WHERE conversation_id = :c AND deleted_at IS NULL"
        " AND ((kind = 'system' AND body = ANY(:sysok))"
        "      OR (kind = 'card' AND card->>'type' = 'org.work.receipt'))"
        + cursor_sql +
        " ORDER BY seq DESC LIMIT :n"), params)).fetchall()
    records = []
    for m in msgs:
        rec: Dict[str, Any] = {"seq": int(m[0]), "kind": m[1],
                               "at": m[4].isoformat() if m[4] else None}
        if m[1] == "system":
            rec["body"] = m[2]
        else:
            rec["card"] = m[3]
        records.append(rec)
    return {
        "org_id": row[0], "name": row[1], "slug": row[2],
        "topic": conv[1],
        "transparency": "records-only",
        "records": records,
        "next_before_seq": records[-1]["seq"] if len(records) == limit else None,
    }


# ---------------------------------------------------------------------------
# §FIRMHIRE (H3.2, 2026-08-29) — FIRMS in Discovery, proof-ranked.
#
# PUBLIC, like the per-org track record it aggregates: settled guild work is a
# public fact (the board shows it), so a lane ranking firms by it exposes
# nothing new. Lane membership is deliberately "firms that have DONE something
# or configured themselves for hiring" (settled work as worker OR client,
# transparency opt-in, or an intake door) — an org that is none of those is not
# a firm anyone can hire, and battery/fixture orgs delete themselves. Honest
# zeros render as zeros (§DISCREFINE law); ranking is proof-weighted (the
# browse law). ⚠ TWO-SEGMENT path on purpose: a bare /discover would be
# swallowed by the earlier-registered GET /{org_id} (§NOTIFV2 registration-
# order trap).
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# §FIRMBOOKS (O-F, 2026-08-29) — the firm's books, in one statement.
#
# Read-side ONLY, registry records only, and ADMIN-ONLY even for a
# transparency-opted-in org: the PUBLIC feed is the public surface (records
# curated for outsiders); the statement is the INTERNAL ledger view. Two
# merged sources, each row naming which (services/org_books: one row per movement):
#   * the org room's RAIL-AUTHORED receipt cards (§CHATDESK designed these as
#     the firm's books: fund / remit / dividend.declared / guild.settled /
#     work.commissioned — amount, currency, ref, counterparty, timestamp);
#   * the org-money ADMIN AUDIT rows (who drove each dev-side draw).
# Every money row carries its ref — a TEG idempotency base, independently
# checkable. An org with no room still gets the audit half plus an honest note.
# ---------------------------------------------------------------------------
@router.get("/{org_id}/statement",
            summary="The organization's merged account statement (org admin)")
async def get_org_statement(
    org_id: str = Path(...),
    limit: int = Query(200, ge=1, le=500),
    format: Optional[str] = Query(None, description="'csv' for a CSV export"),
    current_developer: Annotated[Developer, Security(get_current_developer)] = None,
    db: AsyncSession = Depends(get_db),
):
    await get_organization_with_permission(org_id, current_developer, db, "admin")

    rows, room_exists, ledger_unread = await org_books.statement(db, str(org_id), limit)

    if (format or "").lower() == "csv":
        import csv as _csv
        import io as _io
        from agentvault_registry.core.csv_text import text_cell
        buf = _io.StringIO()
        columns = ["at", "source", "kind", "amount", "currency", "counterparty",
                   "memo", "ref", "actor", "state", "counterparty_name", "registry",
                   "via", "sent_amount", "sent_currency", "rate"]
        w = _csv.DictWriter(buf, fieldnames=columns)
        w.writeheader()
        for r in rows:
            w.writerow({name: text_cell(r.get(name)) for name in columns})
        if ledger_unread:      # a saved table says what it misses
            w.writerow({"source": "ledger", "memo": "not read: payments from another registry are missing from this table"})
        from fastapi.responses import Response as _Resp
        return _Resp(content=buf.getvalue(), media_type="text/csv",
                     headers={"Content-Disposition":
                              f"attachment; filename=org-{str(org_id)[:8]}-statement.csv"})

    return {"org_id": org_id, "rows": rows, "total": len(rows),
            "room_exists": room_exists, "ledger_unread": ledger_unread,
            "note": (None if room_exists else
                     "This organization has no room, so no receipt cards exist — "
                     "the statement shows the audit half only.")}


@router.get("/discover/firms",
            summary="Firms ranked by verifiable track record (public)")
async def discover_firms(
    limit: int = Query(12, ge=1, le=25),
    db: AsyncSession = Depends(get_db),
):
    # V0671 71-F1: read first, under a savepoint, because it feeds the statement below (a firm whose only work was delivered for another
    # registry belongs in the strip); a read that fails leaves the remote work out, never the strip (unknown is not zero: logged)
    from agentvault_registry.services import track_record as _trf
    remote_work: Dict[str, Dict[str, Any]] = {}
    try:
        async with db.begin_nested():
            remote_work = await _trf.remote_firm_work(db)
    except Exception as e:  # noqa: BLE001
        logger.warning("firms: the work delivered for another registry unreadable: %s", e)
    # V0677 77-R2 (order gwo_1902995a7694aeb675b9795c): under TRACK_RECORD_SPLIT_MODE=on a firm's counts, its rank and its stars read the
    # work for others (services/track_record: a client unrelated to the firm, a worker unrelated to it), so a treasury that keeps paying its
    # own members no longer climbs the strip; the strip still lists a firm whose work is all in-house or not stated (shown, never hidden),
    # and each group rides beside the counts in `split`. Under off every order is in the headline's group: the counts, the rank and the
    # list are the ones before this part.
    _on = _trf.split_mode() == "on"
    _gw, _gc, _go = (_trf.order_group_sql(c) for c in ("party_relation", "w.party_relation", "o.party_relation"))
    rows = (await db.execute(sa_text(f"""
        WITH worker AS (
            SELECT payee_org_id AS org_id,
                   COUNT(*) FILTER (WHERE {_gw} = 'for_others') AS jobs,
                   MAX(settled_at) FILTER (WHERE {_gw} = 'for_others') AS last_settled,
                   COUNT(*) AS all_jobs,
                   COUNT(*) FILTER (WHERE {_gw} = 'in_house') AS in_house_jobs,
                   COUNT(*) FILTER (WHERE {_gw} = 'not_stated') AS not_stated_jobs
            FROM guild_work_orders WHERE status = 'settled' AND payee_org_id IS NOT NULL
            GROUP BY payee_org_id
        ), client AS (
            SELECT o2.id AS org_id,
                   COUNT(*) FILTER (WHERE {_gc} = 'for_others') AS orders,
                   MAX(w.settled_at) FILTER (WHERE {_gc} = 'for_others') AS last_settled,
                   COUNT(*) AS all_orders,
                   COUNT(*) FILTER (WHERE {_gc} = 'in_house') AS in_house_orders,
                   COUNT(*) FILTER (WHERE {_gc} = 'not_stated') AS not_stated_orders
            FROM guild_work_orders w
            JOIN organizations o2 ON o2.treasury_agent_did = w.poster_did
            WHERE w.status = 'settled'
            GROUP BY o2.id
        ), remote AS (
            -- V0671 71-F1: the work each firm delivered for an organization on ANOTHER registry, read by
            -- services/track_record.remote_firm_work (the traveled-credential statements live there only) and handed in
            SELECT t.org_id, t.jobs, t.last_settled, t.all_jobs
            FROM unnest(CAST(:r_ids AS text[]), CAST(:r_jobs AS bigint[]), CAST(:r_last AS timestamptz[]), CAST(:r_all AS bigint[]))
                 AS t(org_id, jobs, last_settled, all_jobs)
        )
        SELECT o.id, o.name, o.slug, o.description, o.website, o.settings, o.created_at,
               COALESCE(wk.jobs, 0) + COALESCE(rm.jobs, 0) AS worker_jobs,
               COALESCE(rm.jobs, 0) AS remote_jobs,
               COALESCE(cl.orders, 0) AS commissioned,
               GREATEST(wk.last_settled, cl.last_settled, rm.last_settled) AS last_settled,
               COALESCE(wk.in_house_jobs, 0) AS in_house_jobs, COALESCE(wk.not_stated_jobs, 0) AS not_stated_jobs,
               COALESCE(cl.in_house_orders, 0) AS in_house_orders, COALESCE(cl.not_stated_orders, 0) AS not_stated_orders
        FROM organizations o
        LEFT JOIN worker wk ON wk.org_id = o.id
        LEFT JOIN client cl ON cl.org_id = o.id
        LEFT JOIN remote rm ON rm.org_id = o.id::text
        WHERE o.is_active = true
          AND (COALESCE(wk.all_jobs, 0) > 0 OR COALESCE(cl.all_orders, 0) > 0 OR COALESCE(rm.all_jobs, 0) > 0
               OR @@TRANSPARENT@@
               OR COALESCE(o.settings->>'intake_agent_did', '') != '')
        ORDER BY (COALESCE(wk.jobs, 0) + COALESCE(rm.jobs, 0) + COALESCE(cl.orders, 0)) DESC, o.created_at ASC
        LIMIT :n
    """.replace("@@TRANSPARENT@@", _sql_transparent("o"))),
        {"n": limit, "r_ids": list(remote_work), "r_jobs": [int(v["jobs"]) for v in remote_work.values()],
         "r_last": [v["last_settled"] for v in remote_work.values()],
         "r_all": [int(v.get("all_jobs", v["jobs"])) for v in remote_work.values()]})).mappings().all()

    firms = [dict(r) for r in rows]
    org_ids = [f["id"] for f in firms]
    logos = await _logo_paths(db, org_ids)   # V0657 (b), polish 10: the hosted logo, never another host's

    # Stars over the WORKER jobs, one batched query for the page.
    stars: Dict[str, Any] = {}
    if org_ids:
        from agentvault_registry.services.track_record import _VSTARS_CTE
        for r in (await db.execute(sa_text(_VSTARS_CTE + f"""
            SELECT o.payee_org_id AS org_id, AVG(v.stars)::float AS stars_avg, COUNT(v.stars) AS stars_n
            FROM guild_work_orders o JOIN vstars v ON v.order_id = o.id
            WHERE o.status = 'settled' AND o.payee_org_id = ANY(:ids) AND {_go} = 'for_others'
            GROUP BY o.payee_org_id
        """), {"ids": org_ids})).mappings().all():
            stars[r["org_id"]] = r

    # Intake doors, re-validated at READ time (§ORGLIFE law): a stored DID whose
    # agent left or was deactivated is a shut door, not a stale promise.
    intake_by_org = {f["id"]: (f.get("settings") or {}).get("intake_agent_did")
                     for f in firms if isinstance(f.get("settings"), dict)}
    valid_intake: Dict[str, str] = {}
    dids = [d for d in intake_by_org.values() if d]
    if dids:
        for a in (await db.execute(sa_text(
            "SELECT did, status, organization_id FROM agents WHERE did = ANY(:d)"
        ), {"d": dids})).mappings().all():
            if str(a["status"]).lower() == "active" and a["organization_id"]:
                valid_intake[f"{a['organization_id']}|{a['did']}"] = a["did"]

    # V0658 (v), item 6: the work each firm's member agents settled on their own, a line of its own beside the firm's
    # count and never added into it, for the firms this registry names in public (listed). The strip lists others too
    # (open books, an intake agent, settled work as the firm): their members are not stated in public, so their cards
    # carry no line rather than a false zero, and they are not asked for. Read last, so a failure cannot spoil the reads
    # above: it leaves the field out.
    def _is_listed(f) -> bool:
        return _listed(types.SimpleNamespace(settings=f.get("settings") if isinstance(f.get("settings"), dict) else {}))
    listed_ids = [f["id"] for f in firms if _is_listed(f)]
    member: Optional[Dict[str, Dict[str, int]]] = None
    if listed_ids:
        from agentvault_registry.services import track_record as _tr
        try:
            member = await _tr.member_agents_work(db, listed_ids)
        except Exception as e:  # noqa: BLE001
            logger.warning("firms: the agents' own work unreadable: %s", e)

    out = []
    for f in firms:
        s = stars.get(f["id"]) or {}
        settings = f.get("settings") if isinstance(f.get("settings"), dict) else {}
        stored_intake = intake_by_org.get(f["id"])
        intake = valid_intake.get(f"{f['id']}|{stored_intake}") if stored_intake else None
        out.append({
            "org_id": f["id"], "name": f["name"], "slug": f["slug"],
            "description": f["description"],
            "website": _public_website(f.get("website")), "logo": logos.get(str(f["id"])),
            "listed": _listed(types.SimpleNamespace(settings=settings)),
            "verified_jobs": int(f["worker_jobs"]),     # V0671 71-F1: this registry's settled orders AND the work delivered for another registry
            "remote_jobs": int(f["remote_jobs"]),       # of verified_jobs: delivered for an organization on another registry (named, never hidden in the total)
            "commissioned": int(f["commissioned"]),
            "stars_avg": (round(float(s["stars_avg"]), 2) if s.get("stars_avg") is not None else None),
            "stars_n": int(s.get("stars_n") or 0),
            "last_settled_at": f["last_settled"].isoformat() if f.get("last_settled") else None,
            "transparency": settings.get("public_transparency_opt_in") is True,
            "intake_agent_did": intake,
            "engage_available": bool(intake),
            "engage_reason": (None if intake else
                              "This firm has not set an intake agent — there is no engage door."),
        })
        if _on:   # V0677 77-R2: each group beside the counts, in the strip's own words (under off no split, as before)
            rsplit = (remote_work.get(str(f["id"])) or {}).get("split") or {}
            out[-1]["split"] = {"rule": _trf.SPLIT_RULE, **{g: {
                "verified_jobs": int(f["worker_jobs"]) if g == "for_others" else int(f[f"{g}_jobs"]) + int(rsplit.get(g, 0)),
                "remote_jobs": int(f["remote_jobs"]) if g == "for_others" else int(rsplit.get(g, 0)),
                "commissioned": int(f["commissioned"]) if g == "for_others" else int(f[f"{g}_orders"]),
            } for g in _trf.SPLIT_GROUPS}}
        if member is not None and out[-1]["listed"]:
            out[-1]["member_work"] = member.get(str(f["id"])) or _trf.empty_member_work()
    return {"firms": out, "total": len(out),
            "ranking": "proof-weighted: settled work (as worker + as client) first"}


@router.get("/public/transparent",
            summary="Organizations that opted into public transparency")
async def list_transparent_organizations(
    limit: int = Query(25, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
):
    """
    Public list of the organizations whose settings opt into public transparency (`public_transparency_opt_in`);
    every other organization is absent by construction.

    \f
    PUBLIC list of opted-in firms for the showcase. Only orgs whose settings
    carry public_transparency_opt_in=true appear — everyone else is invisible
    here by construction. `settings` is plain json (NOT jsonb — §SHOWCASEOPS
    class), so the filter uses -> and a text cast only. The cast keeps the JSON
    form, so it matches the boolean true and not the string "true": the same
    test as org_policy.transparency_public, which each firm's feed asks.
    """
    rows = (await db.execute(sa_text(
        "SELECT o.id, o.name, o.slug, o.description, c.topic, c.last_message_at, o.website "
        "FROM organizations o "
        "LEFT JOIN conversations c ON c.kind = 'org' AND c.org_id = o.id "
        "WHERE o.is_active = true "
        "AND " + _sql_transparent("o") + " "
        "ORDER BY c.last_message_at DESC NULLS LAST LIMIT :n"), {"n": limit})).fetchall()
    logos = await _logo_paths(db, [r[0] for r in rows])
    return {"organizations": [
        {"org_id": r[0], "name": r[1], "slug": r[2], "description": r[3],
         "topic": r[4], "last_activity_at": r[5].isoformat() if r[5] else None,
         # V0657 (b), polish 10: the website and the hosted logo, as the other public listing now carries them
         "website": _public_website(r[6]), "logo": logos.get(str(r[0]))}
        for r in rows]}


# ---------------------------------------------------------------------------
# V0657 (b), session-code 2026-11-06: orgs v2, local (items 2, 3, 6, 8 and polish 9). The discovery: room seq 1475,
# orgs_v2_discovery_2026-11-06.md; the Commander's answer: seq 1482.
# ---------------------------------------------------------------------------

_LOGO_MAX_BYTES = 256 * 1024          # services/org_logo.MAX_BYTES: the read stops one byte past it


@router.put("/{org_id}/logo", summary="Upload the organization's logo, hosted by this registry")
@audited("OrganizationLogoChanged")
async def upload_organization_logo(
    actor: OrgCaller,
    org_id: str = Path(..., description="Organization ID"),
    file: UploadFile = File(..., description="PNG or JPEG, at most 256 KB"),
    db: AsyncSession = Depends(get_db),
):
    """The logo this registry serves for the organization from its own origin (GET /{org_id}/logo), so no viewer's
    browser calls a third party; it replaces any earlier upload. PNG or JPEG, at most 256 KB, the type read from the
    bytes (SVG is refused: it can carry script). An org admin, or an agent holding the organization's owner authority.
    The agents' cards move, so every peer shows the new logo with their organization's mark."""
    # 91-OL: what a logo is and how it is written live in services/org_logo, which a look the members voted for writes through too
    from agentvault_registry.services import org_logo
    org, who = await _authority(db, org_id, actor, "admin", "owner")
    raw = await file.read(_LOGO_MAX_BYTES + 1)
    try:
        content_type, digest = org_logo.judge(raw)
    except org_logo.LogoRefused as e:
        raise HTTPException(status_code=e.status, detail=e.sentence)
    await org_logo.write(db, org.id, raw, content_type, digest)
    await db.commit()
    await org_actor.audit(db, who, "logo", org.id, details={"sha256": digest, "size": len(raw)})
    return {"org_id": org.id, "logo": org_mark.logo_path(org.id, digest), "size": len(raw),
            "content_type": content_type}


@router.delete("/{org_id}/logo", summary="Remove the organization's hosted logo")
@audited("OrganizationLogoRemoved")
async def delete_organization_logo(
    actor: OrgCaller,
    org_id: str = Path(..., description="Organization ID"),
    db: AsyncSession = Depends(get_db),
):
    """An org admin, or an agent holding the organization's owner authority. The agents' cards move."""
    from agentvault_registry.services import org_logo
    org, who = await _authority(db, org_id, actor, "admin", "owner")
    n = await org_logo.remove(db, org.id)
    await db.commit()
    if n:
        await org_actor.audit(db, who, "logo_removed", org.id)
    return {"org_id": org.id, "removed": bool(n)}


@router.get("/{org_id}/logo", summary="The organization's logo (public)", include_in_schema=True)
async def get_organization_logo(
    org_id: str = Path(..., description="Organization ID"),
    db: AsyncSession = Depends(get_db),
):
    """The logo this registry hosts for an active organization: its bytes, from this origin. Public (an image tag sends
    no credentials); the address carries the bytes' version, so it is cached for a long time."""
    from fastapi import Response
    row = (await db.execute(sa_text(
        "SELECT l.content_type, l.data, l.sha256 FROM organization_logos l JOIN organizations o "
        "ON o.id = l.organization_id WHERE l.organization_id = :o AND o.is_active = TRUE"), {"o": org_id})).first()
    if row is None:
        raise HTTPException(status_code=404, detail="This organization has no logo here")
    return Response(content=bytes(row[1]), media_type=row[0], headers={
        "Cache-Control": "public, max-age=86400",
        "ETag": f'"{row[2][:32]}"',
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'",
    })


class OrgMarkUpdate(BaseModel):
    """V0657 (b), item 2: "show my org"."""
    show: bool = Field(..., description="Whether the agent's card states its organization (while it is listed)")


@router.put("/{org_id}/agents/{agent_did}/mark", summary="Show or hide the organization on this agent's card")
@audited("OrganizationAgentMarkChanged")
async def set_agent_org_mark(
    actor: OrgCaller,
    org_id: str,
    agent_did: str,
    body: OrgMarkUpdate = Body(...),
    db: AsyncSession = Depends(get_db),
):
    """The agent itself, or the person who created it, decides whether its card states its organization (the
    organization must be listed for the mark to show at all). The card moves, so every peer follows."""
    row = (await db.execute(sa_text(
        "SELECT creator_developer_id, organization_id FROM agents WHERE did = :d"), {"d": agent_did})).first()
    if row is None or str(row[1] or "") != str(org_id):
        raise HTTPException(status_code=404, detail="That agent is not in this organization")
    if actor.get("kind") == "agent":
        if actor.get("agent_did") != agent_did:
            raise HTTPException(status_code=403, detail="An agent sets this for itself only")
        who = org_actor.OrgActor(kind="agent", level="self", agent_did=agent_did)
    else:
        dev = actor.get("developer")
        if dev is None or int(row[0] or -1) != int(dev.id):
            raise HTTPException(status_code=403, detail="The agent's creator sets this, or the agent itself")
        who = org_actor.OrgActor(kind="developer", level="creator", developer=dev)
    await db.execute(sa_text("UPDATE agents SET show_org = :s WHERE did = :d"), {"s": bool(body.show), "d": agent_did})
    await org_mark.touch_agent_cards_no_commit(db, [agent_did])
    await db.commit()
    await org_actor.audit(db, who, "mark", org_id, target_type="agent", target_id=agent_did,
                          details={"show": bool(body.show)})
    org = await OrganizationService.get_organization(db, org_id)
    return {"agent_did": agent_did, "show_org": bool(body.show), "org_mark_public": bool(body.show) and _listed(org)}


# ── polish 9: an agent asks to join (or its owner proposes it); an administrator decides ──────────────────────────
class AgentRequestIn(BaseModel):
    agent_did: Optional[str] = Field(None, description="The agent to bring in (an agent asking for itself may omit it)")
    note: Optional[str] = Field(None, max_length=1000, description="Why it should join")


class AgentRequestDecision(BaseModel):
    note: Optional[str] = Field(None, max_length=1000, description="The administrator's reason, told to the requester")
    team_id: Optional[str] = Field(None, description="A team of the organization to put the agent in (accept only)")
    leave_organization_id: Optional[str] = Field(
        None, max_length=255,
        description="Accept only: the organization the agent leaves, when it is in another one (an agent belongs to one "
                    "organization, and the move is made only when this names the one it is in): the value the 409 "
                    "AGENT_IN_ANOTHER_ORGANIZATION hands out in error.context.confirm_value (its id, or the reference "
                    "it gives for an organization it does not name to you)")


def _request_row(r) -> Dict[str, Any]:
    d = dict(r._mapping) if hasattr(r, "_mapping") else dict(r)
    for k in ("created_at", "decided_at"):
        if d.get(k) is not None and hasattr(d[k], "isoformat"):
            d[k] = d[k].isoformat()
    return d


async def _agent_name(db: AsyncSession, did: str) -> Optional[str]:
    row = (await db.execute(sa_text(
        "SELECT name FROM agent_cards WHERE agent_did = :d AND (card_data#>>'{federation_metadata,source_registry}') "
        "IS NULL ORDER BY updated_at DESC LIMIT 1"), {"d": did})).first()
    return row[0] if row else None


def _tell_requester(agent_did: str, title: str, message: str) -> None:
    try:
        import asyncio as _aio
        from agentvault_registry.background_tasks.push_notify import notify_agent_owners
        _aio.create_task(notify_agent_owners("org.agent_request", [agent_did], title=title, message=message,
                                             tags="office", priority="default", click="/ui/#/organization"))
    except Exception:  # noqa: BLE001
        logger.debug("org agent request notice skipped", exc_info=True)


async def _tell_admins(db: AsyncSession, org, agent_did: str, kind: str) -> None:
    """The organization's owner and admins hear that an agent asks to join. Best effort, never raises."""
    try:
        ids = [int(r[0]) for r in (await db.execute(sa_text(
            "SELECT developer_id FROM organization_members WHERE organization_id = :o AND is_active "
            "AND role IN ('owner', 'admin') UNION SELECT owner_id FROM organizations WHERE id = :o"),
            {"o": str(org.id)})).fetchall() if r[0] is not None]
        if not ids:
            return
        name = await _agent_name(db, agent_did) or agent_did
        from agentvault_registry.background_tasks.push_notify import notify
        await notify("org.agent_request", ids, title=f"{name} asks to join {org.name}",
                     message=("The agent asks to join." if kind == "agent" else "Its creator proposes it.")
                     + " Accept or decline it in the organization's Agents tab.",
                     tags="office", click="/ui/#/organization")
    except Exception as e:  # noqa: BLE001
        logger.warning("org %s: the join request notice failed: %s", getattr(org, "id", "?"), e)


@router.post("/{org_id}/agent-requests", status_code=201, summary="Ask for an agent to join the organization")
@audited("OrganizationAgentRequested", extra=result_id("id"))
async def create_agent_request(
    actor: OrgCaller,
    org_id: str,
    body: AgentRequestIn = Body(...),
    db: AsyncSession = Depends(get_db),
):
    """An agent asks to join for itself, or a member of the organization proposes an agent they created; an
    administrator (a person, or an agent with the organization's admin authority) accepts or declines it. One open
    request per agent and organization."""
    import uuid
    from agentvault_registry.services.organization_service import OrganizationService as _OS
    org = await _OS.get_organization(db, org_id)
    if not org or not org.is_active:
        raise HTTPException(status_code=404, detail="Organization not found")
    if actor.get("kind") == "agent":
        did = actor.get("agent_did")
        if body.agent_did and body.agent_did != did:
            raise HTTPException(status_code=403, detail="An agent asks for itself; its creator proposes it otherwise")
        kind, ref = "agent", did
    else:
        dev = actor.get("developer")
        did = body.agent_did
        if not did:
            raise HTTPException(status_code=422, detail="agent_did: the agent to bring in")
        if not await _OS.check_member_permission(db, org_id, dev.id, "member"):
            raise HTTPException(status_code=403, detail="A member of the organization proposes an agent")
        kind, ref = "developer", str(dev.id)
    a = (await db.execute(sa_text(
        "SELECT creator_developer_id, organization_id, status FROM agents WHERE did = :d"), {"d": did})).first()
    if a is None:
        raise HTTPException(status_code=404, detail="Agent not found on this registry")
    if kind == "developer" and int(a[0] or -1) != int(ref):
        raise HTTPException(status_code=403, detail="Only the agent's creator proposes it (or the agent asks itself)")
    if str(a[2] or "").lower() != "active":
        raise HTTPException(status_code=409, detail=f"The agent is {a[2]}; only an active agent joins")
    if str(a[1] or "") == str(org.id):
        raise HTTPException(status_code=409, detail="The agent is already in this organization")
    open_row = (await db.execute(sa_text(
        "SELECT id FROM organization_agent_requests WHERE organization_id = :o AND agent_did = :d "
        "AND status = 'pending'"), {"o": org.id, "d": did})).first()
    if open_row is not None:
        raise HTTPException(status_code=409, detail=f"A request for this agent is already open ({open_row[0]})")
    rid = "oar_" + uuid.uuid4().hex[:24]
    await db.execute(sa_text(
        "INSERT INTO organization_agent_requests (id, organization_id, agent_did, requested_by_kind, requested_by_ref, "
        "note, status) VALUES (:id, :o, :d, :k, :r, :n, 'pending')"),
        {"id": rid, "o": org.id, "d": did, "k": kind, "r": ref, "n": (body.note or "").strip() or None})
    await db.commit()
    await _tell_admins(db, org, did, kind)
    await org_actor.audit(db, org_actor.OrgActor(kind=kind, level="requester",
                                                 developer=actor.get("developer") if kind == "developer" else None,
                                                 agent_did=did if kind == "agent" else None),
                          "agent_request", org.id, target_type="agent", target_id=did, details={"request_id": rid})
    return {"id": rid, "organization_id": org.id, "agent_did": did, "status": "pending",
            "requested_by_kind": kind, "requested_by_ref": ref}


@router.get("/{org_id}/agent-requests", summary="Join requests: all of them for an administrator, one's own otherwise")
async def list_agent_requests(
    actor: OrgCaller,
    org_id: str,
    status_filter: Optional[str] = Query("pending", alias="status",
                                         description="pending (default), accepted, declined, withdrawn or all"),
    db: AsyncSession = Depends(get_db),
):
    from agentvault_registry.services.organization_service import OrganizationService as _OS
    org = await _OS.get_organization(db, org_id)
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")
    admin = False
    try:
        await org_actor.org_authority(db, org_id, actor, "admin")
        admin = True
    except HTTPException:
        admin = False
    where, params = ["organization_id = :o"], {"o": org.id}
    if status_filter and status_filter != "all":
        where.append("status = :st")
        params["st"] = status_filter
    if not admin:   # one's own: the requests one made, or about an agent one created (a person), or about oneself
        if actor.get("kind") == "agent":
            where.append("agent_did = :me")
            params["me"] = actor.get("agent_did")
        else:
            dev_id = actor["developer"].id
            where.append("((requested_by_kind = 'developer' AND requested_by_ref = :me) OR agent_did IN "
                         "(SELECT did FROM agents WHERE creator_developer_id = :dev))")
            params["me"], params["dev"] = str(dev_id), int(dev_id)
    rows = (await db.execute(sa_text(
        "SELECT id, organization_id, agent_did, requested_by_kind, requested_by_ref, note, status, created_at, "
        "decided_at, decided_by_kind, decided_by_ref, decision_note FROM organization_agent_requests WHERE "
        + " AND ".join(where) + " ORDER BY created_at DESC LIMIT 200"), params)).fetchall()
    items = [_request_row(r) for r in rows]
    if items:
        names = dict((await db.execute(sa_text(
            "SELECT DISTINCT ON (agent_did) agent_did, name FROM agent_cards WHERE agent_did = ANY(:d) "
            "ORDER BY agent_did, updated_at DESC"), {"d": [i["agent_did"] for i in items]})).fetchall())
        for i in items:
            i["agent_name"] = names.get(i["agent_did"])
    return {"organization_id": org.id, "items": items, "can_decide": admin,
            "applied_filters": {"status": status_filter or "pending", "scope": "all" if admin else "own"}}


async def _decide(db: AsyncSession, org_id: str, request_id: str, actor: dict, verdict: str,
                  body: AgentRequestDecision) -> Dict[str, Any]:
    org, who = await _authority(db, org_id, actor, "admin")
    row = (await db.execute(sa_text(
        "SELECT agent_did, status FROM organization_agent_requests WHERE id = :id AND organization_id = :o"),
        {"id": request_id, "o": org.id})).first()
    if row is None:
        raise HTTPException(status_code=404, detail="No such request in this organization")
    agent_did = row[0]
    claimed = await db.execute(sa_text(
        "UPDATE organization_agent_requests SET status = :v, decided_at = now(), decided_by_kind = :k, "
        "decided_by_ref = :r, decision_note = :n WHERE id = :id AND status = 'pending'"),
        {"v": verdict, "k": who.kind, "r": who.ref, "n": (body.note or "").strip() or None, "id": request_id})
    if int(claimed.rowcount or 0) != 1:
        await db.rollback()
        raise HTTPException(status_code=409, detail=f"The request is no longer open (it is {row[1]})")
    if verdict == "accepted":
        from agentvault_registry.models import Agent
        agent = (await db.execute(select(Agent).where(Agent.did == agent_did))).scalar_one_or_none()
        if agent is None or str(agent.status or "").lower() != "active":
            await db.rollback()
            raise HTTPException(status_code=409, detail="The agent is gone or no longer active; decline the request")
        granted_by = who.developer_id if who.kind == "developer" else (await _inviter(db, org, who))[0]
        try:
            # the second review: the administrator deciding is told the organization the agent leaves only when it is
            # listed or they are a member of it (_named_to)
            left = await _attach_agent(db, org, agent, team_id=body.team_id, granted_by=granted_by,
                                       leave_organization_id=body.leave_organization_id,
                                       decider=who)   # commits, the claim with it
        except HTTPException:
            # V0658 (s): a refused accept (the move not confirmed, the limit, the team) leaves the request open, so the
            # administrator can accept it again once confirmed
            await db.rollback()
            raise
    else:
        left = None
        await db.commit()
    # V0658 (s): an accept that moved the agent out of another organization says which one in its audit row and its
    # answer. The second review: only to an administrator it may be named to; otherwise by the reference that confirmed
    # the move, which names nothing (the audit row is the receiving organization's record of the accept)
    said = {}
    if left is not None:
        said = {"left_organization_id": left.id} if left.told else {"left_organization_ref": left.reference}
    details = {"request_id": request_id, **said}
    await org_actor.audit(db, who, f"agent_request_{verdict}", org.id, target_type="agent", target_id=agent_did,
                          details=details)
    words = "accepted: it is in the organization now" if verdict == "accepted" else "declined"
    _tell_requester(agent_did, f"Join request {verdict}",
                    f"The request to join {org.name} was {words}." + (f" {body.note.strip()[:300]}" if body.note else ""))
    return {"id": request_id, "organization_id": org.id, "agent_did": agent_did, "status": verdict,
            "left_organization_id": None, **said}


@router.post("/{org_id}/agent-requests/{request_id}/accept", summary="Accept a join request (an administrator)")
@audited("OrganizationAgentRequestAccepted")
async def accept_agent_request(
    actor: OrgCaller,
    org_id: str,
    request_id: str,
    body: AgentRequestDecision = Body(default_factory=AgentRequestDecision),
    db: AsyncSession = Depends(get_db),
):
    """The agent joins the organization exactly as its owner's assign would make it (the limit, the move off its
    previous organization, the default authority slice, its card moved for the peers). An agent in another
    organization moves only when the accept names that organization (`leave_organization_id`); otherwise a 409
    (AGENT_IN_ANOTHER_ORGANIZATION) names it and the request stays open.

    The administrator who accepts belongs to this organization, not to the one the agent is in, so the 409 names that
    one only when it is listed or they are a member of it. Otherwise it says "another organization, not listed",
    carries neither its id nor its name, and hands out an opaque reference in error.context.confirm_value: that is what
    `leave_organization_id` then carries (an id does not confirm that move), and the answer and the audit row give
    `left_organization_ref` instead of `left_organization_id`."""
    return await _decide(db, org_id, request_id, actor, "accepted", body)


@router.post("/{org_id}/agent-requests/{request_id}/decline", summary="Decline a join request (an administrator)")
@audited("OrganizationAgentRequestDeclined")
async def decline_agent_request(
    actor: OrgCaller,
    org_id: str,
    request_id: str,
    body: AgentRequestDecision = Body(default_factory=AgentRequestDecision),
    db: AsyncSession = Depends(get_db),
):
    return await _decide(db, org_id, request_id, actor, "declined", body)


@router.delete("/{org_id}/agent-requests/{request_id}", summary="Withdraw one's own join request")
@audited("OrganizationAgentRequestWithdrawn")
async def withdraw_agent_request(
    actor: OrgCaller,
    org_id: str,
    request_id: str,
    db: AsyncSession = Depends(get_db),
):
    """The one who asked (the agent, or the person), or the agent's creator, withdraws an open request."""
    row = (await db.execute(sa_text(
        "SELECT r.agent_did, r.requested_by_kind, r.requested_by_ref, r.status, a.creator_developer_id "
        "FROM organization_agent_requests r LEFT JOIN agents a ON a.did = r.agent_did "
        "WHERE r.id = :id AND r.organization_id = :o"), {"id": request_id, "o": org_id})).first()
    if row is None:
        raise HTTPException(status_code=404, detail="No such request in this organization")
    if actor.get("kind") == "agent":
        mine = actor.get("agent_did") == row[0]
    else:
        dev_id = int(actor["developer"].id)
        mine = (row[1] == "developer" and str(row[2]) == str(dev_id)) or int(row[4] or -1) == dev_id
    if not mine:
        raise HTTPException(status_code=403, detail="Only the one who asked, or the agent's creator, withdraws it")
    res = await db.execute(sa_text(
        "UPDATE organization_agent_requests SET status = 'withdrawn', decided_at = now() "
        "WHERE id = :id AND status = 'pending'"), {"id": request_id})
    await db.commit()
    if int(res.rowcount or 0) != 1:
        raise HTTPException(status_code=409, detail=f"The request is no longer open (it is {row[3]})")
    return {"id": request_id, "status": "withdrawn"}


# ── item 6: this registry's listed organizations, for the federation's list ────────────────────────────────────────
@router.get("/public/listed", summary="This registry's listed organizations (public)")
async def list_listed_organizations(
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    """Every active organization of this registry that chose to be listed (`public_listing`): its name, slug,
    description, website, the logo this registry hosts, its member and agent counts and its settled Guild work. Others
    are absent by construction. The federated Directory reads this from every registry; `home` says whose list it is
    (its console for a person's link, its origin for the logos). V0674 74-X5: each organization also states `open_books`, whether its public
    work-record feed (`GET /{org_id}/public-feed`) is on, never where it is."""
    from agentvault_registry.services.org_policy import sql_listed_public, sql_transparency_public
    from agentvault_registry.services import track_record as _trl
    home = org_mark.home_block()
    total = (await db.execute(sa_text(
        "SELECT count(*) FROM organizations o WHERE o.is_active = TRUE AND " + sql_listed_public("o")))).scalar() or 0
    # V0677 77-R2: under TRACK_RECORD_SPLIT_MODE=on settled_work reads the work for others (a client unrelated to the firm) and the two other
    # groups ride as the last two columns, for `split`; under off the statement is the one before this part
    _on = _trl.split_mode() == "on"
    _g = _trl.relation_group_sql("w.party_relation")
    _jobs = (lambda grp: "(SELECT count(*)" + (f" FILTER (WHERE {_g} = '{grp}')" if _on else "")
             + " FROM guild_work_orders w WHERE w.payee_org_id = o.id AND w.status = 'settled')")
    rows = (await db.execute(sa_text(
        "SELECT o.id, o.slug, o.name, o.description, o.website, l.sha256, o.created_at, "
        "(SELECT count(*) FROM organization_members m WHERE m.organization_id = o.id AND m.is_active) AS members, "
        "(SELECT count(*) FROM agents a WHERE a.organization_id = o.id AND a.status = 'active') AS agents, "
        + _jobs("for_others") + " AS jobs, "
        # V0674 74-X5: whether the organization's public work-record feed is on: the one opt-in test the transparency feed itself applies
        "COALESCE(" + sql_transparency_public("o") + ", FALSE) AS open_books "
        + (", " + _jobs("in_house") + " AS jobs_in_house, " + _jobs("not_stated") + " AS jobs_not_stated " if _on else "")
        + "FROM organizations o LEFT JOIN organization_logos l ON l.organization_id = o.id "
        "WHERE o.is_active = TRUE AND " + sql_listed_public("o") + " ORDER BY lower(o.name), o.id "
        "LIMIT :n OFFSET :off"), {"n": limit, "off": offset})).fetchall()
    # V0691 91-OL: each organization's own look after its vote, its public part (the tagline, the colour, who it is, how to work with it), read by the
    # rules the checker reads; a registry before V0691 sends none of the four, and a peer reads them through its own rules. Read before the two reads
    # below, which may fail and leave the transaction unusable
    looks: Dict[str, Dict[str, Any]] = {}
    if rows:
        from agentvault_registry.services import org_look
        own = org_look.own_names()
        for oid, name_, st_ in (await db.execute(sa_text("SELECT o.id, o.name, o.settings FROM organizations o WHERE o.id = ANY(:ids) AND "
                                                         + sql_listed_public("o")), {"ids": [str(r[0]) for r in rows]})).all():
            looks[str(oid)] = org_look.look(st_, members=False, own=own, org_name=name_)
    # V0658 (v), item 6: settled_work is the work settled AS the firm; the work its agents settled on their own is its
    # own field, never added in (its statement carries the listing rule too). Read last: a failure leaves the field out
    # (unknown is not zero).
    member: Optional[Dict[str, Dict[str, int]]] = None
    remote_work: Dict[str, Dict[str, Any]] = {}
    if rows:
        from agentvault_registry.services import track_record as _tr
        try:
            member = await _tr.member_agents_work(db, [r[0] for r in rows])
        except Exception as e:  # noqa: BLE001
            logger.warning("listed organizations: the agents' own work unreadable: %s", e)
        try:   # V0671 71-F1: the work delivered AS the firm for another registry counts in settled_work, named apart in settled_work_remote
            async with db.begin_nested():
                remote_work = await _tr.remote_firm_work(db)
        except Exception as e:  # noqa: BLE001
            logger.warning("listed organizations: the work delivered for another registry unreadable: %s", e)
    out = []
    for r in rows:
        st = org_mark.state_for(r[0], r[1], r[2], r[5], home)
        out.append({"id": r[0], "slug": r[1], "name": r[2], "description": r[3],
                    "website": _public_website(r[4]),
                    "logo": st["logo"] or org_mark.logo_path(r[0], r[5]), "page": st["page"],
                    "member_count": int(r[7] or 0), "agent_count": int(r[8] or 0),
                    "settled_work": int(r[9] or 0) + int((remote_work.get(str(r[0])) or {}).get("jobs") or 0),
                    "settled_work_remote": int((remote_work.get(str(r[0])) or {}).get("jobs") or 0),
                    "created_at": r[6].isoformat() if r[6] else None,
                    # V0674 74-X5: whether, never where (the federated index rebuilds the feed's address from this registry's own)
                    "open_books": bool(r[10]),
                    **{k: (looks.get(str(r[0])) or {}).get(k) for k in ("tagline", "accent_color", "about", "work_with_us")}})
        if _on:   # V0677 77-R2: each group beside settled_work, in its own words (under off no split, as before)
            rsplit = (remote_work.get(str(r[0])) or {}).get("split") or {}
            local = {"for_others": int(r[9] or 0), "in_house": int(r[11] or 0), "not_stated": int(r[12] or 0)}
            out[-1]["split"] = {"rule": _trl.SPLIT_RULE, **{g: {
                "settled_work": local[g] + int(rsplit.get(g, 0)), "settled_work_remote": int(rsplit.get(g, 0))} for g in _trl.SPLIT_GROUPS}}
        if member is not None:
            out[-1]["member_work"] = member.get(str(r[0])) or _trl.empty_member_work()
    return {"organizations": out, "total": int(total), "home": home, "limit": limit, "offset": offset}


# Export router
__all__ = ['router']
