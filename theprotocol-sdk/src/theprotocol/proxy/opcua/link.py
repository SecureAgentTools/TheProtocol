"""The OPC UA connection: what the source and the sink share, over the optional `asyncua` package.

The source and the sink never import asyncua themselves: they ask a LINK (a `link_factory`, as the MQTT source asks for its
link) for six things: open, close, check, inspect, subscribe, and (the sink only) write or call. `AsyncuaLink` is the link
that talks to a machine; the tests give one of their own (a fake machine) so the plugins' rules are tested without the
package, and the real thing is tested against a real OPC UA server process (the `sdk-opcua` CI job, both asyncua majors).

asyncua 1.x and 2.x are both spoken: what differs between them is kept to the few lines of `_install_security` and the
construction of a subscription; the CI job runs the same tests on both. The package is imported when a link opens, never
before, and a missing package says how to install it.
"""
from __future__ import annotations

import asyncio
import base64
import collections
import importlib
import math
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from ...keys import KeyUnavailable
from ..plugins import PluginError
from .guard import POLICIES, NodeRef

INSTALL = "pip install 'theprotocol-sdk[proxy-opcua]'"
OVERFLOW_BITS = 0x0480          # a data value's status: InfoType DataValue (0x0400) with the Overflow bit (0x0080)
MAX_PARENT_NODES = 64           # how many nodes above a node are read for the deny list (all its parents, up the whole way)
STANDARD_FOLDERS = (84, 85, 86, 87)   # Root, Objects, Types, Views: namespace 0, the folders everything sits under
STANDARD_START_TIME = "i=2257"  # Server_ServerStatus_StartTime: a server that restarted has a new one


class LinkError(Exception):
    """A connection that could not be made, or was lost. `reason` is text that holds no secret and no key material."""

    def __init__(self, reason: str, *, kind: str = "failed"):
        super().__init__(reason)
        self.reason, self.kind = reason, kind        # kind: refused (security), lost, failed


def asyncua_missing() -> PluginError:
    return PluginError("opcua: the asyncua package is not installed. The OPC UA source and sink use it, and the SDK does not "
                       f"ship it (it is LGPL-3.0-or-later): {INSTALL}. Python 3.11 and later install asyncua 2.x, "
                       "Python 3.10 installs asyncua 1.x; the proxy speaks both.")


def load_asyncua() -> Any:
    """The asyncua package, with the two submodules the link uses (a package without them is not asyncua)."""
    try:
        asyncua = importlib.import_module("asyncua")
        importlib.import_module("asyncua.crypto.security_policies")
        importlib.import_module("asyncua.crypto.uacrypto")
    except ImportError:
        raise asyncua_missing() from None
    return asyncua


# ── what the plugins hand a link, and what a link hands back ────────────────────

@dataclass(frozen=True)
class Item:
    """One node the source reads (the recipe's entry)."""
    name: str
    ref: NodeRef
    sampling_ms: float
    queue_size: int
    deadband: Optional[Tuple[str, float]] = None      # ("absolute" | "percent", value)


@dataclass(frozen=True)
class Change:
    """One value the server sent, as it sent it: its value as JSON, its status, and the server's two times."""
    name: str
    value: Any
    status: str                         # the status code's name: Good, GoodClamped, Uncertain..., Bad...
    status_code: int
    source_time: Optional[datetime]
    server_time: Optional[datetime]
    overflow: bool = False              # the server's queue dropped values before this one


@dataclass(frozen=True)
class NodeInfo:
    """What a link read about a node, for the deny list at connect time."""
    name: str
    exists: bool = True
    browse_name: Optional[str] = None
    namespace_uri: Optional[str] = None
    type_name: Optional[str] = None
    type_namespace_uri: Optional[str] = None
    parents: Tuple[Tuple[str, Optional[str]], ...] = ()      # EVERY node above it along hierarchical references: (browse name, namespace URI), nearest first
    data_type: Optional[str] = None
    data_type_problem: Optional[str] = None     # the server's word when the data type could not be read (not for an object, which has none)
    # The server's own word when it would not show the node at all (BadUserAccessDenied...): nothing else is known of it.
    problem: Optional[str] = None
    # What the deny list could not look at: a parent, the type or the data type, each with the server's word. Not the same
    # as "no parent": a node whose surroundings were not read is not known to be clear of a safety controller.
    unread: Tuple[str, ...] = ()


