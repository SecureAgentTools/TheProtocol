"""V0677 77-A2 (order gwo_9d33e05fe44058aabc754854; DESIGN_2026-11-25_AGREED_TESTS.md, part A2): rung 1 on a REAL PostgreSQL, through the
routes' own delivery functions (the Guild's submit, contracts_v2.submit_as, the v1 contract's _do_submit) and the one gate.

The design's proof for A2: for each kind one passing and one failing delivery, and a checker that is a party is refused. And:
  - the registry's verdict is recorded with the delivery, in its transaction, by the registry (no actor, no signature), its evidence the
    digest of what was checked; one verdict per delivery, and a new delivery gets its own (an old pass does not count for it);
  - the gate recomputes when the delivery standing has no verdict yet (a delivery stored while the switch was off), in shadow too; the
    reject's dispute names the registry's verdict;
  - what the worker controls never turns a failing delivery into the poster's own check (the review's finding 1): a delivery padded
    past the size bound, or made costly past the step bound, fails its test and the gate refuses it; a delivery with no canonical JSON
    form, for any kind of test, is refused at its delivery and at the gate under on (never "not measured", never a 500), logged in shadow;
  - a check that fails to record never breaks the delivery (a real database error inside, rolled back to its savepoint);
  - both disputes name the test and the registry's verdict, the reject's and the reaper's (the review's finding 3), or why none binds;
  - a failed verdict's public reason carries nothing of the delivery; off reads and writes nothing.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE. RED before (A1's tip 6fe179462): schema and hash_match are refused as
not open yet, and the module acceptance_recompute does not exist. RED before the review's fixes (e8b8ad767): the bypasses above passed the
gate, the reject's note named no test on a delivery with no canonical form, and the reaper's dispute named none at all.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import acceptance as acc  # noqa: E402
from agentvault_registry.services import quantum_receipts as qr  # noqa: E402

POSTER, WORKER, CLIENT, ATTESTOR = "did:a:poster", "did:a:worker", "did:a:client", "did:a:attestor"
THEN = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)
REPORT = {"type": "object", "required": ["report"], "additionalProperties": False,
          "properties": {"report": {"type": "string", "minLength": 1}}}
SCHEMA = {"kind": "schema", "params": {"schema": REPORT}}
ARTIFACT = {"artifact": "sha256:" + "ab" * 32}
HASH = {"kind": "hash_match", "params": {"delivery_digest": qr.digest_of(ARTIFACT)}}
ORDERS = ("gwo_s1", "gwo_s2", "gwo_h1", "gwo_h2", "gwo_f1", "gwo_t1", "gwo_x1", "gwo_x2")


def _key():
    ed25519, _s, _i = qr._crypto()
    return ed25519.Ed25519PrivateKey.generate()


@pytest.fixture
async def w(monkeypatch):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    monkeypatch.setenv("GUILD_ENABLED", "true")
    monkeypatch.setenv("CONTRACTS_V2_ENABLED", "true")
    from agentvault_registry.background_tasks import push_notify
    from agentvault_registry.routers import guild as G
    from agentvault_registry.services import code_changes as cc
    from agentvault_registry.services import contract_settlement as cs
    from agentvault_registry.services import deal_thread_events as dte
    from agentvault_registry.services import guild_live_card
    from agentvault_registry.services import quantum_acceptance as qa

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(qa, "settlement_gate", nothing)          # their own gates run before, untouched (A1's unit test pins that)
    monkeypatch.setattr(cc, "settlement_gate", nothing)
    for mod, name in ((G, "_emit"), (G, "_guild_webhook"), (cs, "emit"), (cs, "webhook"), (guild_live_card, "refresh_soon")):
        monkeypatch.setattr(mod, name, lambda *a, **k: None)     # what a delivery tells others once committed: not this test's
    monkeypatch.setattr(push_notify, "notify_agent_owners", nothing)
    monkeypatch.setattr(dte, "post_milestone", nothing)
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    k_worker, k_attestor = _key(), _key()
    async with mk() as s:
        for i in (1, 2, 3, 4):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        await s.flush()
        for did, dev, key in ((POSTER, 1, None), (WORKER, 2, k_worker), (CLIENT, 3, None), (ATTESTOR, 4, k_attestor)):
            s.add(models.Agent(did=did, client_id=f"c-{did.split(':')[-1]}", hashed_client_secret="x", creator_developer_id=dev, status="active",
                               created_at=THEN, public_key_jwk=qr.public_jwk(key) if key else None))
        await s.flush()
        # 77-A4: an attested test's checker holds the attestor role, granted by an admin of this registry (developer 90)
        s.add(models.Developer(id=90, name="admin", email="admin@example.org", hashed_password="x", handle="admin", is_verified=True,
                               is_admin=True))
        await s.flush()
        s.add(models.AgentRoleGrant(agent_did=ATTESTOR, grant_type="role", value="attestor", granted_by_dev_id=90))
        await s.flush()
        for oid in ORDERS:
            s.add(models.GuildWorkOrder(id=oid, poster_did=POSTER, title=f"order {oid}", spec="deliver a report", bounty=5,
                                        currency="ECU", status="open", created_at=THEN))
        for cid in ("ctr_v2", "ctr_v1"):
            s.add(models.Contract(id=cid, client_did=CLIENT, title=f"contract {cid}", currency="ECU", total_amount=5, status="offered",
                                  created_at=THEN))
        await s.flush()
        for cid in ("ctr_v2", "ctr_v1"):
            s.add(models.ContractMilestone(id=f"ctm_{cid}", contract_id=cid, seq=1, title="part one", amount=5, status="pending"))
        await s.commit()
    yield SimpleNamespace(mk=mk, G=G, key_worker=k_worker, key_attestor=k_attestor)
    await engine.dispose()


@pytest.fixture
def rc():
    from agentvault_registry.services import acceptance_recompute
    return acceptance_recompute


async def _agree(w, ref, doc, *, rail="guild_work_order", seq=None, actor=POSTER):
    async with w.mk() as s:
        out = await acc.agree(s, rail=rail, ref=ref, seq=seq, actor_did=actor, doc=doc)
        await s.commit()
        return out


async def _award(w, oid):
    async with w.mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET status='awarded', worker_did=:w, awarded_at=now() WHERE id=:o"),
                        {"w": WORKER, "o": oid})
        await s.commit()


async def _submit(w, oid, deliverable):
    """The Guild's own submit route function, as a request reaches it."""
    async with w.mk() as s:
        return await w.G.submit(oid, w.G.SubmitIn(deliverable=deliverable), agent=SimpleNamespace(did=WORKER), db=s)


