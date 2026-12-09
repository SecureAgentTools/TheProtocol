"""V0683 83-SW: the swarm scanner's detectors on planted streams (services/swarm_detect; no database).

Each detector fires on its planted pattern and stays quiet on its near misses: one payer fewer, one owner, a middle
payment that is not small, payers that are not new, payments matched to a delivery, a hop too slow or passing on too
little. The frame's own accounts never become a flow, and a day of one owner's agents paying each other (the shape of
the sessions' traffic) finds nothing. Two recorded days on one frame (7 December and 31 October 2026: the events that
touch five developers' agents, every agent's name replaced) are read in the scanner's form and name nothing but their
placeholders and the frame's own accounts; the first gives no flow, and the second's three equal payments into one
account find nothing, with the exclusions and without them.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from decimal import Decimal
from pathlib import Path

import pytest

from agentvault_registry.services import swarm_detect as sd

T0 = dt.datetime(2026, 12, 7, 12, 0, tzinfo=dt.timezone.utc)
CFG = sd.merged_config(None)
SMALL = Decimal("0.05")
NAMES = ("TokensTransferred", "UnitsTransferred")
SINK = "did:theprotocol:sbx.example:sink"
TREASURY = "did:theprotocol:teg_system_treasury"


def did(n) -> str:
    return f"did:theprotocol:sbx.example:{n}"


def ev(seq, at, frm, to, amount, tid=None, name="TokensTransferred"):
    return {"event_type": name, "seq": seq, "timestamp": at.isoformat(),
            "data": {"from": frm, "to": to, "amount": str(amount), "transaction_id": tid or f"tx-{seq}"}}


def fx(seq, at, frm, to, amount_in, amount_out, swap="swap-1"):
    return {"event_type": "FxSwapSettled", "seq": seq, "timestamp": at.isoformat(),
            "data": {"from": frm, "to": to, "amount_in": str(amount_in), "amount_out": str(amount_out),
                     "swap_id": swap, "dest_currency": "SBXB", "source_currency": "SBXA"}}


def flows(events):
    out = [sd.flow_from_event(e, NAMES, TREASURY) for e in events]
    return [f for f in out if f is not None]


def planted_fanin(n_payers=30, owners=3, amount="0.01", seconds=50):
    """n payers of `owners` owners pay the sink once each within `seconds` (ending at T0)."""
    evs, acc = [], sd.Accounts()
    for i in range(n_payers):
        p = did(f"payer-{i}")
        evs.append(ev(100 + i, T0 - dt.timedelta(seconds=seconds) + dt.timedelta(seconds=seconds * i / n_payers), p,
                      SINK, amount))
        acc.owner[p] = 7000 + (i % owners)
        acc.new.add(p)
        acc.new_reason[p] = "new"
    return flows(evs), acc


def fanin(fl, acc, window=60, small=SMALL, cfg=CFG):
    return sd.detect_fanin(fl, acc, end=T0, window_seconds=window, small_amount=small, cfg=cfg)


# ── fan-in ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_thirty_new_agents_of_three_owners_paying_one_account_is_a_fanin_finding():
    fl, acc = planted_fanin()
    found = fanin(fl, acc)
    assert [(f.detector, f.subject, f.count, f.severity) for f in found] == [("fanin", SINK, 30, "warn")]
    e = found[0].evidence
    assert (e["payers"], e["owners"], e["new_payers"], e["payments"]) == (30, 3, 30, 30)
    assert e["middle_amount"] == "0.01" and e["small_amount"] == str(SMALL)
    assert found[0].key == f"swarm:fanin:{SINK}" and found[0].title == "Many small payments into one account"
    assert len(e["payers_sample"]) == 25 and e["payers_sample"][0]["new"] == "new"


def test_control_one_payer_fewer_than_the_least_is_no_finding():
    fl, acc = planted_fanin(n_payers=CFG["fanin"]["min_payers"] - 1)
    assert fanin(fl, acc) == []
    fl, acc = planted_fanin(n_payers=CFG["fanin"]["min_payers"])
    assert len(fanin(fl, acc)) == 1


def test_payers_of_one_owner_are_no_fanin_finding():
    fl, acc = planted_fanin(owners=1)
    assert fanin(fl, acc) == []


def test_a_middle_payment_above_what_is_small_here_is_no_fanin_finding():
    fl, acc = planted_fanin(amount="0.06")
    assert fanin(fl, acc) == []


def test_payers_that_are_neither_new_nor_quiet_before_are_no_fanin_finding():
    fl, acc = planted_fanin()
    acc.new = set(list(sorted(acc.new))[:14])        # 14 of 30: under half
    assert fanin(fl, acc) == []


def test_payers_left_out_count_nothing():
    fl, acc = planted_fanin()
    acc.left_out = set(acc.owner)                     # every payer an excluded developer's (the sim, a canary)
    assert fanin(fl, acc) == []


def test_payments_matched_to_a_delivery_are_no_fanin_finding():
    fl, acc = planted_fanin()
    acc.delivered = {f.transaction_id for f in fl}    # each an A2A settlement of a paid service
    assert fanin(fl, acc) == []


def test_payments_outside_the_window_do_not_count():
    fl, acc = planted_fanin(seconds=600)              # spread over ten minutes: not within one minute
    assert fanin(fl, acc, window=60) == []
    assert len(fanin(fl, acc, window=900)) == 1


def test_sixty_payers_make_the_finding_high():
    fl, acc = planted_fanin(n_payers=CFG["fanin"]["high_payers"])
    assert [f.severity for f in fanin(fl, acc)] == ["high"]


# ── the frame's own accounts never become a flow ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("system", ["teg:system:fee_collector", "@fx_reserve", "@guild_escrow", TREASURY,
                                    "did:theprotocol:teg_system_staking_pool"])
def test_a_payment_with_a_system_account_on_either_side_is_no_flow(system):
    assert sd.flow_from_event(ev(1, T0, did("a"), system, "0.01"), NAMES, TREASURY) is None
    assert sd.flow_from_event(ev(2, T0, system, did("a"), "0.01"), NAMES, TREASURY) is None
    assert sd.flow_from_event(ev(3, T0, did("a"), did("b"), "0.01"), NAMES, TREASURY) is not None


def test_a_fan_in_into_the_fee_collector_is_never_seen():
    evs = [ev(100 + i, T0 - dt.timedelta(seconds=i), did(f"p{i}"), "teg:system:fee_collector", "0.005")
           for i in range(50)]
    assert flows(evs) == []


def test_the_new_name_of_a_transfer_is_read_and_other_events_are_not():
    assert sd.flow_from_event(ev(1, T0, did("a"), did("b"), "2", name="UnitsTransferred"), NAMES) is not None
    assert sd.flow_from_event(ev(1, T0, did("a"), did("b"), "2", name="TokensStaked"), NAMES) is None
    assert sd.flow_from_event(ev(1, T0, did("a"), did("a"), "2"), NAMES) is None          # to itself
    assert sd.flow_from_event(ev(1, T0, did("a"), did("b"), "0"), NAMES) is None          # no amount


# ── fast pass-through chains ───────────────────────────────────────────────────────────────────────────────────────

def chain_events(hops=4, step=20, share=Decimal("0.95"), start_amount=Decimal("500"), fx_last=False, start_seq=500):
    evs, amount = [], start_amount
    t = T0 - dt.timedelta(seconds=step * hops + 5)
    for h in range(hops):
        a, b = did(f"c{h}"), did(f"c{h + 1}")
        t = t + dt.timedelta(seconds=step)
        if fx_last and h == hops - 1:
            evs.append(fx(start_seq + h, t, a, "did:theprotocol:sandbox-b.example:far", amount, amount * Decimal("0.99")))
        else:
            evs.append(ev(start_seq + h, t, a, b, amount))
        amount = (amount * share).quantize(Decimal("0.000001"))
    return evs


def peel(fl, acc=None, cfg=CFG):
    return sd.detect_peel(fl, acc or sd.Accounts(), end=T0, cfg=cfg)


def test_four_fast_hops_with_an_fx_swap_as_one_hop_is_a_peel_finding():
    found = peel(flows(chain_events(fx_last=True)))
    assert [(f.detector, f.subject, f.count) for f in found] == [("peel", did("c0"), 4)]
    chain = found[0].evidence["chain"]
    assert [c["payer"] for c in chain] == [did(f"c{h}") for h in range(4)]
    assert chain[-1]["fx_swap"] == "swap-1" and chain[-1]["unit_out"] == "SBXB"
    assert found[0].title == "Fast pass-through chain"


def test_control_three_hops_is_no_peel_finding():
    assert peel(flows(chain_events(hops=3))) == []


def test_a_hop_matched_to_a_guild_delivery_breaks_the_chain():
    evs = chain_events()
    fl = flows(evs)
    acc = sd.Accounts(delivered={fl[1].transaction_id})      # the second hop paid a Guild order's work
    assert peel(fl, acc) == []
    assert len(peel(fl)) == 1


def test_a_hop_slower_than_the_hop_time_breaks_the_chain():
    assert peel(flows(chain_events(step=CFG["peel"]["hop_seconds"] + 1))) == []


def test_a_hop_passing_on_less_than_the_share_breaks_the_chain():
    assert peel(flows(chain_events(share=Decimal("0.5")))) == []


def test_six_hops_make_the_chain_high_and_the_longest_chain_is_reported_once():
    found = peel(flows(chain_events(hops=6)))
    assert [(f.subject, f.count, f.severity) for f in found] == [(did("c0"), 6, "high")]


def test_a_chain_through_an_excluded_account_is_broken():
    acc = sd.Accounts(left_out={did("c2")})
    assert peel(flows(chain_events()), acc) == []


# ── what is small and new here ─────────────────────────────────────────────────────────────────────────────────────

def test_the_calibration_holds_the_frames_reading_between_its_floor_and_ceiling():
    c = sd.calibrate(Decimal("0.0001"), 5000, 0.2, 500, CFG)
    assert c.small_amount == Decimal(CFG["small"]["floor"]) and c.new_hours == CFG["new"]["hours_floor"]
    c = sd.calibrate(Decimal("40"), 5000, 900.0, 500, CFG)
    assert c.small_amount == Decimal(CFG["small"]["ceiling"]) and c.new_hours == CFG["new"]["hours_ceiling"]
    c = sd.calibrate(Decimal("0.3"), 5000, 10.0, 500, CFG)
    assert (c.small_amount, c.new_hours, c.basis["small_from"], c.basis["new_from"]) == \
        (Decimal("0.3"), 10.0, "percentile", "newest share")


def test_too_few_payments_to_read_take_the_floor():
    c = sd.calibrate(Decimal("0.5"), 10, 10.0, 5, CFG)
    assert c.small_amount == Decimal(CFG["small"]["floor"]) and c.new_hours == CFG["new"]["hours_floor"]
    assert c.basis["small_from"].startswith("floor (only 10 payments")


def test_settings_that_are_not_the_scanners_or_out_of_range_are_refused():
    for bad in ({"fanin": {"min_payer": 3}}, {"nope": {}}, {"fanin": {"min_payers": 1}},
                {"small": {"floor": "2", "ceiling": "1"}}, {"peel": {"forward_share": "x"}},
                {"fanin": {"windows": [10]}}, {"retention_days": 0}, {"fanin": {"min_payers": True}}):
        with pytest.raises(sd.ConfigError):
            sd.validate_changes(bad)
    ok = sd.validate_changes({"fanin": {"min_payers": 12, "windows": [900, 60]}, "small": {"ceiling": 2}})
    assert ok == {"fanin": {"min_payers": 12, "windows": [60, 900]}, "small": {"ceiling": "2"}}
    assert sd.merged_config(ok)["fanin"]["min_owners"] == CFG["fanin"]["min_owners"]


def test_a_window_is_read_again_only_after_a_quarter_of_its_length():
    last = {}
    assert sd.windows_due(last, T0, [60, 900, 3600]) == [60, 900, 3600]
    last = {60: T0, 900: T0, 3600: T0}
    later = T0 + dt.timedelta(seconds=240)
    assert sd.windows_due(last, later, [60, 900, 3600]) == [60, 900]


# ── a day of one owner's agents paying each other finds nothing ────────────────────────────────────────────────────

def sessions_day():
    """24 h of the sessions' shape: one developer's twelve agents paying each other bounties all day (a payment every
    few minutes, 5 to 150), a few direct transfers, and the lead's agent paying many of them in a row."""
    agents = [did(f"session-{i}") for i in range(12)]
    acc = sd.Accounts(owner={a: 6 for a in agents})
    evs, seq, t = [], 10_000, T0 - dt.timedelta(hours=24)
    for k in range(24 * 20):                      # one payment every three minutes
        t += dt.timedelta(seconds=180)
        a, b = agents[k % 12], agents[(k * 5 + 3) % 12]
        if a == b:
            b = agents[(k + 1) % 12]
        evs.append(ev(seq, t, a, b, Decimal(5 + (k * 37) % 146)))
        seq += 1
        if k % 40 == 0:                           # the lead pays a round of bounties in a row
            for j in range(1, 12):
                evs.append(ev(seq, t + dt.timedelta(seconds=j), agents[0], agents[j], Decimal("97.5")))
                seq += 1
    return flows(evs), acc


