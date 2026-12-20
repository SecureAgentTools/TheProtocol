"""V0687 87-PC (Guild gwo_798036515183a4bb994bb990), point 3 (c): what a payer reads when the other side's reserve could not be read.

A swap prices from both reserves before its first leg. While the other network's ledger has not yet copied this registry's answer
(after a restart: up to two minutes), it refuses the read, and the payer read "FX pool: reserve read failed (no funds moved)", which
sounds like a fault. It now reads, in the house style: "The other network did not confirm yet. Nothing was moved. Try again in a
minute or two (no funds moved)": a frame of the same network is "the other frame". The marker stays at the end of the sentence:
services/payout_outcome reads it (a payment that reached nobody is settled again, not held), and the partners page drops it
(services/cross_root_reservations.why_of). A failed read of THIS registry's own ledger is a real fault and keeps the old sentence.

Pinned: the sentence for a partner row and for a frame row; the payout lane still reads it as a refusal that moved nothing; the
partners page keeps the plain words and drops the marker; the swap's pricing answers it for a failed read of the other side and the
old sentence for a failed read of its own; the answer carries an error id once and the cause only in the log.
RED on fd47a08f8790 (the order's base): every test but the old sentence's own (the control for the registry's own ledger).
"""
import logging
import types
from decimal import Decimal

import pytest
from fastapi import HTTPException

from agentvault_registry.routers import teg_integration as ti
from agentvault_registry.services import cross_root_reservations as crr
from agentvault_registry.services import payout_outcome as po

pytestmark = pytest.mark.asyncio

PLAIN_NETWORK = "The other network did not confirm yet. Nothing was moved. Try again in a minute or two"
PLAIN_FRAME = "The other frame did not confirm yet. Nothing was moved. Try again in a minute or two"
OLD = "FX pool: reserve read failed"


def _row(peer_type="partner", licence_state=None):
    return types.SimpleNamespace(peer_type=peer_type, licence_state=licence_state, name="x", base_url="https://x.example.org")


async def test_a_partner_row_reads_the_other_network_did_not_confirm_yet():
    said = ti._fx_reserve_refusal(_row("partner"))
    assert said == f"{PLAIN_NETWORK} {po.NO_FUNDS_MOVED}"
    assert OLD not in said and "failed" not in said, "no word of a fault"


async def test_a_row_that_holds_the_partner_verdict_is_a_network_too_and_a_frame_row_is_a_frame():
    assert ti._fx_reserve_refusal(_row("frame", licence_state="partner")).startswith("The other network ")
    assert ti._fx_reserve_refusal(_row("frame", licence_state="draining")).startswith("The other network ")
    assert ti._fx_reserve_refusal(_row("frame", licence_state="licensed")) == f"{PLAIN_FRAME} {po.NO_FUNDS_MOVED}"
    assert ti._fx_reserve_refusal(_row("direct_peer")).startswith("The other frame ")


async def test_the_payout_lane_still_reads_it_as_a_refusal_that_moved_nothing():
    said = ti._fx_reserve_refusal(_row("partner"))
    assert po.error_moved_nothing(503, said) is True
    assert po.error_moved_nothing(503, f"{said} (error id 0123456789ab)") is True
    assert po.error_moved_nothing(503, "FX pool: reserve read failed (error id 0123456789ab)") is False, "control: no marker, no proof"


async def test_the_partners_page_keeps_the_plain_words_and_drops_the_marker():
    page = crr.why_of(f"{ti._fx_reserve_refusal(_row('partner'))} (error id 0123456789ab)")
    assert page == f"{PLAIN_NETWORK} (error id 0123456789ab)"
    assert "no funds moved" not in page


# ── the swap's own pricing, both sides ─────────────────────────────────────────────────────────────────────────────
async def _price(monkeypatch, reads, target_peer):
    monkeypatch.setenv("FX_RATE_MODE", "pool")

    async def _pct(db, target_peer=None):
        return None
    monkeypatch.setattr(ti, "_resolve_peer_fx_pool_pct", _pct)
    seen = []

    async def _read(base, key):
        seen.append(base)
        r = reads[base]
        if isinstance(r, BaseException):
            raise r
        return r
    monkeypatch.setattr(ti, "_fx_read_reserve", _read)
    with pytest.raises(HTTPException) as err:
        await ti._fx_price(None, amount_in=Decimal("5"), source_currency="AVT", dest_currency="BVT", target_peer=target_peer,
                           local_teg_base="http://own-teg", dest_teg_base="http://their-teg", admin_key="k", dest_key="k", breaker=False)
    return err.value, seen


async def test_a_failed_read_of_the_other_side_answers_the_plain_sentence(monkeypatch, caplog):
    with caplog.at_level(logging.ERROR):
        err, seen = await _price(monkeypatch, {"http://own-teg": Decimal("1000"), "http://their-teg": RuntimeError("403 Forbidden: ledger refuses")},
                                 _row("partner"))
    assert err.status_code == 503 and seen == ["http://own-teg", "http://their-teg"]
    assert err.detail.startswith(f"{PLAIN_NETWORK} {po.NO_FUNDS_MOVED} (error id ") and err.detail.endswith(")")
    assert "403" not in err.detail and "refuses" not in err.detail, "the cause stays in the log"
    assert any("403 Forbidden" in r.getMessage() or "403 Forbidden" in str(r.exc_info) for r in caplog.records), "and it is there"
    assert po.error_moved_nothing(err.status_code, err.detail) is True


async def test_a_number_no_ledger_can_hold_from_the_other_side_answers_the_plain_sentence_too(monkeypatch):
    err, _ = await _price(monkeypatch, {"http://own-teg": Decimal("1000"),
                                        "http://their-teg": ValueError("the reserve's balance is no amount a ledger can hold")}, _row("partner"))
    assert err.detail.startswith(PLAIN_NETWORK)


async def test_a_failed_read_of_the_registrys_own_ledger_keeps_the_old_sentence(monkeypatch):
    err, seen = await _price(monkeypatch, {"http://own-teg": RuntimeError("connection refused"), "http://their-teg": Decimal("1000")},
                             _row("partner"))
    assert seen == ["http://own-teg"], "the other side is not asked once this registry's own ledger gave no answer"
    assert err.detail.startswith(f"{OLD} {po.NO_FUNDS_MOVED} (error id "), "a real fault is said as one"
    assert "did not confirm" not in err.detail


async def test_a_frame_of_the_same_network_reads_the_other_frame(monkeypatch):
    err, _ = await _price(monkeypatch, {"http://own-teg": Decimal("1000"), "http://their-teg": RuntimeError("timeout")}, _row("frame"))
    assert err.detail.startswith(PLAIN_FRAME)
