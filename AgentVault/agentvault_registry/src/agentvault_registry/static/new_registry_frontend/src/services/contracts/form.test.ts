// V0689 89-CP: the form of a new contract: exact sums, what keeps it from being sent, the body, what stays on the device.
import { describe, expect, it } from 'vitest'
import { asSum, bodyOf, draftFrom, draftShelf, emptyDraft, missingOf, oneReading, totalOf, twoReadings, units, type Draft } from './form'

const NOW = new Date('2026-12-26T12:00:00').getTime()
const draft = (over: Partial<Draft> = {}): Draft => ({ ...emptyDraft(), title: 'Survey', parts: [{ title: 'Map', amount: '10', day: '' }], ...over })

describe('sums', () => {
  it('are exact to eight decimals, with a comma read as the point', () => {
    expect(asSum(units('0,1')! + units('0.2')!)).toBe('0.3')
    expect(totalOf([{ title: '', amount: '12345678901.12345678', day: '' }, { title: '', amount: '0.00000001', day: '' }])).toBe('12345678901.12345679')
    for (const no of ['', '-1', '1.000000001', '1e3', 'ten']) expect(units(no), no).toBeNull()
  })
})

describe('a sum that can be read as two', () => {
  it('is not guessed: one comma or point before exactly three digits keeps the offer from going and adds nothing', () => {
    for (const [typed, big, small] of [['1,000', '1000', '1'], ['1.000', '1000', '1'], ['12.500', '12500', '12.5']]) {
      expect(twoReadings(typed)).toEqual({ big, small })
      const d = draft({ parts: [{ title: '', amount: typed, day: '' }] })
      expect(missingOf(d, NOW), typed).toBe('part_unclear')
      expect(totalOf(d.parts), typed).toBe('0')
    }
  })
  it('leaves every other writing as it was', () => {
    for (const fine of ['1000', '1', '1,5', '1.00', '0,500', '0.125', '1000.000', '1.0000']) {
      expect(twoReadings(fine), fine).toBeNull()
      expect(missingOf(draft({ parts: [{ title: '', amount: fine, day: '' }] }), NOW), fine).toBeNull()
    }
  })
  it('is never put into a field by the page itself', () => {
    expect(oneReading('1.125')).toBe('1.1250')
    expect(draftFrom({ title: 'Again', milestones: [{ title: 'A', amount: 1.125 as any }] }).parts[0].amount).toBe('1.1250')
  })
})

describe('what keeps an offer from going', () => {
  it('is a title, a DID that is none, a part without a sum, a day that has passed', () => {
    expect(missingOf(draft(), NOW)).toBeNull()
    expect(missingOf(draft({ title: ' ' }), NOW)).toBe('title')
    expect(missingOf(draft({ provider: 'fernwood' }), NOW)).toBe('provider')
    expect(missingOf(draft({ parts: [{ title: '', amount: '0', day: '' }] }), NOW)).toBe('part_amount')
    expect(missingOf(draft({ answerBy: '2026-12-25' }), NOW)).toBe('past_day')
  })
})

describe('the body that is sent', () => {
  it('adds the parts up, ends with the latest day and sends nothing empty', () => {
    const body = bodyOf(draft({ parts: [{ title: '', amount: '1.5', day: '2026-12-30' }, { title: 'B', amount: '2', day: '2026-12-28' }] }), NOW)
    expect(body.total_amount).toBe('3.5')
    expect(body.milestones.map((m: any) => [m.title, m.amount])).toEqual([['1', '1.5'], ['B', '2']])
    expect(body.deadline_seconds).toBe(body.milestones[0].due_seconds)
    expect(Object.keys(body)).not.toContain('provider_did')
    expect(Object.keys(body)).not.toContain('terms')
    expect(Object.keys(body)).not.toContain('draft')
  })
})

describe('what is typed stays on the device', () => {
  it('per person and agent, and a broken entry is no draft', () => {
    const kept = new Map<string, string>()
    const store = { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => { kept.set(k, v) }, removeItem: (k: string) => { kept.delete(k) } }
    const shelf = draftShelf(store, 6, 'did:a')
    shelf.write(draft())
    expect(shelf.read()?.title).toBe('Survey')
    expect(draftShelf(store, 6, 'did:b').read()).toBeNull()
    kept.set('contractDraft.v1.6.did:a', '{"title":1}')
    expect(shelf.read()).toBeNull()
    shelf.clear()
    expect(kept.size).toBe(0)
  })
})

describe('offering a contract again', () => {
  it('reads a part as the registry sends it: a number, also a very small one, or a string with ten places', () => {
    const d = draftFrom({ title: 'T', milestones: [{ title: 'a', amount: 1e-8 as any }, { title: 'b', amount: 10.0 as any }, { title: 'c', amount: '2.5000000000' }] })
    expect(d.parts.map(p => p.amount)).toEqual(['0.00000001', '10', '2.5'])
  })
  it('keeps every sum exactly, however small or long', () => {
    const d = draftFrom({ title: 'T', milestones: [{ title: 'a', amount: '0.00000001' }, { title: 'b', amount: '100.00000000' }, { title: 'c', amount: '12345678901.12345678' }] })
    expect(d.parts.map(p => p.amount)).toEqual(['0.00000001', '100', '12345678901.12345678'])
    expect(totalOf(d.parts)).toBe('12345679001.12345679')
  })
})
