import { beforeEach, describe, expect, it, vi } from 'vitest'

/**
 * V0687 87-FP (A4): the confirmation dialogs of a room's card, a vote, Pocket Frame's removal and a waiting removal's
 * cancel all sign through useThisDeviceApproval, which now uses the one function: a device whose note names no key the
 * registry honours (while the account has enrolled keys) is offered to confirm, and looks for its own at the press, in the
 * same fingerprint. What it sends the registry is the answering key's row, never the note's.
 * BASE (6b7221f3d): such a device could not confirm ("cannot confirm here") and was sent to Approvals.
 */
const h = vi.hoisted(() => ({ approve: vi.fn(), sign: vi.fn(), note: null as string | null, noted: vi.fn(), devices: [] as any[], platform: true as boolean | 'throws' }))
vi.mock('@/composables/useDeviceSigner', () => ({ useDeviceSigner: () => ({ supported: true, sign: h.sign, platformAvailable: async () => { if (h.platform === 'throws') throw new Error('x'); return h.platform } }) }))
vi.mock('@/composables/usePocketLock', () => ({ pocketCredentialId: () => h.note, noteConfirmKey: (i: string) => h.noted(i), forgetConfirmKey: vi.fn() }))
vi.mock('@/services/api/devicePush', () => ({ devicePushApi: { listMine: vi.fn(async () => ({ devices: h.devices })) } }))
vi.mock('@/services/api/liability', () => ({ liabilityApi: { approveChallenge: h.approve } }))
import { useThisDeviceApproval } from './useThisDeviceApproval'

const PHONE = { id: 7, webauthn_credential_id: 'P9', webauthn_enrolled: true }
const DESK = { id: 5, webauthn_credential_id: 'DESK', webauthn_enrolled: true }
const answer = (id: string) => ({ credential_id: id, authenticator_data: 'a', client_data_json: 'j', signature: 's' })
const challenge = () => ({ reason: 'x', challengeId: 'lch_1', challengeHash: 'hh', facts: {}, expiresAt: '', ttlSeconds: 120, methods: ['device'], how: null }) as any

beforeEach(() => {
  h.note = null
  h.devices = [DESK, PHONE]
  h.platform = true
  h.approve.mockReset().mockResolvedValue({ status: 'approved' })
  h.sign.mockReset()
  h.noted.mockReset()
})

describe('a device whose note names no honoured key, on an account with enrolled keys', () => {
  it('is offered to confirm, flagged as one that looks first', async () => {
    const me = useThisDeviceApproval()
    expect(await me.check()).toBe(true)
    expect(me.known.value).toBe(true)
    expect(me.mayHoldKey.value).toBe(true)
  })

  it('looks at the press and sends the registry the row of the key that answered', async () => {
    h.sign.mockResolvedValue(answer('P9'))
    const me = useThisDeviceApproval()
    await me.check()
    await me.approve(challenge())
    expect(h.sign).toHaveBeenCalledWith('hh', ['DESK', 'P9'], { internalOnly: true })
    expect(h.approve).toHaveBeenCalledWith('lch_1', { device_id: 7, ...answer('P9') })
    expect(h.noted).toHaveBeenCalledWith('P9')
    expect(me.mayHoldKey.value).toBe(false)
  })

  it('none answers: nothing is sent, the person is told in words, and the button stays so they can look again', async () => {
    h.sign.mockRejectedValue(Object.assign(new Error('x'), { name: 'NotAllowedError' }))
    const me = useThisDeviceApproval()
    await me.check()
    const e: any = await me.approve(challenge()).catch((x) => x)
    expect(e.fault).toBe('not_found')
    expect(e.message).toContain('for this web address')
    expect(h.approve, 'never decided without a signature').not.toHaveBeenCalled()
    expect(me.canSign.value, 'a fingerprint not given, or none here: the button stays where it was').toBe(true)
    expect(me.mayHoldKey.value).toBe(true)
    expect(me.known.value).toBe(true)
    // pressing again looks again, and finds it this time
    h.sign.mockReset().mockResolvedValue(answer('P9'))
    await me.approve(challenge())
    expect(h.approve).toHaveBeenCalledWith('lch_1', { device_id: 7, ...answer('P9') })
  })
})

describe('a device with a note the registry honours', () => {
  it('signs with that key only, as before, and is not flagged as looking', async () => {
    h.note = 'P9'
    h.sign.mockResolvedValue(answer('P9'))
    const me = useThisDeviceApproval()
    await me.check()
    expect(me.mayHoldKey.value).toBe(false)
    await me.approve(challenge())
    expect(h.sign).toHaveBeenCalledWith('hh', 'P9')
  })
})

describe('an account with no enrolled key, or devices that could not be read', () => {
  it('no enrolled key: this device cannot confirm (Approvals says why)', async () => {
    h.devices = [{ id: 9, webauthn_credential_id: 'OLD', webauthn_enrolled: false }]
    const me = useThisDeviceApproval()
    expect(await me.check()).toBe(false)
    expect(me.known.value).toBe(true)
    await expect(me.approve(challenge())).rejects.toThrow(/cannot confirm here/)
    expect(h.sign).not.toHaveBeenCalled()
  })
})

describe('a browser that says it has no platform authenticator is not offered the look (the dialog it had before)', () => {
  it('cannot confirm here, is not flagged as looking, and is sent to the phone\'s Approvals', async () => {
    h.platform = false
    const me = useThisDeviceApproval()
    expect(await me.check()).toBe(false)
    expect(me.canSign.value).toBe(false)
    expect(me.mayHoldKey.value).toBe(false)
    expect(me.known.value).toBe(true)
    await expect(me.approve(challenge())).rejects.toThrow('cannot confirm here')
    expect(h.sign, 'no fingerprint prompt was raised').not.toHaveBeenCalled()
  })

  it('a browser whose answer cannot be read is treated the same way', async () => {
    h.platform = 'throws'
    const me = useThisDeviceApproval()
    expect(await me.check()).toBe(false)
    expect(me.mayHoldKey.value).toBe(false)
  })

  it('a note that names an honoured key still signs, with or without the answer (a device that made the key has the authenticator)', async () => {
    h.platform = false
    h.note = 'P9'
    const me = useThisDeviceApproval()
    expect(await me.check()).toBe(true)
    expect(me.mayHoldKey.value).toBe(false)
  })

  it('an account with no enrolled key is not asked the browser at all', async () => {
    h.platform = false
    h.devices = []
    const me = useThisDeviceApproval()
    expect(await me.check()).toBe(false)
    expect(me.known.value).toBe(true)
  })
})
