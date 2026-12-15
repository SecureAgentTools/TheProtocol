"""85-WK (2026-12-11): a frame's worker counts at standup, and the memory they cost.

ANALYSIS_2026-11-29_FRAME_WORKERS.md section 5. The standup driver takes the TEG's and the event store's worker counts
(`--teg-workers` 1-8, `--event-store-workers` 1-4) beside the registry's (`--registry-workers` 1-16), and reads the host's
memory before it writes anything: it prints what the counts are estimated to cost either way, and refuses above 75 % of
what the host (or its cgroup) has available, naming the sizes that would fit.

This file is the part that needs no AgentVault checkout and no host: the flags, the bounds, the estimate and the guard, the
two memory readers on fake files, the context the driver builds (a stub provisioner), and where the guard sits in main().
The rendered stack (a real provisioner at the pin) is test_worker_counts_render_85wk.py.
"""
import importlib.util
import pathlib
import types

import pytest

HERE = pathlib.Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("standup_driver_worker_counts", HERE.parent / "standup_driver.py")
drv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(drv)

BASE_ARGV = ["--name", "juice", "--frame-label", "Juice", "--trust-domain", "juice.theprotocol.cloud",
             "--public-url", "https://juice.theprotocol.cloud", "--es-public-url", "https://juice-es.theprotocol.cloud",
             "--ticker", "JUC", "--registry-image", "agentvault2-registry-a:v0356",
             "--teg-image", "agentvault2-teg-layer:v0351"]


def parse(*extra):
    return drv.build_parser().parse_args(BASE_ARGV + list(extra))


# ── the flags and their bounds ────────────────────────────────────────────────────────────────────────────────────────

def test_the_three_flags_default_to_the_provisioners_default():
    args = parse()
    assert (args.registry_workers, args.teg_workers, args.event_store_workers) == (0, 0, 0)
    assert drv.worker_bounds_refusals(args) == []


def test_the_three_flags_parse():
    args = parse("--registry-workers", "1", "--teg-workers", "2", "--event-store-workers", "3")
    assert (args.registry_workers, args.teg_workers, args.event_store_workers) == (1, 2, 3)
    assert drv.worker_bounds_refusals(args) == [] and drv.validate_args(args) == []


@pytest.mark.parametrize("flag, ok, bad, high", [
    ("--registry-workers", ("1", "16"), ("17", "-1", "64"), 16),
    ("--teg-workers", ("1", "8"), ("9", "-1", "99"), 8),
    ("--event-store-workers", ("1", "4"), ("5", "-1", "16"), 4),
])
def test_each_count_is_held_to_its_own_bounds(flag, ok, bad, high):
    for good in ok:
        assert drv.validate_args(parse(flag, good)) == []
    for value in bad:
        refusals = drv.validate_args(parse(flag, value))
        assert any(flag in r and f"1 to {high}" in r for r in refusals), (flag, value, refusals)


def test_zero_is_the_default_for_each_count_and_is_not_refused():
    assert drv.validate_args(parse("--registry-workers", "0", "--teg-workers", "0", "--event-store-workers", "0")) == []


def test_every_count_out_of_bounds_is_refused_not_only_the_first():
    refusals = drv.worker_bounds_refusals(parse("--registry-workers", "17", "--teg-workers", "9", "--event-store-workers", "5"))
    assert len(refusals) == 3


# ── the context the driver builds ─────────────────────────────────────────────────────────────────────────────────────

class _Ctx:
    """The fields of the provisioner's context the driver reads and writes in build_ctx, at the provisioner's defaults."""
    def __init__(self, **kw):
        self.workers_reg, self.workers_teg, self.workers_es = 4, 4, 2
        self.__dict__.update(kw)

    def finalize_derivations(self):
        pass


def _stub_provisioner(ctx_class=_Ctx):
    return types.SimpleNamespace(FrameTestContext=ctx_class, HOST_REACH_CONFIRMATION_PHRASE="x")


