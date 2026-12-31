import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0683 83-FC (the sessions' Guild order gwo_df93b604db604ee41114e324): a file the composer refuses (size, type, count, empty)
 * stays on the screen as a chip of its own, with the reason and a cross, and is never uploaded; Send with one in place asks
 * once whether to send the text without it ("Send the text only" posts the text once and clears the chips, "Keep editing"
 * changes nothing); a file going up says so on its chip, and a failed one keeps its chip with the reason. The rules
 * (five MB, the types, the count) are the registry's and unchanged. The harness is PocketOurStateThread.attach.test.ts's.
 * BASE (f349fd167): a refused file leaves a note above the box and nothing else; Send clears the note and posts the text alone.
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

const OVER = () => bigFile('big.pdf', 'application/pdf', 6 * 1024 * 1024)
const SVG = () => bigFile('logo.svg', 'image/svg+xml', 100)
const textBodies = () => bodies().filter((b: any) => b.kind === 'text').map((b: any) => b.body)

describe('a refused file stays visible', () => {
  it('shows a pasted file over five MB as a refused chip with its name and why, and uploads nothing', async () => {
    const w = await open()
    paste(w, [OVER()])
    await settle()
    expect(refusedChips(w)).toHaveLength(1)
    expect(refusedChips(w)[0].text()).toContain('big.pdf')
    expect(refusedChips(w)[0].text()).toContain('it is over 5.0 MB')
    expect(chips(w)).toHaveLength(0)                                  // it is not a staged file
    expect(h.chat.uploadAttachment).not.toHaveBeenCalled()
    expect(h.chat.postMessage).not.toHaveBeenCalled()
  })

  it('does the same for a dropped file and for one chosen with the paperclip', async () => {
    const w = await open()
    drag(w, 'drop', [OVER()])
    await settle()
    expect(refusedChips(w)).toHaveLength(1)
    const picker = w.find('input[type="file"]')
    Object.defineProperty(picker.element, 'files', { value: [SVG()], configurable: true })
    await picker.trigger('change')
    await settle()
    expect(refusedChips(w)).toHaveLength(2)
    expect(refusedChips(w)[1].text()).toContain('logo.svg')
    expect(refusedChips(w)[1].text()).toContain('only images, PDF, text, Markdown, JSON and CSV are taken')
  })

  it('names an empty file and a file past the count the same way', async () => {
    const w = await open()
    paste(w, [bigFile('none.txt', 'text/plain', 0)])
    await settle()
    expect(refusedChips(w)[0].text()).toContain('none.txt')
    expect(refusedChips(w)[0].text()).toContain('it is empty')
    paste(w, [png('1.png'), png('2.png'), png('3.png'), png('4.png'), png('5.png'), png('6.png'), png('7.png')])
    await settle()
    expect(chips(w)).toHaveLength(5)
    const last = refusedChips(w)[1]
    expect(last.text()).toContain('6.png and 1 more')
    expect(last.text()).toContain('5 files at most go in one message')
  })

  it('keeps it when the person types, when a file is staged beside it, and until its cross is pressed', async () => {
    const w = await open()
    paste(w, [OVER()])
    await settle()
    await type(w, 'pdf attached.')
    paste(w, [png('ok.png')])
    await settle()
    expect(refusedChips(w)).toHaveLength(1)
    expect(chips(w)).toHaveLength(1)
    await refusedChips(w)[0].find('button').trigger('click')
    await settle()
    expect(refusedChips(w)).toHaveLength(0)
    expect(chips(w)).toHaveLength(1)
    expect(box(w).value).toBe('pdf attached.')
  })

  it('still says the same words in the note above the box, as before', async () => {
    const w = await open()
    paste(w, [OVER()])
    await settle()
    expect(w.find('[data-testid="ost-hint"]').text()).toContain('big.pdf is over 5.0 MB.')
  })

  it('does not follow the person into another room', async () => {
    const w = await open()
    paste(w, [OVER()])
    await settle()
    h.route.params.id = 'room-b'
    await settle()
    expect(refusedChips(w)).toHaveLength(0)
  })
})

describe('Send meets a refused file', () => {
  it('asks once, beside the box, and posts nothing', async () => {
    const w = await open()
    paste(w, [OVER()])
    await type(w, 'pdf attached.')
    await send(w)
    expect(ask(w).exists()).toBe(true)
    expect(ask(w).text()).toContain('big.pdf was not attached: it is over 5.0 MB. Send the text without it?')
    expect(w.find('[data-testid="ost-refused-send"]').text()).toBe('Send the text only')
    expect(w.find('[data-testid="ost-refused-keep"]').text()).toBe('Keep editing')
    expect(h.chat.postMessage).not.toHaveBeenCalled()
    expect(h.chat.uploadAttachment).not.toHaveBeenCalled()
    expect(refusedChips(w)).toHaveLength(1)
    expect(box(w).value).toBe('pdf attached.')
  })

  it('"Send the text only" posts the text exactly once and clears the refused chips', async () => {
    const w = await open()
    paste(w, [OVER()])
    await type(w, 'pdf attached.')
    await send(w)
    await w.find('[data-testid="ost-refused-send"]').trigger('click')
    await settle(8)
    expect(textBodies()).toEqual(['pdf attached.'])
    expect(h.chat.postMessage).toHaveBeenCalledTimes(1)
    expect(h.chat.uploadAttachment).not.toHaveBeenCalled()
    expect(refusedChips(w)).toHaveLength(0)
    expect(ask(w).exists()).toBe(false)
    expect(box(w).value).toBe('')
  })

  it('"Keep editing" posts nothing and leaves the chip and the text where they are', async () => {
    const w = await open()
    paste(w, [OVER()])
    await type(w, 'pdf attached.')
    await send(w)
    await w.find('[data-testid="ost-refused-keep"]').trigger('click')
    await settle()
    expect(ask(w).exists()).toBe(false)
    expect(h.chat.postMessage).not.toHaveBeenCalled()
    expect(refusedChips(w)).toHaveLength(1)
    expect(box(w).value).toBe('pdf attached.')
    await send(w)                                                     // it asks again, once, when Send is pressed again
    expect(ask(w).exists()).toBe(true)
    expect(h.chat.postMessage).not.toHaveBeenCalled()
  })

  it('asks the same for a dropped file, and for several', async () => {
    const w = await open()
    drag(w, 'drop', [OVER(), SVG()])
    await type(w, 'both attached')
    await send(w)
    expect(ask(w).text()).toContain('big.pdf was not attached: it is over 5.0 MB.')
    expect(ask(w).text()).toContain('logo.svg was not attached: only images, PDF, text, Markdown, JSON and CSV are taken.')
    expect(ask(w).text()).toContain('Send the text without them?')
    expect(h.chat.postMessage).not.toHaveBeenCalled()
  })

  it('with no text and nothing staged, says why nothing was sent and keeps the chip', async () => {
    const w = await open()
    paste(w, [OVER()])
    await settle()
    expect(w.find('[data-testid="ost-send"]').attributes('disabled')).toBeUndefined()
    await send(w)
    expect(w.find('[data-testid="ost-hint"]').text()).toContain('Nothing was sent.')
    expect(w.find('[data-testid="ost-hint"]').text()).toContain('big.pdf was not attached: it is over 5.0 MB.')
    expect(ask(w).exists()).toBe(false)
    expect(refusedChips(w)).toHaveLength(1)
    expect(h.chat.postMessage).not.toHaveBeenCalled()
  })

  it('with an accepted file beside it, asks about the rest and sends the file with the text', async () => {
    const w = await open()
    paste(w, [OVER(), png('ok.png')])
    await type(w, 'caption')
    await send(w)
    expect(ask(w).text()).toContain('Send the rest without it?')
    expect(w.find('[data-testid="ost-refused-send"]').text()).toBe('Send the rest')
    expect(h.chat.uploadAttachment).not.toHaveBeenCalled()
    await w.find('[data-testid="ost-refused-send"]').trigger('click')
    await settle(10)
    expect(h.chat.uploadAttachment.mock.calls.map((c: any[]) => c[2].name)).toEqual(['ok.png'])
    expect(bodies().map((b: any) => b.kind)).toEqual(['card', 'text'])
    expect(refusedChips(w)).toHaveLength(0)
  })

  it('does not ask about a slash command, which is not a message', async () => {
    const w = await open()
    paste(w, [OVER()])
    await type(w, '/me waves')
    await send(w)
    expect(ask(w).exists()).toBe(false)
    expect(textBodies()).toEqual(['/me waves'])
    expect(refusedChips(w)).toHaveLength(1)
  })

  it('does not ask when no file was refused: an accepted file goes out with the text as before', async () => {
    const w = await open()
    paste(w, [png('ok.png')])
    await type(w, 'caption')
    await send(w)
    expect(ask(w).exists()).toBe(false)
    expect(bodies().map((b: any) => b.kind)).toEqual(['card', 'text'])
    expect(chips(w)).toHaveLength(0)
  })
})

describe('a file going up', () => {
  it('says so on its chip while it goes, and the chip leaves when its card is in the room', async () => {
    const w = await open()
    let done: (v: any) => void = () => {}
    h.chat.uploadAttachment = vi.fn().mockImplementation((_t: string, _c: string, file: File) =>
      new Promise((res) => { done = () => res({ attachment_id: 'att_1', id: 'att_1', card: { type: 'media', name: file.name } }) }))
    paste(w, [png('slow.png')])
    await type(w, 'caption')
    await send(w)
    expect(chips(w)).toHaveLength(1)
    expect(chips(w)[0].attributes('data-state')).toBe('uploading')
    expect(chips(w)[0].find('[data-testid="ost-chip-uploading"]').text()).toBe('uploading…')
    done(null)
    await settle(10)
    expect(chips(w)).toHaveLength(0)
    expect(bodies().map((b: any) => b.kind)).toEqual(['card', 'text'])
  })

  it('keeps the chip of a file that failed, with the reason, and the retry sends it', async () => {
    const w = await open()
    paste(w, [png('a.png')])
    await type(w, 'caption')
    h.chat.uploadAttachment = vi.fn().mockRejectedValue(Object.assign(new Error('413'), { status: 413, detail: 'files are limited here' }))
    await send(w)
    expect(chips(w)).toHaveLength(1)
    expect(chips(w)[0].attributes('data-state')).toBe('failed')
    expect(w.find('[data-testid="ost-hint"]').text()).toContain('a.png: files are limited here')     // 91-CO: said once, above
    expect(box(w).value).toBe('caption')
    let n = 0
    h.chat.uploadAttachment = vi.fn().mockImplementation(async (_t: string, _c: string, file: File) =>
      ({ attachment_id: `att_${++n}`, id: `att_${n}`, card: { type: 'media', name: file.name } }))
    await send(w)
    expect(chips(w)).toHaveLength(0)
    expect(bodies().map((b: any) => b.kind)).toEqual(['card', 'text'])
  })

  it('an offline failure says offline above the box, and keeps the file', async () => {
    const w = await open()
    paste(w, [png('a.png')])
    await type(w, 'caption')
    h.chat.uploadAttachment = vi.fn().mockRejectedValue(new TypeError('Failed to fetch'))
    await send(w)
    expect(chips(w)[0].attributes('data-state')).toBe('failed')
    expect(w.find('[data-testid="ost-hint"]').text()).toContain('Offline')
  })
})
