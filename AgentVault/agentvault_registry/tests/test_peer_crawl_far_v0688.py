"""V0688 87-FU2: what the two peer crawls dial, and what a row they wrote is.

A peer's answer lists registries (the topology walk in main.py, the trusted-registries walk in routers/agent_locations). An address
taken from that answer is the peer's word, so:

  1. A registry listed at hop 2 or beyond is asked by the guarded client: a listed address that is private, loopback or link-local
     reaches nothing, and an IP literal that is not a public address is not kept in the map at all. A peer on this host, listed by
     its name, is still crawled through the bypass (this host's public address, the name as Host and as the TLS name).
  2. A row a crawl wrote (carrying the contact address a crawl writes, whatever its type) is no administrator's row: it is asked
     by the guarded client too, it is not a seed of the topology walk, the slash callback is not bound to it, and the network's
     internal headers (licence, secret) are not sent to it. A row typed `discovered` that carries an administrator's contact address
     is an administrator's row, and the topology walk never retypes a row whose contact is not a crawl's.

No database and no network: the answers are a mock transport, the names a table.
"""
from __future__ import annotations

import asyncio
import ast
import pathlib
import re
import socket
import types

import httpx
import pytest

from agentvault_registry.core import peer_credentials as pc
from agentvault_registry.core import peer_reader
from tests import _peer_reader_fakes as fakes

HOST_IP = "93.184.216.40"
PUBLIC_LITERAL = "93.184.216.50"
HOSTILE = ["172.17.0.1:8461", "10.1.2.3", "127.0.0.1:8350", "169.254.169.254", "0x7f.1", "192.168.0.9:8443"]
INTERNAL_HOSTS = {"172.17.0.1", "10.1.2.3", "127.0.0.1", "169.254.169.254", "0x7f.1", "192.168.0.9"}


def _run(coro):
    return asyncio.run(coro)


class _Result:
    def __init__(self, rows):
        self._rows = list(rows)

    def scalars(self):
        return types.SimpleNamespace(all=lambda: list(self._rows))

    def all(self):
        return list(self._rows)

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None


def _row(name, peer_type="frame", base_url=None, contact="admin@example.org"):
    return types.SimpleNamespace(name=name, peer_type=peer_type, licence_state="licensed", status="ACTIVE", trust_domain=None,
                                 admin_contact_email=contact, base_url=base_url or f"https://{name}.example.com:8443",
                                 cached_registry_card=None)


@pytest.fixture
def walk(monkeypatch):
    """The listing of the admin-set peer frame-x names the hostile addresses, a sibling on this host and a public IP literal. Returns
    what every request looked like: (the host in the URL, the Host header, the path)."""
    from agentvault_registry import es_ssl_helper
    from agentvault_registry.background_tasks import leader
    from agentvault_registry.routers import agent_locations as al
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        host = (request.headers.get("host") or request.url.host).rsplit(":", 1)[0]
        seen.append((request.url.host, host, request.url.path))
        if request.url.path == "/api/v1/federation/peers/" and host == "frame-x.example.com":
            return httpx.Response(200, json={"items": [
                *({"name": f"bad-{i}", "base_url": f"https://{h}"} for i, h in enumerate(HOSTILE)),
                {"name": "sibling", "base_url": "https://sibling.example.com"},
                {"name": "pub-ip", "base_url": f"https://{PUBLIC_LITERAL}"}]})
        if request.url.path == "/api/v1/federation/peers/":
            return httpx.Response(200, json={"items": []})
        return httpx.Response(404)

    names = {"frame-x.example.com": "93.184.216.41", "sibling.example.com": "172.18.0.7", "other.example.com": "93.184.216.42"}

    def getaddrinfo(host, port, *a, **k):
        if host in names:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (names[host], port))]
        try:
            socket.inet_aton(host)
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (socket.inet_ntoa(socket.inet_aton(host)), port))]
        except OSError:
            raise socket.gaierror(socket.EAI_NONAME, "no such host")

    async def _no_redis():
        return None
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(peer_reader, "client", fakes.stand_in(handler))
    monkeypatch.setattr(es_ssl_helper, "get_httpx_verify", lambda: True)
    monkeypatch.setattr(leader, "get_redis", _no_redis)
    monkeypatch.setattr(al, "_get_host_public_ip", lambda: HOST_IP)
    monkeypatch.setattr(al, "_trusted_cache", {})
    return seen


