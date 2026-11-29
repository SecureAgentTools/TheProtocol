"""V0673 73-T4 (order gwo_09f76977f1faa96c15909372; V0672's proof findings 2 and 3): the cross-frame chat latency guardrail's limit comes from its measured history, its
95th-percentile leg gets ONE bounded retry that reports both samples, and a run beside a heavy job reads NOT MEASURED for latency, never FAILED.

Measured (the order's history): the pair proof's run on nt261123x1 failed the 95th percentile by 12 ms idle (1.012 s against 1.0 s, 36 of 36 seen, the slowest 1.183 s) and
5 of its last 24 runs failed it, mostly beside a console proof; the V0662 pair proof's run 1 read 1.042 s. The limit stays a number of the history with a stated margin
(CHAT_LATENCY_P95_HISTORY_S x CHAT_LATENCY_P95_MARGIN), the maximum (2 s) and the lost bound (30 s) do not move, and a regression back toward V0657's pre-speed-work
1.554 s still fails.

Offline: the flow's steps are scripted (no rig), `_timed` answers from a plan, the box's load is a plan too. RED on v0673/cut 01274a1ca: none of the names below exist there.
"""
from __future__ import annotations

import asyncio
from typing import Any, Callable, Dict, List, Optional

import pytest

from agentvault_registry.api_tests.federation_suite import skip_codes
from agentvault_registry.api_tests.federation_suite.tests import test_chat_g1_federation as G1
from agentvault_registry.api_tests.federation_suite.tests import test_chat_latency_federation as LAT


OVER = LAT.CHAT_LATENCY_P95_S + 0.2       # a 95th percentile over the limit
UNDER = LAT.CHAT_LATENCY_P95_S - 0.3      # one within it


def s(latency, d="burst1:A->B", i=0, refused=None):
    return {"dir": d, "i": i, "latency_s": latency, "refused": refused}


def sample(p95_like: float, n: int = 36, *, lost: int = 0, over: float = 0.0) -> List[Dict[str, Any]]:
    """n samples whose 95th percentile (nearest rank) is `p95_like`: the slowest two are `p95_like` (ranks 35 and 36 of 36), the rest are 0.5."""
    out = [s(0.5, i=i) for i in range(n - 2)] + [s(p95_like, i=n - 2), s(p95_like, i=n - 1)]
    for k in range(lost):
        out[k] = s(None, i=k)
    if over:
        out[-1] = s(over, i=n - 1)
    return out


# ── the limit ─────────────────────────────────────────────────────────────────────────────────────────

def test_the_p95_limit_is_the_measured_history_with_its_stated_margin():
    assert LAT.CHAT_LATENCY_P95_S == round(LAT.CHAT_LATENCY_P95_HISTORY_S * LAT.CHAT_LATENCY_P95_MARGIN, 3)
    assert LAT.CHAT_LATENCY_P95_MARGIN >= 1.1, "a margin over the worst measured figure, stated"
    assert LAT.CHAT_LATENCY_P95_HISTORY_S >= 1.346, "the history holds the worst of the 60 runs of 2026-11-23 (and the idle run that failed by 12 ms)"
    assert LAT.CHAT_LATENCY_P95_S < 1.554, "a V0657 pair's pre-speed-work figure still fails"
    assert (LAT.CHAT_LATENCY_MAX_S, LAT.CHAT_LATENCY_LOST_S) == (2.0, 30.0), "the maximum and the lost bound do not move"


@pytest.mark.parametrize("p95, ok", [(1.012, True), (1.042, True), (1.279, True), (1.346, True), (1.554, False), (3.0, False)])
def test_the_history_that_failed_by_a_hair_now_passes_and_a_real_slide_still_fails(p95, ok):
    assert LAT.judge(sample(p95))["p95_within_limit"] is ok


# ── the retry: only the p95 leg, once ───────────────────────────────────────────────────────────────

def test_only_a_p95_miss_is_retried():
    assert LAT.needs_retry(LAT.judge(sample(OVER))) is True
    assert LAT.needs_retry(LAT.judge(sample(UNDER))) is False, "a pass is never retried"
    assert LAT.needs_retry(LAT.judge(sample(UNDER, lost=1))) is False, "a lost message is a delivery defect: not retried"
    assert LAT.needs_retry(LAT.judge(sample(OVER, over=LAT.CHAT_LATENCY_MAX_S + 0.3))) is False, "a message over the maximum is not retried"


def test_decide_passes_the_p95_leg_on_the_retry_and_reports_that_it_ran():
    first, retry = LAT.judge(sample(OVER)), LAT.judge(sample(UNDER))
    d = LAT.decide(first, retry, busy=False)
    assert d["retried"] is True and d["p95_within_limit"] is True and d["no_message_lost"] and d["no_message_over_max"] and not d["not_measured"]


def test_decide_fails_when_both_samples_are_over():
    d = LAT.decide(LAT.judge(sample(OVER)), LAT.judge(sample(OVER + 0.1)), busy=False)
    assert d["p95_within_limit"] is False and d["retried"] is True and not d["not_measured"]


