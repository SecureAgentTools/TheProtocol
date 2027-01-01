/**
 * V0692 92-SP4: the owner's sessions over the last 24 hours, pure: the lines of the day and its calls, what each used, and
 * the graph with its places, its lines and where a number may stand. The day, the table and the graph read the same hours
 * and the same calls, so their numbers agree. No words here: those are the components'.
 */
import type { SessionAgent, SessionRole } from '@/services/api/agentSessions'
import type { RowState } from '@/services/chat/sessionsView'

export const HOUR_MS = 3_600_000
export const DAY_MS = 24 * HOUR_MS
export const YOU = 'you'
/** A line is bright when its last call is this young. */
export const JUST_NOW_MS = 10 * 60_000
/** With more sessions than this the closed ones leave the ring. */
export const CLOSED_LEAVE_OVER = 8

export type Measure = 'weighed' | 'tokens'
export type Four = [number, number, number, number]
export type SegKind = 'works' | 'idle' | 'waits'
export interface Segment { from: number; to: number; kind: SegKind; level: number }
export type CallBy = 'you' | 'session' | 'order' | 'other'
export interface Call { at: number; to: string; from: string | null; by: CallBy }

const ms = (iso: string | null | undefined): number | null => {
  const n = Date.parse(String(iso || ''))
  return Number.isNaN(n) ? null : n
}

export const rowId = (did: string, role: string): string => `${did}/${role}`
export const didOf = (id: string): string => id.slice(0, id.lastIndexOf('/'))

/** Every reported role by its row's id, in the registry's own order. */
export function rolesById(agents: SessionAgent[]): Map<string, SessionRole> {
  const out = new Map<string, SessionRole>()
  for (const agent of agents) {
    for (const role of agent.roles || []) if (role?.form) out.set(rowId(agent.did, role.role), role)
  }
  return out
}

/** A fixed place for each session: those seen before keep theirs, a new one goes to the end. */
export function placeOrder(present: string[], seen: string[]): string[] {
  const here = new Set(present)
  const kept = seen.filter((id) => here.has(id))
  const had = new Set(kept)
  return [...kept, ...present.filter((id) => !had.has(id))]
}

/* ── what was used ── */
const four = (v: number[] | null | undefined): Four => [0, 1, 2, 3].map((i) => Number(v?.[i]) || 0) as Four
const add = (a: Four, b: Four): Four => [a[0] + b[0], a[1] + b[1], a[2] + b[2], a[3] + b[3]]
export const totalOf = (v: number[] | null | undefined): number => four(v).reduce((a, b) => a + b, 0)
export const NONE: Four = [0, 0, 0, 0]

/** Weights exist only when every hour that used anything was weighed: a mix would give false shares. */
export function hasWeights(roles: Iterable<SessionRole>): boolean {
  let some = false
  for (const role of roles) {
    for (const h of role.hours || []) {
      if (totalOf(h.used) > 0 && !h.weighed) return false
      if (totalOf(h.weighed) > 0) some = true
    }
  }
  return some
}

export function sumHours(role: SessionRole | undefined, measure: Measure): Four {
  return (role?.hours || []).reduce((sum, h) => add(sum, four(measure === 'weighed' ? h.weighed : h.used)), NONE)
}

/** How high a working stretch stands: its hour's amount against the largest hour of any session, 0 to 1. */
export function levels(roles: Map<string, SessionRole>, measure: Measure): (id: string, hour: number) => number {
  const by = new Map<string, number>()
  let max = 0
  for (const [id, role] of roles) {
    for (const h of role.hours || []) {
      const at = ms(h.hour)
      if (at === null) continue
      const n = totalOf(measure === 'weighed' ? h.weighed : h.used)
      by.set(`${id}@${Math.floor(at / HOUR_MS)}`, n)
      if (n > max) max = n
    }
  }
  return (id, hour) => (max ? (by.get(`${id}@${Math.floor(hour / HOUR_MS)}`) || 0) / max : 0)
}

/* ── the states of the day ── */
const changesOf = (role: SessionRole) => (role.changes || [])
  .map((c) => ({ at: ms(c.at), state: c.state, held: c.held }))
  .filter((c): c is { at: number; state: string; held: string | null | undefined } => c.at !== null && !!c.state)
  .sort((a, b) => a.at - b.at)

/** What a session was at, at one moment; null where the registry does not know (before the first change it kept). */
export function stateAt(role: SessionRole, t: number): RowState | null {
  const changes = changesOf(role)
  let state: string | undefined
  let held: string | null | undefined
  if (!changes.length) {
    const since = ms(role.form.since)
    if (since !== null && since <= t) { state = role.form.state; held = role.form.held }
  } else {
    for (const c of changes) {
      if (c.at > t) break
      state = c.state
      held = c.held
    }
  }
  if (!state) return null
  if (state === 'closed') return held ? 'held' : 'closed'
  return state as RowState
}

