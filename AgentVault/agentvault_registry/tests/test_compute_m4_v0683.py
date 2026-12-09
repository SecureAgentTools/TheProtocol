"""V0683 83-PH: the physical MVP's compute half (M4), without a database.

- numeric-tolerance/v1.0 (services/numeric_tolerance): numbers are decimal strings read exactly at the declared scale,
  never a float; each metric is exact at its boundary (L-infinity and L1 as they are, L2 and RMSE squared, cosine as
  (a.b)^2 >= (1 - e)^2 |a|^2 |b|^2 with a.b >= 0); the parameters and the opening are checked member by member, the
  opening against its digest before anything else; a provider that answers twice epsilon off is caught at the rate the
  agreement states (every placement of the hidden canaries enumerated, so the rate is exact, not sampled); a float in
  a result is refused; the module is the SDK's, byte for byte;
- the agreed tests take the kind tolerance (its template numeric-tolerance/v1.0), checked by the registry (services/acceptance_tolerance): a test with
  no opening shown yet waits, and once the opening was shown for one delivery a later one is not checked against it
  and fails (it does not pay through the test);
- the compute workload extension (services/compute_agent_card, its closed schema pinned by its bytes): fractions are
  decimal strings, energy and latency carry their basis and name who stands behind any value that is not the
  provider's own; COMPUTE_WORKLOADS_MODE off reads nothing, shadow writes and says what on would refuse, on refuses (at
  create, at update, at the pull, and the validate route says so), an unknown value reads as off; a reader shows
  every self-reported value as a claim.

RED on v0683/83-ph's M3 tip (3c69972f4): neither module exists and the agreed tests refuse the kind.
"""
from __future__ import annotations

import asyncio
import copy
import datetime as dt
import hashlib
import itertools
import json
import os
import pathlib
import re
import uuid
from fractions import Fraction
from types import SimpleNamespace

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://ci:ci@localhost:5432/ci")
os.environ.setdefault("API_KEY_SECRET", "ci-dummy-secret-0123456789abcdef")

import pytest  # noqa: E402

from agentvault_registry import schemas  # noqa: E402
from agentvault_registry.services import numeric_tolerance as nt  # noqa: E402

_SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry"
TOLERANCE_SHA256 = "022ff5c6d516f008b694ea6a50976d0493ea4e2030fcf1ffa71e5cd24d69d320"
SALT = "5a" * 16


def _params(**over):
    p = {"template": "numeric-tolerance/v1.0", "metric": "linf", "epsilon": "0.01", "scale": 3, "items": 4,
         "checked": {"count": 2, "min_passed": 2}, "opening_digest": "sha256:" + "00" * 32}
    p.update(over)
    return p


def _plus(x, d, scale=3):
    """x + d as a decimal string at the scale, exactly."""
    n = (Fraction(x) + d) * 10 ** scale
    assert n.denominator == 1
    n = int(n)
    return f"{'-' if n < 0 else ''}{abs(n) // 10 ** scale}.{abs(n) % 10 ** scale:0{scale}d}"


def _committed(params, checked, salt=SALT):
    """The poster's side: the opening and the parameters that commit to it."""
    opening = {"checked": [{"index": i, "reference": ref} for i, ref in checked], "salt": salt}
    return {**params, "opening_digest": nt.digest_of(opening)}, opening


# ── numbers ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_numbers_are_decimal_strings_read_exactly_at_the_scale():
    assert nt.scaled("1.25", 2) == 125 and nt.scaled("1.25", 4) == 12500 and nt.scaled("-0.5", 3) == -500
    assert nt.scaled("0", 0) == 0 and nt.scaled("12", 0) == 12
    for bad in ("1.255", "1e3", " 1", "01", "1.", ".5", "+1", "--1", "0x10", "", "1,5"):
        assert nt.scaled(bad, 2) is None, bad
    for not_text in (1.5, 1, None, True, ["1"]):
        assert nt.scaled(not_text, 2) is None, not_text
    assert nt.rational("1/1000") == nt.rational("0.001") == Fraction(1, 1000)
    assert nt.rational("2/4") == Fraction(1, 2)
    for bad in ("1/0", "-0.1", "1e-3", "0.1/2", 0.001, None, "1/" + "9" * 20):
        assert nt.rational(bad) is None, bad


# ── the metrics, exact at their boundaries ──────────────────────────────────────────────────────────────────────────

