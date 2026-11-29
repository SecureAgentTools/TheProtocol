/**
 * V0669 T17 (order gwo_7a9ef3e3; design DESIGN_2026-11-20_B_ORG_COMMISSIONING.md): what the organization's console shows of the agent door.
 * The server has the door (C1: the guild.post_for_org grant, the commissioner on the order's `posted` event, a payout held with the commissioning agent) and its limits
 * (C2: an agent's DID is a key of settings.procurement_limits; procurement_limit_day); the console showed none of it. The rules, pure.
 */
import { describe, expect, it } from 'vitest'
import { COMMISSION_PERMISSION, agentProcurementCap, commissionerOf, dayBudget, heldPayout, holdsCommissionGrant, limitsWith } from './agentDoor'

const DID = 'did:theprotocol:eu.theprotocol.cloud:19c1aa48-9c79-4019-8d30-aaaaaaaaaaaa'

describe('the commissioning grant', () => {
  it('is the guild.post_for_org permission, held by a live grant', () => {
    expect(COMMISSION_PERMISSION).toBe('guild.post_for_org')
    expect(holdsCommissionGrant({ permissions: ['teg.transfer', 'guild.post_for_org'] })).toBe(true)
    expect(holdsCommissionGrant({ permissions: ['guild.bid_for_org'] })).toBe(false)
    expect(holdsCommissionGrant({ permissions: [] })).toBe(false)
    expect(holdsCommissionGrant(null)).toBe(false)
    expect(holdsCommissionGrant(undefined)).toBe(false)
  })
})

describe("an agent's own procurement limit, per order", () => {
  it('its own entry, else the organization default, else unlimited; 0 is unlimited and overrides', () => {
    expect(agentProcurementCap({ procurement_limits: { [DID]: '5' }, procurement_limit_default: '20' }, DID)).toEqual({ text: '5', overridden: true, unlimited: false })
    expect(agentProcurementCap({ procurement_limit_default: '20' }, DID)).toEqual({ text: '20', overridden: false, unlimited: false })
    expect(agentProcurementCap({}, DID)).toEqual({ text: 'Unlimited', overridden: false, unlimited: true })
    expect(agentProcurementCap({ procurement_limits: { [DID]: '0' }, procurement_limit_default: '20' }, DID)).toEqual({ text: 'Unlimited', overridden: true, unlimited: true })
    expect(agentProcurementCap(null, DID)).toEqual({ text: 'Unlimited', overridden: false, unlimited: true })
  })
  it("a member's entry (a developer id) is not the agent's", () => {
    expect(agentProcurementCap({ procurement_limits: { '7': '3' } }, DID).overridden).toBe(false)
  })
})

describe('limitsWith: the whole map the PUT replaces', () => {
  it("sets the agent's entry and keeps every other entry (members' too)", () => {
    expect(limitsWith({ procurement_limits: { '7': '3' } }, DID, '5')).toEqual({ '7': '3', [DID]: '5' })
  })
  it('an empty draft removes the entry (the agent falls back to the default); a number typed in is text', () => {
    expect(limitsWith({ procurement_limits: { [DID]: '5', '7': '3' } }, DID, '')).toEqual({ '7': '3' })
    expect(limitsWith({}, DID, 8 as any)).toEqual({ [DID]: '8' })
  })
  it('does not touch what it was given', () => {
    const s = { procurement_limits: { '7': '3' } }
    limitsWith(s, DID, '1')
    expect(s.procurement_limits).toEqual({ '7': '3' })
  })
})

describe("an order's commissioner", () => {
  it('is the agent that posted it; the developer door names none', () => {
    expect(commissionerOf({ commissioner_did: DID })).toBe(DID)
    expect(commissionerOf({ commissioner_did: null })).toBe('')
    expect(commissionerOf({})).toBe('')
  })
})

describe('a payout held for an administrator', () => {
  it('reads the order row: held, how much, with which agent', () => {
    expect(heldPayout({ payout_held: true, held_payout_amount: '5.85', held_by_did: DID })).toEqual({ held: true, amount: '5.85', by: DID })
    expect(heldPayout({ payout_held: false })).toEqual({ held: false, amount: '', by: '' })
    expect(heldPayout({})).toEqual({ held: false, amount: '', by: '' })
  })
})

describe("the day budget beside what is committed", () => {
  it('with a limit: used, left, and over', () => {
    expect(dayBudget({ limit: '20', committed: '6', window_hours: 24 })).toEqual({ hasLimit: true, limit: '20', committed: '6', left: '14', over: false })
    expect(dayBudget({ limit: '20', committed: '25', window_hours: 24 })).toEqual({ hasLimit: true, limit: '20', committed: '25', left: '0', over: true })
  })
  it('without a limit it still says what is committed', () => {
    expect(dayBudget({ limit: null, committed: '6', window_hours: 24 })).toEqual({ hasLimit: false, limit: '', committed: '6', left: '', over: false })
  })
  it('an answer the server did not give is no budget line at all', () => {
    expect(dayBudget(undefined)).toBeNull()
    expect(dayBudget(null)).toBeNull()
  })
  it('decimals are kept as the server wrote them, trailing zeros trimmed', () => {
    expect(dayBudget({ limit: '10.50', committed: '2.25', window_hours: 24 })).toEqual({ hasLimit: true, limit: '10.5', committed: '2.25', left: '8.25', over: false })
  })
})
