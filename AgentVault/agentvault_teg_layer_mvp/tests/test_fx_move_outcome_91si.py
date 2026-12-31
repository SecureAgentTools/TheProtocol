"""91-SI: POST /admin/fx/move/outcome answers whoever asked for an fx/move leg what became of it, and moves nothing.

A frame whose exchange was cut between its lock and its credit has to read the credit on the OTHER frame's TEG before it
returns anything. GET /admin/fx/move/{key} is for a frame's own callers: another frame is refused it (403, the admin scope),
because it would answer about any key. This route is on the FX routes a named peer may call, and answers another frame only
about a move fx_peer_moves names as its own:

  - a same-root peer and a partner root's frame hear about their own leg, and are refused (403) one of this frame's own or
    of another frame's; a key that holds nothing answers that nothing is under it; this frame's own callers hear any key;
  - an ended or stale treaty changes nothing: a frame still hears about its own move;
  - a leg left pending by a process that stopped is written down after two minutes, and reads as not run; a younger one
    stays in flight;
  - a frame this TEG does not name reaches the route no more than it reaches the other FX routes;
  - a record that cannot be read answers nothing (503);
  - the route moves, emits and creates nothing, and refuses an empty or an overlong key.

Real admin check (certificates minted here), real FX mover and sessions against a THROWAWAY Postgres (DATABASE_URL), never a
production schema. Runner style (python tests/test_fx_move_outcome_91si.py) for the CI job's "<passed>/<total> passed".
"""
import ast
import inspect
import signal
import sys
import uuid
from decimal import Decimal

sys.path.insert(0, "/app")
sys.path.insert(0, __file__.rsplit("/", 1)[0])

import test_fx_partner_moves_v0685 as base                                          # noqa: E402  (sets the env it needs)
from sqlalchemy import text                                                         # noqa: E402

from src.teg_core_service.database.models import TEGTransaction, TransactionStatus  # noqa: E402

OUTCOME = "/api/v1/admin/fx/move/outcome"
tr, fp = base.tr, sys.modules["src.teg_core_service.core.fx_peers"]
OWN_REG, PEER_REG, PARTNER_REG = base.OWN_REG, base.PEER_REG, base.PARTNER_REG
RESERVE, AGENT, AGENT2 = base.RESERVE, base.AGENT, base.AGENT2
_ok, _refused = base._ok, base._refused


def ask(caller, key):
    return base.CLIENT.post(OUTCOME, headers=base._headers(caller), json={"idempotency_key": key})


def said(caller, key, what):
    r = ask(caller, key)
    _ok(r, what)
    return r.json()


def moves():
    """An own leg into the reserve and a payout out of it, and one payout of a same-root peer and one of a partner root."""
    _ok(base.move(OWN_REG, AGENT, "@fx_reserve", 9, key="own-lock-1"), "this frame's own lock")
    _ok(base.move(PEER_REG, "@fx_reserve", AGENT2, 6, key="peer-credit-1"), "a peer's credit leg")
    _ok(base.move(PARTNER_REG, "@fx_reserve", AGENT2, 7, key="partner-credit-1"), "a partner's credit leg")


def pending_leg(key, *, seconds_old, sender=RESERVE, receiver=AGENT2, amount="4"):
    db = base.SessionLocal()
    try:
        db.add(TEGTransaction(transaction_id=str(uuid.uuid4()), sender_agent_id=sender, receiver_agent_id=receiver,
                              amount=Decimal(amount), status=TransactionStatus.PENDING, transaction_type="transfer",
                              attached_message=f"fxref:{key}"))
        db.commit()
    finally:
        db.close()
    with base.engine.begin() as c:
        c.execute(text("UPDATE teg_transactions SET timestamp = now() - make_interval(secs => :s) WHERE attached_message = :r"),
                  {"s": seconds_old, "r": f"fxref:{key}"})


def record_as(key, domain):
    with base.engine.begin() as c:
        c.execute(text(fp.RECORD_SQL), {"key": key, "peer": domain})


def test_a_peer_of_this_root_hears_about_its_own_leg_and_no_others():
    base.seed(mode="enforce")
    base.live_list()
    moves()
    before, n = base.balances(), base.transactions()
    got = said(PEER_REG, "peer-credit-1", "a peer reading its own credit leg")
    assert got["moved"] is True and got["in_flight"] is False and len(got["executions"]) == 1, got
    e = got["executions"][0]
    assert (e["status"], e["from_did"], e["to_did"], Decimal(e["amount"])) == ("completed", "@fx_reserve", AGENT2, Decimal("6")), e
    for key, what in (("own-lock-1", "this frame's own lock"), ("partner-credit-1", "a partner's leg")):
        r = ask(PEER_REG, key)
        _refused(r, 403, f"a peer was answered about {what}", says="not this frame's")
        assert AGENT not in r.text and AGENT2 not in r.text, r.text[:300]
    nothing = said(PEER_REG, "never-ran-1", "a peer asking about a key that holds nothing")
    assert nothing["executions"] == [] and nothing["moved"] is False and nothing["in_flight"] is False, nothing
    assert said(OWN_REG, "peer-credit-1", "this frame reading a peer's leg")["moved"] is True
    assert said(OWN_REG, "own-lock-1", "this frame reading its own leg")["moved"] is True
    assert base.balances() == before and base.transactions() == n, "a question moved something"


