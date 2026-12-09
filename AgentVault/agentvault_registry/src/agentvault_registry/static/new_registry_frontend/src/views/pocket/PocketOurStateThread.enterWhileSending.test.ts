import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0683 83-FD (the sessions' Guild order gwo_0ce62c94fca58f8d31183f0a): Enter in the chat composer sends nothing more while a send
 * is still going, as the Send button already does. ONE rule for the button and the key: send() asks sendDisabled, the condition
 * the button's disabled attribute reads (a send or a service call going, nothing to send, the room left).
 * BASE (83-FC's tip 9ee757e9e): a second Enter while the first message was still going posted the same text twice; with a file
 * staged it uploaded the file twice and posted its card and the text twice. The harness is PocketOurStateThread.refusedFile.test.ts's.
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

const bigFile = (name: string, type: string, size: number) => {
  const f = new File(['x'], name, { type })
  Object.defineProperty(f, 'size', { value: size })       // the size a test names, without a buffer of that size
  return f
}
const png = (name = 'shot.png') => new File(['x'], name, { type: 'image/png' })

async function open(kind = 'dm') {
  h.chat.getMessages = vi.fn().mockResolvedValue({ messages: [], last_seq: 0, page_bound: 40, kind, my_state: 'active',
    my_last_read_seq: 0, counterparty: { kind: 'developer', id: 2, display_name: 'Mira' } })
  h.chat.markRead = vi.fn().mockResolvedValue({})
  let n = 0
  h.chat.uploadAttachment = vi.fn().mockImplementation(async (_t: string, _c: string, file: File) =>
    ({ attachment_id: `att_${++n}`, id: `att_${n}`, card: { type: 'media', name: file.name } }))
  let seq = 0
  h.chat.postMessage = vi.fn().mockImplementation(async (_t: string, conv: string, p: any) => ({ message: {
    id: `m${++seq}`, seq, kind: p.kind, body: p.body, card: p.card, sender_ptype: 'developer', sender_id: 6, conversation_id: conv } }))
  const w = mount(PocketOurStateThread, opts)
  for (let i = 0; i < 4; i++) await flushPromises()
  return w
}
const box = (w: any) => w.find('[data-testid="ost-input"]').element as HTMLTextAreaElement
const chips = (w: any) => w.findAll('.ost-chip')
const refusedChips = (w: any) => w.findAll('.ost-refused')
const ask = (w: any) => w.find('[data-testid="ost-refused-ask"]')
const bodies = () => h.chat.postMessage.mock.calls.map((c: any[]) => c[2])

/** a paste or a drop is an event carrying a clipboard or a data transfer: built by hand so the test says what it holds */
function paste(w: any, files: File[]) {
  const ev = new Event('paste', { bubbles: true, cancelable: true })
  Object.defineProperty(ev, 'clipboardData', { value: { files, items: [] } })
  w.find('[data-testid="ost-input"]').element.dispatchEvent(ev)
  return ev
}
function drag(w: any, type: 'dragover' | 'dragleave' | 'drop', files: File[], types: string[] = ['Files']) {
  const ev = new Event(type, { bubbles: true, cancelable: true })
  Object.defineProperty(ev, 'dataTransfer', { value: { files, types, items: [] } })
  w.find('.ost-input-wrap').element.dispatchEvent(ev)
  return ev
}
async function settle(n = 4) { for (let i = 0; i < n; i++) await flushPromises() }
async function type(w: any, text: string) { await w.find('[data-testid="ost-input"]').setValue(text); await settle(2) }
async function send(w: any) { await w.find('[data-testid="ost-send"]').trigger('click'); await settle(6) }

beforeEach(() => {
  setActivePinia(createPinia())
  h.chat = {}
  h.route.params.id = 'room-a'
  h.auth.activeAgent = null
  localStorage.clear()
})
afterEach(() => { document.body.innerHTML = '' })


const enter = (w: any, init: Record<string, unknown> = {}) => w.find('[data-testid="ost-input"]').trigger('keydown', { key: 'Enter', ...init })
/** two Enters in the same tick: nothing has rendered between them, so only the state the first send set can stop the second */
function enterTwiceAtOnce(w: any) {
  const el = w.find('[data-testid="ost-input"]').element as HTMLTextAreaElement
  for (let i = 0; i < 2; i++) el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }))
}
const textBodies = () => bodies().filter((b: any) => b.kind === 'text').map((b: any) => b.body)
const message = (conv: string, p: any, seq: number, extra: Record<string, unknown> = {}) => ({ message: {
  id: `m${seq}`, seq, kind: p.kind, body: p.body, card: p.card, sender_ptype: 'developer', sender_id: 6, conversation_id: conv }, ...extra })
/** a post that stays open until the test lets it go: every call is kept, so a second post would show */
function holdPosts(extra: Record<string, unknown> = {}) {
  const open: Array<() => void> = []
  let seq = 0
  h.chat.postMessage = vi.fn().mockImplementation((_t: string, conv: string, p: any) =>
    new Promise((res) => { open.push(() => res(message(conv, p, ++seq, extra))) }))
  return { releaseAll: async () => { while (open.length) open.shift()!(); await settle(8) } }
}
function holdUploads() {
  const open: Array<() => void> = []
  let n = 0
  h.chat.uploadAttachment = vi.fn().mockImplementation((_t: string, _c: string, file: File) =>
    new Promise((res) => { open.push(() => res({ attachment_id: `att_${++n}`, id: `att_${n}`, card: { type: 'media', name: file.name } })) }))
  return { releaseAll: async () => { while (open.length) open.shift()!(); await settle(10) } }
}

