import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0677 77-H3: a hand in the member sheet. The registry lists a hand's seat right under its parent (services/chat_hands.under_parents)
 * with a block naming the parent and the permit's scope and end; the sheet shows "hand of <parent>" and that scope, indented under the
 * parent, with no guest controls. RED before: no chip, no scope line. The harness is PocketOurStateThread.guest.test.ts's.
 */
const AGENT = { did: 'did:theprotocol:eu.theprotocol.cloud:19c1aa48', name: 'session-tester' }   // the harness's own agent
const h = vi.hoisted(() => ({
  chat: {} as Record<string, ReturnType<typeof vi.fn>>,
  route: null as unknown as { params: { id: string }, query: Record<string, string>, path: string },
  auth: { token: 'dev.tok', user: { developer_id: 6 }, agentToken: 'agent.tok', activeAgent: null as any },
}))
vi.mock('@/services/api/chat', () => ({
  chatApi: new Proxy({}, { get: (_t, k: string) => (h.chat[k] ??= vi.fn().mockResolvedValue({})) }),
}))
vi.mock('@/services/api/client', () => {
  const no = () => vi.fn().mockRejectedValue(Object.assign(new Error('404'), { response: { status: 404 } }))
  const c = { get: no(), post: no(), put: no(), delete: no() }
  return { default: c, apiClient: c }
})
vi.mock('@/services/chat/localCache', () => ({
  getThread: vi.fn().mockResolvedValue(null), putThread: vi.fn().mockResolvedValue(false), dropThread: vi.fn().mockResolvedValue(undefined),
  cacheAvailable: () => false, burnDeviceNote: () => '',
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
vi.mock('@/services/accessToken', () => ({ readAccessToken: () => 'dev.tok' }))
vi.mock('@/composables/useChatStream', async () => {
  const { ref } = await import('vue')
  return { useChatStream: () => ({ isConnected: ref(true), disconnect: () => {} }) }
})
vi.mock('@/composables/useOurChatBase', async () => {
  const { ref } = await import('vue')
  return { useOurChatBase: () => ({ base: ref('/pocket/ourchat') }) }
})
vi.mock('@/composables/usePocketAgent', async () => {
  const { ref } = await import('vue')
  return { usePocketAgent: () => ({ credAgents: ref([{ did: AGENT.did, name: AGENT.name }]), ensureAgentFor: vi.fn().mockResolvedValue(true),
    noAgentReason: ref(''), sealedLocked: ref(false) }) }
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
  h.route = reactive({ params: { id: 'room-a' }, query: {}, path: '/pocket/ourchat/room-a' })
  return {
    useRoute: () => h.route,
    useRouter: () => ({ push: vi.fn().mockResolvedValue(undefined), replace: vi.fn().mockResolvedValue(undefined) }),
  }
})

import PocketOurStateThread from './PocketOurStateThread.vue'

const GUEST = 'did:theprotocol:eu.test:quantum-session'
const GKEY = 'agt:' + GUEST
const opts = {
  global: { stubs: { Icon: true, OurStateIdentity: true, UserAvatar: true, AgentSwitchList: true, OurStateCard: true, TrustLinesRow: true,
    ActingContextNotice: true, PocketSend: true, Teleport: true, teleport: true, RouterLink: true, 'router-link': true, ChatYouSettings: true } },
}
const room = (op: boolean) => ({ title: 'TheProtocol Sessions', mode: 'open', my_is_operator: op, my_org_role: op ? 'owner' : 'member', member_count: 3,
  wake_modes: {}, can_set_wake: false })
const thread = (op: boolean) => ({ messages: [], last_seq: 0, page_bound: 40, kind: 'org', my_state: 'active', my_last_read_seq: 0,
  counterparty: null, room: room(op), hosting: { registry: 'EU', copies: [] }, retention_hours: null, muted: false, muted_until: null })
const sheet = (withGuest = true) => ({ conversation_id: 'room-a', org_id: 'org1', can_set_wake: false, members: [
  { ptype: 'developer', developer_id: 6, agent_did: null, name: 'maintainer', org_role: 'owner', can_post: true, is_me: true, key: 'dev:6', wake_mode: 'listen', guest: false },
  ...(withGuest ? [{ ptype: 'agent', developer_id: null, agent_did: GUEST, name: 'quantum-session', org_role: null, can_post: true, is_me: false,
    key: GKEY, wake_mode: 'listen', guest: true }] : []),
] })

async function openSheet(op: boolean, answers: any[] = [sheet()]) {
  window.matchMedia = vi.fn().mockReturnValue({ matches: false, addEventListener: () => {}, removeEventListener: () => {} }) as any
  h.chat.getMessages = vi.fn().mockResolvedValue(thread(op))
  h.chat.markRead = vi.fn().mockResolvedValue({})
  const fn = vi.fn()
  answers.forEach((a) => fn.mockResolvedValueOnce(a))
  fn.mockResolvedValue(answers[answers.length - 1])
  h.chat.roomMembers = fn
  const w = mount(PocketOurStateThread, { ...opts, attachTo: document.body })
  for (let i = 0; i < 4; i++) await flushPromises()
  await w.find('[data-testid="ost-menu"]').trigger('click')
  await w.find('[data-testid="ost-room-members"]').trigger('click')
  for (let i = 0; i < 3; i++) await flushPromises()
  return w
}
const settle = async () => { for (let i = 0; i < 3; i++) await flushPromises() }

const LEAD = 'did:theprotocol:eu.test:lead-1234'
const HAND = 'did:theprotocol:eu.test:hand-5678'
const handSheet = () => ({ conversation_id: 'room-a', org_id: 'org1', can_set_wake: false, members: [
  { ptype: 'developer', developer_id: 6, agent_did: null, name: 'maintainer', org_role: 'owner', can_post: true, is_me: true, key: 'dev:6', wake_mode: 'listen', guest: false, hand: null },
  { ptype: 'agent', developer_id: null, agent_did: LEAD, name: 'session-lead', org_role: null, can_post: true, is_me: false, key: 'agt:' + LEAD,
    wake_mode: 'listen', guest: false, hand: null },
  { ptype: 'agent', developer_id: null, agent_did: HAND, name: 'reviewer-hand', org_role: null, can_post: true, is_me: false, key: 'agt:' + HAND,
    wake_mode: 'listen', guest: false, hand: { of: LEAD, of_name: 'session-lead', permit_id: 7, rights: ['post', 'read'], orders: ['gwo_1', 'gwo_2'],
      run: null, ends_at: '2026-11-29T05:00:00+00:00', conveys: true } },
] })

describe('hands in the member sheet', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.chat = {}
    h.route.params.id = 'room-a'
  })
  afterEach(() => { document.body.innerHTML = '' })

  it('a hand is shown under its parent: hand of the parent, what it may do, on which orders and until when', async () => {
    const w = await openSheet(true, [handSheet()])
    const rows = w.findAll('.ost-member-row')
    const at = rows.findIndex((r) => r.attributes('data-testid') === `ost-member-${HAND}`)
    expect(rows[at - 1].attributes('data-testid')).toBe(`ost-member-${LEAD}`)
    expect(rows[at].classes()).toContain('ost-member-row--hand')
    expect(w.get(`[data-testid="ost-hand-${HAND}"]`).text()).toBe('hand of session-lead')
    const scope = w.get(`[data-testid="ost-hand-scope-${HAND}"]`).text()
    expect(scope).toContain('may post, read')
    expect(scope).toContain('on 2 named orders')
    expect(scope).toContain('until')
    expect(w.find(`[data-testid="ost-guest-remove-${HAND}"]`).exists()).toBe(false)
    expect(w.find(`[data-testid="ost-hand-${LEAD}"]`).exists()).toBe(false)
    w.unmount()
  })
})
