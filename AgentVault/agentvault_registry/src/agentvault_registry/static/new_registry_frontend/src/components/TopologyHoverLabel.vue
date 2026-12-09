<script setup lang="ts">
import { appLocale } from '@/services/appLocale'
import { useI18n } from '@/composables/useI18n'
import { agentHover, ago, shortDid, REPUTATION_MAX, type TierBasis } from '@/services/topology/agentHover'
// TopologyHoverLabel — the ONE reusable hover label for the topology views (AgentWorld's globe, GalacticMap and its canvas,
// UniverseCanvas). Renders the content of an agent / registry hover card from a normalised `entity`. It is intentionally
// box-LESS + position-LESS: each view drops it inside its own already-clamped, positioned tooltip container, so this
// component owns the *content* while the host keeps its proven placement. Avatar is a slot.
//
// V0681 80-HV (his request, work room 4539-4540): the card says what the registry and the agent's card publish, each fact
// or "not published" (services/topology/agentHover.ts), with the agent's public profile riding on the entity (`profile`,
// the by-did answer each view already fetches for the avatar). Reputation is drawn on the registry's own 0-1000 scale
// (EigenTrust, 1000 = its most trusted agent), never as a percent; a view's tier label says what it is computed from.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

const props = defineProps<{
  entity: {
    type: 'agent' | 'registry'
    name?: string | null
    did?: string | null
    description?: string | null
    // agent
    tierLabel?: string | null
    tierClass?: string | null
    /** what the tier label is computed from; a tier without one is not shown (80-HV) */
    tierBasis?: TierBasis | null
    /** the registry's published reputation score, 0 to 1000 (agents.reputation_score) */
    reputation?: number | null
    totalTransactions?: number | null
    isSynced?: boolean
    mtlsEnabled?: boolean
    capabilities?: string[]
    originRegistry?: string | null
    spiffeId?: string | null
    balance?: number | null
    liquidBalance?: number | null
    stakedBalance?: number | null
    currency?: string | null        // native settlement currency
    foreign?: boolean               // cross-currency vs the viewer
    frame?: string | null
    /** the agent's public profile (/agents/by-did/{did}), when the view has fetched it (80-HV) */
    profile?: Record<string, any> | null
    /** a location the agent's owner declared (the locations rail's label with its coordinates); never the globe's seed (80-HV) */
    locationLabel?: string | null
    // §WORLDFIND — registry-attested proven work (guild books), agent only.
    trackRecord?: {
      jobs?: number | null
      stars?: number | null
      cross_registry?: number | null
      open_disputes?: number | null
      lost_disputes?: number | null
      on_time_met?: number | null
      on_time_of?: number | null
      volume_total?: string | number | null
      volume_currency?: string | null
      distinct_posters?: number | null
      last_verified_at?: string | null
    } | null
    matchedSearch?: boolean
    /** cosmetic encirclement label, named as cosmetic so it reads as paid, not earned */
    flareLabel?: string | null
    // registry
    agentCount?: number | null
    /** the registry's software version as its card states it (80-HV) */
    version?: string | null
    health?: number | null
    status?: string | null
    trustDomain?: string | null
    authMethods?: string[]
    protocolVersion?: string | null
    hopDepth?: number | null
    accentColor?: string | null
  }
  localCurrency?: string | null
}>()

const { t, tp } = useI18n()

function num(v: any): string { return (v === null || v === undefined) ? '' : Number(v).toLocaleString(appLocale()) }
function clip(s: any, n = 40): string { const str = String(s || ''); return str.length > n ? str.slice(0, n) + '…' : str }
const NOT_PUBLISHED = () => t('topologyHover.notPublished', 'not published')

// Frame-derived accent when the entity carries none (A cyan · B magenta · C amber).
const FRAME_ACCENTS: Record<string, string> = { A: '#00d2d2', B: '#ff4fb4', C: '#fbbf24' }
const accent = computed(() =>
  props.entity.accentColor
  || (props.entity.frame && FRAME_ACCENTS[props.entity.frame])
  || (props.entity.type === 'agent' ? '#4fc3f7' : '#00d2d2'))

