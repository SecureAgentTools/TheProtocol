"""V0687 87-DR: what the event store hears about a dispute, on a REAL PostgreSQL through the routes' own functions.

  - a ruling is told once, with the time it was ruled at, through each of its doors: an administrator's ruling, an administrator's split of a
    Guild order, and the ruling that opens a settlement with another registry;
  - the store's feed is public, so an event about a dispute carries ids, the parties, the ruling, codes and times, and never a text a person
    typed. The record keeps that text, for whoever may read the dispute.

The Guild order's units are recorded, not moved. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import asyncio
import json
import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from tests._doubles import StrictEmitter  # noqa: E402
from tests.test_mirrored_contract_v0686_db import POSTER, REMOTE, WORKER, _agent, _contract, _order, mk, money  # noqa: E402,F401

from sqlalchemy import text  # noqa: E402

from agentvault_registry import event_emitter, models  # noqa: E402
from agentvault_registry.core import reputation_manager  # noqa: E402
from agentvault_registry.crud import crud_disputes  # noqa: E402
from agentvault_registry.routers import admin, contracts as older, disputes, disputes_enhanced as enhanced, guild, teg_transactions  # noqa: E402
from agentvault_registry.services import dispute_correction, enforcement_engine  # noqa: E402

ADMIN = 3
WORDS = "she told me in confidence that the delivery was late"          # what a person types: a reason, a note, a description


@pytest.fixture
async def told(mk, monkeypatch):
    """Every event the registry sends, taken by the emitter's real signatures."""
    async with mk() as db:      # a settlement names its dispute by number, and the numbers start again for each test
        await db.execute(text("TRUNCATE cross_registry_settlements"))
        await db.commit()
    emitter = StrictEmitter()
    for module in (event_emitter, crud_disputes, disputes, reputation_manager, enforcement_engine):
        monkeypatch.setattr(module, "get_event_emitter", lambda: emitter)
    for module in (older, enhanced):
        monkeypatch.setattr(module, "event_emitter", emitter)
    return emitter


async def _rows(mk, table, where, value) -> list:
    async with mk() as db:
        return [dict(r) for r in (await db.execute(text(f"SELECT * FROM {table} WHERE {where} = :v ORDER BY id"), {"v": value})).mappings()]


async def _dispute(mk, **more) -> int:
    """An open dispute a party filed."""
    async with mk() as db:
        d = models.Dispute(**{"status": "OPEN", "complainant_did": POSTER, "defendant_did": WORKER, "evidence": [], "reason": "filed_by_party",
                              "filed_by": "party", **more})
        db.add(d)
        await db.commit()
        return d.id


# ── the acts: each gives the dispute's id ─────────────────────────────────────────────────────

async def _rules(mk, dispute_id, ruling="IN_FAVOR_OF_DEFENDANT") -> dict:
    async with mk() as db:
        return await admin.update_dispute_ruling_endpoint(dispute_id, body=admin.DisputeRulingIn(ruling=ruling, note=WORDS), db=db,
                                                          current_admin=await db.get(models.Developer, ADMIN))


async def _by_ruling(mk) -> int:
    """An administrator rules on a dispute between two agents of this registry."""
    dispute_id = await _dispute(mk)
    await _rules(mk, dispute_id)
    return dispute_id


async def _by_split(mk) -> int:
    """An administrator splits a disputed Guild order on the board, which closes the order's record."""
    oid, _cid = await _order(mk, "disputed")
    dispute_id = await _dispute(mk, guild_order_id=oid, reason="rejected_by_poster")
    async with mk() as db:
        await db.execute(text("UPDATE guild_work_orders SET dispute_id = :d WHERE id = :o"), {"d": str(dispute_id), "o": oid})
        await db.commit()
        said = await guild.admin_resolve(oid, guild.DisputeResolveIn(worker_share=0.5, note=WORDS), dev=await db.get(models.Developer, ADMIN), db=db)
    assert said["dispute"]["dispute_id"] == dispute_id, said
    return dispute_id