def _within(metric, out, ref, e, scale=3):
    return nt.within(metric, [nt.scaled(x, scale) for x in out], [nt.scaled(x, scale) for x in ref], nt.rational(e), scale)


@pytest.mark.parametrize("metric,at,past", [
    ("linf", ["0.010", "-0.010"], ["0.011", "0"]),
    ("l1", ["0.005", "-0.005"], ["0.006", "-0.005"]),
    ("l2", ["0.006", "0.008"], ["0.006", "0.009"]),         # 0.006^2 + 0.008^2 = 0.01^2
    ("rmse", ["0.010", "-0.010"], ["0.010", "0.011"]),       # the mean of the squares is 0.01^2
])
def test_each_distance_is_within_at_epsilon_and_not_one_step_past_it(metric, at, past):
    ref = ["0", "0"]
    assert _within(metric, at, ref, "0.01") and _within(metric, at, ref, "1/100")
    assert not _within(metric, past, ref, "0.01")


def test_cosine_is_compared_squared_and_never_within_against_the_reference():
    a, b = ["3", "4"], ["4", "3"]                              # cos = 24/25 exactly
    assert _within("cosine", a, b, "1/25", 0) and _within("cosine", a, b, "0.04", 0)
    assert not _within("cosine", a, b, "1/26", 0)
    assert not _within("cosine", ["1", "0"], ["-1", "0"], "0.99", 0)    # a.b < 0
    assert not _within("cosine", ["0", "0"], ["1", "0"], "0.5", 0)      # a zero vector
    assert _within("cosine", ["2", "0"], ["1", "0"], "0.01", 0)         # the length does not count, the direction does


# ── the parameters and the opening ──────────────────────────────────────────────────────────────────────────────────

def test_the_parameters_name_each_member_the_contract_names():
    assert nt.params_problems(_params()) == []
    assert nt.params_problems(_params(rates={"false_accept": "1/11", "false_reject": "0"})) == []
    cases = [
        (_params(extra=1), "unknown members: extra"),
        (_params(template="numeric-tolerance/v2.0"), "params.template"),
        (_params(metric="l3"), "params.metric"),
        (_params(epsilon="0"), "params.epsilon"),
        (_params(epsilon=0.01), "params.epsilon"),
        (_params(metric="cosine", epsilon="1"), "below 1 for cosine"),
        (_params(scale=19), "params.scale"),
        (_params(items=True), "params.items"),
        (_params(items=nt.MAX_ITEMS + 1), "params.items"),
        (_params(checked={"count": 5, "min_passed": 1}), "params.checked.count"),
        (_params(checked={"count": 2, "min_passed": 3}), "params.checked.min_passed"),
        (_params(checked={"count": 2}), "params.checked: an object"),
        (_params(opening_digest="sha256:" + "0" * 63), "params.opening_digest"),
        (_params(rates={"false_accept": 0.1, "false_reject": "0"}), "params.rates"),
        (_params(rates={"false_accept": "2", "false_reject": "0"}), "params.rates"),
    ]
    for params, said in cases:
        problems = nt.params_problems(params)
        assert len(problems) == 1 and said in problems[0], (params, problems)
    assert nt.params_problems([]) == ["params: an object"]


def test_the_opening_is_checked_against_its_digest_before_anything_else():
    params, opening = _committed(_params(), [(0, ["0.5"]), (3, ["1.25"])])
    assert nt.opening_problems(params, opening) == []
    other = {**opening, "salt": "6b" * 16}
    assert nt.opening_problems(params, other) == ["the opening's digest is not the one committed in the agreement"]
    assert "no canonical JSON form" in nt.opening_problems(params, {**opening, "salt": 1.5})[0]
    big = {"checked": [{"index": 0, "reference": ["1"] * 70_000}], "salt": SALT}
    assert "larger than" in nt.opening_problems({**params, "opening_digest": nt.digest_of(big)}, big)[0]
    # a malformed opening the agreement committed to is named, member by member
    for checked, said in (([(0, ["0.5"]), (0, ["1"])], "checked[1].index"),
                          ([(0, ["0.5"]), (4, ["1"])], "checked[1].index"),
                          ([(0, ["0.5"])], "exactly 2 entries"),
                          ([(0, ["0.5"]), (1, ["1.2345"])], "checked[1].reference")):
        p2, o2 = _committed(_params(), checked)
        problems = nt.opening_problems(p2, o2)
        assert any(said in x for x in problems), (checked, problems)
    p3, o3 = _committed(_params(), [(0, ["0.5"]), (3, ["1.25"])], salt="ab")
    assert nt.opening_problems(p3, o3) == ["salt: 32 to 128 lower-case hex digits"]


