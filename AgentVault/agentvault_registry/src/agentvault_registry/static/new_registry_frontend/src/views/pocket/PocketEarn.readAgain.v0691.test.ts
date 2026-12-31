/** V0691: an open order sheet on the phone reads again: a bid that arrives shows without a press, and what is typed stays. */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const ME = 'did:theprotocol:eu.test:my-agent'
const WORKER = 'did:theprotocol:eu.test:a-worker'
const h = vi.hoisted(() => ({ route: null as any, guild: {} as Record<string, any> }))
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ path: '/pocket/payments', fullPath: '/pocket/payments', query: {} as Record<string, string>, params: {} })
  return { useRoute: () => h.route, useRouter: () => ({ push: vi.fn().mockResolvedValue(undefined), replace: vi.fn().mockResolvedValue(undefined) }), RouterLink: { template: '<a><slot /></a>' } }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ token: 'dev-tok', user: { id: 7 }, activeAgent: { did: ME, name: 'Mine' }, availableAgents: [{ did: ME, name: 'Mine' }] }) }))
vi.mock('@/composables/usePocketAgent', async () => {
  const { ref } = await import('vue')
  return { usePocketAgent: () => ({ credAgents: ref([{ did: ME, name: 'Mine' }]), noAgentReason: ref(null), chooseReason: ref(null),
    ensureAgentFor: vi.fn().mockResolvedValue(true), restoreActing: vi.fn().mockResolvedValue(true) }) }
})
vi.mock('@/composables/usePocketLock', async () => {
  const { ref } = await import('vue')
  return { usePocketLock: () => ({ enabled: ref(false), verify: vi.fn() }) }
})
vi.mock('@/composables/useActingContext', async () => {
  const { ref } = await import('vue')
  return { useActingContext: () => ({ actingCurrencyLabel: ref('ECU') }) }
})
vi.mock('@/composables/useCurrency', async () => {
  const { ref } = await import('vue')
  return { useCurrency: () => ({ localCurrency: ref('ECU') }) }
})
vi.mock('@/composables/useRegistryConfig', async (keep) => ({ ...(await keep<Record<string, unknown>>()), loadRegistryConfig: vi.fn().mockResolvedValue({}) }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn().mockRejectedValue({}), post: vi.fn() } }))
vi.mock('@/services/api/reputationBond', () => ({ reputationBondApi: { getAgentReputation: vi.fn().mockResolvedValue({ mode: 'off' }) } }))
vi.mock('@/services/api/guild', () => ({
  guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({ orders: [], total: 0 })) }),
}))

import PocketEarn from './PocketEarn.vue'
import { READ_AGAIN_MS } from '@/composables/useReadAgain'

const order = { id: 'gwo_mine', title: 'Check the figures', bounty: '40', currency: 'ECU', status: 'open', poster_did: ME, stake_required: '0' }
const bid = { id: 3, bidder_did: WORKER, price: '30', status: 'open', pitch: 'I can do it' }
const read = (bids: any[] = []) => ({ order: { ...order }, bids, events: [], names: { [WORKER]: 'Harbor Clerk' } })

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  h.guild = {}
  h.route.query = { order: 'gwo_mine' }
  h.route.fullPath = '/pocket/payments?order=gwo_mine'
  window.localStorage.clear()
})
afterEach(() => { vi.useRealTimers() })

describe('an open order sheet', () => {
  it('shows a bid that arrives, without a press', async () => {
    let now = read()
    h.guild.detail = vi.fn(async () => now)
    const w = mount(PocketEarn, { global: { stubs: { Icon: true, ActingContextNotice: true, RouterLink: true, AgreedTest: true, OtherNetworkWork: true, AgentFinder: true } } })
    await flushPromises()
    expect(w.find('[data-testid="pe-order-sheet"]').exists()).toBe(true)
    expect(w.find('[data-testid="pe-award"]').exists()).toBe(false)
    now = read([bid])
    await vi.advanceTimersByTimeAsync(READ_AGAIN_MS)
    await flushPromises()
    expect(w.find('[data-testid="pe-award"]').exists()).toBe(true)
    await w.find('[data-testid="pe-award"]').trigger('click')
    now = read([bid, { ...bid, id: 4, price: '35' }])
    await vi.advanceTimersByTimeAsync(READ_AGAIN_MS)
    await flushPromises()
    expect(w.find('[data-testid="pe-ask"]').exists()).toBe(true)
    expect(w.findAll('[data-testid="pe-award"]')).toHaveLength(2)
    w.unmount()
  })
})
