"""V0686 86-MR: a contract made from a Guild order shows the order, and the order alone settles the escrow
(services/contract_settlement.refuse_mirrored), on a REAL PostgreSQL through the routes' own functions.

  - every act on such a contract (the v2 routes, the older ones, the relay from the worker's own registry, an administrator's resolve, a
    ruling for a side on a record about it) answers 409 naming the order, and leaves the contract, its milestone, its events and its dispute
    records as they were; the order is then settled its own way, once; who is no party is answered as before;
  - a dismissal closes a record about it and changes nothing else;
  - the sweeps and the hold's worker pass it over, and still act on a contract beside it that holds its own escrow;
  - the contract goes on following its order;
  - a contract with its own escrow (direct, from the older create, from a template, from an engage) is paid, refunded and split as before,
    and so is one whose provider acts from another registry.

The escrow's legs and the cross-registry transfer are recorded, not run. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import json
import os
import uuid
from decimal import Decimal

import httpx
import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402
from starlette.requests import Request  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import contract_reaper as reaper  # noqa: E402
from agentvault_registry.routers import admin, contract_federation as fed, contracts as older, contracts_v2 as v2, guild  # noqa: E402
from agentvault_registry.routers import quantum_acceptance  # noqa: E402
from agentvault_registry.services import acceptance, contract_settlement as cs, dispute_settlement, escrow, funds_hold  # noqa: E402
from agentvault_registry.services import contract_xframe as xf, guild_contract_mirror as mirror  # noqa: E402

POSTER, WORKER, AUTHOR = "did:theprotocol:here:poster", "did:theprotocol:here:worker", "did:theprotocol:here:author"
REMOTE = "did:theprotocol:there:worker"                     # a worker whose home is another registry
THERE, THERE_SPIFFE = "there", "spiffe://there.example/registry/there"
FULL = Decimal(100)

# what the migrations add and the models do not declare (0129's default, 0130, 0136)
DDL = (
    "ALTER TABLE contract_milestones ALTER COLUMN status SET DEFAULT 'pending'",
    "ALTER TABLE guild_work_orders ADD COLUMN IF NOT EXISTS contract_id VARCHAR(40) REFERENCES contracts(id)",
    """CREATE TABLE IF NOT EXISTS contract_replicas (cid VARCHAR(80) PRIMARY KEY, home_registry VARCHAR(300) NOT NULL, client_did VARCHAR(120),
       provider_did VARCHAR(120), title VARCHAR(200), currency VARCHAR(12), total_amount NUMERIC(30,10), status VARCHAR(20) NOT NULL,
       seq INTEGER NOT NULL DEFAULT 0, digest VARCHAR(64) NOT NULL, signature TEXT, payload JSONB NOT NULL DEFAULT '{}'::jsonb,
       stale BOOLEAN NOT NULL DEFAULT false, last_synced_at TIMESTAMPTZ NOT NULL DEFAULT now(), created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
       updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""",
    "CREATE TABLE mirrored_contract_v0686 (built BOOLEAN)",   # this file's own mark: the schema below is the one it built
)


async def _build(c) -> None:
    await c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
    await c.execute(text("CREATE SCHEMA public"))
    await c.run_sync(models.Base.metadata.create_all)
    for statement in DDL:
        await c.execute(text(statement))


async def _people(maker) -> None:
    async with maker() as db:
        for i, name in ((1, "poster"), (2, "worker"), (3, "admin")):
            db.add(models.Developer(id=i, name=name, email=f"{name}@example.org", hashed_password="x", handle=name, is_verified=True,
                                    is_admin=name == "admin"))
        await db.flush()
        for did, dev in ((POSTER, 1), (WORKER, 2), (AUTHOR, 2)):
            db.add(models.Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:12]}", hashed_client_secret="x", creator_developer_id=dev, status="active",
                                liquid_balance=Decimal(0), staked_balance=Decimal(0)))
        db.add(models.PeerRegistry(name=THERE, base_url="https://there.example", trust_domain="there.example", status="ACTIVE",
                                   owner_developer_id=1, admin_contact_email="ops@there.example", discovery_auth_info={}))
        db.add(models.ContractTemplate(id="ctpl_one", slug="one", title="One", owner_agent_did=AUTHOR, royalty_bps=500))
        await db.flush()
        db.add(models.ContractTemplateVersion(id="ctpv_one", template_id="ctpl_one", version=1, content_hash="0" * 64))
        await db.commit()


@pytest.fixture
async def mk(monkeypatch):
    engine = create_async_engine(URL)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as c:
        built = (await c.execute(text("SELECT to_regclass('public.mirrored_contract_v0686')"))).scalar()
        if built:
            await c.execute(text("TRUNCATE guild_work_orders, contracts, disputes RESTART IDENTITY CASCADE"))
        else:
            await _build(c)
    if not built:
        await _people(maker)
    for name in ("GUILD_MINTS_CONTRACTS", "CONTRACTS_V2_ENABLED", "GUILD_ENABLED"):
        monkeypatch.setenv(name, "true")
    monkeypatch.setattr(xf, "mode", lambda: "enforce")
    monkeypatch.setattr(reaper, "_STUCK_FROM", ("", -1))
    yield maker
    await engine.dispose()


class Money:
    """The money legs, recorded: what left the escrow, what came back to it, what a cross-registry transfer carried."""

    def __init__(self):
        self.out, self.back, self.sent = [], [], []

    def none(self) -> bool:
        return not (self.out or self.back or self.sent)

    def total(self) -> Decimal:
        return sum((amount for _did, amount, _ref in self.out), Decimal(0)) - sum((amount for _did, amount, _ref in self.back), Decimal(0))

    def paid(self) -> dict:
        got: dict = {}
        for did, amount, _ref in self.out:
            got[did] = got.get(did, Decimal(0)) + amount
        return got


@pytest.fixture
def money(monkeypatch):
    m = Money()

    async def payout(db, did, amount, ref, *, reason):
        m.out.append((did, Decimal(str(amount)), ref))
        return {"status": "ok"}

    async def deposit(did, amount, ref, **kw):
        m.back.append((did, Decimal(str(amount)), ref))
        return {"status": "ok"}

    async def moved_under(db, refs):
        """What the ledger's rows say about these references: the legs recorded here."""
        return {ref: amount for _did, amount, ref in m.out + m.back if ref in set(refs)}

    class Transfers:
        """The client's own cross-registry transfer, answered as completed; any other address is not there."""

        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, **kw):
            if not str(url).endswith("/teg/cross-registry-transfer"):
                raise httpx.ConnectError("not in this test")
            body = kw.get("json") or json.loads(kw["content"])
            headers = {k.lower(): v for k, v in kw["headers"].items()}
            m.sent.append((body["receiver_did"], Decimal(body["amount"]), headers["idempotency-key"]))
            return httpx.Response(200, json={"status": "completed", "transaction_id": f"t-{len(m.sent)}"}, request=httpx.Request("POST", str(url)))

    async def nothing(*a, **kw):
        return None

    from agentvault_registry.background_tasks import push_notify
    monkeypatch.setattr(escrow, "escrow_payout", payout)
    monkeypatch.setattr(escrow, "escrow_deposit", deposit)
    monkeypatch.setattr(escrow, "moved_under", moved_under)
    monkeypatch.setattr(httpx, "AsyncClient", Transfers)
    monkeypatch.setattr(push_notify, "notify_agent_owners", nothing)
    for where, names in ((cs, ("emit", "webhook")), (guild, ("_emit", "_guild_webhook", "_ship_guild_notice")), (older, ("_fire_contract_webhook",))):
        for name in names:
            monkeypatch.setattr(where, name, lambda *a, **kw: None)
    monkeypatch.setattr(older, "_emit_legacy", nothing)
    monkeypatch.setattr(guild, "_ship_work_credential", nothing)
    return m


