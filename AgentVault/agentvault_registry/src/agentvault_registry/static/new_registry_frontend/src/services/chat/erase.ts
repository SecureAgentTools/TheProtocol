/**
 * 90-ER (V0690): erasing a line for good, the console's half (the registry's: services/chat_erase.py,
 * POST /chat/conversations/{id}/messages/{mid}/erase, the `erased` mark on a tombstone, and in the history where the erase
 * stands on each other registry).
 *
 * The registry decides and says why in a sentence when it refuses. This only decides whether to OFFER the control and how
 * the mark reads.
 */

/** The reasons, in the registry's words (services/chat_erase.py REASONS): one is picked, never typed. */
export const ERASE_REASONS = ['personal_data', 'secret', 'insult', 'mistake', 'other'] as const
export type EraseReason = (typeof ERASE_REASONS)[number]

/** Where the erase of a line stands on another registry of the thread. */
export interface EraseCopy { registry: string; state: 'erased' | 'taken_back' | 'waiting' | 'set_aside' }

export interface ErasedMark { by?: string | null; at?: string | null; reason?: string | null }

export interface ErasableMsg {
  id?: string
  kind?: string
  sender_ptype?: string
  deleted?: boolean
  erased?: ErasedMark | null
  card?: { type?: string } | null
  [k: string]: any
}

/** Who looks at the line. */
export interface Eraser {
  /** Their own line (as a person: what they wrote; speaking as an agent: that agent's). */
  mine: boolean
  /** A line one of their agents wrote, while they speak as themselves. */
  ownAgentLine: boolean
  /** The owner of the room, seated in it. */
  roomOwner: boolean
  /** An administrator of this registry, speaking as themselves. */
  admin: boolean
}

/** Whether the line can be erased at all: a written line or a shared file that was not erased yet, also one that was taken
 *  back (what it was is no longer known here: the registry says). A support thread's lines and system lines stay. */
export function erasable(m: ErasableMsg | null | undefined, threadKind: string): boolean {
  if (!m || !m.id || m.erased || threadKind === 'support' || m.sender_ptype === 'system') return false
  if (m.deleted) return true
  return m.kind === 'text' || (m.kind === 'card' && m.card?.type === 'media')
}

export function offerErase(m: ErasableMsg | null | undefined, threadKind: string, who: Eraser): boolean {
  return erasable(m, threadKind) && (who.mine || who.ownAgentLine || who.roomOwner || who.admin)
}

/** The translation keys of a mark, its reason and a copy's state, each with its English. */
export const MARK_KEYS: Record<string, [string, string]> = {
  author: ['ourstate.erase.markAuthor', 'Erased by its author on {date}. Reason: {reason}.'],
  owner: ['ourstate.erase.markOwner', "Erased by the room's owner on {date}. Reason: {reason}."],
  admin: ['ourstate.erase.markAdmin', 'Erased by an administrator on {date}. Reason: {reason}.'],
}

export const REASON_KEYS: Record<EraseReason, [string, string]> = {
  personal_data: ['ourstate.erase.reasonPersonal', 'personal data'],
  secret: ['ourstate.erase.reasonSecret', 'a password or key'],
  insult: ['ourstate.erase.reasonInsult', 'an insult'],
  mistake: ['ourstate.erase.reasonMistake', 'by mistake'],
  other: ['ourstate.erase.reasonOther', 'something else'],
}

export const COPY_KEYS: Record<EraseCopy['state'], [string, string]> = {
  erased: ['ourstate.erase.copyErased', 'Erased at {registry}.'],
  taken_back: ['ourstate.erase.copyTakenBack', 'Taken back at {registry}, not erased there.'],
  waiting: ['ourstate.erase.copyWaiting', 'Still waiting for {registry}.'],
  set_aside: ['ourstate.erase.copySetAside', 'Did not reach {registry}.'],
}

type T = (key: string, fallback: string) => string
type Tp = (key: string, fallback: string, values: Record<string, string | number>) => string

export function reasonLabel(reason: string | null | undefined, t: T): string {
  const k = REASON_KEYS[reason as EraseReason] || REASON_KEYS.other
  return t(k[0], k[1])
}

/** The mark's date: the day and the time, short enough for a phone. */
export function markDate(iso: string | null | undefined, locale: string): string {
  const d = new Date(String(iso || ''))
  return Number.isFinite(d.getTime()) ? d.toLocaleString(locale, { dateStyle: 'medium', timeStyle: 'short' }) : ''
}

/** The sentence a tombstone with a mark shows. */
export function markLine(mark: ErasedMark, date: string, t: T, tp: Tp): string {
  const k = MARK_KEYS[String(mark.by)] || MARK_KEYS.admin
  return tp(k[0], k[1], { date, reason: reasonLabel(mark.reason, t) })
}

export function copyLine(copy: EraseCopy, tp: Tp): string {
  const k = COPY_KEYS[copy.state] || COPY_KEYS.waiting
  return tp(k[0], k[1], { registry: String(copy.registry || '').replace(/^https?:\/\//, '') })
}
