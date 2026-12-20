import { beforeEach, describe, expect, it, vi } from 'vitest'

/**
 * V0687 87-FP (A1, A2, A6): enrolling again never costs a device the key the registry honours, and never strands a vault.
 *
 * BASE (6b7221f3d): enroll() wrote the new key into the note (localStorage pk_biolock) right after the browser made it,
 * before the registry had recorded it. A cancelled, refused, lapsed or abandoned enrolment therefore left the note
 * naming a key nobody honoured, and the key the registry did honour was no longer named by anything: every later
 * confirmation on that device failed. The browser was also never told which keys the account already holds, so a device
 * that held one was given a second.
 */
const h = vi.hoisted(() => ({
  options: vi.fn(),
  create: vi.fn(),
  get: vi.fn(),
  register: vi.fn(),
  listMine: vi.fn(),
  sealed: false,
  kdf: 'webauthn-prf' as string | null,
}))
vi.mock('@/services/cockpit/deviceEnrol', () => ({
  registerDeviceCredential: (...a: unknown[]) => h.register(...a),
  askAgainAt: () => null,
  shownMinute: (d: Date) => d,
}))
vi.mock('@/services/api/liability', () => ({ liabilityApi: { webauthnSelfOptions: (...a: unknown[]) => h.options(...a) } }))
vi.mock('@/services/api/client', () => ({ apiClient: { post: vi.fn() } }))
vi.mock('@/services/api/devicePush', () => ({ devicePushApi: { listMine: h.listMine } }))
vi.mock('@/services/credentialVault', () => ({
  credentialVault: { isSealed: () => h.sealed, kdf: () => h.kdf, state: () => (h.sealed ? 'sealed-locked' : 'empty') },
  vaultKeyFromPrf: vi.fn(), deviceVaultKey: vi.fn(), newVaultSalt: vi.fn(() => 'salt'),
  b64uToBuf: (s: string) => new Uint8Array(Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0))).buffer,
}))
import { forgetConfirmKey, noteConfirmKey, pocketCredentialId, pocketLockCredentialId, usePocketLock } from './usePocketLock'

const b64u = (bytes: number[]) => btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
const id = (n: number) => b64u([n, n, n, n])
const OLD = id(1), NEW = id(2), HELD = id(3), OTHER = id(4)
const note = () => JSON.parse(localStorage.getItem('pk_biolock') || '{}')
const madeKey = (n: number) => ({
  rawId: new Uint8Array([n, n, n, n]).buffer,
  response: { attestationObject: new ArrayBuffer(4), clientDataJSON: new ArrayBuffer(4) },
  getClientExtensionResults: () => ({ prf: { enabled: false } }),
})
const row = (credId: string, n = 5) => ({ id: n, webauthn_credential_id: credId, webauthn_enrolled: true })

beforeEach(() => {
  localStorage.clear()
  sessionStorage.clear()
  h.sealed = false
  h.kdf = 'webauthn-prf'
  h.options.mockReset().mockResolvedValue({ challenge: 'Y2hhbGxlbmdl' })
  h.create.mockReset().mockResolvedValue(madeKey(2))
  h.get.mockReset()
  h.register.mockReset().mockResolvedValue('registered')
  h.listMine.mockReset().mockResolvedValue({ devices: [row(OLD)], total: 1 })
  Object.defineProperty(navigator, 'credentials', { configurable: true, value: { create: h.create, get: h.get } })
})

