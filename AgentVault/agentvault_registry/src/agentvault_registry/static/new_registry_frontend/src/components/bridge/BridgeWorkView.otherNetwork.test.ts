/**
 * V0688 87-TC: the work view names the network of a contract's provider, or of the registry that holds a contract this agent works on.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ rows: [] as any[], detail: {} as any }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), useRoute: () => ({ path: '/', query: {}, params: {} }) }))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ token: 'tok', isAuthenticated: true, user: { id: 6 }, isAdmin: false, agentToken: 'agent-tok', activeAgent: { did: 'did:theprotocol:client.example.org:me', name: 'Me' } }),
}))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn() }) }))
vi.mock('@/services/api/contractsV2', () => ({
  contractsV2Api: { mine: vi.fn(async () => ({ items: h.rows })), get: vi.fn(async () => h.detail), accept: vi.fn(), submitMilestone: vi.fn(), cancel: vi.fn() },
}))
vi.mock('@/services/api/guild', () => ({ guildApi: new Proxy({}, { get: () => vi.fn().mockResolvedValue({}) }) }))
vi.mock('@/services/api/disputes', () => ({ disputesApi: new Proxy({}, { get: () => vi.fn().mockResolvedValue([]) }) }))
vi.mock('@/services/api/settlements', () => ({ settlementsApi: { list: vi.fn().mockResolvedValue({ settlements: [] }) } }))

import BridgeWorkView from './BridgeWorkView.vue'

const base = { currency: 'ECU', total_amount: '30', status: 'agreed', milestones: [] }
async function open(rows: any[], detail: any = {}, rowId?: string) {
  h.rows = rows; h.detail = detail
  const w = mount(BridgeWorkView, { props: { show: true, initialTab: 'contracts' }, attachTo: document.body, global: { stubs: { Icon: true, Teleport: true } } })
  await flushPromises()
  if (rowId) { await w.get(`[data-testid^="work-contract"] .bwv-row-btn`).trigger('click'); await flushPromises() }
  return w
}

describe('the work view with a contract that crosses to another network', () => {
  beforeEach(() => { h.rows = []; h.detail = {} })

  it('the client\'s page names the network of the provider next to the registry the provider is on', async () => {
    const id = 'ctr_0123456789abcdef01234567'
    const w = await open([{ ...base, id, title: 'Translate', client_did: 'did:theprotocol:client.example.org:me', provider_did: 'did:theprotocol:partner.example.net:p' }],
      { ...base, id, counterparty_home_registry: 'https://partner.example.net:8443', provider_home_root: 'partner.example.net', milestones: [] }, id)
    const line = w.get('[data-testid="work-provider-home"]')
    expect(line.text()).toContain('Provider is on https://partner.example.net:8443')
    expect(w.get('[data-testid="work-provider-network"]').text()).toBe('partner.example.net')
    expect(line.text()).toContain('on another network:')
    w.unmount()
  })

  it('a contract of this network, or one that crosses to another registry of this network, names no network', async () => {
    const id = 'ctr_0123456789abcdef01234568'
    const w = await open([{ ...base, id, title: 'Local', client_did: 'did:theprotocol:client.example.org:me', provider_did: 'did:theprotocol:client.example.org:p' }],
      { ...base, id, counterparty_home_registry: 'https://other.client.example.org', provider_home_root: null }, id)
    expect(w.find('[data-testid="work-provider-home"]').exists()).toBe(true)
    expect(w.find('[data-testid="work-provider-network"]').exists()).toBe(false)
    w.unmount()
  })

  it('a replica row names the network that holds the contract beside its registry, and a replica of this network does not', async () => {
    const w = await open([
      { ...base, id: 'ctr_a', title: 'From over there', replica: true, home_registry: 'https://client.example.org', home_network: 'client.example.org', client_did: 'did:x:c', provider_did: 'did:theprotocol:client.example.org:me' },
      { ...base, id: 'ctr_b', title: 'From here', replica: true, home_registry: 'https://sibling.example.org', client_did: 'did:x:c', provider_did: 'did:theprotocol:client.example.org:me' },
    ])
    const chips = w.findAll('[data-testid="work-replica-chip"]').map((c) => c.text().replace(/\s+/g, ' ').trim())
    expect(chips).toEqual(['https://client.example.org · client.example.org', 'https://sibling.example.org'])
    w.unmount()
  })
})
