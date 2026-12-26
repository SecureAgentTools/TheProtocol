"""V0688 F8: what arrived here under a deposit reference, from the senders named for it (api/v1/endpoints_forensics.py: POST
/forensics/arrived with `references`).

A passport buy from another registry is funded by its buyer's own send, which carries the message `agdep:<order id>`. The venue's
registry funds the order only up to what arrived for that reference. The send reaches this TEG on three paths, and the read sees each:
  cross    a two-phase receiving row (same currency; an FX route's two-phase egress): the memo is the reference, or a route's leg named
           first and the reference after a space (`fxroute:<route>:egress agdep:<order>`); credited from the credit leg
  local    a plain transfer to the receiver (an FX route's egress to an account of its own registry): the same rule on the attached message
  senders  the pair is filtered in the query: a reference counts only from the senders named for it, so any number of transfers carrying
           a live order's reference from an account nobody named cannot fill the cap
  exact    a memo that only contains the reference, or ends in it without a space, is not it; `_` is no wildcard
  rows     only completed rows: not a prepared or failed one, not the sending side's record, not the credit leg of a receiving row (it
           would count the same units twice), not another receiver, not outside the window
  request  references are read alone (no ids, sender or memos), for a receiver in a window; at most 10, each with 1 to 4 senders

Integration test (real Postgres, the route function called with a real session) against a THROWAWAY database (DATABASE_URL), never a
production schema. Runner style (python tests/test_arrived_references_v0688.py) for the CI job's "<passed>/<total> passed".
"""
import os
import signal
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal

sys.path.insert(0, "/app")

os.environ.setdefault("AUDITED_BALANCE_ENABLED", "false")
os.environ.setdefault("TEG_HOME_FRAME_GUARD_ENABLED", "false")

from sqlalchemy import create_engine, text                                        # noqa: E402
from sqlalchemy.orm import sessionmaker                                           # noqa: E402

from src.teg_core_service.core.db_url import sync_engine_url                      # noqa: E402
from src.teg_core_service.database.models import Base, CrossTEGTransfer, CrossTEGTransferStatus  # noqa: E402
import src.teg_core_service.api.v1.endpoints_forensics as fr                      # noqa: E402

_raw = os.environ.get("DATABASE_URL_SYNC") or os.environ["DATABASE_URL"]
engine = create_engine(sync_engine_url(_raw))
SessionLocal = sessionmaker(bind=engine)

GW = "did:theprotocol:venue.frame:exchange-gateway"        # the venue's gateway account (the receiver)
BUYER = "did:theprotocol:home.frame:buyer"
BUYER2 = "did:theprotocol:home.frame:buyer-two"
ROUTER = "did:theprotocol:venue.frame:fx_router"           # the venue frame's FX router (a local egress comes from it)
FARROUTER = "did:theprotocol:gateway.frame:fx_router"      # the gateway frame's FX router (a two-phase egress comes from it)
DUST = "did:theprotocol:venue.frame:dust"                  # an account nobody named
FLOODER = "did:theprotocol:venue.frame:flooder"            # one that was named, and sent more than the cap
ORD = "3f1c6f7a-0b5e-4d5b-9f17-0a2d9d3b6f01"
ORD2 = "9a1c6f7a-0b5e-4d5b-9f17-0a2d9d3b6f02"
REF, REF2 = f"agdep:{ORD}", f"agdep:{ORD2}"
RID = "ff8f6708-f307-4889-8e67-f106e488b4c0"
T0 = datetime(2026, 12, 24, 10, 0, tzinfo=timezone.utc)


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def _cross(tid, sender, memo, minute, receiver=GW, role="target", status=CrossTEGTransferStatus.COMPLETED, credit_tx=None, amount="100"):
    return CrossTEGTransfer(transfer_id=tid, correlation_id=f"c-{tid[:8]}", source_teg_id="teg-far", source_registry_id="registry-far",
                            source_agent_id=sender, target_teg_id="teg-layer", target_registry_id="registry-near",
                            target_agent_id=receiver, amount=Decimal(amount), status=status, role=role, memo=memo,
                            credit_transaction_id=credit_tx, initiated_at=at(minute), completed_at=at(minute), expires_at=at(minute + 5))


