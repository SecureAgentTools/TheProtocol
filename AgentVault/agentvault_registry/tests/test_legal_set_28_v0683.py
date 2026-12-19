"""V0683 83-GR: legal set 2.8, the Privacy Policy 2.6 alone (§ 4.11, English and German): an audit grant's three ledger reads and their windows,
the parties outside the grant unnamed in every read of ledger events ("outside party 1, 2"), the question each read asks kept in the read log and
carried on the signed card of an auditor on another registry, and the legal basis for showing another party's part without its name.

Suite rules (Terms § 10.2; sets 2.6 and 2.7 as the pattern): a changed page takes a new version; a document people accept is asked again after the
30-day notice. Set 2.8 changes neither document people accept, so:
  - the set 2.8 and the Privacy Policy 2.6; the Terms (2.6) and the Federation Operator Terms (1.3, accepted under set 2.7) keep their versions,
    and ACCEPTABLE_DOCUMENTS is unchanged, so nobody is asked again;
  - ONE day, in step in both places and in both languages, the Privacy Policy effective on publication (set at the V0683 cut: the production day);
  - the Terms and the Operator Terms keep set 2.7's day, served apart from the set's (documents_effective_label), so the re-acceptance
    notice names the document's own day, never the set's;
  - the daily notice is keyed on each document's own version: a set that changes neither says nothing, and a change to the Operator Terms
    tells the accounts bound by them that have not accepted the version served.
RED on the V0682 tip (a5ab1de62): the set is 2.7, the Privacy Policy 2.5, § 4.11 names no ledger read, and the notice is keyed on the set.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import pathlib
import re

import pytest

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


def label(d: dt.date) -> str:
    return f"{d.day} {d.strftime('%B')} {d.year}"


def test_the_set_is_28_the_privacy_policy_26_and_nothing_people_accept_moves():
    """V0685 moved the set to 2.9 (the Federation Operator Terms 1.4 and the Software License Notice 2.6) and V0686 put the Terms 2.7 and the Risk Notice 2.5
    into it (tests/test_legal_set_29_v0685.py pins them). What set 2.8 fixed of the other pages stays true: the Privacy Policy 2.6, every other page's version."""
    from agentvault_registry.config import settings
    assert (_version(EN, "privacy"), _version(DE, "privacy")) == ("2.6", "2.6")
    assert lv.TOS_VERSION == settings.TOS_VERSION == "2.7" and (_version(EN, "terms"), _version(DE, "terms")) == ("2.7", "2.7")
    assert lv.TERMS_SET_VERSION == "2.9" and lv.ACCEPTABLE_DOCUMENTS["terms"] == "2.7"          # the Terms 2.7 came with set 2.9
    for page, v in (("cookies", "2.4"), ("disclaimer", "2.5"), ("dpa", "2.3"), ("sla", "2.3"), ("evaluation", "1.1"), ("imprint", "2.3")):
        assert _version(EN, page) == v, page


def test_one_day_in_step_the_privacy_policy_effective_on_publication():
    """Set 2.8 was published and took effect on 9 December 2026 (the V0683 production day). Since set 2.9 (V0685) that day has a name of its own,
    PUBLISHED_28, which the Privacy Policy keeps in both languages."""
    pub = dt.date(2026, 12, 9)
    assert _const(EN, "PUBLISHED_28") == label(pub)
    assert re.search(r"effectiveDate: PUBLISHED_28\b", _page(EN, "privacy"))
    assert _const(DE, "PUBLISHED_28_DE") == f"{pub.day}. {MONTHS_DE[pub.month - 1]} {pub.year}"
    assert re.search(r"effectiveDate: PUBLISHED_28_DE\b", _page(DE, "privacy"))
    assert re.search(r"effectiveDate: PUBLISHED_27\b", _page(EN, "cookies"))   # changed in set 2.7, not in 2.8 or 2.9: it keeps 2.7's day (the Risk Notice took set 2.9's)
    assert pub > dt.date(2026, 11, 26)                                          # after set 2.7's publication
    assert dt.date.fromisoformat(lv.PUBLISHED) > pub                                  # and before set 2.9's