describe('Enter while a send is still going', () => {
  it('a text post held open: Enter twice, then the post returns: one message', async () => {
    const w = await open()
    const held = holdPosts()
    await type(w, 'on the way')
    await enter(w)
    await enter(w)
    await settle(2)
    expect(h.chat.postMessage).toHaveBeenCalledTimes(1)
    await held.releaseAll()
    expect(textBodies()).toEqual(['on the way'])
    expect(h.chat.postMessage).toHaveBeenCalledTimes(1)
    expect(box(w).value).toBe('')
  })

  it('two Enters in the same tick: one message', async () => {
    const w = await open()
    const held = holdPosts()
    await type(w, 'same tick')
    enterTwiceAtOnce(w)
    await settle(2)
    expect(h.chat.postMessage).toHaveBeenCalledTimes(1)
    await held.releaseAll()
    expect(textBodies()).toEqual(['same tick'])
  })

  it('a staged file whose upload is held open: Enter twice, then it returns: one upload, one card, one text', async () => {
    const w = await open()
    const up = holdUploads()
    paste(w, [png('slow.png')])
    await type(w, 'caption')
    await enter(w)
    await enter(w)
    await settle(2)
    expect(h.chat.uploadAttachment).toHaveBeenCalledTimes(1)
    await up.releaseAll()
    expect(h.chat.uploadAttachment).toHaveBeenCalledTimes(1)
    expect(bodies().map((b: any) => b.kind)).toEqual(['card', 'text'])
    expect(textBodies()).toEqual(['caption'])
    expect(chips(w)).toHaveLength(0)
  })

  it('the Send button stays disabled while the send goes, and the same rule lets the key through when it is not', async () => {
    const w = await open()
    const held = holdPosts()
    await type(w, 'hello')
    expect(w.find('[data-testid="ost-send"]').attributes('disabled')).toBeUndefined()
    await enter(w)
    await settle(2)
    expect(w.find('[data-testid="ost-send"]').attributes('disabled')).toBeDefined()
    await held.releaseAll()
    expect(w.find('[data-testid="ost-send"]').attributes('disabled')).toBeDefined()     // nothing left in the box: still disabled
    await type(w, 'again')
    expect(w.find('[data-testid="ost-send"]').attributes('disabled')).toBeUndefined()
  })
})

describe('Enter when no send is going: as before', () => {
  it('after the first send has finished, Enter sends the next message', async () => {
    const w = await open()
    await type(w, 'one')
    await enter(w)
    await settle(6)
    await type(w, 'two')
    await enter(w)
    await settle(6)
    expect(textBodies()).toEqual(['one', 'two'])
  })

  it('Shift+Enter sends nothing, and Enter with an empty box sends nothing', async () => {
    const w = await open()
    await type(w, 'a line')
    await enter(w, { shiftKey: true })
    await settle(4)
    expect(h.chat.postMessage).not.toHaveBeenCalled()
    await type(w, '   ')
    await enter(w)
    await settle(4)
    expect(h.chat.postMessage).not.toHaveBeenCalled()
  })

  it('an Enter that follows a failed upload sends again: the retry rule is untouched', async () => {
    const w = await open()
    paste(w, [png('a.png')])
    await type(w, 'caption')
    h.chat.uploadAttachment = vi.fn().mockRejectedValue(Object.assign(new Error('413'), { status: 413, detail: 'files are limited here' }))
    await enter(w)
    await settle(6)
    expect(chips(w)).toHaveLength(1)
    expect(h.chat.postMessage).not.toHaveBeenCalled()
    let n = 0
    h.chat.uploadAttachment = vi.fn().mockImplementation(async (_t: string, _c: string, file: File) =>
      ({ attachment_id: `att_${++n}`, id: `att_${n}`, card: { type: 'media', name: file.name } }))
    await enter(w)
    await settle(8)
    expect(h.chat.uploadAttachment).toHaveBeenCalledTimes(1)
    expect(bodies().map((b: any) => b.kind)).toEqual(['card', 'text'])
  })

  it('a refused file and text: Enter asks 83-FC\'s question and posts nothing; a second Enter asks no more and posts nothing', async () => {
    const w = await open()
    paste(w, [bigFile('big.pdf', 'application/pdf', 6 * 1024 * 1024)])
    await type(w, 'pdf attached.')
    await enter(w)
    await settle(4)
    expect(w.find('[data-testid="ost-refused-ask"]').exists()).toBe(true)
    expect(h.chat.postMessage).not.toHaveBeenCalled()
    expect(h.chat.uploadAttachment).not.toHaveBeenCalled()
    await enter(w)
    await settle(4)
    expect(w.findAll('[data-testid="ost-refused-ask"]')).toHaveLength(1)
    expect(h.chat.postMessage).not.toHaveBeenCalled()
  })
})

describe('the rule is the button\'s, not only the in-flight flag', () => {
  it('after a post answered with the room left, the box takes no more: the button is disabled and Enter sends nothing', async () => {
    const w = await open()
    const held = holdPosts({ my_state: 'left' })
    await type(w, 'last words')
    await enter(w)
    await held.releaseAll()
    expect(h.chat.postMessage).toHaveBeenCalledTimes(1)
    const field = w.find('[data-testid="ost-input"]')
    expect(field.exists()).toBe(true)                                      // the box is still there to press Enter in
    await field.setValue('more')
    await settle(2)
    expect(w.find('[data-testid="ost-send"]').attributes('disabled')).toBeDefined()
    await enter(w)
    await settle(4)
    expect(h.chat.postMessage).toHaveBeenCalledTimes(1)
    expect(textBodies()).toEqual(['last words'])
  })
})
