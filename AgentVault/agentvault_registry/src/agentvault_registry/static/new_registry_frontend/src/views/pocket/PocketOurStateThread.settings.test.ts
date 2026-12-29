import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0652 (ak) (order gwo_8c69cc0fd1f3033a35f47969): the thread's settings, wired. The button names itself; on a wide
 * screen the menu opens under it, on a phone as a sheet; the menu shows the thread's own mute (read with the thread);
 * each row opens its sheet; Escape closes each; the timer has a Cancel and is read only for a room's member; a mute for
 * a while goes to the server with its end. BASE (V0651): a bare dots button and an inline list (no states, no Cancel,
 * Escape closing 9 of the 17 sheets).
 */
const AGENT = { did: 'did:theprotocol:eu.theprotocol.cloud:19c1aa48', name: 'session-tester' }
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
  return { usePocketAgent: () => ({ credAgents: ref([{ did: AGENT.did, name: AGENT.name }]), ensureAgentFor: vi.fn().mockResolvedValue(true),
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
      ActingContextNotice: true, PocketSend: true, Teleport: true, teleport: true, RouterLink: true, 'router-link': true,
      ChatYouSettings: true },
  },
}
const ROOM = { title: 'TheProtocol Sessions', topic: 'the sessions coordinate here', mode: 'open', my_is_operator: true,
  my_org_role: 'owner', assistant_present: false, member_count: 6, genesis: { stated: 'One point per message.' } }
const thread = (over: Record<string, any> = {}) => ({ messages: [], last_seq: 0, page_bound: 40, kind: 'org', my_state: 'active',
  my_last_read_seq: 0, counterparty: null, room: ROOM, hosting: { registry: 'EU', copies: [] }, retention_hours: null,
  muted: false, muted_until: null, ...over })
function wide(on: boolean) {
  window.matchMedia = vi.fn().mockReturnValue({ matches: on, addEventListener: () => {}, removeEventListener: () => {} }) as any
}
async function open(over: Record<string, any> = {}) {
  h.chat.getMessages = vi.fn().mockResolvedValue(thread(over))
  h.chat.markRead = vi.fn().mockResolvedValue({})
  const w = mount(PocketOurStateThread, { ...opts, attachTo: document.body })
  for (let i = 0; i < 4; i++) await flushPromises()
  return w
}
const esc = () => window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))

