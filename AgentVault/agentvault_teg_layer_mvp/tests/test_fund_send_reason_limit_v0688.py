"""V0688 87-FU: the cross-TEG fund-send's reason has its limit at the door (64), and the limit says the number.

The reason is written into the transaction row's message, a column of 256, together with the target and the correlation id; a long one was an error
before anything moved. Run: python tests/test_fund_send_reason_limit_v0688.py   (inside a container with the TEG deps; prints "<passed>/<total> passed")
"""
import os
import sys
from decimal import Decimal

sys.path.insert(0, "/app")
os.environ.setdefault("AUDITED_BALANCE_ENABLED", "false")
os.environ.setdefault("TEG_HOME_FRAME_GUARD_ENABLED", "false")

from pydantic import ValidationError

import src.teg_core_service.api.v1.endpoints_treasury as ep

BASE = dict(amount=Decimal("1"), target_teg_id="teg-b", correlation_id="c-1")


def test_a_reason_of_64_is_taken():
    ep.CrossTEGFundSendRequest(**BASE, reason="x" * 64)


def test_a_reason_over_64_is_refused_at_the_door_with_the_number():
    try:
        ep.CrossTEGFundSendRequest(**BASE, reason="x" * 65)
    except ValidationError as e:
        assert "64" in str(e), str(e)
        return
    raise AssertionError("a reason of 65 characters was taken")


def test_no_reason_still_reads_as_the_default_tag():
    assert ep.CrossTEGFundSendRequest(**BASE).reason == "cross_teg_fund"


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    passed = 0
    for t in tests:
        try:
            t()
            passed += 1
        except Exception as exc:  # noqa: BLE001
            print(f"FAIL {t.__name__}: {exc!r}")
    print(f"{passed}/{len(tests)} passed")
    sys.exit(0 if passed == len(tests) else 1)
