/**
 * V0681 80-HV: what an agent's hover card says, read only from what the registry and the agent's card publish.
 *
 * The four views that mount the shared card (components/TopologyHoverLabel.vue: AgentWorld's globe, GalacticMap, GalacticMapCanvas,
 * UniverseCanvas) hand it an `entity`; the agent's public profile (`/agents/by-did/{did}`, fetched once per hovered agent for the avatar)
 * rides on it as `entity.profile`. Nothing here is invented: a fact neither publishes is null, and the card says "not published".
 *
 * Reputation. `agents.reputation_score` is EigenTrust's projection (services/eigentrust_engine.py): the agent's volume-weighted trust
 * divided by the most trusted agent's on the same registry, times 1000, linear (EIGENTRUST_PROJECTION unset on EU and ASIA, measured
 * 2026-11-30). So 1000 is that registry's most trusted agent and every other score is read against it. EU on 2026-11-30: 106 agents,
 * 97 at 0, median 0, maximum 1000, the next 100 and 34. The card used to draw the number as a percent of 100.
 * A mirrored agent's reputation is not published here: the locations rail sends 0.0 for every federated row (routers/agent_locations.py),
 * and a mirror's profile carries none, so that 0 is a placeholder, never a score.
 */
import { cardPricing } from '@/services/cardPricing'

export const REPUTATION_MAX = 1000

const BOND_URI = 'https://theprotocol.cloud/extensions/v1/reputation-bond'
const ORG_URI = 'https://theprotocol.cloud/extensions/v1/org'
const REACH_URI = 'https://theprotocol.cloud/extensions/v1/reachability'
/** the bond states that hold capital (services/reputation_bond.py BONDED) */
const BONDED = new Set(['locked', 'matured'])

export type ReputationBand = 'none' | 'low' | 'mid' | 'high' | 'top'
export interface Reputation { score: number; fraction: number; band: ReputationBand }

/** The registry's published score on its own scale (0 to 1000), or null when there is no number. */
export function reputationOf(v: unknown): Reputation | null {
  if (v === null || v === undefined || v === '' || typeof v === 'boolean') return null
  const n = Number(v)
  if (!Number.isFinite(n)) return null
  const score = Math.max(0, Math.min(REPUTATION_MAX, Math.round(n)))
  const band: ReputationBand = score === 0 ? 'none' : score >= REPUTATION_MAX ? 'top' : score >= 500 ? 'high' : score >= 100 ? 'mid' : 'low'
  return { score, fraction: score / REPUTATION_MAX, band }
}

/** What a view's tier label is computed from. Only AgentWorld's globe sends a tier: its own display rank, from each agent's ledger
 *  event count when the viewer reads the admin-only snapshot (calcVisualRep), else from reputation among the agents it shows (the score
 *  over 10, the top ones lifted so the hero globe shows flares). Neither is a registry rating. */
export type TierBasis = 'globe-events' | 'globe-reputation'
export type HoverRole = 'service' | 'mirror'

export interface AgentHover {
  roles: HoverRole[]
  home: { name: string | null; currency: string | null }
  reputation: Reputation | null
  tier: { label: string; basis: TierBasis } | null
  bond: { bonded: boolean; status: string; amount: string | null; currency: string | null } | null
  seen: { at: string | null; reachability: string | null } | null
  skills: string[] | null
  price: { rate: string; currency: string; model: string } | null
  organisation: { name: string; source: 'org' | 'card' } | null
  location: string | null
  settled: number | null
}

const text = (v: unknown): string | null => (typeof v === 'string' && v.trim() ? v.trim() : null)
const finite = (v: unknown): number | null => {
  if (v === null || v === undefined || v === '' || typeof v === 'boolean') return null
  const n = Number(v)
  return Number.isFinite(n) ? n : null
}

function extension(card: any, uri: string): any {
  const exts = card && Array.isArray(card.extensions) ? card.extensions : []
  const e = exts.find((x: any) => x && typeof x === 'object' && x.uri === uri)
  return e && e.params && typeof e.params === 'object' ? e.params : null
}

