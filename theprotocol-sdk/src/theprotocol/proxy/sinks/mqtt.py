"""The MQTT sink: TheProtocol's events published to a broker on a closed list of topics, in two lanes (V0683 83-PH, M1).

    sinks:
      fleet:
        type: mqtt
        config:
          host: broker.plant.local
          protocol: "5"                       # the record's key rides as an MQTT 5 user property (3.1.1: key_field)
          client_id: tp-proxy-fleet           # the record lane's client; the control lane connects as <client_id>-control
          tls:
            ca_file: /etc/tp-proxy/plant-ca.crt
            cert_file: /etc/tp-proxy/fleet.crt
            private_key: file:/etc/tp-proxy/fleet.key       # a reference, as every credential
          topics:                             # the closed list: a mapping names one of these, never a topic of its own
            order:
              template: uagv/v2/{manufacturer}/{serial_number}/order
              schema_file: schemas/order.schema.json        # relative to the spec's folder
              schema_sha256: 3f1c...                        # the file's bytes, pinned: another file is refused at start
              min_interval_ms: 500
              stamp: {counter: headerId, time: timestamp}   # VDA 5050's header, filled at each publication
            instant_actions:
              template: uagv/v2/{manufacturer}/{serial_number}/instantActions
              lane: control
              schema_file: schemas/instantActions.schema.json
              schema_sha256: 9a0b...
          control: {max_age_ms: 2000}

A mapping into this sink makes {topic, vars, payload}: `topic` names one entry of `topics`, `vars` binds every {name}
of its template (each a whole topic level: a value is a non-empty string, or a whole number, with no /, +, # or NUL
and no leading $), and `payload` is the JSON object published, checked against the topic's pinned JSON Schema before
it is sent. A template holds no wildcard, so a value can never widen a topic.

THE RECORD LANE (lane: record, the default) is durable: a row of the outbox, as for every sink. deliver() publishes at
QoS 1 and the row is done at the broker's PUBACK; with no connection, or no PUBACK within puback_timeout_s, the row is
retried with the outbox's backoff. The row's key rides along, as the MQTT 5 user property `tp-key` (key_property) and,
where the recipe names one, in a payload field (key_field; the only carrier on MQTT 3.1.1), so the receiver drops a
repeat; a key this run has delivered is answered done without a second publication. A payload its schema refuses, a
topic the list does not name or names on the other lane, and an MQTT 5 PUBACK that refuses the publication (the
broker's access list for this client) are refusals: the row goes to the dead letters, named. Retain is off unless a
record topic sets it, and is refused on control topics. A topic may name the least time between two publications on
one topic (min_interval_ms, at most 5000), which the dispatcher waits out before it publishes.

STAMP (V0683 83-PH, M2): a topic may name payload fields the sink fills itself at each publication, before the schema
check: `counter`, a whole number per rendered topic that starts at 0 with each run of the proxy and grows by one with
each message handed to the broker on that topic (VDA 5050's headerId: "incremented by 1 with each sent (but not
necessarily received) message"), and `time`, the proxy's clock as ISO 8601 in UTC with milliseconds (VDA 5050's
timestamp). A value the mapping gives those fields is replaced. A record row is stamped when it is published (a row
retried after a lost connection goes again with the next counter: it is another message); a control instruction when it
is handed over, and the counter moves on only if it is published.

THE CONTROL LANE (lane: control) is now or never. It has no outbox row, because a durable queue replays: a pause queued
during a link loss and sent a minute later is another command in another place. It keeps one slot per topic, the
newest instruction winning. An instruction says when it was made (made_at, epoch milliseconds or ISO 8601, on the
proxy's clock or the registry's) and how long it holds (max_age_ms: control.max_age_ms when it names none; 2000 by
default, 10000 at most), and is published only while the lane is connected and the instruction is fresh; otherwise it
is dropped and the drop is recorded: dropped_stale (too old when it came), dropped_offline (it aged in its slot while
the lane was down), dropped_unjudgeable (its age cannot be judged: made on the registry's clock before the proxy knows
its offset from it, or stamped in the future), superseded (a newer instruction took its slot), dropped_repeat (the
same instruction again, from the same source: a webhook delivery the registry sent twice). The lane is a client of
its own (<client_id>-control) with a clean session, so the broker holds nothing to deliver to it later, and it
publishes at QoS 0, never retained: a QoS 1 message in flight at a link loss is sent again after the reconnect, which
this lane never does. The runtime alone fills it: a mapping marked `lane: control` from a theprotocol_events source
(the registry's signed webhook), and the proxy's own park requests.

The broker's access list for the client certificate is the first gate, this list the second; neither replaces the
machine's own checks. A dry run connects to nothing and answers what it would publish. The connection is paho-mqtt's
(`pip install 'theprotocol-sdk[proxy-mqtt]'`), on a network thread of its own, which connects again by itself.
"""
from __future__ import annotations

import asyncio
import collections
import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, ClassVar, Deque, Dict, List, Mapping, Optional, Tuple