# ── the outcome ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_delivery_passes_when_enough_checked_outputs_are_within_and_names_only_counts():
    params, opening = _committed(_params(checked={"count": 2, "min_passed": 1}), [(1, ["0.500", "2"]), (2, ["1", "1"])])
    good = {"outputs": [["9"], ["0.505", "2.010"], ["1.1", "1"], ["7", "7", "7"]], "note": "the parties' own"}
    outcome, reason, counts = nt.outcome(params, opening, good)
    assert (outcome, counts) == ("passed", {"checked": 2, "within": 1})
    assert reason == "1 of 2 checked outputs within linf 0.01 (at least 1 needed)"
    strict = {**params, "checked": {"count": 2, "min_passed": 2}}
    assert nt.outcome(strict, opening, good)[0] == "failed"
    # a checked output of another length than its reference is not within
    assert nt.outcome(params, opening, {"outputs": [["9"], ["0.5"], ["1.1", "1"], ["7"]]})[2] == {"checked": 2, "within": 0}


def test_what_the_worker_controls_fails_the_delivery_and_a_float_in_a_result_is_refused():
    params, opening = _committed(_params(), [(0, ["1"]), (1, ["1"])])
    for delivery, said in (({"outputs": [["1"], ["1"], ["1"]]}, "does not hold 4 outputs"),
                           ({"result": [["1"]] * 4}, "does not hold 4 outputs"),
                           ({"outputs": [["1"], ["1"], "1", ["1"]]}, "not a list of 1 to"),
                           ({"outputs": [["1"], ["1"], [], ["1"]]}, "not a list of 1 to"),
                           ({"outputs": [["1"], ["1"], ["1"], ["1.0001"]]}, "at most 3 places"),   # an output nobody checks
                           ({"outputs": [["1"], ["1"], ["1"], [1.5]]}, "at most 3 places")):
        outcome, reason, counts = nt.outcome(params, opening, delivery)
        assert outcome == "failed" and said in reason and counts["within"] == 0, (delivery, reason)
    with pytest.raises(nt.ToleranceError, match="floating-point"):
        nt.canonical({"outputs": [["1"], [1.5]]})


def test_a_provider_off_by_twice_epsilon_is_caught_at_the_rate_the_agreement_states():
    """Twelve outputs, three hidden canaries, all three must pass. A provider exact on six inputs and twice epsilon off on the
    other six passes only when every canary lands on its exact six: C(6,3) / C(12,3) = 20 / 220 = 1/11, the false-accept
    rate the agreement states. Every placement is enumerated, each committed and opened as a poster would."""
    e, items = Fraction(1, 100), 12
    truth = [[f"{i}.000", f"{i}.500"] for i in range(items)]
    cheap = [[x if i < 6 else _plus(x, 2 * e) for x in row] for i, row in enumerate(truth)]
    assert all(Fraction(c) - Fraction(t) == 2 * e for row_c, row_t in zip(cheap[6:], truth[6:]) for c, t in zip(row_c, row_t))
    base = _params(items=items, checked={"count": 3, "min_passed": 3}, rates={"false_accept": "1/11", "false_reject": "0"})
    passes = total = 0
    for placement in itertools.combinations(range(items), 3):
        params, opening = _committed(base, [(i, truth[i]) for i in placement])
        assert nt.opening_problems(params, opening) == []
        total += 1
        passes += nt.outcome(params, opening, {"outputs": cheap})[0] == "passed"
        assert nt.outcome(params, opening, {"outputs": truth})[0] == "passed"           # never a false reject
    assert (passes, total) == (20, 220)
    assert Fraction(passes, total) == nt.rational(base["rates"]["false_accept"])
    everywhere = [[_plus(x, 2 * e) for x in row] for row in truth]
    params, opening = _committed(base, [(0, truth[0]), (5, truth[5]), (11, truth[11])])
    assert nt.outcome(params, opening, {"outputs": everywhere})[0] == "failed"       # off everywhere: always caught


def test_the_rung_follows_from_how_many_outputs_are_checked():
    assert nt.rung_of(_params(items=4, checked={"count": 4, "min_passed": 4})) == 1
    assert nt.rung_of(_params(items=4, checked={"count": 1, "min_passed": 1})) == 2


