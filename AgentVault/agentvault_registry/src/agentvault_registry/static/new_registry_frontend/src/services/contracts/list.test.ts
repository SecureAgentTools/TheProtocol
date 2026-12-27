// V0689 89-CP: the sums on top and the order within a group.
import { describe, expect, it } from 'vitest'
import { figureSum, isGroup, ordered, total } from './list'

const sum = (v: string | number, c: string) => `${v} ${c}`
const fig = (held: string | null, paid: string | null = '1') => ({ count: 2, sums: [{ currency: 'ECU', count: 2, amount: '30', paid, held }] })

describe('the figures', () => {
  it('give what waits, what is held and what was paid, and no smaller number where one is unknown', () => {
    expect(figureSum('yours', fig('5'), sum)).toBe('30 ECU')
    expect(figureSum('running', fig('5'), sum)).toBe('5 ECU')
    expect(figureSum('ended', fig('5', '7'), sum)).toBe('7 ECU')
    expect(figureSum('running', fig(null), sum)).toBe('')
    expect(figureSum('running', undefined, sum)).toBe('')
    expect(total({ yours: fig('1'), running: fig('1'), disputed: fig('1'), ended: fig('1') })).toBe(8)
    expect([isGroup('ended'), isGroup('all'), isGroup(undefined)]).toEqual([true, false, false])
  })
})

describe('the order within a group', () => {
  const row = (at: string | null) => ({ row: { at }, c: {} }) as any
  it('is the nearest moment first, the newest end first, and rows without a moment last', () => {
    const list = [row('2026-12-29T00:00:00Z'), row(null), row('2026-12-27T00:00:00Z')]
    expect(ordered('running', list).map(x => x.row.at)).toEqual(['2026-12-27T00:00:00Z', '2026-12-29T00:00:00Z', null])
    expect(ordered('ended', list).map(x => x.row.at)).toEqual(['2026-12-29T00:00:00Z', '2026-12-27T00:00:00Z', null])
  })
})
