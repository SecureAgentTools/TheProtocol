"""V0677 77-DQ (order gwo_e698f760eb8008cb053792b1): chapter 26 says what an overdue awarded order does, and the quantum acceptance rail
is documented and has a read tool.

Found by session-planner (DESIGN_2026-11-25_AGREED_TESTS.md, 'Found on the way'): chapter 26 said an awarded order a day past its work
deadline is disputed; since V0669 T1 the poster may take it back after the deadline, and the reaper lapses it GUILD_LAPSE_DAYS (7) after it,
the bounty and every stake returning (background_tasks/guild_order_reaper.py, routers/guild.return_order_bounty). And the acceptance
rail (POST /api/v1/quantum/acceptance, GET .../{rail}/{ref}, POST /api/v1/quantum/verdicts) was in no chapter and had no MCP tool.

Its one read, GET /api/v1/quantum/acceptance/{rail}/{ref}, is public, so its tool is tier 1, listed beside the other quantum reads where
QUANTUM_WORKLOADS_MODE is shadow or on. The two writes stay the parties' own acts through the API (agent tokens, signed chains).
Cases marked BASE fail on the V0676 cut (b953b8e10).
"""
from __future__ import annotations

import pathlib
import re

import pytest

REG = pathlib.Path(__file__).resolve().parents[1]
CH26 = REG / "src/agentvault_registry/static/new_registry_frontend/src/assets/docs/oracle/26_guild.md"
NAME = "theprotocol_getQuantumAcceptance"


def _ch26() -> str:
    return CH26.read_text(encoding="utf-8")


# ─────────────────────────────── the overdue awarded order ───────────────────────────────

def test_chapter_26_says_an_overdue_awarded_order_lapses_never_that_the_reaper_disputes_it():
    # BASE: the diagram and the reaper section say the reaper disputes it a day past the deadline
    s = _ch26()
    assert "awarded --> disputed" not in s
    assert "a day past the work deadline, no delivery (reaper)" not in s
    reaper = s[s.index("## Deadlines & the Reaper"):]
    reaper = reaper[:reaper.index("\n## ", 5)]
    assert "GUILD_LAPSE_DAYS" in reaper and "lapse" in reaper and "DEADLINE_GRACE_HOURS" not in reaper


def test_the_lapse_days_the_chapter_names_are_the_reapers_default():
    # BASE: the chapter names no lapse at all
    from agentvault_registry.background_tasks import guild_order_reaper as r
    s = _ch26()
    row = next((ln for ln in s.splitlines() if ln.startswith("| `GUILD_LAPSE_DAYS`")), "")
    assert f"`{r.DEFAULT_LAPSE_DAYS}`" in row, row
    assert f"{r.DEFAULT_LAPSE_DAYS} days after its work deadline" in s


def test_chapter_26_says_the_poster_may_take_an_overdue_awarded_order_back():
    # BASE: the cancel section says only open orders can be cancelled
    s = _ch26()
    cancel = s[s.index("### Cancel"):]
    cancel = cancel[:cancel.index("\n## ")]
    assert "Only `open` orders can be cancelled" not in cancel
    assert "awarded" in cancel and "work deadline" in cancel and "409" in cancel


def test_control_the_reaper_and_the_cancel_route_still_do_what_the_chapter_now_says():
    # control (both trees): the lapse goes through the one refund path, from 'awarded' only, and the poster's take-back waits for the deadline
    src = (REG / "src/agentvault_registry/background_tasks/guild_order_reaper.py").read_text(encoding="utf-8")
    assert 'via="reaper_lapse", only_from="awarded"' in src and "dispute_id IS NULL" in src
    g = (REG / "src/agentvault_registry/routers/guild.py").read_text(encoding="utf-8")
    assert 'via="poster_withdraw"' in g and "has until" in g


# ─────────────────────────────── the acceptance rail in the chapter ───────────────────────────────

def test_chapter_26_documents_the_acceptance_rail_and_its_read_tool():
    # BASE: no chapter names the rail
    s = _ch26()
    for needle in ("/api/v1/quantum/acceptance", "/api/v1/quantum/verdicts", "/api/v1/quantum/acceptance/{rail}/{ref}",
                   "quantum_verdict_required", "QUANTUM_WORKLOADS_MODE", "getQuantumAcceptance", "answer-check/v1.0"):
        assert needle in s, needle


def test_every_template_the_chapter_names_is_one_the_registry_takes():
    # BASE: the chapter names none; and a name the code does not hold must never be documented
    from agentvault_registry.services import quantum_receipts as qr
    named = set(re.findall(r"`((?:answer-check|test-circuits|independent-repeat)/v\d+\.\d+)`", _ch26()))
    assert named and named <= set(qr.TEMPLATES), named


# ─────────────────────────────── the read tool ───────────────────────────────

def test_the_read_tool_is_wired_in_every_place_with_its_tier():
    # BASE: there is no such tool
    from agentvault_registry.mcp import server, audit, tool_categories, tool_switches
    assert NAME in server.TOOL_DISPATCH
    schema = next(t for t in server.ALL_TOOL_SCHEMAS if t["name"] == NAME)
    props = schema["inputSchema"]["properties"]
    assert props["rail"]["enum"] == ["guild_work_order", "contract_milestone"] and set(schema["inputSchema"]["required"]) == {"rail", "ref"}
    assert NAME in audit._TIER_1_TOOLS and NAME not in audit._TIER_2_TOOLS and NAME not in audit._TIER_3_TOOLS
    assert tool_categories.PUBLIC_TOOL_CATEGORIES.get("getQuantumAcceptance") == "quantum"
    assert NAME in tool_switches.NEEDS_QUANTUM_WORKLOADS


@pytest.fixture
def got(monkeypatch):
    from agentvault_registry.mcp import tools_quantum as Q
    calls = []

    class _R:
        status_code = 200

        @staticmethod
        def json():
            return {"rail": "guild_work_order", "ref": "gwo_x", "verdict": None}

    async def _get(path, params=None, token=None):
        calls.append((path, params))
        return _R()
    monkeypatch.setattr(Q, "_get", _get)
    return calls


async def test_the_read_tool_reads_the_public_route(got):
    # BASE: there is no such tool
    from agentvault_registry.mcp import tools_quantum as Q
    out = await Q.get_quantum_acceptance(rail="guild_work_order", ref="gwo_7d3534c31d65061c7b195f0f")
    assert got[-1] == ("/api/v1/quantum/acceptance/guild_work_order/gwo_7d3534c31d65061c7b195f0f", None) and out["ref"] == "gwo_x"
    await Q.get_quantum_acceptance(rail="contract_milestone", ref="ctr_abcd1234", seq=2)
    assert got[-1] == ("/api/v1/quantum/acceptance/contract_milestone/ctr_abcd1234", {"seq": 2})


@pytest.mark.parametrize("kw,said", [
    ({"rail": "escrow", "ref": "gwo_x1234"}, "rail"),
    ({"rail": "guild_work_order", "ref": ""}, "ref"),
    ({"rail": "contract_milestone", "ref": "ctr_abcd1234"}, "seq"),
    ({"rail": "guild_work_order", "ref": "gwo_x1234", "seq": 1}, "seq"),
    ({"rail": "contract_milestone", "ref": "ctr_abcd1234", "seq": 101}, "seq"),
])
async def test_the_read_tool_refuses_in_words_before_it_asks(got, kw, said):
    # BASE: there is no such tool
    from agentvault_registry.mcp import tools_quantum as Q
    out = await Q.get_quantum_acceptance(**kw)
    assert said in out["error"] and got == []