describe('the thread\'s settings', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.chat = {}
    h.route.params.id = 'room-a'
    h.auth.user = { developer_id: 6, name: 'maintainer' } as any
    localStorage.clear()
  })
  afterEach(() => { document.body.innerHTML = '' })

  it('the button names itself and opens a menu under it on a wide screen', async () => {
    wide(true)
    const w = await open()
    const btn = w.find('[data-testid="ost-menu"]')
    expect(btn.text()).toContain('Settings')
    expect(btn.attributes('aria-expanded')).toBe('false')
    await btn.trigger('click')
    expect(btn.attributes('aria-expanded')).toBe('true')
    expect(w.find('[data-testid="ost-menu-sheet"]').attributes('data-surface')).toBe('popover')
    expect(w.find('[data-testid="ost-room-members"]').text()).toContain('6')
  })

  it('on a phone it is a sheet', async () => {
    wide(false)
    const w = await open()
    await w.find('[data-testid="ost-menu"]').trigger('click')
    expect(w.find('[data-testid="ost-menu-sheet"]').attributes('data-surface')).toBe('sheet')
  })

  it('shows the thread\'s own mute, read with the thread', async () => {
    wide(true)
    const w = await open({ muted: true, muted_until: new Date(Date.now() + 3600e3).toISOString() })
    await w.find('[data-testid="ost-menu"]').trigger('click')
    expect(w.find('[data-testid="csm-notify-val"]').text()).toMatch(/^Only asks for me · until /)
  })

  it('a mute for a while goes to the server with its end', async () => {
    wide(true)
    const w = await open()
    h.chat.mute = vi.fn().mockResolvedValue({ muted: true, muted_until: '2099-01-01T08:00:00+00:00' })
    await w.find('[data-testid="ost-menu"]').trigger('click')
    await w.find('[data-testid="ost-notify"]').trigger('click')
    await w.find('[data-testid="cns-level-muted"]').trigger('click')
    await w.find('[data-testid="cns-for-1h"]').trigger('click')
    await w.find('[data-testid="cns-done"]').trigger('click')
    await flushPromises()
    const [tok, conv, muted, until] = h.chat.mute.mock.calls[0]
    expect([tok, conv, muted]).toEqual(['dev.tok', 'room-a', true])
    expect(Math.abs(Date.parse(until) - (Date.now() + 3600e3))).toBeLessThan(60e3)
    expect(w.find('[data-testid="ost-notify-sheet"]').exists()).toBe(false)
  })

  it.each([
    ['ost-notify', 'ost-notify-sheet'],
    ['ost-timer-open', 'ost-timer-sheet'],
    ['ost-burn', 'ost-burn-confirm'],
    ['ost-leave', 'ost-leave-confirm'],
    ['ost-room-settings', 'ost-room-dialog'],
    ['ost-you-settings', 'chat-you-panel'],
  ])('%s opens %s, and Escape closes it', async (row, sheet) => {
    wide(true)
    h.chat.reviewState = vi.fn().mockResolvedValue({ grants: [] })
    const w = await open()
    await w.find('[data-testid="ost-menu"]').trigger('click')
    await w.find(`[data-testid="${row}"]`).trigger('click')
    await flushPromises()
    expect(w.find(`[data-testid="${sheet}"]`).exists()).toBe(true)
    expect(w.find('[data-testid="ost-menu-sheet"]').exists()).toBe(false)
    esc()
    await flushPromises()
    expect(w.find(`[data-testid="${sheet}"]`).exists()).toBe(false)
  })

  it('the timer has a Cancel, and is read only for a room\'s member', async () => {
    wide(true)
    const w = await open({ room: { ...ROOM, my_is_operator: false, my_org_role: 'member' } })
    await w.find('[data-testid="ost-menu"]').trigger('click')
    await w.find('[data-testid="ost-timer-open"]').trigger('click')
    expect(w.find('[data-testid="ost-timer-readonly"]').exists()).toBe(true)
    expect(w.find('[data-testid="ost-timer-24"]').attributes('disabled')).toBeDefined()
    await w.find('[data-testid="ost-timer-cancel"]').trigger('click')
    expect(w.find('[data-testid="ost-timer-sheet"]').exists()).toBe(false)
  })

  it('a support thread offers no block, no timer and no leave', async () => {
    wide(true)
    h.chat.supportTicket = vi.fn().mockResolvedValue({ ticket_id: 1, status: 'open', subject: 'x' })
    const w = await open({ kind: 'support', room: null })
    await w.find('[data-testid="ost-menu"]').trigger('click')
    for (const absent of ['ost-block', 'ost-timer-open', 'ost-leave', 'ost-away-here']) {
      expect(w.find(`[data-testid="${absent}"]`).exists()).toBe(false)
    }
    expect(w.find('[data-testid="ost-burn"]').exists()).toBe(true)
  })
})

describe('the phone\'s back gesture closes the sheet, not the thread', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.chat = {}
    h.route.params.id = 'room-a'
    h.route.query = {}
    localStorage.clear()
  })
  afterEach(() => { document.body.innerHTML = '' })

  it('the open sheet is one history entry; back (the entry gone) closes it', async () => {
    wide(false)
    const w = await open()
    await w.find('[data-testid="ost-menu"]').trigger('click')
    expect(w.find('[data-testid="ost-menu-sheet"]').exists()).toBe(true)
    h.route.query = { settings: '1' }            // what the router's push did
    await flushPromises()
    h.route.query = {}                           // the back gesture
    await flushPromises()
    expect(w.find('[data-testid="ost-menu-sheet"]').exists()).toBe(false)
  })
})

describe('back closes the top settings sheet, not the thread (session-lead, seq 406)', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.chat = {}
    h.route.params.id = 'room-a'
    h.route.query = {}
    localStorage.clear()
  })
  afterEach(() => { document.body.innerHTML = '' })

  it('the entry holds while the sheet a row opened is open; back closes that sheet', async () => {
    wide(false)
    const w = await open()
    await w.find('[data-testid="ost-menu"]').trigger('click')
    h.route.query = { settings: '1' }            // the router's push
    await flushPromises()
    await w.find('[data-testid="ost-notify"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="ost-notify-sheet"]').exists()).toBe(true)
    expect(h.route.query).toEqual({ settings: '1' })      // the menu closed, the layer did not: the entry stays
    h.route.query = {}                           // the back gesture
    await flushPromises()
    expect(w.find('[data-testid="ost-notify-sheet"]').exists()).toBe(false)
    expect(w.find('[data-testid="ost-root"]').exists()).toBe(true)
  })
})

