/**
 * V0684 84-DA: the lines every screen uses to name the devices that approve, and how long a waiting removal has left.
 * The queue, Settings and Pocket say them the same way: the device's name, phone or desk, when its key was enrolled and
 * last used; a waiting removal with its due time and the time left (hours and minutes, then "due now").
 *
 * BASE (fe0bba062): none of `minutesLeft`, `approverLine` or `removalLeftLine` exist (the queue had its own approver
 * line and no removal's time left).
 */
import { describe, expect, it } from 'vitest'
import { approverLine, minutesLeft, removalLeftLine, type Approver, type RemovalGroup } from './deviceKey'

const NOW = new Date('2026-12-11T12:00:00Z').getTime()
const fill = (s: string, v: Record<string, string | number>) => s.replace(/\{(\w+)\}/g, (_m, k) => String(v[k] ?? ''))
const words = { t: (_k: string, f: string) => f, tp: (_k: string, f: string, v: Record<string, string | number>) => fill(f, v), locale: 'en' }

describe('minutesLeft', () => {
  it('rounds up the minutes to a due time, 0 once due, null where there is no time', () => {
    expect(minutesLeft(new Date(NOW + 23 * 3600_000 + 59_000).toISOString(), NOW)).toBe(23 * 60 + 1)
    expect(minutesLeft(new Date(NOW + 1).toISOString(), NOW)).toBe(1)
    expect(minutesLeft(new Date(NOW - 5_000).toISOString(), NOW)).toBe(0)
    expect(minutesLeft(null, NOW)).toBe(null)
    expect(minutesLeft('not a time', NOW)).toBe(null)
  })
})

describe('removalLeftLine', () => {
  const group = (dueAt: string | null, names: (string | null)[]): RemovalGroup => ({
    id: 'rm_1', kind: 'by_code', via: 'totp', requestedAt: null, dueAt,
    devices: names.map((name, i) => ({ id: i + 1, name })),
  })

  it('names the devices, the due time and the hours and minutes left', () => {
    const line = removalLeftLine(group(new Date(NOW + (5 * 60 + 7) * 60_000).toISOString(), ['Pixel 9', null]), words, NOW)
    expect(line).toContain('A removal already waits: Pixel 9, a device with no name, due ')
    expect(line).toContain('(5 h 7 min left)')
  })

  it('says minutes alone under an hour, and "due now" once due', () => {
    expect(removalLeftLine(group(new Date(NOW + 42 * 60_000).toISOString(), ['Desk']), words, NOW)).toContain('(42 min left)')
    expect(removalLeftLine(group(new Date(NOW - 60_000).toISOString(), ['Desk']), words, NOW))
      .toContain('(due now, it completes within a few minutes)')
  })
})

describe('approverLine', () => {
  const a = (over: Partial<Approver>): Approver => ({ id: 3, name: 'Pixel 9', form: 'phone',
    enrolledAt: '2026-12-01T09:00:00Z', lastUsedAt: null, ...over })

  it('names the device, phone or desk, and its key\'s enrolment and last use', () => {
    const line = approverLine(a({ lastUsedAt: '2026-12-10T18:30:00Z' }), words)
    expect(line.startsWith('Pixel 9 · phone · enrolled ')).toBe(true)
    expect(line).toContain(' · last used ')
    expect(approverLine(a({}), words)).toContain('no use recorded')
  })

  it('says what is not known rather than leaving it out', () => {
    expect(approverLine(a({ name: null, form: null, enrolledAt: null }), words))
      .toBe('A device with no name · phone or desk · no use recorded')
    expect(approverLine(a({ form: 'desk' }), words)).toContain(' · desk · ')
  })
})
