import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0682 82-DP: in a thread this registry hosts, a line of the reader's own that has not reached every registry the thread
 * is copied to yet says so ("not yet at ASIA"), from the page's `delivery_waiting`; a line of someone else never does.
 * After a line of its own in a thread copied to other registries, the thread reads the marks again (once after 5 s, then
 * less often while one still waits), so the mark shows while the line waits and goes once it has left. A thread held here
 * alone reads nothing again. The harness is PocketOurStateThread.relayHold.test.ts's.
 */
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
  return { usePocketAgent: () => ({ credAgents: ref([]), ensureAgentFor: vi.fn().mockResolvedValue(true),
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

const opts = {
  global: {
    stubs: { Icon: true, OurStateIdentity: true, UserAvatar: true, AgentSwitchList: true, OurStateCard: true, TrustLinesRow: true,
      ActingContextNotice: true, PocketSend: true, Teleport: true, teleport: true },
  },
}
const COPIED = { registry: 'EU', here: true, copies: ['ASIA'] as string[], plaintext: true, says: 'x' }
const LOCAL = { registry: 'EU', here: true, copies: [] as string[], plaintext: true, says: 'x' }
const mine = (seq: number, waiting?: string[]) => ({ id: `m${seq}`, seq, kind: 'text', body: `line ${seq}`, sender_ptype: 'developer',
  sender_id: 6, created_at: '2026-12-05T10:00:00Z', ...(waiting ? { delivery_waiting: waiting } : {}) })
const theirs = (seq: number, waiting?: string[]) => ({ ...mine(seq, waiting), sender_id: 2, sender_name: 'Mira' })
const page = (messages: any[], hosting: any) => ({ messages, last_seq: messages.length ? messages[messages.length - 1].seq : 0,
  page_bound: 40, kind: 'dm', my_state: 'active', my_last_read_seq: 99, counterparty: { kind: 'developer', id: 2, display_name: 'Mira' },
  hosting })

async function settle() { for (let i = 0; i < 4; i++) await flushPromises() }
async function open(first: any) {
  h.chat.getMessages = vi.fn().mockResolvedValue(first)
  h.chat.markRead = vi.fn().mockResolvedValue({})
  const w = mount(PocketOurStateThread, opts)
  await settle()
  return w
}
async function send(w: any, text: string) {
  await w.find('[data-testid="ost-input"]').setValue(text)
  await w.find('[data-testid="ost-send"]').trigger('click')
  await settle()
}
async function wait(ms: number) { await vi.advanceTimersByTimeAsync(ms); await settle() }
const mark = (w: any, seq: number) => w.find(`[data-testid="ost-waiting-${seq}"]`)

beforeEach(() => {
  setActivePinia(createPinia())
  h.chat = {}
  h.route.params.id = 'room-a'
  h.auth.activeAgent = null
  localStorage.clear()
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
})
afterEach(() => { vi.useRealTimers(); document.body.innerHTML = '' })

describe('a line of your own still on its way to another registry', () => {
  it('says which registries it has not reached; a line of someone else never does', async () => {
    const w = await open(page([theirs(2, ['ASIA']), mine(3, ['ASIA', 'Lisbon']), mine(4)], COPIED))
    expect(mark(w, 3).exists()).toBe(true)
    expect(mark(w, 3).text()).toContain('ASIA, Lisbon')
    expect(mark(w, 2).exists()).toBe(false)
    expect(mark(w, 4).exists()).toBe(false)
    w.unmount()
  })

  it('after a send in a thread copied to other registries: read again after 5 s, shows waiting while it waits, goes once it has left', async () => {
    const w = await open(page([], COPIED))
    h.chat.postMessage = vi.fn().mockResolvedValue({ message: mine(1), my_state: 'active' })
    await send(w, 'line 1')
    expect(h.chat.getMessages).toHaveBeenCalledTimes(1)
    expect(mark(w, 1).exists()).toBe(false)                     // the first seconds say nothing: a line normally arrives at once
    h.chat.getMessages = vi.fn().mockResolvedValueOnce(page([mine(1, ['ASIA'])], COPIED)).mockResolvedValue(page([mine(1)], COPIED))
    await wait(4999)
    expect(h.chat.getMessages).not.toHaveBeenCalled()
    await wait(1)
    expect(h.chat.getMessages).toHaveBeenCalledTimes(1)
    expect(mark(w, 1).text()).toContain('ASIA')
    await wait(15000)
    expect(h.chat.getMessages).toHaveBeenCalledTimes(2)
    expect(mark(w, 1).exists()).toBe(false)
    await wait(600000)
    expect(h.chat.getMessages).toHaveBeenCalledTimes(2)          // nothing waits: no more reads
    w.unmount()
  })

  it('a thread opened with a line waiting reads again until it has left', async () => {
    const w = await open(page([mine(1, ['ASIA'])], COPIED))
    expect(mark(w, 1).exists()).toBe(true)
    h.chat.getMessages = vi.fn().mockResolvedValue(page([mine(1)], COPIED))
    await wait(15000)
    expect(h.chat.getMessages).toHaveBeenCalledTimes(1)
    expect(mark(w, 1).exists()).toBe(false)
    w.unmount()
  })

  it('a thread held here alone reads nothing again after a send', async () => {
    const w = await open(page([], LOCAL))
    h.chat.postMessage = vi.fn().mockResolvedValue({ message: mine(1), my_state: 'active' })
    await send(w, 'line 1')
    await wait(600000)
    expect(h.chat.getMessages).toHaveBeenCalledTimes(1)
    w.unmount()
  })

  it('no read is left behind when the thread is closed', async () => {
    const w = await open(page([mine(1, ['ASIA'])], COPIED))
    w.unmount()
    h.chat.getMessages = vi.fn().mockResolvedValue(page([mine(1)], COPIED))
    await wait(600000)
    expect(h.chat.getMessages).not.toHaveBeenCalled()
  })
})
