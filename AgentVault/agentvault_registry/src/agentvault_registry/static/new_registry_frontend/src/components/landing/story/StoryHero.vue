<template>
  <section id="what-it-is" class="shero" data-testid="story-section-what-it-is">
    <div class="shero-inner">
      <div class="shero-badge" data-testid="story-badge">
        <span class="shero-badge-dot" aria-hidden="true"></span>
        <span>{{ t('landingStory.badge.beta', 'Beta') }}</span>
        <template v-if="stage">
          <span class="shero-sep" aria-hidden="true">·</span>
          <span data-testid="story-badge-stage">{{ stage === 'production' ? t('landingStory.badge.production', 'Live in production') : t('landingStory.badge.sandbox', 'Sandbox') }}</span>
        </template>
        <span class="shero-sep" aria-hidden="true">·</span>
        <span data-testid="story-badge-release">{{ release || DASH }}</span>
      </div>
      <h1 class="shero-h1" data-testid="story-title">{{ t(s.titleKey, s.title) }} <span v-if="s.accentKey" class="shero-accent" data-testid="story-title-accent">{{ t(s.accentKey, s.accent) }}</span></h1>
      <p class="shero-lead">{{ t(s.leadKey, s.lead) }}</p>
      <dl class="shero-stats" data-testid="story-stats">
        <div v-for="slot in STAT_SLOTS" :key="slot.id" class="shero-stat" :data-testid="`story-stat-${slot.id}`">
          <dt class="shero-stat-label">{{ t(slot.labelKey, slot.label) }}</dt>
          <dd class="shero-stat-val" :data-testid="`story-stat-${slot.id}-value`">{{ slotValues[slot.id] }}</dd>
        </div>
        <div class="shero-stat shero-stat--drift" data-testid="story-stat-drift">
          <dt class="shero-sr">{{ t('landingStory.stats.drift', 'Supply drift') }}</dt>
          <dd class="shero-stat-door"><StoryDrift :drift="stats.drift" /></dd>
        </div>
      </dl>
      <p v-if="asOf" class="shero-asof" data-testid="story-stats-as-of">{{ tp('landingStory.stats.asOf', 'Ledger figures as of {time} UTC', { time: asOf }) }}</p>
      <div class="shero-actions">
        <RouterLink to="/register" class="shero-cta" data-testid="story-cta-start">
          <span>{{ t('landingStory.cta.start', 'Get started') }}</span>
          <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M3 8h10m0 0L9 4m4 4L9 12" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>
        </RouterLink>
        <RouterLink to="/explore" class="shero-cta shero-cta--ghost" data-testid="story-cta-explore">{{ t('landingStory.cta.explore', 'Explore the network') }}</RouterLink>
        <button type="button" class="shero-cta shero-cta--ghost" data-testid="story-cta-run" @click="toRunYourOwn">{{ t('landingStory.cta.run', 'Run your own registry') }}</button>
      </div>
    </div>
    <!-- after the text in the page's order (a keyboard and a screen reader meet the headline, the figures and the doors
         first, then the globe's Explore button); its place on the screen comes from the styles -->
    <div v-if="globeLoaded" class="shero-globe">
      <Suspense>
        <AgentWorldGlobe :embedded="true" :external-events="eventFeed" :on-ready="onGlobeReady" />
      </Suspense>
    </div>
    <div class="shero-fade" aria-hidden="true"></div>
  </section>
</template>

<script setup lang="ts">
/**
 * V0685 85-LB1: section 1, what it is: the globe (the classic page's, fed by the one shared ledger stream), its legend
 * (only the classes the serving frame's topology has), the badge (the stage only where the frame states it, the release
 * from the frame's signed card), the title, the four stat slots (a dash until their sources answer) and the three doors.
 * V0685 85-LB2: the stat slots read their sources (useHeroStats): registries live, agents on the ledger, ledger events
 * (the event store's counts through the frame's emission policy) and the supply drift with the time it was checked, each
 * in the reader's locale; a slot whose source has not answered keeps the dash.
 * V0685 85-LC2: the legend under the doors is gone, and the supply drift is a quiet door to the public auditor
 * (StoryDrift): a fourth figure in the stats' own type, with the time of the check in its title. On a phone the globe is
 * its own band under the doors, its edge just below the last one.
 */
