/**
 * The looms' drawing geometry, read by more than one test: the blueprints' own (src/data/blueprints/blueprints.test.ts)
 * and the story page's architecture (V0685 85-LC7). The geometry is the same bezier the looms draw (FlowLoom 1000x560,
 * ArchLoom 1000x760), so an edge that runs through a node it does not connect, a label that sits on a node, a zone title
 * or another label, and text wider than its box are found by a test instead of by eye.
 */
import type { BlueprintArch, NodeKind } from '@/data/blueprints/types'

export interface Pt { x: number; y: number }
export interface Box { id: string; what: string; x0: number; x1: number; y0: number; y1: number }
export interface Geo {
  hw: number; hh: number; gr: number; labX: number; labCh: number; subCh: number
  gLabY: number; gSubY: number; gLabCh: number; gSubCh: number; eCh: number; eDy: number; eH: number
}
export interface Drawable {
  nodes: { id: string; label: string; sub?: string; kind: NodeKind; x: number; y: number }[]
  edges: { id: string; from: string; to: string; label?: string; curve?: number; labelT?: number; attackOnly?: boolean; d?: string }[]
  zones?: BlueprintArch['zones']
}

// Monospace advance 0.6 em at each text's font size (FlowLoom 11 / 9.5 / 10.5 px, ArchLoom 10.5 / 8.5 / 10 px).
export const LOOM: Geo = { hw: 74, hh: 23, gr: 33, labX: -46, labCh: 6.6, subCh: 5.7, gLabY: 46, gSubY: 60, gLabCh: 6.6, gSubCh: 5.7, eCh: 6.3, eDy: 7, eH: 11 }
export const ARCH: Geo = { hw: 64, hh: 20, gr: 28, labX: -38, labCh: 6.3, subCh: 5.1, gLabY: 40, gSubY: 52, gLabCh: 6.3, gSubCh: 5.1, eCh: 6.0, eDy: 6, eH: 10 }

export const bez = (t: number, p0: Pt, c1: Pt, c2: Pt, p1: Pt): Pt => {
  const u = 1 - t
  return {
    x: u * u * u * p0.x + 3 * u * u * t * c1.x + 3 * u * t * t * c2.x + t * t * t * p1.x,
    y: u * u * u * p0.y + 3 * u * u * t * c1.y + 3 * u * t * t * c2.y + t * t * t * p1.y,
  }
}
export const overlap = (a: Box, b: Box, pad = 0) => a.x0 < b.x1 + pad && a.x1 > b.x0 - pad && a.y0 < b.y1 + pad && a.y1 > b.y0 - pad
export const inBox = (p: Pt, b: Box, pad = 0) => p.x > b.x0 - pad && p.x < b.x1 + pad && p.y > b.y0 - pad && p.y < b.y1 + pad

export interface Curve { p0: Pt; c1: Pt; c2: Pt; p1: Pt }

/** The cubic a loom draws from node a to node b: attached on the horizontal sides when the run is wider than tall, else on top and bottom. */
export function edgeCurve(a: Drawable['nodes'][number], b: Drawable['nodes'][number], P: Geo, curve?: number): Curve {
  const half = (k: NodeKind) => (k === 'gate' ? { hw: P.gr, hh: P.gr } : { hw: P.hw, hh: P.hh })
  const ah = half(a.kind), bh = half(b.kind)
  const dx = b.x - a.x, dy = b.y - a.y
  let p0: Pt, p1: Pt, c1: Pt, c2: Pt
  if (Math.abs(dx) >= Math.abs(dy)) {
    const s = Math.sign(dx) || 1
    p0 = { x: a.x + ah.hw * s, y: a.y }; p1 = { x: b.x - bh.hw * s, y: b.y }
    const pull = (p1.x - p0.x) * 0.42
    c1 = { x: p0.x + pull, y: p0.y }; c2 = { x: p1.x - pull, y: p1.y }
  } else {
    const s = Math.sign(dy) || 1
    p0 = { x: a.x, y: a.y + ah.hh * s }; p1 = { x: b.x, y: b.y - bh.hh * s }
    const pull = (p1.y - p0.y) * 0.42
    c1 = { x: p0.x, y: p0.y + pull }; c2 = { x: p1.x, y: p1.y - pull }
  }
  if (curve) {
    const len = Math.hypot(dx, dy) || 1
    const px = (-dy / len) * curve, py = (dx / len) * curve
    c1 = { x: c1.x + px, y: c1.y + py }; c2 = { x: c2.x + px, y: c2.y + py }
  }
  return { p0, c1, c2, p1 }
}

/** Where an edge's label sits: centred on the curve at labelT (0.5 by default), raised above it as the looms draw it. */
export function edgeLabelBox(label: string, labelT: number | undefined, c: Curve, P: Geo): Omit<Box, 'id' | 'what'> {
  const m = bez(labelT ?? 0.5, c.p0, c.c1, c.c2, c.p1)
  const w = label.length * P.eCh
  return { x0: m.x - w / 2, x1: m.x + w / 2, y0: m.y - P.eDy - P.eH + 2, y1: m.y - P.eDy + 3 }
}

