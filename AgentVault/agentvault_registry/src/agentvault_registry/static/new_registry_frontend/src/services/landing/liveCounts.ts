/**
 * V0685 85-LA1 (design 5.2, C1-C4, C10): the landing page's live numbers, each read from the source that knows it and
 * formatted in the reader's locale. Pure, so a test can hand each counter a mocked answer; the page only fetches and binds.
 *
 *   registries live   1 (this registry: the answer came from it) + every frame and operator the stack-health answer has up
 *   services up       every counted probe of the stack-health answer (core, operator AND frame; a frame is a service)
 *   ledger events     ledgerEvents.ts: the store's per-type counts over the types the emission policy emits
 *   agents            the store's `unique_agents`
 *   event types       the store's per-type list
 *   supply drift      /api/v1/public/supply-invariant `delta`
 *
 * A source that has not answered, or answered something else, reads as the dash, never as a remembered number.
 */
import { countLedgerEvents } from './ledgerEvents'

/** the dash the page shows for a number nobody has read yet */
export const NOT_READ = '–'

export interface StackProbe { name?: unknown, status?: unknown, group?: unknown }

const COUNTED_GROUPS = new Set(['core', 'operator', 'frame'])
const PEER_GROUPS = new Set(['operator', 'frame'])

/** The probes the page counts: the answer's core, operator and frame groups, without a sandbox replica (not part of the public stack).
 *  Null when the answer is not a stack-health answer. */
export function stackProbes(answer: unknown): StackProbe[] | null {
  const rows: unknown = answer && typeof answer === 'object' ? (answer as { services?: unknown }).services : null
  if (!Array.isArray(rows)) return null
  return rows.filter((p): p is StackProbe => !!p && typeof p === 'object'
    && COUNTED_GROUPS.has(String((p as StackProbe).group))
    && !/^Sandbox\b/i.test(String((p as StackProbe).name || '')))
}

const healthy = (p: StackProbe) => p.status === 'healthy'

/** services up out of services counted; null until an answer with at least one counted probe */
export function servicesUp(answer: unknown): { up: number, total: number } | null {
  const probes = stackProbes(answer)
  if (!probes || !probes.length) return null
  return { up: probes.filter(healthy).length, total: probes.length }
}

/** the registries live: this one, plus each frame and operator the answer has up (a peer named twice counts once) */
export function registriesLive(answer: unknown): number | null {
  const probes = stackProbes(answer)
  if (!probes) return null
  const up = new Set(probes.filter((p) => PEER_GROUPS.has(String(p.group)) && healthy(p)).map((p) => String(p.name || '').trim().toLowerCase()).filter(Boolean))
  return 1 + up.size
}

/** a whole number in the reader's locale digits; the dash for anything that is not a finite number */
export function formatCount(n: unknown, locale?: string): string {
  return typeof n === 'number' && Number.isFinite(n) ? n.toLocaleString(locale || undefined) : NOT_READ
}

/** "Δ 0.0": the drift the supply audit read, as read (a breach reads its number); the dash until it answered */
export function supplyDriftText(answer: unknown, locale?: string): string {
  const d = answer && typeof answer === 'object' ? (answer as { delta?: unknown }).delta : null
  return typeof d === 'number' && Number.isFinite(d)
    ? `Δ ${d.toLocaleString(locale || undefined, { minimumFractionDigits: 1, maximumFractionDigits: 6 })}`
    : NOT_READ
}

/** the number of event types the store holds counts for; null when it holds none or has not answered */
export function ledgerTypeCount(stats: unknown): number | null {
  const c = stats && typeof stats === 'object' ? (stats as { event_counts?: unknown }).event_counts : null
  if (!c || typeof c !== 'object' || Array.isArray(c)) return null
  const n = Object.keys(c as object).length
  return n > 0 ? n : null
}

/** "0.5%" / "0,5 %": a percent figure (0.5 means half a percent) in the reader's locale, one decimal at least; the dash when it is not a number */
export function formatPercent(pct: unknown, locale?: string): string {
  return typeof pct === 'number' && Number.isFinite(pct)
    ? new Intl.NumberFormat(locale || undefined, { style: 'percent', minimumFractionDigits: 1, maximumFractionDigits: 2 }).format(pct / 100)
    : NOT_READ
}

/** The bounds of the frame's own intra-registry fee, in percent, from its registry card (`fees.intra_registry`); null unless both are
 *  numbers and the ceiling is not below the base (a card that says otherwise is not a fee clamp). */
export function feeRates(card: unknown): { base: number, max: number } | null {
  const f = card && typeof card === 'object' ? (card as { fees?: unknown }).fees : null
  const i = f && typeof f === 'object' ? (f as { intra_registry?: unknown }).intra_registry : null
  if (!i || typeof i !== 'object') return null
  const base = (i as { base_rate_percent?: unknown }).base_rate_percent
  const max = (i as { max_rate_percent?: unknown }).max_rate_percent
  return typeof base === 'number' && typeof max === 'number' && Number.isFinite(base) && Number.isFinite(max) && base >= 0 && max >= base ? { base, max } : null
}

export interface LandingSources { stack: unknown, stats: unknown, policies: unknown, supply: unknown }
export interface LandingNumbers {
  servicesLive: string
  registries: string
  eventsOnLedger: string
  agents: string
  eventTypes: string
  supplyDrift: string
}

/** Order 89-AM: when the store did not answer, the registry hands on its last reading and says from when (`as_of`).
 *  That time, or null for a fresh reading and for one that never happened. */
export function statsAsOf(stats: unknown): string | null {
  const s = stats && typeof stats === 'object' ? (stats as { unread?: unknown, as_of?: unknown }) : null
  return s && Array.isArray(s.unread) && s.unread.length > 0 && typeof s.as_of === 'string' && s.as_of ? s.as_of : null
}

/** every live slot of the landing page, from the sources' raw answers (each null until read) */
export function landingNumbers(src: LandingSources, locale?: string): LandingNumbers {
  const svc = servicesUp(src.stack)
  const agents = src.stats && typeof src.stats === 'object' ? (src.stats as { unique_agents?: unknown }).unique_agents : null
  return {
    servicesLive: svc ? `${formatCount(svc.up, locale)}/${formatCount(svc.total, locale)}` : NOT_READ,
    registries: formatCount(registriesLive(src.stack), locale),
    eventsOnLedger: formatCount(countLedgerEvents(src.stats, src.policies), locale),
    agents: formatCount(agents, locale),
    eventTypes: formatCount(ledgerTypeCount(src.stats), locale),
    supplyDrift: supplyDriftText(src.supply, locale),
  }
}
