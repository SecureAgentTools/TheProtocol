<script setup lang="ts">
import { registryLogo } from '@/services/peerAssets'
import Icon from '@/components/Icon.vue'
// RegistryHoverCard — the rich registry hover card, lifted verbatim from
// AgentWorld's globe tooltip so GalacticMap + UniverseView show the EXACT same
// information on registry hover that AgentWorld does: avatar/flare, name,
// status · currency · hop · sovereign · overlay badges, public URL,
// description, health/agents/protocol, fee rail (intra · cross · hosting),
// auth tags, and the card-signature trust line. AgentWorld keeps its own
// inline copy as the reference; this shared component carries the same content
// + styling to the other two topology views (Commander: "use the registry on
// hover label from the agentworld… make the galactic map have the same and
// also UNIVERSE view registries should have same on hover").
//
// Self-contained: provides its own chrome + helpers so the host only has to
// position it (drop inside any pointer-events:none, fixed wrapper).
import { computed } from 'vue'
import UserAvatar from '@/components/common/UserAvatar.vue'
import FlareEncirclement from '@/components/common/FlareEncirclement.vue'
import { useCurrency } from '@/composables/useCurrency'
import { useI18n } from '@/composables/useI18n'
import RegistryPlate from '@/components/registry/RegistryPlate.vue'
import { topologyFacts } from '@/services/registryCard/topologyFacts'
import { hoverFacts, probeClock } from '@/services/registryCard/hoverFacts'
import { appLocale } from '@/services/appLocale'
import { cachedPlates, plateKey } from '@/services/registryCard/usePlate'

interface RegistryVisual {
  iconUrl?: string | null
  orbColor?: string | null
  orbGlowColor?: string | null
  sovereignVariant?: string | null
  flareEncirclementVariant?: string | null
  flareEncirclementOverlay?: string | null
}
interface RegistryFees {
  intraRegistry?: number | null
  crossRegistry?: number | null
  hostingEnabled?: boolean | null
  hostingRate?: number | null
  settlementCurrency?: string | null
}
export interface RegistryHoverData {
  name: string                      // load-bearing slug (resolution key)
  displayName?: string | null       // §2026-06-14 operator-editable card display name (UI label)
  status?: string | null
  /** V0685 85-LA3: set when `status` was probed (the globe's fleet probe); absent = the card's lifecycle state, said as not probed */
  statusProbe?: { at?: number | null } | null
  hopDepth?: number | null
  publicUrl?: string | null
  description?: string | null
  agentCount?: number | null
  health?: number | null
  protocolVersion?: string | null
  authMethods?: string[] | null
  lastSyncedAt?: string | null
  cardEtag?: string | null
  cardSignatureVerified?: boolean | null
  /** the card's own registry_card_version; nothing is shown when it is not known */
  cardVersion?: string | null
  /** V0677 77-KP: the wider topology slice (DESIGN_2026-11-25_REGISTRY_CARD.md): shown when the row carries them */
  role?: string | null
  softwareVersion?: string | null
  trustDomain?: string | null
  /** V0677 77-KA: the registry's card declares no position; the view placed it where it could be seen */
  placedForDisplay?: boolean
  /** V0688 G2: the partner root's network this registry belongs to (a treaty network); null or absent = this registry's own network */
  network?: { name: string, treaty: boolean } | null
  visual?: RegistryVisual | null
  fees?: RegistryFees | null
  frame?: string | null          // 'A' | 'B' | frame name — gates the hop palette
  exchange?: { enabled?: boolean | null; currency?: string | null; passport_enabled?: boolean | null } | null  // §2026-06-14 AGORA venue
}

const props = defineProps<{ registry: RegistryHoverData; currency?: string | null }>()
const { describe } = useCurrency()

