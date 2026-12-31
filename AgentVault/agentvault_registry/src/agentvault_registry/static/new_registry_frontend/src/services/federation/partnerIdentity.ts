/**
 * V0691 91-PA: how a partner network's identity copy stands, and what to say about it. Pure, so the card, the drawer's
 * pill and the drawer's block say the same words with the same colour.
 *
 * Before a check this knows the copy's age and no more. An age cannot say that the two networks still understand each
 * other, so a young copy is stated by its end date and drawn grey, never green: "Healthy" is said only after a check
 * measured it.
 */

/** The rows that stand for a network: only they carry the identity block. */
export const NETWORK_ROW_KINDS = ['frame', 'partner'] as const
export function isNetworkRow(peerType: string | null | undefined): boolean {
  return (NETWORK_ROW_KINDS as readonly string[]).includes(String(peerType || ''))
}

/** The drift flags the identity block says in its own words, for a row that has the block. */
export const IDENTITY_DRIFT_FLAGS = ['frame_bundle_stale', 'frame_bundle_refresh_overdue', 'frame_bundle_refresh_critical']

export interface CopyAge {
  age_seconds?: number | null
  expires_in_seconds?: number | null
  not_before?: string | null
  not_after?: string | null
  refresh_overdue?: boolean
  refresh_critical?: boolean
  error?: string | null
}

export type CopyState = 'broken' | 'overdue' | 'ends' | 'unreadable' | 'missing' | 'none'
export type Tone = 'bad' | 'warn' | 'plain' | 'ok'

export interface Copy {
  state: CopyState
  /** when the copy's authorities end (ended, for a broken one) */
  endsAt: Date | null
  /** when the copy we hold was made */
  since: Date | null
}

function dated(value: string | null | undefined): Date | null {
  const d = value ? new Date(value) : null
  return d && !Number.isNaN(d.getTime()) ? d : null
}

export function copyOf(fr: CopyAge | null | undefined, driftFlags: readonly string[] = [], now: number = Date.now()): Copy {
  const missing = driftFlags.includes('frame_bundle_stale')
  if (!fr) return { state: missing ? 'missing' : 'none', endsAt: null, since: null }
  if (fr.error) return { state: missing ? 'missing' : 'unreadable', endsAt: null, since: null }
  const left = fr.expires_in_seconds
  const endsAt = typeof left === 'number' ? new Date(now + left * 1000) : dated(fr.not_after)
  const since = typeof fr.age_seconds === 'number' ? new Date(now - fr.age_seconds * 1000) : dated(fr.not_before)
  if (endsAt && endsAt.getTime() <= now) return { state: 'broken', endsAt, since }
  if (missing) return { state: 'missing', endsAt, since }
  if (fr.refresh_overdue || fr.refresh_critical) return { state: 'overdue', endsAt, since }
  return { state: endsAt ? 'ends' : 'unreadable', endsAt, since }
}

export const toneOf = (state: CopyState): Tone => (state === 'broken' ? 'bad' : state === 'overdue' || state === 'missing' ? 'warn' : 'plain')

type Tp = (key: string, fallback: string, params: Record<string, any>) => string

/** A day in UTC: the two sides compare it on the phone, and they may sit in different time zones. */
export function dayWords(d: Date | null, locale: string): string {
  return d ? d.toLocaleDateString(locale, { day: 'numeric', month: 'long', timeZone: 'UTC' }) : '?'
}

/** The one line of a card and of the drawer's pill ('' for a row with nothing to say). */
export function cardWords(copy: Copy, tp: Tp, locale: string): string {
  const day = (d: Date | null) => dayWords(d, locale)
  switch (copy.state) {
    case 'broken': return tp('partnerIdentity.card.broken', 'Identity broken since {date}', { date: day(copy.endsAt) })
    case 'overdue': return tp('partnerIdentity.card.overdue', 'Identity not renewed since {date}', { date: day(copy.since) })
    case 'ends': return tp('partnerIdentity.card.ends', 'Identity copy ends {date}', { date: day(copy.endsAt) })
    case 'missing': return tp('partnerIdentity.card.missing', 'Identity not renewed here', {})
    case 'unreadable': return tp('partnerIdentity.card.unreadable', 'Identity copy not readable', {})
    default: return ''
  }
}

/** A check code as typed: a whole one is 64 characters of 0-9 and A-F, however it is spaced or cased. */
export function plainCode(typed: string): string { return String(typed || '').replace(/\s+/g, '').toUpperCase() }
export function wholeCode(typed: string): boolean { return /^[0-9A-F]{64}$/.test(plainCode(typed)) }
export function codeGroups(code: string): string[] { return plainCode(code).match(/.{1,4}/g) || [] }

/** The first group (from 1) in which a whole typed code differs from the code the check read, or null when it does not. */
export function firstDifferingGroup(typed: string, code: string): number | null {
  const a = codeGroups(typed)
  const b = codeGroups(code)
  for (let i = 0; i < b.length; i++) if (a[i] !== b[i]) return i + 1
  return null
}
