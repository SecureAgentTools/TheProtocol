"""The OPC UA source: the values of the nodes a recipe names, by subscription, from a machine that speaks OPC UA.

    sources:
      press:
        type: opcua
        config:
          endpoint: opc.tcp://press1.plant.local:4840/press
          security:
            policy: Basic256Sha256                           # or Aes128_Sha256_RsaOaep, Aes256_Sha256_RsaPss
            certificate_file: /etc/tp-proxy/opcua/client.der
            private_key: file:/etc/tp-proxy/opcua/client_key.pem   # a handle that signs and decrypts, never text
            server_certificates: [/etc/tp-proxy/opcua/press.der]   # the server's certificate, pinned
          user: {username: tp-reader, password: env:PRESS_PASSWORD}    # or {certificate: true}
          publishing_ms: 500
          nodes:                                             # the first gate: a node not named here is never read
            - {name: state, node: "nsu=urn:plant:press;s=Press1.State", sampling_ms: 250}
            - {name: parts, node: "nsu=urn:plant:press;s=Press1.Parts"}
            - {name: energy_kwh, node: "nsu=urn:plant:press;s=Press1.EnergyKwh", sampling_ms: 1000, deadband: {type: absolute, value: 0.05}}

THIS IS NO CONTROL LOOP AND NO SAFETY FUNCTION. A machine's control loops, its safety controller and its emergency stop
run on the machine at their own rate and never wait for this. What the source reads is mission-level (a state, a parts
counter, the hash of the running program, an energy counter), at seconds, not milliseconds.

WHAT A RECORD IS. One value the server sent for a node: `{kind: "value", name, node, value, status, status_code,
source_time, server_time, received_at}`. The server's two times (the time the value was taken at its source, the time the
server stamped it) and ours (`received_at`, also the record's observed_at) are all kept: a clock that is wrong shows as the
difference. The record id is the node's name, the value's own time and a hash of the value and its status, so the same
value read again (every new subscription starts with the node's current value) is the same record and the outbox keeps one.

A GAP IS RECORDED AS A GAP. A subscription lives on the server and does not replay what it missed. When the proxy cannot
have seen everything (the connection was lost; the server restarted; the subscription was dropped by the server or its
status changed; the server's queue for a node overflowed; the proxy itself was stopped and started), the source writes a
record `{kind: "gap", reason, from, to, nodes}` into the stream, in its place, before the values that follow it:

  reason `connection_lost`     the session stopped answering; `from` is the last time the source knew it was whole
  reason `server_restart`      the server's start time changed
  reason `subscription_lost`   the server reported the subscription's status as bad
  reason `restart`             the proxy was stopped and started: `from` is the newest record the outbox held at the stop
  reason `queue_overflow`      the server's queue for one node dropped values (the status bit on the value); one node named
  reason `node_unavailable`    a node was not being read (the server did not know it yet, or would not monitor it) and now is:
                               the nodes it names, from when the source found them unreadable (or last saw them) to now

A gap says that the values between `from` and `to` are not in the record. It never says nothing changed.

A NODE THE SERVER DOES NOT KNOW YET IS NOT REFUSED. A controller that restarts answers before its program is loaded, and for a
moment it knows none of the nodes. The source keeps the session, asks again (a second, then longer, never more than a minute
apart), subscribes to a node once it is there and writes a `node_unavailable` gap that names it. After a minute the node is named
in the evidence too (`source_refused`, said once). The source ends only when every node is refused by a RULE.

ONE NODE THE SERVER WILL NOT MONITOR (an object where a variable was named, a percent dead band on a node without a range, a node the
account may not read) does not stop the others: it is named in the log and in the evidence with the server's own word, the rest are
read, and it is asked for again like a node that is not there yet and at the next session.

THE CONNECTION IS SIGNED AND ENCRYPTED, ALWAYS (see opcua/guard.py): one of three RSA policies, mode SignAndEncrypt, our
client certificate, the server's certificate pinned (a file, or the named list of files while one is replaced), the session
opened by a user name and password or by the client certificate, never anonymously. Our key is a handle that signs and
decrypts (opcua/keys.py): it can stay in a TPM or a token, which its file then only names. None of this has a setting that
accepts less.

WHAT THE SOURCE NEVER READS. The recipe's list of nodes is the first gate. The deny list is the second and no setting
lifts it: anything that belongs to a safety controller (by name, by namespace, by the types of OPC UA Safety, or because
the site lists it) and motion set points. A node named that way is refused by the spec check; a node whose browse name, type
or parents (ALL of them: a device built on the DI model has two as a rule, and every node above it, up the whole way) turn out to
be on the list when the source connects is refused then, named in the log and in the evidence (`source_refused`), and the others
carry on. A parent or a type that may not be read is not "no parent": the node is read, and the log and the evidence say once that
the deny list could not look at what it belongs to.

FAST VALUES STAY ON THE BOX. A mapping from this source may name `summarize` (the proxy's local ring and windows) as it may
for MQTT; only the fields a mapping names leave the box, and a field about a person needs its mark and its purpose.

The OPC UA library is asyncua, an optional package the SDK does not ship: `pip install 'theprotocol-sdk[proxy-opcua]'`.
"""
from __future__ import annotations

