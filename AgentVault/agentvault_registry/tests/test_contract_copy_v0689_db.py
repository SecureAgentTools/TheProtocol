"""V0689 89-CX: the copy of a contract on the registry of its other side says what was agreed: terms, parts, sums, record.

The home sends them as a block of its own with its own signature, only over the two signed-in pull routes; no event carries them. On a REAL
PostgreSQL: the partner's registry asks through the federation door, and what it got is then stored and read as that registry would.
"""
from __future__ import annotations

import asyncio
import copy
import json
import os
from decimal import Decimal

import pytest

URL = os.getenv("ORGS_TEST_DB", "")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402

from agentvault_registry import database, models  # noqa: E402
from agentvault_registry.config import settings  # noqa: E402
from agentvault_registry.core import peer_reader  # noqa: E402
from agentvault_registry.background_tasks import contract_xframe_worker as worker  # noqa: E402
from agentvault_registry.background_tasks.reactor_contract_mirrored import ContractMirroredReactor  # noqa: E402
from agentvault_registry.event_emitter import EventEmitter  # noqa: E402
from agentvault_registry.routers import contract_federation  # noqa: E402
from agentvault_registry.routers import disputes as disputes_router  # noqa: E402
from agentvault_registry.services import contract_views  # noqa: E402
from agentvault_registry.services import contract_xframe as xf  # noqa: E402
from agentvault_registry.services import operator_rename_apply  # noqa: E402
from agentvault_registry.services import exchange_passport  # noqa: E402
from agentvault_registry.services import work_items as wi  # noqa: E402
from tests import _treaty_guild as g  # noqa: E402
from tests._treaty_contracts import contract_world, create, accept, relay  # noqa: E402,F401  (fixture)
from tests._treaty_guild import NEIGHBOUR, POSTER, WORKER, guild_world  # noqa: E402,F401  (fixtures and names)
from tests.test_a2a_cross_root_v0686_db import frame, mk, world  # noqa: E402,F401  (fixtures)

MARKS = ("TERMS-ONLY-TWO", "PART-ONLY-TWO", "DELIVERY-ONLY-TWO", "REASON-ONLY-TWO", "EVIDENCE-ONLY-TWO")
PARTS = [{"title": "Survey", "amount": 10, "terms": {"note": MARKS[1]}, "due_seconds": 3600}, {"title": "Draft", "amount": 20}]
D = Decimal
_REACTORS: list = []


def _reactor() -> ContractMirroredReactor:
    """One per process: a second one under the same leader key is refused by the base class."""
    if not _REACTORS:
        _REACTORS.append(ContractMirroredReactor())
    return _REACTORS[0]


@pytest.fixture
async def w(contract_world, monkeypatch):
    contract_world.app.include_router(disputes_router.router)

    async def _keys(db, home, *, force=False):      # the home's public keys, as its registry publishes them: here this registry is the home
        return [dict(r.public_jwk) for r in (await db.execute(select(models.RegistrySigningKey))).scalars().all()]
    monkeypatch.setattr(exchange_passport, "fetch_home_jwks", _keys)
    monkeypatch.setattr(exchange_passport, "_invalidate_home_jwks", lambda home: None)
    # the contract events are sent in the background: the world's recorder keeps those too
    monkeypatch.setattr(contract_world.emitter, "emit_background", lambda *a, **k: contract_world.emitter.received.append(dict(k, args=a)),
                        raising=False)
    return contract_world


@pytest.fixture
def emitted(monkeypatch):
    """Every event the registry hands to the event store, whoever sends it."""
    heard = []

    async def emit(self, *args, **kwargs):
        heard.append((args, kwargs))

    def emit_background(self, *args, **kwargs):
        heard.append((args, kwargs))
    monkeypatch.setattr(EventEmitter, "emit", emit)
    monkeypatch.setattr(EventEmitter, "emit_background", emit_background)
    return heard


async def _sql(w, statement, **values):
    async with w.mk() as db:
        result = await db.execute(text(statement), values)
        rows = result.all() if result.returns_rows else None
        await db.commit()
    return rows


async def _running(w, **body) -> str:
    cid = await create(w, milestones=PARTS, terms={"scope_description": MARKS[0]}, **body)
    await accept(w, cid)
    return cid


