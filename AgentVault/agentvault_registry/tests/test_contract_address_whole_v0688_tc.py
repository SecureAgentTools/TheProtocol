"""V0688 87-TC, rule 1: an address that comes from another network counts only as a whole, never by the first part of its host.

`contract_xframe._resolve_peer_name` (and with it every route that reads a caller or a contract's home through `resolve_peer_name`) had a
last branch that took the FIRST LABEL of an address and named the peer that bears it: `https://eu.partner.example` read as this network's
`eu`. Inside one network the labels are unique; across a treaty they are not, and a contract whose provider is homed on a partner's `eu`
would have been couriered to ours.

The statements run for real (sqlite3 speaks the same `:name` placeholders as SQLAlchemy's text()), on peer tables shaped like the live ones.
Pinned:
  - the address of another network whose first label is the name of one of our rows names nobody;
  - an address that differs from its row's only in its port or its path still names the row (the spellings production carries);
  - a row with no address on record answers to no address by its first label;
  - a whole address (the row's own base_url, with or without a port the code knows) names its row as before;
  - `host_of` and `same_host`: case, port, path, a trailing dot, user information, an address with no host, garbage.
RED on the base for the first and the third test; the second, the fourth and the helper tests pass there (the controls) or do not exist.
"""
import asyncio
import pathlib
import sqlite3
import sys

import pytest

SRC = pathlib.Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

COLUMNS = ("name", "status", "peer_type", "base_url", "spiffe_id", "trust_domain")

# shaped like the live tables of 2026-09-10 (test_xframe_peer_trust_domain) plus a frame of a partner root
PEERS = [
    ("eu", "ACTIVE", "frame", "https://eu.theprotocol.cloud:8443", None, "eu.theprotocol.cloud"),
    ("asia", "ACTIVE", "frame", "https://asia.theprotocol.cloud:8443", None, "asia.theprotocol.cloud"),
    ("op-doha", "ACTIVE", "discovered", "https://op-doha.op.theprotocol.cloud", None, "frame-c.theprotocol.cloud"),
    ("op-berlin", "ACTIVE", "cloud_operator", "https://op-berlin.op.theprotocol.cloud:8443", None, "agentvault.com"),
    ("nowhere", "ACTIVE", "direct_peer", None, None, "nowhere.example"),
    ("washington", "ACTIVE", "partner", "https://washington.partner.example:8443", None, "washington.partner.example"),
]


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def first(self):
        return self._rows[0] if self._rows else None

    def all(self):
        return list(self._rows)


class _Session:
    """Just enough AsyncSession to run `await db.execute(text(...), params)` against sqlite."""

    def __init__(self, peers):
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute("CREATE TABLE peer_registries (name TEXT, status TEXT, peer_type TEXT, base_url TEXT, spiffe_id TEXT, trust_domain TEXT)")
        self.conn.executemany("INSERT INTO peer_registries VALUES (?,?,?,?,?,?)", peers)

    async def execute(self, clause, params=None):
        return _Result(self.conn.execute(str(clause), params or {}).fetchall())


def _resolve(value, peers=PEERS):
    from agentvault_registry.services import contract_xframe as xf
    loop = asyncio.get_event_loop_policy().new_event_loop()
    try:
        return loop.run_until_complete(xf.resolve_peer_name(_Session(peers), value))
    finally:
        loop.close()


def test_the_address_of_another_network_is_never_one_of_ours_by_its_first_label():
    for foreign in ("https://eu.partner.example", "https://eu.partner.example:8443", "https://eu.partner.example/api/v1",
                    "https://asia.elsewhere.test", "http://op-doha.op.partner.example"):
        assert _resolve(foreign) is None, foreign


def test_an_address_that_differs_from_its_row_only_in_port_or_path_still_names_the_row():
    assert _resolve("https://op-doha.op.theprotocol.cloud/some/path") == "op-doha"
    assert _resolve("https://op-doha.op.theprotocol.cloud:31300") == "op-doha"
    assert _resolve("https://op-berlin.op.theprotocol.cloud:31300/x") == "op-berlin"
    assert _resolve("https://EU.THEPROTOCOL.CLOUD:31300/x") == "eu"


def test_a_row_with_no_address_on_record_answers_to_no_address_by_its_first_label():
    assert _resolve("https://nowhere.op.theprotocol.cloud") is None


def test_a_whole_address_names_its_row_as_before():
    assert _resolve("https://eu.theprotocol.cloud:8443") == "eu"
    assert _resolve("https://eu.theprotocol.cloud") == "eu"          # the port the code knows is left out
    assert _resolve("https://op-doha.op.theprotocol.cloud") == "op-doha"
    assert _resolve("https://washington.partner.example:8443") == "washington"
    assert _resolve("https://washington.partner.example") == "washington"


@pytest.mark.parametrize("a,b,same", [
    ("https://eu.theprotocol.cloud:8443", "https://eu.theprotocol.cloud", True),
    ("https://EU.theprotocol.cloud/x/y", "http://eu.THEPROTOCOL.cloud.", True),       # case, a path, another scheme, a trailing dot
    ("https://user:pw@eu.theprotocol.cloud:8443/x", "https://eu.theprotocol.cloud", True),
    ("https://eu.theprotocol.cloud", "https://eu.partner.example", False),
    ("https://eu.theprotocol.cloud", "https://api.eu.theprotocol.cloud", False),     # a sub-domain is another host, in either order
    ("https://api.eu.theprotocol.cloud", "https://eu.theprotocol.cloud", False),
    ("https://eu.theprotocol.cloud", None, False),
    (None, "https://eu.theprotocol.cloud", False),
    ("", "", False),                                                                  # two empty values name no host, so not one
    ("not an address", "not an address", False),
    ("https://[::1", "https://[::1", False),                                          # a value urlsplit refuses
])
def test_host_of_and_same_host(a, b, same):
    from agentvault_registry.services import contract_xframe as xf
    assert xf.same_host(a, b) is same