def test_decide_counts_the_retrys_own_lost_and_slow_messages():
    assert LAT.decide(LAT.judge(sample(OVER)), LAT.judge(sample(UNDER, lost=1)), busy=False)["no_message_lost"] is False
    assert LAT.decide(LAT.judge(sample(OVER)), LAT.judge(sample(UNDER, over=LAT.CHAT_LATENCY_MAX_S + 0.5)), busy=False)["no_message_over_max"] is False


def test_decide_without_a_retry_is_the_first_samples_verdict():
    d = LAT.decide(LAT.judge(sample(UNDER)), None, busy=False)
    assert d["retried"] is False and d["p95_within_limit"] and d["no_message_lost"] and d["no_message_over_max"]


def test_a_busy_box_turns_a_latency_failure_into_not_measured_and_never_a_lost_message():
    slow = LAT.decide(LAT.judge(sample(OVER)), LAT.judge(sample(OVER)), busy=True)
    assert slow["not_measured"] is True
    over = LAT.decide(LAT.judge(sample(UNDER, over=LAT.CHAT_LATENCY_MAX_S + 0.3)), None, busy=True)
    assert over["not_measured"] is True
    lost = LAT.decide(LAT.judge(sample(UNDER, lost=1)), None, busy=True)
    assert lost["not_measured"] is False and lost["no_message_lost"] is False, "a lost message is a failure on a busy box too"
    ok = LAT.decide(LAT.judge(sample(UNDER)), None, busy=True)
    assert ok["not_measured"] is False and ok["p95_within_limit"], "a passing figure on a busy box is still a pass"


def test_the_box_is_busy_at_the_limit_and_an_unreadable_load_decides_nothing():
    lim = LAT.BOX_BUSY_LOAD
    assert LAT.box_busy([1.0, lim]) is True and LAT.box_busy([lim - 0.01, 3.0]) is False
    assert LAT.box_busy([None, None]) is False and LAT.box_busy([]) is False
    assert LAT.box_busy([None, lim + 1]) is True


def test_box_load_reads_the_one_minute_figure_of_proc_loadavg(tmp_path, monkeypatch):
    f = tmp_path / "loadavg"
    f.write_text("27.31 20.00 15.00 3/900 12345\n")
    monkeypatch.setattr(LAT, "LOADAVG_PATH", str(f))
    assert LAT.box_load() == 27.31
    monkeypatch.setattr(LAT, "LOADAVG_PATH", str(tmp_path / "missing"))
    assert LAT.box_load() is None


def test_the_skip_code_for_a_busy_box_is_known_and_has_a_baseline():
    reason = "box_busy: the box's load was 61.2 while the latency was timed"
    assert skip_codes.classify_skip(reason) == "box_busy" and skip_codes.classify_skip("precondition unmet: " + reason) == "box_busy"
    assert skip_codes.BASELINE_SKIPS.get("box_busy") == 1
    assert skip_codes.skip_verdict({"box_busy": 1})[0] is True and skip_codes.skip_verdict({"box_busy": 2})[0] is False
    assert "box_busy" in skip_codes.code_meanings()


# ── the flow, scripted ────────────────────────────────────────────────────────────────────────────

class _Plan:
    """`_timed` answers by call, `box_load` by read: `slow_calls` are the 1-based call numbers (after the warm-up) that run slow; loads is the sequence of reads."""

    def __init__(self, fast=0.4, slow=None, slow_samples=0, loads=(5.0, 5.0, 5.0, 5.0), lose_in_retry=0):
        self.fast, self.slow, self.slow_samples, self.loads, self.lose_in_retry = fast, (OVER if slow is None else slow), slow_samples, list(loads), lose_in_retry
        self.calls: List[str] = []
        self.load_reads = 0
        self.sleeps: List[float] = []

    def timed_out(self, direction: str, n: int) -> List[Dict[str, Any]]:
        retry = direction.startswith("retry")
        warm = direction.startswith("warmup")
        # a first sample whose 95th percentile is over: its A->B bursts are slow; the retry's are fast unless slow_samples says the retry is slow too
        slow = (not warm) and ((not retry and self.slow_samples >= 1) or (retry and self.slow_samples >= 2))
        lat = self.slow if slow else self.fast
        out = [{"dir": direction, "i": i, "body": f"{direction} {i}", "latency_s": lat, "refused": None,
                "conversation_id": "conv-o" if direction == "outsider:knock" else None} for i in range(n)]
        if retry and self.lose_in_retry and out:
            out[0]["latency_s"] = None
        return out


