"""V0687 87-EV: the event of a balance change names what moved the units by a code, never by a text that a person typed.

The journal and the transaction keep the reason as it was given, and an administrator's pages read it there. The event says
one of the codes of core/event_kinds:

  1. every tag the source gives a movement is one of them, or a mover's name with the caller's reason behind it;
  2. a code passes as it is, the four that change the supply among them; any other reason reads `<mover>other`;
  3. through the five real doors (the treasury pays, the treasury takes back, the fee account pays, the waterfall, the
     exchange), with the service a TEG boots with, the journal's real trigger and the outbox's real cycle: a typed reason is
     on the journal's rows and in no event of the ledger, and the rest of the event is the one the same move with a code
     gives. Against a THROWAWAY database from DATABASE_URL, in a schema of its own (the world of test_issue_reason_v0687).

Run:  python tests/test_event_kind_v0687.py   (inside a container with the TEG deps, PYTHONPATH naming src)
"""
import ast
import json
import re
import sys
import uuid
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_issue_reason_v0687 as issues  # noqa: E402  (its base sets the environment and the source path)
from teg_core_service.core import event_kinds as ek  # noqa: E402

base = issues.base
TYPED = "Zq7 left in a hurry, ask at the desk"
SUPPLY = {"mint", "dispute_comp", "slash", "burn"}


def _tags(source):
    """(the tags a file gives as they stand, the names a caller's reason is put behind)."""
    told = set(re.findall(r"teg\.entry_type'\s*(?:,|=)\s*'(\w+)'", source) + re.findall(r"teg\.entry_type = '(\w+)'", source))
    behind = set()
    for call in (n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Call)):
        for value in (k.value for k in call.keywords if k.arg == "entry_type"):
            value = value.value if isinstance(value, ast.Subscript) else value
            if isinstance(value, ast.Constant) and value.value:
                told.add(value.value)
            elif isinstance(value, ast.JoinedStr):
                behind.add(value.values[0].value)
            else:
                assert isinstance(value, ast.Name) and value.id == "entry_type", ast.unparse(value)   # handed on as it came
    return told, behind


def test_every_tag_of_the_source_is_one_the_event_can_say():
    src = Path(ek.__file__).resolve().parents[1]
    found = [_tags(p.read_text(encoding="utf-8")) for p in sorted(src.rglob("*.py"))]
    told, behind = set().union(*(t for t, _ in found)), set().union(*(b for _, b in found))
    assert {"mint", "stake_lock", "bridge_lock", "cross_teg_credit", "cross_teg_lock_async", "reward_claim"} <= told, told
    assert told <= ek.KINDS, told - ek.KINDS
    assert behind == set(ek.MOVERS), behind
    assert SUPPLY | {"transfer", "mixed", "unknown"} <= ek.KINDS


def test_a_code_passes_and_any_other_reason_reads_other():
    for kind in ek.KINDS:
        assert ek.event_kind(kind) == kind
    for mover in ek.MOVERS:
        for reason in ek.REASONS:
            assert ek.event_kind((mover + reason)[:48]) == mover + reason, (mover, reason)    # none is cut by the column
        for reason in (TYPED, "", "Genesis_grant", "genesis_grant ", "genesis_grants", "mint", "Req #12: " + TYPED, "rcv"):
            assert ek.event_kind((mover + reason)[:48]) == mover + "other", (mover, reason)
        assert ek.event_kind(mover + "allocation:proj-017") == mover + "allocation"
        assert ek.event_kind(mover + "other") not in SUPPLY
    for odd in (TYPED, "", "Mint", "mint ", "burned", "reward", "slash:" + TYPED):
        assert ek.event_kind(odd) == "other", odd


def test_a_typed_reason_is_on_the_journal_and_in_no_event_of_the_ledger():
    async def body(eng, Session, issue, events, row):
        from teg_core_service.api.v1 import endpoints_exchange_admin as ex
        from teg_core_service.api.v1 import endpoints_treasury as tr
        asked = ex.require_ledger
        ex.require_ledger = tr.require_ledger               # the ledger is well, as in the base's world

        async def moves(reason):
            """The five doors, once each; (the journal's new tags, the ledger's events) in their order."""
            db, before = Session(), len(base._journal(eng))
            move = dict(amount=Decimal("2"), reason=reason)
            on = dict(is_admin=True, db=db)
            try:
                await tr.treasury_transfer(tr.TreasuryTransferRequest(target_agent_id=base.FEECOLL, **move), idempotency_key=None, **on)
                await tr.treasury_receive(tr.TreasuryReceiveRequest(source_agent_id=base.SENDER, **move), idempotency_key=None, **on)
                await tr.fee_collector_distribute(
                    tr.FeeCollectorDistributeRequest(target_agent_id=base.RECEIVER, **move), idempotency_key=None, **on)
                await tr.reward_fund(tr.RewardFundRequest(target_agent_id=base.RECEIVER, **move), idempotency_key=None, **on)
                await ex.exchange_move(ex.ExchangeMoveRequest(from_did=base.SENDER, to_did="@exchange_escrow",
                                                              idempotency_key=str(uuid.uuid4()), **move), **on)
            finally:
                db.close()
            tags = [r[3] for r in base._journal(eng)[before:]]
            seen = len([e for e in await events() if e["event_type"] == "LedgerBalanceChanged"])
            return tags, [e["data"] for e in await events() if e["event_type"] == "LedgerBalanceChanged"][seen - 5:]
        try:
            typed, coded = await moves(TYPED), await moves("audit_correction")
        finally:
            ex.require_ledger = asked
        doors = ["treasury_", "treasury_rcv_", "fee_dist_", "reward_", "exchange_"]
        for (tags, told), reason, says in ((typed, TYPED, "other"), (coded, "audit_correction", "audit_correction")):
            assert list(dict.fromkeys(tags)) == [(d + reason)[:48] for d in doors], tags        # kept as it was given
            assert [e["kind"] for e in told] == [d + says for d in doors], told
        assert "Zq7" not in json.dumps(typed[1]), typed[1]

        def rest(event):
            return {k: v for k, v in event.items() if k not in ("kind", "txid")}
        assert [rest(e) for e in typed[1]] == [rest(e) for e in coded[1]]
        assert all(Decimal(e["net"]) == 0 and len(e["entries"]) == 2 for e in typed[1]), typed[1]
    base._run(issues._with_issues(body))


TESTS = [
    test_every_tag_of_the_source_is_one_the_event_can_say,
    test_a_code_passes_and_any_other_reason_reads_other,
    test_a_typed_reason_is_on_the_journal_and_in_no_event_of_the_ledger,
]

if __name__ == "__main__":
    failed = 0
    for t in TESTS:
        try:
            t()
            print(f"PASS  {t.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            import traceback
            print(f"FAIL  {t.__name__}: {e}")
            traceback.print_exc()
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
