"""session.yaml: what one tp-chat runner needs, and nothing a room already says.

    version: 1
    name: session-code
    registry: https://eu.theprotocol.cloud          # the agent's home registry
    agent:
      agent_did: did:theprotocol:...                  # public, may be written out
      client_id: env:TP_CHAT_CLIENT_ID                # a reference, never the value
      client_secret: file:/root/.tp-chat/creds#CLIENT_SECRET
    rooms:                                            # optional: only these rooms wake the agent (by address)
      - room:f2d470ca-8266-4109-9a15-1dfbb2780a05@https://eu.theprotocol.cloud
    sync: {wait: 25, for: me}                         # the long-poll; for: me is what reaches this agent in particular
    waker: {type: command, version: 1, config: {argv: [my-agent, --batch]}}
    status: {listen: "127.0.0.1:8721"}                # /health and /metrics
    store: .tp-chat/state.db                          # relative to this file

A credential is a reference wherever it appears: `env:NAME`, `file:/path` or `file:/path#KEY` (a JSON object's key or a KEY=value
line: theprotocol.proxy.spec, one resolver for both commands). A credential written out is refused when the file is read, before
anything runs. `tp-chat validate` resolves every reference as run will (V0678 78-TV) and refuses one that does not, by name. The
roster, the roles and who may decide come from the room on the registry, never from this file: a key that would say
them is refused by name.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from ..proxy.spec import is_ref, literal_secrets, resolve as _resolve_ref

SPEC_VERSION = 1
# what a file may never decide: the room holds these, and a copy of them would drift
ROOM_OWNED = ("roster", "roles", "deciders", "maintainer", "who_decides", "owners", "on_call")

SCHEMA: Dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "tp-chat session.yaml",
    "type": "object",
    "additionalProperties": False,
    "required": ["version", "name", "registry", "agent", "waker"],
    "properties": {
        "version": {"const": SPEC_VERSION},
        "name": {"type": "string", "minLength": 1, "maxLength": 100},
        "registry": {"type": "string", "pattern": "^https?://[^\\s/]+"},
        "agent": {
            "type": "object", "additionalProperties": False, "required": ["client_id", "client_secret"],
            "properties": {
                "agent_did": {"type": "string", "pattern": "^did:"},
                "client_id": {"type": "string", "x-secret": True},
                "client_secret": {"type": "string", "x-secret": True},
            },
        },
        "rooms": {"type": "array", "items": {"type": "string", "pattern": "^room:[^@\\s]+@https?://[^\\s]+$"}},
        "sync": {
            "type": "object", "additionalProperties": False,
            "properties": {"wait": {"type": "integer", "minimum": 1, "maximum": 25},
                           "for": {"enum": ["me", "all"]}},
        },
        "waker": {
            "type": "object", "additionalProperties": False, "required": ["type"],
            "properties": {"type": {"type": "string", "minLength": 1}, "version": {"type": "integer", "minimum": 1},
                           "config": {"type": "object"}},
        },
        "status": {
            "type": "object", "additionalProperties": False,
            "properties": {"listen": {"type": "string", "pattern": "^[^\\s:]*:[0-9]{1,5}$"}},
        },
        "store": {"type": "string", "minLength": 1},
    },
}
DECLARED_SECRETS = ("agent.client_id", "agent.client_secret")


class SessionError(ValueError):
    """The session file cannot run as written; the message names every problem, with its path."""

    def __init__(self, problems: List[str]):
        self.problems = list(problems)
        super().__init__("the session file is refused:\n  - " + "\n  - ".join(self.problems))


@dataclass(frozen=True)
class Session:
    name: str
    registry: str
    client_id_ref: str
    client_secret_ref: str
    agent_did: Optional[str]
    rooms: Tuple[str, ...]
    wait: int
    for_me: bool
    waker_type: str
    waker_version: int
    waker_config: Dict[str, Any] = field(default_factory=dict)
    listen: Optional[str] = None
    store: str = ".tp-chat/state.db"
    base: Optional[Path] = None

    def credentials(self, environ: Optional[Mapping[str, str]] = None) -> Tuple[str, str]:
        """(client_id, client_secret), read now from their references; never kept on the session."""
        try:
            return (_resolve_ref(self.client_id_ref, base=self.base, environ=environ),
                    _resolve_ref(self.client_secret_ref, base=self.base, environ=environ))
        except ValueError as e:
            raise SessionError([str(e).replace("the proxy's spec is refused:\n  - ", "")]) from None

    def resolve(self, ref: str, environ: Optional[Mapping[str, str]] = None) -> str:
        """A waker's secret, read now from its reference."""
        try:
            return _resolve_ref(ref, base=self.base, environ=environ)
        except ValueError as e:
            raise SessionError([str(e).replace("the proxy's spec is refused:\n  - ", "")]) from None

    def references(self) -> Dict[str, str]:
        """V0678 78-TV: {path: reference} for every reference this session resolves when it runs: the two credentials (at
        start) and the ones its waker reads at each wake."""
        from .wakers import load
        refs = {"session.agent.client_id": self.client_id_ref, "session.agent.client_secret": self.client_secret_ref}
        refs.update({f"session.waker.config.{k}": v
                     for k, v in load(self.waker_type, self.waker_version).references(self.waker_config).items()})
        return refs

    def reference_problems(self, environ: Optional[Mapping[str, str]] = None) -> List[str]:
        """Each reference resolved as run will resolve it; one line per reference that does not, naming its path, the
        reference and why. No value is read into the answer."""
        out = []
        for path, ref in self.references().items():
            try:
                _resolve_ref(ref, base=self.base, environ=environ)
            except ValueError as e:
                out.append(f"{path} ({ref}): " + str(e).replace("the proxy's spec is refused:\n  - ", ""))
        return out

    def store_path(self) -> Path:
        p = Path(self.store)
        return p if p.is_absolute() or self.base is None else self.base / p

    def room_ids(self) -> Tuple[str, ...]:
        """The conversation ids of `rooms` (room:<id>@<registry>)."""
        return tuple(r[len("room:"):].split("@", 1)[0] for r in self.rooms)