// Hop-depth colour palettes (ported from AgentWorld — Frame A cyan→red ramp,
// Frame B magenta→violet ramp) so a hovered peer's HOP badge reads in its frame.
const HOP_DEPTH_COLORS = ['#00e676', '#5c9cf5', '#00bcd4', '#ff9800', '#e91e63', '#d50000']
const FRAME_B_HOP_COLORS = ['#ff4fb4', '#e91e63', '#c2185b', '#9c27b0', '#7b1fa2', '#4a148c']
function hopColor(depth: number, frame: string = 'A'): string {
  const palette = frame === 'B' ? FRAME_B_HOP_COLORS : HOP_DEPTH_COLORS
  return palette[Math.min(Math.max(depth, 0), palette.length - 1)]
}
function formatFeedTime(ts: number): string {
  const s = Math.floor((Date.now() - ts) / 1000)
  if (s < 60) return `${s}s ago`
  if (s < 3600) return `${Math.floor(s / 60)}m ago`
  return `${Math.floor(s / 3600)}h ago`
}

const r = computed(() => props.registry)
const { t, tp } = useI18n()
const notPublished = computed(() => t('registryHoverCard.notPublished', 'not published'))
// V0677 77-KP: what is measured and nothing else; the plate only from a verification this browser already made
const plateEntry = computed(() => cachedPlates(plateKey({ trustDomain: r.value.trustDomain, name: r.value.name })))
// V0677 77-KH: what the topology row says from the registry's own signed card (display name, unit, stated regulation)
const rowFacts = computed(() => topologyFacts({ name: r.value.name, trustDomain: r.value.trustDomain }))
const facts = computed(() => hoverFacts({
  name: r.value.name, displayName: r.value.displayName || rowFacts.value?.displayName, status: r.value.status, statusProbe: r.value.statusProbe, health: r.value.health,
  agentCount: r.value.agentCount, role: r.value.role,
  // V0685 85-LA3: the version the topology row carries from the registry's own signed card, so no click is needed to read it
  softwareVersion: r.value.softwareVersion || rowFacts.value?.softwareVersion || null,
  unit: r.value.fees?.settlementCurrency || rowFacts.value?.unit || props.currency || null,
}, { unknown: t('registryHoverCard.unknown', 'unknown'), plates: plateEntry.value?.plates, frame: plateEntry.value?.frame, stated: rowFacts.value?.regulatedBy }))
const accent = computed(() => r.value.visual?.orbColor || '#00d2d2')
const glow = computed(() => r.value.visual?.orbGlowColor || r.value.visual?.orbColor || '#00ffff')
// a probed state wears the colour of its meaning (up is green, degraded amber, down red); a lifecycle state its own
const PROBE_CLASS: Record<string, string> = { up: 'active', degraded: 'pending', down: 'inactive' }
const statusClass = computed(() => {
  if (!facts.value.statusKnown) return 'unknown'
  const s = String(r.value.status).toLowerCase()
  return (facts.value.probed && PROBE_CLASS[s]) || s
})
// V0685 85-LA3 (design 5.5): the pill says what was measured and when ("UP · probed 22:44"); a state nobody probed is the card's
// lifecycle state and says so ("ACTIVE · not probed"), never read as if it were measured
const statusNote = computed(() => {
  if (!facts.value.probed) return t('registryHoverCard.notProbed', 'not probed')
  return facts.value.probedAt === null
    ? t('registryHoverCard.probed', 'probed')
    : tp('registryHoverCard.probedAt', 'probed {time}', { time: probeClock(facts.value.probedAt, appLocale()) })
})
// V0688 G3: the pill of a state nobody probed says whose state it is: the registry card's own, and that this page measured nothing
const statusTitle = computed(() => facts.value.probed ? undefined
  : t('registryHoverCard.notProbedTitle', "The state shown is the one this registry's own card declares. This page measured nothing, so it does not say the registry is up."))
// V0688 G2: whose network the registry belongs to: this registry's own, or the partner root's (a treaty network) by the name its certificate carries
const treaty = computed(() => r.value.network?.treaty === true && !!r.value.network?.name)
const networkLine = computed(() => treaty.value
  ? tp('registryHoverCard.treatyNetwork', '{name} treaty network', { name: r.value.network!.name })
  : t('registryHoverCard.ownNetwork', 'Our network'))
