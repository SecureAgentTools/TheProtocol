"""This host's own address in the outbound guard (V0688 87-CR; core/own_addresses, core/outbound_guard, core/peer_reader).

The guard's address rule lets a public address through, and this host's own address is public: behind it sit the host's
two web ports (443 the console, 8443 the federation lane) and every port Docker publishes. The rule here: a request that
resolves to an address of this host is made to 443 or 8443 only, and refused (`own_port`, before any connection) on any
other port, unless the client was built with own_ports (the bundle dial of a frame's SPIRE endpoint). The crawl-row
transport counts the own address as `same_host`, with the same two ports. No test touches the network: the resolver
answers from a table, the connection layer is a recorder.
"""
from __future__ import annotations

import asyncio
import logging
import socket
from types import SimpleNamespace

import httpx
import pytest
from prometheus_client import REGISTRY

from agentvault_registry.core import crawl_rows, outbound_guard as g, own_addresses, peer_reader
from agentvault_registry.services import frame_trust_manager as ftm

OWN = "93.184.215.77"                 # this host's own public address (a public address stands for it)
OWN6 = "2606:4700:4700::7777"         # and its IPv6 address
OTHER = "93.184.215.14"
CRAWL = "bfs-discovered@theprotocol.cloud"
DNS = {
    "host.example.com": [OWN],        # PUBLIC_HOSTNAME's answers
    "sibling.example.com": [OWN],
    "other.example.com": [OTHER],
    "mixed.example.com": [OTHER, OWN],
    "v6own.example.com": [OWN6],
    "mapped.example.com": ["::ffff:" + OWN],
}


@pytest.fixture(autouse=True)
def host(monkeypatch):
    """The resolver answers from DNS; PUBLIC_HOSTNAME names this host; no sandbox allowance; the looked-up set starts empty."""
    for k in ("SANDBOX_MODE", "CC_TARGET_ENVIRONMENT", "OUTBOUND_GUARD_SANDBOX_ALLOW_PRIVATE", "PUBLIC_IP", "OWN_PUBLIC_ADDRESSES"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("PUBLIC_HOSTNAME", "host.example.com")
    own_addresses.reset()

    def getaddrinfo(name, port, family=0, type=0, proto=0, flags=0):
        if name not in DNS:
            raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
        return [(socket.AF_INET6 if ":" in a else socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port or 0)) for a in DNS[name]]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    yield
    own_addresses.reset()


def counter(name, **labels):
    return REGISTRY.get_sample_value(name, labels) or 0.0


def refused(site, reason="own_port"):
    return counter("registry_outbound_refused_total", site=site, reason=reason)


def own_dials(site, port, outcome="dialled"):
    return counter("registry_outbound_own_address_total", site=site, port=port, outcome=outcome)


class Upstream:
    """The connection layer: records every request that reaches it and answers 200."""

    def __init__(self):
        self.seen = []
        self.transport = httpx.MockTransport(self)

    def __call__(self, request):
        self.seen.append(request)
        return httpx.Response(200, content=b"ok")


# --- 1. the set of own addresses ---------------------------------------------------------------------------------

def test_the_list_holds_ipv4_ipv6_and_mapped_forms_and_leaves_out_what_is_no_address(caplog):
    with caplog.at_level(logging.WARNING, logger="agentvault_registry.core.own_addresses"):
        found = own_addresses.parse_addresses(f" {OWN}, {OWN6} ,::ffff:{OTHER}, not-an-address, ,[{OWN6}]")
        again = own_addresses.parse_addresses("not-an-address")
    import ipaddress
    assert found == {ipaddress.ip_address(OWN), ipaddress.ip_address(OWN6), ipaddress.ip_address(OTHER)}
    assert again == frozenset()
    assert len([r for r in caplog.records if "not an address" in r.getMessage()]) == 1      # said once


