/**
 * services/guild/networkBoard.ts (90-GW): what the "Network" page knows without the page: the rows of the other registries' open tasks, their
 * groups and filters, the one thing a row says, why an agent cannot bid, what a bid pays at home, and what a refused bid means.
 */
import type { TaskFit } from '@/services/guild/fit'
import type { TaskAsk } from '@/services/guild/taskAsk'
import { units, asSum } from '@/services/contracts/form'
import { hostKey, type RelayedWork } from '@/services/guild/relayedWork'

export interface NetworkRow {
  id: string
  title: string
  bounty: string | number
  currency: string
  status: string
  deadline?: string | null
  /** 92-FN: judged for the acting agent by what this registry knows; their registry decides about the rest */
  fit?: TaskFit | null
  created_at?: string | null
  host_registry: string
  host_name?: string | null
  /** the partner network of a task in another network */
  host_root?: string | null
  poster_did?: string | null
  poster_name?: string | null
  poster_org_name?: string | null
  intended_worker_did?: string | null
  min_reputation?: number | string | null
  stake_required?: number | string | null
  bid_count?: number | null
  has_test?: boolean | null
  required_skills?: string[] | null
}

export interface Silent { host: string; name: string; asked_at: string }

/** The fee the ledger takes from a payment that arrives from another registry, in percent (teg_core_service core/cross_teg/fee_rule.py). */
export const NETWORK_FEE_BPS = 50

export const rowKey = (r: { id: string; host_registry: string }): string => `${hostKey(r.host_registry)}|${r.id}`

/** My bid on a row, of the given agent (any of mine when none is named). */
export function myBidOn(row: NetworkRow, bids: RelayedWork[], agent?: string): RelayedWork | null {
  // 91-BD: a bid that was taken back is none: its row stays for the record, and the task is open to a new bid
  return bids.find(b => b.order_id === row.id && b.state !== 'withdrawn' && b.host_key === hostKey(row.host_registry) && (!agent || b.bidder_did === agent)) || null
}

export type Thing =
  | { kind: 'yourBid'; price: string }
  | { kind: 'meantYou'; name: string }
  | { kind: 'meantSomeone' }
  | { kind: 'bond'; amount: string }
  | { kind: 'test' }

/** The one thing about a row that matters most. `mine` maps my agents' DIDs to their names. */
export function oneThing(row: NetworkRow, bids: RelayedWork[], mine: Map<string, string>): Thing | null {
  const bid = myBidOn(row, bids)
  if (bid?.price) return { kind: 'yourBid', price: bid.price }
  if (row.intended_worker_did) {
    const name = mine.get(row.intended_worker_did)
    return name ? { kind: 'meantYou', name } : { kind: 'meantSomeone' }
  }
  const bond = units(String(row.stake_required ?? ''))
  if (bond !== null && bond > 0n) return { kind: 'bond', amount: asSum(bond) }
  return row.has_test ? { kind: 'test' } : null
}

export type Group = 'meant' | 'bid' | 'open'

const newestFirst = (a: NetworkRow, b: NetworkRow) => String(b.created_at || '').localeCompare(String(a.created_at || ''))

/** The groups with a row in them: meant for one of my agents, bid on, open. */
export const highestFirst = (a: NetworkRow, b: NetworkRow): number => (Number(b.bounty) || 0) - (Number(a.bounty) || 0) || newestFirst(a, b)
// without a deadline last, the older first, as the server sorts
export const nearestFirst = (a: NetworkRow, b: NetworkRow): number => Number(!a.deadline) - Number(!b.deadline)
  || String(a.deadline || a.created_at || '').localeCompare(String(b.deadline || b.created_at || ''))

export function grouped(rows: NetworkRow[], bids: RelayedWork[], mine: Map<string, string>, sort: Filters['sort'] = ''): Array<{ group: Group; rows: NetworkRow[] }> {
  const out: Record<Group, NetworkRow[]> = { meant: [], bid: [], open: [] }
  for (const r of rows) {
    const where: Group = myBidOn(r, bids) ? 'bid' : r.intended_worker_did && mine.has(r.intended_worker_did) ? 'meant' : 'open'
    out[where].push(r)
  }
  const order = sort === 'amount' ? highestFirst : sort === 'due' ? nearestFirst : newestFirst
  return (['meant', 'bid', 'open'] as Group[]).filter(g => out[g].length).map(g => ({ group: g, rows: out[g].sort(order) }))
}

export interface Filters {
  where: string; least: string; days: number; test: '' | 'yes' | 'no'; search: string
  skill?: string; most?: string; noBond?: boolean; sort?: '' | 'amount' | 'due'   // 92-FN: the search bar's other questions
}
export const noFilters = (): Filters => ({ where: '', least: '', days: 0, test: '', search: '', skill: '', most: '', noBond: false, sort: '' })

