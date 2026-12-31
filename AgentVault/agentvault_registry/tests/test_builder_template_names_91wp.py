"""91-WP: the builder's agent template names what it uses, and an agent built without its key ends its task.

It used `ConfigurationError` without importing it: the call without a key, and any other error the `except` line had to weigh,
ended in a NameError and the task stayed working for ever.
"""
import builtins
import symtable
import sys
import types
from pathlib import Path

import pytest
from jinja2 import Template

from agentvault.models import Message, TaskState, TextPart

SOURCE = (Path(__file__).resolve().parents[1] / "src" / "agentvault_registry" / "agent_templates" / "simple_wrapper"
          / "agent.py.j2").read_text(encoding="utf-8")
BACKENDS = ("openai_api", "anthropic_api", "local_openai_compatible")


def _rendered(backend: str) -> str:
    return Template(SOURCE).render(llm_backend_type=backend, wrapper_model_name="m", wrapper_system_prompt="", agent_name="A")


def _global_names(table: symtable.SymbolTable):
    for child in table.get_children():
        yield from (s.get_name() for s in child.get_symbols() if s.is_global() and s.is_referenced())
        yield from _global_names(child)


@pytest.mark.parametrize("backend", BACKENDS)
def test_every_name_the_rendered_agent_uses_is_one_it_has(backend):
    table = symtable.symtable(_rendered(backend), "agent.py", "exec")
    has = {s.get_name() for s in table.get_symbols() if s.is_imported() or s.is_assigned() or s.is_namespace()}
    missing = {name for name in _global_names(table) if name not in has and not hasattr(builtins, name)}
    assert missing == set()


def _server_sdk(monkeypatch):
    """Stand-ins for the server SDK, which is not in the registry's image: the classes the template imports from it."""
    def module(name, **members):
        mod = types.ModuleType(name)
        mod.__dict__.update(members)
        monkeypatch.setitem(sys.modules, name, mod)
        return mod

    class BaseA2AAgent:
        def __init__(self, **kwargs):
            pass

    errors = {name: type(name, (Exception,), {}) for name in ("TaskNotFoundError", "AgentProcessingError", "ConfigurationError")}
    module("agentvault_server_sdk", BaseA2AAgent=BaseA2AAgent)
    module("agentvault_server_sdk.state", BaseTaskStore=object, TaskContext=object)
    module("agentvault_server_sdk.exceptions", **errors)


class _Store:
    def __init__(self):
        self.states = []

    async def update_task_state(self, task_id, state, message=None):
        self.states.append((state, message))


@pytest.mark.parametrize("backend, said", [("openai_api", "OPENAI_API_KEY"), ("anthropic_api", "ANTHROPIC_API_KEY"),
                                           ("something_else", "Unsupported LLM_BACKEND_TYPE")])
async def test_without_its_key_the_task_ends_failed_and_says_why(monkeypatch, backend, said):
    _server_sdk(monkeypatch)
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    built: dict = {"__name__": "built_agent"}
    exec(compile(_rendered(backend), "agent.py", "exec"), built)
    store = _Store()
    agent = built["SimpleWrapperAgent"](store)
    try:
        await agent._call_llm_backend("t1", Message(role="user", parts=[TextPart(content="hello")]))
    finally:
        await agent.http_client.aclose()
    assert [s for s, _ in store.states] == [TaskState.WORKING, TaskState.FAILED]
    assert said in store.states[-1][1]