async def test_the_set_is_the_list_the_public_ip_and_the_answers_of_the_hosts_name_both_families(monkeypatch):
    monkeypatch.setenv("OWN_PUBLIC_ADDRESSES", OWN6)
    monkeypatch.setenv("PUBLIC_IP", OTHER)
    asked = []

    async def lookup(name):
        asked.append(name)
        return [OWN, "2606:4700:4700::8888"]
    own = await own_addresses.own_addresses(lookup=lookup)
    assert {str(a) for a in own} == {OWN, OWN6, OTHER, "2606:4700:4700::8888"} and asked == ["host.example.com"]


async def test_the_name_is_api_theprotocol_cloud_when_none_is_given(monkeypatch):
    monkeypatch.delenv("PUBLIC_HOSTNAME", raising=False)
    asked = []

    async def lookup(name):
        asked.append(name)
        return [OWN]
    await own_addresses.own_addresses(lookup=lookup)
    assert asked == ["api.theprotocol.cloud"]


async def test_the_answers_are_held_for_the_ttl_then_asked_again():
    clock = [1000.0]
    asked = []

    async def lookup(name):
        asked.append(name)
        return [OWN]
    for _ in range(3):
        await own_addresses.own_addresses(lookup=lookup, now=lambda: clock[0])
    assert len(asked) == 1
    clock[0] += own_addresses.DNS_TTL_SECONDS - 1
    await own_addresses.own_addresses(lookup=lookup, now=lambda: clock[0])
    assert len(asked) == 1
    clock[0] += 2
    await own_addresses.own_addresses(lookup=lookup, now=lambda: clock[0])
    assert len(asked) == 2


async def test_a_failed_lookup_keeps_the_last_answer_and_is_tried_again_after_the_short_retry():
    clock = [1000.0]
    state = {"fail": False, "asked": 0}

    async def lookup(name):
        state["asked"] += 1
        if state["fail"]:
            raise OSError("no answer")
        return [OWN]
    first = await own_addresses.own_addresses(lookup=lookup, now=lambda: clock[0])
    state["fail"] = True
    clock[0] += own_addresses.DNS_TTL_SECONDS + 1
    kept = await own_addresses.own_addresses(lookup=lookup, now=lambda: clock[0])
    assert {str(a) for a in first} == {str(a) for a in kept} == {OWN} and state["asked"] == 2
    await own_addresses.own_addresses(lookup=lookup, now=lambda: clock[0] + 1)                # inside the retry: not asked
    assert state["asked"] == 2
    clock[0] += own_addresses.DNS_RETRY_SECONDS + 1
    await own_addresses.own_addresses(lookup=lookup, now=lambda: clock[0])
    assert state["asked"] == 3


async def test_a_process_whose_lookup_never_answers_has_the_env_entries_only_and_is_not_blocked_past_the_timeout(monkeypatch):
    monkeypatch.setattr(own_addresses, "DNS_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setenv("OWN_PUBLIC_ADDRESSES", OWN6)

    async def never(name):
        await asyncio.sleep(30)
    own = await asyncio.wait_for(own_addresses.own_addresses(lookup=never), 2)
    assert {str(a) for a in own} == {OWN6}


async def test_every_request_that_asks_while_the_first_lookup_is_under_way_waits_for_that_one_lookup():
    asked = []
    gate = asyncio.Event()

    async def lookup(name):
        asked.append(name)
        await gate.wait()
        return [OWN]
    tasks = [asyncio.ensure_future(own_addresses.own_addresses(lookup=lookup)) for _ in range(5)]
    await asyncio.sleep(0.05)
    assert not any(t.done() for t in tasks)
    gate.set()
    sets = await asyncio.gather(*tasks)
    assert len(asked) == 1 and all({str(a) for a in s} == {OWN} for s in sets)


def test_an_ipv4_mapped_address_is_the_ipv4_address_it_carries():
    own = own_addresses.parse_addresses(OWN)
    assert own_addresses.is_own("::ffff:" + OWN, own) and own_addresses.is_own(OWN, own) and not own_addresses.is_own(OTHER, own)
    assert not own_addresses.is_own("not an address", own)


# --- 2. the guard --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("scheme,port", [("http", 22), ("http", 80), ("https", 2222), ("https", 8035), ("https", 8391), ("https", 18443),
                                         ("https", 30663)])