async def _deliver_by_sql(w, oid, deliverable):
    """A delivery the registry has not checked (stored while the switch was off, or by a path that does not ask)."""
    async with w.mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET status='submitted', worker_did=:w, deliverable=CAST(:d AS JSONB), "
                             "submitted_at=now() WHERE id=:o"), {"w": WORKER, "d": json.dumps(deliverable), "o": oid})
        await s.commit()


async def _gate(w, ref, rail="guild_work_order", seq=None):
    async with w.mk() as s:
        await acc.settlement_gate(s, rail, ref, seq)
        await s.commit()


async def _refusal(coro):
    with pytest.raises((acc.AcceptanceRefusal, HTTPException)) as e:
        await coro
    return getattr(e.value, "code", None) or str(getattr(e.value, "detail", ""))


async def _events(w, ref, etype, rail="guild_work_order"):
    async with w.mk() as s:
        if rail == "guild_work_order":
            rows = (await s.execute(text("SELECT actor_did, payload FROM guild_order_events WHERE order_id=:o AND event_type=:e "
                                         "ORDER BY seq"), {"o": ref, "e": etype})).all()
        else:
            rows = (await s.execute(text("SELECT actor_did, payload FROM contract_events WHERE contract_id=:o AND event_type=:e "
                                         "ORDER BY seq"), {"o": ref, "e": etype})).all()
    return [(a, p if isinstance(p, dict) else json.loads(p)) for a, p in rows]