def _local(c, tid, sender, memo, minute, receiver=GW, status="completed", ttype="transfer", amount="50", fee="0.25"):
    c.execute(text("INSERT INTO teg_transactions (transaction_id, sender_agent_id, receiver_agent_id, amount, fee_amount, status, "
                   "transaction_type, timestamp, attached_message) VALUES (:t, :s, :r, :a, :f, CAST(:st AS transactionstatus), :ty, :ts, :m)"),
              {"t": tid, "s": sender, "r": receiver, "a": amount, "f": fee, "st": status, "ty": ttype, "ts": at(minute), "m": memo})


def seed():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        db.add_all([
            _cross("x-same-currency", BUYER, REF, 1, credit_tx="credit-1"),                                      # same currency: the memo is the reference
            _cross("x-fx-egress", FARROUTER, f"fxroute:{RID}:egress {REF}", 2, credit_tx="credit-2", amount="40"),   # FX two-phase egress
            _cross("x-other-order", BUYER, REF2, 3),
            _cross("x-wrong-sender", DUST, REF, 4),
            _cross("x-prepared", BUYER, REF, 5, status=CrossTEGTransferStatus.PREPARED),
            _cross("x-failed", BUYER, REF, 6, status=CrossTEGTransferStatus.FAILED),
            _cross("x-source-role", BUYER, REF, 7, role="source"),
            _cross("x-other-receiver", BUYER, REF, 8, receiver="did:theprotocol:venue.frame:someone"),
            _cross("x-outside", BUYER, REF, 400),
            _cross("x-contains", BUYER, f"note {REF} later", 9),                                                  # contains it, does not end in it
            _cross("x-no-space", BUYER, f"fxroute:{RID}:egress{REF}", 10),                                        # ends in it, no space before it
            _cross("x-underscore", BUYER, "agdep:3f1c6f7a-0b5e-4d5b-9f17-0a2d9d3b6fXX", 11),
            _cross("x-no-credit", BUYER, REF, 12),                                                                # arrived, the row names no credit leg
        ])
        db.commit()
    finally:
        db.close()
    with engine.begin() as c:
        for tid, amt, fee in (("credit-1", "99.5", "0.5"), ("credit-2", "39.8", "0.2")):
            c.execute(text("INSERT INTO teg_transactions (transaction_id, sender_agent_id, receiver_agent_id, amount, fee_amount, status, "
                           "transaction_type, timestamp, attached_message) VALUES (:t, :s, :r, :a, :f, CAST('completed' AS transactionstatus), "
                           "'cross_teg_receive', :ts, :m)"), {"t": tid, "s": BUYER, "r": GW, "a": amt, "f": fee, "ts": at(1), "m": REF})
        _local(c, "l-fx-local-egress", ROUTER, f"fxroute:{RID}:egress-local {REF}", 20)                          # FX local egress
        _local(c, "l-plain", BUYER, REF, 21, amount="7")                                                          # the buyer's own plain transfer
        _local(c, "l-wrong-sender", DUST, REF, 22)
        _local(c, "l-other-order", ROUTER, f"fxroute:{RID}:egress-local {REF2}", 23)
        _local(c, "l-pending", ROUTER, f"fxroute:{RID}:egress-local {REF}", 24, status="pending")
        _local(c, "l-failed", ROUTER, f"fxroute:{RID}:egress-local {REF}", 25, status="failed")
        _local(c, "l-issuance", ROUTER, f"fxroute:{RID}:egress-local {REF}", 26, ttype="issuance")
        _local(c, "l-other-receiver", ROUTER, f"fxroute:{RID}:egress-local {REF}", 27, receiver="did:theprotocol:venue.frame:someone")
        _local(c, "l-outside", ROUTER, f"fxroute:{RID}:egress-local {REF}", 500)
        _local(c, "l-contains", ROUTER, f"x {REF} y", 28)
        _local(c, "l-underscore", ROUTER, "agdep:3f1c6f7a-0b5e-4d5b-9f17-0a2d9d3b6fXX", 29)


