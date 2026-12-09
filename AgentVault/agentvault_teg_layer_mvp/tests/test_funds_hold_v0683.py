"""V0683 83-FE: the funds hold on this TEG, ready to enforce. On a real Postgres, as test_funds_hold_v0682.

- An escalation lets ONE named slash take units out of a held account: it records the slash it was given for, and the
  drain into the treasury passes only when it names that slash (an escalation recorded for another slash, or for none,
  refuses and moves nothing).
- An escalation lifts its own hold only: another hold placed in enforce still covers what it covers (the whole account,
  or its stated amount's floor), and a hold placed in shadow is never escalated (it holds nothing back), nor does an
  escalation recorded on one let anything past.
- What a hold refuses is decided by the holds placed in enforce: a hold placed in shadow beside one placed in enforce is
  only noted, at the routes, in the drain and in the database check.
- A hold names the registry that placed it, and the list of holds reads page by page, so a registry's orphan sweep
  releases only its own holds and sees all of them.
- A hold that lands while a batch is checked refuses only its own items: the batch is checked again and the rest moves.
- The database check, on the balance a debit's own update leaves: an escalation lifts its own hold only (another whole
  hold refuses, another stated hold keeps its floor, so two drains that each read enough before either moved cannot
  leave less between them), and an escalation of a hold placed in shadow is never spent. The other holds it reads
  are those placed in enforce while it enforces, and every hold on trial (as enforce would reckon them).

Each scenario checks the balances it touched and that the sum of all balances is unchanged. Runner style (python
tests/test_funds_hold_v0683.py, "<passed>/<total> passed") with the helpers of test_funds_hold_v0682.

RED on the V0682 tip a5ab1de62: an escalation names no slash and passes any drain; a shadow hold's scope is enforced
once an enforce hold exists; a hold carries no placer and the list has no pages; a hold landing mid-batch fails the
whole batch.
"""
import os
import signal
import sys
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_funds_hold_v0682 as base                                               # noqa: E402
from test_funds_hold_v0682 import (                                                # noqa: E402
    HELD, PART, OK, RECEIVER, backstop_rows, balances, call, conserved, direct, direct_refused, end, engine, fh, fhr,
    refused, seed, text, tok, tr, transfer, tx, unchanged, used,
)
from src.teg_core_service.api.v1.schemas import BulkTransferItem, BulkTransferRequest  # noqa: E402


def place(agent, amount=None, mode="enforce", act=None, source="admin", placed_by=None):
    return call(fhr.place_hold, is_admin=True,
                req=fhr.PlaceHold(agent_id=agent, amount=None if amount is None else Decimal(amount), source=source,
                                  mode=mode, act_id=act or f"place-{agent[-10:]}-{amount}-{mode}", expires_at=end(),
                                  placed_by=placed_by))


def escalate(hold_id, esc, max_amount, slash_ref):
    return call(fhr.escalate_hold, hold_id=hold_id, is_admin=True,
                req=fhr.EscalateHold(escalation_id=esc, max_amount=Decimal(max_amount), slash_ref=slash_ref))


def receive(source, amount, esc=None, slash_ref=None, ref="slash-ref-1"):
    return dict(is_admin=True, idempotency_key=None,
                request=tr.TreasuryReceiveRequest(source_agent_id=source, amount=Decimal(amount), reason="slash",
                                                  reference_id=ref, funds_hold_escalation_id=esc,
                                                  funds_hold_slash_ref=slash_ref))


# ------------------------------------------------------------------------------------------------ one named slash
def test_an_escalation_lets_only_the_slash_it_names_take_units():
    treasury = seed()
    h = place(HELD)
    before = balances()
    out = escalate(h.hold_id, "esc-named-0001", "30", "slash-101")
    assert out.slash_ref == "slash-101" and out.used_amount == Decimal("0"), out
    refused(tr.treasury_receive, 423, fh.CODE, "names no slash", **receive(HELD, "10", "esc-named-0001"))
    refused(tr.treasury_receive, 423, fh.CODE, "another slash", **receive(HELD, "10", "esc-named-0001", "slash-202"))
    unchanged(before)
    assert used("esc-named-0001") == Decimal("0")
    call(tr.treasury_receive, **receive(HELD, "10", "esc-named-0001", "slash-101"))
    assert used("esc-named-0001") == Decimal("10")
    after = balances()
    assert after[HELD] == Decimal("90") and after[treasury] == Decimal("10"), after
    conserved(before)