def test_the_documents_people_accept_keep_their_own_day_and_the_registry_serves_it():
    from agentvault_registry.routers import legal
    eff27 = dt.date(2026, 12, 26)
    assert label(eff27) == _const(EN, "EFFECTIVE_27")                       # set 2.7's day keeps its name (the change log of 2.7 uses it)
    # the Terms 2.7 and the Operator Terms 1.4 took set 2.9's day (tests/test_legal_set_29_v0685.py): each document is still served with its own
    assert re.search(r"effectiveDate: EFFECTIVE_29\b", _page(EN, "terms")) and lv.TERMS_EFFECTIVE == lv.OPERATOR_TERMS_EFFECTIVE
    cfg = asyncio.run(legal.legal_config())
    assert cfg["documents_version"] == lv.DOCUMENTS_VERSION and cfg["effective_label"] == lv.EFFECTIVE_LABEL
    assert cfg["documents_effective_label"] == {"terms": lv.TERMS_EFFECTIVE_LABEL, "operators": lv.OPERATOR_TERMS_EFFECTIVE_LABEL}
    assert cfg["documents_effective"] == {"terms": lv.TERMS_EFFECTIVE, "operators": lv.OPERATOR_TERMS_EFFECTIVE}


def test_privacy_411_names_the_ledger_reads_their_windows_and_the_unnamed_parties_in_both_languages():
    from agentvault_registry.services import audit_ledger as al
    en, de = _sub(_page(EN, "privacy"), "4.11 Audit grants"), _sub(_page(DE, "privacy"), "4.11 Prüfberechtigungen")
    s31, s7 = al.WINDOW_MAX["ledger_search"].days, al.WINDOW_MAX["ledger_findings"].days
    assert (s31, s7) == (31, 7)
    assert f"a search (by event type, transaction or one of your agents, in a window of at most {s31} days)" in en
    assert "every leg of one of their transactions" in en and f"the ledger's checks over their events (in a window of at most {s7} days)" in en
    assert "the same three ledger reads over its agents and its treasury account" in en
    assert 'reads as "outside party 1", "outside party 2" and so on, the same number within one answer' in en
    assert "(the ledger events of your own agents included)" in en and "the memo of a transfer is not given" in en
    assert "A grant opened before the three ledger reads existed does not give them." in en
    assert f"in einem Zeitraum von höchstens {s31} Tagen" in de and f"in einem Zeitraum von höchstens {s7} Tagen" in de
    assert 'Er erscheint als "outside party 1", "outside party 2" und so weiter, mit derselben Nummer innerhalb einer Antwort' in de
    assert "der Verwendungszweck einer Überweisung wird nicht herausgegeben" in de and "(die Ledger-Ereignisse Ihrer eigenen Agenten eingeschlossen)" in de
    assert al.OUTSIDE == "outside party"                                  # the words the text quotes are the ones the answer carries


def test_privacy_411_says_the_log_keeps_the_question_and_the_card_carries_it():
    en, de = _sub(_page(EN, "privacy"), "4.11 Audit grants"), _sub(_page(DE, "privacy"), "4.11 Prüfberechtigungen")
    assert ("The log records which read, when, who read, the question the read asked (for a ledger read: its window, filters and page, as checked, "
            "with defaults filled in, beside a fingerprint of the question), how many rows and a fingerprint of the answer, never the answer.") in en
    assert ("die Frage des Lesezugriffs (bei einem Ledger-Lesezugriff: Zeitraum, Filter und Seite, wie geprüft, mit eingesetzten Standardwerten, "
            "neben einem Fingerabdruck der Frage)") in de
    assert ", as asked," not in en and "wie gefragt" not in de
    assert "the agent that acts for you and, for a ledger read, its question) and records every card it sends" in en
    assert "und bei einem Ledger-Lesezugriff dessen Frage) und jede gesendete Karte verzeichnet" in de
    assert ("The part another party had in a transaction of an account the grant covers, shown without naming that party: Art. 6 (1) (f) GDPR") in en
    assert "Der Anteil eines anderen Beteiligten an einer Transaktion eines erfassten Kontos, gezeigt ohne seinen Namen: Art. 6 Abs. 1 lit. f DSGVO" in de
    # what set 2.7 said stays (the regulator grant, credentials, every member told)
    assert "A registry can also open such a grant to a regulator frame (Federation Operator Terms § 4.11)" in en
    assert "session and access credentials" in en and "every active member is told when it opens" in en
    assert not re.search(r"\b[Tt]okens?\b|\b[Ss]tak(e|ing)\b|\b[Mm]int(ed|ing)?\b", en)


