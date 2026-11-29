// V0677 77-KA: AgentWorld's registry logic, reached by unit tests because no browser suite may drive the globe
// (DESIGN_2026-11-25_REGISTRY_CARD.md, What proves each part done: never a slug where a name exists, a fallback placement
// marked, no "undefined" or "NaN" for any sample topology).
import { describe, expect, it } from 'vitest'
import { expiringCache, registryHoverData, registryName, registryPlacement } from './registryNode'
import card06 from './__fixtures__/card_v06.json'
import card07 from './__fixtures__/card_v07_double.json'

describe('a registry\'s name', () => {
  it('is never the slug where a name exists', () => {
    expect(registryName({ name: 'eu-registry' }, { identity: { display_name: 'EU' } })).toBe('EU')
    expect(registryName({ name: 'eu-registry', displayName: 'EU frame' })).toBe('EU frame')
    expect(registryName({ name: 'eu-registry' }, { identity: { registry_name: 'eu' } })).toBe('eu')
    expect(registryName({ name: 'eu-registry' })).toBe('eu-registry')
    expect(registryName({ name: 'x', displayName: '  ' }, { identity: { display_name: '' } })).toBe('x')
  })
})

describe('where a registry stands', () => {
  const FB = { lat: 48.1, lng: 11.6 }
  it('where its card declares its operator', () => {
    expect(registryPlacement({ card: { operator: { latitude: 50.85, longitude: 4.35 } } }, FB)).toEqual({ lat: 50.85, lng: 4.35, declared: true })
    expect(registryPlacement({ cardLat: '1.29', cardLng: '103.85' }, FB)).toEqual({ lat: 1.29, lng: 103.85, declared: true })
  })
  it('anywhere else is a fallback, marked as placed for display', () => {
    for (const s of [{}, { card: {} }, { card: { operator: { latitude: null, longitude: 4 } } }, { cardLat: 0, cardLng: 0 }, { cardLat: 'x', cardLng: 5 }, { cardLat: 200, cardLng: 5 }]) {
      expect(registryPlacement(s as any, FB)).toEqual({ ...FB, declared: false })
    }
  })
})

describe('the hover card\'s data', () => {
  const topologies = [
    { name: 'eu-registry', displayName: 'EU', status: 'active', hopDepth: 0, agentCount: 6 },
    { name: 'asia', hopDepth: 1 },
    { name: '', status: null, hopDepth: NaN, agentCount: NaN, authMethods: null },
    { name: 'op', placedForDisplay: true, cardSignatureVerified: true, cardEtag: 'e1' },
  ]
  it('never carries "undefined" or "NaN", with or without a card', () => {
    for (const n of topologies) for (const c of [undefined, {}, card06, card07]) {
      expect(JSON.stringify(registryHoverData(n as any, c))).not.toMatch(/undefined|NaN/)
    }
  })
  it('names the registry, never a slug where a name exists, and states the card\'s own versions and role', () => {
    const d = registryHoverData({ name: 'sample-slug' }, card07)
    expect(d.displayName).toBe((card07 as any).identity.display_name)
    expect(d.cardVersion).toBe('0.7')
    expect(d.softwareVersion).toBe((card07 as any).identity.software_version)
    expect(d.role).toBe('frame')
    expect(d.agentCount).toBe((card07 as any).stats.agent_count)
  })
  it('the role is read from the posture\'s is_federated_operator (K1), nothing else', () => {
    expect(registryHoverData({ name: 'op' }, { posture: { is_federated_operator: true } }).role).toBe('operator')
    expect(registryHoverData({ name: 'f' }, { posture: { is_federated_operator: false } }).role).toBe('frame')
    expect(registryHoverData({ name: 'x' }, { posture: {} }).role).toBeNull()
    expect(registryHoverData({ name: 'x' }, { posture: { role: 'frame' } }).role).toBeNull()
  })
  it('a read-only registry\'s card says degraded (K1), and a measured state still comes first', () => {
    expect(registryHoverData({ name: 'x', status: 'active' }, { lifecycle: { status: 'degraded' } }).status).toBe('degraded')
    expect(registryHoverData({ name: 'x' }, { lifecycle: { status: 'degraded' } }, 'up').status).toBe('up')
  })
  it('invents nothing: no health, no description, an unread agent count is unknown', () => {
    const d = registryHoverData({ name: 'asia' })
    expect(d.health).toBeNull()
    expect(d.description).toBeNull()
    expect(d.agentCount).toBeNull()
    expect(registryHoverData({ name: 'eu' }, { stats: { native_agent_count: 6, federated_agent_count: 157 } }).agentCount).toBe(163)
  })
  it('carries the fallback mark and a measured status', () => {
    expect(registryHoverData({ name: 'op', placedForDisplay: true }).placedForDisplay).toBe(true)
    expect(registryHoverData({ name: 'op', status: 'active' }, undefined, 'degraded').status).toBe('degraded')
  })
})

describe('a cache with an expiry', () => {
  it('forgets an entry after its time', () => {
    let t = 0
    const c = expiringCache<string>(1000, () => t)
    c.set('a', 'x')
    expect(c.get('a')).toBe('x')
    t = 1001
    expect(c.get('a')).toBeUndefined()
    expect(c.size).toBe(0)
  })
})