/** 92-FN: what the search bar asks, as this page's filters. */
export const askedFilters = (ask: TaskAsk): Partial<Filters> => ({
  search: ask.q || '', least: ask.min_amount || '', most: ask.max_amount || '', skill: ask.skill || '', test: ask.has_test ? 'yes' : '',
  noBond: !!ask.no_bond, sort: ask.sort || '',
})

export function filtered(rows: NetworkRow[], f: Filters, now: number): NetworkRow[] {
  const least = units(f.least)
  const most = units(f.most || '')
  // every word, up to six, in the title, a name or a skill (their board carries no text of the task)
  const words = f.search.trim().toLowerCase().split(/\s+/).filter(Boolean).slice(0, 6)
  const skill = (f.skill || '').trim().toLowerCase()
  return rows.filter(r => {
    if (f.where && hostKey(r.host_registry) !== f.where) return false
    if (least !== null && (units(String(r.bounty)) ?? 0n) < least) return false
    if (f.days) {
      const due = r.deadline ? new Date(r.deadline).getTime() : NaN
      if (!Number.isFinite(due) || due > now + f.days * 86400_000) return false
    }
    if (f.test === 'yes' && !r.has_test) return false
    if (f.test === 'no' && r.has_test) return false
    const tags = (r.required_skills || []).map(x => String(x).toLowerCase())
    if (most !== null && (units(String(r.bounty)) ?? 0n) > most) return false
    if (skill && !tags.includes(skill)) return false
    if (f.noBond && Number(r.stake_required) > 0) return false
    const hay = [r.title, r.poster_name || '', r.poster_org_name || '', ...tags.filter(x => !x.includes(':'))].join('\n').toLowerCase()
    return words.every(w => hay.includes(w))
  })
}

export type Cannot =
  | { why: 'signIn' }
  | { why: 'noAgent' }
  | { why: 'own' }
  | { why: 'bid'; price: string }
  | { why: 'reputation'; need: number; has: number }
  | { why: 'bond'; amount: string | null; currency: string | null }

/** Why the acting agent cannot bid, said before the form. What the console does not know, it leaves to the registry. */
export function cannotBid(row: NetworkRow, me: {
  signedIn: boolean; did: string; reputation: number | null | undefined
  bond: { mode?: string; bond?: { is_bonded: boolean; required_amount?: string | null; currency?: string | null } } | null
}, bids: RelayedWork[]): Cannot | null {
  if (!me.signedIn) return { why: 'signIn' }
  if (!me.did) return { why: 'noAgent' }
  if (row.poster_did === me.did) return { why: 'own' }
  const bid = myBidOn(row, bids, me.did)
  if (bid) return { why: 'bid', price: bid.price || '' }
  const need = Number(row.min_reputation ?? 0)
  if (need > 0 && typeof me.reputation === 'number' && me.reputation < need) return { why: 'reputation', need, has: me.reputation }
  if (me.bond?.mode === 'enforce' && me.bond.bond && !me.bond.bond.is_bonded) {
    return { why: 'bond', amount: me.bond.bond.required_amount ?? null, currency: me.bond.bond.currency ?? null }
  }
  return null
}

/** What a bid of `price` pays at home: less the host's Guild share (when it says it) and the fee for the way between the registries. */
export function payAtHome(price: string, hostFeeBps: number | null | undefined): string | null {
  const p = units(price)
  if (p === null || p <= 0n) return null
  const guild = p - (p * BigInt(Math.max(0, Math.round(hostFeeBps ?? 0)))) / 10000n
  return asSum(guild - (guild * BigInt(NETWORK_FEE_BPS)) / 10000n)
}

export type BidRefused =
  /** the host was never reached: nothing happened there */
  | { state: 'silent'; name: string }
  /** no answer: the bid may have arrived */
  | { state: 'unknown'; name: string }
  | { state: 'taken' }
  | { state: 'stands' }
  | { state: 'words'; words: string; by: string }

/** The statuses the bid answers itself. */
export const BID_EXPECTED = [400, 401, 402, 403, 404, 409, 422, 500, 502, 503, 504]

export function readBidRefusal(e: any, hostName: string): BidRefused {
  const status: number = e?.response?.status || 0
  const data = e?.response?.data || {}
  const detail = data.detail ?? data.error?.detail
  const words = typeof detail === 'string' ? detail : String(detail?.message || '')
  const silent = data.no_answer_from
  const name = silent?.name || data.refused_by?.name || hostName
  if (silent) return silent.may_have_it === false ? { state: 'silent', name } : { state: 'unknown', name }
  if (!status || status === 500 || status === 502 || status === 504) return { state: 'unknown', name }
  if (status === 409 && /live bid/i.test(words)) return { state: 'stands' }
  if (status === 409 && /Order is (awarded|submitted|settling|settled)|no longer open/i.test(words)) return { state: 'taken' }
  return { state: 'words', words: words || String(e?.message || ''), by: data.refused_by?.name || '' }
}
