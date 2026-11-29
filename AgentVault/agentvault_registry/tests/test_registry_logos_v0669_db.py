"""Batch B P5 O1 (order gwo_f2a49921, session-volume) on a REAL Postgres, through the real routes: the peer is found among the ACTIVE peer_registries rows by the console's own key
rule, the icon it names is the one its stored card names (visual.icon_url, and its icon_etag keys the cache), an INACTIVE or unknown peer is a 404, and this registry's own
icon is read from registry_card_assets. Only the network is faked: the peer's dial.

Skipped unless REGISTRY_LOGOS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...). Skipped, never silently passed.
"""
from __future__ import annotations

import io
import os

import httpx
import pytest

DB = os.environ.get("REGISTRY_LOGOS_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres database it may WIPE: set REGISTRY_LOGOS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import FastAPI  # noqa: E402
from PIL import Image  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import database  # noqa: E402
from agentvault_registry.core.federation_auth import require_peer_registry_identity  # noqa: E402
from agentvault_registry.routers import registry_logos as route  # noqa: E402
from agentvault_registry.services import card_icons as ci  # noqa: E402
from agentvault_registry.services import registry_logos as rl  # noqa: E402


def _png(color):
    out = io.BytesIO()
    Image.new("RGBA", (32, 32), color).save(out, "PNG")
    return out.getvalue()


CARD = {"identity": {"registry_name": "Amsterdam"}, "visual": {"icon_url": "/static/registry-cards/eu.example.org_registry_amsterdam/icon.png"}}


class _Redis:
    def __init__(self):
        self.d = {}

    async def get(self, k):
        return self.d.get(k)

    async def set(self, k, v, nx=False, ex=None):
        if nx and k in self.d:
            return None
        self.d[k] = v
        return True

    async def delete(self, k):
        self.d.pop(k, None)


@pytest.fixture
async def world(monkeypatch):
    from agentvault_registry.models import Base
    engine = create_async_engine(DB)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        await s.execute(text("SET session_replication_role = replica"))     # the owner developer is not what is tested
        for name, url, status, verified, card in (
                ("evil", "https://evil.example.org:8443", "ACTIVE", False, dict(CARD, visual={"icon_url": "/static/evil.png"})),     # a relayed card that claims the name: first by id
                ("op-amsterdam", "https://amsterdam.op.example.org:8443", "ACTIVE", True, CARD),
                ("op-lisbon", "https://lisbon.op.example.org:8443", "INACTIVE", True, dict(CARD, identity={"registry_name": "Lisbon"})),
                ("op-shenzhen", "https://shenzhen.op.example.org:8443", "ACTIVE", True, {"identity": {"registry_name": "Shenzhen"}, "visual": {}})):
            await s.execute(text("INSERT INTO peer_registries (owner_developer_id, name, base_url, admin_contact_email, status, discovery_auth_info, cached_registry_card, card_signature_verified, "
                                 "health_check_failure_count, auto_slash_enabled, auto_slash_max_avt, registered_at) VALUES (1, :n, :u, 'x@example.org', :s, '{}', CAST(:c AS JSONB), :v, 0, false, 0, now())"),
                            {"n": name, "u": url, "s": status, "v": verified, "c": __import__("json").dumps(card)})
        await s.execute(text("INSERT INTO registry_card_assets (kind, content, mime, ext, sha256, size_bytes) VALUES ('icon', :b, 'image/png', 'png', 'x', 1)"), {"b": _png((1, 2, 3, 255))})
        await s.commit()
    redis = _Redis()
    dials = []

    async def redis_handle():
        return redis

    async def dial_plan(db, base_url):
        dials.append(base_url)
        return (base_url, {}, {})

    async def fetch_from_peer(plan):
        return _png((200, 10, 10, 255))
    monkeypatch.setattr(ci, "redis_handle", redis_handle)
    monkeypatch.setattr(rl, "dial_plan", dial_plan)
    monkeypatch.setattr(rl, "fetch_from_peer", fetch_from_peer)
    app = FastAPI()
    app.include_router(route.router)

    async def get_db():
        async with maker() as s:
            yield s
    app.dependency_overrides[database.get_db] = get_db
    app.dependency_overrides[require_peer_registry_identity] = lambda: "spiffe://peer.example.org/service/registry"

    async def get(path):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://reg.test") as c:
            return await c.get(path)
    yield get, dials, maker
    await engine.dispose()


async def test_a_peer_is_found_by_its_row_name_or_a_verified_cards_name_and_a_relayed_claim_never_wins(world):
    get, dials, _ = world
    for name in ("amsterdam", "Amsterdam", "op-amsterdam"):
        r = await get(f"/api/v1/public/registry-cards/{name}/icon")
        assert r.status_code == 200 and r.headers["content-type"] == "image/png", (name, r.text)
    assert dials == ["https://amsterdam.op.example.org:8443"], "the row `evil` (lower id, unverified card claiming Amsterdam) is never dialled for it; the three spellings are one peer, dialled once"
    r = await get("/api/v1/public/registry-cards/evil/icon")        # its own name is its own: a row answers to its own name, and only that
    assert r.status_code == 200 and dials[-1] == "https://evil.example.org:8443"


async def test_an_inactive_peer_an_unknown_name_and_a_card_with_no_icon_are_404s_that_say_why(world):
    get, dials, _ = world
    assert (await get("/api/v1/public/registry-cards/lisbon/icon")).json()["detail"] == "no registry card named lisbon here"
    assert (await get("/api/v1/public/registry-cards/nowhere/icon")).json()["detail"] == "no registry card named nowhere here"
    assert (await get("/api/v1/public/registry-cards/shenzhen/icon")).json()["detail"] == "shenzhen's card names no icon"
    assert dials == []


async def test_a_logo_under_another_path_reads_the_peer_again(world):
    get, dials, maker = world
    assert (await get("/api/v1/public/registry-cards/amsterdam/icon")).status_code == 200
    async with maker() as s:
        await s.execute(text("UPDATE peer_registries SET cached_registry_card = jsonb_set(cached_registry_card, '{visual,icon_url}', '\"/static/registry-cards/x/icon.jpg\"') WHERE name = 'op-amsterdam'"))
        await s.commit()
    assert (await get("/api/v1/public/registry-cards/amsterdam/icon")).status_code == 200
    assert len(dials) == 2


async def test_a_peer_asking_for_this_registrys_icon_reads_the_durable_copy_normalised(world):
    get, _, maker = world
    r = await get("/api/v1/federation/registry-card/icon")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and Image.open(io.BytesIO(r.content)).size == (32, 32)
    async with maker() as s:
        await s.execute(text("DELETE FROM registry_card_assets"))
        await s.commit()
    r = await get("/api/v1/federation/registry-card/icon")
    assert r.status_code == 404 and "no icon uploaded" in r.json()["detail"]