def _request() -> Request:
    return Request({"type": "http", "method": "POST", "path": "/", "query_string": b"", "client": ("127.0.0.1", 1),
                    "headers": [(b"authorization", b"Bearer the-callers-own")]})


async def _agent(db, did):
    return (await db.execute(select(models.Agent).where(models.Agent.did == did))).scalar_one()


async def _order(mk, status, *, remote=False, days_late=None) -> tuple:
    """A Guild order of 100 in this status and the contract that shows it, made by the mirror itself."""
    oid = "gwo_" + uuid.uuid4().hex[:24]
    async with mk() as db:
        await db.execute(text(
            "INSERT INTO guild_work_orders (id, poster_did, worker_did, worker_home_registry, title, spec, bounty, currency, fee_bps, status, "
            "escrow_ref, deadline, created_at, awarded_at) VALUES (:i, :p, :w, :h, 'job', 'spec', 100, 'ECU', 0, :s, :r, "
            "now() - make_interval(days => CAST(:late AS INTEGER)), now(), now())"),
            {"i": oid, "p": POSTER, "w": REMOTE if remote else WORKER, "h": THERE if remote else None, "s": status, "r": f"guildref:{oid}:hold",
             "late": days_late})
        await db.commit()
        await mirror.sync_from_order(db, oid)
        cid = (await db.execute(text("SELECT contract_id FROM guild_work_orders WHERE id = :i"), {"i": oid})).scalar()
        c = await cs.load_contract(db, cid)
        assert c["origin_surface"] == "guild" and c["origin_ref"] == oid and c["counterparty_home_registry"] == (THERE if remote else None)
    return oid, cid


