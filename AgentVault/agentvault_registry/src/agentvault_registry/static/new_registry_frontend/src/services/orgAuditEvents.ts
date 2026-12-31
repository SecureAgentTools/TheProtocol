/**
 * V0669 T6 (order gwo_27b42348; his note, room seq 6092): the organization's audit tab, in words. The tab lists everything the registry writes under the organization's id
 * (services/organization_service._emit_org_event and services/org_audit.audited): membership, ownership, authority and the treasury before, and since V0669 every other door:
 * the organization's update and settings (the NAMES of the keys changed, never their values), teams and their members, an invitation revoked, the approver flag, the treasury's
 * creation, work orders, agents assigned and unassigned, the logo, an agent's mark and agent requests. Pure: the words come through a translate function.
 */
type T = (key: string, fallback: string) => string

// event type -> [translate key, English]
export const AUDIT_LABELS: Record<string, [string, string]> = {
  OrganizationCreated: ['created', 'Organization created'],
  OrganizationDeleted: ['deleted', 'Organization deleted'],
  OrganizationMemberInvited: ['memberInvited', 'Member invited'],
  OrganizationMemberJoined: ['memberJoined', 'Member joined'],
  OrganizationMemberRemoved: ['memberRemoved', 'Member removed'],
  OrganizationMemberRoleChanged: ['memberRoleChanged', 'Member role changed'],
  OrganizationOwnershipTransferInitiated: ['ownershipInitiated', 'Ownership transfer started'],
  OrganizationOwnershipTransferred: ['ownershipTransferred', 'Ownership transferred'],
  OrganizationOwnershipTransferCancelled: ['ownershipCancelled', 'Ownership transfer cancelled'],
  OrganizationAgentAuthorityBulkApplied: ['authorityApplied', 'Agent authority applied to all agents'],
  OrganizationAgentAuthorityBulkRevoked: ['authorityRevoked', 'Agent authority revoked from all agents'],
  OrganizationTreasuryFunded: ['treasuryFunded', 'Treasury sent units to an agent'],
  OrganizationTreasuryRemitted: ['treasuryRemitted', 'An agent sent units to the treasury'],
  OrganizationTreasurySwept: ['treasurySwept', 'Treasury swept to an agent'],
  // V0669 T6
  OrganizationUpdated: ['updated', 'Organization details changed'],
  OrganizationSettingsChanged: ['settingsChanged', 'Settings changed'],
  OrganizationTeamCreated: ['teamCreated', 'Team created'],
  OrganizationTeamUpdated: ['teamUpdated', 'Team changed'],
  OrganizationTeamDeleted: ['teamDeleted', 'Team deleted'],
  OrganizationTeamMemberAdded: ['teamMemberAdded', 'Member added to a team'],
  OrganizationTeamMemberRemoved: ['teamMemberRemoved', 'Member removed from a team'],
  OrganizationInvitationRevoked: ['invitationRevoked', 'Invitation revoked'],
  OrganizationApproverChanged: ['approverChanged', 'Approver flag changed'],
  OrganizationTreasuryCreated: ['treasuryCreated', 'Treasury created'],
  OrganizationWorkOrderPosted: ['workOrderPosted', 'Work order posted'],
  OrganizationWorkOrderAwarded: ['workOrderAwarded', 'Work order awarded'],
  OrganizationWorkOrderVerified: ['workOrderVerified', 'Work order verified'],
  OrganizationWorkOrderCancelled: ['workOrderCancelled', 'Work order cancelled'],
  // V0691 91-CH: instead of rejecting a delivery
  OrganizationWorkOrderChangesAsked: ['workOrderChangesAsked', 'Changes asked on a work order'],
  OrganizationWorkOrderMoreTime: ['workOrderMoreTime', 'More time given on a work order'],
  // V0691 91-CH2: out of a dispute without a ruling, and a split both sides sign
  OrganizationWorkOrderLetGo: ['workOrderLetGo', 'Dispute of a work order let go'],
  OrganizationWorkOrderProposed: ['workOrderProposed', 'Split proposed on a work order'],
  OrganizationWorkOrderProposalSigned: ['workOrderProposalSigned', 'Proposed split of a work order signed'],
  OrganizationWorkOrderProposalEnded: ['workOrderProposalEnded', 'Proposal on a work order declined or taken back'],
  // V0691 91-BD: an open order pays more or runs longer
  OrganizationWorkOrderRaised: ['workOrderRaised', 'Units added to a work order'],
  OrganizationWorkOrderExtended: ['workOrderExtended', 'Work order given a later date'],
  OrganizationWorkOrderAnswered: ['workOrderAnswered', 'Question on a work order answered'],
  OrganizationWorkOrderWordsRemoved: ['workOrderWordsRemoved', 'Words on a work order\'s question removed'],
  // V0669, the organization's agent door (C1): the room an order shows in, and the two endings of a payout to another registry
  OrganizationWorkOrderRoomNamed: ['workOrderRoomNamed', 'Work order shown in a room'],
  OrganizationWorkOrderPayoutDisputed: ['workOrderPayoutDisputed', 'Work order payout taken to a dispute'],
  OrganizationWorkOrderHeldPayoutEnded: ['workOrderHeldPayoutEnded', 'Held payout ended (paid again or returned)'],
  // V0677 77-H1: the agent door handed a narrowed permit to a hand
  OrganizationDoorPermitIssued: ['doorPermitIssued', 'Agent door permit handed to a hand'],
  OrganizationAgentAssigned: ['agentAssigned', 'Agent assigned'],
  OrganizationAgentUnassigned: ['agentUnassigned', 'Agent unassigned'],
  OrganizationLogoChanged: ['logoChanged', 'Logo changed'],
  OrganizationLogoRemoved: ['logoRemoved', 'Logo removed'],
  OrganizationAgentMarkChanged: ['agentMarkChanged', "An agent's mark changed"],
  OrganizationAgentRequested: ['agentRequested', 'Agent requested'],
  OrganizationAgentRequestAccepted: ['agentRequestAccepted', 'Agent request accepted'],
  OrganizationAgentRequestDeclined: ['agentRequestDeclined', 'Agent request declined'],
  OrganizationAgentRequestWithdrawn: ['agentRequestWithdrawn', 'Agent request withdrawn'],
}

