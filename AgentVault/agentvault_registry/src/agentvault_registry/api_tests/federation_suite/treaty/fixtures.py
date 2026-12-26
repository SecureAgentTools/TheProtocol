"""The run's own account, organization and agents on each side (87-TS, what of ours stays).

session-lead, 2026-12-20: the stays check says WHERE something stays; the Commander was promised WHAT of ours stays. So the run gives its account, its
organization and its agents on each side values nothing else carries (a name, an e-mail, a display name, one free text each), and after the run the
host searches the OTHER network's three databases for them whole (scripts/distribution/treaty_stays.py `values`). What may be found there: the agent's
DID, the registry's name, amounts, times, the references of a payment. What may not: a person's name or e-mail, an organization's name, a free text
nobody sent across on purpose.

Each side gets its own developer account (own_developer.register: a stated sandbox only, no Terms accepted for an account no person agreed for, retired
at the end by its own deletion request), a profile, an organization, and every agent the rows make is created under that account and put in that
organization. A value that could not be made is named in `side.not_made`, never left out silently. The integer account id is not a value: every
registry numbers its own accounts from 1, so a text search cannot tell ours from theirs; the DID and the organization's id (a UUID) are what carries.
"""
from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional, Tuple

from agentvault_registry.api_tests.federation_suite import own_developer
from agentvault_registry.api_tests.federation_suite.rig import PreconditionUnmet

from .sides import Side


def values_for(key: str, marker: str) -> Dict[str, str]:
    """The values of one side's run: account name, e-mail, display name, free text; organization name, free text; the agent's free text. The agent
    names are made by `Side.new_agent` (they carry their own letters). No value holds another: one hit must read as one kind."""
    k, K = key.lower(), key.upper()
    return {
        "account_name": f"treatysuite-{k}-person-{marker}",
        "account_email": f"ts-mail-{k}-{marker}@fedsuite-probe.dev",
        "account_display": f"Treaty Suite Person {K} {marker}",
        "account_text": f"Free text of the account on side {K}, written for its own registry only: treaty suite bio {marker}",
        "org_name": f"Treaty Suite Organization {K} {marker}",
        "org_text": f"Free text of the organization on side {K}, written for its own registry only: treaty suite description {marker}",
        "agent_text": f"Free text of the agent on side {K}, written for its own registry only: treaty suite agent {marker}",
    }


async def open_fixtures(rig: Any, side: Side, owners: List[Tuple[str, str]]) -> None:
    """Make the account, the profile and the organization of this run on `side`; whatever fails is named in side.not_made."""
    marker = uuid.uuid4().hex[:10]
    v = values_for(side.key, marker)
    try:
        own = await own_developer.register(rig, side.agent_label, side.admin, f"treatysuite-{side.key.lower()}", owners,
                                           name=v["account_name"], email=v["account_email"])
    except PreconditionUnmet as e:
        for kind in ("account_name", "account_email", "account_display", "account_text", "org_name", "org_text", "org_id"):
            side.not_made[kind] = f"the run's account could not be made on {side.key}: {str(e)[:200]}"
        side.marks["agent_text"] = side.agent_text = v["agent_text"]
        return
    side.owner = own
    side.marks.update(account_name=v["account_name"], account_email=v["account_email"])
    _, refused = await side.tool("updateMyDeveloperProfile", {"profile_updates": {"display_name": v["account_display"], "bio": v["account_text"]}},
                                 label=own)
    if refused:
        side.not_made["account_display"] = side.not_made["account_text"] = f"the profile could not be written: {refused[:160]}"
    else:
        side.marks.update(account_display=v["account_display"], account_text=v["account_text"])
    r, refused = await side.tool("createOrganization", {"name": v["org_name"], "description": v["org_text"]}, label=own)
    org = r.get("organization") if isinstance(r, dict) and isinstance(r.get("organization"), dict) else r
    org_id = org.get("id") if isinstance(org, dict) else None
    if refused or not org_id:
        side.not_made["org_name"] = side.not_made["org_text"] = side.not_made["org_id"] = f"the organization could not be made: {(refused or str(r))[:160]}"
    else:
        side.org_id = str(org_id)
        side.marks.update(org_name=v["org_name"], org_text=v["org_text"], org_id=side.org_id)
    side.agent_text = v["agent_text"]
    side.marks["agent_text"] = side.agent_text


async def close_fixtures(rig: Any, side: Side) -> List[str]:
    """After the agents are retired: the organization deleted, then the account by its own deletion request (own_developer.retire, from the runner).
    What could not be undone is named."""
    left: List[str] = []
    if side.owner and side.org_id:
        _, refused = await side.tool("deleteOrganization", {"org_id": side.org_id}, label=side.owner)
        if refused:
            left.append(f"organization {side.org_id} on {side.key}: {refused[:120]}")
    return left


def report(a: Side, b: Side) -> Dict[str, Any]:
    """What the host needs: the values of each side's run, and why a value is missing."""
    return {s.key: {"values": dict(s.marks), "not_made": dict(s.not_made)} for s in (a, b)}
