import { beforeEach, describe, expect, it, vi } from 'vitest'

/**
 * V0687 87-FP (A3, A4): the one function every screen uses to confirm with THIS device's key.
 *
 * The app keeps only a note of the key this device holds. A device whose note is missing, or names a key the registry
 * does not honour, used to be "a device with no key" (a screen saying so, and offering to enrol a second key). It now
 * looks for its own among the account's enrolled keys, in the same fingerprint as the confirmation.
 * BASE (6b7221f3d): `signer.sign(hash, note)` only; no function looked past the note.
 */
const h = vi.hoisted(() => ({
  note: null as string | null,
  supported: true,
  sign: vi.fn(),
  listMine: vi.fn(),
  noted: vi.fn(),
}))
vi.mock('@/composables/usePocketLock', () => ({
  pocketCredentialId: () => h.note,
  noteConfirmKey: (id: string) => h.noted(id),
  forgetConfirmKey: vi.fn(),
}))
vi.mock('@/composables/useDeviceSigner', () => ({
  useDeviceSigner: () => ({ get supported() { return h.supported }, sign: h.sign }),
}))
vi.mock('@/services/api/devicePush', () => ({ devicePushApi: { listMine: h.listMine } }))
import { lookForThisDeviceKey, signWithThisDevice, ThisDeviceKeyError } from './thisDeviceKey'

const DESK = { id: 5, webauthn_credential_id: 'DESK', webauthn_enrolled: true }
const PHONE = { id: 6, webauthn_credential_id: 'PHONE', webauthn_enrolled: true }
const GONE = { id: 7, webauthn_credential_id: 'GONE', webauthn_enrolled: false, key_revoked_at: '2026-12-05T10:00:00Z' }
const answer = (id: string) => ({ credential_id: id, authenticator_data: 'ad', client_data_json: 'cd', signature: 'sig' })
const notAllowed = () => Object.assign(new Error('The operation either timed out or was not allowed'), { name: 'NotAllowedError' })

beforeEach(() => {
  h.note = null
  h.supported = true
  h.sign.mockReset()
  h.noted.mockReset()
  h.listMine.mockReset().mockResolvedValue({ devices: [DESK, PHONE, GONE], total: 3 })
})

describe('a note that names a key the registry honours signs with that key, as before', () => {
  it('asks the browser for that one key only, and notes nothing', async () => {
    h.note = 'PHONE'
    h.sign.mockResolvedValue(answer('PHONE'))
    const s = await signWithThisDevice('ab12')
    expect(h.sign).toHaveBeenCalledTimes(1)
    expect(h.sign).toHaveBeenCalledWith('ab12', 'PHONE')
    expect(s.row).toMatchObject({ id: 6 })
    expect(s.found).toBe(false)
    expect(h.noted).not.toHaveBeenCalled()
  })

  it('a fingerprint not given on the noted key is the browser\'s own error, not "no key found"', async () => {
    h.note = 'PHONE'
    h.sign.mockRejectedValue(notAllowed())
    await expect(signWithThisDevice('ab12')).rejects.toMatchObject({ name: 'NotAllowedError' })
    expect(h.noted).not.toHaveBeenCalled()
  })
})