const hopFrame = computed(() => (r.value.frame === 'B' ? 'B' : 'A'))
const hopHue = computed(() => hopColor(r.value.hopDepth || 0, hopFrame.value))
const curDesc = computed(() => (facts.value.unit ? describe(facts.value.unit as any) : null))
// V0685 85-LA3: what the two small badges mean, said in their titles (they read "HOP 2" and a flare overlay's bare name)
const hopTitle = computed(() => {
  const n = r.value.hopDepth || 0
  return n === 1
    ? t('registryHoverCard.hopTitleOne', '1 federation hop from this registry')
    : tp('registryHoverCard.hopTitle', '{n} federation hops from this registry', { n })
})
// the overlay is a lowercase slug ("manifold"); the badge shouts it, the title says it as a name ("Flare: Manifold")
const overlayName = computed(() => {
  const s = String(r.value.visual?.flareEncirclementOverlay || '').replace(/[_-]+/g, ' ').trim()
  return s.charAt(0).toUpperCase() + s.slice(1)
})
const overlayTitle = computed(() => tp('registryHoverCard.overlayTitle', 'Flare: {name}', { name: overlayName.value }))
const agoraTitle = computed(() => ['AGORA market', r.value.exchange?.currency, r.value.exchange?.passport_enabled ? 'accepts Passport' : null].filter(Boolean).join(' · '))
const initials = computed(() => (r.value.displayName || r.value.name || '··').slice(0, 2).toUpperCase())

// §2026-06-14 — a PEER registry's icon_url is stored SAME-ORIGIN-relative (the
// upload endpoint + the receiving registry's sync normalization both enforce
// that for security). Rendered as-is it resolves against the VIEWER's origin →
// 404 when the icon physically lives on the peer. Resolve a relative icon
// against the peer's own host (publicUrl, from its trusted card) so peer avatars
// (e.g. Frame-B's icon) display everywhere, not only on the peer's own site.
// Absolute icon_urls + local registry (no host) pass through unchanged.
// T10: a peer registry's logo is drawn by NAME from this registry's route (services/peerAssets.registryLogo); hop 0 is this registry, whose logo stays on its own origin
const resolvedIconUrl = computed<string | undefined>(() => registryLogo(r.value.name, r.value.visual?.iconUrl, r.value.publicUrl, r.value.hopDepth === 0))
</script>

