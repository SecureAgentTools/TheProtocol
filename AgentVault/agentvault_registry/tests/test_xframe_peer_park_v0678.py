"""V0678 78-XF: Sandbox Alpha's unresolved peer references, found and parked.

Read on sbx-alpha (2026-11-28, read only): every xframe_peer_unresolved_total increment was ONE value,
`spiffe://theprotocol.cloud/service/registry-spiffe://sandbox-r.theprotocol.cloud`, the licence identity of sandbox-r (the regulator
frame, an ACTIVE peer row), counted twice per contracts-for-peer pull (the route tries two forms), every six minutes: about 0.4 a
minute against XFramePeerUnresolved's 0.5. No contract carried it. 77-XP resolves it (for the contract mirror's callers); the first
test holds that on sbx-alpha's own rows, through the frame spelling XP mints and the nested one in flight.

The rest is this order's fix: a value that still does not resolve is PARKED in the workers' shared Redis, counted once per park, not
once per attempt; the park doubles each time it ends with the value still unresolved, capped; it is still tried on every call, so a
value that resolves again is taken up at once and drops its park. Without the store every attempt is counted, as before.
RED on XP's tip: no park (every attempt counted).
"""
from __future__ import annotations

import asyncio
import pathlib
import sqlite3
import sys

import pytest

SRC = pathlib.Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from agentvault_registry.services import contract_xframe as xf  # noqa: E402

# sbx-alpha-registry's peer rows for the two sandbox trust domains and sandbox-r's licence, live 2026-11-28 (read only)
PEERS = [
    ("Sandbox Beta", "ACTIVE", "frame", "https://sandbox-b.theprotocol.cloud:8443", None, "sandbox-b.theprotocol.cloud"),
    ("Sandbox Regulator", "INACTIVE", "frame", "https://sandbox-r.theprotocol.cloud", None, "sandbox-r.theprotocol.cloud"),
    ("b1opa", "INACTIVE", "discovered", "https://b1opa.op.theprotocol.cloud:8443", None, "sandbox-b.theprotocol.cloud"),
    ("sandbox-r", "ACTIVE", "frame", "https://sandbox-r.theprotocol.cloud:8443", None, "sandbox-r.theprotocol.cloud"),
    ("sbxbetaop", "ACTIVE", "discovered", "https://sbxbetaop.op.theprotocol.cloud:8443", None, "sandbox-b.theprotocol.cloud"),
]
LICENCES = [("spiffe://sandbox-r.theprotocol.cloud", "frame", "sandbox-r", "active"),
            ("spiffe://sandbox-b.theprotocol.cloud", "frame", "Sandbox Beta", "active")]
NESTED = "spiffe://theprotocol.cloud/service/registry-spiffe://sandbox-r.theprotocol.cloud"     # the value the alert counted
FRAME_SPELLING = "spiffe://theprotocol.cloud/service/frame-registry/sandbox-r.theprotocol.cloud"   # what XP mints since V0677
STRANGER = "spiffe://stranger.example/service/registry"


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def first(self):
        return self._rows[0] if self._rows else None

    def all(self):
        return list(self._rows)


class _Session:
    """The resolver's REAL SQL on sqlite."""

    def __init__(self, peers=PEERS, licences=LICENCES):
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("CREATE TABLE peer_registries (name TEXT, status TEXT, peer_type TEXT, base_url TEXT, spiffe_id TEXT, trust_domain TEXT)")
        self.conn.executemany("INSERT INTO peer_registries VALUES (?,?,?,?,?,?)", peers)
        self.conn.execute("CREATE TABLE federation_licenses (operator_did TEXT, licensee_type TEXT, operator_name TEXT, status TEXT)")
        self.conn.executemany("INSERT INTO federation_licenses VALUES (?,?,?,?)", licences)

    async def execute(self, clause, params=None):
        return _Result(self.conn.execute(str(clause), params or {}).fetchall())


def run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class _Redis:
    """The shared store's three calls, with a clock the test moves (a key past its expiry reads as gone)."""

    def __init__(self):
        self.now, self.kv, self.sets, self.deleted = 0.0, {}, [], []

    async def get(self, key):
        v = self.kv.get(key)
        if v is None or (v[1] is not None and v[1] <= self.now):
            self.kv.pop(key, None)
            return None
        return v[0]

    async def set(self, key, value, ex=None):
        self.kv[key] = (value, self.now + ex if ex else None)
        self.sets.append((key, ex))

    async def delete(self, *keys):
        for k in keys:
            self.kv.pop(k, None)
        self.deleted.append(keys)


