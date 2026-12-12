import { describe, it, expect, vi } from 'vitest'

/**
 * V0684 84-RR: a route's legs are found on different frames: its gateway's TEG holds the refund leg under the route's memo,
 * the origin's TEG the credit and the fee-back. Each side and this frame's verdict name the legs they found (`found`);
 * while one names a leg another has not read, that side is asked again with every leg found (`found_ids`), then this
 * frame's verdict again, at most MAX_ROUNDS times, with the ids capped at MAX_FOUND_IDS. A cap reached is named. Other
 * kinds are asked once, as before. RED on the base (fe0bba062): the verdict is asked once and no side is asked again.
 */
import { MAX_FOUND_IDS, MAX_ROUNDS, verdictAcross, type FrameRef, type WalkIO } from './outflow'

const ALPHA: FrameRef = { key: 'local', label: 'Alpha', isLocal: true, connected: true, frame: 'alpha.test' }
const OPA: FrameRef = { key: 'opa', label: 'Op A', isLocal: false, connected: true, frame: 'alpha.test' }
const BETA: FrameRef = { key: 'beta', label: 'Beta', isLocal: false, connected: true, frame: 'beta.test' }
const ROUTE = { reason: 'a refund case', anchor: 'R1', kind: 'route_id' }
const ING = '72415064-f72c-47a3-8c81-657c50e5174d'
const LEG = '4aca7ec2-fc55-4dc1-b092-7f28e2962019'
const FB = '52cf2a40-a173-4162-a21f-397edf19b5cc'

function io(answers: Record<string, any>) {
  const calls: Array<[string, any]> = []
  const post = vi.fn(async (key: string, _path: string, body: any) => {
    calls.push([key, JSON.parse(JSON.stringify(body))])
    const a = answers[key]
    if (a instanceof Error) throw a
    return typeof a === 'function' ? a(body) : a
  })
  return { calls, io: { post, frameFor: () => null } as WalkIO }
}
const asked = (calls: Array<[string, any]>) => calls.map(([k, b]) => [k, b.found_ids ?? null])

describe("the made-whole verdict passes a route's legs between its sides", () => {
  it("asks the side that lacks a leg the gateway found again with every leg found, then this frame's verdict", async () => {
    const { calls, io: x } = io({
      opa: (b: any) => ({ side: { rows: b.found_ids ? ['credit', 'fee-back'] : [], found: [] } }),
      local: (b: any) => ({ verdict: b.found_ids ? 'MADE_WHOLE' : 'UNDECIDABLE', found: [LEG, ING, FB] }),
    })
    const r = await verdictAcross(x, ROUTE, [ALPHA, OPA])
    const ids = [ING, FB, LEG].sort()
    expect(asked(calls)).toEqual([['opa', null], ['local', null], ['opa', ids], ['local', ids]])
    expect(calls[2][1].side_only).toBe(true)
    expect(calls[3][1].peer_sides).toEqual([{ rows: ['credit', 'fee-back'], found: [], frame: 'alpha.test', registry_key: 'opa' }])
    expect(r.verdict.verdict).toBe('MADE_WHOLE')
    expect(r.notMeasured).toEqual([])
  })

  it('on the origin, asks only this frame again when the gateway side found the legs itself', async () => {
    const { calls, io: x } = io({
      beta: { side: { found: [ING, FB, LEG] } },
      local: (b: any) => ({ verdict: b.found_ids ? 'MADE_WHOLE' : 'UNDECIDABLE', found: [] }),
    })
    const r = await verdictAcross(x, ROUTE, [{ ...ALPHA, frame: 'beta.test' }, BETA])
    expect(asked(calls)).toEqual([['beta', null], ['local', null], ['local', [ING, FB, LEG].sort()]])
    expect(r.verdict.verdict).toBe('MADE_WHOLE')
    // nothing new found: one verdict, as before
    const plain = io({ beta: { side: { found: [] } }, local: { verdict: 'UNDECIDABLE', found: [] } })
    await verdictAcross(plain.io, ROUTE, [ALPHA, BETA])
    expect(asked(plain.calls)).toEqual([['beta', null], ['local', null]])
  })

  it(`stops after ${MAX_ROUNDS} rounds and names the sides that still lack a leg`, async () => {
    const more = (tag: string) => (b: any) => [...(b.found_ids ?? []), `${tag}${(b.found_ids ?? []).length}`]
    const { calls, io: x } = io({
      beta: (b: any) => ({ side: { found: more('B')(b) } }),
      local: (b: any) => ({ verdict: 'UNDECIDABLE', found: more('L')(b) }),
    })
    const r = await verdictAcross(x, ROUTE, [ALPHA, BETA])
    expect(calls.map((c) => c[0])).toEqual(['beta', 'local', ...Array(MAX_ROUNDS).fill(['beta', 'local']).flat()])
    expect(calls[2][1].found_ids).toEqual(['B0', 'L0'])
    expect(calls[4][1].found_ids).toEqual(['B0', 'B2', 'L0', 'L2'])
    expect(r.notMeasured).toEqual([`the route's legs: a side still lacks one after ${MAX_ROUNDS} rounds (Beta, this frame)`])
  })

  it(`passes at most ${MAX_FOUND_IDS} legs, names the cap once, and never passes an id that is not shaped as one`, async () => {
    const many = Array.from({ length: 25 }, (_, i) => `tx-${String(i).padStart(2, '0')}`)
    const { calls, io: x } = io({
      beta: (b: any) => ({ side: { found: b.found_ids ? [] : ['has space', 'x'.repeat(37), 7, '', null] } }),
      local: { verdict: 'UNDECIDABLE', found: many },
    })
    const r = await verdictAcross(x, ROUTE, [ALPHA, BETA])
    expect(asked(calls)).toEqual([['beta', null], ['local', null], ['beta', many.slice(0, MAX_FOUND_IDS)],
      ['local', many.slice(0, MAX_FOUND_IDS)]])
    expect(r.notMeasured).toEqual([`the route's legs: 25 found, the first ${MAX_FOUND_IDS} passed to the other sides`])
  })

  it('names a side that failed when asked again, keeps the last verdict when this frame fails, and asks each once per leg', async () => {
    let n = 0
    const { calls, io: x } = io({
      beta: (b: any) => { if (b.found_ids) throw new Error('the frame did not answer'); return { side: { found: [] } } },
      local: () => {
        n += 1
        if (n > 1) throw Object.assign(new Error('x'), { response: { status: 503 } })
        return { verdict: 'UNDECIDABLE', found: [LEG] }
      },
    })
    const r = await verdictAcross(x, ROUTE, [ALPHA, BETA])
    expect(asked(calls)).toEqual([['beta', null], ['local', null], ['beta', [LEG]], ['local', [LEG]]])
    expect(r.verdict).toEqual({ verdict: 'UNDECIDABLE', found: [LEG] })
    expect(r.notMeasured).toEqual(['Beta: the frame did not answer', "this frame's verdict with the legs the sides found: HTTP 503"])
  })

  it('asks a transaction or an account once, whatever its sides name', async () => {
    const { calls, io: x } = io({ beta: { side: { found: [LEG] } }, local: { verdict: 'UNDECIDABLE', found: [ING] } })
    await verdictAcross(x, { ...ROUTE, kind: 'transaction_id' }, [ALPHA, BETA])
    expect(asked(calls)).toEqual([['beta', null], ['local', null]])
  })
})
