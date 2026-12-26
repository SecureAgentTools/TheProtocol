/**
 * V0688 G2 and G4, the pure half: the network a registry's hover data names, and where this registry's own node stands.
 */
import { describe, expect, it } from 'vitest'
import { networkOf, ownNodePlacement, registryHoverData, registryPlacement } from './registryNode'

const CITY = { lat: 50.11, lng: 8.68 }

describe('G4: this registry\'s own node stands where its own card declares, whatever an administrator entered', () => {
  it('a card with a position decides, and the node is not marked as placed for display', () => {
    const p = ownNodePlacement({ operator: { latitude: 52.52, longitude: 13.405 } }, CITY)
    expect(p).toEqual({ lat: 52.52, lng: 13.405, placedForDisplay: false })
  })
  it('a card with a position and no administrator location at all: the card decides (the case that ran on the landing page without a card)', () => {
    expect(ownNodePlacement({ operator: { latitude: -33.87, longitude: 151.21 } }, CITY).lat).toBe(-33.87)
  })
  it('a card without a position falls back to the known city of its name and says so', () => {
    for (const card of [null, undefined, {}, { operator: {} }, { operator: { latitude: null, longitude: null } }, { operator: { latitude: 0, longitude: 0 } }, { operator: { latitude: 'x', longitude: 4 } }, { operator: { latitude: 99, longitude: 4 } }]) {
      expect(ownNodePlacement(card as any, CITY), JSON.stringify(card)).toEqual({ ...CITY, placedForDisplay: true })
    }
  })
  it('it reads the card and the city only: there is nothing else to pass in', () => {
    expect(ownNodePlacement.length).toBe(2)
    expect(registryPlacement({ card: { operator: { latitude: 1, longitude: 2 } } }, CITY).declared).toBe(true)
  })
})

describe('G2: the network a hover card names', () => {
  it('a treaty network is carried with its name; anything else is this registry\'s own network (null)', () => {
    expect(networkOf({ name: ' Washington Network ', treaty: true })).toEqual({ name: 'Washington Network', treaty: true })
    for (const n of [null, undefined, {}, { name: 'x', treaty: false }, { name: '', treaty: true }, { name: '  ', treaty: true }, { treaty: true }, { name: 5, treaty: true }, 'x', 5] as any[]) expect(networkOf(n), JSON.stringify(n)).toBeNull()
  })
  it('the hover data carries the network, and a treaty registry is no hop of this registry\'s', () => {
    const ours = registryHoverData({ name: 'eu', hopDepth: 1 })
    expect(ours.network).toBeNull()
    expect(ours.hopDepth).toBe(1)
    const theirs = registryHoverData({ name: 'pframe', hopDepth: -1, network: { name: 'Washington Network', treaty: true } })
    expect(theirs.network).toEqual({ name: 'Washington Network', treaty: true })
    expect(theirs.hopDepth).toBeNull()
  })
  it('the marks of a treaty registry are carried as ours are', () => {
    const d = registryHoverData({ name: 'pframe', network: { name: 'W', treaty: true }, visual: { orbColor: '#ff8800', flareEncirclementVariant: 'inferno' } })
    expect(d.visual).toEqual({ orbColor: '#ff8800', flareEncirclementVariant: 'inferno' })
  })
})