async def _pull(w, cid):
    return (await g.there(w, "GET", f"/api/v1/federation/contract-digest?cid={cid}"))["envelope"]


async def _mirror(w, cid):
    async with w.mk() as db:
        return await xf.emit_mirror(db, cid)


async def _move_away(w, cid):
    """This registry becomes the other side's: the contract's own rows go, and the provider is an agent here."""
    for table, column in (("contract_events", "contract_id"), ("contract_milestones", "contract_id"), ("contracts", "id")):
        await _sql(w, f"DELETE FROM {table} WHERE {column} = :c", c=cid)
    async with w.mk() as db:
        if (await db.execute(select(models.Agent).where(models.Agent.did == WORKER))).scalar_one_or_none() is None:
            db.add(models.Agent(did=WORKER, client_id="c-worker", hashed_client_secret="x", creator_developer_id=2, status="active", liquid_balance=D(0)))
            await db.commit()


async def _store(w, env) -> bool:
    env = copy.deepcopy(env)
    async with w.mk() as db:
        verified = await xf.verify_envelope(db, env)
        assert verified, "the envelope did not verify"
        wrote = await xf.upsert_replica(db, env, verified=True)
        await db.commit()
    return wrote


async def _held(w, cid):
    ((payload,),) = await _sql(w, "SELECT payload FROM contract_replicas WHERE cid = :c", c=cid)
    payload = json.loads(payload) if isinstance(payload, str) else payload
    return payload.get("agreed"), payload["seq"]


async def _as_worker(w, path, **params):
    out = await w.client.get(path, params=params, headers={"Authorization": f"Bearer agent {WORKER}"})
    assert out.status_code == 200, out.text
    return out.json()


async def test_the_signed_in_pulls_carry_what_was_agreed_and_no_event_does(w, emitted):
    cid = await _running(w)
    await relay(w, cid, "milestone.submit", payload={"seq": 1, "deliverable": {"text": MARKS[2], "pr_url": "https://example.org/pr/3"}})
    await g.here(w, "POST", f"/api/v1/contracts/v2/{cid}/milestones/1/reject", {"reason": MARKS[3]})
    ((number,),) = await _sql(w, "SELECT id FROM disputes WHERE contract_ref = :c", c=cid)
    await g.here(w, "POST", f"/api/v1/disputes/{number}/evidence", {"evidence_data": {"type": "statement", "content": MARKS[4]}}, status=201)

    one = await _pull(w, cid)
    listed = await g.there(w, "GET", "/api/v1/federation/contracts-for-peer")
    for env in (one, listed["contracts"][0]):
        said = env["payload"]["agreed"]
        assert env["signature_agreed"]["covers"] == "agreed"
        assert said["terms"]["scope_description"] == MARKS[0] and [p["terms"] and p["terms"].get("note") for p in said["parts"]] == [MARKS[1], None]
        assert said["parts"][0]["deliverable"]["text"] == MARKS[2] and said["parts"][0]["pr_url"] == "https://example.org/pr/3"
        assert (D(said["paid"]), D(said["held"]), said["turn"]) == (0, 30, "ruler")
        assert any((e["payload"] or {}).get("reason") == MARKS[3] for e in said["events"])

    mirrored = await _mirror(w, cid)
    assert mirrored is not None and "agreed" not in mirrored["payload"] and "signature_agreed" not in mirrored
    sent = json.dumps([emitted, w.emitter.received], default=str)
    for kind in ("ContractMirrored", "ContractDisputed", "EvidenceSubmitted"):
        assert kind in sent, f"the recorder heard no {kind}: it would not see a leak either"
    assert [m for m in MARKS if m in sent] == []


