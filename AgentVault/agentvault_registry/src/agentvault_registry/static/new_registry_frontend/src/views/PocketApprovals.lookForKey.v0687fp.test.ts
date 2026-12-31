/**
 * V0687 87-FP (A3, A5): Pocket's Approvals offers "look for this device's key" first, with one fingerprint, where the
 * app's note of the key is missing or names a key the registry does not honour while the account has enrolled keys.
 * Enrolling (and the text about other devices) comes only after nothing answered, and the text says so for this web
 * address, never that the phone has no key.
 * BASE (6b7221f3d): such a device read "holds no key" (or "a key the registry has not recorded") and was offered to enrol
 * a second key at once.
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
  pendingCred: null as any,
  sign: vi.fn(),
  noted: vi.fn(),
  forgot: vi.fn(),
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
  const serverEnrol = ref({ state: 'idle', note: '' })
  h.serverEnrol = serverEnrol
  const pendingCredentialId = ref<string | null>(null)
  h.pendingCred = pendingCredentialId
  return {
    usePocketLock: () => ({ enabled: ref(true), enroll: h.enroll, disable: vi.fn(() => ({ ok: true })), verify: vi.fn(), serverEnrol, pendingCredentialId }),
    pocketCredentialId: () => h.localCred, noteConfirmKey: (id: string) => h.noted(id), forgetConfirmKey: () => h.forgot(),
  }
})
vi.mock('@/services/api/liability', () => ({
  liabilityApi: new Proxy({}, { get: (_t, k: string) => (k === 'pendingChallenges' ? h.pending : k === 'revokeDeviceKey' ? h.revoke : vi.fn().mockResolvedValue({})) }),
}))
vi.mock('@/services/api/devicePush', () => ({
  devicePushApi: { listMine: vi.fn(async () => { if (!h.devices) throw Object.assign(new Error('502'), { response: { status: 502 } }); return { devices: h.devices, total: h.devices.length } }) },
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
import { deviceAddTail, matchCode } from '@/services/cockpit/deviceKey'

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


const answer = (id: string) => ({ credential_id: id, authenticator_data: 'ad', client_data_json: 'cd', signature: 'sig' })
const notAllowed = () => Object.assign(new Error('x'), { name: 'NotAllowedError' })
const look = async (w: ReturnType<typeof mount>) => {
  await w.find('[data-testid="pa-look"]').trigger('click')
  await flushPromises()
  await new Promise((r) => setTimeout(r, 0))
  await flushPromises()
}
const queue = (w: ReturnType<typeof mount>) => w.findComponent(DecisionQueueStub)

beforeEach(() => {
  h.sign.mockReset().mockRejectedValue(notAllowed())
  h.noted.mockReset().mockImplementation((id: string) => { h.localCred = id })
  h.forgot.mockReset()
  h.localCred = null
  h.devices = [DESK, PHONE]
  h.platform = true
  h.pending.mockReset().mockResolvedValue({ challenges: [], count: 0 })
  h.serverEnrol.value = { state: 'idle', note: '' }
  h.revoke.mockReset().mockResolvedValue({})
  h.pendingCred.value = null
})

describe('the look comes first', () => {
  it.each([['no note', null], ['a note naming a key nobody honours', 'MADE_NEVER_RECORDED']])('%s, the account has enrolled keys: one button, no enrolling, no text about other devices', async (_n, note) => {
    h.localCred = note
    const w = await open()
    expect(w.find('[data-testid="pa-key-findable"]').exists()).toBe(true)
    expect(w.find('[data-testid="pa-look"]').text()).toContain("Look for this device's key")
    expect(w.find('[data-testid="pa-enrol"]').exists()).toBe(false)
    expect(w.find('[data-testid="pa-enrol-approvers"]').exists(), 'said only when nothing was found').toBe(false)
    expect(w.text()).not.toContain('holds no key')
    expect(queue(w).props('signReady'), 'the queue lets the press look, in the same fingerprint').toBe(true)
    w.unmount()
  })

  it('a key found: noted again, said, and this device signs here (read again from the registry)', async () => {
    h.sign.mockResolvedValue(answer('P9'))
    const w = await open()
    await look(w)
    expect(h.noted).toHaveBeenCalledWith('P9')
    expect(h.sign).toHaveBeenCalledTimes(1)
    expect(h.sign.mock.calls[0][1]).toEqual(['DESK', 'P9'])
    expect(w.find('.pa-confirm-msg').text()).toContain("Found this device's key")
    expect(w.find('[data-testid="pa-key-enrolled"]').exists()).toBe(true)
    expect(w.find('[data-testid="pa-look"]').exists()).toBe(false)
    expect(queue(w).props('signReady')).toBe(true)
    w.unmount()
  })

  it('none answered: said for this web address, enrolling and the other devices offered now, look again stays', async () => {
    const w = await open()
    await look(w)
    expect(h.noted).not.toHaveBeenCalled()
    const said = w.find('[data-testid="pa-key-notfound"]').text()
    expect(said).toContain('for this web address')
    expect(said).toContain('another address')
    expect(said).not.toMatch(/has no key|holds no key/)
    expect(w.find('[data-testid="pa-look"]').text()).toContain('Look again')
    expect(w.find('[data-testid="pa-enrol"]').exists()).toBe(true)
    expect(w.find('[data-testid="pa-enrol-approvers"]').text()).toContain('Office desk (desk), Pixel 9 (phone)')
    expect(queue(w).props('signReady')).toBe(false)
    expect(String(queue(w).props('signBlocked'))).toContain('for this web address')
    w.unmount()
  })

  it('looking again after a cancelled fingerprint can still find it', async () => {
    const w = await open()
    await look(w)
    h.sign.mockReset().mockResolvedValue(answer('DESK'))
    await look(w)
    expect(h.noted).toHaveBeenCalledWith('DESK')
    expect(w.find('[data-testid="pa-key-enrolled"]').exists()).toBe(true)
    w.unmount()
  })

  it('the account has no enrolled key at all: nothing to look for, enrolling is the offer', async () => {
    h.devices = []
    const w = await open()
    expect(w.find('[data-testid="pa-look"]').exists()).toBe(false)
    expect(w.find('[data-testid="pa-enrol"]').exists()).toBe(true)
    w.unmount()
  })

  it('a browser with no fingerprint or screen lock holds no key to look for', async () => {
    h.platform = false
    const w = await open()
    expect(w.find('[data-testid="pa-look"]').exists()).toBe(false)
    w.unmount()
  })

  it('an enrolment that waits for another device\'s approval is an enrolment, not a key to look for', async () => {
    h.localCred = 'NEW_KEY_WAITING'
    h.serverEnrol.value = { state: 'waiting_device', note: 'Approve this new device' }
    const w = await open()
    expect(w.find('[data-testid="pa-look"]').exists()).toBe(false)
    expect(w.find('[data-testid="pa-key-unregistered"]').exists()).toBe(true)
    w.unmount()
  })
})

describe('the note and what Approvals says about it', () => {
  it('a browser that would not keep the note: "found" is said only as far as it is true', async () => {
    h.noted.mockReset()    // the write did not take
    h.sign.mockResolvedValue(answer('P9'))
    const w = await open()
    await look(w)
    expect(w.find('.pa-confirm-msg').text()).toContain('would not keep a note')
    expect(w.find('.pa-confirm-msg').text()).not.toContain('It is noted again')
    w.unmount()
  })

  it('while a new key waits for an enrolled device, the code and the pending approval that are this device\'s own are the NEW key\'s, not the note\'s', async () => {
    h.localCred = 'P9'                       // the note still names the key the registry honours
    h.pendingCred.value = 'FRESHKEY'
    h.serverEnrol.value = { state: 'waiting_device', note: 'Approve this new device on one of your enrolled devices' }
    const w = await open()
    const [code, noted, tail] = await Promise.all([matchCode('FRESHKEY'), matchCode('P9'), deviceAddTail('FRESHKEY')])
    // both come from a digest that answers in its own time (longer on a full machine): wait for the values, not for a moment
    await vi.waitFor(() => {
      expect(queue(w).props('ownDeviceCode')).toBe(code)
      expect(queue(w).props('ownDeviceRef')).toBe(tail)
    })
    expect(queue(w).props('ownDeviceCode')).not.toBe(noted)
    w.unmount()
  })

  it('with nothing pending the code is the note\'s, as before', async () => {
    h.localCred = 'P9'
    const w = await open()
    const code = await matchCode('P9')
    await vi.waitFor(() => expect(queue(w).props('ownDeviceCode')).toBe(code))
    w.unmount()
  })
})

describe('the queue signs through the one function', () => {
  const press = (w: ReturnType<typeof mount>) => (queue(w).props('signWith') as (hash: string) => Promise<any>)('ab12')

  it('a note that names the honoured key signs with it (as before)', async () => {
    h.localCred = 'P9'
    h.sign.mockResolvedValue(answer('P9'))
    const w = await open()
    expect(await press(w)).toMatchObject({ device_id: 6, credential_id: 'P9' })
    expect(h.sign).toHaveBeenCalledWith('ab12', 'P9')
    w.unmount()
  })

  it('a missing note: the press looks among the account\'s keys with the real challenge and signs in the same fingerprint', async () => {
    h.sign.mockResolvedValue(answer('DESK'))
    const w = await open()
    expect(await press(w)).toMatchObject({ device_id: 5, credential_id: 'DESK' })
    expect(h.sign).toHaveBeenCalledWith('ab12', ['DESK', 'P9'], { internalOnly: true })
    expect(h.noted).toHaveBeenCalledWith('DESK')
    w.unmount()
  })

  it('none answers: the queue is given null (a state it renders), and the banner turns to "none found for this address"', async () => {
    const w = await open()
    expect(await press(w)).toBe(null)
    await flushPromises()
    expect(w.find('[data-testid="pa-key-notfound"]').exists()).toBe(true)
    w.unmount()
  })

  it('a list of devices that could not be read throws to the queue, which says so (never "no key")', async () => {
    const w = await open()
    h.devices = null as any
    await expect(press(w)).rejects.toBeTruthy()
    w.unmount()
  })
})

describe('enrolling and revoking', () => {
  it('a key this device already held is taken up again: said so, not "enrolled"', async () => {
    h.devices = [DESK]
    h.sign.mockRejectedValue(notAllowed())
    h.enroll.mockReset().mockImplementation(async () => { h.serverEnrol.value = { state: 'found', note: '' }; return true })
    const w = await open()
    await look(w)
    await w.find('[data-testid="pa-enrol"]').trigger('click')
    await flushPromises()
    expect(w.find('.pa-confirm-msg').text()).toContain('already held one of your account')
    expect(w.find('.pa-confirm-msg').text()).toContain('no second key was made')
    w.unmount()
  })

  it('revoking this device\'s key forgets it as the confirmation key', async () => {
    h.localCred = 'P9'
    const w = await open()
    await w.find('[data-testid="pa-revoke"]').trigger('click')
    await flushPromises()
    expect(h.revoke).toHaveBeenCalledWith(6)
    expect(h.forgot).toHaveBeenCalledTimes(1)
    w.unmount()
  })
})
