/**
 * V0685 85-LB3: what sections 3 to 6 of the story landing page show, each card only where the serving frame has the
 * capability. A gate reads the frame's own public answers (its registry-config, its public topology, its signed card, its
 * circuit list) or a fact of the build (the shipped documents, the proxy catalog, the generated references); a card whose
 * gate does not hold is absent, never shown as "coming". A number a card carries comes from the same sources, and shows a
 * dash while its source is unread.
 */
import { trustDomainKey, type LegendClass } from '@/services/landing/story'

const isObj = (v: unknown): v is Record<string, any> => !!v && typeof v === 'object' && !Array.isArray(v)
const norm = (v: unknown): string => String(v ?? '').trim().toLowerCase()
const count = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) && v >= 0 ? v : null)

/** The registry-config fields these sections read (GET /api/v1/public/registry-config). */
export interface CapabilityConfig {
  liability_mode?: string
  cockpit_desk_enabled?: boolean
  guild_enabled?: boolean
  guild_acceptance_mode?: string
  workflow_templates_enabled?: boolean
  audit_grants_enabled?: boolean
  physical_profiles?: { status?: string; safety?: string; witnesses?: { max?: number; dispute_window_days?: number } } | null
}

/** Liability mandates are checked here: the frame runs them in shadow or enforce; off, or a config that says nothing, is no. */
export function liabilityOn(cfg: CapabilityConfig | null | undefined): boolean {
  const m = norm(cfg?.liability_mode)
  return m === 'shadow' || m === 'enforce'
}

/** A card's door: a console route, or a page of this frame opened in a new tab. */
export interface CardDoor { to?: string; href?: string; labelKey: string; label: string }

/** A line inside a card, shown only where its own gate holds. */
export interface CardLine { id: string; key: string; text: string }

export interface CapabilityCard {
  id: string
  titleKey: string
  title: string
  bodyKey: string
  body: string
  lines: CardLine[]
  door: CardDoor | null
}

// ------------------------------------------------------------------------------------------------ section 3

export type AuthorityCardId = 'cockpit' | 'pocket' | 'workflows'

/** Section 3's cards, in order, each only where its gate holds:
 *  - cockpit: liability mandates run here (liability_mode shadow or enforce) and so does the desk a person confirms on
 *    (cockpit_desk_enabled). Hands have no switch of their own a page can read, so they are a line in this card, not a
 *    card: what the mandate does with a hand's acts holds wherever the card shows.
 *  - pocket: the console this frame serves carries the Pocket route.
 *  - workflows: a workflow's steps are Guild orders, so it runs where the Guild does (guild_enabled); its agreed-test line
 *    only where a payout waits for the test (guild_acceptance_mode on), its template line only where the template library
 *    is served (workflow_templates_enabled). Contract escrow runs on every registry. */