async def _contract(mk, status="in_progress", milestone="submitted", *, origin="direct", remote=False, days_late=None) -> str:
    """A contract of 100 in one milestone that holds its own escrow."""
    cid = "ctr_" + uuid.uuid4().hex[:24]
    async with mk() as db:
        await db.execute(text(
            "INSERT INTO contracts (id, contract_type, origin_surface, client_did, provider_did, counterparty_home_registry, title, currency, "
            "total_amount, fee_bps, status, escrow_ref, deadline, template_version_id, template_royalty_bps, created_at, agreed_at, updated_at) "
            "VALUES (:i, 'work_order', :o, :c, :p, :h, 'work', 'ECU', 100, 0, :s, :r, now() - make_interval(days => CAST(:late AS INTEGER)), "
            ":tv, :tb, now(), now(), now())"),
            {"i": cid, "o": origin, "c": POSTER, "p": REMOTE if remote else WORKER, "h": THERE if remote else None, "s": status,
             "r": f"ctrref:{cid}:hold", "late": days_late, "tv": "ctpv_one" if origin == "template" else None,
             "tb": 500 if origin == "template" else None})
        await db.execute(text("INSERT INTO contract_milestones (id, contract_id, seq, title, amount, status) VALUES (:i, :c, 1, 'all of it', 100, :s)"),
                         {"i": "ctm_" + uuid.uuid4().hex[:24], "c": cid, "s": milestone})
        await db.commit()
    return cid


async def _record(mk, cid, *, ruling=None) -> int:
    """A dispute record about the contract, open or already ruled."""
    async with mk() as db:
        d = models.Dispute(status="CLOSED" if ruling else "OPEN", ruling=ruling, complainant_did=POSTER, defendant_did=WORKER, evidence=[],
                           contract_ref=cid, reason="filed_by_party", filed_by="party")
        db.add(d)
        await db.commit()
        return d.id


async def _rows(mk, cid) -> dict:
    async with mk() as db:
        async def all_of(sql):
            return [dict(r) for r in (await db.execute(text(sql), {"c": cid})).mappings()]
        return {"contract": await all_of("SELECT * FROM contracts WHERE id = :c"),
                "milestones": await all_of("SELECT * FROM contract_milestones WHERE contract_id = :c ORDER BY seq"),
                "events": await all_of("SELECT * FROM contract_events WHERE contract_id = :c ORDER BY id"),
                "records": await all_of("SELECT * FROM disputes WHERE contract_ref = :c ORDER BY id")}


async def _state(mk, cid) -> tuple:
    rows = await _rows(mk, cid)
    return rows["contract"][0]["status"], rows["milestones"][0]["status"]


# ── the acts ──────────────────────────────────────────────────────────────────────────────────

async def v2_offer(db, cid, who=POSTER):
    return await v2.offer_contract(cid, request=_request(), agent=await _agent(db, who), db=db)


async def v2_accept(db, cid, who=WORKER):
    return await v2.accept_contract_v2(cid, _request(), agent=await _agent(db, who), db=db)


async def v2_submit(db, cid, who=WORKER):
    return await v2.submit_milestone(cid, 1, v2.SubmitIn(deliverable={"uri": "x"}), _request(), agent=await _agent(db, who), db=db)


async def v2_release(db, cid, who=POSTER):
    return await v2.release_milestone(cid, 1, v2.ReleaseIn(), _request(), agent=await _agent(db, who), db=db)


async def v2_reject(db, cid, who=POSTER):
    return await v2.reject_milestone(cid, 1, v2.RejectIn(reason="no"), request=_request(), agent=await _agent(db, who), db=db)


async def v2_cancel_by_poster(db, cid, who=POSTER):
    return await v2.cancel_contract_v2(cid, request=_request(), agent=await _agent(db, who), db=db)


async def v2_cancel_by_worker(db, cid):
    return await v2.cancel_contract_v2(cid, request=_request(), agent=await _agent(db, WORKER), db=db)


async def v2_resolve_by_admin(db, cid):
    return await v2.admin_resolve_contract(cid, v2.ResolveIn(provider_pct=50), dev=await db.get(models.Developer, 3), db=db)


async def older_accept(db, cid, who=WORKER):
    return await older.accept_contract(cid, older.ContractAccept(upgrader_agent_did=who), _request(), db=db, current_agent=await _agent(db, who))