@pytest.fixture(autouse=True)
def _quiet(monkeypatch, tmp_path):
    monkeypatch.setattr(drv, "KIT_LATEST", str(tmp_path / "no-latest.json"))   # the host's published kit is not this test's
    monkeypatch.setattr(drv, "LOG_TO_STDERR", False)
    monkeypatch.setattr(drv, "PROGRESS", None)
    monkeypatch.delenv("FRAME_MAIL_SERVER", raising=False)


def _ctx(*extra, ctx_class=_Ctx):
    return drv.build_ctx(parse(*extra), 1789290319, _stub_provisioner(ctx_class))


def test_control_no_flag_leaves_the_provisioners_defaults_untouched():
    ctx = _ctx()
    assert drv.worker_counts(ctx) == (4, 4, 2)


def test_each_flag_sets_its_own_field_and_no_other():
    assert drv.worker_counts(_ctx("--registry-workers", "1")) == (1, 4, 2)
    assert drv.worker_counts(_ctx("--teg-workers", "1")) == (4, 1, 2)
    assert drv.worker_counts(_ctx("--event-store-workers", "1")) == (4, 4, 1)
    assert drv.worker_counts(_ctx("--registry-workers", "1", "--teg-workers", "1", "--event-store-workers", "1")) == (1, 1, 1)


def test_explicit_defaults_are_the_same_context_as_none():
    a, b = _ctx(), _ctx("--registry-workers", "4", "--teg-workers", "4", "--event-store-workers", "2")
    assert a.__dict__ == b.__dict__


def test_a_provisioner_without_the_field_is_refused_never_silently_ignored():
    class OldCtx:   # a release whose context carries no TEG count: the flag would reach no compose
        def __init__(self, **kw):
            self.workers_reg, self.workers_es = 4, 2
            self.__dict__.update(kw)

        def finalize_derivations(self):
            pass
    with pytest.raises(SystemExit):
        _ctx("--teg-workers", "1", ctx_class=OldCtx)
    assert drv.worker_counts(types.SimpleNamespace(workers_reg=1, workers_teg=1, workers_es=1)) == (1, 1, 1)


# ── the estimate and the guard ────────────────────────────────────────────────────────────────────────────────────────

def test_the_estimate_is_the_analysis_formula():
    # section 5: the fixed part 1.6 GiB + registry x 0.55 + TEG x 0.15 + event store x 0.25
    assert drv.worker_estimate_gib(4, 4, 2) == 4.9
    assert drv.worker_estimate_gib(1, 1, 1) == 2.55
    assert drv.worker_estimate_gib(8, 4, 2) == 7.1
    assert drv.worker_estimate_gib(2, 2, 1) == 3.25


def test_the_analysis_example_one_one_one_fits_a_host_with_3_4_gib_and_two_two_one_does_not():
    refusals, report = drv.worker_guard(2, 2, 1, 3.4)
    assert len(refusals) == 1 and "1 / 1 / 1 fits, 2 / 2 / 1 does not" in refusals[0]
    assert report["fits"] is False and report["estimate_gib"] == 3.25
    refusals, report = drv.worker_guard(1, 1, 1, 3.4)
    assert refusals == [] and report["fits"] is True


def test_the_refusal_names_the_counts_the_estimate_the_host_and_the_flags():
    refusals, _ = drv.worker_guard(4, 4, 2, 5.0)
    sentence = refusals[0]
    for part in ("4 / 4 / 2", "4.9 GiB", "5.0 GiB", "75 %", "3.75 GiB", "1 / 1 / 1 fits", "2 / 2 / 1 fits", "4 / 4 / 2 does not",
                 "--registry-workers", "--teg-workers", "--event-store-workers"):
        assert part in sentence, (part, sentence)


def test_the_report_is_given_whether_the_counts_fit_or_not():
    for avail in (64.0, 2.0):
        _, report = drv.worker_guard(4, 4, 2, avail)
        assert report["workers"] == {"registry": 4, "teg": 4, "event_store": 2}
        assert report["estimate_gib"] == 4.9 and report["available_gib"] == avail and report["share"] == 0.75
        assert report["budget_gib"] == round(avail * 0.75, 2) and "available_from" in report


