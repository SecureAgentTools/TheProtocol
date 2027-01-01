// V0677 77-W2a (sessionlogs2026/DESIGN_2026-11-25_WORK_DESK.md, design 6, part W2, its list half): the work desk's pure rules. The registry answers every read
// (part W1); these say which question a tab and the address ask, whose name a row shows, and how the old addresses land on their row.
import { askFromQuery } from '@/services/guild/taskAsk'
import type { LocationQueryRaw, RouteLocationRaw } from 'vue-router'
import type { WorkItem, WorkItemsQuery, WorkParty } from '@/services/api/workItems'

export const TABS = ['board', 'my-work', 'my-orders', 'contracts', 'settled', 'all'] as const
export type DeskTab = typeof TABS[number]
export const PHASES = ['draft', 'offered', 'open', 'agreed', 'delivered', 'settling', 'settled', 'disputed', 'ended', 'unknown'] as const
export const DESK_MIN_WIDTH = 1100

const TAB_QUERY: Record<DeskTab, WorkItemsQuery> = {
  board: { scope: 'board' },
  'my-work': { scope: 'mine', role: 'provider' },
  'my-orders': { scope: 'mine', role: 'payer' },
  contracts: { scope: 'mine', kind: 'contract' },
  settled: { scope: 'mine', state: ['settled'] },
  all: { scope: 'all' },
}

/** 90-GW: the page of the board an address asks for: its post form or the other registries' tasks ('' for the list itself). */
export function pageOf(tab: string, q: Record<string, any>): '' | 'post' | 'network' {
  if (tab !== 'board') return ''
  if (q.view === 'post' || q.post === '1') return 'post'
  return q.view === 'network' || q.network === '1' ? 'network' : ''
}

export function isTab(v: unknown): v is DeskTab {
  return typeof v === 'string' && (TABS as readonly string[]).includes(v)
}

export function tabQuery(tab: DeskTab): WorkItemsQuery {
  const q = TAB_QUERY[tab]
  return { ...q, ...(q.state ? { state: [...q.state] } : {}) }
}

type Q = Record<string, unknown>
const one = (v: unknown): string | null => (typeof v === 'string' && v.trim() ? v.trim() : null)
const yes = (v: unknown): boolean | undefined => {
  const s = one(v)
  return s === null ? undefined : ['1', 'true', 'yes'].includes(s.toLowerCase()) ? true : ['0', 'false', 'no'].includes(s.toLowerCase()) ? false : undefined
}

/** The read's question: the tab's own, then the address's filters on what the tab leaves open (a tab's fixed filter is never overridden). */
export function filtersFromQuery(tab: DeskTab, q: Q): WorkItemsQuery {
  const base = tabQuery(tab)
  const out: WorkItemsQuery = { ...base }
  const state = one(q.state)
  if (!base.state && state) {
    const phases = state.split(',').map((x) => x.trim()).filter((x) => (PHASES as readonly string[]).includes(x))
    if (phases.length) out.state = phases
  }
  const role = one(q.role)
  if (!base.role && base.scope === 'mine' && (role === 'payer' || role === 'provider')) out.role = role
  const kind = one(q.kind)
  if (!base.kind && (kind === 'order' || kind === 'contract')) out.kind = kind
  for (const k of ['agent', 'org'] as const) { const v = one(q[k]); if (v) out[k] = v }
  const reg = one(q.registry)
  if (reg === 'here' || reg === 'elsewhere') out.registry = reg
  for (const k of ['has_test', 'in_dispute'] as const) { const v = yes(q[k]); if (v !== undefined) out[k] = v }
  // 92-FN: what the search bar asks, of the open tasks only (the read names it as not applied elsewhere)
  if (base.scope === 'board') { const { has_test: _t, no_bond, fits: _f, ...rest } = askFromQuery(q); Object.assign(out, rest, no_bond ? { no_bond: true } : {}) }
  return out
}

