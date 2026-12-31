/** 91-CP (DESIGN_91CH section 14): what a read of a contract or an order says about ending a dispute without a ruling and about
 *  changed terms, and what a page may take from it. Nothing here decides a way: `ways` comes from the registry's own rule. */
export type Side = 'payer' | 'worker'
export type Rail = 'contract' | 'order'

export interface SplitTerms { to_worker: string; to_payer: string }
export interface DateTerms { part?: number; until: string }
export interface PartTerms { seq?: number; title: string; amount: string; due_at?: string | null; terms?: Record<string, any> }
export interface ListTerms { parts: PartTerms[]; deadline?: string | null }

export interface Proposal {
  number: number
  kind: 'split' | 'date' | 'terms'
  by: Side
  waits_for: Side | null
  terms: any
  /** what was held when it was proposed; null for a later date and new terms, which split nothing */
  held: string | null
  words?: string | null
  digest: string
  made_at?: string | null
  until: string
  answer: string | null
  answered_at?: string | null
  stopped?: boolean
}

export interface Ways {
  pay?: { seq?: number; delivery?: number; amount: string; needs_until: boolean }
  let_go?: { needs_until: boolean }
  give_back?: { amount: string }
  propose?: { kinds: string[]; held: string }
}

export interface WorkRead {
  status?: string
  proposals?: Proposal[] | null
  ways?: { payer?: Ways; worker?: Ways } | null
  pay_refused?: { code: string } | null
  ended_as?: string | null
}

export const other = (side: Side): Side => (side === 'payer' ? 'worker' : 'payer')

/** The one proposal that can still be answered: no answer yet, and its date lies ahead. */
export function openProposal(read: WorkRead | null | undefined, now: number): Proposal | null {
  return (read?.proposals || []).find(p => p.answer == null && Date.parse(p.until) > now) || null
}

/** The proposals that are over, the newest first; one whose date passed without an answer says `lapsed`. */
export function overProposals(read: WorkRead | null | undefined, now: number): Array<Proposal & { answer: string }> {
  return (read?.proposals || []).filter(p => p.answer != null || Date.parse(p.until) <= now)
    .map(p => ({ ...p, answer: p.answer ?? 'lapsed' })).reverse()
}

export const waysOf = (read: WorkRead | null | undefined, side: Side | null): Ways => (side ? read?.ways?.[side] || {} : {})

/** Whether the block has anything to show. */
export function hasWays(read: WorkRead | null | undefined, side: Side | null, now: number): boolean {
  return !!(read?.proposals?.length || Object.keys(waysOf(read, side)).length
    || (side === 'payer' && read?.status === 'disputed' && read?.pay_refused && now > 0))
}

/** The end of the chosen day, as the routes take a time: ISO with a zone. */
export const endOfDay = (day: string): string => (day ? new Date(`${day}T23:59:00`).toISOString() : '')

/** A part that is not handed in: what a change of the terms may touch. */
export interface OpenPart { seq: number; title: string; amount: string; due_at?: string | null; terms?: Record<string, any> }

export const openParts = (parts: any[] | null | undefined): OpenPart[] => (parts || []).filter(m => m.status === 'pending')
  .map(m => ({ seq: m.seq, title: m.title, amount: String(m.amount), due_at: m.due_at ?? null, ...(m.terms ? { terms: m.terms } : {}) }))

export const dayOf = (iso: string | null | undefined): string => (iso ? iso.slice(0, 10) : '')
