"""V0688 87-CR: a peer row a crawl wrote is dialled only through the outbound guard, or, for a sibling on this host, at this host's own address.

core/crawl_rows.py holds the hosts of the rows a crawl wrote (less every host an administrator's row has), and the reader's mode `row`
(core/peer_reader.py) asks it for each request:

  * the host is no crawl-written row's host, or an administrator's row has the same host: the request goes out as an operator's dial does;
  * the host is a crawl-written row's host: the guard judges the name. A public address is dialled pinned. A name that resolves to a private
    address, on port 443 or 8443, is dialled at this host's own public address on the same port with the name as Host and as the TLS server
    name, and the private address is never dialled. Anything else is refused before a connection (crawl_row_private, crawl_row_port).

When the rows cannot be read the last good set stands (and a process that never read them decides every host as an administrator's); the
failure is counted and said once per period.

No database: the rows are handed to the module (`_fetch_rows` is replaced), the resolver and this host's address are replaced, the connection
layer is an httpx.MockTransport that records what reached it. RED before the change: core/crawl_rows.py does not exist and the reader has no mode `row`.
"""
from __future__ import annotations

import asyncio
import logging
import socket
from types import SimpleNamespace

import httpx
import pytest
from prometheus_client import REGISTRY

from agentvault_registry.core import crawl_rows, peer_reader
from agentvault_registry.routers import agent_locations

HOST_IP = "203.0.113.8"            # this host's own public address (a documentation address stands for it)
PUBLIC_IP = "93.184.215.14"
CRAWL = "bfs-discovered@theprotocol.cloud"
ADMIN = "ops@example.org"


def row(url, contact=CRAWL, peer_type="discovered", status="ACTIVE"):
    return SimpleNamespace(base_url=url, admin_contact_email=contact, peer_type=peer_type, status=status)


@pytest.fixture(autouse=True)
def fresh_state(monkeypatch):
    """The module's data names back to a process that has read nothing, and the failure counter replaced by a list."""
    monkeypatch.setattr(crawl_rows, "_hosts", frozenset())
    monkeypatch.setattr(crawl_rows, "_read_at", 0.0)
    monkeypatch.setattr(crawl_rows, "_next_try_at", 0.0)
    monkeypatch.setattr(crawl_rows, "_ever_read", False)
    monkeypatch.setattr(crawl_rows, "_first_task", None)
    monkeypatch.setattr(crawl_rows, "_warned_at", float("-inf"))
    monkeypatch.setattr(agent_locations, "_get_host_public_ip", lambda: HOST_IP)


def rows_are(monkeypatch, *rows):
    async def fetch():
        return list(rows)
    monkeypatch.setattr(crawl_rows, "_fetch_rows", fetch)


