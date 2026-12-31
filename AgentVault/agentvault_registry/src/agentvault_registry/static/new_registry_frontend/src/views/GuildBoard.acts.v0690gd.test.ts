// 90-GD: on the guild board nothing is paid, awarded or taken back before the yes, and no star is sent that nobody chose.
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const h = vi.hoisted(() => ({ route: null as any, guild: {} as Record<string, any> }))
const ME = 'did:theprotocol:eu.theprotocol.cloud:poster'
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ path: '/guild', query: {} as Record<string, string>, params: {} })
  return { useRoute: () => h.route, useRouter: () => ({ replace: vi.fn(async () => undefined), push: vi.fn().mockResolvedValue(undefined) }) }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ token: 'dev-tok', user: { id: 3 }, isAdmin: false, agentToken: 'agent-tok', activeAgent: { did: ME, name: 'Me' } }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn() }) }))
vi.mock('@/composables/useCurrency', async () => {
  const { computed } = await import('vue')
  return { useCurrency: () => ({ localCurrency: computed(() => 'ECU') }) }
})
vi.mock('@/services/api/guild', () => ({
  guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({ orders: [], total: 0 })) }),
}))
vi.mock('@/services/api/organizationService', () => ({ organizationService: { listOrganizations: vi.fn(async () => []) } }))
vi.mock('@/composables/useRegistryConfig', () => ({ loadRegistryConfig: vi.fn(async () => ({})), useRegistryConfig: () => ({ config: { value: {} } }) }))

import GuildBoard from './GuildBoard.vue'

const order = (o: Record<string, unknown>) => ({ id: 'gwo_a', title: 'Harbour map', bounty: '100', currency: 'ECU', poster_did: ME, ...o })
const SUBMITTED = { order: order({ status: 'submitted', worker_did: 'did:x:worker', deliverable: { text: 'done' }, delivery_no: 1 }), bids: [], events: [], names: {} }
const OPEN = { order: order({ status: 'open' }), bids: [{ id: 7, bidder_did: 'did:x:bidder', price: '90', status: 'open' }], events: [], names: {}, records: {} }

async function opened(read: unknown) {
  h.guild.detail = vi.fn(async () => read)
  h.route.query = { order: 'gwo_a' }
  const w = mount(GuildBoard, { global: { stubs: { Icon: true, ReadFailedNotice: true, DeliveryFields: true } } })
  await flushPromises()
  const press = async (id: string) => { await w.get(`[data-testid="${id}"]`).trigger('click'); await flushPromises() }
  return { w, press }
}

describe('the board asks before an act', () => {
  beforeEach(() => { h.guild = {}; h.route.query = {} })

  it('an accept without a star asks for one, then asks, and sends none', async () => {
    const { w, press } = await opened(SUBMITTED)
    await press('wdp-accept')
    await press('wdp-accept')
    expect(h.guild.verify).toBeUndefined()
    await press('wdp-ask-yes')
    expect(h.guild.verify).toHaveBeenCalledWith('gwo_a', true, undefined, undefined, 1)
    w.unmount()
  })

  it('the stars sent are the ones chosen', async () => {
    const { w, press } = await opened(SUBMITTED)
    await press('wdp-star-4')
    await press('wdp-accept')
    await press('wdp-ask-yes')
    expect(h.guild.verify).toHaveBeenCalledWith('gwo_a', true, 4, undefined, 1)
    w.unmount()
  })

  it('a reject waits for words', async () => {
    const { w, press } = await opened(SUBMITTED)
    await press('wdp-reject')
    expect(w.get('[data-testid="wdp-reject-send"]').attributes('disabled')).toBeDefined()
    expect(h.guild.verify).toBeUndefined()
    await w.get('[data-testid="wdp-reject-text"]').setValue('The map is missing.')
    await press('wdp-reject-send')
    expect(h.guild.verify).toHaveBeenCalledWith('gwo_a', false, undefined, 'The map is missing.', 1)
    w.unmount()
  })

  it('a bid is awarded after the yes, and a task taken back after the yes', async () => {
    const { w, press } = await opened(OPEN)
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
