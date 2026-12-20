import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0683 83-DW: Pocket's Approvals and a removal's prompts.
 *
 * - An enrolled device reads the account's devices again when the screen comes back and on the queue's rhythm, so a
 *   removal asked, cancelled or carried out on another screen shows while the page is open (Pocket's pages hold no
 *   socket to hear the cue on).
 * - Revoking this device's key where it cannot confirm the removal itself names the code this screen was given, for
 *   the enrolled device that approves it to type.
 * - A refused revoke is said in its words, never as the registry's JSON text.
 * BASE (4b8942a6a): an enrolled device never read its devices again; the code was not named; the JSON text was shown.
 */
const h = vi.hoisted(() => ({
  localCred: 'C1' as string | null,
  devices: [] as any[],
  listFailFrom: 0,
  listCalls: 0,
  revoke: vi.fn(),
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ isAdmin: false, user: { developer_id: 1 }, token: 'tok' }) }))
vi.mock('@/services/api/agents', () => ({ agentApi: { getMyAgents: vi.fn().mockResolvedValue([]) } }))
vi.mock('@/services/api/agentDelegation', () => ({
  agentDelegationApi: { listGrants: vi.fn().mockResolvedValue({ grants: [] }), listCapabilities: vi.fn().mockResolvedValue({ tokens: [], mode: 'off' }) },
}))
vi.mock('@/services/api/phoneFabric', () => ({ phoneFabricApi: { sessions: vi.fn(), mySessions: vi.fn().mockResolvedValue({ sessions: [] }) } }))
vi.mock('@/composables/usePocketAgent', () => ({ usePocketAgent: () => ({ ensureAgentFor: vi.fn() }) }))
vi.mock('@/composables/usePocketLock', async () => {
  const { ref } = await import('vue')
  return {
    usePocketLock: () => ({ enabled: ref(true), enroll: vi.fn(), disable: vi.fn(() => ({ ok: true })), verify: vi.fn(),
                            serverEnrol: ref({ state: 'idle', note: '' }) }),
    pocketCredentialId: () => h.localCred, noteConfirmKey: vi.fn(), forgetConfirmKey: vi.fn(),
  }
})
vi.mock('@/services/api/liability', () => ({
  liabilityApi: new Proxy({}, { get: (_t, k: string) => (k === 'pendingChallenges' ? vi.fn().mockResolvedValue({ challenges: [], count: 0 })
    : k === 'revokeDeviceKey' ? h.revoke : vi.fn().mockResolvedValue({})) }),
}))
vi.mock('@/services/api/devicePush', () => ({
  devicePushApi: { listMine: vi.fn(async () => {
    h.listCalls += 1
    if (h.listFailFrom && h.listCalls >= h.listFailFrom) throw new Error('Network Error')
    return { devices: h.devices, total: h.devices.length }
  }) },
}))
vi.mock('@/composables/useDeviceSigner', async () => {
  const { ref } = await import('vue')
  return { useDeviceSigner: () => ({ supported: true, platformAvailable: ref(true), sign: vi.fn() }) }
})
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))
vi.mock('vue-router', () => ({ useRoute: () => ({ query: {}, path: '/pocket/approvals' }), useRouter: () => ({ push: vi.fn(), replace: vi.fn() }) }))
vi.mock('@/composables/useRegistryConfig', () => ({ loadRegistryConfig: vi.fn(async () => ({})) }))

import PocketApprovals from './PocketApprovals.vue'

const DecisionQueueStub = { name: 'DecisionQueue', props: ['variant', 'signWith', 'signReady', 'signBlocked', 'ownDeviceRef', 'approvers', 'ownDeviceCode'],
  template: '<div data-testid="dq-stub" />' }
const opts = { global: { stubs: { Icon: true, DecisionQueue: DecisionQueueStub, ConfirmActionModal: true, Teleport: true, teleport: true,
  RouterLink: true, PocketChatApprovals: true } } }

async function open() {
  const w = mount(PocketApprovals, opts)
  await flushPromises()
  await new Promise((r) => setTimeout(r, 0))
  await flushPromises()
  return w
}
const due = () => new Date(Date.now() + 86_400_000).toISOString()
const stepUp = (facts: Record<string, unknown>) => Object.assign(new Error('Request failed with status code 428'), {
  response: { status: 428, data: { error: 'step_up_required', step_up: {
    reason: 'waiting for an enrolled device', challenge_id: 'lch_rm', challenge_hash: 'hh', methods: ['device'],
    expires_at: new Date(Date.now() + 120_000).toISOString(), facts } } } })

describe("Pocket's Approvals and a removal's prompts", () => {
  beforeEach(() => {
    h.localCred = 'C1'
    h.devices = [{ id: 7, label: 'Phone A', webauthn_credential_id: 'C1', webauthn_enrolled: true }]
    h.listFailFrom = 0
    h.listCalls = 0
    h.revoke.mockReset()
  })

  it('an enrolled device reads its devices again when the screen comes back: a removal asked elsewhere shows', async () => {
    const w = await open()
    expect(w.find('[data-testid="pa-key-enrolled"]').exists()).toBe(true)
    expect(w.find('[data-testid="wr-removals"]').exists()).toBe(false)
    h.devices = [{ ...h.devices[0], removal: { id: 'drm_9', kind: 'revoke_key', via: 'totp',
                                                requested_at: new Date().toISOString(), due_at: due() } }]
    window.dispatchEvent(new Event('focus'))
    await flushPromises()
    expect(w.find('[data-testid="wr-removal-drm_9"]').exists(), 'the removal asked elsewhere is not shown').toBe(true)
    w.unmount()
  })

  it("where this device cannot confirm its own key's removal, the code this screen was given is named", async () => {
    h.revoke.mockRejectedValue(stepUp({ action: 'Remove a device', code: 'HWQ-WPH' }))
    const w = await open()
    h.listCalls = 0
    h.listFailFrom = 2   // the revoke's own read works; the check whether this device can sign cannot read the devices
    await w.find('[data-testid="pa-revoke"]').trigger('click')
    await flushPromises()
    expect(w.find('.pa-confirm-msg').text()).toContain('HWQ-WPH')
    w.unmount()
  })

  it("a refused revoke is said in its words, never as the registry's JSON text", async () => {
    const detail = JSON.stringify({ error: 'removal_waits', message: 'A removal of this device already waits.' })
    h.revoke.mockRejectedValue(Object.assign(new Error('Request failed with status code 409'), {
      response: { status: 409, data: { detail, error: { detail } } } }))
    const w = await open()
    await w.find('[data-testid="pa-revoke"]').trigger('click')
    await flushPromises()
    expect(w.find('.pa-confirm-msg').text()).toBe('A removal of this device already waits.')
    w.unmount()
  })
})
