/**
 * V0683 83-PC: where THIS device's signing key stands, read from the registry's own row for it.
 *
 * The browser remembers which credential it holds (usePocketLock's `pocketCredentialId`); only the registry knows whether
 * that credential answers a confirmation: a row of this account carrying the same credential id, enrolled and not
 * revoked (`webauthn_enrolled` in GET /devices/mine). A key the browser holds and the registry has not recorded (an
 * enrolment still waiting for another device's approval, a revoked row) signs nothing, so a screen asks the registry's
 * row, never the browser alone. Both readers, Pocket's Approvals and the confirm a room asks for
 * (composables/useThisDeviceApproval), ask these functions.
 */

export type DeviceKeyState =
  | 'enrolled'       // the registry honours this device's key: it signs here
  | 'findable'       // V0687 87-FP: the app's note names no key the registry honours, but the account has enrolled keys,
                     //   and this device may hold one of them: it looks for it (one fingerprint) before enrolling is offered
  | 'notfound'       // V0687 87-FP: it looked and none of the account's keys answered here: now enrolling is offered
  | 'unregistered'   // this browser holds a key the registry has not recorded (or revoked): it signs nothing yet
  | 'none'           // this browser holds no key
  | 'unsupported'    // this browser cannot hold one
  | 'unknown'        // the account's devices could not be read: not known, never "no key"

export interface DeviceRow {
  id?: number
  webauthn_credential_id?: string | null
  webauthn_enrolled?: boolean | null
  label?: string | null
  platform?: string | null
  /** 'phone' or 'desk', as the registry recorded it when the key was enrolled */
  form?: string | null
  webauthn_enrolled_at?: string | null
  created_at?: string | null
  /** when this key last signed a confirmation (the registry's record; a push refresh does not move it) */
  last_signed_at?: string | null
  /** V0683 83-DW: a removal of this row that waits (GET /devices/mine), or null */
  removal?: WaitingRemoval | null
}

/** V0683 83-DW: a removal no enrolled device confirmed (a code confirmed it, or an account recovery asked it) waits a day
 *  before it takes effect; until then any of the account's enrolled devices cancels it. The registry's public fields. */
export interface WaitingRemoval {
  id: string
  /** 'revoke_key': the key stops confirming; 'delete': the device is removed with it */
  kind?: string | null
  /** how it was asked: 'totp' (a code), 'none' (an account with no second factor), 'admin' (account recovery) */
  via?: string | null
  requested_at?: string | null
  due_at?: string | null
}

/** One waiting removal and the devices it removes (one request can mark several rows: an account recovery marks all). */
export interface RemovalGroup {
  id: string
  kind: string | null
  via: string | null
  requestedAt: string | null
  dueAt: string | null
  devices: { id: number | null; name: string | null }[]
}

/** The account's waiting removals, soonest first, from one read of its devices. */
export function waitingRemovals(devices: DeviceRow[] | null): RemovalGroup[] {
  const byId = new Map<string, RemovalGroup>()
  for (const d of devices || []) {
    const r = d?.removal
    if (!r || typeof r.id !== 'string' || !r.id) continue
    const g = byId.get(r.id) ?? { id: r.id, kind: r.kind ?? null, via: r.via ?? null,
                                  requestedAt: r.requested_at ?? null, dueAt: r.due_at ?? null, devices: [] }
    g.devices.push({ id: typeof d.id === 'number' ? d.id : null,
                     name: d.label && d.label !== UNNAMED_LABEL ? d.label : null })
    byId.set(r.id, g)
  }
  return [...byId.values()].sort((a, b) => String(a.dueAt || '').localeCompare(String(b.dueAt || '')))
}

/** V0684 84-DA: the minutes left until a waiting removal is due, rounded up; 0 once it is due; null where `dueAt` is not
 *  a time. A screen that names the way out (removing an unreachable key with a code) says how long one that waits has. */
export function minutesLeft(dueAt: string | null | undefined, now: number = Date.now()): number | null {
  if (!dueAt) return null
  const due = new Date(dueAt).getTime()
  if (Number.isNaN(due)) return null
  return Math.max(0, Math.ceil((due - now) / 60_000))
}

/** V0684 84-DA: the prompts only one of the account's enrolled devices answers (its fingerprint, never a code) that
 *  manage the account's devices: a new device, a key's removal, an account recovery, and the cancel of a waiting
 *  removal. Settings, Approvals lists them beside the spend approvals; Pocket's Approvals is where they are answered. */
