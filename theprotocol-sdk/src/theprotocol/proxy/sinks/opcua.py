"""The OPC UA sink: the park request to a machine, and nothing else.

    sinks:
      press_park:
        type: opcua
        config:
          endpoint: opc.tcp://press1.plant.local:4840/press
          security: {policy: Basic256Sha256, certificate_file: ..., private_key: file:..., server_certificates: [...]}
          user: {username: tp-park, password: env:PRESS_PARK_PASSWORD}
          park:
            write: {node: "nsu=urn:plant:press;s=Press1.ParkRequest", value: true}      # one node written ...
            # call: {object: "nsu=urn:plant:press;s=Press1", method: "nsu=urn:plant:press;s=Press1.Park", args: ["{park_id}"]}
          control: {max_age_ms: 2000}

    service:
      park: {sink: press_park, topic: park, payload: {park_id: "{park_id}"}, machine: {source: press, ...}}

THIS IS NO CONTROL LOOP AND NO SAFETY FUNCTION. What the sink sends is an ADVISORY request to park: one node written, or
one method called, that the recipe names. The machine's own controller decides whether to park; it may refuse, and it
never waits for this request. The sink writes nothing else: `deliver` refuses every record, a recipe has no setting that
names a second node, and the node, the object and the method are checked against the deny list (safety controllers, motion
set points) when the spec is checked and again against what the server says they are when the session opens: its browse name,
its type and EVERY node above it. A park request is a flag, a code or a text and never a number a drive follows: the node
written may not name a speed, a velocity, a feed rate, a torque, a force or a rpm (German: Drehzahl, Geschwindigkeit, Vorschub,
Drehmoment; a feed hold, FeedHoldRequest or VorschubHalt, is a request and passes), and a node the server calls a Float or a Double is refused. What could not be read (a parent, the type, the data
type: an account without the right to browse) is not "clear": no park request is sent until it was read, and the message
names what is missing.

THE CONTROL LANE, as the MQTT sink's: an instruction is never queued behind another. One slot, the newest wins, an age
limit (`control.max_age_ms`, default 2000, at most 10000): an instruction older than that when it comes is dropped as
stale, and one that waits for a session that is down is dropped when it ages out. The same park request is taken once.
A write that fails is `failed` and is not sent again by this sink: the park loop asks again with a new request.

The session is signed and encrypted, the server's certificate is pinned, the user is never anonymous (opcua/guard.py), and
our key is a handle (opcua/keys.py). The OPC UA library is asyncua, an optional package: `pip install
'theprotocol-sdk[proxy-opcua]'`.
"""
from __future__ import annotations

import asyncio
import collections
import re
import time
from typing import Any, Callable, ClassVar, Deque, Dict, List, Mapping, Optional

from ..opcua import guard, schema
from ..opcua.link import AsyncuaLink, LinkError, LinkSettings, load_asyncua
from ..plugins import Event, Outcome, PluginError, Refused, Sink
from .mqtt import (CONTROL_LOG, CONTROL_MAX_AGE_LIMIT_MS, CONTROL_MAX_AGE_MS, FUTURE_TOLERANCE_MS, REMEMBERED_SOURCES,
                   made_at_ms)

TOPIC = "park"                          # the one control topic this sink has
PARK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")
PLACEHOLDER = "{park_id}"
RECONNECT_MIN_S = 1.0
RECONNECT_MAX_S = 30.0
_SCALAR = (str, int, float, bool)


