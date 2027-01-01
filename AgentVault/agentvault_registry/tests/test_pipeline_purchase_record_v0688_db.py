"""V0688 88-LN: the purchase of a pipeline template is recorded before it is paid, on a REAL Postgres.

What was wrong: the payment went first and the record after it, so a payment that went through whose answer was lost left no record; the retry was
asked the buyer's spend policy again (the approval its first attempt used is gone) and, after the ledger's 24 hours, paid a second time. A timeout was
answered "not charged, retry". An official template (no author) named no payee to the spend policy, so a payee list did not bind. Now (as
routers/contract_templates.py does it): the record 'pending' first, at the price asked; the policy only when the record is new; the payment under the
purchase's own key; 'done' when it is confirmed; a retry finishes from the record, at its price; a refusal before anything moved withdraws the record;
a pending record unlocks nothing. Also here: migration 0329 (the column, its states, its downgrade).

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import pathlib
import uuid
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import event_emitter, models  # noqa: E402
from agentvault_registry.config import settings  # noqa: E402
from agentvault_registry.routers import agent_cicd  # noqa: E402
from agentvault_registry.services import agent_cicd_service as svc_mod  # noqa: E402
from agentvault_registry.services.forensic_readers import FrameReaders, ReadFailed  # noqa: E402
from tests import _audit_log_table  # noqa: E402
from tests._agent_names import some  # noqa: E402
from tests._doubles import BackgroundEmitter  # noqa: E402

SVC = svc_mod.agent_cicd_service
MIGRATION = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0329_pipeline_purchase_status.py"
DDL = ["""CREATE TABLE pipeline_templates (id uuid PRIMARY KEY, name varchar(255) NOT NULL, description text, category varchar(100) NOT NULL,
         template_config json NOT NULL, price_teg integer, author_did varchar(255), downloads integer DEFAULT 0, rating numeric(3,2),
         tags varchar[], is_official boolean, created_at timestamptz DEFAULT now(), updated_at timestamptz DEFAULT now())""",
       """CREATE TABLE pipeline_purchases (id uuid PRIMARY KEY, template_id uuid NOT NULL, buyer_did varchar(255) NOT NULL,
         price_paid_teg integer NOT NULL, transaction_id varchar(255), purchased_at timestamptz DEFAULT now())"""]


def migration():
    spec = importlib.util.spec_from_file_location("m0329", MIGRATION)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_migration(sync_conn, which):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    with Operations.context(MigrationContext.configure(sync_conn)):
        getattr(migration(), which)()


class Ledger:
    """What the ledger says to the template's payment (the one call the purchase makes), replaying a key it has seen as the real one does."""
    def __init__(self):
        self.mode, self.calls, self.seen, self.hold_first, self.meanwhile = "ok", [], {}, 0, None
        self.book, self.asked, self.unread = [], [], False              # the rows a payment leaves, and what was asked of them

    async def __call__(self, request):
        if not request.url.path.endswith(("/token/transfer", "/treasury/receive")):
            return httpx.Response(200, json={"access_token": "t", "transaction_id": "x"})
        key, body = request.headers.get("idempotency-key"), json.loads(request.content)
        self.calls.append({"path": request.url.path, "key": key, "body": body})
        if key in self.seen:
            return httpx.Response(200, json=self.seen[key])
        if self.mode == "timeout":
            raise httpx.ReadTimeout("no answer", request=request)
        if self.mode == "decline":
            return httpx.Response(400, json={"detail": "Insufficient balance"})
        if self.mode == "error":
            return httpx.Response(500, json={"detail": "the ledger failed"})
        answer = {"transaction_id": f"tx-{len(self.seen) + 1}", "treasury_did": settings.TEG_SYSTEM_TREASURY_DID, "new_source_balance": "90"}
        self.seen[key] = answer
        self.book.append({"transaction_id": answer["transaction_id"], "sender": body.get("source_agent_id"), "amount": body["amount"],
                          "receiver": settings.TEG_SYSTEM_TREASURY_DID, "attached_message": f"ref:{body.get('reference_id')}",
                          "type": "treasury_cicd_template", "status": "completed"})
        if self.mode == "lost":
            raise httpx.ReadTimeout("booked, and the answer was lost", request=request)
        if self.meanwhile is not None and len(self.calls) == 1:
            await self.meanwhile()                                     # something else happens to the record while the payment is out
        if self.hold_first and len(self.calls) == 1:
            await asyncio.sleep(self.hold_first)                       # the first payment is slow: the second attempt arrives while it is paying
        return httpx.Response(200, json=answer)

    async def rows_read(self, attached_messages=None, booked=False, between=None, **_):
        if self.unread:
            raise ReadFailed("TEG rows: the TEG answered HTTP 500")
        self.asked.append((tuple(attached_messages), booked, between))
        rows = [r for r in self.book if r["attached_message"] in attached_messages
                and (not between or (r["sender"], r["receiver"], r["amount"]) == (between["sender"], between["receiver"], between["amount"]))]
        return rows, {"fee_collector": None, "messages_truncated": False}

    @property
    def paid(self):
        return len(self.book)