def _trusted(direct):
    from agentvault_registry.routers import agent_locations as al

    class _Db:
        async def execute(self, stmt):
            return _Result(direct)
    return _run(al._run_bfs_and_union(_Db()))


def _topology(monkeypatch, direct, asked=None, existing=None):
    from agentvault_registry import database, main

    class _Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def execute(self, stmt, *a, **k):
            cols = [c.get("name") for c in getattr(stmt, "column_descriptions", [])]
            sql = ""
            if (asked is not None or existing is not None) and cols == ["PeerRegistry"]:
                from sqlalchemy.dialects import postgresql
                sql = str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})).lower()
                if asked is not None:
                    asked.append(sql)
            if cols == ["PeerRegistry"]:
                # `existing`: the rows the write-back reads (every row of the table); `direct`: the rows that seed the walk
                return _Result(existing if existing is not None and "lower(peer_registries.status)" not in sql else direct)
            return _Result([])

        def add(self, *_a):
            pass

        async def commit(self):
            pass

        async def rollback(self):
            pass

        async def flush(self):
            pass
    monkeypatch.setattr(database, "AsyncSessionLocal", lambda: _Session())

    async def _get():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.create_app()), base_url="http://t") as c:
            return await c.get("/api/v1/public/topology")
    r = _run(_get())
    assert r.status_code == 200, r.text[:300]
    return r.json()


# --- 1. a listed address -------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("url, kept", [
    ("https://93.184.216.50", True), ("https://registry.example.com:8443", True), ("http://registry.example.com", True),
    ("https://172.17.0.1:8461", False), ("https://10.1.2.3", False), ("https://127.0.0.1:8350", False),
    ("http://169.254.169.254", False), ("https://[::1]:8350", False), ("https://[fe80::1]", False), ("https://0x7f.1", False),
    ("https://127.1", False), ("https://2130706433", False), ("https://[::ffff:10.0.0.1]", False), ("https://192.168.0.9:8443", False),
    ("ftp://registry.example.com", False), ("file:///etc/passwd", False), ("https://", False), ("https://host:notaport", False), ("", False),
])
def test_a_listed_address_is_kept_only_when_it_is_a_name_or_a_public_address(url, kept):
    from agentvault_registry.routers.agent_locations import far_address_ok
    assert far_address_ok(url) is kept


def test_the_trusted_walk_never_lists_nor_dials_a_listed_private_address(walk):
    listed = _trusted([_row("frame-x", base_url="https://frame-x.example.com:8443")])
    urls = " ".join(str(r.get("url")) for r in listed)
    assert not any(h.split(":")[0] in urls for h in HOSTILE), urls
    assert not INTERNAL_HOSTS & ({a for a, _, _ in walk} | {b for _, b, _ in walk})


def test_the_trusted_walk_still_crawls_a_peer_on_this_host_by_its_name_and_a_public_address(walk):
    listed = _trusted([_row("frame-x", base_url="https://frame-x.example.com:8443")])
    assert {"sibling", "pub-ip"} <= {r["name"] for r in listed}
    # the sibling's name resolves to a private address here: it is asked at this host's public address, the name as Host
    assert (HOST_IP, "sibling.example.com", "/api/v1/federation/peers/") in walk
    assert (PUBLIC_LITERAL, PUBLIC_LITERAL, "/api/v1/federation/peers/") in walk


def test_a_listed_private_address_reaches_nothing_even_if_it_were_kept(walk, monkeypatch):
    """The filter is one layer: with it gone the guarded client still refuses what it is asked to dial."""
    from agentvault_registry.routers import agent_locations as al
    monkeypatch.setattr(al, "far_address_ok", lambda url: True)
    listed = _trusted([_row("frame-x", base_url="https://frame-x.example.com:8443")])
    assert any("172.17.0.1" in str(r.get("url")) for r in listed)     # kept in the list...
    assert not INTERNAL_HOSTS & ({a for a, _, _ in walk} | {b for _, b, _ in walk})   # ...and never reached


def test_the_topology_walk_never_lists_nor_dials_a_listed_private_address(walk, monkeypatch):
    out = _topology(monkeypatch, [_row("frame-x", base_url="https://frame-x.example.com:8443")])
    domains = {r.get("domain") for r in out["registries"]}
    assert not INTERNAL_HOSTS & domains, domains
    assert not INTERNAL_HOSTS & ({a for a, _, _ in walk} | {b for _, b, _ in walk})
    assert {"sibling.example.com", PUBLIC_LITERAL} <= domains
    assert (HOST_IP, "sibling.example.com", "/api/v1/federation/peers/") in walk


