"""V0674 74-LG (order gwo_3fdf979855cf9e5ba0d709d5): the regulator role's legal text in the legal suite, English and German (the draft
sessionlogs2026/DRAFT_2026-11-23_REGULATOR_LEGAL_TEXT.md sections A to D; the work room, seq 1361: the draft stands, a lawyer reads later, the word
"tokens" goes: the value is "units"; legal wording only).

Suite rules (Terms § 10.2, the V0667 set 2.6 as the pattern): a material change is a new set; the pages it changes take their own new versions and the
documents people accept (the Terms, the Federation Operator Terms) are asked again after the 30-day notice; the other pages keep their version and date.
  - the set 2.7, the Terms 2.6 (§ 5.13), the Federation Operator Terms 1.3 (§ 4.4, § 4.11), the Privacy Policy 2.5 (§ 4.11) and the Risk Notice 2.4 (§ 9);
  - ONE pair of dates, in step in both places and in both languages (PROVISIONAL: the V0674 cut sets the publication day; the effective day is 30 days after);
  - the paragraphs, as the draft words them; "tokens" in Privacy § 4.11 reads "session and access credentials" (German: "Sitzungs- und Zugangsdaten");
  - the Privacy Policy no longer says an organization's other members are not told (74-GN: every active member is told);
  - the German suite carries Terms, Privacy, Cookies and Risk Notice only (it has no Federation Operator Terms page): the German set gets § 5.13, Privacy § 4.11 and
    the Risk Notice sentence; § 4.4 and § 4.11 of the operator terms are English.
"""
from __future__ import annotations

import datetime as dt
import pathlib
import re

from agentvault_registry.core import legal_versions as lv

_REG = pathlib.Path(__file__).resolve().parents[1]
_LEGAL = _REG / "src/agentvault_registry/static/new_registry_frontend/src/content/legal"
if not _LEGAL.is_dir():                     # the image layout
    _LEGAL = pathlib.Path("/app/src/agentvault_registry/static/new_registry_frontend/src/content/legal")
EN, DE = (_LEGAL / "suiteV2.ts").read_text(encoding="utf-8"), (_LEGAL / "suiteV2.de.ts").read_text(encoding="utf-8")
MONTHS_DE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"]


def _page(text: str, page: str) -> str:
    m = re.search(rf"(?m)^  {page}: \{{\n(.*?)(?=^  [a-zA-Z]+: \{{\n|\Z)", text, re.S)
    assert m, page
    return m.group(1)


def _const(text: str, name: str) -> str:
    m = re.search(rf"(?m)^(?:export )?const {name} = '([^']+)'", text)
    assert m, name
    return m.group(1)


def _sub(page: str, title: str) -> str:
    m = re.search(r"\{ title: '" + re.escape(title) + r"'[^`]*`((?:[^`\\]|\\.)*)`", page)
    assert m, title
    return m.group(1)


def _version(text: str, page: str) -> str:
    return re.search(r"version: '([\d.]+)'", _page(text, page)).group(1)


def test_the_versions_are_the_set_27_in_both_places_and_the_untouched_pages_stay():
    """V0683 moved the set to 2.8 (the Privacy Policy 2.6 alone; tests/test_legal_set_28_v0683.py pins the set, the Privacy Policy and the dates).
    V0685 moved it to 2.9: the Federation Operator Terms 1.4 and the Software License Notice 2.6; V0686 put the Terms 2.7 and the Risk Notice 2.5 into the same
    set (tests/test_legal_set_29_v0685.py pins them). What set 2.7 fixed of its other pages stays true."""
    from agentvault_registry.config import settings
    assert lv.TOS_VERSION == settings.TOS_VERSION == "2.7"                                # the Terms 2.6 came with set 2.7; set 2.9 (V0686) moved them to 2.7
    assert (_version(EN, "terms"), _version(DE, "terms")) == ("2.7", "2.7")
    assert (_version(EN, "disclaimer"), _version(DE, "disclaimer")) == ("2.5", "2.5")     # 2.4 was set 2.7's; set 2.9 put the safety sentence in
    assert lv.ACCEPTABLE_DOCUMENTS["terms"] == "2.7"                                      # the Operator Terms moved again in set 2.9 (1.4)
    for page, v in (("dpa", "2.3"), ("sla", "2.3"), ("evaluation", "1.1"), ("imprint", "2.3")):
        assert _version(EN, page) == v, page                           # every other page keeps its version
    # 74-LW changed the wording of these two (no token word): a changed legal text does not keep a published version number. Neither is an accepted
    # document (ACCEPTABLE_DOCUMENTS: terms, operators, age18), so nobody is asked again; they take effect on publication like the Privacy Policy.
    assert (_version(EN, "cookies"), _version(DE, "cookies")) == ("2.4", "2.4")
    assert set(lv.ACCEPTABLE_DOCUMENTS) == {"terms", "operators", "age18"}


