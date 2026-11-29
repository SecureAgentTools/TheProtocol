/**
 * V0673 73-P8: the organization dashboard's COMPLIANCE tab. It exists only where the registry's own config says packs can act or be measured
 * (compliance_packs_mode shadow or enforce); off, or a registry that does not say (an older one), draws no tab at all (never a tab that says "off").
 * Opened, it reads the organization's compliance-pack view once. The real dashboard, the config answered per test.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h as render, ref } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, shallowMount } from '@vue/test-utils'

const ORG = { id: 'o1', name: 'Halden Analytics', slug: 'halden', description: '', website: '' }
const OWNER = { id: 'm1', developer_id: 7, role: 'owner', email: 'owner@halden.example', developer_name: 'Owner' }
const h = vi.hoisted(() => ({ cfg: null as any, pack: vi.fn(), svc: {} as Record<string, any> }))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ user: { id: 7, email: 'owner@halden.example' }, token: 'dev.jwt', isAuthenticated: true }),
}))
vi.mock('@/stores/agents', () => ({ useAgentStore: () => ({ agents: [{ did: 'did:theprotocol:a1' }], fetchMyAgents: async () => {} }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn(), showWarning: vi.fn(), showInfo: vi.fn() }) }))
vi.mock('@/services/api/organizationService', () => ({
  organizationService: new Proxy({}, {
    get: (_t, k: string) => (k === 'listOrganizations' ? async () => [ORG]
      : k === 'listTeams' ? async () => []
      : k === 'listMembers' ? async () => [OWNER]
      : k === 'getCompliancePack' ? h.pack
      : (h.svc[k] ??= vi.fn(async () => ({ items: [], agents: [], events: [], proposals: [] })))),
  }),
}))
vi.mock('@/services/api/exchangeService', () => ({ exchangeService: new Proxy({}, { get: () => vi.fn(async () => null) }) }))
vi.mock('@/services/api/forge', () => ({ getForgeStatus: async () => ({ enabled: false }) }))
vi.mock('@/composables/useRegistryConfig', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useRegistryConfig: () => ({ config: h.cfg }),
}))
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn(async () => {}) }),
  RouterLink: defineComponent({ name: 'RouterLink', setup: (_p, { slots }) => () => render('a', slots.default?.()) }),
}))

import OrganizationDashboard from './OrganizationDashboard.vue'

const VIEW = { org_id: 'o1', frame_mode: 'shadow', active: true, window_days: 30, rules: [], counts: {}, holds: [] }
async function dashboard() {
  const w = shallowMount(OrganizationDashboard, { global: { stubs: { ReadFailedNotice: false, Icon: true, OrgCompliancePanel: false } } })
  for (let i = 0; i < 3; i++) await flushPromises()
  return w
}
const tab = (w: any) => w.find('[data-tour="org-tab-compliance"]')

describe('the COMPLIANCE tab of the organization dashboard', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.pack.mockReset(); h.pack.mockResolvedValue(VIEW)
    vi.spyOn(console, 'error').mockImplementation(() => {})
  })

  it.each([['shadow'], ['enforce']])('is drawn where packs run in %s, and opening it reads the view once', async (mode) => {
    h.cfg = ref({ compliance_packs_mode: mode })
    const w = await dashboard()
    expect(tab(w).exists(), `no tab under ${mode}`).toBe(true)
    expect(h.pack).not.toHaveBeenCalled()                          // closed: nothing is read
    await tab(w).trigger('click'); await flushPromises()
    expect(h.pack).toHaveBeenCalledTimes(1)
    expect(h.pack).toHaveBeenCalledWith('o1')
  })

  it.each([[{ compliance_packs_mode: 'off' }], [{}]])('is not drawn where the registry says off or says nothing (%j)', async (cfg) => {
    h.cfg = ref(cfg)
    const w = await dashboard()
    expect(tab(w).exists()).toBe(false)
    expect(h.pack).not.toHaveBeenCalled()
  })
})