def test_the_topology_walk_is_seeded_by_the_rows_an_administrator_set_only(walk, monkeypatch):
    asked = []
    _topology(monkeypatch, [_row("frame-x", base_url="https://frame-x.example.com:8443")], asked)
    seeds = [q for q in asked if "lower(peer_registries.status) = 'active'" in q]
    assert seeds, [q[-200:] for q in asked]
    # the contact address alone says who wrote a row: the clause does not ask for the type
    wheres = [re.split(r"\bwhere\b", q, maxsplit=1)[1] for q in seeds]
    assert all("bfs-discovered@theprotocol.cloud" in w and "admin@local" in w and "peer_type" not in w for w in wheres), wheres


def test_the_topology_walk_reaches_nothing_if_the_filter_were_gone(walk, monkeypatch):
    from agentvault_registry.routers import agent_locations as al
    monkeypatch.setattr(al, "far_address_ok", lambda url: True)
    _topology(monkeypatch, [_row("frame-x", base_url="https://frame-x.example.com:8443")])
    assert not INTERNAL_HOSTS & ({a for a, _, _ in walk} | {b for _, b, _ in walk})


# --- 1b. the getter ------------------------------------------------------------------------------------------------------------

class _Recorder:
    def __init__(self):
        self.calls = []

    async def get(self, url, **kw):
        self.calls.append((url, kw))
        return types.SimpleNamespace(status_code=200)


def test_a_far_ip_literal_is_dialled_as_written_and_never_through_the_bypass(monkeypatch):
    from agentvault_registry.routers import agent_locations as al
    monkeypatch.setattr(al, "_get_host_public_ip", lambda: HOST_IP)
    monkeypatch.setattr(al, "_needs_dns_bypass", lambda host: True)      # every host reads as this host's own
    near, far = _Recorder(), _Recorder()
    _run(al._crawl_get(near, "https://10.1.2.3", "/x"))
    _run(al._crawl_get(far, "https://10.1.2.3", "/x", far=True))
    assert near.calls[0][0] == f"https://{HOST_IP}/x" and near.calls[0][1]["headers"] == {"Host": "10.1.2.3"}    # as before, for a row
    assert far.calls == [("https://10.1.2.3/x", {})]


def test_a_far_name_on_this_host_goes_through_the_bypass_with_its_name_as_host_and_tls_name(monkeypatch):
    from agentvault_registry.routers import agent_locations as al
    monkeypatch.setattr(al, "_get_host_public_ip", lambda: HOST_IP)
    monkeypatch.setattr(al, "_needs_dns_bypass", lambda host: True)
    far = _Recorder()
    _run(al._crawl_get(far, "https://sibling.example.com:8443", "/x", far=True))
    assert far.calls == [(f"https://{HOST_IP}/x", {"headers": {"Host": "sibling.example.com"},
                                                    "extensions": {"sni_hostname": "sibling.example.com"}})]


def test_the_two_crawl_clients_are_the_operator_one_and_the_guarded_one(monkeypatch):
    from agentvault_registry import es_ssl_helper
    from agentvault_registry.routers import agent_locations as al
    made = []
    monkeypatch.setattr(peer_reader, "client", fakes.stand_in(lambda r: httpx.Response(200), made))
    monkeypatch.setattr(es_ssl_helper, "get_httpx_verify", lambda: True)
    al._crawl_client(5)
    al._crawl_client(5, far=True)
    # the walk's own seeds (an administrator's rows) are asked in mode row, which hands an administrator's host to the operator layer;
    # every registry a peer lists, hop 2 and beyond, is asked by the guarded client
    assert [(m["site"], m["cls"], m["mode"]) for m in made] == [("federation_crawl", "D2", "row"),
                                                                ("federation_crawl_far", "D2", "guarded")]


# --- 2. a row a crawl wrote ----------------------------------------------------------------------------------------------------

CRAWLED = [("discovered", "admin@local"), ("discovered", "bfs-discovered@theprotocol.cloud"), ("DISCOVERED", "Admin@Local"),
           ("cloud_operator", "bfs-discovered@theprotocol.cloud"), ("cloud_operator", "BFS-Discovered@theprotocol.cloud"),
           ("frame", "admin@local"), ("direct_peer", " admin@local ")]