class OpcUaSink(Sink):
    """The park request to a machine over a signed and encrypted OPC UA session: one node written or one method called."""

    name = "opcua"
    description = ("The park request to a machine over a signed and encrypted OPC UA session: one node the recipe names "
                   "is written, or one method it names is called, on a control lane that never queues (newest wins, an "
                   "age limit); nothing else is ever written")
    config_schema: Mapping[str, Any] = {
        "type": "object",
        "required": ["endpoint", "security", "user", "park"],
        "additionalProperties": False,
        "properties": {
            **schema.connection_properties(),
            "park": {"type": "object", "additionalProperties": False, "minProperties": 1, "maxProperties": 1, "properties": {
                "write": {"type": "object", "required": ["node", "value"], "additionalProperties": False, "properties": {
                    "node": {"type": "string", "minLength": 1},
                    "value": {"type": ["string", "number", "boolean"],
                              "description": "What is written; the text {park_id} is the request's own id."}}},
                "call": {"type": "object", "required": ["object", "method"], "additionalProperties": False, "properties": {
                    "object": {"type": "string", "minLength": 1},
                    "method": {"type": "string", "minLength": 1},
                    "args": {"type": "array", "maxItems": 8, "items": {"type": ["string", "number", "boolean"]},
                             "description": "The method's arguments; the text {park_id} is the request's own id."}}}},
                     "description": "What a park request does: write one node, or call one method (exactly one of the two)."},
            "check_every_s": {"type": "number", "minimum": 0.05, "maximum": 300, "default": 5},
            "control": {"type": "object", "additionalProperties": False, "properties": {
                "max_age_ms": {"type": "integer", "minimum": 1, "maximum": CONTROL_MAX_AGE_LIMIT_MS,
                               "default": CONTROL_MAX_AGE_MS}}},
        },
    }

    # The connection: (LinkSettings, logger) -> a link (opcua/link.py). Tests give a machine of their own.
    link_factory: ClassVar[Callable[..., Any]] = staticmethod(AsyncuaLink)
    reconnect_min_s: ClassVar[float] = RECONNECT_MIN_S       # tests make these short
    reconnect_max_s: ClassVar[float] = RECONNECT_MAX_S

    @classmethod
    def check_config(cls, cfg: Mapping[str, Any]) -> List[str]:
        out = schema.connection_problems(cfg)
        site, bad = guard.compile_site_deny(cfg.get("deny"))
        out.extend(bad)
        park = cfg.get("park")
        if not isinstance(park, Mapping) or len(park) != 1 or not (set(park) <= {"write", "call"}):
            out.append("park: exactly one of write {node, value} or call {object, method, args}: a park request is one "
                       "node written or one method called, and the sink writes nothing else")
            return out
        if "write" in park:
            w = park["write"]
            if not isinstance(w, Mapping) or set(w) != {"node", "value"} or not isinstance(w["value"], _SCALAR):
                out.append("park.write: {node, value}: the one node and what is written to it (a text, a number or true/false), "
                           "and nothing more")
            out.extend(guard.write_target_problems(w, "park.write", site))
        else:
            c = park["call"]
            if not isinstance(c, Mapping) or not {"object", "method"} <= set(c) or set(c) - {"object", "method", "args"}:
                out.append("park.call: {object, method, args?}: the one method and its arguments, and nothing more")
            out.extend(guard.write_target_problems(c, "park.call", site))
            for i, a in enumerate((c.get("args") if isinstance(c, Mapping) else None) or []):
                if not isinstance(a, _SCALAR):
                    out.append(f"park.call.args[{i}]: a text, a number or true/false")
        return out

    def __init__(self, config: Mapping[str, Any], ctx: Any) -> None:
        super().__init__(config, ctx)
        c = self.config
        problems = self.check_config(c)
        if problems:
            raise PluginError("opcua: " + "; ".join(problems))
        self._site, _ = guard.compile_site_deny(c.get("deny"))
        park = c["park"]
        self._write = park.get("write")
        self._call = park.get("call")
        self._targets: Dict[str, guard.NodeRef] = {}
        if self._write:
            self._targets["node"] = guard.parse_node(self._write["node"])
        else:
            self._targets["object"] = guard.parse_node(self._call["object"])
            self._targets["method"] = guard.parse_node(self._call["method"])
        self._max_age_ms = int((c.get("control") or {}).get("max_age_ms") or CONTROL_MAX_AGE_MS)
        self._check_every = float(c.get("check_every_s") or 5)
        self._dry = bool(getattr(ctx, "dry_run", False))
        # run time
        self._started = False
        self._closing = False
        self._task: Optional["asyncio.Task[None]"] = None
        self._link: Any = None
        self._connected = False
        self._connects = 0
        self._last_error: Optional[str] = None
        self._target_denied: Optional[str] = None       # what the server said the target is, when it is on the deny list
        self._target_unread: Optional[str] = None       # what could not be read about the target yet (a right the account lacks)
        self._wait_s = self.reconnect_min_s             # the pause before the next session: set back once a session stands
        self._slot: Optional[_Pending] = None
        self._taken: "collections.OrderedDict[str, None]" = collections.OrderedDict()
        self._sent = 0
        self.control_log: Deque[Dict[str, Any]] = collections.deque(maxlen=CONTROL_LOG)
        # the runtime's hooks (its counters, its evidence, the park loop's next ask); none in a bare sink
        self.on_control: Optional[Callable[[Dict[str, Any]], None]] = None
        self.on_control_up: Optional[Callable[[], None]] = None

    # ── what the core calls ────────────────────────────────────────────────────

    @property
    def status(self) -> Dict[str, Any]:
        return {"connected": self._connected, "connects": self._connects, "last_error": self._last_error,
                "control_waiting": 0 if self._slot is None else 1, "park_requests_sent": self._sent,
                "target_denied": self._target_denied, "target_unread": self._target_unread}

    def control_topics(self) -> List[str]:
        return [TOPIC]

    def control_connected(self) -> bool:
        return bool(self._connected)

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        if self._dry:
            return                                   # a dry run writes nothing, so it connects to nothing
        if self.link_factory is AsyncuaLink:
            load_asyncua()
        from ..opcua import keys
        sec = self.config["security"]
        try:
            client_cert = keys.read_certificate(sec["certificate_file"])
            keys.check_certificate(client_cert, "security.certificate_file")
            uris = keys.application_uris(client_cert)
            uri = self.config.get("application_uri") or (uris[0] if uris else "")
            if not uri or uri not in uris:
                raise keys.KeyRefused("security.certificate_file: the certificate carries no application URI"
                                      if not uris else f"application_uri {uri!r} is not in the client certificate ({', '.join(uris)})")
            password = self.ctx.secret(sec["key_password"]) if sec.get("key_password") else None
            key = keys.load_key(sec["private_key"], password, client_cert, sec["policy"])
        except keys.KeyRefused as e:
            raise PluginError(f"opcua: {e}") from None
        user = self.config["user"]
        self._settings = LinkSettings(
            endpoint=self.config["endpoint"], application_uri=uri, policy=sec["policy"], certificate_file=sec["certificate_file"],
            server_certificates=tuple(sec["server_certificates"]), key=key,
            username=user.get("username"), password=self.ctx.secret(user["password"]) if user.get("password") else None,
            user_certificate=bool(user.get("certificate")), timeout_s=float(self.config.get("timeout_s") or 10))
        self._task = asyncio.ensure_future(self._supervise())

    async def stop(self) -> None:
        self._closing = True
        if self._slot is not None:
            self._drop("dropped_offline", "the proxy stopped with the instruction in its slot")
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        await self._drop_link()

    async def deliver(self, event: Event, *, key: str, dry_run: bool) -> Outcome:
        raise Refused("opcua: this sink writes a park request and nothing else, on its control lane; a record is never "
                      "written to a machine")

    # ── the control lane ────────────────────────────────────────────────────────

    def _record_result(self, result: Dict[str, Any]) -> Dict[str, Any]:
        self.control_log.append(result)
        hook = self.on_control
        if hook is not None:
            try:
                hook(dict(result))
            except Exception:  # noqa: BLE001 - a hook must never change what the lane did
                pass
        return result

    def _result(self, outcome: str, inst: Mapping[str, Any], *, age_ms: Optional[float] = None, detail: str = "") -> Dict[str, Any]:
        return self._record_result({"result": outcome, "topic": TOPIC, "topic_name": inst.get("topic"),
                                    "source": inst.get("source"), "park": bool(inst.get("park")),
                                    "age_ms": None if age_ms is None else round(age_ms, 1), "detail": detail})

    def _offset_ms(self) -> Optional[float]:
        fn = getattr(self.ctx, "clock_offset_ms", None)
        try:
            value = fn() if callable(fn) else fn
        except Exception:  # noqa: BLE001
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

    def check_control(self, instruction: Mapping[str, Any]) -> Optional[str]:
        """What is wrong with a control instruction, or None, without sending anything (the runtime asks at start)."""
        inst = dict(instruction or {})
        if inst.get("topic") != TOPIC:
            return f"opcua: the control topic is {TOPIC!r}, not {inst.get('topic')!r}: this sink has no other"
        if inst.get("vars"):
            return "opcua: a park request has no vars"
        payload = inst.get("payload")
        if not isinstance(payload, Mapping):
            return "opcua: the payload is a JSON object, {park_id: ...} or empty"
        extra = sorted(set(payload) - {"park_id"})
        if extra:
            return f"opcua: a park request's payload holds park_id only, not {', '.join(extra)}: nothing else is written to a machine"
        pid = payload.get("park_id")
        if pid is not None and not (isinstance(pid, str) and PARK_ID.match(pid)):
            return "opcua: park_id is a short text of letters, digits and . _ : -"
        if self._target_denied:
            return f"opcua: the park target is refused: {self._target_denied}"
        if self._target_unread:
            return (f"opcua: the park target could not be checked: {self._target_unread}; no park request is sent until it "
                    "was read")
        return None

    async def control(self, instruction: Mapping[str, Any]) -> Dict[str, Any]:
        inst = dict(instruction or {})
        why = self.check_control(inst)
        if why:
            return self._result("refused", inst, detail=why)
        made = made_at_ms(inst.get("made_at"))
        if made is None:
            return self._result("refused", inst, detail="made_at is epoch milliseconds or ISO 8601 with its offset")
        asked = inst.get("max_age_ms")
        if asked is None:
            max_age = self._max_age_ms
        elif isinstance(asked, int) and not isinstance(asked, bool) and 1 <= asked <= CONTROL_MAX_AGE_LIMIT_MS:
            max_age = asked
        else:
            return self._result("refused", inst, detail=f"max_age_ms is a whole number from 1 to {CONTROL_MAX_AGE_LIMIT_MS}")
        clock = str(inst.get("clock") or "local")
        if clock not in ("local", "registry"):
            return self._result("refused", inst, detail="clock is local or registry")
        source = inst.get("source")
        if isinstance(source, str) and source in self._taken:
            return self._result("dropped_repeat", inst, detail="this source's instruction was taken before: it is not sent twice")
        age = self._age_ms(made, clock)
        if age is None:
            return self._result("dropped_unjudgeable", inst,
                                detail="made on the registry's clock, and the proxy does not know its offset from it yet")
        if age < -FUTURE_TOLERANCE_MS:
            return self._result("dropped_unjudgeable", inst, age_ms=age, detail="stamped later than now: the two clocks disagree")
        if age > max_age:
            return self._result("dropped_stale", inst, age_ms=age, detail=f"older than its {max_age} ms when it came")
        if isinstance(source, str) and source:
            self._taken[source] = None
            while len(self._taken) > REMEMBERED_SOURCES:
                self._taken.popitem(last=False)
        if self._dry:
            return self._result("dry_run", inst, age_ms=age, detail=f"would {self._what()}")
        if not self._started:
            await self.start()
        held = self._slot
        if held is not None:
            if held.made_at > made:
                return self._result("superseded", inst, age_ms=age, detail="a newer instruction holds the slot")
            self._drop("superseded", "a newer instruction took the slot")
        pending = _Pending(inst, made, max_age, clock)
        self._slot = pending
        if self._connected:
            return await self._send(pending)
        loop = asyncio.get_running_loop()
        pending.timer = loop.call_later(max(0.0, (max_age - age) / 1000.0), self._expire, pending)
        return self._result("waiting", inst, age_ms=age,
                            detail="the session is down: sent if it is back before the instruction ages out")

    def _what(self) -> str:
        pid = "<park_id>"
        if self._write:
            return f"write {self._write['node']} = {_fill(self._write['value'], pid)!r}"
        return f"call {self._call['method']} on {self._call['object']} with {[_fill(a, pid) for a in self._call.get('args') or []]!r}"

    async def _send(self, p: "_Pending") -> Dict[str, Any]:
        """Send the instruction in the slot now if it is still fresh; its fate goes to the log and the hook."""
        if self._slot is not p:
            return self._result("superseded", p.instruction, detail="a newer instruction took the slot")
        age = self._age_ms(p.made_at, p.clock)
        if age is None or age > p.max_age_ms:
            self._drop("dropped_offline", "it aged out in its slot while the session was down")
            return self.control_log[-1]
        self._slot = None
        if p.timer is not None:
            p.timer.cancel()
        pid = str((p.instruction.get("payload") or {}).get("park_id") or "")
        link = self._link
        if link is None:
            return self._result("dropped_offline", p.instruction, age_ms=age, detail="the session closed before it was sent")
        try:
            if self._write:
                await link.write(self._targets["node"], _fill(self._write["value"], pid))
            else:
                await link.call(self._targets["object"], self._targets["method"], [_fill(a, pid) for a in self._call.get("args") or []])
        except asyncio.CancelledError:
            raise
        except BaseException as e:  # noqa: BLE001 - what the server answered is the outcome, not a crash
            self._last_error = f"{type(e).__name__}"
            return self._result("failed", p.instruction, age_ms=age,
                                detail=f"the machine took no request ({type(e).__name__}); it is not sent again by this sink")
        self._sent += 1
        return self._result("published", p.instruction, age_ms=age, detail="written to the machine's node" if self._write else "method called")

    def _drop(self, outcome: str, detail: str) -> None:
        p, self._slot = self._slot, None
        if p is None:
            return
        if p.timer is not None:
            p.timer.cancel()
        self._result(outcome, p.instruction, age_ms=self._age_ms(p.made_at, p.clock), detail=detail)

    def _expire(self, pending: "_Pending") -> None:
        if self._slot is pending:
            self._drop("dropped_offline", "it aged out in its slot while the session was down")

    # ── the session ────────────────────────────────────────────────────────────

    async def _drop_link(self) -> None:
        link, self._link = self._link, None
        self._connected = False
        if link is not None:
            try:
                await link.close()
            except Exception:  # noqa: BLE001
                pass

    async def _supervise(self) -> None:
        self._wait_s = self.reconnect_min_s
        while not self._closing:
            try:
                await self._session()
                self._wait_s = self.reconnect_min_s
            except asyncio.CancelledError:
                raise
            except LinkError as e:
                self._last_error = e.reason
                self.ctx.logger.warning(f"opcua: {e.reason}; opening a session again")
            except PluginError as e:
                self._last_error = str(e)
                self.ctx.logger.error(str(e))
            except Exception as e:  # noqa: BLE001
                self._last_error = type(e).__name__
                self.ctx.logger.warning(f"opcua: the session failed ({type(e).__name__}); opening a session again")
            finally:
                await self._drop_link()
            if self._closing:
                return
            await asyncio.sleep(self._wait_s)
            self._wait_s = min(self._wait_s * 2, self.reconnect_max_s)

    def _judge_target(self, key: str, v: Any) -> "tuple[Optional[str], Optional[str]]":
        """What the server says one target is: (refused by a rule, or None; could not be read yet, or None)."""
        text = self._targets[key].text
        if not v.exists:
            return f"the server has no {key} {text}", None
        if v.problem:
            return None, f"the server would not show the {key} {text} ({v.problem})"
        why = (guard.namespace_deny_reason(v.namespace_uri, self._site) or guard.deny_reason(v.browse_name, extra=self._site)
               or guard.type_deny_reason(v.type_name, v.type_namespace_uri, self._site))
        for pname, puri in v.parents:
            pw = guard.namespace_deny_reason(puri, self._site) or guard.deny_reason(pname, extra=self._site)
            if pw and not why:
                why = f"a parent of it ({pname!r}): {pw}"
        if not why and key in ("node", "method"):
            why = guard.write_name_reason(v.browse_name)
        if not why and key == "node":
            why = guard.write_type_reason(v.data_type)
        if why:
            return f"the {key} {text}: {why}", None
        missing: List[str] = list(v.unread)
        if key == "node" and v.data_type is None:
            missing.append(f"its data type ({v.data_type_problem or 'the server did not say'})")
        if missing:
            return None, f"the {key} {text}: " + "; ".join(missing)
        return None, None

    async def _session(self) -> None:
        link = self._link = self.link_factory(self._settings, self.ctx.logger)
        await link.open()
        info = await link.inspect({k: v for k, v in self._targets.items()})
        unread: List[str] = []
        for k, v in info.items():
            refused, missing = self._judge_target(k, v)
            if refused:
                self._target_denied, self._target_unread = refused, None
                self.ctx.logger.error(f"opcua: the park target is refused: {refused}; no park request is sent")
                self._drop("refused", refused)
                raise PluginError(f"opcua: the park target is refused: {refused}")
            if missing:
                unread.append(missing)
        if unread:
            self._target_denied, self._target_unread = None, "; ".join(unread)
            self.ctx.logger.error(f"opcua: the park target could not be checked: {self._target_unread}; no park request is "
                                  "sent until it was read")
            self._drop("refused", self._target_unread)
            raise PluginError(f"opcua: the park target could not be checked: {self._target_unread}")
        self._target_denied = self._target_unread = None
        self._connected = True
        self._connects += 1
        self._last_error = None
        self._wait_s = self.reconnect_min_s          # the session stands: the next loss waits the shortest pause again
        self.ctx.logger.info(f"opcua: park session open at {self.config['endpoint']}")
        hook = self.on_control_up
        if hook is not None:
            try:
                hook()
            except Exception:  # noqa: BLE001
                pass
        if self._slot is not None:
            await self._send(self._slot)
        while not self._closing:
            await asyncio.sleep(self._check_every)
            await link.check()


class _Pending:
    __slots__ = ("instruction", "made_at", "max_age_ms", "clock", "timer")

    def __init__(self, instruction: Mapping[str, Any], made_at: float, max_age_ms: int, clock: str):
        self.instruction, self.made_at, self.max_age_ms, self.clock = instruction, made_at, max_age_ms, clock
        self.timer: Optional["asyncio.TimerHandle"] = None


def _fill(value: Any, park_id: str) -> Any:
    return value.replace(PLACEHOLDER, park_id) if isinstance(value, str) else value