const kindOf = (s: RowState | null): SegKind | null => (s === 'works' || s === 'opening' || s === 'closing' ? 'works'
  : s === 'idle' || s === 'waits' ? s : null)

/** The stretches of one line between two moments. Working stretches are cut at the hours, for their height. */
export function segments(id: string, role: SessionRole, from: number, to: number, level: (id: string, hour: number) => number): Segment[] {
  const changes = changesOf(role)
  const marks = changes.length ? changes.map((c) => c.at) : [ms(role.form.since) ?? from]
  const points = [from, ...marks.filter((m) => m > from && m < to), to]
  const out: Segment[] = []
  for (let i = 0; i + 1 < points.length; i++) {
    const [a, b] = [points[i], points[i + 1]]
    const kind = b > a ? kindOf(stateAt(role, a)) : null
    if (!kind) continue
    if (kind === 'works') {
      for (let hour = Math.floor(a / HOUR_MS) * HOUR_MS; hour < b; hour += HOUR_MS) {
        out.push({ from: Math.max(a, hour), to: Math.min(b, hour + HOUR_MS), kind, level: level(id, hour) })
      }
    } else {
      const last = out[out.length - 1]
      if (last && last.kind === kind && last.to === a) last.to = b
      else out.push({ from: a, to: b, kind, level: 0 })
    }
  }
  return out
}

/* ── the calls ── */
/** Every call of the window, with the line it came from where that line is here. */
export function callsOf(order: string[], roles: Map<string, SessionRole>, from: number, to: number): Call[] {
  const out: Call[] = []
  for (const id of order) {
    for (const c of roles.get(id)?.calls || []) {
      const at = ms(c.at)
      if (at === null || at < from || at > to) continue
      const by = String(c.by || '')
      if (by === 'owner') { out.push({ at, to: id, from: YOU, by: 'you' }); continue }
      if (by === 'order') { out.push({ at, to: id, from: null, by: 'order' }); continue }
      if (!by.startsWith('did:')) { out.push({ at, to: id, from: null, by: 'other' }); continue }
      // an agent with more than one role: the role that was open then
      const theirs = order.filter((o) => o !== id && didOf(o) === by)
      const open = theirs.find((o) => {
        const s = stateAt(roles.get(o)!, at)
        return !!s && s !== 'closed' && s !== 'held'
      })
      out.push({ at, to: id, from: open ?? theirs[0] ?? null, by: 'session' })
    }
  }
  return out.sort((a, b) => a.at - b.at)
}

export interface CallsOfOne {
  byYou: number
  byOrder: number
  byOther: number
  bySessions: { ids: string[]; unknown: boolean; n: number }
  /** whom it called, those with the same count together, the most first */
  called: Array<{ ids: string[]; n: number }>
}

export function callsFor(id: string, calls: Call[]): CallsOfOne {
  const got = calls.filter((c) => c.to === id)
  const sessions = got.filter((c) => c.by === 'session')
  const to = new Map<string, number>()
  for (const c of calls) if (c.from === id) to.set(c.to, (to.get(c.to) || 0) + 1)
  const groups = new Map<number, string[]>()
  for (const [target, n] of to) groups.set(n, [...(groups.get(n) || []), target])
  return {
    byYou: got.filter((c) => c.by === 'you').length,
    byOrder: got.filter((c) => c.by === 'order').length,
    byOther: got.filter((c) => c.by === 'other').length,
    bySessions: {
      ids: [...new Set(sessions.map((c) => c.from).filter((f): f is string => !!f))],
      unknown: sessions.some((c) => !c.from), n: sessions.length,
    },
    called: [...groups.entries()].sort((a, b) => b[0] - a[0]).map(([n, ids]) => ({ n, ids })),
  }
}

/* ── the table ── */
export interface Usage {
  id: string
  parts: Four
  total: number
  /** of all sessions, 0 to 1 */
  share: number
  /** of this session, by its helpers; the registry counts it since the session opened. null where nothing is counted */
  helpersShare: number | null
  called: number
  helpers: number
}

export function usage(order: string[], roles: Map<string, SessionRole>, measure: Measure, calls: Call[]): Usage[] {
  const rows = order.map((id) => {
    const role = roles.get(id)
    const parts = sumHours(role, measure)
    const form = role?.form
    const all = totalOf(measure === 'weighed' ? form?.weighed : form?.used)
    const theirs = measure === 'weighed' ? form?.helpers_weighed : form?.helpers_used
    return {
      id, parts, total: totalOf(parts), share: 0,
      helpersShare: all > 0 && theirs ? Math.min(1, totalOf(theirs) / all) : null,
      called: calls.filter((c) => c.to === id).length,
      helpers: Number(form?.helpers?.[1] || 0),
    }
  })
  const sum = rows.reduce((a, r) => a + r.total, 0)
  for (const r of rows) r.share = sum ? r.total / sum : 0
  return rows.sort((a, b) => b.total - a.total)          // stable: equals keep their places
}

