"""V0688 87-CR: the registry card fan-out writes a peer row only for a node it could reach the way a crawl-written row is dialled.

On a REAL PostgreSQL through the REAL pull (background_tasks/federation_sync.FederationSyncWorker._pull_registry_cards_via_fanout): a parent's
table names nodes this registry never asked. Before a row is written for a name, the pull asks the node once (core/crawl_reach: its public
registry config, in the reader's mode `row`, the host decided as a crawl-written row's host). Pinned: a node that answers gets its row (typed
`discovered`, the contact address a crawl writes) and the reader is told to read the rows again at once; a node that does not answer gets none
and the refusal is counted (`federation_fanout_peer_refused_total{reason="unreached"}`); a node on this host is reached at this host's public
address, never the private one; a node that already has a row is not asked, nor is anything asked in mode `own` (which writes no name); a node not
reached is not asked again on the next pulls.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE. The wire is a mock transport under the REAL reader, the names a table.
"""
from __future__ import annotations

import os
import socket
from types import SimpleNamespace

import httpx
import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.core import crawl_reach, crawl_rows, peer_reader  # noqa: E402
from tests import _peer_reader_fakes as fakes  # noqa: E402
from tests.test_crawl_write_v0688 import HOST_IP, SAME_HOST, Names, counter  # noqa: E402

OWN_TD = "sandbox-r.regulator.test"
PARENT = {"name": "Sandbox Alpha", "td": "sandbox-a.test", "url": "http://alpha.example:8000"}
NAMES = {"far.example.com": "93.184.216.50", "dark.example.com": "93.184.216.51", "sibling.example.com": SAME_HOST, "old.example.com": "93.184.216.52"}
CONFIG_OK = httpx.Response(200, json={"self": {"host": "x"}})


def card(name, td, etag="e1"):
    return {"identity": {"registry_name": name, "trust_domain": td, "spiffe_id": f"spiffe://{td}/registry/{name.lower().replace(' ', '-')}"},
            "lifecycle": {"card_etag": etag}}


def entry(name, td, url, etag="e1"):
    return {"peer_name": name, "base_url": url, "trust_domain": td, "card": card(name, td, etag), "card_etag": etag,
            "card_signature_verified": True}


@pytest.fixture
async def world(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as db:
        db.add(models.Developer(id=1, name="admin", email="admin@example.org", hashed_password="x", handle="admin", is_verified=True,
                                is_admin=True))
        db.add(models.PeerRegistry(owner_developer_id=1, name=PARENT["name"], base_url=PARENT["url"], admin_contact_email="ops@example.org",
                                   status="ACTIVE", discovery_auth_info={}, peer_type="frame", trust_domain=PARENT["td"]))
        await db.commit()
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", OWN_TD)
    monkeypatch.delenv("REGISTRY_FEDERATION_NAME", raising=False)
    monkeypatch.delenv("REGISTRY_CARD_FANOUT_MODE", raising=False)
    from agentvault_registry.config import settings
    from agentvault_registry.routers import agent_locations as al
    monkeypatch.setattr(settings, "REGISTRY_NAME", "sandbox-r")
    monkeypatch.setattr(al, "_get_host_public_ip", lambda: HOST_IP)
    monkeypatch.setattr(socket, "getaddrinfo", Names(NAMES))
    crawl_reach._failed_at.clear()
    yield SimpleNamespace(mk=mk, asked=[], configs={}, tracked=None)
    await engine.dispose()


async def rows(w):
    async with w.mk() as db:
        return {r.name: r for r in (await db.execute(select(models.PeerRegistry))).scalars().all()}


async def pull(w, monkeypatch, answer):
    """The parent answers `answer` on its registry-cards route; `w.configs` says what each node answers on its public registry config."""
    from agentvault_registry.background_tasks import federation_sync as fs

    def handler(request: httpx.Request) -> httpx.Response:
        host = (request.headers.get("host") or request.url.host).rsplit(":", 1)[0]
        w.asked.append((request.url.host, host, request.url.path))
        if request.url.path.endswith("/registry-cards"):
            return httpx.Response(200, json=answer)
        if request.url.path == "/api/v1/public/registry-config":
            return w.configs.get(host, httpx.Response(404))
        return httpx.Response(404)
    factory = w.mk
    if w.tracked is not None:                      # a test that asks which sessions are inside a transaction at a moment
        def factory():
            session = w.mk()
            w.tracked.append(session)
            return session
    monkeypatch.setattr(fs, "AsyncSessionLocal", factory)
    monkeypatch.setattr(peer_reader, "client", fakes.stand_in(handler))
    async with w.mk() as db:
        parent = (await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.name == PARENT["name"]))).scalar_one()
    await fs.FederationSyncWorker()._pull_registry_cards_via_fanout([parent], f"spiffe://{OWN_TD}/registry/sandbox-r")