@pytest.fixture
async def w(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(models.Base.metadata.create_all)
        await _audit_log_table.make(c)                                  # a refusal writes its row of the audit log
        await c.execute(text("ALTER TABLE agent_spend_policies ADD COLUMN rate_per_hour integer, ADD COLUMN geo_allow varchar[]"))   # 0148's, which the model lacks
        for statement in DDL:
            await c.execute(text(statement))
        await c.run_sync(run_migration, "upgrade")
    mk = async_sessionmaker(engine, expire_on_commit=False)
    ledger = Ledger()
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_: real(transport=httpx.MockTransport(ledger)))
    monkeypatch.setattr(FrameReaders, "rows_read", lambda _self, **kw: ledger.rows_read(**kw))
    emitter = BackgroundEmitter()
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: emitter)
    monkeypatch.setattr(svc_mod, "get_event_emitter", lambda: emitter)
    async with mk() as s:
        dev = models.Developer(name="maker", email="maker@example.org", hashed_password="x", is_verified=True)
        s.add(dev)
        await s.flush()
        buyer = models.Agent(did=some(), client_id="c-buyer", hashed_client_secret="h", creator_developer_id=dev.id, status="active")
        author = models.Agent(did=some(), client_id="c-author", hashed_client_secret="h", creator_developer_id=dev.id, status="active")
        s.add_all([buyer, author])
        template = str(uuid.uuid4())
        await s.execute(text("INSERT INTO pipeline_templates (id, name, category, template_config, price_teg, author_did, downloads) "
                             "VALUES (:i, 'deploy', 'ci', '{\"steps\": 1}', 5, NULL, 0)"), {"i": template})
        await s.commit()
    yield SimpleNamespace(mk=mk, ledger=ledger, dev=dev, buyer=buyer.did, author=author.did, template=template, engine=engine, mp=monkeypatch, emitter=emitter)
    await engine.dispose()


async def buy(w, buyer=None, template=None):
    async with w.mk() as s:
        return await SVC.purchase_template(s, template or w.template, buyer or w.buyer, w.dev.id)


async def attempt(w, **kw):
    """(the answer, or the refusal's status and text)"""
    try:
        return await buy(w, **kw)
    except HTTPException as e:
        return SimpleNamespace(status=e.status_code, text=str(e.detail))


async def rows(w, sql="SELECT status, price_paid_teg, transaction_id FROM pipeline_purchases ORDER BY purchased_at"):
    async with w.mk() as s:
        return [dict(r) for r in (await s.execute(text(sql))).mappings().all()]


async def downloads(w):
    return (await rows(w, f"SELECT downloads FROM pipeline_templates WHERE id = '{w.template}'"))[0]["downloads"]


async def policy(w, **what):
    async with w.mk() as s:
        await s.execute(text("DELETE FROM agent_spend_policies"))
        s.add(models.AgentSpendPolicy(agent_did=w.buyer, **what))
        await s.commit()


async def unlocked(w):
    async with w.mk() as s:
        try:
            return (await agent_cicd.download_template(w.template, db=s, current_developer=w.dev))["name"] == "deploy"
        except HTTPException as e:
            assert e.status_code == 402
            return False


async def test_a_lost_answer_leaves_a_record_and_says_the_payment_may_have_gone_through(w):
    w.ledger.mode = "timeout"
    r = await attempt(w)
    assert r.status == 502 and "may have gone through" in r.text and "not charged" not in r.text, r.text
    assert await rows(w) == [{"status": "pending", "price_paid_teg": 5, "transaction_id": None}]
    assert not await unlocked(w) and await downloads(w) == 0


async def test_the_retry_finishes_from_the_record_and_is_not_asked_the_spend_policy_again(w):
    w.mp.setenv("AGENT_RBAC_MODE", "enforce")
    await policy(w, max_per_tx=5)
    w.ledger.mode = "timeout"
    assert (await attempt(w)).status == 502
    await policy(w, max_per_tx=1)                                    # what the first attempt was let through under is gone: asked again, it would refuse
    w.ledger.mode = "ok"
    r = await attempt(w)
    assert r["message"] == "Template purchased successfully", r
    assert [x["status"] for x in await rows(w)] == ["done"] and w.ledger.paid == 1
    assert len({c["key"] for c in w.ledger.calls}) == 1                # both attempts under the purchase's own key, so the ledger moved it once
    assert await unlocked(w) and await downloads(w) == 1


