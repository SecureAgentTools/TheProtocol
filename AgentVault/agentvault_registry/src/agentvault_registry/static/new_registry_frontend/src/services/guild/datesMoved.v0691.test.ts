// 91-SC: under a date that moved because the network was off, a history says the old date, the new one and from when to when.
import { describe, it, expect } from 'vitest'
import { contractEventWord, datesMovedLine, eventWord } from './orderView'

const t = (_k: string, f: string) => f
const tp = (_k: string, f: string, p: Record<string, any>) => f.replace(/\{(\w+)\}/g, (_m, k) => String(p[k]))
const when = (iso: string) => `<${iso}>`
const said = { before: 'a', until: 'b', off_from: 'c', off_until: 'd' }

describe('a date that moved because the network was off', () => {
  it('has a name of its own in both histories', () => {
    expect(eventWord('dates_moved', t)).toBe('Date moved: the network was off')
    expect(contractEventWord('dates_moved', t)).toBe('Date moved: the network was off')
  })

  it('says the old date, the new one and from when to when', () => {
    const line = 'The date moved from <a> to <b>: this network was off from <c> to <d>.'
    expect(datesMovedLine({ type: 'dates_moved', payload: said }, tp, when)).toBe(line)
    expect(datesMovedLine({ event_type: 'dates_moved', payload: JSON.stringify(said) }, tp, when)).toBe(line)
  })

  it('says where a treaty cut it short, or left it as it was', () => {
    expect(datesMovedLine({ type: 'dates_moved', payload: { ...said, capped: true } }, tp, when)).toContain('not past the end of the treaty')
    expect(datesMovedLine({ type: 'dates_moved', payload: { ...said, until: 'a', capped: true } }, tp, when)).toMatch(/^The date stays <a>:/)
  })

  it('says nothing for another step, or without the times', () => {
    expect(datesMovedLine({ type: 'extended', payload: said }, tp, when)).toBe('')
    expect(datesMovedLine({ type: 'dates_moved', payload: { until: 'b' } }, tp, when)).toBe('')
    expect(datesMovedLine(null, tp, when)).toBe('')
  })
})