def reads_of(w, host):
    return [a for a in w.asked if a[1] == host and a[2] == "/api/v1/public/registry-config"]


def refused():
    return counter("federation_fanout_peer_refused_total", registry="sandbox-r", reason="unreached")


@pytest.mark.asyncio
async def test_a_node_that_answers_gets_a_row_typed_and_marked_as_a_crawl_writes_it_and_the_reader_reads_the_rows_again(world, monkeypatch,
                                                                                                                         announced):
    world.configs["far.example.com"] = CONFIG_OK
    crawl_rows._read_at = float("inf")
    await pull(world, monkeypatch, [entry("Far Frame", "far.test", "https://far.example.com:8443")])
    got = await rows(world)
    assert got["Far Frame"].peer_type == "discovered" and got["Far Frame"].admin_contact_email == "admin@local"
    assert got["Far Frame"].base_url == "https://far.example.com:8443"                      # the row keeps the lane the table named
    assert [a[0] for a in reads_of(world, "far.example.com")] == ["93.184.216.50"]          # asked once, at the address the guard checked
    assert crawl_rows._read_at == float("-inf") and announced == [1]                    # every worker is told, once


@pytest.mark.asyncio
async def test_a_node_that_does_not_answer_gets_no_row_and_the_refusal_is_counted(world, monkeypatch, announced):
    world.configs["dark.example.com"] = httpx.Response(500)
    before = refused()
    crawl_rows._read_at = float("inf")
    await pull(world, monkeypatch, [entry("Dark Frame", "dark.test", "https://dark.example.com:8443")])
    assert sorted(await rows(world)) == [PARENT["name"]]
    assert refused() - before == 1
    assert crawl_rows._read_at == float("inf") and announced == []                      # nothing written: nothing to read again


@pytest.mark.asyncio
async def test_a_node_on_this_host_is_asked_at_this_hosts_public_address_and_gets_its_row(world, monkeypatch):
    world.configs["sibling.example.com"] = CONFIG_OK
    await pull(world, monkeypatch, [entry("Sibling Op", "sibling.test", "https://sibling.example.com:8443")])
    assert "Sibling Op" in await rows(world)
    assert [a[0] for a in reads_of(world, "sibling.example.com")] == [HOST_IP]              # never the private address


