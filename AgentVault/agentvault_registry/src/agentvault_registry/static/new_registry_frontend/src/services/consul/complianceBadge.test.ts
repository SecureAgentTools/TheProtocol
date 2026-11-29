import { describe, it, expect } from 'vitest'
import { badgeShort, badgesFor, countsText, rowFor } from './complianceBadge'

/** V0679 79-CDG: the map's compliance badge, from the monitor's own two reads; a failed read is never quiet. */
const entry = (over: Record<string, unknown>) => ({ key: 'x', name: 'x', trust_domain: null, frame: null, tier: 'cloud_operator', currency: 'ECU',
  peer_type: 'cloud_operator', hop_distance: 1, is_local: false, card_software_version: null, card_last_pulled_at: null, capabilities: [],
  match: { names: [], trust_domain: null }, ...over }) as any
const row = (over: Record<string, unknown>) => ({ operator_id: 'x', display_name: 'x', frame: 'EU', role: 'operator', cloud_url: null,
  peer_registry_id: 1, peer_name: 'x', peer_url: null, peer_status: 'ACTIVE', has_compliance_record: true, federation_status: 'federated',
  compliance_score: 100, drift_events_count: 0, consecutive_poll_failures: 0, last_poll_at: null, last_hash_mismatch_at: null,
  quarantine_reason: null, quarantine_since: null, grace_expires: null, admitted_at: null, ...over }) as any
const reading = (check: string, id: string, state: string) => ({ check, subject: { kind: 'peer', id, name: null }, state, saw: {},
  could_not_read: state === 'unreadable' ? 'x: y' : null, since: null, at: null, previous: null })

const ENTRIES = [
  entry({ key: 'eu', name: 'eu', is_local: true, tier: 'sovereign_mainframe' }),
  entry({ key: 'op-amsterdam', name: 'op-amsterdam' }),
  entry({ key: 'asia', name: 'ASIA', tier: 'sovereign_mainframe', match: { names: ['asia'], trust_domain: 'asia.example' } }),
  entry({ key: 'op-shenzhen', name: 'op-shenzhen' }),
  entry({ key: 'stranger', name: 'stranger' }),
]
const CHECKS: any = { master_mode: 'dry_run', enforcement_env_flag: false, is_central_registry_env_flag: true, checks: [
  { name: 'policy_hash', counts: { ok: 3, drift: 0, soon: 0, unreadable: 1, not_applicable: 0 }, subjects: [reading('policy_hash', '3', 'unreadable')] },
  { name: 'licence', counts: { ok: 4, drift: 1, soon: 1, unreadable: 0, not_applicable: 0 },
    subjects: [reading('licence', '2', 'drift'), reading('licence', 'network', 'soon')] },
] }
const OVERVIEW: any = { peers: [
  row({ operator_id: 'op-amsterdam', display_name: 'op-amsterdam', peer_name: 'op-amsterdam', peer_registry_id: 1,
        peer_checks: { at: null, master_mode: 'dry_run', checks: { residency: { mode: 'dry_run', last_cycle: null, counts: { ok: 2, unreadable: 2 } },
                                                                    audit_grants: { mode: 'dry_run', last_cycle: null } } } }),
  row({ operator_id: 'asia', display_name: 'asia', role: 'mainframe', peer_name: 'asia', peer_registry_id: 2 }),
  row({ operator_id: 'op-shenzhen', display_name: 'op-shenzhen', peer_name: 'op-shenzhen', peer_registry_id: 3 }),
] }

describe('the badge per registry', () => {
  it('this registry: its own checks added up; the worst state with its count', () => {
    const b = badgesFor(ENTRIES, CHECKS, OVERVIEW, false)
    expect(b.eu).toMatchObject({ state: 'drift', count: 1, counts: { drift: 1, unreadable: 1, soon: 1 }, source: 'self', peer: null })
  })
  it("a peer: this registry's readings about it, plus the summary its operator answered", () => {
    const b = badgesFor(ENTRIES, CHECKS, OVERVIEW, false)
    expect(b['op-amsterdam']).toMatchObject({ state: 'unreadable', count: 2, source: 'peer_with_summary', peer: 'op-amsterdam' })
    expect(b.asia).toMatchObject({ state: 'drift', count: 1, source: 'peer_without_summary', peer: 'asia' })
    expect(b['op-shenzhen']).toMatchObject({ state: 'unreadable', count: 1, source: 'peer_without_summary' })
    expect(b['op-shenzhen'].title).toContain('it answered no checks summary')
  })
  it('a registry this frame does not poll has no badge; one with no reading in an alarm state is quiet', () => {
    const b = badgesFor(ENTRIES, { ...CHECKS, checks: [] }, OVERVIEW, false)
    expect(b.stranger).toBeUndefined()
    const listed = badgesFor([...ENTRIES, entry({ key: 'op-new', name: 'op-new' })], CHECKS,
                             { peers: [...OVERVIEW.peers, row({ operator_id: 'op-new', peer_name: 'op-new', peer_registry_id: 9, has_compliance_record: false })] } as any, false)
    expect(listed['op-new'], 'a row this frame has not admitted (no compliance record) is not polled: no badge').toBeUndefined()
    expect(b.asia).toMatchObject({ state: 'quiet', count: 0 })
    expect(badgeShort(b.asia)).toBe('ok')
  })
  it('a failed read is unread on every badge, never quiet', () => {
    for (const b of [badgesFor(ENTRIES, CHECKS, OVERVIEW, true), badgesFor(ENTRIES, null, OVERVIEW, false), badgesFor(ENTRIES, CHECKS, null, false)]) {
      expect(Object.values(b).every((x) => x.state === 'unread')).toBe(true)
      expect(badgeShort(b.eu)).toBe('not read')
    }
  })
  it('a peer row found by its name, its match names or its display name; texts', () => {
    expect(rowFor(ENTRIES[2], OVERVIEW.peers)?.operator_id).toBe('asia')
    expect(rowFor(ENTRIES[4], OVERVIEW.peers)).toBeNull()
    expect(countsText({ drift: 1, unreadable: 2, soon: 0 })).toBe('1 drift · 2 unreadable')
    expect(countsText({ drift: 0, unreadable: 0, soon: 0 })).toBe('nothing in drift, soon or unreadable')
  })
})