async def test_a_name_that_resolves_to_this_host_is_refused_on_any_port_but_the_two_web_ports_before_a_connection(scheme, port):
    up = Upstream()
    site = f"t_own_refuse_{port}"
    before, own_before = refused(site), own_dials(site, "other", "refused")
    async with g.guarded_client(site, inner=up.transport) as c:
        with pytest.raises(g.OutboundRefused) as e:
            await c.get(f"{scheme}://sibling.example.com:{port}/x")
    assert e.value.reason == "own_port" and e.value.hop == "first" and up.seen == []
    assert refused(site) - before == 1 and own_dials(site, "other", "refused") - own_before == 1      # counted by site, port class, outcome
    assert own_dials(site, "other", "dialled") == 0


@pytest.mark.parametrize("port,label", [(443, "443"), (8443, "8443")])
async def test_the_two_web_ports_are_dialled_pinned_to_the_own_address_with_the_name_and_counted(port, label):
    up = Upstream()
    site = f"t_own_web_{port}"
    before, refused_before = own_dials(site, label), refused(site)
    async with g.guarded_client(site, inner=up.transport) as c:
        r = await c.get(f"https://sibling.example.com:{port}/x")
    assert r.status_code == 200 and len(up.seen) == 1
    q = up.seen[0]
    assert q.url.host == OWN and (q.url.port or 443) == port
    assert q.headers["host"] == ("sibling.example.com" if port == 443 else f"sibling.example.com:{port}")
    assert q.extensions["sni_hostname"] == "sibling.example.com"
    assert own_dials(site, label) - before == 1 and refused(site) == refused_before


async def test_an_address_written_as_the_destination_is_judged_the_same_way_mapped_form_included():
    up = Upstream()
    site = "t_own_literal"
    async with g.guarded_client(site, inner=up.transport) as c:
        for url in (f"http://{OWN}:8035/x", f"https://[::ffff:{OWN}]:22/x"):
            with pytest.raises(g.OutboundRefused) as e:
                await c.get(url)
            assert e.value.reason == "own_port"
        ok = await c.get(f"https://{OWN}/x")
    assert up.seen[0].url.host == OWN and ok.status_code == 200 and len(up.seen) == 1


async def test_a_name_with_one_own_address_among_others_is_refused_on_an_odd_port_and_dialled_on_a_web_port():
    up = Upstream()
    site = "t_own_mixed"
    async with g.guarded_client(site, inner=up.transport) as c:
        with pytest.raises(g.OutboundRefused) as e:
            await c.get("https://mixed.example.com:9000/x")
        assert e.value.reason == "own_port" and up.seen == []
        await c.get("https://mixed.example.com/x")
    assert len(up.seen) == 1 and up.seen[0].url.host in (OTHER, OWN)


async def test_a_name_that_resolves_to_a_mapped_own_address_is_this_host_too():
    up = Upstream()
    async with g.guarded_client("t_own_mapped", inner=up.transport) as c:
        with pytest.raises(g.OutboundRefused) as e:
            await c.get("https://mapped.example.com:8080/x")
    assert e.value.reason == "own_port" and up.seen == []


async def test_an_ipv6_address_of_this_host_in_the_list_is_treated_as_the_ipv4_address_is(monkeypatch):
    monkeypatch.setenv("OWN_PUBLIC_ADDRESSES", OWN6)
    up = Upstream()
    site = "t_own_v6"
    before = own_dials(site, "443")
    async with g.guarded_client(site, inner=up.transport) as c:
        with pytest.raises(g.OutboundRefused) as e:
            await c.get("https://v6own.example.com:8080/x")                    # an AAAA answer of our own address, on an odd port
        assert e.value.reason == "own_port" and up.seen == []
        with pytest.raises(g.OutboundRefused):
            await c.get(f"http://[{OWN6}]:22/x")                              # and the address as written
        r = await c.get("https://v6own.example.com/x")                         # on a web port, dialled pinned like the IPv4 one
    assert r.status_code == 200 and up.seen[0].url.host == OWN6 and own_dials(site, "443") - before == 1


