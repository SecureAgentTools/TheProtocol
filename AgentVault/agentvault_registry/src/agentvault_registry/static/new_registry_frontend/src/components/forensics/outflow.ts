/**
 * V0683 83-TR: the outflow walk across frames, as the console runs it.
 *
 * The walk starts on this frame (POST /admin/forensics/outflow). Every crossing to another frame comes back as a stub
 * with a `carry`; the console continues it on that frame's own registry with the session it holds there, and the lane
 * it gets back is stitched under the stub by the crossing's id. A frame this console holds no session on is a lane that
 * says "not measured": nothing is sent to it. Each frame records the query with its reason before it reads anything.
 *
 * The made-whole verdict asks every frame it can for its own side (side_only) and lets this frame combine them.
 */
export const LOCAL = 'local'
export const MAX_FOLLOW = 8          // crossings followed per walk; the rest are named, never dropped silently
export const MAX_PEER_SIDES = 4      // what the verdict route takes
export const MAX_FOUND_IDS = 20      // a route's legs passed between its sides (the verdict route's found_ids)
export const FOUND_ID_MAX_LEN = 36   // a leg is named by its transaction id
export const MAX_ROUNDS = 3          // times a route's legs are passed on before the verdict stands as read

export type NodeKind =
  | 'origin' | 'account' | 'border' | 'seam' | 'leaf' | 'sink' | 'gateway' | 'stub' | 'reserve' | 'returned' | 'escrow'

export interface OutflowStub {
  path: '2pc' | 'fx' | 'saga'
  id: string
  to_frame: string | null
  to_did: string | null
  sent: string | null
  unit?: string | null
  arrives?: string | null
  arrives_unit?: string | null
  carry: Record<string, unknown>
}

export interface OutflowNode {
  id: string
  parent: string | null
  depth: number
  frame: string
  did: string | null
  kind: NodeKind
  edge?: Record<string, any> | null
  taint: { b: string | null; a: string | null }
  mixing: boolean
  labels: string[]
  held?: { b: string; a: string }
  balance_end?: string | null
  seam?: { class: string; [k: string]: unknown }
  border?: boolean
  peer_asserted?: string[]
  stub?: OutflowStub
}

export interface OutflowWalk {
  frame: string
  seed?: Record<string, any>
  nodes: OutflowNode[]
  totals?: { seed: string | null; held: string | null; left_the_walk: string | null }
  hold_suggestions?: Array<{ did: string; frame: string; amount: string }>
  caps?: string[]
  reads?: unknown
  elapsed_ms?: number
  found?: boolean
  seam?: { class: string; [k: string]: unknown }
  error?: string
  record?: string
}

export interface Lane {
  id: string
  frame: string
  label: string
  walk: OutflowWalk | null
  state: 'walked' | 'not_measured' | 'failed'
  note?: string
  /** the stub this lane continues: the lane and node it hangs under, and the crossing's id */
  from?: { lane: string; node: string; path: string; id: string }
}

export interface FrameRef {
  key: string
  label: string
  isLocal: boolean
  connected: boolean
  /** the trust domain the frame manifest gives this registry (an operator's is its frame's); null when it names none */
  frame?: string | null
}

export interface WalkIO {
  post: <T = any>(frameKey: string, path: string, body: unknown) => Promise<T>
  frameFor: (name: string | null | undefined) => FrameRef | null
}

/** The host a `did:theprotocol:<host>:<id>` names (null for a DID without one). */
export function didHost(did: string | null | undefined): string | null {
  const m = /^did:theprotocol:([a-z0-9.-]+\.[a-z]{2,}):/.exec(String(did || ''))
  return m ? m[1] : null
}

export function stubKey(s: OutflowStub): string {
  return `${s.path}:${s.id}`
}

/** The sentence a failed request carries: the route's refusal, else the transport's. */
export function messageOf(e: any): string {
  const d = e?.response?.data
  const detail = typeof d?.detail === 'string' ? d.detail : typeof d?.error === 'string' ? d.error : null
  const status = e?.response?.status
  if (detail) return status ? `HTTP ${status}: ${detail}` : detail
  if (status) return `HTTP ${status}`
  return e?.message || 'the request failed'
}

const stubsOf = (lane: Lane): OutflowNode[] => (lane.walk?.nodes || []).filter((n) => n.kind === 'stub' && n.stub)

