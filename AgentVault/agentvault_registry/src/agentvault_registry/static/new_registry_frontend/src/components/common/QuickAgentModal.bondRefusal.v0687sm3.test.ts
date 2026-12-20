/**
 * V0687 87-SM point 3: the quick agent window's bond door shows a refusal in its own sentence. The registry sends a
 * refusal that carries an object (a funds hold's `funds_hold_waits`, ...) as JSON text in `detail`; the window read
 * `detail.message || detail`, which on a text is the whole text, braces and codes included. It reads the refusal with
 * services/api/refusal now, as the held-release form does. The answers are in the shape the registry really sends
 * (errors.py's problem body, `detail` the JSON text of the object a route raised: services/funds_hold.py Wait.detail()).
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ref } from 'vue'

const h = vi.hoisted(() => ({ getConfig: vi.fn(), bondFromWallet: vi.fn(), bondBackstop: vi.fn() }))
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn(async () => {}) }) }))
vi.mock('@/stores/ui', async () => {
  const { reactive } = await import('vue')
  const ui = reactive({ showQuickAgentModal: false, closeQuickAgentModal: () => {}, openQuickAgentModal: () => {}, noteAgentCreated: () => {} })
  return { useUIStore: () => ui }
})
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ agentToken: 'tok', authenticateAsAgent: async () => true, setActiveAgentFromToken: () => {}, loadAvailableAgents: async () => {} }),
}))
vi.mock('@/services/api/agents', () => ({ agentApi: { create: async (b: any) => ({ did: 'did:theprotocol:new-provider', name: b.name }) } }))
vi.mock('@/services/agentCredentialsStore', () => ({ agentCredentialsStore: { getCredentials: () => ({ client_id: 'cid', client_secret: 'csec' }) } }))
vi.mock('@/composables/useViewport', () => ({ useViewport: () => ({ isSmallPhone: ref(false), isPhone: ref(false) }) }))
vi.mock('@/composables/useRegistryConfig', () => ({ useRegistryConfig: () => ({ localCurrency: ref('ECU') }) }))
vi.mock('@/stores/agents', () => {
  const st = { agents: [{ did: 'did:theprotocol:wallet', name: 'Wallet', capabilities: ['wallet'], card_data: { tags: ['wallet'] } }], myAgentsFailed: false, fetchMyAgents: async () => {} }
  return { useAgentStore: () => st }
})
vi.mock('@/services/api/developers', () => ({ developerApi: { getAgentBalancesBatch: async () => ({ balances: {} }) } }))
vi.mock('@/services/api/client', () => ({ apiClient: { patch: async () => ({}) } }))
vi.mock('@/services/api/reputationBond', () => ({
  reputationBondApi: {
    getConfig: (...a: unknown[]) => h.getConfig(...a),
    bondFromWallet: (...a: unknown[]) => h.bondFromWallet(...a),
    bondBackstop: (...a: unknown[]) => h.bondBackstop(...a),
  },
}))

import { useUIStore } from '@/stores/ui'
import QuickAgentModal from './QuickAgentModal.vue'

const HELD = { error: 'funds_hold_waits', message: 'Nothing moved: the funds of this account are held until the hold ends.', hold_ids: ['fh_9'] }
function refusedWith(status: number, title: string, detail: unknown) {
  const text = typeof detail === 'string' ? detail : JSON.stringify(detail)
  return Object.assign(new Error(`Request failed with status code ${status}`), {
    response: { status, data: { error: { detail: text }, type: 'https://docs.theprotocol.cloud/errors/error', title, status, detail: text, instance: '/api/v1/developers/me/agents/x/reputation-bond' } },
  })
}

async function openBondDoor() {
  const ui = useUIStore() as any
  ui.showQuickAgentModal = false
  const w = mount(QuickAgentModal, { global: { stubs: { Icon: true, Teleport: true } } })
  ui.showQuickAgentModal = true
  for (let i = 0; i < 4; i++) await flushPromises()
  await w.find('input.qa-input').setValue('Provider One')
  await w.find('.qa-foot .qa-btn--primary').trigger('click')
  for (let i = 0; i < 6; i++) await flushPromises()
  expect(w.find('[data-testid="qa-bond-door"]').exists()).toBe(true)
  return w
}
async function press(w: Awaited<ReturnType<typeof openBondDoor>>, testid: string) {
  await w.find(`[data-testid="${testid}"]`).trigger('click')
  for (let i = 0; i < 4; i++) await flushPromises()
  return w.find('[data-testid="qa-bond-error"]')
}

describe("the quick agent window's bond door says what the registry refused, in its sentence", () => {
  beforeEach(() => {
    h.getConfig.mockReset().mockResolvedValue({ mode: 'enforce', amount: '250', currency: 'ECU', treasury_backstop: true })
    h.bondFromWallet.mockReset()
    h.bondBackstop.mockReset()
  })

  it('bond from the wallet agent: the message of an object refusal, not its text', async () => {
    h.bondFromWallet.mockRejectedValue(refusedWith(423, 'Locked', HELD))
    const w = await openBondDoor()
    const line = await press(w, 'qa-bond-wallet')
    expect(line.exists()).toBe(true)
    expect(line.text()).toBe(HELD.message)
    for (const raw of ['{', '}', 'funds_hold_waits', 'hold_ids', 'fh_9']) expect(line.text()).not.toContain(raw)
  })

  it('the treasury backstop: the same', async () => {
    h.bondBackstop.mockRejectedValue(refusedWith(423, 'Locked', HELD))
    const w = await openBondDoor()
    expect((await press(w, 'qa-bond-backstop')).text()).toBe(HELD.message)
  })

  it('a refusal that is a sentence stays as it came; an object with no message says the fallback; no answer says its own words', async () => {
    const SENTENCE = 'The bond of 250 ECU could not be taken from did:theprotocol:wallet: insufficient balance. Fund that agent first.'
    h.bondFromWallet.mockRejectedValueOnce(refusedWith(402, 'Payment Required', SENTENCE))
    const w = await openBondDoor()
    expect((await press(w, 'qa-bond-wallet')).text()).toBe(SENTENCE)
    h.bondFromWallet.mockRejectedValueOnce(refusedWith(500, 'Internal Server Error', { error: 'boom' }))
    expect((await press(w, 'qa-bond-wallet')).text()).toBe('Bond failed')
    h.bondFromWallet.mockRejectedValueOnce(new Error('Network Error'))
    expect((await press(w, 'qa-bond-wallet')).text()).toBe('Network Error')
  })
})