def test_the_module_carries_the_pinned_bytes_and_only_the_standard_library():
    raw = (_SRC / "services" / "numeric_tolerance.py").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == TOLERANCE_SHA256
    body = raw.decode().split('"""', 2)[2]
    assert "agentvault_registry" not in body and not re.search(r"^from \.|^import \.", body, re.M)
    imported = set(re.findall(r"^(?:from|import) ([a-z_]+)", body, re.M))
    assert imported <= {"__future__", "hashlib", "json", "re", "fractions", "typing"}, imported


# ── the agreed tests take the kind ───────────────────────────────────────────────────────────────────────────────────

def test_the_agreed_tests_take_the_tolerance_kind_where_the_registry_serves_compute(cmode, monkeypatch):
    """Agreed tests run on registries that never chose compute (production's switch reads on): the kind opens with
    COMPUTE_WORKLOADS_MODE, never with the release, and registry-config states it only where it is open."""
    from agentvault_registry import main as M, models
    from agentvault_registry.core import federation_view as fv
    from agentvault_registry.services import acceptance as acc, work_types as wt
    assert "tolerance" in acc.KINDS and "tolerance" not in acc.KINDS_OPEN and acc.CHECKER_OF_KIND["tolerance"] == "registry"
    width = models.GuildWorkOrder.__table__.c.acceptance_kind.type.length      # the order's copy of the kind, for lists
    assert all(len(k) <= width for k in acc.KINDS), (width, acc.KINDS)

    async def no_manifest():
        return None
    monkeypatch.setattr(fv, "manifest_now", no_manifest)
    route = next(r for r in M.app.routes if getattr(r, "path", "") == "/api/v1/public/registry-config")
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    doc = {"kind": "tolerance", "params": _params()}
    assert acc.kinds_open() == acc.KINDS_OPEN
    assert acc.check_agreement(doc) == ["kind: tolerance is not open on this registry (it opens where the registry serves compute "
                                        "workloads, COMPUTE_WORKLOADS_MODE shadow or on); open here: schema, hash_match, attested, ci"]
    assert asyncio.run(route.endpoint())["guild_acceptance_kinds"] == list(acc.KINDS_OPEN)
    assert wt.closed_kind("tolerance").startswith("kind: tolerance is not open on this registry")     # the work types' starters
    for word in ("shadow", "on"):
        cmode(word)
        assert acc.kinds_open() == acc.KINDS_OPEN + ("tolerance",), word
        assert acc.check_agreement(doc) == [], word
        assert asyncio.run(route.endpoint())["guild_acceptance_kinds"] == list(acc.KINDS_OPEN) + ["tolerance"], word
        assert wt.closed_kind("tolerance") is None, word
    cmode("enforce")                                             # any other word reads off: the kind stays closed
    assert acc.kinds_open() == acc.KINDS_OPEN
    cmode("on")
    problems = acc.check_agreement({"kind": "tolerance", "params": _params(epsilon=0.01)})
    assert len(problems) == 1 and problems[0].startswith("params.epsilon")
    problems = acc.check_agreement({"kind": "tolerance", "params": _params(), "checker": {"kind": "agent", "did": "did:a:x"}})
    assert problems == ["checker: a tolerance test is checked by registry"]



def test_the_receipt_states_a_tolerance_tests_rung_from_its_parameters():
    """A Guild receipt names the agreed test's rung: a tolerance test checking every output is rung 1, one with hidden
    canaries rung 2, and one whose parameters cannot be read the rung of a sampled check."""
    from agentvault_registry.services import acceptance as acc, guild_receipt_v2 as v2
    order = {"id": "gwo_rung", "acceptance_kind": "tolerance", "deliverable": {"outputs": [["1"]] * 4}}

    def rung(params):
        agreed = (1, acc.AGREED_EVENT, {"agreement": {"kind": "tolerance", "params": params}, "agreement_digest": "sha256:" + "a" * 64})
        return v2.acceptance_at_settlement(order, [agreed])["rung"]
    assert rung(_params(items=4, checked={"count": 4, "min_passed": 4})) == 1
    assert rung(_params(items=4, checked={"count": 2, "min_passed": 2})) == 2
    assert rung({"checked": {"count": 4}, "items": 4}) == 2


