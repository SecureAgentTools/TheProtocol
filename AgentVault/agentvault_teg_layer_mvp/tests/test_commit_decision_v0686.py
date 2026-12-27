"""V0686 86-DS: a two-phase transfer's decision to commit is kept before anyone is told to commit, and the record says whether it was taken.

The registry reads a transfer that gave no clear answer from this TEG's own record (POST /admin/forensics/rows, `sent_with_memo`). An ended
transfer without a debit moved nothing only when nobody was told to commit it: the far TEG may have credited the recipient otherwise.

  kept first   the decision is written, together with the debit (V0688 88-OS), before the far TEG is asked; when it cannot be
               written, nothing is committed
  only once    a transfer that was ended while the far TEG prepared (the sweep returned its funds) is not committed any more
  it stays     a decided transfer is never ended: neither the sweep nor an error ends its record, the repeat carries it out (89-HC)
  told         the read by memo says `commit_decided` for every state of a record, a record of an earlier release included, and `confirmed`
               only for a transfer that both TEGs said they had committed: a debit alone says nothing about the far one

Integration test (real Postgres; the real route, coordinator, protocol and store, with the far TEG of test_cross_teg_partner_legs) against a
THROWAWAY database (DATABASE_URL), never a production schema. RED on 6138927a1: all seven. Runner style
(python tests/test_commit_decision_v0686.py) for the CI job's "<passed>/<total> passed".
"""
import asyncio
import signal
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal

sys.path.insert(0, "/app")
sys.path.insert(0, "/app/tests")

import test_cross_teg_partner_legs as legs                                        # noqa: E402  (its module sets the environment)
from fastapi.testclient import TestClient                                         # noqa: E402
from sqlalchemy import text                                                       # noqa: E402

from src.teg_core_service.database.models import CrossTEGTransfer, CrossTEGTransferStatus as S  # noqa: E402
import src.teg_core_service.api.v1.endpoints_forensics as fr                      # noqa: E402

FAR = "teg-layer-amsterdam"
URL = "https://amsterdam.op.test:8443"
STORE = legs.COORD.store


class Stand:
    """One scenario's stand: the far TEG and the parts of this one that a scenario makes fail, put back afterwards."""

    def __enter__(self):
        legs.reset()
        STORE._since = None                  # a fresh database: the ledger's note of its repeat (89-HC) is read anew
        self.kept = [(legs.FACTORY, "far", legs.FACTORY.far), (legs.PROTOCOL, "_complete_transfer", legs.PROTOCOL._complete_transfer),
                     (legs.COORD, "_commit_all_participants", legs.COORD._commit_all_participants), (STORE, "_db_factory", STORE._db_factory)]
        self.client = TestClient(legs.APP)
        self.client.__enter__()
        legs.add(self.client, FAR, URL)
        legs.CALLER["id"] = legs.FRAME_REGISTRY
        return self

    def __exit__(self, *exc):
        for owner, name, was in self.kept:
            setattr(owner, name, was)
        self.client.__exit__(None, None, None)

    def send(self, tid):
        now = datetime.now(timezone.utc)
        return self.client.post("/api/v1/cross-teg/transfer", json={
            "transfer_id": tid, "correlation_id": tid, "source_teg_id": legs.r.settings.teg_id, "source_registry_id": "registry-eu",
            "source_agent_id": legs.SENDER, "target_teg_id": FAR, "target_registry_id": "registry-x", "target_teg_url": URL,
            "target_agent_id": "did:theprotocol:far", "amount": "10", "authorization_token": "t", "memo": f"memo-{tid}",
            "expires_at": (now + timedelta(seconds=120)).isoformat(), "idempotency_key": tid})


async def _fails(*a, **kw):
    raise RuntimeError("the database went away")


def record(tid):
    """What the registry is told about this transfer."""
    now = datetime.now(timezone.utc)
    db = legs.SessionLocal()
    try:
        out = fr.forensic_rows(fr.RowsRequest(sent_with_memo=[fr.SentWithMemo(
            sender=legs.SENDER, since=now - timedelta(hours=1), until=now + timedelta(hours=1), memos=[f"memo-{tid}"])]), True, db)
    finally:
        db.close()
    sent, = out["sent"]
    return sent["status"], sent["commit_decided"], sent["confirmed"], [r["transaction_id"] for r in out["rows"]]


def sweep(tid):
    """Minutes later: the transfer is past its time and the sweep comes by."""
    with legs.engine.begin() as c:
        c.execute(text("UPDATE cross_teg_transfers SET expires_at = now() - interval '1 minute' WHERE transfer_id = :t"), {"t": tid})
    return asyncio.run(legs.COORD.sweep_expired_coordinations())


def asked(*names):
    """What the far TEG was asked to do, of these."""
    return [call for call in legs.FACTORY.far.calls if call[0] in names]


