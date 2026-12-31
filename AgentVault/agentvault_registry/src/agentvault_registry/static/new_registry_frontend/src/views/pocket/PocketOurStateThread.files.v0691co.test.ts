import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0691 91-CO (C6 and the two states): a file shows how far it is and a cross stops it; a lost answer is "not known", never
 * "failed", and is sent again as the same request; your words wait for the files. The harness is
 * PocketOurStateThread.enterWhileSending's.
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

let w: any = null
let server = 100
async function settle(n = 8) { for (let i = 0; i < n; i++) await flushPromises() }
const lost = () => Object.assign(new Error('network'), {})
const refused = (status: number, detail: string) => Object.assign(new Error(detail), { status, detail })
const stored = (p: any, t: string) => ({ message: { id: `m${++server}`, seq: server, kind: p.kind, body: p.body, card: p.card, client_ref: p.client_ref,
  sender_ptype: t === 'agent.tok' ? 'agent' : 'developer', sender_id: 6, created_at: '2026-12-28T09:00:00Z' } })
async function open(history: any[] = []) {
  h.chat.getMessages = vi.fn().mockResolvedValue({ messages: history, last_seq: history.length, page_bound: 40, kind: 'dm', my_state: 'active',
    my_last_read_seq: history.length, counterparty: { kind: 'developer', id: 2, display_name: 'Mira' } })
  h.chat.markRead = vi.fn().mockResolvedValue({})
  h.chat.postMessage = vi.fn().mockImplementation(async (t: string, _c: string, p: any) => stored(p, t))
  h.chat.uploadAttachment = vi.fn().mockImplementation(async (_t: string, _c: string, file: File) =>
    ({ attachment_id: `att_${file.name}`, card: { v: 1, type: 'media', data: { name: file.name, attachment_id: `att_${file.name}`, mime: 'text/plain' } } }))
  w = mount(PocketOurStateThread, opts)
  await settle()
  return w
}
async function choose(...names: string[]) {
  const input = w.find('[data-testid="ost-file"]').element as HTMLInputElement
  Object.defineProperty(input, 'files', { value: names.map((n) => new File(['x'], n, { type: 'text/plain' })), configurable: true })
  await w.find('[data-testid="ost-file"]').trigger('change')
  await settle()
}
const box = () => w.find('[data-testid="ost-input"]')
const typed = () => (box().element as HTMLTextAreaElement).value
async function pressSend() { await w.find('[data-testid="ost-send"]').trigger('click'); await settle() }
const posts = () => h.chat.postMessage.mock.calls.map((c: any[]) => c[2])
const chips = () => w.findAll('.ost-chip .ost-chip-name').map((x: any) => x.text())

beforeEach(() => { setActivePinia(createPinia()); localStorage.clear(); h.chat = {}; h.auth.activeAgent = null; server = 100 })
afterEach(() => { w?.unmount(); w = null; vi.restoreAllMocks() })

