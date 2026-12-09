"""V0682 82-SM: the documentation says what the code does, for the compliance pack's rules and the evidence export's check.

* services/compliance_packs.RULES holds five rules (agreed_tests since V0677). The Distributions chapter's closed set
  and its list of what acts, and the architecture chapter's pack and rails nodes, named four.
* The V0667 release notes say no rail enforces a pack, the last word on packs in the notes; since V0673 the rails act
  where the frame switches packs on, and the line now says from when.
* `tp-proxy verify` checks the manifest's signature with the key the manifest itself carries, so without `--key` an
  export signed with any key holds (theprotocol-sdk proxy/evidence.py verify). The Proxy chapter said only that a
  manifest signed by another key than the one named fails; it now says to pin the key, and what holds without it.

RED before the change: each test below.
"""
from __future__ import annotations

import re
from pathlib import Path

from agentvault_registry.services import compliance_packs as cp

DOCS = (Path(__file__).resolve().parent.parent / "src" / "agentvault_registry" / "static" / "new_registry_frontend"
        / "src" / "assets" / "docs" / "oracle")
COUNT = {3: "Three", 4: "Four", 5: "Five", 6: "Six", 7: "Seven"}


def _section(name: str, heading: str) -> str:
    text = (DOCS / name).read_text(encoding="utf-8")
    start = text.index(heading)
    end = text.find("\n## ", start + len(heading))
    return text[start:end if end > 0 else None]


def _node(node_id: str) -> str:
    lines = (DOCS / "35_architecture.md").read_text(encoding="utf-8").splitlines()
    [line] = [ln for ln in lines if ln.startswith(f"node {node_id} |")]
    return line.split("|")[2].strip()


def test_the_distributions_chapter_names_every_pack_rule_in_the_closed_set_and_in_what_acts():
    sec = _section("40_distributions.md", "## Compliance packs and the signed report")
    closed = sec[sec.index("What a pack may say is a closed set"):]
    closed = closed[:closed.index("\n")]
    assert [r for r in cp.RULES if f"`{r}`" not in closed] == []
    acting = {m.group(1) for m in re.finditer(r"^- \*\*`([a-z_]+)", sec, re.M)}
    assert [r for r in cp.RULES if r not in acting] == []
    tests = next(ln for ln in sec.splitlines() if ln.startswith("- **`agreed_tests`"))
    assert "GUILD_ACCEPTANCE_MODE" in tests, "the rule acts at most as far as agreed tests are switched on"


def test_the_architecture_chapter_counts_and_names_the_pack_rules():
    pack = _node("PKPACK")
    assert pack.startswith(f"{COUNT[len(cp.RULES)]} rules ("), pack
    assert [r for r in cp.RULES if r.replace("_", " ") not in pack] == []
    assert "agreed test" in _node("PKRAIL")


def test_the_release_notes_say_from_when_the_rails_act_on_a_pack():
    notes = (DOCS / "38_release_notes.md").read_text(encoding="utf-8").splitlines()
    [line] = [ln for ln in notes if "no rail enforces a pack" in ln]
    assert "V0673" in line and "(/docs/40)" in line, line


def test_the_proxy_chapter_says_to_pin_the_evidence_signer():
    sec = _section("37_proxy.md", "## Evidence You Can Check Without Us")
    assert "Without `--key`" in sec and "any key" in sec, sec
