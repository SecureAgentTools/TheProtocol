"""V0691 91-CH: who reads a contract's agreed test, on a REAL PostgreSQL through the product's own routes, with the provider on the partner's
network (WORKER) and the client here (POSTER).

The test goes with the contract's copy to the provider's registry, so an offer with one is sent only to a registry that says it reads it; and
the read that was public for a contract now answers its two sides and the checker named.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import base64
import copy
import datetime as dt
import json
import os

import pytest

URL = os.getenv("ORGS_TEST_DB", "")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import Request  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import acceptance, contract_federation, quantum_acceptance  # noqa: E402
from agentvault_registry.services import contract_views, contract_settlement as cs  # noqa: E402
from agentvault_registry.services import contract_test_read as tests_read  # noqa: E402
from agentvault_registry.services import contract_xframe as xf  # noqa: E402
from agentvault_registry.services import exchange_passport  # noqa: E402
from tests import _treaty_guild as g  # noqa: E402
from tests._treaty_contracts import COURIER, contract_world, create  # noqa: E402,F401  (fixture)
from tests._treaty_guild import POSTER, WORKER, guild_world  # noqa: E402,F401  (fixtures and names)
from tests.test_a2a_cross_root_v0686_db import frame, mk, world  # noqa: E402,F401  (fixtures)

STRANGER = "did:theprotocol:here:stranger"
SCHEMA_TEST = {"kind": "schema", "params": {"schema": {"type": "object"}}, "checker": {"kind": "registry"}}
ACCEPTANCE = "/api/v1/acceptance/contract_milestone"
QUANTUM = "/api/v1/quantum/acceptance/contract_milestone"


@pytest.fixture
async def w(contract_world, monkeypatch):
    world = contract_world
    for name, value in {"GUILD_ACCEPTANCE_MODE": "on", "QUANTUM_WORKLOADS_MODE": "on"}.items():
        monkeypatch.setenv(name, value)
    world.app.include_router(acceptance.router)
    world.app.include_router(quantum_acceptance.router)

    async def _reader(request: Request):
        did = request.headers.get("Authorization", "").partition("agent ")[2].strip()
        if not did:
            return None
        async with world.mk() as db:
            agent = (await db.execute(select(models.Agent).where(models.Agent.did == did))).scalar_one_or_none()
        return {"kind": "agent", "agent_did": did, "agent": agent}
    world.app.dependency_overrides[acceptance.contract_test_reader] = _reader

    async def _keys(db, home, *, force=False):      # the home's public keys, as its registry publishes them: here this registry is the home
        return [dict(r.public_jwk) for r in (await db.execute(select(models.RegistrySigningKey))).scalars().all()]
    monkeypatch.setattr(exchange_passport, "fetch_home_jwks", _keys)
    monkeypatch.setattr(exchange_passport, "_invalidate_home_jwks", lambda home: None)
    async with world.mk() as db:
        db.add(models.Agent(did=STRANGER, client_id="c-stranger", hashed_client_secret="x", creator_developer_id=2, status="active",
                            liquid_balance=0))
        await db.commit()
    _reads_tests(world, True)
    return world


def _reads_tests(w, yes: bool) -> None:
    """Whether the partner's registry says its copy of a contract carries a test (the courier's `steps`)."""
    said = {"relay": True, "mode": "enforce", "actions": sorted(contract_federation.RELAYABLE)}
    w.there.says[COURIER] = {**said, **({"steps": ["test"]} if yes else {})}


async def _sql(w, statement, **values):
    async with w.mk() as db:
        got = await db.execute(text(statement), values)
        rows = got.all() if got.returns_rows else []
        await db.commit()
    return rows


async def _status(w, cid):
    return (await _sql(w, "SELECT status FROM contracts WHERE id = :c", c=cid))[0][0]


async def _name(w, cid, *, seq=1, status=200):
    return await g.here(w, "POST", "/api/v1/acceptance", {"rail": "contract_milestone", "ref": cid, "seq": seq, "agreement": SCHEMA_TEST},
                        status=status)


async def _record(w, cid, seq, etype, payload):
    """An agreement written as the route writes it, for a checker the test's world does not have (an attestor, a witness)."""
    async with w.mk() as db:
        await cs.audit(db, cid, await cs.next_seq(db, cid), etype, POSTER, {**payload, "milestone": seq})
        await db.commit()


def _agreement(kind="attested", checker=None, **params):
    return {"agreement": {"type": "theprotocol.acceptance/1", "kind": kind, "params": params, "checker": checker, "on_pass": "gate",
                          "verdict_within_hours": 72}, "agreement_digest": "sha256:" + "a" * 64}


async def _read(w, path, cid, *, seq=1, who=None, headers=None):
    sent = dict(headers or {})
    if who is not None:
        sent["Authorization"] = f"Bearer agent {who}"
    return await w.client.get(f"{path}/{cid}", params={"seq": seq} if seq is not None else {}, headers=sent)


