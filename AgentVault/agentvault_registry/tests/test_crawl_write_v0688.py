"""V0688 87-CR: a crawl writes a peer row only for a node it could reach the way a crawl-written row is dialled.

  1. The topology walk asks every registry a peer lists (hop 2 and beyond) through the guarded client or the same-host path. It writes
     a row for a listed registry only when that registry answered its own peers route; a registry that was listed and not reached (an
     error, a refusal, a timeout) gets no row, however often it is listed, and the refusal is counted.
  2. core/crawl_reach.reached is the same question for the registry card fan-out, which learns a node from a parent's table and has asked
     it nothing: one bounded read of the node's public registry config, in mode `row` with the host decided as a crawl-written row's host
     before the row exists. A public name is reached, a name on this host is reached through the same-host path, a private, loopback or
     link-local address, a special-use name or a port the same-host path does not serve is not, nor is an error, a redirect or an answer
     that is no JSON object; a node not reached is not asked again for a while.
  3. A row a crawl wrote is known to the reader from the next decision on: the write calls crawl_rows.invalidate().

No database and no network: the answers are a mock transport, the names a table.
"""
from __future__ import annotations

import asyncio
import socket
import types

import httpx
import pytest

from agentvault_registry.core import crawl_reach, crawl_rows, peer_reader
from tests import _peer_reader_fakes as fakes
from tests.test_peer_crawl_far_v0688 import HOST_IP, PUBLIC_LITERAL, _Result, _row

SAME_HOST = "172.18.0.7"


def _run(coro):
    return asyncio.run(coro)


def counter(name, **labels):
    from prometheus_client import REGISTRY
    return REGISTRY.get_sample_value(name, labels) or 0.0


class Names:
    """socket.getaddrinfo over a table: name -> address; an IP literal is itself, anything else does not resolve."""

    def __init__(self, table):
        self.table = dict(table)

    def __call__(self, host, port, *a, **k):
        if host in self.table:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (self.table[host], port or 0))]
        try:
            socket.inet_aton(host)
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (host, port or 0))]
        except OSError:
            raise socket.gaierror(socket.EAI_NONAME, "no such host")


# --- 1. the topology walk -------------------------------------------------------------------------------------------------------

@pytest.fixture
def walk_world(monkeypatch):
    """frame-x (an administrator's row) lists five registries: `up` (public, answers), `sibling` (on this host, answers through the
    same-host path), `down` (public, answers 500), `gone` (public, the connection fails) and a public IP literal that answers.
    `walk_world.asked` is what each request looked like; `walk_world.added` the rows the write-back added."""
    from agentvault_registry import es_ssl_helper
    from agentvault_registry.background_tasks import leader
    from agentvault_registry.routers import agent_locations as al
    world = types.SimpleNamespace(asked=[], added=[], commits=0, extra_items=[], refuse_ports=set())
    names = {"frame-x.example.com": "93.184.216.41", "up.example.com": "93.184.216.42", "sibling.example.com": SAME_HOST,
             "down.example.com": "93.184.216.43", "gone.example.com": "93.184.216.44", "twin.example.com": "93.184.216.45"}

    def handler(request: httpx.Request) -> httpx.Response:
        host = (request.headers.get("host") or request.url.host).rsplit(":", 1)[0]
        world.asked.append((request.url.host, host, request.url.path))
        if request.url.path != "/api/v1/federation/peers/":
            return httpx.Response(404)
        if host == "frame-x.example.com":
            return httpx.Response(200, json={"items": [
                {"name": "up", "base_url": "https://up.example.com"},
                {"name": "sibling", "base_url": "https://sibling.example.com"},
                {"name": "down", "base_url": "https://down.example.com"},
                {"name": "gone", "base_url": "https://gone.example.com"},
                {"name": "pub-ip", "base_url": f"https://{PUBLIC_LITERAL}"}, *world.extra_items]})
        if request.url.port in world.refuse_ports:
            raise httpx.ConnectError("refused")
        if host == "down.example.com":
            return httpx.Response(500)
        if host == "gone.example.com":
            raise httpx.ConnectError("refused")
        return httpx.Response(200, json={"items": []})

    async def _no_redis():
        return None
    monkeypatch.setattr(socket, "getaddrinfo", Names(names))
    monkeypatch.setattr(peer_reader, "client", fakes.stand_in(handler))
    monkeypatch.setattr(es_ssl_helper, "get_httpx_verify", lambda: True)
    monkeypatch.setattr(leader, "get_redis", _no_redis)
    monkeypatch.setattr(al, "_get_host_public_ip", lambda: HOST_IP)
    monkeypatch.setattr(al, "_trusted_cache", {})
    return world


