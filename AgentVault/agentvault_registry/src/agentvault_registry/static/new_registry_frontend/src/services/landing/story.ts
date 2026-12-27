/**
 * V0685 85-LB1: the story landing page's pure parts: the header's links, the release pill and its menu, and the classes
 * the serving frame's topology has. Read, never type: every value comes from a source the page reads (the registry-config, the frame's signed
 * registry card, its public topology); one that has not answered is null or empty, and the page shows a dash or nothing.
 */
import { releaseOf } from '@/services/codeDistributions/lines'
import { mcpEndpoints } from '@/services/frameHost'

export type HeaderLinkId = 'explore' | 'blueprints' | 'compliance' | 'docs' | 'journal'

export interface HeaderLink {
  id: HeaderLinkId
  /** the console route (hash history) */
  to: string
  labelKey: string
  fallback: string
}

/** The header's centre links, in the order the bar shows them. All five read the story's own header keys, in one case:
 *  the classic page's nav keys (landingPage.nav.docs, .journal) hold capitals, and reading them here mixed two cases in
 *  one bar. */
export const HEADER_LINKS: readonly HeaderLink[] = Object.freeze([
  { id: 'explore', to: '/explore', labelKey: 'landingStory.header.explore', fallback: 'Explore' },
  { id: 'blueprints', to: '/blueprints', labelKey: 'landingStory.header.blueprints', fallback: 'Blueprints' },
  { id: 'compliance', to: '/compliance', labelKey: 'landingStory.header.compliance', fallback: 'Compliance' },
  { id: 'docs', to: '/docs', labelKey: 'landingStory.header.docs', fallback: 'Docs' },
  { id: 'journal', to: '/blog', labelKey: 'landingStory.header.journal', fallback: 'Journal' },
])

/** The header's centre links for this frame: the five, Journal only where this frame carries the journal. */
export function headerLinks(cfg: { journal_enabled?: boolean } | null | undefined): HeaderLink[] {
  return HEADER_LINKS.filter((l) => l.id !== 'journal' || cfg?.journal_enabled === true)
}

/** The release the frame's signed registry card states (identity.software_version: ...V0684 -> 'V0684'); null when it
 *  names none or the card is not a card. */
export function cardRelease(card: unknown): string | null {
  const identity = (card && typeof card === 'object') ? (card as any).identity : null
  const version = identity && typeof identity === 'object' ? identity.software_version : null
  return typeof version === 'string' ? (releaseOf(version) || null) : null
}

export type PillItemId = 'status' | 'card' | 'api' | 'mcp' | 'showcase'

export interface PillItem {
  id: PillItemId
  labelKey: string
  fallback: string
  /** a console route */
  to?: string
  /** a page of this frame's registry, opened in a new tab */
  href?: string
  /** a value the item copies (the public MCP endpoint) */
  copy?: string
}

/** The release pill's menu, for the registry at `base` (frameHost.registryBase of the page's origin). */
export function pillMenu(base: string): PillItem[] {
  const b = String(base || '').replace(/\/+$/, '')
  return [
    { id: 'status', labelKey: 'landingStory.pill.status', fallback: 'Status page', to: '/status' },
    { id: 'card', labelKey: 'landingStory.pill.card', fallback: 'Registry card (signed)', href: `${b}/.well-known/registry-card.json` },
    { id: 'api', labelKey: 'landingStory.pill.api', fallback: 'API reference', href: `${b}/docs` },
    { id: 'mcp', labelKey: 'landingStory.pill.mcp', fallback: 'MCP endpoint (copy)', copy: mcpEndpoints(b).publicSse },
    { id: 'showcase', labelKey: 'landingStory.pill.showcase', fallback: 'A2A showcase', to: '/showcase' },
  ]
}

export type StatusVerdict = 'wait' | 'up' | 'partial'

/** The status line's verdict from /api/v1/stack-health: up when every service it scores is healthy, partial when one is
 *  not, wait while it has not answered (or answered nothing it scores). */
export function statusVerdict(health: unknown): StatusVerdict {
  const c = serviceCounts(health)
  if (!c) return 'wait'
  return c.up >= c.total ? 'up' : 'partial'
}

/** The status line's numbers (V0685 85-LB2): the services the stack health answer scores and how many of them are up,
 *  the same numbers its verdict reads; null while it has not answered (or answered nothing it scores). */
