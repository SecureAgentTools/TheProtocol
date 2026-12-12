/**
 * 84-PS (follow-up to B11, session-lead 21:06Z): in Pocket the notes sit above the tab bar, and in a thread that is where the composer is.
 * "A note may pass over page content for its 5 s, never over a fixed control": the thread publishes where its composer's top is
 * (composables/useNoticeFloor) and Pocket's notice stack keeps clear of it. jsdom lays nothing out, so the composer is given a box here and
 * the stack's side is proven in components/common/NotificationSystem.pocket.test.ts; the phone's own picture is in the hand-in.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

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

import { noticeFloor, setNoticeFloor } from '@/composables/useNoticeFloor'

const mounted: { unmount: () => void }[] = []
function mountThread() { const w = mount(PocketOurStateThread, opts); mounted.push(w); return w }
let composerTop = 700
const realRect = HTMLElement.prototype.getBoundingClientRect

describe('the thread says where its composer is, so a note raised over it can keep clear (84-PS follow-up to B11)', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.chat = {}
    h.putThread.mockReset().mockResolvedValue(false)
    try { localStorage.clear() } catch { /* no storage */ }
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 404, json: async () => ({}) }))
    setNoticeFloor(0)
    composerTop = 700
    Object.defineProperty(window, 'innerHeight', { configurable: true, value: 844 })
    // jsdom lays nothing out: the composer is given a box of its own, and nothing else has one
    HTMLElement.prototype.getBoundingClientRect = function (this: HTMLElement) {
      const on = this.classList?.contains('ost-composer')
      return { top: on ? composerTop : 0, bottom: on ? composerTop + 120 : 0, left: 0, right: 390, width: on ? 390 : 0, height: on ? 120 : 0, x: 0, y: on ? composerTop : 0, toJSON: () => ({}) } as DOMRect
    }
  })
  afterEach(() => { for (const w of mounted.splice(0)) w.unmount(); vi.unstubAllGlobals(); HTMLElement.prototype.getBoundingClientRect = realRect; setNoticeFloor(0) })

  it('an open thread publishes the distance from the bottom of the screen to the top of its composer', async () => {
    h.route.params.id = 'dm1'
    h.chat.getMessages = vi.fn().mockResolvedValue(page([msg('b1', 3, 'hello')], 3))
    mountThread()
    await flushPromises()
    expect(noticeFloor.value).toBe(844 - 700)
  })

  it('when the composer moves (a keyboard lifts it, the screen turns) the floor follows', async () => {
    h.route.params.id = 'dm1'
    h.chat.getMessages = vi.fn().mockResolvedValue(page([msg('b1', 3, 'hello')], 3))
    mountThread()
    await flushPromises()
    composerTop = 400
    window.dispatchEvent(new Event('resize'))
    await flushPromises()
    expect(noticeFloor.value).toBe(844 - 400)
  })

  it('the page slides in under a transform: the first measure is a few px off, and the floor settles when the animation ends', async () => {
    h.route.params.id = 'dm1'
    h.chat.getMessages = vi.fn().mockResolvedValue(page([msg('b1', 3, 'hello')], 3))
    composerTop = 706                       // mid-slide: the composer sits low
    mountThread()
    await flushPromises()
    expect(noticeFloor.value).toBe(844 - 706)
    composerTop = 700                       // settled; no size changed, so no observer fires
    document.dispatchEvent(new Event('animationend'))
    expect(noticeFloor.value).toBe(844 - 700)
    composerTop = 694
    document.dispatchEvent(new Event('transitionend'))
    expect(noticeFloor.value).toBe(844 - 694)
  })

  it('leaving the thread clears it: the next page has no composer to keep clear of', async () => {
    h.route.params.id = 'dm1'
    h.chat.getMessages = vi.fn().mockResolvedValue(page([msg('b1', 3, 'hello')], 3))
    const w = mountThread()
    await flushPromises()
    expect(noticeFloor.value).toBeGreaterThan(0)
    w.unmount(); mounted.splice(0)
    expect(noticeFloor.value).toBe(0)
  })

  it('leaving the thread removes the page-wide listeners it added (an orphan would zero the next thread\'s floor on every transition)', async () => {
    h.route.params.id = 'dm1'
    h.chat.getMessages = vi.fn().mockResolvedValue(page([msg('b1', 3, 'hello')], 3))
    const add = vi.spyOn(document, 'addEventListener'); const rem = vi.spyOn(document, 'removeEventListener')
    const w = mountThread()
    await flushPromises()
    const added = (type: string) => add.mock.calls.filter((c) => c[0] === type).map((c) => c[1])
    expect(added('animationend').length).toBeGreaterThan(0); expect(added('transitionend').length).toBeGreaterThan(0)
    w.unmount(); mounted.splice(0)
    const removed = (type: string) => rem.mock.calls.filter((c) => c[0] === type).map((c) => c[1])
    for (const type of ['animationend', 'transitionend']) for (const fn of added(type)) expect(removed(type), `${type} listener removed`).toContain(fn)
    add.mockRestore(); rem.mockRestore()
  })

  it('after leaving, a resize or an animation ending no longer publishes anything (the listeners went with the thread)', async () => {
    h.route.params.id = 'dm1'
    h.chat.getMessages = vi.fn().mockResolvedValue(page([msg('b1', 3, 'hello')], 3))
    const w = mountThread()
    await flushPromises()
    w.unmount(); mounted.splice(0)
    window.dispatchEvent(new Event('resize'))
    document.dispatchEvent(new Event('animationend'))
    document.dispatchEvent(new Event('transitionend'))
    await flushPromises()
    expect(noticeFloor.value).toBe(0)
  })
})