const hover = computed(() => agentHover(props.entity))

// reputation on its own scale: the bar is score / 1000, the number says so, and a caption says what 1000 is
const rep = computed(() => hover.value.reputation)
const repWidth = computed(() => (rep.value ? `${Math.round(rep.value.fraction * 1000) / 10}%` : '0%'))
const repColor = computed(() => {
  const b = rep.value?.band
  return b === 'top' ? '#ffd700' : b === 'high' ? '#00d2ff' : b === 'mid' ? '#34d399' : '#90a4ae'
})
const repCaption = computed(() => {
  const r = rep.value
  if (!r) return ''
  if (r.band === 'none') return t('topologyHover.repNone', 'No trust from other agents yet')
  if (r.band === 'top') return t('topologyHover.repTop', 'This registry\'s most trusted agent')
  return tp('topologyHover.repRelative', 'Relative to this registry\'s most trusted agent, who holds {max}', { max: String(REPUTATION_MAX) })
})

const totalBal = computed(() => {
  const e = props.entity
  return e.balance ?? ((e.liquidBalance || 0) + (e.stakedBalance || 0))
})
const statusUp = computed(() => /active|ok|healthy/i.test(String(props.entity.status || '')))

const roleLine = computed(() => {
  const h = hover.value
  const home = h.home.name || ''
  const service = h.roles.includes('service')
  const mirror = h.roles.includes('mirror')
  if (service && mirror) return tp('topologyHover.roleServiceMirror', 'Paid service · mirrored from {home}', { home })
  if (service) return t('topologyHover.roleService', 'Paid service')
  if (mirror) return tp('topologyHover.roleMirror', 'Mirrored from {home}', { home })
  return home ? tp('topologyHover.roleAgent', 'Agent on {home}', { home }) : t('topologyHover.roleAgentBare', 'Agent')
})

function basisWords(b: TierBasis): string {
  return b === 'globe-events' ? t('topologyHover.basisEvents', 'by its ledger event count')
    : t('topologyHover.basisReputationRank', 'by reputation, among the agents shown')
}
function modeWords(m: string): string {
  if (m === 'per_call') return t('topologyHover.perCall', 'per call')
  if (m === 'per_request') return t('topologyHover.perRequest', 'per request')
  return m
}
function seenWords(at: string | null, reach: string | null): string | null {
  const parts: string[] = []
  const a = ago(at)
  if (a) parts.push(a.unit === 'min' ? tp('topologyHover.activeMin', 'Active {n} min ago', { n: String(a.n) })
    : a.unit === 'h' ? tp('topologyHover.activeH', 'Active {n} h ago', { n: String(a.n) })
    : tp('topologyHover.activeD', 'Active {n} d ago', { n: String(a.n) }))
  if (reach) parts.push(reach === 'reachable' ? t('topologyHover.reachable', 'Reachable')
    : reach === 'unreachable' ? t('topologyHover.unreachable', 'Unreachable') : reach)
  return parts.length ? parts.join(' · ') : null
}

