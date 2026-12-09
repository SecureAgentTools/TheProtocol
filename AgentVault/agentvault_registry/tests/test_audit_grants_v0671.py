"""V0671 71-A1 (order gwo_bc797b0dc3a1650e20590841): the audit grant's pure rules, without a database (the routes on a REAL Postgres are
tests/test_audit_grants_v0671_db.py): what never leaves an answer, the closed read lists, the switch's default, the read log's place in the retention."""
from __future__ import annotations

from agentvault_registry.services import audit_grants as ag


def test_nothing_secret_or_personal_leaves_an_answer():
    answer = {
        "profile": {"id": 1, "name": "Ada", "email": "ada@example.org", "notification_prefs": {"x": 1}},
        "agents": [{"did": "did:x", "client_id": "c1", "client_secret": "s", "hashed_client_secret": "h"}],
        "api_keys": [{"prefix": "avreg_ab", "scopes": ["*"], "plain_api_key": "avreg_abcdefghijklmnop"}],
        "bootstrap_token": "t", "refresh_token": "r", "totp_secret": "z", "private_key": "k", "developer_email": "x@y.org",
        "note": "avreg_0123456789abcdef", "contact": "someone@example.org", "pem": "-" * 5 + "BEGIN " + "PRIVATE KEY" + "-" * 5 + "\nMII",
        "public_key": "MCowBQYDK2VwAyEA", "payment": "apt_" + "a" * 64,
    }
    out = ag.withheld(answer)
    assert out["profile"] == {"id": 1, "name": "Ada"}
    assert out["agents"] == [{"did": "did:x", "client_id": "c1"}]
    assert out["api_keys"] == [{"prefix": "avreg_ab", "scopes": ["*"]}]       # the metadata stays: a prefix is not a key
    for k in ("bootstrap_token", "refresh_token", "totp_secret", "private_key", "developer_email"):
        assert k not in out
    assert out["note"] == out["contact"] == out["pem"] == out["payment"] == ag.WITHHELD
    assert out["public_key"] == "MCowBQYDK2VwAyEA"


def test_the_read_lists_are_closed_and_named_per_scope():
    assert ag.SCOPES == ("developer", "organization", "frame_money", "frame_compliance")
    # V0671 71-A7: both scopes that can ask for openings read them (sealed, served and logged like every read)
    # V0683 83-GR: a grant serves the list it was opened with; the list of version 1 is the one below, version 2 adds the ledger reads
    assert set(ag.reads_for("developer", 1)) == {"account", "transactions", "openings"}
    assert set(ag.reads_for("organization", 1)) == {"members", "agents", "teams", "trail", "treasury", "work_orders", "release_lines",
                                                    "content_changes", "openings"}
    assert [r["name"] for r in ag.read_list("developer", 1)] == ["account", "transactions", "openings"]
    ledger = {"ledger_search", "ledger_trace", "ledger_findings"}
    assert set(ag.READS["developer"]) == set(ag.reads_for("developer", 1)) | ledger
    assert set(ag.READS["organization"]) == set(ag.reads_for("organization", 1)) | ledger
    # V0671 71-A2: the frame-wide scopes; compliance reads everything money reads, and more
    assert set(ag.READS["frame_money"]) == {"supply", "balances", "emission_policy"}
    assert set(ag.READS["frame_compliance"]) == {"supply", "balances", "emission_policy", "jurisdiction", "regulatory_authorizations", "code_changes"}
    assert ag.read_list("nothing") == []


def test_the_switch_defaults_off(monkeypatch):
    monkeypatch.delenv("AUDIT_GRANTS_MODE", raising=False)
    assert ag.mode() == "off" and not ag.enabled()
    monkeypatch.setenv("AUDIT_GRANTS_MODE", "ON ")
    assert ag.enabled()
    monkeypatch.setenv("AUDIT_GRANTS_MODE", "maybe")
    assert not ag.enabled()


def test_rows_are_counted_from_the_answer():
    assert ag.count_rows([1, 2, 3]) == 3
    assert ag.count_rows({"transactions": [{"id": 1}, {"id": 2}], "agents": [{"did": "x"}], "total": 2, "not_included": ["a", "b", "c"]}) == 2
    assert ag.count_rows({"id": 1}) == 1 and ag.count_rows(None) == 0
    assert ag.params_digest({"b": 1, "a": 2}) == ag.params_digest({"a": 2, "b": 1})


def test_the_read_log_is_purged_with_the_other_audit_records():
    from agentvault_registry.background_tasks import audit_retention_worker as w
    assert ("audit_grant_reads", "read_at", True) in w.EXTRA_TABLES
    sql = str(w.purge_statement_for("audit_grant_reads", "read_at"))
    assert sql.startswith("DELETE FROM audit_grant_reads WHERE id IN (SELECT id FROM audit_grant_reads WHERE \"read_at\" < :cutoff")
    assert str(w.purge_statement()) == str(w.purge_statement_for(w.TABLE, w.TIMESTAMP_COLUMN))    # the main purge keeps its shape


def test_the_notice_types_are_in_the_catalog():
    from agentvault_registry.services.notification_catalog import get_type
    for key in ("audit.grant_issued", "audit.grant_read", "audit.grant_received"):
        t = get_type(key)
        assert t is not None and t.category == "security" and t.default_enabled.get("inapp") is True