/** The event's words, or its raw type for one this list does not know (a newer registry): never a blank. */
export function auditLabel(type: string, t: T): string {
  const hit = AUDIT_LABELS[type]
  return hit ? t(`organizationDashboardView.audit.types.${hit[0]}`, hit[1]) : type
}

const short = (id: unknown): string => {
  const s = String(id ?? '')
  return s.length > 16 ? `${s.slice(0, 8)}…${s.slice(-4)}` : s
}

/** The event's data in one line: what changed and to whom, from ids and key NAMES only (the registry writes no values here). */
export function auditSummary(ev: { event_type: string; data?: Record<string, any> | null }): string {
  const d = ev.data || {}
  const bits: string[] = []
  if (d.email) bits.push(String(d.email))
  if (d.developer_id != null) bits.push(`dev ${d.developer_id}`)
  if (d.old_role && d.new_role) bits.push(`${d.old_role} → ${d.new_role}`)
  else if (d.role) bits.push(String(d.role))
  if (d.role_slice) bits.push(`slice ${d.role_slice} → ${d.agents} agents`)
  if (d.revoked != null) bits.push(`${d.revoked} revoked`)
  if (d.former_role) bits.push(`was ${d.former_role}`)
  // V0669 T6
  const keys = Array.isArray(d.keys) ? d.keys : Array.isArray(d.fields) ? d.fields : null
  if (keys && keys.length) bits.push(keys.join(', '))
  if (d.team_id) bits.push(`team ${short(d.team_id)}`)
  if (d.order_id || d.oid) bits.push(`order ${short(d.order_id || d.oid)}`)
  if (d.agent_did) bits.push(`agent ${short(d.agent_did)}`)
  if (d.request_id) bits.push(`request ${short(d.request_id)}`)
  if (d.invitation_id) bits.push(`invitation ${short(d.invitation_id)}`)
  if (d.by_agent_did) bits.push(`by agent ${short(d.by_agent_did)}`)
  else if (d.by_developer_id != null) bits.push(`by dev ${d.by_developer_id}`)
  return bits.join(' · ')
}
