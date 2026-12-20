import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

/**
 * V0687 87-FP: a room's confirmation on a device that holds NO key (an account whose key is on another device), through the real
 * composable and signer; only the browser, the account's device list and the network are doubles.
 * Before the look and after one that found nothing the dialog shows both ways: the button that looks here, and the phone's line
 * with the button to Approvals (where this device enrols). Once the key is found: this device only. A browser that says it has no
 * platform authenticator is not offered a look: the dialog it had before (the phone's way and the door).
 * BASE (the part A commit 9991cf794): such a device saw only "Confirm with this device"; after a look that found nothing there was
 * no way to Approvals in the dialog.
 */
const h = vi.hoisted(() => ({
  chat: {} as Record<string, ReturnType<typeof vi.fn>>,
  platform: true, note: null as string | null, devices: [] as any[], sign: vi.fn(), approve: vi.fn(), noted: vi.fn(),
}))
vi.mock('@/services/api/chat', () => ({ chatApi: new Proxy({}, { get: (_t, k: string) => (h.chat[k] ??= vi.fn().mockResolvedValue({})) }) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { id: 6 } }) }))
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))
vi.mock('@/services/api/liability', () => ({ liabilityApi: { pendingChallenges: vi.fn().mockResolvedValue({ challenges: [] }), approveChallenge: (...a: unknown[]) => h.approve(...a) } }))
vi.mock('@/composables/useDeviceSigner', () => ({ useDeviceSigner: () => ({ supported: true, platformAvailable: async () => h.platform, sign: (...a: unknown[]) => h.sign(...a) }) }))
vi.mock('@/composables/usePocketLock', () => ({ pocketCredentialId: () => h.note, noteConfirmKey: (i: string) => h.noted(i), forgetConfirmKey: vi.fn() }))
vi.mock('@/services/api/devicePush', () => ({ devicePushApi: { listMine: vi.fn(async () => ({ devices: h.devices })) } }))

import OurChatApprovals from './OurChatApprovals.vue'

const PHONE = { id: 7, webauthn_credential_id: 'P9', webauthn_enrolled: true }
const item = {
  id: 'apr_1', conversation_id: 'room1', status: 'pending', title: 'Roll the release', unlocks: 'the production roll',
  requester: { agent_did: 'did:theprotocol:eu:00000000aaaaaa', name: 'session-release' },
  created_at: new Date(Date.now() - 60_000).toISOString(), expires_at: new Date(Date.now() + 3_600_000).toISOString(),
}
const stepUp428 = () => Object.assign(new Error('428'), { status: 428, body: { error: 'step_up_required', step_up: {
  reason: 'presence', challenge_id: 'lch_7', challenge_hash: 'ab12', ttl_seconds: 120, expires_at: new Date(Date.now() + 120_000).toISOString(),
  methods: ['device'], facts: { action: 'Approve a request in this room', title: 'Roll the release' } } } })
const answer = (id: string) => ({ credential_id: id, authenticator_data: 'a', client_data_json: 'j', signature: 's' })
const has = (w: any, id: string) => w.find(`[data-testid="${id}"]`).exists()

async function openDialog() {
  const w = mount(OurChatApprovals, { props: { conversationId: 'room1', token: 'dev-tok', inPocket: true }, global: { stubs: { Icon: true, teleport: true, Teleport: true } } })
  await flushPromises()
  await w.find('[data-testid="oca-approve-apr_1"]').trigger('click')
  await flushPromises()
  expect(has(w, 'stepup-confirm'), 'the room asks for a confirmation').toBe(true)
  return w
}

describe('a room\'s confirmation on a device that holds no key', () => {
  beforeEach(() => {
    h.chat = {}
    h.chat.listApprovals = vi.fn().mockResolvedValue({ items: [item], can_decide: true, presence: 'all' })
    h.chat.decideApprovals = vi.fn().mockRejectedValueOnce(stepUp428()).mockResolvedValue({ results: [] })
    h.platform = true; h.note = null; h.devices = [PHONE]
    h.sign.mockReset(); h.approve.mockReset().mockResolvedValue({ status: 'approved' }); h.noted.mockReset()
    sessionStorage.clear()
  })

  it('before the look: the look, the button AND the phone\'s line with the button to Approvals (BASE: only the button)', async () => {
    const w = await openDialog()
    expect(has(w, 'stepup-look')).toBe(true)
    expect(has(w, 'stepup-sign-here')).toBe(true)
    expect(w.find('[data-testid="stepup-phone"]').text()).toContain('On your phone: open Pocket, then Approvals')
    expect(w.find('[data-testid="stepup-approvals-door"]').attributes('href')).toBe('#/pocket/approvals')
    w.unmount()
  })

  it('after a look that found nothing: the sentence says to enrol in Approvals, and both ways stay', async () => {
    h.sign.mockRejectedValue(Object.assign(new Error('x'), { name: 'NotAllowedError' }))
    const w = await openDialog()
    await w.find('[data-testid="stepup-sign-here"]').trigger('click')
    await flushPromises()
    expect(h.sign).toHaveBeenCalledWith('ab12', ['P9'], { internalOnly: true })
    const said = w.find('[data-testid="stepup-error"]').text()
    expect(said).toContain('None of your account\'s keys answered')
    expect(said).toContain('enrol this device in Approvals')
    expect(said).not.toContain('enrol this device here')
    expect(has(w, 'stepup-sign-here'), 'the person may look again').toBe(true)
    expect(has(w, 'stepup-approvals-door'), 'and may enrol in Approvals').toBe(true)
    expect(has(w, 'stepup-phone')).toBe(true)
    expect(h.chat.decideApprovals, 'nothing was decided').toHaveBeenCalledTimes(1)
    w.unmount()
  })

  it('once the key is found and the decision sent, the dialog is gone; the key is noted for next time', async () => {
    h.sign.mockResolvedValue(answer('P9'))
    const w = await openDialog()
    await w.find('[data-testid="stepup-sign-here"]').trigger('click')
    await flushPromises()
    expect(h.noted).toHaveBeenCalledWith('P9')
    expect(h.approve).toHaveBeenCalledWith('lch_7', { device_id: 7, ...answer('P9') })
    expect(h.chat.decideApprovals.mock.calls[1][2]).toMatchObject({ decision: 'approve', challenge_id: 'lch_7' })
    expect(has(w, 'stepup-confirm')).toBe(false)
    w.unmount()
  })

  it('a device whose note names the honoured key: this device only, as before', async () => {
    h.note = 'P9'
    const w = await openDialog()
    expect(has(w, 'stepup-here')).toBe(true)
    expect(has(w, 'stepup-look')).toBe(false)
    expect(has(w, 'stepup-sign-here')).toBe(true)
    expect(has(w, 'stepup-phone')).toBe(false)
    expect(has(w, 'stepup-approvals-door')).toBe(false)
    w.unmount()
  })

  it('a browser with no platform authenticator is offered no look: the phone\'s way and the door, no button (the dialog on main)', async () => {
    h.platform = false
    const w = await openDialog()
    expect(has(w, 'stepup-sign-here')).toBe(false)
    expect(has(w, 'stepup-look')).toBe(false)
    expect(w.text()).not.toContain('with your fingerprint')
    expect(has(w, 'stepup-phone')).toBe(true)
    expect(has(w, 'stepup-approvals-door')).toBe(true)
    expect(h.sign, 'no fingerprint prompt was raised').not.toHaveBeenCalled()
    w.unmount()
  })
})
