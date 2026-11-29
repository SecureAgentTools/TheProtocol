"""V0677 77-A3 (order gwo_60790ebed1fd79586ab2a0d9; DESIGN_2026-11-25_AGREED_TESTS.md, part A3): the ci kind on a REAL PostgreSQL.

The design's proof for A2 to A4, for the ci kind, on the order's own event log:
  - a ci test is agreed with its params (refused before this part: not open yet), and refused with bad ones (a branch as its base among
    them: a branch moves) or with no host checker key;
  - the public read (GET /api/v1/acceptance/{rail}/{ref}) names the delivery standing by its digest and the commit the test is about only by
    ITS digest, so the host checker finds what it checks and nobody else reads which commit was delivered (V0650 (f)); a delivery with no
    canonical JSON form reads as such (200), never a 500;
  - one passing delivery settles and one failing delivery is refused (the order stays submitted for the reject step and a person);
  - the verdict counts only as the host checker's, for the delivered commit, filed (through the route too) with its evidence BESIDE it: the
    event log records the verdict alone, so neither the commit nor a path reaches the order's public events; a party's key, a party named
    as the checker, evidence for another commit, an outcome the evidence does not give, a check still running, the evidence inside the
    verdict, a reason that is not the rule's words, each refused, and nothing refused is recorded;
  - a delivery that names no commit falls back to the poster's own check on the checker's could_not_check, and the record says so;
  - a contract milestone carries a ci test on the contract's own log.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE. Red before this part: no module acceptance_ci, and ci not open. Red
before the review's fixes (2026-11-25): a branch base taken, the read naming the commit and answering 500 on a fraction, the evidence
recorded with the verdict.
"""
from __future__ import annotations

import base64
import copy
import datetime as dt
import json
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
from agentvault_registry.services import acceptance_ci as ci  # noqa: E402
from agentvault_registry.services import quantum_receipts as qr  # noqa: E402

POSTER, WORKER, CLIENT = "did:a:poster", "did:a:worker", "did:a:client"
THEN = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)
REPO = "theprotocol/AgentVault"
FULL, OTHER, BASE = "6fe179462c0ffee0ddba11decafbadc0de5eed00", "c" * 40, "8118b9959ab1e2c3d4e5f60718293a4b5c6d7e8f"
S, I = "ci / sanity (push)", "ci / image-build (push)"
PARAMS = {"repository": REPO, "base": BASE, "checks": [S, I],
          "paths": ["agentvault_registry/src/agentvault_registry/services/", "agentvault_registry/tests/"]}
CI = {"kind": "ci", "params": PARAMS}
DELIVERED = {"text": "the change, tests first", "commits": [{"repo": REPO, "commit": FULL}]}
NO_FACTS = {"type": "theprotocol.acceptance-ci-evidence/1", "repository": REPO, "base": BASE, "commit": None, "merge_base": None,
            "ci_state": None, "checks": {}, "touched_count": None, "outside": [], "outside_count": None, "secret_findings": None}
OUT_PATH = "docs/an-outside-path-of-the-work.md"


def _key():
    ed25519, _s, _i = qr._crypto()
    return ed25519.Ed25519PrivateKey.generate()


def _raw_b64(key) -> str:
    return base64.b64encode(qr._jwk_bytes(qr.public_jwk(key))).decode("ascii")


def _evidence(commit=FULL, **over):
    ev = {"type": "theprotocol.acceptance-ci-evidence/1", "repository": REPO, "base": BASE, "commit": commit, "merge_base": BASE,
          "ci_state": "success", "checks": {S: "success", I: "success"}, "touched_count": 2, "outside": [], "outside_count": 0,
          "secret_findings": 0}
    ev.update(over)
    return ev