def replay(fl, acc, small=SMALL, cfg=CFG):
    """The scanner's cadence over a recorded day: every minute, the windows due, each detector on them, until the
    longest window has passed the last payment."""
    found, last_f, last_p = [], {}, {}
    longest = max(list(cfg["fanin"]["windows"]) + [cfg["peel"]["window_seconds"]])
    t, end = min(f.at for f in fl), max(f.at for f in fl) + dt.timedelta(seconds=longest + 60)
    while t <= end:
        for w in sd.windows_due(last_f, t, cfg["fanin"]["windows"]):
            found += sd.detect_fanin(fl, acc, end=t, window_seconds=w, small_amount=small, cfg=cfg)
            last_f[w] = t
        if sd.windows_due(last_p, t, [cfg["peel"]["window_seconds"]]):
            found += sd.detect_peel(fl, acc, end=t, cfg=cfg)
            last_p[cfg["peel"]["window_seconds"]] = t
        t += dt.timedelta(minutes=1)
    return found


def test_a_day_of_the_sessions_shape_finds_nothing_even_without_their_exclusion():
    fl, acc = sessions_day()
    assert len(fl) > 500
    assert replay(fl, acc) == []
    assert replay(fl, acc, small=Decimal("1000")) == []      # even if every payment counted as small