def test_an_escalation_must_name_its_slash_and_keeps_it():
    seed()
    h = place(HELD)
    try:
        fhr.EscalateHold(escalation_id="esc-noslash-01", max_amount=Decimal("5"))
    except Exception as e:  # noqa: BLE001  pydantic refuses the body before the route runs
        assert "slash_ref" in str(e), e
    else:
        raise AssertionError("an escalation without the slash it is for was accepted")
    escalate(h.hold_id, "esc-keeps-0001", "20", "slash-301")
    assert escalate(h.hold_id, "esc-keeps-0001", "20", "slash-301").replay
    refused(fhr.escalate_hold, 409, "funds_hold_escalation_reused", hold_id=h.hold_id, is_admin=True,
            req=fhr.EscalateHold(escalation_id="esc-keeps-0001", max_amount=Decimal("20"), slash_ref="slash-302"))
    listed = call(fhr.get_hold, hold_id=h.hold_id, is_admin=True)
    assert [(e.escalation_id, e.slash_ref) for e in listed.escalations] == [("esc-keeps-0001", "slash-301")], listed


def test_an_escalation_recorded_before_it_named_a_slash_lets_none_take():
    seed()
    h = place(HELD)
    before = balances()
    with engine.begin() as c:   # a row the V0682 route wrote: no slash named
        c.execute(text("INSERT INTO teg_funds_hold_escalations (escalation_id, hold_id, agent_id, max_amount, used_amount) "
                       "VALUES ('esc-legacy-0001', :h, :a, 50, 0)"), {"h": h.hold_id, "a": HELD})
    refused(tr.treasury_receive, 423, fh.CODE, "names no slash", **receive(HELD, "10", "esc-legacy-0001", "slash-401"))
    unchanged(before)


# ------------------------------------------------------------------------------------------------ one hold each
def test_a_hold_placed_in_shadow_is_not_escalated():
    seed()
    h = place(HELD, None, mode="shadow", act="place-shadow-esc-01")
    refused(fhr.escalate_hold, 409, "funds_hold_not_enforced", "placed in shadow", hold_id=h.hold_id, is_admin=True,
            req=fhr.EscalateHold(escalation_id="esc-shadow-0001", max_amount=Decimal("50"), slash_ref="slash-501"))
    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM teg_funds_hold_escalations")).scalar() == 0


def test_an_escalation_of_a_shadow_hold_lets_nothing_past_an_enforced_one():
    seed()
    place(HELD, None, mode="enforce", act="place-enf-0001")
    shadow = place(HELD, None, mode="shadow", act="place-shd-0001")
    before = balances()
    with engine.begin() as c:   # an escalation the route no longer records (written before it refused)
        c.execute(text("INSERT INTO teg_funds_hold_escalations (escalation_id, hold_id, agent_id, max_amount, used_amount, "
                       "slash_ref) VALUES ('esc-shadow-0002', :h, :a, 50, 0, 'slash-502')"),
                  {"h": shadow.hold_id, "a": HELD})
    refused(tr.treasury_receive, 423, fh.CODE, "placed in shadow", **receive(HELD, "10", "esc-shadow-0002", "slash-502"))
    unchanged(before)
    assert used("esc-shadow-0002") == Decimal("0")


def test_an_escalation_lifts_its_own_hold_only():
    seed()
    other = place(HELD, None, mode="enforce", act="place-other-0001")
    mine = place(HELD, None, mode="enforce", act="place-mine-00001")
    escalate(mine.hold_id, "esc-own-000001", "30", "slash-601")
    before = balances()
    e = refused(tr.treasury_receive, 423, fh.CODE, "Another hold covers what this drain takes", other.hold_id,
                **receive(HELD, "10", "esc-own-000001", "slash-601"))
    assert mine.hold_id not in str(e.detail).split("(", 1)[-1].split(")", 1)[0], e.detail
    unchanged(before)
    assert used("esc-own-000001") == Decimal("0")