describe('a note that is missing or names a key the registry does not honour: the device looks for its own', () => {
  it.each([['missing', null], ['unrecorded', 'MADE_BUT_NEVER_RECORDED'], ['revoked', 'GONE']])(
    'note %s: one fingerprint over every enrolled key of the account, and the key that answers is noted again', async (_n, note) => {
      h.note = note
      h.sign.mockResolvedValue(answer('PHONE'))
      const s = await signWithThisDevice('ab12')
      expect(h.sign).toHaveBeenCalledTimes(1)
      expect(h.sign).toHaveBeenCalledWith('ab12', ['DESK', 'PHONE'], { internalOnly: true })   // the revoked key is not asked for
      expect(s.row).toMatchObject({ id: 6 })
      expect(s.found).toBe(true)
      expect(h.noted).toHaveBeenCalledWith('PHONE')
    })

  it('only the account\'s enrolled keys are ever asked for: never the unrecorded one the note names', async () => {
    h.note = 'MADE_BUT_NEVER_RECORDED'
    h.sign.mockResolvedValue(answer('DESK'))
    await signWithThisDevice('ab12')
    const asked = h.sign.mock.calls[0][1] as string[]
    expect(asked).not.toContain('MADE_BUT_NEVER_RECORDED')
    expect(asked).not.toContain('GONE')
  })

  it('an answer from a key the registry does not honour is refused, and nothing is noted', async () => {
    h.note = null
    h.sign.mockResolvedValue(answer('SOMETHING_ELSE'))   // the browser answered with a key outside the list asked
    await expect(signWithThisDevice('ab12')).rejects.toMatchObject({ fault: 'not_found' })
    expect(h.noted).not.toHaveBeenCalled()
  })

  it('a revoked key that answers is not a key of the account', async () => {
    h.note = null
    h.sign.mockResolvedValue(answer('GONE'))
    await expect(signWithThisDevice('ab12')).rejects.toMatchObject({ fault: 'not_found' })
    expect(h.noted).not.toHaveBeenCalled()
  })

  it('none answers (or the fingerprint was not given: the browser says the same): said as observed, for this web address, nothing noted', async () => {
    h.sign.mockRejectedValue(notAllowed())
    const e: any = await signWithThisDevice('ab12').catch((x) => x)
    expect(e).toBeInstanceOf(ThisDeviceKeyError)
    expect(e.fault).toBe('not_found')
    expect(e.message).toContain('for this web address')
    expect(e.message).toContain('If you cancelled the fingerprint, look again')
    expect(e.message, 'it does not claim the phone has no key').not.toMatch(/has no key|holds no key/)
    expect(h.noted).not.toHaveBeenCalled()
  })

  it('another failure of the browser is not turned into "none found"', async () => {
    h.sign.mockRejectedValue(Object.assign(new Error('boom'), { name: 'SecurityError' }))
    await expect(signWithThisDevice('ab12')).rejects.toMatchObject({ name: 'SecurityError' })
  })
})

describe('what is never guessed', () => {
  it('an account with no enrolled key has nothing to look for: the browser is not asked at all', async () => {
    h.listMine.mockResolvedValue({ devices: [GONE], total: 1 })
    await expect(signWithThisDevice('ab12')).rejects.toMatchObject({ fault: 'none_enrolled' })
    expect(h.sign).not.toHaveBeenCalled()
  })

  it('a list of devices that could not be read is said, never "no key", and nothing is signed', async () => {
    h.listMine.mockRejectedValue(Object.assign(new Error('502'), { response: { status: 502 } }))
    h.note = 'PHONE'
    await expect(signWithThisDevice('ab12')).rejects.toMatchObject({ fault: 'unreadable' })
    expect(h.sign).not.toHaveBeenCalled()
  })

  it('a sign-in approval before any session signs with the app\'s own note (the registry verifies the key)', async () => {
    h.sign.mockResolvedValue(answer('PHONE'))
    const s = await signWithThisDevice('ab12', null, { noteWhenUnread: true })
    expect(h.listMine, 'no read of the devices without a session').not.toHaveBeenCalled()
    expect(h.sign).toHaveBeenCalledWith('ab12')
    expect(s.row).toBe(null)
  })

  it('a browser that cannot hold a key says so before anything is read', async () => {
    h.supported = false
    await expect(signWithThisDevice('ab12')).rejects.toMatchObject({ fault: 'unsupported' })
    expect(h.listMine).not.toHaveBeenCalled()
  })

  it('devices handed in are used as they are (the caller read them a moment ago)', async () => {
    h.sign.mockResolvedValue(answer('DESK'))
    await signWithThisDevice('ab12', [DESK] as any)
    expect(h.listMine).not.toHaveBeenCalled()
    expect(h.sign).toHaveBeenCalledWith('ab12', ['DESK'], { internalOnly: true })
  })
})

describe('looking for the key without a confirmation', () => {
  it('signs a throwaway challenge, returns the row and notes the key; pressing again finds the same key', async () => {
    h.sign.mockResolvedValue(answer('DESK'))
    const row = await lookForThisDeviceKey()
    expect(row).toMatchObject({ id: 5 })
    expect(h.sign.mock.calls[0][0]).toMatch(/^[0-9a-f]{64}$/)
    h.sign.mockClear()
    h.note = 'DESK'   // noted now
    expect(await lookForThisDeviceKey()).toMatchObject({ id: 5 })
    expect(h.sign).toHaveBeenCalledWith(expect.any(String), 'DESK')
  })
})