export const DEVICE_PROMPT_ACTIONS: readonly string[] = ['device_add', 'device_key_remove', 'device_keys.recovery',
  'device_removal.cancel']

/** V0683 83-DW: the code a new device shows while it waits for an enrolled device's approval. That device's person
 *  types it where they approve, and the registry compares it with its own (device_enrollment.match_code): six
 *  characters without look-alikes, from sha256 over a label of their own and the credential id, so the approval's
 *  reference (another hash of the same id, below) does not give it away. Null where the browser cannot hash. */
const MATCH_CODE_LABEL = 'device-match-code\u0000'
const MATCH_CODE_ALPHABET = '23456789ABCDEFGHJKMNPQRSTUVWXYZ'
export async function matchCode(credentialId: string): Promise<string | null> {
  try {
    const digest = new Uint8Array(await crypto.subtle.digest('SHA-256',
      new TextEncoder().encode(MATCH_CODE_LABEL + credentialId)))
    const chars = Array.from(digest.slice(0, 6)).map((b) => MATCH_CODE_ALPHABET[b % MATCH_CODE_ALPHABET.length]).join('')
    return `${chars.slice(0, 3)}-${chars.slice(3)}`
  } catch {
    return null
  }
}

/** Whether a typed code has the six characters a code has (spaces, dashes and case are the person's own). */
export function typedCodeComplete(typed: string | null | undefined): boolean {
  return Array.from(String(typed || '').toUpperCase()).filter((c) => MATCH_CODE_ALPHABET.includes(c)).length === 6
}

/** One of the account's OTHER enrolled devices, as a device that waits for its approval is told about it. */
export interface Approver {
  id: number | null
  /** the row's label; null where it has none, or only the name every unnamed key once shared */
  name: string | null
  /** what the registry recorded, else what a phone's push platform says; null where it is not known */
  form: 'phone' | 'desk' | null
  enrolledAt: string | null
  lastUsedAt: string | null
}

const UNNAMED_LABEL = 'This device'

/** V0684 84-DA: a device row's own name, or null where it has none or only the name every unnamed device was once given
 *  ("This device", which on any other device reads as that one). */
export function deviceName(label: string | null | undefined): string | null {
  return label && label !== UNNAMED_LABEL ? label : null
}

/** A device row that holds an enrolled key, as the lines that name approving devices say it. */
export function approverOf(d: DeviceRow): Approver {
  return {
    id: typeof d.id === 'number' ? d.id : null,
    name: deviceName(d.label),
    form: d.form === 'phone' || d.form === 'desk' ? d.form
      : d.platform === 'android' || d.platform === 'ios' ? 'phone' : null,
    enrolledAt: d.webauthn_enrolled_at || d.created_at || null,
    lastUsedAt: d.last_signed_at || null,
  }
}

/** The devices that can approve this device's key: the account's enrolled devices other than this one. */
export function approversFor(localCredentialId: string | null, devices: DeviceRow[] | null): Approver[] {
  if (!devices) return []
  return devices
    .filter((d) => !!d && !!d.webauthn_enrolled && !!d.webauthn_credential_id
      && d.webauthn_credential_id !== localCredentialId)
    .map(approverOf)
}

/** The translator a line is said with (useI18n's t and tp, and the reader's locale for dates). */
export interface LineWords {
  t: (key: string, fallback: string) => string
  tp: (key: string, fallback: string, vars: Record<string, string | number>) => string
  locale: string
}

/** One enrolled device that can approve: its name, phone or desk, when its key was enrolled and last used. V0684 84-DA:
 *  one wording for every screen that names them (the queue, Settings, Approvals); the fields are the session's own read
 *  of its devices (GET /devices/mine). */
export function approverLine(a: Approver, w: LineWords): string {
  // V0684 84-DA: a device, as the removal lines and the device list name it
  return [a.name || w.t('cockpit.decide.unnamedKey', 'A device with no name'), approverFacts(a, w)].join(' · ')
}

/** What is known of an enrolled device beside its name (phone or desk, when its key was enrolled and last used): the
 *  approver line's tail, and on the device list the line a row is matched to it by. */
export function approverFacts(a: Approver, w: LineWords): string {
  const when = (iso: string) => {
    const d = new Date(iso)
    return Number.isNaN(d.getTime()) ? iso : d.toLocaleString(w.locale || 'en', { dateStyle: 'medium', timeStyle: 'short' })
  }
  const form = a.form === 'phone' ? w.t('cockpit.decide.formPhone', 'phone')
    : a.form === 'desk' ? w.t('cockpit.decide.formDesk', 'desk') : w.t('cockpit.decide.formUnknown', 'phone or desk')
  return [
    form,
    a.enrolledAt ? w.tp('cockpit.decide.enrolledOn', 'enrolled {when}', { when: when(a.enrolledAt) }) : '',
    a.lastUsedAt ? w.tp('cockpit.decide.lastUsedOn', 'last used {when}', { when: when(a.lastUsedAt) })
      : w.t('cockpit.decide.lastUsedNone', 'no use recorded'),
  ].filter(Boolean).join(' · ')
}

