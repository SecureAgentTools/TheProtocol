/**
 * V0685 85-LB1: the story landing page's live reads, each shared by every component that asks (one request, N readers):
 *  - the release, from the frame's signed registry card (/.well-known/registry-card.json, identity.software_version);
 *  - the status line's verdict, from /api/v1/stack-health, read again every STATUS_POLL_MS while a reader is mounted;
 *  - the public topology (/api/v1/public/topology), for the globe's legend;
 *  - V0685 85-LB2: the hero's sources (the event store's stats, the emission policy, the supply invariant) and the
 *    release notes' newest release;
 *  - V0685 85-LB3: the card's fees, the circuit list, and three facts of the build read after the page is up (the MCP
 *    tool reference, the proxy catalog, the ISO/IEC 42001 alignment's summary).
 * A read that has not answered leaves its value null (the page shows a dash); a failed read says so and keeps nothing.
 */
import { computed, onMounted, onUnmounted, ref, type ComputedRef, type Ref } from 'vue'
import {
  agentsOnLedger, cardRelease, legendClasses, registriesLive, statusVerdict, supplyDrift,
  type HeroStats, type LegendClass, type StatusVerdict,
} from '@/services/landing/story'
import {
  activeCircuits, isoCounts, mcpCounts, networkFees, proxyCounts, regulatorFacts,
  type IsoCounts, type McpCounts, type NetworkFees, type ProxyCounts, type RegulatorFacts,
} from '@/services/landing/capabilities'
import { countLedgerEvents } from '@/services/landing/ledgerEvents'
import { statsAsOf } from '@/services/landing/liveCounts'
import { parseWhatsNew, type WhatsNew } from '@/services/landing/whatsNew'
import { esStatsUrl } from '@/config/frames'
import { useRegistryConfig } from '@/composables/useRegistryConfig'

export type ReadState = 'wait' | 'ok' | 'failed'

export const STATUS_POLL_MS = 45_000

function origin(): string {
  return typeof window !== 'undefined' ? window.location.origin : ''
}

async function getJsonAt(url: string): Promise<unknown> {
  const res = await fetch(url, { cache: 'no-store', headers: { Accept: 'application/json' } })
  if (!res.ok) throw new Error(`${url} answered ${res.status}`)
  return res.json()
}

function getJson(path: string): Promise<unknown> {
  return getJsonAt(`${origin()}${path}`)
}

// ---------------------------------------------------------------------------------------------- the card's release
const release = ref<string | null>(null)
const releaseRead = ref<ReadState>('wait')
const card = ref<unknown>(null)
let releasePending: Promise<void> | null = null

export function loadCardRelease(): Promise<void> {
  if (releasePending) return releasePending
  releasePending = getJson('/.well-known/registry-card.json').then((c) => {
    card.value = c
    release.value = cardRelease(c)
    releaseRead.value = 'ok'
  }).catch(() => {
    card.value = null
    release.value = null
    releaseRead.value = 'failed'
  })
  return releasePending
}

/** The release the frame's signed card states ('V0684'), null while unread, on a failed read or when it names none. */
export function useCardRelease(): { release: Ref<string | null>; read: Ref<ReadState> } {
  void loadCardRelease()
  return { release, read: releaseRead }
}

// ---------------------------------------------------------------------------------------------- the status verdict
const health = ref<unknown>(null)
const healthRead = ref<ReadState>('wait')
const healthAt = ref<number | null>(null)
let healthReaders = 0
let healthTimer: ReturnType<typeof setInterval> | null = null
let healthPending: Promise<void> | null = null

export function loadStackHealth(): Promise<void> {
  if (healthPending) return healthPending
  healthPending = getJson('/api/v1/stack-health').then((h) => {
    health.value = h
    healthRead.value = 'ok'
    healthAt.value = Date.now()
  }).catch(() => {
    healthRead.value = 'failed'
  }).finally(() => { healthPending = null })
  return healthPending
}

/** The status line's verdict (wait, up, partial) and the answer it came from; read at mount and every STATUS_POLL_MS. */
export function useStackVerdict(): {
  verdict: Ref<StatusVerdict>; health: Ref<unknown>; read: Ref<ReadState>; at: Ref<number | null>
} {
  onMounted(() => {
    healthReaders += 1
    if (healthReaders === 1) {
      void loadStackHealth()
      healthTimer = setInterval(() => { void loadStackHealth() }, STATUS_POLL_MS)
    }
  })
  onUnmounted(() => {
    healthReaders = Math.max(0, healthReaders - 1)
    if (healthReaders === 0 && healthTimer) { clearInterval(healthTimer); healthTimer = null }
  })
  const verdict = computed<StatusVerdict>(() => (healthRead.value === 'failed' ? 'wait' : statusVerdict(health.value)))
  return { verdict, health, read: healthRead, at: healthAt }
}

