import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0689 89-LI: a line that was typed and not sent belongs to the account and the sender it was typed for. Two accounts use one
 * browser here. The harness is PocketOurStateThread.relayHold.test.ts's.
 */
const h = vi.hoisted(() => ({
  chat: {} as Record<string, ReturnType<typeof vi.fn>>,
  route: null as unknown as { params: { id: string }, query: Record<string, string>, path: string },
  auth: null as unknown as { token: string, user: { developer_id: number } | null, agentToken: string, activeAgent: any },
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
vi.mock('@/stores/auth', async () => {
  const { reactive } = await import('vue')
  h.auth = reactive({ token: 'dev6.tok', user: { developer_id: 6 }, agentToken: 'agent.tok', activeAgent: null })
  return { useAuthStore: () => h.auth }
})
vi.mock('@/services/accessToken', () => ({ readAccessToken: () => '' }))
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
  return { usePocketAgent: () => ({ credAgents: ref([{ did: 'did:theprotocol:eu.test:scribe', name: 'Scribe' }]),
    ensureAgentFor: vi.fn().mockResolvedValue(true), noAgentReason: ref(''), sealedLocked: ref(false) }) }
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
const SCRIBE = { did: 'did:theprotocol:eu.test:scribe', name: 'Scribe' }
const OTHER = { did: 'did:theprotocol:eu.test:other', name: 'Other' }
const MIRROR = { registry: 'Sandbox Alpha', here: false, copies: [] as string[], plaintext: true, says: 'x' }
const offline = () => new TypeError('Failed to fetch')          // a send that reached nobody: no status

async function settle(n = 5) { for (let i = 0; i < n; i++) await flushPromises() }
async function open(hosting: any = null) {
  h.chat.getMessages = vi.fn().mockResolvedValue({ messages: [], last_seq: 0, page_bound: 40, kind: 'dm', my_state: 'active',
    my_last_read_seq: 0, counterparty: { kind: 'developer', id: 2, display_name: 'Mira' }, ...(hosting ? { hosting } : {}) })
  h.chat.markRead = vi.fn().mockResolvedValue({})
  const w = mount(PocketOurStateThread, opts)
  await settle()
  return w
}
const box = (w: any) => w.find('[data-testid="ost-input"]')
const typed = (w: any) => (box(w).element as HTMLTextAreaElement).value
async function type(w: any, text: string) { await box(w).setValue(text); await settle(2) }
async function pressSend(w: any) { await w.find('[data-testid="ost-send"]').trigger('click'); await settle() }
const stored = () => Object.keys(localStorage).filter(k => k.startsWith('os_')).sort()
const hint = (w: any) => (w.find('[data-testid="ost-hint"]').exists() ? w.find('[data-testid="ost-hint"]').text() : '')
const posts = () => (h.chat.postMessage?.mock.calls || []).map((c: any[]) => [c[0], c[1], c[2].body])
const lastPost = () => posts()[posts().length - 1]
async function online() { window.dispatchEvent(new Event('online')); await settle() }
function actAs(agent: any) { h.auth.activeAgent = agent }
function signIn(developerId: number) { h.auth.user = { developer_id: developerId }; h.auth.token = `dev${developerId}.tok` }

const mounted: any[] = []
async function opened(hosting?: any) { const w = await open(hosting); mounted.push(w); return w }

beforeEach(() => {
  setActivePinia(createPinia())
  h.chat = {}
  h.route.params.id = 'room-a'
  signIn(6)
  h.auth.activeAgent = null
  localStorage.clear()
  sessionStorage.clear()
})
afterEach(() => { mounted.splice(0).forEach(w => w.unmount()); document.body.innerHTML = '' })

describe('the line in the box', () => {
  it('is kept for its account: whoever signs in next in this browser does not see it, and the first finds it again', async () => {
    let w = await opened()
    await type(w, 'for my eyes')
    w.unmount(); mounted.pop()
    signIn(7)
    w = await opened()
    expect(typed(w)).toBe('')
    await type(w, 'the other one')
    w.unmount(); mounted.pop()
    signIn(6)
    w = await opened()
    expect(typed(w)).toBe('for my eyes')
  })

  it('stays with its thread: going to another thread shows that thread\'s own line', async () => {
    const w = await opened()
    await type(w, 'typed in room a')
    h.route.params.id = 'room-b'
    await settle()
    expect(typed(w)).toBe('')
    await type(w, 'typed in room b')
    h.route.params.id = 'room-a'
    await settle()
    expect(typed(w)).toBe('typed in room a')
  })

  it('an old entry without an account is deleted and not shown', async () => {
    localStorage.setItem('os_draft_room-a', 'whose was this')
    localStorage.setItem('os_outbox', JSON.stringify([{ conversationId: 'room-a', payload: { kind: 'text', body: 'old', client_ref: 'c-old' } }]))
    const w = await opened()
    await online()
    expect(typed(w)).toBe('')
    expect(stored()).toEqual([])
    expect(posts()).toEqual([])
  })

  it('choosing who says it takes the line along', async () => {
    const w = await opened()
    await type(w, 'hello')
    actAs(SCRIBE)
    await settle()
    ;(w.vm as any).chooseSpeaker(SCRIBE.did)
    await settle()
    h.chat.postMessage = vi.fn().mockResolvedValue({})
    await pressSend(w)
    expect(posts()).toEqual([['agent.tok', 'room-a', 'hello']])
  })

  it('typed for an agent, it does not go out as you when the acting agent changes: it says so and offers the choice', async () => {
    actAs(SCRIBE)
    localStorage.setItem('ourchat.speakAs.room-a', SCRIBE.did)
    const w = await opened()
    await type(w, 'as the scribe')
    actAs(OTHER)                                  // chosen on another screen: the box would now speak as you
    await settle()
    h.chat.postMessage = vi.fn().mockResolvedValue({})
    await pressSend(w)
    expect(posts()).toEqual([])
    expect(typed(w)).toBe('as the scribe')
    expect(hint(w)).toContain('This line was typed as Scribe. It would now go out as You.')
    await w.find('[data-testid="ost-hint-send-as"]').trigger('click')
    await settle()
    expect(posts()).toEqual([['dev6.tok', 'room-a', 'as the scribe']])
  })

  it('an untouched kept line follows its sender: it leaves the box with them and is back with them', async () => {
    actAs(SCRIBE)
    localStorage.setItem('ourchat.speakAs.room-a', SCRIBE.did)
    localStorage.setItem(`os_line|dev:6|${SCRIBE.did}|room-a`, 'kept for the scribe')
    const w = await opened()
    expect(typed(w)).toBe('kept for the scribe')
    actAs(OTHER)
    await settle()
    expect(typed(w)).toBe('')
    actAs(SCRIBE)
    await settle()
    expect(typed(w)).toBe('kept for the scribe')
  })
})

describe('a line that waits for the network', () => {
  it('goes out as the sender it was typed for', async () => {
    actAs(SCRIBE)
    localStorage.setItem('ourchat.speakAs.room-a', SCRIBE.did)
    const w = await opened()
    h.chat.postMessage = vi.fn().mockRejectedValueOnce(offline()).mockResolvedValue({})
    await type(w, 'from the scribe')
    await pressSend(w)
    expect(typed(w)).toBe('')
    await online()
    expect(lastPost()).toEqual(['agent.tok', 'room-a', 'from the scribe'])
    expect(localStorage.getItem('os_outbox')).toBeNull()
  })

  it('stays as that sender\'s draft and says so when that sender cannot send it now', async () => {
    actAs(SCRIBE)
    localStorage.setItem('ourchat.speakAs.room-a', SCRIBE.did)
    const w = await opened()
    h.chat.postMessage = vi.fn().mockRejectedValueOnce(offline()).mockResolvedValue({})
    await type(w, 'from the scribe')
    await pressSend(w)
    actAs(OTHER)
    await settle()
    await online()
    expect(h.chat.postMessage).toHaveBeenCalledTimes(1)                       // the offline try alone: nothing went out as anyone else
    expect(localStorage.getItem(`os_line|dev:6|${SCRIBE.did}|room-a`)).toBe('from the scribe')
    expect(localStorage.getItem('os_outbox')).toBeNull()
    expect(hint(w)).toContain('Scribe cannot send it now')
  })

  it('of one account is not sent by the next', async () => {
    let w = await opened()
    h.chat.postMessage = vi.fn().mockRejectedValue(offline())
    await type(w, 'mine, waiting')
    await pressSend(w)
    w.unmount(); mounted.pop()
    signIn(7)
    w = await opened()
    h.chat.postMessage = vi.fn().mockResolvedValue({})
    await online()
    expect(posts()).toEqual([])
    expect(JSON.parse(localStorage.getItem('os_outbox') || '[]')).toHaveLength(1)
  })

  it('goes to the thread it was typed in, also when the person has gone to another meanwhile', async () => {
    const w = await opened()
    let fail: (e: unknown) => void = () => {}
    h.chat.postMessage = vi.fn().mockImplementationOnce(() => new Promise((_ok, no) => { fail = no })).mockResolvedValue({})
    await type(w, 'meant for room a')
    await pressSend(w)
    h.route.params.id = 'room-b'
    await settle()
    await type(w, 'being typed in room b')
    fail(offline())
    await settle()
    expect(typed(w)).toBe('being typed in room b')                            // the end of room a's send clears nothing of room b
    await online()
    expect(lastPost()).toEqual(['dev6.tok', 'room-a', 'meant for room a'])
  })
})

describe('a line the relay limit holds', () => {
  const limit = () => Object.assign(new Error('capped'), { status: 429, detail: 'the thread is capped', retryAfterS: 2 })
  beforeEach(() => vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] }))
  afterEach(() => vi.useRealTimers())
  const later = async (ms: number) => { await vi.advanceTimersByTimeAsync(ms); await settle() }

  it('goes again to its own thread and as its own sender, and shows in that thread only', async () => {
    const w = await opened(MIRROR)
    h.chat.postMessage = vi.fn().mockRejectedValueOnce(limit()).mockResolvedValue({ relayed: true })
    await type(w, 'held for room a')
    await pressSend(w)
    h.route.params.id = 'room-b'
    await settle()
    expect(w.find('[data-testid^="ost-pending-"]').exists()).toBe(false)
    await later(2000)
    expect(lastPost()).toEqual(['dev6.tok', 'room-a', 'held for room a'])
  })

  it('stays as a draft when its sender cannot send it any more, and no longer waits', async () => {
    actAs(SCRIBE)
    localStorage.setItem('ourchat.speakAs.room-a', SCRIBE.did)
    const w = await opened(MIRROR)
    h.chat.postMessage = vi.fn().mockRejectedValueOnce(limit()).mockResolvedValue({ relayed: true })
    await type(w, 'held for the scribe')
    await pressSend(w)
    actAs(OTHER)
    await settle()
    await later(2000)
    expect(h.chat.postMessage).toHaveBeenCalledTimes(1)
    expect(w.find('[data-testid^="ost-pending-"]').exists()).toBe(false)
    expect(localStorage.getItem(`os_line|dev:6|${SCRIBE.did}|room-a`)).toBe('held for the scribe')
    expect(hint(w)).toContain('Scribe cannot send it now')
  })
})