describe('A1: a new key replaces the note only when the registry has recorded it', () => {
  beforeEach(() => { localStorage.setItem('pk_biolock', JSON.stringify({ enabled: true, credId: OLD, prf: false, confirmCredId: OLD })) })

  it.each([['timed_out'], ['needs_code']])('registration ends %s: the key this device confirms with is still the one the registry honours', async (end) => {
    h.register.mockResolvedValue(end)
    expect(await usePocketLock().enroll()).toBe(true)
    expect(note()).toMatchObject({ enabled: true, confirmCredId: OLD })
    expect(pocketCredentialId()).toBe(OLD)
  })

  it('registration refused (the registry answers an error): the confirmation key is unchanged', async () => {
    h.register.mockRejectedValue(Object.assign(new Error('refused'), { response: { status: 403, data: { detail: 'no' } } }))
    await usePocketLock().enroll()
    expect(note()).toMatchObject({ confirmCredId: OLD })
    expect(pocketCredentialId()).toBe(OLD)
  })

  it('the app closed in between (the registration never answers): the confirmation key was never touched', async () => {
    h.register.mockImplementation(() => new Promise(() => {}))
    void usePocketLock().enroll()
    await new Promise((r) => setTimeout(r, 20))
    expect(note()).toMatchObject({ confirmCredId: OLD })
    expect(pocketCredentialId()).toBe(OLD)
  })

  it('a note that held only the lock\'s key (an older install) keeps that key as the one it confirms with when the lock moves', async () => {
    localStorage.setItem('pk_biolock', JSON.stringify({ enabled: true, credId: OLD, prf: false }))
    h.register.mockResolvedValue('timed_out')
    await usePocketLock().enroll()
    expect(note()).toMatchObject({ enabled: true, credId: NEW, confirmCredId: OLD })
    expect(pocketCredentialId()).toBe(OLD)
  })

  it('the account\'s keys could not be read and the registry\'s challenge is dark (offline): the lock moves, the older key is still the one confirmed with', async () => {
    localStorage.setItem('pk_biolock', JSON.stringify({ enabled: true, credId: OLD, prf: false }))
    h.listMine.mockRejectedValue(new Error('offline'))
    h.options.mockRejectedValue(new Error('offline'))
    await usePocketLock().enroll()
    expect(note()).toMatchObject({ credId: NEW, confirmCredId: OLD })
    expect(pocketCredentialId()).toBe(OLD)
  })

  it('the person cancels the browser\'s own prompt: nothing changes, nothing is sent', async () => {
    h.create.mockRejectedValue(Object.assign(new Error('x'), { name: 'NotAllowedError' }))
    expect(await usePocketLock().enroll()).toBe(false)
    expect(note()).toMatchObject({ credId: OLD, confirmCredId: OLD })
    expect(h.register).not.toHaveBeenCalled()
  })

  it('registered: the new key is the one this device confirms with, and the lock moves to it (no vault sealed)', async () => {
    await usePocketLock().enroll()
    expect(note()).toMatchObject({ enabled: true, credId: NEW, confirmCredId: NEW })
    expect(pocketCredentialId()).toBe(NEW)
  })

  it('A6: registered while a vault is sealed under the old key: the confirmation moves, the LOCK key stays (the vault opens only with it)', async () => {
    h.sealed = true
    await usePocketLock().enroll()
    expect(note()).toMatchObject({ credId: OLD, confirmCredId: NEW })
    expect(pocketLockCredentialId()).toBe(OLD)
    expect(pocketCredentialId()).toBe(NEW)
  })

  it('A6: the lock\'s own prompts (verify) still ask for the lock key, never for the confirmation key', async () => {
    h.sealed = true
    await usePocketLock().enroll()
    h.get.mockReset().mockResolvedValue({ id: OLD, getClientExtensionResults: () => ({}) })
    await usePocketLock().verify()
    const asked = h.get.mock.calls[0][0].publicKey.allowCredentials[0].id as ArrayBuffer
    expect(Array.from(new Uint8Array(asked))).toEqual([1, 1, 1, 1])
  })
})

describe('the upgrade of a lock key that predates PRF makes a new key beside it', () => {
  it('the lock key is not named to the browser, a held key is not taken up, and the lock moves at once while the older key still confirms', async () => {
    localStorage.setItem('pk_biolock', JSON.stringify({ enabled: true, credId: OLD, prf: false }))
    h.listMine.mockResolvedValue({ devices: [row(OLD), row(OTHER, 6)], total: 2 })
    expect(await usePocketLock().enroll({ upgradeLock: true })).toBe(true)
    const excluded = (h.create.mock.calls[0][0].publicKey.excludeCredentials as { id: ArrayBuffer }[]).map((c) => Array.from(new Uint8Array(c.id))[0])
    expect(excluded, 'the account\'s other keys are still named; the lock key is not').toEqual([4])
    expect(note()).toMatchObject({ credId: NEW, confirmCredId: NEW })   // registered: both move
  })

  it('and where the registry waits for an approval, the lock is on the new key and the confirmation still on the older one', async () => {
    localStorage.setItem('pk_biolock', JSON.stringify({ enabled: true, credId: OLD, prf: false }))
    h.register.mockResolvedValue('timed_out')
    await usePocketLock().enroll({ upgradeLock: true })
    expect(note()).toMatchObject({ credId: NEW, prf: false, confirmCredId: OLD })
  })

  it('the browser says another held key stands in the way: nothing is taken up in the upgrade, and nothing changes', async () => {
    localStorage.setItem('pk_biolock', JSON.stringify({ enabled: true, credId: OLD, prf: false }))
    h.listMine.mockResolvedValue({ devices: [row(OLD), row(OTHER, 6)], total: 2 })
    h.create.mockRejectedValue(Object.assign(new Error('x'), { name: 'InvalidStateError' }))
    expect(await usePocketLock().enroll({ upgradeLock: true })).toBe(false)
    expect(h.get).not.toHaveBeenCalled()
    expect(note()).toEqual({ enabled: true, credId: OLD, prf: false })
  })
})

