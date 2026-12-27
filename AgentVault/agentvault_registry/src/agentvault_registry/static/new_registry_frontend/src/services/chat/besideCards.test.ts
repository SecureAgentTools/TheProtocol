/** V0689 89-OC: a card carried beside the page is drawn, and counts for nothing that looks at the page's own lines. */
import { describe, it, expect } from 'vitest'
import { cardSeqs, lacksCard, takeBeside, withBeside } from './besideCards'

const card = (rev = 0) => ({ id: 'card', seq: 1, card_rev: rev, card: { type: 'contract.live' } })
const step = { id: 's', seq: 41, step: true, reply_to: 'card' } as any
const line = { id: 'a', seq: 40 }

describe('cards beside a page', () => {
  it('keeps one copy of each, the newer card', () => {
    const held = takeBeside([], [card(2)])
    expect(takeBeside(held, [card(2)])).toBe(held)
    expect(takeBeside(held, [card(1)])).toBe(held)
    expect(takeBeside(held, [card(3)]).map((c) => c.card_rev)).toEqual([3])
    expect(takeBeside(held, undefined)).toBe(held)
  })

  it('draws them with the page, marked, and drops one the page holds itself', () => {
    const page = [line, step]
    expect(withBeside(page, [card()], page).map((m: any) => [m.id, !!m.aside])).toEqual([['card', true], ['a', false], ['s', false]])
    const whole = [card(), line, step]
    expect(withBeside(whole, [card()], whole)).toBe(whole)
    expect(withBeside(page, [], page)).toBe(page)
  })

  it('says when a step line has no card here, and where a jump to it goes', () => {
    expect(lacksCard(step, [line, step], [])).toBe(true)
    expect(lacksCard(step, [line, step], [card()])).toBe(false)
    expect(lacksCard(line as any, [line], [])).toBe(false)
    expect([...cardSeqs([line, step], withBeside([line, step], [card()], [line, step]))]).toEqual([[41, 1]])
    expect([...cardSeqs([line, step], [line, step])]).toEqual([])
  })
})