async def test_an_offer_with_a_test_waits_for_a_registry_that_reads_it(w):
    cid = await create(w)
    _reads_tests(w, False)
    out = await _name(w, cid, status=409)
    assert "Nothing was sent" in out["detail"], out
    assert await _sql(w, "SELECT 1 FROM contract_events WHERE contract_id = :c AND event_type = 'test_agreed'", c=cid) == []
    _reads_tests(w, True)
    await _name(w, cid)
    env = (await g.there(w, "GET", f"/api/v1/federation/contract-digest?cid={cid}"))["envelope"]
    said = env["payload"]["agreed"]
    assert said["carries_tests"] is True
    assert said["parts"][0]["test"]["agreement"]["agreement"]["kind"] == "schema" and said["parts"][0]["test"]["mode"] == "on"
    assert "test" not in said["parts"][1]
    async with w.mk() as db:
        mirrored = await xf.emit_mirror(db, cid)
    assert mirrored is not None and "agreed" not in mirrored["payload"], "no event carries a test: whoever asks the registry may read one"


async def test_a_draft_names_a_test_freely_and_is_asked_when_it_is_offered(w):
    cid = await create(w, draft=True)
    _reads_tests(w, False)
    await _name(w, cid)
    out = await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/offer", status=409)
    assert "Nothing was sent" in out["detail"], out
    assert await _status(w, cid) == "draft"
    _reads_tests(w, True)
    await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/offer")
    assert await _status(w, cid) == "offered"


async def test_an_offer_without_a_test_goes_to_any_registry(w):
    _reads_tests(w, False)
    cid = await create(w, draft=True)
    await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/offer")
    assert await _status(w, cid) == "offered"


async def test_a_contracts_test_is_read_by_its_two_sides_only(w):
    cid = await create(w)
    await _name(w, cid)
    for who, want in ((None, 404), (STRANGER, 404), (POSTER, 200), (WORKER, 200)):
        for path in (ACCEPTANCE,):
            out = await _read(w, path, cid, who=who)
            assert out.status_code == want, (who, out.text)
    assert (await _read(w, ACCEPTANCE, cid, who=POSTER)).json()["agreement"]["agreement"]["kind"] == "schema"
    assert (await _read(w, ACCEPTANCE, cid, who=POSTER, seq=2)).json()["agreement"] is None, "a part without a test says so to a side"
    assert (await _read(w, ACCEPTANCE, "ctr_" + "0" * 24, who=POSTER)).status_code == 404
    assert (await _read(w, ACCEPTANCE, cid, who=POSTER, seq=None)).status_code == 422
    order = await w.client.get("/api/v1/acceptance/guild_work_order/gwo_none")
    assert order.status_code == 200 and order.json()["agreement"] is None, "an order's test stays public"


async def test_the_named_checker_and_the_host_checkers_request_read_it_but_not_a_draft(w, monkeypatch):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key = Ed25519PrivateKey.generate()
    monkeypatch.setenv("CODE_CHANGES_CHECKER_PUBLIC_KEY", base64.b64encode(key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode())

    def proof(cid, seq, **over):
        return {tests_read.CHECKER_HEADER: tests_read.checker_proof(key, rail="contract_milestone", ref=cid, seq=seq,
                                                                    registry=xf.self_federation_name(), **over)}
    cid = await create(w, draft=True)
    attested = _agreement(checker={"kind": "agent", "did": STRANGER})
    ci = _agreement("ci", {"kind": "host_checker"}, repository="o/r", base="a" * 40, checks=["x"], paths=["src"])
    await _record(w, cid, 1, "test_agreed", attested)
    await _record(w, cid, 2, "test_agreed", ci)
    assert (await _read(w, ACCEPTANCE, cid, who=STRANGER)).status_code == 404, "a draft has only the client's side"
    assert (await _read(w, ACCEPTANCE, cid, seq=2, headers=proof(cid, 2))).status_code == 404, "a draft has only the client's side"
    assert (await _read(w, ACCEPTANCE, cid, who=POSTER)).status_code == 200
    await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/offer")
    assert (await _read(w, ACCEPTANCE, cid, who=STRANGER)).status_code == 200
    assert (await _read(w, ACCEPTANCE, cid, who=STRANGER, seq=2)).status_code == 404, "named for part 1 only"
    assert (await _read(w, ACCEPTANCE, cid, seq=2, headers=proof(cid, 2))).status_code == 200
    assert (await _read(w, ACCEPTANCE, cid, seq=2)).status_code == 404
    assert (await _read(w, ACCEPTANCE, cid, seq=1, headers=proof(cid, 1))).status_code == 404, "the host checker is not named there"
    assert (await _read(w, ACCEPTANCE, cid, seq=2, headers=proof(cid, 1))).status_code == 404, "signed for another part"
    old = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=10)
    assert (await _read(w, ACCEPTANCE, cid, seq=2, headers=proof(cid, 2, at=old))).status_code == 404


