import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises, enableAutoUnmount } from '@vue/test-utils'

/**
 * V0688 88-TD part 4: where an agent's reputation bond can come from, on the agent's page.
 *
 * The registry takes the bond from any agent the developer owns, the agent itself included (POST
 * /developers/me/agents/{did}/reputation-bond, `funder_did`). The page offered only another agent whose card carries the tag
 * `wallet`, so an agent that held the units itself, as the demonstration worker of the walk did, had no door ("Create a wallet
 * agent that holds the amount"). Now: its own balance when that covers the bond (with the shortfall in words when it does not),
 * every other agent of the developer that holds the amount, and a wallet agent as before.
 */
const h = vi.hoisted(() => ({ agent: null as any, block: null as any, agents: [] as any[], fetched: [] as any[], store: null as any, calls: [] as Array<[string, string]>, query: {} as Record<string, string> }))
vi.mock('@/services/api/client', () => ({
  apiClient: {
    get: vi.fn((url: string) => {
      if (url === '/developers/me/funds-holds') return Promise.resolve({ data: { mode: 'shadow', holds: [] } })
      return Promise.reject(Object.assign(new Error('404'), { response: { status: 404 } }))
    }),
    post: vi.fn().mockRejectedValue(new Error('no')), patch: vi.fn().mockRejectedValue(new Error('no')),
  },
}))
vi.mock('@/services/api/agentAuthz', () => ({ agentAuthzApi: { get: vi.fn().mockRejectedValue(new Error('no')) } }))
vi.mock('@/services/api/reputationBond', () => ({
  reputationBondApi: {
    getAgentReputation: vi.fn(() => Promise.resolve(h.block)),
    unlock: vi.fn(), bondBackstop: vi.fn(),
    bondFromWallet: vi.fn((did: string, funder: string) => { h.calls.push([did, funder]); return Promise.resolve({}) }),
  },
  hiddenUntilBonded: () => false,
}))
// the store as the page meets it: `agents` is reactive, and fetchMyAgents fills it with what `h.fetched` holds (the real one reads the developer's agents)
vi.mock('@/stores/agents', async () => {
  const { reactive } = await import('vue')
  const store: any = reactive({ currentAgent: null, agents: [] as any[], fetchAgentById: vi.fn(),
    fetchMyAgents: vi.fn(async () => { store.agents = h.fetched }) })
  h.store = store
  return { useAgentStore: () => store }
})
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true, token: 't', user: { id: 2, is_admin: false } }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showError: vi.fn(), showSuccess: vi.fn(), showInfo: vi.fn(), showWarning: vi.fn() }) }))
vi.mock('@/composables/useCurrency', async () => {
  const { computed } = await import('vue')
  return { useCurrency: () => ({ localCurrency: computed(() => 'PTN') }) }
})
const DID = 'did:theprotocol:partner.test:provider'
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn().mockResolvedValue(undefined), replace: vi.fn() }),
  useRoute: () => ({ params: { agentId: 'did:theprotocol:partner.test:provider' }, query: h.query, path: '/agent/x' }),
}))

import AgentDetails from './AgentDetails.vue'

const stubs = { Icon: true, ZKPVerifiedBadge: true, AgentLineageTree: true, AgentAccessPanel: true, BondMaturityBar: true,
  TrackRecordPanel: true, ReadFailedNotice: true, UserAvatar: true, RouterLink: true, QuantumCard: true }
const agentOf = (owner: number, liquid: number) => ({ id: 'a1', did: DID, name: 'Provider', description: 'd', status: 'active',
  created_at: '2026-11-01T00:00:00Z', last_active_at: null, liquid_balance: liquid, staked_balance: 0, reputation_score: 50,
  card_data: { name: 'Provider' }, creator_developer_id: owner })
const noBond = (backstop = false) => ({ bond: { status: 'none', currency: 'PTN', required_amount: '250' }, mode: 'enforce', treasury_backstop: backstop })
const mine = (did: string, name: string, liquid: number | undefined, wallet = false) =>
  ({ did, name, liquid_balance: liquid, card_data: { tags: wallet ? ['wallet'] : [] } })

enableAutoUnmount(afterEach)
beforeEach(() => {
  h.calls = []
  h.query = {}
  h.block = noBond()
  h.agents = []
  h.fetched = []
  ;(globalThis as any).fetch = vi.fn(() => Promise.resolve({ ok: false, status: 404, json: () => Promise.resolve({}) }))
})

async function page(owner = 2, liquid = 3) {
  h.agent = agentOf(owner, liquid)
  h.store.currentAgent = h.agent
  h.store.agents = h.agents
  h.store.fetchMyAgents.mockClear()
  const w = mount(AgentDetails, { global: { stubs } })
  await flushPromises()
  return w
}