describe('91-CO: a file on its way', () => {
  it('shows how far it is, and its cross stops it while the others still go', async () => {
    await open()
    const hold: Array<{ signal: AbortSignal; say: (n: number) => void }> = []
    h.chat.uploadAttachment = vi.fn().mockImplementation((_t: string, _c: string, file: File, _n: unknown, watch: any) => new Promise((ok, no) => {
      if (file.name === 'two.txt') { ok({ card: { v: 1, type: 'media', data: { name: file.name } } }); return }
      hold.push({ signal: watch.signal, say: watch.onProgress })
      watch.signal.addEventListener('abort', () => no(Object.assign(new Error('stopped'), { stopped: true })))
    }))
    await choose('one.txt', 'two.txt')
    await pressSend()
    hold[0]!.say(0.5)
    await settle()
    expect(w.find('[data-testid="ost-chip-uploading"]').text()).toContain('50%')
    expect(w.find('[role="progressbar"]').attributes('aria-valuenow')).toBe('50')
    await w.find('.ost-chip .ost-chip-x').trigger('click')
    await settle()
    expect(hold[0]!.signal.aborted).toBe(true)
    expect(posts().map((p: any) => p.card?.data?.name)).toEqual(['two.txt'])
    expect(chips()).toEqual([])
  })

  it('whose answer was lost says "Not known yet", keeps your words, and goes again as the same request', async () => {
    await open()
    h.chat.postMessage = vi.fn().mockRejectedValueOnce(lost()).mockImplementation(async (t: string, _c: string, p: any) => stored(p, t))
    await choose('plan.txt')
    await box().setValue('the plan')
    await pressSend()
    expect(w.find('[data-testid="ost-chip-unknown"]').text()).toBe('Not known yet')
    expect(w.find('[data-testid="ost-words-wait"]').text()).toBe('Your words wait for the files.')
    expect(typed()).toBe('the plan')
    await w.find('.ost-chip .ost-pending-again').trigger('click')
    await settle()
    expect(posts()).toHaveLength(2)
    expect(posts()[1]).toEqual(posts()[0])                      // the same request, the same client_ref
    expect(h.chat.uploadAttachment).toHaveBeenCalledTimes(1)
    expect(chips()).toEqual([])
    expect(typed()).toBe('the plan')
  })

  it('pressing Send while it is not known sends that request again too, never a new one', async () => {
    await open()
    h.chat.postMessage = vi.fn().mockRejectedValueOnce(refused(502, 'bad gateway')).mockImplementation(async (t: string, _c: string, p: any) => stored(p, t))
    await choose('plan.txt')
    await box().setValue('the plan')
    await pressSend()
    await pressSend()
    expect(posts()[1]).toEqual(posts()[0])
    expect(posts()[2]).toMatchObject({ kind: 'text', body: 'the plan' })
    expect(h.chat.uploadAttachment).toHaveBeenCalledTimes(1)
  })

  it('a refusal is a failure, and the box says what to do about it', async () => {
    await open()
    h.chat.uploadAttachment = vi.fn().mockRejectedValue(refused(415, 'this kind of file is not accepted'))
    await choose('plan.txt')
    await box().setValue('the plan')
    await pressSend()
    // the reason once, above the box, with the file's name; the chip keeps the name and the red edge
    expect(w.text().split('this kind of file is not accepted').length - 1).toBe(1)
    expect(w.find('[data-testid="ost-hint"]').text()).toContain('plan.txt: this kind of file is not accepted')
    expect(w.find('.ost-chip').attributes('data-state')).toBe('failed')
    expect(w.find('[data-testid="ost-words-wait"]').text()).toBe('Your words wait for the files. Take out the one that failed, then send.')
    expect(typed()).toBe('the plan')
    expect(h.chat.postMessage).not.toHaveBeenCalled()
  })
})

describe('91-CO: your line, not sent or not known', () => {
  const state = () => w.find('.ost-pending')

  it('a lost answer: the line says so and goes again with the same client_ref', async () => {
    await open()
    h.chat.postMessage = vi.fn().mockRejectedValueOnce(refused(500, 'boom')).mockImplementation(async (t: string, _c: string, p: any) => stored(p, t))
    await box().setValue('I paid the fee')
    await pressSend()
    expect(typed()).toBe('')
    expect(state().attributes('data-state')).toBe('unknown')
    expect(state().text()).toContain('Not known yet. The answer was lost: it may already be in the thread.')
    expect(state().text()).toContain('The same request: it cannot be posted twice.')
    await state().find('.ost-pending-again').trigger('click')
    await settle()
    expect(posts()[1]).toEqual(posts()[0])
    expect(state().exists()).toBe(false)
    expect(localStorage.getItem('os_outbox')).toBeNull()
  })

  it('refused on the second try, the words come back to the box with the reason', async () => {
    await open()
    h.chat.postMessage = vi.fn().mockRejectedValueOnce(lost()).mockRejectedValue(refused(403, 'you were muted here'))
    await box().setValue('one more')
    await pressSend()
    await state().find('.ost-pending-again').trigger('click')
    await settle()
    expect(typed()).toBe('one more')
    expect(w.find('[data-testid="ost-hint"]').text()).toContain('you were muted here')
    expect(state().exists()).toBe(false)
  })

  it('with no network it never left, and says that instead', async () => {
    vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false)
    await open()
    h.chat.postMessage = vi.fn().mockRejectedValue(lost())
    await box().setValue('on my way')
    await pressSend()
    expect(state().attributes('data-state')).toBe('offline')
    expect(state().text()).toContain('Not sent yet. You are offline, it goes when you are back.')
    expect(state().find('.ost-pending-again').exists()).toBe(false)
  })

  it('that the thread then brings waits no longer', async () => {
    const history: any[] = []
    await open(history)
    h.chat.postMessage = vi.fn().mockRejectedValueOnce(lost())
    await box().setValue('did it land')
    await pressSend()
    const ref = posts()[0].client_ref
    ;(w.vm as any).ingest({ id: 'm9', seq: 9, kind: 'text', body: 'did it land', client_ref: ref, sender_ptype: 'developer', sender_id: 6 })
    await settle()
    expect(state().exists()).toBe(false)
    expect(localStorage.getItem('os_outbox')).toBeNull()
  })
})

