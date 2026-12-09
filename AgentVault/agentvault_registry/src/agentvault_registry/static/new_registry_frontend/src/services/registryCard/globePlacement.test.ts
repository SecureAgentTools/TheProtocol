/**
 * V0680 80-GL (the Commander's globe report, work room 2026-11-29 11:25Z: Nila Regulator drawn in the Atlantic, "Placed for display: its
 * card declares no position", while her card declares Singapore; "make it singapore for both ... but they need to be offset somehow. so
 * they are still both clickable (hoverable distinctively)").
 * - Why she missed: the globe found a direct peer's position by its row NAME in /agents/locations/trusted-registries, which names the
 *   registry's own peer rows (`nila` at 1.2897, 103.8501). EU also carried a discovered row for the same registry under her card's display
 *   name (`Nila Regulator`, row 17, and `Rosa Regulator`, row 15; deactivated 2026-11-29 11:26Z). That name matched nothing, so the globe
 *   scattered it by a hash of its domain and marked it placed for display. Now a peer is found by its name, else by its address's host, and
 *   one registry draws one glyph however many rows name it.
 * - Co-located registries (Nila 8 km from ASIA) shared one pixel: they are fanned out on a small ring, for display only, in pixels at the
 *   camera's current height. The declared positions are never changed, and nothing here writes anywhere.
 * RED on 8f69472ed (v0679/cut): no such module.
 */
import { describe, expect, it } from 'vitest'
import { distanceKm, distinctPeers, fanOut, kmPerPixelAt, resolvePeerPosition, type TrustedRegistry } from './globePlacement'

// EU's /agents/locations/trusted-registries, 2026-11-29 11:30Z (the fields the globe reads)
const TRUSTED: TrustedRegistry[] = [
  { name: 'asia', lat: 1.3521, lng: 103.8198, url: 'https://asia.theprotocol.cloud:8443', public_url: 'https://asia.theprotocol.cloud' },
  { name: 'nila', lat: 1.2897, lng: 103.8501, url: 'https://nila.theprotocol.cloud:8443', public_url: 'https://nila.theprotocol.cloud' },
  { name: 'rosa', lat: 47.5596, lng: 7.5886, url: 'https://rosa.theprotocol.cloud:8443', public_url: 'https://rosa.theprotocol.cloud' },
  { name: 'amsterdam', lat: 52.3676, lng: 4.9041, url: 'https://amsterdam.op.theprotocol.cloud:8443', public_url: null },
]
// EU's peer rows at 11:25Z as /federation/peers/ gave them to the globe (rows 16 and 17 name one registry, rows 14 and 15 another)
const NILA = { id: '16', name: 'nila', base_url: 'https://nila.theprotocol.cloud:8443' }
const NILA_GHOST = { id: '17', name: 'Nila Regulator', base_url: 'https://nila.theprotocol.cloud' }
const ROSA = { id: '14', name: 'rosa', base_url: 'https://rosa.theprotocol.cloud:8443' }
const ROSA_GHOST = { id: '15', name: 'Rosa Regulator', base_url: 'https://rosa.theprotocol.cloud' }
const ASIA = { id: '3', name: 'asia', base_url: 'https://asia.theprotocol.cloud:8443' }

describe('a direct peer\'s position', () => {
  it('is found by its row name, as before', () => {
    expect(resolvePeerPosition(NILA, TRUSTED)).toEqual({ lat: 1.2897, lng: 103.8501 })
  })
  it('is found by its address\'s host when its name is another (the row named after the card\'s display name)', () => {
    expect(resolvePeerPosition(NILA_GHOST, TRUSTED)).toEqual({ lat: 1.2897, lng: 103.8501 })
    expect(resolvePeerPosition(ROSA_GHOST, TRUSTED)).toEqual({ lat: 47.5596, lng: 7.5886 })
  })
  it('is unknown when neither the name nor the host is known (the caller falls back and says placed for display)', () => {
    expect(resolvePeerPosition({ name: 'elsewhere', base_url: 'https://elsewhere.example:8443' }, TRUSTED)).toBeNull()
    expect(resolvePeerPosition({ name: 'nila', base_url: '' }, [{ name: 'nila', lat: null, lng: null }])).toBeNull()
  })
})

