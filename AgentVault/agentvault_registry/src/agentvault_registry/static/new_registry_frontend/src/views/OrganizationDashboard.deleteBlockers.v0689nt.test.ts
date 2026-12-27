/**
 * V0689 89-NT: an organization with orders or contracts that have not ended is not deleted. The page names each one, links to it and says what
 * to do first.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h as render, reactive, ref } from 'vue'
import { flushPromises, shallowMount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ fund: vi.fn(), del: vi.fn(), svc: {} as Record<string, any> }))
const ORG = { id: 'o1', name: 'Halden Analytics', slug: 'halden', description: '', website: '' }
const AGENT = 'did:theprotocol:here:worker'
vi.mock('@/stores/organizations', () => ({
  useOrganizationStore: () => reactive({
    currentOrganization: ORG, organizations: [ORG], teams: [], members: [], isLoading: false, isLoadingTeams: false,
    isLoadingMembers: false, currentUserRole: 'owner', currentUserId: 7, canManageOrganization: true, canManageTeams: true,
    canInviteMembers: true, listRead: true, listFailed: false,
    fetchOrganizations: async () => {}, selectOrganization: async () => {}, fetchMembers: async () => {}, deleteOrganization: h.del,
  }),
}))
vi.mock('@/services/api/client', () => ({ apiClient: { get: async () => ({ data: { agents: [{ did: AGENT, name: 'Worker' }] } }), post: vi.fn() } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { id: 7 }, token: 'dev.jwt', isAuthenticated: true }) }))
vi.mock('@/stores/agents', () => ({ useAgentStore: () => ({ agents: [{ did: AGENT }], fetchMyAgents: async () => {} }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn(), showWarning: vi.fn(), showInfo: vi.fn() }) }))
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
  RouterLink: defineComponent({ name: 'RouterLink', props: { to: null }, setup: (p, { slots }) => () => render('a', { 'data-to': JSON.stringify(p.to) }, slots.default?.()) }),
}))

import OrganizationDashboard from './OrganizationDashboard.vue'
import ConfirmActionModal from '@/components/common/ConfirmActionModal.vue'

const BLOCKERS = [
  { kind: 'open_order', order_id: 'gwo_1', title: 'Index the archive', status: 'open', amount: 25, currency: 'ECU', side: 'poster' },
  { kind: 'open_order', order_id: 'gwo_2', title: 'Translate the manual', status: 'awarded', amount: 40, currency: 'ECU', side: 'payee' },
  { kind: 'held_payout', order_id: 'gwo_3', title: 'Survey the harbour', status: 'settling', amount: 12.5, currency: 'ECU', side: 'poster' },
  { kind: 'open_contract', contract_id: 'ctr_9', title: 'Weekly report', status: 'agreed', amount: 60, currency: 'ECU', side: 'client' },
]

async function refusedDelete() {
  h.del.mockRejectedValue({ detail: { blockers: BLOCKERS } })
  const w = shallowMount(OrganizationDashboard, { global: { stubs: { ReadFailedNotice: false, Icon: true, RouterLink: false } } })
  await flushPromises()
  await w.find('[data-tour="org-tab-settings"]').trigger('click')
  await flushPromises()
  await w.find('.danger-btn').trigger('click')
  const modal = w.findAllComponents(ConfirmActionModal).find((m: any) => m.props('requiredMatch') === ORG.name)!
  modal.vm.$emit('confirm')
  await flushPromises()
  return w
}

describe('a refused deletion names what is still open', () => {
  beforeEach(() => { h.del.mockReset() })

  it('names every order and contract, with its door and what to do first', async () => {
    const w = await refusedDelete()
    const rows = w.findAll('[data-testid="delete-blockers"] .delete-blocker')
    expect(rows).toHaveLength(4)
    const to = (id: string) => JSON.parse(w.get(`[data-testid="${id}"]`).attributes('data-to')!)
    expect(to('delete-blocker-order-gwo_1')).toEqual({ name: 'guild-order', params: { id: 'gwo_1' } })
    expect(to('delete-blocker-order-gwo_3')).toEqual({ name: 'guild-order', params: { id: 'gwo_3' } })
    expect(to('delete-blocker-contract-ctr_9')).toEqual({ path: '/guild/contracts', query: { item: 'ctr_9' } })
    expect(rows[0].text()).toContain('Index the archive')
    expect(rows[0].text()).toContain('25 ECU')
    expect(rows[0].text()).toContain('Cancel it while nobody has taken it, or see it through to its end.')
    expect(rows[1].text()).toContain('See it through to its end: its payout comes to this organization.')
    expect(rows[2].text()).toContain('An administrator of this registry ends the held payout first.')
    expect(rows[3].text()).toContain('Weekly report')
    expect(rows[3].text()).toContain('Cancel or refuse it, or see it through to its end.')
    expect(w.text()).not.toContain('open_order')
  })
})