describe('91-CO: one send, one name', () => {
  const AGENT = 'did:theprotocol:test:clerk'
  const tokens = (f: any) => f.mock.calls.map((c: any[]) => c[0])
  async function changing(start: any, then: any) {
    const { reactive } = await import('vue')
    const was = h.auth
    h.auth = reactive({ ...was, activeAgent: start }) as any
    localStorage.setItem('ourchat.speakAs.room-a', AGENT)
    await open()
    h.chat.uploadAttachment = vi.fn().mockImplementation(async (_t: string, _c: string, file: File) => {
      if (file.name === 'a.txt') h.auth.activeAgent = then
      return { attachment_id: `att_${file.name}`, card: { v: 1, type: 'media', data: { name: file.name, attachment_id: `att_${file.name}`, mime: 'text/plain' } } }
    })
    await choose('a.txt', 'b.txt')
    await box().setValue('both')
    await pressSend()
    return was
  }

  it('the files and the words go out as the one who pressed Send, though the speaker changes mid-way', async () => {
    const was = await changing(null, { did: AGENT, name: 'Harbor Clerk' })
    expect(tokens(h.chat.uploadAttachment)).toEqual(['dev.tok', 'dev.tok'])
    expect(tokens(h.chat.postMessage)).toEqual(['dev.tok', 'dev.tok', 'dev.tok'])
    h.auth = was
  })

  it('stops where that one can no longer send, and says so; nothing goes out under another name', async () => {
    const was = await changing({ did: AGENT, name: 'Harbor Clerk' }, null)
    expect(tokens(h.chat.uploadAttachment)).toEqual(['agent.tok'])
    expect(tokens(h.chat.postMessage)).toEqual(['agent.tok'])
    expect(w.find('[data-testid="ost-hint"]').text()).toContain('cannot send it now.')
    expect(chips()).toEqual(['b.txt'])
    h.auth = was
  })
})

describe('91-CO: a refused line goes back to its own writer', () => {
  const AGENT = 'did:theprotocol:test:clerk'
  const KEPT = 'Not sent: you were muted here The words are kept as a draft for You.'
  let was: any = null
  /** the box writes as you; one line waits whose answer was lost */
  async function lineWaits() {
    const { reactive } = await import('vue')
    was = h.auth
    h.auth = reactive({ ...was, activeAgent: null }) as any
    localStorage.setItem('ourchat.speakAs.room-a', AGENT)
    await open()
    h.chat.postMessage = vi.fn().mockRejectedValueOnce(lost())
    await box().setValue('one more')
    await pressSend()
  }
  const toAgent = async () => { h.auth.activeAgent = { did: AGENT, name: 'Harbor Clerk' }; await settle() }
  async function itsOwnBox() {
    expect(typed()).toBe('')
    expect(w.find('[data-testid="ost-hint"]').text()).toContain(KEPT)
    h.auth.activeAgent = null
    await settle()
    expect(typed()).toBe('one more')
    h.auth = was
  }

  it('after "Send again": not into the box of whoever writes by then, and it is sent once', async () => {
    await lineWaits()
    let no: () => void = () => {}
    h.chat.postMessage = vi.fn().mockImplementation(() => new Promise((_r, reject) => { no = () => reject(refused(403, 'you were muted here')) }))
    await w.find('.ost-pending .ost-pending-again').trigger('click')
    await toAgent()                                   // the choice changes while the answer is out
    expect(h.chat.postMessage).toHaveBeenCalledTimes(1)
    no(); await settle()
    await itsOwnBox()
  })

  it('refused when the waiting lines are sent by themselves: the words are kept, not dropped', async () => {
    await lineWaits()
    h.chat.postMessage = vi.fn().mockRejectedValue(refused(403, 'you were muted here'))
    await toAgent()                                   // a change of the acting agent sends what waits
    expect(h.chat.postMessage).toHaveBeenCalledTimes(1)
    expect(w.find('.ost-pending').exists()).toBe(false)
    await itsOwnBox()
  })
})
