import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0691 91-CO (C4, C18): the speaker's name is never cut, and a quote needs words. In a narrow pane the name stands whole in a
 * line above the box and the chip keeps its mark; in a wide one it goes there when the field would have less than 60 % of its row.
 * The harness is PocketOurStateThread.enterWhileSending's.
 */
const AGENT = 'did:theprotocol:test:harbor-clerk'
const LONG = 'Harbor Clerk of the Northern Quay and every Berth beside it '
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

let w: any = null
let observers: Array<() => void> = []
let paneW = 1200
async function settle(n = 6) { for (let i = 0; i < n; i++) await flushPromises() }
async function open(agent: string | null) {
  if (agent) {
    h.auth.activeAgent = { did: AGENT, name: agent }
    localStorage.setItem('ourchat.speakAs.room-a', AGENT)
  }
  h.chat.getMessages = vi.fn().mockResolvedValue({ messages: [], last_seq: 0, page_bound: 40, kind: 'dm', my_state: 'active', my_last_read_seq: 0,
    counterparty: { kind: 'developer', id: 2, display_name: 'Mira' } })
  h.chat.markRead = vi.fn().mockResolvedValue({})
  h.chat.postMessage = vi.fn().mockResolvedValue({ message: { id: 'm1', seq: 1, kind: 'text', body: 'x', sender_ptype: 'developer', sender_id: 6 } })
  w = mount(PocketOurStateThread, opts)
  await settle()
  return w
}
const chip = () => w.find('[data-testid="ost-speaker"]')
const line = () => w.find('[data-testid="ost-write-as"]')

beforeEach(() => {
  setActivePinia(createPinia()); localStorage.clear()
  h.chat = {}; h.auth.activeAgent = null; observers = []; paneW = 1200
  vi.stubGlobal('ResizeObserver', class { constructor(cb: () => void) { observers.push(cb) } observe() {} unobserve() {} disconnect() {} })
  vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockImplementation(function (this: HTMLElement) {
    return this.classList.contains('ost') ? paneW : this.classList.contains('ost-composer') ? paneW : 0
  })
  vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockImplementation(function (this: HTMLElement) {
    if (this.classList.contains('ost-speaker-probe')) return 40 + 7 * (this.dataset.words || '').length
    return this.matches('.ost-attach, .ost-send, .ost-voice') ? 44 : 0
  })
})
afterEach(() => { w?.unmount(); w = null; vi.unstubAllGlobals(); vi.restoreAllMocks() })

describe('91-CO: the speaker is named whole', () => {
  it('beside the field where it has the room', async () => {
    await open('Harbor Clerk')
    expect(chip().find('.ost-speaker-name').text()).toBe('Harbor Clerk')
    expect(line().exists()).toBe(false)
  })
  it('above the box in a narrow pane, and the chip keeps its mark', async () => {
    paneW = 390
    await open('Harbor Clerk')
    expect(line().text()).toBe('You write as Harbor Clerk')
    expect(chip().find('.ost-speaker-name').exists()).toBe(false)
    expect(chip().attributes('aria-label')).toBe('You write as Harbor Clerk')
  })
  it('above the box on a wide screen when the field would be left with less than 60 %', async () => {
    paneW = 900
    await open(LONG.trim())
    expect(line().text()).toBe(`You write as ${LONG.trim()}`)
    expect(chip().find('.ost-speaker-name').exists()).toBe(false)
  })
  it('says nothing above the box while you write as yourself', async () => {
    paneW = 390
    await open(null)
    expect(line().exists()).toBe(false)
    expect(chip().find('.ost-speaker-name').text()).toBe('You')
  })
})

describe('91-CO: a quote needs words', () => {
  it('keeps Send off for a draft that is only a quote, by the button and by the keys', async () => {
    await open(null)
    const box = w.find('[data-testid="ost-input"]')
    await box.setValue('> the invoice is ready\n')
    await settle()
    expect(w.find('[data-testid="ost-quote-only"]').text()).toBe('Add your own words')
    expect(w.find('[data-testid="ost-send"]').attributes('disabled')).toBeDefined()
    await box.trigger('keydown', { key: 'Enter', ctrlKey: true })
    await settle()
    expect(h.chat.postMessage).not.toHaveBeenCalled()
    await box.setValue('> the invoice is ready\nthank you')
    await settle()
    expect(w.find('[data-testid="ost-quote-only"]').exists()).toBe(false)
    await box.trigger('keydown', { key: 'Enter' })
    await settle()
    expect(h.chat.postMessage).toHaveBeenCalledTimes(1)
  })
})
