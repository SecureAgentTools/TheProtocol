"""The proxy's spec (proxy.yaml): what it reads, how it maps, what it does, where it delivers, and its limits.

    version: 1
    name: hansa-gate
    registry: https://api.theprotocol.cloud
    identity:
      agent_did: env:AGENT_DID
      client_id: env:CLIENT_ID
      client_secret: env:CLIENT_SECRET        # a reference, never the secret itself
      mtls: {enabled: false, dir: ./certs}
      # sign_in: key and private_key: file:agent.pem, instead of the two: the agent signs in with a key of its own
    keys:                                      # where this box's chips are; only for keys that live in one
      tpm2: {tcti: "device:/dev/tpmrm0"}
      pkcs11: {module: /usr/lib/softhsm/libsofthsm2.so, pin: env:TOKEN_PIN}
    state: ./proxy-state.db                    # the durable outbox (SQLite, WAL)
    sources:
      gate: {type: webhook, config: {listen: "0.0.0.0:8711", path: /in/gate, id_field: event_id, secret: env:GATE_HMAC}}
    actions:
      attest: {type: attestation, config: {attestation_type: tos.gate_out}, limits: {per_minute: 60}}
    sinks: {}
    mappings:
      - {name: gate-out, version: 1, from: gate, to: attest,
         when: {path: $.payload.status, equals: OUT},
         fields: {container: $.payload.container_id, at: $.payload.timestamp, terminal: HAM-CTA}}
    retry: {first_s: 2, max_s: 300, attempts: 8}
    breaker: {refusals: 5}
    service: {listen: 127.0.0.1:9108}

A secret is never written in the spec. A value is a reference wherever the spec holds a credential: `env:NAME` (an
environment variable), `file:/path` (a file's content) or `file:/path#KEY` (one key of the file: a JSON object's key, or one
KEY=value line of a dotenv file such as the Agent Forge starter's .env.secret; the file's own form decides). That holds for identity.client_secret, every plugin field whose schema marks
it "x-secret", and every key whose name says it holds one (secret, password, token, api key, private key). A literal
value there is refused at load, naming its path. The spec is checked against the core's schema and each plugin's config
against the plugin's own config_schema.

V0687 87-HK: a private key (the agent's own, an MQTT or OPC UA client's, the evidence's) is always a reference to its PEM.
That PEM holds the key, or it names a key in a TPM 2.0 or a hardware token, which signs there and never leaves it:
`tp-proxy keygen --in tpm2` (or pkcs11) writes one. `keys` says once, for all of them, where the chips are.

V0688 87-KS: `identity.private_key` is the agent's own key (P-256), in one place for both of its uses. `sign_in: key` signs the
agent in with it, once `tp-proxy register-key` has handed it over to the registry; client_id and client_secret are then not
needed. With `mtls: {enabled: true}` the agent's certificate is for this key.

V0683 83-PH: a record-lane mapping may name `key`, a path into the record whose value names the thing the mapping
delivers (an order finished, say, that many state messages show): the exactly-once key is then made from that value
instead of the record's id, so the thing is delivered once however many records carry it. A record without a value
there goes to the dead letters, named.

A mapping goes from a source to an action (inbound: the legacy system's record becomes a call on TheProtocol) or to a
sink (outbound: a source of TheProtocol's events, delivered to a legacy system); actions and sinks share one namespace.

`registry` and `identity` are needed only by what calls TheProtocol: an action, or a `theprotocol_events` source. A spec
that moves records from one system to another (V0664 migrate: sources to writer sinks) may leave both out; a spec that
needs them and lacks them is refused, naming the action or source that needs them.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from ..own_key import address
from .plugins import PluginError, load

SPEC_VERSION = 1
REF = re.compile(r"^(env|file):(.+)$")
# the source types that read TheProtocol itself (they need the proxy's identity, as every action does)
TP_SOURCES = frozenset({"theprotocol_events"})
# a key whose NAME ends in a secret word holds a credential (client_secret, password, access_token, api_key); a key
# that only mentions one (token_url, secret_field) does not
SECRET_KEY = re.compile(r"(?:^|[_-])(?:secret|password|passwd|passphrase|token|api[_-]?key|private[_-]?key|credentials?)s?$",
                        re.I)
NAME = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$"
PURPOSE_MIN, PURPOSE_MAX = 8, 300     # V0683 83-PH: a personal field's stated purpose
# V0683 83-PH: what the evidence records besides the deliveries mapped to it (evidence.record; [delivered] by default)
EVIDENCE_CLASSES = ("delivered", "source_refused", "registry_refused", "dead_letter", "control_dropped", "breaker",
                    "dispatch_refused", "spec")

_PLUGIN_SECTION = {
    "type": "object",
    "required": ["type"],
    "additionalProperties": False,
    "properties": {
        "type": {"type": "string"},
        "config": {"type": "object"},
        "limits": {"type": "object", "additionalProperties": False,
                   "properties": {"per_minute": {"type": "number", "exclusiveMinimum": 0}}},
    },
}

CORE_SCHEMA: Dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["version", "name"],   # registry and identity: only when something calls TheProtocol (parse)
    "additionalProperties": False,
    "properties": {
        "version": {"const": SPEC_VERSION},
        "name": {"type": "string", "pattern": NAME},
        "registry": {"type": "string", "pattern": "^https?://"},
        "identity": {
            "type": "object", "additionalProperties": False,
            "required": ["agent_did"],         # and what it signs in with: _identity_problems
            "properties": {
                "agent_did": {"type": "string"},
                "client_id": {"type": "string"},
                "client_secret": {"type": "string", "x-secret": True},
                "sign_in": {"enum": ["secret", "key"], "description":
                            "What signs the agent in: its client id and client secret (secret, also when this is left out), or its "
                            "own key (key), once tp-proxy register-key has handed that over to the registry."},
                "private_key": {"type": "string", "x-secret": True, "description":
                                "The agent's own P-256 key, by reference: its PEM file, or the file tp-proxy keygen wrote for a key "
                                "in a chip. It signs the agent in (sign_in: key), and with mtls the agent's certificate is for it. "
                                "The registry never sees it. Left out, the registry makes a key for the certificate."},
                "key_password": {"type": "string", "x-secret": True, "description": "That key's password, if it has one."},
                "mtls": {"type": "object", "additionalProperties": False,
                         "properties": {"enabled": {"type": "boolean"}, "dir": {"type": "string"}}},
            },
        },
        # V0687 87-HK: this box's chips, for every key of the spec whose PEM names one (see theprotocol.keys). A TPM is found
        # without tcti where the system has one; a token always needs its maker's PKCS#11 library
        "keys": {"type": "object", "additionalProperties": False, "properties": {
            "tpm2": {"type": "object", "additionalProperties": False, "required": ["tcti"],
                     "properties": {"tcti": {"type": "string", "minLength": 1}}},
            "pkcs11": {"type": "object", "additionalProperties": False, "required": ["module"],
                       "properties": {"module": {"type": "string", "pattern": "^/"}, "pin": {"type": "string", "x-secret": True}}}}},
        "state": {"type": "string"},
        "sources": {"type": "object", "propertyNames": {"pattern": NAME}, "additionalProperties": _PLUGIN_SECTION},
        "actions": {"type": "object", "propertyNames": {"pattern": NAME}, "additionalProperties": _PLUGIN_SECTION},
        "sinks": {"type": "object", "propertyNames": {"pattern": NAME}, "additionalProperties": _PLUGIN_SECTION},
        "mappings": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["name", "version", "from", "to", "fields"],
            "properties": {
                "name": {"type": "string", "pattern": NAME},
                "version": {"type": "integer", "minimum": 1},
                "from": {"type": "string"},
                "to": {"type": "string"},
                "when": {"type": "object"},
                "fields": {"type": "object"},
                # V0683 83-PH: record (the outbox, the default) or control (an MQTT sink's now-or-never lane, filled
                # only from a theprotocol_events source)
                "lane": {"enum": ["record", "control"]},
                # V0683 83-PH: the exactly-once key from a value of the record instead of its id (see the module)
                "key": {"type": "string", "pattern": r"^\$"},
                # V0683 83-PH: the fields that identify a person (a badge, a name, a face crop, a voice), each with the
                # purpose it leaves the box for; `tp-proxy personal` lists them (see personal_problems)
                "personal": {"type": "object", "minProperties": 1,
                             "additionalProperties": {"type": "string", "minLength": PURPOSE_MIN, "maxLength": PURPOSE_MAX}},
                # V0683 83-PH: fast data stays on the box: one record per window (and/or per change) from a ring of the
                # raw messages (theprotocol.proxy.summarize)
                # V0683 83-PH: no work to a machine reporting another model than the permit certified (see runtime)
                "dispatch": {"type": "object", "additionalProperties": False,
                             "required": ["weights_sha256", "reported"], "properties": {
                                 "weights_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                                 "reported": {"type": "object", "additionalProperties": False,
                                              "required": ["source", "path"], "properties": {
                                                  "source": {"type": "string"},
                                                  "path": {"type": "string", "pattern": r"^\$"}}}}},
                "summarize": {"type": "object", "additionalProperties": False, "required": ["fields"], "properties": {
                    "window_s": {"type": "number", "minimum": 1, "maximum": 86400},
                    "fields": {"type": "object", "minProperties": 1,
                               "additionalProperties": {"type": "string", "pattern": r"^\$"}},
                    "change": {"type": "object", "additionalProperties": {"type": "number", "minimum": 0}},
                    "ring": {"type": "object", "additionalProperties": False, "properties": {
                        "rows": {"type": "integer", "minimum": 100, "maximum": 10000000},
                        "age_s": {"type": "integer", "minimum": 60, "maximum": 31536000}}}}},
            },
        }},
        # V0683 83-PH: done rows older than prune_done_after_s are deleted (at start, then every prune_every_s, an hour by
        # default); absent = never, as before. A pruned key is forgotten, so the age must be longer than any source can
        # hand a record back.
        # V0683 83-PH: the evidence sink the proxy records its refusals and its own spec in (`record`, beside the
        # deliveries its mappings send there), and which, while it cannot be written, holds every other mapping
        "evidence": {"type": "object", "additionalProperties": False, "required": ["sink"], "properties": {
            "sink": {"type": "string"},
            "record": {"type": "array", "uniqueItems": True, "items": {"enum": list(EVIDENCE_CLASSES)},
                       "contains": {"const": "delivered"}},
            "hold_work": {"type": "boolean"}}},
        "outbox": {"type": "object", "additionalProperties": False, "required": ["prune_done_after_s"], "properties": {
            "prune_done_after_s": {"type": "integer", "minimum": 3600},
            "prune_every_s": {"type": "integer", "minimum": 60, "maximum": 86400}}},
        "retry": {"type": "object", "additionalProperties": False, "properties": {
            "first_s": {"type": "number", "exclusiveMinimum": 0}, "max_s": {"type": "number", "exclusiveMinimum": 0},
            "attempts": {"type": "integer", "minimum": 1}}},
        "breaker": {"type": "object", "additionalProperties": False, "properties": {
            "refusals": {"type": "integer", "minimum": 1},
            "failures": {"type": "integer", "minimum": 1},
            "cooldown_s": {"type": "number", "exclusiveMinimum": 0}}},
        "service": {"type": "object", "additionalProperties": False, "properties": {
            "enabled": {"type": "boolean"},
            "listen": {"type": "string", "pattern": r"^[^:]*:\d+$"},
            # V0664 (C2): post the proxy's status (names and counts) to its registry every this many seconds; absent = off
            "report_every_s": {"type": "number", "minimum": 10},
            # V0683 83-PH: above this offset from the registry's clock (measured at each token), /health says degraded and
            # the control lane judges no instruction made on the registry's clock; default 2000
            "clock_max_offset_ms": {"type": "integer", "minimum": 100, "maximum": 60000},
            # V0683 83-PH: send the evidence chain's head (the evidence sink `sink`) to the registry every every_s
            # (default 3600) and at shutdown, in the status report while the agent holds a token, signed without one
            # while it does not; the status report then carries the clock too, so the registry must take V0683's report
            "anchors": {"type": "object", "required": ["sink"], "additionalProperties": False, "properties": {
                "sink": {"type": "string", "minLength": 1},
                "every_s": {"type": "integer", "minimum": 60, "maximum": 86400}}},
            # V0683 83-PH: the park loop. While the registry says park is required (the owner chose freeze and a park
            # request, and the agent is suspended, or a permit naming its machine was revoked) and the machine does not
            # read parked, a fresh park request goes on the control lane of `sink`, to `topic`, with `payload` (the
            # text {park_id} in it is the request's own id); `machine` says how the machine's state is read from one
            # source's records. The status report then carries the machine's state and the request's outcome.
            "park": {"type": "object", "required": ["sink", "topic", "payload", "machine"], "additionalProperties": False,
                     "properties": {
                         "sink": {"type": "string", "minLength": 1},
                         "topic": {"type": "string", "minLength": 1},
                         "vars": {"type": "object"},
                         "payload": {"type": "object"},
                         "max_age_ms": {"type": "integer", "minimum": 1, "maximum": 10000},
                         "repeat_s": {"type": "number", "minimum": 5, "maximum": 3600},
                         "evidence": {"type": "string", "minLength": 1},
                         "machine": {"type": "object", "required": ["source", "state"], "additionalProperties": False,
                                     "properties": {
                                         "source": {"type": "string", "minLength": 1},
                                         "when": {"type": "object"},
                                         "state": {}, "read_at": {}, "answer": {}, "answer_for": {}, "order": {},
                                         "charge": {}, "fault": {}}}}}}},
    },
}


class SpecError(ValueError):
    """The spec cannot run as written; the message names every problem, with its path."""

    def __init__(self, problems: List[str]):
        self.problems = list(problems)
        super().__init__("the proxy's spec is refused:\n  - " + "\n  - ".join(self.problems))


def is_ref(value: Any) -> bool:
    return isinstance(value, str) and bool(REF.match(value.strip()))


def resolve(ref: str, *, base: Optional[Path] = None, environ: Optional[Mapping[str, str]] = None) -> str:
    """The value a reference names: `env:NAME` (an environment variable), `file:/path` (a file's content, stripped;
    a relative path is read from the spec's folder), `file:/path#KEY` (one key of it: a JSON object's key, or a KEY=value
    line of a dotenv file; V0678 78-TV: the file's own form decides). An error names the reference's parts, never a value."""
    m = REF.match((ref or "").strip())
    if not m:
        raise SpecError(["not a reference (env:NAME or file:/path)"])
    kind, what = m.group(1), m.group(2).strip()
    env = os.environ if environ is None else environ
    if kind == "env":
        if what not in env:
            raise SpecError([f"the environment variable {what} is not set"])
        return env[what]
    what, _, key = what.partition("#")
    p = Path(what)
    if not p.is_absolute() and base is not None:
        p = base / p
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as e:
        raise SpecError([f"the file {p} cannot be read: {e.strerror or e}"])
    if not key:
        return text.strip()
    key = key.strip()
    obj = json_object(text)
    if obj is not None:                       # a JSON object (an agent's credentials file): its key
        if key not in obj:
            raise SpecError([f"the file {p} has no key {key}"])
        v = obj[key]
        if isinstance(v, bool) or not isinstance(v, (str, int, float)):
            raise SpecError([f"the file {p}'s key {key} holds no text ({'null' if v is None else type(v).__name__})"])
        return str(v)
    found = dotenv_value(text, key)
    if found is None:
        raise SpecError([f"the file {p} has no line {key}=..."])
    return found


def json_object(text: str) -> Optional[Dict[str, Any]]:
    """The file's JSON object, or None when the file is not one (a dotenv file, a bare value)."""
    if not text.lstrip().startswith("{"):
        return None
    try:
        obj = json.loads(text)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def dotenv_value(text: str, key: str) -> Optional[str]:
    """KEY's value in a dotenv text (`KEY=value`, `export KEY=value`, quotes taken off); None when it has no such line."""
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        k, sep, v = line.partition("=")
        if sep and k.strip() == key:
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
                v = v[1:-1]
            return v
    return None


def _secret_paths(schema: Mapping[str, Any], prefix: str = "") -> List[str]:
    """The dotted paths a JSON Schema marks "x-secret"."""
    out = []
    props = schema.get("properties") if isinstance(schema, Mapping) else None
    for key, sub in (props or {}).items():
        path = f"{prefix}{key}"
        if isinstance(sub, Mapping):
            if sub.get("x-secret"):
                out.append(path)
            out.extend(_secret_paths(sub, path + "."))
    return out


def _get(doc: Any, path: str) -> Any:
    cur = doc
    for part in path.split("."):
        if not isinstance(cur, Mapping) or part not in cur:
            return None
        cur = cur[part]
    return cur


def literal_secrets(doc: Any, *, declared: Tuple[str, ...] = (), prefix: str = "") -> List[str]:
    """Paths in `doc` that hold a credential written out: a declared secret path, or any key whose name says it holds
    one, with a value that is not a reference."""
    out = []
    for path in declared:
        v = _get(doc, path)
        if v not in (None, "") and not is_ref(v):
            out.append(f"{prefix}{path}")

    def walk(node: Any, at: str) -> None:
        if isinstance(node, Mapping):
            for k, v in node.items():
                p = f"{at}.{k}" if at else str(k)
                if isinstance(v, str) and v and SECRET_KEY.search(str(k).strip()) and not is_ref(v):
                    out.append(f"{prefix}{p}")
                walk(v, p)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{at}[{i}]")
    walk(doc, "")
    return sorted(set(out))


SECRET_RULE = "a credential is written out: give it as env:NAME or file:/path"      # the console's words too (its spec builder)


def _written_out(doc: Any, *, declared: Tuple[str, ...] = (), prefix: str = "") -> List[str]:
    return [f"{path}: {SECRET_RULE}" for path in literal_secrets(doc, declared=declared, prefix=prefix)]


def _validate(instance: Any, schema: Mapping[str, Any], where: str) -> List[str]:
    try:
        import jsonschema
    except ImportError:  # pragma: no cover - the [proxy] extra brings it
        raise SpecError(["the spec cannot be checked: install theprotocol-sdk[proxy] (jsonschema)"])
    validator = jsonschema.Draft202012Validator(schema)
    out = []
    for err in sorted(validator.iter_errors(instance), key=lambda e: list(e.absolute_path)):
        path = ".".join(str(p) for p in err.absolute_path)
        secret = isinstance(err.schema, Mapping) and err.schema.get("x-secret")     # the message would show the value (a PIN: 1234)
        out.append(f"{where}{('.' + path) if path else ''}: "
                   + ("a secret is written as a reference (env:NAME or file:/path)" if secret else err.message))
    return out


@dataclass(frozen=True)
class PluginSpec:
    kind: str
    name: str            # the section's name in the spec
    type: str            # the plugin's name
    config: Dict[str, Any]
    per_minute: Optional[float] = None


def field_at(fields: Any, dotted: str) -> bool:
    """Whether `dotted` (a.b.c) names a field of a mapping's `fields`: a leaf, or a group of fields under one name."""
    from .mapping import is_value_node
    node: Any = fields
    for part in dotted.split("."):
        if not isinstance(node, dict) or is_value_node(node) or part not in node:
            return False
        node = node[part]
    return True


def personal_problems(fields: Any, personal: Any) -> List[str]:
    """V0683 83-PH: a `personal` mark names a field the mapping fills and states the purpose it leaves the box for."""
    out: List[str] = []
    for name, why in (personal or {}).items():
        if not field_at(fields, str(name)):
            out.append(f"personal.{name}: no field {name!r} in this mapping's fields")
        if not isinstance(why, str) or len(why.strip()) < PURPOSE_MIN:
            out.append(f"personal.{name}: the purpose this field about a person leaves the box for, as text "
                       f"({PURPOSE_MIN} to {PURPOSE_MAX} characters)")
    return out


@dataclass(frozen=True)
class MappingSpec:
    name: str
    version: int
    source: str
    action: str          # the action or sink it delivers to
    fields: Dict[str, Any]
    when: Optional[Dict[str, Any]] = None
    kind: str = "action"  # "action" (inbound) or "sink" (outbound)
    lane: str = "record"  # V0683 83-PH: "control" hands each record to the sink's control lane, never to the outbox
    key: Optional[str] = None  # V0683 83-PH: a path whose value makes the exactly-once key instead of the record's id
    personal: Dict[str, str] = field(default_factory=dict)  # V0683 83-PH: field -> the purpose it leaves the box for
    summarize: Optional[Dict[str, Any]] = None  # V0683 83-PH: one record per window from the ring (summarize.py)
    dispatch: Optional[Dict[str, Any]] = None   # V0683 83-PH: the weights a machine must report before work goes to it


@dataclass(frozen=True)
class Spec:
    name: str
    registry: str
    identity: Dict[str, Any]
    state: str
    sources: Dict[str, PluginSpec]
    actions: Dict[str, PluginSpec]
    sinks: Dict[str, PluginSpec]
    mappings: List[MappingSpec]
    retry: Dict[str, Any] = field(default_factory=dict)
    breaker: Dict[str, Any] = field(default_factory=dict)
    service: Dict[str, Any] = field(default_factory=dict)
    base: Optional[Path] = None
    outbox: Dict[str, Any] = field(default_factory=dict)   # V0683 83-PH: the prune of done rows
    evidence: Dict[str, Any] = field(default_factory=dict)  # V0683 83-PH: {sink, record, hold_work}
    sha256: Optional[str] = None   # V0683 83-PH: the spec file's SHA-256 (of its canonical JSON when not read from a file)
    keys: Dict[str, Any] = field(default_factory=dict)      # V0687 87-HK: where this box's chips are

    def secret(self, ref: str) -> str:
        return resolve(ref, base=self.base)

    def value(self, v: Any) -> Any:
        """A spec value as the proxy uses it: a reference resolved, anything else as written."""
        return self.secret(v) if is_ref(v) else v

    def use_keys(self) -> None:
        """Tell theprotocol.keys where this box's chips are: before the first key in one is used."""
        if not self.keys:
            return
        from .. import keys
        token = self.keys.get("pkcs11") or {}
        keys.configure(tpm2_tcti=(self.keys.get("tpm2") or {}).get("tcti"), pkcs11_module=token.get("module"),
                       pkcs11_pin=self.value(token.get("pin")))

    @property
    def state_path(self) -> str:
        """The outbox file, a relative path read from the spec's folder."""
        p = Path(self.state)
        if not p.is_absolute() and self.base is not None:
            p = self.base / p
        return str(p)

    def secret_values(self) -> List[str]:
        """Every secret this spec references, resolved (for the log redactor); those that cannot resolve are left out."""
        refs = []
        def walk(node: Any) -> None:
            if isinstance(node, Mapping):
                for v in node.values():
                    walk(v)
            elif isinstance(node, list):
                for v in node:
                    walk(v)
            elif is_ref(node):
                refs.append(node)
        walk(self.identity)
        walk(self.keys)
        for group in (self.sources, self.actions, self.sinks):
            for p in group.values():
                walk(p.config)
        out = []
        for r in refs:
            try:
                v = self.secret(r)
            except SpecError:
                continue
            if v and len(v) >= 4:
                out.append(v)
        return out


PARK_MACHINE_NODES = ("state", "read_at", "answer", "answer_for", "order", "charge", "fault")


def _park_problems(doc: Mapping[str, Any], check_plugins: bool) -> List[str]:
    """V0683 83-PH: what is wrong with service.park, each with its path."""
    park = (doc.get("service") or {}).get("park")
    if park is None:
        return []
    out = []
    for part in ("registry", "identity"):
        if not doc.get(part):
            out.append(f"spec.service.park: the park loop follows the agent's state at its registry, so it needs the "
                       f"proxy's {part}")
    sink = (doc.get("sinks") or {}).get(park.get("sink"))
    if not isinstance(sink, Mapping):
        out.append(f"spec.service.park.sink: {park.get('sink')!r} is not a sink of this spec")
    elif check_plugins:
        try:
            has = callable(getattr(load("sink", str(sink.get("type"))), "control", None))
        except PluginError:
            has = True                    # named at the sink
        if not has:
            out.append(f"spec.service.park.sink: the sink {park.get('sink')!r} ({sink.get('type')}) has no control lane")
    ev = park.get("evidence")
    if ev is not None:
        target = (doc.get("sinks") or {}).get(ev)
        if not isinstance(target, Mapping) or target.get("type") != "evidence":
            out.append(f"spec.service.park.evidence: {ev!r} is not an evidence sink of this spec")
    machine = park.get("machine") or {}
    if machine.get("source") not in (doc.get("sources") or {}):
        out.append(f"spec.service.park.machine.source: no source called {machine.get('source')!r}")
    from .mapping import check_fields
    nodes = {k: machine[k] for k in PARK_MACHINE_NODES if k in machine}
    out.extend(f"spec.service.park.machine.{p}" for p in check_fields(nodes, ""))
    return out


def _identity_problems(doc: Mapping[str, Any]) -> List[str]:
    """V0688 87-KS: what the agent signs in with has to be named, and a key has to be used for something."""
    i = doc.get("identity")
    if not i:
        return []
    out, key = [], i.get("private_key")
    if i.get("sign_in") == "key":
        if not key:
            out.append("spec.identity.private_key: the agent signs in with its own key (sign_in: key), so name that key here")
        try:
            address(str(doc.get("registry") or ""))
        except ValueError:
            out.append("spec.registry: what the agent's own key signs is for one registry, by its address: name it (https://...)")
    else:
        out += [f"spec.identity.{name}: the agent signs in with its client id and client secret: name both, or a key of its own "
                f"(sign_in: key and private_key)" for name in ("client_id", "client_secret") if not i.get(name)]
        if key and "sign_in" not in i and "enabled" not in (i.get("mtls") or {}):
            out.append("spec.identity.private_key: nothing uses this key: say sign_in: key to sign in with it, or mtls: {enabled: "
                       "true} for a certificate")
    if i.get("key_password") and not key:
        out.append("spec.identity.key_password: the password of the agent's own key, and there is no private_key")
    return out


def parse(doc: Any, *, base: Optional[Path] = None, check_plugins: bool = True) -> Spec:
    """A spec document (already read) to a Spec, or SpecError naming every problem."""
    problems = _validate(doc, CORE_SCHEMA, "spec")
    if problems:
        raise SpecError(problems)
    problems.extend(_written_out(doc.get("identity") or {}, declared=("client_secret",), prefix="identity."))
    problems.extend(_written_out(doc.get("keys") or {}, declared=("pkcs11.pin",), prefix="keys."))
    problems.extend(_identity_problems(doc))
    needs = [f"actions.{n} ({sec.get('type')})" for n, sec in (doc.get("actions") or {}).items()]
    needs += [f"sources.{n} ({sec.get('type')})" for n, sec in (doc.get("sources") or {}).items()
              if sec.get("type") in TP_SOURCES or sec.get("type") == "a2a"]
    for part in ("registry", "identity"):
        if needs and not doc.get(part):
            problems.append(f"spec.{part}: {', '.join(needs)} {'calls' if len(needs) == 1 else 'call'} TheProtocol and "
                            f"{'needs' if len(needs) == 1 else 'need'} the proxy's {part}")
    inbound = [n for n, sec in (doc.get("sources") or {}).items() if sec.get("type") == "a2a"]
    if inbound and not (doc.get("service") or {}).get("park"):
        problems.append(f"spec.sources.{inbound[0]}: an a2a source takes work only while the machine can do it, which "
                        f"it reads from service.park (its machine reading); set service.park")
    if (doc.get("service") or {}).get("report_every_s") is not None:
        for part in ("registry", "identity"):
            if not doc.get(part):
                problems.append(f"spec.service.report_every_s: a proxy reports its status as its own agent, so it needs the "
                                f"proxy's {part}")
    anchors = (doc.get("service") or {}).get("anchors")
    if anchors is not None:
        for part in ("registry", "identity"):
            if not doc.get(part):
                problems.append(f"spec.service.anchors: an anchor is sent as the proxy's own agent, so it needs the proxy's "
                                f"{part}")
        target = (doc.get("sinks") or {}).get(anchors.get("sink"))
        if not isinstance(target, Mapping) or target.get("type") != "evidence":
            problems.append(f"spec.service.anchors.sink: {anchors.get('sink')!r} is not an evidence sink of this spec")
    problems.extend(_park_problems(doc, check_plugins))
    ev = doc.get("evidence") or {}
    if ev:
        target = (doc.get("sinks") or {}).get(ev.get("sink"))
        if not isinstance(target, Mapping) or target.get("type") != "evidence":
            problems.append(f"spec.evidence.sink: {ev.get('sink')!r} is not an evidence sink of this spec")
    groups: Dict[str, Dict[str, PluginSpec]] = {}
    for kind, section in (("source", "sources"), ("action", "actions"), ("sink", "sinks")):
        groups[kind] = {}
        for name, sec in (doc.get(section) or {}).items():
            cfg = dict(sec.get("config") or {})
            where = f"{section}.{name}"
            if check_plugins:
                try:
                    cls = load(kind, sec["type"])
                except PluginError as e:
                    problems.append(f"{where}.type: {e}")
                    cls = None
                if cls is not None:
                    shape = _validate(cfg, cls.config_schema, f"{where}.config")
                    problems.extend(shape)
                    # 87-OU: a plugin with rules a schema cannot say (the OPC UA policies, the deny list) says them here, in
                    # the spec check, so a recipe that breaks one never starts; only asked once the shape is right
                    check = getattr(cls, "check_config", None)
                    if callable(check) and not shape:
                        problems.extend(f"{where}.config: {why}" for why in check(cfg))
                    problems.extend(_written_out(cfg, declared=tuple(_secret_paths(cls.config_schema)),
                                                 prefix=f"{where}.config."))
            else:
                problems.extend(_written_out(cfg, prefix=f"{where}.config."))
            groups[kind][name] = PluginSpec(kind, name, sec["type"], cfg, (sec.get("limits") or {}).get("per_minute"))
    for both in sorted(set(groups["action"]) & set(groups["sink"])):
        problems.append(f"sinks.{both}: an action is called {both!r} too (actions and sinks share one namespace)")
    mappings = []
    seen = set()
    for i, m in enumerate(doc.get("mappings") or []):
        where = f"mappings[{i}]"
        if m["name"] in seen:
            problems.append(f"{where}.name: {m['name']!r} names another mapping too")
        seen.add(m["name"])
        if m["from"] not in groups["source"]:
            problems.append(f"{where}.from: no source called {m['from']!r}")
        if m["to"] not in groups["action"] and m["to"] not in groups["sink"]:
            problems.append(f"{where}.to: no action or sink called {m['to']!r}")
        # V0664: a value node (a transform on a field) is checked here, not at the first record
        from .mapping import check_fields
        problems.extend(f"{where}.fields.{p} (mapping {m['name']!r})" for p in check_fields(dict(m["fields"]), ""))
        problems.extend(f"{where}.{p} (mapping {m['name']!r})" for p in personal_problems(m["fields"], m.get("personal")))
        if m.get("summarize"):
            from .summarize import problems as summarize_problems
            problems.extend(f"{where}.{p} (mapping {m['name']!r})" for p in summarize_problems(m["summarize"]))
            if (m.get("lane") or "record") == "control":
                problems.append(f"{where}.summarize: the control lane hands each instruction on at once; it is not summarized")
            if m.get("key"):
                problems.append(f"{where}.key: a summary's key is its window's; a summarized mapping takes no key")
        if m.get("dispatch"):
            if m["dispatch"]["reported"]["source"] not in groups["source"]:
                problems.append(f"{where}.dispatch.reported.source: no source called "
                                f"{m['dispatch']['reported']['source']!r}")
            if (m.get("lane") or "record") == "control":
                problems.append(f"{where}.dispatch: the control lane carries instructions that lower risk (a park "
                                f"request); the weights check guards work sent through the outbox")
        lane = m.get("lane") or "record"
        if m.get("key") and lane == "control":
            problems.append(f"{where}.key: a control-lane mapping keeps no outbox row, so it takes no key")
        if lane == "control":
            src = groups["source"].get(m["from"])
            if src is not None and src.type not in TP_SOURCES:
                problems.append(f"{where}.lane: a control-lane mapping takes only signed instructions, from a "
                                f"theprotocol_events source, not from {src.type!r}")
            sink = groups["sink"].get(m["to"])
            if m["to"] in groups["action"]:
                problems.append(f"{where}.lane: the control lane is a sink's: {m['to']!r} is an action")
            elif sink is not None and check_plugins:
                try:
                    has = callable(getattr(load("sink", sink.type), "control", None))
                except PluginError:
                    has = True            # named above, at the sink
                if not has:
                    problems.append(f"{where}.lane: the sink {m['to']!r} ({sink.type}) has no control lane")
        mappings.append(MappingSpec(m["name"], int(m["version"]), m["from"], m["to"], dict(m["fields"]),
                                    dict(m["when"]) if m.get("when") else None,
                                    "sink" if m["to"] in groups["sink"] else "action", lane, m.get("key") or None,
                                    {str(k): v for k, v in (m.get("personal") or {}).items()},
                                    dict(m["summarize"]) if m.get("summarize") else None,
                                    dict(m["dispatch"]) if m.get("dispatch") else None))
    if problems:
        raise SpecError(problems)
    return Spec(name=doc["name"], registry=str(doc.get("registry") or "").rstrip("/"), identity=dict(doc.get("identity") or {}),
                state=doc.get("state") or f"{doc['name']}.proxy.db", sources=groups["source"],
                actions=groups["action"], sinks=groups["sink"], mappings=mappings, retry=dict(doc.get("retry") or {}),
                breaker=dict(doc.get("breaker") or {}), service=dict(doc.get("service") or {}), base=base,
                outbox=dict(doc.get("outbox") or {}), evidence=dict(doc.get("evidence") or {}), keys=dict(doc.get("keys") or {}),
                sha256=hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":"), default=str)
                                      .encode("utf-8")).hexdigest())


def read(path: str, *, check_plugins: bool = True) -> Spec:
    """Read proxy.yaml (YAML or JSON) from `path` and parse it."""
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as e:
        raise SpecError([f"{p}: {e.strerror or e}"])
    if p.suffix.lower() == ".json":
        doc = json.loads(text)
    else:
        try:
            import yaml
        except ImportError:  # pragma: no cover
            raise SpecError(["a YAML spec needs theprotocol-sdk[proxy] (PyYAML)"])
        doc = yaml.safe_load(text)
    if not isinstance(doc, dict):
        raise SpecError([f"{p}: the spec is not a mapping"])
    spec = parse(doc, base=p.parent.resolve(), check_plugins=check_plugins)
    return dataclasses.replace(spec, sha256=hashlib.sha256(p.read_bytes()).hexdigest())     # the file's own bytes