<template>
  <div class="rhc-card">
    <div class="rhc-accent" :style="{ background: `linear-gradient(90deg, ${accent}, ${glow}66, transparent)` }"></div>

    <!-- Icon row ALWAYS renders. Three states: (1) flare encirclement equipped
         → FlareEncirclement with overlay; (2) icon uploaded but no flare →
         UserAvatar; (3) neither → orb-coloured placeholder with initials. -->
    <div class="rhc-avatar-row">
      <FlareEncirclement
        v-if="r.visual?.flareEncirclementVariant"
        tier="shadow_chancellor"
        :variant="r.visual.flareEncirclementVariant"
        :overlay="r.visual?.flareEncirclementOverlay || null"
        :avatar-url="resolvedIconUrl"
        :initials="initials"
        size="md"
        class="rhc-avatar"
      />
      <UserAvatar
        v-else-if="r.visual?.iconUrl"
        :avatar-url="resolvedIconUrl"
        :display-name="r.name"
        size="md"
        class="rhc-avatar"
      />
      <span v-else class="rhc-avatar-ph"
        :style="{ background: `radial-gradient(circle, ${accent}, ${glow}88)`, boxShadow: `0 0 12px ${accent}` }">
        <span style="font-weight:600; color:#001020; font-size:13px">{{ initials }}</span>
      </span>
      <div class="rhc-name-wrap">
        <span class="rhc-name">{{ facts.title }}</span>
        <span class="rhc-status-badge" :class="[statusClass, { 'rhc-unprobed': !facts.probed }]" :data-probed="facts.probed" :title="statusTitle" data-testid="rhc-status">{{ facts.status }} · {{ statusNote }}</span>
        <span v-if="curDesc" class="rhc-hop-badge" data-testid="rhc-unit"
          :title="`Settlement currency: ${facts.unit}`"
          :style="{ borderColor: curDesc.accent + '88', color: curDesc.accent }">
          <span aria-hidden="true">{{ curDesc.glyph }}</span> {{ facts.unit }}
        </span>
        <span v-if="(r.hopDepth || 0) > 0" class="rhc-hop-badge" data-testid="rhc-hop" :title="hopTitle"
          :style="{ borderColor: hopHue + '88', color: hopHue }">
          HOP {{ r.hopDepth }}
        </span>
        <span v-if="r.visual?.sovereignVariant" class="rhc-synced-badge"
          :style="{ background: 'linear-gradient(90deg, ' + (r.visual.orbColor || '#888') + '44, transparent)', color: r.visual.orbColor || '#fff', borderColor: (r.visual.orbColor || '#888') + '88' }">
          ★ {{ r.visual.sovereignVariant.toUpperCase() }}
        </span>
        <span v-if="r.visual?.flareEncirclementOverlay" class="rhc-synced-badge" data-testid="rhc-overlay" :title="overlayTitle"
          :style="{ color: '#ff5252', borderColor: '#ff5252', background: 'rgba(255,82,82,0.1)' }">
          <Icon name="mdi:lightning-bolt" /> {{ r.visual.flareEncirclementOverlay.toUpperCase() }}
        </span>
        <!-- V0685 85-LA3: the badge says what it is (the market), the unit stays on the unit badge; its title holds the unit and the passport -->
        <span v-if="r.exchange?.enabled" class="rhc-hop-badge" data-testid="rhc-agora"
          :title="agoraTitle"
          :style="{ borderColor: '#ffd54f88', color: '#ffd54f', background: 'rgba(255,213,79,0.08)' }">
          <Icon name="mdi:chart-line" /> AGORA
        </span>
      </div>
    </div>

    <div class="rhc-network" :class="{ 'rhc-network--treaty': treaty }" data-testid="rhc-network" :data-treaty="treaty">{{ networkLine }}</div>
    <RegistryPlate v-if="plateEntry" compact :plates="plateEntry.plates" :frame="plateEntry.frame" />
    <!-- V0677 77-KH: no plate verified here yet, the card's own statement, said as such -->
    <div v-if="facts.regulatedByStated" class="rhc-regulated" data-testid="rhc-regulated">
      <span class="rhc-stat-label">{{ t('registryHoverCard.regulatedBy', 'Regulated by') }}</span>
      <span class="rhc-reg-who">{{ facts.regulatedBy }}</span>
      <span v-if="facts.demonstration" class="rhc-reg-demo">{{ t('registryPlate.demonstration', 'DEMONSTRATION') }}</span>
      <span class="rhc-reg-note">{{ t('registryHoverCard.statedOnCard', 'as its card states') }}</span>
    </div>
    <div v-if="r.placedForDisplay" class="rhc-placed" data-testid="rhc-placed">{{ t('registryHoverCard.placedForDisplay', 'Placed for display: its card declares no position') }}</div>
    <div class="rhc-detail" v-if="r.publicUrl"><span class="rhc-url">{{ r.publicUrl }}</span></div>
    <div class="rhc-desc" v-if="r.description">{{ r.description }}</div>

    <div class="rhc-stats">
      <!-- V0685 85-LA3: no health row unless a number was measured (it never reads "unknown") -->
      <span v-if="facts.health" class="rhc-stat"><span class="rhc-stat-label">{{ t('registryHoverCard.health', 'Health') }}</span><span class="rhc-stat-value rhc-v--ok" data-testid="rhc-health">{{ facts.health }}</span></span>
      <!-- V0681 80-HV: the card's own facts (currency, agents, software) each stated or "not published", never hidden or "unknown" -->
      <span class="rhc-stat"><span class="rhc-stat-label">{{ t('registryHoverCard.currency', 'Currency') }}</span><span class="rhc-stat-value" :class="{ 'rhc-np': !facts.unit }" data-testid="rhc-currency">{{ facts.unit || notPublished }}</span></span>
      <span class="rhc-stat"><span class="rhc-stat-label">{{ t('registryHoverCard.agents', 'Agents') }}</span><span class="rhc-stat-value" :class="{ 'rhc-np': r.agentCount == null }" data-testid="rhc-agents">{{ r.agentCount == null ? notPublished : facts.agents }}</span></span>
      <span class="rhc-stat" v-if="facts.role"><span class="rhc-stat-label">{{ t('registryHoverCard.role', 'Role') }}</span><span class="rhc-stat-value" style="font-size:11px">{{ facts.role }}</span></span>
      <span class="rhc-stat"><span class="rhc-stat-label">{{ t('registryHoverCard.software', 'Software') }}</span><span class="rhc-stat-value" :class="{ 'rhc-np': !facts.softwareVersion }" style="font-size:11px" data-testid="rhc-software" :title="facts.softwareVersion || undefined">{{ facts.softwareVersion ? (String(facts.softwareVersion).match(/V\d{3,6}$/)?.[0] || facts.softwareVersion) : notPublished }}</span></span>
      <span class="rhc-stat" v-if="r.protocolVersion"><span class="rhc-stat-label">Protocol</span><span class="rhc-stat-value" style="font-size:11px">v{{ r.protocolVersion }}</span></span>
    </div>

    <!-- Registry Card v0.4 — fee composition (intra · cross · hosting) -->
    <div class="rhc-stats rhc-fee-rail" v-if="r.fees">
      <span class="rhc-stat" v-if="r.fees.intraRegistry != null">
        <span class="rhc-stat-label">Intra</span>
        <span class="rhc-stat-value" style="color:#4fc3f7">{{ r.fees.intraRegistry }}%</span>
      </span>
      <span class="rhc-stat" v-if="r.fees.crossRegistry != null">
        <span class="rhc-stat-label">Cross-Reg</span>
        <span class="rhc-stat-value" style="color:#ffaa00">{{ r.fees.crossRegistry }}%</span>
      </span>
      <span class="rhc-stat" v-if="r.fees.hostingEnabled">
        <span class="rhc-stat-label">Hosting</span>
        <span class="rhc-stat-value" style="color:#ff6b35">{{ r.fees.hostingRate || 0 }}%</span>
      </span>
      <span class="rhc-stat" v-else-if="r.fees.hostingEnabled === false">
        <span class="rhc-stat-label">Hosting</span>
        <span class="rhc-stat-value" style="color:#00e676;font-size:10px">FREE</span>
      </span>
    </div>

    <div class="rhc-auth" v-if="r.authMethods && r.authMethods.length > 0">
      <span class="rhc-stat-label">Auth</span>
      <span class="rhc-auth-tag" v-for="m in r.authMethods.filter(a => a !== 'bearer_token')" :key="m">{{ m.replace(/_/g, ' ') }}</span>
    </div>

    <!-- Registry Card v0.3 — signature trust indicator -->
    <div class="rhc-sync" v-if="r.cardEtag">
      <span class="rhc-stat-label">Card</span>
      <span :style="{ color: r.cardSignatureVerified ? '#00e676' : '#ffaa00', fontSize: '10px', marginLeft: '4px' }">
        {{ r.cardSignatureVerified ? '✓ SIGNED' : '⚠ UNSIGNED' }}<template v-if="r.cardVersion"> v{{ r.cardVersion }}</template>
      </span>
    </div>
    <div class="rhc-sync" v-if="r.lastSyncedAt">
      <span class="rhc-stat-label">Last Sync</span>
      <span style="color:#90a4ae;font-size:10px;margin-left:4px">{{ formatFeedTime(new Date(r.lastSyncedAt).getTime()) }}</span>
    </div>

    <div v-if="!treaty" class="rhc-hint">▸ click for the full registry card</div>
  </div>