async def test_a_stored_copy_reads_like_the_contract_to_its_provider(w):
    cid = await _running(w)
    env = await _pull(w, cid)
    await _move_away(w, cid)
    assert await _store(w, env)

    mine = await _as_worker(w, "/api/v1/contracts/v2/mine")
    (row,) = mine["items"]
    assert row["replica"] is True and [(p["seq"], p["title"], D(p["amount"]), p["status"]) for p in row["parts"]] == \
        [(1, "Survey", 10, "pending"), (2, "Draft", 20, "pending")]
    assert (row["terms"]["scope_description"], D(row["paid"]), D(row["held"]), row["turn"], row["overdue"], row["wants"]) == \
        (MARKS[0], 0, 30, "provider", False, "hand_in")
    assert [(s["count"], D(s["held"])) for s in mine["figures"]["yours"]["sums"]] == [(1, 30)]
    assert [i["id"] for i in (await _as_worker(w, "/api/v1/contracts/v2/mine", q="only-two"))["items"]] == [cid]

    one = await _as_worker(w, f"/api/v1/contracts/v2/{cid}")
    assert one["milestones"][0]["terms"]["note"] == MARKS[1] and one["terms"]["scope_description"] == MARKS[0]
    assert [e["event_type"] for e in one["events"]][0] == "created" and D(one["held"]) == 30

    async with w.mk() as db:
        listed = await wi.read_page(db, applied={"scope": "mine"}, not_applied=[], cursor=None, limit=50, developer_id=2)
    (item,) = [i for i in listed["items"] if i["contract_id"] == cid]
    assert (D(item["paid"]), D(item["held"])) == (0, 30)


async def test_a_block_that_does_not_verify_or_cannot_be_read_is_dropped_and_the_copy_stands(w):
    cid = await _running(w)
    env = await _pull(w, cid)

    async def kept(candidate):
        async with w.mk() as db:
            assert await xf.verify_envelope(db, candidate), "the core signature stands"
        return "agreed" in candidate["payload"]

    assert await kept(copy.deepcopy(env))                       # the known positive: untouched, it is kept
    changed = copy.deepcopy(env)
    changed["payload"]["agreed"]["held"] = "999"
    assert not await kept(changed)
    unsigned = copy.deepcopy(env)
    del unsigned["signature_agreed"]
    assert not await kept(unsigned)
    for wrong in ({"paid": "much"}, {"held": "NaN"}, {"deadline": "soon"}, {"parts": "none"}, {"parts": [{"seq": 1, "status": "pending", "amount": "x"}]}):
        signed = copy.deepcopy(env)
        view = {**signed["payload"].pop("agreed"), **wrong}
        async with w.mk() as db:
            await xf._sign_agreed(db, signed, view)             # its home signed it, and it still cannot be read
        assert not await kept(signed), wrong


async def test_an_event_takes_nothing_away_and_a_copy_without_them_asks_again(w, monkeypatch):
    cid = await _running(w)
    event, full = await _mirror(w, cid), await _pull(w, cid)
    await _move_away(w, cid)
    assert await _store(w, event)
    assert (await _held(w, cid))[0] is None

    async def _asked(db, home, method, path, body=None, **kw):
        return 200, {"cid": cid, "digest": full["digest"], "seq": full["payload"]["seq"], "envelope": copy.deepcopy(full)}
    monkeypatch.setattr(exchange_passport, "peer_request", _asked)
    async with w.mk() as db:
        assert (await worker._reconcile_replicas(db))[0] == 1
    assert (await _held(w, cid))[0]["terms"]["scope_description"] == MARKS[0]

    await _store(w, event)                                       # the same step again, without them
    assert (await _held(w, cid))[0] is not None
    later = copy.deepcopy(event)
    later["payload"]["seq"] += 1
    async with w.mk() as db:      # a later step, as its home would sign it: the older terms are not carried over to it
        later = await xf.sign_snapshot(db, {k: v for k, v in later["payload"].items()})
    await _store(w, later)
    assert await _held(w, cid) == (None, event["payload"]["seq"] + 1)


async def test_the_reactor_stores_the_homes_copy_when_it_stands_at_the_events_step(w, monkeypatch):
    cid = await _running(w)
    event, full = await _mirror(w, cid), await _pull(w, cid)
    await _move_away(w, cid)
    monkeypatch.setattr(xf, "self_federation_name", lambda: "Receiver")
    monkeypatch.setattr(database, "AsyncSessionLocal", w.mk)

    answered = []

    async def _asked(db, home, method, path, body=None, **kw):
        answered.append(path)
        return 200, {"envelope": copy.deepcopy(full)}
    monkeypatch.setattr(exchange_passport, "peer_request", _asked)
    await _reactor().handle_event({**copy.deepcopy(event), "peer_registry": "Receiver"})
    assert answered == [f"/api/v1/federation/contract-digest?cid={cid}"]
    assert (await _held(w, cid))[0]["terms"]["scope_description"] == MARKS[0]