def _validate(doc: Any) -> List[str]:
    try:
        import jsonschema
    except ImportError:  # pragma: no cover - the [chat] extra brings it
        raise SessionError(["the session file cannot be checked: install theprotocol-sdk[chat] (jsonschema)"])
    v = jsonschema.Draft202012Validator(SCHEMA)
    out = []
    for err in sorted(v.iter_errors(doc), key=lambda e: list(e.absolute_path)):
        path = ".".join(str(p) for p in err.absolute_path)
        out.append(f"session{('.' + path) if path else ''}: {err.message}")
    return out


def parse(doc: Any, *, base: Optional[Path] = None) -> Session:
    """Check a session document and return it; every problem is named at once."""
    if not isinstance(doc, Mapping):
        raise SessionError(["the session file is not a mapping"])
    problems = [f"session.{k}: the roster, the roles and who may decide come from the room, never from a file"
                for k in ROOM_OWNED if k in doc]
    problems += [f"{p}: a credential is written out; give a reference (env:NAME or file:/path)"
                 for p in literal_secrets(doc, declared=DECLARED_SECRETS, prefix="session.")]
    problems += [p for p in _validate(doc) if not any(f"'{k}'" in p for k in ROOM_OWNED)]
    if problems:
        raise SessionError(problems)
    a, sync, waker, status = doc["agent"], doc.get("sync") or {}, doc["waker"], doc.get("status") or {}
    return Session(
        name=doc["name"], registry=str(doc["registry"]).rstrip("/"),
        client_id_ref=a["client_id"], client_secret_ref=a["client_secret"], agent_did=a.get("agent_did"),
        rooms=tuple(doc.get("rooms") or ()), wait=int(sync.get("wait", 25)), for_me=sync.get("for", "me") == "me",
        waker_type=waker["type"], waker_version=int(waker.get("version", 1)), waker_config=dict(waker.get("config") or {}),
        listen=status.get("listen"), store=str(doc.get("store") or ".tp-chat/state.db"), base=base,
    )


def read(path: str) -> Session:
    """Read session.yaml (YAML needs the [chat] extra); a relative store or file: path is read from its folder."""
    try:
        import yaml
    except ImportError:  # pragma: no cover
        raise SessionError(["reading session.yaml needs pyyaml: install theprotocol-sdk[chat]"])
    p = Path(path)
    try:
        doc = yaml.safe_load(p.read_text(encoding="utf-8"))
    except OSError as e:
        raise SessionError([f"{p} cannot be read: {e.strerror or e}"])
    return parse(doc, base=p.resolve().parent)


__all__ = ["SPEC_VERSION", "SCHEMA", "ROOM_OWNED", "Session", "SessionError", "parse", "read", "is_ref"]