def test_privacy_411_names_what_keeps_its_name_and_the_one_text_a_grant_never_gives():
    """The text says what the answer does (services/audit_ledger.Names): the frame's own fee and system accounts are named as they are, and the
    memo of a transfer is the one text a person wrote that a grant never gives. In English, in German and in the change log's entry."""
    from agentvault_registry.services import audit_ledger as al
    en, de = _sub(_page(EN, "privacy"), "4.11 Audit grants"), _sub(_page(DE, "privacy"), "4.11 Prüfberechtigungen")
    names = al.Names(["did:theprotocol:eu.theprotocol.cloud:aaaaaaaa-0000-4000-8000-00000000000a"])
    assert al.SYSTEM_ACCOUNTS == frozenset({"teg:system:fee_collector", "system"})
    assert [names(a) for a in sorted(al.SYSTEM_ACCOUNTS)] == sorted(al.SYSTEM_ACCOUNTS)        # the accounts the clause is about keep their names
    assert ('the same number within one answer, and the memo of a transfer is not given. The frame\'s own fee and system accounts keep their '
            'names.') in en
    assert ("mit derselben Nummer innerhalb einer Antwort, und der Verwendungszweck einer Überweisung wird nicht herausgegeben. Die eigenen "
            "Gebühren- und Systemkonten des Frames behalten ihre Namen.") in de
    assert "Text you wrote yourself, such as a description or a note, is given as you wrote it, except a transfer's memo." in en
    assert ("Text, den Sie selbst geschrieben haben, etwa eine Beschreibung oder eine Notiz, wird so herausgegeben, wie Sie ihn geschrieben haben, "
            "außer dem Verwendungszweck einer Überweisung.") in de
    m = re.search(r"number: '2\.8',.*?\n      \},", _page(EN, "changes"), re.S)
    entry = m.group(0).replace("\\'", "'") if m else ""                  # an item is a quoted string: its apostrophe is escaped
    assert entry.count("the frame's own fee and system accounts keep their names") == 2, "the entry's summary and its item"


def test_the_change_log_lists_2_8_first_through_the_one_day():
    changes = _page(EN, "changes")
    assert changes.index("number: '2.8'") < changes.index("number: '2.7'") < changes.index("number: '2.6'")
    m = re.search(r"number: '2\.8',\s*title: `([^`]+)`(.*?)\n      \},", changes, re.S)
    assert m and "Privacy Policy 2.6" in m.group(1) and m.group(1).count("${PUBLISHED_28}") == 2      # set 2.9 lists above it since V0685
    assert "Privacy Policy § 4.11" in m.group(2) and "outside party 1, 2" in m.group(2) and "Nothing is asked again" in m.group(2)
    m27 = re.search(r"number: '2\.7',\s*title: `([^`]+)`", changes)
    assert "${PUBLISHED_27}" in m27.group(1) and "${EFFECTIVE_27}" in m27.group(1)


# ---- the daily notice, keyed on each document's own version ----------------------------------------------------------------------------

class _Redis:
    def __init__(self, kv=None):
        self.kv = dict(kv or {})

    async def get(self, k):
        return self.kv.get(k)

    async def set(self, k, v, **kw):
        self.kv[k] = v
        return True


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return list(self._rows)


class _DB:
    def __init__(self, *answers):
        self.answers, self.sql = list(answers), []

    async def execute(self, stmt, params=None):
        self.sql.append(str(stmt))
        return _Rows(self.answers.pop(0) if self.answers else [])


