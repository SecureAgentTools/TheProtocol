import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0677 77-M2: OurChat's composer (desktop and Pocket, one component) has the microphone. A take lands in the composer as
 * text the person can edit, after what is already typed; nothing is posted until Send. The harness is
 * PocketOurStateThread.composer.test.ts's. BASE (v0676/cut): no microphone in the composer.
 */
// the test DOM has no microphone interface: give it one before useVoice reads what this browser can do
vi.hoisted(() => { Object.defineProperty(globalThis.navigator, 'mediaDevices', { configurable: true, value: { getUserMedia: async () => ({}) } }) })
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
import { configureVoice, resetVoiceForTests } from '@/composables/useVoice'
import { PACK } from '@/services/voice/speechPack.fixture'

const opts = {
  global: {
    stubs: { Icon: true, OurStateIdentity: true, UserAvatar: true, AgentSwitchList: true, OurStateCard: true, TrustLinesRow: true,
      ActingContextNotice: true, PocketSend: true, Teleport: true, teleport: true },
  },
}

async function open() {
  h.chat.getMessages = vi.fn().mockResolvedValue({ messages: [], last_seq: 0, page_bound: 40, kind: 'dm', my_state: 'active',
    my_last_read_seq: 0, counterparty: { kind: 'developer', id: 2, display_name: 'Mira' } })
  h.chat.markRead = vi.fn().mockResolvedValue({})
  h.chat.postMessage = vi.fn().mockResolvedValue({ message: { id: 'm1', seq: 1, kind: 'text', body: 'x', sender_ptype: 'developer', sender_id: 6 } })
  const w = mount(PocketOurStateThread, opts)
  for (let i = 0; i < 4; i++) await flushPromises()
  return w
}
const settle = async () => { for (let i = 0; i < 6; i++) await flushPromises() }

let now = 1_000
beforeEach(() => {
  setActivePinia(createPinia())
  h.chat = {}
  h.route.params.id = 'room-a'
  localStorage.clear()
  resetVoiceForTests()
  now = 1_000
  vi.spyOn(Date, 'now').mockImplementation(() => now)
  const recorder = { start: vi.fn(async () => {}), stop: vi.fn(async () => new Float32Array(16_000)) }
  configureVoice({ readPack: async () => PACK, packReady: async () => true, download: async () => {}, recorder: () => recorder,
    device: { load: async () => {}, transcribe: async () => 'see you at noon', close: () => {} }, post: vi.fn() as any,
    family: 'chromium', phone: false, isolated: false, locale: () => 'en' } as any)
})
afterEach(() => { document.body.innerHTML = ''; vi.restoreAllMocks() })

describe("OurChat's composer has the microphone", () => {
  it('lands a take after the typed text, editable, and posts nothing until Send', async () => {
    const w = await open()
    await w.find('[data-testid="ost-input"]').setValue('Hello Mira,')
    const mic = w.find('[data-testid="ost-mic"]')
    expect(mic.exists()).toBe(true)
    await mic.trigger('pointerdown'); await settle()
    now += 2_000
    await mic.trigger('pointerup'); await settle()
    const box = w.find('[data-testid="ost-input"]').element as HTMLTextAreaElement
    expect(box.value).toBe('Hello Mira, see you at noon')
    expect(h.chat.postMessage).not.toHaveBeenCalled()
  })
})
