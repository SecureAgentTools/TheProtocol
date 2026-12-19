import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

/**
 * V0686 86-CF (the console proof of V0685 cut 9, lifecycle 156 on sandbox-b: "Needs you at 390 px, with the note: its bottom edge is 3 px under the
 * tab bar's top edge"). The attention queue (Needs you, Home) reads its rows 1.2 s after the page is drawn, and the page grows when they land: on
 * sandbox-b two open votes made the Emergency door 3 px longer than the room under it for a page the check had scrolled to its end BEFORE they came.
 * The suite's settle (half a second with no request running) cannot tell that a read has not started, so the panel now says it: `data-ready` is
 * "false" until its first read is done, none is running and the other registries have answered or been named, and "true" after. A reload puts it back
 * to "false" while it runs.
 * BASE: the attribute is not there on 168dcc734, so each case fails on it.
 */
const h = vi.hoisted(() => ({
  getProposals: vi.fn(), getMyVotes: vi.fn(), mine: vi.fn(), guildMine: vi.fn(), getMyStakingStats: vi.fn(),
  getAttestationsByDid: vi.fn(), getAgentDisputes: vi.fn(), listPending: vi.fn(),
}))
vi.mock('@/services/api/governance', () => ({ governanceApi: { getProposals: h.getProposals, getMyVotes: h.getMyVotes } }))
vi.mock('@/services/api/workflows', () => ({ workflowsApi: { mine: async () => ({ workflows: [] }), get: async () => ({ steps: [] }) } }))
vi.mock('@/services/api/contractsV2', () => ({ contractsV2Api: { mine: h.mine } }))
vi.mock('@/services/api/guild', () => ({ guildApi: { mine: h.guildMine } }))
vi.mock('@/services/api/staking', () => ({ stakingApi: { getMyStakingStats: h.getMyStakingStats } }))
vi.mock('@/services/api/attestations', () => ({ attestationsApi: { getAttestationsByDid: h.getAttestationsByDid } }))
vi.mock('@/services/api/disputes', () => ({ disputesApi: { getAgentDisputes: h.getAgentDisputes } }))
vi.mock('@/services/api/fundingAdmin', () => ({ fundingAdminService: { listPending: h.listPending } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: { did: 'did:theprotocol:test:agent-1', name: 'Agent One' }, isAdmin: false }) }))
vi.mock('@/stores/notifications', () => ({ useNotificationStore: () => ({ unreadCount: 0, items: [] }) }))
vi.mock('@/stores/sessions', () => ({ useSessionHub: () => ({}) }))
vi.mock('@/composables/usePrivacy', () => ({ usePrivacy: () => ({ money: (x: unknown) => String(x) }) }))
vi.mock('@/composables/useI18n', () => ({
  useI18n: () => ({ t: (k: string, f?: unknown) => (typeof f === 'string' ? f : k), tp: (k: string, f?: unknown) => (typeof f === 'string' ? f : k) }),
}))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock('@/services/agentCredentialsStore', () => ({ agentCredentialsStore: { isSealedLocked: () => false, getAllCredentials: () => [] } }))
vi.mock('@/composables/useFrameManifest', () => ({ currentFrameManifest: () => null }))
vi.mock('@/services/frameManifest', () => ({ entryByOrigin: () => null }))
vi.mock('@/composables/useFocusTrap', () => ({ useFocusTrap: () => {} }))
vi.mock('@/services/appLocale', () => ({ appLocale: () => 'en' }))

import BridgeAttention from './BridgeAttention.vue'

const ROOT = '[data-testid="bridge-attention"]'
function mountQueue() {
  return mount(BridgeAttention, { props: { show: true, inline: true }, global: { stubs: { Icon: true, RouterLink: true } } })
}
const ready = (w: ReturnType<typeof mountQueue>) => w.get(ROOT).attributes('data-ready')

beforeEach(() => {
  vi.useFakeTimers()
  for (const f of Object.values(h)) { f.mockReset(); f.mockResolvedValue([]) }
})
afterEach(() => { vi.useRealTimers() })

describe('the attention queue says when its rows have arrived', () => {
  it('is not ready when it is drawn, nor while its first read is still ahead (1.2 s)', async () => {
    const w = mountQueue()
    expect(ready(w)).toBe('false')
    await vi.advanceTimersByTimeAsync(1000)
    expect(ready(w)).toBe('false')
    expect(h.getProposals, 'nothing has been asked yet: this is the half second of quiet a suite\'s settle takes for done').not.toHaveBeenCalled()
    w.unmount()
  })

  it('is not ready while a read is still running, and is ready when it has answered', async () => {
    let answer: (v: unknown) => void = () => {}
    h.getProposals.mockReturnValue(new Promise((r) => { answer = r }))
    const w = mountQueue()
    await vi.advanceTimersByTimeAsync(1300)
    expect(h.getProposals).toHaveBeenCalledTimes(1)
    expect(ready(w), 'the read is out; its rows are not here').toBe('false')
    answer([])
    await flushPromises()
    await vi.advanceTimersByTimeAsync(10)
    expect(ready(w)).toBe('true')
    w.unmount()
  })

  it('is ready when a read failed too: the failure is named on the panel, and waiting on it would wait for ever', async () => {
    h.getProposals.mockRejectedValue(new Error('HTTP 503'))
    const w = mountQueue()
    await vi.advanceTimersByTimeAsync(1300)
    await flushPromises()
    expect(ready(w)).toBe('true')
    w.unmount()
  })

  it('goes back to "false" while a reload runs, and to "true" when it is done', async () => {
    const w = mountQueue()
    await vi.advanceTimersByTimeAsync(1300)
    await flushPromises()
    expect(ready(w)).toBe('true')
    let answer: (v: unknown) => void = () => {}
    h.getProposals.mockReturnValue(new Promise((r) => { answer = r }))
    void (w.vm as any).reload()
    await flushPromises()
    expect(ready(w)).toBe('false')
    answer([])
    await flushPromises()
    await vi.advanceTimersByTimeAsync(10)
    expect(ready(w)).toBe('true')
    w.unmount()
  })
})
