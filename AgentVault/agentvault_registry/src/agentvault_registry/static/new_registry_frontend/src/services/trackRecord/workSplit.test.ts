/**
 * V0677 77-R6 (order gwo_f00367e0685faa4083faaf22): in-house work in the console, the rules. 77-R2's split read one way for an agent's
 * summary or compact and a firm's two sides; in-house and not-stated work is shown, never hidden, and counted as history.
 */
import { describe, it, expect } from 'vitest'
import { agentSplit, firmSplit, hasOtherWork, splitLine, totalJobs } from './workSplit'

const tp = (_k: string, f: string, p: Record<string, unknown>) => f.replace(/\{(\w+)\}/g, (_m, k) => String(p[k]))
const part = (jobs: number, volume: any[] = []) => ({ jobs, local_jobs: jobs, traveled_jobs: 0, volume })
const SPLIT = { rule: 'related_party/1', for_others: part(12, [{ currency: 'ECU', total: '120.5', jobs: 12 }]), in_house: part(3),
  not_stated: part(1) }

describe('an agent\'s split', () => {
  it('none under off (no split) or from a registry before R2: every surface reads as before', () => {
    expect(agentSplit({ jobs: 4 })).toBeNull()
    expect(agentSplit(null)).toBeNull()
    expect(agentSplit({ split: { rule: 'x', for_others: part(1) } })).toBeNull()      // a group missing: not a split
  })
  it('read from a summary or a compact alike; its line names for others always and the other groups when they hold work', () => {
    const s = agentSplit({ split: SPLIT })!
    expect([s.for_others.jobs, s.in_house.jobs, s.not_stated.jobs]).toEqual([12, 3, 1])
    expect(s.for_others.volume).toEqual([{ currency: 'ECU', total: '120.5', jobs: 12 }])
    expect(splitLine(s, tp)).toBe('12 for others · 3 in-house · 1 not stated')
    expect(splitLine(agentSplit({ split: { ...SPLIT, not_stated: part(0) } })!, tp)).toBe('12 for others · 3 in-house')
  })
  it('all in-house: other work, and history, though the headline is zero', () => {
    const s = agentSplit({ split: { ...SPLIT, for_others: part(0), not_stated: part(0) } })!
    expect([hasOtherWork(s), totalJobs(s)]).toEqual([true, 3])
    expect(hasOtherWork(agentSplit({ split: { ...SPLIT, in_house: part(0), not_stated: part(0) } }))).toBe(false)
    // not-stated work alone is other work too (its home named no owner: shown, never folded into nothing)
    expect(hasOtherWork(agentSplit({ split: { ...SPLIT, in_house: part(0), not_stated: part(2) } }))).toBe(true)
  })
})

describe('a firm\'s split', () => {
  it('delivered counts jobs and earned; commissioned counts orders and paid', () => {
    const d = firmSplit({ rule: 'r', for_others: { jobs: 2, per_currency: [{ currency: 'ECU', jobs: 2, earned: '9' }] },
      in_house: { jobs: 5, per_currency: [] }, not_stated: { jobs: 0, per_currency: [] } }, 'delivered')!
    expect([d.for_others.jobs, d.for_others.volume[0].total, d.in_house.jobs]).toEqual([2, '9', 5])
    const c = firmSplit({ rule: 'r', for_others: { orders: 1, per_currency: [{ currency: 'ECU', orders: 1, paid: '4' }] },
      in_house: { orders: 0, per_currency: [] }, not_stated: { orders: 2, per_currency: [] } }, 'commissioned')!
    expect([c.for_others.jobs, c.for_others.volume[0].total, c.not_stated.jobs]).toEqual([1, '4', 2])
    expect(firmSplit(undefined, 'delivered')).toBeNull()
  })
})
