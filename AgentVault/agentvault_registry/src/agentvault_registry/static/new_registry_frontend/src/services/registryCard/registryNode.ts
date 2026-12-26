/**
 * V0677 77-KA: AgentWorld's registry logic, pure (DESIGN_2026-11-25_REGISTRY_CARD.md, AgentWorld). No browser suite may
 * drive the globe, so what it decides about a registry lives here, where a unit test reaches it: its name (never a slug
 * where a name exists), where it stands (where its card declares its operator; anything else is marked as placed for
 * display), and what its hover card says (the shared RegistryHoverCard: nothing measured is invented).
 */
import type { RegistryHoverData } from '@/components/RegistryHoverCard.vue'

export interface NodeLike {
  name: string
  displayName?: string | null
  status?: string | null
  hopDepth?: number | null
  frame?: string | null
  publicUrl?: string | null
  description?: string | null
  agentCount?: number | null
  protocolVersion?: string | null
  authMethods?: string[] | null
  lastSyncedAt?: string | null
  cardEtag?: string | null
  cardSignatureVerified?: boolean | null
  visual?: Record<string, any> | null
  fees?: Record<string, any> | null
  exchange?: RegistryHoverData['exchange']
  placedForDisplay?: boolean
  trustDomain?: string | null
  /** V0688 G2: whose network the registry belongs to; absent = this registry's own network */
  network?: { name: string, treaty: boolean } | null
}

const word = (v: unknown): string | null => (typeof v === 'string' && v.trim() ? v.trim() : null)
const num = (v: unknown): number | null => {
  const n = typeof v === 'string' && v.trim() !== '' ? Number(v) : v
  return typeof n === 'number' && Number.isFinite(n) ? n : null
}

/** A registry's name: the card's display name, the row's, then the card's registry name; the slug only when no name exists. */
export function registryName(node: Pick<NodeLike, 'name' | 'displayName'>, card?: any): string {
  return word(card?.identity?.display_name) || word(node.displayName) || word(card?.identity?.registry_name) || word(node.name) || ''
}

export interface Placement { lat: number, lng: number, declared: boolean }

function validCoord(lat: unknown, lng: unknown): { lat: number, lng: number } | null {
  const a = num(lat), o = num(lng)
  if (a === null || o === null || a < -90 || a > 90 || o < -180 || o > 180) return null
  if (a === 0 && o === 0) return null            // the null island default nobody declares
  return { lat: a, lng: o }
}

/**
 * Where a registry stands: the operator coordinates its card declares (card.operator.latitude/longitude, or the topology's
 * card-sourced copy of them); anything else is a fallback, returned with declared=false so the view marks it as placed
 * for display. The fallback is the caller's (a known city, a spread), never a statement about the registry.
 */
export function registryPlacement(
  sources: { card?: any, cardLat?: unknown, cardLng?: unknown },
  fallback: { lat: number, lng: number },
): Placement {
  const fromCard = validCoord(sources.card?.operator?.latitude, sources.card?.operator?.longitude)
    || validCoord(sources.cardLat, sources.cardLng)
  if (fromCard) return { ...fromCard, declared: true }
  const fb = validCoord(fallback.lat, fallback.lng) || { lat: 0, lng: 0 }
  return { lat: fb.lat, lng: fb.lng, declared: false }
}

/**
 * V0688 G4: where THIS registry's own node stands, decided as for every registry: by the position its own card declares. The only
 * fallback is the known city of its name, and the node is then marked as placed for display. An administrator's profile location is
 * never read here: it says where a person is, not where the registry stands, and it decided the node's place on a page that could
 * not fetch the card (the landing page's globe) or whose card named no position.
 */
export function ownNodePlacement(card: any, cityOfName: { lat: number, lng: number }): { lat: number, lng: number, placedForDisplay: boolean } {
  const p = registryPlacement({ card }, cityOfName)
  return { lat: p.lat, lng: p.lng, placedForDisplay: !p.declared }
}

/**
 * The shared hover card's data for a globe registry. Health is not on the globe (a measured site state may be passed as
 * the status), so it is left unknown; an agent count of a registry whose card was never read is unknown, not 0.
 * V0685 85-LA3: the status pill says what it is: a state that was probed (with the time of the probe when the console has it)
 * or the card's lifecycle state and that it was not probed. `statusProbe` is set only when a measured state was passed in.
 */
export function registryHoverData(node: NodeLike, card?: any, measuredStatus?: string | null, probedAtMs?: number | null): RegistryHoverData {
  const ident = card?.identity || {}
  const stats = card?.stats || {}
  // a 0.7 card states agent_count (native + mirrored); an older one has the two parts
  const counted = num(stats.agent_count) ?? (num(stats.native_agent_count) !== null || num(stats.federated_agent_count) !== null
    ? (num(stats.native_agent_count) || 0) + (num(stats.federated_agent_count) || 0)
    : num(node.agentCount))
  // a 0.7 card's posture says whether it is a cloud operator under a frame (true) or a frame (false); nothing else is a role
  const fedOp = card?.posture?.is_federated_operator
  const role = fedOp === true ? 'operator' : fedOp === false ? 'frame' : null
  return {
    name: word(node.name) || '',
    displayName: registryName(node, card) || null,
    // measured first, then the card's own lifecycle status (a 0.7 card says degraded while it is read-only)
    status: word(measuredStatus) || word(card?.lifecycle?.status) || word(node.status),
    statusProbe: word(measuredStatus) ? { at: typeof probedAtMs === 'number' && Number.isFinite(probedAtMs) && probedAtMs > 0 ? probedAtMs : null } : null,
    // a registry of a treaty network is no federation hop of this registry's
    hopDepth: networkOf(node.network) ? null : num(node.hopDepth),
    publicUrl: word(ident.public_url) || word(node.publicUrl),
    description: word(card?.description) || null,
    agentCount: counted,
    health: null,
    protocolVersion: word(card?.federation?.protocol_version) || word(node.protocolVersion),
    authMethods: Array.isArray(node.authMethods) ? node.authMethods : null,
    lastSyncedAt: word(node.lastSyncedAt),
    cardEtag: word(node.cardEtag),
    cardSignatureVerified: typeof node.cardSignatureVerified === 'boolean' ? node.cardSignatureVerified : null,
    cardVersion: word(card?.registry_card_version),
    visual: (node.visual as any) || null,
    fees: (node.fees as any) || null,
    frame: word(node.frame),
    exchange: node.exchange || null,
    role,
    softwareVersion: word(ident.software_version),
    trustDomain: word(ident.trust_domain) || word(node.trustDomain),
    placedForDisplay: !!node.placedForDisplay,
    network: networkOf(node.network),
  }
}

/**
 * V0688 G2: the network a hover card names. A registry of the partner roots this registry holds a treaty with carries its root's public name
 * (the card then says "<name> treaty network"); every other registry is of this registry's own network, whatever a caller leaves out.
 */
export function networkOf(n: NodeLike['network']): { name: string, treaty: boolean } | null {
  const name = word(n?.name)
  return n && n.treaty === true && name ? { name, treaty: true } : null
}

/** A cache whose entries expire (the globe kept every fetched card for the life of the page). */
export function expiringCache<V>(ttlMs: number, now: () => number = Date.now) {
  const m = new Map<string, { v: V, at: number }>()
  return {
    get(k: string): V | undefined {
      const e = m.get(k)
      if (!e) return undefined
      if (now() - e.at > ttlMs) { m.delete(k); return undefined }
      return e.v
    },
    set(k: string, v: V) { m.set(k, { v, at: now() }) },
    get size() { return m.size },
  }
}
