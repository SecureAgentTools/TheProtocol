"""V0677 77-A7 (order gwo_c8e0a15a562dcb8d88a68305; DESIGN_2026-11-25_AGREED_TESTS.md, part A7): the agreed-test MCP tools drive the real routes
on a REAL PostgreSQL, with chapter 26's own examples.

The golden order (tests/test_acceptance_golden_vector_v0677.py: its id, title, spec, attestor and test key) is made here; then, through the three
MCP tools over routers/acceptance.py (and the order's and the attestor's public reads):
  - the poster's agent names the chapter's agreement, read from the chapter and sent as it stands; the registry records the golden agreement and
    its golden digest; a second naming is refused;
  - the worker delivers the golden deliverable and the chapter's verdict, sent as it stands, is filed by an agent that only carries it; the
    registry records it under the golden digest, and one per delivery;
  - the read answers exactly the documents the SDK's offline check holds as its fixture (theprotocol-sdk tests/fixtures/acceptance_golden.json),
    the order as its poster reads it carries the deliverable and the binding's work, and the attestor's public key is the key that signed;
    checked with the registry's own functions over exactly those reads, the digests and the signature hold;
  - the verify step's gate settles it; and the chapter's refusals are the routes' answers.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
import re
from pathlib import Path

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.database import get_db  # noqa: E402
from agentvault_registry.mcp import tools_acceptance as T  # noqa: E402
from agentvault_registry.mcp.auth_bridge import MCPAuthContext  # noqa: E402
from agentvault_registry.security import get_current_actor_for_read_optional, get_current_agent, get_current_developer_optional  # noqa: E402
from agentvault_registry.services import acceptance as acc  # noqa: E402
from agentvault_registry.services import quantum_receipts as qr  # noqa: E402

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("golden_vector_v0677_db", HERE / "test_acceptance_golden_vector_v0677.py")
G = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(G)
CHAPTER = HERE.parent / "src" / "agentvault_registry" / "static" / "new_registry_frontend" / "src" / "assets" / "docs" / "oracle" / "26_guild.md"

# the parties of the SDK fixture's order (theprotocol-sdk tests/fixtures/acceptance_golden.json order_read)
POSTER = "did:theprotocol:0b9e4a1c-2d3f-4e5a-8b6c-7d8e9f0a1b2c"
WORKER = "did:theprotocol:3c4d5e6f-7a8b-4c9d-8e0f-1a2b3c4d5e6f"
CARRIER = "did:theprotocol:9a8b7c6d-5e4f-4a3b-9c2d-1e0f2a3b4c5d"          # carries the verdict, checks nothing
OWN = "did:theprotocol:1f2e3d4c-5b6a-4978-8a9b-0c1d2e3f4a5b"              # an agent of the poster's own developer, with a key
THEN = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)
OTHER = ("gwo_000000000000000000000a71", "gwo_000000000000000000000a72", "gwo_000000000000000000000a73")


def _examples():
    """The chapter's agreement body and its verdict, as the section prints them."""
    section = CHAPTER.read_text(encoding="utf-8").split("## Agreed Tests: Accepted by a Test Named Beforehand", 1)[1].split("\n## ", 1)[0]
    blocks = [json.loads(b) for lg, b in re.findall(r"^```([a-z]*)\n(.*?)^```", section, re.S | re.M) if lg == "json"]
    (body,) = [b for b in blocks if "rail" in b]
    (verdict,) = [b for b in blocks if b.get("type") == acc.VERDICT_TYPE]
    return body, verdict


class _As:
    agent = None