class _Told(list):
    pass


@pytest.fixture
def told(monkeypatch):
    from agentvault_registry.background_tasks import leader, push_notify
    out, claimed, box = _Told(), set(), {"r": _Redis()}

    async def _redis():
        return box["r"]

    async def _once(key, type_key, devs, **kw):
        if key in claimed:
            return 0
        claimed.add(key)
        out.append((key, type_key, tuple(devs), kw.get("message")))
        return len(list(devs))
    monkeypatch.setattr(leader, "get_redis", _redis)
    monkeypatch.setattr(push_notify, "notify_once", _once)
    out.box = box
    return out


def test_a_set_that_changes_neither_accepted_document_says_nothing(told):
    from agentvault_registry.services import security_notices as sn
    from agentvault_registry.services import legal_acceptance as la
    # the registry had announced the newest set either document took its version in (set 2.7 when 2.8 came; set 2.9 since V0685) under the
    # old mark: the first pass records each document's version and asks nothing, and so does every pass after it
    newest = max(lv.TERMS_SET_VERSION, lv.OPERATOR_TERMS_SET_VERSION, key=la._version_key)
    told.box["r"] = _Redis({sn._LEGAL_MARK: newest})
    db = _DB([(6, "2.5")])
    assert asyncio.run(sn.tell_terms_updated(db)) == 0 and db.sql == [], "the first pass records each document's version and asks nothing"
    assert told.box["r"].kv[sn._DOC_MARKS["terms"]] == lv.TOS_VERSION and told.box["r"].kv[sn._DOC_MARKS["operators"]] == lv.OPERATOR_TERMS_SET_VERSION
    assert asyncio.run(sn.tell_terms_updated(_DB([(6, "2.5")]))) == 0 and told == []
    title = re.search(r"number: '2\.8',\s*title: `([^`]+)`", _page(EN, "changes")).group(1)
    assert "Terms of Service" not in title and "Federation Operator Terms" not in title, "set 2.8 changed neither accepted document"


def test_the_terms_moving_tells_who_accepts_them_again_with_their_own_version_and_day(told):
    from agentvault_registry.services import security_notices as sn
    told.box["r"] = _Redis({sn._DOC_MARKS["terms"]: "2.5", sn._DOC_MARKS["operators"]: lv.OPERATOR_TERMS_SET_VERSION})
    assert asyncio.run(sn.tell_terms_updated(_DB([(6, "2.5"), (7, lv.TOS_VERSION), (8, None)]))) == 2
    (key, type_key, devs, msg), = told
    assert (key, type_key, devs) == (f"legal.terms_updated:terms:{lv.TOS_VERSION}", "legal.terms_updated", (6, 8))
    assert f"Version {lv.TOS_VERSION} of the Terms takes effect on {lv.TERMS_EFFECTIVE_LABEL}" in msg      # since set 2.9 the Terms and the set share one day


def test_the_operator_terms_moving_tells_the_bound_accounts_that_have_not_accepted_them(told):
    from agentvault_registry.services import security_notices as sn
    told.box["r"] = _Redis({sn._DOC_MARKS["terms"]: lv.TOS_VERSION, sn._DOC_MARKS["operators"]: "2.4"})
    # answers in order: operator applications' developers, frame requests' developers, who accepted the served version, who is live
    db = _DB([(11,), (12,)], [(12,), (13,), (None,)], [(12,)], [(11,), (12,), (13,)])
    assert asyncio.run(sn.tell_terms_updated(db)) == 2
    (key, _t, devs, msg), = told
    assert key == f"legal.terms_updated:operators:{lv.OPERATOR_TERMS_SET_VERSION}" and devs == (11, 13)
    assert "Federation Operator Terms" in msg and lv.OPERATOR_TERMS_EFFECTIVE_LABEL in msg
    assert any("operator_applications" in q for q in db.sql) and any("frame_requests" in q for q in db.sql)


