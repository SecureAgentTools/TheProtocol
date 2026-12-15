/**
 * V0685 85-PM (design 84-PM sections 5 and 6): the shell's tab bar is the person's choice, the header holds ONE Assistant button, and the
 * bell, the clipboard and the microphone are gone from it (Needs you is a tab; the microphone is inside the Assistant). BASE (V0684 cut):
 * six fixed tabs, a clipboard, a bell and a microphone in the header.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, shallowMount } from '@vue/test-utils'
import { computed, reactive, ref } from 'vue'

const h = vi.hoisted(() => ({ route: null as any, get: vi.fn(), put: vi.fn(), unread: { n: 0 }, desk: null as any }))
vi.mock('vue-router', () => ({
  useRoute: () => h.route,
  useRouter: () => ({ push: vi.fn(async () => {}), replace: vi.fn(async () => {}) }),
}))
vi.mock('@/composables/usePocketLock', () => ({
  usePocketLock: () => ({ arm() {}, locked: ref(false), busy: ref(false), unlock: async () => true }),
  maybeUnsealDeviceKeyVault: async () => {},
}))
vi.mock('@/composables/useAlive', () => ({ useAlive: () => () => true }))
vi.mock('@/composables/usePocketAgent', () => ({ usePocketAgent: () => ({ restoreActing: async () => {}, credAgents: computed(() => []) }) }))
vi.mock('@/stores/notifications', () => ({
  useNotificationStore: () => ({ fetchUnread: async () => {}, get unreadCount() { return h.unread.n }, items: [] }),
}))
vi.mock('@/composables/useLedgerStream', () => ({ useLedgerStream: () => ({ setMineDids() {} }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => reactive({ showQuickAgentModal: false, openQuickAgentModal() {} }) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAuthenticated: true, activeAgent: null }) }))
vi.mock('@/views/Tutorials/guided/tourStore', () => ({ useGuidedTourStore: () => ({ isActive: false, start() {} }) }))
vi.mock('@/services/api/client', () => ({
  default: { get: (...a: unknown[]) => h.get(...a), put: (...a: unknown[]) => h.put(...a) },
  apiClient: { get: (...a: unknown[]) => h.get(...a), put: (...a: unknown[]) => h.put(...a) },
}))
vi.mock('@/services/auth', () => ({ authService: { isAuthenticated: () => true } }))
vi.mock('@/composables/useRegistryConfig', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>()
  const { ref } = await import('vue')
  h.desk = ref(false)
  return { ...actual, useRegistryConfig: () => ({ cockpitDeskEnabled: h.desk }) }
})

import PocketShell from './PocketShell.vue'
import BridgeAttention from '@/components/bridge/BridgeAttention.vue'
import { _resetPocketMenu } from '@/composables/usePocketMenu'

const nav = navigator as any
function at(name: string, path: string) { h.route = reactive({ name, path, fullPath: path, query: {} }) }

beforeEach(() => {
  localStorage.clear(); _resetPocketMenu()
  localStorage.setItem('pk_tour_done', '1'); localStorage.setItem('pk_menu_intro_v1', '1')
  h.get.mockReset().mockResolvedValue({ data: { value: null } })
  h.put.mockReset().mockResolvedValue({ data: {} })
  h.unread.n = 0
  h.desk.value = false
  at('pocket-home', '/pocket/home')
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, status: 503, json: async () => ({}) })))
  nav.setAppBadge = vi.fn(async () => {}); nav.clearAppBadge = vi.fn(async () => {})
})
afterEach(() => { vi.unstubAllGlobals(); delete nav.setAppBadge; delete nav.clearAppBadge })

async function shell() {
  const w = shallowMount(PocketShell, { global: { stubs: { RouterView: true, 'router-view': true, RouterLink: { props: ['to'], template: '<a :href="to"><slot /></a>' }, 'router-link': { props: ['to'], template: '<a :href="to"><slot /></a>' } } } })
  for (let i = 0; i < 4; i++) await flushPromises()
  return w
}
const tabs = (w: Awaited<ReturnType<typeof shell>>) => w.findAll('.pk-bar [data-testid^="pk-tab-"]')

describe('the tab bar is the person\'s choice', () => {
  it('Basic: Home, Needs you, Chat, Menu, in that order, each a link to its page', async () => {
    const w = await shell()
    expect(tabs(w).map((t) => t.attributes('data-testid'))).toEqual(['pk-tab-home', 'pk-tab-needs', 'pk-tab-chat', 'pk-tab-menu'])
    expect(tabs(w).map((t) => t.text())).toEqual(['Home', 'Needs you', 'Chat', 'Menu'])
    expect(tabs(w).map((t) => t.attributes('href'))).toEqual(['/pocket/home', '/pocket/needs-you', '/pocket/ourchat', '/pocket/menu'])
  })

  it('a saved choice puts its two places between Needs you and Menu, in its order', async () => {
    localStorage.setItem('tp_pref_pocket.menu', JSON.stringify({ v: 1, places: ['market', 'chat'] }))
    h.get.mockResolvedValue({ data: { value: { v: 1, places: ['market', 'chat'] } } })
    const w = await shell()
    expect(tabs(w).map((t) => t.text())).toEqual(['Home', 'Needs you', 'Market', 'Chat', 'Menu'])
  })

  it('fewer is fine: no place at all is three tabs', async () => {
    h.get.mockResolvedValue({ data: { value: { v: 1, places: [null, null] } } })
    const w = await shell()
    expect(tabs(w).map((t) => t.text())).toEqual(['Home', 'Needs you', 'Menu'])
  })

  it('the old six-tab bar is gone: no Trade, Payments, Agents or More tab in Basic', async () => {
    const w = await shell()
    const labels = tabs(w).map((t) => t.text()).join('|')
    for (const gone of ['Trade', 'Payments', 'Agents', 'More', 'OurChat']) expect(labels).not.toContain(gone)
  })
})

describe('the header', () => {
  it('holds one Assistant button, a link to the Assistant, and no bell, clipboard or microphone', async () => {
    const w = await shell()
    const btn = w.find('[data-testid="pk-assistant-btn"]')
    expect(btn.exists()).toBe(true)
    expect(btn.attributes('href')).toBe('/pocket/assistant')
    expect(w.findAll('.pk-top-right a, .pk-top-right button').length).toBe(1)
    expect(w.find('.pk-bell').exists()).toBe(false)
    expect(w.find('[data-tour="pk-bell"]').exists()).toBe(false)
    expect(w.find('[data-testid="pk-mic"]').exists()).toBe(false)
    expect(w.find('.pk-mic').exists()).toBe(false)
  })
})

describe('the Needs you tab counts decisions; a notice is a dot', () => {
  it('a count of decisions is the number on the tab, and 9+ past nine', async () => {
    const w = await shell()
    const attention = w.findComponent(BridgeAttention)
    attention.vm.$emit('count', 3)
    await flushPromises()
    expect(w.find('[data-testid="pk-attn-badge"]').text()).toBe('3')
    attention.vm.$emit('count', 12)
    await flushPromises()
    expect(w.find('[data-testid="pk-attn-badge"]').text()).toBe('9+')
  })

  it('the hidden queue counts decisions only (a notice never raises the number)', async () => {
    const w = await shell()
    expect(w.findComponent(BridgeAttention).props('decisionsOnly')).toBe(true)
  })

  it('an unread notice with no decision waiting is a dot, never a number', async () => {
    h.unread.n = 4
    const w = await shell()
    expect(w.find('[data-testid="pk-attn-badge"]').exists()).toBe(false)
    expect(w.find('[data-testid="pk-notice-dot"]').exists()).toBe(true)
  })

  it('nothing waiting is a plain tab', async () => {
    const w = await shell()
    expect(w.find('[data-testid="pk-attn-badge"]').exists()).toBe(false)
    expect(w.find('[data-testid="pk-notice-dot"]').exists()).toBe(false)
  })

  it('the app icon follows the decisions count', async () => {
    const w = await shell()
    w.findComponent(BridgeAttention).vm.$emit('count', 2)
    await flushPromises()
    expect(nav.setAppBadge).toHaveBeenLastCalledWith(2)
  })
})

describe('which tab is lit', () => {
  const lit = (w: Awaited<ReturnType<typeof shell>>) => tabs(w).filter((t) => t.classes().includes('active')).map((t) => t.attributes('data-testid'))

  it.each([
    ['pocket-home', '/pocket/home', ['pk-tab-home']],
    ['pocket-activity', '/pocket/activity', ['pk-tab-home']],
    ['pocket-needs-you', '/pocket/needs-you', ['pk-tab-needs']],
    ['pocket-approvals-tab', '/pocket/approvals', ['pk-tab-needs']],
    ['pocket-ourchat', '/pocket/ourchat', ['pk-tab-chat']],
    ['pocket-ourchat-thread', '/pocket/ourchat/c1', ['pk-tab-chat']],
    ['pocket-menu', '/pocket/menu', ['pk-tab-menu']],
    ['pocket-settings', '/pocket/settings', ['pk-tab-menu']],
    ['pocket-customize', '/pocket/customize', ['pk-tab-menu']],
    // a place that is not on the bar is reached through the Menu, so Menu is lit
    ['pocket-trade', '/pocket/trade', ['pk-tab-menu']],
    ['pocket-orgs', '/pocket/orgs', ['pk-tab-menu']],
    // the Assistant and a sign-in approval belong to no tab
    ['pocket-assistant', '/pocket/assistant', []],
    ['pocket-approve-login', '/pocket/approve-login', []],
  ])('%s lights %j', async (name, path, expected) => {
    at(name, path)
    const w = await shell()
    expect(lit(w)).toEqual(expected)
  })

  it('a place on the bar is lit on its own page, and Menu is not', async () => {
    localStorage.setItem('tp_pref_pocket.menu', JSON.stringify({ v: 1, places: ['market', 'chat'] }))
    h.get.mockResolvedValue({ data: { value: { v: 1, places: ['market', 'chat'] } } })
    at('pocket-trade', '/pocket/trade')
    const w = await shell()
    expect(lit(w)).toEqual(['pk-tab-market'])
  })
})

describe('the note after the update, said once', () => {
  it('shows to someone who has been in Pocket before, then never again', async () => {
    localStorage.removeItem('pk_menu_intro_v1')
    const w = await shell()
    expect(w.find('[data-testid="pk-menu-intro"]').text()).toContain('The bell and the clipboard are now Needs you. More is now Menu.')
    await w.find('[data-testid="pk-menu-intro-ok"]').trigger('click')
    expect(w.find('[data-testid="pk-menu-intro"]').exists()).toBe(false)
    expect(localStorage.getItem('pk_menu_intro_v1')).toBe('1')
    const again = await shell()
    expect(again.find('[data-testid="pk-menu-intro"]').exists()).toBe(false)
  })

  it('a first visit has no "before": no note, and the note is marked as seen', async () => {
    localStorage.removeItem('pk_menu_intro_v1'); localStorage.removeItem('pk_tour_done')
    const w = await shell()
    expect(w.find('[data-testid="pk-menu-intro"]').exists()).toBe(false)
    expect(localStorage.getItem('pk_menu_intro_v1')).toBe('1')
  })

  it('a saved menu the app cannot use says so once, and the bar is Basic', async () => {
    h.get.mockResolvedValue({ data: { value: { v: 9, places: ['market', 'chat'] } } })
    const w = await shell()
    expect(w.find('[data-testid="pk-menu-repair"]').text()).toContain('could not be read')
    expect(tabs(w).map((t) => t.text())).toEqual(['Home', 'Needs you', 'Chat', 'Menu'])
    await w.find('[data-testid="pk-menu-repair-ok"]').trigger('click')
    expect(w.find('[data-testid="pk-menu-repair"]').exists()).toBe(false)
    _resetPocketMenu()
    const again = await shell()
    expect(again.find('[data-testid="pk-menu-repair"]').exists(), 'said already for this value').toBe(false)
  })
})
