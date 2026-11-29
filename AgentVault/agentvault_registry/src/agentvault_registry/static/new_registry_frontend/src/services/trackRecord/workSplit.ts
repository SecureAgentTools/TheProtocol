// V0677 77-R6 (order gwo_f00367e0685faa4083faaf22; DESIGN_2026-11-25_INHOUSE_WORK.md part R6): in-house work in the console.
//
// Under TRACK_RECORD_SPLIT_MODE=on (77-R2), a record's headline (its jobs, volume, stars, the marks and the proven rank) reads the work
// done FOR OTHERS, and beside it `split` counts each group: for_others (this registry knows both owners and they differ), in_house (one
// developer or one organization on both sides) and not_stated (the other party is homed elsewhere and its home stated no owner). The
// console shows all three, never hiding in-house or not-stated work, and never says "no verified work" of an agent whose work is all
// in-house. Under off (or from a registry before R2) there is no split, and every surface reads as it did.
// Only counts and volumes are published, never which job is which (track_record_detail's rows state no group, by design).

type TP = (key: string, fallback: string, params: Record<string, unknown>) => string

export const GROUPS = ['for_others', 'in_house', 'not_stated'] as const
export type Group = (typeof GROUPS)[number]

export interface GroupPart {
  jobs: number
  /** Per currency: an amount as the ledger writes it (text), and its jobs. */
  volume: Array<{ currency: string; total: string; jobs: number }>
}
export type WorkSplit = Record<Group, GroupPart>

function count(v: unknown): number {
  const n = Number(v)
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0
}

function volumes(v: unknown, countKey = 'jobs', amountKey = 'total'): GroupPart['volume'] {
  if (!Array.isArray(v)) return []
  return v.filter((x) => x && typeof x === 'object' && typeof x.currency === 'string')
    .map((x: any) => ({ currency: x.currency, total: String(x[amountKey] ?? x.total ?? '0'), jobs: count(x[countKey] ?? x.jobs) }))
}

/** An agent's split, from its summary or its compact (`split`); null where the registry states none (off, or a registry before R2). */
export function agentSplit(x: unknown): WorkSplit | null {
  const s = x && typeof x === 'object' ? (x as any).split : null
  if (!s || typeof s !== 'object' || !GROUPS.every((g) => s[g] && typeof s[g] === 'object')) return null
  const out = {} as WorkSplit
  for (const g of GROUPS) out[g] = { jobs: count(s[g].jobs), volume: volumes(s[g].volume) }
  return out
}

/** A firm's split of one side: delivered ({jobs, per_currency: [{currency, jobs, earned}]}) or commissioned ({orders, per_currency:
 *  [{currency, orders, paid}]}), each group read as jobs and volume. Null where none is stated. */
export function firmSplit(s: unknown, side: 'delivered' | 'commissioned'): WorkSplit | null {
  if (!s || typeof s !== 'object' || !GROUPS.every((g) => (s as any)[g] && typeof (s as any)[g] === 'object')) return null
  const [countKey, amountKey] = side === 'delivered' ? ['jobs', 'earned'] : ['orders', 'paid']
  const out = {} as WorkSplit
  for (const g of GROUPS) {
    const part = (s as any)[g]
    out[g] = { jobs: count(part[countKey]), volume: volumes(part.per_currency, countKey, amountKey) }
  }
  return out
}

/** Whether the split holds work beside the headline's (in-house or not stated). */
export function hasOtherWork(s: WorkSplit | null): boolean {
  return !!s && (s.in_house.jobs > 0 || s.not_stated.jobs > 0)
}

/** Every job the split counts, in any group: a record with any of it has history (never "no verified work" of in-house work). */
export function totalJobs(s: WorkSplit | null): number {
  return s ? GROUPS.reduce((n, g) => n + s[g].jobs, 0) : 0
}

/** One line for a card: "12 for others · 3 in-house · 1 not stated"; a group at zero is left out, for others always said. */
export function splitLine(s: WorkSplit, tp: TP): string {
  const parts = [tp('workSplit.forOthers', '{n} for others', { n: s.for_others.jobs })]
  if (s.in_house.jobs > 0) parts.push(tp('workSplit.inHouse', '{n} in-house', { n: s.in_house.jobs }))
  if (s.not_stated.jobs > 0) parts.push(tp('workSplit.notStated', '{n} not stated', { n: s.not_stated.jobs }))
  return parts.join(' · ')
}
