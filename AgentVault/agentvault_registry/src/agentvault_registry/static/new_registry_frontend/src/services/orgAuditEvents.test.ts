import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { AUDIT_LABELS, auditLabel, auditSummary } from './orgAuditEvents'

/** V0669 T6 (order gwo_27b42348): the audit tab names every event the registry now writes, and summarises it from ids and key names only. */
const t = (_k: string, fb: string) => fb

describe('the audit tab\'s words', () => {
  it('every organization event type the routers write since T6 has its words', () => {
    // both organization doors write through services/org_audit.audited: the developer door and the agent door (C1); a floor, not a
    // pinned count, so a new decorated route is checked for its words instead of failing the count (T9's room naming was the 24th)
    const types = ['organizations.py', 'org_commission.py'].flatMap((f) => {
      const router = fs.readFileSync(path.resolve(__dirname, '../../../../routers/' + f), 'utf8')
      return [...router.matchAll(/@audited\("(Organization\w+)"/g)].map((m) => m[1])
    })
    expect(types.length).toBeGreaterThanOrEqual(30)
    for (const ty of types) expect(AUDIT_LABELS[ty], ty).toBeTruthy()
  })
  it('the events written before T6 keep theirs', () => {
    for (const ty of ['OrganizationCreated', 'OrganizationMemberJoined', 'OrganizationTreasuryFunded', 'OrganizationOwnershipTransferred']) expect(AUDIT_LABELS[ty], ty).toBeTruthy()
  })
  it('a label is words, never the raw type, and an unknown type shows as itself (a newer registry), never blank', () => {
    expect(auditLabel('OrganizationWorkOrderPosted', t)).toBe('Work order posted')
    expect(auditLabel('OrganizationFutureThing', t)).toBe('OrganizationFutureThing')
  })
  it('every label key is unique (the translate key is the type\'s own)', () => {
    const keys = Object.values(AUDIT_LABELS).map((v) => v[0])
    expect(new Set(keys).size).toBe(keys.length)
  })
})

describe('the audit tab\'s one-line summary', () => {
  it('a settings change shows the key names, never values', () => {
    expect(auditSummary({ event_type: 'OrganizationSettingsChanged', data: { keys: ['console_texts', 'org_spend_ceiling_avt'], by_developer_id: 3 } })).toBe('console_texts, org_spend_ceiling_avt · by dev 3')
  })
  it('a work order, an agent and a team show their ids short', () => {
    const o = auditSummary({ event_type: 'OrganizationWorkOrderPosted', data: { order_id: 'gwo_1234567890abcdef12345678' } })
    expect(o).toBe('order gwo_1234…5678')
    expect(auditSummary({ event_type: 'OrganizationAgentAssigned', data: { agent_did: 'did:theprotocol:eu.theprotocol.cloud:19c1aa48-9c79-4019-8d30' } })).toBe('agent did:thep…8d30')
    expect(auditSummary({ event_type: 'OrganizationTeamCreated', data: { team_id: 't1' } })).toBe('team t1')
  })
  it('the older events read as before', () => {
    expect(auditSummary({ event_type: 'OrganizationMemberRoleChanged', data: { developer_id: 4, old_role: 'member', new_role: 'admin' } })).toBe('dev 4 · member → admin')
  })
  it('an event with no data is an empty line, not an error', () => {
    expect(auditSummary({ event_type: 'OrganizationLogoRemoved' })).toBe('')
  })
})