/** Every geometry finding on one drawing; [] is clean. Mirrors the components' own cubic. */
export function drawingFindings(g: Drawable, P: Geo, W: number, H: number): string[] {
  const byId = Object.fromEntries(g.nodes.map((n) => [n.id, n]))
  const out: string[] = []
  const boxes: Box[] = []
  for (const n of g.nodes) {
    if (n.kind === 'gate') {
      boxes.push({ id: n.id, what: 'node', x0: n.x - P.gr, x1: n.x + P.gr, y0: n.y - P.gr, y1: n.y + P.gr })
      const lw = n.label.length * P.gLabCh, sw = (n.sub || '').length * P.gSubCh
      boxes.push({ id: `${n.id}:label`, what: 'gate text', x0: n.x - lw / 2, x1: n.x + lw / 2, y0: n.y + P.gLabY - 10, y1: n.y + P.gLabY + 2 })
      if (n.sub) boxes.push({ id: `${n.id}:sub`, what: 'gate text', x0: n.x - sw / 2, x1: n.x + sw / 2, y0: n.y + P.gSubY - 9, y1: n.y + P.gSubY + 2 })
    } else {
      boxes.push({ id: n.id, what: 'node', x0: n.x - P.hw, x1: n.x + P.hw, y0: n.y - P.hh, y1: n.y + P.hh })
      const avail = P.hw - P.labX + 2
      if (n.label.length * P.labCh > avail) out.push(`text: ${n.id} label "${n.label}" is wider than its box`)
      if (n.sub && n.sub.length * P.subCh > avail) out.push(`text: ${n.id} sub "${n.sub}" is wider than its box`)
    }
    if (n.x - P.hw < 0 || n.x + P.hw > W || n.y - P.hh < 0 || n.y + P.hh > H) out.push(`canvas: node ${n.id} is off the canvas`)
  }
  for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
    if (boxes[i].id.split(':')[0] === boxes[j].id.split(':')[0]) continue
    if (overlap(boxes[i], boxes[j], 2)) out.push(`overlap: ${boxes[i].id} and ${boxes[j].id}`)
  }
  const zoneText: Box[] = (g.zones || []).flatMap((z) => [
    { id: `${z.id}:title`, what: 'zone title', x0: z.x + 14, x1: z.x + 14 + z.label.length * 7.7, y0: z.y + 12, y1: z.y + 25 },
    ...(z.sub ? [{ id: `${z.id}:sub`, what: 'zone sub', x0: z.x + 14, x1: z.x + 14 + z.sub.length * 5.4, y0: z.y + 28, y1: z.y + 39 }] : []),
  ])
  for (const zt of zoneText) for (const b of boxes) if (overlap(zt, b, 2)) out.push(`overlap: ${zt.what} ${zt.id} and ${b.id}`)
  for (const z of g.zones || []) for (const b of boxes.filter((bb) => !bb.id.includes(':'))) {
    const inside = b.x0 >= z.x && b.x1 <= z.x + z.w && b.y0 >= z.y && b.y1 <= z.y + z.h
    if (overlap(b, { id: z.id, what: 'zone', x0: z.x, x1: z.x + z.w, y0: z.y, y1: z.y + z.h }) && !inside) out.push(`zone: ${b.id} straddles the border of ${z.id}`)
  }
  const curves = new Map<string, Curve>()
  for (const e of g.edges) {
    if (e.d) continue
    const a = byId[e.from], b = byId[e.to]
    if (!a || !b) { out.push(`ref: edge ${e.id} names a missing node`); continue }
    curves.set(e.id, edgeCurve(a, b, P, e.curve))
  }
  const samples = (id: string) => { const c = curves.get(id)!; return Array.from({ length: 97 }, (_, k) => bez((k + 2) / 100, c.p0, c.c1, c.c2, c.p1)) }
  const labels: (Box & { attack: boolean; edge: string })[] = []
  for (const e of g.edges) {
    if (!curves.has(e.id)) continue
    const pts = samples(e.id)
    for (const b of boxes) {
      const base = b.id.split(':')[0]
      if (base === e.from || base === e.to) continue
      if (pts.some((p) => inBox(p, b, 1))) out.push(`cross: edge ${e.id} runs through ${b.what} ${b.id}`)
    }
    for (const zt of zoneText) if (pts.filter((p) => inBox(p, zt)).length > 2) out.push(`cross: edge ${e.id} runs through ${zt.what} ${zt.id}`)
    if (pts.some((p) => p.x < 0 || p.x > W || p.y < 0 || p.y > H)) out.push(`canvas: edge ${e.id} leaves the canvas`)
    if (e.label) {
      const lb = { id: `${e.id}:label`, what: `label "${e.label}"`, edge: e.id, attack: !!e.attackOnly, ...edgeLabelBox(e.label, e.labelT, curves.get(e.id)!, P) }
      labels.push(lb)
      for (const b of boxes) if (overlap(lb, b, 1)) out.push(`label: ${lb.what} of ${e.id} sits on ${b.what} ${b.id}`)
      for (const zt of zoneText) if (overlap(lb, zt, 1)) out.push(`label: ${lb.what} of ${e.id} sits on ${zt.what} ${zt.id}`)
      if (lb.x0 < 0 || lb.x1 > W || lb.y0 < 0 || lb.y1 > H) out.push(`canvas: ${lb.what} of ${e.id} is off the canvas`)
    }
  }
  for (let i = 0; i < labels.length; i++) for (let j = i + 1; j < labels.length; j++) {
    if (labels[i].attack && labels[j].attack) continue // attacks replay one at a time
    if (overlap(labels[i], labels[j], 2)) out.push(`label: ${labels[i].what} and ${labels[j].what} overlap`)
  }
  for (const lb of labels) for (const e of g.edges) {
    if (e.id === lb.edge || !curves.has(e.id)) continue
    if (samples(e.id).filter((p) => inBox(p, lb, -1)).length > 1) out.push(`label: ${lb.what} of ${lb.edge} lies on edge ${e.id}`)
  }
  return out
}