describe('where the bond can come from', () => {
  it('the agent\'s own balance covers it: the door is drawn, enabled, and bonds the agent from itself', async () => {
    const w = await page(2, 300)
    const b = w.find('[data-testid="agd-bond-own"]')
    expect(b.exists(), 'no door for an agent that holds the amount itself').toBe(true)
    expect(b.attributes('disabled')).toBeUndefined()
    await b.trigger('click')
    await flushPromises()
    expect(h.calls).toEqual([[DID, DID]])
    expect(w.find('[data-testid="agd-bond-short"]').exists()).toBe(false)
  })

  it('its own balance is short: the door is drawn disabled, with what it holds against what the bond asks', async () => {
    const w = await page(2, 3)
    const b = w.find('[data-testid="agd-bond-own"]')
    expect(b.exists()).toBe(true)
    expect(b.attributes('disabled')).toBeDefined()
    const short = w.find('[data-testid="agd-bond-own-short"]')
    expect(short.text()).toContain('3')
    expect(short.text()).toContain('250')
    expect(short.text()).toContain('PTN')
    await b.trigger('click')
    expect(h.calls).toEqual([])
  })

  it('nothing holds the amount: the page says so in its own words, and no longer asks for a wallet agent', async () => {
    h.agents = [mine('did:theprotocol:partner.test:other', 'Other', 10)]
    const w = await page(2, 3)
    const line = w.find('[data-testid="agd-bond-short"]')
    expect(line.exists()).toBe(true)
    expect(line.text()).toContain('250')
    expect(w.text()).not.toContain('Create a wallet agent')
    expect(w.find('[data-testid="agd-bond-from"]').exists()).toBe(false)
  })

  it('another agent of the developer that holds the amount is offered, wallet or not, and funds the bond', async () => {
    h.agents = [mine('did:theprotocol:partner.test:rich', 'Rich', 400), mine('did:theprotocol:partner.test:poor', 'Poor', 10)]
    const w = await page(2, 3)
    const from = w.findAll('[data-testid="agd-bond-from"]')
    expect(from).toHaveLength(1)
    expect(from[0].text()).toContain('Rich')
    await from[0].trigger('click')
    await flushPromises()
    expect(h.calls).toEqual([[DID, 'did:theprotocol:partner.test:rich']])
  })

  it('a page opened by its address knows no other agent of the developer: the list is asked for once, and the funder it finds is offered', async () => {
    h.agents = []
    h.fetched = [mine(DID, 'Provider', 3), mine('did:theprotocol:partner.test:rich', 'Rich', 1003)]
    const w = await page(2, 3)
    expect(h.store.fetchMyAgents).toHaveBeenCalledTimes(1)
    const from = w.findAll('[data-testid="agd-bond-from"]')
    expect(from).toHaveLength(1)
    expect(from[0].text()).toContain('Rich')
    expect(w.find('[data-testid="agd-bond-short"]').exists()).toBe(false)
  })

  it('the list is not asked for when it already knows another agent, when the agent holds the amount itself, or on a page of another developer\'s agent', async () => {
    h.agents = [mine('did:theprotocol:partner.test:other', 'Other', 10)]
    await page(2, 3)
    expect(h.store.fetchMyAgents).not.toHaveBeenCalled()
    h.agents = []
    await page(2, 300)
    expect(h.store.fetchMyAgents).not.toHaveBeenCalled()
    await page(3, 3)
    expect(h.store.fetchMyAgents).not.toHaveBeenCalled()
  })

  it('a wallet agent is offered as before, whatever the list knows of its balance, ahead of the others', async () => {
    h.agents = [mine('did:theprotocol:partner.test:rich', 'Rich', 400), mine('did:theprotocol:partner.test:wallet', 'Wallet', undefined, true)]
    const w = await page(2, 3)
    const wallet = w.find('[data-testid="agd-bond-wallet"]')
    expect(wallet.exists()).toBe(true)
    expect(wallet.text()).toContain('Wallet')
    expect(w.findAll('[data-testid="agd-bond-wallet"], [data-testid="agd-bond-from"]').map(x => x.attributes('data-testid')))
      .toEqual(['agd-bond-wallet', 'agd-bond-from'])
    expect(w.find('[data-testid="agd-bond-short"]').exists()).toBe(false)
  })

  it('the agent itself is never listed among the others, and a page of another developer\'s agent gets no door of its own', async () => {
    h.agents = [mine(DID, 'Provider', 900)]
    const w = await page(3, 900)
    expect(w.find('[data-testid="agd-bond-from"]').exists()).toBe(false)
    expect(w.find('[data-testid="agd-bond-own"]').exists()).toBe(false)
  })

  it('a bond that is already placed shows none of these doors', async () => {
    h.block = { bond: { status: 'locked', amount: '250', currency: 'PTN', required_amount: '250', funded_by: 'self' }, mode: 'enforce', treasury_backstop: false }
    const w = await page(2, 900)
    expect(w.find('[data-testid="agd-bond-own"]').exists()).toBe(false)
    expect(w.find('[data-testid="agd-bond-short"]').exists()).toBe(false)
  })

  it('a link with ?bond=1 (the Bridge door\'s line) brings the bond block into view once it is drawn; without it the page does not scroll', async () => {
    const scrolled = vi.fn()
    ;(Element.prototype as any).scrollIntoView = scrolled
    await page(2, 3)
    expect(scrolled).not.toHaveBeenCalled()
    h.query = { bond: '1' }
    await page(2, 3)
    expect(scrolled).toHaveBeenCalledTimes(1)
  })
})
