/**
 * 91-IN: the waiting list's door to an organization's order (?org=..&tab=treasury&order=..): the page hands the order to the list of
 * orders once that organization is on screen, and takes it out of the address when the list says it was opened.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h as render, reactive, ref, shallowRef } from 'vue'
import { flushPromises, shallowMount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ store: null as any, route: null as any, replaced: [] as any[], held: null as null | Promise<void> }))
vi.mock('@/stores/organizations', () => ({
  useOrganizationStore: () => (h.store ??= reactive({
    currentOrganization: null as any, organizations: [] as any[], teams: [], members: [], isLoading: false,
    isLoadingTeams: false, isLoadingMembers: false, currentUserRole: 'owner', currentUserId: 7, canManageOrganization: true,
    canManageTeams: true, canInviteMembers: true, listRead: true, listFailed: false,
    fetchOrganizations: async () => {}, fetchMembers: async () => {}, fetchTeams: async () => {},
    // as the real one: the organization on screen changes only once it was read
    selectOrganization: async (id: string) => { await h.held; h.store.currentOrganization = h.store.organizations.find((o: any) => o.id === id) },
  })),
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { id: 7 }, token: 'dev.jwt', isAuthenticated: true }) }))
vi.mock('@/stores/agents', () => ({ useAgentStore: () => ({ agents: [{ did: 'did:theprotocol:a1' }], fetchMyAgents: async () => {} }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn(), showWarning: vi.fn(), showInfo: vi.fn() }) }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: async () => ({ data: { agents: [] } }) } }))
vi.mock('@/services/api/organizationService', () => ({
  organizationService: new Proxy({}, {
    get: (_t, k: string) => (k === 'getOrgTreasuryAccount'
      ? async () => ({ treasury_agent_did: 'did:theprotocol:t', source: 'org', balance: '10', exists: true })
      : async () => ({ items: [], agents: [], events: [], proposals: [], approvals: [] })),
  }),
}))
vi.mock('@/services/api/exchangeService', () => ({ exchangeService: new Proxy({}, { get: () => async () => null }) }))
vi.mock('@/services/api/forge', () => ({ getForgeStatus: async () => ({ enabled: false }) }))
vi.mock('@/composables/useRegistryConfig', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useRegistryConfig: () => ({ config: ref({}) }),
}))
vi.mock('vue-router', () => ({
  useRouter: () => ({
    get currentRoute() { return h.route },
    push: vi.fn(async () => {}),
    replace: vi.fn(async (to: any) => { h.replaced.push(to); h.route.value = { query: to.query } }),
  }),
  RouterLink: defineComponent({ name: 'RouterLink', setup: (_p, { slots }) => () => render('a', slots.default?.()) }),
}))

import { useOrganizationStore } from '@/stores/organizations'
import OrganizationDashboard from './OrganizationDashboard.vue'

const A = { id: 'org-a', name: 'Alder Freight', slug: 'alder', description: '', website: '' }
const B = { id: 'org-b', name: 'Birch Ledger', slug: 'birch', description: '', website: '' }
const ORDERS = defineComponent({ name: 'OrgWorkOrders', props: ['orgId', 'openOrder'], emits: ['order-opened'], template: '<i />' })

async function mounted(query: Record<string, string>) {
  h.route = shallowRef({ query })
  const s = useOrganizationStore() as any
  s.organizations = [A, B]
  s.currentOrganization = A
  const w = shallowMount(OrganizationDashboard, { global: { stubs: { OrgWorkOrders: ORDERS, Icon: true } } })
  await flushPromises()
  return { w, orders: () => w.findComponent(ORDERS) }
}

beforeEach(() => { h.replaced = []; h.held = null })

describe('91-IN: the door to an organization order', () => {
  it('hands the order to the list of that organization and takes it out of the address when it was opened', async () => {
    const { orders } = await mounted({ org: 'org-a', tab: 'treasury', order: 'gwo_1' })
    expect(orders().props()).toMatchObject({ orgId: 'org-a', openOrder: 'gwo_1' })
    orders().vm.$emit('order-opened'); await flushPromises()
    expect(h.replaced).toEqual([{ query: { org: 'org-a', tab: 'treasury' } }])
    expect(orders().props('openOrder')).toBe('')
    h.route.value = { query: { org: 'org-a', tab: 'treasury', order: 'gwo_1' } }; await flushPromises()   // the same row, tapped again
    expect(orders().props('openOrder')).toBe('gwo_1')
  })

  it("an order of another organization is handed over only once that organization is on screen", async () => {
    const { orders } = await mounted({ org: 'org-a', tab: 'treasury' })
    let read!: () => void
    h.held = new Promise<void>((resolve) => { read = resolve })
    h.route.value = { query: { org: 'org-b', tab: 'treasury', order: 'gwo_b' } }
    await flushPromises()
    // the other organization is still being read: its predecessor's list must not be asked for an order it cannot have
    expect(orders().props()).toMatchObject({ orgId: 'org-a', openOrder: '' })
    read(); await flushPromises()
    expect(orders().props()).toMatchObject({ orgId: 'org-b', openOrder: 'gwo_b' })
  })
})