/** Walk from this frame, then follow every crossing on the frame it reaches, as far as this console's sessions go. */
export async function walkAcross(io: WalkIO, first: Record<string, unknown>, max = MAX_FOLLOW): Promise<Lane[]> {
  const root = await io.post<OutflowWalk>(LOCAL, 'admin/forensics/outflow', first)
  const lanes: Lane[] = [{ id: 'L0', frame: root.frame, label: io.frameFor(root.frame)?.label || root.frame, walk: root,
    state: 'walked' }]
  const queue: Array<{ lane: Lane; node: OutflowNode }> = stubsOf(lanes[0]).map((node) => ({ lane: lanes[0], node }))
  const seen = new Set<string>()
  let followed = 0
  while (queue.length) {
    const { lane, node } = queue.shift()!
    const s = node.stub!
    if (seen.has(stubKey(s))) continue
    seen.add(stubKey(s))
    const name = s.to_frame || didHost(s.to_did)
    const base = { id: `L${lanes.length}`, frame: name || '', from: { lane: lane.id, node: node.id, path: s.path, id: s.id } }
    const f = io.frameFor(name)
    if (!f) {
      lanes.push({ ...base, label: name || 'another frame', walk: null, state: 'not_measured',
        note: 'not measured: this console does not know that frame' })
      continue
    }
    if (!f.connected) {
      lanes.push({ ...base, label: f.label, walk: null, state: 'not_measured',
        note: `not measured: no session on ${f.label} (Settings → Multi-Frame Console); nothing was sent to it` })
      continue
    }
    if (followed >= max) {
      lanes.push({ ...base, label: f.label, walk: null, state: 'not_measured',
        note: `not followed: the console follows at most ${max} crossings per walk` })
      continue
    }
    followed += 1
    try {
      const w = await io.post<OutflowWalk>(f.key, 'admin/forensics/outflow', { reason: first.reason, carry: s.carry })
      const next: Lane = { ...base, frame: w.frame || base.frame, label: f.label, walk: w, state: 'walked' }
      lanes.push(next)
      queue.push(...stubsOf(next).map((n) => ({ lane: next, node: n })))
    } catch (e) {
      lanes.push({ ...base, label: f.label, walk: null, state: 'failed', note: messageOf(e) })
    }
  }
  return lanes
}

/** Every frame a walk named (each lane's, each crossing's target) plus the sessions this console holds, once each. */
export function verdictFrames(io: WalkIO, lanes: Lane[], sessions: FrameRef[] = []): FrameRef[] {
  const out = new Map<string, FrameRef>()
  const add = (f: FrameRef | null) => { if (f && !out.has(f.key)) out.set(f.key, f) }
  for (const l of lanes) {
    add(io.frameFor(l.frame))
    for (const n of stubsOf(l)) add(io.frameFor(n.stub!.to_frame || didHost(n.stub!.to_did)))
  }
  sessions.forEach(add)
  return [...out.values()]
}

/** The ids a side or a verdict names as the route's legs it found, in the shape the verdict route takes. */
function foundOf(x: any): string[] {
  const v = Array.isArray(x?.found) ? x.found : []
  return v.filter((s: unknown): s is string => typeof s === 'string' && s.length >= 1 && s.length <= FOUND_ID_MAX_LEN && !/\s/.test(s))
}

/**
 * Each other frame's side (side_only), then this frame's verdict over them. Frames not asked are named.
 *
 * V0684 84-RR: a route's legs are found on different frames (its gateway's TEG holds the refund leg under the route's
 * memo, the origin's TEG its credit), so each side and this frame's verdict name the legs they found (`found`). While
 * one names a leg another side has not read, that side is asked again with every leg found (`found_ids`, read by exact
 * id), then this frame's verdict again: at most MAX_ROUNDS times, and a cap reached is named. Other kinds are asked once.
 */
