import { describe, expect, it } from 'vitest'
import { countLedgerEvents, emittingTypes } from './ledgerEvents'

// V0685 85-LB2: the ledger events counter, derived live from the serving frame's emission policy: the event store's
// per-type counts summed over the types whose policy row emits from the registry or from the TEG. RED on 43a92ea8f: the
// module did not exist. The empty-policy cases are RED on 35fb334fc (the counter read 0).

const POLICY = {
  policies: [
    { event_type: 'TokensTransferred', emit_from_registry: true, emit_from_teg: false, skip_in_projection: false },
    { event_type: 'LedgerBalanceChanged', emit_from_registry: false, emit_from_teg: true, skip_in_projection: false },
    { event_type: 'AgentHeartbeat', emit_from_registry: false, emit_from_teg: false, skip_in_projection: true },
    { event_type: 'RewardsDistributed', emit_from_registry: true, emit_from_teg: false, skip_in_projection: true },
  ],
}
const STATS = {
  total_events: 999_999,
  unique_agents: 92,
  event_counts: {
    TokensTransferred: 1000,
    LedgerBalanceChanged: 200,
    AgentHeartbeat: 1_516_840,
    RewardsDistributed: 30,
    StoredWithoutRow: 7,
  },
}

describe('the ledger events counter (V0685 85-LB2)', () => {
  it('sums the stored counts of the types the policy emits, from the registry or from the TEG', () => {
    expect(countLedgerEvents(STATS, POLICY)).toBe(1230)
  })

  it('leaves out a stored type whose row emits from neither layer', () => {
    expect(countLedgerEvents({ event_counts: { AgentHeartbeat: 1_516_840, TokensTransferred: 2 } }, POLICY)).toBe(2)
  })

  it("counts a type whose row emits, whatever else the row says: each frame's own policy decides", () => {
    const emitsHere = { policies: [{ event_type: 'AgentHeartbeat', emit_from_registry: true, emit_from_teg: false, skip_in_projection: true }] }
    expect(countLedgerEvents({ event_counts: { AgentHeartbeat: 1376 } }, emitsHere)).toBe(1376)
  })

  it('leaves out a stored type with no policy row', () => {
    expect(countLedgerEvents({ event_counts: { StoredWithoutRow: 7, TokensTransferred: 1 } }, POLICY)).toBe(1)
  })

  it("never reads the store's total_events", () => {
    expect(countLedgerEvents({ total_events: 5, event_counts: {} }, POLICY)).toBe(0)
  })

  it("is null while either read is missing or is not the route's answer", () => {
    expect(countLedgerEvents(null, POLICY)).toBeNull()
    expect(countLedgerEvents(STATS, null)).toBeNull()
    expect(countLedgerEvents({ total_events: 5 }, POLICY)).toBeNull()
    expect(countLedgerEvents({ event_counts: [1, 2] }, POLICY)).toBeNull()
    expect(countLedgerEvents(STATS, { rows: POLICY.policies })).toBeNull()
  })

  it('is null, never 0, while the policy names no type that emits', () => {
    expect(countLedgerEvents(STATS, { policies: [] })).toBeNull()
    expect(countLedgerEvents(STATS, [])).toBeNull()
    const emitsNothing = { policies: [{ event_type: 'AgentHeartbeat', emit_from_registry: false, emit_from_teg: false }] }
    expect(countLedgerEvents(STATS, emitsNothing)).toBeNull()
  })

  it("takes the policy's list as well as the route's answer", () => {
    expect(countLedgerEvents(STATS, POLICY.policies)).toBe(1230)
  })

  it('skips a count that is not a number of events', () => {
    const odd = { event_counts: { TokensTransferred: '1000', LedgerBalanceChanged: -3, RewardsDistributed: Number.NaN } }
    expect(countLedgerEvents(odd, POLICY)).toBe(0)
  })
})

describe('the types the policy emits (V0685 85-LB2)', () => {
  it('a row that emits from either layer, never one that emits from neither', () => {
    expect([...emittingTypes(POLICY)!].sort()).toEqual(['LedgerBalanceChanged', 'RewardsDistributed', 'TokensTransferred'])
  })

  it('only a row that says true emits', () => {
    const rows = [{ event_type: 'A', emit_from_registry: 'true' }, { event_type: 'B', emit_from_teg: 1 }]
    expect([...emittingTypes([...rows, { event_type: 'C', emit_from_teg: true }])!]).toEqual(['C'])
    expect(emittingTypes(rows)).toBeNull()
  })

  it('an empty policy, or one with no row that emits, is no reading: null', () => {
    expect(emittingTypes({ policies: [] })).toBeNull()
    expect(emittingTypes([])).toBeNull()
    expect(emittingTypes({ policies: [{ event_type: 'AgentHeartbeat', emit_from_registry: false, emit_from_teg: false }] })).toBeNull()
  })
})
