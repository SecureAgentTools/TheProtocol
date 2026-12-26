"""87-OU, after the lead's read: what the OPC UA link reads about a node, against a stub of asyncua's node API.

The link is the only part of the proxy that talks to asyncua. These cases drive its `inspect`, `subscribe` and `write`
against a small graph of stub nodes (no network, no asyncua), so the rules that were wrong on the first cut are pinned
without the library: every parent of a node, not the first; a parent that cannot be read is named, not forgotten; one
node the server will not show or monitor does not stop the others. The same against a real server process is in
tests/test_proxy_opcua_server.py.
"""
from __future__ import annotations

import asyncio
import enum
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

from theprotocol.proxy.opcua import guard
from theprotocol.proxy.opcua.link import AsyncuaLink, Item, LinkError, LinkSettings, MAX_PARENT_NODES

NS = ["http://opcfoundation.org/UA/", "urn:plant:press"]
CODES = {"BadNodeIdUnknown": 0x80340000, "BadNodeIdInvalid": 0x80330000, "BadAttributeIdInvalid": 0x80350000,
         "BadUserAccessDenied": 0x801F0000, "BadFilterNotAllowed": 0x80450000}
NAMES = {v: k for k, v in CODES.items()}


class UaError(Exception):
    pass


class UaStatusCodeError(UaError):
    def __init__(self, name: str):
        super().__init__(name)
        self.code = CODES[name]


class StatusCode:
    def __init__(self, code: int = 0):
        self.code, self.name = code, NAMES.get(code, "Good")


class NodeId:
    def __init__(self, ns: int, ident: Any):
        self.NamespaceIndex, self.Identifier = ns, ident

    def to_string(self) -> str:
        return f"ns={self.NamespaceIndex};{'i' if isinstance(self.Identifier, int) else 's'}={self.Identifier}"

    @staticmethod
    def from_string(text: str) -> "NodeId":
        ns, rest = text.split(";", 1)
        kind, ident = rest.split("=", 1)
        return NodeId(int(ns[3:]), int(ident) if kind == "i" else ident)


class VariantType(enum.Enum):
    Boolean = 1
    Int32 = 6
    Float = 10
    Double = 11


UA = SimpleNamespace(
    UaError=UaError, UaStatusCodeError=UaStatusCodeError, StatusCode=StatusCode, NodeId=NodeId, VariantType=VariantType,
    StatusCodes=SimpleNamespace(**CODES), ObjectIds=SimpleNamespace(HierarchicalReferences=33),
    BrowseDirection=SimpleNamespace(Inverse="inverse"), AttributeIds=SimpleNamespace(Value=13),
    CreateSubscriptionParameters=lambda: SimpleNamespace(), DataChangeFilter=lambda **kw: SimpleNamespace(**kw),
    DataChangeTrigger=SimpleNamespace(StatusValue=1), DeadbandType=SimpleNamespace(Absolute=1, Percent=2),
    DataValue=lambda v: v, Variant=lambda v, t: (v, t))


class Graph:
    """The nodes of a stub server: id text -> facts. `errors` makes one call on one node raise a status."""

    def __init__(self) -> None:
        self.nodes: Dict[str, Dict[str, Any]] = {}
        self.errors: Dict[tuple, str] = {}
        self.reads: List[str] = []                       # every get_references call, by node id
        self.written: List[Any] = []

    def add(self, ident: str, browse: str, *, parents: tuple = (), ns: int = 1, type_id: Optional[str] = "i=2368",
            datatype: Optional[str] = "i=1", variable_type: Any = VariantType.Boolean) -> str:
        key = f"ns={ns};s={ident}" if not ident.startswith("i=") else f"ns={ns};{ident}"
        self.nodes[key] = {"browse": (browse, ns), "parents": list(parents), "type": type_id, "datatype": datatype, "vt": variable_type}
        return key