def test_the_line_is_exactly_seventy_five_percent():
    # 4.9 GiB needs 6.533 GiB available: the estimate equal to the budget fits, a hair under does not
    assert drv.worker_guard(4, 4, 2, 4.9 / 0.75)[0] == []
    assert drv.worker_guard(4, 4, 2, 4.9 / 0.75 - 0.05)[0] != []


def test_a_host_too_small_for_even_one_one_one_says_so():
    refusals, _ = drv.worker_guard(1, 1, 1, 2.0)
    assert len(refusals) == 1 and "not even 1 / 1 / 1 fits" in refusals[0]


def test_the_standing_size_is_refused_on_a_small_host_and_allowed_on_this_one():
    assert drv.worker_guard(4, 4, 2, 64.0)[0] == []
    assert drv.worker_guard(8, 4, 2, 64.0)[0] == []
    assert drv.worker_guard(4, 4, 2, 6.0)[0] != []


# ── the host's memory, read ───────────────────────────────────────────────────────────────────────────────────────────

def _meminfo(tmp_path, avail_gib, total_gib=128):
    p = tmp_path / "meminfo"
    p.write_text(f"MemTotal: {int(total_gib * 1024 * 1024)} kB\nMemFree: 1 kB\nMemAvailable: {int(avail_gib * 1024 * 1024)} kB\n")
    return str(p)


def _cgroup_v2(root, limit, current, inactive=0):
    root.mkdir(exist_ok=True)
    (root / "memory.max").write_text(f"{limit}\n")
    (root / "memory.current").write_text(f"{current}\n")
    (root / "memory.stat").write_text(f"anon 1\ninactive_file {inactive}\nactive_file 5\n")


GIB = 1024 ** 3


def test_with_no_cgroup_the_host_says_what_is_available(tmp_path):
    avail, source = drv.host_memory_gib(_meminfo(tmp_path, 40), str(tmp_path / "no-cgroup"))
    assert (round(avail, 2), source) == (40.0, "MemAvailable")


def test_a_cgroup_limit_below_the_hosts_room_is_what_counts(tmp_path):
    _cgroup_v2(tmp_path / "cg", 8 * GIB, 2 * GIB)
    avail, source = drv.host_memory_gib(_meminfo(tmp_path, 40), str(tmp_path / "cg"))
    assert (round(avail, 2), source) == (6.0, "the cgroup limit")


def test_the_inactive_file_cache_does_not_count_against_a_cgroup(tmp_path):
    _cgroup_v2(tmp_path / "cg", 8 * GIB, 5 * GIB, inactive=3 * GIB)
    assert round(drv.cgroup_available_gib(str(tmp_path / "cg")), 2) == 6.0


def test_no_limit_is_no_limit(tmp_path):
    cg = tmp_path / "cg"
    _cgroup_v2(cg, "max", 2 * GIB)
    assert drv.cgroup_available_gib(str(cg)) is None
    avail, source = drv.host_memory_gib(_meminfo(tmp_path, 40), str(cg))
    assert source == "MemAvailable" and round(avail, 2) == 40.0


def test_a_limit_above_the_hosts_own_memory_leaves_the_hosts_figure(tmp_path):
    _cgroup_v2(tmp_path / "cg", 512 * GIB, 2 * GIB)
    avail, source = drv.host_memory_gib(_meminfo(tmp_path, 40, total_gib=128), str(tmp_path / "cg"))
    assert (round(avail, 2), source) == (40.0, "MemAvailable")


def test_a_cgroup_limit_above_what_the_host_has_available_leaves_the_host_figure(tmp_path):
    _cgroup_v2(tmp_path / "cg", 100 * GIB, 1 * GIB)
    avail, source = drv.host_memory_gib(_meminfo(tmp_path, 40), str(tmp_path / "cg"))
    assert (round(avail, 2), source) == (40.0, "MemAvailable")


