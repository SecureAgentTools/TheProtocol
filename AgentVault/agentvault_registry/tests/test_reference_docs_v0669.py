"""Batch B P3 B2-e (order gwo_0c1ded09, session-volume, 2026-11-20): the console docs' reference pages are generated, name what the MCP server now does, and cannot go stale unseen.

The pages (static/.../assets/docs/reference/api.md and mcp-tools.md) are written by scripts/gen_reference_docs.py from the app's own OpenAPI description and tool list. Batch B added
tools (C6's code-change tools, T9's organization-door tools, the room route, C5's logo routes) and parameters (T7's presets, `?profile=`; C6's `?tier=mine` and `?schemas=compact`)
and the pages said none of it. The generator now takes the buckets, the presets, the pre-V0669 aliases and the unlisted fiat tools from the server's own tables, and `--check` compares
the committed pages with what the source writes (the sentence that names the source commit aside): this suite runs it. Red on fe5e857a0: the template names none of the parameters and
the committed pages are stale.
"""
from __future__ import annotations

import importlib.util
import json
import os
import pathlib

import pytest

import agentvault_registry.main  # noqa: F401  (pins the import to THIS tree before the generator's dump puts /app/src on the path)

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("gen_reference_docs", ROOT / "scripts" / "gen_reference_docs.py")
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)

PAGES = gen.DOCS_REFERENCE


@pytest.fixture(autouse=True)
def _a_test_here_leaves_the_process_environment_as_it_found_it():
    """V0670 70-C13: the generator's dump() does `os.environ.setdefault("PROMETHEUS_MULTIPROC_DIR", "/tmp/prom")` for its own process and never puts it back, so the one test
    here that calls it turned every later test of the same pytest process into a multiprocess-metrics run: tests/test_metrics_switch_and_health.py::
    test_the_treasury_balance_is_not_in_the_metrics (which reads a gauge back through /metrics) failed whenever this file ran before it in one process (a shard order; the cut
    failed the same way). A test of this file now leaves os.environ exactly as it found it; the leak is the failure of the test that caused it, here."""
    def snapshot():
        return {k: v for k, v in os.environ.items() if k != "PYTEST_CURRENT_TEST"}      # pytest's own marker changes with the phase
    before = snapshot()
    yield
    after = snapshot()
    assert after == before, f"this test changed the process environment: {sorted(set(after.items()) ^ set(before.items()))}"


def _dump(**over):
    d = {"version": "TheProtocolReleaseV0999", "source": "abc123def", "openapi": {"paths": {}}, "admin_routes": [],
         "tier2": ["theprotocol_getMyBalance"], "tier3": ["theprotocol_getMyAgents"],
         "categories": {"discoverAgents": "discovery", "getMyBalance": "wallet", "getMyAgents": "agents", "proposeCodeDistributionChange": "code-governance", "getAgentToken": "core",
                        "getFiatTiers": "fiat"},
         "tools": [{"name": "theprotocol_" + n, "description": f"{n} does a thing. More words.", "required": []}
                   for n in ("discoverAgents", "getMyBalance", "getMyAgents", "proposeCodeDistributionChange", "getAgentToken")],
         "buckets": [{"name": "core", "description": "Always-on daily drivers", "count": 1}, {"name": "discovery", "description": "Network discovery", "count": 1},
                     {"name": "wallet", "description": "Balances and transfers", "count": 1}, {"name": "agents", "description": "Agent CRUD", "count": 1},
                     {"name": "code-governance", "description": "Governed code changes", "count": 1}],
         "presets": [{"name": "code-session", "description": "A session working governed code orders", "count": 1}, {"name": "scout-readonly", "description": "Reads only", "count": 2}],
         "legacy_buckets": {"account": ["account-security", "chat"]}, "fiat_unlisted": 6}
    d.update(over)
    return d


def test_the_page_names_every_way_to_choose_what_is_listed():
    page = gen.mcp_page(_dump())
    for needle in ("?mode=gateway", "?mode=learned", "?toolsets=a,b", "?profile=<preset>", "X-MCP-Profile", "?tier=mine", "X-MCP-Tier", "?schemas=compact", "X-MCP-Schemas", "listToolsets"):
        assert needle in page, needle
    assert "an unknown name is an error" in page and "`core` is always listed" in page


