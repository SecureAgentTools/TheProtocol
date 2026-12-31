/**
 * V0690 90-GD (G12): an order's own acts in the desk's side pane. The poster awards, accepts or refuses, and takes a task back; the worker hands in.
 * Each asks as the order's page asks, the order is read again after it, and the desk's list is told.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const POSTER = 'did:theprotocol:eu.test:halden'
const WORKER = 'did:theprotocol:eu.test:clerk'
const h = vi.hoisted(() => ({ guild: {} as Record<string, any>, acting: null as any }))
vi.mock('@/services/api/guild', async (orig) => ({ ...(await orig() as any), guildApi: h.guild }))
vi.mock('@/services/api/contractsV2', async (orig) => ({ ...(await orig() as any), contractsV2Api: { get: vi.fn() } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true, user: { id: 7 }, activeAgent: h.acting }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn() }) }))

import WorkDetail from './WorkDetail.vue'

const item = { key: 'gwo_1', kind: 'order', order_id: 'gwo_1', contract_id: null, replica: false, origin: null, title: 'A task', amount: '20', currency: 'ECU',
  state: { status: 'open', phase: 'open' }, deadline: null, created_at: null,
  parties: { payer: { did: POSTER, name: 'Halden', firm: null, home: { here: true, name: 'EU' } }, provider: null },
  my_role: 'payer', my_parties: [], test: null, relation: null, dispute: null, hold: { state: 'none' } }
const read = (status: string, over: Record<string, any> = {}, bids: any[] = []) => ({
  order: { id: 'gwo_1', title: 'A task', status, bounty: '20', currency: 'ECU', poster_did: POSTER, worker_did: status === 'open' ? null : WORKER, ...over },
  bids, events: [], names: { [WORKER]: 'Harbor Clerk', [POSTER]: 'Halden' },
})
const BID = { id: 7, order_id: 'gwo_1', bidder_did: WORKER, price: '18', eta_seconds: 86400, pitch: 'Today.', status: 'open' }
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
async function pane() {
  const w = mount(WorkDetail, { props: { item: item as any }, global: { stubs: { Icon: true, RouterLink: { props: ['to'], template: '<a><slot /></a>' } } } })
  await flushPromises()
  return w
}

describe("an order's acts in the side pane", () => {
  beforeEach(() => {
    h.acting = { did: POSTER, name: 'Halden' }
    Object.assign(h.guild, { detail: vi.fn(), award: vi.fn().mockResolvedValue({}), verify: vi.fn().mockResolvedValue({}),
      submitWork: vi.fn().mockResolvedValue({}), cancel: vi.fn().mockResolvedValue({}) })
  })

  it('awards from the bids side by side, asks first, reads the order again and tells the list', async () => {
    h.guild.detail.mockResolvedValueOnce(read('open', {}, [BID])).mockResolvedValue(read('awarded', { bounty: '18' }))
    const w = await pane()
    await tid(w, 'bss-choose-7').trigger('click')
    expect(h.guild.award).not.toHaveBeenCalled()
    expect(tid(w, 'bss-ask').text()).toContain('2 ECU come back to you now')
    await tid(w, 'bss-give').trigger('click'); await flushPromises()
    expect(h.guild.award).toHaveBeenCalledWith('gwo_1', 7, 1)
    expect(h.guild.detail).toHaveBeenCalledTimes(2)
    expect(w.emitted('acted')).toHaveLength(1)
    expect(tid(w, 'bss-choose-7').exists()).toBe(false)
  })

  it('accepts a delivery with no star set, after saying what stars are for and asking', async () => {
    h.guild.detail.mockResolvedValue(read('submitted'))
    const w = await pane()
    await tid(w, 'wdp-accept').trigger('click')
    expect(tid(w, 'wdp-stars-why').text()).toContain('Harbor Clerk')
    expect(h.guild.verify).not.toHaveBeenCalled()
    await tid(w, 'wdp-accept').trigger('click')
    expect(tid(w, 'wdp-question').text()).toContain('20 ECU')
    await tid(w, 'wdp-ask-yes').trigger('click'); await flushPromises()
    expect(h.guild.verify).toHaveBeenCalledWith('gwo_1', true, undefined, undefined, undefined)
    expect(w.emitted('acted')).toHaveLength(1)
  })

  it('takes a task back only after the question', async () => {
    h.guild.detail.mockResolvedValue(read('open'))
    const w = await pane()
    await tid(w, 'wdp-take-back').trigger('click')
    expect(h.guild.cancel).not.toHaveBeenCalled()
    expect(tid(w, 'wdp-question').text()).toContain('20 ECU')
    await tid(w, 'wdp-ask-yes').trigger('click'); await flushPromises()
    expect(h.guild.cancel).toHaveBeenCalledWith('gwo_1')
  })

  it('the worker hands in from the pane; nothing is sent without words', async () => {
    h.acting = { did: WORKER, name: 'Harbor Clerk' }
    h.guild.detail.mockResolvedValue(read('awarded'))
    const w = await pane()
    await tid(w, 'wdp-submit').trigger('click'); await flushPromises()
    expect(h.guild.submitWork).not.toHaveBeenCalled()
    await tid(w, 'wdp-submit-text').setValue('the report is attached')
    await tid(w, 'wdp-submit').trigger('click'); await flushPromises()
    expect(h.guild.submitWork).toHaveBeenCalledWith('gwo_1', { text: 'the report is attached' }, undefined)
  })

  it("a refusal is the registry's sentence, and the list is not told", async () => {
    h.guild.detail.mockResolvedValue(read('open'))
    h.guild.cancel.mockRejectedValue(Object.assign(new Error('x'), { response: { status: 409, data: { detail: 'Somebody was chosen meanwhile' } } }))
    const w = await pane()
    await tid(w, 'wdp-take-back').trigger('click')
    await tid(w, 'wdp-ask-yes').trigger('click'); await flushPromises()
    expect(tid(w, 'wdp-order-act-error').text()).toContain('Somebody was chosen meanwhile')
    expect(w.emitted('acted')).toBeUndefined()
  })

  it('another agent of mine posted it: the pane says which one to act as, and offers no act', async () => {
    h.acting = { did: WORKER, name: 'Harbor Clerk' }
    h.guild.detail.mockResolvedValue(read('submitted', { worker_did: 'did:theprotocol:eu.test:other', my_parties: [{ role: 'poster', agent_did: POSTER, name: 'Halden', via: 'agent' }] }))
    const w = await pane()
    expect(tid(w, 'wdp-order-act-as').text()).toBe('Act as Halden to decide on this task.')
    expect(tid(w, 'wdp-accept').exists()).toBe(false)
  })

  it('whoever is no side of a running order is shown no acts', async () => {
    h.acting = { did: 'did:theprotocol:eu.test:stranger', name: 'Stranger' }
    h.guild.detail.mockResolvedValue(read('awarded'))
    const w = await pane()
    expect(tid(w, 'wdp-order-acts').exists()).toBe(false)
  })
})