@pytest.fixture
async def w(monkeypatch):
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    host = _key()
    monkeypatch.setenv("CODE_CHANGES_CHECKER_PUBLIC_KEY", _raw_b64(host))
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
    worker_key = _key()
    async with mk() as s:
        for i in (1, 2, 5):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        await s.flush()
        for did, dev, key in ((POSTER, 1, None), (WORKER, 2, worker_key), (CLIENT, 5, None)):
            s.add(models.Agent(did=did, client_id=f"c-{did.split(':')[-1]}", hashed_client_secret="x", creator_developer_id=dev, status="active",
                               created_at=THEN, public_key_jwk=qr.public_jwk(key) if key else None))
        await s.flush()
        for oid in ("gwo_c1", "gwo_c2", "gwo_c3", "gwo_c4", "gwo_c5"):
            s.add(models.GuildWorkOrder(id=oid, poster_did=POSTER, title=f"order {oid}", spec="change the services, tests first", bounty=5,
                                        currency="ECU", status="open", created_at=THEN))
        s.add(models.Contract(id="ctr_c1", client_did=CLIENT, title="a contract", currency="ECU", total_amount=5, status="offered",
                              created_at=THEN))
        await s.flush()
        s.add(models.ContractMilestone(id="ctm_c1", contract_id="ctr_c1", seq=1, title="part one", amount=5, status="pending"))
        await s.commit()
    yield SimpleNamespace(mk=mk, host=host, worker_key=worker_key)
    await engine.dispose()


async def _agree(w, ref, doc=CI, *, rail="guild_work_order", seq=None, actor=POSTER):
    async with w.mk() as s:
        out = await acc.agree(s, rail=rail, ref=ref, seq=seq, actor_did=actor, doc=copy.deepcopy(doc))
        await s.commit()
        return out


async def _deliver(w, oid, deliverable):
    async with w.mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET status='submitted', worker_did=:w, deliverable=CAST(:d AS JSONB), submitted_at=now() "
                             "WHERE id=:o"), {"w": WORKER, "d": json.dumps(deliverable), "o": oid})
        await s.commit()


async def _signed(w, ref, outcome, evidence, *, key=None, checker=None, evidence_digest=None, rail="guild_work_order", seq=None, reason=None,
                  inside=False):
    """A verdict as the host checker builds it (scripts/codecheck/code_change_check.py ci-verdict): the digests from the read, the digest of
    the facts it read, the rule's own words as its reason, signed with its key."""
    async with w.mk() as s:
        state = await acc.state_of(s, rail, ref, seq)
    words = ci.outcome_of(PARAMS, evidence)[1] if not ci.evidence_problems(PARAMS, evidence) else ["x"]
    v = {"type": acc.VERDICT_TYPE, "agreement_digest": state["agreement"]["agreement_digest"], "delivery_digest": state["delivery"]["digest"],
         "outcome": outcome, "evidence_digest": evidence_digest or qr.digest_of(evidence),
         "reason": reason if reason is not None else ci.reason_of(words), "checker": checker or {"kind": "host_checker"},
         "signed_at": "2026-11-25T20:00:00Z"}
    if inside:
        v["evidence"] = evidence
    return acc.sign_verdict(v, key or w.host)


async def _ci_verdict(w, ref, outcome, evidence, *, rail="guild_work_order", seq=None, beside=True, **kw):
    signed = await _signed(w, ref, outcome, evidence, rail=rail, seq=seq, **kw)
    async with w.mk() as s:
        out = await acc.file_verdict(s, rail=rail, ref=ref, seq=seq, verdict=signed, actor_did=WORKER, evidence=evidence if beside else None)
        await s.commit()
        return out


async def _gate(w, ref, rail="guild_work_order", seq=None):
    async with w.mk() as s:
        await acc.settlement_gate(s, rail, ref, seq)
        await s.commit()


async def _refusal(coro):
    with pytest.raises((acc.AcceptanceRefusal, HTTPException)) as e:
        await coro
    return getattr(e.value, "code", None) or str(getattr(e.value, "detail", ""))


async def _state(w, oid):
    async with w.mk() as s:
        return tuple((await s.execute(text("SELECT status, acceptance_kind, acceptance_state FROM guild_work_orders WHERE id=:o"),
                                      {"o": oid})).one())


def _app(w, monkeypatch):
    from fastapi import FastAPI
    from agentvault_registry.database import get_db
    from agentvault_registry.routers import acceptance as routes
    from agentvault_registry.security import get_current_agent
    monkeypatch.setenv("GUILD_ENABLED", "true")
    app = FastAPI()
    app.include_router(routes.router)

    async def db():
        async with w.mk() as s:
            yield s
    app.dependency_overrides[get_db] = db
    app.dependency_overrides[get_current_agent] = lambda: SimpleNamespace(did=WORKER)   # the carrier: the verdict counts by its signature
    return app