export function serviceCounts(health: unknown): { up: number; total: number } | null {
  if (!health || typeof health !== 'object') return null
  const h = health as any
  const total = Number.isFinite(h.scored_total) ? h.scored_total : h.total
  const up = Number.isFinite(h.scored_healthy) ? h.scored_healthy : h.healthy
  if (!Number.isFinite(total) || !Number.isFinite(up) || total <= 0) return null
  return { up, total }
}

export type LegendClass = 'frames' | 'operators' | 'sandbox' | 'regulators'

export const LEGEND_ORDER: readonly LegendClass[] = Object.freeze(['frames', 'operators', 'sandbox', 'regulators'] as LegendClass[])

const TOPOLOGY_BUCKETS = ['frames', 'cloud_operators', 'direct_peers', 'discovered'] as const

const norm = (v: unknown): string => String(v ?? '').trim().toLowerCase().replace(/^spiffe:\/\//, '').replace(/\/+$/, '')

/** A trust domain as the legend compares it (no scheme, no trailing slash, any case); section 6 counts by the same rule. */
export function trustDomainKey(v: unknown): string {
  return norm(v)
}

/** The classes the serving frame's topology has, in a fixed order: frames (this frame and its peer frames), cloud
 *  operators (a row that is no mainframe), sandbox (this frame states the sandbox environment), regulator frames (this
 *  frame holds the regulator role, or a row is regulated by a frame the topology draws). Empty until the topology
 *  answered. Section 6 shows its regulator card by them. */
export function legendClasses(
  topology: unknown,
  cfg: { environment?: string; regulator_role_enabled?: boolean } | null | undefined,
): LegendClass[] {
  if (!topology || typeof topology !== 'object') return []
  const t = topology as any
  const rows: any[] = TOPOLOGY_BUCKETS.flatMap((b) => (Array.isArray(t[b]) ? t[b] : [])).filter((r) => r && typeof r === 'object')
  const has = new Set<LegendClass>(['frames'])
  if (rows.some((r) => r.is_mainframe === false)) has.add('operators')
  if (norm(cfg?.environment) === 'sandbox') has.add('sandbox')
  const drawnFrames = new Set(rows.filter((r) => r.is_mainframe !== false).map((r) => norm(r.trust_domain)).filter(Boolean))
  const regulatorNamed = rows.some((r) => Array.isArray(r.regulated_by)
    && r.regulated_by.some((g: any) => g && drawnFrames.has(norm(g.regulator_trust_domain))))
  if (cfg?.regulator_role_enabled === true || regulatorNamed) has.add('regulators')
  return LEGEND_ORDER.filter((c) => has.has(c))
}

export type StorySectionId = 'what-it-is' | 'it-runs' | 'who-answers' | 'connect' | 'blueprints' | 'check' | 'architecture' | 'run-your-own'

export interface StorySectionDef {
  id: StorySectionId
  /** its place in the story, 1 to 8 */
  index: number
  kickerKey: string
  kicker: string
  titleKey: string
  title: string
  /** the part of the title the page sets in the accent colour, after the plain part (the hero's title only) */
  accentKey?: string
  accent?: string
  leadKey: string
  lead: string
}

/** The eight sections, one story, in the order the page tells it. */
export const STORY_SECTIONS: readonly StorySectionDef[] = Object.freeze([
  { id: 'what-it-is', index: 1, kickerKey: 'landingStory.s1.kicker', kicker: 'What it is',
    titleKey: 'landingStory.s1.title', title: 'The operating system for',
    accentKey: 'landingStory.s1.titleAccent', accent: 'autonomous compute',
    leadKey: 'landingStory.s1.lead', lead: 'Agents, services and machines with their own identity, wallet and reputation, and a named person who can answer for each.' },
  { id: 'it-runs', index: 2, kickerKey: 'landingStory.s2.kicker', kicker: 'It runs',
    titleKey: 'landingStory.s2.title', title: 'Live, right now',
    leadKey: 'landingStory.s2.lead', lead: 'The services, the markets and the ledger as they happen, and agents you can call today.' },
  { id: 'who-answers', index: 3, kickerKey: 'landingStory.s3.kicker', kicker: 'Who answers for an agent',
    titleKey: 'landingStory.s3.title', title: 'A person stays answerable',
    leadKey: 'landingStory.s3.lead', lead: 'A named person can underwrite what an agent does, and every act is checked against what they agreed to.' },
  { id: 'connect', index: 4, kickerKey: 'landingStory.s4.kicker', kicker: 'How you connect',
    titleKey: 'landingStory.s4.title', title: 'Bring your agents and your systems',
    leadKey: 'landingStory.s4.lead', lead: 'The Python SDK, the proxy for machines and systems that stay where they are, and MCP for any client.' },
  { id: 'blueprints', index: 5, kickerKey: 'landingStory.s5.kicker', kicker: 'What people build',
    titleKey: 'landingStory.s5.title', title: 'Blueprints',
    leadKey: 'landingStory.s5.lead', lead: 'Worked systems for real industries: named agents with declared limits, and the attempt each one refuses.' },
  { id: 'check', index: 6, kickerKey: 'landingStory.s6.kicker', kicker: 'How you check us',
    titleKey: 'landingStory.s6.title', title: 'Governance, compliance, borders',
    leadKey: 'landingStory.s6.lead', lead: 'What you can verify yourself, from the supply on the ledger to who may read which records.' },
  // V0685 85-LC7: what an organization runs, and how other organizations audit it, before it runs its own
  { id: 'architecture', index: 7, kickerKey: 'landingStory.arch.kicker', kicker: 'For organizations',
    titleKey: 'landingStory.arch.title', title: 'Your own AI and compute stack',
    leadKey: 'landingStory.arch.lead', lead: 'Sovereign on your own hardware, auditable across organizations. Every part shown is built.' },
  { id: 'run-your-own', index: 8, kickerKey: 'landingStory.s7.kicker', kicker: 'Run your own',
    titleKey: 'landingStory.s7.title', title: 'Run your own registry',
    leadKey: 'landingStory.s7.lead', lead: 'Your ledger, your unit, your fees, your governance, your members.' },
])

/** A section by its name, so a section's component does not depend on its place in the story. */
export function sectionById(id: StorySectionId): StorySectionDef {
  const s = STORY_SECTIONS.find((x) => x.id === id)
  if (!s) throw new Error(`no story section ${id}`)
  return s
}

export type StatSlotId = 'registries' | 'agents' | 'events'

export interface StatSlot {
  id: StatSlotId
  labelKey: string
  label: string
}

/** The hero's three stat slots; each shows a dash until its source answers. V0685 85-LC2: the supply drift left the
 *  slots for its own control, a door to the public auditor (driftReading below). */
export const STAT_SLOTS: readonly StatSlot[] = Object.freeze([
  { id: 'registries', labelKey: 'landingStory.stats.registries', label: 'Registries live' },
  { id: 'agents', labelKey: 'landingStory.stats.agents', label: 'Agents on the ledger' },
  { id: 'events', labelKey: 'landingStory.stats.events', label: 'Ledger events' },
])

// ---------------------------------------------------------------------------------------------- V0685 85-LB2
// Sections 1, 2 and 7 on live sources. Each value below is read from a public answer of the frame serving the page; one
// that has not answered is null, and the page shows a dash or leaves the line out.

/** The stage the frame states (registry-config `environment`): production or sandbox; null for any other word or none. */
export function frameStage(cfg: { environment?: string } | null | undefined): 'production' | 'sandbox' | null {
  const e = String(cfg?.environment ?? '').trim().toLowerCase()
  return e === 'production' || e === 'sandbox' ? e : null
}

const normUrl = (v: unknown): string => String(v ?? '').trim().toLowerCase().replace(/\/+$/, '')

/** Registries live: the frame serving the page, plus each peer its registry-config publishes (`peers`) that the stack
 *  health answer has up, matched on the peer's public address (a peer listed twice counts once). Null until both have
 *  answered. */
export function registriesLive(cfg: unknown, health: unknown): number | null {
  const peers: unknown = cfg && typeof cfg === 'object' ? (cfg as { peers?: unknown }).peers : null
  const services: unknown = health && typeof health === 'object' ? (health as { services?: unknown }).services : null
  if (!Array.isArray(peers) || !Array.isArray(services)) return null
  const up = new Set(services
    .filter((s: any) => s && typeof s === 'object' && String(s.status ?? '').trim().toLowerCase() === 'healthy')
    .map((s: any) => normUrl(s.publicUrl))
    .filter(Boolean))
  const counted = new Set<string>()
  for (const p of peers) {
    const url = normUrl(p && typeof p === 'object' ? (p as { public_url?: unknown }).public_url : null)
    if (url && up.has(url)) counted.add(url)
  }
  return 1 + counted.size
}

/** Agents on the ledger: the event store's `unique_agents`; null while unread. */
export function agentsOnLedger(stats: unknown): number | null {
  const n: unknown = stats && typeof stats === 'object' ? (stats as { unique_agents?: unknown }).unique_agents : null
  return typeof n === 'number' && Number.isFinite(n) && n >= 0 ? n : null
}

export interface SupplyDrift { delta: number; checkedAt: string | null }

/** Supply drift: the supply invariant's `delta` and when it was checked (`checked_at`); null while unread. */
export function supplyDrift(inv: unknown): SupplyDrift | null {
  if (!inv || typeof inv !== 'object') return null
  const { delta, checked_at: at } = inv as { delta?: unknown; checked_at?: unknown }
  if (typeof delta !== 'number' || !Number.isFinite(delta)) return null
  return { delta, checkedAt: typeof at === 'string' && at ? at : null }
}

/** The hero's values, each from its own source (see the functions above and services/landing/ledgerEvents.ts); the
 *  drift feeds the drift control and section 6. */
export interface HeroStats {
  registries: number | null
  agents: number | null
  events: number | null
  drift: SupplyDrift | null
  /** set when agents and events are an earlier reading: the time of that reading */
  asOf?: string
}

function numberFormat(locale: string, opts: Intl.NumberFormatOptions): Intl.NumberFormat {
  try { return new Intl.NumberFormat(locale, opts) } catch { return new Intl.NumberFormat('en', opts) }
}

/** A count in the reader's locale, as digits (1,843,354 in English, 1.843.354 in German). */
export function formatCount(n: number, locale: string): string {
  return numberFormat(locale, { maximumFractionDigits: 0 }).format(n)
}

/** The drift with at least one decimal, so a zero reads 0.0 and a small drift is not rounded away. */
export function formatDrift(delta: number, locale: string): string {
  return numberFormat(locale, { minimumFractionDigits: 1, maximumFractionDigits: 6 }).format(delta)
}

/** What each stat slot shows: its source's value in the reader's locale, or a dash while the source is unread. */
export function statSlotValues(stats: HeroStats, locale: string, dash: string): Record<StatSlotId, string> {
  const count = (n: number | null) => (n === null ? dash : formatCount(n, locale))
  return {
    registries: count(stats.registries),
    agents: count(stats.agents),
    events: count(stats.events),
  }
}

/** The public auditor, which reads every frame's ledger on its own (the address the classic page and the compliance
 *  page link), in the form safeExternalUrl gives back, so a link bound through it reads exactly this. */
export const AUDITOR_URL = 'https://auditor.theprotocol.cloud/'

export type DriftState = 'wait' | 'zero' | 'drift'

export interface DriftReading {
  /** wait: the source has not answered (or answered no number); zero: it read exactly 0; drift: it read another number */
  state: DriftState
  /** the number the source read, in the reader's locale ('0', '0.25'); null while unread */
  number: string | null
  /** what the control says: 'Δ 0', 'Δ 0.25', or 'Δ' and the dash while unread */
  value: string
  /** when the source checked, HH:MM UTC; null when it did not say */
  checkedAt: string | null
}

/** A drift that is not zero, in the reader's locale, never rounded to a zero (a drift too small for six decimals shows
 *  its first two significant digits). */
function formatNonZeroDrift(delta: number, locale: string): string {
  const plain = numberFormat(locale, { maximumFractionDigits: 6 }).format(delta)
  if (/[1-9]/.test(plain)) return plain
  return numberFormat(locale, { maximumSignificantDigits: 2 }).format(delta)
}

/** The drift control's reading: 'Δ 0' only when the source read exactly zero, the number when it read another, and the
 *  dash while it has not answered. */
export function driftReading(drift: SupplyDrift | null, locale: string, dash: string): DriftReading {
  if (drift === null || typeof drift.delta !== 'number' || !Number.isFinite(drift.delta)) {
    return { state: 'wait', number: null, value: `Δ ${dash}`, checkedAt: null }
  }
  const checkedAt = utcClock(drift.checkedAt, locale)
  const number = drift.delta === 0 ? '0' : formatNonZeroDrift(drift.delta, locale)
  return { state: drift.delta === 0 ? 'zero' : 'drift', number, value: `Δ ${number}`, checkedAt }
}

/** HH:MM in UTC, for "checked 22:49 UTC"; null when there is no time or it does not parse. */
export function utcClock(iso: string | null, locale: string): string | null {
  if (!iso) return null
  const ms = Date.parse(iso)
  if (!Number.isFinite(ms)) return null
  const opts: Intl.DateTimeFormatOptions = { hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: 'UTC' }
  try { return new Intl.DateTimeFormat(locale, opts).format(ms) } catch { return new Intl.DateTimeFormat('en', opts).format(ms) }
}

/** How long ago a read answered, for "checked 12 s ago": whole seconds under a minute, whole minutes after; null
 *  before it answered. */
export function checkedAgo(at: number | null, now: number): { n: number; unit: 's' | 'min' } | null {
  if (at === null || !Number.isFinite(at)) return null
  const s = Math.max(0, Math.floor((now - at) / 1000))
  return s < 60 ? { n: s, unit: 's' } : { n: Math.floor(s / 60), unit: 'min' }
}

/** "Latest release: V0684 · <its first item>": the release the frame's card states, with the first member line of the
 *  release notes only when the notes' newest release is that release. Null until the card is read. */
export function latestReleaseLine(
  release: string | null,
  news: { version: string; items: ReadonlyArray<{ title: string }> } | null,
): { release: string; title: string | null } | null {
  if (!release) return null
  const first = news && news.version === release ? news.items[0] : undefined
  return { release, title: first ? first.title : null }
}

export type VerifyId = 'supply' | 'card' | 'circuits' | 'track'

export interface VerifyLink {
  id: VerifyId
  labelKey: string
  fallback: string
  /** a public read of the frame's registry, opened in a new tab */
  href?: string
  /** a console route */
  to?: string
}

/** "Verify it yourself", for the registry at `base` (frameHost.registryBase of the page's origin): the supply invariant,
 *  the signed registry card and the proof circuits, each a public read; an agent's public track record is read on its
 *  card in /explore (the read names an agent). */
export function verifyLinks(base: string): VerifyLink[] {
  const b = String(base || '').replace(/\/+$/, '')
  return [
    { id: 'supply', labelKey: 'landingStory.verify.supply', fallback: 'Supply invariant', href: `${b}/api/v1/public/supply-invariant` },
    { id: 'card', labelKey: 'landingStory.verify.card', fallback: 'Registry card (signed)', href: `${b}/.well-known/registry-card.json` },
    { id: 'circuits', labelKey: 'landingStory.verify.circuits', fallback: 'Proof circuits', href: `${b}/api/v1/circuits/` },
    { id: 'track', labelKey: 'landingStory.verify.track', fallback: 'Track record of any agent', to: '/explore' },
  ]
}

export type RunDoorId = 'operator' | 'frame'

export interface RunDoor {
  id: RunDoorId
  to: string
  labelKey: string
  fallback: string
  noteKey: string
  note: string
}

/** Section 7's doors, each only where the frame serving the page offers the page it opens: where the frame says it is
 *  not itself a cloud operator (is_federated_operator false), both a cloud operator under this frame (an operator's
 *  provisioning rails refuse one) and the Frame Commander page, to request a frame of your own (the console offers that
 *  page on a main frame only, public there, and its request form takes requests there). The door speaks in that page's
 *  own words. The frame kit download (frame_kit_enabled) serves a self-hosted request once it is approved, and decides
 *  nothing here. None while the config is unread. */
export function runYourOwnDoors(
  cfg: { is_federated_operator?: boolean } | null | undefined,
): RunDoor[] {
  const doors: RunDoor[] = []
  if (cfg?.is_federated_operator === false) {
    doors.push({ id: 'operator', to: '/operator?tab=cloud',
      labelKey: 'landingStory.s7.operator', fallback: 'Apply for a cloud operator',
      noteKey: 'landingStory.s7.operatorNote', note: 'A registry of your own under this frame, run for you.' })
    doors.push({ id: 'frame', to: '/frame-commander',
      labelKey: 'landingStory.s7.frame', fallback: 'Request a frame',
      noteKey: 'landingStory.s7.frameNote',
      note: 'Your own registry, treasury, ledger and trust domain, run for you and federated with the network when you choose.' })
  }
  return doors
}
