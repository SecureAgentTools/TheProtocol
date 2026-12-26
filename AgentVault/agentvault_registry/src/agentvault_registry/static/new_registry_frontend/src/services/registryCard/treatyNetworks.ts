/**
 * V0688 G1: the treaty networks the globe can draw. The registry answers `GET /agents/locations/treaty-networks` (public, rate-limited) with the
 * partner roots it holds an ACTIVE treaty with, each with its public name and its registries' card positions and marks; a treaty that is draining
 * or severed is not in the answer. This module turns that answer into globe nodes. Nothing is stored anywhere: the switch that shows the nodes
 * is a plain ref on the page (no cookie, no local or session storage), so a visitor starts with it off every time.
 */
import { apiClient } from '@/services/api/client'
import type { NodeLike } from './registryNode'

export interface TreatyNode extends NodeLike {
  /** unique on the globe and never equal to another registry's id */
  id: string
  lat: number
  lng: number
  /** the card's own state word; the pill says it was not probed */
  status: string
  hopDepth: null
  network: { name: string, treaty: true }
  /** the partner registry's public address (its public card's origin): the only address the answer carries */
  publicUrl: string | undefined
  placedForDisplay: false
}

const text = (v: unknown, limit = 200): string | null => (typeof v === 'string' && v.trim() ? v.trim().slice(0, limit) : null)
const coord = (v: unknown, max: number): number | null => (typeof v === 'number' && Number.isFinite(v) && Math.abs(v) <= max ? v : null)

/** The visual block, key by key: snake_case of the card to the globe's camelCase. */
export function treatyVisual(v: unknown): Record<string, any> | null {
  if (!v || typeof v !== 'object') return null
  const o = v as Record<string, unknown>
  const pick = (k: string) => (typeof o[k] === 'string' || typeof o[k] === 'number' || typeof o[k] === 'boolean' ? o[k] : null)
  return {
    iconUrl: pick('icon_url'), orbColor: pick('orb_color'), orbGlowColor: pick('orb_glow_color'), orbPulseSpeedHz: pick('orb_pulse_speed_hz'),
    orbSizePx: pick('orb_size_px'), haloEnabled: pick('halo_enabled'), haloThickness: pick('halo_thickness'), theme: pick('theme'),
    sovereignVariant: pick('sovereign_variant'), flareEncirclementVariant: pick('flare_encirclement_variant'),
    flareEncirclementOverlay: pick('flare_encirclement_overlay'), flareCornerVariant: pick('flare_corner_variant'),
  }
}

function originOf(cardUrl: unknown): string | undefined {
  const u = text(cardUrl, 500)
  if (!u) return undefined
  try {
    const p = new URL(u)
    return p.protocol === 'https:' ? p.origin : undefined
  } catch { return undefined }
}

/**
 * The globe nodes of an answer. Only a network whose treaty reads "active" is read at all (a severed or draining one is dropped even if a
 * registry sent it), and only a registry whose card names a position is drawn: nothing is placed for display.
 */
export function treatyNodes(answer: unknown): TreatyNode[] {
  const networks = (answer as any)?.networks
  if (!Array.isArray(networks)) return []
  const out: TreatyNode[] = []
  const seen = new Set<string>()
  for (const net of networks) {
    if (!net || typeof net !== 'object' || net.treaty !== 'active' || !Array.isArray(net.registries)) continue
    const td = text(net.trust_domain), name = text(net.name) || td
    if (!td || !name) continue
    for (const reg of net.registries) {
      if (!reg || typeof reg !== 'object') continue
      const lat = coord(reg.lat, 90), lng = coord(reg.lng, 180)
      const rname = text(reg.name)
      if (lat === null || lng === null || (lat === 0 && lng === 0) || !rname) continue
      const id = `treaty:${td}:${text(reg.trust_domain) || rname}`
      if (seen.has(id)) continue
      seen.add(id)
      out.push({
        id, name: rname, displayName: text(reg.display_name), lat, lng, status: text(reg.status, 32) || 'active', hopDepth: null,
        trustDomain: text(reg.trust_domain), publicUrl: originOf(reg.card_url), visual: treatyVisual(reg.visual),
        network: { name, treaty: true }, placedForDisplay: false,
      })
    }
  }
  return out
}

/** The nodes this registry's treaties put on the globe; any failure reads as none (the switch then does not appear). */
export async function fetchTreatyNetworks(): Promise<TreatyNode[]> {
  try {
    const r = await apiClient.get('/agents/locations/treaty-networks')
    return treatyNodes((r as any)?.data)
  } catch { return [] }
}