async def _order(w, oid):
    async with w.mk() as s:
        o = dict((await s.execute(text("SELECT status, deliverable, acceptance_kind, acceptance_state FROM guild_work_orders "
                                       "WHERE id=:o"), {"o": oid})).mappings().one())
    if isinstance(o["deliverable"], str):
        o["deliverable"] = json.loads(o["deliverable"])
    return o


async def test_schema_one_passing_and_one_failing_delivery_each_verdict_recorded_with_its_delivery(w, rc):
    for oid in ("gwo_s1", "gwo_s2"):
        await _agree(w, oid, SCHEMA)
        await _award(w, oid)
    assert (await _submit(w, "gwo_s1", {"report": "done"}))["status"] == "submitted"
    [(actor, ev)] = await _events(w, "gwo_s1", "test_verdict")
    v = ev["verdict"]
    assert actor is None and v["checker"] == {"kind": "registry"} and v["outcome"] == "passed" and "signature" not in v
    async with w.mk() as s:
        row = await acc.work_row(s, "guild_work_order", "gwo_s1", None)
        agreed, _ = await acc.recorded(s, "guild_work_order", "gwo_s1")
    assert v["delivery_digest"] == acc.delivery_digest("guild_work_order", row) == v["evidence_digest"], "evidence: what was checked"
    assert v["agreement_digest"] == agreed["agreement_digest"]
    assert (await _order(w, "gwo_s1"))["acceptance_state"] == "passed"
    await _gate(w, "gwo_s1")                                                                    # settles

    private = {"report": "", "where_the_money_went": "the private words of the delivery 4711"}
    await _submit(w, "gwo_s2", private)
    [(_a, ev)] = await _events(w, "gwo_s2", "test_verdict")
    assert ev["verdict"]["outcome"] == "failed" and ev["verdict"]["reason"].startswith("the delivery does not satisfy the agreed schema at #/")
    public = json.dumps(ev)
    assert "where_the_money_went" not in public and "private words" not in public and "4711" not in public, "nothing of the delivery"
    refused = await _refusal(_gate(w, "gwo_s2"))
    assert refused.startswith("acceptance_verdict_failed") and "the agreed schema at #/" in refused
    o = await _order(w, "gwo_s2")
    assert o["status"] == "submitted" and o["acceptance_state"] == "failed", "the order stays for the reject step and a person"


async def test_hash_match_one_passing_and_one_failing_delivery(w, rc):
    for oid in ("gwo_h1", "gwo_h2"):
        await _agree(w, oid, HASH)
        await _award(w, oid)
    await _submit(w, "gwo_h1", dict(ARTIFACT))
    [(_a, ev)] = await _events(w, "gwo_h1", "test_verdict")
    assert ev["verdict"]["outcome"] == "passed" and ev["verdict"]["delivery_digest"] == HASH["params"]["delivery_digest"]
    await _gate(w, "gwo_h1")
    await _submit(w, "gwo_h2", {"artifact": "sha256:" + "cd" * 32})
    [(_a, ev)] = await _events(w, "gwo_h2", "test_verdict")
    assert ev["verdict"]["outcome"] == "failed" and "committed" in ev["verdict"]["reason"]
    assert (await _refusal(_gate(w, "gwo_h2"))).startswith("acceptance_verdict_failed")


