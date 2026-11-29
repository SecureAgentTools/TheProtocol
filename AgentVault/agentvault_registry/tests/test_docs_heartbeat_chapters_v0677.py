"""V0677 77-HB6 (session-release, order gwo_aa406afb74bbc8ef326ed878; DESIGN_2026-11-25_AGENT_REACHABILITY.md, decided in the
work room, seq 2233/2247): the two chapters that promised a heartbeat writes the ledger say what is true.

Chapter 01 (agents, "Activity") said the heartbeat "writes `AgentHeartbeat` to the ledger"; chapter 36 (running your agent,
"Your calls") said it "is written to the ledger as `AgentHeartbeat`". Neither is true since 77-HB0 (the policy row off on
production, 2026-11-25 20:29Z) and 77-HB2 (the handler writes presence only). Pinned:

  * no chapter of the reader names `AgentHeartbeat` or says a heartbeat reaches the ledger;
  * chapters 01 and 36 say it is not written to the ledger;
  * chapter 36 names the answer's interval field, and that field is the registry's own (the heartbeat answer's model in
    routers/agents.py), with the default and the bounds services/agent_presence.py holds (NO FIELD WITHOUT A SOURCE);
  * chapter 01 says a probe writes `last_reached_at`, never `last_active_at` (77-HB2 keeps the two stamps apart), and that
    column is on the model.
RED: both chapters still promise the ledger write.
"""
from __future__ import annotations

import re
from pathlib import Path

_HERE = Path(__file__).resolve().parent
SRC = _HERE.parent / "src" / "agentvault_registry"
DOCS = SRC / "static" / "new_registry_frontend" / "src" / "assets" / "docs" / "oracle"
CH01, CH36 = DOCS / "01_agents.md", DOCS / "36_running_your_agent.md"
AGENTS_ROUTER = SRC / "routers" / "agents.py"
PRESENCE = SRC / "services" / "agent_presence.py"
MODELS = SRC / "models.py"


def _flat(p: Path) -> str:
    return re.sub(r"\s+", " ", p.read_text(encoding="utf-8"))


def _paragraph(p: Path, opener: str) -> str:
    t = _flat(p)
    i = t.find(opener)
    assert i >= 0, f"{p.name}: no paragraph opening {opener!r}"
    end = t.find("**", i + len(opener) + 2)
    nxt = t.find(" #", i)
    stops = [x for x in (end, nxt) if x > 0]
    return t[i:min(stops)] if stops else t[i:]


def test_no_chapter_promises_a_ledger_write_for_a_heartbeat():
    offenders = []
    for p in sorted(DOCS.glob("*.md")):
        t = _flat(p)
        if "AgentHeartbeat" in t:
            offenders.append(f"{p.name}: names AgentHeartbeat")
        for m in re.finditer(r"[^.]*heartbeat[^.]*\.", t, flags=re.I):
            s = m.group(0)
            if re.search(r"(written|writes|recorded|goes) (to|in|into) the ledger", s) and not re.search(r"\bnot\b|\bnever\b|\bno\b", s):
                offenders.append(f"{p.name}: {s.strip()[:120]}")
    assert not offenders, offenders


def test_both_chapters_say_the_heartbeat_is_not_written_to_the_ledger():
    a = _paragraph(CH01, "**Activity.**")
    b = _paragraph(CH36, "**Your calls.**")
    for name, para in (("01", a), ("36", b)):
        assert "/api/v1/agents/heartbeat" in para, name
        assert re.search(r"not written to the ledger", para), (name, para[:300])


def test_chapter_36_names_the_registrys_own_interval_field_default_and_bounds():
    para = _paragraph(CH36, "**Your calls.**")
    fields = set(re.findall(r"`(next_[a-z_]+)`", para))
    assert fields == {"next_heartbeat_seconds"}, fields
    router = AGENTS_ROUTER.read_text(encoding="utf-8")
    model = router[router.index("class HeartbeatAnswer"):]
    model = model[:model.index("\n\n\n")]
    assert re.search(r"^\s+next_heartbeat_seconds: int\b", model, flags=re.M), "the answer's model has no next_heartbeat_seconds"
    src = PRESENCE.read_text(encoding="utf-8")
    default = int(re.search(r"NEXT_HEARTBEAT_DEFAULT_S = (\d+)", src).group(1))
    lo = int(re.search(r"NEXT_HEARTBEAT_MIN_S = (\d+)", src).group(1))
    hi = int(re.search(r"NEXT_HEARTBEAT_MAX_S = (\d+)", src).group(1))
    assert (default, lo, hi) == (300, 60, 86400)
    assert "five minutes" in para and "a day" in para and "a minute" in para, para[:400]


def test_chapter_01_keeps_the_two_stamps_apart():
    para = _paragraph(CH01, "**Activity.**")
    assert "last_reached_at" in para and "last_active_at" in para
    assert "and so does a health probe" not in para, para[:400]           # the old claim: a probe wrote last_active_at
    probe = next(s for s in re.split(r"(?<=\.) ", para) if "probe" in s)
    assert "`last_reached_at`" in probe and "never `last_active_at`" in probe, probe
    assert re.search(r"^\s+last_reached_at(: Mapped\[.*\])? = ", MODELS.read_text(encoding="utf-8"), flags=re.M), \
        "agents.last_reached_at is not on the model"