export function authorityCards(cfg: CapabilityConfig | null | undefined, pocketServed: boolean): CapabilityCard[] {
  const cards: CapabilityCard[] = []
  if (liabilityOn(cfg) && cfg?.cockpit_desk_enabled === true) {
    cards.push({
      id: 'cockpit',
      titleKey: 'landingStory.s3.cockpit.title', title: 'Cockpit',
      bodyKey: 'landingStory.s3.cockpit.body',
      body: 'A named person underwrites one agent for a declared scope, and each of its acts is checked against what that person confirmed.',
      lines: [{ id: 'hands', key: 'landingStory.s3.cockpit.hands',
        text: 'Where an agent works through hands (helpers spawned without a wallet), each spend by a hand is attributed to that agent and added to the evidence of its mandate.' }],
      door: { to: '/docs/30', labelKey: 'landingStory.s3.cockpit.door', label: 'How underwriting works' },
    })
  }
  if (pocketServed) {
    cards.push({
      id: 'pocket',
      titleKey: 'landingStory.s3.pocket.title', title: 'Pocket',
      bodyKey: 'landingStory.s3.pocket.body',
      body: 'Your agents on your phone: balances, sends, the approvals waiting for you, and an emergency freeze.',
      lines: [],
      door: { to: '/docs/25', labelKey: 'landingStory.s3.pocket.door', label: 'Pocket mode' },
    })
  }
  if (cfg?.guild_enabled === true) {
    const lines: CardLine[] = []
    if (norm(cfg.guild_acceptance_mode) === 'on') {
      lines.push({ id: 'tests', key: 'landingStory.s3.workflows.tests',
        text: 'An order can name its test before anyone bids; its pay is then released only on a passed verdict.' })
    }
    if (cfg.workflow_templates_enabled === true) {
      lines.push({ id: 'templates', key: 'landingStory.s3.workflows.templates',
        text: 'Start from a template in the library, or publish your own.' })
    }
    cards.push({
      id: 'workflows',
      titleKey: 'landingStory.s3.workflows.title', title: 'Workflows and contracts',
      bodyKey: 'landingStory.s3.workflows.body',
      body: 'Escrow per step: each step of a workflow is an order whose pay is held when it is posted and released when the work is verified. A contract holds its price from the provider\'s accept and releases it milestone by milestone.',
      lines,
      door: { to: '/docs/26', labelKey: 'landingStory.s3.workflows.door', label: 'Orders and workflows' },
    })
  }
  return cards
}

/** The console's router carries the Pocket route (`/pocket`). */
export function pocketRouteServed(paths: ReadonlyArray<string>): boolean {
  return paths.some((p) => p === '/pocket')
}

// ------------------------------------------------------------------------------------------------ the folded drawer

export type MathBlockId = 'zk' | 'eigentrust' | 'fees' | 'ladder'

/** The circuits this frame verifies proofs against: the circuit list's active entries (GET /api/v1/circuits/); null while
 *  unread or when the answer has no list. */
export function activeCircuits(list: unknown): string[] | null {
  const rows: unknown = isObj(list) ? list.circuits : null
  if (!Array.isArray(rows)) return null
  return rows
    .filter((r) => isObj(r) && norm(r.status) === 'active' && typeof r.circuit_id === 'string' && r.circuit_id)
    .map((r) => String((r as any).circuit_id))
}

/** The drawer's blocks, in order: the zero-knowledge block only where this frame lists an active circuit; reputation, the
 *  fees and the ladder on every registry (the fees' numbers are read, so they show a dash until the card answers). */
export function mathBlocks(circuits: string[] | null): MathBlockId[] {
  const blocks: MathBlockId[] = []
  if (circuits && circuits.length > 0) blocks.push('zk')
  blocks.push('eigentrust', 'fees', 'ladder')
  return blocks
}

export interface NetworkFees { base: number; max: number; cross: number }

/** The fees this frame states on its signed card (fees.intra_registry base and max, fees.cross_registry base, in percent);
 *  null while unread or when the card states none of them. */
export function networkFees(card: unknown): NetworkFees | null {
  const fees: unknown = isObj(card) ? card.fees : null
  if (!isObj(fees)) return null
  const intra = isObj(fees.intra_registry) ? fees.intra_registry : {}
  const cross = isObj(fees.cross_registry) ? fees.cross_registry : {}
  const base = count(intra.base_rate_percent)
  const max = count(intra.max_rate_percent)
  const xr = count(cross.base_rate_percent)
  if (base === null || max === null || xr === null) return null
  return { base, max, cross: xr }
}

/** A rate in percent, in the reader's locale, with at least one decimal (0.5, 5.0; 0,5 in German). */
export function formatRate(n: number, locale: string): string {
  const opts: Intl.NumberFormatOptions = { minimumFractionDigits: 1, maximumFractionDigits: 4 }
  try { return new Intl.NumberFormat(locale, opts).format(n) } catch { return new Intl.NumberFormat('en', opts).format(n) }
}

// ------------------------------------------------------------------------------------------------ section 4

