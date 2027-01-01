import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0692 92-SP3: the owner's sessions beside the chat, in the thread. The section stands in the side of a room after what
 * waits for a decision, and of a direct message with an agent of one's own; a narrower pane and Pocket get one line under
 * the title that opens them from below; a button writes the line a person would write, in the room when the agent sits
 * there, else in the direct message with it; Look opens that message and one line leads back. Without a report nothing is
 * there. BASE (b251d09e9): no section and no line anywhere.
 */
const h = vi.hoisted(() => ({
  chat: {} as Record<string, ReturnType<typeof vi.fn>>,
  base: '/ourchat',
  presence: vi.fn(),
  push: vi.fn(),
  replace: vi.fn(),
  back: vi.fn(),
  route: null as unknown as { params: { id: string }, query: Record<string, string>, path: string },
  stream: null as null | { onSessionsChanged?: (data: any) => void },
  sessions: { now: '', agents: [] as any[] },
  auth: { token: 'dev-tok', user: { developer_id: 6 } } as any,
}))
vi.mock('@/services/api/chat', () => ({
  chatApi: new Proxy({}, { get: (_t, k: string) => (h.chat[k] ??= vi.fn().mockResolvedValue({})) }),
}))
vi.mock('@/services/api/agentSessions', () => ({ readMySessions: vi.fn(async () => h.sessions) }))
vi.mock('@/services/api/client', () => {
  const c = { get: vi.fn().mockRejectedValue(Object.assign(new Error('404'), { response: { status: 404 } })), post: vi.fn(), put: vi.fn(), delete: vi.fn() }
  return { default: c, apiClient: c }
})
vi.mock('@/services/chat/localCache', () => ({
  getThread: vi.fn().mockResolvedValue(null), putThread: vi.fn().mockResolvedValue(false), dropThread: vi.fn(),
  cacheAvailable: () => false, burnDeviceNote: () => '',
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
vi.mock('@/services/accessToken', () => ({ readAccessToken: () => 'dev-tok' }))
vi.mock('@/composables/useChatStream', () => ({ useChatStream: (o: any) => { h.stream = o } }))
vi.mock('@/composables/useOurChatBase', async () => {
  const { ref } = await import('vue')
  return { useOurChatBase: () => ({ base: ref(h.base) }) }
})
vi.mock('@/services/api/organizationService', () => ({ organizationService: { getOrgPresence: h.presence } }))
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
  h.route = reactive({ params: { id: 'room1' }, query: {}, path: '/ourchat/room1' })
  return {
    useRoute: () => h.route,
    useRouter: () => ({ push: h.push, replace: h.replace, back: h.back }),
  }
})

import PocketOurStateThread from './PocketOurStateThread.vue'
import { SIDE_PANEL_MIN_PX } from '@/services/chat/sidePanel'
import { agent, ago, NOW, role } from '@/services/chat/sessionsFixtures'

const WREN = 'did:theprotocol:wren'
const opts = {
  attachTo: document.body,
  global: {
    stubs: { Icon: true, OurStateIdentity: true, UserAvatar: true, AgentSwitchList: true, OurStateCard: true, TrustLinesRow: true,
      ActingContextNotice: true, PocketSend: true, Teleport: true, teleport: true, StepUpConfirm: true },
  },
}
const counterparty = { ptype: 'agent', agent_did: WREN, name: 'Wren' }
const page = (kind: string, over: Record<string, any> = {}) => ({ messages: [], last_seq: 0, page_bound: 40, kind, my_state: 'active',
  counterparty: kind === 'dm' ? counterparty : null,
  room: kind === 'org' ? { org_id: 'org1', title: 'Harbour guide', mode: 'open', topic: null } : undefined, ...over })
const sits = { members: [{ ptype: 'agent', agent_did: WREN }] }
const reports = (...agents: any[]) => { h.sessions = { now: new Date(NOW).toISOString(), agents } }
const wren = (over = {}) => agent('Wren', [role(over)])

let paneW = 0
const desc = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'clientWidth')
const WIDE = SIDE_PANEL_MIN_PX + 100
const PHONE = 390
const get = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
const rowBtn = (w: any, action: string) => get(w, `cs-${action}-${WREN}/main`)