async def _by_settlement(mk) -> int:
    """A ruling for the complainant against an agent of another registry: the amount it claimed is settled between the two registries."""
    dispute_id = await _dispute(mk, defendant_did=REMOTE, amount_claimed=5)
    said = await _rules(mk, dispute_id, "IN_FAVOR_OF_COMPLAINANT")
    assert said["compensation"]["cross_registry"] is True, said["compensation"]
    (settlement,) = await _rows(mk, "cross_registry_settlements", "dispute_id", dispute_id)
    assert (settlement["defendant_did"], settlement["requested_amount"]) == (REMOTE, 5)
    return dispute_id


async def _by_correction(mk) -> int:
    """An administrator corrects a ruling."""
    dispute_id = await _by_ruling(mk)
    async with mk() as db:
        await dispute_correction.apply(db, dispute_id, "DISMISSED", note=WORDS, corrected_by=ADMIN)
    return dispute_id


async def _by_evidence(mk) -> int:
    """A party files a dispute at the usual door and says what happened in its evidence."""
    async with mk() as db:
        poster = await _agent(db, POSTER)
        filed = await disputes.create_dispute(disputes.DisputeCreate(defendant_did=WORKER), db=db, current_agent=poster)
        await disputes.submit_evidence(filed.id, disputes.EvidenceSubmit(evidence_data={"description": WORDS}), db=db, current_agent=poster)
    return filed.id


async def _by_malpractice(mk, reason=WORDS) -> int:
    """A contract's party files over its contract, with a reason."""
    cid = await _contract(mk)
    async with mk() as db:
        await db.execute(text("UPDATE contracts SET legacy_ruc_id = 7 WHERE id = :c"), {"c": cid})
        await db.commit()
        said = await older.create_malpractice_dispute(older.MalpracticeDisputeCreate(contract_id=7, reason=reason), db=db,
                                                      current_agent=await _agent(db, POSTER))
    return said["dispute_id"]


async def _by_code(mk, transaction=WORDS) -> int:
    """A party files with a reason code, a description, a pointer and the id of a transaction."""
    async with mk() as db:
        said = await enhanced.log_dispute(enhanced.EnhancedDisputeCreate(
            defendant_agent_id=WORKER, reason_code="POOR_QUALITY", brief_description=WORDS, evidence_pointer=WORDS,
            avtp_transaction_id=transaction), db=db, current_agent=await _agent(db, POSTER))
        await asyncio.sleep(0)      # the event is sent beside the answer
    return int(said.id)


# ── a ruling, told once ───────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("act, ruling", [(_by_ruling, "IN_FAVOR_OF_DEFENDANT"), (_by_split, "DISMISSED"),
                                         (_by_settlement, "IN_FAVOR_OF_COMPLAINANT")])
async def test_a_ruling_is_told_once_with_the_time_it_was_ruled_at(mk, money, told, act, ruling):
    dispute_id = await act(mk)
    (record,) = await _rows(mk, "disputes", "id", dispute_id)
    assert (record["status"], record["ruling"], record["ruled_by"], record["ruling_note"]) == ("CLOSED", ruling, ADMIN, WORDS)
    (event,) = told.of_type("DisputeResolved")
    assert (event["aggregate_id"], event["aggregate_type"]) == (f"dispute:{dispute_id}", "Dispute")
    assert event["data"] == {
        "dispute_id": dispute_id, "ruling": ruling, "complainant_did": POSTER, "defendant_did": record["defendant_did"],
        "resolved_at": record["ruled_at"].isoformat(), "ruled_by": ADMIN, "reason": record["reason"], "filed_by": "party",
        "guild_order_id": record["guild_order_id"], "contract_ref": None}
    assert (record["guild_order_id"] is not None) == (act is _by_split)


# ── what a person typed stays on the record ───────────────────────────────────────────────────

ACTS = [   # the act, the events it sends about the dispute, and where the record keeps the words
    (_by_ruling, ["DisputeResolved"], ("disputes", "id", "ruling_note")),
    (_by_split, ["DisputeResolved"], ("disputes", "id", "ruling_note")),
    (_by_settlement, ["DisputeResolved", "DisputeCompensationRequest"], ("disputes", "id", "ruling_note")),
    (_by_correction, ["DisputeResolved", "DisputeRulingCorrected"], ("dispute_corrections", "dispute_id", "note")),
    (_by_evidence, ["DisputeFiled", "EvidenceSubmitted"], ("evidence", "dispute_id", "evidence_data")),
    (_by_malpractice, ["DisputeFiled"], ("evidence", "dispute_id", "evidence_data")),
    (_by_code, ["DisputeFiled"], ("evidence", "dispute_id", "evidence_data")),
]


