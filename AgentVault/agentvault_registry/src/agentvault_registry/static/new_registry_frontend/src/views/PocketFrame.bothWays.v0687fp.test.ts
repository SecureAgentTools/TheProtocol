import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0687 87-FP: Pocket Frame's removal dialog (removing a device that holds a signing key) on a device that holds NO key of an
 * account whose key is on a phone, through the real composable and signer. Before the look and after one that found nothing the
 * dialog reads that the phone can confirm it too, with the door to Approvals; once the key is found, this device only; a browser
 * that says it has no platform authenticator gets the dialog it had before.
 * BASE (the part A commit 9991cf794): a computer whose account's key is on a phone read only "Confirm with this device", and a
 * browser with no fingerprint reader or screen lock was told "Confirm it here with your fingerprint".
 */
const h = vi.hoisted(() => ({ listMine: vi.fn(), remove: vi.fn(), platform: true, note: null as string | null, sign: vi.fn(), approve: vi.fn(), noted: vi.fn() }))
vi.mock('@/composables/useCockpitBus', () => ({ useCockpitBus: () => {} }))
vi.mock('@/services/api/developer', () => ({ developerApi: { createApiKey: vi.fn() } }))
vi.mock('@/services/api/devicePush', () => ({
  devicePushApi: { getConfig: vi.fn().mockResolvedValue({}), listMine: (...a: unknown[]) => h.listMine(...a), remove: (...a: unknown[]) => h.remove(...a) },
  randomNtfyTopic: () => 'pf-topic',
}))
vi.mock('@/services/api/liability', () => ({ liabilityApi: { approveChallenge: (...a: unknown[]) => h.approve(...a), pendingChallenges: vi.fn().mockResolvedValue({ challenges: [] }) } }))
vi.mock('@/composables/useDeviceSigner', () => ({ useDeviceSigner: () => ({ supported: true, platformAvailable: async () => h.platform, sign: (...a: unknown[]) => h.sign(...a) }) }))
vi.mock('@/composables/usePocketLock', async (orig) => ({ ...(await orig<any>()), pocketCredentialId: () => h.note, noteConfirmKey: (i: string) => h.noted(i), forgetConfirmKey: vi.fn() }))
vi.mock('qrcode', () => ({ default: { toCanvas: vi.fn() } }))
vi.mock('@/composables/useFrames', async () => {
  const { ref } = await import('vue')
  return { useFrames: () => ({ localCurrency: ref('ECU') }) }
})

import PocketFrame from './PocketFrame.vue'

const DESK = { id: 5, platform: 'web', rail: 'local', target: 'device:aa', label: 'Chrome on Linux', enabled: true }
const PHONE = { id: 7, platform: 'web', rail: 'local', target: 'device:bb', label: 'Pixel', enabled: true, webauthn_credential_id: 'P9', webauthn_enrolled: true }
const stepUp = () => Object.assign(new Error('428'), { response: { status: 428, data: { error: 'step_up_required', step_up: {
  reason: 'this device holds a signing key', challenge_id: 'lch_rm1', challenge_hash: 'ab', methods: ['device'],
  expires_at: new Date(Date.now() + 120_000).toISOString(), facts: { action: 'device_key_remove' } } } } })
const answer = (id: string) => ({ credential_id: id, authenticator_data: 'a', client_data_json: 'j', signature: 's' })
const has = (w: any, id: string) => w.find(`[data-testid="${id}"]`).exists()
const stubs = { Icon: true, ReadFailedNotice: true, teleport: true, Teleport: true,
  ConfirmActionModal: { name: 'ConfirmActionModal', props: ['show', 'message'], emits: ['confirm', 'close'], template: '<div data-testid="cam" />' } }

async function openDialog() {
  const w = mount(PocketFrame, { global: { stubs } })
  await flushPromises()
  await w.find('button[title="Remove device"]').trigger('click')
  await flushPromises()
  w.findComponent({ name: 'ConfirmActionModal' }).vm.$emit('confirm')
  await flushPromises()
  expect(has(w, 'stepup-confirm'), 'the console asks').toBe(true)
  return w
}

describe('Pocket Frame\'s removal dialog on a device that holds no key', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    h.listMine.mockReset().mockResolvedValue({ devices: [DESK, PHONE] })
    h.remove.mockReset().mockRejectedValueOnce(stepUp()).mockResolvedValue({ ok: true, id: 5 })
    h.platform = true; h.note = null
    h.sign.mockReset(); h.approve.mockReset().mockResolvedValue({ status: 'approved' }); h.noted.mockReset()
  })

  it('before the look: the look, the button AND the line that the phone can confirm it, with the door to Approvals', async () => {
    const w = await openDialog()
    expect(has(w, 'stepup-look')).toBe(true)
    expect(has(w, 'stepup-sign-here')).toBe(true)
    expect(w.find('[data-testid="stepup-phone"]').text()).toContain('On your phone: open Pocket, then Approvals')
    expect(w.find('[data-testid="stepup-approvals-door"]').attributes('href')).toBe('#/pocket/approvals')
    w.unmount()
  })

  it('after a look that found nothing: enrol in Approvals is said, the door and the phone\'s line stay, and nothing was removed', async () => {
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
    expect(h.remove, 'the removal was not sent again').toHaveBeenCalledTimes(1)
    w.unmount()
  })

  it('once the key is found: the removal is sent with the approval and the dialog is gone', async () => {
    h.sign.mockResolvedValue(answer('P9'))
    const w = await openDialog()
    await w.find('[data-testid="stepup-sign-here"]').trigger('click')
    await flushPromises()
    expect(h.remove).toHaveBeenLastCalledWith(5, { challenge_id: 'lch_rm1' })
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

  it('a browser with no platform authenticator: no look, no fingerprint claim; the phone\'s way and the door', async () => {
    h.platform = false
    const w = await openDialog()
    expect(has(w, 'stepup-sign-here')).toBe(false)
    expect(w.text()).not.toContain('with your fingerprint')
    expect(has(w, 'stepup-phone')).toBe(true)
    expect(has(w, 'stepup-approvals-door')).toBe(true)
    expect(h.sign).not.toHaveBeenCalled()
    w.unmount()
  })
})