def test_cgroup_v1_is_read_too(tmp_path):
    cg = tmp_path / "cg" / "memory"
    cg.mkdir(parents=True)
    (cg / "memory.limit_in_bytes").write_text(f"{6 * GIB}\n")
    (cg / "memory.usage_in_bytes").write_text(f"{GIB}\n")
    (cg / "memory.stat").write_text("total_inactive_file 0\n")
    assert round(drv.cgroup_available_gib(str(tmp_path / "cg")), 2) == 5.0


def test_a_cgroup_already_over_its_limit_has_nothing_available(tmp_path):
    _cgroup_v2(tmp_path / "cg", 2 * GIB, 3 * GIB)
    assert drv.cgroup_available_gib(str(tmp_path / "cg")) == 0.0


def test_the_check_applies_the_guard_to_the_counts_the_context_renders(monkeypatch):
    monkeypatch.setattr(drv, "host_memory_gib", lambda *a, **kw: (3.4, "MemAvailable"))
    refusals, report = drv.worker_memory_check(_Ctx(workers_reg=2, workers_teg=2, workers_es=1))
    assert refusals and report["workers"] == {"registry": 2, "teg": 2, "event_store": 1}
    refusals, report = drv.worker_memory_check(_Ctx(workers_reg=1, workers_teg=1, workers_es=1))
    assert refusals == [] and report["fits"] is True


# ── where the guard sits ──────────────────────────────────────────────────────────────────────────────────────────────

def _main_source():
    return pathlib.Path(drv.__file__).read_text().split("def main():", 1)[1]


def test_the_run_checks_the_memory_before_it_pulls_an_image_or_writes_a_file():
    src = _main_source()
    ctx_at = src.index("ctx = build_ctx(args, ts, prov)")
    guard_at = src.index("worker_gate(ctx)")
    pull_at = src.index("pull_missing(list(frame_images(ctx).values()))")
    certs_at = src.index("prov.generate_spire_x509pop_certs(ctx)")
    assert ctx_at < guard_at < pull_at < certs_at


def test_the_gate_prints_the_estimate_either_way_and_stops_on_a_refusal(monkeypatch, capsys):
    lines = []
    monkeypatch.setattr(drv, "log", lines.append)
    monkeypatch.setattr(drv, "host_memory_gib", lambda *a, **kw: (64.0, "MemAvailable"))
    drv.worker_gate(_Ctx())                                   # fits: one line, no stop
    assert len(lines) == 1 and "an estimated 4.9 GiB" in lines[0] and "64.0 GiB available (MemAvailable)" in lines[0]
    lines.clear()
    monkeypatch.setattr(drv, "host_memory_gib", lambda *a, **kw: (3.4, "the cgroup limit"))
    died = []
    monkeypatch.setattr(drv, "die", lambda sentence, *a, **kw: died.append(sentence))
    drv.worker_gate(_Ctx(workers_reg=2, workers_teg=2, workers_es=1))   # does not fit: the line, and a stop with the sentence
    assert len(lines) == 1 and "an estimated 3.25 GiB" in lines[0] and "(the cgroup limit)" in lines[0]
    assert len(died) == 1 and "1 / 1 / 1 fits, 2 / 2 / 1 does not" in died[0]


def test_a_resume_does_not_ask_the_memory_of_a_frame_that_already_runs():
    src = _main_source()
    resume = src.split("if getattr(args, \"resume_stack_dir\", None):", 1)[1].split("_pre(\"preflight\")", 1)[0]
    assert "worker_memory_check" not in resume


def test_the_plan_reports_the_workers_and_refuses_on_the_guard():
    src = pathlib.Path(drv.__file__).read_text().split("def plan(args):", 1)[1].split("def _pre(", 1)[0]
    assert "worker_memory_check(ctx)" in src and 'derived["workers"]' in src and "refusals += _w_refusals" in src