def test_a_partner_root_hears_about_its_own_leg_also_when_its_list_is_old_or_it_is_off_it():
    base.seed()
    base.live_list()
    moves()
    before, n = base.balances(), base.transactions()
    assert said(PARTNER_REG, "partner-credit-1", "a partner reading its own leg")["moved"] is True
    for key, what in (("own-lock-1", "this frame's own lock"), ("peer-credit-1", "a same-root peer's leg")):
        _refused(ask(PARTNER_REG, key), 403, f"a partner was answered about {what}", says="not this frame's")
    base.live_list(age=10_000)                                   # the list has gone stale
    assert said(PARTNER_REG, "partner-credit-1", "a partner on a stale list")["moved"] is True
    base.live_list(partner=(), refused=(base.PARTNER,))          # the treaty has ended here
    assert said(PARTNER_REG, "partner-credit-1", "a partner after its treaty ended")["moved"] is True
    _refused(ask(PARTNER_REG, "own-lock-1"), 403, "a partner after its treaty asked about this frame's lock")
    assert base.balances() == before and base.transactions() == n


def test_a_leg_of_a_stopped_process_reads_as_not_run_after_two_minutes():
    base.seed(mode="enforce")
    base.live_list()
    before = base.balances()
    pending_leg("young-1", seconds_old=20)
    record_as("young-1", base.PEER)
    pending_leg("old-1", seconds_old=600)
    record_as("old-1", base.PEER)
    young = said(PEER_REG, "young-1", "a leg that is still running")
    assert young["in_flight"] is True and young["moved"] is False, young
    old = said(PEER_REG, "old-1", "a leg whose process stopped")
    assert old["in_flight"] is False and old["moved"] is False, old
    assert [e["status"] for e in old["executions"]] == ["failed"], old
    again = said(PEER_REG, "old-1", "the same question again")
    assert again == old, again
    assert base.balances() == before, "writing a stopped leg down moved something"
    # another frame's stopped leg is not written down by a question of somebody else
    pending_leg("old-2", seconds_old=600)
    record_as("old-2", base.PARTNER)
    _refused(ask(PEER_REG, "old-2"), 403, "a peer asked about a partner's leg")
    with base.engine.connect() as c:
        status = c.execute(text("SELECT status FROM teg_transactions WHERE attached_message = 'fxref:old-2'")).scalar()
    assert str(status).lower() == "pending", status


def test_a_frame_this_teg_does_not_name_does_not_reach_the_route():
    base.seed(peers=f"{base.PARTNER}=50", mode="enforce")
    base.live_list()
    r = ask(PEER_REG, "anything-1")
    _refused(r, 403, "an unnamed frame reached the outcome route", says="FX peer")


def test_a_record_that_cannot_be_read_answers_nothing():
    base.seed(mode="enforce")
    base.live_list()
    moves()
    with base.engine.begin() as c:
        c.execute(text("ALTER TABLE fx_peer_moves RENAME TO fx_peer_moves_away"))
    try:
        _refused(ask(PEER_REG, "peer-credit-1"), 503, "an unreadable record", says="could not be read")
    finally:
        with base.engine.begin() as c:
            c.execute(text("ALTER TABLE fx_peer_moves_away RENAME TO fx_peer_moves"))


def test_the_question_takes_no_statement_that_moves_or_emits_and_refuses_a_bad_key():
    tree = ast.parse(inspect.getsource(tr.fx_move_outcome))
    called = {getattr(n.func, "attr", None) or getattr(n.func, "id", None) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    forbidden = {"add", "delete", "merge", "execute", "execute_transfer", "get_or_create", "get_balance", "emit", "require_ledger",
                 "fx_move", "update"}
    assert not called & forbidden, called & forbidden
    base.seed(mode="enforce")
    base.live_list()
    for key in ("", " ", "k" * 129):
        _refused(ask(PEER_REG, key), 422, f"key {key[:10]!r}")
    assert ("POST", OUTCOME) in fp.FX_ROUTES


TESTS = [
    test_a_peer_of_this_root_hears_about_its_own_leg_and_no_others,
    test_a_partner_root_hears_about_its_own_leg_also_when_its_list_is_old_or_it_is_off_it,
    test_a_leg_of_a_stopped_process_reads_as_not_run_after_two_minutes,
    test_a_frame_this_teg_does_not_name_does_not_reach_the_route,
    test_a_record_that_cannot_be_read_answers_nothing,
    test_the_question_takes_no_statement_that_moves_or_emits_and_refuses_a_bad_key,
]


def _alarm(signum, frame):
    raise TimeoutError("scenario exceeded 90 s (a hang is the failure)")


if __name__ == "__main__":
    failed = 0
    signal.signal(signal.SIGALRM, _alarm)
    for t in TESTS:
        signal.alarm(90)
        try:
            t()
            print(f"PASS  {t.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            import traceback
            print(f"FAIL  {t.__name__}: {str(e)[:400]}")
            traceback.print_exc()
        finally:
            signal.alarm(0)
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