async def test_the_list_for_a_peer_stops_carrying_terms_at_its_bound(w, monkeypatch):
    first, second = await _running(w), await _running(w)

    async def listed():
        return (await g.there(w, "GET", "/api/v1/federation/contracts-for-peer"))["contracts"]
    one = len(json.dumps((await listed())[0]["payload"]["agreed"], default=str))
    monkeypatch.setattr(contract_federation, "LIST_AGREED_MAX_BYTES", one + 100)      # room for one block
    assert [(e["payload"]["cid"], "agreed" in e["payload"]) for e in await listed()] == [(second, True), (first, False)]
    monkeypatch.setattr(contract_federation, "LIST_AGREED_MAX_BYTES", 1)
    assert [e["payload"]["cid"] for e in await listed() if "agreed" in e["payload"]] == [], "no block over the bound, the newest one neither"


def test_a_block_over_its_bound_sheds_the_record_then_the_deliveries_then_the_terms():
    def view(terms, delivery):
        return {"terms": {"a": terms}, "events": [{"n": i} for i in range(30)],
                "parts": [{"seq": 1, "terms": {"a": "b"}, "deliverable": {"text": delivery}}]}
    small = contract_views._fitted(view("x", "y"))
    assert len(small["events"]) == 30 and small["parts"][0]["deliverable"]
    big = contract_views._fitted(view("x", "y" * 70000))
    assert len(big["events"]) == 5 and big["parts"][0]["deliverable"] is None and big["parts"][0]["deliverable_at_home"] and big["terms"]
    huge = contract_views._fitted(view("x" * 70000, "y" * 70000))
    assert huge["terms"] is None and huge["terms_at_home"] and huge["parts"][0]["terms"] is None


async def test_terms_a_copy_cannot_carry_are_not_sent_to_a_provider_on_another_registry(w):
    big = {"scope_description": "x" * 70000}
    refused = await create(w, terms=big, status=422)
    assert "too large" in refused["detail"] and "Nothing was sent." in refused["detail"]
    assert await _sql(w, "SELECT COUNT(*) FROM contracts") == [(0,)], "nothing was made"

    local = await create(w, terms=big, provider=NEIGHBOUR)      # a provider here reads the contract itself
    assert local
    draft = await create(w, terms=big, draft=True)
    out = await g.here(w, "POST", f"/api/v1/contracts/v2/{draft}/offer", status=422)
    assert "too large" in out["detail"]
    assert (await _sql(w, "SELECT status FROM contracts WHERE id = :c", c=draft)) == [("draft",)]

    fits = await create(w, terms={"scope_description": "y" * 50000})
    assert (await _pull(w, fits))["payload"]["agreed"]["terms"]["scope_description"] == "y" * 50000


async def test_the_list_for_a_peer_fits_what_the_reading_registry_takes(w):
    for _ in range(14):      # 700 KB of terms, more than the blocks of one answer may hold
        await create(w, terms={"scope_description": "z" * 50000})
    out = await g.there(w, "GET", "/api/v1/federation/contracts-for-peer")
    size = len(json.dumps(out, separators=(",", ":")).encode())
    assert out["count"] == 14 and size < peer_reader.CLASSES["D1"].max_bytes, size
    carried = [e for e in out["contracts"] if "agreed" in e["payload"]]
    assert 0 < len(carried) < 14
    assert sum(len(json.dumps(e["payload"]["agreed"])) for e in carried) <= contract_federation.LIST_AGREED_MAX_BYTES


async def test_a_block_without_this_registrys_mark_is_not_read(w):
    cid = await _running(w)
    env = await _pull(w, cid)
    await _move_away(w, cid)
    assert await _store(w, env)

    async def terms():
        return (await _as_worker(w, f"/api/v1/contracts/v2/{cid}"))["terms"]
    assert (await terms())["scope_description"] == MARKS[0]
    await _sql(w, "UPDATE contract_replicas SET payload = payload - 'agreed_checked' WHERE cid = :c", c=cid)
    assert await terms() is None
    await _sql(w, """UPDATE contract_replicas SET payload = jsonb_set(payload, '{agreed_checked}', '"forged"') WHERE cid = :c""", c=cid)
    assert await terms() is None


