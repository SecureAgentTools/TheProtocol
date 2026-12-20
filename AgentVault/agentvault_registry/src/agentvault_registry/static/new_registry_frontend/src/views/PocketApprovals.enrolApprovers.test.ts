/**
 * V0684 84-DA: Pocket's Approvals says, beside "Enable signing", which enrolled devices approve this one and with
 * what, and offers no enrolment a browser without a fingerprint or screen lock cannot make.
 *
 * - Enabling signing on a device of an account that already holds enrolled devices asks one of them to approve it
 *   (with its fingerprint or screen lock); each ask counts toward an hourly limit. The banner now names them.
 * - A browser with no fingerprint or screen lock showed "Enable signing" and said why only after the press: the button
 *   is not offered there, and the banner says to confirm on an enrolled device.
 * - The queue is given the waiting removals with the devices, for the time left beside its way out.
 * - After a press, a lapsed ask and the hourly limit are said in their own words; another refusal keeps saying that this
 *   device holds a key the registry did not record.
 *
 * BASE (fe0bba062): no approvers beside the button, the button on a browser without a platform authenticator, no
 * removals passed to the queue, and a lapsed ask or the limit said after "Enrolled on this device, but the registry did
 * not record it" (the limit as "try again").
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({
  localCred: null as string | null,
  devices: [] as any[],
  platform: true as boolean | 'throws',
  pending: vi.fn(),
  enroll: vi.fn(),
  serverEnrol: null as any,
  sign: vi.fn(),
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
  const serverEnrol = ref({ state: 'idle', note: '' })
  h.serverEnrol = serverEnrol
  return {
    usePocketLock: () => ({ enabled: ref(true), enroll: h.enroll, disable: vi.fn(() => ({ ok: true })), verify: vi.fn(), serverEnrol }),
    pocketCredentialId: () => h.localCred, noteConfirmKey: vi.fn(), forgetConfirmKey: vi.fn(),
  }
})
vi.mock('@/services/api/liability', () => ({
  liabilityApi: new Proxy({}, { get: (_t, k: string) => (k === 'pendingChallenges' ? h.pending : vi.fn().mockResolvedValue({})) }),
}))
vi.mock('@/services/api/devicePush', () => ({
  devicePushApi: { listMine: vi.fn(async () => ({ devices: h.devices, total: h.devices.length })) },
}))
vi.mock('@/composables/useDeviceSigner', () => ({
  useDeviceSigner: () => ({
    supported: true,
    platformAvailable: vi.fn(async () => { if (h.platform === 'throws') throw new Error('no'); return h.platform }),
    sign: h.sign,
  }),
}))
vi.mock('vue-router', () => ({ useRoute: () => ({ query: {}, path: '/pocket/approvals' }), useRouter: () => ({ push: vi.fn(), replace: vi.fn() }) }))
vi.mock('@/composables/useRegistryConfig', () => ({ loadRegistryConfig: vi.fn(async () => ({})) }))
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))
import PocketApprovals from './PocketApprovals.vue'

const DecisionQueueStub = { name: 'DecisionQueue', props: ['variant', 'signWith', 'signReady', 'signBlocked', 'ownDeviceRef',
  'ownDeviceCode', 'approvers', 'removals'], template: '<div data-testid="dq-stub" />' }
const opts = { global: { stubs: { Icon: true, DecisionQueue: DecisionQueueStub, ConfirmActionModal: true, Teleport: true, teleport: true,
  RouterLink: true, PocketChatApprovals: true } } }
async function open() {
  const w = mount(PocketApprovals, opts)
  await flushPromises()
  await new Promise((r) => setTimeout(r, 0))
  await flushPromises()
  return w
}
const DESK = { id: 5, label: 'Office desk', form: 'desk', webauthn_credential_id: 'DESK', webauthn_enrolled: true,
  removal: { id: 'rm_1', kind: 'by_code', via: 'totp', requested_at: '2026-12-11T10:00:00Z', due_at: '2026-12-12T10:00:00Z' } }
const PHONE = { id: 6, label: 'Pixel 9', platform: 'android', webauthn_credential_id: 'P9', webauthn_enrolled: true }

/** V0687 87-FP: a device whose app has no note of a key, on an account that has enrolled keys, looks for its own before
 *  enrolling is offered: here the browser answers that none of the account's keys is on this device. */
async function noneAnswers(w: ReturnType<typeof mount>) {
  await w.find('[data-testid="pa-look"]').trigger('click')
  await flushPromises()
  await new Promise((r) => setTimeout(r, 0))
  await flushPromises()
}

