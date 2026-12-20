import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createHash } from 'node:crypto'

/**
 * V0683 83-PC: Pocket's Approvals says where THIS device's key stands as the registry holds it.
 *
 * The banner read the browser alone: a key the browser held and the registry had not recorded (an enrolment left
 * waiting for another device's approval) read "This device holds a signing key" while every signature failed, with
 * "Revoke key" beside it (which, finding no row for this device, revoked the account's first one: another device's).
 * It now reads the registry's row for this device's credential, offers to finish enrolling an unrecorded key, tells the
 * queue whether this device can sign, and names the tail its own pending approval carries.
 * BASE (V0682 cut 2, a5ab1de62): the browser's credential alone decides the banner, the buttons and nothing else.
 */
const h = vi.hoisted(() => ({
  localCred: 'C1' as string | null,
  devices: [] as any[] | null,
  pending: vi.fn(),
  revoke: vi.fn(),
  serverEnrol: null as any,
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
      return { enabled: ref(true), enroll: vi.fn(), disable: vi.fn(() => ({ ok: true })), verify: vi.fn(), serverEnrol: h.serverEnrol }
    },
    pocketCredentialId: () => h.localCred, noteConfirmKey: vi.fn(), forgetConfirmKey: vi.fn(),
  }
})
vi.mock('@/services/api/liability', () => ({
  liabilityApi: new Proxy({}, { get: (_t, k: string) => (k === 'pendingChallenges' ? h.pending : k === 'revokeDeviceKey' ? h.revoke
    : vi.fn().mockResolvedValue({})) }),
}))
vi.mock('@/services/api/devicePush', () => ({
  devicePushApi: {
    listMine: vi.fn(async () => {
      if (h.devices === null) throw Object.assign(new Error('Request failed with status code 502'), { response: { status: 502 } })
      return { devices: h.devices, total: h.devices.length }
    }),
  },
}))
vi.mock('@/composables/useDeviceSigner', async () => {
  const { ref } = await import('vue')
  return { useDeviceSigner: () => ({ supported: true, platformAvailable: ref(true), sign: vi.fn() }) }
})
vi.mock('vue-router', () => ({ useRoute: () => ({ query: {}, path: '/pocket/approvals' }), useRouter: () => ({ push: vi.fn(), replace: vi.fn() }) }))
vi.mock('@/composables/useRegistryConfig', () => ({ loadRegistryConfig: vi.fn(async () => ({})) }))

vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))   // the removals panel listens for cues (V0683 83-DW)
import PocketApprovals from './PocketApprovals.vue'
import { deviceKeyState, enrolledRowFor } from '@/services/cockpit/deviceKey'

const DecisionQueueStub = { name: 'DecisionQueue', props: ['variant', 'signWith', 'signReady', 'signBlocked', 'ownDeviceRef', 'approvers'], template: '<div data-testid="dq-stub" />' }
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
const tail = (c: string) => createHash('sha256').update(c).digest('hex').slice(0, 24)

