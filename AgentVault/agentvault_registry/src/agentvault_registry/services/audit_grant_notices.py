"""V0674 74-GN: an organization's members are told when an audit grant over the organization opens, closes early or is withdrawn.

Until now an organization grant (Settings, Audit access) was announced to the organization's owners and admins only. Its members' names and
roles are among what the auditor reads, and the privacy policy names the legal basis (73-D2B), but the members were not told. This module
composes the notice and finds the people to tell; services/audit_grants sends it through the existing notification rail (the catalog types
`audit.org_grant_opened` and `audit.org_grant_ended`, in-app by default, the member's own preferences respected).

  * who is told: every ACTIVE member of the organization, whatever the role, except the person who acted (they know) and the grantee (who
    holds its own `audit.grant_received` notice). A member who left is not told, at the opening or at the end.
  * what it says: who may read, what, for which purpose, until when, and where to see it (Settings, Audit access).
  * no member can veto: the notice informs, as the policy says.
  * language: the server knows no developer's language, so the notice carries English and German, English first.

Pure where it can be: the text is built by plain functions the tests read; the one database read is `members_to_tell`.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Optional, Tuple

OPENED = "audit.org_grant_opened"
ENDED = "audit.org_grant_ended"

BODY_LIMIT = 1900          # the feed keeps 2000 characters of a body
PURPOSE_SHOWN = 300

# What an organization grant reads, as a noun for each read name of services/audit_grants.READS["organization"] (English, German).
# `openings` is not a read of the organization's own records (it is the sealed attestation channel) and is left out of the sentence.
# A test fails when a read is added without its noun, so the notice cannot quietly say less than the grant allows.
ORG_READ_NOUNS: Dict[str, Tuple[str, str]] = {
    "members": ("the members' names and roles", "die Namen und Rollen der Mitglieder"),
    "agents": ("its agents", "ihre Agenten"),
    "teams": ("its teams", "ihre Teams"),
    "trail": ("its audit trail", "ihr Prüfprotokoll"),
    "treasury": ("its treasury account and balance", "ihr Treasury-Konto und dessen Stand"),
    "work_orders": ("its Guild work orders", "ihre Gildenaufträge"),
    "release_lines": ("its release lines", "ihre Release-Linien"),
    "content_changes": ("its content changes, its compliance packs among them", "ihre Inhaltsänderungen, darunter ihre Compliance-Pakete"),
    # V0683 83-GR: the ledger reads (a grant opened from V0683 on), parties outside the organization unnamed
    "ledger_search": ("a search of its accounts' ledger events, other parties unnamed",
                      "eine Suche in den Buchungen ihrer Konten, andere Beteiligte ohne Namen"),
    "ledger_trace": ("the legs of a transaction of its accounts", "die Teile einer Transaktion ihrer Konten"),
    "ledger_findings": ("the ledger checks over its accounts", "die Prüfungen der Buchungen ihrer Konten"),
}
NOT_A_NOUN = frozenset({"openings"})


def what_may_be_read(version: Any = None) -> Tuple[str, str]:
    """The organization's reads as one English and one German phrase, in the order the grant lists them: the reads of the grant's own list
    (its reads_version; none named: the list a grant opened now covers)."""
    from agentvault_registry.services import audit_grants as ag
    names = [r["name"] for r in ag.read_list("organization", version or ag.READS_VERSION) if r["name"] not in NOT_A_NOUN]
    return "; ".join(ORG_READ_NOUNS[n][0] for n in names), "; ".join(ORG_READ_NOUNS[n][1] for n in names)


def until_text(expires_at: Any) -> str:
    if isinstance(expires_at, dt.datetime):
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=dt.timezone.utc)
        return expires_at.astimezone(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return str(expires_at or "")


def _purpose(grant: Any) -> str:
    return " ".join(str(getattr(grant, "purpose", "") or "").split())[:PURPOSE_SHOWN]


def grantee_label(grant: Any, developer: Any = None) -> str:
    """Who may read: a person's name and handle (never an e-mail address), or a remote auditor's identity and registry."""
    if getattr(grant, "grantee_developer_id", None) is not None and developer is not None:
        name = str(getattr(developer, "name", "") or "").strip()
        handle = str(getattr(developer, "handle", "") or "").strip().lstrip("@")
        if name and handle:
            return f"{name} (@{handle})"
        return name or (f"@{handle}" if handle else f"developer {grant.grantee_developer_id}")
    ident = str(getattr(grant, "grantee_remote_identity", "") or "").strip()
    reg = str(getattr(grant, "grantee_remote_registry", "") or "").strip()
    if ident and reg:
        return f"{ident} ({reg})"
    return ident or reg or "an auditor"


def _two(en: str, de: str) -> str:
    return f"{en}\n\n{de}"[:BODY_LIMIT]


def opened_notice(grant: Any, org_name: str, who: str) -> Tuple[str, str]:
    """(title, body) of the opening notice."""
    what_en, what_de = what_may_be_read(getattr(grant, "reads_version", None))
    until = until_text(getattr(grant, "expires_at", None))
    purpose = _purpose(grant)
    title = "An audit grant was opened over your organization / Ein Prüfzugriff wurde für Ihre Organisation eröffnet"
    en = (f"{who} may read the records of your organization {org_name}: {what_en}. Purpose: {purpose}. The grant runs until {until}. "
          f"You can see it under Settings, Audit access. This notice is for your information; the grant does not ask for your approval.")
    de = (f"{who} darf die Daten Ihrer Organisation {org_name} lesen: {what_de}. Zweck: {purpose}. Der Zugriff gilt bis {until}. "
          f"Sie sehen ihn unter Einstellungen, Prüfzugriff. Diese Mitteilung dient Ihrer Information; Ihre Zustimmung wird nicht verlangt.")
    return title, _two(en, de)


def ended_notice(grant: Any, org_name: str, who: str, *, withdrawn: bool) -> Tuple[str, str]:
    """(title, body) of the closing notice: `withdrawn` is an owner or admin ending it, otherwise the grantee closed it early."""
    purpose = _purpose(grant)
    if withdrawn:
        title = "An audit grant over your organization was withdrawn / Ein Prüfzugriff auf Ihre Organisation wurde widerrufen"
        by_en, by_de = "withdrawn by an owner or admin of the organization", "von der Inhaberschaft oder Administration der Organisation widerrufen"
    else:
        title = "An audit grant over your organization was closed early / Ein Prüfzugriff auf Ihre Organisation wurde vorzeitig beendet"
        by_en, by_de = "closed early by the grantee", "vom Zugriffsberechtigten vorzeitig beendet"
    en = (f"The audit grant over your organization {org_name} was {by_en}: {who} can no longer read its records. Purpose it had: {purpose}. "
          f"You can see it under Settings, Audit access.")
    de = (f"Der Prüfzugriff auf Ihre Organisation {org_name} wurde {by_de}: {who} kann ihre Daten nicht mehr lesen. Sein Zweck war: {purpose}. "
          f"Sie sehen ihn unter Einstellungen, Prüfzugriff.")
    return title, _two(en, de)


async def members_to_tell(db: Any, org_id: str, *, exclude: Optional[List[Optional[int]]] = None) -> List[int]:
    """The organization's ACTIVE members (any role), without the people in `exclude`; sorted, each once."""
    from sqlalchemy import select
    from agentvault_registry import models
    rows = (await db.execute(select(models.OrganizationMember.developer_id).where(
        models.OrganizationMember.organization_id == org_id,
        models.OrganizationMember.is_active.is_(True)))).all()
    skip = {int(x) for x in (exclude or []) if x is not None}
    return sorted({int(r[0]) for r in rows if r[0] is not None} - skip)


async def org_name(db: Any, org_id: str) -> str:
    from sqlalchemy import select
    from agentvault_registry import models
    row = (await db.execute(select(models.Organization.name).where(models.Organization.id == org_id))).first()
    return str(row[0]) if row and row[0] else "your organization"
