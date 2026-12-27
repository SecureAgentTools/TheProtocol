"""89-MT10, 89-MT12: the tester ships in production's image too, so a flow that makes an account or moves units says so in
its own row ("makes": True), and the runner asks the target before it starts such a flow whether it states "sandbox"
(contracts/flow_guard.py, tests/test_mcp_flow_guard_89mt12.py). Held here for every flow, so that a new one cannot forget it.

The search reads the code a flow can reach, from its runner on: what it makes or moves, and whether it asks sandbox_stated by
itself. Every flow it finds making or moving says "makes"; a flow that says it and makes nothing is red too, so the word stays
true. Before 89-MT12, NOT_ASKING listed 56 flows that made or moved without asking; the guard asks for them now.
"""
import dataclasses
import dis
import importlib
import inspect
import re

from agentvault_registry.api_tests.contracts.earned_agent_public import sandbox_stated
from agentvault_registry.api_tests.contracts.earned_fixtures import Throwaways
from agentvault_registry.api_tests.contracts.mcp_admin_lifecycles import ADMIN_LIFECYCLES
from agentvault_registry.api_tests.contracts.mcp_lifecycles import LIFECYCLES
from agentvault_registry.api_tests.contracts.earned_ad_pair_last import LAST_LIFECYCLES
from agentvault_registry.api_tests.contracts.flow_guard import MAKES

PACKAGE = "agentvault_registry."
MAKING_CALLS = {"developer", "mint_throwaway"}
MAKING = re.compile(r"^(theprotocol_)?(authRegister|submitOnboardRegister|createAgent|importAgent|cloneAgent)$"
                    r"|/api/v1/auth/register|/api/v1/onboard/register")
MOVING = re.compile(r"^(theprotocol_)?(transferUnits|smartSend|lockUnits|authorizePayment|releasePayment|settlePayment|"
                    r"guildPostOrder|placeAgoraOrder|buyAgoraLaunch|depositReputationBond|tegSystemTransfer|"
                    r"tegCrossRegistryTransferDirect|purchaseWorkflowTemplate|purchaseContractTemplate|"
                    r"purchasePipelineTemplate|approveFunding|declareAgoraDistribution|bridgeTransfer)$"
                    r"|fund-agent|/teg/transfer|cross-registry-transfer|reputation-bond/backstop")

def _ours(obj) -> bool:
    return str(getattr(obj, "__module__", "")).startswith(PACKAGE)


def _codes(code):
    yield code
    for const in code.co_consts:
        if inspect.iscode(const):
            yield from _codes(const)


def reach(runner):
    """(what it makes or moves, whether it asks) over everything the runner can call inside the registry's package. The
    compiled code is read, so closures, lambdas, local imports and generated methods need no special case."""
    todo, seen, classes, called = [runner], set(), [], set()
    found, asks = set(), False

    def look(value):
        if inspect.isfunction(value) or inspect.isclass(value):
            if _ours(value):
                todo.append(value)
        elif isinstance(value, str) and " " not in value:      # a sentence that names a path is no call of it
            for kind, pattern in (("account", MAKING), ("units", MOVING)):
                if pattern.search(value):
                    found.add(f"{kind}: {value[-48:]}")
        elif id(value) not in seen and (isinstance(value, (dict, list, tuple, set, frozenset)) or dataclasses.is_dataclass(value)):
            seen.add(id(value))           # a table of makers: its functions are in reach, its names are no call of theirs
            parts = (value.values() if isinstance(value, dict) else value if not dataclasses.is_dataclass(value)
                     else [getattr(value, f.name) for f in dataclasses.fields(value)])
            for part in parts:
                if not isinstance(part, str):
                    look(part)

    def read(function):
        names = function.__globals__
        for cell in function.__closure__ or ():
            look(cell.cell_contents)
        for code in _codes(function.__code__):
            modules, owner = [], None
            for step in dis.get_instructions(code):
                name, value = step.opname, step.argval
                if name in ("LOAD_GLOBAL", "LOAD_NAME"):
                    look(names.get(value))
                    owner = names.get(value)
                    continue
                if name == "IMPORT_NAME" and str(value).startswith(PACKAGE):
                    modules.append(importlib.import_module(value))
                elif name == "IMPORT_FROM" and modules:
                    look(getattr(modules[-1], value, None))
                elif name in ("LOAD_ATTR", "LOAD_METHOD"):
                    called.add(value)
                    for module in [*modules, owner]:
                        if inspect.ismodule(module) and str(module.__name__).startswith(PACKAGE):
                            look(getattr(module, value, None))
                    if value in MAKING_CALLS:
                        found.add(f"account: .{value}")
                elif name.startswith("LOAD_CONST") and value != function.__doc__:
                    for const in value if isinstance(value, (tuple, frozenset)) else [value]:
                        if isinstance(const, str):
                            look(const)
                owner = None

    while todo:
        while todo:
            obj = todo.pop()
            if obj is sandbox_stated:
                asks = True
            elif id(obj) not in seen:
                seen.add(id(obj))
                if inspect.isclass(obj):
                    classes.append(obj)
                    if inspect.isfunction(obj.__dict__.get("__init__")):
                        todo.append(obj.__dict__["__init__"])
                else:
                    read(obj)
        # a method of a class in reach counts once its name is called somewhere in reach
        todo.extend(f for c in classes for n, f in vars(c).items()
                    if n in called and inspect.isfunction(f) and id(f) not in seen)
    return found, asks