async def test_after_the_registrys_key_is_changed_the_stored_blocks_are_marked_again(w, monkeypatch):
    ended, broken = await _running(w), await _running(w)
    await relay(w, ended, "contract.cancel")
    envs = [await _pull(w, c) for c in (ended, broken)]
    for c in (ended, broken):
        await _move_away(w, c)
    for env in envs:
        assert await _store(w, env)
    monkeypatch.setattr(settings, "API_KEY_SECRET", "another-key-for-this-test", raising=False)
    assert (await _as_worker(w, f"/api/v1/contracts/v2/{ended}"))["terms"] is None
    await _sql(w, """UPDATE contract_replicas SET payload = jsonb_set(payload, '{agreed,paid}', '"much"') WHERE cid = :c""", c=broken)

    async def _nobody(*_a, **_k):
        raise RuntimeError("no registry answers")
    monkeypatch.setattr(exchange_passport, "peer_request", _nobody)
    async with w.mk() as db:
        assert await xf.remark_blocks(db, limit=1) == 1
        await db.commit()
    async with w.mk() as db:
        await worker._reconcile_replicas(db)
    assert (await _as_worker(w, f"/api/v1/contracts/v2/{ended}"))["terms"]["scope_description"] == MARKS[0]
    assert (await _held(w, broken))[0] is None, "a block that cannot be read is dropped"
    async with w.mk() as db:
        assert await xf.remark_blocks(db) == 0


async def test_one_envelope_the_table_refuses_does_not_end_the_pull(w, monkeypatch):
    cid = await _running(w)
    good = await _pull(w, cid)
    await _move_away(w, cid)
    async with w.mk() as db:      # the home signed it, and its title does not fit the column
        bad = await xf.sign_snapshot(db, {**{k: v for k, v in good["payload"].items() if k != "agreed"},
                                          "cid": "ctr_bad_one", "title": "t" * 300})

    async def _peers(db):
        return ["Receiver"]

    async def _asked(db, home, method, path, body=None, **kw):
        return 200, {"contracts": [copy.deepcopy(bad), copy.deepcopy(good)]}
    monkeypatch.setattr(xf, "active_peer_names", _peers)
    monkeypatch.setattr(exchange_passport, "peer_request", _asked)
    async with w.mk() as db:
        assert await worker._bootstrap_from_peers(db) == 1
    assert await _sql(w, "SELECT cid FROM contract_replicas") == [(cid,)]


def test_a_block_of_another_form_is_refused():
    good = {"terms": {}, "paid": "0", "held": "30", "parts": [{"seq": 1, "status": "pending", "amount": "10"}],
            "events": [{"seq": 1, "event_type": "created", "created_at": "2026-12-26T00:00:00+00:00"}]}
    assert contract_views.well_formed(good)
    for change in ({"deadline": "2026-12-26T00:00:00"}, {"terms": ["a"]}, {"terms": {"a": "b\x00"}}, {"paid": "1e999"},
                   {"parts": [{"seq": True, "status": "pending", "amount": "10"}]}, {"parts": [{"seq": 2 ** 31, "status": "pending", "amount": "10"}]},
                   {"events": [{"seq": "1", "event_type": "created"}]}, {"offer_expires_at": "2026-12-26T00:00:00"}, {"ended_at": "today"},
                   {"parts": [{"seq": 1, "status": "pending", "amount": "10", "due_at": "2026-12-26T00:00:00"}]},
                   {"terms": {"a": "x" * 70000}}):
        assert not contract_views.well_formed({**good, **change}), change