export async function verdictAcross(io: WalkIO, body: { reason: string; anchor: string; kind: string },
  frames: FrameRef[]): Promise<{ verdict: any; notMeasured: string[] }> {
  const peers: Array<{ f: FrameRef; side: Record<string, unknown>; seen: Set<string> }> = []
  const notMeasured: string[] = []
  const asked = new Set<string>()
  const sideOf = async (f: FrameRef, found_ids?: string[]): Promise<Record<string, unknown> | null> => {
    const r = await io.post<{ side?: unknown }>(f.key, 'admin/forensics/made-whole',
      { ...body, side_only: true, ...(found_ids ? { found_ids } : {}) })
    // a side is named by the registry this console asked and the frame the manifest gives it, never by its own claim
    return r?.side && typeof r.side === 'object' ? { ...(r.side as object), frame: f.frame, registry_key: f.key } : null
  }
  for (const f of frames) {
    if (f.isLocal || asked.has(f.key)) continue                 // one side per registry
    asked.add(f.key)
    if (!f.connected) { notMeasured.push(`${f.label}: no session`); continue }
    if (!f.frame) { notMeasured.push(`${f.label}: not asked (the frame manifest names no trust domain for it)`); continue }
    if (peers.length >= MAX_PEER_SIDES) { notMeasured.push(`${f.label}: not asked (at most ${MAX_PEER_SIDES} other sides)`); continue }
    try {
      const side = await sideOf(f)
      if (side) peers.push({ f, side, seen: new Set(foundOf(side)) })
      else notMeasured.push(`${f.label}: answered without a side`)
    } catch (e) {
      notMeasured.push(`${f.label}: ${messageOf(e)}`)
    }
  }
  const local = (found_ids?: string[]) => io.post<any>(LOCAL, 'admin/forensics/made-whole',
    { ...body, peer_sides: peers.map((p) => p.side), ...(found_ids ? { found_ids } : {}) })
  let verdict = await local()
  if (body.kind !== 'route_id') return { verdict, notMeasured }
  const localSeen = new Set(foundOf(verdict))
  let capNamed = false
  for (let round = 1; ; round++) {
    const all = [...new Set([...foundOf(verdict), ...peers.flatMap((p) => foundOf(p.side))])].sort()
    const ids = all.slice(0, MAX_FOUND_IDS)
    if (all.length > ids.length && !capNamed) {
      capNamed = true
      notMeasured.push(`the route's legs: ${all.length} found, the first ${MAX_FOUND_IDS} passed to the other sides`)
    }
    const behind = peers.filter((p) => ids.some((id) => !p.seen.has(id)))
    if (!behind.length && ids.every((id) => localSeen.has(id))) break
    if (round > MAX_ROUNDS) {
      notMeasured.push(`the route's legs: a side still lacks one after ${MAX_ROUNDS} rounds (${behind.map((p) => p.f.label)
        .concat(ids.every((id) => localSeen.has(id)) ? [] : ['this frame']).join(', ')})`)
      break
    }
    for (const p of behind) {
      ids.forEach((id) => p.seen.add(id))                       // asked once per new leg, whatever it answers
      try {
        const side = await sideOf(p.f, ids)
        if (side) { p.side = side; foundOf(side).forEach((id) => p.seen.add(id)) }
        else notMeasured.push(`${p.f.label}: answered without a side`)
      } catch (e) {
        notMeasured.push(`${p.f.label}: ${messageOf(e)}`)
      }
    }
    ids.forEach((id) => localSeen.add(id))
    try {
      verdict = await local(ids)
      foundOf(verdict).forEach((id) => localSeen.add(id))
    } catch (e) {
      notMeasured.push(`this frame's verdict with the legs the sides found: ${messageOf(e)}`)
      break
    }
  }
  return { verdict, notMeasured }
}

/** System accounts start collapsed: their legs are shown on demand. */
export const COLLAPSED_KINDS: ReadonlySet<NodeKind> = new Set<NodeKind>(['sink', 'reserve', 'escrow'])

/** A lane's nodes in tree order with their depth inside the lane; a collapsed node hides what hangs under it. */
export function rowsOf(walk: OutflowWalk | null, open: ReadonlySet<string>): Array<{ node: OutflowNode; level: number; hidden: number }> {
  const nodes = walk?.nodes || []
  const kids = new Map<string | null, OutflowNode[]>()
  for (const n of nodes) {
    const k = nodes.some((p) => p.id === n.parent) ? n.parent : null
    kids.set(k, [...(kids.get(k) || []), n])
  }
  const count = (id: string): number => (kids.get(id) || []).reduce((s, c) => s + 1 + count(c.id), 0)
  const out: Array<{ node: OutflowNode; level: number; hidden: number }> = []
  const visit = (n: OutflowNode, level: number) => {
    const shut = COLLAPSED_KINDS.has(n.kind) && !open.has(n.id)
    out.push({ node: n, level, hidden: shut ? count(n.id) : 0 })
    if (!shut) for (const c of kids.get(n.id) || []) visit(c, level + 1)
  }
  for (const r of kids.get(null) || []) visit(r, 0)
  return out
}

export function seamTone(cls: string | null | undefined): 'ok' | 'info' | 'wait' | 'none' | 'bad' {
  if (cls === 'matched') return 'ok'
  if (cls === 'refunded') return 'info'
  if (cls === 'in_flight') return 'wait'
  if (cls === 'not_measured') return 'none'       // a read that failed is not a finding
  return 'bad'
}