def test_tier_mine_says_what_the_server_does_a_developer_credential_keeps_the_agent_tools():
    page = gen.mcp_page(_dump())
    line = next(l for l in page.splitlines() if "?tier=mine" in l)
    assert "agent tools" in line and "developer credential" in line and "agent_jwt" in line


def test_the_presets_and_the_groups_come_from_the_dump_not_from_the_script():
    page = gen.mcp_page(_dump())
    assert "## Presets (`?profile=`)" in page
    assert "| `code-session` | A session working governed code orders | 1 |" in page and "| `scout-readonly` | Reads only | 2 |" in page
    assert "`?toolsets=code-governance`: Governed code changes." in page and "`theprotocol_proposeCodeDistributionChange`" in page
    assert "## Governed code (1)" in page
    assert "`account` selects `account-security`, `chat`" in page          # a pre-V0669 name still works, and the page says through what


def test_fiat_tools_are_counted_where_they_are_not_listed_and_never_drawn():
    page = gen.mcp_page(_dump())
    assert "**Left out:** 6 tools of the fiat on-ramp" in page and "FIAT_ONRAMP_ENABLED" in page and "getFiatTiers" not in page
    old = _dump(fiat_unlisted=0, tools=_dump()["tools"] + [{"name": "theprotocol_getFiatTiers", "description": "Tiers.", "required": []}])
    page = gen.mcp_page(old)
    assert "**Left out:** 1 tools of the fiat on-ramp" in page and "getFiatTiers" not in page


def test_a_dump_from_before_the_presets_still_writes_a_page():
    page = gen.mcp_page(_dump(buckets=[], presets=[], legacy_buckets={}, fiat_unlisted=0))
    assert "Presets" not in page and "?profile=" not in page and "?tier=mine" in page and "## code-governance (1)" in page or "## Governed code (1)" in page


def test_check_names_the_first_line_a_stale_page_differs_on(tmp_path):
    d = _dump()
    (tmp_path / "api.md").write_text(gen.api_page(d) + "\n")
    (tmp_path / "mcp-tools.md").write_text(gen.mcp_page(d) + "\n")
    assert gen.check(tmp_path, d) == []
    stale = gen.mcp_page(d).replace("## Presets (`?profile=`)", "## Presets")
    (tmp_path / "mcp-tools.md").write_text(stale + "\n")
    bad = gen.check(tmp_path, d)
    assert len(bad) == 1 and bad[0].startswith("mcp-tools.md is not what the source writes") and "Presets" in bad[0]
    (tmp_path / "api.md").unlink()
    assert any(b.startswith("api.md") for b in gen.check(tmp_path, d))


def test_check_does_not_mind_which_commit_or_release_the_pages_name(tmp_path):
    d = _dump()
    (tmp_path / "api.md").write_text(gen.api_page(d) + "\n")
    (tmp_path / "mcp-tools.md").write_text(gen.mcp_page(d) + "\n")
    assert gen.check(tmp_path, _dump(version="TheProtocolReleaseV1000", source="fffffffff")) == []


def test_the_committed_pages_are_what_this_source_writes(monkeypatch, tmp_path):
    """The drift gate (the generator's own --check, in-process): a tool or a route added without regenerating fails here, naming the first differing line."""
    # dump() sets PROMETHEUS_MULTIPROC_DIR for its process (setdefault) and never puts it back: set it here, to a directory of this test's own, so monkeypatch removes it again
    monkeypatch.setenv("PROMETHEUS_MULTIPROC_DIR", str(tmp_path))
    assert (PAGES / "api.md").exists() and (PAGES / "mcp-tools.md").exists()
    problems = gen.check(PAGES, json.loads(json.dumps(gen.dump())))
    assert problems == [], "regenerate the pages (scripts/gen_reference_docs.py: --dump inside the release image with this source mounted, then --from-dump):\n" + "\n".join(problems)
