/**
 * V0662 (order gwo_16d8fb21303f269406eb772f, suggestions 4 and 8): the order page copies a link to the order (this console, #/guild?order=<id>).
 * "Post as the firm" is on the "Post a task" page since 90-GW: components/guild/PostTask.test.ts.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const h = vi.hoisted(() => ({
  route: null as any, replace: null as any, auth: null as any, guild: {} as Record<string, any>, copy: null as any,
  orgs: [] as any[], postOrg: null as any,
}))

vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ path: '/guild', query: {} as Record<string, string>, params: {} })
  return {
    useRoute: () => h.route,
    useRouter: () => ({ replace: (...a: any[]) => h.replace(...a), push: vi.fn().mockResolvedValue(undefined) }),
  }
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
vi.mock('@/services/api/organizationService', () => ({
  organizationService: { listOrganizations: vi.fn(async () => h.orgs), postOrgWorkOrder: (...a: any[]) => h.postOrg(...a) },
}))
vi.mock('@/utils/copyText', () => ({ copyText: (...a: any[]) => h.copy(...a) }))

// V0679 79-GP: every read the board makes is answered here, so no real request leaves the harness (one that failed logged after
// the file's environment closed: EnvironmentTeardownError in a whole console run)
vi.mock('@/composables/useRegistryConfig', () => ({ loadRegistryConfig: vi.fn(async () => ({})), useRegistryConfig: () => ({ config: { value: {} } }) }))

import GuildBoard from './GuildBoard.vue'

const opts = { global: { stubs: { Icon: true, ReadFailedNotice: true } } }

describe('a link to the order', () => {
  beforeEach(() => {
    h.guild = {}; h.orgs = []
    h.replace = vi.fn(async (to: any) => { h.route.query = { ...(to?.query || {}) } })
    h.copy = vi.fn().mockResolvedValue(true)
    h.auth = { token: 'dev-tok', isAuthenticated: true, user: { id: 6, is_admin: false }, isAdmin: false, agentToken: null, activeAgent: null }
  })

  it('the order page copies this console\'s link to the order', async () => {
    h.guild.detail = vi.fn(async () => ({ order: { id: 'gwo_link', title: 'Linked', status: 'open', bounty: '5', currency: 'ECU',
      poster_did: 'did:theprotocol:p', deliverable: null }, bids: [], events: [], names: {} }))
    h.route.query = { order: 'gwo_link' }
    const w = mount(GuildBoard, opts)
    try {
      await flushPromises()
      await w.find('[data-testid="gld-copy-link"]').trigger('click')
      expect(h.copy).toHaveBeenCalledWith(`${window.location.origin}${window.location.pathname}#/guild?order=gwo_link`)
    } finally { w.unmount() }
  })
})
