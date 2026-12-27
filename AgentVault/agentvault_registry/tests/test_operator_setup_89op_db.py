"""89-OP on a real Postgres, through the real routes: a set-up that fails halfway is listed and can be taken down;
one that did nothing leaves nothing; while one runs it says so and nothing else may start on its stack.

The host work is the runner's answer, chosen by each test; the registry's own code runs as it is.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

import httpx  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import docker_token_auth  # noqa: E402
from agentvault_registry.services import (cloud_provisioner, cloud_setup, frame_runner_client,  # noqa: E402
                                          operator_provision_client)
from agentvault_registry.services.cloud_provisioner import CloudTeardownResult, allocate_port_block  # noqa: E402
from tests.test_act_words_v0687_db import Caller, w  # noqa: E402,F401

ADMIN = "/api/v1/admin/cloud-operators"


class Runner:
    """What the frame runner answers for the next host work, and what the test does while it runs."""

    def __init__(self):
        self.outcome, self.during, self.asked = None, None, []

    async def __call__(self, *, frame, spec, **kw):
        self.asked.append(spec)
        if self.during:
            await self.during()
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def _halfway():
    return frame_runner_client.RunnerError(
        "job j1 failed (exit 4) (the one-shot had already written to the frame): compose up failed · ALREADY WRITTEN: "
        "stack dir, the containers")


@pytest.fixture
async def host(monkeypatch, tmp_path):
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.delenv("OPERATOR_SWITCH_PROFILE", raising=False)
    monkeypatch.setattr(cloud_setup, "_local", {})
    monkeypatch.setenv("REGISTRY_NAME", "Testframe")
    monkeypatch.setenv("SPIRE_CONTAINER", "testframe-spire-server")
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", "testframe.example")
    monkeypatch.setattr("agentvault_registry.core.host_reach.host_route", lambda: ("runner", ""))
    monkeypatch.setattr("agentvault_registry.core.host_reach.runner_edge", lambda: "nginx")
    runner = Runner()
    monkeypatch.setattr(operator_provision_client, "provision_through_runner", runner)
    bundle = tmp_path / "bundle.tar.gz"
    bundle.write_bytes(b"x")
    runner.bundle = str(bundle)
    return runner


async def _app(w, runner, name=None, **cols):
    return await w.operator(name=name or f"op{uuid.uuid4().hex[:8]}", bundle_path=runner.bundle,
                            spire_fingerprint="f" * 64, **cols)


async def _request(w, method, path, body=None):
    async with Caller(transport=httpx.ASGITransport(app=w.app, raise_app_exceptions=False),
                      base_url="https://here.example") as c:
        return await c.request(method, path, json=body)


async def _row(w, app_id):
    async with w.maker() as s:
        return await s.get(models.OperatorApplication, app_id)


async def _listed(w, app_id):
    got = await _request(w, "GET", ADMIN)
    assert got.status_code == 200, got.text
    return {o["application_id"]: o for o in got.json()["operators"]}.get(app_id), got.json()["active_count"]


def _gone(w, monkeypatch, removed=False):
    from agentvault_registry.routers import cloud_operators

    async def gone(*a, **kw):
        return CloudTeardownResult(containers_stopped=removed, nginx_removed=False, peer_deactivated=False,
                                   stack_archived=False, peer_snapshot=None)
    monkeypatch.setattr(cloud_operators, "teardown_cloud_operator", gone)


async def _token(w, user, password):
    """What Docker asks before a pull: a token for this user and these words. Returns the status."""
    header = {"Authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()}
    async with Caller(transport=httpx.ASGITransport(app=w.app, raise_app_exceptions=False),
                      base_url="https://here.example") as c:
        return (await c.get("/api/v1/docker-registry/token?service=theprotocol-registry", headers=header)).status_code


def _token_route(w, monkeypatch):
    w.app.include_router(docker_token_auth.router)
    monkeypatch.setattr(docker_token_auth, "_build_token", lambda *a: "jwt")


def _pull_login(secret="pull-secret"):
    """(user, the words, the columns an application holds for them)."""
    user = f"operator-{uuid.uuid4().hex[:8]}"
    return user, secret, {"docker_registry_username": user,
                          "docker_pull_token_hash": hashlib.sha256(secret.encode()).hexdigest()}


async def test_a_set_up_that_fails_halfway_is_listed_and_taken_down(w, host, monkeypatch):
    app = await _app(w, host)
    _, before = await _listed(w, app.id)
    host.outcome = _halfway()
    failed = await _request(w, "POST", f"{ADMIN}/{app.id}/provision")
    assert failed.status_code == 500 and "partly set up" in failed.json()["detail"], failed.text

    row = await _row(w, app.id)
    assert (bool(row.cloud_hosted), row.cloud_torn_down_at) == (False, None)
    assert row.cloud_stack_dir.endswith(f"cloud-op-{app.name}") and row.cloud_port_base
    listed, active = await _listed(w, app.id)
    assert (listed["setup"], listed["active"], active) == ("unfinished", False, before)

    _gone(w, monkeypatch)     # the failed set-up had no container left to remove
    down = await _request(w, "POST", f"{ADMIN}/{app.id}/teardown", {"reason": "the set-up failed"})
    assert down.status_code == 200, down.text
    assert (await _row(w, app.id)).cloud_torn_down_at is not None
    again = await _request(w, "POST", f"{ADMIN}/{app.id}/teardown", {"reason": "again"})
    assert again.status_code == 400


async def test_a_set_up_the_runner_refused_leaves_nothing_marked(w, host):
    app = await _app(w, host)
    host.outcome = frame_runner_client.RunnerRefused("the frame is busy (job j0; nothing was done)")
    failed = await _request(w, "POST", f"{ADMIN}/{app.id}/provision")
    assert failed.status_code == 500 and "partly" not in failed.json()["detail"], failed.text
    row = await _row(w, app.id)
    assert (row.cloud_stack_dir, row.cloud_port_base, row.cloud_torn_down_at) == (None, None, None)
    assert (await _listed(w, app.id))[0] is None
    down = await _request(w, "POST", f"{ADMIN}/{app.id}/teardown", {"reason": "never started"})
    assert down.status_code == 400, "a set-up that never started stays refused"


async def test_while_a_set_up_runs_the_list_says_so_and_nothing_else_starts(w, host, monkeypatch):
    app = await _app(w, host)
    seen = {}

    async def during():
        seen["listed"], _ = await _listed(w, app.id)
        seen["down"] = await _request(w, "POST", f"{ADMIN}/{app.id}/teardown", {"reason": "too early"})
        seen["again"] = await _request(w, "POST", f"{ADMIN}/{app.id}/provision")

    host.during, host.outcome = during, _halfway()
    await _request(w, "POST", f"{ADMIN}/{app.id}/provision")
    assert seen["listed"]["setup"] == "running"
    assert seen["down"].status_code == 409 and "set-up" in seen["down"].json()["detail"], seen["down"].text
    assert seen["again"].status_code == 409, seen["again"].text
    assert len(host.asked) == 1
    assert (await _listed(w, app.id))[0]["setup"] == "unfinished", "the running mark is released at the end"


async def test_a_new_set_up_of_the_same_name_takes_the_mark_over(w, host):
    name = f"op{uuid.uuid4().hex[:8]}"
    first, second = await _app(w, host, name), await _app(w, host, name)
    host.outcome = _halfway()
    await _request(w, "POST", f"{ADMIN}/{first.id}/provision")
    await _request(w, "POST", f"{ADMIN}/{second.id}/provision")
    one, two = await _row(w, first.id), await _row(w, second.id)
    assert (one.cloud_stack_dir, one.cloud_port_base) == (None, None)
    assert two.cloud_stack_dir.endswith(f"cloud-op-{name}")


async def test_a_refused_set_up_gives_the_mark_back(w, host):
    name = f"op{uuid.uuid4().hex[:8]}"
    first, second = await _app(w, host, name), await _app(w, host, name)
    host.outcome = _halfway()
    await _request(w, "POST", f"{ADMIN}/{first.id}/provision")
    kept = await _row(w, first.id)
    host.outcome = frame_runner_client.RunnerRefused("busy (nothing was done)")
    await _request(w, "POST", f"{ADMIN}/{second.id}/provision")
    one, two = await _row(w, first.id), await _row(w, second.id)
    assert (one.cloud_stack_dir, one.cloud_port_base) == (kept.cloud_stack_dir, kept.cloud_port_base)
    assert two.cloud_stack_dir is None


async def test_a_failed_set_up_never_takes_down_another_applications_operator(w, host, monkeypatch):
    name = f"op{uuid.uuid4().hex[:8]}"
    stack = f"/opt/theprotocol/stack/cloud-op-{name}"
    running = await _app(w, host, name, cloud_hosted=True, cloud_stack_dir=stack)
    left = await _app(w, host, name, cloud_stack_dir=stack)
    _gone(w, monkeypatch, removed=True)
    down = await _request(w, "POST", f"{ADMIN}/{left.id}/teardown", {"reason": "old attempt"})
    assert down.status_code == 409, down.text
    assert (await _row(w, running.id)).cloud_torn_down_at is None


async def test_the_block_of_an_unfinished_set_up_is_not_handed_out(w, host):
    async with w.maker() as s:
        free = await allocate_port_block(s)
    await _app(w, host, cloud_stack_dir="/opt/theprotocol/stack/cloud-op-held", cloud_port_base=free)
    async with w.maker() as s:
        assert await allocate_port_block(s) != free


async def test_the_licence_of_an_unfinished_set_up_is_the_cloud_one(w, host):
    from agentvault_registry.routers.operator_applications import _derive_operator_did

    app = await _app(w, host, docker_registry_username="operator-tartu", cloud_stack_dir="/x/cloud-op-tartu")
    assert _derive_operator_did(app) == "did:theprotocol:cloud:tartu"


async def test_the_list_and_the_operator_page_measure_the_same_way_and_the_list_all_at_once(w, host, monkeypatch):
    import asyncio

    from agentvault_registry.routers import cloud_operators
    from agentvault_registry.services import operator_health

    monkeypatch.delenv("CLOUD_OP_HEALTH_HOST_IP", raising=False)
    monkeypatch.setenv("DOCKER_BRIDGE_GATEWAY", "10.9.0.1")
    names = [f"op{uuid.uuid4().hex[:8]}" for _ in range(3)]
    ports = [30100, 30200, 30300]
    apps = [await _app(w, host, n, cloud_hosted=True, cloud_stack_dir=f"/x/cloud-op-{n}", cloud_port_base=p)
            for n, p in zip(names, ports)]
    arrived, all_in = [], asyncio.Event()

    async def answers(url, headers=None):
        arrived.append(url)
        if len(arrived) >= len(names):
            all_in.set()
        await asyncio.wait_for(all_in.wait(), 2)     # one after the other would never have all three waiting
        if url == "http://10.9.0.1:30100/health":
            return httpx.Response(200, text='{"status":"ok"}')
        raise httpx.ConnectTimeout("no answer")

    async def containers(safe, services=None):
        if safe == names[1]:
            return {"registry": "Up 5 minutes (healthy)"}
        return {"note": "not measurable here: no docker socket"}

    monkeypatch.setattr(operator_health, "_get", answers)
    monkeypatch.setattr(cloud_operators, "_operator_container_statuses", containers)
    listed = {o["application_id"]: o for o in (await _request(w, "GET", ADMIN)).json()["operators"]}
    seen = [(listed[a.id]["healthy"], listed[a.id]["health_note"]) for a in apps]
    assert seen[0] == (True, None) and seen[1] == (True, None), seen
    assert seen[2][0] is None and "no docker socket" in seen[2][1] and "ConnectTimeout" in seen[2][1], seen

    for app, (healthy, _) in zip(apps, seen):
        page = await _request(w, "GET", f"{ADMIN}/{app.id}/health")
        assert page.status_code == 200 and page.json()["healthy"] is healthy, page.text


async def test_a_torn_down_operators_image_token_stops_and_a_new_set_up_brings_it_back(w, host, monkeypatch):
    _token_route(w, monkeypatch)
    user, secret, login = _pull_login()
    app = await _app(w, host, cloud_stack_dir="/x/cloud-op-was", cloud_torn_down_at=datetime.now(timezone.utc), **login)

    assert await _token(w, user, secret) == 403
    host.outcome = _halfway()
    await _request(w, "POST", f"{ADMIN}/{app.id}/provision")
    assert (await _row(w, app.id)).cloud_torn_down_at is None
    new = host.asked[-1]["docker_pull_token"]     # the set-up hands its own new token to the host work
    assert await _token(w, user, new) == 200
    assert await _token(w, user, secret) == 401, "the old words are nobody's after the new set-up"


@pytest.mark.parametrize("issued_after_teardown, expected", [
    (None, 403), (timedelta(days=-1), 403), (timedelta(0), 403), (timedelta(seconds=1), 200)])
async def test_only_a_token_issued_after_the_teardown_passes(w, host, monkeypatch, issued_after_teardown, expected):
    _token_route(w, monkeypatch)
    user, secret, login = _pull_login()
    torn = datetime.now(timezone.utc) - timedelta(hours=1)
    issued = None if issued_after_teardown is None else torn + issued_after_teardown
    await _app(w, host, cloud_torn_down_at=torn, docker_pull_token_issued_at=issued, **login)
    assert await _token(w, user, secret) == expected


async def test_the_direct_route_gets_its_images_with_its_new_token_while_the_teardown_still_stands(w, host, monkeypatch):
    """89-OPX: with a container socket the set-up asks the image registry before it clears the teardown mark."""
    _token_route(w, monkeypatch)
    monkeypatch.setattr("agentvault_registry.core.host_reach.host_route", lambda: ("direct", ""))
    user, secret, login = _pull_login()
    torn = datetime.now(timezone.utc) - timedelta(hours=1)
    app = await _app(w, host, cloud_stack_dir="/x/cloud-op-was", cloud_torn_down_at=torn,
                     docker_pull_token_issued_at=torn - timedelta(days=1), **login)
    assert await _token(w, user, secret) == 403
    loop, asked = asyncio.get_running_loop(), []

    def on_the_loop(coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, loop).result(timeout=30)

    def preflight(username, words):     # the set-up runs this in a thread, as it does the real one
        row = on_the_loop(_row(w, app.id))
        asked.append((on_the_loop(_token(w, username, words)), row.cloud_torn_down_at is not None))
        return ["(the test ends the set-up here, before anything is written)"]

    monkeypatch.setattr(cloud_provisioner, "operator_images_preflight", preflight)
    ended = await _request(w, "POST", f"{ADMIN}/{app.id}/provision")
    assert ended.status_code == 500, ended.text      # the preflight's own refusal; the route keeps the reason
    assert asked == [(200, True)], "the new token is let in while the application still reads torn down"
    assert (await _row(w, app.id)).cloud_torn_down_at is not None and host.asked == []
    assert await _token(w, user, secret) == 401


async def test_a_set_up_never_starts_on_a_name_another_applications_operator_runs_under(w, host):
    """89-OPX: two applications of one name would share one stack."""
    name = f"op{uuid.uuid4().hex[:8]}"
    await w.operator(name=name, cloud_hosted=True, cloud_stack_dir=f"/x/cloud-op-{name}", cloud_port_base=31100)
    second = await _app(w, host, name=name)
    host.outcome = _halfway()
    refused = await _request(w, "POST", f"{ADMIN}/{second.id}/provision")
    assert refused.status_code == 409 and "runs in this stack" in refused.json()["detail"], refused.text
    assert host.asked == [] and (await _row(w, second.id)).docker_pull_token_hash is None
