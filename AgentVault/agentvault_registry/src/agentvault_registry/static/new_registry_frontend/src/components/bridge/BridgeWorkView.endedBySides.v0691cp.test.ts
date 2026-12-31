/** V0691 91-CP: the work view names a dispute the two sides ended themselves by what they did, in its row and its detail. */
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ rows: [] as any[] }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), useRoute: () => ({ path: '/', query: {}, params: {} }) }))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ token: 'tok', isAuthenticated: true, user: { id: 6 }, isAdmin: false, agentToken: 'agent-tok',
    activeAgent: { did: 'did:theprotocol:client.example.org:me', name: 'Me' }, availableAgents: [] }),
}))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showSuccess: vi.fn(), showError: vi.fn() }) }))
vi.mock('@/services/api/contractsV2', () => ({ contractsV2Api: { mine: vi.fn(async () => ({ items: [] })), get: vi.fn() } }))
vi.mock('@/services/api/guild', () => ({ guildApi: new Proxy({}, { get: () => vi.fn().mockResolvedValue({}) }) }))
vi.mock('@/services/api/disputes', () => ({
  disputesApi: new Proxy({}, { get: (_t, name) => name === 'getAgentDisputes' ? vi.fn(async () => h.rows)
    : name === 'getDispute' ? vi.fn(async () => h.rows[0]) : vi.fn().mockResolvedValue([]) }),
}))
vi.mock('@/services/api/settlements', () => ({ settlementsApi: { list: vi.fn().mockResolvedValue({ settlements: [] }) } }))

import BridgeWorkView from './BridgeWorkView.vue'

const row = (ruled_by: number | null, kind: string) => ({ id: 5, status: 'dismissed', ruling: 'DISMISSED', ruled_by,
  claimant_did: 'did:theprotocol:client.example.org:me', respondent_did: 'did:theprotocol:client.example.org:other',
  complainant_did: 'did:theprotocol:client.example.org:me', defendant_did: 'did:theprotocol:client.example.org:other',
  created_at: '2026-12-28T10:00:00+00:00', evidence: [], outcome: { money: { kind } } })

async function opened(r: ReturnType<typeof row>) {
  h.rows = [r]
  const w = mount(BridgeWorkView, { props: { show: true, initialTab: 'disputes', landSeq: 1 }, attachTo: document.body,
    global: { stubs: { Icon: true, Teleport: true } } })
  await flushPromises()
  const chip = w.find('[data-testid="work-dispute"] .bwv-chip').text()
  await w.find('[data-testid="work-dispute"] .bwv-row-btn').trigger('click')
  await flushPromises()
  return { w, chip, detail: w.find('[data-testid="work-dispute-detail"]').text() }
}

describe('a dispute row of the work view', () => {
  it('says what the sides did, and shows no ruling', async () => {
    const { w, chip, detail } = await opened(row(null, 'let_go'))
    expect(chip).toBe('Let go')
    expect(detail).toContain('Let go. The two sides settled it between themselves. No ruling was made.')
    expect(detail).not.toContain('DISMISSED')
    w.unmount()
  })

  it('CONTROL: a ruled dismissal keeps its status and its ruling', async () => {
    const { w, chip, detail } = await opened(row(3, 'contract_split'))
    expect(chip).toBe('dismissed')
    expect(detail).toContain('DISMISSED')
    w.unmount()
  })
})