</template>

<style scoped>
/* Chrome cloned from AgentWorld's .aw-galactic-tooltip (minus position:fixed —
   the host wrapper positions it). position:relative + overflow:hidden anchor +
   clip the accent bar. */
.rhc-card {
  position: relative; overflow: hidden;
  background: rgba(8, 10, 20, 0.92); backdrop-filter: blur(12px);
  border: 1px solid rgba(100, 140, 255, 0.2); border-radius: 10px; padding: 10px 14px;
  min-width: 200px; max-width: 320px;
  box-shadow: 0 8px 32px rgba(0, 0, 0, 0.5), 0 0 20px rgba(50, 100, 255, 0.08);
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
  font-size: 13px; line-height: 1.4; color: #e0e0e0;
}
.rhc-accent { position: absolute; top: 0; left: 0; right: 0; height: 3px; opacity: 0.9; }
.rhc-avatar-row { display: flex; align-items: center; gap: 10px; margin-bottom: 6px; }
.rhc-avatar { flex-shrink: 0; }
.rhc-avatar-ph {
  width: 36px; height: 36px; border-radius: 50%;
  display: flex; align-items: center; justify-content: center; flex-shrink: 0;
  font-family: var(--mono, ui-monospace, monospace);
}
.rhc-name-wrap { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.rhc-name { font-weight: 600; font-size: 13px; color: #e8eaf6; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 200px; }
.rhc-status-badge { display: inline-block; padding: 1px 6px; border-radius: 4px; font-size: 9px; font-weight: 700; letter-spacing: 0.5px; margin-left: auto; }
.rhc-status-badge.active { background: rgba(0,230,118,0.2); border: 1px solid rgba(0,230,118,0.5); color: #00e676; }
.rhc-status-badge.pending { background: rgba(255,179,0,0.2); border: 1px solid rgba(255,179,0,0.5); color: #ffb300; }
.rhc-status-badge.inactive { background: rgba(255,82,82,0.2); border: 1px solid rgba(255,82,82,0.5); color: #ff5252; }
.rhc-hop-badge { display: inline-block; padding: 1px 6px; background: rgba(0,0,0,0.3);
  border: 1px solid; border-radius: 4px; font-size: 9px; font-weight: 700; letter-spacing: 0.5px; }
.rhc-synced-badge { display: inline-block; padding: 1px 6px; border: 1px solid; border-radius: 4px; font-size: 9px; font-weight: 700; letter-spacing: 0.5px; }
.rhc-detail { margin-bottom: 6px; }
.rhc-url { font-size: 11px; color: #4fc3f7; font-family: 'SF Mono', 'Fira Code', monospace; word-break: break-all; }
.rhc-desc { font-size: 11px; color: #90a4ae; line-height: 1.4; margin-bottom: 6px; max-width: 280px; }
.rhc-stats { display: flex; gap: 16px; flex-wrap: wrap; }
.rhc-stat { display: flex; flex-direction: column; gap: 1px; }
.rhc-stat-label { font-size: 9px; text-transform: uppercase; letter-spacing: 0.5px; color: #78909c; }
.rhc-stat-value { font-size: 13px; font-weight: 700; color: #e0e0e0; }
.rhc-v--ok { color: #00e676; }
.rhc-network { font-size: 10px; letter-spacing: 0.04em; color: #90a4ae; margin: 0 0 4px; }
.rhc-network--treaty { color: #ffe9a8; }
.rhc-placed { font-size: 10px; font-style: italic; color: #90a4ae; margin: 2px 0; }
.rhc-status-badge.rhc-unprobed { border-style: dashed; }
.rhc-status-badge.unknown { background: rgba(144,164,174,0.15); border: 1px solid rgba(144,164,174,0.4); color: #90a4ae; }
.rhc-fee-rail { background: rgba(255,255,255,0.03); border-radius: 6px; padding: 5px 8px; margin-top: 5px; }
.rhc-auth { display: flex; align-items: center; flex-wrap: wrap; gap: 4px; margin-top: 4px; }
.rhc-auth-tag { font-size: 9px; padding: 1px 5px; background: rgba(171,71,188,0.15); border: 1px solid rgba(171,71,188,0.35); border-radius: 3px; color: #ce93d8; text-transform: capitalize; }
.rhc-sync { display: flex; align-items: center; gap: 4px; margin-top: 4px; }
.rhc-hint { margin-top: 7px; font-size: 9.5px; letter-spacing: 0.04em; color: rgba(255,255,255,0.45); text-transform: uppercase; }
/* V0677 77-KH: the regulated-by line a card states (a verified plate is RegistryPlate) */
.rhc-regulated { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px; margin: 6px 0 2px; font-size: 11px; }
.rhc-reg-who { color: inherit; }
.rhc-reg-demo { font-size: 9px; letter-spacing: 0.08em; padding: 0 4px; border: 1px solid currentColor; opacity: 0.8; }
.rhc-reg-note { opacity: 0.6; font-style: italic; }
.rhc-np { color: rgba(255,255,255,0.32) !important; font-style: italic; font-weight: 400 !important; }
</style>