def test_each_document_names_the_set_it_took_its_version_in():
    """The daily notice's first pass compares the set this registry last announced (the old mark) with the set in which each document took the
    version served: the newest change-log entry that names the document names that version, and its number is that set."""
    changes = _page(EN, "changes")
    for doc, version, set_version in (("Terms of Service", lv.TOS_VERSION, lv.TERMS_SET_VERSION),
                                      ("Federation Operator Terms", _version(EN, "operators"), lv.OPERATOR_TERMS_SET_VERSION)):
        entries = re.findall(r"number: '([0-9.]+)',\s*title: `[^`]*\(([^`]*)\)`", changes)
        number, names = next((n, t) for n, t in entries if doc in t)
        assert number == set_version and f"{doc} {version}" in names, (doc, number, names)


@pytest.mark.parametrize("old", ["2.6", None], ids=["an older set", "no old mark"])
def test_a_registry_that_never_announced_the_versions_served_announces_them_on_its_first_pass(told, old):
    from agentvault_registry.services import security_notices as sn
    told.box["r"] = _Redis({sn._LEGAL_MARK: old} if old else {})
    # answers in order: who accepts the Terms again; operator applications' developers, frame requests', who accepted the served version, who is live
    db = _DB([(6, "2.5"), (7, lv.TOS_VERSION)], [(11,)], [], [], [(11,)])
    assert asyncio.run(sn.tell_terms_updated(db)) == 2
    assert [(k, d) for (k, _t, d, _m) in told] == [(f"legal.terms_updated:terms:{lv.TOS_VERSION}", (6,)),
                                                    (f"legal.terms_updated:operators:{lv.OPERATOR_TERMS_SET_VERSION}", (11,))]
    kv = told.box["r"].kv
    assert (kv[sn._DOC_MARKS["terms"]], kv[sn._DOC_MARKS["operators"]]) == (lv.TOS_VERSION, lv.OPERATOR_TERMS_SET_VERSION)


def test_a_registry_that_announced_the_newest_set_seeds_both_marks_and_says_nothing(told):
    """Set 2.7 was the newest set either document took its version in until V0685; since set 2.9 (the Operator Terms 1.4) a registry that announced
    2.7 tells the bound accounts (tests/test_legal_set_29_v0685.py), and one that announced 2.9 or later seeds both marks silently."""
    from agentvault_registry.services import legal_acceptance as la
    from agentvault_registry.services import security_notices as sn
    newest = max(lv.TERMS_SET_VERSION, lv.OPERATOR_TERMS_SET_VERSION, key=la._version_key)
    for old in (newest, "2.10"):
        told.box["r"] = _Redis({sn._LEGAL_MARK: old})
        db = _DB([(6, "2.5")])
        assert asyncio.run(sn.tell_terms_updated(db)) == 0 and db.sql == [] and told == [], old
        kv = told.box["r"].kv
        assert (kv[sn._DOC_MARKS["terms"]], kv[sn._DOC_MARKS["operators"]]) == (lv.TOS_VERSION, lv.OPERATOR_TERMS_SET_VERSION), old


def test_the_mark_is_set_after_the_notice_so_a_pass_that_fails_before_it_says_it_on_the_next(told):
    from agentvault_registry.services import security_notices as sn

    class _Gone(_DB):
        async def execute(self, stmt, params=None):
            raise RuntimeError("the database is gone")
    told.box["r"] = _Redis({sn._DOC_MARKS["terms"]: "2.5", sn._DOC_MARKS["operators"]: lv.OPERATOR_TERMS_SET_VERSION})
    with pytest.raises(RuntimeError):
        asyncio.run(sn.tell_terms_updated(_Gone()))
    assert told.box["r"].kv[sn._DOC_MARKS["terms"]] == "2.5" and told == []
    assert asyncio.run(sn.tell_terms_updated(_DB([(6, "2.5")]))) == 1
    assert told.box["r"].kv[sn._DOC_MARKS["terms"]] == lv.TOS_VERSION and [k for (k, *_r) in told] == [f"legal.terms_updated:terms:{lv.TOS_VERSION}"]
    assert asyncio.run(sn.tell_terms_updated(_DB([(6, "2.5")]))) == 0 and len(told) == 1
