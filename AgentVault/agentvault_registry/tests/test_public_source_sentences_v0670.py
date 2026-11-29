"""V0670 70-D2 (order gwo_68c91dc7): the public texts stop saying the code is unpublished.

The gap report sessionlogs2026/REPORT_2026-11-21_GEMINI_DOCS_GAPS.md (claim 5), measured at production 5d5169dcb: the compliance
chapter said "The public repository is planned and not yet published.", and the legal suite's changes page that earlier versions are
kept "in the version history of the public source repository from the day it opens". The source is public: GitHub
SecureAgentTools/TheProtocol (AGPL-3.0), mirrored read-only at code.theprotocol.cloud/theprotocol/TheProtocol (both answered 200 on
2026-11-21). The repository opened with a fresh history, so the versions before it stay "sent on request" and only the ones published
since are in its history. RED on the cut 544742398: both old sentences."""
from __future__ import annotations

from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "agentvault_registry" / "static" / "new_registry_frontend" / "src"
REPO = "github.com/SecureAgentTools/TheProtocol"
MIRROR = "code.theprotocol.cloud"


def test_the_compliance_chapter_says_the_source_is_public_and_where():
    text = (SRC / "assets" / "docs" / "oracle" / "19_compliance.md").read_text(encoding="utf-8")
    licensing = next(line for line in text.splitlines() if line.startswith("- **Licensing.**"))
    assert "not yet published" not in licensing and "planned" not in licensing
    assert f"https://{REPO}" in licensing and f"https://{MIRROR}/theprotocol/TheProtocol" in licensing


def test_the_legal_changes_page_says_where_earlier_versions_are_kept():
    text = (SRC / "content" / "legal" / "suiteV2.ts").read_text(encoding="utf-8")
    earlier = next(line for line in text.splitlines() if "preceded version 2.0" in line)
    assert "from the day it opens" not in earlier
    assert "sent on request to {LEGAL_EMAIL}" in earlier                 # the versions before the repository opened
    assert REPO in earlier and MIRROR in earlier