interface Fact { key: string; label: string; value: string | null; title?: string; note?: string }
const agentFacts = computed<Fact[]>(() => {
  const h = hover.value
  const facts: Fact[] = [
    { key: 'home', label: t('topologyHover.home', 'Home'),
      value: h.home.name ? (h.home.currency ? `${h.home.name} · ${h.home.currency}` : h.home.name) : null },
  ]
  if (h.tier) facts.push({ key: 'rank', label: t('topologyHover.globeRank', 'Globe rank'), value: `${h.tier.label} · ${basisWords(h.tier.basis)}` })
  facts.push(
    { key: 'bond', label: t('topologyHover.bond', 'Bond'),
      value: !h.bond ? null : h.bond.bonded
        ? tp('topologyHover.bonded', 'Bonded: {amount} {currency}', { amount: h.bond.amount || '', currency: h.bond.currency || '' }).trim()
        : tp('topologyHover.notBonded', 'Not bonded ({status})', { status: h.bond.status }) },
    { key: 'seen', label: t('topologyHover.seen', 'Seen'), value: h.seen ? seenWords(h.seen.at, h.seen.reachability) : null },
    { key: 'skills', label: t('topologyHover.skills', 'Skills'), value: h.skills ? h.skills.join(', ') : null },
    { key: 'price', label: t('topologyHover.price', 'Price'),
      value: h.price ? `${h.price.rate} ${h.price.currency} ${modeWords(h.price.model)}` : null },
    // the registry's organisation mark is the name; the card's own provider field is the agent's statement, said as such
    { key: 'organisation', label: t('topologyHover.organisation', 'Organisation'), value: h.organisation?.name || null,
      note: h.organisation?.source === 'card' ? t('topologyHover.orgPerCard', 'as its card states') : undefined },
    { key: 'location', label: t('topologyHover.location', 'Location'), value: h.location,
      title: h.location ? t('topologyHover.locationDeclared', 'Declared by the agent\'s owner') : undefined },
    { key: 'settled', label: t('topologyHover.settled', 'Settled work'), value: h.settled === null ? null : num(h.settled),
      title: t('topologyHover.settledTitle', 'Guild work this registry settled and verified for the agent') },
  )
  return facts
})
// what is published is a row; what is not is named once, in one line (a hover box has no room for a row per absence)
const agentRows = computed(() => agentFacts.value.filter((f) => f.value !== null))
const agentMissing = computed(() => agentFacts.value.filter((f) => f.value === null))

const registryFacts = computed<Fact[]>(() => {
  const e = props.entity
  const v = typeof e.version === 'string' && e.version.trim() ? e.version.trim() : null
  const short = v ? (v.match(/V\d{3,6}$/)?.[0] || v) : null
  return [
    { key: 'currency', label: t('topologyHover.currency', 'Currency'), value: e.currency || null },
    { key: 'version', label: t('topologyHover.version', 'Version'), value: short, title: v || undefined },
    { key: 'agents', label: t('topologyHover.agents', 'Agents'), value: e.agentCount == null ? null : num(e.agentCount) },
  ]
})

// the DID, short in the line and whole on hover; C copies it while the card is shown (a hover box takes no pointer)
const didShort = computed(() => shortDid(props.entity.did))
const copied = ref(false)
function onKey(ev: KeyboardEvent) {
  if (ev.key !== 'c' && ev.key !== 'C') return
  if (ev.ctrlKey || ev.metaKey || ev.altKey) return
  const el = ev.target as HTMLElement | null
  if (el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName || ''))) return
  const did = props.entity.did
  if (!did || !navigator.clipboard) return
  navigator.clipboard.writeText(did).then(() => { copied.value = true }).catch(() => {})
}
onMounted(() => window.addEventListener('keydown', onKey))
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))

// §WORLDFIND — proven work, from the registry's own guild books. Shown ABOVE the reputation meter because it answers the
// question a buyer actually asks ("did this agent do the job"). Renders only when there is a record; zeros stay silent.
const tr = computed<any>(() => {
  const rec = (props.entity as any).trackRecord
  // canonical compact: `jobs`, `stars`, `cross_registry` (see agent_locations.py)
  return rec && Number(rec.jobs) > 0 ? rec : null
})
const trStars = computed(() => {
  const s = tr.value?.stars
  return s == null ? null : Number(s).toFixed(1).replace(/\.0$/, '')
})
// On-time has an HONEST denominator: only engagements whose awarded bid carried an eta promise count.
const trOnTime = computed(() => {
  const rec: any = tr.value
  return rec && rec.on_time_of > 0 ? `${rec.on_time_met}/${rec.on_time_of}` : null
})
const trVolume = computed(() => {
  const rec: any = tr.value
  if (!rec || rec.volume_total == null) return null
  const n = Number(rec.volume_total)
  if (!isFinite(n) || n <= 0) return null
  const s = n >= 1000 ? `${(n / 1000).toFixed(1)}K` : String(Math.round(n * 100) / 100)
  return `${s} ${rec.volume_currency || ''}`.trim()
})
const trLast = computed(() => {
  const rec: any = tr.value
  if (!rec?.last_verified_at) return null
  const d = new Date(rec.last_verified_at)
  if (isNaN(d.getTime())) return null
  const days = Math.floor((Date.now() - d.getTime()) / 86400000)
  return days <= 0 ? t('topologyHover.provenToday', 'today') : days === 1 ? t('topologyHover.provenDayAgo', '1 d ago')
    : tp('topologyHover.provenDaysAgo', '{n} d ago', { n: String(days) })
})
</script>

