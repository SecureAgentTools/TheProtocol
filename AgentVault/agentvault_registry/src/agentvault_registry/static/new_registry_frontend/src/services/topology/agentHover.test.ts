// V0681 80-HV: the hover's facts, read only from what the registry and the card publish (services/topology/agentHover.ts).
import { describe, expect, it } from 'vitest'
import { agentHover, ago, reputationOf, shortDid, REPUTATION_MAX } from './agentHover'
import mirrorNews from '@/components/__fixtures__/hover_mirror_news.json'

describe('reputationOf: the registry\'s 0-1000 score (EigenTrust, 1000 = the most trusted agent)', () => {
  it('reads the score on its own scale', () => {
    expect(REPUTATION_MAX).toBe(1000)
    expect(reputationOf(2)).toEqual({ score: 2, fraction: 0.002, band: 'low' })
    expect(reputationOf(34)?.band).toBe('low')
    expect(reputationOf(100)?.band).toBe('mid')
    expect(reputationOf(1000)).toEqual({ score: 1000, fraction: 1, band: 'top' })
    expect(reputationOf(0)).toEqual({ score: 0, fraction: 0, band: 'none' })
  })
  it('no number is no reputation, and nothing leaves the scale', () => {
    for (const v of [null, undefined, '', 'x', true, Number.NaN]) expect(reputationOf(v), String(v)).toBeNull()
    expect(reputationOf(1234)?.score).toBe(1000)
    expect(reputationOf(-5)?.score).toBe(0)
  })
})

describe('agentHover', () => {
  it('a mirror\'s 0 from the locations rail is not a score; its card says the rest', () => {
    const h = agentHover({ type: 'agent', reputation: 0, isSynced: true, currency: 'ACU', profile: mirrorNews })
    expect(h.reputation).toBeNull()
    expect(h.roles).toEqual(['service', 'mirror'])
    expect(h.home).toEqual({ name: 'ASIA', currency: 'ACU' })
    expect(h.bond).toEqual({ bonded: true, status: 'locked', amount: '250', currency: 'ACU' })
    expect(h.price).toEqual({ rate: '0.5', currency: 'ACU', model: 'per_call' })
    expect(h.seen?.reachability).toBe('reachable')
  })
  it('a tier shows only with what it is computed from', () => {
    expect(agentHover({ tierLabel: 'TRUSTED' }).tier).toBeNull()
    expect(agentHover({ tierLabel: 'TRUSTED', tierBasis: 'globe-events' }).tier).toEqual({ label: 'TRUSTED', basis: 'globe-events' })
    expect(agentHover({ tierLabel: 'TRUSTED', tierBasis: 'globe-rank' }).tier).toBeNull()   // the old basis name is not a basis
  })
  it('an empty entity publishes nothing', () => {
    const h = agentHover({})
    expect([h.reputation, h.tier, h.bond, h.seen, h.skills, h.price, h.organisation, h.location, h.settled]).toEqual(
      [null, null, null, null, null, null, null, null, null])
  })
})

describe('shortDid and ago', () => {
  it('shortens a long DID to its method and the ends of its id', () => {
    expect(shortDid('did:theprotocol:eu.theprotocol.cloud:0fc15206-ca13-4257-884f-656866dd1bb1')).toBe('did:theprotocol:…0fc15206…1bb1')
    expect(shortDid('did:web:a.b')).toBe('did:web:a.b')
  })
  it('says how long ago in the coarsest unit', () => {
    const now = Date.parse('2026-11-30T12:00:00Z')
    expect(ago('2026-11-30T11:55:00Z', now)).toEqual({ n: 5, unit: 'min' })
    expect(ago('2026-11-30T09:00:00Z', now)).toEqual({ n: 3, unit: 'h' })
    expect(ago('2026-11-20T12:00:00Z', now)).toEqual({ n: 10, unit: 'd' })
    expect(ago('not a date', now)).toBeNull()
  })
})
