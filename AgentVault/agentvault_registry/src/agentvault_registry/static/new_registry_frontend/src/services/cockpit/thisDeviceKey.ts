/**
 * V0687 87-FP: ONE function for "this device confirms", used by every place that asks this device for a confirmation (a
 * card in a room, Approvals, Settings and Pocket Frame, a vote, the approval of a sign-in).
 *
 * The app keeps a note of the key this device holds, and a note is only a note: it can be missing (storage cleared, a
 * new profile) or name a key the registry does not honour (an enrolment that was never recorded, a key revoked). A
 * device whose note says so is not a device with no key while the account has enrolled keys: it may hold one of them.
 * So it looks for its own first. It asks the browser for any of the account's enrolled keys (the ids GET /devices/mine
 * lists), user verification required, with the challenge of the confirmation itself: if one answers, the confirmation
 * is signed with it in the same fingerprint and the app notes it again. Only if none answers is enrolling offered.
 *
 * The registry's rules are not touched by any of this: only an enrolled, unrevoked key of this account signs, with user
 * verification; a new device still needs an enrolled device's approval; a removal by code still waits 24 hours.
 */
import { useI18n } from '@/composables/useI18n'
import { devicePushApi } from '@/services/api/devicePush'
import { useDeviceSigner, type AssertionResult } from '@/composables/useDeviceSigner'
import { noteConfirmKey, pocketCredentialId } from '@/composables/usePocketLock'
import { enrolledCredentialIds, enrolledRowFor, enrolledRows, type DeviceRow } from '@/services/cockpit/deviceKey'

export type ThisDeviceKeyFault =
  | 'unreadable'     // the account's devices could not be read: not known, never "no key"
  | 'unsupported'    // this browser cannot hold a key
  | 'none_enrolled'  // the account has no enrolled key at all: there is nothing to look for
  | 'not_found'      // the browser was asked for every enrolled key of the account and none answered

/** What this device could not do, in words (the message is meant to be shown as it stands, in the person's language). */
export class ThisDeviceKeyError extends Error {
  readonly fault: ThisDeviceKeyFault
  constructor(fault: ThisDeviceKeyFault) {
    super(faultText(fault))
    this.name = 'ThisDeviceKeyError'
    this.fault = fault
  }
}

const FAULT_TEXT: Record<ThisDeviceKeyFault, string> = {
  unreadable: 'Your devices could not be read just now, so nothing was signed. Try again.',
  unsupported: "This browser can't hold a signing key.",
  none_enrolled: 'Your account has no enrolled key yet, so nothing can be signed here.',
  // said as observed, for this web address only: the browser answers the same way when none of the keys is on this device
  // (a key belongs to the address it was made at: rp.id is the host name) and when the fingerprint was not given
  not_found: "None of your account's keys answered for this web address. A key belongs to the address it was made at, so this device may hold one for another address. If you cancelled the fingerprint, look again; otherwise enrol this device in Approvals, or confirm on one of your enrolled devices.",
}
function faultText(fault: ThisDeviceKeyFault): string {
  return useI18n().t(`thisDeviceKey.${fault}`, FAULT_TEXT[fault])
}

export interface ThisDeviceSignature<T extends DeviceRow = DeviceRow> {
  /** the registry's row for the key that signed (null: signed with the app's own note, the devices not being readable) */
  row: T | null
  assertion: AssertionResult
  /** the app's note was missing or named another key, and this one was found among the account's */
  found: boolean
}

function randomChallengeHex(): string {
  const a = new Uint8Array(32)
  crypto.getRandomValues(a)
  return Array.from(a).map((b) => b.toString(16).padStart(2, '0')).join('')
}

/** `devices` given: those rows. `null`: the caller knows the account's devices cannot be read (no session yet). Not given: read them. */
async function readRows<T extends DeviceRow>(devices?: T[] | null): Promise<T[] | null> {
  if (Array.isArray(devices)) return devices
  if (devices === null) return null
  try {
    const res = await devicePushApi.listMine()
    return (Array.isArray(res?.devices) ? res.devices : []) as unknown as T[]
  } catch { return null }
}

/**
 * Sign `challengeHashHex` with this device's key. Where the app's note names a key the registry honours, that key signs
 * (as before). Otherwise the browser is asked for any of the account's enrolled keys. Throws ThisDeviceKeyError where
 * the devices could not be read, the account has no enrolled key, or none answered; the browser's own error where the
 * person did not give the fingerprint of the key the note names.
 */
export async function signWithThisDevice<T extends DeviceRow = DeviceRow>(challengeHashHex: string, devices?: T[] | null,
                                          opts: { noteWhenUnread?: boolean } = {}): Promise<ThisDeviceSignature<T>> {
  const signer = useDeviceSigner()
  if (!signer.supported) throw new ThisDeviceKeyError('unsupported')
  const rows = await readRows(devices)
  if (!rows) {
    // The account's devices could not be read (a sign-in approval runs before this device has a session, when only the
    // app's note of its key can be used). Elsewhere an unreadable list is never "no key": it is said.
    // (the signer answers with the note's key, or says there is none)
    if (opts.noteWhenUnread) return { row: null, assertion: await signer.sign(challengeHashHex), found: false }
    throw new ThisDeviceKeyError('unreadable')
  }
  const own = enrolledRowFor(pocketCredentialId(), rows)
  if (own) {
    const assertion = await signer.sign(challengeHashHex, String(own.webauthn_credential_id))
    return { row: own, assertion, found: false }
  }
  const ids = enrolledCredentialIds(rows)
  if (!ids.length) throw new ThisDeviceKeyError('none_enrolled')
  let assertion: AssertionResult
  try {
    assertion = await signer.sign(challengeHashHex, ids, { internalOnly: true })
  } catch (e: any) {
    // the browser says NotAllowedError both for a fingerprint not given and for no key of the list on this device: it is
    // told what was observed, never why
    if (e?.name === 'NotAllowedError') throw new ThisDeviceKeyError('not_found')
    throw e
  }
  const row = enrolledRows(rows).find((d) => d.webauthn_credential_id === assertion.credential_id)
  if (!row) throw new ThisDeviceKeyError('not_found')
  noteConfirmKey(String(row.webauthn_credential_id))
  return { row, assertion, found: true }
}

/**
 * Look for this device's own key (one fingerprint, a challenge nothing is signed for) and note it again. Returns the
 * registry's row for it, or throws as signWithThisDevice does. Pressing the same button twice finds the same key.
 */
export async function lookForThisDeviceKey(devices?: DeviceRow[] | null): Promise<DeviceRow> {
  return (await signWithThisDevice(randomChallengeHex(), devices)).row as DeviceRow
}
