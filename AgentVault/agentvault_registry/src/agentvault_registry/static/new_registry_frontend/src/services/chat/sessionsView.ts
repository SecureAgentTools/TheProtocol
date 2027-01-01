/**
 * V0692 92-SP3: what the side of a chat shows of the owner's sessions, pure. The registry gives the last form of each role
 * and its sums by the hour; this turns them into rows (the most urgent on top), the one bar of the plan, and whether what
 * stands there is true now, true only for the moment of the last report, or left by a program somebody ended. The words are
 * the components' business.
 */
import type { Held, SessionAgent, SessionRole } from '@/services/api/agentSessions'

export type RowState = 'waits' | 'held' | 'opening' | 'closing' | 'works' | 'idle' | 'closed'
export type Action = 'call' | 'cancel' | 'close' | 'look' | 'stop'
export type KeeperState = 'live' | 'old' | 'stopped'

export interface SessionRow {
  id: string
  did: string
  role: string
  /** the agent's own name: what a line addresses */
  agentName: string
  /** the name in the row: the agent's, with its role when it has more than one */
  title: string
  state: RowState
  sinceMs: number
  statusText: string
  helpers: number
  memory: number | null
  mark: number | null
  hand: boolean
  by: string | null
  held: Held | null
  /** when the newest call of a held role came */
  calledMs: number | null
  tokens24: number
  actions: Action[]
  closeAsks: boolean
  disabled: boolean
}

export interface Plan {
  window: 'week' | 'five_hours'
  percent: number
  stop: number | null
  resetsMs: number | null
  full: boolean
  estimate: boolean
}

export interface SessionsView {
  present: boolean
  keeper: KeeperState
  /** when the last report came: the moment 'old' and 'stopped' rows speak of */
  lastMs: number
  rows: SessionRow[]
  openCount: number
  plan: Plan | null
  total24: number
  /** the first row that is called and does not open */
  held: SessionRow | null
  allClosed: boolean
}

export const EMPTY_SESSIONS: SessionsView = {
  present: false, keeper: 'live', lastMs: 0, rows: [], openCount: 0, plan: null, total24: 0, held: null, allClosed: false,
}

/** A closing session may be stopped by its owner after this long. */
export const STOP_AFTER_MS = 5 * 60_000
/** From this many rows on, the closed ones stand as one. */
export const FOLD_CLOSED_OVER = 8
/** The five hours take the bar's place when they are higher than the week and above this. */
export const FIVE_HOURS_FROM = 75

const RANK: Record<RowState, number> = { waits: 0, held: 1, opening: 2, closing: 3, works: 4, idle: 5, closed: 6 }
const OPEN_STATES: RowState[] = ['opening', 'works', 'idle', 'waits', 'closing']

const ms = (iso: string | null | undefined): number | null => {
  const n = Date.parse(String(iso || ''))
  return Number.isNaN(n) ? null : n
}

export const shortDid = (did: string): string => (did.length > 18 ? `…${did.slice(-10)}` : did)

function tokensOf(role: SessionRole): number {
  return (role.hours || []).reduce((sum, h) => sum + (h.used || []).reduce((a, b) => a + (Number(b) || 0), 0), 0)
}

function rowState(role: SessionRole): RowState {
  const s = role.form.state
  if (s === 'closed') return role.form.held ? 'held' : 'closed'
  return s
}

function actionsOf(state: RowState, hand: boolean, sinceMs: number, now: number, keeper: KeeperState): Action[] {
  if (hand) return []                                   // a person opened it in a window: the program leaves it alone
  if (keeper === 'stopped') return state === 'closed' ? ['call'] : []
  if (state === 'closed') return ['call']
  if (state === 'held') return ['cancel']
  if (state === 'waits') return ['look', 'stop']
  if (state === 'works' || state === 'idle') return ['close']
  if (state === 'closing') return now - sinceMs >= STOP_AFTER_MS ? ['stop'] : []
  return []
}

interface Found { agent: SessionAgent; role: SessionRole; receivedMs: number }

/** The keeper's part of the newest report that names a window, and its windows whose time has not passed. */
function windowsNow(found: Found[], now: number) {
  const newest = [...found].sort((a, b) => b.receivedMs - a.receivedMs)
  const from = newest.find((f) => {
    const w = f.role.form.keeper.windows
    return !!(w?.week || w?.five_hours)
  })
  if (!from) return null
  const k = from.role.form.keeper
  const live = (name: 'week' | 'five_hours') => {
    const w = k.windows?.[name]
    if (!w) return null
    const resets = ms(w.resets)
    return resets !== null && resets <= now ? null : { window: name, percent: Number(w.percent) || 0, resetsMs: resets }
  }
  return { k, stop: k.stop ?? null, week: live('week'), five: live('five_hours') }
}

