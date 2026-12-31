/**
 * 90-GD: "Received (settled)" on the phone's Work page says what ARRIVED: here what each settlement says the worker got (`worker_paid`,
 * the page calculates nothing); work paid on another registry is counted without a sum; "0" only when both reads answered and nothing was paid.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const ME = 'did:theprotocol:eu.test:my-agent'
const h = vi.hoisted(() => ({ guild: {} as Record<string, any> }))
vi.mock('vue-router', () => ({ useRoute: () => ({ path: '/pocket/earn', query: {}, params: {} }),
  useRouter: () => ({ push: vi.fn().mockResolvedValue(undefined), replace: vi.fn().mockResolvedValue(undefined) }), RouterLink: { template: '<a><slot /></a>' } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ token: 'dev-tok', user: { id: 7 }, activeAgent: { did: ME, name: 'Mine' }, availableAgents: [{ did: ME, name: 'Mine' }] }) }))
vi.mock('@/composables/usePocketAgent', async () => {
  const { ref } = await import('vue')
  return { usePocketAgent: () => ({ credAgents: ref([{ did: ME, name: 'Mine' }]), noAgentReason: ref(null), chooseReason: ref(null),
    ensureAgentFor: vi.fn().mockResolvedValue(true), restoreActing: vi.fn() }) }
})
vi.mock('@/composables/usePocketLock', async () => {
  const { ref } = await import('vue')
  return { usePocketLock: () => ({ enabled: ref(false), verify: vi.fn() }) }
})
vi.mock('@/composables/useActingContext', async () => {
  const { ref } = await import('vue')
  return { useActingContext: () => ({ actingCurrencyLabel: ref('ECU') }) }
})
vi.mock('@/composables/useCurrency', async () => {
  const { ref } = await import('vue')
  return { useCurrency: () => ({ localCurrency: ref('ECU') }) }
})
vi.mock('@/composables/useRegistryConfig', async (keep) => ({ ...(await keep<Record<string, unknown>>()),
  loadRegistryConfig: vi.fn().mockResolvedValue({ guild_acceptance_mode: 'off' }) }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn().mockResolvedValue({ data: {} }), post: vi.fn() } }))
vi.mock('@/services/api/reputationBond', () => ({ reputationBondApi: { getAgentReputation: vi.fn().mockResolvedValue({}) } }))
vi.mock('@/services/api/guild', () => ({
  guildApi: new Proxy({}, { get: (_t, k: string) => (h.guild[k] ??= vi.fn().mockResolvedValue({ orders: [], total: 0 })) }),
}))

import PocketEarn from './PocketEarn.vue'

const STUBS = { global: { stubs: { Icon: true, ActingContextNotice: true, RouterLink: true, AgreedTest: true, OtherNetworkWork: true, AgentFinder: true } } }
const paid = (id: string, bounty: number, got: string | null) => ({ id, title: id, bounty, currency: 'ECU', status: 'settled', worker_paid: got,
  my_parties: [{ role: 'worker', agent_did: ME }] })
const elsewhere = (id: string, state: string) => ({ order_id: id, host_key: 'alpha.test', host_registry: 'https://alpha.test', bidder_did: ME, title: id, price: '6', state })

async function yourWork(owned: any, relayed: any = { orders: [] }) {
  h.guild.owned = vi.fn().mockResolvedValue(owned)
  h.guild.relayedWork = relayed instanceof Error ? vi.fn().mockRejectedValue(relayed) : vi.fn().mockResolvedValue(relayed)
  h.guild.myCredentials = vi.fn().mockResolvedValue({ credentials: [] })
  const w = mount(PocketEarn, STUBS)
  await flushPromises()
  await w.findAll('button').find(b => b.text().includes('Your work'))!.trigger('click')
  await flushPromises()
  return w
}
const sum = (w: any) => w.find('[data-testid="pe-earned"]')
const notes = (w: any) => w.findAll('[data-testid="pe-earned-note"]').map((n: any) => n.text())

beforeEach(() => { h.guild = {} })

describe('what arrived, never the price', () => {
  it('adds what each settlement gave the worker: accepted 11 came to 10.725, a ruling of 40 % of 10 to 4', async () => {
    const w = await yourWork({ orders: [paid('a', 11, '10.725'), paid('b', 10, '4'),
      { ...paid('c', 40, null), status: 'awarded' }, { ...paid('d', 12, '11.7'), my_parties: [{ role: 'poster', agent_did: ME }] }], bids: [] })
    expect(sum(w).text()).toBe('14.725 ECU')
    expect(notes(w)).toEqual([])
  })

  it('a ruling that gave nothing is nothing paid: neither in the sum nor in a note', async () => {
    const w = await yourWork({ orders: [paid('a', 10, '0')], bids: [] })
    expect(sum(w).text()).toBe('0 ECU')
    expect(notes(w)).toEqual([])
  })

  it('work done for an organization was paid to it: not in the sum of the agent, and said so', async () => {
    const firm = { ...paid('f', 5, '4'), payee_org_id: 'org-1', payee_org_name: 'Harbor House' }
    const w = await yourWork({ orders: [paid('a', 10, '9.75'), firm], bids: [] })
    expect(sum(w).text()).toBe('9.75 ECU')
    expect(notes(w)).toEqual(['1 paid to an organization, not to this agent.'])
    expect(sum(await yourWork({ orders: [firm], bids: [] })).text()).toBe('0 ECU')       // this agent received nothing
  })

  it('counts what was paid on another registry and names no sum for it', async () => {
    const w = await yourWork({ orders: [], bids: [] }, { orders: [elsewhere('x', 'settled'), elsewhere('y', 'awarded'), elsewhere('z', 'settled')] })
    expect(sum(w).exists()).toBe(false)
    expect(notes(w)).toEqual(['2 paid on other registries; their amounts are not kept here.'])
  })

  it('shows the sum from here and the count from elsewhere together', async () => {
    const w = await yourWork({ orders: [paid('a', 10, '9.75')], bids: [] }, { orders: [elsewhere('x', 'settled')] })
    expect(sum(w).text()).toBe('9.75 ECU')
    expect(notes(w)).toEqual(['1 paid on another registry; its amount is not kept here.'])
  })

  it('does not take the price for an amount the registry did not name', async () => {
    const w = await yourWork({ orders: [paid('a', 10, null)], bids: [] })
    expect(sum(w).exists()).toBe(false)
    expect(notes(w)).toEqual(['1 paid here; the amount is not known.'])
  })

  it('says 0 only when both reads answered and nothing was paid', async () => {
    expect(sum(await yourWork({ orders: [], bids: [] })).text()).toBe('0 ECU')
    expect(sum(await yourWork({ orders: [], bids: [] }, new Error('down'))).text()).toBe('—')
  })

  it('says that only the orders shown are counted while there are more', async () => {
    const w = await yourWork({ orders: [paid('a', 10, '9.75')], bids: [], next_cursor: 'more' })
    expect(notes(w)).toEqual(['Counted over the orders shown here. “Load more” counts the rest.'])
  })
})