import asyncio
import collections
import hashlib
import json
import logging
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Callable, ClassVar, Deque, Dict, List, Mapping, Optional

from ..opcua import guard, schema
from ..opcua.link import AsyncuaLink, Change, Item, LinkError, LinkSettings, NodeInfo, load_asyncua
from ..plugins import PluginError, Record, Source

GAP_REASONS = ("restart", "server_restart", "subscription_lost", "connection_lost", "queue_overflow", "node_unavailable")
PERSIST_EVERY_S = 2.0           # how often the newest committed record's time is written to the state
RECONNECT_MIN_S = 1.0
RECONNECT_MAX_S = 30.0
AWAY_RETRY_MAX_S = 60.0         # a node that is not there yet is asked for again at most this far apart
STILL_AWAY_S = 60.0             # a node still not there after this long is named in the evidence as well as the log
_RUN_KEY = "opcua.run"
_LAST_KEY = "opcua.last_committed"
_END = object()


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _parse_iso(text: Any) -> Optional[datetime]:
    if not isinstance(text, str):
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


class OpcUaSource(Source):
    """The values of the nodes a recipe names, by subscription, over a signed and encrypted OPC UA session."""

    name = "opcua"
    description = ("Values of named OPC UA nodes by subscription (sampling interval, dead band), over a signed and encrypted "
                   "session with the server's certificate pinned; a lost connection, a restart or a lost subscription is "
                   "recorded as a gap; safety nodes and motion set points are never read")
    config_schema: Mapping[str, Any] = {
        "type": "object",
        "required": ["endpoint", "security", "user", "nodes"],
        "additionalProperties": False,
        "properties": {
            **schema.connection_properties(),
            "publishing_ms": {"type": "number", "minimum": 50, "maximum": 3600000, "default": 500,
                              "description": "How often the server sends what it collected."},
            "nodes": {"type": "array", "minItems": 1, "maxItems": 500, "items": {
                "type": "object", "required": ["name", "node"], "additionalProperties": False,
                "properties": {
                    "name": {"type": "string", "description": "Lowercase letters, digits and _: the name a mapping reads it by."},
                    "node": {"type": "string", "description": "ns=2;s=Press1.State, or nsu=<namespace URI>;s=Press1.State."},
                    "sampling_ms": {"type": "number", "minimum": 10, "maximum": 3600000,
                                    "description": "How often the server looks at the node (default: publishing_ms)."},
                    "queue_size": {"type": "integer", "minimum": 1, "maximum": 1000, "default": 10,
                                   "description": "The server's queue for the node between two publications; an overflow is a gap."},
                    "deadband": {"type": "object", "additionalProperties": False, "required": ["type", "value"],
                                 "properties": {"type": {"enum": ["absolute", "percent"]}, "value": {"type": "number", "minimum": 0}},
                                 "description": "A change smaller than this is not sent (numbers only)."}}},
                "description": "The nodes read: the first gate. A node this list does not name is never read."},
            "check_every_s": {"type": "number", "minimum": 0.05, "maximum": 300, "default": 5,
                              "description": "How often the session is asked whether it is still answering."},
            "finish_after_idle_s": {"type": "number", "minimum": 0, "default": 0,
                                    "description": "With a value, finish once subscribed and quiet this long (tp-proxy run --once); "
                                                   "0 listens until stopped."},
        },
    }

    # The connection: (LinkSettings, logger) -> a link with open(), close(), check(), server_started(), inspect(refs) and
    # subscribe(items, publishing_ms, on_change, on_status). Tests give a machine of their own.
    link_factory: ClassVar[Callable[..., Any]] = staticmethod(AsyncuaLink)
    # how long the source waits before it opens a session again (doubling to the larger); tests make it short
    reconnect_min_s: ClassVar[float] = RECONNECT_MIN_S
    reconnect_max_s: ClassVar[float] = RECONNECT_MAX_S
    # how far apart a node that is not there yet (or that the server would not monitor) is asked for again: from reconnect_min_s,
    # doubling, to this; and how long before such a node is named in the evidence as well as the log
    away_retry_max_s: ClassVar[float] = AWAY_RETRY_MAX_S
    still_away_s: ClassVar[float] = STILL_AWAY_S

    @classmethod
    def check_config(cls, cfg: Mapping[str, Any]) -> List[str]:
        """What the spec check says beyond the schema: the rules no setting lifts."""
        out = schema.connection_problems(cfg)
        site, bad = guard.compile_site_deny(cfg.get("deny"))
        out.extend(bad)
        out.extend(guard.node_problems(cfg.get("nodes"), site))
        return out

    def __init__(self, config: Mapping[str, Any], ctx: Any) -> None:
        super().__init__(config, ctx)
        c = self.config
        problems = self.check_config(c)
        if problems:
            raise PluginError("opcua: " + "; ".join(problems))
        self._site, _ = guard.compile_site_deny(c.get("deny"))
        self._publishing_ms = float(c.get("publishing_ms") or 500)
        self._items: List[Item] = []
        for n in c["nodes"]:
            db = n.get("deadband")
            self._items.append(Item(name=n["name"], ref=guard.parse_node(n["node"]),
                                    sampling_ms=float(n.get("sampling_ms") or self._publishing_ms),
                                    queue_size=int(n.get("queue_size") or 10),
                                    deadband=(db["type"], float(db["value"])) if db else None))
        self._check_every = float(c.get("check_every_s") or 5)
        self._finish_after = float(c.get("finish_after_idle_s") or 0)
        # run time
        self._out: Deque[Any] = collections.deque()
        self._wake: Optional[asyncio.Event] = None
        self._lost_event: Optional[asyncio.Event] = None
        self._stop: Optional[asyncio.Event] = None
        self._nudge: Optional[asyncio.Event] = None
        self._task: Optional["asyncio.Task[None]"] = None
        self._closing = False
        self._connected = False
        self._subscribed = False
        self._connects = 0
        self._run = 0
        self._gaps = 0
        self._last_error: Optional[str] = None
        self._denied: Dict[str, str] = {}                # refused by a RULE (the deny list): for this session
        self._away: Dict[str, Dict[str, Any]] = {}       # not read now: the server does not know it yet, or would not monitor it
        self._live: set = set()                          # the names the subscription reads now
        self._unavailable: Dict[str, datetime] = {}      # name -> since when its values are missing (until a gap says so)
        self._wait_s = self.reconnect_min_s              # the pause before the next session: set back once a session stands
        self._said: set = set()
        self._reason: Optional[str] = None              # the gap the next subscription writes: the strongest reason seen
        self._lost_from: Optional[datetime] = None      # the last time the source knew it saw everything
        self._last_commit: Optional[datetime] = None
        self._persisted_at = 0.0
        self._server_start: Optional[datetime] = None
        self._node_seen: Dict[str, datetime] = {}
        self._quiet_since = 0.0
        self._key: Any = None
        self._link: Any = None
        self._hold: Optional[List[Change]] = None       # what a new subscription sends before it is established

    # ── what the core calls ────────────────────────────────────────────────────

    @property
    def status(self) -> Dict[str, Any]:
        """Where the session is: connected, subscribed, how many times it connected, the last loss or refusal (cleared by a
        connection that succeeds), the gaps written, and the nodes refused by the deny list with their reasons."""
        return {"connected": self._connected, "subscribed": self._subscribed, "connects": self._connects,
                "last_error": self._last_error, "gaps": self._gaps, "denied": dict(self._denied),
                "waiting": {n: a["why"] for n, a in self._away.items()},
                "nodes": [i.name for i in self._items if i.name not in self._denied], "run": self._run}

    async def start(self) -> None:
        if self._task is not None:
            return
        if self.link_factory is AsyncuaLink:
            load_asyncua()                                   # a missing package says so here, with how to install it
        sec = self.config["security"]
        from ..opcua import keys
        try:
            client_cert = keys.read_certificate(sec["certificate_file"])
            keys.check_certificate(client_cert, "security.certificate_file")
            uris = keys.application_uris(client_cert)
            uri = self.config.get("application_uri") or (uris[0] if uris else "")
            if not uri or uri not in uris:
                raise keys.KeyRefused("security.certificate_file: the certificate carries no application URI"
                                      if not uris else f"application_uri {uri!r} is not in the client certificate ({', '.join(uris)})")
            password = self.ctx.secret(sec["key_password"]) if sec.get("key_password") else None
            self._key = keys.load_key(sec["private_key"], password, client_cert, sec["policy"])
        except keys.KeyRefused as e:
            raise PluginError(f"opcua: {e}") from None
        user = self.config["user"]
        self._settings = LinkSettings(
            endpoint=self.config["endpoint"], application_uri=uri, policy=sec["policy"], certificate_file=sec["certificate_file"],
            server_certificates=tuple(sec["server_certificates"]), key=self._key,
            username=user.get("username"), password=self.ctx.secret(user["password"]) if user.get("password") else None,
            user_certificate=bool(user.get("certificate")), timeout_s=float(self.config.get("timeout_s") or 10))
        self._wake, self._lost_event, self._stop, self._nudge = (asyncio.Event(), asyncio.Event(), asyncio.Event(),
                                                                 asyncio.Event())
        prior = await self.ctx.state.get(_RUN_KEY, 0)
        self._run = int(prior or 0) + 1
        await self.ctx.state.set(_RUN_KEY, self._run)
        before = _parse_iso(await self.ctx.state.get(_LAST_KEY))
        if before is not None:
            self._reason, self._lost_from = "restart", before
            self._last_commit = before
        self._quiet_since = asyncio.get_running_loop().time()
        self._task = asyncio.ensure_future(self._supervise())

    async def stop(self) -> None:
        self._closing = True
        if self._stop is not None and self._nudge is not None:
            self._stop.set()
            self._nudge.set()
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        link, self._link = self._link, None
        if link is not None:
            try:
                await link.close()
            except Exception:  # noqa: BLE001
                pass
        self._connected = self._subscribed = False
        await self._persist(force=True)
        self._out.append(_END)
        if self._wake is not None:
            self._wake.set()

    async def records(self) -> AsyncIterator[Record]:
        if self._task is None and not self._closing:
            await self.start()
        assert self._wake is not None
        while True:
            while not self._out:
                self._wake.clear()
                if self._out:
                    break
                await self._wake.wait()
            item = self._out.popleft()
            if item is _END:
                return
            yield item

    async def committed(self, record: Record) -> None:
        t = record.observed_at
        if t is not None and (self._last_commit is None or t > self._last_commit):
            self._last_commit = t
        await self._persist()

    async def rewind(self, point: str) -> None:
        raise PluginError("opcua: a subscription does not replay: the server sends what it holds now and what changes after, "
                          "so the opcua source cannot read again from a point")

    async def _persist(self, force: bool = False) -> None:
        if self._last_commit is None:
            return
        now = asyncio.get_running_loop().time()
        if not force and now - self._persisted_at < PERSIST_EVERY_S:
            return
        self._persisted_at = now
        await self.ctx.state.set(_LAST_KEY, _iso(self._last_commit))

    # ── the session ────────────────────────────────────────────────────────────

    def _say(self, level: int, text: str, **detail: Any) -> None:
        self.ctx.logger.log(level, f"opcua: {text}" + (" " + json.dumps(detail, default=str) if detail else ""))

    def _refuse(self, why: str, **detail: Any) -> None:
        """Say once per reason that something was refused: the log, and the core's evidence line (source_refused)."""
        key = why + json.dumps(detail, sort_keys=True, default=str)
        if key in self._said:
            return
        self._said.add(key)
        self._say(logging.WARNING, f"refused: {why}", **detail)
        self.refused(why, **detail)

    async def _supervise(self) -> None:
        self._wait_s = self.reconnect_min_s
        while not self._closing:
            try:
                await self._session()
                self._wait_s = self.reconnect_min_s
            except asyncio.CancelledError:
                raise
            except LinkError as e:
                self._lost(e)
            except PluginError as e:
                self._last_error = str(e)
                self._say(logging.ERROR, str(e))
                self._finish()
                return
            except Exception as e:  # noqa: BLE001 - a session that fails is a session to open again
                self._lost(LinkError(f"{type(e).__name__}", kind="failed"))
            finally:
                await self._drop_link()
            if self._closing:
                return
            try:
                assert self._stop is not None
                await asyncio.wait_for(self._stop.wait(), timeout=self._wait_s)
            except asyncio.TimeoutError:
                pass
            self._wait_s = min(self._wait_s * 2, self.reconnect_max_s)

    async def _drop_link(self) -> None:
        link, self._link = self._link, None
        self._connected = self._subscribed = False
        self._live = set()
        if link is not None:
            try:
                await link.close()
            except Exception:  # noqa: BLE001
                pass

    def _lost(self, e: LinkError) -> None:
        self._last_error = e.reason
        if e.kind == "refused":
            self._refuse(e.reason, endpoint=self.config["endpoint"])
        else:
            self._say(logging.WARNING, f"{e.reason}; opening a session again")
        if self._reason is None:
            self._reason = "connection_lost"
        if self._lost_from is None:
            self._lost_from = self._best_known()

    def _best_known(self) -> Optional[datetime]:
        """The last time the source knew it saw everything: the newest of what it received and what it committed."""
        times = [t for t in (self._last_commit, max(self._node_seen.values()) if self._node_seen else None) if t is not None]
        return max(times) if times else None

    async def _session(self) -> None:
        assert self._lost_event is not None and self._stop is not None
        self._lost_event.clear()
        link = self._link = self.link_factory(self._settings, self.ctx.logger)
        await link.open()
        self._connected = True
        self._connects += 1
        self._last_error = None
        self._away = {}
        refs = {i.name: i.ref for i in self._items}
        info = await link.inspect(refs)
        present = self._classify(self._items, info)
        if not present and not self._away:
            raise PluginError("opcua: every node of the recipe was refused by a rule (see the log); nothing is read")
        started = None
        try:
            started = await link.server_started()
        except Exception:  # noqa: BLE001 - a server that does not show its start time is not asked again for it
            pass
        if self._server_start is not None and started is not None and started != self._server_start:
            self._reason = "server_restart" if self._reason in (None, "connection_lost") else self._reason
        if started is not None:
            self._server_start = started
        if present:
            await self._add_nodes(link, present)
        # the session stands (with its nodes, or waiting for them): the next loss waits the SHORTEST pause again, not the
        # longest one an earlier outage reached
        self._wait_s = self.reconnect_min_s
        self._say(logging.INFO, f"subscribed to {len(self._live)} node(s) at {self.config['endpoint']}"
                  + (f"; waiting for {len(self._away)} more" if self._away else ""))
        loop = asyncio.get_running_loop()
        self._quiet_since = loop.time()
        retry_s = self.reconnect_min_s
        next_retry = loop.time() + retry_s
        assert self._nudge is not None
        while not self._closing:
            timeout = self._check_every
            if self._away:
                timeout = max(0.01, min(timeout, next_retry - loop.time()))
            try:
                await asyncio.wait_for(self._nudge.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                pass
            self._nudge.clear()
            if self._closing:
                return
            if self._lost_event.is_set():
                if self._reason in (None, "connection_lost"):
                    self._reason = "subscription_lost"
                self._lost_from = self._lost_from or self._best_known()
                raise LinkError("the server reported the subscription's status as bad", kind="lost")
            try:
                await link.check()
                now_started = await link.server_started()
            except LinkError:
                raise
            except Exception as e:  # noqa: BLE001
                raise LinkError(f"the session stopped answering ({type(e).__name__})", kind="lost") from None
            if started is not None and now_started is not None and now_started != started:
                self._reason = "server_restart"
                self._lost_from = self._lost_from or self._best_known()
                raise LinkError("the server restarted (its start time changed)", kind="lost")
            if self._away and loop.time() >= next_retry:
                await self._ask_again(link)
                retry_s = min(retry_s * 2, self.away_retry_max_s)
                next_retry = loop.time() + retry_s
            if self._finish_after > 0 and loop.time() - self._quiet_since >= self._finish_after:
                self._finish()
                return

    # ── nodes: read, waiting, refused ───────────────────────────────────────────

    def _classify(self, items: List[Item], info: Mapping[str, NodeInfo]) -> List[Item]:
        """Sort the nodes by what the server said: the ones to read now. A node the server does not know yet, or will not
        show, waits (and is asked for again); a node a RULE refuses is refused, for this session."""
        present: List[Item] = []
        now = datetime.now(timezone.utc)
        loop_now = asyncio.get_running_loop().time()
        for it in items:
            inf = info.get(it.name)
            if inf is not None and not inf.exists:
                self._wait_for(it, "the server does not know this node (yet)", "missing", now, loop_now)
                continue
            if inf is not None and inf.problem:
                self._wait_for(it, f"the server would not show it ({inf.problem})", "server", now, loop_now)
                continue
            why = self._deny(it, inf)
            if why:
                self._denied[it.name] = why
                self._away.pop(it.name, None)
                self._refuse(f"node {it.name} ({it.ref.text}) is not read: {why}", node=it.ref.text, name=it.name)
                continue
            self._denied.pop(it.name, None)
            self._away.pop(it.name, None)
            if inf is not None and inf.unread:
                self._refuse(f"node {it.name} ({it.ref.text}) is read, but the deny list could not look at what it belongs to: "
                             + "; ".join(inf.unread), node=it.ref.text, name=it.name)
            present.append(it)
        return present

    def _wait_for(self, it: Item, why: str, kind: str, now: datetime, loop_now: float) -> None:
        """A node that is not read now but may be soon: named in the log once, asked for again."""
        first = self._away.get(it.name)
        if first is None:
            self._away[it.name] = {"kind": kind, "why": why, "first": loop_now, "told": False}
            if it.name not in self._unavailable:
                self._unavailable[it.name] = ((self._lost_from or self._best_known() or now)
                                              if it.name in self._node_seen else now)
            if kind == "server":
                self._refuse(f"node {it.name} ({it.ref.text}) is not read: {why}; it is asked for again", node=it.ref.text,
                             name=it.name)
            else:
                self._say(logging.WARNING, f"node {it.name} ({it.ref.text}) is not there yet: {why}; it is asked for again",
                          node=it.ref.text)
        else:
            first["why"], first["kind"] = why, kind
        self._denied.pop(it.name, None)

    async def _add_nodes(self, link: Any, items: List[Item]) -> None:
        """Subscribe `items` (the first nodes of a session, or nodes that were not there yet). The gaps go into the stream BEFORE
        the values the subscription starts with (those wait in `_hold` until it stands), and a node the server would not
        monitor is named and waits, while the others are read."""
        self._hold = []
        try:
            refused = await link.subscribe(items, self._publishing_ms, self._on_change, self._on_status) or {}
            held, self._hold = self._hold, None
        finally:
            self._hold = None
        now = datetime.now(timezone.utc)
        loop_now = asyncio.get_running_loop().time()
        live: List[Item] = []
        for it in items:
            if it.name in refused:
                self._wait_for(it, f"the server would not monitor it ({refused[it.name]})", "server", now, loop_now)
            else:
                live.append(it)
        names = [i.name for i in live]
        covered_from: Optional[datetime] = None
        if live:
            self._subscribed = True
            self._live.update(names)
            if self._reason is not None:
                covered_from = self._lost_from or self._best_known() or now
                self._write_gap(self._reason, covered_from, now, names)
                self._reason = None
                self._lost_from = None
            # nodes that were not being read: one gap names them, unless the gap above already covers them
            gone = [(n, self._unavailable.pop(n)) for n in names if n in self._unavailable]
            gone = [(n, since) for n, since in gone if covered_from is None or since < covered_from]
            if gone:
                self._write_gap("node_unavailable", min(since for _, since in gone), now, [n for n, _ in gone])
            for n in names:
                self._away.pop(n, None)
        for ch in held or []:
            self._on_change(ch)

    async def _ask_again(self, link: Any) -> None:
        """Ask the server again for the nodes that were not there yet: subscribe to those that are, say so in the evidence
        for those that stay away longer than a minute."""
        items = [i for i in self._items if i.name in self._away]
        info = await link.inspect({i.name: i.ref for i in items})
        present = self._classify(items, info)
        loop_now = asyncio.get_running_loop().time()
        for name, a in self._away.items():
            if not a["told"] and loop_now - a["first"] >= self.still_away_s:
                a["told"] = True
                it = next(i for i in self._items if i.name == name)
                self._refuse(f"node {name} ({it.ref.text}) is still not read after {int(self.still_away_s)} s: {a['why']}; "
                             "it is asked for again", node=it.ref.text, name=name)
        if present:
            await self._add_nodes(link, present)
        if not self._live and not self._away and not present:
            raise PluginError("opcua: every node of the recipe was refused by a rule (see the log); nothing is read")

    def _deny(self, it: Item, info: Optional[NodeInfo]) -> Optional[str]:
        """The deny list at connect time: the node's browse name, its namespace, its type, every node above it."""
        if info is None:
            return None
        why = guard.namespace_deny_reason(info.namespace_uri, self._site)
        why = why or guard.deny_reason(info.browse_name, extra=self._site)
        why = why or guard.type_deny_reason(info.type_name, info.type_namespace_uri, self._site)
        if why:
            return why
        for pname, puri in info.parents:
            p = guard.namespace_deny_reason(puri, self._site) or guard.deny_reason(pname, extra=self._site)
            if p:
                return f"a parent of it ({pname!r}): {p}"
        return None

    def _finish(self) -> None:
        self._out.append(_END)
        if self._wake is not None:
            self._wake.set()

    # ── notifications ───────────────────────────────────────────────────────────

    def _on_status(self, why: str) -> None:
        self._say(logging.WARNING, why)
        if self._lost_event is not None and self._nudge is not None:
            self._lost_event.set()
            self._nudge.set()                # wake the watcher now, not at its next check

    def _on_change(self, ch: Change) -> None:
        if self._hold is not None:
            self._hold.append(ch)
            return
        now = datetime.now(timezone.utc)
        if ch.overflow:
            before = self._node_seen.get(ch.name) or self._best_known() or now
            self._write_gap("queue_overflow", before, now, [ch.name])
        self._node_seen[ch.name] = now
        item = next((i for i in self._items if i.name == ch.name), None)
        stamp = ch.source_time or ch.server_time
        stamp_ms = int(stamp.timestamp() * 1000) if stamp else 0
        digest = hashlib.sha1(json.dumps([ch.value, ch.status_code], sort_keys=True, default=str).encode()).hexdigest()[:10]
        payload = {"kind": "value", "name": ch.name, "node": item.ref.text if item else None, "value": ch.value,
                   "status": ch.status, "status_code": ch.status_code,
                   "source_time": _iso(ch.source_time) if ch.source_time else None,
                   "server_time": _iso(ch.server_time) if ch.server_time else None, "received_at": _iso(now)}
        self._emit(Record(record_id=f"{ch.name}@{stamp_ms}#{digest}", payload=payload, observed_at=now))

    def _write_gap(self, reason: str, start: datetime, end: datetime, names: List[str]) -> None:
        self._gaps += 1
        self._say(logging.WARNING, f"a gap is recorded: {reason}", frm=_iso(start), to=_iso(end), nodes=names)
        payload = {"kind": "gap", "reason": reason, "from": _iso(start), "to": _iso(end), "nodes": list(names)}
        self._emit(Record(record_id=f"gap-r{self._run}-{self._gaps}", payload=payload, observed_at=end))

    def _emit(self, rec: Record) -> None:
        self._out.append(rec)
        self._quiet_since = asyncio.get_running_loop().time()
        if self._wake is not None:
            self._wake.set()