async def older_submit(db, cid, who=WORKER):
    return await older.submit_contract_work(cid, older.ContractSubmit(pr_url="https://example.org/a/b/pull/1"), db=db,
                                            current_agent=await _agent(db, who))


async def older_approve(db, cid, who=POSTER):
    return await older.approve_contract_completion(cid, request=_request(), body=None, db=db, current_agent=await _agent(db, who))


async def older_failed_by_poster(db, cid, who=POSTER):
    return await older.mark_contract_failed(cid, older.ContractMarkFailed(reason="late"), db=db, current_agent=await _agent(db, who))


async def older_failed_by_worker(db, cid):
    return await older.mark_contract_failed(cid, older.ContractMarkFailed(reason="late"), db=db, current_agent=await _agent(db, WORKER))


async def older_malpractice(db, cid, who=POSTER):
    """This route takes the older number alone, which no contract of an order has; given one, the rule holds here too."""
    await db.execute(text("UPDATE contracts SET legacy_ruc_id = 7 WHERE id = :c"), {"c": cid})
    await db.commit()
    return await older.create_malpractice_dispute(older.MalpracticeDisputeCreate(contract_id=7), db=db, current_agent=await _agent(db, who))


async def _relay(db, cid, action, payload=None, *, who=REMOTE):
    return await fed.contract_command(fed.ContractCommand(cid=cid, action=action, actor_did=who, seq=1, payload=payload), peer_spiffe=THERE_SPIFFE,
                                      db=db)


async def relayed_accept(db, cid, who=REMOTE):
    return await _relay(db, cid, "offer.accept", who=who)


async def relayed_submit(db, cid, who=REMOTE):
    return await _relay(db, cid, "milestone.submit", {"seq": 1, "deliverable": {"uri": "x"}}, who=who)


async def relayed_cancel(db, cid, who=REMOTE):
    return await _relay(db, cid, "contract.cancel", who=who)


# the act, the order's status it is tried in, and whether the worker's home is another registry
ACTS = [(v2_offer, "awarded", False), (v2_accept, "awarded", False), (older_accept, "awarded", False),
        (v2_submit, "awarded", False), (v2_release, "submitted", False), (v2_reject, "submitted", False), (v2_cancel_by_poster, "awarded", False),
        (v2_cancel_by_worker, "submitted", False), (v2_resolve_by_admin, "disputed", False), (older_submit, "awarded", False),
        (older_approve, "submitted", False), (older_approve, "settled", False), (older_failed_by_poster, "awarded", False),
        (older_failed_by_worker, "submitted", False), (older_failed_by_worker, "disputed", False), (older_malpractice, "submitted", False),
        (v2_release, "submitted", True), (older_approve, "submitted", True), (v2_cancel_by_poster, "awarded", True),
        (relayed_accept, "awarded", True), (relayed_submit, "awarded", True), (relayed_cancel, "submitted", True)]


async def _refused(mk, act, cid) -> str:
    """The act, tried: 409. The answer's sentence."""
    async with mk() as db:
        with pytest.raises(HTTPException) as e:
            await act(db, cid)
        assert e.value.status_code == 409, (e.value.status_code, e.value.detail)
    return str(e.value.detail)


async def _settle(mk, oid, status, *, remote=False) -> None:
    """The order's own way to its end, through the Guild's functions: the worker delivers, the poster verifies; a dispute is split in half."""
    async with mk() as db:
        if status == "awarded" and not remote:
            await guild.submit(oid, guild.SubmitIn(deliverable={"uri": "x"}), agent=await _agent(db, WORKER), db=db)
        elif status == "awarded":     # the delivery its own registry carries here (routers/guild.submit_federated)
            await db.execute(text("UPDATE guild_work_orders SET status = 'submitted', submitted_at = now() WHERE id = :i"), {"i": oid})
            await db.commit()
        if status == "disputed":
            o = dict((await db.execute(text("SELECT * FROM guild_work_orders WHERE id = :i"), {"i": oid})).mappings().one())
            await guild.split_disputed_order(db, o, Decimal("0.5"), actor="admin:3")
        else:
            await guild.verify(oid, guild.VerifyIn(accept=True, stars=5), _request(), agent=await _agent(db, POSTER), db=db)


