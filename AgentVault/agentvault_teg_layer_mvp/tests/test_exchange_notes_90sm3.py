"""90-SM3 (DESIGN_90SM.md C20): one rule more for the text of a payment.

The ledger's own routes on a real Postgres. The exchange and the conversion find their moves again by the note alone (`exref:<key>`,
`fxref:<key>`), so an account's own payment may not begin so: it would take a name a later move of the exchange needs.

  single     a payment whose note begins with exref: is refused (422, the code of an invalid input), nothing moves, and the
             exchange's move under that key goes through afterwards; the same for fxref: and the conversion's move
  batch      in a batch that item fails, the two good ones beside it go, and the conversion's move under its key goes through
  svid       the route for a payment signed with a JWT-SVID refuses the same
  free       "ref: 4711" and a note that only contains the words go through
  through    a payment that is through is still answered: its repeat under the same key, and a batch item under its own id

Red before: every refusal here was a payment, and the exchange's or the conversion's move under its key was refused after it.

Run: python tests/test_exchange_notes_90sm3.py   (inside a container with the TEG deps and DATABASE_URL of a throwaway database)
"""
import asyncio
import os
import signal
import sys
import uuid
from decimal import Decimal

sys.path.insert(0, "/app")

os.environ.setdefault("AUDITED_BALANCE_ENABLED", "false")
os.environ.setdefault("TEG_HOME_FRAME_GUARD_ENABLED", "false")

import tests.test_decided_move_is_carried_out_89hc as hc
import src.teg_core_service.transfer_service_enhanced as tse
from src.teg_core_service.api.v1 import endpoints_exchange_admin as exchange
from src.teg_core_service.api.v1 import endpoints_token as route
from src.teg_core_service.api.v1 import endpoints_token_jwt_svid as svid
from src.teg_core_service.api.v1 import endpoints_treasury as treasury
from src.teg_core_service.api.v1.schemas import BulkTransferItem, BulkTransferRequest, TokenTransferRequest
from src.teg_core_service.core import payment_note
from src.teg_core_service.core.error_handling import TEGException
from src.teg_core_service.database.models import TEGTransaction

A_, B_ = "did:theprotocol:a", "did:theprotocol:b"
ESCROW, RESERVE = exchange.EXCHANGE_ESCROW_DID, treasury._FX_RESERVE_DID
SAID = "A note cannot begin with exref: or fxref:. The exchange uses those two for its own payments."


async def _quiet(*a, **k):
    return True

for _mod in (tse, treasury, exchange):
    for _name in ("_emit_transfer_event", "_emit_treasury_transfer_event"):
        if hasattr(_mod, _name):
            setattr(_mod, _name, _quiet)


def stand():
    hc.A.fresh(**{A_: "100", B_: "50", ESCROW: "100", RESERVE: "100"})


def key() -> str:
    return "k90sm3-" + uuid.uuid4().hex[:12]


def single(message, idem=None, tid=None, amount="10"):
    session = hc.A.sessions()
    try:
        return asyncio.run(route.transfer_tokens(TokenTransferRequest(receiver_agent_id=B_, amount=Decimal(amount), fee_amount=Decimal("0"),
                                                                      message=message, transaction_id=tid),
                                                 A_, idem, session))
    finally:
        session.close()


def paid(message, **how):
    """A payment that must go through: a refusal is this test's failure, said at its assertion."""
    try:
        return single(message, **how)
    except TEGException as e:
        raise AssertionError(f"{message!r} was refused: {e.status_code} {e.message}") from None


def signed(message):
    session = hc.A.sessions()
    try:
        return asyncio.run(svid.transfer_tokens(TokenTransferRequest(receiver_agent_id=B_, amount=Decimal("10"), message=message), A_, session))
    finally:
        session.close()


def item(message, tid=None):
    return BulkTransferItem(sender_agent_id=A_, receiver_agent_id=B_, amount="10", fee_amount="0", message=message, transaction_id=tid)


def bulk(*items):
    session = hc.A.sessions()
    try:
        return asyncio.run(route.bulk_transfer_tokens(BulkTransferRequest(transfers=list(items)), True, session)).results
    finally:
        session.close()


def exchange_move(k, amount="5"):
    session = hc.A.sessions()
    try:
        req = exchange.ExchangeMoveRequest(from_did="@exchange_escrow", to_did=B_, amount=Decimal(amount), reason="payout", idempotency_key=k)
        return asyncio.run(exchange.exchange_move(request=req, is_admin=True, db=session))
    finally:
        session.close()


def fx_move(k, amount="5"):
    session = hc.A.sessions()
    try:
        req = treasury.FxMoveRequest(from_did="@fx_reserve", to_did=B_, amount=Decimal(amount), reason="fx_swap", idempotency_key=k)
        return asyncio.run(treasury.fx_move(request=req, is_admin=True, db=session))
    finally:
        session.close()


def refused(call):
    try:
        call()
    except TEGException as e:
        return e
    raise AssertionError("it was not refused")


def held(agent):
    return hc.A.balance(agent)[0]


def notes(note):
    with hc.A.sessions() as s:
        return [(r.sender_agent_id, r.receiver_agent_id, getattr(r.status, "value", r.status))
                for r in s.query(TEGTransaction).filter(TEGTransaction.attached_message == note)]


def _refused_as_an_invalid_input(e):
    assert e.status_code == 422 and e.error_code.value == "VAL_001" and e.message == SAID, (e.status_code, e.error_code, e.message)