def test_a_test_with_no_opening_waits_and_a_spent_opening_checks_no_later_delivery():
    from agentvault_registry.services import acceptance_tolerance as tol
    agreed = {"kind": "tolerance", "params": _params()}
    od = agreed["params"]["opening_digest"]
    assert tol.without_opening(agreed, []) is None
    seen = [{"verdict": {"delivery_digest": "sha256:" + "11" * 32, "outcome": "could_not_check", "evidence_digest": od}}]
    assert tol.without_opening(agreed, seen) is None            # only a passed or failed verdict spends the opening
    for outcome in ("passed", "failed"):
        spent = [{"verdict": {"delivery_digest": "sha256:" + "11" * 32, "outcome": outcome, "evidence_digest": od}}]
        assert tol.without_opening(agreed, spent) == ("failed", tol.SPENT_REASON)
    other = [{"verdict": {"delivery_digest": "sha256:" + "11" * 32, "outcome": "failed", "evidence_digest": "sha256:" + "22" * 32}}]
    assert tol.without_opening(agreed, other) is None


# ── the compute workload extension ───────────────────────────────────────────────────────────────────────────────────

CURI = "https://theprotocol.cloud/extensions/v1/compute/workload"
PAY = "https://theprotocol.cloud/extensions/v1/auth/a2a-payment"
CSCHEMA_SHA256 = "a1b95597512f183b3338fe422230b644a59898c8e91f683ce0b4027be562921f"


def _cext(**over):
    params = {"version": "1.0", "roles": ["provider"],
              "backends": [{"id": "rack-1", "name": "Analog rack", "hardware_class": "analog", "as_of": "2026-12-01T10:00:00Z"}],
              "model": {"name": "world-model-s", "weights_sha256": "ab" * 32, "licence": "Apache-2.0"},
              "numeric": {"format": "analog", "precision_bits": 8},
              "claims": {"energy_per_unit_j": {"value": "0.0004", "basis": "self_reported"},
                         "p99_latency_ms": {"value": 40, "basis": "measured", "by": "did:theprotocol:buyer-1",
                                            "as_of": "2026-12-01T10:00:00Z"}},
              "metering": {"unit": "token", "circuit": "accurateResourceUsagePolicy/v2.0.0"},
              "pricing": {"model": "per_unit", "payment_extension": PAY},
              "evidence": {"acceptance_tests": ["numeric-tolerance/v1.0"], "verification_rungs": [1, 2]}}
    params.update(over)
    return {"uri": CURI, "params": params}


def _ccard(ext=None, pay=True):
    exts = [ext if ext is not None else _cext()] + ([{"uri": PAY, "params": {"base_rate": "1.5", "currency": "SBXA"}}] if pay else [])
    return {"protocolVersion": "1.0", "humanReadableId": "lab/analog", "agentVersion": "1.0.0", "name": "Analog Lab",
            "description": "An analog world model.", "url": "https://lab.example.org/a2a", "provider": {"name": "Example Lab"},
            "capabilities": {"streaming": False}, "authSchemes": [{"scheme": "bearer"}], "extensions": exts}


def _bad_ccard():
    return _ccard(_cext(claims={"energy_per_unit_j": {"value": 0.0004, "basis": "self_reported"}}))


@pytest.fixture
def cmode(monkeypatch):
    def set_(m):
        if m is None:
            monkeypatch.delenv("COMPUTE_WORKLOADS_MODE", raising=False)
        else:
            monkeypatch.setenv("COMPUTE_WORKLOADS_MODE", m)
    set_(None)
    return set_


def test_the_compute_schema_carries_its_pinned_bytes_and_every_object_in_it_is_closed():
    from agentvault_registry.services import compute_agent_card as C
    from agentvault_registry.services.quantum_receipts import METERING_CIRCUIT
    raw = C.schema_path().read_bytes()
    assert hashlib.sha256(raw).hexdigest() == CSCHEMA_SHA256 == C.SCHEMA_SHA256
    schema = json.loads(raw)
    assert schema["$defs"]["metering"]["properties"]["circuit"]["const"] == METERING_CIRCUIT
    open_objects = []

    def walk(node, where):
        if isinstance(node, dict):
            if node.get("type") == "object" and node.get("additionalProperties") is not False:
                open_objects.append(where)
            for k, v in node.items():
                walk(v, f"{where}.{k}")
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{where}[{i}]")
    walk(schema, "$")
    assert open_objects == []


