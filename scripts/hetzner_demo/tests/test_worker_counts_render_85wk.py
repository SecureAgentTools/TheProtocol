"""85-WK (2026-12-11): the worker counts, rendered by the real provisioner at the AgentVault commit this tree pins, and
reported by the real plan.

  - a standup that names no count renders BYTE FOR BYTE what it always rendered: the same files as one that names today's
    4 / 4 / 2, and the three counts are the only thing that moves the render (a 1 / 1 / 1 frame differs from the default
    in the worker lines and the registry's pool lines and in nothing else);
  - the three counts reach the commands the compose runs, and the registry's pool follows its workers (finding A: the
    pool is in the template since V0680);
  - the plan reports the estimate either way, refuses what the host cannot carry, and still writes nothing.
These read the provisioner from the pin (as test_registry_workers.py does): a tree without the pin's objects skips them.
"""
import difflib
import hashlib
import json
import os
import pathlib
import re
import secrets

import pytest

import test_standup_plan as plan_tests
from _pinned_source import registry_source

drv = plan_tests.drv
BASE_ARGV = plan_tests.BASE_ARGV[:-1]   # without --plan


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    registry_source("services/frame_test_provisioner.py")   # skips a tree that does not carry the pin
    monkeypatch.setattr(drv, "KIT_LATEST", str(tmp_path / "no-latest.json"))
    monkeypatch.setattr(drv, "LOG_TO_STDERR", False)
    monkeypatch.setattr(drv, "PORTS", dict(drv.PORTS))
    monkeypatch.setattr(drv, "PROGRESS", None)
    for name in drv.frame_ports.ENV_NAMES.values():
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("FRAME_MAIL_SERVER", raising=False)
    for name in ("FRAME_TEST_WORKERS_REG", "FRAME_TEST_WORKERS_TEG", "FRAME_TEST_WORKERS_ES"):
        monkeypatch.delenv(name, raising=False)


class _Secrets:
    """The provisioner draws its passwords and keys from `secrets`; two renders can only be compared byte for byte when both
    draw the same ones, so each render replays the same sequence."""

    def __init__(self):
        self.n = 0

    def _next(self, kind):
        self.n += 1
        return hashlib.sha256(f"{kind}-{self.n}".encode()).digest()

    def install(self, monkeypatch):
        monkeypatch.setattr(secrets, "token_bytes", lambda n=32: self._next("b")[:n])
        monkeypatch.setattr(secrets, "token_hex", lambda n=32: self._next("h").hex()[:2 * n])
        monkeypatch.setattr(secrets, "token_urlsafe", lambda n=32: self._next("u").hex()[:n])


@pytest.fixture
def replay(monkeypatch):
    fake = _Secrets()
    fake.install(monkeypatch)
    return fake


def render(tmp_path, tag, *extra, replay=None):
    """The stack files a standup with these flags writes, as {file name: text}."""
    if replay is not None:
        replay.n = 0
    args = drv.build_parser().parse_args(BASE_ARGV + list(extra))
    assert drv.validate_args(args) == []
    prov = drv.load_provisioner()
    ctx = drv.build_ctx(args, 1789290319, prov)
    out = tmp_path / tag
    out.mkdir()
    ctx.stack_dir_host = ctx.stack_dir_container = str(out)
    ok, detail = prov.write_stack_files(ctx)
    assert ok, detail
    files = {}
    for p in sorted(out.rglob("*")):
        if p.is_file():
            files[str(p.relative_to(out))] = p.read_bytes().decode("utf-8", "replace").replace(str(out), "<stack>")
    return files, prov, ctx


def test_a_standup_that_names_no_count_renders_byte_for_byte_what_four_four_two_renders(tmp_path, replay):
    none, prov, _ = render(tmp_path, "none", replay=replay)
    explicit, _, _ = render(tmp_path, "explicit", "--registry-workers", str(prov.DEFAULT_WORKERS_REG),
                            "--teg-workers", str(prov.DEFAULT_WORKERS_TEG), "--event-store-workers", str(prov.DEFAULT_WORKERS_ES), replay=replay)
    assert (prov.DEFAULT_WORKERS_REG, prov.DEFAULT_WORKERS_TEG, prov.DEFAULT_WORKERS_ES) == (4, 4, 2)
    assert none.keys() == explicit.keys() and none, "the same files"
    assert none == explicit, "the default is exactly what naming the default renders"