SET = [("frame", "ops@example.org"), ("cloud_operator", "ops@example.org"), ("direct_peer", "admin@example.org"),
       ("partner", "ops@example.org"), ("cloud_operator", None), ("frame", ""),
       # typed `discovered` by the topology walk's retype of an administrator's row: the contact address says who set it
       ("discovered", "someone@example.org"), ("DISCOVERED", "x@example.org"), ("discovered", None), ("discovered", "")]


@pytest.mark.parametrize("peer_type, contact", CRAWLED)
def test_a_row_a_crawl_wrote_is_known_by_its_contact_whatever_its_type(peer_type, contact):
    assert pc.crawl_written(_row("n", peer_type, contact=contact)) is True
    assert pc.crawl_written({"peer_type": peer_type, "admin_contact_email": contact}) is True


@pytest.mark.parametrize("peer_type, contact", SET)
def test_a_row_an_administrator_set_is_not_even_when_it_is_typed_discovered(peer_type, contact):
    assert pc.crawl_written(_row("n", peer_type, contact=contact)) is False


def test_a_row_that_does_not_say_is_taken_as_an_administrators():
    assert pc.crawl_written(None) is False
    assert pc.crawl_written(types.SimpleNamespace(name="n", peer_type="cloud_operator")) is False


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setenv("FEDERATION_LICENSE_KEY", "licence-key-1")
    monkeypatch.setenv("FEDERATION_INTERNAL_SECRET", "internal-secret-1")
    monkeypatch.setattr(pc, "_own_spiffe_id", lambda: "spiffe://own/registry")


@pytest.mark.parametrize("peer_type, contact", CRAWLED)
@pytest.mark.parametrize("which", [pc.LICENCE, pc.SECRET, pc.EITHER, pc.BOTH])
def test_a_row_a_crawl_wrote_is_called_with_the_certificate_alone(keys, peer_type, contact, which):
    row = _row("n", peer_type, contact=contact)
    assert pc.peer_headers(pc.PeerAddress("https://n.example.com", row), which, blanks=True) == {}
    assert pc.facts_of(row).crawled is True


@pytest.mark.parametrize("peer_type, contact", SET[:3] + SET[6:8])
def test_a_row_an_administrator_set_still_gets_the_headers(keys, peer_type, contact):
    headers = pc.peer_headers(pc.PeerAddress("https://n.example.com", _row("n", peer_type, contact=contact)), pc.BOTH)
    assert headers == {"X-Federation-License": "licence-key-1", "X-Federation-Secret": "internal-secret-1",
                       "X-Federation-SPIFFE-ID": "spiffe://own/registry"}


def test_the_headers_of_a_row_found_by_host_follow_the_row_found(keys):
    """address_for asks for the contact address of the rows too, so a row found by host is judged like one handed over."""
    seen = {}

    class _Db:
        async def execute(self, stmt):
            seen["sql"] = str(stmt)
            return _Result([types.SimpleNamespace(name="n", base_url="https://n.example.com", status="ACTIVE", peer_type="cloud_operator",
                                                  licence_state=None, trust_domain=None, admin_contact_email="bfs-discovered@theprotocol.cloud")])
    address = _run(pc.address_for(_Db(), "https://n.example.com/x"))
    assert "admin_contact_email" in seen["sql"]
    assert address.peer is not None and address.peer.crawled is True
    assert pc.peer_headers(address, pc.BOTH) == {}


# the clause, on rows (SQLite: the clause needs only the two columns)

def _clause_rows():
    from sqlalchemy import Column, Integer, String, create_engine, select
    from sqlalchemy.orm import Session, declarative_base
    base = declarative_base()

    class Peer(base):
        __tablename__ = "peer"
        id = Column(Integer, primary_key=True)
        peer_type = Column(String, nullable=True)
        admin_contact_email = Column(String, nullable=True)
    engine = create_engine("sqlite://")
    base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add_all([Peer(id=i, peer_type=t, admin_contact_email=c) for i, (t, c) in enumerate(CRAWLED + SET + [(None, None)], 1)])
        db.commit()
        got = db.execute(select(Peer.peer_type, Peer.admin_contact_email).where(pc.admin_set(Peer))).all()
    return got


def test_the_sql_clause_keeps_exactly_the_rows_an_administrator_set():
    got = _clause_rows()
    assert sorted(map(tuple, got), key=repr) == sorted(SET + [(None, None)], key=repr)


# --- the places that use it ----------------------------------------------------------------------------------------------------

