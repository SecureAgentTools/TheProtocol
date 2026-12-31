"""91-ET: the tester pages say where a run starts. One question (core/frame_posture.why_no_tests), asked by the API tester's doors,
by the MCP tester's two doors and by the two lists the pages read; one plain sentence where the answer is no."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentvault_registry.core import frame_posture as fp
from agentvault_registry.routers import admin_api_test as aat
from agentvault_registry.routers import mcp_tester as mt

SENTENCE = "Tests do not run from this registry. Start them in its sandbox's own console."
ADMIN = SimpleNamespace(is_admin=True, id=1)
OFF = [("switch off", "false", ""), ("switch unset", None, ""), ("declared production", "true", "production"),
       ("declared something else", "true", "staging")]


def _env(monkeypatch, switch, posture):
    for name, value in (("API_TEST_EXECUTION_ENABLED", switch), ("FRAME_POSTURE", posture or None)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)


def _req(path="/admin/mcp-tester/run", body=b"{}"):
    async def read():
        return json.loads(body)

    async def raw():
        return body
    return SimpleNamespace(method="POST", url=SimpleNamespace(path=path), headers={}, client=None, query_params={}, json=read, body=raw)


class _PastTheGate(Exception):
    """The door went on to its next step."""


@pytest.fixture
def next_step(monkeypatch):
    async def choose(*a, **k):
        raise _PastTheGate()
    monkeypatch.setattr(mt, "_choose_target", choose)


DOORS = [("/run", lambda: mt.run_sweep(_req(), current_developer=ADMIN)),
         ("/refire-single", lambda: mt.refire_single(_req("/admin/mcp-tester/refire-single"), {"tool": "theprotocol_getMyBalance"},
                                                     current_developer=ADMIN))]


@pytest.mark.parametrize("door", [d for _, d in DOORS], ids=[n for n, _ in DOORS])
@pytest.mark.parametrize("switch, posture", [o[1:] for o in OFF], ids=[o[0] for o in OFF])
def test_the_mcp_testers_doors_refuse_as_the_api_testers_do(monkeypatch, caplog, next_step, door, switch, posture):
    _env(monkeypatch, switch, posture)
    with pytest.raises(HTTPException) as said:
        asyncio.run(door())
    assert (said.value.status_code, said.value.detail) == (503, SENTENCE)
    named = "FRAME_POSTURE" if posture else "API_TEST_EXECUTION_ENABLED=false"
    assert named in caplog.text, caplog.text
    with pytest.raises(HTTPException) as api:
        asyncio.run(aat.require_api_test_execution(_req("/admin/api-test/test-flow")))
    assert (api.value.status_code, api.value.detail) == (503, SENTENCE)


@pytest.mark.parametrize("door", [d for _, d in DOORS], ids=[n for n, _ in DOORS])
@pytest.mark.parametrize("posture", ["", "sandbox"])
def test_where_tests_run_the_doors_go_on_as_before(monkeypatch, next_step, door, posture):
    _env(monkeypatch, "true", posture)
    with pytest.raises(_PastTheGate):
        asyncio.run(door())


def test_somebody_who_is_no_admin_hears_that_and_not_the_switch(monkeypatch):
    _env(monkeypatch, "false", "")
    with pytest.raises(HTTPException) as said:
        asyncio.run(mt.run_sweep(_req(), current_developer=SimpleNamespace(is_admin=False, id=2)))
    assert said.value.status_code == 403


def _mcp_list():
    return asyncio.run(mt.list_flows(current_developer=ADMIN))


def _api_list():
    return asyncio.run(aat.get_all_endpoints(_req("/admin/api-test/endpoints"), source="legacy", refresh=False,
                                             current_developer=None))


@pytest.mark.parametrize("listing", [_mcp_list, _api_list], ids=["mcp flows", "api endpoints"])
@pytest.mark.parametrize("switch, posture", [o[1:] for o in OFF], ids=[o[0] for o in OFF])
def test_the_list_a_page_reads_says_that_no_run_starts_here(monkeypatch, listing, switch, posture):
    monkeypatch.setattr(aat, "_delegation_target", lambda: None)
    _env(monkeypatch, switch, posture)
    answer = listing()
    assert answer["runs_here"] is False and answer["runs_where"] == SENTENCE, answer.get("runs_here")
    _env(monkeypatch, "true", "")
    answer = listing()
    assert answer["runs_here"] is True and "runs_where" not in answer


@pytest.mark.parametrize("here, theirs, expected", [("false", True, False), ("true", True, True), ("true", False, False),
                                                    ("true", None, None)])
def test_a_console_that_aims_elsewhere_is_asked_too(monkeypatch, here, theirs, expected):
    """The list is the target's. This console's no stands over the target's yes; where the console says yes, the target's own word
    stands, and a target of an earlier release says nothing (the page then offers the run as before)."""
    said = {"endpoints": {}, **({} if theirs is None else {"runs_here": theirs})}

    class Target:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def request(self, method, url, **k):
            return SimpleNamespace(status_code=200, json=lambda: dict(said), text="")

    monkeypatch.setattr(aat, "_delegation_target", lambda: "http://other:8000")
    monkeypatch.setattr(aat, "_tester_key_headers", lambda: {"X-Tester": "1"})
    monkeypatch.setattr(aat.httpx, "AsyncClient", Target)
    _env(monkeypatch, here, "")
    answer = json.loads(_api_list().body)
    assert answer.get("runs_here") is expected and answer["delegated_to"] == "http://other:8000"


def test_the_sentence_names_no_setting_and_no_date():
    assert fp.NOT_FROM_HERE == SENTENCE
    assert "_" not in SENTENCE and not any(c.isdigit() for c in SENTENCE)