/* ── the graph ── */
export interface Point { x: number; y: number }
export interface Edge { from: string; to: string; count: number; lastAt: number; bright: boolean }
export interface Curve { p0: Point; p1: Point; p2: Point }

export const NODE_R = 0.19
export const CENTER_R = 0.3
export const BADGE_R = 0.085

/** The calls up to a moment as lines: one for each caller and called, you among the callers. */
export function edgesOf(calls: Call[], until: number): Edge[] {
  const by = new Map<string, Edge>()
  for (const c of calls) {
    if (!c.from || c.at > until) continue
    const key = `${c.from}>${c.to}`
    const e = by.get(key) || { from: c.from, to: c.to, count: 0, lastAt: 0, bright: false }
    e.count += 1
    e.lastAt = Math.max(e.lastAt, c.at)
    e.bright = until - e.lastAt <= JUST_NOW_MS
    by.set(key, e)
  }
  return [...by.values()]
}

/** The places on a circle of radius 1: the first on top, then with the clock. */
export function ringPlaces(ids: string[]): Map<string, Point> {
  return new Map(ids.map((id, i) => {
    const a = -Math.PI / 2 + (2 * Math.PI * i) / ids.length
    return [id, { x: Math.cos(a), y: Math.sin(a) }]
  }))
}

/** A node grows smaller when many share the ring. */
export const nodeRadius = (n: number): number => (n <= 1 ? NODE_R : Math.min(NODE_R, 0.72 * Math.sin(Math.PI / n)))

const len = (p: Point) => Math.hypot(p.x, p.y)
const unit = (p: Point): Point => {
  const l = len(p) || 1
  return { x: p.x / l, y: p.y / l }
}
const sub = (a: Point, b: Point): Point => ({ x: a.x - b.x, y: a.y - b.y })
const towards = (a: Point, b: Point, d: number): Point => {
  const u = unit(sub(b, a))
  return { x: a.x + u.x * d, y: a.y + u.y * d }
}
export const bezier = (c: Curve, t: number): Point => ({
  x: (1 - t) ** 2 * c.p0.x + 2 * (1 - t) * t * c.p1.x + t ** 2 * c.p2.x,
  y: (1 - t) ** 2 * c.p0.y + 2 * (1 - t) * t * c.p1.y + t ** 2 * c.p2.y,
})

/**
 * The curve of one line. Your own lines run straight through the inside. Neighbours are joined outside the ring, all others
 * around the middle; there and back take two different ways.
 */
export function curveOf(edge: Pick<Edge, 'from' | 'to'>, ids: string[], places: Map<string, Point>): Curve | null {
  const b = places.get(edge.to)
  if (!b) return null
  const n = ids.length
  const r = nodeRadius(n)
  if (edge.from === YOU) {
    const u = unit(b)
    const p0 = { x: u.x * CENTER_R, y: u.y * CENTER_R }
    const p2 = towards(b, p0, r + 0.02)
    return { p0, p1: { x: (p0.x + p2.x) / 2, y: (p0.y + p2.y) / 2 }, p2 }
  }
  const a = places.get(edge.from)
  if (!a) return null
  const i = ids.indexOf(edge.from)
  const j = ids.indexOf(edge.to)
  const forward = i < j
  const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }
  const across = unit({ x: -(b.y - a.y), y: b.x - a.x })        // turns round with the direction
  let p1: Point
  if (n <= 2) {
    p1 = { x: across.x * 0.95, y: across.y * 0.95 }
  } else if (Math.abs(i - j) === 1 || Math.abs(i - j) === n - 1) {
    const u = unit(mid)
    const k = forward ? 1.4 : 1.68
    p1 = { x: u.x * k, y: u.y * k }
  } else if (len(mid) < 0.05) {                                   // straight across the middle: round it
    const k = 2 * (CENTER_R + 0.14) + (forward ? 0 : 0.06)
    p1 = { x: across.x * k, y: across.y * k }
  } else {
    const u = unit(mid)
    const k = Math.max(0.5, 2 * (CENTER_R + 0.14) - len(mid)) + (forward ? 0 : 0.22)
    p1 = { x: u.x * k, y: u.y * k }
  }
  return { p0: towards(a, p1, r + 0.015), p1, p2: towards(b, p1, r + 0.035) }
}

const SAMPLES = Array.from({ length: 81 }, (_, k) => k / 80)

export interface Box { x0: number; y0: number; x1: number; y1: number }

