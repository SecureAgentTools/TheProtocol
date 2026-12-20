/**
 * V0669 T14 (order gwo_4edace53; design DESIGN_2026-11-20_B_P6_SMALL_FIXES.md section 12, his answer to question 9): a desktop page per Guild order. The order's
 * work view existed on the phone only; the board had a side panel, no page. The page's sections are derived here from GET /guild/orders/{id} (order, bids,
 * events, names), pure, per order state: the order and its spec, the bids, the hand-in, the verification, escrow and settlement, its room, its history.
 */
import { describe, expect, it } from 'vitest'
import { orderSections, orderPagePath } from './guildOrderPage'
import { DISPUTE_PAID, DISPUTE_RETURNED, PAID, RETURNED, SUBMITTED } from './guild/otherNetwork.fixture'

const POSTER = 'did:theprotocol:eu.theprotocol.cloud:poster'
const WORKER = 'did:theprotocol:eu.theprotocol.cloud:worker'
const OTHER = 'did:theprotocol:eu.theprotocol.cloud:other'
const bid = (id: number, status = 'open', did = WORKER) => ({ id, bidder_did: did, price: '4', status, created_at: '2026-11-20T10:00:00Z' })
const ev = (seq: number, t: string, extra: any = {}) => ({ seq, event_type: t, actor_did: POSTER, created_at: `2026-11-20T10:0${seq}:00Z`, ...extra })
const order = (over: any = {}) => ({ id: 'gwo_1', title: 'Ship it', spec: 'what done is', bounty: '10', currency: 'ECU', status: 'open', poster_did: POSTER, worker_did: null, created_at: '2026-11-20T09:00:00Z',
                                      required_skills: ['python'], deadline: '2026-11-21T09:00:00Z', ...over })

describe('the page address', () => {
  it('is /guild/orders/<id>, the id encoded', () => {
    expect(orderPagePath('gwo_1')).toBe('/guild/orders/gwo_1')
    expect(orderPagePath('a/b c')).toBe('/guild/orders/a%2Fb%20c')
  })
})

describe('an OPEN order', () => {
  const s = orderSections({ order: order(), bids: [bid(1), bid(2, 'open', OTHER)], events: [ev(1, 'posted')], names: {} }, POSTER)
  it('names the poster as the viewer and lists the open bids to award', () => {
    expect(s.role).toBe('poster')
    expect(s.bids.open.map((b: any) => b.id)).toEqual([1, 2])
    expect(s.bids.awarded).toBeNull()
  })
  it('has no hand-in, no verification and holds the bounty in escrow', () => {
    expect(s.handIn.state).toBe('none')
    expect(s.verification.state).toBe('not-yet')
    expect(s.money).toMatchObject({ outcome: 'held', escrowed: '10' })
  })
  it('carries the spec, the skills and the deadline', () => {
    expect(s.spec).toBe('what done is')
    expect(s.skills).toEqual(['python'])
    expect(s.deadline).toBe('2026-11-21T09:00:00Z')
  })
})

describe('an AWARDED order', () => {
  const s = orderSections({ order: order({ status: 'awarded', worker_did: WORKER }), bids: [bid(1, 'awarded'), bid(2, 'rejected', OTHER)], events: [ev(1, 'posted'), ev(2, 'awarded')], names: {} }, WORKER)
  it('names the awarded bid and the viewer as the worker', () => {
    expect(s.role).toBe('worker')
    expect(s.bids.awarded?.id).toBe(1)
    expect(s.bids.open).toEqual([])
  })
  it('waits for the hand-in, the bounty still escrowed', () => {
    expect(s.handIn.state).toBe('none')
    expect(s.verification.state).toBe('not-yet')
    expect(s.money.outcome).toBe('held')
  })
})

