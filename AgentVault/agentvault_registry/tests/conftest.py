"""V0686 86-PJ: the state a test leaves in `core/mtls_auth` is the test's own, and ends with it.

`core/mtls_auth` keeps process-wide state: the binding (armed, the holds read, the last try), the partner trust domains, the
peer trust copy and its clock. Several tests arm or fill it, and one of them (tests/test_partner_binding_holds_v0685_db.py)
left a worker armed holding two trust domains, which refused every good certificate of the tests that ran next in that worker:
tests/test_cert_chain_verification.py and tests/test_registry_proxy_trust.py failed in the whole run of 2026-12-15 and passed
alone, and the same order can produce it again whenever another test does what that one did.

So every test is run between a snapshot and a restore of that module's data names (numbers, strings, sets, tuples; the
containers in place, since callers hold them). The restore runs after the test's own fixtures have been undone, so it
also covers a monkeypatch that was taken AFTER the value changed (it would put back the changed value). A module this
process had not imported when the test began is not imported here (a test may set the environment before its first
import): its binding names are put back to the values the module is born with when the test ended.
"""
from __future__ import annotations

import sys

import pytest

_MODULE = "agentvault_registry.core.mtls_auth"
_PLAIN = (bool, int, float, str, bytes, type(None), frozenset, tuple)
# what the module holds when it has just been imported, for a module this process first imported inside a test
_BORN = {"_BINDING_HOLDS": frozenset, "_BINDING_READ_STARTED": lambda: 0.0, "_BINDING_LAST_TRY": lambda: 0.0,
         "_BINDING_LAST_ERROR": lambda: "", "_BINDING_ARMED": lambda: False, "_BINDING_WARNED": dict,
         "_PARTNER_BINDING_DOMAINS": frozenset, "_PARTNER_TRUST_DOMAINS": frozenset}


def _snapshot(mod):
    plain, held = {}, {}
    for name, value in list(vars(mod).items()):
        if name.startswith("__"):
            continue
        if isinstance(value, _PLAIN):
            plain[name] = value
        elif isinstance(value, (dict, list, set)):
            held[name] = (value, type(value)(value))
    return plain, held


def _restore(mod, snapshot):
    plain, held = snapshot
    for name, value in plain.items():
        if getattr(mod, name, value) is not value:
            setattr(mod, name, value)
    for name, (obj, copy) in held.items():
        if getattr(mod, name, None) is not obj:
            setattr(mod, name, obj)
        if isinstance(obj, dict):
            obj.clear()
            obj.update(copy)
        elif isinstance(obj, list):
            obj[:] = copy
        else:
            obj.clear()
            obj.update(copy)


@pytest.fixture(autouse=True)
def _mtls_auth_state_ends_with_the_test():
    mod = sys.modules.get(_MODULE)
    before = _snapshot(mod) if mod is not None else None
    yield
    mod = sys.modules.get(_MODULE)
    if mod is None:
        return
    if before is not None:
        _restore(mod, before)
        return
    for name, born in _BORN.items():
        if hasattr(mod, name):
            setattr(mod, name, born())


_CRAWL_ROWS = "agentvault_registry.core.crawl_rows"
_CRAWL_ROWS_STATE = ("_hosts", "_ever_read", "_read_at")


@pytest.fixture(autouse=True)
def _a_fan_out_test_does_not_dial_the_node_it_writes_a_row_for(request):
    """V0688 87-CR: the card fan-out asks a node once (core/crawl_reach.reached) before it writes a row for it. A test of the fan-out's
    card and name rules answers its peer with one stand-in for every route, so the node reads as reached unless the test says otherwise;
    the tests of the reach rule itself (tests/test_crawl_*) run the real check.

    This fixture asks for NO other fixture: it patches with a MonkeyPatch of its own. A conftest autouse fixture that asks for the
    `monkeypatch` fixture shares it with the test, and brings it up before every autouse fixture of a test module (conftest ones come
    first), so pytest undoes it AFTER them: a module that checks the process environment at its own teardown
    (tests/test_reference_docs_v0669.py) or puts mtls_auth's state back (the fixture above) then runs its check before monkeypatch has put
    its values back (run 4865 failed three tests of the whole suite that way)."""
    if request.node.path.name.startswith("test_crawl_"):
        yield
        return

    async def _reached(base_url, **_kw):
        return True
    from agentvault_registry.core import crawl_reach
    patch = pytest.MonkeyPatch()
    patch.setattr(crawl_reach, "reached", _reached)
    try:
        yield
    finally:
        patch.undo()


@pytest.fixture(autouse=True)
def _a_stand_in_resolver_does_not_make_the_host_its_own_address(request):
    """V0688 87-CR: the outbound guard asks core/own_addresses which addresses are this host's own, and the answer comes from a lookup of
    PUBLIC_HOSTNAME. A test of a call site patches the resolver with one stand-in answer for EVERY name, so that lookup would read the
    stand-in as this host's address and the guard would refuse the call site's own destination on any port but 443 and 8443. The lookup
    answers nothing here; the tests of the own-address rule (tests/test_own_address*) run the real one.

    This fixture asks for NO other fixture (see the fan-out fixture above)."""
    if request.node.path.name.startswith("test_own_address"):
        yield
        return
    from agentvault_registry.core import own_addresses

    async def _nothing(_name):
        return []
    patch = pytest.MonkeyPatch()
    patch.setattr(own_addresses, "_lookup", _nothing)
    own_addresses.reset()
    try:
        yield
    finally:
        patch.undo()
        own_addresses.reset()


@pytest.fixture
def announced(monkeypatch):
    """V0688 87-CR: the words the writers of a peer row sent to the other workers (core/crawl_rows.announce): one entry each; the real
    announce still runs."""
    from agentvault_registry.core import crawl_rows
    calls = []
    real = crawl_rows.announce

    async def spy():
        calls.append(1)
        await real()
    monkeypatch.setattr(crawl_rows, "announce", spy)
    return calls


@pytest.fixture(autouse=True)
def _a_call_site_test_reads_no_peer_rows():
    """V0688 87-CR: a peer client in mode `row` asks core/crawl_rows, for each request, whether the host belongs to a row a crawl wrote, and
    the answer comes from a copy of the peer rows. A test of a call site hands the client a fake connection layer and no rows: the copy is
    empty and held, nothing is read, every host is an administrator's (the answer an operator-mode client gave). A test of the decision
    itself (tests/test_crawl_rows_v0688*.py) sets the state it needs."""
    mod = sys.modules.get(_CRAWL_ROWS)
    before = {name: getattr(mod, name) for name in _CRAWL_ROWS_STATE} if mod is not None else None
    if mod is not None:
        mod._hosts, mod._ever_read, mod._read_at = frozenset(), True, float("inf")
    yield
    mod = sys.modules.get(_CRAWL_ROWS)
    if mod is None:
        return
    if before is not None:
        for name, value in before.items():
            setattr(mod, name, value)
    else:
        mod._hosts, mod._ever_read, mod._read_at = frozenset(), False, 0.0