@pytest.mark.parametrize("act, status, remote", ACTS, ids=[f"{a.__name__}-{s}{'-remote' if r else ''}" for a, s, r in ACTS])
async def test_an_act_on_the_contract_of_an_order_is_refused_and_the_order_settles_once(mk, money, act, status, remote):
    oid, cid = await _order(mk, status, remote=remote)
    if act is older_malpractice:      # its number is part of the fixture, not of the act
        async with mk() as db:
            await db.execute(text("UPDATE contracts SET legacy_ruc_id = 7 WHERE id = :c"), {"c": cid})
            await db.commit()
    before = await _rows(mk, cid)
    said = await _refused(mk, act, cid)
    assert f"mirrors Guild order {oid}" in said and cid in said, said
    assert await _rows(mk, cid) == before, "a refusal leaves every row as it was"
    assert money.none(), "and moves nothing"

    if status == "settled":
        return
    await _settle(mk, oid, status, remote=remote)
    assert all(ref.startswith(f"guildref:{oid}:") for _did, _amount, ref in money.out), money.out
    assert money.total() == FULL, money.out
    if remote:      # staged through the poster, whose one transfer carries it to the worker's registry
        assert money.paid() == {POSTER: FULL} and money.sent == [(REMOTE, FULL, f"guild-{oid}-xfsettle")]
    elif status == "disputed":
        assert money.paid() == {WORKER: FULL / 2, POSTER: FULL / 2} and money.sent == []
    else:
        assert money.paid() == {WORKER: FULL} and money.sent == []
    assert await _state(mk, cid) == ("completed", "released"), "the contract shows its order's end"


async def test_a_second_release_is_refused_too(mk, money):
    oid, cid = await _order(mk, "submitted", remote=True)
    for _ in range(2):
        await _refused(mk, v2_release, cid)
        async with mk() as db:
            assert await mirror.convergence_scan(db) == 0, "nothing had drifted from the order"
    assert money.none()
    await _settle(mk, oid, "submitted", remote=True)
    assert [(did, amount) for did, amount, _ref in money.out] == [(POSTER, FULL)] and money.sent == [(REMOTE, FULL, f"guild-{oid}-xfsettle")]


STRANGER, STRANGER_THERE = AUTHOR, "did:theprotocol:there:someone-else"


@pytest.mark.parametrize("act, remote", [(v2_offer, False), (v2_accept, False), (v2_submit, False), (v2_release, False), (v2_reject, False),
                                         (v2_cancel_by_poster, False), (older_accept, False), (older_submit, False), (older_approve, False),
                                         (older_failed_by_poster, False), (older_malpractice, False), (relayed_accept, True),
                                         (relayed_submit, True), (relayed_cancel, True)], ids=lambda v: getattr(v, "__name__", None))
async def test_who_is_no_party_is_answered_as_before_and_the_order_is_not_named(mk, money, act, remote):
    oid, cid = await _order(mk, "awarded", remote=remote)
    if act is older_malpractice:
        async with mk() as db:
            await db.execute(text("UPDATE contracts SET legacy_ruc_id = 7 WHERE id = :c"), {"c": cid})
            await db.commit()
    before = await _rows(mk, cid)
    async with mk() as db:
        with pytest.raises(HTTPException) as e:
            await act(db, cid, STRANGER_THERE if remote else STRANGER)
    assert e.value.status_code == (400 if act is older_accept else 403), (e.value.status_code, e.value.detail)
    assert oid not in str(e.value.detail) and "Guild" not in str(e.value.detail), e.value.detail
    assert await _rows(mk, cid) == before and money.none()


@pytest.mark.parametrize("status", ["awarded", "submitted", "disputed", "settled", "cancelled"])
async def test_no_acceptance_test_is_named_on_it(mk, money, monkeypatch, status):
    """A contract takes its test as a draft or an open offer, and one made from an order is never either: the order takes the test."""
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    monkeypatch.setattr(quantum_acceptance.qr, "check_agreement", lambda _agreement: [])
    monkeypatch.setattr(quantum_acceptance.qr, "pinned_keys", lambda _agreement: {})
    _oid, cid = await _order(mk, status)
    before = await _rows(mk, cid)
    async with mk() as db:
        with pytest.raises(acceptance.AcceptanceRefusal) as e:
            await acceptance.agree(db, rail="contract_milestone", ref=cid, seq=1, actor_did=POSTER, doc={})
        assert (e.value.status_code, e.value.code) == (409, "too_late")
    async with mk() as db:
        with pytest.raises(HTTPException) as q:
            body = quantum_acceptance.AgreeIn(rail="contract_milestone", ref=cid, seq=1, agreement={"template": "answer-check"})
            await quantum_acceptance.agree(body, agent=await _agent(db, POSTER), db=db)
        assert q.value.status_code == 409 and "before the provider accepts" in q.value.detail, q.value.detail
    assert await _rows(mk, cid) == before and money.none()


