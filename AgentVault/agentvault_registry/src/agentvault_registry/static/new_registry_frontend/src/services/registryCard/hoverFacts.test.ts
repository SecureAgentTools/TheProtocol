// V0677 77-KP: the hover card's data says what is measured and nothing else (no literal health, no invented status, no "undefined" or "NaN").
import { describe, expect, it } from 'vitest'
import { hoverFacts } from './hoverFacts'

const PLATE = { kind: 'regulated' as const, authority: 'Sample Authority', regulator: 'R', regulatorTrustDomain: 'r.example', jurisdiction: 'CH', domain: 'payments', expiresAt: null, demonstration: false }

describe('the hover card\'s facts', () => {
  it('an agent count nobody measured reads unknown, never 0, and a health nobody measured is no row (null), never 100% or "unknown"', () => {
    const f = hoverFacts({ name: 'asia' })
    expect(f.health).toBeNull()
    expect(f.agents).toBe('unknown')
    expect(f.status).toBe('UNKNOWN')
    expect(f.statusKnown).toBe(false)
  })
  it('measured values read as measured', () => {
    const f = hoverFacts({ name: 'asia', displayName: 'ASIA', status: 'active', health: 97.6, agentCount: 12, role: 'frame', softwareVersion: 'V0675', unit: 'ACU' })
    expect(f).toMatchObject({ title: 'ASIA', status: 'ACTIVE', statusKnown: true, health: '98%', agents: '12', role: 'frame', softwareVersion: 'V0675', unit: 'ACU' })
  })
  it('never prints undefined or NaN, for any odd row', () => {
    const rows = [{ name: '' }, { name: 'x', health: NaN, agentCount: Infinity }, { name: 'x', health: '50' as any, status: '  ' }, { name: undefined as any }]
    for (const r of rows) expect(JSON.stringify(hoverFacts(r))).not.toMatch(/undefined|NaN|Infinity/)
  })
  it('names the regulator only from a verified plate, and marks a demonstration', () => {
    expect(hoverFacts({ name: 'x' }).regulatedBy).toBeNull()
    expect(hoverFacts({ name: 'x' }, { plates: [PLATE] }).regulatedBy).toBe('Sample Authority · CH · payments')
    expect(hoverFacts({ name: 'x' }, { plates: [{ ...PLATE, demonstration: true }] }).demonstration).toBe(true)
    const frame = { kind: 'regulator_frame' as const, authority: 'A', jurisdictions: ['CH'], domains: ['payments'], demonstration: true }
    expect(hoverFacts({ name: 'x' }, { frame })).toMatchObject({ regulatedBy: 'Regulator frame · CH · payments', demonstration: true })
  })
})