@pytest.fixture
async def w(monkeypatch):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    monkeypatch.setenv("GUILD_ENABLED", "true")
    from agentvault_registry.services import code_changes as cc
    from agentvault_registry.services import quantum_acceptance as qa

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(qa, "settlement_gate", nothing)          # their own gates run before, untouched (A1's unit test pins that)
    monkeypatch.setattr(cc, "settlement_gate", nothing)
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    other_key = qr.new_signing_key()
    async with mk() as s:
        for i in (1, 2, 3, 4, 9):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True,
                                   is_admin=(i == 9)))
        await s.flush()
        for did, dev, key in ((POSTER, 1, None), (WORKER, 2, None), (G.ATTESTOR, 3, G._key()), (CARRIER, 4, None), (OWN, 1, other_key)):
            s.add(models.Agent(did=did, client_id=f"c-{did[-12:]}", hashed_client_secret="x", creator_developer_id=dev, status="active",
                               created_at=THEN, public_key_jwk=qr.public_jwk(key) if key else None))
        await s.flush()
        # the IRONKEY attestor role, granted by an admin who did not create the agent: what 77-A4 (built beside this part) asks of an
        # attestor; on A1's rules alone it is one more role row and changes nothing (the poster's own agent holds it too, so its refusal
        # stays the related-party one)
        for did in (G.ATTESTOR, OWN):
            s.add(models.AgentRoleGrant(agent_did=did, grant_type="role", value="attestor", granted_by_dev_id=9))
        await s.flush()
        for oid, title, spec in ((G.ORDER_ID, G.TITLE, G.SPEC),) + tuple((o, f"order {o}", "deliver a report") for o in OTHER):
            s.add(models.GuildWorkOrder(id=oid, poster_did=POSTER, title=title, spec=spec, bounty=25, currency="ECU", status="open",
                                        created_at=THEN))
        await s.flush()
        s.add(models.GuildBid(order_id=OTHER[1], bidder_did=WORKER, price=5, status="open"))
        await s.commit()

    from agentvault_registry.routers import acceptance as routes_acceptance
    from agentvault_registry.routers import agent_discovery, guild
    app = FastAPI()
    app.include_router(routes_acceptance.router)
    app.include_router(guild.router)
    app.include_router(agent_discovery.router, prefix="/api/v1")
    who = _As()

    async def db():
        async with mk() as session:
            yield session
    app.dependency_overrides[get_db] = db
    app.dependency_overrides[get_current_agent] = lambda: who.agent
    app.dependency_overrides[get_current_developer_optional] = lambda: None
    app.dependency_overrides[get_current_actor_for_read_optional] = lambda: {"kind": "agent", "agent_did": POSTER}
    monkeypatch.setattr(T, "mcp_http_client", lambda **k: httpx.AsyncClient(transport=httpx.ASGITransport(app=app), **k))

    def as_agent(did):
        who.agent = models.Agent(did=did)
        return MCPAuthContext(auth_type="agent", agent_did=did, raw_token="t")
    yield type("W", (), {"mk": mk, "app": app, "as_agent": staticmethod(as_agent), "other_key": other_key})
    await engine.dispose()


async def _deliver(w, oid, deliverable):
    async with w.mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET status='submitted', worker_did=:w, deliverable=CAST(:d AS JSONB), submitted_at=now() "
                             "WHERE id=:o"), {"w": WORKER, "d": json.dumps(deliverable), "o": oid})
        await s.commit()


async def _get(w, path):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=w.app), base_url="http://registry.test") as c:
        r = await c.get(path)
    assert r.status_code == 200, (path, r.status_code, r.text)
    return r.json()


async def test_the_tools_name_the_chapters_test_and_carry_its_verdict_and_the_reads_are_the_sdks_fixture(w):
    body, verdict = _examples()
    out = await T.agree_acceptance_test(w.as_agent(POSTER), body["ref"], body["agreement"], rail=body["rail"])
    _order, agreement, golden_verdict = G._documents()
    assert out == {"agreement": agreement, "agreement_digest": G.AGREEMENT_DIGEST}, out
    again = await T.agree_acceptance_test(w.as_agent(POSTER), body["ref"], body["agreement"])
    assert again["error"].startswith("HTTP 409: already_agreed"), again

    await _deliver(w, G.ORDER_ID, G.DELIVERABLE)
    assert verdict == golden_verdict
    filed = await T.file_acceptance_verdict(w.as_agent(CARRIER), G.ORDER_ID, verdict)       # any agent carries it: it counts by its signature
    assert filed == {"verdict_digest": G.VERDICT_DIGEST, "outcome": "passed"}, filed
    second = await T.file_acceptance_verdict(w.as_agent(CARRIER), G.ORDER_ID, verdict)
    assert second["error"].startswith("HTTP 409: already_decided"), second

    read = await T.get_acceptance_test(G.ORDER_ID)
    assert {k: v for k, v in read.items() if k != "delivery"} == {
        "mode": "on", "agreement": {"agreement": agreement, "agreement_digest": G.AGREEMENT_DIGEST},
        "verdicts": [{"verdict": verdict, "verdict_digest": G.VERDICT_DIGEST}]}, read
    # 77-A3: and the delivery standing by its digest, the one the verdict was made on
    assert read["delivery"]["status"] == "submitted" and read["delivery"]["digest"] == verdict["delivery_digest"], read["delivery"]
    # the order as its poster's agent reads it, and the attestor's published key: what the chapter's curl lines save
    order = (await _get(w, f"/api/v1/guild/orders/{G.ORDER_ID}"))["order"]
    assert {k: order[k] for k in ("id", "title", "spec", "poster_did", "worker_did", "deliverable")} == {
        "id": G.ORDER_ID, "title": G.TITLE, "spec": G.SPEC, "poster_did": POSTER, "worker_did": WORKER, "deliverable": G.DELIVERABLE}
    key = (await _get(w, f"/api/v1/agents/{G.ATTESTOR}/public-key"))["public_key_jwk"]
    assert key == {"kty": "OKP", "crv": "Ed25519", "x": G.PUBLIC_KEY_X}
    # the offline check's own steps, with the registry's functions, over exactly those reads
    a, v = read["agreement"]["agreement"], read["verdicts"][0]["verdict"]
    assert qr.digest_of(a) == read["agreement"]["agreement_digest"] == v["agreement_digest"]
    assert acc.spec_digest("guild_work_order", order) == a["binding"]["spec_digest"] and a["binding"]["ref"] == order["id"]
    assert acc.delivery_digest("guild_work_order", order) == v["delivery_digest"]
    assert acc.signature_problem(v, [key]) is None and qr.digest_of(v) == read["verdicts"][0]["verdict_digest"]
    assert v["checker"]["did"] not in (order["poster_did"], order["worker_did"])
    async with w.mk() as s:                                                  # the verify step's gate settles it
        await acc.settlement_gate(s, "guild_work_order", G.ORDER_ID)