import { computed, defineAsyncComponent, onMounted, onUnmounted, ref, unref } from 'vue'
import { useI18n } from '@/composables/useI18n'
import { useRegistryConfig } from '@/composables/useRegistryConfig'
import { useCardRelease, useHeroStats } from '@/composables/landing/useStoryLive'
import { useLedgerStream } from '@/composables/useLedgerStream'
import { FRAMES } from '@/config/frames'
import { STAT_SLOTS, STORY_SECTIONS, frameStage, statSlotValues, utcClock } from '@/services/landing/story'
import StoryDrift from './StoryDrift.vue'

const AgentWorldGlobe = defineAsyncComponent(() => import('@/views/AgentWorldCesium.vue'))

const DASH = '–'
const s = STORY_SECTIONS[0]
const { t, tp, locale } = useI18n()
const { config } = useRegistryConfig()
const { release } = useCardRelease()
const { stats } = useHeroStats()

/** The stage the frame states: production or sandbox; nothing for any other word or none. */
const stage = computed(() => frameStage(config.value))

const lang = computed(() => String(unref(locale) || 'en'))
/** Each slot: its source's value in the reader's locale, a dash while unread. */
const slotValues = computed(() => statSlotValues(stats.value, lang.value, DASH))
const asOf = computed(() => utcClock(stats.value.asOf ?? null, lang.value))

