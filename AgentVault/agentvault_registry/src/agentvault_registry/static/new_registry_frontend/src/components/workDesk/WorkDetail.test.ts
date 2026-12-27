/**
 * V0677 77-W2b (design 6, part W2, its detail half): the work desk's detail pane. It stays in view beside the table and reads, through the shared modules, what
 * the row's order and contract hold: the parties, the money (escrow, fee, a hold by an organization's rule and the approval it waits for), the test and its
 * verdict, the milestones, the bids, one timeline of the order's and the contract's events, the room, the dispute, the receipt. A party by name, never an
 * address or a DID; a read that failed says so in its own section.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ order: null as any, contract: null as any }))
vi.mock('@/services/api/guild', async (orig) => ({ ...(await orig() as any), guildApi: { detail: (...a: any[]) => h.order(...a) } }))
vi.mock('@/services/api/contractsV2', async (orig) => ({ ...(await orig() as any), contractsV2Api: { get: (...a: any[]) => h.contract(...a) } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true, user: { id: 7 }, activeAgent: null }) }))

import WorkDetail from './WorkDetail.vue'
import { DESK_ITEM, PAID, RETURNED } from '@/services/guild/otherNetwork.fixture'

const PAYER = 'did:theprotocol:eu.test:treasury'
const WORKER = 'did:theprotocol:asia.test:reach'
const party = (did: string, name: string | null, firm: string | null, home: string) => ({ did, name, firm: firm ? { id: 'o', name: firm } : null, home: { here: home === 'EU', name: home } })
const item = (over: Record<string, any> = {}) => ({ key: 'gwo_1', kind: 'order', order_id: 'gwo_1', contract_id: null, replica: false, origin: null, title: 'The arch',
  amount: '80', currency: 'ECU', state: { status: 'awarded', phase: 'agreed' }, deadline: '2026-12-01T00:00:00Z', created_at: '2026-11-27T10:00:00Z',
  parties: { payer: party(PAYER, 'Sessions Treasury', 'TheProtocol Sessions', 'EU'), provider: party(WORKER, 'Reach', 'Reach Ltd', 'ASIA') },
  my_role: 'payer', my_parties: [], test: { kind: 'answer-check/v1.0', state: 'agreed' }, relation: null, dispute: null, hold: { state: 'none' }, ...over })
const orderRead = (over: Record<string, any> = {}) => ({
  order: { id: 'gwo_1', title: 'The arch', status: 'awarded', bounty: '80', currency: 'ECU', poster_did: PAYER, worker_did: WORKER, announce_conversation_id: 'conv-1', ...over },
  bids: [{ id: 1, bidder_did: WORKER, price: '80', status: 'awarded' }, { id: 2, bidder_did: 'did:theprotocol:x:other', price: '70', status: 'rejected' }],
  events: [{ seq: 1, event_type: 'posted', actor_did: PAYER, created_at: '2026-11-27T10:00:00Z', payload: {} },
           { seq: 2, event_type: 'awarded', actor_did: PAYER, created_at: '2026-11-27T11:00:00Z', payload: {} }],
})
const mountIt = (it: any) => mount(WorkDetail, { props: { item: it }, global: { stubs: { Icon: true, RouterLink: { props: ['to'], template: '<a :data-to="JSON.stringify(to)"><slot /></a>' } } } })
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)

describe('the detail pane', () => {
  beforeEach(() => { h.order = vi.fn(async () => orderRead()); h.contract = vi.fn() })

  it("an order: both parties by name, the escrow it holds, its bids, its test, its room and its history, never a DID", async () => {
    const w = mountIt(item()); await flushPromises()
    expect(h.order).toHaveBeenCalledWith('gwo_1')
    expect(tid(w, 'wdp-parties').text()).toContain('Sessions Treasury')
    expect(tid(w, 'wdp-parties').text()).toContain('Reach Ltd')
    expect(tid(w, 'wdp-money').text()).toContain('80 ECU')
    expect(tid(w, 'wdp-bids').text()).toContain('Reach')
    expect(tid(w, 'wdp-test').text()).toContain('answer-check/v1.0')
    expect(tid(w, 'wdp-room').attributes('data-to')).toContain('conv-1')
    expect(w.findAll('[data-testid="wdp-event"]')).toHaveLength(2)
    expect(w.text()).not.toContain('did:')
  })

  it('a contract: its milestones, its escrow, its events', async () => {
    h.contract = vi.fn(async () => ({ id: 'ctr_9', status: 'in_progress', currency: 'ECU', total_amount: '100', fee_charged: null, client_did: PAYER, provider_did: WORKER,
      milestones: [{ seq: 1, title: 'Draft', amount: '40', status: 'released', due_at: null }, { seq: 2, title: 'Final', amount: '60', status: 'submitted', due_at: '2026-12-05T00:00:00Z' }],
      events: [{ seq: 1, event_type: 'agreed', actor_did: WORKER, payload: {}, created_at: '2026-11-26T09:00:00Z' }] }))
    const w = mountIt(item({ key: 'ctr_9', kind: 'contract', order_id: null, contract_id: 'ctr_9', amount: '100' })); await flushPromises()
    expect(h.order).not.toHaveBeenCalled()
    const ms = w.findAll('[data-testid="wdp-milestone"]')
    expect(ms).toHaveLength(2)
    expect(ms[1].text()).toContain('Final')
    expect(ms[1].attributes('data-status')).toBe('submitted')
    expect(tid(w, 'wdp-money').text()).toContain('100 ECU')
    expect(w.findAll('[data-testid="wdp-event"]')).toHaveLength(1)
  })

  it('89-CS: a contract partly paid says what is still held and what is paid, not the whole amount', async () => {
    const contract = (over: Record<string, any>) => vi.fn(async () => ({ id: 'ctr_9', status: 'in_progress', currency: 'ECU', total_amount: '100',
      fee_charged: null, client_did: PAYER, provider_did: WORKER, milestones: [], events: [], paid: '40', held: '60', ...over }))
    const money = async (over: Record<string, any> = {}) => {
      h.contract = contract(over)
      const w = mountIt(item({ key: 'ctr_9', kind: 'contract', order_id: null, contract_id: 'ctr_9', amount: '100' })); await flushPromises()
      return tid(w, 'wdp-money').text()
    }
    let text = await money()
    expect(text).toContain('60 ECU held in escrow'); expect(text).toContain('Paid 40 ECU'); expect(text).not.toContain('100 ECU')
    text = await money({ status: 'cancelled', held: '0' })
    expect(text).toContain('Paid 40 ECU'); expect(text).not.toContain('before it was paid')
    text = await money({ status: 'completed', paid: '55', held: '0' })
    expect(text).toContain('Paid 55 ECU'); expect(text).not.toContain('100 ECU')
  })

  it("an order and the contract it opened: one timeline of both, in time order", async () => {
    h.contract = vi.fn(async () => ({ id: 'ctr_1', status: 'in_progress', currency: 'ECU', total_amount: '80', client_did: PAYER, provider_did: WORKER, milestones: [],
      events: [{ seq: 1, event_type: 'agreed', actor_did: WORKER, payload: {}, created_at: '2026-11-27T10:30:00Z' }] }))
    const w = mountIt(item({ contract_id: 'ctr_1' })); await flushPromises()
    const ev = w.findAll('[data-testid="wdp-event"]').map((e) => e.attributes('data-source'))
    expect(ev).toEqual(['order', 'contract', 'order'])
  })

  it('a hold by an organization rule says whose, and what approval it waits for', async () => {
    const w = mountIt(item({ hold: { state: 'held', rule: 'approval_thresholds', org: { id: 'o1', name: 'TheProtocol Sessions' }, approval: { id: 'apr_1', status: 'waiting' } } }))
    await flushPromises()
    expect(tid(w, 'wdp-hold').text()).toContain('TheProtocol Sessions')
    expect(tid(w, 'wdp-hold').text()).toContain('waiting')
  })

  it.each([['went back', RETURNED], ['was paid', PAID]])("work an administrator ended (its bounty %s) reads as judged by nobody, and its worker's network is named (V0687 87-TG)", async (_n, read) => {
    h.order = vi.fn(async () => read)
    const w = mountIt({ ...DESK_ITEM, state: { status: read.order.status, phase: 'settled' } }); await flushPromises()
    expect(tid(w, 'wdp-test').text()).toContain('Handed in, and ended without a decision about it')
    expect(tid(w, 'wdp-test').text()).not.toContain('Accepted')
    expect(tid(w, 'wdp-parties').text()).toContain('Partner Frame (partner.example.net)')
  })

  it("the verdict follows the order's verification: handed in, then accepted", async () => {
    h.order = vi.fn(async () => orderRead({ status: 'submitted' }))
    let w = mountIt(item({ state: { status: 'submitted', phase: 'delivered' } })); await flushPromises()
    expect(tid(w, 'wdp-test').text()).toContain('Handed in: the one who posted it decides')
    h.order = vi.fn(async () => orderRead({ status: 'settled', fee_charged: '0.4', settled_at: '2026-11-28T01:00:00Z' }))
    w = mountIt(item({ state: { status: 'settled', phase: 'settled' } })); await flushPromises()
    expect(tid(w, 'wdp-test').text()).toContain('Accepted')
  })

  it('a settled order is its receipt: paid, the fee, to whom', async () => {
    h.order = vi.fn(async () => orderRead({ status: 'settled', fee_charged: '0.4', settled_at: '2026-11-28T01:00:00Z' }))
    const w = mountIt(item({ state: { status: 'settled', phase: 'settled' } })); await flushPromises()
    expect(tid(w, 'wdp-money').text()).toContain('0.4')
    expect(tid(w, 'wdp-money').text()).toContain('2026-11-28')
  })

  it("a ruling's split, the right way round: so much to the worker, the rest back to the one who posted it", async () => {
    // session-lead's review of faf159d88: a swap of worker and poster passed every test, as no test rendered a ruled order
    h.order = vi.fn(async () => ({ ...orderRead({ status: 'settled', settled_at: '2026-11-28T02:00:00Z' }),
      events: [{ seq: 1, event_type: 'posted', actor_did: PAYER, created_at: '2026-11-27T10:00:00Z', payload: {} },
               { seq: 9, event_type: 'settled', actor_did: PAYER, created_at: '2026-11-28T02:00:00Z', payload: { resolution: 'split', worker: '30', poster: '70' } }] }))
    const w = mountIt(item({ state: { status: 'settled', phase: 'settled' } })); await flushPromises()
    const money = tid(w, 'wdp-money').text()
    expect(money).toContain('30 to the worker')
    expect(money).toContain('70 back')
    expect(money).not.toContain('70 to the worker')
    expect(tid(w, 'wdp-test').text()).toContain('Decided by a ruling')
  })

  it('a read that failed says so in its own section, never an empty one', async () => {
    h.order = vi.fn(async () => { throw Object.assign(new Error('x'), { response: { status: 503, data: { detail: 'the order could not be read' } } }) })
    const w = mountIt(item()); await flushPromises()
    expect(tid(w, 'wdp-order-error').text()).toContain('could not be read')
    expect(tid(w, 'wdp-parties').text()).toContain('Sessions Treasury')          // what the row already holds stays
    expect(tid(w, 'wdp-bids').exists()).toBe(false)
  })

  it('89-CS: whoever reads an order and is no side of its contract sees no contract part and no error', async () => {
    const refused = (status: number) => vi.fn(async () => { throw Object.assign(new Error('x'), { response: { status, data: { detail: status === 403 ? 'Not a party to this contract' : 'the contract could not be read' } } }) })
    h.contract = refused(403)
    let w = mountIt(item({ contract_id: 'ctr_1' })); await flushPromises()
    expect(h.contract).toHaveBeenCalledTimes(1)
    expect(tid(w, 'wdp-contract-error').exists()).toBe(false)
    expect(tid(w, 'wdp-bids').text()).toContain('Reach')                          // the order is there as before
    h.contract = refused(503)                                                     // any other answer still says so
    w = mountIt(item({ contract_id: 'ctr_1' })); await flushPromises()
    expect(tid(w, 'wdp-contract-error').exists()).toBe(true)
  })
})