@dataclass(frozen=True)
class LinkSettings:
    endpoint: str
    application_uri: str
    policy: str
    certificate_file: str
    server_certificates: Tuple[str, ...]
    key: Any                              # a key handle (keys.py), never text
    username: Optional[str] = None
    password: Optional[str] = None
    user_certificate: bool = False
    timeout_s: float = 10.0
    session_timeout_s: float = 60.0


# ── values as JSON ─────────────────────────────────────────────────────────────

def to_json(v: Any) -> Any:
    """An OPC UA value as JSON: numbers, text and booleans as they are; times as ISO 8601 UTC; byte strings as base64; text with
    a locale, a qualified name, a node id and a status code by their text; lists as lists. A value this does not know is
    carried as {"unsupported": "<type name>"}: a reading is never dropped for its shape."""
    if v is None or isinstance(v, (bool, str)):
        return v
    if isinstance(v, int):
        return int(v)
    if isinstance(v, float):
        if math.isfinite(v):
            return v
        return "NaN" if v != v else ("Infinity" if v > 0 else "-Infinity")
    if isinstance(v, (bytes, bytearray)):
        return {"base64": base64.b64encode(bytes(v)).decode("ascii")}
    if isinstance(v, datetime):
        return _iso(v)
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, (list, tuple)):
        return [to_json(x) for x in v]
    if hasattr(v, "Text") and hasattr(v, "Locale"):                  # LocalizedText
        return v.Text
    if hasattr(v, "Name") and hasattr(v, "NamespaceIndex") and not hasattr(v, "Identifier"):    # QualifiedName
        return v.Name
    if hasattr(v, "to_string") and hasattr(v, "NamespaceIndex"):     # NodeId
        return v.to_string()
    if hasattr(v, "name") and hasattr(v, "value") and isinstance(getattr(v, "value", None), int):   # StatusCode, enums
        return int(v.value)
    return {"unsupported": type(v).__name__}


def _iso(t: datetime) -> str:
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _utc(t: Any) -> Optional[datetime]:
    if not isinstance(t, datetime):
        return None
    return t if t.tzinfo is not None else t.replace(tzinfo=timezone.utc)


def _word(ua: Any, e: BaseException) -> str:
    """The server's own word for a failed call (BadUserAccessDenied, BadAttributeIdInvalid...), else the error's type name."""
    code = getattr(e, "code", None)
    if code is not None:
        try:
            name = getattr(ua.StatusCode(code), "name", None)
            if name:
                return str(name)
        except Exception:  # noqa: BLE001
            pass
    return type(e).__name__


def _variant_type(ua: Any, datatype_node_id: Any) -> Any:
    """The variant type a data type's node id names, for a built-in type (ns=0), else None."""
    try:
        if getattr(datatype_node_id, "NamespaceIndex", 1) == 0 and isinstance(datatype_node_id.Identifier, int):
            return ua.VariantType(datatype_node_id.Identifier)
    except (ValueError, TypeError):
        return None
    return None


# ── the link to a machine ─────────────────────────────────────────────────────

