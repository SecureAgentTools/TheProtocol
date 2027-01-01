/**
 * V0688 88-TD part 3: the other networks' open orders have a visible door at every width.
 * 90-GW: that door is the Network page of the work desk (?view=network, or the older ?network=1), at every width; the card board's
 * Network tab leads there.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick, reactive } from 'vue'

const h = vi.hoisted(() => ({ route: null as any, guild: {} as Record<string, any>, ui: {} as Record<string, any>, signedIn: true, push: vi.fn() }))
vi.mock('vue-router', async (orig) => ({
  ...(await orig() as any),
  useRoute: () => h.route,
  useRouter: () => ({ replace: vi.fn(async () => undefined), push: h.push }),
}))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ token: h.signedIn ? 'dev-tok' : '', isAuthenticated: h.signedIn, user: h.signedIn ? { id: 6 } : null, isAdmin: false, agentToken: null, activeAgent: null }),
}))
vi.mock('@/stores/ui', () => ({ useUIStore: () => h.ui }))
vi.mock('@/composables/useCurrency', async () => {
  const { computed } = await import('vue')
  return { useCurrency: () => ({ localCurrency: computed(() => 'ECU') }) }
})
vi.mock('@/services/api/guild', () => ({
  guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({ orders: [], total: 0 })) }),
}))
vi.mock('@/services/api/workItems', async (orig) => ({ ...(await orig() as any), listWorkItems: vi.fn(async () => ({ scope: 'board', items: [], next_cursor: null, filters: { applied: {}, not_applied: [] }, served: { tests: false } })) }))
vi.mock('@/services/api/organizationService', () => ({ organizationService: { listOrganizations: vi.fn(async () => []) } }))
vi.mock('@/composables/useRegistryConfig', async (orig) => ({ ...(await orig() as any), loadRegistryConfig: vi.fn(async () => ({})) }))

import GuildHome from './GuildHome.vue'
import GuildDesk from './GuildDesk.vue'

const at = (width: number) => Object.defineProperty(window, 'innerWidth', { configurable: true, value: width })
const stubs = { GuildDesk: { template: '<div data-testid="stub-desk" />' } }
const route = (name: string, query: Record<string, any> = {}, tab?: string) => reactive({ name, params: tab ? { tab } : {}, query, hash: '', path: '/guild' })

beforeEach(() => { h.guild = {}; h.ui = { showSuccess: vi.fn(), showError: vi.fn() }; h.signedIn = true; h.push.mockClear() })
afterEach(() => at(1024))

describe('the Guild\'s address for the other networks\' orders', () => {
  it.each([['view', 'network'], ['network', '1']])('?%s=%s is the desk\'s Network page on a wide window and on a phone', async (k, v) => {
    for (const width of [1440, 390]) {
      at(width)
      h.route = route('guild', { [k]: v })
      const w = mount(GuildHome, { global: { stubs } })
      expect(w.find('[data-testid="stub-desk"]').exists(), `no door at ${width}`).toBe(true)
    }
  })
})