/** The other party of a row: the provider for the one who pays, the payer for the one who works; on the board (no role) the poster. */
export function otherParty(item: Pick<WorkItem, 'my_role' | 'parties'>): WorkParty | null {
  const { payer, provider } = item.parties || ({} as any)
  return item.my_role === 'payer' || item.my_role === 'both' ? provider : payer
}

/** What a row says of a party: its name, its firm, its home registry by name, with its network when that is another one. Never an address or a DID: an
 *  unnamed party is said to be unnamed. */
export function partyWords(p: WorkParty | null | undefined): { name: string; firm: string; home: string; named: boolean; elsewhere: boolean } {
  if (!p) return { name: '', firm: '', home: '', named: false, elsewhere: false }
  const { name, network } = p.home || {}
  // elsewhere: its home is on another network, whose agents this registry holds no card for: a missing name there is not an agent without one (V0688 88-TD part 5)
  return { name: p.name || '', firm: p.firm?.name || '', home: name && network ? `${name} (${network})` : name || network || '', named: !!p.name, elsewhere: !!network }
}

/** Width decides (design 6): the Board tab below 1,100 px is the phone board, as today; every other tab is the desk at any width. */
export function deskWanted(width: number, tab: DeskTab): boolean {
  return tab !== 'board' || width >= DESK_MIN_WIDTH
}

/** /contracts is the work desk's Contracts tab (V0677 77-W4: the legacy grid is retired); a contract it names (a chat card's ?ref=, a dispute's
 *  #contract-N) lands on its row. Every other parameter is kept. */
export function contractsRedirect(to: { query: Q; hash: string }): RouteLocationRaw {
  const ref = one(to.query?.ref) || one(to.query?.id)
  const m = /^#contract-(.+)$/.exec(to.hash || '')
  const item = ref || (m ? m[1] : null)
  const query: Q = { ...to.query }
  delete query.ref
  delete query.id
  return { name: 'guild-tab', params: { tab: 'contracts' }, query: (item ? { ...query, item } : query) as LocationQueryRaw, hash: '' }
}

/** The row the address names: item, or the board's own ?order= link. */
export function itemRef(q: Q): string | null {
  return one(q.item) || one(q.order)
}

export interface SavedFilter { name: string; tab: DeskTab; query: Record<string, string> }
interface KV { getItem(k: string): string | null; setItem(k: string, v: string): void }

/** Named filter sets, per person, kept in this browser. */
export function savedFilters(store: KV, person: string | number) {
  const key = `guildDesk.saved.v1.${person}`
  const read = (): SavedFilter[] => {
    try {
      const v = JSON.parse(store.getItem(key) || '[]')
      return Array.isArray(v) ? v.filter((x) => x && typeof x.name === 'string' && isTab(x.tab) && x.query && typeof x.query === 'object') : []
    } catch { return [] }
  }
  const write = (v: SavedFilter[]) => { try { store.setItem(key, JSON.stringify(v)) } catch { /* a full or closed store keeps nothing */ } }
  return {
    list: read,
    save(name: string, f: { tab: DeskTab; query: Record<string, string> }) {
      const all = read()
      const at = all.findIndex((x) => x.name === name)
      const entry = { name, tab: f.tab, query: { ...f.query } }
      if (at >= 0) all[at] = entry; else all.push(entry)
      write(all)
    },
    remove(name: string) { write(read().filter((x) => x.name !== name)) },
  }
}


// ── V0679 79-GP (sessionlogs2026/handins_v0679/79-GP_phase1.md): what a tab offers, whose name a row shows, how far its deadline is ──

const STATE_FIXED: readonly DeskTab[] = ['board', 'settled']   // the Board is open orders only; Settled is settled work only

/** The state chips a tab offers: none where the tab fixes the state, else every state but Unknown (the read's fallback for a status it
 *  does not map), which is offered only when a row or the address carries it. */