def _walk(monkeypatch, world, table, seeds=None):
    """Run the topology endpoint over a session that serves `table` to the write-back and `seeds` (default: the table) to the walk's seed
    query, takes an administrator developer and records every add."""
    from agentvault_registry import database, main

    class _Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def execute(self, stmt, *a, **k):
            cols = [c.get("name") for c in getattr(stmt, "column_descriptions", [])]
            if cols == ["owner_developer_id"]:
                return _Result([1])
            if cols == ["PeerRegistry"]:
                from sqlalchemy.dialects import postgresql
                sql = str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})).lower()
                return _Result(table if seeds is None or "lower(peer_registries.status)" not in sql else seeds)
            return _Result([])

        def add(self, row):
            world.added.append(row)

        async def commit(self):
            world.commits += 1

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


def _frame_x():
    frame = _row("frame-x", base_url="https://frame-x.example.com:8443")
    frame.id = 1
    return frame


def test_the_walk_writes_a_row_for_a_listed_registry_it_reached_and_for_none_it_did_not(walk_world, monkeypatch):
    refused = counter("crawl_row_write_refused_total", source="topology", reason="unreached")
    _walk(monkeypatch, walk_world, [_frame_x()])
    written = {r.name: r for r in walk_world.added}
    assert sorted(written) == ["pub-ip", "sibling", "up"], sorted(written)
    assert all(r.admin_contact_email == "bfs-discovered@theprotocol.cloud" and r.peer_type == "discovered" for r in written.values())
    # the two it asked and could not read have no row, and each is counted once
    assert counter("crawl_row_write_refused_total", source="topology", reason="unreached") - refused == 2


def test_the_walk_dials_a_listed_registry_only_through_the_guard_or_the_same_host_path(walk_world, monkeypatch):
    _walk(monkeypatch, walk_world, [_frame_x()])
    dialled = {(url_host, host) for url_host, host, path in walk_world.asked if path == "/api/v1/federation/peers/"}
    assert ("172.18.0.7", "sibling.example.com") not in dialled               # never the private address
    assert (HOST_IP, "sibling.example.com") in dialled                        # this host's public address, the name as Host
    assert ("93.184.216.42", "up.example.com") in dialled                     # a public name, at the address the guard checked


def test_a_registry_the_walk_could_not_read_gets_no_row_even_when_every_cycle_lists_it(walk_world, monkeypatch):
    for _ in range(3):
        _walk(monkeypatch, walk_world, [_frame_x()])
    assert [r.name for r in walk_world.added if r.name in ("down", "gone")] == []