@pytest.fixture
def counted(monkeypatch):
    seen = []

    class _Counter:
        def labels(self, **kw):
            seen.append(kw.get("reason"))
            return self

        def inc(self):
            pass
    monkeypatch.setattr(xf, "XFRAME_PEER_UNRESOLVED", _Counter())
    return seen


@pytest.fixture
def store(monkeypatch):
    r = _Redis()

    async def _store():
        return r
    monkeypatch.setattr(xf, "_park_store", _store)
    return r


def resolve(db, value, licence_ok=True):
    return run(xf.resolve_peer_name(db, value, licence_ok=licence_ok))


def test_sandbox_rs_own_value_resolves_on_sbx_alphas_rows_in_either_spelling_and_is_not_counted(counted, store):
    db = _Session()
    assert resolve(db, NESTED) == "sandbox-r"              # the ACTIVE frame row, never the INACTIVE "Sandbox Regulator" ghost
    assert resolve(db, FRAME_SPELLING) == "sandbox-r"
    assert counted == [] and not [k for k, _ex in store.sets]
    # XP's ruling stands: outside the contract mirror a frame licence binds to nobody, by rule, and that is not counted either
    assert resolve(db, NESTED, licence_ok=False) is None and counted == []


def test_an_unresolvable_value_is_counted_once_per_park_and_the_park_doubles_capped(counted, store):
    db = _Session()
    for _ in range(5):                                      # five pulls inside one park: one count
        assert resolve(db, STRANGER) is None
    assert counted == ["unmatched"]
    parks = [ex for k, ex in store.sets if not k.endswith(":n")]
    assert parks == [xf.PARK_BASE_S]
    for want in (2 * xf.PARK_BASE_S, 4 * xf.PARK_BASE_S):   # each park that ends with the value unresolved doubles
        store.now += parks[-1] + 1
        assert resolve(db, STRANGER) is None
        parks = [ex for k, ex in store.sets if not k.endswith(":n")]
        assert parks[-1] == want
    assert counted == ["unmatched"] * 3
    for _ in range(12):                                     # never past the cap
        store.now += parks[-1] + 1
        resolve(db, STRANGER)
        parks = [ex for k, ex in store.sets if not k.endswith(":n")]
    assert parks[-1] == xf.PARK_MAX_S and max(parks) == xf.PARK_MAX_S


def test_a_value_that_resolves_again_is_taken_up_at_once_and_drops_its_park(counted, store):
    gone = _Session(peers=[p for p in PEERS if p[0] != "sbxbetaop"])
    assert resolve(gone, "sbxbetaop") is None and counted == ["unmatched"]
    back = _Session()                                       # the peer row is back: the next call resolves, inside the park
    assert resolve(back, "sbxbetaop") == "sbxbetaop"
    assert store.deleted and store.deleted[-1] == (xf._park_key("sbxbetaop"), xf._park_key("sbxbetaop") + ":n")
    assert resolve(gone, "sbxbetaop") is None              # gone again: a new park, from the first window, counted again
    assert counted == ["unmatched", "unmatched"]
    assert [ex for k, ex in store.sets if not k.endswith(":n")][-1] == xf.PARK_BASE_S


def test_two_spellings_of_one_value_share_its_park(counted, store):
    db = _Session()
    resolve(db, STRANGER)
    resolve(db, STRANGER + "/")                             # the routes try the caller and its rstrip("/"): one value to the park?
    resolve(db, "  " + STRANGER.upper())                    # case and spaces do not make a new value
    assert counted.count("unmatched") == 2                  # a trailing slash is another spelling, counted once more, never per call


def test_without_the_store_every_attempt_is_counted_as_before(counted, monkeypatch):
    async def _none():
        return None
    monkeypatch.setattr(xf, "_park_store", _none)
    db = _Session()
    for _ in range(3):
        resolve(db, STRANGER)
    assert counted == ["unmatched"] * 3


def test_a_store_that_fails_counts_and_never_breaks_resolution(counted, monkeypatch):
    class _Broken:
        async def get(self, key):
            raise ConnectionError("redis went away")

        async def delete(self, *keys):
            raise ConnectionError("redis went away")

    async def _store():
        return _Broken()
    monkeypatch.setattr(xf, "_park_store", _store)
    db = _Session()
    assert resolve(db, STRANGER) is None and counted == ["unmatched"]
    assert resolve(db, "sbxbetaop") == "sbxbetaop"