function toRunYourOwn(): void {
  // hash routing: an in-page anchor would be read as a route, so the door scrolls
  document.getElementById('run-your-own')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

/* The globe draws its arcs from this list (`:external-events`), filled from the one shared ledger stream, exactly as on
 * the classic page: a frame's colour slot is its place in the frame manifest (this console's own frame first). */
interface FeedEvent { id: string; rawTimestamp: string; event_type: string; rawData?: any; frame?: 'A' | 'B' | 'C' }
const eventFeed = ref<FeedEvent[]>([])
const GLOBE_FEED_MAX = 12
const stream = useLedgerStream()
let offRaw: null | (() => void) = null
let globeTimer: ReturnType<typeof setTimeout> | null = null
const globeLoaded = ref(false)

function globeSlot(frameKey: string): 'A' | 'B' | 'C' {
  const i = FRAMES.findIndex((f) => f.key === frameKey)
  return i <= 0 ? 'A' : (i === 1 ? 'B' : 'C')
}
function feedGlobe(frameKey: string, inner: any): void {
  const ev = inner?.event && typeof inner.event === 'object' ? inner.event : inner
  const id = String(ev?.id ?? inner?.id ?? `evt-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`)
  if (eventFeed.value.some((e) => e.id === id)) return
  const ts = String(ev?.timestamp ?? inner?.timestamp ?? new Date().toISOString())
  eventFeed.value.unshift({ id, rawTimestamp: ts, event_type: String(ev?.event_type ?? inner?.event_type ?? ''), rawData: ev,
    frame: globeSlot(String(frameKey || '')) })
  if (eventFeed.value.length > GLOBE_FEED_MAX) eventFeed.value.length = GLOBE_FEED_MAX
}
function onGlobeReady(): void { /* the globe paints on its own; the feed is already wired */ }

onMounted(() => {
  globeTimer = setTimeout(() => { globeLoaded.value = true }, 800)
  offRaw = stream.onRaw(feedGlobe)
})
onUnmounted(() => {
  if (offRaw) { offRaw(); offRaw = null }
  if (globeTimer) { clearTimeout(globeTimer); globeTimer = null }
})
</script>

<style scoped>
.shero { position: relative; z-index: 1; min-height: 100vh; display: flex; align-items: center; overflow: hidden; }
.shero-globe { position: absolute; inset: 0; z-index: 0; opacity: 0.85; }
.shero-globe :deep(.agentworld-container) { width: 100% !important; height: 100% !important; position: absolute !important; inset: 0; }
.shero-globe :deep(.aw-loading), .shero-globe :deep(.aw-overlay) { display: none !important; }
/* the globe opens from its Explore button, not from the hero's empty space (a stray click there would hand the page's
   wheel to the globe's zoom); the button and the close button take the pointer */
.shero-globe :deep(.aw-explore-overlay) { pointer-events: none !important; }
.shero-globe :deep(.aw-explore-hint), .shero-globe :deep(.aw-explore-close), .shero-globe :deep(.aw-treaty-embedded) { pointer-events: auto !important; }
/* the Explore button is the globe's one hint here, so it shows at rest, in the ghost doors' colours; no blur behind it
   (a backdrop filter over the turning globe repaints every frame) */
.shero-globe :deep(.aw-explore-hint) {
  opacity: 1; backdrop-filter: none; background: rgba(6, 8, 16, 0.72);
  border-color: rgba(var(--nc-primary-rgb), 0.35); color: rgba(255, 255, 255, 0.88);
}
.shero-globe :deep(.aw-explore-hint:hover), .shero-globe :deep(.aw-explore-hint:focus-visible) { border-color: var(--nc-primary); color: var(--nc-primary-bright, var(--nc-primary)); }
/* the map credit is read where it shows (at least 4.5:1 on the page's #060810) */
.shero-globe :deep(.aw-attribution) { color: rgba(200, 210, 220, 0.72); }
/* the page's one content edge (--story-edge, on the page's root); the text column keeps its width inside it */
.shero-inner { position: relative; z-index: 10; width: 100%; max-width: var(--story-edge, 1180px); margin: 0 auto; padding: 7.5rem 2rem 4rem; }
/* the text takes the pointer; the rest of the content box lets it through to the globe's Explore button, which lies
   inside that box on a desktop */
.shero-inner { pointer-events: none; }
.shero-inner > * { pointer-events: auto; }
.shero-badge {
  display: inline-flex; align-items: center; gap: 0.45rem; padding: 0.3rem 0.75rem; margin-bottom: 1.4rem;
  border: 1px solid rgba(var(--nc-primary-rgb), 0.25); border-radius: 999px; background: rgba(var(--nc-primary-rgb), 0.06);
  font-family: 'IBM Plex Mono', monospace; font-size: 0.64rem; letter-spacing: 0.16em; text-transform: uppercase;
  color: rgba(255, 255, 255, 0.85);
}
.shero-badge-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--nc-primary); box-shadow: 0 0 10px rgba(var(--nc-primary-rgb), 0.8); animation: sheroPulse 2.6s ease-in-out infinite; }
@keyframes sheroPulse { 0%, 100% { opacity: 1; } 50% { opacity: 0.45; } }
.shero-sep { opacity: 0.45; }
.shero-h1 {
  margin: 0 0 1.1rem; font-family: 'IBM Plex Sans', system-ui, sans-serif; font-weight: 300;
  max-width: 39rem; font-size: clamp(2.1rem, 4.6vw, 3.6rem); line-height: 1.12; letter-spacing: -0.025em; color: #f2f6fb;
  /* even lines: no lone word on the last line, and a short red phrase keeps its line */
  text-wrap: balance;
  text-shadow: 0 0 40px rgba(var(--nc-primary-rgb), 0.18);
}
.shero-accent { color: var(--nc-primary); font-weight: 400; }
.shero-lead { margin: 0 0 2rem; max-width: 33rem; font-size: 1.02rem; line-height: 1.65; color: rgba(225, 232, 242, 0.78); text-wrap: pretty; }
/* auto tracks: a column is never narrower than its number (four equal 1fr tracks left a nine-digit event count 8 px over
   its cell and 9 px from the drift number); the labels still wrap inside what is left */