describe("Pocket's Approvals, beside Enable signing", () => {
  beforeEach(() => {
    h.sign.mockReset().mockRejectedValue(Object.assign(new Error('not allowed'), { name: 'NotAllowedError' }))
    h.localCred = null
    h.devices = [DESK, PHONE]
    h.platform = true
    h.pending.mockReset().mockResolvedValue({ challenges: [], count: 0 })
  })

  it('names the enrolled devices that approve this one, with what, and that each ask counts', async () => {
    const w = await open()
    // the look comes first, and the text about the other devices is not said until nothing was found
    expect(w.find('[data-testid="pa-enrol"]').exists()).toBe(false)
    expect(w.find('[data-testid="pa-enrol-approvers"]').exists()).toBe(false)
    await noneAnswers(w)
    expect(w.find('[data-testid="pa-enrol"]').exists()).toBe(true)
    const note = w.find('[data-testid="pa-enrol-approvers"]')
    expect(note.exists()).toBe(true)
    expect(note.text()).toContain("one of your enrolled devices to approve it, with that device's fingerprint or screen lock")
    expect(note.text()).toContain('Office desk (desk), Pixel 9 (phone)')
    expect(note.text()).toContain('Each ask counts toward an hourly limit.')
    w.unmount()
  })

  it('an account with no enrolled device: no approvers to name (its first device is added without them)', async () => {
    h.devices = []
    const w = await open()
    expect(w.find('[data-testid="pa-enrol"]').exists()).toBe(true)
    expect(w.find('[data-testid="pa-enrol-approvers"]').exists()).toBe(false)
    w.unmount()
  })

  it('a browser with no fingerprint or screen lock: no Enable signing, and where to confirm instead', async () => {
    h.platform = false
    const w = await open()
    expect(w.find('[data-testid="pa-enrol"]').exists()).toBe(false)
    expect(w.find('[data-testid="pa-enrol-approvers"]').exists()).toBe(false)
    expect(w.find('[data-testid="pa-no-platform"]').text()).toContain('Confirm decisions on one of your enrolled devices.')
    w.unmount()
  })

  it('a browser that will not say keeps the button (it asks at the press, as before)', async () => {
    h.platform = 'throws'
    const w = await open()
    await noneAnswers(w)
    expect(w.find('[data-testid="pa-enrol"]').exists()).toBe(true)
    expect(w.find('[data-testid="pa-no-platform"]').exists()).toBe(false)
    w.unmount()
  })

  it('the queue is given the waiting removals with the devices, for the time left beside its way out', async () => {
    const w = await open()
    const removals = w.findComponent(DecisionQueueStub).props('removals') as any[]
    expect(removals.map((r) => r.id)).toEqual(['rm_1'])
    expect(removals[0].dueAt).toBe('2026-12-12T10:00:00Z')
    w.unmount()
  })
})

describe('after a press of Enable signing: what the registry answered', () => {
  beforeEach(() => {
    h.sign.mockReset().mockRejectedValue(Object.assign(new Error('not allowed'), { name: 'NotAllowedError' }))
    h.localCred = null
    h.devices = [DESK, PHONE]
    h.platform = true
    h.pending.mockReset().mockResolvedValue({ challenges: [], count: 0 })
    h.serverEnrol.value = { state: 'idle', note: '' }
  })
  const answered = (state: string, note: string) =>
    h.enroll.mockReset().mockImplementation(async () => { h.serverEnrol.value = { state, note }; return true })
  async function press() {
    const w = await open()
    await noneAnswers(w)
    await w.find('[data-testid="pa-enrol"]').trigger('click')
    await flushPromises()
    return w
  }

  it.each([
    ['timed_out', "This device's ask lapsed: no enrolled device approved it while the ask was open. Enrol again to ask "
      + 'once more; each ask counts toward an hourly limit.'],
    ['limited', 'Your enrolled devices were asked about new devices as often as an hour allows. This device can ask again '
      + 'at 17:19.'],
  ])('%s: said in its own words, never as "Enrolled on this device"', async (state, note) => {
    answered(state, note)
    const w = await press()
    expect(w.find('.pa-confirm-msg').text()).toBe(note)
    w.unmount()
  })

  it('another refusal still says this device holds a key the registry did not record (unchanged)', async () => {
    answered('refused', 'The registry refused this device.')
    const w = await press()
    expect(w.find('.pa-confirm-msg').text())
      .toBe('Enrolled on this device, but the registry did not record it: The registry refused this device.')
    w.unmount()
  })
})
