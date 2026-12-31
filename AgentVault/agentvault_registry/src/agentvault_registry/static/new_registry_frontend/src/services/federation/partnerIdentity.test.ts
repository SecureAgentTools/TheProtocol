import { describe, it, expect } from 'vitest'
import { cardWords, codeGroups, copyOf, dayWords, firstDifferingGroup, isNetworkRow, plainCode, toneOf, wholeCode } from './partnerIdentity'

/** V0691 91-PA: what the page knows about a network's identity copy before anything is checked, and the code a person types. */
const DAY = 86400
const NOW = Date.UTC(2027, 0, 10, 12, 0, 0)
const copy = (fr: any, flags: string[] = []) => copyOf(fr, flags, NOW)
const CODE = '9278 26E0 6E03 DC59 1F7A B384 0D2C 55E9 AA61 7C40 28D5 F319 63BE 9057 E1C2 4B0A'
const tp = (_key: string, fallback: string, params: Record<string, any>) => fallback.replace(/\{(\w+)\}/g, (_m, k) => String(params[k]))

describe('how the copy stands', () => {
  it('is broken once its authorities have ended, whatever else the row says', () => {
    const c = copy({ expires_in_seconds: -DAY, age_seconds: 9 * DAY, refresh_critical: true }, ['frame_bundle_stale'])
    expect(c.state).toBe('broken')
    expect(toneOf(c.state)).toBe('bad')
    expect(c.endsAt?.getTime()).toBe(NOW - DAY * 1000)
  })
  it('is overdue when the registry says it was not renewed in time', () => {
    const c = copy({ expires_in_seconds: 4 * DAY, age_seconds: 6 * DAY, refresh_overdue: true })
    expect([c.state, toneOf(c.state)]).toEqual(['overdue', 'warn'])
    expect(c.since?.getTime()).toBe(NOW - 6 * DAY * 1000)
  })
  it('a young copy is stated by its end date and is never drawn as healthy', () => {
    const c = copy({ expires_in_seconds: 2 * DAY, age_seconds: 3600 })
    expect([c.state, toneOf(c.state)]).toEqual(['ends', 'plain'])
    for (const state of ['broken', 'overdue', 'ends', 'unreadable', 'missing', 'none'] as const) expect(toneOf(state)).not.toBe('ok')
  })
  it('says when it is not renewed here, cannot be read, or is not known', () => {
    expect(copy({ error: 'no bundle' }, ['frame_bundle_stale']).state).toBe('missing')
    expect(copy({ error: 'timeout' }).state).toBe('unreadable')
    expect(copy(null).state).toBe('none')
    expect(copy(null, ['frame_bundle_stale']).state).toBe('missing')
    expect(cardWords(copy(null), tp, 'en')).toBe('')
  })
  it('gives the card one line with the date', () => {
    expect(cardWords(copy({ expires_in_seconds: 2 * DAY, age_seconds: 1 }), tp, 'en')).toBe('Identity copy ends January 12')
    expect(cardWords(copy({ expires_in_seconds: -6 * DAY }), tp, 'en')).toBe('Identity broken since January 4')
  })
  it('names a day in UTC, the same for both sides of the telephone', () => {
    expect(dayWords(new Date('2027-01-12T23:30:00Z'), 'en')).toBe('January 12')
    expect(dayWords(new Date('2027-01-12T00:30:00Z'), 'en')).toBe('January 12')
  })
  it('only a network has the block', () => {
    expect(['frame', 'partner', 'direct_peer', 'cloud_operator', 'discovered'].map(isNetworkRow)).toEqual([true, true, false, false, false])
  })
})

describe('the code a person types', () => {
  it('counts whole only, however it is spaced or cased', () => {
    expect(wholeCode(CODE)).toBe(true)
    expect(wholeCode(CODE.toLowerCase().replace(/ /g, '\n'))).toBe(true)
    expect(wholeCode(CODE.slice(0, -1))).toBe(false)
    expect(wholeCode(`${CODE}0`)).toBe(false)
    expect(wholeCode(CODE.replace('9278', '927G'))).toBe(false)
    expect(codeGroups(plainCode(CODE))).toHaveLength(16)
  })
  it('names the first group that differs', () => {
    expect(firstDifferingGroup(CODE, CODE)).toBeNull()
    expect(firstDifferingGroup(CODE.replace('1F7A', '1F7B').replace('4B0A', '4B0B'), CODE)).toBe(5)
    expect(firstDifferingGroup(CODE.replace('9278', '1278'), CODE)).toBe(1)
  })
})