async def test_a_relayed_act_is_refused_in_shadow_too_and_leaves_no_trail(mk, money, monkeypatch):
    monkeypatch.setattr(xf, "mode", lambda: "shadow")
    _oid, cid = await _order(mk, "submitted", remote=True)
    before = await _rows(mk, cid)
    for act in (relayed_accept, relayed_submit, relayed_cancel):
        await _refused(mk, act, cid)
    assert await _rows(mk, cid) == before and money.none()

    own = await _contract(mk, "agreed", "pending", remote=True)      # the control: shadow records the command and applies nothing
    async with mk() as db:
        assert (await relayed_submit(db, own))["reason"] == "shadow_mode"
    assert [e["event_type"] for e in (await _rows(mk, own))["events"]] == ["xframe_command_shadow"]


# ── a ruling on a record about it ─────────────────────────────────────────────────────────────

async def _rule(db, dispute_id, ruling="IN_FAVOR_OF_DEFENDANT"):
    return await admin.update_dispute_ruling_endpoint(dispute_id, ruling=ruling, db=db, current_admin=await db.get(models.Developer, 3))


async def test_a_ruling_on_a_record_about_it_is_refused_before_it_is_written(mk, money):
    oid, cid = await _order(mk, "disputed")
    record = await _record(mk, cid)
    before = await _rows(mk, cid)
    async with mk() as db:
        money_line = (await dispute_settlement.preview(db, await db.get(models.Dispute, record), "IN_FAVOR_OF_DEFENDANT"))["money"]
    assert money_line["moves"] is False and oid in money_line["why"], money_line

    async def ruling(db, _cid):
        return await _rule(db, record)

    async def its_split(db, _cid):
        return await cs.settle_linked_contract_for_ruling(db, await db.get(models.Dispute, record), "IN_FAVOR_OF_DEFENDANT")
    assert await _refused(mk, ruling, cid) == money_line["why"], "the preview and the refusal say the same"
    assert oid in await _refused(mk, its_split, cid)
    assert await _rows(mk, cid) == before and money.none()
    assert before["records"][0]["status"] == "OPEN"

    await _settle(mk, oid, "disputed")
    assert money.total() == FULL and money.paid() == {WORKER: FULL / 2, POSTER: FULL / 2}


async def _standing(mk, *, start=None) -> list:
    """The reputation of both; `start` gives each that score first (none falls below 0, which would hide a change)."""
    async with mk() as db:
        if start is not None:
            await db.execute(text("UPDATE agents SET reputation_score = :s"), {"s": start})
            await db.commit()
        return [(await _agent(db, did)).reputation_score for did in (POSTER, WORKER)]


@pytest.mark.parametrize("status", ["disputed", "settled", "cancelled"])
async def test_a_dismissal_closes_a_record_about_it_and_changes_nothing_else(mk, money, status):
    oid, cid = await _order(mk, status)
    record = await _record(mk, cid)
    before, standing = await _rows(mk, cid), await _standing(mk, start=50)
    async with mk() as db:
        shown = await dispute_settlement.preview(db, await db.get(models.Dispute, record), "DISMISSED")
        out = await _rule(db, record, "DISMISSED")
    assert (shown["reputation"], shown["enforcement"], shown["money"]["moves"]) == ([], None, False) and oid in shown["money"]["why"]
    assert out["ruling"] == "DISMISSED" and out["status"] == "CLOSED", out
    assert out["compensation"]["applied"] is False and out["compensation"]["skipped_reason"] == shown["money"]["why"]
    after = await _rows(mk, cid)
    (closed,) = after.pop("records")
    (opened,) = before.pop("records")
    assert after == before, "the contract, its milestone and its trail are as they were"
    assert closed["status"] == "CLOSED" and closed["ruled_by"] == 3 and opened["status"] == "OPEN"
    assert closed["outcome"] == {"reputation": [], "enforcement": None, "money": shown["money"]}
    assert await _standing(mk) == standing and money.none()
    async with mk() as db:
        with pytest.raises(HTTPException) as again:
            await _rule(db, record, "DISMISSED")
    assert again.value.status_code == 409 and "already closed" in again.value.detail