async def test_a_party_is_never_the_checker_of_a_registry_kind(w, rc):
    """The registry is the only checker of schema and hash_match: an agreement naming an agent (the poster, or anyone) is refused, and a
    verdict handed in for these kinds is refused whoever signed it; the gate keeps the registry's own."""
    for checker in ({"kind": "agent", "did": POSTER}, {"kind": "agent", "did": ATTESTOR}, {"kind": "host_checker"}):
        problems = acc.check_agreement({**SCHEMA, "checker": checker})
        assert any("checker: a schema test is checked by registry" in p for p in problems), (checker, problems)
        assert await _refusal(_agree(w, "gwo_x1", {**HASH, "checker": checker})) == "invalid"
    await _agree(w, "gwo_x1", SCHEMA)
    await _deliver_by_sql(w, "gwo_x1", {"report": ""})                     # no verdict yet: a handed-in one would be the first
    async with w.mk() as s:
        row = await acc.work_row(s, "guild_work_order", "gwo_x1", None)
        agreed, _ = await acc.recorded(s, "guild_work_order", "gwo_x1")
    base = {"type": acc.VERDICT_TYPE, "agreement_digest": agreed["agreement_digest"], "outcome": "passed",
            "delivery_digest": acc.delivery_digest("guild_work_order", row), "evidence_digest": "sha256:" + "e" * 64,
            "signed_at": "2026-11-25T18:00:00+00:00"}
    for checker, key, code in (({"kind": "registry"}, w.key_worker, "registry_checks"),
                               ({"kind": "agent", "did": WORKER}, w.key_worker, "not_the_checker"),
                               ({"kind": "agent", "did": ATTESTOR}, w.key_attestor, "not_the_checker")):
        async with w.mk() as s:
            got = await _refusal(acc.file_verdict(s, rail="guild_work_order", ref="gwo_x1", seq=None,
                                                  verdict=acc.sign_verdict({**base, "checker": checker}, key), actor_did=WORKER))
        assert got == code, (checker, got)
    assert await _events(w, "gwo_x1", "test_verdict") == []
    assert (await _refusal(_gate(w, "gwo_x1"))).startswith("acceptance_verdict_failed"), "the registry's own check decides: failed"


async def test_one_verdict_per_delivery_and_the_gate_recomputes_only_when_none_stands(w, rc, monkeypatch, caplog):
    await _agree(w, "gwo_s1", SCHEMA)
    await _deliver_by_sql(w, "gwo_s1", {"report": "done"})                  # stored without a check
    assert await _events(w, "gwo_s1", "test_verdict") == []
    await _gate(w, "gwo_s1")                                                 # the gate checks it, and settles on it
    await _gate(w, "gwo_s1")
    async with w.mk() as s:
        await rc.on_delivery(s, "guild_work_order", "gwo_s1")
        await s.commit()
    assert len(await _events(w, "gwo_s1", "test_verdict")) == 1, "one verdict per delivery"
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "shadow")
    await _agree(w, "gwo_s2", SCHEMA)
    await _deliver_by_sql(w, "gwo_s2", {"report": ""})
    with caplog.at_level(logging.WARNING):
        await _gate(w, "gwo_s2")
    assert "would be refused under GUILD_ACCEPTANCE_MODE=on: acceptance_verdict_failed" in caplog.text
    [(_a, ev)] = await _events(w, "gwo_s2", "test_verdict")
    assert ev["verdict"]["outcome"] == "failed", "shadow records the registry's verdict too"