def test_a_transfer_that_went_through_was_decided():
    """Control."""
    with Stand() as s:
        assert s.send("cd-ok").status_code == 200
        assert record("cd-ok") == ("completed", True, True, ["cd-ok"])
        assert legs.balance(legs.SENDER) == (Decimal("90"), Decimal("0"))


def repeat():
    """The repeat of open commits (89-HC), with no wait."""
    return [r.transfer_id for r in asyncio.run(legs.COORD.finish_open_commits(older_than_s=0))]


def test_a_record_decided_without_its_debit_is_carried_out_not_ended():
    """A record as a release before V0688 88-OS could leave it: decided, the debit not written. The sweep leaves it alone (89-HC:
    until then it ended it as failed), the repeat books the debit and asks the far TEG."""
    with Stand():
        now = datetime.now(timezone.utc)
        db = legs.SessionLocal()
        db.add(CrossTEGTransfer(transfer_id="cd-broke", correlation_id="x", source_teg_id=legs.r.settings.teg_id,
                                source_registry_id="registry-eu", source_agent_id=legs.SENDER, target_teg_id=FAR,
                                target_registry_id="registry-x", target_agent_id="did:far", amount=Decimal("10"), status=S.COMMITTED,
                                role="source", phase="commit", memo="memo-cd-broke", expires_at=now - timedelta(minutes=1)))
        db.commit()
        db.close()
        assert record("cd-broke") == ("committed", True, False, [])
        stats = sweep("cd-broke")
        assert (stats["checked"], stats["resumed"], stats["aborted"]) == (0, 0, 0), stats
        assert record("cd-broke") == ("committed", True, False, [])
        assert repeat() == ["cd-broke"]
        assert record("cd-broke") == ("completed", True, True, ["cd-broke"])
        assert asked("commit") == [("commit", "cd-broke")], legs.FACTORY.far.calls
        assert legs.balance(legs.SENDER) == (Decimal("90"), Decimal("0"))


def test_a_debit_whose_credit_the_far_teg_did_not_confirm_is_told_as_that():
    """The sender's record is completed by the debit itself. No sweep takes it up; the repeat does (89-HC)."""
    with Stand() as s:
        class Silent(legs.FarTEG):
            async def commit_transfer(self, *a, **kw):
                await super().commit_transfer(*a, **kw)
                raise RuntimeError("no answer")
        legs.FACTORY.far = Silent()
        res = s.send("cd-half")
        assert res.status_code == 400 and "Partial commit" in res.text, (res.status_code, res.text[:200])
        assert record("cd-half") == ("completed", True, False, ["cd-half"])
        stats = sweep("cd-half")
        assert (stats["resumed"], stats["aborted"]) == (0, 0), stats
        assert record("cd-half") == ("completed", True, False, ["cd-half"])
        legs.FACTORY.far = legs.FarTEG()
        assert repeat() == ["cd-half"]
        assert record("cd-half") == ("completed", True, True, ["cd-half"])
        assert legs.balance(legs.SENDER) == (Decimal("90"), Decimal("0")), "debited once"


def test_the_route_asked_again_finishes_the_transfer_before_it_calls_it_completed():
    """The route answers a retry from its own row before the coordinator is asked (82-SM): the same rule holds there."""
    with Stand() as s:
        class Silent(legs.FarTEG):
            async def commit_transfer(self, *a, **kw):
                raise RuntimeError("no answer")
        legs.FACTORY.far = Silent()
        assert s.send("cd-again").status_code == 400
        res = s.send("cd-again")
        assert res.status_code == 400 and "goes on asking" in res.text, (res.status_code, res.text[:200])
        assert record("cd-again") == ("completed", True, False, ["cd-again"])
        legs.FACTORY.far = legs.FarTEG()
        res = s.send("cd-again")
        assert res.status_code == 200 and res.json()["success"], (res.status_code, res.text[:200])
        assert record("cd-again") == ("completed", True, True, ["cd-again"])
        assert asked("prepare") == [] and asked("commit") == [("commit", "cd-again")], legs.FACTORY.far.calls
        assert legs.balance(legs.SENDER) == (Decimal("90"), Decimal("0")), "debited once"


def test_a_decision_that_cannot_be_kept_commits_nothing():
    """The database goes away for a moment right when the decision is written. Nobody is told to commit, and the funds are free again."""
    with Stand() as s:
        real = STORE._db_factory

        class Far(legs.FarTEG):
            async def prepare_transfer(self, transfer_id, request_data, auth_token):
                def once():                                  # the next thing this TEG writes is its decision
                    STORE._db_factory = real
                    session = next(real())

                    def gone():
                        raise RuntimeError("the database went away")
                    session.commit = gone
                    yield session
                    session.close()
                STORE._db_factory = once
                return await super().prepare_transfer(transfer_id, request_data, auth_token)
        legs.FACTORY.far = Far()
        res = s.send("cd-lost")
        assert res.status_code == 400 and "nothing was committed" in res.text, (res.status_code, res.text[:200])
        assert asked("commit") == [] and asked("abort") == [("abort", "cd-lost")], legs.FACTORY.far.calls
        assert record("cd-lost") == ("compensated", False, False, [])
        assert legs.balance(legs.SENDER) == (Decimal("100"), Decimal("0"))