async def test_a_public_address_that_is_not_this_hosts_is_dialled_on_any_port_and_is_not_counted_as_own():
    up = Upstream()
    site = "t_own_control"
    before = own_dials(site, "other"), own_dials(site, "443")
    async with g.guarded_client(site, inner=up.transport) as c:
        for port in (8080, 8035, 22):
            r = await c.get(f"http://other.example.com:{port}/x")
            assert r.status_code == 200
    assert len(up.seen) == 3 and (own_dials(site, "other"), own_dials(site, "443")) == before


async def test_a_client_built_with_own_ports_may_dial_a_published_port_of_this_host_and_the_dial_is_counted_as_other():
    up = Upstream()
    site = "t_own_ports_ok"
    before = own_dials(site, "other")
    async with g.guarded_client(site, inner=up.transport, own_ports=True) as c:
        r = await c.get("https://sibling.example.com:8815/.well-known/spiffe/bundle")
    assert r.status_code == 200 and up.seen[0].url.host == OWN and up.seen[0].url.port == 8815
    assert own_dials(site, "other") - before == 1


async def test_own_ports_does_not_open_the_private_ranges_or_anything_else():
    up = Upstream()
    async with g.guarded_client("t_own_ports_private", inner=up.transport, own_ports=True) as c:
        for url in ("https://127.0.0.1:8815/x", "https://169.254.169.254:8815/x", "http://10.0.0.5:8815/x"):
            with pytest.raises(g.OutboundRefused) as e:
                await c.get(url)
            assert e.value.reason != "own_port"
    assert up.seen == []


async def test_a_redirect_hop_to_this_hosts_odd_port_is_refused_the_way_the_first_address_is():
    def handler(request):
        if (request.url.port or 443) == 443:
            return httpx.Response(302, headers={"location": "https://sibling.example.com:8035/next"})
        return httpx.Response(200, content=b"ok")
    seen = []

    def record(request):
        seen.append(request.url.port or 443)
        return handler(request)
    site = "t_own_redirect"
    before = refused(site)
    async with g.guarded_client(site, inner=httpx.MockTransport(record)) as c:
        with pytest.raises(g.OutboundRefused) as e:
            await c.fetch("GET", "https://sibling.example.com/start", max_redirects=2)
    assert e.value.reason == "own_port" and e.value.hop == "redirect" and seen == [443]
    assert refused(site) - before == 1


async def test_inspect_destination_says_what_the_guard_decides_without_counting():
    site_before = refused("t_never")
    odd = await g.inspect_destination("https://sibling.example.com:8035/x")
    web = await g.inspect_destination("https://sibling.example.com/x")
    allowed = await g.inspect_destination("https://sibling.example.com:8035/x", own_ports=True)
    other = await g.inspect_destination("https://other.example.com:8035/x")
    assert (odd.refusal, odd.own, odd.addresses) == ("own_port", True, ())
    assert (web.refusal, web.own, web.addresses) == (None, True, (OWN,))
    assert (allowed.refusal, allowed.own) == (None, True) and (other.refusal, other.own) == (None, False)
    assert refused("t_never") == site_before


def test_own_port_is_a_reason_a_call_site_can_record_and_the_counter_label_sets_stay_fixed():
    assert "own_port" in g.REASONS
    g.record_refusal("t_own_recorded", "own_port")
    assert refused("t_own_recorded") >= 1
    for port in (22, 8035, 65000, "x"):
        g.count_own("t_own_labels", port, "dialled")
    g.count_own("t_own_labels", 443, "dialled")
    g.count_own("t_own_labels", 8443, "refused")
    g.count_own("t_own_labels", 443, "nonsense")                  # an outcome that is not one of the two reads as refused
    assert own_dials("t_own_labels", "other") == 4 and own_dials("t_own_labels", "443") == 1
    assert own_dials("t_own_labels", "8443", "refused") == 1 and own_dials("t_own_labels", "443", "refused") == 1
    assert counter("registry_outbound_own_address_total", site="t_own_labels", port="8035", outcome="dialled") == 0