@pytest.fixture
def scripted(monkeypatch):
    def install(plan: _Plan):
        async def frames(_rig):
            return {G1._A: "https://a.example", G1._B: "https://b.example"}

        async def owner(_rig, label, mine):
            return label

        async def agent(_rig, label, tag, made):
            return {"did": f"did:{tag}", "jwt": f"jwt:{tag}", "name": tag, "label": label}

        async def hook(_rig, label, events, hooks):
            return f"hook-{label}"

        async def send(_rig, label, speaker, body, **target):
            if "target_remote_key" in target:
                return {"conversation_id": "conv-host", "federated": True, "created": True}, None
            return {"message": {"relayed": True, "host_seq": 2}}, None

        async def until(fn, budget, every=3.0):
            return await fn()

        async def mirror_of(_rig, speaker, key, lane):
            return "conv-mirror"

        async def told(*_a, **_k):
            return []

        async def cleanup(*_a, **_k):
            return []

        async def timed(_rig, direction, sends, reader_label, reader, reader_conv=None, find_conv=None):
            plan.calls.append(direction)
            return plan.timed_out(direction, len(sends))

        async def sleep(sec):
            plan.sleeps.append(sec)

        def load():
            i = min(plan.load_reads, len(plan.loads) - 1)
            plan.load_reads += 1
            return plan.loads[i]
        for mod, name, fn in ((LAT, "_frames", frames), (G1, "_owner", owner), (LAT, "_agent", agent), (LAT, "_hook", hook), (LAT, "_send", send),
                              (LAT, "_until", until), (LAT, "_mirror_of", mirror_of), (LAT, "_told", told), (G1, "_cleanup", cleanup),
                              (LAT, "_timed", timed), (LAT, "box_load", load)):
            monkeypatch.setattr(mod, name, fn)
        monkeypatch.setattr(LAT.asyncio, "sleep", sleep)
        return plan
    return install


def _run(plan_kw: Optional[Dict[str, Any]] = None):
    return asyncio.run(LAT.test_chat_latency(object()))


def test_a_first_sample_over_the_limit_is_retried_once_and_the_retry_that_passes_passes_the_leg(scripted):
    plan = scripted(_Plan(slow_samples=1))
    res = _run()
    assert res.passed, res.failure_detail or res.last_state
    retry = [c for c in plan.calls if c.startswith("retry")]
    assert retry, "the 95th-percentile miss was retried"
    ev = res.last_state["evidence"]["p95_within_limit"]
    assert ev["retried"] is True and len(ev["p95_samples"]) == 2 and ev["p95_samples"][0] > LAT.CHAT_LATENCY_P95_S >= ev["p95_samples"][1]
    assert plan.sleeps and max(plan.sleeps) >= LAT.RETRY_SETTLE_S, "the per-minute relay windows have reset before the retry"


def test_the_retry_is_bounded_two_slow_samples_fail_and_it_ran_once(scripted):
    plan = scripted(_Plan(slow_samples=2))
    res = _run()
    assert res.passed is False and res.last_state["legs"]["p95_within_limit"] is False
    first_dirs = {c for c in plan.calls if c.startswith("retry")}
    assert first_dirs and all(c.startswith("retry") for c in first_dirs)
    assert len([c for c in plan.calls if c.startswith("retry") and c.endswith("burst1:A->B")]) == 1, "one retry, never a second"
    ev = res.last_state["evidence"]["p95_within_limit"]
    assert ev["retried"] is True and all(p > LAT.CHAT_LATENCY_P95_S for p in ev["p95_samples"]), "both samples are reported"


def test_a_pass_runs_no_retry_and_says_so(scripted):
    plan = scripted(_Plan())
    res = _run()
    assert res.passed
    assert not [c for c in plan.calls if c.startswith("retry")]
    assert not any(sec >= LAT.RETRY_SETTLE_S for sec in plan.sleeps)


def test_a_busy_box_reads_not_measured_for_a_latency_failure(scripted):
    scripted(_Plan(slow_samples=2, loads=(LAT.BOX_BUSY_LOAD + 20,) * 4))
    from agentvault_registry.api_tests.federation_suite.rig import PreconditionUnmet
    with pytest.raises(PreconditionUnmet) as e:
        _run()
    assert str(e.value).startswith("box_busy: ") and skip_codes.classify_skip(str(e.value)) == "box_busy"
    assert "p95" in str(e.value), "the figures the box spoiled are named"


def test_a_busy_box_does_not_hide_a_lost_message(scripted):
    plan = scripted(_Plan(slow_samples=0, loads=(LAT.BOX_BUSY_LOAD + 20,) * 4))
    # the first sample loses its first message: a delivery defect, whatever the box was doing
    orig = plan.timed_out

    def lose(direction, n):
        out = orig(direction, n)
        if direction == "burst1:A->B":
            out[0]["latency_s"] = None
        return out
    plan.timed_out = lose
    res = _run()
    assert res.passed is False and res.last_state["legs"]["no_message_lost"] is False


def test_a_quiet_box_that_is_slow_twice_fails_never_not_measured(scripted):
    scripted(_Plan(slow_samples=2, loads=(3.0, 3.0, 3.0, 3.0)))
    res = _run()
    assert res.passed is False and res.last_state["legs"]["p95_within_limit"] is False


def test_the_loads_are_kept_in_the_evidence(scripted):
    scripted(_Plan(loads=(7.0, 8.0, 9.0, 9.5)))
    res = _run()
    assert res.passed
    ev = res.last_state["evidence"]["no_message_lost"]
    assert ev["box_load"] and ev["box_busy"] is False and max(ev["box_load"]) <= 9.5
