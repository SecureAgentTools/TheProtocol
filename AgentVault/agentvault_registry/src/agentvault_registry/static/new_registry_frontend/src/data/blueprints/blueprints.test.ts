// The blueprint data, checked the way a reader meets it: every edge names nodes that exist, every
// replay walks edges that exist, every attack fails on a rail the chamber cites, the spine rule holds,
// and on the Frontier chambers the drawings themselves are clean. The geometry (src/test/loomGeometry.ts) is the same
// bezier the looms draw (FlowLoom 1000x560, ArchLoom 1000x760), so an edge that runs through a node it
// does not connect, a label that sits on a node, a zone title or another label, and text wider than
// its box are found here instead of by eye.
import { describe, it, expect } from 'vitest'
import { BLUEPRINTS, RAIL_BY_ID, liveRatioOf } from './index'
import { ARCH_LOADERS } from './arch'
import type { Blueprint } from './types'
import { ARCH, LOOM, drawingFindings, type Drawable } from '@/test/loomGeometry'

const frontier = BLUEPRINTS.filter((b) => b.frontier)
const strings = (o: unknown): string[] =>
  typeof o === 'string' ? [o] : Array.isArray(o) ? o.flatMap(strings) : o && typeof o === 'object' ? Object.values(o).flatMap(strings) : []

describe('blueprint data', () => {
  it('ids and ranks are unique, and every chamber is reachable', () => {
    expect(new Set(BLUEPRINTS.map((b) => b.id)).size).toBe(BLUEPRINTS.length)
    expect(new Set(BLUEPRINTS.map((b) => b.rank)).size).toBe(BLUEPRINTS.length)
  })

  it.each(BLUEPRINTS.map((b) => [b.id, b] as [string, Blueprint]))('%s: every reference resolves', (_id, bp) => {
    const bad: string[] = []
    for (const r of bp.rails) if (!RAIL_BY_ID[r]) bad.push(`rail ${r} is not in the catalogue`)
    const loom = bp.loom
    if (loom) {
      const nodes = new Set(loom.nodes.map((n) => n.id)), edges = new Set(loom.edges.map((e) => e.id))
      for (const e of loom.edges) if (!e.d && (!nodes.has(e.from) || !nodes.has(e.to))) bad.push(`edge ${e.id} names a missing node`)
      for (const s of loom.script) if (!edges.has(s.edge)) bad.push(`script step names missing edge ${s.edge}`)
      for (const a of bp.attacks) for (const s of a.script) {
        if (!edges.has(s.edge)) bad.push(`attack "${a.title}" names missing edge ${s.edge}`)
        if (s.flashNode && !nodes.has(s.flashNode)) bad.push(`attack "${a.title}" flashes missing node ${s.flashNode}`)
      }
    }
    for (const a of bp.attacks) if (!bp.rails.includes(a.rail)) bad.push(`attack "${a.title}" fails on ${a.rail}, which the chamber does not cite`)
    expect(bad).toEqual([])
  })

  it.each(BLUEPRINTS.map((b) => [b.id, b] as [string, Blueprint]))('%s: the spine rule holds and the ratio is the table\'s', (_id, bp) => {
    const [live, total] = liveRatioOf(bp.primitives)
    expect(live * 2).toBeGreaterThan(total)
    expect(bp.liveRatio).toEqual([live, total])
  })
})

describe('the Frontier', () => {
  it('exists, and every frontier chamber has a deep architecture', () => {
    expect(frontier.length).toBeGreaterThan(0)
    for (const bp of frontier) expect(ARCH_LOADERS[bp.id], bp.id).toBeTypeOf('function')
  })

  it.each(frontier.map((b) => [b.id, b] as [string, Blueprint]))('%s: the house register (no em dash, no "moat", no conditional voice)', (_id, bp) => {
    const text = strings(bp).join('\n')
    expect(text).not.toMatch(/—/)
    expect(text).not.toMatch(/\bmoat\b/i)
    expect(text).not.toMatch(/\b(would|could|imagine)\b/i)
  })

  it.each(frontier.map((b) => [b.id] as [string]))('%s: the deep architecture keeps the register', async (id) => {
    const { deep } = await ARCH_LOADERS[id]()
    expect(strings(deep).join('\n')).not.toMatch(/\u2014/)
  })
})