/** V0684 84-DA: a removal that already waits, with the time it has left: beside the way out (removing an unreachable key
 *  with a code), on every screen that names it. */
export function removalLeftLine(r: RemovalGroup, w: LineWords, now: number = Date.now()): string {
  const names = r.devices.map((d) => d.name || w.t('deviceRemoval.unnamed', 'a device with no name')).join(', ')
  const due = r.dueAt ? new Date(r.dueAt) : null
  const when = due && !Number.isNaN(due.getTime())
    ? due.toLocaleString(w.locale || 'en', { dateStyle: 'medium', timeStyle: 'short' }) : ''
  const minutes = minutesLeft(r.dueAt, now)
  let left = ''
  if (minutes !== null) {
    const h = Math.floor(minutes / 60)
    const m = minutes % 60
    left = minutes <= 0 ? w.t('cockpit.decide.leftDue', 'due now, it completes within a few minutes')
      : h > 0 ? w.tp('cockpit.decide.leftHours', '{h} h {m} min left', { h, m })
      : w.tp('cockpit.decide.leftMinutes', '{m} min left', { m })
  }
  return w.tp('cockpit.decide.removalWaits', 'A removal already waits: {names}, due {when} ({left}).', { names, when, left })
}

/** The account's rows that hold an enrolled key (the keys the registry honours), each with its credential id. */
export function enrolledRows<T extends DeviceRow>(devices: T[] | null | undefined): T[] {
  return (Array.isArray(devices) ? devices : []).filter((d) => !!d && !!d.webauthn_enrolled && !!d.webauthn_credential_id)
}
/** The credential ids of the account's enrolled keys: what the browser is asked about (V0687 87-FP). */
export function enrolledCredentialIds(devices: DeviceRow[] | null | undefined): string[] {
  return [...new Set(enrolledRows(devices).map((d) => String(d.webauthn_credential_id)))]
}

/** `devices` is null when the list could not be read.
 *  V0687 87-FP: a device whose note is missing, or names a key the registry does not honour, is not "a device with no
 *  key" while the account has enrolled keys: it may well hold one of them (the app's note is only a note). It is
 *  `findable` then, and looks for its key before anything else is offered. */
export function deviceKeyState(localCredentialId: string | null, devices: DeviceRow[] | null,
                               supported: boolean): DeviceKeyState {
  if (!supported && !localCredentialId) return 'unsupported'
  if (devices === null) return 'unknown'
  const honoured = !!localCredentialId
    && devices.some((d) => !!d && d.webauthn_credential_id === localCredentialId && !!d.webauthn_enrolled)
  if (honoured) return 'enrolled'
  if (supported && enrolledRows(devices).length) return 'findable'
  return localCredentialId ? 'unregistered' : 'none'
}

/** The registry's row for this device's key, enrolled and live, or null. */
export function enrolledRowFor<T extends DeviceRow>(localCredentialId: string | null, devices: T[] | null): T | null {
  if (!localCredentialId || !devices) return null
  return devices.find((d) => !!d && d.webauthn_credential_id === localCredentialId && !!d.webauthn_enrolled) ?? null
}

/** A new device's approval names the key it would add: `device_add:<registration>:<tail>`, the tail being the first 24
 *  hex characters of sha256 over the credential id (the registry's device_enrollment.confirm_action_ref). Null where
 *  the browser cannot hash. */
export async function deviceAddTail(credentialId: string): Promise<string | null> {
  try {
    const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(credentialId))
    return Array.from(new Uint8Array(digest)).map((b) => b.toString(16).padStart(2, '0')).join('').slice(0, 24)
  } catch {
    return null
  }
}

/** Is this pending challenge the approval of THIS device's own key? It cannot be answered here (the device is not
 *  enrolled yet): another enrolled device approves it. */
export function isOwnDeviceAdd(c: { action_type?: string | null; action_ref?: string | null },
                               ownTail: string | null | undefined): boolean {
  return !!ownTail && c.action_type === 'device_add' && String(c.action_ref || '').endsWith(`:${ownTail}`)
}
