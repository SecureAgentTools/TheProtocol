"""V0690 90-MW: adminGrafanaQuery is listed as a destructive writer, because it is one.

The tool sends the method its caller names (GET, POST or DELETE) to Grafana's HTTP API, so a DELETE removes a dashboard or an
annotation there. Its name gave it the default of an additive write that destroys nothing, which says too little to a client
that asks before a destructive act. The tool itself stays as it is (narrowing it to reads is not wanted now).
RED on the code before: the annotation derived from the name was {"destructiveHint": False, ...}.
"""
from __future__ import annotations

import inspect

from agentvault_registry.mcp import server_admin, tools_admin
from agentvault_registry.mcp.tool_metadata import derive_annotations
from agentvault_registry.mcp.tool_categories import is_read_only

NAME = "theprotocol_adminGrafanaQuery"


def _listed() -> dict:
    (schema,) = [s for s in server_admin.ADMIN_TOOL_SCHEMAS if s.get("name") == NAME]
    return schema


def test_the_annotation_says_a_destructive_writer():
    ann = derive_annotations("adminGrafanaQuery")
    assert ann["readOnlyHint"] is False and ann["destructiveHint"] is True and ann["idempotentHint"] is False


def test_the_admin_listing_carries_it_and_the_reading_rule_calls_it_no_reader():
    schema = _listed()
    assert schema["annotations"] == {"destructiveHint": True, "openWorldHint": False}
    assert is_read_only(schema) is False


def test_the_reason_still_holds_the_tool_sends_delete():
    """When the tool no longer sends DELETE (or POST), this annotation is to be looked at again: this test says so first."""
    src = inspect.getsource(tools_admin.admin_grafana_query)
    assert 'method == "DELETE"' in src and "client.delete(" in src
    assert 'method == "POST"' in src and "client.post(" in src