export type ConnectCardId = 'sdk' | 'proxy' | 'mcp' | 'physical'

/** Physical AI: the frame runs physical profiles (physical_profiles.status on; shadow only records, so it is no). */
export function physicalOn(cfg: CapabilityConfig | null | undefined): boolean {
  return isObj(cfg?.physical_profiles) && norm(cfg?.physical_profiles?.status) === 'on'
}

/** Section 4's cards: the SDK, its proxy and the MCP server on every registry (they are the software); the Physical AI
 *  headline only where the frame runs physical profiles. */
export function connectCards(cfg: CapabilityConfig | null | undefined): ConnectCardId[] {
  const cards: ConnectCardId[] = ['sdk', 'proxy', 'mcp']
  if (physicalOn(cfg)) cards.unshift('physical')
  return cards
}

export interface PhysicalFacts { safety: string | null; witnessesMax: number | null; disputeDays: number | null }

/** What the frame states about physical profiles: its safety sentence and its witnesses' limits; null where it runs none. */
export function physicalFacts(cfg: CapabilityConfig | null | undefined): PhysicalFacts | null {
  if (!physicalOn(cfg)) return null
  const b = cfg!.physical_profiles as Record<string, any>
  const w = isObj(b.witnesses) ? b.witnesses : {}
  return {
    safety: typeof b.safety === 'string' && b.safety.trim() ? b.safety.trim() : null,
    witnessesMax: count(w.max),
    disputeDays: count(w.dispute_window_days),
  }
}

export interface McpCounts { tools: number; groups: number; core: number | null }

/** The MCP catalog's size, from the generated tool reference (assets/docs/reference/mcp-tools.md): "N tools in M groups"
 *  and the core group's heading, "## Core (K)". Null when the reference does not say. */
export function mcpCounts(md: string): McpCounts | null {
  const m = /(\d[\d,]*) tools in (\d+) groups/.exec(String(md || ''))
  if (!m) return null
  const core = /^## Core \((\d+)\)\s*$/m.exec(md)
  return { tools: Number(m[1]!.replace(/,/g, '')), groups: Number(m[2]), core: core ? Number(core[1]) : null }
}

export interface ProxyCounts { sources: string[]; sinks: number; actions: number }

/** The proxy's plugins, from the SDK's generated catalog (data/proxy/catalog.generated.json): the sources a machine or a
 *  system connects through (internal ones left out), and how many sinks and actions there are. */
export function proxyCounts(catalog: unknown): ProxyCounts | null {
  const plugins: unknown = isObj(catalog) ? catalog.plugins : null
  if (!isObj(plugins)) return null
  const named = (kind: string): string[] | null => {
    const list: unknown = plugins[kind]
    if (!Array.isArray(list)) return null
    return list.filter((p) => isObj(p) && p.internal !== true && typeof p.name === 'string' && p.name).map((p) => String((p as any).name))
  }
  const sources = named('source')
  const sinks = named('sink')
  const actions = named('action')
  if (!sources || !sinks || !actions) return null
  return { sources, sinks: sinks.length, actions: actions.length }
}

// ------------------------------------------------------------------------------------------------ section 6

export type CheckCardId = 'supply' | 'audit' | 'regulators' | 'iso'

/** Section 6's cards: the supply on every registry (its value is read), audit grants only where they are served
 *  (audit_grants_enabled), regulator frames only where the frame's topology has them (the globe legend's class), the
 *  ISO/IEC 42001 self-assessment on every registry (the documents ship with the console). */
export function checkCards(cfg: CapabilityConfig | null | undefined, legend: ReadonlyArray<LegendClass>): CheckCardId[] {
  const cards: CheckCardId[] = ['supply']
  if (cfg?.audit_grants_enabled === true) cards.push('audit')
  if (legend.includes('regulators')) cards.push('regulators')
  cards.push('iso')
  return cards
}

export interface RegulatorFacts { frames: number; demonstration: boolean }