def test_the_walk_asks_the_rows_to_be_read_again_only_when_it_wrote_one(walk_world, monkeypatch, announced):
    crawl_rows._read_at = float("inf")
    _walk(monkeypatch, walk_world, [_frame_x()])
    assert crawl_rows._read_at == float("-inf") and announced == [1]          # it wrote three rows, and told every worker once
    walk_world.added.clear()
    crawl_rows._read_at = float("inf")
    frame = _frame_x()
    known = [frame,
             *(types.SimpleNamespace(id=10 + i, name=n, base_url=f"https://{n}.example.com", peer_type="discovered", status="ACTIVE",
                                     admin_contact_email="bfs-discovered@theprotocol.cloud", discovered_at=1, last_seen_in_topology_at=None,
                                     hop_distance=2, parent_registry_id=1, trust_domain=None, licence_state=None,
                                     cached_registry_card=None, owner_developer_id=1)
               for i, n in enumerate(("up", "sibling", "down", "gone"))),
             types.SimpleNamespace(id=20, name="pub-ip", base_url=f"https://{PUBLIC_LITERAL}", peer_type="discovered", status="ACTIVE",
                                   admin_contact_email="bfs-discovered@theprotocol.cloud", discovered_at=1, last_seen_in_topology_at=None,
                                   hop_distance=2, parent_registry_id=1, trust_domain=None, licence_state=None, cached_registry_card=None,
                                   owner_developer_id=1)]
    _walk(monkeypatch, walk_world, known, seeds=[frame])
    assert walk_world.added == [] and crawl_rows._read_at == float("inf")     # nothing written: nothing to read again
    assert announced == [1]                                                   # and no second word


# --- 2. the reach check of the card fan-out ---------------------------------------------------------------------------------------

def _reach_world(monkeypatch, table, answers):
    """`answers`: name -> a callable (request) -> response, or a response; the names resolve through `table`. Returns the requests."""
    asked = []

    def handler(request: httpx.Request) -> httpx.Response:
        host = (request.headers.get("host") or request.url.host).rsplit(":", 1)[0]
        asked.append((request.url.host, request.url.port, host, request.url.path))
        a = answers.get(host)
        if a is None:
            return httpx.Response(404)
        if isinstance(a, Exception):
            raise a
        return a(request) if callable(a) else a
    monkeypatch.setattr(socket, "getaddrinfo", Names(table))
    monkeypatch.setattr(peer_reader, "client", fakes.stand_in(handler))
    from agentvault_registry.routers import agent_locations as al
    monkeypatch.setattr(al, "_get_host_public_ip", lambda: HOST_IP)
    crawl_reach._failed_at.clear()
    return asked


OK_BODY = httpx.Response(200, json={"self": {"host": "x"}})


@pytest.mark.parametrize("base_url, origin", [
    ("https://up.example.com", "https://up.example.com"),
    ("https://up.example.com:8443", "https://up.example.com"),                # the lane's port is dropped: the console answers on 443
    ("http://up.example.com:8000/", "http://up.example.com"),
    ("https://[2001:db8::1]:8443/x", "https://[2001:db8::1]"),
    ("", None), (None, None), ("not a url", None), ("ftp://up.example.com", None), ("https://", None), ("https://h:notaport", None),
])
def test_the_address_the_reach_check_asks_is_the_nodes_public_origin(base_url, origin):
    assert crawl_reach.public_origin(base_url) == origin


def test_a_public_name_that_answers_a_json_object_is_reached_at_the_address_the_guard_checked(monkeypatch):
    asked = _reach_world(monkeypatch, {"up.example.com": "93.184.216.42"}, {"up.example.com": OK_BODY})
    assert _run(crawl_reach.reached("https://up.example.com:8443")) is True
    assert asked == [("93.184.216.42", None, "up.example.com", "/api/v1/public/registry-config")]


def test_a_name_on_this_host_is_reached_at_this_hosts_public_address_and_never_the_private_one(monkeypatch):
    asked = _reach_world(monkeypatch, {"sibling.example.com": SAME_HOST}, {"sibling.example.com": OK_BODY})
    assert _run(crawl_reach.reached("https://sibling.example.com:8443")) is True
    assert [(h, n) for h, _p, n, _path in asked] == [(HOST_IP, "sibling.example.com")]


@pytest.mark.parametrize("address", ["127.0.0.1", "169.254.169.254", "10.1.2.3", "192.168.0.9", "::1", "fe80::1"])
def test_a_private_name_is_reached_through_the_same_host_path_and_a_loopback_or_link_local_name_is_not(monkeypatch, address):
    """On port 443 a private name goes to this host's public address (the same-host path); loopback and link-local are refused outright."""
    asked = _reach_world(monkeypatch, {"x.example.com": address}, {"x.example.com": OK_BODY})
    reached = _run(crawl_reach.reached("https://x.example.com"))
    private = address in ("10.1.2.3", "192.168.0.9")
    assert reached is private
    assert all(h not in (address, "127.0.0.1", "169.254.169.254") for h, *_ in asked)