/** The window that stops first, from the newest report that names one. A window whose time has passed says nothing. */
export function planOf(found: Found[], now: number): Plan | null {
  const got = windowsNow(found, now)
  if (!got) return null
  const { k, stop, week, five } = got
  const full = (w: { percent: number } | null) => !!w && stop !== null && w.percent >= stop
  let pick = week
  if (full(five) && (!full(week) || (five!.resetsMs || 0) > (week!.resetsMs || 0))) pick = five
  else if (!full(week) && five && (!week || (five.percent > week.percent && five.percent > FIVE_HOURS_FROM))) pick = five
  if (!pick) pick = five
  return pick ? { ...pick, stop, full: full(pick), estimate: !k.exact } : null
}

/** Both windows, the week first: opened wide, each can be read (V0692 92-SP4). */
export function plansOf(agents: SessionAgent[], now: number): Plan[] {
  const found: Found[] = []
  for (const agent of agents) {
    for (const role of agent.roles || []) {
      if (role?.form) found.push({ agent, role, receivedMs: ms(role.received) || 0 })
    }
  }
  const got = windowsNow(found, now)
  if (!got) return []
  const { k, stop } = got
  return [got.week, got.five].filter((w): w is NonNullable<typeof w> => !!w)
    .map((w) => ({ ...w, stop, full: stop !== null && w.percent >= stop, estimate: !k.exact }))
}

export function buildSessions(agents: SessionAgent[], now: number): SessionsView {
  const found: Found[] = []
  for (const agent of agents) {
    for (const role of agent.roles || []) {
      if (role?.form) found.push({ agent, role, receivedMs: ms(role.received) || 0 })
    }
  }
  if (!found.length) return EMPTY_SESSIONS
  const newest = found.reduce((a, b) => (b.receivedMs > a.receivedMs ? b : a))
  const k = newest.role.form.keeper
  const keeper: KeeperState = k.ended ? 'stopped' : now - newest.receivedMs > 2 * (k.next || 300) * 1000 ? 'old' : 'live'

  const rows = found.map(({ agent, role }) => {
    const form = role.form
    const state = rowState(role)
    const name = String(agent.name || '').trim() || shortDid(agent.did)
    const sinceMs = ms(form.since) || 0
    const hand = !!form.hand
    const line = agent.status
    const expires = ms(line?.expires_at)
    const calls = (role.calls || []).map((c) => ms(c.at)).filter((n): n is number => n !== null)
    const row: SessionRow = {
      id: `${agent.did}/${role.role}`, did: agent.did, role: role.role, agentName: name,
      title: (agent.roles.length > 1 && role.role !== 'main') ? `${name} · ${role.role}` : name,
      state, sinceMs,
      statusText: line?.text && (expires === null || expires > now) ? line.text : '',
      helpers: state === 'closed' || state === 'held' ? 0 : Number(form.helpers?.[0] || 0),
      memory: state === 'closed' || state === 'held' ? null : form.memory ?? null,
      mark: form.mark ?? null,
      hand, by: form.by ?? null, held: state === 'held' ? (form.held ?? null) : null,
      calledMs: state === 'held' && calls.length ? Math.max(...calls) : null,
      tokens24: tokensOf(role),
      actions: actionsOf(state, hand, sinceMs, now, keeper),
      closeAsks: state === 'works',
      disabled: keeper !== 'live',
    }
    return row
  })
  rows.sort((a, b) => RANK[a.state] - RANK[b.state])        // stable: within a state the registry's order stays

  const openCount = rows.filter((r) => OPEN_STATES.includes(r.state)).length
  const held = rows.find((r) => r.state === 'held') || null
  return {
    present: true, keeper, lastMs: newest.receivedMs, rows, openCount,
    plan: planOf(found, now),
    total24: rows.reduce((sum, r) => sum + r.tokens24, 0),
    held, allClosed: keeper === 'live' && openCount === 0 && !held,
  }
}

/** The mark that stands for all of them: the most urgent. */
export function urgentState(view: SessionsView): RowState | 'stopped' | 'old' {
  if (view.keeper !== 'live') return view.keeper
  return view.rows.length ? view.rows[0].state : 'closed'
}