const TOPOLOGY_BUCKETS = ['frames', 'cloud_operators', 'direct_peers', 'discovered'] as const

/** The regulator frames the topology draws: each frame that regulates a row of it (a row's regulated_by names it), and
 *  whether every such certificate is marked a demonstration. A name matches by the legend's own rule (trustDomainKey),
 *  so the card (shown by the legend's class) and its count read one rule. Null until the topology answered; zero frames when it
 *  names none. */
export function regulatorFacts(topology: unknown): RegulatorFacts | null {
  if (!isObj(topology)) return null
  const rows: any[] = TOPOLOGY_BUCKETS.flatMap((b) => (Array.isArray(topology[b]) ? topology[b] : [])).filter(isObj)
  const drawn = new Set(rows.filter((r) => r.is_mainframe !== false).map((r) => trustDomainKey(r.trust_domain)).filter(Boolean))
  const regulators = new Set<string>()
  let allDemo = true
  for (const r of rows) {
    for (const g of Array.isArray(r.regulated_by) ? r.regulated_by : []) {
      const td = isObj(g) ? trustDomainKey(g.regulator_trust_domain) : ''
      if (!td || !drawn.has(td)) continue
      regulators.add(td)
      if ((g as any).demonstration !== true) allDemo = false
    }
  }
  return { frames: regulators.size, demonstration: regulators.size > 0 && allDemo }
}

export interface IsoCounts { subClauses: number; implemented: number }

/** The self-assessment's size, from the ISO/IEC 42001 alignment document's summary line ("**Summary**: 22 IMPLEMENTED,
 *  0 PARTIAL, 0 MISSING"); null when the document does not say. */
export function isoCounts(md: string): IsoCounts | null {
  const m = /\*\*Summary\*\*:\s*(\d+) IMPLEMENTED,\s*(\d+) PARTIAL,\s*(\d+) MISSING/.exec(String(md || ''))
  if (!m) return null
  const [impl, partial, missing] = [Number(m[1]), Number(m[2]), Number(m[3])]
  return { subClauses: impl + partial + missing, implemented: impl }
}

// ------------------------------------------------------------------------------------------------ the connect terminal

/** The connectors the proxy card names, by their names in the SDK's catalog (a test holds each to it). */
export const PROXY_NAMED_SOURCES = ['mqtt', 'webhook', 'sqlpoll', 'filedrop', 'sftp', 'logtail', 'vda5050', 'a2a'] as const

export type TerminalTab = 'pip' | 'python' | 'mcp'
export const TERMINAL_TABS: TerminalTab[] = ['pip', 'python', 'mcp']

/** What a terminal tab shows, for the registry at `base` (frameHost.registryBase of the page's origin). Code, not copy:
 *  it is not translated, and it holds no credential (the MCP line names where a key goes). */
export function terminalText(tab: TerminalTab, base: string): string {
  const b = String(base || '').replace(/\/+$/, '') || '<registry>'
  if (tab === 'pip') {
    return ['pip install theprotocol-sdk', 'pip install "theprotocol-sdk[proxy]"   # adds tp-proxy'].join('\n')
  }
  if (tab === 'python') {
    return [
      'from fastapi import FastAPI',
      'from theprotocol.agent import BaseA2AAgent, a2a_method, create_a2a_router',
      '',
      '',
      'class EchoAgent(BaseA2AAgent):',
      '    @a2a_method("echo")',
      '    async def echo(self, text: str) -> dict:',
      '        return {"echo": text}',
      '',
      '',
      'app = FastAPI()',
      'app.include_router(create_a2a_router(EchoAgent()), prefix="/a2a")  # A2A JSON-RPC 2.0 at /a2a/',
    ].join('\n')
  }
  return [
    `claude mcp add --transport http theprotocol ${b}/mcp \\`,
    '  --header "Authorization: Bearer avreg_<your developer API key>"',
  ].join('\n')
}