async def test_a_host_whose_own_lookup_fails_is_guarded_as_before_and_no_request_fails_for_it(monkeypatch):
    own_addresses.reset()

    async def broken(name):
        raise OSError("resolver down")
    monkeypatch.setattr(own_addresses, "_lookup", broken)
    up = Upstream()
    async with g.guarded_client("t_own_lookup_down", inner=up.transport) as c:
        r = await c.get("https://sibling.example.com:8035/x")
    assert r.status_code == 200 and len(up.seen) == 1


# --- 3. the bundle dial of the invitation intake and approve ---------------------------------------------------------

async def test_the_bundle_dial_may_reach_a_frames_published_port_on_this_host_on_the_first_hop_only():
    def handler(request):
        if request.url.path == "/start":
            return httpx.Response(302, headers={"location": "https://sibling.example.com:8816/next"})
        return httpx.Response(200, content=b"bundle")
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=5.0)
    try:
        r, refusal = await ftm._dial_checked(http, "GET", "https://sibling.example.com:8815/bundle", False)
        assert refusal is None and r.status_code == 200
        r, refusal = await ftm._dial_checked(http, "GET", "https://sibling.example.com:8815/start", False)
        assert r is None and "internal address" in refusal                    # the redirect hop is a hop nobody chose: not this host's port
    finally:
        await http.aclose()


# --- 4. the crawl-row transport -------------------------------------------------------------------------------------

def crawl_row(url):
    return SimpleNamespace(base_url=url, admin_contact_email=CRAWL, peer_type="discovered", status="ACTIVE")


@pytest.fixture
def rows(monkeypatch):
    for name, value in (("_hosts", frozenset()), ("_read_at", 0.0), ("_next_try_at", 0.0), ("_ever_read", False), ("_first_task", None)):
        monkeypatch.setattr(crawl_rows, name, value)

    def are(*items):
        async def fetch():
            return list(items)
        monkeypatch.setattr(crawl_rows, "_fetch_rows", fetch)
    return are


def row_client(up, site):
    return peer_reader.client(site, cls="D1", mode="row", timeout=5.0, inner=up.transport)


@pytest.mark.parametrize("port,host_header", [(8443, "sibling.example.com:8443"), (443, "sibling.example.com")])
async def test_a_crawl_row_whose_name_resolves_to_this_host_counts_same_host_and_is_dialled_pinned_with_its_name(rows, port, host_header):
    rows(crawl_row(f"https://sibling.example.com:{port}"))
    up = Upstream()
    site = f"t_own_row_{port}"
    same, public = (counter("crawl_row_path_total", site=site, path=p) for p in ("same_host", "public"))
    async with row_client(up, site) as c:
        r = await c.get(f"https://sibling.example.com:{port}/x" if port != 443 else "https://sibling.example.com/x")
    assert r.status_code == 200 and len(up.seen) == 1
    q = up.seen[0]
    assert (q.url.host, q.url.port or 443) == (OWN, port) and q.headers["host"] == host_header
    assert q.extensions["sni_hostname"] == "sibling.example.com" and q.headers["connection"] == "close"
    assert counter("crawl_row_path_total", site=site, path="same_host") - same == 1
    assert counter("crawl_row_path_total", site=site, path="public") == public


