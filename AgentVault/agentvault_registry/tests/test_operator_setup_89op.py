"""89-OP: an operator's set-up refuses early, says what it left behind, and runs under a lock that ends by itself.

No database here; the routes are driven on a real Postgres in test_operator_setup_89op_db.py.
"""
from __future__ import annotations

import asyncio
import os
import tarfile
import tempfile
import time

import pytest

from agentvault_registry.services import cloud_provisioner, cloud_setup
from tests.test_operator_host_work_phases import _bundle_with_the_real_template, _load, _stack_spec, _stub_docker


def _frame():
    root = tempfile.mkdtemp()
    frame_dir = os.path.join(root, "lantern-1789542771")
    bundles = os.path.join(frame_dir, "operator-bundles")
    os.makedirs(bundles)
    return root, frame_dir, bundles


def _small_bundle(bundles, name="tartu.tar.gz"):
    note = os.path.join(tempfile.mkdtemp(), "note.txt")
    with open(note, "w") as fh:
        fh.write("a bundle")
    with tarfile.open(os.path.join(bundles, name), "w:gz") as tar:
        tar.add(note, arcname="note.txt")


def _run_main(mod, monkeypatch, tmp_path, steps):
    monkeypatch.setenv("OPERATOR_SPEC", str(tmp_path / "spec.json"))
    monkeypatch.setenv("OPERATOR_RESULT", str(tmp_path / "result.json"))
    monkeypatch.setattr(mod, "read_spec", lambda path: {})
    monkeypatch.setattr(mod, "do_host_work", steps)
    return mod.main()


# ── 1: a failure says what exists ────────────────────────────────────────
def test_a_refusal_after_a_write_is_a_failure_that_names_it(monkeypatch, tmp_path, capsys):
    mod = _load()

    def steps(spec):
        mod._side_effect("stack dir /srv/cloud-op-tartu")
        raise mod.HostWorkRefused("a step refused late")

    assert _run_main(mod, monkeypatch, tmp_path, steps) == 4, "3 would be recorded as 'nothing was done'"
    assert "ALREADY WRITTEN: stack dir /srv/cloud-op-tartu" in capsys.readouterr().err


def test_a_refusal_before_any_write_stays_a_refusal(monkeypatch, tmp_path, capsys):
    mod = _load()

    def steps(spec):
        raise mod.HostWorkRefused("nothing was done")

    assert _run_main(mod, monkeypatch, tmp_path, steps) == 3
    assert "ALREADY WRITTEN" not in capsys.readouterr().err


@pytest.mark.parametrize("change", [
    {"parent_peer": {"name": "Washington (demo), frame", "base_url": "https://x", "admin_contact_email": "a@b.example",
                     "trust_domain": "x.example"}},
    {"identity_stamps": {"display_name": "Washington (demo)"}},
    {"docker_username": ""},
    {"operator_secrets": {"AUDITOR_RO_PASSWORD": "a'b"}},
])
def test_a_value_that_cannot_be_used_is_refused_before_anything_is_written(monkeypatch, change):
    mod = _load()
    _stub_docker(mod, monkeypatch)
    root, frame_dir, bundles = _frame()
    _small_bundle(bundles)
    spec = _stack_spec(root, frame_dir)
    if "operator_secrets" in change:
        change = {"operator_secrets": dict(spec["operator_secrets"], **change["operator_secrets"])}
    spec.update(change)
    with pytest.raises(mod.HostWorkRefused):
        mod.do_host_work(spec)
    assert not os.path.exists(os.path.join(root, "cloud-op-tartu")), "something was written before the refusal"
    assert mod._SIDE_EFFECTS == []


def test_the_containers_count_as_written_from_the_moment_compose_up_runs(monkeypatch):
    mod = _load()
    _stub_docker(mod, monkeypatch)
    root, frame_dir, bundles = _frame()
    _bundle_with_the_real_template(bundles)
    real = mod._run

    def failing(argv, what, notes, **kw):
        if what == "compose up":
            raise mod._failure_class()("compose up failed")
        return real(argv, what, notes, **kw)

    monkeypatch.setattr(mod, "_run", failing)
    with pytest.raises(mod.HostWorkFailed):
        mod.do_host_work(_stack_spec(root, frame_dir))
    assert any("containers of cloud-op-tartu" in what for what in mod._SIDE_EFFECTS), mod._SIDE_EFFECTS


# ── 1: the same values, checked by the registry before it sets anything up ──
class _NoDatabase:
    def __getattr__(self, name):
        raise AssertionError(f"the database was used ({name}) before the values were checked")


@pytest.mark.parametrize("setting,value", [("BILATERAL_PEER_NAME", "Washington (demo), frame"),
                                           ("REGISTRY_A_PUBLIC_URL", "https://x/'; --")])