@pytest.mark.parametrize("base_url", ["https://127.0.0.1", "https://169.254.169.254", "https://10.1.2.3", "https://[::1]", "https://localhost",
                                      "https://0x7f.1", "https://2130706433"])
def test_an_address_written_as_an_address_or_a_special_use_name_is_never_reached(monkeypatch, base_url):
    asked = _reach_world(monkeypatch, {"localhost": "127.0.0.1"}, {})
    assert _run(crawl_reach.reached(base_url)) is False
    assert asked == []


def test_a_name_that_does_not_resolve_is_not_reached_and_makes_no_request(monkeypatch):
    asked = _reach_world(monkeypatch, {}, {})
    assert _run(crawl_reach.reached("https://nowhere.example.com")) is False and asked == []


@pytest.mark.parametrize("answer", [
    httpx.Response(500), httpx.Response(404), httpx.Response(403), httpx.Response(204),
    httpx.Response(200, json=["a", "list"]), httpx.Response(200, text="<html>"), httpx.Response(200, content=b""),
    httpx.Response(301, headers={"location": "https://elsewhere.example.com/"}),
    httpx.ConnectError("refused"), httpx.ReadTimeout("slow"),
    RuntimeError("anything else a client can raise"), httpx.InvalidURL("bad host"), UnicodeError("idna"),
])
def test_an_error_a_redirect_a_timeout_or_an_answer_that_is_no_json_object_is_not_reached(monkeypatch, answer):
    asked = _reach_world(monkeypatch, {"up.example.com": "93.184.216.42"}, {"up.example.com": answer})
    assert _run(crawl_reach.reached("https://up.example.com")) is False
    assert [p for *_x, p in asked] == ["/api/v1/public/registry-config"]      # a redirect is an answer, not followed


def test_a_node_not_reached_is_not_asked_again_for_a_while_and_is_asked_when_the_while_is_over(monkeypatch):
    asked = _reach_world(monkeypatch, {"up.example.com": "93.184.216.42"}, {"up.example.com": httpx.Response(500)})
    clock = [1000.0]
    now = lambda: clock[0]                                                    # noqa: E731
    assert _run(crawl_reach.reached("https://up.example.com", now=now)) is False
    clock[0] += crawl_reach.RETRY_SECONDS - 1
    assert _run(crawl_reach.reached("https://up.example.com", now=now)) is False
    assert len(asked) == 1                                                    # the second call made no request
    clock[0] += 2
    assert _run(crawl_reach.reached("https://up.example.com", now=now)) is False
    assert len(asked) == 2                                                    # asked again after the while


def test_a_node_that_answers_after_a_failure_is_forgotten_as_failed(monkeypatch):
    answers = {"up.example.com": httpx.Response(500)}
    _reach_world(monkeypatch, {"up.example.com": "93.184.216.42"}, answers)
    clock = [1000.0]
    now = lambda: clock[0]                                                    # noqa: E731
    assert _run(crawl_reach.reached("https://up.example.com", now=now)) is False
    clock[0] += crawl_reach.RETRY_SECONDS + 1
    answers["up.example.com"] = OK_BODY
    assert _run(crawl_reach.reached("https://up.example.com", now=now)) is True
    assert "up.example.com" not in crawl_reach._failed_at


def test_the_memory_of_failures_is_bounded(monkeypatch):
    _reach_world(monkeypatch, {}, {})
    for i in range(crawl_reach.MAX_REMEMBERED * 3):
        assert _run(crawl_reach.reached(f"https://n{i}.example.com", now=lambda i=i: float(i))) is False
        assert len(crawl_reach._failed_at) <= crawl_reach.MAX_REMEMBERED


