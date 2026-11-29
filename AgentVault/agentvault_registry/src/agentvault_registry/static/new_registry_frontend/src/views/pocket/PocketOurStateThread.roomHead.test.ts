import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0674 74-PT (order gwo_9b1d260b2efc5792a60bb9da), found by V0673's console proof (room_member_faces_on_both_frames_on_the_phone):
 *   (1) the Pocket thread's message list (.ost-scroll) is a scrollable region with no keyboard access (axe
 *       scrollable-region-focusable, serious): it is a named region a keyboard can reach;
 *   (2) a room member's Message button opens a DIRECT thread in the same mounted view; `kind` still read 'room' until the new
 *       thread's messages came back, so the room panel was handed the new thread's id and asked GET /chat/rooms/<thread>, which
 *       the registry (rightly) answers 404 "no such room here": a console error on every open. The room head is asked for a room,
 *       and only once the thread on screen is known to be one.
 * Both exist unchanged on V0672 (the pocket thread's chunk is byte-identical, hashed chunk names aside).
 */
const h = vi.hoisted(() => ({
  chat: {} as Record<string, ReturnType<typeof vi.fn>>,
  route: null as unknown as { params: { id: string }, query: Record<string, string>, path: string },
  putThread: vi.fn(),
}))
vi.mock('@/services/api/chat', () => ({
  chatApi: new Proxy({}, { get: (_t, k: string) => (h.chat[k] ??= vi.fn().mockResolvedValue({})) }),
}))
vi.mock('@/services/api/client', () => {
  const c = { get: vi.fn().mockRejectedValue(Object.assign(new Error('404'), { response: { status: 404 } })), post: vi.fn(), put: vi.fn(), delete: vi.fn() }
  return { default: c, apiClient: c }
})
vi.mock('@/services/chat/localCache', () => ({
  getThread: vi.fn().mockResolvedValue(null), putThread: h.putThread, dropThread: vi.fn(),
  cacheAvailable: () => false, burnDeviceNote: () => '',
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ token: 'tok', user: { developer_id: 1 }, agentToken: null }) }))
vi.mock('@/services/accessToken', () => ({ readAccessToken: () => 'tok' }))
vi.mock('@/composables/useChatStream', () => ({ useChatStream: () => {} }))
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
  h.route = reactive({ params: { id: 'cA' }, query: {}, path: '/pocket/ourchat/cA' })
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
const msg = (id: string, seq: number, body: string) => ({ id, seq, kind: 'text', body, sender_kind: 'developer', sender_id: 2,
  sender_name: 'Mira', created_at: '2026-10-15T03:00:00Z' })
const page = (messages: unknown[], last: number) => ({ messages, last_seq: last, page_bound: 40, kind: 'dm', my_state: 'active',
  counterparty: { kind: 'developer', id: 2, display_name: 'Mira' } })
function deferred<T>() {
  let resolve!: (v: T) => void
  const promise = new Promise<T>((r) => { resolve = r })
  return { promise, resolve }
}


const roomPage = (id: string) => ({ messages: [], last_seq: 0, page_bound: 40, kind: 'room', my_state: 'active',
  room: { id, name: 'The room' }, my_last_read_seq: 0 })
const dmPage = () => page([msg('b1', 3, 'hello from B')], 3)
const mounted: { unmount: () => void }[] = []
function mountThread() { const w = mount(PocketOurStateThread, opts); mounted.push(w); return w }
const roomHeadCalls = () => (h.chat.roomInfo?.mock.calls || []).map((c: unknown[]) => c[1])

describe('the room head is asked for a room, and the message list is a region a keyboard can reach', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.chat = {}
    h.putThread.mockReset().mockResolvedValue(false)
    try { localStorage.clear() } catch { /* no storage */ }
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 404, json: async () => ({}) }))
  })
  afterEach(() => { for (const w of mounted.splice(0)) w.unmount(); vi.unstubAllGlobals() })

  it('opening a room asks for its head once (the control: this reads the same before and after)', async () => {
    h.route.params.id = 'room1'
    h.chat.getMessages = vi.fn().mockResolvedValue(roomPage('room1'))
    h.chat.roomInfo = vi.fn().mockResolvedValue({ id: 'room1', members: [] })
    const w = mountThread()
    await flushPromises()
    expect(roomHeadCalls()).toEqual(['room1'])
  })

  it("a direct thread opened from a room in the same view is never asked for as a room, while its own messages are on the way", async () => {
    h.route.params.id = 'room1'
    const slowDm = deferred<unknown>()
    h.chat.getMessages = vi.fn((_t: string, id: string) => (id === 'room1' ? Promise.resolve(roomPage('room1')) : slowDm.promise))
    h.chat.roomInfo = vi.fn().mockResolvedValue({ id: 'room1', members: [] })
    const w = mountThread()
    await flushPromises()
    h.route.params.id = 'dm9'                      // the Message button: the same view, the next thread
    await flushPromises()
    expect(roomHeadCalls(), 'the room panel must not be handed the direct thread\'s id').toEqual(['room1'])
    slowDm.resolve(dmPage())
    await flushPromises()
    expect(roomHeadCalls(), 'and not once the direct thread has loaded either').toEqual(['room1'])
    expect(w.find('[data-testid="room-members"]').exists(), 'a direct thread has no room panel').toBe(false)
  })

  it('a direct thread opened first is never asked for as a room', async () => {
    h.route.params.id = 'dm1'
    h.chat.getMessages = vi.fn().mockResolvedValue(dmPage())
    h.chat.roomInfo = vi.fn()
    const w = mountThread()
    await flushPromises()
    expect(roomHeadCalls()).toEqual([])
  })

  it("room to room: the second room's head is asked for under the second room's id, once its thread is known to be a room", async () => {
    h.route.params.id = 'room1'
    h.chat.getMessages = vi.fn((_t: string, id: string) => Promise.resolve(roomPage(id)))
    h.chat.roomInfo = vi.fn().mockResolvedValue({ id: 'x', members: [] })
    const w = mountThread()
    await flushPromises()
    h.route.params.id = 'room2'
    await flushPromises()
    expect(roomHeadCalls()).toEqual(['room1', 'room2'])
  })

  it('the message list is a named region a keyboard can reach', async () => {
    h.route.params.id = 'dm1'
    h.chat.getMessages = vi.fn().mockResolvedValue(dmPage())
    const w = mountThread()
    await flushPromises()
    const list = w.find('[data-testid="ost-messages"]')
    expect(list.exists()).toBe(true)
    expect(list.attributes('tabindex'), 'axe scrollable-region-focusable: a scroll area takes focus').toBe('0')
    expect(list.attributes('role')).toBe('region')
    expect((list.attributes('aria-label') || '').length, 'a region has a name').toBeGreaterThan(0)
  })
})