def test_an_escalation_of_the_whole_account_takes_down_to_a_stated_holds_floor_and_no_further():
    treasury = seed()
    place(PART, "30", mode="enforce", act="place-floor-0001")         # keeps 30 of the 100
    whole = place(PART, None, mode="enforce", act="place-whole-0001")
    escalate(whole.hold_id, "esc-floor-0001", "80", "slash-701")
    before = balances()
    call(tr.treasury_receive, **receive(PART, "60", "esc-floor-0001", "slash-701"))       # leaves 40: above the floor
    refused(tr.treasury_receive, 423, fh.CODE, "Another hold covers what this drain takes",
            **receive(PART, "20", "esc-floor-0001", "slash-701", ref="slash-ref-2"))       # would leave 20 < 30
    after = balances()
    assert after[PART] == Decimal("40") and after[treasury] == Decimal("60"), after
    assert used("esc-floor-0001") == Decimal("60")
    conserved(before)


# ------------------------------------------------------------------------------------------------ the database check
def test_the_database_check_keeps_another_holds_floor_on_an_escalated_debit():
    # what two drains leave when each read enough at the route before either moved: the check reads the balance the
    # debit's own update leaves, so the one that would leave less than the stated hold keeps is refused
    seed()
    place(PART, "30", mode="enforce", act="place-dbfl-0001")            # keeps 30 of the 100
    whole = place(PART, None, mode="enforce", act="place-dbwh-0001")
    escalate(whole.hold_id, "esc-dbfloor-01", "100", "slash-801")
    before = balances()
    direct_refused(PART, "-80", mark="esc:esc-dbfloor-01")              # would leave 20 < 30
    unchanged(before)
    assert used("esc-dbfloor-01") == Decimal("0")
    direct(PART, "-70", mark="esc:esc-dbfloor-01")                      # leaves 30: the floor, no further
    assert balances()[PART] == Decimal("30")
    assert used("esc-dbfloor-01") == Decimal("70")
    assert {k: v for k, v in balances().items() if k != PART} == {k: v for k, v in before.items() if k != PART}


def test_the_database_check_lets_an_escalation_past_no_other_whole_hold():
    seed()
    place(HELD, None, mode="enforce", act="place-dbot-0001")
    mine = place(HELD, None, mode="enforce", act="place-dbmn-0001")
    escalate(mine.hold_id, "esc-dbown-0001", "50", "slash-802")
    before = balances()
    direct_refused(HELD, "-10", mark="esc:esc-dbown-0001")
    unchanged(before)
    assert used("esc-dbown-0001") == Decimal("0")


def test_the_database_check_spends_no_escalation_of_a_hold_placed_in_shadow():
    # a trial TEG notes what enforce would refuse; an escalation recorded on a hold placed in shadow (the route refuses
    # to record one) lets nothing past, so the debit is noted and the escalation keeps its maximum
    seed(backstop="shadow")
    shadow = place(HELD, None, mode="shadow", act="place-dbsh-0001")
    with engine.begin() as c:
        c.execute(text("INSERT INTO teg_funds_hold_escalations (escalation_id, hold_id, agent_id, max_amount, used_amount, "
                       "slash_ref) VALUES ('esc-dbshadow-1', :h, :a, 50, 0, 'slash-803')"),
                  {"h": shadow.hold_id, "a": HELD})
    direct(HELD, "-10", mark="esc:esc-dbshadow-1")
    assert used("esc-dbshadow-1") == Decimal("0")
    assert [(r[1], r[2]) for r in backstop_rows(HELD)] == [("would_refuse", "esc:esc-dbshadow-1")], backstop_rows(HELD)


def test_control_the_database_check_spends_an_escalation_with_no_other_hold():
    seed()
    mine = place(HELD, None, mode="enforce", act="place-dbct-0001")
    escalate(mine.hold_id, "esc-dbctl-0001", "50", "slash-804")
    direct(HELD, "-10", mark="esc:esc-dbctl-0001")
    assert balances()[HELD] == Decimal("90")
    assert used("esc-dbctl-0001") == Decimal("10")
    assert backstop_rows(HELD) == []