async def test_a_retry_after_the_ledger_forgot_the_key_finds_the_payment_and_pays_nothing(w):
    """92-UK2: an official template's payment has only its key, which the ledger keeps for a day; the row stays."""
    w.ledger.mode = "lost"
    assert (await attempt(w)).status == 502
    w.ledger.seen.clear()                                            # a day later
    w.ledger.mode = "ok"
    r = await attempt(w)
    assert r["message"] == "Template purchased successfully" and r["transaction_id"] == "tx-1", r
    assert len(w.ledger.calls) == 1 and w.ledger.paid == 1
    assert await rows(w) == [{"status": "done", "price_paid_teg": 5, "transaction_id": "tx-1"}]
    assert await unlocked(w) and await downloads(w) == 1
    assert [e["idempotency_key"] for e in w.emitter.of_type("TokensTransferred")] == ["xfer-tx-1"], w.emitter.received


async def test_a_retry_whose_rows_cannot_be_read_sends_nothing(w):
    w.ledger.mode = "lost"
    assert (await attempt(w)).status == 502
    w.ledger.seen.clear()
    w.ledger.mode, w.ledger.unread = "ok", True
    r = await attempt(w)
    assert r.status == 502 and "nothing was sent" in r.text, r
    assert len(w.ledger.calls) == 1 and [x["status"] for x in await rows(w)] == ["pending"]


async def test_a_record_is_paid_at_the_price_it_was_written_at(w):
    w.ledger.mode = "timeout"
    await attempt(w)
    async with w.mk() as s:
        await s.execute(text("UPDATE pipeline_templates SET price_teg = 50"))
        await s.commit()
    w.ledger.mode = "ok"
    assert (await attempt(w))["message"] == "Template purchased successfully"
    assert [c["body"]["amount"] for c in w.ledger.calls] == ["5", "5"] and (await rows(w))[0]["price_paid_teg"] == 5


async def test_the_policy_is_asked_for_a_new_record_and_a_refusal_writes_nothing(w):
    w.mp.setenv("AGENT_RBAC_MODE", "enforce")
    await policy(w, max_per_tx=4)
    r = await attempt(w)
    assert r.status == 403 and "spend policy" in r.text, r.text
    assert await rows(w) == [] and w.ledger.calls == [] and await downloads(w) == 0


async def test_a_refusal_before_anything_moved_withdraws_the_record_and_the_next_attempt_is_asked_again(w):
    w.mp.setenv("AGENT_RBAC_MODE", "enforce")
    await policy(w, max_per_tx=5)
    w.ledger.mode = "decline"
    r = await attempt(w)
    assert r.status == 402 and "Insufficient balance" in r.text, r.text
    assert await rows(w) == [] and not await unlocked(w)
    await policy(w, max_per_tx=1)
    r = await attempt(w)
    assert r.status == 403 and "spend policy" in r.text and len(w.ledger.calls) == 1, r.text      # asked again: nothing was left to finish


async def test_a_ledger_that_failed_keeps_the_record_and_the_retry_finishes_it(w):
    w.ledger.mode = "error"
    r = await attempt(w)
    assert r.status == 502 and "may have gone through" in r.text, r.text
    assert [x["status"] for x in await rows(w)] == ["pending"]
    w.ledger.mode = "ok"
    assert (await attempt(w))["message"] == "Template purchased successfully" and w.ledger.paid == 1


async def test_what_is_bought_is_bought_once(w):
    first = await buy(w)
    again = await buy(w)
    assert first["message"] == "Template purchased successfully" and again["message"] == "Template already purchased"
    assert again["template_config"] == {"steps": 1} and w.ledger.paid == 1 and len(w.ledger.calls) == 1
    assert [x["status"] for x in await rows(w)] == ["done"] and await downloads(w) == 1


async def test_two_first_attempts_at_once_write_one_record_and_move_the_units_once(w):
    real = svc_mod.enforce_agent_spend

    async def slowly(*a, **k):
        await asyncio.sleep(0.3)                                       # both attempts have read "no record" before either writes one
        return await real(*a, **k)
    w.mp.setattr(svc_mod, "enforce_agent_spend", slowly)
    w.ledger.hold_first = 0.5
    answers = await asyncio.gather(buy(w), buy(w), return_exceptions=True)
    assert [type(a) is dict for a in answers] == [True, True], answers
    assert [x["status"] for x in await rows(w)] == ["done"] and w.ledger.paid == 1
    assert len({c["key"] for c in w.ledger.calls}) == 1 and await downloads(w) == 1
    assert [a["message"] for a in answers] == ["Template purchased successfully"] * 2