def test_the_reach_check_decides_its_host_as_a_crawl_written_rows_host_only_while_it_asks(monkeypatch):
    seen = []

    async def spy(host, *, fetch=None):
        seen.append(host)
        return await real(host, fetch=fetch)
    real = crawl_rows.decide
    monkeypatch.setattr(crawl_rows, "decide", spy)
    _reach_world(monkeypatch, {"up.example.com": "93.184.216.42"}, {"up.example.com": OK_BODY})
    assert _run(crawl_reach.reached("https://up.example.com")) is True
    assert seen == ["up.example.com"]
    assert _run(crawl_rows.decide("up.example.com")) == crawl_rows.OWN        # the host is no crawl row's after the block
    assert counter("crawl_row_path_total", site="crawl_reach", path="public") >= 1


def test_the_candidate_is_this_tasks_alone_and_only_for_the_length_of_the_block(monkeypatch):
    async def go():
        async def inside():
            with crawl_rows.candidate("up.example.com"):
                await asyncio.sleep(0)
                during = await crawl_rows.decide("UP.example.com.")
            return during, await crawl_rows.decide("up.example.com")          # the block is over: an administrator's host again

        async def outside():
            await asyncio.sleep(0)
            return await crawl_rows.decide("up.example.com")
        return await asyncio.gather(inside(), outside())
    assert _run(go()) == [(crawl_rows.CRAWL, crawl_rows.OWN), crawl_rows.OWN]



# ---- V0688 87-CR review: the budget of one pass, and the one host form of the failure memory ---------------------------------------------------

def test_a_budget_lets_its_share_through_and_counts_the_refusals():
    b = crawl_reach.Budget(2)
    assert [b.take() for _ in range(4)] == [True, True, False, False] and b.refused == 2
    assert crawl_reach.Budget().left == crawl_reach.MAX_PER_CYCLE


def test_a_node_asked_without_budget_is_refused_and_not_dialled_and_a_remembered_one_costs_none(monkeypatch):
    asked = _reach_world(monkeypatch, {"up.example.com": "93.184.216.42", "down.example.com": "93.184.216.43"},
                         {"up.example.com": OK_BODY, "down.example.com": httpx.Response(500)})
    spent = crawl_reach.Budget(0)
    assert _run(crawl_reach.reached("https://up.example.com", budget=spent)) is False and asked == [] and spent.refused == 1
    one = crawl_reach.Budget(1)
    assert _run(crawl_reach.reached("https://down.example.com", budget=one)) is False and one.left == 0 and len(asked) == 1
    assert _run(crawl_reach.reached("https://down.example.com", budget=one)) is False        # remembered: no dial, and no refusal either
    assert len(asked) == 1 and one.refused == 0


@pytest.mark.parametrize("again", ["https://down.example.com.", "https://DOWN.example.com:8443", "http://Down.Example.Com."])
def test_a_failure_is_remembered_under_one_form_of_the_host(monkeypatch, again):
    asked = _reach_world(monkeypatch, {"down.example.com": "93.184.216.43"}, {"down.example.com": httpx.Response(500)})
    assert _run(crawl_reach.reached("https://down.example.com")) is False and len(asked) == 1
    assert _run(crawl_reach.reached(again)) is False and len(asked) == 1



def test_the_walk_stores_the_address_it_reached_and_not_the_one_it_was_first_told(walk_world, monkeypatch):
    """A registry listed twice, once on a port that refuses and once on the public port: the first listing is the one the topology remembers, the
    second is the one that answered, and the row is the one that answered (the scheme and the port, as the walk dialled them)."""
    walk_world.extra_items.extend([{"name": "twin", "base_url": "https://twin.example.com:9443"}, {"name": "twin", "base_url": "https://twin.example.com"}])
    walk_world.refuse_ports.add(9443)
    _walk(monkeypatch, walk_world, [_frame_x()])
    written = {r.name: r for r in walk_world.added}
    assert written["twin"].base_url == "https://twin.example.com"
    assert written["up"].base_url == "https://up.example.com"                 # a registry listed once keeps the address it was listed at
