import { describe, it, expect } from 'vitest'
import { checksNeedingALook, isStale, peerChecksAlarm, peerChecksLine, peerChecksRows, peerChecksTotals, rowCounts } from './peerChecks'
import type { PeerChecksSummary } from './peerChecks'

/** V0679 79-CDS (N1): an operator's checks summary as its parent frame shows it: counts only, audit_grants without counts. */
const NOW = new Date('2026-11-28T15:30:00Z')
const S: PeerChecksSummary = {
  at: '2026-11-28T15:02:00Z', master_mode: 'dry_run',
  checks: {
    licence: { mode: 'dry_run', last_cycle: '2026-11-28T15:00:00Z', counts: { ok: 3, drift: 1, soon: 0, unreadable: 0, not_applicable: 0 } },
    residency: { mode: 'dry_run', last_cycle: null, counts: { ok: 1, unreadable: 1 } },
    audit_grants: { mode: 'enforcing', last_cycle: '2026-11-28T14:00:00Z' },
  },
}

describe('the tile line', () => {
  it('adds up the counted checks and leaves out empty states and audit grants', () => {
    expect(peerChecksTotals(S)).toEqual({ ok: 4, drift: 1, soon: 0, unreadable: 1, not_applicable: 0 })
    expect(peerChecksLine(S, '2026-11-28T15:02:00Z', 21600, NOW)).toBe('4 ok · 1 drift · 1 unreadable (read 15:02Z)')
  })
  it('a stale summary says how old it is; no summary is null, never a zero', () => {
    expect(isStale('2026-11-28T02:00:00Z', 21600, NOW)).toBe(true)
    expect(peerChecksLine(S, '2026-11-28T02:00:00Z', 21600, NOW)).toBe('4 ok · 1 drift · 1 unreadable (read 14 h ago, stale)')
    expect(peerChecksLine(null, null, 21600, NOW)).toBeNull()
    expect(peerChecksTotals(undefined)).toBeNull()
    expect(peerChecksLine({ at: null, master_mode: 'off', checks: { audit_grants: { mode: 'off', last_cycle: null } } }, null, 21600, NOW))
      .toBe('no counted readings')
  })
  it('marks a drift or an unreadable reading', () => {
    expect(peerChecksAlarm(S)).toBe(true)
    expect(peerChecksAlarm({ at: null, master_mode: 'dry_run', checks: { licence: { mode: 'dry_run', last_cycle: null, counts: { ok: 2, soon: 1 } } } }))
      .toBe(false)
    expect(peerChecksAlarm(null)).toBe(false)
  })
})

describe('the drawer rows', () => {
  it('one per check in name order; audit grants say their counts are not shared', () => {
    const rows = peerChecksRows(S)
    expect(rows.map((r) => r.name)).toEqual(['audit_grants', 'licence', 'residency'])
    expect(rowCounts(rows[0])).toBe('counts not shared (audit grants)')
    expect(rows[0].countsWithheld).toBe(true)
    expect(rowCounts(rows[1])).toBe('3 ok · 1 drift')
    expect(peerChecksRows(null)).toEqual([])
  })
})

describe("the Command Center's chip", () => {
  it('counts the checks holding a drift or an unreadable reading; an overview it could not read is null', () => {
    const ov: any = { master_mode: 'dry_run', enforcement_env_flag: false, is_central_registry_env_flag: true, checks: [
      { name: 'policy_hash', counts: { ok: 5, drift: 0, soon: 0, unreadable: 1, not_applicable: 0 } },
      { name: 'licence', counts: { ok: 4, drift: 0, soon: 1, unreadable: 0, not_applicable: 0 } },
      { name: 'regulator_withdrawals', counts: { ok: 0, drift: 2, soon: 0, unreadable: 0, not_applicable: 0 } },
      { name: 'audit_grants', counts: null },
    ] }
    expect(checksNeedingALook(ov)).toBe(2)
    expect(checksNeedingALook(null)).toBeNull()
  })
})
