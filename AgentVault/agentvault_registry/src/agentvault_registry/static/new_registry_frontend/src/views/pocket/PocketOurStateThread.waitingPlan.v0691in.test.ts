import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * 91-IN: the thread joins a plan's card to the pinned panel: the card is told that its plan waits and whether the reader decides it, its
 * buttons go to the panel's calls, and a line in the room makes the panel read its list again (a failed step is no card).
 */
const h = vi.hoisted(() => ({
  chat: {} as Record<string, ReturnType<typeof vi.fn>>,
  route: null as unknown as { params: { id: string }, query: Record<string, string>, path: string },
  stream: null as null | { onMessage: (env: any) => void },
}))
vi.mock('@/services/api/chat', () => ({
  chatApi: new Proxy({}, { get: (_t, k: string) => (h.chat[k] ??= vi.fn().mockResolvedValue({})) }),
}))
vi.mock('@/services/api/client', () => {
  const c = { get: vi.fn().mockRejectedValue(Object.assign(new Error('404'), { response: { status: 404 } })), post: vi.fn(), put: vi.fn(), delete: vi.fn() }
  return { default: c, apiClient: c }
})
vi.mock('@/services/chat/localCache', () => ({
  getThread: vi.fn().mockResolvedValue(null), putThread: vi.fn().mockResolvedValue(false), dropThread: vi.fn(),
  cacheAvailable: () => false, burnDeviceNote: () => '',
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ token: 'dev-tok', user: { developer_id: 6 }, agentToken: null }) }))
vi.mock('@/services/accessToken', () => ({ readAccessToken: () => 'dev-tok' }))
vi.mock('@/composables/useChatStream', () => ({ useChatStream: (o: any) => { h.stream = o } }))
vi.mock('@/composables/useOurChatBase', async () => {
  const { ref } = await import('vue')
  return { useOurChatBase: () => ({ base: ref('/pocket/ourchat') }) }
})
vi.mock('@/composables/usePocketAgent', async () => {
  const { ref } = await import('vue')
  return { usePocketAgent: () => ({ credAgents: ref([]), ensureAgentFor: vi.fn().mockResolvedValue(null), noAgentReason: ref(''), sealedLocked: ref(false) }) }
})
vi.mock('@/composables/usePocketLock', async () => {
  const { ref } = await import('vue')
  return { usePocketLock: () => ({ enabled: ref(false), verify: vi.fn().mockResolvedValue(true) }) }
})
vi.mock('@/composables/useActingContext', async () => {
  const { ref } = await import('vue')
  return { useActingContext: () => ({ actingCurrencyLabel: ref('ECU') }) }
})
vi.mock('vue-router', async () => {
  const { reactive } = await import('vue')
  h.route = reactive({ params: { id: 'room1' }, query: {}, path: '/pocket/ourchat/room1' })
  return {
    useRoute: () => h.route,
    useRouter: () => ({ push: vi.fn().mockResolvedValue(undefined), replace: vi.fn().mockResolvedValue(undefined) }),
  }
})

import PocketOurStateThread from './PocketOurStateThread.vue'

const opts = {
  global: {
    stubs: { Icon: true, OurStateIdentity: true, UserAvatar: true, AgentSwitchList: true, OurStateCard: { name: 'OurStateCard', props: ['card', 'planWaits', 'planDecider'], template: '<div />' }, TrustLinesRow: true,
      ActingContextNotice: true, PocketSend: true, Teleport: true, teleport: true, StepUpConfirm: true },
  },
}
const text = (id: string, seq: number) => ({ id, seq, kind: 'text', body: `m${seq}`, sender_ptype: 'developer', sender_id: '7',
  sender_name: 'Mira', created_at: '2026-10-31T03:00:00Z' })
const page = (kind: string, messages: unknown[]) => ({ messages, last_seq: messages.length, page_bound: 40, kind,
  my_state: 'active', counterparty: null })
const pending = { items: [{ id: 'apr_1', conversation_id: 'room1', status: 'pending', title: 'Roll V0649',
  requester: { agent_did: 'did:x:aaaaaa', name: 'session-release' }, created_at: '2026-10-31T03:50:00Z',
  expires_at: '2099-01-01T00:00:00Z' }], can_decide: true, presence: 'off' }

const planCard = { id: 'c1', seq: 2, kind: 'card', body: null, sender_ptype: 'agent', sender_id: 'did:x', sender_name: 'Courier', created_at: '2026-10-31T03:00:00Z',
  card: { v: 1, type: 'approval.request', refs: { approval_id: 'apr_p' }, data: { approval_id: 'apr_p', title: 'The line change',
    steps: [{ step: 1, label: 'act 1', kind: 'step', artifact_sha256: 'c'.repeat(64) }] } } }
const stopped = { id: 'apr_p', conversation_id: 'room1', status: 'approved', title: 'The line change', requester: { agent_did: 'did:x', name: 'Courier' },
  expires_at: '2099-01-01T00:00:00Z',
  plan: { ordered: true, halted: { at: '2026-12-28T03:00:00Z', step: 1 }, ended_by_asker_at: null, resumes: 0, restore_until: null, steps_read: true,
          steps: [{ step: 1, label: 'act 1', kind: 'step', production: false, artifact_sha256: 'c'.repeat(64), state: 'failed', amendments: [] }] } }

describe("a stopped plan's card in the thread", () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.chat = {}
    h.stream = null
    try { localStorage.clear() } catch { /* no storage */ }
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 404, json: async () => ({}) }))
    vi.useFakeTimers()
  })
  afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals() })

  async function thread() {
    h.chat.getMessages = vi.fn().mockResolvedValue(page('org', [text('m1', 1), planCard]))
    h.chat.listApprovals = vi.fn().mockResolvedValue({ items: [], plans_waiting: [stopped], can_decide: true, presence: 'off' })
    h.chat.getApproval = vi.fn().mockResolvedValue(stopped)
    h.chat.resumePlan = vi.fn().mockResolvedValue({})
    h.chat.decideAmendment = vi.fn().mockResolvedValue({})
    const w = mount(PocketOurStateThread, opts)
    await flushPromises()
    return w
  }

  it('tells the card, and its buttons make the calls', async () => {
    const w = await thread()
    const card = w.findComponent({ name: 'OurStateCard' })
    expect([card.props('planWaits'), card.props('planDecider')]).toEqual([true, true])
    card.vm.$emit('plan-go-on', 'apr_p'); await flushPromises()
    expect(h.chat.resumePlan).toHaveBeenCalledWith('dev-tok', 'apr_p', { surface: 'console' })
    card.vm.$emit('plan-change', 'apr_p', 'ama_1', 'deny'); await flushPromises()
    expect(h.chat.decideAmendment).toHaveBeenCalledWith('dev-tok', 'apr_p', 'ama_1', { surface: 'console', decision: 'deny' })
  })

  it('reads the waiting plans again after the room has moved', async () => {
    await thread()
    const before = h.chat.listApprovals.mock.calls.length
    await vi.advanceTimersByTimeAsync(900); await flushPromises()
    expect(h.chat.listApprovals.mock.calls.length).toBeGreaterThan(before)
  })
})
