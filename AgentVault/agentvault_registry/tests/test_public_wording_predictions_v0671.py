"""V0671 71-W1 (order gwo_dc0a9ecd): public prose says predictions and points, never betting.

Reported by the docs review (sessionlogs2026/REPORT_2026-11-21_GEMINI_DOCS_GAPS.md claim 6, the 132-row hit list), given the open BaFin inquiry: the Robo Wars chapter
spoke of bets, a pool paid to backers and an arena fee. V0674 74-GG removed the games and with them the chapter's identifiers; this pins what stays: the console's docs
outside code spans and code blocks say predictions and points, never betting."""
import json
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent / "src" / "agentvault_registry"
DOCS = ROOT / "static" / "new_registry_frontend" / "src" / "assets" / "docs"
LOCALES = ROOT / "static" / "new_registry_frontend" / "src" / "i18n" / "locales"
WORD = re.compile(r"\b(?:bets?|betting|bettors?|wagers?|wagering)\b", re.I)


def _prose(text: str) -> str:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)          # fenced blocks (a diagram's node ids, a call's signature)
    return re.sub(r"`[^`\n]*`", " ", text)                      # code spans: identifiers, routes, settings


def _doc_files():
    return sorted(p for p in DOCS.rglob("*.md"))


@pytest.mark.parametrize("path", _doc_files(), ids=lambda p: str(p.relative_to(DOCS)))
def test_the_docs_prose_never_says_betting(path):
    hits = [m.group(0) for m in WORD.finditer(_prose(path.read_text(encoding="utf-8")))]
    assert not hits, f"{path.relative_to(DOCS)} says {sorted(set(hits))} outside code: reword as predictions and points"