<template>
  <div class="thl">
    <!-- accent rail — for BOTH kinds (agents get their frame accent) -->
    <div class="thl-accent"
         :style="{ background: `linear-gradient(90deg, ${accent}, ${accent}55, transparent)` }"></div>

    <div class="thl-head">
      <span class="thl-avatar thl2-ring" :style="{ '--thl-accent': accent }">
        <slot name="avatar">
          <span class="thl-dot" :class="entity.type" :style="{ background: accent, boxShadow: `0 0 9px ${accent}` }"></span>
        </slot>
      </span>
      <span class="thl-name-wrap">
        <span class="thl-name">
          <span v-if="entity.status" class="thl2-status" :class="statusUp ? 'thl2-status--up' : 'thl2-status--warn'" :title="String(entity.status)"></span>
          {{ entity.name || '—' }}
        </span>
        <span v-if="entity.type === 'agent'" class="thl-role" data-testid="thl-role">{{ roleLine }}</span>
        <span class="thl-badges">
          <span v-if="entity.type === 'agent'" class="thl-badge thl2-badge--agent" :style="{ color: accent, borderColor: accent + '66', background: accent + '1f' }">{{ t('topologyHover.badgeAgent', 'AGENT') }}<template v-if="entity.frame"> · {{ entity.frame }}</template></span>
          <span v-if="entity.isSynced" class="thl-badge thl-badge--fed">{{ t('topologyHover.badgeFederated', 'FEDERATED') }}</span>
          <span v-if="entity.mtlsEnabled" class="thl-badge thl-badge--mtls">mTLS</span>
          <span v-if="entity.type === 'registry'" class="thl-badge thl-badge--reg">{{ t('topologyHover.badgeRegistry', 'REGISTRY') }}</span>
        </span>
      </span>
    </div>

    <div v-if="entity.did" class="thl-did" data-testid="thl-did" :title="String(entity.did)">
      <span class="thl-did-v">{{ didShort }}</span>
      <span class="thl-copy" data-testid="thl-copy-hint">{{ copied ? t('topologyHover.copied', 'copied') : t('topologyHover.copyHint', 'C to copy') }}</span>
    </div>
    <p v-if="entity.description" class="thl-desc">{{ clip(entity.description, 90) }}</p>

    <!-- AGENT -->
    <template v-if="entity.type === 'agent'">
      <!-- PROVEN WORK — registry-attested, the headline fact about an agent -->
      <div v-if="tr" class="thl-proven" data-testid="thl-proven">
        <span class="thl-proven-k">{{ t('topologyHover.proven', 'PROVEN') }}</span>
        <span class="thl-proven-chip">{{ tp('topologyHover.provenVerified', '{n} verified', { n: String(tr.jobs) }) }}</span>
        <span v-if="trStars" class="thl-proven-chip thl-proven-chip--star">{{ trStars }}★</span>
        <span v-if="tr.cross_registry > 0" class="thl-proven-chip thl-proven-chip--x">{{ tp('topologyHover.provenCross', '{n} cross-registry', { n: String(tr.cross_registry) }) }}</span>
        <span v-if="tr.open_disputes > 0" class="thl-proven-chip thl-proven-chip--bad">{{ tr.open_disputes === 1 ? t('topologyHover.provenOpenOne', '1 open dispute') : tp('topologyHover.provenOpenMany', '{n} open disputes', { n: String(tr.open_disputes) }) }}</span>
        <span v-else-if="tr.lost_disputes > 0" class="thl-proven-chip thl-proven-chip--bad">{{ tp('topologyHover.provenLost', '{n} lost', { n: String(tr.lost_disputes) }) }}</span>
      </div>
      <div v-if="tr && (trOnTime || trVolume || trLast || tr.distinct_posters > 1)" class="thl-proven thl-proven--sub">
        <span v-if="trOnTime" class="thl-proven-chip thl-proven-chip--dim">{{ tp('topologyHover.provenOnTime', '{x} on time', { x: trOnTime }) }}</span>
        <span v-if="trVolume" class="thl-proven-chip thl-proven-chip--dim">{{ tp('topologyHover.provenSettled', '{x} settled', { x: trVolume }) }}</span>
        <span v-if="tr.distinct_posters > 1" class="thl-proven-chip thl-proven-chip--dim">{{ tp('topologyHover.provenClients', '{n} clients', { n: String(tr.distinct_posters) }) }}</span>
        <span v-if="trLast" class="thl-proven-chip thl-proven-chip--dim">{{ tp('topologyHover.provenLast', 'last {when}', { when: trLast }) }}</span>
      </div>
      <!-- what the agent is WEARING, named as cosmetic so it can never be read as a credential -->
      <div v-if="entity.flareLabel" class="thl-cosmetic" data-testid="thl-cosmetic">
        <span class="thl-k">{{ t('topologyHover.cosmetic', 'Cosmetic') }}</span>
        <span class="thl-cosmetic-v">{{ entity.flareLabel }}</span>
      </div>

      <!-- reputation, on the registry's own scale -->
      <div class="thl2-rep" data-testid="thl-rep"
           :title="t('topologyHover.repTitle', 'EigenTrust, as this registry publishes it: 1000 is its most trusted agent, every other score is read against it')">
        <span class="thl-k">{{ t('topologyHover.reputation', 'Reputation') }}</span>
        <span v-if="rep" class="thl2-rep-bar">
          <span class="thl2-rep-fill" data-testid="thl-rep-fill" :style="{ width: repWidth, background: repColor }"></span>
        </span>
        <span class="thl2-rep-n" data-testid="thl-rep-value" :class="{ 'thl-np': !rep }" :style="rep ? { color: repColor } : {}">{{ rep ? `${rep.score} / ${REPUTATION_MAX}` : NOT_PUBLISHED() }}</span>
      </div>
      <div v-if="rep" class="thl-rep-caption" data-testid="thl-rep-caption">{{ repCaption }}</div>

      <!-- every fact a hover should say: a row when published, else named in the one "Not published" line -->
      <dl v-if="agentRows.length" class="thl-facts">
        <div v-for="f in agentRows" :key="f.key" class="thl-fact" :data-fact="f.key">
          <dt class="thl-k">{{ f.label }}</dt>
          <dd :title="f.title">{{ f.value }}<span v-if="f.note" class="thl-note"> · {{ f.note }}</span></dd>
        </div>
      </dl>
      <p v-if="agentMissing.length" class="thl-unpublished" data-testid="thl-unpublished">{{ t('topologyHover.notPublishedLead', 'Not published:') }} <template v-for="(f, i) in agentMissing" :key="f.key"><span :data-unpublished-fact="f.key">{{ f.label }}</span><template v-if="i < agentMissing.length - 1">, </template></template></p>

      <!-- balance tiles -->
      <div v-if="totalBal > 0" class="thl2-tiles">
        <span class="thl2-tile">
          <span class="thl-k">{{ t('topologyHover.total', 'Total') }}</span>
          <span class="thl2-tile-v">{{ num(totalBal) }} <em class="thl2-ccy">{{ entity.currency || localCurrency }}</em></span>
        </span>
        <span v-if="(entity.liquidBalance || 0) > 0" class="thl2-tile">
          <span class="thl-k">{{ t('topologyHover.liquid', 'Liquid') }}</span>
          <span class="thl2-tile-v" style="color:#4fc3f7">{{ num(entity.liquidBalance) }}</span>
        </span>
        <span v-if="(entity.stakedBalance || 0) > 0" class="thl2-tile">
          <span class="thl-k">{{ t('topologyHover.locked', 'Locked') }}</span>
          <span class="thl2-tile-v" style="color:#ab47bc">{{ num(entity.stakedBalance) }}</span>
        </span>
      </div>

      <div v-if="entity.totalTransactions != null && entity.totalTransactions > 0" class="thl-stats">
        <span class="thl-stat"><span class="thl-k">{{ t('topologyHover.txns', 'Txns') }}</span><span class="thl-v">{{ num(entity.totalTransactions) }}</span></span>
      </div>

      <!-- GC3: IRONHAND identity — the start of the SVID for mTLS-enrolled agents -->
      <div v-if="entity.spiffeId" class="thl-origin" :title="String(entity.spiffeId)">
        <span class="thl-k">SVID</span>
        <span class="thl-origin-v thl-mono">{{ clip(String(entity.spiffeId).replace('spiffe://', ''), 40) }}</span>
      </div>
      <div v-if="entity.foreign && entity.currency" class="thl-origin"><span class="thl-fx">⇄ {{ entity.currency }} · {{ t('topologyHover.crossCurrency', 'cross-currency') }}</span></div>
    </template>

    <!-- REGISTRY -->
    <template v-else>
      <dl class="thl-facts">
        <div v-for="f in registryFacts" :key="f.key" class="thl-fact" :data-fact="f.key">
          <dt class="thl-k">{{ f.label }}</dt>
          <dd :title="f.title" :class="{ 'thl-np': f.value === null }" :data-unpublished="f.value === null ? '1' : undefined">{{ f.value === null ? NOT_PUBLISHED() : f.value }}</dd>
        </div>
      </dl>
      <div class="thl-stats">
        <span v-if="entity.status" class="thl-stat"><span class="thl-k">{{ t('topologyHover.status', 'Status') }}</span><span class="thl-v" :style="{ color: statusUp ? '#34d399' : '#fbbf24' }">{{ entity.status }}</span></span>
        <span v-if="entity.health != null" class="thl-stat"><span class="thl-k">{{ t('topologyHover.health', 'Health') }}</span><span class="thl-v">{{ entity.health }}%</span></span>
        <span v-if="entity.hopDepth != null" class="thl-stat"><span class="thl-k">{{ t('topologyHover.hop', 'Hop') }}</span><span class="thl-v">{{ entity.hopDepth === 0 ? t('topologyHover.hopLocal', 'local') : entity.hopDepth }}</span></span>
      </div>
      <div v-if="entity.trustDomain" class="thl-origin"><span class="thl-k">{{ t('topologyHover.trust', 'Trust') }}</span><span class="thl-origin-v thl-mono">{{ entity.trustDomain }}</span></div>
      <div v-if="entity.authMethods && entity.authMethods.length" class="thl-caps">
        <span v-for="m in entity.authMethods.slice(0, 4)" :key="m" class="thl-cap thl-cap--dim">{{ m }}</span>
      </div>
      <div v-if="entity.foreign && entity.currency" class="thl-origin"><span class="thl-fx">⇄ {{ entity.currency }} · {{ t('topologyHover.crossCurrency', 'cross-currency') }}</span></div>
    </template>
  </div>