@pytest.mark.parametrize("ruling, share", [("DISMISSED", 1), ("IN_FAVOR_OF_DEFENDANT", 1), ("IN_FAVOR_OF_COMPLAINANT", 0)])
async def test_a_ruling_on_the_orders_own_record_splits_the_order_and_answers_so(mk, money, ruling, share):
    """The record to rule on when the contract of an order is in dispute."""
    oid, cid = await _order(mk, "disputed")
    async with mk() as db:
        await db.execute(text("UPDATE guild_work_orders SET submitted_at = now() WHERE id = :i"), {"i": oid})
        own = models.Dispute(status="OPEN", complainant_did=POSTER, defendant_did=WORKER, evidence=[], guild_order_id=oid,
                             reason="rejected_by_poster", filed_by="party")
        db.add(own)
        await db.commit()
        record = own.id
    async with mk() as db:
        out = await _rule(db, record, ruling)
    assert (out["status"], out["ruling"], out["compensation"]["guild"]["order_status"]) == ("CLOSED", ruling, "settled")
    assert money.paid() == {WORKER if share else POSTER: FULL} and all(ref.startswith(f"guildref:{oid}:") for _did, _amount, ref in money.out)


async def test_a_dismissal_of_a_record_about_a_contract_with_its_own_escrow_is_a_ruling_as_before(mk, money):
    cid = await _contract(mk, "disputed", "rejected")
    record = await _record(mk, cid)
    await _standing(mk, start=50)
    async with mk() as db:
        out = await _rule(db, record, "DISMISSED")
    # V0691 91-CH2: a dismissal lets the contract go on: the rejected part is paid as an accept pays it
    assert out["compensation"]["contract"]["goes_on"] is True and money.total() == FULL
    assert await _standing(mk) == [47, 47], "the dismissal's own rule (services/dispute_rules)"


async def test_a_ruling_on_a_contract_with_its_own_escrow_splits_it_as_before(mk, money):
    cid = await _contract(mk, "disputed", "rejected")
    record = await _record(mk, cid)
    async with mk() as db:
        line = (await dispute_settlement.preview(db, await db.get(models.Dispute, record), "IN_FAVOR_OF_DEFENDANT"))["money"]
        out = await _rule(db, record)
    assert line["moves"] is True and Decimal(line["provider_gets"]) == FULL
    assert out["ruling"] == "IN_FAVOR_OF_DEFENDANT" and out["compensation"]["contract"]["provider_pct"] == 100
    assert money.out == [(WORKER, FULL, f"ctrref:{cid}:resolve_provider")]
    assert await _state(mk, cid) == ("completed", "cancelled")


# ── the sweeps, the hold's worker and the mirror ──────────────────────────────────────────────

async def test_the_deadline_sweep_passes_it_over_and_still_disputes_a_contract_of_its_own(mk, money):
    _oid, cid = await _order(mk, "awarded", days_late=30)
    own = await _contract(mk, "agreed", "pending", days_late=30)
    before = await _rows(mk, cid)
    async with mk() as db:
        assert await reaper._sweep_deadline_disputes(db) == 1
    assert await _rows(mk, cid) == before
    assert (await _state(mk, own))[0] == "disputed"


async def test_the_stuck_release_sweep_passes_it_over_and_still_drives_a_contract_of_its_own(mk, money):
    _oid, cid = await _order(mk, "settling")
    own = await _contract(mk, "in_progress", "releasing")
    async with mk() as db:
        for c in (cid, own):
            await db.execute(text("INSERT INTO contract_events (contract_id, seq, event_type, actor_did, payload, created_at) "
                                  "VALUES (:c, 50, 'releasing', :a, CAST('{\"seq\": 1}' AS JSONB), now() - interval '2 days')"), {"c": c, "a": POSTER})
        await db.commit()
    before = await _rows(mk, cid)
    assert before["milestones"][0]["status"] == "releasing"
    async with mk() as db:
        assert await reaper._sweep_stuck_releasing(db) == 1
    assert await _rows(mk, cid) == before
    assert money.out == [(WORKER, FULL, f"ctrref:{own}:m1:settle")] and await _state(mk, own) == ("completed", "released")


async def test_the_holds_worker_passes_it_over_and_still_makes_a_waiting_split(mk, money, monkeypatch):
    async def none_waits(*a, **kw):
        return None
    monkeypatch.setattr(funds_hold, "still_waits", none_waits)
    _oid, cid = await _order(mk, "disputed")
    own = await _contract(mk, "disputed", "rejected")
    for c in (cid, own):
        await _record(mk, c, ruling="IN_FAVOR_OF_DEFENDANT")
    before = await _rows(mk, cid)
    tried = []
    real = cs.settle_linked_contract_for_ruling

    async def seen(db, dispute, ruling):
        tried.append(dispute.contract_ref)
        return await real(db, dispute, ruling)
    monkeypatch.setattr(cs, "settle_linked_contract_for_ruling", seen)
    async with mk() as db:
        assert await funds_hold._redrive_ruling_splits(db, {POSTER}, [POSTER]) == 1
    assert tried == [own], "the contract of an order is not tried each time the worker runs"
    assert await _rows(mk, cid) == before and money.paid() == {WORKER: FULL}