def test_the_database_check_passes_an_escalated_debit_beside_a_hold_placed_in_shadow():
    # enforcing, only the holds placed in enforce decide: a whole hold placed in shadow beside the escalated one bars
    # nothing, and the escalation lets its slash take
    seed()
    place(HELD, None, mode="shadow", act="place-dbmx-0001")
    mine = place(HELD, None, mode="enforce", act="place-dbmx-0002")
    escalate(mine.hold_id, "esc-dbmix-0001", "50", "slash-805")
    before = balances()
    direct(HELD, "-10", mark="esc:esc-dbmix-0001")
    assert balances()[HELD] == Decimal("90")
    assert used("esc-dbmix-0001") == Decimal("10")
    assert {k: v for k, v in balances().items() if k != HELD} == {k: v for k, v in before.items() if k != HELD}


def test_the_database_check_on_trial_reckons_every_other_hold_on_an_escalated_debit():
    # on trial the check reckons every hold as enforce would: a whole hold placed in shadow beside the escalated one
    # covers the debit, so the debit is only noted and the escalation keeps its maximum
    seed(backstop="shadow")
    place(HELD, None, mode="shadow", act="place-dbtr-0001")
    mine = place(HELD, None, mode="enforce", act="place-dbtr-0002")
    escalate(mine.hold_id, "esc-dbtrial-01", "50", "slash-806")
    direct(HELD, "-10", mark="esc:esc-dbtrial-01")
    assert balances()[HELD] == Decimal("90")                          # a check on trial refuses nothing
    assert used("esc-dbtrial-01") == Decimal("0")
    assert [(r[1], r[2]) for r in backstop_rows(HELD)] == [("would_refuse", "esc:esc-dbtrial-01")], backstop_rows(HELD)

# ------------------------------------------------------------------------------------------------ mixed modes
def test_a_shadow_hold_beside_an_enforced_one_is_only_noted():
    seed()
    place(PART, "30", mode="enforce")
    place(PART, None, mode="shadow")                      # the whole account, in trial
    before = balances()
    transfer(PART, "50", "1")                             # leaves 49: the enforced 30 stays
    assert balances()[PART] == Decimal("49")
    refused(tok.transfer_tokens, 423, fh.CODE, sender_id=PART, idempotency_key=None, **tx("20"))   # would leave 28
    conserved(before)
    direct(PART, "-10")                                   # the database check on its own: leaves 39, the enforced 30 stays
    direct_refused(PART, "-10")                           # would leave 29
    assert balances()[PART] == Decimal("39")
    with engine.connect() as c:
        decisions = [r[0] for r in c.execute(text("SELECT decision FROM teg_funds_hold_backstop WHERE agent_id = :a"),
                                              {"a": PART}).fetchall()]
    assert decisions and set(decisions) == {"would_refuse"}, decisions   # the shadow hold's scope is noted


def test_the_drain_needs_no_escalation_for_what_only_a_shadow_hold_covers():
    treasury = seed()
    place(PART, "30", mode="enforce")
    place(PART, None, mode="shadow")
    before = balances()
    call(tr.treasury_receive, **receive(PART, "60"))      # leaves 40: only the shadow hold covers it
    refused(tr.treasury_receive, 423, fh.CODE, **receive(PART, "20", ref="slash-ref-2"))   # would leave 20 < 30
    after = balances()
    assert after[PART] == Decimal("40") and after[treasury] == Decimal("60"), after
    conserved(before)


def test_control_only_shadow_holds_refuse_nothing():
    seed()
    place(PART, None, mode="shadow")
    place(PART, "90", mode="shadow")
    transfer(PART, "50", "1")
    direct(PART, "-10")
    assert balances()[PART] == Decimal("39")