let wrappers: any[] = []
async function thread(kind: string, width: number, over: Record<string, any> = {}) {
  paneW = width
  h.chat.getMessages = vi.fn().mockResolvedValue(page(kind, over))
  const w = mount(PocketOurStateThread, opts)
  wrappers.push(w)
  await flushPromises()
  return w
}

describe('the sessions beside the chat, in the thread', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(NOW)
    setActivePinia(createPinia())
    h.chat = {}
    h.auth.agentToken = null
    h.auth.activeAgent = null
    h.base = '/ourchat'
    h.route.params.id = 'room1'
    h.route.path = '/ourchat/room1'
    h.route.query = {}
    h.push.mockReset().mockResolvedValue(undefined)
    h.replace.mockReset().mockResolvedValue(undefined)
    h.back.mockReset()
    h.presence.mockReset().mockResolvedValue({ organization_id: 'org1', as_of: '', agents: [], count: 0 })
    reports(wren())
    try { localStorage.clear() } catch { /* no storage */ }
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 404, json: async () => ({}) }))
    Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true,
      get() { return (this as HTMLElement).classList?.contains('ost') ? paneW : 0 } })
  })
  afterEach(() => {
    wrappers.forEach((w) => w.unmount())
    wrappers = []
    vi.useRealTimers()
    vi.unstubAllGlobals()
    if (desc) Object.defineProperty(HTMLElement.prototype, 'clientWidth', desc)
  })

  it('a wide room: the section after what waits for a decision, no line', async () => {
    const w = await thread('org', WIDE)
    const sections = w.findAll('.csp-sec').map((s: any) => s.attributes('data-testid'))
    expect(sections.indexOf('csp-sessions')).toBe(sections.indexOf('csp-approvals') + 1)
    expect(get(w, 'csp-sessions-count').text()).toBe('1 open')
    expect(get(w, 'ost-sessions').text()).toContain('Wren')
    expect(get(w, 'ost-sessions-line').exists()).toBe(false)
  })

  it('without a report there is neither a section nor a line', async () => {
    reports()
    const wide = await thread('org', WIDE)
    expect(get(wide, 'csp-sessions').exists()).toBe(false)
    const phone = await thread('org', PHONE)
    expect(get(phone, 'ost-sessions-line').exists()).toBe(false)
  })

  it('a phone and Pocket: one line under the title; pressed, the sessions come from below and Escape closes them', async () => {
    h.base = '/pocket/ourchat'
    const w = await thread('org', PHONE)
    const lineEl = get(w, 'ost-sessions-line')
    expect(lineEl.text()).toContain('1 at work')
    expect(get(w, 'ost-sessions-sheet').exists()).toBe(false)
    await lineEl.trigger('click')
    await flushPromises()
    expect(get(w, 'ost-sessions-sheet').exists()).toBe(true)
    expect(get(w, 'ost-sessions-sheet').text()).toContain('Wren')
    expect(document.activeElement).toBe(get(w, 'ost-sessions-close').element)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }))
    await flushPromises()
    expect(get(w, 'ost-sessions-sheet').exists()).toBe(false)
  })

  it('a push replaces the row', async () => {
    const w = await thread('org', WIDE)
    h.stream!.onSessionsChanged!({ did: WREN, name: 'Wren', role: role({ state: 'waits', since: ago(60) }, {}, { received: ago(0) }) })
    await flushPromises()
    expect(get(w, `cs-row-${WREN}/main`).attributes('data-state')).toBe('waits')
  })

  it('Close in a room the agent sits in writes "@Wren close" there, as the person', async () => {
    reports(wren({ state: 'idle' }))
    h.chat.roomMembers = vi.fn().mockResolvedValue(sits)
    h.chat.postMessage = vi.fn().mockResolvedValue({})
    const w = await thread('org', WIDE)
    await rowBtn(w, 'close').trigger('click')
    await flushPromises()
    expect(h.chat.postMessage).toHaveBeenCalledTimes(1)
    expect(h.chat.postMessage.mock.calls[0].slice(0, 2)).toEqual(['dev-tok', 'room1'])
    expect(h.chat.postMessage.mock.calls[0][2]).toMatchObject({ kind: 'text', body: '@Wren close' })
    expect(get(w, 'cs-notice').text()).toBe('Sent: @Wren close')
  })

  it('Stop now, after its question, writes "@Wren stop now"; in a room the agent does not sit in, in the direct message with it', async () => {
    reports(wren({ state: 'waits' }))
    h.chat.roomMembers = vi.fn().mockResolvedValue({ members: [] })
    h.chat.createConversation = vi.fn().mockResolvedValue({ conversation_id: 'dm9' })
    h.chat.postMessage = vi.fn().mockResolvedValue({})
    const w = await thread('org', WIDE)
    await rowBtn(w, 'stop').trigger('click')
    expect(h.chat.postMessage).not.toHaveBeenCalled()       // the question stands first
    await get(w, 'cs-ask-yes').trigger('click')
    await flushPromises()
    expect(h.chat.createConversation).toHaveBeenCalledWith('dev-tok', 'dm', { ptype: 'agent', agent_did: WREN })
    expect(h.chat.postMessage.mock.calls[0][1]).toBe('dm9')
    expect(h.chat.postMessage.mock.calls[0][2].body).toBe('@Wren stop now')
    expect(get(w, 'cs-notice').text()).toBe('Sent to your direct message with Wren: @Wren stop now')
    expect(h.push).not.toHaveBeenCalled()
  })

  it('with an agent chosen to speak in the room, the button still writes as the person', async () => {
    reports(wren({ state: 'idle' }))
    h.auth.agentToken = 'agent.tok'
    h.auth.activeAgent = { did: 'did:theprotocol:clerk', name: 'Harbor Clerk' }
    localStorage.setItem('ourchat.speakAs.room1', 'did:theprotocol:clerk')
    h.chat.roomMembers = vi.fn().mockResolvedValue(sits)
    h.chat.postMessage = vi.fn().mockResolvedValue({})
    const w = await thread('org', WIDE)
    expect(get(w, 'ost-input').exists()).toBe(true)
    await w.find('[data-testid="ost-input"]').setValue('on it')
    await w.find('[data-testid="ost-send"]').trigger('click')
    await flushPromises()
    expect(h.chat.postMessage.mock.calls[0][0]).toBe('agent.tok')       // the box does speak as the agent
    await rowBtn(w, 'close').trigger('click')
    await flushPromises()
    expect(h.chat.postMessage.mock.calls[1].slice(0, 2)).toEqual(['dev-tok', 'room1'])
    expect(h.chat.postMessage.mock.calls[1][2].body).toBe('@Wren close')
  })

  it('a refused line is said, and nothing reads as sent', async () => {
    reports(wren({ state: 'idle' }))
    h.chat.roomMembers = vi.fn().mockResolvedValue(sits)
    h.chat.postMessage = vi.fn().mockRejectedValue(Object.assign(new Error('403'), { detail: 'You cannot post here.' }))
    const w = await thread('org', WIDE)
    await rowBtn(w, 'close').trigger('click')
    await flushPromises()
    expect(get(w, 'cs-notice').text()).toBe('You cannot post here.')
    expect(get(w, 'cs-notice').attributes('role')).toBe('alert')
  })

  it('Call writes the name into the composer and posts nothing', async () => {
    reports(wren({ state: 'closed' }))
    h.chat.roomMembers = vi.fn().mockResolvedValue(sits)
    h.chat.postMessage = vi.fn().mockResolvedValue({})
    const w = await thread('org', WIDE)
    await rowBtn(w, 'call').trigger('click')
    await flushPromises()
    expect((get(w, 'ost-input').element as HTMLTextAreaElement).value).toBe('@Wren ')
    expect(h.chat.postMessage).not.toHaveBeenCalled()
  })

  it('Look opens the direct message; there the section stands alone, and one line leads back to the room', async () => {
    reports(wren({ state: 'waits' }))
    h.chat.createConversation = vi.fn().mockResolvedValue({ conversation_id: 'dm9' })
    const w = await thread('org', WIDE)
    h.push.mockImplementation(async (to: string) => {
      h.route.params.id = to.split('/').pop() as string
      h.chat.getMessages = vi.fn().mockResolvedValue(page('dm'))
    })
    await rowBtn(w, 'look').trigger('click')
    await flushPromises()
    expect(h.push).toHaveBeenCalledWith('/ourchat/dm9')
    expect(get(w, 'ost-sessions-back').text()).toBe('Back to Harbour guide')
    expect(w.findAll('.csp-sec').map((s: any) => s.attributes('data-testid'))).toEqual(['csp-sessions'])
    await get(w, 'ost-sessions-back').trigger('click')
    expect(h.push).toHaveBeenLastCalledWith('/ourchat/room1')
  })

  it('a direct message opened any other way has no way back; one with another has no section and no line', async () => {
    h.route.params.id = 'dm9'
    const own = await thread('dm', WIDE)
    expect(get(own, 'ost-sessions-back').exists()).toBe(false)
    expect(get(own, 'csp-sessions').exists()).toBe(true)
    const other = await thread('dm', WIDE, { counterparty: { ptype: 'developer', developer_id: 9, name: 'Mira' } })
    expect(get(other, 'ost-side').exists()).toBe(false)
    expect(get(other, 'ost-sessions-line').exists()).toBe(false)
    const narrow = await thread('dm', PHONE)
    expect(get(narrow, 'ost-sessions-line').exists()).toBe(true)
  })

  /* V0692 92-SP4: opened wide, in the room's place; part of the address, so the browser's way back leaves it. */
  const goes = () => h.push.mockImplementation(async (to: any) => {
    if (typeof to === 'string') {
      h.route.params.id = to.split('/').pop() as string
      h.route.query = {}
      h.chat.getMessages = vi.fn().mockResolvedValue(page('dm'))
    } else h.route.query = { ...to.query }
  })
  const wideRoot = (w: any) => w.get('[data-testid="ost-root"]').classes().includes('ost--wide')

  it('"Open wide" puts the wide view in the room\u2019s place; "Back to the room" goes back the way it came', async () => {
    const w = await thread('org', WIDE)
    goes()
    expect(get(w, 'sw').exists()).toBe(false)
    await get(w, 'csp-sessions-wide').trigger('click')
    await flushPromises()
    expect(h.push).toHaveBeenCalledWith({ query: { sessions: 'wide' } })
    expect(get(w, 'sw').exists()).toBe(true)
    expect(wideRoot(w)).toBe(true)
    expect(get(w, 'ost-messages').exists()).toBe(true)          // the room stays mounted under it
    await get(w, 'sw-back').trigger('click')
    expect(h.back).toHaveBeenCalledTimes(1)
    h.route.query = {}                                           // the browser went back
    await flushPromises()
    expect(get(w, 'sw').exists()).toBe(false)
    expect(wideRoot(w)).toBe(false)
  })

  it('opened by its address, the way back replaces it; Escape is that way back', async () => {
    h.route.query = { sessions: 'wide' }
    const w = await thread('org', WIDE)
    expect(get(w, 'sw').exists()).toBe(true)
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', cancelable: true }))
    await flushPromises()
    expect(h.back).not.toHaveBeenCalled()
    expect(h.replace).toHaveBeenCalledWith({ query: { sessions: undefined } })
  })

  it('without a report the address alone opens nothing', async () => {
    reports()
    h.route.query = { sessions: 'wide' }
    const w = await thread('org', WIDE)
    expect(get(w, 'sw').exists()).toBe(false)
    expect(wideRoot(w)).toBe(false)
  })

  it('Look from the card leaves the wide view first, then opens the direct message', async () => {
    reports(wren({ state: 'waits' }))
    h.chat.createConversation = vi.fn().mockResolvedValue({ conversation_id: 'dm9' })
    h.route.query = { sessions: 'wide' }
    const w = await thread('org', WIDE)
    goes()
    h.replace.mockImplementation(async (to: any) => { h.route.query = { ...to.query } })
    await get(w, 'sw-graph').trigger('click')
    await get(w, 'sg-card').get(`[data-testid="cs-look-${WREN}/main"]`).trigger('click')
    await flushPromises()
    expect(h.replace).toHaveBeenCalledWith({ query: { sessions: undefined } })
    expect(h.push).toHaveBeenCalledWith('/ourchat/dm9')
    expect(get(w, 'sw').exists()).toBe(false)
    try { localStorage.clear() } catch { /* no storage */ }
  })

  it('a phone: the sheet\u2019s "24 hours" opens it, and the sheet is gone', async () => {
    h.base = '/pocket/ourchat'
    const w = await thread('org', PHONE)
    goes()
    await get(w, 'ost-sessions-line').trigger('click')
    await get(w, 'ost-sessions-wide').trigger('click')
    await flushPromises()
    expect(get(w, 'ost-sessions-sheet').exists()).toBe(false)
    expect(get(w, 'sw').classes()).toContain('sw--narrow')
    expect(get(w, 'sw-back').text()).toContain('Sessions')
  })
})
