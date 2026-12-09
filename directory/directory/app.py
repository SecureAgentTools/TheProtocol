"""The Directory (trial): FastAPI + GraphQL (queries only) + the pull-verify-index loop."""
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager

import time

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from strawberry.fastapi import GraphQLRouter

from . import ingest, ping
from .ingest import run_forever, reread_forever, ANCHORS, SYNC_SECONDS
from .reader_gate import ReaderGate, announce
from .schema import schema
from .store import Store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
announce()  # §SOVKIT T4: say at boot, loudly, when the reader gate cannot open for anyone
STORE = Store(os.environ.get("DIRECTORY_DB", "/data/directory.db"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(run_forever(STORE))
    rereads = asyncio.create_task(reread_forever(STORE))      # V0674 74-X4: the pinged re-reads
    try:
        yield
    finally:
        task.cancel()
        rereads.cancel()


app = FastAPI(title="TheProtocol Directory (trial)", lifespan=lifespan)
app.include_router(GraphQLRouter(schema, context_getter=lambda: {"store": STORE}, graphql_ide="graphiql"), prefix="/graphql")
# §SOVKIT T4 (2026-09-14): default-deny reads, only /health open (`reader_gate.py`). Middleware, not a route dependency,
# so the GraphQL WEBSOCKET strawberry serves at /graphql is gated as well as the HTTP routes.
app.add_middleware(ReaderGate)


@app.get("/health")
async def health():
    return {"status": "ok", "anchors": ANCHORS, "sync_seconds": SYNC_SECONDS, **STORE.counts()}


# V0674 74-X4: a key set read for a ping is kept for a minute, so a stream of forged pings costs the registry's origin one read a minute
_JWKS_CACHE: dict = {}


async def _ping_jwks(url: str):
    hit = _JWKS_CACHE.get(url)
    if hit and hit[0] > time.time():
        return hit[1]
    _cert, bundle = ingest._client_identity()
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=False, verify=ingest._verify_for(url, bundle),
                                 headers={"User-Agent": "theprotocol-directory/trial"}) as client:
        data, _err = await ingest.fetch_json(client, url)
    jwks = data if isinstance(data, dict) else None
    _JWKS_CACHE[url] = (time.time() + 60, jwks)
    return jwks


@app.post("/ping")
async def card_ping(request: Request):
    """V0674 74-X4: a registry's signed "my card changed": checked, then only a re-read is scheduled (directory/ping.py)."""
    try:
        body = await request.json()
    except ValueError:
        body = None
    status, out = await ping.handle(STORE, body, fetch_jwks=_ping_jwks, schedule=ingest.schedule_reread)
    return JSONResponse(out, status_code=status)


@app.get("/status")
async def status():
    return {"last_cycle": STORE.get_meta("last_cycle"), "registries": STORE.list_registries(), **STORE.counts()}
