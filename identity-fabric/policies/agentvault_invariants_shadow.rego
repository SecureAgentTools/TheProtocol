# FIVE INVARIANTS, MEASURED IN SHADOW BEFORE ANY OF THEM BINDS (V0677 77-OI, 2026-11-25).
#
# From the org room (seq 7040, session-planner's suggestion 7): each of these is already true in the code. Written here as a
# policy, each is asked at its real call site by the registry's opa_invariants.observe_invariant, which runs detached from the
# request, never tightens Python's decision (whatever OPA_ENFORCE says) and counts every disagreement with Python's decision in
# opa_invariant_disagreements_total{invariant, python, opa}. Binding any of them is a later decision, on its own card.
#
# Same package as agentvault_invariants.rego, so each rule answers at agentvault/invariants/<rule>. Default-deny, house style:
# a rule says whether the act is allowed under the invariant; an input it cannot read leaves the rule false.
package agentvault.invariants

import future.keywords.if
import future.keywords.in

# ── O1: an approval's asker never decides it, and a key never decides one ──────────────────────────────────────────
# Python: routers/chat.py decide_approvals refuses an API key (V0653 (w)) and chat_approvals.partition_for_decision skips a
# pending request its decider asked (`own_request`, V0674 74-RA).
# input: {credential: "session" | "api_key", asker_developer_id: int | null, decider_developer_id: int}
default approval_decider_ok := false

approval_decider_ok if {
	input.credential == "session"
	not approval_asker_decides
}

approval_asker_decides if {
	is_number(input.asker_developer_id)
	input.asker_developer_id == input.decider_developer_id
}

# ── O2: a call from a regulator frame writes only its own documents about the registry it calls ──────────────────────
# session-planner's reading (work room seq 1899): on any registry, a caller whose VERIFIED licence carries the regulator role
# may read, and may write only the certificate delivery and the withdrawal push; a read under a live audit grant arrives as a
# POST on the audit-read lane and is named too. Every other non-read from such a caller is what this counts. The caller is
# known by its peer row's verified licence (core/federation_auth.py), never by a header. The list equals the routes the
# regulator's own clients call (services/regulatory_certificates.FEDERATION_PATH, WITHDRAWALS_PATH,
# services/audit_passport.FEDERATION_PATH): a registry test keeps it so.
# input: {caller_is_regulator: bool, method: str, route: str (the matched route's path template)}
default regulator_caller_write_ok := false

regulator_caller_write_ok if {
	input.caller_is_regulator == false
}

regulator_caller_write_ok if {
	upper(input.method) in {"GET", "HEAD", "OPTIONS"}
}

regulator_caller_write_ok if {
	input.caller_is_regulator == true
	[upper(input.method), input.route] in regulator_write_routes
}

regulator_write_routes := {
	["POST", "/api/v1/federation/regulatory-certificates"],
	["POST", "/api/v1/federation/regulatory-certificates/withdrawals"],
	["POST", "/api/v1/federation/audit-read"],
}

# ── O3: an operator's registry never issues units ──────────────────────────────────────────────────────────────────
# Python: the issue route (POST /api/v1/teg/treasury/mint) runs on a sovereign mainframe only (core.mainframe_gate.is_mainframe,
# a cloud operator answers 404 mainframe_only), and the operator's TEG refuses /admin/token/issue. The fact asked here is
# independent of that name allowlist: the registry's own held licence. A registry holding an operator licence (role
# held_operator, issued by its frame) is an operator.
# input: {holds_operator_licence: bool}
default issuance_ok := false

issuance_ok if {
	input.holds_operator_licence == false
}

# ── O4: a payment under a mandate never exceeds its maximum ───────────────────────────────────────────────────────
# Python: services/liability.mandate_limits_refuse (V0658 (o)): an amount above the mandate's max_per_tx, or in another currency
# than it names, is outside the mandate; a limit nobody can read refuses; a limit the action does not carry does not apply.
# Amounts travel as decimal strings, as the mandate stores them.
# input: {amount: str | null, max_per_tx: str | null, currency: str | null, mandate_currency: str | null}
default mandate_payment_ok := false

mandate_payment_ok if {
	mandate_amount_within
	mandate_currency_matches
}

mandate_amount_within if {
	input.max_per_tx == null
}

mandate_amount_within if {
	input.max_per_tx != null
	input.amount == null
}

mandate_amount_within if {
	to_number(input.amount) <= to_number(input.max_per_tx)
}

mandate_currency_matches if {
	not mandate_names_currency
}

mandate_currency_matches if {
	not action_names_currency
}

mandate_currency_matches if {
	upper(input.currency) == upper(input.mandate_currency)
}

mandate_names_currency if {
	is_string(input.mandate_currency)
	input.mandate_currency != ""
}

action_names_currency if {
	is_string(input.currency)
	input.currency != ""
}

# ── O5: an audit-grant read is answered only after its log row exists ────────────────────────────────────────────────
# Python: services/audit_grants.serve_read writes the read's row (and commits it) before it returns the answer; a read that
# cannot be logged answers 503 read_not_logged. The fact asked here is read back from the read log itself, after the commit.
# input: {log_row_exists: bool}
default audit_read_logged_ok := false

audit_read_logged_ok if {
	input.log_row_exists == true
}
