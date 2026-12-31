// 90-GD: in the work view nothing is paid, awarded or taken back before the yes, and no star is sent that nobody chose.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ guild: {} as Record<string, any> }))
const ME = 'did:theprotocol:eu.theprotocol.cloud:poster'
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), useRoute: () => ({ path: '/', query: {}, params: {} }) }))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ token: 'tok', isAuthenticated: true, user: { id: 6 }, isAdmin: false, agentToken: 'agent-tok', activeAgent: { did: ME, name: 'Me' } }),
}))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn() }) }))
vi.mock('@/services/api/contractsV2', () => ({ contractsV2Api: { mine: vi.fn(async () => ({ items: [] })), get: vi.fn(async () => ({})) } }))
vi.mock('@/services/api/guild', () => ({ guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({})) }) }))
vi.mock('@/services/api/disputes', () => ({ disputesApi: new Proxy({}, { get: () => vi.fn().mockResolvedValue([]) }) }))
vi.mock('@/services/api/settlements', () => ({ settlementsApi: { list: vi.fn().mockResolvedValue({ settlements: [] }) } }))

import BridgeWorkView from './BridgeWorkView.vue'

const order = (o: Record<string, unknown>) => ({ id: 'gwo_a', title: 'Harbour map', bounty: '100', currency: 'ECU', poster_did: ME, ...o })

async function opened(read: any) {
  h.guild.mine = vi.fn(async () => ({ orders: [read.order] }))
  h.guild.detail = vi.fn(async () => read)
  const w = mount(BridgeWorkView, { props: { show: true, initialTab: 'guild' }, attachTo: document.body, global: { stubs: { Icon: true, DeliveryFields: true } } })
  await flushPromises()
  const page = new DOMWrapper(document.body)   // the view is teleported to the body, as in the app
  await page.get('.bwv-row-btn').trigger('click'); await flushPromises()
  const press = async (id: string) => { await page.get(`[data-testid="${id}"]`).trigger('click'); await flushPromises() }
  return { w, press }
}

describe('the work view asks before an act', () => {
  beforeEach(() => { h.guild = {} })

  it('accept: a star is asked for, then the yes, and none is sent that nobody chose', async () => {
    const { w, press } = await opened({ order: order({ status: 'submitted', worker_did: 'did:x:worker', deliverable: { text: 'done' }, delivery_no: 1 }), bids: [], events: [], names: {} })
    await press('wdp-accept')
    await press('wdp-accept')
    expect(h.guild.verify).toBeUndefined()
    await press('wdp-ask-yes')
    expect(h.guild.verify).toHaveBeenCalledWith('gwo_a', true, undefined, undefined, 1)
    w.unmount()
  })

  it('a bid is awarded after the yes, and a task taken back after the yes', async () => {
    // the order's own read carries no bid_count: the bids themselves say that there is something to award
    const { w, press } = await opened({ order: order({ status: 'open' }), bids: [{ id: 7, bidder_did: 'did:x:bidder', price: '90', status: 'open' }], events: [], names: {}, records: {} })
    await press('bss-choose-7')
    expect(h.guild.award).toBeUndefined()
    await press('bss-give')
    expect(h.guild.award).toHaveBeenCalledWith('gwo_a', 7, 1)
    await press('wdp-take-back')
    expect(h.guild.cancel).toBeUndefined()
    await press('wdp-ask-yes')
    expect(h.guild.cancel).toHaveBeenCalledWith('gwo_a')
    w.unmount()
  })
})
