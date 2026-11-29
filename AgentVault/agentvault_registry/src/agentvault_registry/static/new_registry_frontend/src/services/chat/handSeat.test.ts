/**
 * V0677 77-H3: a hand in the room's member sheet. A hand (an agent holding its parent's permit for the organization's door) is shown
 * under its parent with its permit's scope and end; where permits are not served here, its seat conveys nothing and says so.
 */
import { describe, expect, it } from 'vitest'
import { handChip, handScope, type HandBlock } from './handSeat'

const t = (_k: string, f: string) => f
const tp = (_k: string, f: string, p: Record<string, unknown>) => f.replace(/\{(\w+)\}/g, (_m, k) => String(p[k]))
const fmt = (iso: string) => `at ${iso.slice(0, 10)}`
const base: HandBlock = { of: 'did:theprotocol:eu.test:lead-1234', of_name: 'session-lead', permit_id: 7, rights: ['post', 'read'],
  orders: [], run: null, ends_at: '2026-11-29T05:00:00+00:00', conveys: true }

describe("a hand's line in the member sheet", () => {
  it('names its parent, by name, or by the tail of its DID', () => {
    expect(handChip(base, tp)).toBe('hand of session-lead')
    expect(handChip({ ...base, of_name: '' }, tp)).toBe('hand of …lead-1234')
  })
  it('says what it may do, on which orders, and until when', () => {
    expect(handScope(base, t, tp, fmt)).toBe('may post, read · on every order of the organization · until at 2026-11-29')
    expect(handScope({ ...base, orders: ['gwo_1', 'gwo_2'] }, t, tp, fmt)).toContain('on 2 named orders')
    expect(handScope({ ...base, run: 'wf_run1' }, t, tp, fmt)).toContain('on run wf_run1')
    expect(handScope({ ...base, ends_at: null }, t, tp, fmt)).not.toContain('until')
  })
  it('a seat that conveys nothing here says so', () => {
    expect(handScope({ ...base, conveys: false }, t, tp, fmt)).toContain('conveys nothing')
  })
})
