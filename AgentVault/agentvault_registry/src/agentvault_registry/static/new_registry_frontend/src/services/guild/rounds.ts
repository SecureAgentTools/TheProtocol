/**
 * V0691 91-CH: what an order's read says about a round of changes, for the pages that answer a delivery. Pure.
 * The registry decides: `may_ask` is there only while it would take the ask, `pay_refused` only while it refuses the payment, and
 * `hand_in_again.by` says who left the time that runs ('payer': a round; 'test': a failed test).
 */
import { appLocale } from '@/services/appLocale'

/** A date and time as the contract's page writes them: no year, no seconds. */
export const shortWhen = (iso: string): string =>
  new Date(iso).toLocaleString(appLocale(), { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })

export interface RoundRow {
  part: number
  round: number
  words: string
  until: string
  /** 'handed_in' | 'stays' | 'accepted' | 'disputed'; null while nothing answered it */
  answer: string | null
  asked_at?: string
  answered_at?: string | null
}

/** How a round stands: open, answered, or over without an answer. */
export type RoundWord = 'open' | 'handed_in' | 'stays' | 'accepted' | 'disputed' | 'unanswered'

export interface OrderRound {
  /** a round runs: the delivery is not rejected until it is answered or its date passes */
  open: boolean
  /** until when the time that runs lasts (a round's or a failed test's) */
  until: string | null
  /** what the last round asked for */
  words: string
  /** what became of the last round while the delivery waits: it came again, it stays, or nothing came */
  after: 'again' | 'stays' | 'none' | null
  mayAsk: { left: number; of: number } | null
  payRefused: boolean
  /** the order's date, which a round may not lie before */
  date: string | null
  rows: RoundRow[]
}

export function roundWord(row: RoundRow, now: number = Date.now()): RoundWord {
  if (row.answer === 'handed_in' || row.answer === 'stays' || row.answer === 'accepted' || row.answer === 'disputed') return row.answer
  return Date.parse(row.until) > now ? 'open' : 'unanswered'
}

export function orderRound(o: any, now: number = Date.now()): OrderRound {
  const rows: RoundRow[] = Array.isArray(o?.changes) ? o.changes : []
  const last = rows.length ? rows[rows.length - 1] : null
  const waits = String(o?.status || '') === 'submitted'
  const open = waits && o?.hand_in_again?.by === 'payer'
  let after: OrderRound['after'] = null
  if (waits && !open && last) {
    const word = roundWord(last, now)
    after = word === 'handed_in' ? 'again' : word === 'stays' ? 'stays' : word === 'unanswered' ? 'none' : null
  }
  return {
    open,
    until: o?.hand_in_again?.until ?? null,
    words: last?.words ?? '',
    after,
    mayAsk: waits && o?.may_ask ? o.may_ask : null,
    payRefused: waits && !!o?.pay_refused,
    date: o?.deadline ?? null,
    rows,
  }
}

/** The rounds listed under the work: for the one who does it, the round that runs stands at the hand-in already, once. */
export function listedRounds(rows: RoundRow[], runs: boolean, mine: boolean): RoundRow[] {
  return runs && mine ? rows.slice(0, -1) : rows
}

const HOUR = 3600_000

/** The date a form starts with: two days from now, or the work's own date where that is later; on the full hour. */
export function suggestedDate(date: string | null | undefined, now: number = Date.now()): string {
  const own = date ? Date.parse(date) : NaN
  const at = Math.max(Number.isNaN(own) ? 0 : own, now + 48 * HOUR)
  return localInput(new Date(Math.ceil(at / HOUR) * HOUR))
}

/** A date as an <input type="datetime-local"> takes it: the reader's own clock. */
export function localInput(d: Date): string {
  const two = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}T${two(d.getHours())}:${two(d.getMinutes())}`
}

/** The field's value as the registry takes it (an instant), or '' where the field holds no date. */
export function sentDate(field: string): string {
  const at = Date.parse(field)
  return Number.isNaN(at) ? '' : new Date(at).toISOString()
}

/** "You can ask for changes …": the same words for the first time and for the ones after it. */
export function leftWords(may: { left: number; of: number }, tp: (key: string, fallback: string, params?: Record<string, unknown>) => string): string {
  if (may.left >= may.of) {
    return may.of === 1 ? tp('guildOrderPage.askOnce', 'You can ask for changes once on this order.')
      : tp('guildOrderPage.askTimes', 'You can ask for changes {n} times on this order.', { n: may.left })
  }
  return may.left === 1 ? tp('guildOrderPage.askOnceMore', 'You can ask for changes once more on this order.')
    : tp('guildOrderPage.askMore', 'You can ask for changes {n} more times on this order.', { n: may.left })
}

/** The round that runs on a contract's parts, for the one who does the work: its date and, where the read carries them, its words. */
export function askedOfParts(parts: any[] | null | undefined, now: number = Date.now()): { until: string; words: string } | null {
  const part = (parts || []).find((p) => p?.status === 'submitted' && p.again_by === 'payer' && !!p.again_until && Date.parse(p.again_until) > now)
  if (!part) return null
  const rows: RoundRow[] = Array.isArray(part.changes) ? part.changes : []
  return { until: String(part.again_until), words: rows.length ? rows[rows.length - 1].words : '' }
}
