"""V0673 73-P7 (order gwo_9cecf07a4464c5a141f991a4; DESIGN_2026-11-21_COMPLIANCE_PACKS_ACT.md section 3.7): the packs' Rego mirror
(identity-fabric/policies/agentvault_packs.rego) beside the registry's Python, on the SAME inputs.

The mirror is no call site: the registry decides in Python, and OPA stays off the request path. A mirror that nothing runs against the code it mirrors is
an opinion that rots, so this file runs the real functions of the registry and the real Rego on a grid of inputs and refuses a difference:

  approval_thresholds  pack_rules.threshold_hits           hold / would_hold   (every frame value x every rule mode, the boundary, one or two packs)
  retention            pack_rules.chat_windows             the window a pack set puts on a room: its mode and hours
  data_residency       pack_rules.residency_decision       refused / would_refuse (a country allows its subdivisions, no declaration fails closed)
  exports (V0674)      the same decision                   export_breach: a card served in full where an enforced pack refuses; held to the same answer by the
                                                           verifier's own copy of the region rule (verifier/inputs.py), which imports nothing of the registry
  reporting            pack_report.state_of                current / due / overdue

(The retention EXPIRY arithmetic, what the sweeper deletes at a given age under a room's own timer, is judged against the real sweeper on a real Postgres in
tests/test_pack_coherent_db_v0673.py.)

A control proves the grid can fail: with the registry's mode rule broken (the frame's mode alone decides) the same grid reports differences.
Skipped unless OPA_VERIFIER_BIN names an opa binary and OPA_VERIFIER_POLICY_DIR the stack's identity-fabric/policies directory; once they are set, a policy
directory WITHOUT agentvault_packs.rego is a failure, never a skip. Skipped, never silently passed.
RED before: the mirror does not exist.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import itertools
import json
import os
import pathlib
import subprocess
from decimal import Decimal

import pytest

BIN = os.environ.get("OPA_VERIFIER_BIN")
POLICY_DIR = os.environ.get("OPA_VERIFIER_POLICY_DIR")
if not (BIN and POLICY_DIR and os.path.exists(BIN) and os.path.isdir(POLICY_DIR)):
    pytest.skip("needs an opa binary (OPA_VERIFIER_BIN) and the stack's identity-fabric/policies (OPA_VERIFIER_POLICY_DIR). "
                "Skipped, never silently passed.", allow_module_level=True)

from agentvault_registry.services import compliance_packs as cp  # noqa: E402
from agentvault_registry.services import pack_report, pack_rules  # noqa: E402

MIRROR = pathlib.Path(POLICY_DIR) / "agentvault_packs.rego"
FRAMES = ["off", "shadow", "enforce", "ENFORCE ", " shadow", "bogus", "", None]      # what COMPLIANCE_PACKS_MODE can hold
RULE_MODES = [None, "shadow", "enforce", "off", "weird"]                           # a stored rule's own mode (absent: a pack from before V0673)
FAR = [None, "de", "de-by", "DE", " de-by ", "fr", "d", "de-", "deu", "us-ca"]


@pytest.fixture(scope="module")
def mirror():
    assert MIRROR.is_file(), f"the policy directory has no agentvault_packs.rego ({MIRROR.parent}): the mirror ships in the stack with this change"
    return str(MIRROR)


def opa_all(mirror, inp):
    """Every decision of the mirror's package for one input (one opa process)."""
    p = subprocess.run([BIN, "eval", "--format", "json", "--stdin-input", "--data", mirror, "data.agentvault.packs"],
                       input=json.dumps(inp).encode(), capture_output=True, timeout=60)
    assert p.returncode == 0, p.stderr.decode(errors="replace")[:300]
    return json.loads(p.stdout)["result"][0]["expressions"][0]["value"]


def frame_of(raw):
    return cp.frame_mode({} if raw is None else {"COMPLIANCE_PACKS_MODE": raw})


def settings_of(rule, bodies):
    return {"compliance_packs": {f"p{i}": {rule: b} for i, b in enumerate(bodies)}}


def body(mode, **values):
    return {**values, **({} if mode is None else {"mode": mode})}


# ---------------------------------------------------------------------------------------------------------------------------------------------------- hold ---

def py_hold(frame_raw, packs, field, amount, consumed):
    hits = pack_rules.threshold_hits(settings_of("approval_thresholds", packs), field, Decimal(str(amount)), frame=frame_of(frame_raw))
    enforcing = [h for h in hits if h[0].mode == "enforce"]
    return {"hold": bool(enforcing) and not consumed, "would_hold": bool(hits) and not enforcing}


