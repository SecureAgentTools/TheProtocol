/**
 * V0691: an error notice stays until it is closed. The store says why a change of the organization was refused; the page adds no second one.
 */
import { expect, it, vi } from 'vitest'
import { defineComponent, h as render, reactive, ref } from 'vue'
import { flushPromises, shallowMount } from '@vue/test-utils'
import { AxiosError } from 'axios'

const h = vi.hoisted(() => ({ fund: vi.fn(), save: vi.fn(), showError: vi.fn(), svc: {} as Record<string, any> }))
const ORG = { id: 'o1', name: 'Halden Analytics', slug: 'halden', description: '', website: '' }
const AGENT = 'did:theprotocol:here:worker'
vi.mock('@/stores/organizations', () => ({
  useOrganizationStore: () => reactive({
    currentOrganization: ORG, organizations: [ORG], teams: [], members: [], isLoading: false, isLoadingTeams: false,
    isLoadingMembers: false, currentUserRole: 'owner', currentUserId: 7, canManageOrganization: true, canManageTeams: true,
    canInviteMembers: true, listRead: true, listFailed: false,
    fetchOrganizations: async () => {}, selectOrganization: async () => {}, fetchMembers: async () => {},
    updateOrganization: h.save,
  }),
}))
vi.mock('@/services/api/client', () => ({ apiClient: { get: async () => ({ data: { agents: [{ did: AGENT, name: 'Worker' }] } }), post: vi.fn() } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { id: 7 }, token: 'dev.jwt', isAuthenticated: true }) }))
vi.mock('@/stores/agents', () => ({ useAgentStore: () => ({ agents: [{ did: AGENT }], fetchMyAgents: async () => {} }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: h.showError, showWarning: vi.fn(), showInfo: vi.fn() }) }))
vi.mock('@/services/api/organizationService', () => ({
  organizationService: new Proxy({}, {
    get: (_t, k: string) => (k === 'fundOrgAgent' ? h.fund
      : k === 'getOrgTreasuryAccount' ? async () => ({ treasury_agent_did: 'did:theprotocol:here:treasury', source: 'org', balance: '100', exists: true })
        : (h.svc[k] ??= vi.fn(async () => ({ items: [], agents: [], events: [], proposals: [] })))),
  }),
}))
vi.mock('@/services/api/exchangeService', () => ({
  exchangeService: new Proxy({}, { get: (_t, k: string) => (k === 'orgTreasury' ? async () => ({ listing_count: 0, listings: [], currency: 'ECU' }) : vi.fn(async () => null)) }),
}))
vi.mock('@/services/api/forge', () => ({ getForgeStatus: async () => ({ enabled: false }) }))
vi.mock('@/composables/useRegistryConfig', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useRegistryConfig: () => ({ config: ref({}) }),
}))
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn(async () => {}) }),
  RouterLink: defineComponent({ name: 'RouterLink', setup: (_p, { slots }) => () => render('a', slots.default?.()) }),
}))

import OrganizationDashboard from './OrganizationDashboard.vue'

it('a refused save: the page raises no notice beside the one of the store', async () => {
  h.save.mockRejectedValue(new Error('website must be an http(s) address'))
  const w = shallowMount(OrganizationDashboard, { global: { stubs: { ReadFailedNotice: false, Icon: true } } })
  await flushPromises()
  await w.find('[data-tour="org-tab-settings"]').trigger('click')
  await flushPromises()
  const save = w.findAll('button').find((b) => /save/i.test(b.text()))
  expect(save, 'the save button').toBeTruthy()
  await save!.trigger('click')
  await flushPromises()
  expect(h.save).toHaveBeenCalledTimes(1)
  expect(h.showError).not.toHaveBeenCalled()
})