describe('the files of this thread (V0690 90-CT)', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.chat = {}
    h.route.params.id = 'room-a'
    h.route.query = {}
    localStorage.clear()
  })
  afterEach(() => { document.body.innerHTML = '' })

  it('the menu row opens the list of this thread; Escape closes it', async () => {
    wide(true)
    const w = await open()
    h.chat.threadFiles = vi.fn().mockResolvedValue({ files: [{ attachment_id: 'a1', name: 'notes.txt', mime: 'text/plain',
      bytes: 10, seq: 3, message_id: 'm3', created_at: '2026-12-20T10:00:00+00:00', sender_name: 'Kestrel' }], next_before: null })
    await w.find('[data-testid="ost-menu"]').trigger('click')
    await w.find('[data-testid="ost-files"]').trigger('click')
    await flushPromises()
    expect(h.chat.threadFiles).toHaveBeenCalledWith('dev.tok', 'room-a', undefined)
    expect(w.find('[data-testid="ost-files"]').exists()).toBe(false)             // the menu closed
    expect(w.find('[data-testid="ost-files-sheet"] [data-testid="cfs-file"]').text()).toContain('notes.txt')
    esc()
    await flushPromises()
    expect(w.find('[data-testid="cfs-file"]').exists()).toBe(false)
  })

  it('on a phone, back closes the list and keeps the thread', async () => {
    wide(false)
    const w = await open()
    await w.find('[data-testid="ost-menu"]').trigger('click')
    h.route.query = { settings: '1' }            // the router's push
    await flushPromises()
    await w.find('[data-testid="ost-files"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="cfs-close"]').exists()).toBe(true)
    h.route.query = {}                           // the back gesture
    await flushPromises()
    expect(w.find('[data-testid="cfs-close"]').exists()).toBe(false)
    expect(w.find('[data-testid="ost-root"]').exists()).toBe(true)
  })
})

describe('pictures in a support thread (V0690 90-CT)', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.chat = {}
    h.route.params.id = 'room-a'
    h.route.query = {}
    localStorage.clear()
    URL.createObjectURL = vi.fn(() => 'blob:x') as any; URL.revokeObjectURL = vi.fn() as any
  })
  afterEach(() => { document.body.innerHTML = '' })

  const support = async () => {
    wide(true)
    h.chat.supportState = vi.fn().mockResolvedValue({ ticket: { id: 1, status: 'open', subject: 'Help' } })
    h.chat.supportReply = vi.fn().mockResolvedValue({ status: 'open' })
    return open({ kind: 'support', room: null, counterparty: null })
  }
  async function pick(w: Awaited<ReturnType<typeof open>>, files: File[]) {
    const input = w.find('[data-testid="ost-file"]')
    Object.defineProperty(input.element, 'files', { value: files, configurable: true })
    await input.trigger('change')
  }
  const png = new File([new Uint8Array([1, 2, 3])], 'shot.png', { type: 'image/png' })

  it('offers pictures only, and says why it left a file out', async () => {
    const w = await support()
    expect(w.find('[data-testid="ost-attach"]').attributes('aria-label')).toBe('Attach a picture')
    expect(w.find('[data-testid="ost-file"]').attributes('accept')).toContain('image/png')
    expect(w.find('[data-testid="ost-file"]').attributes('accept')).not.toContain('pdf')
    await pick(w, [new File(['x'], 'notes.txt', { type: 'text/plain' })])
    expect(w.find('[data-testid="ost-staged"]').text()).toContain('a support thread takes pictures only')
    expect(w.findAll('[data-testid^="ost-staged-"]')).toHaveLength(0)
  })

  it('Send uploads the picture, then ONE reply carries it through the ticket', async () => {
    const w = await support()
    h.chat.uploadAttachment = vi.fn().mockResolvedValue({ attachment_id: 'att-1' })
    await pick(w, [png])
    await w.find('[data-testid="ost-input"]').setValue('see here')
    await w.find('[data-testid="ost-send"]').trigger('click')
    await flushPromises()
    expect(h.chat.uploadAttachment).toHaveBeenCalledTimes(1)
    expect(h.chat.supportReply.mock.calls).toEqual([['dev.tok', 'room-a', 'see here', ['att-1']]])
    expect(h.chat.postMessage).toBeUndefined()
    expect(w.find('[data-testid="ost-staged"]').exists()).toBe(false)
  })

  it('a picture can go alone, and a refused send keeps it', async () => {
    const w = await support()
    h.chat.uploadAttachment = vi.fn().mockResolvedValue({ attachment_id: 'att-1' })
    h.chat.supportReply = vi.fn().mockRejectedValue(Object.assign(new Error('no'), { status: 409, detail: 'the ticket is gone' }))
    await pick(w, [png])
    await w.find('[data-testid="ost-send"]').trigger('click')
    await flushPromises()
    expect(h.chat.supportReply.mock.calls[0]![2]).toBe('')
    expect(w.find('[data-testid="ost-staged"]').text()).toContain('shot.png')
    expect(w.find('[data-testid="ost-hint"]').text()).toContain('the ticket is gone')
  })
})
