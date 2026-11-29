// V0677 77-W3 (design 6, part W3): who may release or reject a contract's milestone from the desk. The registry decides again (routers/contracts_v2.py: only the
// client; a reject turns the contract into a dispute); this never offers what the acting identity may not do.
import { describe, expect, it } from 'vitest'
import { MILESTONE_REJECT_MAX, milestoneDoors, milestoneRejectReady } from './milestoneDoors'

const CLIENT = 'did:theprotocol:eu.test:client'
const c = (over: Record<string, any> = {}) => ({ id: 'ctr_1', status: 'in_progress', client_did: CLIENT, provider_did: 'did:theprotocol:x:p', origin_surface: 'direct', replica: false, ...over }) as any
const m = (status = 'submitted') => ({ seq: 1, title: 'M', amount: '40', status }) as any

describe("a milestone's doors", () => {
  it('the client acting, on a handed-in milestone of a live contract: release and reject', () => {
    expect(milestoneDoors(c(), m(), CLIENT)).toEqual({ release: true, reject: true, why: null })
  })
  it('anyone else, or nobody acting: no door, and the reason says which', () => {
    expect(milestoneDoors(c(), m(), 'did:theprotocol:x:p')).toEqual({ release: false, reject: false, why: 'not_client' })
    expect(milestoneDoors(c(), m(), null)).toEqual({ release: false, reject: false, why: 'not_client' })
  })
  it('a milestone not handed in, a contract not live, a replica, an order-born contract: no door', () => {
    expect(milestoneDoors(c(), m('pending'), CLIENT).why).toBe('not_handed_in')
    expect(milestoneDoors(c(), m('released'), CLIENT).why).toBe('not_handed_in')
    expect(milestoneDoors(c({ status: 'disputed' }), m(), CLIENT).why).toBe('not_live')
    expect(milestoneDoors(c({ replica: true }), m(), CLIENT).why).toBe('replica')
    expect(milestoneDoors(c({ origin_surface: 'guild' }), m(), CLIENT).why).toBe('order')
  })
  it("a reject's reason is required, at most the route's 500 characters", () => {
    expect(milestoneRejectReady('')).toBe(false)
    expect(milestoneRejectReady('   ')).toBe(false)
    expect(milestoneRejectReady('the draft misses the payee')).toBe(true)
    expect(milestoneRejectReady('x'.repeat(MILESTONE_REJECT_MAX + 1))).toBe(false)
  })
})
