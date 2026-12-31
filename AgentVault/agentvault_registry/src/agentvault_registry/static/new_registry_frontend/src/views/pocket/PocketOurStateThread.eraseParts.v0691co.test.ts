import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * 91-CO: "Erase for good" for a line that is made of parts (the words and each file of one send), and its place in the
 * actions sheet under a finger. The harness is PocketOurStateThread.erase.v0690er.test.ts's.
 */
const h = vi.hoisted(() => ({
  chat: {} as Record<string, ReturnType<typeof vi.fn>>,
  route: null as unknown as { params: { id: string }, query: Record<string, string>, path: string },
  stream: {} as Record<string, any>,
  auth: { token: 'dev.tok', user: { developer_id: 6 }, agentToken: 'agent.tok', activeAgent: null as any, userRole: 'developer' as string },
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
  return { useChatStream: (hs: any) => { h.stream = hs; return { isConnected: ref(true), disconnect: () => {} } } }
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
import { useUIStore } from '@/stores/ui'
import { offerErase } from '@/services/chat/erase'
import { dropThread, putThread } from '@/services/chat/localCache'

const opts = {
  global: {
    stubs: { Icon: true, OurStateIdentity: true, UserAvatar: true, AgentSwitchList: true, OurStateCard: true, TrustLinesRow: true,
      ActingContextNotice: true, PocketSend: true, Teleport: true, teleport: true },
  },
}
const ago = (ms: number) => new Date(Date.now() - ms).toISOString()
const line = (over: Record<string, any> = {}) => ({ id: 'm1', seq: 1, kind: 'text', body: 'the word in question', sender_ptype: 'developer',
  sender_id: 6, conversation_id: 'room-a', created_at: ago(3 * 86_400_000), mentions: [], ...over })
const gone = (over: Record<string, any> = {}) => line({ kind: 'system', body: null, deleted: true, ...over })
const mark = { by: 'author', at: ago(60_000), reason: 'secret' }

async function settle(n = 4) { for (let i = 0; i < n; i++) await flushPromises() }
async function open(messages: any[], extra: Record<string, any> = {}) {
  h.chat.getMessages = vi.fn().mockResolvedValue({ messages, last_seq: messages.length, page_bound: 40, kind: 'dm', my_state: 'active',
    my_last_read_seq: messages.length, counterparty: { kind: 'developer', id: 2, display_name: 'Mira' }, ...extra })
  h.chat.markRead = vi.fn().mockResolvedValue({})
  const w = mount(PocketOurStateThread, opts)
  await settle()
  return w
}
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
/** A thread read with its own read mark at the start, so a mention above it counts as unread. */
async function openWith(getMentionsMe: ReturnType<typeof vi.fn>) {
  const h0 = h.chat
  h0.getMentionsMe = getMentionsMe
  return open([line({ id: 'm9', seq: 9 })], { kind: 'room', room: { my_role: 'member', mode: 'open' }, my_last_read_seq: 0 })
}

beforeEach(() => {
  setActivePinia(createPinia())
  h.chat = {}
  h.route.params.id = 'room-a'
  h.auth.activeAgent = null
  h.auth.userRole = 'developer'
  localStorage.clear()
  vi.mocked(putThread).mockClear()
  vi.mocked(dropThread).mockClear()
})
afterEach(() => { document.body.innerHTML = '' })

const file = (n: number, name: string, over: Record<string, any> = {}) => line({ id: `f${n}`, seq: n, kind: 'card', body: null,
  client_ref: `att-0123abcd-${n - 1}`, card: { v: 1, type: 'media', data: { name, attachment_id: `att_${n}`, mime: 'application/pdf' } }, ...over })
const words = line({ id: 't', seq: 3, client_ref: 'att-0123abcd-t', body: 'the plan for berth 4' })
const several = () => [file(1, 'berth-plan.pdf'), file(2, 'tide-table.pdf'), words]
const erased = (_t: string, _c: string, id: string, reason: string) =>
  Promise.resolve({ message: { id, kind: 'system', body: null, erased: { by: 'author', at: ago(0), reason } }, copies: [] })
const ticks = (w: any) => w.findAll('[data-testid^="ost-erase-part-"]')
async function ask(w: any, seq: number, reason = 'mistake') {
  await tid(w, `ost-erase-${seq}`).trigger('click')
  await tid(w, `ost-erase-${reason}-${seq}`).setValue()
}
async function yes(w: any, seq: number) { await tid(w, `ost-erase-yes-${seq}`).trigger('click'); await settle(10) }

describe('91-CO: a message of several parts', () => {
  it('lists the words and each file by name, all ticked, with one reason', async () => {
    const w = await open(several())
    await ask(w, 3)
    const what = tid(w, 'ost-erase-what-3')
    expect(what.findAll('label').map((x: any) => x.text())).toEqual(['the words', 'berth-plan.pdf', 'tide-table.pdf'])
    expect(ticks(w).map((x: any) => x.element.checked)).toEqual([true, true, true])
    expect(w.findAll('input[type="radio"]')).toHaveLength(5)
  })

  it('erases what stays ticked, each once with the same reason, and says what is gone and what is still there', async () => {
    h.chat.eraseMessage = vi.fn().mockImplementation(erased)
    const w = await open(several())
    await ask(w, 3, 'secret')
    await tid(w, 'ost-erase-part-f2').setValue(false)
    await yes(w, 3)
    expect(h.chat.eraseMessage.mock.calls).toEqual([['dev.tok', 'room-a', 't', 'secret'], ['dev.tok', 'room-a', 'f1', 'secret']])
    const said = tid(w, 'ost-erase-said-3').text()
    expect(said).toContain('Erased for good: the words, berth-plan.pdf.')
    expect(said).toContain('Still there: tide-table.pdf.')
    await tid(w, 'ost-erase-said-close-3').trigger('click')
    expect(tid(w, 'ost-erase-said-3').exists()).toBe(false)
  })

  it('a part that is refused is named with the reason, and the others still go', async () => {
    h.chat.eraseMessage = vi.fn().mockImplementation((t: string, c: string, id: string, reason: string) =>
      id === 'f1' ? Promise.reject(Object.assign(new Error('x'), { status: 409, detail: 'it is under an open dispute' })) : erased(t, c, id, reason))
    const w = await open(several())
    await ask(w, 3)
    await yes(w, 3)
    expect(h.chat.eraseMessage).toHaveBeenCalledTimes(3)
    const said = tid(w, 'ost-erase-said-3').text()
    expect(said).toContain('Erased for good: the words, tide-table.pdf.')
    expect(said).toContain('Still there: berth-plan.pdf.')
    expect(said).toContain('berth-plan.pdf was not erased: it is under an open dispute')
  })

  it('says where an erased part still waits for another registry', async () => {
    h.chat.eraseMessage = vi.fn().mockImplementation(async (t: string, c: string, id: string, reason: string) =>
      ({ ...(await erased(t, c, id, reason)), copies: id === 't' ? [{ registry: 'https://far.example', state: 'waiting' }] : [] }))
    const w = await open(several())
    await ask(w, 3)
    await yes(w, 3)
    expect(tid(w, 'ost-erase-said-3').text()).toContain('the words: Still waiting for far.example.')
  })

  it('works the same for files sent without words', async () => {
    h.chat.eraseMessage = vi.fn().mockImplementation(erased)
    const w = await open([file(1, 'berth-plan.pdf'), file(2, 'tide-table.pdf')])
    await ask(w, 1)
    expect(tid(w, 'ost-erase-what-1').findAll('label').map((x: any) => x.text())).toEqual(['berth-plan.pdf', 'tide-table.pdf'])
    await yes(w, 1)
    expect(h.chat.eraseMessage.mock.calls.map((c: any[]) => c[2])).toEqual(['f1', 'f2'])
  })

  /** an erase that answers only when the test says so */
  function held() {
    const answers: Array<() => void> = []
    h.chat.eraseMessage = vi.fn().mockImplementation((t: string, c: string, id: string, reason: string) =>
      new Promise((ok) => { answers.push(() => ok(erased(t, c, id, reason))) }))
    return async () => { answers.shift()!(); await settle(10) }
  }

  it('"Keep it" during the run stops what has not been sent, and the outcome is still said', async () => {
    const answer = held()
    const w = await open(several())
    await ask(w, 3)
    await yes(w, 3)
    expect(h.chat.eraseMessage).toHaveBeenCalledTimes(1)
    await tid(w, 'ost-erase-keep-3').trigger('click')
    expect(tid(w, 'ost-erase-keep-3').attributes('disabled')).toBeDefined()
    await answer()
    expect(h.chat.eraseMessage).toHaveBeenCalledTimes(1)
    expect(tid(w, 'ost-erase-ask-3').exists()).toBe(false)
    const said = tid(w, 'ost-erase-said-3').text()
    expect(said).toContain('Erased for good: the words.')
    expect(said).toContain('Still there: berth-plan.pdf, tide-table.pdf.')
  })

  it('the ticks cannot be changed during the run, and "Keep it" still stops it after the first part is gone', async () => {
    const answer = held()
    const w = await open(several())
    await ask(w, 3)
    await yes(w, 3)
    expect(w.findAll('fieldset').map((f: any) => f.attributes('disabled'))).toEqual(['', ''])
    await answer()                                        // the words are gone, the first file is on its way
    await tid(w, 'ost-erase-keep-3').trigger('click')
    await answer()
    expect(h.chat.eraseMessage).toHaveBeenCalledTimes(2)
    const said = tid(w, 'ost-erase-said-3').text()
    expect(said).toContain('Erased for good: the words, berth-plan.pdf.')
    expect(said).toContain('Still there: tide-table.pdf.')
  })

  it('files without words: "Keep it" is still there after the first file is gone', async () => {
    const answer = held()
    const w = await open([file(1, 'berth-plan.pdf'), file(2, 'tide-table.pdf'), file(3, 'crane-list.pdf')])
    await ask(w, 1)
    await yes(w, 1)
    await answer()
    await tid(w, 'ost-erase-keep-1').trigger('click')
    await answer()
    expect(h.chat.eraseMessage).toHaveBeenCalledTimes(2)
    expect(tid(w, 'ost-erase-said-1').text()).toContain('Still there: crane-list.pdf.')
  })

  it('going to another thread lets it finish, and the outcome comes as a notice', async () => {
    const answer = held()
    const ui = useUIStore()
    const info = vi.spyOn(ui, 'showInfo')
    const w = await open(several())
    await ask(w, 3)
    await yes(w, 3)
    h.route.params.id = 'room-b'
    await settle()
    await answer(); await answer(); await answer()
    expect(h.chat.eraseMessage.mock.calls.map((c: any[]) => [c[1], c[2]])).toEqual([['room-a', 't'], ['room-a', 'f1'], ['room-a', 'f2']])
    expect(info).toHaveBeenCalledWith('Erase for good', 'Erased for good: the words, berth-plan.pdf, tide-table.pdf.')
  })

  it('a line of one part asks as before, with no list', async () => {
    h.chat.eraseMessage = vi.fn().mockImplementation(erased)
    const w = await open([line()])
    await ask(w, 1)
    expect(tid(w, 'ost-erase-what-1').exists()).toBe(false)
    await yes(w, 1)
    expect(h.chat.eraseMessage.mock.calls).toEqual([['dev.tok', 'room-a', 'm1', 'mistake']])
    expect(tid(w, 'ost-erase-said-1').exists()).toBe(false)
  })
})

describe('91-CO: under a finger', () => {
  const finger = () => vi.stubGlobal('matchMedia', (q: string) => ({ matches: q === '(hover: none) and (pointer: coarse)', media: q,
    addEventListener: () => {}, removeEventListener: () => {} }))
  afterEach(() => { vi.unstubAllGlobals() })

  it('"Erase for good" stands in the sheet, last and apart from "Delete", with words that tell them apart', async () => {
    finger()
    const w = await open([line({ created_at: ago(60_000) })])
    expect(tid(w, 'ost-erase-1').classes()).toContain('ost-row-act')       // the row's button gives way to the sheet
    await tid(w, 'ost-more-1').trigger('click')
    const rows = w.findAll('[data-testid^="ost-line-"]').filter((x: any) => x.element.tagName === 'BUTTON')
    expect(rows.map((x: any) => x.attributes('data-testid')).slice(-3)).toEqual(['ost-line-delete', 'ost-line-erase', 'ost-line-cancel'])
    expect(tid(w, 'ost-line-delete').text()).toContain('Its text stays on the record.')
    const erase = tid(w, 'ost-line-erase')
    expect(erase.text()).toContain('Erase for good')
    expect(erase.text()).toContain('It cannot be undone.')
    expect(erase.classes()).toContain('apart')
    await erase.trigger('click')
    expect(tid(w, 'ost-erase-ask-1').exists()).toBe(true)
  })
})