def test_control_the_replay_finds_a_planted_fanin_inside_the_day():
    fl, acc = sessions_day()
    planted, pacc = planted_fanin()
    acc.owner.update(pacc.owner)
    acc.new |= pacc.new
    found = replay(fl + planted, acc)
    assert {(f.detector, f.subject) for f in found} == {("fanin", SINK)}


# ── two recorded days on one frame: the events that touch five developers' agents, every agent's name replaced ─────

FIXTURES = Path(__file__).parent / "fixtures"
DEC_7 = FIXTURES / "swarm_recorded_day_20261207_v0683.jsonl"
OCT_31 = FIXTURES / "swarm_recorded_day_20261031_v0683.jsonl"
PLACEHOLDER = "did:theprotocol:recorded.day:"
OWNERS = {DEC_7: {"a01": 6, "a02": 22}, OCT_31: {"a01": 6, "a02": 6, "a03": 24, "a04": 23}}   # each agent's developer
EXCLUDED_DEVELOPERS = {6, 22, 23, 24, 25}           # the exclusions these days' developers have on their frame


def recorded(day):
    return [json.loads(line) for line in day.read_text().splitlines() if line.strip()]


def owners(day):
    return {PLACEHOLDER + k: v for k, v in OWNERS[day].items()}


@pytest.mark.parametrize("day, n", [(DEC_7, 22), (OCT_31, 121)])
def test_a_recorded_day_is_read_in_the_scanners_form(day, n):
    rows = recorded(day)
    assert len(rows) == n
    assert all({"event_type", "seq", "timestamp", "data"} <= set(r) for r in rows)
    assert {r["event_type"] for r in rows} == {"TokensTransferred", "LedgerBalanceChanged"}
    for r in rows:
        dt.datetime.fromisoformat(r["timestamp"])
        sd.flow_from_event(r, NAMES, TREASURY)            # every row is read; none raises