def ref(r=REF, senders=(BUYER, ROUTER, FARROUTER)):
    return fr.Reference(ref=r, senders=list(senders))


def read(*refs, **kw):
    kw.setdefault("rows", True)          # the rows (at most the cap, named); `rows=False` is the total per reference, which has no cap
    db = SessionLocal()
    try:
        return fr.forensic_arrived(fr.ArrivedRequest(receiver=GW, since=at(-30), until=at(60), references=list(refs), **kw), True, db)
    finally:
        db.close()


def totals(*refs, **kw):
    out = read(*refs, rows=False, **kw)
    return {t["ref"]: (t["count"], Decimal(t["credited_total"])) for t in out["references"]}, out


def ids(out):
    return sorted(a["transfer_id"] for a in out["arrived"])


def test_the_three_paths_are_each_found_by_the_reference():
    out = read(ref())
    assert ids(out) == ["l-fx-local-egress", "l-plain", "x-fx-egress", "x-no-credit", "x-same-currency"], ids(out)
    by = {a["transfer_id"]: a for a in out["arrived"]}
    s = by["x-same-currency"]
    assert (s["kind"], s["sender"], s["memo"], Decimal(s["credited"]), Decimal(s["fee"])) == ("cross", BUYER, REF, Decimal("99.5"), Decimal("0.5")), s
    e = by["x-fx-egress"]
    assert (e["kind"], e["sender"], e["memo"], Decimal(e["credited"])) == ("cross", FARROUTER, f"fxroute:{RID}:egress {REF}", Decimal("39.8")), e
    assert by["x-no-credit"]["credited"] is None                                          # the reader sees that the row names no credit leg
    loc = by["l-fx-local-egress"]
    assert (loc["kind"], loc["sender"], loc["receiver"], loc["memo"], Decimal(loc["amount"]), Decimal(loc["credited"])) == \
        ("local", ROUTER, GW, f"fxroute:{RID}:egress-local {REF}", Decimal("50"), Decimal("50")), loc      # a local transfer credits its whole amount
    assert Decimal(loc["fee"]) == Decimal("0.25") and out["truncated"] is False


def test_a_reference_counts_only_from_the_senders_named_for_it():
    assert ids(read(ref(senders=(BUYER,)))) == ["l-plain", "x-no-credit", "x-same-currency"]
    assert ids(read(ref(senders=(ROUTER,)))) == ["l-fx-local-egress"]
    assert ids(read(ref(senders=(FARROUTER,)))) == ["x-fx-egress"]
    assert ids(read(ref(senders=(DUST,)))) == ["l-wrong-sender", "x-wrong-sender"]            # and from nobody else


def test_each_reference_is_paired_with_its_own_senders_only():
    out = read(ref(REF, senders=(BUYER,)), ref(REF2, senders=(ROUTER,)))
    assert ids(out) == ["l-other-order", "l-plain", "x-no-credit", "x-same-currency"], ids(out)
    assert "x-other-order" not in ids(out)                                                    # REF2 from BUYER was not asked for
    assert "l-fx-local-egress" not in ids(out)                                                # REF from ROUTER was not asked for


def test_a_memo_that_only_contains_the_reference_or_a_wildcard_is_not_it():
    out = read(ref(REF, senders=(BUYER, ROUTER)))
    assert not {"x-contains", "x-no-space", "l-contains"} & set(ids(out)), ids(out)
    like = read(ref("agdep:3f1c6f7a-0b5e-4d5b-9f17-0a2d9d3b6f_1", senders=(BUYER,)))          # "_" matches any one character in a LIKE
    assert ids(like) == [], ids(like)
    pct = read(ref("agdep:%", senders=(BUYER,)))
    assert ids(pct) == [], ids(pct)


