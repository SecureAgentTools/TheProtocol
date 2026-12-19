"""V0673 73-D2: the facts the privacy policy's draft section on audit grants states, pinned to the code that keeps them.

The draft (sessionlogs2026/handins_v0673/73-D2.md, the diff beside it) is a legal text for the maintainer's word and is NOT in the console's legal
set: nothing here publishes it. What this file does is the order's rule, "no new promise the code does not keep": each sentence's factual claim is
one assertion below, so a code change that makes a sentence untrue fails here and the text is reopened before it can be published or stay published.

Not repeated: the rules the rail's own tests hold with a real database (an expired, revoked or out-of-scope read refused; an unloggable read
refused with 503; the first read of a day telling the audited side): tests/test_audit_grants_v0671.py and test_audit_grants_v0671_db.py.
"""
from __future__ import annotations

import json

from agentvault_registry import models
from agentvault_registry.background_tasks import audit_retention_worker as retention
from agentvault_registry.services import audit_grants as ag


def test_a_grant_lasts_at_most_thirty_days():                                        # "for at most 30 days"
    assert ag.MAX_DAYS == 30


def test_only_an_organizations_owner_issues_for_it_and_frame_wide_grants_are_two_scopes():   # "the owner of an organization can do the same"
    assert ag.ORG_ISSUING_ROLES == ("owner",)
    assert ag.FRAME_SCOPES == ("frame_money", "frame_compliance")                    # "a platform administrator ... a second factor"
    assert ag.SCOPES == ("developer", "organization", "frame_money", "frame_compliance")


def test_the_closed_lists_of_reads_are_the_ones_the_text_names():                    # "What an auditor can read is a closed list for the scope"
    names = {k: set(v) for k, v in ag.READS.items()}
    # V0683 83-GR: the ledger reads, for the developer and organization scopes only (a grant opened before them does not serve them)
    ledger = {"ledger_search", "ledger_trace", "ledger_findings"}
    assert names["developer"] == {"account", "transactions", "openings"} | ledger
    assert names["organization"] == {"members", "agents", "teams", "trail", "treasury", "work_orders", "release_lines", "content_changes", "openings"} | ledger
    assert names["frame_money"] == {"supply", "balances", "emission_policy"}
    assert names["frame_compliance"] == names["frame_money"] | {"jurisdiction", "regulatory_authorizations", "code_changes"}


def test_what_never_leaves_is_dropped_by_field_name_and_value_shape_and_free_text_is_given_as_written():
    # "The e-mail address of an account, passwords, keys and secrets, two-factor material, tokens and direct messages are never given: they are
    # removed by field name and by the shape of the value. Text you wrote yourself (a description, a note) is given as you wrote it."
    answer = {
        "profile": {"handle": "ada", "email": "ada@example.org", "password": "x", "hashed_password": "y", "totp_secret": "z", "recovery_codes": ["1"]},
        "keys": [{"name": "ci", "plain_api_key": "avreg_" + "a" * 20, "client_secret": "s", "api_key": "k"}],
        "contact": "ada@example.org", "pull": "dpg_" + "b" * 20,
        "tokens": {"access_token": "t", "refresh_token": "r", "payment_token": "p"},
        "note": "write to ada@example.org",                                          # free text: NOT scrubbed, and the draft says so
    }
    out = ag.withheld(answer)
    flat = json.dumps(out)
    for gone in ("avreg_", "dpg_", "hashed_password", "totp_secret", "recovery_codes", "client_secret", "access_token", "refresh_token", "payment_token"):
        assert gone not in flat, gone
    assert "password" not in out["profile"] and "email" not in out["profile"]
    assert out["contact"] == "[withheld]" and out["pull"] == "[withheld]"            # by the shape of the value
    assert out["profile"]["handle"] == "ada"                                          # a handle is not withheld
    assert out["note"] == "write to ada@example.org"                                  # the limit: free text is given as written
    # a direct message: no read of any scope reads chat
    assert not any("chat" in n or "message" in n for reads in ag.READS.values() for n in reads)