def hold_grid():
    for frame, mode, amount, consumed in itertools.product(FRAMES, RULE_MODES, (99, 100), (False, True)):
        yield frame, [body(mode, payment_amount=100)], "payment_amount", amount, consumed
    choices = [body("enforce", payment_amount=100), body("shadow", payment_amount=50), body("enforce", payment_amount=1000), body(None, payment_amount=100)]
    for frame, pair, amount in itertools.product(("shadow", "enforce"), itertools.combinations_with_replacement(choices, 2), (60, 500, 5000)):
        yield frame, list(pair), "payment_amount", amount, False
    for frame, mode in itertools.product(("shadow", "enforce"), ("shadow", "enforce")):        # the contract field is its own threshold
        yield frame, [body(mode, payment_amount=1000, contract_amount=10)], "contract_amount", 10, False
        yield frame, [body(mode, payment_amount=1000, contract_amount=10)], "contract_amount", 9, False


def check_holds(mirror):
    bad, seen = [], {"hold": set(), "would_hold": set()}
    n = 0
    for frame, packs, field, amount, consumed in hold_grid():
        got = opa_all(mirror, {"frame_mode": frame, "field": field, "amount": amount, "approval_consumed": consumed, "packs": packs})
        want = py_hold(frame, packs, field, amount, consumed)
        n += 1
        for k in want:
            seen[k].add(want[k])
            if got.get(k) is not want[k]:
                bad.append((k, frame, packs, field, amount, consumed, "python", want[k], "rego", got.get(k)))
    return bad, seen, n


def test_the_mirror_holds_exactly_what_the_registry_holds(mirror):
    bad, seen, n = check_holds(mirror)
    assert n >= len(FRAMES) * len(RULE_MODES) * 4, n                                         # the grid ran (an all() over nothing proves nothing)
    assert seen["hold"] == {True, False} and seen["would_hold"] == {True, False}, seen        # and it is not one-sided
    assert not bad, bad[:4]


def test_the_grid_can_fail_when_the_mode_rule_is_broken(mirror, monkeypatch):
    # a registry whose effective mode ignored the rule's own mode (the frame alone decides): the same grid must report differences
    monkeypatch.setattr(cp, "effective_mode", lambda body, frame=None: frame if frame in cp.FRAME_MODES else cp.frame_mode())
    bad, _seen, _n = check_holds(mirror)
    assert bad, "the grid saw no difference between the mirror and a registry that ignores the rule's mode: it cannot fail"


# ---------------------------------------------------------------------------------------------------------------------------------------------- retention ---

class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _Db:
    def __init__(self, rows):
        self.rows = rows

    async def execute(self, *_a, **_k):
        return _Rows(self.rows)


def py_window(frame_raw, packs):
    out = asyncio.run(pack_rules.chat_windows(_Db([("org-a", settings_of("retention", packs))]), frame_of(frame_raw)))
    assert len(out) <= 1
    return (out[0]["mode"], out[0]["hours"]) if out else None


def test_the_mirror_picks_the_window_the_registry_picks(mirror):
    bodies = [body("enforce", chat_message_days=7), body("shadow", chat_message_days=3), body("enforce", chat_message_days=30), body(None, chat_message_days=1),
              body("enforce", chat_message_days=0), body("enforce", chat_message_days=True), body("shadow", audit_log_days=30), body("off", chat_message_days=2)]
    cases = [(f, [b]) for f in FRAMES for b in bodies]
    cases += [(f, list(c)) for f in ("shadow", "enforce") for c in itertools.combinations(bodies, 2)]
    cases += [(f, list(c)) for f in ("shadow", "enforce") for c in itertools.combinations(bodies[:4], 3)]
    bad, seen = [], set()
    for frame, packs in cases:
        got = opa_all(mirror, {"frame_mode": frame, "packs": packs})
        want = py_window(frame, packs)
        seen.add(want)
        have = (got["window_mode"], got["window_hours"]) if "window_mode" in got else None
        if have != want:
            bad.append((frame, packs, "python", want, "rego", have))
    assert len(cases) >= 120, len(cases)
    assert None in seen and ("enforce", 168) in seen and ("shadow", 24) in seen and ("shadow", 72) in seen, seen        # none, each mode, each pick
    assert not bad, bad[:4]


# ------------------------------------------------------------------------------------------------------------------------------------------------ residency ---

def py_residency(frame_raw, packs, far):
    d = pack_rules.residency_decision(settings_of("data_residency", packs), far, frame=frame_of(frame_raw))
    return None if d is None else d.outcome