def test_only_completed_rows_to_the_receiver_inside_the_window_and_not_a_credit_leg_twice():
    out = read(ref())
    gone = {"x-prepared", "x-failed", "x-source-role", "x-other-receiver", "x-outside", "l-pending", "l-failed", "l-issuance",
            "l-other-receiver", "l-outside", "credit-1", "credit-2"}
    assert not gone & set(ids(out)), sorted(gone & set(ids(out)))
    assert ids(read(ref(), **{})) == ids(out)
    late = fr.ArrivedRequest(receiver=GW, since=at(300), until=at(600), references=[ref()], rows=True)
    db = SessionLocal()
    try:
        assert ids(fr.forensic_arrived(late, True, db)) == ["l-outside", "x-outside"]
    finally:
        db.close()


def test_a_flood_from_an_unnamed_sender_does_not_fill_the_cap():
    with engine.begin() as c:
        for i in range(101):
            _local(c, f"flood-l-{i:03d}", DUST, REF, 30 + i / 100, amount="0.0001")
    db = SessionLocal()
    try:
        db.add_all([_cross(f"flood-x-{i:03d}", DUST, REF, 31 + i / 100, amount="0.0001") for i in range(101)])
        db.commit()
    finally:
        db.close()
    out = read(ref())
    assert out["truncated"] is False and ids(out) == ["l-fx-local-egress", "l-plain", "x-fx-egress", "x-no-credit", "x-same-currency"], \
        (out["truncated"], len(out["arrived"]))
    named = read(ref(senders=(DUST,)))                                                        # asked for, the flood fills the page and says there is more
    assert named["truncated"] is True and len(named["arrived"]) == fr.ARRIVED_LIMIT, (named["truncated"], len(named["arrived"]))


def test_the_cap_is_named_whichever_kind_of_row_reached_it():
    with engine.begin() as c:
        for i in range(101):
            _local(c, f"cap-l-{i:03d}", FLOODER, "agdep:cap-local", 40 + i / 100, amount="1")
    db = SessionLocal()
    try:
        db.add_all([_cross(f"cap-x-{i:03d}", FLOODER, "agdep:cap-cross", 41 + i / 100) for i in range(101)])
        db.commit()
    finally:
        db.close()
    only_local = read(ref("agdep:cap-local", senders=(FLOODER,)))
    assert only_local["truncated"] is True and only_local["limit"] == 100, (only_local["truncated"], only_local["limit"])
    assert [a["kind"] for a in only_local["arrived"]] == ["local"] * fr.ARRIVED_LIMIT
    only_cross = read(ref("agdep:cap-cross", senders=(FLOODER,)))
    assert only_cross["truncated"] is True and [a["kind"] for a in only_cross["arrived"]] == ["cross"] * fr.ARRIVED_LIMIT
    with engine.begin() as c:                                                                 # exactly the cap is a full answer, not a truncated one
        for i in range(fr.ARRIVED_LIMIT):
            _local(c, f"cap-e-{i:03d}", FLOODER, "agdep:cap-exact", 45 + i / 100, amount="1")
    exact = read(ref("agdep:cap-exact", senders=(FLOODER,)))
    assert exact["truncated"] is False and len(exact["arrived"]) == fr.ARRIVED_LIMIT, (exact["truncated"], len(exact["arrived"]))


def test_the_old_reads_answer_as_before_and_name_their_kind():
    db = SessionLocal()
    try:
        out = fr.forensic_arrived(fr.ArrivedRequest(transfer_ids=["x-same-currency"]), True, db)
    finally:
        db.close()
    assert [(a["kind"], a["transfer_id"], Decimal(a["credited"])) for a in out["arrived"]] == [("cross", "x-same-currency", Decimal("99.5"))]