class StubNode:
    def __init__(self, graph: Graph, nodeid: NodeId):
        self.g, self.nodeid = graph, nodeid

    def _fact(self, call: str) -> Dict[str, Any]:
        key = self.nodeid.to_string()
        if (key, call) in self.g.errors:
            raise UaStatusCodeError(self.g.errors[(key, call)])
        if key not in self.g.nodes:
            if self.nodeid.NamespaceIndex == 0:
                return {"browse": ({84: "Root", 85: "Objects", 86: "Types", 87: "Views", 1: "Boolean", 2368: "BaseDataVariableType"}
                                   .get(self.nodeid.Identifier, "Std"), 0), "parents": [], "type": None, "datatype": None}
            raise UaStatusCodeError("BadNodeIdUnknown")
        return self.g.nodes[key]

    async def read_browse_name(self):
        name, ns = self._fact("browse")["browse"]
        return SimpleNamespace(Name=name, NamespaceIndex=ns)

    async def read_type_definition(self):
        t = self._fact("type")["type"]
        return None if t is None else NodeId.from_string("ns=0;" + t)

    async def read_data_type(self):
        d = self._fact("datatype")["datatype"]
        if d is None:
            raise UaStatusCodeError("BadAttributeIdInvalid")
        return NodeId.from_string("ns=0;" + d)

    async def get_references(self, refs=None, direction=None):
        self.g.reads.append(self.nodeid.to_string())
        fact = self._fact("refs")
        out = []
        for pk in fact["parents"]:
            pid = NodeId.from_string(pk)
            name, ns = (self.g.nodes[pk]["browse"] if pk in self.g.nodes
                        else ({84: "Root", 85: "Objects"}.get(pid.Identifier, "Std"), 0))
            out.append(SimpleNamespace(NodeId=pid, BrowseName=SimpleNamespace(Name=name, NamespaceIndex=ns)))
        return out

    async def read_data_type_as_variant_type(self):
        return self._fact("vt")["vt"]

    async def write_value(self, v):
        self.g.written.append((self.nodeid.to_string(), v))


class StubClient:
    def __init__(self, graph: Graph):
        self.g = graph
        self.subs: List[Any] = []
        self.refuse: Dict[str, str] = {}

    def get_node(self, nodeid: Any) -> StubNode:
        return StubNode(self.g, nodeid)

    async def create_subscription(self, params, handler):
        sub = SimpleNamespace(handler=handler, monitored=[], client=self)

        async def _subscribe(node, attr, mfilter=None, queuesize=0, sampling_interval=0.0):
            key = node.nodeid.to_string()
            if key in self.refuse:
                raise UaStatusCodeError(self.refuse[key])
            sub.monitored.append((key, mfilter, queuesize, sampling_interval))
            return len(sub.monitored)
        sub._subscribe = _subscribe
        self.subs.append(sub)
        return sub


def _link(graph: Graph) -> AsyncuaLink:
    link = AsyncuaLink(LinkSettings("opc.tcp://x:4840/p", "urn:x", "Basic256Sha256", "", (), None, timeout_s=2.0))
    link._client, link._ua, link._namespaces = StubClient(graph), UA, list(NS)
    return link


def _ref(ident: str) -> guard.NodeRef:
    return guard.parse_node(f"nsu=urn:plant:press;{ident}")


OBJECTS = "ns=0;i=85"


# ── every parent, up the whole way ──────────────────────────────────────────────────

async def test_a_node_with_two_parents_is_known_by_both_whichever_the_server_names_first():
    g = Graph()
    press = g.add("Press1", "Press1", parents=(OBJECTS,))
    cell = g.add("SafetyCell", "SafetyController", parents=(OBJECTS,))
    g.add("Door", "Door", parents=(press, cell))
    g.add("Gate", "Gate", parents=(cell, press))
    info = await _link(g).inspect({"door": _ref("s=Door"), "gate": _ref("s=Gate")})
    assert [p for p, _ in info["door"].parents] == ["Press1", "SafetyController"]
    assert [p for p, _ in info["gate"].parents] == ["SafetyController", "Press1"]
    assert info["door"].unread == () and info["gate"].unread == ()
    for k in ("door", "gate"):                              # and the deny list sees the safety controller in both
        assert any(guard.deny_reason(name) for name, _ in info[k].parents)