async def test_the_reactor_takes_the_homes_copy_of_another_step_for_nothing(w, monkeypatch):
    cid = await _running(w)
    event, full = await _mirror(w, cid), await _pull(w, cid)
    await _move_away(w, cid)
    monkeypatch.setattr(xf, "self_federation_name", lambda: "Receiver")
    monkeypatch.setattr(database, "AsyncSessionLocal", w.mk)
    async with w.mk() as db:      # the home has moved on: what it hands out stands at a later step
        later = await xf.sign_snapshot(db, {**{k: v for k, v in full["payload"].items() if k != "agreed"}, "seq": full["payload"]["seq"] + 1})

    async def _asked(db, home, method, path, body=None, **kw):
        return 200, {"envelope": copy.deepcopy(later)}
    monkeypatch.setattr(exchange_passport, "peer_request", _asked)
    await _reactor().handle_event({**copy.deepcopy(event), "peer_registry": "Receiver"})
    assert await _held(w, cid) == (None, event["payload"]["seq"]), "the event's own step is stored"


async def test_a_copy_keeps_its_first_home_and_moves_with_a_renamed_operator(w):
    cid = await _running(w)
    env = await _pull(w, cid)
    # at home a contract names the other side's registry, a peer of this network by its name: the name moves with that peer's rename,
    # or the renamed registry is refused at the door
    await g.sister(w)
    await _sql(w, "UPDATE peer_registries SET spiffe_id = :s WHERE name = 'Sister Frame'", s=f"spiffe://{g.SISTER}/service/registry")
    theirs = await _running(w)
    await _sql(w, "UPDATE contracts SET counterparty_home_registry = 'Sister Frame' WHERE id = :c", c=theirs)

    async def they_ask() -> int:
        return (await g.there(w, "GET", f"/api/v1/federation/contract-digest?cid={theirs}", frame=g.SISTER, status=None)).status_code
    assert await they_ask() == 200
    async with w.mk() as db:
        moved = await operator_rename_apply.apply_operator_rename_local(db, old_slug="Sister Frame", new_slug="renamed-sister", dry_run=False, actor="test")
    assert await they_ask() == 200, "the renamed registry is still the other side"
    assert moved["contracts"] == 1, moved
    await _move_away(w, cid)
    assert await _store(w, env)
    async with w.mk() as db:
        other = await xf.sign_snapshot(db, {**{k: v for k, v in env["payload"].items() if k != "agreed"},
                                            "home_registry": "Another Registry", "seq": env["payload"]["seq"] + 5, "status": "cancelled"})
    assert not await _store(w, other), "another registry's word about the same number is not stored"
    ((home, state),) = await _sql(w, "SELECT home_registry, status FROM contract_replicas WHERE cid = :c", c=cid)
    assert home == env["payload"]["home_registry"] and state != "cancelled"
    async with w.mk() as db:
        out = await operator_rename_apply.apply_operator_rename_local(db, old_slug=home, new_slug="renamed-op", dry_run=False, actor="test")
    assert out["contract_replicas"] == 1, out
    assert await _sql(w, "SELECT home_registry FROM contract_replicas WHERE cid = :c", c=cid) == [("renamed-op",)]


async def test_marking_again_leaves_a_copy_that_is_being_written(w):
    cid = await _running(w)
    env = await _pull(w, cid)
    await _move_away(w, cid)
    assert await _store(w, env)
    await _sql(w, "UPDATE contract_replicas SET payload = jsonb_set(payload, '{agreed_checked}', '\"old\"') WHERE cid = :c", c=cid)

    async def mark() -> int:
        async with w.mk() as db:
            done = await xf.remark_blocks(db)
            await db.commit()
        return done

    async with w.mk() as writer:        # a newer copy is on its way in and not yet committed
        await writer.execute(text("UPDATE contract_replicas SET payload = jsonb_set(payload, '{title}', '\"newer\"') WHERE cid = :c"), {"c": cid})
        marking = asyncio.create_task(mark())
        await asyncio.wait({marking}, timeout=2)
        await writer.commit()
    await asyncio.wait_for(marking, 30)
    assert await _sql(w, "SELECT payload ->> 'title' FROM contract_replicas WHERE cid = :c", c=cid) == [("newer",)]
    assert await mark() == 1, "the next pass marks it"


async def test_a_draft_is_unknown_to_the_other_registry(w):
    draft = await create(w, draft=True)
    await g.there(w, "GET", f"/api/v1/federation/contract-digest?cid={draft}", status=404)
    listed = (await g.there(w, "GET", "/api/v1/federation/contracts-for-peer"))["contracts"]
    assert draft not in [e["payload"]["cid"] for e in listed]