@pytest.mark.parametrize("port", [22, 8035, 8391, 18443])
async def test_a_crawl_row_naming_this_hosts_address_on_another_port_is_refused_as_a_row_port_before_a_connection(rows, port):
    rows(crawl_row(f"https://sibling.example.com:{port}"))
    up = Upstream()
    site = f"t_own_row_port_{port}"
    answer = counter("peer_answer_refused_total", site=site, reason="crawl_row_port")
    path = counter("crawl_row_path_total", site=site, path="refused")
    async with row_client(up, site) as c:
        with pytest.raises(peer_reader.PeerAnswerRefused) as e:
            await c.get(f"https://sibling.example.com:{port}/x")
    assert e.value.reason == "crawl_row_port" and up.seen == []
    assert counter("peer_answer_refused_total", site=site, reason="crawl_row_port") - answer == 1
    assert counter("crawl_row_path_total", site=site, path="refused") - path == 1


async def test_a_crawl_row_written_as_this_hosts_address_takes_the_same_rule(rows):
    rows(crawl_row(f"https://{OWN}:8443"), crawl_row(f"https://{OWN}:8035"))
    up = Upstream()
    site = "t_own_row_literal"
    async with row_client(up, site) as c:
        ok = await c.get(f"https://{OWN}:8443/x")
        with pytest.raises(peer_reader.PeerAnswerRefused) as e:
            await c.get(f"https://{OWN}:8035/x")
    assert ok.status_code == 200 and e.value.reason == "crawl_row_port" and len(up.seen) == 1


async def test_a_crawl_row_on_a_public_address_that_is_not_this_hosts_is_still_public_on_any_port(rows):
    rows(crawl_row("https://other.example.com:9443"))
    up = Upstream()
    site = "t_own_row_public"
    public = counter("crawl_row_path_total", site=site, path="public")
    async with row_client(up, site) as c:
        r = await c.get("https://other.example.com:9443/x")
    assert r.status_code == 200 and counter("crawl_row_path_total", site=site, path="public") - public == 1


async def test_the_row_transport_counts_every_own_address_request_by_site_port_class_and_outcome(rows):
    rows(crawl_row("https://sibling.example.com:8443"), crawl_row("https://sibling.example.com:8035"))
    up = Upstream()
    site = "t_own_row_counts"
    base = {k: own_dials(site, *k) for k in (("8443", "dialled"), ("other", "refused"), ("other", "dialled"))}
    async with row_client(up, site) as c:
        await c.get("https://sibling.example.com:8443/x")
        for _ in range(2):
            with pytest.raises(peer_reader.PeerAnswerRefused):
                await c.get("https://sibling.example.com:8035/x")
    assert own_dials(site, "8443") - base[("8443", "dialled")] == 1
    assert own_dials(site, "other", "refused") - base[("other", "refused")] == 2
    assert own_dials(site, "other") == base[("other", "dialled")]


async def test_the_row_transport_counts_the_same_host_dial_of_a_sibling_name_on_a_private_address(rows, monkeypatch):
    """A sibling whose name resolves to a private address is dialled at the host's own public address on 443 and 8443 only
    (the operator layer): both its dial and its refusal are own-address requests."""
    DNS["inner.example.com"] = ["172.16.94.11"]
    monkeypatch.setattr(crawl_rows, "same_host_address", lambda: OWN)
    rows(crawl_row("https://inner.example.com:8443"), crawl_row("https://inner.example.com:9000"))
    up = Upstream()
    site = "t_own_row_inner"
    dialled, refused_n = own_dials(site, "8443"), own_dials(site, "other", "refused")
    async with row_client(up, site) as c:
        await c.get("https://inner.example.com:8443/x")
        with pytest.raises(peer_reader.PeerAnswerRefused):
            await c.get("https://inner.example.com:9000/x")
    assert own_dials(site, "8443") - dialled == 1 and own_dials(site, "other", "refused") - refused_n == 1


# --- 5. what the set holds, said where a read-back finds it -----------------------------------------------------------

def gauge(source):
    return REGISTRY.get_sample_value("registry_own_addresses", {"source": source})