describe('an enrolment that waits for an enrolled device\'s approval', () => {
  it('names the key it just made as pending for the approving device\'s code, apart from the note, and clears it at the end', async () => {
    localStorage.setItem('pk_biolock', JSON.stringify({ enabled: true, credId: OLD, confirmCredId: OLD }))
    let during: string | null = 'unset'
    h.register.mockImplementation(async () => { during = lock.pendingCredentialId.value; return 'timed_out' })
    const lock = usePocketLock()
    expect(lock.pendingCredentialId.value).toBe(null)
    await lock.enroll()
    expect(during).toBe(NEW)
    expect(note()).toMatchObject({ confirmCredId: OLD })
    expect(lock.pendingCredentialId.value).toBe(null)
  })
})

describe('a device with no lock yet: the lock key is written at once, the confirmation key only when recorded', () => {
  it('the lock works on this device alone as before; no confirmation key is claimed until the registry has it', async () => {
    h.register.mockResolvedValue('timed_out')
    await usePocketLock().enroll()
    expect(note()).toMatchObject({ enabled: true, credId: NEW })
    expect(note().confirmCredId).toBeUndefined()
    // the note still lets an old install keep working: the lock key stands in until a confirmation key is noted
    expect(pocketCredentialId()).toBe(NEW)
  })
})

describe('A2: the browser is told which keys the account holds, and a device that holds one takes it up again', () => {
  it('excludeCredentials names every enrolled key of the account (and none that is revoked)', async () => {
    h.listMine.mockResolvedValue({ devices: [row(OLD), row(OTHER, 6), { id: 7, webauthn_credential_id: HELD, webauthn_enrolled: false }], total: 3 })
    await usePocketLock().enroll()
    const excluded = (h.create.mock.calls[0][0].publicKey.excludeCredentials as { id: ArrayBuffer }[]).map((c) => Array.from(new Uint8Array(c.id))[0])
    expect(excluded.sort()).toEqual([1, 4])
  })

  it('the browser says this device already holds one: it is asked for by id and used again, no new key, nobody is asked', async () => {
    h.listMine.mockResolvedValue({ devices: [row(HELD)], total: 1 })
    h.create.mockRejectedValue(Object.assign(new Error('already registered'), { name: 'InvalidStateError' }))
    h.get.mockResolvedValue({ id: HELD })
    const lock = usePocketLock()
    expect(await lock.enroll()).toBe(true)
    expect(h.create).toHaveBeenCalledTimes(1)
    expect(h.register, 'no new registration, so no approval is asked of another device').not.toHaveBeenCalled()
    expect(lock.serverEnrol.value.state).toBe('found')
    expect(note()).toMatchObject({ enabled: true, credId: HELD, confirmCredId: HELD })
    const call = h.get.mock.calls[0][0].publicKey
    expect(call.userVerification).toBe('required')
    expect(call.allowCredentials).toHaveLength(1)
  })

  it('the browser or an extension answers with a passkey that is NOT one of the account\'s: it is not taken up, nothing is noted, nothing is said as found', async () => {
    h.listMine.mockResolvedValue({ devices: [row(HELD)], total: 1 })
    h.create.mockRejectedValue(Object.assign(new Error('x'), { name: 'InvalidStateError' }))
    h.get.mockResolvedValue({ id: OTHER })
    const lock = usePocketLock()
    expect(await lock.enroll()).toBe(false)
    expect(localStorage.getItem('pk_biolock')).toBe(null)
    expect(lock.serverEnrol.value.state).not.toBe('found')
  })

  it('it asks this device\'s own authenticator only (a phone the browser offers is not this device)', async () => {
    h.listMine.mockResolvedValue({ devices: [row(HELD)], total: 1 })
    h.create.mockRejectedValue(Object.assign(new Error('x'), { name: 'InvalidStateError' }))
    h.get.mockResolvedValue({ id: HELD })
    await usePocketLock().enroll()
    const d = h.get.mock.calls[0][0].publicKey.allowCredentials as { transports?: string[] }[]
    expect(d.every((x) => JSON.stringify(x.transports) === '["internal"]')).toBe(true)
  })

  it('the fingerprint was not given when taking it up: nothing is written', async () => {
    h.listMine.mockResolvedValue({ devices: [row(HELD)], total: 1 })
    h.create.mockRejectedValue(Object.assign(new Error('x'), { name: 'InvalidStateError' }))
    h.get.mockRejectedValue(Object.assign(new Error('x'), { name: 'NotAllowedError' }))
    expect(await usePocketLock().enroll()).toBe(false)
    expect(localStorage.getItem('pk_biolock')).toBe(null)
  })

  it('taking a held key up never moves the lock key of a device that has one (a vault under it stays openable)', async () => {
    localStorage.setItem('pk_biolock', JSON.stringify({ enabled: true, credId: OLD, prf: true }))
    h.sealed = true
    h.listMine.mockResolvedValue({ devices: [row(HELD)], total: 1 })
    h.create.mockRejectedValue(Object.assign(new Error('x'), { name: 'InvalidStateError' }))
    h.get.mockResolvedValue({ id: HELD })
    await usePocketLock().enroll()
    expect(note()).toMatchObject({ credId: OLD, prf: true, confirmCredId: HELD })
  })

  it('devices that could not be read: enrolling goes on as before (no exclude list), never blocked', async () => {
    h.listMine.mockRejectedValue(new Error('502'))
    expect(await usePocketLock().enroll()).toBe(true)
    expect(h.create.mock.calls[0][0].publicKey.excludeCredentials).toEqual([])
  })
})