async def test_a_ci_test_is_agreed_with_its_params_and_refused_with_bad_ones(w, monkeypatch):
    out = await _agree(w, "gwo_c1")
    assert out["agreement"]["kind"] == "ci" and out["agreement"]["checker"] == {"kind": "host_checker"} and out["agreement"]["params"] == PARAMS
    assert await _state(w, "gwo_c1") == ("open", "ci", "agreed")
    assert await _refusal(_agree(w, "gwo_c2", {"kind": "ci", "params": {**PARAMS, "paths": ["agentvault_registry/../.."]}})) == "invalid"
    assert await _refusal(_agree(w, "gwo_c2", {"kind": "ci", "params": {**PARAMS, "base": "v0677/sc-base"}})) == "invalid", "a branch moves"
    assert await _refusal(_agree(w, "gwo_c2", {"kind": "ci"})) == "invalid"
    assert await _refusal(_agree(w, "gwo_c2", {**CI, "checker": {"kind": "agent", "did": WORKER}})) == "invalid"
    monkeypatch.delenv("CODE_CHANGES_CHECKER_PUBLIC_KEY")
    assert await _refusal(_agree(w, "gwo_c2")) == "no_host_checker"
    assert await _state(w, "gwo_c2") == ("open", None, None)


async def test_the_public_read_names_the_commit_only_by_its_digest_and_the_verdict_is_recorded_without_its_evidence(w, monkeypatch):
    import httpx
    a1 = await _agree(w, "gwo_c1")
    await _deliver(w, "gwo_c1", DELIVERED)
    await _agree(w, "gwo_c2")
    await _deliver(w, "gwo_c2", {"text": "the commit is in the room"})
    app = _app(w, monkeypatch)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://registry") as c:
        r1 = await c.get("/api/v1/acceptance/guild_work_order/gwo_c1")
        r2 = await c.get("/api/v1/acceptance/guild_work_order/gwo_c2")
        assert r1.status_code == 200 and r2.status_code == 200, (r1.text, r2.text)
        d1 = r1.json()["delivery"]
        async with w.mk() as s:
            digest = acc.delivery_digest("guild_work_order", await acc.work_row(s, "guild_work_order", "gwo_c1", None))
        assert d1["status"] == "submitted" and d1["digest"] == digest and d1["digest_problem"] is None and d1["submitted_at"]
        assert d1["commit_digest"] == ci.commit_digest(a1["agreement_digest"], FULL) and d1["commit_problem"] is None
        assert FULL not in r1.text and FULL[:7] not in r1.text, "V0650 (f): anyone else reads only that a commit was linked"
        d2 = r2.json()["delivery"]
        assert d2["commit_digest"] is None and d2["commit_problem"] == ci.no_commit_problem(REPO)
        assert "the commit is in the room" not in r2.text, "the deliverable itself stays the parties'"
        # the checker files through the route, its evidence beside the verdict (a failed one: a path outside the declared ones)
        ev = _evidence(outside=[OUT_PATH], outside_count=1, touched_count=3)
        signed = await _signed(w, "gwo_c1", "failed", ev)
        r = await c.post("/api/v1/acceptance/verdicts", json={"rail": "guild_work_order", "ref": "gwo_c1", "verdict": signed, "evidence": ev})
        assert r.status_code == 200 and r.json()["outcome"] == "failed", r.text
        r1 = await c.get("/api/v1/acceptance/guild_work_order/gwo_c1")
    assert r1.json()["verdicts"][0]["verdict"] == signed and "evidence" not in r1.json()["verdicts"][0]
    for word in (FULL, FULL[:12], OUT_PATH):       # the base is the agreement's, public before the first bid
        assert word not in r1.text, f"the read names {word!r}"
    async with w.mk() as s:
        payload = (await s.execute(text("SELECT payload::text FROM guild_order_events WHERE order_id='gwo_c1' AND event_type='test_verdict'"))).scalar()
    rec = json.loads(payload)
    assert set(rec) == {"verdict", "verdict_digest"} and "evidence" not in rec["verdict"], "the verdict is recorded alone: its evidence never"
    for word in (FULL, FULL[:12], BASE, OUT_PATH):  # the order's events are public (GET /api/v1/guild/orders/{oid} serves them whole)
        assert word not in payload, f"the order's public events would name {word!r}"
    assert rec["verdict"]["reason"] == "1 touched path(s) outside the declared ones"