def resolves(monkeypatch, table):
    """The resolver answers from `table` (name -> addresses); a name that is not there does not resolve."""
    def getaddrinfo(host, port, *a, **k):
        if host not in table:
            raise socket.gaierror(socket.EAI_NONAME, "no such name")
        return [(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in table[host]]
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


def counter(name, **labels):
    return REGISTRY.get_sample_value(name, labels) or 0.0


class Recorder:
    """The connection layer: records every request that reaches it and answers 200 with `body`."""

    def __init__(self, body=b'{"ok": true}'):
        self.seen = []
        self.body = body

    def __call__(self, request):
        self.seen.append(request)
        return httpx.Response(200, content=self.body)

    def client(self, site, **kw):
        return peer_reader.client(site, cls="D1", mode="row", timeout=5.0, inner=httpx.MockTransport(self), **kw)


# --- 1. the hosts ------------------------------------------------------------------------------------------------

def test_the_hosts_of_the_rows_a_crawl_wrote_and_no_administrator_set():
    got = crawl_rows.hosts_from_rows([
        row("https://sbxbetaop.op.theprotocol.cloud:8443"),
        row("https://other.example.net/"),
        row("https://mine.example.org:8443", contact=ADMIN, peer_type="direct_peer"),
    ])
    assert got == {"sbxbetaop.op.theprotocol.cloud", "other.example.net"}


def test_a_host_is_taken_as_the_row_writes_it_and_as_the_dial_turns_it():
    got = crawl_rows.hosts_from_rows([row("https://registry.theprotocol.cloud:8443")])
    assert {"registry.theprotocol.cloud", "api.theprotocol.cloud"} <= got      # _to_internal_mtls_url maps the first onto the second


@pytest.mark.parametrize("order", ["crawl_first", "admin_first"])
def test_an_administrators_row_with_the_same_host_takes_the_host_out_in_either_order(order):
    crawl = row("https://shared.example.net:8443")
    admin = row("https://shared.example.net:443", contact=ADMIN, peer_type="direct_peer")
    rows = [crawl, admin] if order == "crawl_first" else [admin, crawl]
    assert crawl_rows.hosts_from_rows(rows) == frozenset()


@pytest.mark.parametrize("peer_type,contact,in_set", [
    ("discovered", CRAWL, True),
    ("discovered", "Admin@Local", True),
    ("frame", " bfs-discovered@theprotocol.cloud ", True),         # a frame row the fan-out wrote and the reconcile retyped
    ("cloud_operator", "admin@local", True),
    ("discovered", ADMIN, False),                                  # the walk retyped an administrator's row: still his
    ("direct_peer", "", False),
    ("frame", None, False),
])
def test_the_contact_address_says_who_wrote_a_row_and_the_type_does_not(peer_type, contact, in_set):
    got = crawl_rows.hosts_from_rows([row("https://x.example.net:8443", contact=contact, peer_type=peer_type)])
    assert (got == {"x.example.net"}) is in_set


def test_a_row_with_no_address_is_skipped():
    assert crawl_rows.hosts_from_rows([row(""), row(None), {"base_url": "", "admin_contact_email": CRAWL}]) == frozenset()


# --- 2. the set is read, held, refreshed, and survives a failed read ---------------------------------------------

def test_the_rows_are_read_once_and_held_for_the_refresh_age():
    reads, clock = [], [1000.0]

    async def fetch():
        reads.append(clock[0])
        return [row("https://a.example.net")]

    async def go():
        for t in (1000.0, 1010.0, 1059.0):
            clock[0] = t
            assert await crawl_rows.hosts(fetch=fetch, now=lambda: clock[0]) == {"a.example.net"}
        clock[0] = 1061.0
        await crawl_rows.hosts(fetch=fetch, now=lambda: clock[0])
    asyncio.run(go())
    assert reads == [1000.0, 1061.0]


def test_invalidate_makes_the_next_decision_read_the_rows_again(monkeypatch):
    reads = []

    async def fetch():
        reads.append(1)
        return [row("https://a.example.net")] if len(reads) == 1 else [row("https://a.example.net"), row("https://b.example.net")]
    monkeypatch.setattr(crawl_rows, "_fetch_rows", fetch)

    async def go():
        assert await crawl_rows.decide("b.example.net") == crawl_rows.OWN
        crawl_rows.invalidate()
        assert await crawl_rows.decide("b.example.net") == crawl_rows.CRAWL
    asyncio.run(go())
    assert len(reads) == 2


def test_a_failed_refresh_keeps_the_last_good_set_counts_the_failure_and_says_it_once(monkeypatch, caplog):
    calls, clock = [], [0.0]
    base = counter("crawl_rows_unreadable_total")

    async def fetch():
        calls.append(clock[0])
        if len(calls) == 1:
            return [row("https://a.example.net")]
        raise OSError("the database is away")

    async def go():
        now = lambda: clock[0]
        assert await crawl_rows.hosts(fetch=fetch, now=now) == {"a.example.net"}
        outcomes = []
        for t in (100.0, 111.0, 125.0):          # each time the copy is stale: a read is tried and fails
            clock[0] = t
            outcomes.append(await crawl_rows.hosts(fetch=fetch, now=now))
        return outcomes
    with caplog.at_level(logging.WARNING, logger="agentvault_registry.core.crawl_rows"):
        outcomes = asyncio.run(go())
    assert outcomes == [frozenset({"a.example.net"})] * 3                 # the last good set stood every time
    assert counter("crawl_rows_unreadable_total") - base == len(calls) - 1 >= 2      # every failed read counted
    said = [r for r in caplog.records if "[crawl-rows]" in r.getMessage()]
    assert len(said) == 1 and "keeping the last 1 hosts" in said[0].getMessage()


def test_a_failed_read_is_tried_again_after_the_short_retry_not_after_the_whole_age():
    calls, clock = [], [0.0]

    async def fetch():
        calls.append(clock[0])
        if len(calls) == 2:
            raise OSError("away")
        return [row("https://a.example.net")]

    async def go():
        now = lambda: clock[0]
        await crawl_rows.hosts(fetch=fetch, now=now)
        clock[0] = 61.0
        await crawl_rows.hosts(fetch=fetch, now=now)              # fails
        clock[0] = 65.0
        await crawl_rows.hosts(fetch=fetch, now=now)              # inside the retry: not asked
        clock[0] = 61.0 + crawl_rows.RETRY_SECONDS + 1
        await crawl_rows.hosts(fetch=fetch, now=now)              # asked again, and read
    asyncio.run(go())
    assert calls == [0.0, 61.0, 61.0 + crawl_rows.RETRY_SECONDS + 1]


def test_a_process_that_never_read_the_rows_decides_every_host_as_an_administrators_and_tries_again_later(monkeypatch, caplog):
    calls, clock = [], [0.0]

    async def fetch():
        calls.append(clock[0])
        raise OSError("away")

    async def go():
        now = lambda: clock[0]
        first = await crawl_rows.hosts(fetch=fetch, now=now)
        clock[0] = 3.0
        second = await crawl_rows.hosts(fetch=fetch, now=now)     # inside the retry: not asked
        clock[0] = crawl_rows.RETRY_SECONDS + 1
        third = await crawl_rows.hosts(fetch=fetch, now=now)
        return first, second, third
    with caplog.at_level(logging.WARNING, logger="agentvault_registry.core.crawl_rows"):
        outcomes = asyncio.run(go())
    assert outcomes == (frozenset(),) * 3 and calls == [0.0, crawl_rows.RETRY_SECONDS + 1]
    said = [r.getMessage() for r in caplog.records if "[crawl-rows]" in r.getMessage()]
    assert len(said) == 1 and "decided as an administrator's" in said[0]


def test_a_read_that_runs_past_its_limit_is_a_failed_read(monkeypatch):
    monkeypatch.setattr(crawl_rows, "READ_TIMEOUT_SECONDS", 0.05)

    async def slow():
        await asyncio.sleep(5)
        return [row("https://a.example.net")]
    base = counter("crawl_rows_unreadable_total")
    assert asyncio.run(crawl_rows.hosts(fetch=slow)) == frozenset()
    assert counter("crawl_rows_unreadable_total") - base == 1


@pytest.mark.parametrize("asked,answer", [("sib.example.net", "crawl"), ("SIB.Example.NET.", "crawl"), ("", "own"), ("elsewhere.example.net", "own")])
def test_decide_answers_for_a_host_by_name_without_case_or_a_trailing_dot(monkeypatch, asked, answer):
    rows_are(monkeypatch, row("https://sib.example.net:8443"))
    assert asyncio.run(crawl_rows.decide(asked)) == answer


# --- 3. the reader's mode row -----------------------------------------------------------------------------------

def test_the_mode_row_is_one_of_the_readers_modes_and_the_two_refusals_are_counted_reasons():
    assert "row" in peer_reader.MODES
    assert {"crawl_row_private", "crawl_row_port"} <= set(peer_reader.REASONS)
    with pytest.raises(ValueError):
        peer_reader.client("t_row", cls="D1", mode="rows", inner=httpx.MockTransport(Recorder()))


async def test_a_host_no_crawl_wrote_is_dialled_as_an_operator_dials(monkeypatch):
    rows_are(monkeypatch, row("https://sib.example.net:8443"), row("https://mine.example.org:8443", contact=ADMIN, peer_type="direct_peer"))

    def no_lookup(*a, **k):
        raise AssertionError("an administrator's row is not resolved by the guard")
    monkeypatch.setattr(socket, "getaddrinfo", no_lookup)
    rec = Recorder()
    async with rec.client("t_row_own") as c:
        r = await c.get("https://mine.example.org:8443/api/v1/federation/sync-watermark")
        r2 = await c.get("https://never-heard-of.example.net/x")
    assert r.status_code == r2.status_code == 200
    assert [str(q.url) for q in rec.seen] == ["https://mine.example.org:8443/api/v1/federation/sync-watermark", "https://never-heard-of.example.net/x"]


async def test_an_administrators_row_on_the_host_of_a_crawl_row_keeps_the_host_an_operators(monkeypatch):
    rows_are(monkeypatch, row("https://shared.example.net:8443"), row("https://shared.example.net:8443", contact=ADMIN, peer_type="direct_peer"))
    resolves(monkeypatch, {"shared.example.net": ["172.16.94.11"]})        # a private Docker address: the guard would refuse it
    rec = Recorder()
    async with rec.client("t_row_shared") as c:
        await c.get("https://shared.example.net:8443/x")
    assert [q.url.host for q in rec.seen] == ["shared.example.net"]


async def test_a_crawl_row_whose_name_is_public_is_dialled_pinned_to_the_checked_address(monkeypatch):
    rows_are(monkeypatch, row("https://far.example.net:8443"))
    resolves(monkeypatch, {"far.example.net": [PUBLIC_IP]})
    rec = Recorder()
    site = "t_row_public"
    base = counter("crawl_row_path_total", site=site, path="public")
    async with rec.client(site) as c:
        r = await c.get("https://far.example.net:8443/api/v1/federation/sync-watermark")
    assert r.status_code == 200 and len(rec.seen) == 1
    q = rec.seen[0]
    assert q.url.host == PUBLIC_IP and q.url.port == 8443 and q.headers["host"] == "far.example.net:8443"
    assert q.extensions["sni_hostname"] == "far.example.net" and q.headers["connection"] == "close"
    assert counter("crawl_row_path_total", site=site, path="public") - base == 1


@pytest.mark.parametrize("port,host_header", [(8443, "sib.example.net:8443"), (443, "sib.example.net")])
async def test_a_sibling_on_this_host_is_dialled_at_the_hosts_own_address_with_its_name(monkeypatch, port, host_header):
    rows_are(monkeypatch, row(f"https://sib.example.net:{port}"))
    resolves(monkeypatch, {"sib.example.net": ["172.16.94.11"]})
    rec = Recorder()
    site = f"t_row_same_host_{port}"
    base = counter("crawl_row_path_total", site=site, path="same_host")
    url = f"https://sib.example.net:{port}/x" if port != 443 else "https://sib.example.net/x"
    async with rec.client(site) as c:
        r = await c.get(url)
    assert r.status_code == 200 and len(rec.seen) == 1
    q = rec.seen[0]
    assert (q.url.host, q.url.port or 443) == (HOST_IP, port)               # the host's address, the same port
    assert q.headers["host"] == host_header and q.extensions["sni_hostname"] == "sib.example.net"
    assert q.headers["connection"] == "close"
    assert "172.16.94.11" not in str(q.url) and counter("crawl_row_path_total", site=site, path="same_host") - base == 1


@pytest.mark.parametrize("port", [80, 8080, 9443, 18443])
async def test_a_sibling_name_on_any_other_port_is_refused_before_a_connection(monkeypatch, port):
    rows_are(monkeypatch, row(f"https://sib.example.net:{port}"))
    resolves(monkeypatch, {"sib.example.net": ["172.16.94.11"]})
    rec = Recorder()
    site = f"t_row_port_{port}"
    base_refused = counter("peer_answer_refused_total", site=site, reason="crawl_row_port")
    base_path = counter("crawl_row_path_total", site=site, path="refused")
    async with rec.client(site) as c:
        with pytest.raises(peer_reader.PeerAnswerRefused) as e:
            await c.get(f"http://sib.example.net:{port}/x" if port == 80 else f"https://sib.example.net:{port}/x")
    assert e.value.reason == "crawl_row_port" and rec.seen == []
    assert counter("peer_answer_refused_total", site=site, reason="crawl_row_port") - base_refused == 1
    assert counter("crawl_row_path_total", site=site, path="refused") - base_path == 1


@pytest.mark.parametrize("address", ["127.0.0.1", "169.254.169.254", "0.0.0.0", "::1", "fe80::1", "100.64.0.9"])
async def test_a_crawl_row_name_that_resolves_to_loopback_link_local_or_another_non_public_address_is_refused(monkeypatch, address):
    rows_are(monkeypatch, row("https://sneaky.example.net:8443"))
    resolves(monkeypatch, {"sneaky.example.net": [address]})
    rec = Recorder()
    async with rec.client("t_row_nonpublic") as c:
        with pytest.raises(peer_reader.PeerAnswerRefused) as e:
            await c.get("https://sneaky.example.net:8443/api/v1/federation/agent-cards")
    assert e.value.reason == "crawl_row_private" and rec.seen == []


async def test_a_name_with_one_private_address_among_public_ones_is_never_dialled_on_the_private_one(monkeypatch):
    rows_are(monkeypatch, row("https://mixed.example.net:8443"))
    resolves(monkeypatch, {"mixed.example.net": ["172.16.1.5", PUBLIC_IP]})
    rec = Recorder()
    async with rec.client("t_row_mixed") as c:
        await c.get("https://mixed.example.net:8443/x")
    assert [q.url.host for q in rec.seen] == [HOST_IP]                      # this host's address, not the private one and not the public one


async def test_a_crawl_row_written_as_a_private_address_is_refused_and_not_sent_to_this_host(monkeypatch):
    rows_are(monkeypatch, row("https://172.16.0.5:8443"))
    rec = Recorder()
    async with rec.client("t_row_literal") as c:
        with pytest.raises(peer_reader.PeerAnswerRefused) as e:
            await c.get("https://172.16.0.5:8443/x")
    assert e.value.reason == "crawl_row_private" and rec.seen == []


async def test_a_special_use_name_is_refused(monkeypatch):
    rows_are(monkeypatch, row("https://box.local:8443"))
    resolves(monkeypatch, {"box.local": ["172.16.0.5"]})
    rec = Recorder()
    async with rec.client("t_row_reserved") as c:
        with pytest.raises(peer_reader.PeerAnswerRefused) as e:
            await c.get("https://box.local:8443/x")
    assert e.value.reason == "crawl_row_private" and rec.seen == []


async def test_a_sibling_name_is_refused_when_this_hosts_address_is_not_known(monkeypatch):
    monkeypatch.setattr(agent_locations, "_get_host_public_ip", lambda: "")
    rows_are(monkeypatch, row("https://sib.example.net:8443"))
    resolves(monkeypatch, {"sib.example.net": ["172.16.94.11"]})
    rec = Recorder()
    async with rec.client("t_row_noip") as c:
        with pytest.raises(peer_reader.PeerAnswerRefused) as e:
            await c.get("https://sib.example.net:8443/x")
    assert e.value.reason == "crawl_row_private" and rec.seen == []


async def test_a_crawl_row_whose_name_resolves_to_nothing_is_a_failed_connection_as_the_guard_makes_it(monkeypatch):
    rows_are(monkeypatch, row("https://gone.example.net:8443"))
    resolves(monkeypatch, {})
    rec = Recorder()
    async with rec.client("t_row_gone") as c:
        with pytest.raises(httpx.ConnectError):
            await c.get("https://gone.example.net:8443/x")
    assert rec.seen == []


async def test_the_answer_of_a_crawl_row_is_bounded_on_both_paths(monkeypatch):
    rows_are(monkeypatch, row("https://far.example.net:8443"), row("https://sib.example.net:8443"))
    resolves(monkeypatch, {"far.example.net": [PUBLIC_IP], "sib.example.net": ["172.16.94.11"]})
    rec = Recorder(body=b"x" * 5000)
    async with peer_reader.client("t_row_bound", cls="D1", mode="row", timeout=5.0, max_bytes=3000,
                                  inner=httpx.MockTransport(rec)) as c:
        for host in ("far.example.net", "sib.example.net"):
            with pytest.raises(peer_reader.PeerAnswerRefused) as e:
                await c.get(f"https://{host}:8443/x")
            assert e.value.reason == "too_large", host
    assert len(rec.seen) == 2


async def test_a_redirect_from_a_crawl_row_is_not_followed(monkeypatch):
    rows_are(monkeypatch, row("https://far.example.net:8443"))
    resolves(monkeypatch, {"far.example.net": [PUBLIC_IP]})
    seen = []

    def handler(request):
        seen.append(request.url.host)
        return httpx.Response(302, headers={"location": "https://169.254.169.254/latest/meta-data/"})
    async with peer_reader.client("t_row_redirect", cls="D1", mode="row", timeout=5.0, inner=httpx.MockTransport(handler)) as c:
        r = await c.get("https://far.example.net:8443/x")
    assert r.status_code == 302 and seen == [PUBLIC_IP]


async def test_the_decision_follows_the_rows_when_they_change(monkeypatch):
    rows_are(monkeypatch, row("https://sib.example.net:8443"))
    resolves(monkeypatch, {"sib.example.net": ["172.16.94.11"]})
    rec = Recorder()
    async with rec.client("t_row_confirm") as c:
        await c.get("https://sib.example.net:8443/x")                        # a crawl's row: this host's address
        rows_are(monkeypatch, row("https://sib.example.net:8443", contact=ADMIN, peer_type="direct_peer"))
        crawl_rows.invalidate()                                              # an administrator confirmed it
        await c.get("https://sib.example.net:8443/x")                        # now an administrator's row: as an operator dials it
    assert [q.url.host for q in rec.seen] == [HOST_IP, "sib.example.net"]



# ---- V0688 87-CR review: which rows speak for a host, one host form, no resolver, a set that is always built, one first read ----------------

@pytest.mark.parametrize("status", ["PENDING_APPROVAL", "REJECTED", "INACTIVE", "SUSPENDED", "", None])
def test_an_administrators_row_that_is_not_active_takes_no_host_out_of_the_set(status):
    """Any developer's POST /federation/peers/ makes a row (PENDING_APPROVAL, then whatever an administrator did with it): a row that is not ACTIVE
    is no administrator's word for its host."""
    crawl = row("https://shared.example.net:8443")
    other = row("https://shared.example.net:443", contact=ADMIN, peer_type="direct_peer", status=status)
    assert crawl_rows.hosts_from_rows([crawl, other]) == frozenset({"shared.example.net"})
    assert crawl_rows.hosts_from_rows([other, crawl]) == frozenset({"shared.example.net"})


def test_an_administrators_active_row_takes_the_host_out_whatever_case_the_status_is_written_in():
    crawl = row("https://shared.example.net:8443")
    for status in ("ACTIVE", "active", " Active "):
        assert crawl_rows.hosts_from_rows([crawl, row("https://shared.example.net", contact=ADMIN, peer_type="direct_peer", status=status)]) == frozenset()


@pytest.mark.parametrize("status", ["ACTIVE", "PENDING_APPROVAL", "REJECTED", "INACTIVE", None])
def test_a_crawl_written_row_is_in_the_set_whatever_its_status(status):
    assert crawl_rows.hosts_from_rows([row("https://far.example.net:8443", status=status)]) == frozenset({"far.example.net"})


async def test_a_pending_request_for_a_crawl_rows_host_leaves_the_host_decided_as_a_crawls(monkeypatch):
    rows_are(monkeypatch, row("https://far.example.net:8443"),
             row("https://far.example.net", contact=ADMIN, peer_type="direct_peer", status="PENDING_APPROVAL"))
    assert await crawl_rows.decide("far.example.net") == crawl_rows.CRAWL


@pytest.mark.parametrize("address, asked", [
    ("https://evil.example.com.:8443", "evil.example.com"),                  # the row keeps a trailing dot, the request does not
    ("https://evil.example.com:8443", "evil.example.com."),                  # and the other way round
    ("https://EVIL.Example.COM:8443", "evil.example.com"),
    ("https://xn--bcher-kva.example.com:8443", "bücher.example.com"),        # httpx's URL.host decodes an xn-- name to unicode
    ("https://bücher.example.com:8443", "xn--bcher-kva.example.com"),        # a row written in unicode, asked in its ASCII form
    ("https://XN--BCHER-KVA.example.com.:8443", "bücher.example.com."),
    ("https://[2001:db8::7]:8443", "2001:db8::7"),
])
async def test_one_host_is_one_host_whichever_form_the_row_and_the_request_write_it_in(monkeypatch, address, asked):
    rows_are(monkeypatch, row(address))
    assert await crawl_rows.decide(asked) == crawl_rows.CRAWL


async def test_the_form_holds_on_the_wire_httpx_gives_the_host_decoded_and_with_its_dot(monkeypatch):
    rows_are(monkeypatch, row("https://xn--bcher-kva.example.com.:8443"))
    for url in ("https://bücher.example.com/x", "https://xn--bcher-kva.example.com./x", "https://Bücher.Example.com./x"):
        monkeypatch.setattr(crawl_rows, "_ever_read", False)
        assert await crawl_rows.decide(httpx.URL(url).host) == crawl_rows.CRAWL, url


async def test_an_administrators_row_written_in_another_form_still_takes_the_host_out(monkeypatch):
    rows_are(monkeypatch, row("https://xn--bcher-kva.example.com:8443"),
             row("https://Bücher.example.com.", contact=ADMIN, peer_type="direct_peer"))
    assert await crawl_rows.decide("bücher.example.com") == crawl_rows.OWN


@pytest.mark.parametrize("address, also", [
    ("https://registry.theprotocol.cloud", "api.theprotocol.cloud"),
    ("https://nginx-a:8443", "api.theprotocol.cloud"),
    ("https://op-seoul.frame-b.theprotocol.cloud:8443", "op-seoul.op.theprotocol.cloud"),
    ("https://sbxalphaop.op-sandbox.internal:8443", "sbxalphaop.op.theprotocol.cloud"),
])
def test_a_row_is_in_the_set_under_the_host_as_written_and_as_the_dial_turns_its_name(address, also):
    found = crawl_rows.hosts_from_rows([row(address)])
    assert also in found and len(found) == 2


def test_building_the_set_asks_no_resolver_and_is_not_blocked_by_one(monkeypatch):
    """The set was built through routers/teg_integration._to_internal_mtls_url, which calls socket.gethostbyname for a name it has no rule for:
    one blocking lookup per row per refresh, on the event loop."""
    def forbidden(*a, **k):
        raise AssertionError("the set build asked the resolver")
    monkeypatch.setattr(socket, "gethostbyname", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    found = crawl_rows.hosts_from_rows([row(f"https://node{i}.example.com:8443") for i in range(50)] + [row("https://nginx-a")])
    assert len(found) == 52 and "node7.example.com" in found and "api.theprotocol.cloud" in found


class _Raising:
    admin_contact_email = CRAWL
    peer_type = "discovered"
    status = "ACTIVE"

    @property
    def base_url(self):
        raise ValueError("the address cannot be read")


def test_a_row_that_raises_is_skipped_and_counted_and_the_rest_of_the_set_is_built(caplog):
    before = counter("crawl_rows_row_skipped_total")
    rows = [row("https://[x"), _Raising(), row("https://good.example.com:8443"), row("https://also-good.example.com"),
            row("http://[::1", contact=ADMIN, peer_type="direct_peer")]
    with caplog.at_level(logging.WARNING, logger="agentvault_registry.core.crawl_rows"):
        found = crawl_rows.hosts_from_rows(rows)
    assert found == frozenset({"good.example.com", "also-good.example.com"})
    assert counter("crawl_rows_row_skipped_total") - before == 3
    assert sum("was skipped while the set was built" in r.getMessage() for r in caplog.records) <= 1       # said once per period


def test_a_bidi_or_unencodable_name_is_a_row_like_any_other_and_never_aborts_the_build(monkeypatch):
    found = crawl_rows.hosts_from_rows([row("https://a\u202eb.example.com"), row("https://\u0627\u0644.example.com\u05d0:8443"), row("https://ok.example.com")])
    assert "ok.example.com" in found


async def test_every_decision_that_asks_while_the_first_read_is_under_way_waits_for_that_one_read(monkeypatch):
    calls = []
    gate = asyncio.Event()

    async def fetch():
        calls.append(1)
        await gate.wait()
        return [row("https://far.example.net:8443")]
    answers = [asyncio.ensure_future(crawl_rows.decide("far.example.net", fetch=fetch)) for _ in range(20)]
    await asyncio.sleep(0.05)
    assert len(calls) == 1                                        # one read for twenty decisions
    assert not any(a.done() for a in answers)                     # nobody decided on an empty set meanwhile
    gate.set()
    assert set(await asyncio.gather(*answers)) == {crawl_rows.CRAWL}
    assert len(calls) == 1


async def test_a_first_read_that_the_rows_changed_under_is_dropped_counted_and_asked_again(monkeypatch):
    before = counter("crawl_rows_read_dropped_total")
    calls = []

    async def fetch():
        calls.append(1)
        if len(calls) == 1:
            crawl_rows.invalidate()             # a crawl wrote a row while this read was under way
            return []                           # a read that predates the row
        return [row("https://far.example.net:8443")]
    assert await crawl_rows.decide("far.example.net", fetch=fetch) == crawl_rows.CRAWL
    assert len(calls) == 2 and counter("crawl_rows_read_dropped_total") - before == 1


async def test_a_first_read_that_fails_is_not_asked_again_at_once_and_the_next_try_waits(monkeypatch):
    calls = []

    async def fetch():
        calls.append(1)
        raise RuntimeError("the database is away")
    assert await crawl_rows.decide("far.example.net", fetch=fetch) == crawl_rows.OWN
    assert await crawl_rows.decide("far.example.net", fetch=fetch) == crawl_rows.OWN
    assert len(calls) == 1