def test_one_pair_of_dates_thirty_days_apart_in_step_and_in_both_languages():
    """V0683 (set 2.8) keeps set 2.7's pair under its own names: the Terms and the Operator Terms take effect on EFFECTIVE_27 (served as their own day,
    core/legal_versions.TERMS_EFFECTIVE), and the pages 2.7 changed and 2.8 did not keep PUBLISHED_27. Set 2.9 (V0685 held, V0686) gives the Terms, the Operator
    Terms, the Risk Notice and the Software License Notice set 2.9's days (tests/test_legal_set_29_v0685.py); the Cookie Policy keeps set 2.7's."""
    pub, eff = dt.date(2026, 11, 26), dt.date(2026, 12, 26)
    assert eff - pub == dt.timedelta(days=30)
    label = lambda d: f"{d.day} {d.strftime('%B')} {d.year}"          # noqa: E731
    assert _const(EN, "PUBLISHED_27") == label(pub) and _const(EN, "EFFECTIVE_27") == label(eff)     # the day set 2.7 took (the change log names it)
    assert re.search(r"effectiveDate: EFFECTIVE_29\b", _page(EN, "terms")) and lv.TERMS_EFFECTIVE == lv.EFFECTIVE   # the Terms 2.7 took set 2.9's day
    assert re.search(r"effectiveDate: LEGAL_PUBLISHED\b", _page(EN, "disclaimer"))                  # the Risk Notice 2.5: on publication
    assert re.search(r"effectiveDate: PUBLISHED_27\b", _page(EN, "cookies"))                        # wording changed in set 2.7 (74-LW), not accepted: effective on publication
    assert re.search(r"effectiveDate: PUBLISHED_27_DE\b", _page(DE, "cookies"))
    assert _const(DE, "EFFECTIVE_27_DE") == f"{eff.day}. {MONTHS_DE[eff.month - 1]} {eff.year}"
    assert _const(DE, "PUBLISHED_27_DE") == f"{pub.day}. {MONTHS_DE[pub.month - 1]} {pub.year}"
    assert re.search(r"effectiveDate: EFFECTIVE_29_DE\b", _page(DE, "terms"))                        # set 2.9's day (tests/test_legal_set_29_v0685.py)
    assert re.search(r"effectiveDate: PUBLISHED_29_DE\b", _page(DE, "disclaimer"))


def test_operator_terms_411_says_what_the_draft_says():
    t = _sub(_page(EN, "operators"), "4.11 Regulator frames and regulatory certificates")
    for part in ("(a) **What a regulator frame is.**", "(b) **What a regulator frame can do.**", "(c) **What a regulatory certificate is.**", "(d) **Who says what.**",
                 "(e) **Using a certificate.**", "(f) **Expiry and withdrawal.**", "(g) **Demonstration regulators.**"):
        assert part in t, part
    for words in ("statutory mandate", "never the official's name", "Provider does not issue, review, approve or warrant", "(Privacy Policy § 4.11)",
                  "never accepted as cover for a regulated act on a production registry", "A withdrawal is the authority's act"):
        assert words in t, words
    s44 = _sub(_page(EN, "operators"), "4.4 Canonical parameters and jurisdiction profile")
    assert s44.endswith("A regulatory certificate signed by a regulator frame (§ 4.11) is that authority's statement, not the Provider's.")