/** A name near the top of the ring stands above its circle, every other one below. */
export const nameAbove = (p: Point): boolean => p.y < -0.7

/** A long name on two lines, broken after a hyphen, a dot, an underscore or a blank: names that begin alike stay told apart. */
export function nameLines(name: string, max: number): string[] {
  const parts = name.match(/[^-_. ]*[-_. ]|[^-_. ]+$/g) || [name]
  let first = ''
  while (parts.length && (!first || (first + parts[0]).trimEnd().length <= max)) first += parts.shift()
  const rest = parts.join('')
  return name.length <= max || !rest ? [name] : [first.trimEnd(), rest]
}

/** The room the names take under or over their circles; width and height in the ring's units, larger on a small screen. */
export function nameBoxes(ids: string[], places: Map<string, Point>, width: (id: string) => number, h: number | ((id: string) => number)): Box[] {
  const r = nodeRadius(ids.length)
  return ids.map((id) => {
    const p = places.get(id)!
    const tall = typeof h === 'number' ? h : h(id)
    const y0 = nameAbove(p) ? p.y - r - 0.02 - tall : p.y + r + 0.02
    const w = width(id)
    return { x0: p.x - w / 2, x1: p.x + w / 2, y0, y1: y0 + tall }
  })
}

const near = (p: Point, b: Box, d: number): boolean =>
  len({ x: p.x - Math.max(b.x0, Math.min(b.x1, p.x)), y: p.y - Math.max(b.y0, Math.min(b.y1, p.y)) }) < d

/**
 * The part of a line that stands clear of its two sessions' own names: a line starts at its circle's edge, so toward the
 * side the name stands on it would run through it. Cut back at either end; a line with nothing left stays as it was.
 */
export function clearOfNames(c: Curve, from?: Box, to?: Box): Curve {
  const hit = (k: number, b?: Box) => !!b && near(bezier(c, SAMPLES[k]), b, 0.02)
  let lo = 0
  let hi = SAMPLES.length - 1
  const half = hi / 2
  for (let k = 0; k <= half; k++) if (hit(k, from)) lo = k + 1
  for (let k = SAMPLES.length - 1; k >= half; k--) if (hit(k, to)) hi = k - 1
  if (lo >= hi) return c
  // the same curve between two of its points: the middle point is taken once from each
  const at = (u: number, v: number): Point => ({
    x: (1 - u) * (1 - v) * c.p0.x + ((1 - u) * v + u * (1 - v)) * c.p1.x + u * v * c.p2.x,
    y: (1 - u) * (1 - v) * c.p0.y + ((1 - u) * v + u * (1 - v)) * c.p1.y + u * v * c.p2.y,
  })
  return { p0: at(SAMPLES[lo], SAMPLES[lo]), p1: at(SAMPLES[lo], SAMPLES[hi]), p2: at(SAMPLES[hi], SAMPLES[hi]) }
}

/**
 * Where the number of a line may stand: on its own line and clear of every other line, of the circles, the names and the
 * other numbers. A line with no such place shows no number (the card names the count).
 */
export function badgePlaces(edges: Edge[], ids: string[], places: Map<string, Point>, names: Box[] = []): Map<Edge, Point> {
  const curves = edges.map((e) => ({ e, c: curveOf(e, ids, places) })).filter((x): x is { e: Edge; c: Curve } => !!x.c)
  const lines = curves.map((x) => ({ e: x.e, points: SAMPLES.map((t) => bezier(x.c, t)) }))
  const r = nodeRadius(ids.length)
  const out = new Map<Edge, Point>()
  for (const { e, c } of [...curves].sort((a, b) => b.e.count - a.e.count)) {
    if (e.count < 2) continue
    const ts = e.from === YOU ? [0.42, 0.3, 0.55, 0.2, 0.68, 0.8] : [0.5, 0.4, 0.6, 0.3, 0.7, 0.22, 0.78, 0.15, 0.85]
    const spot = ts.map((t) => bezier(c, t)).find((p) =>
      lines.every((l) => l.e === e || l.points.every((q) => len(sub(p, q)) >= BADGE_R))
      && [...places.values()].every((node) => len(sub(p, node)) >= r + BADGE_R)
      && (e.from === YOU || len(p) >= CENTER_R + BADGE_R)
      && names.every((box) => !near(p, box, BADGE_R * 0.8))
      && [...out.values()].every((q) => len(sub(p, q)) >= 2 * BADGE_R))
    if (spot) out.set(e, spot)
  }
  return out
}

export const pathOf = (c: Curve): string => {
  const f = (p: Point) => `${p.x.toFixed(3)} ${p.y.toFixed(3)}`
  return `M ${f(c.p0)} Q ${f(c.p1)} ${f(c.p2)}`
}