async def _move_away(w, cid):
    """This registry becomes the other side's: the contract's own rows go, and the provider is an agent here."""
    for table, column in (("contract_events", "contract_id"), ("contract_milestones", "contract_id"), ("contracts", "id")):
        await _sql(w, f"DELETE FROM {table} WHERE {column} = :c", c=cid)
    async with w.mk() as db:
        if (await db.execute(select(models.Agent).where(models.Agent.did == WORKER))).scalar_one_or_none() is None:
            db.add(models.Agent(did=WORKER, client_id="c-worker", hashed_client_secret="x", creator_developer_id=2, status="active",
                                liquid_balance=0))
            await db.commit()


async def _store(w, env):
    env = copy.deepcopy(env)
    async with w.mk() as db:
        assert await xf.verify_envelope(db, env), "the envelope did not verify"
        await xf.upsert_replica(db, env, verified=True)
        await db.commit()


async def test_the_providers_registry_reads_it_from_the_copy(w):
    cid = await create(w)
    await _name(w, cid)
    await _record(w, cid, 2, "quantum_test_agreed", {"acceptance_digest": "sha256:" + "b" * 64, "template": "answer-check/v1.0", "rung": 1,
                                                     "agreement": {"template": "answer-check/v1.0"}})
    env = (await g.there(w, "GET", f"/api/v1/federation/contract-digest?cid={cid}"))["envelope"]
    await _move_away(w, cid)
    await _store(w, env)
    out = await _read(w, ACCEPTANCE, cid, who=WORKER)
    assert out.status_code == 200, out.text
    got = out.json()
    assert got["agreement"]["agreement"]["kind"] == "schema" and got["mode"] == "on" and got["verdicts"] == [] and got["home_registry"]
    assert (await _read(w, ACCEPTANCE, cid, who=WORKER, seq=2)).json()["agreement"] is None
    q = await _read(w, QUANTUM, cid, who=WORKER, seq=2)
    assert q.status_code == 200 and q.json()["agreement"] == {"template": "answer-check/v1.0"}, q.text
    for who in (None, STRANGER):
        assert (await _read(w, ACCEPTANCE, cid, who=who)).status_code == 404, who
        assert (await _read(w, QUANTUM, cid, who=who, seq=2)).status_code == 404, who
    assert (await _read(w, ACCEPTANCE, cid, who=WORKER, seq=9)).status_code == 404
    # the copy an earlier release's home sends carries no test: that there is none is not known here
    old = copy.deepcopy(env["payload"])
    old["agreed"].pop("carries_tests")
    for part in old["agreed"]["parts"]:
        part.pop("test", None)
    async with w.mk() as db:
        await db.execute(text("UPDATE contract_replicas SET payload = jsonb_set(payload, '{agreed}', CAST(:a AS JSONB)) WHERE cid = :c"),
                         {"a": json.dumps(old["agreed"]), "c": cid})
        await db.commit()
    assert (await _read(w, ACCEPTANCE, cid, who=WORKER)).status_code == 404


async def test_a_copy_too_large_says_at_the_read_that_the_verdicts_are_at_home(w):
    cid = await create(w)
    await _name(w, cid)
    env = (await g.there(w, "GET", f"/api/v1/federation/contract-digest?cid={cid}"))["envelope"]
    await _move_away(w, cid)
    await _store(w, env)
    assert "verdicts_at_home" not in (await _read(w, ACCEPTANCE, cid, who=WORKER)).json()
    view = copy.deepcopy(env["payload"]["agreed"])
    view["parts"][0]["test"]["verdicts"] = [{"verdict": {"outcome": "passed"}}]
    tests_read.without_verdicts(view["parts"])
    async with w.mk() as db:
        await db.execute(text("UPDATE contract_replicas SET payload = jsonb_set(payload, '{agreed}', CAST(:a AS JSONB)) WHERE cid = :c"),
                         {"a": json.dumps(view), "c": cid})
        await db.commit()
    got = (await _read(w, ACCEPTANCE, cid, who=WORKER)).json()
    assert got["agreement"]["agreement"]["kind"] == "schema" and got["verdicts"] == [] and got["verdicts_at_home"] is True


async def test_a_quantum_test_of_a_contract_is_read_by_its_sides_and_its_verifier(w):
    cid = await create(w)
    await _record(w, cid, 1, "quantum_test_agreed", {"acceptance_digest": "sha256:" + "c" * 64, "template": "answer-check/v1.0", "rung": 1,
                                                     "agreement": {"template": "answer-check/v1.0", "verifier": STRANGER}})
    for who, want in ((None, 404), (STRANGER, 200), (POSTER, 200), (WORKER, 200)):
        out = await _read(w, QUANTUM, cid, who=who)
        assert out.status_code == want, (who, out.text)
    assert (await _read(w, QUANTUM, cid, who=POSTER, seq=2)).status_code == 404
    assert (await _read(w, QUANTUM, "ctr_" + "0" * 24, who=POSTER)).status_code == 404


async def test_the_courier_says_that_the_copy_carries_a_test(w):
    out = await g.there(w, "GET", COURIER)
    assert tests_read.COURIER_STEP in out["steps"]
