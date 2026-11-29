package agentvault.audit

# Mirrors services/audit_grants.py:serve_read (AgentVault, V0671 71-A1, the audit grant).
# A read under an audit grant is allowed only when the grant is live (not revoked, not expired), the caller is its grantee, the read is in
# the grant's scope (its closed list), the issuer still holds the authority it granted, and the request is a GET. Asked beside Python
# (opa_shadow.shadow_check, label audit_grant): in shadow it is only observed; with OPA_ENFORCE it can only refuse more, never grant.

import future.keywords.if

default allow = false

allow if {
    input.grant_live == true
    input.is_grantee == true
    input.read_in_scope == true
    input.issuer_holds == true
    input.method == "GET"
}
