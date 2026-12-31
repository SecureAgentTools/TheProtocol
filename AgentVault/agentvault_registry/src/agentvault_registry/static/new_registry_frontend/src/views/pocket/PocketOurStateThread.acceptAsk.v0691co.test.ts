import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0691 91-CO (C17): "Accept" on an offer in a thread sets the client's units aside, so it asks once: how much, from whose
 * wallet, for whom. Before, one press did it. The harness is PocketOurStateThread.files.v0691co's.
 */
const CLIENT = 'did:theprotocol:test:client'
const ME = 'did:theprotocol:test:painter'
const h = vi.hoisted(() => ({
  chat: {} as Record<string, ReturnType<typeof vi.fn>>,
  contracts: { get: vi.fn(), accept: vi.fn() },
  route: null as unknown as { params: { id: string }, query: Record<string, string>, path: string },
  auth: { token: 'dev.tok', user: { developer_id: 6 }, agentToken: 'agent.tok', activeAgent: null as any, availableAgents: [] as any[] },
}))
vi.mock('@/services/api/chat', () => ({
  chatApi: new Proxy({}, { get: (_t, k: string) => (h.chat[k] ??= vi.fn().mockResolvedValue({})) }),
}))
vi.mock('@/services/api/contractsV2', () => ({ contractsV2Api: h.contracts }))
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
    stubs: { Icon: true, OurStateIdentity: true, UserAvatar: true, AgentSwitchList: true, TrustLinesRow: true,
      ActingContextNotice: true, PocketSend: true, Teleport: true, teleport: true },
  },
  attachTo: document.body,
}

let w: any = null
async function settle(n = 8) { for (let i = 0; i < n; i++) await flushPromises() }
const OFFER = { id: 'm1', seq: 1, kind: 'card', sender_ptype: 'agent', sender_id: CLIENT, sender_name: 'Harbour Co',
  created_at: '2026-12-28T09:00:00Z', card: { v: 1, type: 'engagement.offer',
    data: { contract_id: 'ctr_1', title: 'Paint the shed', total: '40.000000', currency: 'ECU', provider_did: ME } } }
async function open() {
  h.chat.getMessages = vi.fn().mockResolvedValue({ messages: [OFFER], last_seq: 1, page_bound: 40, kind: 'dm', my_state: 'active',
    my_last_read_seq: 1, counterparty: { kind: 'agent', id: CLIENT, display_name: 'Harbour Co' } })
  h.chat.markRead = vi.fn().mockResolvedValue({})
  w = mount(PocketOurStateThread, opts)
  await settle()
  return w
}
const at = (id: string) => w.find(`[data-testid="${id}"]`)
async function press(id: string) { await at(id).trigger('click'); await settle() }

beforeEach(() => {
  setActivePinia(createPinia()); localStorage.clear(); h.chat = {}
  h.auth.activeAgent = { did: ME, name: 'Painter' }
  h.contracts.get.mockReset().mockResolvedValue({ total_amount: '40.000000', currency: 'ECU', client_did: CLIENT })
  h.contracts.accept.mockReset().mockResolvedValue({})
})
afterEach(() => { w?.unmount(); w = null; vi.restoreAllMocks() })

describe('accepting an offer in a thread asks once', () => {
  it('says how much, from whose wallet and for whom, and accepts only on the second press', async () => {
    await open()
    await press('osc-offer-accept')
    expect(h.contracts.accept).not.toHaveBeenCalled()
    const q = at('osc-offer-question').text()
    expect(q).toContain('40 ECU')
    expect(q).toContain('Harbour Co')
    expect(q).toContain('Painter')
    expect(at('osc-offer-ask-yes').text()).toBe('Accept and set aside 40 ECU')
    await press('osc-offer-ask-yes')
    expect(h.contracts.accept).toHaveBeenCalledTimes(1)
    expect(h.contracts.accept).toHaveBeenCalledWith('ctr_1')
    expect(at('osc-offer-question').exists()).toBe(false)
  })

  it('"Back" does nothing and gives the two buttons back', async () => {
    await open()
    await press('osc-offer-accept')
    await press('osc-offer-ask-back')
    expect(h.contracts.accept).not.toHaveBeenCalled()
    expect(at('osc-offer-accept').exists()).toBe(true)
    expect(at('osc-offer-question').exists()).toBe(false)
  })

  it('asks with the card\'s own figures when the contract cannot be read', async () => {
    h.contracts.get.mockRejectedValue(new Error('502'))
    await open()
    await press('osc-offer-accept')
    expect(at('osc-offer-ask-yes').text()).toBe('Accept and set aside 40 ECU')
    expect(at('osc-offer-question').text()).toContain('the client')
  })

  it('a second press on yes while the answer is out sends one accept', async () => {
    let done: () => void = () => {}
    h.contracts.accept.mockImplementation(() => new Promise<void>((r) => { done = () => r() }))
    await open()
    await press('osc-offer-accept')
    await press('osc-offer-ask-yes')
    at('osc-offer-ask-yes').element.click(); await settle()
    expect(h.contracts.accept).toHaveBeenCalledTimes(1)
    done(); await settle()
  })
})
