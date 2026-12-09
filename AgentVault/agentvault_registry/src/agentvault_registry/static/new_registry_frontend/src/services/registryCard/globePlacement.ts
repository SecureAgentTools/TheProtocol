/**
 * V0680 80-GL: where the globe draws a registry.
 *
 * - A direct peer stands where the registry's own list puts it (/agents/locations/trusted-registries: each peer row's name, its
 *   addresses, and the operator coordinates its card declares). A peer is found there by its row name, else by its address's host:
 *   a second row for the same registry, named after its card's display name (EU's discovered rows "Nila Regulator" and "Rosa
 *   Regulator"), matched no name and was scattered by a hash of its domain into the Atlantic, marked placed for display.
 * - One registry draws one glyph: rows naming the same host are one peer, the row the registry's own list names kept.
 * - Registries whose glyphs would fall within a few pixels of each other at the camera's current height are fanned out on a small
 *   ring around the point they share, so each stays hoverable and clickable on its own. This is for display only: the declared
 *   positions are never changed, and nothing here is written to a card, a row or an answer (a value invented for legibility must
 *   never be written where it will be read as fact).
 */

export interface TrustedRegistry {
  name?: string | null
  lat?: number | null
  lng?: number | null
  url?: string | null
  public_url?: string | null
}

export interface PeerLike { name?: string | null, base_url?: string | null }
export interface LatLng { lat: number, lng: number }
export interface GlobePoint extends LatLng { id: string }
export interface DisplayPosition extends LatLng { fanned: boolean }

const EARTH_KM = 6371.0088
const RAD = Math.PI / 180

function valid(lat: unknown, lng: unknown): LatLng | null {
  const a = typeof lat === 'number' ? lat : NaN
  const o = typeof lng === 'number' ? lng : NaN
  if (!Number.isFinite(a) || !Number.isFinite(o) || Math.abs(a) > 90 || Math.abs(o) > 180) return null
  return { lat: a, lng: o }
}