describe("Pocket's Approvals reads this device's key from the registry's row", () => {
  beforeEach(() => {
    h.localCred = 'C1'
    h.pending.mockReset().mockResolvedValue({ challenges: [], count: 0 })
    h.revoke.mockReset().mockResolvedValue({})
    if (h.serverEnrol) h.serverEnrol.value = { state: 'idle', note: '' }
  })

  it("an enrolment's new key is known as this device's own while it waits, without a reload", async () => {
    h.devices = [{ id: 5, webauthn_credential_id: 'DESK', webauthn_enrolled: true }]
    h.localCred = null
    const w = await open()
    expect(queueProps(w).ownDeviceRef).toBe(null)
    // the lock made a new key and its registration now waits for the desk to approve it
    h.localCred = 'C2'
    h.serverEnrol.value = { state: 'waiting_device', note: 'Approve this new device on one of your enrolled devices' }
    await vi.waitFor(() => expect(queueProps(w).ownDeviceRef, 'the approval it waits for is its own').toBe(tail('C2')))
    expect(w.find('[data-testid="pa-key-unregistered"]').exists()).toBe(true)
    expect(queueProps(w).signReady).toBe(false)
    w.unmount()
  })

  it('a key recorded meanwhile (another device approved it) is read again when the screen comes back', async () => {
    h.devices = [{ id: 5, webauthn_credential_id: 'DESK', webauthn_enrolled: true }]
    const w = await open()
    // V0687 87-FP: the note names a key the registry does not honour while the account holds an enrolled one: this device
    // looks for its own (it is not claimed as a signing key either)
    expect(w.find('[data-testid="pa-key-enrolled"]').exists()).toBe(false)
    expect(w.find('[data-testid="pa-key-findable"]').exists()).toBe(true)
    h.devices = [{ id: 5, webauthn_credential_id: 'DESK', webauthn_enrolled: true }, { id: 7, webauthn_credential_id: 'C1', webauthn_enrolled: true }]
    window.dispatchEvent(new Event('focus'))
    await vi.waitFor(() => expect(w.find('[data-testid="pa-key-enrolled"]').exists(), 'this device signs now').toBe(true))
    expect(queueProps(w).signReady).toBe(true)
    w.unmount()
  })

  it('revoking reaches the enrolled row of this key, never a revoked duplicate of it', async () => {
    h.devices = [{ id: 6, webauthn_credential_id: 'C1', webauthn_enrolled: false }, { id: 7, webauthn_credential_id: 'C1', webauthn_enrolled: true }]
    const w = await open()
    await w.find('[data-testid="pa-revoke"]').trigger('click')
    await flushPromises()
    expect(h.revoke).toHaveBeenCalledWith(7)
    w.unmount()
  })

  it('a key the browser holds and the registry has not recorded is not claimed, and finishing the enrolment is offered', async () => {
    // an account with no enrolled key at all (its first device): there is nothing to look for, so enrolling is offered
    h.devices = [{ id: 5, webauthn_credential_id: 'OTHER', webauthn_enrolled: false }]
    const w = await open()
    expect(w.text()).not.toContain('This device holds a signing key')
    expect(w.find('[data-testid="pa-key-unregistered"]').exists()).toBe(true)
    expect(w.find('[data-testid="pa-look"]').exists(), 'no key of the account to look for').toBe(false)
    expect(w.find('[data-testid="pa-enrol"]').text()).toContain('Finish enrolling this device')
    expect(w.text(), "no revoke beside a key the registry does not hold (it would reach another device's row)").not.toContain('Revoke key')
    expect(queueProps(w).signReady, 'the queue is told this device cannot sign').toBe(false)
    expect(String(queueProps(w).signBlocked)).toContain('has not recorded')
    w.unmount()
  })

  it("a row that carries this browser's key but is no longer enrolled (revoked) reads as unrecorded, and signs nothing", async () => {
    // the registry keeps a revoked key's row (key_revoked_at set, webauthn_enrolled false): its credential id alone
    // is no claim; the banner's "(or has revoked)" is this case, and nothing may sign or revoke through that row
    h.devices = [{ id: 6, webauthn_credential_id: 'C1', webauthn_enrolled: false, key_revoked_at: '2026-12-05T10:00:00Z' }]
    expect(deviceKeyState('C1', h.devices, true)).toBe('unregistered')
    expect(enrolledRowFor('C1', h.devices), 'no enrolled row for this key').toBe(null)
    const w = await open()
    expect(w.find('[data-testid="pa-key-unregistered"]').exists()).toBe(true)
    expect(w.text()).not.toContain('This device holds a signing key')
    expect(w.find('[data-testid="pa-revoke"]').exists(), 'no revoke through a revoked row').toBe(false)
    expect(queueProps(w).signReady, 'the queue is told this device cannot sign').toBe(false)
    w.unmount()
  })

  it('control: a key the registry honours is claimed, revocable, and signs', async () => {
    h.devices = [{ id: 5, webauthn_credential_id: 'OTHER', webauthn_enrolled: true }, { id: 7, webauthn_credential_id: 'C1', webauthn_enrolled: true }]
    const w = await open()
    expect(w.find('[data-testid="pa-key-enrolled"]').exists()).toBe(true)
    expect(w.find('[data-testid="pa-revoke"]').exists()).toBe(true)
    expect(queueProps(w).signReady).toBe(true)
    // the browser hashes off the main thread: wait for the answer, never for a fixed time
    await vi.waitFor(() => expect(queueProps(w).ownDeviceRef, "the tail of this device's own approval")
      .toBe(createHash('sha256').update('C1').digest('hex').slice(0, 24)))
    w.unmount()
  })

  it('a device list that could not be read is "not known", never a key claimed', async () => {
    h.devices = null
    const w = await open()
    expect(w.find('[data-testid="pa-key-unknown"]').exists()).toBe(true)
    expect(w.text()).not.toContain('This device holds a signing key')
    expect(w.find('[data-testid="pa-revoke"]').exists()).toBe(false)
    expect(queueProps(w).signReady, 'the signer is asked at the press').toBe(null)
    w.unmount()
  })
})
