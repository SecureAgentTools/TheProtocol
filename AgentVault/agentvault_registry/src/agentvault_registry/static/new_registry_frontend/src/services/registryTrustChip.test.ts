import { describe, expect, it } from 'vitest'
import { unmeasuredChip, hasVerifiedRecord } from './registryTrustChip'

/**
 * V0675 (backlog order gwo_fcb41c3d6e9179c566e57c87; the report with its screenshot is at work seq 580): on Shenzhen's Discovery, EU's agents wore
 * an "unmeasured" chip (tooltip "eu: Unmeasured: 0 settled interaction(s), not enough to judge") beside "63 jobs verified, 4.9, Expert" for the
 * same agent. The chip is the VIEWING registry's own measure of its dealings with the agent's home; it read as if the agent were unmeasured.
 * Now the chip says whose measure it is, and gives way where the agent's home has a verified record on the card. One rule for every peer.
 */
const say = {
  t: (_k: string, fb: string) => fb,
  tp: (_k: string, fb: string, p: Record<string, string>) => fb.replace(/\{(\w+)\}/g, (_m, k) => p[k] ?? `{${k}}`),
}
const tr = { state: 'unmeasured', label: 'Unmeasured — 0 settled interaction(s), not enough to judge' }

describe('the verified record the home stands behind', () => {
  it('is the agent\'s own job count on the card: any verified job counts, none or a missing record does not', () => {
    expect(hasVerifiedRecord({ track_record: { jobs: 63 } })).toBe(true)
    expect(hasVerifiedRecord({ track_record: { jobs: 1 } })).toBe(true)
    expect(hasVerifiedRecord({ track_record: { jobs: 0 } })).toBe(false)
    expect(hasVerifiedRecord({ track_record: null })).toBe(false)
    expect(hasVerifiedRecord({})).toBe(false)
    expect(hasVerifiedRecord(null)).toBe(false)
  })
})

describe('the unmeasured chip', () => {
  it('gives way where the agent carries a verified record (the screenshot: 63 jobs verified beside EU "unmeasured")', () => {
    expect(unmeasuredChip({ track_record: { jobs: 63 } }, tr, 'EU', 'Shenzhen', say)).toBeNull()
  })
  it('names whose measure it is where there is no record: this registry\'s own dealings with the home', () => {
    const chip = unmeasuredChip({ track_record: null }, tr, 'EU', 'Shenzhen', say)!
    expect(chip.state).toBe('unmeasured')
    expect(chip.short).toBe('too few dealings here')
    expect(chip.title).toContain('Shenzhen')
    expect(chip.title).toContain('EU')
    expect(chip.title).toMatch(/not about the agent/i)
    expect(chip.title).not.toMatch(/Unmeasured|settled interaction\(s\)/)   // the service's sentence (and its count) is not repeated
  })
  it('is one rule for every peer: only the two names change', () => {
    const a = unmeasuredChip({}, tr, 'EU', 'Shenzhen', say)!
    const b = unmeasuredChip({}, tr, 'Sandbox Alpha', 'Amsterdam', say)!
    expect(b.short).toBe(a.short)
    expect(b.title).toBe(a.title.split('Shenzhen').join('Amsterdam').split('EU').join('Sandbox Alpha'))
  })
  it('never prints a count it was not given, and reads the names it was given when they are empty', () => {
    const chip = unmeasuredChip({}, tr, 'EU', '', say)!
    expect(chip.title).toContain('This registry')
  })
})
