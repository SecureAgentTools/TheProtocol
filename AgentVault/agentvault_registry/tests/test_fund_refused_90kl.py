"""90-KL: the ledger's own answer for a fund send that the other ledger refused, "Peer TEG rejected (rolled back)" with a 502, is
proof that nothing moved: it reads as refused, not as "not known yet". Its quote of the other side's words proves nothing elsewhere."""
from __future__ import annotations

import json

import pytest

from agentvault_registry.mcp import money_answer
from agentvault_registry.services import payout_outcome as po


def _answer(status: int, message: str, detail: str = "") -> str:
    """The registry's body: its own sentence around the ledger's body (routers/teg_integration, the cross-registry treasury fund)."""
    ledger = json.dumps({"error_code": "SYS_001", "message": message, "detail": detail})
    return json.dumps({"detail": f"Cross-TEG fund-send failed: {ledger}"})


class _Response:
    def __init__(self, status: int, text: str):
        self.status_code, self.text = status, text

    def json(self):
        return json.loads(self.text)


REFUSED = _answer(502, "Peer TEG rejected (rolled back): HTTP 400", "unknown origin")


def test_the_refusal_proves_that_nothing_moved():
    assert po.error_moved_nothing(502, REFUSED) is True
    assert po.not_known(502, REFUSED) is False


def test_a_tool_says_that_it_failed_and_not_that_nobody_knows():
    said = money_answer.not_through("Treasury fund", _Response(502, REFUSED), keyed=True)
    assert money_answer.NOT_KNOWN not in said and said.startswith("Treasury fund failed (HTTP 502)"), said
    assert "Peer TEG rejected (rolled back)" in said and "(nothing moved)" in said, said


@pytest.mark.parametrize("status,body", [
    (502, _answer(502, "Bad gateway")),
    (503, _answer(503, "Peer TEG unreachable or 5xx (status uncertain, retry-safe)", "Peer TEG rejected (rolled back): HTTP 400")),
    (502, _answer(502, "Peer TEG rejected (rolled back): HTTP 400", "partial commit at the far side")),
], ids=["another 502", "the words only quoted by an uncertain answer", "a word that says money moved"])
def test_anything_else_stays_not_known(status, body):
    assert po.error_moved_nothing(status, body) is False
    assert po.not_known(status, body) is True