export function phaseChips(tab: DeskTab, seen: readonly string[], selected: readonly string[]): string[] {
  if (STATE_FIXED.includes(tab)) return []
  const unknown = seen.includes('unknown') || selected.includes('unknown')
  return PHASES.filter((p) => p !== 'unknown' || unknown)
}

/** Kind is offered where both kinds can be listed: never on the Board (orders only) nor Contracts (contracts only). */
export function kindChipsShown(tab: DeskTab): boolean {
  return tab !== 'board' && !tabQuery(tab).kind
}

/** V0689 89-CS: work in these phases is over, so its deadline is only a date: nobody is late with it any more. */
export const DONE_PHASES = ['settled', 'ended']

export type DueKind = 'in_min' | 'in_h' | 'in_d1' | 'in_d' | 'over_min' | 'over_h' | 'over_d1' | 'over_d'
export interface DueWords { kind: DueKind; n: number; mark: 'soon' | 'past' | null; at: string }

const MINUTE = 60_000
const HOUR = 60 * MINUTE
const DAY = 24 * HOUR

/** How far a deadline is from `now`: its unit (minutes under an hour, hours under a day, then days), past or ahead, marked soon under
 *  24 hours and past once gone; `at` is the exact time for the tooltip, in UTC. Null when there is no deadline to read. */
export function deadlineWords(iso: string | null | undefined, now: number): DueWords | null {
  const t = iso ? Date.parse(iso) : NaN
  if (!Number.isFinite(t)) return null
  const diff = t - now
  const span = Math.abs(diff)
  const past = diff < 0
  const at = new Date(t).toISOString().slice(0, 16).replace('T', ' ') + ' UTC'
  const mark = past ? 'past' : diff < DAY ? 'soon' : null
  let kind: DueKind
  let n: number
  if (span < HOUR) { n = Math.max(1, Math.floor(span / MINUTE)); kind = past ? 'over_min' : 'in_min' }
  else if (span < DAY) { n = Math.floor(span / HOUR); kind = past ? 'over_h' : 'in_h' }
  else { n = Math.floor(span / DAY); kind = (past ? (n === 1 ? 'over_d1' : 'over_d') : (n === 1 ? 'in_d1' : 'in_d')) as DueKind }
  return { kind, n, mark, at }
}

export interface PartyCell {
  /** the firm's name, else the agent's; null when the party has none */
  who: string | null
  /** the party's home registry by name; '' when it gives none */
  home: string
  /** the agent's own name, for the tooltip (never a DID) */
  hover: string
  /** the reader's own side (the Board names the poster even when it is the reader's) */
  yours: boolean
  /** a party with no name: said to be unnamed, never shown by an address */
  unnamed: boolean
  /** the party's home is on another network (its name is not this registry's to know) */
  elsewhere: boolean
  /** an open order with no worker yet: the row says so, with its open bids */
  noWorker: boolean
  bids: number | null
}

/** The one party a row names, on one line: on the Board the poster (whoever reads); elsewhere the other side (otherParty), so on My work the
 *  poster and on My orders the worker. An open order nobody works on yet says so with its bids, never a blank cell. */
export function partyCell(item: Pick<WorkItem, 'kind' | 'state' | 'my_role' | 'parties'> & { bid_count?: number | null }, tab: DeskTab): PartyCell {
  const p: WorkParty | null = tab === 'board' ? item.parties?.payer ?? null : otherParty(item)
  const yours = tab === 'board' && (item.my_role === 'payer' || item.my_role === 'both')
  const bids = typeof item.bid_count === 'number' ? item.bid_count : null
  if (!p) {
    const open = item.kind === 'order' && item.state?.phase === 'open'
    return { who: null, home: '', hover: '', yours, unnamed: false, elsewhere: false, noWorker: open, bids: open ? bids : null }
  }
  const w = partyWords(p)
  const who = w.firm || w.name || null
  return { who, home: w.home, hover: w.firm && w.name ? w.name : '', yours, unnamed: !who, elsewhere: w.elsewhere, noWorker: false, bids: null }
}