def test_the_mirror_refuses_exactly_where_the_registry_refuses(mirror):
    lists = [["de"], ["de-by"], ["eu", "de-by"], ["fr", "us-ca"], [" DE "], [""], []]
    bodies = [body(m, regions=r) for m in RULE_MODES for r in lists] + [body("enforce", label="no regions"), body("enforce", regions="de")]
    cases = [(f, [b], far) for f in FRAMES for b in bodies for far in FAR]
    pairs = [body("enforce", regions=["de"]), body("shadow", regions=["fr"]), body("enforce", regions=["de-by"]), body(None, regions=["fr"])]
    cases += [(f, list(c), far) for f in ("shadow", "enforce") for c in itertools.combinations(pairs, 2) for far in FAR]
    bad, seen = [], set()
    from agentvault_registry.verifier import inputs as verifier_inputs
    for frame, packs, far in cases:
        got = opa_all(mirror, {"frame_mode": frame, "far_region": far, "outcome": "served", "packs": packs})
        want = py_residency(frame, packs, far)
        seen.add(want)
        have = "refused" if got["refused"] else ("would_refuse" if got["would_refuse"] else None)
        if have != want or (got["refused"] and got["would_refuse"]):
            bad.append((frame, packs, far, "python", want, "rego", have))
        # V0674 74-X25: a card SERVED in full is a breach exactly where the registry would have refused it, in the mirror and in the verifier's own copy of the rule
        if got["export_breach"] is not (want == "refused"):
            bad.append((frame, packs, far, "export_breach", got["export_breach"], "python refused", want == "refused"))
        enforced = [{"pack": e.pack, "regions": [str(x) for x in e.values["regions"]]}
                    for e in pack_rules.rule_entries(settings_of("data_residency", packs), "data_residency", frame=frame_of(frame))
                    if e.mode == "enforce" and isinstance(e.values.get("regions"), list)]
        seen_breach = verifier_inputs.pack_exports_coherent({"groups": [{"region": far, "rules": enforced, "n": 1}]})["breach_count"] == 1
        if seen_breach != (want == "refused"):
            bad.append((frame, packs, far, "verifier copy", seen_breach, "python refused", want == "refused"))
    assert len(cases) >= 600, len(cases)
    assert seen == {None, "refused", "would_refuse"}, seen
    assert not bad, bad[:4]


# --------------------------------------------------------------------------------------------------------------------------------------------- reporting ---

def test_the_mirror_reads_a_report_as_current_due_or_overdue_as_the_registry_does(mirror):
    t0 = 1_700_000_000
    day = 86400
    bad, seen, n = [], set(), 0
    for interval in cp.INTERVALS:
        for last in (None, t0):
            for off in (-1, 0, interval * day - 1, interval * day, interval * day + 1, 2 * interval * day - 1, 2 * interval * day, 3 * interval * day):
                now = t0 + off
                py = pack_report.state_of(None if last is None else dt.datetime.fromtimestamp(last, dt.timezone.utc), interval,
                                          dt.datetime.fromtimestamp(now, dt.timezone.utc))["state"]
                got = opa_all(mirror, {"last_end": last, "now": now, "interval_days": interval})
                have = [s for s in ("current", "due", "overdue") if got["report_" + s]]
                n += 1
                seen.add(py)
                if have != [py]:
                    bad.append((interval, last, off, "python", py, "rego", have))
    assert n >= 60, n
    assert seen == {"current", "due", "overdue"}, seen
    assert not bad, bad[:4]


def test_a_tombstone_is_never_an_export_breach_and_a_served_card_outside_the_regions_always_is(mirror):
    packs = [body("enforce", regions=["de"])]
    for far in (None, "us", "de", "de-by", "fr"):
        tomb = opa_all(mirror, {"frame_mode": "enforce", "far_region": far, "outcome": "tombstone", "packs": packs})
        assert tomb["export_breach"] is False, far                       # the content-free tombstone is what the rule asks for
    for far in (None, "us", "fr"):
        served = opa_all(mirror, {"frame_mode": "enforce", "far_region": far, "outcome": "served", "packs": packs})
        assert served["export_breach"] is True, far                      # the control: the same peers, served in full
    for far in ("de", "de-by"):
        assert opa_all(mirror, {"frame_mode": "enforce", "far_region": far, "outcome": "served", "packs": packs})["export_breach"] is False
    # a shadow pack acts on nothing, so a card served in full to anywhere is no breach of an enforced rule
    shadow = opa_all(mirror, {"frame_mode": "enforce", "far_region": "us", "outcome": "served", "packs": [body("shadow", regions=["de"])]})
    assert shadow["export_breach"] is False and shadow["would_refuse"] is True
