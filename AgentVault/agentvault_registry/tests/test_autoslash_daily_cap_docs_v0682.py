"""V0682 82-SM: the chapters and the MCP tools name the auto-slash daily cap.

A peer's automatic slashes are bounded twice: each request by the peer's ceiling (`auto_slash_max_avt`) and all its
requests together, in any 24 hours, by its daily cap (`auto_slash_daily_cap`; none set = the ceiling, 0 = nothing taken
automatically). The contracts chapter (docs 04), the governance chapter's list of settings no vote reaches and the
operator's token economy chapter named only the ceiling, and the two MCP tools named no field at all (and named callbacks
and a TTL the routes do not have). Pinned against the route's own model and answer, so a field added to either reddens
this test until the texts name it:
  * every field PUT /peer-slash-config/{peer_id} takes is in the chapter's table of the peer row, in the governance
    chapter's list and in updatePeerSlashConfig's description; no text names an auto-slash field the routes do not have;
  * the chapter's example PUT body is a body the route takes, and it sets the cap;
  * every auto-slash field GET /peer-slash-config answers is in the chapter and in getPeerSlashConfig's description;
  * the chapter's sequence diagram and the operator chapter's steps hold a request back by the cap as well as the ceiling.
"""
from __future__ import annotations

import inspect
import json
import re
from pathlib import Path

import pytest

from agentvault_registry.mcp.tools_developer import DEVELOPER_TOOL_SCHEMAS
from agentvault_registry.routers import federation_disputes as fd

HERE = Path(__file__).resolve().parent
DOCS = HERE.parent / "src" / "agentvault_registry" / "static" / "new_registry_frontend" / "src" / "assets" / "docs"
CONTRACTS = (DOCS / "oracle" / "04_contracts.md").read_text()
GOVERNANCE = (DOCS / "oracle" / "06_governance.md").read_text()
OPERATOR = (DOCS / "operator" / "04_token_economy.md").read_text()

SETTABLE = sorted(fd.PeerSlashConfigUpdate.model_fields)
ANSWERED = sorted(set(re.findall(r'"(auto_slash\w*)"\s*:', inspect.getsource(fd.list_peer_slash_config))))
KNOWN = set(SETTABLE) | set(ANSWERED)


def _section(text: str, heading: str) -> str:
    start = text.index(heading)
    nxt = re.search(r"^#{2,3} ", text[start + len(heading):], re.M)
    return text[start: start + len(heading) + nxt.start()] if nxt else text[start:]


def _named(field: str, text: str) -> bool:
    return re.search(rf"\b{re.escape(field)}\b", text) is not None


def _tool(name: str) -> str:
    [schema] = [s for s in DEVELOPER_TOOL_SCHEMAS if s["name"] == name]
    return json.dumps(schema)


CONFIG = _section(CONTRACTS, "### Per-peer auto-slash configuration")


def test_the_route_takes_and_answers_the_daily_cap():
    assert "auto_slash_daily_cap" in SETTABLE
    assert {"auto_slash_daily_cap", "auto_slash_daily_cap_in_force", "auto_slashed_last_24h"} <= set(ANSWERED)


def test_the_chapters_table_of_the_peer_row_has_every_field_the_route_sets():
    rows = re.findall(r"^\| `(\w+)` \|", CONFIG, re.M)
    assert [f for f in SETTABLE if f not in rows] == []


def test_the_chapters_example_body_is_one_the_route_takes_and_it_sets_the_cap():
    [row] = [line for line in CONFIG.splitlines() if line.startswith("| `PUT` | `/peer-slash-config/{peer_id}`")]
    body = json.loads(re.search(r"`(\{.*?\})`", row).group(1))
    fd.PeerSlashConfigUpdate.model_validate(body)
    assert "auto_slash_daily_cap" in body
    assert "auto_slash_daily_cap" in row.split(re.search(r"`(\{.*?\})`", row).group(0), 1)[1], \
        "the row says what a body without the cap does"


def test_the_chapter_names_what_the_read_answers_about_the_cap():
    assert [f for f in ANSWERED if f"`{f}`" not in CONFIG] == []


def test_the_governance_chapter_lists_every_setting_the_route_sets():
    [para] = [p for p in GOVERNANCE.split("\n\n") if "each peer's automatic slash settings" in p]
    assert [f for f in SETTABLE if f"`{f}`" not in para] == []


@pytest.mark.parametrize("text", [CONTRACTS, GOVERNANCE, OPERATOR], ids=["contracts", "governance", "operator"])
def test_no_chapter_names_an_auto_slash_field_the_routes_do_not_have(text):
    assert set(re.findall(r"\bauto_slash\w*", text)) <= KNOWN


def test_the_sequence_diagram_holds_a_request_back_by_the_cap():
    alt = [line.strip() for line in CONTRACTS.splitlines() if line.strip().startswith(("alt B has auto-slash", "else above"))]
    assert len(alt) == 2 and all("daily cap" in line for line in alt), alt


def test_the_operators_steps_name_the_cap():
    steps = _section(OPERATOR, "### Cross-Registry Disputes")
    two = re.search(r"^2\. .*$", steps, re.M).group(0)
    three = re.search(r"^3\. .*$", steps, re.M).group(0)
    assert "`auto_slash_daily_cap`" in two
    assert "daily cap" in three


def test_the_set_tool_names_every_field_the_route_takes_and_nothing_else():
    text = _tool("theprotocol_updatePeerSlashConfig")
    assert [f for f in SETTABLE if not _named(f, text)] == []
    assert set(re.findall(r"\bauto_slash\w*", text)) <= set(SETTABLE)
    assert "callback" not in text.lower() and "TTL" not in text


def test_the_read_tool_names_every_auto_slash_field_the_route_answers_and_nothing_else():
    text = _tool("theprotocol_getPeerSlashConfig")
    assert [f for f in ANSWERED if not _named(f, text)] == []
    assert set(re.findall(r"\bauto_slash\w*", text)) <= set(ANSWERED)
    assert "callback" not in text.lower() and "TTL" not in text
