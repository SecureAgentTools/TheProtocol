"""89-MT5: the suite's rows that knock on the peers' write routes (peer_door_probe.py).

The last test asks the product itself: without an identity each route answers the refusal the probe reads, before it
judges the body. BASE: no suite row drove slash-request, sync-request, block, unblock, the balance notice, the two agent
proxies or the CLI audit receiver.
"""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from agentvault_registry.api_tests.federation_suite import peer_door_probe as D
from agentvault_registry.api_tests.federation_suite import skip_codes
from agentvault_registry.api_tests.federation_suite.decorator import REGISTRY
from agentvault_registry.api_tests.federation_suite.rig import PreconditionUnmet
from agentvault_registry.api_tests.federation_suite.tests import test_federation_peer_doors as ROWS
from agentvault_registry.routers import federation_cli_audit

PEER_DOORS = [(k, p) for k, p, tag in ROWS._DOORS if tag != "licence"]
LICENCE_DOORS = [(k, p) for k, p, tag in ROWS._DOORS if tag == "licence"]


def answers(peer, stranger):
    def one(a):
        return {"status": a} if isinstance(a, int) else dict(a)
    return {"peer": one(peer), "stranger": one(stranger)}


def test_eight_rows_are_registered_each_once():
    names = [s.name for s in REGISTRY if s.name.startswith("peer_door_")]
    assert sorted(names) == sorted(f"peer_door_{k}" for k, _p, _t in ROWS._DOORS) and len(names) == 8
    for spec in REGISTRY:
        if spec.name.startswith("peer_door_"):
            assert spec.requires == ["sandbox-A", "sandbox-B"] and "peer-door" in spec.tags


@pytest.mark.parametrize("peer,stranger,passed,says", [
    (422, 401, True, "admitted"),
    (422, {"error": "SSLError"}, True, "admitted"),
    (422, 400, True, "admitted"),
    (422, 422, False, "no client certificate"),
    (422, 200, False, "no client certificate"),
    (401, 401, False, "refused a peer registry"),
    (403, 401, False, "refused a peer registry"),
    (200, 401, False, "acted on a body"),
], ids=["admitted", "no-handshake", "nginx-400", "stranger-reaches-body", "stranger-in", "peer-401", "peer-403", "acted"])
def test_the_verdict_of_a_peer_door(peer, stranger, passed, says):
    got, sentence, _ev = D.door_verdict(answers(peer, stranger), "/r")
    assert got is passed and says in sentence, sentence


@pytest.mark.parametrize("peer,stranger", [
    ({"error": "ReadTimeout", "msg": "x"}, 401), (404, 401), (503, 401), (500, 401), (422, 500),
], ids=["no-answer", "absent", "off", "server-error", "stranger-odd"])
def test_what_cannot_be_decided_is_not_a_verdict(peer, stranger):
    with pytest.raises(PreconditionUnmet):
        D.door_verdict(answers(peer, stranger), "/r")


@pytest.mark.parametrize("peer,stranger,passed", [
    (400, {"error": "SSLError"}, True), (400, 400, True), (401, 401, True), (200, 401, False), (422, 401, False),
    (400, 200, False),
])
def test_the_verdict_of_a_licence_door(peer, stranger, passed):
    got, sentence, _ev = D.licence_verdict(answers(peer, stranger), "/r")
    assert got is passed, sentence


def test_a_switched_off_receiver_is_a_named_skip_and_an_absent_one_is_not():
    with pytest.raises(PreconditionUnmet) as off:
        D.licence_verdict(answers(503, 503), "/r")
    with pytest.raises(PreconditionUnmet) as absent:
        D.licence_verdict(answers(404, 404), "/r")
    assert skip_codes.classify_skip(f"precondition unmet: {off.value}") == "peer_route_off"
    assert skip_codes.classify_skip(f"precondition unmet: {absent.value}") == skip_codes.UNCLASSIFIED
    assert skip_codes.BASELINE_SKIPS["peer_route_off"] == len(LICENCE_DOORS) == 1


class _Mcp:
    def __init__(self, registry):
        self.registry = registry

    async def call(self, tool, *_a, **_k):
        if tool == "getRegistryCard":
            return {"identity": {"registry_name": "A"}}
        return [{"name": "A", "status": "ACTIVE", "base_url": "https://a.example.org:8443"}]


class _Rig:
    def mcp(self, registry):
        return _Mcp(registry)


@pytest.mark.parametrize("licence_only,sent", [(False, D.NOT_A_BODY), (True, D.CLI_ACTION)])
def test_the_row_runs_the_probe_from_the_other_registry_with_the_body_for_its_door(monkeypatch, licence_only, sent):
    asked = []

    def run(container, args, timeout=30):
        asked.append((container, args[3], args[4], args[5]))
        status = 400 if licence_only else 422
        return 0, "\n".join(json.dumps({"name": n, "status": s}) for n, s in (("peer", status), ("stranger", 401)))
    monkeypatch.setattr(D, "exec_in_container", run)
    result = asyncio.run(D.peer_door_row(_Rig(), "/api/x", "/api/x", licence_only=licence_only))
    assert result.passed, result.description
    assert asked == [(D.SANDBOX_REGISTRIES[D.READER].container, "https://a.example.org:8443", "/api/x", sent)]
    assert result.last_state["target"] == "https://a.example.org:8443"


def test_the_licence_doors_body_is_one_the_route_accepts_and_the_other_is_no_body():
    federation_cli_audit.CliAuditRequest(**json.loads(D.CLI_ACTION))
    assert isinstance(json.loads(D.NOT_A_BODY), str)


def test_the_product_refuses_a_caller_without_identity_before_it_judges_the_body(monkeypatch):
    from agentvault_registry.database import get_db
    from agentvault_registry.main import app

    async def no_database():
        yield None
    monkeypatch.setenv("OPERATOR_CLI_AUDIT_EMIT_ENABLED", "true")
    app.dependency_overrides[get_db] = no_database
    try:
        client = TestClient(app, raise_server_exceptions=False)
        head = {"Content-Type": "application/json"}
        got = {key: client.post(path, content=D.NOT_A_BODY, headers=head).status_code for key, path in PEER_DOORS}
        licence = {key: client.post(path, content=D.CLI_ACTION, headers=head).status_code for key, path in LICENCE_DOORS}
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert set(got.values()) <= {401, 403} and len(got) == 7, got
    assert set(licence.values()) == {400}, licence
