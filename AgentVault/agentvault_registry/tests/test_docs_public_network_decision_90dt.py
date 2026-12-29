"""90-DT: chapter 00 says what the public network does not do, and the places a reader meets the topic link to it.

Four things are a decision about the public network, not defaults of the software: units are not sold for money,
units cannot be locked, nothing is paid for locked units, and the market pays no distributions. The chapters give each
switch with its default in the code, and for three of the four that default is "on", which reads like the opposite of
what the public network does. So the decision stands in one paragraph of chapter 00, and the chapters on buying units
(02), locks (03), the payout engine (19), distributions (22) and the whitepaper's money and locks link to it. A later
sweep for live settings must not take the paragraph or the links out: this test holds them.
"""
import re
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve().parent
DOCS = _HERE.parent / "src" / "agentvault_registry" / "static" / "new_registry_frontend" / "src" / "assets" / "docs"
HEADING = "What the public network does not do"
SWITCHES = ("fiat_onramp_enabled", "staking_enabled", "staking_rewards_enabled", "agora_distributions_enabled")


def anchor(heading: str) -> str:
    """The console's heading anchor: lower case, only letters, digits, spaces and hyphens, spaces to one hyphen."""
    return re.sub(r"\s+", "-", re.sub(r"[^a-z0-9 -]", "", heading.lower()).strip())


LINK = f"](/docs/00#{anchor(HEADING)})"

# where a reader meets the topic: (chapter, words that find the paragraph or row, the decision the sentence says)
PLACES = [
    ("oracle/02_tokens.md", "`FIAT_ONRAMP_ENABLED`", "units are not sold for money"),
    ("oracle/03_staking.md", None, "units cannot be locked and nothing is paid for a lock"),
    ("oracle/19_compliance.md", "**Payout engine for locked units**", "nothing is paid for locked units"),
    ("oracle/22_exchange.md", "**Distributions are a per-registry switch.**", "the market pays no distributions"),
    ("whitepaper/v2-draft.md", "- **Money.**", "units are not sold for money"),
    ("whitepaper/v2-draft.md", "(`STAKING_ENABLED`, `STAKING_REWARDS_ENABLED`, both on by default)", "units cannot be locked"),
]


def _read(rel: str) -> str:
    return (DOCS / rel).read_text(encoding="utf-8")


def _section(text: str, title: str) -> str:
    m = re.search(rf"^## {re.escape(title)}\n(.*?)(?=^## )", text, re.M | re.S)
    assert m, f"section {title!r}"
    return m.group(1)


def test_chapter_00_states_the_decision_in_its_own_paragraph():
    network = _section(_read("oracle/00_welcome.md"), "The Network Today")
    m = re.search(rf"^### {HEADING}\n\n(.+)$", network, re.M)
    assert m, "chapter 00, The Network Today, has the heading and its paragraph"
    para = m.group(1)
    for words in ("units are not sold for money", "never paid out in money", "units cannot be locked",
                  "nothing is paid for locked units", "the market pays no distributions to holders",
                  "a decision about the public network, not a default of the software"):
        assert words in para, words
    for key in SWITCHES:
        assert f"`{key}`" in para, key


@pytest.mark.parametrize("rel,finder,says", PLACES, ids=[f"{p[0]}:{p[2][:24]}" for p in PLACES])
def test_each_place_links_to_the_paragraph(rel, finder, says):
    text = _read(rel)
    if finder is None:                                   # 03: the sentence stands in Why It Matters
        block = _section(text, "Why It Matters")
    else:
        lines = [ln for ln in text.splitlines() if finder in ln and LINK in ln]
        assert lines, f"{rel}: the line with {finder!r} links to chapter 00's paragraph"
        block = lines[0]
    sentence = [s for s in re.split(r"(?<=\.)\s", block) if LINK in s]
    assert sentence and says in sentence[0], f"{rel}: the linking sentence says {says!r}"


def test_the_anchor_rule_and_a_missing_link_are_seen():
    assert anchor("View 12 · How Two Networks Make a Treaty") == "view-12-how-two-networks-make-a-treaty"
    assert LINK == "](/docs/00#what-the-public-network-does-not-do)"
    without = _read("oracle/22_exchange.md").replace(LINK, "](/docs/22)")
    assert not [ln for ln in without.splitlines() if "**Distributions are a per-registry switch.**" in ln and LINK in ln]
