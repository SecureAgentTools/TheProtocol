"""V0674 74-DS (order gwo_37b28969551356bedaa9f449): getDockerStats costs ONE wait for the whole host, never one per container.

Found by V0673's pair proof: system_observability/docker_stats_lists_containers took 30.8 s against its 15 s budget beside the
console proof, and 11.9 s alone on V0672. Measured on this box (load 22, a frame's 25 containers): the Engine API's
`stats?stream=false` makes the daemon take TWO readings about a second apart for each container, so a 16-thread pool read 25
containers in 6.6 s (3.4 s with all 25 at once); the one-shot form answers in 0.02 s for all 25, and listing all 314 running
containers takes 0.03 s. The cost was never the container count: it was the daemon's wait, paid once per round of 16.

The route now reads every container once (one-shot), waits ONCE, and reads every container again: the CPU percentage is the same
arithmetic over the two readings (the first stands in for precpu_stats), the memory, network and disk numbers are the second
reading's, the answer has the same shape and units. The call counts below are the contract: two one-shot reads per container and
one wait, whether the host holds 1, 40 or 482 containers.
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from agentvault_registry.routers import admin_health as ah  # noqa: E402
from agentvault_registry.services import host_observe as ho  # noqa: E402


def _reading(total, system, mem=50 * 1024 * 1024):
    """What the daemon answers to a ONE-SHOT read: the counters so far, and no precpu_stats (it has no earlier reading)."""
    return {
        "cpu_stats": {"cpu_usage": {"total_usage": total, "percpu_usage": [1, 1]}, "system_cpu_usage": system},
        "precpu_stats": {},
        "memory_stats": {"usage": mem, "limit": 100 * 1024 * 1024},
        "networks": {"eth0": {"rx_bytes": 10, "tx_bytes": 20}},
        "blkio_stats": {"io_service_bytes_recursive": [{"op": "Read", "value": 7}, {"op": "Write", "value": 9}]},
    }


class _Fake:
    """A docker-py container: records how it was asked, answers a growing counter like a live cgroup."""

    def __init__(self, name, fail_on=None):
        self.name, self.short_id, self.status = name, name[:10].ljust(10, "0"), "running"
        self.attrs = {"Names": ["/" + name]}
        self.calls = []
        self._fail_on = fail_on

    def stats(self, stream=False, one_shot=False):
        self.calls.append({"stream": stream, "one_shot": one_shot})
        n = len(self.calls)
        if self._fail_on == n:
            raise RuntimeError(f"No such container: {self.name}")
        # the counters of the first reading (100 of 1000) and of the second (200 of 2000)
        return _reading(100 * n, 1000 * n)


def _daemon(monkeypatch, containers):
    fake = types.ModuleType("docker")
    fake.from_env = lambda: types.SimpleNamespace(containers=types.SimpleNamespace(list=lambda **kw: list(containers)))
    monkeypatch.setattr(ah, "docker", fake, raising=False)
    monkeypatch.delenv(ho.OBSERVE_VIA_ENV, raising=False)


@pytest.fixture
def waits(monkeypatch):
    """Every wait the collector asks for, in order; none really sleeps."""
    seen = []
    monkeypatch.setattr(ah, "_sleep", seen.append)
    return seen


@pytest.mark.parametrize("n", [1, 40, 482])
def test_each_container_is_read_twice_one_shot_and_the_host_waits_once(monkeypatch, waits, n):
    boxes = [_Fake(f"agentvault-svc-{i}") for i in range(n)]
    _daemon(monkeypatch, boxes)
    out = ah._collect_docker_stats_sync()
    assert out["container_count"] == n
    for b in boxes:
        assert b.calls == [{"stream": False, "one_shot": True}] * 2, (b.name, b.calls)
    assert waits == [ah.STATS_SAMPLE_GAP_SEC], waits


def test_the_wait_is_about_a_second_the_gap_the_daemon_itself_takes(monkeypatch, waits):
    assert 0.5 <= ah.STATS_SAMPLE_GAP_SEC <= 2.0


def test_the_answer_is_the_old_arithmetic_over_the_two_readings(monkeypatch, waits):
    _daemon(monkeypatch, [_Fake("agentvault-registry-a")])
    got = ah._collect_docker_stats_sync()["containers"]["agentvault-registry-a"]
    # the same numbers the per-container function computes from one stream=false document carrying both readings
    both = _reading(200, 2000)
    both["precpu_stats"] = _reading(100, 1000)["cpu_stats"]
    sdk_like = types.SimpleNamespace(name="agentvault-registry-a", short_id="agentvault", status="running",
                                     stats=lambda stream=False: both)
    assert got == ah._stats_for_one_container(sdk_like)[1]
    assert got["cpu"] == {"percentage": 20.0, "cores": 2}
    assert got["memory"]["usage_mb"] == 50.0 and got["network"]["rx_bytes"] == 10 and got["disk"]["write_bytes"] == 9


def test_a_container_that_vanishes_between_the_readings_costs_its_own_row_only(monkeypatch, waits):
    kept, gone = _Fake("agentvault-kept"), _Fake("agentvault-gone", fail_on=2)
    _daemon(monkeypatch, [kept, gone])
    out = ah._collect_docker_stats_sync()
    assert set(out["containers"]) == {"agentvault-kept"} and out["container_count"] == 1


def test_a_container_that_fails_its_first_reading_is_skipped_and_the_second_pass_leaves_it_out(monkeypatch, waits):
    bad = _Fake("agentvault-bad", fail_on=1)
    _daemon(monkeypatch, [bad, _Fake("agentvault-ok")])
    out = ah._collect_docker_stats_sync()
    assert set(out["containers"]) == {"agentvault-ok"}


def test_no_container_means_no_wait(monkeypatch, waits):
    _daemon(monkeypatch, [])
    out = ah._collect_docker_stats_sync()
    assert out["containers"] == {} and out["container_count"] == 0 and waits == []


def test_the_runner_route_asks_the_runner_and_never_waits_here(monkeypatch, waits):
    """A template frame reads through the frame runner, which samples for itself (stack: tools/frame-runner)."""
    monkeypatch.setenv(ho.OBSERVE_VIA_ENV, "runner")
    both = _reading(200, 2000)
    both["precpu_stats"] = _reading(100, 1000)["cpu_stats"]
    monkeypatch.setattr(ho, "stats", lambda *a, **k: {"containers": [
        {"id": "a" * 12, "name": "sbx-registry", "state": "running", "stats": both}]})
    out = ah._collect_docker_stats_sync()
    assert set(out["containers"]) == {"sbx-registry"} and waits == []


def test_the_collector_no_longer_asks_the_daemon_for_a_two_reading_sample_per_container():
    src = Path(ah.__file__).read_text(encoding="utf-8")
    body = src[src.index("def _collect_docker_stats_sync"):src.index('@router.get("/docker-stats"')]
    assert ".stats(stream=False)" not in body and "_read_twice(candidates)" in body, "the socket route samples the whole host at once"
