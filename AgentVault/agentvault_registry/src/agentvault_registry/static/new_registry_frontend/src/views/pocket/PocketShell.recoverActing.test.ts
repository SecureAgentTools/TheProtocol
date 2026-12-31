/**
 * V0672 72-PK1 (Guild gwo order 72-PK1; V0671's console proof, session-tester work seq 653): the pocket shell reads its acting agent again when the
 * calls recover after a failure burst.
 *
 * Measured: after 36 calls answered 502 on a cold load, /pocket/pay kept "No acting agent - tap to choose" once the answers were back, which a fresh
 * load lacks. The shell asks restoreActing() ONCE, at mount; when the agents' list is read inside the burst the list is empty then, restoreActing
 * answers false, and the auth store's own retry later fills the list with nothing in the shell listening. The shell now listens: when the list the
 * member can act as changes while no agent is acting, it asks again; and when the network returns while the agents' read had FAILED, it reads that
 * list again (a failed read only: a real "you have no agents" answer is not retried).
 *
 * RED before: the first test (the list lands after the burst) leaves "No acting agent" on the shell.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, shallowMount } from '@vue/test-utils'
import { computed, reactive, ref } from 'vue'

const h = vi.hoisted(() => ({ state: null as any }))

vi.mock('vue-router', () => ({
  useRoute: () => reactive({ path: '/pocket/pay', fullPath: '/pocket/pay', query: {} }),
  useRouter: () => ({ push: vi.fn(async () => {}), replace: vi.fn(async () => {}) }),
}))
vi.mock('@/composables/usePocketLock', () => ({
  usePocketLock: () => ({ arm() {}, locked: ref(false), busy: ref(false), unlock: async () => true }),
  maybeUnsealDeviceKeyVault: async () => {},
}))
vi.mock('@/composables/useAlive', () => ({ useAlive: () => () => true }))
vi.mock('@/composables/usePocketAgent', () => ({
  usePocketAgent: () => ({ restoreActing: h.state.restoreActing, credAgents: computed(() => h.state.list.value) }),
}))
vi.mock('@/stores/notifications', () => ({ useNotificationStore: () => ({ fetchUnread: async () => {}, unreadCount: 0, items: [] }) }))
vi.mock('@/composables/useLedgerStream', () => ({ useLedgerStream: () => ({ setMineDids() {} }) }))
vi.mock('@/composables/useVoice', () => ({ useVoice: () => ({ listening: ref(false), interim: ref(''), supported: false, start() {}, stop() {} }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => reactive({ showQuickAgentModal: false, openQuickAgentModal() {} }) }))
vi.mock('@/stores/waiting', () => ({ useWaitingStore: () => ({ number: null, start: () => {}, stop: () => {}, acted: () => {} }) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.state.auth }))
vi.mock('@/views/Tutorials/guided/tourStore', () => ({ useGuidedTourStore: () => ({ isActive: false, start() {} }) }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: async () => ({ data: {} }) } }))

import PocketShell from './PocketShell.vue'

const AGENT = { did: 'did:theprotocol:test-acting-agent', name: 'Wallet Agent' }

function world(opts: { fetchFailed: boolean }) {
  const list = ref<any[]>([])
  const auth: any = reactive({ isAuthenticated: true, activeAgent: null, agentToken: '', agentFetchFailed: opts.fetchFailed })
  auth.fetchAvailableAgents = vi.fn(async () => { /* the read answers: the list lands */ list.value = [AGENT]; auth.agentFetchFailed = false })
  const restoreActing = vi.fn(async () => {
    if (!list.value.length) return false
    auth.activeAgent = { ...AGENT }
    auth.agentToken = 'jwt'
    return true
  })
  h.state = { list, auth, restoreActing }
  return h.state
}

async function shell() {
  const w = shallowMount(PocketShell, { global: { stubs: { RouterView: true, 'router-view': true } } })
  for (let i = 0; i < 4; i++) await flushPromises()
  return w
}
const line = (w: any) => w.find('[data-testid="pk-acting-line"]').text()

beforeEach(() => {
  try { localStorage.setItem('pk_tour_done', '1') } catch { /* fine */ }
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, status: 502, json: async () => ({}) })))
})
afterEach(() => { vi.unstubAllGlobals() })

describe("the pocket shell reads its acting agent again once the calls recover", () => {
  it('the agents the member can act as land AFTER the shell mounted: the shell shows the agent, not "No acting agent"', async () => {
    const s = world({ fetchFailed: true })
    const w = await shell()
    expect(line(w)).toContain('No acting agent')          // the burst: nothing readable yet (the same as a fresh load inside it)
    s.list.value = [AGENT]                                 // the auth store's own retry read the list after the burst
    for (let i = 0; i < 4; i++) await flushPromises()
    expect(line(w), 'the list landed and nothing asked for the acting agent again').toContain('Acting as')
    expect(line(w)).toContain('Wallet Agent')
    expect(line(w)).not.toContain('No acting agent')
  })

  it('the network returns after a FAILED agents read: the shell reads the list again and shows the agent', async () => {
    const s = world({ fetchFailed: true })
    const w = await shell()
    expect(line(w)).toContain('No acting agent')
    window.dispatchEvent(new Event('online'))
    for (let i = 0; i < 4; i++) await flushPromises()
    expect(s.auth.fetchAvailableAgents).toHaveBeenCalledTimes(1)
    expect(line(w)).toContain('Wallet Agent')
  })

  it('CONTROL: a real "you have no agents" answer stays "No acting agent" and is not read again', async () => {
    const s = world({ fetchFailed: false })               // the read ANSWERED: an empty list is the answer
    const w = await shell()
    window.dispatchEvent(new Event('online'))
    for (let i = 0; i < 4; i++) await flushPromises()
    expect(line(w)).toContain('No acting agent')
    expect(s.auth.fetchAvailableAgents, 'a real empty answer must not be retried').not.toHaveBeenCalled()
  })

  it('CONTROL: an agent that is already acting is not asked for again when the list changes', async () => {
    const s = world({ fetchFailed: false })
    s.auth.activeAgent = { ...AGENT }
    s.auth.agentToken = 'jwt'
    s.list.value = [AGENT]
    const w = await shell()
    const before = s.restoreActing.mock.calls.length
    s.list.value = [AGENT, { did: 'did:theprotocol:other', name: 'Other' }]
    for (let i = 0; i < 4; i++) await flushPromises()
    expect(s.restoreActing.mock.calls.length).toBe(before)
    expect(line(w)).toContain('Wallet Agent')
  })

  it('CONTROL: a list that changes with several agents and none chosen asks once per change, never in a loop', async () => {
    const s = world({ fetchFailed: false })
    s.restoreActing.mockImplementation(async () => false)  // several agents, none chosen: the console does not choose for the member
    const w = await shell()
    s.list.value = [AGENT, { did: 'did:theprotocol:other', name: 'Other' }]
    for (let i = 0; i < 6; i++) await flushPromises()
    expect(s.restoreActing.mock.calls.length).toBeLessThanOrEqual(2)   // the mount's ask, and one for the change
    expect(line(w)).toContain('No acting agent')
  })
})
