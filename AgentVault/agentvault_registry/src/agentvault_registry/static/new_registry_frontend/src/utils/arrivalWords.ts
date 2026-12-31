/**
 * 91-AR section 6: who paid, in words, for every page that shows a payment from another registry (the statement, an
 * organization's Books).
 *
 * A note is the payer's own word, and anybody can send a small payment with such a text. So it is written as the payer's
 * note, beside the payer and never as "paid for", and it links only where this registry has the order or the contract.
 */
import type { ArrivalWork } from '@/services/api/teg'

type T = (key: string, params?: Record<string, any>) => string
export interface NoteWords { words: string; to: string | null }

export function noteWords(note: string | null | undefined, work: ArrivalWork | null | undefined, t: T): NoteWords | null {
  if (!note) return null
  let said = note
  if (work?.kind === 'order') said = t('arrival.order', { id: work.id })
  else if (work?.kind === 'contract') said = t('arrival.part', { id: work.id, seq: work.seq })
  const page = work?.kind === 'order' ? 'orders' : work?.kind === 'contract' ? 'contracts' : null
  return { words: t('arrival.payerNote', { note: said }), to: work?.here && page ? `/guild/${page}/${encodeURIComponent(work.id)}` : null }
}

/** The registry a payment came from, or that it came from another one. */
export function fromWords(registry: string | null | undefined, t: T): string {
  return registry ? t('arrival.from', { registry }) : t('statement.fromElsewhere')
}

/** The kinds of the Books' rows that only the ledger has: a payment from another registry, or one that came back from there. */
export const ARRIVED_KINDS = ['payment.arrived', 'payment.came_back']

export interface ArrivalRow {
  kind: string; amount?: string | null; at?: string | null; counterparty?: string | null
  registry?: string | null; memo?: string | null; work?: ArrivalWork | null
}

/** Such a row as a line of an organization's money movements. `named`: the payer's name, where a card here has one. */
export function arrivalMove(r: ArrivalRow, named: string | null | undefined, short: (did: string) => string, t: T) {
  const payer = named || (r.counterparty ? short(r.counterparty) : t('arrival.payerUnnamed'))
  return {
    way: 'received' as const, amount: r.amount, at: r.at,
    who: r.kind === 'payment.came_back' ? t('statement.cameBack') : `${payer}, ${fromWords(r.registry, t)}`,
    memo: noteWords(r.memo, r.work, t)?.words || '',
  }
}