.shero-stats { display: grid; grid-template-columns: repeat(4, auto); gap: 1.1rem; max-width: 33rem; margin: 0 0 2.2rem; }
.shero-asof { font-family: 'IBM Plex Mono', monospace; font-size: 0.62rem; letter-spacing: 0.08em; opacity: 0.75; margin: -1.8rem 0 1.6rem; }
.shero-stat { display: flex; flex-direction: column; justify-content: flex-start; gap: 0.3rem; margin: 0; }
/* the markup keeps dt (the label) before dd (the number); the number is shown first, at the top of its cell, so it never
   moves with the length of its label (a column-reverse cell packed the pair at the bottom of the tallest cell) */
.shero-stat-val { order: -1; margin: 0; font-family: 'IBM Plex Mono', monospace; font-size: 1.45rem; color: var(--nc-primary-bright, var(--nc-primary)); text-shadow: 0 0 18px rgba(var(--nc-primary-rgb), 0.35); }
.shero-stat-label { font-family: 'IBM Plex Mono', monospace; font-size: 0.58rem; letter-spacing: 0.14em; text-transform: uppercase; color: rgba(255, 255, 255, 0.5); }
/* the drift cell: the door is a figure like the other three, with its own label under it; the dt names it for screen readers */
.shero-stat-door { order: -1; margin: 0; }
.shero-sr { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0; }
.shero-actions { display: flex; flex-wrap: wrap; gap: 0.75rem; width: fit-content; max-width: 100%; }
.shero-cta {
  display: inline-flex; align-items: center; gap: 0.55rem; padding: 0.8rem 1.35rem; border-radius: 8px; cursor: pointer;
  font-family: 'IBM Plex Mono', monospace; font-size: 0.74rem; font-weight: 600; letter-spacing: 0.12em; text-transform: uppercase;
  text-decoration: none; color: var(--nc-on-primary); background: var(--nc-primary); border: 1px solid var(--nc-primary);
  box-shadow: 0 0 26px rgba(var(--nc-primary-rgb), 0.35); transition: box-shadow 0.2s, transform 0.2s;
}
.shero-cta:hover { box-shadow: 0 0 36px rgba(var(--nc-primary-rgb), 0.55); transform: translateY(-1px); }
.shero-cta--ghost { color: rgba(255, 255, 255, 0.88); background: rgba(6, 8, 16, 0.55); border-color: rgba(var(--nc-primary-rgb), 0.35); box-shadow: none; }
.shero-cta--ghost:hover { border-color: var(--nc-primary); color: var(--nc-primary); box-shadow: 0 0 20px rgba(var(--nc-primary-rgb), 0.2); }
.shero-fade { position: absolute; left: 0; right: 0; bottom: 0; height: 160px; z-index: 5; background: linear-gradient(180deg, transparent, #060810); pointer-events: none; }
@media (min-width: 641px) and (max-width: 1023px) {
  /* the globe lies behind the text here: its Explore button and its map credit wait at the lower right, above the fade */
  .shero-globe :deep(.aw-explore-overlay) { align-items: flex-end; justify-content: flex-end; padding: 0 1.5rem calc(160px + 2.5rem) 0; }
  .shero-globe :deep(.aw-attribution) { left: auto; right: 1.5rem; bottom: calc(160px + 8px); max-width: 15rem; text-align: right; }
  .shero-globe :deep(.aw-explore-close) { top: auto; right: 1.5rem; bottom: calc(160px + 2.5rem); }
  /* the treaty-network switch (shown only while this registry holds a treaty) stands on the close button's row, to its left: the
     row lies below the doors, and a box above it would cover the third door (an iPad in portrait is 768 to 820 px wide); the
     legend line is too long for a row here, the switch's label and the hover card name the network */
  .shero-globe :deep(.aw-treaty-embedded) { top: auto; right: calc(1.5rem + 13rem); bottom: calc(160px + 2.5rem); }
  .shero-globe :deep(.aw-treaty-embedded .aw-legend-row) { display: none; }
  /* and it stays faint there until it is opened (its Explore overlay gone), so its brightest lights never sit on the headline */
  .shero-globe :deep(.agentworld-container:has(> .aw-explore-overlay) > .agentworld-canvas) { opacity: 0.4; }
}
@media (min-width: 1024px) {
  /* the globe beside the text column instead of under it; its stars fade out toward the text */
  .shero-globe {
    --shero-shift: 25%;
    transform: translateX(25%);
    -webkit-mask-image: linear-gradient(90deg, transparent 0, #000 28%); mask-image: linear-gradient(90deg, transparent 0, #000 28%);
  }
  /* the shift moves the globe's right edge off the page, and with it the close button and the map credit: both come
     back by the same amount (the credit above the fade, where it can be read) */
  .shero-globe :deep(.aw-explore-close) { right: calc(var(--shero-shift) + 16px); }
  /* the treaty-network switch sits under the close button and comes back by the same amount */
  .shero-globe :deep(.aw-treaty-embedded) { right: calc(var(--shero-shift) + 16px); }
  /* the credit wraps to two lines at the right, so on a short screen it stays clear of the doors */
  .shero-globe :deep(.aw-attribution) { left: auto; right: calc(var(--shero-shift) + 12px); bottom: calc(160px + 8px); max-width: 15rem; text-align: right; }
}
@media (min-width: 1600px) {
  /* a wide screen widens the content edge (--story-edge), and the globe keeps to the text: its near edge stays 75 px right
     of the column's widest line (39rem from the 2rem gutter). Its radius is 18% of the hero's width: the camera's height
     and the globe's 60 degree field of view across the wider side */
  .shero-globe { --shero-shift: calc(41rem + 75px + 18% - var(--story-edge, 1180px) / 2); transform: translateX(var(--shero-shift)); }
}
@media (min-width: 1280px) {
  /* the three doors on one row: the row takes the width its doors need, not the text column's */
  .shero-actions { flex-wrap: nowrap; width: max-content; }
  .shero-cta { white-space: nowrap; }
}
@media (max-width: 900px) {
  .shero-inner { padding: 6.5rem 1.25rem 3rem; }
  .shero-stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 640px) {
  /* on a phone the globe is its own band under the doors, never behind them: the hero becomes a column, the band follows
     the text and its upper half lies under the doors, transparent there. The globe stands at the same share of a portrait
     band's height on every phone, so a band height and an offset both in vh keep its edge just below the last door; the
     hero cuts the band's lower part */
  .shero { flex-direction: column; align-items: stretch; }
  .shero-globe {
    position: relative; inset: auto; order: 1; flex: none; width: 100%; height: 80vh; margin: -40vh 0 -8vh;
    -webkit-mask-image: linear-gradient(180deg, transparent 0, transparent 45%, #000 58%); mask-image: linear-gradient(180deg, transparent 0, transparent 45%, #000 58%);
  }
  /* the globe's explore chip and its map credit stay on the globe, above the cut */
  .shero-globe :deep(.aw-explore-overlay) { align-items: flex-end; padding-bottom: calc(8vh + 3rem); }
  .shero-globe :deep(.aw-attribution) { bottom: calc(8vh + 4px); }
  /* the band's top is transparent under the doors: the close button takes the Explore button's place instead */
  .shero-globe :deep(.aw-explore-close) { top: auto; right: auto; left: 50%; transform: translateX(-50%); bottom: calc(8vh + 3rem); }
  /* the treaty-network switch stands above the close button, in the middle of the band */
  .shero-globe :deep(.aw-treaty-embedded) { top: auto; right: auto; left: 50%; transform: translateX(-50%); bottom: calc(8vh + 5.5rem); }
}
@media (prefers-reduced-motion: reduce) {
  .shero-badge-dot { animation: none; }
  .shero-cta:hover { transform: none; }
}
</style>
