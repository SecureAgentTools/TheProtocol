/**
 * V0685 85-PM3 (the console proof of cut 6): the redesigned Pocket's one-time note ("The bell and the clipboard are now Needs you. More is now
 * Menu.", and the repair note that shares its look) was fixed above the tab bar, where it covered the chat composer's controls and the support
 * box's field, and its see-through background ran its words into the page's. It is in the page's own flow now, under the header and before the page,
 * on an opaque background, and decided when the shell is made so the pages under it measure themselves with it there. Who sees it is unchanged:
 * the signal is `pk_tour_done` (the old Pocket's walkthrough was finished on this device) with no `pk_menu_intro_v1` (not said yet); a first visit
 * writes that second key itself and never sees the note, on the first visit and on every one after it. RED on 5072f1975 for the position, the
 * background, the first render and the re-measure; the first-visit tests are the rule kept (controls). The rules are read as text where nothing is
 * laid out: the browser walk of the stage measures the result.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { flushPromises, shallowMount } from '@vue/test-utils'
import { decl, styleRules } from '@/test/sfcStyle'
import { computed, reactive, ref } from 'vue'

const h = vi.hoisted(() => ({ route: null as any, get: vi.fn(), put: vi.fn(), unread: { n: 0 }, desk: null as any, waiting: null as any }))
vi.mock('@/stores/waiting', async () => {
  const { reactive } = await import('vue')
  h.waiting = reactive({ number: null as number | null, start: () => {}, stop: () => {}, acted: () => {} })
  return { useWaitingStore: () => h.waiting }
})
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


const rules = styleRules(fs.readFileSync(path.resolve(__dirname, 'PocketShell.vue'), 'utf8'))
const INTRO = '[data-testid="pk-menu-intro"]'
const REPAIR = '[data-testid="pk-menu-repair"]'
const before = (w: Awaited<ReturnType<typeof shell>>, sel: string) => {
  const note = w.find(sel).element, main = w.find('main').element
  return !!(note.compareDocumentPosition(main) & Node.DOCUMENT_POSITION_FOLLOWING) && !main.contains(note)
}
async function mountNow() {   // no wait at all: what the first render holds
  return shallowMount(PocketShell, { global: { stubs: { RouterView: true, 'router-view': true, RouterLink: { props: ['to'], template: '<a :href="to"><slot /></a>' }, 'router-link': { props: ['to'], template: '<a :href="to"><slot /></a>' } } } })
}

describe('the note sits in the page, never over it (85-PM3)', () => {
  beforeEach(() => { localStorage.removeItem('pk_menu_intro_v1') })

  it('is not positioned over the page: not fixed, not absolute, not sticky', () => {
    for (const media of [null]) {
      const pos = decl(rules, '.pk-intro', 'position', media)
      expect(pos === undefined || pos === 'static' || pos === 'relative', `position: ${pos}`).toBe(true)
    }
  })

  it('has an opaque background, a colour with no see-through part', () => {
    const bg = decl(rules, '.pk-intro', 'background') ?? ''
    expect(bg, 'no background of its own').not.toBe('')
    expect(/^#[0-9a-f]{6}$/i.test(bg.trim()) || /^rgb\(/i.test(bg.trim()), `background: ${bg}`).toBe(true)
  })

  it('is drawn before the page in the shell, and not inside it', async () => {
    const w = await shell()
    expect(w.find(INTRO).exists()).toBe(true)
    expect(before(w, INTRO)).toBe(true)
  })

  it('the repair note shares its place and look', async () => {
    h.get.mockResolvedValue({ data: { value: { v: 9, places: ['market', 'chat'] } } })
    const w = await shell()
    expect(w.find(REPAIR).exists()).toBe(true)
    expect(before(w, REPAIR)).toBe(true)
    expect(w.find(REPAIR).classes()).toContain('pk-intro')
  })

  it('is in the very first render for someone who knew the old Pocket (the pages under it measure themselves with it there)', async () => {
    const w = await mountNow()
    expect(w.find(INTRO).exists()).toBe(true)
  })

  it('asks the pages to measure again when it goes (what a window resize asks)', async () => {
    const w = await shell()
    const resized = vi.fn()
    window.addEventListener('resize', resized)
    await w.find('[data-testid="pk-menu-intro-ok"]').trigger('click')
    await flushPromises()
    window.removeEventListener('resize', resized)
    expect(resized).toHaveBeenCalled()
  })
})

describe('who sees it is unchanged (85-PM3)', () => {
  it('a real first visit, with nothing stored at all: no note, and none on the visits after it', async () => {
    localStorage.clear()
    const first = await shell()
    expect(first.find(INTRO).exists()).toBe(false)
    expect(localStorage.getItem('pk_menu_intro_v1')).toBe('1')
    expect(localStorage.getItem('pk_tour_done')).toBe('1')
    first.unmount()
    for (let visit = 0; visit < 2; visit++) {
      const again = await shell()
      expect(again.find(INTRO).exists(), `visit ${visit + 2}`).toBe(false)
      again.unmount()
    }
  })

  it('someone who finished the old walkthrough sees it, once, until they press Got it', async () => {
    localStorage.clear(); localStorage.setItem('pk_tour_done', '1')
    const a = await shell()
    expect(a.find(INTRO).exists()).toBe(true)
    a.unmount()
    const b = await shell()
    expect(b.find(INTRO).exists()).toBe(true)
    await b.find('[data-testid="pk-menu-intro-ok"]').trigger('click')
    b.unmount()
    expect((await shell()).find(INTRO).exists()).toBe(false)
  })
})