FLOWS = [*LIFECYCLES, *ADMIN_LIFECYCLES, *LAST_LIFECYCLES]     # every flow a runner starts (flow_guard.start)


def survey(flows=None):
    """{flow name: (what it makes or moves, whether it asks by itself)}"""
    return {lc["name"]: reach(lc["runner"]) for lc in (FLOWS if flows is None else flows)}


SURVEY = survey()


def unmarked(flows, found_by_name):
    """{name: what it makes or moves} for each flow that makes or moves and does not say "makes"."""
    return {lc["name"]: sorted(found_by_name[lc["name"]][0])[:4] for lc in flows
            if found_by_name[lc["name"]][0] and lc.get(MAKES) is not True}


def idle(flows, found_by_name):
    """The flows that say "makes" and make or move nothing the search can find."""
    return sorted(lc["name"] for lc in flows if lc.get(MAKES) and not found_by_name[lc["name"]][0])


def test_the_flow_names_are_unique():
    names = [lc["name"] for lc in FLOWS]
    assert len(names) == len(set(names)), "two flows of one name: the survey and the guard's row could not tell them apart"


def test_every_flow_that_makes_or_moves_says_so():
    assert not unmarked(FLOWS, SURVEY), (f'these make an account or move units and their row does not say "{MAKES}": True, '
                                         f"so the guard would start them on any target: {unmarked(FLOWS, SURVEY)}")


def test_a_flow_that_says_makes_makes_something():
    assert not idle(FLOWS, SURVEY), f'these say "{MAKES}" and the search finds nothing they make or move: {idle(FLOWS, SURVEY)}'


def test_the_counts_as_measured_on_the_tip():
    makers = [lc for lc in FLOWS if lc.get(MAKES)]
    assert len(FLOWS) >= 174 and len(makers) >= 80, (len(FLOWS), len(makers))


def test_a_maker_without_the_word_is_found_and_a_reader_with_it_too():
    maker = {"name": "probe_makes", "runner": _makes_without_asking}
    reader = {"name": "probe_reads", "runner": _only_reads, MAKES: True}
    found = survey([maker, reader])
    assert list(unmarked([maker, reader], found)) == ["probe_makes"]
    assert idle([maker, reader], found) == ["probe_reads"]
    assert not unmarked([dict(maker, **{MAKES: True})], found) and not idle([dict(reader, **{MAKES: False})], found)


async def _makes_without_asking(rpc, parse, bag, outcomes):
    own = Throwaways(rpc, parse, bag, "probe")
    await own.developer("a")


async def _asks_first(rpc, parse, bag, outcomes):
    if sandbox_stated(True, 200, {})[0]:
        await rpc("theprotocol_transferUnits", {})


async def _only_reads(rpc, parse, bag, outcomes):
    """It names transferUnits and createAgent here, in words only."""
    await rpc("theprotocol_getMyBalance", {})


def test_the_search_finds_what_it_must():
    assert reach(_makes_without_asking)[0] and not reach(_makes_without_asking)[1]
    assert reach(_asks_first) == ({"units: theprotocol_transferUnits"}, True)
    assert reach(_only_reads) == (set(), False)
    for name in ("earn_compared_mine", "earn_compared_doors", "earn_compared_held", "earn_compared_market"):
        found, asks = SURVEY[name]
        assert found and asks, name