def test_the_slash_callback_is_bound_to_the_rows_an_administrator_set_only():
    src = pathlib.Path(__file__).resolve().parent.parent / "src" / "agentvault_registry" / "routers" / "federation_disputes.py"
    tree = ast.parse(src.read_text())
    binders = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "bound_to_any"]
    assert len(binders) == 2
    text = src.read_text()
    assert text.count("admin_set(PeerRegistry)") == 2


def test_the_callback_to_the_origin_is_not_sent_to_a_row_a_crawl_wrote(monkeypatch):
    """A fake database answers what the statement asks for: the statement must have asked for the rows an administrator set only."""
    from sqlalchemy.dialects import postgresql
    from agentvault_registry.routers import federation_disputes as fd
    asked = []

    class _Db:
        async def execute(self, stmt):
            asked.append(str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})))
            return _Result([])
    settlement = types.SimpleNamespace(callback_url="https://crawled.example.com/api/v1/x")
    delivered, why = _run(fd._tell_origin(settlement, {}, "slash", _Db()))
    assert delivered is False and why == "its address is under no active peer's base URL"
    sql = asked[0].lower()
    where = re.split(r"\bwhere\b", sql, maxsplit=1)[1]
    assert "bfs-discovered@theprotocol.cloud" in where and "admin@local" in where and "peer_type" not in where


# --- the topology walk's retype ------------------------------------------------------------------------------------------------

def _walked_row(contact, peer_type="direct_peer", discovered_at=None, hop_name="sibling"):
    return types.SimpleNamespace(id=7, name=hop_name, base_url=f"https://{hop_name}.example.com", peer_type=peer_type, status="ACTIVE",
                                 admin_contact_email=contact, discovered_at=discovered_at, last_seen_in_topology_at=None,
                                 hop_distance=None, parent_registry_id=None, trust_domain=None, licence_state=None,
                                 cached_registry_card=None, owner_developer_id=1)


@pytest.mark.parametrize("contact", ["admin@local", "bfs-discovered@theprotocol.cloud", " BFS-Discovered@theprotocol.cloud "])
def test_the_walk_retypes_a_row_a_crawl_wrote_when_it_sees_it_at_the_second_hop(walk, monkeypatch, contact):
    frame = _row("frame-x", base_url="https://frame-x.example.com:8443")
    frame.id = 1
    sibling = _walked_row(contact)
    _topology(monkeypatch, [frame], existing=[frame, sibling])
    assert sibling.peer_type == "discovered" and sibling.discovered_at is not None


@pytest.mark.parametrize("contact", ["ops@example.org", "admin@example.org", None, ""])
def test_the_walk_never_retypes_a_row_an_administrator_set(walk, monkeypatch, contact):
    """It sees the row at the second hop (frame-x lists it) and leaves its type: it keeps the headers a `discovered` row does not get."""
    frame = _row("frame-x", base_url="https://frame-x.example.com:8443")
    frame.id = 1
    sibling = _walked_row(contact)
    _topology(monkeypatch, [frame], existing=[frame, sibling])
    assert sibling.peer_type == "direct_peer" and sibling.discovered_at is None
    assert sibling.last_seen_in_topology_at is not None      # the walk saw it: only the retype is skipped


@pytest.mark.parametrize("row_args, hop, cloud, expected", [
    (dict(contact="admin@local"), 2, False, True),
    (dict(contact="admin@local"), 3, False, True),
    (dict(contact="admin@local"), 1, False, False),                                   # a direct row
    (dict(contact="admin@local"), 2, True, False),                                    # a live cloud operator
    (dict(contact="admin@local", discovered_at="2026-01-01"), 2, False, False),       # already marked
    (dict(contact="admin@local", peer_type="frame"), 2, False, False),                # only a direct_peer is retyped
    (dict(contact="admin@local", peer_type="discovered"), 2, False, False),
    (dict(contact="ops@example.org"), 2, False, False),                               # an administrator's row
    (dict(contact=None), 2, False, False),
])
def test_the_rule_of_the_retype_both_ways(row_args, hop, cloud, expected):
    assert pc.walk_may_retype(_walked_row(**row_args), hop, cloud_operator=cloud) is expected


def test_the_rule_of_the_retype_is_false_for_no_row_and_the_walk_asks_it():
    assert pc.walk_may_retype(None, 2) is False
    src = (pathlib.Path(__file__).resolve().parent.parent / "src" / "agentvault_registry" / "main.py").read_text()
    assert "_walk_may_retype(existing, hop, cloud_operator=_is_cloud_op)" in src
    assert "existing.peer_type == 'direct_peer'" not in src
