package agentvault.audit

# Mirrors services/audit_grants.py:serve_read (AgentVault, V0671 71-A1, the audit grant).
# A read under an audit grant is allowed only when the grant is live (not revoked, not expired), the caller is its grantee, the read is in
# the grant's scope (its closed list), the issuer still holds the authority it granted, and the request is a GET. Asked beside Python
# (opa_shadow.shadow_check, label audit_grant): in shadow it is only observed; with OPA_ENFORCE it can only refuse more, never grant.
#
# V0683 83-GR: and the read's question (services/audit_ledger.py, policy_facts). A read that takes no question is asked none. A ledger read
# (developer and organization grants only) is asked only its own keys, each value valid, in a window of at most 31 days (findings: 7 days)
# and a page of at most 200 from at most 10,000 in. A registry older than V0683 sends none of these facts and serves no ledger read: its
# reads are judged as before.

import future.keywords.every
import future.keywords.if
import future.keywords.in

default allow = false

allow if {
    input.grant_live == true
    input.is_grantee == true
    input.read_in_scope == true
    input.issuer_holds == true
    input.method == "GET"
    question_ok
}

question_keys := object.get(input, "question_keys", [])

ledger_keys := {
    "ledger_search": {"start", "end", "event_type", "transaction_id", "party", "limit", "offset", "order"},
    "ledger_trace": {"transaction_id"},
    "ledger_findings": {"start", "end"},
}

max_window_seconds := {"ledger_search": 2678400, "ledger_trace": 0, "ledger_findings": 604800}

ledger_scopes := {"developer", "organization"}

question_ok if {
    not input.ledger_read
    count(question_keys) == 0
}

question_ok if {
    input.ledger_read == true
    input.question_valid == true
    input.scope_kind in ledger_scopes
    allowed := ledger_keys[input.read_name]
    every k in question_keys { k in allowed }
    input.window_seconds <= max_window_seconds[input.read_name]
    input.limit <= 200
    input.offset <= 10000
}
