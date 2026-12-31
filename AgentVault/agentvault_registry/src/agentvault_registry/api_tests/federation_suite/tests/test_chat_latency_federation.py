"""The cross-frame chat latency guardrail (V0658 (m); the Commander's word in the sessions' room, seq 1780; the limits,
session-lead's seq 1786).

His ask: a sandbox test that fails when cross-frame chat does not arrive within a set time, under simulated traffic.
A message is timed from just before its send to its first appearance in the OTHER frame's copy of the thread, read
every 200 ms by the reader's own agent:

  * a thread opens between an agent on each frame (a knock, accepted by the reply);
  * 3 bursts of 10 messages at 5 a second, alternating direction: the host's member to the other frame's, then back
    through the relay, then out again;
  * a fresh outsider from the other frame knocks the host's member (its first message: the knock) and sends 5.

Before the timing (V0663, gwo_e9f20345d264d17b38c084c5), untimed warm-up rounds from the host's member, until a round
is seen whole within CHAT_LATENCY_P95_S (at most WARMUP_ROUNDS): a fresh pair's first minute is not what the guardrail
measures. The warm-up is never counted; the limits do not move.

It FAILS when any message takes over CHAT_LATENCY_MAX_S, when the 95th percentile is over CHAT_LATENCY_P95_S (after ONE retry, V0673 73-T4: below), or when
any message is not seen within CHAT_LATENCY_LOST_S (lost). V0673 73-T4: a 95th-percentile miss alone (every message seen, none over the maximum) is timed once more after
RETRY_SETTLE_S on the same thread and agents, both samples are reported (`p95_samples`) and the leg is the retry's; a latency miss (the maximum or the 95th percentile) read
while the box's load was BOX_BUSY_LOAD or more is NOT MEASURED (a skip, code box_busy), never a failure; a LOST message fails on any box. V0658 (m) set them to hold the measure of its day (the
host's queue delivered in about 0.9 s, 1.4 s at the 95th percentile, 1.8 s at worst: session-lead, seq 1784) and to
catch any slide back toward the old 20-40 s. V0659's speed work (g) tightened them to a 95th percentile of 1.0 s and a maximum of 2.0 s, which
the measure below (taken before (g)) fails at the 95th percentile.

What a figure includes: the reader's poll (up to 200 ms) and one MCP read's own time, so a figure is an upper bound on
the delivery. The owners' hooks (chat.message.received) are read once at the end and kept beside the figures as
evidence; they do not decide the verdict (D6-826's hook legs are chat_g1's). That count is a floor: a hook to an
`.invalid` host fails every delivery and the dispatcher disables it after 10 failures, so a side reads at most 10.
Since V0662 (gwo_757f07e0) the flow makes its agents and hooks as a developer of its own on each frame (chat_g1's
_owner), so its forty-odd messages no longer fail into the g1 flows' hooks; its own hooks still reach their tenth
failure on its own traffic, as before.

Measured on the sandbox pair, 2026-11-07 21:48Z (V0657's third recut 9087116da363): 36 of 36 seen, none lost; p50
0.955 s, p95 1.554 s, max 1.628 s; A to B p50 about 1.1 s, B to A (through the relay) 0.46 s, the outsider's knock
0.665 s and its five messages max 1.554 s.

⚠ Writes: a throwaway developer on each frame (no Terms acceptance; it asks for its own deletion at the end), throwaway
agents `fedsuite-lat-*` (two on sandbox-B, one on sandbox-A), retired at the end; two threads (no delete-thread rail);
about 40 messages. Chat moves no money; a genesis grant a frame gives the developer's first agent goes back to the
treasury at the retire.
"""
from __future__ import annotations

import asyncio
import logging
import math
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from agentvault_registry.api_tests.federation_suite.decorator import federation_test
from agentvault_registry.api_tests.federation_suite.rig import FederationTestRig, AssertionResult, PreconditionUnmet
from agentvault_registry.api_tests.federation_suite.tests.test_chat_g1_federation import (
    _A, _B, _REQUIRES, _Legs, _agent, _frames, _hook, _key, _mirror_of, _posted, _read, _run, _send, _told, _until,
)

