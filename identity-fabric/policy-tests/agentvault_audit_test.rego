package agentvault.audit_test

import future.keywords.if

import data.agentvault.audit

ok := {"grant_live": true, "is_grantee": true, "read_in_scope": true, "issuer_holds": true, "method": "GET", "scope_kind": "developer"}

test_a_live_grants_own_read_in_scope_is_allowed if {
    audit.allow with input as ok
}

test_each_condition_alone_refuses if {
    not audit.allow with input as object.union(ok, {"grant_live": false})
    not audit.allow with input as object.union(ok, {"is_grantee": false})
    not audit.allow with input as object.union(ok, {"read_in_scope": false})
    not audit.allow with input as object.union(ok, {"issuer_holds": false})
    not audit.allow with input as object.union(ok, {"method": "POST"})
}

test_missing_input_refuses if {
    not audit.allow with input as {}
}