async def test_a_new_delivery_gets_its_own_verdict_and_an_old_pass_does_not_count_for_it(w, rc):
    """90-HA: a second delivery is taken while a failed test leaves the work open; the v1 contract rail takes its new pr_url."""
    from agentvault_registry.routers import contracts as C
    from agentvault_registry.services import contract_settlement as cs
    good = "https://git.example.invalid/team/project/pulls/7"
    await _agree(w, "ctr_v1", {"kind": "hash_match", "params": {"delivery_digest": qr.digest_of({"pr_url": good})}},
                 rail="contract_milestone", seq=1, actor=CLIENT)
    async with w.mk() as s:
        await s.execute(text("UPDATE contracts SET status='agreed', provider_did=:p, escrow_ref='ctrref:ctr_v1' WHERE id='ctr_v1'"), {"p": WORKER})
        await s.commit()
    for pr_url in ("https://git.example.invalid/team/project/pulls/8", good):
        async with w.mk() as s:
            await C._do_submit(s, await cs.load_contract(s, "ctr_v1"), pr_url, actor=WORKER, via=None)
    verdicts = [p["verdict"] for _a, p in await _events(w, "ctr_v1", "test_verdict", rail="contract_milestone")]
    assert [v["outcome"] for v in verdicts] == ["failed", "passed"] and verdicts[0]["delivery_digest"] != verdicts[1]["delivery_digest"]
    await _gate(w, "ctr_v1", "contract_milestone", 1)
    async with w.mk() as s:      # a delivery the pass does not name: the registry judges it anew, and the earlier pass does not count
        await s.execute(text("UPDATE contract_milestones SET deliverable=CAST(:d AS JSONB) WHERE contract_id='ctr_v1' AND seq=1"),
                        {"d": '{"pr_url": "https://git.example.invalid/team/project/pulls/9"}'})
        await s.commit()
    assert (await _refusal(_gate(w, "ctr_v1", "contract_milestone", 1))).startswith("acceptance_verdict_failed")


async def test_a_contract_milestone_gets_its_verdict_at_its_submit(w, rc):
    from agentvault_registry.routers import contracts_v2 as V2
    await _agree(w, "ctr_v2", {"kind": "schema", "params": {"schema": {"type": "object", "required": ["part"]}}},
                 rail="contract_milestone", seq=1, actor=CLIENT)
    async with w.mk() as s:
        await s.execute(text("UPDATE contracts SET status='agreed', provider_did=:p, escrow_ref='ctrref:ctr_v2' WHERE id='ctr_v2'"), {"p": WORKER})
        await s.commit()
    async with w.mk() as s:
        assert (await V2.submit_as(s, "ctr_v2", 1, WORKER, {"part": 1}))["status"] == "submitted"
    [(_a, ev)] = await _events(w, "ctr_v2", "test_verdict", rail="contract_milestone")
    assert ev["verdict"]["outcome"] == "passed" and ev["milestone"] == 1
    await _gate(w, "ctr_v2", "contract_milestone", 1)


async def test_a_padded_or_costly_delivery_fails_its_test_and_the_gate_refuses_it(w, rc, monkeypatch):
    """The review's finding 1, the bounds: a delivery padded past the size bound, or made costly past the step bound, gets its verdict
    like any other, failed and naming the bound; under on the poster's verify is refused (the design's decision 4), never a fallback."""
    await _agree(w, "gwo_s1", SCHEMA)
    await _award(w, "gwo_s1")
    await _submit(w, "gwo_s1", {"report": "", "pad": "x" * 520_000})
    [(_a, ev)] = await _events(w, "gwo_s1", "test_verdict")
    assert ev["verdict"]["outcome"] == "failed" and f"larger than the {rc.MAX_CHECKED_BYTES} bytes" in ev["verdict"]["reason"], ev
    assert (await _refusal(_gate(w, "gwo_s1"))).startswith("acceptance_verdict_failed")
    monkeypatch.setattr(rc, "CHECK_BUDGET", 50_000)
    rows = {"type": "object", "properties": {"rows": {"type": "array", "items": {"allOf": [{"type": "integer"}] * 250}}}}
    await _agree(w, "gwo_s2", {"kind": "schema", "params": {"schema": rows}})
    await _award(w, "gwo_s2")
    await _submit(w, "gwo_s2", {"rows": list(range(110)) + ["the wrong row, placed past the bound"]})
    [(_a, ev)] = await _events(w, "gwo_s2", "test_verdict")
    assert ev["verdict"]["outcome"] == "failed" and "more than the 50000 steps" in ev["verdict"]["reason"], ev
    assert (await _refusal(_gate(w, "gwo_s2"))).startswith("acceptance_verdict_failed")
    for oid in ("gwo_s1", "gwo_s2"):
        assert await _events(w, oid, "test_not_measured") == [] and (await _order(w, oid))["status"] == "submitted"


