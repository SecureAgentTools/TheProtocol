/**
 * V0691 91-OL (sessionlogs2026/orders_v0691/DESIGN_91OL.md, decisions 3 and 4; the drawing DRAWING_91OL.pdf): the head of an organization's page shows its
 * look after its vote: its hosted logo with its colour as a line beside it, its tagline under the name, and the welcome (members only: the registry sends
 * it to members alone) under the head. A page without a look is the page as it was. The harness is OrganizationDashboard.orgMarkWhy.test.ts's.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h as render, reactive, ref } from 'vue'
import { flushPromises, shallowMount, type VueWrapper } from '@vue/test-utils'

const OLD = 'https://old.example/brand/logo.png'
const HOSTED = '/api/v1/organizations/o1/logo?v=abc123def456'
const h = vi.hoisted(() => ({ getOrganization: vi.fn(), selectOrganization: vi.fn(), store: null as any, look: null as any, logo: null as string | null }))

function storeFor(role: 'owner' | 'admin' | 'member' | 'guest') {
  const org = { id: 'o1', name: 'Halden Analytics', slug: 'halden', description: 'old words', website: '',
    listed: false, logo: h.logo as string | null, logo_url: OLD, settings: {} as Record<string, unknown>, look: h.look as any }
  return reactive({
    currentOrganization: org as any, organizations: [org] as any[], teams: [], members: [], isLoading: false,
    isLoadingTeams: false, isLoadingMembers: false, currentUserRole: role, currentUserId: 7,
    canManageOrganization: role === 'owner' || role === 'admin', canManageTeams: role === 'owner' || role === 'admin',
    canInviteMembers: role === 'owner' || role === 'admin', listRead: true, listFailed: false,
    fetchOrganizations: async () => {}, fetchMembers: async () => {}, fetchTeams: async () => {},
    selectOrganization: h.selectOrganization,
  })
}
vi.mock('@/stores/organizations', () => ({ useOrganizationStore: () => h.store }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { id: 7 }, token: 'dev.jwt', isAuthenticated: true }) }))
vi.mock('@/stores/agents', () => ({ useAgentStore: () => ({ agents: [{ did: 'did:theprotocol:a1' }], fetchMyAgents: async () => {} }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn(), showWarning: vi.fn(), showInfo: vi.fn() }) }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: async () => ({ data: { agents: [] } }) } }))
vi.mock('@/services/api/organizationService', () => ({
  organizationService: new Proxy({}, {
    get: (_t, k: string) => (k === 'getOrganization' ? h.getOrganization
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
  useRouter: () => ({ push: vi.fn(async () => {}) }),
  RouterLink: defineComponent({ name: 'RouterLink', setup: (_p, { slots }) => () => render('a', slots.default?.()) }),
}))

import OrganizationDashboard from './OrganizationDashboard.vue'

async function open(role: 'owner' | 'admin' | 'member' | 'guest' = 'owner') {
  h.store = storeFor(role)
  const w = shallowMount(OrganizationDashboard, { global: { stubs: { ReadFailedNotice: false, Icon: true } } })
  await flushPromises()
  return w
}

const LOOK = { tagline: 'Careful data work for agents, in plain words.', accent_color: '#f2b84b', welcome: 'Glad you are here.\nAsk in our room first.',
  about: 'Three people.', work_with_us: 'Post an order.' }

describe("the head of an organization's page shows its look", () => {
  beforeEach(() => { h.look = null; h.logo = null })

  it('the mark with its colour line beside the name, the tagline under the slug, the welcome under the head', async () => {
    h.look = LOOK; h.logo = HOSTED
    const w = await open('member')
    const panel = w.find('.identity-panel')
    const mark = w.findComponent({ name: 'OrgLookMark' })
    expect(mark.exists()).toBe(true)
    expect(mark.props()).toMatchObject({ logo: HOSTED, color: '#f2b84b', size: 'lg' })
    expect(mark.element.closest('.identity-head')).not.toBeNull()
    expect(panel.find('[data-testid="org-look-tagline"]').text()).toBe(LOOK.tagline)
    const welcome = w.findComponent({ name: 'OrgWelcome' })
    expect(welcome.exists()).toBe(true)
    expect(welcome.props('text')).toBe(LOOK.welcome)
    expect(welcome.element.closest('.identity-panel')).not.toBeNull()
  })

  it('a look the console would not draw is not drawn (a dark colour, a tagline with a direction mark is cleaned)', async () => {
    h.look = { tagline: 'Quiet\u202e work', accent_color: '#141d2d' }; h.logo = HOSTED
    const w = await open('member')
    expect(w.findComponent({ name: 'OrgLookMark' }).props('color')).toBeNull()
    expect(w.find('[data-testid="org-look-tagline"]').text()).toBe('Quiet work')
  })

  it('a page without a look, and without a logo, is the page as it was', async () => {
    const w = await open('owner')
    expect(w.findComponent({ name: 'OrgLookMark' }).exists()).toBe(false)
    expect(w.find('[data-testid="org-look-tagline"]').exists()).toBe(false)
    expect(w.findComponent({ name: 'OrgWelcome' }).props('text')).toBeNull()
  })
})