def test_the_registry_refuses_its_own_unusable_values_first(monkeypatch, setting, value):
    monkeypatch.delenv("OPERATOR_SWITCH_PROFILE", raising=False)
    monkeypatch.setattr(cloud_provisioner, setting, value)
    with pytest.raises(cloud_provisioner.ParentValuesUnusable) as refused:
        asyncio.run(cloud_provisioner.provision_cloud_operator("tartu", None, _NoDatabase()))
    assert "nothing was set up" in str(refused.value) and value not in str(refused.value)


# ── 2: one set-up or teardown of a stack at a time, and the mark ends by itself ──
@pytest.fixture
def no_redis(monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setattr(cloud_setup, "_local", {})


def test_a_second_holder_is_refused_and_the_first_releases(no_redis):
    async def go():
        async with cloud_setup.stack_busy("tartu", cloud_setup.SETUP):
            assert await cloud_setup.running_kind("tartu") == cloud_setup.SETUP
            with pytest.raises(cloud_setup.StackBusy) as busy:
                async with cloud_setup.stack_busy("tartu", cloud_setup.TEARDOWN):
                    pass
            assert busy.value.kind == cloud_setup.SETUP
            async with cloud_setup.stack_busy("other", cloud_setup.SETUP):
                pass
        assert await cloud_setup.running_kind("tartu") is None

    asyncio.run(go())


def test_the_mark_of_a_holder_that_died_lapses(no_redis):
    async def go():
        cloud_setup._local["tartu"] = ("setup:dead", time.monotonic() - 1)     # its worker stopped renewing
        assert await cloud_setup.running_kind("tartu") is None
        async with cloud_setup.stack_busy("tartu", cloud_setup.SETUP):
            pass

    asyncio.run(go())


class _Redis:
    def __init__(self):
        self.held, self.calls = {}, []

    async def set(self, key, value, nx=False, ex=None):
        self.calls.append(("set", key, nx, ex))
        if nx and key in self.held:
            return None
        self.held[key] = value
        return True

    async def get(self, key):
        return self.held.get(key)

    async def expire(self, key, ttl):
        self.calls.append(("expire", key, ttl))

    async def delete(self, key):
        self.held.pop(key, None)


def test_with_redis_the_key_carries_an_end_time_and_is_renewed(monkeypatch):
    redis = _Redis()

    async def client():
        return redis

    monkeypatch.setenv("REDIS_URL", "redis://somewhere:6379/0")
    monkeypatch.setattr(cloud_setup, "get_redis", client)
    monkeypatch.setattr(cloud_setup, "RENEW_SECONDS", 0.01)

    async def go():
        async with cloud_setup.stack_busy("tartu", cloud_setup.SETUP):
            await asyncio.sleep(0.05)
        assert redis.held == {}

    asyncio.run(go())
    assert redis.calls[0] == ("set", "cloud:operator:busy:tartu", True, cloud_setup.TTL_SECONDS)
    assert ("expire", "cloud:operator:busy:tartu", cloud_setup.TTL_SECONDS) in redis.calls


def test_a_redis_that_does_not_answer_starts_nothing(monkeypatch):
    async def client():
        return None

    monkeypatch.setenv("REDIS_URL", "redis://somewhere:6379/0")
    monkeypatch.setattr(cloud_setup, "get_redis", client)

    async def go():
        with pytest.raises(cloud_setup.BusyUnknown):
            async with cloud_setup.stack_busy("tartu", cloud_setup.SETUP):
                pass

    asyncio.run(go())
    assert cloud_setup.refusal(cloud_setup.BusyUnknown()).status_code == 503


def test_the_answers_name_what_runs():
    setup, down = cloud_setup.refusal(cloud_setup.StackBusy("setup")), cloud_setup.refusal(cloud_setup.StackBusy("teardown"))
    assert (setup.status_code, down.status_code) == (409, 409)
    assert "set-up" in setup.detail and "taken down" in down.detail


# ── 3: the peer's short name stays the row's name; people read the card's display name ──
@pytest.mark.parametrize("verified,shown", [(True, "Washington (demo), frame"), (False, None)])
def test_a_topology_row_carries_the_display_name_of_a_verified_card(verified, shown):
    import types

    from agentvault_registry.routers import federation_topology

    card = {"identity": {"registry_name": "washington", "display_name": "Washington (demo), frame"}}
    row = types.SimpleNamespace(id=1, name="washington", base_url="https://washington.example", status="ACTIVE",
                                peer_type="frame", hop_distance=1, discovered_at=None, registered_at=None, approved_at=None,
                                last_synced_at=None, operator_did=None, trust_domain="washington.example",
                                parent_registry_id=None, last_seen_in_topology_at=None, cached_registry_card=card,
                                card_etag=None, card_signature_verified=verified, card_last_pulled_at=None)
    out = federation_topology._peer_base(row)
    assert (out["name"], out["display_name"]) == ("washington", shown)


# ── 5: one measurement of an operator's state ──
@pytest.mark.parametrize("status,healthy", [
    ("Up 2 hours (healthy)", True), ("Up 2 hours (unhealthy)", False), ("Up 2 hours (Paused)", False),
    ("Exited (1) 3 minutes ago", False), ("Restarting (1) 4 seconds ago", False), ("not found", False),
    ("Up 4 seconds (health: starting)", None), ("Up 2 hours", None), ("check failed", None), (None, None)])
def test_what_the_registry_container_says(status, healthy):
    from agentvault_registry.services.operator_health import from_container_status

    seen = from_container_status(status)
    assert seen.healthy is healthy
    assert healthy is True or seen.note


def test_with_a_host_address_the_public_route_is_asked_and_no_container(monkeypatch):
    import asyncio

    import httpx

    from agentvault_registry.services import operator_health

    asked = []

    async def answer(url, headers=None):
        asked.append((url, headers))
        return httpx.Response(200, text="ok")

    async def never():
        raise AssertionError("the container was asked")

    monkeypatch.setenv("CLOUD_OP_HEALTH_HOST_IP", "203.0.113.5")
    monkeypatch.setattr(operator_health, "_get", answer)
    seen = asyncio.run(operator_health.measure("https://one.example", 30100, never))
    assert asked == [("https://203.0.113.5/health", {"Host": "one.example"})]
    assert (seen.healthy, seen.note, seen.body) == (True, None, "ok")


def test_a_container_check_that_hangs_leaves_the_state_unknown(monkeypatch):
    import asyncio

    import httpx

    from agentvault_registry.services import operator_health

    async def no_answer(url, headers=None):
        raise httpx.ConnectError("refused")

    async def hangs():
        await asyncio.sleep(30)

    monkeypatch.delenv("CLOUD_OP_HEALTH_HOST_IP", raising=False)
    monkeypatch.setattr(operator_health, "_get", no_answer)
    monkeypatch.setattr(operator_health, "LIMIT_S", 0.05)
    seen = asyncio.run(operator_health.measure(None, 30100, hangs))
    assert seen.healthy is None and "did not answer" in seen.note


# ── 2: the socket route takes down this operator's own compose project, not one whose name starts with it ──
class _Pool:
    """A docker SDK collection: what compose made carries its project label."""

    def __init__(self):
        self.items = []

    def add(self, name, project):
        import types

        item = types.SimpleNamespace(name=name, labels={"com.docker.compose.project": project}, status="running")
        item.remove = lambda **kw: self.items.remove(item)
        self.items.append(item)

    def list(self, all=False, ignore_removed=False, names=None, filters=None):
        key, _, value = (filters or {}).get("label", "=").partition("=")
        return [i for i in self.items if (not key or i.labels.get(key) == value) and (names is None or i.name in names)]


def test_the_socket_teardown_leaves_an_operator_whose_name_starts_with_this_one(monkeypatch, tmp_path):
    import asyncio
    import sys
    import types

    from agentvault_registry.services import cloud_provisioner as cp
    from tests.test_wp62_slice2_registry import _Session

    client = types.SimpleNamespace(containers=_Pool(), volumes=_Pool(), networks=_Pool())
    for op in ("alpha", "alpha-two"):
        client.containers.add(f"cloud-op-{op}-registry", f"cloud-op-{op}")
        client.volumes.add(f"cloud-op-{op}_registry-data", f"cloud-op-{op}")
        client.networks.add(f"cloud-op-{op}_operator-net", f"cloud-op-{op}")
    docker = types.ModuleType("docker")
    docker.from_env = lambda: client
    monkeypatch.setitem(sys.modules, "docker", docker)
    monkeypatch.setattr("agentvault_registry.core.host_reach.host_route", lambda: ("direct", ""))
    monkeypatch.setattr(cp, "HOST_STACK_MOUNT", str(tmp_path))
    monkeypatch.setattr(cp, "HOST_NGINX_MOUNT", str(tmp_path / "nginx"))
    app = types.SimpleNamespace(id="app-1", name="alpha", cloud_stack_dir=None, cloud_url=None, docker_registry_username=None)
    res = asyncio.run(cp.teardown_cloud_operator(app, "over", _Session([[], []])))
    assert res.containers_stopped
    left = sorted(i.name for pool in (client.containers, client.volumes, client.networks) for i in pool.items)
    assert left == ["cloud-op-alpha-two-registry", "cloud-op-alpha-two_operator-net", "cloud-op-alpha-two_registry-data"]