def test_a_transfer_that_was_ended_while_the_far_teg_prepared_is_not_committed():
    """The sender has 5 locked for something else, and they stay locked: the ended transfer's funds are released once."""
    with Stand() as s:
        with legs.engine.begin() as c:
            c.execute(text("UPDATE agent_teg_profiles SET locked_balance = 5 WHERE agent_id = :a"), {"a": legs.SENDER})

        class Slow(legs.FarTEG):
            async def prepare_transfer(self, transfer_id, request_data, auth_token):
                with legs.engine.begin() as c:
                    c.execute(text("UPDATE cross_teg_transfers SET expires_at = now() - interval '1 minute'"))
                assert (await legs.COORD.sweep_expired_coordinations())["aborted"] == 1
                return await super().prepare_transfer(transfer_id, request_data, auth_token)
        legs.FACTORY.far = Slow()
        res = s.send("cd-late")
        assert res.status_code == 400 and "nothing was committed" in res.text, (res.status_code, res.text[:200])
        assert asked("commit") == [] and asked("abort") == [("abort", "cd-late")], legs.FACTORY.far.calls
        assert record("cd-late") == ("compensated", False, False, [])
        assert legs.balance(legs.SENDER) == (Decimal("100"), Decimal("5"))


def test_an_error_after_the_decision_does_not_hide_it():
    with Stand() as s:
        legs.COORD._commit_all_participants = _fails
        assert s.send("cd-error").status_code == 400
        assert record("cd-error") == ("completed", True, False, ["cd-error"]), "the debit is written with the decision"


def test_the_read_says_for_every_record_whether_anyone_was_told_to_commit():
    """A record of an earlier release keeps no decision of its own when the sweep ended it: its reason says it. One it completed does not say
    whether the far TEG confirmed."""
    no, told_, both = (False, False), (True, False), (True, True)
    states = [(S.INITIATED, "prepare", None, no), (S.FAILED, "abort", "Local prepare failed", no), (S.FAILED, "abort", None, no),
              (S.COMPENSATED, "abort", "Remote prepare failed", no), (S.COMPENSATED, "prepare", "expired_by_sweep", no),
              (S.COMMITTED, "commit", None, told_), (S.COMMITTED, None, None, told_), (S.COMPLETED, "commit", None, told_), (S.COMPLETED, None, None, told_),
              (S.COMPLETED, "done", None, both), (S.FAILED, "commit", "expired_in_commit_phase_operator_review_required", told_),
              (S.FAILED, "abort", "expired_in_commit_phase_operator_review_required", told_), (S.COMPENSATED, "commit", "Unexpected error: x", told_)]
    with Stand():
        now = datetime.now(timezone.utc)
        db = legs.SessionLocal()
        for i, (status, phase, why, _told) in enumerate(states):
            db.add(CrossTEGTransfer(transfer_id=f"cd-{i:02d}", correlation_id="x", source_teg_id="teg-layer", source_registry_id="registry-eu",
                                    source_agent_id=legs.SENDER, target_teg_id=FAR, target_registry_id="registry-x", target_agent_id="did:far",
                                    amount=Decimal("1"), status=status, role="source", phase=phase, error_message=why, memo=f"memo-cd-{i:02d}",
                                    initiated_at=now, expires_at=now))
        db.commit()
        db.close()
        told = {i: record(f"cd-{i:02d}")[1:3] for i in range(len(states))}
    assert told == {i: state[3] for i, state in enumerate(states)}, told


TESTS = [
    test_a_transfer_that_went_through_was_decided,
    test_a_record_decided_without_its_debit_is_carried_out_not_ended,
    test_a_debit_whose_credit_the_far_teg_did_not_confirm_is_told_as_that,
    test_the_route_asked_again_finishes_the_transfer_before_it_calls_it_completed,
    test_a_decision_that_cannot_be_kept_commits_nothing,
    test_a_transfer_that_was_ended_while_the_far_teg_prepared_is_not_committed,
    test_an_error_after_the_decision_does_not_hide_it,
    test_the_read_says_for_every_record_whether_anyone_was_told_to_commit,
]


if __name__ == "__main__":
    failed = 0
    signal.signal(signal.SIGALRM, legs._alarm)
    for t in TESTS:
        signal.alarm(60)
        try:
            t()
            print(f"PASS  {t.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            import traceback
            print(f"FAIL  {t.__name__}: {type(e).__name__}: {e}")
            traceback.print_exc()
        finally:
            signal.alarm(0)
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
