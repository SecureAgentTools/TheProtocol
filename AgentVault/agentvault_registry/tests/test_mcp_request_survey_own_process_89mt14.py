"""89-MT14: the request survey refuses to load inside a test run, and nothing of httpx is replaced when it refuses.

Loaded in a test process, it replaced httpx's send for that whole worker: every later web call of every later test
answered 200 {}. The survey and the modules that load it run as processes of their own (the four tests that start them
do so with subprocess); a test that needs a value of theirs takes it from a module with no side effects.
"""
import importlib
import sys
from pathlib import Path

import httpx
import pytest

HERE = Path(__file__).resolve().parent


@pytest.mark.parametrize("name", ["mcp_request_survey", "mcp_refusal_row_survey"])
def test_loading_the_survey_here_raises_and_leaves_httpx_as_it_was(name):
    before = (httpx.AsyncClient.send, httpx.Client.send)
    path = list(sys.path)
    sys.path.insert(0, str(HERE))
    try:
        with pytest.raises(RuntimeError, match="runs in a process of its own"):
            importlib.import_module(name)
    finally:
        sys.path[:] = path
    assert name not in sys.modules
    assert (httpx.AsyncClient.send, httpx.Client.send) == before
    assert httpx.AsyncClient.send.__qualname__ == "AsyncClient.send" and httpx.AsyncClient.send.__module__.startswith("httpx")
    assert httpx.Client.send.__qualname__ == "Client.send" and httpx.Client.send.__module__.startswith("httpx")


def test_the_values_a_test_needs_load_nothing_else():
    sys.path.insert(0, str(HERE))
    try:
        import mcp_refusal_row_fill as F
    finally:
        sys.path.remove(str(HERE))
    assert F.filled({"a": "${sentinel_did}", "b": ["${agent_did}"]}) == {"a": F.CALLER, "b": [f"did:theprotocol:{F.FILL}"]}
    assert "mcp_request_survey" not in sys.modules