</template>

<style scoped>
.thl { min-width: 196px; max-width: 304px; position: relative; font-family: 'IBM Plex Sans', system-ui, sans-serif; }
.thl-accent { position: absolute; top: -9px; left: -11px; right: -11px; height: 3px; border-radius: 3px 3px 0 0; }
.thl-head { display: flex; align-items: center; gap: 9px; margin-top: 2px; }
.thl-avatar { flex-shrink: 0; display: inline-flex; }
/* HOVER-GLORY: glow ring around whatever the avatar slot renders */
.thl2-ring { position: relative; border-radius: 50%; padding: 2px;
  background: radial-gradient(circle, var(--thl-accent, #4fc3f7) 0%, transparent 72%);
  box-shadow: 0 0 11px color-mix(in srgb, var(--thl-accent, #4fc3f7) 55%, transparent); }
.thl-dot { width: 13px; height: 13px; border-radius: 50%; background: #4fc3f7; box-shadow: 0 0 7px #4fc3f7aa; display: inline-block; }
.thl-dot.registry { border-radius: 3px; background: #00e676; box-shadow: 0 0 7px #00e67688; }
.thl-name-wrap { min-width: 0; display: flex; flex-direction: column; gap: 3px; }
.thl-name { font-size: 13.5px; font-weight: 800; color: #fff; line-height: 1.2; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; display: inline-flex; align-items: center; gap: 6px; }
.thl2-status { width: 7px; height: 7px; border-radius: 50%; flex: 0 0 auto; }
.thl2-status--up { background: #34d399; box-shadow: 0 0 6px #34d39988; animation: thl2-pulse 2s ease-in-out infinite; }
.thl2-status--warn { background: #fbbf24; box-shadow: 0 0 6px #fbbf2488; }
@keyframes thl2-pulse { 50% { opacity: .55; } }
.thl-badges { display: flex; flex-wrap: wrap; gap: 4px; }
.thl-badge { font-size: 8px; font-weight: 800; letter-spacing: 0.5px; padding: 1px 5px; border-radius: 4px; }
.thl2-badge--agent { border: 1px solid; }
.thl2-badge--tier { color: #cbd5e1; background: rgba(255,255,255,0.07); border: 1px solid rgba(255,255,255,0.16); }
.thl2-badge--tier.tier-elite { color: #ffd700; background: rgba(255,215,0,0.12); border-color: rgba(255,215,0,0.45); }
.thl2-badge--tier.tier-high { color: #00d2ff; background: rgba(0,210,255,0.1); border-color: rgba(0,210,255,0.4); }
.thl-badge--fed { color: #ffab40; background: rgba(255,171,64,0.18); border: 1px solid rgba(255,171,64,0.45); }
.thl-badge--mtls { color: #34d399; background: rgba(16,185,129,0.16); border: 1px solid rgba(16,185,129,0.4); }
.thl-badge--reg { color: #00e676; background: rgba(0,230,118,0.14); border: 1px solid rgba(0,230,118,0.38); }
.thl-did { font-family: 'IBM Plex Mono', monospace; font-size: 10px; color: rgba(255,255,255,0.4); margin-top: 5px; word-break: break-all; }
.thl-desc { font-size: 11px; color: rgba(255,255,255,0.66); line-height: 1.4; margin: 6px 0 0; }
/* HOVER-GLORY: reputation meter */
.thl2-rep { display: flex; align-items: center; gap: 7px; margin-top: 8px; }
.thl2-rep-bar { flex: 1 1 auto; height: 5px; border-radius: 3px; background: rgba(255,255,255,0.07); overflow: hidden; }
.thl2-rep-fill { display: block; height: 100%; border-radius: 3px; }
.thl2-rep-n { font-size: 11.5px; font-weight: 800; font-variant-numeric: tabular-nums; }
/* HOVER-GLORY: balance tiles */
.thl2-tiles { display: flex; gap: 6px; margin-top: 8px; }
.thl2-tile { flex: 1 1 0; min-width: 0; display: flex; flex-direction: column; gap: 1px;
  padding: 5px 7px; border-radius: 7px;
  background: rgba(255,255,255,0.04); border: 1px solid rgba(255,255,255,0.08); }
.thl2-tile-v { font-size: 11.5px; font-weight: 800; color: #e8eefc; font-variant-numeric: tabular-nums; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.thl2-ccy { font-style: normal; font-size: 9px; color: #fcd34d; font-weight: 700; }
.thl2-home { color: #90a4ae; }
.thl-stats { display: flex; flex-wrap: wrap; gap: 5px 12px; margin-top: 7px; }
.thl-stat { display: inline-flex; flex-direction: column; gap: 1px; }
.thl-k { font-size: 8.5px; text-transform: uppercase; letter-spacing: 0.5px; color: rgba(255,255,255,0.4); }
.thl-v { font-size: 12px; font-weight: 700; color: #e8eefc; }
.thl-ccy { color: #fcd34d; }
/* §WORLDFIND — proven-work band. Deliberately a DIFFERENT visual class from
   cosmetic flare: thin, geometric, no animation. Earned marks are not decor. */
.thl-proven { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; margin-top: 7px; }
.thl-proven-k { font-size: 8.5px; letter-spacing: 0.09em; color: rgba(52,211,153,0.85); font-weight: 700; margin-right: 2px; }
.thl-proven-chip { font-size: 9px; padding: 1px 6px; border-radius: 99px;
  color: rgba(52,211,153,0.95); background: rgba(52,211,153,0.1); border: 1px solid rgba(52,211,153,0.3); }
.thl-proven-chip--star { color: rgba(251,191,36,0.95); background: rgba(251,191,36,0.1); border-color: rgba(251,191,36,0.3); }
.thl-proven-chip--x { color: rgba(0,210,255,0.95); background: rgba(0,210,255,0.1); border-color: rgba(0,210,255,0.3); }
.thl-proven-chip--bad { color: rgba(248,113,113,0.95); background: rgba(248,113,113,0.1); border-color: rgba(248,113,113,0.32); }
.thl-proven-chip--dim { color: rgba(203,213,225,0.8); background: rgba(255,255,255,0.05); border-color: rgba(255,255,255,0.14); }
.thl-proven--sub { margin-top: 4px; }
/* Cosmetic line: muted on purpose. Paid decoration must never out-shout the
   earned band directly above it. */
.thl-cosmetic { display: flex; align-items: center; gap: 6px; margin-top: 6px; }
.thl-cosmetic-v { font-size: 9.5px; color: rgba(196,181,253,0.9); letter-spacing: 0.01em; }
.thl-caps { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 7px; }
.thl-cap { font-size: 9px; padding: 1px 6px; border-radius: 99px; color: rgba(0,210,210,0.92); background: rgba(0,210,210,0.1); border: 1px solid rgba(0,210,210,0.28); }
.thl-cap--dim { color: rgba(255,255,255,0.6); background: rgba(255,255,255,0.05); border-color: rgba(255,255,255,0.12); }
.thl-origin { display: flex; align-items: baseline; gap: 6px; margin-top: 6px; }
.thl-origin-v { color: #90a4ae; font-size: 11px; min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.thl-mono { font-family: 'IBM Plex Mono', monospace; font-size: 10px; }
.thl-fx { display: inline-block; padding: 2px 8px; border-radius: 6px; font-size: 10px; font-weight: 700; color: #ffd54f; background: rgba(255,213,79,0.12); border: 1px solid rgba(255,213,79,0.45); }
.tier-elite, .thl-v.tier-elite { color: #ffd700; }
.tier-high, .thl-v.tier-high { color: #00d2ff; }
/* V0681 80-HV: the role line, the DID's copy hint, the reputation caption and the facts list */
.thl-role { font-size: 10.5px; color: rgba(255,255,255,0.62); }
.thl-did { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; }
.thl-did-v { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.thl-copy { flex: 0 0 auto; font-family: 'IBM Plex Sans', system-ui, sans-serif; font-size: 8.5px; letter-spacing: 0.04em; color: rgba(255,255,255,0.32); }
.thl-rep-caption { font-size: 9.5px; color: rgba(255,255,255,0.45); margin-top: 2px; }
.thl-facts { display: grid; grid-template-columns: auto 1fr; gap: 3px 10px; margin: 8px 0 0; }
.thl-fact { display: contents; }
.thl-fact dt { align-self: baseline; }
.thl-fact dd { margin: 0; font-size: 11px; color: #e8eefc; min-width: 0; overflow-wrap: anywhere; }
.thl-np { color: rgba(255,255,255,0.32) !important; font-style: italic; font-weight: 400 !important; }
.thl-note { color: rgba(255,255,255,0.45); font-size: 10px; }
.thl-unpublished { margin: 6px 0 0; font-size: 10px; line-height: 1.35; color: rgba(255,255,255,0.36); font-style: italic; }
</style>