# ── the limits (V0659 (g): 2.0 s and 1.0 s, tightened from V0658 (m)'s 6.0 s and 2.5 s) ────────────────────────────
CHAT_LATENCY_MAX_S = 2.0      # any one message over this fails the test
CHAT_LATENCY_LOST_S = 30.0    # a message not seen within this is lost, and fails the test
# V0673 73-T4 (V0672's proof finding 3): the 95th-percentile limit is the MEASURED HISTORY with a stated margin, not a round number.
# The history (2026-11-23, a throwaway pair on V0672's image, this test 60 times, the box at a one-minute load of 23 to 63 with other sessions' suites beside, 12 of them
# beside a console sweep and about 5 beside a console shard run): of the 54 whose figure was recorded the 95th percentile read 0.51 s to 1.35 s, median 0.72 s; 9 of the 60
# were over 1.0 s (15 %: 1.001, 1.012, 1.019, 1.037, 1.043, 1.119, 1.2, 1.279 and 1.346, the last beside a console shard run); the pair proof's run on nt261123x1 read
# 1.012 s and the V0662 proof's run 1 1.042 s.
# So 1.0 s sat inside the noise of an ordinary pair (a run in six failed it, with every message seen and the slowest 1.1 to 1.6 s), and 5 of the last 24 failures the
# order counted are the same noise. CHAT_LATENCY_P95_HISTORY_S is the worst of those 60 and CHAT_LATENCY_P95_MARGIN the margin over it; the product, 1.485 s, is still 4 %
# under the 1.554 s a V0657 pair read BEFORE the speed work (g), so a real slide back still fails; the maximum (2 s) and the lost bound (30 s) do not move.
CHAT_LATENCY_P95_HISTORY_S = 1.35
CHAT_LATENCY_P95_MARGIN = 1.1
CHAT_LATENCY_P95_S = round(CHAT_LATENCY_P95_HISTORY_S * CHAT_LATENCY_P95_MARGIN, 3)    # the 95th percentile over this fails the test (after its one retry)
# a figure taken beside a heavy job (a browser proof, a build, a whole suite) measures the box: the host's one-minute load at or above this, read before the warm-up, after
# the timing and after the retry, makes a latency miss NOT MEASURED. 60 is the load the project's own roll gate refuses at ("gate on under 60"); the load did not predict a
# slow run below it (the 60 runs: 1.0 s misses at loads 33 to 61), which is why the box's load only decides what a MISS means, never whether a pass counts
BOX_BUSY_LOAD = 60.0
RETRY_SETTLE_S = 65.0         # the retry waits this long first: a mirror relays at most 12 of an agent's messages per thread a minute, and a thread takes 60 a minute
LOADAVG_PATH = "/proc/loadavg"

BURSTS = 3                    # alternating direction: A to B, B to A, A to B
PER_BURST = 10
RATE_PER_S = 5.0
OUTSIDER_MESSAGES = 5
POLL_S = 0.2

logger = logging.getLogger(__name__)

_TAG = "fedsuite-lat"
_OPEN_SEC = 45.0              # the thread's own opening (a knock and its accept), not a timed message
# V0663 (gwo_e9f20345d264d17b38c084c5): the warm-up before the timing. The V0662 pair proof's run 1 failed the guardrail
# on its 95th percentile alone (1.042 s against 1.0 s, 36 of 36 seen) with its leg 33 s after the pair was ready; run 3
# passed with nothing beside it. A fresh pair's first deliveries are slower than its settled ones (run 1: the host's
# deliveries to the other frame, A->B, and the outsider's; B->A was fast), so the flow sends up to WARMUP_ROUNDS untimed
# rounds of WARMUP_PER_ROUND messages from the host's member to the other frame's and stops at the first round seen whole
# within CHAT_LATENCY_P95_S. Host side only, never back through the relay: a mirror relays at most 12 of an agent's
# messages per thread a minute (chat_federation.FED_RL relay_agent_thread), and the accept, 3 warm-up messages and the
# 10 timed B->A ones made 14: the live check on nt261114x4 lost 2 of them in each of its 3 runs. At most 12 more
# host deliveries stay inside the thread's 60 a minute (deliver_thread). The warm-up is never counted and the limits do
# not move; a warm-up that never settles is said in the evidence and the timing then judges as before.
WARMUP_ROUNDS = 4
WARMUP_PER_ROUND = 3


def percentile(values: List[float], pct: float) -> Optional[float]:
    """Nearest-rank percentile of `values` (None for no values)."""
    if not values:
        return None
    s = sorted(values)
    rank = max(1, math.ceil(pct / 100.0 * len(s)))
    return s[rank - 1]


