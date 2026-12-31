import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { flushPromises, shallowMount } from '@vue/test-utils'
import { computed, reactive, ref } from 'vue'

/** V0690 90-RM (C12): /dispute in a thread leaves the other side in the address; the shell hands it to the work view and clears
 *  the address. The harness is PocketShell.notice.test.ts's. */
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
vi.mock('@/stores/waiting', () => ({ useWaitingStore: () => ({ number: null, start: () => {}, stop: () => {}, acted: () => {} }) }))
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

// the shell's two lazy parts: stand-ins, so that neither is still loading when this file's environment goes
vi.mock('@/components/common/QuickAgentModal.vue', () => ({ default: { name: 'QuickAgentModal', render: () => null } }))
vi.mock('@/components/bridge/BridgeWorkView.vue', () => ({ default: { name: 'BridgeWorkView', inheritAttrs: true, render: () => null } }))

import PocketShell from './PocketShell.vue'
const DID = 'did:theprotocol:eu.test:translator'
function at(query: Record<string, string>) { h.route = reactive({ name: 'pocket-ourchat', path: '/pocket/ourchat', fullPath: '/pocket/ourchat', query }) }

beforeEach(() => {
  localStorage.clear()
  localStorage.setItem('pk_tour_done', '1'); localStorage.setItem('pk_menu_intro_v1', '1')
  h.get.mockReset().mockResolvedValue({ data: { value: null } })
  h.put.mockReset().mockResolvedValue({ data: {} })
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, status: 503, json: async () => ({}) })))
})
afterEach(() => { vi.unstubAllGlobals() })

async function shell() {
  const w = shallowMount(PocketShell, { global: { stubs: { RouterView: true, 'router-view': true, RouterLink: true, 'router-link': true } } })
  for (let i = 0; i < 4; i++) await flushPromises()
  return w
}

describe('the other side of a dispute, from a thread to the work view', () => {
  it('?work=disputes&against=<did> reaches the work view', async () => {
    at({ work: 'disputes', against: DID })
    const w = await shell()
    expect(w.html()).toContain(`against="${DID}"`)
    expect(w.html()).toContain('initial-tab="disputes"')
  })
  it('another lane, or none, carries no other side', async () => {
    at({ work: 'contracts', against: DID })
    const w = await shell()
    expect(w.html()).toContain('initial-tab="contracts"')
    expect(w.html()).not.toContain('against="')
  })
})
