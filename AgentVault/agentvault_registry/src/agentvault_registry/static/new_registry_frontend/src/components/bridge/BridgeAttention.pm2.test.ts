/**
 * V0685 85-PM2: Needs you counts two more decisions, a code change's members' ballot and a step of the person's own workflow run that
 * waits for an act, each its own row with a door to the desktop console. In Pocket (`consoleDoors`) the row says it opens the full
 * console and the door records the choice; each source fails alone and names what it could not read.
 * BASE (85-PM tip 56d0eb71f): a code change ballot was an ordinary open vote ("bat-vote") that opened Pocket's senate sheet, and no
 * workflow step was read.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({
  proposals: [] as any[], myVotes: [] as any[], mine: vi.fn(), get: vi.fn(), push: vi.fn(), remember: vi.fn(),
  agent: { value: { did: 'did:theprotocol:me', name: 'Me' } as null | Record<string, string> },
}))
vi.mock('@/services/api/workflows', () => ({ workflowsApi: { mine: h.mine, get: h.get } }))
vi.mock('@/services/uiMode', () => ({ rememberUiMode: h.remember }))
vi.mock('@/services/api/chat', () => ({ chatApi: { listWaitingApprovals: async () => ({ items: [] }) } }))
vi.mock('@/services/api/liability', () => ({ liabilityApi: { pendingChallenges: async () => ({ challenges: [] }) } }))
vi.mock('@/services/api/governance', () => ({ governanceApi: { getProposals: async () => h.proposals, getMyVotes: async () => h.myVotes } }))
vi.mock('@/services/api/contractsV2', () => ({ contractsV2Api: { mine: async () => [] } }))
vi.mock('@/services/api/guild', () => ({ guildApi: { mine: async () => [] } }))
vi.mock('@/services/api/staking', () => ({ stakingApi: { getMyStakingStats: async () => ({}) } }))
vi.mock('@/services/api/attestations', () => ({ attestationsApi: { getAttestationsByDid: async () => [] } }))
vi.mock('@/services/api/disputes', () => ({ disputesApi: { getAgentDisputes: async () => [] } }))
vi.mock('@/services/api/fundingAdmin', () => ({ fundingAdminService: { listPending: async () => [] } }))
vi.mock('@/services/accessToken', () => ({ readAccessToken: () => '' }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ get activeAgent() { return h.agent.value }, token: '', user: null }) }))
vi.mock('@/stores/notifications', () => ({ useNotificationStore: () => ({ unreadCount: 0, items: [] }) }))
vi.mock('@/stores/sessions', () => ({ useSessionHub: () => ({ ensureAgentToken: async () => '', lastAgentError: {} }) }))
vi.mock('@/composables/usePrivacy', () => ({ usePrivacy: () => ({ money: (x: unknown) => String(x) }) }))
vi.mock('@/composables/useI18n', () => ({
  useI18n: () => ({ t: (k: string, f?: unknown) => (typeof f === 'string' ? f : k), tp: (k: string, f?: unknown) => (typeof f === 'string' ? f : k) }),
}))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: h.push, currentRoute: { value: { path: '/pocket/needs-you' } } }) }))
vi.mock('@/services/agentCredentialsStore', () => ({ agentCredentialsStore: { isSealedLocked: () => false, getAllCredentials: () => ({}) } }))
vi.mock('@/composables/useFrameManifest', () => ({ currentFrameManifest: () => null }))
vi.mock('@/services/frameManifest', () => ({ entryByOrigin: () => null }))
vi.mock('@/composables/useFocusTrap', () => ({ useFocusTrap: () => {} }))
vi.mock('@/services/appLocale', () => ({ appLocale: () => 'en' }))

import BridgeAttention from './BridgeAttention.vue'

const later = () => new Date(Date.now() + 3_600_000 * 30).toISOString()
const ballot = (id: string, type = 'code_change') => ({ id, title: `Change ${id}`, status: 'voting', proposalType: type, votingEnd: later() })
const run = (id: string, n: number) => ({ id, title: `Run ${id}`, status: 'running', created_at: `2026-12-0${n}T00:00:00Z` })
const view = (id: string, steps: any[]) => ({ id, title: `Run ${id}`, status: 'running', steps })
const waiting = (key: string, extra: Record<string, unknown> = {}) => ({ key, role: `Role ${key}`, needs_attention: true, receipt: null, ...extra })

async function open(props: Record<string, unknown> = {}) {
  const w = mount(BridgeAttention, { props: { show: false, ...props }, global: { stubs: { Icon: true } } })
  await w.setProps({ show: true })
  for (let i = 0; i < 8; i++) await flushPromises()
  return w
}
const count = (w: Awaited<ReturnType<typeof open>>) => (w.emitted('count') || []).map((e) => e[0]).pop()

beforeEach(() => {
  h.proposals = []; h.myVotes = []; h.agent.value = { did: 'did:theprotocol:me', name: 'Me' }
  h.mine.mockReset(); h.get.mockReset(); h.push.mockReset(); h.remember.mockReset()
  h.mine.mockResolvedValue({ workflows: [] })
})

describe('code change ballots', () => {
  it('is its own row, not an ordinary open vote, and is a decision', async () => {
    h.proposals = [ballot('c1'), ballot('s1', 'standard')]
    const w = await open({ decisionsOnly: true })
    expect(w.findAll('[data-testid="bat-codechange-vote"]')).toHaveLength(1)
    expect(w.get('[data-testid="bat-codechange-vote"]').text()).toContain('Change c1')
    expect(w.findAll('[data-testid="bat-vote"]').map((r) => r.text().includes('Change s1'))).toEqual([true])
    expect(count(w)).toBe(2)   // each is one decision, counted once: the ballot is not also counted among the ordinary votes
  })

  it('in Pocket the row says it opens the full console, and the door records the choice then goes to the Code changes page', async () => {
    h.proposals = [ballot('c1')]
    const w = await open({ consoleDoors: true })
    expect(w.get('[data-testid="bat-codechange-vote"]').text()).toContain('opens the full console')
    await w.get('[data-testid="bat-codechange-vote"]').trigger('click')
    expect(h.remember).toHaveBeenCalledWith('advanced')
    expect(h.push).toHaveBeenCalledWith('/code-changes')
  })

  it('on the desktop the row carries no such line and the door records nothing', async () => {
    h.proposals = [ballot('c1')]
    const w = await open()
    expect(w.get('[data-testid="bat-codechange-vote"]').text()).not.toContain('opens the full console')
    await w.get('[data-testid="bat-codechange-vote"]').trigger('click')
    expect(h.remember).not.toHaveBeenCalled()
    expect(h.push).toHaveBeenCalledWith('/code-changes')
  })

  it('a ballot already voted leaves the row and the count', async () => {
    h.proposals = [ballot('c1'), ballot('c2')]
    h.myVotes = [{ proposalId: 'c1' }]
    const w = await open({ decisionsOnly: true })
    expect(w.findAll('[data-testid="bat-codechange-vote"]')).toHaveLength(1)
    expect(count(w)).toBe(1)
  })
})

describe('workflow steps waiting on the person', () => {
  it('reads each running run as itself, rows the marked steps and counts each as a decision', async () => {
    h.mine.mockResolvedValue({ workflows: [run('w1', 3), run('w2', 4), { id: 'w3', title: 'Done', status: 'done', created_at: '2026-12-05T00:00:00Z' }] })
    h.get.mockImplementation(async (id: string) => id === 'w1' ? view('w1', [waiting('a'), waiting('b', { needs_attention: false })])
      : view('w2', [waiting('c', { no_pass: { resolution: 'split', why: 'x' } })]))
    const w = await open({ decisionsOnly: true })
    expect(h.get).toHaveBeenCalledTimes(2)           // a finished run is never read
    const rows = w.findAll('[data-testid="bat-workflow-step"]').map((r) => r.text())
    expect(rows).toHaveLength(2)
    expect(rows.join(' ')).toContain('Role a')
    expect(rows.join(' ')).toContain('settled without a pass')
    expect(count(w)).toBe(2)
  })

  it('in Pocket the row says it opens the full console; its door goes to the Workflows page', async () => {
    h.mine.mockResolvedValue({ workflows: [run('w1', 3)] })
    h.get.mockResolvedValue(view('w1', [waiting('a')]))
    const w = await open({ consoleDoors: true })
    expect(w.get('[data-testid="bat-workflow-step"]').text()).toContain('opens the full console')
    await w.get('[data-testid="bat-workflow-step"]').trigger('click')
    expect(h.remember).toHaveBeenCalledWith('advanced')
    expect(h.push).toHaveBeenCalledWith('/workflows')
  })

  it('reads at most six runs and says the rest were not checked', async () => {
    h.mine.mockResolvedValue({ workflows: Array.from({ length: 8 }, (_, i) => run(`w${i}`, i + 1)) })
    h.get.mockResolvedValue(view('x', []))
    const w = await open()
    expect(h.get).toHaveBeenCalledTimes(6)
    expect(w.find('[data-testid="bat-runs-unseen"]').exists()).toBe(true)
  })

  it('no note when every running run was read', async () => {
    h.mine.mockResolvedValue({ workflows: [run('w1', 1), run('w2', 2)] })
    h.get.mockResolvedValue(view('x', []))
    const w = await open()
    expect(w.find('[data-testid="bat-runs-unseen"]').exists()).toBe(false)
  })

  it('a registry without workflows (404) is not a failed read', async () => {
    h.mine.mockRejectedValue(Object.assign(new Error('nf'), { response: { status: 404 } }))
    const w = await open()
    expect(w.find('[data-testid="bat-blind-failed"]').exists()).toBe(false)
  })

  it('a failed list, or one failed run read, is named; the other sources still count', async () => {
    h.proposals = [ballot('c1')]
    h.mine.mockRejectedValue(Object.assign(new Error('boom'), { response: { status: 500 } }))
    let w = await open({ decisionsOnly: true })
    expect(w.get('[data-testid="bat-blind-failed"]').text()).toContain('workflow runs')
    expect(w.findAll('[data-testid="bat-codechange-vote"]')).toHaveLength(1)
    h.mine.mockResolvedValue({ workflows: [run('w1', 3), run('w2', 4)] })
    h.get.mockImplementation(async (id: string) => { if (id === 'w2') throw new Error('x'); return view('w1', [waiting('a')]) })
    w = await open({ decisionsOnly: true })
    expect(w.get('[data-testid="bat-blind-failed"]').text()).toContain('workflow runs')
    expect(w.findAll('[data-testid="bat-workflow-step"]')).toHaveLength(1)
  })

  it('reads no run for a person with no acting agent', async () => {
    h.agent.value = null
    await open()
    expect(h.mine).not.toHaveBeenCalled()
  })
})