def test_a_request_with_references_is_checked_before_any_read():
    good = {"receiver": GW, "since": at(0), "until": at(60)}
    for kw in ({**good, "references": [{"ref": "", "senders": [BUYER]}]},
               {**good, "references": [{"ref": "r" * 257, "senders": [BUYER]}]},
               {**good, "references": [{"ref": REF, "senders": []}]},
               {**good, "references": [{"ref": REF, "senders": [f"did:theprotocol:s{i}" for i in range(5)]}]},
               {**good, "references": [{"ref": REF, "senders": ["ab"]}]},
               {**good, "references": [{"ref": f"agdep:{i}", "senders": [BUYER]} for i in range(11)]},
               {"since": at(0), "references": [{"ref": REF, "senders": [BUYER]}]},                         # no receiver
               {**good, "sender": BUYER, "references": [{"ref": REF, "senders": [BUYER]}]},
               {**good, "memos": [REF], "references": [{"ref": REF, "senders": [BUYER]}]},
               {**good, "rows": True},                                                                     # rows belongs to a read by references
               {"transfer_ids": ["a"], "receiver": GW, "since": at(0), "references": [{"ref": REF, "senders": [BUYER]}]},
               {"receiver": GW, "references": [{"ref": REF, "senders": [BUYER]}]}):                         # no window
        try:
            fr.ArrivedRequest(**kw)
        except ValueError:
            continue
        raise AssertionError(f"{kw} was taken as a request")
    ok = fr.ArrivedRequest(**good, references=[{"ref": f"agdep:{i}", "senders": [BUYER, ROUTER, FARROUTER, DUST]} for i in range(10)])
    assert len(ok.references) == 10 and ok.references[0].senders == [BUYER, ROUTER, FARROUTER, DUST]