# ------------------------------------------------------------------------------------------------------------- single

def test_a_payment_under_an_exchange_note_is_refused_and_the_exchange_moves_under_that_key_afterwards():
    stand()
    k = key()
    e = refused(lambda: single(f"exref:{k}"))
    _refused_as_an_invalid_input(e)
    assert (held(A_), held(B_)) == (Decimal("100"), Decimal("50")) and notes(f"exref:{k}") == []
    moved = exchange_move(k)
    assert moved.status == "completed" and not moved.idempotent_replay, moved
    assert notes(f"exref:{k}") == [(ESCROW, B_, "completed")] and held(B_) == Decimal("55")


def test_a_payment_under_a_conversion_note_is_refused_and_the_conversion_moves_under_that_key_afterwards():
    stand()
    k = key()
    _refused_as_an_invalid_input(refused(lambda: single(f"fxref:{k}")))
    moved = fx_move(k)
    assert moved.status == "completed" and not getattr(moved, "idempotent_replay", False), moved
    assert notes(f"fxref:{k}") == [(RESERVE, B_, "completed")] and held(B_) == Decimal("55") and held(A_) == Decimal("100")


def test_a_refused_payment_frees_its_key_for_the_same_payment_with_another_note():
    stand()
    idem = key()
    refused(lambda: single(f"exref:{key()}", idem=idem))
    again = paid("for the lamps", idem=idem)
    assert again.status == "completed" and again.attached_message == "for the lamps", again
    assert (held(A_), held(B_)) == (Decimal("90"), Decimal("60"))


# -------------------------------------------------------------------------------------------------------------- batch

def test_in_a_batch_that_item_fails_and_the_two_good_ones_beside_it_go():
    stand()
    k = key()
    one, two, three = bulk(item("for the lamps"), item(f"fxref:{k}"), item("ref: 4711"))
    assert (one.status, two.status, three.status) == ("completed", "failed", "completed"), (one, two, three)
    assert SAID in str(two.error), two
    assert (held(A_), held(B_)) == (Decimal("80"), Decimal("70")) and notes(f"fxref:{k}") == []
    assert notes("ref: 4711") == [(A_, B_, "completed")]
    moved = fx_move(k)
    assert moved.status == "completed" and notes(f"fxref:{k}") == [(RESERVE, B_, "completed")]


# --------------------------------------------------------------------------------------------------------------- svid

def test_the_signed_payment_refuses_the_same_and_pays_a_plain_note():
    stand()
    _refused_as_an_invalid_input(refused(lambda: signed(f"exref:{key()}")))
    assert held(A_) == Decimal("100")
    assert signed("for the lamps").status == "completed" and held(A_) == Decimal("90")


# --------------------------------------------------------------------------------------------------------------- free

def test_ref_and_notes_that_only_contain_the_words_go_through():
    stand()
    for note in ("ref: 4711", "ref:4711", "invoice exref:1", "EXREF:abc", " fxref:abc", None):
        assert paid(note).status == "completed", note
    assert (held(A_), held(B_)) == (Decimal("40"), Decimal("110"))
    for note, why in (("exref:", SAID), ("fxref:x", SAID), ("exref:ord-1:dep", SAID), ("ref: 4711", None), ("exre:f", None), ("", None),
                      (None, None)):
        assert payment_note.exchange_note_refusal(note) == why, note


# ------------------------------------------------------------------------------------------------------------ through

def test_a_payment_that_is_through_is_still_answered():
    """One booked before the rule (here: with the rule set aside for the first call) is answered on its repeat, never refused."""
    stand()
    idem, note, tid = key(), f"exref:{key()}", str(uuid.uuid4())
    names = ("refuse_exchange_note", "exchange_note_refusal")
    saved = {n: getattr(route, n, None) for n in names}
    for n in names:
        setattr(route, n, lambda message: None)
    try:
        first = single(note, idem=idem)
        batch_first, = bulk(item(note, tid=tid))
    finally:
        for n, f in saved.items():
            if f is None:
                delattr(route, n)
            else:
                setattr(route, n, f)
    again = paid(note, idem=idem)
    assert again.transaction_id == first.transaction_id and again.status == "completed", (first, again)
    batch_again, = bulk(item(note, tid=tid))
    assert batch_first.status == "completed" and batch_again.status == "completed" and batch_again.replayed, batch_again
    assert (held(A_), held(B_)) == (Decimal("80"), Decimal("70"))          # each moved once


TESTS = [
    test_a_payment_under_an_exchange_note_is_refused_and_the_exchange_moves_under_that_key_afterwards,
    test_a_payment_under_a_conversion_note_is_refused_and_the_conversion_moves_under_that_key_afterwards,
    test_a_refused_payment_frees_its_key_for_the_same_payment_with_another_note,
    test_in_a_batch_that_item_fails_and_the_two_good_ones_beside_it_go,
    test_the_signed_payment_refuses_the_same_and_pays_a_plain_note,
    test_ref_and_notes_that_only_contain_the_words_go_through,
    test_a_payment_that_is_through_is_still_answered,
]


def _alarm(signum, frame):
    raise TimeoutError("the scenario did not end")


if __name__ == "__main__":
    failed = 0
    signal.signal(signal.SIGALRM, _alarm)
    for t in TESTS:
        signal.alarm(60)
        try:
            t()
            print(f"PASS  {t.__name__}")
        except BaseException as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL  {t.__name__}: {type(e).__name__}: {str(e)[:600]}")
        finally:
            signal.alarm(0)
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