export function agentHover(entity: any): AgentHover {
  const e = entity && typeof entity === 'object' ? entity : {}
  const profile = e.profile && typeof e.profile === 'object' ? e.profile : null
  const card = (profile && profile.card_data && typeof profile.card_data === 'object') ? profile.card_data : null
  const fm = card && card.federation_metadata && typeof card.federation_metadata === 'object' ? card.federation_metadata : {}
  // a mirror is what the view says it is (a federated row); a native card names its own registry as its origin too
  const mirror = !!e.isSynced

  // reputation: the profile's number, else the view's own (a local agent's comes from the locations rail); a mirror's 0 is a placeholder
  const fromProfile = profile ? finite(profile.reputation_score) : null
  const reputation = reputationOf(fromProfile !== null ? fromProfile : (mirror ? null : e.reputation))

  const tierLabel = text(e.tierLabel)
  const basis = (['globe-events', 'globe-reputation'] as const).find((b) => b === e.tierBasis) || null

  const bondP = extension(card, BOND_URI)
  const bondStatus = bondP ? text(bondP.status) : null
  const reachP = extension(card, REACH_URI)
  const seenAt = profile ? text(profile.last_active_at) : null
  const reach = reachP ? text(reachP.state) : null

  const skills = (card && Array.isArray(card.skills) ? card.skills : [])
    .map((s: any) => (s && typeof s === 'object' ? text(s.name) : text(s)))
    .filter((s: string | null): s is string => !!s)
  const caps = Array.isArray(e.capabilities) ? e.capabilities.map(text).filter((s: string | null): s is string => !!s) : []
  const named: string[] = [...new Set<string>(skills.length ? skills : caps)].slice(0, 4)

  const p = card ? cardPricing(card) : null
  const price = p && p.payment_required && p.base_rate ? { rate: p.base_rate, currency: p.currency, model: p.model } : null

  const orgP = extension(card, ORG_URI)
  const orgName = orgP ? text(orgP.name) : null
  const cardOrg = card && card.provider && typeof card.provider === 'object' ? text(card.provider.organization) : null

  const trProfile = profile && profile.track_record && typeof profile.track_record === 'object' ? finite(profile.track_record.jobs) : null
  const trEntity = e.trackRecord && typeof e.trackRecord === 'object' ? finite(e.trackRecord.jobs) : null

  const roles: HoverRole[] = []
  if (price) roles.push('service')
  if (mirror) roles.push('mirror')

  return {
    roles,
    home: { name: text(fm.origin_registry_name) || text(e.originRegistry), currency: text(e.currency) },
    reputation,
    tier: tierLabel && basis ? { label: tierLabel, basis } : null,
    bond: bondStatus ? { bonded: BONDED.has(bondStatus), status: bondStatus,
      amount: text(String(bondP.amount ?? '')), currency: text(bondP.currency) } : null,
    seen: seenAt || reach ? { at: seenAt, reachability: reach } : null,
    skills: named.length ? named : null,
    price,
    organisation: orgName ? { name: orgName, source: 'org' } : cardOrg ? { name: cardOrg, source: 'card' } : null,
    location: text(e.locationLabel),
    settled: trProfile !== null ? trProfile : trEntity,
  }
}

/** A DID shortened for a line: the method and the tail of its id, the full DID on hover. */
export function shortDid(did: unknown): string {
  const s = text(did)
  if (!s) return ''
  if (s.length <= 32) return s
  const parts = s.split(':')
  const id = parts[parts.length - 1]
  const head = parts.slice(0, 2).join(':')
  return `${head}:…${id.length > 13 ? `${id.slice(0, 8)}…${id.slice(-4)}` : id}`
}

/** How long ago an ISO time was, in the coarsest unit that is not zero; null for a time that does not parse. */
export function ago(iso: string | null, now: number = Date.now()): { n: number; unit: 'min' | 'h' | 'd' } | null {
  if (!iso) return null
  const t = Date.parse(iso)
  if (!Number.isFinite(t)) return null
  const min = Math.max(0, Math.floor((now - t) / 60000))
  if (min < 60) return { n: min, unit: 'min' }
  const h = Math.floor(min / 60)
  if (h < 48) return { n: h, unit: 'h' }
  return { n: Math.floor(h / 24), unit: 'd' }
}
