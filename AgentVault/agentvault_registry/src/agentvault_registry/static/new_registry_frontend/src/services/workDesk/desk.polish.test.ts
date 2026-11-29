// V0679 79-GP (sessionlogs2026/handins_v0679/79-GP_phase1.md, B3, B5, B6): the desk's rules for what a tab offers, whose name a row shows, and
// how far its deadline is.
import { describe, expect, it } from 'vitest'
import { deadlineWords, kindChipsShown, partyCell, phaseChips } from './desk'

const NOW = Date.parse('2026-11-28T21:30:00Z')
const at = (ms: number) => new Date(NOW + ms).toISOString()
const MIN = 60_000, H = 60 * MIN, D = 24 * H

describe('a deadline says how far it is, never a bare date (B6)', () => {
  it('ahead: minutes, hours, then days', () => {
    expect(deadlineWords(at(25 * MIN), NOW)).toMatchObject({ kind: 'in_min', n: 25, mark: 'soon' })
    expect(deadlineWords(at(3 * H + 10 * MIN), NOW)).toMatchObject({ kind: 'in_h', n: 3, mark: 'soon' })
    expect(deadlineWords(at(30 * H), NOW)).toMatchObject({ kind: 'in_d1', n: 1, mark: null })
    expect(deadlineWords(at(26 * D + 5 * H), NOW)).toMatchObject({ kind: 'in_d', n: 26, mark: null })
  })
  it('past: overdue in the same units, marked past', () => {
    expect(deadlineWords(at(-5 * MIN), NOW)).toMatchObject({ kind: 'over_min', n: 5, mark: 'past' })
    expect(deadlineWords(at(-2 * H), NOW)).toMatchObject({ kind: 'over_h', n: 2, mark: 'past' })
    expect(deadlineWords(at(-1 * D - 3 * H), NOW)).toMatchObject({ kind: 'over_d1', n: 1, mark: 'past' })
    expect(deadlineWords(at(-3 * D), NOW)).toMatchObject({ kind: 'over_d', n: 3, mark: 'past' })
  })
  it('the exact time rides along for the tooltip, in UTC; no deadline is no words', () => {
    expect(deadlineWords('2026-12-01T09:05:00Z', NOW)?.at).toBe('2026-12-01 09:05 UTC')
    expect(deadlineWords(null, NOW)).toBeNull()
    expect(deadlineWords('not a date', NOW)).toBeNull()
  })
})

describe('a tab offers only the filters that can change what it shows (B3)', () => {
  it('the Board and Settled fix their state: no state chips', () => {
    expect(phaseChips('board', [], [])).toEqual([])
    expect(phaseChips('settled', [], [])).toEqual([])
  })
  it('elsewhere every state but Unknown, which shows only when a row or the address carries it', () => {
    expect(phaseChips('my-orders', [], [])).toEqual(['draft', 'offered', 'open', 'agreed', 'delivered', 'settling', 'settled', 'disputed', 'ended'])
    expect(phaseChips('all', ['open', 'unknown'], [])).toContain('unknown')
    expect(phaseChips('my-work', [], ['unknown'])).toContain('unknown')
  })
  it('kind is never offered on the Board (orders only) nor Contracts (contracts only)', () => {
    expect(kindChipsShown('board')).toBe(false)
    expect(kindChipsShown('contracts')).toBe(false)
    expect(kindChipsShown('my-work')).toBe(true)
    expect(kindChipsShown('all')).toBe(true)
  })
})

describe("a row names one party on one line: the poster on the Board, the other side elsewhere (B5)", () => {
  const treasury = { did: 'did:theprotocol:t', name: 'TheProtocol Sessions Treasury', firm: { id: 'o1', name: 'TheProtocol Sessions' }, home: { here: true, name: 'EU' } }
  const lead = { did: 'did:theprotocol:l', name: 'session-lead', firm: null, home: { here: true, name: 'EU' } }
  const reach = { did: 'did:theprotocol:r', name: 'Reach', firm: { id: 'o2', name: 'Reach Ltd' }, home: { here: false, name: 'ASIA' } }
  const order = (over: Record<string, any>) => ({ kind: 'order', state: { status: 'open', phase: 'open' }, bid_count: 3, my_role: null,
    parties: { payer: treasury, provider: null }, ...over }) as any

  it('on the Board the poster, by firm, its home beside it, "yours" when the reader posted it', () => {
    expect(partyCell(order({}), 'board')).toMatchObject({ who: 'TheProtocol Sessions', home: 'EU', yours: false, hover: 'TheProtocol Sessions Treasury' })
    expect(partyCell(order({ my_role: 'payer' }), 'board')).toMatchObject({ who: 'TheProtocol Sessions', yours: true })
    expect(partyCell(order({ parties: { payer: lead, provider: null } }), 'board')).toMatchObject({ who: 'session-lead', home: 'EU' })
  })
  it('on My orders the worker; an open order with none yet says so, with its bids, never a blank', () => {
    expect(partyCell(order({ my_role: 'payer' }), 'my-orders')).toMatchObject({ who: null, noWorker: true, bids: 3 })
    expect(partyCell(order({ my_role: 'payer', parties: { payer: treasury, provider: reach } }), 'my-orders'))
      .toMatchObject({ who: 'Reach Ltd', home: 'ASIA', hover: 'Reach', noWorker: false })
  })
  it('on My work the poster, as everywhere the reader works', () => {
    expect(partyCell(order({ my_role: 'provider', parties: { payer: treasury, provider: reach } }), 'my-work')).toMatchObject({ who: 'TheProtocol Sessions' })
  })
  it('a party with no name is said to be unnamed, never its DID', () => {
    const cell = partyCell(order({ parties: { payer: { did: 'did:theprotocol:x', name: null, firm: null, home: { here: true, name: 'EU' } }, provider: null } }), 'board')
    expect(cell).toMatchObject({ who: null, unnamed: true })
    expect(JSON.stringify(cell)).not.toContain('did:')
  })
})