def test_terms_513_in_both_languages():
    en = _sub(_page(EN, "terms"), "5.13 Regulatory certificates on a registry\\'s card")
    assert "statements signed by a regulator frame" in en and "Federation Operator Terms § 4.11" in en
    assert "not a statement, licence, approval or warranty by the Provider" in en and "marked as a demonstration carries no regulatory meaning" in en
    de = _sub(_page(DE, "terms"), "5.13 Regulatorische Zertifikate auf der Karte einer Registry")
    assert "Aufsichts-Frame" in de and "Bedingungen für Föderationsbetreiber § 4.11" in de
    assert "keine Erklärung, Lizenz, Genehmigung oder Gewährleistung des Anbieters" in de and "keine regulatorische Bedeutung" in de


def test_privacy_411_names_the_regulator_grant_says_credentials_and_tells_the_members():
    en, de = _sub(_page(EN, "privacy"), "4.11 Audit grants"), _sub(_page(DE, "privacy"), "4.11 Prüfberechtigungen")
    assert "A registry can also open such a grant to a regulator frame (Federation Operator Terms § 4.11)" in en
    assert "A certificate names the deciding official's role, never a person." in en
    assert "Eine Registry kann eine solche Prüfberechtigung auch einem Aufsichts-Frame eröffnen (Bedingungen für Föderationsbetreiber § 4.11)" in de
    assert "Ein Zertifikat nennt die Rolle des entscheidenden Amtsträgers, niemals eine Person." in de
    assert "two-factor material, session and access credentials and direct messages are never given" in en and "tokens" not in en
    assert "Sitzungs- und Zugangsdaten und Direktnachrichten werden niemals herausgegeben" in de and "Tokens" not in de
    assert "every active member is told when it opens and when it is withdrawn or closed early" in en and "its other members are not" not in en
    assert "alle aktiven Mitglieder benachrichtigt" in de and "ihre übrigen Mitglieder nicht" not in de


def test_the_risk_notice_has_the_one_sentence_in_both_languages():
    en = re.search(r"title: 'No advice, no guarantees of fitness',\n        content: `([^`]*)`", _page(EN, "disclaimer")).group(1)
    de = re.search(r"title: 'Keine Beratung, keine Eignungsgarantie',\n        content: `([^`]*)`", _page(DE, "disclaimer")).group(1)
    assert en.endswith("A regulatory certificate shown on a registry's card is the issuing authority's statement for what it names; it can end or be withdrawn, and the Provider does not warrant it.")
    assert de.endswith("es kann enden oder zurückgezogen werden, und der Anbieter gewährleistet es nicht.")


def test_the_change_log_lists_2_7_first_with_its_dates_through_the_pair():
    changes = _page(EN, "changes")
    assert changes.index("number: '2.7'") < changes.index("number: '2.6'")
    m = re.search(r"number: '2\.7',\s*title: `([^`]+)`(.*?)\n      \},", changes, re.S)
    assert m and "Terms of Service 2.6" in m.group(1) and "Federation Operator Terms 1.3" in m.group(1)
    assert "${PUBLISHED_27}" in m.group(1) and "${EFFECTIVE_27}" in m.group(1)
    for ref in ("§ 4.11", "§ 4.4", "§ 5.13", "Risk Notice § 9"):
        assert ref in m.group(2), ref
    # 74-LW: the two pages that kept a published version number but changed wording are in the log with their new versions
    assert "Cookie and Browser Storage Policy 2.4" in m.group(2) and "Software License Notice 2.5" in m.group(2)


def test_no_token_word_in_the_new_texts():
    """The console's vocabulary rule applies to legal pages too (units, legal wording only)."""
    new = [_sub(_page(EN, "operators"), "4.11 Regulator frames and regulatory certificates"), _sub(_page(EN, "terms"), "5.13 Regulatory certificates on a registry\\'s card"),
           _sub(_page(DE, "terms"), "5.13 Regulatorische Zertifikate auf der Karte einer Registry")]
    for t in new:
        assert not re.search(r"\b[Tt]okens?\b|\b[Ss]tak(e|ing)\b", t), t[:60]
