import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * 91-CO: where the room's status board stands. It took a box of its own above the history (about 66 px on a phone, folded).
 * Now it takes no height: outside the side panel it is one entry in the hosting line, which opens a sheet on a phone and a panel
 * over the thread on a desk, and neither stays open by itself. The side panel folds to an edge, and then the entry is back in the
 * line. The heights are measured in a browser: a test DOM lays nothing out.
 */
const h = vi.hoisted(() => ({
  chat: {} as Record<string, ReturnType<typeof vi.fn>>,
  base: '/ourchat',
  presence: vi.fn(),
  push: vi.fn(),
  route: null as unknown as { params: { id: string }, query: Record<string, string>, path: string },
}))
vi.mock('@/services/api/chat', () => ({
  chatApi: new Proxy({}, { get: (_t, k: string) => (h.chat[k] ??= vi.fn().mockResolvedValue({})) }),
}))
vi.mock('@/services/api/client', () => {
  const c = { get: vi.fn().mockRejectedValue(Object.assign(new Error('404'), { response: { status: 404 } })), post: vi.fn(), put: vi.fn(), delete: vi.fn() }
  return { default: c, apiClient: c }
})
vi.mock('@/services/chat/localCache', () => ({
  getThread: vi.fn().mockResolvedValue(null), putThread: vi.fn().mockResolvedValue(false), dropThread: vi.fn(),
  cacheAvailable: () => false, burnDeviceNote: () => '',
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ token: 'dev-tok', user: { developer_id: 6 }, agentToken: null }) }))
vi.mock('@/services/accessToken', () => ({ readAccessToken: () => 'dev-tok' }))
vi.mock('@/composables/useChatStream', () => ({ useChatStream: () => {} }))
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
    useRouter: () => ({ push: h.push, replace: vi.fn().mockResolvedValue(undefined) }),
  }
})

import PocketOurStateThread from './PocketOurStateThread.vue'
import { SIDE_PANEL_MIN_PX } from '@/services/chat/sidePanel'
import { OURCHAT_LIST_FOLD } from '@/services/chat/listFold'

const stubs = { Icon: true, OurStateIdentity: true, UserAvatar: true, AgentSwitchList: true, OurStateCard: true, TrustLinesRow: true,
  ActingContextNotice: true, PocketSend: true, Teleport: true, teleport: true, StepUpConfirm: true }
const BOARD = { text: '**Release:** V0691 is being built\n- open: the page', rev: 3, updated_at: '2026-12-28T15:00:00Z',
  updated_by: { ptype: 'developer', id: '6', name: 'maintainer' }, can_edit: false }
const room = (board: Record<string, unknown>) => ({ messages: [{ id: 'm1', seq: 1, kind: 'text', body: 'hello', sender_ptype: 'developer',
  sender_id: '7', sender_name: 'Mira', created_at: '2026-12-28T15:00:00Z' }], last_seq: 1, page_bound: 40, kind: 'org', my_state: 'active',
  counterparty: null, room: { org_id: 'org1', title: 'TheProtocol Sessions', mode: 'open', topic: null, board } })

/* the test DOM lays nothing out: the thread pane reports the width a test gives it */
let paneW = 0
const desc = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'clientWidth')
class FakeResizeObserver { observe() {} unobserve() {} disconnect() {} }
const open = async (width: number, board: Record<string, unknown>) => {
  paneW = width
  h.chat.getMessages = vi.fn().mockResolvedValue(room(board))
  const w = mount(PocketOurStateThread, { global: { stubs }, attachTo: document.body })
  await flushPromises()
  return w
}
const shown = (el: Element) => (el as HTMLElement).style.display !== 'none'

const hostRow = (w: any) => w.get('[data-testid="ost-hosting"]').element.parentElement as HTMLElement
const press = (el: Element) => el.dispatchEvent(new Event('pointerdown', { bubbles: true }))
const escape = () => document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))

