"""V0692 92-M5: several roles for one agent, kept in its versions (design 3.5). Pure: no database.

`artifacts.roles` of a version names at most eight roles, each by the rule for a room's roles. A role says what the agent is at
work: what it is for, its text, the size of its model and its effort, how long its brief is, and the tool sets, lanes and status
boards it opens. A role gives no right: a lane it names loads only where the agent may read it. Which program stands behind a
model's size is the owner's own list; nothing here starts anything.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, Mapping, Optional

from . import memory_text as mt

ROLES_MOST = 8                                          # the roles of one agent, each with a lane of its own
ROLE_RE = re.compile(r"^[a-z](?:[a-z0-9-]{0,30}[a-z0-9])?$")           # the rule for a room's roles
LANE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _./:-]{0,119}$")
TOOL_RE = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")
MODELS = ("small", "medium", "large")                   # smallest first
EFFORTS = ("low", "medium", "high", "xhigh", "max")
# a brief's size in characters: (role and rules at most, own state at most); the rest has at least what is left (design 3.3)
SIZES = {3000: (1800, 600), 8000: (4800, 1600), 20000: (12000, 4000)}
FIELDS = ("for", "text", "model", "effort", "brief", "tools", "lanes", "boards")
FOR_MOST = 200
NAME_MOST = 160
_LISTS = {"tools": (30, TOOL_RE, "a tool set's name"), "lanes": (20, LANE_RE, "a lane's name"), "boards": (5, None, "a room's name")}
# an id is never a name: an export carries the names of lanes and boards
_ID = re.compile(r"^(lane_[0-9a-f]{24}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$", re.I)


class RoleError(ValueError):
    """A role that cannot be saved, in words for the writer."""


def brief_of(definition: Mapping[str, Any]) -> int:
    value = definition.get("brief")
    return value if value in SIZES else max(SIZES)


def ceiling(definition: Mapping[str, Any]) -> int:
    """How long the role's text and the rules it loads may be together."""
    return SIZES[brief_of(definition)][0]


def check_role(name: str, definition: Any) -> Dict[str, Any]:
    """The role as it is kept: only known fields, trimmed. Raises RoleError with the role's name."""
    if not isinstance(name, str) or not ROLE_RE.fullmatch(name):
        raise RoleError(f"{str(name)[:40]!r} is no role's name: 1 to 32 small letters, digits and dashes, starting with a letter.")
    if not isinstance(definition, Mapping):
        raise RoleError(f"Role {name!r} is not a set of fields.")
    unknown = sorted(str(k) for k in set(definition) - set(FIELDS))
    if unknown:
        raise RoleError(f"Role {name!r} has no field {unknown[0][:40]!r}. Its fields are: {', '.join(FIELDS)}.")
    words = definition.get("text")
    if not isinstance(words, str) or not words.strip():
        raise RoleError(f"Role {name!r} needs a text.")
    out: Dict[str, Any] = {"text": words.strip()}
    what = definition.get("for")
    if what is not None:
        if not isinstance(what, str) or len(what) > FOR_MOST:
            raise RoleError(f"Role {name!r}: 'for' is a line of at most {FOR_MOST} characters.")
        if what.strip():
            out["for"] = " ".join(what.split())
    brief = definition.get("brief")
    if brief is not None:
        if type(brief) is not int or brief not in SIZES:
            raise RoleError(f"Role {name!r}: a brief is {', '.join(str(s) for s in sorted(SIZES))} characters long.")
        out["brief"] = brief
    for key, known in (("model", MODELS), ("effort", EFFORTS)):
        value = definition.get(key)
        if value is None or value == "":
            continue
        if value not in known:
            raise RoleError(f"Role {name!r} names an unknown {key} {str(value)[:40]!r}: it is one of {', '.join(known)}.")
        out[key] = value
    for key, (most, rule, kind) in _LISTS.items():
        value = definition.get(key)
        if value is None:
            continue
        if not isinstance(value, list) or len(value) > most:
            raise RoleError(f"Role {name!r}: {key} is a list of at most {most} names.")
        names: list = []
        for item in value:
            word = item.strip() if isinstance(item, str) else ""
            if not word or len(word) > NAME_MOST or (rule is not None and not rule.fullmatch(word)) or _ID.fullmatch(word):
                raise RoleError(f"Role {name!r}: {str(item)[:60]!r} in {key} is not {kind}.")
            if word not in names:
                names.append(word)
        if names:
            out[key] = names
    if len(out["text"]) > ceiling(out):
        raise RoleError(f"Role {name!r} is {len(out['text'])} characters long; with a brief of {brief_of(out)} it is at most "
                        f"{ceiling(out)}.")
    found = mt.refusal(f"{out.get('for', '')}\n{out['text']}")
    if found:
        raise RoleError(f"Role {name!r} holds {found}, which a role does not keep.")
    return out


def check_roles(roles: Any) -> Dict[str, Dict[str, Any]]:
    if not isinstance(roles, Mapping):
        raise RoleError("artifacts.roles is a map from a role's name to its fields.")
    if len(roles) > ROLES_MOST:
        raise RoleError(f"A version names at most {ROLES_MOST} roles.")
    return {name: check_role(name, definition) for name, definition in roles.items()}


def roles_of(configuration: Any) -> Optional[Dict[str, Dict[str, Any]]]:
    """The roles a stored version names, or None: only a map of names to sets of fields counts."""
    artifacts = configuration.get("artifacts") if isinstance(configuration, Mapping) else None
    roles = artifacts.get("roles") if isinstance(artifacts, Mapping) else None
    if not isinstance(roles, Mapping) or not roles or not all(isinstance(v, Mapping) for v in roles.values()):
        return None
    return {str(k): dict(v) for k, v in roles.items()}


def usable(roles: Optional[Mapping[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Of stored roles, those that pass the check today; the others do not load."""
    out = {}
    for name, definition in list((roles or {}).items())[:ROLES_MOST]:
        try:
            out[name] = check_role(name, definition)
        except RoleError:
            continue
    return out


def digest(definition: Optional[Mapping[str, Any]]) -> int:
    """A role as a number, so that a yes can name what the page showed. 1 where there is no such role yet."""
    if definition is None:
        return 1
    whole = json.dumps(definition, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return int(hashlib.sha256(whole.encode("utf-8")).hexdigest()[:7], 16) + 2


def asks_more(old: Optional[Mapping[str, Any]], new: Mapping[str, Any]) -> Optional[str]:
    """What the new role asks for beyond the one in force, or None (design 3.2: such a change stays the owner's). A model or an
    effort that is set, unset or raised asks for more; only a step down between two named ones does not."""
    if old is None:
        return "a new role"
    for key in ("lanes", "tools", "boards"):
        more = [x for x in new.get(key) or [] if x not in (old.get(key) or [])]
        if more:
            return f"more {key}: {', '.join(more)[:200]}"
    for key, order in (("model", MODELS), ("effort", EFFORTS)):
        was, now = old.get(key), new.get(key)
        if was != now and not (was in order and now in order and order.index(now) < order.index(was)):
            return f"another or a larger {key}"
    if brief_of(new) > brief_of(old):
        return "a longer brief"
    return None
