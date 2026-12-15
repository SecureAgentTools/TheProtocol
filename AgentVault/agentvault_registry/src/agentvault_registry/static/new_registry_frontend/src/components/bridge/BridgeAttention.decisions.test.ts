/**
 * V0684 84-PB (B1): NEEDS YOU lists the person's own waiting decisions: the approval requests in the rooms they decide and
 * the confirmations waiting for their phone or code. It had no source for either, so once the notifications were read nothing
 * in it said they waited. Each read is the developer's own; a request decided elsewhere leaves on the next read.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({
  listWaitingApprovals: vi.fn(), pendingChallenges: vi.fn(), push: vi.fn(),
  path: { value: '/mission-control' }, token: { value: 'dev.jwt' }, agent: { value: null as null | Record<string, string> },
}))
vi.mock('@/services/api/chat', () => ({ chatApi: { listWaitingApprovals: h.listWaitingApprovals } }))
vi.mock('@/services/api/liability', () => ({ liabilityApi: { pendingChallenges: h.pendingChallenges } }))
vi.mock('@/services/api/governance', () => ({ governanceApi: { getProposals: async () => [], getMyVotes: async () => [] } }))
vi.mock('@/services/api/workflows', () => ({ workflowsApi: { mine: async () => ({ workflows: [] }), get: async () => ({ steps: [] }) } }))   // V0685 85-PM2: no run, no network
vi.mock('@/services/api/contractsV2', () => ({ contractsV2Api: { mine: async () => [] } }))
vi.mock('@/services/api/guild', () => ({ guildApi: { mine: async () => [] } }))
vi.mock('@/services/api/staking', () => ({ stakingApi: { getMyStakingStats: async () => ({}) } }))
vi.mock('@/services/api/attestations', () => ({ attestationsApi: { getAttestationsByDid: async () => [] } }))
vi.mock('@/services/api/disputes', () => ({ disputesApi: { getAgentDisputes: async () => [] } }))
vi.mock('@/services/api/fundingAdmin', () => ({ fundingAdminService: { listPending: async () => [] } }))
vi.mock('@/services/accessToken', () => ({ readAccessToken: () => '' }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ get activeAgent() { return h.agent.value }, get token() { return h.token.value }, user: null }) }))
vi.mock('@/stores/notifications', () => ({ useNotificationStore: () => ({ unreadCount: 0, items: [] }) }))
vi.mock('@/stores/sessions', () => ({ useSessionHub: () => ({ ensureAgentToken: async () => '', lastAgentError: {} }) }))
vi.mock('@/composables/usePrivacy', () => ({ usePrivacy: () => ({ money: (x: unknown) => String(x) }) }))
vi.mock('@/composables/useI18n', () => ({
  useI18n: () => ({ t: (k: string, f?: unknown) => (typeof f === 'string' ? f : k), tp: (k: string, f?: unknown) => (typeof f === 'string' ? f : k) }),
}))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: h.push, currentRoute: { value: { get path() { return h.path.value } } } }) }))
vi.mock('@/services/agentCredentialsStore', () => ({ agentCredentialsStore: { isSealedLocked: () => false, getAllCredentials: () => ({}) } }))
vi.mock('@/composables/useFrameManifest', () => ({ currentFrameManifest: () => null }))
vi.mock('@/services/frameManifest', () => ({ entryByOrigin: () => null }))
vi.mock('@/composables/useFocusTrap', () => ({ useFocusTrap: () => {} }))
vi.mock('@/services/appLocale', () => ({ appLocale: () => 'en' }))

import BridgeAttention from './BridgeAttention.vue'

const soon = () => new Date(Date.now() + 3_600_000 * 3).toISOString()
const past = () => new Date(Date.now() - 60_000).toISOString()
const approval = (id: string, extra: Record<string, unknown> = {}) => ({
  id, conversation_id: 'conv_1', status: 'pending', title: `Roll ${id}`, expires_at: soon(),
  room: { conversation_id: 'conv_1', title: 'Fleet desk' }, ...extra,
})
const challenge = (id: string, extra: Record<string, unknown> = {}) => ({ id, action_type: 'device.add', expires_at: soon(), ...extra })

const answered = (items: unknown[] = [], challenges: unknown[] = []) => {
  h.listWaitingApprovals.mockResolvedValue({ items, count: items.length })
  h.pendingChallenges.mockResolvedValue({ challenges, count: challenges.length })
}

async function open() {
  const w = mount(BridgeAttention, { props: { show: false }, global: { stubs: { Icon: true } } })
  await w.setProps({ show: true })
  for (let i = 0; i < 6; i++) await flushPromises()
  return w
}
const count = (w: Awaited<ReturnType<typeof open>>) => (w.emitted('count') || []).map((e) => e[0]).pop()

beforeEach(() => {
  h.listWaitingApprovals.mockReset(); h.pendingChallenges.mockReset(); h.push.mockReset()
  h.path.value = '/mission-control'; h.token.value = 'dev.jwt'; h.agent.value = null
  answered()
})

describe('NEEDS YOU lists the decisions waiting on the person', () => {
  it('rows and counts an approval request and a confirmation, with no agent acting', async () => {
    answered([approval('a1')], [challenge('c1')])
    const w = await open()
    expect(w.get('[data-testid="bat-approval"]').text()).toContain('Roll a1')
    expect(w.get('[data-testid="bat-approval"]').text()).toContain('Fleet desk')
    expect(w.get('[data-testid="bat-confirm"]').text()).toContain('device.add')
    expect(count(w)).toBe(2)
    expect(w.find('[data-testid="bat-clear"]').exists()).toBe(false)
    expect(h.listWaitingApprovals).toHaveBeenCalledWith('dev.jwt')
  })

  it('names the requests a chat-approval confirmation is for, not its machine word', async () => {
    answered([], [challenge('c1', { action_type: 'chat.approval', facts: { action: 'chat.approval', titles: ['Roll the release', 'Rotate the key'] } }),
                  challenge('c2', { action_type: 'agent.reset', facts: { verb: 'reset credentials' } })])
    const w = await open()
    const rows = w.findAll('[data-testid="bat-confirm"]').map((r) => r.text())
    expect(rows[0]).toContain('Roll the release · Rotate the key')
    expect(rows[0]).not.toContain('chat.approval')
    expect(rows[1]).toContain('reset credentials')
  })

  it('drops one decided elsewhere on the next read', async () => {
    answered([approval('a1')])
    const w = await open()
    expect(count(w)).toBe(1)
    answered([])
    await w.setProps({ show: false }); await w.setProps({ show: true })
    for (let i = 0; i < 6; i++) await flushPromises()
    expect(w.find('[data-testid="bat-approval"]').exists()).toBe(false)
    expect(count(w)).toBe(0)
    expect(w.get('[data-testid="bat-clear"]').text()).toBe('Nothing is waiting on you.')
  })

  it('leaves out one that has expired, and one no longer pending', async () => {
    answered([approval('old', { expires_at: past() }), approval('done', { status: 'approved' }), approval('live')],
             [challenge('gone', { expires_at: past() })])
    const w = await open()
    expect(w.findAll('[data-testid="bat-approval"]').map((r) => r.text().includes('Roll live'))).toEqual([true])
    expect(w.find('[data-testid="bat-confirm"]').exists()).toBe(false)
    expect(count(w)).toBe(1)
  })

  it('says a failed read, but not a rail that is switched off here', async () => {
    h.listWaitingApprovals.mockRejectedValue(Object.assign(new Error('off'), { status: 501 }))
    h.pendingChallenges.mockRejectedValue(Object.assign(new Error('bad gateway'), { response: { status: 502 } }))
    const w = await open()
    expect(w.get('[data-testid="bat-blind-failed"]').text()).toBe('Could not read: confirmations')
    h.listWaitingApprovals.mockRejectedValue(Object.assign(new Error('bad gateway'), { status: 502 }))
    answered([]); h.listWaitingApprovals.mockRejectedValue(Object.assign(new Error('bad gateway'), { status: 502 }))
    await w.setProps({ show: false }); await w.setProps({ show: true })
    for (let i = 0; i < 6; i++) await flushPromises()
    expect(w.get('[data-testid="bat-blind-failed"]').text()).toBe('Could not read: approvals')
  })

  it('asks nothing without a signed-in developer', async () => {
    h.token.value = ''
    await open()
    expect(h.listWaitingApprovals).not.toHaveBeenCalled()
    expect(h.pendingChallenges).not.toHaveBeenCalled()
  })

  it('opens the request in its room, on the desk or in Pocket, and a confirmation on Approvals', async () => {
    answered([approval('a1')], [challenge('c1')])
    const w = await open()
    await w.get('[data-testid="bat-approval"]').trigger('click')
    expect(h.push).toHaveBeenLastCalledWith({ name: 'desk-ourchat-thread', params: { id: 'conv_1' }, query: { approval: 'a1' } })
    h.path.value = '/pocket/home'
    await w.setProps({ show: false }); await w.setProps({ show: true })
    for (let i = 0; i < 6; i++) await flushPromises()
    await w.get('[data-testid="bat-approval"]').trigger('click')
    expect(h.push).toHaveBeenLastCalledWith({ path: '/pocket/ourchat/conv_1', query: { approval: 'a1' } })
    await w.get('[data-testid="bat-confirm"]').trigger('click')
    expect(h.push).toHaveBeenLastCalledWith('/pocket/approvals')
    expect(w.emitted('close')).toBeTruthy()
  })
})
