"""V0692 92-M2: who may do what in a memory lane (design 3.2). Pure: the callers read the rows and decide nothing themselves.

A memory belongs to an account. The account's owner, signed in, may everything in its lanes. An agent of the account may read,
add and change its own lane, and in any other lane what a right gives it. "add" never touches what somebody else wrote. A yes is
said by the owner or by the one agent the owner named for it, never by an agent about its own lanes. Rights and erasing are the
owner's. Everybody else may nothing (an administrator of the network reads through a route of its own, recorded).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional

KINDS = ("rule", "decision", "state", "lesson")
BINDING = ("rule", "decision")                       # an agent's writing of these waits for a yes
CONFIRMABLE = ("rule", "decision", "version")        # what an owner may name an agent for
NAMED_LONGEST = timedelta(days=90)


@dataclass(frozen=True)
class Who:
    """A signed-in owner (`agent` None) or an agent, with the account it belongs to today."""
    account: int
    agent: Optional[str] = None

    @property
    def is_owner(self) -> bool:
        return self.agent is None


def own_lane(who: Who, lane: Mapping[str, Any]) -> bool:
    return who.agent is not None and lane["agent_did"] == who.agent and lane["account_id"] == who.account


def holds(grant: Optional[Mapping[str, Any]], now: Optional[datetime] = None) -> bool:
    """Whether a right still stands."""
    if not grant or grant.get("revoked_at") is not None:
        return False
    until = grant.get("until")
    return until is None or until > (now or datetime.now(timezone.utc))


def yes_holds(grant: Optional[Mapping[str, Any]], now: Optional[datetime] = None) -> bool:
    """Whether a naming for the yes still stands. It has its own end, beside the right to read, add and change."""
    if not grant or grant.get("revoked_at") is not None or not grant.get("confirms"):
        return False
    until = grant.get("yes_until")
    return until is not None and until > (now or datetime.now(timezone.utc))


def reads_by_right(grant: Optional[Mapping[str, Any]], now: Optional[datetime] = None) -> bool:
    """A read right of its own, not only the reading that comes with the yes: only such a lane's rules bind its reader."""
    return holds(grant, now) and bool(grant.get("can_read"))


def may(who: Who, lane: Mapping[str, Any], grant: Optional[Mapping[str, Any]], what: str, now: Optional[datetime] = None) -> bool:
    """`what`: "read", "add" or "change". `grant` is the agent's right in this lane, if it has one."""
    if what not in ("read", "add", "change"):
        raise ValueError(what)
    if lane["account_id"] != who.account:
        return False
    if who.is_owner or own_lane(who, lane):
        return True
    if what == "read" and yes_holds(grant, now):          # a yes without reading is no yes
        return True
    return holds(grant, now) and bool(grant.get(f"can_{what}"))


def may_confirm(who: Who, lane: Mapping[str, Any], grant: Optional[Mapping[str, Any]], kind: str, now: Optional[datetime] = None) -> bool:
    """Whether `who` may say yes or no to a proposal of this kind in this lane."""
    if lane["account_id"] != who.account:
        return False
    if who.is_owner:
        return True
    if own_lane(who, lane):                          # the named agent's own roles stay the owner's
        return False
    return yes_holds(grant, now) and kind in grant["confirms"]


def stays_the_owners(who: Who, *, author: str, marked: bool, target: Optional[Mapping[str, Any]],
                     copied: bool = False) -> Optional[str]:
    """Why the named agent may not decide this proposal (design 3.2), or None. `target`: the entry it would replace."""
    if who.is_owner:
        return None
    if author == who.agent:
        return "you wrote it yourself"
    if marked:
        return "it quotes a stranger"
    if copied:
        return "it holds the owner's own words"
    if target is not None and (target.get("author") == "owner" or target.get("confirmed_by") == "owner"):
        return "the owner wrote or confirmed what it would replace"
    return None