async def test_the_contract_goes_on_following_its_order(mk, money):
    oid, cid = await _order(mk, "awarded")
    assert await _state(mk, cid) == ("agreed", "pending")
    async with mk() as db:      # 90-HA: a delivery reaches the contract with the hand-in itself, so the reaper's next sweep finds nothing to do
        await guild.submit(oid, guild.SubmitIn(deliverable={"uri": "x"}), agent=await _agent(db, WORKER), db=db)
        assert await reaper._sweep_guild_convergence(db) == 0
    assert await _state(mk, cid) == ("in_progress", "submitted")
    async with mk() as db:      # and one that drifted is brought back by it
        await db.execute(text("UPDATE contracts SET status = 'cancelled' WHERE id = :c"), {"c": cid})
        await db.commit()
        assert await reaper._sweep_guild_convergence(db) == 1
    assert await _state(mk, cid) == ("in_progress", "submitted")
    async with mk() as db:
        await guild.verify(oid, guild.VerifyIn(accept=False, feedback="not yet"), _request(), agent=await _agent(db, POSTER), db=db)
    assert await _state(mk, cid) == ("disputed", "rejected") and money.none()


# ── a contract with its own escrow, as before ─────────────────────────────────────────────────

@pytest.mark.parametrize("origin", ["direct", "api", "template", "discovery", "legacy"])
async def test_a_contract_with_its_own_escrow_is_paid_refunded_and_split_as_before(mk, money, origin):
    """direct: POST /contracts/v2; api: the older create; template: a template's version, whose author takes 5 %; discovery: an engage."""
    released = {WORKER: Decimal(95), AUTHOR: Decimal(5)} if origin == "template" else {WORKER: FULL}
    for act, at, pays, leaves in (
            (v2_release, ("in_progress", "submitted"), released, ("completed", "released")),
            (older_approve, ("in_progress", "submitted"), released, ("completed", "released")),
            (v2_cancel_by_poster, ("agreed", "pending"), {POSTER: FULL}, ("cancelled", "cancelled")),
            (v2_cancel_by_worker, ("in_progress", "submitted"), {POSTER: FULL}, ("cancelled", "cancelled")),
            (older_failed_by_poster, ("agreed", "pending"), {POSTER: FULL}, ("cancelled", "cancelled")),
            (v2_resolve_by_admin, ("disputed", "rejected"), {WORKER: FULL / 2, POSTER: FULL / 2}, ("completed", "cancelled")),
            (v2_submit, ("agreed", "pending"), {}, ("in_progress", "submitted")),
            (older_submit, ("agreed", "pending"), {}, ("in_progress", "submitted"))):
        cid = await _contract(mk, *at, origin=origin)
        money.out.clear()
        async with mk() as db:
            await act(db, cid)
        assert money.paid() == pays, (act.__name__, money.out)
        assert all(ref.startswith(f"ctrref:{cid}:") for _did, _amount, ref in money.out)
        assert await _state(mk, cid) == leaves, act.__name__
    assert money.back == [] and money.sent == []


async def test_a_rejected_delivery_and_an_older_grievance_still_open_a_record(mk, money):
    for act, at in ((v2_reject, ("in_progress", "submitted")), (older_malpractice, ("agreed", "pending"))):
        cid = await _contract(mk, *at)
        async with mk() as db:
            await act(db, cid)
            await db.execute(text("UPDATE contracts SET legacy_ruc_id = NULL WHERE id = :c"), {"c": cid})
            await db.commit()
        assert (await _state(mk, cid))[0] == "disputed" and len((await _rows(mk, cid))["records"]) == 1, act.__name__
    assert money.none()


async def test_a_provider_on_another_registry_still_acts_and_is_paid_once(mk, money):
    cid = await _contract(mk, "agreed", "pending", remote=True)
    async with mk() as db:
        assert (await relayed_submit(db, cid))["applied"] is True
    assert await _state(mk, cid) == ("in_progress", "submitted")
    async with mk() as db:
        await v2_release(db, cid)
    assert [(did, amount) for did, amount, _ref in money.out] == [(POSTER, FULL)]
    [claim] = [e["seq"] for e in (await _rows(mk, cid))["events"] if e["event_type"] == "releasing"]
    assert money.sent == [(REMOTE, FULL, f"ctr-{cid}-m1-xfsettle-{claim}")]      # the key carries the number of its claim
    other = await _contract(mk, "agreed", "pending", remote=True)
    money.out.clear()
    async with mk() as db:
        assert (await relayed_cancel(db, other))["applied"] is True
    assert money.out == [(POSTER, FULL, f"ctrref:{other}:refund")]
