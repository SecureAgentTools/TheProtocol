"""The waker interface, version 1: what tp-chat calls with a batch of lines that reach the agent.

A waker is a class found by name: the built-ins below, or an entry point in the group `theprotocol.chat.wakers` (the way
tp-proxy finds a source). It is given its `config` from session.yaml and the session (to read a secret it names through
its reference), checks the config before the runner starts, and wakes the agent with one `Wake`: the wake id, the session's
name and agent, and the lines. It raises `Retry` when the agent could not be reached; the lines stay claimed and are
offered again, under the same wake id, so whatever the waker reaches can tell a repeat from a new wake.
"""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Tuple, Type

INTERFACE_VERSION = 1
GROUP = "theprotocol.chat.wakers"


class WakerError(Exception):
    """A waker cannot be found or its config is refused."""


class Retry(Exception):
    """The agent was not reached this time; the wake is offered again later under the same id."""


@dataclass(frozen=True)
class Wake:
    wake_id: str
    session: str
    agent_did: Optional[str]
    lines: Tuple[Dict[str, Any], ...]

    def payload(self) -> Dict[str, Any]:
        """The wake as one JSON document (what a command reads on its input, what a webhook posts)."""
        return {"wake_id": self.wake_id, "session": self.session, "agent_did": self.agent_did,
                "interface_version": INTERFACE_VERSION, "lines": list(self.lines)}

    def text(self) -> str:
        """The lines as plain text, one per line, oldest first: room, the host's line number, the sender kind, the body."""
        out = []
        for m in self.lines:
            n = m.get("host_seq") if m.get("host_seq") not in (None, "") else m.get("seq")
            body = str(m.get("body") or m.get("text") or "").replace("\n", " ")
            out.append(f"[{m.get('conversation_id')} #{n}] {m.get('sender_ptype') or 'agent'}: {body}")
        return "\n".join(out)

    def json(self) -> str:
        return json.dumps(self.payload(), sort_keys=True, ensure_ascii=False)


class Waker(ABC):
    """Subclass, set `name`, implement `wake`; `problems` checks the config before anything runs."""

    name: str = ""
    interface_version: int = INTERFACE_VERSION

    def __init__(self, config: Mapping[str, Any], session: Any):
        self.config = dict(config or {})
        self.session = session

    @classmethod
    def problems(cls, config: Mapping[str, Any]) -> List[str]:
        return []

    @classmethod
    def references(cls, config: Mapping[str, Any]) -> Dict[str, str]:
        """V0678 78-TV: {config path: reference} for every reference this waker resolves when it wakes, so `tp-chat validate`
        resolves them as the wake will (a waker that reads one declares it here)."""
        return {}

    @abstractmethod
    async def wake(self, wake: Wake) -> None:
        """Reach the agent with this wake; raise Retry when it was not reached."""


BUILTINS: Dict[str, str] = {   # name -> "module:Class": the three wakers tp-chat ships (77-LR2)
    "command": "theprotocol.chat.wakers_builtin:CommandWaker",
    "claude-code": "theprotocol.chat.wakers_builtin:ClaudeCodeWaker",
    "webhook": "theprotocol.chat.wakers_builtin:WebhookWaker",
}


def _import(target: str) -> Type[Waker]:
    from importlib import import_module
    mod, _, cls = target.partition(":")
    return getattr(import_module(mod), cls)


def available() -> Dict[str, str]:
    """name -> where it comes from: the built-ins, then every entry point of the group."""
    out = dict(BUILTINS)
    try:
        from importlib.metadata import entry_points
        for ep in entry_points().select(group=GROUP):
            out.setdefault(ep.name, ep.value)
    except Exception:  # noqa: BLE001 - a broken entry point never hides the built-ins
        pass
    return out


def load(name: str, version: int = INTERFACE_VERSION) -> Type[Waker]:
    where = available().get(name)
    if not where:
        raise WakerError(f"no waker named {name!r} (known: {', '.join(sorted(available())) or 'none'})")
    cls = _import(where)
    if not (isinstance(cls, type) and issubclass(cls, Waker)):
        raise WakerError(f"{where} is not a Waker")
    if int(getattr(cls, "interface_version", 0)) != int(version) or int(version) != INTERFACE_VERSION:
        raise WakerError(f"the waker {name!r} speaks interface {getattr(cls, 'interface_version', '?')}, "
                         f"the session asks {version}, this runner speaks {INTERFACE_VERSION}")
    return cls


def build(session: Any) -> Waker:
    """The session's waker, its config checked."""
    cls = load(session.waker_type, session.waker_version)
    bad = cls.problems(session.waker_config)
    if bad:
        raise WakerError(f"the {session.waker_type} waker's config is refused: " + "; ".join(bad))
    return cls(session.waker_config, session)