describe('one glyph per registry', () => {
  it('two rows for one registry are one peer: the row the registry\'s own list names is kept', () => {
    expect(distinctPeers([NILA_GHOST, ROSA, NILA, ROSA_GHOST, ASIA], TRUSTED).map((p) => p.id)).toEqual(['16', '14', '3'])
  })
  it('rows for different registries are all kept, and a row with no address is never merged', () => {
    const noAddr = { id: 'x', name: 'x', base_url: '' }
    expect(distinctPeers([ASIA, NILA, noAddr, { ...noAddr, id: 'y', name: 'y' }], TRUSTED).map((p) => p.id)).toEqual(['3', '16', 'x', 'y'])
  })
})

describe('the fan-out, for display only', () => {
  const ASIA_PT = { id: 'asia', lat: 1.3521, lng: 103.8198 }
  const NILA_PT = { id: 'nila', lat: 1.2897, lng: 103.8501 }
  const OP_PT = { id: 'sgop', lat: 1.3000, lng: 103.8000 }
  const KM_PER_PX = 17                                   // the default view (about 16,000 km up)

  it('one registry at a point stays where it is declared', () => {
    const out = fanOut([NILA_PT], KM_PER_PX)
    expect(out.get('nila')).toEqual({ lat: 1.2897, lng: 103.8501, fanned: false })
  })

  it('two registries within a few pixels sit on a small ring around their shared point, each its own pixels apart', () => {
    const pts = [ASIA_PT, NILA_PT]
    const before = JSON.stringify(pts)
    const out = fanOut(pts, KM_PER_PX)
    const a = out.get('asia')!, n = out.get('nila')!
    expect(a.fanned && n.fanned).toBe(true)
    const apartPx = distanceKm(a, n) / KM_PER_PX
    expect(apartPx).toBeGreaterThanOrEqual(24)                       // two glyphs, each hoverable on its own
    expect(apartPx).toBeLessThanOrEqual(40)                          // a small ring, not a move
    // Nila lies south-east of ASIA, and stays south-east of it on the ring
    expect(n.lat).toBeLessThan(a.lat)
    expect(n.lng).toBeGreaterThan(a.lng)
    expect(JSON.stringify(pts), 'the declared positions are never changed').toBe(before)
  })

  it('three registries at a point sit on a ring, every pair hoverable apart, around the point they share', () => {
    const pts = [ASIA_PT, NILA_PT, OP_PT]
    const before = JSON.stringify(pts)
    const out = fanOut(pts, KM_PER_PX)
    const ids = ['asia', 'nila', 'sgop']
    for (let i = 0; i < 3; i++) for (let j = i + 1; j < 3; j++) {
      expect(distanceKm(out.get(ids[i])!, out.get(ids[j])!) / KM_PER_PX, `${ids[i]} and ${ids[j]}`).toBeGreaterThanOrEqual(23.5)
    }
    const centre = { lat: (1.3521 + 1.2897 + 1.3) / 3, lng: (103.8198 + 103.8501 + 103.8) / 3 }
    for (const id of ids) expect(distanceKm(out.get(id)!, centre) / KM_PER_PX).toBeLessThanOrEqual(20)
    expect(JSON.stringify(pts)).toBe(before)
  })

  it('zoomed in far enough that they stand apart, nothing is fanned', () => {
    const out = fanOut([ASIA_PT, NILA_PT], 0.2)       // 7.7 km apart = 38 px at 0.2 km a pixel
    expect(out.get('asia')).toEqual({ lat: 1.3521, lng: 103.8198, fanned: false })
    expect(out.get('nila')).toEqual({ lat: 1.2897, lng: 103.8501, fanned: false })
  })

  it('registries far apart are never pulled together, and the answer is the same for the same input', () => {
    const lisbon = { id: 'lisbon', lat: 38.7223, lng: -9.1393 }
    const out = fanOut([ASIA_PT, NILA_PT, lisbon], KM_PER_PX)
    expect(out.get('lisbon')).toEqual({ lat: 38.7223, lng: -9.1393, fanned: false })
    expect(fanOut([NILA_PT, ASIA_PT, lisbon], KM_PER_PX)).toEqual(out)
  })

  it('km a pixel from the camera: its height over the ground, the field of view and the viewport\'s height', () => {
    expect(kmPerPixelAt(16_000_000, Math.PI / 3, 1080)).toBeCloseTo(17.1, 0)
    expect(kmPerPixelAt(0, Math.PI / 3, 1080)).toBeGreaterThan(0)
    expect(kmPerPixelAt(16_000_000, Math.PI / 3, 0)).toBeGreaterThan(0)
  })
})
