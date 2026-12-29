import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0690 90-ER: erase a line for good. The control is offered where the registry would take it (your own line at any age, also one
 * you took back; the room owner and an administrator; not someone else's line), the question says what it cannot do and wants a
 * reason, the tombstone says who erased it and why, and the other registries' state is shown. The registry's refusal is shown as
 * its sentence, with the take-back beside it. The harness is PocketOurStateThread.edit.test.ts's.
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

describe('where erasing is offered', () => {
  it('on your own line, days old', async () => {
    const w = await open([line()])
    expect(tid(w, 'ost-erase-1').text()).toBe('Erase')
  })
  it('on your own line that was taken back, as "Erase for good"', async () => {
    const w = await open([gone()])
    expect(tid(w, 'ost-erase-1').text()).toBe('Erase for good')
  })
  it('not on someone else\'s line (control: the same line, another sender)', async () => {
    const w = await open([line({ sender_id: 2 })])
    expect(tid(w, 'ost-erase-1').exists()).toBe(false)
  })
  it('on someone else\'s line for an administrator', async () => {
    h.auth.userRole = 'admin'
    const w = await open([line({ sender_id: 2 })])
    expect(tid(w, 'ost-erase-1').exists()).toBe(true)
  })
  it('not on a line that is erased already, which says who and why', async () => {
    const w = await open([gone({ erased: mark })])
    expect(tid(w, 'ost-erase-1').exists()).toBe(false)
    expect(tid(w, 'ost-erased-1').text()).toContain('Erased by its author on')
    expect(tid(w, 'ost-erased-1').text()).toContain('Reason: a password or key.')
    expect(tid(w, 'ost-erased-1').text()).not.toMatch(/[a-z]day,|GMT|\d:\d\d:\d\d/)        // the day and the time, nothing longer
  })
})

describe('erasing', () => {
  it('says what it cannot do, wants a reason, and leaves the mark and where it stands elsewhere', async () => {
    const w = await open([line()], { backup_days: 12 })
    h.chat.eraseMessage = vi.fn().mockResolvedValue({ message: gone({ erased: mark }),
      copies: [{ registry: 'https://b.example', state: 'waiting' }] })
    await tid(w, 'ost-erase-1').trigger('click')
    expect(tid(w, 'ost-erase-ask-1').text()).toContain('mail, a push or a webhook that has left')
    expect(tid(w, 'ost-erase-ask-1').text()).toContain('backups keep the words until they run out, here after 12 days.')
    expect((tid(w, 'ost-erase-yes-1').element as HTMLButtonElement).disabled).toBe(true)
    await tid(w, 'ost-erase-secret-1').setValue()
    await tid(w, 'ost-erase-yes-1').trigger('click')
    await settle()
    expect(h.chat.eraseMessage).toHaveBeenCalledWith('dev.tok', 'room-a', 'm1', 'secret')
    expect(w.text()).not.toContain('the word in question')
    expect(tid(w, 'ost-erased-1').text()).toContain('Reason: a password or key.')
    expect(tid(w, 'ost-erase-copies-1').text()).toBe('Still waiting for b.example.')
    const writes = vi.mocked(putThread).mock.calls
    const kept = JSON.stringify(writes[writes.length - 1])                    // the device's kept copy, written after the erase
    expect(kept).toContain('"m1"')
    expect(kept).not.toContain('the word in question')
  })
  it('drops this device\'s kept copy of a thread that is not open when one of its lines is erased', async () => {
    await open([line()])
    h.stream.onMessageDeleted({ conversation_id: 'room-b', message: gone({ id: 'z9', conversation_id: 'room-b' }) })
    expect(dropThread).not.toHaveBeenCalled()                       // control: a line only taken back changes nothing there
    h.stream.onMessageDeleted({ conversation_id: 'room-b', message: gone({ id: 'z9', conversation_id: 'room-b', erased: mark }) })
    expect(dropThread).toHaveBeenCalledWith('room-b')
  })
  it('names no days where the registry names none', async () => {
    const w = await open([line()], { backup_days: 0 })
    await tid(w, 'ost-erase-1').trigger('click')
    expect(tid(w, 'ost-erase-ask-1').text()).toContain('until they run out.')
    expect(tid(w, 'ost-erase-ask-1').text()).not.toContain('days')
  })
  it('shows the refusal as its sentence, with the take-back beside it on a fresh line', async () => {
    const w = await open([line({ created_at: ago(60_000) })])
    h.chat.eraseMessage = vi.fn().mockRejectedValue({ detail: 'the registry of this thread runs an earlier release' })
    await tid(w, 'ost-erase-1').trigger('click')
    await tid(w, 'ost-erase-mistake-1').setValue()
    await tid(w, 'ost-erase-yes-1').trigger('click')
    await settle()
    expect(tid(w, 'ost-erase-ask-1').text()).toContain('the registry of this thread runs an earlier release')
    expect(w.text()).toContain('the word in question')
    await tid(w, 'ost-erase-takeback-1').trigger('click')
    expect(tid(w, 'ost-delask-1').exists()).toBe(true)
    expect(tid(w, 'ost-erase-ask-1').exists()).toBe(false)
  })
  it('reads where an erased line stands on the other registries', async () => {
    const w = await open([gone({ erased: mark })])
    h.chat.messageHistory = vi.fn().mockResolvedValue({ erased: { copies: [
      { registry: 'https://b.example', state: 'taken_back' }, { registry: 'https://c.example', state: 'erased' }] } })
    await tid(w, 'ost-erase-where-1').trigger('click')
    await settle()
    expect(tid(w, 'ost-erase-copies-1').text()).toContain('Taken back at b.example, not erased there.')
    expect(tid(w, 'ost-erase-copies-1').text()).toContain('Erased at c.example.')
  })
})

describe('in a room another registry holds, which takes the author only', () => {
  const room = { kind: 'room', hosting: { here: false }, room: { my_role: 'owner', mode: 'open' } }
  it('offers it on your own line and on no other, also to an administrator who owns the room', async () => {
    h.auth.userRole = 'admin'
    const w = await open([line(), line({ id: 'm2', seq: 2, sender_id: 2 })], room)
    expect(tid(w, 'ost-erase-1').exists()).toBe(true)
    expect(tid(w, 'ost-erase-2').exists()).toBe(false)
  })
  it('control: the same owner and administrator, where this registry holds the room, on both', async () => {
    h.auth.userRole = 'admin'
    const w = await open([line(), line({ id: 'm2', seq: 2, sender_id: 2 })], { ...room, hosting: { here: true } })
    expect(tid(w, 'ost-erase-2').exists()).toBe(true)
  })
})

describe('what else on the page held the words', () => {
  const wait = () => new Promise((done) => setTimeout(done, 400))       // the search waits a moment before it asks
  it('takes an erased line out of the search hits, and keeps the other', async () => {
    const hits = [{ id: 'old1', seq: 1, body: 'alpha secret', sender_name: 'Mira', created_at: ago(9e7) },
      { id: 'old2', seq: 2, body: 'alpha stays', sender_name: 'Mira', created_at: ago(8e7) }]
    h.chat.searchMessages = vi.fn().mockResolvedValue({ results: hits, more: false })
    const w = await open([line({ id: 'm9', seq: 9 })])
    h.chat.searchMessages = vi.fn().mockResolvedValue({ results: hits, more: false })
    await tid(w, 'ost-search-toggle').trigger('click')
    await tid(w, 'ost-search-input').setValue('alpha')
    await wait(); await settle()
    expect(w.findAll('.ost-search-hit')).toHaveLength(2)
    h.stream.onMessageDeleted({ conversation_id: 'room-a', message: { id: 'old1', seq: 1, deleted: true, erased: mark } })
    await settle()
    expect(w.findAll('.ost-search-hit').map((x: any) => x.text()).join(' ')).not.toContain('secret')
    expect(w.findAll('.ost-search-hit')).toHaveLength(1)
  })
  it('forgets an erased mention, so the pill no longer points at it', async () => {
    const row = { id: 'old1', seq: 3, body: '@you secret', mentions: [{ key: 'dev:6' }], sender_ptype: 'developer', sender_id: 2, created_at: ago(9e7) }
    const mentions = vi.fn().mockResolvedValue({ messages: [row] })
    const w = await openWith(mentions)
    expect(tid(w, 'ost-mention-pill').exists()).toBe(true)
    h.stream.onMessageDeleted({ conversation_id: 'room-a', message: { id: 'old1', seq: 3, deleted: true, erased: mark } })
    await settle()
    expect(tid(w, 'ost-mention-pill').exists()).toBe(false)
  })
})

describe('which lines can be erased at all', () => {
  const by = { mine: true, ownAgentLine: false, roomOwner: false, admin: false }
  it.each([
    ['a written line', line(), 'dm', true],
    ['a shared file', line({ kind: 'card', card: { type: 'media' } }), 'room', true],
    ['a receipt card', line({ kind: 'card', card: { type: 'transfer_receipt' } }), 'room', false],
    ['a system line', line({ sender_ptype: 'system', kind: 'system' }), 'room', false],
    ['a line of a support thread', line(), 'support', false],
    ['a line without an id', line({ id: undefined }), 'dm', false],
  ] as const)('%s', (_name, m, kind, offered) => {
    expect(offerErase(m as any, kind, by)).toBe(offered)
  })
})