describe('the note itself', () => {
  it('turning the lock off keeps the key this device confirms with (it belongs to the registry\'s record)', () => {
    localStorage.setItem('pk_biolock', JSON.stringify({ enabled: true, credId: OLD, confirmCredId: NEW }))
    expect(usePocketLock().disable()).toEqual({ ok: true })
    expect(note()).toEqual({ enabled: false, confirmCredId: NEW })
    expect(pocketCredentialId()).toBe(NEW)
    expect(pocketLockCredentialId()).toBe(null)
  })

  it('turning the lock off with no confirmation key clears the note, as before', () => {
    localStorage.setItem('pk_biolock', JSON.stringify({ enabled: true, credId: OLD }))
    usePocketLock().disable()
    expect(localStorage.getItem('pk_biolock')).toBe(null)
  })

  it('a vault sealed under the lock key still refuses to turn the lock off', () => {
    h.sealed = true
    localStorage.setItem('pk_biolock', JSON.stringify({ enabled: true, credId: OLD, confirmCredId: NEW }))
    expect(usePocketLock().disable().ok).toBe(false)
    expect(note()).toMatchObject({ enabled: true, credId: OLD, confirmCredId: NEW })
  })

  it('noting a confirmation key merges: the lock\'s key and flags stay', () => {
    localStorage.setItem('pk_biolock', JSON.stringify({ enabled: true, credId: OLD, prf: true }))
    noteConfirmKey(NEW)
    expect(note()).toEqual({ enabled: true, credId: OLD, prf: true, confirmCredId: NEW })
  })

  it('a browser that refuses the write says so (the note did not take)', () => {
    const refuse = vi.spyOn(window.localStorage, 'setItem').mockImplementation(() => { throw new Error('QuotaExceededError') })
    try { expect(noteConfirmKey(NEW)).toBe(false) } finally { refuse.mockRestore() }
    expect(noteConfirmKey(NEW)).toBe(true)
  })

  it('a revoked key is forgotten as the confirmation key and the lock key stays', () => {
    localStorage.setItem('pk_biolock', JSON.stringify({ enabled: true, credId: OLD, confirmCredId: NEW }))
    forgetConfirmKey()
    expect(note()).toEqual({ enabled: true, credId: OLD })
    expect(pocketCredentialId()).toBe(OLD)   // the lock's key stands in (an old install's one note)
  })

  it('an old install\'s note (one key, no confirmation key) signs with that key, as before', () => {
    localStorage.setItem('pk_biolock', JSON.stringify({ enabled: true, credId: OLD }))
    expect(pocketCredentialId()).toBe(OLD)
  })

  it('a note that is not an object, or broken, reads as no key', () => {
    localStorage.setItem('pk_biolock', 'not json')
    expect(pocketCredentialId()).toBe(null)
    localStorage.setItem('pk_biolock', '7')
    expect(pocketCredentialId()).toBe(null)
  })
})
