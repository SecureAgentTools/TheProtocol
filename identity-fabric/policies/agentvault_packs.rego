package agentvault.packs

# THE COMPLIANCE PACKS' CHECKS, AS A MIRROR (V0673 73-P7; DESIGN_2026-11-21_COMPLIANCE_PACKS_ACT.md section 3.7).
#
# An organization's compliance pack carries up to four rules (approval_thresholds, retention, data_residency, reporting), each with a mode of its own,
# and the frame switches the whole feature with COMPLIANCE_PACKS_MODE (off | shadow | enforce). The registry acts on them in Python, deny-only and
# pre-escrow (services/pack_rules.py, compliance_packs.py, pack_report.py), so OPA stays off the request path, as it does for the jurisdiction rail.
# This file holds each rule's SEMANTICS as a second, auditable statement and as the enforce-impact simulator's input (an organization can replay real
# traffic against a candidate pack before it votes the pack into enforce). It is a MIRROR, like the identity policies: nothing calls it on a request, and
# tests/test_pack_rego_mirror_v0673.py runs the Python and this file on the same inputs and refuses a difference.
#
# What a rule does depends on one thing first: its EFFECTIVE mode, the LOWER of the frame's and the rule's own. A rule with no mode of its own reads as
# shadow; a frame value it does not know reads as off. Enforce acts; shadow only counts what it would have done; off reads nothing.
#
# The inputs are the stored rule bodies, as they sit in the organization's settings (compliance_packs.<pack>.<rule>), one per pack that carries the rule:
#   input.frame_mode                       the frame's COMPLIANCE_PACKS_MODE (a string)
#   input.packs                            [{mode, <the rule's own fields>}]
#   hold / would_hold                      approval_thresholds: input.field (payment_amount | contract_amount), input.amount, input.approval_consumed
#   message_expired / would_expire         retention (chat_message_days): input.age_hours of a message, input.timer_hours of its room (null: none)
#   refused / would_refuse                 data_residency (regions): input.far_region (null: the far registry declares none)
#   export_breach                          the card feed's served-log (V0674 74-X25): a row with input.outcome "served" (the card left in full) or "tombstone" (the
#                                          content-free tombstone) to input.far_region; a breach is a card served in full where an enforced pack refuses
#   report_current / report_due / report_overdue   reporting: input.last_end and input.now (seconds; last_end null: never reported), input.interval_days
#
# The retention decisions are for a message already known to sit in a room the organization owns and hosts; the room's scope is the sweeper's query.
# Never in this file: a legal conclusion about a place, a figure, or a call to the registry. Delta-irrelevant: it moves no balance.

import rego.v1

modes := ["off", "shadow", "enforce"]

rank := {"off": 0, "shadow": 1, "enforce": 2}

default frame := "off"

frame := f if {
	f := lower(trim_space(input.frame_mode))
	f in {"shadow", "enforce"}
}

own_mode(p) := m if {
	m := object.get(p, "mode", "")
	m in {"shadow", "enforce"}
}

own_mode(p) := "shadow" if not object.get(p, "mode", "") in {"shadow", "enforce"}

# the lower of the frame's mode and the rule's own
effective_of(p) := modes[min([rank[frame], rank[own_mode(p)]])]

# --- approval_thresholds: an act at or above a threshold is held until an approval for exactly that act is consumed ----------------------------------------
hit_modes := {m |
	some p in input.packs
	is_number(p[input.field])
	input.amount >= p[input.field]
	m := effective_of(p)
	m != "off"
}

# any enforced hit holds the act (the lowest binding threshold decides which, not whether)
default hold := false

hold if {
	"enforce" in hit_modes
	not input.approval_consumed
}

# only shadow hits: the act proceeds and the pack counts what it would have held
default would_hold := false

would_hold if {
	not "enforce" in hit_modes
	"shadow" in hit_modes
}

# --- retention: a message in a room the organization owns goes past the SHORTER of the room's own timer and the pack's window --------------------------------
# the pack's window is the shortest ENFORCED chat_message_days, else the shortest shadow one
live_windows := [{"mode": effective_of(p), "hours": p.chat_message_days * 24} |
	some p in input.packs
	is_number(p.chat_message_days)
	p.chat_message_days > 0
	effective_of(p) != "off"
]

enforced_hours := [w.hours | some w in live_windows; w.mode == "enforce"]

shadow_hours := [w.hours | some w in live_windows; w.mode == "shadow"]

window_mode := "enforce" if count(enforced_hours) > 0

window_mode := "shadow" if {
	count(enforced_hours) == 0
	count(shadow_hours) > 0
}

window_hours := min(enforced_hours) if window_mode == "enforce"

window_hours := min(shadow_hours) if window_mode == "shadow"

has_timer if is_number(input.timer_hours)

expiry_hours := min([window_hours, input.timer_hours]) if has_timer

expiry_hours := window_hours if not has_timer

default message_expired := false

message_expired if {
	window_mode == "enforce"
	input.age_hours > expiry_hours
}

# shadow counts what the pack would newly delete: older than its window and still inside the room's own timer's reach
default would_expire := false

would_expire if {
	window_mode == "shadow"
	input.age_hours > window_hours
	not has_timer
}

would_expire if {
	window_mode == "shadow"
	input.age_hours > window_hours
	has_timer
	input.age_hours <= input.timer_hours
}

# --- data_residency: data goes only to a registry whose declared region a pack names (a country allows its subdivisions; no declaration fails closed) -------
far := lower(trim_space(input.far_region)) if is_string(input.far_region)

region_named(regions) if {
	some r in regions
	rr := lower(trim_space(r))
	rr != ""
	far == rr
}

region_named(regions) if {
	some r in regions
	rr := lower(trim_space(r))
	rr != ""
	startswith(far, concat("", [rr, "-"]))
}

refusing_modes := {m |
	some p in input.packs
	is_array(p.regions)
	m := effective_of(p)
	m != "off"
	not region_named(p.regions)
}

# every enforced pack must allow; shadow packs are asked only when no enforced pack refuses
default refused := false

refused if "enforce" in refusing_modes

default would_refuse := false

would_refuse if {
	not "enforce" in refusing_modes
	"shadow" in refusing_modes
}

# --- exports: the card feed's served-log. A card served IN FULL to a peer an enforced pack does not allow is a breach of the residency rule; a tombstone never is (it is what -----
# the rule asks for). The verifier's pack_exports_coherent judges the same thing from the log's rows; tests/test_pack_rego_mirror_v0673.py holds the two, and the registry's
# own decision, to one answer.
default export_breach := false

export_breach if {
	input.outcome == "served"
	refused
}

# --- reporting: current until a whole interval after the last period's end, due for one more, overdue after that; never reported reads due -------------------
interval_seconds := input.interval_days * 86400

due_at := input.last_end + interval_seconds

overdue_at := input.last_end + (2 * interval_seconds)

default report_current := false

report_current if {
	is_number(input.last_end)
	input.now < due_at
}

default report_due := false

report_due if not is_number(input.last_end)

report_due if {
	is_number(input.last_end)
	input.now >= due_at
	input.now < overdue_at
}

default report_overdue := false

report_overdue if {
	is_number(input.last_end)
	input.now >= overdue_at
}
