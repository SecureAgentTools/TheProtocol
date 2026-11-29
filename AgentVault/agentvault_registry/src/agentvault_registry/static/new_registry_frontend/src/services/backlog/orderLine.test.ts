/**
 * V0679 79-LO: a Backlog item whose order lapsed says so. The item's read carries its order where it holds one (services/backlog._order_view):
 * live, lapsed or cancelled with its end time, its bounty back or its refund owed, and for a decider the offer to schedule it again. One line
 * says it; an order the read could not find is said so and never reads as still scheduled.
 */
import { describe, expect, it } from 'vitest'
import { orderChip, orderLine, orderLive, scheduleAgain, type BacklogOrder } from './orderLine'

const t = (_k: string, f: string) => f
const tp = (_k: string, f: string, p: Record<string, unknown>) => f.replace(/\{(\w+)\}/g, (_m, k) => String(p[k]))
const fmt = (iso: string) => `at ${iso.slice(0, 16)}`
const ended = (over: Partial<BacklogOrder> = {}): BacklogOrder => ({ id: 'gwo_1', read: true, status: 'expired', live: false, ended: 'lapsed',
  ended_at: '2026-11-27T09:00:00+00:00', refunded: true, refund_owed: false, schedule_again: true, why_not: null, ...over })

describe("a Backlog item's order", () => {
  it('a live order, or no order: no line, and the item reads as its state', () => {
    expect(orderLine({ order: null }, t, tp, fmt)).toBeNull()
    expect(orderLine({}, t, tp, fmt)).toBeNull()                                     // a registry before 79-LO
    expect(orderLine({ order: ended({ live: true, status: 'open', ended: null }) }, t, tp, fmt)).toBeNull()
    expect(orderLive({ order: null })).toBe(true)
    expect(orderLive({ order: ended({ live: true, status: 'open', ended: null }) })).toBe(true)
  })
  it('lapsed or cancelled, with its end time, and whether its bounty is back', () => {
    expect(orderLine({ order: ended() }, t, tp, fmt)).toBe('Its Guild order lapsed at 2026-11-27T09:00; its bounty is back with the treasury.')
    expect(orderLine({ order: ended({ ended: 'cancelled', status: 'cancelled' }) }, t, tp, fmt)).toContain('was cancelled at 2026-11-27T09:00')
    expect(orderLine({ order: ended({ refunded: false, refund_owed: true }) }, t, tp, fmt)).toContain('its refund is still owed')
    expect(orderLive({ order: ended() })).toBe(false)
  })
  it('an order the read could not find is said so, never live', () => {
    const o = ended({ read: false, status: null, live: null, ended: null, ended_at: null, refunded: null, refund_owed: null, schedule_again: false })
    expect(orderLine({ order: o }, t, tp, fmt)).toContain('could not be read')
    expect(orderLive({ order: o })).toBe(false)
  })
  it('a decider is offered to schedule it again; a refund still owed holds the offer with the registry\'s sentence', () => {
    expect(scheduleAgain({ order: ended() })).toEqual({ offer: true, enabled: true, why: null })
    expect(scheduleAgain({ order: ended({ schedule_again: false }) }).offer).toBe(false)
    expect(scheduleAgain({ order: ended({ refunded: false, refund_owed: true, why_not: 'its refund is owed' }) }))
      .toEqual({ offer: true, enabled: false, why: 'its refund is owed' })
    expect(scheduleAgain({ order: null }).offer).toBe(false)
  })
})

// V0679 79-LOF: the state chip's word, one rule for the item page, the tab, the organization's section and the roadmap
describe("the state chip names an order that is not live", () => {
  it('lapsed, cancelled or not read; nothing while live or with no order', () => {
    expect(orderChip({ order: ended() }, t)).toBe('Its order lapsed')
    expect(orderChip({ order: ended({ ended: 'cancelled', status: 'cancelled' }) }, t)).toBe('Its order was cancelled')
    expect(orderChip({ order: ended({ read: false, status: null, live: null, ended: null }) }, t)).toBe('Its order: not read')
    expect(orderChip({ order: ended({ live: true, status: 'open', ended: null }) }, t)).toBeNull()
    expect(orderChip({ order: null }, t)).toBeNull()
  })
})

