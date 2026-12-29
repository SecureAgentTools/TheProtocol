import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { noticeTarget } from '@/services/noticeLinks'

/**
 * V0689 89-ES (order gwo_0bed10fcf2bdc3ccf81ee0a9): an agent's notice thread is named "Notices" (it holds more than the
 * Guild's), and a line about an order or a contract of this registry opens it. BASE: the thread has no name of its own
 * (its header stays at the loading mark) and a line is text with a long id in it.
 */
const h = vi.hoisted(() => ({
  chat: {} as Record<string, ReturnType<typeof vi.fn>>,
  route: null as unknown as { params: { id: string }, query: Record<string, string>, path: string },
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
vi.mock('@/composables/useChatStream', () => ({ useChatStream: () => undefined }))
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
    stubs: { Icon: true, OurStateIdentity: true, UserAvatar: true, AgentSwitchList: true, TrustLinesRow: true,
      ActingContextNotice: true, PocketSend: true, Teleport: true, teleport: true, StepUpConfirm: true,
      RouterLink: { props: ['to'], template: '<a :data-to="typeof to === \'string\' ? to : JSON.stringify(to)"><slot /></a>' } },
  },
}
const line = (seq: number, body: string) => ({ id: `m${seq}`, seq, kind: 'system', body, sender_ptype: 'system', sender_id: 'guild',
  sender_name: 'Guild', created_at: '2026-12-26T00:00:00Z' })
const page = (kind: string, messages: unknown[]) => ({ messages, last_seq: messages.length, page_bound: 40, kind, my_state: 'active',
  counterparty: null })

describe('an agent\'s notice thread', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.chat = {}
    try { localStorage.clear() } catch { /* no storage */ }
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 404, json: async () => ({}) }))
  })
  afterEach(() => { vi.unstubAllGlobals() })

  it('is named Notices, and a line about an order or a contract opens it', async () => {
    h.chat.getMessages = vi.fn().mockResolvedValue(page('system', [
      line(1, 'Awarded to you: "Sort the archive", 5 ECU, by Harbor Texts. (order gwo_0a1b2c)'),
      line(2, '"Translate the notice" is in dispute. (contract ctr_9f8e7d)'),
      line(3, 'Cancelled: "Sort the archive". (order gwo_44 on asia.example)'),
      line(4, 'New bid on order gwo_77aa (bid 3) "Sort": 4 ECU, ready in 2 h, from Mara.'),
    ]))
    const w = mount(PocketOurStateThread, opts)
    await flushPromises()
    expect(w.find('[data-testid="ost-notices-head"]').text()).toContain('Notices')
    expect(w.find('[data-testid="ost-notice-open-1"]').attributes('data-to')).toBe('/guild/orders/gwo_0a1b2c')
    expect(w.find('[data-testid="ost-notice-open-1"]').text()).toBe('Open the order')
    expect(w.find('[data-testid="ost-notice-open-2"]').attributes('data-to')).toBe('/guild/contracts/ctr_9f8e7d')
    expect(w.find('[data-testid="ost-notice-open-2"]').text()).toBe('Open the contract')
    expect(w.find('[data-testid="ost-notice-open-3"]').exists()).toBe(false)      // another registry's order: no page here
    expect(w.find('[data-testid="ost-notice-open-4"]').attributes('data-to')).toBe('/guild/orders/gwo_77aa')
  })

  it('its owner sees the agent above it, and what the thread is', async () => {
    h.chat.getMessages = vi.fn().mockResolvedValue({ ...page('system', [line(1, 'Paid: "x". (order gwo_1)')]),
      counterparty: { ptype: 'agent', agent_did: 'did:x:mara', name: 'Mara' } })
    const w = mount(PocketOurStateThread, opts)
    await flushPromises()
    expect(w.find('[data-testid="ost-counterparty"]').exists()).toBe(true)
    expect(w.find('[data-testid="ost-notices-mark"]').text()).toBe('Notices')
    expect(w.find('[data-testid="ost-notices-head"]').exists()).toBe(false)
  })

  it('a conversation of another kind gets no link and no name of this thread', async () => {
    h.chat.getMessages = vi.fn().mockResolvedValue(page('dm', [line(1, 'Awarded: "x" (order gwo_0a1b2c)')]))
    const w = mount(PocketOurStateThread, opts)
    await flushPromises()
    expect(w.find('[data-testid="ost-notice-open-1"]').exists()).toBe(false)
    expect(w.find('[data-testid="ost-notices-head"]').exists()).toBe(false)
  })

  it('reads only the reference a notice ends with, or the order a bid line names', () => {
    expect(noticeTarget('Paid: "x". (order gwo_1)')).toEqual({ kind: 'order', to: '/guild/orders/gwo_1' })
    expect(noticeTarget('"x (order gwo_2)" was cancelled. (contract ctr_3)')).toEqual({ kind: 'contract', to: '/guild/contracts/ctr_3' })
    expect(noticeTarget('Order gwo_5: "x" is due tomorrow.')).toEqual({ kind: 'order', to: '/guild/orders/gwo_5' })
    expect(noticeTarget('Your spend request of 5 ECU was approved. (request spa_1)')).toBeNull()
    expect(noticeTarget('Look at (order gwo_1) again')).toBeNull()
    expect(noticeTarget('')).toBeNull()
  })
})