def test_a_compute_card_is_checked_member_by_member_and_a_fraction_is_never_a_float():
    from agentvault_registry.services import compute_agent_card as C
    assert C.check(_ccard()) == [] and C.check({"name": "plain"}) == []
    cases = [
        (_cext(claims={"energy_per_unit_j": {"value": 0.0004, "basis": "self_reported"}}), "params.claims.energy_per_unit_j.value"),
        (_cext(claims={"energy_per_unit_j": {"value": "4e-4", "basis": "self_reported"}}), "params.claims.energy_per_unit_j.value"),
        (_cext(claims={"energy_per_unit_j": {"value": "0.0004", "basis": "metered"}}), "params.claims.energy_per_unit_j"),
        (_cext(claims={"energy_per_unit_j": {"value": "0.0004", "basis": "self_reported", "by": "did:a:b"}}),
         "params.claims.energy_per_unit_j"),
        (_cext(claims={}), "params.claims"),
        (_cext(metering={"unit": "shot", "circuit": "accurateResourceUsagePolicy/v2.0.0"}), "params.metering.unit"),
        (_cext(backends=[{"id": "r", "hardware_class": "abacus", "as_of": "2026-12-01T10:00:00Z"}]), "params.backends.0.hardware_class"),
        (_cext(model={"name": "m", "weights_sha256": "AB" * 32}), "params.model.weights_sha256"),
        (_cext(evidence={"acceptance_tests": ["answer-check/v1.0"], "verification_rungs": [1]}), "params.evidence.acceptance_tests.0"),
        (_cext(gpu_count=8), "params"),
    ]
    for ext, where in cases:
        problems = C.check(_ccard(ext))
        assert problems and all(x.startswith(where) for x in problems), (where, problems)
    dt_now = dt.datetime.now(dt.timezone.utc)
    later = (dt_now + dt.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    sem = [
        (_ccard(_cext(backends=[{"id": "r", "hardware_class": "gpu", "as_of": later}])), "params.backends.0.as_of"),
        (_ccard(_cext(backends=[{"id": "r", "hardware_class": "gpu", "as_of": "2026-12-01T10:00:00Z"}] * 2)), "used more than once"),
        (_ccard(pay=False), "params.pricing"),
        (_ccard(_cext(roles=["verifier"], evidence={"acceptance_tests": ["numeric-tolerance/v1.0"], "verification_rungs": [2]})), None),
    ]
    for card, said in sem:
        problems = C.check(card, now=dt_now)
        assert (problems == []) if said is None else (len(problems) == 1 and said in problems[0]), (said, problems)
    misplaced = _ccard()
    misplaced["capabilities"]["extensions"] = [_cext()]
    assert "belongs in the card's top-level extensions[]" in C.check(misplaced)[0]
    doubled = _ccard()
    doubled["extensions"].append(_cext())
    assert "carries 2" in C.check(doubled)[-1]


def test_the_compute_switch_is_off_by_default_and_an_unknown_value_reads_as_off(cmode, monkeypatch, caplog):
    from agentvault_registry.core.compute_mode import compute_workloads_mode
    from agentvault_registry.services import compute_agent_card as C
    assert compute_workloads_mode() == "off"
    for raw, want in (("shadow", "shadow"), (" ON ", "on"), ("off", "off"), ("enforce", "off"), ("true", "off")):
        cmode(raw)
        assert compute_workloads_mode() == want, raw
    cmode("off")
    monkeypatch.setattr(C, "check", lambda *a, **k: (_ for _ in ()).throw(AssertionError("off must not run the check")))
    assert C.gate(_bad_ccard(), where="create") is None
    monkeypatch.undo()


def test_shadow_writes_and_says_what_on_refuses_at_create_update_and_the_validate_route(cmode, caplog):
    from agentvault_registry.crud import agent_card as crud
    from agentvault_registry.routers import utils as U
    from agentvault_registry.services import compute_agent_card as C

    class _Db:
        def __init__(self):
            self.added = []

        def add(self, obj):
            self.added.append(obj)

        async def commit(self):
            return None

        async def refresh(self, obj, *a, **k):
            return None

        async def rollback(self):
            return None

        async def get(self, *a, **k):
            return None

        async def execute(self, *a, **k):
            raise RuntimeError("no database here")

    def create(card):
        db = _Db()
        return db, asyncio.run(crud.create_agent_card(db=db, developer_id=7, card_create=schemas.AgentCardCreate(card_data=card)))

    def validate(card):
        return asyncio.run(U.validate_agent_card(schemas.AgentCardValidationRequest(card_data=card)))

    db, out = create(_bad_ccard())                                           # off: stored as given, not read
    assert db.added == [out] and validate(_bad_ccard()).detail is None
    cmode("shadow")
    with caplog.at_level("WARNING"):
        db, out = create(_bad_ccard())
    assert db.added == [out] and "[COMPUTE-SHADOW] create" in caplog.text
    sh = validate(_bad_ccard())
    assert sh.is_valid is True and "energy_per_unit_j" in (sh.detail or "") and "COMPUTE_WORKLOADS_MODE=shadow" in sh.detail
    assert C.gate(_ccard(), where="create") is None
    cmode("on")
    with pytest.raises(ValueError, match="Invalid compute workload extension"):
        create(_bad_ccard())
    on = validate(_bad_ccard())
    assert on.is_valid is False and "Invalid compute workload extension" in (on.detail or "")
    before = _ccard()
    row = SimpleNamespace(id=uuid.uuid4(), card_data=copy.deepcopy(before), name=before["name"], description=before["description"],
                          is_active=True)
    with pytest.raises(ValueError):
        asyncio.run(crud.update_agent_card(db=_Db(), db_card=row,
                                           card_update=schemas.AgentCardUpdate(card_data={"extensions": _bad_ccard()["extensions"]})))
    assert row.card_data == before


def _pull(card_served, row_card):
    import httpx
    from agentvault_registry.background_tasks import agent_card_pullsync as ps
    row = SimpleNamespace(agent_did="did:theprotocol:c-1", card_data=row_card, last_pulled_at=None, last_pulled_etag=None,
                          last_pull_attempt_at=None, last_pull_status=None, pull_failures=0, name="Analog Lab",
                          listed_name=None, listed_description=None, developer_id=None)
    stats = {"candidates": 0, "fetched_200": 0, "fetched_304": 0, "fetched_4xx": 0, "fetched_5xx": 0, "fetched_timeout": 0,
             "skipped_internal": 0, "drift_agents": 0, "drift_field_counts": {}, "errors": 0, "last_pull_per_agent": {}}

    async def go():
        async def no_emit(*a, **k):
            return None
        orig = ps._emit_drift_event
        ps._emit_drift_event = no_emit
        try:
            async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=card_served))) as client:
                await ps.AgentCardPullSync()._pull_one(None, client, row, stats)
        finally:
            ps._emit_drift_event = orig
    asyncio.run(go())
    return row, stats


