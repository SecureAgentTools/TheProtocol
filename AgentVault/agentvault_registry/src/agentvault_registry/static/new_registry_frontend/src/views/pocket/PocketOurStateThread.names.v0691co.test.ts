import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0691 91-CO (C4, C5): calling somebody from the writing box, and what Enter does. After "@" and one letter the names of the
 * room, at most six and "all" last; a whole name without its "@" is offered, once, and nothing is ever sent by either. Under
 * a finger Enter makes a line. The harness is PocketOurStateThread.enterWhileSending's.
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

const dev = (id: number, name: string, handle: string | null) => ({ key: `dev:${id}`, ptype: 'developer', developer_id: id, name, handle })
const bot = (slug: string, name: string) => ({ key: `agt:did:theprotocol:test:${slug}`, ptype: 'agent', agent_did: `did:theprotocol:test:${slug}`, name })
const MEMBERS = [dev(6, 'Mira', 'mira'), dev(2, 'Tom Vale', 'tom'), bot('tide-scout', 'Tide Scout'), bot('tally', 'Tally Bot')]

let w: any = null
async function open(kind: 'org' | 'dm' = 'org', room: Record<string, unknown> = {}, members: any[] = MEMBERS) {
  h.chat.getMessages = vi.fn().mockResolvedValue({ messages: [], last_seq: 0, page_bound: 40, kind, my_state: 'active', my_last_read_seq: 0,
    room: kind === 'org' ? { title: 'Harbour crew', org_id: 'o1', my_can_post: true, member_count: members.length, ...room } : null,
    counterparty: kind === 'dm' ? { kind: 'developer', id: 2, display_name: 'Tom Vale' } : null })
  h.chat.roomMembers = vi.fn().mockResolvedValue({ members })
  h.chat.markRead = vi.fn().mockResolvedValue({})
  h.chat.postMessage = vi.fn().mockResolvedValue({ message: { id: 'm1', seq: 1, kind: 'text', body: 'x', sender_ptype: 'developer', sender_id: 6 } })
  w = mount(PocketOurStateThread, opts)
  await settle()
  return w
}
async function settle(n = 6) { for (let i = 0; i < n; i++) await flushPromises() }
const box = () => w.find('[data-testid="ost-input"]')
async function type(text: string) {
  await box().setValue(text)
  await settle(3)
}
async function key(k: string, extra: Record<string, unknown> = {}) {
  await box().trigger('keydown', { key: k, ...extra })
  await settle(3)
}
const names = () => w.findAll('.ost-name .ost-name-n').map((x: any) => x.text())
const sent = () => h.chat.postMessage.mock.calls.length
function finger(yes: boolean) {
  vi.stubGlobal('matchMedia', (q: string) => ({ matches: yes && q === '(hover: none) and (pointer: coarse)', media: q,
    addEventListener: () => {}, removeEventListener: () => {} }))
}

beforeEach(() => {
  setActivePinia(createPinia()); localStorage.clear()
  h.chat = {}; h.auth.activeAgent = null
  finger(false)
})
afterEach(() => { w?.unmount(); w = null; vi.unstubAllGlobals() })

describe('91-CO: the names after @', () => {
  it('lists the room, without you, at most six and "all" last', async () => {
    await open()
    await type('look @')
    expect(w.find('[data-testid="ost-names"]').exists()).toBe(false)
    await type('look @t')
    expect(names()).toEqual(['Tally Bot', 'Tide Scout', 'Tom Vale', 'all'])
    expect(w.find('[data-testid="ost-name-all"]').text()).toContain('everybody who listens here')
    expect(h.chat.roomMembers).toHaveBeenCalledTimes(1)
  })

  it('takes arrows and Enter: the name is written and nothing is sent', async () => {
    await open()
    await type('look @t')
    await key('ArrowDown')
    await key('Enter')
    expect((box().element as HTMLTextAreaElement).value).toBe('look @Tide Scout ')
    expect(sent()).toBe(0)
    expect(w.find('[data-testid="ost-names"]').exists()).toBe(false)
  })

  it('takes a press and Tab, and Escape closes it', async () => {
    await open()
    await type('@to')
    await w.find('[data-testid="ost-name-dev:2"]').trigger('click')
    await settle()
    expect((box().element as HTMLTextAreaElement).value).toBe('@tom ')
    await type('@ta')
    await key('Tab')
    expect((box().element as HTMLTextAreaElement).value).toBe('@Tally Bot ')
    await type('@ti')
    await key('Escape')
    expect(w.find('[data-testid="ost-names"]').exists()).toBe(false)
  })

  it('says "everybody here" to the room\'s owner', async () => {
    await open('org', { can_set_wake: true })
    await type('@al')
    expect(names()).toEqual(['all'])
    expect(w.find('[data-testid="ost-name-all"]').text()).toContain('everybody here')
    expect(w.find('[data-testid="ost-name-all"]').text()).not.toContain('listens')
  })

  it('is not there in a direct thread, which reads no members', async () => {
    await open('dm')
    await type('@t')
    expect(w.find('[data-testid="ost-names"]').exists()).toBe(false)
    expect(h.chat.roomMembers ?? vi.fn()).not.toHaveBeenCalled()
  })
})

