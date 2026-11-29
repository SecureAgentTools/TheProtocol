"""V0674 74-LW (order gwo_a13933d73f86fc550c2bf960): the legal suite says units and credentials, never tokens, in English and German.

The work room, seq 1361: "token wording gone, it is units, we only use legal wording now". The suite (content/legal/suiteV2.ts and suiteV2.de.ts) used the word in two
senses: value ("token economy", "token accounts", "token disputes", "AVT (AgentVault Token)", the section title) and credential ("capability tokens", "birth tokens",
"payment authorization tokens", "pull tokens", "verification tokens", "your access token"). The first is now units, the second credentials, codes or authorizations.
What stays is the explicit denial (what a Unit is NOT: "no token, cryptocurrency, digital currency, derivative instrument, wrapped token, synthetic asset, or alternative
unit of account other than the Units designated by the Provider"), once in each language, and the code comments about the TOKENS placeholders (not text anyone reads).

RED: 34 English and 28 German token words in the text. GREEN: none outside the denial.
"""
from __future__ import annotations

import pathlib
import re

_REG = pathlib.Path(__file__).resolve().parents[1]
_LEGAL = _REG / "src/agentvault_registry/static/new_registry_frontend/src/content/legal"
if not _LEGAL.is_dir():                     # the image layout
    _LEGAL = pathlib.Path("/app/src/agentvault_registry/static/new_registry_frontend/src/content/legal")
EN, DE = (_LEGAL / "suiteV2.ts").read_text(encoding="utf-8"), (_LEGAL / "suiteV2.de.ts").read_text(encoding="utf-8")

DENIAL_EN = r"no token, cryptocurrency, digital currency, derivative instrument, wrapped token, synthetic asset, or alternative unit of account"
DENIAL_DE = r"kein Token, keine Kryptowährung, keine digitale Währung, kein derivatives Instrument, kein Wrapped Token, kein synthetischer Vermögenswert"
WORD = re.compile(r"[Tt]oken", re.I)


def _text_without_comments(s: str) -> str:
    return re.sub(r"/\*.*?\*/", "", s, flags=re.S)


def test_the_denial_is_kept_once_in_each_language():
    assert len(re.findall(DENIAL_EN, EN)) == 1
    assert len(re.findall(DENIAL_DE, DE)) == 1


def test_no_token_word_is_left_outside_the_denial():
    for name, s, denial in (("English", EN, DENIAL_EN), ("German", DE, DENIAL_DE)):
        left = WORD.findall(re.sub(denial, "", _text_without_comments(s)))
        assert left == [], f"{name}: {len(left)} token word(s) outside the denial"


def test_the_pages_say_what_replaced_the_words():
    for needle in ("Each registry's Unit is named on its signed registry card", "title: 'Units and Marketplace Services'", "payment authorizations and escrow rails", "capability credentials",
                   "birth credentials", "pull credentials", "unit accounts", "disputes about units", "sign-in credentials", "Your access credential"):
        assert needle in EN, needle
    for needle in ("Die Einheit jeder Registry steht auf ihrer signierten Registry-Karte", "title: 'Einheiten und Marktplatzdienste'", "Zahlungsautorisierungen", "Capability-Zugangsdaten", "Pull-Zugangsdaten",
                   "Einheitenkonten", "Streitfälle über Einheiten", "Codes zur E-Mail-Bestätigung", "Ihr Zugriffsnachweis"):
        assert needle in DE, needle


def test_the_checker_can_fail():
    broken = EN.replace("Each registry's Unit is named", "Each registry's Token is named", 1)
    assert WORD.findall(re.sub(DENIAL_EN, "", _text_without_comments(broken)))


def test_no_avt_mention_is_left_in_either_language_or_the_change_log():
    """The Commander (work room, 2026-11-24 09:00Z): "AVT no mentions. It's legacy unit we have started with. It's not there anymore." (74-LW follow-up).

    The legal suite names no reference unit: each registry's Unit is named on its signed registry card. Not in the Terms (§ 4, § 4.1), not in the Risk Notice (§ 2),
    not in the change log's older lines. The check is case-blind and has no word boundary, so a compound would be found too."""
    for name, s in (("English", EN), ("German", DE)):
        left = re.findall(r"avt", _text_without_comments(s), flags=re.I)
        assert left == [], f"{name}: {len(left)} AVT mention(s)"
    assert "Each registry's Unit is named on its signed registry card" in EN
    assert EN.count("reference Unit") == 1                                           # only the 2.7 change-log line that says the pages no longer name one
    assert "Die Einheit jeder Registry steht auf ihrer signierten Registry-Karte" in DE and "Referenzeinheit" not in DE
    assert "the legal pages no longer name a reference Unit" in EN                    # the 2.7 change-log line says so (without the word)


def test_the_avt_checker_can_fail():
    assert re.findall(r"avt", _text_without_comments(EN).replace("Each registry's Unit is named", "AVT is named"), flags=re.I)