def test_the_pull_takes_no_card_its_compute_extension_fails_under_on(cmode):
    from agentvault_registry.background_tasks import agent_card_pullsync as ps
    url = "https://agent.probe-fixture.net/api/a2a"   # the pull-sync suite's own fixture host
    card = _ccard()
    card.update(url=url, supportedInterfaces=[{"url": url, "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}])
    stored = ps.canonicalize_card_data(card)
    served = copy.deepcopy(stored)
    served["extensions"][0]["params"]["claims"]["energy_per_unit_j"]["value"] = 0.0004
    cmode("on")
    row, stats = _pull(served, copy.deepcopy(stored))
    assert row.last_pull_status == "compute_refused" and row.pull_failures == 0 and stats.get("refused") == 1
    assert row.card_data == stored and row.last_pulled_at is None
    cmode(None)
    row, _ = _pull(served, copy.deepcopy(stored))
    assert row.last_pull_status == "200" and row.card_data["extensions"][0]["params"]["claims"]["energy_per_unit_j"]["value"] == 0.0004



def test_the_one_card_pull_refuses_the_same_card_under_on_and_keeps_the_stored_one(cmode, monkeypatch):
    """The single-card pull (the first pull after onboarding, an admin's drift accept) asks the same check as the cycle."""
    import contextlib
    import httpx
    from agentvault_registry.background_tasks import agent_card_pullsync as ps
    url = "https://agent.probe-fixture.net/api/a2a"   # the pull-sync suite's own fixture host
    card = _ccard()
    card.update(url=url, supportedInterfaces=[{"url": url, "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}])
    stored = ps.canonicalize_card_data(card)
    served = copy.deepcopy(stored)
    served["extensions"][0]["params"]["claims"]["energy_per_unit_j"]["value"] = 0.0004

    def trigger():
        row = SimpleNamespace(agent_did="did:theprotocol:c-1", card_data=copy.deepcopy(stored), last_pulled_at=None,
                              last_pulled_etag=None, last_pull_attempt_at=None, last_pull_status=None, pull_failures=0,
                              name="Analog Lab", listed_name=None, listed_description=None, developer_id=None)
        commits = []

        class _Db:
            async def execute(self, *_a, **_k):
                return SimpleNamespace(scalar_one_or_none=lambda: row)

            async def commit(self):
                commits.append(1)

        @contextlib.asynccontextmanager
        async def ctx():
            yield _Db()

        async def fetch(_client, _url, _headers):
            return httpx.Response(200, json=served)

        async def no_emit(*_a, **_k):
            return None
        monkeypatch.setattr(ps, "get_db_context", ctx)
        monkeypatch.setattr(ps, "fetch_agent_card", fetch)
        monkeypatch.setattr(ps, "_emit_drift_event", no_emit)
        return asyncio.run(ps.trigger_pull_for_did(row.agent_did)), row, commits

    cmode("on")
    out, row, commits = trigger()
    assert out["status"] == "compute_refused" and "energy_per_unit_j" in out["reason"], out
    assert row.card_data == stored and row.last_pulled_at is None and commits == []
    cmode(None)
    out, row, commits = trigger()
    assert out["status"] == "ok" and commits == [1], out
    assert row.card_data["extensions"][0]["params"]["claims"]["energy_per_unit_j"]["value"] == 0.0004


def test_a_reader_shows_every_self_reported_value_as_a_claim():
    from agentvault_registry.services import compute_agent_card as C
    shown = C.claims(_cext()["params"])
    assert shown == {"energy_per_unit_j": {"value": "0.0004", "basis": "self_reported", "claim": True},
                     "p99_latency_ms": {"value": 40, "basis": "measured", "claim": False, "by": "did:theprotocol:buyer-1"}}
    # a basis with nobody behind it is the provider's own
    odd = {"claims": {"energy_per_unit_j": {"value": "1", "basis": "metered"}}}
    assert C.claims(odd) == {"energy_per_unit_j": {"value": "1", "basis": "self_reported", "claim": True}}
    assert C.claims(None) == {} and C.claims({"claims": {"p99_latency_ms": "40"}}) == {}


def test_the_chapter_says_what_the_opening_route_answers_and_its_example_is_a_test_the_registry_takes(cmode):
    """Chapter 26's subsection on a tolerance test: every refusal it names is one the opening route raises at that status, each refusal
    a poster can meet is named, its example agreement is taken once its digest is a real one, and the reference lists the route."""
    from agentvault_registry.services import acceptance as acc
    from agentvault_registry.services import acceptance_tolerance as tol
    chapter = (_SRC / "static" / "new_registry_frontend" / "src" / "assets" / "docs" / "oracle" / "26_guild.md").read_text(encoding="utf-8")
    sub = chapter.split("\n### A tolerance test\n", 1)[1].split("\n### ", 1)[0]
    named = set(re.findall(r"`(\d{3}) ([a-z_]+)`", sub))
    raised = set(re.findall(r'AcceptanceRefusal\((\d{3}), "([a-z_]+)"', pathlib.Path(tol.__file__).read_text(encoding="utf-8")))
    assert named == raised, (sorted(named - raised), sorted(raised - named))
    (example,) = [json.loads(b) for lg, b in re.findall(r"^```([a-z]*)\n(.*?)^```", sub, re.S | re.M) if lg == "json"]
    assert example["params"]["opening_digest"] == "sha256:..."
    example["params"]["opening_digest"] = nt.digest_of({"checked": [{"index": 0, "reference": ["1.000"]}], "salt": "ab" * 16})
    cmode("on")
    assert acc.check_agreement(example) == []
    kinds = chapter.split("**The kinds.**", 1)[1].split("\n", 1)[0]
    assert "`tolerance`" not in kinds.split("open today", 1)[0], "open today names the kinds every registry with agreed tests opens"
    assert "opens `tolerance` too" in kinds and "`COMPUTE_WORKLOADS_MODE` `shadow` or `on`, off unless set" in kinds
    ops = chapter.split("\n## Operations: Running a Guild\n", 1)[1]
    assert re.search(r"^\| `COMPUTE_WORKLOADS_MODE` \| `off` \|", ops, re.M), "the operator's table names the switch"
    assert "| `POST /acceptance/openings` | agent |" in chapter.split("\n## Endpoint Reference\n", 1)[1]