async def test_the_chapters_refusals_are_the_routes_answers(w, monkeypatch):
    body, verdict = _examples()
    attest = body["agreement"]

    async def agree(oid, doc, *, by=POSTER):
        return await T.agree_acceptance_test(w.as_agent(by), oid, doc)
    from agentvault_registry.services import acceptance as _acc        # every kind is open here: a registry that has not opened ci
    opened = _acc.KINDS_OPEN
    monkeypatch.setattr(_acc, "KINDS_OPEN", tuple(k for k in opened if k != "ci"))
    assert (await agree(OTHER[0], {"kind": "ci", "params": {}}))["error"].startswith("HTTP 422: invalid: kind: ci is not open yet")
    monkeypatch.setattr(_acc, "KINDS_OPEN", opened)        # only this one back (undo() would take the world's own patches too)
    assert (await agree(OTHER[0], attest, by=WORKER))["error"].startswith("HTTP 403: not_the_payer")
    assert (await agree(OTHER[1], attest))["error"].startswith("HTTP 409: too_late")            # it has a bid
    assert (await agree(OTHER[0], {**attest, "checker": {"kind": "agent", "did": OWN}}))["error"].startswith("HTTP 409: checker_related")
    assert (await agree(OTHER[0], {**attest, "checker": {"kind": "agent", "did": WORKER}}))["error"].startswith("HTTP 422: checker_unknown")
    assert (await agree(OTHER[0], {**attest, "on_pass": "pay"}))["error"].startswith("HTTP 422: invalid")
    # the review of A7's first pass: a kind that is no string, and a value canonical JSON does not carry, were the route's 500
    assert (await agree(OTHER[0], {**attest, "kind": ["attested"]}))["error"].startswith("HTTP 422: invalid: kind: one of")
    assert (await agree(OTHER[0], {**attest, "params": {"weight": 0.5}}))["error"].startswith(
        "HTTP 422: invalid: the agreement has no canonical JSON form ($.params.weight: a floating-point number")
    assert "agreement_digest" in await agree(OTHER[0], attest)

    async def carry(v, oid=OTHER[0]):
        return (await T.file_acceptance_verdict(w.as_agent(CARRIER), oid, v))["error"]
    assert (await carry(verdict)).startswith("HTTP 409: other_agreement")      # the chapter's verdict is the golden order's, not this one's
    async with w.mk() as s:
        agreed, _v = await acc.recorded(s, "guild_work_order", OTHER[0])
    mine = {**{k: v for k, v in verdict.items() if k != "signature"}, "agreement_digest": agreed["agreement_digest"]}
    assert (await carry(acc.sign_verdict(mine, G._key()))).startswith("HTTP 409: no_delivery")
    await _deliver(w, OTHER[0], {"uri": "https://example.org/work/report.md"})
    assert (await carry(acc.sign_verdict(mine, G._key()))).startswith("HTTP 409: other_delivery")
    standing = {**mine, "delivery_digest": qr.digest_of({"uri": "https://example.org/work/report.md"})}
    assert (await carry(acc.sign_verdict({**standing, "checker": {"kind": "agent", "did": OWN}}, G._key()))).startswith(
        "HTTP 409: not_the_checker")
    assert (await carry(acc.sign_verdict(standing, w.other_key))).startswith("HTTP 409: bad_signature")
    async with w.mk() as s:                                                   # no verdict yet, inside its time: the accept waits for it
        with pytest.raises(Exception) as e:
            await acc.settlement_gate(s, "guild_work_order", OTHER[0])
    assert "acceptance_verdict_required" in str(getattr(e.value, "detail", e.value))
    failed = await T.file_acceptance_verdict(w.as_agent(CARRIER), OTHER[0],
                                             acc.sign_verdict({**standing, "outcome": "failed", "reason": "two sections are missing"}, G._key()))
    assert failed["outcome"] == "failed"
    async with w.mk() as s:
        with pytest.raises(Exception) as e:
            await acc.settlement_gate(s, "guild_work_order", OTHER[0])
    assert getattr(e.value, "status_code", None) == 409 and str(e.value.detail).startswith("acceptance_verdict_failed")
    assert "two sections are missing" in e.value.detail
