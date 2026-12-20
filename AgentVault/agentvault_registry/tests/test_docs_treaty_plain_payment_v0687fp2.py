"""V0687 87-FP2: operator chapter 15 says what a treaty with a partner root opens without a switch.

The chapter said "opens no act by itself" and then named only reads, while a payment to a receiver homed on a frame of a
partner root has gone through the currency booth since V0685 (routers/teg_integration.py: the transfer route sends such a
receiver to _partner_fx_send before any other branch). Each case reads the chapter as it stands and checks it against the code
it names, so the sentence cannot drift from the settings:
  - the false sentence is gone and the plain payment is named, each network in its own unit, one swap, one hop;
  - the paying registry's booth switch is the one the code reads (FX_ENABLED), refused with 409 while it is off;
  - the cap sits on the receiving frame's TEG (TEG_FX_PEERS, per WINDOW_HOURS), 429 past it, the partner frame named in
    TEG_FX_PARTNERS; the chapter's number of hours is the code's.
Each case fails on cbf2f5eb0, whose chapter carries the old sentence.
"""
from __future__ import annotations

import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_PAGE = (_ROOT / "src" / "agentvault_registry" / "static" / "new_registry_frontend" / "src" / "assets" / "docs" / "operator"
         / "15_frame_federation.md")
_ROUTER = _ROOT / "src" / "agentvault_registry" / "routers" / "teg_integration.py"
_FX_PEERS = _ROOT.parent / "agentvault_teg_layer_mvp" / "src" / "teg_core_service" / "core" / "fx_peers.py"


def _section() -> str:
    text = " ".join(_PAGE.read_text().split())
    start = text.index("## Acts under a treaty with a partner root")
    return text[start:text.index("### Agent payments under a treaty", start)]


def test_the_false_sentence_is_gone_and_the_plain_payment_is_named():
    s = _section()
    assert "opens no act by itself" not in s
    assert "opens one thing without a switch of its own" in s
    assert "plain payment" in s and "each network in its own unit" in s and "one swap, one hop" in s


def test_the_booth_switch_the_chapter_names_is_the_one_the_code_reads():
    s = _section()
    assert "`FX_ENABLED` on the paying registry" in s and "HTTP 409" in s
    router = _ROUTER.read_text()
    swap = router[router.index("async def _fx_cross_currency_swap("):]
    assert 'os.environ.get("FX_ENABLED", "false")' in router
    # the partner payment ends in this swap (_partner_fx_send's _swap), whose first act is the booth's switch
    assert re.search(r"if not _fx_enabled\(\):\s+raise HTTPException\(\s*status_code=status\.HTTP_409_CONFLICT", swap[:4000])
    # the payment ends in that swap: in _partner_fx_send, or (where the swap moved into _pay_partner_frame, which stands before it)
    # in the first of the two that exists, so the case holds on both trees
    starts = [router.index(f"async def {name}(") for name in ("_pay_partner_frame", "_partner_fx_send") if f"async def {name}(" in router]
    assert starts, "the partner payment function"
    assert "return await _fx_cross_currency_swap(" in router[min(starts):router.index("class FxPrice")]


def test_the_cap_the_chapter_names_sits_on_the_receiving_frames_teg_per_the_window_the_code_holds():
    s = _section()
    code = _FX_PEERS.read_text()
    hours = re.search(r"^WINDOW_HOURS = (\d+)$", code, re.M)
    assert hours and f"in any {hours.group(1)} hours" in s
    assert "`TEG_FX_PEERS` on the receiving frame's TEG" in s and "`TEG_FX_PARTNERS`" in s and "HTTP 429" in s
    assert "status_code=429" in code and 'os.environ.get("TEG_FX_PEERS")' in code


def test_the_list_of_reads_and_the_table_of_the_switches_stay():
    s = _section()
    assert "the licence reads, the registry card and its picture, the FX ledger read" in s
    assert "| `TREATY_AUDIT_GRANTS_MODE` |" in s and "| `TREATY_A2A_MODE` |" in s