describe('a SUBMITTED order', () => {
  const o = order({ status: 'submitted', worker_did: WORKER, deliverable: { text: 'done', commits: [{ repo: 'r', commit: 'abc1234' }] } })
  it('shows the hand-in to a party and waits on the poster\'s verification', () => {
    const s = orderSections({ order: o, bids: [bid(1, 'awarded')], events: [ev(1, 'posted'), ev(2, 'awarded'), ev(3, 'submitted')], names: {} }, POSTER)
    expect(s.handIn.state).toBe('present')
    expect(s.handIn.deliverable).toEqual({ text: 'done', commits: [{ repo: 'r', commit: 'abc1234' }] })
    expect(s.verification.state).toBe('waiting')
    expect(s.money.outcome).toBe('held')
  })
  it('says the hand-in is withheld from a reader who is not a party', () => {
    const s = orderSections({ order: { ...o, deliverable: null, deliverable_withheld: true, deliverable_keys: ['text'] }, bids: [], events: [], names: {} }, OTHER)
    expect(s.role).toBe('observer')
    expect(s.handIn.state).toBe('withheld')
  })
})

describe('a SETTLED order', () => {
  const s = orderSections({ order: order({ status: 'settled', worker_did: WORKER, fee_charged: '0.25', settled_at: '2026-11-20T12:00:00Z', deliverable: { text: 'done' } }),
                            bids: [bid(1, 'awarded')], events: [ev(1, 'posted'), ev(2, 'awarded'), ev(3, 'submitted'), ev(4, 'verified'), ev(5, 'settled')], names: {} }, POSTER)
  it('is verified and paid: the worker got the bounty less the fee, nothing is held', () => {
    expect(s.verification.state).toBe('accepted')
    expect(s.money).toMatchObject({ outcome: 'paid', fee: '0.25', settledAt: '2026-11-20T12:00:00Z' })
  })
})

describe('a DISPUTED order', () => {
  const s = orderSections({ order: order({ status: 'disputed', worker_did: WORKER, deliverable: { text: 'x' } }), bids: [bid(1, 'awarded')], events: [ev(1, 'posted'), ev(2, 'awarded'), ev(3, 'submitted'), ev(4, 'disputed')], names: {} }, POSTER)
  it('is in dispute with the bounty held until a ruling', () => {
    expect(s.verification.state).toBe('disputed')
    expect(s.money.outcome).toBe('held')
    expect(s.money.note).toBe('dispute')
  })
})

describe('a CANCELLED or EXPIRED order', () => {
  it('refunded to the poster', () => {
    for (const status of ['cancelled', 'expired']) {
      const s = orderSections({ order: order({ status }), bids: [], events: [ev(1, 'posted'), ev(2, status)], names: {} }, POSTER)
      expect(s.money.outcome, status).toBe('refunded')
    }
  })
})

describe('the room and the history', () => {
  it('names the room the order shows in, else none', () => {
    expect(orderSections({ order: order({ announce_conversation_id: 'room-1' }), bids: [], events: [], names: {} }, POSTER).room).toBe('room-1')
    expect(orderSections({ order: order(), bids: [], events: [], names: {} }, POSTER).room).toBeNull()
  })
  it('keeps every event in order, newest last, each with its actor\'s name when the answer has one', () => {
    const s = orderSections({ order: order(), bids: [], events: [ev(2, 'awarded'), ev(1, 'posted')], names: { [POSTER]: 'Ingrid\'s Steward' } }, POSTER)
    expect(s.history.map((e: any) => e.seq)).toEqual([1, 2])
    expect(s.history[0].actor).toBe("Ingrid's Steward")
  })
  it('a viewer with no agent is an observer', () => {
    expect(orderSections({ order: order(), bids: [], events: [], names: {} }, null).role).toBe('observer')
  })
})