/** The lower-cased host of an address ("" when there is none), the same key the globe's topology uses (useTopologyDiscovery.domainKey). */
export function hostOf(url: unknown): string {
  const s = typeof url === 'string' ? url.trim() : ''
  if (!s) return ''
  try {
    return new URL(/^https?:\/\//i.test(s) ? s : `https://${s}`).hostname.toLowerCase()
  } catch {
    return ''
  }
}

const nameOf = (v: unknown): string => (typeof v === 'string' ? v.trim().toLowerCase() : '')

/** A direct peer's declared position: by its row name in the registry's own list, else by its address's host; null when neither is known. */
export function resolvePeerPosition(peer: PeerLike, trusted: TrustedRegistry[]): LatLng | null {
  const name = nameOf(peer.name)
  if (name) {
    for (const t of trusted) {
      if (nameOf(t.name) === name) {
        const c = valid(t.lat, t.lng)
        if (c) return c
      }
    }
  }
  const host = hostOf(peer.base_url)
  if (!host) return null
  for (const t of trusted) {
    if (hostOf(t.url) === host || hostOf(t.public_url) === host) {
      const c = valid(t.lat, t.lng)
      if (c) return c
    }
  }
  return null
}

/** One peer per registry: rows naming the same host are one, the row the registry's own list names kept (else the first); a row with no
 *  address is never merged. The order is the order each registry first appears in. */
export function distinctPeers<T extends PeerLike>(peers: T[], trusted: TrustedRegistry[]): T[] {
  const named = new Set(trusted.map((t) => nameOf(t.name)).filter(Boolean))
  const groups = new Map<string, T[]>()
  peers.forEach((p, i) => {
    const key = hostOf(p.base_url) || `#row-${i}`
    const g = groups.get(key)
    if (g) g.push(p)
    else groups.set(key, [p])
  })
  return [...groups.values()].map((g) => g.find((p) => named.has(nameOf(p.name))) ?? g[0])
}

/** The great-circle distance in km. */
export function distanceKm(a: LatLng, b: LatLng): number {
  const dLat = (b.lat - a.lat) * RAD
  const dLng = (b.lng - a.lng) * RAD
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(a.lat * RAD) * Math.cos(b.lat * RAD) * Math.sin(dLng / 2) ** 2
  return 2 * EARTH_KM * Math.asin(Math.min(1, Math.sqrt(h)))
}

/** Km a pixel at the screen's centre, from the camera's height over the ground (m), its vertical field of view (radians) and the
 *  viewport's height (px). */
export function kmPerPixelAt(heightM: number, fovyRad: number, viewportPx: number): number {
  const h = Math.max(Number(heightM) || 0, 1)
  const px = Math.max(Number(viewportPx) || 0, 1)
  return (2 * h * Math.tan((Number(fovyRad) || Math.PI / 3) / 2)) / px / 1000
}

function bearing(from: LatLng, to: LatLng): number {
  const y = Math.sin((to.lng - from.lng) * RAD) * Math.cos(to.lat * RAD)
  const x = Math.cos(from.lat * RAD) * Math.sin(to.lat * RAD) - Math.sin(from.lat * RAD) * Math.cos(to.lat * RAD) * Math.cos((to.lng - from.lng) * RAD)
  const b = Math.atan2(y, x)
  return b < 0 ? b + 2 * Math.PI : b
}

/**
 * Display positions for the globe's registries at `kmPerPixel`: a registry with no neighbour within `nearPx` keeps its declared
 * position; a group of neighbours sits on a ring around their shared point, in their geographic order around it, each at least
 * `minSepPx` from the next (a ring of at least `ringPx`). The input is never changed; the same points give the same answer in any order.
 */
export function fanOut(points: GlobePoint[], kmPerPixel: number, opts: { nearPx?: number, ringPx?: number, minSepPx?: number } = {}): Map<string, DisplayPosition> {
  const nearPx = opts.nearPx ?? 22
  const ringPx = opts.ringPx ?? 14
  const minSepPx = opts.minSepPx ?? 24
  const kpp = Math.max(Number(kmPerPixel) || 0, 1e-6)
  const pts = [...points].sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0))
  // neighbours within nearPx form a group (single link)
  const parent = pts.map((_, i) => i)
  const root = (i: number): number => (parent[i] === i ? i : (parent[i] = root(parent[i])))
  for (let i = 0; i < pts.length; i++) {
    for (let j = i + 1; j < pts.length; j++) {
      if (distanceKm(pts[i], pts[j]) / kpp < nearPx) parent[root(j)] = root(i)
    }
  }
  const groups = new Map<number, GlobePoint[]>()
  pts.forEach((p, i) => {
    const r = root(i)
    const g = groups.get(r)
    if (g) g.push(p)
    else groups.set(r, [p])
  })
  const out = new Map<string, DisplayPosition>()
  for (const g of groups.values()) {
    if (g.length === 1) {
      out.set(g[0].id, { lat: g[0].lat, lng: g[0].lng, fanned: false })
      continue
    }
    const n = g.length
    const lat = g.reduce((s, p) => s + p.lat, 0) / n
    const lng = Math.atan2(g.reduce((s, p) => s + Math.sin(p.lng * RAD), 0), g.reduce((s, p) => s + Math.cos(p.lng * RAD), 0)) / RAD
    const centre = { lat, lng }
    const ordered = g
      .map((p) => ({ p, b: distanceKm(centre, p) < 1e-6 ? NaN : bearing(centre, p) }))
      .sort((x, y) => (Number.isNaN(x.b) ? 1 : 0) - (Number.isNaN(y.b) ? 1 : 0) || x.b - y.b || (x.p.id < y.p.id ? -1 : 1))
    const first = Number.isNaN(ordered[0].b) ? 0 : ordered[0].b
    const rKm = Math.max(ringPx, minSepPx / (2 * Math.sin(Math.PI / n))) * kpp
    const cosLat = Math.max(Math.cos(lat * RAD), 0.01)
    ordered.forEach(({ p }, k) => {
      const t = first + (2 * Math.PI * k) / n
      const dLat = (rKm * Math.cos(t)) / 110.574
      const dLng = (rKm * Math.sin(t)) / (111.32 * cosLat)
      let ln = lng + dLng
      if (ln > 180) ln -= 360
      if (ln < -180) ln += 360
      out.set(p.id, { lat: Math.max(-89.9, Math.min(89.9, lat + dLat)), lng: ln, fanned: true })
    })
  }
  return out
}
