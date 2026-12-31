/**
 * V0691 91-OL2 (sessionlogs2026/orders_v0691/DESIGN_91OL.md, "A look for every organization"): the organization dashboard's LOOK tab, for its members on every registry (no release
 * line, no switch). Opened, the part "Look" is told so, with the organization, the look the page reads, its logo, the reader's role and developer id. Someone who is not a member
 * sees no tab. The real dashboard; the members' list answered per test. After a vote, an undo or a withdrawal the page reads the organization again, so
 * "Shown now" shows what stands (an organization of one person sees it at its very first change).
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h as render, ref } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import { flushPromises, shallowMount } from '@vue/test-utils'

const ORG = { id: 'o1', name: 'Halden Analytics', slug: 'halden', description: '', website: '' }
const OWNER = { id: 'm1', developer_id: 7, role: 'owner', email: 'owner@halden.example', developer_name: 'Owner' }
const h = vi.hoisted(() => ({ cfg: null as any, pack: vi.fn(), svc: {} as Record<string, any>, members: [] as any[], changes: [] as any[],
  vote: vi.fn(), getOrg: vi.fn() }))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ user: { id: 7, email: 'owner@halden.example' }, token: 'dev.jwt', isAuthenticated: true, activeAgent: { did: 'did:theprotocol:a1' } }),
}))
vi.mock('@/services/api/contentChanges', async () => ({
  ...(await vi.importActual<any>('@/services/api/contentChanges')),
  listContentChanges: async () => h.changes,
  voteContentChange: (...a: any[]) => h.vote(...a),
}))
vi.mock('@/stores/agents', () => ({ useAgentStore: () => ({ agents: [{ did: 'did:theprotocol:a1' }], fetchMyAgents: async () => {} }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn(), showWarning: vi.fn(), showInfo: vi.fn() }) }))
vi.mock('@/services/api/organizationService', () => ({
  organizationService: new Proxy({}, {
    get: (_t, k: string) => (k === 'listOrganizations' ? async () => [ORG]
      : k === 'listTeams' ? async () => []
      : k === 'listMembers' ? async () => h.members
      : k === 'getOrganization' ? h.getOrg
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

async function dashboard(stubs: Record<string, boolean> = {}) {
  const w = shallowMount(OrganizationDashboard, { global: { stubs: { ReadFailedNotice: false, Icon: true, ...stubs } } })
  for (let i = 0; i < 3; i++) await flushPromises()
  return w
}
const tab = (w: any) => w.find('[data-tour="org-tab-look"]')

describe('the LOOK tab of the organization dashboard', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.cfg = ref({})
    vi.spyOn(console, 'error').mockImplementation(() => {})
  })

  it.each([['owner'], ['member'], ['guest']])('is drawn for a %s, after ROOM, and opening it tells the part "Look"', async (role) => {
    h.members = [{ ...OWNER, role }]
    const w = await dashboard()
    expect(tab(w).exists(), `no tab for ${role}`).toBe(true)
    const ids = w.findAll('[data-tour^="org-tab-"]').map((x: any) => x.attributes('data-tour'))
    expect(ids[ids.indexOf('org-tab-room') + 1]).toBe('org-tab-look')
    const panel = w.findComponent({ name: 'OrgLookPanel' })
    expect(panel.props()).toMatchObject({ orgId: 'o1', role, me: 7, active: false })
    await tab(w).trigger('click'); await flushPromises()
    expect(w.findComponent({ name: 'OrgLookPanel' }).props('active')).toBe(true)
  })

  it('reads the organization again after the only owner voted: the tagline stands in "Shown now"', async () => {
    h.members = [OWNER]
    const open = { id: 'ct_1', kind: 'branding', target: 'branding', title: 'Our line', state: 'balloting', parts: ['tagline'],
      content: { tagline: 'Lamps for every desk' }, checker: { ok: true, rules: [] }, organization_id: 'o1', code_distribution: null,
      ballot: { cast: 0, deciders: 1, can_vote: true, my_vote: null } }
    h.changes = [open]
    h.vote.mockReset().mockResolvedValue({ ...open, state: 'applied', ballot: { cast: 1, deciders: 1, can_vote: false, my_vote: 'FOR' },
      shown: { places: ['page', 'list', 'pocket'], since: '2026-12-29T10:00:00+00:00', until: null } })
    h.getOrg.mockReset().mockResolvedValue({ ...ORG, look: { tagline: 'Lamps for every desk' } })
    const w = await dashboard({ OrgLookPanel: false, ContentChangeCard: false })
    await tab(w).trigger('click'); await flushPromises()
    expect(w.find('[data-testid="olp-place-tagline"]').text()).toBe('nothing yet')
    await w.find('[data-testid="cnt-vote-for"]').trigger('click')
    await w.find('[data-testid="cnt-vote-confirm"]').trigger('click'); await flushPromises()
    expect(h.vote).toHaveBeenCalledWith('ct_1', true)
    expect(h.getOrg).toHaveBeenCalledWith('o1')
    expect(w.find('[data-testid="olp-place-tagline"]').text()).toContain('Lamps for every desk')
    expect(w.find('[data-testid="olp-place-tagline"]').text()).not.toContain('nothing yet')
  })

  it('is not drawn for someone who is not a member', async () => {
    h.members = [{ ...OWNER, developer_id: 8, email: 'other@halden.example' }]
    const w = await dashboard()
    expect(tab(w).exists()).toBe(false)
    expect(w.findComponent({ name: 'OrgLookPanel' }).exists()).toBe(false)
  })
})
