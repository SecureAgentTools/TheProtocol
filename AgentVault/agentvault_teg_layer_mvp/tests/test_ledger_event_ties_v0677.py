"""V0677 77-S1 (the seam, part 1): a LedgerBalanceChanged names the movement it records and the unit it counts in.

The balance outbox writes one LedgerBalanceChanged per TEG transaction (txid) and is the only writer of a frame's
balance projection. Its payload was {txid, frame, entries, net, kind}: the journal row carries the movement's reference
(`entry_ref`: a transfer id, a bridge id), but the outbox's query never read it, and no ledger event named a unit, so a
check that compares two frames' ledgers could pair two legs of one move only by amount and time. The payload now takes
two ADDITIVE keys: `ref` (the group's journal entry_ref when the group has exactly one; absent otherwise) and `unit`
(the TEG's own FRAME_CURRENCY; absent when the TEG is not told one). Nothing else changes: txid, frame, entries, net,
kind and the idempotency key are byte-identical, and the projection reads only entries, frame and kind.

Pure tests of the payload builder (no database). The real cycle with a real journal is in
tests/test_ledger_event_ties_cycle_v0677.py.

RED before the change: balance_outbox has no ledger_event_data, group_ref or frame_unit, and its query does not select
the journal's entry_ref.
"""
from __future__ import annotations

import pathlib
import sys

_SRC = pathlib.Path(__file__).resolve().parents[1] / "src"   # the tree this test sits in (the image's /app, or a checkout)
if _SRC.is_dir():
    sys.path.insert(0, str(_SRC))

from teg_core_service.core import balance_outbox as bo  # noqa: E402

TXID = 4242
FRAME = "teg-layer"
ENTRIES = [
    {"agent_did": "did:theprotocol:sender", "delta_liquid": "-10.5", "delta_staked": "0"},
    {"agent_did": "did:theprotocol:receiver", "delta_liquid": "10", "delta_staked": "0"},
    {"agent_did": "teg:system:fee_collector", "delta_liquid": "0.5", "delta_staked": "0"},
]


def _old_shape(txid, frame, entries, net, kind):
    """The payload the cycle built before V0677, literally as its emit call wrote it."""
    return {
        "txid": txid,
        "frame": frame,
        "entries": entries,
        "net": net,
        "kind": kind,
    }


def test_an_old_shape_event_is_the_new_one_minus_the_two_keys():
    new = bo.ledger_event_data(txid=TXID, frame=FRAME, entries=ENTRIES, net="0", kind="transfer",
                               ref="2b0f6c1e-5d1e-4f43-9a35-7a1c1bd0a0c1", unit="ECU")
    assert {k: v for k, v in new.items() if k not in ("ref", "unit")} == _old_shape(TXID, FRAME, ENTRIES, "0", "transfer")
    assert new["ref"] == "2b0f6c1e-5d1e-4f43-9a35-7a1c1bd0a0c1" and new["unit"] == "ECU"
    assert list(new)[:5] == ["txid", "frame", "entries", "net", "kind"], "the old keys keep their order, the new ones follow"
    assert set(new) - set(_old_shape(TXID, FRAME, ENTRIES, "0", "transfer")) == {"ref", "unit"}, "exactly two keys are added"


def test_a_movement_with_no_reference_and_a_teg_with_no_unit_keep_the_old_shape_exactly():
    old = _old_shape(TXID, FRAME, ENTRIES, "0", "unknown")
    assert bo.ledger_event_data(txid=TXID, frame=FRAME, entries=ENTRIES, net="0", kind="unknown") == old
    assert bo.ledger_event_data(txid=TXID, frame=FRAME, entries=ENTRIES, net="0", kind="unknown", ref=None, unit=None) == old
    assert bo.ledger_event_data(txid=TXID, frame=FRAME, entries=ENTRIES, net="0", kind="unknown", ref="", unit="") == old
    only_unit = bo.ledger_event_data(txid=None, frame=FRAME, entries=ENTRIES, net="0", kind="mint", unit="ACU")
    assert only_unit == {**_old_shape(None, FRAME, ENTRIES, "0", "mint"), "unit": "ACU"} and "ref" not in only_unit


def test_a_group_names_its_reference_only_when_it_has_exactly_one():
    assert bo.group_ref(["xfer-1", None, "xfer-1"]) == "xfer-1"      # one transaction, its rows share the GUC
    assert bo.group_ref(["xfer-1"]) == "xfer-1"
    assert bo.group_ref([]) is None                                  # no row named one
    assert bo.group_ref([None, None]) is None
    assert bo.group_ref(["", None]) is None
    assert bo.group_ref(["xfer-1", "xfer-2"]) is None, "two references in one group tie no single movement: absent"


def test_the_unit_is_the_teg_s_own_frame_currency(monkeypatch):
    monkeypatch.setenv("FRAME_CURRENCY", " ecu ")
    assert bo.frame_unit() == "ECU"
    monkeypatch.setenv("FRAME_CURRENCY", "")
    assert bo.frame_unit() is None, "a TEG that is not told its unit names none (never a guessed default)"
    monkeypatch.delenv("FRAME_CURRENCY", raising=False)
    assert bo.frame_unit() is None


def test_the_outbox_reads_the_journal_reference_and_keeps_the_columns_it_read_before():
    sql = " ".join(str(bo.SELECT_GROUPS_SQL).split())
    head = "SELECT j.id, j.agent_id, j.txid, j.delta_liquid, j.delta_locked, j.entry_type, flagged.first_id, flagged.reuses_history"
    assert head in sql, "the first eight columns are the ones every reader of this query unpacks"
    assert "j.entry_ref" in sql, "the journal's entry_ref is selected"
    assert sql.index("j.entry_ref") > sql.index("flagged.reuses_history"), "the new column comes after the old ones"


def test_the_idempotency_key_is_untouched():
    # the keys of normal operation, byte-identical to before (tests/test_balance_outbox_txid_reuse.py pins the same)
    assert bo.ledger_event_key(FRAME, 123, 9, False) == f"ledger-tx-{FRAME}-123"
    assert bo.ledger_event_key(FRAME, None, 7, False) == f"ledger-tx-{FRAME}-null-7"
    assert bo.ledger_event_key(FRAME, 123, 9, True) == f"ledger-tx-{FRAME}-123-j9"