from ..plugins import Event, Outcome, PluginError, Refused, Retry, Sink
from ..sources.mqtt import PROTOCOLS, tls_context
from ._json import dumps as _dumps

LANES = ("record", "control")
CONTROL_MAX_AGE_MS = 2000           # an instruction's life when neither it nor the spec names one
CONTROL_MAX_AGE_LIMIT_MS = 10000    # the most any instruction is allowed
FUTURE_TOLERANCE_MS = 500           # an instruction stamped later than now by more than this cannot be judged
MIN_INTERVAL_LIMIT_MS = 5000
KEY_PROPERTY = "tp-key"
REMEMBERED_KEYS = 4096              # the keys this run delivered, answered done without a second publication
CONTROL_LOG = 1000
CONTROL_RESULTS = ("published", "waiting", "superseded", "dropped_stale", "dropped_offline", "dropped_unjudgeable",
                   "dropped_repeat", "refused", "dry_run")
REMEMBERED_SOURCES = 4096           # the control instructions taken (published, waiting, dry run), by source

_VAR = re.compile(r"^\{([A-Za-z][A-Za-z0-9_]{0,62})\}$")
_LITERAL_LEVEL = re.compile(r"^[^+#{}\x00/]+$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_FIELD_PATTERN = r"^[A-Za-z_][A-Za-z0-9_]{0,62}$"        # a top-level payload field: key_field, a stamp's fields


def parse_template(template: Any) -> Tuple[Tuple[str, bool], ...]:
    """A topic template's levels, each (literal, False) or (variable name, True); PluginError naming what is wrong.
    A level is a literal or one whole {name}; a template holds no wildcard and does not start with $."""
    if not isinstance(template, str) or not template:
        raise PluginError("mqtt: a topic's template is a non-empty string")
    if template.startswith("$"):
        raise PluginError(f"mqtt: the template {template!r} starts with $, which brokers keep for themselves")
    out: List[Tuple[str, bool]] = []
    seen = set()
    for level in template.split("/"):
        m = _VAR.match(level)
        if m:
            if m.group(1) in seen:
                raise PluginError(f"mqtt: the template {template!r} names {{{m.group(1)}}} twice")
            seen.add(m.group(1))
            out.append((m.group(1), True))
        elif _LITERAL_LEVEL.match(level):
            out.append((level, False))
        else:
            raise PluginError(f"mqtt: in the template {template!r}, the level {level!r} is neither a literal (no +, #, "
                              f"braces or NUL, and not empty) nor one whole {{name}}")
    return tuple(out)


def render(levels: Tuple[Tuple[str, bool], ...], values: Any, *, topic: str) -> str:
    """The topic, every variable bound from `values`; Refused naming a value that is missing or could widen it."""
    if not isinstance(values, Mapping):
        values = {}
    parts = []
    for text, is_var in levels:
        if not is_var:
            parts.append(text)
            continue
        v = values.get(text)
        if isinstance(v, bool) or not isinstance(v, (str, int)):
            raise Refused(f"mqtt: the topic {topic!r} needs vars.{text}, a string or a whole number")
        v = str(v)
        if not v or any(c in v for c in "/+#\x00") or v.startswith("$"):
            raise Refused(f"mqtt: vars.{text} for the topic {topic!r} is empty or holds /, +, #, a NUL or a leading $")
        parts.append(v)
    return "/".join(parts)


def made_at_ms(value: Any) -> Optional[float]:
    """An instruction's made_at as epoch milliseconds: a number (milliseconds) or ISO 8601 text with its offset."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value:
        try:
            at = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if at.tzinfo is None:
            return None
        return at.timestamp() * 1000.0
    return None


@dataclass(frozen=True)
class PubSettings:
    """What a lane connects with."""
    host: str
    port: int
    protocol: str
    client_id: str
    keepalive_s: int
    username: Optional[str] = None
    password: Optional[str] = field(default=None, repr=False)
    tls: Any = None


@dataclass
class _Topic:
    name: str
    levels: Tuple[Tuple[str, bool], ...]
    lane: str
    validator: Any
    min_interval_ms: int
    retain: bool
    stamp: Tuple[str, str] = ("", "")     # (the counter's field, the time's field); "" names none


@dataclass
class _Pending:
    instruction: Dict[str, Any]
    topic: str
    payload: bytes
    made_at: float
    max_age_ms: int
    clock: str
    timer: Any = None


# ── the connection: paho-mqtt ───────────────────────────────────────────────────────

class PahoPublishLink:
    """One lane's connection to its broker, through paho-mqtt, with a clean session: its network loop runs on a thread of
    its own and connects again by itself (1 s, doubling to 30 s). It calls the lane's _link_* methods from that thread."""

    blocking_close = True

    def __init__(self, lane: "_Lane", s: PubSettings):
        try:
            import paho.mqtt.client as mqtt
            from paho.mqtt.enums import CallbackAPIVersion
            from paho.mqtt.packettypes import PacketTypes
            from paho.mqtt.properties import Properties
        except ImportError as exc:
            raise PluginError("mqtt: the mqtt sink needs paho-mqtt: pip install 'theprotocol-sdk[proxy-mqtt]'") from exc
        self._lane, self._s = lane, s
        self._v5 = s.protocol == "5"
        self._Properties, self._PacketTypes = Properties, PacketTypes
        self._ok = mqtt.MQTT_ERR_SUCCESS
        self._client = mqtt.Client(callback_api_version=CallbackAPIVersion.VERSION2, client_id=s.client_id,
                                   clean_session=None if self._v5 else True,
                                   protocol=mqtt.MQTTv5 if self._v5 else mqtt.MQTTv311, reconnect_on_failure=True)
        if s.username:
            self._client.username_pw_set(s.username, s.password)
        if s.tls is not None:
            self._client.tls_set_context(s.tls)
        self._client.reconnect_delay_set(1, 30)
        self._client.on_connect = self._on_connect
        self._client.on_connect_fail = self._on_connect_fail
        self._client.on_disconnect = self._on_disconnect
        self._client.on_publish = self._on_publish
        self._connect_props = None
        if self._v5:
            self._connect_props = Properties(PacketTypes.CONNECT)
            self._connect_props.SessionExpiryInterval = 0

    def open(self) -> None:
        if self._v5:
            self._client.connect_async(self._s.host, self._s.port, self._s.keepalive_s, clean_start=True,
                                       properties=self._connect_props)
        else:
            self._client.connect_async(self._s.host, self._s.port, self._s.keepalive_s)
        self._client.loop_start()

    def close(self) -> None:
        try:
            self._client.disconnect()
        finally:
            self._client.loop_stop()

    def publish(self, topic: str, payload: bytes, *, qos: int, retain: bool,
                user_properties: Optional[Mapping[str, str]] = None, content_type: Optional[str] = None) -> Optional[int]:
        """The packet id of the publication, or None when it could not be handed to the connection."""
        props = None
        if self._v5 and (user_properties or content_type):
            props = self._Properties(self._PacketTypes.PUBLISH)
            if user_properties:
                props.UserProperty = [(str(k), str(v)) for k, v in user_properties.items()]
            if content_type:
                props.ContentType = content_type
        info = self._client.publish(topic, payload, qos=qos, retain=retain, properties=props)
        return int(info.mid) if info.rc == self._ok else None

    # paho's callbacks, on its network thread
    def _on_connect(self, client: Any, userdata: Any, flags: Any, reason_code: Any, properties: Any) -> None:
        if getattr(reason_code, "is_failure", False):
            self._lane._link_refused(f"the broker refused the connection: {reason_code}")
            return
        self._lane._link_connected(False)

    def _on_connect_fail(self, client: Any, userdata: Any) -> None:
        self._lane._link_refused(f"cannot connect to {self._s.host}:{self._s.port}")

    def _on_disconnect(self, client: Any, userdata: Any, flags: Any, reason_code: Any, properties: Any) -> None:
        self._lane._link_lost(str(reason_code))

    def _on_publish(self, client: Any, userdata: Any, mid: int, reason_code: Any, properties: Any) -> None:
        refused = str(reason_code) if getattr(reason_code, "is_failure", False) else None
        self._lane._link_published(int(mid), refused)


class _Lane:
    """One lane's client: connected or not, its PUBACKs, its connects and its last error. The link calls _link_* from
    its own thread (paho) or from the event loop (a test's broker); each hops onto the loop."""

    def __init__(self, sink: "MqttSink", name: str):
        self.sink, self.name = sink, name
        self.link: Any = None
        self.connected = False
        self.connects = 0
        self.last_error: Optional[str] = None
        self.waiters: Dict[int, "asyncio.Future[Optional[str]]"] = {}
        self.up: Optional[asyncio.Event] = None
        self.loop: Optional[asyncio.AbstractEventLoop] = None

    def _soon(self, fn: Callable[..., Any], *args: Any) -> None:
        loop = self.loop
        if loop is None or loop.is_closed():
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            loop.call_soon(fn, *args)
        else:
            loop.call_soon_threadsafe(fn, *args)

    def _link_connected(self, session_present: bool = False) -> None:
        self._soon(self._connected)

    def _link_lost(self, why: str) -> None:
        self._soon(self._lost, why)

    def _link_refused(self, why: str) -> None:
        self._soon(self._lost, why)

    def _link_published(self, mid: int, refused: Optional[str] = None) -> None:
        self._soon(self._published, mid, refused)

    def _connected(self) -> None:
        self.connected = True
        self.connects += 1
        self.last_error = None
        if self.up is not None:
            self.up.set()
        self.sink._lane_up(self)

    def _lost(self, why: str) -> None:
        self.connected = False
        self.last_error = why
        if self.up is not None:
            self.up.clear()

    def _published(self, mid: int, refused: Optional[str]) -> None:
        fut = self.waiters.pop(mid, None)
        if fut is not None and not fut.done():
            fut.set_result(refused)

    def status(self) -> Dict[str, Any]:
        return {"connected": self.connected, "connects": self.connects, "last_error": self.last_error}


# ── the sink ────────────────────────────────────────────────────────────

class MqttSink(Sink):
    """TheProtocol's events published to an MQTT broker, on a closed list of topics: a durable record lane and a
    control lane that never queues."""

    name = "mqtt"
    description = ("Publish to an MQTT broker on a closed list of topic templates with pinned JSON Schemas: a record "
                   "lane done at PUBACK, and a control lane that never queues (newest wins, an age limit)")
    config_schema: Mapping[str, Any] = {
        "type": "object",
        "required": ["host", "client_id", "topics"],
        "additionalProperties": False,
        "properties": {
            "host": {"type": "string", "minLength": 1, "description": "The broker's host name or address."},
            "port": {"type": "integer", "minimum": 1, "maximum": 65535,
                     "description": "Default 8883 with tls, 1883 without."},
            "protocol": {"enum": [*PROTOCOLS, 5], "default": "5",
                         "description": "5 (the default) or 3.1.1, which carries no user property: name key_field."},
            "client_id": {"type": "string", "minLength": 1,
                          "description": "The record lane's client; the control lane connects as <client_id>-control."},
            "username": {"type": "string", "minLength": 1},
            "password": {"type": "string", "x-secret": True},
            "tls": {"type": "object", "additionalProperties": False, "properties": {
                "ca_file": {"type": "string", "minLength": 1},
                "cert_file": {"type": "string", "minLength": 1},
                "private_key": {"type": "string", "x-secret": True},
                "key_password": {"type": "string", "x-secret": True}}},
            "keepalive_s": {"type": "integer", "minimum": 5, "maximum": 65535, "default": 60},
            "topics": {"type": "object", "minProperties": 1,
                       "propertyNames": {"pattern": r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$"},
                       "additionalProperties": {
                           "type": "object", "required": ["template", "schema_file", "schema_sha256"],
                           "additionalProperties": False,
                           "properties": {
                               "template": {"type": "string", "minLength": 1},
                               "lane": {"enum": list(LANES), "default": "record"},
                               "schema_file": {"type": "string", "minLength": 1},
                               "schema_sha256": {"type": "string", "pattern": r"^[0-9a-f]{64}$"},
                               "min_interval_ms": {"type": "integer", "minimum": 0, "maximum": MIN_INTERVAL_LIMIT_MS},
                               "retain": {"type": "boolean"},
                               "stamp": {"type": "object", "additionalProperties": False, "minProperties": 1,
                                         "properties": {"counter": {"type": "string", "pattern": _FIELD_PATTERN},
                                                        "time": {"type": "string", "pattern": _FIELD_PATTERN}}}}},
                       "description": "The closed list: name -> {template, lane, schema_file, schema_sha256, "
                                      "min_interval_ms, retain, stamp}."},
            "key_property": {"type": "string", "minLength": 1, "default": KEY_PROPERTY,
                             "description": "MQTT 5: the user property the record's key rides in."},
            "key_field": {"type": "string", "pattern": r"^[A-Za-z_][A-Za-z0-9_]{0,62}$",
                          "description": "A top-level payload field the record's key is written into (the topic's "
                                         "schema must allow it); required on MQTT 3.1.1."},
            "puback_timeout_s": {"type": "number", "exclusiveMinimum": 0, "maximum": 300, "default": 30},
            "connect_timeout_s": {"type": "number", "exclusiveMinimum": 0, "maximum": 120, "default": 10,
                                  "description": "How long the first delivery waits for the first connection."},
            "control": {"type": "object", "additionalProperties": False, "properties": {
                "max_age_ms": {"type": "integer", "minimum": 1, "maximum": CONTROL_MAX_AGE_LIMIT_MS,
                               "default": CONTROL_MAX_AGE_MS}}},
        },
    }

    # The connection: (lane, PubSettings) -> a link with open(), close() and publish(topic, payload, qos=, retain=,
    # user_properties=, content_type=) -> packet id or None, which calls the lane's _link_* methods. Tests give a broker
    # of their own.
    link_factory: ClassVar[Callable[..., Any]] = staticmethod(PahoPublishLink)

    def __init__(self, config: Mapping[str, Any], ctx: Any) -> None:
        super().__init__(config, ctx)
        c = self.config
        self._host = str(c.get("host") or "").strip()
        if not self._host:
            raise PluginError("mqtt: host names the broker")
        self._client_id = str(c.get("client_id") or "")
        if not self._client_id:
            raise PluginError("mqtt: client_id names the record lane's client (the control lane is <client_id>-control)")
        protocol = c.get("protocol", "5")
        if protocol == 5 and not isinstance(protocol, bool):
            protocol = "5"
        self._protocol = str(protocol)
        if self._protocol not in PROTOCOLS:
            raise PluginError(f"mqtt: protocol is one of {', '.join(PROTOCOLS)}, not {self._protocol!r}")
        self._v5 = self._protocol == "5"
        self._key_property = str(c.get("key_property") or KEY_PROPERTY)
        self._key_field = str(c.get("key_field") or "")
        if not self._v5 and not self._key_field:
            raise PluginError("mqtt: MQTT 3.1.1 carries no user property, so the record's key needs a payload field: "
                              "name key_field (and allow it in each record topic's schema), or set protocol \"5\"")
        tls = c.get("tls")
        if tls is not None and not isinstance(tls, Mapping):
            raise PluginError("mqtt: tls is a mapping (ca_file, cert_file, private_key, key_password)")
        self._tls: Optional[Dict[str, Any]] = dict(tls) if tls is not None else None
        if self._tls is not None and bool(self._tls.get("cert_file")) != bool(self._tls.get("private_key")):
            raise PluginError("mqtt: a client certificate is tls.cert_file with its tls.private_key (a reference)")
        self._port = int(c.get("port") or (8883 if self._tls is not None else 1883))
        if c.get("password") and not c.get("username"):
            raise PluginError("mqtt: a password needs its username (MQTT sends no password alone)")
        self._keepalive = int(c.get("keepalive_s") or 60)
        self._puback_timeout = float(c.get("puback_timeout_s") or 30)
        self._connect_timeout = float(c.get("connect_timeout_s") or 10)
        control = c.get("control") or {}
        self._max_age_ms = int(control.get("max_age_ms") or CONTROL_MAX_AGE_MS)
        if not 1 <= self._max_age_ms <= CONTROL_MAX_AGE_LIMIT_MS:
            raise PluginError(f"mqtt: control.max_age_ms is from 1 to {CONTROL_MAX_AGE_LIMIT_MS}")
        topics = c.get("topics")
        if not isinstance(topics, Mapping) or not topics:
            raise PluginError("mqtt: topics names at least one topic: name -> {template, schema_file, schema_sha256}")
        base = getattr(ctx, "base_dir", None)
        self._topics: Dict[str, _Topic] = {}
        for name, t in topics.items():
            if not isinstance(t, Mapping):
                raise PluginError(f"mqtt: topics.{name} is a mapping")
            levels = parse_template(t.get("template"))
            lane = str(t.get("lane") or "record")
            if lane not in LANES:
                raise PluginError(f"mqtt: topics.{name}.lane is record or control, not {lane!r}")
            retain = bool(t.get("retain", False))
            if lane == "control" and retain:
                raise PluginError(f"mqtt: topics.{name} is a control topic, and a control topic is never retained (a "
                                  f"retained instruction is delivered again to every client that subscribes later)")
            interval = int(t.get("min_interval_ms") or 0)
            if not 0 <= interval <= MIN_INTERVAL_LIMIT_MS:
                raise PluginError(f"mqtt: topics.{name}.min_interval_ms is from 0 to {MIN_INTERVAL_LIMIT_MS}")
            stamp = t.get("stamp")
            if stamp is not None and (not isinstance(stamp, Mapping) or not stamp
                                      or not set(stamp) <= {"counter", "time"}
                                      or not all(isinstance(v, str) and re.match(_FIELD_PATTERN, v)
                                                 for v in stamp.values())
                                      or len(set(stamp.values())) != len(stamp)):
                raise PluginError(f"mqtt: topics.{name}.stamp is {{counter, time}}, each a distinct top-level field name")
            fields = (str((stamp or {}).get("counter") or ""), str((stamp or {}).get("time") or ""))
            if self._key_field and self._key_field in fields:
                raise PluginError(f"mqtt: topics.{name}.stamp names key_field {self._key_field!r}, which carries the key")
            self._topics[str(name)] = _Topic(str(name), levels, lane, self._validator(str(name), t, base), interval,
                                             retain, fields)
        self._dry = bool(getattr(ctx, "dry_run", False))
        # run time
        self._record = _Lane(self, "record")
        self._control = _Lane(self, "control")
        self._started = False
        self._closing = False
        self._sent: "collections.OrderedDict[str, str]" = collections.OrderedDict()
        self._last_pub: Dict[str, float] = {}
        self._counters: Dict[str, int] = {}     # the stamp's counter, per rendered topic, for this run
        self._slots: Dict[str, _Pending] = {}
        self._taken: "collections.OrderedDict[str, None]" = collections.OrderedDict()
        self.control_log: Deque[Dict[str, Any]] = collections.deque(maxlen=CONTROL_LOG)
        # the runtime's hook for each control result (its counters and its evidence); none in a bare sink
        self.on_control: Optional[Callable[[Dict[str, Any]], None]] = None
        # the runtime's hook for each time the control lane connects (the park loop asks again then); none in a bare sink
        self.on_control_up: Optional[Callable[[], None]] = None

    @staticmethod
    def _validator(name: str, t: Mapping[str, Any], base: Any) -> Any:
        path = Path(str(t.get("schema_file")))
        if not path.is_absolute() and base is not None:
            path = Path(base) / path
        try:
            raw = path.read_bytes()
        except OSError as e:
            raise PluginError(f"mqtt: topics.{name}.schema_file {str(path)!r} cannot be read: {e.strerror or e}") from None
        want = str(t.get("schema_sha256") or "")
        if not _SHA256.match(want):
            raise PluginError(f"mqtt: topics.{name}.schema_sha256 is the schema file's SHA-256, 64 lower-case hex")
        got = hashlib.sha256(raw).hexdigest()
        if got != want:
            raise PluginError(f"mqtt: topics.{name}.schema_file {str(path)!r} is not the pinned schema (its SHA-256 is "
                              f"{got[:16]}..., the spec pins {want[:16]}...)")
        try:
            schema = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as e:
            raise PluginError(f"mqtt: topics.{name}.schema_file is not JSON: {e}") from None
        try:
            from jsonschema import validators
        except ImportError as exc:  # pragma: no cover - the proxy extra brings it
            raise PluginError("mqtt: the mqtt sink checks payloads with jsonschema: pip install "
                              "'theprotocol-sdk[proxy-mqtt]'") from exc
        if not isinstance(schema, Mapping):
            raise PluginError(f"mqtt: topics.{name}.schema_file holds no JSON Schema object")
        cls = validators.validator_for(schema)
        try:
            cls.check_schema(schema)
        except Exception as e:  # noqa: BLE001 - jsonschema's SchemaError, named
            raise PluginError(f"mqtt: topics.{name}.schema_file is not a valid JSON Schema: "
                              f"{getattr(e, 'message', e)}") from None
        return cls(schema)

    # ── what the core calls ───────────────────────────────────────────────────────�

    @property
    def status(self) -> Dict[str, Any]:
        """Each lane's connection (connected, connects, the last loss or refusal) and the control instructions waiting."""
        return {"record": self._record.status(), "control": self._control.status(), "control_waiting": len(self._slots)}

    def control_topics(self) -> List[str]:
        """The names of the topics on this sink's control lane."""
        return sorted(n for n, t in self._topics.items() if t.lane == "control")

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        if self._dry:
            return                      # a dry run publishes nothing, so it connects to nothing
        loop = asyncio.get_running_loop()
        password = self.ctx.secret(self.config["password"]) if self.config.get("password") else None
        tls_ctx = None
        if self._tls is not None:
            t = self._tls
            tls_ctx = tls_context(ca_file=t.get("ca_file"), cert_file=t.get("cert_file"),
                                  private_key=self.ctx.secret(t["private_key"]) if t.get("private_key") else None,
                                  key_password=self.ctx.secret(t["key_password"]) if t.get("key_password") else None)
        for lane, client_id in ((self._record, self._client_id), (self._control, f"{self._client_id}-control")):
            if lane is self._control and not self.control_topics():
                continue                # no control topic: no control client
            lane.loop = loop
            lane.up = asyncio.Event()
            settings = PubSettings(host=self._host, port=self._port, protocol=self._protocol, client_id=client_id,
                                   keepalive_s=self._keepalive, username=self.config.get("username") or None,
                                   password=password, tls=tls_ctx)
            lane.link = self.link_factory(lane, settings)
            lane.link.open()

    async def stop(self) -> None:
        self._closing = True
        for slot in list(self._slots):
            self._drop(slot, "dropped_offline", "the proxy stopped with the instruction in its slot")
        for lane in (self._record, self._control):
            link, lane.link = lane.link, None
            lane.connected = False
            if link is not None:
                if getattr(link, "blocking_close", True):
                    await asyncio.get_running_loop().run_in_executor(None, link.close)
                else:
                    link.close()
            for fut in lane.waiters.values():
                if not fut.done():
                    fut.cancel()
            lane.waiters.clear()

    # ── the record lane ───────────────────────────────────────────────────────�

    def _publication(self, data: Mapping[str, Any], *, lane: str) -> Tuple[_Topic, str, Dict[str, Any]]:
        """(the topic, the topic name rendered, the payload) a mapped record names; Refused naming what is wrong."""
        name = data.get("topic")
        t = self._topics.get(name) if isinstance(name, str) else None
        if t is None:
            raise Refused(f"mqtt: topic {name!r} is not on this sink's list ({', '.join(sorted(self._topics))})")
        if t.lane != lane:
            raise Refused(f"mqtt: the topic {name!r} is on the {t.lane} lane, not the {lane} lane")
        topic = render(t.levels, data.get("vars"), topic=t.name)
        payload = data.get("payload")
        if not isinstance(payload, Mapping):
            raise Refused(f"mqtt: the payload for {name!r} is a JSON object")
        return t, topic, dict(payload)

    def _stamp(self, t: _Topic, topic: str, payload: Dict[str, Any]) -> None:
        """Fill the topic's stamp fields: the counter (the next one of the rendered topic in this run; _sent_one moves it
        on once a message is handed to the broker) and the time."""
        counter, when = t.stamp
        if counter:
            payload[counter] = self._counters.setdefault(topic, 0)
        if when:
            now = datetime.now(timezone.utc)
            payload[when] = now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"

    def _sent_one(self, topic: str) -> None:
        if topic in self._counters:
            self._counters[topic] += 1

    @staticmethod
    def _check(t: _Topic, payload: Mapping[str, Any]) -> None:
        try:
            doc = json.loads(_dumps(payload))
        except (TypeError, ValueError) as e:
            raise Refused(f"mqtt: the payload for {t.name!r} has no JSON form: {e}") from None
        errors = sorted(t.validator.iter_errors(doc), key=lambda e: list(e.absolute_path))
        if errors:
            first = errors[0]
            where = "$" + "".join(f"[{p!r}]" if isinstance(p, int) else f".{p}" for p in first.absolute_path)
            raise Refused(f"mqtt: the payload for {t.name!r} does not keep its pinned schema at {where}: "
                          f"{str(first.message)[:200]}" + (f" (and {len(errors) - 1} more)" if len(errors) > 1 else ""))

    async def deliver(self, event: Event, *, key: str, dry_run: bool) -> Outcome:
        t, topic, payload = self._publication(event.data, lane="record")
        if self._key_field:
            payload[self._key_field] = key
        self._stamp(t, topic, payload)
        self._check(t, payload)
        body = _dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        if dry_run:
            return Outcome.dry(f"would publish to {topic} at QoS 1", topic=topic, payload=payload, qos=1,
                               retain=t.retain, key=key)
        if key in self._sent:
            self._sent.move_to_end(key)
            return Outcome.done(reference=self._sent[key], detail="published by this run before", topic=topic)
        if not self._started:
            await self.start()
        lane = self._record
        if not lane.connected:
            if lane.connects == 0 and lane.up is not None:
                try:
                    await asyncio.wait_for(lane.up.wait(), timeout=self._connect_timeout)
                except asyncio.TimeoutError:
                    pass
            if not lane.connected:
                raise Retry(f"mqtt: not connected to {self._host}:{self._port}"
                            + (f" ({lane.last_error})" if lane.last_error else ""))
        if t.min_interval_ms:
            last = self._last_pub.get(topic)
            if last is not None:
                wait = t.min_interval_ms / 1000.0 - (time.monotonic() - last)
                if wait > 0:
                    await asyncio.sleep(wait)
        props = {self._key_property: key} if self._v5 else None
        if t.stamp != ("", ""):
            self._stamp(t, topic, payload)        # the counter and the time it goes with (no await since: no other)
            body = _dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        mid = lane.link.publish(topic, body, qos=1, retain=t.retain, user_properties=props,
                                content_type="application/json" if self._v5 else None)
        if mid is None:
            raise Retry(f"mqtt: the connection to {self._host}:{self._port} took no publication (it is going down)")
        self._sent_one(topic)
        self._last_pub[topic] = time.monotonic()
        fut: "asyncio.Future[Optional[str]]" = asyncio.get_running_loop().create_future()
        lane.waiters[mid] = fut
        try:
            refused = await asyncio.wait_for(fut, timeout=self._puback_timeout)
        except asyncio.TimeoutError:
            lane.waiters.pop(mid, None)
            raise Retry(f"mqtt: no PUBACK for {topic} within {self._puback_timeout:g} s") from None
        if refused is not None:
            raise Refused(f"mqtt: the broker refused the publication on {topic}: {refused}")
        reference = f"{topic}#{mid}"
        self._sent[key] = reference
        while len(self._sent) > REMEMBERED_KEYS:
            self._sent.popitem(last=False)
        return Outcome.done(reference=reference, detail="published, PUBACK", topic=topic)

    # ── the control lane ───────────────────────────────────────────────────────

    def _offset_ms(self) -> Optional[float]:
        """The registry's clock minus the proxy's, in milliseconds, as the runtime measured it (None before it has)."""
        fn = getattr(self.ctx, "clock_offset_ms", None)
        try:
            value = fn() if callable(fn) else fn
        except Exception:  # noqa: BLE001 - an offset that cannot be read is an offset not known
            return None
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    def _age_ms(self, made_at: float, clock: str) -> Optional[float]:
        now = time.time() * 1000.0
        if clock == "registry":
            offset = self._offset_ms()
            if offset is None:
                return None
            now += offset
        return now - made_at

    def _record_result(self, result: Dict[str, Any]) -> Dict[str, Any]:
        self.control_log.append(result)
        hook = self.on_control
        if hook is not None:
            try:
                hook(dict(result))
            except Exception:  # noqa: BLE001 - a hook must never change what the lane did
                pass
        return result

    def _result(self, outcome: str, inst: Mapping[str, Any], *, topic: Optional[str] = None,
                age_ms: Optional[float] = None, detail: str = "") -> Dict[str, Any]:
        return self._record_result({"result": outcome, "topic": topic, "topic_name": inst.get("topic"),
                                    "source": inst.get("source"), "park": bool(inst.get("park")),
                                    "age_ms": None if age_ms is None else round(age_ms, 1), "detail": detail})

    def check_control(self, instruction: Mapping[str, Any]) -> Optional[str]:
        """What is wrong with a control instruction's topic, vars and payload, or None, without sending anything: the
        runtime checks its park request so when the proxy starts (V0683 83-PH), not when park is first required."""
        try:
            t, topic, payload = self._publication(dict(instruction or {}), lane="control")
            self._stamp(t, topic, payload)
            self._check(t, payload)
        except Refused as e:
            return e.detail
        return None

    async def control(self, instruction: Mapping[str, Any]) -> Dict[str, Any]:
        """Hand an instruction to the control lane: {topic, vars, payload, made_at, max_age_ms?, clock: local|registry,
        source, park?}. It is published now, waits in its topic's slot (the newest winning) while the lane is down and
        it is fresh, or is dropped; the answer and every later fate go to control_log and the runtime's hook."""
        inst = dict(instruction or {})
        try:
            t, topic, payload = self._publication(inst, lane="control")
            self._stamp(t, topic, payload)
            self._check(t, payload)
        except Refused as e:
            return self._result("refused", inst, detail=e.detail)
        made = made_at_ms(inst.get("made_at"))
        if made is None:
            return self._result("refused", inst, topic=topic, detail="made_at is epoch milliseconds or ISO 8601 with "
                                                                     "its offset")
        asked = inst.get("max_age_ms")
        if asked is None:
            max_age = self._max_age_ms
        elif isinstance(asked, int) and not isinstance(asked, bool) and 1 <= asked <= CONTROL_MAX_AGE_LIMIT_MS:
            max_age = asked
        else:
            return self._result("refused", inst, topic=topic,
                                detail=f"max_age_ms is a whole number from 1 to {CONTROL_MAX_AGE_LIMIT_MS}")
        clock = str(inst.get("clock") or "local")
        if clock not in ("local", "registry"):
            return self._result("refused", inst, topic=topic, detail="clock is local or registry")
        source = inst.get("source")
        if isinstance(source, str) and source in self._taken:
            return self._result("dropped_repeat", inst, topic=topic,
                                detail="this source's instruction was taken before: it is not sent twice")
        age = self._age_ms(made, clock)
        if age is None:
            return self._result("dropped_unjudgeable", inst, topic=topic,
                                detail="made on the registry's clock, and the proxy does not know its offset from it yet")
        if age < -FUTURE_TOLERANCE_MS:
            return self._result("dropped_unjudgeable", inst, topic=topic, age_ms=age,
                                detail="stamped later than now: the two clocks disagree")
        if age > max_age:
            return self._result("dropped_stale", inst, topic=topic, age_ms=age,
                                detail=f"older than its {max_age} ms when it came")
        if isinstance(source, str) and source:
            self._taken[source] = None
            while len(self._taken) > REMEMBERED_SOURCES:
                self._taken.popitem(last=False)
        if self._dry:
            return self._result("dry_run", inst, topic=topic, age_ms=age, detail=f"would publish to {topic} at QoS 0")
        if not self._started:
            await self.start()
        body = _dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        held = self._slots.get(topic)
        if held is not None:
            if held.made_at > made:
                return self._result("superseded", inst, topic=topic, age_ms=age,
                                    detail="a newer instruction holds this topic's slot")
            self._drop(topic, "superseded", "a newer instruction took this topic's slot")
        pending = _Pending(inst, topic, body, made, max_age, clock)
        self._slots[topic] = pending
        if self._control.connected and self._publish_pending(topic):
            return self.control_log[-1]
        loop = asyncio.get_running_loop()
        pending.timer = loop.call_later(max(0.0, (max_age - age) / 1000.0), self._expire, topic, pending)
        return self._result("waiting", inst, topic=topic, age_ms=age,
                            detail="the control lane is down: published if it is back before the instruction ages out")

    def _publish_pending(self, topic: str) -> bool:
        """Publish the instruction in the slot if it is still fresh (dropped_offline when it is not); False when the
        connection took no publication (the slot keeps it)."""
        p = self._slots.get(topic)
        if p is None:
            return True
        age = self._age_ms(p.made_at, p.clock)
        if age is None or age > p.max_age_ms:
            self._drop(topic, "dropped_offline", "it aged out in its slot while the control lane was down")
            return True
        link = self._control.link
        mid = link.publish(topic, p.payload, qos=0, retain=False) if link is not None else None
        if mid is None:
            return False
        self._sent_one(topic)
        if p.timer is not None:
            p.timer.cancel()
        self._slots.pop(topic, None)
        self._result("published", p.instruction, topic=topic, age_ms=age, detail="QoS 0, not retained")
        return True

    def _drop(self, topic: str, outcome: str, detail: str) -> None:
        p = self._slots.pop(topic, None)
        if p is None:
            return
        if p.timer is not None:
            p.timer.cancel()
        self._result(outcome, p.instruction, topic=topic, age_ms=self._age_ms(p.made_at, p.clock), detail=detail)

    def _expire(self, topic: str, pending: _Pending) -> None:
        if self._slots.get(topic) is pending:
            self._drop(topic, "dropped_offline", "it aged out in its slot while the control lane was down")

    def _lane_up(self, lane: _Lane) -> None:
        if lane is self._control and not self._closing:
            for topic in list(self._slots):
                self._publish_pending(topic)
            hook = self.on_control_up
            if hook is not None:
                try:
                    hook()
                except Exception:  # noqa: BLE001 - a hook must never change what the lane did
                    pass

    def control_connected(self) -> bool:
        """Whether the control lane's client is connected now (never in a dry run, which connects to nothing)."""
        return bool(self._control.connected)
