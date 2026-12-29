/**
 * V0690 90-RM (C12): opened from a thread with an agent, the work view's filing form stands open with that agent as the
 * respondent. The harness is BridgeWorkView.otherNetwork.test.ts's.
 */
import { describe, expect, it, vi } from 'vitest'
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

const DID = 'did:theprotocol:client.example.org:other'
async function open(props: Record<string, any>) {
  const w = mount(BridgeWorkView, { props: { show: true, ...props }, attachTo: document.body, global: { stubs: { Icon: true, Teleport: true } } })
  await flushPromises()
  return w
}
const respondent = (w: any) => w.find('[data-testid="work-fd-did"]')

describe('the work view opened against somebody', () => {
  it('shows the filing form with that agent named', async () => {
    const w = await open({ initialTab: 'disputes', against: DID, landSeq: 1 })
    expect((respondent(w).element as HTMLInputElement).value).toBe(DID)
    w.unmount()
  })

  it('names them again when the thread\'s door is used a second time, and not when opened otherwise', async () => {
    const w = await open({ initialTab: 'disputes', landSeq: 1 })
    expect(respondent(w).exists()).toBe(false)
    await w.setProps({ against: DID, landSeq: 2 })
    await flushPromises()
    expect((respondent(w).element as HTMLInputElement).value).toBe(DID)
    w.unmount()
  })
})
