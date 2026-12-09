/**
 * V0676 76-SF (the V0675 touched-area run on sbx-alpha at phone width: axe scrollable-region-focusable, serious, on /forge): the lineage tree's box scrolls
 * sideways (.tree-scroll, overflow-x: auto) and a keyboard could not reach it. It renders only where the registry holds lineage data. The 74-PT shape:
 * a focusable region with a name.
 */
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ lineage: null as any }))
vi.mock('vue-router', () => ({ useRoute: () => ({ query: {} }), useRouter: () => ({ replace: () => Promise.resolve(), push: () => Promise.resolve() }) }))
vi.mock('axios', () => ({ default: { get: async () => ({ data: { entries: [] } }), create: () => ({ get: async () => ({ data: {} }) }) } }))
vi.mock('@/services/api/forge', () => ({
  getForgeStatus: async () => ({ enabled: true, flags: { evals_agent_trigger: false, royalty: false, verifier_quorum_m: 2, royalty_default_bps: 0, royalty_max_bps: 0, royalty_max_depth: 1 },
    counts: {}, lineages: [{ org_id: 'org-1', name: 'Lineage org', bundles: 1 }] }),
  getLineage: async () => h.lineage,
}))

import GodelForge from './GodelForge.vue'

const LINEAGE = { org_id: 'org-1', agent_count: 2, bundle_count: 0,
  nodes: [{ type: 'agent', did: 'did:theprotocol:a1', name: 'Root agent', eval_score: 0.8 }, { type: 'agent', did: 'did:theprotocol:a2', name: 'Child agent', eval_score: 0.6 }],
  edges: [{ kind: 'spawn', from: 'did:theprotocol:a1', to: 'did:theprotocol:a2' }] }

const mountIt = async () => { const w = mount(GodelForge, { global: { stubs: { Icon: true, ReadFailedNotice: true, 'router-link': { template: '<a><slot /></a>' } } } }); await flushPromises(); await flushPromises(); return w }

describe('the Forge lineage tree box', () => {
  it('is a named region a keyboard can reach, where the registry holds lineage data', async () => {
    h.lineage = LINEAGE
    const w = await mountIt()
    const box = w.find('.tree-scroll')
    expect(box.exists()).toBe(true)
    expect(box.attributes('tabindex')).toBe('0')
    expect(box.attributes('role')).toBe('region')
    expect((box.attributes('aria-label') || '').length).toBeGreaterThan(3)
  })
  it('is not drawn where there is no lineage (control: nothing to reach)', async () => {
    h.lineage = null
    const w = await mountIt()
    expect(w.find('.tree-scroll').exists()).toBe(false)
  })
})

// V0681 80-F2 forge 4 (gwo_04aab06be9d3a1446055510f): a node's name breaks between words over two lines, never cut inside a word; the tooltip
// carries the whole name. RED before: one text cut at 20 characters ("Lantern Templates (d").
describe('a lineage node\'s label', () => {
  it('breaks a long name between words, and the tooltip keeps it whole', async () => {
    h.lineage = { ...LINEAGE, nodes: [{ type: 'agent', did: 'did:theprotocol:a1', name: 'Lantern Templates (demo)', eval_score: 0.8 },
                                       { type: 'agent', did: 'did:theprotocol:a2', name: 'Child agent', eval_score: 0.6 }] }
    const w = await mountIt()
    const label = w.findAll('text.node-label')[0]
    expect(label.findAll('tspan').map((t) => t.text())).toEqual(['Lantern Templates', '(demo)'])
    expect(w.text()).not.toContain('Lantern Templates (d…')
    expect(w.findAll('g title')[0].text()).toContain('Lantern Templates (demo)')
  })
})