def judge(samples: List[Dict[str, Any]], max_s: float = CHAT_LATENCY_MAX_S, p95_s: float = CHAT_LATENCY_P95_S,
          lost_s: float = CHAT_LATENCY_LOST_S) -> Dict[str, Any]:
    """The verdict over every timed message. A sample is {"dir", "i", "latency_s" (None: not seen), "refused"}.
    A refused send is never a fast message: it counts as lost (the guardrail is about arriving)."""
    seen = [s["latency_s"] for s in samples if s.get("latency_s") is not None and not s.get("refused")]
    lost = [s for s in samples if s.get("refused") or s.get("latency_s") is None or s["latency_s"] > lost_s]
    over = [s for s in samples if s.get("latency_s") is not None and max_s < s["latency_s"] <= lost_s]
    p95 = percentile(seen, 95)
    by_dir: Dict[str, Dict[str, Any]] = {}
    for d in sorted({s["dir"] for s in samples}):
        vals = [s["latency_s"] for s in samples if s["dir"] == d and s.get("latency_s") is not None]
        by_dir[d] = {"n": sum(1 for s in samples if s["dir"] == d), "seen": len(vals),
                     "p50": percentile(vals, 50), "p95": percentile(vals, 95), "max": max(vals) if vals else None}
    return {
        "n": len(samples), "seen": len(seen), "lost": len(lost), "over_max": len(over),
        "p50": percentile(seen, 50), "p95": p95, "max": max(seen) if seen else None,
        "no_message_lost": not lost and bool(samples),
        "no_message_over_max": not over and bool(samples),
        "p95_within_limit": p95 is not None and p95 <= p95_s,
        "limits": {"max_s": max_s, "p95_s": p95_s, "lost_s": lost_s},
        "by_direction": by_dir,
        "lost_messages": [{k: s.get(k) for k in ("dir", "i", "refused")} for s in lost][:20],
        "slowest": sorted((s for s in samples if s.get("latency_s") is not None),
                          key=lambda s: -s["latency_s"])[:5],
    }


def needs_retry(verdict: Dict[str, Any]) -> bool:
    """Only a 95th-percentile miss is retried (once): a lost message or one over the maximum is a delivery defect or an outlier the limit exists to catch."""
    return bool(verdict["no_message_lost"] and verdict["no_message_over_max"] and not verdict["p95_within_limit"])


def decide(first: Dict[str, Any], retry: Optional[Dict[str, Any]], busy: bool) -> Dict[str, Any]:
    """The legs' verdicts from the first sample's judgment, the retry's (None when none ran) and whether the box was busy while the latency was timed.
    The 95th-percentile leg is the retry's when one ran (the first miss is reported beside it); a lost or over-maximum message in either sample fails its leg.
    `not_measured`: a latency leg (the maximum or the 95th percentile) failed on a busy box, so the figure measures the box; a lost message is a failure on any box."""
    samples = [first] + ([retry] if retry is not None else [])
    lost_ok = all(v["no_message_lost"] for v in samples)
    over_ok = all(v["no_message_over_max"] for v in samples)
    p95_ok = (retry if retry is not None else first)["p95_within_limit"]
    return {"retried": retry is not None, "no_message_lost": lost_ok, "no_message_over_max": over_ok, "p95_within_limit": p95_ok,
            "not_measured": bool(busy and lost_ok and not (over_ok and p95_ok))}