// Every chamber, not only the Frontier (2026-09-25, the older chambers' drawings fixed too): the 21 older
// chambers were redrawn to zero findings, and this holds all 27 there.
describe('every chamber draws clean', () => {
  it.each(BLUEPRINTS.filter((b) => b.loom).map((b) => [b.id, b] as [string, Blueprint]))('%s: the loom', (_id, bp) => {
    expect(drawingFindings(bp.loom!, LOOM, 1000, 560)).toEqual([])
  })

  it.each(Object.keys(ARCH_LOADERS).map((id) => [id] as [string]))('%s: the deep architecture, and its trace walks real edges', async (id) => {
    const { deep } = await ARCH_LOADERS[id]()
    const edges = new Set(deep.arch.edges.map((e) => e.id))
    // a blueprint's step sweeps one edge, named by the step
    for (const s of deep.arch.script || []) expect(s.edge !== undefined && edges.has(s.edge), `trace step ${s.edge}`).toBe(true)
    expect(drawingFindings(deep.arch, ARCH, 1000, 760)).toEqual([])
  })
})

describe('the geometry check can fail', () => {
  const nodes: Drawable['nodes'] = [
    { id: 'a', label: 'a', kind: 'agent', x: 118, y: 220 },
    { id: 'b', label: 'b', kind: 'agent', x: 336, y: 220 },
    { id: 'c', label: 'c', kind: 'agent', x: 560, y: 220 },
  ]
  it('finds an edge through a node it does not connect', () => {
    expect(drawingFindings({ nodes, edges: [{ id: 'ac', from: 'a', to: 'c' }] }, LOOM, 1000, 560)).toContain('cross: edge ac runs through node b')
  })
  it('finds a label wider than its box', () => {
    const wide = [{ ...nodes[0], label: 'a label far too long for any box' }]
    expect(drawingFindings({ nodes: wide, edges: [] }, LOOM, 1000, 560).some((f) => f.startsWith('text: a label'))).toBe(true)
  })
  it('passes the same drawing without the crossing', () => {
    expect(drawingFindings({ nodes, edges: [{ id: 'ab', from: 'a', to: 'b' }, { id: 'bc', from: 'b', to: 'c' }] }, LOOM, 1000, 560)).toEqual([])
  })
})

// Since 2026-10-26 (the insurance blueprints reworded like MOIRA): no chamber sells cover. The console's
// critical-word gate leaves data/blueprints/ out (i18n/vocabulary.test.ts NOT_COUNTED), so the chambers hold their own.
// Kept senses: a human underwrites an agent (the Cockpit Card's word), and a third party's own insurer reading evidence.
const SELLS_COVER = /\b(?:insurance|insured|insureds|reinsur\w*|parametric|policyholders?|underwriter|underwriting|loss adjusters?|claims? (?:administrators?|adjusters?|gates?|platforms?|seasons?))\b/i

describe('no chamber sells cover', () => {
  it('the guard sees the words, and lets the kept senses through', () => {
    for (const s of ['parametric cover', 'Insurance and Parametric Claims', 'reinsurer-watch', 'the insured', 'underwriter-desk', 'a claims gate'])
      expect(s).toMatch(SELLS_COVER)
    for (const s of ['she underwrites the steward', 'the firm’s insurer reads a hash chain', 'a premium buyer'])
      expect(s).not.toMatch(SELLS_COVER)
  })
  it.each(BLUEPRINTS.map((b) => [b.id, b] as [string, Blueprint]))('%s: the chamber', (_id, bp) => {
    expect(strings(bp).filter((t) => SELLS_COVER.test(t))).toEqual([])
  })
  it.each(Object.keys(ARCH_LOADERS).map((id) => [id] as [string]))('%s: the deep architecture', async (id) => {
    const { deep } = await ARCH_LOADERS[id]()
    expect(strings(deep).filter((t) => SELLS_COVER.test(t))).toEqual([])
  })
})

// A capability permit is a permit (2026-10-26, agentvault2-5b's sweep): "token" stays only in its credential senses,
// a captured admin token, the X-Capability-Token header, the apt_ payment token, and edge ids.
const TOKEN_KEPT = /\b(?:admin token|X-Capability-Token|apt_ token|e-token)\b/gi
const tokenWords = (t: string) => t.replace(TOKEN_KEPT, ' ').match(/\btokens?\b/gi) || []
describe('a capability permit is called a permit', () => {
  it('the guard sees the word and lets the credential senses through', () => {
    expect(tokenWords('books on a token')).toEqual(['token'])
    expect(tokenWords('a captured admin token, the X-Capability-Token header, an apt_ token, e-token')).toEqual([])
  })
  it.each(BLUEPRINTS.map((b) => [b.id, b] as [string, Blueprint]))('%s: the chamber', (_id, bp) => {
    expect(strings(bp).filter((t) => tokenWords(t).length)).toEqual([])
  })
  it.each(Object.keys(ARCH_LOADERS).map((id) => [id] as [string]))('%s: the deep architecture', async (id) => {
    const { deep } = await ARCH_LOADERS[id]()
    expect(strings(deep).filter((t) => tokenWords(t).length)).toEqual([])
  })
})
