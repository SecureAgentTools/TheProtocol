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

/** Each other frame's side (side_only), then this frame's verdict over them. Frames not asked are named. */
export async function verdictAcross(io: WalkIO, body: { reason: string; anchor: string; kind: string },
  frames: FrameRef[]): Promise<{ verdict: any; notMeasured: string[] }> {
  const peer_sides: unknown[] = []
  const notMeasured: string[] = []
  const asked = new Set<string>()
  for (const f of frames) {
    if (f.isLocal || asked.has(f.key)) continue                 // one side per registry
    asked.add(f.key)
    if (!f.connected) { notMeasured.push(`${f.label}: no session`); continue }
    if (!f.frame) { notMeasured.push(`${f.label}: not asked (the frame manifest names no trust domain for it)`); continue }
    if (peer_sides.length >= MAX_PEER_SIDES) { notMeasured.push(`${f.label}: not asked (at most ${MAX_PEER_SIDES} other sides)`); continue }
    try {
      const r = await io.post<{ side?: unknown }>(f.key, 'admin/forensics/made-whole', { ...body, side_only: true })
      // a side is named by the registry this console asked and the frame the manifest gives it, never by its own claim
      if (r?.side && typeof r.side === 'object') peer_sides.push({ ...(r.side as object), frame: f.frame, registry_key: f.key })
      else notMeasured.push(`${f.label}: answered without a side`)
    } catch (e) {
      notMeasured.push(`${f.label}: ${messageOf(e)}`)
    }
  }
  const verdict = await io.post(LOCAL, 'admin/forensics/made-whole', { ...body, peer_sides })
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