// ---------------------------------------------------------------------------------------------- the topology's classes
const topology = ref<unknown>(null)
const topologyRead = ref<ReadState>('wait')
let topologyPending: Promise<void> | null = null

export function loadTopology(): Promise<void> {
  if (topologyPending) return topologyPending
  topologyPending = getJson('/api/v1/public/topology').then((t) => {
    topology.value = t
    topologyRead.value = 'ok'
  }).catch(() => {
    topologyRead.value = 'failed'
  })
  return topologyPending
}

/** The classes the globe's legend names: only those the serving frame's topology has; none until it answered. */
export function useLegendClasses(): { classes: Ref<LegendClass[]>; read: Ref<ReadState> } {
  void loadTopology()
  const { config } = useRegistryConfig()
  const classes = computed<LegendClass[]>(() => legendClasses(topology.value, config.value))
  return { classes, read: topologyRead }
}

/** V0685 85-LB3: the regulator frames the topology draws (section 6), from the same read as the legend. */
export function useRegulatorFacts(): { facts: ComputedRef<RegulatorFacts | null> } {
  void loadTopology()
  return { facts: computed(() => regulatorFacts(topology.value)) }
}

// ---------------------------------------------------------------------------------------------- V0685 85-LB2: the hero's sources
// The event store's stats (/api/v1/public/eventstore-stats, as the classic page reads them), the emission policy
// (/api/v1/agents/locations/emission-policies) and the supply invariant (/api/v1/public/supply-invariant): read at mount
// and every STATS_POLL_MS while a reader is mounted, the policy once (it changes with a release). A failed read forgets
// its value, so its slot shows a dash, not an old number.
export const STATS_POLL_MS = 60_000

const esStats = ref<unknown>(null)
const policies = ref<unknown>(null)
const supply = ref<unknown>(null)
let statsReaders = 0
let statsTimer: ReturnType<typeof setInterval> | null = null
let statsPending: Promise<void> | null = null
let policiesPending: Promise<void> | null = null

export function loadLedgerSources(): Promise<void> {
  if (statsPending) return statsPending
  if (!policiesPending) {
    policiesPending = getJson('/api/v1/agents/locations/emission-policies')
      .then((p) => { policies.value = p })
      .catch(() => { policies.value = null; policiesPending = null })
  }
  statsPending = Promise.all([
    getJsonAt(esStatsUrl('')).then((v) => { esStats.value = v }).catch(() => { esStats.value = null }),
    getJson('/api/v1/public/supply-invariant').then((v) => { supply.value = v }).catch(() => { supply.value = null }),
    policiesPending,
  ]).then(() => undefined).finally(() => { statsPending = null })
  return statsPending
}

/** The hero's four values, each from the frame's own source: registries live (its published peers that its stack health
 *  has up), agents on the ledger and ledger events (the event store's stats; the events through the emission policy,
 *  services/landing/ledgerEvents.ts) and the supply drift. */
export function useHeroStats(): { stats: ComputedRef<HeroStats> } {
  const { config } = useRegistryConfig()
  const { health, read } = useStackVerdict()
  onMounted(() => {
    statsReaders += 1
    if (statsReaders === 1) {
      void loadLedgerSources()
      statsTimer = setInterval(() => { void loadLedgerSources() }, STATS_POLL_MS)
    }
  })
  onUnmounted(() => {
    statsReaders = Math.max(0, statsReaders - 1)
    if (statsReaders === 0 && statsTimer) { clearInterval(statsTimer); statsTimer = null }
  })
  const stats = computed<HeroStats>(() => ({
    registries: read.value === 'ok' ? registriesLive(config.value, health.value) : null,
    agents: agentsOnLedger(esStats.value),
    events: countLedgerEvents(esStats.value, policies.value),
    drift: supplyDrift(supply.value),
    ...(statsAsOf(esStats.value) ? { asOf: statsAsOf(esStats.value) as string } : {}),
  }))
  return { stats }
}

