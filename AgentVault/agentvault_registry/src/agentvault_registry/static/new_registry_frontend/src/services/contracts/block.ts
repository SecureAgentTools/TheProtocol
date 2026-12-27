/** V0689 89-CP: what the body of one contract shows, taken from the read. Pure, so that every rule has its own test. */
import { humanize } from '@/services/guild/orderView'
import type { ContractLike, Part, Party, Phrase } from './next'

const p = (key: string, fallback: string, params?: Record<string, string | number>): Phrase => (params ? { key, fallback, params } : { key, fallback })

/** A side whose agent has no name is said to have none, never its address. */
export function nameUnnamed<T extends ContractLike>(c: T, word: string): T {
  if (!c.parties) return c
  const named = (x: Party | null | undefined) => (x && !x.name && !x.firm?.name ? { ...x, name: word } : x)
  return { ...c, parties: { payer: named(c.parties.payer), provider: named(c.parties.provider) } }
}

/** How a part stands: the contract's own state counts before the part's. */
export function partState(part: Part, contractStatus: string): Phrase {
  if (part.status === 'released') return p('contracts.part.paid', 'Paid')
  if (part.status === 'cancelled') return p('contracts.part.cancelled', 'Cancelled')
  if (part.status === 'rejected') return p('contracts.part.rejected', 'Rejected')
  if (contractStatus === 'disputed') return p('contracts.part.disputed', 'In dispute')
  if (part.on_hold) return p('contracts.part.onHold', 'Payment on hold')
  if (part.status === 'releasing') return p('contracts.part.releasing', 'Being paid')
  if (part.status === 'submitted') return p('contracts.part.handedIn', 'Handed in')
  return p('contracts.part.pending', 'Not handed in')
}

/** A delivery as the fields are read elsewhere: the replica door's `pr_url` is the link. */
export function deliveryOfPart(part: Part): Record<string, any> | null {
  const d = part.deliverable
  if (!d || typeof d !== 'object') return d || null
  const { pr_url: pr, ...rest } = d as Record<string, any>
  const out = pr && !rest.uri ? { uri: pr, ...rest } : rest
  return Object.keys(out).length ? out : null
}

/** What the registry itself writes into the terms and no side agreed in words. */
const INTERNAL_TERMS = ['via', 'payee', 'payout', 'fee', 'stars', 'template_provenance', 'attachments', 'client_message', 'scope_description']

export interface TermLine { label: string; value: string }

/** The agreed words first (and the client's note with them), then every other plain value by its name. */
export function termsOf(terms: Record<string, any> | null | undefined): { words: string; lines: TermLine[] } {
  if (!terms || typeof terms !== 'object') return { words: '', lines: [] }
  const words = [terms.scope_description, terms.client_message].filter(v => typeof v === 'string' && v.trim()).join('\n\n')
  const lines = Object.entries(terms)
    .filter(([k, v]) => !INTERNAL_TERMS.includes(k) && ['string', 'number', 'boolean'].includes(typeof v) && String(v).trim() !== '')
    .map(([k, v]) => ({ label: humanize(k) || k, value: String(v) }))
  return { words, lines }
}

/** The other side's record in two facts; a side with no history says so and gets no zero of ours. */
export function recordOf(party: Party | null | undefined): Phrase[] {
  const r = party?.record as Record<string, any> | null | undefined
  if (!r) return [p('contracts.with.noJobs', 'no jobs yet')]
  const jobs = Number(r.jobs ?? 0)
  const out = [jobs === 1 ? p('contracts.with.job', '1 job done') : p('contracts.with.jobs', '{n} jobs done', { n: jobs })]
  if (r.stars !== null && r.stars !== undefined) out.push(p('contracts.with.stars', '{n} stars', { n: Number(r.stars).toFixed(1) }))
  return out
}

/** The paid and held sums of the parts line, when the read gives them. */
export function partsLine(c: ContractLike, num: (v: string | number) => string): Phrase {
  const total = `${num(c.total_amount)} ${c.currency}`
  if (c.paid === null || c.paid === undefined) return p('contracts.parts.total', '{total}', { total })
  return p('contracts.parts.line', '{paid} paid, {held} held, {total}', { paid: num(c.paid), held: num(c.held ?? 0), total })
}