async def test_a_delivery_with_no_canonical_json_form_reads_as_such_never_a_500(w, monkeypatch):
    import httpx
    await _agree(w, "gwo_c2")
    await _deliver(w, "gwo_c2", {"text": "done", "confidence": 0.93, "commits": [{"repo": REPO, "commit": FULL}]})
    await _agree(w, "gwo_c3")
    await _deliver(w, "gwo_c3", {"text": "done", "Prüfung": "bestanden"})
    app = _app(w, monkeypatch)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://registry") as c:
        rs = [await c.get(f"/api/v1/acceptance/guild_work_order/{o}") for o in ("gwo_c2", "gwo_c3")]
    for r in rs:
        assert r.status_code == 200, r.text
        d = r.json()["delivery"]
        assert d["digest"] is None and d["digest_problem"] == ci.NO_CANONICAL_FORM
        assert "confidence" not in r.text and "Prüfung" not in r.text and "\\u00fc" not in r.text, "where the value sits stays the parties'"


async def test_a_passing_ci_delivery_settles_and_a_failing_one_is_refused(w):
    await _agree(w, "gwo_c1")
    await _deliver(w, "gwo_c1", DELIVERED)
    assert (await _ci_verdict(w, "gwo_c1", "passed", _evidence()))["outcome"] == "passed"
    await _gate(w, "gwo_c1")
    assert await _state(w, "gwo_c1") == ("submitted", "ci", "passed")
    await _agree(w, "gwo_c2")
    await _deliver(w, "gwo_c2", DELIVERED)
    await _ci_verdict(w, "gwo_c2", "failed", _evidence(outside=["docs/README.md"], outside_count=1))
    assert (await _refusal(_gate(w, "gwo_c2"))).startswith("acceptance_verdict_failed")
    assert await _state(w, "gwo_c2") == ("submitted", "ci", "failed"), "the order stays for the reject step and a person"
    async with w.mk() as s:
        note = await acc.dispute_note(s, "guild_work_order", "gwo_c2")
    assert note["kind"] == "ci" and note["outcome"] == "failed"


async def test_the_verdict_counts_only_as_the_host_checkers_for_the_delivered_commit(w):
    await _agree(w, "gwo_c3")
    await _deliver(w, "gwo_c3", DELIVERED)
    green = _evidence()
    assert await _refusal(_ci_verdict(w, "gwo_c3", "passed", green, key=w.worker_key)) == "bad_signature", "a party's key"
    assert await _refusal(_ci_verdict(w, "gwo_c3", "passed", green, key=w.worker_key,
                                      checker={"kind": "agent", "did": WORKER})) == "not_the_checker", "a party named as the checker"
    for name, outcome, ev, kw in (
            ("evidence for another commit", "passed", _evidence(commit=OTHER), {}),
            ("passed where a named check failed", "passed", _evidence(ci_state="failure", checks={S: "failure", I: "success"}), {}),
            ("a named check still running", "passed", _evidence(ci_state="pending", checks={S: "pending", I: "success"}), {}),
            ("a named check's run cancelled", "passed", _evidence(checks={S: "cancelled", I: "success"}), {}),
            ("an evidence_digest that is not its evidence's", "passed", green, {"evidence_digest": "sha256:" + "d" * 64}),
            ("no facts while the delivery names its commit", "could_not_check", NO_FACTS, {}),
            ("the evidence inside the verdict, and none beside it", "passed", green, {"inside": True, "beside": False}),
            ("the evidence inside the verdict, and beside it", "passed", green, {"inside": True}),
            ("no evidence at all", "passed", green, {"beside": False}),
            ("a reason that is not the rule's words", "passed", green, {"reason": "all good: src/a.py and tests/test_a.py"})):
        assert await _refusal(_ci_verdict(w, "gwo_c3", outcome, ev, **kw)) == "ci_evidence", name
    assert await _state(w, "gwo_c3") == ("submitted", "ci", "agreed"), "nothing refused was recorded"
    await _ci_verdict(w, "gwo_c3", "failed", _evidence(secret_findings=1))
    assert await _refusal(_ci_verdict(w, "gwo_c3", "passed", green)) == "already_decided", "one verdict per delivery"