async def test_the_set_says_what_each_source_holds_in_the_gauge_and_in_one_log_line(monkeypatch, caplog):
    monkeypatch.setenv("OWN_PUBLIC_ADDRESSES", f"{OWN6}, 2606:4700:4700::9999")
    monkeypatch.setenv("PUBLIC_IP", OTHER)

    async def lookup(name):
        return [OWN]
    with caplog.at_level(logging.INFO, logger="agentvault_registry.core.own_addresses"):
        for _ in range(3):
            await own_addresses.own_addresses(lookup=lookup)
    lines = [r.getMessage() for r in caplog.records if "[own-addresses] the set holds" in r.getMessage()]
    assert len(lines) == 1                                       # one line for a set that did not change
    assert "4 address(es)" in lines[0] and OWN in lines[0] and OTHER in lines[0] and OWN6 in lines[0] and "dns answered: yes" in lines[0]
    assert (gauge("env"), gauge("public_ip"), gauge("dns")) == (2.0, 1.0, 1.0)
    assert own_addresses.sources() == {"env": sorted(["2606:4700:4700::9999", OWN6]), "public_ip": [OTHER], "dns": [OWN]}


async def test_a_set_that_changes_is_said_again_and_a_host_whose_lookup_never_answered_says_so(monkeypatch, caplog):
    async def nothing(name):
        return []
    with caplog.at_level(logging.INFO, logger="agentvault_registry.core.own_addresses"):
        await own_addresses.own_addresses(lookup=nothing)
        assert gauge("dns") == 0.0
        monkeypatch.setenv("OWN_PUBLIC_ADDRESSES", OWN)
        await own_addresses.own_addresses(lookup=nothing)
    lines = [r.getMessage() for r in caplog.records if "[own-addresses] the set holds" in r.getMessage()]
    assert len(lines) == 2 and "dns answered: no" in lines[0] and "1 address(es)" in lines[1] and gauge("env") == 1.0


async def test_warm_asks_once_at_start_and_never_raises(monkeypatch):
    await own_addresses.warm()
    assert own_addresses.sources()["dns"] == [OWN] and gauge("dns") == 1.0     # PUBLIC_HOSTNAME's answer, through the patched resolver

    async def boom():
        raise RuntimeError("no")
    monkeypatch.setattr(own_addresses, "own_addresses", boom)
    await own_addresses.warm()


def test_the_start_of_a_worker_warms_the_set():
    import inspect
    from agentvault_registry import main
    text = inspect.getsource(main)
    assert "_own_addresses.warm()" in text


# --- 6. the controls: what each test above measures ---------------------------------------------------------------------

async def test_control_without_the_own_check_the_odd_port_goes_through(monkeypatch):
    monkeypatch.setattr(own_addresses, "is_own", lambda address, own: False)
    up = Upstream()
    async with g.guarded_client("t_own_mut_check", inner=up.transport) as c:
        r = await c.get("https://sibling.example.com:8035/x")
    assert r.status_code == 200 and up.seen[0].url.port == 8035


async def test_control_without_the_port_rule_the_web_ports_are_refused_too(monkeypatch):
    monkeypatch.setattr(own_addresses, "SAME_HOST_PORTS", ())
    up = Upstream()
    async with g.guarded_client("t_own_mut_port", inner=up.transport) as c:
        with pytest.raises(g.OutboundRefused) as e:
            await c.get("https://sibling.example.com/x")
    assert e.value.reason == "own_port" and up.seen == []


async def test_control_a_row_transport_that_ignores_the_guards_own_refusal_would_have_dialled_the_port(rows, monkeypatch):
    """The row transport maps the guard's own_port to its own refusal. With the guard's own check off, the odd port reaches the
    connection: the refusal in the row tests above comes from the own rule, not from the row transport's other checks."""
    monkeypatch.setattr(own_addresses, "is_own", lambda address, own: False)
    rows(crawl_row("https://sibling.example.com:8035"))
    up = Upstream()
    async with row_client(up, "t_own_mut_row") as c:
        r = await c.get("https://sibling.example.com:8035/x")
    assert r.status_code == 200 and up.seen[0].url.port == 8035