async def test_the_nodes_above_a_node_are_read_up_the_whole_way_nearest_first_and_each_only_once():
    g = Graph()
    plant = g.add("Plant", "Plant", parents=(OBJECTS,))
    line = g.add("Line3", "Line3", parents=(plant,))
    cell = g.add("Cell", "Cell", parents=(line, plant))          # two ways up to Plant: a diamond
    press = g.add("Press1", "Press1", parents=(cell,))
    g.add("Parts", "Parts", parents=(press,))
    g.add("State", "State", parents=(press,))
    link = _link(g)
    info = await link.inspect({"parts": _ref("s=Parts"), "state": _ref("s=State")})
    assert [p for p, _ in info["parts"].parents] == ["Press1", "Cell", "Line3", "Plant"]
    assert [p for p, _ in info["state"].parents] == ["Press1", "Cell", "Line3", "Plant"]
    assert info["parts"].parents[0][1] == "urn:plant:press"
    assert len(g.reads) == len(set(g.reads)), g.reads          # the references above a node are asked once for the whole call


async def test_the_standard_folders_are_not_parents():
    g = Graph()
    g.add("Press1", "Press1", parents=(OBJECTS, "ns=0;i=84"))
    info = await _link(g).inspect({"p": _ref("s=Press1")})
    assert info["p"].parents == () and info["p"].unread == ()


async def test_only_so_many_nodes_above_a_node_are_read_and_the_rest_is_said_to_be_unread():
    g = Graph()
    above = [g.add(f"P{i}", f"P{i}", parents=(OBJECTS,)) for i in range(MAX_PARENT_NODES + 6)]
    g.add("Leaf", "Leaf", parents=tuple(above))
    info = (await _link(g).inspect({"leaf": _ref("s=Leaf")}))["leaf"]
    assert len(info.parents) == MAX_PARENT_NODES
    assert any(f"more than {MAX_PARENT_NODES}" in u for u in info.unread)


async def test_a_parent_that_may_not_be_browsed_is_named_not_forgotten_and_the_others_are_still_read():
    g = Graph()
    cell = g.add("Cell", "Cell", parents=(OBJECTS,))
    press = g.add("Press1", "Press1", parents=(cell,))
    other = g.add("Other", "Other", parents=(OBJECTS,))
    g.add("Parts", "Parts", parents=(press, other))
    g.errors[(cell, "refs")] = "BadUserAccessDenied"
    info = (await _link(g).inspect({"parts": _ref("s=Parts")}))["parts"]
    assert [p for p, _ in info.parents] == ["Press1", "Other", "Cell"]
    assert len(info.unread) == 1 and "BadUserAccessDenied" in info.unread[0] and "ns=1;s=Cell" in info.unread[0]


async def test_a_type_that_may_not_be_read_is_named_not_taken_for_no_type():
    g = Graph()
    g.add("Parts", "Parts", parents=(OBJECTS,))
    g.errors[("ns=1;s=Parts", "type")] = "BadUserAccessDenied"
    info = (await _link(g).inspect({"parts": _ref("s=Parts")}))["parts"]
    assert info.type_name is None and any("its type" in u and "BadUserAccessDenied" in u for u in info.unread)


async def test_a_node_with_no_type_definition_has_nothing_unread():
    g = Graph()
    g.add("Parts", "Parts", parents=(OBJECTS,), type_id=None)
    info = (await _link(g).inspect({"parts": _ref("s=Parts")}))["parts"]
    assert info.unread == () and info.type_name is None


# ── a node the server does not know, will not show, has no data type ───────────────────────

async def test_a_node_the_server_does_not_know_is_not_there_yet_and_one_it_will_not_show_has_its_own_word():
    g = Graph()
    g.add("State", "State", parents=(OBJECTS,))
    g.add("Secret", "Secret", parents=(OBJECTS,))
    g.add("Parts", "Parts", parents=(OBJECTS,))
    g.errors[("ns=1;s=Secret", "browse")] = "BadUserAccessDenied"
    info = await _link(g).inspect({"state": _ref("s=State"), "ghost": _ref("s=Ghost"), "secret": _ref("s=Secret"),
                                   "parts": _ref("s=Parts"), "elsewhere": guard.parse_node("nsu=urn:not-there;s=X")})
    assert info["ghost"].exists is False and info["elsewhere"].exists is False
    assert info["secret"].exists is True and info["secret"].problem == "BadUserAccessDenied"
    assert info["state"].browse_name == "State" and info["parts"].browse_name == "Parts"      # the others were still read
    assert info["state"].problem is None and info["parts"].problem is None