async def test_a_delivery_that_names_no_commit_falls_back_to_the_posters_check_on_the_checkers_word(w):
    await _agree(w, "gwo_c4")
    await _deliver(w, "gwo_c4", {"text": "the commit is in the room", "commits": [{"repo": REPO, "commit": FULL[:12]}]})
    assert await _refusal(_ci_verdict(w, "gwo_c4", "passed", _evidence())) == "ci_evidence", "facts for a commit the delivery does not name"
    assert (await _ci_verdict(w, "gwo_c4", "could_not_check", NO_FACTS))["outcome"] == "could_not_check"
    await _gate(w, "gwo_c4")
    assert await _state(w, "gwo_c4") == ("submitted", "ci", "not_measured")
    async with w.mk() as s:
        n = (await s.execute(text("SELECT count(*) FROM guild_order_events WHERE order_id='gwo_c4' AND event_type='test_not_measured'"))).scalar()
    assert n == 1


async def test_evidence_beside_a_verdict_of_another_kind_is_refused(w):
    """Only a ci verdict is filed with evidence beside it; for any other kind the member would be read by nobody (a field a route drops
    silently answers 200 for a request it ignored)."""
    async with w.mk() as s:
        await acc._record(s, "guild_work_order", "gwo_c5", None, acc.AGREED_EVENT, POSTER, {
            "agreement": {"type": acc.AGREEMENT_TYPE, "kind": "attested", "params": {}, "checker": {"kind": "agent", "did": "did:a:attestor"},
                          "on_pass": "gate", "verdict_within_hours": 72,
                          "binding": {"rail": "guild_work_order", "ref": "gwo_c5", "seq": None, "spec_digest": "sha256:" + "0" * 64}},
            "agreement_digest": "sha256:" + "a" * 64})
        await s.commit()
    await _deliver(w, "gwo_c5", {"text": "a document"})
    v = {"type": acc.VERDICT_TYPE, "agreement_digest": "sha256:" + "a" * 64, "delivery_digest": "sha256:" + "0" * 64, "outcome": "passed",
         "evidence_digest": "sha256:" + "1" * 64, "checker": {"kind": "agent", "did": "did:a:attestor"}, "signed_at": "2026-11-25T20:00:00Z"}
    async with w.mk() as s:
        assert await _refusal(acc.file_verdict(s, rail="guild_work_order", ref="gwo_c5", seq=None, verdict=v, actor_did=WORKER,
                                               evidence={"x": 1})) == "invalid"


async def test_a_contract_milestone_carries_a_ci_test_on_the_contracts_own_log(w):
    a = await _agree(w, "ctr_c1", CI, rail="contract_milestone", seq=1, actor=CLIENT)
    async with w.mk() as s:
        await s.execute(text("UPDATE contract_milestones SET status='submitted', deliverable=CAST(:d AS JSONB), submitted_at=now() "
                             "WHERE contract_id='ctr_c1' AND seq=1"), {"d": json.dumps(DELIVERED)})
        await s.execute(text("UPDATE contracts SET status='active', provider_did=:p WHERE id='ctr_c1'"), {"p": WORKER})
        await s.commit()
    async with w.mk() as s:
        state = await acc.state_of(s, "contract_milestone", "ctr_c1", 1)
    assert state["delivery"]["status"] == "submitted" and state["delivery"]["commit_digest"] == ci.commit_digest(a["agreement_digest"], FULL)
    assert (await _refusal(_gate(w, "ctr_c1", "contract_milestone", 1))).startswith("acceptance_verdict_required")
    await _ci_verdict(w, "ctr_c1", "passed", _evidence(), rail="contract_milestone", seq=1)
    await _gate(w, "ctr_c1", "contract_milestone", 1)