describe('session-code review, finding 1: a ruling and a firm are read, not assumed', () => {
  const ruledRead = (extra: any = {}): { order: any; bids: any[]; events: any[] } => ({
    order: { id: 'gwo_1', status: 'settled', worker_did: 'w', poster_did: 'p', bounty: '10', ...extra }, bids: [],
    events: [{ seq: 1, event_type: 'posted' }, { seq: 5, event_type: 'settled', payload: { resolution: 'split', worker: '6', poster: '4' } }],
  })
  it('a settled order with a ruling is ruled, with its split', () => {
    const s = orderSections(ruledRead(), 'p')
    expect(s.verification.state).toBe('ruled')
    expect(s.money.outcome).toBe('ruled')
    expect(s.money.split).toEqual({ worker: '6', poster: '4' })
  })
  it('split_paid (the remote leg of a ruling) is a ruling too', () => {
    const r = ruledRead(); r.events[1].payload.resolution = 'split_paid'
    expect(orderSections(r, 'p').verification.state).toBe('ruled')
  })
  it('a settled order whose settled event names no resolution is an acceptance (the control)', () => {
    const r = ruledRead(); r.events[1].payload = { stars: 5 }
    const s = orderSections(r, 'p')
    expect(s.verification.state).toBe('accepted')
    expect(s.money.outcome).toBe('paid')
    expect(s.money.split).toBeNull()
  })
  it('a firm order names its payee: the organization, else the worker', () => {
    const r = ruledRead(); r.events[1].payload = {}
    expect(orderSections({ ...r, order: { ...r.order, payee_org_id: 'org-1' } }, 'p').money.payee).toBe('firm')
    expect(orderSections(r, 'p').money.payee).toBe('worker')
  })
})

// V0687 87-TG: an administrator can end a delivered order nobody can pay. The answers are the registry's own, recorded.
describe('an order an administrator ended', () => {
  it.each([
    ['its bounty went back', RETURNED, 'refunded'], ['its worker was paid', PAID, 'paid'],
    ['a disputed one, its bounty went back', DISPUTE_RETURNED, 'refunded'], ['a disputed one, its worker was paid', DISPUTE_PAID, 'paid'],
  ])('%s: nobody judged the work, no ruling split it, and the reason is read', (_n, read, outcome) => {
    const s = orderSections(read, null)
    expect(s.endedBy).toEqual({ reason: 'the treaty is over' })
    expect(s.verification.state).toBe('undecided')
    expect(s.money).toMatchObject({ outcome, split: null })
  })

  it.each(['settling', 'resolving'])('while the units are still moving (%s) it says so too', (status) => {
    const read = status === 'settling' ? PAID : DISPUTE_PAID
    const s = orderSections({ ...read, order: { ...read.order, status }, events: read.events.slice(0, -1) }, null)
    expect([s.endedBy, s.verification.state, s.money.outcome]).toEqual([{ reason: 'the treaty is over' }, 'undecided', 'held'])
  })

  it('reads the last claim only: an act that failed and was followed by a ruling is a ruling', () => {
    const tried = DISPUTE_PAID.events.slice(0, 6)
    const ruled = [...tried, ev(8, 'resolving', { payload: { via: 'dispute_ruling', note: 'half', worker_share: '0.5' } }),
      ev(9, 'settled', { payload: { resolution: 'split', worker: '5', poster: '5', note: 'half' } })]
    const s = orderSections({ ...DISPUTE_PAID, events: ruled }, null)
    expect([s.endedBy, s.verification.state]).toEqual([null, 'ruled'])
    expect(s.money).toMatchObject({ outcome: 'ruled', split: { worker: '5', poster: '5' } })
  })

  it('is not read into an order that waits again, nor into one another hand ended', () => {
    expect(orderSections({ ...SUBMITTED, events: RETURNED.events }, null).endedBy).toBeNull()
    expect(orderSections({ order: order({ status: 'cancelled' }), bids: [], events: [ev(2, 'cancelled', { payload: { refund: '10', via: 'poster' } })], names: {} }, null).endedBy).toBeNull()
  })
})

describe('an order that ended after its hand-in, and before any', () => {
  it.each(['cancelled', 'expired'])('%s: undecided with a hand-in (withheld or read), ended without one', (status) => {
    const at = (over: any) => orderSections({ order: order({ status, ...over }), bids: [], events: [], names: {} }, null).verification.state
    expect([at({ deliverable: { text: 'done' } }), at({ deliverable_withheld: true }), at({})]).toEqual(['undecided', 'undecided', 'ended'])
  })
})
