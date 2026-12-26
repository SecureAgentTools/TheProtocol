import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises, enableAutoUnmount } from '@vue/test-utils'

/**
 * V0688 87-HK: the access tab of an agent's page shows its owner the key the agent made itself (components/agent/AgentOwnKey). Nobody
 * else is told, so for an administrator who does not own the agent the page does not ask. 87-KS: the notice about such a key links to
 * the page with ?tab=access, and the tab opens by itself for whoever may see it.
 */
const DID = 'did:theprotocol:frame.example.org:4c783710-64d5-4f21-9b1e-2a1d5f0b8c11'
const h = vi.hoisted(() => ({ agent: null as any, auth: {} as any, read: vi.fn(), query: {} as Record<string, string> }))
vi.mock('@/services/api/agentOwnKey', () => ({ readOwnKey: h.read, ownKeyAct: vi.fn() }))
vi.mock('@/services/api/client', () => ({
  apiClient: {
    get: vi.fn().mockRejectedValue(Object.assign(new Error('404'), { response: { status: 404 } })),
    post: vi.fn().mockRejectedValue(new Error('no')), patch: vi.fn().mockRejectedValue(new Error('no')),
  },
}))
vi.mock('@/services/api/agentAuthz', () => ({ agentAuthzApi: { get: vi.fn().mockRejectedValue(new Error('no')) } }))
vi.mock('@/services/api/reputationBond', () => ({
  reputationBondApi: { getAgentReputation: vi.fn().mockRejectedValue(new Error('no')) }, hiddenUntilBonded: () => false,
}))
vi.mock('@/stores/agents', () => ({
  useAgentStore: () => ({ currentAgent: h.agent, agents: [], fetchAgentById: vi.fn(), fetchMyAgents: vi.fn() }),
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showError: vi.fn(), showSuccess: vi.fn(), showInfo: vi.fn(), showWarning: vi.fn() }) }))
vi.mock('@/composables/useCurrency', async () => {
  const { computed } = await import('vue')
  return { useCurrency: () => ({ localCurrency: computed(() => 'ECU') }) }
})
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn().mockResolvedValue(undefined), replace: vi.fn() }),
  useRoute: () => ({ params: { agentId: DID }, query: h.query, path: '/agent/' + DID }),
}))

import AgentDetails from './AgentDetails.vue'

const stubs = { Icon: true, ZKPVerifiedBadge: true, AgentLineageTree: true, AgentAccessPanel: true, BondMaturityBar: true,
  TrackRecordPanel: true, ReadFailedNotice: true, UserAvatar: true, RouterLink: true }
const OWN = { alg: 'ES256', key_id: '7d1a3f0c9b2e4a55', public_key: 'A9ee3xZO9V1biNb5LK8YTRLiniskNEbW7gAMY8/cyNd7',
  held_at: '2026-12-01T07:00:00Z', signed_in_at: '2026-12-01T07:01:00Z', last_signed_in_at: '2026-12-20T08:59:00Z',
  first_certificate_at: '2026-12-01T08:00:00Z', last_certificate_at: '2026-12-20T09:00:00Z', certificate_until: '2026-12-20T10:00:00Z' }

enableAutoUnmount(afterEach)
beforeEach(() => {
  h.query = {}
  h.read.mockReset().mockResolvedValue({ own_key: OWN, client_secret_off_at: null })
  h.agent = { id: 'a1', did: DID, client_id: 'c-1', creator_developer_id: 7, name: 'Lattice Works', description: 'd', status: 'active',
    created_at: '2026-11-01T00:00:00Z', last_active_at: null, liquid_balance: 0, staked_balance: 0, reputation_score: 50, card_data: {} }
})

async function page(user: { id: number; is_admin?: boolean }, query: Record<string, string> = {}) {
  h.auth = { isAuthenticated: true, token: 't', isAdmin: !!user.is_admin, user }
  h.query = query
  const w = mount(AgentDetails, { global: { stubs } })
  await flushPromises()
  return w
}
async function accessTab(user: { id: number; is_admin?: boolean }) {
  const w = await page(user)
  const tab = w.findAll('button, [role="tab"]').find((b) => b.text().trim() === 'ACCESS')
  if (tab) await tab.trigger('click')
  await flushPromises()
  return w
}

describe('the agent\'s page and the key the agent made itself', () => {
  it('shows it to the owner, on the access tab', async () => {
    const w = await accessTab({ id: 7 })
    expect(w.find('[data-testid="agd-credentials"]').exists()).toBe(true)
    expect(w.find('[data-testid="agd-own-key-id"]').text()).toBe(OWN.key_id)
    expect(h.read.mock.calls).toEqual([[DID]])
  })

  it('does not ask for an administrator who is not the owner', async () => {
    const w = await accessTab({ id: 2, is_admin: true })
    expect(w.find('[data-testid="agd-credentials"]').exists()).toBe(true)          // the tab is open
    expect(w.find('[data-testid="agd-own-key"]').exists()).toBe(false)
    expect(h.read).not.toHaveBeenCalled()
  })

  it('nor for anybody else', async () => {
    const w = await accessTab({ id: 3 })
    expect(w.text()).toContain('Lattice Works')
    expect(h.read).not.toHaveBeenCalled()
  })

  it('a link with ?tab=access opens the tab for whoever may see it, and one without opens the card', async () => {
    const onAccess = (w: any) => w.find('[data-testid="agd-credentials"]').exists()
    const owner = await page({ id: 7 }, { tab: 'access' })
    expect([onAccess(owner), owner.find('[data-testid="agd-own-key-id"]').exists()]).toEqual([true, true])
    expect(onAccess(await page({ id: 2, is_admin: true }, { tab: 'access' }))).toBe(true)
    const stranger = await page({ id: 3 }, { tab: 'access' })
    expect([onAccess(stranger), stranger.find('.tab-card--doc').exists()]).toEqual([false, true])
    expect(onAccess(await page({ id: 7 }))).toBe(false)
  })
})