def test_the_read_by_reference_is_read_only_and_goes_through_the_receiver_indexes():
    seen = []
    db = SessionLocal()
    orig = db.execute

    def recording(stmt, *a, **k):
        seen.append(str(stmt))
        return orig(stmt, *a, **k)

    db.execute = recording
    try:
        fr.forensic_arrived(fr.ArrivedRequest(receiver=GW, since=at(-30), until=at(60), references=[ref()], rows=True), True, db)
    finally:
        db.rollback()
        db.close()
    assert seen[0] == "SET TRANSACTION READ ONLY" and seen[1].startswith("SET LOCAL statement_timeout"), seen[:2]
    assert not any(s.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")) for s in seen), seen
    with engine.begin() as c:
        c.exec_driver_sql("SET LOCAL enable_seqscan = off")
        c.exec_driver_sql("ANALYZE cross_teg_transfers")
        c.exec_driver_sql("ANALYZE teg_transactions")
        bind = {"r": GW, "a": at(-30), "b": at(60), "rrefs": [REF], "rsnd": [BUYER], "n": 101, "after": ""}
        for sql, table in ((fr.ARRIVED_BY_REFERENCE_SQL, "cross_teg_transfers"), (fr.LOCAL_BY_REFERENCE_SQL, "teg_transactions")):
            plan = "\n".join(r[0] for r in c.execute(text("EXPLAIN " + sql), bind))
            assert f"Seq Scan on {table}" not in plan, plan
            assert "Index Scan" in plan or "Bitmap Index Scan" in plan, plan
        plan = "\n".join(r[0] for r in c.execute(text("EXPLAIN " + fr.ARRIVED_TOTALS_SQL), {k: v for k, v in bind.items() if k != "n"}))
        assert "Seq Scan on cross_teg_transfers" not in plan and "Seq Scan on teg_transactions" not in plan, plan
        assert "Index Scan" in plan or "Bitmap Index Scan" in plan, plan


def test_the_total_per_reference_is_the_sum_of_its_distinct_completed_transfers():
    got, out = totals(ref())
    # x-same-currency 99.5 + x-fx-egress 39.8 + x-no-credit (names no credit leg: 0) + l-fx-local-egress 50 + l-plain 7
    assert got == {REF: (5, Decimal("196.3"))}, got
    assert out["arrived"] == [] and out["truncated"] is False                                 # no rows unless asked for
    rows = read(ref())
    assert got[REF] == (len(rows["arrived"]), sum(Decimal(a["credited"] or 0) for a in rows["arrived"]))


def test_the_total_follows_the_same_rules_as_the_rows():
    for refs in ([ref(senders=(BUYER,))], [ref(senders=(ROUTER,))], [ref(senders=(FARROUTER,))], [ref(senders=(DUST,))],
                 [ref(REF, senders=(BUYER, ROUTER)), ref(REF2, senders=(ROUTER,))],
                 [ref("agdep:3f1c6f7a-0b5e-4d5b-9f17-0a2d9d3b6f_1", senders=(BUYER,))], [ref("agdep:%", senders=(BUYER,))]):
        got, _ = totals(*refs)
        listed = read(*refs)
        for r in refs:
            mine = [a for a in listed["arrived"] if a["memo"] == r.ref or a["memo"].endswith(" " + r.ref)]
            want = (len(mine), sum(Decimal(a["credited"] or 0) for a in mine))
            if r.ref in (REF, REF2):
                if listed["truncated"]:        # the earlier floods name REF from DUST: the listing stops at its cap, the total does not
                    assert got[r.ref][0] > want[0] and got[r.ref][1] >= want[1], (r.ref, r.senders, got[r.ref], want)
                else:
                    assert got[r.ref] == want, (r.ref, r.senders, got[r.ref], want)
            else:
                assert got[r.ref] == (0, Decimal("0")), (r.ref, got[r.ref])                      # a wildcard names nothing


def test_each_reference_answers_by_itself_in_one_call():
    got, _ = totals(ref(REF, senders=(BUYER,)), ref(REF2, senders=(ROUTER,)), ref("agdep:nobody-sent-this", senders=(BUYER,)))
    assert got == {REF: (3, Decimal("106.5")), REF2: (1, Decimal("50")), "agdep:nobody-sent-this": (0, Decimal("0"))}, got


def test_a_reference_that_many_small_sends_name_does_not_cap_or_hold_back_the_others():
    with engine.begin() as c:
        for i in range(101):
            _local(c, f"many-l-{i:03d}", FLOODER, "agdep:many", 50 + i / 100, amount="0.01")
    db = SessionLocal()
    try:
        db.add_all([_cross(f"many-x-{i:03d}", FLOODER, "agdep:many", 52 + i / 100, amount="0.01") for i in range(101)])
        db.commit()
    finally:
        db.close()
    got, out = totals(ref(REF), ref("agdep:many", senders=(FLOODER,)))
    assert out["truncated"] is False and "error" not in out, out
    assert got["agdep:many"][0] == 202, got["agdep:many"]                                     # 101 local + 101 receiving rows, none left out
    assert got["agdep:many"][1] == Decimal("1.01"), got["agdep:many"]                         # the local rows 101 x 0.01 (the receiving rows name no credit leg)
    assert got[REF] == (5, Decimal("196.3")), got[REF]                                        # the other reference answers as it did without them
    capped = read(ref("agdep:many", senders=(FLOODER,)))                                      # asked for rows, one page, and it says there is more
    assert capped["truncated"] is True and len(capped["arrived"]) == fr.ARRIVED_LIMIT


def test_the_rows_of_a_reference_come_in_pages_in_transfer_id_order_and_every_row_once():
    """A reference that more than a page of sends name is read page by page: each page is the next ARRIVED_LIMIT rows (both kinds
    together) after the last id of the one before, so walking the cursor reaches every row exactly once, whichever kind each is."""
    with engine.begin() as c:
        for i in range(130):
            _local(c, f"pg-l-{i:03d}", FLOODER, "agdep:pages", 5 + (i % 50) / 100, amount="0.01")
    db = SessionLocal()
    try:
        db.add_all([_cross(f"pg-x-{i:03d}", FLOODER, "agdep:pages", 6 + (i % 50) / 100, amount="0.01") for i in range(130)])
        db.commit()
    finally:
        db.close()
    seen, after, pages = [], "", 0
    while True:
        out = read(ref("agdep:pages", senders=(FLOODER,)), after=after)
        pages += 1
        assert out["paged"] is True and len(out["arrived"]) <= fr.ARRIVED_LIMIT
        got = [a["transfer_id"] for a in out["arrived"]]
        assert got == sorted(got) and (not seen or got[0] > seen[-1]), (pages, got[:2], seen[-1:])
        seen += got
        if not out["truncated"]:
            break
        after = got[-1]
        assert pages < 10
    assert len(seen) == 260 and len(set(seen)) == 260 and pages == 3, (len(seen), len(set(seen)), pages)
    assert sum(a["kind"] == "local" for a in read(ref("agdep:pages", senders=(FLOODER,)), after=seen[-60])["arrived"]) >= 0


def test_a_cursor_without_rows_or_without_references_is_refused():
    for bad in ({"receiver": GW, "since": at(-30), "until": at(60), "references": [ref()], "after": "x"},
                {"receiver": GW, "since": at(-30), "until": at(60), "rows": True, "after": "x"}):
        try:
            fr.ArrivedRequest(**bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad}")


def test_the_longest_text_a_route_leg_carries_fits_every_column_that_holds_it():
    """A route's egress leg names the deposit reference after its own name (registry: teg_integration.route_leg_memo). The longest such text
    (a 64 character route id, the longest leg name, the reference `agdep:` and a 36 character order id) against the TEG's own limits."""
    from src.teg_core_service.api.v1.schemas import TokenTransferRequest
    from src.teg_core_service.database.models import TEGTransaction
    longest = f"fxroute:{'r' * 64}:egress-local agdep:{'f' * 36}"
    assert len(longest) == 128
    assert TokenTransferRequest.model_fields["message"].metadata[0].max_length >= len(longest)
    assert TEGTransaction.__table__.c.attached_message.type.length >= len(longest)
    assert CrossTEGTransfer.__table__.c.memo.type.length >= len(f"fxroute:{'r' * 64}:egress agdep:{'f' * 36}")


TESTS = [
    test_the_three_paths_are_each_found_by_the_reference,
    test_a_reference_counts_only_from_the_senders_named_for_it,
    test_each_reference_is_paired_with_its_own_senders_only,
    test_a_memo_that_only_contains_the_reference_or_a_wildcard_is_not_it,
    test_only_completed_rows_to_the_receiver_inside_the_window_and_not_a_credit_leg_twice,
    test_a_flood_from_an_unnamed_sender_does_not_fill_the_cap,
    test_the_cap_is_named_whichever_kind_of_row_reached_it,
    test_the_old_reads_answer_as_before_and_name_their_kind,
    test_a_request_with_references_is_checked_before_any_read,
    test_the_read_by_reference_is_read_only_and_goes_through_the_receiver_indexes,
    test_the_total_per_reference_is_the_sum_of_its_distinct_completed_transfers,
    test_the_total_follows_the_same_rules_as_the_rows,
    test_each_reference_answers_by_itself_in_one_call,
    test_a_reference_that_many_small_sends_name_does_not_cap_or_hold_back_the_others,
    test_the_rows_of_a_reference_come_in_pages_in_transfer_id_order_and_every_row_once,
    test_a_cursor_without_rows_or_without_references_is_refused,
    test_the_longest_text_a_route_leg_carries_fits_every_column_that_holds_it,
]


def _alarm(signum, frame):
    raise TimeoutError("test took longer than 60 s")


def _cleanup():
    try:
        Base.metadata.drop_all(engine)
    except Exception as e:  # noqa: BLE001
        print(f"cleanup: {type(e).__name__}: {str(e)[:160]}")


if __name__ == "__main__":
    failed = 0
    signal.signal(signal.SIGALRM, _alarm)
    try:
        seed()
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
    finally:
        _cleanup()
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