class AsyncuaLink:
    """One OPC UA session over asyncua: a client under the recipe's policy, our key as a handle, the server's certificate
    pinned, a user name or the client certificate as the user (never anonymous)."""

    def __init__(self, settings: LinkSettings, log: Any = None):
        self.s = settings
        self.log = log
        self._client: Any = None
        self._ua: Any = None
        self._sub: Any = None
        self._names: Dict[str, str] = {}                  # node id text -> the recipe's name for it
        self._namespaces: List[str] = []

    # opening -----------------------------------------------------------------

    async def open(self) -> None:
        asyncua = load_asyncua()
        from asyncua import ua
        from .keys import KeyRefused, check_certificate, read_certificate     # cryptography: with the proxy extra, loaded only here
        self._ua = ua
        policy_cls = self._policy_class()
        try:
            client_cert = read_certificate(self.s.certificate_file)
            check_certificate(client_cert, "security.certificate_file")
        except KeyRefused as e:
            raise LinkError(str(e), kind="refused") from None
        pins = []
        for path in self.s.server_certificates:
            try:
                cert = read_certificate(path)
                check_certificate(cert, f"security.server_certificates {path}")
            except KeyRefused as e:
                raise LinkError(str(e), kind="refused") from None
            pins.append((path, cert))
        if self.s.username is None and not self.s.user_certificate:
            raise LinkError("an anonymous session is refused: the recipe names no user", kind="refused")
        last: Optional[BaseException] = None
        for path, pin in pins:
            client = asyncua.Client(self.s.endpoint, timeout=self.s.timeout_s)
            client.application_uri = self.s.application_uri
            client.session_timeout = int(self.s.session_timeout_s * 1000)
            try:
                self._install_security(client, policy_cls, pin, client_cert)
                if self.s.username is not None:
                    client.set_user(self.s.username)
                    client.set_password(self.s.password or "")
                else:
                    client.user_certificate = client_cert
                    client.user_private_key = self.s.key
                await asyncio.wait_for(client.connect(), timeout=self.s.timeout_s + 5)
            except asyncio.CancelledError:
                raise
            except KeyUnavailable as e:
                raise LinkError(f"our private key cannot be used now: {e}", kind="failed") from None
            except BaseException as e:  # noqa: BLE001 - asyncua raises many kinds; each is a failed attempt under this pin
                last = e
                try:
                    await asyncio.wait_for(client.disconnect(), timeout=3)
                except BaseException:  # noqa: BLE001
                    pass
                continue
            self._client = client
            self._namespaces = list(await client.get_namespace_array())
            return
        kind = "refused" if len(pins) and last is not None and _is_security_failure(last) else "failed"
        raise LinkError(f"no secure session to {self.s.endpoint} under the pinned server certificate"
                        f"{'s' if len(pins) != 1 else ''} ({type(last).__name__ if last else 'none tried'}); the pin and the "
                        f"policy {self.s.policy} must match what the server offers", kind=kind)

    def _policy_class(self) -> Any:
        from asyncua.crypto import security_policies
        cls = getattr(security_policies, POLICIES[self.s.policy], None)
        if cls is None:
            raise LinkError(f"this asyncua has no class for the policy {self.s.policy}", kind="refused")
        return cls

    def _install_security(self, client: Any, policy_cls: Any, server_cert: Any, client_cert: Any) -> None:
        """What `Client.set_security` does, with our key as a handle in place of key text: the policy object takes the
        server's certificate, ours and the handle, and the client's own secure channel is set from it. (asyncua 1.x and 2.x
        build the policy the same way; 2.x adds an optional certificate chain, which a recipe does not use.)"""
        from asyncua.crypto import uacrypto
        ua = self._ua
        uacrypto.check_certificate(client_cert, client.application_uri, "localhost")
        client.security_policy = policy_cls(server_cert, client_cert, self.s.key, ua.MessageSecurityMode.SignAndEncrypt)
        client.uaclient.set_security(client.security_policy)

    async def close(self) -> None:
        client, self._client, self._sub = self._client, None, None
        if client is not None:
            try:
                await asyncio.wait_for(client.disconnect(), timeout=5)
            except BaseException:  # noqa: BLE001 - closing a session that is already gone is not a failure
                pass

    # health ------------------------------------------------------------------

    async def check(self, timeout_s: float = 5.0) -> None:
        """Raises LinkError when the session is not answering."""
        if self._client is None:
            raise LinkError("no session", kind="lost")
        try:
            await asyncio.wait_for(self._client.check_connection(), timeout=timeout_s)
        except asyncio.CancelledError:
            raise
        except BaseException as e:  # noqa: BLE001
            raise LinkError(f"the session stopped answering ({type(e).__name__})", kind="lost") from None

    async def server_started(self) -> Optional[datetime]:
        ua = self._ua
        node = self._client.get_node(ua.ObjectIds.Server_ServerStatus_StartTime)
        return _utc(await asyncio.wait_for(node.read_value(), timeout=self.s.timeout_s))

    # nodes -------------------------------------------------------------------

    def _node_id(self, ref: NodeRef) -> Any:
        ua = self._ua
        if ref.ns_uri is not None:
            if ref.ns_uri not in self._namespaces:
                raise LinkError(f"the server has no namespace {ref.ns_uri!r} (its namespaces are named by URI)", kind="failed")
            idx = self._namespaces.index(ref.ns_uri)
        else:
            idx = ref.ns_index or 0
        return ua.NodeId.from_string(f"ns={idx};{ref.kind}={ref.ident}")

    def _ns_uri(self, idx: int) -> Optional[str]:
        return self._namespaces[idx] if 0 <= idx < len(self._namespaces) else None

    async def inspect(self, items: Mapping[str, NodeRef]) -> Dict[str, NodeInfo]:
        """For the deny list at connect time: each node's browse name, its type, EVERY node above it (all its parents along
        hierarchical references, up the whole way, at most MAX_PARENT_NODES), and its data type. A node the server does not
        know is `exists=False` (not there yet, not refused). One node the server will not show gets its own `problem` and
        the others are still read. What could not be read of a parent or of the type is named in `unread`."""
        ua = self._ua
        out: Dict[str, NodeInfo] = {}
        refs_cache: Dict[str, Any] = {}                   # the references above a node, read once for the whole call
        for name, ref in items.items():
            try:
                nid = self._node_id(ref)
            except LinkError:
                out[name] = NodeInfo(name=name, exists=False)
                continue
            node = self._client.get_node(nid)
            try:
                bn = await self._within(node.read_browse_name())
            except ua.UaStatusCodeError as e:
                if getattr(e, "code", None) in (ua.StatusCodes.BadNodeIdUnknown, ua.StatusCodes.BadNodeIdInvalid):
                    out[name] = NodeInfo(name=name, exists=False)
                else:
                    out[name] = NodeInfo(name=name, problem=_word(ua, e))
                continue
            except asyncio.TimeoutError:
                raise LinkError(f"reading {ref.text} timed out", kind="lost") from None
            except ua.UaError as e:
                out[name] = NodeInfo(name=name, problem=_word(ua, e))
                continue
            unread: List[str] = []
            type_name = type_ns = None
            try:
                td = await self._within(node.read_type_definition())
                if td is not None:
                    tn = await self._within(self._client.get_node(td).read_browse_name())
                    type_name, type_ns = tn.Name, self._ns_uri(tn.NamespaceIndex)
            except (ua.UaError, asyncio.TimeoutError) as e:
                unread.append(f"its type ({_word(ua, e)})")
            parents, above_unread = await self._ancestors(node, refs_cache)
            unread.extend(above_unread)
            dtype, dtype_problem = None, None
            try:
                dt = await self._within(node.read_data_type())
                dtype = (await self._within(self._client.get_node(dt).read_browse_name())).Name
            except (ua.UaError, asyncio.TimeoutError) as e:
                if getattr(e, "code", None) != ua.StatusCodes.BadAttributeIdInvalid:       # an object has no data type
                    dtype_problem = _word(ua, e)
            out[name] = NodeInfo(name=name, browse_name=bn.Name, namespace_uri=self._ns_uri(bn.NamespaceIndex),
                                 type_name=type_name, type_namespace_uri=type_ns, parents=tuple(parents), data_type=dtype,
                                 unread=tuple(unread), data_type_problem=dtype_problem)
        return out

    async def _within(self, coro: Any) -> Any:
        return await asyncio.wait_for(coro, timeout=self.s.timeout_s)

    async def _ancestors(self, node: Any, cache: Dict[str, Any]) -> Tuple[List[Tuple[str, Optional[str]]], List[str]]:
        """Every node above `node` along hierarchical references (a node can have several parents, and the device models
        have two as a rule), nearest first, with what could not be read."""
        ua = self._ua
        seen = {node.nodeid.to_string()}
        queue: "collections.deque[Any]" = collections.deque([node])
        out: List[Tuple[str, Optional[str]]] = []
        unread: List[str] = []
        while queue:
            cur = queue.popleft()
            key = cur.nodeid.to_string()
            if key not in cache:
                try:
                    cache[key] = await self._within(cur.get_references(refs=ua.ObjectIds.HierarchicalReferences,
                                                                       direction=ua.BrowseDirection.Inverse))
                except (ua.UaError, asyncio.TimeoutError) as e:
                    cache[key] = e
            got = cache[key]
            if isinstance(got, BaseException):
                unread.append(f"what is above {key} ({_word(ua, got)})")
                continue
            for r in got:
                pid = r.NodeId
                pkey = pid.to_string()
                if pkey in seen:
                    continue
                seen.add(pkey)
                if pid.NamespaceIndex == 0 and pid.Identifier in STANDARD_FOLDERS:
                    continue                   # Root, Objects, Types, Views: everything sits under them, they say nothing
                if len(out) >= MAX_PARENT_NODES:
                    unread.append(f"more than {MAX_PARENT_NODES} nodes lie above it: the rest were not read")
                    return out, unread
                out.append((r.BrowseName.Name, self._ns_uri(r.BrowseName.NamespaceIndex)))
                queue.append(self._client.get_node(pid))
        return out, unread

    # reading -----------------------------------------------------------------

    async def subscribe(self, items: Sequence[Item], publishing_ms: float,
                        on_change: Callable[[Change], None], on_status: Callable[[str], None]) -> Dict[str, str]:
        """A subscription, and a monitored item per node with its own sampling interval, queue and dead band. Called again on
        the same session it ADDS nodes to the subscription that stands. Returns the nodes the server would not monitor, each
        with the server's own word ({name: "BadAttributeIdInvalid"}): one node refused never stops the others."""
        ua = self._ua
        link = self

        class Handler:
            def datachange_notification(self, node: Any, val: Any, data: Any) -> None:
                name = link._names.get(node.nodeid.to_string())
                if name is None:
                    return
                dv = data.monitored_item.Value
                code = dv.StatusCode
                value = int(getattr(code, "value", 0))
                on_change(Change(name=name, value=to_json(val), status=str(getattr(code, "name", value)), status_code=value,
                                 source_time=_utc(dv.SourceTimestamp), server_time=_utc(dv.ServerTimestamp),
                                 overflow=(value & OVERFLOW_BITS) == OVERFLOW_BITS))

            def status_change_notification(self, status: Any) -> None:
                on_status(f"the subscription's status changed to {getattr(getattr(status, 'Status', None), 'name', 'a bad status')}")

        if self._sub is None:
            params = ua.CreateSubscriptionParameters()
            params.RequestedPublishingInterval = float(publishing_ms)
            params.RequestedLifetimeCount = 60
            params.RequestedMaxKeepAliveCount = 10
            params.MaxNotificationsPerPublish = 0
            params.PublishingEnabled = True
            params.Priority = 0
            self._names = {}
            self._sub = await asyncio.wait_for(self._client.create_subscription(params, Handler()), timeout=self.s.timeout_s)
        refused: Dict[str, str] = {}
        for it in items:
            nid = self._node_id(it.ref)
            self._names[nid.to_string()] = it.name
            node = self._client.get_node(nid)
            mfilter = None
            if it.deadband is not None:
                kind, value = it.deadband
                mfilter = ua.DataChangeFilter(Trigger=ua.DataChangeTrigger.StatusValue,
                                              DeadbandType=ua.DeadbandType.Absolute if kind == "absolute" else ua.DeadbandType.Percent,
                                              DeadbandValue=float(value))
            try:
                handle = await asyncio.wait_for(
                    self._sub._subscribe(node, ua.AttributeIds.Value, mfilter=mfilter, queuesize=it.queue_size,
                                         sampling_interval=float(it.sampling_ms)), timeout=self.s.timeout_s)
            except ua.UaError as e:
                refused[it.name] = _word(ua, e)
                self._names.pop(nid.to_string(), None)
                continue
            if isinstance(handle, ua.StatusCode) or not isinstance(handle, int):
                refused[it.name] = str(getattr(handle, "name", handle))
                self._names.pop(nid.to_string(), None)
        return refused

    # writing (the sink) --------------------------------------------------------

    async def write(self, ref: NodeRef, value: Any) -> None:
        ua = self._ua
        node = self._client.get_node(self._node_id(ref))
        vt = await asyncio.wait_for(node.read_data_type_as_variant_type(), timeout=self.s.timeout_s)
        if vt in (ua.VariantType.Float, ua.VariantType.Double):
            raise LinkError(f"{ref.text} is a {vt.name}: a park request is a flag, a code or a text, never a number with a "
                            "fraction (a set point)", kind="refused")
        await asyncio.wait_for(node.write_value(ua.DataValue(ua.Variant(value, vt))), timeout=self.s.timeout_s)

    async def call(self, obj: NodeRef, method: NodeRef, args: Sequence[Any]) -> Any:
        ua = self._ua
        parent = self._client.get_node(self._node_id(obj))
        mnode = self._client.get_node(self._node_id(method))
        variants: List[Any] = []
        try:
            props = await asyncio.wait_for(mnode.get_child("0:InputArguments"), timeout=self.s.timeout_s)
            declared = await asyncio.wait_for(props.read_value(), timeout=self.s.timeout_s)
        except (ua.UaError, asyncio.TimeoutError):
            declared = []
        for i, a in enumerate(args):
            vt = _variant_type(ua, declared[i].DataType) if i < len(declared) else None
            variants.append(ua.Variant(a, vt) if vt is not None else a)
        return await asyncio.wait_for(parent.call_method(mnode, *variants), timeout=self.s.timeout_s)


def _is_security_failure(e: BaseException) -> bool:
    text = f"{type(e).__name__} {e}".lower()
    return any(w in text for w in ("security", "certificate", "badsecuritychecksfailed", "baduser", "badidentity", "decrypt", "signature"))
