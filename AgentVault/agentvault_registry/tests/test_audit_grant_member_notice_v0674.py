"""V0674 74-GN: the text and the catalog of the notice an organization's members get when an audit grant opens or ends (no database).

services/audit_grant_notices composes it; services/audit_grants sends it. The database half (who is told, who is not, the member's own
preferences through the real rail) is tests/test_audit_grant_member_notice_v0674_db.py.
"""
from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

from agentvault_registry.services import audit_grant_notices as gn
from agentvault_registry.services import audit_grants as ag
from agentvault_registry.services import notification_catalog as nc

UNTIL = dt.datetime(2026, 12, 7, 9, 30, tzinfo=dt.timezone.utc)


def _grant(**kw):
    base = dict(grantee_developer_id=2, grantee_remote_identity=None, grantee_remote_registry=None,
                purpose="the annual  review\nof the books", expires_at=UNTIL, scope_ref="org-1")
    base.update(kw)
    return SimpleNamespace(**base)


def test_the_two_types_are_in_the_catalog_in_app_and_not_mandatory():
    for key, sev in (("audit.org_grant_opened", "warning"), ("audit.org_grant_ended", "info")):
        t = nc.get_type(key)
        assert t is not None, key
        assert t.category == "security" and t.severity == sev
        assert t.default_enabled == {"inapp": True}, "in-app by default, pushed only by choice"
        assert not t.mandatory, "the member's own preferences must be able to switch it off"
    assert gn.OPENED == "audit.org_grant_opened" and gn.ENDED == "audit.org_grant_ended"


def test_every_read_of_an_organization_grant_has_its_noun_so_the_notice_never_says_less_than_the_grant_allows():
    reads = {r["name"] for r in ag.read_list("organization")}
    needed = reads - gn.NOT_A_NOUN
    assert needed <= set(gn.ORG_READ_NOUNS), f"a read was added without a sentence in the notice: {sorted(needed - set(gn.ORG_READ_NOUNS))}"
    assert set(gn.ORG_READ_NOUNS) <= reads, "a noun names a read the grant no longer has"
    assert gn.NOT_A_NOUN == {"openings"} and "openings" in reads, "the control: the one read left out is a real read"


def test_what_may_be_read_names_each_read_in_both_languages():
    en, de = gn.what_may_be_read()
    for noun_en, noun_de in gn.ORG_READ_NOUNS.values():
        assert noun_en in en and noun_de in de
    assert en != de and "Mitglieder" in de and "members" in en


def test_opened_notice_says_who_what_purpose_until_when_and_where():
    title, body = gn.opened_notice(_grant(), "Audited GmbH", "Anna Auditor (@anna)")
    assert "opened" in title and "eröffnet" in title, "the title carries both languages"
    en, de = body.split("\n\n")
    for part in (en, de):
        assert "Anna Auditor (@anna)" in part and "Audited GmbH" in part
        assert "the annual review of the books" in part, "the purpose, on one line"
        assert "2026-12-07 09:30 UTC" in part
    assert "Settings, Audit access" in en and "Einstellungen, Prüfzugriff" in de
    assert "does not ask for your approval" in en and "nicht verlangt" in de, "it informs; no member can veto"
    assert "members' names and roles" in en and "Namen und Rollen der Mitglieder" in de
    assert "@example" not in body and "mailto" not in body


def test_ended_notice_says_which_way_it_ended():
    t1, b1 = gn.ended_notice(_grant(), "Audited GmbH", "Anna Auditor (@anna)", withdrawn=True)
    t2, b2 = gn.ended_notice(_grant(), "Audited GmbH", "Anna Auditor (@anna)", withdrawn=False)
    assert "withdrawn" in t1 and "widerrufen" in t1 and "closed early" not in t1
    assert "closed early" in t2 and "vorzeitig" in t2 and "withdrawn" not in t2
    for body in (b1, b2):
        en, de = body.split("\n\n")
        assert "Anna Auditor (@anna)" in en and "Audited GmbH" in de and "Settings, Audit access" in en and "Prüfzugriff" in de
    assert "by an owner or admin" in b1 and "by the grantee" in b2, "the sentence names who ended it, not the reason they typed"


def test_the_body_fits_the_feed_and_a_long_purpose_is_cut():
    _t, body = gn.opened_notice(_grant(purpose="x" * 500), "O", "Someone")
    assert len(body) <= gn.BODY_LIMIT and "x" * gn.PURPOSE_SHOWN in body and "x" * (gn.PURPOSE_SHOWN + 1) not in body


def test_grantee_label_names_a_person_or_a_remote_auditor_never_an_address():
    dev = SimpleNamespace(name="Anna Auditor", handle="anna", email="anna@example.org")
    assert gn.grantee_label(_grant(), dev) == "Anna Auditor (@anna)"
    assert gn.grantee_label(_grant(), SimpleNamespace(name="", handle="anna", email="a@x")) == "@anna"
    remote = _grant(grantee_developer_id=None, grantee_remote_identity="did:x:auditor", grantee_remote_registry="Rosa Regulator")
    assert gn.grantee_label(remote) == "did:x:auditor (Rosa Regulator)"
    assert "@example.org" not in gn.grantee_label(_grant(), dev)


def test_until_text_is_utc_and_reads_a_naive_time_as_utc():
    assert gn.until_text(UNTIL) == "2026-12-07 09:30 UTC"
    assert gn.until_text(dt.datetime(2026, 12, 7, 9, 30)) == "2026-12-07 09:30 UTC"
    assert gn.until_text(UNTIL.astimezone(dt.timezone(dt.timedelta(hours=2)))) == "2026-12-07 09:30 UTC"