describe('91-CO: the status board takes no row of its own', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.chat = {}
    h.base = '/ourchat'
    h.route.params.id = 'room1'
    h.route.path = '/ourchat/room1'
    h.route.query = {}
    h.presence.mockReset().mockResolvedValue({ organization_id: 'org1', as_of: '', agents: [], count: 0 })
    try { localStorage.clear() } catch { /* no storage */ }
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 404, json: async () => ({}) }))
    vi.stubGlobal('ResizeObserver', FakeResizeObserver)
    Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true,
      get() { return (this as HTMLElement).classList?.contains('ost') ? paneW : 0 } })
  })
  afterEach(() => {
    document.body.innerHTML = ''
    vi.unstubAllGlobals()
    if (desc) Object.defineProperty(HTMLElement.prototype, 'clientWidth', desc)
  })

  it('a phone: the entry ends the "Hosting and privacy" line, and pressing it opens a sheet', async () => {
    const w = await open(390, BOARD)
    const row = w.get('[data-testid="chrome-fold-row"]')
    const entry = row.get('[data-testid="ost-board-open"]')
    expect(entry.text()).toBe('Status board')
    expect(entry.attributes('aria-label')).toBe('Status board: Release: V0691 is being built')
    expect(row.get('[data-testid="chrome-fold-toggle"]').text()).toBe('Hosting and privacy')
    expect(w.findAll('[data-testid="ost-board"]')).toHaveLength(1)                 // no box further down
    const host = w.get('[data-testid="ost-board-host"]')
    expect(shown(host.element)).toBe(false)
    await entry.trigger('click')
    expect(shown(host.element)).toBe(true)
    expect(host.classes()).toContain('ost-sheet-veil')
    expect(host.get('[role="dialog"]').text()).toContain('open: the page')
    await host.get('[data-testid="ost-board-close"]').trigger('click')
    expect(shown(host.element)).toBe(false)
    w.unmount()
  })

  it('a phone: the hosting text is behind its own words, and opening it leaves the board closed', async () => {
    const w = await open(390, BOARD)
    const toggle = w.get('[data-testid="chrome-fold-toggle"]')
    const body = w.get('[data-testid="chrome-fold-body"]')
    expect(toggle.attributes('aria-expanded')).toBe('false')
    expect(shown(body.element)).toBe(false)
    await toggle.trigger('click')
    expect(shown(body.element)).toBe(true)
    expect(body.find('[data-testid="ost-hosting"]').exists()).toBe(true)
    expect(shown(w.get('[data-testid="ost-board-host"]').element)).toBe(false)
    w.unmount()
  })

  it('an empty board gets an entry only for who may write on it', async () => {
    const member = await open(390, { ...BOARD, text: '', rev: 0, updated_by: null })
    expect(member.find('[data-testid="ost-board"]').exists()).toBe(false)
    expect(member.get('[data-testid="chrome-fold"]').element.tagName).toBe('DETAILS')
    member.unmount()
    const editor = await open(700, { ...BOARD, text: '', rev: 0, updated_by: null, can_edit: true })
    expect(editor.get('[data-testid="ost-board-open"]').text()).toBe('Status board')
    editor.unmount()
  })

  it('a desk without the side panel: the entry ends the hosting line; its panel closes on Escape, a press outside and the entry', async () => {
    const w = await open(700, BOARD)
    const entry = w.get('[data-testid="ost-board-open"]')
    expect(entry.text()).toBe('Status board')
    expect(hostRow(w).contains(entry.element)).toBe(true)
    expect(w.findAll('[data-testid="ost-board"]')).toHaveLength(1)
    const host = w.get('[data-testid="ost-board-host"]')
    expect(shown(host.element)).toBe(false)
    expect(host.classes()).toContain('cbd-pop')
    await entry.trigger('click')
    expect(shown(host.element)).toBe(true)
    press(host.get('[data-testid="ost-board-text"]').element)                      // a press inside keeps it
    await flushPromises()
    expect(shown(host.element)).toBe(true)
    press(w.get('[data-testid="ost-messages"]').element)
    await flushPromises()
    expect(shown(host.element)).toBe(false)
    await entry.trigger('click')
    escape()
    await flushPromises()
    expect(shown(host.element)).toBe(false)
    expect(document.activeElement).toBe(entry.element)
    await entry.trigger('click')
    await entry.trigger('click')
    expect(shown(host.element)).toBe(false)
    w.unmount()
  })

  it('it never stays open by itself: another room and the next visit start closed', async () => {
    const w = await open(700, BOARD)
    await w.get('[data-testid="ost-board-open"]').trigger('click')
    h.route.params.id = 'room2'
    await flushPromises()
    const after = w.find('[data-testid="ost-board-host"]')
    expect(after.exists() && shown(after.element)).toBe(false)
    w.unmount()
    h.route.params.id = 'room1'
    const again = await open(700, BOARD)
    expect(shown(again.get('[data-testid="ost-board-host"]').element)).toBe(false)
    again.unmount()
  })

  it('the side panel holds the board; folded to its edge the entry is back in the line, and an icon opens its section', async () => {
    const w = await open(SIDE_PANEL_MIN_PX + 200, BOARD)
    expect(w.find('[data-testid="ost-board-open"]').exists()).toBe(false)
    expect(w.find('[data-testid="ost-side"]').attributes('data-folded')).toBeUndefined()   // open until the person folds it
    await w.get('[data-testid="csp-fold"]').trigger('click')
    await flushPromises()
    expect(w.get('[data-testid="ost-side"]').attributes('data-folded')).toBe('1')
    expect(w.find('[data-testid="csp-board"]').exists()).toBe(false)
    expect(w.get('[data-testid="csp-edge-board"]').attributes('aria-label')).toBe('Status board')
    expect(document.activeElement).toBe(w.get('[data-testid="csp-unfold"]').element)
    expect(hostRow(w).contains(w.get('[data-testid="ost-board-open"]').element)).toBe(true)
    w.unmount()

    const again = await open(SIDE_PANEL_MIN_PX + 200, BOARD)                        // kept on this device
    expect(again.get('[data-testid="ost-side"]').attributes('data-folded')).toBe('1')
    await again.get('[data-testid="csp-edge-board"]').trigger('click')
    await flushPromises()
    expect(again.get('[data-testid="ost-side"]').attributes('data-folded')).toBeUndefined()
    expect(again.get('[data-testid="csp-board"]').attributes('data-open')).toBe('1')
    expect(again.find('[data-testid="ost-board-open"]').exists()).toBe(false)
    expect(again.findAll('[data-testid="ost-board"]')).toHaveLength(1)
    expect(document.activeElement).toBe(again.get('[data-testid="csp-board-toggle"]').element)
    again.unmount()
  })
})
