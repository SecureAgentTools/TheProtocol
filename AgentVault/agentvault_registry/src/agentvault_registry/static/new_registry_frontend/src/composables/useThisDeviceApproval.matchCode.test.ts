import { beforeEach, describe, expect, it, vi } from 'vitest'

/**
 * V0683 83-DW: a prompt matched to the screen that asked it (a device removal's) is approved with that screen's code.
 * When the asking device confirms it itself, it sends the code it was given along with its signature; other prompts go
 * as before, with no code.
 * BASE (4b8942a6a): the signature went alone, so the registry refused this device's own removal prompt.
 */
const h = vi.hoisted(() => ({ approve: vi.fn(), sign: vi.fn() }))
vi.mock('@/composables/useDeviceSigner', () => ({ useDeviceSigner: () => ({ supported: true, sign: h.sign }) }))
vi.mock('@/composables/usePocketLock', () => ({ pocketCredentialId: () => 'C1', noteConfirmKey: vi.fn(), forgetConfirmKey: vi.fn() }))
vi.mock('@/services/api/devicePush', () => ({
  devicePushApi: { listMine: vi.fn(async () => ({ devices: [{ id: 7, webauthn_credential_id: 'C1', webauthn_enrolled: true }] })) },
}))
vi.mock('@/services/api/liability', () => ({ liabilityApi: { approveChallenge: h.approve } }))

import { useThisDeviceApproval } from './useThisDeviceApproval'

const assertion = { credential_id: 'C1', authenticator_data: 'a', client_data_json: 'j', signature: 's' }
const challenge = (facts: Record<string, unknown>) => ({
  reason: 'waiting for an enrolled device', challengeId: 'lch_rm', challengeHash: 'hh', facts,
  expiresAt: new Date(Date.now() + 120_000).toISOString(), ttlSeconds: 120, methods: ['device'], how: null,
}) as any

describe("this device's approval of a prompt it asked", () => {
  beforeEach(() => {
    h.approve.mockReset().mockResolvedValue({ status: 'approved' })
    h.sign.mockReset().mockResolvedValue(assertion)
  })

  it('sends the code the prompt carries for this screen with the signature', async () => {
    const me = useThisDeviceApproval()
    expect(await me.check()).toBe(true)
    await me.approve(challenge({ action: 'Remove a device', code: 'HWQ-WPH' }))
    expect(h.sign).toHaveBeenCalledWith('hh', 'C1')
    expect(h.approve).toHaveBeenCalledWith('lch_rm', { device_id: 7, ...assertion, match_code: 'HWQ-WPH' })
  })

  it('control: a prompt without a code goes with the signature alone', async () => {
    const me = useThisDeviceApproval()
    await me.check()
    await me.approve(challenge({ action: 'Cancel a device removal' }))
    expect(h.approve).toHaveBeenCalledWith('lch_rm', { device_id: 7, ...assertion })
  })
})
