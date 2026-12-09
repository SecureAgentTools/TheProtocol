import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises, enableAutoUnmount } from '@vue/test-utils'

/**
 * V0682 82-FH (D5): the owner of an agent whose account is held reads the hold on the agent's page at once, in the words
 * the registry sent (the notification and the webhook carry the same statement of reasons). Only the owner asks for its
 * holds; a visitor's page makes no such request. A hold on the account the agent spends (a spawned agent without a
 * wallet) shows on that agent too; a hold on another of the owner's agents does not. A hold in trial mode says so.
 */
const h = vi.hoisted(() => ({ agent: null as any, user: { id: 2, is_admin: false } as any, holds: [] as any[], gets: [] as string[] }))
vi.mock('@/services/api/client', () => ({
  apiClient: {
    get: vi.fn((url: string) => {
      h.gets.push(url)
      if (url === '/developers/me/funds-holds') return Promise.resolve({ data: { mode: 'shadow', holds: h.holds } })
      return Promise.reject(Object.assign(new Error('404'), { response: { status: 404 } }))
    }),
    post: vi.fn().mockRejectedValue(new Error('no')), patch: vi.fn().mockRejectedValue(new Error('no')),
  },
}))
vi.mock('@/services/api/agentAuthz', () => ({ agentAuthzApi: { get: vi.fn().mockRejectedValue(new Error('no')) } }))
vi.mock('@/services/api/reputationBond', () => ({
  reputationBondApi: { getAgentReputation: vi.fn().mockRejectedValue(new Error('no')) },
  hiddenUntilBonded: () => false,
}))
vi.mock('@/stores/agents', () => ({
  useAgentStore: () => ({ currentAgent: h.agent, agents: [], fetchAgentById: vi.fn(), fetchMyAgents: vi.fn() }),
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true, token: 't', user: h.user }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showError: vi.fn(), showSuccess: vi.fn(), showInfo: vi.fn(), showWarning: vi.fn() }) }))
vi.mock('@/composables/useCurrency', async () => {
  const { computed } = await import('vue')
  return { useCurrency: () => ({ localCurrency: computed(() => 'ECU') }) }
})
const DID = 'did:theprotocol:eu.test:held-agent'
const KID = 'did:theprotocol:eu.test:walletless-kid'
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn().mockResolvedValue(undefined), replace: vi.fn() }),
  useRoute: () => ({ params: { agentId: 'did:theprotocol:eu.test:held-agent' }, query: {}, path: '/agent/x' }),
}))

import AgentDetails from './AgentDetails.vue'

const stubs = { Icon: true, ZKPVerifiedBadge: true, AgentLineageTree: true, AgentAccessPanel: true, BondMaturityBar: true,
  TrackRecordPanel: true, ReadFailedNotice: true, UserAvatar: true, RouterLink: true, QuantumCard: true }
const agentOf = (did: string, owner: number) => ({ id: 'a1', did, name: 'Held Works', description: 'd', status: 'active',
  created_at: '2026-11-01T00:00:00Z', last_active_at: null, liquid_balance: 0, staked_balance: 0, reputation_score: 50,
  card_data: { name: 'Held Works' }, creator_developer_id: owner })
const hold = (over: Record<string, any>) => ({ hold_id: 'fh_1', agent_did: DID, purse_did: DID, mode: 'enforce',
  message: 'An administrator held the funds of Held Works: a pattern of payments to new accounts in words.', ...over })
const holdReads = () => h.gets.filter((u) => u === '/developers/me/funds-holds')

enableAutoUnmount(afterEach)

beforeEach(() => {
  h.gets = []
  h.user = { id: 2, is_admin: false }
  h.agent = agentOf(DID, 2)
  h.holds = []
  ;(globalThis as any).fetch = vi.fn(() => Promise.resolve({ ok: false, status: 404, json: () => Promise.resolve({}) }))
})

describe('the owner reads a funds hold on the agent page', () => {
  it('a hold on this agent: the banner with the registry\'s own statement of reasons', async () => {
    h.holds = [hold({})]
    const w = mount(AgentDetails, { global: { stubs } })
    await flushPromises()
    const b = w.findAll('[data-testid="agd-funds-hold"]')
    expect(b).toHaveLength(1)
    expect(b[0].text()).toContain('a pattern of payments to new accounts in words')
    expect(b[0].text()).toContain("This agent's funds are held")
    expect(b[0].attributes('data-hold')).toBe('fh_1')
  })

  it('a hold in trial mode says it is a trial', async () => {
    h.holds = [hold({ mode: 'shadow' })]
    const w = mount(AgentDetails, { global: { stubs } })
    await flushPromises()
    const b = w.find('[data-testid="agd-funds-hold"]')
    expect(b.text()).toContain('Funds hold, in trial mode')
    expect(b.classes()).toContain('agd-funds-hold--trial')
  })

  it('a hold on the account this agent spends shows here; a hold on another agent does not', async () => {
    h.agent = agentOf(KID, 2)
    h.holds = [hold({ hold_id: 'fh_purse', agent_did: 'did:theprotocol:eu.test:parent', purse_did: KID }),
               hold({ hold_id: 'fh_other', agent_did: 'did:theprotocol:eu.test:other', purse_did: 'did:theprotocol:eu.test:other' })]
    const w = mount(AgentDetails, { global: { stubs } })
    await flushPromises()
    const b = w.findAll('[data-testid="agd-funds-hold"]')
    expect(b.map((x) => x.attributes('data-hold'))).toEqual(['fh_purse'])
  })

  it('no hold: no banner', async () => {
    const w = mount(AgentDetails, { global: { stubs } })
    await flushPromises()
    expect(holdReads()).toHaveLength(1)
    expect(w.find('[data-testid="agd-funds-hold"]').exists()).toBe(false)
  })

  it('a visitor\'s page asks for no holds and shows none', async () => {
    h.agent = agentOf(DID, 99)
    h.holds = [hold({})]
    const w = mount(AgentDetails, { global: { stubs } })
    await flushPromises()
    expect(holdReads()).toHaveLength(0)
    expect(w.find('[data-testid="agd-funds-hold"]').exists()).toBe(false)
  })
})