def test_the_counts_are_the_only_thing_that_moves_the_render(tmp_path, replay):
    base, _, _ = render(tmp_path, "base", replay=replay)
    small, _, ctx = render(tmp_path, "small", "--registry-workers", "1", "--teg-workers", "1", "--event-store-workers", "1", replay=replay)
    assert drv.worker_counts(ctx) == (1, 1, 1)
    assert base.keys() == small.keys()
    moved = []
    for name in base:
        if base[name] != small[name]:
            for line in difflib.unified_diff(base[name].splitlines(), small[name].splitlines(), lineterm="", n=0):
                if line[:1] in "+-" and line[:3] not in ("+++", "---"):
                    moved.append((name, line))
    assert moved, "the counts reached no file"
    allowed = re.compile(r"workers|WORKERS|DB_POOL_SIZE|DB_MAX_OVERFLOW", re.I)
    stray = [m for m in moved if not allowed.search(m[1])]
    assert stray == [], f"lines that moved and are not a worker or a pool line: {stray[:5]}"


def test_the_three_counts_reach_the_commands_the_compose_runs(tmp_path, replay):
    files, _, _ = render(tmp_path, "one", "--registry-workers", "1", "--teg-workers", "2", "--event-store-workers", "3", replay=replay)
    compose = files["docker-compose.frame-test.yml"]
    assert re.search(r"gunicorn[^\n]*--workers 1\b", compose), "the registry's command"
    assert re.search(r"teg\.sock --workers 2\b", compose), "the TEG's command"
    assert re.search(r"event-store\.sock --workers 3\b", compose), "the event store's command"
    assert re.search(r"^FT_ES_UVICORN_WORKERS=3$", files[".env.frame-test"], re.M)


def test_the_registrys_pool_follows_its_workers(tmp_path, replay):
    def pool(files):
        env = files[".env.frame-test"]
        return tuple(int(re.search(rf"^{k}=(\d+)$", env, re.M).group(1)) for k in ("FT_REG_DB_POOL_SIZE", "FT_REG_DB_MAX_OVERFLOW"))
    four, prov, _ = render(tmp_path, "four", replay=replay)
    one, _, _ = render(tmp_path, "one", "--registry-workers", "1", replay=replay)
    assert pool(four) == prov.registry_pool(4) and pool(one) == prov.registry_pool(1)
    assert pool(one)[0] + pool(one)[1] <= 100, "one worker's pool stays under Postgres' max_connections"
    assert 4 * sum(pool(four)) <= 100


# ── the plan ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_plan_reports_what_the_counts_cost_whether_they_fit_or_not(monkeypatch, capsys):
    code, doc, _, fake = plan_tests._plan(plan_tests.BASE_ARGV, monkeypatch, capsys)
    assert code == 0, doc["refusals"]
    w = doc["derived"]["workers"]
    assert w["workers"] == {"registry": 4, "teg": 4, "event_store": 2} and w["estimate_gib"] == 4.9 and w["fits"] is True
    assert w["available_gib"] == 64.0 and w["available_from"] == "MemAvailable"
    assert fake.writes == [] and fake.mutating_commands() == []


def test_the_plan_names_the_counts_a_small_host_would_carry(monkeypatch, capsys):
    monkeypatch.setattr(drv, "host_memory_gib", lambda *a, **kw: (3.4, "MemAvailable"))
    code, doc, _, fake = plan_tests._plan(plan_tests.BASE_ARGV + ["--registry-workers", "2", "--teg-workers", "2",
                                                                  "--event-store-workers", "1"], monkeypatch, capsys)
    assert code == 2 and doc["ok"] is False
    assert any("1 / 1 / 1 fits, 2 / 2 / 1 does not" in r for r in doc["refusals"]), doc["refusals"]
    assert doc["derived"]["workers"]["fits"] is False and fake.writes == []
    code, doc, _, _ = plan_tests._plan(plan_tests.BASE_ARGV + ["--registry-workers", "1", "--teg-workers", "1",
                                                               "--event-store-workers", "1"], monkeypatch, capsys)
    assert code == 0 and doc["derived"]["workers"]["fits"] is True, doc["refusals"]


def test_the_plan_refuses_an_out_of_bounds_count_beside_its_other_refusals(monkeypatch, capsys):
    code, doc, _, _ = plan_tests._plan(plan_tests.BASE_ARGV + ["--teg-workers", "9"], monkeypatch, capsys)
    assert code == 2 and any("--teg-workers 9" in r and "1 to 8" in r for r in doc["refusals"])
