import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { longPress, LONG_PRESS_MS } from '@/services/chat/lineActions'

/**
 * V0691 91-CO (C4): one line's actions under a finger. One button (or a long press) opens a sheet with each action as a whole
 * row; with a mouse the row under the line stays. The actions and their rules are the row's own.
 * The harness is PocketOurStateThread.enterWhileSending's.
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
  attachTo: document.body,
}

const line = (id: string, seq: number, mine: boolean, text: string) => ({
  id, seq, kind: 'text', body: text, sender_ptype: 'developer', sender_id: mine ? 6 : 2, sender_name: mine ? 'Sam' : 'Mira',
  conversation_id: 'room-a', created_at: new Date().toISOString(),
})
let w: any = null
async function settle(n = 6) { for (let i = 0; i < n; i++) await flushPromises() }
function pointer(finger: boolean) {
  vi.stubGlobal('matchMedia', (q: string) => ({ matches: finger && q === '(hover: none) and (pointer: coarse)', media: q,
    addEventListener: () => {}, removeEventListener: () => {} }))
}
async function open(finger = true) {
  pointer(finger)
  h.chat.getMessages = vi.fn().mockResolvedValue({ messages: [line('m1', 1, false, 'Berth 4 is free'), line('m2', 2, true, 'Good, thank you')],
    last_seq: 2, page_bound: 40, kind: 'dm', my_state: 'active', my_last_read_seq: 2, counterparty: { kind: 'developer', id: 2, display_name: 'Mira' } })
  h.chat.markRead = vi.fn().mockResolvedValue({})
  w = mount(PocketOurStateThread, opts)
  await settle()
  return w
}
const rows = () => w.findAll('.ols-row .ols-words > span:first-child').map((x: any) => x.text())
const sheet = () => w.find('[data-testid="ost-line-sheet"]')

beforeEach(() => { setActivePinia(createPinia()); localStorage.clear(); h.chat = {}; h.auth.activeAgent = null })
afterEach(() => { w?.unmount(); w = null; vi.unstubAllGlobals(); vi.useRealTimers() })

describe('91-CO: under a finger', () => {
  it('shows one button per line and, on it, each action as a row', async () => {
    await open()
    expect(w.find('[data-testid="ost-root"]').classes()).toContain('ost--finger')
    await w.find('[data-testid="ost-more-1"]').trigger('click')
    await settle()
    expect(rows()).toEqual(['Reply', 'Quote', 'Copy link', 'React', 'Cancel'])
    expect(sheet().attributes('aria-label')).toBe('Mira: Berth 4 is free')
  })
  it('puts Delete apart, before "Erase for good", and says what it does', async () => {
    await open()
    await w.find('[data-testid="ost-more-2"]').trigger('click')
    await settle()
    expect(rows().slice(-4)).toEqual(['Edit', 'Delete', 'Erase for good', 'Cancel'])
    const del = w.find('[data-testid="ost-line-delete"]')
    expect(del.classes()).toEqual(expect.arrayContaining(['bad', 'apart']))
    expect(del.text()).toContain('Take it back. Its text stays on the record.')
    await del.trigger('click')
    await settle()
    expect(sheet().exists()).toBe(false)
    expect(w.find('[data-testid="ost-delask-2"]').exists()).toBe(true)     // the question the row's own Delete asks
    expect(h.chat.deleteMessage ?? vi.fn()).not.toHaveBeenCalled()
  })
  it('does what the row does: Reply opens the reply strip; Cancel only closes', async () => {
    await open()
    await w.find('[data-testid="ost-more-1"]').trigger('click')
    await w.find('[data-testid="ost-line-cancel"]').trigger('click')
    await settle()
    expect(sheet().exists()).toBe(false)
    await w.find('[data-testid="ost-more-1"]').trigger('click')
    await w.find('[data-testid="ost-line-reply"]').trigger('click')
    await settle()
    expect(w.find('[data-testid="ost-replying"]').text()).toContain('Mira')
  })
  it('opens on a long press on the line', async () => {
    await open()
    vi.useFakeTimers()
    await w.find('[data-testid="ost-msg-1"]').trigger('pointerdown', { pointerType: 'touch', clientX: 10, clientY: 10 })
    vi.advanceTimersByTime(LONG_PRESS_MS + 10)
    await w.vm.$nextTick()
    expect(sheet().exists()).toBe(true)
  })
})

describe('91-CO: with a mouse', () => {
  it('keeps the row and shows no sheet button', async () => {
    await open(false)
    expect(w.find('[data-testid="ost-root"]').classes()).not.toContain('ost--finger')
    expect(w.find('[data-testid="ost-more-1"]').exists()).toBe(false)
    expect(w.find('[data-testid="ost-reply-1"]').exists()).toBe(true)
  })
})

describe('91-CO: the long press gives way', () => {
  const at = (extra: Record<string, unknown> = {}) => ({ pointerType: 'touch', clientX: 0, clientY: 0, target: document.body, ...extra }) as unknown as PointerEvent
  function press(selected = '') {
    vi.useFakeTimers()
    const open = vi.fn()
    return { open, p: longPress<string>(open, () => selected) }
  }
  it('opens after half a second, not before', () => {
    const { open, p } = press()
    p.start(at(), 'm1')
    vi.advanceTimersByTime(LONG_PRESS_MS - 1)
    expect(open).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    expect(open).toHaveBeenCalledWith('m1')
  })
  it('to a scroll, a lifted finger, a mouse, a button and a selection', () => {
    for (const run of [
      (p: any) => { p.start(at(), 'm'); p.move(at({ clientY: 30 })) },
      (p: any) => { p.start(at(), 'm'); p.end() },
      (p: any) => { p.start(at({ pointerType: 'mouse' }), 'm') },
      (p: any) => { p.start(at({ target: document.createElement('button') }), 'm') },
    ]) {
      const { open, p } = press()
      run(p)
      vi.advanceTimersByTime(LONG_PRESS_MS * 2)
      expect(open).not.toHaveBeenCalled()
    }
    const sel = press('chosen words')
    sel.p.start(at(), 'm')
    vi.advanceTimersByTime(LONG_PRESS_MS * 2)
    expect(sel.open).not.toHaveBeenCalled()
  })
})

describe('91-CO: the "..." shares the time\'s row', () => {
  it('stands directly after the time, on its own flex row', async () => {
    await open(true)
    const time = w.find('[data-testid="ost-time-1"]').element as HTMLElement
    expect(time.previousElementSibling?.className).toBe('ost-break')
    expect(time.nextElementSibling?.getAttribute('data-testid')).toBe('ost-more-1')
  })
})