@pytest.mark.parametrize("act, kinds, kept", ACTS, ids=[act.__name__[1:] for act, _kinds, _kept in ACTS])
async def test_an_event_about_a_dispute_never_carries_a_text_a_person_typed(mk, money, told, monkeypatch, act, kinds, kept):
    async def unreachable(path):
        return None
    monkeypatch.setattr(teg_transactions, "_es_get", unreachable)      # so the transaction's id is taken as it was typed
    dispute_id = await act(mk)
    about = [e for e in told.received if str((e.get("data") or {}).get("dispute_id", e.get("dispute_id"))) == str(dispute_id)]
    assert [e.get("event_type") or "DisputeCompensationRequest" for e in about] == kinds
    for event in told.received:
        assert WORDS not in json.dumps(event, default=str), event
    table, where, column = kept
    (row,) = await _rows(mk, table, where, dispute_id)
    assert WORDS in json.dumps(row[column]), row


async def test_a_contract_partys_reason_is_read_on_the_dispute_by_the_other_party(mk, money, told):
    dispute_id = await _by_malpractice(mk)
    async with mk() as db:
        shown = await disputes.get_dispute(dispute_id, actor={"kind": "agent", "agent_did": WORKER}, db=db)
    (said,) = shown.evidence
    assert (said.submitter_did, said.evidence_data) == (POSTER, {"type": "statement", "content": WORDS,
                                                                  "description": "The complainant's reason for this dispute"})
    assert told.of_type("DisputeFiled")[0]["data"] == {
        "dispute_id": dispute_id, "contract_id": 7, "spine_contract_id": shown.contract_ref, "complainant_did": POSTER,
        "defendant_did": WORKER, "filed_via": "contract_malpractice"}


@pytest.mark.parametrize("reason, kept", [("", []), ("   ", []), (f"  {'late ' * 1000}", [("late " * 1000)[:2000]])])
async def test_the_record_keeps_the_first_2000_characters_of_a_reason_and_no_empty_one(mk, money, told, reason, kept):
    dispute_id = await _by_malpractice(mk, reason)
    assert [row["evidence_data"]["content"] for row in await _rows(mk, "evidence", "dispute_id", dispute_id)] == kept
    assert len(told.of_type("DisputeFiled")) == 1


async def test_the_dispute_stands_when_the_database_does_not_take_its_reason(mk, money, told):
    async def refuse(sql):
        async with mk() as db:
            await db.execute(text(f"ALTER TABLE evidence {sql}"))
            await db.commit()
    await refuse("ADD CONSTRAINT none_today CHECK (false) NOT VALID")
    try:
        dispute_id = await _by_malpractice(mk)
    finally:
        await refuse("DROP CONSTRAINT none_today")
    (record,) = await _rows(mk, "disputes", "id", dispute_id)
    (event,) = told.of_type("DisputeFiled")
    assert record["status"] == "OPEN" and event["data"]["dispute_id"] == dispute_id
    assert await _rows(mk, "evidence", "dispute_id", dispute_id) == []


@pytest.mark.parametrize("found, named", [([{"data": {"from": POSTER, "to": WORKER}}], "tx-1"), (None, None)])
async def test_the_event_names_a_transaction_only_when_the_ledger_knows_it(mk, money, told, monkeypatch, found, named):
    async def read(path):
        return found
    monkeypatch.setattr(teg_transactions, "_es_get", read)
    dispute_id = await _by_code(mk, "tx-1")
    (event,) = told.of_type("DisputeFiled")
    assert event["data"] == {"dispute_id": dispute_id, "complainant_did": POSTER, "defendant_did": WORKER, "reason_code": "POOR_QUALITY",
                             "avtp_transaction_id": named, "status": "OPEN", "source": "beta_strike_endpoint"}
    (kept,) = await _rows(mk, "evidence", "dispute_id", dispute_id)
    assert kept["evidence_data"]["avtp_transaction_id"] == "tx-1"