async def test_an_object_has_no_data_type_and_that_is_not_a_problem_but_a_refused_read_is():
    g = Graph()
    g.add("Press1", "Press1", parents=(OBJECTS,), datatype=None)
    g.add("Parts", "Parts", parents=(OBJECTS,), datatype="i=1")
    g.add("Locked", "Locked", parents=(OBJECTS,), datatype="i=1")
    g.errors[("ns=1;s=Locked", "datatype")] = "BadUserAccessDenied"
    info = await _link(g).inspect({"o": _ref("s=Press1"), "p": _ref("s=Parts"), "l": _ref("s=Locked")})
    assert info["o"].data_type is None and info["o"].data_type_problem is None
    assert info["p"].data_type == "Boolean" and info["p"].data_type_problem is None
    assert info["l"].data_type is None and info["l"].data_type_problem == "BadUserAccessDenied"


# ── one node the server will not monitor, and nodes added later ──────────────────────────

def _items(*names: str) -> List[Item]:
    return [Item(name=n, ref=_ref(f"s={n.capitalize()}"), sampling_ms=100, queue_size=5) for n in names]


async def test_one_node_the_server_will_not_monitor_is_returned_with_its_word_and_the_others_are_monitored():
    g = Graph()
    link = _link(g)
    link._client.refuse["ns=1;s=Press"] = "BadAttributeIdInvalid"
    link._client.refuse["ns=1;s=Level"] = "BadFilterNotAllowed"
    refused = await link.subscribe(_items("state", "press", "parts", "level"), 500, lambda c: None, lambda s: None)
    assert refused == {"press": "BadAttributeIdInvalid", "level": "BadFilterNotAllowed"}
    assert [m[0] for m in link._client.subs[0].monitored] == ["ns=1;s=State", "ns=1;s=Parts"]
    assert sorted(link._names.values()) == ["parts", "state"]            # a refused node is not kept as a name to report


async def test_nodes_are_added_to_the_subscription_that_stands_not_to_a_second_one():
    g = Graph()
    link = _link(g)
    assert await link.subscribe(_items("state"), 500, lambda c: None, lambda s: None) == {}
    assert await link.subscribe(_items("parts"), 500, lambda c: None, lambda s: None) == {}
    assert len(link._client.subs) == 1
    assert [m[0] for m in link._client.subs[0].monitored] == ["ns=1;s=State", "ns=1;s=Parts"]
    assert sorted(link._names.values()) == ["parts", "state"]


async def test_a_dead_band_is_passed_to_the_server_per_node():
    g = Graph()
    link = _link(g)
    items = [Item(name="energy", ref=_ref("s=Energy"), sampling_ms=1000, queue_size=3, deadband=("percent", 2.5))]
    await link.subscribe(items, 500, lambda c: None, lambda s: None)
    (_, mfilter, queue, sampling), = link._client.subs[0].monitored
    assert mfilter.DeadbandValue == 2.5 and mfilter.DeadbandType == 2 and queue == 3 and sampling == 1000.0


# ── a park request is never a number with a fraction, at the link too ───────────────────────

@pytest.mark.parametrize("vt,ok", [(VariantType.Double, False), (VariantType.Float, False),
                                   (VariantType.Boolean, True), (VariantType.Int32, True)])
async def test_the_link_writes_a_flag_or_a_code_and_never_a_number_with_a_fraction(vt, ok):
    g = Graph()
    g.add("Request", "Request", parents=(OBJECTS,), variable_type=vt)
    link = _link(g)
    if ok:
        await link.write(_ref("s=Request"), True)
        assert g.written == [("ns=1;s=Request", (True, vt))]
    else:
        with pytest.raises(LinkError) as e:
            await link.write(_ref("s=Request"), 0)
        assert e.value.kind == "refused" and vt.name in e.value.reason and g.written == []