@pytest.mark.parametrize("day", [DEC_7, OCT_31])
def test_a_recorded_day_names_only_its_placeholders_and_the_frames_own_accounts(day):
    text = day.read_text()
    names = set(re.findall(r"did:theprotocol:[^\"\s]+", text)) | set(re.findall(r"teg:system:[a-z_]+", text))
    placeholders = {n for n in names if n.startswith(PLACEHOLDER)}
    assert placeholders == set(owners(day))
    assert all(sd.is_system_account(n, TREASURY) for n in names - placeholders)
    assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", text)
    assert all(re.fullmatch(r"[a-z_]+", r["data"]["kind"]) for r in recorded(day) if "kind" in r["data"])


def test_the_frames_own_accounts_drop_out_of_the_seventh_of_december():
    rows = recorded(DEC_7)
    transfers = [r for r in rows if r["event_type"] in NAMES]
    assert len(transfers) == 6
    assert all(sd.is_system_account(r["data"]["from"], TREASURY) or sd.is_system_account(r["data"]["to"], TREASURY)
               for r in transfers)
    assert flows(rows) == []


def test_three_equal_payments_into_one_account_on_the_thirty_first_of_october_find_nothing():
    fl, own = flows(recorded(OCT_31)), owners(OCT_31)
    sink = PLACEHOLDER + "a01"
    assert sorted((f.payer, f.payee, f.amount) for f in fl) == [
        (PLACEHOLDER + p, sink, Decimal("5024.88")) for p in ("a02", "a03", "a04")]
    assert max(f.at for f in fl) - min(f.at for f in fl) < dt.timedelta(seconds=2)
    excluded = sd.Accounts(owner=dict(own), left_out={a for a, d in own.items() if d in EXCLUDED_DEVELOPERS})
    assert excluded.left_out == set(own)
    assert replay(fl, excluded, small=Decimal("1")) == []                # with the exclusions
    every_payer_new = sd.Accounts(owner=dict(own), new=set(own))
    assert replay(fl, every_payer_new, small=Decimal("1")) == []         # without them, every payer read as new
    assert replay(fl, every_payer_new, small=Decimal("10000")) == []     # even if every payment counted as small


def test_control_the_thirty_first_of_october_reaches_the_rule_and_the_exclusions_alone_keep_it_quiet():
    fl, own = flows(recorded(OCT_31)), owners(OCT_31)
    loose = sd.merged_config({"fanin": {"min_payers": 3}})
    found = replay(fl, sd.Accounts(owner=dict(own), new=set(own)), small=Decimal("10000"), cfg=loose)
    assert {(f.detector, f.subject) for f in found} == {("fanin", PLACEHOLDER + "a01")}
    excluded = sd.Accounts(owner=dict(own), new=set(own),
                           left_out={a for a, d in own.items() if d in EXCLUDED_DEVELOPERS})
    assert replay(fl, excluded, small=Decimal("10000"), cfg=loose) == []