def test_the_read_log_records_who_what_when_and_a_fingerprint_never_the_answer():    # "which read, when, who read, how many rows and a fingerprint of the answer, never the answer"
    cols = {c.name for c in models.AuditGrantRead.__table__.columns}
    # V0683 83-GR: and the question a read asked ("what was asked"), never the answer
    # V0686 86-AG: and, for a read under a grant to an auditor of another network, the treaty it was read under (a fact about the grant: the two
    # roots, the treaty's hash and the policy that governs; empty for every other read)
    assert cols == {"id", "grant_id", "read_name", "endpoint", "params_sha256", "question", "rows_returned", "reader_developer_id", "reader_remote",
                    "answer_sha256", "read_at", "cross_root"}
    assert not any(c in cols for c in ("answer", "body", "data", "payload", "result"))
    a = {"x": [1, 2]}
    assert ag.answer_digest(a) == ag.answer_digest({"x": [1, 2]}) and len(ag.answer_digest(a)) == 64 and ag.answer_digest(a) != ag.answer_digest({"x": [1]})


def test_the_read_log_is_kept_twelve_months_and_then_deleted_with_the_other_audit_records():   # "kept 12 months with the other audit records (§ 4.8)"
    assert retention.retention_days() == 365 or retention.retention_days() >= 1       # the cap is the policy's own, set by AUDIT_LOG_RETENTION_DAYS
    tables = {t for t, _c, _aware in retention.EXTRA_TABLES}
    assert "audit_grant_reads" in tables and "audit_openings" in tables
    assert retention.TABLE == "security_audit_logs"                                  # the same worker, the same cap as § 4.8's security and API audit records


def test_the_default_cap_is_365_days(monkeypatch):
    monkeypatch.delenv("AUDIT_LOG_RETENTION_DAYS", raising=False)
    assert retention.retention_days() == 365


def test_the_audited_side_is_told_with_the_notification_types_the_text_relies_on():  # "told when a grant is opened ... and on the first read of each day"
    src = open(ag.__file__, encoding="utf-8").read()
    assert 'audit.grant_received' in src and 'audit.grant_read' in src
    assert "First read today" in src


# ---- 73-D2B: the section is in the legal set now, with the two sentences; each is pinned to what the code does ----
def _legal(name: str) -> str:
    from pathlib import Path
    return (Path(__file__).resolve().parent.parent / "src" / "agentvault_registry" / "static" / "new_registry_frontend" / "src" / "content" / "legal" / name).read_text(encoding="utf-8")


def test_the_section_and_its_two_sentences_are_in_both_languages():
    en, de = _legal("suiteV2.ts"), _legal("suiteV2.de.ts")
    assert "title: '4.11 Audit grants'" in en and "title: '4.11 Prüfberechtigungen'" in de
    # the members' basis (Art. 6 (1) (f)): in the section, naming the organization's members and its auditor
    assert "The names and roles of an organization's members that an organization grant shows: Art. 6 (1) (f) GDPR" in en
    assert "Die Namen und Rollen der Mitglieder einer Organisation, die eine Prüfberechtigung der Organisation zeigt: Art. 6 Abs. 1 lit. f DSGVO" in de
    # the recipients sentence: § 5, naming the auditors a person or an owner grants access to
    assert "title: '5.6 Auditors you grant access to'" in en and "title: '5.6 Prüfer, denen Sie Zugriff gewähren'" in de
    assert "grant access under § 4.11 is a recipient" in en and "nach § 4.11 Zugriff gewähren, ist" in de


def test_members_are_told_when_an_organization_grant_opens_or_ends_and_the_text_says_so():
    # V0674 74-GN: every ACTIVE member is told (the owners and administrators stay the audited side that sees and ends the grant); the privacy text says it
    assert ag.ORG_AUDITED_ROLES == ("owner", "admin")
    en, de = _legal("suiteV2.ts"), _legal("suiteV2.de.ts")
    assert "For an organization's grant, every active member is told when it opens and when it is withdrawn or closed early, in the app and as their notification settings say." in en
    assert "Bei der Prüfberechtigung einer Organisation werden alle aktiven Mitglieder benachrichtigt, wenn sie eröffnet wird und wenn sie widerrufen oder vorzeitig beendet wird, in der App und so, wie ihre Benachrichtigungseinstellungen es vorsehen." in de
    assert "its owners and administrators are told; its other members are not" not in en
    # the behaviour the sentence promises: where the notice module is in this tree (74-GN merged), both catalog types exist and the members are the ones it tells
    import importlib.util
    if importlib.util.find_spec("agentvault_registry.services.audit_grant_notices") is not None:
        from agentvault_registry.services import audit_grant_notices as gn, notification_catalog as nc
        assert nc.get_type(gn.OPENED) is not None and nc.get_type(gn.ENDED) is not None


def test_the_members_a_grant_can_show_are_the_organization_members_read():
    assert "members" in ag.READS["organization"]                                   # "its members (names and roles)"