describe('91-CO: a name without the @', () => {
  it('offers it, puts the @ on a press, and sends nothing', async () => {
    await open()
    await type('Tide Scout, please look')
    expect(w.find('[data-testid="ost-call"]').text()).toContain('Call Tide Scout?')
    await w.find('[data-testid="ost-call-add"]').trigger('click')
    await settle()
    expect((box().element as HTMLTextAreaElement).value).toBe('@Tide Scout, please look')
    expect(w.find('[data-testid="ost-call"]').exists()).toBe(false)
    expect(sent()).toBe(0)
  })

  it('does not ask again for this text once closed, and does for the next one', async () => {
    await open()
    await type('ask Tom Vale')
    await w.find('[data-testid="ost-call-close"]').trigger('click')
    await type('ask Tom Vale today')
    expect(w.find('[data-testid="ost-call"]').exists()).toBe(false)
    await type('')
    await type('ask Tom Vale')
    expect(w.find('[data-testid="ost-call"]').exists()).toBe(true)
  })

  it('never holds a send back', async () => {
    await open()
    await type('Tide Scout, please look')
    await key('Enter')
    expect(sent()).toBe(1)
    expect(h.chat.postMessage.mock.calls[0]![2].body).toBe('Tide Scout, please look')
  })

  it('stays away in a room of two', async () => {
    await open('org', {}, [dev(6, 'Mira', 'mira'), bot('tide-scout', 'Tide Scout')])
    await type('Tide Scout, please look')
    expect(w.find('[data-testid="ost-call"]').exists()).toBe(false)
  })
})

describe('91-CO: Enter', () => {
  it('with a mouse sends, with Shift makes a line, with Ctrl or Cmd sends', async () => {
    await open()
    await type('one')
    await key('Enter', { shiftKey: true })
    expect(sent()).toBe(0)
    await key('Enter')
    expect(sent()).toBe(1)
    await type('two')
    await key('Enter', { metaKey: true })
    expect(sent()).toBe(2)
    expect(box().attributes('enterkeyhint')).toBeUndefined()
  })

  it('under a finger makes a line: the button sends, and Ctrl or Cmd still does', async () => {
    finger(true)
    await open()
    await type('one')
    const plain = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })
    box().element.dispatchEvent(plain)
    await settle()
    expect(plain.defaultPrevented).toBe(false)
    expect(sent()).toBe(0)
    expect(box().attributes('enterkeyhint')).toBe('enter')
    await key('Enter', { ctrlKey: true })
    expect(sent()).toBe(1)
    await type('two')
    await w.find('[data-testid="ost-send"]').trigger('click')
    await settle()
    expect(sent()).toBe(2)
  })

  it('sends nothing while a word is still being put together', async () => {
    await open()
    await type('にほん')
    await key('Enter', { isComposing: true })
    expect(sent()).toBe(0)
  })

  it('leaves out the Enter with which Safari ends a composed word (isComposing already false, keyCode 229)', async () => {
    await open()
    await type('にほん')
    await key('Enter', { keyCode: 229 })
    expect(sent()).toBe(0)
  })
})

describe('91-CO: a room whose members cannot be read', () => {
  it('is asked once, and again only after thirty seconds', async () => {
    const clock = vi.spyOn(Date, 'now').mockReturnValue(5_000_000)
    await open()
    h.chat.roomMembers = vi.fn().mockRejectedValue(Object.assign(new Error('429'), { status: 429 }))
    for (const text of ['h', 'he', 'hel', 'hell', 'hello', 'hello ', 'hello @t']) await type(text)
    expect(h.chat.roomMembers).toHaveBeenCalledTimes(1)
    clock.mockReturnValue(5_000_000 + 29_000); await type('hello @to')
    expect(h.chat.roomMembers).toHaveBeenCalledTimes(1)
    clock.mockReturnValue(5_000_000 + 31_000); await type('hello @tom')
    expect(h.chat.roomMembers).toHaveBeenCalledTimes(2)
    clock.mockRestore()
  })
})