async def test_a_delivery_with_no_canonical_form_is_refused_for_any_kind_and_never_settles(w, rc, monkeypatch, caplog):
    """The review's finding 1, the form: no verdict of any kind binds to a delivery with no canonical JSON form, so it read "not measured"
    and the poster's verify paid under on (an attested order's attestor could never file one either). Under on it is refused at its
    delivery (the order stays awarded: the worker delivers again) and at the gate (one stored anyway, at any time, past its verdict time
    too); a hash_match delivery that cannot be the committed one is refused the same way. Shadow takes it and logs both."""
    await _agree(w, "gwo_f1", SCHEMA)
    await _award(w, "gwo_f1")
    got = await _refusal(_submit(w, "gwo_f1", {"report": "done", "price_of_the_secret": 12.5}))
    assert got.startswith("acceptance_delivery_not_canonical") and "floating-point" in got and "price_of_the_secret" not in got, got
    o = await _order(w, "gwo_f1")
    assert o["status"] == "awarded" and o["deliverable"] is None, "nothing stored: the worker delivers again"
    assert await _events(w, "gwo_f1", "submitted") == [] and await _events(w, "gwo_f1", "test_verdict") == []
    assert (await _submit(w, "gwo_f1", {"report": "done, the price written as 12.5"}))["status"] == "submitted"
    assert [p["verdict"]["outcome"] for _a, p in await _events(w, "gwo_f1", "test_verdict")] == ["passed"]
    attested = {"kind": "attested", "checker": {"kind": "agent", "did": ATTESTOR}}
    for oid, doc in (("gwo_s1", SCHEMA), ("gwo_h1", HASH), ("gwo_t1", attested)):
        await _agree(w, oid, doc)
        await _deliver_by_sql(w, oid, {"total": 0.25})                 # stored while the switch was off, or by a path that does not ask
        async with w.mk() as s:                                         # long past its verdict time: still refused (no fallback)
            await s.execute(text("UPDATE guild_work_orders SET submitted_at = now() - interval '30 days' WHERE id=:o"), {"o": oid})
            await s.commit()
        got = await _refusal(_gate(w, oid))
        assert got.startswith("acceptance_delivery_not_canonical") and "floating-point" in got and "total" not in got, (oid, got)
        assert await _events(w, oid, "test_not_measured") == [] and (await _order(w, oid))["acceptance_state"] == "agreed", oid
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "shadow")
    await _agree(w, "gwo_x2", SCHEMA)
    await _award(w, "gwo_x2")
    with caplog.at_level(logging.WARNING):
        assert (await _submit(w, "gwo_x2", {"report": "done", "n": 2 ** 60}))["status"] == "submitted"
        await _gate(w, "gwo_x2")
        await _gate(w, "gwo_t1")
    assert caplog.text.count("would be refused under GUILD_ACCEPTANCE_MODE=on: acceptance_delivery_not_canonical") == 3, caplog.text
    for oid in ("gwo_x2", "gwo_t1"):
        assert await _events(w, oid, "test_verdict") == [] and await _events(w, oid, "test_not_measured") == [], oid


async def test_a_check_that_fails_to_record_never_breaks_the_delivery(w, rc, monkeypatch):
    await _agree(w, "gwo_s1", SCHEMA)
    await _award(w, "gwo_s1")
    real = acc.record_registry_verdict

    async def broken(db, **k):
        await db.execute(text("SELECT * FROM no_such_table_here"))            # a real database error inside the delivery's transaction
    monkeypatch.setattr(acc, "record_registry_verdict", broken)
    assert (await _submit(w, "gwo_s1", {"report": "done"}))["status"] == "submitted"
    o = await _order(w, "gwo_s1")
    assert o["status"] == "submitted" and o["deliverable"] == {"report": "done"} and o["acceptance_state"] == "agreed"
    assert await _events(w, "gwo_s1", "test_verdict") == [] and len(await _events(w, "gwo_s1", "submitted")) == 1
    monkeypatch.setattr(acc, "record_registry_verdict", real)
    await _gate(w, "gwo_s1")                                                   # asked again at the gate, and recorded there
    assert [p["verdict"]["outcome"] for _a, p in await _events(w, "gwo_s1", "test_verdict")] == ["passed"]


