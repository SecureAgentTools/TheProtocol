/**
 * V0688 88-TD part 1: an order that is not on this registry may be one this registry's agent bid on at another. The order's own page then says so and
 * offers the hand-in, relayed through this registry; on a registry that kept no such record the page says only that the order does not exist here.
 */
import { beforeEach, describe, expect, it, vi, afterEach } from 'vitest'
import { flushPromises, mount, enableAutoUnmount } from '@vue/test-utils'

const W = 'did:theprotocol:asia.test:worker'
const h = vi.hoisted(() => ({ guild: {} as Record<string, any> }))
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  const route = reactive({ path: '/guild/orders/gwo_5f5f', query: {}, params: { id: 'gwo_5f5f' } })
  return { useRoute: () => route, useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), RouterLink: { template: '<a><slot /></a>', props: ['to'] } }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ token: 'tok', isAuthenticated: true, user: { id: 6 }, isAdmin: false, agentToken: 'agent-tok', activeAgent: { did: W, name: 'Worker' } }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn() }) }))
vi.mock('@/services/api/guild', () => ({
  guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({})) }),
}))
import GuildOrderPage from './GuildOrderPage.vue'

enableAutoUnmount(afterEach)   // an answer that comes after its test finds no page to draw

const ROW = { order_id: 'gwo_5f5f', host_key: 'alpha.example.net', host_registry: 'https://alpha.example.net:8443', host_name: 'Alpha', partner: true, bidder_did: W, price: '4', title: 'Translate a page' }
async function page(relayed: () => Promise<any>) {
  h.guild.detail = vi.fn(async () => { throw { response: { status: 404, data: { detail: 'Order not found' } } } })
  h.guild.relayedWork = vi.fn(relayed)
  const w = mount(GuildOrderPage, { global: { stubs: { Icon: true, ReadFailedNotice: true, CopyButton: true, DeliveryFields: true, AgreedTest: true } } })
  await flushPromises()
  return { w, has: (id: string) => w.find(`[data-testid="${id}"]`).exists(), get: (id: string) => w.get(`[data-testid="${id}"]`) }
}

describe('the page of an order held at another registry', () => {
  beforeEach(() => { h.guild = {} })

  it('asks for this order\'s relayed bids and offers the hand-in, and does not say the order does not exist when it holds a record of the bid', async () => {
    const { w, has, get } = await page(async () => ({ orders: [ROW] }))
    expect(h.guild.relayedWork).toHaveBeenCalledWith('gwo_5f5f')
    expect(has('gop-notfound')).toBe(false)
    expect(get('gop-relayed').text()).toContain('Work you bid on at another registry')
    await get('relayed-hand-text').setValue('Translated.')
    await get('relayed-hand-submit').trigger('click'); await flushPromises()
    expect(h.guild.crossRegistryAct).toHaveBeenCalledWith({ target_registry_url: 'https://alpha.example.net:8443', order_id: 'gwo_5f5f', action: 'submit', deliverable: { text: 'Translated.' } })
    expect(w.find('[data-testid="relayed-hand-done"]').exists()).toBe(true)
  })

  it('says only that the order does not exist here when this registry kept no bid for it', async () => {
    const { has } = await page(async () => ({ orders: [] }))
    expect(has('gop-notfound')).toBe(true)
    expect(has('gop-relayed') || has('relayed-hand-in')).toBe(false)
  })

  it('says so when the record could not be read, and never reads that as none', async () => {
    const { has } = await page(async () => { throw new Error('Network Error') })
    expect(has('gop-notfound') && has('gop-relayed-failed')).toBe(true)
    expect(has('relayed-hand-in')).toBe(false)
  })
})