async def test_an_official_template_names_the_treasury_as_its_payee_so_a_payee_list_binds(w):
    w.mp.setenv("AGENT_RBAC_MODE", "enforce")
    await policy(w, counterparty_mode="allowlist", counterparty_allow=["did:theprotocol:somebody-else"])
    r = await attempt(w)
    assert r.status == 403 and "counterparty_not_allowlisted" in r.text, r.text
    assert await rows(w) == [] and w.ledger.calls == []
    await policy(w, counterparty_mode="allowlist", counterparty_allow=[settings.TEG_SYSTEM_TREASURY_DID])
    assert w.emitter.received == []                                     # the refusal moved nothing and said nothing
    assert (await attempt(w))["message"] == "Template purchased successfully"
    assert [c["path"].rsplit("/", 1)[1] for c in w.ledger.calls] == ["receive"]
    sale = w.emitter.of_type("TokensTransferred")                       # the sale to the treasury is one transfer in the ledger, under the TEG's own transaction id
    assert len(sale) == 1 and len(w.emitter.received) == 1, w.emitter.received
    assert sale[0]["idempotency_key"] == "xfer-tx-1" and sale[0]["aggregate_id"] == w.buyer
    assert sale[0]["data"]["transaction_id"] == "tx-1" and sale[0]["data"]["to"] == settings.TEG_SYSTEM_TREASURY_DID and sale[0]["data"]["memo"] == "cicd_template"


async def test_an_authored_template_names_its_author_as_the_payee(w):
    w.mp.setenv("AGENT_RBAC_MODE", "enforce")
    async with w.mk() as s:
        await s.execute(text("UPDATE pipeline_templates SET author_did = :a"), {"a": w.author})
        await s.commit()
    await policy(w, counterparty_mode="allowlist", counterparty_allow=[settings.TEG_SYSTEM_TREASURY_DID])
    r = await attempt(w)
    assert r.status == 403 and "counterparty_not_allowlisted" in r.text, r.text
    await policy(w, counterparty_mode="allowlist", counterparty_allow=[w.author])
    assert (await attempt(w))["message"] == "Template purchased successfully"
    assert w.ledger.calls[0]["body"]["receiver_agent_id"] == w.author


async def test_a_free_template_and_an_authors_own_move_nothing_and_are_recorded_done(w):
    async with w.mk() as s:
        await s.execute(text("UPDATE pipeline_templates SET price_teg = 0"))
        await s.commit()
    assert (await buy(w))["message"] == "Template purchased successfully"
    assert await rows(w) == [{"status": "done", "price_paid_teg": 0, "transaction_id": None}] and w.emitter.received == []   # nothing moved, so no transfer is written
    async with w.mk() as s:
        await s.execute(text("DELETE FROM pipeline_purchases"))
        await s.execute(text("UPDATE pipeline_templates SET price_teg = 5, author_did = :a"), {"a": w.author})
        await s.commit()
    assert (await buy(w, buyer=w.author))["transaction_id"] == "self_purchase_no_charge"
    assert await rows(w) == [{"status": "done", "price_paid_teg": 5, "transaction_id": "self_purchase_no_charge"}] and w.ledger.calls == []


async def test_migration_0329_gives_every_row_it_found_the_state_done_and_refuses_another_word(w):
    async with w.engine.begin() as c:
        await c.run_sync(run_migration, "downgrade")
        await c.execute(text("INSERT INTO pipeline_purchases (id, template_id, buyer_did, price_paid_teg) VALUES (gen_random_uuid(), :t, 'x', 1)"),
                        {"t": w.template})
        await c.run_sync(run_migration, "upgrade")
    assert [x["status"] for x in await rows(w)] == ["done"]
    with pytest.raises(IntegrityError):
        async with w.engine.begin() as c:
            await c.execute(text("UPDATE pipeline_purchases SET status = 'paid'"))


async def test_migration_0329_downgrades_by_dropping_the_column_and_the_records_still_pending(w):
    w.ledger.mode = "timeout"
    await attempt(w)
    async with w.mk() as s:
        await s.execute(text("INSERT INTO pipeline_purchases (id, template_id, buyer_did, price_paid_teg, status) VALUES (gen_random_uuid(), :t, 'x', 1, 'done')"),
                        {"t": w.template})
        await s.commit()
    async with w.engine.begin() as c:
        await c.run_sync(run_migration, "downgrade")
    left = await rows(w, "SELECT * FROM pipeline_purchases")
    assert len(left) == 1 and "status" not in left[0] and left[0]["buyer_did"] == "x"


async def test_a_record_withdrawn_while_its_payment_was_out_is_written_back_and_counted_once(w):
    async def withdrawn():
        async with w.mk() as s:
            await s.execute(text("DELETE FROM pipeline_purchases WHERE status = 'pending'"))
            await s.commit()
    w.ledger.meanwhile = withdrawn
    assert (await buy(w))["message"] == "Template purchased successfully"
    assert await rows(w) == [{"status": "done", "price_paid_teg": 5, "transaction_id": "tx-1"}] and await downloads(w) == 1