// ---------------------------------------------------------------------------------------------- the newest release notes
// They ship with the console (docs chapter 38); read after the page is up, so the landing's first load does not carry
// the chapter. A failed read leaves none: the release line keeps the card's release alone.
const news = ref<WhatsNew | null>(null)
let newsPending: Promise<void> | null = null

export function loadLatestNews(): Promise<void> {
  if (newsPending) return newsPending
  newsPending = import('@/assets/docs/oracle/38_release_notes.md?raw')
    .then((m) => { news.value = parseWhatsNew(m.default, 1) })
    .catch(() => { news.value = null })
  return newsPending
}

/** The release notes' newest release and its first member line; null until read. */
export function useLatestNews(): { news: Ref<WhatsNew | null> } {
  onMounted(() => { void loadLatestNews() })
  return { news }
}

// ---------------------------------------------------------------------------------------------- V0685 85-LB3: sections 3 to 6
/** The fees the frame's signed card states (the same read as the release); null until it answered. */
export function useCardFees(): { fees: ComputedRef<NetworkFees | null> } {
  void loadCardRelease()
  return { fees: computed(() => networkFees(card.value)) }
}

// The circuit list (GET /api/v1/circuits/), read once: the zero-knowledge block shows only where it lists an active circuit.
const circuits = ref<unknown>(null)
let circuitsPending: Promise<void> | null = null

export function loadCircuits(): Promise<void> {
  if (circuitsPending) return circuitsPending
  circuitsPending = getJson('/api/v1/circuits/').then((c) => { circuits.value = c }).catch(() => { circuits.value = null })
  return circuitsPending
}

/** The active circuits' ids; null until the list answered (or when it failed). */
export function useActiveCircuits(): { circuits: ComputedRef<string[] | null> } {
  void loadCircuits()
  return { circuits: computed(() => activeCircuits(circuits.value)) }
}

// Facts of the build, each loaded after the page is up so the landing's first load carries none of them; a failed load
// leaves null (a dash).
const mcp = ref<McpCounts | null>(null)
const proxy = ref<ProxyCounts | null>(null)
const iso = ref<IsoCounts | null>(null)
let mcpPending: Promise<void> | null = null
let proxyPending: Promise<void> | null = null
let isoPending: Promise<void> | null = null

export function loadMcpCounts(): Promise<void> {
  mcpPending ??= import('@/assets/docs/reference/mcp-tools.md?raw')
    .then((m) => { mcp.value = mcpCounts(m.default) }).catch(() => { mcp.value = null })
  return mcpPending
}

export function loadProxyCounts(): Promise<void> {
  proxyPending ??= import('@/data/proxy/catalog.generated.json')
    .then((m) => { proxy.value = proxyCounts((m as { default?: unknown }).default ?? m) }).catch(() => { proxy.value = null })
  return proxyPending
}

export function loadIsoCounts(): Promise<void> {
  isoPending ??= import('@/content/compliance/ISO_42001_Alignment.md?raw')
    .then((m) => { iso.value = isoCounts(m.default) }).catch(() => { iso.value = null })
  return isoPending
}

/** The MCP catalog's size (the generated tool reference), the proxy's plugins (the SDK's catalog) and the ISO/IEC 42001
 *  self-assessment's size (the alignment's summary), each null until loaded. */
export function useBuildFacts(): { mcp: Ref<McpCounts | null>; proxy: Ref<ProxyCounts | null>; iso: Ref<IsoCounts | null> } {
  onMounted(() => { void loadMcpCounts(); void loadProxyCounts(); void loadIsoCounts() })
  return { mcp, proxy, iso }
}

/** Tests only: forget every read. */
export function __resetStoryLive(): void {
  release.value = null; releaseRead.value = 'wait'; releasePending = null; card.value = null
  circuits.value = null; circuitsPending = null
  mcp.value = null; proxy.value = null; iso.value = null; mcpPending = null; proxyPending = null; isoPending = null
  health.value = null; healthRead.value = 'wait'; healthAt.value = null; healthPending = null
  healthReaders = 0
  if (healthTimer) { clearInterval(healthTimer); healthTimer = null }
  topology.value = null; topologyRead.value = 'wait'; topologyPending = null
  esStats.value = null; policies.value = null; supply.value = null
  statsReaders = 0; statsPending = null; policiesPending = null
  if (statsTimer) { clearInterval(statsTimer); statsTimer = null }
  news.value = null; newsPending = null
}
