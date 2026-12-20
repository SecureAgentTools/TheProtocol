import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0683 83-DW: Pocket's Approvals and a removal that waits.
 *
 * - Revoking this device's key with a code (no enrolled device confirmed it) makes the registry wait a day (202,
 *   scheduled): the screen says so, and the key and the lock stay, since the key signs until then. Confirmed by an
 *   enrolled device it goes at once, as before.
 * - The account's waiting removals are listed above the queue, where any enrolled device cancels them.
 * - While this device's own enrolment waits, the queue is told the code this device shows, for the approving device's
 *   person to type (the registry no longer sends it with the approval).
 * BASE (V0683 83-PC, 12c6a3c84): any answer to a revoke reads as done (the lock is dropped), no list, no code.
 */
const h = vi.hoisted(() => ({
  localCred: 'C1' as string | null,
  devices: [] as any[],
  pending: vi.fn(),
  revoke: vi.fn(),
  disable: vi.fn(),
  serverEnrol: null as any,
  bus: [] as Record<string, (d: any) => void>[],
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
    usePocketLock: () => {
      h.serverEnrol ??= ref({ state: 'idle', note: '' })
      return { enabled: ref(true), enroll: vi.fn(), disable: h.disable, verify: vi.fn(), serverEnrol: h.serverEnrol }
    },
    pocketCredentialId: () => h.localCred, noteConfirmKey: vi.fn(), forgetConfirmKey: vi.fn(),
  }
})
vi.mock('@/services/api/liability', () => ({
  liabilityApi: new Proxy({}, { get: (_t, k: string) => (k === 'pendingChallenges' ? h.pending : k === 'revokeDeviceKey' ? h.revoke
    : vi.fn().mockResolvedValue({})) }),
}))
vi.mock('@/services/api/devicePush', () => ({
  devicePushApi: { listMine: vi.fn(async () => ({ devices: h.devices, total: h.devices.length })) },
}))
vi.mock('@/composables/useDeviceSigner', async () => {
  const { ref } = await import('vue')
  return { useDeviceSigner: () => ({ supported: true, platformAvailable: ref(true), sign: vi.fn() }) }
})
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: (hs: Record<string, (d: any) => void>) => { h.bus.push(hs) } }))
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
const queueProps = (w: ReturnType<typeof mount>) => w.findComponent(DecisionQueueStub).props() as Record<string, unknown>
const due = () => new Date(Date.now() + 86_400_000).toISOString()

describe("Pocket's Approvals and a removal that waits", () => {
  beforeEach(() => {
    h.localCred = 'C1'
    h.pending.mockReset().mockResolvedValue({ challenges: [], count: 0 })
    h.revoke.mockReset()
    h.disable.mockReset().mockReturnValue({ ok: true })
    if (h.serverEnrol) h.serverEnrol.value = { state: 'idle', note: '' }
    h.bus.length = 0
  })

  it("a key removal the registry made wait is said as a wait: the key and the lock stay until it is due", async () => {
    h.devices = [{ id: 7, webauthn_credential_id: 'C1', webauthn_enrolled: true }]
    h.revoke.mockResolvedValue({ ok: true, scheduled: true, removal: { id: 'drm_1', kind: 'revoke_key', via: 'totp', due_at: due() } })
    const w = await open()
    await w.find('[data-testid="pa-revoke"]').trigger('click')
    await flushPromises()
    expect(h.revoke).toHaveBeenCalledWith(7)
    expect(w.text()).toContain('removal waits 24 hours')
    expect(w.text()).not.toContain('Key revoked')
    expect(h.disable, 'the lock stays: the key signs until the removal is due').not.toHaveBeenCalled()
    expect(w.find('[data-testid="pa-key-enrolled"]').exists()).toBe(true)
    w.unmount()
  })

  it('control: a removal the registry made at once drops the lock, as before', async () => {
    h.devices = [{ id: 7, webauthn_credential_id: 'C1', webauthn_enrolled: true }]
    h.revoke.mockResolvedValue({ ok: true, id: 7 })
    const w = await open()
    await w.find('[data-testid="pa-revoke"]').trigger('click')
    await flushPromises()
    expect(h.disable).toHaveBeenCalledTimes(1)
    expect(w.text()).toContain('Key revoked')
    w.unmount()
  })

  it("the account's waiting removals are listed above the queue", async () => {
    h.devices = [{ id: 5, label: 'Phone A', webauthn_credential_id: 'OTHER', webauthn_enrolled: true,
                   removal: { id: 'drm_2', kind: 'delete', via: 'admin', requested_at: new Date().toISOString(), due_at: due() } },
                 { id: 7, webauthn_credential_id: 'C1', webauthn_enrolled: true }]
    const w = await open()
    expect(w.find('[data-testid="wr-removal-drm_2"]').text()).toContain('Phone A is removed from your account')
    w.unmount()
  })

  it('a removal asked elsewhere shows while the page is open (the cue reads the devices again)', async () => {
    h.devices = [{ id: 7, webauthn_credential_id: 'C1', webauthn_enrolled: true }]
    const w = await open()
    expect(w.find('[data-testid="wr-removals"]').exists()).toBe(false)
    h.devices = [{ id: 7, label: 'Phone A', webauthn_credential_id: 'C1', webauthn_enrolled: true,
                   removal: { id: 'drm_9', kind: 'revoke_key', via: 'totp', requested_at: new Date().toISOString(), due_at: due() } }]
    h.bus.forEach((hs) => hs['liability.cue']?.({ kind: 'device.removal', status: 'waiting' }))
    await flushPromises()
    expect(w.find('[data-testid="wr-removal-drm_9"]').exists(), 'the waiting removal is not shown').toBe(true)
    expect(w.find('[data-testid="wr-removal-drm_9"]').text()).toContain('Phone A')
    w.unmount()
  })

  it('while this device waits for its approval, the queue is told the code this device shows', async () => {
    h.localCred = 'AQID'
    h.devices = [{ id: 5, webauthn_credential_id: 'OTHER', webauthn_enrolled: true }]
    const w = await open()
    await vi.waitFor(() => expect(queueProps(w).ownDeviceCode).toBe('XZH-VS3'))
    w.unmount()
  })
})