# ------------------------------------------------------------------------------------------------ who placed it
def test_a_hold_names_its_placer_and_the_list_reads_page_by_page():
    seed()
    mine = [place(a, "5", act=f"act-mine-{i:04d}", placed_by="reg-a1b2c3d4")
            for i, a in enumerate((HELD, PART, OK))]
    theirs = place(RECEIVER, "5", act="act-theirs-001", placed_by="reg-ffff0000")
    older = place(HELD, "7", act="act-older-0001")           # placed before holds named their placer
    assert [m.placed_by for m in mine] == ["reg-a1b2c3d4"] * 3 and theirs.placed_by == "reg-ffff0000"
    assert older.placed_by is None
    listed = call(fhr.list_holds, is_admin=True, agent_id=None, limit=100, offset=0, placed_by="reg-a1b2c3d4")
    assert {x.hold_id for x in listed} == {m.hold_id for m in mine}, listed
    pages, offset = [], 0
    while True:
        page = call(fhr.list_holds, is_admin=True, agent_id=None, limit=2, offset=offset, placed_by=None)
        pages.append([x.hold_id for x in page])
        if len(page) < 2:
            break
        offset += 2
    seen = [h for p in pages for h in p]
    assert len(seen) == 5 and set(seen) == {m.hold_id for m in mine} | {theirs.hold_id, older.hold_id}, pages


# ------------------------------------------------------------------------------------------------ the batch
def test_a_hold_landing_while_a_batch_is_checked_refuses_only_its_own_items():
    seed()
    place(HELD)
    before = balances()
    real = fh.held_refusal
    seen = []

    def checked_before_the_hold(db, agent_id, route, debit=None):
        if agent_id == HELD and not seen:      # the first check ran before the hold landed
            seen.append(agent_id)
            return None
        return real(db, agent_id, route, debit)

    fh.held_refusal = checked_before_the_hold
    try:
        items = [BulkTransferItem(sender_agent_id=HELD, receiver_agent_id=RECEIVER, amount="10"),
                 BulkTransferItem(sender_agent_id=OK, receiver_agent_id=RECEIVER, amount="10")]
        res = call(tok.bulk_transfer_tokens, request=BulkTransferRequest(transfers=items), is_admin=True)
    finally:
        fh.held_refusal = real
    assert seen == [HELD], seen
    assert [x.status for x in res.results] == ["failed", "completed"], res.results
    assert fh.CODE in (res.results[0].error or ""), res.results[0]
    after = balances()
    assert after[HELD] == Decimal("100") and after[OK] == Decimal("90") and after[RECEIVER] == Decimal("10"), after
    conserved(before)


TESTS = [
    test_an_escalation_lets_only_the_slash_it_names_take_units,
    test_an_escalation_must_name_its_slash_and_keeps_it,
    test_an_escalation_recorded_before_it_named_a_slash_lets_none_take,
    test_a_hold_placed_in_shadow_is_not_escalated,
    test_an_escalation_of_a_shadow_hold_lets_nothing_past_an_enforced_one,
    test_an_escalation_lifts_its_own_hold_only,
    test_an_escalation_of_the_whole_account_takes_down_to_a_stated_holds_floor_and_no_further,
    test_the_database_check_keeps_another_holds_floor_on_an_escalated_debit,
    test_the_database_check_lets_an_escalation_past_no_other_whole_hold,
    test_the_database_check_spends_no_escalation_of_a_hold_placed_in_shadow,
    test_control_the_database_check_spends_an_escalation_with_no_other_hold,
    test_the_database_check_passes_an_escalated_debit_beside_a_hold_placed_in_shadow,
    test_the_database_check_on_trial_reckons_every_other_hold_on_an_escalated_debit,
    test_a_shadow_hold_beside_an_enforced_one_is_only_noted,
    test_the_drain_needs_no_escalation_for_what_only_a_shadow_hold_covers,
    test_control_only_shadow_holds_refuse_nothing,
    test_a_hold_names_its_placer_and_the_list_reads_page_by_page,
    test_a_hold_landing_while_a_batch_is_checked_refuses_only_its_own_items,
]


if __name__ == "__main__":
    failed = 0
    signal.signal(signal.SIGALRM, base._alarm)
    try:
        for t in TESTS:
            signal.alarm(60)
            try:
                t()
                print(f"PASS  {t.__name__}")
            except Exception as e:  # noqa: BLE001
                failed += 1
                import traceback
                print(f"FAIL  {t.__name__}: {e}")
                traceback.print_exc()
            finally:
                signal.alarm(0)
                os.environ["TEG_FUNDS_HOLD_MODE"] = "enforce"
    finally:
        base._cleanup()
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
