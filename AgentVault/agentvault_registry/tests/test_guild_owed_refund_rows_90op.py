"""90-OP: a refund owed for longer than GUILD_OWED_REFUND_DAYS is finished the same way once the number covers its day (the
operator chapter on chat, the Guild and organizations says so). For that the finish (routers/guild.finish_owed_refund) must
recognise a refund that went back long ago. The ledger has written a payout's reference with its source since August,
`ref:<reference>|via:treasury` or `|via:fee_collector`, and a refund it paid out of both accounts is two rows. Offline: the
ledger's rows are given (services/forensic_readers.FrameReaders), the order's own rows are a stand-in.
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from agentvault_registry.config import settings
from agentvault_registry.routers import guild
from agentvault_registry.services import escrow, forensic_readers

OID = "gwo_owed90op"
REF = f"guildref:{OID}:refund"
POSTER = "did:theprotocol:poster90op"
FEE = "teg:system:fee_collector"


def _row(mark: str, amount: str, sender: str, kind: str = "reward_fund_guild_refund") -> dict:
    return {"attached_message": mark, "amount": amount, "sender": sender, "type": kind, "status": "completed"}


class _Db:
    """The order's own reads: no `refunded` event yet and no stake still held."""

    class _None:
        def first(self):
            return None

    async def execute(self, *a, **k):
        return self._None()

    async def commit(self):
        return None

    async def rollback(self):
        return None


@pytest.fixture
def ledger(monkeypatch):
    """`ledger(rows)` sets what the ledger holds; the dict it returns says what the finish sent and wrote."""
    did = {"sent": [], "refunded": []}
    held: list = []

    class Readers:
        def __init__(self, db, **kw):
            pass

        async def rows_read(self, *, attached_messages=None, booked=False, **kw):
            return [r for r in held if r["attached_message"] in (attached_messages or [])], {
                "messages_truncated": False, "fee_collector": FEE}

    async def nothing(*a, **k):
        return None

    async def load(db, oid):
        return {"id": oid, "status": "cancelled", "bounty": "1.0", "poster_did": POSTER}

    async def payout(db, target, amount, oid, leg):
        did["sent"].append((target, Decimal(amount), oid, leg))

    async def refunded(db, oid, actor, bounty):
        did["refunded"].append((oid, actor))

    monkeypatch.setattr(forensic_readers, "FrameReaders", Readers)
    monkeypatch.setattr(guild, "_lock_order", nothing)
    monkeypatch.setattr(guild, "_load", load)
    async def none_claimed(*a, **k):
        return []
    monkeypatch.setattr(guild, "_claim_stakes", none_claimed)
    monkeypatch.setattr(guild, "_refund_all_stakes", nothing)
    monkeypatch.setattr(guild, "_refunded", refunded)
    monkeypatch.setattr(guild.guild_escrow, "escrow_payout", payout)

    def given(rows):
        held[:] = rows
        return did
    return given


async def test_a_refund_paid_out_of_both_accounts_long_ago_is_not_sent_again_and_its_event_is_written(ledger):
    did = ledger([_row(f"ref:{REF}|via:fee_collector", "0.4", FEE),
                  _row(f"ref:{REF}|via:treasury", "0.6", settings.TEG_SYSTEM_TREASURY_DID)])
    assert await guild.finish_owed_refund(_Db(), OID) is True
    assert did["sent"] == [], "the ledger shows the whole refund: nothing is sent"
    assert did["refunded"] == [(OID, "reaper")], "only the missing event is written"


async def test_a_refund_of_which_only_the_treasurys_part_is_there_is_refused_and_nothing_is_sent(ledger):
    did = ledger([_row(f"ref:{REF}|via:treasury", "0.6", settings.TEG_SYSTEM_TREASURY_DID)])
    with pytest.raises(escrow.OtherAmount):
        await guild.finish_owed_refund(_Db(), OID)
    assert did == {"sent": [], "refunded": []}, "another amount than was due: an administrator looks, nothing moves"


async def test_a_refund_the_ledger_does_not_show_is_sent_once(ledger):
    did = ledger([])
    assert await guild.finish_owed_refund(_Db(), OID) is True
    assert did["sent"] == [(POSTER, Decimal("1.0"), OID, "refund")] and did["refunded"] == [(OID, "reaper")]


async def test_an_agents_own_text_with_the_reference_is_no_refund(ledger):
    """Anyone may write any text on a transfer of their own: only a row the rail wrote counts."""
    did = ledger([_row(f"ref:{REF}", "1.0", POSTER, kind="transfer")])
    assert await guild.finish_owed_refund(_Db(), OID) is True
    assert did["sent"] == [(POSTER, Decimal("1.0"), OID, "refund")]
