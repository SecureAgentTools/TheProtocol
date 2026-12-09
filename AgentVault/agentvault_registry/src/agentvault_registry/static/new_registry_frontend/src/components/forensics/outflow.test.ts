import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0683 83-TR: the console's walk across frames. It starts on this frame, continues each crossing on the frame it
 * reaches with the session held there (stitched under the stub by the crossing's id), and names every crossing it did
 * not follow; nothing is sent to a frame without a session. The verdict asks each other frame for its side first.
 */
import {
  rowsOf, seamTone, verdictAcross, verdictFrames, walkAcross, type FrameRef, type OutflowNode, type OutflowWalk, type WalkIO,
} from './outflow'

const node = (id: string, parent: string | null, kind: OutflowNode['kind'], extra: Partial<OutflowNode> = {}): OutflowNode => ({
  id, parent, depth: 0, frame: 'alpha.test', did: `did:x:${id}`, kind, taint: { b: '1', a: '1' }, mixing: false, labels: [],
  ...extra,
})
const stub = (id: string, parent: string, sid: string, to: string): OutflowNode =>
  node(id, parent, 'stub', { stub: { path: '2pc', id: sid, to_frame: to, to_did: null, sent: '5', carry: { path: '2pc', id: sid, hops: 2 } } })

const ALPHA: OutflowWalk = { frame: 'alpha.test', nodes: [node('n0', null, 'origin'), node('n1', 'n0', 'account'),
  stub('n2', 'n1', 'T1', 'beta.test'), stub('n3', 'n1', 'T2', 'gamma.test'), stub('n4', 'n1', 'T3', 'nowhere.test')] }
const BETA: OutflowWalk = { frame: 'beta.test', nodes: [node('n0', null, 'border', { frame: 'beta.test' }),
  node('n1', 'n0', 'account', { frame: 'beta.test', seam: { class: 'matched' } }), stub('n2', 'n1', 'T1', 'alpha.test')] }

const FRAMES: Record<string, FrameRef> = {
  'alpha.test': { key: 'local', label: 'Alpha', isLocal: true, connected: true, frame: 'alpha.test' },
  'beta.test': { key: 'beta', label: 'Beta', isLocal: false, connected: true, frame: 'beta.test' },
  'gamma.test': { key: 'gamma', label: 'Gamma', isLocal: false, connected: false, frame: 'gamma.test' },
}

function io(answers: Record<string, any>) {
  const calls: Array<[string, string, any]> = []
  const post = vi.fn(async (key: string, path: string, body: any) => {
    calls.push([key, path, body])
    const a = answers[`${key} ${path}`]
    if (a instanceof Error) throw a
    return typeof a === 'function' ? a(body) : a
  })
  return { calls, io: { post, frameFor: (n: string | null | undefined) => (n ? FRAMES[n] ?? null : null) } as WalkIO }
}

describe('the walk across frames', () => {
  it('continues a crossing on the frame it reaches, by its carry, and names the ones it could not ask', async () => {
    const { calls, io: x } = io({ 'local admin/forensics/outflow': ALPHA, 'beta admin/forensics/outflow': BETA })
    const lanes = await walkAcross(x, { reason: 'a refund case', anchor: 'tx-1', kind: 'transaction_id', hops: 4 })
    expect(calls.map((c) => c[0])).toEqual(['local', 'beta'])
    expect(calls[1][2]).toEqual({ reason: 'a refund case', carry: { path: '2pc', id: 'T1', hops: 2 } })
    const byFrom = Object.fromEntries(lanes.slice(1).map((l) => [l.from!.id, l]))
    expect(byFrom.T1).toMatchObject({ state: 'walked', label: 'Beta', from: { lane: 'L0', node: 'n2', path: '2pc' } })
    expect(byFrom.T2).toMatchObject({ state: 'not_measured', walk: null })
    expect(byFrom.T2.note).toContain('no session on Gamma')
    expect(byFrom.T3.note).toContain('does not know that frame')
    // the crossing back to alpha carries the id already followed: stitched once, never walked twice
    expect(lanes).toHaveLength(4)
  })

  it('a failed frame is a failed lane with its sentence; the cap on crossings is named, not silent', async () => {
    const err = Object.assign(new Error('x'), { response: { status: 503, data: { detail: 'the query could not be recorded, so it was not run' } } })
    const { io: x } = io({ 'local admin/forensics/outflow': ALPHA, 'beta admin/forensics/outflow': err })
    const lanes = await walkAcross(x, { reason: 'a refund case', anchor: 'tx-1' })
    expect(lanes[1]).toMatchObject({ state: 'failed', note: 'HTTP 503: the query could not be recorded, so it was not run' })
    const capped = await walkAcross(io({ 'local admin/forensics/outflow': ALPHA, 'beta admin/forensics/outflow': BETA }).io,
      { reason: 'a refund case', anchor: 'tx-1' }, 0)
    expect(capped[1].note).toContain('follows at most 0 crossings')
  })

  it('system accounts start folded and hide what hangs under them', () => {
    const w: OutflowWalk = { frame: 'alpha.test', nodes: [node('n0', null, 'origin'), node('n1', 'n0', 'reserve'),
      node('n2', 'n1', 'account'), node('n3', 'n2', 'account'), node('n4', 'n0', 'account')] }
    expect(rowsOf(w, new Set()).map((r) => [r.node.id, r.hidden])).toEqual([['n0', 0], ['n1', 2], ['n4', 0]])
    expect(rowsOf(w, new Set(['n1'])).map((r) => [r.node.id, r.level])).toEqual([['n0', 0], ['n1', 1], ['n2', 2], ['n3', 3], ['n4', 1]])
  })
})

describe('the seam colours', () => {
  it('a seam that was not measured is neutral, never coloured as a finding', () => {
    expect(seamTone('not_measured')).toBe('none')
    expect(['late', 'unequal', 'orphan'].map(seamTone)).toEqual(['bad', 'bad', 'bad'])
    expect([seamTone('matched'), seamTone('refunded'), seamTone('in_flight')]).toEqual(['ok', 'info', 'wait'])
  })
})

describe('the made-whole verdict across frames', () => {
  it("asks each other frame for its side first, then this frame's verdict over them", async () => {
    const { calls, io: x } = io({
      'beta admin/forensics/made-whole': { side: { frame: 'beta.test' }, record: 'r1' },
      'local admin/forensics/made-whole': (b: any) => ({ verdict: 'MADE_WHOLE', sides: b.peer_sides }),
    })
    const lanes = await walkAcross(io({ 'local admin/forensics/outflow': ALPHA, 'beta admin/forensics/outflow': BETA }).io,
      { reason: 'a refund case', anchor: 'tx-1' })
    const frames = verdictFrames(x, lanes)
    expect(frames.map((f) => f.key)).toEqual(['local', 'beta', 'gamma'])
    const r = await verdictAcross(x, { reason: 'a refund case', anchor: 'R1', kind: 'route_id' }, frames)
    expect(calls.map((c) => [c[0], c[2].side_only ?? false])).toEqual([['beta', true], ['local', false]])
    expect(calls[1][2].peer_sides).toEqual([{ frame: 'beta.test', registry_key: 'beta' }])
    expect(r.notMeasured).toEqual(['Gamma: no session'])
    expect(r.verdict.verdict).toBe('MADE_WHOLE')
  })

  it('names each side by the registry it asked, never by the frame the answer claims, and asks each registry once', async () => {
    const { calls, io: x } = io({
      'beta admin/forensics/made-whole': { side: { frame: 'alpha.test', registry_key: 'local', rows: [] } },
      'opb admin/forensics/made-whole': { side: { frame: 'gamma.test', rows: [] } },
      'local admin/forensics/made-whole': (b: any) => ({ verdict: 'UNDECIDABLE', sides: b.peer_sides }),
    })
    const opb: FrameRef = { key: 'opb', label: 'Op B', isLocal: false, connected: true, frame: 'beta.test' }
    const blank: FrameRef = { key: 'delta', label: 'Delta', isLocal: false, connected: true, frame: null }
    const r = await verdictAcross(x, { reason: 'a refund case', anchor: 'R1', kind: 'route_id' },
      [FRAMES['alpha.test'], FRAMES['beta.test'], opb, { ...FRAMES['beta.test'], label: 'Beta again' }, blank])
    expect(calls.map((c) => c[0])).toEqual(['beta', 'opb', 'local'])
    expect(calls[2][2].peer_sides).toEqual([
      { frame: 'beta.test', registry_key: 'beta', rows: [] },
      { frame: 'beta.test', registry_key: 'opb', rows: [] },
    ])
    expect(r.notMeasured).toEqual(['Delta: not asked (the frame manifest names no trust domain for it)'])
  })
})

// ── the component ──────────────────────────────────────────────────────────────────────────────────────────────────
const h = vi.hoisted(() => ({ post: vi.fn() }))
vi.mock('@/composables/useAdminFrames', () => ({
  useAdminFrames: () => ({
    framePost: h.post,
    frameFor: (n: string | null | undefined) => (n ? FRAMES[n] ?? null : null),
    sessionFrames: () => [],
  }),
}))
import OutflowTree from './OutflowTree.vue'

describe('the outflow tree', () => {
  beforeEach(() => h.post.mockReset())

  it('asks for nothing until a reason is typed, then draws one lane per frame with the border marked', async () => {
    h.post.mockImplementation(async (key: string) => (key === 'local' ? ALPHA : BETA))
    const w = mount(OutflowTree, { props: { anchor: 'tx-1' } })
    expect(w.find('[data-testid="lfo-walk"]').attributes('disabled')).toBeDefined()
    await w.find('.lfo-reason').setValue('short')
    expect(w.find('[data-testid="lfo-walk"]').attributes('disabled')).toBeDefined()
    await w.find('.lfo-reason').setValue('a refund case of 12-06')
    await w.find('[data-testid="lfo-walk"]').trigger('click')
    await flushPromises()
    expect(h.post.mock.calls[0]).toEqual(['local', 'admin/forensics/outflow',
      { reason: 'a refund case of 12-06', anchor: 'tx-1', kind: 'transaction_id', hops: 4 }])
    expect(w.find('[data-testid="lfo-lane-L0"] .lfo-border').exists()).toBe(false)
    expect(w.find('[data-testid="lfo-lane-L1"] .lfo-border').exists()).toBe(true)
    expect(w.find('[data-testid="lfo-row-L1-n1"] .lfo-seam').text()).toBe('seam matched')
    expect(w.find('[data-testid="lfo-row-L0-n2"] .lfo-chip--stub').text()).toBe('crosses to Beta → L1')
    expect(w.find('[data-testid="lfo-row-L0-n3"] .lfo-chip--stub').text()).toBe('crosses to Gamma: not measured')
    for (const s of w.findAll('select')) expect(s.attributes('aria-label')).toBeTruthy()
  })
})