@pytest.mark.asyncio
async def test_a_name_that_resolves_to_loopback_gets_no_row_and_nothing_is_dialled(world, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", Names({**NAMES, "loop.example.com": "127.0.0.1"}))
    world.configs["loop.example.com"] = CONFIG_OK
    before = refused()
    await pull(world, monkeypatch, [entry("Loop Frame", "loop.test", "https://loop.example.com:8443")])
    assert "Loop Frame" not in await rows(world)
    assert reads_of(world, "loop.example.com") == [] and refused() - before == 1


@pytest.mark.asyncio
async def test_a_node_that_already_has_a_row_is_not_asked_and_takes_its_card_as_before(world, monkeypatch):
    async with world.mk() as db:
        db.add(models.PeerRegistry(owner_developer_id=1, name="Old Far", base_url="https://old.example.com", admin_contact_email="admin@local",
                                   status="ACTIVE", discovery_auth_info={}, peer_type="discovered", trust_domain="old.test",
                                   cached_registry_card=card("Old Far", "old.test", "o1")))
        await db.commit()
    await pull(world, monkeypatch, [entry("Old Far", "old.test", "https://old.example.com", etag="o2")])
    got = await rows(world)
    assert got["Old Far"].cached_registry_card["lifecycle"]["card_etag"] == "o2"
    assert reads_of(world, "old.example.com") == []


@pytest.mark.asyncio
async def test_mode_own_writes_no_name_and_asks_no_node(world, monkeypatch):
    monkeypatch.setenv("REGISTRY_CARD_FANOUT_MODE", "own")
    world.configs["far.example.com"] = CONFIG_OK
    await pull(world, monkeypatch, [entry("Far Frame", "far.test", "https://far.example.com:8443")])
    assert sorted(await rows(world)) == [PARENT["name"]] and reads_of(world, "far.example.com") == []


@pytest.mark.asyncio
async def test_a_node_not_reached_is_not_asked_again_by_the_next_pulls_and_is_when_it_answers_later(world, monkeypatch):
    world.configs["dark.example.com"] = httpx.Response(500)
    table = [entry("Dark Frame", "dark.test", "https://dark.example.com:8443")]
    for _ in range(3):
        await pull(world, monkeypatch, table)
    assert len(reads_of(world, "dark.example.com")) == 1 and "Dark Frame" not in await rows(world)
    crawl_reach._failed_at.clear()                                                      # the while is over
    world.configs["dark.example.com"] = CONFIG_OK
    await pull(world, monkeypatch, table)
    assert "Dark Frame" in await rows(world) and len(reads_of(world, "dark.example.com")) == 2



# ---- V0688 87-CR review: the reach check is made outside the open transaction, and a pass asks a bounded number of nodes ----------------------------

@pytest.mark.asyncio
async def test_the_node_is_asked_with_no_database_transaction_open(world, monkeypatch):
    """The lookups before the check are reads in a session of their own: left open, the connection is held for up to READ_TIMEOUT_SECONDS for each name that
    does not answer."""
    world.configs["far.example.com"] = CONFIG_OK
    world.tracked = []
    open_when_asked = []
    real = crawl_reach.reached

    async def watching(base_url, **kw):
        open_when_asked.append([sess.in_transaction() for sess in world.tracked])
        return await real(base_url, **kw)
    monkeypatch.setattr(crawl_reach, "reached", watching)
    await pull(world, monkeypatch, [entry("Far Frame", "far.test", "https://far.example.com:8443")])
    assert open_when_asked and all(not any(flags) for flags in open_when_asked), open_when_asked
    assert "Far Frame" in await rows(world)                    # and the row is still written, after the node answered


def _dark_table(n):
    names = {f"dark{i}.example.com": f"93.184.217.{i}" for i in range(n)}
    return names, [entry(f"Dark {i}", f"dark{i}.test", f"https://dark{i}.example.com:8443") for i in range(n)]


@pytest.mark.asyncio
async def test_a_pass_asks_at_most_its_budget_of_nodes_and_the_rest_wait_for_the_next_pass(world, monkeypatch):
    names, table = _dark_table(7)
    monkeypatch.setattr(socket, "getaddrinfo", Names({**NAMES, **names}))
    monkeypatch.setattr(crawl_reach, "MAX_PER_CYCLE", 3)
    before_unreached = refused()
    before_budget = counter("federation_fanout_peer_refused_total", registry="sandbox-r", reason="reach_budget")
    await pull(world, monkeypatch, table)
    asked = {a[1] for a in world.asked if a[2] == "/api/v1/public/registry-config"}
    assert len(asked) == 3
    assert refused() - before_unreached == 3
    assert counter("federation_fanout_peer_refused_total", registry="sandbox-r", reason="reach_budget") - before_budget == 4
    assert sorted(await rows(world)) == [PARENT["name"]]
    for expected_total in (6, 7):                               # a node asked before costs no budget: each pass reaches three new ones
        await pull(world, monkeypatch, table)
        assert len({a[1] for a in world.asked if a[2] == "/api/v1/public/registry-config"}) == expected_total
    assert all(len(reads_of(world, f"dark{i}.example.com")) == 1 for i in range(7))        # every node asked once, none twice


@pytest.mark.asyncio
async def test_a_node_the_budget_did_not_reach_is_asked_and_gets_its_row_on_the_next_pass(world, monkeypatch):
    names, table = _dark_table(4)
    monkeypatch.setattr(socket, "getaddrinfo", Names({**NAMES, **names}))
    monkeypatch.setattr(crawl_reach, "MAX_PER_CYCLE", 2)
    for i in range(4):
        world.configs[f"dark{i}.example.com"] = CONFIG_OK
    await pull(world, monkeypatch, table)
    assert sorted(n for n in await rows(world) if n != PARENT["name"]) == ["Dark 0", "Dark 1"]
    await pull(world, monkeypatch, table)
    assert sorted(n for n in await rows(world) if n != PARENT["name"]) == ["Dark 0", "Dark 1", "Dark 2", "Dark 3"]
