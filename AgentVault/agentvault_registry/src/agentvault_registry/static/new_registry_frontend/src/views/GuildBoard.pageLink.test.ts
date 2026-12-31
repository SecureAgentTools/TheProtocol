/** V0669 T14: the board's order panel offers the order's own page (RED before: the panel had a copy-link button and no page). */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const h = vi.hoisted(() => ({ route: null as any, auth: null as any, guild: {} as Record<string, any> }))
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ path: '/guild', query: {} as Record<string, string>, params: {} })
  return { useRoute: () => h.route, useRouter: () => ({ replace: vi.fn(async () => {}), push: vi.fn().mockResolvedValue(undefined) }) }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn() }) }))
vi.mock('@/composables/useCurrency', async () => {
  const { computed } = await import('vue')
  return { useCurrency: () => ({ localCurrency: computed(() => 'ECU') }) }
})
vi.mock('@/services/api/guild', () => ({
  guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({ orders: [], total: 0 })) }),
}))
vi.mock('@/services/api/organizationService', () => ({ organizationService: { listOrganizations: vi.fn(async () => []) } }))

// V0679 79-GP: every read the board makes is answered here, so no real request leaves the harness (one that failed logged after
// the file's environment closed: EnvironmentTeardownError in a whole console run)
vi.mock('@/composables/useRegistryConfig', () => ({ loadRegistryConfig: vi.fn(async () => ({})), useRegistryConfig: () => ({ config: { value: {} } }) }))

import GuildBoard from './GuildBoard.vue'

describe('the board links an order to its page', () => {
  beforeEach(() => {
    h.guild = {}
    h.auth = { token: 'dev-tok', isAuthenticated: true, user: { id: 6, is_admin: false }, isAdmin: false, agentToken: null, activeAgent: null }
  })
  it('the order panel has a link to /guild/orders/<id>', async () => {
    h.guild.detail = vi.fn(async () => ({ order: { id: 'gwo_link', title: 'Linked', status: 'open', bounty: '5', currency: 'ECU', poster_did: 'did:theprotocol:p', deliverable: null }, bids: [], events: [], names: {} }))
    h.route.query = { order: 'gwo_link' }
    const w = mount(GuildBoard, { global: { stubs: { Icon: true, ReadFailedNotice: true } } })
    try {
      await flushPromises()
      expect(w.get('[data-testid="gld-page-link"]').attributes('href')).toBe('#/guild/orders/gwo_link')
    } finally { w.unmount() }
  })
})