async def test_both_disputes_name_the_test_and_the_registrys_verdict(w, rc):
    """The reject's note (A1's) and the reaper's dispute (the review's finding 3): a person rules on each, so each names the agreed test and
    the registry's verdict on the delivery standing, recorded then when none stands (a delivery stored while off), or why none binds."""
    await _agree(w, "gwo_s2", SCHEMA)
    await _deliver_by_sql(w, "gwo_s2", {"report": ""})
    assert (await _refusal(_gate(w, "gwo_s2"))).startswith("acceptance_verdict_failed")   # refused, and rolled back with the verify
    async with w.mk() as s:
        note = await acc.dispute_note(s, "guild_work_order", "gwo_s2")
        await s.commit()
    assert note["kind"] == "schema" and note["outcome"] == "failed" and note["verdict_digest"].startswith("sha256:") and "no_verdict" not in note
    assert len(await _events(w, "gwo_s2", "test_verdict")) == 1
    await _agree(w, "gwo_h2", HASH)                                    # A1's note raised ReceiptError here, and named no test at all
    await _deliver_by_sql(w, "gwo_h2", {"artifact": 0.5})
    async with w.mk() as s:
        note = await acc.dispute_note(s, "guild_work_order", "gwo_h2")
    assert note["kind"] == "hash_match" and note["outcome"] is None and "floating-point" in note["no_verdict"], note
    from agentvault_registry.background_tasks import guild_order_reaper as reaper
    await _agree(w, "gwo_s1", SCHEMA)
    await _deliver_by_sql(w, "gwo_s1", {"report": ""})                  # its poster never verifies: past its days and its verdict time
    async with w.mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET submitted_at = now() - interval '30 days' WHERE id='gwo_s1'"))
        await s.commit()
    async with w.mk() as s:
        assert await reaper._sweep_abandoned_submitted(s) == 1
    [(actor, ev)] = await _events(w, "gwo_s1", "disputed")
    assert actor == "reaper" and ev["reason"] == "submitted_timeout", ev
    assert ev["agreed_test"]["kind"] == "schema" and ev["agreed_test"]["outcome"] == "failed", ev
    [(_a, v)] = await _events(w, "gwo_s1", "test_verdict")
    assert v["verdict"]["outcome"] == "failed" and ev["agreed_test"]["verdict_digest"] == qr.digest_of(v["verdict"])
    assert (await _order(w, "gwo_s1"))["status"] == "disputed"


async def test_off_a_delivery_is_stored_and_nothing_of_the_test_is_read_or_written(w, rc, monkeypatch):
    await _agree(w, "gwo_s1", SCHEMA)
    await _award(w, "gwo_s1")
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "off")
    await _submit(w, "gwo_s1", {"report": ""})
    await _gate(w, "gwo_s1")
    assert await _events(w, "gwo_s1", "test_verdict") == [] and await _events(w, "gwo_s1", "test_not_measured") == []
    assert (await _order(w, "gwo_s1"))["acceptance_state"] == "agreed"
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    await _agree(w, "gwo_f1", SCHEMA)
    await _award(w, "gwo_f1")
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "off")
    assert (await _submit(w, "gwo_f1", {"report": "", "x": 0.5}))["status"] == "submitted", "off: taken as before, nothing asked"
    await _gate(w, "gwo_f1")
    assert await _events(w, "gwo_f1", "test_verdict") == [] and await _events(w, "gwo_f1", "test_not_measured") == []
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    assert (await _refusal(_gate(w, "gwo_s1"))).startswith("acceptance_verdict_failed"), "on again: the gate checks it"
