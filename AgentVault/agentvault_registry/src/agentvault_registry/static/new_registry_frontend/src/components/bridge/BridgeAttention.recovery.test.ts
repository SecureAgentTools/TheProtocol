/**
 * V0685 85-PM3 (the console proof of cut 6, the recovery sweep on pocket/needs-you): the page said "Nothing is waiting on you." in a document
 * that had been opened while the registry did not answer and came back, where a fresh load shows an open vote. Two ways to that sentence, both
 * claims made before the page could look:
 *   - before its first read had finished the panel counted 0 and drew the all-clear (the first read starts 1.2 s after it appears);
 *   - with no acting agent because the agent's own sign-in had no answer, the agent-side reads were not made and the answer was still "nothing".
 * The panel claims nothing before it has looked, says so when the agent could not sign in (count absent, not 0), reads again by itself when the
 * agent is back, and offers "Read again" where reads failed. RED before: the all-clear and the count of 0 in the first two, no button in the last.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({
  auth: null as any, notifItems: [] as any[],
  getProposals: vi.fn(), getMyVotes: vi.fn(), mine: vi.fn(), guildMine: vi.fn(), getMyStakingStats: vi.fn(),
  getAttestationsByDid: vi.fn(), getAgentDisputes: vi.fn(), listPending: vi.fn(), workflowsMine: vi.fn(),
}))
vi.mock('@/services/api/governance', () => ({ governanceApi: { getProposals: h.getProposals, getMyVotes: h.getMyVotes } }))
vi.mock('@/services/api/workflows', () => ({ workflowsApi: { mine: h.workflowsMine, get: async () => ({ steps: [] }) } }))
vi.mock('@/services/api/contractsV2', () => ({ contractsV2Api: { mine: h.mine } }))
vi.mock('@/services/api/guild', () => ({ guildApi: { mine: h.guildMine } }))
vi.mock('@/services/api/staking', () => ({ stakingApi: { getMyStakingStats: h.getMyStakingStats } }))
vi.mock('@/services/api/attestations', () => ({ attestationsApi: { getAttestationsByDid: h.getAttestationsByDid } }))
vi.mock('@/services/api/disputes', () => ({ disputesApi: { getAgentDisputes: h.getAgentDisputes } }))
vi.mock('@/services/api/fundingAdmin', () => ({ fundingAdminService: { listPending: h.listPending } }))
vi.mock('@/stores/auth', async () => {
  const { reactive } = await import('vue')
  h.auth = reactive({
    activeAgent: null as any, isAdmin: false, token: '', agentLoading: false, agentFetchFailed: false, outage: false,
    agentSignInWasAnOutage(this: { outage: boolean }) { return this.outage },
  })
  return { useAuthStore: () => h.auth }
})
vi.mock('@/stores/notifications', () => ({ useNotificationStore: () => ({ unreadCount: 0, items: h.notifItems }) }))
vi.mock('@/stores/sessions', () => ({ useSessionHub: () => ({ ensureAgentToken: async () => 'far.jwt', lastAgentError: {} }) }))
vi.mock('@/composables/usePrivacy', () => ({ usePrivacy: () => ({ money: (x: unknown) => String(x) }) }))
vi.mock('@/composables/useI18n', () => ({
  useI18n: () => ({ t: (k: string, f?: unknown) => (typeof f === 'string' ? f : k), tp: (k: string, f?: unknown) => (typeof f === 'string' ? f : k) }),
}))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock('@/services/agentCredentialsStore', () => ({ agentCredentialsStore: { isSealedLocked: () => false, getAllCredentials: () => ({}) } }))
vi.mock('@/composables/useFrameManifest', () => ({ currentFrameManifest: () => null }))
vi.mock('@/services/frameManifest', () => ({ entryByOrigin: () => null }))
vi.mock('@/composables/useFocusTrap', () => ({ useFocusTrap: () => {} }))
vi.mock('@/services/appLocale', () => ({ appLocale: () => 'en' }))

import BridgeAttention from './BridgeAttention.vue'

const OPEN_VOTE = { id: 'p1', title: 'An open vote', status: 'active', proposalType: 'standard', votingEnd: new Date(Date.now() + 3_600_000).toISOString() }
const badGateway = () => Object.assign(new Error('Request failed with status code 502'), { response: { status: 502 } })
const AGENT = { did: 'did:theprotocol:test:agent-1', name: 'Agent One' }
const lastCount = (w: ReturnType<typeof mount>) => (w.emitted('count') || []).map((e) => e[0]).pop()
const pageOf = (props: Record<string, unknown> = {}) => mount(BridgeAttention, { props: { show: false, inline: true, decisionsOnly: true, ...props }, global: { stubs: { Icon: true } } })
async function opened(props: Record<string, unknown> = {}) {
  const w = pageOf(props)
  await w.setProps({ show: true })
  for (let i = 0; i < 8; i++) await flushPromises()
  return w
}

beforeEach(() => {
  for (const f of Object.values(h)) if (typeof f === 'function' && 'mockReset' in f) { (f as any).mockReset(); (f as any).mockResolvedValue([]) }
  h.getMyStakingStats.mockResolvedValue({})
  h.notifItems.splice(0, h.notifItems.length)
  h.getProposals.mockResolvedValue([OPEN_VOTE])
  h.mine.mockResolvedValue({ items: [] })
  h.workflowsMine.mockResolvedValue({ workflows: [] })
  Object.assign(h.auth, { activeAgent: AGENT, outage: false, agentLoading: false, agentFetchFailed: false })
})
afterEach(() => { vi.useRealTimers() })

describe('it claims nothing before it has looked', () => {
  it('shows no all-clear and counts nothing in the first moments, before its first read has finished', async () => {
    const w = pageOf({ show: true })          // the first read is a timer of 1.2 s
    await flushPromises()
    expect(w.find('[data-testid="bat-clear"]').exists(), 'the all-clear was drawn before any read').toBe(false)
    expect(lastCount(w), 'a count of 0 was reported before any read').toBeNull()
  })

  it('then looks, and shows what is there (control: the first read still runs on its own)', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const w = pageOf({ show: true })
    await vi.advanceTimersByTimeAsync(1400)
    vi.useRealTimers()
    for (let i = 0; i < 8; i++) await flushPromises()
    expect(w.find('[data-testid="bat-vote"]').exists()).toBe(true)
    expect(lastCount(w)).toBe(1)
  })
})

describe('with the agent not signed in because the registry did not answer', () => {
  beforeEach(() => { Object.assign(h.auth, { activeAgent: null, outage: true }); h.getProposals.mockResolvedValue([]) })

  it('draws no all-clear and reports no count, and says the agent has not answered', async () => {
    const w = await opened()
    expect(w.find('[data-testid="bat-clear"]').exists(), 'said nothing is waiting with the agent unread').toBe(false)
    expect(lastCount(w), 'reported 0 for a queue that was not read').toBeNull()
    expect(w.find('[data-testid="bat-blind-signin"]').exists()).toBe(true)
    expect(w.find('[data-testid="bat-blind-agent"]').exists(), 'the "pick an agent" note is the wrong note here').toBe(false)
  })

  it('a source that did answer with nothing to count (a read notice) does not turn the unread agent into "nothing"', async () => {
    h.notifItems.push({ id: 'n1', read: true, title: 'an old notice' })
    const w = await opened()
    expect(w.find('[data-testid="bat-clear"]').exists(), 'said nothing is waiting over an agent that has not answered').toBe(false)
    expect(lastCount(w), 'reported 0 over an agent that has not answered').toBeNull()
    expect(w.find('[data-testid="bat-blind-signin"]').exists()).toBe(true)
  })

  it('reads again by itself when the agent signs in, and shows what a fresh load shows', async () => {
    h.getProposals.mockResolvedValue([OPEN_VOTE])
    const w = await opened()
    h.auth.outage = false; h.auth.activeAgent = AGENT
    for (let i = 0; i < 8; i++) await flushPromises()
    expect(w.find('[data-testid="bat-blind-signin"]').exists()).toBe(false)
    expect(w.find('[data-testid="bat-vote"]').exists()).toBe(true)
    expect(lastCount(w)).toBe(1)
  })

  it('a person who has no agent at all (no outage, nothing loading) still gets the plain all-clear (control)', async () => {
    h.auth.outage = false
    const w = await opened()
    expect(w.get('[data-testid="bat-clear"]').text()).toBe('Nothing is waiting on you.')
    expect(w.find('[data-testid="bat-blind-agent"]').exists()).toBe(true)
    expect(lastCount(w)).toBe(0)
  })
})

describe('after reads that failed', () => {
  it('offers Read again, and a second look that is answered shows what a fresh load shows', async () => {
    h.getProposals.mockRejectedValueOnce(badGateway())
    const w = await opened()
    expect(w.find('[data-testid="bat-blind-failed"]').exists()).toBe(true)
    expect(w.find('[data-testid="bat-vote"]').exists()).toBe(false)
    await w.get('[data-testid="bat-retry"]').trigger('click')
    for (let i = 0; i < 8; i++) await flushPromises()
    expect(w.find('[data-testid="bat-blind-failed"]').exists()).toBe(false)
    expect(w.find('[data-testid="bat-retry"]').exists()).toBe(false)
    expect(w.find('[data-testid="bat-vote"]').exists()).toBe(true)
  })

  it('offers nothing to press when nothing failed (control)', async () => {
    const w = await opened()
    expect(w.find('[data-testid="bat-retry"]').exists()).toBe(false)
  })
})