def box_load() -> Optional[float]:
    """The host's one-minute load average (/proc/loadavg is the kernel's, not the container's), or None when it cannot be read."""
    try:
        with open(LOADAVG_PATH) as f:
            return float(f.read().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def box_busy(loads: List[Optional[float]], limit: Optional[float] = None) -> bool:
    """Whether any load read reached the limit (a read that failed decides nothing)."""
    lim = BOX_BUSY_LOAD if limit is None else limit
    return any(l is not None and l >= lim for l in loads)


async def _timed(rig, direction: str, sends: List[Tuple[str, Dict[str, Any], str]], reader_label: str,
                 reader: Dict[str, str], reader_conv: Optional[str] = None,
                 find_conv=None) -> List[Dict[str, Any]]:
    """Send each (label, speaker, conversation) message on a 1/RATE_PER_S schedule, each timed from just before its
    send; one poller reads `reader`'s copy every POLL_S and stamps a body the first time it shows. `find_conv`, for a
    thread the reader does not hold yet (the outsider's knock), is asked until it names the reader's copy."""
    bodies = [f"{_TAG} {direction} {i} {uuid.uuid4().hex[:8]}" for i in range(len(sends))]
    sent_at: Dict[str, float] = {}
    seen_at: Dict[str, float] = {}
    refused: Dict[str, str] = {}
    answered: Dict[str, Any] = {}
    conv = {"id": reader_conv}
    done = asyncio.Event()

    async def one(i: int, label: str, speaker: Dict[str, str], target: Dict[str, Any]) -> None:
        b = bodies[i]
        sent_at[b] = time.monotonic()
        r, ref = await _send(rig, label, speaker, b, **target)
        if ref:
            refused[b] = str(ref)[:160]
        elif isinstance(r, dict):
            answered[b] = r.get("conversation_id")

    async def poll() -> None:
        while not done.is_set():
            if conv["id"] is None and find_conv is not None:
                conv["id"] = await find_conv()
            if conv["id"] is not None:
                page, _ = await _read(rig, reader_label, reader, conv["id"])
                now = time.monotonic()
                if isinstance(page, dict):
                    for m in page.get("messages") or []:
                        b = (m or {}).get("body") if isinstance(m, dict) else None
                        if b in sent_at and b not in seen_at:
                            seen_at[b] = now
            if len(sent_at) == len(bodies):
                if all(b in seen_at or b in refused for b in bodies):
                    return
                if time.monotonic() - max(sent_at.values()) > CHAT_LATENCY_LOST_S:
                    return
            await asyncio.sleep(POLL_S)

    poller = asyncio.create_task(poll())
    start = time.monotonic()
    tasks = []
    for i, (label, speaker, target) in enumerate(sends):
        wait = start + i / RATE_PER_S - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        tasks.append(asyncio.create_task(one(i, label, speaker, target)))
    await asyncio.gather(*tasks)
    try:
        await asyncio.wait_for(poller, CHAT_LATENCY_LOST_S + 15)
    except asyncio.TimeoutError:
        done.set()
        poller.cancel()
    done.set()
    return [{"dir": direction, "i": i, "body": b,
             "latency_s": round(seen_at[b] - sent_at[b], 3) if b in seen_at and b in sent_at else None,
             "refused": refused.get(b), "conversation_id": answered.get(b)} for i, b in enumerate(bodies)]


async def _warm_up(rig, A: str, B: str, n: Dict[str, str], w: Dict[str, str], host_conv: str,
                   mirror: str) -> Dict[str, Any]:
    """The untimed rounds before the timing (see WARMUP_ROUNDS), host side only: {"settled", "rounds", "per_round":
    [{a_to_b: the round's slowest seen latency, or None for a message not seen}], "why" when it never settled}."""
    per_round: List[Dict[str, Any]] = []
    for r in range(WARMUP_ROUNDS):
        out = await _timed(rig, f"warmup{r + 1}:A->B", [(A, n, {"conversation_id": host_conv})] * WARMUP_PER_ROUND,
                           B, w, mirror)

        def slowest(ss: List[Dict[str, Any]]) -> Any:
            vals = [x.get("latency_s") for x in ss]
            return None if any(v is None or x.get("refused") for v, x in zip(vals, ss)) else max(vals, default=None)
        row = {"a_to_b": slowest(out)}
        per_round.append(row)
        if all(v is not None and v <= CHAT_LATENCY_P95_S for v in row.values()):
            return {"settled": True, "rounds": r + 1, "per_round": per_round}
        if any(v is None for v in row.values()):     # a message not seen is not a cold pair: the timing judges it
            return {"settled": False, "rounds": r + 1, "per_round": per_round,
                    "why": f"warm-up round {r + 1} lost a message, so the warm-up stopped there"}
    return {"settled": False, "rounds": WARMUP_ROUNDS, "per_round": per_round,
            "why": f"no warm-up round of {WARMUP_ROUNDS} was seen whole within {CHAT_LATENCY_P95_S} s: the timing "
                   f"judges a pair that had not settled"}


@federation_test(
    name="chat_latency_cross_frame_under_traffic",
    category="chat_federation",
    budget_sec=600.0,     # V0663: up to WARMUP_ROUNDS untimed rounds before the timing; V0673 73-T4: and one retry of the 95th-percentile leg (its wait and its timing)
    severity="critical",
    requires=_REQUIRES,
    tags=["chat", "ourchat", "latency", "cross_frame", "guardrail"],
    alone=True,           # TESTER_NIGHT_20261229.md: eleven lines of other chat rows in its first burst's seconds made it slow
)
async def test_chat_latency(rig: FederationTestRig) -> AssertionResult:
    """Cross-frame chat arrives within the limits under simulated traffic (the module docstring has the numbers)."""
    async def body(legs: _Legs, made, hooks, own) -> None:
        base = await _frames(rig)
        A, B = own[_A], own[_B]     # the flow's own developer on each frame (V0662): its traffic fills no other hook
        n = await _agent(rig, A, "lat-n", made)
        w = await _agent(rig, B, "lat-w", made)
        n_key, w_key = _key(n["did"], base[_A]), _key(w["did"], base[_B])
        hook_a = await _hook(rig, A, ["chat.message.received"], hooks)
        hook_b = await _hook(rig, B, ["chat.message.received"], hooks)

        # the thread: N (sandbox-A, the host) knocks W (sandbox-B); W's reply accepts it
        r, refused = await _send(rig, A, n, f"{_TAG} knock", target_remote_key=w_key)
        host_conv = r.get("conversation_id") if isinstance(r, dict) and not refused else None
        mirror = await _until(lambda: _mirror_of(rig, w, n_key, "requests"), _OPEN_SEC) if host_conv else None
        acc, aref = (await _send(rig, B, w, f"{_TAG} accept", conversation_id=mirror)) if mirror else (None, "no mirror")
        opened = bool(host_conv and mirror and not aref and (_posted(acc) or {}).get("relayed") is True)
        if not legs.check("the_thread_opens", opened, {"host_conv": host_conv, "mirror": mirror,
                                                       "knock_refused": refused, "accept_refused": aref}):
            return

        loads: List[Optional[float]] = [box_load()]
        warm = await _warm_up(rig, A, B, n, w, host_conv, mirror)
        loads.append(box_load())
        samples: List[Dict[str, Any]] = []
        for b in range(BURSTS):
            if b % 2 == 0:   # the host's member to the other frame's
                sends = [(A, n, {"conversation_id": host_conv})] * PER_BURST
                samples += await _timed(rig, f"burst{b + 1}:A->B", sends, B, w, mirror)
            else:            # back through the relay
                sends = [(B, w, {"conversation_id": mirror})] * PER_BURST
                samples += await _timed(rig, f"burst{b + 1}:B->A", sends, A, n, host_conv)

        # the outsider: a fresh agent on sandbox-B, its first message the knock, then five
        o = await _agent(rig, B, "lat-o", made)
        o_key = _key(o["did"], base[_B])
        knock = await _timed(rig, "outsider:knock", [(B, o, {"target_remote_key": n_key})], A, n,
                             find_conv=lambda: _mirror_of(rig, n, o_key, "requests"))
        samples += knock
        o_conv = knock[0].get("conversation_id")          # the outsider's own thread, as its knock answered it
        n_mirror = await _mirror_of(rig, n, o_key, "requests")
        if n_mirror:
            await _send(rig, A, n, f"{_TAG} welcome", conversation_id=n_mirror)   # the accept, as above
        if legs.check("the_outsider_reaches_the_host_member", bool(n_mirror and o_conv),
                      {"o_conv_on_b": o_conv, "n_mirror_on_a": n_mirror}):
            sends = [(B, o, {"conversation_id": o_conv})] * OUTSIDER_MESSAGES
            samples += await _timed(rig, "outsider:B->A", sends, A, n, n_mirror)

        verdict = judge(samples)
        loads.append(box_load())
        # V0673 73-T4: a 95th-percentile miss alone is retried ONCE, after the per-minute relay windows have reset, on the same thread and agents (the warm-up is done);
        # both samples are reported, and the leg is the retry's
        retry_samples: List[Dict[str, Any]] = []
        retry_verdict: Optional[Dict[str, Any]] = None
        if needs_retry(verdict):
            await asyncio.sleep(RETRY_SETTLE_S)
            for b in range(BURSTS):
                if b % 2 == 0:
                    sends = [(A, n, {"conversation_id": host_conv})] * PER_BURST
                    retry_samples += await _timed(rig, f"retry:burst{b + 1}:A->B", sends, B, w, mirror)
                else:
                    sends = [(B, w, {"conversation_id": mirror})] * PER_BURST
                    retry_samples += await _timed(rig, f"retry:burst{b + 1}:B->A", sends, A, n, host_conv)
            if n_mirror and o_conv:
                sends = [(B, o, {"conversation_id": o_conv})] * OUTSIDER_MESSAGES
                retry_samples += await _timed(rig, "retry:outsider:B->A", sends, A, n, n_mirror)
            retry_verdict = judge(retry_samples)
            loads.append(box_load())
        busy = box_busy(loads)
        final = decide(verdict, retry_verdict, busy)
        # beside the figures, not deciding them: how many of the timed messages the owners' hooks were told about
        told: Dict[str, Any] = {}
        for frame, label, hook, conv in ((_B, B, hook_b, mirror), (_A, A, hook_a, host_conv)):
            got = await _told(rig, label, hook, "chat.message.received", conv)
            told[frame] = None if got is None else sum(
                1 for d in got if str(((d.get("message") or {}).get("body")) or "").startswith(f"{_TAG} burst"))
        evidence = {k: verdict[k] for k in ("n", "seen", "lost", "over_max", "p50", "p95", "max", "limits",
                                            "by_direction", "lost_messages", "slowest")}
        evidence["owners_hooks_told"] = told
        evidence["warm_up"] = warm
        evidence["retried"] = final["retried"]
        evidence["p95_samples"] = [verdict["p95"]] + ([retry_verdict["p95"]] if retry_verdict is not None else [])
        evidence["box_load"], evidence["box_busy"] = loads, busy
        if retry_verdict is not None:
            evidence["retry"] = {k: retry_verdict[k] for k in ("n", "seen", "lost", "over_max", "p50", "p95", "max", "slowest")}
        # the figures on every run, a pass included (a passing outcome keeps its legs, not their evidence): counts and
        # seconds as scalars (the tester's log gate, test_tester_logs_v0653: no whole value in a log line)
        directions = " ".join(f"{d}:n={v['n']},seen={v['seen']},p50={v['p50']},p95={v['p95']},max={v['max']}"
                              for d, v in verdict["by_direction"].items())
        logger.info("[FederationSuite] chat latency: n=%s seen=%s lost=%s over_max=%s p50=%s p95=%s max=%s "
                    "hooks_told_a=%s hooks_told_b=%s warm_up_rounds=%s warm_up_settled=%s %s", verdict["n"],
                    verdict["seen"], verdict["lost"],
                    verdict["over_max"], verdict["p50"], verdict["p95"], verdict["max"], told.get(_A), told.get(_B),
                    warm.get("rounds"), warm.get("settled"), directions)
        if final["not_measured"]:
            # a figure taken beside a heavy job (a browser proof, a build) measures the box: NOT MEASURED, never FAILED (a lost message is not hidden by this)
            figures = f"p95 {evidence['p95_samples']} against {CHAT_LATENCY_P95_S}, max {verdict['max']} against {CHAT_LATENCY_MAX_S}"
            raise PreconditionUnmet(f"box_busy: the box's one-minute load read {max(l for l in loads if l is not None)} (limit {BOX_BUSY_LOAD}) while the latency was timed "
                                    f"({figures}); a figure taken beside a heavy run measures the box, not the product: NOT MEASURED")
        legs.check("no_message_lost", final["no_message_lost"], evidence)
        legs.check("no_message_over_max", final["no_message_over_max"], {"over_max": verdict["over_max"], "slowest": verdict["slowest"],
                                                                         "retry_over_max": (retry_verdict or {}).get("over_max")})
        legs.check("p95_within_limit", final["p95_within_limit"], {"p95": verdict["p95"], "p95_samples": evidence["p95_samples"], "retried": final["retried"],
                                                                   "limit": CHAT_LATENCY_P95_S, "warm_up": warm, "box_load": loads})

    return await _run(rig, ["the_thread_opens", "the_outsider_reaches_the_host_member", "no_message_lost",
                            "no_message_over_max", "p95_within_limit"],
                      "cross-frame chat arrives within the latency limits under simulated traffic", body, owners=True)
