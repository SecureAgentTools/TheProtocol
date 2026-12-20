import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

/**
 * V0687 87-FP: the removal dialog (cancelling a waiting device removal; Pocket Frame's removal dialog is the same component and the
 * same composable) on a device that holds NO key of an account whose key is on a phone, through the real composable and signer.
 * Before the look and after one that found nothing it reads that the phone can confirm it too, with the door to Approvals; once
 * the key is found, this device only; a browser that says it has no platform authenticator gets the dialog it had before.
 * BASE (the part A commit 9991cf794): a computer whose account's key is on a phone read only "Confirm with this device", and a
 * browser with no fingerprint reader or screen lock was told "Confirm it here with your fingerprint".
 */
const h = vi.hoisted(() => ({ cancel: vi.fn(), platform: true, note: null as string | null, devices: [] as any[], sign: vi.fn(), approve: vi.fn(), noted: vi.fn() }))
vi.mock('@/services/api/liability', () => ({
  liabilityApi: { cancelDeviceRemoval: (...a: unknown[]) => h.cancel(...a), approveChallenge: (...a: unknown[]) => h.approve(...a),
                  pendingChallenges: vi.fn(async () => ({ challenges: [{ id: 'lch_c' }] })) },
}))
vi.mock('@/composables/useDeviceSigner', () => ({ useDeviceSigner: () => ({ supported: true, platformAvailable: async () => h.platform, sign: (...a: unknown[]) => h.sign(...a) }) }))
vi.mock('@/composables/usePocketLock', () => ({ pocketCredentialId: () => h.note, noteConfirmKey: (i: string) => h.noted(i), forgetConfirmKey: vi.fn() }))
vi.mock('@/services/api/devicePush', () => ({ devicePushApi: { listMine: vi.fn(async () => ({ devices: h.devices })) } }))
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))

import WaitingRemovals from './WaitingRemovals.vue'
import type { RemovalGroup } from '@/services/cockpit/deviceKey'

const DAY = 86_400_000
const REMOVAL: RemovalGroup = { id: 'drm_a', kind: 'revoke_key', via: 'totp', requestedAt: new Date().toISOString(),
  dueAt: new Date(Date.now() + DAY).toISOString(), devices: [{ id: 5, name: 'Phone A' }] }
const PHONE = { id: 7, webauthn_credential_id: 'P9', webauthn_enrolled: true }
const stepUp = () => Object.assign(new Error('428'), { response: { status: 428, data: { error: 'step_up_required', step_up: {
  reason: 'waiting for an enrolled device', challenge_id: 'lch_c', challenge_hash: 'cc', methods: ['device'],
  expires_at: new Date(Date.now() + 120_000).toISOString(), facts: { action: 'device_removal.cancel' } } } } })
const answer = (id: string) => ({ credential_id: id, authenticator_data: 'a', client_data_json: 'j', signature: 's' })
const has = (w: any, id: string) => w.find(`[data-testid="${id}"]`).exists()

async function openDialog() {
  const w = mount(WaitingRemovals, { props: { removals: [REMOVAL] }, global: { stubs: { Icon: true, Teleport: true, teleport: true } } })
  await w.find('[data-testid="wr-cancel-drm_a"]').trigger('click')
  await flushPromises()
  expect(has(w, 'stepup-confirm')).toBe(true)
  return w
}

describe('the removal dialog on a device that holds no key', () => {
  beforeEach(() => {
    h.cancel.mockReset().mockRejectedValueOnce(stepUp()).mockResolvedValue({ cancelled: true, removal_id: 'drm_a' })
    h.platform = true; h.note = null; h.devices = [PHONE]
    h.sign.mockReset(); h.approve.mockReset().mockResolvedValue({ status: 'approved' }); h.noted.mockReset()
  })

  it('before the look: the look, the button AND the line that the phone can confirm it, with the door to Approvals', async () => {
    const w = await openDialog()
    expect(has(w, 'stepup-look')).toBe(true)
    expect(has(w, 'stepup-sign-here')).toBe(true)
    expect(w.find('[data-testid="stepup-phone"]').text()).toContain('On your phone: open Pocket, then Approvals')
    expect(has(w, 'stepup-approvals-door')).toBe(true)
    w.unmount()
  })

  it('after a look that found nothing: enrol in Approvals is said, the door is there, and the phone can still confirm it', async () => {
    h.sign.mockRejectedValue(Object.assign(new Error('x'), { name: 'NotAllowedError' }))
    const w = await openDialog()
    await w.find('[data-testid="stepup-sign-here"]').trigger('click')
    await flushPromises()
    const said = w.find('[data-testid="stepup-error"]').text()
    expect(said).toContain('enrol this device in Approvals')
    expect(said).not.toContain('enrol this device here')
    expect(has(w, 'stepup-approvals-door')).toBe(true)
    expect(has(w, 'stepup-phone')).toBe(true)
    expect(has(w, 'stepup-sign-here')).toBe(true)
    expect(h.cancel, 'the cancel was not sent').toHaveBeenCalledTimes(1)
    w.unmount()
  })

  it('once the key is found: the cancel is sent with the approval, the dialog is gone', async () => {
    h.sign.mockResolvedValue(answer('P9'))
    const w = await openDialog()
    await w.find('[data-testid="stepup-sign-here"]').trigger('click')
    await flushPromises()
    expect(h.cancel).toHaveBeenLastCalledWith('drm_a', { challenge_id: 'lch_c' })
    expect(has(w, 'stepup-confirm')).toBe(false)
    w.unmount()
  })

  it('a device whose note names the honoured key: this device only', async () => {
    h.note = 'P9'
    const w = await openDialog()
    expect(has(w, 'stepup-sign-here')).toBe(true)
    expect(has(w, 'stepup-phone')).toBe(false)
    expect(has(w, 'stepup-approvals-door')).toBe(false)
    w.unmount()
  })

  it('a browser with no platform authenticator: no look and no fingerprint claim; the phone\'s way and the door (the dialog on main)', async () => {
    h.platform = false
    const w = await openDialog()
    expect(has(w, 'stepup-sign-here')).toBe(false)
    expect(w.text()).not.toContain('Confirm it here with your fingerprint')
    expect(has(w, 'stepup-phone')).toBe(true)
    expect(has(w, 'stepup-approvals-door')).toBe(true)
    expect(h.sign).not.toHaveBeenCalled()
    w.unmount()
  })
})
