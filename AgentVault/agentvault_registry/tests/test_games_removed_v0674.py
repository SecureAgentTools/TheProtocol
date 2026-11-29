"""V0674 74-GG (order gwo_f54a48d8cb1ee098b8415967): the games are gone: no route, no tool, no view, no switch, no event, no test of one.

The order (work room seq 1135): the games are legacy and go. The arena package (Robo Wars, Tower Defense, Snake Arena, Market Mayhem,
the lobby and the five MCP servers under /mcp/arena, /mcp/td, /mcp/snake, /mcp/trading and /mcp/lobby), the spectator routes under /api/v1/arena, the seven arena tools of the public
MCP catalog, the GAMES_ENABLED switch and the arena bet's ARENA_BETTING_ENABLED, the two game webhook events, the console's six game views and their routes, and the games'
tests are removed. The tables the games wrote stay for this release (no data is dropped; a later release drops them once no code reads them).

What this pins, so none of it comes back by a merge:
  * the code and the console files are not there;
  * no source, console, test or document line names a game switch, a game route, a game tool or a game view (the one allowance: the V0666 release note, which says what V0666 did);
  * the public MCP catalog has no arena tool and the app mounts no game route;
  * the registry's config no longer says games_enabled;
  * the games chapter is the one short plain paragraph.
RED on 74e4c7063 (origin/v0673/cut): all of it is there.
"""
from __future__ import annotations

import pathlib
import re

import pytest

HERE = pathlib.Path(__file__).resolve().parent
SRC = HERE.parent / "src" / "agentvault_registry"
FE = SRC / "static" / "new_registry_frontend"

# a name of a game switch, a game route, a game tool or a game view
FORBIDDEN = re.compile(
    r"GAMES_ENABLED|games_enabled|ARENA_BETTING|agentvault_registry\.arena|from \.\.?arena|mount_games|"
    r"/mcp/(?:arena|td|snake|trading|lobby)\b|/api/v1/arena|"
    r"\b(?:list|get|create)Arena[A-Z]\w*|\b(?:list|get|create)_arena_\w+|"
    r"ArenaView|GamesHub|GamesOff|TowerDefenseView|SnakeArenaView|gamesSwitch|robowars_bet|games-(?:arena|snake|td|trading)|"
    r"game\.invite|game\.started")
# the V0666 release note says what V0666 shipped: history, not a door; 74-OS's operator-switch test names GAMES_ENABLED only as a
# retired key (an operator env file that still carries it is reported and the key dropped), not a door
ALLOWED = {"static/new_registry_frontend/src/assets/docs/oracle/38_release_notes.md", "tests/test_operator_switches_v0674.py"}
SUFFIXES = {".py", ".ts", ".vue", ".json", ".md", ".mjs", ".js", ".yaml", ".yml", ".sh", ".j2"}
SKIP_DIRS = {"node_modules", "dist", "__pycache__", ".git", "vendor"}


def _files(root: pathlib.Path):
    for p in root.rglob("*"):
        if p.is_file() and p.suffix in SUFFIXES and not (SKIP_DIRS & set(p.parts)) and p.name != "swagger-ui-bundle.js":
            yield p


def test_the_game_code_and_the_game_views_are_not_there():
    for gone in (SRC / "arena", SRC / "core" / "games.py", FE / "src" / "services" / "games",
                 FE / "src" / "views" / "ArenaView.vue", FE / "src" / "views" / "GamesHub.vue", FE / "src" / "views" / "GamesOff.vue",
                 FE / "src" / "views" / "SnakeArenaView.vue", FE / "src" / "views" / "TowerDefenseView.vue", FE / "src" / "views" / "TradingView.vue",
                 SRC / "api_tests" / "federation_suite" / "tests" / "test_arena_subsystem.py",
                 SRC / "api_tests" / "federation_suite" / "tests" / "test_arena_subsystem_health.py"):
        assert not gone.exists(), f"{gone.relative_to(SRC)} is still there"


def test_no_line_of_the_source_the_console_the_tests_or_the_docs_names_a_game_door():
    roots = [SRC, HERE]
    hits = []
    for root in roots:
        for p in _files(root):
            rel = p.relative_to(SRC).as_posix() if SRC in p.parents else "tests/" + p.relative_to(HERE).as_posix()
            if rel in ALLOWED or p.name == pathlib.Path(__file__).name:
                continue
            try:
                text = p.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            for n, line in enumerate(text.splitlines(), 1):
                m = FORBIDDEN.search(line)
                if m:
                    hits.append(f"{rel}:{n}: {m.group(0)}")
    assert not hits, "a game door is still named:\n" + "\n".join(hits[:40])


def test_the_public_mcp_catalog_has_no_arena_tool():
    from agentvault_registry.mcp import server
    assert not [n for n in server.TOOL_DISPATCH if "arena" in n.lower()], "an arena tool is still dispatched"
    from agentvault_registry.mcp.tools_discovery import DISCOVERY_TOOL_SCHEMAS
    assert not [s["name"] for s in DISCOVERY_TOOL_SCHEMAS if "arena" in s["name"].lower()], "an arena tool is still described"
    from agentvault_registry.mcp import tool_switches
    assert not hasattr(tool_switches, "NEEDS_GAMES") and not hasattr(tool_switches, "dispatchable")


def test_the_app_mounts_no_game_route():
    from agentvault_registry.main import app
    paths = [getattr(r, "path", "") for r in app.routes]
    bad = [p for p in paths if p.startswith(("/mcp/arena", "/mcp/td", "/mcp/snake", "/mcp/trading", "/mcp/lobby", "/api/v1/arena"))]
    assert not bad, bad


def test_the_registry_config_no_longer_says_games_enabled():
    assert "games_enabled" not in (SRC / "main.py").read_text(encoding="utf-8")


def test_the_console_has_no_game_route_nav_entry_or_config_field():
    router = (FE / "src" / "router" / "index.ts").read_text(encoding="utf-8")
    for name in ("games", "arena", "tower-defense", "snake-arena", "trading", "games-off"):
        assert f"name: '{name}'" not in router, f"route {name} is still declared"
    nav = (FE / "src" / "services" / "nav" / "navTable.ts").read_text(encoding="utf-8")
    assert "'/games'" not in nav and "games_enabled" not in nav


def test_the_games_chapter_is_one_short_plain_paragraph_saying_what_it_was():
    t = (FE / "src" / "assets" / "docs" / "oracle" / "15_games.md").read_text(encoding="utf-8")
    assert len(t) < 2500, len(t)
    low = t.lower()
    assert "early test" in low and "distribution" in low
    for idea in ("ai players", "games for ai", "benchmarks"):
        assert idea in low, idea
